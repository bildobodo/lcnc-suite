"""The coordinate basis (coord_basis — F-G5X step 1, plans v1–v6, Codex
R508–R513): the MDI scan, the NML-operation table, the ledger, PATH /
CAPABILITY / DELIVERY, the tolerance, the mirrors, the compares, L20's full
after-effect, the publication binding, the read jobs and their collector.
Pure: no gateway import."""
import random
import unittest

import coord_basis as cb
from coord_basis import (ALL, NOTHING, INDEX, ORIGIN, G92, G92_STORED, TLO, TOOLTABLE, UNITS, SELECT,
                         OpContext, Ledger, ReadValues, CONFIRMED, UNCONFIRMED, INCONSISTENT)

Z9 = (0.0,) * 9


def v9(**kw):
    out = [0.0] * 9
    for k, val in kw.items():
        out[cb.AXES.index(k)] = float(val)
    return tuple(out)


class TestMdiScan(unittest.TestCase):
    """v2 §7 + v3 §7 (G4): active comments first, ALL as the default."""

    def test_active_comments_open_all(self):
        for line in ("(PY,print(1))", ";py,import x", "(pyrun,f.py)", "(pyreload)", "(abort, stop)",
                     "(DEBUG, #<_foo>)", "(print,#<_x>)", "(log, #<a>)"):
            with self.subTest(line=line):
                self.assertEqual(cb.mdi_effect(line), ALL)

    def test_passive_comments_open_nothing(self):
        for line in ("(DEBUG, #5221)", "(msg,hi)", "(a plain comment)", "(logopen,f.txt)", "(logclose)",
                     "; just text"):
            with self.subTest(line=line):
                self.assertEqual(cb.mdi_effect(line), NOTHING)

    def test_nested_or_open_comment_is_all(self):
        self.assertEqual(cb.mdi_effect("(a (b) c)"), ALL)
        self.assertEqual(cb.mdi_effect("G0 X1 (open"), ALL)

    def test_words(self):
        self.assertEqual(cb.mdi_effect("G10 L2 P3 X5"), {cb.row(3), ORIGIN})
        self.assertEqual(cb.mdi_effect("G10 L20 P0 Z0"), set(cb.ROWS) | SELECT)
        self.assertEqual(cb.mdi_effect("G10 L1 P1 Z50"), {TOOLTABLE, TLO})
        self.assertEqual(cb.mdi_effect("G55"), SELECT)
        self.assertEqual(cb.mdi_effect("G59.1"), SELECT)
        self.assertEqual(cb.mdi_effect("G92 X3"), {G92, G92_STORED})
        self.assertEqual(cb.mdi_effect("G43 H1"), {TLO})
        self.assertEqual(cb.mdi_effect("G49"), {TLO})
        self.assertEqual(cb.mdi_effect("T1 M6"), {TLO, TOOLTABLE})
        self.assertEqual(cb.mdi_effect("M2"), SELECT | {G92, G92_STORED})
        self.assertEqual(cb.mdi_effect("G21"), {UNITS})
        self.assertEqual(cb.mdi_effect("G0 X10 Y20 F100"), NOTHING)
        self.assertEqual(cb.mdi_effect("G53 G0 Z0"), NOTHING)
        self.assertEqual(cb.mdi_effect("M3 S1000"), NOTHING)

    def test_conservative_all(self):
        for line in ("#3116=0", "#5221=5", "G0 X[1+2]", "o<sub> call", "M70", "M100", "G10 L3 P1",
                     "G12 X1", "X1 &"):
            with self.subTest(line=line):
                self.assertEqual(cb.mdi_effect(line), ALL)

    def test_remapped_codes_are_all(self):
        self.assertEqual(cb.mdi_effect("T1 M6", frozenset({"M6"})), ALL)
        self.assertEqual(cb.mdi_effect("M600", frozenset({"M600"})), ALL)
        self.assertEqual(cb.mdi_effect("T3", frozenset({"T"})), ALL)


class TestOpTable(unittest.TestCase):
    """v3 §2.2 + v4 §4.2 (G1, G2, G14)."""

    def test_abort(self):
        self.assertEqual(cb.op_effect("abort", (), OpContext(task_mode=cb.MODE_MDI, queue_empty_proven=True)), ALL)
        self.assertEqual(cb.op_effect("abort", (), OpContext(task_mode=cb.MODE_AUTO, hook_configured=False,
                                                             queue_empty_proven=True)), ALL)
        self.assertEqual(cb.op_effect("abort", (), OpContext(task_mode=cb.MODE_MDI, hook_configured=False,
                                                             queue_empty_proven=True)), NOTHING)
        self.assertEqual(cb.op_effect("abort", (), OpContext(task_mode=cb.MODE_MDI, hook_configured=False)), ALL)

    def test_state(self):
        self.assertEqual(cb.op_effect("state", (cb.STATE_ON,), OpContext()), NOTHING)
        for s in (cb.STATE_ESTOP, cb.STATE_ESTOP_RESET, cb.STATE_OFF):
            self.assertEqual(cb.op_effect("state", (s,), OpContext(queue_empty_proven=True)), ALL)

    def test_mode(self):
        ok = OpContext(task_mode=cb.MODE_MANUAL, queue_empty_proven=True)
        self.assertEqual(cb.op_effect("mode", (cb.MODE_MDI,), ok), NOTHING)            # NR7
        self.assertEqual(cb.op_effect("mode", (cb.MODE_AUTO,), OpContext(task_mode=cb.MODE_MDI)), ALL)
        # MT510-03: leaving MDI for MANUAL runs the abort path; NR17 owed
        self.assertEqual(cb.op_effect("mode", (cb.MODE_MANUAL,),
                                      OpContext(task_mode=cb.MODE_MDI, queue_empty_proven=True)), ALL)
        self.assertEqual(cb.op_effect("mode", (cb.MODE_MANUAL,), OpContext(task_mode=cb.MODE_MANUAL)), NOTHING)
        # a forced switch into the same MDI runs emcTaskAbort too
        self.assertEqual(cb.op_effect("mode", (cb.MODE_MDI,), OpContext(task_mode=cb.MODE_MDI)), ALL)

    def test_auto_and_others(self):
        self.assertEqual(cb.op_effect("auto", (cb.AUTO_RUN, 0), OpContext()), ALL)
        self.assertEqual(cb.op_effect("auto", (cb.AUTO_STEP,), OpContext(interp_idle=True)), ALL)
        self.assertEqual(cb.op_effect("auto", (cb.AUTO_STEP,), OpContext(interp_idle=False)), NOTHING)
        self.assertEqual(cb.op_effect("auto", (cb.AUTO_RESUME,), OpContext()), NOTHING)
        self.assertEqual(cb.op_effect("tool_offset", (1, 50.0), OpContext()), {TOOLTABLE})   # never TLO (G14)
        self.assertEqual(cb.op_effect("load_tool_table", (), OpContext()), {TOOLTABLE})
        for name in ("jog", "home", "spindle", "flood", "feedrate"):
            self.assertEqual(cb.op_effect(name, (), OpContext()), NOTHING)
        for name in ("program_open", "task_plan_synch", "reset_interpreter", "something_new"):
            self.assertEqual(cb.op_effect(name, (), OpContext()), ALL)


