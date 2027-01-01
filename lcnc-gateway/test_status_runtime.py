"""Unit tests for status_runtime (M2) — scripted STAT/ERR/reader stubs, real
var files and INIs in a tempdir. No gateway import, no running LinuxCNC."""
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock
from types import SimpleNamespace
from typing import Any, cast

import linuxcnc

import status_runtime
from command_policy import HEAD_NOT_UPRIGHT, Z_NOT_FLAT
from gateway_util import ProgramView
from status_runtime import StatusRuntime, StatusPayload


class _Stat:
    """Sparse STAT stub: safe_get falls back to default for absent attrs."""
    def __init__(self, **attrs):
        self.polled = 0
        self.__dict__.update(attrs)

    def poll(self):
        self.polled += 1


def _runtime(stat=None, err=None, snapshot=None, tbl_path=None,
             library=None, fb_scale=60, reader_fresh=None, **more):
    """`reader_fresh`: the HAL reader's freshness — by default fresh when a
    snapshot is scripted (a reader that delivered), stale without one."""
    snap = snapshot if snapshot is not None else {}
    fresh = (snapshot is not None) if reader_fresh is None else reader_fresh
    return StatusRuntime(
        get_stat=lambda: stat,
        get_err=lambda: err,
        reader_get=snap.get,
        get_tool_tbl_path=lambda: tbl_path,
        load_tool_library=lambda: library or {},
        get_fb_scale=lambda: fb_scale,
        get_reader_fresh=lambda: fresh, **more,
    )


class TestProgramTimer(unittest.TestCase):
    def _drive(self, rt, mono, interp, paused=False):
        with mock.patch("status_runtime.time.monotonic", return_value=mono):
            return rt.update_program_timer(interp, paused)

    def test_full_run_lifecycle(self):
        rt = _runtime()
        IDLE, RUN = linuxcnc.INTERP_IDLE, linuxcnc.INTERP_READING
        # never run → None
        self.assertIsNone(self._drive(rt, 100.0, IDLE))
        # idle → active: clock starts
        self.assertEqual(self._drive(rt, 101.0, RUN), 0)
        self.assertEqual(self._drive(rt, 105.0, RUN), 4000)
        # running → paused: clock freezes at pause start
        self.assertEqual(self._drive(rt, 106.0, RUN, paused=True), 5000)
        self.assertEqual(self._drive(rt, 110.0, RUN, paused=True), 5000)
        # paused → running: pause segment excluded
        self.assertEqual(self._drive(rt, 112.0, RUN), 5000)
        self.assertEqual(self._drive(rt, 114.0, RUN), 7000)
        # active → idle: final value frozen
        self.assertEqual(self._drive(rt, 115.0, IDLE), 8000)
        self.assertEqual(self._drive(rt, 200.0, IDLE), 8000)
        # next run resets
        self.assertEqual(self._drive(rt, 300.0, RUN), 0)

    def test_interp_paused_state_counts_as_paused(self):
        # STAT.paused can lag; INTERP_PAUSED alone must open a pause segment.
        rt = _runtime()
        RUN, PAUSED = linuxcnc.INTERP_READING, linuxcnc.INTERP_PAUSED
        self._drive(rt, 10.0, RUN)
        self.assertEqual(self._drive(rt, 12.0, PAUSED), 2000)
        self.assertEqual(self._drive(rt, 20.0, PAUSED), 2000)


class TestVarFileAndWcs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.var = os.path.join(self.tmp.name, "test.var")
        self.ini = os.path.join(self.tmp.name, "test.ini")
        with open(self.ini, "w") as f:
            f.write("[RS274NGC]\nPARAMETER_FILE = test.var\n")
        # G54 (5221-5229 + 5230 rotation), G55 X (5241)
        with open(self.var, "w") as f:
            f.write("5221\t10.5\n5222\t-3.25\n5223\t2.0\n5230\t45.0\n5241\t99.0\n")

    def tearDown(self):
        self.tmp.cleanup()

    # The suite installs fake_linuxcnc process-wide (test_rfl_guard /
    # test_command_dispatch import it before us), so these tests stub the INI
    # parser explicitly instead of relying on the real linuxcnc.ini.
    class _IniStub:
        calls = 0

        def __init__(self, path):
            type(self).calls += 1
            self.path = path

        def find(self, section, key):
            assert (section, key) == ("RS274NGC", "PARAMETER_FILE")
            return "test.var"

    def _patch_ini(self):
        self._IniStub.calls = 0
        return mock.patch("status_runtime.linuxcnc.ini", self._IniStub)

    def test_resolve_memoized_per_ini(self):
        stat = _Stat(ini_filename=self.ini)
        rt = _runtime(stat=stat)
        with self._patch_ini():
            self.assertEqual(rt.resolve_var_file_path(), self.var)
            self.assertEqual(rt.resolve_var_file_path(), self.var)
            self.assertEqual(self._IniStub.calls, 1)  # parsed once, not per call
            rt.invalidate_var_file_path()
            self.assertEqual(rt.resolve_var_file_path(), self.var)
            self.assertEqual(self._IniStub.calls, 2)  # re-resolved after reconnect

    def test_the_cells_read_back_land_in_the_rows_there_are(self):
        rt = _runtime(stat=_Stat(ini_filename=self.ini))
        row, before = rt.wcs_cache[1], dict(rt.wcs_cache[1])
        rt.put_wcs_cells([(1, "x", 4.5), (1, "r", 90.0)])
        self.assertIs(rt.wcs_cache[1], row)
        self.assertEqual(row, {**before, "x": 4.5, "r": 90.0})
        self.assertEqual(rt.wcs_cache[0]["x"], 0.0)

    def test_seed_wcs_cache_and_mtime_invalidation(self):
        stat = _Stat(ini_filename=self.ini)
        rt = _runtime(stat=stat)
        with self._patch_ini():
            rt.seed_wcs_cache()
        self.assertEqual(rt.wcs_cache[0]["x"], 10.5)
        self.assertEqual(rt.wcs_cache[0]["y"], -3.25)
        self.assertEqual(rt.wcs_cache[0]["r"], 45.0)
        self.assertEqual(rt.wcs_cache[1]["x"], 99.0)
        # invalidate_wcs_mtime forces the poll-path reseed condition
        self.assertIsNotNone(rt._wcs_var_file_mtime)
        rt.invalidate_wcs_mtime()
        self.assertIsNone(rt._wcs_var_file_mtime)

    def test_write_var_file_updates_replaces_and_inserts_sorted(self):
        status_runtime.write_var_file_updates(
            self.var, {"5222": 7.0, "5301": 1.5})
        raw = status_runtime.read_var_file(self.var, {"5222", "5301", "5221"})
        self.assertEqual(raw["5222"], 7.0)
        self.assertEqual(raw["5301"], 1.5)
        self.assertEqual(raw["5221"], 10.5)  # untouched line intact
        with open(self.var) as f:
            nums = [int(line.split()[0]) for line in f if line.strip()]
        self.assertEqual(nums, sorted(nums))  # inserted in numeric order


