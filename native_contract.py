"""Verify Hermes v1.0.8's native Live API contract with all network/credential I/O blocked."""
import json
import socket
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from catalog import MODELS


def verify_native_contract(settings, voice_live, live_engines=None):
    """Exercise the real API-key route using synthetic credentials and a fixture response."""
    if live_engines is None:
        try:
            from speech.voice import live_engines
        except ImportError as exc:
            raise ValueError("native_voice_mode_contract_changed") from exc
    voice = voice_live.voice_section()
    live = voice.get("gpt_live", {})
    expected_base = f"http://127.0.0.1:{settings['port']}/v1"
    if not (
        live_engines.voice_chat_mode(voice) == "gpt-live"
        and live.get("base_url", "").rstrip("/") == expected_base
        and live.get("api_key") == settings["local_token"]
        and live.get("model") in MODELS
        and callable(getattr(voice_live, "_api_session", None))
        and callable(getattr(voice_live, "release_session", None))
    ):
        raise ValueError("native_voice_configuration_changed")

    expected_body = {"session": {"model": live["model"], "delegation": {"type": "client"}},
                     "transport": {"type": "webrtc", "sdp": "fixture-offer"}}
    answer = {"session": {"id": "compatibility-fixture"},
              "transport": {"type": "webrtc", "sdp": "fixture-answer"}}
    seen = []

    class Response:
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def read(self): return json.dumps(answer).encode()

    @contextmanager
    def exchange(request, timeout=None):
        seen.append(request)
        if request.full_url != expected_base + "/live/sessions":
            raise ValueError("native_voice_endpoint_changed")
        if request.get_header("Authorization") != "Bearer " + settings["local_token"]:
            raise ValueError("native_voice_auth_contract_changed")
        body = json.loads(request.data)
        config = body.get("session", {})
        if not (body.get("transport") == expected_body["transport"]
                and config.get("model") == live["model"]
                and config.get("delegation") == {"type": "client"}):
            raise ValueError("native_voice_request_contract_changed")
        yield Response()

    cred = SimpleNamespace(base_url=expected_base, bearer=settings["local_token"],
                           kind="api_key", source="fixture")
    creds = SimpleNamespace(candidates=[cred], nous=SimpleNamespace(refusal=""),
                            sign_in=None, key=cred, preference="api_key")
    with patch.object(voice_live, "_resolve_credentials", return_value=creds), \
         patch.object(voice_live, "voice_section", return_value=voice), \
         patch.object(voice_live, "build_session_config", return_value=expected_body["session"]), \
         patch.object(voice_live, "open_credentialed_url", exchange), \
         patch.object(voice_live.live_auth, "open_with_fallback",
                      side_effect=lambda _access, _pref, candidates, opener, **_kw: (opener(candidates[0], 1), None)), \
         patch.object(socket.socket, "connect", side_effect=RuntimeError("probe_network_disabled")), \
         patch.object(socket.socket, "connect_ex", side_effect=RuntimeError("probe_network_disabled")), \
         patch.object(socket, "create_connection", side_effect=RuntimeError("probe_network_disabled")):
        received = voice_live.create_webrtc_session("fixture-offer")
    if len(seen) != 1 or received != answer:
        raise ValueError("native_voice_response_contract_changed")
    return "native_voice_contract_compatible"
