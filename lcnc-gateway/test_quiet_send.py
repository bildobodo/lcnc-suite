"""The quiet send (Q-F16-1 plan v3 / v3.1 / v3.2, Codex R650–R652, Fable
QF5/QF6): the poller keeps its rate; a connection whose frame carries nothing
but noise skips the SEND down to the idle rate. Only the status send and its
bookkeeping are skipped — the rest of the pass runs. A silent client is
judged outside the pass, by its own task (test_client_watch.py).

Pure rules (ws_fanout / status_runtime):
- the P1 rule: only the MDI/AUTO mode keeps the poll fast; homing, a tool
  change, motion, an unsteady or unknown eoffset, an unread state are active;
- noise with bounds: a length place within 0.5 µm (mm and inch), an angle or
  an unmapped place exactly, a validity change always; `eoffset_z` against the
  value last SENT (two references); `current_vel` only inside the P1 bound;
- the envelope's state by encoded value: the provenance counters of
  `trip_basis` out, events and one-shot bookings out, an in-place change seen;
- the decision's order (active compares nothing; the compare runs during the
  hold — R652 B8) and the due-time grid without catch-up series.

On the route (the real client loop, a TestClient):
- a quiet machine gets ~5 frames/s, a non-quiet one every publication;
- every publication is a pass, sent or not, and the look for a silent client
  goes on beside it (MT650-01);
- a discrete change leaves in the same pass and starts 2 s of full rate;
- an event leaves every time, also twice the same;
- `tool_meta` per connection: a version raised while the library is read
  stays open (MT651-01).
"""
import asyncio
import collections
import contextlib
import json
import pathlib
import re
import shutil
import statistics
import tempfile
import time
import unittest
from unittest import mock

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

from fastapi.testclient import TestClient  # noqa: E402

import gateway  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_machine  # noqa: E402
import gw_tools  # noqa: E402
import gateway_source  # noqa: E402
import link_fixture  # noqa: E402
from side_read import SideRead  # noqa: E402
import status_runtime  # noqa: E402
import tool_store  # noqa: E402
import ws_fanout as wf  # noqa: E402
from test_vis_epoch import _receive  # noqa: E402
from test_ws_command_worker import _Harness, _decode  # noqa: E402

MM = wf.length_tolerance("mm")
INCH = wf.length_tolerance("inch")


# ---------------------------------------------------------------- pure rules
class TheBound(unittest.TestCase):
    def test_half_a_micrometre_in_machine_units(self):
        self.assertEqual(MM, 0.0005)
        self.assertAlmostEqual(INCH, 0.0005 / 25.4)
        self.assertEqual(wf.length_tolerance(None), 0.0)
        self.assertEqual(wf.length_tolerance("furlong"), 0.0)

    def test_the_inch_edge_counts(self):
        """Codex R652: 0.0000199 in are 0.50546 µm — past the bound (a
        rounded 0.00002 in would have let it rest)."""
        last = {"machine_pos": [1.0, 2.0, 3.0]}
        cur = {"machine_pos": [1.0 + 0.0000199, 2.0, 3.0]}
        self.assertEqual(wf.data_change(last, cur, ["machine_pos"], {"machine_pos": (True,) * 3}, INCH),
                         "machine_pos")
        cur = {"machine_pos": [1.0 + 0.0000196, 2.0, 3.0]}
        self.assertIsNone(wf.data_change(last, cur, ["machine_pos"], {"machine_pos": (True,) * 3}, INCH))


class TheNoise(unittest.TestCase):
    masks = {"machine_pos": (True, True, True, False), "joint_pos": (True, True, True, False),
             "work_pos": (True, True, True, False), "dtg": wf.CANON_LINEAR}

    def change(self, last, cur, tol=MM):
        keys = [k for k in set(last) | set(cur) if last.get(k) != cur.get(k)]
        return wf.data_change(last, cur, sorted(keys), self.masks, tol)

    def test_a_length_within_the_bound_rests_past_it_sends(self):
        last = {"machine_pos": [0.0, 0.0, 0.0, 10.0]}
        self.assertIsNone(self.change(last, {"machine_pos": [0.0004, -0.0004, 0.0, 10.0]}))
        self.assertEqual(self.change(last, {"machine_pos": [0.0006, 0.0, 0.0, 10.0]}), "machine_pos")

    def test_the_bound_is_against_the_value_last_sent_not_the_previous_tick(self):
        sent = {"work_pos": [0.0, 0.0, 0.0, 0.0]}
        # three ticks of 0.0002 each: the third is 0.0006 from what was sent
        self.assertIsNone(self.change(sent, {"work_pos": [0.0004, 0.0, 0.0, 0.0]}))
        self.assertEqual(self.change(sent, {"work_pos": [0.0006, 0.0, 0.0, 0.0]}), "work_pos")

    def test_an_angle_place_counts_exactly(self):
        last = {"joint_pos": [0.0, 0.0, 0.0, 10.0]}
        self.assertEqual(self.change(last, {"joint_pos": [0.0, 0.0, 0.0, 10.0000001]}), "joint_pos")

    def test_an_unmapped_vector_counts_exactly(self):
        last, cur = {"machine_pos": [0.0, 0.0]}, {"machine_pos": [0.0001, 0.0]}
        self.assertEqual(wf.data_change(last, cur, ["machine_pos"], {"machine_pos": None}, MM), "machine_pos")

    def test_a_validity_or_shape_change_always_sends(self):
        last = {"machine_pos": [0.0, 0.0, 0.0, 0.0]}
        self.assertEqual(self.change(last, {"machine_pos": [float("nan"), 0.0, 0.0, 0.0]}), "machine_pos")
        self.assertEqual(self.change(last, {"machine_pos": None}), "machine_pos")
        self.assertEqual(self.change(last, {"machine_pos": [0.0, 0.0, 0.0]}), "machine_pos")
        self.assertEqual(self.change({"spindle_load": 3.0}, {"spindle_load": None}), "spindle_load")
        self.assertEqual(self.change({"spindle_speed_actual": None}, {"spindle_speed_actual": 0.0}),
                         "spindle_speed_actual")
        self.assertIsNone(self.change({"spindle_speed_actual": 1000.0}, {"spindle_speed_actual": 1003.0}))

    def test_nan_staying_nan_is_no_change(self):
        self.assertIsNone(self.change({"spindle_load": float("nan")}, {"spindle_load": float("nan")}))

    def test_the_eoffset_has_two_references(self):
        """Codex R651: +0.49 µm sent, −0.49 µm now — both inside P1's bound
        around 0, but 0.98 µm from what this connection has: send."""
        self.assertEqual(self.change({"eoffset_z": 0.00049}, {"eoffset_z": -0.00049}), "eoffset_z")
        self.assertIsNone(self.change({"eoffset_z": 0.00049}, {"eoffset_z": 0.0}))

    def test_velocity_rests_only_inside_the_p1_bound(self):
        self.assertIsNone(self.change({"current_vel": 0.0}, {"current_vel": 0.0009}))
        self.assertEqual(self.change({"current_vel": 0.0}, {"current_vel": 0.002}), "current_vel")

    def test_a_discrete_change_wins_over_a_measured_one_in_both_orders(self):
        """Codex R653 MT-I116: a position past its bound and a changed
        override in one frame — the override decides (it holds the rate),
        whichever key the diff names first."""
        last = {"machine_pos": [0.0, 0.0, 0.0, 0.0], "feed_override": 1.0}
        cur = {"machine_pos": [0.0006, 0.0, 0.0, 0.0], "feed_override": 0.9}
        for keys in (["machine_pos", "feed_override"], ["feed_override", "machine_pos"]):
            self.assertEqual(wf.data_change(last, cur, keys, self.masks, MM), "feed_override", keys)
        # a measured value alone: the first exceeded one
        cur = {"machine_pos": [0.0006, 0.0, 0.0, 0.0], "feed_override": 1.0, "current_vel": 0.5}
        self.assertEqual(wf.data_change(last, cur, ["machine_pos", "current_vel"], self.masks, MM),
                         "machine_pos")

    def test_the_clock_is_noise_and_every_other_field_discrete(self):
        self.assertIsNone(self.change({"ts": 1.0}, {"ts": 2.0}))
        for k, a, b in (("rotary_abc", [0.009, 0, 0], [0.011, 0, 0]), ("spindle_speed", 0, 1000),
                        ("feed_override", 1.0, 0.99), ("probe_input", False, True),
                        ("some_new_field", None, 1)):
            self.assertEqual(self.change({k: a}, {k: b}), k)


