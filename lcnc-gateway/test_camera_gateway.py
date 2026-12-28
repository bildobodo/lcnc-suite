"""The camera routes of the REAL gateway (CAM plan v1–v3, Codex R546–R550):
the status opens nothing and names no source, the per-viewer state, the
stream's own refusals — and the real back-pressure probe: uvicorn on a
loopback port with the gateway's app (its middleware stack included), a
client that connects and never reads → the transport's send blocks → after
VIEWER_STALL_S the response ends and its booking is released, once."""
import asyncio
import json
import os
import socket
import threading
import time
import unittest
import unittest.mock

import test_command_dispatch as td  # noqa: F401  — the fake binding first, then gateway
import gateway  # noqa: E402
import gw_settings  # noqa: E402
import camera_broker as cb  # noqa: E402
import camera_source as cs  # noqa: E402
from camera_broker import CameraBroker  # noqa: E402
from camera_fixture import AsgiCall, MjpegServer, ReaderFactory, config, jpeg  # noqa: E402


def patched(test, broker):
    for target, value in ((gateway, ("_camera_broker", broker)),
                          (gw_settings, ("_feature_refusal", lambda feature: None))):
        p = unittest.mock.patch.object(target, value[0], value[1])
        p.start()
        test.addCleanup(p.stop)


class TestTheStatusRoute(unittest.TestCase):
    def test_the_status_route_opens_nothing_and_names_no_source(self):
        srv = MjpegServer(lambda c, n, s: s.wait_closed(c))
        self.addCleanup(srv.close)
        url = srv.url.replace("http://", "http://user:s3cret@")
        b = CameraBroker(lambda: cs.SourceConfig(url, 10.0), register_bg_task=lambda t: t)
        patched(self, b)
        with unittest.mock.patch.dict(os.environ, {"LCNC_CAMERA_SOURCE": url}):
            for viewer in ("", "abc.1", "bad label!"):
                st = asyncio.run(gateway.camera_status(viewer))
                self.assertNotIn("source", st)
                self.assertNotIn("s3cret", json.dumps(st))
                self.assertEqual(st["state"], cb.IDLE)
                if viewer:
                    self.assertEqual(st["viewer"], {"state": "gone", "send_age_s": None})
        time.sleep(0.2)
        self.assertEqual(srv.accepted, 0, "the status opened the source")

    def test_the_stream_routes_own_refusals(self):
        b = CameraBroker(config(source=""), register_bg_task=lambda t: t)
        patched(self, b)
        self.assertEqual(asyncio.run(gateway.camera_stream()).status_code, 503)
        b2 = CameraBroker(config(), register_bg_task=lambda t: t, start_reader=ReaderFactory())
        patched(self, b2)
        self.assertEqual(asyncio.run(gateway.camera_stream("bad label!")).status_code, 400)

        async def dup():
            await b2.subscribe(label="p.1")
            call = AsgiCall()
            await asyncio.wait_for(call.start(await gateway.camera_stream("p.1")), 2)
            await b2.aclose()
            return call.status()
        self.assertEqual(asyncio.run(dup()), 409)


class TestTheCameraShell(unittest.TestCase):
    """Codex R553 MT-I76: the camera stream is served past trace_http by the
    outermost user middleware; every other request passes it untouched."""

    def test_it_is_the_outermost_user_middleware(self):
        self.assertIs(gateway.app.user_middleware[0].cls, gateway._CameraStreamShell)
        self.assertIn("BaseHTTPMiddleware", [m.cls.__name__ for m in gateway.app.user_middleware[1:]])

    def test_only_get_camera_stream_is_served_by_it(self):
        b = CameraBroker(config(), register_bg_task=lambda t: t, start_reader=ReaderFactory())
        patched(self, b)
        inner = []

        async def app(scope, receive, send):
            inner.append((scope["method"], scope["path"]))
        shell = gateway._CameraStreamShell(app)

        async def run():
            for method, path in (("GET", "/ready"), ("POST", "/camera/stream"), ("GET", "/camera/status"),
                                 ("GET", "/camera/streams")):
                await shell({"type": "http", "method": method, "path": path, "query_string": b"", "headers": []},
                            None, None)
            call = AsgiCall()
            call.start(shell, {"type": "http", "method": "GET", "path": "/camera/stream",
                               "query_string": b"viewer=shell.1", "headers": [], "client": ("127.0.0.1", 1)})
            while b._subscribers == 0:
                await asyncio.sleep(0.01)
            self.assertEqual(b.status("shell.1")["viewer"]["state"], "none_yet")
            call.disc.set()
            await asyncio.wait_for(call.task, 2)
            await b.aclose()
            return call.status()
        self.assertEqual(asyncio.run(run()), 200)
        self.assertEqual(inner, [("GET", "/ready"), ("POST", "/camera/stream"), ("GET", "/camera/status"),
                                 ("GET", "/camera/streams")])


