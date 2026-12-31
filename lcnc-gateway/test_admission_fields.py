"""Admission package stage 1 (Codex R682–R686, plan v3–v3.3 in
docs/reviews/maschinentag.review.md): a write's deciding fields on a CURRENT
read inside its write thread — never only on the published snapshot.

Every test scripts the snapshot the dispatcher judges on (`_shared_status`)
apart from what the controller reads NOW (the fake STAT, the reader's live
view), and asserts what reaches the fake controller or HAL, in order — not
only the reply. The reader is scripted at the bridge (reader_fixture): the
admission view (`reader_current`) and the display's history can disagree
the way the bridge's do.

    .venv/bin/python3 -m unittest test_admission_fields
"""
import asyncio
import contextvars
import threading
import time
import unittest
from concurrent import futures
from types import SimpleNamespace
from unittest import mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()   # MUST precede `import gateway`
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_start  # noqa: E402
import gw_lane  # noqa: E402
import gw_tools  # noqa: E402
import gw_zeros  # noqa: E402
import gateway_util  # noqa: E402
import status_runtime  # noqa: E402
import coord_fixture  # noqa: E402
import link_fixture  # noqa: E402
from link_fixture import connect_fake, current, load_program, use  # noqa: E402
from command_policy import COMP_COMING, ROTARY_FIRST, ROTARY_NOT_READ  # noqa: E402
from reader_fixture import COMP_OFF, ReaderStandIn  # noqa: E402
from test_command_dispatch import _RecordingCmd, _payload, _run  # noqa: E402
from test_button_gates import closing_at_thread_read  # noqa: E402
from test_feature_switches import TOOLSETTER, _Store  # noqa: E402
import test_cal_gateway as cal  # noqa: E402
import test_start_ask_gateway as ask  # noqa: E402
import test_ws_command_worker as ws_worker  # noqa: E402

KINS_ARE_READ = gw_facts._kins_are_read      # the product's: conftest stands one in for every test

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest


def ws_endpoint_task():
    """The live ws_endpoint's task (under TestClient it is not the task's
    outermost coroutine)."""
    for task in asyncio.all_tasks():
        coro = task.get_coro()
        while coro is not None:
            if getattr(coro, "__name__", "") == "ws_endpoint":
                return task
            coro = getattr(coro, "cr_await", None)
    raise AssertionError("no live ws_endpoint")


class _Base(unittest.TestCase):
    """XYZAC, homed, idle, on, MANUAL, standing; a fresh reader with the
    compensation off; the published snapshot the same unless a test says
    otherwise."""

    #: the note of an open work offset record is not these tests' subject
    records_out = True

    def setUp(self):
        connect_fake(self)
        st = current().stat
        st.axis_mask = 0b101111
        st.interp_state, st.paused = linuxcnc.INTERP_IDLE, False
        st.estop, st.enabled = False, True
        st.joints, st.homed = 5, (1,) * 5 + (0,) * 4
        st.joint = tuple({"homing": 0} for _ in range(9))
        st.inpos, st.current_vel = True, 0.0
        st.task_mode = linuxcnc.MODE_MANUAL
        st.g5x_index = 1
        st.rotation_xy = 0.0
        st.actual_position = (0.0,) * 9
        self._limits = gw_facts._session.machine_limits
        gw_facts._session.machine_limits = None
        self.addCleanup(lambda: setattr(gw_facts._session, "machine_limits", self._limits))
        self.cmd = _RecordingCmd()
        use(self, cmd=self.cmd)
        for name in ("_kins_is_switchable", "_twp_capable", "_identity_first",
                     "_skip_flag_unknown", "_tool_change_confirmed", "_run_basis"):
            self.addCleanup(setattr, link_fixture.home(name), name, getattr(link_fixture.home(name), name))
        self.addCleanup(setattr, gw_facts._session, "kins_mode_commands", gw_facts._session.kins_mode_commands)
        prov = dict(gw_facts._session.prov)
        gw_facts._session.prov.clear()
        self.addCleanup(lambda: (gw_facts._session.prov.clear(), gw_facts._session.prov.update(prov)))
        gw_start._skip_flag_unknown = False
        self.reader = ReaderStandIn(self, gateway, COMP_OFF)
        # a complete scan's map is there (test_surface_gateway.py: without)
        self.enterContext(mock.patch.object(gateway, "_surface_map_refusal", lambda *_a: None))
        self.enterContext(mock.patch.object(gateway, "_map_refusal", lambda *_a: None))
        coord_fixture.interim(self)
        if self.records_out:
            coord_fixture.without_records(self)

    # --- helpers -------------------------------------------------------------
    def _send(self, msg, **state):
        gw_state._shared_status = _payload(**state)
        return _run(gateway.handle_command(msg, True))

    def _mdi_lines(self):
        return [a[0] for n, a, _k in self.cmd.calls if n == "mdi"]

    def _names(self):
        return [n for n, _a, _k in self.cmd.calls]

    def _mode_follows(self):
        """The controller takes a mode switch (set_mode verifies it)."""
        def mode(m):
            self.cmd.calls.append(("mode", (m,), {}))
            current().stat.task_mode = m
            return 0
        self.cmd.mode = mode

    def _hal_calls(self):
        calls = []

        def fake(req):
            calls.append({k: v for k, v in req.items() if k != "compensation_number"})
            self.reader.compensation(req)
            return True
        for name, there in (("_hal_write", fake), ("_hal_pin_vars", lambda: True)):    # its INI was read
            p = mock.patch.object(link_fixture.home(name), name, there)
            p.start()
            self.addCleanup(p.stop)
        return calls

    def _change_at_read(self, n, change):
        """Run `change` when _controller_read is called for the n-th time
        (1 = the handler's check before the queue): the controller changes
        between the build and the write."""
        real = gw_state._controller_read
        count = [0]

        def read(armed):
            count[0] += 1
            if count[0] == n:
                change()
            return real(armed)
        p = mock.patch.object(gw_state, "_controller_read", read)
        p.start()
        self.addCleanup(p.stop)
        return count

    def _switchable(self, *, twp, identity_first=False, cmds=None):
        gw_facts._kins_is_switchable = lambda: True
        gw_facts._twp_capable = lambda: twp
        gw_facts._identity_first = lambda: identity_first
        if cmds is not None:
            gw_facts._session.kins_mode_commands = dict(cmds)


# ---------------------------------------------------------------------------
# 1. The reader for admissions is bound to the live connection (MT682-04)
# ---------------------------------------------------------------------------
class TestReaderBinding(_Base):

    def test_a_fresh_snapshot_of_the_live_connection(self):
        self.reader.snapshot(kins_type=0)
        self.assertEqual(gw_state._reader_fresh_snapshot(), {"kins_type": 0})
        self.assertEqual(gw_state._reader_fresh_get("kins_type"), 0)

    def test_older_than_a_period_but_inside_the_bound_counts(self):
        self.reader.snapshot(age=1.0, kins_type=0)   # a stuttering source, connected (R683)
        self.assertEqual(gw_state._reader_fresh_get("kins_type"), 0)

    def test_past_the_bound_is_unknown(self):
        self.reader.snapshot(age=gw_state._hal_bridge.stale_sec + 0.5, kins_type=0)
        self.assertIsNone(gw_state._reader_fresh_snapshot())

    def test_a_loss_leaves_nothing_now_while_the_history_is_young(self):
        self.reader.snapshot(kins_type=0)
        self.reader.lose()
        self.assertFalse(gw_state._reader_is_stale(), "the display's history is still young")
        self.assertIsNone(gw_state._reader_fresh_snapshot())
        self.assertIsNone(gw_state._reader_fresh_get("kins_type"))

    def test_a_new_registration_before_its_first_snapshot_is_unknown(self):
        self.reader.snapshot(kins_type=1)
        self.reader.reconnect()
        self.assertIsNone(gw_state._reader_fresh_get("kins_type"),
                          "the old connection's value is no answer for the new one (Codex test_generation)")

    def test_home_per_axis_closes_at_a_loss(self):
        self.reader.snapshot(home_seq_0=0, home_seq_1=1, home_seq_2=2, home_seq_3=3, home_seq_4=4)
        self.assertEqual(gateway._home_sequences(), [0, 1, 2, 3, 4])
        self.reader.lose()
        self.assertEqual(gateway._home_sequences(), [None] * 5, "Home per axis closes at the loss (R684 note)")

    def test_eoffset_pin_and_freshness_from_one_read(self):
        # MT684-03: on XY a missing snapshot and a fresh empty one differ
        current().stat.axis_mask = 0b11
        self.reader.snapshot()
        gateway.require_no_eoffset()               # fresh, no Z pin on XY: off
        self.reader.reconnect()
        with self.assertRaisesRegex(PermissionError, "unknown"):
            gateway.require_no_eoffset()           # no snapshot: unknown
        # on XYZ a fresh snapshot without the pin stays unknown
        current().stat.axis_mask = 0b111
        self.reader.snapshot()
        with self.assertRaisesRegex(PermissionError, "unknown"):
            gateway.require_no_eoffset()


class TestPolicyReaderFieldsParity(unittest.TestCase):
    """The current read builds its reader fields by the payload's rule: the
    status build and policy_reader_fields give the same values."""

    def test_the_payload_and_the_current_read_agree(self):
        from test_status_runtime import TestPollStatus, _runtime
        snap = {"emc_enable_in": True, "kins_type": 2.0, "twp_defined": 1, "twp_active": 0,
                "twp_pose_a": 10.0, "twp_pose_b": 0.0, "twp_pose_c": -5.0,
                "z_eoffset_enable": True, "z_eoffset": -0.4, "tool_change": False}
        p = _runtime(stat=TestPollStatus()._stat(), snapshot=snap).poll_status()
        fields = status_runtime.policy_reader_fields(snap)
        for name, value in fields.items():
            if name == "reader_fresh":
                self.assertTrue(p.reader_fresh)
                continue
            self.assertEqual(getattr(p, name), value, name)

    def test_no_snapshot_is_every_field_unknown(self):
        fields = status_runtime.policy_reader_fields(None)
        self.assertFalse(fields.pop("reader_fresh"))
        self.assertTrue(all(v is None for v in fields.values()), fields)