class ThePlaceTypes(unittest.TestCase):
    def test_a_joint_vector_is_masked_by_its_configured_joints_whatever_its_width(self):
        """Codex R653 MT-I115: LinuxCNC 2.9 hands 16 joint places; the
        configured joints' types on their places, every place past them exact."""
        m = wf.vector_mask("joint", 16, (True, True, True), (True, True, True))
        self.assertEqual(m, (True, True, True) + (False,) * 13)
        self.assertEqual(wf.vector_mask("joint", 3, (True, True, True), (True, True, True)), (True,) * 3)
        # a rotary joint, the axis set agreeing (X Y Z A)
        self.assertEqual(wf.vector_mask("joint", 16, (True, True, True, False), (True, True, True, False)),
                         (True, True, True, False) + (False,) * 12)
        # a disagreement at a place: exact there
        self.assertEqual(wf.vector_mask("joint", 3, (True, False, True), (True, True, True)), (True, False, True))
        # a gantry (4 joints, 3 axes): the joint types alone
        self.assertEqual(wf.vector_mask("joint", 16, (True,) * 4, (True,) * 3), (True,) * 4 + (False,) * 12)
        # unknown types, or a vector shorter than the configured joints: exact
        self.assertIsNone(wf.vector_mask("joint", 16, None, (True, True, True)))
        self.assertIsNone(wf.vector_mask("joint", 2, (True, True, True), None))

    def test_a_compact_world_vector_takes_the_axis_set_and_an_unknown_source_nothing(self):
        self.assertEqual(wf.vector_mask("axis", 4, (True,) * 5, (True, True, True, False)),
                         (True, True, True, False))
        self.assertIsNone(wf.vector_mask("axis", 16, (True,) * 3, (True, True, True)))
        self.assertIsNone(wf.vector_mask(None, 3, (True,) * 3, (True,) * 3))
        self.assertIsNone(wf.vector_mask("canonical", 9, (True,) * 3, (True,) * 3))

    def test_joint_types_and_axis_mask(self):
        self.assertEqual(status_runtime.joint_linear_of([{"jointType": 1}, {"jointType": 2}], 2), (True, False))
        self.assertIsNone(status_runtime.joint_linear_of([{"jointType": 1}, {}], 2))
        self.assertIsNone(status_runtime.joint_linear_of(None, 0))
        self.assertEqual(status_runtime.axis_linear_of(0b100111), (True, True, True, False))   # X Y Z C
        self.assertIsNone(status_runtime.axis_linear_of(0))


class TheEnvelope(unittest.TestCase):
    enc = staticmethod(gateway._quiet_encoder.encode)

    def state(self, m):
        return wf.envelope_state(m, self.enc)

    def base(self, **kw):
        m = {"type": "status", "data": {"x": 1}, "errors": [], "clients": [{"ip": "a", "armed": False}],
             "armed": False, "coord_basis": {"read": {"at": 1}},
             "trip_basis": {"gen": 5, "epoch": "E", "latched": False, "stale": False, "read": 1.0,
                            "reader_seq": 3, "arrival": 2.0, "t_pub": 4.0}}
        m.update(kw)
        return m

    def test_provenance_counters_are_no_change_the_latch_is(self):
        a = self.state(self.base())
        b = self.base()
        b["trip_basis"] = dict(b["trip_basis"], gen=6, read=1.1, reader_seq=4, arrival=2.1, t_pub=4.1)
        self.assertIsNone(wf.envelope_change(a, self.state(b)))
        b["trip_basis"]["latched"] = True
        self.assertEqual(wf.envelope_change(a, self.state(b)), "trip_basis")
        b["trip_basis"]["latched"] = None   # a failed read
        self.assertEqual(wf.envelope_change(a, self.state(b)), "trip_basis")

    def test_appearing_and_vanishing_state_both_count(self):
        a = self.state(self.base())
        self.assertEqual(wf.envelope_change(a, self.state(self.base(safety_trip={"id": "x"}))), "safety_trip")
        with_ack = self.state(self.base(safety_trip_acked={"id": "x"}))
        self.assertEqual(wf.envelope_change(with_ack, a), "safety_trip_acked")

    def test_an_in_place_change_is_seen(self):
        m = self.base()
        a = self.state(m)
        m["coord_basis"]["read"]["at"] = 2   # the same object, changed in place
        self.assertEqual(wf.envelope_change(a, self.state(m)), "coord_basis")

    def test_events_and_one_shot_bookings_are_outside_the_state(self):
        a = self.state(self.base())
        b = self.base(errors=[{"kind": "x"}], tool_meta={"d": 1}, toolsetter_booking={"version": 2},
                      probe_calibration={}, cal_candidate=None, probe_booking={}, probe_results={"1": 2},
                      timing={"server_ms": 1})
        self.assertIsNone(wf.envelope_change(a, self.state(b)))


class TheDecision(unittest.TestCase):
    def decide(self, **kw):
        calls = []
        args = dict(p1_quiet=True, hold_over=True, duty=None, event=False, booking=False, have_base=True,
                    env_key=lambda: calls.append("env"), data_key=lambda: calls.append("data"),
                    client_hold=False, due=False)
        args.update(kw)
        return wf.quiet_decision(**args), calls

    def test_the_active_path_compares_nothing(self):
        (r, ch), calls = self.decide(p1_quiet=False)
        self.assertEqual((r, ch, calls), ("active", False, []))

    def test_duty_event_booking_base_come_before_the_compare(self):
        self.assertEqual(self.decide(duty="first")[0], ("first", False))
        self.assertEqual(self.decide(event=True)[0], ("event", True))
        self.assertEqual(self.decide(booking=True)[0], ("booking", True))
        (r, ch), calls = self.decide(have_base=False)
        self.assertEqual((r, ch, calls), ("base", False, []))

    def test_a_change_during_the_hold_starts_this_connections_hold(self):
        """Codex R652 B8: the compare runs while only the hold keeps the rate."""
        (r, ch), _ = self.decide(hold_over=False, env_key=lambda: "armed")
        self.assertEqual((r, ch), ("envelope:armed", True))
        (r, ch), _ = self.decide(hold_over=False, data_key=lambda: "feed_override")
        self.assertEqual((r, ch), ("data:feed_override", True))
        (r, ch), calls = self.decide(hold_over=False)
        self.assertEqual((r, ch, calls), ("hold", False, ["env", "data"]))

    def test_then_the_client_hold_the_grid_and_the_skip(self):
        self.assertEqual(self.decide(client_hold=True)[0], ("client_hold", False))
        self.assertEqual(self.decide(due=True)[0], ("due", False))
        self.assertEqual(self.decide()[0], (None, False))


