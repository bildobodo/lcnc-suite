"""SL in the gateway: the safe move-off from a soft limit (plan SL v1–v5,
Codex R539–R544 — agreement R544).

The real handlers (`handle_command`, `_start_jogs`, `_cmd_blocking` and its
write thread) on a recording CMD that numbers its writes like the binding
(emcmodule.cc: `serial` is the last command's, set only after a successful
channel write), a trivkins INI with the operator's limits, and a reader whose
servo clock a test can run or FREEZE. The record's evidence is driven by
`_sl_tick` with what STAT and the reader say."""
import os
import tempfile
import time
import unittest
from unittest import mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()

import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_lane  # noqa: E402
import link_fixture  # noqa: E402
import soft_limit as sl  # noqa: E402
from link_fixture import current  # noqa: E402
from test_button_gates import _RecordingCmd, _payload, controller_reads  # noqa: E402
from test_jog_lease_gateway import _Lease  # noqa: E402

JI, JS, JC = linuxcnc.JOG_INCREMENT, linuxcnc.JOG_STOP, linuxcnc.JOG_CONTINUOUS
INI = """[EMCMOT]
SERVO_PERIOD = 1000000
[KINS]
KINEMATICS = trivkins coordinates=xyz
JOINTS = 3
[AXIS_X]
MIN_LIMIT = -0.1
MAX_LIMIT = 685
[AXIS_Y]
MIN_LIMIT = -0.1
MAX_LIMIT = 705
[AXIS_Z]
MIN_LIMIT = -190
MAX_LIMIT = 0.1
[JOINT_0]
MIN_LIMIT = -0.1
MAX_LIMIT = 685.1
MAX_VELOCITY = 100
MAX_ACCELERATION = 1000
[JOINT_1]
MIN_LIMIT = -0.6
MAX_LIMIT = 705.1
MAX_VELOCITY = 100
MAX_ACCELERATION = 1000
[JOINT_2]
MIN_LIMIT = -190.1
MAX_LIMIT = 0.1
MAX_VELOCITY = 100
MAX_ACCELERATION = 1000
"""
#: joint windows, axis windows (as STAT reports them)
JW = [(-0.1, 685.1), (-0.6, 705.1), (-190.1, 0.1)]
AW = [(-0.1, 685.0), (-0.1, 705.0), (-190.0, 0.1)]


class _ParsedIni:
    """linuxcnc.ini over THIS test's text (the fake's finds nothing)."""

    def __init__(self, path):
        import configparser
        self.cp = configparser.ConfigParser(strict=False, interpolation=None)
        self.cp.optionxform = str
        self.cp.read(path)

    def find(self, section, option, num=1):
        try:
            return self.cp.get(section, option)
        except Exception:  # noqa: BLE001
            return None

    def findall(self, section, option):
        v = self.find(section, option)
        return [] if v is None else [v]


class _SerialCmd(_RecordingCmd):
    """The recording CMD with the binding's serial: every write counts it
    after its channel write — unless the test breaks the channel."""

    def __init__(self):
        super().__init__()
        self.serial = 40
        self.broken = set()        # command names whose channel write "fails"

    def __getattr__(self, name):
        rec = super().__getattr__(name)

        def call(*args, **kwargs):
            r = rec(*args, **kwargs)
            if name in self.broken and self._from is not None:
                self._from -= 1        # _RecordingCmd counted it
            return r
        return call


