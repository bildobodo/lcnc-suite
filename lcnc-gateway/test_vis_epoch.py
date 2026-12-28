"""The visibility epoch on the status envelope (plan checks v3 §2.1, Codex
R516 rest B): the page opens its collision start admission only on a status
whose RECORDING is fresh for its current visibility epoch. The gateway binds
the epoch to the publication the status loop SELECTED — never to the time the
envelope is built — and qualifies it only for a poll that BEGAN after the
show of that epoch was processed (`poll_cycle > show_cycle`).

- the reader takes `tab_visibility.epoch` as an integer ≥ 0 (a bool is none),
  else the state stays and the trace says so; absent = an older page;
- every full and delta frame carries `vis_epoch` (None when unqualified);
- the R516 counter-case: the loop selects a publication, waits at the
  viewer_init send, and meanwhile the page hides, the machine changes and the
  page shows again — the held frame goes out WITHOUT the new epoch, and every
  frame that carries it shows the new machine state.
"""
import asyncio
import threading
import time
import unittest

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import anyio  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import gateway  # noqa: E402
import gw_state  # noqa: E402
import link_fixture  # noqa: E402
import ws_fanout  # noqa: E402
from test_ws_command_worker import _Harness, _decode  # noqa: E402

AUTO = linuxcnc.MODE_AUTO
MANUAL = linuxcnc.MODE_MANUAL


async def _receive_within(rx, seconds):
    with anyio.move_on_after(seconds):
        return await rx.receive()
    return None


def _receive(ws, seconds):
    """The next frame within `seconds`, else None (TestClient's own receive()
    blocks for good on a quiet socket — a hidden client gets no status)."""
    return ws.portal.call(_receive_within, ws._send_rx, seconds)


def _status_frames(ws, seconds, *, stop=None):
    """Status frames, each with `_data`: its data rebased like the page's
    (a delta folds onto the last frame's)."""
    out, cur = [], {}
    end, beat = time.monotonic() + seconds, 0.0
    while time.monotonic() < end:
        if time.monotonic() - beat > 0.2:
            ws.send_json({"cmd": "heartbeat"})
            beat = time.monotonic()
        m = _receive(ws, 0.3)
        if m is None or m.get("type") == "websocket.close":
            continue
        f = _decode(m)
        if f.get("type") in ("status", "status_delta"):
            cur = dict(f.get("data") or {}) if f["type"] == "status" else {**cur, **(f.get("data") or {})}
            f["_data"] = cur
            out.append(f)
            if stop is not None and stop(f):
                break
    return out


class TestEnvelopeField(unittest.TestCase):
    def test_an_envelope_names_its_epoch_only_when_it_qualifies(self):
        msg = ws_fanout.build_status_envelope(status_data={}, errors=[], clients_list=[], armed=False)
        self.assertNotIn("vis_epoch", msg)
        msg = ws_fanout.build_status_envelope(status_data={}, errors=[], clients_list=[], armed=False, vis_epoch=4)
        self.assertEqual(msg["vis_epoch"], 4)

    def test_a_publication_names_the_cycle_its_poll_began_in(self):
        pub = ws_fanout.StatusPublication(gen=1, status=None, status_dict=None, data_msgpack=None, errors=[],
                                          clients_list=[], probe_updates={}, trip_basis={})
        self.assertEqual(pub.poll_cycle, 0, "a publication without a cycle qualifies for no show")


