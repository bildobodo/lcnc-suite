"""A work offset's record through the gateway (3b-2 D, plan v14, Codex R765 /
R766): "its angle is unknown" stands in the block of the G10 that changes the
row, the stamp follows in a block of its own, and nothing the gateway did not
read from a fresh parameter file counts. The controller here has an
interpreter of its own, as rs274ngc_pre.cc has it: a block's parameters are
taken before its G10 runs, a synch saves the rows the file already has under a
new inode, and a row the file lacks reads 0 after a start."""
import ast
import asyncio
import contextlib
import logging
import os
import re
import runpy
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import linuxcnc

import coord_fixture
import gateway
import gw_link
import gw_facts
import gw_state
import gw_lane
import gw_params
import gw_zeros
import gw_coords
import gw_preview
import link_fixture
from command_policy import WCS_RECORD_REFUTED, WCS_RECORD_UNKNOWN
from link_fixture import current
from test_admission_fields import _Base, _payload, _run

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest

TWP = Path(__file__).resolve().parent.parent / "examples" / "sim_config" / "twp" / "python"
twp_prov = runpy.run_path(str(TWP / "twp_prov.py"))
P1 = gw_zeros.wcs_prov_params(1)
AT30 = {"kins": 0.0, "a": 30.0, "x": 0.0, "y": 0.0, "z": 0.0}
UNKNOWN = f" #{P1['stamped']}=1.000000 #{P1['kins']}=-1.000000"
FULL = {"cmd": "touchoff", "axes": {"X": 0.0, "Y": 0.0, "Z": 0.0}}
Z_ALONE = {"cmd": "touchoff", "axes": {"Z": 1.0}}


@contextlib.contextmanager
def _refusing(prefix):
    """The write's own admit closes at each line that begins with `prefix`."""
    real = gw_lane._cmd_blocking

    async def refuse(conn, command, *a, **k):
        if command.name == "mdi" and command.args[0].startswith(prefix):
            raise gw_state._WriteRefused("closed meanwhile")
        return await real(conn, command, *a, **k)
    with mock.patch.object(gw_lane, "_cmd_blocking", refuse):
        yield


def _held(prefix, sent):
    """The handler hangs at each line that begins with `prefix`: before it
    goes out, or (`sent`) after."""
    def held(real, reached):
        async def at(conn, command, *a, **k):
            hit = command.name == "mdi" and command.args[0].startswith(prefix)
            r = await real(conn, command, *a, **k) if sent or not hit else None
            if hit:
                reached.set()
                await asyncio.Event().wait()
            return r
        return at
    return held


class _Machine(_Base):
    """G54 (0,0,0), stamped at A30 in the interpreter, in the file and in the
    gateway's memory; the table stands at A0."""
    records_out = False

    def setUp(self):
        super().setUp()
        self._mode_follows()
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        self.var = os.path.join(d.name, "sim.var")
        coord_fixture.path(self, gateway._cb.PATH_DETECTOR)
        coord_fixture.interim(self)
        self.reader.snapshot(kins_type=0, z_eoffset_enable=False, z_eoffset=0.0)
        self.params = {n: 0.0 for n in range(5221, 5401)}
        self.rows = set(self.params)               # the rows the parameter file has
        self.stamp(1, AT30)
        self.refused = lambda line: False          # lines the interpreter refuses while reading
        self.fails = lambda line: False            # ... whose G10 fails while executing
        self.synchs = True
        st = current().stat
        st.g92_offset = (0.0,) * 9
        st.task_state = linuxcnc.STATE_ON
        self.table(0.0)
        self._show()
        self._save()
        prov, ens = dict(gw_facts._session.prov), set(gw_facts._session.prov_rows_ensured)
        rows = [dict(r) for r in gw_state._status_runtime.wcs_cache]

        def restore():
            gw_facts._session.prov.clear()
            gw_facts._session.prov.update(prov)
            gw_facts._session.prov_rows_ensured.clear()
            gw_facts._session.prov_rows_ensured.update(ens)
            for r, old in zip(gw_state._status_runtime.wcs_cache, rows):
                r.clear()
                r.update(old)
        self.addCleanup(restore)
        for target, name in ((gw_state, "_resolve_var_file_path"), (gw_state._status_runtime, "resolve_var_file_path")):
            p = mock.patch.object(target, name, lambda: self.var)
            p.start()
            self.addCleanup(p.stop)
        self.cmd.mdi = self._mdi
        self.cmd.task_plan_synch = self._synch
        self.cmd.wait_complete = lambda t=5.0: self.rc
        self.rc = linuxcnc.RCS_DONE
        self.gateway_starts()

    def _send(self, msg, **state):
        return super()._send(msg, **{"g5x_index": current().stat.g5x_index, "kins_type": 0, **state})

    def _cancelled(self, msg, at, **state):
        """`msg`, its handler cancelled while `at` (a patch of the gateway's
        own function: name, replacement given the real one) holds it."""
        async def go():
            reached, home = asyncio.Event(), link_fixture.home(at[0])
            with mock.patch.object(home, at[0], at[1](getattr(home, at[0]), reached)):
                gw_state._shared_status = _payload(**{"g5x_index": 1, "kins_type": 0, **state})
                task = asyncio.ensure_future(gateway.handle_command(msg, True))
                await asyncio.wait_for(reached.wait(), 5)
                task.cancel()
                return (await asyncio.gather(task, return_exceptions=True))[0]
        n = len(self._mdi_lines())
        self.assertIsInstance(_run(go()), asyncio.CancelledError)
        return self._mdi_lines()[n:]

    def _reads(self, *cases):
        """Each (touch-off, its offset lines and synchs in order): a synch
        waits for the machine, so only where it decides."""
        order, mdi, synch = [], self.cmd.mdi, self.cmd.task_plan_synch
        self.enterContext(mock.patch.object(self.cmd, "mdi", lambda line: (order.append(line[:4]), mdi(line))[1]))
        self.enterContext(mock.patch.object(self.cmd, "task_plan_synch", lambda: (order.append("synch"), synch())[1]))
        for what, want in cases:
            order.clear()
            r = what()
            self.assertTrue(r["ok"], r)
            self.assertEqual([x for x in order if x != "#523"], want)

    # --- the machine ---------------------------------------------------------
    def table(self, a):
        st = current().stat
        st.joint_actual_position = (0.0, 0.0, 0.0, a, 0.0) + (0.0,) * 4
        st.position = st.actual_position = (0.0, 0.0, 0.0, a) + (0.0,) * 5

    def stamp(self, row, rec):
        n = gw_zeros.wcs_prov_params(row)
        self.params.update({n[k]: v for k, v in rec.items()})
        self.params[n["stamped"]] = 1.0

    def _show(self):
        st = current().stat
        base = 5221 + (int(st.g5x_index) - 1) * 20
        st.g5x_offset = tuple(self.params[base + i] for i in range(9))

    def _save(self):
        with open(self.var + ".new", "w") as f:
            f.writelines(f"{n}\t{self.params[n]:.6f}\n" for n in sorted(self.rows))
        os.replace(self.var + ".new", self.var)

    def _synch(self):
        self.cmd.calls.append(("task_plan_synch", (), {}))
        if self.synchs:
            with open(self.var) as f:              # rows the gateway added meanwhile are saved too
                self.rows |= {int(x.split()[0]) for x in f}
            self._save()
        self.rc = linuxcnc.RCS_DONE if self.synchs else linuxcnc.RCS_ERROR
        return 0

    def _mdi(self, line):
        self.cmd.calls.append(("mdi", (line,), {}))
        bad = self.refused(line)
        late = not bad and self.fails(line)
        self.rc = linuxcnc.RCS_ERROR if bad or late else linuxcnc.RCS_DONE
        if bad:
            return 0
        for n, v in re.findall(r"#(\d+)=(\S+)", line):       # the parameters first
            self.params[int(n)] = float(v)
        g10 = re.match(r"G10 L(2|20) P(\d) ([^#]*)", line)
        if late:
            pass
        elif g10:
            base = 5221 + (int(g10[2]) - 1) * 20
            pos = current().stat.position
            for w in g10[3].split():
                i = "XYZABCUVWR".index(w[0])
                self.params[base + i] = float(w[1:]) if g10[1] == "2" else pos[i] - float(w[1:])
        elif line.startswith("o<twp_touchoff>"):
            self.m535(int(line.split("[")[1].split("]")[0]))
        self._show()
        return 0

    def m535(self, mask):
        """The remap's own order (remap.py M535), on its own functions."""
        ends = mask & 7 == 7 or twp_prov["record_holds"](self.params, 1, [self.params[n] for n in (5221, 5222, 5223)])
        twp_prov["write_unknown"](self.params, 1)
        xyz = [4.0, 5.0, 6.0] if mask & 7 == 7 else [self.params[5221], self.params[5222], 6.0]
        self.params.update(zip((5221, 5222, 5223), xyz))
        if ends:
            twp_prov["write_record"](self.params, 1, xyz)

    def linuxcnc_ends_and_starts(self):
        self._save()
        self.params = {n: self.params[n] if n in self.rows else 0.0 for n in self.params}

    def lose(self, *names):
        """The parameter file without these rows of G54's record."""
        self.rows -= {P1[k] for k in names}
        self._save()

    # --- the gateway ---------------------------------------------------------
    def gateway_starts(self):
        """A gateway without a memory."""
        gw_facts._session.prov.clear()
        gw_facts._session.prov_rows_ensured.clear()
        for i, r in enumerate(gw_state._status_runtime.wcs_cache):
            r.update({k: self.params[5221 + 20 * i + j] for j, k in enumerate("xyz")})
        _run(gw_zeros._ensure_prov_var_rows())

    def zero(self):
        n = len(self.cmd.calls)
        r = self._send({"cmd": "go_to_zero"})
        return r, [a[0] for name, a, _k in self.cmd.calls[n:] if name == "mdi"]

    def assertUnknown(self, row=1, why=WCS_RECORD_UNKNOWN):
        r, lines = self.zero()
        self.assertEqual((r, [x for x in lines if x.startswith("O<")]), ({"ok": False, "error": why}, []))
        self.assertEqual(self.shown(row), (None, True))

    def shown(self, row=1):
        """The status: the angle, and whether it is unknown."""
        st = gw_state._status_runtime
        return st._get_prov_a()[row - 1], st._get_prov_open()[row - 1]

    def assertReturnsTo(self, a):
        r, lines = self.zero()
        self.assertTrue(r["ok"], r)
        self.assertEqual(lines, [f"O<go_to_zero> CALL [{a:.4f}]"])