class TestPollStatus(unittest.TestCase):
    def _stat(self, **over):
        base = dict(
            ini_filename=None,  # skip var-file path in these tests
            estop=0, enabled=1,
            axis_mask=0b111,  # XYZ — canonical→joint re-indexing needs it
            joints=3, homed=(1, 1, 1, 0, 0),
            g5x_index=1,
            g5x_offset=(1.0, 2.0, 3.0),
            g92_offset=(0.5, 0.0, 0.0),
            rotation_xy=0.0,
            joint_actual_position=(10.0, 20.0, 30.0),
            tool_offset=(0.0, 0.0, 5.0),
            interp_state=linuxcnc.INTERP_IDLE,
            paused=False,
            current_vel=0.0,
            spindle=({"speed": 1200.0, "direction": 1, "override": 1.0},),
            tool_in_spindle=3,
            tool_table=(),
        )
        base.update(over)
        return _Stat(**base)

    def test_joint_limits_ride_the_payload_live(self):
        # The viewer's machine-bounds box follows THESE (2026-09-12), not the
        # INI file: the TWP sim muxes its Z window by kins mode in HAL.
        stat = self._stat(joint=[
            {"min_position_limit": -5000.0, "max_position_limit": 5000.0},
            {"min_position_limit": -5000.0, "max_position_limit": 5000.0},
            {"min_position_limit": -2000.0, "max_position_limit": 0.01}])
        p = _runtime(stat=stat).poll_status()
        self.assertEqual(p.joint_limits, [[-5000.0, 5000.0], [-5000.0, 5000.0], [-2000.0, 0.01]])
        # a joint without limits is None INSIDE the list; no joint info → None
        stat = self._stat(joint=[{"min_position_limit": -1.0, "max_position_limit": 1.0}, {}, {}])
        self.assertEqual(_runtime(stat=stat).poll_status().joint_limits, [[-1.0, 1.0], None, None])
        self.assertIsNone(_runtime(stat=self._stat()).poll_status().joint_limits)

    def test_a_status_asked_for_before_a_loads_open_proves_nothing_of_it(self):
        """R701 MT-I150: the load begins in its write's thread while this
        thread reads the status. What that status names was open before."""
        stat = self._stat(file=None)
        rt = _runtime(stat=stat)
        rt.poll_status()

        def the_load_begins():
            stat.file = "/b.ngc"
            rt.program.request_load("/b.ngc", status_runtime.time.monotonic(), before=None, gen=7)
            rt.program.open_answered(7, None, status_runtime.time.monotonic())    # the names decide
        with mock.patch.object(stat, "poll", the_load_begins):
            self.assertIsNone(rt.poll_status().active_file)
        self.assertTrue(rt.program.change_pending)
        self.assertEqual(rt.poll_status().active_file, "/b.ngc", "the next one is asked for after it")
        self.assertEqual((rt.program.loaded_gen, rt.program.change_pending), (7, False))

    def test_a_status_names_file_and_identity_of_one_load(self):
        """R702 MT-I155: a load can be taken back or replaced while the frame
        is built — its file never goes out with another load's identity."""
        rt = _runtime(stat=self._stat(file="/b.ngc"))
        rt.poll_status()

        class Moves(type(rt.program)):
            """The program is another one after every look at it."""
            looks = 0

            @property
            def view(self):
                self.looks += 1
                return ProgramView(loaded=f"/{self.looks}.ngc", gen=self.looks, seen=True)

            @view.setter
            def view(self, _value):
                pass
        rt.program = Moves()
        p = rt.poll_status()
        self.assertEqual(p.program_id, f"{rt._epoch}.{p.active_file[1:-4]}")

    def test_kins_type_rides_reader_snapshot_absent_is_none(self):
        # Live switchkins pin: raw float from the reader snapshot when the
        # gateway configured it (switchable kins), honest None otherwise —
        # never a synthetic default.
        p = _runtime(stat=self._stat(), snapshot={"kins_type": 1.0}).poll_status()
        self.assertEqual(p.kins_type, 1.0)
        p = _runtime(stat=self._stat()).poll_status()
        self.assertIsNone(p.kins_type)

    def test_the_controller_s_error_is_said_and_an_unread_state_is_none(self):
        # Manual turns amber on it (3b-2 A): RCS_ERROR alone, never a guess.
        for state, said in ((linuxcnc.RCS_ERROR, True), (linuxcnc.RCS_DONE, False),
                            (linuxcnc.RCS_EXEC, False), (None, None)):
            with self.subTest(state=state):
                self.assertIs(_runtime(stat=self._stat(state=state)).poll_status().controller_error, said)

    def test_a_stale_reader_s_last_values_are_no_policy_input(self):
        # Button gates BG-12: the payload keeps the last reading for the
        # display, the policy does not take it as the answer now.
        stat = self._stat(g5x_index=6, actual_position=(0, 0, 0, 0.004, 0, 0, 0, 0, 0))
        snap = {"kins_type": 2.0, "twp_active": 1, "z_eoffset_enable": False}
        fresh = _runtime(stat=stat, snapshot=snap).poll_status()
        stale = _runtime(stat=stat, snapshot=snap, reader_fresh=False).poll_status()
        self.assertEqual((fresh.reader_fresh, stale.reader_fresh), (True, False))
        self.assertEqual(stale.kins_type, 2.0, "the display keeps the last reading")
        ps = status_runtime.policy_state_from_payload(stale, armed=True, kins_switchable=True)
        self.assertEqual((ps.kins_type, ps.twp_active, ps.eoffset_enabled), (None, False, None))
        self.assertFalse(stale.permissions["probe"])
        self.assertIn("unknown", stale.permission_reasons["probe"].lower())

    def test_a_tool_change_request_has_an_identity(self):
        # Button gates BG-17 (Codex R205): a confirmation names its request.
        # A new number on every rising edge and on a tool change while the
        # request stays raised (the next one came between two polls).
        snap = {"tool_change": True, "tool_prep_number": 7}
        rt = _runtime(stat=self._stat(), snapshot=snap)
        first = rt.poll_status().tool_change_seq
        self.assertIsNotNone(first)
        self.assertEqual(rt.poll_status().tool_change_seq, first, "the same request")
        snap["tool_prep_number"] = 9
        second = rt.poll_status().tool_change_seq
        self.assertEqual(second, first + 1)
        snap["tool_change"] = False
        self.assertIsNone(rt.poll_status().tool_change_seq)
        snap["tool_change"] = True
        self.assertEqual(rt.poll_status().tool_change_seq, second + 1, "same tool, a new request")
        snap["tool_change"] = None   # reader gap: no edge invented
        rt.poll_status()
        snap["tool_change"] = True
        self.assertEqual(rt.poll_status().tool_change_seq, second + 1)

    def test_policy_state_carries_the_touchoff_inputs(self):
        # The touch-off gates (2026-08-30) read kins mode × fixture × table
        # pose from the SAME snapshot the broadcast carries: raw pin rounded,
        # 1-based fixture, plane state, A within the provenance window. The
        # kins declaration is NOT a status field — unknown (closed) unless the
        # gateway wires it.
        stat = self._stat(g5x_index=6, actual_position=(0, 0, 0, 0.004, 0, 0, 0, 0, 0))
        p = _runtime(stat=stat, snapshot={"kins_type": 2.0, "twp_active": 1}).poll_status()
        ps = status_runtime.policy_state_from_payload(p, armed=True, kins_switchable=True)
        self.assertEqual((ps.kins_type, ps.g5x_index, ps.twp_active, ps.a_at_zero),
                         (2, 6, True, True))
        self.assertFalse(p.permissions["touchoff"] is False and False)  # sanity: key exists
        self.assertIn("touchoff", p.permissions)
        # Default builder = unknown machine = closed gates, even in G54.
        p2 = _runtime(stat=self._stat(g5x_index=1)).poll_status()
        self.assertFalse(p2.permissions["touchoff"])
        # U-06: a closed gate ships its reason beside the bool; open gates none.
        self.assertIn("unknown", p2.permission_reasons["touchoff"])
        self.assertNotIn("always", p2.permission_reasons)
        # Declared non-switchable: identity, certainly — open in G54 (with a
        # fresh reader that reads the eoffset off: unknown refuses, BG-12).
        rt = _runtime(stat=self._stat(g5x_index=1), snapshot={"z_eoffset_enable": False, "z_eoffset": 0.0})
        rt._get_kins_switchable = lambda: False
        p3 = rt.poll_status()
        self.assertTrue(p3.permissions["touchoff"])
        self.assertTrue(p3.permissions["touchoffRotary"])
        self.assertNotIn("touchoff", p3.permission_reasons)
        # Tilted table: a_at_zero False.
        stat = self._stat(actual_position=(0, 0, 0, 35.0, 0, 0, 0, 0, 0))
        ps = status_runtime.policy_state_from_payload(
            _runtime(stat=stat).poll_status(), armed=True, kins_switchable=False)
        self.assertFalse(ps.a_at_zero)

    def test_work_pos_uses_world_coords_under_nonzero_kins(self):
        # Kins mode 2 (TOOL/plane): joints != world. The DRO math must read
        # canonical actual_position (forward-kins output), not joint values —
        # a tip at the plane origin reads 0 (operator-caught: it did not).
        stat = self._stat(
            joint_actual_position=(111.0, 222.0, 333.0),      # joint space
            actual_position=(1.0, 2.0, 3.0, 0, 0, 0, 0, 0, 0),  # world
            g5x_offset=(1.0, 2.0, 3.0), g92_offset=(0.0,) * 9,
            tool_offset=(0.0, 0.0, 0.0))
        p = _runtime(stat=stat, snapshot={"kins_type": 2.0}).poll_status()
        self.assertEqual(p.work_pos[:3], [0.0, 0.0, 0.0])
        # machine_pos stays the joint truth (recorded limitation).
        self.assertEqual(p.machine_pos[:3], [111.0, 222.0, 333.0])

    def test_work_pos_keeps_joint_path_on_identity(self):
        # Identity (or unknown/non-switchable): encoder-live joints stay the
        # source — they update with the machine off, actual_position freezes.
        stat = self._stat(
            joint_actual_position=(11.0, 22.0, 33.0),
            actual_position=(99.0, 99.0, 99.0, 0, 0, 0, 0, 0, 0),
            g5x_offset=(1.0, 2.0, 3.0), g92_offset=(0.0,) * 9,
            tool_offset=(0.0, 0.0, 0.0))
        p = _runtime(stat=stat, snapshot={"kins_type": 0.0}).poll_status()
        self.assertEqual(p.work_pos[:3], [10.0, 20.0, 30.0])
        p2 = _runtime(stat=stat).poll_status()  # no kins pin sampled
        self.assertEqual(p2.work_pos[:3], [10.0, 20.0, 30.0])

    def test_work_pos_blank_when_world_missing_under_kins2(self):
        # No actual_position while kins != 0: DRO blank, never joint-frame
        # numbers posing as plane coordinates.
        stat = self._stat(joint_actual_position=(11.0, 22.0, 33.0),
                          actual_position=None)
        p = _runtime(stat=stat, snapshot={"kins_type": 2.0}).poll_status()
        self.assertIsNone(p.work_pos)

    def test_seed_wcs_row_xyz_writes_xyz_only_in_place(self):
        cache = [{"x": 1.0, "y": 2.0, "z": 3.0, "a": 4.0, "b": 5.0, "c": 6.0, "r": 7.0}
                 for _ in range(9)]
        same = cache
        status_runtime.seed_wcs_row_xyz(cache, 0, [10.0, 20.0, 30.0])
        self.assertIs(cache, same)                       # gateway holds the same list
        self.assertEqual((cache[0]["x"], cache[0]["y"], cache[0]["z"]), (10.0, 20.0, 30.0))
        self.assertEqual((cache[0]["a"], cache[0]["b"], cache[0]["c"], cache[0]["r"]),
                         (4.0, 5.0, 6.0, 7.0))            # rotary/R untouched
        self.assertEqual(cache[1]["x"], 1.0)               # other rows untouched

    def test_seed_wcs_row_xyz_refuses_non_finite_and_bad_index(self):
        cache = [{"x": 0.0, "y": 0.0, "z": 0.0} for _ in range(9)]
        with self.assertRaises(ValueError):
            status_runtime.seed_wcs_row_xyz(cache, 0, [float("nan"), 0.0, 0.0])
        with self.assertRaises(ValueError):
            status_runtime.seed_wcs_row_xyz(cache, 9, [0.0, 0.0, 0.0])
        with self.assertRaises(ValueError):
            status_runtime.seed_wcs_row_xyz(cache, 0, [1.0, 2.0])
        self.assertEqual(cache[0], {"x": 0.0, "y": 0.0, "z": 0.0})  # never a partial row

    def test_datum_changed_none_when_unreadable_true_past_eps_false_within(self):
        f = status_runtime.datum_changed
        self.assertIsNone(f(None, [0, 0, 0]))
        self.assertIsNone(f([0, 0, 0], None))
        self.assertIsNone(f([0, 0], [0, 0, 0]))
        self.assertFalse(f([1, 2, 3], [1, 2, 3 + 1e-7]))
        self.assertTrue(f([1, 2, 3], [1, 2, 3.5]))

    def test_datum_seq_advanced_none_when_unreadable_true_on_any_change(self):
        # The datum-write epoch: None = no claim (helper predates the pin),
        # any change counts (the counter wraps; the reader floats it).
        f = status_runtime.datum_seq_advanced
        self.assertIsNone(f(None, 5.0))
        self.assertIsNone(f(5.0, None))
        self.assertFalse(f(5.0, 5))
        self.assertTrue(f(5.0, 6.0))
        self.assertTrue(f(4294967295.0, 0.0))   # wrap

    def test_own_var_file_write_does_not_reseed_axis_rows(self):
        # The gateway writing provenance/probe vars bumps the var-file mtime;
        # mark_var_file_written adopts it so the next poll keeps the rows the
        # gateway seeded from the live datum (disk holds shutdown-stale values).
        rt = _runtime(stat=self._stat())
        with tempfile.NamedTemporaryFile("w", suffix=".var", delete=False) as f:
            f.write("5221\t0.0\n")
            path = f.name
        try:
            rt.mark_var_file_written(path, os.path.getmtime(path))
            self.assertEqual(rt._wcs_var_file_mtime, os.path.getmtime(path))
            rt.mark_var_file_written(path + ".missing", None)
            self.assertIsNone(rt._wcs_var_file_mtime)
        finally:
            os.remove(path)

    def _var(self, x, y=0.0, g55=0.0):
        """The parameter file as a synch writes it: a new time every time."""
        with open(self.var, "w") as f:
            f.write(f"5221\t{x}\n5222\t{y}\n5241\t{g55}\n")
        self.at = getattr(self, "at", 1000.0) + 1.0
        os.utime(self.var, (self.at, self.at))

    def test_a_row_taken_over_from_the_datum_outlives_the_file_before_it(self):
        """M535 writes G54 in the interpreter; the switch to MDI before it
        wrote the file with the old one (Fable, stage 3 F3)."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        self.var = os.path.join(d, "m.var")
        rt = _runtime(stat=self._stat())
        self._var(1.0, 2.0, 5.0)
        rt.adopt_wcs_row(0, {"x": 8.0}, self.at)
        # a read begun before the take-over ends after it
        rt._put_wcs_rows(status_runtime.read_var_file(self.var, set(status_runtime._WCS_VARS)), self.at, rt._var_epoch, rt._var_path_epoch, None)
        self.assertEqual([rt.wcs_cache[0]["x"], rt.wcs_cache[0]["y"], rt.wcs_cache[1]["x"]], [8.0, 2.0, 5.0],
                         "only what the file cannot know stays")
        # the gateway's own write carries the old row on
        self._var(1.0, 2.0, 5.0)
        rt.mark_var_file_written(self.var, os.path.getmtime(self.var))
        rt._put_wcs_rows(status_runtime.read_var_file(self.var, set(status_runtime._WCS_VARS)), self.at, rt._var_epoch, rt._var_path_epoch, None)
        self.assertEqual(rt.wcs_cache[0]["x"], 8.0)
        # the next synch knows it all, and so does every file after it
        self._var(9.0)
        for x in (9.0, 9.5):
            self._var(x)
            rt._put_wcs_rows(status_runtime.read_var_file(self.var, set(status_runtime._WCS_VARS)), self.at, rt._var_epoch, rt._var_path_epoch, None)
            self.assertEqual(rt.wcs_cache[0]["x"], x)
        self.assertIsNone(rt._var_ahead)
        rt.adopt_wcs_row(0, {}, self.at)
        self.assertIsNone(rt._var_ahead, "a datum that could not be read claims nothing")

    def test_a_row_taken_over_while_the_file_has_no_time_outlives_it_too(self):
        """LinuxCNC replaces the file as M535's row is taken over: a read of the
        old one, under way or after, does not put the old row back — the next
        synch's does (Codex R817 MT-I300)."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        self.var = os.path.join(d, "m.var")
        for known in (True, False):     # the old file read before the take-over, or not
            with self.subTest(known=known):
                stat = self._stat()
                stat.ini_filename = "/m.ini"
                rt = _runtime(stat=stat)
                rt.resolve_var_file_path = lambda: self.var
                self._var(1.0, 2.0, 5.0)
                old = status_runtime.read_var_file(self.var, set(status_runtime._WCS_VARS))
                if known:
                    rt._wcs_from_file()
                under_way = rt._var_epoch
                rt.adopt_wcs_row(0, {"x": 8.0}, None)
                rt._put_wcs_rows(old, self.at, under_way, rt._var_path_epoch, None)
                self.assertEqual((rt.wcs_cache[0]["x"], rt.wcs_cache[0]["y"], rt._var_ahead[0]), (8.0, 2.0, None),
                                 "asked before: its time is not the reference")
                for _ in range(2):      # read anew, and again: the same old file
                    rt._wcs_from_file()
                    rt._wcs_var_file_mtime = None
                    self.assertEqual((rt.wcs_cache[0]["x"], rt.wcs_cache[1]["x"]), (8.0, 5.0))
                self.assertEqual(rt._var_ahead[0], self.at)
                self._var(9.0)
                rt._wcs_from_file()
                self.assertEqual((rt.wcs_cache[0]["x"], rt._var_ahead), (9.0, None), "the next synch")

    def test_a_time_said_while_the_file_is_asked_stands(self):
        """The gateway writes the file itself, or forces a read, between a
        cycle's question and its answer (Fable's look at afce37e8)."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        self.var = os.path.join(d, "m.var")
        for way in ("our own write", "a forced read"):
            with self.subTest(way):
                stat = self._stat()
                stat.ini_filename = "/m.ini"
                rt = _runtime(stat=stat)
                rt.resolve_var_file_path = lambda: self.var
                self._var(1.0)
                rt._wcs_from_file()
                self.assertEqual((rt.wcs_cache[0]["x"], rt._wcs_var_file_mtime), (1.0, self.at))
                rt.wcs_cache[0]["x"] = 8.0      # from the live datum
                look = rt._look

                def meanwhile(*a, look=look, way=way, rt=rt):
                    got = look(*a)
                    if way == "our own write":
                        self._var(1.0)
                        rt.mark_var_file_written(self.var, self.at)
                    else:
                        rt.invalidate_wcs_mtime()
                    return got
                with mock.patch.object(rt, "_look", meanwhile):
                    rt._wcs_from_file()
                rt._wcs_from_file()
                self.assertEqual(rt.wcs_cache[0]["x"], 8.0 if way == "our own write" else 1.0)

    def test_rows_read_for_another_connection_are_none_of_this_one(self):
        """The same INI, another LinuxCNC: what was read of the file before
        brings neither rows nor a time — and holds up nobody's own read
        (Codex R836 MT-I340: G54 1, 77, 77, 22)."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        self.var = os.path.join(d, "m.var")
        real, begun, let_go, ended = status_runtime.read_var_file, threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(let_go.set)

        def slow(path, wanted):
            rows = real(path, wanted)
            if not begun.is_set():
                begun.set()
                let_go.wait(5)
                ended.set()
            return rows
        for way in ("the cycle", "seed"):
            with self.subTest(way), mock.patch.object(status_runtime, "read_var_file", slow):
                for e in (begun, let_go, ended):
                    e.clear()
                stat = self._stat()
                stat.ini_filename = "/m.ini"
                rt = _runtime(stat=stat)
                rt._in_cycle, rt.resolve_var_file_path = (lambda: threading.current_thread() is threading.main_thread()), lambda: self.var
                rt.wcs_cache[0]["x"] = 1.0
                self._var(77.0)
                old = threading.Thread(target=rt.seed_wcs_cache, daemon=True)
                if way == "seed":
                    old.start()
                else:
                    rt._wcs_from_file()
                self.assertTrue(begun.wait(5))
                rt.invalidate_var_file_path()
                self._var(22.0)
                seen, end = {rt.wcs_cache[0]["x"]}, time.monotonic() + 5
                while 22.0 not in seen and time.monotonic() < end:
                    rt._wcs_from_file()
                    seen.add(rt.wcs_cache[0]["x"])
                    time.sleep(0.005)
                self.assertEqual((seen, ended.is_set()), ({1.0, 22.0}, False), "beside the old read")
                let_go.set()
                self.assertTrue(ended.wait(5))
                if way == "seed":
                    old.join(5)
                self.assertEqual((rt.wcs_cache[0]["x"], rt._wcs_var_file_mtime), (22.0, self.at), "and after it")
                for _ in range(20):
                    rt._wcs_from_file()
                    self.assertEqual((rt.wcs_cache[0]["x"], rt._wcs_var_file_mtime), (22.0, self.at))
                    time.sleep(0.005)

    def test_wcs_prov_a_rides_the_injected_getter_absent_is_none(self):
        p = _runtime(stat=self._stat()).poll_status()
        self.assertIsNone(p.wcs_prov_a)
        rt = _runtime(stat=self._stat())
        rt._get_prov_a = lambda: [0.0, None, 30.0] + [None] * 6
        p2 = rt.poll_status()
        self.assertEqual(p2.wcs_prov_a[:3], [0.0, None, 30.0])

    def test_capture_clean_helpers_closed_on_none(self):
        # Absent/short/malformed inputs read DIRTY — a gate that cannot see
        # the offsets refuses, never assumes clean.
        f = status_runtime.capture_rotary_offsets_clean
        g = status_runtime.capture_g92_xyz_clean
        self.assertFalse(f(None, None))
        self.assertFalse(f([], [0.0] * 9))
        self.assertFalse(f([{"x": 0}], [0.0] * 9))          # row missing a/b/c
        self.assertFalse(f([{"a": 0, "b": 0, "c": 0}], [0.0] * 3))  # short g92
        self.assertFalse(g(None))
        self.assertFalse(g([0.0, 0.0]))

    def test_capture_clean_helpers_read_the_offsets(self):
        f = status_runtime.capture_rotary_offsets_clean
        g = status_runtime.capture_g92_xyz_clean
        row = [{"x": 1.0, "y": 2.0, "z": 3.0, "a": 0.0, "b": 0.0, "c": 0.0}]
        self.assertTrue(f(row, [0.0] * 9))
        self.assertTrue(g([0.0] * 9))
        self.assertFalse(f([{"a": 5.0, "b": 0.0, "c": 0.0}], [0.0] * 9))
        self.assertFalse(f(row, [0, 0, 0, 0.5, 0, 0, 0, 0, 0]))  # G92 rotary
        self.assertFalse(g([1.0, 0, 0, 0, 0, 0, 0, 0, 0]))
        # Linear work offsets and a G92 rotary=0 tail are fine.
        self.assertTrue(g([0, 0, 0, 5.0, 0, 0, 0, 0, 0]))  # rotary g92 is not XYZ's business

    def test_policy_state_carries_the_capture_inputs(self):
        # twp_defined + the two clean flags ride the same snapshot the
        # broadcast carries. The default _stat has G92 X=0.5 — deliberately
        # used as the dirty case; a zeroed G92 with a clean G54 row is open.
        p = _runtime(stat=self._stat(),
                     snapshot={"kins_type": 0.0, "twp_defined": 1}).poll_status()
        ps = status_runtime.policy_state_from_payload(p, armed=True, kins_switchable=True)
        self.assertTrue(ps.twp_defined)
        self.assertFalse(ps.g92_xyz_clean)  # G92 X=0.5 in the default stat
        clean = self._stat(g92_offset=(0.0,) * 9)  # 9-wide like real STAT (short reads closed)
        p2 = _runtime(stat=clean, snapshot={"kins_type": 0.0}).poll_status()
        ps2 = status_runtime.policy_state_from_payload(p2, armed=True, kins_switchable=True)
        self.assertFalse(ps2.twp_defined)
        self.assertTrue(ps2.g92_xyz_clean)
        # rotary_offsets_clean reads the broadcast wcs_table's G54 row (the
        # var-file cache — zeros in these tests) + the G92 rotary tail.
        self.assertTrue(ps2.rotary_offsets_clean)
        # A partial payload (older envelope / test double) reads CLOSED.
        from types import SimpleNamespace
        bare = SimpleNamespace(estop=0, enabled=1, homed=True, paused=False,
                               interp_state=None, eoffset_enabled=False,
                               emc_enable_in=None, rotary_at_zero=True)
        psb = status_runtime.policy_state_from_payload(bare, armed=True,
                                                       kins_switchable=True)
        self.assertFalse(psb.twp_defined)
        self.assertFalse(psb.rotary_offsets_clean)
        self.assertFalse(psb.g92_xyz_clean)

    def test_twp_frame_pins_ride_the_snapshot_raw_and_absent_is_none(self):
        # The three TWP plane-frame pins reach the client UNCONVERTED, with
        # upstream's own unit asymmetry intact: pre-rot in RADIANS, the two
        # angles in DEGREES. That asymmetry is the convention the parse-time
        # markers already use, so both the live and the parsed frame feed
        # kinsForSegment identically — a tidy-up that "fixed" the units on
        # one path would silently put the sim on the wrong plane.
        snap = {"kins_pre_rot": -1.781762,
                "kins_primary_angle": 130.2455,
                "kins_secondary_angle": -40.8555}
        p = _runtime(stat=self._stat(), snapshot=snap).poll_status()
        self.assertEqual(p.kins_pre_rot, -1.781762)
        self.assertEqual(p.kins_primary_angle, 130.2455)
        self.assertEqual(p.kins_secondary_angle, -40.8555)
        # Not sampled (any non-trsrn config) — None, never a default. The
        # client treats a partial trio as no frame at all.
        p = _runtime(stat=self._stat()).poll_status()
        self.assertIsNone(p.kins_pre_rot)
        self.assertIsNone(p.kins_primary_angle)
        self.assertIsNone(p.kins_secondary_angle)

    def test_plane_source_and_all_its_pins_are_one_published_picture(self):
        stat = self._stat()
        old = {"kins_type": 2, "twp_defined": 1, "twp_active": 1,
               "kins_pre_rot": .3, "kins_primary_angle": 20., "kins_secondary_angle": 30.,
               "twp_ox": 10., "twp_oy": 20., "twp_oz": 30.,
               "twp_pox": 1., "twp_poy": 2., "twp_poz": 3.,
               "twp_zx": 0., "twp_zy": 0., "twp_zz": 1.,
               "twp_xx": 1., "twp_xy": 0., "twp_xz": 0.,
               "twp_pose_a": 0., "twp_pose_b": 20., "twp_pose_c": 30.}
        newest = [old]
        calls = []
        def capture(polled):
            self.assertIs(polled, stat)
            self.assertGreater(stat.polled, 0)
            calls.append(polled)
            taken = newest[0]
            newest[0] = dict.fromkeys(old, 999.)  # next reader arrives
            return "old-opaque-source", taken
        rt = _runtime(stat=stat, get_plane_snapshot=capture, get_twp_capable=lambda: True)
        rt._reader_get = lambda key: newest[0].get(key)
        p, data = rt.poll_and_serialize()
        self.assertEqual(len(calls), 1)
        self.assertEqual(p.plane_session, "old-opaque-source")
        self.assertEqual(data['plane_session'], p.plane_session)
        self.assertEqual(p.twp_plane, status_runtime.assemble_twp_plane(old.get))
        self.assertEqual(p.twp_datum, [10., 20., 30.])
        self.assertEqual((p.kins_type, p.kins_pre_rot, p.kins_primary_angle, p.kins_secondary_angle), (2, .3, 20., 30.))
        self.assertEqual((p.twp_defined, p.twp_active, p.twp_pose_a, p.twp_pose_b, p.twp_pose_c), (True, True, 0., 20., 30.))

    def test_plane_source_gap_cannot_borrow_a_still_cached_frame(self):
        rt = _runtime(stat=self._stat(), snapshot={"kins_type": 2, "twp_defined": 1, "twp_active": 1,
                      "twp_pose_a": 0., "twp_pose_b": 20., "twp_pose_c": 30.}, get_plane_snapshot=lambda _stat: None,
                      get_twp_capable=lambda: True)
        p = rt.poll_status()
        for key in ('plane_session', 'kins_type', 'twp_defined', 'twp_active', 'twp_plane', 'twp_datum',
                    'twp_pose_a', 'twp_pose_b', 'twp_pose_c'):
            self.assertIsNone(getattr(p, key), key)
        self.assertIsNone(_runtime(stat=self._stat()).poll_status().plane_session)

    def test_commanded_joints_never_fall_back_to_encoder_positions(self):
        stat = self._stat(joints=6, axis_mask=63, joint_position=(1., 2., 3., 0., 20., 30.),
                          joint_actual_position=(1.002, 2., 3., .0005, 20.0005, 30.0005))
        rt = _runtime(stat=stat, get_twp_capable=lambda: True)
        first = rt.poll_status().joint_commanded_pos
        stat.joint_actual_position = (1.001, 2., 3., -.0005, 19.9995, 29.9995)
        self.assertEqual(rt.poll_status().joint_commanded_pos, first)
        stat.joint_position = None
        self.assertIsNone(rt.poll_status().joint_commanded_pos)

    def test_non_plane_machine_does_not_read_commanded_joints(self):
        class ThreeAxis(_Stat):
            @property
            def joint_position(self):
                raise AssertionError('not used on a machine without a plane')
        stat = ThreeAxis(**self._stat().__dict__)
        self.assertIsNone(_runtime(stat=stat, get_twp_capable=lambda: False).poll_status().joint_commanded_pos)

    def test_twp_pose_a_rides_the_snapshot_raw_including_the_sentinel(self):
        # The plane's assumed table pose. The remap's "no plane defined"
        # sentinel (-1e9) must reach the client UNTOUCHED — the client owns
        # the one place that decides what counts as "no pose", so a gateway
        # that mapped it to None here would give the same answer as "not
        # sampled" for two very different states.
        p = _runtime(stat=self._stat(), snapshot={"twp_pose_a": 20.0}).poll_status()
        self.assertEqual(p.twp_pose_a, 20.0)
        p = _runtime(stat=self._stat(), snapshot={"twp_pose_a": -1e9}).poll_status()
        self.assertEqual(p.twp_pose_a, -1e9)
        # Not sampled (any non-trsrn config) — None, never a default.
        p = _runtime(stat=self._stat()).poll_status()
        self.assertIsNone(p.twp_pose_a)
        # TWP-04: B/C ride the same way, same sentinel rule.
        p = _runtime(stat=self._stat(), snapshot={"twp_pose_b": -40.8, "twp_pose_c": -1e9}).poll_status()
        self.assertEqual(p.twp_pose_b, -40.8)
        self.assertEqual(p.twp_pose_c, -1e9)
        self.assertIsNone(_runtime(stat=self._stat()).poll_status().twp_pose_b)

    def test_payload_core_fields_and_work_pos(self):
        rt = _runtime(stat=self._stat())
        p = rt.poll_status()
        self.assertFalse(p.estop)
        self.assertTrue(p.enabled)
        self.assertTrue(p.homed)              # first 3 joints homed
        self.assertEqual(p.homed_joints, [True, True, True])
        # work = machine − g5x − tool_offset − g92 (rotation 0)
        self.assertAlmostEqual(p.work_pos[0], 10.0 - 1.0 - 0.0 - 0.5)
        self.assertAlmostEqual(p.work_pos[1], 20.0 - 2.0 - 0.0 - 0.0)
        self.assertAlmostEqual(p.work_pos[2], 30.0 - 3.0 - 5.0 - 0.0)
        self.assertEqual(p.spindle_speed, 1200.0)
        self.assertEqual(p.spindle_direction, 1)
        self.assertEqual(p.tool_length, 5.0)  # from tool_offset[2] fallback
        self.assertIsNone(p.tool_table_z, "no table row: no signed table offset, never the active one")

    def test_reader_absence_propagates_none(self):
        # No reader snapshot → every reader-sourced field is None, never a default.
        rt = _runtime(stat=self._stat(), snapshot={})
        p = rt.poll_status()
        for f in ("emc_enable_in", "tool_change_requested", "spindle_load",
                  "probe_input", "eoffset_z", "eoffset_enabled",
                  "comp_method", "comp_grid_version", "spindle_speed_actual"):
            self.assertIsNone(getattr(p, f), f)

    def test_measured_length_and_active_offset_remain_separate_from_fusion_oal(self):
        tool = SimpleNamespace(id=3, diameter=10.0, zoffset=-42.3)
        stat = self._stat(tool_table=(tool,), tool_offset=(0.0, 0.0, 41.9))
        rt = _runtime(stat=stat, library={"3": {
            "oal": 70.0, "body_length": 70.0, "assembly_gauge_length": 100.0,
        }})
        first = rt.poll_status()
        self.assertEqual(first.tool_length, 42.3)
        self.assertEqual(first.tool_table_z, -42.3, "the table's own sign (Codex R45 ST-I04)")
        self.assertEqual(first.tool_offset, [0.0, 0.0, 41.9])
        tool.zoffset = -44.1
        stat.tool_offset = (0.0, 0.0, -44.1)
        second = rt.poll_status()
        self.assertEqual(second.tool_length, 44.1)
        self.assertEqual(second.tool_table_z, -44.1)
        self.assertEqual(second.tool_offset, [0.0, 0.0, -44.1])

    def test_spindle_actual_scaled_by_fb_scale(self):
        rt = _runtime(stat=self._stat(), snapshot={"spindle_speed_in": 100.0},
                      fb_scale=60)
        self.assertEqual(rt.poll_status().spindle_speed_actual, 6000.0)
        rt = _runtime(stat=self._stat(), snapshot={"spindle_speed_in": 100.0},
                      fb_scale=1)
        self.assertEqual(rt.poll_status().spindle_speed_actual, 100.0)

    def test_safety_merge_emc_enable_overrides(self):
        # HAL chain LOW (emc_enable_in False) forces is_estop even when STAT
        # says estop clear (issue #14).
        rt = _runtime(stat=self._stat(), snapshot={"emc_enable_in": False})
        p = rt.poll_status()
        self.assertTrue(p.is_estop)
        self.assertFalse(p.is_enabled)
        self.assertIsInstance(p.permissions, dict)
        self.assertFalse(p.permissions.get("safety"))

    def test_wcs_table_rows_are_copies(self):
        rt = _runtime(stat=self._stat())
        p = rt.poll_status()
        p.wcs_table[0]["x"] = 12345.0
        self.assertNotEqual(rt.wcs_cache[0]["x"], 12345.0)

    def test_active_slot_overwritten_from_stat(self):
        rt = _runtime(stat=self._stat(g5x_index=2, g5x_offset=(7.0, 8.0, 9.0)))
        p = rt.poll_status()
        self.assertEqual(rt.wcs_cache[1]["x"], 7.0)  # G55 (index 2 → slot 1)
        self.assertEqual(p.wcs_table[1]["x"], 7.0)

    def test_poll_and_serialize_shallow_dict(self):
        rt = _runtime(stat=self._stat())
        st, out = rt.poll_and_serialize()
        self.assertEqual(out["enabled"], st.enabled)
        self.assertIn("permissions", out)

    def test_disconnected_raises(self):
        rt = _runtime(stat=None)
        with self.assertRaises(RuntimeError):
            rt.poll_status()


