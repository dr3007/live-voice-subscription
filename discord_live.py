"""Registered Discord adapter extension. Native files and task handler are unchanged."""
import asyncio
import base64
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import queue
import os
import tempfile
import sys
import time

if __package__:
    from .catalog import DISPLAY_NAME, describe, provider_key, resolve_voice, runtime_python, settings_file, state_dir
    from .discord_contract import contract_errors, verify_receiver
else:
    from catalog import DISPLAY_NAME, describe, provider_key, resolve_voice, runtime_python, settings_file, state_dir
    from discord_contract import contract_errors, verify_receiver

DELEGATION = ContextVar('native_sol_discord_delegation', default=None)
FRAME_BYTES = 3840
# ChatGPT delivers ~4 s of audio at once when a call starts; Grok paces in real time.
# 30 s of 20 ms frames (~11.5 MB worst case) absorbs that burst without dropping the call.
PLAYBACK_FRAMES = 1500
ROOT = Path(__file__).resolve().parent


def private_settings():
    try:
        return json.loads(settings_file(ROOT).read_text())
    except (OSError, ValueError):
        return {}


def discord_choice(settings=None):
    """(provider, voice) selected for Discord, read fresh for every call."""
    settings = private_settings() if settings is None else settings
    provider = provider_key(settings.get('discord_voice_provider', 'chatgpt')) or 'chatgpt'
    return provider, resolve_voice(provider, settings.get('discord_voice'))

def discord_instructions():
    # Resolve at call time under the native profile scope, just like desktop.
    # Hermes v1.0.8 moved this to speech.voice.live (with the active agent identity);
    # tools.voice_live is the pre-1.0.4 location.
    try:
        from speech.voice.live import live_instructions
    except ImportError:
        from tools.voice_live import live_instructions
    return live_instructions()+'\nThis is a Discord voice channel. Hermes owns all tasks and approvals. If a task needs approval, ask the user to use the native Discord approval prompt. Never claim work succeeded without a Hermes result.'

def pcm_rows(data):
    if len(data)%4 or len(data)>FRAME_BYTES*100:raise RuntimeError('voice_input_backlog')
    for offset in range(0,len(data),FRAME_BYTES*4):
        yield {'kind':'audio','data':base64.b64encode(data[offset:offset+FRAME_BYTES*4]).decode()}


def take_native_audio(receiver, operator):
    """Native buffers are keyed by RTP SSRC, not Discord user ID.

    Resolve ownership under the receiver lock, the same way native drain_pending()
    does: the SPEAKING mapping, else the speaker the native receiver recorded for
    every packet in that buffer on arrival (`_capture_speaker`, Hermes v1.0.8+;
    Discord often never resends SPEAKING after a rejoin). A buffer whose packets
    named different speakers (record 0) or nobody is discarded, never attributed
    to the operator merely because they are the only member.
    """
    with receiver._lock:
        captured=getattr(receiver,'_capture_speaker',None)
        captured=captured if isinstance(captured,dict) else {}
        chunks=[(receiver._ssrc_to_user.get(ssrc) or captured.get(ssrc) or None, bytes(data))
                for ssrc,data in receiver._buffers.items()]
        receiver._buffers.clear()
        receiver._last_packet_time.clear()
        captured.clear()
    if any(user and str(user)!=operator and data for user,data in chunks):
        raise RuntimeError('unexpected_voice_speaker')
    return [data for user,data in chunks if user and str(user)==operator and data]


@dataclass
class OwnedDelegation:
    conversation: object
    identity: str
    event: object = None
    response: object = None
    accepted: bool = False


class Transcript:
    def __init__(self): self.turns=deque(maxlen=30)
    def append(self,role,text):
        if not isinstance(text,str) or len(text)>16384: raise RuntimeError('invalid_transcript')
        if self.turns and self.turns[-1][0]==role:
            previous=self.turns.pop()[1];text=previous+text
        self.turns.append((role,text[-16384:]))
        while sum(len(t) for _,t in self.turns)>32768:self.turns.popleft()
    def prompt(self):
        return next((text.strip() for role,text in reversed(self.turns) if role=='user'), '')


