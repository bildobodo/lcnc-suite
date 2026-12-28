"""RFL × M600 guard (run-from-line toolchange): the background sequence must
measure via MDI first, verify tool + applied offset + error-free window before
arming the one-shot #3116 flag, refuse to start on any failure, never leave a
stale flag behind, and verify the safe-Z step leaves Z at or above machine
zero — never lowering it (a retract never lowers Z, 2026-09-04)."""
import asyncio
import math
import os
import sys
import time
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(__file__))
import fake_linuxcnc  # noqa: E402

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_start  # noqa: E402
import gw_lane  # noqa: E402
import link_fixture  # noqa: E402
import gateway_util  # noqa: E402
from link_fixture import connect_fake, current, load_program, use, work_frame  # noqa: E402
from reader_fixture import ReaderStandIn  # noqa: E402

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest


class _Stat:
    """Scriptable STAT stub: attrs are plain fields; poll() advances a script."""
    def __init__(self, **kw):
        self.task_state = linuxcnc.STATE_ON
        self.interp_state = linuxcnc.INTERP_IDLE
        self.tool_in_spindle = 0
        self.tool_offset = (0.0,) * 9
        self.position = (0.0, 0.0, 0.0)
        self.g5x_index, self.rotation_xy, self.g5x_offset, self.g92_offset = 1, 0.0, (0.0,) * 9, (0.0,) * 9
        self.joint, self.joints = ({"homing": 0},) * 3, 3
        self.__dict__.update(kw)
        self._script = []   # list of dicts applied successively on poll()

    def poll(self):
        if self._script:
            self.__dict__.update(self._script.pop(0))


class _SeqHarness(unittest.IsolatedAsyncioTestCase):
    """Common monkeypatching for _rfl_sequence tests."""

    def setUp(self):
        self.mdi_calls = []
        self.auto_run_calls = []
        self._orig = {
            "_rfl_mdi_step": gateway._rfl_mdi_step,
            "set_mode": gw_lane.set_mode,
            "_cmd_blocking": gw_lane._cmd_blocking,
            "_rfl_task": gw_start._rfl_task,
            "_rfl_flag_task": gw_start._rfl_flag_task,
            "_rfl_status": gw_start._rfl_status,
            "_skip_flag_unknown": getattr(gw_start, "_skip_flag_unknown", None),
            "_start_admit": gw_start._start_admit,
            "_declared_linear_unit": gw_facts._declared_linear_unit,
        }
        gw_facts._declared_linear_unit = lambda: "mm"
        gw_link._cmd_lock = None  # fresh lock per asyncio loop (test pattern)
        gw_start._rfl_task = gw_start._rfl_flag_task = None
        gw_start._rfl_status = None
        gw_start._skip_flag_unknown = False   # known clear unless a test says otherwise
        connect_fake(self, stat=_Stat(), cmd=type("C", (), {"auto": lambda *a: None,
                                                            "spindle": lambda *a: None,
                                                            "mode": lambda *a: None, "serial": 0})())

        work_frame(current().stat)
        self.reader = ReaderStandIn(self, gateway, {"z_eoffset": 0.0, "eoffset_applied": False})
        self.reader.ticks = True

        test = self

        async def _fake_mdi_step(text, timeout_s, began=None, admit=None):
            why = admit() if admit is not None else None      # the real one's last question
            if why:
                raise gw_state._WriteRefused(why)
            if began is not None:
                began()   # the line goes out
            test.mdi_calls.append(text)
            return (True, "")

        async def _fake_set_mode(mode, **_kw):
            return None

        async def _fake_cmd_blocking(conn, command, wait=None, admit=None, **_kw):   # start_ctx (start message)
            # the real one's last check before the write (button gates BG-09)
            if admit is not None and admit():
                raise gw_state._WriteRefused(admit())
            if command.name == "auto" and command.args and command.args[0] == linuxcnc.AUTO_RUN:
                test.auto_run_calls.append(command.args)
            return 0

        # What a program start is admitted on is test_button_gates'
        # (TestStartChecksTheControllerNow / TestStartAfterPreparation) and, at
        # each step, test_rfl_spindle_gateway's (TestTheMachineAtEachStep);
        # here the machine is runnable.
        gw_start._start_admit = lambda gate, armed, **_kw: (lambda: None)

        gateway._rfl_mdi_step = _fake_mdi_step
        gw_lane.set_mode = _fake_set_mode
        gw_lane._cmd_blocking = _fake_cmd_blocking

    def tearDown(self):
        for k, v in self._orig.items():
            setattr(link_fixture.home(k), k, v)
        gw_link._cmd_lock = None