def full(link=1, **kw):
    base = dict(link_seq=link, read_id="r", at=1.0, full=True, index=1, index_stored=1, origin=Z9, rotation=0.0,
                g92=Z9, tlo=v9(z=50), rows={1: Z9 + (0.0,)}, g92_stored=(0.0,) + Z9, position=v9(x=10, y=20, z=50))
    base.update(kw)
    return ReadValues(**base)


class TestLedger(unittest.TestCase):

    def test_booking_before_effect_and_rev(self):
        lg = Ledger()
        lg.link(1)
        rev0 = lg.snapshot().rev
        self.assertEqual(lg.book(NOTHING), rev0)                    # an empty effect leaves rev (G6)
        self.assertTrue(lg.adopt(full(), {}, rev0))
        s = lg.snapshot()
        self.assertEqual(cb.classify(s, cb.need_start([1]), 1), CONFIRMED)
        lg.book(frozenset({cb.row(3), ORIGIN}))
        self.assertEqual(cb.classify(lg.snapshot(), cb.need_start([1]), 1), UNCONFIRMED)
        self.assertEqual(cb.classify(lg.snapshot(), {INDEX}, 1), CONFIRMED)

    def test_read_with_a_booking_between_adopts_nothing(self):
        lg = Ledger()
        lg.link(1)
        rev0 = lg.snapshot().rev
        lg.book(ALL)
        self.assertFalse(lg.adopt(full(), {}, rev0))

    def test_rev0_after_the_reads_own_mode_switch(self):
        lg = Ledger()
        lg.link(1)
        lg.book(ALL)                     # the read's own switch to MDI books ALL …
        rev0 = lg.snapshot().rev         # … rev0 is taken after it (v4 §3.3)
        self.assertTrue(lg.adopt(full(), {}, rev0))

    def test_link_change(self):
        lg = Ledger()
        lg.link(1)
        lg.adopt(full(), {}, lg.snapshot().rev)
        lg.link(2)
        self.assertEqual(cb.classify(lg.snapshot(), {INDEX}, 2), UNCONFIRMED)
        self.assertFalse(lg.adopt(full(link=1), {}, lg.snapshot().rev))

    def test_detector_never_confirms(self):
        lg = Ledger()
        lg.link(1)
        self.assertTrue(lg.adopt(full(full=False), {}, lg.snapshot().rev))
        self.assertEqual(cb.classify(lg.snapshot(), {INDEX}, 1), UNCONFIRMED)
        lg.adopt(full(full=False), {ORIGIN: "Interpreter: G54 X5 · Status: G54 X0"}, lg.snapshot().rev)
        self.assertEqual(cb.classify(lg.snapshot(), cb.need_display(), 1), INCONSISTENT)
        # even values of a detector read, if they were ever held, confirm nothing
        s = cb.Snapshot(rev=3, link_seq=1, values=full(full=False), open=NOTHING)
        self.assertEqual(cb.classify(s, {INDEX}, 1), UNCONFIRMED)

    def test_inconsistent_survives_a_jog_but_not_a_booking(self):
        lg = Ledger()
        lg.link(1)
        lg.adopt(full(), {ORIGIN: "x"}, lg.snapshot().rev)
        lg.book(NOTHING)                 # a jog books nothing: the finding stays
        self.assertEqual(cb.classify(lg.snapshot(), {ORIGIN}, 1), INCONSISTENT)
        lg.book({ORIGIN})
        self.assertEqual(cb.classify(lg.snapshot(), {ORIGIN}, 1), UNCONFIRMED)

    def test_point_statement_lifetime(self):
        """v4 §3.2, G22: an agreement holds at its position, rev and Link."""
        lg = Ledger()
        lg.link(0)
        rev = lg.snapshot().rev
        self.assertTrue(lg.point_statement((0.0, 0.0, 0.0), rev, 5.0))
        s = lg.snapshot()
        self.assertTrue(cb.point_statement_holds(s, (0.0, 0.0, 0.0), 0, 1e-6))
        self.assertFalse(cb.point_statement_holds(s, (10.0, 0.0, 0.0), 0, 1e-6))     # a jog
        lg.book({TLO})
        self.assertFalse(cb.point_statement_holds(lg.snapshot(), (0.0, 0.0, 0.0), 0, 1e-6))


