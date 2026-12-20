import hermetic  # noqa: F401,I001  (isolated HOME: must come first)
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

import catalog
import control
import server
import voice_settings


class CatalogTests(unittest.TestCase):
    def test_aliases_and_defaults(self):
        for name in ("gpt-live", "GPT", "openai", "codex", "ChatGPT"):
            self.assertEqual(catalog.provider_key(name), "chatgpt")
        self.assertEqual(catalog.provider_key("xai"), "grok")
        self.assertIsNone(catalog.provider_key("gemini"))
        self.assertEqual(catalog.resolve_voice("grok", "ARA"), "ara")
        self.assertEqual(catalog.resolve_voice("grok", "sol"), "eve")  # wrong provider's voice -> default
        self.assertEqual(catalog.provider_for_model("grok-voice-latest"), "grok")
        self.assertEqual(catalog.MODELS, {"gpt-live-1.1-codex", "grok-voice-latest"})

    def test_runtime_python_prefers_explicit_then_legacy(self):
        self.assertEqual(str(catalog.runtime_python({"runtime_python": "/x/python"})), "/x/python")
        with tempfile.TemporaryDirectory() as home, patch.dict("os.environ", {"HOME": home}):
            legacy = Path(home, ".local/share/hermes-native-voice/venv/bin/python")
            legacy.parent.mkdir(parents=True)
            legacy.write_text("")
            self.assertEqual(catalog.runtime_python(), legacy)
            self.assertEqual(catalog.state_dir(), Path(home, ".local/state/live-voice-subscription"))


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "settings.json").write_text(json.dumps({"port": 5555, "local_token": "t0k"}))
        self.config = {"voice": {"voice_chat_mode": "gpt-live", "gpt_live": {
            "base_url": "http://127.0.0.1:5555/v1", "api_key": "t0k", "model": "gpt-live-1.1-codex", "voice": "sol"}}}

    def load(self):
        return copy.deepcopy(self.config)

    def save(self, update, merge_existing=True):
        self.assertTrue(merge_existing)
        self.config["voice"]["voice_chat_mode"] = update["voice"]["voice_chat_mode"]
        self.config["voice"]["gpt_live"].update(update["voice"]["gpt_live"])

    def test_legacy_discord_value_is_understood(self):
        data = json.loads((self.root / "settings.json").read_text())
        data["discord_voice_provider"] = "gpt-live"
        (self.root / "settings.json").write_text(json.dumps(data))
        result = voice_settings.selections(self.root, self.load())
        self.assertEqual((result["discord"], result["discord_voice"]), ("chatgpt", "sol"))
        self.assertEqual(result["summary"]["desktop"], "ChatGPT · Sol")

    def test_select_all_with_voice(self):
        result = voice_settings.select(self.root, self.load, self.save, "all", "grok", "ara")
        self.assertEqual((result["desktop"], result["desktop_voice"]), ("grok", "ara"))
        self.assertEqual((result["discord"], result["discord_voice"]), ("grok", "ara"))
        self.assertEqual(self.config["voice"]["gpt_live"]["model"], "grok-voice-latest")
        self.assertEqual(oct((self.root / "settings.json").stat().st_mode & 0o777), "0o600")

    def test_select_one_surface_keeps_the_other(self):
        voice_settings.select(self.root, self.load, self.save, "discord", "grok")
        result = voice_settings.selections(self.root, self.load())
        self.assertEqual((result["desktop"], result["discord"], result["discord_voice"]), ("chatgpt", "grok", "eve"))

    def test_rejects_wrong_voice_and_foreign_bridge(self):
        with self.assertRaisesRegex(ValueError, "Grok voices"):
            voice_settings.select(self.root, self.load, self.save, "desktop", "grok", "sol")
        self.config["voice"]["gpt_live"]["api_key"] = "someone-else"
        with self.assertRaises(ValueError):
            voice_settings.select(self.root, self.load, self.save, "desktop", "grok")
        self.assertEqual(self.config["voice"]["gpt_live"]["model"], "gpt-live-1.1-codex")


class CommandTests(unittest.TestCase):
    def test_parsing_routes_to_choose(self):
        calls = []
        fake = {"summary": {"desktop": "Grok · Rex", "discord": "Grok · Rex"}}
        with patch.object(control, "choose", side_effect=lambda *a: calls.append(a) or fake):
            self.assertIn("Hermes apps → Grok · Rex", control.handle("grok rex"))
            control.handle("discord chatgpt")
            control.handle("phone grok")
        self.assertEqual(calls, [("all", "grok", "rex"), ("discord", "chatgpt", None), ("desktop", "grok", None)])

    def test_help_voices_and_errors(self):
        self.assertIn("/livevoice grok", control.handle("help"))
        self.assertIn("Ara", control.handle("voices"))
        self.assertIn("/livevoice grok", control.handle("discord gemini"))
        with patch.object(control, "choose", side_effect=ValueError("Grok voices: eve.")):
            self.assertEqual(control.handle("grok bob"), "Not saved: Grok voices: eve.")

    def test_status_text_never_raises(self):
        with patch.object(control, "status", return_value={
                "plugin": "Live Voice Subscription", "version": "1.0.0", "selection": {"error": "x"},
                "bridge": {"running": False, "status": None, "error": "URLError"}, "signins": {}}):
            text = control.handle("")
        self.assertIn("NOT reachable", text)


class SigninEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def test_signins_requires_auth_and_reports_each_provider(self):
        async def probe(key):
            if key == "grok":
                raise RuntimeError("boom")
            return {"ok": True}
        client = TestClient(TestServer(server.application({"local_token": "fixture"}, None, probe)))
        await client.start_server()
        try:
            self.assertEqual((await client.get("/signins")).status, 401)
            response = await client.get("/signins", headers={"Authorization": "Bearer fixture"})
            self.assertEqual(await response.json(), {"chatgpt": {"ok": True},
                                                     "grok": {"ok": False, "error": "check_failed"}})
            status = await (await client.get("/status", headers={"Authorization": "Bearer fixture"})).json()
            self.assertEqual(status["plugin"], "live-voice-subscription")
            self.assertEqual(status["available_backends"], ["openai-codex", "xai-oauth"])
        finally:
            await client.close()


if __name__ == "__main__":
    unittest.main()
