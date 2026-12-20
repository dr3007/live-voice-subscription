"""Subscription-only upstream. Fixed destinations; no retry or API-key fallback."""
import asyncio
import json
import re
import uuid
from urllib.parse import urljoin, urlsplit

import aiohttp
from adapter import AdapterError
from catalog import PROVIDERS
from persona import identity_first, subscription_context

CALL_URL = "https://chatgpt.com/backend-api/codex/realtime/calls?intent=quicksilver&architecture=avas"
LIMIT = 262144


class SubscriptionProvider:
    def __init__(self, credential_reader):
        self.credential_reader = credential_reader
        self.http = None
        self.ws = None
        self.control_task = None
        self.attempted = False
        self.status = None
        # The subscription endpoint ignores session.instructions (verified 2026-12-20:
        # even "reply only 'banana'" was ignored and it answered "I'm ChatGPT"). The
        # adapter delivers this text as quiet commentary context once the call starts.
        self.persona_context = None

    async def start(self, sdp, session):
        if self.attempted:
            raise AdapterError("subscription_start_already_attempted")
        self.attempted = True
        credential = await self.credential_reader()
        token, account = credential["token"], credential["account_id"]
        if not isinstance(token, str) or token.startswith("sk-") or not re.fullmatch(r"[\w-]+\.[\w-]+\.[\w-]+", token):
            raise AdapterError("subscription_credential_required")
        if not isinstance(account, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", account):
            raise AdapterError("invalid_subscription_account")
        headers = {
            "Authorization": "Bearer " + token,
            "chatgpt-account-id": account,
            "OpenAI-Alpha": "quicksilver=v2",
            "session-id": str(uuid.uuid4()),
            "thread-id": str(uuid.uuid4()),
            "x-session-id": str(uuid.uuid4()),
        }
        instructions = session.get("instructions", "")
        if not isinstance(instructions, str) or len(instructions.encode()) > 16384:
            raise AdapterError("invalid_instructions")
        instructions = identity_first(instructions)
        if len(instructions.encode()) > 16384:
            raise AdapterError("invalid_instructions")
        self.persona_context = subscription_context(session.get("instructions", "")) or None
        voice = session.get("audio", {}).get("output", {}).get("voice", "cove")
        if voice not in PROVIDERS["chatgpt"]["voices"]:
            raise AdapterError("unsupported_subscription_voice")
        payload = {
            "sdp": sdp,
            "session": {
                "model": "gpt-live-1.1-codex", "instructions": instructions,
                "audio": {"output": {"voice": voice}},
                "delegation": {"type": "client"},
            },
        }
        history = session.get("input", [])
        if history:
            if not isinstance(history, list) or len(json.dumps(history).encode()) > 32768:
                raise AdapterError("history_limit")
            payload["session"]["initial_items"] = history
        async def no_retry(request, handler):
            try:
                response = await handler(request)
            except aiohttp.ClientError:
                raise AdapterError("subscription_connection_failed") from None
            if 300 <= response.status < 400:
                response.close()
                raise AdapterError("subscription_redirect_refused")
            return response
        self.http = aiohttp.ClientSession(
            trust_env=False, cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=15, connect=5),
            middlewares=(no_retry,),
        )
        async with self.http.post(CALL_URL, json=payload, headers=headers, allow_redirects=False) as response:
            self.status = response.status
            if not 200 <= response.status < 300:
                # Do not expose provider payloads, account metadata or headers.
                raise AdapterError(f"subscription_rejected_http_{response.status}")
            body = bytearray()
            async for chunk in response.content.iter_chunked(16384):
                body.extend(chunk)
                if len(body) > LIMIT:
                    raise AdapterError("subscription_answer_limit")
            sdp = body.decode("utf-8")
            if not sdp.startswith("v=0"):
                raise AdapterError("invalid_subscription_answer")
            location = urlsplit(urljoin(CALL_URL, response.headers.get("location", "")))
            call_id = None
            pattern = r"(?:rtc_[A-Za-z0-9_-]{1,124}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})"
            if location.scheme == "https" and location.netloc in {"chatgpt.com", "api.openai.com"} and not location.query and not location.fragment:
                call_id = next((p for p in location.path.split("/") if re.fullmatch(pattern, p)), None)
            if call_id is None:
                candidate = response.headers.get("openai-session-id", "")
                call_id = candidate if re.fullmatch(pattern, candidate) else None
            if call_id is None:
                raise AdapterError("subscription_call_identity_missing")
        # The answer already contains everything needed for ICE/DTLS. Return it
        # while the independent control connection opens, rather than keeping
        # both audio peers idle for another network round trip. Control events
        # still wait for that connection; session.started is never synthesized.
        async def connect_control():
            async with asyncio.timeout(15):
                self.ws = await self.http.ws_connect(
                    "wss://api.openai.com/v1/live/" + call_id,
                    headers=headers, max_msg_size=65536, heartbeat=None,
                )
        self.control_task = asyncio.create_task(connect_control())
        return sdp

    async def receive(self):
        await self.control_task
        message = await self.ws.receive()
        if message.type == aiohttp.WSMsgType.TEXT:
            value = json.loads(message.data)
            if not isinstance(value, dict):
                raise AdapterError("invalid_subscription_event")
            return value
        return None

    async def send(self, frame):
        await self.control_task
        await self.ws.send_json(frame)

    async def close(self):
        try:
            if self.control_task is not None:
                if not self.control_task.done():
                    self.control_task.cancel()
                await asyncio.gather(self.control_task, return_exceptions=True)
            if self.ws is not None and not self.ws.closed:
                try:
                    await asyncio.wait_for(self.ws.send_json({"type": "session.close"}), 1)
                finally:
                    await self.ws.close()
        finally:
            if self.http is not None:
                await self.http.close()
