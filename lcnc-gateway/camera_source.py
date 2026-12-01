"""The camera source layer (CAM, plan v1–v3, Codex R546–R550).

One reader thread per camera SLOT (the broker holds the slot): it opens the
source, keeps the NEWEST complete JPEG and reconnects on its own — the
viewers stay subscribed through an outage (the operator's camera bridge
loses power every day). Nothing here runs on the event loop or the default
executor, and nothing here imports the gateway, HAL or cv2.

Two readers share one lifecycle:

  MJPEG over HTTP (the operator's path): a RAW socket — never http.client,
      never makefile (Codex R546 MT546-01: a socket close does not end a
      buffered read). One `GET … HTTP/1.0` with Host, Basic auth from the
      URL's userinfo and `Connection: close`; a transfer coding is refused.
      Every socket call is non-blocking and waits in slices of at most
      RECV_SLICE_S under a MONOTONIC total deadline (MT546-02): the response
      head within HEAD_DEADLINE_S of the connect start (connect, TLS and the
      request write included), the next VALID complete JPEG within the frame
      timeout — partial bytes and dropped parts never move it. The parts are
      passed through BYTE-identical: no decode, no re-encode.
  cv2 (a device index, rtsp://, an http source that answers with a single
      image or video type): grabs continuously, retrieves and encodes at
      most one frame per cap period in its own thread; the BGR array never
      leaves it. A blocked cv2 call cannot be interrupted: the broker shows
      the slot `stuck` (plan v2 §1.2), never a second reader.

The stop (Reader.stop) only SIGNALS: it sets the Event and shuts the socket
down (a blocked select/recv returns at once); the reader thread closes its
own socket or releases its own capture. The stop is checked before EVERY
blocking step (DNS, connect, TLS, the request write, each recv, the cv2
open, read and release) — and never skips the cleanup of what was already
acquired (Codex R550). Every reader thread is a daemon: the process exit
never waits for a blocked read (R548).

Every report carries its generation: `Snap(gen, …, seq, …)` is rebound as
ONE tuple (atomic in CPython), so a frame and the state it belongs to are
always read together. A reconnect HIDES the last frame (jpeg None) until a
new valid frame arrives on the new connection (MT546-04).
"""
from __future__ import annotations

import base64
import errno
import re
import select
import socket
import ssl
import statistics
import threading
import time
from collections import deque
from typing import Any, Callable, NamedTuple, Optional
from urllib.parse import unquote, urlsplit

# ── Bounds (plan v2 §2) ──────────────────────────────────────────────────
RECV_SLICE_S = 0.25            # the longest single wait of any socket call
HEAD_DEADLINE_S = 5.0          # connect start → end of the response head
FRAME_TIMEOUT_START_S = 2.0    # D-CAM-1, the first frame of a reader
FRAME_TIMEOUT_MIN_S = 2.0
FRAME_TIMEOUT_MAX_S = 10.0     # the hard upper budget
GOOD_INTERVALS = 16            # the median of the last 16 good intervals
BACKOFF_START_S = 0.5
BACKOFF_MAX_S = 5.0
MAX_HEAD = 16 * 1024
MAX_HEAD_LINES = 100
MAX_PREAMBLE = 64 * 1024
MAX_PART_HEADER = 8 * 1024
MAX_PART_HEADER_LINES = 32
MAX_PART = 8 * 1024 * 1024
MAX_PADDING = 64               # transport padding after a delimiter
RECV_CHUNK = 64 * 1024
CV2_JPEG_QUALITY = 80

# ── States (the status names them) ───────────────────────────────────────
CONNECTING = "connecting"
STREAMING = "streaming"
RECONNECTING = "reconnecting"
STOPPED = "stopped"
NEEDS_OPENCV = "needs_opencv"   # final: a source only cv2 can read, without cv2

MJPEG = "mjpeg"
CV2 = "cv2"