class TestErrors(unittest.TestCase):
    def test_a_read_says_whether_it_reached_the_empty_channel(self):
        # P5 (plan v6, R442): the proof is an empty poll actually seen — its
        # own result, never the list (no channel and a failed read give an
        # empty list too)
        rt = _runtime(err=None)

        class Err:
            def __init__(self, n, fail_at=None):
                self.n, self.fail_at, self.polls = n, fail_at, 0

            def poll(self):
                self.polls += 1
                if self.fail_at is not None and self.polls > self.fail_at:
                    raise RuntimeError("no buffer")
                if self.n <= 0:
                    return None
                self.n -= 1
                return (12, "m")
        for n, drain, count, proven in ((0, False, 0, True), (49, False, 49, True), (50, False, 50, False),
                                        (50, True, 50, True), (51, True, 51, True), (300, True, 300, True),
                                        (1001, True, 1000, False)):
            msgs, why = rt.read_errors(Err(n), drain=drain)
            self.assertEqual((len(msgs), why is None), (count, proven), (n, drain, why))
        self.assertEqual(rt.read_errors(None, drain=True), ([], "no error channel"))
        msgs, why = rt.read_errors(Err(10, fail_at=3), drain=True)
        self.assertEqual(len(msgs), 3)
        self.assertIn("not read", why)

    def test_read_errors_caps_and_drains(self):
        class _Err:
            def __init__(self):
                self.n = 0
            def poll(self):
                self.n += 1
                return (11, f"e{self.n}") if self.n <= 3 else None
        rt = _runtime(err=_Err())
        self.assertEqual(len(rt.read_errors_nonblocking()), 3)
        self.assertEqual(rt.read_errors_nonblocking(), [])

    def test_poll_failure_warns_once_until_reset(self):
        class _Boom:
            def poll(self):
                raise RuntimeError("NML invalid")
        rt = _runtime(err=_Boom())
        with mock.patch("status_runtime._trace.emit") as emit:
            rt.read_errors_nonblocking()
            rt.read_errors_nonblocking()
            self.assertEqual(emit.call_count, 1)  # warn-once
            rt.reset_warn_flags()
            rt.read_errors_nonblocking()
            self.assertEqual(emit.call_count, 2)  # re-armed after reconnect


