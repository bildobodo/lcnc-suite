"""LinuxCNC's operator messages for the native drivers — a read-only COPY
from err_reader.py's observer socket (F-FLOOD MT528-05: err_reader.py is
the ONLY error-channel reader; a driver never calls error_channel(), or it
would take messages from the gateway).

    err = err_observer.connect()
    while (e := err.poll()) is not None:   # (kind, text), like error_channel().poll()
        ...

`poll()` returns the messages received so far; when none is left it first
SYNCS: it waits for a reader ping whose last EMPTY poll began after the call
(`z`), then for every message up to that ping's highest seq (`h`) — so the
loop ends only when everything LinuxCNC had issued before the call is here.
A lost message (the observer's own bounds) raises ObserverLost: the driver's
check is not judged on an incomplete record."""
from __future__ import annotations

import os
import select
import socket
import sys
import time
from collections import deque
from typing import Any, Deque, Dict, Optional, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                                "lcnc-gateway"))
from err_proto import Decoder, Loss  # noqa: E402

OBS_SOCK_PATH = os.environ.get("WEBUI_ERRREADER_OBS_SOCK", "/tmp/webui-errreader-obs.sock")
SYNC_S = 5.0


class ObserverLost(RuntimeError):
    """The observer's record is incomplete (a loss, a gap, the reader gone)."""


class ErrObserver:
    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self.dec = Decoder()
        self.queue: Deque[Tuple[int, str]] = deque()
        self.started = False
        self.epoch: Optional[int] = None
        self.last_seq = 0
        self.ping: Optional[Dict[str, Any]] = None

    def _frame(self, t: str, b: Dict[str, Any]) -> None:
        if not self.started:
            if t != "S":
                raise ObserverLost(f"{t} before STREAM_START")
            self.started, self.epoch, self.last_seq = True, int(b["e"]), int(b["c"])
            return
        if t == "P":
            s = int(b["s"])
            if s != self.last_seq + 1:
                raise ObserverLost(f"message {self.last_seq + 1}..{s - 1} missing")
            self.last_seq = s
            self.queue.append((int(b["k"]), str(b["t"])))
        elif t == "G":
            if int(b["e"]) != self.epoch:
                raise ObserverLost("the reader changed")
            if Loss.parse(b.get("L")) is not None:
                raise ObserverLost(f"the observer lost messages: {b.get('L')}")
            self.ping = b
        elif t == "X":
            raise ObserverLost(f"the observer lost messages: {b.get('L')}")
        else:
            raise ObserverLost(f"unexpected frame {t}")

    def _read(self, timeout: float) -> None:
        r, _w, _x = select.select([self.sock], [], [], max(0.0, timeout))
        if not r:
            return
        data = self.sock.recv(65536)
        if not data:
            raise ObserverLost("the reader closed the observer stream")
        for t, b in self.dec.feed(data):
            self._frame(t, b)

    def sync(self, timeout: float = SYNC_S) -> None:
        """Everything LinuxCNC issued before this call is in the queue."""
        t0 = time.monotonic()
        deadline = t0 + timeout
        while self.ping is None or self.ping.get("z") is None or float(self.ping["z"]) < t0:
            if time.monotonic() > deadline:
                raise ObserverLost("no fresh empty poll of the reader")
            self._read(deadline - time.monotonic())
        h = int(self.ping["h"])
        while self.last_seq < h:
            if time.monotonic() > deadline:
                raise ObserverLost(f"messages up to {h} did not arrive")
            self._read(deadline - time.monotonic())

    def poll(self) -> Optional[Tuple[int, str]]:
        if not self.queue:
            self.sync()
        return self.queue.popleft() if self.queue else None

    def close(self) -> None:
        self.sock.close()


def connect(path: str = OBS_SOCK_PATH, timeout: float = 5.0) -> ErrObserver:
    """The observer stream (no hello: a read-only copy, socket 0600). Its
    STREAM_START arrives first; the first poll syncs."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(path)
    except OSError as e:
        s.close()
        raise ObserverLost(f"no message reader at {path} ({e}) — the config needs `loadusr -Wn webui-errreader "
                           "err_reader.py` (lcnc_webui.hal)") from None
    s.setblocking(True)
    return ErrObserver(s)
