"""G30's stored tool-change position (operator point P4, Codex R21–R24).

A read or a write is CONFIRMED only by a fresh parameter file: task_plan_synch
answered RCS_DONE AND the file's inode changed (save_parameters writes .new,
links the old file as .bak and renames — a failed open or rename keeps the
inode, and synch still answers RCS_DONE) AND every value is there. The
gateway's own writers of that file are serialised with the whole sequence
(_var_file_lock), a cancelled writer holds the lock to its end, and the
display route shows a missing row as None, never 0.0.

The task double below stands in for LinuxCNC's interpreter and task: an MDI
that assigns `#N=v` words, and a synch that saves like save_parameters — or
does not. Real handlers, real _cmd_blocking, real files in a tempdir.
"""
import asyncio
import os
import tempfile
import threading
import time
import unittest
import unittest.mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()   # MUST precede `import gateway`
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_params  # noqa: E402
import gw_zeros  # noqa: E402
import gw_g30  # noqa: E402
import link_fixture  # noqa: E402
from link_fixture import connect_fake, current, use  # noqa: E402
from gateway_util import read_var_snapshot, g30_window_refusal  # noqa: E402

XYZAC = 0b101111          # X Y Z A C (canonical bits 0 1 2 3 5)
CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest
PARAMS = {5181: 100.0, 5182: 0.0, 5183: -26.275, 5184: 0.0, 5185: 0.0, 5186: 0.0,
          5187: 0.0, 5188: 0.0, 5189: 0.0, 3100: 150.0}


def _run(coro):
    return asyncio.run(coro)


class _Task:
    """LinuxCNC's task + interpreter for these tests (the CMD object)."""

    def __init__(self, path, params):
        self.path, self.params = path, dict(params)
        self.calls = []
        self.synch_saves = True      # save_parameters publishes a new file
        self.synch_rc = 1            # RCS_DONE
        self.mdi_rc = 1
        self.mdi_takes = True        # the interpreter assigns the words
        self.block = None            # (event_entered, event_release) inside a call
        self._last = 1
        self.serial = 0

    def save(self):
        """save_parameters: <file>.new, unlink .bak, link file → .bak, rename."""
        new, bak = self.path + ".new", self.path + ".bak"
        with open(new, "w") as f:
            for k in sorted(self.params):
                f.write(f"{k}\t{self.params[k]:f}\n")
        if os.path.exists(bak):
            os.unlink(bak)
        os.link(self.path, bak)
        os.rename(new, self.path)

    def _maybe_block(self, name):
        if self.block and self.block[0] == name:
            self.block[1].set()
            self.block[2].wait(5)

    def mode(self, m):
        """emctaskmain.cc EMC_TASK_SET_MODE + emctask.cc emcTaskSetMode:
        leaving AUTO with the interpreter busy is refused; a switch to MDI or
        AUTO — AUTO again too — runs emcTaskAbort (a program in AUTO is
        aborted: recorded) and emcTaskPlanSynch (save_parameters)."""
        self.serial += 1
        self.calls.append(("mode", m))
        st = current().stat
        busy = getattr(st, "interp_state", linuxcnc.INTERP_IDLE) != linuxcnc.INTERP_IDLE
        if getattr(st, "task_mode", None) == linuxcnc.MODE_AUTO and busy and m != linuxcnc.MODE_AUTO:
            self._last = 1          # an operator error; the command itself is done
            return 0
        if m in (linuxcnc.MODE_MDI, linuxcnc.MODE_AUTO):
            if busy:
                self.calls.append(("aborted",))
                st.interp_state = linuxcnc.INTERP_IDLE
            if self.synch_saves:
                self.save()
        st.task_mode = m
        self._last = 1
        return 0

    def mdi(self, text):
        self.serial += 1
        self.calls.append(("mdi", text))
        self._maybe_block("mdi")
        if self.mdi_takes:
            for word in text.split():
                n, v = word[1:].split("=")
                self.params[int(n)] = float(v)
        self._last = self.mdi_rc

    def task_plan_synch(self):
        self.serial += 1
        self.calls.append(("synch",))
        self._maybe_block("synch")
        st = current().stat
        if (getattr(st, "task_state", None) == linuxcnc.STATE_ON
                and getattr(st, "task_mode", None) == linuxcnc.MODE_AUTO):
            # "can't do that (EMC_TASK_PLAN_SYNCH) in auto mode with the
            # interpreter idle" (emctaskmain.cc; every AUTO state refuses it)
            self._last = 3
            return
        if self.synch_saves:
            self.save()
        self._last = self.synch_rc

    def wait_complete(self, *_a):
        return self._last

    def names(self):
        return [c[0] for c in self.calls]