class TestRotaryAtZero(unittest.TestCase):
    """The surface-map rotary gate's input (W6). Surface-map Z compensation is
    a 3-axis feature; probing or applying it tilted is directionally wrong."""

    XYZ = 0b000000111
    XYZAC = 0b000101111        # A = canonical slot 3, C = slot 5
    NINE = [0.0] * 9

    def _pos(self, **over):
        p = list(self.NINE)
        for slot, val in over.items():
            p[int(slot[1:])] = val
        return p

    def test_three_axis_machine_is_always_at_zero(self):
        self.assertTrue(status_runtime.rotary_at_zero(self.NINE, self.XYZ))
        # Junk in an UNCONFIGURED rotary slot must not close the gate on a
        # machine that has no rotary at all.
        self.assertTrue(status_runtime.rotary_at_zero(self._pos(s3=90.0), self.XYZ))

    def test_configured_rotary_off_zero_is_detected(self):
        self.assertFalse(status_runtime.rotary_at_zero(self._pos(s3=10.0), self.XYZAC))
        self.assertFalse(status_runtime.rotary_at_zero(self._pos(s5=90.0), self.XYZAC))

    def test_servo_dither_tolerated_but_a_real_tilt_is_not(self):
        tol = status_runtime.ROTARY_ZERO_TOL_DEG
        self.assertTrue(status_runtime.rotary_at_zero(self._pos(s3=tol / 2), self.XYZAC))
        self.assertFalse(status_runtime.rotary_at_zero(self._pos(s3=tol * 10), self.XYZAC))

    def test_unreadable_position_is_none_not_zero(self):
        # The caller must refuse on None — a gate that cannot see the rotaries
        # must not assume they are parked.
        self.assertIsNone(status_runtime.rotary_at_zero(None, self.XYZAC))
        self.assertIsNone(status_runtime.rotary_at_zero([1.0, 2.0, 3.0], self.XYZAC))

    def test_unread_axes_are_no_three_axis_machine(self):
        for mask in (None, 0):
            self.assertIsNone(status_runtime.rotary_at_zero(self.NINE, mask), mask)

    def test_a_three_axis_machine_needs_no_position(self):
        self.assertTrue(status_runtime.rotary_at_zero(None, self.XYZ))

    def test_whole_turns_are_zero(self):
        for deg in (360.0, -720.0, 359.97, 360.04):
            self.assertTrue(status_runtime.rotary_at_zero(self._pos(s5=deg), self.XYZAC), deg)
        for deg in (180.0, 359.9, 360.1, -90.0):
            self.assertFalse(status_runtime.rotary_at_zero(self._pos(s5=deg), self.XYZAC), deg)

    def test_a_position_that_is_no_number_is_none(self):
        for bad in (float("nan"), float("inf")):
            self.assertIsNone(status_runtime.rotary_at_zero(self._pos(s3=bad), self.XYZAC))

    def test_reads_canonical_slots_not_joint_order(self):
        # On XYZAC the joint-ordered array has C at index 4, the canonical one
        # at index 5. Feeding a canonical array with C=90 must be detected;
        # reading index 4 (canonical B, unconfigured) would have missed it.
        canonical = self._pos(s5=90.0)
        self.assertEqual(canonical[4], 0.0)      # canonical B, unconfigured
        self.assertFalse(status_runtime.rotary_at_zero(canonical, self.XYZAC))


