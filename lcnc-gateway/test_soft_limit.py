"""soft_limit — the pure SL rules (plan SL v1–v5, Codex R539–R544).

The three window forms of R539 with their MAX mirrors, the margin, the exact
final admission (R540), the synchronized-group rule (homing.c:211–226), the
servo witness (R542/R544: a fresh echo with frozen motion values never
proves anything) and the move-off record's two halves (R541/R542)."""
import unittest

import soft_limit as sl
from soft_limit import Bounds, MoveOff, ServoRead

PERIOD = 0.001


def B(jmin, jmax, amin, amax):
    return Bounds(float(jmin), float(jmax), float(amin), float(amax))


def mirror(b: Bounds) -> Bounds:
    return Bounds(-b.j_max, -b.j_min, -b.a_max, -b.a_min)


class Classify(unittest.TestCase):
    def test_r539_form_1_narrow_joint_window(self):
        b = B(-0.1, 0.3, 0, 100)
        c = sl.classify("X", -0.2, b)
        self.assertEqual((c["kind"], c["side"], c["away"]), ("past", "min", +1))
        self.assertEqual(c["windows"], ["joint", "axis"])
        t, why = sl.move_off_target("X", -0.2, b, False, 1.0)
        self.assertIsNone(why)
        self.assertAlmostEqual(t, 0.15)               # inside the JOINT window, never +1
        tm, _ = sl.move_off_target("X", 0.2, mirror(b), False, 1.0)
        self.assertAlmostEqual(tm, -0.15)

    def test_r539_form_2_only_the_joint_violated(self):
        b = B(0, 10, -5, 15)
        c = sl.classify("X", -0.2, b)
        self.assertEqual((c["kind"], c["windows"]), ("past", ["joint"]))
        t, _ = sl.move_off_target("X", -0.2, b, False, 1.0)
        self.assertAlmostEqual(t, 1.0)
        tm, _ = sl.move_off_target("X", 0.2, mirror(b), False, 1.0)
        self.assertAlmostEqual(tm, -1.0)

    def test_r539_form_3_opposite_directions_refuse(self):
        for b, p in ((B(0, 1, 2, 3), 1.5), (mirror(B(0, 1, 2, 3)), -1.5)):
            c = sl.classify("X", p, b)
            self.assertEqual(c["kind"], "no_room")
            t, why = sl.move_off_target("X", p, b, False, 1.0)
            self.assertIsNone(t)
            self.assertIn("leave no room", why)

    def test_exactly_on_the_axis_limit_is_inside(self):
        self.assertEqual(sl.classify("Z", 0.1, B(-190.1, 0.6, -190, 0.1))["kind"], "inside")
        self.assertEqual(sl.classify("Z", 0.1 + 1e-9, B(-190.1, 0.6, -190, 0.1))["kind"], "past")

    def test_joint_window_uses_linuxcncs_eps(self):
        b = B(-0.1, 685.1, -0.2, 690)
        self.assertEqual(sl.classify("X", -0.1 - 5e-13, b)["kind"], "inside")
        self.assertEqual(sl.classify("X", -0.1 - 2e-12, b)["kind"], "past")

    def test_unknown_inputs_close(self):
        for p, b in ((None, B(0, 1, 0, 1)), (0.5, None), (float("nan"), B(0, 1, 0, 1)),
                     (0.5, B(0, float("inf"), 0, 1))):
            self.assertEqual(sl.classify("X", p, b)["kind"], "unknown")


class Margin(unittest.TestCase):
    def test_mm_inch_degree_and_the_half_width_cap(self):
        self.assertAlmostEqual(sl.margin(0, 100, False, 1.0), 1.0)
        self.assertAlmostEqual(sl.margin(0, 100, False, 1 / 25.4), 1 / 25.4)
        self.assertAlmostEqual(sl.margin(-120, 120, True, None), 1.0)
        self.assertAlmostEqual(sl.margin(0, 1.5, False, 1.0), 0.75)
        self.assertIsNone(sl.margin(0, 0, False, 1.0))
        self.assertIsNone(sl.margin(0, 10, False, None))


