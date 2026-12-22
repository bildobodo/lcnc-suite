"""A work offset's record through the gateway (3b-2 D, Codex R683 MT683-06,
R714 MT714-06, R715): a change is noted before its G10 and ends only with a
fresh parameter file that shows its offset and its stamp. The controller here
has an interpreter of its own: rows, stamps and a parameter file it writes at
a synch, under a new inode, as LinuxCNC does."""
import asyncio
import contextlib
import os
import re
import tempfile
import threading
import unittest
from unittest import mock

import linuxcnc

import coord_fixture
import gateway
import wcs_pending as wp
from command_policy import WCS_RECORD_UNKNOWN
from link_fixture import current
from test_admission_fields import _Base, _payload, _run

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest

P1 = gateway.wcs_prov_params(1)
AT30 = {"kins": 0.0, "a": 30.0, "x": 0.0, "y": 0.0, "z": 0.0}


@contextlib.contextmanager
def _refusing(prefix):
    """The write's own admit closes at each line that begins with `prefix`."""
    real = gateway._cmd_blocking

    async def refuse(conn, command, *a, **k):
        if command.name == "mdi" and command.args[0].startswith(prefix):
            raise gateway._WriteRefused("closed meanwhile")
        return await real(conn, command, *a, **k)
    with mock.patch.object(gateway, "_cmd_blocking", refuse):
        yield


