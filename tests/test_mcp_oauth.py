import base64
import hashlib
import json
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from foxharness import permissions
from foxharness.mcp import cli, config, oauth
from foxharness.mcp.client import NEEDS_SIGN_IN, READY, McpClient
from foxharness.mcp.config import HTTP, McpConfig, OAuthSettings, ServerConfig
from foxharness.mcp.hub import McpHub
from foxharness.mcp.tokens import Credentials, TokenStore


class Auth:
    def __init__(self):
        self.reset()

    def reset(self):
        self.base = ""
        self.clients: dict[str, dict] = {}
        self.codes: dict[str, dict] = {}
        self.access: set[str] = set()
        self.refresh: dict[str, str] = {}
        self.issued = 0
        self.refuse_refresh = False
        self.registration = True
        self.methods = ["S256"]
        self.seen_tokens: list[str] = []
        self.token_requests: list[dict] = []

    def tokens(self) -> dict:
        self.issued += 1
        access, refresh = f"access-{self.issued}", f"refresh-{self.issued}"
        self.access.add(access)
        self.refresh[refresh] = access
        return {"access_token": access, "refresh_token": refresh, "token_type": "Bearer", "expires_in": 3600}


AUTH = Auth()


class FakeServers(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, data, status=200, headers=None):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path == "/.well-known/oauth-protected-resource/mcp":
            self.send_json({"resource": f"{AUTH.base}/mcp", "authorization_servers": [f"{AUTH.base}/auth"],
                            "scopes_supported": ["tools"]})
        elif path == "/.well-known/oauth-authorization-server/auth":
            metadata = {"issuer": f"{AUTH.base}/auth", "authorization_endpoint": f"{AUTH.base}/auth/authorize",
                        "token_endpoint": f"{AUTH.base}/auth/token", "code_challenge_methods_supported": AUTH.methods}
            if AUTH.registration:
                metadata["registration_endpoint"] = f"{AUTH.base}/auth/register"
            self.send_json(metadata)
        elif path == "/auth/authorize":
            q = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
            assert q["client_id"] in AUTH.clients, q
            assert q["code_challenge_method"] == "S256" and q["resource"] == f"{AUTH.base}/mcp", q
            code = f"code-{len(AUTH.codes) + 1}"
            AUTH.codes[code] = q
            self.send_response(302)
            self.send_header("Location", f"{q['redirect_uri']}?code={code}&state={q['state']}")
            self.end_headers()
        else:
            self.send_json({"error": "not_found"}, 404)

    def do_POST(self):
        if self.path == "/auth/register":
            request = json.loads(self.body())
            client_id = f"client-{len(AUTH.clients) + 1}"
            AUTH.clients[client_id] = request
            self.send_json({"client_id": client_id, "token_endpoint_auth_method": "none"}, 201)
        elif self.path == "/auth/token":
            self.token(dict(urllib.parse.parse_qsl(self.body().decode())))
        elif self.path == "/mcp":
            self.mcp()
        else:
            self.send_json({"error": "not_found"}, 404)

    def token(self, form):
        AUTH.token_requests.append(form)
        if form["grant_type"] == "authorization_code":
            grant = AUTH.codes.pop(form["code"], None)
            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
            if (grant is None or grant["code_challenge"] != challenge or grant["redirect_uri"] != form["redirect_uri"]
                    or form["resource"] != f"{AUTH.base}/mcp" or grant["client_id"] != form["client_id"]):
                self.send_json({"error": "invalid_grant"}, 400)
                return
            self.send_json(AUTH.tokens())
        elif form["grant_type"] == "refresh_token":
            if AUTH.refuse_refresh or form["refresh_token"] not in AUTH.refresh:
                self.send_json({"error": "invalid_grant", "error_description": "refresh token revoked"}, 400)
                return
            AUTH.access.discard(AUTH.refresh.pop(form["refresh_token"]))
            self.send_json(AUTH.tokens())
        else:
            self.send_json({"error": "unsupported_grant_type"}, 400)

    def mcp(self):
        message = json.loads(self.body())
        token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
        AUTH.seen_tokens.append(token)
        if token not in AUTH.access:
            self.send_json({"error": "unauthorized"}, 401, {
                "WWW-Authenticate": f'Bearer resource_metadata="{AUTH.base}/.well-known/oauth-protected-resource/mcp", '
                                    'scope="tools"'})
            return
        if "id" not in message:
            self.send_response(202)
            self.end_headers()
            return
        method = message["method"]
        if method == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "locked", "version": "1"}}
        elif method == "tools/list":
            result = {"tools": [{"name": "whoami", "description": "Say who is signed in.",
                                 "inputSchema": {"type": "object"}}]}
        else:
            result = {"content": [{"type": "text", "text": f"signed in with {token}"}]}
        self.send_json({"jsonrpc": "2.0", "id": message["id"], "result": result})


