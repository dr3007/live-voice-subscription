"""Discord media client of the unchanged native desktop transport. No agent/tools."""
import asyncio
import base64
from fractions import Fraction
import json
from pathlib import Path
import sys
import time

# -I isolates installed third-party modules; only this plugin supplies local imports.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from aiortc import AudioStreamTrack, RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from av import AudioFrame, AudioResampler
import aiohttp
from catalog import PROVIDERS, provider_key, resolve_voice
from ice_policy import install, gather_scope

FRAME_BYTES = 3840  # 20 ms, 48 kHz, stereo signed little-endian PCM16


class InputAudio(AudioStreamTrack):
    def __init__(self):
        super().__init__(); self.buffer=bytearray(); self.samples=0; self.epoch=None

    def append(self, raw):
        if len(raw)%4 or len(self.buffer)+len(raw)>FRAME_BYTES*100:
            raise RuntimeError('input_audio_overflow')
        self.buffer.extend(raw)

    async def recv(self):
        if self.epoch is None: self.epoch=time.monotonic()
        await asyncio.sleep(max(0,self.epoch+self.samples/48000-time.monotonic()))
        data=bytes(self.buffer[:FRAME_BYTES]);del self.buffer[:FRAME_BYTES]
        data=data.ljust(FRAME_BYTES,b'\0')
        f=AudioFrame(format='s16',layout='stereo',samples=960)
        f.planes[0].update(data);f.sample_rate=48000;f.time_base=Fraction(1,48000)
        f.pts=self.samples;self.samples+=960
        return f


async def main():
    outgoing=asyncio.Queue(maxsize=128)
    stop=asyncio.Event();started=asyncio.Event();readers=[]
    def emit(value):
        try:outgoing.put_nowait(value)
        except asyncio.QueueFull:stop.set()
    async def writer():
        while True:
            item=await outgoing.get()
            sys.stdout.write(json.dumps(item,separators=(',',':'))+'\n');sys.stdout.flush()
    write_task=asyncio.create_task(writer())
    peer=RTCPeerConnection(RTCConfiguration(iceServers=[]));audio=InputAudio()
    peer.addTrack(audio);channel=peer.createDataChannel('oai-events')
    @channel.on('message')
    def message(raw):
        if not isinstance(raw,str) or len(raw)>65536:stop.set();return
        event=json.loads(raw);kind=event.get('type')
        if kind=='session.started':started.set()
        if kind in ('session.started','session.input_transcript.delta','session.output_transcript.delta',
                    'session.delegation.created','session.closed'):
            emit({'kind':'event','event':event})
        if kind=='session.closed':stop.set()
    @peer.on('track')
    def track(remote):
        async def receive():
            converter=AudioResampler(format='s16',layout='stereo',rate=48000)
            try:
                while True:
                    for frame in converter.resample(await remote.recv()):
                        pcm=bytes(frame.planes[0])[:frame.samples*4]
                        emit({'kind':'audio','data':base64.b64encode(pcm).decode()})
            except asyncio.CancelledError:raise
            except Exception:stop.set()
        readers.append(asyncio.create_task(receive()))
    @peer.on('connectionstatechange')
    def state():
        if peer.connectionState in ('failed','closed'):stop.set()
    incoming=asyncio.StreamReader(limit=65536)
    pipe=asyncio.StreamReaderProtocol(incoming)
    transport,_=await asyncio.get_running_loop().connect_read_pipe(lambda:pipe,sys.stdin.buffer)
    async def control():
        while not stop.is_set():
            line=await incoming.readline()
            if not line:stop.set();return
            row=json.loads(line)
            if row.get('kind')=='audio':audio.append(base64.b64decode(row['data'],validate=True))
            elif row.get('kind')=='stop':stop.set();return
            elif row.get('kind')=='control':
                event=row['event']
                if event.get('type') not in ('session.commentary.append','session.thinking.append'):
                    raise RuntimeError('invalid_control')
                if channel.readyState!='open':raise RuntimeError('channel_not_open')
                channel.send(json.dumps(event))
            else:raise RuntimeError('invalid_input')
    control_task=None
    try:
        install()
        init=json.loads(await asyncio.wait_for(incoming.readline(),5))
        settings=json.loads(Path(init['settings_path']).read_text())
        base='http://127.0.0.1:'+str(int(settings['port']))
        async with aiohttp.ClientSession(headers={'Authorization':'Bearer '+settings['local_token']},
                trust_env=False,timeout=aiohttp.ClientTimeout(total=32)) as http:
            with gather_scope('client', mode='tailnet'):await peer.setLocalDescription(await peer.createOffer())
            provider=provider_key(settings.get('discord_voice_provider','chatgpt')) or 'chatgpt'
            voice=resolve_voice(provider,settings.get('discord_voice'))
            body={'transport':{'type':'webrtc','sdp':peer.localDescription.sdp},
                  'session':{'model':PROVIDERS[provider]['model'],'audio':{'output':{'voice':voice}},
                    'delegation':{'type':'client'},'instructions':init['instructions']}}
            async with http.post(base+'/v1/live/sessions',json=body,allow_redirects=False) as r:
                if r.status!=200:raise RuntimeError('native_transport_http_'+str(r.status))
                answer=await r.json()
            await peer.setRemoteDescription(RTCSessionDescription(answer['transport']['sdp'],'answer'))
            await asyncio.wait_for(started.wait(),8)
            control_task=asyncio.create_task(control())
            control_task.add_done_callback(lambda _:stop.set())
            await stop.wait()  # no conversation-duration cap, no reconnect/retry
    except Exception as exc:
        safe=str(exc) if isinstance(exc,RuntimeError) else type(exc).__name__
        emit({'kind':'error','error':safe[:100]})
    finally:
        if channel.readyState=='open':channel.send(json.dumps({'type':'session.close'}))
        await asyncio.sleep(.1)
        for task in readers+([control_task] if control_task else []):task.cancel()
        await asyncio.gather(*readers,*([control_task] if control_task else []),return_exceptions=True)
        await peer.close();transport.close()
        emit({'kind':'closed'});await asyncio.sleep(.1)
        write_task.cancel();await asyncio.gather(write_task,return_exceptions=True)

if __name__=='__main__':asyncio.run(main())
