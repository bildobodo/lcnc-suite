#!/usr/bin/env python3
"""The ONLY reader of LinuxCNC's error channel (F-FLOOD, plans v1–v5,
Codex R528–R532).

Loaded by the HAL file like the other helpers:
    loadusr -Wn webui-errreader err_reader.py

Why a process of its own: the binding's command send (`emcSendCommand`)
waits for task's echo with the GIL held; task, issuing a burst of operator
messages, waits for room in the error channel — which a reader inside the
gateway cannot make while the GIL is held. Measured at dbd14cab: a burst of
30+ messages froze the gateway 5 s and latched the E-Stop. A separate
process keeps draining whatever the gateway does.

The rules (each one a contract point):
- **The drain never waits** (MT528-01): the loop's only system calls are the
  NML poll, non-blocking socket I/O and `select`; every buffer is bounded and
  a frame that does not fit is dropped and recorded (err_core).
- **No file write on the drain path** (R529/R530): trace lines go through a
  bounded hand-off (a deque, dropped and counted when full) to a writer
  thread that does all file I/O; fd 1/2 are an O_NONBLOCK pipe read by that
  thread into its OWN sink file (never back to fd 1/2).
- **Exclusive ownership** (MT528-03 B): an flock on a lock file of a stable
  inode per LinuxCNC instance, taken BEFORE `error_channel()` opens, held over
  all NML access, the fd O_CLOEXEC, no child processes, the file never
  replaced or unlinked while held. A second reader exits without reading.
- **No automatic restart**: HAL starts it, LinuxCNC's cleanup ends it; a dead
  reader leaves the gateway locked until LinuxCNC restarts.
- The gateway is admitted by its hello naming THIS instance (session_bind);
  observers (MT528-05: the native drivers) get a read-only copy on a second
  socket and never slow the drain.
"""
from __future__ import annotations

import collections
import fcntl
import json
import os
import secrets
import select
import signal
import socket
import sys
import threading
import time
from typing import Any, Deque, List, Optional, Tuple

COMP_NAME = "webui-errreader"
SOCK_PATH = os.environ.get("WEBUI_ERRREADER_SOCK", "/tmp/webui-errreader.sock")
OBS_SOCK_PATH = os.environ.get("WEBUI_ERRREADER_OBS_SOCK", "/tmp/webui-errreader-obs.sock")
LOCK_DIR = os.environ.get("WEBUI_ERRREADER_LOCK_DIR", "/tmp")
LOG_MAX = 4096                 # trace entries held for the writer thread
SELECT_IDLE = 0.010            # the wait when NML was empty
SELECT_BUSY = 0.002            # the wait when NML had messages
MAX_OBSERVERS = 8
CLIENT_BUF_MAX = 16 * 1024     # requests held unread: past it the socket is not read (backpressure)
CHECK_EVERY = 0.5              # the instance's end and the lock path are looked at this often
INSTANCE_WAIT = 10.0           # at start: how long linuxcncsvr may take to appear
#: a TEST knob for the natives' small-cap case (plan v2 §1 case 3, E = 16):
#: the gateway stream's entry bound; unset = err_core.MAX_ENTRIES
MAX_ENTRIES_ENV = "WEBUI_ERRREADER_MAX_ENTRIES"


# ── logging off the drain path ──────────────────────────────────────────────

class LogHandoff:
    """The drain's ONLY way to log: a non-waiting put; full → dropped and
    counted. `collections.deque.append`/`popleft` are atomic in CPython — no
    lock is held by either side (R530 build note)."""

    def __init__(self, maxlen: int = LOG_MAX) -> None:
        self._q: Deque[Tuple[str, dict]] = collections.deque()
        self._max = maxlen
        self.dropped = 0

    def put(self, tag: str, **fields: Any) -> None:
        if len(self._q) >= self._max:
            self.dropped += 1
            return
        self._q.append((tag, fields))

    def log(self, text: str) -> None:
        self.put("errreader.log", text=str(text)[:240])

    def take(self) -> Optional[Tuple[str, dict]]:
        try:
            return self._q.popleft()
        except IndexError:
            return None


