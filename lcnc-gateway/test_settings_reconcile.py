"""The settings reconcile (plan checks v3 §1, Codex R515/R516 rest A, R555
MT-I80).

A device switched off elsewhere must reach EVERY connection of that device —
a hidden one computing a collision check too, with or without a LinuxCNC
link, with or without a new poll generation (operator 2026-11-26: the check
runs through, so "off" is what ends its worker). Three levels:

- the helper (settings_reconcile.py) with fakes for the store, the view, the
  outbox and the connection end: R3 the ON→OFF race (OFF stays owed), R4 an
  outbox that takes nothing more ends the connection and books nothing, a
  queued view is booked only when it went out, a failed read retries (traced
  once per streak), R5 nothing without a change and nothing while a settings
  frame waits in the outbox, R6 another device and an unbound connection;
- the real WebSocket route (fake_linuxcnc): R1 no link and R2 no new poll
  generation still deliver ONE settings_changed (visible and hidden), the
  profile's own switch from a second connection with the link gone, and the
  three terminal outcomes of the outbox sender (a timed-out send whose close
  is scheduled, zero bytes with NO close, a raising send) each CLOSE the
  socket, END the reader and run the endpoint's cleanup (R516);
- ONE order (R555 MT-I80, Codex's counter-probes kept as guards): a hello's
  or a get_settings' settings_init still waiting in the outbox — or still
  reading its view — never lands after a newer OFF, and nothing is booked
  (`settings_ready`, `settings_sent`, the version) before it went out.
"""
import asyncio
import json
import tempfile
import threading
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
import gw_link  # noqa: E402
import gw_state  # noqa: E402
import gw_settings  # noqa: E402
import link_fixture  # noqa: E402
import ws_fanout  # noqa: E402
from settings_reconcile import settings_reconcile  # noqa: E402
from settings_store import SettingsStore, token_hash  # noqa: E402
from test_ws_command_worker import _Harness, _decode  # noqa: E402

TOK_A = "a" * 32
TOK_B = "b" * 32


# ── The helper ──────────────────────────────────────────────────────────────

@dataclass
class _Client:
    device_bound: bool = True
    settings_ready: bool = True
    device_id: Optional[str] = "A"
    settings_queued: int = 0
    armed: bool = False
    settings_sent: Optional[str] = None
    settings_ver: Optional[int] = None
    settings_read_failing: bool = False
    settings_lock: asyncio.Lock = None  # type: ignore[assignment]

    def __post_init__(self):
        self.settings_lock = asyncio.Lock()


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
    """The outbox as the gateway's `_queue_settings` + `_outbox_sender` keep
    it: an enqueue counts `settings_queued`; `deliver()` is the sender — the
    frame went out, its hook books it."""

    def __init__(self, store: _Store, *, accept: bool = True):
        self.store = store
        self.queued: List[Dict[str, Any]] = []
        self.wire: List[Dict[str, Any]] = []
        self.hooks: List[Any] = []
        self.ends: List[str] = []
        self.read_failures: List[BaseException] = []
        self.accept = accept
        self.client: Optional[_Client] = None

    async def read_view(self, dev):
        if self.store.fail_reads:
            self.store.fail_reads -= 1
            raise OSError("settings file unreadable")
        await asyncio.sleep(0)
        return self.store.view(dev)

    def enqueue(self, msg, on_sent):
        if not self.accept:
            return False
        c = self.client
        assert c is not None

        def hook():
            c.settings_queued -= 1
            on_sent()

        c.settings_queued += 1
        self.queued.append(msg)
        self.hooks.append(hook)
        return True

    def deliver(self):
        """The outbox sender: every queued frame went out, in order."""
        while self.queued:
            self.wire.append(self.queued.pop(0))
            self.hooks.pop(0)()

    async def end(self, why):
        self.ends.append(why)

    def step(self, client):
        self.client = client
        return asyncio.run(settings_reconcile(
            client, version=lambda: self.store.version, read_view=self.read_view, enqueue=self.enqueue,
            end_connection=self.end, on_read_failed=self.read_failures.append))