class Snap(NamedTuple):
    """What the reader reports, rebound as one tuple."""
    gen: int
    state: str
    reason: Optional[str]
    seq: int                      # restarts per gen; compare (gen, seq)
    jpeg: Optional[bytes]         # None: no frame, or hidden after a loss
    t_frame: Optional[float]      # monotonic time the newest frame arrived
    kind: Optional[str]           # MJPEG | CV2 | None (not chosen yet)


class SourceConfig(NamedTuple):
    source: str
    fps_cap: float
    resolution: Optional[tuple[int, int]] = None
    cv2: Any = None                                   # the cv2 module or None
    resolver: Callable[..., Any] = socket.getaddrinfo


class FramingError(Exception):
    """The multipart framing is lost — the connection is dropped and the
    reader reconnects; there is no resynchronisation (plan v2 §2.3)."""


class _Deadline(Exception):
    pass


class _Stopped(Exception):
    pass


class _Eof(Exception):
    pass


# ── Source description without secrets (plan v2 §6.1) ────────────────────
def sanitize_source(source: str) -> str:
    """`scheme://host:port` — never the userinfo, the path or the query;
    a device index as `device:N`, anything unparsable as its scheme only."""
    s = (source or "").strip()
    if not s:
        return ""
    if s.isdigit():
        return f"device:{s}"
    try:
        p = urlsplit(s)
        host = p.hostname or ""
        port = p.port
    except ValueError:
        return "source:unparsable"
    if not p.scheme:
        return "source:local"
    if ":" in host:
        host = f"[{host}]"
    return f"{p.scheme}://{host}" + (f":{port}" if port else "")


def sanitize_error(exc: BaseException, source: str) -> str:
    """An exception for a trace: its class and errno, never its text (an
    exception may quote the full URL with its credentials)."""
    no = getattr(exc, "errno", None)
    name = type(exc).__name__
    if isinstance(no, int) and no in errno.errorcode:
        return f"{name}:{errno.errorcode[no]}"
    return name


def reader_kind_for(source: str) -> str:
    """'http' for an http(s) URL (probed first), else CV2."""
    s = (source or "").strip().lower()
    return "http" if s.startswith("http://") or s.startswith("https://") else CV2


# ── The multipart parser (pure, incremental) ─────────────────────────────
_TOKEN_CT = re.compile(r"^\s*([!#$%&'*+.^_`|~0-9A-Za-z-]+/[!#$%&'*+.^_`|~0-9A-Za-z-]+)\s*(;.*)?$")
_BCHARS = re.compile(r"^[0-9A-Za-z'()+_,\-./:=? ]{0,69}[0-9A-Za-z'()+_,\-./:=?]$")


def media_type(value: str) -> Optional[str]:
    m = _TOKEN_CT.match(value or "")
    return m.group(1).lower() if m else None


def boundary_of(content_type: str) -> Optional[str]:
    """The boundary of a `multipart/x-mixed-replace` value (RFC 2046:
    1–70 characters, quoted allowed), else None."""
    if media_type(content_type) != "multipart/x-mixed-replace":
        return None
    for param in content_type.split(";")[1:]:
        k, sep, v = param.partition("=")
        if sep and k.strip().lower() == "boundary":
            v = v.strip()
            if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
                v = v[1:-1]
            return v if _BCHARS.match(v) else None
    return None


