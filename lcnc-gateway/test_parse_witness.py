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

from bulk_pipeline import ParseStalled, WitnessTracker, parse_cap_of, run_witnessed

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

    def test_the_work_bounds_ride_the_environment(self):
        rc, out, _err, _tr = run_witnessed(_fake("""
            sys.stdout.write(os.environ["LCNC_PREVIEW_WORK_BOUNDS"])
        """), b"", stall_s=5.0, env_extra={"LCNC_PREVIEW_WORK_BOUNDS": json.dumps({"seg_cap": 7})})
        self.assertEqual(json.loads(out), {"seg_cap": 7})


class TestSegCapForRam(unittest.TestCase):
    def test_half_the_memory_at_the_measured_bytes_per_segment_never_below_the_floor(self):
        import tempfile
        from bulk_pipeline import SEG_CAP_FLOOR, SEG_BYTES, seg_cap_for_ram
        with tempfile.NamedTemporaryFile("w", suffix=".meminfo", delete=False) as f:
            f.write("MemFree: 1 kB\nMemTotal:       16000000 kB\n")
        self.assertEqual(seg_cap_for_ram(f.name), int(16000000 * 1024 * 0.5 / SEG_BYTES))
        with open(f.name, "w") as g:
            g.write("MemTotal: 2000000 kB\n")
        self.assertEqual(seg_cap_for_ram(f.name), SEG_CAP_FLOOR, "a small machine: the floor")
        os.unlink(f.name)
        self.assertEqual(seg_cap_for_ram("/nonexistent/meminfo"), SEG_CAP_FLOOR)


class TestParseCapOf(unittest.TestCase):
    def test_the_bound_in_words_never_a_diagnosis(self):
        self.assertIsNone(parse_cap_of(None))
        self.assertIsNone(parse_cap_of(b"parse failed: x\n"))
        self.assertEqual(parse_cap_of(b"x\n__CAP__\tsegs\t20000000\n"), "path over 20000000 segments")
        self.assertEqual(parse_cap_of(b"__CAP__\tquiet\t120\t241337\n"), "no new path in 120 read checks (241 s)")
        for msg in ("path over 20000000 segments", "no new path in 120 read checks (241 s)"):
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
                          "detail": "the parse worker ended with 3", "job": 1})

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
                         ("cap", "path over 20000000 segments"))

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