def browser(url: str) -> bool:
    urllib.request.urlopen(url, timeout=10).read()
    return True


class OAuthCase(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="fox-oauth-"))
        patcher = mock.patch.object(config.paths, "FOX_HOME", self.home)
        patcher.start()
        self.addCleanup(patcher.stop)
        AUTH.reset()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeServers)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        AUTH.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.store = TokenStore()

    def config(self, **oauth_settings) -> ServerConfig:
        return ServerConfig(name="locked", transport=HTTP, url=f"{AUTH.base}/mcp", timeout=5,
                            oauth=OAuthSettings(**oauth_settings))

    def signed_in(self, server: ServerConfig | None = None) -> dict:
        server = server or self.config()
        record = oauth.sign_in(server, show=lambda url: None, open_url=browser, seconds=10)
        self.store.save(server.url, record)
        return record

    def client(self, server: ServerConfig | None = None) -> McpClient:
        client = McpClient(server or self.config(), cwd=self.home)
        self.addCleanup(client.close)
        client.connect()
        return client


class Discovery(OAuthCase):
    def test_reads_the_challenge_header(self):
        params = oauth.challenge_params('Bearer realm="x", resource_metadata="https://a.test/m", scope=tools')
        self.assertEqual(params, {"realm": "x", "resource_metadata": "https://a.test/m", "scope": "tools"})

    def test_finds_the_authorization_server_from_the_401(self):
        protected = oauth.discover(f"{AUTH.base}/mcp", oauth.probe(self.config()))
        self.assertEqual(protected.resource, f"{AUTH.base}/mcp")
        self.assertEqual(protected.server.token_endpoint, f"{AUTH.base}/auth/token")
        self.assertEqual(protected.scopes, ("tools",))

    def test_refuses_a_server_without_s256(self):
        AUTH.methods = ["plain"]
        with self.assertRaisesRegex(oauth.OAuthError, "S256"):
            oauth.discover(f"{AUTH.base}/mcp", oauth.probe(self.config()))


class SignIn(OAuthCase):
    def test_full_sign_in_then_connect(self):
        record = self.signed_in()
        self.assertEqual(record["client"]["client_id"], "client-1")
        self.assertEqual(AUTH.clients["client-1"]["token_endpoint_auth_method"], "none")
        self.assertTrue(AUTH.clients["client-1"]["redirect_uris"][0].startswith("http://127.0.0.1:"))
        client = self.client()
        self.assertEqual(client.status, READY, client.error)
        self.assertEqual(client.call_tool("whoami", {})["content"][0]["text"], "signed in with access-1")
        log = (self.home / "logs" / "mcp" / "locked.log").read_text()
        self.assertNotIn("access-1", log)
        self.assertNotIn("refresh-1", log)

    def test_without_a_sign_in_the_server_waits_for_one(self):
        client = self.client()
        self.assertEqual(client.status, NEEDS_SIGN_IN)
        self.assertIn("fox mcp login locked", client.error)

    def test_a_preregistered_client_skips_registration(self):
        AUTH.clients["client-9"] = {}
        record = self.signed_in(self.config(client_id="client-9"))
        self.assertEqual(record["client"]["client_id"], "client-9")
        self.assertEqual(list(AUTH.clients), ["client-9"])

    def test_a_server_without_registration_explains_what_to_do(self):
        AUTH.registration = False
        with self.assertRaisesRegex(oauth.OAuthError, "client_id"):
            self.signed_in()

    def test_an_answer_from_another_sign_in_is_rejected(self):
        callback = oauth.Callback()
        try:
            urllib.request.urlopen(f"{callback.redirect_uri}?code=stolen&state=wrong", timeout=5).read()
            with self.assertRaisesRegex(oauth.OAuthError, "state mismatch"):
                callback.wait(5)
        finally:
            callback.close()

    def test_a_refusal_in_the_browser_is_reported(self):
        callback = oauth.Callback()
        try:
            urllib.request.urlopen(f"{callback.redirect_uri}?error=access_denied&state={callback.state}",
                                   timeout=5).read()
            with self.assertRaisesRegex(oauth.OAuthError, "access_denied"):
                callback.wait(5)
        finally:
            callback.close()