class Steps(unittest.TestCase):
    b = B(-0.1, 685.1, -0.1, 685)

    def test_toward_short_far_and_admitted(self):
        p = -0.5                                       # 0.4 past L = -0.1
        self.assertIn("jog X+", sl.step_refusal("X", p, self.b, -1, 1.0))
        self.assertIn("within the 0.40 overshoot", sl.step_refusal("X", p, self.b, +1, 0.2))
        # E exactly ON L is not inside (exactly representable numbers; -0.5 + 0.4
        # is -0.09999999999999998 in doubles — inside, as LinuxCNC's own sum)
        edge = B(-0.25, 685.1, -0.25, 685)
        self.assertIn("within", sl.step_refusal("X", -0.5, edge, +1, 0.25))
        self.assertIsNone(sl.step_refusal("X", p, self.b, +1, 1.0))
        self.assertEqual(sl.step_refusal("X", p, self.b, +1, 686.0), sl.STEP_FAR)

    def test_the_max_mirror(self):
        p = 685.4                                      # 0.4 past U = 685
        self.assertIsNone(sl.step_refusal("X", p, self.b, -1, 1.0))
        edge = B(-0.1, 685.25, -0.1, 685.25)
        self.assertIn("within", sl.step_refusal("X", 685.5, edge, -1, 0.25))
        self.assertEqual(sl.step_refusal("X", p, self.b, -1, 686.0), sl.STEP_FAR)


class FinalAdmission(unittest.TestCase):
    def test_any_bound_change_refuses_exactly(self):
        prep = B(-0.1, 0.3, 0, 0.3)
        moved = B(-0.1, 0.3, 0, 0.2999999999)          # < 1e-9 inward (R540)
        self.assertEqual(sl.final_admission(prep, moved, 0.3, "min", held=False), sl.LIMITS_CHANGED)
        self.assertIsNone(sl.final_admission(prep, B(-0.1, 0.3, 0, 0.3), 0.3, "min", held=False))

    def test_the_end_against_the_actual_bounds(self):
        b = B(0, 10, -5, 15)
        self.assertIsNone(sl.final_admission(b, b, 1.0, "min", held=True))
        self.assertEqual(sl.final_admission(b, b, 10.0, "min", held=True), sl.LIMITS_CHANGED)
        self.assertEqual(sl.final_admission(b, b, 0.0, "min", held=False), sl.LIMITS_CHANGED)
        self.assertIsNone(sl.final_admission(b, b, 0.0, "max", held=False))


class Synchronized(unittest.TestCase):
    def test_homing_c_rule(self):
        self.assertTrue(sl.synchronized(0, [-1, -1, -1]))
        self.assertFalse(sl.synchronized(0, [0, 0, 0]))
        self.assertTrue(sl.synchronized(1, [0, 1, -1]))    # 1 shares |−1|
        self.assertFalse(sl.synchronized(0, [0, 1, -1]))
        self.assertIsNone(sl.synchronized(0, [0, None, 0]))
        self.assertIsNone(sl.synchronized(5, [0, 0, 0]))


def R(r0, clock, pos=0.0, vel=0.0, inpos=True, clock_b=None):
    return ServoRead(r0=r0, clock_a=clock, clock_b=clock if clock_b is None else clock_b, r1=r0 + 1e-5,
                     pos=pos, vel=vel, inpos=inpos)


class Witness(unittest.TestCase):
    def test_base_after_t0_then_two_periods(self):
        reads = [R(0.9, 1.000), R(1.01, 1.010), R(1.011, 1.0105), R(1.02, 1.012)]
        self.assertIsNone(sl.witnessed_after(1.0, reads[:3], PERIOD))     # clock went backwards at [2]
        ok = [R(0.9, 1.000), R(1.01, 1.010), R(1.0105, 1.011), R(1.02, 1.012)]
        self.assertIs(sl.witnessed_after(1.0, ok, PERIOD), ok[3])         # base [1], +2 periods at [3]

    def test_a_frozen_clock_never_proves(self):
        reads = [R(1.01 + i * 0.03, 2.0) for i in range(20)]              # 600 ms, clock frozen
        self.assertIsNone(sl.witnessed_after(1.0, reads, PERIOD))

    def test_reads_before_t0_never_are_the_base(self):
        reads = [R(0.5, 1.0), R(0.6, 1.1), R(0.7, 1.2)]
        self.assertIsNone(sl.witnessed_after(1.0, reads, PERIOD))

    def test_invalid_read_or_period_closes(self):
        reads = [R(1.01, 1.0), R(1.02, 1.01, vel=float("nan"))]
        self.assertIsNone(sl.witnessed_after(1.0, reads, PERIOD))
        self.assertIsNone(sl.witnessed_after(1.0, [R(1.01, 1.0), R(1.02, 1.01)], 0.0))


def rec(kind="held", p0=-0.5, target=1.0):
    return MoveOff(kind=kind, owner=("ck", 1), link=object(), link_seq=1, axis=0, letter="X", joint=0,
                   sign=+1, p0=p0, target=target, lo=-0.1, hi=685.0, prev_serial=40)


TOL = 1e-6