def _writer_thread(handoff: LogHandoff, cpipe_r: int, sink_path: str, emit, stop: threading.Event) -> None:
    """All file I/O: the trace (emit) and the C pipe's sink. A blocked write
    blocks only this thread (CPython releases the GIL in the write syscall)."""
    sink = None
    try:
        sink = open(sink_path, "ab", buffering=0)
    except OSError:
        sink = None
    reported = 0

    def write(tag: str, fields: dict) -> None:
        try:
            emit(tag, **fields)
        except Exception:  # noqa: BLE001 - a diagnostic write never matters to the drain
            pass

    while True:
        if handoff.dropped != reported:
            reported = handoff.dropped
            write("errreader.log_dropped", {"level": "warn", "dropped": reported})
        item = handoff.take()
        if item is not None:
            write(*item)
            continue
        if stop.is_set():          # the hand-off is empty: the last entries ("ending") are written
            break
        try:
            r, _, _ = select.select([cpipe_r], [], [], 0.05)
        except OSError:
            r = []
        if r:
            try:
                data = os.read(cpipe_r, 65536)
            except OSError:
                data = b""
            if data and sink is not None:
                try:
                    sink.write(data)
                except OSError:
                    pass  # safe-silent: the C output's own sink failed — diagnostics only
    if sink is not None:
        sink.close()


def _redirect_stdio_to_pipe() -> int:
    """fd 1 and fd 2 become the write end of an O_NONBLOCK pipe (C-level
    prints drop instead of blocking when it is full); the read end goes to
    the writer thread."""
    r, w = os.pipe()
    os.set_blocking(w, False)
    for fd in (1, 2):
        os.dup2(w, fd)
    os.close(w)
    os.set_inheritable(r, False)
    return r


# ── ownership ───────────────────────────────────────────────────────────────

class Ownership:
    """The flock invariants (R529/R530): a stable lock inode, held over all
    NML access, O_CLOEXEC, never replaced or unlinked while held."""

    def __init__(self, instance: Tuple[int, int], lock_dir: str = LOCK_DIR) -> None:
        self.path = os.path.join(lock_dir, f"webui-err-reader.{instance[0]}-{instance[1]}.lock")
        self.fd: Optional[int] = None
        self.inode: Optional[int] = None

    def acquire(self) -> Optional[str]:
        """None when owned; else why not (another owner — alive, stopped or
        hung — holds it; the file was replaced)."""
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return "another reader owns this instance"
        ino = os.fstat(fd).st_ino
        try:
            if os.stat(self.path).st_ino != ino:
                os.close(fd)
                return "lock file replaced while being taken"
        except FileNotFoundError:
            os.close(fd)
            return "lock file removed while being taken"
        self.fd, self.inode = fd, ino
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode())
        return None

    def still_ours(self) -> bool:
        """The path still names the locked inode (nobody replaced it)."""
        try:
            return self.fd is not None and os.stat(self.path).st_ino == self.inode
        except FileNotFoundError:
            return False

    def release(self) -> None:
        """Only AFTER the NML channel is closed; the file stays (stable inode)."""
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


# ── the process ─────────────────────────────────────────────────────────────

def _listen(path: str) -> socket.socket:
    if os.path.exists(path):
        os.unlink(path)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(path)
    os.chmod(path, 0o600)          # owner-only
    s.listen(8)
    s.setblocking(False)
    return s


def _send_some(sock: socket.socket, data: bytes) -> int:
    """Non-blocking: what the socket takes now (0 when full), -1 when gone."""
    if not data:
        return 0
    try:
        return sock.send(data)
    except BlockingIOError:
        return 0
    except OSError:
        return -1


def _close_quietly(sock: socket.socket) -> None:
    try:
        sock.close()
    except OSError:
        pass  # safe-silent: a socket that is already gone


