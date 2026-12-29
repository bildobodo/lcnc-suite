"""M1 (machine day 2026-12-05): a preview parse has no total time limit.

A 21 MB program on the N100 ran past its size-based timeout, published
nothing and was scheduled again with the same timeout, forever. Now the
worker witnesses its progress — the native read loop's check_abort (one TICK
per call), each later phase once (PHASE), its long loops' counts (PROGRESS)
— on its own pipe, and the gateway stops it only when no witness came for
the stall time. Two work bounds end a parse that only grows or never ends;
the messages name the bound, never "an endless loop"."""
import json
import os
import subprocess
import sys
import textwrap
import time
import unittest
from pathlib import Path

import fake_linuxcnc

fake_linuxcnc.install()   # MUST precede `import gateway`
import gateway  # noqa: E402,F401 — makes the pipeline gw_state holds
from bulk_pipeline import ParseStalled, WitnessTracker, parse_cap_of, run_witnessed  # noqa: E402

HERE = Path(__file__).resolve().parent


class TestWitnessTracker(unittest.TestCase):
    def test_only_progress_is_a_witness(self):
        t = WitnessTracker()
        self.assertTrue(t.feed("TICK\t1\t0"))
        self.assertFalse(t.feed("TICK\t1\t5"), "the same tick again proves nothing")
        self.assertFalse(t.feed("TICK\t0\t5"), "an older tick proves nothing")
        self.assertTrue(t.feed("TICK\t2\t5"))
        self.assertTrue(t.feed("PHASE\textract"))
        self.assertFalse(t.feed("PHASE\textract"), "a repeated phase is no heartbeat")
        self.assertTrue(t.feed("PROGRESS\textract\t1"))
        self.assertFalse(t.feed("PROGRESS\textract\t1"), "an unmoved count proves nothing")
        self.assertFalse(t.feed("PROGRESS\tdecimate\t2"), "a count of another phase proves nothing")
        self.assertTrue(t.feed("PROGRESS\textract\t2"))
        for junk in ("", "TICK", "TICK\tx\t1", "PROGRESS\textract\tx", "worker total_ms=5", "PHASE"):
            self.assertFalse(t.feed(junk), repr(junk))
        self.assertEqual((t.tick, t.phase, t.count, t.segs), (2, "extract", 2, 5))


def _fake(body: str) -> list:
    """A fake worker: reads its context, may write witnesses to the pipe the
    gateway passed, and ends as the body says."""
    prog = textwrap.dedent("""
        import os, sys, time
        fd = int(os.environ["LCNC_PREVIEW_WITNESS_FD"])
        def w(line): os.write(fd, (line + "\\n").encode())
        ctx = sys.stdin.buffer.read()
    """) + textwrap.dedent(body)
    return [sys.executable, "-c", prog]


