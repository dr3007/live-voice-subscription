"""One process per native call. Parent enforces startup/lifetime/exit deadlines."""
import asyncio
import json
import sys
from adapter import AdapterError, NativeCall
from credential_reader import credential_reader, grok_credential_reader
from ice_policy import install
from provider import SubscriptionProvider


async def run(payload):
    install()
    if payload["session"]["model"] == "grok-voice-latest":
        from grok_provider import GrokProvider
        provider = GrokProvider(grok_credential_reader)
    else:
        provider = SubscriptionProvider(credential_reader)
    call = NativeCall(provider)
    try:
        answer = await call.start(payload["transport"]["sdp"], payload["session"])
        print(json.dumps(answer), flush=True)
        while not call.closed:
            await asyncio.sleep(.1)
        if call.close_task:
            await asyncio.wait_for(asyncio.shield(call.close_task), 8)
    except AdapterError as exc:
        print(json.dumps({"error": str(exc)}), flush=True)
    except Exception:
        print(json.dumps({"error": "native_voice_worker_failed"}), flush=True)
    finally:
        try:
            await asyncio.wait_for(call.close(), 8)
        except Exception:
            pass  # Parent kills an unresponsive child; never reuse its sockets.


if __name__ == "__main__":
    raw = sys.stdin.buffer.readline(524289)
    if len(raw) > 524288:
        raise SystemExit(2)
    asyncio.run(run(json.loads(raw)))