class TestHeadAndTable(unittest.TestCase):
    """Probing asks how the HEAD stands; the table's own axes are proven apart
    (rotary_sides) and only say for which angle a zero holds."""
    XYZ, XYZAC, XYZABC = 0b111, 0b101111, 0b111111
    AT = {"zero": [0.0, 0.0, 0.0], "A": [10.0, 0.0, 0.0], "B": [0.0, 10.0, 0.0], "C": [0.0, 0.0, 90.0], "A+C": [10.0, 0.0, 90.0]}

    def test_every_axis_that_is_no_table_axis_has_to_stand_at_zero(self):
        for mask, tables, upright in ((self.XYZAC, "AC", {"zero", "A", "C", "A+C"}), (self.XYZAC, "C", {"zero", "C"}),
                                      (self.XYZAC, "A", {"zero", "A"}), (self.XYZAC, "", {"zero"}),
                                      (self.XYZABC, "A", {"zero", "A"}), (self.XYZ, "", set(self.AT))):
            for name, abc in self.AT.items():
                if mask == self.XYZAC and name == "B":
                    continue                    # it has none
                with self.subTest(mask=mask, tables=tables, at=name):
                    self.assertIs(status_runtime.head_upright(abc, mask, frozenset(tables)), name in upright)

    def test_an_angle_not_read_is_not_upright(self):
        for abc in (None, [float("nan"), 0.0, 0.0]):
            self.assertIsNone(status_runtime.head_upright(abc, self.XYZAC, frozenset("C")))
            self.assertFalse(status_runtime.table_turned(abc, self.XYZAC, frozenset("AC")))
        for mask in (None, 0):
            self.assertIsNone(status_runtime.head_upright([0.0] * 3, mask, frozenset()))
            self.assertFalse(status_runtime.table_turned([10.0] * 3, mask, frozenset("A")))
        # the table's own angle is not asked for: it closes nothing
        self.assertTrue(status_runtime.head_upright([float("nan"), 0.0, 0.0], self.XYZAC, frozenset("A")))

    def test_the_table_is_turned(self):
        for tables, turned in (("AC", {"A", "C", "A+C"}), ("C", {"C", "A+C"}), ("", set())):
            for name in ("zero", "A", "C", "A+C"):
                with self.subTest(tables=tables, at=name):
                    self.assertIs(status_runtime.table_turned(self.AT[name], self.XYZAC, frozenset(tables)), name in turned)
        self.assertFalse(status_runtime.table_turned([0.0, 0.0, 360.0], self.XYZAC, frozenset("C")), "a whole turn is none")

    def test_one_turned_axis_is_enough_beside_one_not_read(self):
        nan = float("nan")          # Codex R853 MT-I373
        for abc, tables, turned in (([10.0, 0.0, nan], "AC", True), ([nan, 0.0, 90.0], "AC", True), ([nan, 0.0, nan], "AC", False),
                                    ([10.0, 0.0, nan], "C", False), ([0.0, 0.0, nan], "AC", False), ([0.0, 10.0, 0.0], "ABC", False)):
            with self.subTest(abc=abc, tables=tables):
                self.assertIs(status_runtime.table_turned(abc, self.XYZAC, frozenset(tables)), turned)