CLEAR = {"cmd": "clear_wcs", "target": "G54"}
STAMP = f"#{P1['kins']}="
WRITERS = (CLEAR, {"cmd": "clear_wcs", "target": "all"}, {"cmd": "set_wcs", "target": "G54", "x": 1.0, "y": 0.0, "z": 0.0},
           {"cmd": "set_wcs", "target": "G54", "x": 1.0}, FULL, {"cmd": "touchoff", "axes": {"X": 0.0}})


class TestTheBlock(_Machine):

    def test_every_offset_line_says_unknown_and_the_stamp_is_a_line_of_its_own(self):
        for msg in WRITERS:
            with self.subTest(**msg):
                n = len(self._mdi_lines())
                self.assertTrue(self._send(msg)["ok"])
                lines = self._mdi_lines()[n:]
                g10 = [x for x in lines if x.startswith("G10")]
                self.assertEqual(len(g10), 9 if msg.get("target") == "all" else 1)
                self.assertTrue(g10[0].endswith(UNKNOWN), g10[0])
                self.assertTrue(all(re.search(r"#\d+=1\.0+ #\d+=-1\.0+$", x) for x in g10), g10)

    def test_a_rotation_or_a_rotary_letter_alone_leaves_the_record(self):
        self.assertReturnsTo(30.0)
        for msg in ({"cmd": "set_wcs", "target": "G54", "r": 5.0}, {"cmd": "set_wcs", "target": "G54", "a": 2.0},
                    {"cmd": "touchoff", "axes": {"A": 0.0}}):
            with self.subTest(**msg):
                n = len(self._mdi_lines())
                self.assertTrue(self._send(msg)["ok"])
                lines = self._mdi_lines()[n:]
                self.assertEqual((len(lines), "#" in lines[0]), (1, False))
                self.assertReturnsTo(30.0)

    def test_the_whole_line_is_measured_before_the_mode_switch(self):
        """The words behind the G10 count (the interpreter's own limit)."""
        seen = []
        real = gateway.mdi_line_refusal

        def judge(line):
            seen.append(line)
            return real(line) or "too long"
        with mock.patch.object(gateway, "mdi_line_refusal", judge):
            for msg in WRITERS[2:]:
                self.assertIn("too long", self._send(msg)["error"])
        self.assertTrue(all("=-1.000000" in x for x in seen), seen)

    def test_no_a_axis_nothing_of_it(self):
        current().stat.axis_mask = 0b111
        current().stat.joints = 3
        with mock.patch.object(gw_zeros, "_wcs_records_read", side_effect=AssertionError("nothing to read")):
            for msg in WRITERS:
                r = self._send(msg)
                self.assertTrue(r["ok"], r)
                self.assertNotIn("record", r)
            self.assertFalse(any("#" in x for x in self._mdi_lines()))
            self.assertTrue(self.zero()[0]["ok"])
        self.assertIsNone(gw_state._status_runtime._get_prov_open())


