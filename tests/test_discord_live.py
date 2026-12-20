import hermetic  # noqa: F401,I001  (isolated HOME: must come first)
import asyncio
import base64
from types import SimpleNamespace as NS
import unittest
import threading
from unittest.mock import patch
from discord_live import Conversation, Transcript, OwnedDelegation, DELEGATION, adapter_class, pcm_rows, take_native_audio, discord_instructions

class PersonaTests(unittest.TestCase):
    def test_legacy_tools_voice_live_still_works(self):
        native=NS(live_instructions=lambda: 'Legacy rules.')
        with patch.dict('sys.modules', {'speech.voice.live': None, 'tools.voice_live': native}):
            self.assertIn('Legacy rules.',discord_instructions())
    def test_profile_instructions_resolved_for_each_call(self):
        native=NS(live_instructions=lambda: 'Native delegation rules. Active profile: first agent.')
        with patch.dict('sys.modules', {'speech.voice.live': native}):
            first=discord_instructions()
            native.live_instructions=lambda: 'Native delegation rules. Active profile: second agent.'
            second=discord_instructions()
        self.assertIn('first agent',first)
        self.assertNotIn('first agent',second)
        self.assertIn('second agent',second)
        for instructions in (first,second):
            self.assertIn('Native delegation rules.',instructions)
            self.assertIn('native Discord approval prompt',instructions)
            self.assertIn('Never claim work succeeded without a Hermes result.',instructions)

class NativeBase:
    def __init__(self):
        self.allowed=True;self.calls=[];self.finished=[];self._client=NS(user=NS(id=9));self._voice_mode_getter=lambda _: 'all'
        member=NS(id=7,bot=False)
        self.vc=NS(channel=NS(id=20,members=[member]),guild=NS(id=10),is_connected=lambda:True)
        self._voice_clients={10:self.vc};self._voice_sources={10:{'user_id':'7'}}
        self._voice_text_channels={10:30}
    def _is_allowed_user(self,user,**kwargs):return self.allowed and user=='7'
    def set_message_handler(self,handler):self.handler=handler
    async def handle_message(self,event):
        self.calls.append(event);event._gateway_accepted=True
        self.result=await self.handler(event)
        await self.on_processing_complete(event,'success')
    async def on_processing_complete(self,event,outcome):self.finished.append(event)
    def _should_auto_tts_for_chat(self,chat_id):return True
    def _streaming_tts_turn_completed(self,*args,**kwargs):return False

class GuardTests(unittest.TestCase):
    def setUp(self):
        self.adapter=NativeBase();self.c=Conversation(self.adapter,10,NS());self.c.bind();self.c.receipt=lambda *a,**k:None
    def test_one_native_authorized_speaker(self):self.c.guard()
    def test_native_voice_off_stops_live_audio(self):
        self.adapter._voice_mode_getter=lambda _: 'off'
        with self.assertRaises(RuntimeError):self.c.guard()
    def test_authorization_revoked(self):
        self.adapter.allowed=False
        with self.assertRaises(RuntimeError):self.c.guard()
    def test_additional_listener_stops_playback(self):
        self.adapter.vc.channel.members.append(NS(id=8,bot=False))
        with self.assertRaises(RuntimeError):self.c.guard()
    def test_departed_operator(self):
        self.adapter.vc.channel.members=[]
        with self.assertRaises(RuntimeError):self.c.guard()
    def test_changed_channel(self):
        self.adapter.vc.channel.id=21
        with self.assertRaises(RuntimeError):self.c.guard()
    def test_changed_text_binding(self):
        self.adapter._voice_text_channels[10]=31
        with self.assertRaises(RuntimeError):self.c.guard()
    def test_changed_owner(self):
        self.adapter._voice_sources[10]={'user_id':'8'}
        with self.assertRaises(RuntimeError):self.c.guard()
    def test_other_bots_cannot_listen(self):
        self.adapter.vc.channel.members.append(NS(id=8,bot=True))
        with self.assertRaises(RuntimeError):self.c.guard()
    def test_bot_listeners_do_not_change_human_identity(self):
        self.adapter.vc.channel.members.append(NS(id=9,bot=True));self.c.guard()

class DelegationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.adapter=adapter_class(NativeBase,NS())()
        self.c=Conversation(self.adapter,10,NS());self.c.bind();self.c.receipt=lambda *a,**k:None
        self.spoken=[]
        async def speak(ident,text):self.c.guard();self.spoken.append((ident,text))
        self.c.speak=speak
        async def handler(event):
            self.assertFalse(event.internal);self.assertFalse(event.allow_gateway_control)
            self.assertTrue(self.adapter._streaming_tts_turn_completed('session'))
            return 'Native Hermes result'
        self.adapter.set_message_handler(handler)
    def event(self,user='7'):
        return NS(source=NS(user_id=user,chat_id='30'),internal=False,allow_gateway_control=True,_gateway_accepted=False)
    async def test_exact_native_event_result_and_no_tts(self):
        owned=OwnedDelegation(self.c,'d1');self.c.pending=owned
        token=DELEGATION.set(owned)
        try:await self.adapter.handle_message(self.event())
        finally:DELEGATION.reset(token)
        self.assertEqual(self.spoken,[('d1','Native Hermes result')])
        self.assertEqual(len(self.adapter.calls),1);self.assertEqual(len(self.adapter.finished),1)
        self.assertTrue(owned.accepted);self.assertIsNone(self.c.pending)
        self.assertFalse(self.adapter._streaming_tts_turn_completed('session'))
    async def test_wrong_speaker_never_reaches_native_handler(self):
        owned=OwnedDelegation(self.c,'d1');token=DELEGATION.set(owned)
        try:
            with self.assertRaises(RuntimeError):await self.adapter.handle_message(self.event('8'))
        finally:DELEGATION.reset(token)
        self.assertEqual(self.adapter.calls,[])
    async def test_duplicate_event_refused(self):
        owned=OwnedDelegation(self.c,'d1',event=object());token=DELEGATION.set(owned)
        try:
            with self.assertRaises(RuntimeError):await self.adapter.handle_message(self.event())
        finally:DELEGATION.reset(token)
    async def test_unrelated_completion_never_spoken(self):
        self.c.pending=OwnedDelegation(self.c,'real')
        await self.c.complete(OwnedDelegation(self.c,'other',response='private other task'),'success')
        self.assertEqual(self.spoken,[])
    async def test_revoked_room_cannot_receive_task_result(self):
        owned=OwnedDelegation(self.c,'d1',response='native result');self.c.pending=owned
        self.adapter.allowed=False
        with self.assertRaises(RuntimeError):await self.c.complete(owned,'success')
        self.assertEqual(self.spoken,[])
    async def test_native_callback_rejection_no_second_agent(self):
        self.c.transcript.append('user','Do a task')
        async def reject(**kwargs):pass
        self.adapter._voice_input_callback=reject
        owned=OwnedDelegation(self.c,'d1');self.c.pending=owned
        await self.c.delegate(owned)
        self.assertFalse(owned.accepted);self.assertEqual(self.adapter.calls,[])
        self.assertIn('did not accept',self.spoken[0][1])

class NativeReceiverTests(unittest.TestCase):
    def receiver(self,buffers,mapping):
        return NS(_lock=threading.Lock(),_buffers=buffers,_ssrc_to_user=mapping,
                  _last_packet_time={key:1 for key in buffers})
    def test_rtp_stream_is_resolved_to_native_user_before_authorization(self):
        pcm=bytes([1,2,3,4])*960
        r=self.receiver({39421:bytearray(pcm)},{39421:800000000000000007})
        self.assertEqual(take_native_audio(r,'800000000000000007'),[pcm])
        self.assertEqual(r._buffers,{})
        self.assertEqual(r._last_packet_time,{})
        self.assertEqual(r._ssrc_to_user,{39421:800000000000000007})
    def test_unmapped_stream_is_not_assumed_to_be_operator(self):
        r=self.receiver({39421:bytearray(3840)},{})
        self.assertEqual(take_native_audio(r,'800000000000000007'),[])
    def test_other_mapped_user_blocks_entire_batch(self):
        r=self.receiver({39421:bytearray(3840),39422:bytearray(3840)},
                        {39421:800000000000000007,39422:12345})
        with self.assertRaisesRegex(RuntimeError,'unexpected_voice_speaker'):
            take_native_audio(r,'800000000000000007')
    def test_multiple_streams_for_same_native_user(self):
        r=self.receiver({100:bytearray(b'1234'),200:bytearray(b'5678')},{100:7,200:7})
        self.assertEqual(take_native_audio(r,'7'),[b'1234',b'5678'])
    # Hermes v1.0.8: no SPEAKING after a rejoin; native records the arrival-time speaker.
    def test_native_capture_speaker_is_used_without_speaking_event(self):
        r=self.receiver({39421:bytearray(b'abcd')},{});r._capture_speaker={39421:7}
        self.assertEqual(take_native_audio(r,'7'),[b'abcd'])
        self.assertEqual(r._capture_speaker,{})
    def test_mixed_capture_record_is_discarded(self):
        r=self.receiver({39421:bytearray(b'abcd')},{});r._capture_speaker={39421:0}
        self.assertEqual(take_native_audio(r,'7'),[])
    def test_captured_other_speaker_blocks_batch(self):
        r=self.receiver({39421:bytearray(b'abcd')},{});r._capture_speaker={39421:12345}
        with self.assertRaisesRegex(RuntimeError,'unexpected_voice_speaker'):
            take_native_audio(r,'7')
    def test_speaking_mapping_wins_over_capture_record(self):
        r=self.receiver({39421:bytearray(b'abcd')},{39421:7});r._capture_speaker={39421:12345}
        self.assertEqual(take_native_audio(r,'7'),[b'abcd'])

