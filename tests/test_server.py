import unittest
from aiohttp.test_utils import TestClient, TestServer
from server import application


class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def test_authentication_and_model_restriction(self):
        client = TestClient(TestServer(application({"local_token": "fixture-token"})))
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