class TestTheOldAngleDoesNotComeBack(_Machine):

    def test_unknown_until_it_is_read_and_then_the_stamp_counts(self):
        self.assertEqual(self.shown(), (None, True), "the file at the start is no word on the interpreter")
        self.assertReturnsTo(30.0)
        self.assertEqual(self.shown(), (30.0, False))

    def test_what_somebody_else_wrote_meanwhile_is_what_counts(self):
        """Fable F1: a program's or a typed line's record over the same
        X/Y/Z. The gateway sees no such write: whoever needs the angle, or
        keeps axes of the row, reads it now."""
        self.assertReturnsTo(30.0)
        twp_prov["write_record"](self.params, 1, (0.0, 0.0, 0.0))
        self.assertReturnsTo(0.0)
        for needs in (None, {"cmd": "set_wcs", "target": "G54", "x": 0.0}, {"cmd": "touchoff", "axes": {"X": 0.0}}):
            with self.subTest(needs=needs):
                self.assertNotIn("record", self._send(CLEAR))
                self.assertReturnsTo(0.0)
                twp_prov["write_unknown"](self.params, 1)
                if needs:
                    self.assertEqual(self._send(needs)["record"], "G54: record not confirmed")
                self.assertUnknown()

    def test_the_toolsetters_read_shows_the_records_too(self):
        """The page need not say "not known" until the first → Zero."""
        _run(gw_preview._ts_read_back("x.ngc", None, gw_link.link()))
        self.assertEqual(self.shown(), (30.0, False))
        twp_prov["write_unknown"](self.params, 1)
        _run(gw_preview._ts_read_back("x.ngc", None, gw_link.link()))
        self.assertEqual(self.shown(), (None, True))

    def test_a_clear_that_went_through_returns_to_the_new_angle(self):
        self.table(42.0)
        r = self._send(CLEAR)
        self.assertTrue(r["ok"], r)
        self.assertNotIn("record", r)
        self.assertReturnsTo(42.0)
        self.gateway_starts()
        self.assertReturnsTo(42.0)

    def test_the_same_xyz_whose_stamp_line_fails(self):
        """MT683-06 as Codex built it: (0,0,0) at A30, cleared at A0, the
        stamp line fails."""
        self.refused = lambda line: line.startswith(STAMP)
        self.assertEqual(self._send(CLEAR).get("record"), "G54: record not confirmed")
        self.assertUnknown()
        self.gateway_starts()
        self.assertUnknown()
        self.linuxcnc_ends_and_starts()
        self.gateway_starts()
        self.assertUnknown()

    def test_a_file_from_before_the_change_that_agrees_with_itself(self):
        """The gateway ends right after its line, nothing was saved: offset
        and stamp in the file are both of A30, the interpreter knows better."""
        lines = len(self._mdi_lines())
        self._cancelled(CLEAR, ("_cmd_blocking", _held("G10", True)))
        self.assertEqual(len(self._mdi_lines()), lines + 1)
        self.gateway_starts()
        self.assertEqual(self.shown(), (None, True))
        with open(self.var) as f:
            self.assertIn(f"{P1['a']}\t30.000000\n", f.read())
        self.assertUnknown()

    def test_a_g10_that_fails_while_executing(self):
        """The old offset, and "unknown" beside it: the strict side."""
        self.fails = lambda line: line.startswith("G10")
        for msg in WRITERS:
            with self.subTest(**msg):
                self.stamp(1, AT30)
                self.params.update({5221: 0.0, 5222: 0.0, 5223: 0.0})
                self.gateway_starts()
                r = self._send(msg)
                self.assertFalse(r["ok"], r)
                self.assertIn("G54: record not confirmed", r["record"])
                self.assertUnknown()

    def test_no_fresh_file_no_record(self):
        def failed():
            self.cmd.calls.append(("task_plan_synch", (), {}))
            self._save()                 # whatever wrote it: no answer of this synch's
            self.rc = linuxcnc.RCS_ERROR
            return 0

        def in_place():
            self.cmd.calls.append(("task_plan_synch", (), {}))
            with open(self.var, "r+") as f:
                f.write(f.read())
            self.rc = linuxcnc.RCS_DONE
            return 0
        for synch in (failed, in_place):
            with self.subTest(synch.__name__), mock.patch.object(self.cmd, "task_plan_synch", synch):
                self.assertUnknown(why=gateway.WCS_RECORD_UNREAD)
        self.assertReturnsTo(30.0)
        with mock.patch.object(self.cmd, "task_plan_synch", failed):
            self.assertUnknown(why=gateway.WCS_RECORD_UNREAD)    # nor what was read before

    def test_the_page_keeps_what_it_showed_while_it_is_read(self):
        self.assertReturnsTo(30.0)
        real, seen = self.cmd.task_plan_synch, []
        with mock.patch.object(self.cmd, "task_plan_synch", lambda: seen.append(self.shown()) or real()):
            self.assertReturnsTo(30.0)
        self.assertEqual(seen, [(30.0, False)])

    def test_on_in_auto_the_switch_comes_before_the_synch(self):
        """LinuxCNC takes no synch ON in AUTO, where a loaded program leaves it."""
        st = current().stat
        st.task_mode = linuxcnc.MODE_AUTO
        r = self._send({"cmd": "go_to_zero"}, task_mode=linuxcnc.MODE_AUTO)
        self.assertTrue(r["ok"], r)
        names = self._names()
        self.assertLess(names.index("mode"), names.index("task_plan_synch"))

    def test_the_fixture_or_the_frame_changes_while_it_is_read(self):
        """Codex R767 MT-I241: G55's record was read once, G54's just now. The
        button was pressed for G54 in the Machine frame."""
        st, real = current().stat, self.cmd.task_plan_synch
        self._switchable(twp=True)
        self.reader.snapshot(kins_type=0, z_eoffset_enable=False, z_eoffset=0.0)
        self.stamp(2, dict(AT30, a=42.0))
        st.g5x_index = 2
        self._show()
        self.assertReturnsTo(42.0)
        twp_prov["write_unknown"](self.params, 2)

        def fixture():
            st.g5x_index = 2
            self._show()

        def frame():
            self.reader.snapshot(kins_type=2, twp_defined=True, twp_active=True, z_eoffset_enable=False, z_eoffset=0.0)
        for change in (fixture, frame):
            with self.subTest(change.__name__):
                st.g5x_index = 1
                self._show()
                self.reader.snapshot(kins_type=0, z_eoffset_enable=False, z_eoffset=0.0)
                with mock.patch.object(self.cmd, "task_plan_synch", lambda c=change: c() or real()):
                    r, lines = self.zero()
                self.assertEqual((r, lines), ({"ok": False, "error": gateway._ZERO_BASIS_CHANGED}, []))

    def test_the_fixture_changes_before_the_switch(self):
        st, real = current().stat, gw_lane.set_mode
        st.task_mode = linuxcnc.MODE_AUTO

        async def switch(*a, **k):
            st.g5x_index = 2
            self._show()
            return await real(*a, **k)
        with mock.patch.object(gw_lane, "set_mode", switch):
            r = self._send({"cmd": "go_to_zero"}, task_mode=linuxcnc.MODE_AUTO)
        self.assertEqual(r, {"ok": False, "error": gateway._ZERO_BASIS_CHANGED})
        self.assertNotIn("mode", self._names())

    def test_another_link_forgets_what_was_read(self):
        self.assertReturnsTo(30.0)
        conn = current()
        link_fixture.publish(conn.stat, conn.cmd, link_fixture.source(conn.err))
        with gw_link._link_lock:
            gw_link._link_changed()
        self.assertEqual(self.shown(), (None, True))

    def test_a_link_replaced_while_it_is_read_adopts_nothing(self):
        real, done = gw_params._synch_interp_params, []

        async def synch():
            r = await real()
            if not done:
                done.append(1)
                conn = current()
                link_fixture.publish(conn.stat, conn.cmd, link_fixture.source(conn.err))
            return r
        with mock.patch.object(gw_params, "_synch_interp_params", synch):
            r, lines = self.zero()
        self.assertFalse(r["ok"], r)
        self.assertEqual((lines, gw_facts._session.prov), ([], {}))
        self.assertReturnsTo(30.0)

    def test_a_stop_comes_in_while_the_file_is_read(self):
        for nth in (1, 2):                  # before the synch, and after it
            with self.subTest(nth=nth):
                self.gateway_starts()
                self._stopped_at_read(nth)

    def _stopped_at_read(self, nth):
        """MT-I239: an Abort waits for no disk, and what it preempts
        (_preempt_inflight cancels the handler) sends nothing more."""
        async def go():
            loop, reached, release = asyncio.get_running_loop(), asyncio.Event(), threading.Event()
            real, reads = gw_zeros.read_var_snapshot, []

            def slow(path, keys):
                reads.append(1)
                if len(reads) == nth:
                    loop.call_soon_threadsafe(reached.set)
                    release.wait(5)
                return real(path, keys)
            with mock.patch.object(gw_zeros, "read_var_snapshot", slow):
                gw_state._shared_status = _payload(g5x_index=1, kins_type=0)
                task = asyncio.create_task(gateway.handle_command({"cmd": "go_to_zero"}, True))
                try:
                    await asyncio.wait_for(reached.wait(), 5)
                    task.cancel()
                    stop = await asyncio.wait_for(gateway.handle_command({"cmd": "abort"}, False), 2)
                finally:
                    release.set()
                return stop, (await asyncio.gather(task, return_exceptions=True))[0]
        stop, r = _run(go())
        self.assertTrue(stop["ok"], stop)
        self.assertIsInstance(r, asyncio.CancelledError)
        self.assertFalse(any(x.startswith("O<") for x in self._mdi_lines()))
        self.assertEqual(self.shown(), (None, True))


