"""Unit tests for bulk_pipeline (M4) — publication contracts and file readers.

Temp dirs stand in for the LinuxCNC config dir; no gateway import. The parse
worker and fusion worker subprocesses have their own round-trip coverage in
test_command_dispatch (TestTerminateParseProc / TestFusionWorkerSubprocess).
"""
import asyncio
import json
import os
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import msgspec

import bulk_pipeline
from bulk_pipeline import BulkPipeline, ctx_digest, parse_span_of
from gateway_util import program_source


def _pipeline(ini_path=None):
    stat = types.SimpleNamespace(ini_filename=ini_path) if ini_path else None
    return BulkPipeline(
        get_stat=lambda: stat,
        get_machine_units=lambda: "mm",
        build_wcs_rotation_patches=lambda: {},
    )


class TestPreviewContract(unittest.TestCase):
    def test_preview_available_matrix(self):
        b = _pipeline()
        self.assertFalse(b.preview_available())
        b.preview_bytes = b"raw"
        self.assertTrue(b.preview_available())
        b.preview_bytes = None
        b.preview_bytes_gz = b"gz"
        self.assertTrue(b.preview_available())

    def test_clear_preview_drops_everything_then_bumps_once(self):
        b = _pipeline()
        b.preview_pending = {"file": "/x.ngc"}
        b.preview_bytes_gz = b"gz"
        b.last_file = "/x.ngc"
        b.last_mtime = 1.0
        b.published_schema = 1
        b.schema_reparse_attempted = ("/x.ngc", 1.0)
        b.published_tlo = {"table_mtime": 1.0, "tlos": []}
        v0 = b.preview_version
        b.clear_preview()
        self.assertIsNone(b.preview_pending)
        self.assertIsNone(b.preview_bytes)
        self.assertIsNone(b.preview_bytes_gz)
        self.assertIsNone(b.last_file)
        self.assertIsNone(b.last_mtime)
        self.assertIsNone(b.published_schema)
        self.assertIsNone(b.schema_reparse_attempted)
        self.assertIsNone(b.published_tlo)
        self.assertEqual(b.preview_version, v0 + 1)

    def test_versions_seeded_nonzero(self):
        # ?v= URLs must not collide across restarts — seeded from wall clock.
        b = _pipeline()
        self.assertGreater(b.preview_version, 0)
        self.assertGreater(b.surface_version, 0)
        self.assertGreater(b.grid_version, 0)


class TestTheWritesFromOutside(unittest.TestCase):
    """What the gateway's commands and its poller change here goes through
    one operation each (refactoring R2)."""

    def setUp(self):
        self.b = _pipeline()

    def test_a_reparse_asked_for_without_a_reason_keeps_the_one_said(self):
        self.b.ask_reparse("rotary:A")
        self.b.ask_reparse()
        self.assertEqual((self.b.reparse_pending, self.b.reparse_pending_reason), (True, "rotary:A"))
        self.b.no_reparse()
        self.assertEqual((self.b.reparse_pending, self.b.reparse_pending_reason), (False, "rotary:A"))

    def test_another_program_ends_only_what_a_discarded_parse_asked(self):
        for reason, after in (("discarded:g5x", (False, None)), ("file", (True, "file")), (None, (True, None))):
            with self.subTest(reason):
                self.b.reparse_pending, self.b.reparse_pending_reason = True, reason
                self.b.no_reparse_of_a_discarded()
                self.assertEqual((self.b.reparse_pending, self.b.reparse_pending_reason), after)

    def test_a_failed_attempt_is_tried_once_more(self):
        with mock.patch.object(bulk_pipeline._trace, "emit") as said:
            self.b.try_the_failed_again()
            said.assert_not_called()
            self.b.failed_attempt = {"job": 7}
            self.b.try_the_failed_again()
        self.assertIsNone(self.b.failed_attempt)
        said.assert_called_once_with("gcode.failed_attempt_cleared", why="operator", job=7)

    def test_a_file_that_is_not_there_leaves_what_is_shown(self):
        for read, data, version, shown in (
                (lambda got: self.b.surface_read(got), "surface", "surface_version", "surface_initialized"),
                (lambda got: self.b.grid_read(got, 4), "grid", "grid_version", "grid_initialized")):
            with self.subTest(data):
                was = getattr(self.b, version)
                read(({"a": 1}, b"a"))
                self.assertEqual((getattr(self.b, version), getattr(self.b, shown)), (was + 1, True))
                read(None)
                self.assertEqual((getattr(self.b, data + "_pending"), getattr(self.b, data + "_bytes"),
                                  getattr(self.b, version)), ({"a": 1}, b"a", was + 1))
        self.assertEqual(self.b.last_comp_hal_ver, 4)
        self.b.surface_is_another()
        self.assertEqual((self.b.surface_initialized, self.b.surface_bytes), (False, b"a"))

    def test_an_answered_unload_forgets_the_publication(self):
        names = ("preview_pending", "preview_bytes", "preview_bytes_gz", "preview_served", "published_program",
                 "published_source", "last_file", "last_mtime")
        for name in names:
            setattr(self.b, name, "old")
        self.b.published_ctx = {"file": "/a.ngc"}
        was = self.b.preview_version
        self.b.forget_the_publication()
        self.assertEqual([getattr(self.b, n) for n in names], [None] * len(names))
        self.assertEqual((self.b.preview_version, self.b.published_ctx), (was + 1, {"file": "/a.ngc"}))