class TestRflSequence(_SeqHarness):
    async def test_happy_path_measures_flags_and_runs(self):
        current().stat.tool_in_spindle = 5
        current().stat.tool_offset = (0, 0, 45.7, 0, 0, 0, 0, 0, 0)
        await gateway._rfl_sequence(120, pre_tool=5, safe_z=False,
                                    spindle_dir=None, spindle_speed=0)
        self.assertEqual(self.mdi_calls, ["T5 M600", "#3116=5"])
        self.assertEqual(len(self.auto_run_calls), 1)
        self.assertEqual(self.auto_run_calls[0][1], 120)  # start line
        self.assertEqual(gw_start._rfl_status["phase"], "running")
        self.assertFalse(gw_start._rfl_busy())

    async def test_tool_verification_failure_blocks_start(self):
        current().stat.tool_in_spindle = 3      # wrong tool stayed in spindle
        current().stat.tool_offset = (0, 0, 45.7, 0, 0, 0, 0, 0, 0)
        await gateway._rfl_sequence(120, pre_tool=5, safe_z=False,
                                    spindle_dir=None, spindle_speed=0)
        self.assertEqual(self.mdi_calls, ["T5 M600"])   # no flag armed
        self.assertEqual(self.auto_run_calls, [])        # no program start
        self.assertEqual(gw_start._rfl_status["phase"], "measure_failed")
        self.assertFalse(gw_start._rfl_busy())

    async def test_zero_applied_offset_blocks_start(self):
        current().stat.tool_in_spindle = 5
        current().stat.tool_offset = (0.0,) * 9   # G43 never applied
        await gateway._rfl_sequence(120, pre_tool=5, safe_z=False,
                                    spindle_dir=None, spindle_speed=0)
        self.assertEqual(self.auto_run_calls, [])
        self.assertEqual(gw_start._rfl_status["phase"], "measure_failed")

    async def test_errors_during_measurement_block_start(self):
        current().stat.tool_in_spindle = 5
        current().stat.tool_offset = (0, 0, 45.7, 0, 0, 0, 0, 0, 0)
        test = self

        async def _mdi_with_error(text, timeout_s, began=None, admit=None):
            if began is not None:
                began()   # the line goes out
            test.mdi_calls.append(text)
            if "M600" in text:
                gw_state._err_notes.total += 1   # abort → "probe interrupted" error
            return (True, "")

        gateway._rfl_mdi_step = _mdi_with_error
        await gateway._rfl_sequence(120, pre_tool=5, safe_z=False,
                                    spindle_dir=None, spindle_speed=0)
        self.assertEqual(self.mdi_calls, ["T5 M600"])   # refused before flag
        self.assertEqual(self.auto_run_calls, [])
        self.assertEqual(gw_start._rfl_status["phase"], "measure_failed")

    async def test_failure_after_flag_clears_it(self):
        current().stat.tool_in_spindle = 5
        current().stat.tool_offset = (0, 0, 45.7, 0, 0, 0, 0, 0, 0)

        async def _cmd_blocking_boom(fn, *args, wait=None):
            if args and args[0] == linuxcnc.AUTO_RUN:
                raise RuntimeError("NML rejected")
            return 0

        gw_lane._cmd_blocking = _cmd_blocking_boom
        await gateway._rfl_sequence(120, pre_tool=5, safe_z=False,
                                    spindle_dir=None, spindle_speed=0)
        # Flag was armed, AUTO_RUN failed → finally MUST clear the flag (its
        # own task since R17 XZ-10).
        await asyncio.wait_for(gw_start._rfl_flag_task, 2)
        self.assertEqual(self.mdi_calls, ["T5 M600", "#3116=5", "#3116=0"])
        self.assertEqual(gw_start._rfl_status["phase"], "failed")
        self.assertFalse(gw_start._rfl_busy())

    async def test_safe_z_position_verified(self):
        current().stat.position = (0.0, 0.0, -42.0)   # abort left Z down
        await gateway._rfl_sequence(120, pre_tool=0, safe_z=True,
                                    spindle_dir=None, spindle_speed=0)
        self.assertEqual(self.mdi_calls, ["G53 G0 Z0"])
        self.assertEqual(self.auto_run_calls, [])    # refused: still below safe height
        self.assertEqual(gw_start._rfl_status["phase"], "safe_z_failed")

    async def test_safe_z_reached_from_below_starts(self):
        current().stat.position = (0.0, 0.0, -42.0)
        # poll 1 (decide) leaves Z at -42 → the retract is sent; poll 2 (verify)
        # sees the move landed at machine zero.
        current().stat._script = [{}, {}, {"position": (0.0, 0.0, 0.0)}]
        await gateway._rfl_sequence(7, pre_tool=0, safe_z=True,
                                    spindle_dir=None, spindle_speed=0)
        self.assertEqual(self.mdi_calls, ["G53 G0 Z0"])
        self.assertEqual(len(self.auto_run_calls), 1)
        self.assertEqual(gw_start._rfl_status["phase"], "running")

    async def test_safe_z_at_zero_skips_mdi_and_starts(self):
        current().stat.position = (0.0, 0.0, 0.0)
        await gateway._rfl_sequence(7, pre_tool=0, safe_z=True,
                                    spindle_dir=None, spindle_speed=0)
        self.assertEqual(self.mdi_calls, [])          # already at safe height
        self.assertEqual(len(self.auto_run_calls), 1)
        self.assertEqual(gw_start._rfl_status["phase"], "running")

    async def test_safe_z_above_zero_skips_mdi(self):
        # A config whose Z window extends above machine zero: "retract" must
        # never LOWER Z to reach Z0.
        current().stat.position = (0.0, 0.0, 50.0)
        await gateway._rfl_sequence(7, pre_tool=0, safe_z=True,
                                    spindle_dir=None, spindle_speed=0)
        self.assertEqual(self.mdi_calls, [])
        self.assertEqual(len(self.auto_run_calls), 1)
        self.assertEqual(gw_start._rfl_status["phase"], "running")

    def z(self, position, eoffset=0.0):
        """The machine Z as LinuxCNC's status has it, and the offset in it."""
        current().stat.position = (0.0, 0.0, position)
        self.reader.snapshot(z_eoffset=eoffset)

    async def retract(self):
        with unittest.mock.patch.object(gateway, "_RFL_Z_READ_S", 0.2):
            await gateway._rfl_sequence(7, pre_tool=0, safe_z=True, spindle_dir=None, spindle_speed=0)
        return self.mdi_calls, len(self.auto_run_calls), gw_start._rfl_status["phase"]

    async def test_a_compensation_is_no_missing_height(self):
        # On the VM (2026-12-27): the map on at -7.5, the retract ended at the
        # top less the map, and every such start was refused as too low.
        self.z(-42.0, -7.5)
        current().stat._script = [{}, {}, {"position": (0.0, 0.0, -7.5)}]
        self.assertEqual(await self.retract(), (["G53 G0 Z0"], 1, "running"))

    async def test_at_the_top_under_a_compensation_nothing_is_sent(self):
        self.z(-7.5, -7.5)
        self.assertEqual(await self.retract(), ([], 1, "running"))

    async def test_an_offset_upwards_is_no_height(self):
        # 2 mm above the top by a +3 offset: the interpreter stands at -1
        self.z(2.0, 3.0)
        current().stat._script = [{}, {}, {"position": (0.0, 0.0, 3.0)}]
        self.assertEqual(await self.retract(), (["G53 G0 Z0"], 1, "running"))

    async def test_a_retract_cut_short_is_seen_under_a_compensation_too(self):
        self.z(-42.0, -7.5)
        current().stat._script = [{}, {}, {"position": (0.0, 0.0, -20.0)}]
        self.assertEqual(await self.retract(), (["G53 G0 Z0"], 0, "safe_z_failed"))
        self.assertIn("(at -12.50, needs >= 0)", gw_start._rfl_status["error"])

    UNREAD = "Z position not read — start again"

    def arrives(self, after, z, age):
        """A snapshot that comes in `after` s from now, its Z read `age` s before that."""
        def come():
            t = time.monotonic() - age
            self.reader.snapshot(z_eoffset=0.0, z_place={"r0": t, "z": z, "r1": t})
        asyncio.get_running_loop().call_later(after, come)

    async def test_a_reading_from_before_the_question_is_no_height(self):
        # Codex R845 MT-I357: arrived behind it, read before it — it waited on its way
        self.reader.ticks = False
        self.z(-42.0)
        self.arrives(0.02, 1.0, age=0.05)
        self.arrives(0.06, 2.0, age=0.09)
        self.arrives(0.10, -1.0, age=0.0)       # read now: below the top, a retract
        self.arrives(0.12, 0.5, age=0.05)       # …and an old one behind the retract
        self.arrives(0.16, -1.0, age=0.0)       # it was cut short
        self.assertEqual(await self.retract(), (["G53 G0 Z0"], 0, "safe_z_failed"))
        self.assertIn("(at -1.00, needs >= 0)", gw_start._rfl_status["error"])

    async def test_a_reader_with_nothing_read_since_moves_nothing(self):
        self.reader.ticks = False
        self.z(0.0)
        self.arrives(0.02, 0.0, age=0.05)
        self.assertEqual(await self.retract(), ([], 0, "safe_z_failed"))
        self.assertEqual(gw_start._rfl_status["error"], self.UNREAD)

    async def test_a_reading_behind_its_time_is_no_height(self):
        # Codex R846 MT-I361: read only behind the two seconds, or read in time
        # and handed over behind them — a gateway that stood still knows neither
        for read_first in (True, False):
            with self.subTest(read_first=read_first):
                self.reader.ticks = False
                self.z(0.0)

                def come(read_first=read_first):
                    t = time.monotonic()
                    time.sleep(0.25)            # the limit is 0.2 here
                    t = t if read_first else time.monotonic()
                    self.reader.snapshot(z_eoffset=0.0, z_place={"r0": t, "z": 1.0, "r1": t})
                real = gateway._rfl_z_commanded

                def asked(real=real, come=come):
                    asyncio.get_running_loop().call_soon(come)      # runs once the question is asked
                    return real()
                with unittest.mock.patch.object(gateway, "_rfl_z_commanded", asked):
                    self.assertEqual(await self.retract(), ([], 0, "safe_z_failed"))
                self.assertEqual(gw_start._rfl_status["error"], self.UNREAD)

    async def test_a_height_not_read_moves_nothing(self):
        now = time.monotonic() + 60
        for name, pins in {"no pin": {"z_place": None}, "lost": None, "nan": {"z_place": {"r0": now, "z": math.nan, "r1": now}},
                           "inf": {"z_place": {"r0": now, "z": math.inf, "r1": now}}}.items():
            with self.subTest(name):
                self.z(0.0)
                current().stat.position = None          # the stand-in has nothing to add
                if pins is None:
                    self.reader.lose()
                else:
                    self.reader.snapshot(**pins)
                self.assertEqual(await self.retract(), ([], 0, "safe_z_failed"))
                self.assertEqual(gw_start._rfl_status["error"], self.UNREAD)

    async def test_a_height_not_read_behind_the_retract_starts_nothing(self):
        # Codex R845 MT-I359: `nan < -0.5` is no answer
        for z in (math.nan, math.inf, -math.inf):
            with self.subTest(z=z):
                self.mdi_calls.clear()
                self.z(-42.0)
                current().stat._script = [{}, {}, {"position": (0.0, 0.0, z)}]
                self.assertEqual(await self.retract(), (["G53 G0 Z0"], 0, "safe_z_failed"))
                self.assertEqual(gw_start._rfl_status["error"], self.UNREAD)

    async def test_a_machine_without_a_z_has_nothing_to_lift(self):
        current().stat.axis_mask = 0b11
        self.reader.lose()
        self.assertEqual(await self.retract(), ([], 1, "running"))


