"""The camera source layer (CAM plan v1–v3, Codex R546–R550): the multipart
parser's bounds (pure), and the reader against a REAL local multipart server
on loopback — refused, EOF, RST, black hole, trickles inside the recv slice,
invalid parts, a stop at every blocking step, the hand-over to cv2. Waits
are on conditions, never on fixed sleeps."""
import ast
import asyncio
import base64
import os
import socket
import sys
import threading
import time
import unittest
import unittest.mock
from collections import deque
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
import camera_source as cs  # noqa: E402
from camera_fixture import (FakeCv2, MjpegServer, Steps, free_port, head, jpeg, jpeg_id,  # noqa: E402
                            part, wait_until)


class _Fast:
    """Shorter head deadline for the tests whose subject it is not (the
    real 5 s is measured in its own test)."""

    def setUp(self):
        self._saved = (cs.HEAD_DEADLINE_S,)
        self.readers = []
        self.servers = []
        self.traces = []

    def tearDown(self):
        (cs.HEAD_DEADLINE_S,) = self._saved
        for r in self.readers:
            r.stop()
        for r in self.readers:
            r.thread.join(3)
        for s in self.servers:
            s.close()

    def server(self, handler, **kw):
        s = MjpegServer(handler, **kw)
        self.servers.append(s)
        return s

    def reader(self, url, *, fps=10.0, cv2=None, hook=None, resolver=socket.getaddrinfo, gen=1):
        cfg = cs.SourceConfig(source=url, fps_cap=fps, cv2=cv2, resolver=resolver)
        r = cs.Reader(gen, cfg, trace=lambda tag, **f: self.traces.append((tag, f)), hook=hook)
        if hook is not None and hasattr(hook, "reader"):
            hook.reader = r
        self.readers.append(r)
        r.start()
        return r


def streamer(n_frames=10**6, interval=0.02, length=True, start=0, then=None):
    """A handler: head, then frames every `interval`; `then(conn)` after them."""
    def h(c, n, srv):
        srv.read_request(c)
        c.sendall(head())
        for i in range(start, start + n_frames):
            if srv.closing.is_set():
                return
            srv.send_frame(c, i, length=length)
            if srv.closing.wait(interval):
                return
        if then is not None:
            then(c, srv)
    return h


