"""Imported first by every test module: point HOME at a throwaway directory so no test can read or write the
real ~/.local/state/live-voice-subscription (settings, logs, call receipts) or ~/.hermes, or restart the
real bridge service."""
import atexit
import os
import shutil
import tempfile

if not os.environ.get("LVS_TEST_HOME"):
    _home = tempfile.mkdtemp(prefix="lvs-test-home-")
    atexit.register(shutil.rmtree, _home, ignore_errors=True)
    os.environ["LVS_TEST_HOME"] = os.environ["HOME"] = _home
    os.environ.pop("HERMES_HOME", None)
    os.environ["LVS_NO_AUTO_RESTART"] = "1"  # never restart the real bridge service from a test