class TestWaitInterpIdle(unittest.IsolatedAsyncioTestCase):
    async def test_started_then_idle_completes(self):
        st = _Stat(interp_state=linuxcnc.INTERP_READING)
        st._script = [{}, {}, {"interp_state": linuxcnc.INTERP_IDLE}]
        use(self, stat=st)
        ok, why = await gateway._rfl_wait_interp_idle(5.0, grace_s=0.05)
        self.assertTrue(ok, why)

    async def test_instant_command_completes_after_grace(self):
        use(self, stat=_Stat())   # never leaves idle (assignment finished between polls)
        ok, why = await gateway._rfl_wait_interp_idle(5.0, grace_s=0.15)
        self.assertTrue(ok, why)

    async def test_estop_fails(self):
        st = _Stat(interp_state=linuxcnc.INTERP_READING)
        st._script = [{}, {"task_state": linuxcnc.STATE_ESTOP}]
        use(self, stat=st)
        ok, why = await gateway._rfl_wait_interp_idle(5.0, grace_s=0.05)
        self.assertFalse(ok)
        self.assertIn("estop", why)

    async def test_timeout_while_busy(self):
        use(self, stat=_Stat(interp_state=linuxcnc.INTERP_READING))
        ok, why = await gateway._rfl_wait_interp_idle(0.3, grace_s=0.05)
        self.assertFalse(ok)
        self.assertIn("timeout", why)

    async def test_idle_with_the_line_still_under_way_is_no_completion(self):
        # 3b-2 A: the interpreter reads IDLE a cycle before task is through —
        # the sequence's next line would be refused as busy
        for busy in ({"state": linuxcnc.RCS_EXEC}, {"queued_mdi_commands": 1}):
            with self.subTest(busy):
                st = _Stat(interp_state=linuxcnc.INTERP_READING)
                done = {"state": linuxcnc.RCS_DONE, "queued_mdi_commands": 0}
                st._script = [{}, {**done, "interp_state": linuxcnc.INTERP_IDLE, **busy}, {}, {"through": True, **done}]
                use(self, stat=st)
                self.assertEqual(await gateway._rfl_wait_interp_idle(5.0, grace_s=0.05), (True, ""))
                self.assertTrue(getattr(st, "through", False), "completed while the line was under way")

    async def test_an_error_is_no_completion(self):
        for script in ([{}, {"interp_state": linuxcnc.INTERP_IDLE}], []):      # seen running, or over between polls
            st = _Stat(interp_state=linuxcnc.INTERP_READING if script else linuxcnc.INTERP_IDLE,
                       state=linuxcnc.RCS_ERROR)
            st._script = script
            use(self, stat=st)
            self.assertEqual(await gateway._rfl_wait_interp_idle(5.0, grace_s=0.05),
                             (False, gateway_util.CONTROLLER_ERROR))


