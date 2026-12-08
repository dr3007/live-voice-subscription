"""Loopback control service for the headless plugin; voice uses native buttons."""
import asyncio
import hmac
import json
import os
from pathlib import Path
import sys
from aiohttp import web

from catalog import MODELS, PLUGIN_ID, VERSION, PROVIDERS

ROOT = Path(__file__).resolve().parent
active = set()
lock = asyncio.Lock()
jobs = set()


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


def application(settings, startup_probe=None, signin_probe=None):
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
    app.on_startup.append(startup)

    async def status(request):
        return web.json_response({"plugin": PLUGIN_ID, "version": VERSION, "active_calls": len(active),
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
            env = {"HOME": str(Path.home()), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"}
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-B", str(ROOT / "worker.py"), env=env,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, limit=524288,
            )
            active.add(proc)
            try:
                proc.stdin.write(json.dumps(body).encode() + b"\n")
                await proc.stdin.drain()
                proc.stdin.close()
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
                return web.json_response(result)
            except BaseException as exc:
                await stop(proc)
                active.discard(proc)
                if isinstance(exc, asyncio.CancelledError):
                    raise
                return web.json_response({"error": "native_voice_start_failed"}, status=502)

    async def cleanup(app):
        await asyncio.gather(*(stop(p) for p in tuple(active)))
        await asyncio.gather(*tuple(jobs), return_exceptions=True)
    app.router.add_get("/status", status)
    app.router.add_get("/signins", signins)
    app.router.add_post("/v1/live/sessions", session)
    app.on_cleanup.append(cleanup)
    return app


if __name__ == "__main__":
    from credential_reader import diagnostics, signin_check
    settings = json.loads((ROOT / "settings.json").read_text())
    web.run_app(application(settings, diagnostics, signin_check), host="127.0.0.1", port=settings["port"],
                access_log=None, print=None)