class _SL(_Lease):
    def setUp(self):
        super().setUp()
        # the gateway's Link holds THIS recorder: give it the binding's serial
        # in place (a new object would not reach the Link)
        self.cmd.__class__ = _SerialCmd
        self.cmd.serial, self.cmd.broken = 40, set()
        self.takes_the_mode()
        fd, self.ini = tempfile.mkstemp(suffix=".ini")
        os.write(fd, INI.encode())
        os.close(fd)
        self.addCleanup(os.unlink, self.ini)
        for name in ("axis_joint_map", "_servo_period_cache", "_joint_acc_cache", "_move_off", "_sl_latch",
                     "_servo_latest"):
            p = mock.patch.object(link_fixture.home(name), name, None)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(gateway, "_servo_hist", gateway.collections.deque(maxlen=64))
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(gateway.linuxcnc, "ini", _ParsedIni)
        p.start()
        self.addCleanup(p.stop)
        gw_state._shared_status = _payload(inpos=True, current_vel=0.0)
        self.jpos = [0.0, 0.0, 0.0]
        self.jw, self.aw = list(JW), list(AW)
        self.motion = "teleop"
        self.seqs = {0: 0, 1: 0, 2: 0}
        self.kins_raw = None     # motion.switchkins-type; None: this reader does not carry it
        self.clock, self.clock_runs, self.reader_on, self.servo_on = 100.0, True, True, True
        self.hal = None          # joint rows override: [(pos, vel, inpos), …]
        self.snap_seq = 0
        p = mock.patch.object(gateway, "_reader_state_now", self._reader_state)
        p.start()
        self.addCleanup(p.stop)
        # "now" for an admission comes from the LIVE connection (R547): the
        # bridge's reader_current serves the same reader (None when it is off)
        p = mock.patch.object(gw_state._hal_bridge, "reader_current", self._reader_state)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(gw_state, "_reader_fresh_snapshot", lambda: self._snap())
        p.start()
        self.addCleanup(p.stop)
        self.controller()

    # --- the controller as STAT reads it ----------------------------------
    def controller(self, **now):
        st = current().stat
        controller_reads(st, **now)
        if not hasattr(self, "jw"):           # the base harness' first read, before ours
            return
        st.ini_filename = self.ini
        st.axis_mask = 7
        st.linear_units = 1.0
        st.joint = tuple({"homing": 0, "min_position_limit": self.jw[j][0], "max_position_limit": self.jw[j][1]}
                         if j < 3 else {"homing": 0, "min_position_limit": -1e6, "max_position_limit": 1e6}
                         for j in range(16))
        st.axis = tuple({"min_position_limit": self.aw[c][0], "max_position_limit": self.aw[c][1]}
                        if c < 3 else {"min_position_limit": 0.0, "max_position_limit": 0.0} for c in range(9))
        st.joint_position = st.joint_actual_position = tuple(self.jpos) + (0.0,) * 13
        st.position = tuple(self.jpos) + (0.0,) * 6
        st.motion_mode = linuxcnc.TRAJ_MODE_TELEOP if self.motion == "teleop" else linuxcnc.TRAJ_MODE_FREE
        if not hasattr(st, "echo_serial_number"):
            st.echo_serial_number = self.cmd.serial      # at rest behind the last command
            st.state = linuxcnc.RCS_DONE
        st.task_state = linuxcnc.STATE_ON

    def takes_the_mode(self, then=None):
        super().takes_the_mode(then)
        taken = self.cmd.mode

        def mode(target):
            self.cmd.serial += 1
            return taken(target)
        self.cmd.mode = mode

        def teleop(enable):
            self.cmd.calls.append(("teleop_enable", (enable,), {}))
            self.cmd.serial += 1
            self.motion = "teleop" if enable else "free"
            current().stat.motion_mode = linuxcnc.TRAJ_MODE_TELEOP if enable else linuxcnc.TRAJ_MODE_FREE
            return 0
        self.cmd.teleop_enable = teleop

    # --- the reader --------------------------------------------------------
    def _snap(self):
        if not self.reader_on:
            return None
        self.snap_seq += 1
        if self.clock_runs:
            self.clock += 0.033
        rows = self.hal or [[self.jpos[j], 0.0, True] for j in range(3)]
        r0 = time.monotonic()
        # the compensation known to be off: unread, no jog off the identity frame
        snap = {"type": "snapshot", "seq": self.snap_seq, "z_eoffset_enable": False, "z_eoffset": 0.0}
        if self.servo_on:
            snap["servo_read"] = {"r0": r0, "clock_a": self.clock, "clock_b": self.clock, "r1": r0 + 1e-6,
                                  "joints": [list(r) for r in rows]}
        for j, s in self.seqs.items():
            if s is not None:
                snap[f"home_seq_{j}"] = float(s)
        if self.kins_raw is not None:
            snap["kins_type"] = self.kins_raw
        return snap

    def _reader_state(self):
        s = self._snap()
        return None if s is None else (s, time.monotonic())

    def warm(self, n=3):
        """A few reader snapshots (the clock running) — the witness needs two."""
        for _ in range(n):
            gateway._sl_take_servo_reads(self._reader_state())

    # --- helpers -----------------------------------------------------------
    def at(self, *pos):
        self.jpos = list(pos)
        self.controller()

    def tick(self, echo=None, done=True, task_state=None):
        st = current().stat
        if echo is not None:
            st.echo_serial_number = echo
        st.state = linuxcnc.RCS_DONE if done else linuxcnc.RCS_EXEC
        if task_state is not None:
            st.task_state = task_state
        return gateway._sl_tick(current())

    def incr_writes(self):
        return [a for n, a, _k in self.cmd.calls if n == "jog" and a[0] == JI]

    def jog_writes(self):
        return [a for n, a, _k in self.cmd.calls if n == "jog"]

    def send_as(self, msg, ck=None, armed=True, **over):
        # the controller as this test set it (send_as' payload standing)
        r = super().send_as(msg, ck, armed, **over)
        return r