class _G30Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "sim.var")
        self.task = _Task(self.path, PARAMS)
        with open(self.path, "w") as f:           # the file as of the last synch
            for k in sorted(PARAMS):
                f.write(f"{k}\t{PARAMS[k]:f}\n")
        self.task.save()                          # a .bak exists, like after any synch
        self.addCleanup(lambda: (setattr(gw_link, "_cmd_lock", None), setattr(gw_params, "_var_file_lock", None)))
        gw_link._cmd_lock = gw_params._var_file_lock = None
        connect_fake(self, cmd=self.task)
        # on, homed, idle and standing on the controller's own read: set_g30
        # judges its class there at the switch and the write (3b-2 B)
        from test_button_gates import controller_reads
        controller_reads(current().stat)
        current().stat.axis_mask = XYZAC
        current().stat.task_mode = linuxcnc.MODE_MDI
        current().stat.interp_state = linuxcnc.INTERP_IDLE
        current().stat.position = (10.0, 20.0, -5.0, 725.0, 0.0, -370.0, 0.0, 0.0, 0.0)
        current().stat.inpos, current().stat.current_vel = True, 0.0     # the machine stands
        from reader_fixture import COMP_OFF, ReaderStandIn
        ReaderStandIn(self, gateway, COMP_OFF)      # a machine that can tilt: known to be off
        for name, value in (("_resolve_var_file_path", lambda: self.path),
                            ("_g30_limits", lambda: {"X": (-250.0, 250.0), "Y": (-70.0, 70.0),
                                                     "Z": (-400.0, 0.0), "A": (-100.0, 50.0)}),
                            ("_g30_wrapped", lambda: {"C"})):
            p = unittest.mock.patch.object(link_fixture.home(name), name, value)
            p.start()
            self.addCleanup(p.stop)

    def send(self, msg, **status):
        from test_command_dispatch import _payload
        gw_state._shared_status = _payload(**{"inpos": True, "current_vel": 0.0, **status})
        return _run(gateway.handle_command(msg, True))

    def stored(self):
        return {"X": 100.0, "Y": 0.0, "Z": -26.275, "A": 0.0, "C": 0.0}

    def file(self, n):
        return read_var_snapshot(self.path, [str(n)])[1][str(n)]


