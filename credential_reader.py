import asyncio
import os
import json
import sys
from pathlib import Path
from adapter import AdapterError

# A helper pre-started in --wait mode (see credential_ipc.py). Starting Hermes's
# runtime takes ~0.5 s; doing it before the call arrives removes that from call
# setup. The waiting helper has read no credential; it reads one only when asked.
_warm = None


def _helper_env(grok=False):
    env = {
        "HOME": str(Path.home()),
        "HERMES_HOME": os.environ.get("HERMES_HOME") or str(Path.home() / ".hermes"),
        "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1",
        # Only used by Grok; harmless for ChatGPT. Set for the pre-warmed helper,
        # which does not know its provider until asked.
        "HERMES_XAI_REFRESH_TIMEOUT_SECONDS": "8",
    }
    if os.environ.get("HERMES_AGENT_ROOT"):
        env["HERMES_AGENT_ROOT"] = os.environ["HERMES_AGENT_ROOT"]
    return env


async def _spawn(args, stdin=None):
    # Hermes's native launcher builder selects and leases the current dependency
    # generation. Never persist a versioned environment path across updates.
    return await asyncio.create_subprocess_exec(
        sys.executable, "-I", str(Path(__file__).with_name("runtime_entry.py")), *args,
        env=_helper_env(), stdin=stdin, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )


async def prewarm():
    """Start one waiting helper for the next call (idempotent, best effort)."""
    global _warm
    if _warm is None or _warm.returncode is not None:
        try:
            _warm = await _spawn(["--wait"], stdin=asyncio.subprocess.PIPE)
        except Exception:
            _warm = None


async def discard_prewarm():
    global _warm
    proc, _warm = _warm, None
    if proc is not None and proc.returncode is None:
        proc.kill()
        await proc.wait()


async def _finish(proc, timeout):
    try:
        output, _ = await asyncio.wait_for(proc.communicate(), timeout)
        if proc.returncode or len(output) > 65536:
            raise AdapterError("subscription_credential_unavailable")
        return json.loads(output)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def run_helper(*, check_only=False, grok=False):
    global _warm
    timeout = 12 if grok else 5
    proc, _warm = _warm, None
    if proc is not None and proc.returncode is None:
        request = ("check-" if check_only else "") + ("grok" if grok else "chatgpt")
        if request == "check-chatgpt":
            request = "check"
        try:
            proc.stdin.write(request.encode() + b"\n")
            await proc.stdin.drain()
            proc.stdin.close()
            data = await _finish(proc, timeout)
            if "error" not in data:
                return data
            # A helper that waited across a Hermes update may be stale: the
            # authoritative answer comes from a fresh helper below.
        except Exception:
            pass  # The warm helper died or failed; fall back to a fresh one below.
    proc = await _spawn([*(["--check"] if check_only else []), *(["--grok"] if grok else [])])
    return await _finish(proc, timeout)


async def credential_reader():
    data = await run_helper()
    if "error" in data:
        raise AdapterError("subscription_credential_unavailable")
    return data


async def grok_credential_reader():
    data = await run_helper(grok=True)
    if "error" in data:
        raise AdapterError("grok_subscription_credential_unavailable")
    return data


async def signin_check(provider):
    """Read-only: is this provider's subscription sign-in usable right now?"""
    try:
        data = await run_helper(check_only=True, grok=provider == "grok")
    except Exception:
        return {"ok": False, "error": "hermes_launcher_unavailable"}
    if data.get("ok"):
        # ChatGPT tokens are read-only here (Hermes refreshes them in normal use);
        # Grok tokens are refreshed at call time, so an expired one is still usable.
        if provider != "grok" and data.get("token_fresh") is False:
            return {"ok": False, "error": "token_expired_use_hermes_once"}
        return {"ok": True}
    return {"ok": False, "error": "sign_in_required" if data.get("error") == "subscription_credential_unavailable"
            else data.get("error", "unknown")}


async def diagnostics():
    try:
        return await run_helper(check_only=True)
    except Exception:
        return {"ok": False, "error": "hermes_launcher_unavailable"}