class TestRunWitnessed(unittest.TestCase):
    def test_a_long_run_that_keeps_witnessing_is_never_stopped(self):
        # 2.4 s of run against a 0.6 s stall time: no total limit
        rc, out, err, tr = run_witnessed(_fake("""
            for i in range(1, 13):
                w(f"TICK\\t{i}\\t{i}"); time.sleep(0.2)
            sys.stdout.buffer.write(b"done")
        """), b"ctx", stall_s=0.6, poll_s=0.05)
        self.assertEqual((rc, out, tr.tick), (0, b"done", 12))

    def test_a_silent_worker_is_stopped_and_reaped(self):
        t0 = time.monotonic()
        with self.assertRaises(ParseStalled) as cm:
            run_witnessed(_fake("""
                w("PHASE\\textract")
                sys.stderr.write("still here\\n"); sys.stderr.flush()
                for _ in range(60):                # 3 s, then it ends by itself
                    time.sleep(0.05)
                    w("PHASE\\textract")          # repeated: no witness
            """), b"ctx", stall_s=0.5, poll_s=0.05)
        self.assertLess(time.monotonic() - t0, 5.0)
        self.assertEqual(cm.exception.phase, "extract")
        self.assertGreaterEqual(cm.exception.silent_s, 0.5)
        self.assertIn(b"still here", cm.exception.stderr, "stderr is read to the end")

    def test_a_worker_that_never_witnesses_is_stopped_from_the_spawn(self):
        with self.assertRaises(ParseStalled) as cm:
            run_witnessed(_fake("time.sleep(30)\n"), b"ctx", stall_s=0.4, poll_s=0.05)
        self.assertIsNone(cm.exception.phase)

    def test_a_large_stdout_and_stderr_never_deadlock_the_pipes(self):
        rc, out, err, _tr = run_witnessed(_fake("""
            w("PHASE\\toutput")
            sys.stderr.write("e" * (1 << 20)); sys.stderr.flush()
            sys.stdout.buffer.write(b"o" * (8 << 20))
        """), b"c" * (4 << 20), stall_s=5.0, poll_s=0.05)
        self.assertEqual((rc, len(out), len(err)), (0, 8 << 20, 1 << 20))

    def test_a_closed_witness_end_is_no_end_of_the_worker(self):
        # R585 MT-I94 A: the child closes its witness end and keeps running —
        # its deadline stays; the process decides
        t0 = time.monotonic()
        with self.assertRaises(ParseStalled):
            run_witnessed(_fake("""
                w("PHASE\\tread")
                os.close(fd)
                time.sleep(30)
            """), b"ctx", stall_s=0.3, poll_s=0.05)
        self.assertLess(time.monotonic() - t0, 5.0)

    def test_a_failed_spawn_leaves_no_descriptor(self):
        # R585 MT-I94 B: every descriptor from pipe() on is the runner's
        def fds():
            return len(os.listdir("/proc/self/fd"))
        before = fds()
        for _ in range(8):
            with self.assertRaises(OSError):
                run_witnessed(["/nonexistent/worker"], b"", stall_s=1.0)
        self.assertEqual(fds(), before)

    def test_a_witness_read_error_still_kills_and_reaps_the_worker(self):
        # R586 MT-I94 A: an error in the watch loop leaves no live worker
        import bulk_pipeline as bp
        from unittest.mock import patch
        procs = []
        real_select = bp.select.select
        calls = [0]

        def broken_select(*a, **kw):
            calls[0] += 1
            if calls[0] > 1:
                raise OSError("injected witness read failure")
            return real_select(*a, **kw)
        with patch.object(bp.select, "select", broken_select), self.assertRaises(OSError):
            run_witnessed(_fake("time.sleep(30)\n"), b"", stall_s=5.0, poll_s=0.05, on_spawn=procs.append)
        self.assertIsNotNone(procs[0].poll(), "the worker is dead and reaped on return")

    def _broken_stdout(self, partial):
        import bulk_pipeline as bp
        from unittest.mock import patch
        real_popen = bp.subprocess.Popen

        class Broken:
            def __init__(self, stream):
                self.stream, self.first = stream, True

            def read(self, size):
                if partial and self.first:
                    self.first = False
                    return self.stream.read(1)
                raise OSError("injected stdout read failure")

        def start(*a, **kw):
            proc = real_popen(*a, **kw)
            proc._real_stdout, proc.stdout = proc.stdout, Broken(proc.stdout)
            return proc
        return patch.object(bp.subprocess, "Popen", start)

    def test_a_stdout_reader_error_is_no_success(self):
        # R586 MT-I94 B: never rc 0 with a short payload
        from bulk_pipeline import WorkerTransportError
        for partial in (False, True):
            with self._broken_stdout(partial), self.assertRaises(WorkerTransportError, msg=f"partial={partial}"):
                run_witnessed(_fake('sys.stdout.buffer.write(b"\\x81\\xa4file\\xc0")\n'), b"", stall_s=5.0, poll_s=0.05)

    def test_a_descendant_holding_the_output_is_ended_with_the_group(self):
        # R586 MT-I94 C: the worker exits, a child of it keeps stdout open —
        # the group is killed, the run fails, no reader outlives it
        import threading
        from unittest import mock
        import bulk_pipeline as bp
        from bulk_pipeline import WorkerTransportError
        before = {t.ident for t in threading.enumerate()}
        orig = bp._reap
        with mock.patch.object(bp, "_reap", lambda proc, threads, kill_first=False, bound_s=10.0:
                               orig(proc, threads, kill_first, bound_s=0.3)):
            t0 = time.monotonic()
            with self.assertRaises(WorkerTransportError):
                run_witnessed(_fake("""
                    import subprocess
                    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
                    sys.stdout.write("partial")
                """), b"", stall_s=5.0, poll_s=0.05)
        self.assertLess(time.monotonic() - t0, 5.0)
        time.sleep(0.2)
        left = [t for t in threading.enumerate() if t.ident not in before and t.name in ("stdout", "stderr")]
        self.assertEqual(left, [], "no reader outlives the run")

    def test_the_work_bounds_ride_the_environment(self):
        rc, out, _err, _tr = run_witnessed(_fake("""
            sys.stdout.write(os.environ["LCNC_PREVIEW_WORK_BOUNDS"])
        """), b"", stall_s=5.0, env_extra={"LCNC_PREVIEW_WORK_BOUNDS": json.dumps({"seg_cap": 7})})
        self.assertEqual(json.loads(out), {"seg_cap": 7})