class TheGrid(unittest.TestCase):
    def run_grid(self, tick, jitter, period=0.2, seconds=30.0):
        half = 0.5 / 30
        t, due, sends = 0.0, 0.0, []
        k = 0
        while t < seconds:
            k += 1
            t = k * tick + jitter(k)
            if t >= due - half:
                # the first quiet frame is the base (a forced send), then the grid
                due = wf.next_due(t, due, period, regular=bool(sends))
                sends.append(t)
        return [round((b - a) * 1000) for a, b in zip(sends, sends[1:])]

    def test_six_ticks_without_drift_or_catch_up(self):
        gaps = self.run_grid(1 / 30, lambda k: 0.0)
        self.assertTrue(all(199 <= g <= 201 for g in gaps), set(gaps))

    def test_with_jitter_a_period_stays_a_period(self):
        gaps = self.run_grid(0.034, lambda k: ((k * 7919) % 11 - 5) / 1000)
        self.assertLessEqual(max(gaps), 245, gaps)
        self.assertGreaterEqual(statistics.median(gaps), 170)
        self.assertAlmostEqual(len(gaps) / 30.0, 5.0, delta=0.6)

    def test_a_late_poll_brings_no_catch_up_series(self):
        # a 0.6 s stall: the next due time starts from the send, not the past
        due = wf.next_due(1.0, 0.2, 0.2, regular=True)
        self.assertAlmostEqual(due, 1.2)

    def test_an_idle_rate_at_or_above_the_poll_rate_sends_every_tick(self):
        gaps = self.run_grid(1 / 30, lambda k: 0.0, period=1 / 30)
        self.assertTrue(all(33 <= g <= 34 for g in gaps), set(gaps))


class _St:
    def __init__(self, **kw):
        d = dict(interp_state=linuxcnc.INTERP_IDLE, task_mode=linuxcnc.MODE_MDI, current_vel=0.0,
                 inpos=True, paused=False, tool_change_requested=False, homing_active=False, eoffset_z=0.0)
        d.update(kw)
        self.__dict__.update(d)


class TheP1Rule(unittest.TestCase):
    def r(self, ref=0.0, stale=False, queued=0, **kw):
        return status_runtime.quiet_reason(_St(**kw), stale, ref, MM, queued)

    def test_only_the_mode_keeps_it_fast(self):
        self.assertEqual(self.r(), (None, 0.0))
        self.assertEqual(self.r(task_mode=linuxcnc.MODE_AUTO)[0], None)
        self.assertEqual(self.r(task_mode=linuxcnc.MODE_MANUAL)[0], "mode")

    def test_every_other_reason_and_every_unknown_is_active(self):
        for kw, why in ((dict(interp_state=linuxcnc.INTERP_READING), "interp"), (dict(paused=None), "paused"),
                        (dict(paused=True), "paused"), (dict(current_vel=0.01), "motion"),
                        (dict(inpos=False), "inpos"), (dict(tool_change_requested=None), "tool_change"),
                        (dict(homing_active=True), "homing"), (dict(homing_active=None), "homing"),
                        (dict(eoffset_z=None), "eoffset_unknown"), (dict(eoffset_z=float("inf")), "eoffset_unknown"),
                        (dict(task_mode=None), "unknown")):
            self.assertEqual(self.r(**kw)[0], why, kw)
        self.assertEqual(self.r(stale=True)[0], "unknown")
        self.assertEqual(status_runtime.quiet_reason(None, False, 0.0, MM, 0)[0], "unknown")

    def test_only_a_known_empty_mdi_queue_and_a_finite_velocity_rest(self):
        """Codex R653 MT-I117 (plan v3.1 A: queued_mdi_commands == 0)."""
        self.assertEqual(self.r(queued=1)[0], "mdi_queue")
        self.assertEqual(self.r(queued=None)[0], "mdi_queue_unknown")
        self.assertEqual(self.r(current_vel=float("nan"))[0], "velocity_unknown")
        self.assertEqual(self.r(current_vel=float("-inf"))[0], "velocity_unknown")
        self.assertEqual(self.r(queued=0, current_vel=-0.0009)[0], None)

    def test_the_eoffset_reference_follows_a_step(self):
        self.assertEqual(self.r(ref=0.0, eoffset_z=0.0004), (None, 0.0))
        self.assertEqual(self.r(ref=0.0, eoffset_z=0.0006), ("eoffset", 0.0006))
        self.assertEqual(self.r(ref=0.0006, eoffset_z=0.0006), (None, 0.0006))
        self.assertEqual(self.r(ref=None, eoffset_z=0.0), ("eoffset", 0.0))

    def test_homing_is_active_for_the_poller_too(self):
        st = _St(task_mode=linuxcnc.MODE_MANUAL, homing_active=True)
        self.assertTrue(gateway._poll_is_active(st, False))
        st.homing_active = False
        self.assertFalse(gateway._poll_is_active(st, False))


# ---------------------------------------------------------------- on the route
def _declares(unit):
    """The cycle's INI facts of a machine that declares `unit`."""
    return SideRead("test facts", lambda seq: gw_facts._LinkFacts(unit))


