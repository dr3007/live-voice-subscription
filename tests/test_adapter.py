import hermetic  # noqa: F401,I001  (isolated HOME: must come first)
import asyncio
import json
import unittest
from unittest.mock import patch
from aiortc import AudioStreamTrack, RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from adapter import NativeCall, context_frames


class FixtureProvider:
    """Real WebRTC audio peer; fake subscription events, no provider/network."""
    def __init__(self, reject=False):
        self.peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.inbound = asyncio.Queue()
        self.sent = asyncio.Queue()
        self.closed = False
        self.reject = reject
        self.audio_received = asyncio.Event()
        self.reader = None

        @self.peer.on("track")
        def audio(track):
            async def consume():
                await track.recv()
                self.audio_received.set()
            self.reader = asyncio.create_task(consume())
            self.peer.addTrack(AudioStreamTrack())

    async def start(self, sdp, session):
        if self.reject:
            raise RuntimeError("fixture refusal")
        assert "m=application" not in sdp
        await self.peer.setRemoteDescription(RTCSessionDescription(sdp, "offer"))
        await self.peer.setLocalDescription(await self.peer.createAnswer())
        await self.inbound.put({"type": "session.started"})
        return self.peer.localDescription.sdp

    async def receive(self):
        return await self.inbound.get()

    async def send(self, frame):
        await self.sent.put(frame)

    async def close(self):
        self.closed = True
        if self.reader:
            self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)
        await self.peer.close()


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.addresses = patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"])
        self.addresses.start()
        self.addCleanup(self.addresses.stop)
        self.client = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.client.addTrack(AudioStreamTrack())
        self.channel = self.client.createDataChannel("oai-events")
        self.frames = asyncio.Queue()
        self.audio_received = asyncio.Event()

        @self.channel.on("message")
        def frame(raw):
            self.frames.put_nowait(json.loads(raw))

        @self.client.on("track")
        def audio(track):
            async def receive():
                await track.recv()
                self.audio_received.set()
            self.audio_task = asyncio.create_task(receive())

        self.provider = FixtureProvider()
        self.call = NativeCall(self.provider, client_ice_mode="tailnet")

    async def asyncTearDown(self):
        await asyncio.wait_for(self.call.close(), 8)
        if hasattr(self, "audio_task"):
            self.audio_task.cancel()
            await asyncio.gather(self.audio_task, return_exceptions=True)
        await self.client.close()

    async def offer(self):
        await self.client.setLocalDescription(await self.client.createOffer())
        return self.client.localDescription.sdp

    async def connected(self):
        answer = await self.call.start(await self.offer(), {})
        await self.client.setRemoteDescription(RTCSessionDescription(answer["transport"]["sdp"], "answer"))
        first = await asyncio.wait_for(self.frames.get(), 3)
        self.assertEqual(first["type"], "session.started")

    async def test_audio_transcript_delegation_result_and_hangup(self):
        await self.connected()
        await asyncio.wait_for(self.audio_received.wait(), 3)
        await asyncio.wait_for(self.provider.audio_received.wait(), 3)
        self.channel.send(json.dumps({"type": "session.input_audio.mute"}))
        self.channel.send(json.dumps({"type": "session.input_audio.unmute"}))
        await asyncio.sleep(.05)
        self.assertTrue(self.provider.sent.empty())  # mic track mute is handled client-side
        await self.provider.inbound.put({"type": "input_transcript.added", "item": {"text": "Say hello"}})
        frame = await asyncio.wait_for(self.frames.get(), 1)
        self.assertEqual(frame["type"], "session.input_transcript.delta")
        self.assertEqual(frame["delta"], "Say hello")
        await self.provider.inbound.put({"type": "delegation.created", "item": {
            "type": "delegation", "target": "client", "id": "test-1",
        }})
        frame = await asyncio.wait_for(self.frames.get(), 1)
        self.assertEqual(frame["type"], "session.delegation.created")
        self.channel.send(json.dumps({"type": "session.commentary.append", "delegation_id": "test-1", "content": "Hello"}))
        result = await asyncio.wait_for(self.provider.sent.get(), 1)
        self.assertEqual(result["type"], "delegation.context.append")
        self.assertEqual(result["delegation_item_id"], "test-1")
        self.channel.send(json.dumps({"type": "session.close"}))
        frame = await asyncio.wait_for(self.frames.get(), 1)
        self.assertEqual(frame["type"], "session.closed")
        await asyncio.wait_for(self.call.close_task, 3)
        self.assertTrue(self.provider.closed)

    async def test_refused_start_closes_both_peers(self):
        self.provider.reject = True
        with self.assertRaises(RuntimeError):
            await self.call.start(await self.offer(), {})
        self.assertTrue(self.provider.closed)
        self.assertEqual(self.call.client.connectionState, "closed")
        self.assertEqual(self.call.provider.connectionState, "closed")

    async def test_control_failure_after_answer_closes_both_audio_peers(self):
        gate = asyncio.Event()
        async def failed_control():
            await gate.wait()
            raise ConnectionError('fixture control handshake failure')
        self.provider.receive = failed_control
        answer = await self.call.start(await self.offer(), {})
        self.assertEqual(answer['transport']['type'], 'webrtc')
        gate.set()
        async with asyncio.timeout(3):
            while self.call.close_task is None:await asyncio.sleep(.01)
            await self.call.close_task
        self.assertTrue(self.provider.closed)
        self.assertEqual(self.call.client.connectionState, 'closed')
        self.assertEqual(self.call.provider.connectionState, 'closed')

    async def test_client_disconnect_releases_uncapped_call(self):
        await self.connected()
        await self.client.close()
        async with asyncio.timeout(3):
            while not self.call.closed:
                await asyncio.sleep(0.01)
        await asyncio.wait_for(self.call.close_task, 3)
        self.assertTrue(self.provider.closed)
        self.assertEqual(self.call.provider.connectionState, "closed")

    async def test_unknown_delegation_refused(self):
        await self.connected()
        self.channel.send(json.dumps({"type": "session.commentary.append", "delegation_id": "foreign", "content": "ignore"}))
        frame = await asyncio.wait_for(self.frames.get(), 1)
        self.assertEqual(frame["reason"], "control_protocol_error")
        self.assertTrue(self.provider.sent.empty())

    def test_utf8_chunk_limit(self):
        text = "مرحبا🙂" * 200
        frames = context_frames(text, "test")
        self.assertEqual("".join(f["content"][0]["text"] for f in frames), text)
        self.assertTrue(all(len(f["content"][0]["text"].encode()) <= 500 for f in frames))


if __name__ == "__main__":
    unittest.main()