class _Loop:
    """The select loop around ReaderCore. Its order per step: drain NML
    (bounded) → pings → flush every stream (non-blocking, bounded) → wait
    ≤ 10 ms (2 ms after messages) for sockets → read at most C requests.
    The control plane (admission, requests) can fail without ending the
    drain: a fault drops the client and the loop goes on — the reader is
    the only one for the whole LinuxCNC session."""

    def __init__(self, core: Any, err: Any, own: Ownership, resolver: Any, handoff: LogHandoff,
                 sb: Any, requests_per_step: int, flush_bytes: int) -> None:
        self.core, self.err, self.own, self.resolver, self.h = core, err, own, resolver, handoff
        self.c_req, self.flush = requests_per_step, flush_bytes
        self.client: Optional[socket.socket] = None
        self.client_buf = b""
        self.observers: List[Tuple[socket.socket, Any]] = []
        self.server, self.obs_server = _listen(SOCK_PATH), _listen(OBS_SOCK_PATH)
        self.gate = sb.AdmissionGate("errreader", resolver.current, lambda: self.client is not None,
                                     expected_ended=resolver.ended, emit=handoff.put, log=handoff.log)
        self.running = True

    def drop_client(self, why: str) -> None:
        if self.client is not None:
            self.h.put("errreader.client_dropped", level="warn", reason=why)
            _close_quietly(self.client)
        self.client, self.client_buf = None, b""
        self.core.disconnect()

    def drop_observer(self, sock: socket.socket, why: str = "") -> None:
        for o, s in list(self.observers):
            if o is sock:
                self.h.put("errreader.observer_dropped", reason=why)
                self.observers.remove((o, s))
                self.core.drop_observer(s)
                _close_quietly(o)

    def flush_all(self) -> None:
        core = self.core
        if self.client is not None and core.gw is not None:
            n = _send_some(self.client, core.gw.pending_bytes(core.epoch, self.flush))
            if n < 0:
                self.drop_client("send failed")
            else:
                core.gw.sent(n)
        for osock, ostream in list(self.observers):
            n = _send_some(osock, ostream.pending_bytes(core.epoch, self.flush))
            if n < 0:
                self.drop_observer(osock, "send failed")
            else:
                ostream.sent(n)

    def on_client_readable(self) -> None:
        assert self.client is not None
        try:
            data = self.client.recv(4096)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if data == b"":
            self.drop_client("closed")
        else:
            self.client_buf += data

    def on_accept(self, server: socket.socket, observer: bool) -> None:
        try:
            conn, _ = server.accept()
        except OSError:
            return
        if not observer:
            self.gate.add(conn)
            return
        if len(self.observers) >= MAX_OBSERVERS:
            _close_quietly(conn)
            return
        conn.setblocking(False)
        self.observers.append((conn, self.core.add_observer()))

    def on_pending_readable(self, sock: socket.socket) -> None:
        admitted = self.gate.handle_readable(sock)
        if admitted is None:
            return
        if self.client is not None:
            self.drop_client("replaced by a new admission")
        admitted.sock.setblocking(False)
        self.client = admitted.sock
        self.client_buf = admitted.leftover.encode()
        self.core.connect()

    def on_observer_readable(self, sock: socket.socket) -> None:
        try:
            gone = sock.recv(4096) == b""
        except BlockingIOError:
            gone = False
        except OSError:
            gone = True
        if gone:
            self.drop_observer(sock, "closed")

    def read_requests(self) -> None:
        for _ in range(self.c_req):
            if b"\n" not in self.client_buf:
                if len(self.client_buf) > 4096:
                    self.drop_client("request too long")
                return
            line, self.client_buf = self.client_buf.split(b"\n", 1)
            try:
                msg = json.loads(line.decode("utf-8", errors="replace"))
            except Exception:  # noqa: BLE001 - ValueError, RecursionError: an unreadable request
                self.h.put("errreader.request_unreadable", level="warn")
                continue
            self.core.request(msg)

    def step(self) -> bool:
        """One bounded step; False: the loop ends."""
        core = self.core
        empty = core.drain(self.err.poll)
        core.log_dropped = self.h.dropped
        core.tick(time.monotonic())
        self.flush_all()
        rlist: List[socket.socket] = [self.server, self.obs_server] + self.gate.socks()
        if self.client is not None and len(self.client_buf) < CLIENT_BUF_MAX:
            rlist.append(self.client)
        rlist += [o for o, _s in self.observers]
        wlist: List[socket.socket] = []
        if self.client is not None and core.gw is not None and core.gw.out_off < len(core.gw.out):
            wlist.append(self.client)
        readable, _w, _x = select.select(rlist, wlist, [], SELECT_IDLE if empty else SELECT_BUSY)
        # the admitted client FIRST: its end must be seen before a new hello is judged
        # ("existing healthy" would refuse a restarted gateway)
        order = sorted(readable, key=lambda s: 0 if s is self.client else 1)
        for sock in order:
            try:
                if sock is self.client:
                    self.on_client_readable()
                elif sock is self.server:
                    self.on_accept(self.server, observer=False)
                elif sock is self.obs_server:
                    self.on_accept(self.obs_server, observer=True)
                elif sock in self.gate:
                    self.on_pending_readable(sock)
                else:
                    self.on_observer_readable(sock)
            except Exception as e:  # noqa: BLE001 - the control plane never ends the drain
                self.h.put("errreader.control_fault", level="error", error=repr(e)[:200])
                if sock is self.client:
                    self.drop_client("control fault")
                elif any(sock is o for o, _s in self.observers):
                    self.drop_observer(sock, "control fault")
                else:
                    _close_quietly(sock)
        try:
            self.read_requests()
        except Exception as e:  # noqa: BLE001 - the control plane never ends the drain
            self.h.put("errreader.control_fault", level="error", error=repr(e)[:200])
            self.drop_client("control fault")
        try:
            self.gate.expire()
        except Exception as e:  # noqa: BLE001
            self.h.put("errreader.control_fault", level="error", error=repr(e)[:200])
        return self.running

    def check_end(self) -> bool:
        """At most every CHECK_EVERY: the instance ended or the lock path no
        longer names our inode → the reader stops reading (never unlocks
        and goes on)."""
        ended, ours = self.resolver.ended(), self.own.still_ours()
        if ended or not ours:
            self.h.put("errreader.ending", level="warn", reason="instance ended" if ended else "lock file replaced")
            return True
        return False

    def close(self) -> None:
        self.gate.close_all()
        if self.client is not None:
            _close_quietly(self.client)
        for o, _s in self.observers:
            _close_quietly(o)
        for p, s in ((SOCK_PATH, self.server), (OBS_SOCK_PATH, self.obs_server)):
            _close_quietly(s)
            try:
                os.unlink(p)
            except FileNotFoundError:
                pass  # safe-silent: already removed