if __name__ == "__main__":
    unittest.main()


class TestRflEntry(unittest.TestCase):
    """Position-preamble helpers: MDI composition + landed-position verification."""

    def test_mdi_composition_full(self):
        mdi = gateway._rfl_entry_mdi({"x": 12.5, "y": -3.0, "wcs": "G55", "units": "G21"})
        self.assertEqual(mdi, "G21 G55 G90 G0 X12.5000 Y-3.0000")

    def test_mdi_composition_partial_axes(self):
        self.assertEqual(gateway._rfl_entry_mdi({"x": 7.0, "y": None}), "G90 G0 X7.0000")
        self.assertEqual(gateway._rfl_entry_mdi({"x": None, "y": 2.0}), "G90 G0 Y2.0000")

    def test_reached_with_g5x_offset(self):
        use(self, stat=_Stat())
        work_frame(current().stat, g5x_offset=(100.0, 50.0) + (0.0,) * 7)
        current().stat.position = (112.5, 47.0, 0.0)
        ok, why = gateway._rfl_entry_reached({"x": 12.5, "y": -3.0}, "mm")
        self.assertTrue(ok, why)
        # off by 5mm in Y → refused
        current().stat.position = (112.5, 42.0, 0.0)
        ok, why = gateway._rfl_entry_reached({"x": 12.5, "y": -3.0}, "mm")
        self.assertFalse(ok)
        self.assertIn("Y", why)

    def test_reached_in_the_work_system_and_not_beside_it(self):
        """LinuxCNC's order (Codex R847 MT-I363): G92 added, turned, then G5x
        and the tool's offset. X10 Y0 with G92 X1 Y2, turned by 90 degrees."""
        use(self, stat=_Stat())
        st, entry = current().stat, {"x": 10.0, "y": 0.0}
        work_frame(st, g5x_offset=(100.0, 50.0) + (0.0,) * 7, g92_offset=(1.0, 2.0) + (0.0,) * 7,
                   tool_offset=(3.0, 4.0, 45.0) + (0.0,) * 6, rotation_xy=90.0)
        there = (100.0 - 2.0 + 3.0, 50.0 + 11.0 + 4.0, 0.0)
        st.position = there
        self.assertEqual(gateway._rfl_entry_reached(entry, "mm"), (True, ""))
        for turn in (0.0, -90.0, 96.0):
            st.rotation_xy = turn
            self.assertFalse(gateway._rfl_entry_reached(entry, "mm")[0], turn)
        st.rotation_xy = 90.0
        for axis, other, i in (("x", "y", 1), ("y", "x", 0)):        # work X lies along machine Y here
            st.position = tuple(v + 5.0 * (k == i) for k, v in enumerate(there))
            self.assertFalse(gateway._rfl_entry_reached({axis: entry[axis]}, "mm")[0], axis)
            self.assertTrue(gateway._rfl_entry_reached({other: entry[other]}, "mm")[0], other)

    def test_nothing_is_reached_in_a_work_system_not_read(self):
        use(self, stat=_Stat())
        st, entry = current().stat, {"x": 10.0, "y": 0.0}
        st.position = (10.0, 0.0, 0.0)
        vectors = (None, (), (0.0,), (0.0, math.nan), (None,) * 9)
        for name, bad in {"tool_in_spindle": (None, -1, 5.0, True), "g5x_index": (None,), "rotation_xy": (None, math.nan), "g5x_offset": vectors,
                          "program_units": (None, 0, 4, 2.0, "mm"),
                          "g92_offset": vectors, "tool_offset": vectors}.items():
            for value in bad:
                with self.subTest(name=name, value=value):
                    work_frame(st, **{name: value})
                    self.assertEqual(gateway._rfl_entry_reached(entry, "mm"), (False, gateway._RFL_FRAME_UNREAD))
        work_frame(st)
        self.assertEqual(gateway._rfl_entry_reached(entry, "mm"), (True, ""))

    def test_reached_in_the_unit_in_effect(self):
        """Codex R849 MT-I367: the numbers are the program's, the place is in
        the machine's unit."""
        use(self, stat=_Stat())
        st, entry = current().stat, {"x": 1.0, "y": 2.0}
        for units, mu, scale in ((1, "mm", 25.4), (2, "mm", 1.0), (3, "mm", 10.0), (1, "in", 1.0), (2, "in", 1 / 25.4)):
            with self.subTest(program=units, machine=mu):
                work_frame(st, program_units=units)
                st.position = (scale, 2 * scale, 0.0)
                self.assertEqual(gateway._rfl_entry_reached(entry, mu), (True, ""))
                st.position = (scale, 2 * scale + 0.6, 0.0)
                self.assertFalse(gateway._rfl_entry_reached(entry, mu)[0])

    def test_the_unit_is_the_one_in_effect_or_the_one_named(self):
        use(self, stat=_Stat())
        frames = {}
        for unit in (1, 2, 3):
            work_frame(current().stat, program_units=unit)
            frames[unit] = gateway._rfl_frame()
        for was in frames:
            for now in frames:
                for word, means in ((None, was), ("G20", 1), ("G21", 2)):
                    for measured in (False, True):
                        with self.subTest(was=was, now=now, word=word, measured=measured):
                            self.assertEqual(gateway._rfl_frame_refusal(frames[now], frames[was], None, measured, word),
                                             None if now == means else gateway._RFL_UNIT_CHANGED)

    def test_what_a_run_from_line_holds(self):
        """The ONE hold (Codex R848): each fact, changed alone, by what the
        line in between may change — nothing, a named system that is active
        already, one it switches to, the measurement."""
        use(self, stat=_Stat())
        st = current().stat

        def frame(**over):
            work_frame(st, **over)
            return gateway._rfl_frame()

        def z(v):
            return (0.0, 0.0, v) + (0.0,) * 6
        base = dict(tool_in_spindle=5, tool_offset=z(45.0))
        held = frame(**base)
        tool, sys, none = gateway._RFL_TOOL_CHANGED, gateway._RFL_FRAME_CHANGED, None
        #                                      nothing G54   G55 (gone there)  measured
        for name, over, *whys in (
                ("nothing", {},                    none, none, sys, none),
                ("number", {"tool_in_spindle": 6}, tool, tool, tool, none),
                ("length", {"tool_offset": z(70.0)}, tool, tool, tool, none),
                ("G92 in Z", {"g92_offset": z(10.0)}, sys, sys, sys, sys),
                ("G5x in Z", {"g5x_offset": z(10.0)}, sys, sys, none, sys),
                ("turned", {"rotation_xy": 90.0},  sys, sys, none, sys),
                ("fixture", {"g5x_index": 2},      sys, sys, none, sys)):
            for why, (wcs, there, measured) in zip(whys, ((None, {}, False), ("G54", {}, False),
                                                          ("G55", {} if name == "nothing" else {"g5x_index": 2}, False), (None, {}, True))):
                with self.subTest(changed=name, wcs=wcs, measured=measured):
                    now = frame(**{**base, **there, **over})
                    self.assertEqual(gateway._rfl_frame_refusal(now, held, wcs, measured), why)
        self.assertEqual(gateway._rfl_frame_refusal(None, held), gateway._RFL_FRAME_UNREAD)