# ---------------------------------------------------------------------------
# 2. The controller read: one STAT poll + one bound reader snapshot
# ---------------------------------------------------------------------------
class TestControllerRead(_Base):

    def test_every_field_the_rule_reads_is_on_the_read(self):
        # the read is payload-shaped, not the wire struct (a cast): a field
        # the rule gains and the read lacks would read "unknown" silently
        real, seen = gw_state._policy_state_from_payload, []

        class Recorder:
            def __init__(self, p):
                self._p = p

            def __getattr__(self, name):
                seen.append((name, hasattr(self._p, name)))
                return getattr(self._p, name)
        gw_state._shared_status = _payload()
        self.reader.snapshot(kins_type=0, z_eoffset_enable=False)
        with mock.patch.object(gw_state, "_policy_state_from_payload",
                               lambda p, *a, **kw: real(p if p is gw_state._shared_status else Recorder(p),
                                                        *a, **kw)):
            self.assertIsNotNone(gw_state._controller_read(True).state)
        self.assertGreater(len(seen), 15, "the read went through the rule")
        self.assertEqual([n for n, there in seen if not there], [])

    def test_the_fixture_kinematics_and_tilt_are_read_now(self):
        self._switchable(twp=False, identity_first=True)   # raw 0 = the machine frame
        self.reader.snapshot(kins_type=1, z_eoffset_enable=False)   # trt: raw 1 identity
        current().stat.g5x_index = 3
        current().stat.actual_position = (0.0, 0.0, 0.0, 12.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        gw_state._shared_status = _payload(g5x_index=1, kins_type=0, rotary_at_zero=True)
        r = gw_state._controller_read(True)
        self.assertEqual(r.state.g5x_index, 3)
        self.assertEqual(r.state.kins_type, 1)
        self.assertFalse(r.state.rotary_at_zero)

    def test_a_stale_reader_closes_only_what_needs_it(self):
        self.reader.lose()
        gw_state._shared_status = _payload()
        r = gw_state._controller_read(True)
        self.assertIsNone(r.hal)
        self.assertIsNone(gw_state._gate_on("jog", r, True), "a jog needs no reader field")
        self.assertIsNone(gw_state._gate_on("modeManual", r, True))
        self.assertIsNotNone(gw_state._gate_on("probe", r, True), "the eoffset is unknown")

    def test_no_status_is_no_read(self):
        gw_state._shared_status = None
        r = gw_state._controller_read(True)
        self.assertIsNone(r.state)
        self.assertEqual(gw_state._gate_on("ready", r, True), gw_state._STATUS_NOT_READ)

    def test_a_failed_poll_is_no_read(self):
        gw_state._shared_status = _payload()
        with mock.patch.object(current().stat, "poll", side_effect=RuntimeError("nml")):
            r = gw_state._controller_read(True)
        self.assertIsNone(r.state)

    def test_estop_from_the_snapshots_safety_chain_still_counts(self):
        gw_state._shared_status = _payload(emc_enable_in=False)   # the HAL chain is the snapshot's
        r = gw_state._controller_read(True)
        self.assertTrue(r.state.is_estop)

    def test_the_stricter_of_the_two_says_whether_the_machine_is_on(self):
        for published, polled in ((False, True), (True, False), (True, True)):
            with self.subTest(published=published, polled=polled):
                gw_state._shared_status = _payload(enabled=published)
                current().stat.enabled = polled
                self.assertIs(gw_state._controller_read(True).state.is_enabled, published and polled)

    def test_the_declaration_is_read_once_and_above_the_poll(self):
        # 3b-2 B, Codex R749 MT-I209: the declaration facts are INI reads (an
        # INI that cannot be read: at every decision); since admission
        # package stage 1 the read read them a second time AFTER its poll —
        # a wait between the fields the decision judges and the write. Now
        # once, above the poll; the refusal path's second judgement reuses
        # them (_gate_on).
        raw = link_fixture.raw_status(current().stat)
        raw.ini_filename = "/x/machine.ini"
        for name in ("kins_decl", "coord_without_homing", "spindle_before_homing",
                     "joint_jog", "axis_joint_map"):
            self.enterContext(mock.patch.object(link_fixture.home(name), name, None))
        order = []

        def unreadable(path):
            order.append("ini")
            raise OSError("not readable")
        real_poll = raw.poll

        def poll(*a, **k):
            order.append("poll")
            return real_poll(*a, **k)
        gw_state._shared_status = _payload()
        with mock.patch.object(linuxcnc, "ini", unreadable), mock.patch.object(raw, "poll", poll):
            r = gw_state._controller_read(True)
            self.assertIsNotNone(r.state)
            n = len(order)
            raw.enabled = False      # a refusal: _gate_on judges the snapshot once more
            self.assertIsNotNone(gw_state._gate_on("ready", gw_state._controller_read(True), True))
        self.assertIn("ini", order, "the case did not happen: the INI was not read")
        self.assertEqual(order.count("poll"), 2, order)
        for part in (order[:n], order[n:]):
            self.assertNotIn("ini", part[part.index("poll"):], order)

    def test_an_ini_without_a_declaration_is_read_once_for_the_link(self):
        # an INI that WAS read and declares no [KINS] KINEMATICS (a config
        # whose HAL file loads its kinematics itself): parse_kins_config
        # gives None, which was never kept — the file was opened again for
        # every declaration fact, six times per controller read, and in a
        # write's window after its image (a start: _program_start_refusal's
        # poll, then _controller_read's facts). Now kept like a declaration
        # (_NO_KINS_DECL; 3b-2 B, Codex R749 MT-I209 — found by R750's mutant)
        raw = link_fixture.raw_status(current().stat)
        raw.ini_filename = "/x/machine.ini"
        for name in ("kins_decl", "coord_without_homing", "spindle_before_homing",
                     "joint_jog", "axis_joint_map"):
            self.enterContext(mock.patch.object(link_fixture.home(name), name, None))
        opened = []

        class WithoutKins:
            def find(self, section, key):
                return None

            def findall(self, section, key):
                return []

        def ini(path):
            opened.append(path)
            return WithoutKins()
        gw_state._shared_status = _payload()
        with mock.patch.object(linuxcnc, "ini", ini):
            self.assertIsNotNone(gw_state._controller_read(True).state)
            self.assertTrue(opened, "the case did not happen: the INI was not read")
            first = len(opened)
            for _ in range(2):
                self.assertIsNotNone(gw_state._controller_read(True).state)
            self.assertIsNone(gw_facts._parse_kins_decl())
        self.assertEqual(len(opened), first, "a read INI without a declaration was opened again")


# ---------------------------------------------------------------------------
# 3. → Zero (E): the plan from the current read (R647 MT647-01, MT682-04)
# ---------------------------------------------------------------------------
class TestGoToZero(_Base):

    def setUp(self):
        super().setUp()
        self._switchable(twp=True)
        gw_facts._session.prov[1] = {"kins": 0.0, "a": 10.0, "x": 0.0, "y": 0.0, "z": 0.0}
        gw_facts._session.prov[2] = {"kins": 0.0, "a": 20.0, "x": 0.0, "y": 0.0, "z": 0.0}
        self.reader.snapshot(kins_type=0, z_eoffset_enable=False)
        current().stat.task_mode = linuxcnc.MODE_MDI

    def _zero(self, **state):
        state.setdefault("kins_type", 0)
        state.setdefault("twp_active", False)
        state.setdefault("g5x_index", 1)
        state.setdefault("task_mode", linuxcnc.MODE_MDI)
        return self._send({"cmd": "go_to_zero"}, **state)

    def test_repro_the_published_fixture_no_longer_picks_the_stamp(self):
        current().stat.g5x_index = 2
        r = self._zero()
        self.assertEqual(self._mdi_lines(), ["O<go_to_zero> CALL [20.0000]"], r)

    def test_an_unread_fixture_is_refused_not_planned_at_zero_degrees(self):
        current().stat.g5x_index = None
        r = self._zero()
        self.assertEqual(r, {"ok": False, "error": gateway._FIXTURE_NOT_READ})
        self.assertEqual(self._mdi_lines(), [])

    def test_a_fixture_changed_between_the_check_and_the_write(self):
        self._change_at_read(2, lambda: setattr(current().stat, "g5x_index", 2))
        r = self._zero()
        self.assertEqual(r, {"ok": False, "error": gateway._ZERO_BASIS_CHANGED})
        self.assertEqual(self._mdi_lines(), [])

    def test_the_same_fixture_with_another_stamp(self):
        # the index stands, the plan does not: a touch-off at 30 deg since
        self._change_at_read(2, lambda: gw_facts._session.prov.__setitem__(
            1, {"kins": 0.0, "a": 30.0, "x": 0.0, "y": 0.0, "z": 0.0}))
        r = self._zero()
        self.assertEqual(r, {"ok": False, "error": gateway._ZERO_BASIS_CHANGED})
        self.assertEqual(self._mdi_lines(), [])

    def _fixture_changes_at(self, read, mode):
        """Fixed XYZ, no stamps: G54 and G55 plan the SAME line, for another
        X0 Y0 (MT-I141)."""
        st = current().stat
        st.axis_mask, st.joints, st.homed = 0b111, 3, (1, 1, 1) + (0,) * 6
        gw_facts._kins_is_switchable = lambda: False
        gw_facts._twp_capable = lambda: False
        gw_facts._session.prov.clear()
        self._mode_follows()
        st.task_mode, st.g5x_index, st.g5x_offset = mode, 1, (0.0,) * 9

        def switch():
            st.g5x_index, st.g5x_offset = 2, (25.0,) + (0.0,) * 8
        count = self._change_at_read(read, switch)
        r = self._send({"cmd": "go_to_zero"}, task_mode=mode)
        self.assertGreaterEqual(count[0], read, "the change never happened")
        return r

    def test_another_fixture_with_the_same_line(self):
        for_the_call = self._fixture_changes_at(2, linuxcnc.MODE_MDI)
        self.assertEqual(for_the_call, {"ok": False, "error": gateway._ZERO_BASIS_CHANGED})
        self.assertEqual(self._mdi_lines(), [])

    def test_another_fixture_with_the_same_line_before_the_switch(self):
        r = self._fixture_changes_at(2, linuxcnc.MODE_MANUAL)
        self.assertEqual(r, {"ok": False, "error": gateway._ZERO_BASIS_CHANGED})
        self.assertEqual([n for n in self._names() if n in ("mode", "mdi")], [])

    def test_another_fixture_between_the_switch_and_the_call(self):
        r = self._fixture_changes_at(3, linuxcnc.MODE_MANUAL)
        self.assertEqual(r, {"ok": False, "error": gateway._ZERO_BASIS_CHANGED})
        self.assertEqual([n for n in self._names() if n in ("mode", "mdi")], ["mode"])

    def test_a_fixture_changed_before_the_first_read_is_the_one_meant(self):
        r = self._fixture_changes_at(1, linuxcnc.MODE_MDI)
        self.assertEqual(r, {"ok": True, "lines": ["O<go_to_zero> CALL [0.0000]"]})

    def test_the_switch_is_admitted_on_the_same_plan(self):
        current().stat.task_mode = linuxcnc.MODE_MANUAL
        self._change_at_read(2, lambda: setattr(current().stat, "g5x_index", 2))
        r = self._zero(task_mode=linuxcnc.MODE_MANUAL)
        self.assertFalse(r["ok"], r)
        self.assertEqual(self._names(), [], "neither the switch nor the call")

    def test_a_frame_switched_since_the_snapshot(self):
        self.reader.snapshot(kins_type=1, z_eoffset_enable=False)   # TCP now
        r = self._zero()
        self.assertFalse(r["ok"], r)
        self.assertEqual(self._mdi_lines(), [])

    def test_unchanged_it_writes_as_before(self):
        r = self._zero()
        self.assertEqual(r, {"ok": True, "lines": ["O<go_to_zero> CALL [10.0000]"]})


# ---------------------------------------------------------------------------
# 4. set_kins_mode (E): Plane on the current read, its orient stamps the basis
# ---------------------------------------------------------------------------
class TestKinsMode(_Base):
    ALIGNED = dict(twp_defined=True, twp_active=True, twp_pose_a=0.0, twp_pose_b=0.0, twp_pose_c=0.0)

    def setUp(self):
        super().setUp()
        from test_command_dispatch import TestGoToZeroAndJogStopDispatch as T
        self._switchable(twp=True, cmds=T._shipped_cmds("twp"))
        current().stat.task_mode = linuxcnc.MODE_MDI

    def _plane(self):
        return self._send({"cmd": "set_kins_mode", "mode": 2}, kins_type=0, g5x_index=1,
                          rotary_abc=[0.0, 0.0, 0.0], task_mode=linuxcnc.MODE_MDI, **self.ALIGNED)

    def test_repro_a_plane_cleared_since_the_snapshot(self):
        self.reader.snapshot(kins_type=0, twp_defined=False, z_eoffset_enable=False)
        r = self._plane()
        self.assertFalse(r["ok"], r)
        self.assertEqual(self._mdi_lines(), [])

    def test_a_new_orient_between_the_check_and_the_write(self):
        self.reader.snapshot(kins_type=0, z_eoffset_enable=False, **self.ALIGNED)

        def reorient():
            self.reader.snapshot(kins_type=0, z_eoffset_enable=False,
                                 **{**self.ALIGNED, "twp_pose_c": 0.0001})
        self._change_at_read(2, reorient)
        r = self._plane()
        self.assertEqual(r["error"], gateway._PLANE_BASIS_CHANGED)
        self.assertEqual(self._mdi_lines(), [])

    def test_the_head_moved_off_the_plane_before_the_write(self):
        self.reader.snapshot(kins_type=0, z_eoffset_enable=False, **self.ALIGNED)
        self._change_at_read(2, lambda: setattr(current().stat, "actual_position",
                                                (0.0, 0.0, 0.0, 15.0, 0.0, 0.0, 0.0, 0.0, 0.0)))
        r = self._plane()
        self.assertFalse(r["ok"], r)
        self.assertEqual(self._mdi_lines(), [])

    def test_machine_frame_needs_no_kinematics_but_the_compensation_off(self):
        """The way back out of an unread frame; under a compensation nobody
        read no frame changes on a machine that can tilt (Codex R828)."""
        for pins, sent in ((dict(z_eoffset_enable=False), 1), (None, 0)):
            self.cmd.calls.clear()
            if pins is None:
                self.reader.lose()
            else:
                self.reader.snapshot(**pins)
            with self.subTest(pins), mock.patch.object(gateway, "_settle_kins_type", return_value=None):
                r = self._send({"cmd": "set_kins_mode", "mode": 0}, kins_type=0, g5x_index=1,
                               task_mode=linuxcnc.MODE_MDI)
                self.assertEqual((r["ok"], len(self._mdi_lines())), (bool(sent), sent), r)


class TestAForeignOnOnAMachineThatTilts(_Base):
    """A compensation switched on by hand on XYZAC (Codex R828): Z gets away,
    no rotary axis turns, and nothing starts."""
    JOGS = (({"cmd": "jog_cont", "axis": 2, "vel": 1.0}, True), ({"cmd": "jog_cont", "axis": 3, "vel": 1.0}, False),
            ({"cmd": "jog_cont", "axis": 4, "vel": -1.0}, False),
            ({"cmd": "jog_cont_multi", "axes": [{"axis": 0, "vel": 1.0}, {"axis": 3, "vel": 1.0}]}, False))

    def setUp(self):
        super().setUp()
        from test_button_gates import controller_reads
        controller_reads(current().stat)
        current().stat.joints, current().stat.homed = 5, (1,) * 5 + (0,) * 11
        self._switchable(twp=False, identity_first=True)

    def _jogs(self):
        return [a for n, a, _k in self.cmd.calls if n == "jog"]

    def test_the_jog(self):
        for on in (False, True, None):
            for msg, linear in self.JOGS:
                with self.subTest(on=on, msg=msg):
                    self.cmd.calls.clear()
                    self.reader.snapshot(kins_type=0, z_eoffset_enable=on)
                    r = self._send(msg, kins_type=0, axis_mask=0b101111)
                    self.assertEqual((r["ok"], bool(self._jogs())), (linear or on is False,) * 2, r)

    def test_what_is_left_in_z_turns_nothing_and_starts_nothing(self):
        """The enable off and the offset still there, or not read (Codex R842
        MT-I350). Z itself gets away; a tenth of a micron is nothing."""
        self._mode_follows()
        current().stat.linear_units = 1.0
        for z, flat in ((0.0, True), (0.0001, True), (-0.4, False), (0.0011, False), (None, False), (float("nan"), False)):
            for msg, linear in (({"cmd": "mdi", "text": "G0 A1"}, False), *self.JOGS):
                with self.subTest(z=z, msg=msg), mock.patch.object(gw_lane._jogs, "rows", {}):
                    self.cmd.calls.clear()
                    self.reader.snapshot(kins_type=0, z_eoffset_enable=False, z_eoffset=z)
                    r = self._send(msg, kins_type=0, axis_mask=0b101111)
                    if msg["cmd"] == "mdi":
                        self.assertEqual("mdi" in self._names(), flat, r)
                    else:
                        self.assertEqual((r["ok"], bool(self._jogs())), (linear or flat,) * 2, r)

    def test_no_axis_moves_in_a_frame_nobody_read(self):
        """The kinematics' declaration unread, and the pin says 0: which frame
        0 is, nobody knows (MT-I351). An off goes out all the same."""
        with mock.patch.object(gw_facts, "_kins_are_read", lambda: False), mock.patch.object(gw_facts, "_kins_is_switchable", lambda: False):
            for kins in (0, 1, None):
                self.reader.snapshot(kins_type=kins, z_eoffset_enable=True, z_eoffset=-0.4)
                for axis in (0, 2, 3):
                    with self.subTest(kins=kins, axis=axis):
                        self.cmd.calls.clear()
                        r = self._send({"cmd": "jog_cont", "axis": axis, "vel": 1.0}, kins_type=kins, axis_mask=0b101111)
                        self.assertEqual((r["ok"], self._jogs()), (False, []), r)
            calls = self._hal_calls()
            self._send({"cmd": "set_compensation", "enable": False}, axis_mask=0b101111)
            self.assertEqual([c.get("compensation_enable") for c in calls], [False])

    def test_no_axes_explain_no_missing_pin(self):
        """A mask of 0 names no machine: the pins are missing, not absent
        (MT-I352)."""
        current().stat.axis_mask = 0
        self.reader.snapshot(kins_type=0)
        for msg in ({"cmd": "mdi", "text": "G0 A1"}, self.JOGS[1][0]):
            with self.subTest(msg=msg):
                self.cmd.calls.clear()
                r = self._send(msg, kins_type=0, axis_mask=0b101111)
                self.assertEqual((r["ok"], [n for n in self._names() if n in ("mdi", "jog")]), (False, []), r)

    def test_an_axis_is_counted_by_its_place(self):
        """X Z C: the third is the one that turns."""
        current().stat.axis_mask = 0b100101
        self.reader.snapshot(kins_type=0, z_eoffset_enable=True)
        for axis, ok in ((1, True), (2, False)):
            with self.subTest(axis=axis):
                self.cmd.calls.clear()
                r = self._send({"cmd": "jog_cont", "axis": axis, "vel": 1.0}, kins_type=0, axis_mask=0b100101)
                self.assertEqual((r["ok"], bool(self._jogs())), (ok, ok), r)

    def test_axes_not_read_turn(self):
        """Which axis it is nobody knows then: it may be the one that turns."""
        self.reader.snapshot(kins_type=0, z_eoffset_enable=True)
        self._change_at_read(2, lambda: setattr(current().stat, "axis_mask", None))
        r = self._send(self.JOGS[0][0], kins_type=0, axis_mask=0b101111)
        self.assertEqual((r["ok"], self._jogs()), (False, []), r)

    def test_switched_on_between_the_check_and_the_write(self):
        self.reader.snapshot(kins_type=0, z_eoffset_enable=False)
        self._change_at_read(2, lambda: self.reader.snapshot(kins_type=0, z_eoffset_enable=True))
        r = self._send(self.JOGS[1][0], kins_type=0, axis_mask=0b101111)
        self.assertEqual((r["ok"], self._jogs()), (False, []), r)


class TestTheDeclarationIsRead(unittest.TestCase):
    """gw_facts._kins_are_read, as the product has it: unread is not "none"."""

    def test_it(self):
        for held, want in ((None, False), (gw_facts._NO_KINS_DECL, True), ({"type": "trivkins"}, True)):
            with mock.patch.object(gw_facts._session, "kins_decl", held), mock.patch.object(gw_facts, "_link_const", lambda *_a: None):
                self.assertIs(KINS_ARE_READ(), want)

    def test_a_read_that_comes_between_the_two_questions_opens_nothing(self):
        """Unread at the first question, read by the second: then the answer of
        the unread one ("nothing switches") never stands beside a "read"."""
        for switches in (True, False):
            read = []

            def asked(answer):
                was = bool(read)
                read.append(1)
                return answer(was)
            with (self.subTest(switches), mock.patch.object(gw_facts, "_kins_are_read", lambda: asked(lambda was: was)),
                  mock.patch.object(gw_facts, "_kins_is_switchable", lambda: asked(lambda was: was and switches))):
                f = gw_facts._decl_facts()
                self.assertTrue(gateway._status_runtime_mod.can_tilt(0b111, f["kins_switchable"], f["kins_read"]))

    def test_the_status_says_it_by_the_gateways_own_facts(self):
        """What the page opens the surface map by: a plain mill is told so."""
        from test_status_runtime import TestPollStatus
        for mask, read, switches, tilts in ((0b111, True, False, False), (0b111, False, False, True),
                                            (0b111, True, True, True), (0b1111, True, False, True)):
            with (self.subTest(mask=mask, read=read, switches=switches), mock.patch.object(gw_facts, "_kins_are_read", lambda: read),
                  mock.patch.object(gw_facts, "_kins_is_switchable", lambda: switches)):
                st = TestPollStatus()._stat()
                st.axis_mask = mask
                own = gw_state._status_runtime
                rt = status_runtime.StatusRuntime(
                    get_stat=lambda st=st: st, get_err=lambda: None, reader_get=lambda _k: None, get_tool_tbl_path=lambda: None,
                    load_tool_library=lambda: {}, get_fb_scale=lambda: 60,
                    get_kins_switchable=own._get_kins_switchable, get_kins_read=own._get_kins_read)
                self.assertIs(rt.poll_status().can_tilt, tilts)


# ---------------------------------------------------------------------------
# 5. The compensation's HAL writes, admitted in their thread (R647 MT647-02)
# ---------------------------------------------------------------------------
class TestCompensation(_Base):
    """What is asked at the ON's own write, the one that lets Z take the map."""
    ON = {"cmd": "set_compensation", "enable": True, "map": 3, "earlier": False}
    OFF_SENT = {"compensation_enable": False}
    SENT = [{"compensation_enable": True, "compensation_map": 3, "compensation_halted": False}]

    def setUp(self):
        super().setUp()
        self.three_axes()

    def three_axes(self):
        """The machine a surface map is for (operator 2026-12-27)."""
        st = current().stat
        st.axis_mask, st.joints, st.homed = 0b111, 3, (1, 1, 1) + (0,) * 6
        for name in ("_kins_is_switchable", "_twp_capable"):
            p = mock.patch.object(link_fixture.home(name), name, lambda: False)
            p.start()
            self.addCleanup(p.stop)

    def assertNoOn(self, calls, why=None):
        self.assertEqual([c for c in calls if c.get("compensation_enable")], [], why)

    def test_no_on_where_the_tool_can_tilt_and_an_off_everywhere(self):
        """A rotary axis, kinematics that switch, or one of the two not read:
        each alone, whatever stands at 0 (operator 2026-12-27). In the write's
        own read too: the snapshot below is of a machine that cannot."""
        calls = self._hal_calls()
        rotary = dict(axis_mask=0b1111)
        for what, fact, snapshot in (("a rotary axis", None, rotary), ("kinematics that switch", ("_kins_is_switchable", lambda: True), {}),
                                     ("not read", ("_kins_are_read", lambda: False), {}), ("a rotary axis, at the write", None, {}),
                                     ("no axes read", None, dict(axis_mask=None))):
            with self.subTest(what):
                self.three_axes()
                if "rotary" in what:
                    current().stat.axis_mask = 0b1111
                with mock.patch.object(gw_facts, *(fact or ("_kins_is_switchable", lambda: False))):
                    calls.clear()
                    self.assertEqual(self._send(self.ON, rotary_at_zero=True, **snapshot), {"ok": False, "error": gateway.THREE_AXIS_ONLY})
                    self.assertEqual(calls, [])
                    self.assertEqual((self._send({"cmd": "set_compensation", "enable": False}, **snapshot), calls), ({"ok": True}, [self.OFF_SENT]))

    def test_switched_off_since_the_snapshot(self):
        calls = self._hal_calls()
        current().stat.enabled = False
        r = self._send(self.ON)
        self.assertNoOn(calls, r)
        self.assertFalse(r["ok"])

    def test_an_on_unhomed_is_refused_at_its_write_and_an_off_is_not(self):
        calls = self._hal_calls()
        current().stat.homed = (0,) * 9
        r = self._send(self.ON, homed=False)
        self.assertEqual((r["ok"], calls), (False, []))
        self.assertIn("omed", r["error"])
        self.assertEqual((self._send({"cmd": "set_compensation", "enable": False}, homed=False), calls), ({"ok": True}, [self.OFF_SENT]))

    def test_an_ini_that_cannot_be_read_lets_no_on_pass(self):
        """Nothing in memory and no file: it may say HAL_PIN_VARS = 0 (Codex
        R827 MT-I322)."""
        as_read = gateway._hal_pin_vars
        calls = self._hal_calls()
        with mock.patch.object(gateway, "_hal_pin_vars", as_read), mock.patch.object(gw_facts._session, "ini_config", None), \
                mock.patch.object(gw_facts, "_ini_open", side_effect=OSError("unreadable")), \
                mock.patch.object(current().stat, "ini_filename", "/missing/this.ini", create=True):
            self.assertEqual(self._send(self.ON), {"ok": False, "error": gateway._COMP_INI_UNREAD})
            self.assertEqual(calls, [])
            self.assertTrue(self._send({"cmd": "set_compensation", "enable": False})["ok"])
        self.assertEqual(calls, [self.OFF_SENT])

    def test_the_ini_is_read_without_another_look_at_the_status(self):
        """Off the loop: a poll there could land between two reads of
        somebody's one image. Its path is a constant of the connection."""
        owner, polls = gw_link.current_link(), []
        with mock.patch.object(gw_facts, "_link_const", lambda o, name: "/missing/this.ini" if o is owner and name == "ini_filename" else None), \
                mock.patch.object(gw_facts, "_ini_open", side_effect=OSError("unreadable")) as opened, \
                mock.patch.object(link_fixture.raw_status(current().stat), "poll", lambda: polls.append(1)):
            self.assertEqual(gw_facts._read_ini_config(owner), ({}, False))
        self.assertEqual((opened.call_args[0], polls), (("/missing/this.ini",), []))

    def test_off_stays_unchecked(self):
        calls = self._hal_calls()
        current().stat.actual_position = (0.0, 0.0, 0.0, 5.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        current().stat.enabled = False
        r = self._send({"cmd": "set_compensation", "enable": False})
        self.assertEqual(calls, [self.OFF_SENT], r)
        self.assertTrue(r["ok"])

    def test_on_unchanged_is_delivered(self):
        calls = self._hal_calls()
        r = self._send(self.ON)
        self.assertEqual(calls, self.SENT, r)
        self.assertEqual(r, {"ok": True})

    def test_on_whatever_poll_sees_the_change(self):
        # Codex R748 MT-I206 for the HAL message too: switched off or
        # unhomed, seen by ANY poll of the write thread — no message after
        # it. A PIN: green before the window too (two polls, the second
        # decides and nothing reads after it); the window makes it hold by
        # construction (test_a_held_window_covers_the_admission)
        raw = link_fixture.raw_status(current().stat)
        enabled, homed = raw.enabled, raw.homed
        changes = (("off", lambda: setattr(raw, "enabled", False)),
                   ("unhomed", lambda: setattr(raw, "homed", (0,) * 16)))
        calls = self._hal_calls()

        def run(n, change):
            calls.clear()
            gw_state._comp_open = gw_state._comp_owed = None
            self.reader.snapshot(**COMP_OFF)
            raw.enabled, raw.homed = enabled, homed
            real, box = raw.poll, {"polls": 0, "at": None}

            def poll(*a, **k):
                if threading.current_thread().name.startswith("command"):
                    box["polls"] += 1
                    if box["polls"] == n:
                        box["at"] = len(calls)
                        change()
                return real(*a, **k)
            with mock.patch.object(raw, "poll", poll):
                r = self._send(self.ON, rotary_at_zero=True)
            return box, r
        box, r = run(0, None)
        self.assertEqual((r, calls), ({"ok": True}, self.SENT))
        total = box["polls"]
        self.assertGreaterEqual(total, 1)
        for what, change in changes:
            for n in range(1, total + 1):
                with self.subTest(change=what, poll=n):
                    box, r = run(n, change)
                    self.assertIsNotNone(box["at"], "the change never happened")
                    self.assertNoOn(calls[box["at"]:], (n, r))
                    self.assertFalse(r["ok"], (n, r))

    def test_on_with_a_change_during_the_declarations_read(self):
        # Codex R749 (b) for the HAL message: the declaration is unread (its
        # [KINS] read fails, read again at every decision) and the machine is
        # switched off or unhomed DURING the write thread's first such
        # read — the image is taken after it and refuses. At 344258dc the
        # INI's name took the image before the read (MT-I209's class).
        raw = link_fixture.raw_status(current().stat)
        enabled, homed = raw.enabled, raw.homed
        raw.ini_filename = "/x/machine.ini"
        self.addCleanup(setattr, gw_facts._session, "kins_decl", gw_facts._session.kins_decl)
        calls = self._hal_calls()
        box = {"change": None, "changed": False}

        class Ini:
            def __init__(self, path):
                self.path = path

            def find(self, section, key):
                if (section, key) == ("KINS", "KINEMATICS"):
                    if box["change"] is not None and not box["changed"] and \
                            threading.current_thread().name.startswith("command"):
                        box["changed"] = True
                        box["change"]()
                    raise OSError("not readable")
                return None

            def findall(self, _section, _key):
                return []
        for what, change in (("unchanged", None),
                             ("off", lambda: setattr(raw, "enabled", False)),
                             ("unhomed", lambda: setattr(raw, "homed", (0,) * 16))):
            with self.subTest(what):
                calls.clear()
                raw.enabled, raw.homed = enabled, homed
                gw_facts._session.kins_decl = None
                gw_state._comp_open = gw_state._comp_owed = None
                self.reader.snapshot(**COMP_OFF)
                box.update(change=change, changed=False)
                with mock.patch.object(linuxcnc, "ini", Ini):
                    r = self._send(self.ON, rotary_at_zero=True)
                if change is None:
                    self.assertEqual((r, calls), ({"ok": True}, self.SENT))
                    continue
                self.assertTrue(box["changed"], "the case did not happen")
                self.assertNoOn(calls, r)
                self.assertFalse(r["ok"], r)

    def test_repro_method_change_with_the_compensation_on_now(self):
        calls = self._hal_calls()
        self.reader.snapshot(z_eoffset_enable=True)
        r = self._send({"cmd": "set_compensation_method", "method": 1}, eoffset_enabled=False)
        self.assertEqual(calls, [], r)

    def test_a_link_changed_before_the_write(self):
        calls = self._hal_calls()
        with mock.patch.object(gw_link, "_link_is_current", return_value=False):
            r = self._send({"cmd": "set_compensation_method", "method": 1})
        self.assertEqual(calls, [])
        self.assertEqual(r["error"], gw_link.LINK_CHANGED)

    def test_an_abort_asked_before_the_thread_sends_nothing(self):
        calls = self._hal_calls()
        sign = threading.Event()
        sign.set()
        ctx = contextvars.copy_context()
        ctx.run(gw_state._cmd_abort_sign.set, sign)
        gw_state._shared_status = _payload()

        async def go():
            gw_link._cmd_lock = None
            return await asyncio.create_task(
                gateway.handle_command({"cmd": "set_compensation_method", "method": 1}, True), context=ctx)
        r = asyncio.run(go())
        self.assertEqual(calls, [])
        self.assertEqual(r["error"], gw_state._ABORTED_BEFORE_WRITE)


# ---------------------------------------------------------------------------
# 5b. The HAL message's own checks, in order (_admitted_hal_call)
# ---------------------------------------------------------------------------
class TestAdmittedHalCall(_Base):
    """Sign → Link → admission → Link → sign → message. The first two spare
    the admission a controller it must not judge on; the last two hold for
    what changed while it judged."""

    def setUp(self):
        super().setUp()
        self.calls = self._hal_calls()
        self.asked = []

    def _call(self, *, sign=None, conn=None, during=lambda: None):
        def admit():
            self.asked.append(1)
            during()
            return None
        return gw_state._admitted_hal_call(conn or gw_link.link(), {"x": 1}, admit, sign)

    def _refused(self, why, **kw):
        with self.assertRaises(gw_state._WriteRefused) as cm:
            self._call(**kw)
        self.assertEqual(str(cm.exception), why)
        self.assertEqual(self.calls, [])

    def test_a_held_window_covers_the_admission(self):
        # Codex R748 MT-I206: the admission and the command's right judge ONE
        # image of the write's own status; the message after it reads anew
        conn = gw_link.link()
        st = current().stat
        real, polls = st.poll, [0]

        def poll(*a, **k):
            polls[0] += 1
            return real(*a, **k)
        seen = []

        def admit():
            conn.stat.poll()
            conn.stat.poll()
            seen.append(polls[0])
            return None

        def right(_call=()):
            conn.stat.poll()
            seen.append(polls[0])
            return None
        with mock.patch.object(st, "poll", poll), mock.patch.object(gw_state, "_write_refusal", right):
            with gw_link._write_status(conn):
                self.assertTrue(gw_state._admitted_hal_call(conn, {"x": 1}, admit, None))
                conn.stat.poll()
        self.assertEqual(seen, [1, 1], "one image for the admission and the right")
        self.assertEqual(polls[0], 2, "after the decision: anew")
        self.assertEqual(self.calls, [{"x": 1}])

    def test_admitted_it_is_sent_once(self):
        self.assertTrue(self._call(sign=threading.Event()))
        self.assertEqual((self.asked, self.calls), ([1], [{"x": 1}]))

    def test_aborted_before_it_begins_asks_nothing(self):
        sign = threading.Event()
        sign.set()
        self._refused(gw_state._ABORTED_BEFORE_WRITE, sign=sign)
        self.assertEqual(self.asked, [])

    def test_another_link_before_it_begins_asks_nothing(self):
        old = gw_link.link()
        connect_fake(self)
        self.assertIsNot(gw_link.link(), old)
        self._refused(gw_link.LINK_CHANGED, conn=old)
        self.assertEqual(self.asked, [], "judged on a controller the command did not start on")

    def test_the_link_replaced_during_the_admission(self):
        self._refused(gw_link.LINK_CHANGED, during=lambda: connect_fake(self))
        self.assertEqual(self.asked, [1])

    def test_aborted_during_the_admission(self):
        sign = threading.Event()
        self._refused(gw_state._ABORTED_BEFORE_WRITE, sign=sign, during=sign.set)
        self.assertEqual(self.asked, [1])


class TestDisconnectSign(unittest.TestCase):
    """A client's disconnect while its HAL message is still being admitted:
    nothing is sent (the sign is set BEFORE the cancel, which alone cannot
    stop a thread)."""

    def _run_case(self, *, disconnect):
        entered, release = threading.Event(), threading.Event()
        sent, replies = [], []

        def held():
            entered.set()
            release.wait(10)
            return None

        async def handler(msg, armed, conn_key=None):
            r = await gw_state._admitted_hal_write({"x": 1}, held)
            replies.append(r)
            return {"ok": True}
        with ws_worker._Harness() as h, \
                mock.patch.object(gw_state, "_hal_write", lambda req: (sent.append(dict(req)), True)[1]):
            gateway.handle_command = handler
            with ws_worker.TestClient(gateway.app) as client:
                with client.websocket_connect("/ws") as ws:
                    ws_worker._arm(ws)
                    ws.send_json({"cmd": "mdi", "text": "G4 P0"})
                    self.assertTrue(entered.wait(5), "the admission never began")
                    if not disconnect:
                        release.set()
                        ws_worker._drain(ws, 5.0, 0.5, stop=lambda f: ws_worker._is_reply(f, "mdi"))
                if disconnect:
                    hits = h.wait_tag("ws.command_cancelled_on_disconnect", 5.0)
                    release.set()
                    self.assertTrue(hits, "the disconnect never reached the command")
                    self.assertTrue(h.wait_tag("ws.disconnect", 5.0))
                    end = time.monotonic() + 0.3   # a late message would land here
                    while not sent and time.monotonic() < end:
                        time.sleep(0.01)
        return sent, replies

    def test_connected_it_is_sent(self):
        self.assertEqual(self._run_case(disconnect=False), ([{"x": 1}], [True]))

    def _released_by(self, name, when, act):
        """A command whose admission is held in its thread until `name` (a
        function the ending path calls right after its cancel, in the same
        step) runs; `act(client)` ends the connection or the gateway."""
        entered, release, ended = threading.Event(), threading.Event(), threading.Event()
        observed, sent = [], []
        real, call = getattr(link_fixture.home(name), name), gw_state._admitted_hal_call

        def held():
            entered.set()
            return None if release.wait(5) else "timed out"

        def freed(*a, **kw):
            if entered.is_set() and not release.is_set() and when(*a, **kw):
                release.set()
                observed.append(ended.wait(2))   # the thread ran to its end before the worker's next step
            return real(*a, **kw)

        def call_to_end(*a, **kw):
            try:
                return call(*a, **kw)
            finally:
                ended.set()

        async def handler(msg, armed, conn_key=None):
            await gw_state._admitted_hal_write({"x": 1}, held)
            return {"ok": True}
        with ws_worker._Harness() as h, mock.patch.object(link_fixture.home(name), name, freed), \
                mock.patch.object(gw_state, "_admitted_hal_call", call_to_end), \
                mock.patch.object(gw_state, "_hal_write", lambda req: (sent.append(dict(req)), True)[1]):
            gateway.handle_command = handler
            act(h, entered)
        self.assertEqual(observed, [True], "the thread was not released in the window")
        return sent

    def test_a_thread_released_right_after_the_disconnects_cancel(self):
        # MT-I139: before the worker handles its CancelledError
        def act(h, entered):
            with ws_worker.TestClient(gateway.app) as client:
                with client.websocket_connect("/ws") as ws:
                    ws_worker._arm(ws)
                    ws.send_json({"cmd": "mdi", "text": "G4 P0"})
                    self.assertTrue(entered.wait(5))
                self.assertTrue(h.wait_tag("ws.disconnect", 5.0))
        self.assertEqual(self._released_by("_drain_queue", lambda q: not gw_state._clients, act), [])

    def test_disconnected_during_the_admission_sends_nothing(self):
        self.assertEqual(self._run_case(disconnect=True), ([], []))


    def test_a_thread_released_right_after_the_shutdowns_cancel(self):
        # the same window at the gateway's own end (_cancel_bg_tasks)
        entered, release, sent = threading.Event(), threading.Event(), []

        def held():
            entered.set()
            return None if release.wait(5) else "timed out"
        saved = dict(gw_state._clients), set(gw_state._bg_tasks)
        self.addCleanup(lambda: (gw_state._clients.clear(), gw_state._clients.update(saved[0]),
                                 gw_state._bg_tasks.clear(), gw_state._bg_tasks.update(saved[1])))
        connect_fake(self)

        async def go():
            gw_state._clients.clear()
            gw_state._bg_tasks.clear()
            sign, ctx = threading.Event(), contextvars.copy_context()
            ctx.run(gw_state._cmd_abort_sign.set, sign)
            task = gw_state.register_bg_task(asyncio.create_task(
                gw_state._admitted_hal_write({"x": 1}, held), context=ctx))
            busy, idle = (gateway.ClientState(ip="t", ws=None) for _ in range(2))
            busy.cmd_abort_sign, busy.cmd_inflight_msg = sign, {"cmd": "mdi", "text": "x"}
            gw_state._clients.update({99: busy, 98: idle})
            self.assertTrue(await asyncio.to_thread(entered.wait, 5))
            tasks = gateway._cancel_bg_tasks()
            release.set()
            self.assertEqual(tasks, [task])
            return await asyncio.gather(*tasks, return_exceptions=True)
        with mock.patch.object(gw_state, "_hal_write", lambda req: (sent.append(dict(req)), True)[1]):
            out = asyncio.run(go())
        self.assertEqual(sent, [])
        self.assertIsInstance(out[0], (asyncio.CancelledError, gw_state._WriteRefused))


class TestServerSideEnd(unittest.TestCase):
    """The GATEWAY ends a connection (Codex R688 MT-I142): the end is decided
    before the goodbye and the close are awaited. From that step on the
    message in admission stays unsent and nothing queued begins but a stop; a
    disarm acted when it was received (stage 3a)."""

    def _end(self, code, trigger, *, armed=True, queue=(), disarm=False):
        """`trigger(client, ws)` makes the gateway close with `code`; the held
        thread is released only inside that close. Returns (what reached HAL,
        the commands begun, the traces)."""
        entered, release, ended, waited = (threading.Event() for _ in range(4))
        sent, begun, at, holds = [], [], [], []
        call, close, hold = gw_state._admitted_hal_call, gateway.WebSocket.close, gw_lane._actions.hold

        def held():
            entered.set()
            return None if release.wait(8) else "timed out"

        def call_to_end(*a, **kw):
            try:
                return call(*a, **kw)
            finally:
                ended.set()

        async def handler(msg, armed_now, conn_key=None):
            begun.append(msg.get("text") or msg["cmd"])
            if msg["cmd"] == "mdi":
                await gw_state._admitted_hal_write({"n": msg["text"]}, held if msg["text"] == "first" else lambda: None)
            return {"ok": True}

        async def at_close(ws, code=1000, reason=None):
            if not at:
                at.append(code)
                release.set()
                await asyncio.to_thread(ended.wait, 2)
                await asyncio.sleep(0.05)      # the worker goes on while the close waits
                waited.set()
            await close(ws, code=code, reason=reason)

        def call_later(client):
            # every queued frame read, then the end
            async def go():
                (c,), end = gw_state._clients.values(), time.monotonic() + 3
                while (c.cmd_queue.qsize() < len(queue) or (disarm and c.armed)) and time.monotonic() < end:
                    await asyncio.sleep(0.005)
                self.assertEqual((c.cmd_queue.qsize(), c.armed), (len(queue), armed and not disarm))
                await trigger(c)
            client.portal.call(go)
        with ws_worker._Harness() as h, mock.patch.object(gateway.WebSocket, "close", at_close), \
                mock.patch.object(gw_state, "_admitted_hal_call", call_to_end), \
                mock.patch.object(gw_lane._actions, "hold",
                                  lambda *a, **kw: (holds.append(hold(*a, **kw)), holds[-1])[1]), \
                mock.patch.object(gw_state, "_hal_write", lambda req: (sent.append(req["n"]), True)[1]):
            gateway.handle_command = handler
            with ws_worker.TestClient(gateway.app) as client:
                try:
                    with client.websocket_connect("/ws") as ws:
                        if armed:
                            ws_worker._arm(ws)
                        ws.send_json({"cmd": "mdi", "text": "first"})
                        self.assertTrue(entered.wait(4))
                        for m in (*queue, *(({"cmd": "arm", "armed": False},) if disarm else ())):
                            ws.send_json(m)
                        call_later(client)
                        self.assertTrue(waited.wait(5), "the gateway never closed")
                except (asyncio.CancelledError, futures.CancelledError):
                    pass   # the cancelled endpoint is the test session's own task
                self.assertTrue(h.wait_tag("ws.disconnect", 5.0))
            self.assertEqual(at, [code])
            self.assertTrue(ended.is_set())
            # a leaked hold stops every idle parse for good
            self.assertGreaterEqual(len(holds), 1)
            self.assertTrue(ws_worker._until(lambda: not any(a.held for a in holds)),
                            [(a.what, a.held, a.handler) for a in holds])
            return sent, begun, h

    async def _cancel_endpoint(self, _client):
        ws_endpoint_task().cancel()

    async def _end_connection(self, c):
        (cid, _c), = gw_state._clients.items()
        await gateway._end_ws_connection(c.ws, c, cid, ws_endpoint_task(), "status send delivered nothing")

    async def _stall(self, c):
        gateway._HB_STALL_SEC = 0.05   # the harness restores it

    QUEUE = ({"cmd": "mdi", "text": "second"}, {"cmd": "jog_stop", "axis": 0}, {"cmd": "arm", "armed": True},
             {"cmd": "mdi", "text": "third"})

    def _check(self, code, trigger, **kw):
        sent, begun, h = self._end(code, trigger, queue=self.QUEUE, **kw)
        self.assertEqual(sent, [])
        self.assertEqual(begun, ["first", "jog_stop"])
        self.assertEqual([c for f in h.tags("ws.command_dropped_on_disconnect") for c in f["cmds"]],
                         ["mdi", "arm", "mdi"], "each dropped command is named once")
        self.assertEqual(len(h.tags("ws.arm_dropped_on_disconnect")), 1)

    def test_a_server_shutdowns_cancel_of_the_endpoint(self):
        self._check(1001, self._cancel_endpoint)

    def test_a_terminal_send_outcome(self):
        self._check(1011, self._end_connection)

    def test_a_silent_disarmed_client(self):
        self._check(1000, self._stall, armed=False)

    def test_a_disarm_behind_a_command_owes_one_stop_before_the_end(self):
        """The disarm acts at its receipt (stage 3a), past a full queue and a
        command in admission: that one is not sent, and the connection's end
        owes no second stop."""
        stops = []

        async def stop(lk):
            stops.append(lk)
            return []
        with mock.patch.object(gateway, "_jog_stop_for_client", stop):
            sent, begun, h = self._end(1011, self._end_connection, queue=({"cmd": "mdi", "text": "second"},),
                                       disarm=True)
        self.assertEqual((sent, begun), ([], ["first"]))
        self.assertEqual(len(stops), 1)
        self.assertEqual(len(h.tags("safety.explicit_disarmed")), 1)
        self.assertEqual(h.tags("safety.disconnect_disarmed"), [])

    def test_two_ends_in_one_step_are_one_end(self):
        """The reply's send and the status send both gave up on a stalled
        peer, and their closes end in the same step (round gate 5): the reader
        is cancelled ONCE. Two cancels read as the server's shutdown — the
        peer got `server_shutdown`, the endpoint ended cancelled."""
        whys = ("mdi send delivered nothing", "status send delivered nothing")
        waiting = []

        async def both():
            (cid, c), = gw_state._clients.items()
            gone, task = asyncio.Event(), ws_endpoint_task()

            async def close(_ws, code=1000, reason=None):
                waiting.append(code)
                await gone.wait()
            with mock.patch.object(gateway.WebSocket, "close", close):
                ends = [asyncio.ensure_future(gateway._end_ws_connection(c.ws, c, cid, task, why)) for why in whys]
                try:
                    for _ in range(200):      # bounded: an end that never closes fails below
                        if len(waiting) == 2:
                            break
                        await asyncio.sleep(0.005)
                finally:
                    gone.set()
                    await asyncio.gather(*ends)
        with ws_worker._Harness() as h, ws_worker.TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as ws:   # a cancelled endpoint raises at this exit
                ws_worker._arm(ws)
                client.portal.call(both)
                self.assertTrue(h.wait_tag("ws.disconnect", 5.0))
            self.assertEqual(waiting, [1011, 1011])
            self.assertEqual([f["why"] for f in h.tags("ws.connection_ended")], [whys[0]])
            self.assertEqual([f["reason"] for f in h.tags("ws.disconnect")], [f"ended: {whys[0]}"])
            self.assertEqual(h.tags("ws.shutdown_goodbye_sent") + h.tags("ws.shutdown_goodbye_failed"), [])

    def test_a_silent_client_is_gone_while_its_close_goes_on(self):
        """The WS library's close waits up to 20 s for the peer's answer: the
        connection is over at the end's own bound (status truth stage 2), and
        that close runs to its end beside it."""
        entered, let, returned = (threading.Event() for _ in range(3))
        real, codes = gateway.WebSocket.close, []

        async def close(ws, code=1000, reason=None):
            codes.append((code, reason))
            entered.set()
            try:
                await asyncio.to_thread(let.wait, 5)
                returned.set()             # never reached by a close cut short
            finally:
                await real(ws, code=code, reason=reason)
        with ws_worker._Harness() as h, ws_worker.TestClient(gateway.app) as client:
            try:
                with client.websocket_connect("/ws"), mock.patch.object(gateway.WebSocket, "close", close):
                    self.assertTrue(ws_worker._until(lambda: len(gw_state._clients) == 1))
                    (c,) = gw_state._clients.values()
                    gateway._HB_STALL_SEC = 0.05   # the harness restores it
                    try:
                        self.assertTrue(entered.wait(4))
                        self.assertTrue(h.wait_tag("ws.disconnect", gateway._END_CLOSE_S + 1))
                        self.assertEqual((c.ending, gw_state._clients), ("heartbeat timeout", {}))
                        self.assertFalse(returned.is_set(), "else this shows nothing")
                    finally:
                        let.set()
                    self.assertTrue(returned.wait(2), "the close was cut short")
            except (asyncio.CancelledError, futures.CancelledError):
                pass   # the cancelled endpoint is the test session's own task
        self.assertTrue(returned.is_set())
        self.assertEqual(codes, [(1000, "Heartbeat timeout")])

    def test_an_end_signs_every_command_but_a_stop(self):
        for msg, signed in (({"cmd": "mdi", "text": "x"}, True), ({"cmd": "arm", "armed": True}, True),
                            ({"cmd": "jog_stop", "axis": 0}, False),
                            ({"cmd": "cycle_pause"}, False), ({"cmd": "spindle_stop"}, False)):
            with self.subTest(msg=msg):
                c = gateway.ClientState(ip="t", ws=None)
                c.cmd_abort_sign, c.cmd_inflight_msg = threading.Event(), msg
                self.assertTrue(gateway._connection_ends(c, "disconnect"))
                self.assertEqual(c.cmd_abort_sign.is_set(), signed)

    def test_the_lifespans_end_ends_every_connection_first(self):
        # before the goodbye broadcast is awaited
        seen = []
        saved = dict(gw_state._clients)
        self.addCleanup(lambda: (gw_state._clients.clear(), gw_state._clients.update(saved)))

        async def send(ws, obj):
            seen.append((obj["type"], c.ending, c.cmd_abort_sign.is_set()))
        ws = SimpleNamespace(close=mock.AsyncMock())
        c = gateway.ClientState(ip="t", ws=ws)
        c.cmd_abort_sign, c.cmd_inflight_msg = threading.Event(), {"cmd": "mdi", "text": "x"}
        with ws_worker._Harness(), mock.patch.object(gateway, "ws_send_json", send):
            with ws_worker.TestClient(gateway.app) as client:
                client.portal.call(gw_state._clients.__setitem__, 77, c)
        self.assertEqual(seen, [("server_shutdown", "shutdown", True)])


# ---------------------------------------------------------------------------
# 6. The tool-change confirmation (MT683-02, MT684-02, R685 note)
# ---------------------------------------------------------------------------
class TestConfirmToolChange(_Base):

    def setUp(self):
        super().setUp()
        rt = gw_state._status_runtime
        for name in ("tool_change_seq", "tool_change_tool"):
            self.addCleanup(setattr, rt, name, getattr(rt, name))
        rt.tool_change_seq, rt.tool_change_tool = 41, 7
        gw_tools._tool_change_confirmed = None
        self.reader.snapshot(tool_change=True, tool_prep_number=7, z_eoffset_enable=False)
        gw_state._shared_status = _payload(tool_change_requested=True)

    def _confirm(self):
        return _run(gateway.handle_command({"cmd": "confirm_tool_change", "request": 41}, True))

    def test_delivered_and_booked(self):
        calls = self._hal_calls()
        self.assertEqual(self._confirm(), {"ok": True})
        self.assertEqual(calls, [{"tool_changed": True}])
        self.assertEqual(gw_tools._tool_change_confirmed, 41)

    def _changed_as_the_thread_decides(self, **snap):
        """The reader changes after the loop's check, as the write thread's
        decision opens — before its ONE snapshot (Codex R748 MT-I206: a
        second read inside the decision is the same image)."""
        from test_button_gates import closing_at_thread_read
        calls = self._hal_calls()
        count, patch = closing_at_thread_read(1, lambda: self.reader.snapshot(**snap))
        with patch:
            r = self._confirm()
        self.assertEqual(count[0], 1, "the thread's decision opened once")
        self.assertEqual(calls, [], r)
        self.assertIsNone(gw_tools._tool_change_confirmed)
        return r

    def test_withdrawn_between_the_check_and_the_thread(self):
        r = self._changed_as_the_thread_decides(tool_change=False, tool_prep_number=7, z_eoffset_enable=False)
        self.assertEqual(r["error"], "No tool change pending")

    def test_replaced_by_the_next_tool_in_the_thread(self):
        r = self._changed_as_the_thread_decides(tool_change=True, tool_prep_number=8, z_eoffset_enable=False)
        self.assertFalse(r["ok"], r)

    def test_the_program_does_not_go_on_under_a_foreign_on(self):
        """The confirmation lets it go on, like a Resume (Codex R842 MT-I353):
        a compensation on, or left in Z, where the tool can tilt."""
        on = dict(tool_change=True, tool_prep_number=7, z_eoffset_enable=True, z_eoffset=-0.4)
        left = {**on, "z_eoffset_enable": False}
        for what, pins in (("on", on), ("left", left)):
            for tilts in (True, False):
                with self.subTest(what, tilts=tilts), mock.patch.object(gateway._status_runtime_mod, "can_tilt", lambda *_a, t=tilts: t):
                    gw_tools._tool_change_confirmed = None
                    self.reader.snapshot(**pins)
                    calls = self._hal_calls()
                    self.assertIs(self._confirm()["ok"], not tilts)
                    self.assertEqual((calls, gw_tools._tool_change_confirmed), ([], None) if tilts else ([{"tool_changed": True}], 41))

    def test_switched_on_between_the_check_and_the_thread(self):
        with mock.patch.object(gateway._status_runtime_mod, "can_tilt", lambda *_a: True):
            r = self._changed_as_the_thread_decides(tool_change=True, tool_prep_number=7, z_eoffset_enable=True, z_eoffset=-0.4)
        self.assertFalse(r["ok"], r)

    def _preempt_case(self, *, hold_in):
        """The confirmation as a client's in-flight command; `hold_in`:
        'write' holds inside the HAL message, 'admit' inside the thread's
        check. An abort from another client preempts while it is held."""
        sent = []
        entered, release = threading.Event(), threading.Event()

        def hal(req):
            if hold_in == "write":
                entered.set()
                release.wait(5)
            sent.append(dict(req))
            return True
        real = gw_tools._tool_change_request_refusal
        n = [0]

        def refusal(request, snap):
            n[0] += 1
            if hold_in == "admit" and n[0] == 2:
                entered.set()
                release.wait(5)
            return real(request, snap)
        clients = dict(gw_state._clients)
        self.addCleanup(lambda: (gw_state._clients.clear(), gw_state._clients.update(clients)))

        async def go():
            gw_link._cmd_lock = None
            sign = threading.Event()
            ctx = contextvars.copy_context()
            ctx.run(gw_state._cmd_abort_sign.set, sign)
            task = asyncio.create_task(
                gateway.handle_command({"cmd": "confirm_tool_change", "request": 41}, True), context=ctx)
            client = SimpleNamespace(cmd_inflight_task=task, cmd_inflight="confirm_tool_change",
                                     cmd_inflight_since_mono=time.monotonic(), cmd_preempted_by=None,
                                     cmd_abort_sign=sign)
            gw_state._clients.clear()
            gw_state._clients[99] = client
            # bounded: a write that never asks in its thread ends red, not hung
            end = time.monotonic() + 5
            while not entered.is_set() and not task.done() and time.monotonic() < end:
                await asyncio.sleep(0.005)
            if not entered.is_set():
                release.set()
                await asyncio.gather(task, return_exceptions=True)
                return "never held in " + hold_in
            gateway._preempt_inflight("abort", 1)
            release.set()   # the held work goes on at once (Codex R685 note)
            try:
                await task
                return "finished"
            except asyncio.CancelledError:
                return "cancelled"
        with mock.patch.object(gw_state, "_hal_write", hal), \
                mock.patch.object(gw_tools, "_tool_change_request_refusal", refusal):
            outcome = asyncio.run(go())
        return outcome, sent

    def test_preempted_after_the_send_is_booked_before_the_cancel(self):
        outcome, sent = self._preempt_case(hold_in="write")
        self.assertEqual(outcome, "cancelled")
        self.assertEqual(sent, [{"tool_changed": True}], "exactly one message")
        self.assertEqual(gw_tools._tool_change_confirmed, 41, "booked although preempted (MT684-02)")
        r = self._confirm()
        self.assertEqual(r["error"], "Tool change already confirmed")

    def test_preempted_before_the_write_began_sends_nothing(self):
        outcome, sent = self._preempt_case(hold_in="admit")
        self.assertEqual(outcome, "cancelled")
        self.assertEqual(sent, [], "a write not begun at the abort stays unwritten (R685)")
        self.assertIsNone(gw_tools._tool_change_confirmed)


# ---------------------------------------------------------------------------
# 7. Step and Resume (MT683-03, MT684-01, MT685-01, MT686-01)
# ---------------------------------------------------------------------------
class TestStepAndResume(_Base):

    def setUp(self):
        super().setUp()
        st = current().stat
        st.task_mode = linuxcnc.MODE_AUTO
        st.interp_state, st.paused = linuxcnc.INTERP_PAUSED, True

    def _auto_steps(self):
        return [a for n, a, _k in self.cmd.calls if n == "auto" and a and a[0] == linuxcnc.AUTO_STEP]

    def _paused_state(self):
        return dict(task_mode=linuxcnc.MODE_AUTO, interp_state=linuxcnc.INTERP_PAUSED, paused=True)

    def test_a_step_in_a_pause_without_a_record_still_steps(self):
        # R686: AUTO + INTERP_PAUSED, the gateway recorded no start
        gw_start._run_basis = None
        r = self._send({"cmd": "auto_step"}, **self._paused_state())
        self.assertEqual(r, {"ok": True})
        self.assertEqual(len(self._auto_steps()), 1)
        self.assertIsNone(gw_start._run_basis, "no record made for a continuation")

    def test_a_step_in_a_pause_keeps_the_running_record(self):
        rb = {"run_id": 7, "state": "sent", "start_line": 2}
        gw_start._run_basis = rb
        self._send({"cmd": "auto_step"}, **self._paused_state())
        self.assertIs(gw_start._run_basis, rb)
        self.assertEqual((rb["run_id"], rb["state"], rb["start_line"]), (7, "sent", 2))

    def test_idle_with_the_pause_flag_is_a_continuation(self):
        # INTERP_IDLE + the pause flag: both predicates true; the branch is the
        # pause (interp_terms), and the record stays (R685 second case)
        st = current().stat
        st.interp_state, st.paused = linuxcnc.INTERP_IDLE, True
        rb = {"run_id": 7, "state": "sent", "start_line": 2}
        gw_start._run_basis = rb
        r = self._send({"cmd": "auto_step"}, task_mode=linuxcnc.MODE_AUTO,
                       interp_state=linuxcnc.INTERP_IDLE, paused=True)
        self.assertEqual(r, {"ok": True})
        self.assertIs(gw_start._run_basis, rb)
        self.assertEqual(len(self._auto_steps()), 1)

    def test_interp_paused_without_the_flag_is_a_pause(self):
        # ONE pause definition (MT683-03): INTERP_PAUSED counts while the flag lags
        st = current().stat
        st.interp_state, st.paused = linuxcnc.INTERP_PAUSED, False
        rb = {"run_id": 9, "state": "sent", "start_line": 0}
        gw_start._run_basis = rb
        r = self._send({"cmd": "auto_step"}, task_mode=linuxcnc.MODE_AUTO,
                       interp_state=linuxcnc.INTERP_PAUSED, paused=False)
        self.assertEqual(r, {"ok": True})
        self.assertEqual(len(self._auto_steps()), 1)
        self.assertIs(gw_start._run_basis, rb)

    def test_power_lost_between_the_branch_and_the_write(self):
        # MT684-01 test_pause: the pause still holds, only `enabled` drops
        self._change_at_read(1, lambda: setattr(current().stat, "enabled", False))
        r = self._send({"cmd": "auto_step"}, **self._paused_state())
        self.assertFalse(r["ok"], r)
        self.assertEqual(self._auto_steps(), [])

    def _idle_in_manual(self):
        self._mode_follows()
        st = current().stat
        st.task_mode, st.interp_state, st.paused = linuxcnc.MODE_MANUAL, linuxcnc.INTERP_IDLE, False
        for name, value in (("_start_entry", None), ("_start_guard", None), ("_toolsetter_sync", (None, {})),
                            ("_coord_start_read", None)):
            p = mock.patch.object(link_fixture.home(name), name, mock.AsyncMock(return_value=value))
            p.start()
            self.addCleanup(p.stop)
        # no start question here (test_start_ask_gateway's): the step's own writes
        p = mock.patch.object(gw_start, "_start_ctx_from", return_value=None)
        p.start()
        self.addCleanup(p.stop)

    def test_a_step_from_idle_switches_to_auto_and_steps(self):
        self._idle_in_manual()
        r = self._send({"cmd": "auto_step"})
        self.assertTrue(r["ok"], r)
        self.assertEqual([n for n in self._names() if n in ("mode", "auto")], ["mode", "auto"])

    def test_a_pause_since_the_branch_stops_a_step_from_idle_before_auto(self):
        # MT684-01: the step CLASS is open in a pause too — the start's own
        # state is what refuses, before the switch to AUTO
        self._idle_in_manual()
        self._change_at_read(1, lambda: setattr(current().stat, "paused", True))
        r = self._send({"cmd": "auto_step"})
        self.assertEqual(r, {"ok": False, "error": gw_start._STEP_STATE_CHANGED})
        self.assertEqual([n for n in self._names() if n in ("mode", "auto")], [])

    def test_resume_on_the_current_read(self):
        self._change_at_read(1, lambda: setattr(current().stat, "paused", False) or
                             setattr(current().stat, "interp_state", linuxcnc.INTERP_IDLE))
        r = self._send({"cmd": "cycle_resume"}, **self._paused_state())
        self.assertFalse(r["ok"], r)
        self.assertNotIn("auto", self._names())

    def test_resume_never_joins_two_polls(self):
        """Codex R695 MT-I145, stage 1's side: power from a poll with nothing
        paused, the pause from the next one with the machine off — the status
        poller polled while the class was read field by field."""
        st, real, polled = current().stat, status_runtime.homed_of, []
        writer = threading.local()

        def between(*a):
            if getattr(writer, "asked", False) and not polled:
                polled.append(True)
                st.enabled, st.interp_state, st.paused = False, linuxcnc.INTERP_PAUSED, True
                with futures.ThreadPoolExecutor(1) as pool:
                    pool.submit(gateway._poll_and_serialize).result(timeout=5)
            return real(*a)
        asked = gw_state._controller_gate_refusal

        def ask(gate, armed):
            writer.asked = True
            try:
                return asked(gate, armed)
            finally:
                writer.asked = False
        self._change_at_read(1, lambda: (setattr(st, "paused", False), setattr(st, "interp_state", linuxcnc.INTERP_IDLE)))
        with mock.patch.object(status_runtime, "homed_of", between), \
                mock.patch.object(gw_state, "_controller_gate_refusal", ask):
            r = self._send({"cmd": "cycle_resume"}, **self._paused_state())
        self.assertEqual((r["ok"], polled, self._names()), (False, [True], []), r)

    def test_resume_unchanged_is_sent(self):
        r = self._send({"cmd": "cycle_resume"}, **self._paused_state())
        self.assertEqual(r, {"ok": True})
        self.assertEqual([a[0] for n, a, _k in self.cmd.calls if n == "auto"], [linuxcnc.AUTO_RESUME])


class TestRunRecordIntent(_Base):
    """_begin_run_basis decides by the branch the Step chose (R685 / R686)."""

    def test_continue_leaves_the_record_and_returns_none(self):
        rb = {"run_id": 3, "state": "sent", "start_line": 5}
        gw_start._run_basis = rb
        current().stat.interp_state, current().stat.paused = linuxcnc.INTERP_IDLE, True
        out = asyncio.run(gw_start._begin_run_basis(0, step=True, intent="continue"))
        self.assertIsNone(out)
        self.assertIs(gw_start._run_basis, rb)

    def test_continue_without_a_record_stays_without_one(self):
        gw_start._run_basis = None
        out = asyncio.run(gw_start._begin_run_basis(0, step=True, intent="continue"))
        self.assertIsNone(out)
        self.assertIsNone(gw_start._run_basis)

    def test_start_on_a_pause_is_refused_before_auto(self):
        current().stat.interp_state, current().stat.paused = linuxcnc.INTERP_PAUSED, True
        with self.assertRaisesRegex(gw_state._WriteRefused, "press again"):
            asyncio.run(gw_start._begin_run_basis(0, step=True, intent="start"))

    def test_start_on_idle_with_the_pause_flag_is_refused(self):
        current().stat.interp_state, current().stat.paused = linuxcnc.INTERP_IDLE, True
        with self.assertRaises(gw_state._WriteRefused):
            asyncio.run(gw_start._begin_run_basis(0, step=True, intent="start"))

    def test_without_an_intent_the_old_rule(self):
        # a program start (no branch): INTERP_IDLE makes a record as before
        current().stat.interp_state, current().stat.paused = linuxcnc.INTERP_IDLE, True
        gw_start._run_basis = None
        out = asyncio.run(gw_start._begin_run_basis(0, step=False))
        self.assertIsNotNone(out)
        self.assertIs(gw_start._run_basis, out)

    def test_the_record_names_the_program_whose_text_it_read(self):
        """Codex R702 MT-I155: another load between the text and the record —
        its identity never stands beside the first one's file."""
        current().stat.interp_state, current().stat.paused = linuxcnc.INTERP_IDLE, False
        program = gateway_util.LoadedProgram()
        load_program(program, "/a.ngc", gen=3)
        self.enterContext(mock.patch.object(gw_state._status_runtime, "program", program))

        def read(_path):
            load_program(program, "/b.ngc", before="/a.ngc", gen=4)
            return "text of a"
        with mock.patch.object(gateway, "program_source", read):
            out = asyncio.run(gw_start._begin_run_basis(0))
        self.assertEqual(program.loaded, "/b.ngc")
        self.assertEqual((out["file"], out["program_id"]), ("/a.ngc", f"{gw_state._TRIP_EPOCH}.3"))


# ---------------------------------------------------------------------------
# 7b. A Step from idle through the handler, with the real start question:
#     the run record's own read decides the branch too (MT-I140)
# ---------------------------------------------------------------------------
class TestStepStartRecord(ask.StartAskBase):

    def _autos(self):
        return [a for n, a, _k in self.cmd.calls if n == "auto"]

    def _at_the_record(self, before, after=lambda: None):
        real = gw_start._begin_run_basis

        async def wrapped(*a, **kw):
            before()
            try:
                return await real(*a, **kw)
            finally:
                after()
        p = mock.patch.object(gw_start, "_begin_run_basis", wrapped)
        p.start()
        self.addCleanup(p.stop)

    def _clear(self):
        return self.start(cmd="auto_step", check={"calc": "ended", "result": "full-clear", "version": 10})

    def test_a_step_from_idle_is_sent(self):
        r = self.send(self._clear())
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(self._autos()), 1)

    def test_a_pause_only_at_the_record(self):
        # R685 idle_swap through the handler: without run_intent="start" the
        # record of the paused run would stand and the step go out
        st = ask.current().stat

        def pause():
            self.publish(11)
            st.interp_state, st.paused = linuxcnc.INTERP_PAUSED, True

        def back():
            st.interp_state, st.paused = linuxcnc.INTERP_IDLE, False
        self._at_the_record(pause, back)
        r = self.send(self._clear())
        self.assertEqual(r, {"ok": False, "error": gw_start._STEP_STATE_CHANGED})
        self.assertEqual(self._autos(), [])

    def _unchecked(self):
        msg = self.start(cmd="auto_step", check={"calc": "none"})
        self.verdict = (False, "a parse runs or is pending")
        ask_id = self.send(msg)["ask"]["ask_id"]
        return {**msg, "consent": {"ask_id": ask_id, "kind": "unchecked"}}

    def test_an_unchecked_start_is_sent(self):
        r = self.send(self._unchecked())
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(self._autos()), 1)

    def test_a_failed_poll_at_the_record(self):
        # consent given, every other read fine: the branch stays unproven here
        msg, st, failed = self._unchecked(), ask.current().stat, []

        def fail():
            def poll():
                st.__dict__.pop("poll", None)   # once
                failed.append(1)
                raise RuntimeError("record STAT unavailable")
            st.poll = poll
        self._at_the_record(fail)
        r = self.send(msg)
        self.assertEqual(failed, [1])
        self.assertEqual(r, {"ok": False, "error": gw_state._STATUS_NOT_READ})
        self.assertEqual(self._autos(), [])


