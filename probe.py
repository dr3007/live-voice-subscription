"""Real end-to-end connection test through the local bridge.

Sends synthetic silence only (no microphone), waits for the provider's
session.started, holds the call a few seconds, then hangs up. Prints one JSON
line. Run with the helper runtime: ``python -I -B probe.py [chatgpt|grok]``.
"""
import asyncio
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aiohttp
from aiortc import AudioStreamTrack, RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from catalog import PROVIDERS, provider_key, resolve_voice
from ice_policy import gather_scope, install

HOLD_SECONDS = 4


async def main(name):
    key = provider_key(name) or "chatgpt"
    settings = json.loads((Path(__file__).resolve().parent / "settings.json").read_text())
    result = {"ok": False, "provider": key}
    install()
    peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    peer.addTrack(AudioStreamTrack())
    channel = peer.createDataChannel("oai-events")
    started = asyncio.Event()

    @channel.on("message")
    def on_message(raw):
        try:
            if json.loads(raw).get("type") == "session.started":
                started.set()
        except ValueError:
            pass

    t0 = time.monotonic()
    try:
        with gather_scope("client"):
            await peer.setLocalDescription(await peer.createOffer())
        body = {"transport": {"type": "webrtc", "sdp": peer.localDescription.sdp},
                "session": {"model": PROVIDERS[key]["model"],
                            "instructions": "Connection test only. Stay silent. Do not request any task.",
                            "audio": {"output": {"voice": resolve_voice(key, settings.get("discord_voice"))}},
                            "delegation": {"type": "client"}}}
        async with aiohttp.ClientSession(trust_env=False, timeout=aiohttp.ClientTimeout(total=32)) as http:
            async with http.post(f"http://127.0.0.1:{int(settings['port'])}/v1/live/sessions", json=body,
                                 headers={"Authorization": "Bearer " + settings["local_token"]},
                                 allow_redirects=False) as response:
                answer = await response.json(content_type=None)
                if response.status != 200:
                    result["error"] = str(answer.get("error", f"http_{response.status}"))[:80]
                    return result
        await peer.setRemoteDescription(RTCSessionDescription(answer["transport"]["sdp"], "answer"))
        await asyncio.wait_for(started.wait(), 12)
        result["session_started_s"] = round(time.monotonic() - t0, 2)
        await asyncio.sleep(HOLD_SECONDS)
        result["final_state"] = peer.connectionState
        result["ok"] = peer.connectionState == "connected"
    except asyncio.TimeoutError:
        result["error"] = "session_not_started"
    except Exception as exc:
        result["error"] = type(exc).__name__
    finally:
        try:
            if channel.readyState == "open":
                channel.send(json.dumps({"type": "session.close"}))
                await asyncio.sleep(.2)
        finally:
            await peer.close()
    return result


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "chatgpt"))), flush=True)