class TestRflSequenceEntry(_SeqHarness):
    async def test_entry_positions_then_runs(self):
        current().stat.position = (12.5, -3.0, -100.0)   # below safe height → retract sent
        current().stat._script = [{}, {}, {"position": (12.5, -3.0, 0.0)}]
        current().stat.g5x_offset = (0.0,) * 9
        current().stat.g92_offset = (0.0,) * 9
        await gateway._rfl_sequence(50, pre_tool=0, safe_z=True,
                                    spindle_dir=None, spindle_speed=0,
                                    entry={"x": 12.5, "y": -3.0, "wcs": None, "units": None})
        self.assertEqual(self.mdi_calls, ["G53 G0 Z0", "G90 G0 X12.5000 Y-3.0000"])
        self.assertEqual(len(self.auto_run_calls), 1)
        self.assertEqual(gw_start._rfl_status["phase"], "running")

    async def test_no_known_unit_no_move(self):
        """Whether the machine got there is judged in its unit (Codex R837
        MT-I342): asked for before anything moves — before the tool's
        measurement and the retract too, not only before the entry move."""
        current().stat.position = (12.5, -3.0, -10.0)                  # below the top: the retract would move
        gw_facts._declared_linear_unit = lambda: None
        await gateway._rfl_sequence(50, pre_tool=5, safe_z=True, spindle_dir=None, spindle_speed=0,
                                    entry={"x": 12.5, "y": -3.0, "wcs": None, "units": None})
        self.assertEqual((self.mdi_calls, self.auto_run_calls), ([], []))
        self.assertEqual((gw_start._rfl_status["phase"], gw_start._rfl_status["error"]),
                         ("positioning_failed", "Machine unit not read — set [TRAJ] LINEAR_UNITS"))

    async def test_a_start_with_no_entry_move_needs_no_unit(self):
        gw_facts._declared_linear_unit = lambda: self.fail("asked for a unit nothing is judged in")
        for entry in (None, {"x": None, "y": None, "wcs": None, "units": None}):
            with self.subTest(entry=entry):
                self.auto_run_calls.clear()
                await gateway._rfl_sequence(50, pre_tool=0, safe_z=False, spindle_dir=None, spindle_speed=0,
                                            entry=entry)
                self.assertEqual(len(self.auto_run_calls), 1, gw_start._rfl_status)

    async def test_an_entry_position_that_is_no_number_blocks_the_start(self):
        for x in (math.nan, math.inf):
            with self.subTest(x=x):
                current().stat.position = (x, -3.0, 0.0)
                current().stat.g5x_offset = current().stat.g92_offset = (0.0,) * 9
                await gateway._rfl_sequence(50, pre_tool=0, safe_z=True, spindle_dir=None, spindle_speed=0,
                                            entry={"x": 12.5, "y": -3.0, "wcs": None, "units": None})
                self.assertEqual((self.auto_run_calls, gw_start._rfl_status["phase"]), ([], "positioning_failed"))

    async def test_entry_position_mismatch_blocks_start(self):
        current().stat.position = (99.0, -3.0, 0.0)   # abort left X short
        current().stat.g5x_offset = (0.0,) * 9
        current().stat.g92_offset = (0.0,) * 9
        await gateway._rfl_sequence(50, pre_tool=0, safe_z=True,
                                    spindle_dir=None, spindle_speed=0,
                                    entry={"x": 12.5, "y": -3.0, "wcs": None, "units": None})
        self.assertEqual(self.auto_run_calls, [])
        self.assertEqual(gw_start._rfl_status["phase"], "positioning_failed")
        self.assertIn("expected 12.500", gw_start._rfl_status["error"])


