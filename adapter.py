"""Headless native Hermes voice adapter. No UI, agent, credential store or retries.

Staged implementation, not activated. The upstream transport is injected so the
native WebRTC and event contract can be tested without provider access.
"""
import asyncio
import json
import time
import uuid

from aiortc import RTCConfiguration, RTCPeerConnection, RTCIceServer, RTCSessionDescription
from ice_policy import STUN_URL, gather_scope
from telemetry import NullTimeline
from persona import agent_name


class AdapterError(RuntimeError):
    pass


def context_frames(text, delegation=None, channel="speakable"):
    if not isinstance(text, str) or len(text.encode()) > 16384:
        raise AdapterError("invalid context")
    chunks, chunk = [], ""
    for char in text:
        if len((chunk + char).encode()) > 500:
            chunks.append(chunk)
            chunk = ""
        chunk += char
    if chunk:
        chunks.append(chunk)
    return [
        {
            "type": "delegation.context.append" if delegation else "session.context.append",
            **({"delegation_item_id": delegation} if delegation else {}),
            "channel": channel,
            "content": [{"type": "input_text", "text": part}],
        }
        for part in chunks
    ]


class NativeCall:
    def __init__(self, upstream, timeline=None, client_ice_mode="direct"):
        if client_ice_mode not in {"direct", "tailnet"}:
            raise ValueError("invalid_client_ice_mode")
        self.client_ice_mode = client_ice_mode
        self.upstream = upstream
        self.timeline = timeline or NullTimeline()
        self.last_role = None
        self.answered = set()
        self.id = "native_" + uuid.uuid4().hex
        self.client = RTCPeerConnection(RTCConfiguration(iceServers=[
            RTCIceServer(urls=STUN_URL),
        ] if client_ice_mode == "direct" else []))
        self.provider = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.native_audio = getattr(upstream, "native_audio", False)
        self.events = None
        self.pending = []
        self.delegations = set()
        self.seen_delegations = set()
        self.started_at = time.monotonic()
        self.closed = False
        self.tasks = set()
        self.close_task = None
        self.commands = asyncio.Queue(maxsize=32)
        self.transcript_parts = {"user": "", "assistant": ""}
        self.upstream_ready = None

        @self.client.on("track")
        def microphone(track):
            if track.kind != "audio":
                self.spawn(self.close("invalid_media"))
                return
            if self.native_audio:
                self.spawn(self.upstream.send_audio(track))
            else:
                self.provider.addTrack(track)

        @self.provider.on("track")
        def speaker(track):
            if track.kind == "audio":
                # The native offer already created an audio sender/transceiver.
                transceiver = self.client.getTransceivers()[0]
                transceiver.sender.replaceTrack(track)
                transceiver.direction = "sendrecv"

        @self.client.on("datachannel")
        def datachannel(channel):
            if channel.label != "oai-events" or self.events is not None:
                self.spawn(self.close("invalid_control_channel"))
                return
            self.events = channel

            @channel.on("message")
            def message(raw):
                try:
                    if not isinstance(raw, str) or len(raw.encode()) > 32768:
                        raise AdapterError("invalid control frame")
                    self.commands.put_nowait(json.loads(raw))
                except Exception:
                    self.spawn(self.close("invalid_control_frame"))

            @channel.on("close")
            def closed():
                self.spawn(self.close("client_disconnected"))

            # aiortc announces incoming channels once they are open.
            pending, self.pending = self.pending, []
            for frame in pending:
                self.emit(frame)

        for peer in (self.client, self.provider):
            @peer.on("connectionstatechange")
            async def state_changed(peer=peer):
                if peer.connectionState in {"failed", "closed"} and not self.closed:
                    await self.close("connection_lost")

    def spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    def emit(self, frame):
        if self.closed:
            return
        if self.events is not None and self.events.readyState == "open":
            self.events.send(json.dumps(frame))
        else:
            if len(self.pending) >= 64:
                raise AdapterError("control queue full")
            self.pending.append(frame)

    async def start(self, sdp, session):
        try:
            if not isinstance(sdp, str) or len(sdp.encode()) > 262144:
                raise AdapterError("invalid offer")
            media = [line for line in sdp.splitlines() if line.startswith("m=")]
            if len(media) != 2 or not media[0].startswith("m=audio ") or not media[1].startswith("m=application "):
                raise AdapterError("native audio and control offer required")
            # Receipt shows which agent name the call carried (never the instructions).
            self.timeline.note("agent_name", agent_name((session or {}).get("instructions")) or "none")
            async with asyncio.timeout(25):
                await self.client.setRemoteDescription(RTCSessionDescription(sdp, "offer"))
                if self.native_audio:
                    # The provider connects while the app finishes its own WebRTC
                    # handshake: the answer goes back now, session.started still comes
                    # only from the real provider connection (see read()).
                    validate = getattr(self.upstream, "validate", None)
                    if validate is not None:
                        validate(session)
                    self.upstream_ready = self.spawn(self.upstream.start(session))
                    self.client.addTrack(self.upstream.output)
                else:
                    offer = await self.provider.createOffer()
                    with gather_scope("provider"):
                        await self.provider.setLocalDescription(offer)
                    answer = await self.upstream.start(self.provider.localDescription.sdp, session)
                    await self.provider.setRemoteDescription(RTCSessionDescription(answer, "answer"))
                with gather_scope("client", mode=self.client_ice_mode):
                    await self.client.setLocalDescription(await self.client.createAnswer())
            self.spawn(self.read())
            self.spawn(self.write())
            return {
                "session": {"id": self.id},
                "transport": {"type": "webrtc", "sdp": self.client.localDescription.sdp},
            }
        except BaseException:
            await self.close("startup_failed")
            raise

    def transcript(self, role, text):
        if not isinstance(text, str) or len(text.encode()) > 16384:
            raise AdapterError("invalid transcript")
        self.transcript_parts[role] += text
        if len(self.transcript_parts[role]) > 32768:
            raise AdapterError("transcript limit")
        if text and role != self.last_role:
            self.timeline.event("user_text" if role == "user" else "reply_text")
            self.last_role = role
        ms = int((time.monotonic() - self.started_at) * 1000)
        self.emit({
            "type": "session.input_transcript.delta" if role == "user" else "session.output_transcript.delta",
            "delta": text, "start_ms": ms, "end_ms": ms,
        })

    async def wait_upstream(self):
        if self.upstream_ready is not None:
            await asyncio.wait_for(asyncio.shield(self.upstream_ready), 25)

    async def read(self):
        try:
            await self.wait_upstream()
            if self.upstream_ready is not None:
                self.timeline.mark("provider_ready")
            while not self.closed:
                frame = await self.upstream.receive()
                if frame is None:
                    await self.close("provider_disconnected")
                    return
                kind = frame.get("type")
                if kind == "session.started":
                    persona = getattr(self.upstream, "persona_context", None)
                    if persona:
                        # Before the app's own appends, so identity and voice rules come first.
                        frames = context_frames(persona, None, "commentary")
                        for item in frames:
                            await asyncio.wait_for(self.upstream.send(item), 3)
                        self.timeline.note("persona_context_frames", len(frames))
                    self.timeline.mark("session_started")
                    self.emit({"type": "session.started", "session": {"id": self.id}})
                elif kind in {"input_transcript.added", "output_transcript.added"}:
                    self.transcript("user" if kind.startswith("input") else "assistant", frame["item"]["text"])
                elif kind == "turn.done":
                    role, text = frame["turn"]["role"], frame["turn"]["transcript"]
                    if role not in self.transcript_parts or not isinstance(text, str):
                        raise AdapterError("invalid transcript")
                    previous = self.transcript_parts[role]
                    # Emit only the missing suffix of a final transcript.
                    if text.startswith(previous):
                        self.transcript(role, text[len(previous):])
                    elif not previous:
                        self.transcript(role, text)
                    self.transcript_parts[role] = ""
                elif kind == "delegation.created":
                    item = frame["item"]
                    ident = item["id"]
                    if item.get("target") != "client" or item.get("type") != "delegation" or not isinstance(ident, str) or not 1 <= len(ident) <= 256:
                        raise AdapterError("invalid delegation")
                    if ident in self.seen_delegations:
                        continue
                    if len(self.seen_delegations) >= 64:
                        raise AdapterError("delegation limit")
                    self.seen_delegations.add(ident)
                    self.delegations.add(ident)
                    self.timeline.event("delegation_created")
                    self.emit({"type": "session.delegation.created", "delegation": {
                        "id": ident, "type": "delegation", "target": "client",
                    }})
                elif kind == "session.closed":
                    await self.close("provider_closed")
                    return
                elif kind == "error":
                    await self.close("provider_error")
                    return
                # Audio already flows on WebRTC. Metadata/unknown events never
                # authorize a Hermes task or a second execution environment.
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            await self.close("provider_start_timeout")
        except AdapterError as exc:
            # Fixed local codes only: never forward provider payloads or secrets.
            reason = str(exc)
            safe = {'grok_audio_limit', 'grok_disconnected', 'grok_provider_error',
                    'grok_response_failed', 'grok_transcription_failed',
                    'grok_subscription_credential_unavailable', 'grok_subscription_credential_required',
                    'grok_redirect_refused', 'grok_startup_protocol_error', 'grok_startup_event_limit'}
            await self.close(reason if reason in safe else 'provider_protocol_error')
        except Exception:
            await self.close("provider_protocol_error")

    async def write(self):
        try:
            await self.wait_upstream()
            while not self.closed:
                event = await self.commands.get()
                if not isinstance(event, dict):
                    raise AdapterError("invalid control event")
                kind = event.get("type")
                if kind == "session.close":
                    await self.close("close_requested")
                    return
                if kind in {"session.input_audio.mute", "session.input_audio.unmute"}:
                    # Native UI disables its own microphone track. Do not invent
                    # an unsupported subscription control command.
                    continue
                channels = {
                    "session.thinking.append": "commentary",
                    "session.commentary.append": "speakable",
                    "session.instructions.append": "commentary",
                }
                if kind not in channels:
                    raise AdapterError("unsupported native command")
                ident = event.get("delegation_id")
                if ident is not None and ident not in self.delegations:
                    raise AdapterError("unknown delegation")
                if kind == "session.commentary.append" and ident is not None and ident not in self.answered:
                    self.answered.add(ident)
                    self.timeline.event("result_from_hermes")
                for frame in context_frames(event.get("content"), ident, channels[kind]):
                    await asyncio.wait_for(self.upstream.send(frame), 3)
        except asyncio.CancelledError:
            raise
        except Exception:
            await self.close("control_protocol_error")

    async def close(self, reason="close_requested"):
        if self.close_task is None:
            self.timeline.note("close_reason", reason)
            self.emit({"type": "session.closed", "reason": reason})
            self.closed = True
            self.close_task = asyncio.create_task(self.release())
        # Reader/writer callbacks must not wait for cleanup that cancels them.
        if asyncio.current_task() not in self.tasks:
            await asyncio.shield(self.close_task)

    async def release(self):
        for task in tuple(self.tasks):
            task.cancel()
        await asyncio.gather(*tuple(self.tasks), return_exceptions=True)
        try:
            await asyncio.wait_for(self.upstream.close(), 3)
        finally:
            await asyncio.gather(self.client.close(), self.provider.close())
            self.pending.clear()
            self.delegations.clear()