class TestPathCapabilityDelivery(unittest.TestCase):
    """MT511-01, MT512-02, R513 (G30–G35)."""
    INST = (4242, 777)

    def rec(self, **kw):
        r = {"instance": list(self.INST), "sha256": "aa", "mtime": 100.0, "python_toplevel": "x.py"}
        r.update(kw)
        return r

    def test_record_path(self):
        self.assertEqual(cb.record_path(None, self.INST, 200.0)[0], cb.PATH_UNKNOWN)              # G34d
        self.assertEqual(cb.record_path(self.rec(), (1, 2), 200.0)[0], cb.PATH_UNKNOWN)
        self.assertEqual(cb.record_path(self.rec(mtime=300.0), self.INST, 200.0)[0], cb.PATH_UNKNOWN)  # G34c
        self.assertEqual(cb.record_path(self.rec(), self.INST, 200.0)[0], cb.PATH_PYTHON)
        self.assertEqual(cb.record_path(self.rec(python_toplevel=None), self.INST, 200.0)[0], cb.PATH_DETECTOR)

    def test_restore_with_old_mtime_is_unknown_and_latched(self):
        """G34a + R513: a copy2 restore brings an old mtime but other bytes."""
        path, latched = cb.current_path(cb.PATH_PYTHON, "aa", "bb", False)
        self.assertEqual((path, latched), (cb.PATH_UNKNOWN, True))
        self.assertEqual(cb.current_path(cb.PATH_PYTHON, "aa", "aa", latched), (cb.PATH_UNKNOWN, True))
        self.assertEqual(cb.current_path(cb.PATH_PYTHON, "aa", "aa", False), (cb.PATH_PYTHON, False))   # G34b

    def test_capability(self):
        self.assertTrue(cb.may_attempt_full(cb.PATH_PYTHON, cb.CAP_UNTRIED, False))       # G30: no stamp needed
        self.assertTrue(cb.may_attempt_full(cb.PATH_PYTHON, cb.CAP_FAILED, False))        # G31
        self.assertFalse(cb.may_attempt_full(cb.PATH_PYTHON, cb.CAP_ERROR, False))        # G33
        self.assertTrue(cb.may_attempt_full(cb.PATH_PYTHON, cb.CAP_ERROR, True))
        self.assertFalse(cb.may_attempt_full(cb.PATH_PYTHON, cb.CAP_UNAVAILABLE, True))
        self.assertFalse(cb.may_attempt_full(cb.PATH_UNKNOWN, cb.CAP_UNTRIED, True))
        self.assertFalse(cb.may_attempt_full(cb.PATH_DETECTOR, cb.CAP_UNTRIED, True))
        for path in (cb.PATH_PYTHON, cb.PATH_UNKNOWN):                                   # G32: no name fallback
            self.assertFalse(cb.may_detect(path))
        self.assertTrue(cb.may_detect(cb.PATH_DETECTOR))
        self.assertEqual(cb.job_outcome(True, False, ["py_execute(x): Python plugin not initialized"]),
                         cb.OUT_PLUGIN_UNINIT)
        self.assertEqual(cb.job_outcome(True, False, []), cb.OUT_JOB_ERROR)   # the text taken by another reader
        self.assertEqual(cb.job_outcome(False, False, []), cb.OUT_TRANSPORT)
        self.assertEqual(cb.next_capability(cb.CAP_OK, cb.OUT_TRANSPORT), cb.CAP_FAILED)
        self.assertEqual(cb.next_capability(cb.CAP_FAILED, cb.OUT_OK), cb.CAP_OK)

    def test_delivery(self):
        self.assertEqual(cb.delivery_mode(None), (cb.DELIVERY_ACTIVE, None))
        self.assertEqual(cb.delivery_mode("interim"), (cb.DELIVERY_INTERIM, None))
        mode, why = cb.delivery_mode("off")
        self.assertEqual(mode, cb.DELIVERY_ACTIVE)
        self.assertIsNotNone(why)


class TestTolerance(unittest.TestCase):
    """MT511-03, MT512-04 (G36)."""

    def test_operand_scaled_cancellation(self):
        for m, o in ((1000.0, 999.9), (1e6, 1e6 - 0.1)):
            mm = m - o
            inch = (m / 25.4 - o / 25.4) * 25.4
            self.assertLessEqual(abs(mm - inch), cb.e_point((m, o)))
            self.assertGreater(abs(mm - inch), 4 * cb.U * abs(mm))     # a result-based bound would fail

    def test_point_compare_bound_from_operands(self):
        """R511 counter-case through the detector: the inch path's program
        point of large, nearly equal operands agrees under the operand bound."""
        for m, o in ((1000.0, 999.9), (1e6, 1e6 - 0.1)):
            pos, g5x = v9(z=m), v9(z=o)
            p_inch = v9(z=(m / 25.4 - o / 25.4) * 25.4)
            diff, _ = cb.point_compare(p_inch, (2,), pos, Z9, Z9, g5x, 0.0, Z9, 0.0)
            self.assertEqual(diff, [])

    def test_large_value_small_difference_is_seen(self):
        a, b = 1e6, 1e6 + 0.0005
        self.assertGreater(abs(a - b), cb.e_component(a, b))

    def test_inch_print_quantum(self):
        self.assertAlmostEqual(cb.q_debug(25.4, 1.0), 1.27e-5)

    def test_angle_paths_meet_within_the_term(self):
        rnd = random.Random(7)
        for _ in range(2000):
            r = rnd.uniform(-360.0, 360.0)
            x, y = rnd.uniform(-1e5, 1e5), rnd.uniform(-1e5, 1e5)
            fx, fy = cb.interp_rotate(x, y, r)
            bx, by = cb.canon_rotate(fx, fy, -r)
            rho = abs(x) + abs(y)
            bound = 2 * cb.e_theta(r, rho) + cb.e_point((x, y, fx, fy))
            self.assertLessEqual(abs(bx - x), bound)
            self.assertLessEqual(abs(by - y), bound)

    def test_outside_the_domain_is_unproven(self):
        self.assertFalse(cb.angle_in_domain(100000.0))
        self.assertFalse(cb.angle_in_domain(float("nan")))
        self.assertTrue(cb.angle_in_domain(-360.0))