class StartupTests(unittest.IsolatedAsyncioTestCase):
    async def test_blocked_discord_notice_does_not_delay_microphone(self):
        adapter=adapter_class(NativeBase,NS())()
        receiver=NS(_lock=threading.Lock(),_buffers={},_ssrc_to_user={39421:7},
                    _last_packet_time={},_running=True)
        adapter._voice_receivers={10:receiver}
        adapter._reset_voice_timeout=lambda _:None
        notice_started=asyncio.Event();audio_forwarded=asyncio.Event();notice_cancelled=asyncio.Event()
        never=asyncio.Event();seen=[]
        async def send_notice(*args,**kwargs):
            notice_started.set()
            try:await never.wait()
            finally:notice_cancelled.set()
        adapter.send=send_notice
        async def start(c):c.bind();seen.append(c)
        original_close=Conversation.close
        async def close(c):
            adapter._voice_clients.clear()
            await original_close(c)
        original_send=Conversation.send
        async def send_audio(c,row):
            await original_send(c,row)
            if row.get('kind')=='audio':audio_forwarded.set();c.stop.set()
        with patch.object(Conversation,'start',start),patch.object(Conversation,'close',close), \
             patch.object(Conversation,'send',send_audio),patch.object(Conversation,'receipt',lambda *a,**k:None):
            task=asyncio.create_task(adapter._voice_listen_loop(10))
            try:
                await asyncio.wait_for(notice_started.wait(),1)
                with receiver._lock:receiver._buffers[39421]=bytearray(3840)
                await asyncio.wait_for(audio_forwarded.wait(),.5)
                await asyncio.wait_for(task,1)
                self.assertTrue(notice_cancelled.is_set())
                self.assertIn('first_input_pcm',seen[0].telemetry['startup_seconds'])
            finally:
                task.cancel();await asyncio.gather(task,return_exceptions=True)
    async def test_notice_failure_does_not_close_conversation(self):
        adapter=NativeBase()
        async def failure(*args):raise RuntimeError('fixture REST failure')
        adapter.send=failure;c=Conversation(adapter,10,NS());c.bind();c.receipt=lambda *a,**k:None
        await c.notify_ready()
        self.assertFalse(c.stop.is_set());self.assertFalse(c.closed)
        self.assertEqual(c.telemetry['ready_notice'],'not_delivered')

class TranscriptTests(unittest.TestCase):
    def test_audio_ipc_rows_are_bounded_and_lossless(self):
        pcm=bytes(3840*75);rows=list(pcm_rows(pcm))
        self.assertTrue(all(len(row['data'])<22000 for row in rows))
        self.assertEqual(b''.join(base64.b64decode(row['data']) for row in rows),pcm)
        with self.assertRaises(RuntimeError):list(pcm_rows(bytes(3840*101)))
    def test_last_user_request(self):
        t=Transcript();t.append('user','Do ');t.append('user','this task')
        t.append('assistant','Checking');self.assertEqual(t.prompt(),'Do this task')
    def test_context_bounded(self):
        t=Transcript()
        for _ in range(50):t.append('user','a'*16000);t.append('assistant','b'*16000)
        self.assertLessEqual(sum(len(x) for _,x in t.turns),32768)

if __name__=='__main__':unittest.main()


class PlaybackBurstTests(unittest.IsolatedAsyncioTestCase):
    async def test_chatgpt_start_burst_does_not_drop_the_call(self):
        # ChatGPT sent ~200 x 20 ms frames in 0.1 s at call start; a 100-frame queue hung up.
        adapter=NativeBase();c=Conversation(adapter,10,NS());c.bind();c.receipt=lambda *a,**k:None
        frame=base64.b64encode(bytes(3840)).decode()
        lines=[('{"kind":"audio","data":"%s"}\n'%frame).encode() for _ in range(250)]+[b'']
        class Out:
            async def readline(self):return lines.pop(0)
        c.process=NS(stdout=Out())
        await c.read()
        self.assertEqual(c.playback.qsize(),250)
        self.assertNotIn('error',c.telemetry)
    async def test_read_failure_is_recorded(self):
        adapter=NativeBase();c=Conversation(adapter,10,NS());c.bind();c.receipt=lambda *a,**k:None
        class Out:
            async def readline(self):return b'not json\n'
        c.process=NS(stdout=Out())
        await c.read()
        self.assertTrue(c.stop.is_set());self.assertIn('error',c.telemetry)