class _Route(unittest.TestCase):
    """The real client loop against the real poller (fake binding), the P1
    rule patched to the case at hand, the adaptive poll on."""

    reason = None   # what quiet_reason answers (None = quiet)
    real_rule = False   # True: the real P1 rule (no patch)

    def setUp(self):
        self.h = _Harness()
        self.h.__enter__()
        self.addCleanup(self.h.__exit__)
        saved = (gw_state._ADAPTIVE_POLL_ENABLED, status_runtime.quiet_reason, gw_state._quiet_from,
                 gateway._HB_STALL_SEC, gw_tools.load_tool_library_marked, gw_tools._tool_meta_version,
                 gw_machine.get_machine_units, gw_state._quiet_tol, gw_facts._link_facts,
                 gw_tools._TOOL_META_RETRY_S)

        def restore():
            (gw_state._ADAPTIVE_POLL_ENABLED, status_runtime.quiet_reason, gw_state._quiet_from,
             gateway._HB_STALL_SEC, gw_tools.load_tool_library_marked, gw_tools._tool_meta_version,
             gw_machine.get_machine_units, gw_state._quiet_tol, gw_facts._link_facts,
             gw_tools._TOOL_META_RETRY_S) = saved
        self.addCleanup(restore)
        gw_state._ADAPTIVE_POLL_ENABLED = True
        gw_state._quiet_from = 0.0
        # the fake binding has no INI: no unit is declared and the bound would
        # be 0 (every change counts — the safe default); a mm machine here
        gw_machine.get_machine_units = lambda: "mm"
        gw_facts._link_facts = _declares("mm")
        gw_state._quiet_tol = (object(), 0.0)   # re-read on the first cycle
        if not type(self).real_rule:
            status_runtime.quiet_reason = lambda st, stale, ref, tol, queued: (type(self).reason, ref)
        # every decision, for the failure messages: what kept frames going
        self.decisions = []
        real_qd = wf.quiet_decision

        self.started = []   # the decisions that started this connection's hold

        def qd(**kw):
            r = real_qd(**kw)
            self.decisions.append((time.monotonic(), r[0]))
            if r[1]:
                self.started.append((time.monotonic(), r[0]))
            return r
        self.addCleanup(setattr, wf, "quiet_decision", real_qd)
        wf.quiet_decision = qd
        stat = link_fixture.current().stat
        # a configured XYZ machine as LinuxCNC 2.9 reports it: three linear
        # joints, 16 joint places (EMCMOT_MAX_JOINTS — Codex R653 MT-I115)
        joint = tuple({"jointType": 1, "homing": False} for _ in range(3))
        for k, v in (("feedrate", 1.0), ("task_mode", linuxcnc.MODE_MDI), ("joints", 3),
                     ("joint", joint), ("axis_mask", 7), ("queued_mdi_commands", 0),
                     ("joint_actual_position", (0.0,) * 16)):
            if hasattr(stat, k):
                self.addCleanup(setattr, stat, k, getattr(stat, k))
            else:
                self.addCleanup(lambda k=k: hasattr(stat, k) and delattr(stat, k))
            setattr(stat, k, v)
        self.stat = stat

    def frames(self, ws, seconds, *, hb=0.2, stop=None):
        out, end, beat = [], time.monotonic() + seconds, 0.0
        while time.monotonic() < end:
            if hb and time.monotonic() - beat > hb:
                ws.send_json({"cmd": "heartbeat"})
                beat = time.monotonic()
            m = _receive(ws, 0.3)
            if m is None or m.get("type") == "websocket.close":
                continue
            f = _decode(m)
            if f.get("type") in ("status", "status_delta"):
                out.append((time.monotonic(), f))
                if stop is not None and stop(f):
                    break
        return out

    def pump(self, wss, seconds):
        """Frames of several connections, every one kept alive by heartbeats."""
        out = {id(w): [] for w in wss}
        end, beat = time.monotonic() + seconds, 0.0
        while time.monotonic() < end:
            if time.monotonic() - beat > 0.2:
                for w in wss:
                    w.send_json({"cmd": "heartbeat"})
                beat = time.monotonic()
            for w in wss:
                m = _receive(w, 0.02)
                if m is None or m.get("type") == "websocket.close":
                    continue
                f = _decode(m)
                if f.get("type") in ("status", "status_delta"):
                    out[id(w)].append((time.monotonic(), f))
        return [out[id(w)] for w in wss]

    def wait_skipping(self, ws, seconds=6.0):
        """Read until this connection's frames are being SKIPPED (a None
        decision in the last 0.3 s) — a real change of the fake binding
        holds 2 s of full rate; never assert inside the TestClient block."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.frames(ws, 0.3)
            now = time.monotonic()
            if None in [r for t, r in self.decisions if t >= now - 0.3]:
                return True
        return False

    def settle(self, ws):
        """Past the hold after connecting AND past one connection hold: the
        lifespan's first polls may still see the binding being set up (one
        data change ~0.5 s in) — a change correctly holds 2 s of full rate."""
        self.frames(ws, 3.6)

    @contextlib.contextmanager
    def opened(self, client, session):
        """A connection closed whatever happens: an open one makes the
        TestClient's exit wait for ever (a failed assert hung the run)."""
        ws, _c = self.connect(client, session)
        try:
            yield ws
        finally:
            ws.__exit__(None, None, None)

    def connect(self, client, session):
        before = set(gw_state._clients)
        ws = client.websocket_connect("/ws").__enter__()
        ws.send_json({"cmd": "hello", "session": session, "resume_armed": False})
        self.frames(ws, 0.3)
        cid = (set(gw_state._clients) - before).pop()
        return ws, gw_state._clients[cid]

    def changes(self, t0, t1):
        """The real changes decided between t0 and t1 (a change holds 2 s)."""
        return [(round(t - t0, 2), r) for t, r in self.decisions
                if t0 <= t <= t1 and r and r.startswith(("envelope:", "data:", "event", "booking"))]

    def rate(self, frames):
        ts = [t for t, _ in frames]
        return (len(ts) - 1) / (ts[-1] - ts[0]) if len(ts) > 1 else 0.0


