import asyncio
import os
import json
import sys
from pathlib import Path
from adapter import AdapterError

async def run_helper(*, check_only=False, grok=False):
    env = {
        "HOME": str(Path.home()),
        "HERMES_HOME": os.environ.get("HERMES_HOME") or str(Path.home() / ".hermes"),
        "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1",
    }
    if os.environ.get("HERMES_AGENT_ROOT"):
        env["HERMES_AGENT_ROOT"] = os.environ["HERMES_AGENT_ROOT"]
    if grok:
        env["HERMES_XAI_REFRESH_TIMEOUT_SECONDS"] = "8"
    # Hermes's native launcher builder selects and leases the current dependency
    # generation. Never persist a versioned environment path across updates.
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-I", str(Path(__file__).with_name("runtime_entry.py")),
        *(["--check"] if check_only else []),
        *(["--grok"] if grok else []),
        env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await asyncio.wait_for(proc.communicate(), 12 if grok else 5)
        if proc.returncode or len(output) > 65536:
            raise AdapterError("subscription_credential_unavailable")
        data = json.loads(output)
        return data
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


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