class Record(unittest.TestCase):
    def obs(self, r, now, echo=None, done=False, reads=(), off=False):
        r.observe(now, echo, done, off, list(reads), PERIOD, TOL)

    def test_unchanged_serial_is_never_booked(self):
        r = rec()
        r.written(40, 1.0)                               # the channel write failed (emcmodule.cc:233–237)
        self.assertEqual(r.phase, "unclear")
        self.obs(r, 1.1, echo=40, done=True, reads=[R(1.05, 1.0, pos=1.0)])
        self.assertFalse(r.finished)                     # old serial DONE proves nothing; no done at T without booking

    def test_new_serial_books_and_a_step_is_one_shot(self):
        r = rec(kind="step")
        r.written(41, 1.0)
        self.assertEqual((r.phase, r.jog_serial, r.gesture_alive), ("running", 41, False))

    def test_done_at_target_after_booking(self):
        r = rec()
        r.written(41, 1.0)
        self.obs(r, 1.1, echo=41, done=True, reads=[R(0.99, 1.0, pos=1.0), R(1.05, 1.05, pos=0.5, vel=10, inpos=False)])
        self.assertFalse(r.finished)                     # the read at T predates the booking
        self.obs(r, 1.2, reads=[R(1.15, 1.15, pos=1.0)])
        self.assertEqual(r.result, "done")
        self.assertFalse(r.ended)                        # the held gesture is alive: spent
        self.assertEqual(r.public_phase(), "spent")
        self.assertEqual(r.reason(), sl.RELEASE_FIRST)
        r.end_gesture("release")
        self.assertTrue(r.ended)

    def test_fresh_echo_with_frozen_motion_never_releases(self):
        """R542 Rest B / R544: the stop's exact DONE with an OLD rest — the
        clock frozen (the controller has not run since) — proves nothing."""
        r = rec()
        r.written(41, 1.0)
        st = r.stop_began("stop", 41)
        r.stop_written(st, 42)
        self.obs(r, 1.30, echo=42, done=True, reads=[R(1.25, 5.000, pos=-0.4)])
        frozen = [R(1.31 + 0.03 * i, 5.000, pos=-0.4) for i in range(10)]   # 300 ms, clock frozen
        self.obs(r, 1.62, echo=42, done=True, reads=frozen)
        self.assertFalse(r.finished)
        self.assertEqual(r.phase, "stop_owed")
        # the controller runs again: braking, then rest — proven only then
        self.obs(r, 1.70, echo=42, done=True, reads=[R(1.66, 5.001, pos=0.2, vel=2.0, inpos=False),
                                                    R(1.69, 5.031, pos=0.25)])
        self.assertEqual(r.result, "stopped")
        # the evidence it ended with (R544 build note): the UNROUNDED t0 of
        # the exact DONE, the stop's own serial, the full BASE and PROOF
        ev = r.evidence
        self.assertEqual((ev["kind"], ev["serial"], ev["t0"]), ("stop", 42, 1.30))
        self.assertGreater(ev["base"]["r0"], ev["t0"])
        self.assertGreaterEqual(ev["proof"]["clock_a"], ev["base"]["clock_a"] + 1.5 * PERIOD)
        self.assertEqual(set(ev["proof"]), {"r0", "clock_a", "clock_b", "r1", "pos", "vel", "inpos"})

    def test_not_run_needs_the_exact_p0_after_the_fence(self):
        r = rec()
        r.written(41, 1.0)
        self.obs(r, 1.05, echo=41, done=True)
        self.obs(r, 1.10, reads=[R(1.09, 2.0, pos=-0.5)])
        self.obs(r, 1.25, reads=[R(1.24, 2.15, pos=-0.5)])
        self.assertTrue(r.fence_due)                     # the TRIGGER, nothing proven
        self.assertFalse(r.finished)
        st = r.stop_began("stop", 41)
        r.fence_written = True
        r.stop_written(st, 42)
        self.obs(r, 1.30, echo=42, done=True)
        self.obs(r, 1.40, reads=[R(1.35, 2.25, pos=-0.5), R(1.38, 2.28, pos=-0.5)])
        self.assertEqual(r.result, "not_run")

    def test_a_passed_stop_echo_is_unclear(self):
        r = rec()
        r.written(41, 1.0)
        st = r.stop_began("stop", 41)
        r.stop_written(st, 42)
        self.obs(r, 1.2, echo=43, done=True)
        self.assertEqual(r.phase, "unclear")
        # a later MANUAL stop does not close an unclear record ...
        st2 = r.stop_began("stop", 43)
        r.stop_written(st2, 44)
        self.obs(r, 1.3, echo=44, done=True)
        self.obs(r, 1.4, reads=[R(1.35, 3.0, pos=0.0), R(1.38, 3.03, pos=0.0)])
        self.assertFalse(r.finished)
        # ... an Abort does
        ab = r.stop_began("abort", 44)
        r.stop_written(ab, 45)
        self.obs(r, 1.5, echo=45, done=True)
        self.obs(r, 1.6, reads=[R(1.55, 3.2, pos=0.0), R(1.58, 3.23, pos=0.0)])
        self.assertEqual(r.result, "aborted")

    def test_stop_failed_closes_by_a_later_manual_stop(self):
        r = rec()
        r.written(41, 1.0)
        st = r.stop_began("stop", 41)
        r.stop_raised(st)
        self.assertEqual(r.phase, "stop_failed")
        st2 = r.stop_began("stop", 41)
        r.stop_written(st2, 42)
        self.obs(r, 1.3, echo=42, done=True)
        self.obs(r, 1.4, reads=[R(1.35, 3.0, pos=0.1), R(1.38, 3.03, pos=0.1)])
        self.assertEqual(r.result, "stopped")

    def test_link_change_never_completes_by_position(self):
        r = rec()
        r.written(41, 1.0)
        r.link_change()
        self.obs(r, 2.0, reads=[R(1.9, 4.0, pos=1.0)])                     # equal to the old T
        self.assertFalse(r.finished)
        ab = r.stop_began("abort", 7)
        r.stop_written(ab, 8)
        self.obs(r, 2.1, echo=8, done=True)
        self.obs(r, 2.2, reads=[R(2.15, 4.2, pos=1.0), R(2.18, 4.23, pos=1.0)])
        self.assertEqual(r.result, "aborted")

    def test_machine_off_ends_the_motion_half(self):
        r = rec()
        r.write_raised()
        self.obs(r, 1.0, off=True)
        self.assertEqual(r.result, "machine_off")

    def test_a_stop_proof_waits_past_a_moving_first_read(self):
        """Codex R545 MT-I73: the first read past BASE + 1.5 periods may still
        be braking — the proof waits for a later read at rest, never ends
        the search there."""
        r = rec()
        r.written(41, 1.0)
        r.end_gesture("release")
        st = r.stop_began("stop", 41)
        r.stop_written(st, 42)
        self.obs(r, 2.00, echo=42, done=True)
        self.obs(r, 2.02, echo=42, done=True, reads=[R(2.01, 2.01, pos=-0.3, vel=5.0, inpos=False),
                                                    R(2.02, 2.02, pos=-0.3, vel=3.0, inpos=False)])
        self.assertFalse(r.finished)
        self.obs(r, 2.04, echo=42, done=True, reads=[R(2.03, 2.03, pos=-0.3), R(2.04, 2.04, pos=-0.3)])
        self.assertEqual(r.result, "stopped")
        self.assertTrue(r.ended)
        self.assertTrue(r.evidence["proof"]["inpos"])
        self.assertEqual(r.evidence["proof"]["vel"], 0.0)

    def test_a_step_is_spent_at_acceptance_whatever_its_write(self):
        """Codex R545 MT-I74: a step's gesture is spent when the record is
        made — an unclear step (the channel write gave no new serial) is
        ended by the machine going off, with no release packet ever."""
        r = rec(kind="step")
        self.assertFalse(r.gesture_alive)
        r.written(40, 1.0)                               # no new serial: unclear
        self.assertEqual(r.phase, "unclear")
        self.obs(r, 2.0, off=True)
        self.assertEqual(r.result, "machine_off")
        self.assertTrue(r.ended)




class TestCreepSpeed(unittest.TestCase):
    """M6 (machine day 2026-12-05, operator 2026-12-06): the move-off
    creeps — 2 mm/s or 2°/s in machine units, never above the slider."""

    def test_the_creep_in_machine_units_never_above_the_slider(self):
        self.assertEqual(sl.creep_speed(50.0, False, 1.0, 1.0), 2.0)
        self.assertEqual(sl.creep_speed(1.0, False, 1.0, 1.0), 1.0)
        self.assertAlmostEqual(sl.creep_speed(5.0, False, 1 / 25.4, 1.0), 2.0 / 25.4)
        self.assertEqual(sl.creep_speed(30.0, True, 1.0, 1.0), 2.0)

    def test_unread_units_or_no_speed_are_refused(self):
        for args in ((5.0, False, None, 1.0), (5.0, True, 1.0, None), (5.0, False, 0.0, 1.0),
                     (0.0, False, 1.0, 1.0), (float("nan"), False, 1.0, 1.0)):
            self.assertIsNone(sl.creep_speed(*args), args)


if __name__ == "__main__":
    unittest.main()