class MultipartParser:
    """Feeds raw body bytes, returns each complete VALID JPEG part's bytes
    unchanged. Only a FULL MIME delimiter counts (`CRLF? "--" boundary`, then
    transport padding and CRLF, or `--` for the close) — a boundary token
    inside JPEG data is none, across chunk edges too. Any bound broken →
    FramingError (no resynchronisation)."""

    PREAMBLE, HEADERS, BODY_LEN, AFTER_BODY, BODY_SCAN, CLOSED = range(6)

    def __init__(self, boundary: str) -> None:
        self.dash = b"--" + boundary.encode("ascii")
        self.crlf_dash = b"\r\n" + self.dash
        self.state = self.PREAMBLE
        self.buf = bytearray()
        self.length = 0
        self.scan_from = 0
        self.parts = 0

    # A delimiter line's tail after `--boundary`: "--" (close) or padding +
    # CRLF. Returns ("close"|"line", end index) / ("wait", None) / ("no", None).
    def _tail(self, i: int) -> tuple[str, Optional[int]]:
        b = self.buf
        if len(b) < i + 2:
            # one byte: decide what can be decided already
            if len(b) == i + 1 and b[i] not in (0x2D, 0x20, 0x09, 0x0D):
                return "no", None
            return "wait", None
        if b[i] == 0x2D and b[i + 1] == 0x2D:
            return "close", i + 2
        j = i
        while j < len(b) and b[j] in (0x20, 0x09):
            j += 1
            if j - i > MAX_PADDING:
                return "no", None
        if len(b) < j + 2:
            if j < len(b) and b[j] != 0x0D:
                return "no", None
            return "wait", None
        if b[j] == 0x0D and b[j + 1] == 0x0A:
            return "line", j + 2
        return "no", None

    def feed(self, data: bytes) -> list[bytes]:
        if self.state == self.CLOSED:
            return []
        self.buf += data
        out: list[bytes] = []
        while True:
            step = self._step(out)
            if not step:
                return out

    def _step(self, out: list[bytes]) -> bool:
        b = self.buf
        st = self.state
        if st == self.PREAMBLE:
            # the buffer holds the whole preamble (bounded), so a delimiter at
            # index 0 is at the stream's start
            i = 0
            while True:
                k = b.find(self.dash, i)
                if k < 0 or k > MAX_PREAMBLE:
                    if len(b) > MAX_PREAMBLE + len(self.dash) + MAX_PADDING + 4 or k > MAX_PREAMBLE:
                        raise FramingError("preamble")
                    return False
                if k == 0 or (k >= 2 and b[k - 2:k] == b"\r\n"):
                    what, end = self._tail(k + len(self.dash))
                    if what == "wait":
                        return False
                    if what != "no":
                        assert end is not None
                        del b[:end]
                        self.state = self.CLOSED if what == "close" else self.HEADERS
                        return self.state != self.CLOSED
                i = k + 1
        if st == self.HEADERS:
            if b[:2] == b"\r\n":
                raise FramingError("part_type")          # no header at all: no Content-Type
            end = b.find(b"\r\n\r\n", 0, MAX_PART_HEADER + 4)
            if end < 0:
                if len(b) > MAX_PART_HEADER:
                    raise FramingError("part_header")
                return False
            block = bytes(b[:end])
            del b[:end + 4]
            self._headers(block)
            return True
        if st == self.BODY_LEN:
            if len(b) < self.length:
                return False
            body = bytes(b[:self.length])
            del b[:self.length]
            self._emit(body, out)
            self.state = self.AFTER_BODY
            return True
        if st == self.AFTER_BODY:
            # CRLF? "--" boundary, then padding + CRLF or "--"
            if not b:
                return False
            off = 0
            if b[0] == 0x0D:
                if len(b) < 2:
                    return False
                if b[1] != 0x0A:
                    raise FramingError("delimiter")
                off = 2
            need = off + len(self.dash)
            have = bytes(b[off:need])
            if have != self.dash[:len(have)]:
                raise FramingError("delimiter")
            if len(b) < need:
                return False
            what, end = self._tail(need)
            if what == "wait":
                return False
            if what == "no":
                raise FramingError("delimiter")
            assert end is not None
            del b[:end]
            self.state = self.CLOSED if what == "close" else self.HEADERS
            return self.state != self.CLOSED
        if st == self.BODY_SCAN:
            i = self.scan_from
            while True:
                k = b.find(self.crlf_dash, i)
                if k < 0:
                    self.scan_from = max(0, len(b) - len(self.crlf_dash) + 1)
                    if len(b) > MAX_PART + len(self.crlf_dash) + MAX_PADDING + 2:
                        raise FramingError("part_size")
                    return False
                if k > MAX_PART:
                    raise FramingError("part_size")
                what, end = self._tail(k + len(self.crlf_dash))
                if what == "wait":
                    self.scan_from = k
                    return False
                if what == "no":
                    i = k + 1
                    continue
                assert end is not None
                body = bytes(b[:k])
                del b[:end]
                self.scan_from = 0
                self._emit(body, out)
                self.state = self.CLOSED if what == "close" else self.HEADERS
                return self.state != self.CLOSED
        return False

    def _headers(self, block: bytes) -> None:
        lines = block.split(b"\r\n")
        if len(lines) > MAX_PART_HEADER_LINES:
            raise FramingError("part_header")
        ctype: list[str] = []
        clen: list[str] = []
        for raw in lines:
            if raw[:1] in (b" ", b"\t"):
                raise FramingError("part_header")         # obsolete line folding
            name, sep, value = raw.partition(b":")
            if not sep or not name.strip():
                raise FramingError("part_header")
            n = name.strip().lower()
            v = value.decode("latin-1").strip()
            if n == b"content-type":
                ctype.append(v)
            elif n == b"content-length":
                clen.append(v)
        if len(ctype) != 1 or media_type(ctype[0]) != "image/jpeg":
            raise FramingError("part_type")
        if len(clen) > 1:
            raise FramingError("length")
        if clen:
            v = clen[0]
            if not re.fullmatch(r"[0-9]{1,10}", v):          # digits only, no sign
                raise FramingError("length")
            n = int(v)
            if n > MAX_PART:
                raise FramingError("length")
            self.length = n
            self.state = self.BODY_LEN
        else:
            self.scan_from = 0
            self.state = self.BODY_SCAN

    def _emit(self, body: bytes, out: list[bytes]) -> None:
        if len(body) < 4 or body[:2] != b"\xff\xd8" or body[-2:] != b"\xff\xd9":
            raise FramingError("jpeg")
        self.parts += 1
        out.append(body)