class TestWhatWasNotWritten(_Machine):

    def test_a_write_refused_at_its_last_moment_leaves_the_record_as_it_was(self):
        self.assertReturnsTo(30.0)
        for msg in WRITERS:
            with self.subTest(**msg), _refusing("G10"):
                self.assertEqual(self._send(msg), {"ok": False, "error": "closed meanwhile"})
                self.assertEqual(self.shown(), (30.0, False))

    def test_a_cancel_before_the_line_leaves_the_record_as_it_was(self):
        self.assertReturnsTo(30.0)
        for msg in WRITERS:
            with self.subTest(**msg):
                self.assertEqual(self._cancelled(msg, ("_cmd_blocking", _held("G10", False))), [])
                self.assertEqual(self.shown(), (30.0, False))

    def test_a_cancel_after_the_line_leaves_that_row_unknown(self):
        """Clear All: G54's line is out, the eight behind it never go."""
        for msg in WRITERS:
            with self.subTest(**msg):
                self.assertNotIn("record", self._send(CLEAR))
                self.assertEqual(len(self._cancelled(msg, ("_cmd_blocking", _held("G10", True)))), 1)
                self.assertUnknown()

    def test_a_cancel_at_the_stamp_line_is_read_from_the_interpreter(self):
        """MT-I235: the angle is not lost, and never 0."""
        self.table(42.0)
        self._cancelled(CLEAR, ("_cmd_blocking", _held(STAMP, True)))
        self.assertEqual(self.shown(), (None, True))
        self.assertReturnsTo(42.0)
        self._cancelled(CLEAR, ("_cmd_blocking", _held(STAMP, False)))
        self.assertUnknown()

    def test_a_clear_of_all_that_stops_half_way(self):
        """G54 cleared and stamped, G55 failed: unknown, the rest untouched."""
        self.refused = lambda line: line.startswith("G10 L2 P2")
        self.gateway_starts()
        r = self._send({"cmd": "clear_wcs", "target": "all"})
        self.assertFalse(r["ok"], r)
        self.assertEqual(r["record"], "G55: record not confirmed")
        self.assertReturnsTo(0.0)


class TestPartialTouchOffs(_Machine):

    def _open_row(self):
        self.refused = lambda line: line.startswith(STAMP)
        self._send(CLEAR)
        self.refused = lambda line: False

    def test_the_file_is_read_before_a_partial_one_alone(self):
        self._reads((lambda: self._send(Z_ALONE), ["synch", "G10 "]), (lambda: self._send(FULL), ["G10 "]))

    def test_a_partial_one_does_not_end_an_open_row(self):
        self._open_row()
        r = self._send(Z_ALONE)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["record"], "G54: record not confirmed")
        self.assertUnknown()
        r = self._send(FULL)
        self.assertNotIn("record", r)
        self.assertReturnsTo(0.0)

    def test_the_way_out_the_refusal_names(self):
        """Clear, then one letter after the other at one angle: known."""
        self._open_row()
        self.table(20.0)
        self.assertNotIn("record", self._send(CLEAR))
        for axes in ({"X": 0.0}, {"Y": 0.0}, {"Z": 1.0}):
            r = self._send({"cmd": "touchoff", "axes": axes})
            self.assertTrue(r["ok"], r)
            self.assertNotIn("record", r)
        self.assertReturnsTo(20.0)

    def test_the_first_one_of_a_session_reads_the_row_before_it_writes(self):
        """At the row's own angle it keeps the record, at another it does not."""
        for a, record in ((30.0, None), (0.0, "G54: record not confirmed")):
            with self.subTest(a=a):
                self.stamp(1, AT30)
                self.params.update({5221: 0.0, 5222: 0.0, 5223: 0.0})
                self.gateway_starts()
                self.table(a)
                r = self._send(Z_ALONE)
                self.assertEqual((r["ok"], r.get("record")), (True, record))
                n = self._names()
                self.assertIn("task_plan_synch", n[:len(n) - n[::-1].index("mdi") - 1])

    def test_a_typed_letter_reads_the_row_too(self):
        """A typed value is of A0: over a row of A0 the record holds."""
        for a, record in ((0.0, None), (30.0, "G54: record not confirmed")):
            with self.subTest(a=a):
                self.stamp(1, {**AT30, "a": a})
                self.params.update({5221: 0.0, 5222: 0.0, 5223: 0.0})
                self.gateway_starts()
                r = self._send({"cmd": "set_wcs", "target": "G54", "x": 1.0})
                self.assertEqual((r["ok"], r.get("record")), (True, record))

    def test_a_row_that_cannot_be_read_is_not_a_row_never_recorded(self):
        """MT-I236: no synch, an unreadable file, a number that is none: Z
        alone at A0 makes no A0 of the X and Y of A30."""
        def no_synch():
            return mock.patch.object(gw_params, "_synch_interp_params", mock.AsyncMock(return_value=(None, "auto")))

        def no_file():
            return mock.patch.object(gw_zeros, "read_var_snapshot", side_effect=OSError("momentarily unreadable"))
        for how in (no_synch, no_file):
            with self.subTest(how.__name__):
                self.stamp(1, AT30)
                self.params.update({5221: 0.0, 5222: 0.0, 5223: 0.0})
                self.gateway_starts()
                with how():
                    r = self._send(Z_ALONE)
                self.assertEqual((r["ok"], r["record"]), (True, "G54: record not confirmed"), r)
                self.assertUnknown()

    def test_mixed_angles_are_unknown_until_a_full_touch_off(self):
        r = self._send(Z_ALONE)      # A30 before, A0 now
        self.assertEqual(r["provenance"]["action"], "unknown")
        self.assertUnknown()
        self.gateway_starts()
        self.assertUnknown()
        self.assertNotIn("record", self._send(FULL))
        self.assertReturnsTo(0.0)

    def test_a_row_never_recorded_keeps_the_rule_of_a0(self):
        self.params[P1["stamped"]] = 0.0
        self._save()
        self.gateway_starts()
        self.assertReturnsTo(0.0)
        self.assertEqual(self.shown(), (None, False))
        r = self._send(Z_ALONE)
        self.assertNotIn("record", r)
        self.assertReturnsTo(0.0)

    def test_a_row_never_recorded_touched_off_tilted_in_part(self):
        self.params[P1["stamped"]] = 0.0
        self.table(30.0)
        self.gateway_starts()
        self.assertEqual(self._send(Z_ALONE)["record"], "G54: record not confirmed")
        self.assertUnknown()