class TestWhatIsInZ(unittest.TestCase):
    """The two readings of an external offset: its enable, and what Z carries
    (Codex R842 MT-I350, MT-I352)."""
    XYZ, XY = 0b111, 0b011

    def test_a_missing_pin_is_explained_by_a_machine_without_z_alone(self):
        for mask, known in ((self.XY, True), (0b001001, True), (self.XYZ, False), (0, False), (None, False), ("?", False), (-1, False)):
            with self.subTest(mask=mask):
                self.assertIs(status_runtime.eoffset_state(None, True, mask), False if known else None)
                self.assertIs(status_runtime.eoffset_flat(None, True, mask, 1.0), True if known else None)

    def test_a_stale_reader_knows_neither(self):
        self.assertIsNone(status_runtime.eoffset_state(False, False, self.XY))
        self.assertIsNone(status_runtime.eoffset_flat(0.0, False, self.XY, 1.0))

    def test_a_micron_is_nothing_in_either_unit(self):
        inch = 1 / 25.4
        for z, per_mm, flat in ((0.0, 1.0, True), (0.0009, 1.0, True), (-0.0009, 1.0, True), (0.0011, 1.0, False), (-0.4, 1.0, False),
                                (0.00003, inch, True), (0.0009, inch, False), (0.0009, None, False), (0.00003, None, True),
                                (float("nan"), 1.0, None), (float("inf"), 1.0, None), ("x", 1.0, None)):
            with self.subTest(z=z, per_mm=per_mm):
                self.assertIs(status_runtime.eoffset_flat(z, True, self.XYZ, per_mm), flat)

    def test_the_frame_is_read_only_with_axes_and_declaration(self):
        for mask, kins, read in ((self.XYZ, True, True), (0b101111, True, True), (0, True, False), (None, True, False), (self.XYZ, False, False)):
            with self.subTest(mask=mask, kins=kins):
                p = SimpleNamespace(**{f: None for f in ("emc_enable_in", "interp_state", "paused", "rotary_at_zero")},
                                    estop=False, enabled=True, homed=True, axis_mask=mask)
                s = status_runtime.policy_state_from_payload(cast(Any, p), armed=True, kins_switchable=False, kins_read=kins)
                self.assertIs(s.frame_read, read)

    def test_the_status_says_why_nothing_turns(self):
        """One word for the page: what the jog of a rotary axis is refused by."""
        stat = TestPollStatus()._stat()
        for mask, pins, why in ((self.XYZ, dict(z_eoffset_enable=True, z_eoffset=-0.4), None),
                                (0b101111, dict(z_eoffset_enable=False, z_eoffset=0.0), None),
                                (0b101111, dict(z_eoffset_enable=False, z_eoffset=-0.4), Z_NOT_FLAT),
                                (0b101111, dict(z_eoffset_enable=True, z_eoffset=-0.4), "compensation")):
            with self.subTest(mask=mask, pins=pins):
                stat.axis_mask = mask
                p = _runtime(stat=stat, snapshot=pins, get_kins_read=lambda: True, get_kins_switchable=lambda: False).poll_status()
                self.assertEqual(p.can_tilt, mask != self.XYZ)
                (self.assertIsNone if why is None else self.assertIsNotNone)(p.tilt_refusal)
                self.assertIn(why or "", p.tilt_refusal or "")

    def test_the_status_knows_the_table_from_the_head(self):
        """The published gates and the page's note go by the proven table axes."""
        stat = TestPollStatus()._stat()
        stat.axis_mask = 0b101111
        for tables, a, turned, probing in (("AC", 30.0, True, True), ("C", 30.0, False, False), ("AC", 0.0, False, True), ("", 0.0, False, True)):
            with self.subTest(tables=tables, a=a):
                stat.actual_position = (0.0, 0.0, 0.0, a, 0.0, 0.0, 0.0, 0.0, 0.0)
                p = _runtime(stat=stat, snapshot=dict(z_eoffset_enable=False, z_eoffset=0.0), get_kins_read=lambda: True,
                             get_kins_switchable=lambda: False, get_table_axes=lambda t=tables: frozenset(t)).poll_status()
                self.assertIs(p.table_turned, turned)
                why = (p.permission_reasons or {}).get("probeCycle")
                self.assertEqual(why == HEAD_NOT_UPRIGHT, not probing, why)


if __name__ == "__main__":
    unittest.main()


class _Held:
    """A read the test lets go, per argument (true: at once)."""

    def __init__(self, test, real, *held):
        self.real, self.gates = real, {k: threading.Event() for k in held}
        for g in self.gates.values():
            test.addCleanup(g.set)

    def __call__(self, key, *rest):
        if key in self.gates:
            self.gates[key].wait(10)
        return self.real(key, *rest)