class TestSchemaStampRecording(unittest.TestCase):
    """The published payload's wire-format stamp (P1) is parsed from the
    worker's `__SCHEMA__` stderr line — the stdout payload is passthrough
    bytes the pipeline must never decode. Absent/malformed lines record None
    (honest legacy signal for the poller edge and the client banner), never a
    guessed value."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ini = os.path.join(self.tmp.name, "m.ini")
        open(self.ini, "w").write("[EMC]\n")
        self.ngc = os.path.join(self.tmp.name, "p.ngc")
        open(self.ngc, "w").write("G0 X1\nM2\n")

    def tearDown(self):
        self.tmp.cleanup()

    def _refresh(self, stderr: bytes):
        b = _pipeline(self.ini)
        b._run_gcode_worker_blocking = (
            lambda ctx_bytes, timeout: (0, b"\x81\xa4file\xc0", stderr))
        asyncio.run(b.refresh_gcode_preview(self.ngc))
        return b

    def test_schema_line_recorded_at_publish(self):
        b = self._refresh(b"__SCHEMA__\t7\nworker total_ms=1\n")
        self.assertTrue(b.preview_available())
        self.assertEqual(b.published_schema, 7)
        self.assertEqual(b.last_file, self.ngc)

    def test_tlo_line_recorded_at_publish(self):
        b = self._refresh(
            b'__TLO__\t{"table_path": "/cfg/tool.tbl", "table_mtime": 5.0,'
            b' "tlos": [[3, 0.0, 0.0, 156.5596]]}\n__SCHEMA__\t3\n')
        self.assertEqual(b.published_tlo["table_mtime"], 5.0)
        self.assertEqual(b.published_tlo["tlos"], [[3, 0.0, 0.0, 156.5596]])

    def test_tlo_line_with_diameter_column_records_five_tuples(self):
        # Schema 8: parse_tlos rows carry a diameter column; the pipeline
        # passes rows through untouched (the drift edge indexes by position).
        b = self._refresh(
            b'__TLO__\t{"table_path": "/cfg/tool.tbl", "table_mtime": 5.0,'
            b' "tlos": [[3, 0.0, 0.0, 22.0, 6.0]]}\n__SCHEMA__\t8\n')
        self.assertEqual(b.published_tlo["tlos"], [[3, 0.0, 0.0, 22.0, 6.0]])
        self.assertEqual(b.published_schema, 8)

    def test_tlo_line_records_applied_and_loaded_tool(self):
        # TWP-09: the parse-time APPLIED offset + loaded tool ride the meta
        # (passthrough — the drift edge reads them by key).
        b = self._refresh(
            b'__TLO__\t{"table_path": "/cfg/tool.tbl", "table_mtime": 5.0,'
            b' "tlos": [[3, 0.0, 0.0, 22.0, 6.0]], "applied_tlo": [0.0, 0.0, 20.0],'
            b' "loaded_tool": 3}\n__SCHEMA__\t8\n')
        self.assertEqual(b.published_tlo["applied_tlo"], [0.0, 0.0, 20.0])
        self.assertEqual(b.published_tlo["loaded_tool"], 3)

    def test_rotcmd_line_recorded_at_publish(self):
        b = self._refresh(
            b'__ROTCMD__\t{"A": 12, "B": null, "C": null, "unknown": null,'
            b' "seed": {"A": 0.0, "B": 0.0, "C": 0.0}}\n__SCHEMA__\t8\n')
        self.assertEqual(b.published_rotary_cmd,
                         {"A": 12, "B": None, "C": None, "unknown": None,
                          "seed": {"A": 0.0, "B": 0.0, "C": 0.0}})

    def test_limits_line_recorded_at_publish(self):
        b = self._refresh(
            b'__LIMITS__\t{"source": "live", "limits": {"X": [-1500.0, 1500.0]}}\n__SCHEMA__\t8\n')
        self.assertEqual(b.published_limits, {"source": "live", "limits": {"X": [-1500.0, 1500.0]}})

    def test_malformed_limits_line_records_none_and_publishes(self):
        b = self._refresh(b"__LIMITS__\t{broken\n__SCHEMA__\t8\n")
        self.assertIsNone(b.published_limits)
        self.assertEqual(b.published_schema, 8)

    def test_malformed_rotcmd_line_records_none_and_publishes(self):
        b = self._refresh(b"__ROTCMD__\t{broken\n__SCHEMA__\t8\n")
        self.assertIsNone(b.published_rotary_cmd)
        self.assertEqual(b.published_schema, 8)

    def test_malformed_tlo_line_records_none(self):
        b = self._refresh(b"__TLO__\t{broken json\n")
        self.assertTrue(b.preview_available())
        self.assertIsNone(b.published_tlo)

    def test_absent_schema_line_records_none(self):
        b = self._refresh(b"worker total_ms=1\n")
        self.assertTrue(b.preview_available())   # legacy publish still lands
        self.assertIsNone(b.published_schema)

    def test_malformed_schema_line_records_none(self):
        b = self._refresh(b"__SCHEMA__\tnot-an-int\n")
        self.assertTrue(b.preview_available())
        self.assertIsNone(b.published_schema)

    def _refresh_recording(self, stderr: bytes):
        import lcnc_trace
        events = []
        real = lcnc_trace.emit

        def rec(tag, level="info", msg="", **fields):
            events.append((tag, dict(fields)))
            return real(tag, level, msg, **fields)
        lcnc_trace.emit = rec
        try:
            b = self._refresh(stderr)
        finally:
            lcnc_trace.emit = real
        return b, events

    def test_refused_line_traces_parse_refused(self):
        # A remap refusal in preview: the payload carries parse_refused (the
        # operator's banner); the __REFUSED__ stderr twin becomes the trace.
        b, ev = self._refresh_recording(
            b"__REFUSED__\t12\tG68.3 ERROR: Must be in G54 to define TWP.\n__SCHEMA__\t8\n")
        self.assertTrue(b.preview_available())   # an EMPTY success still publishes
        hits = [f for t, f in ev if t == "gcode.parse_refused"]
        self.assertEqual(len(hits), 1, ev)
        self.assertEqual(hits[0].get("line"), "12")
        self.assertEqual(hits[0].get("message"), "G68.3 ERROR: Must be in G54 to define TWP.")
        self.assertEqual(hits[0].get("file"), self.ngc)

    def test_partial_line_traces_parse_partial(self):
        b, ev = self._refresh_recording(b"__PARTIAL__\t7\tUnknown g code used\n__SCHEMA__\t8\n")
        self.assertTrue(b.preview_available())
        hits = [f for t, f in ev if t == "gcode.parse_partial"]
        self.assertEqual(len(hits), 1, ev)
        self.assertEqual((hits[0].get("error_line"), hits[0].get("error")), ("7", "Unknown g code used"))

    def test_partial_line_without_a_proven_line(self):
        # P4-7: the worker leaves the line out where its origin is not proven
        # (an error inside a remap) and adds parse()'s raw sequence number
        b, ev = self._refresh_recording(b"__PARTIAL__\t\tRequested tool 14 not found in the tool table\t0\n"
                                        b"__SCHEMA__\t8\n")
        hits = [f for t, f in ev if t == "gcode.parse_partial"]
        self.assertEqual(len(hits), 1, ev)
        self.assertEqual((hits[0].get("error_line"), hits[0].get("error"), hits[0].get("seq")),
                         (None, "Requested tool 14 not found in the tool table", "0"))

    def test_failed_worker_leaves_prior_stamp(self):
        b = _pipeline(self.ini)
        b.published_schema = 3
        b._run_gcode_worker_blocking = (
            lambda ctx_bytes, timeout: (1, b"", b"__SCHEMA__\t9\n"))
        asyncio.run(b.refresh_gcode_preview(self.ngc))
        self.assertFalse(b.preview_available())
        self.assertEqual(b.published_schema, 3)  # nothing published, stamp untouched


class TestIniInvalidation(unittest.TestCase):
    def test_first_ini_only_records(self):
        b = _pipeline()
        sv, gv = b.surface_version, b.grid_version
        b.invalidate_caches_for_ini("/cfg/a.ini")
        self.assertEqual(b.caches_ini, "/cfg/a.ini")
        self.assertEqual((b.surface_version, b.grid_version), (sv, gv))

    def test_same_ini_is_noop(self):
        b = _pipeline()
        b.invalidate_caches_for_ini("/cfg/a.ini")
        sv, gv = b.surface_version, b.grid_version
        b.invalidate_caches_for_ini("/cfg/a.ini")
        self.assertEqual((b.surface_version, b.grid_version), (sv, gv))

    def test_ini_change_clears_and_bumps_both(self):
        b = _pipeline()
        b.invalidate_caches_for_ini("/cfg/a.ini")
        b.surface_pending, b.surface_bytes, b.surface_initialized = [[0, 0, 0]], b"s", True
        b.grid_pending, b.grid_bytes, b.grid_initialized = {"g": 1}, b"g", True
        sv, gv = b.surface_version, b.grid_version
        b.invalidate_caches_for_ini("/cfg/b.ini")
        self.assertIsNone(b.surface_pending)
        self.assertIsNone(b.surface_bytes)
        self.assertFalse(b.surface_initialized)
        self.assertIsNone(b.grid_pending)
        self.assertIsNone(b.grid_bytes)
        self.assertFalse(b.grid_initialized)
        self.assertEqual(b.surface_version, sv + 1)
        self.assertEqual(b.grid_version, gv + 1)
        self.assertEqual(b.caches_ini, "/cfg/b.ini")

    def test_none_ini_never_clobbers(self):
        b = _pipeline()
        b.invalidate_caches_for_ini("/cfg/a.ini")
        b.invalidate_caches_for_ini(None)
        self.assertEqual(b.caches_ini, "/cfg/a.ini")


class TestFileReaders(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ini = os.path.join(self.tmp.name, "m.ini")
        open(self.ini, "w").write("[EMC]\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_probe_results_parses_and_skips_bad_lines(self):
        with open(os.path.join(self.tmp.name, "probe-results.txt"), "w") as f:
            f.write("1.0 2.0 -0.5\nnot a point\n3.5 4.5 0.25 extra-ok\n1.0 nan-ish\n")
        pts = _pipeline(self.ini).read_probe_results_file(self.ini)
        self.assertEqual(pts, [[1.0, 2.0, -0.5], [3.5, 4.5, 0.25]])

    def test_a_map_s_own_words_are_no_bad_points(self):
        with open(os.path.join(self.tmp.name, "probe-results.txt"), "w") as f:
            f.write('# map 1 machine\n# {"nx":2}\n1.0 2.0 -0.5\n')
        with mock.patch.object(bulk_pipeline._trace, "emit") as said:
            pts = _pipeline(self.ini).read_probe_results_file(self.ini)
        self.assertEqual((pts, said.call_args_list), ([[1.0, 2.0, -0.5]], []))

    def test_probe_results_absent_file(self):
        self.assertEqual(_pipeline(self.ini).read_probe_results_file(self.ini), [])

    def test_comp_grid_valid_corrupt_absent(self):
        path = os.path.join(self.tmp.name, "probe-results-grid.json")
        with open(path, "w") as f:
            json.dump({"nx": 3, "ny": 2, "z": [[0, 0, 0], [1, 1, 1]]}, f)
        b = _pipeline(self.ini)
        self.assertEqual(b.read_comp_grid_file(self.ini)["nx"], 3)
        open(path, "w").write("{broken json")
        self.assertIsNone(b.read_comp_grid_file(self.ini))   # corrupt → None, loud trace
        os.unlink(path)
        self.assertIsNone(b.read_comp_grid_file(self.ini))   # absent → None


class TestTheDriftLooksOwnMemory(unittest.TestCase):
    def setUp(self):
        self.b = _pipeline()

    def test_a_wait_is_news_once(self):
        self.assertEqual([self.b.wait_is_news() for _ in range(3)], [True, False, False])
        self.b.wait_is_over()
        self.assertTrue(self.b.wait_is_news())

    def test_the_pose_and_the_offsets_seen_last(self):
        self.b.pose_seen([1.0, 0.0, 0.0])
        self.b.offsets_seen([2.0])
        self.assertEqual((self.b.rotary_check_prev, self.b.wcsoff_check_prev), ([1.0, 0.0, 0.0], [2.0]))

    def test_a_schema_is_tried_once_per_file_and_time(self):
        self.b.last_file, self.b.last_mtime = "/a.ngc", 5.0
        self.b.schema_reparse_tried()
        self.assertEqual(self.b.schema_reparse_attempted, ("/a.ngc", 5.0))

    def test_a_look_starts_the_debounce(self):
        before = time.monotonic()
        self.b.inputs_looked_at()
        self.assertGreaterEqual(self.b.tlo_check_ts, before)

    def test_a_pose_that_holds_keeps_its_time(self):
        self.b.hold_pose([1.0, 0.0, 0.0], 10.0)
        self.b.hold_pose([1.0, 0.0, 0.0], 11.0)
        self.assertEqual(self.b.rotary_hold["since"], 10.0)
        self.b.hold_pose([2.0, 0.0, 0.0], 12.0)
        self.assertEqual(self.b.rotary_hold["since"], 12.0)


if __name__ == "__main__":
    unittest.main()


class TestScheduleRefresh(unittest.TestCase):
    """Single-flight scheduling (2026-08-30 reparse-hang wave): the flag has
    ONE setter, exception-safe, and an operator Reparse is a pending FLAG the
    poller honors after an in-flight parse — clearing cache keys was
    swallowed by the finishing parse rewriting them."""

    def test_schedule_sets_flag_and_clears_pending(self):
        b = _pipeline()
        b.reparse_pending = True
        spawned = []
        def spawn(coro):
            spawned.append(coro)
            return _FakeTask(coro)
        self.assertTrue(b.schedule_refresh("/p.ngc", "reparse", spawn))
        self.assertTrue(b.refresh_running)
        self.assertFalse(b.reparse_pending)
        self.assertEqual(len(spawned), 1)
        spawned[0].close()
        # second call while running is refused (single flight)
        self.assertFalse(b.schedule_refresh("/p.ngc", "file", spawn))
        self.assertEqual(len(spawned), 1)

    def test_spawn_failure_resets_flag(self):
        b = _pipeline()
        def spawn(coro):
            coro.close()
            raise RuntimeError("loop closed")
        self.assertFalse(b.schedule_refresh("/p.ngc", "file", spawn))
        self.assertFalse(b.refresh_running)   # was: latched True forever

    def test_cancel_before_start_resets_flag(self):
        b = _pipeline()
        holder = {}
        def spawn(coro):
            t = _FakeTask(coro); holder["t"] = t; return t
        b.schedule_refresh("/p.ngc", "file", spawn)
        self.assertTrue(b.refresh_running)
        holder["t"].cancel()   # never ran: the coroutine's finally never fires
        self.assertFalse(b.refresh_running)

    def test_refresh_without_stat_traces_skip(self):
        import lcnc_trace
        seen = []
        orig = lcnc_trace.emit
        lcnc_trace.emit = lambda tag, **kw: seen.append((tag, kw))
        try:
            b = _pipeline()   # stat None
            asyncio.run(b.refresh_gcode_preview("/p.ngc"))
        finally:
            lcnc_trace.emit = orig
        self.assertIn("gcode.refresh_skipped", [t for t, _ in seen])
        self.assertFalse(b.refresh_running)


class _FakeTask:
    """Minimal asyncio.Task stand-in: done callbacks + cancel()."""
    def __init__(self, coro):
        self._coro = coro
        self._cbs = []
        self._cancelled = False
    def add_done_callback(self, cb):
        self._cbs.append(cb)
    def cancelled(self):
        return self._cancelled
    def cancel(self):
        self._cancelled = True
        self._coro.close()
        for cb in self._cbs:
            cb(self)
    def close(self):
        self._coro.close()


class _FakeProc:
    """A parse worker handle that ends only when terminated."""
    def __init__(self):
        import threading
        self.terminated = threading.Event()
        self.killed = False
        self._rc = None

    def terminate(self):
        self._rc = -15
        self.terminated.set()

    def kill(self):
        self.killed = True
        self._rc = -9
        self.terminated.set()

    def poll(self):
        return self._rc


class TestCancelInflight(unittest.TestCase):
    """cancel-and-restart (2026-09-05): a running parse whose inputs went
    stale is cancelled instead of being waited out; its result is never
    published; the status wire says what runs and for how long."""

    def setUp(self):
        import tempfile
        self.td = tempfile.mkdtemp()
        self.ini = os.path.join(self.td, "m.ini")
        self.ngc = os.path.join(self.td, "big.ngc")
        with open(self.ini, "w") as f:
            f.write("[EMC]\nMACHINE = t\n")
        with open(self.ngc, "w") as f:
            f.write("G1 X1\n" * 20000)   # 120 KB -> size-based estimate

    def tearDown(self):
        import shutil
        shutil.rmtree(self.td, ignore_errors=True)

    def _recording(self):
        import lcnc_trace
        events = []
        real = lcnc_trace.emit

        def rec(tag, level="info", msg="", **fields):
            events.append((tag, dict(fields)))
            return real(tag, level, msg, **fields)
        lcnc_trace.emit = rec
        return events, (lambda: setattr(lcnc_trace, "emit", real))

    def test_cancel_before_any_parse_is_a_noop(self):
        b = _pipeline(self.ini)
        self.assertFalse(b.cancel_inflight("wcsoff:G54:x"))
        self.assertIsNone(b.preview_refresh_status())

    def test_cancel_terminates_worker_and_publishes_nothing(self):
        b = _pipeline(self.ini)
        proc = _FakeProc()

        def blocking(ctx_bytes, timeout):
            b.gcode_parse_proc = proc
            proc.terminated.wait(5.0)
            return (proc.poll(), b"", b"")
        b._run_gcode_worker_blocking = blocking
        events, restore = self._recording()
        try:
            async def scenario():
                self.assertTrue(b.schedule_refresh(self.ngc, "drift", asyncio.create_task))
                for _ in range(200):
                    await asyncio.sleep(0.005)
                    if b.gcode_parse_proc is not None:
                        break
                self.assertIsNotNone(b.gcode_parse_proc)
                st = b.preview_refresh_status()
                self.assertEqual((st["reason"], st["file"], st["queued"], st["superseded"], st["job"]),
                                 ("drift", "big.ngc", False, 0, b.job_seq))
                self.assertGreater(st["expected_ms"], 0)
                self.assertTrue(b.cancel_inflight("wcsoff:G54:x"))
                self.assertFalse(b.cancel_inflight("rotary:A"))   # idempotent per parse
                await asyncio.wait_for(asyncio.gather(*[t for t in asyncio.all_tasks()
                                                        if t is not asyncio.current_task()]), 5.0)
            asyncio.run(scenario())
        finally:
            restore()
        self.assertTrue(proc.terminated.is_set())
        self.assertFalse(proc.killed)
        self.assertFalse(b.refresh_running)
        self.assertIsNone(b.inflight)
        self.assertIsNone(b.preview_refresh_status())
        self.assertFalse(b.preview_available())
        self.assertEqual(b.superseded_total, 1)
        tags = [t for t, _ in events]
        self.assertIn("gcode.reparse_superseded", tags)
        self.assertIn("gcode.parse_cancelled", tags)
        self.assertNotIn("gcode.publish", tags)
        sup = [f for t, f in events if t == "gcode.reparse_superseded"][0]
        self.assertEqual((sup["reason"], sup["inflight_reason"], sup["file"]), ("wcsoff:G54:x", "drift", "big.ngc"))
        can = [f for t, f in events if t == "gcode.parse_cancelled"][0]
        self.assertEqual(can["reason"], "wcsoff:G54:x")
        spawn = [f for t, f in events if t == "gcode.spawn_start"][0]
        self.assertEqual(spawn["reason"], "drift")
        self.assertGreaterEqual(spawn["stall_s"], 60.0)

    def test_every_event_names_its_job_and_the_basis(self):
        """Codex R181 VP181-01: a measurement proves one parse at a time and
        the last basis winning by id — every event of a parse names its job,
        spawn and publish the start basis it parsed from."""
        stat = types.SimpleNamespace(ini_filename=self.ini, g5x_index=2)
        wcs = [[0.0, 0.0, -398.0]]
        b = BulkPipeline(get_stat=lambda: stat, get_machine_units=lambda: "mm",
                         build_wcs_rotation_patches=lambda: {}, get_wcs_off_flat=lambda: wcs[0])
        proc = _FakeProc()

        def held(ctx_bytes, timeout):
            b.gcode_parse_proc = proc
            proc.terminated.wait(5.0)
            return (proc.poll(), b"", b"")
        b._run_gcode_worker_blocking = held
        events, restore = self._recording()
        try:
            async def cancelled():
                self.assertTrue(b.schedule_refresh(self.ngc, "wcsoff:G55:z", asyncio.create_task))
                for _ in range(200):
                    await asyncio.sleep(0.005)
                    if b.gcode_parse_proc is not None:
                        break
                self.assertTrue(b.cancel_inflight("wcsoff:G56:z"))
                await asyncio.wait_for(asyncio.gather(*[t for t in asyncio.all_tasks()
                                                        if t is not asyncio.current_task()]), 5.0)
            asyncio.run(cancelled())
            b._run_gcode_worker_blocking = lambda ctx_bytes, timeout: (0, b"x" * 8, b"__SCHEMA__\t8\n")
            stat.g5x_index = 3
            asyncio.run(b.refresh_gcode_preview(self.ngc, reason="wcsoff:G56:z"))
            asyncio.run(b.refresh_gcode_preview(self.ngc, reason="file"))
            wcs[0] = [0.0, 0.0, -400.0]           # a touch-off: the same fixture, another offset
            asyncio.run(b.refresh_gcode_preview(self.ngc, reason="wcsoff:G56:z"))
        finally:
            restore()
        by = lambda tag: [f for t, f in events if t == tag]
        spawns = by("gcode.spawn_start")
        self.assertEqual([f["job"] for f in spawns], [1, 2, 3, 4])
        self.assertEqual([f["active_idx"] for f in spawns], [2, 3, 3, 3])
        self.assertEqual(by("gcode.reparse_superseded")[0]["job"], 1)
        self.assertEqual(by("gcode.parse_cancelled")[0]["job"], 1)
        self.assertEqual([f["job"] for f in by("gcode.worker_done")], [2, 3, 4])
        pubs = by("gcode.publish")
        self.assertEqual([(f["job"], f["active_idx"]) for f in pubs], [(2, 3), (3, 3), (4, 3)])
        self.assertEqual([f["basis"] for f in pubs], [s["basis"] for s in spawns[1:]])
        self.assertNotEqual(spawns[3]["basis"], spawns[2]["basis"], "another offset is another basis")
        self.assertNotEqual(spawns[0]["basis"], spawns[1]["basis"], "another fixture is another basis")
        self.assertEqual(spawns[1]["basis"], spawns[2]["basis"], "the same start is the same basis")
        self.assertRegex(spawns[0]["basis"], r"^[0-9a-f]{12}$")

    def test_the_parse_calls_own_bounds_ride_the_trace(self):
        """Codex R185 VP185-01: the worker's `__PARSE_T0__` / `__PARSE_T1__`
        stamps (its monotonic clock right around parse(ctx)) reach the trace as
        ONE gcode.parse_span per parse, by job, whatever became of it — a
        cancelled parse with its start and no end, never an invented one; no
        stamp, no span; the lines never become worker_log noise."""
        stat = types.SimpleNamespace(ini_filename=self.ini, g5x_index=1)
        b = BulkPipeline(get_stat=lambda: stat, get_machine_units=lambda: "mm",
                         build_wcs_rotation_patches=lambda: {}, get_wcs_off_flat=lambda: [0.0, 0.0, 0.0])
        proc = _FakeProc()

        def held(ctx_bytes, timeout):
            b.gcode_parse_proc = proc
            proc.terminated.wait(5.0)
            return (proc.poll(), b"", b"__PARSE_T0__\t1000\n")
        b._run_gcode_worker_blocking = held
        events, restore = self._recording()
        try:
            async def cancelled():
                self.assertTrue(b.schedule_refresh(self.ngc, "wcsoff:G55:z", asyncio.create_task))
                for _ in range(200):
                    await asyncio.sleep(0.005)
                    if b.gcode_parse_proc is not None:
                        break
                self.assertTrue(b.cancel_inflight("wcsoff:G56:z"))
                await asyncio.wait_for(asyncio.gather(*[t for t in asyncio.all_tasks()
                                                        if t is not asyncio.current_task()]), 5.0)
            asyncio.run(cancelled())
            b._run_gcode_worker_blocking = lambda ctx_bytes, timeout: (
                0, b"x" * 8, b"__PARSE_T0__\t2000\n__PARSE_T1__\t5000\n__SCHEMA__\t8\n")
            asyncio.run(b.refresh_gcode_preview(self.ngc, reason="file"))
            b._run_gcode_worker_blocking = lambda ctx_bytes, timeout: (0, b"x" * 8, b"__SCHEMA__\t8\n")
            asyncio.run(b.refresh_gcode_preview(self.ngc, reason="file"))
            b._run_gcode_worker_blocking = lambda ctx_bytes, timeout: (3, b"", b"__PARSE_T0__\t7000\nparse failed: x\n")
            asyncio.run(b.refresh_gcode_preview(self.ngc, reason="file"))
        finally:
            restore()
        spans = [f for t, f in events if t == "gcode.parse_span"]
        self.assertEqual([(f["job"], f["p0_ns"], f["p1_ns"], f["rc"]) for f in spans],
                         [(1, 1000, None, spans[0]["rc"]), (2, 2000, 5000, 0), (4, 7000, None, 3)])
        self.assertEqual(spans[0]["cancelled"], "wcsoff:G56:z")
        self.assertNotIn("cancelled", spans[1])
        self.assertTrue(all(f["file"] == "big.ngc" for f in spans))
        logs = [f["line"] for t, f in events if t == "gcode.worker_log"]
        self.assertFalse([ln for ln in logs if ln.startswith("__PARSE_T")])

    def test_parse_span_of_reads_the_first_of_each_and_nothing_malformed(self):
        self.assertEqual(parse_span_of(None), {"p0_ns": None, "p1_ns": None})
        self.assertEqual(parse_span_of(b"__PARSE_T0__\t12\n__PARSE_T1__\t34\n"), {"p0_ns": 12, "p1_ns": 34})
        self.assertEqual(parse_span_of(b"__PARSE_T0__\t12\n__PARSE_T0__\t99\n"), {"p0_ns": 12, "p1_ns": None})
        self.assertEqual(parse_span_of(b"__PARSE_T0__\tx\n__PARSE_T1__\t34\n"), {"p0_ns": None, "p1_ns": 34})

    def test_expected_time_is_a_display_never_a_limit(self):
        # M1: the expected time names the wait; the worker is stopped only
        # for a missing witness, the same stall time whatever the size
        b = _pipeline(self.ini)
        est = b.expected_parse_ms(self.ngc)
        self.assertGreaterEqual(est, 1500)          # floor for a small file
        self.assertEqual(b.parse_stall_s(False), 60.0)
        b.parse_ms_by_file[self.ngc] = 30000
        self.assertEqual(b.expected_parse_ms(self.ngc), 30000)
        self.assertEqual(b.parse_stall_s(False), 60.0, "a long history does not move the stall time")
        self.assertEqual(b.expected_parse_ms(os.path.join(self.td, "missing.ngc")), 1500)

    def test_successful_parse_records_its_time_and_clears_inflight(self):
        b = _pipeline(self.ini)
        seen = {}

        def ok(ctx_bytes, timeout):
            seen["timeout"] = timeout
            seen["status"] = b.preview_refresh_status()
            return (0, b"x" * 8, b"__SCHEMA__\t8\n")
        b._run_gcode_worker_blocking = ok
        asyncio.run(b.refresh_gcode_preview(self.ngc, reason="file"))
        self.assertTrue(b.preview_available())
        self.assertIsNone(b.inflight)
        self.assertIn(self.ngc, b.parse_ms_by_file)
        self.assertGreaterEqual(seen["timeout"], 60.0)
        # refresh_running is the scheduler's flag: called directly, no status.
        self.assertIsNone(seen["status"])


class TestPublishedSource(unittest.TestCase):
    """Codex R17 XZ-07: a publication names the TEXT it was parsed from — a
    fingerprint taken before the worker and checked after it. A file that
    changed during the parse publishes no source: nothing can be bound to
    that version, the file edge re-parses."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ini = os.path.join(self.tmp.name, "m.ini")
        open(self.ini, "w").write("[EMC]\n")
        self.ngc = os.path.join(self.tmp.name, "p.ngc")
        open(self.ngc, "w").write("G0 X1\nM2\n")

    def tearDown(self):
        self.tmp.cleanup()

    def _refresh(self, during=None):
        b = _pipeline(self.ini)

        def worker(ctx_bytes, timeout):
            if during:
                during()
            return (0, b"x" * 8, b"__SCHEMA__\t8\n")
        b._run_gcode_worker_blocking = worker
        asyncio.run(b.refresh_gcode_preview(self.ngc))
        return b

    def test_an_unchanged_file_publishes_its_fingerprint(self):
        import hashlib
        b = self._refresh()
        self.assertTrue(b.preview_available())
        self.assertEqual(b.published_source, hashlib.sha256(b"G0 X1\nM2\n").hexdigest())

    def test_a_file_changed_during_the_parse_publishes_no_source(self):
        def edit():
            with open(self.ngc, "a") as f:
                f.write("G0 X2\n")
        b = self._refresh(during=edit)
        self.assertTrue(b.preview_available())
        self.assertIsNone(b.published_source)
        # … and the next parse is requested: the file edge sees only the
        # path and the mtime, which an edit can keep.
        self.assertTrue(b.reparse_pending)
        self.assertEqual(b.reparse_pending_reason, "file")

    def test_clearing_the_preview_clears_the_source(self):
        b = self._refresh()
        b.clear_preview()
        self.assertIsNone(b.published_source)