class TestAForeignG10(_Machine):
    """A program or a probing routine writes G54 itself: its stamp is of
    another offset (Codex R766, Q766-3)."""

    def _foreign(self, z):
        """The gateway's own copy of the offsets follows later, or (a fixture
        that is not active) never."""
        self.params[5223] = z
        self._show()

    def test_zero_is_refused_until_the_next_full_touch_off(self):
        self.assertReturnsTo(30.0)
        self._foreign(7.0)
        self.assertUnknown(why=WCS_RECORD_REFUTED)
        self.gateway_starts()
        self.assertUnknown(why=WCS_RECORD_REFUTED)
        self._send(FULL)
        self.assertReturnsTo(0.0)

    def test_a_partial_touch_off_makes_no_record_of_it(self):
        self._foreign(7.0)
        self.table(30.0)
        self.assertEqual(self._send({"cmd": "touchoff", "axes": {"X": 0.0}})["record"], "G54: record not confirmed")
        self.assertUnknown()

    def test_the_controllers_status_still_shows_the_old_offset(self):
        """Codex R767 MT-I242: the file is what the interpreter holds; a status
        that agrees with the stamp does not lift what the file refutes."""
        self.params[5223] = 7.0
        self.assertEqual(current().stat.g5x_offset[2], 0.0)
        self.assertUnknown(why=WCS_RECORD_REFUTED)
        self.assertEqual(gw_state._status_runtime.wcs_cache[0]["z"], 0.0)

    def test_the_offset_changes_after_the_file_was_saved(self):
        """The live offset is compared besides, up to the write."""
        real = self.cmd.task_plan_synch

        def synch():
            r = real()
            self._foreign(7.0)
            return r
        with mock.patch.object(self.cmd, "task_plan_synch", synch):
            r, lines = self.zero()
        self.assertEqual((r, lines), ({"ok": False, "error": WCS_RECORD_REFUTED}, []))

    def test_the_page_drops_an_angle_its_offset_no_longer_has(self):
        self.assertReturnsTo(30.0)
        self.assertEqual(self.shown(), (30.0, False))
        gw_state._status_runtime.wcs_cache[0]["z"] = 7.0                 # the status saw the change
        self.assertEqual(self.shown(), (None, True))

    def test_a_partial_one_does_not_confirm_the_foreign_axis(self):
        """MT-I242: it went by the gateway's own copy, which was behind."""
        typed = {"cmd": "set_wcs", "target": "G54", "z": 1.0}
        for msg, a in ((Z_ALONE, 30.0), (typed, 0.0)):
            for behind in (True, False):
                with self.subTest(msg["cmd"], behind=behind):
                    self.params.update({5221: 0.0, 5223: 0.0})
                    self.stamp(1, dict(AT30, a=a))
                    self.table(a)
                    self._show()
                    self._save()
                    self.gateway_starts()
                    self.params[5221] = 7.0
                    if not behind:
                        gw_state._status_runtime.wcs_cache[0]["x"] = 7.0
                    self._show()
                    self.assertEqual(self._send(msg)["record"], "G54: record not confirmed")
                    self.assertEqual((self.params[5221], self.params[P1["kins"]]), (7.0, -1.0))
                    self.assertUnknown()

    def test_an_axis_left_standing_changes_after_the_read(self):
        """Codex R768 MT-I246: read as X0, written by somebody else, kept by
        our Z. The new stamp would have covered it for good."""
        real = self.cmd.mdi
        for row, msg, a in ((1, Z_ALONE, 30.0), (1, {"cmd": "set_wcs", "target": "G54", "z": 1.0}, 0.0),
                            (2, {"cmd": "set_wcs", "target": "G55", "z": 1.0}, 0.0)):
            for changed in (0.0, 7.0):
                with self.subTest(msg["cmd"], row=row, changed=changed):
                    base = 5221 + 20 * (row - 1)
                    self.params.update({base: 0.0, base + 2: 0.0})
                    self.stamp(row, dict(AT30, a=a))
                    self.table(a)
                    current().stat.g5x_index = 1
                    self._show()

                    def mdi(line, base=base, x=changed):
                        if line.startswith("G10"):
                            self.params[base] = x
                        return real(line)
                    with mock.patch.object(self.cmd, "mdi", mdi):
                        r = self._send(msg)
                    self.assertTrue(r["ok"], r)
                    self.assertEqual("record" in r, bool(changed))
                    current().stat.g5x_index = row
                    self._show()
                    if changed:
                        self.assertUnknown(row)
                    else:
                        self.assertReturnsTo(a)

    def test_a_change_the_file_hardly_shows(self):
        """Codex R769: the read stamp is the file's, six decimals. Where the
        remap's own rule says "another offset", the gateway must not confirm;
        M535 leaves a stamp of -4e-7 beside an X0."""
        typed = {"cmd": "set_wcs", "z": 1.0}
        real = self.cmd.mdi
        for msg, row, stamped, new in (({**typed, "target": "G54"}, 1, 0.0, 1.4e-6), ({**typed, "target": "G55"}, 2, 0.0, 1.4e-6),
                                       (Z_ALONE, 1, -4e-7, 8e-7), (Z_ALONE, 1, -4e-7, 0.0),
                                       ({**typed, "target": "G55"}, 2, 0.0, 0.0)):
            with self.subTest(msg["cmd"], row=row, stamped=stamped, new=new):
                base, held = 5221 + 20 * (row - 1), []
                self.params.update({base: float("%f" % stamped), base + 2: 0.0})
                twp_prov["write_unknown"](self.params, row)
                twp_prov["write_record"](self.params, row, [stamped, 0.0, 0.0])
                current().stat.g5x_index = 1
                self._show()

                def mdi(line, base=base, row=row, new=new, held=held):
                    if line.startswith("G10"):
                        self.params[base] = new
                        self._show()
                        held.append(twp_prov["record_holds"](self.params, row, [self.params[base + i] for i in range(3)]))
                    return real(line)
                with mock.patch.object(self.cmd, "mdi", mdi):
                    r = self._send(msg)
                self.assertTrue(r["ok"], r)
                self.assertEqual((held, "record" in r), ([new == 0.0], new != 0.0))
                current().stat.g5x_index = row
                self._show()
                if new:
                    self.assertUnknown(row)
                else:
                    self.assertReturnsTo(0.0)

    def test_a_clear_does_not_stamp_what_somebody_wrote_since(self):
        real = gw_zeros._wcs_read_back

        async def back(*a, **k):
            self._foreign(7.0)
            return await real(*a, **k)
        with mock.patch.object(gw_zeros, "_wcs_read_back", back):
            self._send(CLEAR)
        self.assertUnknown(why=WCS_RECORD_REFUTED)

    def test_a_fixture_that_is_not_active(self):
        self.stamp(2, dict(AT30, a=0.0))
        self.params[5241] = 7.0
        self.assertEqual(self._send({"cmd": "set_wcs", "target": "G55", "z": 1.0})["record"], "G55: record not confirmed")
        current().stat.g5x_index = 2
        self._show()
        self.assertUnknown(2)

    def test_an_offset_that_cannot_be_read_confirms_nothing(self):
        self.assertReturnsTo(30.0)
        with mock.patch.object(gw_link, "safe_get", lambda *_a: None):
            self.assertEqual(gw_zeros._wcs_record_why(1), WCS_RECORD_UNKNOWN)

    def test_what_a_program_recorded_itself_is_read(self):
        """M535 in a program: another offset, and its own record."""
        self.assertReturnsTo(30.0)
        self.m535(7)
        self._show()
        self.assertReturnsTo(0.0)

    def test_a_row_never_recorded_has_nothing_to_refute(self):
        self.params[P1["stamped"]] = 0.0
        self.gateway_starts()
        self.assertReturnsTo(0.0)
        self._foreign(7.0)
        self.assertReturnsTo(0.0)


