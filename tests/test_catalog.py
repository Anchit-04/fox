import datetime
import gzip
import http.server
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness.providers import catalog
from foxharness.providers.config import MODEL_REGISTRY, PICKS, get_provider

API = {
    "zai": {"models": {
        "glm-5.4": {"tool_call": True, "modalities": {"input": ["text", "image"]},
                    "cost": {"input": 1.4, "output": 4.4, "cache_read": 0.26}},
        "glm-old": {"tool_call": True, "status": "deprecated", "cost": {"input": 1, "output": 1}},
        "glm-chat-only": {"tool_call": False, "cost": {"input": 1, "output": 1}},
        "glm-image": {"tool_call": True, "type": "image", "cost": {"input": 1, "output": 1}},
        "glm-mystery": {"tool_call": True},
    }},
    "anthropic": {"models": {
        "claude-tiered": {"tool_call": True, "cost": {
            "input": 1, "output": 5, "cache_read": 0.1, "cache_write": 1.25,
            "tiers": [{"input": 2, "output": 10, "tier": {"type": "context", "size": 100000}}]}},
        "claude-long": {"tool_call": True, "cost": {
            "input": 3, "output": 15, "context_over_200k": {"input": 6, "output": 22.5}}},
    }},
}


class Trim(unittest.TestCase):
    def setUp(self):
        self.trimmed = catalog.trim(API)

    def test_only_chat_models_that_call_tools(self):
        self.assertEqual(sorted(self.trimmed["zai"]), ["glm-5.4", "glm-mystery", "glm-old"])

    def test_retired_models_are_kept_but_marked(self):
        self.assertTrue(self.trimmed["zai"]["glm-old"]["retired"])
        self.assertNotIn("retired", self.trimmed["zai"]["glm-5.4"])

    def test_vision_comes_from_image_input(self):
        self.assertTrue(self.trimmed["zai"]["glm-5.4"]["vision"])
        self.assertFalse(self.trimmed["zai"]["glm-mystery"]["vision"])

    def test_a_missing_cache_price_falls_back_to_the_input_price(self):
        self.assertEqual(self.trimmed["zai"]["glm-5.4"]["price"],
                         {"input": 1.4, "output": 4.4, "cache_read": 0.26, "cache_write": 1.4})

    def test_no_cost_means_price_unknown(self):
        self.assertIsNone(self.trimmed["zai"]["glm-mystery"]["price"])

    def test_a_context_tier_becomes_the_long_context_price(self):
        self.assertEqual(self.trimmed["anthropic"]["claude-tiered"]["price"]["long_context"],
                         {"over": 100000, "input": 2, "output": 10, "cache_read": 0.1, "cache_write": 1.25})
        self.assertEqual(self.trimmed["anthropic"]["claude-long"]["price"]["long_context"]["over"], 200_000)
        self.assertEqual(self.trimmed["anthropic"]["claude-long"]["price"]["long_context"]["output"], 22.5)

    def test_providers_the_catalog_lacks_are_left_out(self):
        self.assertEqual(set(self.trimmed), {"zai", "anthropic"})


class Entries(unittest.TestCase):
    def test_a_catalog_model_gets_its_providers_key_and_address(self):
        registry = catalog.entries(catalog.trim(API), {})
        self.assertEqual(registry["zai/glm-5.4"]["env_key"], "ZAI_API_KEY")
        self.assertEqual(registry["zai/glm-5.4"]["base_url"], "https://api.z.ai/api/paas/v4")
        self.assertEqual(registry["zai/glm-5.4"]["provider"], "openai_compatible")
        self.assertNotIn("base_url", registry["anthropic/claude-tiered"])

    def test_a_model_already_picked_by_hand_is_not_listed_twice(self):
        picks = {"glm": {"provider": "openai_compatible", "model_id": "glm-5.4", "env_key": "ZAI_API_KEY"}}
        self.assertNotIn("zai/glm-5.4", catalog.entries(catalog.trim(API), picks))

    def test_retired_models_are_not_offered(self):
        self.assertNotIn("zai/glm-old", catalog.entries(catalog.trim(API), {}))


class Priced(unittest.TestCase):
    def test_a_pick_takes_the_catalog_price(self):
        picks = {"glm": {"model_id": "glm-old", "env_key": "ZAI_API_KEY", "price": None}}
        self.assertEqual(catalog.priced(picks, catalog.trim(API))["glm"]["price"]["input"], 1)

    def test_a_pick_takes_what_the_catalog_says_about_images(self):
        picks = {"glm": {"model_id": "glm", "env_key": "ZAI_API_KEY", "price": None, "vision": False}}
        found = {"zai": {"glm": {"price": None, "vision": True}}}
        self.assertTrue(catalog.priced(picks, found)["glm"]["vision"])

    def test_a_pick_the_catalog_lacks_or_cannot_price_keeps_its_own(self):
        own = {"input": 9, "output": 9, "cache_read": 9, "cache_write": 9}
        picks = {"gone": {"model_id": "glm-gone", "env_key": "ZAI_API_KEY", "price": own},
                 "mystery": {"model_id": "glm-mystery", "env_key": "ZAI_API_KEY", "price": own},
                 "elsewhere": {"model_id": "glm-5.4", "env_key": "SOME_OTHER_KEY", "price": own}}
        self.assertEqual({k: v["price"] for k, v in catalog.priced(picks, catalog.trim(API)).items()},
                         {"gone": own, "mystery": own, "elsewhere": own})


