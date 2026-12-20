"""Grok OAuth realtime audio; no API-key fallback, refresh or reconnect."""
import asyncio
import base64
import json
import time
from fractions import Fraction
from collections import deque

import aiohttp
from aiortc import AudioStreamTrack
from av import AudioFrame, AudioResampler
from adapter import AdapterError
from catalog import PROVIDERS
from persona import identity_first

URL = "wss://api.x.ai/v1/realtime?model=grok-voice-latest"
RATE = 24000
# Generation can run much faster than playback. This bounds queued PCM (~5.8 MB),
# not conversation duration. Subsequent requested responses wait for playback.
PLAYBACK_SECONDS = 120
TRANSCRIPT_SETTLE_SECONDS = 1.5


class Playback(AudioStreamTrack):
    def __init__(self):
        super().__init__()
        self.buffer = bytearray()
        self.samples = 0
        self.epoch = None
        self.played = 0
        self.segments = deque()
        self.played_items = {}
        self.on_drain = None

    def append(self, encoded, item=None):
        if not isinstance(encoded, str) or len(encoded) > 262144:
            raise AdapterError("grok_audio_limit")
        data = base64.b64decode(encoded, validate=True)
        if len(data) % 2 or len(self.buffer) + len(data) > RATE * 2 * PLAYBACK_SECONDS:
            raise AdapterError("grok_audio_limit")
        self.buffer.extend(data)
        if data:
            active = {part[0] for part in self.segments} | {item}
            self.played_items = {k: v for k, v in self.played_items.items() if k in active}
            if len(active) > 64:
                raise AdapterError("grok_audio_item_limit")
            if self.segments and self.segments[-1][0] == item:
                self.segments[-1][1] += len(data)
            else:
                self.segments.append([item, len(data)])

    def clear(self):
        self.buffer.clear()
        self.played = 0
        self.segments.clear()
        self.played_items.clear()

    async def recv(self):
        if self.epoch is None:
            self.epoch = time.monotonic()
        await asyncio.sleep(max(0, self.epoch + self.samples / RATE - time.monotonic()))
        size = min(960, len(self.buffer))
        data = bytes(self.buffer[:size]) + bytes(960 - size)
        del self.buffer[:size]
        self.played += size // 2
        remaining = size
        while remaining:
            item, count = self.segments[0]
            consumed = min(remaining, count)
            self.played_items[item] = self.played_items.get(item, 0) + consumed // 2
            self.segments[0][1] -= consumed
            remaining -= consumed
            if not self.segments[0][1]:
                self.segments.popleft()
        frame = AudioFrame(format="s16", layout="mono", samples=480)
        frame.planes[0].update(data)
        frame.sample_rate = RATE
        frame.time_base = Fraction(1, RATE)
        frame.pts = self.samples
        self.samples += 480
        if size and not self.buffer and self.on_drain is not None:
            self.on_drain()
        return frame


