"""The gateway ENDS a connection whose peer stopped reading — on a REAL
uvicorn WebSocket (the websockets implementation, per-message deflate off,
stdlib asyncio: as the launcher runs it), not Starlette's TestClient (Codex
R516 rest A, R555 on deviation 10).

The peer is a raw socket with a small receive buffer: it does its hello,
reads its settings_init, and then reads NOTHING again before the checks —
it never closes its end either (a peer the probe closed would make the
result). Two cases:

- hidden: only the reconcile's settings frame goes to a hidden tab; a big
  one fills the socket, the outbox sender's bounded send gives up, and the
  CONNECTION ends (`_end_ws_connection`: a bounded close and the reader's
  end);
- visible: the status frames fill the socket, a status send gives up, and
  the connection ends the same way.

Each time: the reader's endpoint cleanup ran (`ws.disconnect` with the
gateway's reason, the client gone from `_clients`), and no task of the
connection — reader, status loop, outbox sender, command worker — is left.
An Abort ACCEPTED before the stall keeps its owner, the gateway's stop lane:
it is written after the connection ended, and its outcome is named as
undeliverable (R506), never lost silently. With no client left the HAL
heartbeat ends with `connected: False` to the watchdog — the machine's "nobody
watching" trip (its time: test_last_screen).
"""
import asyncio
import base64
import contextlib
import json
import os
import socket
import struct
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import msgspec  # noqa: E402

import gateway  # noqa: E402
import link_fixture
import gw_state  # noqa: E402
import gw_settings  # noqa: E402
from settings_store import SettingsStore, token_hash  # noqa: E402
from test_ws_command_worker import _Harness  # noqa: E402

TOK = "e" * 32
# a settings frame far past what the kernel and uvicorn buffer for a peer
# whose receive buffer is 4 KiB: the send must block
PAD = 8 * 1024 * 1024