class TestTheUnitIsReadBesideTheLoop(unittest.TestCase):
    """After a new connection the machine unit is a file again (Codex R836
    MT-I339): asked for in a thread, for the connection the context is made
    for, and never a second time on the loop."""

    def job(self, unit, link=lambda: 1, admit=None):
        with tempfile.TemporaryDirectory() as d:
            ini, ngc = os.path.join(d, "m.ini"), os.path.join(d, "p.ngc")
            for p in (ini, ngc):
                Path(p).write_text("M2\n")
            sent, asked = [], []
            self.b = None

            def read():
                asked.append(threading.current_thread() is loop)
                return unit()
            b = BulkPipeline(get_stat=lambda: types.SimpleNamespace(ini_filename=ini), get_machine_units=read,
                             build_wcs_rotation_patches=lambda: {}, get_connection=link)
            b.admit_begin, self.b = admit, b
            b._run_gcode_worker_blocking = lambda ctx, _t: (sent.append(msgspec.msgpack.decode(ctx)["units"]),
                                                            (0, b"x" * 8, b"__SCHEMA__\t8\n"))[1]
            loop = threading.current_thread()
            asyncio.run(b.refresh_gcode_preview(ngc))
            return sent, asked

    def test_asked_once_in_a_thread(self):
        self.assertEqual(self.job(lambda: "in"), (["in"], [False]))

    def test_asked_again_for_the_connection_that_came_meanwhile(self):
        links = [1]

        def unit():
            links.append(2)
            return "in" if len(links) == 2 else "mm"
        self.assertEqual(self.job(unit, lambda: links[-1]), (["mm"], [False, False]))

    def test_a_connection_that_comes_at_the_admission(self):
        """… in the connect thread, no await needed (Codex R837): one unit with
        another one's fixture is no context — not begun, and asked again."""
        links = [1]
        self.assertEqual(self.job(lambda: "mm", lambda: links[-1], admit=lambda: links.append(2)), ([], [False]))
        self.assertEqual((self.b.reparse_pending, self.b.reparse_pending_reason, self.b.inflight), (True, "file", None))
        self.assertEqual(self.job(lambda: "in", lambda: links[-1]), (["in"], [False]), "the next one")

    def test_before_the_begin_is_admitted(self):
        order = []
        self.assertEqual(self.job(lambda: order.append("unit") or "mm", admit=lambda: order.append("admit")), (["mm"], [False]))
        self.assertEqual(order[:2], ["unit", "admit"])


