"""R546 mechanism probes: socketpair, installed ASGI libraries, copied pure broker.
No listening ports, no gateway import and no connection to a camera or LinuxCNC.
These are counterexamples to plan assumptions, not tests of unbuilt CAM code.
"""
import asyncio
import hashlib
import http.client
import importlib.metadata
import json
from pathlib import Path
import socket
import sys
import threading
import time

ROOT = Path('/tmp/codex-r546-review')
sys.path.insert(0, str(ROOT / 'base/lcnc-gateway'))
from camera_broker import CameraBroker
from starlette.responses import StreamingResponse


def response_pair(timeout=1):
    client, peer = socket.socketpair()
    client.settimeout(timeout)
    peer.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: multipart/x-mixed-replace; boundary=frame\r\n\r\n')
    response = http.client.HTTPResponse(client)
    response.begin()
    return client, peer, response


def close_probe():
    client, peer, response = response_pair()
    entered, ended, close_ended = threading.Event(), threading.Event(), threading.Event()
    out = {}
    def read():
        entered.set()
        try:
            out['data'] = response.read(10).hex()
        except Exception as exc:
            out['read_exception'] = type(exc).__name__
        finally:
            ended.set()
    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    assert entered.wait(1)
    assert not ended.wait(.03)
    client.close()
    out['socket_close_ended_reader'] = ended.wait(.05)
    def close_response():
        response.close()
        close_ended.set()
    closer = threading.Thread(target=close_response, daemon=True)
    closer.start()
    out['response_close_returned_within_50ms'] = close_ended.wait(.05)
    peer.shutdown(socket.SHUT_RDWR)
    peer.close()
    thread.join(2)
    closer.join(2)
    assert ended.is_set() and close_ended.is_set()
    assert not out['socket_close_ended_reader']
    assert not out['response_close_returned_within_50ms']
    out['both_finished_after_peer_shutdown'] = True
    return out


def drip_probe():
    timeout = .15
    client, peer, response = response_pair(timeout)
    def feed():
        for _ in range(8):
            threading.Event().wait(.04)
            peer.sendall(b'x')
    feeder = threading.Thread(target=feed, daemon=True)
    feeder.start()
    t = time.monotonic()
    data = response.read(8)
    elapsed = time.monotonic() - t
    feeder.join(2)
    response.close(); client.close(); peer.close()
    assert len(data) == 8 and elapsed > 2 * timeout
    return {'socket_timeout_s': timeout, 'whole_read_s': elapsed,
            'bytes': len(data), 'socket_timeout_raised': False}


def shutdown_control():
    client, peer, response = response_pair()
    entered, ended = threading.Event(), threading.Event()
    out = {}
    def read():
        entered.set()
        try:
            out['data'] = response.read(10).hex()
        finally:
            ended.set()
    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    assert entered.wait(1)
    assert not ended.wait(.02)
    client.shutdown(socket.SHUT_RDWR)
    assert ended.wait(1)
    thread.join(1)
    response.close(); client.close(); peer.close()
    out['shutdown_before_close_ended_reader'] = True
    return out


async def asgi_probe():
    book = {'released': False, 'chunks': 0}
    async def body():
        try:
            book['chunks'] += 1
            yield b'jpeg'
        finally:
            book['released'] = True
    async def send(message):
        if message['type'] == 'http.response.body':
            await asyncio.wait_for(asyncio.Event().wait(), timeout=.02)
    async def receive():
        await asyncio.Event().wait()
    response = StreamingResponse(body())
    try:
        await response({'type':'http', 'asgi':{'version':'3.0', 'spec_version':'2.3'}}, receive, send)
    except TimeoutError:
        pass
    before = dict(book)
    assert before == {'released': False, 'chunks': 1}
    await response.body_iterator.aclose()
    assert book['released']
    return {'after_timed_out_send': before, 'after_explicit_aclose': dict(book)}


async def cache_probe():
    broker = CameraBroker(lambda: None, lambda: True, lambda: None, lambda t:t)
    broker._latest, broker._seq = b'old_epoch_jpeg', 1
    await broker.end_epoch()
    stream = broker.frames(broker.epoch)
    frame = await asyncio.wait_for(anext(stream), .05)
    await stream.aclose()
    assert frame == b'old_epoch_jpeg'
    return {'new_epoch':broker.epoch, 'first_frame':frame.decode(), 'new_source_frames':0}


async def async_probes():
    return {'send_timeout_generator': await asgi_probe(), 'old_cached_frame': await cache_probe()}


def freshness_model():
    # The proposed scalar fields cannot distinguish these two clients.
    status = {'state':'streaming', 'frame_age_s':.1}
    predicate = status['state'] != 'streaming' or status['frame_age_s'] > 3
    cases = [{'client_frame_age_s':.1, 'source_status':status, 'placeholder':predicate},
             {'client_frame_age_s':30, 'source_status':status, 'placeholder':predicate}]
    assert not cases[1]['placeholder']
    return cases


def main():
    out = {'versions':{k:importlib.metadata.version(k) for k in ('starlette','uvicorn')},
           'close':close_probe(), 'shutdown_control':shutdown_control(), 'trickle_read':drip_probe(),
           **asyncio.run(async_probes()), 'source_vs_client_model':freshness_model()}
    paths = [Path(http.client.__file__), Path(socket.__file__),
             Path(sys.modules['starlette.responses'].__file__),
             ROOT/'base/lcnc-gateway/camera_broker.py']
    out['source_sha256'] = {str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    print(json.dumps(out,indent=2))


if __name__ == '__main__':
    main()