class TestTheFirstSightWaitsForNoFile(unittest.TestCase):
    """Stage 3, G2 (Codex R811 MT811-01): in the status cycle the load record
    and the open file's path are read beside it. Until both are there nothing
    is said of the program — and a record that comes after a load or unload
    began proves nothing, nor does it go back to the disk."""

    A, B = "/nc/a.ngc", "/nc/b.ngc"

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.addCleanup(self.written)        # (before the folder goes: its thread may still write there)
        self.rt = None
        self.path = os.path.join(d.name, "loaded_program.json")
        status_runtime.write_load_record(self.path, (10, 20), self.A)

    def written(self):
        job = self.rt and self.rt._record_job
        if job:
            job.join(5)
            self.assertFalse(job.is_alive())

    def runtime(self, record_held=False, *dead):
        self.rt = rt = StatusRuntime(get_stat=lambda: None, get_err=lambda: None, reader_get=lambda _k: None,
                           get_tool_tbl_path=lambda: None, load_tool_library=lambda: {}, get_fb_scale=lambda: 1.0,
                           get_instance=lambda: (10, 20), load_record_path=self.path, in_cycle=lambda: True)
        self.record = _Held(self, status_runtime.read_load_record, *([self.path] if record_held else []))
        self.disk = _Held(self, status_runtime.canonical_path, *dead)
        for name, held in (("read_load_record", self.record), ("canonical_path", self.disk)):
            p = mock.patch.object(status_runtime, name, held)
            p.start()
            self.addCleanup(p.stop)
        rt._canon_side._read = self.disk
        return rt

    def ticks(self, rt, raw, until, seconds=1.0):
        """Status cycles until `until`; every program they showed."""
        shown, end = set(), time.monotonic() + seconds
        while time.monotonic() < end:
            shown.add(rt.program_tick(raw, True, time.monotonic()))
            if until():
                break
            time.sleep(0.005)
        return shown

    def on_disk(self):
        return status_runtime.read_load_record(self.path, (10, 20))

    def test_nothing_is_said_until_the_record_is_read(self):
        rt = self.runtime(True)
        self.assertEqual(self.ticks(rt, self.A, lambda: False, 0.1), {None})
        self.assertEqual((rt.program.seen, rt.program.unconfirmed), (False, None))
        self.record.gates[self.path].set()
        self.ticks(rt, self.A, lambda: rt.program.loaded == self.A)
        self.assertEqual((rt.program.loaded, rt.program.loaded_own), (self.A, False))

    def load_refused(self, rt):
        rt.begin_program_change()
        self.assertTrue(rt.withdraw_load_proof())
        rt.program.request_load(self.B, time.monotonic(), before=self.A, gen=1)
        rt.program.open_answered(1, False, time.monotonic())
        rt.end_program_change()

    def test_a_record_that_comes_after_a_load_began_proves_nothing(self):
        rt = self.runtime(True)
        self.ticks(rt, self.A, lambda: False, 0.05)
        self.load_refused(rt)
        self.record.gates[self.path].set()
        shown = self.ticks(rt, self.A, lambda: False, 0.15)
        self.assertEqual((shown, rt.program.unconfirmed), ({None}, self.A))
        self.assertEqual(self.on_disk(), status_runtime.LOAD_RECORD_UNSETTLED)
        self.ticks(rt, None, lambda: False, 0.15)               # an empty interpreter settles it: no program
        self.assertEqual(self.on_disk(), (None,))

    def test_nor_does_one_that_was_read_and_not_yet_judged(self):
        rt = self.runtime(False, self.A)                         # the record is there, the file's path is not
        rt.program.restore_resolved(self.A, self.A)
        self.ticks(rt, self.A, lambda: rt._record_read)
        self.assertFalse(rt.program.seen)
        self.load_refused(rt)
        self.disk.gates[self.A].set()
        self.assertEqual(self.ticks(rt, self.A, lambda: rt.program.seen), {None})
        self.assertEqual(rt.program.unconfirmed, self.A)

    def test_a_record_the_disk_does_not_give_is_none(self):
        rt = self.runtime(True)
        with mock.patch.object(status_runtime, "RECORD_WAIT_S", 0.1):
            self.ticks(rt, self.A, lambda: rt.program.seen)
        self.assertEqual((rt.program.loaded, rt.program.unconfirmed), (None, self.A))
        self.record.gates[self.path].set()
        self.assertEqual(self.ticks(rt, self.A, lambda: False, 0.1), {None}, "too late: asked for no more")

    def test_an_own_load_waits_for_neither(self):
        """The old file lies on a share that is gone, so does the record: the
        program loaded meanwhile is loaded, under its own name."""
        rt = self.runtime(True, self.A, self.B)
        self.ticks(rt, self.A, lambda: False, 0.05)
        rt.begin_program_change()
        rt.program.request_load(self.B, time.monotonic(), before=self.A, gen=1)
        self.assertEqual(self.ticks(rt, self.A, lambda: False, 0.05), {None})
        self.assertIsNone(rt.program.unconfirmed, "the load says itself what is loaded")
        rt.program.open_answered(1, True, time.monotonic())
        rt.end_program_change()
        self.assertEqual(self.ticks(rt, self.B, lambda: rt.program.loaded), {self.B})
        self.assertEqual(rt.program.program_id("E"), "E.1")

    def test_an_unload_before_the_first_sight_stays_an_unload(self):
        rt = self.runtime(True)
        self.ticks(rt, self.A, lambda: False, 0.05)
        rt.begin_program_change()
        rt.program.request_unload()
        rt.end_program_change()
        self.record.gates[self.path].set()
        self.assertEqual(self.ticks(rt, self.A, lambda: False, 0.1), {None})
        self.assertIsNone(rt.program.unconfirmed)

    def test_a_loads_time_runs_while_a_path_stands(self):
        rt = self.runtime(False, self.A)
        t = time.monotonic()
        rt.program.request_load(self.B, t, gen=1)
        rt.program.open_answered(1, None, t)
        rt.program_tick(self.A, True, t + 4.9)
        self.assertTrue(rt.program.change_pending)
        self.assertIsNone(rt.program._unresolved)
        rt.program_tick(self.A, True, t + 5.1)
        self.assertEqual(rt.program._unresolved, "the load was not observed in its window")

    def test_the_record_is_written_beside_the_cycle(self):
        rt = self.runtime()
        self.ticks(rt, None, lambda: rt._recorded is None)
        writers, real = [], status_runtime.write_load_record

        def write(*a):
            writers.append(threading.current_thread().name)
            if len(writers) == 1:
                raise OSError("full")
            real(*a)
        with mock.patch.object(status_runtime, "write_load_record", write), \
                mock.patch.object(status_runtime, "RETRY_S", 0.1):
            rt._recorded = object()
            self.ticks(rt, None, lambda: rt._recorded is None, 2.0)
        self.assertEqual(writers, ["load-record"] * 2, "a failed one is written again after RETRY_S, not in each cycle")
        self.assertEqual(self.on_disk(), (None,))