class TheLimitState(_SL):
    def test_x_past_its_joint_min_is_a_state_with_its_away_direction(self):
        self.at(-0.5, 0.0, -1.0)
        states, jbl = gateway._sl_status_now()
        self.assertEqual(len(states), 1)
        s = states[0]
        self.assertEqual((s["letter"], s["side"], s["away"], s["windows"]), ("X", "min", 1, ["joint", "axis"]))
        self.assertAlmostEqual(s["overshoot"], 0.4)
        self.assertEqual(jbl, ["X"], "joints_beyond_limit derived from the joint-window states (G1)")

    def test_the_axis_gap_is_a_state_too(self):
        self.at(0.0, -0.3, -1.0)                         # Y inside its joint window, past its axis MIN
        states, jbl = gateway._sl_status_now()
        self.assertEqual([(s["letter"], s["windows"]) for s in states], [("Y", ["axis"])])
        self.assertEqual(jbl, [])

    def test_inside_is_none(self):
        self.at(1.0, 1.0, -1.0)
        self.assertEqual(gateway._sl_status_now(), ([], []))


class TheHeldMoveOff(_SL):
    def setUp(self):
        super().setUp()
        self.at(-0.5, 0.0, -1.0)
        self.warm()

    def test_one_bounded_joint_step_into_the_common_interval(self):
        self.assertEqual(self.jog(1, axis=0, vel=5.0), {"ok": True})
        self.assertIn(("teleop_enable", (0,), {}), self.cmd.calls)
        [w] = self.incr_writes()
        self.assertEqual(w[:4], (JI, 1, 0, sl.MOVE_OFF_CREEP_MM_S), "at most the creep (M6), not the slider's 5")
        self.assertAlmostEqual(w[4], 1.4)                 # -0.5 → T = -0.1 + 1.0
        rec = gw_lane._move_off
        self.assertEqual((rec.phase, rec.jog_serial, rec.kind), ("running", self.cmd.serial, "held"))
        self.assertAlmostEqual(rec.target, 0.9)
        self.assertEqual(self.owner(0), (self.ck, 1), "the lease rides the booking (v2 §2.5)")

    def test_toward_another_axis_a_diagonal_and_no_lease_are_refused(self):
        r = self.jog(1, axis=0, vel=-5.0)
        self.assertIn("jog X+", r["error"])
        self.assertEqual(self.send_as({"cmd": "jog_cont", "axis": 1, "vel": 5.0, "lease": 2} if False else
                                      self.receive({"cmd": "jog_cont", "axis": 1, "vel": 5.0, "lease": 2})),
                         {"ok": False, "error": sl.OTHER_FIRST.format(L="X")})
        self.assertEqual(self.send_as({"cmd": "jog_cont", "axis": 0, "vel": 5.0}),
                         {"ok": False, "error": sl.NEEDS_LEASE})
        self.assertEqual(self.incr_writes(), [])
        self.assertIsNone(gw_lane._move_off)

    def test_follow_ups_of_the_gesture_add_no_travel(self):
        """R539 MT539-02: the gamepad's speed updates under the same lease."""
        self.jog(1, axis=0, vel=5.0)
        self.at(-0.2, 0.0, -1.0)                          # half way
        for v in (3.0, 7.0, 5.0):
            self.assertEqual(self.jog(1, axis=0, vel=v), {"ok": True})
        self.assertEqual(len(self.incr_writes()), 1, "ONE motion write per gesture")
        self.assertAlmostEqual(gw_lane._move_off.target, 0.9, msg="the first target is kept")

    def test_a_reversal_stops_spends_and_refuses(self):
        self.jog(1, axis=0, vel=5.0)
        r = self.jog(1, axis=0, vel=-5.0)
        self.assertEqual(r, {"ok": False, "error": "Release first, then jog again"})
        self.assertEqual([a[0] for a in self.jog_writes()], [JI, JS])
        self.assertFalse(gw_lane._move_off.gesture_alive)

    def test_a_competing_start_is_refused(self):
        self.jog(1, axis=0, vel=5.0)
        r = self.jog(2, axis=0, vel=5.0)
        self.assertEqual(r, {"ok": False, "error": sl.RUNNING})
        self.assertEqual(len(self.incr_writes()), 1)

    def test_done_at_t_then_spent_until_the_release(self):
        self.jog(1, axis=0, vel=5.0)
        self.at(0.9, 0.0, -1.0)                           # at T, standing (HAL pos-cmd = T)
        self.warm()
        pub = self.tick()
        self.assertEqual((pub["phase"], pub["result"]), ("spent", "done"))
        self.assertEqual(self.jog(1, axis=0, vel=4.0), {"ok": True}, "a held update is absorbed")
        self.assertEqual(self.jog(2, axis=1, vel=4.0), {"ok": False, "error": sl.RELEASE_FIRST})
        self.end(1)                                       # the release: lease end + its stop
        self.tick()
        self.assertIsNone(gw_lane._move_off, "both halves finished: the record ends")

    def test_a_fresh_echo_with_frozen_motion_never_releases(self):
        """R542 Rest B / R544: the stop's exact DONE while the controller has
        not run since — STAT's motion part and the HAL pins still show the old
        rest — proves nothing."""
        self.jog(1, axis=0, vel=5.0)
        self.end(1)                                       # release mid-way: the stop
        rec = gw_lane._move_off
        stop_serial = rec.stop.serial
        self.assertIsNotNone(stop_serial)
        self.clock_runs = False                           # the servo clock FROZEN
        self.at(-0.5, 0.0, -1.0)                          # old rest everywhere
        for _ in range(8):
            self.tick(echo=stop_serial, done=True)
        self.assertFalse(rec.finished)
        self.assertEqual(rec.public_phase(), "stop_owed")
        self.clock_runs = True                            # the controller runs again: braking, rest
        self.at(-0.3, 0.0, -1.0)
        for _ in range(4):
            self.tick(echo=stop_serial, done=True)
        self.assertEqual(rec.result, "stopped")
        self.assertIsNone(gw_lane._move_off)

    def test_an_unchanged_serial_is_never_a_jog(self):
        self.cmd.broken.add("jog")       # the channel write fails silently, the start's and its stop's
        self.assertEqual(self.jog(1, axis=0, vel=5.0),
                         {"ok": False, "error": gateway.JOG_LEASE_STOP_FAILED, "stop_failed": [0]})
        rec = gw_lane._move_off
        self.assertEqual(rec.phase, "unclear")
        self.assertEqual(self.jog(2, axis=0, vel=5.0), {"ok": False, "error": sl.UNCLEAR})

    def test_the_latch_holds_own_non_stop_writes_and_never_a_stop(self):
        self.jog(1, axis=0, vel=5.0)
        self.end(1)
        self.assertTrue(gw_lane._sl_latch_holds())
        r = self.send_as({"cmd": "set_mode", "mode": linuxcnc.MODE_MDI})
        self.assertFalse(r["ok"])
        self.assertIn(sl.FENCE_PENDING, r["error"])
        self.assertEqual(self.send_as({"cmd": "abort"}), {"ok": True}, "a stop never waits")

    def test_an_abort_ends_it_only_once_proven(self):
        self.jog(1, axis=0, vel=5.0)
        self.assertEqual(self.send_as({"cmd": "abort"}), {"ok": True})
        rec = gw_lane._move_off
        ab = rec.stop
        self.assertEqual(ab.kind, "abort")
        self.at(-0.2, 0.0, -1.0)
        for _ in range(4):
            self.tick(echo=ab.serial, done=True)
        self.assertEqual(rec.result, "aborted")

    def test_without_the_servo_clock_the_move_off_is_closed(self):
        """D-SL-5, the delivery case: a machine whose HAL has no
        webui-servo-clock — the reader is fine, its snapshots carry no bracket."""
        self.servo_on = False
        gateway._servo_hist.clear()
        self.cmd.calls.clear()
        r = self.jog(1, axis=0, vel=5.0)
        # NO_CLOCK ("see HAL setup") — never WITNESS_STALE ("wait for the HAL
        # reader"): on such a machine the clock never comes (R549); and
        # NOTHING written — no switch to MANUAL or FREE before the refusal
        self.assertEqual(r, {"ok": False, "error": sl.NO_CLOCK})
        self.assertEqual(self.cmd.calls, [])
        r = self.send_as({"cmd": "jog_incr", "axis": 0, "vel": 5.0, "distance": 1.0})
        self.assertEqual(r, {"ok": False, "error": sl.NO_CLOCK})
        self.assertEqual(self.cmd.calls, [])

    def test_a_synchronized_group_and_an_unread_sequence_close(self):
        self.seqs = {0: -1, 1: -1, 2: -1}
        self.assertEqual(self.jog(1, axis=0, vel=5.0), {"ok": False, "error": sl.SYNC.format(L="X")})
        self.seqs = {0: 0, 1: None, 2: 0}
        self.assertEqual(self.jog(2, axis=0, vel=5.0), {"ok": False, "error": sl.SEQ_UNREAD})
        self.assertEqual(self.incr_writes(), [])

    def test_bounds_moved_between_preparation_and_write_refuse(self):
        """R540: an end at the opposite axis limit, that limit moved inward by
        < 1e-9 before the write — refused, NO motion write."""
        self.at(0.0, -0.3, -1.0)                          # Y in its axis gap; step to the axis MAX
        real = gateway._sl_pair_now
        late = {"on": False}

        def moved(axis):
            pr = real(axis)
            b = pr["bounds"]
            # the last read of the step's own write: the final admission's
            return {**pr, "bounds": sl.Bounds(b.j_min, b.j_max, b.a_min, b.a_max - 5e-10)} if late["on"] else pr
        with mock.patch.object(gateway, "_sl_pair_now", moved):
            # writes: the switch to joint mode (1), the step (2)
            r = self.at_the_write({"cmd": "jog_incr", "axis": 1, "vel": 5.0, "distance": 705.3},
                                  lambda: late.update(on=True), at=2)
        self.assertEqual(r, {"ok": False, "error": sl.LIMITS_CHANGED})
        self.assertEqual(self.incr_writes(), [])