def _held_after(prefix):
    """The write of each line that begins with `prefix` went out, its handler
    hears nothing of it any more."""
    def held(real, reached):
        async def after(conn, command, *a, **k):
            r = await real(conn, command, *a, **k)
            if command.name == "mdi" and command.args[0].startswith(prefix):
                reached.set()
                await asyncio.Event().wait()
            return r
        return after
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
        self.stamp(1, AT30)
        self.refused = lambda line: False          # lines LinuxCNC ends in an error
        self.synchs = True
        st = current().stat
        st.g92_offset = (0.0,) * 9
        st.task_state = linuxcnc.STATE_ON
        self.table(0.0)
        self._show()
        self._save()
        rec, prov, ens, ok = gateway._wcs_records, dict(gateway._prov_cache), set(gateway._prov_rows_ensured), gateway._prov_rows_ok
        rows = [dict(r) for r in gateway._wcs_cache]

        def restore():
            rec.forget()
            gateway._prov_cache.clear()
            gateway._prov_cache.update(prov)
            gateway._prov_rows_ensured.clear()
            gateway._prov_rows_ensured.update(ens)
            gateway._prov_rows_ok = ok
            for r, old in zip(gateway._wcs_cache, rows):
                r.clear()
                r.update(old)
        self.addCleanup(restore)
        for target in (gateway, gateway._status_runtime):
            name = "_resolve_var_file_path" if target is gateway else "resolve_var_file_path"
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
            reached, real = asyncio.Event(), getattr(gateway, at[0])
            with mock.patch.object(gateway, at[0], at[1](real, reached)):
                gateway._shared_status = _payload(**{"g5x_index": 1, "kins_type": 0, **state})
                task = asyncio.ensure_future(gateway.handle_command(msg, True))
                await asyncio.wait_for(reached.wait(), 5)
                task.cancel()
                return (await asyncio.gather(task, return_exceptions=True))[0]
        n = len(self._mdi_lines())
        self.assertIsInstance(_run(go()), asyncio.CancelledError)
        return self._mdi_lines()[n:]

    # --- the machine ---------------------------------------------------------
    def table(self, a):
        st = current().stat
        st.joint_actual_position = (0.0, 0.0, 0.0, a, 0.0) + (0.0,) * 4
        st.position = st.actual_position = (0.0, 0.0, 0.0, a) + (0.0,) * 5

    def stamp(self, row, rec):
        n = gateway.wcs_prov_params(row)
        self.params.update({n[k]: v for k, v in rec.items()})
        self.params[n["stamped"]] = 1.0

    def _show(self):
        st = current().stat
        base = 5221 + (int(st.g5x_index) - 1) * 20
        st.g5x_offset = tuple(self.params[base + i] for i in range(9))

    def _save(self):
        with open(self.var + ".new", "w") as f:
            f.writelines(f"{n}\t{v:.6f}\n" for n, v in sorted(self.params.items()))
        os.replace(self.var + ".new", self.var)

    def _synch(self):
        self.cmd.calls.append(("task_plan_synch", (), {}))
        if self.synchs:
            self._save()
        self.rc = linuxcnc.RCS_DONE if self.synchs else linuxcnc.RCS_ERROR
        return 0

    def _mdi(self, line):
        self.cmd.calls.append(("mdi", (line,), {}))
        self.note_at_g10(line)
        self.rc = linuxcnc.RCS_ERROR if self.refused(line) else linuxcnc.RCS_DONE
        if self.rc == linuxcnc.RCS_ERROR:
            return 0
        g10 = re.match(r"G10 L(2|20) P(\d) (.*)", line)
        if g10:
            base = 5221 + (int(g10[2]) - 1) * 20
            pos = current().stat.position
            for w in g10[3].split():
                i = "XYZABCUVWR".index(w[0])
                self.params[base + i] = float(w[1:]) if g10[1] == "2" else pos[i] - float(w[1:])
        elif line.startswith("o<twp_touchoff>"):
            self.m535()
        else:
            for n, v in re.findall(r"#(\d+)=(\S+)", line):
                self.params[int(n)] = float(v)
        self._show()
        return 0

    def m535(self):
        self.params.update({5221: 4.0, 5222: 5.0, 5223: 6.0})
        self.stamp(1, {"kins": 0.0, "a": 0.0, "x": 4.0, "y": 5.0, "z": 6.0})

    noted = None

    def note_at_g10(self, line):
        """What the DISK says at the moment the line reaches LinuxCNC."""
        if line.startswith(("G10", "o<twp")):
            r = wp.Records()
            r.load(self.var)
            self.noted = (self.noted or []) + [(line.split(" ")[2] if line.startswith("G10") else "P1", sorted(r.rows))]

    def linuxcnc_ends_and_starts(self):
        self._save()

    # --- the gateway ---------------------------------------------------------
    def gateway_starts(self):
        """A gateway without a memory; what it knows is on the disk."""
        gateway._wcs_records.forget()
        gateway._prov_cache.clear()
        gateway._prov_rows_ensured.clear()
        for i, r in enumerate(gateway._wcs_cache):
            r.update({k: self.params[5221 + 20 * i + j] for j, k in enumerate("xyz")})
        _run(gateway._ensure_prov_var_rows())

    def zero(self):
        n = len(self.cmd.calls)
        r = self._send({"cmd": "go_to_zero"})
        return r, [a[0] for name, a, _k in self.cmd.calls[n:] if name == "mdi"]

    def assertUnknown(self, row=1):
        self.assertEqual(gateway._wcs_records.open_flags()[row - 1], True)
        r, lines = self.zero()
        self.assertEqual((r, lines), ({"ok": False, "error": WCS_RECORD_UNKNOWN}, []))
        st = gateway._status_runtime
        self.assertIsNone(st._get_prov_a()[row - 1], "no angle is shown for it")

    def assertReturnsTo(self, a):
        r, lines = self.zero()
        self.assertTrue(r["ok"], r)
        self.assertEqual(lines, [f"O<go_to_zero> CALL [{a:.4f}]"])


CLEAR = {"cmd": "clear_wcs", "target": "G54"}
STAMP = f"#{P1['kins']}="