# ---------------------------------------------------------------------------
# 8. The status build's soft-limit callback takes THIS poll's kinematics
# ---------------------------------------------------------------------------
class TestSoftLimitKins(_Base):

    def test_the_given_policy_decides_not_the_snapshot(self):
        self._switchable(twp=True)
        gw_state._shared_status = _payload(kins_type=0)       # the previous poll: identity
        now = gw_state._policy_state_from_payload(_payload(kins_type=1), True, kins_switchable=True,
                                                 twp_capable=True)
        self.assertEqual(gateway._sl_kins_class(now), 1)
        self.assertEqual(gateway._sl_kins_class(), 0, "without a policy: the snapshot, as before")

    def test_the_status_build_hands_its_policy_over(self):
        from test_status_runtime import TestPollStatus
        seen = []
        rt = status_runtime.StatusRuntime(
            get_stat=lambda: TestPollStatus()._stat(), get_err=lambda: None, reader_get=lambda _k: None,
            get_tool_tbl_path=lambda: None, load_tool_library=lambda: {}, get_fb_scale=lambda: 60,
            get_soft_limit=lambda p: (seen.append(p), ([], None))[1])
        rt.poll_status()
        self.assertEqual(len(seen), 1)
        self.assertTrue(hasattr(seen[0], "kins_type"), "the policy the build made")

    def test_the_gateways_own_runtime_passes_it_on(self):
        seen = []
        with mock.patch.object(gateway, "_sl_status_now", lambda p=None: (seen.append(p), ([], None))[1]):
            gw_state._status_runtime._get_soft_limit("this poll's policy")
        self.assertEqual(seen, ["this poll's policy"])


