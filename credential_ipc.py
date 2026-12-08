"""Private stdout pipe only. Never invoke directly in an interactive terminal."""
import contextlib
import io
import json
import sys
import base64
import time
from pathlib import Path

check_only = "--check" in sys.argv[1:]
grok = "--grok" in sys.argv[1:]
stage = "native_voice_contract_incompatible"

with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from native_contract import verify_native_contract
        from tools import voice_live
        settings = json.loads(Path(__file__).with_name("settings.json").read_text())
        verify_native_contract(settings, voice_live)
        stage = "subscription_credential_unavailable"
        if grok:
            from hermes_cli.auth import resolve_xai_oauth_runtime_credentials
            data = resolve_xai_oauth_runtime_credentials(force_refresh=False, refresh_if_expiring=not check_only)
            assert data.get("provider") == "xai-oauth"
        else:
            from hermes_cli.auth import resolve_codex_runtime_credentials
            from credential_contract import resolve_read_only
            data = resolve_read_only(resolve_codex_runtime_credentials)
            assert data.get("provider") == "openai-codex" and data.get("auth_mode") == "chatgpt"
            assert data.get("base_url", "").rstrip("/") == "https://chatgpt.com/backend-api/codex"
        token = data["api_key"]
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        fresh = claims["exp"] > time.time()
        # Calls need a fresh token. Check-only reports freshness instead, because
        # an expired xAI access token is refreshed at call time.
        assert fresh or check_only
        credential = ({"token": token, "provider": "xai-oauth"} if grok else
                      {"token": token, "account_id": claims["https://api.openai.com/auth"]["chatgpt_account_id"]})
        payload = (
            {"ok": True, "native_contract": "passed", "credential": "available", "token_fresh": fresh,
             "runtime_selection": "hermes_native_launcher", "provider_calls": 0}
            if check_only else credential
        )
    except Exception:
        payload = {"ok": False, "error": stage}
sys.stdout.write(json.dumps(payload))