class TestTheOldAngleDoesNotComeBack(_Machine):

    def test_before_any_change_the_stamp_counts(self):
        self.assertReturnsTo(30.0)

    def test_a_clear_that_went_through_returns_to_the_new_angle(self):
        r = self._send(CLEAR)
        self.assertTrue(r["ok"], r)
        self.assertNotIn("record", r)
        self.assertEqual(self.noted, [("P1", [1])], "noted on the disk before the G10")
        self.assertReturnsTo(0.0)
        self.gateway_starts()
        self.assertReturnsTo(0.0)

    def test_the_same_xyz_whose_stamp_line_fails(self):
        """MT683-06 as Codex built it: (0,0,0) at A30, cleared at A0, the
        stamp line fails — and the file goes on showing A30."""
        self.refused = lambda line: line.startswith(STAMP)
        r = self._send(CLEAR)
        self.assertEqual(r.get("record"), "G54: record not confirmed")
        self.assertUnknown()
        self.gateway_starts()
        self.assertUnknown()
        self.linuxcnc_ends_and_starts()
        self.gateway_starts()
        self.assertUnknown()

    def test_the_same_xyz_whose_stamp_no_synch_saved(self):
        """The stamp is in the interpreter, the file still has A30; the
        gateway alone starts anew. The next → Zero has it saved."""
        with mock.patch.object(gateway, "_wcs_change_proven", mock.AsyncMock()):
            self._send(CLEAR)
        self.gateway_starts()
        self.assertTrue(gateway._wcs_records.is_open(1))
        self.assertNotIn(1, gateway._prov_cache, "A30 from the file is not believed")
        self.synchs = False
        self.assertUnknown()
        self.synchs = True
        self.assertReturnsTo(0.0)
        self.assertFalse(gateway._wcs_records.is_open(1))

    def test_a_synch_that_ended_in_an_error_proves_nothing(self):
        """Whatever wrote the file: a save that is no answer of this synch's."""
        def synch():
            self.cmd.calls.append(("task_plan_synch", (), {}))
            self._save()
            stamped = any(c[0] == "mdi" and c[1][0].startswith(STAMP) for c in self.cmd.calls)
            self.rc = linuxcnc.RCS_ERROR if stamped else linuxcnc.RCS_DONE
            return 0
        with mock.patch.object(self.cmd, "task_plan_synch", synch):
            r = self._send(CLEAR)
        self.assertEqual(r.get("record"), "G54: record not confirmed", r)
        self.assertTrue(gateway._wcs_records.is_open(1))

    def test_a_gateway_that_ends_between_the_offset_and_the_stamp(self):
        for how in ("gateway", "linuxcnc too"):
            with self.subTest(how):
                with mock.patch.object(gateway, "_stamp_wcs_provenance", mock.AsyncMock(return_value={})), \
                        mock.patch.object(gateway, "_wcs_change_proven", mock.AsyncMock()):
                    self._send(CLEAR)
                if how != "gateway":
                    self.linuxcnc_ends_and_starts()
                self.gateway_starts()
                self.assertUnknown()

    def test_a_cancel_between_the_offset_and_the_stamp(self):
        async def go():
            reached = asyncio.Event()

            async def hang(*_a, **_k):
                reached.set()
                await asyncio.Event().wait()
            with mock.patch.object(gateway, "_stamp_wcs_provenance", hang):
                gateway._shared_status = _payload()
                task = asyncio.ensure_future(gateway.handle_command(CLEAR, True))
                await asyncio.wait_for(reached.wait(), 5)
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        _run(go())
        self.assertUnknown()

    def test_a_saved_file_without_a_new_inode_proves_nothing(self):
        real = self._save

        def in_place():
            with open(self.var, "w") as f:
                f.writelines(f"{n}\t{v:.6f}\n" for n, v in sorted(self.params.items()))
        with mock.patch.object(gateway, "_wcs_change_proven", mock.AsyncMock()):
            self._send(CLEAR)
        self._save = in_place
        self.assertUnknown()
        self._save = real
        self.assertReturnsTo(0.0)

    def test_another_log_directory_does_not_lose_it(self):
        self.refused = lambda line: line.startswith(STAMP)
        self._send(CLEAR)
        with mock.patch.dict(os.environ, {"LCNC_LOG_DIR": tempfile.gettempdir()}):
            self.gateway_starts()
            self.assertUnknown()


