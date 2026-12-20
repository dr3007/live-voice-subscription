"""Loopback control service for the headless plugin; voice uses native buttons."""
import asyncio
import hmac
import json
import os
from pathlib import Path
import sys
import time
from aiohttp import web

from catalog import MODELS, PLUGIN_ID, VERSION, PROVIDERS, code_fingerprint, settings_file

BUILD = code_fingerprint()

ROOT = Path(__file__).resolve().parent
active = set()
call_ids = {}
lock = asyncio.Lock()
jobs = set()
# One pre-started worker ("spare") so a call skips process start, imports and the
# Hermes runtime launch (~0.7 s). It holds no credential and no provider session
# until a call hands it the payload; it is replaced every SPARE_MAX_AGE seconds so
# it never pins an old Hermes runtime for long.
SPARE_MAX_AGE = 600
spare = {"proc": None, "born": 0.0}


def background(coroutine):
    task = asyncio.create_task(coroutine)
    jobs.add(task)
    task.add_done_callback(jobs.discard)
    return task


async def spawn_worker():
    env = {"HOME": str(Path.home()), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"}
    for key in ("HERMES_HOME", "HERMES_AGENT_ROOT"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    return await asyncio.create_subprocess_exec(
        sys.executable, "-B", str(ROOT / "worker.py"), env=env,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, limit=524288,
    )


async def retire(proc):
    """End an unused spare: closing stdin makes it exit on its own."""
    try:
        proc.stdin.close()
    except Exception:
        pass
    try:
        await asyncio.wait_for(proc.wait(), 3)
    except TimeoutError:
        await stop(proc)


async def refill(delay=0.0):
    if delay:
        await asyncio.sleep(delay)
    current = spare["proc"]
    if current is None or current.returncode is not None:
        spare["proc"], spare["born"] = await spawn_worker(), time.monotonic()


async def take_worker():
    proc, spare["proc"] = spare["proc"], None
    if proc is not None and proc.returncode is None and time.monotonic() - spare["born"] < SPARE_MAX_AGE:
        return proc, True
    if proc is not None:
        background(retire(proc))
    return await spawn_worker(), False


async def recycle_spares():
    while True:
        await asyncio.sleep(30)
        proc = spare["proc"]
        if proc is None or proc.returncode is not None or time.monotonic() - spare["born"] >= SPARE_MAX_AGE:
            spare["proc"] = None
            if proc is not None and proc.returncode is None:
                await retire(proc)
            if not active:
                await refill()


async def stop(proc):
    if proc.returncode is None:
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), 3)
        except TimeoutError:
            proc.kill()
            await proc.wait()


async def supervise(proc):
    try:
        await proc.wait()
    finally:
        active.discard(proc)
        for ident, current in tuple(call_ids.items()):
            if current is proc:
                call_ids.pop(ident, None)


def application(settings, startup_probe=None, signin_probe=None, prewarm=False):
    @web.middleware
    async def auth(request, handler):
        if request.remote != "127.0.0.1" or not hmac.compare_digest(
            request.headers.get("Authorization", ""), "Bearer " + settings["local_token"]
        ):
            raise web.HTTPUnauthorized()
        return await handler(request)
    app = web.Application(middlewares=[auth], client_max_size=524288)
    startup_result = {"checked": False}

    async def startup(app):
        if startup_probe is not None:
            startup_result.update(await startup_probe())
            startup_result["checked"] = True
        if prewarm:
            app["recycler"] = asyncio.create_task(recycle_spares())
            background(refill())
    app.on_startup.append(startup)

    async def status(request):
        return web.json_response({"plugin": PLUGIN_ID, "version": VERSION, "build": BUILD, "active_calls": len(active),
                                  "available_backends": [p["credential"] for p in PROVIDERS.values()],
                                  "retry_policy": "none", "api_key_fallback": False,
                                  "call_duration_limit_seconds": None,
                                  "startup_check": startup_result})

    async def signins(request):
        # Read-only sign-in check per provider: no refresh, no provider calls.
        if signin_probe is None:
            return web.json_response({})
        keys = tuple(PROVIDERS)
        results = await asyncio.gather(*(signin_probe(key) for key in keys), return_exceptions=True)
        return web.json_response({key: (value if isinstance(value, dict) else {"ok": False, "error": "check_failed"})
                                  for key, value in zip(keys, results)})

    async def session(request):
        async with lock:
            if active:
                return web.json_response({"error": "voice_call_already_active"}, status=409)
            try:
                body = await request.json()
                if body["transport"]["type"] != "webrtc" or body["session"]["model"] not in MODELS:
                    raise ValueError()
                if len(body["transport"]["sdp"].encode()) > 262144:
                    raise ValueError()
            except Exception:
                return web.json_response({"error": "invalid_native_voice_request"}, status=400)
            if prewarm:
                proc, _warm = await take_worker()
            else:
                proc = await spawn_worker()
            active.add(proc)
            if prewarm:
                background(refill(5.0))  # next call's spare, after this call has started
            try:
                proc.stdin.write(json.dumps(body).encode() + b"\n")
                await proc.stdin.drain()
                raw = await asyncio.wait_for(proc.stdout.readline(), 28)
                result = json.loads(raw)
                if "error" in result:
                    await stop(proc)
                    active.discard(proc)
                    return web.json_response(result, status=502)
                if result.get("transport", {}).get("type") != "webrtc":
                    raise ValueError()
                task = asyncio.create_task(supervise(proc))
                jobs.add(task)
                task.add_done_callback(jobs.discard)
                ident = str((result.get("session") or {}).get("id") or "")
                if ident and len(ident) <= 256:
                    call_ids[ident] = proc
                return web.json_response(result)
            except BaseException as exc:
                await stop(proc)
                active.discard(proc)
                if isinstance(exc, asyncio.CancelledError):
                    raise
                return web.json_response({"error": "native_voice_start_failed"}, status=502)

    async def close_session(request):
        ident = request.match_info["session_id"]
        proc = call_ids.pop(ident, None)
        if proc is not None:
            try:
                proc.stdin.write(b'{"kind":"close"}\n')
                await proc.stdin.drain()
                await asyncio.wait_for(proc.wait(), 4)
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                await stop(proc)
            active.discard(proc)
        # Unknown/already-finished ids are successful no-ops, as native release is best-effort.
        return web.json_response({"closed": True})

    async def cleanup(app):
        recycler = app.get("recycler")
        if recycler:
            recycler.cancel()
            await asyncio.gather(recycler, return_exceptions=True)
        proc, spare["proc"] = spare["proc"], None
        if proc is not None:
            await retire(proc)
        await asyncio.gather(*(stop(p) for p in tuple(active)))
        await asyncio.gather(*tuple(jobs), return_exceptions=True)
    app.router.add_get("/status", status)
    app.router.add_get("/signins", signins)
    app.router.add_post("/v1/live/sessions", session)
    app.router.add_post("/v1/live/sessions/{session_id}/close", close_session)
    app.on_cleanup.append(cleanup)
    return app


if __name__ == "__main__":
    from credential_reader import diagnostics, signin_check
    settings = json.loads(settings_file().read_text())
    web.run_app(application(settings, diagnostics, signin_check, prewarm=settings.get("prewarm", True)),
                host="127.0.0.1", port=settings["port"],
                access_log=None, print=None)