class TestG30Write(_G30Case):
    def test_a_confirmed_write_synchs_writes_synchs_and_reads_back(self):
        r = self.send({"cmd": "set_g30", "values": {"x": 120.0, "z": -30.0}, "based_on": self.stored()})
        self.assertEqual(r["ok"], True, r)
        self.assertEqual(r["confirmed"], True)
        self.assertEqual((r["values"]["X"], r["values"]["Z"]), (120.0, -30.0))
        self.assertEqual(self.task.names(), ["synch", "mdi", "synch"])
        self.assertEqual(self.task.calls[1], ("mdi", "#5181=120.000000 #5183=-30.000000"))
        self.assertEqual((self.file(5181), self.file(5183)), (120.0, -30.0))
        self.assertNotIn("open_axes", r)

    def test_the_class_closed_during_the_synch_writes_nothing(self):
        # 3b-2 B: g30Write on a current read after the awaited synch — the
        # machine went unhomed meanwhile (the published snapshot says homed)
        synch = self.task.task_plan_synch

        def synch_then_unhomed():
            synch()
            current().stat.homed = (0,) * 16
        self.task.task_plan_synch = synch_then_unhomed
        from test_button_gates import closing_at_thread_read
        count, patch = closing_at_thread_read(0, lambda: None)
        with patch:
            r = self.send({"cmd": "set_g30", "values": {"x": 120.0}, "based_on": self.stored()})
        self.assertEqual(count[0], 1, "only the read's own synch: refused before any write of its own")
        self.assertEqual((r["ok"], r["confirmed"], r["values"]["X"]), (False, True, 100.0), r)
        self.assertEqual(r["error"], gw_state._controller_gate_refusal("g30Write", True))
        self.assertEqual(self.task.names(), ["synch"], "no switch, no values")

    def _unhomed(self):
        current().stat.homed = (0,) * 16

    def test_the_class_closed_at_the_switchs_own_admit(self):
        # 3b-2 B: from MANUAL the switch to MDI is admitted in its own thread
        from test_button_gates import closing_at_thread_read
        current().stat.task_mode = linuxcnc.MODE_MANUAL
        # decision 1 is the read's own synch, 2 the switch
        count, patch = closing_at_thread_read(2, self._unhomed)
        with patch:
            r = self.send({"cmd": "set_g30", "values": {"x": 120.0}, "based_on": self.stored()},
                          task_mode=linuxcnc.MODE_MANUAL)
        self.assertEqual(count[0], 2)
        self.assertEqual((r["ok"], r["error"]), (False, gw_state._controller_gate_refusal("g30Write", True)), r)
        self.assertEqual(self.task.names(), ["synch"], "no switch, no values")

    def test_the_class_closed_at_the_writes_own_admit(self):
        from test_button_gates import closing_at_thread_read
        current().stat.task_mode = linuxcnc.MODE_MANUAL
        # decision 1 is the read's own synch, 2 the switch, 3 the #518x line
        count, patch = closing_at_thread_read(3, self._unhomed)
        with patch:
            r = self.send({"cmd": "set_g30", "values": {"x": 120.0}, "based_on": self.stored()},
                          task_mode=linuxcnc.MODE_MANUAL)
        self.assertEqual(count[0], 3)
        self.assertEqual((r["ok"], r["error"]), (False, gw_state._controller_gate_refusal("g30Write", True)), r)
        self.assertEqual(self.task.names(), ["synch", "mode"], "the switch went out, no #518x line")
        self.assertEqual(self.file(5181), 100.0)

    def test_a_synch_that_publishes_no_new_file_proves_nothing(self):
        # Codex R22 OP22-01: synch answers RCS_DONE even when save_parameters
        # failed; the old file is still readable — its 100 is no proof.
        self.task.synch_saves = False
        r = self.send({"cmd": "set_g30", "values": {"x": 120.0}, "based_on": self.stored()})
        self.assertEqual(r, {"ok": False, "confirmed": False, "error": "G30 not confirmed — parameters not saved"})
        self.assertNotIn("mdi", self.task.names(), "nothing written on an unproven basis")

    def test_a_value_the_interpreter_changed_meanwhile_is_a_conflict(self):
        # Codex R22's 10/20/30: the draft is based on 100 (the old file), the
        # interpreter holds 90 — the fresh file says so, nothing is written.
        self.task.params[5181] = 90.0
        r = self.send({"cmd": "set_g30", "values": {"x": 120.0}, "based_on": self.stored()})
        self.assertEqual(r["error"], "G30 changed meanwhile — reload")
        self.assertEqual((r["confirmed"], r["values"]["X"]), (True, 90.0))
        self.assertEqual(self.task.names(), ["synch"])

    def test_the_second_synch_must_publish_too(self):
        def synch_once():
            self.task.serial += 1
            self.task.calls.append(("synch",))
            if sum(1 for c in self.task.calls if c[0] == "synch") == 1:
                self.task.save()
            self.task._last = 1
        self.task.task_plan_synch = synch_once
        r = self.send({"cmd": "set_g30", "values": {"x": 120.0}, "based_on": self.stored()})
        self.assertEqual(r, {"ok": False, "confirmed": False, "error": "G30 not confirmed — parameters not saved"})
        self.assertIn("mdi", self.task.names())

    def test_a_refused_mdi_or_synch_is_not_confirmed(self):
        for attr, value, error in (("mdi_rc", 3, "LinuxCNC did not take the G30 values"),
                                   ("synch_rc", 3, "G30 not confirmed — LinuxCNC did not synch"),
                                   ("synch_rc", -1, "G30 not confirmed — LinuxCNC did not synch")):
            with self.subTest(attr=attr, rc=value):
                self.task = _Task(self.path, self.task.params)
                use(self, cmd=self.task)
                setattr(self.task, attr, value)
                r = self.send({"cmd": "set_g30", "values": {"x": 121.0}, "based_on":
                               {**self.stored(), "X": self.file(5181)}})
                self.assertEqual((r["ok"], r["confirmed"], r["error"]), (False, False, error))

    def test_a_value_read_back_differently_is_not_confirmed(self):
        self.task.mdi_takes = False
        r = self.send({"cmd": "set_g30", "values": {"x": 120.0}, "based_on": self.stored()})
        self.assertEqual((r["ok"], r["confirmed"], r["error"]), (False, False, "G30 not confirmed — X read back differently"))

    def test_out_of_the_window_is_refused_before_anything_moves(self):
        for values, error in (({"z": 5.0}, "G30 Z 5 outside -400…0 — not saved"),
                              ({"b": 1.0}, "B is not an axis of this machine")):
            with self.subTest(values=values):
                r = self.send({"cmd": "set_g30", "values": values, "based_on": {"Z": -26.275, "B": 0.0}})
                self.assertEqual(r, {"ok": False, "error": error})
        self.assertEqual(self.task.calls, [], "no synch, no MDI")
        self.assertEqual(g30_window_refusal({"C": 1e6}, "XYZAC", {}), None, "an open axis: finiteness only")

    def test_a_line_past_linuxcnc_s_limit_is_refused_before_the_synch(self):
        # Codex R366 VM-I11, R367: an axis without a declared window bounds no
        # value — the #518x= line is judged before the first synch
        with unittest.mock.patch.object(gw_g30, "_g30_limits", lambda: {"X": (-250.0, 250.0)}):
            r = self.send({"cmd": "set_g30", "values": {"a": 1e300}, "based_on": self.stored()})
        self.assertFalse(r["ok"], r)
        self.assertIn("bytes", r["error"])
        self.assertEqual(self.task.calls, [], "no synch, no MDI")

    def test_an_open_axis_is_named_in_the_reply(self):
        r = self.send({"cmd": "set_g30", "values": {"c": 30.0}, "based_on": self.stored()})
        self.assertEqual((r["ok"], r.get("open_axes")), (True, ["C"]), r)

    def test_a_write_without_its_basis_is_refused(self):
        r = self.send({"cmd": "set_g30", "values": {"x": 120.0, "z": -30.0}, "based_on": {"X": 100.0}})
        self.assertEqual(r, {"ok": False, "error": "G30 draft has no basis — reload"})
        self.assertEqual(self.task.calls, [])


