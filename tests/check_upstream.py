"""Exercise the installed bridge contract on an explicit Hermes source tree. No sign-ins or calls."""
import inspect
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest import mock


def deny_network(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
        raise RuntimeError("offline contract attempted network I/O")


def check(host):
    from gateway.platforms.event import MessageEvent
    from gateway.run_voice import GatewayVoiceMixin
    from hermes_cli import auth
    from plugins.platforms.discord import adapter
    from speech.voice import live, live_engines
    from catalog import PROVIDERS
    from credential_contract import resolve_read_only
    from discord_contract import contract_errors
    from discord_live import register_discord
    from native_contract import verify_native_contract

    for mod in (live, live_engines, auth, adapter, inspect.getmodule(GatewayVoiceMixin), inspect.getmodule(MessageEvent)):
        assert Path(mod.__file__).resolve().is_relative_to(host), mod.__file__
    # Inspect the actual call shapes without invoking a resolver, even in read-only mode.
    codex = mock.create_autospec(auth.resolve_codex_runtime_credentials)
    resolve_read_only(codex)
    assert codex.call_count == 1 and codex.call_args.kwargs["read_only"] is True
    assert codex.call_args.kwargs["refresh_if_expiring"] is False
    inspect.signature(auth.resolve_xai_oauth_runtime_credentials).bind(force_refresh=False, refresh_if_expiring=True)
    print("PASS: Codex and xAI resolver interfaces")

    errors = contract_errors(adapter.DiscordAdapter, adapter.VoiceReceiver, MessageEvent, GatewayVoiceMixin)
    assert not errors, errors
    ctx = mock.Mock()
    assert register_discord(ctx) is True
    ctx.register_platform.assert_called_once()
    registration = ctx.register_platform.call_args.kwargs
    assert registration["name"] == "discord" and registration["trusted_inbound"] is False
    print("PASS: native Discord adapter, receiver, message authorization and registration")

    settings = {"port": 53107, "local_token": "offline-fixture"}
    base = "http://127.0.0.1:53107/v1"
    for provider, spec in PROVIDERS.items():
        config = {"auth": "api_key", "base_url": base, "api_key": settings["local_token"],
                  "model": spec["model"], "voice": spec["default_voice"], "instructions": "contract probe"}
        voice = {"voice_chat_mode": "gpt-live", "gpt_live": config}
        reply = {"session": {"id": "probe"}, "transport": {"type": "webrtc", "sdp": "answer"}}
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(reply).encode()
        with mock.patch.object(live, "voice_section", return_value=voice):
            assert verify_native_contract(settings, live, live_engines) == "native_voice_contract_compatible"
            # Also run the real route selection, config builder and fallback logic; replace only HTTP.
            with mock.patch.object(live, "open_credentialed_url", return_value=response) as send:
                assert live.create_webrtc_session("offer") == reply
                assert live.release_session("probe")["outcome"] == live.RELEASE_UNKNOWN
            send.assert_called_once()
            request = send.call_args.args[0]
            assert request.full_url == base + "/live/sessions" and request.get_method() == "POST"
            assert request.get_header("Authorization") == "Bearer offline-fixture"
            payload = json.loads(request.data)
            assert payload["transport"] == {"type": "webrtc", "sdp": "offer"}
            session = payload["session"]
            assert session["model"] == spec["model"] and session["audio"]["output"]["voice"] == config["voice"]
            assert "contract probe" in session["instructions"] and session["delegation"] == {"type": "client"}
        print(f"PASS: {provider} bridge routing, offer/answer, instructions, delegation and release")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    tree = Path(sys.argv[1]).resolve(strict=True)
    sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(tree)]
    sys.addaudithook(deny_network)
    with tempfile.TemporaryDirectory() as home:
        os.environ.clear()
        os.environ.update(HOME=home, HERMES_HOME=home + "/.hermes", PATH=os.defpath,
                          HERMES_DISABLE_LAZY_INSTALLS="1", LVS_NO_AUTO_RESTART="1")
        check(tree)