# ---------------------------------------------------------------------------
# 9. Feature jobs: their class on a current read too
# ---------------------------------------------------------------------------
class TestFeatureJobGate(_Store, _Base):

    def setUp(self):
        super().setUp()
        self.make_store()
        self.put("toolsetter", dict(TOOLSETTER))   # set up: else that refuses first
        self._mode_follows()

    def _measure(self):
        return self._send({"cmd": "tool_measure", "tool": 5}, task_mode=linuxcnc.MODE_MDI)

    def test_a_tool_measure_runs(self):
        r = self._measure()
        self.assertTrue(r["ok"], r)
        self.assertEqual(self._mdi_lines()[-1], "T5 M600")

    def test_a_rotary_turned_since_the_snapshot(self):
        """The snapshot still says zero; the poll in the write's thread does not."""
        st = current().stat
        st.axis_mask = 0b101111                      # X Y Z A C
        for pos, why in (((0,) * 9, None), ((0, 0, 0, 10.0, 0, 0, 0, 0, 0), ROTARY_FIRST), ((0, 0, 0, 0, 0, -90.0, 0, 0, 0), ROTARY_FIRST),
                         ((0, 0, 0, 0, 0, 720.0, 0, 0, 0), None), (None, ROTARY_NOT_READ)):
            with self.subTest(pos):
                before = len(self._mdi_lines())
                st.actual_position = pos
                r = self._measure()
                self.assertEqual((r["ok"], r.get("error")), (why is None, why), r)
                self.assertEqual(len(self._mdi_lines()) > before, why is None, "refused = nothing sent, no value either")

    def test_no_measurement_while_an_on_is_on_its_way(self):
        """Codex R825 MT-I315 (PENDING): sent and not answered, or answered with
        a map while the enable is still down. It asks nobody whose it is."""
        for pins, owed in (({**COMP_OFF}, frozenset((23, 24))), ({**COMP_OFF, "comp_map_on": 3, "comp_on_done": 23}, None)):
            self.reader.snapshot(**pins)
            gw_state._comp_owed = owed
            r = self._measure()
            self.assertEqual((r["ok"], r["error"]), (False, COMP_COMING), pins)
            self.assertNotIn("T5 M600", self._mdi_lines())
        self.reader.snapshot(**COMP_OFF)
        gw_state._comp_owed = None
        self.assertTrue(self._measure()["ok"])

    def test_not_homed_since_the_snapshot(self):
        current().stat.homed = (0,) * 9
        r = self._measure()
        self.assertFalse(r["ok"], r)
        self.assertEqual(r["error"], gw_state._controller_gate_refusal("machineFrame", True))
        self.assertEqual([n for n in self._names() if n in ("mode", "mdi")], [])