class TestWhatWasNotWritten(_Machine):

    def test_no_note_no_change(self):
        """The note cannot be written: no G10 goes out, for any writer."""
        for msg in (CLEAR, {"cmd": "set_wcs", "target": "G54", "x": 1.0}, {"cmd": "touchoff", "axes": {"X": 0.0}}):
            with self.subTest(cmd=msg["cmd"]), \
                    mock.patch.object(wp, "atomic_write_bytes", side_effect=PermissionError("read only")):
                n = len(self._mdi_lines())
                self.assertEqual(self._send(msg), {"ok": False, "error": gateway.WCS_RECORD_NOT_NOTED})
                self.assertEqual(self._mdi_lines()[n:], [])
        self.assertReturnsTo(30.0)

    def test_a_write_refused_at_its_last_moment_leaves_the_record_as_it_was(self):
        for msg in (CLEAR, {"cmd": "clear_wcs", "target": "all"}, {"cmd": "set_wcs", "target": "G54", "x": 1.0},
                    {"cmd": "touchoff", "axes": {"X": 0.0}}):
            with self.subTest(**msg), _refusing("G10"):
                self.assertEqual(self._send(msg), {"ok": False, "error": "closed meanwhile"})
                self.assertEqual(gateway._wcs_records.rows, {})
        self.assertReturnsTo(30.0)

    WRITERS = (CLEAR, {"cmd": "clear_wcs", "target": "all"}, {"cmd": "set_wcs", "target": "G54", "x": 1.0},
               {"cmd": "touchoff", "axes": {"X": 0.0}})

    def test_a_cancel_before_the_line_leaves_the_record_as_it_was(self):
        def held(real, reached):
            async def wait(conn, command, *a, **k):
                if command.name == "mdi" and command.args[0].startswith("G10"):
                    reached.set()
                    await asyncio.Event().wait()
                return await real(conn, command, *a, **k)
            return wait
        for msg in self.WRITERS:
            with self.subTest(**msg):
                self.assertEqual(self._cancelled(msg, ("_cmd_blocking", held)), [])
                self.assertEqual(gateway._wcs_records.rows, {})
        self.assertReturnsTo(30.0)

    def test_a_cancel_while_the_note_is_written_takes_it_back(self):
        def held(real, reached):
            async def slow(fn, *a):
                def go():
                    r = fn(*a)
                    if gateway._wcs_records.rows and not reached.is_set():
                        loop.call_soon_threadsafe(reached.set)
                        threading.Event().wait(0.2)
                    return r
                loop = asyncio.get_running_loop()
                return await real(go)
            return slow
        for msg in self.WRITERS:
            with self.subTest(**msg):
                self.assertEqual(self._cancelled(msg, ("_var_file_thread", held)), [])
                self.assertEqual(gateway._wcs_records.rows, {})
                disk = wp.Records()
                disk.load(self.var)
                self.assertEqual(disk.rows, {})
        self.assertReturnsTo(30.0)

    def test_a_cancel_whose_note_cannot_be_taken_back_is_a_cancel(self):
        def held(real, reached):
            async def once(fn, *a):
                r = await real(fn, *a)
                if gateway._wcs_records.rows and not reached.is_set():
                    reached.set()
                    self.enterContext(mock.patch.object(wp, "atomic_write_bytes", side_effect=PermissionError("read only")))
                    await asyncio.Event().wait()
                return r
            return once
        self.assertEqual(self._cancelled(CLEAR, ("_var_file_thread", held)), [])
        self.assertEqual(sorted(gateway._wcs_records.rows), [1], "still noted: the strict side")

    def test_a_cancel_after_the_line_leaves_that_row_open(self):
        """Clear All: G54's line is out, the eight behind it never go."""
        for msg in self.WRITERS:
            with self.subTest(**msg):
                self.assertEqual(len(self._cancelled(msg, ("_cmd_blocking", _held_after("G10")))), 1)
                self.assertEqual(sorted(gateway._wcs_records.rows), [1])
                self.assertUnknown()
                self.assertNotIn("record", self._send(CLEAR))

    def test_a_clear_of_all_that_stops_half_way(self):
        """G54 cleared and proven, G55 failed: unknown, the rest untouched."""
        self.refused = lambda line: line.startswith("G10 L2 P2")
        r = self._send({"cmd": "clear_wcs", "target": "all"})
        self.assertFalse(r["ok"], r)
        self.assertEqual(r["record"], "G55: record not confirmed")
        self.assertEqual(sorted(gateway._wcs_records.rows), [2])
        self.assertReturnsTo(0.0)
        current().stat.g5x_index = 2
        self._show()
        self.assertUnknown(2)