class TestTheRowsInTheFile(_Machine):

    def test_k225_deliberate_read_distinguishes_absent_and_damaged_record_rows(self):
        for missing, known in [(tuple(P1), True), (('kins',), False)]:
            with self.subTest(missing=missing):
                self.stamp(1, AT30)
                self.lose(*missing)
                self.linuxcnc_ends_and_starts()
                self.gateway_starts()
                current().stat.task_mode = linuxcnc.MODE_MANUAL
                seen = []
                original_mdi = self.cmd.mdi
                def mdi(line):
                    self.assertEqual(current().stat.task_mode, linuxcnc.MODE_MDI)
                    return original_mdi(line)
                async def full(*args, **kwargs):
                    with open(self.var) as source:
                        saved = dict(line.split()[:2] for line in source if len(line.split()) >= 2)
                    self.assertTrue(all(str(n) in saved for n in P1.values()))
                    seen.append(gw_zeros._wcs_angle_shown(1))
                    return True, None
                with mock.patch.object(self.cmd, 'mdi', mdi), mock.patch.object(gw_zeros, '_coord_read', full):
                    answer = self._send({'cmd': 'coord_read'}, task_mode=linuxcnc.MODE_MANUAL)
                self.assertTrue(answer['ok'], answer)
                self.assertEqual(seen, [known])
                if not known:
                    self.assertIn('G54', answer['record'])
                    self.assertEqual(self.params[P1['kins']], -1.)

    def test_one_missing_row_does_not_bring_the_old_angle_back(self):
        """Codex R766 MT766-01: without #5232 the "unknown" is not saved, and
        the gap reads 0 — A30 valid — after the next start."""
        for lost in (("kins",), ("stamped",), ("a", "x")):
            with self.subTest(lost=lost):
                self.stamp(1, AT30)
                self.params.update({5221: 0.0, 5222: 0.0, 5223: 0.0})
                self.lose(*lost)
                self.linuxcnc_ends_and_starts()
                self.gateway_starts()
                self.assertNotIn(self.var, gw_facts._session.prov_rows_ensured, "a command heals it, no background task")
                self.assertUnknown()
                self.assertIn(self.var, gw_facts._session.prov_rows_ensured)
                self.linuxcnc_ends_and_starts()
                self.gateway_starts()
                self.assertUnknown()
                self.assertNotIn("record", self._send(FULL))
                self.assertReturnsTo(0.0)

    def test_another_controller_read_the_file_anew(self):
        """Codex R767 MT-I243: the gateway runs on, LinuxCNC read a file that
        lost a row meanwhile."""
        self.assertReturnsTo(30.0)
        self.lose("kins")
        self.linuxcnc_ends_and_starts()
        conn = current()
        link_fixture.publish(conn.stat, conn.cmd, link_fixture.source(conn.err))
        with gw_link._link_lock:
            gw_link._link_changed()
        self.assertNotIn(self.var, gw_facts._session.prov_rows_ensured)
        _run(gw_zeros._ensure_prov_var_rows())            # the connect's own look heals nothing
        self.refused = lambda line: line.startswith(STAMP)
        self._send(CLEAR)
        self.linuxcnc_ends_and_starts()
        self.assertEqual(twp_prov["read_record"](self.params, 1, (0.0, 0.0, 0.0))[2], "unknown")

    def test_a_link_replaced_while_the_rows_are_checked(self):
        gw_facts._session.prov_rows_ensured.clear()
        real = gw_zeros.read_var_snapshot

        def read(path, keys):
            conn = current()
            link_fixture.publish(conn.stat, conn.cmd, link_fixture.source(conn.err))
            return real(path, keys)
        with mock.patch.object(gw_zeros, "read_var_snapshot", read):
            _run(gw_zeros._ensure_prov_var_rows())
        self.assertNotIn(self.var, gw_facts._session.prov_rows_ensured)

    def test_it_is_healed_before_the_first_write(self):
        for msg in WRITERS:
            with self.subTest(**msg):
                self.lose("kins")
                self.gateway_starts()
                n = len(self._mdi_lines())
                self.assertTrue(self._send(msg)["ok"])
                self.assertEqual(self._mdi_lines()[n], UNKNOWN.strip())
                with open(self.var) as f:
                    row = f"\n{P1['kins']}\t"
                    # without a synch since: as the healing itself left it
                    self.assertIn(row + "-1.0" if msg is FULL else row, f.read())

    def test_a_fixture_without_any_row_was_never_recorded(self):
        self.params[P1["stamped"]] = self.params[P1["a"]] = 0.0
        self.lose(*P1)
        self.gateway_starts()
        self.assertIn(self.var, gw_facts._session.prov_rows_ensured)
        self.assertReturnsTo(0.0)
        self.assertNotIn("record", self._send(FULL))

    def test_without_the_rows_nothing_goes_out(self):
        def no_path():
            return mock.patch.object(gw_state, "_resolve_var_file_path", lambda: None)

        def read_only():
            return mock.patch.object(gw_params, "_write_var_file_updates", side_effect=PermissionError("read only"))

        def no_heal():
            self.refused = lambda line: line == UNKNOWN.strip()
            return contextlib.nullcontext()
        for how in (no_path, read_only, no_heal):
            self.lose("kins")
            with how():
                for msg in (*WRITERS, {"cmd": "go_to_zero"}):
                    with self.subTest(how.__name__, **msg):
                        self.gateway_starts()
                        n = len(self._mdi_lines())
                        self.assertEqual(self._send(msg), {"ok": False, "error": gw_zeros.WCS_RECORD_NO_ROWS})
                        self.assertFalse([x for x in self._mdi_lines()[n:] if x != UNKNOWN.strip()])


