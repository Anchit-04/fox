import asyncio
import json
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from foxharness import server, worker
from foxharness.events import EVENTS
from foxharness.mcp import oauth
from foxharness.mcp.client import NEEDS_SIGN_IN, READY
from foxharness.mcp.config import McpConfig
from foxharness.mcp.hub import McpHub
from foxharness.store import Store
from test_mcp_oauth import AUTH, OAuthCase, browser

WAIT = 10


def until(check, seconds=WAIT):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("timed out")


class Flow(OAuthCase):
    def test_closing_a_sign_in_stops_the_wait(self):
        flow = oauth.SignIn(self.config(), seconds=30)
        self.assertIn("code_challenge=", flow.url)
        threading.Timer(0.2, flow.close).start()
        started = time.monotonic()
        with self.assertRaisesRegex(oauth.OAuthError, "cancelled"):
            flow.finish()
        self.assertLess(time.monotonic() - started, 5)

    def test_the_cli_path_still_signs_in(self):
        record = self.signed_in()
        self.assertEqual(record["access_token"], "access-1")


class Watching(OAuthCase):
    def test_the_hub_reports_needs_sign_in_then_ready(self):
        hub = McpHub(McpConfig(servers=[self.config()], problems=[]), self.home)
        self.addCleanup(hub.close)
        seen: list[list[dict]] = []
        stop = hub.watch(seen.append)
        hub.start()
        until(lambda: any(s[0]["status"] == NEEDS_SIGN_IN for s in seen))
        self.signed_in()
        self.assertEqual(hub.wake(), ["locked"])
        until(lambda: seen[-1][0]["status"] == READY)
        stop()
        count = len(seen)
        hub.clients["locked"]._report()
        self.assertEqual(len(seen), count)

    def test_wake_does_nothing_while_the_token_is_unchanged(self):
        hub = McpHub(McpConfig(servers=[self.config()], problems=[]), self.home)
        self.addCleanup(hub.close)
        hub.start()
        until(lambda: hub.clients["locked"].status == NEEDS_SIGN_IN)
        self.assertEqual(hub.wake(), [])


class FakeMcp:
    def __init__(self):
        self.watcher = None
        self.servers = [{"name": "linear", "status": "starting", "error": None}]
        self.clients = {"linear": object()}

    def hub(self):
        return self

    def watch(self, watcher):
        self.watcher = watcher
        return lambda: setattr(self, "watcher", None)

    def snapshot(self):
        return list(self.servers)


class SessionEvents(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store.open(Path(tmp.name) / "fox.db")
        self.addCleanup(self.store.close)
        self.sent: list[dict] = []
        for patcher in (mock.patch.object(worker, "send", self.sent.append),
                        mock.patch.object(worker, "mcp", FakeMcp())):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.session = worker.Session(self.store, "s1")
        self.session.handle_event("session_started", {"task": "t", "workspace": "/w", "mode": "agent",
                                                      "permission_mode": "workspace-write", "model_key": None,
                                                      "parent_id": None, "memory_space": None})

    def statuses(self):
        return [m["event"]["servers"] for m in self.sent if m["event"]["type"] == "mcp_status"]

    def test_status_is_sent_once_per_change(self):
        self.session.watch_mcp()
        changed = [{"name": "linear", "status": "needs sign-in", "error": "sign in"}]
        worker.mcp.watcher(changed)
        worker.mcp.watcher(list(changed))
        self.assertEqual(self.statuses(), [worker.mcp.servers, changed])
        self.assertLessEqual(EVENTS["mcp_status"], self.sent[-1]["event"].keys())

    def test_a_status_change_does_not_count_as_activity(self):
        self.session.handle_event("awaiting_input", {"task_id": None})
        idle = self.session.idle_since
        self.session.watch_mcp()
        self.assertEqual(self.session.idle_since, idle)

    def test_no_servers_means_no_events(self):
        worker.mcp.clients = {}
        self.session.watch_mcp()
        self.assertEqual(self.statuses(), [])
        self.assertIsNone(self.session.unwatch_mcp)

    def test_a_status_change_keeps_the_hubs_status(self):
        self.assertEqual(server.session_status("mcp_status", {}, "idle"), "idle")


class FakeWs:
    def __init__(self):
        self.messages: list[dict] = []

    async def send(self, text):
        self.messages.append(json.loads(text))


class HubCommand(OAuthCase):
    def setUp(self):
        super().setUp()
        (self.home / "mcp.json").write_text(json.dumps({"mcpServers": {
            "locked": {"type": "http", "url": f"{AUTH.base}/mcp"},
            "local": {"command": "python"}}}), encoding="utf-8")
        self.db = self.home / "fox.db"
        self.fox = Store.open(self.db)
        self.addCleanup(self.fox.close)
        self.hub = server.Hub(self.fox, db_path=self.db, default_workspace=self.home, log_dir=self.home / "logs")

    async def replies(self, ws, count):
        async with asyncio.timeout(WAIT):
            while len(ws.messages) < count:
                await asyncio.sleep(0.02)
        return ws.messages

    def run_async(self, coroutine):
        return asyncio.run(coroutine)

    def test_signing_in_sends_the_link_then_done_and_saves_the_token(self):
        async def go():
            ws = FakeWs()
            told = []
            self.hub._tell_workers = lambda command: asyncio.sleep(0, told.append(command))
            await self.hub.mcp_sign_in(ws, {"server": "locked"})
            first = (await self.replies(ws, 1))[0]
            await asyncio.to_thread(browser, first["url"])
            return await self.replies(ws, 2), told
        (first, done), told = self.run_async(go())
        self.assertEqual((first["type"], first["server"], first["done"]), ("mcp_sign_in", "locked", False))
        self.assertTrue(done["done"])
        self.assertIsNone(done["error"])
        self.assertEqual(told, [{"kind": "mcp_signed_in"}])
        self.assertEqual(self.store.get(f"{AUTH.base}/mcp")["access_token"], "access-1")

    def test_a_server_fox_cannot_sign_in_to_says_so(self):
        async def go():
            ws = FakeWs()
            for name in ("local", "missing"):
                await self.hub.mcp_sign_in(ws, {"server": name})
                await self.hub.mcp_signing_in
            return ws.messages
        replies = self.run_async(go())
        self.assertEqual(len(replies), 2)
        for reply in replies:
            self.assertIn("isn't a remote server", reply["error"])

    def test_cancelling_closes_the_sign_in_page(self):
        async def go():
            ws = FakeWs()
            await self.hub.mcp_sign_in(ws, {"server": "locked"})
            first = (await self.replies(ws, 1))[0]
            await self.hub.mcp_sign_in(ws, {"cancel": True})
            await asyncio.sleep(0.3)
            return first, ws.messages
        first, replies = self.run_async(go())
        self.assertEqual(len(replies), 1)
        callback = urllib.parse.urlsplit(urllib.parse.parse_qs(urllib.parse.urlsplit(first["url"]).query)["redirect_uri"][0])
        with socket.socket() as probe:
            probe.bind((callback.hostname, callback.port))
        self.assertIsNone(self.store.get(f"{AUTH.base}/mcp"))

    def test_a_failed_discovery_is_an_error_reply(self):
        AUTH.methods = ["plain"]

        async def go():
            ws = FakeWs()
            await self.hub.mcp_sign_in(ws, {"server": "locked"})
            return await self.replies(ws, 1)
        reply = self.run_async(go())[0]
        self.assertIn("S256", reply["error"])
        self.assertEqual(reply["url"], "")


if __name__ == "__main__":
    unittest.main()