class TestPinnedReparse(unittest.TestCase):
    """The mid-run tool-table edge (operator 2026-09-29): a re-parse DURING a
    run with the PUBLISHED parse's start state pinned — its ctx (fixture,
    WCS patches, kins), rotary seed and tool seed — niced, on a longer
    leash, and never an estimate for the next idle parse. Only the tool
    table is read live, inside the worker."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ini = os.path.join(self.tmp.name, "m.ini")
        open(self.ini, "w").write("[EMC]\n")
        self.ngc = os.path.join(self.tmp.name, "p.ngc")
        open(self.ngc, "w").write("G0 X1\nM2\n")
        # the machine as the operator loaded the program …
        self.live = types.SimpleNamespace(ini_filename=self.ini, g5x_index=1, axis_mask=0b111111,
                                          actual_position=[0.0] * 9)
        self.patches = {"5221": "10.0"}
        self.kins = (0, None)
        self.b = BulkPipeline(get_stat=lambda: self.live, get_machine_units=lambda: "mm",
                              build_wcs_rotation_patches=lambda: dict(self.patches),
                              get_live_kins=lambda: self.kins,
                              get_wcs_off_flat=lambda: [1.0, 2.0])
        self.sent = []
        self.refuse_pin = False
        self.params_line = (b'__PARAMS__\t{"text": "5181 10.0\\n5211 0.0\\n", '
                            b'"g92": [0, 0, 0, 0, 0, 0, 0, 0, 0]}\n')

        def worker(ctx_bytes, timeout):
            import msgspec
            import time
            ctx = msgspec.msgpack.decode(ctx_bytes)
            self.sent.append((ctx, timeout))
            if ctx.get("nice"):
                time.sleep(0.08)   # a niced mid-run parse is measurably slower
            if self.refuse_pin and ctx.get("seed_tool"):
                return (4, b"", b"__PIN_UNSUPPORTED__\trandom toolchanger\n")
            return (0, b"x" * 8, b'__SCHEMA__\t8\n__ABCSEED__\t{"A": 0.0, "C": 0.0}\n'
                                 b'__TLO__\t{"table_path": "/cfg/tool.tbl", "table_mtime": 5.0, '
                                 b'"tlos": [[13, 0.0, 0.0, 48.2, 8.0]], "applied_tlo": [0.0, 0.0, 0.0], '
                                 b'"loaded_tool": 1, "start_known": true, "tlo_start": [0.0, 0.0, 41.5], '
                                 b'"start_mode": 430, "start_reason": null}\n' + self.params_line)
        self.b._run_gcode_worker_blocking = worker

    def tearDown(self):
        self.tmp.cleanup()

    def _load(self):
        asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason="file"))

    def test_a_published_parse_without_a_start_seed_pins_none(self):
        # an older worker's meta (no start fields) or an unknown start: the
        # pinned parse gets no start state, so it is unknown too (VP-I20)
        self._load()
        for meta in ({"applied_tlo": [0.0, 0.0, 9.0], "loaded_tool": 1},
                     {"applied_tlo": [0.0, 0.0, 9.0], "loaded_tool": 1, "start_known": False,
                      "tlo_start": None, "start_mode": None, "start_reason": "x"}):
            self.b.published_tlo = meta
            self.b.tool_basis = BulkPipeline.basis_of(meta)
            self.assertIsNone(self.b.tool_basis)
            self.assertEqual(self.b.pinned_ctx(self.ngc)["seed_tool"],
                             {"applied_tlo": None, "start_mode": None, "loaded_tool": 1})

    def test_the_published_ctx_is_what_the_worker_was_sent(self):
        self._load()
        self.assertEqual(self.b.published_ctx, self.sent[0][0])
        self.assertEqual(self.b.published_ctx["g5x_index"], 1)

    def test_a_pinned_parse_sends_the_published_start_state_not_the_running_one(self):
        self._load()
        expected_ms = self.b.parse_ms_by_file[self.ngc]
        # … and mid-run: the program switched fixture, rewrote G54 (G10 L2),
        # entered TCP and turned the table
        self.live.g5x_index = 2
        self.patches = {"5221": "99.0"}
        self.kins = (1, None)
        self.live.actual_position = [0.0, 0.0, 0.0, 30.0, 0.0, 90.0, 0.0, 0.0, 0.0]
        asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason="midrun:table_mtime", pinned=True))
        first, pinned = self.sent[0], self.sent[1]
        ctx = pinned[0]
        for k in ("file", "ini_path", "units", "var_patches", "g5x_index", "kins_type", "kins_frame"):
            self.assertEqual(ctx[k], first[0][k], k)
        self.assertEqual(ctx["rotary_pose"], {"A": 0.0, "C": 0.0})
        # the START tool state it was seeded with (VP-I20), not its reported
        # live offset and not the running program's
        self.assertEqual(ctx["seed_tool"], {"applied_tlo": [0.0, 0.0, 41.5], "start_mode": 430,
                                            "loaded_tool": 1})
        self.assertEqual(ctx["nice"], BulkPipeline.PINNED_NICE)
        # the parameter basis the published parse ran on (MR-I02): G30,
        # G92 and every other numbered parameter — not re-read live
        self.assertEqual(ctx["param_text"], "5181 10.0\n5211 0.0\n")
        self.assertEqual(ctx["g92_offset"], [0] * 9)
        self.assertAlmostEqual(pinned[1], first[1] * 3.0)
        # a niced mid-run duration never becomes the next idle estimate
        self.assertEqual(self.b.parse_ms_by_file[self.ngc], expected_ms)
        # consecutive measurements in one run keep the SAME start state
        asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason="midrun:table_mtime", pinned=True))
        again = self.sent[2][0]
        self.assertEqual({k: again[k] for k in ("g5x_index", "var_patches", "kins_type", "rotary_pose")},
                         {k: ctx[k] for k in ("g5x_index", "var_patches", "kins_type", "rotary_pose")})

    def test_the_inflight_snapshot_is_the_pinned_one(self):
        self._load()
        self.live.actual_position = [0.0, 0.0, 0.0, 30.0, 0.0, 90.0, 0.0, 0.0, 0.0]
        seen = {}
        orig = self.b._run_gcode_worker_blocking

        def worker(ctx_bytes, timeout):
            seen["inflight"] = dict(self.b.inflight)
            return orig(ctx_bytes, timeout)
        self.b._run_gcode_worker_blocking = worker
        asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason="midrun:table_mtime", pinned=True))
        inf = seen["inflight"]
        self.assertTrue(inf["pinned"])
        self.assertEqual(inf["rotary_seed"], {"A": 0.0, "C": 0.0})
        self.assertEqual(inf["wcs_off"], None)   # the fake worker reported no __WCSOFF__

    def test_nothing_published_for_the_file_skips_loudly(self):
        import lcnc_trace
        seen = []
        orig = lcnc_trace.emit
        lcnc_trace.emit = lambda tag, **kw: seen.append((tag, kw))
        try:
            asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason="midrun:table_mtime", pinned=True))
        finally:
            lcnc_trace.emit = orig
        self.assertEqual(self.sent, [])
        self.assertIn(("gcode.refresh_skipped", "no-published-ctx"),
                      [(t, kw.get("reason")) for t, kw in seen])

    def test_no_published_parameter_basis_refuses_the_pin(self):
        # a worker that reported no basis: a pinned parse must not fall back
        # to the live file (the MR-I02 class) — it refuses, loudly
        self.params_line = b""
        self._load()
        self.assertIsNone(self.b.pinned_ctx(self.ngc))

    def test_a_random_toolchanger_refuses_once_and_the_edge_stops_asking(self):
        import lcnc_trace
        self._load()
        version = self.b.preview_version
        self.refuse_pin = True
        seen = []
        orig = lcnc_trace.emit
        lcnc_trace.emit = lambda tag, **kw: seen.append(tag)
        try:
            asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason="midrun:table_mtime", pinned=True))
        finally:
            lcnc_trace.emit = orig
        self.assertTrue(self.b.pin_unsupported)
        self.assertIn("gcode.pinned_unsupported", seen)
        self.assertEqual(self.b.preview_version, version)   # no new payload …
        # … and the viewer is TOLD the payload's table is stale until idle
        # (MR-I04) — whichever tool changed
        self.assertEqual(self.b.table_stale, {"reason": "table_mtime", "why": "unsupported"})
        self.assertIn("gcode.table_stale_midrun", seen)
        # the idle edge's parse publishes: the mark goes
        self.refuse_pin = False
        asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason="table_mtime"))
        self.assertIsNone(self.b.table_stale)

    def test_the_stale_mark_ends_with_the_program(self):
        self._load()
        self.b.mark_table_stale("table_row", "no-basis")
        self.b.clear_preview()
        self.assertIsNone(self.b.table_stale)

    def test_unload_forgets_the_ctx(self):
        self._load()
        self.b.clear_preview()
        self.assertIsNone(self.b.published_ctx)
        self.assertIsNone(self.b.published_params)
        self.assertIsNone(self.b.pinned_ctx(self.ngc))


class TestRunBinding(unittest.TestCase):
    """The run's start and the pinned parse that belongs to it (plan „Prüfung
    im Lauf“ 1a/1b, Codex R112–R115): a start is verified only by a direct
    comparison with the published parse's start basis; a pinned parse during
    the run is built from the run's START context — never from a publication
    made since — and names the run only when it is that context, checked
    again at the publish."""

    def setUp(self):
        TestPinnedReparse.setUp(self)
        self.table = os.path.join(self.tmp.name, "tool.tbl")
        open(self.table, "w").write("T13 P1 Z48.2 D8\n")
        os.utime(self.table, (5.0, 5.0))
        self.live.axis_mask = 0b101111                      # X Y Z A C
        self.live.g92_offset = [0.0] * 9
        self.live.tool_offset = (0.0, 0.0, 41.5) + (0.0,) * 6
        self.live.gcodes = (0, 10, -1, 170, 400, 210, 900, 940, 540, 430, 980, 640, -1, 970, 911, 80, -1)
        self.live.tool_in_spindle = 1
        self.live.tool_table = [types.SimpleNamespace(id=13, zoffset=48.2, diameter=8.0)]
        self.run = None
        self.b._get_run_basis = lambda: self.run
        self.on_pinned = None
        tlo = (b'__TLO__\t{"table_path": "' + self.table.encode() + b'", "table_mtime": 5.0, '
               b'"tlos": [[13, 0.0, 0.0, 48.2, 8.0]], "applied_tlo": [0.0, 0.0, 41.5], '
               b'"loaded_tool": 1, "start_known": true, "tlo_start": [0.0, 0.0, 41.5], '
               b'"start_mode": 430, "start_reason": null}\n')

        self.pinned_start = None

        def worker(ctx_bytes, timeout):
            import msgspec
            ctx = msgspec.msgpack.decode(ctx_bytes)
            self.sent.append((ctx, timeout))
            if ctx.get("nice") and self.on_pinned:
                self.on_pinned()
            t = tlo
            if ctx.get("nice") and self.pinned_start:
                t = t.replace(b'"tlo_start": [0.0, 0.0, 41.5]', b'"tlo_start": [0.0, 0.0, ' + self.pinned_start + b']')
            return (0, b"x" * 8, b'__SCHEMA__\t8\n__ABCSEED__\t{"A": 0.0, "C": 0.0}\n'
                    + t + self.params_line)
        self.b._run_gcode_worker_blocking = worker

    def tearDown(self):
        self.tmp.cleanup()

    def _load(self, reason="file"):
        asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason=reason))

    def _check(self, **kw):
        return self.b.run_start_check(self.ngc, self.live, program_source(self.ngc), table_now=self.b.table_time(), **kw)

    def test_what_a_file_gives_the_live_context_is_waited_for_in_the_job(self):
        """The toolsetter's first booking (Codex R835 MT-I335): there before
        the context takes it from memory. A pinned parse has its own."""
        booked = {}

        async def first():
            await asyncio.sleep(0)
            booked["n"] = booked.get("n", 0) + 1
        self.b._before_ctx = first
        self.b._get_toolsetter_ctx = lambda: dict(booked)
        self._load()
        self.assertEqual(self.sent[-1][0]["toolsetter"], {"n": 1})
        asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason="midrun:table_mtime", pinned=True))
        self.assertEqual(booked, {"n": 1})

    def test_the_table_s_time_is_of_the_table_the_parse_read(self):
        self._load()
        self.assertTrue(self._check()[0], self._check())
        self.assertEqual(self.b.table_time(), (self.table, 5.0))
        for now in ((self.table + ".other", 5.0), (self.table, None), (None, None)):
            self.assertEqual(self.b.run_start_check(self.ngc, self.live, program_source(self.ngc), table_now=now),
                             (False, "tool table not readable"))

    def _run(self, run_id=1):
        ctx = self.b.start_ctx(self.ngc)
        return {"run_id": run_id, "state": "sent", "file": self.ngc,
                "source": program_source(self.ngc), "ctx": ctx, "ctx_digest": ctx_digest(ctx),
                "tool_basis_rev": self.b.tool_basis_rev, "verified": True}

    def test_the_published_start_is_verified(self):
        self._load()
        self.assertEqual(self._check(), (True, None))

    def test_a_a_status_out_of_step_with_the_interpreter_is_never_verified(self):
        """(a) The VM's P2 state (start message, Step 0 P2, 2026-11-26): a
        publication made with the status in G55; an abort before the first
        move leaves the interpreter in G54 (an M2 read ahead) while the status
        keeps g5x_index 2 — its own codes say 540. The fixture term compares
        the status with the publication (2 == 2): without the coordinate term
        the start is VERIFIED, and the machine ran G54 (X10 Y10)."""
        import unittest.mock
        from gateway_util import COORD_INCONSISTENT
        self.live.g5x_index = 2
        self.live.gcodes = (0, 10, -1, 170, 400, 210, 900, 940, 550, 430, 980, 640, -1, 970, 911, 80, -1)
        self._load()
        self.assertEqual(self._check(), (True, None), "in step: verified")
        self.live.gcodes = (0, 10, -1, 170, 400, 210, 900, 940, 540, 430, 980, 640, -1, 970, 911, 80, -1)       # the interpreter after the abort
        self.assertEqual(self._check(), (False, COORD_INCONSISTENT))
        with unittest.mock.patch("bulk_pipeline.coordinate_state_contradiction", lambda *a: None):
            self.assertEqual(self._check(), (True, None), "red without the term: the false VERIFIED")
        # P3: the G49 read ahead, the status keeping its tool offset
        self.live.gcodes = (0, 10, -1, 170, 400, 210, 900, 940, 550, 490, 980, 640, -1, 970, 911, 80, -1)
        self.assertEqual(self._check(), (False, COORD_INCONSISTENT))
        self.live.gcodes = (0, 10, -1, 170, 400, 210, 900, 940, 550, 430, 980, 640, -1, 970, 911, 80, -1)
        self.assertEqual(self._check(), (True, None), "back in step")

    def test_b_to_e_the_unconfirmed_basis_plugs_into_the_same_verdict(self):
        """Codex R507 MT507-01 / F-G5X step 1: the codes agree, the basis the
        gateway KNOWS unconfirmed (its reason) is never verified — (b) a stale
        inactive row, (c) an equal G43 mode with an unconfirmed offset value,
        F-G5X's own reasons; (d) a re-parse while it stands stays unverified;
        (e) once the source answers None (a full read, the publication's
        values equal), verified again. An equal status, equal codes or an
        equal parse hash confirm nothing (MF4–MF6)."""
        reason = {"now": None}
        self.b._get_coord_basis_unconfirmed = lambda: reason["now"]
        self._load()
        self.assertEqual(self._check(), (True, None))
        for why in ("G55 row unconfirmed (an inactive G10 not reconciled)",           # (b)
                    "tool offset value unconfirmed (an H change not reconciled)",    # (c)
                    "Coordinates not confirmed — no full read here",                 # F-G5X
                    "publication built from another G54 table",
                    "Interpreter: G54 · Status: G55"):
            with self.subTest(why=why):
                reason["now"] = why
                self.assertIsNone(__import__("gateway_util").coordinate_state_contradiction(
                    self.live.gcodes, self.live.g5x_index, self.live.tool_offset), "the codes agree")
                self.assertEqual(self._check(), (False, why))
                self._load(reason="reparse")                                            # (d)
                self.assertEqual(self._check(), (False, why), "a re-parse confirms nothing")
        reason["now"] = None                                                          # (e)
        self._load(reason="reparse")
        self.assertEqual(self._check(), (True, None))

    def test_the_entry_s_pending_basis_skips_the_basis_term_never_the_contradiction(self):
        """F-G5X v5 §1.1 row 3 (the integration with the start question): the
        ENTRY predicts the start's own read slot — `coord_pending` skips the
        unconfirmed-basis term only; R507's contradiction still stands, and
        without it the record (no pending) judges the basis."""
        from gateway_util import COORD_INCONSISTENT
        self.b._get_coord_basis_unconfirmed = lambda: "Coordinate basis not confirmed"
        self._load()
        self.assertEqual(self._check(), (False, "Coordinate basis not confirmed"), "the record")
        self.assertEqual(self._check(coord_pending=True), (True, None), "the entry: pending")
        self.live.gcodes = (0, 10, -1, 170, 400, 210, 900, 940, 550, 430, 980, 640, -1, 970, 911, 80, -1)
        self.assertEqual(self._check(coord_pending=True), (False, COORD_INCONSISTENT), "a contradiction stands")

    def test_every_difference_from_the_published_start_is_not_verified(self):
        self._load()

        def text():
            open(self.ngc, "w").write("G0 X2\nM2\n")

        def table_time():
            os.utime(self.table, (6.0, 6.0))

        def table_gone():
            os.remove(self.table)
        cases = {
            "text": text,
            "fixture": lambda: setattr(self.live, "g5x_index", 2),
            "fixture table": lambda: self.patches.update({"5221": "11.0"}),
            "G92": lambda: setattr(self.live, "g92_offset", [0.0, 0.0, 0.001] + [0.0] * 6),
            "kins": lambda: setattr(self, "kins", (1, None)),
            "rotary": lambda: setattr(self.live, "actual_position", [0.0] * 3 + [0.02] + [0.0] * 5),
            "rotary set": lambda: setattr(self.live, "axis_mask", 0b111111),
            "tool start": lambda: setattr(self.live, "tool_offset", (0.0, 0.0, 41.6) + (0.0,) * 6),
            "tool mode": lambda: setattr(self.live, "gcodes", (0, 10, -1, 170, 400, 210, 900, 940, 540, 490, 980, 640, -1, 970, 911, 80, -1)),
            "tool in spindle": lambda: setattr(self.live, "tool_in_spindle", 2),
            "table row": lambda: setattr(self.live, "tool_table",
                                         [types.SimpleNamespace(id=13, zoffset=48.3, diameter=8.0)]),
            "table time": table_time,
            "table unreadable": table_gone,
            "parse running": lambda: setattr(self.b, "refresh_running", True),
            "parse pending": lambda: setattr(self.b, "reparse_pending", True),
            "WCS snapshot": lambda: setattr(self.b, "published_wcs_off", [1.0, 2.5]),
            "limits": lambda: (setattr(self.b, "published_limits",
                                       {"source": "live", "limits": {"X": [-100.0, 100.0]}}),
                               setattr(self.live, "joint",
                                       [{"min_position_limit": -100.0, "max_position_limit": 99.0}])),
        }
        for name, change in cases.items():
            with self.subTest(name):
                saved = (open(self.ngc).read(), dict(vars(self.live)), dict(self.patches), self.kins,
                         self.b.refresh_running, self.b.reparse_pending, self.b.published_wcs_off,
                         self.b.published_limits)
                change()
                ok, why = self._check()
                self.assertFalse(ok)
                self.assertTrue(why)
                (text_was, live_was, patches_was, self.kins, self.b.refresh_running,
                 self.b.reparse_pending, self.b.published_wcs_off, self.b.published_limits) = saved
                open(self.ngc, "w").write(text_was)
                vars(self.live).clear()
                vars(self.live).update(live_was)
                self.patches = patches_was
                open(self.table, "w").write("T13 P1 Z48.2 D8\n")
                os.utime(self.table, (5.0, 5.0))
                self.assertEqual(self._check(), (True, None))   # restored: the control
        with self.subTest("another program"):
            self.assertFalse(self.b.run_start_check(self.ngc + "x", self.live, program_source(self.ngc), table_now=self.b.table_time())[0])
        with self.subTest("no status"):
            self.assertFalse(self.b.run_start_check(self.ngc, None, program_source(self.ngc), table_now=self.b.table_time())[0])
        with self.subTest("the caller's open edge"):
            self.assertEqual(self._check(open_drift="toolsetter"), (False, "drift open: toolsetter"))
        with self.subTest("nothing published"):
            self.b.clear_preview()
            self.assertFalse(self._check()[0])

    def test_the_start_ctx_is_a_copy(self):
        self._load()
        ctx = self.b.start_ctx(self.ngc)
        ctx["var_patches"]["5221"] = "77.0"
        ctx["rotary_pose"]["A"] = 5.0
        again = self.b.start_ctx(self.ngc)
        self.assertEqual(again["var_patches"], {"5221": "10.0"})
        self.assertEqual(again["rotary_pose"], {"A": 0.0, "C": 0.0})
        self.assertEqual(ctx_digest(again), ctx_digest(self.b.pinned_ctx(self.ngc)))
        # nice is a priority, not an input
        self.assertEqual(ctx_digest(dict(again, nice=19)), ctx_digest(again))
        self.assertNotEqual(ctx_digest(dict(again, g5x_index=2)), ctx_digest(again))

    def test_a_pinned_parse_for_a_run_is_built_from_the_runs_start(self):
        # R114: verified run A → an ordinary publication B of the same text
        # (another fixture table) → the table edge's pinned parse: its context
        # is A's, and it names run A
        self._load()
        self.run = self._run()
        a_patches = dict(self.patches)
        self.patches = {"5221": "20.0"}
        self._load(reason="wcsoff:G54:x")                   # publication B
        self.assertEqual(self.b.published_ctx["var_patches"], {"5221": "20.0"})
        # the control first: without the run the pinned parse is B's, and no run's
        asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason="midrun:table_mtime", pinned=True))
        self.assertEqual(self.sent[-1][0]["var_patches"], {"5221": "20.0"})
        self.assertIsNone(self.b.published_origin["for_run"])
        asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason="midrun:table_mtime",
                                                 pinned=True, run=self.run))
        ctx = self.sent[-1][0]
        self.assertEqual(ctx["var_patches"], a_patches)
        self.assertEqual(ctx_digest(ctx), self.run["ctx_digest"])
        self.assertEqual(self.b.published_origin["for_run"],
                         {"run_id": 1, "ctx_digest": self.run["ctx_digest"],
                          "tool_basis_rev": self.run["tool_basis_rev"]})
        self.assertTrue(self.b.published_origin["pinned"])
        self.assertEqual(self.b.published_origin["reason"], "midrun:table_mtime")

    def test_a_context_that_is_not_the_runs_names_no_run(self):
        self._load()
        for name, change in (("digest", lambda r: r.update(ctx_digest="0" * 64)),
                             ("file", lambda r: r["ctx"].update(file=self.ngc + "x")),
                             ("no ctx", lambda r: r.update(ctx=None))):
            with self.subTest(name):
                self.run = self._run()
                change(self.run)
                asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason="midrun:table_mtime",
                                                         pinned=True, run=self.run))
                self.assertIsNone(self.b.published_origin["for_run"])

    def test_the_binding_is_checked_again_at_the_publish(self):
        self._load()
        for name, change in (
                ("another run", lambda: setattr(self, "run", dict(self.run, run_id=2))),
                ("no run", lambda: setattr(self, "run", None)),
                ("another basis revision", lambda: setattr(self, "run", dict(self.run, tool_basis_rev=-1))),
                ("the text changed", lambda: open(self.ngc, "w").write("G0 X3\nM2\n"))):
            with self.subTest(name):
                open(self.ngc, "w").write("G0 X1\nM2\n")
                self._load()
                self.run = self._run()
                run = self.run
                self.on_pinned = change
                asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason="midrun:table_mtime",
                                                         pinned=True, run=run))
                self.on_pinned = None
                self.assertIsNone(self.b.published_origin["for_run"])
        with self.subTest("the parse's own start moved the basis"):
            open(self.ngc, "w").write("G0 X1\nM2\n")
            self._load()
            self.run = self._run()
            self.pinned_start = b"41.6"
            asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason="midrun:table_mtime",
                                                     pinned=True, run=self.run))
            self.pinned_start = None
            self.assertNotEqual(self.b.tool_basis_rev, self.run["tool_basis_rev"])
            self.assertIsNone(self.b.published_origin["for_run"])
        with self.subTest("the control: the same run"):
            open(self.ngc, "w").write("G0 X1\nM2\n")
            self._load()
            self.run = self._run()
            asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason="midrun:table_mtime",
                                                     pinned=True, run=self.run))
            self.assertEqual(self.b.published_origin["for_run"]["run_id"], 1)

    def test_the_origin_on_the_wire_has_the_fixtures_keys(self):
        # the client reads scripts/test_fixtures/run_check_wire.json
        wire = json.loads(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts",
                                            "test_fixtures", "run_check_wire.json")).read())["preview_origin"]
        self._load()
        self.run = self._run()
        asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason="midrun:table_mtime",
                                                 pinned=True, run=self.run))
        o = self.b.preview_origin_status()
        self.assertEqual(set(o), set(wire))
        self.assertEqual(set(o["for_run"]), set(wire["for_run"]))
        self.assertEqual(set(o["table"]), set(wire["table"]))

    def test_the_tool_basis_revision_counts_changes_only(self):
        rev0 = self.b.tool_basis_rev
        self._load()
        rev1 = self.b.tool_basis_rev
        self.assertEqual(rev1, rev0 + 1)
        self._load()                                         # the same basis again
        self.assertEqual(self.b.tool_basis_rev, rev1)
        self.b._set_tool_basis({"xyz": [0.0, 0.0, 50.0], "mode": 430})
        self.assertEqual(self.b.tool_basis_rev, rev1 + 1)    # a verify without a new version
        self.b.clear_preview()
        self.assertEqual(self.b.tool_basis_rev, rev1 + 2)

    def test_every_publication_says_where_it_comes_from(self):
        import hashlib
        self.assertIsNone(self.b.preview_origin_status())
        self._load()
        o = self.b.preview_origin_status()
        rows = hashlib.sha256(json.dumps([[13, 0.0, 0.0, 48.2, 8.0]]).encode()).hexdigest()[:16]
        self.assertEqual(o, {"version": self.b.preview_version, "file": self.ngc, "program_id": None,
                             "source": program_source(self.ngc), "reason": "file", "pinned": False,
                             "for_run": None, "table": {"mtime": 5.0, "rows": rows},
                             "tool_basis_rev": self.b.tool_basis_rev,
                             "tool_basis_rev_now": self.b.tool_basis_rev})
        self.b._set_tool_basis({"xyz": [0.0, 0.0, 50.0], "mode": 430})
        o2 = self.b.preview_origin_status()
        self.assertEqual(o2["tool_basis_rev_now"], o["tool_basis_rev"] + 1)
        self.assertEqual(o2["tool_basis_rev"], o["tool_basis_rev"])
        self.b.clear_preview()
        self.assertIsNone(self.b.preview_origin_status())


class TestVerifyAtTheActualOffset(unittest.TestCase):
    """VP-I20, plan Fassungen 4–6: an actual change of the start tool state is
    VERIFIED by a parse at it; the published payload stays when every
    consumer would get the same inputs from it, normalised to the new start
    — no version bump, no transfer — and only the tool basis moves."""

    META = (b'__TLO__\t{"table_path": null, "table_mtime": 5.0, "tlos": [], "applied_tlo": [0.0, 0.0, %s], '
            b'"loaded_tool": 13, "start_known": true, "tlo_start": [0.0, 0.0, %s], "start_mode": 430, '
            b'"start_reason": null}\n')

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ini = os.path.join(self.tmp.name, "m.ini")
        open(self.ini, "w").write("[EMC]\n")
        self.ngc = os.path.join(self.tmp.name, "p.ngc")
        open(self.ngc, "w").write("G53 G0 Z0\nG43 H13\nG0 Z5\nM2\n")
        self.live = types.SimpleNamespace(ini_filename=self.ini, g5x_index=1, axis_mask=0b111,
                                          actual_position=[0.0] * 9, gcodes=(0, 10, -1, 170, 400, 210, 900, 940, 540, 430, 980, 640, -1, 970, 911, 80, -1),
                                          tool_offset=(0.0, 0.0, 65.0512) + (0.0,) * 6)
        self.b = BulkPipeline(get_stat=lambda: self.live, get_machine_units=lambda: "mm",
                              build_wcs_rotation_patches=lambda: {})
        self.sent = []
        self.reply = None

        def worker(ctx_bytes, timeout):
            import msgspec
            ctx = msgspec.msgpack.decode(ctx_bytes)
            path = ctx.get("verify_against")
            self.sent.append({"ctx": ctx, "blob": open(path, "rb").read() if path else None,
                              "inflight": dict(self.b.inflight)})
            z = b"%.4f" % self.live.tool_offset[2]
            meta = self.META % (z, z)
            return self.reply(meta) if self.reply else (0, b"payload@" + z, b"__SCHEMA__\t9\n" + meta)
        self.b._run_gcode_worker_blocking = worker

    def tearDown(self):
        self.tmp.cleanup()

    def _parse(self, reason):
        asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason=reason))

    def test_a_publish_sets_the_tool_basis_to_its_own_start(self):
        self._parse("file")
        self.assertEqual(self.b.tool_basis, {"xyz": [0.0, 0.0, 65.0512], "mode": 430})
        self.assertIsNone(self.b.tool_basis_status(), "equal to tlo_start: nothing to say")
        self.assertNotIn("verify_against", self.sent[0]["ctx"])
        self.assertEqual(self.sent[0]["inflight"]["tlo_seed"]["xyz"], [0.0, 0.0, 65.0512])

    def test_a_verify_parse_that_publishes_leaves_no_temp_file_in_the_published_ctx(self):
        # the pinned parse of the next run copies the published ctx: it carried
        # the removed temp file and compared against nothing (live 2026-10-20,
        # "published payload unreadable: FileNotFoundError")
        self._parse("file")
        self.live.tool_offset = (0.0, 0.0, 65.0562) + (0.0,) * 6
        self._parse("tool_offset")
        self.assertIn("verify_against", self.sent[-1]["ctx"], "the verify parse compared")
        self.assertNotIn("verify_against", self.b.published_ctx)
        self.b.published_params = {"text": "", "g92": None}
        self.assertNotIn("verify_against", self.b.pinned_ctx(self.ngc))

    def test_same_keeps_the_payload_and_moves_only_the_basis(self):
        self._parse("file")
        version, published = self.b.preview_version, (self.b.preview_bytes, self.b.preview_bytes_gz)
        self.live.tool_offset = (0.0, 0.0, 65.0562) + (0.0,) * 6
        self.reply = lambda meta: (0, b"", b"__SCHEMA__\t9\n" + meta
                                   + b'__VERIFY__\t{"same": true, "why": "same"}\n__SAME__\n')
        self._parse("tool_offset")
        sent = self.sent[-1]
        # the worker got the published bytes to compare with …
        self.assertEqual(sent["blob"], published[0] or published[1])
        self.assertFalse(os.path.exists(sent["ctx"]["verify_against"]), "temp file removed")
        # … and nothing was published
        self.assertEqual(self.b.preview_version, version)
        self.assertEqual((self.b.preview_bytes, self.b.preview_bytes_gz), published)
        self.assertEqual(self.b.tool_basis, {"xyz": [0.0, 0.0, 65.0562], "mode": 430})
        self.assertEqual(self.b.tool_basis_status(),
                         {"file": self.ngc, "version": version, "xyz": [0.0, 0.0, 65.0562], "mode": 430})
        # the pinned parse of the next run starts from the verified start
        self.b.published_params = {"text": "", "g92": None}
        self.b.published_ctx = dict(self.b.published_ctx, file=self.ngc)
        self.assertEqual(self.b.pinned_ctx(self.ngc)["seed_tool"]["applied_tlo"], [0.0, 0.0, 65.0562])

    def test_a_verify_same_revalidates_the_publication_a_failure_could_not_replace(self):
        # M1 (Codex R587): the page releases its memory of an invalid shown
        # version only for a publication it adopts or a verify-same bound to
        # exactly that version — the gateway names the latter
        class Gen:
            def snapshot(self):
                return (5, 0)

            def publish_if(self, snap, apply):
                apply()
                return True, (5, 0), None
        self.b.generation = Gen()
        self._parse("file")
        pid, version = f"{self.b.epoch}.5", self.b.preview_version
        self.live.tool_offset = (0.0, 0.0, 65.0562) + (0.0,) * 6
        self.reply = lambda meta: (3, b"", b"parse failed: x\n")
        self._parse("tool_offset")
        self.assertEqual(self.b.preview_invalid_status(), {"program_id": pid, "version": version})
        self.assertIsNone(self.b.preview_revalidated_status())
        self.live.tool_offset = (0.0, 0.0, 65.0572) + (0.0,) * 6
        self.reply = lambda meta: (0, b"", b"__SCHEMA__\t9\n" + meta
                                   + b'__VERIFY__\t{"same": true, "why": "same"}\n__SAME__\n')
        self._parse("tool_offset")
        self.assertEqual(self.b.preview_version, version, "nothing published")
        self.assertIsNone(self.b.preview_invalid_status())
        self.assertEqual(self.b.preview_revalidated_status(), {"program_id": pid, "version": version})
        # a failure again takes the signal back
        self.live.tool_offset = (0.0, 0.0, 65.0582) + (0.0,) * 6
        self.reply = lambda meta: (3, b"", b"parse failed: y\n")
        self._parse("tool_offset")
        self.assertIsNone(self.b.preview_revalidated_status())

    def test_a_difference_publishes_the_verify_parse_itself(self):
        self._parse("file")
        version = self.b.preview_version
        self.live.tool_offset = (0.0, 0.0, 66.0512) + (0.0,) * 6
        self._parse("tool_offset")
        self.assertIn("verify_against", self.sent[-1]["ctx"])
        self.assertEqual(self.b.preview_version, version + 1)
        self.assertEqual(self.b.preview_bytes, b"payload@66.0512")
        self.assertEqual(self.b.tool_basis, {"xyz": [0.0, 0.0, 66.0512], "mode": 430})
        self.assertIsNone(self.b.tool_basis_status())

    def test_only_a_published_payload_is_verified(self):
        self._parse("tool_offset")      # nothing published yet: an ordinary parse
        self.assertNotIn("verify_against", self.sent[-1]["ctx"])
        self.assertEqual(self.b.preview_version % 1, 0)
        self.assertEqual(self.b.preview_bytes, b"payload@65.0512")

    def test_unload_drops_the_basis(self):
        self._parse("file")
        self.b.clear_preview()
        self.assertIsNone(self.b.tool_basis)
        self.assertIsNone(self.b.tool_basis_status())


class _NiceBase(unittest.TestCase):
    """A pipeline over a small program, its worker recording every ctx."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ini = os.path.join(self.tmp.name, "m.ini")
        open(self.ini, "w").write("[EMC]\n")
        self.ngc = os.path.join(self.tmp.name, "p.ngc")
        open(self.ngc, "w").write("G0 X1\nM2\n")
        self.b = _pipeline(self.ini)
        self.sent = []

        def worker(ctx_bytes, timeout):
            import msgspec
            self.sent.append((msgspec.msgpack.decode(ctx_bytes), timeout))
            return (0, b"x" * 8, b"__SCHEMA__\t8\n")
        self.b._run_gcode_worker_blocking = worker
        import lcnc_trace
        self.events = []
        real = lcnc_trace.emit

        def rec(tag, level="info", msg="", **fields):
            self.events.append((tag, dict(fields)))
            return real(tag, level, msg, **fields)
        lcnc_trace.emit = rec
        self.addCleanup(lambda: setattr(lcnc_trace, "emit", real))

    def parse(self, reason):
        asyncio.run(self.b.refresh_gcode_preview(self.ngc, reason=reason))
        return self.sent[-1]