class TestOnTheRoute(unittest.TestCase):
    def setUp(self):
        self.h = _Harness()
        self.h.__enter__()
        self.addCleanup(self.h.__exit__)
        # (diagnosis: on a failure the captured output names how each
        # connection ended)
        self.addCleanup(lambda: print("DISCONNECTS", self.h.tags("ws.disconnect"), "ENDED",
                                      self.h.tags("ws.connection_ended"), "HBSTALL", self.h.tags("safety.hb_stall_disarmed")))

    def test_the_reader_takes_an_integer_epoch_and_refuses_a_bool_or_negative(self):
        with TestClient(gateway.app) as client:
            before = set(gw_state._clients)
            with client.websocket_connect("/ws") as ws:
                ws.send_json({"cmd": "hello", "session": "ep", "resume_armed": False})
                _status_frames(ws, 0.5)
                cid = (set(gw_state._clients) - before).pop()
                c = gw_state._clients[cid]
                ws.send_json({"cmd": "tab_visibility", "hidden": False, "epoch": 5})
                _status_frames(ws, 0.5)
                self.assertEqual((c.vis_epoch, c.hidden), (5, False))
                for bad in (True, -1, 2.5, "6"):
                    ws.send_json({"cmd": "tab_visibility", "hidden": True, "epoch": bad})
                    _status_frames(ws, 0.3)
                    self.assertEqual((c.vis_epoch, c.hidden), (5, False), f"epoch {bad!r} changed the state")
                bad = [e for e in self.h.tags("ws.tab_visibility_malformed") if e.get("field") == "epoch"]
                self.assertEqual(len(bad), 4)
                # an older page: no epoch — the visibility changes, the epoch stays
                ws.send_json({"cmd": "tab_visibility", "hidden": False})
                _status_frames(ws, 0.3)
                self.assertEqual(c.vis_epoch, 5)

    def test_frames_after_a_show_carry_its_epoch_and_hidden_frames_none(self):
        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            ws.send_json({"cmd": "hello", "session": "ep2", "resume_armed": False})
            early = _status_frames(ws, 0.4)
            self.assertTrue(early and all(f.get("vis_epoch") is None for f in early), "no epoch told: none qualifies")
            ws.send_json({"cmd": "tab_visibility", "hidden": False, "epoch": 1})
            frames = _status_frames(ws, 3.0, stop=lambda f: f.get("vis_epoch") == 1)
            self.assertEqual(frames[-1].get("vis_epoch"), 1)
            self.assertTrue(all(f.get("vis_epoch") in (None, 1) for f in frames))

    def test_a_recording_selected_before_a_hide_show_never_carries_the_new_epoch(self):
        """R516 rest B: the loop's viewer_init send held between the recording
        and the envelope; hide, a new machine state, show; then release."""
        held = threading.Event()
        release = threading.Event()
        # the status loop sends through the measured sender (a terminal
        # outcome ends the connection, R555): the hold sits there
        real_send = gateway.ws_send_measured

        async def send(ws, obj):
            if obj.get("type") == "viewer_init" and not release.is_set():
                held.set()
                while not release.is_set():
                    await asyncio.sleep(0.01)
            return await real_send(ws, obj)

        self.addCleanup(setattr, gateway, "ws_send_measured", real_send)
        gateway.ws_send_measured = send
        stat = link_fixture.current().stat
        if hasattr(stat, "task_mode"):
            self.addCleanup(setattr, stat, "task_mode", stat.task_mode)
        else:
            self.addCleanup(lambda: hasattr(stat, "task_mode") and delattr(stat, "task_mode"))
        stat.task_mode = MANUAL
        with TestClient(gateway.app) as client:
            before = set(gw_state._clients)
            with client.websocket_connect("/ws") as ws:
                ws.send_json({"cmd": "hello", "session": "ep3", "resume_armed": False})
                ws.send_json({"cmd": "tab_visibility", "hidden": False, "epoch": 1})
                self.assertTrue(held.wait(10), "the status loop reached its viewer_init send")
                cid = (set(gw_state._clients) - before).pop()
                c = gw_state._clients[cid]
                # the page hides, the machine starts a program, the page shows
                ws.send_json({"cmd": "tab_visibility", "hidden": True, "epoch": 2})
                stat.task_mode = AUTO
                cyc = gw_state._poll_cycle
                deadline = time.monotonic() + 5
                while gw_state._poll_cycle < cyc + 2 and time.monotonic() < deadline:
                    time.sleep(0.02)   # a poll has seen AUTO
                ws.send_json({"cmd": "tab_visibility", "hidden": False, "epoch": 3})
                deadline = time.monotonic() + 3
                while c.vis_epoch != 3 and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(c.vis_epoch, 3)
                release.set()
                frames = _status_frames(ws, 4.0, stop=lambda f: f.get("vis_epoch") == 3)
        self.assertTrue(frames, "status after the release")
        self.assertNotEqual(frames[0].get("vis_epoch"), 3, "the held recording went out with the NEW epoch")
        fresh = [f for f in frames if f.get("vis_epoch") == 3]
        self.assertTrue(fresh, "a recording after the show qualifies")
        for f in fresh:
            self.assertEqual(f["_data"].get("task_mode"), AUTO, "a qualified frame shows the machine as of after the show")

    def test_a_poll_in_flight_at_the_show_does_not_qualify_for_it(self):
        """The show boundary (R516 rest B): a poll that read the machine BEFORE
        the show and publishes after it is no fresh recording — only a poll
        begun after the show carries the new epoch."""
        block, in_poll, go = threading.Event(), threading.Event(), threading.Event()
        real_poll = gateway._poll_and_serialize

        def poll():
            r = real_poll()
            if block.is_set():
                block.clear()
                in_poll.set()
                go.wait(10)
            return r

        self.addCleanup(setattr, gateway, "_poll_and_serialize", real_poll)
        gateway._poll_and_serialize = poll
        stat = link_fixture.current().stat
        if hasattr(stat, "task_mode"):
            self.addCleanup(setattr, stat, "task_mode", stat.task_mode)
        else:
            self.addCleanup(lambda: hasattr(stat, "task_mode") and delattr(stat, "task_mode"))
        stat.task_mode = MANUAL
        with TestClient(gateway.app) as client:
            before = set(gw_state._clients)
            with client.websocket_connect("/ws") as ws:
                ws.send_json({"cmd": "hello", "session": "ep4", "resume_armed": False})
                ws.send_json({"cmd": "tab_visibility", "hidden": False, "epoch": 1})
                _status_frames(ws, 3.0, stop=lambda f: f.get("vis_epoch") == 1)
                c = gw_state._clients[(set(gw_state._clients) - before).pop()]
                block.set()
                self.assertTrue(in_poll.wait(5), "a poll read MANUAL and holds")
                ws.send_json({"cmd": "tab_visibility", "hidden": True, "epoch": 2})
                stat.task_mode = AUTO
                ws.send_json({"cmd": "tab_visibility", "hidden": False, "epoch": 3})
                deadline = time.monotonic() + 3
                while c.vis_epoch != 3 and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(c.vis_epoch, 3)
                go.set()
                frames = _status_frames(ws, 4.0, stop=lambda f: f.get("vis_epoch") == 3)
        fresh = [f for f in frames if f.get("vis_epoch") == 3]
        self.assertTrue(fresh, "a poll begun after the show qualifies")
        for f in fresh:
            self.assertEqual(f["_data"].get("task_mode"), AUTO, "the poll in flight at the show carried the new epoch")


if __name__ == "__main__":
    unittest.main()