# ── The parser (pure) ────────────────────────────────────────────────────
class TestTheParser(unittest.TestCase):
    def feed_all(self, data, chunk=None, boundary="frame"):
        p = cs.MultipartParser(boundary)
        out = []
        if chunk is None:
            out += p.feed(data)
        else:
            for i in range(0, len(data), chunk):
                out += p.feed(data[i:i + chunk])
        return p, out

    def test_parts_with_and_without_length_pass_through_byte_identical(self):
        frames = [jpeg(i, b"\x00\r\n--fram\xff" * i) for i in range(5)]
        for length in (True, False):
            # without a length a part ends at the NEXT delimiter
            data = b"".join(part(f, length=length) for f in frames) + part(jpeg(99), length=length) + b"--frame\r\n"
            for chunk in (None, 1, 7, 4096):
                with self.subTest(length=length, chunk=chunk):
                    _p, out = self.feed_all(data, chunk)
                    self.assertEqual(out, frames + [jpeg(99)])

    def test_a_boundary_token_inside_the_jpeg_is_no_delimiter_across_chunk_edges(self):
        tricky = jpeg(7, b"--frame" + b"\r\n--frameX" + b"\r\n--frame \tY" + b"\n--frame\r\n")
        data = part(tricky, length=False) + part(jpeg(8), length=False) + b"--frame\r\n"
        for chunk in (None, 1, 2, 3, 5, 11):
            with self.subTest(chunk=chunk):
                _p, out = self.feed_all(data, chunk)
                self.assertEqual(out, [tricky, jpeg(8)])

    def test_the_first_delimiter_may_start_the_stream_or_follow_a_preamble(self):
        _p, out = self.feed_all(b"preamble text\r\n" + part(jpeg(1)))
        self.assertEqual(out, [jpeg(1)])
        with self.assertRaises(cs.FramingError):     # not at a line start: no delimiter, never found
            self.feed_all(b"x--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg(1) + b"\r\n" + b"y" * (70 * 1024))

    def test_a_1_mib_preamble_is_refused_and_the_buffer_stays_bounded(self):
        p = cs.MultipartParser("frame")
        with self.assertRaises(cs.FramingError) as e:
            for _ in range(1024):
                p.feed(b"z" * 1024)
                self.assertLess(len(p.buf), cs.MAX_PREAMBLE + 2048)
        self.assertEqual(str(e.exception), "preamble")

    def test_the_close_delimiter_ends_the_stream(self):
        p, out = self.feed_all(part(jpeg(1)) + b"--frame--\r\n" + part(jpeg(2)))
        self.assertEqual(out, [jpeg(1)])
        self.assertEqual(p.state, p.CLOSED)

    def refused(self, data, reason, chunk=None):
        with self.assertRaises(cs.FramingError) as e:
            self.feed_all(data, chunk)
        self.assertEqual(str(e.exception), reason)

    def test_a_part_header_block_is_bounded_with_or_without_crlf(self):
        self.refused(b"--frame\r\nContent-Type: image/jpeg\r\nX: " + b"a" * 9000, "part_header")
        self.refused(b"--frame\r\nContent-Type: image/jpeg\r\nX: " + b"a" * 9000 + b"\r\n\r\n", "part_header")
        many = b"".join(b"X%d: y\r\n" % i for i in range(40))
        self.refused(b"--frame\r\nContent-Type: image/jpeg\r\n" + many + b"\r\n" + jpeg(1) + b"\r\n", "part_header")

    def test_exactly_one_jpeg_content_type(self):
        self.refused(part(jpeg(1), ctype=b"text/plain"), "part_type")
        self.refused(b"--frame\r\nContent-Length: 4\r\n\r\n\xff\xd8\xff\xd9\r\n", "part_type")
        self.refused(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Type: image/jpeg\r\n\r\n\xff\xd8\xff\xd9\r\n",
                     "part_type")
        _p, out = self.feed_all(part(jpeg(1), ctype=b"IMAGE/JPEG; q=1"))
        self.assertEqual(out, [jpeg(1)])

    def test_content_length_signed_duplicate_or_oversized_is_refused_before_any_buffer(self):
        for bad in (b"-5", b"+5", b"5 5", b"0x10", b"\xb2", b"99999999999"):
            with self.subTest(bad=bad):
                self.refused(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + bad + b"\r\n\r\n", "length")
        self.refused(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: 4\r\nContent-Length: 4\r\n\r\n", "length")
        p = cs.MultipartParser("frame")
        with self.assertRaises(cs.FramingError) as e:
            p.feed(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % (cs.MAX_PART + 1))
        self.assertEqual(str(e.exception), "length")
        self.assertLess(len(p.buf), 1024, "the oversized body was buffered")

    def test_a_part_without_length_is_bounded_too(self):
        p = cs.MultipartParser("frame")
        p.feed(b"--frame\r\nContent-Type: image/jpeg\r\n\r\n\xff\xd8")
        with self.assertRaises(cs.FramingError) as e:
            for _ in range(cs.MAX_PART // (1 << 20) + 2):
                p.feed(b"q" * (1 << 20))
        self.assertEqual(str(e.exception), "part_size")

    def test_soi_and_eoi_are_checked(self):
        self.refused(part(b"\xff\xd8 no end"), "jpeg")
        self.refused(part(b"no start \xff\xd9"), "jpeg")
        self.refused(part(b"\xff\xd8 no end", length=False) + b"--frame\r\n", "jpeg")

    def test_garbage_after_a_length_body_loses_the_framing(self):
        self.refused(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: 4\r\n\r\n\xff\xd8\xff\xd9GARBAGE", "delimiter")
        self.refused(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: 4\r\n\r\n\xff\xd8\xff\xd9\r\n--frameX\r\n",
                     "delimiter")

    def test_the_response_head(self):
        self.assertEqual(cs.parse_head(b"HTTP/1.1 200 OK\r\nContent-Type: a/b")[0], 200)
        with self.assertRaises(cs.FramingError):
            cs.parse_head(b"ICY 200 OK")
        with self.assertRaises(cs.FramingError):
            cs.parse_head(b"HTTP/1.0 200 OK\r\n" + b"".join(b"X%d: y\r\n" % i for i in range(120))[:-2])
        self.assertEqual(cs.boundary_of('multipart/x-mixed-replace; boundary="a b"'), "a b")
        self.assertEqual(cs.boundary_of("multipart/x-mixed-replace;boundary=" + "b" * 70), "b" * 70)
        self.assertIsNone(cs.boundary_of("multipart/x-mixed-replace;boundary=" + "b" * 71))
        self.assertIsNone(cs.boundary_of("multipart/x-mixed-replace;boundary="))
        self.assertIsNone(cs.boundary_of("image/jpeg"))

    def test_the_back_off_and_the_frame_timeout(self):
        self.assertEqual(cs.backoff_schedule(6), [0.5, 1.0, 2.0, 4.0, 5.0, 5.0])
        self.assertEqual(cs.frame_timeout(deque()), 2.0)
        self.assertEqual(cs.frame_timeout(deque([0.125] * 16)), 2.0)
        self.assertEqual(cs.frame_timeout(deque([1.0, 1.0, 30.0])), 4.0)
        self.assertEqual(cs.frame_timeout(deque([5.0] * 3)), 10.0)

    def test_no_secret_in_a_source_description(self):
        src = "http://user:s3cret@camera.invalid:8080/live/stream?token=abc"
        self.assertEqual(cs.sanitize_source(src), "http://camera.invalid:8080")
        self.assertEqual(cs.sanitize_source("0"), "device:0")
        self.assertEqual(cs.sanitize_source("rtsp://u:p@camera.invalid/x"), "rtsp://camera.invalid")
        self.assertNotIn("s3cret", cs.sanitize_error(OSError(111, f"cannot reach {src}"), src))

    def test_the_reader_owns_a_raw_socket_never_http_client_or_makefile(self):
        tree = ast.parse(Path(cs.__file__).read_text())
        names = {n.names[0].name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) and n.names}
        mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertNotIn("http.client", names | mods)
        self.assertFalse([n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == "makefile"])
        self.assertNotIn("cv2", names | mods, "cv2 at import")


# ── The reader against a real local server ───────────────────────────────
class TestTheReader(_Fast, unittest.TestCase):
    def frames_after(self, r, seq, timeout=5.0):
        return wait_until(lambda: r.snap.state == cs.STREAMING and r.snap.seq > seq and r.snap.jpeg is not None, timeout)

    def test_the_request_is_http_1_0_with_basic_auth_and_no_secret_in_a_trace(self):
        srv = self.server(streamer())
        url = srv.url.replace("http://", "http://user:p%40ss@") + "?q=1"
        r = self.reader(url)
        self.assertTrue(self.frames_after(r, 0))
        req = srv.requests[0]
        self.assertTrue(req.startswith(b"GET /stream?q=1 HTTP/1.0\r\n"), req)
        self.assertIn(b"Host: 127.0.0.1:%d\r\n" % srv.port, req)
        self.assertIn(b"Connection: close\r\n", req)
        self.assertIn(b"Authorization: Basic " + base64.b64encode(b"user:p@ss") + b"\r\n", req)
        self.assertEqual(r.snap.kind, cs.MJPEG)
        self.assertNotIn("p%40ss", repr(self.traces))
        self.assertNotIn("user", repr(self.traces))

    def test_passthrough_is_byte_identical(self):
        filler = bytes(range(256)) * 40
        srv = self.server(lambda c, n, s: (s.read_request(c), c.sendall(head()), [
            c.sendall(part(jpeg(i, filler))) for i in range(3)], s.wait_closed(c)))
        r = self.reader(srv.url)
        self.assertTrue(wait_until(lambda: r.snap.jpeg == jpeg(2, filler), 5))   # the newest, unchanged

    def test_refused_at_first_open_then_the_server_starts(self):
        port = free_port()
        r = self.reader(f"http://127.0.0.1:{port}/stream")
        self.assertTrue(wait_until(lambda: r.snap.state == cs.RECONNECTING, 3))
        self.assertTrue(r.snap.reason.startswith("connect:"), r.snap.reason)
        self.server(streamer(), port=port)
        self.assertTrue(self.frames_after(r, 0, 8), "never streamed after the source came up")
        self.assertTrue(r.thread.is_alive())

    def eof_then_frames(self, end):
        def h(c, n, srv):
            srv.read_request(c)
            c.sendall(head())
            for i in range(3):
                srv.send_frame(c, n * 100 + i)
            if n == 1:
                end(c)
                return
            srv.wait_closed(c)
        srv = self.server(h)
        r = self.reader(srv.url)
        self.assertTrue(wait_until(lambda: r.snap.state == cs.RECONNECTING, 5))
        self.assertIsNone(r.snap.jpeg, "the old frame is not hidden while reconnecting")
        self.assertTrue(wait_until(lambda: r.snap.jpeg is not None and jpeg_id(r.snap.jpeg) >= 200, 5))
        self.assertEqual(r.snap.gen, 1)
        self.assertEqual(srv.accepted, 2)
        return r

    def test_eof_mid_stream_reconnects(self):
        r = self.eof_then_frames(lambda c: (c.shutdown(socket.SHUT_RDWR), c.close()))
        self.assertIn(("camera.source_lost", "eof"), [(t, f.get("reason")) for t, f in self.traces])
        self.assertIn("camera.source_back", [t for t, _f in self.traces])
        self.assertEqual(r.snap.state, cs.STREAMING)

    def test_rst_mid_stream_reconnects(self):
        self.eof_then_frames(MjpegServer.rst)
        reasons = [f.get("reason") for t, f in self.traces if t == "camera.source_lost"]
        self.assertTrue(reasons and (reasons[0].startswith("io:") or reasons[0] == "eof"), reasons)

    def test_a_black_hole_hits_the_head_deadline_of_5_s(self):
        cs.HEAD_DEADLINE_S = 5.0
        srv = self.server(lambda c, n, s: (s.read_request(c), s.wait_closed(c)))
        t0 = time.monotonic()
        r = self.reader(srv.url)
        self.assertTrue(wait_until(lambda: r.snap.state == cs.RECONNECTING, 8))
        took = time.monotonic() - t0
        self.assertEqual(r.snap.reason, "head_deadline")
        self.assertGreaterEqual(took, 5.0)
        self.assertLess(took, 5.6)

    def test_a_black_hole_after_frames_hits_the_frame_deadline(self):
        srv = self.server(streamer(n_frames=3, then=lambda c, s: s.wait_closed(c)))
        r = self.reader(srv.url)
        self.assertTrue(wait_until(lambda: r.snap.seq >= 3, 5))
        t_last = time.monotonic()
        self.assertTrue(wait_until(lambda: r.snap.state == cs.RECONNECTING, 6))
        self.assertEqual(r.snap.reason, "frame_deadline")
        self.assertLess(time.monotonic() - t_last, cs.FRAME_TIMEOUT_START_S + 0.6)

    def trickle(self, prefix_full, trickled, expect_reason, deadline):
        def h(c, n, srv):
            srv.read_request(c)
            c.sendall(prefix_full)
            for b in trickled:
                if srv.closing.wait(0.2):     # inside the 0.25 s recv slice
                    return
                try:
                    c.sendall(bytes([b]))
                except OSError:
                    return
            srv.wait_closed(c)
        srv = self.server(h)
        t0 = time.monotonic()
        r = self.reader(srv.url)
        self.assertTrue(wait_until(lambda: r.snap.state == cs.RECONNECTING, deadline + 3))
        took = time.monotonic() - t0
        self.assertEqual(r.snap.reason, expect_reason)
        self.assertLess(took, deadline + 0.6, "the trickle extended the deadline")
        self.assertGreaterEqual(took, deadline - 0.05)

    def test_a_trickled_status_line_ends_at_the_head_deadline(self):
        cs.HEAD_DEADLINE_S = 1.5
        self.trickle(b"", b"HTTP/1.0 200 OK and on and on and on", "head_deadline", 1.5)

    def test_trickled_headers_end_at_the_head_deadline(self):
        cs.HEAD_DEADLINE_S = 1.5
        self.trickle(b"HTTP/1.0 200 OK\r\n", b"X-Slow: " + b"a" * 40, "head_deadline", 1.5)

    def test_a_trickled_body_ends_at_the_frame_deadline(self):
        self.trickle(head() + b"--frame\r\nContent-Type: image/jpeg\r\n\r\n\xff\xd8", b"b" * 40,
                     "frame_deadline", cs.FRAME_TIMEOUT_START_S)

    def test_endless_invalid_parts_never_publish_and_back_off(self):
        def h(c, n, srv):
            srv.read_request(c)
            c.sendall(head())
            while not srv.closing.is_set():
                try:
                    c.sendall(part(jpeg(n), ctype=b"text/plain"))
                except OSError:
                    return
                if srv.closing.wait(0.01):
                    return
        srv = self.server(h)
        r = self.reader(srv.url)
        self.assertTrue(wait_until(lambda: srv.accepted >= 4, 8))
        self.assertEqual(r.snap.seq, 0)
        self.assertIsNone(r.snap.jpeg)
        self.assertEqual(r.snap.reason, "part_type")
        # 0.5 + 1 + 2 s of back-off between the four connections: no tight loop
        self.assertLessEqual(srv.accepted, 4)

    def test_a_1_mib_preamble_reconnects(self):
        srv = self.server(lambda c, n, s: (s.read_request(c), c.sendall(head() + b"p" * (1 << 20)), s.wait_closed(c)))
        r = self.reader(srv.url)
        self.assertTrue(wait_until(lambda: r.snap.state == cs.RECONNECTING, 5))
        self.assertEqual(r.snap.reason, "preamble")

    def test_an_oversized_or_negative_length_reconnects(self):
        for value in (str(cs.MAX_PART + 1).encode(), b"-1"):
            with self.subTest(value=value):
                srv = self.server(lambda c, n, s, v=value: (s.read_request(c), c.sendall(
                    head() + b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + v + b"\r\n\r\n"),
                    s.wait_closed(c)))
                r = self.reader(srv.url)
                self.assertTrue(wait_until(lambda: r.snap.state == cs.RECONNECTING, 5))
                self.assertEqual(r.snap.reason, "length")

    def test_a_boundary_token_inside_the_jpeg_split_across_chunks(self):
        tricky = jpeg(5, b"\r\n--frameZ--frame\r")

        def h(c, n, srv):
            srv.read_request(c)
            c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            data = head() + part(tricky, length=False) + part(jpeg(6), length=False) + b"--frame\r\n"
            for i in range(0, len(data), 3):
                c.sendall(data[i:i + 3])
            srv.wait_closed(c)
        srv = self.server(h)
        r = self.reader(srv.url)
        self.assertTrue(wait_until(lambda: r.snap.seq >= 1 and r.snap.jpeg in (tricky, jpeg(6)), 5))
        self.assertTrue(wait_until(lambda: r.snap.jpeg == jpeg(6), 5))
        self.assertEqual(r.snap.state, cs.STREAMING)

    def test_a_deadline_during_a_body_read_then_frames_return(self):
        def h(c, n, srv):
            srv.read_request(c)
            c.sendall(head())
            if n == 1:
                c.sendall(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: 1000\r\n\r\n\xff\xd8half")
                srv.wait_closed(c)
                return
            for i in range(5):
                srv.send_frame(c, 500 + i)
            srv.wait_closed(c)
        srv = self.server(h)
        r = self.reader(srv.url)
        self.assertTrue(wait_until(lambda: r.snap.state == cs.RECONNECTING, 5))
        self.assertEqual(r.snap.reason, "frame_deadline")
        self.assertTrue(wait_until(lambda: r.snap.jpeg is not None and jpeg_id(r.snap.jpeg) == 504, 5))

    def test_a_transfer_coding_or_another_status_reconnects_under_the_same_reader(self):
        cases = ((head(extra=b"Transfer-Encoding: chunked\r\n"), "framing"),
                 (head(404), "status:404"), (head(401), "status:401"),
                 (head(ctype=b"text/html"), "content_type"))
        for raw, reason in cases:
            with self.subTest(reason=reason):
                srv = self.server(lambda c, n, s, raw=raw: (s.read_request(c), c.sendall(raw), s.wait_closed(c)))
                r = self.reader(srv.url, cv2=FakeCv2())
                self.assertTrue(wait_until(lambda: r.snap.state == cs.RECONNECTING, 5))
                self.assertEqual(r.snap.reason, reason)
                self.assertNotEqual(r.snap.kind, cs.CV2)

    def test_a_single_image_type_hands_over_to_cv2_in_the_same_thread(self):
        srv = self.server(lambda c, n, s: (s.read_request(c), c.sendall(head(ctype=b"image/jpeg") + jpeg(1)),
                                           s.wait_closed(c)))
        fake = FakeCv2()
        r = self.reader(srv.url, cv2=fake)
        self.assertTrue(wait_until(lambda: r.snap.state == cs.STREAMING and r.snap.kind == cs.CV2, 5))
        self.assertEqual(fake.opens, 1)
        self.assertTrue(wait_until(lambda: srv.ended == 1, 3), "the probe connection was not closed")
        self.assertEqual(fake.open_threads, [r.thread.ident], "cv2 opened outside the reader's own thread")
        self.assertTrue(r.thread.is_alive())

    def test_a_single_image_type_without_opencv_is_final(self):
        srv = self.server(lambda c, n, s: (s.read_request(c), c.sendall(head(ctype=b"video/mp4")), s.wait_closed(c)))
        r = self.reader(srv.url, cv2=None)
        self.assertTrue(wait_until(lambda: not r.thread.is_alive(), 5))
        self.assertEqual(r.snap.state, cs.NEEDS_OPENCV)
        self.assertEqual(srv.accepted, 1, "a final state retried")


class TestTheStop(_Fast, unittest.TestCase):
    """MT546-01: a stop at every blocking step ends the thread within the
    2 s bound — and the loop that signals it keeps ticking."""

    def stopped_within(self, r, bound=2.0):
        t0 = time.monotonic()
        r.stop()
        r.thread.join(bound)
        return not r.thread.is_alive(), time.monotonic() - t0

    def loop_ticks_during_stop(self, r):
        """The stop signalled from an event loop: its longest tick gap."""
        async def run():
            gaps, last = [], time.monotonic()
            r.stop()
            while r.thread.is_alive():
                await asyncio.sleep(0.005)
                now = time.monotonic()
                gaps.append(now - last)
                last = now
                if len(gaps) > 1000:
                    break
            return max(gaps or [0.0])
        return asyncio.run(run())

    def test_stop_while_blocked_in_connect(self):
        ls = socket.socket()
        ls.bind(("127.0.0.1", 0))
        ls.listen(0)
        port = ls.getsockname()[1]
        fillers = []
        for _ in range(4):        # fill the accept queue: the next SYN goes unanswered
            f = socket.socket()
            f.setblocking(False)
            f.connect_ex(("127.0.0.1", port))
            fillers.append(f)
        try:
            steps = Steps()
            r = self.reader(f"http://127.0.0.1:{port}/", hook=steps)
            self.assertTrue(wait_until(lambda: steps.names.count("connect_wait") >= 3, 3), steps.names[:10])
            gap = self.loop_ticks_during_stop(r)
            self.assertFalse(r.thread.is_alive())
            self.assertLess(gap, 0.05)
        finally:
            for f in fillers:
                f.close()
            ls.close()

    def test_stop_while_blocked_in_the_head(self):
        srv = self.server(lambda c, n, s: (s.read_request(c), s.wait_closed(c)))
        r = self.reader(srv.url)
        self.assertTrue(wait_until(lambda: len(srv.requests) == 1, 3))
        gap = self.loop_ticks_during_stop(r)
        self.assertFalse(r.thread.is_alive())
        self.assertLess(gap, 0.05)
        self.assertTrue(wait_until(lambda: srv.ended == 1, 3), "the reader left its socket open")

    def test_stop_while_blocked_in_the_body(self):
        srv = self.server(lambda c, n, s: (s.read_request(c), c.sendall(head() + b"--frame\r\nContent-Type: image/"),
                                           s.wait_closed(c)))
        r = self.reader(srv.url)
        self.assertTrue(wait_until(lambda: len(srv.requests) == 1, 3))
        ok, took = self.stopped_within(r)
        self.assertTrue(ok)
        self.assertLess(took, 0.5)
        self.assertTrue(wait_until(lambda: srv.ended == 1, 3))

    def test_stop_while_the_peer_never_reads_nor_closes(self):
        # our close never blocks (no SO_LINGER): a peer that holds its end
        srv = self.server(lambda c, n, s: (s.read_request(c), c.sendall(head()), s.send_frame(c, 1),
                                           s.closing.wait(30)))
        r = self.reader(srv.url)
        self.assertTrue(wait_until(lambda: r.snap.seq >= 1, 3))
        ok, took = self.stopped_within(r)
        self.assertTrue(ok)
        self.assertLess(took, 0.5)

    def test_a_stop_before_each_blocking_step_runs_no_step_after_it(self):
        for target in ("dns", "connect", "connect_wait", "tls", "write", "recv"):
            with self.subTest(target=target):
                srv = self.server(lambda c, n, s: (s.read_request(c), s.wait_closed(c)))
                steps = Steps(stop_at=target)
                url = srv.url.replace("http://", "https://") if target == "tls" else srv.url
                r = self.reader(url, hook=steps)
                r.thread.join(3)
                self.assertFalse(r.thread.is_alive())
                self.assertTrue(steps.hit.is_set(), steps.names)
                self.assertEqual(steps.names[-1], target, steps.names)
                self.assertEqual(r.snap.state, cs.STOPPED)
                self.assertIsNone(r._sock, "a socket left published")
                if target in ("dns", "connect"):
                    self.assertEqual(srv.accepted, 0)

    def test_a_stop_during_a_blocking_dns_lookup(self):
        release, entered = threading.Event(), threading.Event()

        def resolver(*a):
            entered.set()
            release.wait(10)
            return socket.getaddrinfo(*a)
        srv = self.server(lambda c, n, s: s.wait_closed(c))
        steps = Steps()
        r = self.reader(srv.url, hook=steps, resolver=resolver)
        self.assertTrue(entered.wait(3))
        r.stop()                       # DNS may outlive the stop …
        self.assertTrue(r.thread.is_alive())
        self.assertTrue(r.thread.daemon, "a blocked lookup would hold the process exit")
        release.set()                  # … but no step follows it
        r.thread.join(3)
        self.assertFalse(r.thread.is_alive())
        self.assertNotIn("connect", steps.names)
        self.assertEqual(srv.accepted, 0)

    def test_the_head_deadline_covers_the_tls_handshake(self):
        cs.HEAD_DEADLINE_S = 1.0
        srv = self.server(lambda c, n, s: s.wait_closed(c))   # a TCP peer that never speaks TLS
        t0 = time.monotonic()
        r = self.reader(srv.url.replace("http://", "https://"))
        self.assertTrue(wait_until(lambda: r.snap.state == cs.RECONNECTING, 4))
        self.assertEqual(r.snap.reason, "head_deadline")
        self.assertLess(time.monotonic() - t0, 1.7)

    def test_every_reader_thread_is_a_daemon(self):
        srv = self.server(lambda c, n, s: s.wait_closed(c))
        r = self.reader(srv.url)
        self.assertTrue(r.thread.daemon)


class TestTheDeadlineAfterReceive(unittest.TestCase):
    """Codex R553 MT-I78: the absolute deadline holds AFTER a receive too — a
    reader descheduled past its deadline whose select then says readable
    must not accept the late data as the head nor publish it as a frame
    (2.01 s after a 2.00 s deadline); the on-time controls (1.99 s) stay."""

    DEADLINE = 2.0

    def run_case(self, where, late, ssl_pending=False):
        now = [0.0]
        got = []

        class Sock:
            def recv(self, _n):
                if got:
                    return b""
                got.append(now[0])
                return head() if where == "head" else part(jpeg(1))

            def pending(self):
                return 1 if ssl_pending and not got else 0

        def readable(r, w, x, timeout):
            now[0] = self.DEADLINE + (0.01 if late else -0.01)
            return r, w, []

        reader = cs.Reader(1, cs.SourceConfig("http://127.0.0.1:9", 10))
        patches = [unittest.mock.patch.object(cs.time, "monotonic", lambda: now[0]),
                   unittest.mock.patch.object(cs.select, "select", readable)]
        if ssl_pending:
            # the SSL buffer path: already decrypted data, no select at all —
            # the clock is past the deadline when the reader looks
            now[0] = self.DEADLINE + (0.01 if late else -0.01)
            patches.append(unittest.mock.patch.object(cs.ssl, "SSLSocket", Sock))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        if where == "head":
            try:
                reader._read_head(Sock(), self.DEADLINE)
                return True
            except cs._Deadline:
                return False
        if ssl_pending:
            now[0] = 0.0                    # the frame deadline is set from here …
            sock = Sock()
            orig = sock.recv

            def late_recv(n):
                now[0] = self.DEADLINE + (0.01 if late else -0.01)   # … the buffered data read at
                return orig(n)
            sock.recv = late_recv
            reader._stream(sock, cs.MultipartParser("frame"), b"")
            return reader.snap.seq > 0
        reader._stream(Sock(), cs.MultipartParser("frame"), b"")
        return reader.snap.seq > 0

    def test_late_data_is_neither_the_head_nor_a_frame(self):
        for where in ("head", "frame"):
            with self.subTest(where=where):
                self.assertFalse(self.run_case(where, late=True), "late data accepted")

    def test_on_time_data_is_accepted(self):
        for where in ("head", "frame"):
            with self.subTest(where=where):
                self.assertTrue(self.run_case(where, late=False))

    def test_the_ssl_buffer_path_holds_the_deadline_too(self):
        for where in ("head", "frame"):
            with self.subTest(where=where):
                self.assertFalse(self.run_case(where, late=True, ssl_pending=True), "buffered TLS data accepted late")
                self.assertTrue(self.run_case(where, late=False, ssl_pending=True))

    def test_a_request_write_completing_late_is_no_write_in_time(self):
        now = [0.0]

        class Sock:
            def send(self, data):
                now[0] = self.deadline + 0.01      # the write returns after the deadline
                return len(data)

        def writable(r, w, x, timeout):
            return r, w, []
        sock = Sock()
        sock.deadline = self.DEADLINE
        reader = cs.Reader(1, cs.SourceConfig("http://127.0.0.1:9", 10))
        with unittest.mock.patch.object(cs.time, "monotonic", lambda: now[0]), \
                unittest.mock.patch.object(cs.select, "select", writable):
            with self.assertRaises(cs._Deadline):
                reader._send_all(sock, b"GET / HTTP/1.0\r\n\r\n", self.DEADLINE)


class TestTheCv2Stops(unittest.TestCase):
    """Codex R553 MT-I79: a stop that arrives INSIDE a cv2 call starts no
    further cv2 work and publishes nothing — isOpened, the two set calls,
    retrieve, imencode — and never skips the release."""

    def run_until_stopped(self, stop_in):
        fake = FakeCv2()
        fake.stop_in = stop_in
        cfg = cs.SourceConfig("0", 10.0, resolution=(640, 480), cv2=fake)
        r = cs.Reader(1, cfg)
        fake.reader = r
        r.start()
        r.thread.join(3)
        self.assertFalse(r.thread.is_alive())
        return fake, r

    def test_a_stop_inside_each_cv2_call_ends_the_work_there(self):
        for call in ("isOpened", "set", "retrieve", "imencode"):
            with self.subTest(call=call):
                fake, r = self.run_until_stopped(call)
                k = fake.calls.index(call)
                self.assertEqual(fake.calls[k + 1:], ["release"], f"work after the stop in {call}: {fake.calls}")
                self.assertEqual(r.snap.seq, 0, "published after the stop")
                self.assertEqual(fake.open_caps, 0, "the capture was not released")

    def test_without_a_stop_the_same_calls_publish(self):
        fake = FakeCv2()
        r = cs.Reader(1, cs.SourceConfig("0", 10.0, resolution=(640, 480), cv2=fake))
        r.start()
        try:
            self.assertTrue(wait_until(lambda: r.snap.seq >= 1, 3))
            self.assertEqual(fake.calls[:6], ["open", "isOpened", "set", "set", "grab", "retrieve"])
        finally:
            r.stop()
            r.thread.join(3)


class TestTheCv2Reader(_Fast, unittest.TestCase):
    def test_it_encodes_at_most_one_frame_per_cap_period(self):
        fake = FakeCv2()
        r = self.reader("0", fps=10.0, cv2=fake)
        self.assertTrue(wait_until(lambda: fake.grabs >= 300, 10))
        t = time.monotonic()
        grabs0, enc0 = fake.grabs, fake.encodes
        self.assertTrue(wait_until(lambda: time.monotonic() - t >= 1.0, 2))
        grabs, enc = fake.grabs - grabs0, fake.encodes - enc0
        self.assertGreater(grabs, 50, "it does not grab continuously")
        self.assertLessEqual(enc, 11)
        self.assertGreaterEqual(enc, 8)
        self.assertEqual(r.snap.kind, cs.CV2)

    def test_a_stop_while_blocked_in_a_read_leaves_the_thread_until_the_device_answers(self):
        fake = FakeCv2()
        fake.grab_gate.clear()
        r = self.reader("0", cv2=fake)
        self.assertTrue(fake.in_grab.wait(3))
        r.stop()
        r.thread.join(0.5)
        self.assertTrue(r.thread.is_alive(), "a blocked cv2 read cannot be interrupted")
        fake.grab_gate.set()
        r.thread.join(3)
        self.assertFalse(r.thread.is_alive())
        self.assertEqual(fake.open_caps, 0, "the capture was not released after the stop")

    def test_a_stop_during_the_open_still_releases(self):
        fake = FakeCv2()
        steps = Steps(stop_at="cv2_read")
        r = self.reader("0", cv2=fake, hook=steps)
        r.thread.join(3)
        self.assertFalse(r.thread.is_alive())
        self.assertEqual(fake.open_caps, 0)
        self.assertIn("cv2_release", steps.names)

    def test_a_device_that_does_not_open_is_retried_with_back_off(self):
        fake = FakeCv2(opened=False)
        r = self.reader("0", cv2=fake)
        self.assertTrue(wait_until(lambda: fake.opens >= 2, 3))
        self.assertEqual(r.snap.state, cs.RECONNECTING)
        self.assertEqual(r.snap.reason, "open")
        self.assertEqual(fake.open_caps, 0)

    def test_no_opencv_for_a_device_index_is_final(self):
        r = self.reader("0", cv2=None)
        r.thread.join(3)
        self.assertEqual(r.snap.state, cs.NEEDS_OPENCV)


if __name__ == "__main__":
    unittest.main()
