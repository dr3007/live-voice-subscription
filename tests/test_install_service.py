"""install.py service step: the macOS LaunchAgent is unchanged, Linux gets an equivalent systemd user unit."""
import hermetic  # noqa: F401,I001  (isolated HOME: must come first)
import os
import json
import argparse
import importlib.util
import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load_install():
    spec = importlib.util.spec_from_file_location("lvs_install_under_test", ROOT / "install.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ok(stdout=""):
    return subprocess.CompletedProcess([], 0, stdout, "")


class MacLaunchAgentUnchanged(unittest.TestCase):
    def test_plist_is_the_1_1_layout(self):
        inst = load_install()
        with tempfile.TemporaryDirectory() as tmp:
            agent = Path(tmp) / "agent.plist"
            calls = []
            with mock.patch.object(inst, "AGENT", agent), \
                 mock.patch.object(inst, "run", side_effect=lambda cmd, check=True, **k: calls.append(cmd) or ok()), \
                 mock.patch.object(inst.time, "sleep"), mock.patch.object(sys, "platform", "darwin"):
                inst.service_step(Path("/opt/py/bin/python"))
            plist = plistlib.loads(agent.read_bytes())
        self.assertEqual(plist["ProgramArguments"], ["/opt/py/bin/python", "-B", str(ROOT / "server.py")])
        self.assertEqual(plist["Label"], "ai.hermes.live-voice-subscription")
        self.assertEqual(set(plist), {"Label", "ProgramArguments", "WorkingDirectory", "EnvironmentVariables",
                                      "RunAtLoad", "KeepAlive", "ThrottleInterval", "StandardOutPath",
                                      "StandardErrorPath"})
        self.assertEqual(plist["EnvironmentVariables"]["PATH"], "/usr/bin:/bin")
        self.assertTrue(any(c[:2] == ["launchctl", "bootstrap"] for c in calls))
        self.assertFalse(any(c[0] == "systemctl" for c in calls))


class MacBootstrapRace(unittest.TestCase):
    def test_waits_for_bootout_and_retries_bootstrap(self):
        inst = load_install()
        state = {"print": 0, "bootstrap": 0}
        def fake(cmd, check=True, **k):
            if cmd[:2] == ["launchctl", "print"]:
                state["print"] += 1
                return subprocess.CompletedProcess(cmd, 0 if state["print"] <= 3 else 113, "", "")
            if cmd[:2] == ["launchctl", "bootstrap"]:
                state["bootstrap"] += 1
                return subprocess.CompletedProcess(cmd, 5 if state["bootstrap"] == 1 else 0, "", "Input/output error")
            return ok()
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(inst, "AGENT", Path(tmp) / "a.plist"), \
             mock.patch.object(inst, "run", side_effect=fake), mock.patch.object(inst.time, "sleep"), \
             mock.patch.object(sys, "platform", "darwin"):
            inst.service_step(Path("/opt/py/bin/python"))
        self.assertEqual(state["bootstrap"], 2)
        self.assertGreaterEqual(state["print"], 4)


class LinuxSystemdUnit(unittest.TestCase):
    def test_unit_matches_the_launchagent(self):
        inst = load_install()
        text = inst.unit_text(Path("/home/u/.local/share/x/venv/bin/python"))
        self.assertIn(f'ExecStart="/home/u/.local/share/x/venv/bin/python" -B "{ROOT / "server.py"}"', text)
        for line in ("Restart=always", "RestartSec=10", "UMask=0077", "WantedBy=default.target",
                     'Environment="PATH=/usr/bin:/bin"', 'Environment="PYTHONNOUSERSITE=1"',
                     f"StandardError=append:{inst.logs_dir() / 'stderr.log'}", f"WorkingDirectory={ROOT}"):
            self.assertIn(line, text.splitlines())

    def test_quoting_and_specifiers(self):
        inst = load_install()
        self.assertEqual(inst._unit_quote('/a b/50%/"q"\\x'), '"/a b/50%%/\\"q\\"\\\\x"')

    def test_install_writes_enables_and_restarts(self):
        inst = load_install()
        calls = []

        def fake(cmd, check=True, **kwargs):
            calls.append(cmd)
            if cmd[:3] == ["systemctl", "--user", "is-active"]:
                return ok("inactive\n")
            if cmd[0] == "loginctl":
                return ok("yes\n")
            return ok()

        with tempfile.TemporaryDirectory() as tmp:
            unit = Path(tmp) / "systemd/user" / inst.UNIT_NAME
            with mock.patch.object(inst, "UNIT", unit), mock.patch.object(inst, "run", side_effect=fake), \
                 mock.patch.object(sys, "platform", "linux"):
                inst.service_step(Path("/py"))
                self.assertEqual(unit.read_text(), inst.unit_text(Path("/py")))
        self.assertIn(["systemctl", "--user", "daemon-reload"], calls)
        self.assertIn(["systemctl", "--user", "enable", inst.UNIT_NAME], calls)
        self.assertIn(["systemctl", "--user", "restart", inst.UNIT_NAME], calls)
        self.assertFalse(any(c[0] == "launchctl" for c in calls))

    def test_unchanged_running_unit_is_left_alone(self):
        inst = load_install()
        calls = []

        def fake(cmd, check=True, **kwargs):
            calls.append(cmd)
            return ok("active\n" if cmd[:3] == ["systemctl", "--user", "is-active"] else "yes\n")

        with tempfile.TemporaryDirectory() as tmp:
            unit = Path(tmp) / inst.UNIT_NAME
            unit.write_text(inst.unit_text(Path("/py")))
            with mock.patch.object(inst, "UNIT", unit), mock.patch.object(inst, "run", side_effect=fake):
                inst.systemd_step(Path("/py"))
        self.assertNotIn(["systemctl", "--user", "restart", inst.UNIT_NAME], calls)

    def test_no_user_session_fails_with_a_clear_message(self):
        inst = load_install()
        with mock.patch.object(inst, "run", return_value=subprocess.CompletedProcess([], 1, "", "")):
            with self.assertRaises(SystemExit) as raised:
                inst.systemd_step(Path("/py"))
        self.assertIn("systemd user session", str(raised.exception.code))

    def test_uninstall_on_linux(self):
        inst = load_install()
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            unit = Path(tmp) / inst.UNIT_NAME
            unit.write_text("x")
            with mock.patch.object(inst, "UNIT", unit), mock.patch.object(sys, "platform", "linux"), \
                 mock.patch.object(inst, "hermes_bin", return_value="hermes"), \
                 mock.patch.object(inst, "run", side_effect=lambda cmd, check=True, **k: calls.append(cmd) or ok()):
                inst.uninstall(None)
            self.assertFalse(unit.exists())
        self.assertIn(["systemctl", "--user", "disable", "--now", inst.UNIT_NAME], calls)
        self.assertFalse(any(c[0] == "launchctl" for c in calls))

    def test_other_platforms_are_refused(self):
        inst = load_install()
        with mock.patch.object(sys, "platform", "win32"), mock.patch.object(sys, "argv", ["install.py"]):
            with self.assertRaises(SystemExit) as raised:
                inst.main()
        self.assertIn("macOS or Linux only", str(raised.exception.code))


class RecheckAfterConfig(unittest.TestCase):
    def _run(self, first_check, platform):
        inst = load_install()
        calls = []
        with mock.patch.object(inst, "startup_check", return_value=first_check), \
             mock.patch.object(inst, "check", return_value=0), mock.patch.object(inst.time, "sleep"), \
             mock.patch.object(sys, "platform", platform), \
             mock.patch.object(inst, "run", side_effect=lambda cmd, check=True, **k: calls.append(cmd) or ok()):
            inst.recheck_after_config()
        return inst, calls

    def test_first_install_restarts_once(self):
        inst, calls = self._run({"checked": True, "ok": False, "error": "native_voice_contract_incompatible"}, "linux")
        self.assertEqual(calls, [["systemctl", "--user", "restart", inst.UNIT_NAME]])
        inst, calls = self._run({"checked": True, "ok": False, "error": "native_voice_contract_incompatible"}, "darwin")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:3], ["launchctl", "kickstart", "-k"])

    def test_configured_or_signed_out_installs_are_left_alone(self):
        for first in ({"checked": True, "ok": True}, None,
                      {"checked": True, "ok": False, "error": "subscription_credential_unavailable"}):
            for platform in ("darwin", "linux"):
                self.assertEqual(self._run(first, platform)[1], [])