class TestG30Read(_G30Case):
    def test_a_confirmed_read(self):
        self.task.params[5183] = -20.0
        r = self.send({"cmd": "read_g30"})
        self.assertEqual(r, {"ok": True, "confirmed": True, "values": {**self.stored(), "Z": -20.0}})

    def test_a_read_that_publishes_nothing_is_not_confirmed(self):
        self.task.synch_saves = False
        r = self.send({"cmd": "read_g30"})
        self.assertEqual(r, {"ok": False, "confirmed": False, "error": "G30 not confirmed — parameters not saved"})

    def test_capture_takes_the_commanded_position_with_g30_1s_wrap(self):
        # C is WRAPPED_ROTARY: −370 → 350 as G30.1 stores it; A is not: 725 stays.
        r = self.send({"cmd": "capture_g30"})
        self.assertEqual(r["ok"], True, r)
        self.assertEqual(r["current"], {"X": 10.0, "Y": 20.0, "Z": -5.0, "A": 725.0, "C": 350.0})
        self.assertEqual(r["values"], self.stored())

    def test_capture_refuses_a_moving_machine_before_anything_runs(self):
        # Codex R25 OP-I02: a manual jog keeps INTERP_IDLE — idle is no
        # standstill. The status says moving → the gate denies at admission.
        for status, error in (({"inpos": False, "current_vel": 12.0}, "Machine moving — capture once it stands"),
                              ({"inpos": True, "current_vel": 0.5}, "Machine moving — capture once it stands"),
                              ({"current_vel": None}, "Motion state unknown — wait for status")):
            with self.subTest(status=status):
                r = self.send({"cmd": "capture_g30"}, **status)
                self.assertEqual(r, {"ok": False, "error": error})
        self.assertEqual(self.task.calls, [], "no synch for a refused capture")

    def test_capture_rechecks_standstill_and_admission_at_the_take_over(self):
        # The synch is awaited; what held at the request must still hold when
        # the position is taken: a fresh STAT that moves, or a status that
        # lost the admission meanwhile, refuses — nothing is taken over.
        for change, error in (
                (lambda: setattr(current().stat, "current_vel", 12.0), "Machine moving — capture once it stands"),
                (lambda: setattr(current().stat, "inpos", False), "Machine moving — capture once it stands"),
                (lambda: setattr(current().stat, "current_vel", None), "Motion state unknown — wait for status"),
                (lambda: setattr(gw_state, "_shared_status", __import__("test_command_dispatch")._payload(
                    inpos=True, current_vel=0.0, homed=False)), "Not homed — press Home All")):
            with self.subTest(error=error):
                current().stat.inpos, current().stat.current_vel = True, 0.0
                self.task.calls.clear()
                synch = self.task.task_plan_synch

                def moving_synch(synch=synch, change=change):
                    synch()
                    change()
                self.task.task_plan_synch = moving_synch
                try:
                    r = self.send({"cmd": "capture_g30"})
                finally:
                    self.task.task_plan_synch = synch
                self.assertEqual((r["ok"], r["error"]), (False, error), r)
                self.assertNotIn("current", r, "nothing taken over")
                self.assertEqual(r["values"], self.stored(), "the confirmed stored values stay reported")

    def test_capture_reads_the_frame_from_the_controller_at_the_take_over(self):
        # Codex R26 OP-I02: the published status lags up to a cycle; a frame
        # switch the reader pin already shows must refuse, whatever the
        # snapshot still says. A switchable machine, identity at raw type 0.
        pin = {"kins_type": 0}
        synch = self.task.task_plan_synch

        def switching_synch():
            synch()
            pin["kins_type"] = 1          # TCP now; the snapshot still says 0
        with self.switchable(pin):
            r = self.send({"cmd": "capture_g30"}, kins_type=0)
            self.assertEqual(r["ok"], True, "the frame held: taken over")
            self.task.task_plan_synch = switching_synch
            r = self.send({"cmd": "capture_g30"}, kins_type=0)
        self.assertEqual((r["ok"], r["error"]), (False, "Machine frame only"), r)
        self.assertNotIn("current", r, "nothing taken over")

    def test_capture_takes_over_only_on_a_current_controller_read(self):
        # Codex R27 OP-I02: a re-read that did not happen is no re-read. A
        # frame the reader cannot give NOW (no value, a stale reader) on a
        # switchable machine, a failed STAT poll, or no status at all refuse —
        # the snapshot's frame and the last poll's values never stand in.
        # The stored values were confirmed by the synch and stay reported.
        stale = {"now": False}
        pin = {"kins_type": 0}

        def poll_fails():
            raise RuntimeError("nml status read failed")
        cases = (
            (lambda: pin.pop("kins_type"), "Kinematics mode unknown — HAL reader stale"),
            (lambda: stale.update(now=True), "Kinematics mode unknown — HAL reader stale"),
            (lambda: setattr(current().stat, "poll", poll_fails), "Machine status not read — capture again"),
            (lambda: setattr(gw_state, "_shared_status", None), "Machine status not read — capture again"),
        )
        for change, error in cases:
            with self.subTest(error=error), self.switchable(pin, stale=lambda: stale["now"]):
                pin["kins_type"], stale["now"] = 0, False
                current().stat.__dict__.pop("poll", None)
                synch = self.task.task_plan_synch

                def changing_synch(synch=synch, change=change):
                    synch()
                    change()
                self.task.task_plan_synch = changing_synch
                try:
                    r = self.send({"cmd": "capture_g30"}, kins_type=0)
                finally:
                    self.task.task_plan_synch = synch
                    current().stat.__dict__.pop("poll", None)
                self.assertEqual((r["ok"], r.get("error")), (False, error), r)
                self.assertNotIn("current", r, "nothing taken over")
                self.assertEqual(r["values"], self.stored(), "the confirmed stored values stay reported")

    def test_capture_takes_no_position_that_carries_a_compensation(self):
        # STAT.position includes the external offset, `G53 Z` does not: with
        # the surface map on, G30 would be stored off by it (2027-01-02). Read
        # at the take-over: the status may still say off.
        on, left = "Surface compensation on — switch it off first", "Z offset left by a compensation — Power off, then on"
        unread = "Surface compensation state unknown — HAL reader stale"
        for pins, error in (({"z_eoffset_enable": True, "z_eoffset": -0.3}, on),
                            ({"z_eoffset_enable": True}, on),
                            ({"z_eoffset": -0.3}, left),
                            ({"z_eoffset_enable": None}, unread),
                            ({"z_eoffset": None}, unread)):
            with self.subTest(pins=pins):
                pin = {"kins_type": 0}
                synch = self.task.task_plan_synch

                def switching_synch(synch=synch, pin=pin, pins=pins):
                    synch()
                    pin.update(pins)
                self.task.task_plan_synch = switching_synch
                try:
                    with self.switchable(pin):
                        r = self.send({"cmd": "capture_g30"}, kins_type=0)
                finally:
                    self.task.task_plan_synch = synch
                self.assertEqual((r["ok"], r.get("error")), (False, error), r)
                self.assertNotIn("current", r, "nothing taken over")
                self.assertEqual(r["values"], self.stored())

    def test_a_fixed_kinematics_needs_no_frame_pin(self):
        # A machine whose DECLARATION cannot switch has no kins pin at all:
        # its frame is identity by construction, a successful poll suffices.
        with unittest.mock.patch.object(gw_facts, "_kins_is_switchable", lambda: False), \
             unittest.mock.patch.object(gw_state, "_reader_is_stale", lambda: True), \
             unittest.mock.patch.object(gw_state, "_reader_get", lambda name: None):
            r = self.send({"cmd": "capture_g30"})
        self.assertEqual(r["ok"], True, r)
        self.assertEqual(r["current"], {"X": 10.0, "Y": 20.0, "Z": -5.0, "A": 725.0, "C": 350.0})

    def switchable(self, pin, stale=lambda: False):
        """A switchable machine (identity at raw type 0) whose reader pin
        `pin` is read now, fresh unless `stale()` says otherwise."""
        import contextlib
        stack = contextlib.ExitStack()
        for name, value in (("_kins_is_switchable", lambda: True), ("_identity_first", lambda: True),
                            ("_twp_capable", lambda: False), ("_reader_get", lambda name: pin.get(name)),
                            ("_reader_is_stale", stale)):
            stack.enter_context(unittest.mock.patch.object(link_fixture.home(name), name, value))
        # the live connection's "now" (admission stage 1: the capture reads its
        # frame through reader_current) — the same pins, stale past stale_sec
        stack.enter_context(unittest.mock.patch.object(
            gw_state._hal_bridge, "reader_current",
            lambda: ({"z_eoffset_enable": False, "z_eoffset": 0.0, **pin},
                     time.monotonic() - (3600.0 if stale() else 0.0))))
        return stack

    def test_the_display_route_names_a_missing_row_as_none_never_zero(self):
        with open(self.path, "w") as f:
            f.write("5181\t100.000000\n5182\t0.000000\n")      # Z, A, C rows missing
        r = gw_g30._read_g30_vars()
        self.assertEqual(r["values"], {"X": 100.0, "Y": 0.0, "Z": None, "A": None, "C": None})
        self.assertIn("mtime_ms", r)


