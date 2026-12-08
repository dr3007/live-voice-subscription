import io
import json
import unittest
import urllib.request
from unittest.mock import patch
from native_contract import verify_native_contract


class NativeFixture:
    def __init__(self):
        self.voice = {"voice_chat_mode": "gpt-live", "gpt_live": {
            "base_url": "http://127.0.0.1:53107/v1",
            "api_key": "local-fixture-token", "model": "gpt-live-1-codex"}}
        self.delegation = {"type": "client"}

    def _voice_section(self):
        return self.voice

    def voice_chat_mode(self, voice):
        return voice["voice_chat_mode"]

    def create_webrtc_session(self, sdp):
        live = self.voice["gpt_live"]
        request = urllib.request.Request(
            live["base_url"] + "/live/sessions",
            data=json.dumps({"transport": {"type": "webrtc", "sdp": sdp},
                             "session": {"model": live["model"], "delegation": self.delegation}}).encode(),
            headers={"Authorization": "Bearer " + live["api_key"]})
        with urllib.request.urlopen(request) as response:
            return json.loads(response.read())


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.settings = {"port": 53107, "local_token": "local-fixture-token"}
        self.native = NativeFixture()

    def test_current_contract_passes_without_network(self):
        with patch("socket.create_connection", side_effect=AssertionError("network used")):
            verify_native_contract(self.settings, self.native)

    def test_changed_endpoint_fails_without_network_or_rewriting_settings(self):
        self.native.voice["gpt_live"]["base_url"] = "https://api.example.invalid/v1"
        with patch("socket.create_connection", side_effect=AssertionError("network used")):
            with self.assertRaisesRegex(ValueError, "configuration_changed"):
                verify_native_contract(self.settings, self.native)
        self.assertEqual(self.native.voice["gpt_live"]["base_url"], "https://api.example.invalid/v1")

    def test_changed_delegation_contract_fails(self):
        self.native.delegation = {"type": "server"}
        with self.assertRaisesRegex(ValueError, "request_contract_changed"):
            verify_native_contract(self.settings, self.native)