class TestRflSequenceBinding(_SeqHarness):
    """Codex R16 XZ-07: the sequence runs for minutes (the measurement alone)
    — the program Run from line was confirmed on must still be the loaded
    one, unchanged on disk, before every step that moves; and an abort from
    any client ends it (it is no in-flight handler _preempt_inflight saw)."""

    def setUp(self):
        super().setUp()
        self._orig_program = gw_state._status_runtime.program
        self.fresh_program()

    def fresh_program(self):
        """A loaded, unchanged program — per case, without re-patching
        (a second super().setUp() would record the fakes as originals)."""
        import tempfile
        import time as _time
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.prog = os.path.join(tmp.name, "a.ngc")
        with open(self.prog, "w") as f:
            f.write("T5 M600\nG0 X10 Y20\nG1 X11\nM2\n")
        self.program = gw_state._status_runtime.program = gateway._status_runtime_mod.LoadedProgram()
        self.program.update(None, True, _time.monotonic())
        load_program(self.program, self.prog)
        current().stat.tool_in_spindle = 5
        current().stat.tool_offset = (0, 0, 45.7, 0, 0, 0, 0, 0, 0)
        current().stat.position = (0.0, 0.0, -100.0)

    def tearDown(self):
        gw_state._status_runtime.program = self._orig_program
        super().tearDown()

    async def test_a_program_change_during_the_measurement_starts_nothing(self):
        def load_other():
            other = self.prog + ".b.ngc"
            with open(other, "w") as f:
                f.write("T8 M600\nG0 X80 Y90\nM2\n")
            load_program(self.program, other)

        def rewrite():
            with open(self.prog, "a") as f:
                f.write("(edited)\n")

        def rewrite_keeping_size_and_mtime():
            # Codex R17 XZ-07: a stat is no text identity — timestamps can be
            # preserved (and a write inside one kernel tick keeps them).
            st = os.stat(self.prog)
            with open(self.prog, "r+") as f:
                f.write("T8")
            os.utime(self.prog, ns=(st.st_atime_ns, st.st_mtime_ns))

        for change in (load_other, rewrite, rewrite_keeping_size_and_mtime):
            with self.subTest(change=change.__name__):
                self.fresh_program()
                identity = self.bound()
                self.mdi_calls.clear()
                self.auto_run_calls.clear()

                async def step(text, timeout_s, change=change, began=None, admit=None):
                    if began is not None:
                        began()   # the line goes out
                    self.mdi_calls.append(text)
                    if text == "T5 M600":
                        change()
                    return True, ""
                gateway._rfl_mdi_step = step
                await gateway._rfl_sequence(4, pre_tool=5, safe_z=True, spindle_dir=None,
                                            spindle_speed=0, program=identity)
                self.assertEqual(self.auto_run_calls, [])
                self.assertEqual(self.mdi_calls, ["T5 M600"], "no flag, no retract, no start")
                self.assertEqual(gw_start._rfl_status["phase"], "program_changed")
                self.assertFalse(gw_start._rfl_busy())

    def bound(self):
        """What the handler binds the sequence to: the path and the text's
        fingerprint (Codex R17 XZ-07)."""
        return (self.prog, gateway.program_source(self.prog))

    async def test_a_republish_without_a_text_change_keeps_it_going(self):
        # The pre-measurement changes the TLO — the preview re-parses and its
        # version moves on; the text did not change, the run goes on.
        async def step(text, timeout_s, began=None, admit=None):
            if began is not None:
                began()   # the line goes out
            self.mdi_calls.append(text)
            if text == "T5 M600":
                gw_state._bulk.preview_version += 1
            return True, ""
        gateway._rfl_mdi_step = step
        current().stat._script = [{}, {}, {}, {"position": (0.0, 0.0, 0.0)}]
        await gateway._rfl_sequence(4, pre_tool=5, safe_z=True, spindle_dir=None,
                                    spindle_speed=0, program=self.bound())
        self.assertEqual(len(self.auto_run_calls), 1)
        self.assertEqual(gw_start._rfl_status["phase"], "running")

    def edit(self):
        with open(self.prog, "a") as f:
            f.write("(edited)\n")

    async def test_a_program_changed_while_the_height_is_read_moves_nothing(self):
        # Codex R845 MT-I358: the text is read behind the wait, not before it
        real, looks = gateway._rfl_z_commanded, []

        async def height():
            looks.append(1)
            out = await real()
            self.edit()
            return out
        identity = self.bound()
        with unittest.mock.patch.object(gateway, "_rfl_z_commanded", height):
            await gateway._rfl_sequence(4, pre_tool=0, safe_z=True, spindle_dir=None, spindle_speed=0, program=identity)
        self.assertEqual((len(looks), self.mdi_calls, self.auto_run_calls), (1, [], []))
        self.assertEqual(gw_start._rfl_status["phase"], "program_changed")

    async def test_a_program_changed_while_an_on_is_waited_for_starts_nothing(self):
        # …at every step that waits for it: before the flag, the retract, the entry, the start
        steps = ["T5 M600", "#3116=5", "G53 G0 Z0"]
        for n in range(1, len(steps) + 1):
            with self.subTest(after=steps[n - 1]):
                self.fresh_program()
                identity = self.bound()
                self.mdi_calls.clear()
                self.auto_run_calls.clear()
                current().stat._script = [{}, {}, {}, {"position": (0.0, 0.0, 0.0)}]
                left = [3]

                def coming(n=n, left=left):
                    if len(self.mdi_calls) != n or not left[0]:
                        return False
                    left[0] -= 1
                    if left[0] == 1:
                        self.edit()                 # in the middle of the wait
                    return True
                with unittest.mock.patch.object(gw_state, "_comp_coming", coming):
                    await gateway._rfl_sequence(4, pre_tool=5, safe_z=True, spindle_dir=None, spindle_speed=0, program=identity)
                if gw_start._rfl_flag_task is not None:
                    await asyncio.wait_for(gw_start._rfl_flag_task, 2)
                self.assertEqual((left, self.mdi_calls, self.auto_run_calls), ([0], steps[:n] + ["#3116=0"] * (n > 1), []))
                self.assertEqual(gw_start._rfl_status["phase"], "program_changed")

    async def test_the_unchanged_program_runs(self):
        identity = self.bound()
        current().stat._script = [{}, {}, {}, {"position": (0.0, 0.0, 0.0)}]
        await gateway._rfl_sequence(4, pre_tool=5, safe_z=True, spindle_dir=None,
                                    spindle_speed=0, program=identity)
        self.assertEqual(self.mdi_calls, ["T5 M600", "#3116=5", "G53 G0 Z0"])
        self.assertEqual(len(self.auto_run_calls), 1)

    async def test_an_abort_from_any_client_ends_the_sequence(self):
        started, hold = asyncio.Event(), asyncio.Event()

        async def step(text, timeout_s, began=None, admit=None):
            if began is not None:
                began()   # the line goes out
            self.mdi_calls.append(text)
            started.set()
            await hold.wait()
            return True, ""
        gateway._rfl_mdi_step = step
        task = asyncio.ensure_future(gateway._rfl_sequence(
            4, pre_tool=5, safe_z=True, spindle_dir=None, spindle_speed=0,
            program=self.bound()))
        gw_start._rfl_task = task
        await started.wait()
        gateway._preempt_inflight(by="abort", from_client=99)
        done, _ = await asyncio.wait({task}, timeout=2)
        self.assertTrue(done, "the abort did not end the sequence")
        self.assertTrue(task.cancelled())
        self.assertEqual(self.mdi_calls, ["T5 M600"])
        self.assertEqual(self.auto_run_calls, [])
        self.assertEqual(gw_start._rfl_status["phase"], "aborted")
        self.assertFalse(gw_start._rfl_busy())