class TestSynchInAuto(_G30Case):
    """Machine ON in AUTO — where every loaded program leaves the task —
    LinuxCNC refuses task_plan_synch (measured live 2026-10-09). The switch
    to AUTO synchs too, but task honours it with the interpreter busy and
    aborts, and a poll that saw it idle proves nothing about the moment task
    takes the command (Codex R118 VP-I71). In AUTO nothing is sent and the
    read is not confirmed; elsewhere task_plan_synch, which a start landing
    first gets refused, never aborts."""

    def setUp(self):
        super().setUp()
        current().stat.task_state = linuxcnc.STATE_ON
        current().stat.task_mode = linuxcnc.MODE_AUTO

    def test_nothing_is_sent_in_auto_whatever_the_interpreter_does(self):
        for interp in (linuxcnc.INTERP_IDLE, linuxcnc.INTERP_PAUSED, linuxcnc.INTERP_READING):
            with self.subTest(interp=interp):
                self.task.calls.clear()
                current().stat.interp_state = interp
                self.assertEqual(_run(gw_params._synch_interp_params()), (None, "auto"))
                self.assertEqual(self.task.calls, [])

    def test_a_read_in_auto_is_not_confirmed_and_says_why(self):
        r = self.send({"cmd": "read_g30"})
        self.assertEqual(r, {"ok": False, "confirmed": False, "error": "G30 not confirmed in AUTO — switch to MDI first"})
        self.assertEqual(self.task.calls, [], "no synch, no mode switch")

    def test_a_start_between_the_poll_and_the_command_aborts_nothing(self):
        # Codex R118's interleaving: the poll sees AUTO/IDLE; a start lands
        # by the time task takes a command (the double's mode() then aborts
        # it, as emcTaskSetMode AUTO does) — so no command may go out
        current().stat.interp_state = linuxcnc.INTERP_IDLE
        mode = self.task.mode

        def start_lands_first(m):
            current().stat.interp_state = linuxcnc.INTERP_READING
            return mode(m)
        self.task.mode = start_lands_first
        r = self.send({"cmd": "read_g30"})
        self.assertFalse(r["confirmed"], r)
        self.assertNotIn(("aborted",), self.task.calls)
        self.assertEqual(self.task.calls, [])

    def test_a_start_landing_before_the_synch_in_mdi_is_refused_not_aborted(self):
        current().stat.task_mode = linuxcnc.MODE_MDI
        synch = self.task.task_plan_synch

        def start_lands_first():
            current().stat.task_mode = linuxcnc.MODE_AUTO          # another GUI started a run
            current().stat.interp_state = linuxcnc.INTERP_READING
            synch()
        self.task.task_plan_synch = start_lands_first
        r = self.send({"cmd": "read_g30"})
        self.assertEqual(r, {"ok": False, "confirmed": False, "error": "G30 not confirmed — LinuxCNC did not synch"})
        self.assertEqual(self.task.names(), ["synch"])
        self.assertNotIn(("aborted",), self.task.calls)

    def test_a_write_in_auto_writes_nothing(self):
        r = self.send({"cmd": "set_g30", "values": {"x": 120.0}, "based_on": self.stored()})
        self.assertEqual((r["ok"], r["confirmed"]), (False, False))
        self.assertEqual(self.task.calls, [], "no mode switch, no MDI")

    def test_a_machine_off_or_in_estop_takes_task_plan_synch(self):
        # LinuxCNC takes PLAN_SYNCH in every mode while the machine is not ON
        for state in (linuxcnc.STATE_OFF, linuxcnc.STATE_ESTOP):
            with self.subTest(state=state):
                self.task.calls.clear()
                current().stat.task_state = state
                rc, how = _run(gw_params._synch_interp_params())
                self.assertEqual((rc, how, self.task.names()), (1, "task_plan_synch", ["synch"]))

    def test_mdi_and_manual_take_task_plan_synch(self):
        for mode in (linuxcnc.MODE_MDI, linuxcnc.MODE_MANUAL):
            with self.subTest(mode=mode):
                self.task.calls.clear()
                current().stat.task_mode = mode
                current().stat.interp_state = linuxcnc.INTERP_IDLE
                rc, how = _run(gw_params._synch_interp_params())
                self.assertEqual((rc, how, self.task.names()), (1, "task_plan_synch", ["synch"]))
        r = self.send({"cmd": "read_g30"})
        self.assertTrue(r["confirmed"], r)