def parse_head(head: bytes) -> tuple[int, dict[str, list[str]]]:
    """The response head (status line + headers, without the final CRLFCRLF):
    the status and the headers by lower-case name. FramingError on a head
    the bounds refuse."""
    lines = head.split(b"\r\n")
    if len(lines) > MAX_HEAD_LINES:
        raise FramingError("head")
    m = re.match(rb"^HTTP/1\.[01] ([0-9]{3})(?: .*)?$", lines[0])
    if not m:
        raise FramingError("status_line")
    headers: dict[str, list[str]] = {}
    for raw in lines[1:]:
        if raw[:1] in (b" ", b"\t"):
            raise FramingError("head")
        name, sep, value = raw.partition(b":")
        if not sep or not name.strip():
            raise FramingError("head")
        headers.setdefault(name.strip().decode("latin-1").lower(), []).append(value.decode("latin-1").strip())
    return int(m.group(1)), headers


def frame_timeout(intervals: "deque[float]") -> float:
    """clamp(4 × median of the good intervals, 2 s, 10 s); 2 s without one."""
    if not intervals:
        return FRAME_TIMEOUT_START_S
    return min(FRAME_TIMEOUT_MAX_S, max(FRAME_TIMEOUT_MIN_S, 4.0 * statistics.median(intervals)))


def backoff_schedule(n: int) -> list[float]:
    """The first n waits of the back-off (0.5 s doubling to 5 s)."""
    out, b = [], BACKOFF_START_S
    for _ in range(n):
        out.append(b)
        b = min(BACKOFF_MAX_S, b * 2)
    return out


