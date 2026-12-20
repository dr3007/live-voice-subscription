import hermetic  # noqa: F401,I001  (isolated HOME: must come first)
import asyncio
import base64
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import aiohttp
from aiortc import AudioStreamTrack, RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from adapter import AdapterError, NativeCall
from grok_provider import GrokProvider, Playback


class Socket:
    def __init__(self):
        self.incoming = asyncio.Queue()
        self.sent = []
        self.closed = False
        self.audio = asyncio.Event()
        self.feed({"type": "session.updated"})

    def feed(self, event):
        self.incoming.put_nowait(SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=json.dumps(event)))

    async def send_json(self, event):
        self.sent.append(event)
        if event["type"] == "input_audio_buffer.append":
            self.audio.set()

    async def receive(self):
        return await self.incoming.get()

    async def close(self):
        self.closed = True
        self.incoming.put_nowait(SimpleNamespace(type=aiohttp.WSMsgType.CLOSED))


class HTTP:
    def __init__(self):
        self.socket = Socket()
        self.closed = False
        self.connections = 0

    async def ws_connect(self, url, **kwargs):
        self.connections += 1
        self.url = url
        return self.socket

    async def close(self):
        self.closed = True


class GrokTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.http = HTTP()
        self.mock = patch('grok_provider.aiohttp.ClientSession', return_value=self.http)
        self.mock.start()
        self.addCleanup(self.mock.stop)
        async def credential(): return {"provider": "xai-oauth", "token": "synthetic.oauth.token"}
        self.provider = GrokProvider(credential)

    async def asyncTearDown(self):
        await self.provider.close()

    async def start(self):
        await self.provider.start({"audio": {"output": {"voice": "eve"}}})
        self.assertEqual((await self.provider.receive())["type"], "session.started")

    async def test_subscription_route_and_no_builtin_tools(self):
        await self.start()
        self.assertEqual(self.http.url, 'wss://api.x.ai/v1/realtime?model=grok-voice-latest')
        config = self.http.socket.sent[0]['session']
        self.assertEqual([t['name'] for t in config['tools']], ['hermes_request'])
        self.assertFalse(config['resumption']['enabled'])
        with self.assertRaises(AdapterError): await self.start()
        self.assertEqual(self.http.connections, 1)

    async def test_key_fallback_rejected_before_connection(self):
        async def key(): return {'provider': 'xai', 'token': 'xai-fixture'}
        self.provider.credential_reader = key
        with self.assertRaises(AdapterError): await self.start()
        self.assertEqual(self.http.connections, 0)

    async def test_startup_cancel_closes_transport(self):
        self.http.socket.incoming.get_nowait()
        task = asyncio.create_task(self.provider.start({}))
        await asyncio.sleep(.01)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError): await task
        self.assertTrue(self.http.socket.closed)
        self.assertTrue(self.http.closed)

    async def test_completed_task_once_and_correlated_output(self):
        await self.start()
        item = {'type': 'function_call', 'name': 'hermes_request', 'call_id': 'fixture-call'}
        for kind in ('response.function_call_arguments.done', 'response.output_item.done'):
            self.http.socket.feed({'type': kind, 'item': item})
        self.http.socket.feed({'type': 'response.done', 'response': {'status': 'completed', 'output': [item]}})
        event = await self.provider.receive()
        self.assertEqual(event['item']['id'], 'fixture-call')
        await self.provider.send({'channel': 'speakable', 'delegation_item_id': 'fixture-call', 'content': [{'text': 'Synthetic result'}]})
        result = self.http.socket.sent[-2]['item']
        self.assertEqual(result['call_id'], 'fixture-call')
        self.assertEqual(result['type'], 'function_call_output')
        self.http.socket.feed({'type': 'response.done', 'response': {'status': 'completed', 'output': [item]}})
        self.http.socket.feed({'type': 'conversation.item.input_audio_transcription.completed', 'transcript': 'fixture'})
        self.assertEqual((await self.provider.receive())['type'], 'turn.done')

    async def test_unknown_result_and_failed_response_refused(self):
        await self.start()
        with self.assertRaises(AdapterError):
            await self.provider.send({'delegation_item_id': 'unknown', 'channel': 'speakable'})
        self.http.socket.feed({'type': 'response.done', 'response': {'status': 'failed'}})
        with self.assertRaises(AdapterError): await self.provider.receive()

    async def test_delayed_transcript_precedes_task_admission(self):
        await self.start()
        self.http.socket.feed({'type': 'input_audio_buffer.speech_started'})
        self.http.socket.feed({'type': 'response.done', 'response': {'status': 'completed', 'output': [
            {'type': 'function_call', 'name': 'hermes_request', 'call_id': 'late-transcript'}]}})
        self.http.socket.feed({'type': 'conversation.item.input_audio_transcription.completed', 'transcript': 'Synthetic request'})
        self.assertEqual((await self.provider.receive())['type'], 'turn.done')
        self.assertEqual((await self.provider.receive())['type'], 'delegation.created')

    async def test_barge_in_clears_audio_and_truncates_played_history(self):
        await self.start()
        self.provider.output.append(base64.b64encode(bytes(1920)).decode(), 'fixture-item')
        self.provider.audio_item = 'fixture-item'
        await self.provider.output.recv()
        self.http.socket.feed({'type': 'input_audio_buffer.speech_started'})
        self.http.socket.feed({'type': 'conversation.item.input_audio_transcription.completed', 'transcript': 'stop'})
        # The transcript is held until the response boundary, so receive() keeps waiting.
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(self.provider.receive(), .3)
        self.assertEqual(self.provider.output.buffer, b'')
        self.assertEqual(self.http.socket.sent[-1]['audio_end_ms'], 20)

    async def test_mute_unmute_and_delegation_translation_through_grok_adapter(self):
        client = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        client.addTrack(AudioStreamTrack())
        channel = client.createDataChannel("oai-events")
        frames = asyncio.Queue()
        channel.on("message", lambda raw: frames.put_nowait(json.loads(raw)))
        call = NativeCall(self.provider, client_ice_mode="tailnet")
        try:
            with patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"]):
                await client.setLocalDescription(await client.createOffer())
                answer = await call.start(client.localDescription.sdp, {"audio": {"output": {"voice": "eve"}}})
            await client.setRemoteDescription(RTCSessionDescription(answer["transport"]["sdp"], "answer"))
            self.assertEqual((await asyncio.wait_for(frames.get(), 2))["type"], "session.started")
            channel.send(json.dumps({"type": "session.input_audio.mute"}))
            channel.send(json.dumps({"type": "session.input_audio.unmute"}))
            ident = "grok-delegation-fixture"
            item = {"type": "function_call", "name": "hermes_request", "call_id": ident}
            self.http.socket.feed({"type": "response.done", "response": {"status": "completed", "output": [item]}})
            event = await asyncio.wait_for(frames.get(), 2)
            self.assertEqual(event["type"], "session.delegation.created")
            self.assertEqual(event["delegation"]["id"], ident)
            channel.send(json.dumps({"type": "session.commentary.append", "delegation_id": ident,
                                     "content": "Grok fixture result"}))
            async with asyncio.timeout(2):
                while not any(frame.get("type") == "conversation.item.create" for frame in self.http.socket.sent):
                    await asyncio.sleep(.01)
            result = next(frame["item"] for frame in reversed(self.http.socket.sent)
                          if frame.get("type") == "conversation.item.create")
            self.assertEqual(result["type"], "function_call_output")
            self.assertEqual(result["call_id"], ident)
            self.assertEqual(result["output"], "Grok fixture result")
        finally:
            await call.close()
            await client.close()

    async def test_audio_bounds_and_clock(self):
        playback = Playback()
        with self.assertRaises(Exception): playback.append('!invalid!')
        with self.assertRaises(AdapterError): playback.append(base64.b64encode(b'x').decode())
        a, b = await playback.recv(), await playback.recv()
        self.assertEqual((a.pts, b.pts, b.sample_rate), (0, 480, 24000))
        playback.stop()

    async def test_native_webrtc_roundtrip_and_hangup(self):
        with patch('aioice.ice.get_host_addresses', return_value=['127.0.0.1']):
            client = RTCPeerConnection(RTCConfiguration(iceServers=[]))
            client.addTrack(AudioStreamTrack())
            channel = client.createDataChannel('oai-events')
            frames = asyncio.Queue()
            channel.on('message', lambda raw: frames.put_nowait(json.loads(raw)))
            heard = asyncio.Event()
            readers = []
            @client.on('track')
            def speaker(track):
                async def listen():
                    while True:
                        frame = await track.recv()
                        if any(bytes(frame.planes[0])):
                            heard.set()
                readers.append(asyncio.create_task(listen()))
            call = NativeCall(self.provider, client_ice_mode="tailnet")
            try:
                await client.setLocalDescription(await client.createOffer())
                answer = await call.start(client.localDescription.sdp, {})
                await client.setRemoteDescription(RTCSessionDescription(answer['transport']['sdp'], 'answer'))
                self.assertEqual((await asyncio.wait_for(frames.get(), 3))['type'], 'session.started')
                await asyncio.wait_for(self.http.socket.audio.wait(), 3)
                self.http.socket.feed({'type': 'response.output_audio.delta', 'item_id': 'audio-fixture',
                    'delta': base64.b64encode(b'\xe8\x03' * 4800).decode()})
                await asyncio.wait_for(heard.wait(), 3)
            finally:
                await call.close()
                await client.close()
                for task in readers: task.cancel()
                await asyncio.gather(*readers, return_exceptions=True)
            self.assertTrue(self.http.closed)
            self.assertTrue(all(t.done() for t in call.tasks))