class TestDetector(unittest.TestCase):

    def test_stale_r5_row_differs(self):
        """The native equal-codes case: interpreter G54 X5 R5, status X0 R0."""
        diff, why = cb.point_compare((5.852531, 9.526168, 0.0) + (0.0,) * 6, (0, 1, 2), v9(x=10, y=10), Z9, Z9,
                                     Z9, 0.0, Z9, 0.5e-6)
        self.assertEqual(diff, ["X", "Y"])
        self.assertIsNone(why)

    def test_healthy_agrees(self):
        pos = v9(x=10, y=10, z=50)
        g5x = v9(x=5)
        ps = cb.canon_unoffset(pos, v9(z=50), g5x, 5.0, Z9)
        diff, why = cb.point_compare(ps, (0, 1, 2), pos, Z9, v9(z=50), g5x, 5.0, Z9, 0.0)
        self.assertEqual(diff, [])

    def test_outside_domain_xy_unproven_other_axes_still_count(self):
        diff, why = cb.point_compare(v9(z=3), (0, 1, 2), Z9, Z9, Z9, Z9, 100000.0, Z9, 0.0)
        self.assertEqual(why, "Rotation outside the checked range")
        self.assertEqual(diff, ["Z"])            # a measured Z contradiction stays a finding (R513)

    def test_compensated_first_tlo_only_the_flag_finds_it(self):
        """v6 §6: interpreter O50 + TLO50, status O100 + TLO0: the point agrees."""
        pos = v9(z=100)
        p_interp = v9(z=0)
        diff, _ = cb.point_compare(p_interp, (2,), pos, Z9, Z9, v9(z=100), 0.0, Z9, 0.0)
        self.assertEqual(diff, [])
        self.assertEqual(cb.tlo_flag_finding(1.0, Z9), "Tool length: interpreter applied · status none")
        self.assertEqual(cb.tlo_flag_finding(0.0, v9(z=50)), "Tool length: interpreter none · status applied")
        self.assertIsNone(cb.tlo_flag_finding(1.0, v9(z=40)))    # Codex's B: both flags true

    def test_decode_coord_system(self):
        self.assertEqual([cb.decode_coord_system(v) for v in (540, 590, 591, 593)], [1, 6, 7, 9])
        self.assertIsNone(cb.decode_coord_system(999))           # the native shadowed value


class TestFullCompare(unittest.TestCase):

    def test_findings(self):
        r = full(tlo=v9(z=50), g92=Z9)
        self.assertEqual(cb.full_compare(r, (0, 1, 2), 1, Z9, 0.0, Z9, v9(z=50)), {})
        f = cb.full_compare(r, (0, 1, 2), 1, Z9, 0.0, v9(z=10), v9(z=40))
        self.assertIn(G92, f)
        self.assertIn(TLO, f)
        self.assertIn(INDEX, cb.full_compare(r, (0, 1, 2), 2, Z9, 0.0, Z9, v9(z=50)))


def sim_l20(requested, cur, origin_a, row_s, rot, g92_a, g92_s_eff, tlo):
    """An independent step-by-step model of find_current_in_system and
    convert_setup L20 for the ACTIVE system (interp_find.cc:467–530,
    interp_convert.cc:4234–4369), then the new current point."""
    # find_current_in_system: cur + G92_a, rotate by applied R, + origin_a, − stored row, rotate by −stored R,
    # − stored G92 (enabled)
    c = [cur[i] + g92_a[i] for i in range(9)]
    c[0], c[1] = cb.interp_rotate(c[0], c[1], rot)
    c = [c[i] + origin_a[i] - row_s[i] for i in range(9)]
    c[0], c[1] = cb.interp_rotate(c[0], c[1], -rot)
    c = [c[i] - g92_s_eff[i] for i in range(9)]
    new = list(row_s[:9])
    # XY branch
    x = requested.get(0, c[0])
    y = requested.get(1, c[1])
    ox, oy = cb.interp_rotate(c[0], c[1], rot)
    xr, yr = cb.interp_rotate(x, y, rot)
    new[0] = ox + row_s[0] - xr
    new[1] = oy + row_s[1] - yr
    for i in range(2, 9):
        if i in requested:
            new[i] = c[i] + row_s[i] - requested[i]
    # the machine point (minus TLO) is unchanged; the new work point
    m = list(cur[i] + g92_a[i] for i in range(9))
    m[0], m[1] = cb.interp_rotate(m[0], m[1], rot)
    m = [m[i] + origin_a[i] for i in range(9)]
    w = [m[i] - new[i] for i in range(9)]
    w[0], w[1] = cb.interp_rotate(w[0], w[1], -rot)
    return tuple(w[i] - g92_a[i] for i in range(9))