class Refresh(OAuthCase):
    def test_an_expiring_token_is_refreshed_before_use(self):
        record = self.signed_in()
        self.store.save(f"{AUTH.base}/mcp", {**record, "expires_at": time.time() + 5})
        client = self.client()
        self.assertEqual(client.status, READY, client.error)
        self.assertEqual(AUTH.seen_tokens[-1], "access-2")
        self.assertEqual(self.store.get(f"{AUTH.base}/mcp")["refresh_token"], "refresh-2")
        self.assertEqual(AUTH.token_requests[-1]["resource"], f"{AUTH.base}/mcp")

    def test_a_revoked_token_is_refreshed_and_the_call_retried(self):
        self.signed_in()
        client = self.client()
        AUTH.access.discard("access-1")
        self.assertEqual(client.call_tool("whoami", {})["content"][0]["text"], "signed in with access-2")

    def test_when_refresh_is_refused_the_server_needs_sign_in_again(self):
        self.signed_in()
        hub = McpHub(McpConfig(servers=(self.config(),)), cwd=self.home)
        self.addCleanup(hub.close)
        hub.settle()
        self.assertTrue(hub.owns("mcp__locked__whoami"))
        AUTH.access.clear()
        AUTH.refuse_refresh = True
        error = json.loads(hub.call("mcp__locked__whoami", {}))["error"]
        self.assertIn("fox mcp login locked", error)
        self.assertEqual(hub.clients["locked"].status, NEEDS_SIGN_IN)
        self.assertEqual(hub.tools(permissions.WORKSPACE_WRITE), [])

    def test_a_running_hub_picks_up_a_new_sign_in(self):
        hub = McpHub(McpConfig(servers=(self.config(),)), cwd=self.home)
        self.addCleanup(hub.close)
        self.assertEqual(hub.tools(permissions.WORKSPACE_WRITE), [])
        self.signed_in()
        self.assertEqual([t["name"] for t in hub.tools(permissions.WORKSPACE_WRITE)], ["mcp__locked__whoami"])

    def test_another_process_refreshing_first_is_reused(self):
        record = self.signed_in()
        credentials = Credentials(f"{AUTH.base}/mcp", self.store)
        credentials.header()
        self.store.save(f"{AUTH.base}/mcp", {**record, "access_token": "access-from-elsewhere"})
        self.assertTrue(credentials.refresh())
        self.assertEqual(len(AUTH.token_requests), 1)


class Settings(OAuthCase):
    def load(self, entry) -> McpConfig:
        path = self.home / "mcp.json"
        path.write_text(json.dumps({"mcpServers": {"s": {"type": "http", "url": "https://x.test/mcp", **entry}}}))
        with mock.patch.dict("os.environ", {"SECRET": "shh"}):
            return config.load(path)

    def test_oauth_block(self):
        server = self.load({"oauth": {"client_id": "abc", "client_secret": "${SECRET}", "scopes": ["a", "b"],
                                      "callback_port": 7777}}).servers[0]
        self.assertEqual(server.oauth, OAuthSettings(client_id="abc", client_secret="shh",
                                                     auth_method="client_secret_post", scopes=("a", "b"),
                                                     callback_port=7777))
        self.assertFalse(self.load({"oauth": False}).servers[0].oauth.enabled)
        for bad in ({"callback_port": 99999}, {"client_secret": "x"}, {"auth_method": "magic"}):
            self.assertIn("oauth", self.load({"oauth": bad}).problems[0])

    def test_a_fixed_token_turns_sign_in_off(self):
        server = ServerConfig(name="locked", transport=HTTP, url=f"{AUTH.base}/mcp", timeout=5,
                              headers={"Authorization": "Bearer nope"})
        client = self.client(server)
        self.assertEqual(client.status, "failed")
        self.assertIn("refused Fox's credentials", client.error)

    def test_cli_login_and_logout(self):
        (self.home / "mcp.json").write_text(json.dumps({"mcpServers": {"locked": {"type": "http",
                                                                                  "url": f"{AUTH.base}/mcp"}}}))
        with mock.patch("builtins.print"):
            self.assertEqual(cli.login("locked", open_url=browser), 0)
            self.assertIsNotNone(self.store.get(f"{AUTH.base}/mcp"))
            self.assertEqual(cli.logout("locked"), 0)
        self.assertIsNone(self.store.get(f"{AUTH.base}/mcp"))


if __name__ == "__main__":
    unittest.main()
