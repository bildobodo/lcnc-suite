"""The settings reconcile (plan checks v3 §1, Codex R515/R516 rest A).

A device switched off elsewhere must reach EVERY connection of that device —
a hidden one computing a collision check too, with or without a LinuxCNC
link, with or without a new poll generation (operator 2026-11-26: the check
runs through, so "off" is what ends its worker). Two levels:

- the helper (settings_reconcile.py) with fakes for the store, the view, the
  send and the connection end: R3 the ON→OFF race (OFF stays owed), R4 a
  terminal send outcome books nothing and ends the connection, a failed read
  retries (traced once per streak), R5 nothing without a change and nothing
  while a send is pending, R6 another device and an unbound connection;
- the real WebSocket route (fake_linuxcnc): R1 no link and R2 no new poll
  generation still deliver ONE settings_changed (visible and hidden), the
  profile's own switch from a second connection with the link gone, and the
  three terminal outcomes (a timed-out send whose close is scheduled, zero
  bytes with NO close, a raising send) each CLOSE the socket, END the reader
  and run the endpoint's cleanup — a status-loop `break` alone left the
  reader and the socket open (R516).
"""
import asyncio
import json
import tempfile
import time
import unittest
import unittest.mock
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import anyio  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import gateway  # noqa: E402
import ws_fanout  # noqa: E402
from settings_reconcile import settings_reconcile  # noqa: E402
from settings_store import SettingsStore  # noqa: E402
from test_ws_command_worker import _Harness, _decode  # noqa: E402

TOK_A = "a" * 32
TOK_B = "b" * 32


# ── The helper ──────────────────────────────────────────────────────────────

@dataclass
class _Client:
    device_bound: bool = True
    settings_ready: bool = True
    device_id: Optional[str] = "A"
    send_pending: bool = False
    armed: bool = False
    settings_sent: Optional[str] = None
    settings_ver: Optional[int] = None
    settings_read_failing: bool = False


class _Store:
    """Per-device views; every save bumps the ONE version (like the store)."""

    def __init__(self):
        self.version = 0
        self.views: Dict[str, Dict[str, Any]] = {"A": {"sim": True}, "B": {"sim": True}}
        self.fail_reads = 0

    def save(self, dev: str, sim: bool):
        self.views[dev] = {"sim": sim}
        self.version += 1

    def view(self, dev: Optional[str]) -> Dict[str, Any]:
        v = self.views.get(dev or "", {"sim": None})
        return {"settings": {"simulation": v}, "revs": {}, "device": {"id": dev}}


def _sent_json(store: _Store, dev: str) -> str:
    return json.dumps(store.view(dev), sort_keys=True)


class _Env:
    def __init__(self, store: _Store, *, send_result=None, on_send=None):
        self.store = store
        self.sent: List[Dict[str, Any]] = []
        self.ends: List[str] = []
        self.read_failures: List[BaseException] = []
        self.send_result = send_result
        self.on_send = on_send

    async def read_view(self, dev):
        if self.store.fail_reads:
            self.store.fail_reads -= 1
            raise OSError("settings file unreadable")
        await asyncio.sleep(0)
        return self.store.view(dev)

    async def send(self, msg):
        self.sent.append(msg)
        if self.on_send:
            self.on_send()
        await asyncio.sleep(0)
        r = self.send_result
        if isinstance(r, BaseException):
            raise r
        return r if r is not None else (0.1, 42)

    async def end(self, why):
        self.ends.append(why)

    def step(self, client):
        return asyncio.run(settings_reconcile(
            client, version=lambda: self.store.version, read_view=self.read_view, send=self.send,
            end_connection=self.end, on_read_failed=self.read_failures.append))


def _bound(store: _Store, dev: str = "A") -> _Client:
    """A client that has its settings_init (the view as of now)."""
    return _Client(device_id=dev, settings_sent=_sent_json(store, dev))