def _bound(store: _Store, dev: str = "A") -> _Client:
    """A client that has its settings_init (the view as of now)."""
    return _Client(device_id=dev, settings_sent=_sent_json(store, dev))


class TestReconcileHelper(unittest.TestCase):
    def test_r3_an_off_stored_while_the_on_waits_in_the_outbox_stays_owed_and_goes_next(self):
        store = _Store()
        c = _bound(store)                       # has ON (v0)
        store.save("A", False)                  # v1: OFF
        env = _Env(store)
        self.assertEqual(env.step(c), "queued")
        env.deliver()
        self.assertEqual(c.settings_ver, 1)
        store.save("A", True)                   # v2: ON, read below …
        self.assertEqual(env.step(c), "queued")
        store.save("A", False)                  # … OFF (v3) lands while it waits in the outbox
        self.assertEqual(env.step(c), "none", "nothing while a settings frame waits")
        env.deliver()
        self.assertEqual(env.wire[-1]["settings"]["simulation"], {"sim": True})
        self.assertEqual(c.settings_ver, 2, "only the version read BEFORE the view is booked")
        self.assertEqual(env.step(c), "queued", "OFF is still owed")
        env.deliver()
        self.assertEqual(env.wire[-1]["settings"]["simulation"], {"sim": False})
        self.assertEqual(c.settings_ver, 3)
        self.assertEqual(env.step(c), "none")
        self.assertEqual(len(env.wire), 3)

    def test_r4_a_queued_view_is_booked_only_when_it_went_out(self):
        store = _Store()
        c = _bound(store)
        before = c.settings_sent
        store.save("A", False)
        env = _Env(store)
        self.assertEqual(env.step(c), "queued")
        self.assertEqual((c.settings_sent, c.settings_ver, c.settings_queued), (before, None, 1),
                         "nothing booked at the enqueue (R555 MT-I80)")
        env.deliver()
        self.assertEqual((c.settings_sent, c.settings_ver, c.settings_queued), (_sent_json(store, "A"), 1, 0))

    def test_r4_an_outbox_that_takes_nothing_more_books_nothing_and_ends_the_connection(self):
        store = _Store()
        c = _bound(store)
        before = c.settings_sent
        store.save("A", False)
        env = _Env(store, accept=False)
        self.assertEqual(env.step(c), "closed")
        self.assertEqual((c.settings_sent, c.settings_ver, c.settings_queued), (before, None, 0), "nothing booked")
        self.assertEqual(env.ends, ["settings could not be queued: the reply outbox is closed"])
        self.assertFalse(c.settings_lock.locked())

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
        self.assertEqual(env.step(c), "queued")
        env.deliver()
        self.assertEqual(env.wire[-1]["settings"]["simulation"], {"sim": False})
        store.fail_reads = 1
        store.save("A", True)
        self.assertEqual(env.step(c), "retry")
        self.assertEqual(len(env.read_failures), 2, "a new streak traces again")
        self.assertEqual(env.ends, [])

    def test_r5_no_change_no_message_and_a_waiting_frame_or_a_held_lock_holds_until_the_latest(self):
        store = _Store()
        c = _bound(store)
        env = _Env(store)
        for _ in range(50):
            self.assertEqual(env.step(c), "none")
        self.assertEqual(env.queued, [])
        c.settings_queued = 1                    # a settings frame of this connection waits (an init)
        store.save("A", False)
        store.save("A", True)
        store.save("A", False)
        for _ in range(5):
            self.assertEqual(env.step(c), "none", "nothing while a settings frame waits in the outbox")
        c.settings_queued = 0

        async def held():
            async with c.settings_lock:          # another producer reads its view
                return await settings_reconcile(
                    c, version=lambda: store.version, read_view=env.read_view, enqueue=env.enqueue,
                    end_connection=env.end, on_read_failed=env.read_failures.append)
        env.client = c
        self.assertEqual(asyncio.run(held()), "none", "never waits for another producer's lock")
        self.assertEqual(env.step(c), "queued")
        env.deliver()
        self.assertEqual(env.step(c), "none")
        self.assertEqual([m["settings"]["simulation"] for m in env.wire], [{"sim": False}], "only the latest view")

    def test_nothing_before_the_connections_own_settings_init(self):
        store = _Store()
        c = _Client(settings_ready=False, settings_sent=None)   # its settings_init not out yet
        env = _Env(store)
        store.save("A", False)
        for _ in range(3):
            self.assertEqual(env.step(c), "none")
        self.assertEqual((env.queued, c.settings_ver), ([], None))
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
        self.assertEqual(env.queued, [])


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