class TestDriftReparseNiced(_NiceBase):
    """P2a-3 (Codex R427/R428): every DRIFT re-parse runs at nice 19 — a load,
    a connect, a schema or an explicit re-parse keeps its priority; the
    longer leash and the history exclusion follow the priority, not `pinned`;
    the spawn names it; the fingerprint never does."""

    def test_a_drift_reparse_runs_niced_a_load_does_not(self):
        for reason in BulkPipeline.LOAD_REASONS:
            ctx, _t = self.parse(reason)
            self.assertNotIn("nice", ctx, reason)
        for reason in ("wcsoff:G54:z", "toolsetter", "rotary:A", "kins:type", "limits"):
            ctx, _t = self.parse(reason)
            self.assertEqual(ctx.get("nice"), BulkPipeline.DRIFT_NICE, reason)
        spawns = [f for t, f in self.events if t == "gcode.spawn_start"]
        self.assertEqual([f["nice"] for f in spawns], [0] * 4 + [19] * 5)

    def test_the_leash_and_the_history_follow_the_priority(self):
        self.b.parse_ms_by_file[self.ngc] = 30000
        _ctx, t_load = self.parse("file")
        self.assertEqual(t_load, BulkPipeline.PARSE_STALL_S)
        loaded = self.b.parse_ms_by_file[self.ngc]
        self.assertLess(loaded, 30000, "a load's duration enters the history")
        _ctx, t_drift = self.parse("wcsoff:G54:z")
        self.assertEqual(t_drift, BulkPipeline.PARSE_STALL_S * BulkPipeline._PINNED_TIMEOUT_FACTOR)
        self.assertEqual(self.b.parse_ms_by_file[self.ngc], loaded, "a niced parse is no estimate")

    def test_the_priority_is_no_input(self):
        ctx, _t = self.parse("wcsoff:G54:z")
        self.assertEqual(ctx_digest(ctx), ctx_digest({k: v for k, v in ctx.items() if k != "nice"}))