class TestReconcileHelper(unittest.TestCase):
    def test_r3_an_off_stored_during_the_on_send_stays_owed_and_goes_next(self):
        store = _Store()
        c = _bound(store)                       # has ON (v0)
        store.save("A", False)                  # v1: OFF
        env = _Env(store)
        self.assertEqual(env.step(c), "sent")
        self.assertEqual(c.settings_ver, 1)
        store.save("A", True)                   # v2: ON, read below …
        once = []
        env.on_send = lambda: once or (once.append(1), store.save("A", False))   # … OFF (v3) lands during its send
        self.assertEqual(env.step(c), "sent")
        self.assertEqual(env.sent[-1]["settings"]["simulation"], {"sim": True})
        self.assertEqual(c.settings_ver, 2, "only the version read BEFORE the view is booked")
        self.assertEqual(env.step(c), "sent", "OFF is still owed")
        self.assertEqual(env.sent[-1]["settings"]["simulation"], {"sim": False})
        self.assertEqual(c.settings_ver, 3)
        self.assertEqual(env.step(c), "none")
        self.assertEqual(len(env.sent), 3)

    def test_r4_a_zero_byte_send_books_nothing_and_ends_the_connection(self):
        store = _Store()
        c = _bound(store)
        before = c.settings_sent
        store.save("A", False)
        env = _Env(store, send_result=(0.1, 0))
        self.assertEqual(env.step(c), "closed")
        self.assertEqual((c.settings_sent, c.settings_ver), (before, None), "nothing booked")
        self.assertEqual(len(env.ends), 1)
        self.assertFalse(c.send_pending)

    def test_r4_a_raising_send_books_nothing_and_ends_the_connection(self):
        store = _Store()
        c = _bound(store)
        before = c.settings_sent
        store.save("A", False)
        env = _Env(store, send_result=RuntimeError("socket gone"))
        self.assertEqual(env.step(c), "closed")
        self.assertEqual((c.settings_sent, c.settings_ver), (before, None))
        self.assertEqual(env.ends, ["settings send raised RuntimeError"])
        self.assertFalse(c.send_pending)

    def test_r4_a_failed_read_retries_books_nothing_and_traces_once_per_streak(self):
        store = _Store()
        c = _bound(store)
        before = c.settings_sent
        store.save("A", False)
        store.fail_reads = 3
        env = _Env(store)
        for _ in range(3):
            self.assertEqual(env.step(c), "retry")
        self.assertEqual((c.settings_sent, c.settings_ver), (before, None))
        self.assertEqual(len(env.read_failures), 1, "one trace per failure streak")
        self.assertEqual(env.step(c), "sent")
        self.assertEqual(env.sent[-1]["settings"]["simulation"], {"sim": False})
        store.fail_reads = 1
        store.save("A", True)
        self.assertEqual(env.step(c), "retry")
        self.assertEqual(len(env.read_failures), 2, "a new streak traces again")
        self.assertEqual(env.ends, [])

    def test_r5_no_change_no_message_and_a_pending_send_holds_until_the_latest(self):
        store = _Store()
        c = _bound(store)
        env = _Env(store)
        for _ in range(50):
            self.assertEqual(env.step(c), "none")
        self.assertEqual(env.sent, [])
        c.send_pending = True
        store.save("A", False)
        store.save("A", True)
        store.save("A", False)
        for _ in range(5):
            self.assertEqual(env.step(c), "none", "nothing while a send is pending")
        c.send_pending = False
        self.assertEqual(env.step(c), "sent")
        self.assertEqual(env.step(c), "none")
        self.assertEqual([m["settings"]["simulation"] for m in env.sent], [{"sim": False}], "only the latest view")

    def test_nothing_before_the_connections_own_settings_init(self):
        store = _Store()
        c = _Client(settings_ready=False, settings_sent=None)   # the hello's bind still running
        env = _Env(store)
        store.save("A", False)
        for _ in range(3):
            self.assertEqual(env.step(c), "none")
        self.assertEqual((env.sent, c.settings_ver), ([], None))
        c.settings_ready, c.settings_sent = True, _sent_json(store, "A")
        self.assertEqual(env.step(c), "none", "its settings_init had the view")
        self.assertEqual(c.settings_ver, 1)

    def test_r6_another_device_and_an_unbound_connection_get_nothing(self):
        store = _Store()
        b = _bound(store, "B")
        unbound = _Client(device_bound=False, settings_sent=None)
        env = _Env(store)
        store.save("A", False)
        self.assertEqual(env.step(b), "none")
        self.assertEqual(b.settings_ver, 1, "B's view is as it was: booked, nothing sent")
        self.assertEqual(env.step(unbound), "none")
        self.assertEqual(env.sent, [])


# ── The real route ─────────────────────────────────────────────────────────