class TestL20(unittest.TestCase):
    """v6 §1 (G37a–f), the closed form against a step-by-step model."""
    AX = (0, 1, 2)

    def test_closed_form_matches_the_step_model(self):
        rnd = random.Random(11)
        for _ in range(3000):
            rot = rnd.choice((0.0, 30.0, 90.0, -45.0, 359.0))
            cur = tuple(rnd.uniform(-100, 100) for _ in range(9))
            oa = tuple(rnd.uniform(-50, 50) for _ in range(9))
            rs = tuple(rnd.uniform(-50, 50) for _ in range(9))
            ga = tuple(rnd.uniform(-5, 5) for _ in range(9))
            gs = tuple(rnd.uniform(-5, 5) for _ in range(9))
            req = {i: rnd.uniform(-20, 20) for i in rnd.sample(range(3), rnd.randint(1, 3))}
            a = cb.l20_after(req, cur, oa, rs, ga, gs, rot)
            b = sim_l20(req, cur, oa, rs, rot, ga, gs, Z9)
            for i in range(9):
                self.assertAlmostEqual(a[i], b[i], delta=1e-9)

    def refusal(self, req, p=v9(x=10, y=20), oa=Z9, rs=Z9 + (0.0,), rot_a=0.0, ga=Z9, gs=Z9):
        return cb.touchoff_refusal(req, self.AX, p, oa, rot_a, rs, rs[9], ga, gs)

    def test_g37a_z_only_with_stored_x_difference(self):
        self.assertEqual(self.refusal({2: 0.0}, rs=v9(x=5) + (0.0,)), "Touch-off refused — would also change X")

    def test_g37b_x_only_with_stored_z_difference(self):
        self.assertEqual(self.refusal({0: 0.0}, rs=v9(z=5) + (0.0,)), "Touch-off refused — would also change Z")

    def test_g37c_coupled_plane(self):
        self.assertIsNone(self.refusal({0: 0.0, 1: 0.0}, rs=v9(x=5, y=7) + (0.0,)))       # needless otherwise
        self.assertEqual(self.refusal({0: 0.0}, rs=v9(y=7) + (0.0,)), "Touch-off refused — would also change Y")
        self.assertIsNone(self.refusal({0: 0.0}, rs=v9(x=5) + (0.0,)))                     # needless otherwise
        self.assertEqual(self.refusal({0: 0.0}, oa=v9(x=5), rs=Z9 + (30.0,), rot_a=30.0),
                         "Touch-off refused — would also change Y")

    def test_g37d_g92_on_requested_axes_only(self):
        self.assertIsNone(self.refusal({2: 0.0}, ga=v9(x=7)))
        self.assertEqual(self.refusal({2: 0.0}, ga=v9(z=7)), "Touch-off refused — G92 parameters differ from G92 "
                                                             "in effect")

    def test_g37e_rotation(self):
        self.assertEqual(self.refusal({2: 0.0}, rs=Z9 + (5.0,), rot_a=0.0),
                         "Touch-off refused — stored rotation not in effect")


class TestPublicationBinding(unittest.TestCase):
    """R511 / v4 §2.4 (G25)."""

    def test_reselection_of_a_changed_table(self):
        r = full(origin=Z9, rows={1: v9(x=5) + (0.0,), 2: Z9 + (0.0,)})
        patch = Z9 + (0.0,)
        self.assertIsNone(cb.publication_refusal(r, (0, 1, 2), 1, patch, Z9, v9(z=50), {}, 0.5e-6))
        why = cb.publication_refusal(r, (0, 1, 2), 1, patch, Z9, v9(z=50), {2: Z9 + (0.0,), 1: patch}, 0.5e-6)
        self.assertEqual(why, "publication built from another G54 table")


class TestBasisReason(unittest.TestCase):

    def test_reasons(self):
        lg = Ledger()
        lg.link(1)
        s = lg.snapshot()
        need = cb.need_start([1])
        self.assertEqual(cb.basis_reason(s, need, 1, cb.PATH_DETECTOR, cb.CAP_UNTRIED),
                         "Coordinates not confirmed — no full read here")
        self.assertEqual(cb.basis_reason(s, need, 1, cb.PATH_PYTHON, cb.CAP_UNAVAILABLE),
                         "Full coordinate read unavailable — restart LinuxCNC")
        self.assertEqual(cb.basis_reason(s, need, 1, cb.PATH_PYTHON, cb.CAP_ERROR),
                         "Full coordinate read failed — read again in Offsets")
        lg.adopt(full(), {}, s.rev)
        self.assertIsNone(cb.basis_reason(lg.snapshot(), need, 1, cb.PATH_PYTHON, cb.CAP_OK))
        for r in ("Coordinates not confirmed — no full read here", "Coordinate read unknown — restart LinuxCNC",
                  "Full coordinate read unavailable — restart LinuxCNC", "Full coordinate read failed — read again in Offsets", "Full coordinate read failed — no reply",
                  "Coordinate basis not confirmed"):
            self.assertLessEqual(len(r), 60)


class TestJobsAndCollector(unittest.TestCase):
    NONCE = "0123456789abcdef"

    def test_budgets(self):
        """G8 / v4 §5.3: every line ≤ 240 sent and worst-case printed."""
        refs = ["#<_coord_system>", "#5220"] + [f"#<_{a}>" for a in cb.AXES] + [f"#<_abs_{a}>" for a in "xyzabc"] \
            + ["#<_tool_offset>", "#<_metric>", "#<_metric_machine>"] + [f"#{5201 + 20 * n + i}" for n in range(1, 10)
                                                                          for i in range(10)]
        for line in cb.debug_lines(refs, self.NONCE):
            self.assertLessEqual(len(line), 240)
            n = len(line.split("%.6f", 1)[1].split()) - 1
            self.assertLessEqual(cb.HEADER_WIDTH + cb.DEBUG_VALUE_WIDTH * n + 3, 240)
        fields = ["origin_index"] + [f"origin_offset_{a}" for a in "xyz"] + ["rotation_xy", "tool_offset.tran.z",
                                                                             "current_x", "params[5220]"]
        for line in cb.python_lines(fields, self.NONCE):
            self.assertLessEqual(len(line), 240)
            self.assertNotIn("#<", line)        # no named built-in in the Python job

    def test_collector(self):
        c = cb.Collector(self.NONCE, 2, debug=True)
        self.assertFalse(c.feed("F5Xffffffffffffffff 1/2 1 END"))          # another read's
        self.assertTrue(c.feed(f"f5x{self.NONCE} 2/2 3.000000 4.000000 end"))  # case kept or not: collected
        self.assertFalse(c.complete())
        self.assertTrue(c.feed(f"F5X{self.NONCE} 1/2 1.000000 2.000000 END"))
        self.assertTrue(c.complete())
        self.assertEqual(c.values(), [1.0, 2.0, 3.0, 4.0])
        c.feed(f"F5X{self.NONCE} 1/2 1.0 END")                              # a duplicate part
        self.assertFalse(c.complete())

    def test_end_proves_completeness_only(self):
        c = cb.Collector(self.NONCE, 1, debug=True)
        self.assertTrue(c.feed(f"F5X{self.NONCE} 1/1 1.000000 2.0"))       # this read's, cut off (v3 G6)
        self.assertEqual(c.failure, "reply unreadable")
        self.assertFalse(c.complete())
        c = cb.Collector(self.NONCE, 1, debug=True)
        c.feed(f"F5X{self.NONCE} 1/1 1000000000.000000 END")                # out of range despite END (G28)
        self.assertEqual(c.failure, "reply unreadable")