class TestPartialTouchOffs(_Machine):

    def _open_row(self):
        self.refused = lambda line: line.startswith(STAMP)
        self._send(CLEAR)
        self.refused = lambda line: False

    def test_a_partial_one_does_not_end_an_open_row(self):
        """At A0, without a valid stamp before it: "never stamped, so A=0"
        does not hold for a row whose record is unknown."""
        self._open_row()
        r = self._send({"cmd": "touchoff", "axes": {"Z": 1.0}})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["record"], "G54: record not confirmed")
        self.assertUnknown()
        r = self._send({"cmd": "touchoff", "axes": {"X": 0.0, "Y": 0.0, "Z": 0.0}})
        self.assertTrue(r["ok"], r)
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

    def test_nor_by_the_rule_of_a_row_never_stamped(self):
        """Never stamped, touched off at A30 with the stamp refused, then Z
        alone at A0: X and Y are of A30, whatever the memory does not know."""
        self.params[P1["stamped"]] = 0.0
        self._save()
        self.gateway_starts()
        self.table(30.0)
        self.refused = lambda line: line.startswith(STAMP)
        self._send({"cmd": "touchoff", "axes": {"X": 0.0, "Y": 0.0, "Z": 0.0}})
        self.refused = lambda line: False
        self.table(0.0)
        r = self._send({"cmd": "touchoff", "axes": {"Z": 1.0}})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["record"], "G54: record not confirmed")
        self.assertUnknown()

    def test_mixed_angles_are_unknown_until_a_full_touch_off(self):
        r = self._send({"cmd": "touchoff", "axes": {"Z": 1.0}})      # A30 before, A0 now
        self.assertEqual(r["provenance"]["action"], "cleared_mixed_angle")
        self.assertIsNone(gateway._wcs_records.rows[1].expect, "no file can show an end")
        self.assertUnknown()
        self.gateway_starts()
        self.assertUnknown()

    def test_a_never_stamped_row_keeps_the_rule_of_a0(self):
        self.params[P1["stamped"]] = 0.0
        self._save()
        self.gateway_starts()
        self.assertReturnsTo(0.0)
        r = self._send({"cmd": "touchoff", "axes": {"Z": 1.0}})
        self.assertNotIn("record", r)
        self.assertReturnsTo(0.0)

    def test_a_rotation_or_a_rotary_letter_alone_leaves_the_record(self):
        for msg in ({"cmd": "set_wcs", "target": "G54", "r": 5.0}, {"cmd": "set_wcs", "target": "G54", "a": 2.0},
                    {"cmd": "touchoff", "axes": {"A": 0.0}}):
            with self.subTest(**msg):
                n = len(self._mdi_lines())
                r = self._send(msg)
                self.assertTrue(r["ok"], r)
                self.assertEqual(len(self._mdi_lines()[n:]), 1, "no stamp line")
                self.assertEqual(gateway._wcs_records.rows, {})
                self.assertReturnsTo(30.0)