def _hello(ws, token, session):
    ws.send_json({"cmd": "hello", "session": session, "resume_armed": False, "device_token": token})
    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline:
        m = _receive(ws, 0.5)
        if m is None:
            continue
        f = _decode(m)
        if f.get("type") == "settings_init":
            return f
    raise AssertionError("no settings_init")


async def _receive_within(rx, seconds):
    with anyio.move_on_after(seconds):
        return await rx.receive()
    return None


def _receive(ws, seconds):
    """The next frame within `seconds`, else None — TestClient's own
    receive() blocks for good on a quiet socket (R2: the poller publishes
    nothing)."""
    return ws.portal.call(_receive_within, ws._send_rx, seconds)


def _frames(ws, seconds, *, hb=0.5):
    """Frames received for `seconds` (heartbeats sent), and whether the
    server closed the socket."""
    out, closed = [], False
    t0 = time.monotonic()
    last = 0.0
    while time.monotonic() - t0 < seconds:
        if time.monotonic() - last >= hb:
            try:
                ws.send_json({"cmd": "heartbeat"})
            except Exception:
                pass
            last = time.monotonic()
        m = _receive(ws, min(hb, max(0.01, seconds - (time.monotonic() - t0))))
        if m is None:
            continue
        if m.get("type") == "websocket.close":
            closed = True
            break
        out.append(_decode(m))
    return out, closed


def _save(store, dev, enabled):
    rev = gateway.settings_view(dev)["revs"].get("simulation", 0)
    store.save_section("simulation", {"enabled": enabled}, device=dev, base_rev=rev, writer="t")


def _settings_changed(frames):
    return [f for f in frames if f.get("type") == "settings_changed"]


