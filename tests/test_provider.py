import hermetic  # noqa: F401,I001  (isolated HOME: must come first)
import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import aiohttp
from adapter import AdapterError
from provider import SubscriptionProvider


class Content:
    async def iter_chunked(self, size):
        yield b'v=0\r\nfixture-only'


class Response:
    status=201
    headers={'location':'https://api.openai.com/v1/live/rtc_fixture'}
    content=Content()
    async def __aenter__(self): return self
    async def __aexit__(self,*args): pass


class Socket:
    closed=False
    def __init__(self):self.sent=[]
    async def receive(self):
        return SimpleNamespace(type=aiohttp.WSMsgType.TEXT,data=json.dumps({'type':'session.started'}))
    async def send_json(self,frame):self.sent.append(frame)
    async def close(self):self.closed=True


class HTTP:
    def __init__(self):
        self.gate=asyncio.Event();self.connecting=asyncio.Event();self.socket=Socket()
        self.allocations=0;self.connections=0;self.closed=False;self.fail=False
    def post(self,url,**kwargs):
        self.allocations+=1;self.request=kwargs;return Response()
    async def ws_connect(self,*args,**kwargs):
        self.connections+=1;self.connecting.set();await self.gate.wait()
        if self.fail:raise aiohttp.ClientConnectionError('fixture failure')
        return self.socket
    async def close(self):self.closed=True


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.http=HTTP()
        self.factory=patch('provider.aiohttp.ClientSession',return_value=self.http)
        self.factory.start();self.addCleanup(self.factory.stop)
        async def credentials():return {'token':'fixture.token.signature','account_id':'fixture-account'}
        self.provider=SubscriptionProvider(credentials)
    async def asyncTearDown(self):await self.provider.close()
    async def start(self):
        return await asyncio.wait_for(self.provider.start('fixture-offer',{
            'instructions':'Native task ownership and interruption remain unchanged',
            'audio':{'output':{'voice':'sol'}},'input':[{'type':'message','role':'user','content':[]}]}),.5)

    async def test_answer_returns_while_control_handshake_is_blocked(self):
        answer=await self.start()
        await self.http.connecting.wait()
        self.assertTrue(answer.startswith('v=0'))
        self.assertFalse(self.provider.control_task.done())
        self.assertEqual(self.http.allocations,1)
        body=self.http.request['json']['session']
        self.assertEqual(body['audio']['output']['voice'],'sol')
        self.assertEqual(body['delegation'],{'type':'client'})
        self.assertIn('interruption',body['instructions'])
        self.assertEqual(body['initial_items'][0]['role'],'user')

    async def test_events_and_task_results_wait_for_real_control_connection(self):
        await self.start()
        received=asyncio.create_task(self.provider.receive())
        result={'type':'delegation.context.append','delegation_item_id':'fixture-task'}
        sent=asyncio.create_task(self.provider.send(result))
        try:
            await asyncio.sleep(0)
            self.assertFalse(received.done());self.assertFalse(sent.done())
            self.assertEqual(self.http.socket.sent,[])
            self.http.gate.set()
            self.assertEqual(await received,{'type':'session.started'})
            await sent
            self.assertEqual(self.http.socket.sent,[result])
        finally:
            received.cancel();sent.cancel();await asyncio.gather(received,sent,return_exceptions=True)

    async def test_hangup_cancels_pending_handshake_without_retry(self):
        await self.start();await self.http.connecting.wait()
        await self.provider.close()
        self.assertTrue(self.provider.control_task.cancelled())
        self.assertTrue(self.http.closed)
        self.assertEqual((self.http.allocations,self.http.connections),(1,1))

    async def test_control_failure_propagates_and_releases_resources(self):
        await self.start();self.http.fail=True;self.http.gate.set()
        with self.assertRaises(aiohttp.ClientConnectionError):await self.provider.receive()
        await self.provider.close()
        self.assertTrue(self.http.closed)
        self.assertEqual((self.http.allocations,self.http.connections),(1,1))

    async def test_ready_hangup_closes_socket_and_http(self):
        await self.start();self.http.gate.set();await self.provider.receive()
        await self.provider.close()
        self.assertTrue(self.http.socket.closed);self.assertTrue(self.http.closed)
        self.assertEqual(self.http.socket.sent,[{'type':'session.close'}])

    async def test_control_handshake_has_a_deadline(self):
        timeout=asyncio.timeout
        with patch('provider.asyncio.timeout',side_effect=lambda seconds:timeout(.01)) as deadline:
            await self.start()
            with self.assertRaises(TimeoutError):await self.provider.receive()
        deadline.assert_called_once_with(15)
        await self.provider.close()
        self.assertTrue(self.http.closed)
        self.assertEqual(self.http.connections,1)

    async def test_second_allocation_refused(self):
        await self.start()
        with self.assertRaises(AdapterError):await self.start()
        self.assertEqual(self.http.allocations,1)


if __name__=='__main__':unittest.main()