def _frames_until(ws, done, timeout=5.0, *, tail=0.3, hb=0.5):
    """Frames until `done(frames)` holds (bounded by `timeout`), then `tail`
    seconds more — a frame that must NOT follow still shows. A positive is
    read after its SIGNAL, never after a fixed wait (checks-8: a fixed 0.5 s
    window missed the reconcile's frame under the gate's load)."""
    out, closed = [], False
    t0 = time.monotonic()
    last = 0.0
    while time.monotonic() - t0 < timeout and not done(out):
        if time.monotonic() - last >= hb:
            try:
                ws.send_json({"cmd": "heartbeat"})
            except Exception:
                pass
            last = time.monotonic()
        m = _receive(ws, 0.05)
        if m is None:
            continue
        if m.get("type") == "websocket.close":
            return out, True
        out.append(_decode(m))
    more, closed = _frames(ws, tail, hb=hb)
    return out + more, closed


def _save(store, dev, enabled):
    rev = gw_settings.settings_view(dev)["revs"].get("simulation", 0)
    store.save_section("simulation", {"enabled": enabled}, device=dev, base_rev=rev, writer="t")


def _settings_changed(frames):
    return [f for f in frames if f.get("type") == "settings_changed"]


class _RouteCase(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.store = SettingsStore(Path(d.name, "settings.json"), lambda: "dev.ini")
        # both browsers are SAVED devices (M8: a token without a profile is
        # unsaved — its hello binds nothing)
        for tok in (TOK_A, TOK_B):
            self.store.save_device(token_hash(tok), "Dev", None)
        p = unittest.mock.patch.object(gw_settings, "_settings_store", self.store)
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
            p = unittest.mock.patch.object(link_fixture.home(name), name, val)
            p.start()
            self.addCleanup(p.stop)

    def _new_client_id(self, before):
        ids = set(gw_state._clients) - before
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
        p = unittest.mock.patch.object(gw_link, "current_link", lambda: None)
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
                with unittest.mock.patch.object(gw_link, "current_link", lambda: None):
                    rev = gw_settings.settings_view(dev)["revs"].get("simulation", 0)
                    a2.send_json({"cmd": "save_settings", "section": "simulation", "data": {"enabled": False},
                                  "base_rev": rev, "req_id": "off"})
                    # the first tab beats only while it is read: silent over a fixed wait it was ended
                    replies = [f for f in _frames_until(a2, lambda fs: any(f.get("req_id") == "off" for f in fs))[0] if f.get("req_id") == "off"]
                    self.assertTrue(replies)
                    reply = replies[-1]
                    self.assertTrue(reply["ok"], reply)   # no arm: the device's own switch
                    got = _settings_changed(_frames_until(a1, _settings_changed)[0])
                    self.assertTrue(got and got[-1]["settings"]["simulation"] == {"enabled": False}, got)


class TestTerminalSendEndsTheConnection(_RouteCase):
    """R516 rest A, in the outbox sender since R555 MT-I80: each terminal
    outcome of a settings frame's send closes the socket, ends the reader and
    runs the endpoint's cleanup — while the peer keeps its end open."""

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
            before = set(gw_state._clients)
            with client.websocket_connect("/ws") as ws:
                dev = _hello(ws, TOK_A, "t")["device"]["id"]
                cid = self._new_client_id(before)
                ws.send_json({"cmd": "tab_visibility", "hidden": True})
                _save(self.store, dev, False)
                _frames_, closed = _frames(ws, 5.0)
                self.assertTrue(closed, "the socket was closed")
                deadline = time.monotonic() + 3.0
                while cid in gw_state._clients and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertNotIn(cid, gw_state._clients, "the endpoint's cleanup ran (the reader ended)")
                ended = [e for e in self.h.tags("ws.connection_ended") if e.get("client_id") == cid]
                self.assertEqual(len(ended), 1, ended)
                disc = [e for e in self.h.wait_tag("ws.disconnect") if e.get("client_id") == cid]
                self.assertEqual(len(disc), 1)
                self.assertTrue(str(disc[0]["reason"]).startswith("ended") or disc[0]["reason"] in
                                ("WebSocketDisconnect", "RuntimeError"), disc)
                return ended[0]["why"], disc[0]["reason"]

    def test_a_timed_out_send_whose_close_is_scheduled(self):
        async def behave(ws, obj):
            asyncio.create_task(gw_state._ws_fanout._safe_ws_close(ws, "test"))
            return (0.1, 0)
        why, _ = self._case(behave)
        self.assertEqual(why, "settings_changed send delivered nothing")

    def test_zero_bytes_with_no_close_at_all(self):
        async def behave(ws, obj):
            return (0.1, 0)          # the RuntimeError branch: nothing closed the socket
        why, reason = self._case(behave)
        self.assertEqual(why, "settings_changed send delivered nothing")
        self.assertEqual(reason, "ended: settings_changed send delivered nothing", "the reader was ended by the gateway")

    def test_a_raising_send(self):
        async def behave(ws, obj):
            raise ValueError("encode failed")
        why, reason = self._case(behave)
        self.assertEqual(why, "settings_changed send raised ValueError")
        self.assertEqual(reason, "ended: settings_changed send raised ValueError")


def _settings_wire(frames):
    return [(f["type"], f["settings"]["simulation"]["enabled"]) for f in frames
            if f.get("type") in ("settings_init", "settings_changed")]


class TestSettingsOneOrder(_RouteCase):
    """R555 MT-I80 (Codex's counter-probes kept as guards): every settings
    frame of a connection goes out in ONE order and is booked only when it
    went out. Hidden page, so only the reconcile could deliver the OFF."""

    def _hold_init_send(self):
        held, release = threading.Event(), threading.Event()
        real = gateway._outbox_send

        async def delayed(ws, frame):
            if frame.get("type") == "settings_init":
                held.set()
                while not release.is_set():
                    await asyncio.sleep(0.005)
            return await real(ws, frame)
        return held, release, unittest.mock.patch.object(gateway, "_outbox_send", delayed)

    def _settle(self, ws, c, dev):
        """After the release: the OFF follows; another round books it."""
        after, closed = _frames_until(
            ws, lambda fs: c.settings_ver == self.store.version and ("settings_changed", False) in _settings_wire(fs))
        self.assertFalse(closed)
        self.assertEqual(c.settings_ver, self.store.version, "the reconcile booked the store's version")
        self.assertFalse(gw_settings.settings_view(dev)["settings"]["simulation"]["enabled"])
        return after

    def test_a_first_hellos_init_waiting_in_the_outbox_cannot_follow_its_newer_off(self):
        held, release, patch = self._hold_init_send()
        with TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as setup:
                dev = _hello(setup, TOK_A, "setup-r555")["device"]["id"]
                _save(self.store, dev, True)
                _frames(setup, 0.4)
            with patch, client.websocket_connect("/ws") as ws:
                ws.send_json({"cmd": "hello", "session": "new-r555", "resume_armed": False, "device_token": TOK_A})
                self.assertTrue(held.wait(3))
                c = next(c for c in gw_state._clients.values() if c.device_id == dev)
                try:
                    self.assertEqual((c.settings_ready, c.settings_sent, c.settings_ver, c.settings_queued),
                                     (False, None, None, 1), "nothing booked while the init waits (R555)")
                    ws.send_json({"cmd": "tab_visibility", "hidden": True, "epoch": 1})
                    _frames(ws, 0.1)
                    self.assertTrue(c.hidden)
                    _save(self.store, dev, False)
                    during, _ = _frames(ws, 0.5)
                    self.assertEqual(_settings_wire(during), [], "no settings frame overtakes the waiting init")
                finally:
                    release.set()
                wire = _settings_wire(during + self._settle(ws, c, dev))
                self.assertEqual(wire, [("settings_init", True), ("settings_changed", False)], wire)

    def test_a_get_settings_init_waiting_in_the_outbox_cannot_overwrite_a_newer_off(self):
        held, release, patch = self._hold_init_send()
        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            dev = _hello(ws, TOK_A, "r555-order")["device"]["id"]
            _save(self.store, dev, True)
            on, _ = _frames_until(ws, _settings_wire)
            self.assertEqual(_settings_wire(on), [("settings_changed", True)])
            c = next(c for c in gw_state._clients.values() if c.device_id == dev)
            with patch:
                ws.send_json({"cmd": "get_settings"})
                self.assertTrue(held.wait(3), "the old ON view reached its outbox sender")
                try:
                    ws.send_json({"cmd": "tab_visibility", "hidden": True, "epoch": 1})
                    _frames(ws, 0.1)
                    _save(self.store, dev, False)
                    during, _ = _frames(ws, 0.5)
                    self.assertEqual(_settings_wire(during), [], "no settings frame overtakes the waiting init")
                finally:
                    release.set()
                wire = _settings_wire(during + self._settle(ws, c, dev))
            self.assertEqual(wire, [("settings_init", True), ("settings_changed", False)], wire)

    def test_a_get_settings_reading_its_view_cannot_be_overtaken_by_a_newer_off(self):
        """The READ order is the queue order: the settings_lock spans the
        version, the view and the enqueue (an init that read ON, an OFF read
        and queued while it was still reading, the ON queued last — the
        outbox alone would not stop that)."""
        held, release, arm = threading.Event(), threading.Event(), threading.Event()
        real = gw_settings.settings_view

        def reading(dev):
            view = real(dev)
            if arm.is_set():
                arm.clear()
                held.set()
                release.wait(5)
            return view

        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            dev = _hello(ws, TOK_A, "r555-read")["device"]["id"]
            _save(self.store, dev, True)
            on, _ = _frames_until(ws, _settings_wire)
            self.assertEqual(_settings_wire(on), [("settings_changed", True)])
            c = next(c for c in gw_state._clients.values() if c.device_id == dev)
            with unittest.mock.patch.object(gw_settings, "settings_view", reading):
                arm.set()
                ws.send_json({"cmd": "get_settings"})
                self.assertTrue(held.wait(3), "the get_settings read its ON view and is held")
                try:
                    ws.send_json({"cmd": "tab_visibility", "hidden": True, "epoch": 1})
                    _frames(ws, 0.1)
                    _save(self.store, dev, False)
                    during, _ = _frames(ws, 0.5)
                    self.assertEqual(_settings_wire(during), [], "the reconcile waits for the read in progress")
                finally:
                    release.set()
                wire = _settings_wire(during + self._settle(ws, c, dev))
            self.assertEqual(wire, [("settings_init", True), ("settings_changed", False)], wire)


class TestClientStateFields(unittest.TestCase):
    def test_the_reconcile_fields_exist_with_their_defaults(self):
        c = ws_fanout.ClientState(ip="x", ws=None)  # type: ignore[arg-type]
        self.assertEqual((c.settings_ver, c.settings_read_failing, c.settings_ready, c.settings_queued, c.ending,
                          c.reader_live, c.end_cancelled), (None, False, False, 0, None, False, False))
        self.assertFalse(c.settings_lock.locked())


if __name__ == "__main__":
    unittest.main()
