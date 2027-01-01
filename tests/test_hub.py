import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import websockets
from websockets.asyncio.client import connect

from foxharness import server
from foxharness.store import Store, project_space

FAKE = [sys.executable, str(ROOT / "tests" / "fake_worker.py")]
WAIT = 15


class Client:
    def __init__(self, ws):
        self.ws = ws
        self.seen: list[dict] = []

    async def send(self, **msg):
        await self.ws.send(json.dumps(msg))

    async def until(self, match, timeout=WAIT) -> dict:
        for message in self.seen:
            if match(message):
                self.seen.remove(message)
                return message
        async with asyncio.timeout(timeout):
            while True:
                message = json.loads(await self.ws.recv())
                if match(message):
                    return message
                self.seen.append(message)

    async def event(self, session_id, event_type, **fields) -> dict:
        return await self.until(lambda m: m.get("session_id") == session_id and m.get("type") == event_type
                                and all(m.get(k) == v for k, v in fields.items()))

    async def start(self, workspace=None, **extra) -> str:
        await self.send(type="start_session", task="do it", model_key="fake", mode="agent",
                        **({"workspace": str(workspace)} if workspace else {}), **extra)
        reply = await self.until(lambda m: m.get("type") in ("session_started", "error") and "seq" not in m)
        if reply["type"] == "error":
            raise AssertionError(reply["message"])
        return reply["session_id"]

    def pid(self, message) -> int:
        return int(message["text"].split()[1])


class HubCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.project_a, self.project_b = base / "shop", base / "api"
        self.project_a.mkdir()
        self.project_b.mkdir()
        self.db = base / "fox.db"
        self.store = Store.open(self.db)
        self.hub = server.Hub(self.store, db_path=self.db, default_workspace=self.project_a, log_dir=base / "logs",
                              worker_command=FAKE)
        self.server = await websockets.serve(self.hub.handler, "localhost", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        self.clients: list[Client] = []

    async def asyncTearDown(self):
        await self.hub.shutdown()
        for client in self.clients:
            await client.ws.close()
        self.server.close()
        await self.server.wait_closed()
        self.store.close()

    async def client(self) -> Client:
        client = Client(await connect(f"ws://localhost:{self.port}", max_size=None))
        self.clients.append(client)
        return client


class WorkspaceNotice(HubCase):
    async def test_the_notice_goes_to_the_first_project_list_only(self):
        notice = "home is too broad to work in, so Fox opened your last project, shop."
        self.hub.notice = notice
        first, second = await self.client(), await self.client()
        await first.send(type="list_projects")
        self.assertEqual((await first.until(lambda m: m.get("type") == "projects"))["notice"], notice)
        await second.send(type="list_projects")
        self.assertIsNone((await second.until(lambda m: m.get("type") == "projects"))["notice"])


class LaunchFolder(HubCase):
    async def test_the_folder_an_app_was_launched_in_is_its_project(self):
        tui = await self.client()
        await tui.send(type="list_projects", here=str(self.project_b))
        reply = await tui.until(lambda m: m.get("type") == "projects")
        self.assertEqual((reply["current"], reply["notice"]), (str(self.project_b), None))

    async def test_a_folder_that_is_gone_falls_back_to_the_hubs_and_says_why(self):
        tui = await self.client()
        await tui.send(type="list_projects", here=str(self.project_b / "gone"))
        reply = await tui.until(lambda m: m.get("type") == "projects")
        self.assertEqual(reply["current"], str(self.project_a))
        self.assertIn("does not exist", reply["notice"])
        self.assertIn("so Fox opened shop", reply["notice"])


class CheckFolder(HubCase):
    async def ask(self, **msg) -> dict:
        tui = await self.client()
        await tui.send(type="check_folder", **msg)
        return await tui.until(lambda m: m.get("type") == "folder")

    async def test_a_project_folder_is_fine(self):
        reply = await self.ask(path=str(self.project_b))
        self.assertEqual((reply["path"], reply["missing"], reply["error"]), (str(self.project_b), False, None))

    async def test_a_missing_folder_is_reported_then_made_on_request(self):
        target = self.project_b / "new" / "site"
        reply = await self.ask(path=str(target))
        self.assertTrue(reply["missing"])
        self.assertIn("does not exist", reply["error"])
        self.assertFalse(target.exists())
        reply = await self.ask(path=str(target), create=True)
        self.assertEqual((reply["path"], reply["error"]), (str(target), None))
        self.assertTrue(target.is_dir())

    async def test_a_file_a_relative_path_and_home_are_refused(self):
        note = self.project_b / "notes.txt"
        note.write_text("x", encoding="utf-8")
        for path, words in ((note, "not a directory"), ("api", "not a full path"), (Path.home(), "home directory")):
            reply = await self.ask(path=str(path), create=True)
            self.assertIn(words, reply["error"])
            self.assertFalse(reply["missing"])
        self.assertFalse((self.project_a / "api").exists())


class KeyCase(HubCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        roster = self.project_a.parent / "roster.json"
        patches = [mock.patch.object(server.rosters, "ROSTER_FILE", roster),
                   mock.patch.object(server.vault, "set_key"),
                   mock.patch.object(server.vault, "validate_key", return_value=True)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    async def models(self, tui, **msg) -> dict:
        await tui.send(**msg)
        return await tui.until(lambda m: m.get("type") in ("models", "error"))


class Keys(KeyCase):
    async def test_the_model_list_says_who_sells_each_model(self):
        reply = await self.models(await self.client(), type="list_models")
        providers = {p["id"]: p for p in reply["providers"]}
        self.assertTrue(providers["openrouter"]["sign_in"])
        self.assertFalse(providers["zai"]["sign_in"])
        self.assertEqual(providers["zai"]["key_page"], "https://z.ai/manage-apikey/apikey-list")
        owners = {e["model_key"]: e["provider"] for e in reply["models"]}
        self.assertEqual((owners["nemotron-super"], owners["kimi-k2"], owners["zai/glm-5.4"]),
                         ("openrouter", "moonshot", "zai"))
        self.assertIsNone(reply["default_chat"])

    async def test_choosing_a_default_model_saves_it_in_the_roster(self):
        tui = await self.client()
        reply = await self.models(tui, type="set_default_chat", model_key="zai/glm-5.4")
        self.assertEqual(reply["default_chat"], "zai/glm-5.4")
        self.assertEqual(server.rosters.load().default_chat, "zai/glm-5.4")
        reply = await self.models(tui, type="set_default_chat", model_key="no-such-model")
        self.assertIn("isn't a model Fox knows", reply["message"])

    async def test_signing_in_saves_the_openrouter_key(self):
        tui = await self.client()
        with mock.patch.object(server.signin, "exchange", return_value="sk-or-new") as exchange:
            await tui.send(type="sign_in", provider="openrouter")
            started = await tui.until(lambda m: m.get("type") == "sign_in")
            callback = urllib.parse.parse_qs(urllib.parse.urlsplit(started["url"]).query)["callback_url"][0]
            await asyncio.to_thread(urllib.request.urlopen, callback.replace("localhost", "127.0.0.1") + "?code=c0de")
            await tui.until(lambda m: m.get("type") == "models")
        self.assertEqual(exchange.call_args.args[0], "c0de")
        model_key, value = server.vault.set_key.call_args.args
        self.assertEqual((server.MODEL_REGISTRY[model_key]["env_key"], value), ("OPENROUTER_API_KEY", "sk-or-new"))

    async def test_a_failed_sign_in_says_why(self):
        tui = await self.client()
        refused = server.signin.SignInError("OpenRouter refused the sign-in (403)")
        with mock.patch.object(server.signin, "exchange", side_effect=refused):
            await tui.send(type="sign_in", provider="openrouter")
            started = await tui.until(lambda m: m.get("type") == "sign_in")
            callback = urllib.parse.parse_qs(urllib.parse.urlsplit(started["url"]).query)["callback_url"][0]
            await asyncio.to_thread(urllib.request.urlopen, callback.replace("localhost", "127.0.0.1") + "?code=c0de")
            failed = await tui.until(lambda m: m.get("type") == "sign_in" and m["error"])
        self.assertIn("refused", failed["error"])
        server.vault.set_key.assert_not_called()

    async def test_cancelling_stops_listening_for_the_browser(self):
        tui = await self.client()
        await tui.send(type="sign_in", provider="openrouter")
        started = await tui.until(lambda m: m.get("type") == "sign_in")
        await tui.send(type="sign_in", cancel=True)
        callback = urllib.parse.parse_qs(urllib.parse.urlsplit(started["url"]).query)["callback_url"][0]
        for _ in range(50):
            try:
                await asyncio.to_thread(urllib.request.urlopen, callback.replace("localhost", "127.0.0.1"), None, 1)
            except urllib.error.HTTPError:
                await asyncio.sleep(0.05)
            except (urllib.error.URLError, OSError):
                break
        else:
            self.fail("still listening after cancel")
        self.assertIsNone(self.hub.signing_in)


class Endpoints(KeyCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.addCleanup(server.reload_endpoints)
        patches = [mock.patch.object(server.endpoints, "ENDPOINTS_FILE", self.project_a.parent / "endpoints.json"),
                   mock.patch.object(server.endpoints, "discover",
                                     return_value=("http://localhost:11434/v1", ["llama3.1:8b", "qwen3:14b"])),
                   mock.patch.object(server.vault, "clear_key")]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    async def add(self, tui, key: str = "") -> dict:
        return await self.models(tui, type="add_endpoint", id="ollama", name="Ollama",
                                 base_url="http://localhost:11434", key=key)

    async def test_an_added_endpoint_lists_its_models_under_it(self):
        reply = await self.add(await self.client())
        endpoint = next(p for p in reply["providers"] if p["id"] == "ollama")
        self.assertEqual((endpoint["name"], endpoint["custom"], endpoint["base_url"]),
                         ("Ollama", True, "http://localhost:11434/v1"))
        mine = {e["model_key"]: e for e in reply["models"] if e["provider"] == "ollama"}
        self.assertEqual(set(mine), {"ollama/llama3.1:8b", "ollama/qwen3:14b"})
        self.assertEqual((mine["ollama/qwen3:14b"]["price"], mine["ollama/qwen3:14b"]["validated"]), ("free", True))
        self.assertEqual(server.vault.set_key.call_args.args[1], "none")
        self.assertEqual(server.endpoints.discover.call_args.args, ("http://localhost:11434", "none"))

    async def test_a_typed_key_is_used_and_saved(self):
        await self.add(await self.client(), key="sk-local")
        self.assertEqual(server.endpoints.discover.call_args.args[1], "sk-local")
        self.assertEqual(server.vault.set_key.call_args.args[1], "sk-local")

    async def test_an_endpoint_that_cant_be_reached_says_why(self):
        server.endpoints.discover.side_effect = server.endpoints.EndpointError("nothing answered at x")
        reply = await self.add(await self.client())
        self.assertEqual(reply, {"type": "error", "message": "nothing answered at x"})
        self.assertFalse(any(k.startswith("ollama/") for k in server.MODEL_REGISTRY))
        server.vault.set_key.assert_not_called()

    async def test_removing_an_endpoint_drops_its_models_and_key(self):
        tui = await self.client()
        await self.add(tui)
        reply = await self.models(tui, type="remove_endpoint", id="ollama")
        self.assertFalse(any(p["id"] == "ollama" for p in reply["providers"]))
        self.assertFalse(any(e["provider"] == "ollama" for e in reply["models"]))
        server.vault.clear_key.assert_called_once_with("ENDPOINT_OLLAMA_KEY")


class IdleExit(HubCase):
    async def test_with_no_app_connected_the_hub_goes_idle(self):
        await asyncio.wait_for(self.hub.wait_idle(0.5), WAIT)

    async def test_a_connected_app_keeps_the_hub_up_until_it_leaves(self):
        tui = await self.client()
        await tui.send(type="list_projects")
        await tui.until(lambda m: m.get("type") == "projects")
        idle = asyncio.create_task(self.hub.wait_idle(0.5))
        await asyncio.sleep(1.5)
        self.assertFalse(idle.done())
        await tui.ws.close()
        await asyncio.wait_for(idle, WAIT)


class StartingAndRouting(HubCase):
    async def test_start_replies_with_workspace_and_events_carry_seq(self):
        tui = await self.client()
        await tui.send(type="start_session", task="do it", model_key="fake", mode="agent")
        reply = await tui.until(lambda m: m.get("type") == "session_started")
        self.assertEqual(reply["workspace"], str(self.project_a.resolve()))
        turn = await tui.event(reply["session_id"], "agent_turn")
        self.assertGreater(turn["seq"], 1)

    async def test_attachments_travel_as_paths(self):
        tui = await self.client()
        shot = str(self.project_a / "shot.png")
        session = await tui.start(attachments=[shot, shot])
        started = await tui.until(lambda m: m.get("type") == "session_started" and "seq" in m)
        self.assertEqual(started["attachments"], [{"path": shot}])
        await tui.event(session, "awaiting_input")
        await tui.send(type="human_message", session_id=session, content="look", attachments=[shot])
        await tui.event(session, "agent_turn", text=f"echo look +{shot}")
        for bad in ("shot.png", ["shot.png"], [1]):
            await tui.send(type="human_message", session_id=session, content="look", attachments=bad)
            self.assertIn("full file paths", (await tui.until(lambda m: m.get("type") == "error"))["message"])

    async def test_events_go_to_watchers_and_status_goes_to_everyone(self):
        tui, other = await self.client(), await self.client()
        await other.send(type="list_projects")
        await other.until(lambda m: m.get("type") == "projects")
        session_id = await tui.start()
        await tui.event(session_id, "awaiting_input")
        idle = await other.until(lambda m: m.get("type") == "session_status" and m["status"] == "idle")
        self.assertEqual((idle["session_id"], idle["workspace"]), (session_id, str(self.project_a.resolve())))
        self.assertTrue(idle["task"])
        self.assertFalse([m for m in other.seen if m.get("type") == "agent_turn"])

    async def test_two_workers_and_messages_reach_the_right_one(self):
        tui = await self.client()
        a, b = await tui.start(self.project_a), await tui.start(self.project_b)
        pid_a = tui.pid(await tui.event(a, "agent_turn"))
        pid_b = tui.pid(await tui.event(b, "agent_turn"))
        self.assertNotEqual(pid_a, pid_b)
        await tui.send(type="human_message", session_id=b, content="hello b")
        await tui.until(lambda m: m.get("type") == "human_message_queued" and m["session_id"] == b)
        self.assertEqual((await tui.event(b, "agent_turn", text="echo hello b"))["session_id"], b)
        await tui.send(type="approval_response", session_id=a, request_id="r1", approved=True)
        await tui.event(a, "agent_turn", text="approved=True")

    async def test_a_side_chat_runs_in_its_parents_worker(self):
        tui = await self.client()
        parent = await tui.start()
        pid = tui.pid(await tui.event(parent, "agent_turn"))
        side = await tui.start(parent_session_id=parent)
        self.assertEqual(tui.pid(await tui.event(side, "agent_turn")), pid)
        self.assertEqual(self.store.session(side)["parent_id"], parent)

    async def test_a_chat_in_a_second_project_with_shared_memory(self):
        tui = await self.client()
        private = await tui.start()
        await tui.event(private, "awaiting_input")
        await tui.send(type="start_session", task="do it", model_key="fake", mode="agent",
                       workspace=str(self.project_b), shared_memory=True)
        reply = await tui.until(lambda m: m.get("type") == "session_started" and "seq" not in m)
        shared = reply["session_id"]
        self.assertEqual((reply["workspace"], reply["shared_memory"]), (str(self.project_b.resolve()), True))
        status = await tui.until(lambda m: m.get("type") == "session_status" and m["session_id"] == shared)
        self.assertTrue(status["shared_memory"])
        await tui.event(shared, "awaiting_input")
        self.assertEqual(self.store.session(shared)["memory_space"], project_space(self.project_b))
        self.assertEqual(self.store.session(private)["memory_space"], private)
        side = await tui.start(parent_session_id=shared)
        side_status = await tui.until(lambda m: m.get("type") == "session_status" and m["session_id"] == side)
        self.assertTrue(side_status["shared_memory"])
        await tui.send(type="list_sessions")
        rows = {s["session_id"]: s for s in (await tui.until(lambda m: m.get("type") == "sessions"))["sessions"]}
        self.assertTrue(rows[shared]["shared_memory"])
        self.assertFalse(rows[private]["shared_memory"])
        self.assertEqual(rows[shared]["workspace"], str(self.project_b.resolve()))

    async def test_bad_workspace_and_unknown_sessions_are_errors(self):
        tui = await self.client()
        with self.assertRaises(AssertionError):
            await tui.start(self.project_a / "missing")
        for msg in ({"type": "human_message", "session_id": "nope", "content": "x"},
                    {"type": "end_session", "session_id": "nope"},
                    {"type": "kill_session", "session_id": "nope"},
                    {"type": "start_session", "task": "x", "parent_session_id": "nope"}):
            await tui.send(**msg)
            error = await tui.until(lambda m: m.get("type") == "error")
            self.assertIn("nope", error["message"])

    async def test_end_session_ends_it_and_the_worker_exits(self):
        tui = await self.client()
        session_id = await tui.start()
        await tui.event(session_id, "awaiting_input")
        await tui.send(type="end_session", session_id=session_id)
        await tui.until(lambda m: m.get("type") == "end_session_queued")
        ended = await tui.event(session_id, "session_ended")
        self.assertEqual(ended["status"], "done")
        async with asyncio.timeout(WAIT):
            while self.hub._live_worker(session_id) is not None or self.hub.workers:
                await asyncio.sleep(0.05)


class Failures(HubCase):
    async def test_a_crashed_worker_fails_only_its_own_session(self):
        tui = await self.client()
        a, b = await tui.start(self.project_a), await tui.start(self.project_b)
        await tui.event(a, "awaiting_input")
        await tui.event(b, "awaiting_input")
        await tui.send(type="human_message", session_id=a, content="crash")
        ended = await tui.event(a, "session_ended")
        self.assertEqual((ended["status"], ended["final_text"]), ("interrupted", "worker exited with code 3"))
        self.assertEqual(self.store.session(a)["status"], "interrupted")
        await tui.send(type="human_message", session_id=b, content="still here?")
        await tui.event(b, "agent_turn", text="echo still here?")

    async def test_a_worker_that_never_gets_ready_fails_the_start(self):
        with mock.patch.dict(os.environ, {"FAKE_WORKER": "never_ready"}), \
                mock.patch.object(server, "READY_TIMEOUT_SECONDS", 1):
            tui = await self.client()
            session_id = await tui.start()
            error = await tui.event(session_id, "error")
            ended = await tui.event(session_id, "session_ended")
        self.assertIn("no ready line", error["message"])
        self.assertTrue(ended["final_text"].startswith("worker failed to start"))
        self.assertEqual(self.store.session(session_id)["status"], "failed")

    async def test_a_start_failure_reports_the_end_of_the_workers_log(self):
        with mock.patch.dict(os.environ, {"FAKE_WORKER": "die_at_start"}):
            tui = await self.client()
            session_id = await tui.start()
            ended = await tui.event(session_id, "session_ended")
        self.assertIn("exited with code 7", ended["final_text"])
        self.assertIn("fake worker could not start", ended["final_text"])

    async def test_kill_session_stops_the_worker(self):
        tui = await self.client()
        session_id = await tui.start()
        await tui.event(session_id, "awaiting_input")
        await tui.send(type="kill_session", session_id=session_id)
        await tui.until(lambda m: m.get("type") == "kill_session_done")
        self.assertEqual(self.store.session(session_id)["final_text"], "killed")

    async def test_startup_marks_sessions_left_running_as_interrupted(self):
        self.store.append_event("old", "session_started", {
            "task": "t", "workspace": str(self.project_a), "mode": "agent", "permission_mode": "workspace-write",
            "model_key": None, "parent_id": None})
        self.assertEqual(self.hub.mark_interrupted(), ["old"])
        row = self.store.session("old")
        self.assertEqual((row["status"], row["final_text"]), ("interrupted", "interrupted: server restarted"))
        self.assertEqual(len(self.store.session_view("old")["turns"]), 2)

    async def test_shutdown_stops_every_worker_and_records_the_interruption(self):
        tui = await self.client()
        a, b = await tui.start(self.project_a), await tui.start(self.project_b)
        await tui.event(a, "awaiting_input")
        await tui.event(b, "awaiting_input")
        await self.hub.shutdown()
        rows = [self.store.session(s) for s in (a, b)]
        self.assertEqual({(r["status"], r["final_text"]) for r in rows}, {("interrupted", "interrupted: server stopped")})
        self.assertEqual(self.hub.workers, {})


class Relay(HubCase):
    async def test_a_two_megabyte_event_and_junk_lines_survive_the_pipe(self):
        tui = await self.client()
        session_id = await tui.start()
        await tui.event(session_id, "awaiting_input")
        await tui.send(type="human_message", session_id=session_id, content="big")
        big = await tui.until(lambda m: m.get("type") == "agent_turn" and len(m.get("text", "")) > 1000)
        self.assertEqual(len(big["text"]), 2 * 1024 * 1024)
        await tui.send(type="human_message", session_id=session_id, content="noise")
        await tui.event(session_id, "agent_turn", text="echo noise")

    async def test_saving_a_key_tells_live_workers_to_reload(self):
        tui = await self.client()
        session_id = await tui.start()
        await tui.event(session_id, "awaiting_input")
        with mock.patch.object(server.vault, "set_key"), mock.patch.object(server.vault, "validate_key"):
            await tui.send(type="set_model_key", model_key="nemotron-super", value="not-a-real-key")
            await tui.until(lambda m: m.get("type") == "models")
        await tui.event(session_id, "agent_turn", text="keys reloaded")


class Listing(HubCase):
    async def test_projects_merge_spellings_and_sessions_know_what_is_live(self):
        tui = await self.client()
        live = await tui.start(self.project_a)
        await tui.event(live, "awaiting_input")
        self.store.append_event("older", "session_started", {
            "task": "t", "workspace": str(self.project_a).upper(), "mode": "agent",
            "permission_mode": "workspace-write", "model_key": None, "parent_id": None})
        self.store.append_event("older", "session_ended", {"task_id": None, "status": "done", "final_text": "ok"})
        await tui.send(type="list_projects", limit=5)
        projects = await tui.until(lambda m: m.get("type") == "projects")
        self.assertEqual(projects["current"], str(self.project_a))
        expected = 1 if sys.platform == "win32" else 2
        self.assertEqual(len(projects["projects"]), expected)
        await tui.send(type="list_sessions", project=str(self.project_a))
        sessions = (await tui.until(lambda m: m.get("type") == "sessions"))["sessions"]
        live_flags = {s["session_id"]: s["live"] for s in sessions}
        self.assertTrue(live_flags[live])
        self.assertEqual({s["session_id"]: s["status"] for s in sessions}[live], "idle")
        if sys.platform == "win32":
            self.assertFalse(live_flags["older"])


class HubImports(unittest.TestCase):
    def test_the_hub_loads_no_agent_code_and_no_sdk(self):
        probe = ("import sys\nfrom foxharness import server\n"
                 "names = ('foxharness.agent', 'foxharness.orchestration.orchestrator', 'foxharness.memory', 'foxharness.approval', 'foxharness.injection', "
                 "'google.genai', 'openai', 'anthropic')\n"
                 "print(','.join(n for n in names if n in sys.modules))")
        out = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, capture_output=True, text=True,
                             check=True)
        self.assertEqual(out.stdout.strip(), "")



class SurvivalCase(HubCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        survive = mock.patch.dict(os.environ, {"FAKE_WORKER_SURVIVES": "1"})
        survive.start()
        self.addCleanup(survive.stop)
        self.hub.keep_workers = True
        self.later: list = []

    async def asyncTearDown(self):
        for hub in [self.hub, *self.later]:
            hub.keep_workers = False
            await hub.shutdown()
        for row in self.store.workers():
            server.transport.terminate(row["pid"])
        await super().asyncTearDown()

    async def stored(self, session_id, match, timeout=WAIT) -> dict:
        async with asyncio.timeout(timeout):
            while True:
                for event in self.store.events(session_id):
                    if match(event):
                        return event
                await asyncio.sleep(0.05)

    async def restart(self) -> tuple["server.Hub", "Client", dict]:
        await self.hub.shutdown()
        self.server.close()
        await self.server.wait_closed()
        hub = server.Hub(self.store, db_path=self.db, default_workspace=self.project_a, log_dir=self.db.parent / "logs",
                         worker_command=FAKE, keep_workers=True)
        self.later.append(hub)
        started = await hub.start()
        self.server = await websockets.serve(hub.handler, "localhost", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return hub, await self.client(), started



class SurvivingTheHub(SurvivalCase):
    async def test_a_new_hub_adopts_a_running_worker(self):
        tui = await self.client()
        session_id = await tui.start()
        pid = tui.pid(await tui.event(session_id, "agent_turn"))
        await tui.event(session_id, "awaiting_input")
        hub, tui, started = await self.restart()
        self.assertEqual(started["adopted"], [session_id])
        self.assertEqual(started["interrupted"], [])
        await tui.send(type="attach_session", session_id=session_id)
        await tui.until(lambda m: m.get("type") == "attached")
        await tui.send(type="human_message", session_id=session_id, content="still there?")
        self.assertEqual((await tui.event(session_id, "agent_turn", text="echo still there?"))["session_id"],
                         session_id)
        self.assertEqual(self.store.worker(session_id)["pid"], pid)
        await tui.event(session_id, "awaiting_input")
        self.assertEqual(hub.sessions[session_id].status, "idle")

    async def test_a_worker_that_died_while_the_hub_was_down_resumes_if_it_was_mid_run(self):
        with mock.patch.dict(os.environ, {"FAKE_WORKER_HOLD": "1"}):
            tui = await self.client()
            session_id = await tui.start()
            pid = tui.pid(await tui.event(session_id, "agent_turn"))
            await self.hub.shutdown()
            server.transport.terminate(pid)
            while server.transport.pid_alive(pid):
                await asyncio.sleep(0.05)
            hub, tui, started = await self.restart()
        self.assertEqual(started["resumed"], [session_id])
        resumed = await self.stored(session_id, lambda e: e["type"] == "agent_turn"
                                    and str(e["payload"].get("text", "")).startswith("resumed by"))
        self.assertNotEqual(int(resumed["payload"]["text"].split()[-1]), pid)
        self.assertEqual(self.store.session(session_id)["status"], "running")

    async def test_an_idle_chat_whose_worker_died_waits_for_your_message(self):
        tui = await self.client()
        session_id = await tui.start()
        pid = tui.pid(await tui.event(session_id, "agent_turn"))
        await tui.event(session_id, "awaiting_input")
        await self.hub.shutdown()
        server.transport.terminate(pid)
        while server.transport.pid_alive(pid):
            await asyncio.sleep(0.05)
        hub, tui, started = await self.restart()
        self.assertEqual((started["interrupted"], started["resumed"]), ([session_id], []))
        await tui.send(type="attach_session", session_id=session_id)
        await tui.until(lambda m: m.get("type") == "attached")
        await tui.send(type="human_message", session_id=session_id, content="hello again")
        await tui.until(lambda m: m.get("type") == "human_message_queued")
        await tui.event(session_id, "agent_turn", text="echo hello again")
        self.assertEqual(self.store.session(session_id)["status"], "running")

    async def test_a_worker_that_dies_mid_run_under_a_live_hub_comes_back_by_itself(self):
        with mock.patch.dict(os.environ, {"FAKE_WORKER_HOLD": "1"}):
            tui = await self.client()
            session_id = await tui.start()
            pid = tui.pid(await tui.event(session_id, "agent_turn"))
            server.transport.terminate(pid)
            await tui.event(session_id, "session_ended", status="interrupted")
            resumed = await self.stored(session_id, lambda e: e["type"] == "agent_turn"
                                        and str(e["payload"].get("text", "")).startswith("resumed by"))
        self.assertNotEqual(int(resumed["payload"]["text"].split()[-1]), pid)

    async def connected_worker(self, session_id):
        async with asyncio.timeout(WAIT):
            while True:
                worker = self.hub._live_worker(session_id)
                if worker is not None and worker.ready.is_set() and worker.alive and worker.writer is not None:
                    return worker
                await asyncio.sleep(0.05)

    async def test_a_worker_that_keeps_dying_is_not_resumed_forever(self):
        with mock.patch.dict(os.environ, {"FAKE_WORKER_HOLD": "1"}):
            tui = await self.client()
            session_id = await tui.start()
            await tui.event(session_id, "agent_turn")
            for _ in range(server.AUTO_RESUMES + 1):
                worker = await self.connected_worker(session_id)
                server.transport.terminate(worker.pid)
                await asyncio.wait_for(worker.exited.wait(), WAIT)
            await asyncio.sleep(1)
        self.assertIsNone(self.hub._live_worker(session_id))
        self.assertIsNone(self.store.worker(session_id))
        self.assertEqual(self.store.session(session_id)["status"], "interrupted")
        self.assertEqual(len(self.hub.auto_resumed[session_id]), server.AUTO_RESUMES)

    async def test_stop_pauses_everything_and_a_restart_leaves_it_paused(self):
        tui = await self.client()
        session_id = await tui.start()
        await tui.event(session_id, "awaiting_input")
        stopped = await self.hub.stop_workers()
        self.assertEqual(stopped, [session_id])
        self.assertEqual(self.store.session(session_id)["status"], "paused")
        self.assertEqual(self.store.workers(), [])
        hub, tui, started = await self.restart()
        self.assertEqual(started, {"adopted": [], "interrupted": [], "resumed": []})




class DeletingChats(HubCase):
    async def test_deleting_a_running_chat_stops_it_and_tells_every_window(self):
        tui, other = await self.client(), await self.client()
        await other.send(type="list_projects")
        await other.until(lambda m: m.get("type") == "projects")
        session_id = await tui.start()
        pid = tui.pid(await tui.event(session_id, "agent_turn"))
        await tui.send(type="delete_session", session_id=session_id)
        done = await tui.until(lambda m: m.get("type") == "delete_session_done")
        self.assertEqual(done["session_ids"], [session_id])
        removed = await other.until(lambda m: m.get("type") == "session_removed")
        self.assertEqual((removed["session_ids"], removed["reason"]), ([session_id], "deleted"))
        self.assertIsNone(self.store.session(session_id))
        self.assertFalse(server.transport.pid_alive(pid))
        self.assertFalse((self.db.parent / "logs" / f"worker-{session_id}.log").exists())

    async def test_archive_hides_a_stopped_chat_and_unarchive_brings_it_back(self):
        tui = await self.client()
        session_id = await tui.start()
        await tui.event(session_id, "awaiting_input")
        await tui.send(type="archive_session", session_id=session_id)
        refused = await tui.until(lambda m: m.get("type") == "error")
        self.assertIn("still running", refused["message"])
        await tui.send(type="end_session", session_id=session_id)
        await tui.event(session_id, "session_ended")
        await tui.send(type="archive_session", session_id=session_id)
        await tui.until(lambda m: m.get("type") == "session_removed" and m["reason"] == "archived")
        await tui.send(type="list_sessions")
        listed = await tui.until(lambda m: m.get("type") == "sessions")
        self.assertEqual(listed["sessions"], [])
        await tui.send(type="list_sessions", include_archived=True)
        listed = await tui.until(lambda m: m.get("type") == "sessions")
        self.assertTrue(listed["sessions"][0]["archived"])
        await tui.send(type="archive_session", session_id=session_id, archived=False)
        await tui.until(lambda m: m.get("type") == "archive_session_done")
        await tui.send(type="list_sessions")
        listed = await tui.until(lambda m: m.get("type") == "sessions")
        self.assertEqual([r["session_id"] for r in listed["sessions"]], [session_id])

    async def test_clean_up_previews_then_deletes_every_stopped_chat_in_the_project(self):
        tui = await self.client()
        running = await tui.start()
        await tui.event(running, "awaiting_input")
        stopped = []
        for _ in range(3):
            session_id = await tui.start()
            await tui.event(session_id, "awaiting_input")
            await tui.send(type="end_session", session_id=session_id)
            await tui.event(session_id, "session_ended")
            stopped.append(session_id)
        elsewhere = await tui.start(self.project_b)
        await tui.event(elsewhere, "awaiting_input")
        await tui.send(type="end_session", session_id=elsewhere)
        await tui.event(elsewhere, "session_ended")
        await tui.send(type="clean_sessions", project=str(self.project_a), dry_run=True)
        preview = await tui.until(lambda m: m.get("type") == "clean_sessions_preview")
        self.assertEqual((preview["count"], sorted(preview["session_ids"])), (3, sorted(stopped)))
        self.assertIsNotNone(self.store.session(stopped[0]))
        await tui.send(type="clean_sessions", project=str(self.project_a))
        done = await tui.until(lambda m: m.get("type") == "clean_sessions_done")
        self.assertEqual(sorted(done["session_ids"]), sorted(stopped))
        self.assertEqual({r["session_id"] for r in self.store.sessions()}, {running, elsewhere})


SCRIPTED = [sys.executable, str(ROOT / "tests" / "scripted_worker.py")]


class RealWorkerOverTheSocket(SurvivalCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        env = mock.patch.dict(os.environ, {"SCRIPT_SHOWS_HISTORY": "1", "FOX_WORKER_IDLE_SECONDS": "2"})
        env.start()
        self.addCleanup(env.stop)
        self.hub.worker_command = SCRIPTED

    async def restart(self):
        hub, tui, started = await super().restart()
        hub.worker_command = SCRIPTED
        return hub, tui, started

    async def test_the_real_worker_survives_a_restart_then_pauses_when_idle_and_comes_back(self):
        tui = await self.client()
        session_id = await tui.start()
        first = await tui.event(session_id, "agent_turn")
        self.assertEqual(first["text"], "saw 1 turns, last: do it")
        pid = self.store.worker(session_id)["pid"]
        hub, tui, started = await self.restart()
        self.assertEqual(started["adopted"], [session_id])
        await tui.send(type="attach_session", session_id=session_id)
        await tui.until(lambda m: m.get("type") == "attached")
        await tui.send(type="human_message", session_id=session_id, content="still you?")
        second = await tui.event(session_id, "agent_turn")
        self.assertEqual(second["text"], "saw 3 turns, last: [Message from human]: still you?")
        ended = await tui.until(lambda m: m.get("session_id") == session_id and m.get("type") == "session_ended",
                                timeout=30)
        self.assertEqual((ended["status"], ended["final_text"]), ("paused", "paused: idle"))
        while server.transport.pid_alive(pid):
            await asyncio.sleep(0.05)
        await tui.send(type="human_message", session_id=session_id, content="and now?")
        third = await tui.until(lambda m: m.get("session_id") == session_id and m.get("type") == "agent_turn",
                                timeout=30)
        self.assertEqual(third["text"], "saw 6 turns, last: [Message from human]: and now?")
        self.assertNotEqual(self.store.worker(session_id)["pid"], pid)


if __name__ == "__main__":
    unittest.main()