class Snapshot(unittest.TestCase):
    def test_a_broken_snapshot_leaves_only_the_picks(self):
        with tempfile.TemporaryDirectory() as folder:
            broken = Path(folder) / "catalog.json"
            broken.write_text("{not json", encoding="utf-8")
            self.assertEqual(catalog.load(broken), {})
            self.assertEqual(catalog.load(Path(folder) / "missing.json"), {})

    def test_the_shipped_snapshot_covers_every_provider(self):
        shipped = json.loads(catalog.CATALOG_FILE.read_text(encoding="utf-8"))
        self.assertEqual(shipped["source"], "https://models.dev/api.json")
        self.assertEqual(set(shipped["providers"]), {p.id for p in catalog.PROVIDERS})

    def test_the_registry_keeps_every_pick_and_adds_the_catalog(self):
        self.assertEqual(list(MODEL_REGISTRY)[:len(PICKS)], list(PICKS))
        self.assertIn("zai/glm-5.4", MODEL_REGISTRY)
        self.assertTrue(any(key.startswith("openrouter/") for key in MODEL_REGISTRY))

    def test_a_catalog_model_builds_a_provider(self):
        with mock.patch.dict(os.environ, {"ZAI_API_KEY": "test"}):
            provider = get_provider("zai/glm-5.4")
        self.assertEqual((provider.model_id, provider.base_url), ("glm-5.4", "https://api.z.ai/api/paas/v4"))


FULL_API = {p.catalog: {"models": {"m1": {"tool_call": True, "cost": {"input": 1, "output": 2}}}}
            for p in catalog.PROVIDERS}


class Gzipped(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = gzip.compress(json.dumps(FULL_API).encode())
        self.send_response(200)
        self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Refresh(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.copy = self.folder / "home" / "catalog.json"

    def source(self, api: dict) -> str:
        path = self.folder / "api.json"
        path.write_text(json.dumps(api), encoding="utf-8")
        return path.as_uri()

    def test_writes_a_trimmed_copy(self):
        self.assertTrue(catalog.refresh(self.copy, self.source(FULL_API)))
        snap = json.loads(self.copy.read_text(encoding="utf-8"))
        self.assertEqual(snap["fetched"], datetime.date.today().isoformat())
        self.assertEqual(snap["providers"]["zai"]["m1"]["price"]["output"], 2)
        self.assertEqual(list(self.copy.parent.iterdir()), [self.copy])

    def test_reads_a_gzipped_answer(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), Gzipped)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.assertTrue(catalog.refresh(self.copy, f"http://127.0.0.1:{server.server_port}/api.json"))
        self.assertIn("openrouter", json.loads(self.copy.read_text(encoding="utf-8"))["providers"])

    def test_a_fresh_copy_is_not_fetched_again(self):
        self.copy.parent.mkdir()
        self.copy.write_text("old", encoding="utf-8")
        self.assertFalse(catalog.refresh(self.copy, self.source(FULL_API)))
        self.assertEqual(self.copy.read_text(encoding="utf-8"), "old")

    def test_a_day_old_copy_is_replaced(self):
        self.copy.parent.mkdir()
        self.copy.write_text("old", encoding="utf-8")
        day_ago = time.time() - catalog.REFRESH_EVERY - 1
        os.utime(self.copy, (day_ago, day_ago))
        self.assertTrue(catalog.refresh(self.copy, self.source(FULL_API)))

    def test_a_bad_answer_keeps_the_old_copy(self):
        partial = {k: v for k, v in FULL_API.items() if k != "zai"}
        for source in (self.source(partial), (self.folder / "gone.json").as_uri(), self.source([1, 2])):
            self.assertFalse(catalog.refresh(self.copy, source, every=0))
            self.assertFalse(self.copy.exists())


class Load(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.shipped, self.user = Path(folder.name) / "shipped.json", Path(folder.name) / "user.json"
        self.write(self.shipped, "2026-12-01", "shipped-model")
        for patcher in (mock.patch.object(catalog, "CATALOG_FILE", self.shipped),
                        mock.patch.object(catalog, "USER_CATALOG", self.user)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, path: Path, fetched: str, model: str, providers=catalog.PROVIDERS):
        snap = {"fetched": fetched, "providers": {p.id: {model: {"price": None, "vision": False}} for p in providers}}
        path.write_text(json.dumps(snap), encoding="utf-8")

    def test_a_newer_user_copy_wins(self):
        self.write(self.user, "2026-12-08", "new-model")
        self.assertIn("new-model", catalog.load()["zai"])

    def test_the_shipped_copy_wins_otherwise(self):
        cases = {"older": lambda: self.write(self.user, "2026-11-01", "old-model"),
                 "missing a provider": lambda: self.write(self.user, "2026-12-08", "new-model",
                                                          catalog.PROVIDERS[:-1]),
                 "broken": lambda: self.user.write_text("{", encoding="utf-8"),
                 "absent": lambda: self.user.unlink(missing_ok=True)}
        for name, setup in cases.items():
            with self.subTest(name):
                setup()
                self.assertIn("shipped-model", catalog.load()["zai"])


if __name__ == "__main__":
    unittest.main()
