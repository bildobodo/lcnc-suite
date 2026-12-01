"""Independent R553 probes. Fake LinuxCNC via pytest -p conftest; loopback only."""
import asyncio
import json
import socket
from pathlib import Path

import pytest

import camera_broker as cb
from camera_fixture import AsgiCall, ReaderFactory, config, jpeg
import camera_source as cs
from camera_fixture import head, part

OUT = Path('/tmp/codex-r553-review')


@pytest.mark.parametrize('where', ['head', 'frame'])
@pytest.mark.parametrize('late', [False, True])
def test_complete_data_after_the_deadline_is_not_accepted(monkeypatch, where, late):
    # A readable socket on resumption after the select deadline: deterministic
    # analogue of a descheduled reader. Only clock/select/socket are replaced.
    now = [0.0]
    deadline = 2.0
    received = []

    class Socket:
        def recv(self, _n):
            if received:
                return b''
            received.append(now[0])
            return head() if where == 'head' else part(jpeg(1))

    sock = Socket()

    def readable(r, w, x, timeout):
        now[0] = deadline + (0.01 if late else -0.01)
        return r, w, []

    reader = cs.Reader(1, cs.SourceConfig('http://127.0.0.1:9', 10))
    monkeypatch.setattr(cs.time, 'monotonic', lambda: now[0])
    monkeypatch.setattr(cs.select, 'select', readable)
    if where == 'head':
        try:
            reader._read_head(sock, deadline)
            outcome = 'accepted'
        except cs._Deadline:
            outcome = 'deadline'
        accepted = outcome == 'accepted'
    else:
        outcome, _ = reader._stream(sock, cs.MultipartParser('frame'), b'')
        accepted = reader.snap.seq > 0
    record = dict(where=where, late=late, received_at=received, deadline=deadline,
                  accepted=accepted, outcome=outcome, published=reader.snap.seq)
    (OUT / f'deadline-{where}-{late}.json').write_text(json.dumps(record, indent=2))
    assert accepted == (not late), record


@pytest.mark.parametrize('stop_during_retrieve', [False, True])
def test_cv2_does_not_start_encode_after_stop(stop_during_retrieve):
    reader = cs.Reader(1, cs.SourceConfig('0', 10))
    calls = []

    class Capture:
        def grab(self):
            if calls:
                reader.stop()
            return True

        def retrieve(self):
            calls.append('retrieve')
            if stop_during_retrieve:
                reader.stop()
            return True, object()

    class Buffer:
        def tobytes(self):
            return jpeg(1)

    class Cv2:
        IMWRITE_JPEG_QUALITY = 1

        def imencode(self, *args):
            calls.append('encode')
            return True, Buffer()

    with pytest.raises(cs._Stopped):
        reader._cv2_read(Cv2(), Capture(), 0.1)
    record = dict(stop_during_retrieve=stop_during_retrieve, calls=calls, published=reader.snap.seq)
    (OUT / f'cv2-stop-{stop_during_retrieve}.json').write_text(json.dumps(record, indent=2))
    assert ('encode' in calls) == (not stop_during_retrieve), record


async def until(predicate, seconds=3):
    async with asyncio.timeout(seconds):
        while not predicate():
            await asyncio.sleep(0.01)


@pytest.mark.parametrize('where', ['header', 'body'])
@pytest.mark.parametrize('end', ['cancel', 'disconnect'])
def test_response_owns_its_sender(where, end):
    async def run():
        factory = ReaderFactory()
        broker = cb.CameraBroker(config(), lambda t: t, start_reader=factory)
        call = AsgiCall()
        call.gate.clear()
        call.hold_start = where == 'header'
        task = call.start(cb.CameraStream(broker, broker.epoch, 'own.1'))
        try:
            await until(lambda: broker._subscribers == 1)
            factory.last.publish(jpeg(1))
            await asyncio.wait_for(call.in_send.wait(), 2)
            # Count the actual send coroutine, NOT only coroutines named CameraStream.
            senders = [t for t in asyncio.all_tasks()
                       if getattr(t.get_coro(), '__qualname__', '') == 'AsgiCall.send']
            assert len(senders) == 1
            if end == 'cancel':
                task.cancel()
            else:
                call.disc.set()
            await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 2)
            before = len(call.sent)
            record = dict(where=where, end=end, bookings=broker._subscribers,
                          response_done=task.done(), senders_left=sum(not t.done() for t in senders))
            call.gate.set()
            await asyncio.wait_for(asyncio.gather(*senders, return_exceptions=True), 2)
            record['messages_written_after_response_end'] = len(call.sent) - before
            (OUT / f'sender-{where}-{end}.json').write_text(json.dumps(record, indent=2))
            assert record['bookings'] == 0
            assert record['senders_left'] == 0, record
            assert record['messages_written_after_response_end'] == 0, record
        finally:
            call.gate.set()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await broker.aclose()
    asyncio.run(run())