class TestCovers(unittest.TestCase):
    """A need-restricted read confirms what it READ (advisor on stage 1):
    a row it did not read stays open; `quiet` says nothing was booked since."""

    def test_unread_row_stays_open(self):
        lg = Ledger()
        lg.link(1)
        self.assertTrue(lg.adopt(full(rows={1: Z9 + (0.0,)}), {}, lg.snapshot().rev))
        s = lg.snapshot()
        self.assertEqual(cb.classify(s, cb.need_start([1]), 1), CONFIRMED)
        self.assertEqual(cb.classify(s, cb.need_start([1, 2]), 1), UNCONFIRMED)   # G55 never read
        self.assertTrue(s.quiet)
        lg.book(frozenset({TOOLTABLE}))
        self.assertFalse(lg.snapshot().quiet)

    def test_a_later_read_keeps_an_earlier_rows_confirmation(self):
        lg = Ledger()
        lg.link(1)
        lg.adopt(full(rows={2: Z9 + (0.0,)}), {}, lg.snapshot().rev)
        lg.adopt(full(rows={1: Z9 + (0.0,)}), {}, lg.snapshot().rev)
        s = lg.snapshot()
        self.assertEqual(cb.classify(s, cb.need_start([1, 2]), 1), CONFIRMED)
        self.assertEqual(set(s.values.rows), {1, 2})
        lg.book(frozenset({cb.row(2)}))
        lg.adopt(full(rows={1: Z9 + (0.0,)}), {}, lg.snapshot().rev)
        self.assertNotIn(2, lg.snapshot().values.rows)             # re-opened: not carried

    def test_unproven_rotation_leaves_origin_open(self):
        lg = Ledger()
        lg.link(1)
        cov = cb.read_covers(full()) - {ORIGIN, G92, TLO}
        lg.adopt(full(), {}, lg.snapshot().rev, covers=cov, unproven="Rotation outside the checked range")
        s = lg.snapshot()
        self.assertEqual(cb.classify(s, cb.need_display(), 1), UNCONFIRMED)
        self.assertEqual(cb.basis_reason(s, cb.need_display(), 1, cb.PATH_PYTHON, cb.CAP_OK),
                         "Rotation outside the checked range")
        self.assertEqual(cb.classify(s, {INDEX}, 1), CONFIRMED)


def _stat(**kw):
    base = dict(index=1, position=v9(x=10, y=20, z=50), g5x=Z9, rotation=0.0, g92=Z9, tlo=v9(z=50), eoffset=Z9,
                machine_unit_mm=1.0)
    base.update(kw)
    return cb.StatSide(**base)


def _py_vals(job, **over):
    """A Python reply for `job`: G54 at 0, TLO Z50, machine (10, 20, 50)."""
    d = {"origin_index": 1, "length_units": 2, "rotation_xy": 0.0, "params[5220]": 1.0, "params[5210]": 0.0}
    for i in job.axes:
        d[cb._PY_ORIGIN[i]] = 0.0
        d[cb._PY_G92[i]] = 0.0
        d[cb._PY_TLO[i]] = 50.0 if i == 2 else 0.0
        d[cb._PY_CURRENT[i]] = (10.0, 20.0, 0.0)[i] if i < 3 else 0.0
        d[f"params[{5211 + i}]"] = 0.0
        for n in job.rows:
            d[f"params[{cb.row_base(n) + 1 + i}]"] = 0.0
    for n in job.rows:
        d[f"params[{cb.row_base(n) + 10}]"] = 0.0
    d.update(over)
    return d


