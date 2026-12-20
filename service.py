"""Keep the running bridge on the installed code.

Hermes has no post-install hook, and `hermes plugins install --force` only replaces files: the bridge service keeps
running the old code. When Hermes loads this plugin, compare the bridge's build with the installed files and, if
they differ and no call is active, restart the per-user service (launchd/systemd). Loading the service the first time
stays with install.py.
"""
import logging
import os
import subprocess
import sys
import threading
import time

if __package__:
    from .catalog import PLUGIN_ID, code_fingerprint, settings_file
else:
    from catalog import PLUGIN_ID, code_fingerprint, settings_file

LABEL = "ai.hermes." + PLUGIN_ID
log = logging.getLogger(__name__)


def restart_command():
    if sys.platform == "darwin":
        return ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{LABEL}"]
    return ["systemctl", "--user", "restart", LABEL + ".service"]


def _restart():
    if os.environ.get("LVS_TEST_HOME"):  # the test suite must never touch a real service
        raise RuntimeError("refusing to restart a real service from the test suite")
    return subprocess.run(restart_command(), check=False, capture_output=True, text=True, timeout=20).returncode == 0


def refresh_if_stale(bridge, installed_build, restart=None):
    """One check: 'current', 'unreachable', 'busy' (a call is active), 'restarted' or 'restart_failed'."""
    ok, status = bridge()
    if not ok or not isinstance(status, dict):
        return "unreachable"
    if status.get("build") == installed_build:
        return "current"
    if status.get("active_calls"):
        return "busy"
    return "restarted" if (restart or _restart)() else "restart_failed"


def refresh_in_background(bridge, retry_seconds=60, max_wait_seconds=1800, sleep=time.sleep):
    """Run the check off the gateway's event loop; while a call is active, retry until it ends (bounded)."""
    if os.environ.get("LVS_NO_AUTO_RESTART") or not settings_file().exists():
        return None

    def run():
        try:
            installed = code_fingerprint()
            waited = 0
            while True:
                result = refresh_if_stale(lambda: bridge("/status", 3), installed)
                if result != "busy" or waited >= max_wait_seconds:
                    break
                sleep(retry_seconds)
                waited += retry_seconds
            if result in {"restarted", "restart_failed"}:
                log.info("Live Voice Subscription bridge update check: %s (build %s)", result, installed)
        except Exception:  # never disturb plugin loading
            log.debug("Live Voice Subscription update check failed", exc_info=True)

    thread = threading.Thread(target=run, name="lvs-bridge-refresh", daemon=True)
    thread.start()
    return thread
