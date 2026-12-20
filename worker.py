"""One process per native call. Parent enforces startup/lifetime/exit deadlines.

The bridge may start this process before a call arrives (a "spare"). Until the
call's payload arrives on stdin it only has its imports loaded and one waiting
credential helper (which has read nothing). Each call still gets a fresh
process; nothing is shared between calls.
"""
import asyncio
import json
import sys
import time
from adapter import AdapterError, NativeCall
from pathlib import Path
import credential_reader
from credential_reader import credential_reader as chatgpt_credentials, grok_credential_reader
from grok_provider import GrokProvider
from ice_policy import install
from provider import SubscriptionProvider
from catalog import settings_file
import telemetry


async def run(payload, timeline):
    install()

    def timed(reader):
        async def read():
            result = await reader()
            timeline.mark("credential_ready")
            return result
        return read

    if payload["session"]["model"] == "grok-voice-latest":
        provider = GrokProvider(timed(grok_credential_reader))
        timeline.provider = "grok"
    else:
        provider = SubscriptionProvider(timed(chatgpt_credentials))
        timeline.provider = "chatgpt"
    client_ice_mode = json.loads(settings_file().read_text()).get("client_ice_mode", "direct")
    call = NativeCall(provider, timeline=timeline, client_ice_mode=client_ice_mode)
    async def watch_control():
        reader = asyncio.StreamReader()
        protocol = asyncio.StreamReaderProtocol(reader)
        transport, _ = await asyncio.get_running_loop().connect_read_pipe(lambda: protocol, sys.stdin)
        try:
            while not call.closed:
                line = await reader.readline()
                if not line:
                    return
                if len(line) > 4096:
                    await call.close("invalid_control_frame")
                    return
                try:
                    command = json.loads(line)
                except json.JSONDecodeError:
                    await call.close("invalid_control_frame")
                    return
                if isinstance(command, dict) and command.get("kind") == "close":
                    await call.close("close_requested")
                    return
        finally:
            transport.close()
    try:
        close_watch = asyncio.create_task(watch_control())
        answer = await call.start(payload["transport"]["sdp"], payload["session"])
        timeline.mark("answer_ready")
        print(json.dumps(answer), flush=True)
        while not call.closed:
            await asyncio.sleep(.1)
        if call.close_task:
            await asyncio.wait_for(asyncio.shield(call.close_task), 8)
    except AdapterError as exc:
        timeline.note("error", str(exc))
        print(json.dumps({"error": str(exc)}), flush=True)
    except Exception:
        timeline.note("error", "native_voice_worker_failed")
        print(json.dumps({"error": "native_voice_worker_failed"}), flush=True)
    finally:
        try:
            await asyncio.wait_for(call.close(), 8)
        except Exception:
            pass  # Parent kills an unresponsive child; never reuse its sockets.
        await credential_reader.discard_prewarm()
        timeline.save()


async def main():
    await credential_reader.prewarm()
    loop = asyncio.get_running_loop()
    raw = await loop.run_in_executor(None, sys.stdin.buffer.readline, 524289)
    if not raw:
        await credential_reader.discard_prewarm()
        return  # Spare retired by the bridge before any call.
    if len(raw) > 524288:
        await credential_reader.discard_prewarm()
        raise SystemExit(2)
    timeline = telemetry.Timeline()
    await run(json.loads(raw), timeline)


if __name__ == "__main__":
    asyncio.run(main())
