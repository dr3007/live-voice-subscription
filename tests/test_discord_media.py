import hermetic  # noqa: F401,I001  (isolated HOME: must come first)
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from aiohttp import web
from adapter import NativeCall
from test_adapter import FixtureProvider
from discord_live_worker import InputAudio, FRAME_BYTES

class MediaTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.settings=Path(self.tmp.name)/'settings.json'
        self.calls=[];self.busy=False
        self.addresses=patch('aioice.ice.get_host_addresses',return_value=['127.0.0.1'])
        self.addresses.start();self.addCleanup(self.addresses.stop)
        app=web.Application()
        async def start(request):
            if request.headers.get('Authorization')!='Bearer fixture':return web.json_response({},status=401)
            if self.busy:return web.json_response({'error':'voice_call_already_active'},status=409)
            body=await request.json();self.assertEqual(body['session']['audio']['output']['voice'],'sol')
            self.provider=FixtureProvider();call=NativeCall(self.provider,client_ice_mode='tailnet');self.calls.append(call)
            return web.json_response(await call.start(body['transport']['sdp'],body['session']))
        app.router.add_post('/v1/live/sessions',start)
        self.runner=web.AppRunner(app);await self.runner.setup()
        site=web.TCPSite(self.runner,'127.0.0.1',0);await site.start()
        port=site._server.sockets[0].getsockname()[1]
        self.settings.write_text(json.dumps({'port':port,'local_token':'fixture'}))
        self.process=None
    async def asyncTearDown(self):
        if self.process and self.process.returncode is None:
            self.process.kill();await self.process.wait()
        for call in self.calls:await call.close()
        await self.runner.cleanup()
    async def launch(self):
        self.process=await asyncio.create_subprocess_exec(sys.executable,'-I','-B',
            str(Path(__file__).resolve().parents[1] / 'discord_live_worker.py'),
            stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
        await self.send({'settings_path':str(self.settings),'instructions':'Fixture only'})
    async def send(self,value):
        self.process.stdin.write((json.dumps(value)+'\n').encode());await self.process.stdin.drain()
    async def until(self,predicate):
        seen=[]
        async with asyncio.timeout(12):
            while True:
                line=await self.process.stdout.readline()
                if not line:
                    self.fail('worker exited: '+repr(seen)+' '+(await self.process.stderr.read()).decode()[:600])
                value=json.loads(line);seen.append(value)
                if predicate(value):return value
    async def test_real_media_delegation_result_and_cleanup(self):
        await self.launch()
        await self.until(lambda r:r.get('event',{}).get('type')=='session.started')
        await self.send({'kind':'audio','data':'AAAA'*1280})
        await self.until(lambda r:r.get('kind')=='audio')
        await asyncio.wait_for(self.provider.audio_received.wait(),5)
        await self.provider.inbound.put({'type':'input_transcript.added','item':{'text':'Native task fixture'}})
        await self.provider.inbound.put({'type':'delegation.created','item':{'id':'fixture_d','target':'client','type':'delegation'}})
        event=await self.until(lambda r:r.get('event',{}).get('type')=='session.delegation.created')
        self.assertEqual(event['event']['delegation']['id'],'fixture_d')
        await self.send({'kind':'control','event':{'type':'session.commentary.append','delegation_id':'fixture_d','content':'Native result fixture'}})
        result=await asyncio.wait_for(self.provider.sent.get(),5)
        self.assertEqual(result['delegation_item_id'],'fixture_d')
        self.assertEqual(result['content'][0]['text'],'Native result fixture')
        await self.send({'kind':'stop'})
        await asyncio.wait_for(self.process.wait(),8)
        self.assertEqual(self.process.returncode,0)
        self.assertTrue(self.calls[0].closed)
        self.assertTrue(self.provider.closed)
    async def test_busy_desktop_not_interrupted_and_no_retry(self):
        self.busy=True;await self.launch()
        event=await self.until(lambda r:r.get('kind')=='error')
        self.assertEqual(event['error'],'native_transport_http_409')
        await asyncio.wait_for(self.process.wait(),5)
        self.assertEqual(self.calls,[])
    async def test_input_audio_bounded(self):
        track=InputAudio()
        with self.assertRaises(RuntimeError):track.append(bytes(FRAME_BYTES*101))
        with self.assertRaises(RuntimeError):track.append(b'x')
        track.stop()

if __name__=='__main__':unittest.main()