class InstallScanStaysSafe(unittest.TestCase):
    """`hermes plugins install` scans community plugins and blocks on any high finding. Code files must not
    name privileged commands (the scanner's `\\bsudo\\b` rule is high); Markdown is treated as setup notes."""

    def test_no_privileged_command_words_in_code(self):
        import re
        offenders = [f"{p.relative_to(ROOT)}:{n}" for p in ROOT.rglob("*")
                     if p.suffix in {".py", ".js", ".sh", ".yaml", ".yml", ".json"} and ".venv" not in p.parts
                     and "tests" not in p.parts
                     for n, line in enumerate(p.read_text(errors="ignore").splitlines(), 1)
                     if re.search(r"\bsudo\b(?!\.\w)|\bdoas\b|/etc/sudoers|visudo", line)]
        self.assertEqual(offenders, [])


class StatusBeforeSetup(unittest.TestCase):
    def test_friendly_hint_without_settings(self):
        sys.path.insert(0, str(ROOT))
        try:
            import control
        finally:
            sys.path.remove(str(ROOT))
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(control, "ROOT", Path(tmp)):
            self.assertIs(control.status()["installed"], False)
            text = control._format_status({"plugin": "Live Voice Subscription", "version": "x", "installed": False,
                                           "selection": {"error": "FileNotFoundError"},
                                           "bridge": {"running": False, "error": "FileNotFoundError"},
                                           "signins": {}})
        self.assertIn("Not set up yet", text)
        self.assertNotIn("FileNotFoundError", text)