class _Uvicorn:
    """The REAL app (or a bare one) under uvicorn on a loopback port, with a
    fake reader publishing big frames into the patched broker."""

    def setUp(self):
        self.traces = []
        self.factory = ReaderFactory()
        self.stop = threading.Event()
        self.payload = jpeg(1, b"x" * 200_000)

        def feed(r):
            def run():
                while not self.stop.is_set() and not r.stop_event.is_set():
                    r.publish(self.payload)
                    self.stop.wait(0.01)
            threading.Thread(target=run, daemon=True).start()
        self.factory.on_start = feed
        self.broker = CameraBroker(config(fps=50.0), register_bg_task=lambda t: t, start_reader=self.factory)
        patched(self, self.broker)
        self.released = []
        orig = self.broker.release
        self.broker.release = lambda tok: (self.released.append(tok), orig(tok))
        rec = lambda tag, level="info", msg="", **f: self.traces.append((tag, f))   # noqa: E731
        p = unittest.mock.patch.object(gateway._trace, "emit", rec)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.stop.set)

    async def serve(self, app):
        import uvicorn
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off", ws="none",
                                               log_level="critical", loop="asyncio"))
        serving = asyncio.ensure_future(server.serve())
        while not server.started:
            await asyncio.sleep(0.01)
        return server, serving, server.servers[0].sockets[0].getsockname()[1]

    async def stop_server(self, server, serving):
        self.stop.set()
        await self.broker.aclose()
        server.should_exit = True
        await asyncio.wait({serving}, timeout=5)

    async def until(self, pred, seconds):
        end = time.monotonic() + seconds
        while not pred() and time.monotonic() < end:
            await asyncio.sleep(0.01)
        return pred()