class TheWriteBoundary(_SL):
    """Codex R545 MT-I71 / MT-I72: the move-off's write admits on the reads
    of ITS thread — standstill on the controller, a current HAL witness at
    rest equal to the controller's position; a newer snapshot without the
    bracket or a lost reader is unknown NOW, whatever the history holds; an
    older published beyond never opens FREE on the proven identity machine."""

    def setUp(self):
        super().setUp()
        self.at(-0.5, 0.0, -1.0)
        self.motion = "free"
        self.controller()
        self.warm()

    def held(self):
        return self.receive({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1})

    def moving_hal(self):
        self.hal = [[-0.5, 5.0, False], [0.0, 0.0, True], [-1.0, 0.0, True]]

    def test_standstill_lost_in_the_executor_refuses(self):
        def starts_moving():
            current().stat.inpos = False
            current().stat.current_vel = 5.0
            self.moving_hal()
        r = self.at_the_write(self.held(), starts_moving)
        self.assertFalse(r["ok"], r)
        self.assertEqual(self.incr_writes(), [])
        self.assertIsNone(gw_lane._move_off, "nothing reserved")

    def test_hal_moving_under_a_stale_stat_refuses(self):
        r = self.at_the_write(self.held(), self.moving_hal)
        self.assertFalse(r["ok"], r)
        self.assertEqual(self.incr_writes(), [])

    def test_the_reader_lost_in_the_executor_refuses(self):
        def lost():
            self.reader_on = False
        r = self.at_the_write(self.held(), lost)
        self.assertFalse(r["ok"], r)
        self.assertEqual(self.incr_writes(), [])

    def test_a_new_snapshot_without_the_bracket_never_reuses_the_history(self):
        self.servo_on = False
        r = self.jog(1)
        self.assertFalse(r["ok"], r)
        self.assertEqual(self.incr_writes(), [])

    def test_an_older_published_beyond_never_opens_free_on_identity(self):
        self.at(1.0, 0.0, -1.0)                          # the controller: inside now
        self.warm()
        r = self.send_as(self.held(), joints_beyond_limit=["X"])
        self.assertTrue(r["ok"], r)
        self.assertEqual([w[:3] for w in self.jog_writes()], [(JC, 0, 0)], "a teleop jog, never a FREE one")
        self.assertEqual(current().stat.motion_mode, linuxcnc.TRAJ_MODE_TELEOP)

    def test_an_older_snapshot_taken_late_regresses_nothing(self):
        # the status loop and a write's thread both take the reader's reads
        # (MT-I71 put the witness on the write thread): one that read an
        # OLDER snapshot and takes it second changes neither "now" nor the
        # history's order — the newest read stays last
        t = time.monotonic()
        old, new = self._snap(), self._snap()
        gateway._sl_take_servo_reads((new, t))
        gateway._sl_take_servo_reads((old, t - 0.03))
        self.assertEqual(gateway._servo_latest[0], new["seq"])
        self.assertEqual(gateway._servo_hist[-1][0], new["seq"])
        self.assertNotIn(old["seq"], [h[0] for h in gateway._servo_hist])
        r0s = [h[1] for h in gateway._servo_hist]
        self.assertEqual(r0s, sorted(r0s))

    def test_a_step_whose_write_gave_no_serial_is_ended_by_off(self):
        self.cmd.broken.add("jog")
        self.send_as({"cmd": "jog_incr", "axis": 0, "vel": 5.0, "distance": 1.0})
        rec = gw_lane._move_off
        self.assertEqual((rec.phase, rec.gesture_alive), ("unclear", False))
        self.tick(task_state=linuxcnc.STATE_OFF)
        self.assertIsNone(gw_lane._move_off)
        self.assertEqual(rec.result, "machine_off")