class GrokProvider:
    native_audio = True

    def __init__(self, credential_reader):
        self.credential_reader = credential_reader
        self.output = Playback()
        self.http = self.ws = None
        self.closed = self.attempted = False
        self.ready = asyncio.Event()
        self.pending = asyncio.Queue(maxsize=64)
        self.calls = set()
        self.returned = set()
        self.response_active = False
        self.speech_pending = False
        self.audio_item = None
        self.awaiting_transcript = False
        self.send_lock = asyncio.Lock()
        self.drain_task = None
        self.output.on_drain = self.playback_drained
        self.input_generation = 0
        self.input_response_generation = None
        self.input_response_id = None
        self.input_finished = False
        self.input_snapshot = None
        self.input_due = None
        self.input_finalized = deque(maxlen=128)
        self.transcripts = deque()

    def playback_drained(self):
        if self.closed or not self.speech_pending or (self.drain_task and not self.drain_task.done()):
            return
        async def resume():
            try:
                await self.request_speech()
            except asyncio.CancelledError:
                raise
            except Exception:
                await self.close()
        self.drain_task = asyncio.create_task(resume())

    def commit_input(self):
        if self.input_snapshot is None:
            return
        key, text = self.input_snapshot
        self.input_snapshot = self.input_due = None
        self.input_finalized.append(key)
        if len(self.transcripts) >= 64:
            raise AdapterError('grok_transcript_limit')
        self.transcripts.append({'type': 'turn.done', 'turn': {'role': 'user', 'transcript': text}})
        self.awaiting_transcript = False

    async def wire(self, frame):
        async with self.send_lock:
            if self.closed:
                raise AdapterError("grok_closed")
            await asyncio.wait_for(self.ws.send_json(frame), 3)

    def validate(self, session):
        """Cheap request checks the bridge runs before answering the app."""
        voice = session.get("audio", {}).get("output", {}).get("voice", "eve")
        if voice not in PROVIDERS["grok"]["voices"]:
            raise AdapterError("unsupported_grok_voice")
        instructions = session.get("instructions", "")
        if not isinstance(instructions, str) or len(instructions.encode()) > 16384:
            raise AdapterError("invalid_instructions")

    async def start(self, session):
        if self.attempted:
            raise AdapterError("grok_start_already_attempted")
        self.attempted = True
        auth = await self.credential_reader()
        token = auth.get("token")
        if auth.get("provider") != "xai-oauth" or not isinstance(token, str) or not token or token.startswith(("xai-", "sk-")) or any(c.isspace() for c in token):
            raise AdapterError("grok_subscription_credential_required")
        voice = session.get("audio", {}).get("output", {}).get("voice", "eve")
        if voice not in PROVIDERS["grok"]["voices"]:
            raise AdapterError("unsupported_grok_voice")
        instructions = session.get("instructions", "")
        if not isinstance(instructions, str) or len(instructions.encode()) > 16384:
            raise AdapterError("invalid_instructions")
        instructions = identity_first(instructions)
        if len(instructions.encode()) > 16384:
            raise AdapterError("invalid_instructions")
        async def no_redirect(request, handler):
            response = await handler(request)
            if 300 <= response.status < 400:
                response.close()
                raise AdapterError("grok_redirect_refused")
            return response
        self.http = aiohttp.ClientSession(trust_env=False, cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=15), middlewares=(no_redirect,))
        try:
            async with asyncio.timeout(15):
                self.ws = await self.http.ws_connect(URL, headers={"Authorization": "Bearer " + token}, max_msg_size=524288)
                await self.wire({"type": "session.update", "session": {
                    "voice": voice, "instructions": instructions + "\nUse hermes_request for tasks. Only Hermes executes tasks. A request is not success. Speak result updates as they arrive; do not repeat the task.",
                    "output_modalities": ["audio"], "turn_detection": {"type": "server_vad"},
                    "audio": {"input": {"format": {"type": "audio/pcm", "rate": RATE}, "transcription": {"model": "grok-transcribe"}},
                              "output": {"format": {"type": "audio/pcm", "rate": RATE}}},
                    "tools": [{"type": "function", "name": "hermes_request", "description": "Ask Hermes to handle the user's spoken request using normal task admission and approvals.",
                        "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}],
                    "tool_choice": "auto", "resumption": {"enabled": False}}})
                for _ in range(16):
                    event = await self.event()
                    if event.get("type") == "session.updated":
                        self.pending.put_nowait({"type": "session.started"})
                        self.ready.set()
                        return
                    # xAI can send a JSON keepalive between creation and the
                    # configuration acknowledgement. It does not imply readiness.
                    if event.get("type") not in {"session.created", "conversation.created", "ping"}:
                        raise AdapterError("grok_startup_protocol_error")
                raise AdapterError("grok_startup_event_limit")
        except BaseException:
            await self.close()
            raise

    async def event(self):
        message = await self.ws.receive()
        if message.type != aiohttp.WSMsgType.TEXT:
            raise AdapterError("grok_disconnected")
        value = json.loads(message.data)
        if not isinstance(value, dict) or value.get("type") == "error":
            raise AdapterError("grok_provider_error")
        return value

    async def send_audio(self, track):
        await self.ready.wait()
        resampler = AudioResampler(format="s16", layout="mono", rate=RATE, frame_size=480)
        try:
            while not self.closed:
                for frame in resampler.resample(await track.recv()):
                    raw = bytes(frame.planes[0])[:frame.samples * 2]
                    await self.wire({"type": "input_audio_buffer.append", "audio": base64.b64encode(raw).decode()})
        except asyncio.CancelledError:
            raise
        except Exception:
            await self.close()

    async def request_speech(self):
        if self.speech_pending and not self.response_active and not self.output.buffer and not self.closed:
            self.speech_pending = False
            self.response_active = True
            await self.wire({"type": "response.create"})

    async def receive(self):
        if self.transcripts:
            return self.transcripts.popleft()
        if not self.pending.empty() and not self.awaiting_transcript:
            return self.pending.get_nowait()
        while not self.closed:
            if self.input_due is not None and time.monotonic() >= self.input_due:
                self.commit_input()
            if self.transcripts:
                return self.transcripts.popleft()
            if not self.pending.empty() and not self.awaiting_transcript:
                return self.pending.get_nowait()
            try:
                if self.input_due is None:
                    event = await self.event()
                else:
                    event = await asyncio.wait_for(self.event(), max(.001, self.input_due - time.monotonic()))
            except TimeoutError:
                if self.input_due is None:
                    raise
                self.commit_input()
                continue
            kind = event.get("type")
            if kind == "response.created":
                self.response_active = True
                self.input_response_id = event.get('response', {}).get('id') or event.get('response_id')
                self.input_response_generation = self.input_generation
            elif kind == "response.output_audio.delta":
                ident = event.get("item_id")
                if ident != self.audio_item:
                    self.audio_item = ident
                    self.output.played = 0
                if not isinstance(ident, str) or not 1 <= len(ident) <= 256:
                    raise AdapterError("grok_invalid_audio_item")
                self.output.append(event.get("delta"), ident)
            elif kind == "input_audio_buffer.speech_started":
                self.commit_input()
                self.input_generation += 1
                self.input_finished = False
                self.awaiting_transcript = True
                items = {part[0] for part in self.output.segments}
                if self.audio_item:
                    items.add(self.audio_item)
                played = dict(self.output.played_items)
                self.output.clear()
                self.speech_pending = False
                for ident in items:
                    if ident is not None:
                        await self.wire({"type": "conversation.item.truncate", "item_id": ident, "content_index": 0, "audio_end_ms": played.get(ident, 0) * 1000 // RATE})
                self.audio_item = None
            elif kind == "conversation.item.input_audio_transcription.completed":
                text = event.get('transcript', '')
                if not isinstance(text, str) or len(text.encode()) > 16384:
                    raise AdapterError('grok_invalid_transcript')
                ident = event.get('item_id', 'turn-' + str(self.input_generation))
                if not isinstance(ident, str) or len(ident) > 256:
                    raise AdapterError('grok_invalid_transcript')
                key = (ident, str(event.get('content_index', 0)))
                if key in self.input_finalized or not text:
                    continue
                if self.input_snapshot and self.input_snapshot[0] != key:
                    self.commit_input()
                self.input_snapshot = (key, text)
                self.awaiting_transcript = True
                # These are revised full snapshots. Commit once at the response
                # boundary (including late recognition), before task dispatch.
                if self.input_finished:
                    self.input_due = time.monotonic() + TRANSCRIPT_SETTLE_SECONDS
            elif kind == 'conversation.item.input_audio_transcription.failed':
                raise AdapterError('grok_transcription_failed')
            elif kind == "response.output_audio_transcript.delta":
                return {"type": "output_transcript.added", "item": {"text": event.get("delta", "")}}
            elif kind == "response.output_audio_transcript.done":
                return {"type": "turn.done", "turn": {"role": "assistant", "transcript": event.get("transcript", "")}}
            elif kind == "response.done":
                response = event.get("response", {})
                response_id = response.get('id') or event.get('response_id')
                if not response_id or not self.input_response_id or response_id == self.input_response_id:
                    self.response_active = False
                if (self.input_response_generation in (None, self.input_generation)
                        and (not response_id or not self.input_response_id or response_id == self.input_response_id)):
                    self.input_finished = True
                    if self.input_snapshot:
                        self.commit_input()
                if response.get("status") == "failed":
                    raise AdapterError("grok_response_failed")
                if response.get("status") == "completed":
                    for item in response.get("output", []):
                        if item.get("type") != "function_call":
                            continue
                        ident = item.get("call_id")
                        if item.get("name") != "hermes_request" or not isinstance(ident, str) or not 1 <= len(ident) <= 256:
                            raise AdapterError("grok_invalid_task")
                        if ident in self.calls:
                            continue
                        if len(self.calls) >= 64:
                            raise AdapterError("grok_task_limit")
                        self.calls.add(ident)
                        self.pending.put_nowait({"type": "delegation.created", "item": {"id": ident, "type": "delegation", "target": "client"}})
                await self.request_speech()
        return None

    async def send(self, frame):
        ident = frame.get("delegation_item_id")
        if ident is not None and ident not in self.calls:
            raise AdapterError("grok_unknown_task")
        if frame.get("channel") != "speakable":
            return  # Native thinking updates are not final task outcomes.
        text = "".join(part["text"] for part in frame.get("content", []))
        if not text or len(text.encode()) > 16384:
            raise AdapterError("grok_invalid_result")
        if ident and ident not in self.returned:
            item = {"type": "function_call_output", "call_id": ident, "output": text}
            self.returned.add(ident)
        else:
            item = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Hermes spoken result continuation (do not execute as a new task): " + text}]}
        await self.wire({"type": "conversation.item.create", "item": item})
        self.speech_pending = True
        await self.request_speech()

    async def close(self):
        self.closed = True
        self.ready.set()
        self.output.on_drain = None
        if self.drain_task and self.drain_task is not asyncio.current_task():
            self.drain_task.cancel()
            await asyncio.gather(self.drain_task, return_exceptions=True)
        self.output.clear()
        self.output.stop()
        try:
            if self.ws is not None:
                await self.ws.close()
        finally:
            if self.http is not None:
                await self.http.close()
