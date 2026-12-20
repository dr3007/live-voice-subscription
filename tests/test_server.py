import hermetic  # noqa: F401,I001  (isolated HOME: must come first)
import unittest
from aiohttp.test_utils import TestClient, TestServer
from server import application


class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def test_authentication_and_model_restriction(self):
        client = TestClient(TestServer(application({"local_token": "fixture-token", "port": 53107})))
        await client.start_server()
        try:
            response = await client.get("/status")
            self.assertEqual(response.status, 401)
            response = await client.get("/status", headers={"Authorization": "Bearer fixture-token"})
            self.assertEqual(response.status, 200)
            self.assertFalse((await response.json())["api_key_fallback"])
            response = await client.post("/v1/live/sessions", headers={"Authorization": "Bearer fixture-token"},
                                         json={"transport": {"type": "webrtc", "sdp": "fixture"},
                                               "session": {"model": "gpt-live-1"}})
            self.assertEqual(response.status, 400)
        finally:
            await client.close()

    async def test_close_is_idempotent_and_ends_only_matching_call(self):
        import server
        class FakeStdin:
            def __init__(self): self.data = b""
            def write(self, value): self.data += value
            async def drain(self): pass
        class FakeProc:
            def __init__(self):
                self.stdin = FakeStdin()
                self.returncode = None
            async def wait(self):
                self.returncode = 0
                return 0
        proc = FakeProc()
        server.call_ids["native_fixture"] = proc
        server.active.add(proc)
        client = TestClient(TestServer(application({"local_token": "fixture-token", "port": 53107})))
        await client.start_server()
        try:
            headers = {"Authorization": "Bearer fixture-token"}
            response = await client.post("/v1/live/sessions/native_fixture/close", headers=headers, json={})
            self.assertEqual(response.status, 200)
            self.assertEqual(await response.json(), {"closed": True})
            self.assertEqual(proc.stdin.data, b'{"kind":"close"}\n')
            self.assertEqual(proc.returncode, 0)
            response = await client.post("/v1/live/sessions/native_fixture/close", headers=headers, json={})
            self.assertEqual(response.status, 200)
            self.assertEqual(await response.json(), {"closed": True})
            self.assertNotIn(proc, server.active)
        finally:
            server.call_ids.pop("native_fixture", None)
            server.active.discard(proc)
            await client.close()
