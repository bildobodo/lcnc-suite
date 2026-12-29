"""Unit tests for gateway_util and optional real-rs274 canon checks.

Written as unittest.TestCase so they also run without pytest via
``python3 -m unittest test_gateway_util`` and are also discovered by pytest
(``pytest test_gateway_util.py``). Vectorized checks require NumPy; tests
against the real canon skip when the LinuxCNC rs274 package is unavailable.
"""

import math
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import gateway_util
from gateway_util import (
    inflight_doomed_reason, rotary_hold_update, rotary_hold_settled,
    joint_window_sides,
    sanitize_filename,
    validate_extension,
    validate_path_within,
    origin_allowed,
    token_ok,
    finite_float,
    finite_int,
    evaluate_trip_latch,
    FILE_UNREAD, LoadedProgram, LOAD_ANSWER_CAP_S, LOAD_WINDOW_S, read_load_record, write_load_record,
)


class TestCoordinateStateContradiction(unittest.TestCase):
    """ONE controller snapshot against its OWN modal codes at a start from
    idle (start message, Step 0 P1–P3; Codex R507): STAT.gcodes is the
    interpreter's state at idle, g5x_index / tool_offset the last EXECUTED
    messages. A contradiction, not its direction; unread never matches."""
    # STAT.gcodes as the binding gives it (17 groups, ×10): G54, G49
    STAT = (0, 10, -1, 170, 400, 210, 900, 940, 540, 490, 980, 640, -1, 970, 911, 80, -1)
    Z0 = (0.0,) * 9
    Z50 = (0.0, 0.0, 50.0) + (0.0,) * 6
    f = staticmethod(gateway_util.coordinate_state_contradiction)
    BAD, UNREAD = gateway_util.COORD_INCONSISTENT, gateway_util.COORD_UNREAD

    def codes(self, g5x=540, tlo=490):
        c = list(self.STAT)
        c[8], c[9] = g5x, tlo
        return tuple(c)

    def test_the_explicit_map(self):
        self.assertEqual(gateway_util.G5X_CODE_BY_INDEX,
                         {1: 540, 2: 550, 3: 560, 4: 570, 5: 580, 6: 590, 7: 591, 8: 592, 9: 593})

    def test_a_the_p2_state_is_a_contradiction(self):
        # VM P2: #5220 1, gcodes 540, g5x_index 2 — the machine ran G54
        self.assertEqual(self.f(self.codes(540), 2, self.Z0), self.BAD)
        self.assertEqual(self.f(self.codes(550), 1, self.Z0), self.BAD, "the other direction: the same why")

    def test_every_fixture_in_step_and_out(self):
        for i, code in gateway_util.G5X_CODE_BY_INDEX.items():
            with self.subTest(index=i):
                self.assertIsNone(self.f(self.codes(code), i, self.Z0))
                self.assertEqual(self.f(self.codes(540 if code != 540 else 550), i, self.Z0), self.BAD)

    def test_the_tool_offset_against_the_full_vector(self):
        # VM P3: the G49 read ahead, the status keeping H1's 50
        self.assertEqual(self.f(self.codes(540, 490), 1, self.Z50), self.BAD)
        # not Z alone: an offset in X or in W under G49 is applied too
        for i in range(9):
            v = [0.0] * 9
            v[i] = 0.5
            with self.subTest(component=i):
                self.assertEqual(self.f(self.codes(540, 490), 1, tuple(v)), self.BAD)
                self.assertIsNone(self.f(self.codes(540, 430), 1, tuple(v)))
        # the named rule: |v| > TLO_ZERO_TOL counts, at the tolerance it does not
        tol = gateway_util.TLO_ZERO_TOL
        self.assertIsNone(self.f(self.codes(540, 490), 1, (0.0, 0.0, tol) + (0.0,) * 6))
        self.assertEqual(self.f(self.codes(540, 490), 1, (0.0, 0.0, 2 * tol) + (0.0,) * 6), self.BAD)
        # a G43 code with nothing applied: the interpreter's offset is non-zero
        for g43 in (430, 431, 432):
            self.assertEqual(self.f(self.codes(540, g43), 1, self.Z0), self.BAD)
        self.assertIsNone(self.f(self.codes(540, 490), 1, self.Z0))

    def test_c_no_contradiction_is_no_confirmation(self):
        # named, never claimed: a G43 code confirms no offset VALUE (H1 → H2
        # read ahead, both G43); an equal fixture code no row's values,
        # rotation or G92 — the unconfirmed-basis source's work (Codex R507)
        self.assertIsNone(self.f(self.codes(540, 430), 1, (0.0, 0.0, 12.0) + (0.0,) * 6))

    def test_by_position_never_by_membership(self):
        # [0] is the sequence (line) number: line 540 / 490 / 430 is no code
        for line in (540, 550, 490, 430, 593):
            c = list(self.codes(540, 490))
            c[0] = line
            with self.subTest(line=line):
                self.assertIsNone(self.f(tuple(c), 1, self.Z0))
        c = list(self.codes(540, 490))
        c[2] = 530          # G53 in the non-modal group: no fixture code
        self.assertIsNone(self.f(tuple(c), 1, self.Z0))

    def test_missing_ambiguous_or_unreadable_never_matches(self):
        z = self.Z0
        short = (0, 10, 170, 490, 540)
        not_a_code = list(self.codes()); not_a_code[8] = 170
        no_tlo = list(self.codes()); no_tlo[9] = -1
        for gcodes, idx, tlo in ((None, 1, z), ((), 1, z), (short, 1, z), (self.codes() + (0,), 1, z),
                                 (tuple(not_a_code), 1, z), (tuple(no_tlo), 1, z), (("x",), 1, z),
                                 (self.codes(), None, z), (self.codes(), 0, z), (self.codes(), 10, z),
                                 (self.codes(), "a", z), (self.codes(), 1, None), (self.codes(), 1, (0.0,) * 3),
                                 (self.codes(), 1, (math.nan,) * 9), (self.codes(), 1, ("x",) * 9)):
            with self.subTest(gcodes=gcodes, idx=idx, tlo=tlo):
                self.assertEqual(self.f(gcodes, idx, tlo), self.UNREAD)


class TestPathContainment(unittest.TestCase):
    """Uses a real temp tree + real symlinks so realpath behaviour (issue #20)
    is exercised deterministically rather than depending on the host FS."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "ncfiles")
        self.outside = os.path.join(self.tmp, "secret")
        os.makedirs(os.path.join(self.root, "sub"))
        os.makedirs(self.outside)
        with open(os.path.join(self.outside, "passwd"), "w") as f:
            f.write("x")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_within(self):
        self.assertTrue(validate_path_within(os.path.join(self.root, "sub", "f.ngc"), self.root))

    def test_equal_root(self):
        self.assertTrue(validate_path_within(self.root, self.root))

    def test_outside(self):
        self.assertFalse(validate_path_within(os.path.join(self.outside, "passwd"), self.root))

    def test_dotdot_traversal_normalized_out(self):
        self.assertFalse(validate_path_within(os.path.join(self.root, "..", "secret"), self.root))

    def test_sibling_prefix_not_confused(self):
        # ncfiles2 must NOT count as inside ncfiles (the +os.sep guard).
        sibling = self.root + "2"
        os.makedirs(sibling)
        self.assertFalse(validate_path_within(os.path.join(sibling, "f.ngc"), self.root))

    def test_symlink_inside_root_escaping_is_rejected(self):
        # The #20 fix: a symlink inside the root pointing OUTSIDE resolves out.
        link = os.path.join(self.root, "escape")
        os.symlink(self.outside, link)
        self.assertFalse(validate_path_within(os.path.join(link, "passwd"), self.root))

    def test_symlinked_root_still_allowed(self):
        # A symlinked NC-files root must keep working: resolving the root too
        # means a real file under it still validates.
        linked_root = os.path.join(self.tmp, "ncfiles_link")
        os.symlink(self.root, linked_root)
        self.assertTrue(validate_path_within(os.path.join(linked_root, "sub", "f.ngc"), linked_root))


class TestFilename(unittest.TestCase):
    def test_strips_directory(self):
        self.assertEqual(sanitize_filename("../../etc/passwd"), "passwd")

    def test_strips_leading_dots(self):
        self.assertEqual(sanitize_filename(".hidden"), "hidden")

    def test_empty_becomes_default(self):
        self.assertEqual(sanitize_filename(""), "uploaded.ngc")

    def test_strips_nul(self):
        self.assertEqual(sanitize_filename("with\x00null.ngc"), "withnull.ngc")

    def test_extension_allowed(self):
        self.assertTrue(validate_extension("part.ngc"))
        self.assertTrue(validate_extension("PART.NGC"))

    def test_extension_rejected(self):
        self.assertFalse(validate_extension("evil.exe"))


class TestToken(unittest.TestCase):
    def test_no_config_disables_auth(self):
        self.assertTrue(token_ok(None, ""))
        self.assertTrue(token_ok("whatever", ""))

    def test_match(self):
        self.assertTrue(token_ok("s3cret", "s3cret"))

    def test_mismatch(self):
        self.assertFalse(token_ok("wrong", "s3cret"))

    def test_missing_when_required(self):
        self.assertFalse(token_ok(None, "s3cret"))
        self.assertFalse(token_ok("", "s3cret"))


class TestOrigin(unittest.TestCase):
    def test_same_host_allowed(self):
        self.assertTrue(origin_allowed("http://machine:8000", "machine:8000"))

    def test_same_host_case_insensitive(self):
        self.assertTrue(origin_allowed("http://Machine:8000", "machine:8000"))

    def test_cross_origin_rejected(self):
        self.assertFalse(origin_allowed("http://evil.com", "machine:8000"))

    def test_missing_origin_allowed(self):
        # Non-browser client (browsers always send Origin); token gates these.
        self.assertTrue(origin_allowed(None, "machine:8000"))

    def test_explicit_allowlist_adds(self):
        self.assertTrue(origin_allowed("http://other:9000", "machine:8000", {"http://other:9000"}))

    def test_explicit_allowlist_does_not_break_same_host(self):
        self.assertTrue(origin_allowed("http://machine:8000", "machine:8000", {"http://other:9000"}))

    def test_dev_extra_origin(self):
        self.assertTrue(origin_allowed("http://localhost:5173", "127.0.0.1:8000", set(), {"http://localhost:5173"}))


class TestFiniteFloat(unittest.TestCase):
    def test_parses_number(self):
        self.assertEqual(finite_float("1.5"), 1.5)

    def test_uses_default_for_none(self):
        self.assertEqual(finite_float(None, 2.0), 2.0)

    def test_rejects_overflow_literal(self):
        with self.assertRaises(ValueError):
            finite_float("1e999")  # parses to inf

    def test_rejects_nan(self):
        with self.assertRaises(ValueError):
            finite_float(math.nan)

    def test_rejects_inf_string(self):
        with self.assertRaises(ValueError):
            finite_float("inf")

    def test_rejects_garbage(self):
        with self.assertRaises((ValueError, TypeError)):
            finite_float("abc")

    def test_range_below_lo_rejected(self):
        with self.assertRaises(ValueError):
            finite_float(-0.1, lo=0)

    def test_range_above_hi_rejected(self):
        with self.assertRaises(ValueError):
            finite_float(2.5, hi=2.0)

    def test_within_range_ok(self):
        self.assertEqual(finite_float(1.5, lo=0, hi=2), 1.5)


class TestFiniteInt(unittest.TestCase):
    def test_parses_int_str_float(self):
        self.assertEqual(finite_int(5), 5)
        self.assertEqual(finite_int("5"), 5)
        self.assertEqual(finite_int(5.0), 5)

    def test_truncates_toward_zero(self):
        self.assertEqual(finite_int(2.9), 2)
        self.assertEqual(finite_int(-2.9), -2)

    def test_missing_without_default_rejected(self):
        # None with no explicit default is a missing required field, NOT 0 —
        # so an absent axis/joint can't silently become index 0.
        with self.assertRaises(ValueError):
            finite_int(None)

    def test_missing_uses_explicit_default(self):
        self.assertEqual(finite_int(None, -1), -1)

    def test_rejects_inf_via_json_overflow(self):
        # json.loads("1e999") -> inf; int(inf) would raise OverflowError, which
        # the dispatch boundary does not catch. finite_int turns it into a
        # ValueError the boundary DOES catch.
        with self.assertRaises(ValueError):
            finite_int(float("inf"))

    def test_rejects_nan(self):
        with self.assertRaises(ValueError):
            finite_int(math.nan)

    def test_rejects_garbage(self):
        with self.assertRaises((ValueError, TypeError)):
            finite_int("abc")

    def test_lo_rejects_negative(self):
        with self.assertRaises(ValueError):
            finite_int(-1, lo=0)

    def test_hi_rejects_above(self):
        with self.assertRaises(ValueError):
            finite_int(9, hi=8)

    def test_within_range_ok(self):
        self.assertEqual(finite_int(0, lo=0), 0)
        self.assertEqual(finite_int(8, lo=0, hi=8), 8)


class TestAtomicWriteFsync(unittest.TestCase):
    """atomic_write_bytes durable-publish path (B1)."""

    def setUp(self):
        from gateway_util import atomic_write_bytes
        self.atomic_write_bytes = atomic_write_bytes
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_fsync_writes_correct_content(self):
        p = os.path.join(self.tmp, "out.txt")
        self.atomic_write_bytes(p, b"hello-durable", fsync=True)
        with open(p, "rb") as f:
            self.assertEqual(f.read(), b"hello-durable")

    def test_no_tmp_leftover(self):
        p = os.path.join(self.tmp, "out.txt")
        self.atomic_write_bytes(p, b"x", fsync=True)
        self.assertEqual([n for n in os.listdir(self.tmp) if n.endswith(".tmp")], [])


class TestEvaluateTripLatch(unittest.TestCase):
    """The HAL-latch banner state machine (issue #34). The gateway reads the
    servo-thread estop_latch level (webui-hb-latch.fault-out); this pure helper
    decides when that level becomes an operator banner."""

    def _run(self, levels, last=None, baseline=False):
        """Feed a sequence of fault-out levels; return list of per-step results
        with carried state, mimicking the poller loop."""
        steps = []
        for lvl in levels:
            r = evaluate_trip_latch(lvl, last, baseline)
            last, baseline = r["last_latched"], r["baseline_seen"]
            steps.append(r)
        return steps

    def test_no_reader_snapshot_makes_no_decision(self):
        r = evaluate_trip_latch(None, None, False)
        self.assertFalse(r["tripped"])
        self.assertFalse(r["faulted_on_connect"])
        self.assertIsNone(r["last_latched"])
        self.assertFalse(r["baseline_seen"])

    def test_boot_faulted_does_not_banner(self):
        # Latch boots faulted (LinuxCNC starts in ESTOP): first-sight TRUE is
        # ambiguous → audit, never banner.
        r = evaluate_trip_latch(True, None, False)
        self.assertFalse(r["tripped"])
        self.assertTrue(r["faulted_on_connect"])
        self.assertTrue(r["last_latched"])

    def test_clean_baseline_then_trip_banners(self):
        # FALSE (operator cleared estop → baseline) → TRUE (a real trip).
        steps = self._run([False, True])
        self.assertTrue(steps[0]["baseline_seen"])
        self.assertFalse(steps[0]["tripped"])
        self.assertTrue(steps[1]["tripped"])

    def test_sustained_latch_banners_only_once(self):
        steps = self._run([False, True, True, True])
        self.assertEqual([s["tripped"] for s in steps], [False, True, False, False])

    def test_frozen_poller_sees_sticky_true_after_baseline(self):
        # Baseline seen, then the poller misses the FALSE→TRUE moment and only
        # resumes to find the sticky level already TRUE — still a trip.
        steps = self._run([False, True])  # last observed False, baseline True
        self.assertTrue(steps[-1]["tripped"])

    def test_ack_then_reset_then_retrip(self):
        # baseline → trip (banner) → still latched (no re-banner, models the
        # post-ack ticks) → reset clears (FALSE) → trips again on next TRUE.
        steps = self._run([False, True, True, False, True])
        self.assertEqual([s["tripped"] for s in steps], [False, True, False, False, True])

    def test_faulted_on_connect_then_clear_then_trip(self):
        # Connect while latched (no banner) → operator resets (FALSE baseline)
        # → genuine later trip banners.
        steps = self._run([True, False, True])
        self.assertTrue(steps[0]["faulted_on_connect"])
        self.assertFalse(steps[0]["tripped"])
        self.assertTrue(steps[2]["tripped"])


class TestLoadedProgram(unittest.TestCase):
    """The loaded program vs the interpreter's open file (STAT.file flips to
    subroutines while they run, and stays on one after an MDI error with no
    program loaded). Codex R15 B2: a new file needs a LOAD CONTEXT; the
    guard list — MDI success/error/abort with and without a program, sub in
    a search path and in the program folder, a load from a shared folder,
    unload, reload, a gateway restart during and after an MDI call,
    canonical paths. Codex R16 XZ-08: the first sight after a gateway
    restart has no load context either — only the gateway's own LOAD
    RECORD for this LinuxCNC instance proves a program; without it the
    interpreter's open file is UNCONFIRMED, never loaded (no directory
    hint: PROGRAM_PREFIX is no proof of a file's role)."""

    MAIN = "/nc/main.ngc"
    OTHER = "/nc/other.ngc"
    SUB = "/suite/subroutines/tool_touch_off.ngc"
    NC_SUB = "/nc/subs/probe_x.ngc"          # a subroutine inside the program folder

    def run_steps(self, prog, steps, t0=0.0):
        """steps: (raw, idle) or callables acting on prog; returns events."""
        events, now = [], t0
        for step in steps:
            if callable(step):
                step(prog, now)
                continue
            raw, idle = step
            now += 0.033
            events += prog.update(raw, idle, now)
        return events

    def seeded(self, loaded=None):
        """A gateway whose own record says `loaded` (None: nothing)."""
        prog = LoadedProgram()
        prog.restore(loaded)
        prog.update(loaded, True, 0.0)   # first sight
        self.assertTrue(prog.seen)
        self.assertEqual((prog.loaded, prog.unconfirmed), (loaded, None))
        return prog

    @staticmethod
    def load(path, answer=True):
        """A load's open and what came of it (None: no answer)."""
        def step(prog, now):
            prog.request_load(path, now)
            prog.open_answered(None, answer, now)
        return step

    def test_mdi_success_error_abort_never_adopt_the_sub(self):
        # Error: the sub STAYS at idle (the live bug). Success / abort: it
        # returns. With or without a program, the loaded program holds.
        for loaded in (None, self.MAIN):
            for end_raw in (self.SUB, loaded):
                with self.subTest(loaded=loaded, end=end_raw):
                    prog = self.seeded(loaded)
                    events = self.run_steps(prog, [(self.SUB, False), (self.SUB, False),
                                                   (end_raw, True), (end_raw, True), (end_raw, True)])
                    self.assertEqual(prog.loaded, loaded)
                    self.assertIsNone(prog.unconfirmed, "a sub left open is no candidate program")
                    flips = [e for e in events if e[0] == "status.file_flip_ignored"]
                    self.assertEqual(len(flips), 1, "traced once, not per tick")

    def test_a_sub_in_the_program_folder_holds_too(self):
        # No path rule after the first sight: the same sequence with the sub
        # under PROGRAM_PREFIX (the interpreter searches there first).
        prog = self.seeded(None)
        self.run_steps(prog, [(self.NC_SUB, False), (self.NC_SUB, True), (self.NC_SUB, True)])
        self.assertIsNone(prog.loaded)

    def test_an_explicit_load_adopts_even_from_a_shared_subroutine_folder(self):
        prog = self.seeded(self.MAIN)
        self.run_steps(prog, [self.load(self.NC_SUB), (self.MAIN, True), (self.NC_SUB, True)])
        self.assertEqual(prog.loaded, self.NC_SUB, "the load context beats any path hint")

    def test_the_load_matches_canonical_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real"; real.mkdir()
            prog_file = real / "p.ngc"; prog_file.write_text("M2\n")
            link = Path(tmp) / "link"; link.symlink_to(real, target_is_directory=True)
            prog = self.seeded(None)
            self.run_steps(prog, [self.load(str(link / "x" / ".." / "p.ngc")), (str(prog_file), True)])
            self.assertEqual(prog.loaded, str(prog_file))

    def test_a_load_never_observed_leaves_the_program_unconfirmed(self):
        # The window ran out: the late file is no load context (a later flip
        # is never adopted) — and MAIN is no proof either: after a refused
        # open STAT.file still names it while the interpreter may have closed
        # it (Codex R18 XZ-08; the old rule kept MAIN).
        prog = self.seeded(self.MAIN)
        events = self.run_steps(prog, [self.load(self.OTHER), (self.MAIN, True)])
        steps = [(self.MAIN, True)] * int(LOAD_WINDOW_S / 0.033 + 2)
        events += self.run_steps(prog, steps, t0=0.1)
        self.assertEqual((prog.loaded, prog.unconfirmed), (None, self.MAIN))
        self.assertTrue(prog.change_pending, "no settled record meanwhile")
        self.assertIn("status.load_not_observed", [e[0] for e in events])
        self.run_steps(prog, [(self.OTHER, True)], t0=10.0)
        self.assertEqual((prog.loaded, prog.unconfirmed), (None, self.OTHER), "late: named, never adopted")
        self.run_steps(prog, [self.load(self.OTHER), (self.OTHER, True)], t0=11.0)
        self.assertEqual((prog.loaded, prog.unconfirmed, prog.change_pending), (self.OTHER, None, False))

    def test_an_unresolved_change_ends_with_a_load_an_unload_or_an_empty_interpreter(self):
        for end, raw, want in ((self.load(self.OTHER), self.OTHER, (self.OTHER, None)),
                               (lambda prog, now: prog.request_unload(), self.MAIN, (None, None)),
                               (None, None, (None, None))):
            with self.subTest(end=want, raw=raw):
                prog = self.seeded(self.MAIN)
                prog.abandon_change()
                self.run_steps(prog, [(self.MAIN, True)])
                self.assertEqual((prog.loaded, prog.unconfirmed, prog.change_pending), (None, self.MAIN, True))
                steps = [end] if end else []
                self.run_steps(prog, steps + [(raw, True)], t0=1.0)
                self.assertEqual((prog.loaded, prog.unconfirmed), want)
                self.assertFalse(prog.change_pending, "settled: the record is written again")

    def test_a_reload_of_the_same_path_needs_the_opens_own_success(self):
        # Codex R19 XZ-08 (rejected_open_same_path): task sets its file only
        # on a successful open, so after a refused reload STAT.file still
        # names MAIN — which the requested path matched, and the load was
        # taken as observed. A name that was there before the request is no
        # proof; the open's own status (RCS_DONE) is.
        W = LOAD_WINDOW_S
        with self.subTest("refused"):
            prog = self.seeded(self.MAIN)
            prog.request_load(self.MAIN, 1.0, before=self.MAIN)
            prog.update(self.MAIN, True, 1.1)
            self.assertTrue(prog.change_pending, "the old name proves nothing")
            prog.open_answered(None, False, 1.15)
            prog.update(self.MAIN, True, 1.2)
            self.assertEqual((prog.loaded, prog.unconfirmed, prog.change_pending), (None, self.MAIN, True))
            prog.update(self.MAIN, True, 1.0 + W + 1)
            self.assertEqual((prog.loaded, prog.unconfirmed), (None, self.MAIN), "and stays so")
        with self.subTest("outcome unknown: the window runs out"):
            prog = self.seeded(self.MAIN)
            prog.request_load(self.MAIN, 1.0, before=self.MAIN)
            prog.open_answered(None, None, 1.0)
            self.run_steps(prog, [(self.MAIN, True)] * int(W / 0.033 + 2), t0=1.0)
            self.assertEqual((prog.loaded, prog.unconfirmed, prog.change_pending), (None, self.MAIN, True))
        with self.subTest("confirmed"):
            prog = self.seeded(self.MAIN)
            prog.request_load(self.MAIN, 1.0, before=self.MAIN)
            prog.open_answered(None, True, 1.05)
            prog.update(self.MAIN, True, 1.1)
            self.assertEqual((prog.loaded, prog.unconfirmed, prog.change_pending), (self.MAIN, None, False))

    def test_loading_the_unconfirmed_file_needs_the_opens_own_success(self):
        # Codex R19 (rejected_open_same_path_initially_unconfirmed): a
        # failed attempt to confirm the named file must not resolve it.
        for ok, want in ((False, (None, self.MAIN, True)), (True, (self.MAIN, None, False))):
            with self.subTest(opened=ok):
                prog = LoadedProgram()
                prog.update(self.MAIN, True, 0.0)            # first sight, no record
                self.assertEqual(prog.unconfirmed, self.MAIN)
                prog.request_load(self.MAIN, 1.0, before=self.MAIN)
                prog.update(self.MAIN, True, 1.05)            # a tick before the open's answer
                self.assertEqual((prog.loaded, prog.unconfirmed), (None, self.MAIN), "the name proves nothing")
                prog.open_answered(None, ok, 1.08)
                prog.update(self.MAIN, True, 1.1)
                self.assertEqual((prog.loaded, prog.unconfirmed, prog.change_pending), want)

    def test_a_refused_open_of_another_path_is_unresolved_at_once(self):
        prog = self.seeded(self.MAIN)
        prog.request_load(self.OTHER, 1.0, before=self.MAIN)
        prog.open_answered(None, False, 1.05)
        prog.update(self.MAIN, True, 1.1)
        self.assertEqual((prog.loaded, prog.unconfirmed, prog.change_pending), (None, self.MAIN, True))

    def test_a_load_observed_in_its_window_counts_whatever_ended_the_handler(self):
        # A cancel lands after program_open went out (_cmd_blocking completes
        # a send it began): the window stays, the observation decides.
        prog = self.seeded(self.MAIN)
        self.run_steps(prog, [self.load(self.OTHER, answer=None), (self.OTHER, True)])
        self.assertEqual((prog.loaded, prog.change_pending), (self.OTHER, False))

    def test_while_its_answer_is_out_no_name_takes_a_load_over(self):
        """Codex R702 MT-I153: the file can be open for another reason — an
        MDI call of it — while the open itself is refused."""
        for ok, want in ((False, (None, self.OTHER, True)), (None, (self.OTHER, None, False)),
                         (True, (self.OTHER, None, False))):
            with self.subTest(answer=ok):
                prog = self.seeded(self.MAIN)
                prog.request_load(self.OTHER, 1.0, before=self.MAIN, gen=4)
                events = prog.update(self.OTHER, False, 1.1) + prog.update(self.OTHER, True, 1.2)
                self.assertEqual((prog.loaded, prog.change_pending, events), (self.MAIN, True, []))
                prog.open_answered(4, ok, 1.3)
                prog.update(self.OTHER, True, 1.4)
                self.assertEqual((prog.loaded, prog.unconfirmed, prog.change_pending), want)
                self.assertEqual(prog.program_id("E"), None if ok is False else "E.4")

    def test_the_window_runs_from_the_answer_not_from_the_open(self):
        W = LOAD_WINDOW_S
        for seen, loaded in ((W - 0.1, self.OTHER), (W + 0.1, None)):
            with self.subTest(after=seen):
                prog = self.seeded(self.MAIN)
                prog.request_load(self.OTHER, 1.0, before=self.MAIN)
                prog.update(self.MAIN, True, 1.0 + W + 1)          # a slow open: its handler still waits
                prog.open_answered(None, True, 1.0 + W + 2)
                prog.update(self.OTHER, True, 1.0 + W + 2 + seen)
                self.assertEqual(prog.loaded, loaded)

    def test_an_answer_settles_its_own_load_only(self):
        prog = self.seeded(self.MAIN)
        prog.request_load(self.OTHER, 1.0, before=self.MAIN, gen=4)
        prog.request_load(self.SUB, 2.0, before=self.MAIN, gen=5)
        for ok in (True, False, None):
            prog.open_answered(4, ok, 2.1)                          # the first load's, late
        prog.update(self.SUB, True, 2.2)
        self.assertEqual((prog.loaded, prog.change_pending), (self.MAIN, True), "the second still waits for its own")
        prog.open_answered(5, True, 2.3)
        prog.update(self.SUB, True, 2.4)
        self.assertEqual(prog.program_id("E"), "E.5")

    def test_a_handler_that_never_answers_leaves_the_load_to_the_observation(self):
        prog = self.seeded(self.MAIN)
        prog.request_load(self.OTHER, 1.0, before=self.MAIN, gen=4)
        t = 1.0 + LOAD_ANSWER_CAP_S
        self.assertEqual(prog.update(self.OTHER, True, t), [])
        self.assertEqual(prog.loaded, self.MAIN)
        self.assertIn("status.load_answer_missing", [e[0] for e in prog.update(self.OTHER, True, t + 0.1)])
        self.assertEqual((prog.loaded, prog.loaded_gen), (self.OTHER, 4))
        prog.open_answered(4, True, t + 1)                          # its success says nothing new …
        self.assertEqual(prog.loaded, self.OTHER)
        prog.open_answered(4, False, t + 1)                         # … its refusal holds, however late
        self.assertEqual((prog.loaded, prog.change_pending), (None, True))
        # …but not over a load after it
        prog = self.seeded(self.MAIN)
        prog.request_load(self.OTHER, 1.0, before=self.MAIN, gen=5)
        prog.open_answered(5, True, 1.1)
        prog.update(self.OTHER, True, 1.2)
        prog.open_answered(4, False, 1.3)
        self.assertEqual(prog.program_id("E"), "E.5")

    def test_an_open_file_that_could_not_be_read_before_the_open_proves_nothing(self):
        for ok, loaded in ((None, None), (True, self.OTHER)):
            with self.subTest(answer=ok):
                prog = self.seeded(None)
                prog.request_load(self.OTHER, 1.0, before=FILE_UNREAD)
                prog.open_answered(None, ok, 1.1)
                prog.update(self.OTHER, True, 1.2)
                self.assertEqual(prog.loaded, loaded)

    def test_a_path_lookup_holds_up_no_other_change(self):
        """Codex R702 MT-I155: the event loop waits for the lock; the disk
        must not be under it."""
        import threading
        prog = self.seeded(self.MAIN)
        prog.request_load(self.OTHER, 1.0, before=self.MAIN)
        looking, go = threading.Event(), threading.Event()
        real = gateway_util.canonical_path

        def slow(path):
            if threading.current_thread() is poller:
                looking.set()
                go.wait(5)
            return real(path)
        poller = threading.Thread(target=lambda: prog.update(self.MAIN, True, 1.1))
        with patch.object(gateway_util, "canonical_path", slow):
            poller.start()
            self.assertTrue(looking.wait(5))
            for change in (lambda: prog.open_answered(None, False, 1.2), prog.request_unload, prog.abandon_change):
                done = threading.Thread(target=change)
                done.start()
                done.join(2)
                self.assertFalse(done.is_alive(), "waits for the poller's path lookup")
            go.set()
            poller.join(5)

    def test_a_reader_never_sees_half_a_load(self):
        """File and identity change together: whoever reads while they are
        taken over gets the state before, whole."""
        prog = self.seeded(self.MAIN)
        before, seen = prog.view, []
        prog.gen_now = lambda: seen.append(prog.view) or 9
        prog.request_load(self.OTHER, 1.0)
        prog.open_answered(None, True, 1.0)
        waiting = prog.view
        prog.update(self.OTHER, True, 1.1)
        self.assertEqual(seen, [waiting])
        self.assertEqual((waiting.loaded, waiting.gen, waiting.change_pending), (before.loaded, before.gen, True))
        self.assertEqual((prog.view.loaded, prog.view.gen, prog.view.change_pending), (self.OTHER, 9, False))

    def test_unload_clears_at_once_and_a_stale_raw_is_not_readopted(self):
        prog = self.seeded(self.MAIN)
        prog.request_unload()
        self.run_steps(prog, [(self.MAIN, True), (self.MAIN, True)])
        self.assertIsNone(prog.loaded, "reset_interpreter may leave STAT.file on the old program")
        self.run_steps(prog, [self.load(self.MAIN), (self.MAIN, True)])
        self.assertEqual(prog.loaded, self.MAIN, "a reload after the unload")

    def test_the_interpreter_losing_its_file_at_idle_is_adopted_not_mid_run(self):
        prog = self.seeded(self.MAIN)
        self.run_steps(prog, [(None, False), ("", False)])
        self.assertEqual(prog.loaded, self.MAIN, "a transient empty mid-run holds")
        self.run_steps(prog, [(None, True)])
        self.assertIsNone(prog.loaded)

    def test_run_lifecycle_with_the_remap_flip(self):
        prog = self.seeded(None)
        self.run_steps(prog, [self.load(self.MAIN), (self.MAIN, True), (self.MAIN, False),
                              (self.SUB, False), (self.MAIN, False), (self.MAIN, True)])
        self.assertEqual(prog.loaded, self.MAIN)

    def test_first_sight_adopts_only_the_gateways_own_record(self):
        # (record, steps, loaded, unconfirmed)
        cases = [
            (self.MAIN, [(self.MAIN, True)], self.MAIN, None),
            (self.MAIN, [(self.MAIN, False)], self.MAIN, None),                 # a run in progress
            (self.MAIN, [(self.SUB, False), (self.MAIN, True)], self.MAIN, None),  # restarted during an MDI call
            (self.MAIN, [(self.NC_SUB, True)], self.MAIN, None),                # after an MDI error, a program loaded
            (self.MAIN, [(None, True)], None, None),                            # the interpreter has nothing open
            # No record for this instance (or it says nothing is loaded):
            # never adopted; the open file is named as unconfirmed.
            (False, [(self.MAIN, True)], None, self.MAIN),
            (None, [(self.MAIN, True)], None, self.MAIN),
            # Codex's case 1: a sub in PROGRAM_PREFIX left open by an MDI error
            (False, [(self.NC_SUB, True), (self.NC_SUB, True)], None, self.NC_SUB),
            # Codex's case 2: restarted during an MDI call — the return to the
            # main program is no load either; the candidate follows the file
            (False, [(self.NC_SUB, False), (self.MAIN, True)], None, self.MAIN),
            (False, [(None, True)], None, None),
        ]
        for record, steps, loaded, unconfirmed in cases:
            with self.subTest(record=record, steps=steps):
                prog = LoadedProgram()
                if record is not False:
                    prog.restore(record)
                events = self.run_steps(prog, steps)
                self.assertTrue(prog.seen)
                self.assertEqual((prog.loaded, prog.unconfirmed), (loaded, unconfirmed))
                if unconfirmed:
                    self.assertIn("status.program_unconfirmed", [e[0] for e in events])

    def test_an_unconfirmed_file_ends_with_a_load_an_unload_or_an_empty_interpreter(self):
        for end, want_loaded in ((self.load(self.MAIN), self.MAIN),
                                 (lambda prog, now: prog.request_unload(), None)):
            with self.subTest(end=want_loaded):
                prog = LoadedProgram()
                self.run_steps(prog, [(self.MAIN, True), end, (self.MAIN, True)])
                self.assertEqual((prog.loaded, prog.unconfirmed), (want_loaded, None))
        prog = LoadedProgram()
        self.run_steps(prog, [(self.MAIN, True), (None, True)])
        self.assertEqual((prog.loaded, prog.unconfirmed), (None, None))
        self.run_steps(prog, [(self.SUB, True)])
        self.assertIsNone(prog.unconfirmed, "once resolved, a later flip is no candidate")

    def test_the_load_record_counts_only_for_its_own_instance(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "loaded_program.json")
            self.assertIsNone(read_load_record(path, (10, 20)), "no record")
            write_load_record(path, (10, 20), self.MAIN)
            self.assertEqual(read_load_record(path, (10, 20)), (self.MAIN,))
            self.assertIsNone(read_load_record(path, (10, 21)), "another LinuxCNC instance")
            self.assertIsNone(read_load_record(path, None), "an unbound gateway proves nothing")
            write_load_record(path, (10, 20), None)
            self.assertEqual(read_load_record(path, (10, 20)), (None,), "unloaded is a record too")
            Path(path).write_text("{broken")
            self.assertIsNone(read_load_record(path, (10, 20)), "unreadable = no proof")


class TestVectorizedLimitChecks(unittest.TestCase):
    """The vectorized soft-limit checkers (2026-09-05) are pinned to their
    scalar twins — the per-segment Python loops the worker ran before —
    on randomized segment sets exercising both trsrn kins types, plane
    frames, frameless type-2, identity segments, unknown / partial starts,
    None TLO, parked axes, repeated line numbers, one-sided bounds and both
    unit scales: identical records, totals and unchecked counts. The
    vectorized inverse twin is pinned to the (oracle-pinned) scalar inverse
    to 1e-9 on random poses."""

    CFG = {"type": "xyzacb-trsrn", "identity_first": False,
           "params": {"nut_angle": 55.0, "y_pivot": 50.0, "z_pivot": 120.0,
                      "x_offset": 0.0, "y_offset": 0.0,
                      "y_rot_axis": -1000.0, "z_rot_axis": -2000.0}}
    LIMITS = {"X": (-1400.0, 1400.0), "Y": (-700.0, 700.0), "Z": (-1400.0, 50.0),
              "A": (-90.0, 40.0), "B": (-50.0, 50.0), "C": (-180.0, 180.0)}
    ONE_SIDED = {"X": (None, 1400.0), "C": (-180.0, None), "Y": (None, None)}

    @staticmethod
    def _segments(rng, n, trsrn):
        segs = []
        for _ in range(n):
            lineno = rng.randint(1, 10)
            base = [rng.uniform(-1500, 1500), rng.uniform(-800, 800),
                    rng.uniform(-1500, 100), rng.uniform(-100, 50),
                    rng.uniform(-60, 60), rng.uniform(-200, 200), 0.0, 0.0, 0.0]
            start = list(base)
            for k in range(6):
                if rng.random() < 0.6:   # 40 % of axes parked per segment
                    start[k] = base[k] + rng.uniform(-30, 30)
            r = rng.random()
            if r < 0.1:
                st = None
            elif r < 0.25:
                st = tuple(None if rng.random() < 0.5 else v for v in start)
            else:
                st = tuple(start)
            tlo = None if rng.random() < 0.3 else (0.0, 0.0, rng.uniform(0, 120))
            if trsrn:
                kt = rng.choice([0, 1, 2, 2, 2])
                frame = None
                if kt == 2 and rng.random() >= 0.15:
                    frame = (rng.uniform(-3, 3), rng.uniform(-180, 180), rng.uniform(-90, 90))
                segs.append((lineno, st, tuple(base), tlo, kt, frame))
            else:
                segs.append((lineno, st, tuple(base), tlo))
        return segs

    def test_trsrn_checker_matches_scalar_twin(self):
        import random
        for seed in range(12):
            rng = random.Random(seed)
            segs = self._segments(rng, 120, True)
            for limits in (self.LIMITS, self.ONE_SIDED, {}):
                for scale in (1.0, 25.4):
                    got = gateway_util.check_limit_violations_trsrn(
                        iter(segs), limits, self.CFG, scale)
                    want = gateway_util._check_limit_violations_trsrn_scalar(
                        iter(segs), limits, self.CFG, scale)
                    self.assertEqual(got, want, f"seed {seed} limits {limits} scale {scale}")
            # Something must actually be flagged for the comparison to mean anything.
            _, total, unchecked = gateway_util.check_limit_violations_trsrn(segs, self.LIMITS, self.CFG)
            self.assertGreater(total, 0)
            self.assertGreater(unchecked, 0)

    def test_identity_checker_matches_scalar_twin(self):
        import random
        for seed in range(12):
            rng = random.Random(100 + seed)
            segs = self._segments(rng, 150, False)
            for limits in (self.LIMITS, self.ONE_SIDED, {}):
                for scale in (1.0, 25.4):
                    got = gateway_util.check_limit_violations(iter(segs), limits, scale)
                    want = gateway_util._check_limit_violations_scalar(iter(segs), limits, scale)
                    self.assertEqual(got, want, f"seed {seed} limits {limits} scale {scale}")
            _, total = gateway_util.check_limit_violations(segs, self.LIMITS)
            self.assertGreater(total, 0)

    @staticmethod
    def _bound(segs, rng, slot):
        """The same segments with a seq each (rising, with gaps — relabel
        connectors and skipped segments take seqs too) and a sub-span table
        over them (Codex R177 VP-I130)."""
        q, out = 0, []
        for sg in segs:
            q += rng.choice([1, 1, 1, 2, 5])
            out.append(tuple(sg[:slot]) + (q,))
        events, k = [], 0
        while k < q:
            k += rng.randint(1, 40)
            events.append((k, rng.choice(["a", "b", None])))
        caller = {i: rng.choice([0, 3, 7]) for i in range(len(events))}
        return out, gateway_util.limit_scope_of(events, caller)

    def test_bound_checkers_match_their_scalar_twins(self):
        # with seqs and an origin per segment: the same records, origins and
        # stretches from both twins
        import random
        seen = set()
        for seed in range(12):
            rng = random.Random(500 + seed)
            for trsrn in (False, True):
                raw = self._segments(rng, 150, trsrn)
                segs, scope_of = self._bound(raw, rng, 6 if trsrn else 4)
                for limits in (self.LIMITS, self.ONE_SIDED):
                    for scale in (1.0, 25.4):
                        if trsrn:
                            got = gateway_util.check_limit_violations_trsrn(
                                iter(segs), limits, self.CFG, scale, scope_of=scope_of)
                            want = gateway_util._check_limit_violations_trsrn_scalar(
                                iter(segs), limits, self.CFG, scale, scope_of=scope_of)
                        else:
                            got = gateway_util.check_limit_violations(iter(segs), limits, scale, scope_of=scope_of)
                            want = gateway_util._check_limit_violations_scalar(iter(segs), limits, scale,
                                                                               scope_of=scope_of)
                        self.assertEqual(got, want, f"seed {seed} trsrn {trsrn} limits {limits} scale {scale}")
                recs = (gateway_util.check_limit_violations_trsrn(segs, self.LIMITS, self.CFG, scope_of=scope_of)
                        if trsrn else gateway_util.check_limit_violations(segs, self.LIMITS, scope_of=scope_of))[0]
                self.assertTrue(recs and all(r.get("runs") for r in recs), seed)
                seen |= {("sub" in r, len(r["runs"]) > 1) for r in recs}
                firsts = [r["runs"][0][0] for r in recs]
                self.assertEqual(firsts, sorted(firsts), "in execution order")
        # the comparison meant something: records of both origins, and with several stretches
        self.assertEqual({o for o, _ in seen}, {True, False})
        self.assertIn(True, {m for _, m in seen})

    def test_max_report_cap_and_total_match(self):
        segs = [(i, (0.0,) * 9, (5000.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0), None, 2,
                 (0.0, 10.0, 5.0)) for i in range(1, 300)]
        got = gateway_util.check_limit_violations_trsrn(segs, {"X": (-1.0, 1.0)}, self.CFG, max_report=50)
        want = gateway_util._check_limit_violations_trsrn_scalar(segs, {"X": (-1.0, 1.0)}, self.CFG, max_report=50)
        self.assertEqual(got, want)
        self.assertEqual(len(got[0]), 50)
        self.assertEqual(got[1], 299)
        isegs = [(i, (0.0,) * 9, (5000.0,) + (0.0,) * 8, None) for i in range(1, 300)]
        got = gateway_util.check_limit_violations(isegs, {"X": (-1.0, 1.0)}, max_report=50)
        want = gateway_util._check_limit_violations_scalar(isegs, {"X": (-1.0, 1.0)}, max_report=50)
        self.assertEqual(got, want)
        self.assertEqual((len(got[0]), got[1]), (50, 299))

    def test_vectorized_inverse_matches_scalar_inverse(self):
        import random
        import numpy as np
        rng = random.Random(3)
        params = dict(self.CFG["params"])
        params["pre_rot"] = 0.4
        for mode in (1, 2):
            worlds, expect, tz, frames = [], [], [], []
            for _ in range(400):
                w = [rng.uniform(-1500, 1500), rng.uniform(-800, 800), rng.uniform(-1500, 100),
                     rng.uniform(-100, 50), rng.uniform(-60, 60), rng.uniform(-200, 200)]
                p = dict(params)
                if mode == 1:
                    p["tool_offset_z"] = rng.uniform(0, 120)
                    tz.append(p["tool_offset_z"])
                else:
                    fr = (rng.uniform(-3, 3), rng.uniform(-180, 180), rng.uniform(-90, 90))
                    p["pre_rot"], p["primary_angle"], p["secondary_angle"] = fr
                    frames.append(fr)
                worlds.append(w)
                expect.append(gateway_util.trsrn_kins_inverse(w, p, mode))
            got = gateway_util._trsrn_inverse_np(
                np.array(worlds), params, mode,
                tz=np.array(tz) if mode == 1 else None,
                frame=np.array(frames) if mode == 2 else None)
            np.testing.assert_allclose(got, np.array(expect), rtol=0, atol=1e-9)


class TestInflightStaleReason(unittest.TestCase):
    """cancel-and-restart: the in-flight edges mirror the post-publish
    drift edges (same evaluators, order and settle guards)."""
    INF = {"rotary_seed": {"A": 0.0, "B": 0.0, "C": 0.0},
           "kins_seed": {"type": 0, "frame": None},
           "wcs_off": [0.0] * 99}

    def test_no_snapshot_makes_no_claim(self):
        self.assertIsNone(gateway_util.inflight_stale_reason(
            None, [5.0, 0.0, 0.0], [5.0, 0.0, 0.0], 0, None, [0.0] * 99, [0.0] * 99))

    def test_quiet_inputs_are_not_stale(self):
        self.assertIsNone(gateway_util.inflight_stale_reason(
            self.INF, [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], 0, None, [0.0] * 99, [0.0] * 99))

    def test_rotary_drift_needs_a_settled_pose(self):
        moving = gateway_util.inflight_stale_reason(
            self.INF, [5.0, 0.0, 0.0], [4.0, 0.0, 0.0], 0, None, [0.0] * 99, [0.0] * 99)
        self.assertIsNone(moving)
        settled = gateway_util.inflight_stale_reason(
            self.INF, [5.0, 0.0, 0.0], [5.0, 0.0, 0.0], 0, None, [0.0] * 99, [0.0] * 99)
        self.assertEqual(settled, "rotary:A")

    def test_kins_step_is_immediate(self):
        self.assertEqual(gateway_util.inflight_stale_reason(
            self.INF, [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], 2, [0.0, 30.0, 15.0], [0.0] * 99, [0.0] * 99),
            "kins:type")

    def test_wcs_offset_drift_needs_a_settled_table(self):
        live = [0.0] * 99
        live[0] = 12.5   # G54 x
        burst = gateway_util.inflight_stale_reason(
            self.INF, [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], 0, None, live, [0.0] * 99)
        self.assertIsNone(burst)
        settled = gateway_util.inflight_stale_reason(
            self.INF, [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], 0, None, live, list(live))
        self.assertTrue(settled and settled.startswith("wcsoff:"), settled)


class TestPreviewFileEdgeAction(unittest.TestCase):
    """The file/reparse edge of the poll loop with a parse in flight."""
    INF = {"file": "/nc/a.ngc", "mtime": 10.0}

    def test_no_edge_or_no_file(self):
        f = gateway_util.preview_file_edge_action
        self.assertIsNone(f(False, False, False, None, "/nc/a.ngc", 10.0))
        self.assertIsNone(f(True, True, False, None, "", 10.0))

    def test_schedules_when_nothing_runs(self):
        f = gateway_util.preview_file_edge_action
        self.assertEqual(f(True, False, False, None, "/nc/a.ngc", 10.0), "schedule")
        self.assertEqual(f(False, True, False, None, "/nc/a.ngc", 10.0), "schedule")

    def test_running_parse_for_this_file_is_left_to_finish(self):
        # The live catch: file_changed stays true until the publish.
        f = gateway_util.preview_file_edge_action
        self.assertIsNone(f(True, False, True, self.INF, "/nc/a.ngc", 10.0))
        # ...also when a supersede already queued a restart behind it.
        self.assertIsNone(f(True, True, True, self.INF, "/nc/a.ngc", 10.0))

    def test_other_file_or_edited_file_supersedes(self):
        f = gateway_util.preview_file_edge_action
        self.assertEqual(f(True, False, True, self.INF, "/nc/b.ngc", 10.0), "cancel:file")
        self.assertEqual(f(True, False, True, self.INF, "/nc/a.ngc", 11.0), "cancel:file")
        self.assertEqual(f(True, False, True, None, "/nc/a.ngc", 10.0), "cancel:file")

    def test_operator_reparse_during_a_parse_supersedes(self):
        f = gateway_util.preview_file_edge_action
        self.assertEqual(f(False, True, True, self.INF, "/nc/a.ngc", 10.0), "cancel:reparse")



from gateway_util import twp_head_aligned, TWP_POSE_EPS_DEG  # noqa: E402  (TWP-04)


class TestTwpHeadAligned(unittest.TestCase):
    """twp_head_aligned — the backend twin of twpPose.ts (TWP-04, review
    2026-09-14): the head solve depends on ALL three rotaries."""
    P = (10.0, -40.8555, 130.2455)

    def test_aligned_within_tolerance(self):
        self.assertIs(twp_head_aligned(self.P, [10.0, -40.8555, 130.2455], True), True)
        self.assertIs(twp_head_aligned(self.P, [10.0 + TWP_POSE_EPS_DEG * 0.9, -40.8555, 130.2455], True), True)

    def test_b_move_alone_breaks_alignment(self):
        self.assertIs(twp_head_aligned(self.P, [10.0, -40.8555 + 5, 130.2455], True), False)
        self.assertIs(twp_head_aligned(self.P, [10.0, -40.8555, 130.2455 - 1], True), False)
        self.assertIs(twp_head_aligned(self.P, [10.0 + 2 * TWP_POSE_EPS_DEG, -40.8555, 130.2455], True), False)

    def test_wrap_359_vs_minus_1_is_aligned(self):
        self.assertIs(twp_head_aligned((359.99, 0.0, 0.0), [-0.01, 0.0, 0.0], True), True)
        self.assertIs(twp_head_aligned((0.0, 0.0, -180.0), [0.0, 0.0, 180.0], True), True)
        self.assertIs(twp_head_aligned((0.0, 0.0, 170.0), [0.0, 0.0, -170.0], True), False)

    def test_missing_reading_is_unknown_never_aligned(self):
        self.assertIsNone(twp_head_aligned((10.0, None, 130.0), [10.0, 0.0, 130.0], True))
        self.assertIsNone(twp_head_aligned(self.P, [10.0, -40.8555], True))
        self.assertIsNone(twp_head_aligned(self.P, None, True))
        self.assertIsNone(twp_head_aligned(None, [0.0, 0.0, 0.0], True))
        self.assertIsNone(twp_head_aligned(("x", 0.0, 0.0), [0.0, 0.0, 0.0], True))
        self.assertIsNone(twp_head_aligned((float("nan"), 0.0, 0.0), [0.0, 0.0, 0.0], True))

    def test_sentinel_is_unknown(self):
        self.assertIsNone(twp_head_aligned((-1e9, 0.0, 0.0), [0.0, 0.0, 0.0], True))
        self.assertIsNone(twp_head_aligned((0.0, -1e9, 0.0), [0.0, 0.0, 0.0], True))

    def test_no_plane_is_unknown(self):
        self.assertIsNone(twp_head_aligned(self.P, list(self.P), False))
        self.assertIsNone(twp_head_aligned(self.P, list(self.P), None))

if __name__ == "__main__":
    unittest.main()


class TestParseTelemetryBatch(unittest.TestCase):
    """M1: bounded, pure NDJSON telemetry ingestion."""

    def test_valid_batch(self):
        raw = b'{"kind":"ws.open","dt_ms":12}\n{"tag":"tab.visibility","hidden":true}\n'
        events, rejected = gateway_util.parse_telemetry_batch(raw)
        self.assertEqual(rejected, 0)
        self.assertEqual(events[0], ("ws.open", {"dt_ms": 12}))
        self.assertEqual(events[1], ("tab.visibility", {"hidden": True}))

    def test_bad_lines_counted_not_fatal(self):
        raw = b'not json\n{"kind":"ok"}\n[1,2,3]\n\n'
        events, rejected = gateway_util.parse_telemetry_batch(raw)
        self.assertEqual(len(events), 1)
        self.assertEqual(rejected, 2)  # bad json + non-dict; blank line ignored

    def test_kind_falls_back_to_event(self):
        events, _ = gateway_util.parse_telemetry_batch(b'{"x":1}\n')
        self.assertEqual(events[0][0], "event")

    def test_event_cap_enforced(self):
        raw = b"\n".join(b'{"kind":"k"}' for _ in range(20))
        events, rejected = gateway_util.parse_telemetry_batch(raw, max_events=5)
        self.assertEqual(len(events), 5)
        self.assertEqual(rejected, 15)

    def test_empty(self):
        self.assertEqual(gateway_util.parse_telemetry_batch(b""), ([], 0))


class TestScanToolStats(unittest.TestCase):
    """Textual M6/M600/M601 scan for program stats — mirrors the word-matcher
    semantics of the frontend scanToolchangesBefore (gcodeRfl.test.ts)."""

    def scan(self, text):
        return gateway_util.scan_tool_stats(text)

    def test_plain_m6_with_t(self):
        self.assertEqual(self.scan("G21\nT5 M6\nG0 X0\n"), (1, {5}))

    def test_m600_remap_counts(self):
        self.assertEqual(self.scan("T13 M600\nG0 X0\n"), (1, {13}))

    def test_m601_counts(self):
        self.assertEqual(self.scan("T2 M601\n"), (1, {2}))

    def test_t_before_change_on_earlier_line(self):
        # T is a modal prepare — a later bare M6 changes to it.
        self.assertEqual(self.scan("T7\nG0 X0\nM6\n"), (1, {7}))

    def test_modal_t_reused_for_second_change(self):
        self.assertEqual(self.scan("T5 M600\nG1 X1\nM600\n"), (2, {5}))

    def test_multiple_tools(self):
        text = "T1 M6\nG1 X1\nT2 M600\nG1 X2\nT1 M6\n"
        self.assertEqual(self.scan(text), (3, {1, 2}))

    def test_ignores_comments(self):
        text = "; T5 M6 in comment\n(T3 M600 inline)\nG0 X0 ; M6\n"
        self.assertEqual(self.scan(text), (0, set()))

    def test_no_false_match_m60_m66_m61(self):
        # M60 (pallet change), M66 (wait input), M61 (set tool number),
        # M602 (unknown) must not count.
        self.assertEqual(self.scan("M60\nM66 P0\nM61 Q3\nM602\n"), (0, set()))

    def test_leading_zeros(self):
        self.assertEqual(self.scan("T05 M06\n"), (1, {5}))

    def test_t0_unload_counts_change_not_tool(self):
        self.assertEqual(self.scan("T0 M6\n"), (1, set()))

    def test_unevaluable_t_expression_counts_change_only(self):
        self.assertEqual(self.scan("T#100 M6\n"), (1, set()))

    def test_case_insensitive(self):
        self.assertEqual(self.scan("t3 m600\n"), (1, {3}))

    def test_word_boundaries(self):
        # Preceding word characters must not produce matches.
        self.assertEqual(self.scan("G0 XM6\nO100 CALL [6]\n"), (0, set()))

    def test_crlf_lines(self):
        self.assertEqual(self.scan("T4 M6\r\nG0 X0\r\n"), (1, {4}))

    def test_empty(self):
        self.assertEqual(self.scan(""), (0, set()))


class TestReadAxisLimits(unittest.TestCase):
    """XYZAC mask (0b100111 | A bit) — C is joint 4 but letter index 5, the
    exact joint↔axis divergence the JOINT_<n> fallback must respect."""

    MASK_XYZAC = 0b101111  # X|Y|Z|A|C

    def _ini(self, table):
        return lambda section, var: table.get((section, var))

    def test_axis_section_preferred_over_joint(self):
        find = self._ini({
            ("AXIS_X", "MIN_LIMIT"): "-200", ("AXIS_X", "MAX_LIMIT"): "200",
            ("JOINT_0", "MIN_LIMIT"): "-999", ("JOINT_0", "MAX_LIMIT"): "999",
        })
        limits = gateway_util.read_axis_limits(find, 0b1)
        self.assertEqual(limits, {"X": (-200.0, 200.0)})

    def test_joint_fallback_uses_joint_order_not_letter_index(self):
        # Only JOINT sections present: C (letter idx 5) must read JOINT_4.
        find = self._ini({
            ("JOINT_3", "MIN_LIMIT"): "-100", ("JOINT_3", "MAX_LIMIT"): "50",
            ("JOINT_4", "MIN_LIMIT"): "-36000", ("JOINT_4", "MAX_LIMIT"): "36000",
        })
        limits = gateway_util.read_axis_limits(find, self.MASK_XYZAC)
        self.assertEqual(limits, {"A": (-100.0, 50.0), "C": (-36000.0, 36000.0)})

    def test_missing_bound_is_none_and_axis_without_bounds_omitted(self):
        find = self._ini({("AXIS_Z", "MAX_LIMIT"): "0"})
        limits = gateway_util.read_axis_limits(find, 0b111)
        self.assertEqual(limits, {"Z": (None, 0.0)})

    def test_unparseable_value_falls_through_to_joint(self):
        find = self._ini({
            ("AXIS_Y", "MIN_LIMIT"): "garbage",
            ("JOINT_1", "MIN_LIMIT"): "-100",
        })
        limits = gateway_util.read_axis_limits(find, 0b11)
        self.assertEqual(limits, {"Y": (-100.0, None)})


class TestCheckLimitViolations(unittest.TestCase):
    LIMITS = {"X": (-200.0, 200.0), "Z": (-120.0, 0.0), "A": (-100.0, 50.0)}
    TLO0 = (0.0, 0.0, 0.0)

    START0 = (0.0,) * 9

    def _seg(self, line, x=0.0, z=-1.0, a=0.0, tlo=None, start=None):
        # Canon tuples are inches; tests use unit_scale=25.4 (mm machine).
        return (line, start or self.START0,
                (x / 25.4, 0.0, z / 25.4, a, 0.0, 0.0, 0.0, 0.0, 0.0),
                tlo or self.TLO0)

    def test_clean_program_reports_nothing(self):
        recs, total = gateway_util.check_limit_violations(
            [self._seg(1, x=199.9), self._seg(2, z=-119.9, a=-99.9)],
            self.LIMITS, 25.4)
        self.assertEqual((recs, total), ([], 0))

    def test_no_limits_means_unchecked_not_clean(self):
        recs, total = gateway_util.check_limit_violations(
            [self._seg(1, x=9999.0)], {}, 25.4)
        self.assertEqual((recs, total), ([], 0))

    def test_linear_scaled_and_rotary_unscaled(self):
        recs, total = gateway_util.check_limit_violations(
            [self._seg(3, x=250.0), self._seg(7, a=-104.2)],
            self.LIMITS, 25.4)
        self.assertEqual(total, 2)
        self.assertEqual(recs[0], {"line": 3, "axis": "X", "value": 250.0,
                                   "limit": 200.0, "kind": "max"})
        self.assertEqual(recs[1], {"line": 7, "axis": "A", "value": -104.2,
                                   "limit": -100.0, "kind": "min"})

    def test_tool_offset_added_back_to_z(self):
        # Tip at Z −10 is fine; with 120 mm of G43 length the JOINT sits at
        # +110 — past Z max 0. The tip-only check would miss this.
        recs, _ = gateway_util.check_limit_violations(
            [self._seg(5, z=-10.0, tlo=(0.0, 0.0, 120.0 / 25.4))],
            self.LIMITS, 25.4)
        self.assertEqual(recs[0]["axis"], "Z")
        self.assertEqual(recs[0]["kind"], "max")
        self.assertAlmostEqual(recs[0]["value"], 110.0, places=3)

    def test_aggregates_worst_per_line_axis(self):
        # One source line, three tessellated segments — a single record with
        # the worst excursion.
        segs = [self._seg(9, x=210.0), self._seg(9, x=260.0), self._seg(9, x=220.0)]
        recs, total = gateway_util.check_limit_violations(segs, self.LIMITS, 25.4)
        self.assertEqual(total, 1)
        self.assertEqual(recs[0]["value"], 260.0)

    def test_exactly_at_limit_is_not_flagged(self):
        recs, total = gateway_util.check_limit_violations(
            [self._seg(1, x=200.0, z=-120.0, a=50.0)], self.LIMITS, 25.4)
        self.assertEqual((recs, total), ([], 0))

    def test_unbounded_side_never_fires(self):
        recs, total = gateway_util.check_limit_violations(
            [self._seg(1, x=-1e6)], {"X": (None, 200.0)}, 25.4)
        self.assertEqual((recs, total), ([], 0))

    def test_parked_axis_not_reflagged_on_later_lines(self):
        # Line 12 moves A to -104 (flagged); line 14 moves Z while A sits
        # parked at -104 — the culprit is line 12, line 14 stays quiet on A
        # but still flags its own Z overtravel.
        parked = (0.0, 0.0, 0.0, -104.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        segs = [
            self._seg(12, a=-104.0),
            self._seg(14, z=-125.0, a=-104.0, start=parked),
        ]
        recs, total = gateway_util.check_limit_violations(segs, self.LIMITS, 25.4)
        self.assertEqual(total, 2)
        self.assertEqual([(r["line"], r["axis"]) for r in recs],
                         [(12, "A"), (14, "Z")])

    def test_unknown_start_endpoint_counts_as_moved_to(self):
        # W3 P1: a suppressed first-move endpoint arrives with start=None
        # (unknown path). A zero-length tuple would read "parked" under the
        # attribution rule and an out-of-limits endpoint would silently
        # pass; start=None must flag every out-of-bounds endpoint axis.
        end = (250.0 / 25.4, 0.0, -1.0 / 25.4, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        recs, total = gateway_util.check_limit_violations(
            [(4, None, end, self.TLO0)], self.LIMITS, 25.4)
        self.assertEqual(total, 1)
        self.assertEqual((recs[0]["line"], recs[0]["axis"], recs[0]["kind"]),
                         (4, "X", "max"))
        # The zero-length form (start == end) is what the parked rule
        # skips — pinning the contrast so the None convention stays load-
        # bearing rather than redundant.
        recs2, total2 = gateway_util.check_limit_violations(
            [(4, end, end, self.TLO0)], self.LIMITS, 25.4)
        self.assertEqual((recs2, total2), ([], 0))

    def test_ustart_seeded_rotary_is_parked_not_flagged(self):
        # The false "toolpath exceeds soft limits" in sim (2026-08-30):
        # the ustart vertex carries the PARSE-TIME rotary seed for every
        # rotary the program did not command, and that seed is wherever
        # the previous run parked (corpus twp_g69_tail run2 vertex 0 ==
        # run1's end pose). A fully-None start checked it unconditionally.
        limits = dict(self.LIMITS); limits["C"] = (-320.0, 320.0)
        end = (0.0, 0.0, -1.0 / 25.4, 0.0, 0.0, -383.163, 0.0, 0.0, 0.0)
        seed = {"A": 0.0, "B": 0.0, "C": -383.163}
        start = gateway_util.ustart_start_tuple(end, seed)
        self.assertEqual(start[5], -383.163)         # parked at the seed: known
        self.assertIsNone(start[0])                  # linear: unknown path, always checked
        self.assertEqual(start[3], 0.0)              # A also sits at its seed: parked too
        recs, total = gateway_util.check_limit_violations(
            [(12, start, end, self.TLO0)], limits, 25.4)
        self.assertEqual((recs, total), ([], 0))
        # Same endpoint but the PROGRAM commanded C there (seed elsewhere):
        # that is motion into the limit and must flag.
        start2 = gateway_util.ustart_start_tuple(end, {"A": 0.0, "B": 0.0, "C": 0.0})
        self.assertIsNone(start2[5])
        recs2, total2 = gateway_util.check_limit_violations(
            [(12, start2, end, self.TLO0)], limits, 25.4)
        self.assertEqual(total2, 1)
        self.assertEqual((recs2[0]["axis"], recs2[0]["kind"]), ("C", "min"))
        # No seed at all keeps the legacy fully-unknown convention.
        self.assertEqual(gateway_util.ustart_start_tuple(end, None), (None,) * 9)

    def test_max_report_caps_records_but_not_total(self):
        segs = [self._seg(i, a=-101.0) for i in range(1, 12)]
        recs, total = gateway_util.check_limit_violations(
            segs, self.LIMITS, 25.4, max_report=5)
        self.assertEqual(len(recs), 5)
        self.assertEqual(total, 11)
        self.assertEqual([r["line"] for r in recs], [1, 2, 3, 4, 5])


try:
    from rs274.interpret import Translated as _RS274Translated
    _HAVE_RS274 = True
except ImportError:  # non-LinuxCNC host (future CI subset)
    _HAVE_RS274 = False


@unittest.skipUnless(_HAVE_RS274, "rs274 (LinuxCNC python) not importable")
class TestRs274EffectiveOffset(unittest.TestCase):
    """Differential oracle: pin rs274_effective_xy_offset to the REAL
    interpreter source. rs274.interpret.Translated.rotate_and_translate is
    the exact offset-application order the running interp uses (g92 BEFORE
    rotation, g5x after); these tests build a canon-shaped dummy, run the
    genuine method, and assert our single-offset model inverts it to the
    original program point. Any future divergence from LinuxCNC's order
    fails here instead of mis-posing the dry-run sim."""

    AXES = "xyzabcuvw"

    def _canon(self, g5x, g92, rotation_deg):
        class _C:
            pass
        c = _C()
        for i, ax in enumerate(self.AXES):
            setattr(c, f"g5x_offset_{ax}", g5x[i] if i < len(g5x) else 0.0)
            setattr(c, f"g92_offset_{ax}", g92[i] if i < len(g92) else 0.0)
        c.rotation_xy = rotation_deg
        c.rotation_cos = math.cos(math.radians(rotation_deg))
        c.rotation_sin = math.sin(math.radians(rotation_deg))
        return c

    def _roundtrip(self, g5x, g92, theta, program):
        """program → machine via the REAL rotate_and_translate, then back
        via our effective-offset inversion (the parse worker's math)."""
        c = self._canon(g5x, g92, theta)
        m = _RS274Translated.rotate_and_translate(c, *program)
        ox, oy = gateway_util.rs274_effective_xy_offset(
            g5x[0], g5x[1], g92[0], g92[1], theta)
        ca = math.cos(math.radians(theta))
        sa = math.sin(math.radians(theta))
        dx, dy = m[0] - ox, m[1] - oy
        px = dx * ca + dy * sa
        py = -dx * sa + dy * ca
        pz = m[2] - (g5x[2] + g92[2])
        pabc = [m[3 + i] - (g5x[3 + i] + g92[3 + i]) for i in range(3)]
        return (px, py, pz, *pabc)

    def _assert_close(self, got, want):
        for g, w in zip(got, want):
            self.assertAlmostEqual(g, w, places=9)

    def test_rotation_with_g92_matches_interp(self):
        # The case the old combined g5x+g92 model got WRONG: both active.
        g5x = [100.0, -50.0, 25.0, 10.0, 0.0, -30.0]
        g92 = [7.5, -3.25, 1.5, 2.0, 0.0, 5.0]
        program = (12.5, -8.0, 3.0, 15.0, 0.0, 90.0, 0.0, 0.0, 0.0)
        self._assert_close(
            self._roundtrip(g5x, g92, 33.0, program), program[:6])

    def test_zero_rotation_reduces_to_plain_sum(self):
        g5x = [10.0, 20.0, 30.0, 0.0, 0.0, 0.0]
        g92 = [1.0, 2.0, 3.0, 0.0, 0.0, 0.0]
        ox, oy = gateway_util.rs274_effective_xy_offset(10.0, 20.0, 1.0, 2.0, 0.0)
        self.assertAlmostEqual(ox, 11.0)
        self.assertAlmostEqual(oy, 22.0)
        program = (5.0, 6.0, 7.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        self._assert_close(self._roundtrip(g5x, g92, 0.0, program), program[:6])

    def test_naive_sum_actually_deviates(self):
        # Guard the guard: prove the OLD model disagrees with the interp on
        # this input, so a regression to g5x+g92 cannot silently pass.
        g5x = [100.0, -50.0, 0.0, 0.0, 0.0, 0.0]
        g92 = [10.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        theta = 30.0
        c = self._canon(g5x, g92, theta)
        m = _RS274Translated.rotate_and_translate(
            c, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        naive_ox = g5x[0] + g92[0]
        self.assertGreater(abs(m[0] - naive_ox), 1.0)  # ~1.34 for 10mm @ 30°
        ox, _oy = gateway_util.rs274_effective_xy_offset(
            g5x[0], g5x[1], g92[0], g92[1], theta)
        self.assertAlmostEqual(m[0], ox, places=9)

    def test_randomized_sweep(self):
        import random
        rng = random.Random(0xC0FFEE)  # fixed seed — deterministic
        for _ in range(200):
            g5x = [rng.uniform(-500, 500) for _ in range(6)]
            g92 = [rng.uniform(-50, 50) for _ in range(6)]
            theta = rng.uniform(-180, 180)
            program = tuple(rng.uniform(-300, 300) for _ in range(6)) + (0.0, 0.0, 0.0)
            self._assert_close(
                self._roundtrip(g5x, g92, theta, program), program[:6])


class TestCanonicalToJointOrder(unittest.TestCase):
    """canonical_to_joint_order — the joint↔canonical re-indexing that the
    work_pos computation mixes up without it. Masks: bit0=X … bit8=W."""

    XYZBC = 0b0110111 & ~0b1000  # X Y Z B C = bits 0,1,2,4,5
    XYZAC = 0b0101111            # X Y Z A C = bits 0,1,2,3,5

    def test_xyzbc_rotary_slots(self):
        # Canonical g5x with B (slot 4) and C (slot 5) offsets → joint
        # slots 3 and 4. This exact case was the "Zero B does nothing" bug:
        # index-wise subtraction took B's offset from C's angle.
        g5x = [0.0, 0.0, -204.48, 0.0, -18.295, -26.755, 0.0, 0.0, 0.0]
        self.assertEqual(
            gateway_util.canonical_to_joint_order(g5x, self.XYZBC),
            [0.0, 0.0, -204.48, -18.295, -26.755])

    def test_xyzac_c_slot(self):
        g5x = [1.0, 2.0, 3.0, 4.0, 0.0, 6.0, 0.0, 0.0, 0.0]
        self.assertEqual(
            gateway_util.canonical_to_joint_order(g5x, self.XYZAC),
            [1.0, 2.0, 3.0, 4.0, 6.0])

    def test_lathe_xz(self):
        vals = [10.0, 99.0, 30.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        self.assertEqual(
            gateway_util.canonical_to_joint_order(vals, 0b101), [10.0, 30.0])

    def test_xyz_identity_prefix(self):
        vals = [1.0, 2.0, 3.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        self.assertEqual(
            gateway_util.canonical_to_joint_order(vals, 0b111), [1.0, 2.0, 3.0])

    def test_short_input_pads_zero(self):
        self.assertEqual(
            gateway_util.canonical_to_joint_order([1.0, 2.0], self.XYZBC),
            [1.0, 2.0, 0.0, 0.0, 0.0])

    def test_none_passthrough(self):
        self.assertIsNone(gateway_util.canonical_to_joint_order(None, 0b111))

    def test_work_pos_regression_xyzbc(self):
        # Full work_pos math for the observed live-session state: joints
        # [0,0,0,-18.295,-26.755], canonical g5x zeroing Z/B/C. Work B and C
        # must both read 0 after Zero B / Zero C.
        joints = [0.0, 0.0, 0.0, -18.295, -26.755]
        g5x = [0.0, 0.0, -204.48, 0.0, -18.295, -26.755, 0.0, 0.0, 0.0]
        g5x_j = gateway_util.canonical_to_joint_order(g5x, self.XYZBC)
        work = [j - o for j, o in zip(joints, g5x_j)]
        self.assertEqual(work, [0.0, 0.0, 204.48, 0.0, 0.0])


class TestTrtKins(unittest.TestCase):
    """Python twin of the TS kins mirror vs the compiled-C-oracle fixtures.

    kins_fixtures.gen.json is generated by scripts/gen_kins_fixtures.py
    from LinuxCNC v2.9.4 trtfuncs.c compiled via scripts/kins_oracle/ —
    the SAME case set that pins the TS mirror (kinsFixtures.test.ts), so
    the two mirrors cannot diverge without a red test somewhere.
    """

    TOL = 1e-9

    @classmethod
    def setUpClass(cls):
        import json
        path = os.path.join(os.path.dirname(__file__), "kins_fixtures.gen.json")
        with open(path) as f:
            cls.sets = json.load(f)["sets"]

    @staticmethod
    def _params(fixture_params):
        return {
            "x_rot_point": fixture_params["xRotPoint"],
            "y_rot_point": fixture_params["yRotPoint"],
            "z_rot_point": fixture_params["zRotPoint"],
            "x_offset": fixture_params["xOffset"],
            "y_offset": fixture_params["yOffset"],
            "z_offset": fixture_params["zOffset"],
            "tool_offset": fixture_params["toolOffset"],
        }

    def test_forward_matches_oracle(self):
        for s in self.sets:
            bc = s["kins"] == "xyzbc-trt"
            params = self._params(s["params"])
            for case in s["forward"]:
                got = gateway_util.trt_kins_forward(case["input"], params, bc=bc)
                for slot, (g, e) in enumerate(zip(got, case["expect"])):
                    self.assertLess(
                        abs(g - e), self.TOL,
                        f"{s['kins']}/{s['label']} joints={case['input']} slot {slot}: {g} vs {e}")

    def test_inverse_matches_oracle(self):
        for s in self.sets:
            bc = s["kins"] == "xyzbc-trt"
            params = self._params(s["params"])
            for case in s["inverse"]:
                got = gateway_util.trt_kins_inverse(case["input"], params, bc=bc)
                for jno, (g, e) in enumerate(zip(got, case["expect"])):
                    self.assertLess(
                        abs(g - e), self.TOL,
                        f"{s['kins']}/{s['label']} world={case['input']} joint {jno}: {g} vs {e}")

    def test_roundtrip(self):
        for s in self.sets:
            bc = s["kins"] == "xyzbc-trt"
            params = self._params(s["params"])
            for case in s["forward"]:
                world = gateway_util.trt_kins_forward(case["input"], params, bc=bc)
                joints = gateway_util.trt_kins_inverse(world, params, bc=bc)
                for g, e in zip(joints, case["input"]):
                    self.assertLess(abs(g - e), self.TOL)


class TestTrsrnKins(unittest.TestCase):
    """xyzacb_trsrn twin vs the compiled-C-oracle fixtures (TWP phase 3).

    Same contract as TestTrtKins: the trsrn_sets in kins_fixtures.gen.json
    are generated from the vendored upstream comp (master @493926b56c)
    compiled via scripts/kins_oracle/, and the SAME sets pin the TS mirror
    (kinsFixtures.test.ts TrsrnKins) — divergence is a red test somewhere.
    The 'spike-live-*' sets carry the exact geometry + plane values that
    were live-validated against the 2.9.4 spike captures.
    """

    TOL = 1e-9

    # fixture camelCase -> kins pin snake_case (the twins' param keys)
    _KEYMAP = {
        "yPivot": "y_pivot", "zPivot": "z_pivot",
        "xOffset": "x_offset", "yOffset": "y_offset",
        "yRotAxis": "y_rot_axis", "zRotAxis": "z_rot_axis",
        "nutAngle": "nut_angle", "toolOffset": "tool_offset_z",
        "preRot": "pre_rot", "primaryAngle": "primary_angle",
        "secondaryAngle": "secondary_angle",
    }

    @classmethod
    def setUpClass(cls):
        import json
        path = os.path.join(os.path.dirname(__file__), "kins_fixtures.gen.json")
        with open(path) as f:
            cls.sets = json.load(f)["trsrn_sets"]

    @classmethod
    def _params(cls, fixture_params):
        return {cls._KEYMAP[k]: v for k, v in fixture_params.items()}

    def test_forward_matches_oracle(self):
        for s in self.sets:
            params = self._params(s["params"])
            for case in s["forward"]:
                got = gateway_util.trsrn_kins_forward(case["input"], params, s["mode"])
                for slot, (g, e) in enumerate(zip(got, case["expect"])):
                    self.assertLess(
                        abs(g - e), self.TOL,
                        f"{s['label']}/m{s['mode']} joints={case['input']} slot {slot}: {g} vs {e}")

    def test_inverse_matches_oracle(self):
        for s in self.sets:
            params = self._params(s["params"])
            for case in s["inverse"]:
                got = gateway_util.trsrn_kins_inverse(case["input"], params, s["mode"])
                for jno, (g, e) in enumerate(zip(got, case["expect"])):
                    self.assertLess(
                        abs(g - e), self.TOL,
                        f"{s['label']}/m{s['mode']} world={case['input']} joint {jno}: {g} vs {e}")

    def test_roundtrip(self):
        for s in self.sets:
            params = self._params(s["params"])
            for case in s["forward"]:
                world = gateway_util.trsrn_kins_forward(case["input"], params, s["mode"])
                joints = gateway_util.trsrn_kins_inverse(world, params, s["mode"])
                for g, e in zip(joints, case["input"]):
                    self.assertLess(abs(g - e), self.TOL)


class TestTrsrnCapturePins(unittest.TestCase):
    """Live-capture golden pins for the trsrn twin's COORDINATE CONVENTIONS
    (TWP phase 3 close-out, 2026-08-20 task run of simple_example.ngc /
    capture-g536 on the fork): world side is TLO-INCLUSIVE stat.position;
    mode 1 folds TLO into the pivot via tool_offset_z; mode 2 ignores TLO
    entirely (motion applies it upstream of the kins in plane mode).
    The oracle fixtures pin the math — these pin the PLUMBING conventions
    the limit check and the client transform rely on.
    """

    GEO = {"nut_angle": 55.0, "y_pivot": 50.0, "z_pivot": 120.0,
           "x_offset": 0.0, "y_offset": 0.0,
           "y_rot_axis": -1000.0, "z_rot_axis": -2000.0}
    FRAME = {"pre_rot": -1.781762, "primary_angle": 130.2455,
             "secondary_angle": -40.8555}

    def test_mode2_end_state_and_tlo_ignored(self):
        geo = dict(self.GEO, **self.FRAME)
        joints = [1390.773, -379.602, -1279.861, 0.0, -40.855, 130.245]
        pos = [1609.597, -854.904, -571.098, 0.0, -40.855, 130.245]
        w = gateway_util.trsrn_kins_forward(joints, geo, 2)
        for i in range(3):
            self.assertAlmostEqual(w[i], pos[i], places=2)
        inv = gateway_util.trsrn_kins_inverse(pos, geo, 2)
        for i in range(3):
            self.assertAlmostEqual(inv[i], joints[i], places=2)
        # TLO param must be a no-op in mode 2 (capture: G43 h3=100 active,
        # forward(joints) matched stat.position with no TLO term).
        w_tlo = gateway_util.trsrn_kins_forward(
            joints, dict(geo, tool_offset_z=100.0), 2)
        for i in range(3):
            self.assertAlmostEqual(w_tlo[i], w[i], places=9)

    def test_mode1_tcp_window_needs_tlo_in_pivot(self):
        # G53.6 orient: world pinned (1300,-200,-1200) TLO-inclusive while
        # joints migrated to ~(1309.7,-371.6,-1230.2) (capture, 1 decimal).
        geo = dict(self.GEO, tool_offset_z=100.0)
        j = [1309.7, -371.6, -1230.2, 0.0, -40.855, 130.245]
        w = gateway_util.trsrn_kins_forward(j, geo, 1)
        self.assertAlmostEqual(w[0], 1300.0, delta=0.1)
        self.assertAlmostEqual(w[1], -200.0, delta=0.1)
        self.assertAlmostEqual(w[2], -1200.0, delta=0.1)
        # Without the TLO fold the same joints land tens of mm away.
        w0 = gateway_util.trsrn_kins_forward(j, dict(self.GEO), 1)
        self.assertGreater(abs(w0[1] + 200.0), 10.0)


class TestInsertKinsRelabels(unittest.TestCase):
    """W8 phantom-jump fix: a switchkins flip relabels the frame at a
    stationary pose, but the offline canon's post-flip segment starts at the
    PRE-flip position (no motion controller to resync against), bundling
    relabel + real entry move. insert_flip_relabels must insert the
    relabeled start vertex (joint-invariant across the flip), patch the next
    segment's start, and re-key every seq (doubled; inserts odd)."""

    GEO = TestTrsrnCapturePins.GEO
    FRAME = TestTrsrnCapturePins.FRAME
    TRSRN = {"type": "xyzacb-trsrn", "params": GEO}

    @staticmethod
    def _seg9(x, y, z):
        return (x, y, z, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

    def _flip_fixture(self, frames):
        # identity rapid (seq1) -> flip markers -> plane rapid (seq2)
        p0 = self._seg9(50.0, 0.0, 100.0)
        p1 = self._seg9(0.0, 0.0, 100.0)
        rapid = [(5, self._seg9(0, 0, 0), p0, None, 1),
                 (8, p0, p1, None, 2)]
        events = [(1, 2)]
        return rapid, events, p0, p1

    # ---- the relabel CARRY (post-g69 phantom, 2026-08-29) ----------------
    # A relabel re-expresses a POSITION; every axis the following blocks do
    # not command keeps the pre-flip number in the un-resynced offline
    # interpreter. Correcting only the post-flip START is what turned a
    # zero-length hold into 897 mm of invented travel.

    def _carry_fixture(self, tail_end=None):
        """identity rapid -> flip -> a tuple that HOLDS every axis."""
        p0 = self._seg9(50.0, 0.0, 100.0)
        tail = p0 if tail_end is None else tail_end
        rapid = [(5, self._seg9(0, 0, 0), p0, None, 1),
                 (8, p0, tail, None, 2)]
        frames = [(1,) + tuple(self.FRAME[k] for k in
                               ("pre_rot", "primary_angle", "secondary_angle"))]
        return rapid, [(1, 2)], frames, p0

    def test_flip_into_a_held_segment_keeps_it_zero_length(self):
        # The g69-tail shape: the post-flip block commands only an axis that
        # is already at its target, so canon records start == end. Relabeling
        # the start alone manufactured the phantom; both ends must move.
        rapid, events, frames, p0 = self._carry_fixture()
        _f, r2, _e, _fr, _w, brks, unres, carry = \
            gateway_util.insert_flip_relabels(
                [], rapid, events, frames, [], self.TRSRN, unit_scale=1.0)
        self.assertEqual((unres, len(brks)), (0, 1))
        tail = [t for t in r2 if t[4] == 4][0]
        self.assertNotEqual(tail[1], p0)          # start relabeled
        for i in range(6):                        # and STILL zero length
            self.assertAlmostEqual(tail[2][i], tail[1][i], places=9)
        self.assertGreaterEqual(carry, 1)         # and it is reported

    def test_carry_retires_per_axis_on_the_first_commanded_move(self):
        # X is commanded away, Y/Z are held: X takes its raw value, Y/Z carry.
        tail_end = self._seg9(-25.0, 0.0, 100.0)
        rapid, events, frames, p0 = self._carry_fixture(tail_end)
        _f, r2, _e, _fr, _w, _b, unres, _c = \
            gateway_util.insert_flip_relabels(
                [], rapid, events, frames, [], self.TRSRN, unit_scale=1.0)
        self.assertEqual(unres, 0)
        tail = [t for t in r2 if t[4] == 4][0]
        self.assertAlmostEqual(tail[2][0], tail_end[0], places=9)   # retired
        for i in (1, 2):                                            # carried
            self.assertAlmostEqual(tail[2][i] - tail[1][i],
                                   tail_end[i] - p0[i], places=9)

    def test_carry_survives_a_g43_tlo_change_on_a_held_axis(self):
        # The "G43-retires-carry" ledger edge, closed by pin: a G43 between
        # carry establishment and a later held tuple changes the tuple's
        # tlo, and the canon's lo-peel shifts its RAW z by the same delta
        # so the WORLD pose is unchanged. _retire compares in world with
        # the tuple's own tlo, so the held axis must stay carried — both
        # ends corrected, zero length preserved — never spuriously retired.
        p0 = self._seg9(50.0, 0.0, 100.0)
        p0_g43 = self._seg9(50.0, 0.0, 80.0)      # same world z: 80 + 20
        rapid = [(5, self._seg9(0, 0, 0), p0, None, 1),
                 (8, p0, p0, None, 2),                    # held (tlo 0)
                 (9, p0_g43, p0_g43, (0.0, 0.0, 20.0), 3)]  # held, after G43
        frames = [(1,) + tuple(self.FRAME[k] for k in
                               ("pre_rot", "primary_angle", "secondary_angle"))]
        _f, r2, _e, _fr, _w, _b, unres, carry = \
            gateway_util.insert_flip_relabels(
                [], rapid, [(1, 2)], frames, [], self.TRSRN, unit_scale=1.0)
        self.assertEqual(unres, 0)
        held = [t for t in r2 if t[4] == 4][0]
        after = [t for t in r2 if t[4] == 6][0]
        for i in range(6):                        # still zero length
            self.assertAlmostEqual(after[2][i], after[1][i], places=9)
        for i in range(3):                        # same correction as before the G43
            self.assertAlmostEqual(after[2][i] - p0_g43[i], held[2][i] - p0[i], places=9)
        self.assertGreaterEqual(carry, 2)

    def test_carry_retires_across_a_g43_when_the_axis_is_commanded(self):
        # Same shape, but the post-G43 tuple really moves Z (raw delta is
        # not the tlo delta): Z retires and takes its raw value.
        p0 = self._seg9(50.0, 0.0, 100.0)
        p0_g43 = self._seg9(50.0, 0.0, 80.0)
        moved = self._seg9(50.0, 0.0, 70.0)       # world 90: commanded
        rapid = [(5, self._seg9(0, 0, 0), p0, None, 1),
                 (8, p0, p0, None, 2),
                 (9, p0_g43, moved, (0.0, 0.0, 20.0), 3)]
        frames = [(1,) + tuple(self.FRAME[k] for k in
                               ("pre_rot", "primary_angle", "secondary_angle"))]
        _f, r2, _e, _fr, _w, _b, unres, _c = \
            gateway_util.insert_flip_relabels(
                [], rapid, [(1, 2)], frames, [], self.TRSRN, unit_scale=1.0)
        self.assertEqual(unres, 0)
        after = [t for t in r2 if t[4] == 6][0]
        self.assertAlmostEqual(after[2][2], moved[2], places=9)    # Z retired: raw
        for i in (0, 1):                                            # X/Y still carried
            self.assertAlmostEqual(after[2][i] - after[1][i], moved[i] - p0_g43[i], places=9)

    def test_a_recommand_to_the_same_number_does_not_resurrect_the_carry(self):
        # Retirement compares against the FIXED anchor, never a running
        # position: once X has left, a later block putting X back on the
        # anchor value must not pick the correction up again.
        p0 = self._seg9(50.0, 0.0, 100.0)
        moved = self._seg9(-25.0, 0.0, 100.0)
        rapid = [(5, self._seg9(0, 0, 0), p0, None, 1),
                 (8, p0, moved, None, 2),
                 (9, moved, p0, None, 3)]
        frames = [(1,) + tuple(self.FRAME[k] for k in
                               ("pre_rot", "primary_angle", "secondary_angle"))]
        _f, r2, _e, _fr, _w, _b, unres, _c = \
            gateway_util.insert_flip_relabels(
                [], rapid, [(1, 2)], frames, [], self.TRSRN, unit_scale=1.0)
        self.assertEqual(unres, 0)
        back = [t for t in r2 if t[4] == 6][0]
        self.assertAlmostEqual(back[2][0], p0[0], places=9)

    def test_relabel_never_manufactures_motion(self):
        # The invariant, as a property over every fixture shape in this class:
        # an axis whose RAW delta is zero has a zero delta afterwards too.
        for tail_end in (None, self._seg9(-25.0, 0.0, 100.0),
                         self._seg9(50.0, 12.0, 100.0)):
            rapid, events, frames, _p0 = self._carry_fixture(tail_end)
            raw = {t[4] * 2: (t[1], t[2]) for t in rapid}
            _f, r2, _e, _fr, _w, _b, unres, _c = \
                gateway_util.insert_flip_relabels(
                    [], rapid, events, frames, [], self.TRSRN, unit_scale=1.0)
            self.assertEqual(unres, 0)
            for t in r2:
                if t[4] not in raw:
                    continue          # inserted relabel vertex
                r_s, r_e = raw[t[4]]
                for i in range(6):
                    if abs(r_e[i] - r_s[i]) < 1e-12:
                        self.assertAlmostEqual(t[2][i], t[1][i], places=9,
                                               msg=f"axis {i} gained motion")

    def test_unresolved_flip_drops_the_carry_and_counts_it(self):
        # A frameless type-2 side cannot be evaluated: never guess — the raw
        # segment is kept, the carry is dropped, and the count rides out.
        rapid, events, _frames, _p0 = self._carry_fixture()
        _f, r2, _e, _fr, _w, brks, unres, carry = \
            gateway_util.insert_flip_relabels(
                [], rapid, events, [], [], self.TRSRN, unit_scale=1.0)
        self.assertEqual((unres, brks, carry), (1, set(), 0))
        self.assertEqual([t[1] for t in r2], [t[1] for t in rapid])

    def test_trsrn_flip_inserts_joint_invariant_relabel(self):
        rapid, events, p0, _p1 = self._flip_fixture(True)
        frames = [(1,) + tuple(self.FRAME[k] for k in
                               ("pre_rot", "primary_angle", "secondary_angle"))]
        feed2, rapid2, ev2, fr2, _w2, brks, unres, _carry = gateway_util.insert_flip_relabels(
            [], rapid, events, frames, [], self.TRSRN, unit_scale=1.0)
        self.assertEqual(unres, 0)
        self.assertEqual(len(rapid2), 3)
        self.assertEqual(feed2, [])
        # seqs doubled; the insert takes the odd seq between the pair
        self.assertEqual([t[4] for t in rapid2], [2, 3, 4])
        self.assertEqual(brks, {3})
        self.assertEqual(ev2, [(2, 2)])
        self.assertEqual(fr2[0][0], 2)
        ins = rapid2[1]
        self.assertEqual(ins[1], ins[2], "relabel vertex is zero-length")
        # The physical property: joints under the OLD side at the pre-flip
        # pose == joints under the NEW side at the relabeled pose.
        j_old = gateway_util.trsrn_kins_inverse(list(p0[:6]), dict(self.GEO), 0)
        j_new = gateway_util.trsrn_kins_inverse(
            list(ins[2][:6]), dict(self.GEO, **self.FRAME), 2)
        for a, b in zip(j_old, j_new):
            self.assertAlmostEqual(a, b, places=6)
        # ...and the next segment now starts at the relabeled pose.
        self.assertEqual(rapid2[2][1], ins[2])
        # The relabel is a real displacement here, not a degenerate skip.
        self.assertGreater(
            max(abs(ins[2][i] - p0[i]) for i in range(3)), 1.0)

    def test_seeded_start_skips_k0_correction_when_labels_match(self):
        # Fifth input: a parse under PARKED TOOL kins carries a synthetic
        # seed event/frame at seq -1 and start_type/start_frame naming the
        # live labeling. The canon start is ALREADY expressed in it, so
        # the k=0 correction must be an identity (it used to convert FROM
        # a hardcoded type 0 — wrong the moment the parse KNOWS better).
        p0 = self._seg9(50.0, 0.0, 100.0)
        rapid = [(5, self._seg9(0, 0, 0), p0, None, 1)]
        fv = tuple(self.FRAME[k] for k in
                   ("pre_rot", "primary_angle", "secondary_angle"))
        _f, r2, _e, _fr, _w2, brks, unres, _carry = gateway_util.insert_flip_relabels(
            [], rapid, [(-1, 2)], [(-1,) + fv], [], self.TRSRN,
            unit_scale=1.0, start_type=2, start_frame=fv)
        self.assertEqual((len(r2), brks, unres), (1, set(), 0))
        self.assertEqual(tuple(r2[0][1]), rapid[0][1],
                         "start already in the live labeling — untouched")

    def test_seeded_start_converts_from_live_labeling(self):
        # The program's own pre-motion marker returns to identity (a
        # leading g69) while the machine is parked in TOOL kins: the k=0
        # correction must convert the start FROM the seed labeling TO the
        # program's — joint-invariant across the relabel.
        start2 = self._seg9(50.0, 0.0, 100.0)   # expressed in TOOL labeling
        rapid = [(5, start2, self._seg9(0, 0, 100.0), None, 1)]
        fv = tuple(self.FRAME[k] for k in
                   ("pre_rot", "primary_angle", "secondary_angle"))
        _f, r2, _e, _fr, _w2, _brks, unres, _carry = gateway_util.insert_flip_relabels(
            [], rapid, [(-1, 2), (0, 0)], [(-1,) + fv], [], self.TRSRN,
            unit_scale=1.0, start_type=2, start_frame=fv)
        self.assertEqual(unres, 0)
        patched = list(r2[0][1][:6])
        j_seed = gateway_util.trsrn_kins_inverse(
            list(start2[:6]), dict(self.GEO, **self.FRAME), 2)
        j_new = gateway_util.trsrn_kins_inverse(list(patched), dict(self.GEO), 0)
        for a, b in zip(j_seed, j_new):
            self.assertAlmostEqual(a, b, places=6)
        self.assertGreater(
            max(abs(patched[i] - start2[i]) for i in range(3)), 1.0,
            "the relabel is a real displacement in this fixture")

    def test_frameless_type2_flip_is_unresolved_not_guessed(self):
        rapid, events, _p0, _p1 = self._flip_fixture(False)
        feed2, rapid2, _ev2, _fr2, _w2, brks, unres, _carry = gateway_util.insert_flip_relabels(
            [], rapid, events, [], [], self.TRSRN, unit_scale=1.0)
        self.assertEqual(unres, 1)
        self.assertEqual(len(rapid2), 2, "no vertex may be invented")
        self.assertEqual(brks, set())
        self.assertEqual(rapid2[1][1], rapid2[0][2],
                         "unresolved flip keeps the raw start")

    def test_unknown_family_is_unresolved(self):
        rapid, events, _p0, _p1 = self._flip_fixture(True)
        cfg = {"type": "5axiskins", "params": {}}
        _f, rapid2, _e, _fr, _w2, brks, unres, _carry = gateway_util.insert_flip_relabels(
            [], rapid, events, [], [], cfg, unit_scale=1.0)
        self.assertEqual((len(rapid2), brks, unres), (2, set(), 1))

    def test_no_events_is_passthrough_with_doubled_seqs(self):
        rapid = [(5, self._seg9(0, 0, 0), self._seg9(1, 0, 0), None, 1)]
        feed = [(6, self._seg9(1, 0, 0), self._seg9(2, 0, 0), 0.1, None, 2)]
        f2, r2, e2, fr2, _w2, brks, unres, _carry = gateway_util.insert_flip_relabels(
            feed, rapid, [], [], [], self.TRSRN, unit_scale=1.0)
        self.assertEqual(([t[5] for t in f2], [t[4] for t in r2]), ([4], [2]))
        self.assertEqual((e2, fr2, brks, unres), ([], [], set(), 0))

    def test_trt_flip_and_feed_next_start_patch(self):
        # xyzac-trt, no identity_first: type 0 IS the world kins. Flip
        # world->identity with the next segment a FEED: the relabel vertex
        # still lands in the rapid stream (by seq), and the FEED's start is
        # patched. Pivot geometry chosen so the relabel is a real jump.
        cfg = {"type": "xyzac-trt",
               "params": {"y_rot_point": 30.0, "z_rot_point": -40.0}}
        w_end = (10.0, 20.0, -5.0, 30.0, 0.0, 45.0)  # A=30 C=45: tilted pose
        rapid = [(4, self._seg9(0, 0, 0), w_end + (0.0, 0.0, 0.0), None, 1)]
        feed = [(7, w_end + (0.0, 0.0, 0.0), self._seg9(0, 0, 50) , 0.1, None, 2)]
        events = [(1, 1)]  # flip to type 1 = identity on plain sparm
        f2, r2, _e2, _fr2, _w2, brks, unres, _carry = gateway_util.insert_flip_relabels(
            feed, rapid, events, [], [], cfg, unit_scale=1.0)
        self.assertEqual(unres, 0)
        self.assertEqual(len(r2), 2, "relabel vertex inserted into rapid")
        ins = r2[1]
        self.assertEqual(ins[4], 3)
        self.assertEqual(brks, {3})
        # identity side: world == joints, so the relabeled pose must equal
        # the trt inverse of the pre-flip world pose (canonical 6-slot).
        j5 = gateway_util.trt_kins_inverse(list(w_end), dict(cfg["params"]))
        expect = [j5[0], j5[1], j5[2], j5[3], 0.0, j5[4]]
        for i in range(6):
            self.assertAlmostEqual(ins[2][i], expect[i], places=9)
        self.assertEqual(f2[0][1], ins[2], "feed start patched to the relabel")
        self.assertGreater(max(abs(ins[2][i] - w_end[i]) for i in range(3)), 1.0)

    def test_preamble_marker_patches_first_segment_start(self):
        # W3 P2 (the 962 mm phantom): every marker fires BEFORE the first
        # recorded segment (a preamble remap, or the first move suppressed
        # into a ustart vertex) — no k-loop flip exists, yet the first
        # tuple's start is still the STARTUP-labeled initcode pose. The
        # k=0 correction must re-express it in the governing labeling.
        # FEED-first on purpose: feeds are never suppressed, so this is
        # the general class that P1's ustart vertex does not absorb.
        p0 = self._seg9(50.0, 0.0, 100.0)
        p1 = self._seg9(0.0, 0.0, 100.0)
        feed = [(7, p0, p1, 0.1, None, 1)]
        events = [(0, 2)]   # marker at seq 0 governs seq 1
        frames = [(0,) + tuple(self.FRAME[k] for k in
                               ("pre_rot", "primary_angle", "secondary_angle"))]
        f2, r2, _e2, _fr2, _w2, brks, unres, _carry = gateway_util.insert_flip_relabels(
            feed, [], events, frames, [], self.TRSRN, unit_scale=1.0)
        self.assertEqual((unres, len(f2), len(r2), brks), (0, 1, 0, set()))
        # No vertex inserted — the start is PATCHED in place: joints under
        # the new labeling at the patched start == joints under startup
        # (type 0 = identity: joints == world) at the raw start.
        patched = f2[0][1]
        self.assertNotEqual(patched, p0)
        j_new = gateway_util.trsrn_kins_inverse(
            list(patched[:6]), dict(self.GEO, **self.FRAME), 2)
        for a, b in zip(j_new, p0[:6]):
            self.assertAlmostEqual(a, b, places=6)
        # The END is carried, per axis. This tuple commands X (50 -> 0) but
        # HOLDS Y and Z, and a held axis keeps the interpreter's stale
        # pre-relabel number — which after the relabel denotes a DIFFERENT
        # physical place. So X takes its raw commanded value (it means what
        # it says in the new labeling) while Y and Z carry the correction.
        # The old assertion here ("the end is untouched") pinned the
        # incomplete behaviour: leaving held axes raw is what manufactured
        # the 897 mm post-g69 phantom out of a zero-length hold.
        self.assertAlmostEqual(f2[0][2][0], p1[0], places=9)   # X: commanded
        self.assertNotAlmostEqual(f2[0][2][1], p1[1], places=6)  # Y: carried
        self.assertNotAlmostEqual(f2[0][2][2], p1[2], places=6)  # Z: carried
        # The carry is the SAME displacement the start got, so the segment's
        # held axes keep exactly their raw delta (here: zero).
        for i in (1, 2):
            self.assertAlmostEqual(f2[0][2][i] - f2[0][1][i],
                                   p1[i] - p0[i], places=9)
        # The phantom class this kills: the raw start was ~a machine-frame
        # jump away from where the segment really begins.
        self.assertGreater(max(abs(patched[i] - p0[i]) for i in range(3)), 1.0)

    def test_preamble_marker_without_twin_is_unresolved(self):
        p0 = self._seg9(50.0, 0.0, 100.0)
        rapid = [(7, p0, self._seg9(0, 0, 100), None, 1)]
        _f2, r2, _e2, _fr2, _w2, brks, unres, _carry = gateway_util.insert_flip_relabels(
            [], rapid, [(0, 2)], [], [], {"type": "5axiskins", "params": {}},
            unit_scale=1.0)
        self.assertEqual((unres, brks), (1, set()))
        self.assertEqual(r2[0][1], p0, "unresolved keeps the raw start")

    def test_preamble_marker_skips_ustart_first_tuple(self):
        # merged[0] is a suppressed-first-move endpoint (W3 P1): its start
        # is a synthetic copy of its end — patching it would fabricate a
        # segment out of a zero-length vertex.
        p1 = self._seg9(0.0, 0.0, 100.0)
        rapid = [(7, p1, p1, None, 1)]
        frames = [(0,) + tuple(self.FRAME[k] for k in
                               ("pre_rot", "primary_angle", "secondary_angle"))]
        _f2, r2, _e2, _fr2, _w2, brks, unres, _carry = gateway_util.insert_flip_relabels(
            [], rapid, [(0, 2)], frames, [], self.TRSRN, unit_scale=1.0,
            ustart_seqs={1})
        self.assertEqual((unres, brks), (0, set()))
        self.assertEqual(r2[0][1], r2[0][2], "zero length preserved")
        self.assertEqual(r2[0][1], p1)

    def test_degenerate_flip_at_neutral_pose_inserts_nothing(self):
        # trt flip at A=0 C=0 with no offsets: world == joints on both sides,
        # the relabel lands exactly on the pre-flip pose — no vertex, no brk.
        cfg = {"type": "xyzac-trt", "params": {}}
        rapid = [(4, self._seg9(0, 0, 0), self._seg9(10, 0, 5), None, 1),
                 (8, self._seg9(10, 0, 5), self._seg9(20, 0, 5), None, 2)]
        events = [(1, 1)]
        _f2, r2, _e2, _fr2, _w2, brks, unres, _carry = gateway_util.insert_flip_relabels(
            [], rapid, events, [], [], cfg, unit_scale=1.0)
        self.assertEqual((len(r2), brks, unres), (2, set(), 0))

    @staticmethod
    def _basis(g5x_xyz, g92=(0.0,) * 9, rot=0.0):
        return (tuple(g5x_xyz) + (0.0,) * 6, tuple(g92), rot)

    def test_epoch_only_flip_inserts_identity_relabel(self):
        # G54 -> G59 fixture switch, no kins involved: the machine does not
        # move, so the relabel is the pre-flip endpoint VERBATIM — but the
        # vertex must exist (its epoch differs, so extraction re-expresses
        # the pose under the new basis). Twins must never be consulted.
        p0 = self._seg9(50.0, 0.0, 100.0)
        p1 = self._seg9(0.0, 0.0, 100.0)
        rapid = [(4, self._seg9(0, 0, 0), p0, None, 1),
                 (8, p0, p1, None, 2)]
        wcs = [(0, 1, self._basis((51.2, -7.9, -55.1))),
               (1, 6, self._basis((63.4, -33.7, -31.1)))]
        f2, r2, _e2, _fr2, w2, brks, unres, _carry = gateway_util.insert_flip_relabels(
            [], rapid, [], [], wcs, {"type": "not-a-family"}, unit_scale=1.0)
        self.assertEqual((unres, len(r2), f2), (0, 3, []))
        ins = r2[1]
        self.assertEqual(ins[4], 3)
        self.assertEqual(brks, {3})
        self.assertEqual(ins[1], p0, "identity relabel — same machine pose")
        self.assertEqual(ins[2], p0)
        self.assertEqual(r2[2][1], p0, "next start already there — unchanged")
        self.assertEqual([w[0] for w in w2], [0, 2], "wcs events re-keyed")

    def test_combined_kins_and_epoch_flip_gets_one_vertex(self):
        # TWP G53.x switches fixture AND kins back-to-back: ONE inserted
        # vertex, twin-relabeled pose (epoch handling lives in extraction).
        rapid, events, p0, _p1 = self._flip_fixture(True)
        frames = [(1,) + tuple(self.FRAME[k] for k in
                               ("pre_rot", "primary_angle", "secondary_angle"))]
        wcs = [(0, 1, self._basis((0, 0, 0))),
               (1, 6, self._basis((10, 20, 30)))]
        _f2, r2, _e2, _fr2, _w2, brks, unres, _carry = gateway_util.insert_flip_relabels(
            [], rapid, events, frames, wcs, self.TRSRN, unit_scale=1.0)
        self.assertEqual((unres, len(r2), len(brks)), (0, 3, 1))
        self.assertNotEqual(r2[1][2], p0, "kins flip relabels the pose")

    def test_single_epoch_and_no_kins_returns_early(self):
        rapid = [(4, self._seg9(0, 0, 0), self._seg9(1, 0, 0), None, 1)]
        wcs = [(0, 1, self._basis((5, 5, 5)))]
        _f2, r2, _e2, _fr2, w2, brks, unres, _carry = gateway_util.insert_flip_relabels(
            [], rapid, [], [], wcs, None, unit_scale=1.0)
        self.assertEqual((len(r2), brks, unres), (1, set(), 0))
        self.assertEqual(w2, [(0, 1, wcs[0][2])], "seqs doubled, values kept")

    # ---- W2 P2: seed from the true canon start, not the previous end ----
    # The interpreter's `lo` tracks through canon-SUPPRESSED moves (a G43
    # shift, a deduped first move), so when one sits between the pre-flip
    # tuple and the flip, the next tuple's START — not the previous tuple's
    # END — is where the relabel physically happens. These fixtures make the
    # two diverge and pin the seed choice.

    def test_kins_flip_seeds_from_true_canon_start_not_prev_end(self):
        p0 = self._seg9(50.0, 0.0, 100.0)
        p0_shift = self._seg9(50.0, 0.0, 130.0)   # suppressed +30 Z shift
        p1 = self._seg9(0.0, 0.0, 100.0)
        rapid = [(5, self._seg9(0, 0, 0), p0, None, 1),
                 (8, p0_shift, p1, None, 2)]      # canon start ≠ prev end
        events = [(1, 2)]
        frames = [(1,) + tuple(self.FRAME[k] for k in
                               ("pre_rot", "primary_angle", "secondary_angle"))]
        _f2, r2, _e2, _fr2, _w2, brks, unres, _carry = gateway_util.insert_flip_relabels(
            [], rapid, events, frames, [], self.TRSRN, unit_scale=1.0)
        self.assertEqual((unres, len(r2), brks), (0, 3, {3}))
        ins = r2[1]
        # Joint invariance must hold against the TRUE start (the shifted
        # pose), not the stale previous end.
        j_true = gateway_util.trsrn_kins_inverse(
            list(p0_shift[:6]), dict(self.GEO), 0)
        j_ins = gateway_util.trsrn_kins_inverse(
            list(ins[2][:6]), dict(self.GEO, **self.FRAME), 2)
        for a, b in zip(j_true, j_ins):
            self.assertAlmostEqual(a, b, places=6)
        # ...and it must DIFFER from what a prev-end seed would produce.
        j_stale = gateway_util.trsrn_kins_inverse(list(p0[:6]), dict(self.GEO), 0)
        self.assertGreater(max(abs(a - b) for a, b in zip(j_stale, j_ins)), 1.0)
        self.assertEqual(r2[2][1], ins[2], "next start patched to the relabel")

    def test_epoch_only_flip_seeds_from_true_canon_start(self):
        p0 = self._seg9(50.0, 0.0, 100.0)
        p0_shift = self._seg9(50.0, 0.0, 130.0)
        p1 = self._seg9(0.0, 0.0, 100.0)
        rapid = [(4, self._seg9(0, 0, 0), p0, None, 1),
                 (8, p0_shift, p1, None, 2)]
        wcs = [(0, 1, self._basis((51.2, -7.9, -55.1))),
               (1, 6, self._basis((63.4, -33.7, -31.1)))]
        _f2, r2, _e2, _fr2, _w2, brks, unres, _carry = gateway_util.insert_flip_relabels(
            [], rapid, [], [], wcs, {"type": "not-a-family"}, unit_scale=1.0)
        self.assertEqual((unres, len(r2), brks), (0, 3, {3}))
        ins = r2[1]
        self.assertEqual(ins[1], p0_shift, "relabel = true canon start")
        self.assertEqual(ins[2], p0_shift)
        self.assertEqual(r2[2][1], p0_shift, "next start untouched")

    def test_kins_flip_unpeels_with_next_segments_tlo(self):
        # A G43 change hides at the flip boundary: prev peeled with tlo 50,
        # nxt with tlo 20 — the same PHYSICAL pose, different stored coords.
        # The seed must un-peel nxt's start with nxt's OWN tlo; mixing
        # prev's tlo would shift the pose by the 30-unit delta. trt
        # world→identity at a tilted pose makes the twin path exercise the
        # TLO fold on the world side.
        cfg = {"type": "xyzac-trt",
               "params": {"y_rot_point": 30.0, "z_rot_point": -40.0}}
        w_tilt = (10.0, 20.0, -5.0, 30.0, 0.0, 45.0)
        w_tilt_n = (10.0, 20.0, 25.0, 30.0, 0.0, 45.0)  # z: -5+50 = 25+20
        rapid = [(4, self._seg9(0, 0, 0), w_tilt + (0.0,) * 3,
                  (0.0, 0.0, 50.0), 1),
                 (8, w_tilt_n + (0.0,) * 3, self._seg9(0, 0, 50),
                  (0.0, 0.0, 20.0), 2)]
        events = [(1, 1)]  # flip to identity
        _f2, r2, _e2, _fr2, _w2, brks, unres, _carry = gateway_util.insert_flip_relabels(
            [], rapid, events, [], [], cfg, unit_scale=1.0)
        self.assertEqual((unres, len(r2), brks), (0, 3, {3}))
        ins = r2[1]
        # Expected: inverse of the physical pose (world z = 25 + 20 = 45)
        # under the world side with tool_offset 20 folded, re-peeled by 20.
        j5 = gateway_util.trt_kins_inverse(
            [10.0, 20.0, 45.0, 30.0, 0.0, 45.0],
            {"y_rot_point": 30.0, "z_rot_point": -40.0, "tool_offset": 20.0})
        expect = [j5[0], j5[1], j5[2] - 20.0, j5[3], 0.0, j5[4]]
        for i in range(6):
            self.assertAlmostEqual(ins[2][i], expect[i], places=9)


class TestEventBoundaryIndices(unittest.TestCase):
    """Schema 8 RDP anchors at tlo_events boundaries (both sides, like
    mode_boundary_indices), keyed on the resolved per-segment event index."""

    def test_boundary_anchors_both_vertices(self):
        seqs = [1, 2, 3, 4, 5]
        events = [(2, 0, 0, 22, 3)]        # governs seq > 2
        self.assertEqual(gateway_util.event_boundary_indices(seqs, events), {1, 2})

    def test_no_events_or_no_seqs(self):
        self.assertEqual(gateway_util.event_boundary_indices([1, 2], []), set())
        self.assertEqual(gateway_util.event_boundary_indices([], [(1, 0, 0, 1, -1)]), set())

    def test_two_events_two_boundaries_same_seq_last_wins(self):
        seqs = [1, 2, 3, 4, 5, 6]
        events = [(2, 0, 0, 22, -1), (2, 0, 0, 22, 3), (4, 0, 0, 0, 3)]
        # index 1 governs 3..4 (last row at seq 2), index 2 governs 5..6
        self.assertEqual(gateway_util.event_boundary_indices(seqs, events), {1, 2, 3, 4})


class TestShouldShipAbc(unittest.TestCase):
    """W2 P3 ship condition: abc rides the wire whenever the tool-vs-work
    pose depends on it. The row that matters most is the TWP defect this
    replaced: constant RAW tilt held in fixture rotary offsets → the
    per-epoch peel zeroes the peeled stream → the old sweep test said 'no
    rotary' and the client drew the plane flat."""

    Z = (0.0, 0.0, 0.0)

    def test_all_zero_no_markers_does_not_ship(self):
        self.assertFalse(gateway_util.should_ship_abc(
            False, [self.Z, self.Z], [self.Z, self.Z]))

    def test_empty_streams_do_not_ship(self):
        self.assertFalse(gateway_util.should_ship_abc(False, [], []))

    def test_kins_markers_ship_even_all_zero(self):
        self.assertTrue(gateway_util.should_ship_abc(
            True, [self.Z], [self.Z]))

    def test_peeled_sweep_ships(self):
        self.assertTrue(gateway_util.should_ship_abc(
            False, [self.Z, self.Z], [self.Z, (5.0, 0.0, 0.0)]))

    def test_constant_raw_tilt_with_peeled_zero_MUST_ship(self):
        # THE fixture-offset case: raw abc constant at the TWP tilt, peeled
        # stream identically zero (G54 carries the rotaries).
        tilt = (19.05, -40.855498, 130.245477)
        self.assertTrue(gateway_util.should_ship_abc(
            False, [tilt, tilt, tilt], [self.Z, self.Z, self.Z]))

    def test_any_nonzero_peeled_value_ships(self):
        # Nonzero PEELED values must ship however constant (schema 5: a
        # live-rebased parked rotary under a nonzero fixture offset peels
        # to a constant nonzero — a client without the channel zero-fills
        # and re-adds the offset, reconstructing the wrong pose). Also
        # covers the epoch-differing-offsets case (varying ⇒ nonzero).
        self.assertTrue(gateway_util.should_ship_abc(
            False, [self.Z, self.Z], [(-10.0, 0.0, 0.0), (-10.0, 0.0, 0.0)]))
        self.assertTrue(gateway_util.should_ship_abc(
            False, [self.Z, self.Z], [(-10.0, 0.0, 0.0), (-20.0, 0.0, 0.0)]))

    def test_raw_accepts_one_shot_generator(self):
        raw = ((v, 0.0, 0.0) for v in (0.0, 0.0, 3.0, 0.0))
        self.assertTrue(gateway_util.should_ship_abc(False, raw, []))

    def test_sub_eps_noise_does_not_ship(self):
        n = (1e-12, -1e-12, 5e-13)
        self.assertFalse(gateway_util.should_ship_abc(False, [n, n], [n, n]))


class TestLineTrustMachinery(unittest.TestCase):
    """W2 P6 per-point line trust: classification, stream compatibility,
    and marked-subroutine span resolution."""

    SRC = "\n".join([
        "G0 X0 Y0",            # 1 rapid
        "G1 X10 F200",         # 2 feed
        "(comment only)",      # 3 none
        "X20 Y5",              # 4 either (modal axis words)
        "G10 L2 P1 X0",        # 5 none (settings-only axis words)
        "G81 X1 Y1 Z-2 R1",    # 6 either (canned: rapids AND feeds)
        "G28",                 # 7 rapid
        "M6 T3",               # 8 none
        "G2 X0 I5",            # 9 feed
    ])

    def test_classification(self):
        cls = gateway_util.classify_motion_lines(self.SRC)
        L = gateway_util
        self.assertEqual(cls, [
            L.LINE_RAPID, L.LINE_FEED, L.LINE_NONE, L.LINE_EITHER,
            L.LINE_NONE, L.LINE_EITHER, L.LINE_RAPID, L.LINE_NONE,
            L.LINE_FEED])

    def test_stream_compatibility(self):
        cls = gateway_util.classify_motion_lines(self.SRC)
        # A FEED point on the rapid-only line 1 is a colliding sub number.
        self.assertEqual(
            gateway_util.line_trust_flags([1, 2, 4, 6], cls, is_rapid_stream=False),
            [0, 1, 1, 1])
        # A RAPID point on the feed-only line 2 likewise.
        self.assertEqual(
            gateway_util.line_trust_flags([1, 2, 4, 7], cls, is_rapid_stream=True),
            [1, 0, 1, 1])

    def test_out_of_range_and_cannot_move_untrusted(self):
        cls = gateway_util.classify_motion_lines(self.SRC)
        self.assertEqual(
            gateway_util.line_trust_flags([0, 3, 5, 8, 99], cls, False),
            [0, 0, 0, 0, 0])

    def test_sub_indices_strict_seq_and_nesting(self):
        events = [(2, "toolchange"), (5, "probe"), (7, None), (9, None)]
        idx = {"toolchange": 0, "probe": 1}
        # Marker at seq N governs points with seq > N (strict).
        self.assertEqual(
            gateway_util.resolve_sub_indices([1, 2, 3, 6, 8, 10], events, idx),
            [0xff, 0xff, 0, 1, 0, 0xff])

    def test_sub_indices_unbalanced_end_pops_nothing(self):
        self.assertEqual(
            gateway_util.resolve_sub_indices([1, 5], [(2, None)], {}),
            [0xff, 0xff])

    def test_parse_sub_marker(self):
        self.assertEqual(gateway_util.parse_sub_marker("WEBUI_SUB=tool_touch_off"),
                         ("start", "tool_touch_off", None))
        # W4: whitespace splits the optional CALLER token off the name —
        # names are single tokens now (no shipped marker ever used spaces).
        self.assertEqual(
            gateway_util.parse_sub_marker("WEBUI_SUB=g533remap CALLER=g53.3"),
            ("start", "g533remap", "g53.3"))
        self.assertEqual(
            gateway_util.parse_sub_marker(" WEBUI_SUB = square  caller=M6 "),
            ("start", "square", "M6"))
        self.assertEqual(gateway_util.parse_sub_marker(" WEBUI_SUB = g53x core "),
                         ("start", "g53x", None))
        self.assertEqual(gateway_util.parse_sub_marker("WEBUI_SUB_END"),
                         ("end", None, None))
        self.assertIsNone(gateway_util.parse_sub_marker("WEBUI_KINSTYPE=2"))
        self.assertIsNone(gateway_util.parse_sub_marker("plain comment"))

    def test_parse_m600_marker(self):
        # the bundled tool_touch_off.ngc's preview markers (M600 in the preview)
        p = gateway_util.parse_m600_marker
        for reason in ("length", "setter_z", "travel", "feed", "retract", "slow_limit"):
            self.assertEqual(p(f"WEBUI_PROBE_UNPREDICTED={reason}"), ("unpredicted", reason))
        self.assertEqual(p(" webui_probe_unpredicted = Travel "), ("unpredicted", "travel"))
        # a word the list does not know is still a stop
        self.assertEqual(p("WEBUI_PROBE_UNPREDICTED=newer_reason"), ("unpredicted", "newer_reason"))
        self.assertEqual(p("WEBUI_TOOLLEN_TABLE"), ("table", None))
        self.assertEqual(p(" WEBUI_TOOLLEN_TABLE "), ("table", None))
        self.assertIsNone(p("WEBUI_PROBE_UNPREDICTED="))
        self.assertIsNone(p("WEBUI_TOOLLEN_TABLE=5"))
        self.assertIsNone(p("WEBUI_SUB=tool_touch_off"))
        self.assertIsNone(p("Slow Probe Rule, if Slow Probe FR is set to 0, Slow Probe is Bypassed"))
        # every reason the routine writes is one the list names
        routine = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "subroutines",
                               "tool_length_probe", "tool_touch_off.ngc")
        with open(routine, encoding="utf-8") as f:
            text = f.read()
        written = set(re.findall(r"WEBUI_PROBE_UNPREDICTED=([a-z_]+)", text))
        self.assertTrue(written)
        self.assertLessEqual(written, set(gateway_util.PROBE_UNPREDICTED_REASONS))
        # the braking range (docs/reviews/parity-ef.plan.md F2) and its notes
        self.assertEqual(p("WEBUI_PROBE_BAND"), ("band", None))
        self.assertEqual(p(" webui_probe_band "), ("band", None))
        self.assertEqual(p("WEBUI_PROBE_BAND_END"), ("band_end", None))
        self.assertEqual(p("WEBUI_PROBE_NOTE=retract"), ("note", "retract"))
        self.assertEqual(p("WEBUI_PROBE_NOTE=Newer"), ("note", "newer"))
        self.assertIsNone(p("WEBUI_PROBE_BAND=1"))
        self.assertIsNone(p("WEBUI_PROBE_NOTE="))
        notes = set(re.findall(r"WEBUI_PROBE_NOTE=([a-z_]+)", text))
        self.assertTrue(notes)
        self.assertLessEqual(notes, set(gateway_util.PROBE_NOTE_REASONS))

    def test_band_anchor_indices(self):
        # every vertex of a band (seq_start < seq <= seq_end) and both sides
        # of each boundary: no kept segment spans band and non-band motion
        f = gateway_util.band_anchor_indices
        seqs = [2, 4, 6, 8, 10, 12, 14, 16]
        self.assertEqual(f(seqs, [(6, 12, 2, 3)]), {2, 3, 4, 5, 6})   # 2 = P, the band's predecessor
        # a band whose ends fall between kept vertices still anchors both sides
        self.assertEqual(f(seqs, [(7, 11, 2, 3)]), {2, 3, 4, 5})
        self.assertEqual(f(seqs, [(6, 8, 2, 3), (12, 14, 2, 4)]), {2, 3, 4, 5, 6, 7})
        self.assertEqual(f(seqs, []), set())
        self.assertEqual(f([], [(6, 12, 2, 3)]), set())

    def test_main_file_tool_changes(self):
        # an M6 of the main file keeps its line; one inside a marked sub (the
        # M600 routine's own) takes the outermost span's verified call line,
        # else none — never the sub file's line
        f = gateway_util.main_file_tool_changes
        subs = [(4, "m600", "m600"), (4, "tool_touch_off", None), (9, None, None), (9, None, None),
                (12, "m600", "m600"), (12, "tool_touch_off", None), (15, None, None), (15, None, None)]
        events = [(2, 1, 0),        # main L2, before any span
                  (263, 2, 2),      # inside the first call (both spans open)
                  (7, 3, 4),        # main L7, between the calls
                  (263, 4, 6)]      # inside the second call
        self.assertEqual(f(events, subs, {0: 3, 4: 11}), [[2, 1], [3, 2], [7, 3], [11, 4]])
        # the second call has no verified site: its M6 names no line
        self.assertEqual(f(events, subs, {0: 3}), [[2, 1], [3, 2], [7, 3]])
        self.assertEqual(f(events, subs, {}), [[2, 1], [7, 3]])
        self.assertEqual(f([(5, 1, 0)], [], {}), [[5, 1]])
        # Codex R107: one outside every marked span takes the main-file line
        # the interpreter ran — an unmarked remap body's M6 carries ITS file's
        # line — else its own; inside a span the span's decision holds
        self.assertEqual(f([(2, 5, 0, 7)], [], {}), [[7, 5]])
        self.assertEqual(f([(2, 5, 0, None)], [], {}), [[2, 5]])
        self.assertEqual(f([(263, 2, 2, 3)], subs, {0: 3}), [[3, 2]])
        self.assertEqual(f([(263, 2, 2, 3)], subs, {}), [], "a span without a line: none")
        self.assertEqual(f([(7, 5, 0, 0)], [], {}), [], "the interpreter names no main-file line")


class TestCheckAndFlag(unittest.TestCase):
    """The parse asks for the named lines and the painted segments in one call
    (2026-12-29): the same two answers as asked one by one, on the segment sets
    of TestVectorizedLimitChecks."""

    V = TestVectorizedLimitChecks
    TRT = {"type": "xyzac-trt", "params": {"y_offset": 20.0, "z_offset": 10.0}}

    def _sets(self, trsrn):
        import random
        for seed in range(8):
            rng = random.Random(900 + seed)
            segs, scope_of = self.V._bound(self.V._segments(rng, 120, trsrn), rng, 6 if trsrn else 4)
            for limits in (self.V.LIMITS, self.V.ONE_SIDED, {}):
                for scale in (1.0, 25.4):
                    yield segs, limits, scale, scope_of

    def _same(self, got, want):
        self.assertEqual(got[:-1], tuple(want[0]))
        self.assertEqual(list(map(bool, got[-1])), list(map(bool, want[1])))
        self.said = self.said or (bool(got[0]) and any(got[-1]) and not all(got[-1]))

    def test_the_three_pairs_answer_as_each_one_alone(self):
        g = gateway_util
        for name, trsrn in (("identity", False), ("world", False), ("plane", True)):
            with self.subTest(name):
                self.said = False
                for segs, limits, scale, scope_of in self._sets(trsrn):
                    if name == "identity":
                        self._same(g.check_and_flag(iter(segs), limits, scale, scope_of), (
                            g.check_limit_violations(segs, limits, scale, scope_of=scope_of),
                            g.segment_outside_flags(segs, limits, scale)))
                    elif name == "world":
                        self._same(g.check_and_flag_world(iter(segs), limits, self.TRT, scale, scope_of), (
                            g.check_limit_violations_world(segs, limits, self.TRT, scale, scope_of=scope_of),
                            g.world_segment_outside_flags([s[:4] for s in segs], limits, self.TRT, scale)))
                    else:
                        self._same(g.check_and_flag_trsrn(iter(segs), limits, self.V.CFG, scale, scope_of), (
                            g.check_limit_violations_trsrn(segs, limits, self.V.CFG, scale, scope_of=scope_of),
                            g.trsrn_segment_outside_flags(segs, limits, self.V.CFG, scale)))
                self.assertTrue(self.said, "records, painted and unpainted segments: the comparison meant something")

    def test_a_position_that_is_no_number_keeps_the_flags_own_rule(self):
        """The first sample's NaN stays in the extremes; a later finite sample
        beyond the window still paints the segment."""
        w = lambda x: (x, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)  # noqa: E731
        for x0, x1, painted in ((float("inf"), 5.0, False), (-1e308, 1e308, True), (0.0, 5.0, True), (0.0, 0.5, False)):
            seg = (1, w(x0), w(x1), None)
            alone = gateway_util.world_segment_outside_flags([seg], {"X": (None, 1.0)}, self.TRT)
            got = gateway_util.check_and_flag_world([seg], {"X": (None, 1.0)}, self.TRT)
            self.assertEqual((alone, got[-1]), ([painted], [painted]), (x0, x1))

    def test_kinematics_without_a_twin_stays_unchecked(self):
        seg = (1, (0.0,) * 9, (5.0,) + (0.0,) * 8, None)
        self.assertEqual(gateway_util.check_and_flag_world([seg], {"X": (-1.0, 1.0)}, {"type": "other"}), (None, 1, None))


class TestTextScansShortWays(unittest.TestCase):
    """classify_motion_lines and rotary_letters_on_line read a plain line the
    short way (2026-12-29); what they say is what the long way says."""

    WORDS = ["G0", "G1", "g01", "G00", "G2", "G3", "G4", "G10", "G28", "G30", "G43", "G92", "G92.1", "G53", "G81", "N10",
             "n5", "M3", "F100", "S900", "X1", "Y-2.5", "z+.5", "A10", "b-3.", "C.5", "A 10", "A+ 0", "G2 8", "g 30", "A#1", "B[#2+1]", "U1", "I2",
             "J-1", "R5", "P1", "L2", "X", "A", "(A5)", "(g1", "; C5", "#<a1>=3", "o<ab1> call", "%", "\u00a0", "A\u0663", "/",
             "A sin[0]", "C abs[#1]", "B atan[1]/[2]", "A--5", "A+-5", "A-cos[#1]", "X acos[.5]", "#1=acos[.5]", "#<a>=abs[#2]", "A # <q>", "# <c1>=sin[2]", "$acos[1]", "@5", "^acos[.5]", "G+28", "G+92"]

    @staticmethod
    def _long_class(raw):
        g = gateway_util
        src = g.strip_gcode_comments(raw).strip()
        rapid, feed = bool(g._RAPID_ONLY_GCODES.search(src)), bool(g._FEED_ONLY_GCODES.search(src))
        if rapid or feed:
            return g.LINE_EITHER if rapid and feed else g.LINE_RAPID if rapid else g.LINE_FEED
        moves = g._MOTION_GCODES.search(src) or (g._AXIS_WORD.search(src) and not g._SETTINGS_GCODES.search(src))
        return g.LINE_EITHER if moves else g.LINE_NONE

    def test_both_ways_say_the_same(self):
        import random
        rng = random.Random(1229)
        lines = ["", " ", "\t"] + self.WORDS + [
            rng.choice(["", " ", "\t"]) + rng.choice([" ", " ", " ", "", "  "]).join(rng.choices(self.WORDS, k=rng.randint(1, 5)))
            + rng.choice(["", " ", "\r"]) for _ in range(20000)]
        plain = [bool(gateway_util._PLAIN_MOVE_RE.fullmatch(ln)) for ln in lines]
        self.assertGreater(sum(plain), 200)
        short = [gateway_util.rotary_letters_on_line(ln) for ln in lines]
        self.assertGreater(sum(p and bool(s) for p, s in zip(plain, short, strict=True)), 60)
        with patch.object(gateway_util, "_PLAIN_MOVE_RE", re.compile(r"(?!)")):
            self.assertEqual(short, [gateway_util.rotary_letters_on_line(ln) for ln in lines])
        classes = [gateway_util.classify_motion_lines(ln)[:1] or [gateway_util.LINE_NONE] for ln in lines]
        self.assertEqual([c for c, in classes], [self._long_class(ln) for ln in lines])
        self.assertEqual(set(range(4)), {c for c, in classes})
        text = "\n".join(lines)
        self.assertEqual(gateway_util.rotary_word_lines(text), {i: s for i, s in enumerate(short, 1) if s})


class TestSegmentOutsideFlags(unittest.TestCase):
    """2026-09-12: the per-vertex outside verdict the viewer paints — one
    source of truth with the per-line records (same segments, same
    window), but the RAW geometric verdict: no parked exemption, no
    attribution."""

    def test_identity_end_tlo_inclusive_no_parked_exemption(self):
        lim = {"X": (-100.0, 100.0), "Z": (-50.0, 0.0)}
        nine = lambda x, y, z: (x, y, z, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        segs = [
            (1, nine(0, 0, -10), nine(50, 0, -10), None),        # inside
            (2, nine(50, 0, -10), nine(120, 0, -10), None),      # X moves out
            (3, nine(120, 0, -10), nine(120, 5, -10), None),     # X PARKED out: still outside
            (4, nine(120, 5, -10), nine(0, 0, -10), None),       # back in
            (5, nine(0, 0, -10), nine(0, 0, -10), (0.0, 0.0, 20.0)),  # TLO lifts joint Z to +10 > 0
        ]
        flags = gateway_util.segment_outside_flags(segs, lim)
        self.assertEqual(list(map(bool, flags)), [False, True, True, False, True])
        # the per-line checker attributes line 3 to nobody (X parked) and
        # line 5 to nobody either (a zero-length move: Z parked) — the
        # records name culprits, the flags paint every refused move
        recs, total = gateway_util.check_limit_violations(segs, lim)
        self.assertEqual(sorted(r["line"] for r in recs), [2])
        # no window → nothing flagged, never a claim
        self.assertEqual(list(map(bool, gateway_util.segment_outside_flags(segs, {}))), [False] * 5)
        self.assertEqual(list(gateway_util.segment_outside_flags([], lim)), [])

    def test_reduce_onto_kept_vertices_covers_the_dropped_run(self):
        flags = [0, 0, 1, 0, 0, 0, 1, 0]
        # kept 0, 3, 5, 7: vertex 3 covers (0,3] → 1; 5 covers (3,5] → 0; 7 covers (5,7] → 1
        self.assertEqual(gateway_util.reduce_outside_flags(flags, [0, 3, 5, 7]), [0, 1, 0, 1])
        # the first kept vertex covers [0, k0]
        self.assertEqual(gateway_util.reduce_outside_flags([1, 0, 0], [2]), [1])
        self.assertEqual(gateway_util.reduce_outside_flags([0, 0, 0], [0, 1, 2]), [0, 0, 0])

    def test_live_joint_limits_keyed_by_letter_in_joint_order(self):
        joints = [{"min_position_limit": -5.0, "max_position_limit": 5.0},
                  {"min_position_limit": -6.0, "max_position_limit": 6.0},
                  {"min_position_limit": -2000.0, "max_position_limit": 0.01},
                  {"min_position_limit": -360.0, "max_position_limit": 360.0},
                  {"min_position_limit": -320.0, "max_position_limit": 320.0}]
        # XYZAC mask (bits 0,1,2,3,5): joint 4 is C
        lims = gateway_util.live_joint_limits(joints, 0b101111)
        self.assertEqual(lims, {"X": (-5.0, 5.0), "Y": (-6.0, 6.0), "Z": (-2000.0, 0.01),
                                "A": (-360.0, 360.0), "C": (-320.0, 320.0)})
        self.assertEqual(gateway_util.live_joint_limits(None, 0b111), {})
        self.assertEqual(gateway_util.live_joint_limits([{"min_position_limit": None, "max_position_limit": 1.0}], 0b1), {})

    def test_limits_drift_only_for_a_live_sourced_window(self):
        pub = {"source": "live", "limits": {"X": [-1500.0, 1500.0], "Z": [-2000.0, 0.01]}}
        letters = ["X", "Y", "Z"]
        live = [[-1500.0, 1500.0], [-2000.0, 1300.0], [-2000.0, 0.01]]
        self.assertIsNone(gateway_util.evaluate_limits_drift(pub, live, letters))
        moved = [[-1500.0, 1500.0], [-2000.0, 1300.0], [-2000.0, 5000.0]]
        self.assertEqual(gateway_util.evaluate_limits_drift(pub, moved, letters), "limits:Z")
        # an INI-sourced window never drifts (nothing live to compare — and no loop)
        self.assertIsNone(gateway_util.evaluate_limits_drift({"source": "ini", "limits": pub["limits"]}, moved, letters))
        # absent data makes no claim
        self.assertIsNone(gateway_util.evaluate_limits_drift(None, moved, letters))
        self.assertIsNone(gateway_util.evaluate_limits_drift(pub, None, letters))
        self.assertIsNone(gateway_util.evaluate_limits_drift(pub, [[None, None], [0, 0], [None, None]], letters))
        # a partial live pair whose known bound moved is a drift
        self.assertEqual(gateway_util.evaluate_limits_drift(pub, [[-1500.0, 1500.0], [0, 0], [None, 5000.0]], letters), "limits:Z")


class TestInflightDoomedAndRotaryHold(unittest.TestCase):
    """2026-09-12: cancel a doomed parse at once, restart only once settled."""

    def test_doomed_when_pose_leaves_the_inflight_seed_no_settle_needed(self):
        inflight = {"rotary_seed": {"A": 0.0, "B": 0.0, "C": 0.0}}
        self.assertEqual(inflight_doomed_reason(inflight, [0.0, 0.0, 0.0]), None)
        self.assertEqual(inflight_doomed_reason(inflight, [0.005, 0.0, 0.0]), None)   # within eps
        self.assertEqual(inflight_doomed_reason(inflight, [3.2, 0.0, 0.0]), "rotary:A")
        self.assertEqual(inflight_doomed_reason(inflight, [0.0, 1.0, -2.0]), "rotary:BC")

    def test_a_pinned_parse_is_never_doomed(self):
        # The mid-run tool-table parse (operator 2026-09-29) is seeded with
        # the PUBLISHED start pose on purpose: mid-run the live pose is the
        # program's own — dooming it would kill every such parse on a 5-axis
        # run the moment the table moves.
        inflight = {"rotary_seed": {"A": 0.0, "B": 0.0, "C": 0.0}, "pinned": True}
        self.assertIsNone(inflight_doomed_reason(inflight, [30.0, 0.0, 90.0]))

    def test_no_claim_without_a_snapshot_or_live_data(self):
        self.assertIsNone(inflight_doomed_reason(None, [1.0, 0.0, 0.0]))
        self.assertIsNone(inflight_doomed_reason({"rotary_seed": {"A": 0.0}}, None))
        self.assertIsNone(inflight_doomed_reason({}, [1.0, 0.0, 0.0]))

    def test_hold_keeps_its_stamp_while_still_and_restamps_on_motion(self):
        h0 = rotary_hold_update(None, [0.0, 0.0, 0.0], 10.0)
        self.assertEqual(h0, {"abc": [0.0, 0.0, 0.0], "since": 10.0})
        h1 = rotary_hold_update(h0, [0.004, 0.0, 0.0], 10.5)
        self.assertIs(h1, h0)                                    # servo dither: same hold
        h2 = rotary_hold_update(h1, [0.5, 0.0, 0.0], 11.0)
        self.assertEqual(h2["since"], 11.0)                      # moved: restamped
        self.assertEqual(h2["abc"], [0.5, 0.0, 0.0])
        self.assertIsNone(rotary_hold_update(h2, None, 12.0))    # no rotary data

    def test_settled_after_min_hold_never_without_a_hold_always_without_rotaries(self):
        h = rotary_hold_update(None, [20.0, 0.0, 0.0], 100.0)
        self.assertFalse(rotary_hold_settled(h, [20.0, 0.0, 0.0], 100.5))
        self.assertTrue(rotary_hold_settled(h, [20.0, 0.0, 0.0], 101.0))
        self.assertFalse(rotary_hold_settled(None, [20.0, 0.0, 0.0], 101.0))   # no sample yet: no silent go
        self.assertTrue(rotary_hold_settled(None, None, 101.0))               # 3-axis: nothing can move
        self.assertTrue(rotary_hold_settled(None, [], 101.0))


class TestRotaryDrift(unittest.TestCase):
    """W6 rotary-pose freshness: the seed the parse posed uncommanded
    rotaries at, and the drift edge that reparses when the live pose
    leaves it (the arc-vs-plunge class)."""

    MASK6 = 0b111111   # XYZABC

    def test_seed_values_mirror_sync_rules(self):
        pos = (1.0, 2.0, 3.0, 0.0, -40.855, 130.245)
        self.assertEqual(
            gateway_util.rotary_seed_values(self.MASK6, pos),
            {"A": 0.0, "B": -40.855, "C": 130.245})
        # 3-axis mask: no rotaries → None (no edge, honestly).
        self.assertIsNone(gateway_util.rotary_seed_values(0b111, pos))
        # Absent/partial live data → None, same as rotary_sync_initcode.
        self.assertIsNone(gateway_util.rotary_seed_values(self.MASK6, None))
        self.assertIsNone(gateway_util.rotary_seed_values(self.MASK6, (1.0, 2.0)))

    def test_prov_param_numbers_match_the_var_file_stride(self):
        # The claim the whole feature rests on: fixture blocks are 20 wide
        # and the interpreter defines only the first ten, so 5231+ is free.
        # G54 -> 5231..5235, and the next fixture starts 20 later, landing
        # clear of G55's own row (G55_X = 5241, G55_R = 5250).
        p54 = gateway_util.wcs_prov_params(1)
        self.assertEqual(p54, {"stamped": 5231, "kins": 5232, "a": 5233,
                               "x": 5234, "y": 5235, "z": 5236})
        self.assertEqual(gateway_util.wcs_prov_params(2)["stamped"], 5251)
        self.assertEqual(gateway_util.wcs_prov_params(9)["stamped"], 5391)
        # Every slot must miss every DEFINED fixture row (base+0..9).
        defined = {5221 + 20 * k + j for k in range(9) for j in range(10)}
        for i in range(1, 10):
            for n in gateway_util.wcs_prov_params(i).values():
                self.assertNotIn(n, defined, f"#{n} collides with a fixture row")
        for bad in (0, 10):
            with self.assertRaises(ValueError):
                gateway_util.wcs_prov_params(bad)

    def test_provenance_is_believed_only_while_it_is_true(self):
        ev = gateway_util.evaluate_wcs_provenance
        good = {"stamped": 1.0, "kins": 0, "a": 20.0,
                "x": 1.0, "y": 2.0, "z": 3.0}
        self.assertEqual(ev(good, [1.0, 2.0, 3.0]),
                         ("valid", {"kins": 0, "a": 20.0}))
        # THE case this exists for: something we do not control rewrote the
        # offset (a program's G10 L2, another GUI, a typed MDI line) and
        # left our stamp behind. Believing it would apply a 20 deg table
        # correction to an offset that was never touched off there.
        kind, info = ev(good, [1.0, 2.0, 99.0])
        self.assertEqual(kind, "stale")
        self.assertEqual(info["recorded_xyz"], [1.0, 2.0, 3.0])
        self.assertEqual(info["live_xyz"], [1.0, 2.0, 99.0])
        # Never stamped -> absent, which is a DIFFERENT answer from stale
        # and callers must not collapse them. THE case that killed the
        # sentinel design: a fresh/round-tripped var file is all zeros, and
        # kins 0 is a VALID value (identity) — so the all-zero row must read
        # as absent on the strength of the flag alone, never as "touched off
        # in identity kins at A=0".
        self.assertEqual(ev({"stamped": 0.0, "kins": 0.0, "a": 0.0,
                             "x": 0.0, "y": 0.0, "z": 0.0}, [0, 0, 0])[0],
                         "absent")
        self.assertEqual(ev(None, [0, 0, 0]), ("absent", None))
        self.assertEqual(ev({}, [0, 0, 0]), ("absent", None))
        self.assertEqual(ev({"kins": 0}, [0, 0, 0]), ("absent", None))
        # ...and with the flag set, kins 0 IS identity and must survive a
        # falsy-check bug: a `if not kins` would read it as absent.
        self.assertEqual(ev({"stamped": 1.0, "kins": 0.0, "a": 0.0,
                             "x": 0, "y": 0, "z": 0}, [0, 0, 0]),
                         ("valid", {"kins": 0, "a": 0.0}))
        # Float noise from the var file round-trip must not read as stale.
        self.assertEqual(ev(good, [1.0 + 1e-9, 2.0, 3.0])[0], "valid")
        # No live triple to check against: a stamp exists but nothing can
        # falsify it — "unknown", NOT a stale verdict manufactured from
        # substituted zeros (the first cut did exactly that).
        kind, info = ev(good, None)
        self.assertEqual(kind, "unknown")
        self.assertEqual(info["recorded_xyz"], [1.0, 2.0, 3.0])
        self.assertNotIn("live_xyz", info)
        self.assertEqual(ev(good, [1.0, 2.0])[0], "unknown")

    def test_override_pins_the_pose_for_goldens(self):
        # A preview golden must be a property of the CODE, not of wherever
        # the table was parked when the gate ran. Live pose A=35 (a session
        # left it there), pinned back to the datum:
        live = [1.0, 2.0, 3.0, 35.0, -41.28, -3.0]
        pinned = gateway_util.override_rotary_position(
            live, {"A": 0.0, "B": 0.0, "C": 0.0})
        self.assertEqual(list(pinned), [1.0, 2.0, 3.0, 0.0, 0.0, 0.0])
        # BOTH consumers must see the same pose — a seeded pose that
        # disagrees with the recorded seed makes the payload lie about its
        # own baseline, which is why the substitution happens at the input.
        self.assertEqual(
            gateway_util.rotary_seed_values(self.MASK6, pinned),
            {"A": 0.0, "B": 0.0, "C": 0.0})
        self.assertEqual(
            gateway_util.rotary_sync_initcode(self.MASK6, pinned),
            "G53 G0 A0.000000000 B0.000000000 C0.000000000")
        # XYZ are untouched: this pins the rotary pose, nothing else.
        self.assertEqual(list(pinned)[:3], [1.0, 2.0, 3.0])
        # A partial pose keeps the live value for letters it omits.
        self.assertEqual(
            list(gateway_util.override_rotary_position(live, {"B": 0.0})),
            [1.0, 2.0, 3.0, 35.0, 0.0, -3.0])
        # No pose / no live data → unchanged, so the gateway (which never
        # passes one) keeps the live read exactly as before.
        self.assertIs(gateway_util.override_rotary_position(live, None), live)
        self.assertIs(gateway_util.override_rotary_position(live, {}), live)
        self.assertIsNone(
            gateway_util.override_rotary_position(None, {"A": 0.0}))

    def test_drift_detects_moved_letters(self):
        seed = {"A": 0.0, "B": 0.0, "C": 0.0}
        # The observed live defect: a run parks B/C tilted; A stays.
        self.assertEqual(
            gateway_util.evaluate_rotary_drift(seed, [0.0, -40.855, 130.245]),
            "rotary:BC")
        self.assertIsNone(
            gateway_util.evaluate_rotary_drift(seed, [0.0, 0.0, 0.0]))
        # eps boundary: 0.01° is not drift, just past it is.
        self.assertIsNone(
            gateway_util.evaluate_rotary_drift(seed, [0.0, 0.0, 0.009]))
        self.assertEqual(
            gateway_util.evaluate_rotary_drift(seed, [0.0, 0.0, 0.02]),
            "rotary:C")

    def test_drift_no_claim_without_data(self):
        self.assertIsNone(gateway_util.evaluate_rotary_drift(None, [0, 0, 0]))
        self.assertIsNone(gateway_util.evaluate_rotary_drift({}, [0, 0, 0]))
        self.assertIsNone(gateway_util.evaluate_rotary_drift({"B": 0.0}, None))
        # A letter the seed doesn't carry is never judged.
        self.assertIsNone(
            gateway_util.evaluate_rotary_drift({"B": 0.0}, [99.0, 0.0, 99.0]))

    def test_settled_requires_stationary_consecutive_samples(self):
        # The jog-chase defect: drift alone fires mid-jog (interp is IDLE
        # while jogging). Only a pose unchanged across two consecutive 2 s
        # checks may reparse.
        still = [0.0, -40.855, 130.245]
        self.assertTrue(gateway_util.rotary_drift_settled(still, list(still)))
        # Still moving between checks → not settled.
        self.assertFalse(
            gateway_util.rotary_drift_settled(still, [0.0, -40.855, 131.0]))
        # eps boundary: <= 0.01° of dither is settled, past it is motion.
        self.assertTrue(
            gateway_util.rotary_drift_settled(still, [0.0, -40.855, 130.254]))
        self.assertFalse(
            gateway_util.rotary_drift_settled(still, [0.0, -40.855, 130.26]))

    def test_settled_no_silent_go_on_absent_data(self):
        # A pose we cannot prove settled is not settled.
        self.assertFalse(gateway_util.rotary_drift_settled(None, [0, 0, 0]))
        self.assertFalse(gateway_util.rotary_drift_settled([0, 0, 0], None))
        self.assertFalse(gateway_util.rotary_drift_settled([], []))
        self.assertFalse(gateway_util.rotary_drift_settled([0, 0], [0, 0, 0]))
        self.assertFalse(
            gateway_util.rotary_drift_settled([0.0, None, 0.0], [0.0, 0.0, 0.0]))


class TestKinsSeed(unittest.TestCase):
    """Fifth freshness input: seeding the parse-time switchkins state from
    the live pin, and the drift edge that reparses when the live state
    leaves the published assumption (the 855-unit class: M2 restores G54
    but NOT the kins type)."""

    FRAME = [-1.781762, 130.2455, -40.8555]

    def test_seed_noop_on_identity_or_untracked(self):
        ev, fr = gateway_util.seed_kins_events([(5, 2)], [(5, 1, 2, 3)], None, None)
        self.assertEqual(ev, [(5, 2)])
        self.assertEqual(fr, [(5, 1, 2, 3)])
        ev, fr = gateway_util.seed_kins_events([], [], 0, self.FRAME)
        self.assertEqual((ev, fr), ([], []))

    def test_seed_prepends_before_every_seq(self):
        ev, fr = gateway_util.seed_kins_events([(5, 0)], [], 2, self.FRAME)
        self.assertEqual(ev[0], (-1, 2))
        self.assertEqual(fr, [(-1, *self.FRAME)])
        # The seed governs every segment; the program's own marker still
        # overrides from its seq on (kins_type_flags applies es < s).
        flags = gateway_util.kins_type_flags([0, 4, 6], ev)
        self.assertEqual(flags, [2, 2, 0])

    def test_seed_type2_frameless_and_type1(self):
        # Frameless TOOL seed: event only — degrades exactly like a bare
        # M430 (unchecked segments, honestly).
        ev, fr = gateway_util.seed_kins_events([], [], 2, None)
        self.assertEqual((ev, fr), ([(-1, 2)], []))
        # TCP seed never carries a frame.
        ev, fr = gateway_util.seed_kins_events([], [], 1, self.FRAME)
        self.assertEqual((ev, fr), ([(-1, 1)], []))

    def test_kins_drift_type_and_frame(self):
        seed = {"type": 0, "frame": None}
        self.assertEqual(
            gateway_util.evaluate_kins_drift(seed, 2, self.FRAME), "kins:type")
        self.assertIsNone(gateway_util.evaluate_kins_drift(seed, 0, None))
        seed2 = {"type": 2, "frame": list(self.FRAME)}
        self.assertIsNone(
            gateway_util.evaluate_kins_drift(seed2, 2, list(self.FRAME)))
        moved = [self.FRAME[0] + 0.001, self.FRAME[1], self.FRAME[2]]
        self.assertEqual(
            gateway_util.evaluate_kins_drift(seed2, 2, moved), "kins:frame")
        # Type change wins over frame comparison.
        self.assertEqual(
            gateway_util.evaluate_kins_drift(seed2, 0, None), "kins:type")

    def test_kins_drift_no_claim_without_data(self):
        self.assertIsNone(gateway_util.evaluate_kins_drift(None, 2, None))
        self.assertIsNone(
            gateway_util.evaluate_kins_drift({"type": None, "frame": None}, 2, None))
        self.assertIsNone(
            gateway_util.evaluate_kins_drift({"type": 2, "frame": self.FRAME}, None, None))
        # TOOL kins with either frame side absent: no frame claim.
        self.assertIsNone(
            gateway_util.evaluate_kins_drift({"type": 2, "frame": None}, 2, self.FRAME))
        self.assertIsNone(
            gateway_util.evaluate_kins_drift({"type": 2, "frame": self.FRAME}, 2, None))
class TestWcsOffsetDrift(unittest.TestCase):
    """WCS-offset drift edge (live-caught): a touch-off changes the offsets
    the payload's abc peel and soft-limit flags were baked with, with NO
    pose change — Zero All on a tilted head wrote the rotary pose into
    G54's rotary offsets and the sim then posed A at double the real
    angle."""

    @staticmethod
    def _var_rows(g54=(0.0,) * 9, rot=0.0):
        return {i: (list(g54) if i == 1 else [0.0] * 9, rot if i == 1 else 0.0)
                for i in range(1, 10)}

    @staticmethod
    def _table(g54=None, r54=0.0):
        keys = ("x", "y", "z", "a", "b", "c", "u", "v", "w")
        rows = []
        for i in range(9):
            vals = g54 if (i == 0 and g54 is not None) else [0.0] * 9
            row = {k: vals[j] for j, k in enumerate(keys)}
            row["r"] = r54 if i == 0 else 0.0
            rows.append(row)
        return rows

    def test_flatteners_agree_on_same_state(self):
        g54 = [1300.0, -200.0, -1400.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        snap = gateway_util.wcs_offset_flat_from_var(
            self._var_rows(tuple(g54)), [0.0] * 9)
        live = gateway_util.wcs_offset_flat_from_table(
            self._table(g54), [0.0] * 9)
        self.assertIsNotNone(snap)
        self.assertIsNone(gateway_util.evaluate_wcs_offset_drift(snap, live))

    def test_rotary_offset_touchoff_detected(self):
        # The live catch: G54 rotary offsets rewritten to the parked pose.
        snap = gateway_util.wcs_offset_flat_from_var(self._var_rows(), [0.0] * 9)
        moved = [0.0, 0.0, 0.0, 116.52, 53.885, 192.315, 0.0, 0.0, 0.0]
        live = gateway_util.wcs_offset_flat_from_table(
            self._table(moved), [0.0] * 9)
        self.assertEqual(
            gateway_util.evaluate_wcs_offset_drift(snap, live), "wcsoff:G54:a")

    def test_rotation_and_g92_detected(self):
        snap = gateway_util.wcs_offset_flat_from_var(self._var_rows(), [0.0] * 9)
        live = gateway_util.wcs_offset_flat_from_table(
            self._table(r54=30.0), [0.0] * 9)
        self.assertEqual(
            gateway_util.evaluate_wcs_offset_drift(snap, live), "wcsoff:G54:r")
        live = gateway_util.wcs_offset_flat_from_table(
            self._table(), [0.0, 0.0, 5.0] + [0.0] * 6)
        self.assertEqual(
            gateway_util.evaluate_wcs_offset_drift(snap, live), "wcsoff:g92:z")

    def test_no_claim_on_absent_or_partial_data(self):
        snap = gateway_util.wcs_offset_flat_from_var(self._var_rows(), [0.0] * 9)
        self.assertIsNone(gateway_util.evaluate_wcs_offset_drift(None, snap))
        self.assertIsNone(gateway_util.evaluate_wcs_offset_drift(snap, None))
        self.assertIsNone(gateway_util.wcs_offset_flat_from_var({}, [0.0] * 9))
        self.assertIsNone(gateway_util.wcs_offset_flat_from_table([], [0.0] * 9))
        # A None slot on the live side is skipped, not judged.
        live = gateway_util.wcs_offset_flat_from_table(self._table(), [0.0] * 9)
        live2 = list(live)
        live2[3] = None
        self.assertIsNone(gateway_util.evaluate_wcs_offset_drift(snap, live2))
        # Sub-eps writes never fire.
        near = [0.0, 0.0, 0.0005, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        live3 = gateway_util.wcs_offset_flat_from_table(
            self._table(near), [0.0] * 9)
        self.assertIsNone(gateway_util.evaluate_wcs_offset_drift(snap, live3))


class TestResolveSubfile(unittest.TestCase):
    """W5 subfile route resolver: LinuxCNC's first-hit SUBROUTINE_PATH rule
    with realpath containment — a symlink or crafted name can never serve a
    file outside the sub dirs."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d1 = os.path.join(self.tmp.name, "d1")
        self.d2 = os.path.join(self.tmp.name, "d2")
        os.makedirs(self.d1)
        os.makedirs(self.d2)
        with open(os.path.join(self.d1, "square.ngc"), "w") as f:
            f.write("o<square>sub\no<square>endsub\n")
        with open(os.path.join(self.d2, "square.ngc"), "w") as f:
            f.write("SHADOWED\n")
        with open(os.path.join(self.d2, "probe.ngc"), "w") as f:
            f.write("o<probe>sub\n")
        with open(os.path.join(self.tmp.name, "outside.ngc"), "w") as f:
            f.write("OUTSIDE\n")

    def test_first_dir_wins(self):
        got = gateway_util.resolve_subfile("square", [self.d1, self.d2])
        self.assertEqual(got, os.path.join(self.d1, "square.ngc"))
        got = gateway_util.resolve_subfile("probe", [self.d1, self.d2])
        self.assertEqual(got, os.path.join(self.d2, "probe.ngc"))

    def test_missing_and_bad_names(self):
        self.assertIsNone(gateway_util.resolve_subfile("nope", [self.d1]))
        self.assertIsNone(gateway_util.resolve_subfile("", [self.d1]))
        self.assertIsNone(gateway_util.resolve_subfile(None, [self.d1]))
        self.assertIsNone(gateway_util.resolve_subfile("../outside", [self.d1]))
        self.assertIsNone(gateway_util.resolve_subfile("a/b", [self.d1]))

    def test_symlink_escaping_dir_yields_none_not_fallback(self):
        # d1/evil.ngc → a file outside the dir: containment fails, and the
        # resolver must NOT fall back to a later dir the interpreter would
        # not have used for this hit.
        os.symlink(os.path.join(self.tmp.name, "outside.ngc"),
                   os.path.join(self.d1, "evil.ngc"))
        with open(os.path.join(self.d2, "evil.ngc"), "w") as f:
            f.write("d2 evil\n")
        self.assertIsNone(gateway_util.resolve_subfile("evil", [self.d1, self.d2]))


class TestCallerAttribution(unittest.TestCase):
    """W4 call-site line attribution: the interpreter's own word on the
    main-file line it ran (Codex R107 — next_line fires for no o-call or
    remap trigger line, but `interpreter.this` names the calling frames),
    cross-checked by the unique-site text scan; without it the text scan
    alone — anything short of a unique match degrades to chip-only
    display, never a guessed line."""

    MAIN = "\n".join([
        "g69",                        # 1  remap trigger (CALLER=g69)
        "g10 l2 p0 x10",              # 2
        "o<square> call",             # 3  unique o-call site
        "g53.3 x0y0z100",             # 4  remap trigger (CALLER=g53.3)
        "g53.36 x1",                  # 5  red herring for the g53.3 guard
        ";g69",                       # 6  commented — must never match
        "o<other> call",              # 7  first site of a DUPLICATED call
        "o<other> call",              # 8  second site — ambiguous
    ])

    def test_unique_ocall_site(self):
        events = [(2, "square", None), (4, None, None)]
        got, unattributed = gateway_util.attribute_sub_callers(events, self.MAIN)
        self.assertEqual(got, {0: 3})
        self.assertEqual(unattributed, [])
        # Every occurrence of the span attributes to the one site.
        events = [(2, "square", None), (4, None, None),
                  (8, "square", None), (10, None, None)]
        got, _ = gateway_util.attribute_sub_callers(events, self.MAIN)
        self.assertEqual(got, {0: 3, 2: 3})

    def test_caller_token_word_guard(self):
        # g53.3 appears once as a real trigger; the g53.36 line must not
        # defeat uniqueness (numeric word guard).
        events = [(5, "g533remap", "g53.3"), (9, None, None)]
        got, unattributed = gateway_util.attribute_sub_callers(events, self.MAIN)
        self.assertEqual(got, {0: 4})
        self.assertEqual(unattributed, [])

    def test_commented_trigger_never_matches(self):
        # `;g69` on line 6 is a comment; only line 1 invokes g69remap.
        events = [(1, "g69remap", "g69")]
        got, _ = gateway_util.attribute_sub_callers(events, self.MAIN)
        self.assertEqual(got, {0: 1})

    def test_multiple_sites_yield_no_claim(self):
        # Two o<other> call sites: no positional signal exists — zero
        # attribution, one deduped note.
        events = [(2, "other", None), (4, None, None),
                  (10, "other", None)]
        got, unattributed = gateway_util.attribute_sub_callers(events, self.MAIN)
        self.assertEqual(got, {})
        self.assertEqual(unattributed, ["other"])

    def test_a_site_in_any_spelling_and_a_maybe_site(self):
        # Codex R105 (found with VP-I61): sites are read the interpreter's
        # way. `T2M600` and `N5 o <square> c a l l` are sites; the regex saw
        # neither — beside one other site it claimed THAT line for every call
        ev = [(2, "m600", "m600"), (4, None, None)]
        f = gateway_util.attribute_sub_callers
        self.assertEqual(f(ev, "G0 X1\nT2M600\nG0 X2\n")[0], {0: 2})
        self.assertEqual(f(ev, "T2M600\nT3 M600\n")[0], {}, "two sites: no claim, never the spaced one")
        self.assertEqual(f([(2, "square", None), (4, None, None)], "G0 X1\nN5 o <square> c a l l\n")[0], {0: 2})
        self.assertEqual(f([(5, "g533remap", "g53.3"), (9, None, None)], "G0G53.3 X1\nG1 X2\n")[0], {0: 1})
        # a line that MAY call it (a value the text does not settle, an o-word
        # or M98 it cannot read) leaves the one certain site unclaimed
        self.assertEqual(f(ev, "T2 M600\nT3 M[600]\n")[0], {})
        self.assertEqual(f(ev, "T2 M600\nT3 M#1\n")[0], {})
        self.assertEqual(f(ev, "T2 M600\no[1] call\n")[0], {})
        self.assertEqual(f(ev, "T2 M600\nM98 P1\n")[0], {})
        # an M600.5 or M6000 is no site; G53.36 is no G53.3
        self.assertEqual(f(ev, "T2 M600\nM6000\n")[0], {0: 1})
        self.assertEqual(f([(5, "g533remap", "g53.3"), (9, None, None)], "G53.3 X1\nG53.36\n")[0], {0: 1})

    def test_the_interpreter_s_line_first_the_text_its_cross_check(self):
        # Codex R107: a start event carries the main-file line the
        # interpreter ran (4th element); it decides, per occurrence — two
        # sites, each its own line — and a unique text claim must agree
        f = gateway_util.attribute_sub_callers
        two = "T2 M600\nG0 X1\nT3 M600\n"
        ev = [(2, "m600", "m600", 1), (4, None, None, None), (6, "m600", "m600", 3), (8, None, None, None)]
        self.assertEqual(f(ev, two)[0], {0: 1, 2: 3})
        one = "G0 X1\nT2 M600\n"
        self.assertEqual(f([(2, "m600", "m600", 2)], one)[0], {0: 2})
        notes = []
        got, unattributed = f([(2, "m600", "m600", 5)], one, None, notes)
        self.assertEqual((got, unattributed), ({}, ["m600"]), "the text names L2, the interpreter L5: none")
        self.assertEqual(len(notes), 1)
        # without the interpreter's word the text rule stands
        self.assertEqual(f([(2, "m600", "m600", None)], one)[0], {0: 2})
        self.assertEqual(f([(2, "m600", "m600")], one)[0], {0: 2})
        # the interpreter naming no main-file line (0): none, never the text's
        # — whether the text claims a site or (two sites) none
        self.assertEqual(f([(2, "m600", "m600", 0)], one), ({}, ["m600"]))
        self.assertEqual(f([(2, "m600", "m600", 0)], two), ({}, ["m600"]))

    def test_a_remap_body_that_runs_the_marker_is_a_maybe_site(self):
        # Codex R107: M200's body runs `o<m600> call` — a span of m600 may be
        # M200's; the one M600 site (after M2) proves nothing
        with tempfile.TemporaryDirectory() as d:
            for name, text in (("wrapper", "o<wrapper> sub\no<m600> call\no<wrapper> endsub\n"),
                               ("m600", "o<m600> sub\n(WEBUI_SUB=m600 CALLER=m600)\n(WEBUI_SUB_END)\no<m600> endsub\n"),
                               ("plain", "o<plain> sub\nG0 X1\no<plain> endsub\n")):
                with open(os.path.join(d, name + ".ngc"), "w") as fh:
                    fh.write(text)
            env = gateway_util.RemapEnv(["M600 modalgroup=6 ngc=m600", "M200 modalgroup=10 ngc=wrapper",
                                         "M201 modalgroup=10 ngc=plain"], [d])
            text = "G21\nT2 M200\nG0 X60\nM2\nT2 M600\n"
            ev = [(2, "m600", "m600", None), (4, None, None, None)]
            f = gateway_util.attribute_sub_callers
            self.assertEqual(f(ev, text)[0], {0: 5}, "the text alone: the one site")
            self.assertEqual(f(ev, text, env)[0], {}, "M200 may run it")
            self.assertEqual(f(ev, text.replace("M200", "M201"), env)[0], {0: 5}, "a body that runs no marker")
            self.assertEqual(f(ev, text, gateway_util.RemapEnv.unknown())[0], {}, "remaps not known: any line")
            # the interpreter's word: L2, where M200 ran
            self.assertEqual(f([(2, "m600", "m600", 2), (4, None, None, None)], text, env)[0], {0: 2})

    @unittest.skipUnless(_HAVE_RS274, "rs274 (LinuxCNC python) not importable")
    def test_canon_main_line_and_the_foreign_gate(self):
        # Codex R107: the canon reads the interpreter's own state (here a
        # double of `interpreter.this`): its line in the main file, else the
        # line the deepest main-file frame called from — a byte offset, in a
        # CRLF file with a UTF-8 comment
        import types
        import gcode_canon
        ns = types.SimpleNamespace
        raw = b"G21\r\nG0 X1\r\n(\xc3\xa4)\r\nM200\r\nG0 X2\r\n"
        with tempfile.TemporaryDirectory() as d:
            main = os.path.join(d, "p.ngc")
            with open(main, "wb") as fh:
                fh.write(raw)
            c = object.__new__(gcode_canon.PreviewCanon)
            c.seq, c.lineno, c.cur_tool, c.sub_events = 0, 2, -1, []
            c.set_main_file(main)
            state = {"now": ns(filename=main, sequence_number=2, call_level=0, remap_level=0)}
            c.interp = lambda: state["now"]
            self.assertEqual(c.main_line(), 2)
            self.assertEqual(c.remaps_running(), ())
            pos = len(b"G21\r\nG0 X1\r\n(\xc3\xa4)\r\nM200\r\n")
            body = lambda *names: ns(
                filename=os.path.join(d, "w.ngc"), sequence_number=2, call_level=len(names),
                remap_level=len(names), blocks=[ns(executing_remap=None)] + [ns(executing_remap=ns(name=n)) for n in names],
                sub_context=[ns(filename=main, position=pos)] + [ns(filename=os.path.join(d, "w.ngc"), position=9)] * len(names))
            state["now"] = body("M200")
            self.assertEqual(c.main_line(), 4)
            self.assertEqual(c.remaps_running(), ("m200",))
            # a foreign M600 the text never named: the remap stack says it runs
            c.foreign_codes = frozenset({"m600"})
            c._foreign_gate()
            self.assertFalse(c._probe_unknown)
            state["now"] = body("M200", "M600")
            c._foreign_gate()
            self.assertTrue(c._probe_unknown)
            self.assertEqual([e[2] for e in c.probe_events], ["foreign_remap"])
            # the text's first possible line, in main-file lines
            c2 = object.__new__(gcode_canon.PreviewCanon)
            c2.seq, c2.lineno, c2.cur_tool, c2.sub_events = 0, 2, -1, []
            c2.set_main_file(main)
            c2.interp = lambda: state["now"]
            c2.foreign_codes, c2.foreign_m600_lines = frozenset({"m600"}), frozenset({4})
            state["now"] = ns(filename=main, sequence_number=2, call_level=0, remap_level=0)
            c2._foreign_gate()
            self.assertFalse(c2._probe_unknown)
            state["now"] = body("M200")
            c2._foreign_gate()
            self.assertTrue(c2._probe_unknown, "M200's line may call it")
            # a Python remap keeps the main file's name and records no frame of
            # it; its sequence number is the body's (4 here): the trigger is
            # its controlling block's byte offset (L4), and it is never the
            # main text's own (Codex R109)
            line4 = len(b"G21\r\nG0 X1\r\n(\xc3\xa4)\r\n")
            state["now"] = ns(filename=main, sequence_number=4, call_level=1, remap_level=1,
                              blocks=[ns(offset=0, executing_remap=None), ns(offset=line4, executing_remap=ns(name="M200"))],
                              sub_context=[ns(filename="", position=0), ns(filename="", position=0)])
            self.assertEqual(c.main_line(), 4)
            self.assertIs(c._in_main_file(), False)
            state["now"] = ns(filename=main, sequence_number=2, call_level=0, remap_level=0)
            self.assertIs(c._in_main_file(), True)
            # a remap in another file with no main frame: the interpreter names none (0)
            state["now"] = ns(filename=os.path.join(d, "x.ngc"), sequence_number=3, call_level=1, remap_level=1,
                              blocks=[ns(offset=0, executing_remap=None), ns(offset=5, executing_remap=ns(name="M200"))],
                              sub_context=[ns(filename="", position=0), ns(filename="", position=0)])
            self.assertEqual(c.main_line(), 0)
            # and the boundary then holds from here: no main line named is no
            # proof the line that may call the foreign remap has not run
            c4 = object.__new__(gcode_canon.PreviewCanon)
            c4.seq, c4.lineno, c4.cur_tool, c4.sub_events = 0, 2, -1, []
            c4.set_main_file(main)
            c4.interp = lambda: state["now"]
            c4.foreign_codes, c4.foreign_m600_lines = frozenset({"m600"}), frozenset({4})
            c4._foreign_gate()
            self.assertTrue(c4._probe_unknown)
            # without the interpreter's word: from the first program callback
            c3 = object.__new__(gcode_canon.PreviewCanon)
            c3.seq, c3.lineno, c3.cur_tool, c3.sub_events = 0, 2, -1, []
            c3.set_main_file(main)
            c3.interp = lambda: None
            c3.foreign_codes, c3.foreign_m600_lines = frozenset({"m600"}), frozenset({4})
            c3._foreign_gate()
            self.assertTrue(c3._probe_unknown)

    def test_zero_sites_yield_no_claim(self):
        # A sub never invoked from the main text (e.g. called by another
        # sub the canon didn't mark): no claim.
        events = [(2, "ghost", None)]
        got, unattributed = gateway_util.attribute_sub_callers(events, self.MAIN)
        self.assertEqual(got, {})
        self.assertEqual(unattributed, ["ghost"])

    def test_nested_span_never_attributed(self):
        # A depth-1 span's caller line lives in the OUTER sub's file —
        # even a unique main-file site for its name makes no claim.
        events = [(2, "other", None),          # depth 0, ambiguous sites
                  (4, "square", None),         # depth 1 — unique site, still no
                  (6, None, None), (8, None, None)]
        got, unattributed = gateway_util.attribute_sub_callers(events, self.MAIN)
        self.assertEqual(got, {})
        self.assertEqual(unattributed, ["other"])

    def test_resolve_sub_callers_outermost_wins(self):
        events = [(2, "square", None),      # attributed to line 3
                  (4, "inner", None),       # nested — never attributed
                  (6, None, None), (8, None, None),
                  (10, "other", None)]      # unattributed span
        caller_map = {0: 3}
        self.assertEqual(
            gateway_util.resolve_sub_callers([1, 3, 5, 7, 9, 12],
                                             events, caller_map),
            [0, 3, 3, 3, 0, 0])

    @unittest.skipUnless(_HAVE_RS274, "rs274 (LinuxCNC python) not importable")
    def test_canon_records_caller_token(self):
        import types
        import gcode_canon
        c = object.__new__(gcode_canon.PreviewCanon)
        c.seq = 0
        c.lineno = -1
        c.kins_events = []
        c.kins_frames = []
        c.sub_events = []
        c.basis_at_start = ()   # sidestep next_line's basis capture
        ns = types.SimpleNamespace
        c.next_line(ns(sequence_number=1))
        c.comment("WEBUI_SUB=g533remap CALLER=g53.3")
        c.comment("WEBUI_SUB_END")
        c.comment("WEBUI_SUB=square")
        # no main file: the interpreter's line is not known (main None)
        self.assertEqual(c.sub_events, [
            (0, "g533remap", "g53.3", None), (0, None, None, None), (0, "square", None, None)])


class TestRefusalPayload(unittest.TestCase):
    """A remap refusal in preview (2026-09-05): the operator-facing record."""

    def test_direct_refusal_uses_program_line(self):
        r = gateway_util.refusal_payload(
            {"line": 3, "file": "a.ngc", "call_level": 0,
             "message": "G68.2 ERROR: Must be in G54 to define TWP."}, [], {})
        self.assertEqual(r, {"line": 3, "message": "G68.2 ERROR: Must be in G54 to define TWP."})

    def test_refusal_inside_marked_sub_attributes_caller_line(self):
        # G53.3 → g533remap.ngc → M530: the refusal reports the WRAPPER's
        # line; the open span's verified caller line is the operator's.
        events = [(4, "g533remap", "g53.3")]
        r = gateway_util.refusal_payload(
            {"line": 26, "file": "g533remap.ngc", "call_level": 1,
             "message": "No TWP defined"}, events, {0: 9})
        self.assertEqual(r, {"line": 9, "sub": "g533remap", "sub_line": 26,
                             "message": "No TWP defined"})

    def test_refusal_inside_unattributed_sub_reports_sub_name(self):
        events = [(4, "square", None), (5, None, None), (7, "g533remap", "g53.3")]
        r = gateway_util.refusal_payload(
            {"line": 26, "file": "g533remap.ngc", "call_level": 1,
             "message": "No TWP defined"}, events, {0: 3})   # only the CLOSED span attributed
        self.assertEqual(r, {"line": None, "sub": "g533remap", "sub_line": 26,
                             "message": "No TWP defined"})

    def test_closed_span_does_not_claim_the_refusal(self):
        events = [(4, "square", None), (5, None, None)]
        r = gateway_util.refusal_payload({"line": 12, "message": "x"}, events, {0: 3})
        self.assertEqual(r, {"line": 12, "message": "x"})

    def test_garbage_refusal_never_guesses_a_line(self):
        self.assertEqual(gateway_util.refusal_payload({"line": -1, "message": ""}, None, None),
                         {"line": None, "message": "refused"})

    def test_linetext_unique_site_recovers_the_trigger_line(self):
        # sequence_number reads 0 inside a remap and the canon never fires
        # next_line for a remap trigger line: the trigger block's TEXT is
        # matched to the ONE main-file line carrying it.
        src = "g54\n(setup)\nG68.2 X50 Y50 Z-50 Q121 I30 J15 ; plane\ng53.3 x0y0z100\nm2\n"
        r = gateway_util.refusal_payload(
            {"line": 0, "linetext": "g68.2 x50 y50 z-50 q121 i30 j15",
             "message": "G68.2 ERROR: Must be in G54 to define TWP."}, [], {}, source_text=src)
        self.assertEqual(r["line"], 3)

    def test_gword_unique_site_is_the_second_resort(self):
        src = "g54\ng68.2 x1 y2 z3 q0 i0 j0\nm2\n"
        r = gateway_util.refusal_payload(
            {"line": 0, "linetext": None, "message": "G68.2 ERROR: nope"}, [], {}, source_text=src)
        self.assertEqual(r["line"], 2)

    def test_ambiguous_or_absent_sites_never_guess(self):
        src = "g68.2 x1\ng68.2 x2\nm2\n"
        r = gateway_util.refusal_payload(
            {"line": 0, "linetext": "g68.2 x9", "message": "G68.2 ERROR: nope"}, [], {}, source_text=src)
        self.assertIsNone(r["line"])
        r = gateway_util.refusal_payload({"line": 0, "message": "Must be in G54"}, [], {}, source_text=src)
        self.assertIsNone(r["line"])
        # Inside a sub span the text scan is not attempted (sub-file numbering).
        r = gateway_util.refusal_payload(
            {"line": 0, "linetext": "g68.2 x1", "message": "G68.2 ERROR"},
            [(4, "g533remap", "g53.3")], {}, source_text=src)
        self.assertEqual(r, {"line": None, "sub": "g533remap", "sub_line": None, "message": "G68.2 ERROR"})


class TestRotarySyncInitcode(unittest.TestCase):
    """Schema-5 fix for the parity gate's wave-2 find: the offline interp
    starts every axis at program-zero of the active fixture, so an axis
    the program never commands poses at the fixture's rotary offset while
    the machine holds its parked pose. The fix seeds the interp with one
    G53 rotary move built from LIVE stat — no motion recorded (first-move
    suppression eats it, re-armed by the canon at the first real line),
    no value guessed; commanded axes then behave exactly as the run will
    (the command records a real change from the live pose — this is also
    why a rebase-the-output heuristic was rejected: a remap commanding an
    axis to exactly the fixture offset is indistinguishable from an
    uncommanded axis in the output, and rebasing it would UNTILT a
    correct preview whenever the machine parks elsewhere)."""

    # xyzacb axis_mask: X|Y|Z|A|B|C = bits 0..5.
    MASK6 = 0b111111
    MASK3 = 0b000111

    def test_builds_g53_move_from_live_rotaries(self):
        code = gateway_util.rotary_sync_initcode(
            self.MASK6, (1.0, 2.0, 3.0, 0.0, -40.855498, -229.754523))
        self.assertEqual(code, "G53 G0 A0.000000000 B-40.855498000 C-229.754523000")

    def test_only_axes_in_the_mask(self):
        code = gateway_util.rotary_sync_initcode(
            0b001111, (0, 0, 0, 19.05, 99.0, 99.0))   # A only
        self.assertEqual(code, "G53 G0 A19.050000000")

    def test_no_rotary_axes_no_sync(self):
        self.assertIsNone(gateway_util.rotary_sync_initcode(
            self.MASK3, (1.0, 2.0, 3.0, 0.0, 0.0, 0.0)))

    def test_missing_or_partial_live_data_no_sync(self):
        # Absence = the honest pre-5 behavior, never a guessed value.
        self.assertIsNone(gateway_util.rotary_sync_initcode(self.MASK6, None))
        self.assertIsNone(gateway_util.rotary_sync_initcode(
            self.MASK6, (1.0, 2.0, 3.0)))
        self.assertIsNone(gateway_util.rotary_sync_initcode(
            self.MASK6, (0, 0, 0, 1.0, None, 2.0)))


@unittest.skipUnless(_HAVE_RS274, "rs274 (LinuxCNC python) not importable")
class TestOffsetWriteBackstop(unittest.TestCase):
    """The callbacks behind the text scan (Codex R96/R97 VP-I53 rest): a
    register write the controller REPORTS is the evidence, whatever value the
    preview computes (a G92 Z40 at a believed Z40 gives the old offset); the
    text only clears an explicit line, and in text order leaves a listed one
    to its own scan. Re-selecting the active fixture makes no call at all;
    a switch's G92 re-apply is the switch's."""

    def _canon(self, listed, mode="ordered"):
        import gcode_canon
        c = object.__new__(gcode_canon.PreviewCanon)
        c.lineno = 2
        c.set_g92_offset(0, 0, 0, 0, 0, 0, 0, 0, 0)
        c.set_g5x_offset(1, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        c.write_lines, c.write_mode = listed, mode
        c.stale = frozenset((0, 1, 2))
        c.lineno = 4
        return c

    def test_a_reported_write_counts_whatever_its_value(self):
        for listed, mode in (({}, "ordered"), ({}, "inline"), ({4: "all"}, "inline"), ({4: "all"}, "foreign"), (None, "ordered")):
            c = self._canon(listed, mode)
            c.set_g92_offset(0, 0, 0, 0, 0, 0, 0, 0, 0)             # the same value: still a write
            self.assertEqual(c._frame_unknown, frozenset((0, 1, 2)), (listed, mode))
            c = self._canon(listed, mode)
            c.set_g5x_offset(1, 0, 0, 30, 0, 0, 0, 0, 0, 0)          # the active fixture written
            self.assertEqual(c._frame_unknown, frozenset((0, 1, 2)), (listed, mode))
        # named by its line where the numbers are this file's, else 0 — a
        # main-file write listed under the same number proves no shared
        # origin (Codex R98 VP-I56)
        self.assertEqual(self._dummy_pending({}, "ordered"), (4,))
        self.assertEqual(self._dummy_pending({4: "all"}, "inline"), (4,))
        self.assertEqual(self._dummy_pending({}, "foreign"), (0,))
        self.assertEqual(self._dummy_pending({4: "all"}, "foreign"), (0,))

    def _dummy_pending(self, listed, mode):
        c = self._canon(listed, mode)
        c.set_g92_offset(0, 0, 10, 0, 0, 0, 0, 0, 0)
        return c._pending_offset_lines

    def test_an_explicit_line_a_listed_line_in_order_or_a_switch_is_not(self):
        for mode in ("ordered", "inline"):
            c = self._canon({4: "explicit"}, mode)
            c.set_g92_offset(0, 0, 10, 0, 0, 0, 0, 0, 0)
            self.assertEqual(c._frame_unknown, frozenset(), mode)
        c = self._canon({4: "all"})                               # the scan's, at the next line
        c.set_g92_offset(0, 0, 10, 0, 0, 0, 0, 0, 0)
        self.assertEqual(c._frame_unknown, frozenset())
        c = self._canon({})
        c.set_g5x_offset(2, 0, 0, 30, 0, 0, 0, 0, 0, 0)          # a switch reads the table ...
        c.set_g92_offset(0, 0, 0, 0, 0, 0, 0, 0, 0)               # ... and re-applies G92
        self.assertEqual(c._frame_unknown, frozenset())
        c.set_g92_offset(0, 0, 10, 0, 0, 0, 0, 0, 0)              # a second G92 there is a write
        self.assertEqual(c._frame_unknown, frozenset((0, 1, 2)))


@unittest.skipUnless(_HAVE_RS274, "rs274 (LinuxCNC python) not importable")
class TestCanonFirstMoveRearm(unittest.TestCase):
    """The rotary-sync initcode consumes the canon's one first-move
    suppression; next_line must re-arm it at the first REAL program line
    so the program's own first move stays suppressed exactly as before."""

    def _canon(self):
        import types
        import gcode_canon
        c = object.__new__(gcode_canon.PreviewCanon)
        # Minimal state — bypass StatMixin (needs a live stat object).
        c.feed = []
        c.rapid = []
        c.seq = 0
        c.lineno = -1
        c.lo = (0.0,) * 9
        c.first_move = True
        c.suppress = 0
        c.basis_at_start = None
        c.wcs_used = []
        c._last_motion_g5x = None
        c.wcs_events = []
        c._last_wcs_basis = None
        c.sub_events = []
        c.unknown_start = []
        c.tlo_events = []
        c.offset_events = []
        c.cur_tool = -1
        c.rotation_xy = 0.0
        c.xo = c.yo = c.zo = 0.0
        c.ao = c.bo = c.co = 0.0
        c.uo = c.vo = c.wo = 0.0
        for s in c._WCS_SUFFIXES:
            setattr(c, "g5x_offset_" + s, 0.0)
            setattr(c, "g92_offset_" + s, 0.0)
        c.g5x_index = 1
        c.rotate_and_translate = lambda *a: tuple(a)
        # The interpreter's words (docs/reviews/parity-ef.plan.md E): every
        # block commands X, Y, Z absolutely — the known path these cases are
        # about. Without them the start is unknown (Codex R132 VP-I80).
        _b = types.SimpleNamespace(x_flag=True, y_flag=True, z_flag=True, g_modes=[-1, 0])
        _t = types.SimpleNamespace(blocks=[_b], distance_mode=0, feed_mode=0)
        c.interp = lambda: _t
        c.kins_events, c.dep_seg, c.dep_time = [], {}, {}
        return c, types.SimpleNamespace

    def test_initcode_move_seeds_lo_and_program_first_move_is_ustart(self):
        c, ns = self._canon()
        # Initcode G53 rotary sync (sequence_number 0): fully suppressed —
        # NOT even a ustart vertex (its endpoint IS the live parked pose
        # the client-built entry move starts from) — and seeds lo.
        c.next_line(ns(sequence_number=0))
        c.straight_traverse(0, 0, 0, 0, -40.86, -229.75, 0, 0, 0)
        self.assertEqual(c.rapid, [])
        self.assertEqual(c.unknown_start, [])
        self.assertEqual(c.lo[4], -40.86)
        # First REAL line re-arms: the program's first move records a
        # ZERO-LENGTH unknown-start vertex at its endpoint (W3 P1 — the
        # prior XYZ is still unknown, but the endpoint is a commanded pose
        # the run will visit; pre-schema-6 it vanished entirely and the sim
        # entry lerped past it).
        c.next_line(ns(sequence_number=1))
        self.assertTrue(c.first_move)
        c.straight_traverse(5, 0, 0, 0, -40.86, -229.75, 0, 0, 0)
        self.assertEqual(len(c.rapid), 1)
        self.assertEqual(c.rapid[0][1], c.rapid[0][2])          # zero-length
        self.assertEqual(c.rapid[0][2][0], 5)                    # at the endpoint
        self.assertEqual(c.unknown_start, [c.rapid[0][4]])       # seq flagged
        # The SECOND program move records normally from the first's end.
        c.next_line(ns(sequence_number=2))
        c.straight_traverse(9, 0, 0, 0, -40.86, -229.75, 0, 0, 0)
        self.assertEqual(len(c.rapid), 2)
        self.assertEqual(c.rapid[1][1][0], 5)
        self.assertEqual(c.rapid[1][2][4], -40.86)
        self.assertEqual(c.unknown_start, [c.rapid[0][4]])       # still just one

    def test_without_initcode_first_move_records_as_ustart(self):
        c, ns = self._canon()
        c.next_line(ns(sequence_number=1))
        c.straight_traverse(5, 0, 0, 0, 0, 0, 0, 0, 0)   # ustart vertex
        c.next_line(ns(sequence_number=2))
        c.straight_traverse(9, 0, 0, 0, 0, 0, 0, 0, 0)   # records normally
        self.assertEqual(len(c.rapid), 2)
        self.assertEqual(c.rapid[0][1], c.rapid[0][2])
        self.assertEqual(c.unknown_start, [c.rapid[0][4]])
        self.assertEqual(c.rapid[1][1][0], 5)

    def test_midprogram_toolchange_gains_ustart_vertex(self):
        # Post-M6/G43 suppression is the same defect class: the excursion
        # to the toolchange position is unknown, but the first move after
        # it lands at a known endpoint — an honest gap + endpoint now, not
        # a silently stretched false connector.
        c, ns = self._canon()
        c.next_line(ns(sequence_number=1))
        c.straight_traverse(5, 0, 0, 0, 0, 0, 0, 0, 0)   # program-start ustart
        c.next_line(ns(sequence_number=2))
        c.straight_traverse(9, 0, 0, 0, 0, 0, 0, 0, 0)
        c.first_move = True                               # what change_tool sets
        c.next_line(ns(sequence_number=3))
        c.straight_traverse(1, 2, 3, 0, 0, 0, 0, 0, 0)
        self.assertEqual(len(c.rapid), 3)
        self.assertEqual(c.rapid[2][1], c.rapid[2][2])    # zero-length endpoint
        self.assertEqual(c.rapid[2][2][:3], (1, 2, 3))
        self.assertEqual(len(c.unknown_start), 2)
        self.assertEqual(c.unknown_start[1], c.rapid[2][4])



@unittest.skipUnless(_HAVE_RS274, "rs274 (LinuxCNC python) not importable")
class TestTloEvents(unittest.TestCase):
    """Schema 8: the canon records every G43/G43.1/G49 and executed M6 on a
    program line as a (seq, xo, yo, zo, tool) event — the per-segment TLO
    source the client used to lack (one live wcs.tool for the whole track:
    the fresh-boot 22.000 gate catch). Seq convention = the other channels."""

    def _canon(self):
        c, ns = TestCanonFirstMoveRearm._canon(self)
        c.feedrate = 1.0
        c.tools_used = set()
        c.tool_changes = 0
        c.tool_change_events = []
        # change_tool runs StatMixin's own (the row moves to the spindle
        # pocket) on a table whose row n holds Tn, so a row is its number
        # here; TestToolNumberIsTheRowsId (native) holds a table where not
        c.random = False
        c.tools = [(-1,) + (0.0,) * 12 + (0,)] + [(n,) + (0.0,) * 12 + (0,) for n in range(1, 11)]
        return c, ns

    def _prog(self, c, ns, lineno):
        c.next_line(ns(sequence_number=lineno))

    def test_g43_records_event_at_current_seq_governing_later_segments(self):
        c, ns = self._canon()
        self._prog(c, ns, 1)
        c.straight_feed(1, 0, 0, 0, 0, 0, 0, 0, 0)          # seq 1
        self._prog(c, ns, 2)
        c.tool_offset(0, 0, 22, 0, 0, 0, 0, 0, 0)         # G43 H..
        self._prog(c, ns, 3)
        c.straight_feed(2, 0, 0, 0, 0, 0, 0, 0, 0)          # seq 2
        self.assertEqual(c.tlo_events, [(1, 0, 0, 22, -1)])
        # governs seq > 1 only: the first feed carries 0 (the program's first
        # move: a zero-length unknown-start endpoint in the rapid stream since
        # parity-ef plan E8), the second 22
        self.assertEqual((c.rapid[0][3], c.unknown_start), ((0.0, 0.0, 0.0), [1]))
        self.assertEqual(c.feed[0][4], (0, 0, 22))
        self.assertLess(c.tlo_events[0][0], c.feed[0][5])

    def test_m6_then_g43_same_seq_last_row_wins(self):
        c, ns = self._canon()
        self._prog(c, ns, 3)
        c.change_tool(3)
        c.tool_offset(0, 0, 22, 0, 0, 0, 0, 0, 0)
        self.assertEqual(c.tlo_events, [(0, 0.0, 0.0, 0.0, 3), (0, 0, 0, 22, 3)])
        self.assertEqual(c.tlo_events[-1], (0, 0, 0, 22, 3))  # last wins

    def test_g49_when_already_zero_is_recorded(self):
        c, ns = self._canon()
        self._prog(c, ns, 4)
        c.tool_offset(0, 0, 0, 0, 0, 0, 0, 0, 0)
        self.assertEqual(c.tlo_events, [(0, 0, 0, 0, -1)])

    def test_m6_before_any_g43_carries_current_tlo_and_tool(self):
        c, ns = self._canon()
        self._prog(c, ns, 2)
        c.tool_offset(0, 0, 10, 0, 0, 0, 0, 0, 0)
        self._prog(c, ns, 5)
        c.change_tool(7)
        self.assertEqual(c.tlo_events[-1], (0, 0, 0, 10, 7))

    def test_initcode_lines_never_record(self):
        c, ns = self._canon()
        self._prog(c, ns, 0)                                # initcodes
        c.tool_offset(0, 0, 5, 0, 0, 0, 0, 0, 0)
        c.change_tool(2)
        self.assertEqual(c.tlo_events, [])
        self.assertEqual((c.xo, c.yo, c.zo), (0, 0, 5))     # state still applied
        self.assertEqual(c.cur_tool, 2)

    def test_no_m6_leaves_tool_minus_one(self):
        c, ns = self._canon()
        self._prog(c, ns, 1)
        c.tool_offset(0, 0, 1, 0, 0, 0, 0, 0, 0)
        self.assertEqual(c.tlo_events[0][4], -1)

    def test_post_g43_traverse_is_a_real_move_from_the_relabeled_pose(self):
        # A G43 moves nothing (operator 2026-10-07, haus.ngc L18): the move
        # after it starts at `lo` re-expressed in the new frame — a real
        # tuple, no unknown start — and the event is noted for the relabel
        # vertex (insert_flip_relabels). It used to be a zero-length
        # unknown-start endpoint: 0 s, swept at its end only.
        c, ns = self._canon()
        self._prog(c, ns, 1)
        c.straight_feed(1, 0, 0, 0, 0, 0, 0, 0, 0)          # seq 1
        self._prog(c, ns, 2)
        c.tool_offset(0, 0, 22, 0, 0, 0, 0, 0, 0)
        # lo-peel identity: world (raw + tlo) is continuous across the G43 —
        # the property the carry-retire closure rests on (pinned against the
        # real interpreter by the canon fixture).
        self.assertAlmostEqual(c.lo[2] + c.zo, c.rapid[0][2][2] + 0.0, places=9)
        self.assertEqual(c.offset_events, [1])                # after seq 1
        self._prog(c, ns, 3)
        c.straight_traverse(5, 0, 0, 0, 0, 0, 0, 0, 0)      # seq 2, a real move
        # only the program's first move (seq 1, a feed: plan E8) is unknown
        self.assertEqual(c.unknown_start, [1])
        self.assertEqual(c.rapid[1][3], (0, 0, 22))
        self.assertEqual(c.rapid[1][1], (1, 0, -22, 0, 0, 0, 0, 0, 0))   # where the machine stands
        self.assertEqual(c.rapid[1][2], (5, 0, 0, 0, 0, 0, 0, 0, 0))

    def test_an_m6_unknown_start_follows_the_controller_s_motion(self):
        # seq 1, the program's first move, is unknown either way (plan E8)
        for moves, ustart in ((True, [1, 2]), (False, [1])):
            c, ns = self._canon()
            c.tool_change_moves = moves
            self._prog(c, ns, 1)
            c.straight_feed(1, 0, 0, 0, 0, 0, 0, 0, 0)      # seq 1
            self._prog(c, ns, 2)
            c.change_tool(3)
            self._prog(c, ns, 3)
            c.straight_traverse(5, 0, 0, 0, 0, 0, 0, 0, 0)  # seq 2
            self.assertEqual(c.unknown_start, ustart, f"tool_change_moves={moves}")
            self.assertEqual(c.offset_events, [], "an M6 is no offset event")

class TestFindUnmarkedSubs(unittest.TestCase):
    """W3 P5 advisory: external o-calls whose sub files carry no WEBUI_SUB
    marker — file-level hint only, and NO claim without a resolvable file."""

    def setUp(self):
        import tempfile
        self._td = tempfile.TemporaryDirectory()
        self.dir = self._td.name

    def tearDown(self):
        self._td.cleanup()

    def _write(self, name, text):
        with open(os.path.join(self.dir, name), "w") as f:
            f.write(text)

    def test_unmarked_external_sub_is_reported_once(self):
        self._write("square.ngc", "o<square>sub\n g0 x1\no<square>endsub\n")
        src = "g0 x0\no<square> call\no<square> call\nM2\n"
        self.assertEqual(
            gateway_util.find_unmarked_subs(src, [self.dir]), ["square"])
        # a call in any spelling the interpreter takes (Codex R105: one reading)
        self.assertEqual(
            gateway_util.find_unmarked_subs("N5 o <square> c a l l\nM2\n", [self.dir]), ["square"])

    def test_marked_sub_and_in_file_sub_are_quiet(self):
        self._write("square.ngc",
                    "o<square>sub\n(WEBUI_SUB=square)\n g0 x1\n"
                    "(WEBUI_SUB_END)\no<square>endsub\n")
        src = ("o<local>sub\n g0 x1\no<local>endsub\n"
               "o<local> call\no<square> call\n")
        self.assertEqual(gateway_util.find_unmarked_subs(src, [self.dir]), [])

    def test_missing_file_yields_no_claim(self):
        # Unresolvable ≠ unmarked: a numbered sub, a wrong path, or a
        # gcode-generated name must never produce a false advisory.
        src = "o<ghost> call\n"
        self.assertEqual(gateway_util.find_unmarked_subs(src, [self.dir]), [])

    def test_first_search_dir_wins(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d2:
            self._write("s.ngc", "o<s>sub\n(WEBUI_SUB=s)\no<s>endsub\n")
            with open(os.path.join(d2, "s.ngc"), "w") as f:
                f.write("o<s>sub\no<s>endsub\n")   # unmarked shadow
            self.assertEqual(
                gateway_util.find_unmarked_subs("o<s> call\n", [self.dir, d2]),
                [])   # marked copy found first — LinuxCNC's own resolution order

    def test_resolve_subroutine_dirs(self):
        dirs = gateway_util.resolve_subroutine_dirs(
            "~/subs: rel/dir :/abs/dir:", "/cfg/machine.ini")
        self.assertEqual(dirs, [os.path.expanduser("~/subs"),
                                "/cfg/rel/dir", "/abs/dir"])
        self.assertEqual(gateway_util.resolve_subroutine_dirs(None, "/cfg/x.ini"), [])


class TestEvaluateTloDrift(unittest.TestCase):
    """W2 P4 drift edge: the per-line limit flags bake the parse-time tool
    table; this decides when the poller must reparse. The APPLIED offset is
    no signal (operator 2026-09-30): the payload never depends on it."""

    META = {"table_path": "/cfg/tool.tbl", "table_mtime": 100.0,
            "tlos": [[3, 0.0, 0.0, 156.5596], [7, 0.0, 0.0, 80.0]],
            "applied_tlo": [0.0, 0.0, 20.0], "loaded_tool": 3}

    def test_no_meta_is_never_drift(self):
        self.assertIsNone(gateway_util.evaluate_tlo_drift(None, 101.0, 3))
        self.assertIsNone(gateway_util.evaluate_tlo_drift({}, 101.0, 3))

    def test_table_mtime_change_is_drift(self):
        # The W2 P4 defect (re-measured 156.56 → 56.63): G10 L1 writes the file.
        self.assertEqual(gateway_util.evaluate_tlo_drift(self.META, 101.0, None), "table_mtime")

    def test_matching_mtime_and_tool_is_clean(self):
        self.assertIsNone(gateway_util.evaluate_tlo_drift(self.META, 100.0, 3))

    def test_the_run_end_state_is_no_drift_operator_20260930(self):
        # heavy_test: T13 M600 measured 65.064 → 65.0589, the pinned parse
        # took the new row; after the abort G43 applies the new length while
        # the parse reports the start's — the same table, the same tool:
        # nothing to re-parse (the second parse published the same bytes).
        meta = {"table_mtime": 5.0, "tlos": [[13, 0.0, 0.0, 65.0589, 8.0]],
                "applied_tlo": [0.0, 0.0, 65.064], "loaded_tool": 13}
        self.assertIsNone(gateway_util.evaluate_tlo_drift(
            meta, 5.0, 13, table_rows=[(13, 65.0589)]))

    def test_the_applied_offset_is_never_compared(self):
        # G43 H7 with T3 loaded, a G43.1, a G49 by hand, a legacy meta
        # without the key: the parse starts at no offset either way.
        for meta in (self.META, dict(self.META, applied_tlo=[0.0, 0.0, 0.0]),
                     {k: v for k, v in self.META.items() if k != "applied_tlo"}):
            self.assertIsNone(gateway_util.evaluate_tlo_drift(meta, 100.0, 3))

    def test_loaded_tool_change_is_drift(self):
        self.assertEqual(gateway_util.evaluate_tlo_drift(self.META, 100.0, 5), "tool_loaded")
        self.assertIsNone(gateway_util.evaluate_tlo_drift(self.META, 100.0, None))
        legacy = {k: v for k, v in self.META.items() if k != "loaded_tool"}
        self.assertIsNone(gateway_util.evaluate_tlo_drift(legacy, 100.0, 5))

    def test_other_tool_row_drift_detected(self):
        # Schema 8: T7 is NOT loaded (T3 is), yet its row moved 80 → 60 —
        # the sim poses T7's segments with the parse row, so it is stale.
        rows = [(3, 156.5596), (7, 60.0), (9, 1.0)]
        self.assertEqual(
            gateway_util.evaluate_tlo_drift(self.META, 100.0, 3, table_rows=rows), "table_row")
        # Matching rows: clean; rows for tools the program never touches: ignored.
        rows_ok = [(3, 156.5596), (7, 80.0), (9, 999.0)]
        self.assertIsNone(gateway_util.evaluate_tlo_drift(self.META, 100.0, 3, table_rows=rows_ok))
        # A 5-tuple parse row (diameter column) reads the same.
        meta5 = dict(self.META, tlos=[[3, 0.0, 0.0, 156.5596, 6.0], [7, 0.0, 0.0, 80.0, 8.0]])
        self.assertEqual(
            gateway_util.evaluate_tlo_drift(meta5, 100.0, 3, table_rows=rows), "table_row")

    def test_table_rows_none_keeps_old_behaviour(self):
        self.assertIsNone(gateway_util.evaluate_tlo_drift(self.META, 100.0, 3, table_rows=None))
        self.assertIsNone(gateway_util.evaluate_tlo_drift(self.META, 100.0, 3, table_rows=[]))

    def test_missing_mtimes_skip_the_file_signal(self):
        meta = dict(self.META, table_mtime=None)
        self.assertIsNone(gateway_util.evaluate_tlo_drift(meta, 101.0, None))
        self.assertIsNone(gateway_util.evaluate_tlo_drift(self.META, None, None))


class TestWcsEventRewritten(unittest.TestCase):
    """P2 `rewritten` flag: the client must re-add the PARSE snapshot for a
    fixture the program overwrites (G10 L2 — the normal TWP path), and the
    live table row for everything else."""

    B = ((1300.0, -200.0, -1400.0) + (0.0,) * 6, (0.0,) * 9, 0.0)

    def _rows(self, g5x=(1300.0, -200.0, -1400.0), rot=0.0):
        rows = {i: ([0.0] * 9, 0.0) for i in range(1, 10)}
        rows[1] = (list(g5x) + [0.0] * 6, rot)
        return rows

    def test_matching_row_is_not_rewritten(self):
        self.assertFalse(gateway_util.wcs_event_rewritten(
            self.B, 1, self._rows(), self.B[1], 1.0))

    def test_program_written_offsets_are_rewritten(self):
        self.assertTrue(gateway_util.wcs_event_rewritten(
            self.B, 1, self._rows(g5x=(1290.0, -200.0, -1400.0)), self.B[1], 1.0))
        self.assertTrue(gateway_util.wcs_event_rewritten(
            self.B, 1, self._rows(rot=30.0), self.B[1], 1.0))

    def test_mid_program_g92_marks_rewritten(self):
        basis = (self.B[0], (5.0,) + (0.0,) * 8, 0.0)
        self.assertTrue(gateway_util.wcs_event_rewritten(
            basis, 1, self._rows(), (0.0,) * 9, 1.0))

    def test_unit_scale_applies_to_linear_axes(self):
        # Canon inches vs machine-mm var rows: 1300 mm = 51.1811 in.
        basis = ((51.18110236, -7.874015748, -55.11811024) + (0.0,) * 6,
                 (0.0,) * 9, 0.0)
        self.assertFalse(gateway_util.wcs_event_rewritten(
            basis, 1, self._rows(), basis[1], 25.4))

    def test_unreadable_table_degrades_to_snapshot(self):
        # "Cannot tell" must never become "trust the live table".
        self.assertTrue(gateway_util.wcs_event_rewritten(
            self.B, 1, {}, self.B[1], 1.0))

    def test_read_var_wcs_rows(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".var", delete=False) as f:
            f.write("5221\t1300.0\n5222\t-200.0\n5230\t15.5\n5241\t7.0\njunk line\n")
            path = f.name
        try:
            rows = gateway_util.read_var_wcs_rows(path)
            self.assertEqual(rows[1][0][:2], [1300.0, -200.0])
            self.assertEqual(rows[1][1], 15.5)
            self.assertEqual(rows[2][0][0], 7.0)
            self.assertEqual(rows[3], ([0.0] * 9, 0.0))
        finally:
            os.unlink(path)
        self.assertEqual(gateway_util.read_var_wcs_rows("/nonexistent"), {})


class TestLineAttribution(unittest.TestCase):
    """Motion line numbers only index the MAIN file when nothing was called.

    Pinned against the real observed case: the TWP demo's motion comes back
    tagged with square.ngc's lines 2..7 and remap.py's line 1029, which is why
    the run highlight parked on an unrelated line and never reached the
    o<square> call. The number cannot be repaired, so it must be disowned.
    """

    CLEAN = "g0 x0 y0 z10\ng1 x50 f100\nx60\nm2\n"

    def test_single_file_program_is_trusted(self):
        untrusted, bad, why = gateway_util.check_line_attribution(
            self.CLEAN, [1, 2, 3])
        self.assertFalse(untrusted)
        self.assertEqual(bad, [])
        self.assertEqual(why, "")

    def test_line_number_past_end_of_file_is_caught(self):
        untrusted, bad, why = gateway_util.check_line_attribution(
            self.CLEAN, [1, 1029])
        self.assertTrue(untrusted)
        self.assertIn(1029, bad)
        self.assertIn("beyond the file's 4 lines", why)

    def test_motion_blamed_on_a_line_that_cannot_move_is_caught(self):
        # line 2 is a tool change, line 3 blank: neither can produce motion,
        # so motion tagged with them came from somewhere else.
        src = "g0 x1\nm6 t3\n\ng1 x2 f10\n"
        untrusted, bad, _why = gateway_util.check_line_attribution(src, [1, 2, 3])
        self.assertTrue(untrusted)
        self.assertEqual(bad, [2, 3])

    def test_comment_only_and_bare_axis_word_are_classified_correctly(self):
        src = "(just a comment)\nx10\n; another\ng4 p1\n"
        untrusted, bad, _why = gateway_util.check_line_attribution(src, [2])
        self.assertFalse(untrusted, "a bare axis word under modal motion moves")
        untrusted, bad, _why = gateway_util.check_line_attribution(src, [1, 3, 4])
        self.assertTrue(untrusted)
        self.assertEqual(bad, [1, 3, 4], "comments and a dwell cannot move")

    def test_no_line_numbers_is_not_an_accusation(self):
        self.assertEqual(gateway_util.check_line_attribution(self.CLEAN, []),
                         (False, [], ""))
        self.assertEqual(gateway_util.check_line_attribution("", []),
                         (False, [], ""))

    def test_remapped_g53_3_counts_as_motion_capable(self):
        # G53.x is remapped but IS the line that commands the move — motion
        # attributed to it is legitimate and must not be flagged.
        src = "g68.2 x1 y1 z1 q121 i30 j15\ng53.3 x0y0z100\n"
        untrusted, _bad, _why = gateway_util.check_line_attribution(src, [2])
        self.assertFalse(untrusted)

    def test_bare_g28_g30_are_motion_capable(self):
        # G28/G30 move with NO axis words — flagging them disabled the
        # highlight on clean single-file programs with a false "came from a
        # subroutine" banner (review-caught false positive).
        src = "g28\ng30\ng0 x1\n"
        untrusted, bad, _why = gateway_util.check_line_attribution(src, [1, 2, 3])
        self.assertFalse(untrusted)
        self.assertEqual(bad, [])

    def test_reference_store_and_cancel_are_not_motion(self):
        # G28.1/G30.1 only STORE the reference point; G80 CANCELS canned
        # cycles. None can be a motion's source line.
        src = "g28.1\ng30.1\ng80\ng81 x1 z-2 r1\n"
        untrusted, bad, _why = gateway_util.check_line_attribution(
            src, [1, 2, 3, 4])
        self.assertTrue(untrusted)
        self.assertEqual(bad, [1, 2, 3], "g81 canned cycle stays trusted")

    def test_settings_axis_words_are_not_motion(self):
        # G10/G92/G52 carry axis words that write offsets, not moves — a sub
        # line colliding with one must not keep the attribution trusted.
        src = "g10 l2 p1 x0 y0 z0\ng92 x5\ng52 x1 y1\ng0 x1\n"
        untrusted, bad, _why = gateway_util.check_line_attribution(
            src, [1, 2, 3, 4])
        self.assertTrue(untrusted)
        self.assertEqual(bad, [1, 2, 3])


class TestPositionWriteLines(unittest.TestCase):
    """What the main file may write FROM the machine's position (Codex R95
    VP-I53): after an unseen tool change such a value is the preview's
    guess; an explicit one is not — and only the text tells them apart."""

    def test_each_kind(self):
        text = "\n".join([
            "G21 G90",                 # 1
            "G92 Z10",                 # 2 all
            "G92.1",                   # 3 explicit
            "g10 l2 p1 z30",           # 4 explicit
            "G10 L2 P2 Z[#5422-1]",    # 5 fixture 2, from an expression
            "G10 L20 P2 Z10",          # 6 fixture 2
            "G10 L20 P0 X0",           # 7 active
            "G10 L20 X0",              # 8 active (no P)
            "G10 L20 P#1 X0",          # 9 all (dynamic P)
            "G10 L10 P3 Z0",           # 10 all (tool table from the position)
            "G10 L1 P3 Z42",           # 11 explicit
            "G10 L#2 P1 X0",           # 12 all (dynamic L)
            "G28.1",                   # 13 all
            "G30.1 (store)",           # 14 all
            "G52 X10",                 # 15 explicit
            "G52 X#<_x>",              # 16 all
            "(G92 Z10 in a comment)",  # 17 nothing
            "G0 X10 ; G10 L20 P1 X0",  # 18 nothing
            "G1 X1 F100",              # 19 nothing
            "/G92 X0",                 # 20 all (a block-delete line may run)
            "G1 0 L2 0 P1 X0",         # 21 fixture 1 — LinuxCNC reads G10 L20
            "G92.0 Z10",               # 22 all — any spelling of the number (Codex R96)
            "G092 Z10",                # 23 all
            "G10.0 L20.0 P1.0 Z10",    # 24 fixture 1
            "G28.10",                  # 25 all (G28.1)
            "G[90+2] Z10",             # 26 all — a G word the text cannot settle
            "G10.0 L2 P1 Z30",         # 27 explicit
            "G#1 Z0",                  # 28 all
            "G28 X0",                  # 29 nothing (a move, no store)
            "G92.10",                  # 30 explicit (G92.1)
            "G10 L+20 P1 Z10",         # 31 fixture 1 — numbers take a sign (Codex R97)
            "G+28.1",                  # 32 all
            "G10 L+2 P1 Z30",          # 33 explicit
            "G10 L P1 Z0",             # 34 all — an L word it cannot read is no proof of none
            "G10 L20 P Z0",            # 35 all — so is a P
        ])
        out, mode = gateway_util.position_write_lines(text)
        self.assertEqual(mode, "ordered")
        self.assertEqual(out, {2: "all", 3: "explicit", 4: "explicit", 5: 2, 6: 2, 7: "active", 8: "active",
                               9: "all", 10: "all", 11: "explicit", 12: "all", 13: "all", 14: "all",
                               15: "explicit", 16: "all", 20: "all", 21: 1, 22: "all", 23: "all",
                               24: 1, 25: "all", 26: "all", 27: "explicit", 28: "all", 30: "explicit",
                               31: 1, 32: "all", 33: "explicit", 34: "all", 35: "all"})

    def test_order_is_lost_with_o_words_numbers_with_a_call_into_another_file(self):
        mode = lambda t: gateway_util.position_write_lines(t)[1]
        for text in ("o100 repeat [2]\nG92 Z0\no100 endrepeat\n", "o100 if [1]\nG92 Z0\no100 endif\n",
                     "o<here> sub\nG92 Z0\no<here> endsub\no<here> call\n", "o100 sub\no100 endsub\no100 call\n"):
            self.assertEqual(mode(text), "inline", text)
        for text in ("o<sub> call\n", "o<here> sub\no<here> endsub\no<there> call\n", "M98 P100\n", "M098 P1\n"):
            self.assertEqual(mode(text), "foreign", text)
        # Codex R98: whitespace counts nowhere outside a comment — a spaced
        # call is a call; a name or word it cannot read is no proof of none
        for text in ("o<touch> c a l l\n", "O 1 0 0 C A L L\n", "o<to uch> sub\no<to uch> endsub\no<touch> c a l l\no<other> call\n",
                     "o[#1] call\n", "o#1 call\n", "o100 frobnicate\n", "o100\n", "M 9 8 P100\n", "M 0 9 8 P100\n",
                     "o100 if [1]\no<x> c a l l\no100 endif\n"):
            self.assertEqual(mode(text), "foreign", text)
        # Codex R99: an o-word is the statement at the block's start — a name
        # that is no literal (a sign, a function, an expression, a decimal)
        # must not pass the early reading as "no o-word"
        for text in ("o+100 call\n", "oABS[-100] call\n", "o[100] call\n", "o100.0 call\n",
                     "o+100 if [0]\nG92 Z40\no+100 endif\n", "N10 o100 call\n", "/o<x> call\n",
                     "(set up) o<x> call\n", "N10 O-1 sub\nN20 O-1 endsub\n"):
            self.assertEqual(mode(text), "foreign", text)
        for text in ("N10 o100 sub\nN20 o100 endsub\nN30 o100 call\n", "/ o100 if [1]\n/ o100 endif\n"):
            self.assertEqual(mode(text), "inline", text)
        for text in ("o<to uch> s u b\nG92 Z0\no<touch> e n d s u b\no<touch> c a l l\n",
                     "o<o1> sub\no<o1> endsub\no<o1> call\n",                   # an O inside a name
                     "O100 IF [ROUND[#1] OR [#2 MOD 3] XOR 1]\nG92 Z0\nO100 ENDIF\n",   # O in operators
                     "o100 while [#1 LT 3]\n#1 = [#1 + 1]\no100 endwhile\n",
                     "o100 do\no100 while [0]\no101 repeat [2]\no101 endrepeat\n"
                     "o102 if [0]\no102 elseif [1]\no102 else\no102 endif\n",
                     "o<r> sub\no103 if [1]\no103 return\no103 endif\no104 do\no104 break\no104 continue\no104 while [0]\no<r> endsub\no<r> call\n"):
            self.assertEqual(mode(text), "inline", text)
        for text in ("(go to the corner)\nG0 X0\n", "G0 X0 ; o100 call\n", "#<_o> = 1\nG0 X#<_o>\n", "M9\n",
                     "(o<sub> call)\nG0 X0\n", "G1 X[ROUND[#1]] Y[#2 MOD 3] F[1 OR 0]\n", "M90\nM980\n"):
            self.assertEqual(mode(text), "ordered", text)


class TestWcsRewriteTargets(unittest.TestCase):
    """The value comparison in wcs_event_rewritten cannot see a G10 L2 that
    writes the SAME numbers the var row already holds — the corpus programs
    re-assert their own offsets on every run. The source-text scan settles
    it: a fixture the PROGRAM writes is program-owned whatever the numbers
    say, so the client re-adds the parse snapshot and a touch-off between
    parse and display cannot move the preview off the machine's real path."""

    def test_explicit_fixture_is_reported(self):
        ex, act = gateway_util.wcs_rewrite_targets("g10 l2 p1 x10 y20\nG0 X0\n")
        self.assertEqual((ex, act), ({1}, False))

    def test_p0_means_the_active_fixture_so_every_epoch_counts(self):
        # P0 is not statically knowable -> cannot tell must degrade to the
        # snapshot, never to trusting the live row.
        ex, act = gateway_util.wcs_rewrite_targets("G10 L2 P0 X1300 Y-200\n")
        self.assertEqual((ex, act), (set(), True))

    def test_l20_counts_too(self):
        ex, _a = gateway_util.wcs_rewrite_targets("g10 l20 p3 z0\n")
        self.assertEqual(ex, {3})

    def test_commented_out_g10_does_not_count(self):
        for line in ("(g10 l2 p1 x5)", "; g10 l2 p1 x5", "G0 X0 (g10 l2 p2 y1)"):
            ex, act = gateway_util.wcs_rewrite_targets(line)
            self.assertEqual((ex, act), (set(), False), line)

    def test_rewrite_to_identical_values_is_still_a_rewrite(self):
        # The exact corpus shape: the var row already holds what the program
        # writes, so the value comparison says "not rewritten" — and the
        # source scan is what keeps it honest.
        basis = ([1300.0, -200.0, -1400.0, 0, 0, 0, 0, 0, 0],
                 [0.0] * 9, 0.0)
        rows = {1: ([1300.0, -200.0, -1400.0, 0, 0, 0, 0, 0, 0], 0.0)}
        self.assertFalse(gateway_util.wcs_event_rewritten(
            basis, 1, rows, [0.0] * 9, 1.0))
        ex, act = gateway_util.wcs_rewrite_targets("g10 l2 p0 x1300 y-200 z-1400\n")
        self.assertTrue(act, "the source scan must catch what the values cannot")

    def test_rs274_spelling_is_whitespace_and_order_free(self):
        # Review find: the first regex required a spaced, L-before-P phrase
        # with word boundaries — legal RS274 walked straight past it.
        for line in ("G10L2P1X5", "N10G10L2P1X5", "G10 P1 L2 X5",
                     "g 1 0 l 2 p 1 x 5", "G10L20P1Z0", "G010 L2 P1"):
            ex, act = gateway_util.wcs_rewrite_targets(line)
            self.assertEqual((ex, act), ({1}, False), line)

    def test_dynamic_words_degrade_to_the_snapshot(self):
        # P#100 / P[...] / L[...] / missing P: not statically knowable, so
        # every epoch counts — cannot tell must degrade to the snapshot,
        # never to trusting the live row.
        for line in ("G10 L2 P#100 X5", "G10 L2 P[#100+1] X5",
                     "G10 L[#5] P1 X5", "G10 L2 P#<fix> X5", "G10 L2 X5"):
            ex, act = gateway_util.wcs_rewrite_targets(line)
            self.assertEqual((ex, act), (set(), True), line)

    def test_non_wcs_g10_forms_do_not_count(self):
        # L1 (tool table), L10/L11 (tool offsets), G100 (not G10), G1 with a
        # P word, and a letter inside a named parameter.
        for line in ("G10 L1 P3 Z-5", "G10 L10 P2 Z0", "G10 L11 P2 Z0",
                     "G100 L2 P1", "G1 P1 L2 X5", "#<g10_l2_p1> = 3"):
            ex, act = gateway_util.wcs_rewrite_targets(line)
            self.assertEqual((ex, act), (set(), False), line)


class TestWcsStampDecision(unittest.TestCase):
    """The stamp claims ONE table pose for a fixture's whole X/Y/Z. A partial
    write merging into components established elsewhere has no single pose:
    the row stays "unknown", as its G10 wrote it."""

    def d(self, prior, a, kins, whole):
        return gateway_util.wcs_stamp_decision(prior, {} if whole else {"x": 1.0, "y": 2.0}, a, kins)

    @staticmethod
    def rec(a, kins=0.0):
        return {"kins": kins, "a": a, "x": 1.0, "y": 2.0, "z": 3.0}

    def test_full_triple_always_stamps(self):
        for prior in (None, {}, gateway_util.WCS_REFUTED, self.rec(0.0)):
            self.assertEqual(self.d(prior, 20.0, 2, True), "stamp")

    def test_partial_at_the_same_pose_and_kins_stamps(self):
        self.assertEqual(self.d(self.rec(20.0), 20.004, 0, False), "stamp")

    def test_partial_at_a_different_pose_is_unknown(self):
        # THE mixed-angle case: X/Y probed at A=0, Z touched off at A=20.
        self.assertEqual(self.d(self.rec(0.0), 20.0, 0, False), "unknown")
        self.assertEqual(self.d(self.rec(20.0), 0.0, 0, False), "unknown")
        self.assertEqual(self.d(self.rec(0.0), 0.0, 1, False), "unknown")

    def test_partial_on_a_row_never_recorded(self):
        # At the identity datum the unstamped components are exactly what the
        # historical rule assumes; tilted or under other kins they are not.
        self.assertEqual(self.d({}, 0.0, 0, False), "stamp")
        self.assertEqual(self.d({}, 20.0, 0, False), "unknown")
        self.assertEqual(self.d({}, 0.0, 1, False), "unknown")

    def test_partial_on_an_unknown_row_is_not_a_row_never_recorded(self):
        self.assertEqual(self.d(None, 0.0, 0, False), "unknown")

    def test_a_stamp_the_row_refutes_does_not_count(self):
        self.assertEqual(self.d(gateway_util.WCS_REFUTED, 0.0, 0, False), "unknown")

    def test_a_kept_axis_is_no_longer_the_one_recorded(self):
        for kept, want in (({"x": 7.0, "y": 2.0}, "unknown"), ({"x": 1.0, "y": 7.0}, "unknown"), ({"y": 2.00001}, "unknown"), ({"z": math.nan}, "unknown"),
                           ({"x": 1.0000004, "y": 2.0}, "stamp"), ({"z": 3.0}, "stamp"),
                           ({"x": 1.0000008}, "unknown"), ({"x": 1.000001}, "unknown"), ({"x": 0.9999992}, "unknown")):
            self.assertEqual(gateway_util.wcs_stamp_decision(self.rec(0.0), kept, 0.0, 0), want, kept)


class TestWcsRecord(unittest.TestCase):

    def test_the_words_behind_a_g10(self):
        self.assertEqual(gateway_util.wcs_unknown_words(1), "#5231=1.000000 #5232=-1.000000")
        self.assertEqual(gateway_util.wcs_unknown_words(9), "#5391=1.000000 #5392=-1.000000")

    def test_what_a_file_says(self):
        def of(**row):
            n = gateway_util.wcs_prov_params(2)
            full = {"stamped": 1.0, "kins": 0.0, "a": 30.0, "x": 1.0, "y": 2.0, "z": 3.0, **row}
            off = [full.pop("off", 1.0), 2.0, 3.0]
            return gateway_util.wcs_record_of({**{str(n[k]): v for k, v in full.items()},
                                               **{str(5241 + i): v for i, v in enumerate(off)}}, 2)
        self.assertEqual(of(), {"kins": 0.0, "a": 30.0, "x": 1.0, "y": 2.0, "z": 3.0})
        self.assertEqual(of(stamped=0.0), {}, "never recorded")
        self.assertEqual(of(stamped=0.0, kins=-1.0), {})
        for unknown in ({"kins": -1.0}, {"stamped": 0.5}, {"stamped": -1.0}, {"kins": None}, {"stamped": None}, {"z": None}):
            self.assertIsNone(of(**unknown), unknown)
        self.assertIsNone(gateway_util.wcs_record_of({}, 2), "no row at all is no proof")
        for other in (7.0, 1.000001, 0.999999, None):
            self.assertIs(of(off=other), gateway_util.WCS_REFUTED, other)
        self.assertEqual(of(off=7.0, stamped=0.0), {}, "nothing there to refute")
        self.assertIsNone(of(off=7.0, kins=-1.0), "unknown is asked first")


class TestTrsrnLimitCheck(unittest.TestCase):
    """Phase 3 close-out: joint-side soft limits for trsrn TCP/TOOL segs."""

    CFG = {"type": "xyzacb-trsrn", "identity_first": False,
           "params": {"nut_angle": 55.0, "y_pivot": 50.0, "z_pivot": 120.0,
                      "x_offset": 0.0, "y_offset": 0.0,
                      "y_rot_axis": -1000.0, "z_rot_axis": -2000.0}}
    FRAME = (-1.781762, 130.2455, -40.8555)
    NINE = staticmethod(lambda x, y, z, a, b, c: (x, y, z, a, b, c, 0.0, 0.0, 0.0))

    def test_plane_move_drives_joint_past_limit(self):
        # Capture point: machine world (1609.597,-854.904,-571.098)
        # TLO-inclusive = joint X 1390.773; canon-style z carries TLO 100
        # subtracted (the checker adds it back). A 1 mm plane move keeps
        # joint X moving so attribution fires.
        start = self.NINE(1609.597, -854.904, -671.098, 0.0, -40.855, 130.245)
        end = self.NINE(1610.597, -853.904, -671.098, 0.0, -40.855, 130.245)
        seg = (7, start, end, (0.0, 0.0, 100.0), 2, self.FRAME)
        records, total, unchecked = gateway_util.check_limit_violations_trsrn(
            [seg], {"X": (-2000.0, 1390.0)}, self.CFG)
        self.assertEqual(unchecked, 0)
        self.assertEqual(total, 1)
        self.assertEqual((records[0]["axis"], records[0]["kind"]), ("X", "max"))
        self.assertGreater(records[0]["value"], 1390.5)
        self.assertLess(records[0]["value"], 1392.0)

    def test_segment_outside_flags_ride_the_subdivided_sweep(self):
        # Same G53.6 orient sweep as the next test: joint Y migrates to
        # ~-371.6 MID-segment; a -300 bound flags the segment's outside
        # flag even though a sample-less endpoint check would not. An
        # identity (type 0) segment and a frameless type-2 segment read
        # False (the caller's identity check / the unchecked count own them).
        start = self.NINE(1300.0, -200.0, -1300.0, 0.0, 0.0, 0.0)
        end = self.NINE(1300.0, -200.0, -1300.0, 0.0, -40.855, 130.245)
        segs = [
            (6, start, end, (0.0, 0.0, 100.0), 1, None),
            (7, start, end, (0.0, 0.0, 100.0), 0, None),
            (8, start, end, (0.0, 0.0, 100.0), 2, None),
            (9, start, start, (0.0, 0.0, 100.0), 1, None),   # no sweep: inside
        ]
        flags = gateway_util.trsrn_segment_outside_flags(segs, {"Y": (-300.0, 300.0)}, self.CFG)
        self.assertEqual(list(map(bool, flags)), [True, False, False, False])
        self.assertEqual(list(gateway_util.trsrn_segment_outside_flags(segs, {}, self.CFG)), [False] * 4)

    def test_tcp_orient_sweep_checked_with_tlo(self):
        # G53.6 orient: world pinned while B/C sweep — the joints migrate
        # MID-segment (rotary subdivision is the point). End joint Y is
        # ~-371.6 (capture); a -300 bound must flag it.
        start = self.NINE(1300.0, -200.0, -1300.0, 0.0, 0.0, 0.0)
        end = self.NINE(1300.0, -200.0, -1300.0, 0.0, -40.855, 130.245)
        seg = (6, start, end, (0.0, 0.0, 100.0), 1, None)  # mode 1: no frame
        records, total, unchecked = gateway_util.check_limit_violations_trsrn(
            [seg], {"Y": (-300.0, 300.0)}, self.CFG)
        self.assertEqual(unchecked, 0)
        self.assertEqual(total, 1)
        self.assertEqual((records[0]["axis"], records[0]["kind"]), ("Y", "min"))
        self.assertLess(records[0]["value"], -350.0)

    def test_frameless_type2_is_unchecked_never_guessed(self):
        seg = (9, self.NINE(0, 0, 0, 0, 0, 0), self.NINE(1, 0, 0, 0, 0, 0),
               None, 2, None)
        records, total, unchecked = gateway_util.check_limit_violations_trsrn(
            [seg], {"X": (-1.0, 1.0)}, self.CFG)
        self.assertEqual(records, [])
        self.assertEqual(total, 0)
        self.assertEqual(unchecked, 1)

    def test_identity_segments_skipped(self):
        seg = (3, self.NINE(500, 0, 0, 0, 0, 0), self.NINE(600, 0, 0, 0, 0, 0),
               None, 0, None)
        records, total, unchecked = gateway_util.check_limit_violations_trsrn(
            [seg], {"X": (-1.0, 1.0)}, self.CFG)
        self.assertEqual((records, total, unchecked), ([], 0, 0))

    def test_ustart_seeded_rotary_parked_under_tcp(self):
        # Joint-side twin of the identity case: a TCP ustart endpoint whose
        # C sits at the parse-time seed past the C limit. The seed slot is
        # KNOWN (parked) so C is exempt; the unknown linear axes are still
        # checked (X past its bound flags).
        end = self.NINE(1400.0, -200.0, -1300.0, 0.0, 0.0, -383.163)
        start = gateway_util.ustart_start_tuple(end, {"A": 0.0, "B": 0.0, "C": -383.163})
        seg = (12, start, end, (0.0, 0.0, 100.0), 1, None)
        records, total, unchecked = gateway_util.check_limit_violations_trsrn(
            [seg], {"C": (-320.0, 320.0), "X": (-2000.0, 1390.0)}, self.CFG)
        self.assertEqual(unchecked, 0)
        self.assertEqual([(r["axis"], r["kind"]) for r in records], [("X", "max")])
        # Fully-unknown start (no seed): C is checked as before.
        records2, total2, _ = gateway_util.check_limit_violations_trsrn(
            [(12, None, end, (0.0, 0.0, 100.0), 1, None)],
            {"C": (-320.0, 320.0)}, self.CFG)
        self.assertEqual([(r["axis"], r["kind"]) for r in records2], [("C", "min")])


class TestParseKinsConfig(unittest.TestCase):
    """INI -> viewer kins declaration (phase 1d single-source parse)."""

    # The real lcnc_suite_sim_5axis_tcp.ini wiring
    TCP_HALCMDS = [
        "net :kinstype-select motion.analog-out-02 => motion.switchkins-type",
        "setp xyzac-trt-kins.x-rot-point 0",
        "setp xyzac-trt-kins.y-rot-point 0",
        "setp xyzac-trt-kins.z-rot-point 0",
        "setp xyzac-trt-kins.y-offset 20",
        "setp xyzac-trt-kins.z-offset 10",
        "net vismach-tool-offset => xyzac-trt-kins.tool-offset",
    ]

    def test_tcp_sim_ini(self):
        got = gateway_util.parse_kins_config(
            "xyzac-trt-kins sparm=identityfirst", self.TCP_HALCMDS)
        self.assertEqual(got, {
            "module": "xyzac-trt-kins",
            "type": "xyzac-trt",
            "identity_first": True,
            "params": {"x_rot_point": 0.0, "y_rot_point": 0.0,
                       "z_rot_point": 0.0, "y_offset": 20.0, "z_offset": 10.0},
        })

    def test_tool_offset_never_parsed(self):
        # tool-offset is live TLO (netted from motion.tooloffset.z) — a
        # static copy would double-count against wcs.tool client-side.
        got = gateway_util.parse_kins_config(
            "xyzac-trt-kins", ["setp xyzac-trt-kins.tool-offset 35.5"])
        self.assertEqual(got["params"], {})

    def test_trivkins(self):
        got = gateway_util.parse_kins_config("trivkins coordinates=XYZAC", [])
        self.assertEqual(got["type"], "trivkins")
        self.assertFalse(got["identity_first"])
        self.assertEqual(got["params"], {})

    def test_xyzbc_no_sparm(self):
        got = gateway_util.parse_kins_config(
            "xyzbc-trt-kins", ["setp xyzbc-trt-kins.x-offset 15",
                               "setp xyzbc-trt-kins.z-offset -12"])
        self.assertEqual(got["type"], "xyzbc-trt")
        self.assertFalse(got["identity_first"])
        self.assertEqual(got["params"], {"x_offset": 15.0, "z_offset": -12.0})

    def test_unknown_module_ships_verbatim(self):
        got = gateway_util.parse_kins_config("genhexkins", [])
        self.assertEqual(got["type"], "genhexkins")  # client refuses loudly

    def test_foreign_setp_and_garbage_ignored(self):
        got = gateway_util.parse_kins_config("xyzac-trt-kins", [
            "setp compensation.method 1",
            "setp xyzac-trt-kins.y-offset not-a-number",
            "setp xyzac-trt-kins.bogus-pin 5",
        ])
        self.assertEqual(got["params"], {})

    def test_none_input(self):
        self.assertIsNone(gateway_util.parse_kins_config(None, []))
        self.assertIsNone(gateway_util.parse_kins_config("", []))

    # The upstream TWP machine (phase 3). Pin prefix is <module>_kins. —
    # the trsrn comp names its pins that way, unlike trt where prefix ==
    # module — and tool-offset-z stays netted (live TLO), never parsed.
    TRSRN_HALCMDS = [
        "net :tool-offset motion.tooloffset.z xyzacb_trsrn_kins.tool-offset-z",
        "setp xyzacb_trsrn_kins.nut-angle 55",
        "setp xyzacb_trsrn_kins.y-pivot 50",
        "setp xyzacb_trsrn_kins.z-pivot 120",
        "setp xyzacb_trsrn_kins.x-offset 0",
        "setp xyzacb_trsrn_kins.y-offset 0",
        "setp xyzacb_trsrn_kins.y-rot-axis -1000",
        "setp xyzacb_trsrn_kins.z-rot-axis -2000",
    ]

    def test_trsrn_twp_ini(self):
        got = gateway_util.parse_kins_config("xyzacb_trsrn", self.TRSRN_HALCMDS)
        self.assertEqual(got, {
            "module": "xyzacb_trsrn",
            "type": "xyzacb-trsrn",
            "identity_first": False,
            "params": {"nut_angle": 55.0, "y_pivot": 50.0, "z_pivot": 120.0,
                       "x_offset": 0.0, "y_offset": 0.0,
                       "y_rot_axis": -1000.0, "z_rot_axis": -2000.0},
        })

    def test_wall_gantry_example_parses_all_geometry_pins(self):
        config = os.path.join(os.path.dirname(__file__), "..", "examples",
                              "sim_config", "lcnc_suite_sim_6axis_twp_xyzabc.ini")
        with open(config) as f:
            halcmds = [line.partition("=")[2].strip() for line in f
                       if line.startswith("HALCMD =")]
        got = gateway_util.parse_kins_config("xyzacb_trsrn", halcmds)
        self.assertEqual(got["params"], {
            "nut_angle": 45.0, "y_pivot": 140.0, "z_pivot": 480.0,
            "x_offset": 0.0, "y_offset": 0.0,
            "y_rot_axis": 140.0, "z_rot_axis": -1325.0,
        })
        self.assertEqual(got["type"], "xyzacb-trsrn")
        self.assertFalse(got["identity_first"])
        self.assertIsNone(gateway_util.kins_pivot_warning(got))

    def test_trsrn_tool_offset_z_never_parsed(self):
        got = gateway_util.parse_kins_config(
            "xyzacb_trsrn", ["setp xyzacb_trsrn_kins.tool-offset-z 100"])
        self.assertEqual(got["params"], {})

    def test_trsrn_pivot_warning_without_setp_lines(self):
        # A trsrn config seeding geometry via net/sets (the upstream idiom)
        # is invisible here — the warning must fire like it does for trt.
        cfg = gateway_util.parse_kins_config("xyzacb_trsrn", [])
        self.assertIsNotNone(gateway_util.kins_pivot_warning(cfg))
        cfg = gateway_util.parse_kins_config("xyzacb_trsrn", self.TRSRN_HALCMDS)
        self.assertIsNone(gateway_util.kins_pivot_warning(cfg))


class TestSafetyChain(unittest.TestCase):
    """Review B1: safety-chain completeness banner + estop-loop writer check."""

    def test_grace_suppresses_everything(self):
        self.assertIsNone(gateway_util.evaluate_safety_chain(
            grace_expired=False, watchdog_connected=False,
            reader_fresh=True, trip_latched_present=False,
            extra_reason="x"))

    def test_healthy_chain_is_none(self):
        self.assertIsNone(gateway_util.evaluate_safety_chain(
            grace_expired=True, watchdog_connected=True,
            reader_fresh=True, trip_latched_present=True))

    def test_watchdog_down_reported(self):
        r = gateway_util.evaluate_safety_chain(
            grace_expired=True, watchdog_connected=False,
            reader_fresh=True, trip_latched_present=True)
        self.assertIn("webui-safety", r)

    def test_latch_absent_only_on_fresh_snapshot(self):
        # Fresh snapshot without trip_latched = latch missing.
        r = gateway_util.evaluate_safety_chain(
            grace_expired=True, watchdog_connected=True,
            reader_fresh=True, trip_latched_present=False)
        self.assertIn("webui-hb-latch", r)
        # Stale reader is its own banner — no latch claim without evidence.
        self.assertIsNone(gateway_util.evaluate_safety_chain(
            grace_expired=True, watchdog_connected=True,
            reader_fresh=False, trip_latched_present=False))

    def test_reasons_join_and_extra_appends(self):
        r = gateway_util.evaluate_safety_chain(
            grace_expired=True, watchdog_connected=False,
            reader_fresh=True, trip_latched_present=False,
            extra_reason="estop-loop unwritten")
        self.assertIn("webui-safety", r)
        self.assertIn("webui-hb-latch", r)
        self.assertTrue(r.endswith("estop-loop unwritten"))

    def test_unwritten_estop_signal(self):
        f = gateway_util.unwritten_estop_signal
        # Absent signal: the user rewired the chain — their names, no claim.
        self.assertIsNone(f([]))
        self.assertIsNone(f(None))
        self.assertIsNone(f([{"name": "my-estop", "pins": []}]))
        # Written signal (sim wiring): healthy.
        self.assertIsNone(f([{"name": "estop-loop", "pins": [
            {"arrow": "<==", "pin": "iocontrol.0.user-enable-out"},
            {"arrow": "==>", "pin": "and2.0.in0"}]}]))
        # Exists with readers only: the silent stuck-in-ESTOP trap.
        r = f([{"name": "estop-loop", "pins": [
            {"arrow": "==>", "pin": "and2.0.in0"}]}])
        self.assertIn("no writer", r)


class TestViewerConfigWarnings(unittest.TestCase):
    """Review D4/D5: banner-visible viewer-config smells."""

    def test_pivot_warning_only_for_paramless_twin(self):
        f = gateway_util.kins_pivot_warning
        self.assertIsNone(f(None))
        self.assertIsNone(f({"module": "trivkins", "type": "trivkins", "params": {}}))
        # Unknown module: no twin, the viewer math never runs it — no claim.
        self.assertIsNone(f({"module": "genhexkins", "type": "genhexkins", "params": {}}))
        # Twin with the FULL pin set: configured.
        full = {p.replace("-", "_"): 0.0 for p in gateway_util._KINS_PARAM_PINS}
        self.assertIsNone(f({"module": "xyzac-trt-kins", "type": "xyzac-trt",
                             "params": full}))
        # Twin without params: the silent pivot-zero trap (setp lines in a
        # .hal file instead of [HAL]HALCMD).
        r = f({"module": "xyzac-trt-kins", "type": "xyzac-trt", "params": {}})
        self.assertIn("HALCMD", r)
        # PARTIAL set — one pin missing because it was misspelled. This is the
        # case the old all-or-nothing check waved through, and it is worse
        # than the empty one: everything else looks configured.
        partial = dict(full)
        del partial["y_offset"]
        r = f({"module": "xyzac-trt-kins", "type": "xyzac-trt", "params": partial})
        self.assertIsNotNone(r)
        self.assertIn("y-offset", r)

    def test_kins_pivot_warning_catches_one_misspelled_trsrn_pin(self):
        # The trsrn hazard concretely: `nut-angle` mistyped parses as ABSENT,
        # the twin substitutes nutAngle = 0, and the entire nutating solution
        # collapses with nothing else wrong anywhere in the config.
        halcmds = [
            "setp xyzacb_trsrn_kins.y-pivot 50", "setp xyzacb_trsrn_kins.z-pivot 120",
            "setp xyzacb_trsrn_kins.x-offset 0", "setp xyzacb_trsrn_kins.y-offset 0",
            "setp xyzacb_trsrn_kins.y-rot-axis -1000",
            "setp xyzacb_trsrn_kins.z-rot-axis -2000",
            "setp xyzacb_trsrn_kins.nut_angle 55",     # underscore, not hyphen
        ]
        cfg = gateway_util.parse_kins_config("xyzacb_trsrn", halcmds)
        self.assertNotIn("nut_angle", cfg["params"])
        r = gateway_util.kins_pivot_warning(cfg)
        self.assertIsNotNone(r)
        self.assertIn("nut-angle", r)
        self.assertIn("6 of 7", r)

    def test_rotary_model_warning(self):
        f = gateway_util.rotary_model_warning
        rot = [{"group": "a", "joint": 3, "type": "rotate", "direction": "x", "sign": 1}]
        lin = [{"group": "x", "joint": 0, "direction": "x", "sign": 1}]
        self.assertIsNone(f(["X", "Y", "Z"], lin))            # no rotary axes
        self.assertIsNone(f(["X", "Y", "Z", "A", "C"], rot))  # model articulates
        self.assertIsNone(f([], None))
        # UVW are linear — never trigger the rotary claim.
        self.assertIsNone(f(["X", "Y", "Z", "U", "V", "W"], lin))
        # The silently-wrong-3D case: rotary config on the 3-axis default.
        r = f(["X", "Y", "Z", "A", "C"], lin)
        self.assertIn("A/C", r)


class TestKinsModeHelpers(unittest.TestCase):
    """Phase 2a: marker parsing + per-segment world-mode flags."""

    def test_marker_parse(self):
        f = gateway_util.parse_kinstype_marker
        self.assertEqual(f("WEBUI_KINSTYPE=1"), 1)
        self.assertEqual(f("  webui_kinstype = 0  "), 0)
        self.assertEqual(f("WEBUI_KINSTYPE=2"), 2)
        self.assertIsNone(f("WEBUI_KINSTYPE=x"))
        self.assertIsNone(f("some ordinary comment"))
        self.assertIsNone(f(""))
        self.assertIsNone(f(None))
        # marker must be the WHOLE comment, not embedded prose
        self.assertIsNone(f("note: WEBUI_KINSTYPE=1 is set elsewhere"))

    def test_world_flags_identity_first(self):
        # M429(k0) start, M428(k1) after seg 2, M429(k0) after seg 5.
        # A marker at seq N applies to segments seq > N.
        flags = gateway_util.kins_world_flags(
            [1, 2, 3, 4, 5, 6, 7], [(0, 0), (2, 1), (5, 0)], identity_first=True)
        self.assertEqual(flags, [0, 0, 1, 1, 1, 0, 0])

    def test_world_flags_plain_module_defaults_world(self):
        # Without sparm=identityfirst, startup kinstype 0 IS the world kins.
        flags = gateway_util.kins_world_flags([1, 2, 3], [(2, 1)], identity_first=False)
        self.assertEqual(flags, [1, 1, 0])

    def test_userk_type2_is_identity_in_both_mappings(self):
        self.assertEqual(
            gateway_util.kins_world_flags([1], [(0, 2)], identity_first=True), [0])
        self.assertEqual(
            gateway_util.kins_world_flags([1], [(0, 2)], identity_first=False), [0])

    def test_unordered_seqs(self):
        # feed and rapid lists are each execution-ordered but the helper
        # must not assume it — collision/scrub consumers merge later.
        flags = gateway_util.kins_world_flags([5, 1], [(2, 1)], identity_first=True)
        self.assertEqual(flags, [1, 0])

    def test_same_seq_marker_pair_last_wins(self):
        # Back-to-back toggles with no motion between them share a canon
        # seq; the LAST recorded marker governs. A plain sorted() on the
        # (seq, kinstype) tuples once reordered these by kinstype and
        # resolved M428;M429 preambles to world.
        f = gateway_util.kins_world_flags
        self.assertEqual(f([3], [(2, 1), (2, 0)], identity_first=True), [0])
        self.assertEqual(f([3], [(2, 0), (2, 1)], identity_first=True), [1])

    def test_twpframe_marker_parse(self):
        f = gateway_util.parse_twpframe_marker
        self.assertEqual(f("WEBUI_TWPFRAME=-1.781762,130.2455,-40.8555"),
                         (-1.781762, 130.2455, -40.8555))
        self.assertEqual(f("  webui_twpframe = 0 , 0 , 0  "), (0.0, 0.0, 0.0))
        self.assertEqual(f("WEBUI_TWPFRAME=1e-3,2E2,+4.5"), (0.001, 200.0, 4.5))
        self.assertIsNone(f("WEBUI_TWPFRAME=1,2"))          # three values required
        self.assertIsNone(f("WEBUI_TWPFRAME=a,b,c"))
        self.assertIsNone(f("WEBUI_KINSTYPE=2"))
        self.assertIsNone(f("note: WEBUI_TWPFRAME=1,2,3 elsewhere"))
        self.assertIsNone(f(""))
        self.assertIsNone(f(None))

    def test_type_flags_raw(self):
        # Same event resolution as the world flags, but RAW types survive —
        # trsrn type 1 (TCP) and type 2 (TOOL) have different joint
        # mappings, so the wire must not collapse them to a bool.
        f = gateway_util.kins_type_flags
        self.assertEqual(f([1, 2, 3, 4], [(1, 1), (3, 2)]), [0, 1, 1, 2])
        self.assertEqual(f([5, 1], [(2, 2)]), [2, 0])       # unordered seqs
        self.assertEqual(f([3], [(2, 1), (2, 0)]), [0])     # same-seq: last wins
        self.assertEqual(f([3], [(2, 0), (2, 1)]), [1])

    def test_world_flags_wrap_type_flags(self):
        # kins_world_flags is a thin mapping over kins_type_flags — the two
        # must resolve events identically.
        seqs, events = [1, 2, 3, 4, 5], [(1, 1), (3, 2), (4, 0)]
        types = gateway_util.kins_type_flags(seqs, events)
        idf = gateway_util.kins_world_flags(seqs, events, identity_first=True)
        self.assertEqual(idf, [1 if t == 1 else 0 for t in types])

    def test_nonidentity_flags_by_family(self):
        f = gateway_util.kins_nonidentity_flags
        trt_plain = {"type": "xyzac-trt", "identity_first": False}
        trt_idf = {"type": "xyzac-trt", "identity_first": True}
        trsrn = {"type": "xyzacb-trsrn", "identity_first": False}
        # trt follows sparm; userk type 2 = identity in the stock template.
        self.assertEqual(f([0, 1, 2], trt_plain), [1, 0, 0])
        self.assertEqual(f([0, 1, 2], trt_idf), [0, 1, 0])
        # trsrn: type 0 identity; 1 (TCP) and 2 (TOOL) both non-identity.
        self.assertEqual(f([0, 1, 2], trsrn), [0, 1, 1])
        # No config degrades to the plain-sparm trt mapping (unreachable in
        # the worker: mode arrays are only built once kins_cfg parsed).
        self.assertEqual(f([0, 1, 2], None), [1, 0, 0])

    def test_marker_policy(self):
        f = gateway_util.kins_marker_policy
        # trivkins / no [KINS]: machine can't switch — markers are noise.
        self.assertEqual(f(None), "ignore")
        self.assertEqual(f({"type": "trivkins"}), "ignore")
        # Twin exists: full world checking.
        self.assertEqual(f({"type": "xyzac-trt"}), "twin")
        self.assertEqual(f({"type": "xyzbc-trt"}), "twin")
        self.assertEqual(f({"type": "xyzacb-trsrn"}), "twin")
        # Declared switchable module without a twin: flags are real but
        # world segments must ship as an explicit unchecked count.
        self.assertEqual(f({"type": "genhexkins"}), "unchecked")

    def test_frame_indices(self):
        f = gateway_util.kins_frame_indices
        frames = [(2, -1.7, 130.0, -40.0), (7, 0.5, 10.0, 20.0)]
        # Event at seq N governs segments with seq > N (marker convention).
        self.assertEqual(f([1, 2, 3, 7, 8], frames), [None, None, 0, 0, 1])
        self.assertEqual(f([5, 1], frames), [0, None])   # unordered seqs
        self.assertEqual(f([3], []), [None])
        # Two frames on one seq: the LAST recorded wins.
        self.assertEqual(f([3], [(2, 1, 1, 1), (2, 2, 2, 2)]), [1])

    def test_mode_boundary_indices(self):
        f = gateway_util.mode_boundary_indices
        self.assertEqual(f([]), set())
        self.assertEqual(f([0, 0, 0]), set())
        # BOTH flip vertices: i-1 ends the old-mode span, i starts the new
        # one — keeping only i lets RDP collapse a collinear old-mode span
        # into a segment labeled with the NEW mode.
        self.assertEqual(f([0, 0, 1, 1, 0]), {1, 2, 3, 4})
        self.assertEqual(f([0, 1]), {0, 1})


class TestWorldLimitCheck(unittest.TestCase):
    """Phase 2c: joint-side soft limits for world-mode (TCP) segments."""

    CFG = {"type": "xyzac-trt", "identity_first": True,
           "params": {"y_offset": 20.0, "z_offset": 10.0}}
    # canon tuples are (lineno, start9, end9, tlo3); canon units here = mm
    # (unit_scale 1) to keep the numbers readable.
    NINE = staticmethod(lambda x, y, z, a, c: (x, y, z, a, 0.0, c, 0.0, 0.0, 0.0))

    def test_midsegment_excursion_the_phase0_case(self):
        # THE live regression: C sweep 0->180 at fixed world (20,10,30).
        # Joint X traces cos(c)*20 - sin(c)*10: min = -sqrt(500) = -22.36
        # MID-segment while both endpoints (20 and -20) sit inside +/-21.
        seg = (23, self.NINE(20, 10, 30, 0, 0), self.NINE(20, 10, 30, 0, 180), None)
        limits = {"X": (-21.0, 21.0)}
        records, total = gateway_util.check_limit_violations_world(
            [seg], limits, self.CFG)
        self.assertEqual(total, 1)
        self.assertEqual(records[0]["axis"], "X")
        self.assertEqual(records[0]["kind"], "min")
        # Reported value is the worst SAMPLE (4-degree grid), which can
        # under-read the true extremum by <= (1-cos(step/2))*radius — here
        # 22.3537 vs the analytic 22.3607. Detection is the guarantee.
        self.assertAlmostEqual(records[0]["value"], -22.3607, delta=0.02)
        # Endpoint-only checking (the identity checker) misses it entirely:
        idn, idn_total = gateway_util.check_limit_violations([seg], limits, 1.0)
        self.assertEqual(idn_total, 0)

    def test_parked_joints_not_flagged(self):
        # Pure Z world move at A0 C0: joints X/Y parked outside a fake
        # limit must not re-flag; moving joint Z inside its limit is clean.
        seg = (5, self.NINE(100, 0, 10, 0, 0), self.NINE(100, 0, 50, 0, 0), None)
        records, total = gateway_util.check_limit_violations_world(
            [seg], {"X": (-50.0, 50.0), "Z": (-100.0, 100.0)}, self.CFG)
        self.assertEqual(total, 0)

    def test_unknown_kins_type_returns_unchecked(self):
        seg = (5, self.NINE(0, 0, 0, 0, 0), self.NINE(0, 0, 0, 0, 90), None)
        records, total = gateway_util.check_limit_violations_world(
            [seg], {"X": (-1.0, 1.0)}, {"type": "xyzbc-nutating", "params": {}})
        self.assertIsNone(records)
        self.assertEqual(total, 1)  # count of UNCHECKED segments

    def test_unknown_start_endpoint_flags_without_joint_motion(self):
        # W3 P1: a suppressed first-move endpoint under world kins arrives
        # with start=None — its joints never "move" within the segment, but
        # the machine does reach them, so an out-of-limits endpoint joint
        # must flag. Parked at world (60,0,0) A0 C0 → joint X = 60 past a
        # ±50 limit; the zero-length form would be skipped as parked.
        end = self.NINE(60, 0, 0, 0, 0)
        records, total = gateway_util.check_limit_violations_world(
            [(4, None, end, None)], {"X": (-50.0, 50.0)}, self.CFG)
        self.assertEqual(total, 1)
        self.assertEqual((records[0]["line"], records[0]["axis"]), (4, "X"))
        _, z_total = gateway_util.check_limit_violations_world(
            [(4, end, end, None)], {"X": (-50.0, 50.0)}, self.CFG)
        self.assertEqual(z_total, 0)   # the contrast the convention exists for

    def test_tlo_shifts_joint_z_exactly(self):
        # On xyzac the TOOL never tilts (the table does), so a G43 TLO's
        # only joint-space effect is joint Z = tip-Z-joint + TLO — the
        # check must apply the segment TLO to BOTH the world coords
        # (TLO-inclusive convention) and the kins' tool_offset pivot param;
        # get either half wrong and the shift is no longer exactly +TLO.
        # Sweep A 0..-90 at fixed tip: find the no-TLO joint-Z max, then a
        # limit midway into the +25 shift flags ONLY the TLO segment.
        def jz_max(tlo_z):
            p = {"y_offset": 20.0, "z_offset": 10.0}
            if tlo_z:
                p["tool_offset"] = tlo_z
            return max(gateway_util.trt_kins_inverse(
                [0, 0, 30 + tlo_z, -a, 0, 0], p)[2] for a in range(91))
        m0 = jz_max(0.0)
        self.assertAlmostEqual(jz_max(25.0), m0 + 25.0, places=9)
        lim = {"Z": (None, m0 + 12.5)}
        seg = (7, self.NINE(0, 0, 30, 0, 0), self.NINE(0, 0, 30, -90, 0), None)
        seg_tlo = (7, seg[1], seg[2], (0.0, 0.0, 25.0))
        _, t_no = gateway_util.check_limit_violations_world([seg], lim, self.CFG)
        recs, t_tlo = gateway_util.check_limit_violations_world([seg_tlo], lim, self.CFG)
        self.assertEqual(t_no, 0)
        self.assertEqual(t_tlo, 1)
        self.assertEqual(recs[0]["axis"], "Z")

    def test_merge_keeps_worst_per_pair(self):
        a = [{"line": 5, "axis": "X", "value": -22.0, "limit": -21.0, "kind": "min"}]
        b = [{"line": 5, "axis": "X", "value": -25.0, "limit": -21.0, "kind": "min"},
             {"line": 9, "axis": "C", "value": 361.0, "limit": 360.0, "kind": "max"}]
        records, total = gateway_util.merge_violation_records(a, b)
        self.assertEqual(total, 2)
        self.assertEqual(records[0]["value"], -25.0)
        self.assertEqual(records[1]["axis"], "C")


class TestJointWindowSides(unittest.TestCase):
    def test_inside_is_empty(self):
        self.assertEqual(joint_window_sides([0.0, -5.0, -1999.0], [(-5000, 5000), (-5000, 5000), (-2000, 0.01)]), ({}, []))

    def test_beyond_ceiling_and_floor(self):
        lims = [(-5000, 5000), (-5000, 5000), (-2000, 0.01)]
        self.assertEqual(joint_window_sides([0.0, 0.0, 0.057], lims), ({2: "max"}, []))      # the live case
        self.assertEqual(joint_window_sides([0.0, 0.0, -2000.5], lims), ({2: "min"}, []))
        self.assertEqual(joint_window_sides([5001.0, 0.0, 0.0], lims), ({0: "max"}, []))

    def test_eps_is_inside(self):
        self.assertEqual(joint_window_sides([0.01 + 5e-7], [(-2000, 0.01)]), ({}, []))

    def test_what_was_not_read_is_unknown_never_inside_and_never_flagged(self):
        nan, inf = float("nan"), float("inf")
        for pos, lims, unread in (([9.0], [(None, 0.01)], [0]), ([9.0], [None], [0]), ([None], [(-1, 1)], [0]),
                                  ([9.0, 9.0], [(-1, 1)], [1]),            # short limits: the later joint
                                  ([9.0], [(-1, 1), (-1, 1)], [1]),        # short positions, too
                                  ([nan], [(-1, 1)], [0]), ([0.0], [(-1, nan)], [0]), ([0.0], [(-inf, 1)], [0]),
                                  (["x"], [(-1, 1)], [0])):
            with self.subTest(pos=pos, lims=lims):
                sides, got = joint_window_sides(pos, lims)
                self.assertEqual(got, unread)
                self.assertEqual(sides, {0: "max"} if unread == [1] else {})


class TestDriftGateOpen(unittest.TestCase):
    """The idle drift edges share one gate; motion closes it (2026-09-03)."""

    def _open(self, **over):
        kw = dict(active_file="/x.ngc", refresh_running=False, preview_available=True,
                  interp_idle=True, current_vel=0.0, since_last_check_s=2.5)
        kw.update(over)
        return gateway_util.drift_gate_open(**kw)

    def test_open_when_idle_still_and_debounced(self):
        self.assertTrue(self._open())

    def test_motion_closes_it_even_when_interp_reads_idle(self):
        # A short program's tail: interp IDLE while the motion queue drains.
        self.assertFalse(self._open(current_vel=12.5))

    def test_each_precondition_closes_it(self):
        self.assertFalse(self._open(active_file=""))
        self.assertFalse(self._open(refresh_running=True))
        self.assertFalse(self._open(preview_available=False))
        self.assertFalse(self._open(interp_idle=False))
        self.assertFalse(self._open(since_last_check_s=1.9))

    def test_debounce_is_a_parameter(self):
        self.assertTrue(self._open(since_last_check_s=0.6, debounce_s=0.5))


class TestMidrunTableGate(unittest.TestCase):
    """The mid-run tool-table edge (operator 2026-09-29): a running program
    measured a tool and keeps cutting — the idle gate never opens before M2,
    so this edge re-parses during the run, pinned, in AUTO only."""

    def _open(self, **over):
        kw = dict(active_file="/x.ngc", refresh_running=False, preview_available=True,
                  task_mode_auto=True, interp_idle=False,
                  since_last_check_s=2.5)
        kw.update(over)
        return gateway_util.midrun_table_gate_open(**kw)

    def test_open_while_a_program_runs(self):
        self.assertTrue(self._open())

    def test_idle_is_the_idle_edges_turn(self):
        self.assertFalse(self._open(interp_idle=True))

    def test_an_mdi_measure_waits_for_the_idle_edge(self):
        # Measure Current is an MDI: the idle edge re-parses with LIVE seeds
        # seconds later — a pinned parse there would be wasted work.
        self.assertFalse(self._open(task_mode_auto=False))

    def test_each_precondition_closes_it(self):
        self.assertFalse(self._open(active_file=""))
        self.assertFalse(self._open(refresh_running=True))
        self.assertFalse(self._open(preview_available=False))
        self.assertFalse(self._open(since_last_check_s=1.9))


class TestPinnedParseOutlived(unittest.TestCase):
    """A pinned (mid-run) parse whose run has ended is cancelled (operator
    2026-10-20: a limit refusal stopped the run 1.7 s after the measurement,
    the pinned parse ran 14 s on, then the idle edge parsed again)."""

    def test_a_pinned_parse_ends_with_its_run(self):
        self.assertEqual(gateway_util.pinned_parse_outlived({"pinned": True}, True), "run_ended")

    def test_while_the_run_goes_on_or_pauses_it_stays(self):
        self.assertIsNone(gateway_util.pinned_parse_outlived({"pinned": True}, False))

    def test_an_idle_parse_is_none_of_its_business(self):
        self.assertIsNone(gateway_util.pinned_parse_outlived({"reason": "tool_offset"}, True))
        self.assertIsNone(gateway_util.pinned_parse_outlived(None, True))


class TestMidrunTableAction(unittest.TestCase):
    """What a mid-run table drift becomes (Codex R41 MR-I04): a pinned
    re-parse, or a stale mark the viewer shows until the idle edge."""

    def test_no_drift_nothing(self):
        self.assertEqual(gateway_util.midrun_table_action(None, True, True, False), (None, None))

    def test_pinnable_re_parses(self):
        self.assertEqual(gateway_util.midrun_table_action("table_mtime", True, True, False), ("pinned", None))

    def test_a_refused_config_marks_stale(self):
        self.assertEqual(gateway_util.midrun_table_action("table_row", True, True, True), ("stale", "unsupported"))

    def test_no_basis_marks_stale(self):
        self.assertEqual(gateway_util.midrun_table_action("table_mtime", False, True, False), ("stale", "no-basis"))
        self.assertEqual(gateway_util.midrun_table_action("table_mtime", True, False, False), ("stale", "no-basis"))


class TestTloDriftTableOnly(unittest.TestCase):
    """Mid-run only the TABLE signals count: the applied offset and the
    loaded tool are the running program's own state (its G43, its M6)."""

    META = {"table_path": "/cfg/tool.tbl", "table_mtime": 100.0,
            "tlos": [[13, 0.0, 0.0, 48.19895, 8.0]],
            "applied_tlo": [0.0, 0.0, 0.0], "loaded_tool": 1}

    def test_the_program_own_g43_and_m6_are_no_drift(self):
        f = gateway_util.evaluate_tlo_drift
        # without table_only the program's M6 fires (the idle edge's reason) …
        self.assertEqual(f(self.META, 100.0, 13), "tool_loaded")
        # … mid-run it is the program's state
        self.assertIsNone(f(self.META, 100.0, 13, table_only=True))

    def test_a_measured_tool_is_drift(self):
        f = gateway_util.evaluate_tlo_drift
        self.assertEqual(f(self.META, 101.0, None, table_only=True), "table_mtime")
        # the file time already new but STAT still reading the old rows
        # when the parse ran: the rows settle it once STAT has the new length
        self.assertEqual(f(self.META, 100.0, None, table_rows=[(13, 32.47955)],
                           table_only=True), "table_row")
        self.assertIsNone(f(self.META, 100.0, None, table_rows=[(13, 48.19895)],
                            table_only=True))


class TestSecondMeasurementDuringAPinnedParse(unittest.TestCase):
    """Codex R40 answer 4: a table written again while a pinned parse runs
    is not lost (single flight, no cancel): that parse carries the file time
    read BEFORE its status read (native_pinned_probe pins the order), so the
    mid-run edge fires exactly once more with the last table — then rests."""

    def test_one_follow_up_then_quiet(self):
        f = gateway_util.evaluate_tlo_drift
        t_first, t_second = 100.0, 105.0
        # the pinned parse started after the first measurement (t_first) and
        # read that time; the second measurement wrote at t_second meanwhile
        meta = {"table_mtime": t_first, "tlos": [[13, 0, 0, 65.0, 8.0]]}
        self.assertEqual(f(meta, t_second, None, table_rows=[(13, 64.5)], table_only=True),
                         "table_mtime")
        # the follow-up parse read t_second and the second length: quiet
        meta2 = {"table_mtime": t_second, "tlos": [[13, 0, 0, 64.5, 8.0]]}
        self.assertIsNone(f(meta2, t_second, None, table_rows=[(13, 64.5)], table_only=True))


class TestSeededToolMeta(unittest.TestCase):
    """What a parse reports as its tool state (the idle TLO edge's baseline)."""

    def test_an_ordinary_parse_reports_the_live_state(self):
        self.assertEqual(gateway_util.seeded_tool_meta((0.0, 0.0, 20.0, 0, 0, 0, 0, 0, 0), 3),
                         ([0.0, 0.0, 20.0], 3, {3}))
        self.assertEqual(gateway_util.seeded_tool_meta(None, 0), (None, 0, set()))

    def test_a_pinned_parse_reports_its_seed_not_the_running_program(self):
        # mid-run: the program's G43 H13 applies 32.48 with T13 loaded; the
        # parse was seeded with the start state (no offset, T1 loaded)
        applied, loaded, extra = gateway_util.seeded_tool_meta(
            (0.0, 0.0, 32.48), 13, {"applied_tlo": [0.0, 0.0, 0.0], "loaded_tool": 1})
        self.assertEqual((applied, loaded), ([0.0, 0.0, 0.0], 1))
        # both rows ride parse_tlos: T13's measured length is the point
        self.assertEqual(extra, {13, 1})
        # … so after the run the idle edge sees the program's M6 as ONE drift
        # and re-parses (the spindle pocket a bare G43 reads); the program's
        # own G43 is none (the payload never depends on the applied offset)
        meta = {"table_mtime": 5.0, "tlos": [], "applied_tlo": applied, "loaded_tool": loaded}
        self.assertEqual(gateway_util.evaluate_tlo_drift(meta, 5.0, 13), "tool_loaded")
        self.assertIsNone(gateway_util.evaluate_tlo_drift(dict(meta, loaded_tool=13), 5.0, 13))


class TestStartTloSeed(unittest.TestCase):
    """The tool state a program STARTS with (VP-I20, plan Fassungen 3–6)."""

    XYZ = 7          # axis mask X Y Z
    XYZAC = 1 | 2 | 4 | 8 | 32

    def test_live_g43_is_a_known_start_seeded_with_g43_1(self):
        seed = gateway_util.start_tlo_seed((0.0, 0.0, 65.0512) + (0.0,) * 6,
                                           (10, 430, 540), self.XYZAC)
        self.assertEqual(seed, {"known": True, "xyz": [0.0, 0.0, 65.0512], "mode": 430,
                                "reason": None})
        self.assertEqual(gateway_util.start_tlo_initcode(seed, self.XYZAC),
                         "G43.1 X0.000000000 Y0.000000000 Z65.051200000")
        # G43.1 / G43.2 are the same start state
        for code in (431, 432):
            self.assertEqual(gateway_util.start_tlo_seed((0, 0, 1.5) + (0,) * 6, (code,), self.XYZ)["mode"], 430)

    def test_live_g49_is_a_known_zero_start_with_no_init_line(self):
        seed = gateway_util.start_tlo_seed((0.0,) * 9, (10, 490), self.XYZ)
        self.assertEqual(seed, {"known": True, "xyz": [0.0, 0.0, 0.0], "mode": 490, "reason": None})
        self.assertIsNone(gateway_util.start_tlo_initcode(seed, self.XYZ))

    def test_an_unknown_start_is_never_guessed(self):
        f = gateway_util.start_tlo_seed
        cases = {
            "no tool offset read": f(None, (430,), self.XYZ),
            "no tool offset mode read": f((0, 0, 1) + (0,) * 6, (10, 540), self.XYZ),
            "stat: tool offset not finite": f((0, 0, float("nan")) + (0,) * 6, (430,), self.XYZ),
            "tool offset in A–W": f((0, 0, 1, 0.5) + (0,) * 5, (430,), self.XYZAC),
            "G49 with a non-zero tool offset": f((0, 0, 1) + (0,) * 6, (490,), self.XYZ),
            "tool offset on Y, which the machine lacks": f((0, 2, 1) + (0,) * 6, (430,), 1 | 4),
            "pinned parse without a start seed": f(None, None, self.XYZ,
                                                   seed_tool={"applied_tlo": [0, 0, 1], "loaded_tool": 1}),
        }
        for reason, seed in cases.items():
            self.assertEqual(seed, {"known": False, "xyz": None, "mode": None, "reason": reason}, reason)
            self.assertIsNone(gateway_util.start_tlo_initcode(seed, self.XYZ), reason)

    def test_one_read_point_the_override_then_the_pinned_seed_then_stat(self):
        f = gateway_util.start_tlo_seed
        live = ((0, 0, 99.0) + (0,) * 6, (430,))
        self.assertEqual(f(*live, self.XYZ, override={"xyz": [0, 0, 10], "mode": 430})["xyz"], [0, 0, 10])
        pinned = f(*live, self.XYZ, seed_tool={"applied_tlo": [0, 0, 20], "start_mode": 430, "loaded_tool": 1})
        self.assertEqual((pinned["xyz"], pinned["mode"]), ([0, 0, 20], 430))
        self.assertEqual(f(*live, self.XYZ, seed_tool={"applied_tlo": [0, 0, 0], "start_mode": 490})["mode"], 490)
        self.assertEqual(f(*live, self.XYZ)["xyz"], [0, 0, 99.0])

    def test_the_init_line_names_only_axes_the_machine_has(self):
        seed = gateway_util.start_tlo_seed((0, 0, 3) + (0,) * 6, (430,), 1 | 4)   # X Z lathe-style mask
        self.assertEqual(gateway_util.start_tlo_initcode(seed, 1 | 4), "G43.1 X0.000000000 Z3.000000000")


class TestComparePreviewPayloads(unittest.TestCase):
    """The verify's equality contract (VP-I20, plan Fassungen 4–6, Codex R55)."""

    @staticmethod
    def payload(start_z, rapid, feed=(), rows=None, **extra):
        import numpy as np
        rapid = [list(p) for p in rapid]
        feed = [list(p) for p in feed]
        rseq = list(range(1, len(rapid) + 1))
        fseq = list(range(len(rapid) + 1, len(rapid) + len(feed) + 1))
        p = {"file": "/p.ngc", "preview_schema": 10, "start_known": True,
             "tlo_start": [0.0, 0.0, start_z],
             "rapid": np.asarray(rapid, dtype="<f4").reshape(-1, 3).tobytes(),
             "rapid_seq": np.asarray(rseq, dtype="<u4").tobytes(),
             "feed": np.asarray(feed, dtype="<f4").reshape(-1, 3).tobytes(),
             "feed_seq": np.asarray(fseq, dtype="<u4").tobytes(),
             "violations": [], "violations_total": 0,
             "rapid_outside": bytes(len(rapid)), "feed_outside": bytes(len(feed)),
             "stats": {"rapidDist": 1.0}}
        if rows is not None:
            p["tlo_events"] = rows
        allp = feed + rapid
        if feed:
            import numpy as np
            f = np.asarray(feed, float); r = np.asarray(rapid, float) if rapid else f
            mn = f.min(0); mx = f.max(0)
            mn[:2] = np.minimum(mn[:2], r.min(0)[:2]); mx[:2] = np.maximum(mx[:2], r.max(0)[:2])
            p["bounds"] = {"min": mn.tolist(), "max": mx.tolist()}
        else:
            p["bounds"] = None
        a = np.asarray(allp, float)
        p["motion_bounds"] = {"min": a.min(0).tolist(), "max": a.max(0).tolist()} if allp else None
        p.update(extra)
        return p

    def test_a_g53_prefix_is_the_same_after_normalisation(self):
        # G53 Z0 under start 65.0512 / 65.0562 (G54 Z -109.725): program Z
        # 44.6738 / 44.6688 — the same machine point; then G43 H13 (row at
        # seq 2) and an absolute move: bit-equal
        rows = [[2, 0.0, 0.0, 65.0512, -1]]
        old = self.payload(65.0512, [(0, 0, 44.6738), (301.014, 167.906, 44.6738)],
                           feed=[(301.014, 167.906, 15.0)], rows=rows)
        new = self.payload(65.0562, [(0, 0, 44.6688), (301.014, 167.906, 44.6688)],
                           feed=[(301.014, 167.906, 15.0)], rows=rows)
        self.assertEqual(gateway_util.compare_preview_payloads(old, new), (True, "same"))
        self.assertEqual(gateway_util.compare_preview_payloads(new, old), (True, "same"))

    def test_a_pre_point_that_did_not_follow_the_offset_differs(self):
        # program Z unchanged although the start moved: the machine point moved
        old = self.payload(10.0, [(0, 0, 40.0)])
        new = self.payload(10.005, [(0, 0, 40.0)])
        same, why = gateway_util.compare_preview_payloads(old, new)
        self.assertFalse(same)
        self.assertIn("before the first TLO row", why)
        # … but one float32 rounding is no difference
        self.assertTrue(gateway_util.compare_preview_payloads(
            self.payload(10.0, [(0, 0, 40.0)]), self.payload(10.005, [(0, 0, 39.995)]))[0])

    def test_after_the_first_row_points_compare_bit_for_bit(self):
        rows = [[0, 0.0, 0.0, 0.0, -1]]
        old = self.payload(10.0, [(0, 0, 40.0)], rows=rows)
        new = self.payload(20.0, [(0, 0, 40.00001)], rows=rows)
        self.assertEqual(gateway_util.compare_preview_payloads(old, new),
                         (False, "rapid: a point after the first TLO row differs"))

    def test_rows_flags_counts_and_every_other_field_compare_exactly(self):
        f = gateway_util.compare_preview_payloads
        base = dict(rows=[[0, 0.0, 0.0, 10.0, -1]])
        a = self.payload(10.0, [(0, 0, 1.0)], **base)
        self.assertFalse(f(a, self.payload(10.0, [(0, 0, 1.0)], rows=[[0, 0.0, 0.0, 10.0, 3]]))[0], "row tool")
        self.assertFalse(f(a, self.payload(10.0, [(0, 0, 1.0)], rows=[[0, 0.0, 0.0, 10.000001, -1]]))[0], "row vector")
        self.assertFalse(f(a, self.payload(10.0, [(0, 0, 1.0), (1, 0, 1.0)], **base))[0], "point count")
        self.assertFalse(f(a, self.payload(10.0, [(0, 0, 1.0)], rapid_outside=b"\x01", **base))[0], "flag")
        self.assertFalse(f(a, self.payload(10.0, [(0, 0, 1.0)], stats={"rapidDist": 1.5}, **base))[0], "stats")
        self.assertFalse(f(a, self.payload(10.0, [(0, 0, 1.0)], parse_refused={"line": 2}, **base))[0], "new field")
        self.assertFalse(f(a, self.payload(10.0, [(0, 0, 1.0)], violations=[{"line": 2}], **base))[0], "verdict")
        self.assertTrue(f(a, self.payload(10.0, [(0, 0, 1.0)], **base))[0])

    def test_bounds_are_recomputed_from_the_normalised_points(self):
        # the only rapid is a pre point: its normalised position is the box
        old = self.payload(10.0, [(0, 0, 40.0)], feed=[(5, 0, 1.0)], rows=[[1, 0.0, 0.0, 0.0, -1]])
        new = self.payload(20.0, [(0, 0, 30.0)], feed=[(5, 0, 1.0)], rows=[[1, 0.0, 0.0, 0.0, -1]])
        self.assertEqual(gateway_util.compare_preview_payloads(old, new), (True, "same"))
        bad = dict(new, motion_bounds={"min": [0, 0, 1.0], "max": [5, 0, 40.0]})
        self.assertEqual(gateway_util.compare_preview_payloads(old, bad), (False, "field motion_bounds differs"))

    def test_an_unknown_start_is_never_the_same(self):
        a = self.payload(10.0, [(0, 0, 1.0)])
        self.assertEqual(gateway_util.compare_preview_payloads(dict(a, start_known=False), a),
                         (False, "start unknown"))
        self.assertEqual(gateway_util.compare_preview_payloads(a, dict(a, start_known=False)),
                         (False, "start unknown"))


class TestStartDrift(unittest.TestCase):
    """The idle edge of the start tool state (VP-I20, plan Fassungen 4–6)."""

    META = {"table_mtime": 5.0, "tlos": [], "loaded_tool": 13, "start_known": True,
            "tlo_start": [0.0, 0.0, 65.0512], "start_mode": 430, "start_reason": None}

    @staticmethod
    def live(z, mode=430, known=True):
        if not known:
            return {"known": False, "xyz": None, "mode": None, "reason": "x"}
        return {"known": True, "xyz": [0.0, 0.0, z], "mode": mode, "reason": None}

    def test_any_actual_change_is_verified_and_nothing_else(self):
        f = gateway_util.evaluate_start_drift
        self.assertIsNone(f(self.META, None, self.live(65.0512)), "Δ = 0")
        self.assertIsNone(f(self.META, None, self.live(65.0512 + 1e-12)), "bit noise")
        self.assertEqual(f(self.META, None, self.live(65.0562)), "tool_offset", "5 µm")
        self.assertEqual(f(self.META, None, self.live(65.0512, mode=490)), "tool_offset", "mode")
        self.assertEqual(f(self.META, None, self.live(0, known=False)), "tool_offset",
                         "the start became unknown: the verify withholds the verdict")

    def test_after_a_verify_the_basis_is_the_reference_so_it_never_loops(self):
        f = gateway_util.evaluate_start_drift
        basis = {"xyz": [0.0, 0.0, 65.0562], "mode": 430}
        self.assertIsNone(f(self.META, basis, self.live(65.0562)))
        self.assertEqual(f(self.META, basis, self.live(65.0512)), "tool_offset", "and back")

    def test_an_unknown_published_start_reparses_once_when_it_becomes_known(self):
        f = gateway_util.evaluate_start_drift
        meta = dict(self.META, start_known=False, tlo_start=None, start_mode=None, start_reason="x")
        self.assertEqual(f(meta, None, self.live(65.0512)), "start_unknown")
        self.assertIsNone(f(meta, None, self.live(0, known=False)), "still unknown: no loop")

    def test_an_older_workers_meta_makes_no_claim(self):
        legacy = {"table_mtime": 5.0, "tlos": [], "applied_tlo": [0, 0, 1.0], "loaded_tool": 13}
        self.assertIsNone(gateway_util.evaluate_start_drift(legacy, None, self.live(9.0)))
        self.assertIsNone(gateway_util.evaluate_start_drift(None, None, self.live(9.0)))

    def test_a_running_parse_whose_seed_the_live_start_left_is_stale(self):
        f = gateway_util.inflight_stale_reason
        inflight = {"rotary_seed": None, "kins_seed": None, "wcs_off": None,
                    "tlo_seed": self.live(65.0512)}
        args = (None, None, None, None, None, None)
        self.assertIsNone(f(inflight, *args, live_start=self.live(65.0512)))
        self.assertEqual(f(inflight, *args, live_start=self.live(65.0562)), "tool_offset")
        self.assertIsNone(f(dict(inflight, tlo_seed=None), *args, live_start=self.live(1.0)), "no seed: no claim")


class TestPercentDelimiter(unittest.TestCase):
    """A leading `%` line is where the interpreter runs the initcodes."""

    def test_the_first_non_blank_line_alone(self):
        f = gateway_util.percent_delimiter_line
        self.assertEqual(f(["%\n", "G21\n"]), 1)
        self.assertEqual(f(["\n", "  %  \n", "G0 X1\n"]), 2)
        self.assertIsNone(f(["G21\n", "%\n"]), "a `%` after program text is no leading delimiter")
        self.assertIsNone(f(["% G21\n"]), "nothing but `%` on the line")
        self.assertIsNone(f([]))
        self.assertIsNone(f(["\n", "  \n"]))

    def test_it_reads_no_further_than_the_first_non_blank_line(self):
        def lines():
            yield "%\n"
            raise AssertionError("read past the delimiter")
        self.assertEqual(gateway_util.percent_delimiter_line(lines()), 1)


@unittest.skipUnless(_HAVE_RS274, "rs274 (LinuxCNC python) not importable")
class TestCanonInitPhase(unittest.TestCase):
    """A `%` file's initcodes run right after the `%` line's next_line (always
    sequence 1); the phase is decided by that ORDER, never by a number
    (VP-I20, Codex R58 VP-I22)."""

    def _canon(self, pct=True):
        c, ns = TestTloEvents._canon(self)
        c.percent_delimited = pct
        return c, ns

    def test_the_init_block_after_the_percent_line_records_nothing(self):
        c, ns = self._canon()
        c.next_line(ns(sequence_number=0))
        c.next_line(ns(sequence_number=1))          # the `%` line
        self.assertIsNone(c.basis_at_start, "no program line ran yet")
        c.straight_traverse(0, 0, 0, 0, 0, 0, 0, 0, 0)   # the rotary sync
        c.tool_offset(0, 0, 10 / 25.4, 0, 0, 0, 0, 0, 0)   # the start seed
        self.assertEqual((c.rapid, c.tlo_events, c.unknown_start), ([], [], []))
        c.next_line(ns(sequence_number=3))          # the first program line
        self.assertIsNotNone(c.basis_at_start)
        c.straight_traverse(0, 0, -10 / 25.4, 0, 0, 0, 0, 0, 0)
        self.assertEqual([r[0] for r in c.rapid], [3])

    def test_a_later_line_1_is_program_a_subroutine_s_own_offset(self):
        # Codex R58: a sub whose G43.1 sits on ITS line 2 (or 1) after the
        # init phase ended — a number never decides
        c, ns = self._canon()
        for n in (0, 1, 3):
            c.next_line(ns(sequence_number=n))
        c.next_line(ns(sequence_number=1))          # the sub's line 1
        c.tool_offset(0, 0, 20 / 25.4, 0, 0, 0, 0, 0, 0)
        self.assertEqual(len(c.tlo_events), 1)

    def test_without_a_delimiter_line_1_is_a_program_line(self):
        c, ns = self._canon(pct=False)
        c.next_line(ns(sequence_number=1))
        c.tool_offset(0, 0, 1, 0, 0, 0, 0, 0, 0)
        self.assertEqual(len(c.tlo_events), 1)


class TestProgramEndKinsType(unittest.TestCase):
    """The load-time lint input: what the program itself leaves the kins in."""

    def test_no_markers_is_not_applicable(self):
        self.assertIsNone(gateway_util.program_end_kins_type([]))
        self.assertIsNone(gateway_util.program_end_kins_type(None))

    def test_last_marker_wins(self):
        self.assertEqual(gateway_util.program_end_kins_type([(3, 0), (9, 2)]), 2)
        self.assertEqual(gateway_util.program_end_kins_type([(3, 2), (40, 0)]), 0)
        self.assertEqual(gateway_util.program_end_kins_type([(3, 1)]), 1)

    def test_garbage_is_none_not_a_guess(self):
        self.assertIsNone(gateway_util.program_end_kins_type([(3, "x")]))


class TestRotaryCommands(unittest.TestCase):
    """The rotary-boundary wire field (2026-09-11): which source lines
    command a rotary axis, and where the program first commands each."""

    def test_rotary_letters_on_line_forms(self):
        f = gateway_util.rotary_letters_on_line
        self.assertEqual(f("G0 A0"), "A")
        self.assertEqual(f("G1 X5 B#100"), "B")
        self.assertEqual(f("G1 A[#1+2]"), "A")
        self.assertEqual(f("G0 A#<ang>"), "A")
        self.assertEqual(f("N10G1X5C-3.5"), "C")
        self.assertEqual(f("G1 A 10"), "A")
        self.assertEqual(f("G0 X1 A0 C90"), "AC")
        self.assertEqual(f("G1 X1 (A5)"), "")
        self.assertEqual(f("G1 X1 ;A5"), "")
        self.assertEqual(f("G10 L2 P1 A30"), "")
        self.assertEqual(f("N10G10L2P1A30"), "")
        self.assertEqual(f("G92 C0"), "")
        self.assertEqual(f("G92.1"), "")
        self.assertEqual(f("o<a1> call"), "")
        self.assertEqual(f("#<_a_angle> = 5"), "")
        self.assertEqual(f("X[ABS[#1]] Y[ACOS[0.5]] Z[ATAN[1]/[2]]"), "")
        self.assertEqual(f("G28"), "ABC")
        self.assertEqual(f("G30"), "ABC")
        self.assertEqual(f("G28.1"), "")
        self.assertEqual(f("G28 X0"), "")
        self.assertEqual(f("G28 A#1"), "A")
        self.assertEqual(f(""), "")
        self.assertEqual(f("   "), "")
        self.assertEqual(f("G1 X5 (rough) A10"), "A")   # a word AFTER an inline comment
        # any value the interpreter takes (Fable on R888)
        self.assertEqual(f("G0 X1 A sin[0]"), "A")
        self.assertEqual(f("G0 A--5 B-cos[#1] C+-#<c>"), "ABC")
        self.assertEqual(f("G0 X acos[0.5] Y-atan[1]/[2] Z abs[-3]"), "")
        self.assertEqual(f("#1 = acos[0.5]"), "")
        self.assertEqual(f("o100 if [#1 GT abs[#2]]"), "")
        self.assertEqual(f("G28 X sin[0]"), "")
        self.assertEqual(f("G0 A # <q> B-#  <a 1>"), "AB")
        self.assertEqual(f("# <a1> = asin[0.3]"), "")
        self.assertEqual(f("o <a5> call"), "")
        # `$`, `@` and `^` are words too, and a G takes a sign (Codex R889 MT-I413)
        self.assertEqual((f("G0 X1 M5 $acos[1]"), f("M5 $0 A cos[90]"), f("G0 @5 ^acos[.5]"), f("G0 @asin[.5] ^30 C2")), ("", "A", "", "C"))
        self.assertEqual((f("G+28"), f("G - - 30"), f("G+28 X0"), f("G+92 A5")), ("ABC", "ABC", "", ""))
        self.assertEqual((f("G28.0"), f("G30."), f("G28.1"), f("G30.1")), ("ABC", "ABC", "", ""))

    @unittest.skipIf(os.environ.get("LCNC_NO_BINDING") == "1", "LCNC_NO_BINDING=1: no LinuxCNC in this job")
    def test_the_interpreter_moves_the_axes_the_scan_names(self):
        """Random lines through LinuxCNC's own rs274: before each one A, B and
        C stand at 777.7; the ones the line moves are the ones it commands."""
        import random
        import shutil
        import subprocess
        rng = random.Random(888)
        rs274 = shutil.which("rs274")
        self.assertIsNotNone(rs274, "rs274 is part of LinuxCNC — set LCNC_NO_BINDING=1 where there is none")

        def value(depth=0):
            n = rng.choice(["5", "12.5", ".5", "0", "0.", "1 2", "3 . 5"])
            if depth > 2 or rng.random() < 0.3:
                return rng.choice(["", "", "-", "+", "- ", "+ "]) + n
            inner = value(depth + 1)
            return rng.choice([
                f"[{inner} + {value(depth + 1)}]", f"[{inner}]", "#5", "#<a_1>", "-#5", "- -" + n, "+-" + n, "-+#5", "#[2+3]",
                f"sin[{inner}]", f"- cos[{inner}]", f"tan[{n}]", "asin[.5]", "acos[0.5]", "-acos[.1]", f"atan[{inner}]/[2]",
                f"abs[{inner}]", "exp[1.5]", f"fix[{inner}]", f"fup[{inner}]", f"round[{inner}]", "ln[2]", "sqrt[2]", "exists[#<a_1>]"])
        lines = []
        for _ in range(400):
            letters = rng.sample("XYZABC", rng.randint(1, 4))
            if not {"X", "Y"} & set(letters):
                letters += rng.choice([[], ["@", "^"]])
            words = [w + rng.choice(["", " ", "  "]) + value() for w in letters]
            words += rng.sample([rng.choice(["F100", "F abs[-90]"]), "S 1 0", rng.choice(["M5", "M5 $0", "M5 $acos[1]", "M5 $asin[0]", "M5 $ atan[0]/[1]"]), "#7=" + value(), "#<b_1>=" + value(), "#[3+5]=" + value()],
                                rng.randint(0, 2))
            rng.shuffle(words)
            line = rng.choice(["G0", "g0", "G 0 0", "N10 G0", "G+0"]) + rng.choice([" ", ""]) + rng.choice([" ", ""]).join(words)
            if rng.random() < 0.5:   # a blank counts nowhere: inside a number, a function's name, a parameter's
                line = "".join(c + rng.choice(["", "", "", " ", "\t"]) for c in line)
            if rng.random() < 0.3:
                line = "".join(rng.choice([c.lower(), c.upper()]) for c in line)
            lines.append(line + rng.choice(["", " (A5)"]) + rng.choice(["", " ; A5", " (asin[7])"]))
        text = "G21 G90\n#5 = acos[0.2]\n#<a_1> = 3\n" + "".join(
            f"G0 X777.7 Y777.7 Z777.7 A777.7 B777.7 C777.7\n{ln}\nG4 P0.{i + 1:04d}\n" for i, ln in enumerate(lines)) + "M2\n"
        with tempfile.TemporaryDirectory() as d:
            ngc = os.path.join(d, "t.ngc")
            with open(ngc, "w") as f:
                f.write(text)
            # a HOME of its own: rs274 makes $HOME/.tool.mmap anew, the tool table of a LinuxCNC running here (Codex R889 MT-I412)
            r = subprocess.run([str(rs274), "-g", ngc], cwd=d, capture_output=True, text=True, timeout=60, env={**os.environ, "HOME": d})
            self.assertTrue(os.path.exists(os.path.join(d, ".tool.mmap")), "the tool data went to the run's own HOME")
        self.assertEqual(r.returncode, 0, r.stderr)
        pos, got = None, []
        for row in r.stdout.splitlines():
            if "STRAIGHT_TRAVERSE(" in row:
                pos = [float(v) for v in row.split("(", 1)[1].rstrip(")").split(",")]
            elif "DWELL(" in row and pos:
                got.append("".join(c for c, v in zip("ABC", pos[3:], strict=True) if v != 777.7))
        said = [gateway_util.rotary_letters_on_line(ln) for ln in lines]
        self.assertEqual([(ln, g) for ln, g in zip(lines, got, strict=True)], list(zip(lines, said, strict=True)))
        self.assertGreater(len(set(said)), 6)

    def test_rotary_word_lines_numbers_the_candidate_lines(self):
        text = "G21 G90\nG0 X0 Y0\nG0 A0 C0 (safe)\nG1 X5\n(A5 in a comment)\nG1 B[#1]\nM2\n"
        self.assertEqual(gateway_util.rotary_word_lines(text), {3: "AC", 6: "B"})
        self.assertEqual(gateway_util.rotary_word_lines(""), {})
        self.assertEqual(gateway_util.rotary_word_lines("G0 X1\nG1 Y2\n"), {})
        # TWP-10: bare G28/G30 reach the scan (they command every axis);
        # storage, explicit-axis and commented forms are unchanged.
        self.assertEqual(
            gateway_util.rotary_word_lines("G0 X0\nG30\nG28.1\nG28 X0\n(G30)\ng 28\nG1 A5\n"),
            {2: "ABC", 6: "ABC", 7: "A"})

    def test_storage_and_explicit_axis_forms_unchanged(self):
        self.assertEqual(gateway_util.rotary_word_lines("G28.1\nG30.1\nG28 X0\nG28 A#1\n(G30)\n"),
                         {4: "A"})

    def test_bare_g30_equal_to_the_seed_is_the_commanded_boundary(self):
        # The review probe: a bare G30 whose reference angle equals the seed
        # moves nothing (the endpoint test is blind) — only the text can
        # tell, and the prefilter dropped the line. Now: A commanded at 2.
        r = gateway_util.first_rotary_commands(
            self._streams(self._seg(1, 1), self._seg(2, 2), self._seg(3, 3)),
            {"A": 0.0}, gateway_util.rotary_word_lines("G0 X0\nG30\nG1 X5\n"))
        self.assertEqual(r, {"A": 2, "unknown": None})
        # CRLF endings and a word after a comment on the same line
        self.assertEqual(gateway_util.rotary_word_lines("G0 X1\r\nG1 X5 (r) A10\r\n"), {2: "A"})

    def test_a_command_written_with_blanks_is_the_boundary(self):
        """Codex R888 MT-I411: blanks behind the sign or in a number — the
        interpreter drops them. At the start angle only the text tells."""
        for line in ("G0 X1 A+ 0", "G0 X1 A + 0", "G0 X1 a -\t0.", "G0 X1 A 0", "G0 X1 A+ [0]", "G0 X1 A- #1", "G0 A+ .0 X1",
                     "G2 8", "g 3 0", "G 0 2 8"):
            for tail in ("", " ; A", " (A5)", " ; run"):
                text = f"G21 G90\n{line}{tail}\n#1 = 7\nG1 X2 F100\n"
                rows = gateway_util.rotary_word_lines(text)
                self.assertEqual(rows, {2: "A" if "X1" in line else "ABC"}, line + tail)
                r = gateway_util.first_rotary_commands(
                    self._streams(self._seg(1, 1), self._seg(2, 2), self._seg(3, 4)), {"A": 0.0}, rows)
                self.assertEqual(r, {"A": 2, "unknown": None}, line + tail)

    def _seg(self, seq, line, a=0.0, b=0.0, c=0.0, cons=True):
        return (seq, line, (a, b, c), cons)

    def _streams(self, *segs):
        # one stream in seq order
        return [([s[0] for s in segs], [s[1] for s in segs], [s[2] for s in segs], [s[3] for s in segs])]

    def test_xyz_only_program_inherits_everything(self):
        r = gateway_util.first_rotary_commands(
            self._streams(self._seg(1, 1), self._seg(2, 2), self._seg(3, 3)),
            {"A": 0.0, "B": 0.0, "C": 0.0}, {})
        self.assertEqual(r, {"A": None, "B": None, "C": None, "unknown": None})

    def test_explicit_zero_at_the_seed_is_found_by_the_text(self):
        # `G0 A0 C0` at seed 0: the values cannot tell — the words can.
        r = gateway_util.first_rotary_commands(
            self._streams(self._seg(1, 1), self._seg(2, 2), self._seg(3, 3)),
            {"A": 0.0, "B": 0.0, "C": 0.0}, {2: "AC"})
        self.assertEqual(r, {"A": 2, "B": None, "C": 2, "unknown": None})

    def test_value_moved_away_from_the_seed_is_a_command(self):
        r = gateway_util.first_rotary_commands(
            self._streams(self._seg(1, 1), self._seg(2, 2, a=30.0), self._seg(3, 3, a=30.0, c=10.0)),
            {"A": 0.0, "B": 0.0, "C": 0.0}, {})
        self.assertEqual(r, {"A": 2, "B": None, "C": 3, "unknown": None})

    def test_seed_epsilon_and_non_zero_seed(self):
        r = gateway_util.first_rotary_commands(
            self._streams(self._seg(1, 1, a=35.0000001), self._seg(2, 2, a=35.1)),
            {"A": 35.0}, {})
        self.assertEqual(r, {"A": 2, "unknown": None})

    def test_relabel_vertices_never_command(self):
        r = gateway_util.first_rotary_commands(
            self._streams(self._seg(2, 1), self._seg(3, 0, a=30.0), self._seg(4, 2, a=30.0)),
            {"A": 0.0}, {}, relabel_seqs={3})
        self.assertEqual(r, {"A": 4, "unknown": None})

    def test_unknown_where_the_text_cannot_be_consulted(self):
        # seq 2 lies inside a marked sub span (not consultable) with A still
        # pending -> unknown = 2; A is later found by value at 4 and still
        # reported (a command is a command); B never.
        r = gateway_util.first_rotary_commands(
            self._streams(self._seg(1, 1), self._seg(2, 7, cons=False), self._seg(3, 8, cons=False),
                          self._seg(4, 3, a=30.0)),
            {"A": 0.0, "B": 0.0}, {})
        self.assertEqual(r, {"A": 4, "B": None, "unknown": 2})

    def test_no_unknown_once_every_letter_is_commanded(self):
        r = gateway_util.first_rotary_commands(
            self._streams(self._seg(1, 1), self._seg(2, 2, a=1.0), self._seg(3, 0, cons=False)),
            {"A": 0.0}, {})
        self.assertEqual(r, {"A": 2, "unknown": None})

    def test_value_inside_a_span_counts_even_when_not_consultable(self):
        r = gateway_util.first_rotary_commands(
            self._streams(self._seg(1, 1), self._seg(2, 5, a=12.0, cons=False)),
            {"A": 0.0}, {})
        self.assertEqual(r, {"A": 2, "unknown": None})

    def test_two_streams_merge_by_seq(self):
        feed = ([2, 4], [2, 4], [(0, 0, 0), (0, 0, 0)], [True, True])
        rapid = ([1, 3], [1, 3], [(0, 0, 0), (0, 0, 20.0)], [True, True])
        r = gateway_util.first_rotary_commands([feed, rapid], {"A": 0.0, "C": 0.0}, {4: "A"})
        self.assertEqual(r, {"A": 4, "C": 3, "unknown": None})

    def test_no_seed_no_claim(self):
        self.assertEqual(gateway_util.first_rotary_commands(self._streams(self._seg(1, 1)), None, {}),
                         {"unknown": None})
        self.assertEqual(gateway_util.first_rotary_commands([], {"A": 0.0}, {}), {"A": None, "unknown": None})


class TestModeSwitchIgnoredMessage(unittest.TestCase):
    """Codex R62: an ignored mode switch names what is SEEN, never a jog it
    did not see."""
    def msg(self, **kw):
        base = dict(jogging=False, machine_on=True, homed=True, coordinated=True)
        base.update(kw)
        return gateway_util.mode_switch_ignored_message("AUTO", "MANUAL", **base)

    def test_a_jog_the_gateway_started_is_named_with_its_remedy(self):
        self.assertEqual(self.msg(jogging=True), "LinuxCNC kept MANUAL (asked for AUTO): a jog is active — release it")

    def test_an_unhomed_machine_is_never_called_a_jog(self):
        m = self.msg(homed=False)
        self.assertNotIn("jog", m)
        self.assertIn("not all joints are homed", m)

    def test_nothing_seen_says_only_what_was_asked_and_what_stayed(self):
        self.assertEqual(self.msg(), "LinuxCNC kept MANUAL (asked for AUTO)")
        self.assertEqual(self.msg(machine_on=None, homed=None), "LinuxCNC kept MANUAL (asked for AUTO)")

    def test_homing_counts_only_for_a_coordinated_mode_and_every_seen_state_is_listed(self):
        self.assertEqual(gateway_util.mode_switch_ignored_message("MANUAL", "MDI", jogging=False, machine_on=True,
                                                                  homed=False, coordinated=False),
                         "LinuxCNC kept MDI (asked for MANUAL)")
        self.assertEqual(self.msg(jogging=True, machine_on=False, homed=False),
                         "LinuxCNC kept MANUAL (asked for AUTO): a jog is active — release it; "
                         "the machine is off; not all joints are homed")



class TestShippedRemapsWriteNoBasisKey(unittest.TestCase):
    """A remapped code runs a body the text scan never reads
    (toolsetter_assigned_keys sees `T2 M600`, not m600.ngc): the bodies the
    shipped configs remap — and every file they call — write no toolsetter
    basis key, so the scan of the code's line stays true for them. A foreign
    remap body that writes one is a named limit (R105 reply). The probe_basic
    routines that DO write them run by `o<…> call`: a call into another file,
    every key assumed."""

    KEY_RE = re.compile(r"\b(300[4-9]|301[0-4]|310[0-9]|311[0-5])\b")

    def test_every_remap_body_and_its_calls(self):
        import glob
        root = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
        cfg = os.path.join(root, "examples", "sim_config")
        by_name = {}
        for f in glob.glob(os.path.join(cfg, "**", "*.ngc"), recursive=True) + \
                glob.glob(os.path.join(root, "subroutines", "**", "*.ngc"), recursive=True):
            by_name.setdefault(os.path.basename(f)[:-4].lower(), []).append(f)
        bodies, python = set(), set()
        for ini in glob.glob(os.path.join(cfg, "*.ini")):
            for m in re.finditer(r"^\s*REMAP\s*=.*?\b(ngc|python)\s*=\s*(\S+)", open(ini).read(), re.M | re.I):
                (bodies if m.group(1).lower() == "ngc" else python).add(m.group(2).lower())
        self.assertIn("m600", bodies)
        seen, todo = set(), sorted(bodies)
        while todo:
            name = todo.pop()
            if name in seen:
                continue
            seen.add(name)
            self.assertIn(name, by_name, f"the remap body / call {name}.ngc is shipped")
            for f in by_name[name]:
                for i, raw in enumerate(open(f, errors="replace").read().splitlines()):
                    kind, called = gateway_util._flow_of_block(raw)
                    if kind == "call":
                        todo.append(called.strip("<>").lower())
                    if kind == "foreign":
                        # the routine's spindle stop `M#<spindle_stop_m>` (#3107:
                        # M5 or M500) — an M the reader takes as a possible M98;
                        # never an o-word it cannot read or a literal M98
                        b = gateway_util.nc_block(raw)
                        self.assertIsNotNone(b, f"{f}:{i + 1}")
                        self.assertFalse(b[2], f"{f}:{i + 1}")
                        self.assertEqual([v for w, v in b[0] if w == "M"], [None], f"{f}:{i + 1}")
                    if "=" in raw:
                        b = gateway_util.nc_block(raw)
                        self.assertIsNotNone(b, f"{f}:{i + 1}")
                        for t in b[1]:
                            self.assertIsNotNone(t, f"{f}:{i + 1} a target the text does not settle")
                            if t != "name":
                                self.assertNotIn(gateway_util.nc_int(t), gateway_util.TOOLSETTER_BASIS_KEYS,
                                                 f"{f}:{i + 1}: {raw.strip()}")
        self.assertIn("tool_touch_off", seen, "M600's body calls the routine")
        # the python remaps (TWP): no basis key number anywhere in their source
        self.assertTrue(python)
        for f in glob.glob(os.path.join(cfg, "twp", "python", "*.py")):
            self.assertIsNone(self.KEY_RE.search(open(f).read()), f)

    def test_what_each_shipped_config_says_m600_may_write(self):
        # RemapEnv on each shipped INI (Codex R106): M600 writes no basis key
        # where every remap its routine may reach is an ngc body — on the TWP
        # config `M#<spindle_stop_m>` (an M whose value the routine reads) may
        # be one of its python remaps (M530, M469, M535): any key, a named
        # consequence (every M600 start books the basis assumed; the read-back
        # confirms it again)
        import glob
        cfg = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "examples", "sim_config"))
        want = {"lcnc_suite_sim_3axis_xyz.ini": frozenset(), "lcnc_suite_sim_5axis_xyzac.ini": frozenset(),
                "lcnc_suite_sim_6axis_twp_xyzabc.ini": None}
        seen = set()
        for ini in sorted(glob.glob(os.path.join(cfg, "*.ini"))):
            name = os.path.basename(ini)
            if name not in want:
                continue
            seen.add(name)
            t = open(ini).read()
            remaps = [m.group(1) for m in re.finditer(r"^\s*REMAP\s*=\s*(.+)$", t, re.M)]
            pre = re.search(r"^\s*PROGRAM_PREFIX\s*=\s*(.+)$", t, re.M).group(1)
            sub = re.search(r"^\s*SUBROUTINE_PATH\s*=\s*(.+)$", t, re.M).group(1)
            env = gateway_util.RemapEnv(remaps, [cfg] + gateway_util.resolve_subroutine_dirs(pre, ini)
                                        + gateway_util.resolve_subroutine_dirs(sub, ini))
            with self.subTest(ini=name):
                self.assertEqual(env.effect(("M", 600))[0], want[name])
                self.assertEqual(gateway_util.toolsetter_assigned_keys("T2 M600\n", env), want[name])
        self.assertEqual(seen, set(want))


class TestRemapEnv(unittest.TestCase):
    """What a remapped code's body may write or invoke (Codex R106, the rests
    of VP-I59 / VP-I61): read, never assumed."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.d = self._td.name

    def body(self, name, text, d=None):
        with open(os.path.join(d or self.d, name + ".ngc"), "w") as f:
            f.write(text)

    def env(self, *lines, dirs=None):
        return gateway_util.RemapEnv(list(lines), dirs or [self.d])

    def test_a_body_its_calls_and_its_remaps_are_followed(self):
        self.body("w1", "o<w1> sub\n#3009=4\no<helper> call\nM201\no<w1> endsub\n")
        self.body("helper", "o<helper> sub\n#3 1 0 2 = 1\no<helper> endsub\n")
        self.body("w2", "o<w2> sub\n#+3004=1\no<w2> endsub\n")
        env = self.env("M200 modalgroup=10 ngc=w1", "M201 modalgroup=10 ngc=w2")
        self.assertEqual(env.effect(("M", 200)), (frozenset({3009, 3102, 3004}), frozenset({("M", 200), ("M", 201)})))
        self.assertEqual(gateway_util.toolsetter_assigned_keys("T2 M200\n", env), frozenset({3009, 3102, 3004}))
        self.assertEqual(gateway_util.toolsetter_assigned_keys("G0 X1\nM201\n", env), frozenset({3004}))
        self.assertEqual(gateway_util.toolsetter_assigned_keys("G0 X1\n", env), frozenset())

    def test_the_span_markers_a_body_may_run(self):
        # Codex R107 VP-I63: a span of m600 may come from any code whose body
        # runs m600.ngc — by its remap or by `o<m600> call`
        self.body("m600", "o<m600> sub\n(WEBUI_SUB=m600 CALLER=m600)\no<tt> call\n(WEBUI_SUB_END)\no<m600> endsub\n")
        self.body("tt", "o<tt> sub\n(WEBUI_SUB=tool_touch_off)\n(WEBUI_SUB_END)\no<tt> endsub\n")
        self.body("wrapper", "o<wrapper> sub\nG0 X1\no<m600> call\no<wrapper> endsub\n")
        self.body("plain", "o<plain> sub\nG0 X1\no<plain> endsub\n")
        env = self.env("M600 modalgroup=6 ngc=m600", "M200 modalgroup=10 ngc=wrapper",
                       "M201 modalgroup=10 ngc=plain", "M202 modalgroup=10 python=x", "M203 ngc=missing")
        self.assertEqual(env.marks(("M", 600)), frozenset({"m600", "tool_touch_off"}))
        self.assertEqual(env.marks(("M", 200)), frozenset({"m600", "tool_touch_off"}))
        self.assertEqual(env.marks(("M", 201)), frozenset())
        self.assertIsNone(env.marks(("M", 202)), "opaque: any")
        self.assertIsNone(env.marks(("M", 203)), "missing: any")
        self.assertEqual(env.marks(("M", 999)), frozenset(), "not remapped")
        self.assertIsNone(gateway_util.RemapEnv.unknown().marks(("M", 600)))
        # the effect keeps its two answers
        self.assertEqual(env.effect(("M", 200)), (frozenset(), frozenset({("M", 200)})))

    def test_a_cycle_is_the_whole_closure_whichever_code_is_asked_first(self):
        # A → B → A: B asked after A must not lose A's write (a memo of B taken
        # while A was in progress would have)
        self.body("a", "o<a> sub\n#3009=1\nM201\no<a> endsub\n")
        self.body("b", "o<b> sub\n#3010=1\nM200\no<b> endsub\n")
        for first in ((("M", 200)), (("M", 201))):
            env = self.env("M200 ngc=a", "M201 ngc=b")
            env.effect(first)
            for key in (("M", 200), ("M", 201)):
                self.assertEqual(env.effect(key)[0], frozenset({3009, 3010}), (first, key))

    def test_what_cannot_be_read_is_any(self):
        self.body("ok", "o<ok> sub\nG0 X1\no<ok> endsub\n")
        any_ = (None, None)
        cases = {
            "python": ("M200 modalgroup=10 python=thing", None),
            "prolog": ("M200 modalgroup=10 prolog=setup ngc=ok", None),
            "epilog": ("M200 ngc=ok epilog=finish", None),
            "missing": ("M200 ngc=nowhere", None),
        }
        for why, (line, _) in cases.items():
            with self.subTest(why=why):
                self.assertEqual(self.env(line).effect(("M", 200)), any_)
        for why, text in {"unsettled target": "#[3000+9]=1", "M98": "M98 P100", "unreadable o-word": "o[1] call",
                          "an o-call no file answers": "o<ghost> call", "a numbered sub elsewhere": "o100 call",
                          "a setting it cannot read": "#3009=1.2.3",
                          "a remapped code on a line it cannot read": "M200 X1.2.3"}.items():
            with self.subTest(why=why):
                self.body("w", "o<w> sub\n" + text + "\no<w> endsub\n")
                self.assertEqual(self.env("M200 ngc=w").effect(("M", 200)), any_)
        self.assertEqual(gateway_util.RemapEnv.unknown().effect(("M", 200)), any_)
        self.assertIsNone(gateway_util.toolsetter_assigned_keys("G0 X1\n", gateway_util.RemapEnv.unknown()))

    def test_every_file_of_the_name_must_pass(self):
        # the first hit on LinuxCNC's path need not be reproduced: a second
        # file of the name that writes counts too
        d2 = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d2, True)
        self.body("w", "o<w> sub\nG0 X1\no<w> endsub\n")
        self.body("w", "o<w> sub\n#3009=1\no<w> endsub\n", d=d2)
        self.assertEqual(self.env("M200 ngc=w", dirs=[self.d, d2]).effect(("M", 200))[0], frozenset({3009}))

    def test_an_open_value_reaches_every_remap_of_its_letter(self):
        self.body("w", "o<w> sub\n#3009=1\no<w> endsub\n")
        self.body("ok", "o<ok> sub\nG0 X1\no<ok> endsub\n")
        env = self.env("M200 ngc=w", "M201 ngc=ok", "G68.2 ngc=ok")
        # M#1 without a P word cannot be an M98 (the interpreter refuses it,
        # natively): every remapped M; with a P word: anything
        self.assertEqual(gateway_util.toolsetter_assigned_keys("M#1\n", env), None,
                         "an open M is a possible M98 in the main text (the flow mode)")
        self.body("t", "o<t> sub\nM#<stop>\no<t> endsub\n")
        e2 = self.env("M200 ngc=w", "M300 ngc=t")
        self.assertEqual(e2.effect(("M", 300)), (frozenset({3009}), frozenset({("M", 200), ("M", 300)})))
        self.body("t", "o<t> sub\nM#<stop> P100\no<t> endsub\n")
        self.assertEqual(self.env("M200 ngc=w", "M300 ngc=t").effect(("M", 300)), (None, None))
        # a G code by read_g's ×10: G68.2 is ("G", 682), G68.20000001 too
        self.assertEqual(env.word_keys("G", 68.20000001, False), [("G", 682)])
        # a remap of a whole letter: every word of it
        e3 = self.env("T ngc=w")
        self.assertEqual(gateway_util.toolsetter_assigned_keys("T5 M6\n", e3), frozenset({3009}))

    def test_remap_reach_lines(self):
        # Codex R106 VP-I61 rest: M200's body calls a foreign M600
        self.body("wrapper", "o<wrapper> sub\nT2 M600\no<wrapper> endsub\n")
        self.body("other", "o<other> sub\nG0 X1\no<other> endsub\n")
        env = self.env("M600 ngc=othertc", "M200 ngc=wrapper", "M201 ngc=other", "M202 python=x")
        main = "G0 X1\nM200\nM201\nM202\nT2 M600\nM#1\nG0 X1.2.3\n"
        self.assertEqual(gateway_util.remap_reach_lines(main, env, {("M", 600)}), frozenset({2, 4, 6, 7}))


class TestNearLiterals(unittest.TestCase):
    """A literal reads as a code within 1e-4 (read_integer_value, read_g):
    M599.99999 is M600, G91.99999 is G92 (natively, Codex R106). The text
    prefilters that skip a line for its digits must pass every such form —
    proven here over the near values and the spellings the interpreter takes
    (leading zeros, a sign, whitespace)."""

    @staticmethod
    def near(code, scale):
        """Decimal spellings of values reading as `code` (scale 1: an integer
        code, 10: a G code ×10)."""
        out = set()
        for k in range(-9, 10):
            v = code / scale + k * 1e-5
            n = gateway_util.nc_g10(v) if scale == 10 else gateway_util.nc_int(v)
            if n != code:
                continue
            for txt in (f"{v:.5f}", f"{v:.6f}".rstrip("0"), f"0{v:.5f}", f"+{v:.5f}"):
                out.add(txt)
                out.add(" ".join(txt))
        if code % scale == 0:
            out |= {str(code // scale), "0" + str(code // scale)}
        return out

    def test_the_position_write_candidates_pass_every_near_form(self):
        # the writes (G10 L20, G28.1, G30.1, G52, G92 and G92.1–.3); G28 / G30
        # move, they write nothing
        for code in (100, 281, 301, 520, 920, 921, 922, 923):
            for form in self.near(code, 10):
                with self.subTest(code=code, form=form):
                    line = "G" + form + " X1 L20 P1"
                    self.assertTrue(gateway_util._POSWRITE_CANDIDATE_RE.search(line), line)
                    got, _ = gateway_util.position_write_lines("G0 X0\n" + line + "\n")
                    self.assertIn(2, got, line)

    def test_a_value_that_is_no_literal_is_a_candidate(self):
        # `[…]`, a parameter, a function: the reader cannot settle them, the
        # prefilter must not drop them (GABS[92] is G92)
        for form in ("[90+2]", "#1", "#<g>", "ABS[92]", "abs [92]", "+[92]", "0ROUND[92.1]"):
            with self.subTest(form=form):
                line = "G" + form + " X1"
                self.assertTrue(gateway_util._POSWRITE_CANDIDATE_RE.search(line), line)
                self.assertTrue(gateway_util._G10_CANDIDATE_RE.search(line), line)
                got, _ = gateway_util.position_write_lines("G0 X0\n" + line + "\n")
                self.assertEqual(got.get(2), "all", line)
        self.assertEqual(gateway_util.wcs_rewrite_targets("GABS[10] L2 P1 X5\n"), (set(), True))
        for form in self.near(100, 10):
            with self.subTest(g10=form):
                self.assertEqual(gateway_util.wcs_rewrite_targets("G" + form + " L2 P3 X5\n"), ({3}, False))

    def test_the_call_sites_pass_every_near_form(self):
        for token, code, scale in (("m600", 600, 1), ("g53.3", 533, 10), ("m428", 428, 1)):
            for form in self.near(code, scale):
                with self.subTest(token=token, form=form):
                    line = token[0].upper() + form
                    self.assertEqual(gateway_util._caller_site(gateway_util.nc_norm(line), "x", token), "site", line)

    def test_the_remap_prefilter_passes_every_near_form(self):
        # RemapEnv._may_matter: a word of a remapped code in any near form or
        # with a value that is no literal, an M98, a setting, an o-word
        env = gateway_util.RemapEnv(["M200 ngc=a", "G53.3 ngc=b", "T ngc=c"], [])
        flat = lambda x: "".join(x.split()).upper()
        for letter, code, scale in (("M", 200, 1), ("G", 533, 10), ("M", 98, 1)):
            for form in self.near(code, scale) | {"[200]", "#1", "ABS[200]"}:
                with self.subTest(letter=letter, form=form):
                    self.assertTrue(env._may_matter(flat("X1 " + letter + form)), letter + form)
        for line in ("T5", "t 5 m6", "#3009=1", "o<x> call", "O100 SUB"):
            self.assertTrue(env._may_matter(flat(line)), line)
        self.assertFalse(env._may_matter(flat("G1 X10.5 Y2 F1200")))

    @staticmethod
    def lit(code, scale):
        return str(code // scale) if code % scale == 0 else f"{code / scale:g}"

    def test_a_sign_run_before_the_value_is_a_candidate(self):
        # Codex R107 VP-I64: read_real_value reads a sign before a value that
        # is no number as a unary sign, recursively — `G-[-10]` and `G--10`
        # are G10 (natively). Exact through signs alone; an expression, a
        # parameter or a function stays a value the text does not settle
        for code in (100, 281, 301, 520, 920, 921, 922, 923):
            lit = self.lit(code, 10)
            for pre in ("--", "- - ", "-+-", "+--", "+ - -", "++"):
                with self.subTest(code=code, exact=pre):
                    line = "G" + pre + lit + " X1 L20 P1"
                    self.assertTrue(gateway_util._POSWRITE_CANDIDATE_RE.search(line), line)
                    got, _ = gateway_util.position_write_lines("G0 X0\n" + line + "\n")
                    self.assertIn(2, got, line)
            for form in ("-[-%s]", "- [ -%s ]", "--[%s]", "+-[-%s]", "-#1", "- #<g>", "-ABS[-%s]"):
                form = form.replace("%s", lit)
                with self.subTest(code=code, form=form):
                    line = "G" + form + " X1"
                    self.assertTrue(gateway_util._POSWRITE_CANDIDATE_RE.search(line), line)
                    self.assertTrue(gateway_util._G10_CANDIDATE_RE.search(line), line)
                    got, _ = gateway_util.position_write_lines("G0 X0\n" + line + "\n")
                    self.assertEqual(got.get(2), "all", line)
        # the reader: signs alone are exact; `G-+10` is −10 (refused natively)
        self.assertEqual(gateway_util.nc_block("G--10 X1")[0], [("G", 10.0), ("X", 1.0)])
        self.assertEqual(gateway_util.nc_block("G-+-28.1")[0], [("G", 28.1)])
        self.assertEqual(gateway_util.nc_block("G-+10")[0], [("G", -10.0)])
        self.assertEqual(gateway_util.nc_block("G-[-10]")[0], [("G", None)])
        self.assertEqual(gateway_util.nc_block("G-#1")[0], [("G", None)])
        # a G10 behind signs: its fixture, or "cannot tell" for an open G / L
        f = gateway_util.wcs_rewrite_targets
        self.assertEqual(f("G--10 L2 P3 X5\n"), ({3}, False))
        self.assertEqual(f("G10 L--20 P--2 X5\n"), ({2}, False))
        self.assertEqual(f("G-[-10] L2 P3 X5\n"), (set(), True))
        self.assertEqual(f("G - # 1 L2 P3 X5\n"), (set(), True))
        self.assertEqual(f("G10 L-[-2] P3 X5\n"), (set(), True))

    def test_a_g10_write_in_every_near_form(self):
        f = gateway_util.wcs_rewrite_targets
        self.assertEqual(f("G9.99999 L2 P1 X5\n"), ({1}, False))
        self.assertEqual(f("G10 L1.99999 P2 X5\n"), ({2}, False))
        self.assertEqual(f("G10 L+20 P+3 X5\n"), ({3}, False))
        self.assertEqual(f("G10 L1 P2 X5\n"), (set(), False), "L1 is the tool table")
        self.assertEqual(f("G[5+5] L2 P1\n"), (set(), True), "a G the text does not settle: cannot tell")
        self.assertEqual(f("G10 L2 P1.2.3\n"), (set(), True), "a line it cannot read: cannot tell")


class TestToolsetterBasis(unittest.TestCase):
    """M600 in the preview, plan section 2: the values the routine reads are
    the interpreter's — booked per key with where they are known from."""

    KEYS = gateway_util.TOOLSETTER_BASIS_KEYS

    def basis(self, origin="read", **over):
        b = {k: {"value": float(k), "origin": origin, "t": 100.0} for k in self.KEYS}
        for k, e in over.items():
            b[int(k[1:])] = e
        return b

    def test_assigned_keys(self):
        none = gateway_util.RemapEnv([], [])

        def f(text):
            return gateway_util.toolsetter_assigned_keys(text, none)
        self.assertEqual(f("G21\n#3009 = 4\n#3100=10 (#3101=1)\n#1 = #3102\nM2\n"), frozenset({3009, 3100}))
        self.assertEqual(f("#3009=[#3009+1] ; #3010 = 5\n"), frozenset({3009}))
        # a line the interpreter refuses ("Bad character '+' used", natively:
        # test_m600_preview_worker TestNcSpellings) is no proof of "writes nothing"
        self.assertIsNone(f("#3009=#3009+1\n"))
        # Codex R105 VP-I59: settings in every spelling the interpreter takes
        self.assertEqual(f("#3 0 0 9=4\n#+3010=1\n#3100.0=2\nN5#03101=3\n"), frozenset({3009, 3010, 3100, 3101}))
        self.assertIsNone(f("#1=3009\n##1=4\n"), "a target the text does not settle: any")
        self.assertIsNone(f("#<_k>=3009\n##<_k>=4\n"))
        self.assertIsNone(f("#ABS[-3009]=4\n"))
        self.assertEqual(f("#<_tool>=3009\n(#3009=1)\n"), frozenset(), "a named target, a comment: none")
        self.assertIsNone(f("M[98]\n"), "an M word that may be M98: a call into another file")
        self.assertEqual(f("T2 M600\nG0 X1\n"), frozenset())
        self.assertEqual(f("#5221 = 3\n#3116 = 0\n"), frozenset(), "not toolsetter keys")
        self.assertIsNone(f("#[3000 + 9] = 4\n"), "indirect: any")
        self.assertIsNone(f("o<other> call\n"), "a call into another file: any")
        self.assertIsNone(f("M98 P100\n"))
        # a sub this text defines is read with it
        self.assertEqual(f("o100 sub\n#3007 = 2\no100 endsub\no100 call\nM2\n"), frozenset({3007}))

    def test_view(self):
        v = gateway_util.toolsetter_basis_view
        self.assertEqual(v(self.basis()), {"state": "confirmed", "unknown": [], "assumed": [], "origin": "read", "t": 100.0})
        b = self.basis(k3009={"value": 3.0, "origin": "applied", "t": 200.0})
        self.assertEqual((v(b)["origin"], v(b)["t"]), ("applied", 200.0), "the latest confirmation")
        self.assertEqual(v(self.basis(k3009={"value": 3.0, "origin": "assumed", "t": 0}))["state"], "assumed")
        u = v(self.basis(k3009={"value": 3.0, "origin": "unknown", "t": 0}, k3010={"value": None, "origin": "read", "t": 0}))
        self.assertEqual((u["state"], u["unknown"]), ("unknown", [3009, 3010]))
        self.assertEqual(v({k: {"value": None, "origin": "assumed", "t": 0} for k in self.KEYS})["state"], "not_set_up")
        self.assertEqual(v({})["state"], "not_set_up")

    def test_ctx(self):
        c = gateway_util.toolsetter_ctx(self.basis(k3009={"value": 3.0, "origin": "assumed", "t": 0}), 7)
        self.assertEqual(c["version"], 7)
        self.assertNotIn("3009", c["patches"], "an assumed key keeps the file's value")
        self.assertEqual(c["patches"]["3100"], "3100.000000")
        self.assertEqual(c["patches"]["3116"], "0.000000")
        self.assertIsNone(c["unpredictable"])
        self.assertEqual(gateway_util.toolsetter_ctx(self.basis(k3009={"value": None, "origin": "unknown", "t": 0}), 1)["unpredictable"],
                         "toolsetter_unknown")
        self.assertEqual(gateway_util.toolsetter_ctx({}, 1)["unpredictable"], "toolsetter_not_set_up")


class TestForeignM600(unittest.TestCase):
    """M600 plan, section 4, last row: an M600 / M601 remap that is not the
    suite's routine — the preview cannot know what the call does."""

    def test_which_remaps_are_foreign(self):
        f = gateway_util.foreign_m600_codes
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            def w(d, name, text):
                with open(os.path.join(d, name), "w") as fh:
                    fh.write(text)
            w(d2, "m600.ngc", "o<m600> sub\n(WEBUI_SUB=m600 CALLER=m600)\n(WEBUI_SUB_END)\no<m600> endsub\n")
            w(d2, "m601.ngc", "o<m601> sub\n(WEBUI_SUB=m601)\no<m601> endsub\n")
            w(d2, "othertc.ngc", "o<othertc> sub\nM6\no<othertc> endsub\n")
            suite = ["M600 modalgroup=6 ngc=m600", "M601 modalgroup=6 ngc=m601", "M428 modalgroup=10 ngc=428remap"]
            self.assertEqual(f(suite, [d1, d2]), frozenset())
            self.assertEqual(f(["M600 modalgroup=6 ngc=othertc"], [d1, d2]), frozenset({"m600"}))
            self.assertEqual(f(["M601 modalgroup=6 python=measure"], [d2]), frozenset({"m601"}), "no ngc")
            self.assertEqual(f(["M600 modalgroup=6 ngc=missing"], [d2]), frozenset({"m600"}), "not found")
            # the FIRST hit on the path decides: a plain m600.ngc ahead shadows ours
            w(d1, "m600.ngc", "o<m600> sub\nM6\no<m600> endsub\n")
            self.assertEqual(f(suite, [d1, d2]), frozenset({"m600"}))
            self.assertEqual(f([], [d1]), frozenset(), "no remap: none")

    def test_the_call_lines(self):
        text = "G21\n(M600 in a comment)\nT2 M600\n\n; nothing\nG0 X1 M0601\nM6000\nM2\n"
        self.assertEqual(gateway_util.m_code_lines(text, {"m600", "m601"}), frozenset({3, 6}))
        self.assertEqual(gateway_util.m_code_lines(text, {"m601"}), frozenset({6}))


@unittest.skipUnless(_HAVE_RS274, "rs274 (LinuxCNC python) not importable")
class TestApplyVarPatchesOrder(unittest.TestCase):

    def test_a_missing_parameter_goes_in_order(self):
        # LinuxCNC reads the file ascending only: a key appended after the
        # 52xx rows refused the whole parse
        from gcode_canon import apply_var_patches
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "m.var")
            with open(p, "w") as f:
                f.write("3004\t1\n5161\t0\n5221\t2\n")
            apply_var_patches(p, {"5221": "9", "3100": "10", "3116": "0", "6000": "1", "31": "5"})
            with open(p) as f:
                rows = [line.split() for line in f]
            self.assertEqual([r[0] for r in rows], ["31", "3004", "3100", "3116", "5161", "5221", "6000"])
            self.assertEqual(dict(rows)["5221"], "9")


class TestLimitRecordOrigin(unittest.TestCase):
    """A limit record is bound to the motion that made it and to where it ran
    (Codex R177 VP-I130): the raw line of a called file is no line of the
    program — the main program's L5 and a subroutine's L5 are two records,
    each with its violating stretches (seq runs)."""

    LIM = {"X": (-500.0, 500.0)}
    IN, OUT = (100.0,) + (0.0,) * 8, (600.0,) + (0.0,) * 8

    def seg(self, line, seq, out=True, start=None):
        return (line, start or (0.0,) * 9, self.OUT if out else self.IN, None, seq)

    def test_the_origin_of_a_seq_is_the_span_walk(self):
        # an event at seq N governs the segments with seq > N; nesting is a
        # stack: the innermost name, the OUTERMOST span's call line
        ev = [(10, "outer"), (20, "inner"), (30, None), (40, None), (50, None), (60, "late")]
        of = gateway_util.limit_scope_of(ev, {0: 7, 1: 99, 5: 0})
        self.assertIsNone(of(5))
        self.assertIsNone(of(10))                      # the marker's own seq is before the span
        self.assertEqual(of(11), ("outer", 7))
        self.assertEqual(of(25), ("inner", 7))         # the inner name, the outer call line
        self.assertEqual(of(35), ("outer", 7))
        self.assertIsNone(of(45))
        self.assertIsNone(of(55))                      # an unbalanced end pops nothing
        self.assertEqual(of(61), ("late", 0))          # no verified call line
        self.assertIsNone(gateway_util.limit_scope_of([], {})(3))

    def test_one_raw_line_in_two_origins_is_two_records(self):
        of = gateway_util.limit_scope_of([(10, "child"), (20, None)], {0: 3})
        recs, total = gateway_util.check_limit_violations(
            [self.seg(5, 12), self.seg(5, 30)], self.LIM, scope_of=of)
        self.assertEqual(total, 2)
        self.assertEqual(recs, [
            {"line": 5, "axis": "X", "value": 600.0, "limit": 500.0, "kind": "max",
             "sub": "child", "site": 3, "runs": [[12, 12]], "nruns": 1},
            {"line": 5, "axis": "X", "value": 600.0, "limit": 500.0, "kind": "max",
             "runs": [[30, 30]], "nruns": 1}])

    def test_stretches_split_where_another_segment_ran_between(self):
        recs, _ = gateway_util.check_limit_violations(
            [self.seg(5, 3), self.seg(5, 4), self.seg(5, 5, start=self.OUT), self.seg(5, 6),
             self.seg(5, 9), self.seg(6, 7)], self.LIM)
        r5 = [r for r in recs if r["line"] == 5][0]
        # seq 5 is parked outside (no motion of X — no record); 7 is another line's
        self.assertEqual((r5["runs"], r5["nruns"]), ([[3, 4], [6, 6], [9, 9]], 3))
        # ordered by the first violating segment, not by the line
        recs, _ = gateway_util.check_limit_violations([self.seg(9, 1), self.seg(2, 8)], self.LIM)
        self.assertEqual([r["line"] for r in recs], [9, 2])

    def test_the_stretches_are_capped_and_counted(self):
        segs = [self.seg(5, 2 * k) for k in range(1, gateway_util.LIMIT_RUN_CAP + 10)]
        rec = gateway_util.check_limit_violations(segs, self.LIM)[0][0]
        self.assertEqual(len(rec["runs"]), gateway_util.LIMIT_RUN_CAP)
        self.assertEqual(rec["nruns"], gateway_util.LIMIT_RUN_CAP + 9)
        self.assertEqual(rec["runs"][0], [2, 2])

    def test_without_seqs_a_record_keeps_its_old_shape_and_order(self):
        recs, _ = gateway_util.check_limit_violations(
            [(9, (0.0,) * 9, self.OUT, None), (2, (0.0,) * 9, self.OUT, None)], self.LIM)
        self.assertEqual(recs, [{"line": 2, "axis": "X", "value": 600.0, "limit": 500.0, "kind": "max"},
                                {"line": 9, "axis": "X", "value": 600.0, "limit": 500.0, "kind": "max"}])

    def test_the_world_check_binds_its_records_too(self):
        cfg = {"type": "xyzac-trt", "params": {"x_offset": 0.0, "y_offset": 0.0, "z_offset": 0.0,
                                               "x_rot_point": 0.0, "y_rot_point": 0.0, "z_rot_point": 0.0}}
        of = gateway_util.limit_scope_of([(10, "child"), (20, None)], {0: 3})
        w = lambda seq: (5, (0.0,) * 9, (600.0,) + (0.0,) * 8, None, seq)
        recs, total = gateway_util.check_limit_violations_world([w(12), w(30)], self.LIM, cfg, scope_of=of)
        self.assertEqual(total, 2)
        self.assertEqual([(r.get("sub"), r.get("site"), r["runs"]) for r in recs],
                         [("child", 3, [[12, 12]]), (None, None, [[30, 30]])])

    def test_the_merge_keeps_origins_apart_and_unites_stretches(self):
        a = [{"line": 5, "axis": "X", "value": 600.0, "limit": 500.0, "kind": "max", "runs": [[3, 4]], "nruns": 1},
             {"line": 5, "axis": "X", "value": 650.0, "limit": 500.0, "kind": "max", "sub": "c", "site": 3,
              "runs": [[20, 20]], "nruns": 1}]
        b = [{"line": 5, "axis": "X", "value": 700.0, "limit": 500.0, "kind": "max", "runs": [[5, 5], [9, 9]], "nruns": 2}]
        recs, total = gateway_util.merge_violation_records(a, b)
        self.assertEqual(total, 2)
        self.assertEqual(recs[0], {"line": 5, "axis": "X", "value": 700.0, "limit": 500.0, "kind": "max",
                                   "runs": [[3, 5], [9, 9]], "nruns": 2})
        self.assertEqual((recs[1]["sub"], recs[1]["runs"], recs[1]["value"]), ("c", [[20, 20]], 650.0))