class TestPlane(_Machine):
    """M535 writes G54 and its record itself; the helper's pins show the
    datum later, or never."""

    def setUp(self):
        super().setUp()
        self._switchable(twp=True)
        self.pins = {"kins_type": 2, "twp_defined": True, "twp_active": True, "z_eoffset_enable": False,
                     "twp_pose_a": 0.0, "twp_pose_b": 0.0, "twp_pose_c": 0.0,
                     "twp_datum_x": 0.0, "twp_datum_y": 0.0, "twp_datum_z": 0.0, "twp_datum_seq": 1.0}
        p = mock.patch.object(gateway, "_settle_datum_after_m535",
                              lambda *a, real=gateway._settle_datum_after_m535, **k: real(*a, **{**k, "timeout_s": 0.1}))
        p.start()
        self.addCleanup(p.stop)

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

    def test_the_remaps_own_record_ends_it(self):
        """The pins never change (the settle's timeout adopts the OLD datum):
        the row and the record are the file's."""
        r = self._touch_off()
        self.assertTrue(r["ok"], r)
        self.assertNotIn("record", r)
        self.assertEqual(self.noted, [("P1", [1])])
        self.assertEqual(gateway._prov_cache[1], {"kins": 0.0, "a": 0.0, "x": 4.0, "y": 5.0, "z": 6.0})
        self.assertEqual([gateway._wcs_cache[0][k] for k in "xyz"], [4.0, 5.0, 6.0])
        self.assertReturnsTo(0.0)

    def test_a_partial_one_through_the_plane_does_not_end_an_open_row(self):
        """The remap keeps the X/Y of an unknown angle and stamps them A0."""
        self.assertEqual(self._send({"cmd": "touchoff", "axes": {"Z": 1.0}})["record"], "G54: record not confirmed")
        r = self._touch_off(Z=0.0)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["record"], "G54: record not confirmed")
        self.assertUnknown()
        self.assertNotIn("record", self._touch_off())
        self.assertReturnsTo(0.0)

    def test_a_partial_one_through_the_plane_on_a_known_row(self):
        self.assertNotIn("record", self._touch_off(Z=0.0))
        self.assertReturnsTo(0.0)

    def test_a_remap_that_did_not_write_its_record(self):
        self.m535 = lambda: self.params.update({5221: 4.0})
        r = self._touch_off()
        self.assertEqual(r["record"], "G54: record not confirmed")
        self.assertUnknown()

    def test_a_remap_that_ends_in_an_error(self):
        self.refused = lambda line: line.startswith("o<twp")
        r = self._touch_off()
        self.assertFalse(r["ok"], r)
        self.assertEqual(r["record"], "G54: record not confirmed")
        self.assertUnknown()

    def test_a_remap_never_sent_leaves_the_record_as_it_was(self):
        with _refusing("o<twp"):
            self.assertEqual(self._touch_off(), {"ok": False, "error": "closed meanwhile"})
        self.assertEqual(gateway._wcs_records.rows, {})
        self.assertReturnsTo(30.0)

    def _capture(self, send=None):
        """The controller takes each step; the helper follows it."""
        now = dict(self.pins, kins_type=0, twp_defined=False, twp_active=False)
        real = self.cmd.mdi

        def mdi(line):
            r = real(line)
            if line.startswith("G68.3"):
                now.update(twp_defined=True)
            elif line.startswith("M530"):
                now.update(kins_type=2, twp_active=True)
                current().stat.g5x_index = 6
            self.reader.snapshot(**now)
            return r
        self.cmd.mdi = mdi
        self.reader.snapshot(**now)
        current().stat.task_mode, current().stat.tool_offset = linuxcnc.MODE_MDI, (0.0,) * 9
        r = (send or self._send)({"cmd": "twp_capture"}, task_mode=linuxcnc.MODE_MDI, twp_defined=False,
                                 rotary_offsets_clean=True, wcs_table=[{k: 0.0 for k in "xyzabcuvwr"} for _ in range(9)],
                                 g92_offset=[0.0] * 9, rotary_abc=[0.0] * 3)
        self.cmd.mdi = real
        self._machine_frame()
        return r

    def test_a_capture_notes_and_proves_its_touch_off(self):
        r = self._capture()
        self.assertEqual(r, {"ok": True})
        self.assertEqual(self.noted, [("P1", [1])])
        self.assertReturnsTo(0.0)

    def test_a_remap_sent_whose_handler_is_cancelled(self):
        def send(msg, **state):
            return self._cancelled(msg, ("_cmd_blocking", _held_after("o<twp")), **state)
        for way in (self._touch_off, self._capture):
            with self.subTest(way.__name__):
                self.assertTrue(way(send)[-1].startswith("o<twp"))
                self.assertEqual(sorted(gateway._wcs_records.rows), [1])
                self.assertNotIn("record", self._send(CLEAR))

    def test_a_capture_whose_touch_off_cannot_be_noted_names_its_last_step(self):
        with mock.patch.object(wp, "atomic_write_bytes", side_effect=PermissionError("read only")):
            r = self._capture()
        self.assertFalse(r["ok"], r)
        self.assertRegex(r["error"], r"^Capture stopped after .+ — ")
        self.assertFalse(any(line.startswith("o<twp") for line in self._mdi_lines()))
        self.assertReturnsTo(30.0)

    def test_a_capture_whose_touch_off_was_never_sent(self):
        with _refusing("o<twp"):
            r = self._capture()
        self.assertIn("closed meanwhile", r["error"])
        self.assertTrue(any(line.startswith("M530") for line in self._mdi_lines()), "every step before it went out")
        self.assertEqual(gateway._wcs_records.rows, {})
        self.assertReturnsTo(30.0)


class TestMachinesWithoutAnAngle(_Machine):

    def test_no_a_axis_no_note(self):
        current().stat.axis_mask = 0b111
        current().stat.joints = 3
        r = self._send(CLEAR)
        self.assertTrue(r["ok"], r)
        self.assertEqual([f for f in os.listdir(self.dir) if f.endswith(wp.SUFFIX)], [])
        self.assertEqual(self._names().count("task_plan_synch"), 1, "the table's read-back alone")
        with mock.patch.object(gateway, "_ensure_prov_var_rows", side_effect=AssertionError("nothing to look for")):
            self.assertTrue(self.zero()[0]["ok"])


if __name__ == "__main__":
    unittest.main()