def main() -> int:
    import hal
    import linuxcnc
    import lcnc_trace as _trace
    import session_bind as _sb
    from err_core import REQUESTS_PER_STEP, FLUSH_BYTES, ReaderCore

    _trace.init("err_reader")
    _trace.install_crash_hooks("err_reader")
    handoff = LogHandoff()
    stop = threading.Event()
    sink_path = os.path.join(_trace.log_dir(), "err_reader.c.log")

    # ready at once: a reader that cannot serve must never stop LinuxCNC from
    # starting (R530: no abort; the gateway shows it and locks the writes)
    comp = hal.component(COMP_NAME)
    comp.ready()
    resolver = _sb.InstanceResolver("errreader", log=handoff.log, emit=handoff.put,
                                    comm=os.environ.get("WEBUI_INSTANCE_COMM", "linuxcncsvr"))
    instance = resolver.current()
    deadline = time.monotonic() + INSTANCE_WAIT
    while instance is None and time.monotonic() < deadline:   # before any NML: waiting costs nothing
        time.sleep(0.2)
        instance = resolver.current()
    if instance is None:
        _trace.emit("errreader.no_instance", level="error")
        comp.exit()
        return 1
    own = Ownership(instance)
    why = own.acquire()
    if why is not None:
        _trace.emit("errreader.not_owner", level="error", reason=why, lock=own.path)
        comp.exit()
        return 1
    try:
        err = linuxcnc.error_channel()           # AFTER the lock: held over all NML access
    except Exception as e:  # noqa: BLE001 - traced while stderr is still the console
        _trace.emit("errreader.nml_failed", level="error", error=repr(e)[:200])
        own.release()
        comp.exit()
        return 1

    cpipe_r = _redirect_stdio_to_pipe()
    writer = threading.Thread(target=_writer_thread, args=(handoff, cpipe_r, sink_path, _trace.emit, stop),
                              name="errreader-writer", daemon=True)
    writer.start()
    epoch = secrets.randbits(48)
    cap = os.environ.get(MAX_ENTRIES_ENV)
    kw = {"max_entries": max(1, int(cap))} if cap else {}     # a bad value raises: loud, never a silent default
    core = ReaderCore(instance, epoch, clock=time.monotonic, **kw)
    handoff.put("errreader.started", instance=list(instance), epoch=epoch, lock=own.path,
                max_entries=core.max_entries)
    loop = _Loop(core, err, own, resolver, handoff, _sb, REQUESTS_PER_STEP, FLUSH_BYTES)

    def _stop(*_a: Any) -> None:
        loop.running = False
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    last_check = time.monotonic()
    try:
        while loop.step():
            now = time.monotonic()
            if now - last_check >= CHECK_EVERY:
                last_check = now
                if loop.check_end():
                    break
    finally:
        loop.close()
        loop.err = None
        del err                              # the NML channel closed BEFORE the lock goes
        own.release()
        stop.set()
        writer.join(timeout=1.0)
        try:
            comp.exit()
        except Exception:  # noqa: BLE001 - HAL may be gone at shutdown
            pass
    if writer.is_alive():
        # the trace sink is blocked: interpreter shutdown would wait for the
        # logging lock the writer holds (logging.shutdown) — NML and the lock
        # are already released, so end without it
        os._exit(0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
