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
import camera_broker as cb  # noqa: E402
import camera_source as cs  # noqa: E402
from camera_broker import CameraBroker  # noqa: E402
from camera_fixture import AsgiCall, MjpegServer, ReaderFactory, config, jpeg  # noqa: E402


def patched(test, broker):
    for target, value in ((gateway, ("_camera_broker", broker)),
                          (gateway, ("_feature_refusal", lambda feature: None))):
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


class TestTheBackPressureProbe(unittest.TestCase):
    """v2 §3.3: a real HTTP probe — the server reaches real back-pressure."""

    def setUp(self):
        self.traces = []
        self.factory = ReaderFactory()
        big = jpeg(1, b"x" * 200_000)
        self.stop = threading.Event()

        def feed(r):
            def run():
                while not self.stop.is_set() and not r.stop_event.is_set():
                    r.publish(big)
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

    def probe(self, app):
        import uvicorn

        async def run():
            server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off", ws="none",
                                                   log_level="warning", loop="asyncio"))
            serving = asyncio.ensure_future(server.serve())
            try:
                while not server.started:
                    await asyncio.sleep(0.01)
                port = server.servers[0].sockets[0].getsockname()[1]

                def connect():
                    c = socket.socket()
                    c.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
                    c.connect(("127.0.0.1", port))
                    c.sendall(b"GET /camera/stream?viewer=probe.1 HTTP/1.1\r\nHost: x\r\n\r\n")
                    c.settimeout(3)
                    first = c.recv(256)      # the head arrived: then never read again
                    return c, first
                c, first = await asyncio.to_thread(connect)
                self.assertTrue(first.startswith(b"HTTP/1.1 200"), first[:80])
                t0 = time.monotonic()
                while self.broker._subscribers == 0 and time.monotonic() - t0 < 3:
                    await asyncio.sleep(0.01)
                self.assertEqual(self.broker._subscribers, 1)
                while self.broker._subscribers and time.monotonic() - t0 < cb.VIEWER_STALL_S + 5:
                    await asyncio.sleep(0.05)
                took = time.monotonic() - t0
                self.assertEqual(self.broker._subscribers, 0, "the stalled viewer kept its booking")
                self.assertGreaterEqual(took, cb.VIEWER_STALL_S)

                def drain():
                    c.settimeout(5)
                    tail, total = b"", 0
                    while True:
                        try:
                            data = c.recv(65536)
                        except socket.timeout:
                            return total, tail, False
                        if not data:
                            return total, tail, True
                        total += len(data)
                        tail = (tail + data)[-16:]
                        if tail.endswith(b"0\r\n\r\n"):
                            return total, tail, False
                total, tail, eof = await asyncio.to_thread(drain)
                c.close()
                return took, total, tail, eof
            finally:
                self.stop.set()
                server.should_exit = True
                await asyncio.wait({serving}, timeout=5)
                await self.broker.aclose()
        return asyncio.run(run())

    def test_a_client_that_never_reads_is_ended_after_the_stall_bound(self):
        took, total, tail, eof = self.probe(gateway.app)
        self.assertEqual(len(self.released), 1)
        self.assertIsInstance(self.released[0], cb.Subscription)
        self.assertIn("camera.viewer_stalled", [t for t, _f in self.traces])
        # The gateway's stack holds a BaseHTTPMiddleware (trace_http): the
        # response it wraps completes the chunked body once the client reads
        # again (measured 2026-11-30; plan v2 §3.1 assumed uvicorn's
        # "returned without completing" close, which a bare app shows below)
        self.assertTrue(tail.endswith(b"0\r\n\r\n") or eof, tail)
        self.assertGreater(total, 0)

    def test_the_same_probe_without_middleware_closes_the_connection(self):
        from starlette.applications import Starlette
        from starlette.routing import Route

        async def endpoint(request):
            return gateway.CameraStream(self.broker, self.broker.epoch, "probe.1", trace=gateway._trace.emit)
        took, total, tail, eof = self.probe(Starlette(routes=[Route("/camera/stream", endpoint)]))
        self.assertEqual(len(self.released), 1)
        self.assertTrue(eof, "uvicorn did not close after the incomplete response")
        self.assertFalse(tail.endswith(b"0\r\n\r\n"), "a closing chunk after a stall")


if __name__ == "__main__":
    unittest.main()