class TestRflLifecycle(_SeqHarness):
    """Codex R17 XZ-10: the latch and the end report follow the TASK — a
    cancel before the first step never entered the body's finally, and a
    second abort during the #3116 clear skipped every release after it: the
    latch stayed set, load/unload and every later sequence were refused."""

    def setUp(self):
        super().setUp()
        current().stat.tool_in_spindle = 5
        current().stat.tool_offset = (0, 0, 45.7, 0, 0, 0, 0, 0, 0)
        current().stat.position = (0.0, 0.0, -100.0)
        self.cleared = []

    def start(self):
        return gateway._rfl_start(4, 5, True, None, 0)

    async def settle(self):
        for _ in range(200):
            if not gw_start._rfl_busy():
                return
            await asyncio.sleep(0.01)
        self.fail("the run-from-line latch stayed set")

    def blocking_steps(self, *, clear=None):
        """MDI steps: the measurement and the flag go through, the retract
        blocks until cancelled; the clear runs `clear` (default: completes)."""
        self.retracting = asyncio.Event()

        async def step(text, timeout_s, began=None, admit=None):
            if began is not None:
                began()   # the line goes out
            self.mdi_calls.append(text)
            if text == "G53 G0 Z0":
                self.retracting.set()
                await asyncio.Event().wait()
            if text == "#3116=0":
                if clear is not None:
                    await clear()
                self.cleared.append(text)
            return True, ""
        gateway._rfl_mdi_step = step

    async def test_an_abort_before_the_first_step(self):
        task = self.start()
        gateway._preempt_inflight(by="abort", from_client=1)   # same tick: the body never ran
        await self.settle()
        self.assertTrue(task.cancelled())
        self.assertEqual((self.mdi_calls, self.auto_run_calls), ([], []))
        self.assertEqual(gw_start._rfl_status["phase"], "aborted")
        self.assertIsNone(gw_start._rfl_task)

    async def test_one_abort_during_the_retract(self):
        self.blocking_steps()
        self.start()
        await asyncio.wait_for(self.retracting.wait(), 2)
        gateway._preempt_inflight(by="abort", from_client=1)
        await self.settle()
        self.assertEqual(self.mdi_calls, ["T5 M600", "#3116=5", "G53 G0 Z0", "#3116=0"])
        self.assertEqual(self.cleared, ["#3116=0"])
        self.assertEqual(self.auto_run_calls, [])
        self.assertEqual(gw_start._rfl_status["phase"], "aborted")
        self.assertFalse(gw_start._skip_flag_unknown, "known clear once the clear was taken")

    async def test_an_abort_while_the_flag_is_being_set_still_clears_it(self):
        # Codex R18 XZ-11 (abort_during_flag_completion): #3116=5 was sent
        # and the step waited for the interpreter when the abort came. The
        # sequence counted the flag as armed only after that wait, so its
        # finally cleared nothing — the flag stayed 5, unreported, and the
        # next Cycle Start ran with it.
        setting = asyncio.Event()

        async def step(text, timeout_s, began=None, admit=None):
            if began is not None:
                began()   # the line goes out
            self.mdi_calls.append(text)
            if text == "#3116=5":
                setting.set()
                await asyncio.Event().wait()
            if text == "#3116=0":
                self.cleared.append(text)
            return True, ""
        gateway._rfl_mdi_step = step
        self.start()
        await asyncio.wait_for(setting.wait(), 2)
        gateway._preempt_inflight(by="abort", from_client=1)
        await self.settle()
        self.assertEqual(self.mdi_calls, ["T5 M600", "#3116=5", "#3116=0"])
        self.assertEqual(self.cleared, ["#3116=0"])
        self.assertEqual(self.auto_run_calls, [])
        self.assertEqual(gw_start._rfl_status["phase"], "aborted")
        self.assertFalse(gw_start._skip_flag_unknown)

    async def test_the_flag_stays_unknown_after_the_sequences_own_start(self):
        # o<450> consumes it in the run-from-line skim, which an abort can
        # cut short: the next start clears it first.
        current().stat.position = (0.0, 0.0, 0.0)   # already at safe height
        await self.start()
        self.assertEqual(self.mdi_calls, ["T5 M600", "#3116=5"])
        self.assertEqual(self.auto_run_calls, [(linuxcnc.AUTO_RUN, 4)])
        self.assertEqual(gw_start._rfl_status["phase"], "running")
        self.assertTrue(gw_start._skip_flag_unknown)

    async def test_a_second_abort_during_the_flag_clear(self):
        clearing, release = asyncio.Event(), asyncio.Event()

        async def clear():
            clearing.set()
            await release.wait()
        self.blocking_steps(clear=clear)
        self.start()
        await asyncio.wait_for(self.retracting.wait(), 2)
        gateway._preempt_inflight(by="abort", from_client=1)
        await asyncio.wait_for(clearing.wait(), 2)
        gateway._preempt_inflight(by="abort", from_client=2)
        await asyncio.sleep(0.05)
        self.assertTrue(gw_start._rfl_busy(), "no new sequence while the old flag is being cleared")
        release.set()
        await self.settle()
        self.assertEqual(self.cleared, ["#3116=0"], "the second abort did not cut the clear short")
        self.assertEqual(self.auto_run_calls, [])
        self.assertEqual(gw_start._rfl_status["phase"], "aborted")

    async def test_a_failing_flag_clear_is_told_and_releases(self):
        async def clear():
            raise RuntimeError("machine off")
        self.blocking_steps(clear=clear)
        self.start()
        await asyncio.wait_for(self.retracting.wait(), 2)
        gateway._preempt_inflight(by="estop", from_client=1)
        await self.settle()
        self.assertEqual(self.cleared, [])
        self.assertEqual(gw_start._rfl_status["phase"], "flag_clear_failed")
        self.assertFalse(gw_start._rfl_status["ok"])
        self.assertIn("#3116", gw_start._rfl_status["error"])
        self.assertTrue(gw_start._skip_flag_unknown, "the next start clears it first")

    async def test_the_flag_clear_waits_until_the_abort_stopped_the_interpreter(self):
        # Live 2026-09-27 (R17 check): the clear ran the instant the sequence
        # was cancelled — the aborted positioning move still ran, the MDI was
        # refused ("MDI command in progress"), #3116 stayed armed and the next
        # pre-measurement of that tool was skipped (2.2 s, no probe trip).
        seen = []

        async def clear():
            seen.append(current().stat.interp_state)
            if current().stat.interp_state != linuxcnc.INTERP_IDLE:
                raise AssertionError("MDI command in progress — command rejected")
        self.blocking_steps(clear=clear)
        self.start()
        await asyncio.wait_for(self.retracting.wait(), 2)
        current().stat.interp_state = linuxcnc.INTERP_READING    # the aborted move still runs
        gateway._preempt_inflight(by="abort", from_client=1)
        await asyncio.sleep(0.4)
        current().stat.interp_state = linuxcnc.INTERP_IDLE       # the abort took effect
        await self.settle()
        self.assertEqual(seen, [linuxcnc.INTERP_IDLE], "cleared only once the interpreter was idle")
        self.assertEqual(self.cleared, ["#3116=0"])
        self.assertEqual(gw_start._rfl_status["phase"], "aborted")

    async def test_a_moment_of_idle_before_the_abort_lands_is_not_trusted(self):
        # The interpreter reads idle for an instant between two blocks (or
        # before task handled the abort): the clear waits for an idle that
        # holds, not for the first idle sample.
        stages = []
        self.stage = "early"

        async def clear():
            stages.append(self.stage)
        self.blocking_steps(clear=clear)
        self.start()
        await asyncio.wait_for(self.retracting.wait(), 2)
        current().stat.interp_state = linuxcnc.INTERP_IDLE
        gateway._preempt_inflight(by="abort", from_client=1)
        await asyncio.sleep(0.1)
        current().stat.interp_state = linuxcnc.INTERP_READING     # it was still running
        await asyncio.sleep(0.4)
        self.stage = "late"
        current().stat.interp_state = linuxcnc.INTERP_IDLE
        await self.settle()
        self.assertEqual(stages, ["late"])

    async def test_a_machine_that_went_off_is_told_not_waited_for(self):
        self.blocking_steps()
        self.start()
        await asyncio.wait_for(self.retracting.wait(), 2)
        current().stat.task_state = linuxcnc.STATE_ESTOP
        gateway._preempt_inflight(by="estop", from_client=1)
        await self.settle()
        self.assertEqual(self.cleared, [], "no MDI with the machine off")
        self.assertEqual(gw_start._rfl_status["phase"], "flag_clear_failed")
        self.assertIn("#3116", gw_start._rfl_status["error"])

    async def test_an_old_task_never_releases_a_newer_one(self):
        old = self.start()
        gateway._preempt_inflight(by="abort", from_client=1)
        await self.settle()
        self.blocking_steps()
        new = self.start()
        old_status = dict(gw_start._rfl_status)
        gw_start._rfl_finished(old)                  # a late callback of the old task
        self.assertIs(gw_start._rfl_task, new)
        self.assertEqual(gw_start._rfl_status, old_status)
        self.assertTrue(gw_start._rfl_busy())
        new.cancel()
        await self.settle()
