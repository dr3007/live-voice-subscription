"""Run against the installed Hermes payload with synthetic voice/config only.

Example:
  PYTHONPATH="$PLUGIN:$HOST" HERMES_HOME="$HOME/.hermes" "$HOST_PYTHON" \
    "$PLUGIN/tests/verify_host_contract.py"
"""
import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
from speech.voice import live, live_engines
from native_contract import verify_native_contract

settings = {"port": 53107, "local_token": "fixture-only-never-a-real-credential"}
voice = {"voice_chat_mode": "gpt-live", "gpt_live": {
    "base_url": "http://127.0.0.1:53107/v1", "api_key": settings["local_token"],
    "model": "gpt-live-1.1-codex"}}
credential = SimpleNamespace(kind=live.live_auth.KIND_API_KEY,
    base_url=voice["gpt_live"]["base_url"], bearer=settings["local_token"], source="fixture")
credentials = SimpleNamespace(candidates=[credential], nous=SimpleNamespace(refusal=""),
    sign_in=None, key=credential, preference=live.live_auth.AUTH_API_KEY)

@contextmanager
def fixture_exchange(request, timeout=None):
    assert request.full_url == voice["gpt_live"]["base_url"] + "/live/sessions"
    assert request.get_header("Authorization") == "Bearer " + settings["local_token"]
    body = json.loads(request.data)
    assert body["transport"] == {"type": "webrtc", "sdp": "fixture-offer"}
    assert body["session"]["delegation"] == {"type": "client"}
    class Response:
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def read(self):
            return json.dumps({"session": {"id": "fixture"},
                               "transport": {"type": "webrtc", "sdp": "fixture-answer"}}).encode()
    yield Response()

with patch.object(live, "voice_section", return_value=voice), \
     patch.object(live, "_resolve_credentials", return_value=credentials), \
     patch.object(live, "build_session_config", return_value={
         "model": "gpt-live-1.1-codex", "delegation": {"type": "client"}}), \
     patch.object(live, "open_credentialed_url", fixture_exchange), \
     patch.object(live.live_auth, "open_with_fallback",
                  side_effect=lambda _a, _p, candidates, opener, **_kw: (opener(candidates[0], 1), None)):
    print(verify_native_contract(settings, live, live_engines))