if __name__ == "__main__":
    unittest.main()


class SettingsSurviveReinstall(unittest.TestCase):
    """`hermes plugins install --force` replaces the plugin folder; private settings must not live there."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_settings_and_logs_live_outside_the_plugin_folder(self):
        inst = load_install()
        state = self.home / ".local/state/live-voice-subscription"
        self.assertEqual(inst.settings_file(), state / "settings.json")
        self.assertEqual(inst.logs_dir(), state / "logs")
        self.assertNotIn(ROOT, inst.settings_file().parents)

    def test_written_settings_are_private_and_survive_folder_replacement(self):
        inst = load_install()
        path = inst.settings_file()
        inst.write_private(path, {"port": 50111, "local_token": "x" * 43})
        self.assertEqual(oct(path.stat().st_mode & 0o777), "0o600")
        self.assertEqual(oct(path.parent.stat().st_mode & 0o777), "0o700")
        with mock.patch.object(inst, "free_port", side_effect=AssertionError("must not create new settings")):
            data = inst.settings_step(argparse.Namespace(migrate_from=None, port=None, runtime_python=None))
        self.assertEqual((data["port"], data["local_token"]), (50111, "x" * 43))

    def test_legacy_plugin_folder_copy_is_moved_on_first_use(self):
        import catalog
        legacy_root = self.home / "plugin"
        legacy_root.mkdir()
        (legacy_root / "settings.json").write_text('{"port": 50222, "local_token": "old"}')
        with mock.patch.object(catalog, "PLUGIN_ROOT", legacy_root.resolve()):
            path = catalog.settings_file()
        self.assertEqual(json.loads(path.read_text())["port"], 50222)
        self.assertEqual(oct(path.stat().st_mode & 0o777), "0o600")
        self.assertTrue((legacy_root / "settings.json").exists(), "old copy is left for the running gateway")

    def test_explicit_root_keeps_the_old_layout(self):
        import catalog
        self.assertEqual(catalog.settings_file(self.home / "x"), self.home / "x" / "settings.json")

    def recover(self, live):
        inst = load_install()
        with mock.patch.object(inst, "hermes_bin", return_value="hermes"), \
             mock.patch.object(inst, "run", return_value=ok(json.dumps(live))):
            return inst.recover_from_hermes()

    def test_upgrade_from_1_3_recovers_port_and_token_from_hermes(self):
        token = "t" * 43
        self.assertEqual(self.recover({"auth": "api_key", "base_url": "http://127.0.0.1:50202/v1", "api_key": token}),
                         {"port": 50202, "local_token": token})

    def test_recovery_asks_for_the_unmasked_value(self):
        inst = load_install()
        token = "t" * 43
        seen = []
        def fake(cmd, check=True, **k):
            seen.append(cmd)
            if "--raw" in cmd:
                return ok(json.dumps({"auth": "api_key", "base_url": "http://127.0.0.1:50202/v1", "api_key": token}))
            return ok(json.dumps({"auth": "api_key", "base_url": "http://127.0.0.1:50202/v1", "api_key": "***masked"}))
        with mock.patch.object(inst, "hermes_bin", return_value="hermes"), mock.patch.object(inst, "run", side_effect=fake):
            self.assertEqual(inst.recover_from_hermes(), {"port": 50202, "local_token": token})
        self.assertIn("--raw", seen[0])

    def test_recovery_never_accepts_a_masked_token(self):
        self.assertIsNone(self.recover({"auth": "api_key", "base_url": "http://127.0.0.1:50202/v1",
                                        "api_key": "sk-" + "*" * 40}))

    def test_recovery_refuses_anything_but_a_loopback_bridge(self):
        token = "t" * 43
        for live in ({"auth": "subscription", "base_url": "http://127.0.0.1:50202/v1", "api_key": token},
                     {"auth": "api_key", "base_url": "https://api.openai.com/v1", "api_key": token},
                     {"auth": "api_key", "base_url": "http://127.0.0.1.evil:50202/v1", "api_key": token},
                     {"auth": "api_key", "base_url": "http://127.0.0.1:80/v1", "api_key": token},
                     {"auth": "api_key", "base_url": "http://127.0.0.1:50202/v1", "api_key": "short"},
                     {}):
            self.assertIsNone(self.recover(live), live)