class AQuietMachine(_Route):
    reason = None

    def test_gets_the_idle_rate_and_every_publication_is_a_pass(self):
        calls = []
        real = gateway._hb_stalled
        self.addCleanup(setattr, gateway, "_hb_stalled", real)
        gateway._hb_stalled = lambda *a: (calls.append(1), real(*a))[1]
        with TestClient(gateway.app) as client:
            with self.opened(client, "quiet") as ws:
                self.settle(ws)
                for _try in range(4):
                    gen0, calls[:] = gw_state._status_gen, []
                    got = self.frames(ws, 3.0)
                    pubs, looks = gw_state._status_gen - gen0, len(calls)
                    changes = self.changes(got[0][0] - 2.1, got[-1][0])
                    if not changes:
                        break   # a window no real change (and its hold) touched
        self.assertEqual(changes, [], "no window without a change in four tries")
        self.assertGreater(pubs, 60, "the poller keeps its rate (stale reader: 30 Hz)")
        why = collections.Counter(r for t, r in self.decisions if got[0][0] <= t <= got[-1][0])
        self.assertAlmostEqual(self.rate(got), 5.0, delta=1.2, msg=str(why))
        gaps = [round((b[0] - a[0]) * 1000) for a, b in zip(got, got[1:])]
        self.assertLess(statistics.median(gaps), 260, gaps)
        # MT650-01: a skipped send skips no pass …
        passes = sum(why.values())
        self.assertGreater(passes, 0.8 * pubs, (passes, pubs, len(got)))
        # … and the look for a silent client goes on beside the passes (3 s of
        # frames, one look every _CLIENT_WATCH_S)
        self.assertGreaterEqual(looks, 3, (looks, passes))

    def test_a_discrete_change_leaves_in_the_same_pass_and_holds_the_rate(self):
        with TestClient(gateway.app) as client:
            with self.opened(client, "change") as ws:
                self.settle(ws)
                skipping = self.wait_skipping(ws)
                self.stat.feedrate = 0.5
                t0 = time.monotonic()
                got = self.frames(ws, 1.5)
        self.assertTrue(skipping, "the connection was not skipping before the change (Fable QF7-03)")
        first = next(t for t, f in got if (f.get("data") or {}).get("feed_override") == 0.5)
        self.assertLess(first - t0, 0.15, "the change waited for the grid")
        after = [(t, f) for t, f in got if first <= t <= first + 1.5]
        self.assertGreater(self.rate(after), 15, "2 s of full rate after a change")

    def test_a_creeping_position_is_never_more_than_the_bound_behind(self):
        """QF5-03 / MT650-03: a joint that creeps with the drives off (no
        trajectory velocity) is compared with what was SENT, so the client
        never lags it by more than the bound plus one poll step."""
        real = gateway._poll_and_serialize
        step = 0.0003
        pos = {"x": 0.0}

        def poll():
            pos["x"] += step
            self.stat.joint_actual_position = (pos["x"],) + (0.0,) * 15
            return real()
        self.addCleanup(setattr, gateway, "_poll_and_serialize", real)
        with TestClient(gateway.app) as client:
            with self.opened(client, "creep") as ws:
                self.settle(ws)
                t_start = time.monotonic()   # a decision precedes its frame's arrival
                gateway._poll_and_serialize = poll
                got = self.frames(ws, 1.5)
                gateway._poll_and_serialize = real
        xs, cur = [], None
        for _t, f in got:
            mp = (f.get("data") or {}).get("machine_pos")
            if mp is not None:
                cur = mp[0]
            if cur is not None:
                xs.append(cur)
        steps = [round(b - a, 6) for a, b in zip(xs, xs[1:]) if b != a]
        self.assertTrue(steps, "the creep never reached the client")
        # a measured value past its bound sends, but holds nothing (QF7-02;
        # only a hold a NOISE key started — a real change of the fake binding
        # may start one of its own, Fable QF8-03)
        holds = [r for t, r in self.started if t_start <= t <= got[-1][0]
                 and r.startswith("data:") and r[5:] in wf.NOISE_KEYS]
        self.assertEqual(holds, [], "a position step started this connection's 2 s hold")
        self.assertLessEqual(max(steps), 0.0005 + step + 1e-9, steps)

    def test_an_event_leaves_every_time_also_twice_the_same(self):
        real = wf.StatusPublication
        inject = {"n": 0}

        def pub(**kw):
            if inject["n"] > 0:
                inject["n"] -= 1
                kw["errors"] = [{"kind": "operator_text", "text": "same", "origin": "linuxcnc"}]
            return real(**kw)
        self.addCleanup(setattr, gateway._ws_fanout_mod, "StatusPublication", real)
        gateway._ws_fanout_mod.StatusPublication = pub
        with TestClient(gateway.app) as client:
            with self.opened(client, "events") as ws:
                self.settle(ws)
                skipping = self.wait_skipping(ws)
                inject["n"] = 2
                got = self.frames(ws, 1.0)
        self.assertTrue(skipping, "the connection was not skipping before the events (Fable QF7-03)")
        carrying = [f for _t, f in got if f.get("errors")]
        self.assertEqual(len(carrying), 2, [f.get("errors") for _t, f in got])

    def test_tool_meta_reaches_each_connection_also_a_version_raised_while_reading(self):
        """MT651-01: each connection has its own mark; a version raised while
        the library is read stays open and goes out on the next pass."""
        self.stat.tool_in_spindle = 7
        self.addCleanup(lambda: delattr(self.stat, "tool_in_spindle"))
        lib = {"7": {"type": "flat_end_mill", "flute_length": 20, "oal": 60}}
        bump = {"armed": False}

        def load():
            # the read returns what it read BEFORE a change that lands while
            # it runs: that connection sent 60 and must resend
            snap = {k: dict(v) for k, v in lib.items()}
            if bump["armed"]:
                bump["armed"] = False
                lib["7"] = dict(lib["7"], oal=70)
                gw_tools._tool_meta_version += 1
            return snap, False
        gw_tools.load_tool_library_marked = load
        with TestClient(gateway.app) as client:
            with self.opened(client, "tm-a") as a, self.opened(client, "tm-b") as b:
                self.pump([a, b], 3.6)
                bump["armed"] = True
                gw_tools._tool_meta_version += 1
                got_a, got_b = self.pump([a, b], 1.5)
        metas_a = [f["tool_meta"] for _t, f in got_a if "tool_meta" in f]
        metas_b = [f["tool_meta"] for _t, f in got_b if "tool_meta" in f]
        self.assertTrue(metas_a and metas_b, (len(metas_a), len(metas_b)))
        # the version raised during A's (or B's) read went out afterwards to BOTH
        self.assertEqual(metas_a[-1].get("oal"), 70, metas_a)
        self.assertEqual(metas_b[-1].get("oal"), 70, metas_b)


    def dithering(self, place, amp):
        """Every poll moves joint `place` between 0 and `amp` (16 places)."""
        real = gateway._poll_and_serialize
        n = {"i": 0}

        def poll():
            n["i"] += 1
            v = [0.0] * 16
            v[place] = amp if n["i"] % 2 else 0.0
            self.stat.joint_actual_position = tuple(v)
            return real()
        self.addCleanup(setattr, gateway, "_poll_and_serialize", real)
        gateway._poll_and_serialize = poll
        return real

    def test_a_16_wide_dither_inside_the_bound_is_skipped(self):
        """Codex R653 MT-I115: ±0.3 µm on a linear joint of LinuxCNC's 16
        joint places leaves at the idle rate — skipped frames, not one per tick."""
        with TestClient(gateway.app) as client:
            with self.opened(client, "dither") as ws:
                self.settle(ws)
                self.dithering(0, 0.0003)
                for _try in range(4):
                    gen0 = gw_state._status_gen
                    got = self.frames(ws, 3.0)
                    pubs = gw_state._status_gen - gen0
                    if not self.changes(got[0][0] - 2.1, got[-1][0]):
                        break
        why = collections.Counter(r for t, r in self.decisions if got[0][0] <= t <= got[-1][0])
        self.assertGreater(why[None], 0.6 * pubs, why)
        self.assertAlmostEqual(self.rate(got), 5.0, delta=1.2, msg=str(why))
        self.assertNotIn("data:joint_pos", why, why)

    def test_a_rotary_place_counts_exactly(self):
        """An angle joint (X Y Z A, jointType 2) compares exactly: 0.3 µ° of
        dither sends every tick — and holds nothing (a measured value)."""
        joint = tuple({"jointType": t, "homing": False} for t in (1, 1, 1, 2))
        for k, v in (("joints", 4), ("joint", joint), ("axis_mask", 0b1111)):
            self.addCleanup(setattr, self.stat, k, getattr(self.stat, k))
            setattr(self.stat, k, v)
        with TestClient(gateway.app) as client:
            with self.opened(client, "rotary") as ws:
                self.settle(ws)
                self.dithering(3, 0.0003)
                self.frames(ws, 0.3)
                gen0 = gw_state._status_gen
                got = self.frames(ws, 2.0)
                pubs = gw_state._status_gen - gen0
        why = collections.Counter(r for t, r in self.decisions if got[0][0] <= t <= got[-1][0])
        self.assertGreater(len(got), 0.8 * pubs, (len(got), pubs, why))
        self.assertGreater(why["data:joint_pos"], 0.5 * pubs, why)

    def test_tool_meta_after_a_failed_and_a_fallback_read_goes_out_again(self):
        """Codex R653 MT-I118: a read that raised or answered from the
        library's fallback books nothing — the connection asks again (at
        most every _TOOL_META_RETRY_S) and gets the value once it is read."""
        self.stat.tool_in_spindle = 7
        self.addCleanup(lambda: delattr(self.stat, "tool_in_spindle"))
        gw_tools._TOOL_META_RETRY_S = 0.4
        reads = []
        script = {"mode": "ok"}

        def load():
            reads.append((time.monotonic(), script["mode"]))
            if script["mode"] == "raise":
                script["mode"] = "fallback"
                raise OSError("temporarily unreadable")
            if script["mode"] == "fallback":
                script["mode"] = "ok70"
                return {"7": {"type": "flat_end_mill", "flute_length": 20, "oal": 60}}, True
            oal = 70 if script["mode"] == "ok70" else 60
            return {"7": {"type": "flat_end_mill", "flute_length": 20, "oal": oal}}, False
        gw_tools.load_tool_library_marked = load
        with TestClient(gateway.app) as client:
            with self.opened(client, "tm-fail") as ws:
                self.settle(ws)
                t_inj = time.monotonic()
                script["mode"] = "raise"
                gw_tools._tool_meta_version += 1
                got = self.frames(ws, 2.5)
        metas = [f["tool_meta"].get("oal") for _t, f in got if "tool_meta" in f]
        self.assertEqual(metas[-1:], [70], (metas, reads))
        modes = [m for _t, m in reads]
        self.assertEqual(modes[-3:], ["raise", "fallback", "ok70"], reads)
        gaps = [round(b[0] - a[0], 2) for a, b in zip(reads[-3:], reads[-2:])]
        self.assertTrue(all(g >= 0.35 for g in gaps), gaps)   # not every tick
        # the failed and the fallback read (60 again) force no frame: only the
        # clean read is a booking (Fable QF9-02)
        bookings = [r for t, r in self.decisions if t >= t_inj and r == "booking"]
        self.assertEqual(len(bookings), 1, bookings)

    def test_a_new_tool_is_read_at_once_while_a_retry_waits(self):
        """Fable QF9-01: the retry wait belongs to the selection that failed —
        a tool change during it is read on the next pass."""
        self.stat.tool_in_spindle = 7
        self.addCleanup(lambda: delattr(self.stat, "tool_in_spindle"))
        gw_tools._TOOL_META_RETRY_S = 3.0
        script = {"raise": False}
        lib = {"7": {"type": "flat_end_mill", "flute_length": 20, "oal": 60},
               "8": {"type": "flat_end_mill", "flute_length": 20, "oal": 80}}

        def load():
            if script["raise"]:
                script["raise"] = False
                raise OSError("temporarily unreadable")
            return {k: dict(v) for k, v in lib.items()}, False
        gw_tools.load_tool_library_marked = load
        with TestClient(gateway.app) as client:
            with self.opened(client, "tm-new") as ws:
                self.settle(ws)
                script["raise"] = True
                gw_tools._tool_meta_version += 1
                self.frames(ws, 0.3)
                t_switch = time.monotonic()
                self.stat.tool_in_spindle = 8
                got = self.frames(ws, 1.2)
        firsts = [t for t, f in got if (f.get("tool_meta") or {}).get("oal") == 80]
        self.assertTrue(firsts, "the new tool's tool_meta waited for the retry")
        self.assertLess(firsts[0] - t_switch, 0.5)

    def test_the_same_geometry_for_another_tool_goes_out(self):
        """Codex R654 MT-I118 (tools_equal): a fallback read for a new tool
        whose geometry equals what the last tool got still brings it — the
        comparison carries the tool number."""
        self.stat.tool_in_spindle = 7
        self.addCleanup(lambda: delattr(self.stat, "tool_in_spindle"))
        gw_tools._TOOL_META_RETRY_S = 3.0
        geo = {"type": "flat_end_mill", "flute_length": 20, "oal": 60}
        script = {"fallback": False}

        def load():
            return {"7": dict(geo), "8": dict(geo)}, script["fallback"]
        gw_tools.load_tool_library_marked = load
        with TestClient(gateway.app) as client:
            with self.opened(client, "tm-equal") as ws:
                self.settle(ws)
                script["fallback"] = True
                t_switch = time.monotonic()
                self.stat.tool_in_spindle = 8
                got = self.frames(ws, 1.2)
        firsts = [t for t, f in got if "tool_meta" in f and (f.get("data") or {}).get("tool_number") == 8]
        self.assertTrue(firsts, "tool 8 got no tool_meta: same geometry as tool 7's")
        self.assertLess(firsts[0] - t_switch, 0.5)

    def test_a_mark_left_behind_by_a_sent_fallback_is_read_again(self):
        """Codex R654 MT-I118 (tools_return): once a fallback's rows for tool
        8 went out, the mark on tool 7 no longer says what the receiver has —
        a return to 7 is read and brings 7's tool_meta."""
        self.stat.tool_in_spindle = 7
        self.addCleanup(lambda: delattr(self.stat, "tool_in_spindle"))
        gw_tools._TOOL_META_RETRY_S = 3.0
        lib = {"7": {"type": "flat_end_mill", "flute_length": 20, "oal": 60},
               "8": {"type": "flat_end_mill", "flute_length": 20, "oal": 80}}
        script = {"fallback": False}
        reads = []

        def load():
            reads.append((round(time.monotonic(), 2), self.stat.tool_in_spindle, script["fallback"]))
            return {k: dict(v) for k, v in lib.items()}, script["fallback"]
        gw_tools.load_tool_library_marked = load
        with TestClient(gateway.app) as client:
            with self.opened(client, "tm-return") as ws:
                self.settle(ws)
                script["fallback"] = True
                self.stat.tool_in_spindle = 8
                got8 = self.frames(ws, 0.8)
                script["fallback"] = False
                t_back = time.monotonic()
                self.stat.tool_in_spindle = 7
                got7 = self.frames(ws, 1.0)
        self.assertTrue(any((f.get("tool_meta") or {}).get("oal") == 80 for _t, f in got8), reads)
        back = [t for t, f in got7 if (f.get("tool_meta") or {}).get("oal") == 60]
        self.assertTrue(back, ("no tool_meta for the return to 7", reads))
        self.assertLess(back[0] - t_back, 0.5)

    def real_store(self, body):
        """The real store on a temporary file, read the way the loop reads it."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        path = pathlib.Path(d) / "tool_library.json"
        path.write_text(json.dumps(body))
        store = tool_store.ToolLibraryStore(path, lambda: "/ini")
        reads = []

        def load():
            r = store.load_marked()
            reads.append((time.monotonic(), r[1]))
            return r
        gw_tools.load_tool_library_marked = load
        return path, reads

    def wrong_form(self, bad):
        """Codex R654 MT-I120: tool 7 got 60; the library turns into `bad`
        (its version raised), then reads 70 again with NO version raised.
        Returns the frames of both windows, the publications and passes of
        the bad one, and the reads."""
        self.stat.tool_in_spindle = 7
        self.addCleanup(lambda: delattr(self.stat, "tool_in_spindle"))
        gw_tools._TOOL_META_RETRY_S = 0.4
        geo = {"type": "flat_end_mill", "flute_length": 20}
        path, reads = self.real_store({"/ini": {"7": dict(geo, oal=60)}})
        with TestClient(gateway.app) as client:
            with self.opened(client, "tm-form") as ws:
                self.settle(ws)
                path.write_text(json.dumps(bad))
                gw_tools._tool_meta_version += 1
                version = gw_tools._tool_meta_version
                gen0, dec0 = gw_state._status_gen, len(self.decisions)
                bad_frames = self.frames(ws, 1.5)
                pubs, passes = gw_state._status_gen - gen0, len(self.decisions) - dec0
                path.write_text(json.dumps({"/ini": {"7": dict(geo, oal=70)}}))
                t_fixed = time.monotonic()
                good = self.frames(ws, 1.5)
        self.assertEqual(gw_tools._tool_meta_version, version)
        return bad_frames, pubs, passes, good, t_fixed, reads

    def check_wrong_form(self, bad):
        bad_frames, pubs, passes, good, t_fixed, reads = self.wrong_form(bad)
        # the status goes on and every publication is a pass
        self.assertGreater(len(bad_frames), 4, (len(bad_frames), reads))
        self.assertGreater(bad_frames[-1][0] - bad_frames[0][0], 1.0)
        self.assertGreater(passes, 0.8 * pubs, (passes, pubs))
        self.assertFalse([f for _t, f in bad_frames if "tool_meta" in f])
        # read as a fallback, asked again — not every tick
        failed = [t for t, degraded in reads if degraded]
        self.assertGreaterEqual(len(failed), 2, reads)
        self.assertTrue(all(b - a >= 0.35 for a, b in zip(failed, failed[1:])), failed)
        # and the value comes once the form is right, without a version raised
        back = [t for t, f in good if (f.get("tool_meta") or {}).get("oal") == 70]
        self.assertTrue(back, reads[-4:])
        self.assertLess(back[0] - t_fixed, 0.8)

    def test_a_section_of_the_wrong_form_keeps_the_loop_and_recovers(self):
        self.check_wrong_form({"/ini": []})

    def test_a_top_level_of_the_wrong_form_books_nothing_and_recovers(self):
        self.check_wrong_form([])


class TheMarkedRead(unittest.TestCase):
    """Codex R654 MT-I120: for the marked read a library of the wrong form is
    a fallback — from a warm cache too; a valid empty table is a read."""

    def store(self, body):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        path = pathlib.Path(d) / "tool_library.json"
        path.write_text(json.dumps(body))
        self.traced = []
        return tool_store.ToolLibraryStore(
            path, lambda: "/ini", on_error=lambda ev, lvl, e: self.traced.append(ev)), path

    def test_a_section_or_a_top_level_of_the_wrong_form(self):
        for body in ({"/ini": []}, {"/ini": "x"}, {"/ini": 5}, [], "/ini", 5):
            s, _path = self.store(body)
            for _warm in range(2):
                self.assertEqual(s.load_marked(), ({}, True), body)
            self.assertIn("tool_lib.form_invalid", self.traced, body)

    def test_one_trace_per_fault(self):
        """Fable QF10-02: every connection asks again — the fault is named
        once, and again only when the file or its form changes."""
        s, path = self.store({"/ini": []})
        for _ in range(3):
            s.load_marked()
        self.assertEqual(self.traced, ["tool_lib.form_invalid"])
        path.write_text(json.dumps({"/ini": "x"}))
        s.load_marked()
        s.load_marked()
        self.assertEqual(self.traced, ["tool_lib.form_invalid"] * 2)

    def test_a_valid_empty_table_is_a_read(self):
        for body in ({"/ini": {}}, {}):
            s, _path = self.store(body)
            self.assertEqual(s.load_marked(), ({}, False), body)
            self.assertEqual(self.traced, [], body)

    def test_the_next_read_of_the_right_form_is_a_read(self):
        s, path = self.store({"/ini": []})
        self.assertTrue(s.load_marked()[1])
        path.write_text(json.dumps({"/ini": {"7": {"oal": 70}}}))
        self.assertEqual(s.load_marked(), ({"7": {"oal": 70}}, False))

    def test_the_strict_and_the_plain_read_are_unchanged(self):
        s, _path = self.store({"/ini": []})
        with self.assertRaises(tool_store.ToolLibraryUnreadable):
            s.load(strict=True)
        self.assertEqual(s.load(), [])   # the plain tolerant read as before


class TheToolMetaRead(unittest.TestCase):
    """The read itself (Codex R654 MT-I118/-I120): the comparison carries the
    tool number; an entry that is no object is a failed read."""

    def setUp(self):
        self.addCleanup(setattr, gw_tools, "load_tool_library_marked", gw_tools.load_tool_library_marked)
        self.addCleanup(setattr, gw_tools, "_TOOL_META_RETRY_S", gw_tools._TOOL_META_RETRY_S)
        gw_tools._TOOL_META_RETRY_S = 5.0
        self.geo = {"type": "flat_end_mill", "flute_length": 20, "oal": 60}

    def read(self, r, tool, lib, fallback=False):
        gw_tools.load_tool_library_marked = lambda: (lib, fallback)
        with mock.patch.object(gateway._trace, "emit"):
            return asyncio.run(r.read(tool, (tool, 0, 0)))

    def test_a_fallback_with_the_same_geometry_for_another_tool_is_new(self):
        r = gw_tools._ToolMetaRead()
        r.last_meta = (7, dict(self.geo))
        lib = {"7": dict(self.geo), "8": dict(self.geo)}
        self.assertEqual(self.read(r, 8, lib, True), (self.geo, False, True))
        self.assertEqual(self.read(r, 7, lib, True), (None, False, False))

    def test_an_entry_that_is_no_object_is_a_failed_read(self):
        for entry in ([], ["oal"], "oal", 5, None, False):   # None: JSON null (Codex R655)
            r = gw_tools._ToolMetaRead()
            self.assertEqual(self.read(r, 7, {"7": entry}), (None, False, False), entry)
            self.assertEqual(r.failed_sel, (7, 0, 0), entry)
        # no entry at all, or an empty one, is a read: nothing to show, booked
        self.assertEqual(self.read(gw_tools._ToolMetaRead(), 7, {}), (None, True, True))
        self.assertEqual(self.read(gw_tools._ToolMetaRead(), 7, {"7": {}}), (None, True, True))

    def test_whatever_the_read_raises_is_a_failed_read(self):
        """Fable QF10-01: a deeply nested file's RecursionError or the INI
        lookup's error stays in the read — never the status loop's end."""
        for exc in (RecursionError("maximum recursion depth exceeded"), RuntimeError("no link")):
            r = gw_tools._ToolMetaRead()

            def boom(exc=exc):
                raise exc
            gw_tools.load_tool_library_marked = boom
            with mock.patch.object(gateway._trace, "emit") as emit:
                self.assertEqual(asyncio.run(r.read(7, (7, 0, 0))), (None, False, False), exc)
            self.assertEqual(emit.call_args.kwargs.get("exc"), type(exc).__name__)


class TheHeldWindow(_Route):
    """Codex R654: the held-reason trace's first window starts with the
    first poll, never at the monotonic clock's zero."""

    reason = "unknown"   # no activity, and the quiet send stays off

    def test_the_first_window_counts_from_the_first_poll(self):
        saved = (gw_state._quiet_held_start, gw_state._QUIET_HELD_WINDOW_S)
        self.addCleanup(lambda: (setattr(gw_state, "_quiet_held_start", saved[0]),
                                 setattr(gw_state, "_QUIET_HELD_WINDOW_S", saved[1])))
        gw_state._quiet_held_start = None
        gw_state._QUIET_HELD_WINDOW_S = 1.0
        traced = []
        with mock.patch.object(gateway._trace, "emit",
                               lambda tag, *a, **kw: traced.append((time.monotonic(), tag, kw))):
            t0 = time.monotonic()   # before the lifespan starts the poller
            with TestClient(gateway.app) as client:
                with self.opened(client, "held") as ws:
                    self.frames(ws, 2.6)
        held = [(round(t - t0, 2), kw) for t, tag, kw in traced if tag == "status.quiet_reason_held"]
        self.assertTrue(held, "no window traced")
        self.assertGreater(held[0][0], 0.8, held)
        self.assertTrue(all(kw["window_s"] == 1 for _t, kw in held), held)
        self.assertIn("unknown", held[0][1]["reasons"], held)