class TestPlane(_Machine):
    """M535 writes G54 and its record itself; the helper's pins show the
    datum later, or never."""

    follows = True          # the helper publishes the datum and advances its sequence

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(gw_zeros, '_coord_read_safe', return_value=(True, None)))
        self.enterContext(mock.patch.object(gw_coords, 'coordinate_basis_reason', return_value=None))
        self._switchable(twp=True)
        self.pins = {"kins_type": 2, "twp_defined": True, "twp_active": True, "z_eoffset_enable": False,
                     "twp_pose_a": 0.0, "twp_pose_b": 0.0, "twp_pose_c": 0.0,
                     "twp_ox": 0.0, "twp_oy": 0.0, "twp_oz": 0.0, "twp_datum_seq": 1.0}
        p = mock.patch.object(gateway, "_settle_datum_after_m535",
                              lambda *a, real=gateway._settle_datum_after_m535, **k: real(*a, **{**k, "timeout_s": 0.1}))
        p.start()
        self.addCleanup(p.stop)

    def m535(self, mask):
        super().m535(mask)
        if self.follows and hasattr(self, "pins"):
            self.pins.update(twp_ox=self.params[5221], twp_oy=self.params[5222],
                             twp_oz=self.params[5223], twp_datum_seq=self.pins["twp_datum_seq"] + 1)
            self.reader.snapshot(**self.pins)

    def _machine_frame(self):
        current().stat.g5x_index = 1
        self.reader.snapshot(kins_type=0, z_eoffset_enable=False)
        self._show()

    def _touch_off(self, send=None, **axes):
        current().stat.task_mode, current().stat.g5x_index = linuxcnc.MODE_MDI, 6
        self.reader.snapshot(**self.pins)
        r = (send or self._send)({"cmd": "touchoff", "axes": axes or {"X": 0.0, "Y": 0.0, "Z": 0.0},
                                  "expect": {"kins_type": 2, "g5x_index": 6}},
                                 kins_type=2, g5x_index=6, task_mode=linuxcnc.MODE_MDI, twp_active=True, twp_defined=True)
        self._machine_frame()
        return r

    def test_the_remaps_own_record(self):
        r = self._touch_off()
        self.assertTrue(r["ok"], r)
        self.assertNotIn("record", r)
        self.assertEqual(gw_facts._session.prov[1], {"kins": 0.0, "a": 0.0, "x": 4.0, "y": 5.0, "z": 6.0})
        self.assertEqual([gw_state._status_runtime.wcs_cache[0][k] for k in "xyz"], [4.0, 5.0, 6.0])
        self.assertReturnsTo(0.0)

    def test_a_datum_that_never_settles_is_no_word_on_the_record(self):
        """The timeout takes the OLD datum over for the display; the record is
        read when it is needed."""
        self.follows = False
        r = self._touch_off()
        self.assertEqual((r["ok"], r["record"]), (True, "G54: record not confirmed"))
        self.assertReturnsTo(0.0)

    def test_a_partial_one_does_not_end_an_open_row(self):
        self.assertEqual(self._send(Z_ALONE)["record"], "G54: record not confirmed")
        r = self._touch_off(Z=0.0)
        self.assertEqual((r["ok"], r["record"]), (True, "G54: record not confirmed"))
        self.assertUnknown()
        self.gateway_starts()
        self.assertUnknown()
        self.assertNotIn("record", self._touch_off())
        self.assertReturnsTo(0.0)

    def test_a_partial_one_on_a_known_row(self):
        self.assertNotIn("record", self._touch_off(Z=0.0))
        self.assertReturnsTo(0.0)

    def test_a_partial_one_on_a_row_somebody_else_changed(self):
        """A program's own G10: its angle is nobody's to say, the letters it
        set stay in the row."""
        self.assertReturnsTo(30.0)
        self.params[5221] = 7.0
        self._show()
        self.assertEqual(self._touch_off(Z=0.0)["record"], "G54: record not confirmed")
        self.assertUnknown()

    def test_the_gateway_confirms_only_where_the_remap_does(self):
        """Codex R767 MT-I244: the remap compares full numbers, the gateway
        what the file holds of them (six decimals)."""
        both = []
        for x in (0.0, 4e-7, 6e-7, 9.9e-7, 1.01e-6, 1.4e-6, 2e-6, -6e-7, -2e-6):
            with self.subTest(x=x):
                self.params.update({5221: x, 5222: 0.0, 5223: 0.0})
                self.stamp(1, dict(AT30, a=0.0))
                self._show()
                r = self._touch_off(Z=0.0)
                remap, shown = self.params[P1["kins"]] == 0.0, self.shown() == (0.0, False)
                self.assertTrue(r["ok"], r)
                self.assertEqual((shown, "record" not in r), (remap, remap))
                both.append(shown)
        self.assertEqual(both, [True] * 4 + [False] * 3 + [True, False])

    def test_a_partial_one_on_a_row_somebody_else_left_unknown(self):
        """Fable F1: known when the gateway last read it. The remap leaves it
        unknown, and so does the gateway."""
        self.assertReturnsTo(30.0)
        twp_prov["write_unknown"](self.params, 1)
        self.assertEqual(self._touch_off(Z=0.0)["record"], "G54: record not confirmed")
        self.assertUnknown()

    def test_a_partial_one_whose_record_cannot_be_read(self):
        """The remap recorded it, the gateway does not know and says so."""
        self.synchs = False
        r = self._touch_off(Z=0.0)
        self.assertEqual((r["ok"], r["record"], self.shown()), (True, "G54: record not confirmed", (None, True)))
        self.assertUnknown(why=gateway.WCS_RECORD_UNREAD)
        self.synchs = True
        self.assertReturnsTo(0.0)

    def test_the_read_after_a_partial_one_is_refused(self):
        with mock.patch.object(gw_params, "_synch_interp_params", side_effect=gw_state._WriteRefused("closed")):
            r = self._touch_off(Z=0.0)
        self.assertEqual((r["ok"], r["record"], self.shown()), (True, "G54: record not confirmed", (None, True)))

    def test_somebody_writes_before_or_after_a_partial_one(self):
        """Codex R768 MT-I247: the remap refused the record; its sequence went
        on all the same."""
        real, self.at = self.m535, None

        def m535(mask):
            if self.at == "before":
                self.params[5221] = 7.0
            real(mask)
            if self.at == "after":
                self.params[5221] = 8.0
        self.m535 = m535
        for self.at in ("before", "after"):
            with self.subTest(self.at):
                self.params.update({5221: 0.0, 5222: 0.0, 5223: 0.0})
                self.stamp(1, dict(AT30, a=0.0))
                self._show()
                r = self._touch_off(Z=0.0)
                self.assertEqual((r["ok"], r["record"], self.shown()), (True, "G54: record not confirmed", (None, True)))
                self.assertEqual(self.params[5232], -1.0 if self.at == "before" else 0.0)
                self.assertFalse(self.zero()[0]["ok"])

    def test_the_file_is_read_after_a_partial_one_alone(self):
        self._reads((lambda: self._touch_off(Z=0.0), ["o<tw", "synch"]), (self._touch_off, ["o<tw"]))

    def test_a_whole_one_refused_on_an_open_row_leaves_it_open(self):
        """MT-I237: the interpreter refuses the line and changes nothing."""
        self._send(Z_ALONE)
        self._touch_off(Z=0.0)
        self.refused = lambda line: line.startswith("o<twp")
        self.assertFalse(self._touch_off()["ok"])
        self.assertUnknown()

    def test_a_remap_that_stops_after_its_first_step(self):
        self.m535 = lambda _mask: twp_prov["write_unknown"](self.params, 1)
        self.assertEqual(self._touch_off()["record"], "G54: record not confirmed")
        self.assertUnknown()

    def test_a_remap_never_sent_leaves_the_record_as_it_was(self):
        self.assertReturnsTo(30.0)
        with _refusing("o<twp"):
            self.assertEqual(self._touch_off(), {"ok": False, "error": "closed meanwhile"})
        self.assertReturnsTo(30.0)

    def _capture(self, send=None):
        """The controller takes each step; the helper follows it."""
        self.pins.update(kins_type=0, twp_defined=False, twp_active=False)
        real = self.cmd.mdi

        def mdi(line):
            r = real(line)
            if line.startswith("G68.3"):
                self.pins.update(twp_defined=True)
            elif line.startswith("M530"):
                self.pins.update(kins_type=2, twp_active=True)
                current().stat.g5x_index = 6
            self.reader.snapshot(**self.pins)
            return r
        self.cmd.mdi = mdi
        self.reader.snapshot(**self.pins)
        current().stat.task_mode, current().stat.tool_offset = linuxcnc.MODE_MDI, (0.0,) * 9
        r = (send or self._send)({"cmd": "twp_capture"}, task_mode=linuxcnc.MODE_MDI, twp_defined=False,
                                 rotary_offsets_clean=True, wcs_table=[{k: 0.0 for k in "xyzabcuvwr"} for _ in range(9)],
                                 g92_offset=[0.0] * 9, rotary_abc=[0.0] * 3)
        self.cmd.mdi = real
        self._machine_frame()
        return r

    def test_a_capture_records_its_touch_off(self):
        result = self._capture()
        self.assertTrue(result['ok'], result)
        self.assertIsNone(result['plane'])
        self.assertTrue(result['coord_read']['confirmed'])
        self.assertReturnsTo(0.0)

    def test_k225_capture_reads_the_new_datum_before_its_final_full_read(self):
        seen = []
        async def read(owner, rows, deliberate, why, admit=None, *, publish_rows=False):
            self.assertFalse(deliberate)
            self.assertTrue(publish_rows)
            self.assertTrue(gw_zeros._wcs_angle_shown(1))
            seen.append(tuple(self.params[k] for k in (5221, 5222, 5223)))
            return True, None
        with mock.patch.object(gw_zeros, '_coord_read_safe', read), \
                mock.patch.object(gw_coords, 'coordinate_basis_reason', return_value=None):
            answer = self._capture()
        self.assertEqual(len(seen), 1, answer)
        self.assertTrue(answer['ok'], answer)
        self.assertTrue(answer['coord_read']['confirmed'])

    def test_capture_returns_one_complete_definition_for_the_guides_later_readback(self):
        self.pins.update(twp_pox=4., twp_poy=5., twp_poz=6.,
                         twp_xx=1., twp_xy=0., twp_xz=0.,
                         twp_zx=0., twp_zy=0., twp_zz=1.)
        result = self._capture()
        self.assertEqual(result['plane'], {
            'origin': (4., 5., 6.), 'datum': tuple(self.params[k] for k in (5221, 5222, 5223)),
            'rotation': ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.)),
            'defined': True, 'active': True})
        self.assertTrue(result['ok'])

    def test_a_capture_goes_on_only_while_nothing_is_in_z(self):
        """Codex R844 MT-I356: G69 was asked, the steps that build the plane and
        set its zero were not — an offset left in Z since then stood in it."""
        steps = ("G69", "G68.3", "M530", "o<twp_touchoff>")
        for name, pins in (("switched on", dict(z_eoffset_enable=True)), ("left in Z", dict(z_eoffset=-0.4)),
                           ("Z unread", dict(z_eoffset=None))):
            for n, step in enumerate(steps, 1):
                with self.subTest(name, after=step):
                    self.doCleanups()
                    self.setUp()
                    real = self.cmd.mdi

                    def mdi(line, real=real, step=step, pins=pins):
                        if line.startswith(step):
                            self.pins.update(pins)
                        return real(line)
                    self.cmd.mdi = mdi
                    r = self._capture()
                    lines = [ln for ln in self._mdi_lines() if ln.startswith(steps)]
                    self.assertEqual([ln.startswith(s) for ln, s in zip(lines, steps, strict=False)], [True] * n, lines)
                    self.assertEqual(r["ok"], n == len(steps), r)
                    if n < len(steps):
                        self.assertTrue(r["error"].startswith("Capture stopped after"), r)

    def test_a_capture_on_an_unknown_row_is_refused_before_its_first_step(self):
        self._send(Z_ALONE)
        n = len(self._mdi_lines())
        self.assertEqual(self._capture(), {"ok": False, "error": WCS_RECORD_UNKNOWN})
        self.assertEqual(self._mdi_lines()[n:], [])

    def test_a_capture_reads_the_row_it_starts_from(self):
        self.assertReturnsTo(30.0)
        twp_prov["write_unknown"](self.params, 1)
        n = len(self._mdi_lines())
        self.assertEqual(self._capture(), {"ok": False, "error": WCS_RECORD_UNKNOWN})
        self.synchs = False
        self.assertEqual(self._capture(), {"ok": False, "error": gateway.WCS_RECORD_UNREAD})
        self.assertEqual(self._mdi_lines()[n:], [])

    def test_a_capture_on_a_refuted_row_goes_on(self):
        """Q767-4: G68.3 takes A=0 for it, the flow of a probing routine."""
        self.params[5221] = 7.0
        self._show()
        reply = self._capture()
        self.assertTrue(reply['ok'], reply)
        self.assertIsNone(reply['plane'])

    def test_a_capture_whose_link_is_replaced_while_the_datum_settles(self):
        """MT-I240: captured, and the loss said — no success."""
        real = gateway._settle_datum_after_m535

        async def settle(*a, **k):
            r = await real(*a, **k)
            conn = current()
            link_fixture.publish(conn.stat, conn.cmd, link_fixture.source(conn.err))
            return r
        with mock.patch.object(gateway, "_settle_datum_after_m535", settle):
            self.assertEqual(self._capture(), {"ok": False, "error": gateway.CAPTURE_TXT_LINK_CHANGED})
        self.assertNotIn(1, gw_facts._session.prov)

    def test_a_remap_sent_whose_handler_is_cancelled(self):
        def send(msg, **state):
            return self._cancelled(msg, ("_cmd_blocking", _held("o<twp", True)), **state)
        for way in (self._touch_off, self._capture):
            with self.subTest(way.__name__):
                self.assertNotIn("record", self._send(CLEAR))
                self.assertTrue(way(send)[-1].startswith("o<twp"))
                self.assertEqual(self.shown(), (None, True))
                self.assertReturnsTo(0.0)

    def test_a_capture_whose_touch_off_was_never_sent(self):
        with _refusing("o<twp"):
            r = self._capture()
        self.assertIn("closed meanwhile", r["error"])
        self.assertTrue(any(line.startswith("M530") for line in self._mdi_lines()), "every step before it went out")
        self.assertReturnsTo(30.0)