# ── The reader ───────────────────────────────────────────────────────────
class Reader:
    """One reader thread. Built and started by the broker's slot; read by
    the loop through `snap` only; stopped through `stop()` only."""

    def __init__(self, gen: int, cfg: SourceConfig, *,
                 trace: Optional[Callable[..., None]] = None,
                 hook: Optional[Callable[[str], None]] = None) -> None:
        self.gen = gen
        self.cfg = cfg
        self._trace = trace or (lambda *a, **k: None)
        self._hook = hook
        self.stop_event = threading.Event()
        self.snap = Snap(gen, CONNECTING, None, 0, None, None, None)
        self._sock_lock = threading.Lock()   # guards ONLY the published socket handle
        self._sock: Optional[socket.socket] = None
        self._kind: Optional[str] = None
        self._intervals: deque[float] = deque(maxlen=GOOD_INTERVALS)
        self._lost: Optional[str] = None     # the reason of the current outage (edge trace)
        self._attempts = 0
        self.thread = threading.Thread(target=self._run, name=f"camera-reader-{gen}", daemon=True)

    # ── the loop's side ──
    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        """Non-blocking, any thread: the Event, then a shutdown of the
        published socket (a blocked select/recv returns at once). Never a
        close, a join or a release."""
        self.stop_event.set()
        with self._sock_lock:
            s = self._sock
            if s is not None:
                try:
                    socket.socket.shutdown(s, socket.SHUT_RDWR)   # the plain socket's: an SSL object stays the reader's
                except OSError:
                    pass

    @property
    def stopping(self) -> bool:
        return self.stop_event.is_set()

    # ── the thread ──
    def _set(self, state: str, reason: Optional[str] = None, *, hide: bool = False) -> None:
        s = self.snap
        self.snap = Snap(self.gen, state, reason, s.seq, None if hide else s.jpeg, s.t_frame, self._kind)

    def _publish(self, jpeg: bytes) -> None:
        s = self.snap
        self.snap = Snap(self.gen, STREAMING, None, s.seq + 1, jpeg, time.monotonic(), self._kind)

    def _step(self, name: str) -> None:
        """Before every blocking step: the test seam, then the stop check."""
        if self._hook is not None:
            self._hook(name)
        if self.stop_event.is_set():
            raise _Stopped()

    def _run(self) -> None:
        try:
            if reader_kind_for(self.cfg.source) == "http":
                self._http_main()
            else:
                self._cv2_main(self.cfg.source)
        except _Stopped:
            pass
        except BaseException as e:   # a bug: never a silent thread death
            self._trace("camera.reader_crash", level="error", gen=self.gen,
                        source=sanitize_source(self.cfg.source), exc=sanitize_error(e, self.cfg.source))
        finally:
            self._drop_socket()
            final = self.snap.state == NEEDS_OPENCV
            self.snap = Snap(self.gen, NEEDS_OPENCV if final else STOPPED, self.snap.reason if final else None,
                             self.snap.seq, None, self.snap.t_frame, self._kind)

    def _fail(self, reason: str, had_frame: bool) -> None:
        """A connection ended: hide the frame, edge-trace the reason."""
        self._set(RECONNECTING, reason, hide=True)
        self._attempts += 1
        if had_frame or self._lost != reason:
            self._trace("camera.source_lost", gen=self.gen, kind=self._kind, reason=reason,
                        source=sanitize_source(self.cfg.source))
            self._lost = reason

    def _back(self) -> None:
        if self._lost is not None:
            self._trace("camera.source_back", gen=self.gen, kind=self._kind, attempts=self._attempts,
                        source=sanitize_source(self.cfg.source))
        self._lost = None
        self._attempts = 0

    def _wait(self, seconds: float) -> None:
        if self.stop_event.wait(seconds):
            raise _Stopped()

    # ── HTTP ──
    def _http_main(self) -> None:
        backoff = BACKOFF_START_S
        while True:
            self._step("session")
            try:
                outcome, had_frame = self._http_session()
            finally:
                self._drop_socket()
            if outcome == "handover":
                self._trace("camera.reader", gen=self.gen, kind=CV2, reason="single image type",
                            source=sanitize_source(self.cfg.source))
                self._kind = CV2
                self._cv2_main(self.cfg.source)
                return
            if had_frame:
                backoff = BACKOFF_START_S
            self._fail(outcome, had_frame)
            self._wait(backoff)
            backoff = min(BACKOFF_MAX_S, backoff * 2)

    def _publish_sock(self, s: Optional[socket.socket]) -> None:
        with self._sock_lock:
            self._sock = s
        if s is not None and self.stop_event.is_set():
            # a stop that arrived while the socket was made: shut it down
            # ourselves and never enter the next step
            try:
                socket.socket.shutdown(s, socket.SHUT_RDWR)
            except OSError:
                pass
            raise _Stopped()

    def _drop_socket(self) -> None:
        with self._sock_lock:
            s, self._sock = self._sock, None
        if s is not None:
            try:
                socket.socket.shutdown(s, socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass

    def _remaining(self, deadline: float) -> float:
        r = deadline - time.monotonic()
        if r <= 0:
            raise _Deadline()
        return min(RECV_SLICE_S, r)

    @staticmethod
    def _in_time(deadline: float) -> None:
        """AFTER a step returned: a result that came back past the absolute
        deadline is not accepted (Codex R553 MT-I78: a reader descheduled
        past it whose select then said readable)."""
        if time.monotonic() > deadline:
            raise _Deadline()

    def _http_session(self) -> tuple[str, bool]:
        """One connection: ("handover", False) for a single image type, else
        the reason it ended and whether it delivered a valid frame."""
        src = self.cfg.source.strip()
        try:
            p = urlsplit(src)
            host = p.hostname
            port = p.port or (443 if p.scheme.lower() == "https" else 80)
        except ValueError:
            return "url", False
        if not host:
            return "url", False
        t0 = time.monotonic()
        head_deadline = t0 + HEAD_DEADLINE_S
        try:
            self._step("dns")
            infos = self.cfg.resolver(host, port, 0, socket.SOCK_STREAM)
            self._step("dns_done")
        except _Stopped:
            raise
        except OSError as e:
            return f"dns:{sanitize_error(e, src)}", False
        sock: Optional[socket.socket] = None
        last_err = "refused"
        for af, st, proto, _cn, addr in infos:
            self._step("connect")
            s = socket.socket(af, st, proto)
            s.setblocking(False)
            self._publish_sock(s)
            try:
                rc = s.connect_ex(addr)
                if rc not in (0, errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY):
                    last_err = f"connect:{errno.errorcode.get(rc, rc)}"
                    self._drop_socket()
                    continue
                while rc != 0:
                    self._step("connect_wait")
                    _r, w, _x = select.select([], [s], [], self._remaining(head_deadline))
                    if w:
                        rc = s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                        if rc:
                            break
                if rc:
                    last_err = f"connect:{errno.errorcode.get(rc, rc)}"
                    self._drop_socket()
                    continue
                sock = s
                break
            except _Deadline:
                return "head_deadline", False
        if sock is None:
            return last_err, False
        try:
            if p.scheme.lower() == "https":
                sock = self._tls(sock, host, head_deadline)
            self._send_all(sock, self._request(p, host, port), head_deadline)
            head, rest = self._read_head(sock, head_deadline)
        except _Deadline:
            return "head_deadline", False
        except _Eof:
            return "eof_head", False
        except FramingError as e:
            return str(e), False
        except ssl.SSLError as e:
            return f"tls:{sanitize_error(e, src)}", False
        except OSError as e:
            if self.stop_event.is_set():
                raise _Stopped()
            return f"io:{sanitize_error(e, src)}", False
        try:
            status, headers = parse_head(head)
        except FramingError as e:
            return str(e), False
        if status != 200:
            return f"status:{status}", False
        if "transfer-encoding" in headers:
            return "framing", False
        ctypes = headers.get("content-type", [])
        if len(ctypes) != 1:
            return "content_type", False
        mtype = media_type(ctypes[0])
        boundary = boundary_of(ctypes[0])
        if boundary is None:
            if mtype is not None and (mtype.startswith("image/") or mtype.startswith("video/")):
                return "handover", False
            return "content_type", False
        if self._kind != MJPEG:
            self._kind = MJPEG
            self._trace("camera.reader", gen=self.gen, kind=MJPEG, reason="multipart",
                        source=sanitize_source(src))
        return self._stream(sock, MultipartParser(boundary), rest)

    def _request(self, p: Any, host: str, port: int) -> bytes:
        path = p.path or "/"
        if p.query:
            path += "?" + p.query
        default = 443 if p.scheme.lower() == "https" else 80
        h = f"[{host}]" if ":" in host else host
        if port != default:
            h += f":{port}"
        lines = [f"GET {path} HTTP/1.0", f"Host: {h}", "Accept: multipart/x-mixed-replace, image/*",
                 "Connection: close", "User-Agent: lcnc-suite-camera"]
        if p.username is not None:
            cred = f"{unquote(p.username)}:{unquote(p.password or '')}".encode("utf-8")
            lines.append("Authorization: Basic " + base64.b64encode(cred).decode("ascii"))
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")

    def _tls(self, s: socket.socket, host: str, deadline: float) -> socket.socket:
        # No verification, like the FFmpeg path this replaces (tls_verify 0):
        # a camera bridge's certificate is self-signed as a rule.
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with self._sock_lock:   # the swap: wrap_socket moves the descriptor, no I/O
            ss = ctx.wrap_socket(s, server_hostname=host, do_handshake_on_connect=False)
            self._sock = ss
        ss.setblocking(False)
        if self.stop_event.is_set():
            raise _Stopped()
        while True:
            self._step("tls")
            self._remaining(deadline)
            try:
                ss.do_handshake()
                self._in_time(deadline)
                return ss
            except ssl.SSLWantReadError:
                select.select([ss], [], [], self._remaining(deadline))
            except ssl.SSLWantWriteError:
                select.select([], [ss], [], self._remaining(deadline))

    def _send_all(self, s: socket.socket, data: bytes, deadline: float) -> None:
        view = memoryview(data)
        while view:
            self._step("write")
            _r, w, _x = select.select([], [s], [], self._remaining(deadline))
            if not w:
                continue
            try:
                n = s.send(view)
            except (BlockingIOError, ssl.SSLWantWriteError, ssl.SSLWantReadError):
                continue
            view = view[n:]
        self._in_time(deadline)

    def _recv(self, s: socket.socket, deadline: float) -> bytes:
        """The next bytes, within the ABSOLUTE deadline: checked before every
        wait — the TLS buffer path too, which needs no select — and again
        after the receive (MT-I78): late bytes are never returned."""
        while True:
            self._step("recv")
            slice_s = self._remaining(deadline)
            pending = s.pending() if isinstance(s, ssl.SSLSocket) else 0
            if not pending:
                r, _w, _x = select.select([s], [], [], slice_s)
                if not r:
                    continue
            if self.stop_event.is_set():
                raise _Stopped()
            try:
                data = s.recv(RECV_CHUNK)
            except (BlockingIOError, ssl.SSLWantReadError, ssl.SSLWantWriteError):
                continue
            if not data:
                if self.stop_event.is_set():
                    raise _Stopped()
                self._in_time(deadline)
                raise _Eof()
            self._in_time(deadline)
            return data

    def _read_head(self, s: socket.socket, deadline: float) -> tuple[bytes, bytes]:
        buf = bytearray()
        while True:
            end = buf.find(b"\r\n\r\n")
            if end >= 0:
                if end > MAX_HEAD:
                    raise FramingError("head")
                return bytes(buf[:end]), bytes(buf[end + 4:])
            if len(buf) > MAX_HEAD:
                raise FramingError("head")
            if buf.count(b"\r\n") > MAX_HEAD_LINES:
                raise FramingError("head")
            buf += self._recv(s, deadline)

    def _stream(self, s: socket.socket, parser: MultipartParser, rest: bytes) -> tuple[str, bool]:
        had_frame = False
        last_good: Optional[float] = None
        deadline = time.monotonic() + frame_timeout(self._intervals)
        data = rest
        try:
            while True:
                if data:
                    frames = parser.feed(data)
                    if frames:
                        now = time.monotonic()
                        if last_good is not None:
                            self._intervals.append(now - last_good)   # same connection only
                        last_good = now
                        if not had_frame:
                            had_frame = True
                            self._back()
                        self._publish(frames[-1])   # the newest of this read
                        deadline = now + frame_timeout(self._intervals)
                    if parser.state == parser.CLOSED:
                        return "closed", had_frame
                data = self._recv(s, deadline)
        except _Deadline:
            return "frame_deadline", had_frame
        except _Eof:
            return "eof", had_frame
        except FramingError as e:
            return str(e), had_frame
        except ssl.SSLError as e:
            return f"tls:{sanitize_error(e, self.cfg.source)}", had_frame
        except OSError as e:
            if self.stop_event.is_set():
                raise _Stopped()
            return f"io:{sanitize_error(e, self.cfg.source)}", had_frame

    # ── cv2 ──
    def _cv2_main(self, source: str) -> None:
        cv2 = self.cfg.cv2
        self._kind = CV2
        if cv2 is None:
            self._set(NEEDS_OPENCV, "no OpenCV", hide=True)
            self._trace("camera.reader", gen=self.gen, kind=CV2, reason="needs OpenCV",
                        source=sanitize_source(source))
            return
        try:
            src: Any = int(source.strip())
        except ValueError:
            src = source.strip()
        if reader_kind_for(source) != "http":
            self._trace("camera.reader", gen=self.gen, kind=CV2, reason="not http",
                        source=sanitize_source(source))
        period = 1.0 / max(0.1, float(self.cfg.fps_cap))
        backoff = BACKOFF_START_S
        while True:
            cap = None
            had_frame = False
            try:
                self._step("cv2_open")
                cap = cv2.VideoCapture(src)
                self._step("cv2_isopened")
                if not cap.isOpened():
                    reason = "open"
                else:
                    if self.cfg.resolution and isinstance(src, int):
                        self._step("cv2_set")
                        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.cfg.resolution[0])
                        self._step("cv2_set")
                        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.cfg.resolution[1])
                    reason = self._cv2_read(cv2, cap, period)
                    had_frame = reason.startswith("+")
                    reason = reason.lstrip("+")
            finally:
                if cap is not None:
                    # cleanup is never skipped by a stop (Codex R550)
                    if self._hook is not None:
                        self._hook("cv2_release")
                    try:
                        cap.release()
                    except Exception:   # noqa: BLE001 — a release failure ends nothing more
                        pass
            if had_frame:
                backoff = BACKOFF_START_S
            self._fail(reason, had_frame)
            self._wait(backoff)
            backoff = min(BACKOFF_MAX_S, backoff * 2)

    def _cv2_read(self, cv2: Any, cap: Any, period: float) -> str:
        had = False
        last_enc = 0.0
        while True:
            # a step — the stop checked — before EVERY cv2 call and before the
            # publication (Codex R553 MT-I79): a stop inside one call starts
            # no further work; the release runs in the caller's finally
            self._step("cv2_read")
            ok = cap.grab()
            self._step("cv2_grabbed")
            if not ok:
                return ("+" if had else "") + "read"
            now = time.monotonic()
            if now - last_enc < period:
                continue
            ok, frame = cap.retrieve()
            self._step("cv2_encode")
            if not ok:
                return ("+" if had else "") + "read"
            ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, CV2_JPEG_QUALITY])
            del frame                                   # the BGR array never leaves this thread
            self._step("cv2_publish")
            if not ok:
                return ("+" if had else "") + "encode"
            last_enc = now
            if not had:
                had = True
                self._back()
            self._publish(buf.tobytes())


def start_reader(gen: int, cfg: SourceConfig, *, trace: Optional[Callable[..., None]] = None,
                 hook: Optional[Callable[[str], None]] = None) -> Reader:
    r = Reader(gen, cfg, trace=trace, hook=hook)
    r.start()
    return r
