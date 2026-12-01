"""Test fixtures for the camera source layer (CAM): a REAL local multipart
server on raw sockets (loopback, an ephemeral port) whose every connection
runs a scripted handler, structural JPEGs with an id inside, and a bounded
wait on a condition — never a fixed sleep as the synchronisation."""
from __future__ import annotations

import socket
import struct
import threading
import time
from typing import Callable, Optional


def jpeg(i: int, filler: bytes = b"") -> bytes:
    """A structural JPEG (SOI … EOI) that carries its id."""
    return b"\xff\xd8" + f"<frame {i:06d}>".encode() + filler + b"\xff\xd9"


def jpeg_id(data: bytes) -> int:
    k = data.index(b"<frame ")
    return int(data[k + 7:k + 13])


def part(body: bytes, *, length: bool = True, ctype: bytes = b"image/jpeg", boundary: bytes = b"frame") -> bytes:
    head = b"--" + boundary + b"\r\nContent-Type: " + ctype + b"\r\n"
    if length:
        head += b"Content-Length: " + str(len(body)).encode() + b"\r\n"
    return head + b"\r\n" + body + b"\r\n"


def head(status: int = 200, ctype: bytes = b"multipart/x-mixed-replace; boundary=frame",
         extra: bytes = b"") -> bytes:
    return (b"HTTP/1.0 " + str(status).encode() + b" X\r\nContent-Type: " + ctype + b"\r\n" + extra + b"\r\n")


def wait_until(pred: Callable[[], bool], timeout: float, step: float = 0.01) -> bool:
    """Wait for a condition (polled), bounded."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(step)
    return pred()


class MjpegServer:
    """Accepts on 127.0.0.1; each connection runs `handler(conn, n, srv)` in
    its own daemon thread. `requests` holds each connection's request head."""

    def __init__(self, handler: Callable[[socket.socket, int, "MjpegServer"], None],
                 port: int = 0, backlog: int = 8, accept: bool = True) -> None:
        self.handler = handler
        self.lsock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.lsock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.lsock.bind(("127.0.0.1", port))
        self.lsock.listen(backlog)
        self.port = self.lsock.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}/stream"
        self.closing = threading.Event()
        self.lock = threading.Lock()
        self.conns: list[socket.socket] = []
        self.requests: list[bytes] = []
        self.accepted = 0
        self.ended = 0          # connections whose handler returned or whose peer closed
        self.max_concurrent = 0
        self.sent: list[tuple[int, float]] = []   # (frame id, monotonic send time)
        self._thread: Optional[threading.Thread] = None
        if accept:
            self._thread = threading.Thread(target=self._accept, daemon=True)
            self._thread.start()

    def _accept(self) -> None:
        while not self.closing.is_set():
            try:
                c, _ = self.lsock.accept()
            except OSError:
                return
            with self.lock:
                self.accepted += 1
                n = self.accepted
                self.conns.append(c)
                self.max_concurrent = max(self.max_concurrent, self.accepted - self.ended)
            threading.Thread(target=self._run, args=(c, n), daemon=True).start()

    def _run(self, c: socket.socket, n: int) -> None:
        try:
            self.handler(c, n, self)
        except OSError:
            pass
        finally:
            with self.lock:
                self.ended += 1

    def read_request(self, c: socket.socket, timeout: float = 5.0) -> bytes:
        c.settimeout(timeout)
        buf = b""
        while b"\r\n\r\n" not in buf:
            b = c.recv(4096)
            if not b:
                break
            buf += b
        with self.lock:
            self.requests.append(buf)
        return buf

    def send_frame(self, c: socket.socket, i: int, *, length: bool = True, filler: bytes = b"") -> None:
        c.sendall(part(jpeg(i, filler), length=length))
        with self.lock:
            self.sent.append((i, time.monotonic()))

    def wait_closed(self, c: socket.socket, timeout: float = 30.0) -> bool:
        """Block until the peer closes or the server stops (a held connection)."""
        c.settimeout(0.05)
        end = time.monotonic() + timeout
        while time.monotonic() < end and not self.closing.is_set():
            try:
                if c.recv(4096) == b"":
                    return True
            except socket.timeout:
                continue
            except OSError:
                return True
        return False

    @staticmethod
    def rst(c: socket.socket) -> None:
        c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        c.close()

    def close(self) -> None:
        self.closing.set()
        try:
            self.lsock.close()
        except OSError:
            pass
        with self.lock:
            conns = list(self.conns)
        for c in conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                c.close()
            except OSError:
                pass


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Steps:
    """A reader hook that records each blocking step and can stop the reader
    right BEFORE a named one."""

    def __init__(self, stop_at: Optional[str] = None) -> None:
        self.names: list[str] = []
        self.stop_at = stop_at
        self.reader = None
        self.hit = threading.Event()

    def __call__(self, name: str) -> None:
        self.names.append(name)
        if name == self.stop_at and self.reader is not None and not self.hit.is_set():
            self.hit.set()
            self.reader.stop()