class TheLiveReader(_SL):
    """Codex R547 (MT-I71 rest): the move-off's "now" is bound to the LIVE
    reader connection — through the REAL HalBridge receive loop and its
    cleanup (an in-memory transport), the gateway's jog in the same event
    loop. A: after EOF the cached snapshot admits nothing; B: registered
    again, nothing admits before that connection's first snapshot; C: its
    first snapshot admits (the positive control)."""

    def setUp(self):
        super().setUp()
        self.at(-0.5, 0.0, -1.0)
        self.motion = "free"
        self.controller()
        self.warm()

    def test_a_lost_or_re_registered_reader_admits_nothing_until_its_new_snapshot(self):
        import asyncio
        import json
        from hal_bridge import HalBridge
        line = lambda snap: (json.dumps(snap) + "\n").encode()   # noqa: E731
        outcomes = {}

        async def main():
            at_backoff, may_reconnect = asyncio.Event(), asyncio.Event()
            second, feed = asyncio.Event(), asyncio.Event()
            connects = []
            bridge = HalBridge(set_phase=lambda _n: None, hello=lambda: {"instance": [1, 2]},
                               on_reader_connect=lambda: (connects.append(1),
                                                          second.set() if len(connects) == 2 else None))
            r1 = mock.Mock(readline=mock.AsyncMock(side_effect=[line(self._snap()), b""]))
            w1 = mock.Mock(wait_closed=mock.AsyncMock())
            parked = asyncio.Event()

            async def readline2():
                if not feed.is_set():
                    await feed.wait()
                    return line(self._snap())              # made NOW: its read is current
                await parked.wait()                        # then nothing more arrives
                return b""
            r2, w2 = mock.Mock(readline=readline2), mock.Mock(wait_closed=mock.AsyncMock())
            real_sleep = asyncio.sleep

            async def sleep(d, *a, **k):
                if d >= 1.0:                               # the loop's reconnect backoff
                    at_backoff.set()
                    await may_reconnect.wait()
                    return None
                return await real_sleep(d, *a, **k)

            async def jog(lease):
                msg = self.receive({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": lease})
                gw_state._shared_status = _payload(inpos=True, current_vel=0.0)
                before = len(self.incr_writes())
                r = await gateway.handle_command(msg, True, self.ck)
                return r, len(self.incr_writes()) - before

            gw_link._cmd_lock = None
            with mock.patch("hal_bridge.asyncio.open_unix_connection",
                            mock.AsyncMock(side_effect=[(r1, w1), (r2, w2)])), \
                 mock.patch.object(bridge, "_reader_handshake", mock.AsyncMock(return_value=("admitted", []))), \
                 mock.patch("hal_bridge.asyncio.sleep", sleep), \
                 mock.patch.object(gw_state, "_hal_bridge", bridge), \
                 mock.patch.object(gateway, "_reader_state_now", bridge.reader_state):
                task = asyncio.create_task(bridge.reader_recv_loop())
                try:
                    await asyncio.wait_for(at_backoff.wait(), 2.0)       # A: EOF handled, cleanup done
                    w1.close.assert_called_once()
                    self.assertFalse(bridge.reader_connected)
                    self.assertIsNotNone(bridge.reader_state(), "the cached snapshot is still there")
                    outcomes["A"] = await jog(1)
                    may_reconnect.set()
                    await asyncio.wait_for(second.wait(), 2.0)           # B: admitted, no snapshot yet
                    self.assertTrue(bridge.reader_connected)
                    outcomes["B"] = await jog(2)
                    feed.set()                                           # C: its first snapshot
                    for _ in range(200):
                        if bridge.reader_current() is not None:
                            break
                        await real_sleep(0.005)
                    outcomes["C"] = await jog(3)
                finally:
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
        asyncio.run(main())
        self.assertEqual(outcomes["A"], ({"ok": False, "error": sl.WITNESS_STALE}, 0), "lost: the cache never admits")
        self.assertEqual(outcomes["B"], ({"ok": False, "error": sl.WITNESS_STALE}, 0),
                         "registered again: nothing before its first snapshot")
        self.assertEqual(outcomes["C"], ({"ok": True}, 1), "the new connection's snapshot admits")


class TheTeleopReturn(_SL):
    """Codex R547 (MT-I72 rest): the return to teleop admits its own
    conditions (plan v2 §2.6 / v3 §3.2 — no record, a confirmed standstill,
    on the proven identity machine no limit state) INSIDE the switch's write,
    on the current controller read: what changed after the preparation
    writes neither the switch nor the jog after it. Both TELEOP-return
    branches: the identity machine's and the known non-identity one's."""

    def setUp(self):
        super().setUp()
        self.at(1.0, 0.0, -1.0)                  # inside both windows, left in FREE
        self.motion = "free"
        self.controller()
        self.warm()

    def held(self):
        return self.receive({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1})

    def switches(self):
        return [a for n, a, _k in self.cmd.calls if n == "teleop_enable"]

    def moving(self):
        current().stat.inpos = False
        current().stat.current_vel = 5.0
        self.hal = [[1.0, 5.0, False], [0.0, 0.0, True], [-1.0, 0.0, True]]

    def test_at_rest_the_switch_and_the_jog_go_out(self):
        r = self.at_the_write(self.held(), lambda: None)
        self.assertEqual(r, {"ok": True})
        self.assertEqual(self.switches(), [(1,)])
        self.assertEqual([w[:3] for w in self.jog_writes()], [(JC, 0, 0)])

    def test_standstill_lost_at_the_switch_writes_nothing(self):
        r = self.at_the_write(self.held(), self.moving)
        self.assertEqual(r, {"ok": False, "error": sl.WAIT_STANDSTILL})
        self.assertEqual((self.switches(), self.jog_writes()), ([], []))

    def test_a_record_at_the_switch_writes_nothing(self):
        other = sl.MoveOff(kind="held", owner=("x", 9), link=current(), link_seq=1, axis=1, letter="Y", joint=1,
                           sign=1, p0=-0.7, target=0.9, lo=-0.1, hi=705.0, prev_serial=40)

        def a_record():
            gw_lane._move_off = other
        r = self.at_the_write(self.held(), a_record)
        self.assertEqual(r, {"ok": False, "error": other.reason()})
        self.assertEqual((self.switches(), self.jog_writes()), ([], []))

    def test_a_limit_state_at_the_switch_writes_nothing(self):
        def drifted():
            self.jpos = [-0.5, 0.0, -1.0]                  # X past its min since the preparation
            st = current().stat
            st.joint_position = tuple(self.jpos) + (0.0,) * 13
            st.position = tuple(self.jpos) + (0.0,) * 6
        r = self.at_the_write(self.held(), drifted)
        self.assertFalse(r["ok"], r)
        self.assertIn("X past its min limit", r["error"])
        self.assertEqual((self.switches(), self.jog_writes()), ([], []))

    def test_the_non_identity_branch_admits_its_return_at_the_switch(self):
        # a switchable machine in TCP: _sl_start leaves the ordinary path, the
        # second TELEOP-return branch of _jog_take_mode runs (same class)
        p = mock.patch.object(gw_facts, "_kins_is_switchable", lambda: True)
        p.start()
        self.addCleanup(p.stop)
        self.kins_raw = 0.0
        tcp = _payload(inpos=True, current_vel=0.0, kins_type=0.0, reader_fresh=True)
        r = self.at_the_write(self.held(), self.moving, snapshot=tcp)
        self.assertEqual(gateway._sl_kins_class(), 1, "a KNOWN non-identity mode: the second branch")
        self.assertEqual(r, {"ok": False, "error": sl.WAIT_STANDSTILL})
        self.assertEqual((self.switches(), self.jog_writes()), ([], []))
        self.cmd.calls.clear()
        self.controller()                                  # standing again: the positive control
        r = self.at_the_write(self.receive({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 2}),
                              lambda: None, snapshot=tcp)
        self.assertEqual(r, {"ok": True})
        self.assertEqual(self.switches(), [(1,)])


class TheLeaseIsTheLastTerm(_SL):
    """Codex R690 MT-I143: a connection's end decided while a write of a
    leased start reads its admission writes nothing more — the jog, the
    return to teleop, the switch to joint mode and the move-off alike; the
    move-off reserves nothing."""

    def nothing_more(self, write, name):
        for msg in ({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1},
                    {"cmd": "jog_change", "lease": 2, "stop": [], "axes": [{"axis": 0, "vel": 5.0}]}):
            with self.subTest(cmd=msg["cmd"]):
                self.cmd.calls.clear()
                self.writer.ending = None
                r, at = self.ends_in_the_read(write, name, self.receive(msg))
                self.assertFalse(r["ok"], r)
                self.assertEqual((at, self.calls()), ([], []))
                self.assertIsNone(gw_lane._move_off, "nothing reserved")
                self.assertEqual(gw_lane._jogs.rows, {})

    def test_the_return_to_teleop(self):
        self.at(1.0, 0.0, -1.0)
        self.motion = "free"
        self.controller()
        self.warm()
        self.nothing_more(("teleop_enable", 1), "_teleop_return_refusal")

    def test_the_move_offs_switch_to_joint_mode(self):
        self.at(-0.5, 0.0, -1.0)
        self.warm()
        self.nothing_more(("teleop_enable", 0), "_sl_pair_now")

    def test_the_move_off(self):
        self.at(-0.5, 0.0, -1.0)
        self.motion = "free"
        self.controller()
        self.warm()
        self.nothing_more(("jog", JI, 1, 0), "_sl_witness")


class TheStepMoveOff(_SL):
    def setUp(self):
        super().setUp()
        self.at(-0.5, 0.0, -1.0)
        self.warm()

    def test_a_step_is_a_one_shot_and_ends_without_a_packet(self):
        self.assertEqual(self.send_as({"cmd": "jog_incr", "axis": 0, "vel": 5.0, "distance": 1.0}), {"ok": True})
        [w] = self.incr_writes()
        self.assertEqual(w, (JI, 1, 0, sl.MOVE_OFF_CREEP_MM_S, 1.0))
        rec = gw_lane._move_off
        self.assertFalse(rec.gesture_alive, "its gesture is spent at acceptance")
        self.at(0.5, 0.0, -1.0)
        self.warm()
        self.tick()
        self.assertIsNone(gw_lane._move_off, "done, no release packet needed")

    def test_a_step_off_a_max_limit_goes_by_its_distances_sign(self):
        """jog_incr carries its direction in the distance's sign (|vel|): a
        step away from a MAX limit is a NEGATIVE distance (the first native
        run's teleop step showed the convention)."""
        self.jw[0], self.aw[0] = (-0.1, 685.1), (-0.1, 685.0)
        self.at(685.4, 0.0, -1.0)                         # X 0.3 past joint MAX, 0.4 past axis MAX
        self.warm()
        self.assertEqual(self.send_as({"cmd": "jog_incr", "axis": 0, "vel": 5.0, "distance": -1.0}), {"ok": True})
        [w] = self.incr_writes()
        self.assertEqual(w, (JI, 1, 0, -sl.MOVE_OFF_CREEP_MM_S, 1.0))
        r = self.send_as({"cmd": "jog_incr", "axis": 0, "vel": 5.0, "distance": 1.0})
        self.assertFalse(r["ok"])

    def test_the_move_off_creeps_never_faster_than_the_slider_in_machine_units(self):
        # M6 (operator 2026-12-06): 2 mm/s, converted to machine units, never above the slider
        self.assertEqual(self.send_as({"cmd": "jog_incr", "axis": 0, "vel": 1.0, "distance": 1.0}), {"ok": True})
        self.assertEqual(self.incr_writes()[0][3], 1.0, "a slower slider is kept")

    def test_an_inch_machine_creeps_at_2_mm_in_inches(self):
        current().stat.linear_units = 1 / 25.4
        self.assertEqual(self.send_as({"cmd": "jog_incr", "axis": 0, "vel": 5.0, "distance": 1.0}), {"ok": True})
        self.assertAlmostEqual(self.incr_writes()[0][3], sl.MOVE_OFF_CREEP_MM_S / 25.4)

    def test_unread_units_refuse_the_move_off(self):
        current().stat.linear_units = None
        r = self.send_as({"cmd": "jog_incr", "axis": 0, "vel": 5.0, "distance": 1.0})
        self.assertEqual(r, {"ok": False, "error": sl.UNITS_UNREAD.format(L="X")})
        self.assertEqual(self.incr_writes(), [])

    def test_a_zero_speed_names_itself(self):
        # Fable on M6: a zero jog speed was refused as "units unread"
        r = self.send_as({"cmd": "jog_incr", "axis": 0, "vel": 0.0, "distance": 1.0})
        self.assertEqual(r, {"ok": False, "error": sl.NO_SPEED.format(L="X")})
        self.assertEqual(self.incr_writes(), [])

    def test_a_short_step_is_refused(self):
        r = self.send_as({"cmd": "jog_incr", "axis": 0, "vel": 5.0, "distance": 0.2})
        self.assertIn("within the 0.40 overshoot", r["error"])
        self.assertEqual(self.incr_writes(), [])


class TheExceptions(_SL):
    def test_unknown_kins_never_falls_into_the_fallback(self):
        gw_facts._kins_is_switchable = lambda: True        # a switchable machine, its type unread
        self.at(-0.5, 0.0, -1.0)
        gw_state._shared_status = gw_state._shared_status   # (unchanged)
        r = self.send_as(self.receive({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1}),
                         joints_beyond_limit=["X"])
        self.assertEqual(r, {"ok": False, "error": sl.KINS_UNREAD})
        self.assertEqual(self.jog_writes(), [])


if __name__ == "__main__":
    unittest.main()