class TestNicedOnlyARefresh(_NiceBase):
    """Fable's merge check of P2a: a drift re-parse is niced ONLY when it
    refreshes a preview already published for the same file at the same
    mtime — a parse the operator waits for keeps its priority."""

    def test_a_load_superseded_by_a_drift_edge_is_not_niced(self):
        # nothing published yet: the load's restart under a drift reason
        ctx, t = self.parse("tool_offset")
        self.assertNotIn("nice", ctx)
        ctx, t = self.parse("wcsoff:G54:z")
        self.assertEqual(ctx.get("nice"), BulkPipeline.DRIFT_NICE, "now a preview of this file and mtime stands")

    def test_a_drift_over_a_changed_file_is_not_niced(self):
        self.parse("file")
        st = os.stat(self.ngc)
        os.utime(self.ngc, (st.st_atime, st.st_mtime + 5))     # the file changed meanwhile
        ctx, _t = self.parse("rotary:A")                        # a pending drift reason masks the change
        self.assertNotIn("nice", ctx)

    def test_a_drift_over_another_file_is_not_niced(self):
        self.parse("file")
        other = os.path.join(self.tmp.name, "q.ngc")
        open(other, "w").write("G0 X2\nM2\n")
        st = os.stat(self.ngc)
        os.utime(other, (st.st_atime, st.st_mtime))        # the same mtime: only the file differs
        asyncio.run(self.b.refresh_gcode_preview(other, reason="wcsoff:G54:z"))
        self.assertNotIn("nice", self.sent[-1][0])

    def test_a_drift_over_the_published_same_file_same_mtime_is_niced(self):
        self.parse("file")
        ctx, _t = self.parse("wcsoff:G54:z")
        self.assertEqual(ctx.get("nice"), BulkPipeline.DRIFT_NICE)
        self.assertTrue(self.b.refreshes_published(self.ngc, os.path.getmtime(self.ngc)))

    def test_the_worker_applied_priority_is_traced_with_its_job(self):
        def worker(ctx_bytes, timeout):
            import msgspec
            ctx = msgspec.msgpack.decode(ctx_bytes)
            self.sent.append((ctx, timeout))
            nice = b"__NICE__\t19\n" if ctx.get("nice") else b""
            return (0, b"x" * 8, b"__SCHEMA__\t8\n" + nice)
        self.b._run_gcode_worker_blocking = worker
        self.parse("file")
        self.parse("wcsoff:G54:z")
        done = [f for t, f in self.events if t == "gcode.worker_done"]
        self.assertEqual([f["nice_applied"] for f in done], [None, "19"])