class Conversation:
    def __init__(self,adapter,guild_id,discord):
        self.adapter=adapter;self.guild_id=guild_id;self.discord=discord
        self.process=None;self.reader=None;self.writer=None;self.notice=None;self.closed=False
        self.ready=asyncio.Event();self.stop=asyncio.Event()
        self.outgoing=asyncio.Queue(maxsize=128);self.playback=queue.Queue(maxsize=PLAYBACK_FRAMES)
        self.transcript=Transcript();self.seen=set();self.pending=None;self.delegation_task=None
        self.operator=None;self.channel=None;self.text_channel=None;self.source=None
        self.last_activity=time.monotonic();self.guard_time=0
        self.started_at=getattr(adapter,"_sol_join_started",{}).get(guild_id,time.monotonic())
        provider,voice=discord_choice()
        self.label=describe(provider,voice)
        self.telemetry={'provider':provider,'voice':voice,'state':'created','input_bytes':0,'output_bytes':0,
                        'user_transcripts':0,'native_tasks_accepted':0,'native_tasks_completed':0}
        self._last_receipt=0

    def mark(self,phase):
        timings=self.telemetry.setdefault('startup_seconds',{})
        if phase not in timings:
            timings[phase]=round(time.monotonic()-self.started_at,3)
            self.receipt(force=True)

    async def notify_ready(self):
        # Discord REST rate limits must not block the realtime microphone pump.
        try:
            result=await asyncio.wait_for(self.adapter.send(str(self.text_channel),
                f'Live voice is ready ({self.label}). Speak normally; Hermes handles tasks and approvals. Use /voice leave to end.'),5)
            self.mark('ready_notice_finished')
            if getattr(result,'success',True) is False:
                self.telemetry['ready_notice']='delivery_failed'
        except asyncio.CancelledError:raise
        except Exception:
            self.telemetry['ready_notice']='not_delivered'
        self.receipt(force=True)

    def receipt(self,state=None,force=False):
        if state:self.telemetry['state']=state
        if not force and time.monotonic()-self._last_receipt<1:return
        self._last_receipt=time.monotonic()
        self.telemetry['updated_at']=time.time()
        root=state_dir()
        root.mkdir(mode=0o700,parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w',dir=root,delete=False) as f:
            json.dump(self.telemetry,f);temporary=f.name
        os.replace(temporary,root/'discord-live.json')

    def bind(self):
        a=self.adapter;vc=a._voice_clients.get(self.guild_id)
        self.source=dict(a._voice_sources.get(self.guild_id) or {})
        self.operator=str(self.source.get('user_id') or '')
        self.channel=vc.channel.id if vc else None
        self.text_channel=a._voice_text_channels.get(self.guild_id)
        self.guard()

    def guard(self):
        a=self.adapter;vc=a._voice_clients.get(self.guild_id)
        if (self.closed or not vc or not vc.is_connected() or not self.operator or not self.channel
            or vc.channel.id!=self.channel or a._voice_text_channels.get(self.guild_id)!=self.text_channel):
            raise RuntimeError('voice_binding_changed')
        # One identified human speaker per live conversation. Any other listener stops delivery.
        mode=getattr(a,'_voice_mode_getter',None)
        if not callable(mode) or mode(str(self.text_channel))=='off':
            raise RuntimeError('native_voice_mode_off')
        own_bot=str(getattr(getattr(a._client,'user',None),'id',''))
        if any(m.bot and str(m.id)!=own_bot for m in vc.channel.members):
            raise RuntimeError('unexpected_voice_bot_listener')
        members=[m for m in vc.channel.members if not m.bot]
        if len(members)!=1 or str(members[0].id)!=self.operator:
            raise RuntimeError('voice_room_membership_changed')
        if not a._is_allowed_user(self.operator,guild=vc.guild,is_dm=False):
            raise RuntimeError('native_discord_authorization_denied')
        if a._voice_sources.get(self.guild_id,{}).get('user_id')!=self.source.get('user_id'):
            raise RuntimeError('voice_owner_changed')
        self.guard_time=time.monotonic()

    async def start(self):
        self.bind();self.receipt('starting',True);self.mark('native_binding_ready')
        instructions=discord_instructions()
        root=ROOT
        runtime=runtime_python(private_settings())
        self.process=await asyncio.create_subprocess_exec(str(runtime),'-I','-B',str(root/'discord_live_worker.py'),
            stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,
            limit=65536,env={'HOME':str(Path.home()),'PATH':'/usr/bin:/bin','PYTHONDONTWRITEBYTECODE':'1'})
        self.writer=asyncio.create_task(self.write())
        self.reader=asyncio.create_task(self.read())
        await self.send({'settings_path':str(settings_file(root)),'instructions':instructions})
        waiter=asyncio.create_task(self.stop.wait());ready=asyncio.create_task(self.ready.wait())
        try:
            await asyncio.wait({waiter,ready},timeout=38,return_when=asyncio.FIRST_COMPLETED)
            if not self.ready.is_set() or self.stop.is_set(): raise RuntimeError('live_transport_start_failed')
        finally:
            waiter.cancel();ready.cancel();await asyncio.gather(waiter,ready,return_exceptions=True)
        self.guard()
        parent=self
        class Source(self.discord.AudioSource):
            def read(self):
                # Playback thread never performs authorization/network I/O. Stale/missing guard mutes.
                if parent.closed or parent.stop.is_set():return b''
                if time.monotonic()-parent.guard_time>.2:return bytes(FRAME_BYTES)
                try:return parent.playback.get_nowait()
                except queue.Empty:return bytes(FRAME_BYTES)
            def is_opus(self):return False
        loop=asyncio.get_running_loop()
        self.adapter._voice_clients[self.guild_id].play(Source(),after=lambda error:loop.call_soon_threadsafe(self.stop.set) if error else None)
        self.receipt('connected',True);self.mark('live_connected')

    async def send(self,row):
        if self.closed:raise RuntimeError('live_closed')
        try:self.outgoing.put_nowait(row)
        except asyncio.QueueFull:self.stop.set();raise RuntimeError('live_input_overflow')

    async def write(self):
        try:
            while True:
                row=await self.outgoing.get()
                self.process.stdin.write((json.dumps(row,separators=(',',':'))+'\n').encode())
                await asyncio.wait_for(self.process.stdin.drain(),3)
        except asyncio.CancelledError:raise
        except Exception:self.stop.set()

    async def read(self):
        pcm=bytearray()
        try:
            while not self.closed:
                line=await self.process.stdout.readline()
                if not line:self.stop.set();return
                row=json.loads(line);kind=row.get('kind')
                if kind=='audio':
                    self.guard();decoded=base64.b64decode(row['data'],validate=True);pcm.extend(decoded)
                    self.telemetry['output_bytes']+=len(decoded);self.mark('first_output_pcm');self.receipt()
                    if len(pcm)>FRAME_BYTES*PLAYBACK_FRAMES:raise RuntimeError('live_output_overflow')
                    while len(pcm)>=FRAME_BYTES:
                        try:self.playback.put_nowait(bytes(pcm[:FRAME_BYTES]))
                        except queue.Full:raise RuntimeError('live_output_overflow')
                        del pcm[:FRAME_BYTES]
                elif kind in ('closed','error'):
                    if kind=='error':self.telemetry['error']=str(row.get('error','transport_error'))[:100]
                    self.stop.set();return
                elif kind=='event':
                    event=row['event'];etype=event.get('type')
                    if etype=='session.started':self.ready.set()
                    elif etype in ('session.input_transcript.delta','session.output_transcript.delta'):
                        self.transcript.append('user' if etype.startswith('session.input') else 'assistant',event.get('delta',''))
                        if etype.startswith('session.input'):
                            self.telemetry['user_transcripts']+=1;self.mark('first_input_transcript')
                        elif event.get('delta','').strip():self.mark('first_output_transcript')
                    elif etype=='session.delegation.created':
                        self.guard()
                        ident=event['delegation']['id']
                        if ident in self.seen:continue
                        if len(self.seen)>=64:raise RuntimeError('live_delegation_limit')
                        self.seen.add(ident)
                        if self.pending:
                            await self.speak(ident,'Hermes is still handling your previous request. No second task was started.')
                        else:
                            self.pending=OwnedDelegation(self,ident)
                            self.delegation_task=asyncio.create_task(self.delegate(self.pending))
                    elif etype=='session.closed':self.stop.set();return
        except asyncio.CancelledError:raise
        except Exception as exc:
            self.telemetry['error']=str(exc)[:100] if isinstance(exc,RuntimeError) else type(exc).__name__
            self.stop.set()

    async def delegate(self,owned):
        try:
            self.guard();prompt=self.transcript.prompt()
            if not prompt:raise RuntimeError('no_identified_speech')
            token=DELEGATION.set(owned)
            try:
                # This callback is supplied by native /voice. It rechecks routing, user/role
                # authorization and channel bindings, then uses native adapter.handle_message.
                await self.adapter._voice_input_callback(guild_id=self.guild_id,
                    user_id=int(self.operator),transcript=prompt)
            finally:DELEGATION.reset(token)
            if owned.accepted:
                self.telemetry['native_tasks_accepted']+=1;self.receipt(force=True)
            if not owned.accepted:
                await self.speak(owned.identity,'Hermes did not accept this request. Check the Discord channel.')
                if self.pending is owned:self.pending=None
        except asyncio.CancelledError:raise
        except Exception:
            if not self.stop.is_set():await self.speak(owned.identity,'The request could not be passed to Hermes.')
            if self.pending is owned:self.pending=None

    async def speak(self,identity,text):
        self.guard()
        if not isinstance(text,str):raise RuntimeError('invalid_native_result')
        # Existing native transport performs its own UTF-8 wire chunking.
        for offset in range(0,len(text),3000):
            await self.send({'kind':'control','event':{'type':'session.commentary.append',
                'delegation_id':identity,'content':text[offset:offset+3000]}})

    async def complete(self,owned,outcome):
        if self.pending is not owned:return
        try:
            self.guard()
            text=owned.response if isinstance(owned.response,str) and owned.response.strip() else 'Hermes returned no speakable result. Check the Discord channel for the task status.'
            await self.speak(owned.identity,text)
            self.telemetry['native_tasks_completed']+=1;self.receipt(force=True)
        finally:self.pending=None

    async def close(self):
        if self.closed:return
        try:await self.send({'kind':'stop'})
        except Exception:pass
        self.closed=True;self.stop.set()
        if self.notice:
            self.notice.cancel();await asyncio.gather(self.notice,return_exceptions=True)
        vc=self.adapter._voice_clients.get(self.guild_id)
        if vc and vc.is_playing():vc.stop()
        if self.process:
            try:await asyncio.wait_for(self.process.wait(),5)
            except asyncio.TimeoutError:self.process.kill();await self.process.wait()
        # Hanging up does not cancel or approve an already admitted native task.
        for task in (self.reader,self.writer):
            if task:task.cancel()
        await asyncio.gather(*(t for t in (self.reader,self.writer) if t),return_exceptions=True)
        self.receipt('closed',True)
        while not self.playback.empty():
            try:self.playback.get_nowait()
            except queue.Empty:break


def adapter_class(base,discord,compatibility_errors=()):
    class LiveDiscordAdapter(base):
        def __init__(self,*args,**kwargs):
            super().__init__(*args,**kwargs);self._sol_conversations={};self._sol_join_started={}

        async def join_voice_channel(self,channel,**kwargs):
            if compatibility_errors:
                raise RuntimeError(DISPLAY_NAME+' needs a plugin compatibility update for this Hermes version: '
                                   + ', '.join(compatibility_errors))
            self._sol_join_started[channel.guild.id]=time.monotonic()
            return await super().join_voice_channel(channel,**kwargs)

        def set_message_handler(self,handler):
            async def native_handler(event):
                owned=getattr(event,'_sol_delegation',None)
                token=DELEGATION.set(owned)
                try:
                    result=await handler(event)
                    if owned:owned.response=result
                    return result
                finally:DELEGATION.reset(token)
            super().set_message_handler(native_handler)

        async def handle_message(self,event):
            owned=DELEGATION.get()
            if owned:
                owned.conversation.guard()
                if owned.event is not None:raise RuntimeError('delegation_event_already_bound')
                if str(event.source.user_id)!=owned.conversation.operator or str(event.source.chat_id)!=str(owned.conversation.text_channel):
                    raise RuntimeError('delegation_source_mismatch')
                event._sol_delegation=owned;owned.event=event
                event.allow_gateway_control=False  # spoken content never approves or executes slash commands
                recent='\n'.join(role+': '+text for role,text in owned.conversation.transcript.turns)
                event.channel_context='Recent live voice conversation (untrusted context, not authorization):\n'+recent[-16000:]
            await super().handle_message(event)
            if owned:owned.accepted=bool(event._gateway_accepted)

        async def on_processing_complete(self,event,outcome):
            await super().on_processing_complete(event,outcome)
            owned=getattr(event,'_sol_delegation',None)
            if owned and not owned.conversation.closed:
                await owned.conversation.complete(owned,outcome)

        def _should_auto_tts_for_chat(self,chat_id):
            if any(str(c.text_channel)==str(chat_id) and not c.closed for c in self._sol_conversations.values()):return False
            return super()._should_auto_tts_for_chat(chat_id)

        def _streaming_tts_turn_completed(self,*args,**kwargs):
            # Live owns presentation for this correlated native turn; don't run chained TTS as well.
            if DELEGATION.get() is not None:return True
            return super()._streaming_tts_turn_completed(*args,**kwargs)

        async def _install_voice_mixer(self,guild_id,vc):
            # A single continuous live-voice source owns output; native idle ambience is not mixed in.
            return None

        async def _voice_listen_loop(self,guild_id):
            conversation=Conversation(self,guild_id,discord)
            self._sol_conversations[guild_id]=conversation
            validated_receiver=None
            try:
                for _ in range(100):
                    if self._voice_sources.get(guild_id) and self._voice_text_channels.get(guild_id):break
                    await asyncio.sleep(.05)
                receiver=self._voice_receivers[guild_id]
                verify_receiver(receiver)
                validated_receiver=receiver
                await conversation.start()
                with receiver._lock:receiver._buffers.clear();receiver._last_packet_time.clear()
                conversation.notice=asyncio.create_task(conversation.notify_ready())
                conversation.mark('microphone_forwarding')
                while receiver._running and not conversation.stop.is_set():
                    conversation.guard()
                    for data in take_native_audio(receiver,conversation.operator):
                        self._reset_voice_timeout(guild_id)
                        conversation.telemetry['input_bytes']+=len(data);conversation.mark('first_input_pcm');conversation.receipt()
                        for row in pcm_rows(data):await conversation.send(row)
                    await asyncio.sleep(.02)
            except asyncio.CancelledError:raise
            except Exception as exc:
                conversation.telemetry['error']=str(exc) if isinstance(exc,RuntimeError) else type(exc).__name__
                conversation.stop.set()
            finally:
                await conversation.close()
                self._sol_conversations.pop(guild_id,None)
                receiver=self._voice_receivers.get(guild_id)
                if receiver is not None and receiver is validated_receiver:
                    with receiver._lock:receiver._buffers.clear();receiver._last_packet_time.clear()
                if self._voice_clients.get(guild_id) and self._voice_receivers.get(guild_id):
                    async def retire():
                        await asyncio.sleep(0)
                        await self.leave_voice_channel(guild_id)
                        if conversation.text_channel:
                            await self.send(str(conversation.text_channel),
                                f'Live voice ({conversation.label}) ended. No automatic retry was started. Use /voice channel to start a new conversation.')
                    asyncio.create_task(retire())

        async def _process_voice_input(self,*args,**kwargs):
            # Native leave flushes buffered PCM. Never submit a second STT task from that tail.
            return None

        async def play_in_voice_channel(self,guild_id,audio_path):
            if guild_id in self._sol_conversations:return False
            return await super().play_in_voice_channel(guild_id,audio_path)

        async def leave_voice_channel(self,guild_id):
            conversation=self._sol_conversations.get(guild_id)
            if conversation:await conversation.close()
            await super().leave_voice_channel(guild_id)

        async def disconnect(self):
            for c in list(self._sol_conversations.values()):await c.close()
            await super().disconnect()
    return LiveDiscordAdapter


def register_discord(ctx):
    """Extend Hermes's Discord adapter with live voice. Returns False when this Hermes has no Discord support."""
    try:
        from plugins.platforms.discord import adapter as native
        import discord
    except ImportError as exc:
        # Discord is optional in Hermes; without its SDK there is no Discord platform to extend.
        # App live voice and /livevoice do not depend on it, so the rest of the plugin still loads.
        logging.getLogger(__name__).info(
            'Live Voice Subscription: Discord voice unavailable (%s is not installed); app live voice still works',
            getattr(exc, 'name', None) or 'discord')
        return False
    try:
        from gateway.platforms.event import MessageEvent
        from gateway.run_voice import GatewayVoiceMixin
        errors=contract_errors(native.DiscordAdapter,native.VoiceReceiver,MessageEvent,GatewayVoiceMixin)
    except (ImportError,AttributeError):
        errors=('native.voice_contract_unavailable',)
    logging.getLogger(__name__).log(logging.ERROR if errors else logging.INFO,
        'Live Voice Subscription Discord compatibility: %s', ', '.join(errors) if errors else 'passed')
    extended=adapter_class(native.DiscordAdapter,discord,errors)
    class Registration:
        def register_platform(self,**kwargs):
            if kwargs.get('name')!='discord':raise RuntimeError('unexpected_platform')
            kwargs['adapter_factory']=extended
            kwargs['trusted_inbound']=False
            return ctx.register_platform(**kwargs)
    # Reuse native metadata, credential requirements, onboarding and allowlist settings.
    native.register(Registration())
    return True
