import hermetic  # noqa: F401,I001  (isolated HOME: must come first)
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import server
import telemetry


async def dummy_worker():
    # Behaves like a spare: waits on stdin, exits when stdin closes.
    return await asyncio.create_subprocess_exec(
        sys.executable, "-c", "import sys; sys.stdin.readline()",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)


class SpareTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        server.spare.update(proc=None, born=0.0)
        self.patch = patch.object(server, "spawn_worker", side_effect=dummy_worker)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    async def asyncTearDown(self):
        proc, server.spare["proc"] = server.spare["proc"], None
        if proc is not None:
            await server.retire(proc)
        await asyncio.gather(*tuple(server.jobs), return_exceptions=True)

    async def test_spare_is_used_once_then_replaced(self):
        await server.refill()
        first = server.spare["proc"]
        proc, warm = await server.take_worker()
        self.assertIs(proc, first)
        self.assertTrue(warm)
        self.assertIsNone(server.spare["proc"])  # never handed out twice
        await server.retire(proc)
        await server.refill()
        self.assertIsNot(server.spare["proc"], first)

    async def test_old_spare_is_retired_not_used(self):
        await server.refill()
        old = server.spare["proc"]
        server.spare["born"] = time.monotonic() - server.SPARE_MAX_AGE - 1
        proc, warm = await server.take_worker()
        self.assertFalse(warm)
        self.assertIsNot(proc, old)
        await asyncio.gather(*tuple(server.jobs), return_exceptions=True)
        self.assertIsNotNone(old.returncode)  # retired cleanly
        await server.retire(proc)

    async def test_dead_spare_falls_back_to_fresh_worker(self):
        await server.refill()
        dead = server.spare["proc"]
        dead.kill()
        await dead.wait()
        proc, warm = await server.take_worker()
        self.assertFalse(warm)
        self.assertIsNone(proc.returncode)
        await server.retire(proc)


class TimelineTests(unittest.TestCase):
    def test_receipt_has_timings_only_and_is_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = telemetry.Timeline()
            t.provider = "grok"
            t.mark("credential_ready")
            t.mark("answer_ready")
            t.event("delegation_created")
            t.event("result_from_hermes")
            t.note("close_reason", "close_requested")
            t.note("ignored", "x" * 200)
            t.save(tmp)
            files = list(Path(tmp).glob("*.json"))
            self.assertEqual(len(files), 1)
            self.assertEqual(oct(files[0].stat().st_mode & 0o777), "0o600")
            data = json.loads(files[0].read_text())
            self.assertEqual(set(data), {"started_at", "provider", "duration", "marks", "events", "notes"})
            self.assertNotIn("ignored", data["notes"])
            self.assertIn("task: Hermes answered in", telemetry.summarize(data))
            self.assertEqual(len(telemetry.recent(5, tmp)), 1)

    def test_keeps_only_recent_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(telemetry.KEEP + 5):
                Path(tmp, f"2026{i:04d}.json").write_text("{}")
            telemetry.Timeline().save(tmp)
            self.assertEqual(len(list(Path(tmp).glob("*.json"))), telemetry.KEEP)


if __name__ == "__main__":
    unittest.main()


class NativeAudioUpstream:
    """Grok-shaped upstream (native_audio): output track exists before start()."""
    native_audio = True

    def __init__(self, delay=0.6, fail=None):
        from aiortc import AudioStreamTrack
        self.output = AudioStreamTrack()
        self.delay, self.fail = delay, fail
        self.events = asyncio.Queue()
        self.started = False

    def validate(self, session):
        if session.get("bad"):
            from adapter import AdapterError
            raise AdapterError("unsupported_grok_voice")

    async def start(self, session):
        await asyncio.sleep(self.delay)
        if self.fail:
            from adapter import AdapterError
            raise AdapterError(self.fail)
        self.started = True
        await self.events.put({"type": "session.started"})

    async def send_audio(self, track):
        pass

    async def receive(self):
        return await self.events.get()

    async def send(self, frame):
        pass

    async def close(self):
        await self.events.put(None)


class ParallelStartTests(unittest.IsolatedAsyncioTestCase):
    async def offer(self):
        from aiortc import AudioStreamTrack, RTCConfiguration, RTCPeerConnection
        from ice_policy import gather_scope
        client = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        client.addTrack(AudioStreamTrack())
        channel = client.createDataChannel("oai-events")
        with patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"]), gather_scope("client"):
            await client.setLocalDescription(await client.createOffer())
        return client, channel

    async def test_answer_returns_before_provider_is_ready_and_started_follows(self):
        from adapter import NativeCall
        from aiortc import RTCSessionDescription
        upstream = NativeAudioUpstream(delay=0.6)
        client, channel = await self.offer()
        seen = []
        channel.on("message", lambda raw: seen.append(json.loads(raw)["type"]))
        call = NativeCall(upstream, client_ice_mode="tailnet")
        t0 = time.monotonic()
        with patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"]):
            answer = await call.start(client.localDescription.sdp, {})
        self.assertLess(time.monotonic() - t0, 0.5)  # did not wait for the provider
        self.assertFalse(upstream.started)
        await client.setRemoteDescription(RTCSessionDescription(answer["transport"]["sdp"], "answer"))
        for _ in range(50):
            if "session.started" in seen:
                break
            await asyncio.sleep(.05)
        self.assertIn("session.started", seen)
        self.assertTrue(upstream.started)
        await call.close()
        await client.close()

    async def test_provider_start_failure_closes_with_safe_reason(self):
        from adapter import NativeCall
        upstream = NativeAudioUpstream(delay=0.1, fail="grok_subscription_credential_required")
        client, _ = await self.offer()
        call = NativeCall(upstream, client_ice_mode="tailnet")
        reasons = []
        original = call.close
        async def close(reason="close_requested"):
            reasons.append(reason)
            await original(reason)
        call.close = close
        with patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"]):
            await call.start(client.localDescription.sdp, {})
        for _ in range(40):
            if call.closed:
                break
            await asyncio.sleep(.05)
        self.assertTrue(call.closed)
        self.assertEqual(reasons[0], "grok_subscription_credential_required")
        await client.close()

    async def test_invalid_request_still_refused_before_answer(self):
        from adapter import AdapterError, NativeCall
        client, _ = await self.offer()
        call = NativeCall(NativeAudioUpstream(), client_ice_mode="tailnet")
        with self.assertRaises(AdapterError), patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"]):
            await call.start(client.localDescription.sdp, {"bad": True})
        await client.close()
