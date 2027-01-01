import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness.providers import config, endpoints


class Fake(http.server.BaseHTTPRequestHandler):
    models = ["qwen3:14b", "llama3.1:8b"]
    prefix = "/v1"
    status = 200
    seen: list = []

    def do_GET(self):
        type(self).seen.append((self.path, self.headers.get("Authorization")))
        if self.path != self.prefix + "/models":
            self.send_error(404)
            return
        if self.status != 200:
            self.send_error(self.status)
            return
        body = json.dumps({"object": "list", "data": [{"id": m, "object": "model"} for m in self.models]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class ServerCase(unittest.TestCase):
    def setUp(self):
        handler = type("Handler", (Fake,), {"seen": []})
        self.handler = handler
        self.server = http.server.HTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.root = f"http://127.0.0.1:{self.server.server_port}"
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "endpoints.json"


class Discover(ServerCase):
    def test_lists_the_servers_models_with_the_key(self):
        base, models = endpoints.discover(self.root + "/v1/", "sk-local")
        self.assertEqual((base, models), (self.root + "/v1", ["llama3.1:8b", "qwen3:14b"]))
        self.assertEqual(self.handler.seen, [("/v1/models", "Bearer sk-local")])

    def test_adds_v1_when_the_address_leaves_it_out(self):
        base, _ = endpoints.discover(self.root, "none")
        self.assertEqual(base, self.root + "/v1")

    def test_says_why_it_found_nothing(self):
        cases = {
            "wants a key": (lambda: setattr(self.handler, "status", 401), self.root + "/v1"),
            "answered 500": (lambda: setattr(self.handler, "status", 500), self.root + "/v1"),
            "no models yet": (lambda: (setattr(self.handler, "status", 200), setattr(self.handler, "models", [])),
                              self.root + "/v1"),
            "is the server running": (lambda: None, "http://127.0.0.1:1"),
            "isn't a web address": (lambda: None, "localhost:11434"),
        }
        for words, (setup, url) in cases.items():
            with self.subTest(words):
                setup()
                with self.assertRaises(endpoints.EndpointError) as caught:
                    endpoints.discover(url, "none")
                self.assertIn(words, str(caught.exception))


class Add(ServerCase):
    def test_saves_the_endpoint_and_its_models(self):
        endpoints.add("lm-studio", "LM Studio", self.root, "none", self.file)
        saved = json.loads(self.file.read_text(encoding="utf-8"))
        self.assertEqual(saved, {"lm-studio": {"name": "LM Studio", "base_url": self.root + "/v1",
                                               "models": ["llama3.1:8b", "qwen3:14b"]}})
        self.handler.models = ["qwen3:32b"]
        endpoints.add("lm-studio", "LM Studio", self.root + "/v1", "none", self.file)
        self.assertEqual(endpoints.load(self.file)["lm-studio"]["models"], ["qwen3:32b"])

    def test_the_models_marked_as_seeing_images_stay_marked(self):
        endpoints.add("box", "Box", self.root, "none", self.file)
        found = endpoints.load(self.file)
        found["box"]["vision"] = ["qwen3:14b"]
        endpoints.save(found, self.file)
        endpoints.add("box", "Box", self.root, "none", self.file)
        registry = endpoints.entries(endpoints.load(self.file), config.FREE)
        self.assertEqual({k: v["vision"] for k, v in registry.items()},
                         {"box/qwen3:14b": True, "box/llama3.1:8b": False})

    def test_refuses_names_that_clash_or_cant_be_ids(self):
        for endpoint_id in ("openrouter", "zai", "other", "Big Box", "-x", ""):
            with self.subTest(endpoint_id):
                with self.assertRaises(endpoints.EndpointError):
                    endpoints.add(endpoint_id, endpoint_id, self.root, "none", self.file)
        self.assertFalse(self.file.exists())

    def test_nothing_is_saved_when_the_server_is_down(self):
        with self.assertRaises(endpoints.EndpointError):
            endpoints.add("box", "box", "http://127.0.0.1:1", "none", self.file)
        self.assertFalse(self.file.exists())

    def test_remove_forgets_it(self):
        endpoints.add("box", "Box", self.root, "none", self.file)
        endpoints.remove("box", self.file)
        endpoints.remove("box", self.file)
        self.assertEqual(endpoints.load(self.file), {})


class Registry(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "endpoints.json"
        patch = mock.patch.object(endpoints, "ENDPOINTS_FILE", self.file)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.reload_with, {})

    def reload_with(self, found: dict) -> None:
        endpoints.save(found)
        config.reload_endpoints()

    def test_local_models_are_free_and_remote_ones_unpriced(self):
        found = {"box": {"name": "Box", "base_url": "http://localhost:11434/v1", "models": ["qwen3:14b"]},
                 "proxy": {"name": "Proxy", "base_url": "https://llm.example.com/v1", "models": ["gpt-x"]}}
        registry = endpoints.entries(found, config.FREE)
        self.assertEqual(registry["box/qwen3:14b"]["price"], config.FREE)
        self.assertIsNone(registry["proxy/gpt-x"]["price"])
        self.assertEqual(registry["proxy/gpt-x"]["env_key"], "ENDPOINT_PROXY_KEY")

    def test_reloading_adds_and_drops_endpoint_models(self):
        before = len(config.MODEL_REGISTRY)
        self.reload_with({"box": {"name": "Box", "base_url": "http://localhost:1/v1", "models": ["a", "b"]}})
        self.assertIn("box/a", config.MODEL_REGISTRY)
        self.assertEqual(config.ENDPOINTS["box"]["name"], "Box")
        self.reload_with({"box": {"name": "Box", "base_url": "http://localhost:1/v1", "models": ["b"]}})
        self.assertNotIn("box/a", config.MODEL_REGISTRY)
        self.reload_with({})
        self.assertEqual(len(config.MODEL_REGISTRY), before)
        self.assertNotIn("box", config.ENDPOINTS)

    def test_an_endpoint_model_builds_a_provider(self):
        self.reload_with({"lm-studio": {"name": "LM Studio", "base_url": "http://localhost:1234/v1",
                                        "models": ["qwen3:14b"]}})
        with mock.patch.dict(os.environ, {"ENDPOINT_LM_STUDIO_KEY": "none"}):
            provider = config.get_provider("lm-studio/qwen3:14b")
        self.assertEqual((provider.model_id, provider.base_url), ("qwen3:14b", "http://localhost:1234/v1"))

    def test_a_broken_file_means_no_endpoints(self):
        self.file.write_text('{"box": {"name": "Box"}, "ok": 3}', encoding="utf-8")
        self.assertEqual(endpoints.load(self.file), {})
        self.file.write_text("[", encoding="utf-8")
        self.assertEqual(endpoints.load(self.file), {})


if __name__ == "__main__":
    unittest.main()
