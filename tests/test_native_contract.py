import hermetic  # noqa: F401,I001  (isolated HOME: must come first)
import json
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from urllib.request import Request
from native_contract import verify_native_contract


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.settings = {"port": 53107, "local_token": "fixture-only"}
        self.voice = {"voice_chat_mode": "gpt-live", "gpt_live": {
            "base_url": "http://127.0.0.1:53107/v1", "api_key": "fixture-only",
            "model": "gpt-live-1.1-codex"}}
        self.engine = SimpleNamespace(voice_chat_mode=lambda voice: voice["voice_chat_mode"])
        self.requests = []

        @contextmanager
        def exchange(request, timeout=None):
            self.requests.append(request)
            self.assertEqual(request.full_url, self.voice["gpt_live"]["base_url"] + "/live/sessions")
            self.assertEqual(request.get_header("Authorization"), "Bearer fixture-only")
            body = json.loads(request.data)
            self.assertEqual(body["transport"], {"type": "webrtc", "sdp": "fixture-offer"})
            self.assertEqual(body["session"]["delegation"], {"type": "client"})
            class Response:
                def __enter__(self): return self
                def __exit__(self, *_): return False
                def read(self):
                    return b'{"session":{"id":"fixture"},"transport":{"type":"webrtc","sdp":"fixture-answer"}}'
            yield Response()

        def api_session(cred, offer, history, timeout):
            request = Request(cred.base_url + "/live/sessions", data=json.dumps({
                "session": {"model": self.voice["gpt_live"]["model"], "delegation": {"type": "client"}},
                "transport": {"type": "webrtc", "sdp": offer}}).encode(), method="POST",
                headers={"Authorization": "Bearer " + cred.bearer, "Content-Type": "application/json"})
            with self.live.open_credentialed_url(request, timeout=timeout) as response:
                return json.loads(response.read())

        self.live = SimpleNamespace(voice_section=lambda: self.voice, live_auth=SimpleNamespace(),
            _resolve_credentials=lambda *_: None, _api_session=api_session, release_session=lambda *_: {},
            build_session_config=lambda *_: {"model": self.voice["gpt_live"]["model"],
                                             "delegation": {"type": "client"}},
            open_credentialed_url=exchange)
        self.live.live_auth.open_with_fallback = lambda access, preference, candidates, opener, **kw: (opener(candidates[0], 1), None)
        cred = SimpleNamespace(base_url=self.voice["gpt_live"]["base_url"], bearer=self.settings["local_token"])
        self.live._resolve_credentials = lambda *_: SimpleNamespace(candidates=[cred],
            nous=SimpleNamespace(refusal=""), sign_in=None, key=cred, preference="api_key")
        self.live.create_webrtc_session = lambda offer: self.live.live_auth.open_with_fallback(
            None, "api_key", [cred], lambda c, timeout: self.live._api_session(c, offer, None, timeout))[0]

    def test_v108_shape_accepts_fixture_without_provider_or_credential_io(self):
        result = verify_native_contract(self.settings, self.live, self.engine)
        self.assertEqual(result, "native_voice_contract_compatible")

    def test_configuration_mismatch_is_rejected_before_any_session(self):
        self.voice["gpt_live"]["base_url"] = "https://provider.invalid/v1"
        with self.assertRaisesRegex(ValueError, "configuration_changed"):
            verify_native_contract(self.settings, self.live, self.engine)
        self.assertEqual(self.requests, [])

    def test_old_voice_live_helper_shape_is_rejected(self):
        old = SimpleNamespace(_voice_section=lambda: self.voice)
        with self.assertRaises(AttributeError):
            verify_native_contract(self.settings, old, self.engine)