class TheRealRule(_Route):
    """The real P1 rule on the route (every other route test replaces it):
    a known empty MDI queue and a finite velocity rest (Codex R653 MT-I117)."""
    real_rule = True

    def setUp(self):
        super().setUp()
        rt = gw_state._status_runtime
        for k, v in (("_reader_get", {"tool_change": False, "z_eoffset": 0.0}.get),
                     ("_get_reader_fresh", lambda: True)):
            self.addCleanup(setattr, rt, k, getattr(rt, k))
            setattr(rt, k, v)
        self.addCleanup(setattr, gw_state, "_reader_is_stale", gw_state._reader_is_stale)
        gw_state._reader_is_stale = lambda: False
        for k, v in (("interp_state", linuxcnc.INTERP_IDLE), ("current_vel", 0.0), ("inpos", True),
                     ("paused", False)):
            if hasattr(self.stat, k):
                self.addCleanup(setattr, self.stat, k, getattr(self.stat, k))
            else:
                self.addCleanup(lambda k=k: hasattr(self.stat, k) and delattr(self.stat, k))
            setattr(self.stat, k, v)

    def sent_share(self, **stat):
        with TestClient(gateway.app) as client:
            with self.opened(client, "rule") as ws:
                self.settle(ws)
                skipping = self.wait_skipping(ws)
                for k, v in stat.items():
                    setattr(self.stat, k, v)
                self.frames(ws, 0.3)
                gen0 = gw_state._status_gen
                got = self.frames(ws, 2.0)
                pubs = gw_state._status_gen - gen0
        return skipping, len(got), pubs

    def test_a_queued_mdi_command_sends_every_publication(self):
        skipping, n, pubs = self.sent_share(queued_mdi_commands=1)
        self.assertTrue(skipping, "the real rule never let the quiet machine rest")
        self.assertGreater(n, 0.85 * pubs, (n, pubs))

    def test_an_unread_queue_and_a_nan_velocity_send_every_publication(self):
        skipping, n, pubs = self.sent_share(queued_mdi_commands=None, current_vel=float("nan"))
        self.assertTrue(skipping)
        self.assertGreater(n, 0.85 * pubs, (n, pubs))