class TestGenerationAtThePublication(unittest.TestCase):
    """P2b-3 through the real refresh_gcode_preview: the snapshot taken before
    the parse's first input read, the publication under the generation's
    lock — a begin while the worker runs leaves the published version alone,
    names the discard and records the job's end; the verify path too."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ini = os.path.join(self.tmp.name, "m.ini")
        open(self.ini, "w").write("[EMC]\n")
        self.ngc = os.path.join(self.tmp.name, "p.ngc")
        open(self.ngc, "w").write("G0 X1\nM2\n")

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, begin_during: bool, stdout=b"\x81\xa4file\xc0", stderr=b"__SCHEMA__\t7\n"):
        import lcnc_trace
        from calc_lifetime import Generation
        b = _pipeline(self.ini)
        g = Generation()
        b.generation = g

        def worker(ctx_bytes, timeout):
            if begin_during:
                g.began("mdi")      # an input write begins while the worker runs
            return (0, stdout, stderr)
        b._run_gcode_worker_blocking = worker
        events, real = [], lcnc_trace.emit

        def rec(tag, level="info", msg="", **fields):
            events.append((tag, dict(fields)))
            return real(tag, level, msg, **fields)
        lcnc_trace.emit = rec
        try:
            v0 = b.preview_version
            b.job_seq = 41
            asyncio.run(b.refresh_gcode_preview(self.ngc, reason="wcsoff:G54:x", job=42))
        finally:
            lcnc_trace.emit = real
        return b, v0, events

    def test_a_begin_while_the_worker_runs_discards_the_publication(self):
        b, v0, events = self._run(begin_during=True)
        self.assertEqual(b.preview_version, v0, "nothing published")
        self.assertFalse(b.preview_available())
        disc = [f for t, f in events if t == "gcode.parse_discarded"]
        self.assertEqual([(f["job"], f["why"], f["gen_at_spawn"], f["gen_now"]) for f in disc], [(42, "mdi", [0, 0], [0, 1])])
        self.assertEqual(b.job_ends[42], {"why": "discarded"})
        self.assertEqual((b.reparse_pending, b.reparse_pending_reason), (True, "discarded:mdi"))

    def test_without_a_begin_it_publishes_and_records_the_version(self):
        b, v0, _events = self._run(begin_during=False)
        self.assertEqual(b.preview_version, v0 + 1)
        self.assertEqual(b.job_ends[42], {"published": v0 + 1})

    def test_the_verify_path_is_gated_too(self):
        tlo = json.dumps({"start_known": True, "tlo_start": [0, 0, 5], "start_mode": "G43"})
        b, v0, events = self._run(begin_during=True, stdout=b"", stderr=("__SAME__\n__TLO__\t" + tlo + "\n").encode())
        self.assertIsNone(b.tool_basis, "the verified basis is not taken")
        self.assertTrue(any(t == "gcode.parse_discarded" for t, _ in events))