@pytest.mark.parametrize('middleware', [True, False])
def test_real_transport_is_gone_without_reading_again(monkeypatch, middleware):
    import gateway
    import uvicorn
    from starlette.applications import Starlette
    from starlette.routing import Route

    async def run():
        factory = ReaderFactory()
        broker = cb.CameraBroker(config(fps=50), lambda t: t, start_reader=factory)
        monkeypatch.setattr(gateway, '_camera_broker', broker)
        monkeypatch.setattr(gateway, '_feature_refusal', lambda feature: None)
        monkeypatch.setattr(gateway._trace, 'emit', lambda *a, **k: None)

        async def endpoint(request):
            return cb.CameraStream(broker, broker.epoch, request.query_params['viewer'])

        app = gateway.app if middleware else Starlette(routes=[Route('/camera/stream', endpoint)])
        server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=0, lifespan='off',
                                             ws='none', log_level='critical', loop='asyncio'))
        serving = asyncio.create_task(server.serve())
        clients = []

        async def feed():
            payload = jpeg(1, b'x' * 200_000)
            while True:
                if factory.readers:
                    factory.last.publish(payload)
                await asyncio.sleep(0.01)

        feeding = asyncio.create_task(feed())
        records = []
        try:
            await until(lambda: server.started)
            port = server.servers[0].sockets[0].getsockname()[1]
            loop = asyncio.get_running_loop()
            for n in range(2):
                client = socket.socket()
                client.setblocking(False)
                client.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
                clients.append(client)
                await loop.sock_connect(client, ('127.0.0.1', port))
                await loop.sock_sendall(client, f'GET /camera/stream?viewer=stalled.{n} HTTP/1.1\r\nHost: x\r\n\r\n'.encode())
                head = await asyncio.wait_for(loop.sock_recv(client, 256), 2)
                assert head.startswith(b'HTTP/1.1 200')
                # Never read again until after every observation and cleanup.
                await until(lambda: broker._subscribers == 1)
                await until(lambda: broker._subscribers == 0, cb.VIEWER_STALL_S + 4)
                await asyncio.sleep(cb.REAP_S + 0.1)
                records.append(dict(request=n, bookings=broker._subscribers,
                                    unfinished_http_tasks=len(server.server_state.tasks),
                                    connections=len(server.server_state.connections),
                                    tasks=[repr(t.get_coro()) for t in server.server_state.tasks]))
            (OUT / f'transport-middleware-{middleware}.json').write_text(json.dumps(records, indent=2))
            assert all(r['unfinished_http_tasks'] == 0 for r in records), records
        finally:
            for client in clients:
                client.close()
            feeding.cancel()
            await asyncio.gather(feeding, return_exceptions=True)
            await broker.aclose()
            server.should_exit = True
            await asyncio.wait_for(serving, 5)
    asyncio.run(run())


@pytest.mark.parametrize('first_frame', [False, True])
def test_actual_gateway_disconnect_releases(monkeypatch, first_frame):
    import gateway
    import uvicorn

    async def run():
        factory = ReaderFactory()
        broker = cb.CameraBroker(config(), lambda t: t, start_reader=factory)
        monkeypatch.setattr(gateway, '_camera_broker', broker)
        monkeypatch.setattr(gateway, '_feature_refusal', lambda feature: None)
        monkeypatch.setattr(gateway._trace, 'emit', lambda *a, **k: None)
        server = uvicorn.Server(uvicorn.Config(gateway.app, host='127.0.0.1', port=0,
                                             lifespan='off', ws='none', log_level='critical'))
        serving = asyncio.create_task(server.serve())
        writer = None
        try:
            await until(lambda: server.started)
            port = server.servers[0].sockets[0].getsockname()[1]
            reader, writer = await asyncio.open_connection('127.0.0.1', port)
            writer.write(b'GET /camera/stream?viewer=disconnect.1 HTTP/1.1\r\nHost: x\r\n\r\n')
            await writer.drain()
            await until(lambda: broker._subscribers == 1)
            if first_frame:
                factory.last.publish(jpeg(1))
                await asyncio.wait_for(reader.readuntil(jpeg(1)), 2)
            t0 = asyncio.get_running_loop().time()
            writer.close()
            await writer.wait_closed()
            await until(lambda: broker._subscribers == 0 and not server.server_state.tasks)
            elapsed = asyncio.get_running_loop().time() - t0
            record = dict(first_frame=first_frame, release_seconds=elapsed,
                          bookings=broker._subscribers, http_tasks=len(server.server_state.tasks))
            (OUT / f'disconnect-real-{first_frame}.json').write_text(json.dumps(record, indent=2))
            assert elapsed < cb.REAP_S + 0.1, record
        finally:
            if writer is not None:
                writer.close()
            await broker.aclose()
            server.should_exit = True
            await asyncio.wait_for(serving, 5)
    asyncio.run(run())