class TestSegCapForRam(unittest.TestCase):
    def test_half_the_memory_at_the_measured_bytes_per_segment_never_above_it(self):
        import tempfile
        from bulk_pipeline import SEG_BYTES, SEG_CAP_UNKNOWN_MEM, seg_cap_for_ram
        with tempfile.NamedTemporaryFile("w", suffix=".meminfo", delete=False) as f:
            f.write("MemFree: 1 kB\nMemTotal:       16000000 kB\n")
        self.assertEqual(seg_cap_for_ram(f.name), int(16000000 * 1024 * 0.5 / SEG_BYTES))
        for kb in (2 * 1024 * 1024, 4 * 1024 * 1024):          # 2 GiB, 4 GiB (Codex R585 MT-I96)
            with open(f.name, "w") as g:
                g.write(f"MemTotal: {kb} kB\n")
            cap = seg_cap_for_ram(f.name)
            self.assertLessEqual(cap * SEG_BYTES, kb * 1024 * 0.5, f"{kb} kB: within half the memory")
        os.unlink(f.name)
        self.assertEqual(seg_cap_for_ram("/nonexistent/meminfo"), SEG_CAP_UNKNOWN_MEM, "unknown memory: named, small")


class TestLimitCheckWitnesses(unittest.TestCase):
    """R585 MT-I93: the world / TRSRN limit checks prove they compute — a
    witness per segment of their Python loops, per piece of the vectorized
    TRSRN extremes; the pieces give the block's result."""

    TRT = {"type": "xyzac-trt", "identity_first": True, "params": {"y_offset": 20.0, "z_offset": 10.0}}
    TRSRN = {"type": "xyzacb-trsrn", "identity_first": False,
             "params": {"nut_angle": 55.0, "y_pivot": 50.0, "z_pivot": 120.0, "x_offset": 0.0, "y_offset": 0.0,
                        "y_rot_axis": -1000.0, "z_rot_axis": -2000.0}}

    def setUp(self):
        import gateway_util
        self.gu = gateway_util
        self.ticks = 0

        def hook(k):
            self.ticks += k
        gateway_util.PROGRESS_HOOK = hook

    def tearDown(self):
        self.gu.PROGRESS_HOOK = None

    def test_the_world_check_and_its_flags_witness_each_segment(self):
        nine = lambda x, c: (x, 10.0, 30.0, 0.0, 0.0, c, 0.0, 0.0, 0.0)  # noqa: E731
        segs = [(i, nine(20.0, 0.0), nine(20.0, 90.0), None) for i in range(7)]
        self.gu.check_limit_violations_world(segs, {"X": (-21.0, 21.0)}, self.TRT)
        self.assertEqual(self.ticks, 7)
        self.ticks = 0
        self.gu.world_segment_outside_flags(segs, {"X": (-21.0, 21.0)}, self.TRT)
        self.assertEqual(self.ticks, 7)

    def test_the_trsrn_extremes_in_pieces_equal_the_block(self):
        import numpy as np
        start = (1300.0, -200.0, -1300.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        segs = []
        for i in range(25):
            end = (1300.0 + i, -200.0, -1300.0, 0.0, -40.855 + i, 130.245 - i, 0.0, 0.0, 0.0)
            segs.append((i, start, end, (0.0, 0.0, 100.0), 1, None))
        params0 = {k: float(v) for k, v in self.TRSRN["params"].items()}
        whole = self.gu._trsrn_joint_extremes_piece(segs, params0, 1.0, 4.0)
        old = self.gu._TRSRN_CHUNK
        self.gu._TRSRN_CHUNK = 4
        try:
            pieces = self.gu._trsrn_joint_extremes(segs, params0, 1.0, 4.0)
        finally:
            self.gu._TRSRN_CHUNK = old
        for a, b in zip(whole, pieces):
            np.testing.assert_array_equal(np.asarray(a), np.asarray(b))
        self.assertEqual(self.ticks, 7, "one witness per piece of four (25 segments)")


class TestFileEdgeHold(unittest.TestCase):
    def test_a_standing_failure_holds_the_file_edge_never_an_operator_reparse(self):
        from gateway_util import preview_file_edge_action as act
        self.assertEqual(act(True, False, False, None, "/p.ngc", 1.0), "schedule")
        self.assertIsNone(act(True, False, False, None, "/p.ngc", 1.0, failed_hold=True))
        self.assertEqual(act(True, True, False, None, "/p.ngc", 1.0, failed_hold=True), "schedule",
                         "an operator Reparse still asks")


class TestEdgesAskTheMarkerFirst(unittest.TestCase):
    """Fable on R590: the level drift edges and the mid-run table edge ask
    the failure marker BEFORE scheduling — the job-start check came after
    the schedule and the source hash: the file hashed and `preview_refresh`
    flipped every debounce period after a failed drift re-parse."""

    def test_a_standing_failure_holds_the_drift_edge_and_schedules_nothing(self):
        import gw_state
        import gw_preview
        from unittest import mock
        st = type("St", (), {"program_id": "e.5"})
        b = mock.Mock()
        b.failed_attempt = {"program_id": "e.5"}
        b.failed_holds = mock.Mock(return_value=True)
        with mock.patch.object(gw_state, "_bulk", b), \
             mock.patch.object(gw_preview, "_ts_hold_reason", return_value=None), \
             mock.patch.object(gw_preview, "_schedule_drift_refresh", return_value=True) as sched:
            for _ in range(5):        # five debounce periods
                self.assertEqual(gw_preview._drift_edge(st, __file__, "wcsoff:G54:x", None), "failed")
            sched.assert_not_called()
            b.failed_holds.return_value = False      # an input changed: the marker went
            self.assertEqual(gw_preview._drift_edge(st, __file__, "wcsoff:G54:x", None), "scheduled")
            sched.assert_called_once()

    def test_a_pinned_failure_holds_its_own_table_only(self):
        import types
        from bulk_pipeline import BulkPipeline
        tool = types.SimpleNamespace
        stat = types.SimpleNamespace(ini_filename=None, axis_mask=7, actual_position=[0.0] * 9, g5x_index=1,
                                     tool_offset=[0.0] * 9, gcodes=(490,), tool_in_spindle=1,
                                     tool_table=[tool(id=1, zoffset=10.0, diameter=6.0)], joint=None)
        b = BulkPipeline(get_stat=lambda: stat, get_machine_units=lambda: "mm", build_wcs_rotation_patches=lambda: {})
        ctx, seeds = {"file": "/p.ngc", "g5x_index": 1}, (None, None, None)
        b.failed_attempt = {"program_id": "e.5", "file": "/p.ngc", "mtime": 1.0, "pinned": True, "job": 3,
                            "key": BulkPipeline.attempt_key(ctx, seeds, stat), "pin_basis": (ctx, seeds)}
        self.assertTrue(b.failed_holds("e.5", "/p.ngc", 1.0, pinned=True), "the same table: held")
        self.assertFalse(b.failed_holds("e.5", "/p.ngc", 1.0), "an unpinned edge is another attempt")
        self.assertIsNotNone(b.failed_attempt)
        b._failed_checked = None
        stat.tool_table = [tool(id=1, zoffset=11.0, diameter=6.0)]           # the program measured again
        self.assertFalse(b.failed_holds("e.5", "/p.ngc", 1.0, pinned=True), "a new table: a new attempt")
        self.assertIsNone(b.failed_attempt)


@unittest.skipIf(os.environ.get("LCNC_NO_BINDING") == "1", "LCNC_NO_BINDING=1: gcode_canon imports LinuxCNC's rs274")
class TestOrphanedWorker(unittest.TestCase):
    def test_a_witness_without_a_reader_ends_the_worker(self):
        # the worker runs in its own session (start_new_session): a gateway
        # gone closes the read end — the next witness raises and the worker
        # ends instead of computing on as an orphan (Fable on R590)
        import gcode_canon
        r, w = os.pipe()
        os.close(r)
        old = gcode_canon._witness_fd
        gcode_canon.set_witness_fd(w)
        try:
            with self.assertRaises(BrokenPipeError):
                gcode_canon.witness("TICK\t1\t0")
        finally:
            gcode_canon.set_witness_fd(old)
            os.close(w)


class TestParseCapOf(unittest.TestCase):
    def test_the_bound_in_words_never_a_diagnosis(self):
        self.assertIsNone(parse_cap_of(None))
        self.assertIsNone(parse_cap_of(b"parse failed: x\n"))
        self.assertEqual(parse_cap_of(b"x\n__CAP__\tsegs\t20000000\n"), "path over 20000000 segments (this machine's preview memory)")
        self.assertEqual(parse_cap_of(b"__CAP__\tquiet\t120\t241337\n"), "no new path in 120 read checks (241 s)")
        for msg in ("path over 20000000 segments (this machine's preview memory)", "no new path in 120 read checks (241 s)"):
            self.assertNotIn("loop", msg)


def _native(case: str) -> dict:
    p = subprocess.run([sys.executable, str(HERE / "native_start_probe.py"), case],
                       capture_output=True, text=True, timeout=120, cwd=str(HERE))
    line = (p.stdout.strip().splitlines() or ["{}"])[-1]
    return json.loads(line)


class TestNativeWorkBounds(unittest.TestCase):
    """Against LinuxCNC's native offline interpreter (skipped without it)."""

    def run_case(self, case):
        r = _native(case)
        if "skip" in r:
            self.skipTest(r["skip"])
        return r

    def test_an_endless_moving_loop_ends_at_the_stored_segment_bound(self):
        r = self.run_case("m1_moving_endless")
        self.assertEqual(r["caps"], ["__CAP__\tsegs\t2000"])
        # the native interpreter hands the canon's exception on as its own
        # error: the parse stops; the `__CAP__` line is what names the bound
        self.assertIsNotNone(r["exc"], "the parse stopped at the bound")

    def test_endless_arithmetic_ends_at_the_quiet_bound(self):
        r = self.run_case("m1_quiet_pure")
        self.assertEqual([c.split("\t")[:3] for c in r["caps"]], [["__CAP__", "quiet", "3"]])
        self.assertGreaterEqual(len(r["ticks"]), 3, "the read loop's own witnesses")

    def test_endless_feed_words_reset_nothing(self):
        # Codex R584: F100/F101 call the canon millions of times and store no segment
        r = self.run_case("m1_quiet_feed")
        self.assertEqual([c.split("\t")[:3] for c in r["caps"]], [["__CAP__", "quiet", "3"]])
        self.assertTrue(all(t.split("\t")[2] == r["ticks"][0].split("\t")[2] for t in r["ticks"]),
                        "the stored path never grew")

    def test_finite_arithmetic_runs_through_witnessed(self):
        r = self.run_case("m1_finite_pure")
        self.assertIsNone(r["exc"])
        self.assertEqual(r["caps"], [])
        self.assertGreaterEqual(len(r["ticks"]), 1, "a read check witnessed the long arithmetic")
        self.assertGreater(r["feed_points"], 0)
        self.assertIn("extract", r["phases"])


class _Gen:
    def __init__(self, n):
        self.n = n

    def snapshot(self):
        return (self.n, 0)

    def publish_if(self, snap, apply):
        apply()
        return True, self.snapshot(), None


class TestFailedAttempt(unittest.TestCase):
    """MT583-02 / R584: one failure, one attempt — keyed by every input an
    automatic re-parse follows; a changed input allows exactly one more."""

    def setUp(self):
        import tempfile
        import types
        from bulk_pipeline import BulkPipeline
        self.tmp = tempfile.TemporaryDirectory()
        self.ini = os.path.join(self.tmp.name, "m.ini")
        open(self.ini, "w").write("[EMC]\n")
        self.ngc = os.path.join(self.tmp.name, "big.ngc")
        open(self.ngc, "w").write("G0 X1\nM2\n")
        tool = types.SimpleNamespace
        self.stat = types.SimpleNamespace(
            ini_filename=self.ini, axis_mask=7, actual_position=[0.0] * 9, g5x_index=1,
            tool_offset=[0.0] * 9, gcodes=(490,), tool_in_spindle=1,
            tool_table=[tool(id=1, zoffset=10.0, diameter=6.0)],
            joint=[{"min_position_limit": -500.0, "max_position_limit": 500.0}] * 3)
        self.b = BulkPipeline(get_stat=lambda: self.stat, get_machine_units=lambda: "mm",
                              build_wcs_rotation_patches=lambda: {})
        self.b.generation = _Gen(5)
        self.calls = 0
        self.rc = 3
        self.err = b"parse failed: x\n"

        def worker(ctx_bytes, stall_s):
            self.calls += 1
            if isinstance(self.rc, Exception):
                raise self.rc
            return (self.rc, b"" if self.rc else b"\x81\xa4file\xc0", self.err)
        self.b._run_gcode_worker_blocking = worker
        import lcnc_trace
        self.events = []
        self._emit = lcnc_trace.emit
        lcnc_trace.emit = lambda tag, **f: self.events.append((tag, f))

    def tearDown(self):
        import lcnc_trace
        lcnc_trace.emit = self._emit
        self.tmp.cleanup()

    def refresh(self, reason="file"):
        import asyncio
        asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason=reason, program_gen=5))

    def tags(self, tag):
        return [f for t, f in self.events if t == tag]

    def test_the_same_failure_is_one_attempt_whatever_edge_asks(self):
        self.refresh("file")
        self.assertEqual(self.b.failed_attempt["why"], "failed")
        for reason in ("file", "wcsoff:G54:z", "rotary:A", "limits", "toolsetter"):
            self.refresh(reason)
        self.assertEqual(self.calls, 1, "no second worker")
        self.assertEqual(len(self.tags("gcode.parse_skipped_failed")), 1, "the skip is said once")
        self.assertEqual(self.b.preview_failed_status(),
                         {"program_id": f"{self.b.epoch}.5", "file": "big.ngc", "why": "failed",
                          "detail": "the parse worker ended with 3", "job": 1, "version": None},
                         "the first parse failed: no publication it failed to replace")

    def test_each_changed_input_allows_one_new_attempt_without_a_file_change(self):
        import types
        changes = {
            "tool table": lambda: setattr(self.stat, "tool_table", [types.SimpleNamespace(id=1, zoffset=11.0, diameter=6.0)]),
            "start tool state": lambda: setattr(self.stat, "tool_offset", [0.0, 0.0, 5.0] + [0.0] * 6),
            "joint window": lambda: setattr(self.stat, "joint",
                                            [{"min_position_limit": -400.0, "max_position_limit": 500.0}] * 3),
            "work offset": lambda: setattr(self.b, "_get_wcs_off_flat", lambda: [1.0] + [0.0] * 8),
        }
        self.refresh()
        n = 1
        for what, change in changes.items():
            change()
            self.refresh("file")
            n += 1
            self.assertEqual(self.calls, n, what)
            self.refresh("file")
            self.assertEqual(self.calls, n, f"{what}: the same failure again is no new attempt")

    def test_a_verify_temp_file_is_no_input_of_the_attempt(self):
        from bulk_pipeline import BulkPipeline
        ctx = {"file": self.ngc, "g5x_index": 1}
        seeds = (None, None, None)
        self.assertEqual(BulkPipeline.attempt_key(ctx, seeds, self.stat),
                         BulkPipeline.attempt_key({**ctx, "verify_against": "/tmp/v1", "nice": 19}, seeds, self.stat))

    def test_the_observer_holds_the_file_edge_until_an_input_changes(self):
        self.refresh()
        mtime = os.path.getmtime(self.ngc)
        pid = f"{self.b.epoch}.5"
        self.assertTrue(self.b.failed_holds(pid, self.ngc, mtime))
        self.assertFalse(self.b.failed_holds(pid, self.ngc, mtime + 1), "another file time is another attempt")
        self.assertFalse(self.b.failed_holds("other", self.ngc, mtime), "another load is another attempt")
        self.b._failed_checked = None
        self.stat.joint = [{"min_position_limit": -400.0, "max_position_limit": 500.0}] * 3
        self.assertFalse(self.b.failed_holds(pid, self.ngc, mtime))
        self.assertIsNone(self.b.failed_attempt, "a changed input clears it")
        self.assertEqual([f["why"] for f in self.tags("gcode.failed_attempt_cleared")], ["inputs"])

    def test_a_stall_and_a_bound_are_failures_named_by_what_they_reached(self):
        self.rc = ParseStalled("decimate", 61.0, 300.0, b"")
        self.refresh()
        self.assertEqual((self.b.failed_attempt["why"], self.b.failed_attempt["detail"]),
                         ("stalled", "no progress for 61 s (decimate)"))
        self.assertEqual(len(self.tags("gcode.parse_stalled")), 1)
        self.b.failed_attempt = None
        self.rc, self.err = 3, b"__CAP__\tsegs\t20000000\nparse failed: ParseCapReached: x\n"
        self.refresh()
        self.assertEqual((self.b.failed_attempt["why"], self.b.failed_attempt["detail"]),
                         ("cap", "path over 20000000 segments (this machine's preview memory)"))

    def test_a_worker_that_did_not_run_is_a_failure_too(self):
        # R585 MT-I94 B: a start / pipe error is the attempt's failure — the
        # same automatic start is not tried again
        self.rc = OSError("spawn failed")
        for reason in ("file", "file", "wcsoff:G54:z"):
            self.refresh(reason)
        self.assertEqual(self.calls, 1)
        self.assertEqual((self.b.failed_attempt["why"], self.b.failed_attempt["detail"]),
                         ("failed", "the parse worker did not run (OSError)"))

    def test_a_broken_output_is_a_failure_and_publishes_nothing(self):
        # R586 MT-I94 B through the pipeline: neither an empty nor a one-byte payload
        import bulk_pipeline as bp
        for partial in (False, True):
            self.b.failed_attempt = None
            before = self.b.preview_version
            with TestRunWitnessed._broken_stdout(self, partial):
                self.b._run_gcode_worker_blocking = lambda ctx_bytes, stall_s: bp.run_witnessed(
                    _fake('sys.stdout.buffer.write(b"\\x81\\xa4file\\xc0"); sys.stderr.write("__SCHEMA__\\t8\\n")\n'),
                    b"", stall_s=5.0, poll_s=0.05)[:3]
                self.refresh()
            self.assertEqual(self.b.preview_version, before, f"partial={partial}: nothing published")
            self.assertEqual((self.b.failed_attempt or {}).get("detail"), "the parse worker's output was not complete")

    def test_a_failed_refresh_leaves_the_shown_publication_invalid_until_a_publication(self):
        # R586 MT-I95 B: the attempt lock and the shown publication's validity
        # are apart — a new attempt or a changed input is no publication
        self.rc, self.err = 0, b"__SCHEMA__\t8\n"
        self.refresh()
        shown = self.b.preview_version
        self.rc, self.err = 3, b""
        os.utime(self.ngc, (time.time() + 5, time.time() + 5))
        self.refresh()
        pid = f"{self.b.epoch}.5"
        self.assertEqual(self.b.preview_invalid_status(), {"program_id": pid, "version": shown})
        self.assertEqual(self.b.preview_failed_status()["version"], shown, "the failure names the version it failed to replace")
        # an input changes: the attempt lock goes, the shown version stays invalid
        self.b._failed_checked = None
        self.stat.joint = [{"min_position_limit": -400.0, "max_position_limit": 500.0}] * 3
        self.assertFalse(self.b.failed_holds(pid, self.ngc, os.path.getmtime(self.ngc)))
        self.assertIsNone(self.b.failed_attempt)
        self.assertEqual(self.b.preview_invalid_status(), {"program_id": pid, "version": shown})
        # the next attempt publishes: current again
        self.rc, self.err = 0, b"__SCHEMA__\t8\n"
        self.refresh()
        self.assertGreater(self.b.preview_version, shown)
        self.assertIsNone(self.b.preview_invalid_status())

    def test_a_publication_or_an_unload_clears_it(self):
        self.refresh()
        self.rc, self.err = 0, b"__SCHEMA__\t8\n"
        open(self.ngc, "w").write("G0 X2\nM2\n")
        os.utime(self.ngc, (time.time() + 5, time.time() + 5))
        self.refresh()
        self.assertIsNone(self.b.failed_attempt, "published")
        self.rc, self.err = 3, b""
        os.utime(self.ngc, (time.time() + 9, time.time() + 9))
        self.refresh()
        self.assertIsNotNone(self.b.failed_attempt)
        self.b.clear_preview()
        self.assertIsNone(self.b.failed_attempt)


if __name__ == "__main__":
    unittest.main()