class TestTheRemapAsksFirst(_Machine):
    """MT-I238: defining a plane converts G54 through its recorded angle; the
    shipped code itself, without the interpreter."""

    def _definition(self):
        nd = ast.parse((TWP / "remap.py").read_text())
        names = ("TwpTouchoffKinsError", "read_touchoff_pose", "to_storage_frame")
        nd.body = [n for n in nd.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in names]
        self.assertEqual(len(nd.body), 3)
        env = {**twp_prov, "to_table_frame": runpy.run_path(str(TWP / "twp_transform.py"))["to_table_frame"],
               "log": logging.getLogger("remap"), "_get_rot_axis_yz": lambda: (100.0, 0.0)}
        exec(compile(nd, "remap.py", "exec"), env)
        try:
            return env["to_storage_frame"](self, [self.params[k] for k in (5221, 5222, 5223)], 1)[2]
        except env["TwpTouchoffKinsError"] as e:
            return str(e)

    def test_the_same_xyz_with_the_angle_unknown(self):
        self.assertEqual(self._definition(), "recorded")
        self.refused = lambda line: line.startswith(STAMP)
        self._send(CLEAR)
        self.assertEqual(self._definition(), "G54 work offset record unknown - Clear it, then touch off")
        self.refused = lambda line: False
        self._send(CLEAR)
        self.assertEqual(self._definition(), "recorded")

    def test_unknown_comes_before_another_offset(self):
        self._send(Z_ALONE)
        self.params[5223] = 9.0
        self.assertIn("record unknown", self._definition())

    def test_both_definitions_and_nothing_else_convert(self):
        src = (TWP / "remap.py").read_text()
        self.assertEqual(src.count("= to_storage_frame(self, offsets, n)"), 2)
        self.assertEqual(src.count("except TwpTouchoffKinsError as _e:"), 2)


if __name__ == "__main__":
    unittest.main()
