import asyncio
import base64
import hashlib
import io
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness.config import roster as rosters
from foxharness.config import signin


def visit(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url.replace("localhost", "127.0.0.1"), timeout=5) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, ""


class Flow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.flow = signin.SignIn()
        self.addAsyncCleanup(self.flow.close)
        url = await self.flow.open()
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        self.query = {k: v[0] for k, v in query.items()}
        self.callback = self.query["callback_url"]

    def test_the_link_asks_openrouter_to_call_back_on_this_machine(self):
        self.assertTrue(self.flow.url.startswith(signin.AUTH_URL + "?"))
        self.assertRegex(self.callback, r"^http://localhost:\d+/callback/[\w-]+$")
        expected = base64.urlsafe_b64encode(hashlib.sha256(self.flow.verifier.encode()).digest()).rstrip(b"=")
        self.assertEqual(self.query["code_challenge"], expected.decode())
        self.assertEqual(self.query["code_challenge_method"], "S256")

    async def test_the_code_from_the_browser_is_handed_over(self):
        status, page = await asyncio.to_thread(visit, self.callback + "?code=abc123")
        self.assertEqual(status, 200)
        self.assertIn("Fox has your OpenRouter key", page)
        self.assertEqual(await self.flow.wait(1), "abc123")

    async def test_a_guessed_path_or_a_missing_code_is_ignored(self):
        port = urllib.parse.urlsplit(self.callback).port
        for url in (f"http://localhost:{port}/callback/guess?code=evil", self.callback):
            status, _ = await asyncio.to_thread(visit, url)
            self.assertEqual(status, 404)
        self.assertFalse(self.flow.code.done())

    async def test_no_answer_in_time_is_an_error(self):
        with self.assertRaisesRegex(signin.SignInError, "no answer from the browser"):
            await self.flow.wait(0.1)


class Exchange(unittest.TestCase):
    def answer(self, body: dict):
        return mock.patch.object(signin.urllib.request, "urlopen",
                                 return_value=io.BytesIO(json.dumps(body).encode()))

    def test_the_code_and_verifier_buy_a_key(self):
        with self.answer({"key": "sk-or-new"}) as urlopen:
            self.assertEqual(signin.exchange("abc", "verifier"), "sk-or-new")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, signin.EXCHANGE_URL)
        self.assertEqual(json.loads(request.data),
                         {"code": "abc", "code_verifier": "verifier", "code_challenge_method": "S256"})

    def test_a_refusal_or_an_empty_answer_is_an_error(self):
        refused = urllib.error.HTTPError(signin.EXCHANGE_URL, 403, "Forbidden", {}, None)
        with mock.patch.object(signin.urllib.request, "urlopen", side_effect=refused):
            with self.assertRaisesRegex(signin.SignInError, "refused the sign-in \\(403\\)"):
                signin.exchange("abc", "verifier")
        with self.answer({}):
            with self.assertRaisesRegex(signin.SignInError, "without a key"):
                signin.exchange("abc", "verifier")


class DefaultChat(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "fox" / "roster.json"

    def test_a_new_roster_gets_just_the_default(self):
        rosters.set_default_chat("zai/glm-5.4", self.path)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), {"default_chat": "zai/glm-5.4"})

    def test_the_rest_of_the_roster_is_kept(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({"default_chat": "kimi-k2", "notes": {"kimi-k2": "slow"}}), encoding="utf-8")
        rosters.set_default_chat("nemotron-super", self.path)
        self.assertEqual(rosters.load(self.path).default_chat, "nemotron-super")
        self.assertEqual(rosters.load(self.path).notes, {"kimi-k2": "slow"})

    def test_a_broken_roster_is_replaced(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{oops", encoding="utf-8")
        rosters.set_default_chat("nemotron-super", self.path)
        self.assertEqual(rosters.load(self.path).default_chat, "nemotron-super")


if __name__ == "__main__":
    unittest.main()
