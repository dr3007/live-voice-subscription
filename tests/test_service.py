"""After an update the bridge is restarted onto the installed code, never during a call."""
import hermetic  # noqa: F401,I001  (isolated HOME: must come first)
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import catalog  # noqa: E402
import service  # noqa: E402


class RefreshTests(unittest.TestCase):
    def check(self, status, ok=True):
        restarts = []
        result = service.refresh_if_stale(lambda: (ok, status), "abc", restart=lambda: restarts.append(1) or True)
        return result, len(restarts)

    def test_same_build_is_left_alone(self):
        self.assertEqual(self.check({"build": "abc", "active_calls": 0}), ("current", 0))

    def test_new_files_restart_an_idle_bridge(self):
        self.assertEqual(self.check({"build": "old", "active_calls": 0}), ("restarted", 1))

    def test_bridge_from_before_builds_were_reported_is_restarted(self):
        self.assertEqual(self.check({"version": "1.3.0", "active_calls": 0}), ("restarted", 1))

    def test_never_restarts_during_a_call(self):
        self.assertEqual(self.check({"build": "old", "active_calls": 1}), ("busy", 0))

    def test_unreachable_bridge_is_not_touched(self):
        self.assertEqual(self.check("URLError", ok=False), ("unreachable", 0))

    def test_waits_for_the_call_to_end_then_restarts(self):
        answers = iter([(True, {"build": "old", "active_calls": 1}), (True, {"build": "old", "active_calls": 0})])
        catalog.copy_private(b"{}", catalog.settings_file())
        self.addCleanup(catalog.settings_file().unlink)
        restarts = []
        with mock.patch.object(service, "_restart", side_effect=lambda: restarts.append(1) or True):
            with mock.patch.dict("os.environ", {"LVS_NO_AUTO_RESTART": ""}):
                thread = service.refresh_in_background(lambda path, timeout: next(answers), retry_seconds=0,
                                                       sleep=lambda s: None)
            thread.join(5)
        self.assertEqual(restarts, [1])

    def test_skipped_without_settings_or_when_disabled(self):
        self.assertEqual(os.environ.get("LVS_NO_AUTO_RESTART"), "1", "hermetic.py disables real restarts")
        self.assertRaises(RuntimeError, service._restart)
        self.assertIsNone(service.refresh_in_background(lambda *a: (True, {})))
        catalog.copy_private(b"{}", catalog.settings_file())
        self.addCleanup(catalog.settings_file().unlink)
        with mock.patch.dict("os.environ", {"LVS_NO_AUTO_RESTART": "1"}):
            self.assertIsNone(service.refresh_in_background(lambda *a: (True, {})))

    def test_restart_command_targets_the_installed_service(self):
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertEqual(service.restart_command()[:3], ["launchctl", "kickstart", "-k"])
            self.assertTrue(service.restart_command()[3].endswith("/ai.hermes.live-voice-subscription"))
        with mock.patch.object(sys, "platform", "linux"):
            self.assertEqual(service.restart_command(),
                             ["systemctl", "--user", "restart", "ai.hermes.live-voice-subscription.service"])


class FingerprintTests(unittest.TestCase):
    def test_changes_when_any_python_file_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.py").write_text("x = 1\n")
            before = catalog.code_fingerprint(tmp)
            self.assertEqual(before, catalog.code_fingerprint(tmp))
            Path(tmp, "a.py").write_text("x = 2\n")
            self.assertNotEqual(before, catalog.code_fingerprint(tmp))