class FakeFrame:
    pass


class FakeBuf:
    def __init__(self, data: bytes) -> None:
        self.data = data

    def tobytes(self) -> bytes:
        return self.data


class FakeCv2:
    """A cv2 stand-in: VideoCapture objects whose grab / release can be held
    blocked by Events (a device that hangs), counted."""
    CAP_PROP_FRAME_WIDTH = 3
    CAP_PROP_FRAME_HEIGHT = 4
    IMWRITE_JPEG_QUALITY = 1

    def __init__(self, opened: bool = True) -> None:
        self.opened = opened
        self.grab_gate = threading.Event()
        self.grab_gate.set()
        self.release_gate = threading.Event()
        self.release_gate.set()
        self.in_grab = threading.Event()
        self.in_release = threading.Event()
        self.lock = threading.Lock()
        self.open_caps = 0
        self.max_open = 0
        self.opens = 0
        self.grabs = 0
        self.encodes = 0
        self.calls: list[str] = []
        self.stop_in: Optional[str] = None     # the reader is stopped INSIDE this call
        self.reader = None
        self.open_threads: list[int] = []
        fake = self

        class VideoCapture:
            def __init__(self, src) -> None:
                self.src = src
                fake.open_threads.append(threading.get_ident())
                fake._call("open")
                with fake.lock:
                    fake.opens += 1
                    fake.open_caps += 1
                    fake.max_open = max(fake.max_open, fake.open_caps)

            def isOpened(self) -> bool:
                fake._call("isOpened")
                return fake.opened

            def set(self, *_a) -> bool:
                fake._call("set")
                return True

            def grab(self) -> bool:
                fake._call("grab")
                fake.in_grab.set()
                fake.grab_gate.wait()
                with fake.lock:
                    fake.grabs += 1
                time.sleep(0.001)
                return True

            def retrieve(self):
                fake._call("retrieve")
                return True, FakeFrame()

            def release(self) -> None:
                fake.calls.append("release")
                fake.in_release.set()
                fake.release_gate.wait()
                with fake.lock:
                    fake.open_caps -= 1

        self.VideoCapture = VideoCapture

    def _call(self, name: str) -> None:
        self.calls.append(name)
        if self.stop_in == name and self.reader is not None:
            self.reader.stop()

    def imencode(self, _ext, _frame, _params):
        self._call("imencode")
        with self.lock:
            self.encodes += 1
            n = self.encodes
        return True, FakeBuf(jpeg(n))


class FakeReader:
    """A reader stand-in for broker tests: a real daemon thread that lives
    until it is stopped AND its `hold` Event is set (a reader blocked in a
    dead source keeps `hold` clear); the test publishes frames and states
    into its snap the way the real reader does (one tuple rebind)."""

    def __init__(self, gen, cfg, trace=None, hook=None, *, factory=None) -> None:
        import camera_source as cs
        self.cs = cs
        self.gen = gen
        self.cfg = cfg
        self.snap = cs.Snap(gen, cs.CONNECTING, None, 0, None, None, None)
        self.stop_event = threading.Event()
        self._end = threading.Event()
        self.hold = threading.Event()
        self.hold.set()
        self.stops = 0
        self.factory = factory
        self.thread = threading.Thread(target=self._run, name=f"camera-reader-{gen}", daemon=True)

    def _run(self) -> None:
        self._end.wait()
        self.hold.wait()
        if self.factory is not None:
            self.factory.on_end(self)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stops += 1
        self.stop_event.set()
        self._end.set()

    def end_on_its_own(self) -> None:
        """The thread ends without a stop (a final state, a crash)."""
        self._end.set()

    @property
    def stopping(self) -> bool:
        return self.stop_event.is_set()

    def publish(self, data: bytes, kind: str = "mjpeg") -> None:
        s = self.snap
        self.snap = self.cs.Snap(self.gen, self.cs.STREAMING, None, s.seq + 1, data, time.monotonic(), kind)

    def lose(self, reason: str = "eof") -> None:
        s = self.snap
        self.snap = self.cs.Snap(self.gen, self.cs.RECONNECTING, reason, s.seq, None, s.t_frame, s.kind)

    def final(self, state: str) -> None:
        s = self.snap
        self.snap = self.cs.Snap(self.gen, state, "final", s.seq, None, s.t_frame, s.kind)


