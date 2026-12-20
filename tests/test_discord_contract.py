import hermetic  # noqa: F401,I001  (isolated HOME: must come first)
import asyncio
from dataclasses import dataclass, field
from types import SimpleNamespace as NS
import threading
import unittest
from unittest.mock import AsyncMock, patch
from discord_contract import contract_errors, verify_receiver
from discord_live import Conversation, adapter_class


class Native:
    async def join_voice_channel(self, channel, *, text_channel_id=None, source=None):
        self.joined = True
        return True
    async def leave_voice_channel(self, guild_id): pass
    async def disconnect(self): pass
    async def handle_message(self, event): pass
    async def on_processing_complete(self, event, outcome): pass
    def set_message_handler(self, handler): pass
    def _is_allowed_user(self, user, *, guild=None, is_dm=False): return True
    def _reset_voice_timeout(self, guild): pass
    def _should_auto_tts_for_chat(self, chat): return True
    def _streaming_tts_turn_completed(self, session): pass
    async def play_in_voice_channel(self, guild, path): pass
    async def send(self, chat, text): pass


class Voice:
    async def _handle_voice_channel_input(self, guild_id, user_id, transcript, *, adapter=None): pass


@dataclass
class Event:
    internal: bool = False
    allow_gateway_control: bool = True
    channel_context: str = ''
    _gateway_accepted: bool = field(default=False, init=False)


class ContractTests(unittest.TestCase):
    def check(self, base=Native, event=Event, receiver=NS(SAMPLE_RATE=48000, CHANNELS=2)):
        return contract_errors(base, receiver, event, Voice)

    def test_matching_contract(self): self.assertEqual(self.check(), ())

    def test_changed_native_authorization_signature(self):
        class Changed(Native):
            def _is_allowed_user(self, user): return True
        self.assertIn('adapter._is_allowed_user', self.check(base=Changed))

    def test_changed_native_task_lifecycle(self):
        class Changed(Native):
            def on_processing_complete(self, event, outcome): pass
        self.assertIn('adapter.on_processing_complete', self.check(base=Changed))

    def test_unsafe_event_default(self):
        @dataclass
        class Changed(Event): internal: bool = True
        self.assertIn('event.authorization_fields', self.check(event=Changed))

    def test_changed_pcm_format(self):
        self.assertIn('receiver.pcm_format', self.check(receiver=NS(SAMPLE_RATE=24000, CHANNELS=1)))

    def test_receiver_requires_explicit_ssrc_mapping(self):
        receiver=NS(_buffers={}, _last_packet_time={}, _lock=threading.Lock(), _running=True)
        with self.assertRaisesRegex(RuntimeError, '_ssrc_to_user'): verify_receiver(receiver)
        receiver._ssrc_to_user={}
        verify_receiver(receiver)

    def test_incompatible_update_refuses_before_native_join(self):
        adapter=adapter_class(Native, NS(), ('adapter._is_allowed_user',))()
        with self.assertRaisesRegex(RuntimeError, 'plugin compatibility update'):
            asyncio.run(adapter.join_voice_channel(NS(guild=NS(id=1))))
        self.assertFalse(getattr(adapter, 'joined', False))

    def test_compatible_native_join_preserves_arguments(self):
        adapter=adapter_class(Native, NS(), self.check())()
        self.assertTrue(asyncio.run(adapter.join_voice_channel(NS(guild=NS(id=1)), text_channel_id=2, source={})))


class ReceiverCleanupTests(unittest.IsolatedAsyncioTestCase):
    async def test_rejected_receiver_still_leaves_without_allocating_transport(self):
        for missing in ('_lock', '_buffers'):
            with self.subTest(missing=missing):
                left=asyncio.Event()
                class NativeLeaving(Native):
                    async def leave_voice_channel(self, guild_id):
                        self._voice_clients.pop(guild_id)
                        self._voice_receivers.pop(guild_id)
                        left.set()
                adapter=adapter_class(NativeLeaving, NS())()
                adapter._voice_sources={1:{'user_id':'7'}}
                adapter._voice_text_channels={1:2}
                adapter._voice_clients={1:NS(is_playing=lambda:False)}
                receiver=NS(_buffers={}, _last_packet_time={}, _ssrc_to_user={},
                            _lock=threading.Lock(), _running=True)
                delattr(receiver,missing)
                adapter._voice_receivers={1:receiver}
                with patch.object(Conversation,'start',new_callable=AsyncMock) as start, \
                     patch.object(Conversation,'receipt',lambda *a,**k:None):
                    await adapter._voice_listen_loop(1)
                    await asyncio.wait_for(left.wait(),1)
                    start.assert_not_awaited()
                self.assertEqual(adapter._sol_conversations,{})
                self.assertEqual(adapter._voice_clients,{})


if __name__ == '__main__': unittest.main()