class TheUnitBound(_Route):
    """The bound comes from a RECOGNISED [TRAJ] LINEAR_UNITS only (Codex
    R653 MT-I115): the display's "mm" for an unknown word is no bound."""

    def bound_with(self, declared):
        gw_facts._link_facts = _declares(declared)
        gw_machine.get_machine_units = lambda: "mm"
        gw_state._quiet_tol = (object(), 0.0)   # read again on the first cycle
        with TestClient(gateway.app) as client:
            with self.opened(client, "unit") as ws:
                self.frames(ws, 0.5)
        return gw_state._quiet_tol[1]

    def test_only_a_recognised_unit_gives_a_bound(self):
        self.assertEqual(self.bound_with(None), 0.0)
        self.assertEqual(self.bound_with("mm"), MM)
        self.assertAlmostEqual(self.bound_with("in"), 0.0005 / 25.4)


class TheHalWrite(unittest.TestCase):
    """A command's HAL write holds from its END, in the executor job (Codex
    R653 MT-I119); the heartbeat path stays untouched."""

    def test_the_hold_counts_from_the_end_of_the_write(self):
        saved = (gw_state._hal_send, gw_state._quiet_from)
        self.addCleanup(lambda: (setattr(gw_state, "_hal_send", saved[0]),
                                 setattr(gw_state, "_quiet_from", saved[1])))
        gw_state._quiet_from = 0.0
        gw_state._hal_send = lambda payload: (time.sleep(0.3), True)[1]
        t0 = time.monotonic()
        self.assertTrue(gw_state._hal_write({"tool_changed": True}))
        self.assertGreaterEqual(gw_state._quiet_from, t0 + 0.3 + wf.QUIET_HOLD_S - 0.01)

    def test_every_command_write_goes_through_it(self):
        src = gateway_source.text()
        # the compensation ON and OFF, its method and the M6 confirmation: an
        # ADMITTED write, whose thread half sends through _hal_write too
        for key in ('{"compensation_method": method}', '{"tool_changed": True}'):
            self.assertRegex(src, r"_admitted_hal_write\(\s*" + re.escape(key))
        self.assertIn("await _admitted_hal_write(message, admit, book)", gateway_source.source_of("_comp_send"))
        self.assertEqual(src.count('"compensation_enable":'), 1, "only _comp_send names it")
        self.assertIn("return _hal_write(payload)", gateway_source.source_of("_admitted_hal_call"))
        self.assertNotIn("_hal_send", gateway_source.source_of("_admitted_hal_call"))