class TestLoadRecord(unittest.TestCase):
    """Codex R16 XZ-08: a restarted gateway adopts the interpreter's open file
    only when its OWN record says it loaded it into THIS LinuxCNC instance;
    otherwise the file is named unconfirmed. Real files, the real tick."""

    MAIN, SUB = "/nc/main.ngc", "/nc/subs/probe.ngc"

    def runtime(self, path, instance):
        rt = StatusRuntime(get_stat=lambda: None, get_err=lambda: None, reader_get=lambda _k: None,
                           get_tool_tbl_path=lambda: None, load_tool_library=lambda: {},
                           get_fb_scale=lambda: 1.0, get_instance=lambda: instance,
                           load_record_path=path)
        return rt

    def begin(self, rt):
        """What a load or unload does before it sends anything."""
        rt.begin_program_change()
        return rt.withdraw_load_proof()

    def opened(self, rt, path, now, answer=True):
        """A load's open and what came of it (True: done, None: no answer)."""
        rt.program.request_load(path, now)
        rt.program.open_answered(None, answer, now)

    def test_the_record_survives_a_restart_of_the_same_instance_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "loaded_program.json")
            first = self.runtime(path, (10, 20))
            first.program_tick(None, True, 0.0)
            self.opened(first, self.MAIN, 0.0)
            self.assertEqual(first.program_tick(self.MAIN, True, 0.1), self.MAIN)
            # restarted during an MDI call into a sub: the record proves MAIN
            again = self.runtime(path, (10, 20))
            self.assertEqual(again.program_tick(self.SUB, False, 0.0), self.MAIN)
            self.assertIsNone(again.program.unconfirmed)
            # a new LinuxCNC (another instance): no proof — named, not loaded
            other = self.runtime(path, (11, 30))
            self.assertIsNone(other.program_tick(self.SUB, True, 0.0))
            self.assertEqual(other.program.unconfirmed, self.SUB)
            # an unload is recorded too
            again.program.request_unload()
            again.program_tick(self.MAIN, True, 0.2)
            after = self.runtime(path, (10, 20))
            self.assertIsNone(after.program_tick(self.MAIN, True, 0.0))
            self.assertEqual(after.program.unconfirmed, self.MAIN)

    def settled(self, path, instance, loaded):
        rt = self.runtime(path, instance)
        rt.program_tick(None, True, 0.0)
        self.opened(rt, loaded, 0.0)
        rt.program_tick(loaded, True, 0.1)
        return rt

    def test_a_restart_between_a_load_and_its_observation_proves_nothing(self):
        # Codex R17 XZ-08 (restart_after_program_open_before_observation):
        # the record still named A while the interpreter already had B open.
        B = "/nc/other.ngc"
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "loaded_program.json")
            rt = self.settled(path, (10, 20), self.MAIN)
            self.assertTrue(self.begin(rt))
            self.opened(rt, B, 1.0)
            rt.end_program_change()
            again = self.runtime(path, (10, 20))
            self.assertIsNone(again.program_tick(B, True, 0.0))
            self.assertEqual(again.program.unconfirmed, B)

    def test_no_old_proof_is_written_back_while_the_change_is_under_way(self):
        B = "/nc/other.ngc"
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "loaded_program.json")
            rt = self.settled(path, (10, 20), self.MAIN)
            self.assertTrue(self.begin(rt))
            rt.program_tick(self.MAIN, True, 0.5)          # a tick before the command went out
            again = self.runtime(path, (10, 20))
            self.assertIsNone(again.program_tick(B, True, 0.0))
            self.opened(rt, B, 1.0)
            rt.end_program_change()
            rt.program_tick(self.MAIN, True, 1.1)          # still pending: nothing written
            self.assertIsNone(self.runtime(path, (10, 20)).program_tick(B, True, 0.0))
            rt.program_tick(B, True, 1.2)                  # observed: the new proof
            self.assertEqual(self.runtime(path, (10, 20)).program_tick(self.SUB, False, 0.0), B)

    def test_a_failed_record_write_proves_nothing_and_is_retried(self):
        # Codex R17 XZ-08 (restart_after_load_record_write_failure): the
        # observation of B could not be recorded — _recorded used to say B.
        import status_runtime as srt
        B = "/nc/other.ngc"
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "loaded_program.json")
            rt = self.settled(path, (10, 20), self.MAIN)
            self.assertTrue(self.begin(rt))
            self.opened(rt, B, 1.0)
            rt.end_program_change()

            def boom(*_a, **_k):
                raise OSError("disk full")
            with mock.patch.object(srt, "write_load_record", boom):
                self.assertEqual(rt.program_tick(B, True, 1.1), B)
            self.assertIsNone(self.runtime(path, (10, 20)).program_tick(B, True, 0.0))
            rt.program_tick(B, True, 1.2)                  # the write works again: retried
            self.assertEqual(self.runtime(path, (10, 20)).program_tick(B, True, 0.0), B)

    def test_an_unload_under_way_proves_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "loaded_program.json")
            rt = self.settled(path, (10, 20), self.MAIN)
            self.assertTrue(self.begin(rt))    # then abort + reset_interpreter …
            again = self.runtime(path, (10, 20))           # … and the gateway stopped
            self.assertIsNone(again.program_tick(self.MAIN, True, 0.0))
            self.assertEqual(again.program.unconfirmed, self.MAIN)
            rt.program.request_unload()
            rt.end_program_change()
            rt.program_tick(self.MAIN, True, 0.3)          # reset leaves STAT.file on MAIN
            after = self.runtime(path, (10, 20))
            self.assertIsNone(after.program_tick(self.MAIN, True, 0.0))

    def test_a_load_whose_window_ran_out_proves_neither_program(self):
        # Codex R18 XZ-08 (observation_after_load_window): B was first seen
        # after LOAD_WINDOW_S — the window ran out, and the next tick wrote
        # MAIN back as settled although the interpreter had B open. The late
        # file is still no load context; MAIN is no proof either.
        B = "/nc/other.ngc"
        W = __import__("gateway_util").LOAD_WINDOW_S
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "loaded_program.json")
            rt = self.settled(path, (10, 20), self.MAIN)
            self.assertTrue(self.begin(rt))
            self.opened(rt, B, 10.0)
            rt.end_program_change()
            self.assertIsNone(rt.program_tick(B, True, 10.0 + W + 0.1))
            self.assertEqual(rt.program.unconfirmed, B)
            again = self.runtime(path, (10, 20))
            self.assertIsNone(again.program_tick(B, True, 0.0), "the record proves no program")
            self.assertEqual(again.program.unconfirmed, B)
            # the interpreter back on MAIN proves no return to it either
            self.assertIsNone(rt.program_tick(self.MAIN, True, 20.0))
            self.assertEqual(rt.program.unconfirmed, self.MAIN)
            self.assertIsNone(self.runtime(path, (10, 20)).program_tick(self.MAIN, True, 0.0))
            # resolved by a load …
            self.opened(rt, self.MAIN, 21.0)
            self.assertEqual(rt.program_tick(self.MAIN, True, 21.1), self.MAIN)
            self.assertIsNone(rt.program.unconfirmed)
            self.assertEqual(self.runtime(path, (10, 20)).program_tick(self.SUB, False, 0.0), self.MAIN)

    def test_a_change_that_ended_without_its_outcome_proves_nothing(self):
        # Codex R18 XZ-08 (the unload's error and abort paths): abort and
        # reset_interpreter may have reached task when the handler was
        # cancelled — the loaded program is not known.
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "loaded_program.json")
            rt = self.settled(path, (10, 20), self.MAIN)
            self.assertTrue(self.begin(rt))
            rt.program.abandon_change()
            rt.end_program_change()
            self.assertIsNone(rt.program_tick(self.MAIN, True, 0.5), "MAIN is no longer proven")
            self.assertEqual(rt.program.unconfirmed, self.MAIN)
            again = self.runtime(path, (10, 20))
            self.assertIsNone(again.program_tick(self.MAIN, True, 0.0))
            self.assertEqual(again.program.unconfirmed, self.MAIN)
            # … resolved when the interpreter has nothing open
            self.assertIsNone(rt.program_tick(None, True, 0.6))
            self.assertIsNone(rt.program.unconfirmed)
            after = self.runtime(path, (10, 20))
            self.assertIsNone(after.program_tick(self.MAIN, True, 0.0))
            self.assertEqual(after.program.unconfirmed, self.MAIN, "the record says nothing is loaded")

    def test_a_proof_that_cannot_be_withdrawn_refuses_the_change(self):
        import gateway_util
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "loaded_program.json")
            rt = self.settled(path, (10, 20), self.MAIN)

            def boom(*_a, **_k):
                raise OSError("read-only")
            with mock.patch.object(gateway_util, "atomic_write_bytes", boom):
                self.assertTrue(self.begin(rt), "the old record is removed instead")
            self.assertFalse(os.path.exists(path))
            rt.end_program_change()
            os.makedirs(path)                              # neither writable nor removable
            with mock.patch.object(gateway_util, "atomic_write_bytes", boom):
                self.assertFalse(self.begin(rt))

    def test_a_publication_and_a_withdrawal_never_overlap(self):
        """Codex R702 MT-I154: whichever came second stands. The poller asks
        and goes on — it never waits for the disk a load waits for."""
        import gateway_util
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "loaded_program.json")
            rt = self.settled(path, (10, 20), self.MAIN)
            entered, release = threading.Event(), threading.Event()
            real = gateway_util.atomic_write_bytes

            def held(*a, **k):
                entered.set()
                release.wait(5)
                return real(*a, **k)
            # an older publication first: the withdrawal waits for it
            rt._recorded = object()
            with mock.patch.object(gateway_util, "atomic_write_bytes", held):
                older = threading.Thread(target=lambda: rt.program_tick(self.MAIN, True, 0.5))
                older.start()
                self.assertTrue(entered.wait(5))
                rt.begin_program_change()
                withdrawal = threading.Thread(target=rt.withdraw_load_proof)
                withdrawal.start()
                withdrawal.join(0.1)
                self.assertTrue(withdrawal.is_alive())
                release.set()
                older.join(5)
                withdrawal.join(5)
            self.assertEqual(gateway_util.read_load_record(path, (10, 20)), "unsettled")
            rt.end_program_change()                       # refused before its open: MAIN is proven again
            rt.program_tick(self.MAIN, True, 0.6)
            self.assertEqual(gateway_util.read_load_record(path, (10, 20)), (self.MAIN,))
            # the withdrawal first: the poller skips the tick
            entered.clear()
            release.clear()
            with mock.patch.object(gateway_util, "atomic_write_bytes", held):
                rt.begin_program_change()
                withdrawal = threading.Thread(target=rt.withdraw_load_proof)
                withdrawal.start()
                self.assertTrue(entered.wait(5))
                rt.end_program_change()                   # its command gave up during the write
                tick = threading.Thread(target=lambda: rt.program_tick(self.MAIN, True, 0.7))
                tick.start()
                tick.join(2)
                self.assertFalse(tick.is_alive(), "the poller waits for a load's disk")
                release.set()
                withdrawal.join(5)
            # the next tick records again
            self.assertEqual(gateway_util.read_load_record(path, (10, 20)), "unsettled")
            rt.program_tick(self.MAIN, True, 0.8)
            self.assertEqual(gateway_util.read_load_record(path, (10, 20)), (self.MAIN,))
            # given up before its turn, it leaves the proof as it is (Codex R703 MT-I159)
            self.assertIs(rt.withdraw_load_proof(), False)
            self.assertEqual(gateway_util.read_load_record(path, (10, 20)), (self.MAIN,))

    def test_the_change_is_asked_before_the_program_it_protects(self):
        """A whole load fits between the two reads the other way round: the
        old program, read first, and the flag already down again."""
        import gateway_util
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "loaded_program.json")
            rt = self.settled(path, (10, 20), self.MAIN)
            self.assertTrue(self.begin(rt))
            old = rt.program.view

            class Ends:
                """Reading the program lets the load end."""
                @property
                def view(self):
                    rt.end_program_change()
                    return old
            rt.program, kept = Ends(), rt.program
            rt._record_loaded_program()
            rt.program = kept
            self.assertEqual(gateway_util.read_load_record(path, (10, 20)), "unsettled")

    def test_the_status_names_an_unconfirmed_file(self):
        import dataclasses
        self.assertIn("program_unconfirmed", {f.name for f in dataclasses.fields(StatusPayload)})