class TestG30Exclusive(_G30Case):
    """The gateway's own writers never fake the inode proof (Codex R23)."""

    def test_the_provenance_seed_waits_for_the_whole_g30_sequence(self):
        entered, release = threading.Event(), threading.Event()
        self.task.block = ("synch", entered, release)
        current().stat.axis_mask = XYZAC      # A present: the seed runs
        gw_facts._session.prov_rows_ensured.discard(self.path)

        async def scenario():
            from test_command_dispatch import _payload
            gw_state._shared_status = _payload()
            g30 = asyncio.ensure_future(gateway.handle_command(
                {"cmd": "set_g30", "values": {"x": 120.0}, "based_on": self.stored()}, True))
            while not entered.is_set():
                await asyncio.sleep(0.005)
            seed = asyncio.ensure_future(gw_zeros._ensure_prov_var_rows())
            await asyncio.sleep(0.2)
            self.assertFalse(seed.done(), "the seed waits for the var-file lock")
            self.task.block = None
            release.set()
            r = await g30
            await seed
            return r
        r = _run(scenario())
        self.assertEqual(r["ok"], True, r)

    def test_a_cancelled_probe_vars_write_holds_the_lock_to_its_end(self):
        started, release, written = threading.Event(), threading.Event(), threading.Event()
        real = gw_params._write_var_file_updates

        def slow_write(path, values):
            started.set()
            release.wait(5)
            real(path, values)
            written.set()

        async def scenario():
            async def probe_vars():
                async with gw_params._get_var_file_lock():
                    await gw_params._var_file_thread(slow_write, self.path, {"3100": 151.0})
            job = asyncio.ensure_future(probe_vars())
            while not started.is_set():
                await asyncio.sleep(0.005)
            job.cancel()
            await asyncio.sleep(0)
            job.cancel()                      # a second cancel while it waits
            await asyncio.sleep(0.05)
            self.assertTrue(gw_params._get_var_file_lock().locked(), "the lock outlives the cancel")
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await job
            self.assertTrue(written.is_set(), "released only after the write ended")
            self.assertFalse(gw_params._get_var_file_lock().locked())
        _run(scenario())

    def test_a_cancelled_handlers_file_write_ends_before_the_next_g30_begins(self):
        # Codex R23: _apply_probe_vars awaited its writer with a plain
        # to_thread — a cancel (abort/estop preemption) released _cmd_lock
        # while the write still ran, and the next command's synch could take
        # that write's new inode for its own.
        started, release = threading.Event(), threading.Event()
        order = []
        real_write, real_snap = gw_params._write_var_file_updates, gw_g30.read_var_snapshot

        def slow_write(path, values):
            started.set()
            release.wait(5)
            real_write(path, values)
            order.append("write ended")

        g30_sent = threading.Event()

        def snap(path, keys):
            # the G30 command's reads only: the first handler reads the file
            # itself before its write (the toolsetter booking, _ts_ensure —
            # its MDI goes first since P2)
            if g30_sent.is_set():
                order.append("g30 read")
            return real_snap(path, keys)

        # the file is written once the interpreter took the values (P2, Codex
        # R308–R309 FI308-03): the machine on, so the MDI goes first
        current().stat.enabled = True
        # what is read through this INI is not the next test's
        self.addCleanup(gw_link._link_changed)
        current().stat.ini_filename = os.path.join(self.tmp.name, "sim.ini")
        with open(current().stat.ini_filename, "w") as f:
            f.write("[RS274NGC]\nPARAMETER_FILE = sim.var\n")

        class _Ini:
            def __init__(self, path):
                pass

            def find(self, section, var):
                return "sim.var" if (section, var) == ("RS274NGC", "PARAMETER_FILE") else None

        async def scenario():
            from test_command_dispatch import _payload
            gw_state._shared_status = _payload()
            with unittest.mock.patch.object(gw_params, "_write_var_file_updates", slow_write), \
                    unittest.mock.patch.object(gw_g30, "read_var_snapshot", snap), \
                    unittest.mock.patch.object(gateway.linuxcnc, "ini", _Ini):
                first = asyncio.ensure_future(gateway.handle_command(
                    {"cmd": "mdi", "text": "T5 M600", "vars": {"3100": 151}}, True))
                while not started.is_set():
                    await asyncio.sleep(0.005)
                first.cancel()
                g30_sent.set()
                g30 = asyncio.ensure_future(gateway.handle_command({"cmd": "read_g30"}, True))
                await asyncio.sleep(0.2)
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await first
                return await g30
        r = _run(scenario())
        self.assertEqual(r["ok"], True, r)
        self.assertEqual(order[0], "write ended", order)


if __name__ == "__main__":
    unittest.main()