class AnActiveMachine(_Route):
    reason = "motion"

    def test_gets_every_publication(self):
        with TestClient(gateway.app) as client:
            with self.opened(client, "active") as ws:
                self.frames(ws, 0.5)
                gen0 = gw_state._status_gen
                got = self.frames(ws, 2.0)
                pubs = gw_state._status_gen - gen0
        self.assertGreater(len(got), 0.85 * pubs, (len(got), pubs))

    def test_a_failed_tool_meta_read_books_nothing_on_a_sent_frame(self):
        """Codex R653 MT-I118 where every frame goes out: the frame of a
        failed read is SENT, and still books no mark — the read comes again."""
        self.stat.tool_in_spindle = 7
        self.addCleanup(lambda: delattr(self.stat, "tool_in_spindle"))
        gw_tools._TOOL_META_RETRY_S = 0.4
        script = {"mode": "ok60"}

        def load():
            if script["mode"] == "raise":
                script["mode"] = "ok70"
                raise OSError("temporarily unreadable")
            oal = 70 if script["mode"] == "ok70" else 60
            return {"7": {"type": "flat_end_mill", "flute_length": 20, "oal": oal}}, False
        gw_tools.load_tool_library_marked = load
        with TestClient(gateway.app) as client:
            with self.opened(client, "tm-active") as ws:
                self.frames(ws, 0.8)
                script["mode"] = "raise"
                gw_tools._tool_meta_version += 1
                got = self.frames(ws, 1.5)
        metas = [f["tool_meta"].get("oal") for _t, f in got if "tool_meta" in f]
        self.assertEqual(metas[-1:], [70], metas)


class ManualIsTheModeReason(_Route):
    reason = "mode"

    def test_the_idle_poller_and_every_publication_sent(self):
        """MANUAL at rest: the POLLER runs at the idle rate (a fresh reader,
        a confidently idle machine) and the client sends every publication
        — no second minimum (Codex R650 MT650-04, Fable QF7-03)."""
        stat = self.stat
        for k, v in (("task_mode", linuxcnc.MODE_MANUAL), ("interp_state", linuxcnc.INTERP_IDLE),
                     ("current_vel", 0.0), ("inpos", True)):
            if hasattr(stat, k):
                self.addCleanup(setattr, stat, k, getattr(stat, k))
            else:
                self.addCleanup(lambda k=k: hasattr(stat, k) and delattr(stat, k))
            setattr(stat, k, v)
        real_stale = gw_state._reader_is_stale
        self.addCleanup(setattr, gw_state, "_reader_is_stale", real_stale)
        gw_state._reader_is_stale = lambda: False
        with TestClient(gateway.app) as client:
            with self.opened(client, "manual") as ws:
                self.settle(ws)
                gen0 = gw_state._status_gen
                got = self.frames(ws, 2.0)
                pubs = gw_state._status_gen - gen0
        self.assertLess(pubs, 16, f"the poller was not at the idle rate: {pubs} in 2 s")
        self.assertGreaterEqual(len(got), pubs - 1, (len(got), pubs))
        self.assertNotIn(None, [r for _t, r in self.decisions[-pubs:]], "MANUAL skipped a frame")


if __name__ == "__main__":
    unittest.main()
