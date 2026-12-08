"""Exercise the installed native backend contract without contacting a provider."""
import io
import json

from catalog import MODELS
from unittest.mock import patch


def verify_native_contract(settings, voice_live):
    voice = voice_live._voice_section()
    live = voice.get("gpt_live", {})
    expected_base = f"http://127.0.0.1:{settings['port']}/v1"
    if not (
        voice_live.voice_chat_mode(voice) == "gpt-live"
        and live.get("base_url", "").rstrip("/") == expected_base
        and live.get("api_key") == settings["local_token"]
        and live.get("model") in MODELS
    ):
        raise ValueError("native_voice_configuration_changed")
    answer = {"session": {"id": "compatibility-fixture"},
              "transport": {"type": "webrtc", "sdp": "fixture-answer"}}
    seen = []

    def exchange(request, **kwargs):
        seen.append(request)
        if request.full_url != expected_base + "/live/sessions":
            raise ValueError("native_voice_endpoint_changed")
        if request.get_header("Authorization") != "Bearer " + settings["local_token"]:
            raise ValueError("native_voice_auth_contract_changed")
        body = json.loads(request.data)
        if not (
            body["transport"] == {"type": "webrtc", "sdp": "fixture-offer"}
            and body["session"]["model"] == live["model"]
            and body["session"]["delegation"] == {"type": "client"}
        ):
            raise ValueError("native_voice_request_contract_changed")
        return io.BytesIO(json.dumps(answer).encode())

    # This is local to the short-lived helper process, never the Hermes server.
    # Block sockets too: a future transport must fail this probe, not make a call.
    with patch("socket.socket.connect", side_effect=RuntimeError("probe_network_disabled")), \
         patch("socket.socket.connect_ex", side_effect=RuntimeError("probe_network_disabled")), \
         patch("urllib.request.urlopen", exchange):
        received = voice_live.create_webrtc_session("fixture-offer")
    if len(seen) != 1 or received != answer:
        raise ValueError("native_voice_response_contract_changed")