class ReaderFactory:
    """start_reader for the broker: makes FakeReaders, counts them and the
    live ones, and can hold every new reader's end (`hold_next`)."""

    def __init__(self) -> None:
        self.readers: list[FakeReader] = []
        self.lock = threading.Lock()
        self.live = 0
        self.max_live = 0
        self.hold_next = False
        self.on_start: Optional[Callable[[FakeReader], None]] = None

    def __call__(self, gen, cfg, trace=None, hook=None) -> FakeReader:
        r = FakeReader(gen, cfg, trace, hook, factory=self)
        if self.hold_next:
            r.hold.clear()
        with self.lock:
            self.readers.append(r)
            self.live += 1
            self.max_live = max(self.max_live, self.live)
        r.start()
        if self.on_start is not None:
            self.on_start(r)
        return r

    def on_end(self, r: FakeReader) -> None:
        with self.lock:
            self.live -= 1

    @property
    def last(self) -> FakeReader:
        return self.readers[-1]

    @property
    def stops(self) -> int:
        return sum(r.stops for r in self.readers)


def config(source: str = "http://127.0.0.1:9/stream", fps: float = 50.0, cv2=None):
    import camera_source as cs
    return lambda: cs.SourceConfig(source=source, fps_cap=fps, cv2=cv2)


class AsgiCall:
    """Drives one ASGI response the way a server does: `receive` gives the
    request, then blocks until `disconnect()`; every sent message lands in
    `sent`; a body send can be held (`hold_body`) like a full transport."""

    def __init__(self) -> None:
        import asyncio
        self.asyncio = asyncio
        self.sent: list[dict] = []
        self.got = asyncio.Event()
        self.disc = asyncio.Event()
        self.gate = asyncio.Event()
        self.gate.set()
        self.hold_start = False
        self.in_send = asyncio.Event()
        self._requested = False
        self.task = None
        self.send_tasks: list = []
        self.cancel_delay = 0.0

    async def receive(self) -> dict:
        if not self._requested:
            self._requested = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await self.disc.wait()
        return {"type": "http.disconnect"}

    async def send(self, message: dict) -> None:
        self.send_tasks.append(self.asyncio.current_task())   # every send, by reference
        if message["type"] == "http.response.body" or self.hold_start:
            self.in_send.set()
            try:
                await self.gate.wait()
            except self.asyncio.CancelledError:
                if self.cancel_delay:                 # a transport slow to give up
                    await self.asyncio.sleep(self.cancel_delay)
                raise
        self.sent.append(message)
        self.got.set()

    def start(self, response, scope: Optional[dict] = None):
        scope = scope or {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
                          "method": "GET", "path": "/camera/stream", "headers": []}
        self.task = self.asyncio.ensure_future(response(scope, self.receive, self.send))
        return self.task

    def bodies(self) -> list[bytes]:
        return [m.get("body", b"") for m in self.sent if m["type"] == "http.response.body"]

    def frames(self) -> list[bytes]:
        return [b for b in self.bodies() if b]

    def status(self) -> Optional[int]:
        for m in self.sent:
            if m["type"] == "http.response.start":
                return m["status"]
        return None

    def completed(self) -> bool:
        return any(m["type"] == "http.response.body" and not m.get("more_body", False) for m in self.sent)

    async def wait_frames(self, n: int, timeout: float = 3.0) -> bool:
        end = self.asyncio.get_event_loop().time() + timeout
        while len(self.frames()) < n:
            if self.asyncio.get_event_loop().time() > end:
                return False
            self.got.clear()
            try:
                await self.asyncio.wait_for(self.got.wait(), 0.05)
            except self.asyncio.TimeoutError:
                pass
        return True