class TestReadJobs(unittest.TestCase):
    NONCE = "00112233aabbccdd"

    def test_python_job_shape(self):
        job = cb.python_read_job((0, 1, 2), (1,), self.NONCE)
        self.assertTrue(job.full)
        for line in job.lines:
            self.assertTrue(line.startswith(";py,import emccanon;emccanon.MESSAGE('F5X" + self.NONCE))
            self.assertLessEqual(len(line), cb.LINE_BOUND)
            self.assertNotIn("#<", line)                        # no named built-in (MF61)
            # a parameter only by its NUMBER: a name (`params['_x']`) can be shadowed (native 999, MF55)
            import re
            self.assertEqual(re.findall(r"params\[(?!\d+\])", line), [])
        flat = [f for g in job.fields for f in g]
        self.assertIn("tool_offset.tran.z", flat)
        self.assertIn("params[5221]", flat)
        self.assertIn("params[5230]", flat)                     # G54 R
        self.assertIn("%d", job.lines[0])                       # origin_index / length_units as integers

    def test_job_is_identity_not_text(self):
        """G5 / MF35: a client MDI byte-identical to a read line is not the job."""
        job = cb.python_read_job((0, 1, 2), (1,), self.NONCE)
        twin = cb.python_read_job((0, 1, 2), (1,), self.NONCE)
        self.assertTrue(job.owns("mdi", (job.lines[0],)))
        self.assertIsNot(job, twin)
        self.assertNotEqual(job, twin)
        self.assertEqual(cb.mdi_effect(job.lines[0]), ALL)      # the same text by the scan: ALL

    def test_debug_job_shape(self):
        job = cb.debug_read_job((0, 1, 2), (1,), self.NONCE)
        self.assertFalse(job.full)
        flat = [f for g in job.fields for f in g]
        self.assertEqual(flat[0], "#<_coord_system>")
        for line in job.lines:
            self.assertLessEqual(len(line), cb.LINE_BOUND)

    def test_full_read_healthy_confirms(self):
        job = cb.python_read_job((0, 1, 2), (1,), self.NONCE)
        r = cb.evaluate_full(job, _py_vals(job), _stat(), 1, "r1", 1.0)
        self.assertIsNone(r.failure)
        self.assertEqual(dict(r.findings), {})
        self.assertIn(ORIGIN, r.covers)
        self.assertIn(cb.row(1), r.covers)

    def test_full_read_finds_the_native_stale_row(self):
        """NR-src pass 2: interpreter G54 X5 R5, STAT G54 X0 R0 — equal codes."""
        job = cb.python_read_job((0, 1, 2), (1,), self.NONCE)
        # the interpreter's own point for machine (10, 20): rotate back by 5 deg around its X5 origin
        cx, cy = cb.canon_rotate(10.0 - 5.0, 20.0, -5.0)
        vals = _py_vals(job, origin_offset_x=5.0, rotation_xy=5.0, current_x=cx, current_y=cy)
        r = cb.evaluate_full(job, vals, _stat(), 1, "r1", 1.0)
        self.assertIsNone(r.failure)
        self.assertIn(ORIGIN, r.findings)

    def test_full_read_self_check_is_a_condition(self):
        """v4 §2.2 / MF62: a point the applied components do not rebuild fails the read."""
        job = cb.python_read_job((0, 1, 2), (1,), self.NONCE)
        r = cb.evaluate_full(job, _py_vals(job, current_x=11.0), _stat(), 1, "r1", 1.0)
        self.assertEqual(r.failure, "reply unreadable")

    def test_full_read_in_inches(self):
        """G20 on a mm machine: the Python fields are program units (NR-src: 1.968504 in for 50 mm)."""
        job = cb.python_read_job((0, 1, 2), (1,), self.NONCE)
        vals = _py_vals(job, length_units=1, **{"tool_offset.tran.z": 50.0 / 25.4, "current_x": 10.0 / 25.4,
                                                 "current_y": 20.0 / 25.4})
        r = cb.evaluate_full(job, vals, _stat(), 1, "r1", 1.0)
        self.assertIsNone(r.failure)
        self.assertEqual(dict(r.findings), {})

    def test_full_read_outside_the_angle_domain_is_unproven(self):
        """v6 §4.2 / R513: R100000 — UNPROVEN, never INCONSISTENT nor unreadable."""
        job = cb.python_read_job((0, 1, 2), (1,), self.NONCE)
        vals = _py_vals(job, rotation_xy=100000.0)
        r = cb.evaluate_full(job, vals, _stat(rotation=100000.0), 1, "r1", 1.0)
        self.assertIsNone(r.failure)
        self.assertEqual(r.unproven, "Rotation outside the checked range")
        self.assertNotIn(ORIGIN, r.covers)
        self.assertNotIn(ORIGIN, r.findings)

    def test_detector_finds_the_stale_tlo(self):
        """NR-src pass 2: interpreter G49, STAT TLO 50 — the flag finding."""
        job = cb.debug_read_job((0, 1, 2), (1,), self.NONCE)
        vals = {f: 0.0 for g in job.fields for f in g}
        vals.update({"#<_coord_system>": 540.0, "#<_metric>": 1.0, "#<_metric_machine>": 1.0,
                     "#<_tool_offset>": 0.0, "#<_x>": 10.0, "#<_y>": 20.0, "#<_z>": 50.0,
                     "#<_abs_x>": 10.0, "#<_abs_y>": 20.0, "#<_abs_z>": 50.0})
        r = cb.evaluate_detector(job, vals, _stat(), 1, "d1", 1.0)
        self.assertIsNone(r.failure)
        self.assertEqual(r.findings[TLO], "Tool length: interpreter none · status applied")
        self.assertIn(ORIGIN, r.findings)                       # Z deviates by 50 as well
        self.assertFalse(r.point_agrees)

    def test_detector_agreement_confirms_nothing(self):
        job = cb.debug_read_job((0, 1, 2), (1,), self.NONCE)
        vals = {f: 0.0 for g in job.fields for f in g}
        vals.update({"#<_coord_system>": 540.0, "#<_metric>": 1.0, "#<_metric_machine>": 1.0,
                     "#<_tool_offset>": 1.0, "#<_x>": 10.0, "#<_y>": 20.0, "#<_z>": 0.0,
                     "#<_abs_x>": 10.0, "#<_abs_y>": 20.0, "#<_abs_z>": 50.0})
        r = cb.evaluate_detector(job, vals, _stat(), 1, "d1", 1.0)
        self.assertTrue(r.point_agrees)
        self.assertEqual(r.covers, NOTHING)


if __name__ == "__main__":
    unittest.main()