class _RouteCase(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.store = SettingsStore(Path(d.name, "settings.json"), lambda: "dev.ini")
        p = unittest.mock.patch.object(gateway, "_settings_store", self.store)
        p.start()
        self.addCleanup(p.stop)
        self.h = _Harness()
        self.h.__enter__()
        self.addCleanup(self.h.__exit__)
        # (diagnosis: on a failure the captured output names how each
        # connection ended)
        self.addCleanup(lambda: print("DISCONNECTS", self.h.tags("ws.disconnect"), "ENDED",
                                      self.h.tags("ws.connection_ended"), "HBSTALL", self.h.tags("safety.hb_stall_disarmed")))

    def _quiet_poller(self, *, event: bool):
        """No poller: no new generation ever (R2) — `_published` none, the
        status event never set (event=True: the loop's 1 s wait) or absent
        (event=False: its 50 ms 'no first event yet' branch)."""
        for name, val in (("_start_status_poller", lambda: None), ("_published", None),
                          ("_status_event", asyncio.Event() if event else None)):
            p = unittest.mock.patch.object(gateway, name, val)
            p.start()
            self.addCleanup(p.stop)

    def _new_client_id(self, before):
        ids = set(gateway._clients) - before
        self.assertEqual(len(ids), 1)
        return ids.pop()


class TestReconcileOnTheRoute(_RouteCase):
    def _off_reaches(self, hidden: bool):
        with TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as ws:
                init = _hello(ws, TOK_A, "r")
                dev = init["device"]["id"]
                _save(self.store, dev, True)
                on, _ = _frames(ws, 3.0)
                if hidden:
                    ws.send_json({"cmd": "tab_visibility", "hidden": True})
                _save(self.store, dev, False)
                frames, closed = _frames(ws, 3.0)
                self.assertFalse(closed)
                got = _settings_changed(on) + _settings_changed(frames)
                self.assertEqual([f["settings"]["simulation"] for f in got],
                                 [{"enabled": True}, {"enabled": False}], "ONE message per change")
                return frames

    def test_r1_no_link_still_delivers_visible_and_hidden(self):
        self._quiet_poller(event=False)
        p = unittest.mock.patch.object(gateway, "current_link", lambda: None)
        p.start()
        self.addCleanup(p.stop)
        for hidden in (False, True):
            with self.subTest(hidden=hidden):
                frames = self._off_reaches(hidden)
                if not hidden:
                    self.assertTrue(any(f.get("type") == "status_error" for f in frames), "the no-link branch ran")

    def test_r2_no_new_generation_still_delivers_visible_and_hidden(self):
        for event in (True, False):
            with self.subTest(event=event):
                self._quiet_poller(event=event)
                for hidden in (False, True):
                    frames = self._off_reaches(hidden)
                    self.assertFalse(any(f.get("type") in ("status", "status_delta") for f in frames),
                                     "no status: the poller published nothing")

    def test_the_profiles_own_switch_from_a_second_tab_reaches_the_first_with_the_link_gone(self):
        self._quiet_poller(event=False)
        with TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as a1, client.websocket_connect("/ws") as a2:
                dev = _hello(a1, TOK_A, "a1")["device"]["id"]
                _hello(a2, TOK_A, "a2")
                _save(self.store, dev, True)
                _frames(a1, 2.0)
                _frames(a2, 2.0)
                a1.send_json({"cmd": "tab_visibility", "hidden": True})
                with unittest.mock.patch.object(gateway, "current_link", lambda: None):
                    rev = gateway.settings_view(dev)["revs"].get("simulation", 0)
                    a2.send_json({"cmd": "save_settings", "section": "simulation", "data": {"enabled": False},
                                  "base_rev": rev, "req_id": "off"})
                    replies = [f for f in _frames(a2, 3.0)[0] if f.get("req_id") == "off"]
                    self.assertTrue(replies)
                    reply = replies[-1]
                    self.assertTrue(reply["ok"], reply)   # no arm: the device's own switch
                    got = _settings_changed(_frames(a1, 3.0)[0])
                    self.assertTrue(got and got[-1]["settings"]["simulation"] == {"enabled": False}, got)


class TestTerminalSendEndsTheConnection(_RouteCase):
    """R516 rest A: each terminal outcome closes the socket, ends the reader
    and runs the endpoint's cleanup — while the peer keeps its end open."""

    def _case(self, behave):
        real = gateway.ws_send_measured

        async def send(ws, obj):
            if obj.get("type") == "settings_changed":
                return await behave(ws, obj)
            return await real(ws, obj)

        p = unittest.mock.patch.object(gateway, "ws_send_measured", send)
        p.start()
        self.addCleanup(p.stop)
        with TestClient(gateway.app) as client:
            before = set(gateway._clients)
            with client.websocket_connect("/ws") as ws:
                dev = _hello(ws, TOK_A, "t")["device"]["id"]
                cid = self._new_client_id(before)
                ws.send_json({"cmd": "tab_visibility", "hidden": True})
                _save(self.store, dev, False)
                _frames_, closed = _frames(ws, 5.0)
                self.assertTrue(closed, "the socket was closed")
                deadline = time.monotonic() + 3.0
                while cid in gateway._clients and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertNotIn(cid, gateway._clients, "the endpoint's cleanup ran (the reader ended)")
                ended = [e for e in self.h.tags("ws.connection_ended") if e.get("client_id") == cid]
                self.assertEqual(len(ended), 1, ended)
                disc = [e for e in self.h.wait_tag("ws.disconnect") if e.get("client_id") == cid]
                self.assertEqual(len(disc), 1)
                self.assertTrue(str(disc[0]["reason"]).startswith("ended") or disc[0]["reason"] in
                                ("WebSocketDisconnect", "RuntimeError"), disc)
                return ended[0]["why"], disc[0]["reason"]

    def test_a_timed_out_send_whose_close_is_scheduled(self):
        async def behave(ws, obj):
            asyncio.create_task(gateway._ws_fanout._safe_ws_close(ws, "test"))
            return (0.1, 0)
        why, _ = self._case(behave)
        self.assertEqual(why, "settings send delivered nothing")

    def test_zero_bytes_with_no_close_at_all(self):
        async def behave(ws, obj):
            return (0.1, 0)          # the RuntimeError branch: nothing closed the socket
        why, reason = self._case(behave)
        self.assertEqual(why, "settings send delivered nothing")
        self.assertEqual(reason, "ended: settings send delivered nothing", "the reader was ended by the gateway")

    def test_a_raising_send(self):
        async def behave(ws, obj):
            raise ValueError("encode failed")
        why, reason = self._case(behave)
        self.assertEqual(why, "settings send raised ValueError")
        self.assertEqual(reason, "ended: settings send raised ValueError")


class TestClientStateFields(unittest.TestCase):
    def test_the_reconcile_fields_exist_with_their_defaults(self):
        c = ws_fanout.ClientState(ip="x", ws=None)  # type: ignore[arg-type]
        self.assertEqual((c.settings_ver, c.settings_read_failing, c.settings_ready, c.ending, c.reader_live, c.end_cancelled),
                         (None, False, False, None, False, False))


if __name__ == "__main__":
    unittest.main()