class TestCalibrationReset(cal._Base):
    """MT-I138 (plan v3 §8): Reset's machine write is judged by ITS class,
    `probe` — Apply's stays `ready`. The record is stored before either."""

    def setUp(self):
        super().setUp()
        self.stat.axis_mask = 0b111
        self.reader = ReaderStandIn(self, gateway, COMP_OFF)

    def _reset(self):
        r = self.send({"cmd": "cal_reset"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.rec()["value"], 0.0, "stored in every case")
        return r["machine"]

    def _not_written(self):
        why = gw_state._controller_gate_refusal("probe", True)
        self.assertIsNotNone(why)
        self.assertIsNone(gw_state._controller_gate_refusal("ready", True), "only `probe` refuses here")
        return {"outcome": "saved_not_written", "why": why}

    def test_compensation_off_is_written_once(self):
        self._reset()
        self.assertEqual(self.cmd.mdis(), ["#3032=0.000000"])

    def test_compensation_on_now(self):
        self.reader.snapshot(z_eoffset_enable=True)
        self.assertEqual(self._reset(), self._not_written())
        self.assertEqual(self.cmd.mdis(), [])

    def test_no_snapshot_on_the_new_connection(self):
        self.reader.reconnect()
        self.assertEqual(self._reset(), self._not_written())
        self.assertEqual(self.cmd.mdis(), [])

    def test_compensation_on_before_the_line(self):
        real = gw_lane._cmd_blocking

        async def before(conn, command, *a, **kw):
            if command.name == "mdi":
                self.reader.snapshot(z_eoffset_enable=True)
            return await real(conn, command, *a, **kw)
        with mock.patch.object(gw_lane, "_cmd_blocking", before):
            machine = self._reset()
        self.assertEqual(self.cmd.mdis(), [])
        self.assertNotEqual(machine["outcome"], "taken", machine)


# ---------------------------------------------------------------------------
# 9b. Home per axis: the gate and the home group from ONE reader snapshot;
#     the reserved-row heal under its class
# ---------------------------------------------------------------------------
class TestHomeAndHeal(_Base):
    ALONE = {f"home_seq_{j}": j for j in range(5)}
    GROUP = {**ALONE, "home_seq_0": -1, "home_seq_1": -1}

    def setUp(self):
        super().setUp()
        rows = [{"letter": letter, "joint": j, "reason": None} for j, letter in enumerate("XYZAC")]
        p = mock.patch.object(gw_facts, "_axis_joint_map", lambda: {"axes": rows, "reason": None})
        p.start()
        self.addCleanup(p.stop)

    def _sequences(self, seqs):
        self.reader.snapshot(z_eoffset_enable=False, **seqs)

    def test_an_axis_homes(self):
        self._sequences(self.ALONE)
        r = self._send({"cmd": "home", "axis": 0})
        self.assertEqual(r, {"ok": True})
        self.assertEqual(self._names().count("home"), 1)

    def test_the_group_of_the_gates_own_read_decides(self):
        # the gate's read shows a group; the snapshot after it shows none:
        # the admission takes both from the SAME read (R684)
        self._sequences(self.ALONE)
        real = gw_state._controller_read

        def read(armed):
            self._sequences(self.GROUP)
            try:
                return real(armed)
            finally:
                self._sequences(self.ALONE)
        with mock.patch.object(gw_state, "_controller_read", read):
            r = self._send({"cmd": "home", "axis": 0})
        self.assertFalse(r["ok"], r)
        self.assertIn("together", r["error"])
        self.assertEqual([n for n in self._names() if n in ("mode", "home")], [])

    def test_the_heal_waits_for_its_class(self):
        current().stat.g5x_index = 7
        self.reader.snapshot(twp_active=0, z_eoffset_enable=False)
        gw_state._shared_status = _payload()
        with mock.patch.object(gw_facts, "_twp_capability", lambda: True):
            self.assertEqual(gateway._reserved_heal_check(), (None, ""))
            current().stat.homed = (0,) * 9
            self.assertEqual(gateway._reserved_heal_check(),
                             ("defer", gw_state._controller_gate_refusal("ready", True)))


# ---------------------------------------------------------------------------
# 10. No new refusal on the operator's machine: 3 axes, no switchable kins
# ---------------------------------------------------------------------------
class TestNoNewRefusalOnThreeAxes(_Base):

    def setUp(self):
        super().setUp()
        st = current().stat
        st.axis_mask = 0b111
        st.joints, st.homed = 3, (1, 1, 1) + (0,) * 6
        gw_facts._kins_is_switchable = lambda: False
        gw_facts._twp_capable = lambda: False

    def test_g59_rows_without_the_plane_stack_are_written(self):
        # no plane pin on a machine without the TWP stack: G59–G59.3 are
        # ordinary fixtures (MT-I204's unknown plane refuses on TWP only)
        current().stat.task_mode = linuxcnc.MODE_MDI
        for msg in ({"cmd": "clear_wcs", "target": "G59"}, {"cmd": "set_wcs", "target": "G59", "x": 1.5},
                    {"cmd": "clear_wcs", "target": "reserved"}):
            with self.subTest(msg=msg):
                self.cmd.calls.clear()
                r = self._send(msg, task_mode=linuxcnc.MODE_MDI)
                # written (this fake reads no table back: "written — not read back")
                self.assertNotIn(r.get("error"), (gw_zeros._RESERVED_PLANE_UNKNOWN, gw_zeros._RESERVED_PLANE_ACTIVE), r)
                self.assertTrue(any(l.startswith("G10 L2 P6") for l in self._mdi_lines()), (r, self._mdi_lines()))

    def test_go_to_zero(self):
        current().stat.task_mode = linuxcnc.MODE_MDI
        r = self._send({"cmd": "go_to_zero"}, task_mode=linuxcnc.MODE_MDI)
        self.assertEqual(r, {"ok": True, "lines": ["O<go_to_zero> CALL [0.0000]"]})

    def test_compensation_on_off_and_method(self):
        calls = self._hal_calls()
        for msg in (TestCompensation.ON, {"cmd": "set_compensation", "enable": False},
                    {"cmd": "set_compensation_method", "method": 1}):
            self.assertEqual(self._send(msg), {"ok": True}, msg)
        self.assertEqual(len(calls), 3)

    def test_resume(self):
        st = current().stat
        st.task_mode, st.interp_state, st.paused = linuxcnc.MODE_AUTO, linuxcnc.INTERP_PAUSED, True
        r = self._send({"cmd": "cycle_resume"}, task_mode=linuxcnc.MODE_AUTO,
                       interp_state=linuxcnc.INTERP_PAUSED, paused=True)
        self.assertEqual(r, {"ok": True})

    def test_a_stale_reader_closes_what_bg12_closes(self):
        self.reader.lose()
        calls = self._hal_calls()
        r = self._send({"cmd": "set_compensation_method", "method": 1}, reader_fresh=False)
        self.assertFalse(r["ok"], r)
        self.assertEqual(calls, [])
        current().stat.task_mode = linuxcnc.MODE_MDI
        r = self._send({"cmd": "go_to_zero"}, task_mode=linuxcnc.MODE_MDI)
        self.assertTrue(r["ok"], "→ Zero on a 3-axis machine reads no reader field")



# ---------------------------------------------------------------------------
# 11. 3b-2 B (plan v3 B, v8): a command's class at its mode switch and its
#     FIRST write, on a current read — what LinuxCNC itself never checks:
#     the compensation off (`probe`) and the machine frame (`machineFrame`).
#     The snapshot the dispatcher judged on may be a poll old.
# ---------------------------------------------------------------------------
class TestClassAtTheFirstWrite(_Base):

    def setUp(self):
        super().setUp()
        self._mode_follows()
        self.reader.snapshot(kins_type=0, z_eoffset_enable=False)
        st = current().stat
        st.g5x_offset, st.g92_offset = (0.0,) * 9, (0.0,) * 9

    def _sent(self):
        return [n for n in self._names() if n in ("mode", "mdi")]

    def _at_the_switch(self, **pins):
        """The controller takes the switch; the reader shows `pins` from then on."""
        took = self.cmd.mode

        def mode(m):
            r = took(m)
            self.reader.snapshot(**{"kins_type": 0, "z_eoffset_enable": False, **pins})
            return r
        self.cmd.mode = mode

    # --- the compensation: clear_wcs, set_wcs, a macro ------------------------
    def _before_any_thread(self, msg, **snap):
        """Send `msg`; it must be refused BEFORE any write thread read the
        controller (the early check on the loop — no queue, no lock)."""
        count, patch = closing_at_thread_read(0, lambda: None)
        with patch:
            r = self._send(msg, **snap)
        self.assertEqual(count[0], 0, "refused before any write thread")
        return r

    def test_clear_wcs_with_the_compensation_on_since_the_snapshot(self):
        self.reader.snapshot(kins_type=0, z_eoffset_enable=True)
        r = self._before_any_thread({"cmd": "clear_wcs", "target": "G54"})
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("probe", True)})
        self.assertEqual(self._sent(), [], "neither the switch nor a row")

    def test_set_wcs_unhomed_since_the_snapshot(self):
        # (the compensation it reads first on the loop: require_no_eoffset)
        current().stat.homed = (0,) * 16
        r = self._before_any_thread({"cmd": "set_wcs", "target": "G54", "x": 1.0})
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("probe", True)})
        self.assertEqual(self._sent(), [], "neither the switch nor a row")

    def test_clear_wcs_with_the_compensation_on_at_the_switch(self):
        self._at_the_switch(z_eoffset_enable=True)
        r = self._send({"cmd": "clear_wcs", "target": "G54"})
        self.assertFalse(r["ok"], r)
        self.assertEqual(self._sent(), ["mode"], "the switch went out, no row")

    def test_set_wcs_with_the_compensation_on_at_the_switch(self):
        self._at_the_switch(z_eoffset_enable=True)
        r = self._send({"cmd": "set_wcs", "target": "G54", "x": 1.0})
        self.assertFalse(r["ok"], r)
        self.assertEqual(self._sent(), ["mode"])

    def test_clear_wcs_unchanged_writes_its_row(self):
        # (the read-back after it is test_coord_gateway's)
        self._send({"cmd": "clear_wcs", "target": "G54"})
        self.assertEqual(self._sent(), ["mode", "mdi"])
        self.assertEqual(self._mdi_lines(), ["G10 L2 P1 X0 Y0 Z0 A0 C0 R0"])

    # --- the machine frame: a tool change ------------------------------------
    def test_a_tool_change_in_another_frame_since_the_snapshot(self):
        self._switchable(twp=False, identity_first=True)   # raw 0 = the machine frame
        self.reader.snapshot(kins_type=1, z_eoffset_enable=False)     # TCP now
        r = self._before_any_thread({"cmd": "tool_change", "tool_number": 3}, kins_type=0)
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("machineFrame", True)})
        self.assertEqual(self._sent(), [], "neither the switch nor the M6")

    def test_a_tool_change_in_another_frame_at_the_switch(self):
        self._switchable(twp=False, identity_first=True)   # raw 0 = the machine frame
        self._at_the_switch(kins_type=1)
        r = self._send({"cmd": "tool_change", "tool_number": 3}, kins_type=0)
        self.assertFalse(r["ok"], r)
        self.assertEqual(self._sent(), ["mode"], "no M6")

    # --- MT-I203 (Codex R747): with #3116 unknown the clear is the first write
    def _flag_unknown(self):
        gw_start._skip_flag_unknown = True          # the boot value
        p = mock.patch.object(gw_state, "_resolve_var_file_path", lambda: None)
        p.start()
        self.addCleanup(p.stop)

    def test_flag_unknown_a_tool_change_in_another_frame_at_the_guards_switch(self):
        self._switchable(twp=False, identity_first=True)   # raw 0 = the machine frame
        self._flag_unknown()
        count, patch = closing_at_thread_read(1, self._tcp_now)
        with patch:
            r = self._send({"cmd": "tool_change", "tool_number": 3}, kins_type=0)
        self.assertEqual(count[0], 1)
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("machineFrame", True)})
        self.assertEqual(self._sent(), [], "neither the switch nor the flag line")
        self.assertTrue(gw_start._skip_flag_unknown, "the flag stays unknown")

    def test_flag_unknown_a_tool_change_in_another_frame_at_the_flag_line(self):
        self._switchable(twp=False, identity_first=True)
        self._flag_unknown()
        count, patch = closing_at_thread_read(2, self._tcp_now)
        with patch:
            r = self._send({"cmd": "tool_change", "tool_number": 3}, kins_type=0)
        self.assertEqual(count[0], 2)
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("machineFrame", True)},
                         "the class's reason, not 'not cleared'")
        self.assertEqual(self._sent(), ["mode"], "the switch went out, the flag line did not")
        self.assertTrue(gw_start._skip_flag_unknown)

    def test_flag_unknown_a_tool_change_unchanged_clears_then_changes(self):
        self._switchable(twp=False, identity_first=True)
        self._flag_unknown()
        r = self._send({"cmd": "tool_change", "tool_number": 3}, kins_type=0)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self._mdi_lines(), ["#3116=0.000000", "T3 M6", "G43 H3"])
        self.assertFalse(gw_start._skip_flag_unknown)

    def test_a_tool_change_unchanged_sends_m6_and_g43(self):
        self._switchable(twp=False, identity_first=True)   # raw 0 = the machine frame
        r = self._send({"cmd": "tool_change", "tool_number": 3}, kins_type=0)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self._mdi_lines(), ["T3 M6", "G43 H3"])

    # --- the capture's rules -------------------------------------------------
    CAPTURE_SNAPSHOT = dict(kins_type=0, twp_defined=False, g5x_index=1,
                            wcs_table=[{"a": 0.0, "b": 0.0, "c": 0.0}], g92_offset=(0.0,) * 9)

    def test_capture_with_a_plane_defined_since_the_snapshot(self):
        self._switchable(twp=True)
        self.reader.snapshot(kins_type=0, z_eoffset_enable=False, twp_defined=True)
        r = self._before_any_thread({"cmd": "twp_capture"}, **self.CAPTURE_SNAPSHOT)
        self.assertEqual(r, {"ok": False, "error": "A plane is already defined — press Clear plane first"})
        self.assertEqual(self._sent(), [], "neither the switch nor G69")

    def test_capture_with_a_plane_defined_at_the_switch(self):
        self._switchable(twp=True)
        self._at_the_switch(twp_defined=True)
        r = self._send({"cmd": "twp_capture"}, **self.CAPTURE_SNAPSHOT)
        self.assertFalse(r["ok"], r)
        self.assertEqual(self._sent(), ["mode"], "no G69")

    # --- MT-I204 (Codex R747): G59–G59.3 under an active plane, every name ---
    PLANE_ON = dict(kins_type=2, z_eoffset_enable=False, twp_defined=True, twp_active=True)
    MDI = linuxcnc.MODE_MDI

    def _twp_in_mdi(self):
        self._switchable(twp=True)
        self.reader.snapshot(kins_type=0, z_eoffset_enable=False, twp_defined=False, twp_active=False)
        link_fixture.raw_status(current().stat).task_mode = linuxcnc.MODE_MDI

    def _plane_on(self):
        self.reader.snapshot(**self.PLANE_ON)

    def test_reserved_rows_with_the_plane_active_at_the_first_rows_read(self):
        # the plane came between the loop's check and the first G10: P6
        # went out (the rule stood on the loop alone)
        self._twp_in_mdi()
        count, patch = closing_at_thread_read(1, self._plane_on)
        with patch:
            r = self._send({"cmd": "clear_wcs", "target": "reserved"}, kins_type=0, task_mode=self.MDI)
        self.assertEqual(count[0], 1)
        self.assertEqual(r, {"ok": False, "error": gw_zeros._RESERVED_PLANE_ACTIVE})
        self.assertEqual(self._sent(), [], "no row")

    def test_g59_by_name_under_an_active_plane_is_refused(self):
        # the plane active in the reader, the snapshot still Machine / G54:
        # the names reached P6 (the rule knew the target "reserved" only)
        self._twp_in_mdi()
        self._plane_on()
        for msg in ({"cmd": "clear_wcs", "target": "G59"}, {"cmd": "set_wcs", "target": "G59", "x": 1.5},
                    {"cmd": "clear_wcs", "target": "reserved"}):
            with self.subTest(msg=msg):
                self.cmd.calls.clear()
                r = self._before_any_thread(msg, kins_type=0, task_mode=self.MDI)
                self.assertEqual(r, {"ok": False, "error": gw_zeros._RESERVED_PLANE_ACTIVE})
                self.assertEqual(self._sent(), [])

    def test_reserved_rows_the_plane_active_before_the_second_row(self):
        # before EACH reserved row: P6 out, P7 refused — said as cut short
        self._twp_in_mdi()
        count, patch = closing_at_thread_read(2, self._plane_on)
        with patch:
            r = self._send({"cmd": "clear_wcs", "target": "reserved"}, kins_type=0, task_mode=self.MDI)
        self.assertGreaterEqual(count[0], 2)
        self.assertFalse(r["ok"], r)
        self.assertEqual(self._mdi_lines()[:1], ["G10 L2 P6 X0 Y0 Z0 A0 C0 R0"])
        self.assertNotIn("G10 L2 P7 X0 Y0 Z0 A0 C0 R0", self._mdi_lines(), "P7 refused")
        self.assertTrue(r["error"].startswith("Only G59 cleared"), r)
        self.assertIn(gw_zeros._RESERVED_PLANE_ACTIVE, r["error"])

    def test_reserved_rows_with_the_plane_state_unknown_are_refused(self):
        # the reader has no plane pin: unknown is no "off"
        self._twp_in_mdi()
        self.reader.snapshot(kins_type=0, z_eoffset_enable=False)
        r = self._before_any_thread({"cmd": "clear_wcs", "target": "reserved"}, kins_type=0, task_mode=self.MDI)
        self.assertEqual(r, {"ok": False, "error": gw_zeros._RESERVED_PLANE_UNKNOWN})
        self.assertEqual(self._sent(), [])

    def test_reserved_rows_with_the_plane_off_are_cleared(self):
        self._twp_in_mdi()
        r = self._send({"cmd": "clear_wcs", "target": "reserved"}, kins_type=0, task_mode=self.MDI)
        rows = [l for l in self._mdi_lines() if l.startswith("G10")]
        self.assertEqual(rows, [f"G10 L2 P{p} X0 Y0 Z0 A0 C0 R0" for p in (6, 7, 8, 9)], r)

    # --- MT-I205 (Codex R747): G54's rotation at G69 and at the tip ----------
    def test_capture_with_a_rotation_at_g69s_own_read(self):
        self._switchable(twp=True)
        raw = link_fixture.raw_status(current().stat)
        raw.task_mode = self.MDI
        count, patch = closing_at_thread_read(1, lambda: setattr(raw, "rotation_xy", 10.0))
        with patch:
            r = self._send({"cmd": "twp_capture"}, **{**self.CAPTURE_SNAPSHOT, "task_mode": self.MDI})
        self.assertEqual(count[0], 1, "G69's own read")
        self.assertEqual(r, {"ok": False, "error": gateway._CAPTURE_ROTATED})
        self.assertEqual(self._sent(), [], "neither G69 nor G68.3")

    def test_capture_with_the_rotation_unread_is_refused(self):
        # an unread rotation is no rotation of 0
        self._switchable(twp=True)
        raw = link_fixture.raw_status(current().stat)
        raw.task_mode = self.MDI
        del raw.rotation_xy
        r = self._before_any_thread({"cmd": "twp_capture"}, **{**self.CAPTURE_SNAPSHOT, "task_mode": self.MDI})
        self.assertEqual(r, {"ok": False, "error": gw_state._STATUS_NOT_READ})
        self.assertEqual(self._sent(), [])

    def test_capture_with_a_rotation_after_g69(self):
        # the tip read after G69 must show G54 WITHOUT a rotation before
        # G68.3 is built from it
        self._switchable(twp=True)
        raw = link_fixture.raw_status(current().stat)
        raw.task_mode = self.MDI
        took = self.cmd.mdi

        def mdi(text):
            r = took(text)
            if text == "G69":
                raw.rotation_xy = 10.0
            return r
        self.cmd.mdi = mdi
        r = self._send({"cmd": "twp_capture"}, **{**self.CAPTURE_SNAPSHOT, "task_mode": self.MDI})
        self.assertEqual(r, {"ok": False, "error": gateway._CAPTURE_ROTATED})
        self.assertEqual(self._mdi_lines(), ["G69"], "no G68.3")

    # --- a touch-off: its route and target before the switch ------------------
    def test_a_touch_off_whose_fixture_moved_since_the_snapshot_sends_no_switch(self):
        current().stat.g5x_index = 2                       # the controller: G55
        r = self._send({"cmd": "touchoff", "axes": {"X": 1.5}, "expect": {"kins_type": 0, "g5x_index": 1}},
                       kins_type=0, g5x_index=1)           # the snapshot: G54
        self.assertFalse(r["ok"], r)
        self.assertIn("target changed", r["error"])
        self.assertEqual(self._sent(), [], "the switch is admitted on the target too")

    # --- the admit INSIDE each write thread: the switch's, then the write's ---
    def _comp_on(self):
        self.reader.snapshot(kins_type=0, z_eoffset_enable=True)

    def _tcp_now(self):
        self.reader.snapshot(kins_type=1, z_eoffset_enable=False)

    def _plane_now(self):
        self.reader.snapshot(kins_type=0, z_eoffset_enable=False, twp_defined=True)

    # the plain configuration first: tool_change and twp_capture switch it
    WRITERS = (
        ("touchoff", {"cmd": "touchoff", "axes": {"X": 1.5}, "expect": {"kins_type": 0, "g5x_index": 1}},
         {"kins_type": 0, "g5x_index": 1}, "_comp_on"),
        ("clear_wcs", {"cmd": "clear_wcs", "target": "G54"}, {}, "_comp_on"),
        ("set_wcs", {"cmd": "set_wcs", "target": "G54", "x": 1.0}, {}, "_comp_on"),
        ("tool_change", {"cmd": "tool_change", "tool_number": 3}, {"kins_type": 0}, "_tcp_now"),
        ("twp_capture", {"cmd": "twp_capture"}, CAPTURE_SNAPSHOT, "_plane_now"),
    )

    def _closed_in_thread(self, n, name, msg, snap, close, mode=linuxcnc.MODE_MANUAL):
        self.cmd.calls.clear()
        current().stat.task_mode = mode
        snap = {**snap, "task_mode": mode}
        self.reader.snapshot(kins_type=0, z_eoffset_enable=False)
        if name == "tool_change":
            self._switchable(twp=False, identity_first=True)
        elif name == "twp_capture":
            self._switchable(twp=True)
        count, patch = closing_at_thread_read(n, getattr(self, close))
        with patch:
            r = self._send(msg, **snap)
        self.assertEqual(count[0], n, "the n-th read in the thread was the last")
        why = gw_state._controller_gate_refusal(gateway.COMMAND_GATES[msg["cmd"]], True)
        self.assertTrue(why, "the change closes the class")
        self.assertEqual(r, {"ok": False, "error": why})

    def test_the_class_closed_at_the_switchs_own_admit(self):
        for w in self.WRITERS:
            with self.subTest(w[0]):
                self._closed_in_thread(1, *w)
                self.assertEqual(self._sent(), [], "the switch is refused in its own thread")

    def test_the_class_closed_at_the_first_writes_own_admit(self):
        for w in self.WRITERS:
            with self.subTest(w[0]):
                self._closed_in_thread(2, *w)
                self.assertEqual(self._sent(), ["mode"], "the switch went out, the write did not")

    def test_in_mdi_the_first_write_is_the_first_thread_read(self):
        # the task already in MDI: no switch goes out and none is admitted —
        # the first write's own admit is the first read in a write thread
        for w in self.WRITERS:
            with self.subTest(w[0]):
                self._closed_in_thread(1, *w, mode=linuxcnc.MODE_MDI)
                self.assertEqual(self._sent(), [], "no switch, no write")

    def test_a_touch_off_in_mdi_unhomed_since_the_snapshot(self):
        # no switch admits it in MDI: the class on the loop does (3b-2 B;
        # the compensation it reads first on the loop: require_no_eoffset)
        current().stat.task_mode = linuxcnc.MODE_MDI
        current().stat.homed = (0,) * 16
        r = self._before_any_thread({"cmd": "touchoff", "axes": {"X": 1.5}, "expect": {"kins_type": 0, "g5x_index": 1}},
                                    kins_type=0, g5x_index=1, task_mode=linuxcnc.MODE_MDI)
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("touchoff", True)})
        self.assertEqual(self._sent(), [])

    def test_a_touch_off_in_mdi_unchanged_writes_its_row(self):
        current().stat.task_mode = linuxcnc.MODE_MDI
        r = self._send({"cmd": "touchoff", "axes": {"X": 1.5}, "expect": {"kins_type": 0, "g5x_index": 1}},
                       kins_type=0, g5x_index=1, task_mode=linuxcnc.MODE_MDI)
        self.assertEqual(self._sent(), ["mdi"], r)
        self.assertEqual(self._mdi_lines(), ["G10 L20 P1 X1.500000"])

    # --- MT-I202 (Codex R747): ONE current read per touch-off decision -------
    TOUCH = {"cmd": "touchoff", "axes": {"X": 1.5}, "expect": {"kins_type": 0, "g5x_index": 1}}
    CHANGED = "Touch-off target changed while you were entering"

    def test_a_touch_off_whose_first_thread_poll_fails_sends_no_switch(self):
        # the first poll inside a write thread shows G55 and fails, the next
        # ones succeed: a read that did not happen decides nothing — the
        # switch is refused in its own thread (it went out: the target kept
        # the snapshot's fixture, the class read a second poll). Any first
        # poll, the write channel's lazy first read of a field too: since
        # Codex R748 MT-I206 it is the decision's one image
        raw = link_fixture.raw_status(current().stat)
        polls, real_poll = [0], raw.poll

        def poll():
            if threading.current_thread().name.startswith("command"):
                polls[0] += 1
                if polls[0] == 1:
                    raw.g5x_index = 2
                    raise linuxcnc.error("poll failed")
            return real_poll()
        raw.poll = poll
        self.addCleanup(lambda: raw.__dict__.pop("poll", None))
        r = self._send(self.TOUCH, kins_type=0, g5x_index=1)
        self.assertEqual(r, {"ok": False, "error": gw_state._STATUS_NOT_READ})
        self.assertEqual(self._sent(), [], "neither the switch nor a row")

    def test_a_touch_off_from_manual_whatever_poll_sees_the_change(self):
        # Codex R748 MT-I206: from MANUAL under G54, G55 or a busy
        # interpreter seen by ANY poll of a write thread — the switch's class,
        # its idle term, its booking, the row's own read — no write after it
        raw = link_fixture.raw_status(current().stat)
        to_g55 = lambda: setattr(raw, "g5x_index", 2)   # noqa: E731
        busy = lambda: setattr(raw, "interp_state", linuxcnc.INTERP_READING)   # noqa: E731
        interp = raw.interp_state

        def run(n, change):
            self.cmd.calls.clear()
            raw.task_mode, raw.g5x_index, raw.interp_state = linuxcnc.MODE_MANUAL, 1, interp
            real, box = raw.poll, {"polls": 0, "at": None}

            def poll(*a, **k):
                if threading.current_thread().name.startswith("command"):
                    box["polls"] += 1
                    if box["polls"] == n:
                        box["at"] = len(self.cmd.calls)
                        change()
                return real(*a, **k)
            with mock.patch.object(raw, "poll", poll):
                r = self._send(self.TOUCH, kins_type=0, g5x_index=1, task_mode=linuxcnc.MODE_MANUAL)
            return box, r
        box, r = run(0, None)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self._sent()[:1], ["mode"])
        total = box["polls"]
        for what, change in (("G55", to_g55), ("busy", busy)):
            for n in range(1, total + 1):
                with self.subTest(change=what, poll=n):
                    box, r = run(n, change)
                    self.assertIsNotNone(box["at"], "the change never happened")
                    self.assertEqual(self.cmd.calls[box["at"]:], [], (n, r))

    def test_a_touch_off_in_manual_unhomed_since_the_snapshot(self):
        # the class on a current read BEFORE the switch is queued — it was
        # judged only inside the switch's thread
        current().stat.homed = (0,) * 16
        r = self._before_any_thread(self.TOUCH, kins_type=0, g5x_index=1)
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("touchoff", True)})
        self.assertEqual(self._sent(), [])

    def test_a_touch_off_in_mdi_whose_fixture_moves_at_the_last_write(self):
        # DETECTOR / interim: no coordinate admit — the target on the last
        # write's own read (it wrote P1 with ok:true while G55 was active)
        raw = link_fixture.raw_status(current().stat)
        raw.task_mode = linuxcnc.MODE_MDI
        for expect in (self.TOUCH["expect"], None):
            with self.subTest(expect=expect):
                self.cmd.calls.clear()
                raw.g5x_index = 1
                msg = {"cmd": "touchoff", "axes": {"X": 1.5}, **({"expect": expect} if expect else {})}
                count, patch = closing_at_thread_read(1, lambda: setattr(raw, "g5x_index", 2))
                with patch:
                    r = self._send(msg, kins_type=0, g5x_index=1, task_mode=linuxcnc.MODE_MDI)
                self.assertEqual(count[0], 1, "the last write's own read")
                self.assertFalse(r["ok"], r)
                self.assertTrue(r["error"].startswith(self.CHANGED), r)
                self.assertEqual(self._sent(), [], "no row")

    def test_a_rotary_touch_off_in_mdi_meets_tcp_at_the_last_write(self):
        # the route of the REAL axes on the last write's read: A is Machine
        # frame only (the class judges X alone and passed under TCP at A = 0)
        self._switchable(twp=False, identity_first=True)   # raw 0 = the machine frame
        raw = link_fixture.raw_status(current().stat)
        raw.task_mode = linuxcnc.MODE_MDI
        for expect, reason in ((self.TOUCH["expect"], self.CHANGED), (None, "Rotary touch-off: Machine frame only")):
            with self.subTest(expect=expect):
                self.cmd.calls.clear()
                self.reader.snapshot(kins_type=0, z_eoffset_enable=False)
                msg = {"cmd": "touchoff", "axes": {"A": 1.5}, **({"expect": expect} if expect else {})}
                count, patch = closing_at_thread_read(1, self._tcp_now)
                with patch:
                    r = self._send(msg, kins_type=0, g5x_index=1, task_mode=linuxcnc.MODE_MDI)
                self.assertEqual(count[0], 1, "the last write's own read")
                self.assertFalse(r["ok"], r)
                self.assertTrue(r["error"].startswith(reason), r)
                self.assertEqual(self._sent(), [], "no row")

    def test_a_plane_touch_off_whose_route_changes_at_the_last_write(self):
        # the Plane route (o<twp_touchoff>, the M535 remap) takes the same
        # decision at its last write: the frame back to Machine there, or the
        # plane gone — no remap call
        self._switchable(twp=True)
        raw = link_fixture.raw_status(current().stat)
        raw.task_mode, raw.g5x_index = linuxcnc.MODE_MDI, 6
        msg = {"cmd": "touchoff", "axes": {"X": 1.5}, "expect": {"kins_type": 2, "g5x_index": 6}}
        for name, pins in (("machine frame", dict(self.PLANE_ON, kins_type=0)),
                           ("plane gone", dict(self.PLANE_ON, twp_active=False))):
            with self.subTest(name):
                self.cmd.calls.clear()
                self.reader.snapshot(**self.PLANE_ON)
                count, patch = closing_at_thread_read(1, lambda: self.reader.snapshot(**pins))
                with patch:
                    r = self._send(msg, kins_type=2, g5x_index=6, task_mode=linuxcnc.MODE_MDI,
                                   twp_active=True, twp_defined=True)
                self.assertEqual(count[0], 1, "the last write's own read")
                self.assertFalse(r["ok"], r)
                self.assertEqual(self._sent(), [], "no remap call")

    def test_a_rotary_touch_off_in_mdi_unchanged_writes_its_row(self):
        self._switchable(twp=False, identity_first=True)
        current().stat.task_mode = linuxcnc.MODE_MDI
        r = self._send({"cmd": "touchoff", "axes": {"A": 1.5}, "expect": {"kins_type": 0, "g5x_index": 1}},
                       kins_type=0, g5x_index=1, task_mode=linuxcnc.MODE_MDI)
        self.assertEqual(self._sent(), ["mdi"], r)
        self.assertEqual(self._mdi_lines(), ["G10 L20 P1 A1.500000"])


if __name__ == "__main__":
    unittest.main()