class TestOwnParamWrites(unittest.TestCase):
    """F1 of the joint natives (after R523): a parameter write the GATEWAY
    constructed books NONE only when every parsed target is on the exact
    list (its provenance stamp rows, the WebUI var numbers #3000–#3999);
    anything else is ALL. A user's MDI never comes here (mdi_effect: any #
    is ALL)."""

    def test_the_stamp_rows_and_the_var_numbers_book_none(self):
        for text in ("#5231=1.000000",
                     "#5232=0.000000 #5233=-30.000000 #5234=7.000000 #5235=3.000000 #5236=0.000000 #5231=1.000000",
                     "#5391=0.000000 #5396=1.000000",              # G59.3's stamp
                     "#3116=0.000000",
                     "#3004=12.500000 #3999=-1.000000 #3000=0.000000"):
            with self.subTest(text=text):
                self.assertEqual(cb.own_param_write_effect(text), NOTHING)

    def test_one_target_outside_the_list_is_all(self):
        for text in ("#5231=1.000000 #5221=7.000000",               # a stamp row + a coordinate row
                     "#3116=0.000000 #5220=2.000000",               # + the selected system
                     "#5237=1.000000",                              # the gap's slot past the stamp
                     "#5230=0.000000", "#5399=1.000000", "#5211=1.000000",
                     "#2999=1.000000", "#4000=1.000000", "#5181=1.000000"):
            with self.subTest(text=text):
                self.assertEqual(cb.own_param_write_effect(text), ALL)

    def test_anything_but_the_own_spelling_is_all(self):
        for text in ("", " ", "#3116=0.000000  #3117=1.000000", "#3116=0", "#3116=[1]", "#3116=#5221",
                     "#3116 = 0.000000", "#3116=0.000000 G55", "G10 L2 P1 X0", "(DEBUG,#3116) #3116=0.000000",
                     "#<x>=1.000000", "#3116=1e3", "#3116=nan", " #3116=0.000000"):
            with self.subTest(text=text):
                self.assertEqual(cb.own_param_write_effect(text), ALL)

    def test_a_row_and_its_record_in_one_block(self):
        """3b-2 D: the G10's effect, plus nothing for the stamp rows behind
        it; anything else behind it, or another G10 in front: ALL."""
        g10, tail = "G10 L2 P1 X1.000000 Y2.000000", " #5231=1.000000 #5232=-1.000000"
        self.assertEqual(cb.own_row_write_effect(g10 + tail, g10), cb.mdi_effect(g10))
        self.assertNotEqual(cb.mdi_effect(g10), ALL)
        for text, own in ((g10 + tail, ""), (g10 + tail, "G10 L2 P1 X1.000000"), (g10, g10), (g10 + tail + " G55", g10),
                          (g10 + " #5221=1.000000", g10), (g10 + tail[1:], g10),
                          (g10.replace("P1", "P2") + tail, g10), ("G55 " + g10 + tail, g10)):
            with self.subTest(text=text, own=own):
                self.assertEqual(cb.own_row_write_effect(text, own), ALL)

    def test_the_list_holds_no_parameter_the_interpreter_uses(self):
        # rows: #5201+20n … #5210+20n (n = 1..9); G92 #5210–#5219; #5220; M66 #5399
        used = {5201 + 20 * n + k for n in range(1, 10) for k in range(10)} | set(range(5210, 5221)) | {5399}
        self.assertFalse(cb.PROV_STAMP_PARAMS & used)
        self.assertEqual(len(cb.PROV_STAMP_PARAMS), 54)

    def test_a_user_mdi_with_the_same_text_stays_all(self):
        self.assertEqual(cb.mdi_effect("#3116=0.000000"), ALL)
        self.assertEqual(cb.mdi_effect("#5231=1.000000"), ALL)


class TestPluginUninitCut(unittest.TestCase):
    """The NR runs 20261129T150413 (broken TOPLEVEL) / T150605 (missing):
    LinuxCNC cuts the init failure at 254 characters behind the job's own
    long line — still a known init failure (`unavailable`, v5:93)."""

    LINE = ";py,import emccanon;emccanon.MESSAGE('F5X29f6bc5e2d51818f 1/4 %d %d %r %r %r %r %r END'%(" \
           "this.origin_index,this.length_units,this.rotation_xy,this.origin_offset_x,this.origin_offset_y," \
           "this.origin_offset_z,this.axis_offset_x))"

    def cut(self, rest):
        return (f"py_execute({self.LINE[4:]})" + rest)[:cb.TEXT_CAP]

    def test_the_native_cut_text_is_an_init_failure(self):
        t = self.cut(": Python plugin not initialized")
        self.assertEqual(len(t), cb.TEXT_CAP)
        self.assertNotIn(cb.PLUGIN_UNINIT_TEXT, t, "the reason is cut")
        self.assertTrue(cb.plugin_uninit(t, [self.LINE]))
        self.assertEqual(cb.job_outcome(True, False, [t], [self.LINE]), cb.OUT_PLUGIN_UNINIT)
        self.assertEqual(cb.next_capability(cb.CAP_UNTRIED, cb.OUT_PLUGIN_UNINIT), cb.CAP_UNAVAILABLE)

    def test_a_traceback_or_another_cut_stays_an_error(self):
        for t in (self.cut(":\nTraceback (most recent call last):"),     # the job raised
                  self.cut(""),                                          # cut before the reason
                  ("py_execute(" + self.LINE[4:] + ")")[:cb.TEXT_CAP - 1] + ": P",   # not at the cap
                  ("py_execute(import other)" + ": Python plugin not initialized")[:30]):
            with self.subTest(t=t[-30:]):
                self.assertFalse(cb.plugin_uninit(t, [self.LINE]))
                self.assertEqual(cb.job_outcome(True, False, [t], [self.LINE]), cb.OUT_JOB_ERROR)

    def test_another_lines_echo_is_no_evidence(self):
        other = self.LINE.replace("F5X29f6bc5e2d51818f", "F5Xffffffffffffffff")
        self.assertFalse(cb.plugin_uninit(self.cut(": Python plugin not initialized"), [other]))

    def test_the_full_text_stays_known(self):
        self.assertTrue(cb.plugin_uninit("py_execute(x): Python plugin not initialized", []))
