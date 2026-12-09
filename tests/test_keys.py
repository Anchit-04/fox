import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness import calls
from foxharness.config import vault


class FreshKeys(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = self.home / ".env"
        for patcher in (mock.patch.object(vault, "FOX_HOME", self.home),
                        mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "old-value"}),
                        mock.patch.dict(vault._validated_cache, {}, clear=True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_key_written_to_env_by_another_process_wins_over_the_old_environment(self):
        self.env.write_text("OPENROUTER_API_KEY=new-value\n", encoding="utf-8")
        self.assertEqual(vault.get_key("nemotron-super"), "new-value")

    def test_without_an_env_entry_the_environment_is_used(self):
        self.assertEqual(vault.get_key("nemotron-super"), "old-value")
        self.assertTrue(vault.is_present("nemotron-super"))

    def test_reload_updates_the_environment_and_forgets_validation(self):
        vault._validated_cache["nemotron-super"] = False
        self.env.write_text("OPENROUTER_API_KEY=new-value\n", encoding="utf-8")
        vault.reload()
        self.assertEqual(os.environ["OPENROUTER_API_KEY"], "new-value")
        self.assertEqual(vault._validated_cache, {})

    def test_saving_a_key_creates_a_missing_fox_home(self):
        home = self.home / "fresh" / ".fox"
        with mock.patch.object(vault, "FOX_HOME", home):
            vault.set_key("nemotron-super", "saved-value")
        self.assertIn("saved-value", (home / ".env").read_text(encoding="utf-8"))

    def test_remember_keeps_only_known_models(self):
        vault.remember({"nemotron-super": True, "no-such-model": True})
        self.assertEqual(vault._validated_cache, {"OPENROUTER_API_KEY": True})

    def test_one_check_covers_every_model_on_that_key(self):
        with mock.patch.object(vault, "get_provider") as provider:
            provider.return_value.validate.return_value = True
            self.assertTrue(vault.validate_key("nemotron-super"))
            self.assertTrue(vault.validate_key("north-code"))
        provider.assert_called_once_with("nemotron-super")
        listed = {e.model_key: e.validated for e in vault.list_models()}
        self.assertTrue(all(v for k, v in listed.items() if vault.MODEL_REGISTRY[k]["env_key"] == "OPENROUTER_API_KEY"))

    def test_checking_all_keys_calls_each_provider_once(self):
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "o", "ZAI_API_KEY": "z"}, clear=True), \
                mock.patch.object(vault, "get_provider") as provider:
            provider.return_value.validate.return_value = True
            vault.validate_all()
        checked = sorted(vault.MODEL_REGISTRY[call.args[0]]["env_key"] for call in provider.call_args_list)
        self.assertEqual(checked, ["OPENROUTER_API_KEY", "ZAI_API_KEY"])

    def test_listing_every_model_reads_the_key_file_once(self):
        with mock.patch.object(vault.dotenv, "dotenv_values", wraps=vault.dotenv.dotenv_values) as read:
            listed = vault.list_models()
        self.assertGreater(len(listed), 100)
        self.assertEqual(read.call_count, 1)


class KeyedProvider:
    def __init__(self, api_key):
        self.api_key = api_key


class CurrentProvider(unittest.TestCase):
    def test_a_provider_built_with_an_old_key_is_rebuilt(self):
        rebuilt = KeyedProvider("new-value")
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "new-value"}), \
                mock.patch("foxharness.calls.get_provider", return_value=rebuilt) as get:
            self.assertIs(calls.current_provider(KeyedProvider("old-value"), "nemotron-super"), rebuilt)
        get.assert_called_once_with("nemotron-super")

    def test_a_current_or_keyless_provider_is_kept(self):
        current, keyless = KeyedProvider("same"), object()
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "same"}), mock.patch("foxharness.calls.get_provider") as get:
            self.assertIs(calls.current_provider(current, "nemotron-super"), current)
            self.assertIs(calls.current_provider(keyless, "nemotron-super"), keyless)
            self.assertIs(calls.current_provider(current, "fake-model"), current)
        get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