class TestTheBackPressureProbe(_Uvicorn, unittest.TestCase):
    """v2 §3.3 + Codex R553 MT-I76: clients that read the head and then
    NOTHING — the transport's send blocks, after VIEWER_STALL_S the response
    ends: its booking released once AND no HTTP task of uvicorn left, with
    the gateway's whole stack (trace_http is a BaseHTTPMiddleware: its outer
    response stayed parked in send, one task per lost client, until the
    camera route was served past it). Nothing is read again before the
    check. Afterwards each socket ends once its client reads: the buffered
    data, then EOF — no closing chunk (uvicorn closes the transport after an
    incomplete response; until the peer reads, the kernel and asyncio keep
    the unsent bytes and the socket is closing, not gone)."""

    def lost_clients(self, app, n=3):
        async def run():
            server, serving, port = await self.serve(app)
            loop = asyncio.get_running_loop()
            clients = []
            try:
                for i in range(n):
                    c = socket.socket()
                    c.setblocking(False)
                    c.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
                    clients.append(c)
                    await loop.sock_connect(c, ("127.0.0.1", port))
                    await loop.sock_sendall(c, f"GET /camera/stream?viewer=lost.{i} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
                    first = await asyncio.wait_for(loop.sock_recv(c, 256), 3)
                    self.assertTrue(first.startswith(b"HTTP/1.1 200"), first[:80])
                self.assertTrue(await self.until(lambda: self.broker._subscribers == n, 3))
                t0 = time.monotonic()
                self.assertTrue(await self.until(lambda: self.broker._subscribers == 0, cb.VIEWER_STALL_S + 5),
                                "a stalled viewer kept its booking")
                took = time.monotonic() - t0
                await asyncio.sleep(cb.REAP_S + 0.1)
                tasks = [repr(t.get_coro()) for t in server.server_state.tasks]
                connections = len(server.server_state.connections)
                ends = []
                for c in clients:                # only now: read what is buffered, to its end
                    tail, eof = b"", False
                    while True:
                        try:
                            data = await asyncio.wait_for(loop.sock_recv(c, 65536), 5)
                        except asyncio.TimeoutError:
                            break
                        if not data:
                            eof = True
                            break
                        tail = (tail + data)[-16:]
                    ends.append((eof, tail.endswith(b"0\r\n\r\n")))
                return took, tasks, connections, ends
            finally:
                for c in clients:
                    c.close()
                await self.stop_server(server, serving)
        return asyncio.run(run())

    def test_lost_clients_leave_no_http_task_on_the_real_app(self):
        took, tasks, connections, ends = self.lost_clients(gateway.app)
        self.assertGreaterEqual(took, cb.VIEWER_STALL_S - 0.5)
        self.assertEqual(tasks, [], "an HTTP task of a lost client is left")
        self.assertEqual(len(self.released), 3)
        self.assertTrue(all(isinstance(t, cb.Subscription) for t in self.released))
        self.assertEqual([t for t, _f in self.traces if t == "camera.viewer_stalled"], ["camera.viewer_stalled"] * 3)
        self.assertEqual(ends, [(True, False)] * 3, "each socket ends at EOF once read — no closing chunk")
        self.assertLessEqual(connections, 3)

    def test_the_same_without_any_middleware(self):
        from starlette.applications import Starlette
        from starlette.routing import Route

        async def endpoint(request):
            return gateway.CameraStream(self.broker, self.broker.epoch, request.query_params["viewer"],
                                        trace=gateway._trace.emit)
        _took, tasks, _c, ends = self.lost_clients(Starlette(routes=[Route("/camera/stream", endpoint)]), n=2)
        self.assertEqual(tasks, [])
        self.assertEqual(ends, [(True, False)] * 2)


class TestTheRealDisconnect(_Uvicorn, unittest.TestCase):
    """Codex R553 (deviation 2): a client that closes its connection — before
    the first frame or after one — frees its booking AND its HTTP task on the
    gateway's real app at once (measured ~11 ms)."""

    def disconnect(self, first_frame):
        async def run():
            server, serving, port = await self.serve(gateway.app)
            writer = None
            try:
                self.stop.set()                      # no feed: frames only when published here
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.write(b"GET /camera/stream?viewer=disconnect.1 HTTP/1.1\r\nHost: x\r\n\r\n")
                await writer.drain()
                self.assertTrue(await self.until(lambda: self.broker._subscribers == 1, 3))
                if first_frame:
                    self.factory.last.publish(jpeg(7))
                    await asyncio.wait_for(reader.readuntil(jpeg(7)), 3)
                t0 = time.monotonic()
                writer.close()
                await writer.wait_closed()
                gone = await self.until(lambda: self.broker._subscribers == 0 and not server.server_state.tasks, 2)
                return gone, time.monotonic() - t0
            finally:
                if writer is not None:
                    writer.close()
                await self.stop_server(server, serving)
        return asyncio.run(run())

    def test_a_disconnect_before_the_first_frame_frees_booking_and_task(self):
        gone, took = self.disconnect(False)
        self.assertTrue(gone)
        self.assertLess(took, cb.REAP_S + 0.1)
        self.assertEqual(len(self.released), 1)

    def test_a_disconnect_after_a_frame_frees_booking_and_task(self):
        gone, took = self.disconnect(True)
        self.assertTrue(gone)
        self.assertLess(took, cb.REAP_S + 0.1)
        self.assertEqual(len(self.released), 1)


if __name__ == "__main__":
    unittest.main()