class _RawWs:
    """A WebSocket client on a raw socket that reads ONLY when asked."""

    def __init__(self, port: int):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        s.settimeout(5)
        s.connect(("127.0.0.1", port))
        key = base64.b64encode(os.urandom(16)).decode()
        s.sendall((f"GET /ws HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n"
                   f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        self.s, self.buf = s, b""
        head = self._until(b"\r\n\r\n")
        assert b" 101 " in head.split(b"\r\n", 1)[0], head

    def _until(self, mark: bytes) -> bytes:
        while mark not in self.buf:
            chunk = self.s.recv(65536)
            if not chunk:
                raise ConnectionError("closed during the handshake")
            self.buf += chunk
        head, self.buf = self.buf.split(mark, 1)
        return head

    def _need(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.s.recv(65536)
            if not chunk:
                raise ConnectionError("closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send_json(self, obj) -> None:
        data = json.dumps(obj).encode()
        mask = os.urandom(4)
        n = len(data)
        hdr = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack("!H", n))
        self.s.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def frame(self):
        """The next data frame, decoded (msgpack or JSON)."""
        while True:
            b0, b1 = self._need(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._need(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._need(8))[0]
            payload = self._need(n)
            op = b0 & 0x0F
            if op == 0x2:
                return msgspec.msgpack.decode(payload)
            if op == 0x1:
                return json.loads(payload)
            if op == 0x8:
                raise ConnectionError("closed by the server")

    def leave(self, code: int | None = 1001) -> None:
        """Close as a page that leaves: a close frame (None: without a code),
        the socket only once the server has answered — closed with frames still
        unread it is RESET, and now and then the server sees that first (1006)."""
        body = b"" if code is None else struct.pack("!H", code)
        mask = os.urandom(4)
        self.s.sendall(bytes([0x88, 0x80 | len(body)]) + mask + bytes(b ^ mask[i] for i, b in enumerate(body)))
        with contextlib.suppress(OSError):
            while self.s.recv(65536):
                pass
        self.close()

    def close(self) -> None:
        try:
            self.s.close()
        except OSError:
            pass


class _Server:
    """uvicorn on a loopback port in its own thread and loop."""

    def __init__(self):
        import uvicorn
        self.server = uvicorn.Server(uvicorn.Config(gateway.app, host="127.0.0.1", port=0, lifespan="on",
                                                    ws="websockets", ws_per_message_deflate=False,
                                                    loop="asyncio", log_level="critical"))
        self.loop: asyncio.AbstractEventLoop = None  # type: ignore[assignment]

        def run():
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            self.loop.run_until_complete(self.server.serve())

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 15
        while not self.server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert self.server.started, "uvicorn did not start"
        self.port = self.server.servers[0].sockets[0].getsockname()[1]

    def tasks(self):
        """The qualified names of the coroutines of every task still running."""
        async def names():
            return sorted(getattr(t.get_coro(), "__qualname__", "?") for t in asyncio.all_tasks()
                          if not t.done())
        return asyncio.run_coroutine_threadsafe(names(), self.loop).result(5)

    def stop(self):
        self.server.should_exit = True
        self.thread.join(10)


_CONNECTION_TASKS = ("ws_endpoint", "ws_endpoint.<locals>.status_loop", "_outbox_sender",
                     "ws_endpoint.<locals>.cmd_worker")


class TestAStalledPeerEndsItsConnection(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.store = SettingsStore(Path(d.name, "settings.json"), lambda: "dev.ini")
        # a SAVED device (M8: a token without a profile binds nothing)
        self.store.save_device(token_hash(TOK), "Dev", None)
        p = unittest.mock.patch.object(gw_settings, "_settings_store", self.store)
        p.start()
        self.addCleanup(p.stop)
        self.h = _Harness()
        self.h.__enter__()
        self.addCleanup(self.h.__exit__)
        # the Abort accepted before the stall: held in its write until the
        # connection has ended (the stop lane owns it, not the connection)
        self.held, self.release, self.written = threading.Event(), threading.Event(), []
        real = gateway.handle_command

        async def handle(msg, armed, conn_key=None):
            if msg.get("cmd") == "abort":
                self.held.set()
                await asyncio.to_thread(self.release.wait, 15)
                self.written.append("abort")
                return {"ok": True}
            return await real(msg, armed, conn_key)
        gateway.handle_command = handle
        self.addCleanup(self.release.set)
        # the padded view (a big settings frame) once `pad` is set
        self.pad = False
        real_view = gw_settings.settings_view

        def view(dev):
            v = real_view(dev)
            return {**v, "settings": {**v["settings"], "pad": "x" * PAD}} if self.pad else v
        p = unittest.mock.patch.object(gw_settings, "settings_view", view)
        p.start()
        self.addCleanup(p.stop)
        # the status frames grow big once `status_pad` is set: the fake
        # binding's frames are a few hundred bytes — the socket would take
        # minutes to fill at 30 Hz (a browser's status is a few KB)
        self.status_pad = False
        real_env = gateway._ws_fanout_mod.build_status_envelope

        def envelope(*a, **k):
            m = real_env(*a, **k)
            if self.status_pad:
                m["pad"] = "s" * 256 * 1024
            return m
        p = unittest.mock.patch.object(gateway._ws_fanout_mod, "build_status_envelope", envelope)
        p.start()
        self.addCleanup(p.stop)
        # what the gateway tells the HAL watchdog (the grace's final drop)
        self.hal = []
        real_hal = gw_state._hal_send

        def hal(msg):
            self.hal.append(link_fixture.hal_frame(msg))
            return real_hal(self.hal[-1])
        p = unittest.mock.patch.object(gw_state, "_hal_send", hal)
        p.start()
        self.addCleanup(p.stop)
        self.srv = _Server()
        self.addCleanup(self.srv.stop)

    def _connect(self):
        before = set(gw_state._clients)
        ws = _RawWs(self.srv.port)
        self.addCleanup(ws.close)
        ws.send_json({"cmd": "hello", "session": "bp", "resume_armed": False, "device_token": TOK})
        deadline = time.monotonic() + 5
        dev = None
        while dev is None and time.monotonic() < deadline:
            f = ws.frame()
            if f.get("type") == "settings_init":
                dev = f["device"]["id"]
        self.assertIsNotNone(dev, "the settings_init came")
        ids = set(gw_state._clients) - before
        self.assertEqual(len(ids), 1)
        return ws, ids.pop(), dev

    def _wait(self, pred, seconds):
        deadline = time.monotonic() + seconds
        while not pred() and time.monotonic() < deadline:
            time.sleep(0.05)
        return pred()

    def _abort_accepted(self, ws):
        ws.send_json({"cmd": "abort", "req_id": "a1"})
        self.assertTrue(self.held.wait(5), "the stop lane took the Abort and writes it")

    def _assert_ended(self, cid, why_prefix):
        self.assertTrue(self._wait(lambda: cid not in gw_state._clients, 8),
                        f"the endpoint's cleanup ran: the client is gone (trace: "
                        f"{[(t, f) for t, f in self.h.events if t.startswith(('ws.', 'status.'))][-12:]}, "
                        f"tasks: {self.srv.tasks()})")
        ended = [e for e in self.h.tags("ws.connection_ended") if e.get("client_id") == cid]
        self.assertEqual(len(ended), 1, ended)
        self.assertTrue(str(ended[0]["why"]).startswith(why_prefix), ended)
        disc = [e for e in self.h.wait_tag("ws.disconnect") if e.get("client_id") == cid]
        self.assertEqual(len(disc), 1, disc)
        self.assertTrue(str(disc[0]["reason"]).startswith("ended: "), disc)
        self.assertTrue(self._wait(lambda: not any(n in _CONNECTION_TASKS for n in self.srv.tasks()), 5),
                        f"no task of the connection left: {self.srv.tasks()}")
        # no client left: 3 s after the last sign of life the gateway tells the
        # watchdog `connected: False` — the HAL chain trips (the "nobody
        # watching" deadman; test_last_screen).
        self.assertTrue(self._wait(lambda: {"connected": False, "heartbeat": False} in self.hal,
                                   gateway._LAST_SIGN_SEC + 3),
                        "the HAL heartbeat ended with connected False")
        # the accepted Abort: written after the end, its outcome named
        self.assertEqual(self.written, [])
        self.release.set()
        self.assertTrue(self._wait(lambda: self.written == ["abort"], 5), "the stop lane wrote the Abort")
        undelivered = self.h.wait_tag("ws.stop_reply_undelivered", 5)
        self.assertTrue(any(u.get("client_id") == cid and u.get("cmd") == "abort" for u in undelivered), undelivered)

    def test_hidden_a_settings_frame_the_peer_does_not_read_ends_the_connection(self):
        ws, cid, dev = self._connect()
        ws.send_json({"cmd": "tab_visibility", "hidden": True, "epoch": 1})
        self.assertTrue(self._wait(lambda: gw_state._clients[cid].hidden, 3))
        self._abort_accepted(ws)
        # from here the peer reads nothing and keeps its end open
        rev = gw_settings.settings_view(dev)["revs"].get("simulation", 0)
        self.pad = True
        self.store.save_section("simulation", {"enabled": False}, device=dev, base_rev=rev, writer="t")
        self._assert_ended(cid, "settings_changed send ")

    def test_visible_status_frames_the_peer_does_not_read_end_the_connection(self):
        ws, cid, _dev = self._connect()
        self._abort_accepted(ws)
        # from here the peer reads nothing and keeps its end open: the status
        # frames (30 Hz, padded) fill its socket
        self.status_pad = True
        self._assert_ended(cid, "status send ")


if __name__ == "__main__":
    unittest.main()
