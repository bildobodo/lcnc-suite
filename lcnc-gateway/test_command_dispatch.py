"""Integration tests for the command dispatch — backend policy enforcement
(issue #19) and the estop/enabled HAL-merge (issues #14 + #19).

Imports the REAL gateway module under a fake linuxcnc so handlers run
off-machine. Requires the gateway venv (fastapi/msgspec are real deps):

    .venv/bin/python3 -m unittest test_command_dispatch
"""
import asyncio
import fcntl
import json
import logging
import os
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch as _patch
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()   # MUST precede `import gateway`
import gateway  # noqa: E402  (import after the fake is installed)
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_toolsetter  # noqa: E402
import gw_start  # noqa: E402
import gw_lane  # noqa: E402
import gw_settings  # noqa: E402
import gw_files  # noqa: E402
import gw_tools  # noqa: E402
import gw_preview  # noqa: E402
import link_fixture  # noqa: E402
import coord_fixture  # noqa: E402
from link_fixture import (  # noqa: E402
    FakeConnection, connect_fake, current, load_program, swap_connection, use, work_frame)
import fusion_import  # noqa: E402
import lcnc_trace  # noqa: E402
import bulk_pipeline  # noqa: E402
from gateway_util import kins_mode_commands, read_load_record  # noqa: E402
from test_button_gates import controller_reads, joint_outside, takes_teleop  # noqa: E402
from tool_io_fixture import publish_reader  # noqa: E402


def _run(coro):
    # Fresh cmd lock per call: it's a lazily-created asyncio.Lock and asyncio.run
    # spins a new loop each time, so a cached lock would bind to a stale loop.
    gw_link._cmd_lock = None
    return asyncio.run(coro)


def _payload(**over):
    """Duck-typed status snapshot exposing only the fields the policy reads."""
    base = dict(
        estop=False, enabled=True, emc_enable_in=True, homed=True,
        interp_state=linuxcnc.INTERP_IDLE, paused=False, eoffset_enabled=False, eoffset_z=0.0,
        rotary_at_zero=True, g92_offset=(0.0,) * 9, axis_mask=0b111,
        # The HAL reader is fresh: its values count as policy inputs (button
        # gates BG-12 — a snapshot that does not say is stale) — and iocontrol
        # asks for no tool change.
        reader_fresh=True, tool_change_requested=False,
        # Button gates D: MANUAL, no joint homing.
        task_mode=linuxcnc.MODE_MANUAL, homing_active=False,
    )
    base.update(over)
    return SimpleNamespace(**base)


# The skip flag's state as the gateway boots (read at collection, before any
# test changes it): unknown — the var file carries #3116 across a LinuxCNC
# restart and nothing tells a new gateway the interpreter's value.
_SKIP_FLAG_AT_BOOT = getattr(gw_start, "_skip_flag_unknown", None)



def _load_reply(r):
    """A load's reply without its load identity, which is checked here: it
    names the program generation the load began under (P2b-F1-1)."""
    pid = r.get("program_id")
    assert pid is None or (isinstance(pid, str) and pid.rsplit(".", 1)[1].isdigit()), r
    return {k: v for k, v in r.items() if k != "program_id"}

class _Pending:
    """A task that has not finished (the run-from-line sequence or its clear)."""
    def done(self):
        return False


# Reasons check_command/_deny_reason can return — used to assert a reply is (or
# is not) a policy denial without coupling to exact wording: read from the
# rules themselves, so a reworded reason cannot silently drop out of the set.
import command_policy as _cp
POLICY_DENIALS = {r[1] for r in (_cp._R_ARMED, _cp._R_NOT_ESTOP, _cp._R_ENABLED,
                                 _cp._R_HOMED, _cp._R_IDLE)}


class _RecordingCmd:
    """A CMD spy: records every call so a happy-path test can assert the handler
    reached LinuxCNC with the parsed arguments. wait_complete() returns 0,
    which _cmd_rc_failed reads as success like the real binding's RCS_DONE
    (1) — a check against 0 alone passes here and fails live."""
    def __init__(self):
        self.calls = []
        self.serial = 0

    @property
    def serial(self):
        """The channel counts its commands, as the binding does — from what a
        test set (None: a binding that offers no number)."""
        return None if self._from is None else self._from + self._sent()

    @serial.setter
    def serial(self, value):
        self._from = None if value is None else value - self._sent()

    def _sent(self):
        return sum(c[0] != "wait_complete" for c in self.calls)

    def __getattr__(self, name):
        def record(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return 0
        return record

    def args_of(self, name):
        """Positional args of the first recorded call to `name`, or None."""
        for n, a, _k in self.calls:
            if n == name:
                return a
        return None


class _RemapCmd(_RecordingCmd):
    """_RecordingCmd whose MDI line has the machine's remap effect on the
    scripted reader (TestGoToZeroAndJogStopDispatch._remap_effect)."""
    def __init__(self, case):
        super().__init__()
        self._case = case

    def mdi(self, line, *args, **kwargs):
        self.calls.append(("mdi", (line, *args), kwargs))
        self._case._remap_effect(line)
        return 0


def _ts_section(case, **over):
    """A confirmed toolsetter section in the server's store (P2, Codex
    R308–R309): a run from line's pre-measurement carries exactly its
    values — returned as the dialog sends them (toolsetterVarMap)."""
    import toolsetter_rules as tr
    sec = {"touchX": 150, "touchY": 10, "touchZ": -300, "fastFeed": 2000, "slowFeed": 20, "traverseFeed": 500,
           "maxZTravel": 180, "retractDist": 3, "spindleZeroHeight": 180, **over}
    p = unittest.mock.patch.object(gw_settings._settings_store, "load_section",
                                   lambda name: dict(sec) if name == "toolsetter" else None, create=True)
    p.start()
    case.addCleanup(p.stop)
    return {str(k): v for k, v in tr.setup(sec)["values"].items()}


class TestPolicyStateMerge(unittest.TestCase):
    """_policy_state_from_payload — the estop/enabled merge that moved
    server-side from the frontend isEstop/isEnabled computeds (issue #14)."""

    def test_safety_chain_open_forces_estop_and_disables(self):
        s = gw_state._policy_state_from_payload(
            _payload(estop=False, enabled=True, emc_enable_in=False), armed=True)
        self.assertTrue(s.is_estop)     # estop OR chain-open
        self.assertFalse(s.is_enabled)  # enabled AND emc is not False

    def test_stat_estop_alone_is_estop(self):
        self.assertTrue(
            gw_state._policy_state_from_payload(_payload(estop=True), armed=True).is_estop)

    def test_emc_none_is_not_chain_open(self):
        # None (reader stale / pin unavailable) must NOT read as a chain trip.
        s = gw_state._policy_state_from_payload(_payload(emc_enable_in=None), armed=True)
        self.assertFalse(s.is_estop)
        self.assertTrue(s.is_enabled)

    def test_running_and_paused_derivation(self):
        run = gw_state._policy_state_from_payload(
            _payload(interp_state=linuxcnc.INTERP_READING), armed=True)
        self.assertTrue(run.is_running)
        self.assertFalse(run.is_idle)
        self.assertFalse(run.is_paused)
        paused = gw_state._policy_state_from_payload(
            _payload(interp_state=linuxcnc.INTERP_READING, paused=True), armed=True)
        self.assertTrue(paused.is_paused)
        self.assertFalse(paused.is_running)

    def test_interp_paused_counts_as_paused_even_if_flag_lags(self):
        # review #1: INTERP_PAUSED with STAT.paused momentarily False must still
        # read as paused, so the resume gate stays open during that transient.
        s = gw_state._policy_state_from_payload(
            _payload(interp_state=linuxcnc.INTERP_PAUSED, paused=False), armed=True)
        self.assertTrue(s.is_paused)
        self.assertFalse(s.is_running)
        self.assertFalse(s.is_idle)

    def test_armed_passthrough(self):
        self.assertTrue(gw_state._policy_state_from_payload(_payload(), armed=True).armed)
        self.assertFalse(gw_state._policy_state_from_payload(_payload(), armed=False).armed)


class TestDispatchEnforcement(unittest.TestCase):
    """handle_command rejects forbidden commands BEFORE they reach a handler."""

    def setUp(self):
        connect_fake(self)

    def _send(self, msg, armed=True, **state):
        gw_state._shared_status = _payload(**state)
        return _run(gateway.handle_command(msg, armed))

    def test_cycle_start_denied_unhomed(self):
        r = self._send({"cmd": "cycle_start"}, homed=False)
        self.assertFalse(r["ok"])
        self.assertIn("homed", r["error"].lower())

    def test_mdi_denied_while_running(self):
        r = self._send({"cmd": "mdi", "text": "G0X0"}, interp_state=linuxcnc.INTERP_READING)
        self.assertFalse(r["ok"])

    def test_touchoff_denied_with_eoffset(self):
        r = self._send({"cmd": "set_wcs"}, eoffset_enabled=True)
        self.assertFalse(r["ok"])
        self.assertIn("compensation", r["error"].lower())

    def test_tool_edit_denied_while_running(self):
        r = self._send({"cmd": "save_tool", "tool_number": 1},
                       interp_state=linuxcnc.INTERP_READING)
        self.assertFalse(r["ok"])

    def test_not_armed_denied(self):
        r = self._send({"cmd": "cycle_start"}, armed=False)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], _cp._R_ARMED[1])

    def test_machine_on_denied_in_estop(self):
        r = self._send({"cmd": "machine_on"}, estop=True)
        self.assertFalse(r["ok"])

    def test_auto_step_rejects_when_fresh_poll_shows_running(self):
        # review #3: the gate sees a snapshot (idle -> step allowed) but the
        # handler re-polls and finds the program running -> it must REJECT, not
        # fall through and re-start the program.
        gw_state._shared_status = _payload()        # idle snapshot -> gate allows
        class _RunningStat:
            task_mode = linuxcnc.MODE_AUTO
            interp_state = linuxcnc.INTERP_READING
            paused = False
            def poll(self):
                pass
        spy = _RecordingCmd()
        use(self, stat=_RunningStat(), cmd=spy)
        r = _run(gateway.handle_command({"cmd": "auto_step"}, True))
        self.assertFalse(r["ok"])
        self.assertIn("running", r["error"].lower())
        self.assertIsNone(spy.args_of("auto"), "must not start/step a running program")


class TestNotOverBlocked(unittest.TestCase):
    """The enforcement must not reject a conforming command on a ready machine.
    Verified at the gateway's policy seam (merge + check_command together) so no
    LinuxCNC-touching handler has to run."""

    def test_ready_machine_passes_every_common_command(self):
        # A plain (non-switchable) machine, as the gateway's own call sites
        # say via kins_switchable=_kins_is_switchable(); the builder's default
        # (True + no kins reading) is the CLOSED "unknown" state, which the
        # run / machineFrame gates refuse by design.
        st = gw_state._policy_state_from_payload(_payload(), armed=True, kins_switchable=False)
        for cmd in ("mdi", "cycle_start", "jog_cont", "save_tool", "set_wcs",
                    "home", "spindle_forward", "set_feed_override"):
            self.assertIsNone(
                gateway.check_command(cmd, st),
                f"{cmd} wrongly denied on a fully-ready machine")

    def test_jog_stop_never_policy_denied(self):
        # Safety: stopping must pass even fully disarmed / estopped.
        st = gw_state._policy_state_from_payload(
            _payload(estop=True), armed=False)
        self.assertIsNone(gateway.check_command("jog_stop", st))


class TestHandlerExecution(unittest.TestCase):
    """Happy path: a valid command on a ready machine runs the REAL handler body
    to completion and reaches CMD.* with the parsed arguments — not just the
    policy seam. set_mode/_cmd_blocking are fire-and-forget here (no wait loop),
    so a recording CMD spy + fake STAT suffice; no stateful linkage needed."""

    def setUp(self):
        self.cmd = _RecordingCmd()
        connect_fake(self, cmd=self.cmd)
        # The current read agrees with _payload() (Codex R216 re-check); the
        # task mode stays UNREAD as before — set_mode then sends every switch
        # and cannot verify it, which the tests below count on.
        controller_reads(current().stat, task_mode=None)
        work_frame(current().stat)
        # ...and the reader too: fresh, the compensation off (the current read
        # takes its reader fields from the live connection, admission stage 1)
        publish_reader(self, gateway, {"z_eoffset_enable": False})
        # Payload bounds are cached per session (get_machine_limits); a test
        # that widens axis_mask must not meet an earlier test's XYZ counts
        # (the jog tests failed whenever another test of this class ran first).
        limits = gw_facts._session.machine_limits
        gw_facts._session.machine_limits = None
        self.addCleanup(lambda: setattr(gw_facts._session, "machine_limits", limits))
        saved = (getattr(gw_start, "_skip_flag_unknown", None), gw_start._rfl_task, gw_start._rfl_flag_task)
        self.addCleanup(lambda: setattr(gw_start, "_skip_flag_unknown", saved[0]))
        self.addCleanup(lambda: setattr(gw_start, "_rfl_task", saved[1]))
        self.addCleanup(lambda: setattr(gw_start, "_rfl_flag_task", saved[2]))
        # Known clear unless a test says otherwise (TestSkipFlag below).
        gw_start._skip_flag_unknown = False
        gw_start._rfl_task = gw_start._rfl_flag_task = None
        # The sending connection, registered and armed: a load / unload is
        # admitted at its commit for THIS connection (button gates BG-03, the
        # BG-14 rule).
        clients = dict(gw_state._clients)
        self.addCleanup(lambda: (gw_state._clients.clear(), gw_state._clients.update(clients)))
        writer = gateway.ClientState(ip="t", ws=None, armed=True)
        gw_state._clients[911] = writer
        self.key = writer.conn_key
        # No start claim left over from another test: the status poller that
        # would release it does not run here (_release_start_claims).
        claims = list(gw_start._source_claims)
        self.addCleanup(lambda: gw_start._source_claims.__setitem__(slice(None), claims))
        gw_start._source_claims.clear()

    def _send(self, msg):
        gw_state._shared_status = _payload()   # ready -> passes policy
        return _run(gateway.handle_command(msg, True, self.key))

    def test_tool_change_queues_offset_after_m6_without_waiting_for_operator(self):
        # M6's end-of-block synchronization waits for tool-changed; G43 in
        # that SAME block would update the offset before the confirmation.
        # A blocking wait here would prevent confirm/abort from taking the lock.
        current().stat.task_mode = linuxcnc.MODE_MDI
        current().stat.interp_state = linuxcnc.INTERP_IDLE
        r = self._send({"cmd": "tool_change", "tool_number": 1002})
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.cmd.calls, [
            ("mdi", ("T1002 M6",), {}),
            ("mdi", ("G43 H1002",), {}),
        ])

    def test_unload_queues_g49_after_m6_confirmation(self):
        current().stat.task_mode = linuxcnc.MODE_MDI
        current().stat.interp_state = linuxcnc.INTERP_IDLE
        r = self._send({"cmd": "tool_change", "tool_number": 0})
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.cmd.calls, [
            ("mdi", ("T0 M6",), {}),
            ("mdi", ("G49",), {}),
        ])

    def test_jog_cont_reaches_cmd_jog_with_parsed_args(self):
        r = self._send({"cmd": "jog_cont", "axis": 2, "vel": 3.5})
        self.assertTrue(r["ok"])
        args = self.cmd.args_of("jog")
        self.assertIsNotNone(args, "CMD.jog was never called")
        self.assertEqual(args[0], linuxcnc.JOG_CONTINUOUS)
        self.assertEqual(args[2], 2)      # axis (jf is args[1])
        self.assertEqual(args[3], 3.5)    # velocity

    def test_teleop_jog_translates_list_index_to_canonical_axis(self):
        # XYZAC machine (axis_mask 0b101111): the wire index is the position
        # in the machine's axis list; teleop CMD.jog wants the CANONICAL
        # axis number. C = list index 4 but canonical 5 — untranslated, the
        # gateway jogged nonexistent B and the machine silently sat still
        # (WS-D 5-axis user smoke).
        current().stat.axis_mask = 0b101111
        current().stat.motion_mode = linuxcnc.TRAJ_MODE_TELEOP
        r = self._send({"cmd": "jog_cont", "axis": 4, "vel": 2.0})
        self.assertTrue(r["ok"])
        args = self.cmd.args_of("jog")
        self.assertEqual(args[1], 0)      # jf: teleop -> Cartesian axis jog
        self.assertEqual(args[2], 5)      # canonical C, not list index 4
        # jog_stop for the same axis must translate identically (a stop
        # aimed at the wrong axis leaves the real one moving).
        self.cmd.calls.clear()
        r = self._send({"cmd": "jog_stop", "axis": 4})
        self.assertTrue(r["ok"])
        args = self.cmd.args_of("jog")
        self.assertEqual(args[0], linuxcnc.JOG_STOP)
        self.assertEqual(args[2], 5)

    def test_jog_beyond_soft_limit_switches_to_joint_mode(self):
        # A joint outside its own window (TWP sim after a +Z jog under TOOL
        # kins ran joint Z to +0.057 past a 0.01 ceiling): motion refuses
        # every world-mode move; the jog must go to FREE and jog the JOINT.
        # SL (plan v2 §1.1, v3 §3.1): this joint-mode recovery is kept for a
        # KNOWN non-identity mode only — here a switchable machine in TCP.
        current().stat.axis_mask = 0b111111
        current().stat.motion_mode = linuxcnc.TRAJ_MODE_TELEOP
        joint_outside(current().stat, 2)
        takes_teleop(self.cmd)
        sw = gw_facts._kins_is_switchable
        gw_facts._kins_is_switchable = lambda: True
        self.addCleanup(lambda: setattr(gw_facts, "_kins_is_switchable", sw))
        publish_reader(self, gateway, {"kins_type": 0.0, "z_eoffset_enable": False})
        gw_state._shared_status = _payload(joints_beyond_limit=["Z"], kins_type=0.0, reader_fresh=True)
        r = _run(gateway.handle_command({"cmd": "jog_cont", "axis": 2, "vel": -5.0}, True))
        self.assertTrue(r["ok"])
        self.assertEqual(self.cmd.args_of("teleop_enable"), (0,))
        args = self.cmd.args_of("jog")
        self.assertEqual(args[1], 1)      # joint jog
        self.assertEqual(args[2], 2)      # joint 2 = Z
        # jog_stop follows the RUNNING jog's mode, never switches
        self.cmd.calls.clear()
        current().stat.motion_mode = getattr(linuxcnc, "TRAJ_MODE_FREE", 1)
        r = _run(gateway.handle_command({"cmd": "jog_stop", "axis": 2}, True))
        self.assertTrue(r["ok"])
        self.assertIsNone(self.cmd.args_of("teleop_enable"))
        self.assertEqual(self.cmd.args_of("jog")[1], 1)

    def test_identity_without_a_proven_mapping_closes_with_a_reason(self):
        # SL (plan v2 §1.1): no move-off and no guessed joint-mode fallback on
        # an identity machine whose axis→joint order is not proven
        current().stat.axis_mask = 0b111111
        current().stat.motion_mode = linuxcnc.TRAJ_MODE_TELEOP
        joint_outside(current().stat, 2)
        gw_state._shared_status = _payload(joints_beyond_limit=["Z"])
        r = _run(gateway.handle_command({"cmd": "jog_cont", "axis": 2, "vel": -5.0}, True))
        self.assertEqual(r, {"ok": False, "error": "Z has no single joint — move-off closed"})
        self.assertIsNone(self.cmd.args_of("jog"))
        self.assertIsNone(self.cmd.args_of("teleop_enable"))

    def test_jog_back_inside_restores_teleop(self):
        current().stat.axis_mask = 0b111111
        current().stat.motion_mode = getattr(linuxcnc, "TRAJ_MODE_FREE", 1)   # left there by the recovery jog (fake binding lacks the constant)
        takes_teleop(self.cmd)
        gw_state._shared_status = _payload(joints_beyond_limit=[], homed=True)
        r = _run(gateway.handle_command({"cmd": "jog_cont", "axis": 2, "vel": -5.0}, True))
        self.assertTrue(r["ok"])
        self.assertEqual(self.cmd.args_of("teleop_enable"), (1,))

    def test_joint_mode_jog_passes_list_index_through(self):
        # joint mode, no declared joint order: the list index IS the joint
        # number (trivkins follows COORDINATES) — C of an XYZAC is joint 4
        current().stat.axis_mask = 0b101111
        current().stat.joints, current().stat.homed = 5, (1,) * 5 + (0,) * 4
        joint_outside(current().stat, 4)
        takes_teleop(self.cmd)
        sw = gw_facts._kins_is_switchable
        gw_facts._kins_is_switchable = lambda: True
        self.addCleanup(lambda: setattr(gw_facts, "_kins_is_switchable", sw))
        publish_reader(self, gateway, {"kins_type": 0.0, "z_eoffset_enable": False})
        r = self._send({"cmd": "jog_cont", "axis": 4, "vel": 2.0})
        self.assertTrue(r["ok"], r)
        args = self.cmd.args_of("jog")
        self.assertEqual(args[1], 1)      # joint jog
        self.assertEqual(args[2], 4)      # joint number untouched

    def test_a_homed_jog_with_the_motion_mode_unread_goes_out_nowhere(self):
        # it went out as a joint jog (package stage 2, Codex R693 MT693-02)
        current().stat.motion_mode = None
        r = self._send({"cmd": "jog_cont", "axis": 2, "vel": 2.0})
        self.assertEqual(r, {"ok": False, "error": gateway.JOG_MODE_CHANGED})
        self.assertIsNone(self.cmd.args_of("jog"))

    def test_set_params_reports_the_mdi_set_on_rcs_done(self):
        # The REAL binding's wait_complete() returns RCS_DONE (1) on success,
        # not 0: `ret != 0` reported mdi_set False on every successful set
        # (live, 2026-09-27 — the trace said the vars never reached the
        # interpreter while they had). The spy returns what the binding does.
        class _RcsDoneCmd(_RecordingCmd):
            def wait_complete(self, *_a):
                return 1
        cmd = _RcsDoneCmd()
        use(self, cmd=cmd)
        current().stat.enabled = True   # the MDI half runs on a machine that is on
        current().stat.task_mode = linuxcnc.MODE_MDI
        current().stat.interp_state = linuxcnc.INTERP_IDLE
        r = self._send({"cmd": "set_params", "sets": {"toolsetter": {"3100": 150, "3102": -300}}})
        self.assertTrue(r["ok"], r)
        self.assertEqual(cmd.args_of("mdi"), ("#3100=150.000000 #3102=-300.000000",))
        self.assertTrue(r["mdi_set"], r)

    # ---- Codex R16 XZ-06/07: the values and the command are ONE server
    # command — no continuation left in a browser for an abort to miss ----
    def _rcs(self, rc=1, block=None):
        class _Cmd(_RecordingCmd):
            def wait_complete(self, *_a):
                if block is not None:
                    block()
                return rc

            def mode(self, m):   # task follows the switch, as set_mode verifies
                self.calls.append(("mode", (m,), {}))
                current().stat.task_mode = m
                return 0
        cmd = _Cmd()
        use(self, cmd=cmd)
        current().stat.enabled = True
        current().stat.task_mode = linuxcnc.MODE_MDI
        current().stat.interp_state = linuxcnc.INTERP_IDLE
        return cmd

    def _mdis(self, cmd):
        return [a[0] for n, a, _k in cmd.calls if n == "mdi"]

    def test_an_unread_declaration_is_read_before_the_decisions_image(self):
        # Codex R749 MT-I209 (their probe, here for good): the INI names a
        # file whose [KINS] read fails — the declaration stays unread and is
        # read again at every decision. Homing is lost DURING the write
        # thread's first such read: the decision's image is taken after it
        # (the INI's name is a constant of the Link, read from its shared
        # status — at 344258dc it took the image before the read) and refuses.
        # The change happens in the source only; nothing patches hold or poll.
        cmd = self._rcs()
        st = current().stat
        homed = st.homed
        self.addCleanup(setattr, st, "homed", homed)
        st.ini_filename = "/x/machine.ini"
        self.addCleanup(setattr, gw_facts._session, "kins_decl", gw_facts._session.kins_decl)
        box = {"changed": False}

        class Ini:
            def __init__(self, path):
                self.path = path

            def find(self, section, key):
                if (section, key) == ("KINS", "KINEMATICS"):
                    if box["change"] and not box["changed"] and \
                            threading.current_thread().name.startswith("command"):
                        box["changed"] = True
                        st.homed = (0,) * len(homed)
                    raise OSError("not readable")
                return None

            def findall(self, _section, _key):
                return []
        for change in (False, True):
            with self.subTest(change=change):
                cmd.calls.clear()
                st.homed = homed
                gw_facts._session.kins_decl = None
                box.update(change=change, changed=False)
                with unittest.mock.patch.object(linuxcnc, "ini", Ini):
                    r = self._send({"cmd": "mdi", "text": "G0 X1"})
                if not change:   # the control: unread, nothing refuses (TestNoNewRefusalOnThreeAxes)
                    self.assertTrue(r["ok"], r)
                    self.assertEqual(self._mdis(cmd), ["G0 X1"])
                    continue
                self.assertTrue(box["changed"], "the case did not happen")
                self.assertFalse(r["ok"], r)
                self.assertIn("homed", r["error"].lower(), r)
                self.assertEqual(self._mdis(cmd), [], "no line after the declaration's read")

    _LINK_FACTS = ("kins_decl", "coord_without_homing", "spindle_before_homing",
                   "joint_jog", "axis_joint_map", "_servo_period_cache", "_coord_cfg")

    def _cold(self):
        """The Link's config facts unread, as at a write's first use."""
        for name in self._LINK_FACTS:
            if not hasattr(self, "_facts_kept"):
                self._facts_kept = {}
            if name not in self._facts_kept:
                self._facts_kept[name] = getattr(link_fixture.home(name), name)
                self.addCleanup(setattr, link_fixture.home(name), name, self._facts_kept[name])
            setattr(link_fixture.home(name), name, None)

    def test_an_ini_that_does_not_open_breaks_no_write(self):
        # 3b-2 B: _write_prework reads the Link's config facts in every
        # ordinary write's thread, also one without an admission (Machine
        # Off, a coolant off): an INI that cannot be opened is an unread
        # fact, never an exception out of the write
        current().stat.ini_filename = "/x/machine.ini"
        for msg, wrote in (({"cmd": "machine_off"}, "state"), ({"cmd": "flood_off"}, "flood"),
                           ({"cmd": "mist_off"}, "mist"), ({"cmd": "set_feed_override", "scale": 0.5}, "feedrate"),
                           ({"cmd": "mdi", "text": "G0 X1"}, "mdi")):
          for error in (OSError, linuxcnc.error):     # the binding's own is a RuntimeError (R750 MT-I210)
            with self.subTest(msg["cmd"], error=error.__name__):
                cmd, opened = self._rcs(), []
                self._cold()

                def ini(path, opened=opened, error=error):
                    opened.append(threading.current_thread().name)
                    raise error("not readable")
                with unittest.mock.patch.object(linuxcnc, "ini", ini):
                    r = self._send(msg)
                self.assertTrue(any(t.startswith("command") for t in opened), "the case did not happen")
                self.assertTrue(r["ok"], r)
                self.assertIn(wrote, [n for n, _a, _k in cmd.calls])

    def test_the_links_config_facts_are_memory_in_the_window(self):
        # 3b-2 B, Codex R749 MT-I209: whatever an admission asks of the
        # Link's config after its image, _write_prework read before it — on
        # a Link whose facts nobody read yet, each of the four, in both
        # admitted writes (an NML write, a HAL message). A record emitted in
        # the window waits for no lock there (the tripwire sees the log's)
        current().stat.ini_filename = "/x/machine.ini"

        class Ini:
            def __init__(self, _path):
                pass

            def find(self, section, key):
                return {("EMCMOT", "SERVO_PERIOD"): "1000000", ("TRAJ", "LINEAR_UNITS"): "mm"}.get((section, key))

            def findall(self, _section, _key):
                return []
        facts = {"declaration": gw_facts._decl_facts, "mapping": gw_facts._axis_joint_map,
                 "servo period": gw_facts._servo_period,
                 "coordinates": lambda: gw_state._coord_config(gw_link.link())}
        for way in ("nml", "hal"):
            for name, read in facts.items():
                with self.subTest(way=way, fact=name):
                    self._rcs()
                    self._cold()
                    opened, imaged = [], []

                    def ini(path, opened=opened, imaged=imaged):
                        opened.append("in the window" if imaged else "before")
                        return Ini(path)

                    def admit(read=read, imaged=imaged):
                        gw_link.link().stat.poll()
                        imaged.append(gw_link._writing.mine[1].imaged)
                        read()
                        gateway._trace.emit("test.window", way=way)   # its log's lock: after the call (R750 MT-I211)
                        return None

                    async def write(way=way, admit=admit):
                        lk = gw_link.link()
                        if way == "nml":
                            await gw_lane._cmd_blocking(lk, gw_link.op(linuxcnc.command.flood, linuxcnc.FLOOD_OFF),
                                                        wait=None, admit=admit)
                        else:
                            await gw_link._in_write_status(lk, gw_state._admitted_hal_call, lk, {"x": 1}, admit, None)
                    with unittest.mock.patch.object(linuxcnc, "ini", ini), \
                            unittest.mock.patch.object(gw_state, "_hal_write", lambda _p: True):
                        asyncio.run(write())
                    self.assertEqual(imaged, [True], "the case did not happen: no image in the admission")
                    self.assertIn("before", opened, "the case did not happen: the facts were not cold")
                    self.assertNotIn("in the window", opened)

    def test_the_links_config_facts_take_no_image(self):
        # 3b-2 B, Codex R749 MT-I209: a fact's own path and constants come
        # from the Link's shared status. Asked cold in an open window (an INI
        # nobody could read before), the window's image is still to come
        current().stat.ini_filename = "/x/machine.ini"
        facts = {"declaration": gw_facts._decl_facts, "mapping": gw_facts._axis_joint_map,
                 "servo period": gw_facts._servo_period,
                 "coordinates": lambda: gw_state._coord_config(gw_link.link())}

        class Ini:
            def __init__(self, _path):
                pass

            def find(self, _section, _key):
                return None

            def findall(self, _section, _key):
                return []
        for name, read in facts.items():
            with self.subTest(fact=name):
                self._rcs()
                self._cold()
                opened = []

                def ini(path, opened=opened):
                    opened.append(path)
                    return Ini(path)
                with unittest.mock.patch.object(linuxcnc, "ini", ini), gw_link._write_status(gw_link.link()):
                    mine = gw_link._writing.mine[1]
                    mine.hold()
                    read()
                    self.assertEqual(opened, ["/x/machine.ini"], "the case did not happen: the fact was not cold")
                    self.assertFalse(mine.imaged)

    def test_the_log_waits_for_nobody_between_the_decision_and_the_call(self):
        # Codex R750 MT-I211 (their probe, here for good): another process
        # holds the trace's lock; the booking's record waited its 20 ms
        # between the decision and the call, and a line went out to an
        # interpreter that had begun to read meanwhile. Now the records are
        # kept until the call is out — all of them, with their own times
        sleeps, wrote, log = [], [], None
        cmd = self._rcs()

        def mdi(line):
            wrote.append((line, len(sleeps), time.time_ns()))
            cmd.calls.append(("mdi", (line,), {}))
        cmd.mdi = mdi
        with tempfile.TemporaryDirectory() as d, open(d + "/lock", "w") as lock:
            log = lcnc_trace.CoordinatedFileHandler(d + "/trace", d + "/lock", max_bytes=100000, backups=1,
                                                    report_prefix="gateway")
            log.setFormatter(logging.Formatter("%(message)s"))
            logger = logging.Logger("window", logging.INFO)
            logger.addHandler(log)
            command = threading.current_thread

            def nap(seconds):
                if command().name.startswith("command"):
                    sleeps.append(seconds)
                    fcntl.flock(lock, fcntl.LOCK_UN)      # the other process is done
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

            class Handler(logging.Filter):     # only the command thread's records reach the locked file
                def filter(self, _record):
                    return command().name.startswith("command")
            log.addFilter(Handler())
            clock = types.SimpleNamespace(**{**vars(time), "sleep": nap})
            try:
                with unittest.mock.patch.multiple(lcnc_trace, _logger=logger, _initialized=True, time=clock):
                    r = self._send({"cmd": "mdi", "text": "G10 L2 P1 X1"})
            finally:
                log.close()
            with open(d + "/trace") as fh:
                records = [json.loads(ln) for ln in fh]
        self.assertTrue(r["ok"], r)
        self.assertEqual([(line, naps) for line, naps, _t in wrote], [("G10 L2 P1 X1", 0)])
        self.assertTrue(sleeps, "the case did not happen: the log was never locked")
        booked = [x for x in records if x["tag"] == "coord.booked"]
        self.assertEqual(len(booked), 1, records)
        self.assertLess(booked[0]["t_wall_ns"], wrote[0][2], "the time it was booked, not written")

    def test_a_link_changed_during_the_prework_writes_nothing(self):
        # 3b-2 B: the prework may wait (an INI read); a write without an
        # admission compares its Link once — after it, never before
        current().stat.ini_filename = "/x/machine.ini"
        for msg in ({"cmd": "machine_off"}, {"cmd": "flood_off"}, {"cmd": "mdi", "text": "G0 X1"}):
            with self.subTest(msg["cmd"]):
                cmd, box = self._rcs(), []
                self._cold()
                stat = current().stat

                def ini(path, box=box, cmd=cmd, stat=stat):
                    if threading.current_thread().name.startswith("command") and not box:
                        box.append(1)
                        swap_connection(FakeConnection(stat=stat, cmd=cmd))
                    raise OSError("not readable")
                with unittest.mock.patch.object(linuxcnc, "ini", ini):
                    r = self._send(msg)
                self.assertTrue(box, "the case did not happen")
                self.assertFalse(r["ok"], r)
                self.assertEqual([c for c in cmd.calls if c[0] != "wait_complete"], [])

    def test_mdi_with_vars_sends_the_line_only_after_the_interpreter_took_them(self):
        cmd = self._rcs()
        r = self._send({"cmd": "mdi", "text": "T5 M600", "vars": {"3100": 150, "3102": -300}})
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["mdi_set"], r)
        # A measurement the WebUI starts is never skipped by a stale one-shot
        # skip flag (live R17 check): #3116=0 rides with the values.
        self.assertEqual(self._mdis(cmd), ["#3100=150.000000 #3102=-300.000000 #3116=0.000000", "T5 M600"])

    def test_mdi_with_vars_not_taken_over_sends_no_line(self):
        cmd = self._rcs(rc=3)   # RCS_ERROR
        r = self._send({"cmd": "mdi", "text": "T5 M600", "vars": {"3100": 150}})
        self.assertFalse(r["ok"], r)
        self.assertIn("not taken over", r["error"])
        self.assertEqual(self._mdis(cmd), ["#3100=150.000000 #3116=0.000000"], "the values, never the line")

    def test_mdi_with_vars_on_a_machine_that_is_off_sends_nothing_of_the_line(self):
        cmd = self._rcs()
        current().stat.enabled = False
        r = self._send({"cmd": "mdi", "text": "T5 M600", "vars": {"3100": 150}})
        self.assertFalse(r["ok"], r)
        self.assertNotIn("T5 M600", self._mdis(cmd))

    def test_an_abort_while_the_values_are_set_sends_no_line(self):
        # abort/estop from ANY client cancel the in-flight handler
        # (_preempt_inflight): cancelled while the values' MDI waits, the
        # line never goes — nothing is left to revive once the gate reopens.
        import threading
        entered, release = threading.Event(), threading.Event()
        cmd = self._rcs(block=lambda: (entered.set(), release.wait(5)))

        async def scenario():
            gw_state._shared_status = _payload()
            task = asyncio.ensure_future(gateway.handle_command(
                {"cmd": "mdi", "text": "T5 M600", "vars": {"3100": 150}}, True))
            for _ in range(400):                 # 2 s: the values' wait must be reached
                if entered.is_set() or task.done():
                    break
                await asyncio.sleep(0.005)
            self.assertTrue(entered.is_set(), "the handler never waited for the values")
            task.cancel()
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        _run(scenario())
        self.assertEqual(self._mdis(cmd), ["#3100=150.000000 #3116=0.000000"])

    # ---- Codex R18 XZ-11: a normal start never takes over an old one-shot
    # skip flag — #3116 skips the next measurement of the tool in the spindle
    # (tool_touch_off.ngc o<450>) ----
    def _started(self, cmd):
        return [(n, a) for n, a, _k in cmd.calls if n in ("mdi", "auto")]

    def _starts(self):
        return (("cycle_start", {"cmd": "cycle_start"}),
                ("auto_step", {"cmd": "auto_step"}),
                ("mdi", {"cmd": "mdi", "text": "T5 M600"}),
                ("tool_change", {"cmd": "tool_change", "tool_number": 5}))

    def test_the_gateway_boots_with_the_skip_flag_unknown(self):
        self.assertIs(_SKIP_FLAG_AT_BOOT, True)

    def test_no_start_while_run_from_line_is_starting_or_ending(self):
        # Codex R18 (cycle_start_during_flag_cleanup): the clear waited for
        # a settled idle with #3116 still 5, and a Cycle Start from another
        # client ran the program from line 0 with it.
        self._with_program()
        for slot, reason in (("_rfl_task", "Run from line is starting — abort it first"),
                             ("_rfl_flag_task", "Run from line is ending — wait")):
            for name, msg in self._starts():
                with self.subTest(slot=slot, start=name):
                    cmd = self._rcs()
                    setattr(link_fixture.home(slot), slot, _Pending())
                    r = self._send(msg)
                    setattr(link_fixture.home(slot), slot, None)
                    self.assertEqual(r, {"ok": False, "error": reason})
                    self.assertEqual(self._started(cmd), [], "nothing sent")
            with self.subTest(slot=slot, start="auto_run without a pre-measurement"):
                cmd = self._rcs()
                setattr(link_fixture.home(slot), slot, _Pending())
                r, spawned = self._auto_run()
                setattr(link_fixture.home(slot), slot, None)
                self.assertEqual(r, {"ok": False, "error": reason})
                self.assertEqual((self._started(cmd), spawned), ([], []))

    def test_a_start_clears_a_flag_that_may_be_set_first(self):
        # After a clear that failed (E-Stop, machine off), after the
        # sequence's own start (the skim consumes the flag — an abort can cut
        # it short) and at boot: the flag may be set, and the start clears it
        # in this same command before anything runs.
        expected = {
            "cycle_start": [("mdi", ("#3116=0.000000",)), ("auto", (linuxcnc.AUTO_RUN, 0))],
            "auto_step": [("mdi", ("#3116=0.000000",)), ("auto", (linuxcnc.AUTO_STEP,))],
            "mdi": [("mdi", ("#3116=0.000000",)), ("mdi", ("T5 M600",))],
            "tool_change": [("mdi", ("#3116=0.000000",)), ("mdi", ("T5 M6",)), ("mdi", ("G43 H5",))],
        }
        for name, msg in self._starts():
            with self.subTest(start=name):
                cmd = self._rcs()
                gw_start._skip_flag_unknown = True
                r = self._send(msg)
                self.assertTrue(r["ok"], r)
                self.assertEqual(self._started(cmd), expected[name])
                self.assertFalse(gw_start._skip_flag_unknown, "known clear once the interpreter took it")
                cmd.calls.clear()
                self.assertTrue(self._send(msg)["ok"])
                self.assertNotIn(("mdi", ("#3116=0.000000",)), self._started(cmd), "only once")
        self._with_program()
        with self.subTest(start="auto_run without a pre-measurement"):
            cmd = self._rcs()
            gw_start._skip_flag_unknown = True
            r, _ = self._auto_run()
            self.assertTrue(r["ok"], r)
            self.assertEqual(self._started(cmd), [("mdi", ("#3116=0.000000",)), ("auto", (linuxcnc.AUTO_RUN, 4))])
        with self.subTest(start="auto_run with safe Z (the sequence's skim)"):
            cmd = self._rcs()
            gw_start._skip_flag_unknown = True
            r, spawned = self._auto_run(safe_z=True)
            self.assertTrue(r["ok"], r)
            self.assertEqual((self._mdis(cmd), len(spawned)), (["#3116=0.000000"], 1))
        with self.subTest(start="auto_run with a pre-measurement: the values carry the clear"):
            cmd = self._rcs()
            gw_start._skip_flag_unknown = True
            vals = _ts_section(self)          # the server's section, the dialog's values (P2)
            r, spawned = self._auto_run(pre_tool=5, probe_vars=vals)
            self.assertTrue(r["ok"], r)
            sent = " ".join(self._mdis(cmd))
            self.assertTrue("#3100=150.000000" in sent and "#3116=0.000000" in sent, sent)
            self.assertEqual(len(spawned), 1)
            self.assertFalse(gw_start._skip_flag_unknown)

    def test_an_entry_line_past_the_limit_is_refused_before_the_start_guard(self):
        # Codex R366 VM-I11, R367: with the program loaded and confirmed (the
        # refusal is the entry line's, not the program binding's) — the entry
        # rapid is judged before _start_guard: no skip-flag clear, no mode
        # switch, no sequence; a sane entry goes to the sequence
        self._with_program()
        cmd = self._rcs()
        gw_start._skip_flag_unknown = True
        r, spawned = self._auto_run(entry_x=1e300, entry_y=0.0)
        self.assertFalse(r["ok"], r)
        self.assertIn("bytes", r["error"])
        self.assertEqual([c for c in cmd.calls if c[0] in ("mdi", "mode", "auto")], [], "nothing written")
        self.assertEqual(spawned, [])
        self.assertTrue(gw_start._skip_flag_unknown, "the clear never ran")
        cmd = self._rcs()
        r, spawned = self._auto_run(entry_x=10.0, entry_y=0.0)
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(spawned), 1)

    def test_an_entry_position_always_takes_the_safe_z_retract(self):
        # the dialog's own switch names one run's retract; with an X/Y entry
        # move the retract is not a choice (settings package 5c)
        self._with_program()
        for safe_z, entry, want in ((False, {"entry_x": 10.0, "entry_y": 0.0}, [True]), (False, {}, []), (True, {}, [True])):
            with self.subTest(safe_z=safe_z, entry=entry):
                self._rcs()
                r, spawned = self._auto_run(safe_z=safe_z, **entry)
                self.assertTrue(r["ok"], r)
                self.assertEqual([args[2] for args, _ in spawned], want, "no sequence at all without a retract")

    def test_a_start_whose_clear_is_refused_starts_nothing(self):
        for name, msg in self._starts():
            with self.subTest(start=name):
                cmd = self._rcs(rc=3)   # RCS_ERROR
                gw_start._skip_flag_unknown = True
                r = self._send(msg)
                self.assertEqual(r, {"ok": False, "error": "Skip flag #3116 not cleared — nothing started"})
                self.assertEqual(self._started(cmd), [("mdi", ("#3116=0.000000",))], "the clear, never the start")
                self.assertTrue(gw_start._skip_flag_unknown)

    # --- 3b-2 B (after Codex R747 MT-I203): a start's FIRST write — the
    # guard's clear, the toolsetter sync, the run-from-line values, the MDI
    # line — carries the start's class on a current read; unhomed at the
    # first read inside a write thread, nothing goes out ---------------------
    def _unhomed_at_the_first_thread_read(self):
        from test_button_gates import closing_at_thread_read
        st = current().stat
        homed = st.homed
        self.addCleanup(setattr, st, "homed", homed)
        st.homed = (1,) * len(homed)
        return closing_at_thread_read(1, lambda: setattr(st, "homed", (0,) * len(homed)))

    def _writes(self, cmd):
        return [(n, a) for n, a, _k in cmd.calls if n in ("mode", "mdi", "auto")]

    def test_flag_unknown_a_start_unhomed_at_the_first_write_writes_nothing(self):
        starts = [s for s in self._starts() if s[0] != "tool_change"]   # MT-I203's own (test_admission_fields)
        for name, msg in starts:
            for mode in (linuxcnc.MODE_MDI, linuxcnc.MODE_MANUAL):
                with self.subTest(start=name, mode=mode):
                    cmd = self._rcs()
                    current().stat.task_mode = mode
                    gw_start._skip_flag_unknown = True
                    count, patch_ = self._unhomed_at_the_first_thread_read()
                    with patch_:
                        r = self._send(msg)
                    self.assertGreaterEqual(count[0], 1, "the change never happened")
                    self.assertFalse(r["ok"], r)
                    self.assertIn("homed", r["error"].lower(), r)
                    self.assertEqual(self._writes(cmd), [], "neither the switch nor the clear")
                    self.assertTrue(gw_start._skip_flag_unknown, "the flag stays unknown")

    def test_flag_unknown_a_run_from_line_unhomed_at_the_first_write_writes_nothing(self):
        self._with_program()
        vals = _ts_section(self)
        for over in ({}, {"safe_z": True}, {"pre_tool": 5, "probe_vars": vals}):
            with self.subTest(**{k: v for k, v in over.items() if k != "probe_vars"}):
                cmd = self._rcs()
                gw_start._skip_flag_unknown = True
                count, patch_ = self._unhomed_at_the_first_thread_read()
                with patch_:
                    r, spawned = self._auto_run(**over)
                self.assertGreaterEqual(count[0], 1, "the change never happened")
                self.assertFalse(r["ok"], r)
                self.assertIn("homed", r["error"].lower(), r)   # the refusal's own reason
                self.assertEqual((self._writes(cmd), spawned), ([], []), "no clear, no values, no sequence")
                self.assertTrue(gw_start._skip_flag_unknown)

    def test_a_start_whose_toolsetter_sync_is_its_first_write_carries_its_class(self):
        # the flag known: the toolsetter values (set up, not yet booked) are
        # the start's first write
        _ts_section(self)
        self._with_program()
        for name, send in (("cycle_start", lambda: (self._send({"cmd": "cycle_start"}), [])),
                           ("auto_step", lambda: (self._send({"cmd": "auto_step"}), [])),
                           ("auto_run", lambda: self._auto_run()),
                           ("auto_run with safe Z (the sequence)", lambda: self._auto_run(safe_z=True))):
            with self.subTest(start=name):
                cmd = self._rcs()
                gw_toolsetter._ts_basis.clear()
                count, patch_ = self._unhomed_at_the_first_thread_read()
                with patch_:
                    r, spawned = send()
                self.assertGreaterEqual(count[0], 1, "the change never happened")
                self.assertFalse(r["ok"], r)
                self.assertIn("homed", r["error"].lower(), r)   # the refusal's own reason
                self.assertEqual((self._writes(cmd), spawned), ([], []), "no values, no start, no sequence")

    def test_a_plain_run_from_line_unhomed_at_its_first_write_writes_nothing(self):
        # the flag known, nothing to sync: the spindle's switch, or the
        # switch to AUTO, is the first write — it carries the class `run`
        # (it admitted the kinematics only)
        self._with_program()
        spin = {"spindle_dir": "forward", "spindle_speed": 1000}
        for over, mode in (({}, linuxcnc.MODE_MDI), (spin, linuxcnc.MODE_MDI), (spin, linuxcnc.MODE_MANUAL)):
            # in MANUAL no switch goes out: the spindle is the first write
            with self.subTest(spindle="spindle_dir" in over, mode=mode):
                cmd = self._rcs()
                current().stat.task_mode = mode
                count, patch_ = self._unhomed_at_the_first_thread_read()
                with patch_:
                    r, spawned = self._auto_run(**over)
                self.assertGreaterEqual(count[0], 1, "the change never happened")
                self.assertFalse(r["ok"], r)
                self.assertIn("homed", r["error"].lower(), r)
                writes = [(n, a) for n, a, _k in cmd.calls if n in ("mode", "mdi", "auto", "spindle")]
                self.assertEqual((writes, spawned), ([], []), "no switch, no spindle, no start")

    def test_a_plain_run_from_line_with_its_spindle_writes_in_order(self):
        self._with_program()
        cmd = self._rcs()
        r, _ = self._auto_run(spindle_dir="forward", spindle_speed=1000)
        self.assertTrue(r["ok"], r)
        self.assertEqual([n for n, _a, _k in cmd.calls if n in ("mode", "spindle", "auto")],
                         ["mode", "spindle", "mode", "auto"])

    def test_an_mdi_line_unhomed_since_the_snapshot_is_refused_before_any_write_thread(self):
        # the line's class on a current read before the switch is queued
        from test_button_gates import closing_at_thread_read
        for mode in (linuxcnc.MODE_MDI, linuxcnc.MODE_MANUAL):
            with self.subTest(mode=mode):
                cmd = self._rcs()
                current().stat.task_mode = mode
                st = current().stat
                homed = st.homed
                self.addCleanup(setattr, st, "homed", homed)
                st.homed = (0,) * len(homed)
                count, patch_ = closing_at_thread_read(0, lambda: None)
                with patch_:
                    r = self._send({"cmd": "mdi", "text": "G0 X1"})
                self.assertEqual(count[0], 0, "refused before any write thread")
                self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("ready", True)})
                self.assertEqual(self._writes(cmd), [])

    def test_an_mdi_line_unhomed_at_its_first_write_writes_nothing(self):
        for mode in (linuxcnc.MODE_MDI, linuxcnc.MODE_MANUAL):
            for msg in ({"cmd": "mdi", "text": "G0 X1"},
                        {"cmd": "mdi", "text": "T5 M600", "vars": {"3100": 150}}):
                with self.subTest(mode=mode, vars="vars" in msg):
                    cmd = self._rcs()
                    current().stat.task_mode = mode
                    count, patch_ = self._unhomed_at_the_first_thread_read()
                    with patch_:
                        r = self._send(msg)
                    self.assertEqual(count[0], 1)
                    self.assertEqual(r["ok"], False, r)
                    self.assertIn("homed", r["error"].lower(), r)
                    self.assertEqual(self._writes(cmd), [], "no switch, no values, no line")

    def test_an_mdi_line_with_the_interpreter_busy_at_its_first_write_writes_nothing(self):
        # a second line while the first runs: the published status still
        # showed idle, the write thread's own read shows it busy — refused
        # (before 3b-2 B it went out and LinuxCNC queued it)
        from test_button_gates import closing_at_thread_read
        from command_policy import MACHINE_BUSY
        st = current().stat
        interp = st.interp_state
        self.addCleanup(setattr, st, "interp_state", interp)
        for mode in (linuxcnc.MODE_MDI, linuxcnc.MODE_MANUAL):
            with self.subTest(mode=mode):
                cmd = self._rcs()
                st.task_mode = mode
                st.interp_state = interp
                count, patch_ = closing_at_thread_read(1, lambda: setattr(st, "interp_state", linuxcnc.INTERP_READING))
                with patch_:
                    r = self._send({"cmd": "mdi", "text": "G0 X1"})
                self.assertEqual(count[0], 1)
                self.assertEqual(r, {"ok": False, "error": MACHINE_BUSY})
                self.assertEqual(self._writes(cmd), [], "no switch, no line")

    # --- 3b-2 B (Codex R748 MT-I206): what any poll of a write thread saw,
    # no later write overrides — whichever term polled, the class, the idle
    # term or the booking. The change at EVERY real poll of the control run.
    def _at_every_poll(self, send, change, prepare):
        import threading
        st = current().stat

        def run(n):
            cmd = prepare()
            real = st.poll
            box = {"polls": 0, "at": None}

            def poll(*a, **k):
                if threading.current_thread().name.startswith("command"):
                    box["polls"] += 1
                    if box["polls"] == n:
                        box["at"] = len(cmd.calls)
                        change()
                return real(*a, **k)
            with _patch.object(st, "poll", poll):
                r = send()
            return cmd, box, r
        cmd, box, r = run(0)
        self.assertTrue(r["ok"], r)
        self.assertGreater(box["polls"], 0)
        for n in range(1, box["polls"] + 1):
            with self.subTest(poll=n):
                cmd, box, r = run(n)
                self.assertIsNotNone(box["at"], "the change never happened")
                self.assertEqual(cmd.calls[box["at"]:], [], (n, r))

    def test_a_change_any_poll_saw_stops_every_later_write(self):
        st = current().stat
        homed, interp = st.homed, st.interp_state
        self.addCleanup(setattr, st, "homed", homed)
        unhome = lambda: setattr(st, "homed", (0,) * len(homed))   # noqa: E731
        busy = lambda: setattr(st, "interp_state", linuxcnc.INTERP_READING)   # noqa: E731

        def prepare(mode, flag_unknown=False):
            def go():
                cmd = self._rcs()
                st.homed, st.interp_state, st.task_mode = homed, interp, mode
                gw_start._skip_flag_unknown = flag_unknown
                return cmd
            return go
        self._with_program()
        cases = (
            ("mdi in MDI, unhomed", {"cmd": "mdi", "text": "G0 X1"}, unhome, linuxcnc.MODE_MDI, False),
            ("mdi in MANUAL, unhomed", {"cmd": "mdi", "text": "G0 X1"}, unhome, linuxcnc.MODE_MANUAL, False),
            ("mdi in MANUAL, busy", {"cmd": "mdi", "text": "G0 X1"}, busy, linuxcnc.MODE_MANUAL, False),
            ("mdi with values, flag unknown", {"cmd": "mdi", "text": "T5 M600", "vars": {"3100": 150}},
             unhome, linuxcnc.MODE_MDI, True),
            ("cycle start, flag unknown, unhomed", {"cmd": "cycle_start"}, unhome, linuxcnc.MODE_MDI, True),
            ("cycle start from MANUAL, busy", {"cmd": "cycle_start"}, busy, linuxcnc.MODE_MANUAL, False),
            ("step, flag unknown, unhomed", {"cmd": "auto_step"}, unhome, linuxcnc.MODE_MDI, True))
        for name, msg, change, mode, flag in cases:
            with self.subTest(case=name):
                self._at_every_poll(lambda: self._send(msg), change, prepare(mode, flag))

    def test_a_held_window_reads_one_image(self):
        # the window itself (Codex R748 MT-I206): one poll, one reader
        # snapshot; a failed poll stays unread; after it, both anew; renew()
        # (the tool load's second admission) takes a new image IN the window,
        # and outside one opens none
        import time as _time
        conn = gw_link._link
        st = current().stat
        real, polls = st.poll, [0]
        fail = [False]

        def poll(*a, **k):
            polls[0] += 1
            if fail[0]:
                raise linuxcnc.error("no status")
            return real(*a, **k)
        snaps = iter([({"kins_type": k}, _time.monotonic()) for k in range(6)])
        with _patch.object(st, "poll", poll), \
                _patch.object(gw_state, "_reader_current_now", lambda: next(snaps)):
            with gw_link._write_status(conn):
                held = gw_link._writing.mine[1]
                held.hold()
                conn.stat.poll()
                conn.stat.poll()
                a, b = gw_state._reader_fresh_snapshot(), gw_state._reader_fresh_snapshot()
                self.assertEqual(polls[0], 1, "one poll in the window")
                self.assertIs(a, b, "one reader snapshot in the window")
                held.release()
                conn.stat.poll()
                self.assertEqual(polls[0], 2, "after the window: anew")
                self.assertEqual(gw_state._reader_fresh_snapshot()["kins_type"], 1)
                fail[0], polls[0] = True, 0
                held.hold()
                with self.assertRaises(linuxcnc.error):
                    conn.stat.poll()
                with self.assertRaises(linuxcnc.error):
                    conn.stat.poll()
                self.assertEqual(polls[0], 1, "a failed image stays unread: no second poll")
                self.assertEqual(gw_state._reader_fresh_snapshot()["kins_type"], 2)   # the window's
                fail[0] = False
                held.release()
                conn.stat.poll()
                conn.stat.poll()
                self.assertEqual(polls[0], 3, "no window: every poll reads")
                self.assertEqual(gw_state._reader_fresh_snapshot()["kins_type"], 3)
                self.assertEqual(gw_state._reader_fresh_snapshot()["kins_type"], 4)

    def test_a_stop_goes_out_whatever_a_poll_shows(self):
        # the stops keep their own path: a failing poll, an unhomed one —
        # the abort still goes out
        import threading
        st = current().stat
        homed = st.homed
        self.addCleanup(setattr, st, "homed", homed)
        for what in ("fails", "unhomed"):
            for n in (1, 2):
                with self.subTest(poll=what, n=n):
                    cmd = self._rcs()
                    st.homed = homed
                    real, count = st.poll, [0]

                    def poll(*a, **k):
                        if threading.current_thread().name.startswith("command"):
                            count[0] += 1
                            if count[0] == n:
                                if what == "fails":
                                    raise linuxcnc.error("poll failed")
                                st.homed = (0,) * len(homed)
                        return real(*a, **k)
                    with _patch.object(st, "poll", poll):
                        r = self._send({"cmd": "abort"})
                    self.assertTrue(r["ok"], r)
                    self.assertIn("abort", [c[0] for c in cmd.calls])

    def test_an_mdi_line_unchanged_switches_and_writes(self):
        cmd = self._rcs()
        current().stat.task_mode = linuxcnc.MODE_MANUAL
        r = self._send({"cmd": "mdi", "text": "G0 X1"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(self._writes(cmd), [("mode", (linuxcnc.MODE_MDI,)), ("mdi", ("G0 X1",))])

    def test_a_step_in_a_paused_program_clears_nothing(self):
        # A paused program is the one a start already cleared for — or the
        # run from line's own, whose skim owns the flag. No MDI while paused.
        cmd = self._rcs()
        current().stat.paused = True
        gw_start._skip_flag_unknown = True
        r = self._send({"cmd": "auto_step"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(self._started(cmd), [("auto", (linuxcnc.AUTO_STEP,))])

    def test_a_held_jog_names_itself_when_the_flag_is_to_be_cleared(self):
        cmd = self._rcs()
        gw_start._skip_flag_unknown = True

        async def _refuse(mode, **_kw):
            raise RuntimeError("Task refused the mode switch — release the jog")
        import unittest.mock
        with unittest.mock.patch.object(gw_lane, "set_mode", _refuse):
            r = self._send({"cmd": "cycle_start"})
        self.assertFalse(r["ok"], r)
        self.assertIn("release the jog", r["error"])
        self.assertEqual(self._started(cmd), [])

    def test_an_mdi_that_names_the_flag_leaves_it_unknown(self):
        for vars_ in (None, {"3100": 150}):
            with self.subTest(vars=vars_):
                self._rcs()
                gw_start._skip_flag_unknown = False
                msg = {"cmd": "mdi", "text": "#3116=5"}
                if vars_:
                    msg["vars"] = vars_   # its values' #3116=0 go first, the line after
                r = self._send(msg)
                self.assertTrue(r["ok"], r)
                self.assertTrue(gw_start._skip_flag_unknown, "the next start clears it first")

    def _auto_run(self, published=None, published_version=7, pending_load=None, published_program="active", **over):
        """auto_run as the dialog sends it: the path, the published version
        and the fingerprint of the text it showed — by default the text on
        disk, published as that version (`published` overrides).
        `pending_load`: a load sent after it and not yet observed."""
        import time as _time, unittest.mock
        gw_state._status_runtime.program = program = gateway._status_runtime_mod.LoadedProgram()
        program.update(None, True, _time.monotonic())
        load_program(program, self.prog)
        if pending_load:
            program.request_load(pending_load, _time.monotonic())
        source = gateway.program_source(self.prog)
        # the load the dialog showed (P2b-F1-2): the active identity, published as it
        active = gw_start._active_program_id() or f"{gw_state._TRIP_EPOCH}.0"
        msg = {"cmd": "auto_run", "line": 4, "file": self.prog, "version": 7, "source": source,
               "program_id": active}
        msg.update(over)
        spawned = []

        async def _fake_sequence(*a, **k):
            spawned.append((a, k))
        with unittest.mock.patch.object(gw_state._bulk, "preview_version", published_version), \
                unittest.mock.patch.object(gw_state._bulk, "published_source",
                                           source if published is None else published), \
                unittest.mock.patch.object(gateway, "_rfl_sequence", _fake_sequence), \
                unittest.mock.patch.object(gw_state._bulk, "reparse_pending", False), \
                unittest.mock.patch.object(gw_state._bulk, "reparse_pending_reason", None), \
                unittest.mock.patch.object(gw_state._bulk, "refresh_running", False), \
                unittest.mock.patch.object(gw_state._bulk, "published_program",
                                           active if published_program == "active" else published_program):
            r = self._send(msg)
            self.reparse_requested = (gw_state._bulk.reparse_pending, gw_state._bulk.reparse_pending_reason)
        return r, spawned

    def _with_program(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.prog = str(Path(tmp.name) / "a.ngc")
        Path(self.prog).write_text("T5 M600\nG0 X10 Y20\nG1 X11\nG1 X12\nM2\n")

    def test_every_start_books_what_it_may_write_before_it_goes_out(self):
        # Codex R105 VP-I60: the toolsetter basis is booked in _cmd_blocking —
        # every MDI line and AUTO run / step passes it — BEFORE the command
        # reaches the controller. A direct run from a line (no
        # pre-measurement) left a program that writes #3009 under a `read`
        # basis; MDI, cycle start and step booked only after their await.
        from gateway_util import TOOLSETTER_BASIS_KEYS
        saved = (dict(gw_toolsetter._ts_basis), gw_toolsetter._ts_basis_version, gw_state._bulk.last_file,
                 gw_state._bulk.published_toolsetter)
        self.addCleanup(lambda: [setattr(gw_toolsetter, "_ts_basis", saved[0]),
                                 setattr(gw_toolsetter, "_ts_basis_version", saved[1]),
                                 setattr(gw_state._bulk, "last_file", saved[2]),
                                 setattr(gw_state._bulk, "published_toolsetter", saved[3])])
        self._with_program()
        Path(self.prog).write_text("G21 G90\nG0 X1 Y1 Z0\n#3009=4\nG0 X2\nM2\n")
        gw_state._bulk.last_file = self.prog
        gw_state._bulk.published_toolsetter = {"routine": False, "writes": [3009]}
        # the published payload is the loaded program's own (P2b-F1-1: by identity)
        _own = _patch.object(gw_state._bulk, "published_is_active", return_value=True)
        _own.start()
        self.addCleanup(_own.stop)
        cmd = self._rcs()
        at_send = []
        remap_env = gw_lane._remap_env
        self.addCleanup(lambda: setattr(gw_lane, "_remap_env", remap_env))
        gw_lane._remap_env = lambda: gw_lane.RemapEnv([], [])   # a configuration without remaps
        claims = list(gw_start._source_claims)
        self.addCleanup(lambda: gw_start._source_claims.__setitem__(slice(None), claims))
        for name in ("auto", "mdi"):
            # named like the binding's methods: _start_kind reads the name
            # (this double's generic recorder is called `record`)
            def spy(*a, _orig=getattr(cmd, name), **k):
                at_send.append(gw_toolsetter._ts_basis[3009]["origin"])
                return _orig(*a, **k)
            spy.__name__ = name
            setattr(cmd, name, spy)
        for kind in ("auto_run", "cycle_start", "auto_step", "mdi"):
            with self.subTest(kind=kind):
                gw_toolsetter._ts_book({k: 3.0 for k in TOOLSETTER_BASIS_KEYS}, "read")
                at_send.clear()
                if kind == "auto_run":
                    r = self._auto_run(line=2)[0]
                elif kind == "mdi":
                    current().stat.task_mode = linuxcnc.MODE_MDI
                    r = self._send({"cmd": "mdi", "text": "#3 0 0 9=4"})
                else:
                    current().stat.task_mode = linuxcnc.MODE_AUTO
                    r = self._send({"cmd": kind})
                self.assertTrue(r["ok"], r)
                self.assertEqual(at_send, ["assumed"], "booked before the send")
                self.assertEqual(gw_toolsetter._ts_basis[3010]["origin"], "read", "a key it does not write keeps its basis")

    # ---- plan „Prüfung im Lauf“ 1a: the run basis, taken before the start ----
    def _run_basis_setup(self):
        import time as _time
        saved = (gw_start._run_basis, gw_start._run_seq, gw_state._bulk.last_file,
                 gw_state._status_runtime.program, getattr(current().stat, "paused", None))
        self.addCleanup(lambda: [setattr(gw_start, "_run_basis", saved[0]),
                                 setattr(gw_start, "_run_seq", saved[1]),
                                 setattr(gw_state._bulk, "last_file", saved[2]),
                                 setattr(gw_state._status_runtime, "program", saved[3]),
                                 setattr(current().stat, "paused", saved[4])])
        self._with_program()
        gw_state._bulk.last_file = self.prog
        gw_state._status_runtime.program = program = gateway._status_runtime_mod.LoadedProgram()
        program.update(None, True, _time.monotonic())
        load_program(program, self.prog)
        cmd = self._rcs()
        seen = []

        # every AUTO write's own arguments, with the record it went out under
        # (G7, Codex R464: the record names the line THIS write starts at)
        self.auto_writes = []

        def spy(*a, _orig=cmd.auto, **k):
            rb = gw_start._run_basis
            seen.append((a[0], rb and rb["run_id"], rb and rb["state"]))
            self.auto_writes.append((a, rb))
            if getattr(self, "auto_raises", False):
                raise RuntimeError("the write failed")
            return _orig(*a, **k)
        spy.__name__ = "auto"   # _start_kind reads the name
        cmd.auto = spy
        self.auto_raises = False
        return cmd, seen

    def _idle_auto(self):
        current().stat.task_mode = linuxcnc.MODE_AUTO
        current().stat.interp_state = linuxcnc.INTERP_IDLE
        current().stat.paused = False
        # standing in position: the start's joints are taken (parity-ef E5)
        current().stat.inpos = True
        current().stat.current_vel = 0.0
        current().stat.joints = 3
        current().stat.joint_actual_position = (1.5, -2.0, 30.0) + (0.0,) * 13

    def test_a_run_basis_is_taken_before_the_start_is_written(self):
        # a client never reconstructs a run's start from the first frame it
        # sees — an early G92 / G43.1 may already have run (R113)
        _cmd, seen = self._run_basis_setup()
        for kind, code in (("cycle_start", linuxcnc.AUTO_RUN), ("auto_step", linuxcnc.AUTO_STEP),
                           ("auto_run", linuxcnc.AUTO_RUN)):
            with self.subTest(kind):
                self._idle_auto()
                seq = gw_start._run_seq
                seen.clear()
                r = self._auto_run(line=2)[0] if kind == "auto_run" else self._send({"cmd": kind})
                self.assertTrue(r["ok"], r)
                self.assertEqual(seen, [(code, seq + 1, "sending")], "taken before the write")
                self.assertEqual(gw_start._run_basis["run_id"], seq + 1)
                self.assertEqual(gw_start._run_basis["state"], "sent")
                self.assertEqual(gw_start._run_basis["file"], self.prog)
                self.assertEqual(gw_start._run_basis["source"], gateway.program_source(self.prog))
                status = gw_start._run_basis_status()
                self.assertNotIn("ctx", status, "the parse context stays in the gateway")
                self.assertEqual(status["state"], "sent")
                # nothing published for it: the start is not verified, and says why
                self.assertFalse(status["verified"])
                self.assertTrue(status["why"])
                self.assertIsNone(gw_preview._run_for_pin(self.prog))

    # ---- G7 (Codex R462/R464): the record names the line its AUTO write starts at ----
    def test_the_record_names_the_line_of_the_auto_write_it_went_out_under(self):
        # the ARGUMENTS that reached the binding, against the record that write
        # set to `sent`: a start from 0, a first step from idle (0), a run from
        # line 2 by the dialog's direct path, a run from line 13 as the RFL
        # sequence writes it (_rfl_sequence: AUTO_RUN, start_line)
        _cmd, seen = self._run_basis_setup()
        for kind in ("cycle_start", "auto_step", "auto_run", "rfl_write"):
            with self.subTest(kind):
                self._idle_auto()
                self.auto_writes.clear()
                if kind == "auto_run":
                    r = self._auto_run(line=2)[0]
                elif kind == "rfl_write":
                    asyncio.run(gw_lane._cmd_blocking(gw_link.link(),
                                gw_link.op(linuxcnc.command.auto, linuxcnc.AUTO_RUN, 13), wait=None))
                    r = {"ok": True}
                else:
                    r = self._send({"cmd": kind})
                self.assertTrue(r["ok"], r)
                self.assertEqual(len(self.auto_writes), 1)
                args, rb = self.auto_writes[0]
                self.assertIs(rb, gw_start._run_basis, "the record this write went out under")
                self.assertEqual(rb["state"], "sent")
                want = args[1] if args[0] == linuxcnc.AUTO_RUN else 0
                self.assertEqual(rb["start_line"], want, args)
                self.assertEqual(gw_start._run_basis_status()["start_line"], want, "on the wire")
                self.assertEqual(want, {"cycle_start": 0, "auto_step": 0, "auto_run": 2, "rfl_write": 13}[kind])

    def test_a_step_in_a_paused_run_from_line_keeps_its_line(self):
        # a step or resume in the paused run from line 13 continues THAT run:
        # its record keeps 13 — never a step's 0 (Codex R464)
        _cmd, seen = self._run_basis_setup()
        self._idle_auto()
        asyncio.run(gw_lane._cmd_blocking(gw_link.link(),
                    gw_link.op(linuxcnc.command.auto, linuxcnc.AUTO_RUN, 13), wait=None))
        first = gw_start._run_basis
        self.assertEqual((first["start_line"], first["state"]), (13, "sent"))
        current().stat.interp_state = linuxcnc.INTERP_PAUSED
        current().stat.paused = True
        for kind in ("auto_step", "cycle_resume", "auto_step"):
            with self.subTest(kind):
                self.auto_writes.clear()
                gw_state._shared_status = _payload(paused=True, interp_state=linuxcnc.INTERP_PAUSED)
                self.assertTrue(_run(gateway.handle_command({"cmd": kind}, True))["ok"])
                self.assertEqual(len(self.auto_writes), 1, "the write went out")
                self.assertIs(gw_start._run_basis, first, "the same run")
                self.assertEqual(first["start_line"], 13)
                self.assertEqual(gw_start._run_basis_status()["start_line"], 13)

    def test_an_unverified_start_names_the_written_line_and_a_blind_step_none(self):
        # Codex R464: an unverified record may name the write's known line
        # (admitted to nothing by it); a step whose poll failed may continue a
        # paused run — its line is unknown, never 0. A capture that fails
        # after a poll that saw idle: the step begins at 0.
        import inspect
        _cmd, seen = self._run_basis_setup()
        poll = current().stat.poll
        self.addCleanup(lambda: setattr(current().stat, "poll", poll))

        def failing_poll():
            if inspect.stack()[1].function == "_begin_run_basis":
                raise RuntimeError("status channel gone")
        for name, code, line, fail, want in (
                ("poll failed, run from 13", linuxcnc.AUTO_RUN, 13, "poll", 13),
                ("poll failed, step", linuxcnc.AUTO_STEP, None, "poll", None),
                ("capture failed, step from idle", linuxcnc.AUTO_STEP, None, "capture", 0),
                ("capture failed, run from 5", linuxcnc.AUTO_RUN, 5, "capture", 5)):
            with self.subTest(name):
                self._idle_auto()
                saved_ctx = gw_state._bulk.start_ctx
                try:
                    if fail == "poll":
                        current().stat.poll = failing_poll
                    else:
                        gw_state._bulk.start_ctx = lambda f: 1 / 0
                    a = (code,) if line is None else (code, line)
                    asyncio.run(gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.auto, *a), wait=None))
                finally:
                    current().stat.poll = poll
                    gw_state._bulk.start_ctx = saved_ctx
                rb = gw_start._run_basis
                self.assertFalse(rb["verified"])
                self.assertEqual(rb["state"], "sent")
                self.assertEqual(rb["start_line"], want)

    def test_the_start_line_is_the_write_s_int_argument_or_unknown(self):
        A = linuxcnc
        for args, want in (((A.AUTO_RUN, 0), 0), ((A.AUTO_RUN, 13), 13), ((A.AUTO_STEP,), 0),
                           ((A.AUTO_RUN,), None), ((A.AUTO_RUN, True), None), ((A.AUTO_RUN, False), None),
                           ((A.AUTO_RUN, -1), None), ((A.AUTO_RUN, 2.0), None), ((A.AUTO_RUN, "3"), None),
                           ((A.AUTO_RUN, None), None), ((A.AUTO_RESUME,), None), ((), None)):
            self.assertEqual(gw_lane._auto_start_line(args), want, args)

    def test_a_write_that_fails_is_no_run(self):
        _cmd, seen = self._run_basis_setup()
        self._idle_auto()
        self.auto_raises = True
        seq = gw_start._run_seq
        self._send({"cmd": "cycle_start"})
        self.assertEqual(seen[-1][1:], (seq + 1, "sending"))
        self.assertEqual(gw_start._run_basis["state"], "unsent")
        gw_start._run_basis["verified"] = True
        self.assertIsNone(gw_preview._run_for_pin(self.prog), "an unsent start binds no parse")

    def test_a_start_cancelled_before_its_write_is_no_run(self):
        # an abort preempts the handler while it waits for the source lock:
        # the basis it took must not stay "sending" for good
        _cmd, seen = self._run_basis_setup()
        self._idle_auto()

        saved_lock = gw_lane._source_lock
        self.addCleanup(lambda: setattr(gw_lane, "_source_lock", saved_lock))
        gw_lane._source_lock = None   # a lock of this test's loop

        async def go():
            lock = gw_lane._get_source_lock()
            await lock.acquire()
            try:
                t = asyncio.ensure_future(gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.auto, linuxcnc.AUTO_RUN, 0), wait=None))
                for _ in range(400):
                    await asyncio.sleep(0.005)
                    if gw_start._run_basis is not None and gw_start._run_basis.get("state") == "sending":
                        break
                self.assertEqual(gw_start._run_basis["state"], "sending", "waiting for the lock")
                t.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await t
            finally:
                lock.release()
        gw_start._run_basis = None
        asyncio.run(go())
        self.assertEqual(seen, [], "nothing was written")
        self.assertEqual(gw_start._run_basis["state"], "unsent")

    def test_a_start_whose_capture_fails_names_no_start_and_still_goes_out(self):
        # Codex R116 VP-I67: a poll that failed in the capture returned None
        # and left the last run's verified basis standing for the new start —
        # a later pinned parse bound to run A. Now a new, UNVERIFIED basis;
        # the AUTO command goes out all the same.
        import inspect
        import unittest.mock
        _cmd, seen = self._run_basis_setup()
        self._idle_auto()
        ctx = {"file": self.prog, "g5x_index": 1}
        with unittest.mock.patch.object(gw_state._bulk, "start_ctx", lambda f: dict(ctx)), \
                unittest.mock.patch.object(gw_state._bulk, "run_start_check", lambda *a, **k: (True, None)):
            self.assertTrue(self._send({"cmd": "cycle_start"})["ok"])
        run_a = gw_start._run_basis
        self.assertTrue(run_a["verified"])
        self.assertIs(gw_preview._run_for_pin(self.prog), run_a)
        poll = current().stat.poll
        self.addCleanup(lambda: setattr(current().stat, "poll", poll))

        def failing_poll():
            if inspect.stack()[1].function == "_begin_run_basis":
                raise RuntimeError("status channel gone")
        for name, patch in (
                ("the poll", lambda: setattr(current().stat, "poll", failing_poll)),
                ("a step after it", lambda: setattr(gw_state._bulk, "start_ctx", lambda f: 1 / 0))):
            with self.subTest(name):
                self._idle_auto()
                seen.clear()
                before = gw_start._run_seq
                saved_ctx = gw_state._bulk.start_ctx
                try:
                    patch()
                    r = self._send({"cmd": "cycle_start"})
                finally:
                    current().stat.poll = poll
                    gw_state._bulk.start_ctx = saved_ctx
                self.assertTrue(r["ok"], r)
                self.assertEqual([s[0] for s in seen], [linuxcnc.AUTO_RUN], "the start went out")
                rb = gw_start._run_basis
                self.assertIsNot(rb, run_a)
                self.assertEqual(rb["run_id"], before + 1)
                self.assertEqual(rb["state"], "sent")
                self.assertFalse(rb["verified"])
                self.assertTrue(rb["why"])
                self.assertIsNone(rb["ctx"])
                self.assertIsNone(gw_preview._run_for_pin(self.prog), "no parse binds to run A")
                self.assertNotIn("ctx", gw_start._run_basis_status())

    def test_a_paused_step_and_a_resume_continue_the_run(self):
        _cmd, seen = self._run_basis_setup()
        self._idle_auto()
        self.assertTrue(self._send({"cmd": "cycle_start"})["ok"])
        first = gw_start._run_basis
        current().stat.interp_state = linuxcnc.INTERP_PAUSED
        current().stat.paused = True
        for kind in ("auto_step", "cycle_resume"):
            with self.subTest(kind):
                seen.clear()
                gw_state._shared_status = _payload(paused=True, interp_state=linuxcnc.INTERP_PAUSED)
                self.assertTrue(_run(gateway.handle_command({"cmd": kind}, True))["ok"])
                self.assertEqual(len(seen), 1)
                self.assertIs(gw_start._run_basis, first, "the same run")
                self.assertEqual(first["state"], "sent")

    def test_the_basis_is_taken_on_a_fresh_poll(self):
        # the controller may have started meanwhile (another client): the
        # snapshot says idle, a fresh poll says busy — no new run
        _cmd, _seen = self._run_basis_setup()
        self._idle_auto()
        before = (gw_start._run_basis, gw_start._run_seq)
        poll = current().stat.poll
        self.addCleanup(lambda: setattr(current().stat, "poll", poll))

        def busy():
            current().stat.interp_state = linuxcnc.INTERP_READING
        current().stat.poll = busy
        r = asyncio.run(gw_start._begin_run_basis(0))
        self.assertIsNone(r)
        self.assertEqual((gw_start._run_basis, gw_start._run_seq), before)

    def test_a_verified_start_carries_the_start_context(self):
        import unittest.mock
        from bulk_pipeline import ctx_digest
        self._run_basis_setup()
        self._idle_auto()
        ctx = {"file": self.prog, "g5x_index": 1, "var_patches": {"5221": "1.0"}}
        with unittest.mock.patch.object(gw_state._bulk, "start_ctx", lambda f: dict(ctx)), \
                unittest.mock.patch.object(gw_state._bulk, "run_start_check",
                                           lambda *a, **k: (True, None)):
            self.assertTrue(self._send({"cmd": "cycle_start"})["ok"])
        rb = gw_start._run_basis
        self.assertTrue(rb["verified"])
        self.assertIsNone(rb["why"])
        self.assertEqual(rb["ctx"], ctx)
        self.assertEqual(rb["ctx_digest"], ctx_digest(ctx))
        self.assertEqual(rb["tool_basis_rev"], gw_state._bulk.tool_basis_rev)
        self.assertEqual(gw_start._run_basis_status()["ctx_digest"], ctx_digest(ctx))
        self.assertIs(gw_preview._run_for_pin(self.prog), rb)
        self.assertIsNone(gw_preview._run_for_pin(self.prog + "x"), "another program")
        # no context, no verified start — whatever the comparison said
        with unittest.mock.patch.object(gw_state._bulk, "start_ctx", lambda f: None), \
                unittest.mock.patch.object(gw_state._bulk, "run_start_check",
                                           lambda *a, **k: (True, None)):
            self.assertTrue(self._send({"cmd": "cycle_start"})["ok"])
        self.assertFalse(gw_start._run_basis["verified"])
        self.assertIsNone(gw_preview._run_for_pin(self.prog))

    def test_the_run_basis_on_the_wire_has_the_fixtures_keys(self):
        # scripts/test_fixtures/run_check_wire.json is what the client reads
        # (runBasis.test.ts, checkBasis.test.ts): the gateway's run_basis has
        # exactly its keys, its start too
        import json
        wire = json.loads((Path(__file__).resolve().parent.parent / "scripts" / "test_fixtures"
                           / "run_check_wire.json").read_text())["run_basis"]
        self._run_basis_setup()
        self._idle_auto()
        self.assertTrue(self._send({"cmd": "cycle_start"})["ok"])
        status = gw_start._run_basis_status()
        self.assertEqual(set(status), set(wire))
        self.assertEqual(set(status["start"]), set(wire["start"]))

    def test_the_start_joints_are_this_poll_s(self):
        # parity-ef plan E5 (Codex R122 answer 2): copied right after the
        # poll, before the source read awaits — a poll meanwhile changes
        # nothing; standing, in position, finite, as many as the joints
        self._run_basis_setup()
        self._idle_auto()
        real = gateway.program_source

        def moved_meanwhile(f):
            current().stat.joint_actual_position = (99.0, 99.0, 99.0) + (0.0,) * 13
            return real(f)
        with unittest.mock.patch.object(gateway, "program_source", moved_meanwhile):
            self.assertTrue(self._send({"cmd": "cycle_start"})["ok"])
        self.assertEqual(gw_start._run_basis["start"]["joints"], [1.5, -2.0, 30.0])
        self.assertNotIn("joints_why", gw_start._run_basis["start"])
        from types import SimpleNamespace as NS
        ok = dict(task_mode=linuxcnc.MODE_AUTO, inpos=True, current_vel=0.0, joints=3,
                  joint_actual_position=(1.0, 2.0, 3.0, 0.0))
        self.assertEqual(gw_start._start_joints_now(NS(**ok)), ([1.0, 2.0, 3.0], None))
        for change, why in (({"current_vel": 0.01}, "moving"), ({"inpos": False}, "not in position"),
                            ({"task_mode": linuxcnc.MODE_MDI}, "not in AUTO"),
                            ({"joint_actual_position": (1.0, float("nan"), 3.0)}, "joint values incomplete"),
                            ({"joint_actual_position": (1.0, 2.0)}, "joint values incomplete"),
                            ({"joints": 0}, "joint values incomplete"),
                            ({"current_vel": float("nan")}, "moving")):
            self.assertEqual(gw_start._start_joints_now(NS(**{**ok, **change})), (None, why), change)
        # not standing at the start: the basis names why, never a position
        self._idle_auto()
        current().stat.current_vel = 5.0
        self.assertTrue(self._send({"cmd": "cycle_start"})["ok"])
        self.assertEqual(gw_start._run_basis["start"].get("joints_why"), "moving")
        self.assertNotIn("joints", gw_start._run_basis["start"])

    def test_the_start_snapshot_reads_like_the_status(self):
        # a run's check reads run_basis.start where an idle check reads the
        # live status: the same fields, the same derivation
        from types import SimpleNamespace as NS
        st = NS(tool_in_spindle=13, tool_table=[NS(id=13, zoffset=-48.2, diameter=8.0)],
                tool_offset=(0.0, 0.0, -48.2) + (0.0,) * 6, g5x_index=2,
                g5x_offset=(1.0,) * 9, g92_offset=(0.0,) * 9, rotation_xy=15.0,
                axis_mask=0b101111, actual_position=[0.0] * 3 + [10.0, 0.0, 20.0] + [0.0] * 3)
        snap = gw_start._start_snapshot(st)
        self.assertEqual((snap["tool_number"], snap["tool_diameter"], snap["tool_length"],
                          snap["tool_table_z"]), (13, 8.0, 48.2, -48.2))
        self.assertEqual(snap["rotation_xy"], 15.0)
        self.assertEqual(snap["rotary"], {"A": 10.0, "C": 20.0})
        self.assertEqual(snap["wcs_table"], [r.copy() for r in gw_state._status_runtime.wcs_cache])
        snap["wcs_table"][0]["x"] = 12345.0
        self.assertNotEqual(gw_state._status_runtime.wcs_cache[0].get("x"), 12345.0, "a copy")
        # no table row: the length from the applied offset, as the status does
        st.tool_table = []
        snap = gw_start._start_snapshot(st)
        self.assertEqual((snap["tool_diameter"], snap["tool_length"], snap["tool_table_z"]),
                         (None, 48.2, None))

    def test_the_toolsetter_book_is_an_open_edge_at_the_start(self):
        saved = (gw_state._bulk.published_toolsetter, gw_state._bulk.published_ctx,
                 gw_toolsetter._ts_basis_version)
        self.addCleanup(lambda: [setattr(gw_state._bulk, "published_toolsetter", saved[0]),
                                 setattr(gw_state._bulk, "published_ctx", saved[1]),
                                 setattr(gw_toolsetter, "_ts_basis_version", saved[2])])
        gw_state._bulk.published_toolsetter = {"routine": True}
        gw_state._bulk.published_ctx = {"toolsetter": {"version": 3}}
        gw_toolsetter._ts_basis_version = 3
        self.assertIsNone(gw_toolsetter._ts_open_drift())
        gw_toolsetter._ts_basis_version = 4
        self.assertEqual(gw_toolsetter._ts_open_drift(), "toolsetter")
        gw_state._bulk.published_toolsetter = {"routine": False}
        self.assertIsNone(gw_toolsetter._ts_open_drift(), "a program without the routine")
        # the start's check hears it
        import unittest.mock
        self._run_basis_setup()
        self._idle_auto()
        gw_state._bulk.published_toolsetter = {"routine": True}
        heard = []
        with unittest.mock.patch.object(gw_state._bulk, "run_start_check",
                                        lambda *a, **k: heard.append(k.get("open_drift")) or (True, None)):
            asyncio.run(gw_start._begin_run_basis(0))
        self.assertEqual(heard, ["toolsetter"])

    def test_auto_run_is_bound_to_the_program_it_was_confirmed_on(self):
        self._with_program()
        cmd = self._rcs()
        for over, why in (({"file": self.prog + ".b"}, "another program"),
                          ({"version": 8}, "another text revision"),
                          ({"source": "0" * 64}, "another text"),
                          # the same path, another LOAD (P2b-F1-2): the dialog's
                          # load is not the active one, or the publication is an older load's
                          ({"program_id": "0000.99"}, "another load"),
                          ({"published_program": "0000.98"}, "an older load's publication"),
                          ({"program_id": None}, "no identity"),
                          ({"file": None}, "no identity"),
                          ({"version": None}, "no identity"),
                          ({"source": None}, "no identity")):
            with self.subTest(why=why):
                cmd.calls.clear()
                r, spawned = self._auto_run(**over)
                self.assertFalse(r["ok"], r)
                # a null identity is the payload contract's refusal (package 3a,
                # R363 N2: null is never "missing"); another one the binding's
                self.assertIn("must not be null" if why == "no identity" else "confirm", r["error"])
                self.assertEqual((cmd.args_of("auto"), spawned), (None, []), "nothing started")
        r, _ = self._auto_run()
        self.assertTrue(r["ok"], r)
        self.assertEqual(cmd.args_of("auto")[1], 4)

    def test_auto_run_runs_the_program_it_compared(self):
        """Codex R702 MT-I155: the interpreter loses its file while the text
        is read — what is bound afterwards is still the confirmed program,
        never the nothing that is loaded now (and equals itself)."""
        import unittest.mock
        self._with_program()
        cmd = self._rcs()
        real, reads = gateway.program_source, []

        def read(path):
            reads.append(path)
            if len(reads) == 2:           # the handler's own (the first: the dialog's)
                gw_state._status_runtime.program.request_unload()
            return real(path)
        with unittest.mock.patch.object(gateway, "program_source", read):
            r, spawned = self._auto_run(safe_z=True)
        self.assertEqual(reads[1], self.prog)
        self.assertEqual([k["program"][0] for _a, k in spawned], [self.prog], r)
        self.assertIsNone(cmd.args_of("auto"))

    def test_auto_run_waits_for_a_load_under_way(self):
        # Codex R18 XZ-08: while a load is sent and not observed, the
        # interpreter may already have the other program open — the one the
        # dialog was confirmed on is no longer proven.
        self._with_program()
        cmd = self._rcs()
        r, spawned = self._auto_run(pending_load=self.prog + ".b")
        self.assertEqual(r, {"ok": False, "error": "Program changed — confirm Run from line again"})
        self.assertEqual((self._started(cmd), spawned), ([], []))

    def _record_runtime(self, tmp, loaded):
        """A status runtime with a real load record, `loaded` settled."""
        path = os.path.join(tmp, "loaded_program.json")
        rt = gateway._status_runtime_mod.StatusRuntime(
            get_stat=lambda: None, get_err=lambda: None, reader_get=lambda _k: None,
            get_tool_tbl_path=lambda: None, load_tool_library=lambda: {},
            get_fb_scale=lambda: 1.0, get_instance=lambda: (10, 20), load_record_path=path)
        rt.program_tick(None, True, 0.0)
        load_program(rt.program, loaded, now=0.0)
        rt.program_tick(loaded, True, 0.1)
        return rt, path

    def _cancelled_on_its_way(self, msg, blocking_call, tmp, rt):
        """Run the REAL handler and _cmd_blocking; cancel it (an abort's
        preemption, a disconnect) while `blocking_call` is in NML."""
        import threading
        import unittest.mock
        entered, release = threading.Event(), threading.Event()
        cmd = self._rcs()
        inner = getattr(cmd, blocking_call)

        def blocking(*args):
            inner(*args)
            if blocking_call == "program_open":
                current().stat.file = args[0]    # task opened it
            entered.set()
            release.wait(3)
        setattr(cmd, blocking_call, blocking)

        async def scenario():
            gw_state._shared_status = _payload()
            task = asyncio.ensure_future(gateway.handle_command(msg, True, self.key))
            for _ in range(400):
                if entered.is_set() or task.done():
                    break
                await asyncio.sleep(0.005)
            self.assertTrue(entered.is_set(), f"{blocking_call} never reached")
            self.assertEqual(read_load_record(rt._load_record_path, (10, 20)), "unsettled")
            task.cancel()
            await asyncio.sleep(0)
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        gw_link._cmd_lock = None
        with unittest.mock.patch.object(gw_state, "_status_runtime", rt), \
                unittest.mock.patch.object(gw_files, "get_nc_files_dir", return_value=tmp):
            _run(scenario())
        gw_link._cmd_lock = None
        return cmd

    def test_a_load_cancelled_after_program_open_went_out(self):
        # Codex R18 XZ-08 (cancel_after_program_open_sent_before_status_
        # observation): the handler's cancel path dropped the load window;
        # the next tick saw B with no load context, kept A and wrote A back
        # as settled — a restart restored A while the interpreter had B.
        import tempfile
        import time
        with tempfile.TemporaryDirectory() as tmp:
            a, b = os.path.join(tmp, "A.ngc"), os.path.join(tmp, "B.ngc")
            Path(a).write_text("G0 X10\nM2\n")
            Path(b).write_text("G0 X80\nM2\n")
            rt, path = self._record_runtime(tmp, a)
            current().stat.file = a
            self._cancelled_on_its_way({"cmd": "load_file", "path": b}, "program_open", tmp, rt)
            rt.program_tick(current().stat.file, True, time.monotonic())
            self.assertEqual(rt.program.loaded, b, "observed in its window: the gateway's own load")
            self.assertEqual(read_load_record(path, (10, 20)), (b,))

    def _answer(self, cmd, call, rc):
        """Task answers `call` (and what follows it) with `rc`; everything
        before it is done (RCS_DONE)."""
        inner, seen = getattr(cmd, call), []

        def recorded(*a):
            seen.append(call)
            return inner(*a)
        setattr(cmd, call, recorded)
        cmd.wait_complete = lambda *_a: rc if seen else 1

    def _load_with_rc(self, tmp, rt, path, rc):
        """The REAL load_file handler; task answers the open with `rc` and
        leaves STAT.file where it was (it sets it only on success)."""
        import unittest.mock
        cmd = self._rcs()
        self._answer(cmd, "program_open", rc)
        gw_link._cmd_lock = None
        with unittest.mock.patch.object(gw_state, "_status_runtime", rt), \
                unittest.mock.patch.object(gw_files, "get_nc_files_dir", return_value=tmp):
            r = self._send({"cmd": "load_file", "path": path})
        gw_link._cmd_lock = None
        return r, cmd

    def test_a_refused_reload_of_the_same_path_proves_nothing(self):
        # Codex R19 XZ-08 (rejected_open_same_path): A loaded, a reload of
        # A that task refuses — STAT.file still names A, which used to settle
        # the load: A recorded, restored after a restart, run from line on it.
        import tempfile
        import time
        with tempfile.TemporaryDirectory() as tmp:
            a = os.path.join(tmp, "A.ngc")
            Path(a).write_text("G0 X10\nM2\n")
            rt, path = self._record_runtime(tmp, a)
            current().stat.file = a
            r, cmd = self._load_with_rc(tmp, rt, a, rc=3)       # RCS_ERROR
            self.assertIn(("program_open", (a,), {}), cmd.calls)
            self.assertEqual(r, {"ok": False, "error": "LinuxCNC did not open the program"})
            for dt in (0.1, 6.0):                              # a tick, and after the window
                self.assertIsNone(rt.program_tick(a, True, time.monotonic() + dt))
                self.assertEqual(rt.program.unconfirmed, a)
            self.assertEqual(read_load_record(path, (10, 20)), "unsettled")
            again = gateway._status_runtime_mod.StatusRuntime(
                get_stat=lambda: None, get_err=lambda: None, reader_get=lambda _k: None,
                get_tool_tbl_path=lambda: None, load_tool_library=lambda: {},
                get_fb_scale=lambda: 1.0, get_instance=lambda: (10, 20), load_record_path=path)
            self.assertIsNone(again.program_tick(a, True, 0.0), "a restart restores nothing")
            self.assertEqual(again.program.unconfirmed, a)
            # the operator loads it again and task opens it: settled
            r, _cmd = self._load_with_rc(tmp, rt, a, rc=1)      # RCS_DONE
            self.assertEqual(_load_reply(r), {"ok": True, "path": a})
            self.assertEqual(rt.program_tick(a, True, time.monotonic()), a)
            self.assertIsNone(rt.program.unconfirmed)
            self.assertEqual(read_load_record(path, (10, 20)), (a,))

    def test_a_program_path_past_linuxcnc_s_limit_closes_nothing(self):
        # R367 (the VM-I11 sibling): the binding's program_open sends
        # EMC_TASK_PLAN_CLOSE BEFORE it refuses `len > sizeof(m.file) - 1`
        # = 254 bytes — a longer path closed the loaded program and opened
        # nothing. The gateway refuses it before the record and the open;
        # 254 bytes open.
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            a = os.path.join(tmp, "A.ngc")
            Path(a).write_text("G0 X10\nM2\n")
            rt, path = self._record_runtime(tmp, a)
            current().stat.file = a
            sub = os.path.join(tmp, "d" * 100)          # nested folders make a long path
            os.makedirs(sub)

            def at(n):
                p = os.path.join(sub, "e" * (n - len(sub.encode()) - 1 - 4) + ".ngc")
                Path(p).write_text("G0 X1\nM2\n")
                self.assertEqual(len(p.encode()), n)
                return p
            past = at(255)
            r, cmd = self._load_with_rc(tmp, rt, past, rc=1)
            self.assertEqual(r, {"ok": False, "error": "Path is 255 bytes, LinuxCNC opens 254 — shorten it"})
            self.assertEqual([c for c in cmd.calls if c[0] == "program_open"], [], "no PLAN_CLOSE, no open")
            self.assertEqual(read_load_record(path, (10, 20)), (a,), "A stays the loaded program")
            edge = at(254)
            r, cmd = self._load_with_rc(tmp, rt, edge, rc=1)
            self.assertEqual(_load_reply(r), {"ok": True, "path": edge})
            self.assertIn(("program_open", (edge,), {}), cmd.calls)

    def test_an_open_done_on_a_replaced_link_proves_nothing(self):
        # Fable's check of f4ba0f31 (the VM-I06 class): the open's own
        # status confirms it — but not through a Link replaced during its
        # wait; STAT.file already named A, so nothing else proves this open
        import tempfile
        import time
        import unittest.mock
        from link_fixture import FakeConnection, swap_connection
        with tempfile.TemporaryDirectory() as tmp:
            a = os.path.join(tmp, "A.ngc")
            Path(a).write_text("G0 X10\nM2\n")
            rt, _path = self._record_runtime(tmp, a)
            current().stat.file = a
            cmd = self._rcs()
            stat = current().stat
            inner, swapped = cmd.program_open, []

            def program_open(p):
                inner(p)
                swapped.append(1)
                swap_connection(FakeConnection(stat=stat))      # replaced while the open is waited for
            cmd.program_open = program_open
            gw_link._cmd_lock = None
            with unittest.mock.patch.object(gw_state, "_status_runtime", rt), \
                    unittest.mock.patch.object(gw_files, "get_nc_files_dir", return_value=tmp):
                r = self._send({"cmd": "load_file", "path": a})
            gw_link._cmd_lock = None
            self.assertEqual(_load_reply(r), {"ok": True, "path": a})        # the open went out
            self.assertEqual(swapped, [1])
            rt.program_tick(a, True, time.monotonic() + 0.1)
            self.assertTrue(rt.program.change_pending,
                            "an open answered through a replaced Link settled the reload")
            self.assertIsNone(rt.program_tick(a, True, time.monotonic() + 6.0))   # the window ran out
            self.assertEqual(rt.program.unconfirmed, a)

    def test_an_open_done_on_its_own_link_settles_the_reload(self):
        # the control: the same reload confirmed by its own Link's status
        import tempfile
        import time
        with tempfile.TemporaryDirectory() as tmp:
            a = os.path.join(tmp, "A.ngc")
            Path(a).write_text("G0 X10\nM2\n")
            rt, _path = self._record_runtime(tmp, a)
            current().stat.file = a
            r, _cmd = self._load_with_rc(tmp, rt, a, rc=1)
            self.assertEqual(_load_reply(r), {"ok": True, "path": a})
            rt.program_tick(a, True, time.monotonic() + 0.1)
            self.assertFalse(rt.program.change_pending)
            self.assertEqual(rt.program_tick(a, True, time.monotonic() + 6.0), a)

    def test_a_tick_while_the_reload_is_sent_settles_nothing(self):
        # The status loop ticks while program_open is in NML: STAT.file
        # already named A before the request — no proof of this open.
        import tempfile
        import threading
        import time
        import unittest.mock
        with tempfile.TemporaryDirectory() as tmp:
            a = os.path.join(tmp, "A.ngc")
            Path(a).write_text("G0 X10\nM2\n")
            rt, path = self._record_runtime(tmp, a)
            current().stat.file = a
            cmd = self._rcs()
            self._answer(cmd, "program_open", 3)          # task refuses it
            entered, release = threading.Event(), threading.Event()
            inner = cmd.program_open

            def program_open(p):
                inner(p)
                entered.set()
                release.wait(3)
            cmd.program_open = program_open

            async def scenario():
                gw_state._shared_status = _payload()
                task = asyncio.ensure_future(gateway.handle_command({"cmd": "load_file", "path": a}, True, self.key))
                for _ in range(400):
                    if entered.is_set() or task.done():
                        break
                    await asyncio.sleep(0.005)
                self.assertTrue(entered.is_set())
                rt.program_tick(a, True, time.monotonic())   # the tick in between
                self.assertEqual(read_load_record(path, (10, 20)), "unsettled", "no proof yet")
                release.set()
                return await task
            gw_link._cmd_lock = None
            with unittest.mock.patch.object(gw_state, "_status_runtime", rt), \
                    unittest.mock.patch.object(gw_files, "get_nc_files_dir", return_value=tmp):
                r = _run(scenario())
            gw_link._cmd_lock = None
            self.assertFalse(r["ok"], r)
            self.assertIsNone(rt.program_tick(a, True, time.monotonic()))
            self.assertEqual(rt.program.unconfirmed, a)
            self.assertEqual(read_load_record(path, (10, 20)), "unsettled")

    def test_an_unload_task_refuses_proves_nothing(self):
        import tempfile
        import time
        with tempfile.TemporaryDirectory() as tmp:
            a = os.path.join(tmp, "A.ngc")
            Path(a).write_text("G0 X10\nM2\n")
            rt, path = self._record_runtime(tmp, a)
            current().stat.file = a
            self._answer(self._rcs(), "reset_interpreter", 3)
            import unittest.mock
            gw_link._cmd_lock = None
            with unittest.mock.patch.object(gw_state, "_status_runtime", rt):
                r = self._send({"cmd": "unload_file"})
            gw_link._cmd_lock = None
            self.assertFalse(r["ok"], r)
            self.assertIsNone(rt.program_tick(a, True, time.monotonic()))
            self.assertEqual(rt.program.unconfirmed, a, "A may still be open: named, not loaded")
            self.assertEqual(read_load_record(path, (10, 20)), "unsettled")

    def test_an_unload_cancelled_on_its_way_proves_nothing(self):
        import tempfile
        import time
        with tempfile.TemporaryDirectory() as tmp:
            a = os.path.join(tmp, "A.ngc")
            Path(a).write_text("G0 X10\nM2\n")
            rt, path = self._record_runtime(tmp, a)
            current().stat.file = a
            cmd = self._cancelled_on_its_way({"cmd": "unload_file"}, "abort", tmp, rt)
            self.assertNotIn("reset_interpreter", [n for n, _a, _k in cmd.calls])
            self.assertIsNone(rt.program_tick(a, True, time.monotonic()), "A is no longer proven")
            self.assertEqual(rt.program.unconfirmed, a)
            self.assertEqual(read_load_record(path, (10, 20)), "unsettled")

    def test_auto_run_refuses_a_file_changed_since_its_publication(self):
        # Codex R17 XZ-07 (file_changed_since_publication_before_dispatch):
        # version 7 was parsed from text A; the file became B before the
        # new publication; the dialog, still showing A, confirms version 7.
        # Nothing may be taken over, measured or started — and the stamp is
        # never taken from the file found at arrival.
        self._with_program()
        cmd = self._rcs()
        text_a = gateway.program_source(self.prog)
        Path(self.prog).write_text("T8 M600\nG0 X80 Y90\nG1 X81\nG1 X82\nM2\n")
        vars_ = _ts_section(self)             # the server's section (P2)
        r, spawned = self._auto_run(published=text_a, source=text_a, pre_tool=5, probe_vars=vars_)
        self.assertFalse(r["ok"], r)
        self.assertIn("Program changed", r["error"])
        self.assertEqual((self._mdis(cmd), cmd.args_of("auto"), spawned), ([], None, []),
                         "no values, no measurement, no start")
        # "wait for the preview" must come true: the file edge sees the path
        # and the mtime only, which an edit can keep — the refusal asks for it.
        self.assertEqual(self.reparse_requested, (True, "file"))
        # The text on disk and in the dialog agree, but the published version
        # was parsed from another text (a file changed during the parse):
        # still nothing.
        text_b = gateway.program_source(self.prog)
        r, spawned = self._auto_run(published="f" * 64, source=text_b, pre_tool=5, probe_vars=vars_)
        self.assertFalse(r["ok"], r)
        self.assertEqual((self._mdis(cmd), spawned), ([], []))
        # The new publication of B, confirmed on B: a new binding, to B.
        text_b = gateway.program_source(self.prog)
        r, spawned = self._auto_run(published=text_b, published_version=8, version=8, source=text_b,
                                    pre_tool=5, probe_vars=vars_)
        self.assertTrue(r["ok"], r)
        self.assertEqual(spawned[0][1]["program"], (self.prog, text_b))

    def test_auto_run_pre_tool_carries_the_toolsetter_values_and_sets_them_first(self):
        self._with_program()
        cmd = self._rcs()
        r, spawned = self._auto_run(pre_tool=5)
        self.assertFalse(r["ok"], r)
        self.assertIn("Toolsetter", r["error"])
        self.assertEqual((self._mdis(cmd), spawned), ([], []), "no values, no measurement")
        vals = _ts_section(self)              # the server's section — the dialog sends exactly it (P2)
        r, spawned = self._auto_run(pre_tool=5, probe_vars=vals)
        self.assertTrue(r["ok"], r)
        sent = " ".join(self._mdis(cmd))
        for word in ("#3100=150.000000", "#3102=-300.000000", "#3116=0.000000"):
            self.assertIn(word, sent)
        self.assertEqual(len(self._mdis(cmd)), 2, "23 keys and the flag: two chunks")
        self.assertEqual(len(spawned), 1, "then the measuring sequence")
        self.assertEqual(spawned[0][1]["program"], (self.prog, gateway.program_source(self.prog)),
                         "bound to the program's text")
        cmd = self._rcs(rc=3)
        r, spawned = self._auto_run(pre_tool=5, probe_vars=vals)
        self.assertFalse(r["ok"], r)
        self.assertIn("not taken over", r["error"])
        self.assertEqual(spawned, [])

    def test_auto_run_measures_no_tool_with_a_rotary_off_zero(self):
        """Refused before the start question and before a value; a run that
        measures nothing first is not asked (its M600 asks for itself)."""
        self._with_program()
        vals = _ts_section(self)
        st = gw_link.link().stat
        st.axis_mask, st.actual_position = 0b101111, (0, 0, 0, 10.0, 0, 0, 0, 0, 0)
        cmd = self._rcs()
        r, spawned = self._auto_run(pre_tool=5, probe_vars=vals)
        self.assertEqual((r["ok"], r.get("error")), (False, gw_state._controller_gate_refusal("toolMeasure", True)), r)
        self.assertIn("Rotary axes to 0", r["error"])
        self.assertEqual((self._mdis(cmd), spawned), ([], []))
        r, spawned = self._auto_run(safe_z=True)
        self.assertEqual((r["ok"], len(spawned)), (True, 1), r)

    def test_a_sequence_cancelled_before_its_first_step_leaves_no_latch(self):
        # Codex R17 XZ-10: the REAL sequence task, aborted in the tick the
        # handler replied in — before it ran a step, so its body's finally
        # never runs. The latch must follow the task's end, the end must be
        # reported, and loading must work again.
        import time as _time, unittest.mock
        self._with_program()
        self._rcs()
        gw_state._status_runtime.program = program = gateway._status_runtime_mod.LoadedProgram()
        program.update(None, True, _time.monotonic())
        load_program(program, self.prog)
        gw_state._shared_status = _payload()

        async def scenario():
            r = await gateway.handle_command(
                {"cmd": "auto_run", "line": 4, "file": self.prog, "version": 7, "safe_z": True,
                 "source": gateway.program_source(self.prog), "program_id": gw_start._active_program_id()}, True)
            gateway._preempt_inflight(by="abort", from_client=2)   # no await in between
            for _ in range(20):
                await asyncio.sleep(0)
            # The run's start claim ends when the poller sees the controller
            # through with it (_release_start_claims); no poller runs here.
            gw_start._source_claims.clear()
            with unittest.mock.patch.object(gw_files, "get_nc_files_dir", return_value=str(Path(self.prog).parent)):
                load = await gateway.handle_command({"cmd": "load_file", "path": self.prog}, True, self.key)
            return r, load
        with unittest.mock.patch.object(gw_state._bulk, "preview_version", 7), \
                unittest.mock.patch.object(gw_state._bulk, "published_source", gateway.program_source(self.prog)), \
                unittest.mock.patch.object(gw_state._bulk, "published_program", gw_start._active_program_id()):
            r, load = _run(scenario())
        self.assertTrue(r["ok"], r)
        self.assertEqual((gw_start._rfl_status or {}).get("phase"), "aborted", "the end is reported")
        self.assertTrue(load["ok"], load)

    def test_no_program_is_loaded_while_a_run_from_line_sequence_runs(self):
        import unittest.mock
        self._with_program()
        current().stat.task_mode = linuxcnc.MODE_AUTO
        current().stat.interp_state = linuxcnc.INTERP_IDLE
        running = SimpleNamespace(done=lambda: False)   # a sequence task still running
        for slot, says in (("_rfl_task", "starting"), ("_rfl_flag_task", "ending")):
            with self.subTest(slot=slot), unittest.mock.patch.object(link_fixture.home(slot), slot, running), \
                    unittest.mock.patch.object(gw_files, "get_nc_files_dir", return_value=str(Path(self.prog).parent)):
                for msg in ({"cmd": "load_file", "path": self.prog}, {"cmd": "unload_file"}):
                    r = self._send(msg)
                    self.assertFalse(r["ok"], r)
                    self.assertIn(f"Run from line is {says}", r["error"])
        self.assertIsNone(self.cmd.args_of("program_open"))

    def test_a_change_whose_old_proof_cannot_be_withdrawn_is_refused(self):
        # Codex R17 XZ-08: the load record must stop proving the old program
        # BEFORE the interpreter changes — if it cannot, nothing changes.
        import unittest.mock
        self._with_program()
        current().stat.task_mode = linuxcnc.MODE_AUTO
        current().stat.interp_state = linuxcnc.INTERP_IDLE
        with unittest.mock.patch.object(gw_state._status_runtime, "withdraw_load_proof", return_value=False), \
                unittest.mock.patch.object(gw_files, "get_nc_files_dir", return_value=str(Path(self.prog).parent)):
            for msg in ({"cmd": "load_file", "path": self.prog}, {"cmd": "unload_file"}):
                r = self._send(msg)
                self.assertFalse(r["ok"], r)
                self.assertIn("Load record", r["error"])
        self.assertEqual([self.cmd.args_of(n) for n in ("program_open", "abort", "reset_interpreter")],
                         [None, None, None])

    def test_load_file_is_the_load_context_unload_clears_it(self):
        # R15 B2: only the gateway's own load makes a file the loaded
        # program; a flip without it (a sub left after an MDI error) never.
        import tempfile, time as _time, unittest.mock
        with tempfile.TemporaryDirectory() as nc:
            prog = Path(nc) / "part.ngc"; prog.write_text("G0 X1\nM2\n")
            sub = Path(nc) / "sub.ngc"; sub.write_text("o<sub> sub\no<sub> endsub\nM2\n")
            current().stat.task_mode = linuxcnc.MODE_AUTO
            current().stat.interp_state = linuxcnc.INTERP_IDLE
            program = gw_state._status_runtime.program = gateway._status_runtime_mod.LoadedProgram()
            program.update(None, True, _time.monotonic())          # first sight: nothing open
            with unittest.mock.patch.object(gw_files, "get_nc_files_dir", return_value=nc):
                r = self._send({"cmd": "load_file", "path": str(prog)})
            self.assertTrue(r["ok"], r)
            self.assertEqual(self.cmd.args_of("program_open"), (str(prog),))
            program.update(str(sub), True, _time.monotonic())
            self.assertIsNone(program.loaded, "a flip is not a load")
            program.update(str(prog), True, _time.monotonic())
            self.assertEqual(program.loaded, str(prog), "the requested file, when task shows it")
            r = self._send({"cmd": "unload_file"})
            self.assertTrue(r["ok"], r)
            program.update(str(prog), True, _time.monotonic())
            self.assertIsNone(program.loaded, "unloaded, though STAT.file may still name it")

    def test_mdi_reaches_cmd_mdi_with_text(self):
        r = self._send({"cmd": "mdi", "text": "G0 X1"})
        self.assertTrue(r["ok"])
        self.assertEqual(self.cmd.args_of("mdi"), ("G0 X1",))

    def test_home_reaches_cmd_home_with_joint(self):
        # per AXIS since package 3a (F-HOME.S2b): the gateway names the joint
        rows = [{"letter": L, "joint": j, "reason": None} for j, L in enumerate("XYZ")]
        with unittest.mock.patch.object(gw_facts, "_axis_joint_map", lambda: {"axes": rows, "reason": None}), \
                unittest.mock.patch.object(gateway, "_home_sequences", lambda hal=None: [1, 1, 0]):
            r = self._send({"cmd": "home", "axis": 2})
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.cmd.args_of("home"), (2,))

    def test_mode_switched_before_motion(self):
        # set_mode runs first: CMD.mode(MODE_MANUAL) is recorded before CMD.jog.
        self._send({"cmd": "jog_cont", "axis": 0, "vel": 1.0})
        names = [n for n, _a, _k in self.cmd.calls]
        self.assertIn("mode", names)
        self.assertIn("jog", names)
        self.assertLess(names.index("mode"), names.index("jog"))


class TestAnOldClientsStartWithTheQuestionInPlace(unittest.TestCase):
    """Deviation #2 (coordinator 2026-11-26): this module takes the start
    question's hooks out (setUpModule, start_ask_fixture) — its tests are
    not about the question. Here they are put BACK, so the module cannot be
    green for the wrong reason: an OLD client's raw start (no `attempt`, no
    `check`) on this fake controller, which publishes nothing for its
    program, meets the ONE rule (not verified: "no publication of this
    program") and gets the reload words — with nothing written: no mode
    switch, no flag clear, no MDI, no AUTO."""

    def setUp(self):
        _START_QUESTION_NEUTRAL.stop()
        self.addCleanup(_START_QUESTION_NEUTRAL.start)
        TestHandlerExecution.setUp(self)
        TestHandlerExecution._with_program(self)
        import time as _time
        saved = gw_state._status_runtime.program
        self.addCleanup(lambda: setattr(gw_state._status_runtime, "program", saved))
        gw_state._status_runtime.program = program = gateway._status_runtime_mod.LoadedProgram()
        program.update(None, True, _time.monotonic())
        load_program(program, self.prog)

    def test_a_raw_start_gets_the_reload_words_and_writes_nothing(self):
        import start_ask
        for name, msg in (("cycle_start", {"cmd": "cycle_start"}), ("auto_step", {"cmd": "auto_step"})):
            with self.subTest(start=name):
                cmd = TestHandlerExecution._rcs(self)
                gw_start._skip_flag_unknown = True     # a start would clear it first: nothing may
                r = TestHandlerExecution._send(self, msg)
                self.assertEqual(r, {"ok": False, "error": start_ask.OLD_CLIENT_ERROR})
                self.assertEqual([c for c in cmd.calls if c[0] in ("mode", "mdi", "auto")], [],
                                 "nothing written")
                self.assertTrue(gw_start._skip_flag_unknown, "the flag clear did not run")


class TestPayloadValidation(unittest.TestCase):
    """Bad numeric payloads return a bounded {ok:false} via the dispatch, rather
    than crashing the socket or (the #27 bug) silently flowing a non-finite
    value into the machine. Runs on a ready machine so the policy passes and the
    handler reaches its casts; rejection happens before any CMD.* call."""

    def setUp(self):
        # Some handlers call STAT.poll() directly (e.g. reject_if_auto_running),
        # not the None-safe safe_get — give them a fake stat with a no-op poll().
        connect_fake(self)

    def _send(self, msg):
        gw_state._shared_status = _payload()   # ready -> passes policy
        return _run(gateway.handle_command(msg, True))

    def _assert_validation_rejection(self, r, contains):
        # Guard against passing for the wrong reason: the reply must come from a
        # validation layer, not an incidental AttributeError/crash, AND carry
        # the specific reason.
        #
        # TWO layers can legitimately produce it, and which one fires depends on
        # the field (#27): COMMAND_SCHEMA bounds run first and return a message
        # prefixed with the command name; a field with no schema entry falls
        # through to the handler's finite_int/finite_float, whose raise is
        # formatted by the recv-loop catch as "ValueError: …".
        self.assertFalse(r["ok"])
        err = r["error"].lower()
        cmd_prefixed = err.startswith(("jog_", "add_tool", "save_tool", "set_", "home", "mdi"))
        self.assertTrue(
            "valueerror" in err or cmd_prefixed,
            f"not a validation rejection: {r['error']!r}")
        self.assertIn(contains, err, f"wrong reason: {r['error']!r}")

    def test_jog_garbage_axis_rejected(self):
        r = self._send({"cmd": "jog_cont", "axis": "x", "vel": 1.0})
        self._assert_validation_rejection(r, "must be a number")

    def test_jog_negative_axis_rejected(self):
        r = self._send({"cmd": "jog_cont", "axis": -1, "vel": 1.0})
        self._assert_validation_rejection(r, "minimum")

    def test_jog_non_finite_velocity_rejected(self):
        # The motion-value guard: Infinity must not reach CMD.jog.
        r = self._send({"cmd": "jog_cont", "axis": 0, "vel": float("inf")})
        self._assert_validation_rejection(r, "finite")
        # a string is never a number (package 3a N3), "Infinity" neither
        r = self._send({"cmd": "jog_cont", "axis": 0, "vel": "Infinity"})
        self._assert_validation_rejection(r, "must be a number")

    def test_add_tool_garbage_number_rejected(self):
        r = self._send({"cmd": "add_tool", "tool_number": "abc"})
        self._assert_validation_rejection(r, "must be a number")

    def test_add_tool_negative_number_rejected(self):
        r = self._send({"cmd": "add_tool", "tool_number": -5})
        self._assert_validation_rejection(r, "minimum")


class TestToolPersistenceLock(unittest.TestCase):
    """#24: the REST tool-import path persists tool.tbl + tool_library.json under
    _cmd_lock (serialized with the WS tool handlers, which hold it via
    handle_command) and off the event loop — closing the prior race + unlocked
    NML reload."""

    def test_import_persist_holds_cmd_lock_for_both_writes(self):
        seen = {}
        orig_w, orig_s = gateway.write_tool_table, gw_tools.save_tool_library
        # Spy: record whether _cmd_lock is held at the moment each file is written.
        # (the writer answers the bytes it wrote — the write job's input)
        gateway.write_tool_table = lambda p, t: (seen.__setitem__("table", gw_link._cmd_lock.locked()), b"")[1]
        gw_tools.save_tool_library = lambda lib, **k: seen.__setitem__("lib", gw_link._cmd_lock.locked())
        connect_fake(self)
        current().stat.interp_state = linuxcnc.INTERP_IDLE
        from writer_fixture import armed_writer   # the import's writer (button gates BG-14)
        key = armed_writer(self)
        try:
            _run(gateway._persist_imported_tools("/tmp/ignored.tbl", [], {}, key, owner=gw_tools._tool_owner()))
        finally:
            gateway.write_tool_table, gw_tools.save_tool_library = orig_w, orig_s
        self.assertTrue(seen.get("table"), "_cmd_lock not held during tool-table write")
        self.assertTrue(seen.get("lib"), "_cmd_lock not held during tool-library write")


class _FakeUpload:
    """Minimal stand-in for Starlette UploadFile: async chunked read."""
    def __init__(self, data: bytes):
        import io
        self._buf = io.BytesIO(data)

    async def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)


class TestFusionDecode(unittest.TestCase):
    """B2: the off-loop Fusion blob decode (machine_unit passed in, no NML)."""

    def test_parses_minimal_library(self):
        lib = ('{"data":[{"type":"flat end mill","unit":"millimeters",'
               '"post-process":{"number":3},"geometry":{"DC":6.0},'
               '"description":"6mm endmill"}]}')
        parsed, skipped = fusion_import.decode_fusion_blob(lib.encode(), "mm")
        self.assertEqual(parsed[0]["T"], 3)
        self.assertEqual(parsed[0]["D"], 6.0)
        self.assertEqual(parsed[0]["type"], "endmill")

    def test_unit_conversion_uses_passed_machine_unit(self):
        # inch tool on an mm machine → DC scaled ×25.4 (no get_ini_config call)
        lib = ('{"data":[{"type":"drill","unit":"inches",'
               '"post-process":{"number":1},"geometry":{"DC":1.0}}]}')
        parsed, _ = fusion_import.decode_fusion_blob(lib.encode(), "mm")
        self.assertAlmostEqual(parsed[0]["D"], 25.4, places=3)

    def test_bad_json_raises_valueerror(self):
        with self.assertRaises(ValueError):
            fusion_import.decode_fusion_blob(b"{ not json", "mm")

    def test_missing_data_array_raises_valueerror(self):
        with self.assertRaises(ValueError):
            fusion_import.decode_fusion_blob(b'{"nope":1}', "mm")


class TestStreamUpload(unittest.TestCase):
    """B1: bounded, atomic, off-loop streaming upload (#35)."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _parts(self):
        import os
        return [n for n in os.listdir(self.tmp) if n.endswith(".part")]

    def test_writes_atomically(self):
        import os
        dest = os.path.join(self.tmp, "prog.ngc")
        data = b"G1 X1\n" * 5000
        n = _run(gw_files._atomic_stream_upload(_FakeUpload(data), dest, 10 << 20, chunk_size=1024))
        self.assertEqual(n, len(data))
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), data)
        self.assertEqual(self._parts(), [], "left a .part temp behind")

    def test_rejects_oversized_no_partial_file(self):
        import os
        from fastapi import HTTPException
        dest = os.path.join(self.tmp, "big.ngc")
        with self.assertRaises(HTTPException) as cm:
            _run(gw_files._atomic_stream_upload(_FakeUpload(b"x" * 5000), dest, 1000, chunk_size=256))
        self.assertEqual(cm.exception.status_code, 413)
        self.assertFalse(os.path.exists(dest), "published a partial/oversized file")
        self.assertEqual(self._parts(), [], "left a .part temp behind after rejection")

    def test_cancel_midstream_leaves_no_dest_or_temp(self):
        # Review finding #3: a client disconnect cancels the upload coroutine. The
        # atomic-replace runs only on full success (not reached here), and the temp
        # is unlinked in the finally — so a cancelled upload must leave neither a
        # dest file nor a stray .part temp.
        import os
        import asyncio
        dest = os.path.join(self.tmp, "cancelled.ngc")

        class _SlowUpload:
            def __init__(self):
                self._reads = 0

            async def read(self, n: int = -1) -> bytes:
                self._reads += 1
                if self._reads <= 2:
                    return b"G1 X1\n" * 100   # write a couple of real chunks first
                await asyncio.sleep(10)        # then hang, giving a window to cancel
                return b""

        async def _drive():
            task = asyncio.ensure_future(
                gw_files._atomic_stream_upload(_SlowUpload(), dest, 10 << 20, chunk_size=512)
            )
            await asyncio.sleep(0.05)          # let the first chunks land, then hang
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        _run(_drive())
        self.assertFalse(os.path.exists(dest), "published a dest file on cancel")
        self.assertEqual(self._parts(), [], "left a .part temp behind on cancel")

    def test_cancel_during_write_runs_close_after_the_write(self):
        # Review #5: cancel while a disk WRITE is in flight and prove close/unlink
        # happen only AFTER the write completes (the single-thread io executor
        # serializes them) — not the earlier test's cancel-during-read.
        import os
        import asyncio
        import threading
        dest = os.path.join(self.tmp, "midwrite.ngc")
        holder = {}
        orig_opener = gw_files._upload_file_opener

        class _BlockingFile:
            def __init__(self, fd):
                self._fd = fd
                self.ops = []
                self.write_started = threading.Event()
                self.write_release = threading.Event()

            def write(self, data):
                self.ops.append("write_start")
                self.write_started.set()
                self.write_release.wait(timeout=5)  # block until the test releases it
                self.ops.append("write_end")
                return len(data)

            def flush(self):
                self.ops.append("flush")

            def fileno(self):
                return self._fd

            def close(self):
                self.ops.append("close")
                try:
                    os.close(self._fd)
                except OSError:
                    pass

        def _opener(fd, mode):
            holder["f"] = _BlockingFile(fd)
            return holder["f"]

        class _OneChunk:
            def __init__(self):
                self._n = 0

            async def read(self, n=-1):
                self._n += 1
                return (b"x" * 256) if self._n == 1 else b""

        async def _drive():
            task = asyncio.ensure_future(
                gw_files._atomic_stream_upload(_OneChunk(), dest, 10 << 20, chunk_size=256))
            while "f" not in holder:
                await asyncio.sleep(0.005)
            bf = holder["f"]
            await asyncio.to_thread(bf.write_started.wait, 5)  # write is now in flight
            task.cancel()
            await asyncio.sleep(0.05)                          # let cancel queue the close
            self.assertNotIn("close", bf.ops, "close ran while the write was still in flight")
            bf.write_release.set()                            # let the write finish
            try:
                await task
            except asyncio.CancelledError:
                pass
            return bf.ops

        try:
            gw_files._upload_file_opener = _opener
            ops = _run(_drive())
        finally:
            gw_files._upload_file_opener = orig_opener
        self.assertIn("write_end", ops)
        self.assertIn("close", ops)
        self.assertLess(ops.index("write_end"), ops.index("close"),
                        "close must run only after the in-flight write completes")
        self.assertFalse(os.path.exists(dest), "published a dest file on mid-write cancel")
        self.assertEqual(self._parts(), [], "left a .part temp behind on mid-write cancel")


class TestTerminateParseProc(unittest.TestCase):
    """Review #1: shutdown must terminate an in-flight parse child, bounded, with a
    SIGKILL fallback if it ignores SIGTERM — and no-op a child that already exited."""

    def test_terminates_a_live_child(self):
        class _Proc:
            def __init__(self):
                self.terminated = False
                self.killed = False
                self.returncode = None

            def poll(self):
                return None if not self.terminated else self.returncode

            def terminate(self):
                self.terminated = True
                self.returncode = -15

            def kill(self):
                self.killed = True

            def wait(self):
                return self.returncode

        p = _Proc()
        _run(bulk_pipeline.terminate_parse_proc(p))
        self.assertTrue(p.terminated)
        self.assertFalse(p.killed)  # exited on SIGTERM → no kill needed

    def test_noop_for_already_exited_child(self):
        class _Dead:
            returncode = 0

            def poll(self):
                return 0

            def terminate(self):
                raise AssertionError("must not signal an already-exited child")

            def kill(self):
                raise AssertionError("must not kill an already-exited child")

            def wait(self):
                return 0

        _run(bulk_pipeline.terminate_parse_proc(_Dead()))  # no exception == clean no-op

    def test_kills_a_child_that_ignores_sigterm(self):
        import threading
        class _Stubborn:
            def __init__(self):
                self.killed = False
                self.returncode = None
                self._released = threading.Event()

            def poll(self):
                return None  # alive until killed

            def terminate(self):
                pass  # ignores SIGTERM → forces the wait_for timeout

            def kill(self):
                self.killed = True
                self.returncode = -9
                self._released.set()  # unblock the hung wait()

            def wait(self):
                self._released.wait(timeout=5)  # blocks until kill() (5 s safety)
                return self.returncode

        p = _Stubborn()
        _run(bulk_pipeline.terminate_parse_proc(p))
        self.assertTrue(p.killed)

    def test_shutdown_reaps_child_after_owner_cancel(self):
        # Review #2: lifespan must capture the parse handle BEFORE cancelling
        # background tasks. Cancelling the owner runs its finally (which clears the
        # global) while the subprocess keeps running — so reading the global in
        # step 6 would see None and orphan the child. This models the fixed order
        # (capture → cancel owner → terminate captured) with a REAL subprocess and
        # proves the child is actually reaped.
        import subprocess
        import sys
        import asyncio

        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        gw_state._bulk.gcode_parse_proc = proc
        try:
            async def _owner():
                try:
                    await asyncio.sleep(30)          # mimic awaiting the parse worker
                finally:
                    gw_state._bulk.gcode_parse_proc = None  # _refresh's finally clears it

            async def _drive():
                task = gw_state.register_bg_task(asyncio.ensure_future(_owner()))
                await asyncio.sleep(0.02)             # let the owner reach its await
                captured = gw_state._bulk.gcode_parse_proc  # <-- capture BEFORE cancel (the fix)
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                self.assertIsNone(gw_state._bulk.gcode_parse_proc)  # owner cleared the global
                await bulk_pipeline.terminate_parse_proc(captured)  # captured handle still reaps it

            _run(_drive())
            self.assertIsNotNone(proc.poll(), "orphaned parse child was not reaped on shutdown")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            gw_state._bg_tasks.clear()
            gw_state._bulk.gcode_parse_proc = None


# The start question (start message, Codex R502–R504) is not this module's
# subject: its starts are an old client's on a fake controller without a
# publication of the program — start_ask_fixture.neutral() lets the ONE rule
# say "go" (the question's own guards: test_start_ask*.py).
import start_ask_fixture as _start_ask_fixture  # noqa: E402

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest

_START_QUESTION_NEUTRAL = _start_ask_fixture.neutral()


def setUpModule():  # noqa: N802 - unittest's module hook
    _START_QUESTION_NEUTRAL.start()


def tearDownModule():  # noqa: N802 - unittest's module hook
    _START_QUESTION_NEUTRAL.stop()



if __name__ == "__main__":
    unittest.main()


class TestPayloadBoundsReachCmd(unittest.TestCase):
    """#27 end to end: an out-of-range payload must be refused at the dispatch
    boundary and NEVER reach CMD.*, and a clamped continuous input must reach it
    at the machine's declared ceiling rather than the operator's number.

    Runs the real handler bodies under the fake linuxcnc, with MachineLimits
    forced so the assertions do not depend on whatever INI the dev box has."""

    LIMITS = gateway.MachineLimits(
        n_axes=5, n_joints=5, max_jog_velocity=50.0, max_spindle_speed=3000.0,
        max_feed_override=1.5, min_spindle_override=0.5, max_spindle_override=1.2,
        max_linear_velocity=100.0, declared_vars=frozenset({3014, 3100}),
    )

    def setUp(self):
        self.cmd = _RecordingCmd()
        connect_fake(self, cmd=self.cmd)
        # The current read agrees with _payload() (Codex R216 re-check); the
        # task mode stays UNREAD as before — set_mode then sends every switch
        # and cannot verify it, which the tests below count on.
        controller_reads(current().stat, task_mode=None)
        self._saved_limits = gw_facts._session.machine_limits
        gw_facts._session.machine_limits = self.LIMITS

    def tearDown(self):
        gw_facts._session.machine_limits = self._saved_limits

    def _send(self, msg):
        gw_state._shared_status = _payload()   # ready -> passes policy
        return _run(gateway.handle_command(msg, True))

    def _refused(self, msg, *never_called):
        r = self._send(msg)
        self.assertFalse(r["ok"], f"{msg['cmd']} should have been refused: {r}")
        for name in never_called:
            self.assertIsNone(self.cmd.args_of(name),
                              f"{msg['cmd']} reached CMD.{name} despite refusal")
        return r["error"]

    def test_infinite_wcs_word_never_reaches_the_mdi(self):
        err = self._refused({"cmd": "set_wcs", "target": "G54", "x": float("inf")}, "mdi")
        self.assertIn("finite", err.lower())

    def test_out_of_range_joint_never_reaches_cmd_home(self):
        self._refused({"cmd": "home", "joint": 99}, "home")

    def test_out_of_range_axis_never_reaches_cmd_jog(self):
        self._refused({"cmd": "jog_cont", "axis": 7, "vel": 1.0}, "jog")

    def test_oversized_jog_multi_list_never_reaches_cmd_jog(self):
        self._refused({"cmd": "jog_cont_multi",
                       "axes": [{"axis": 0, "vel": 1.0}] * 10_000}, "jog")

    def test_overlong_mdi_never_reaches_cmd_mdi(self):
        err = self._refused({"cmd": "mdi", "text": "G1 X1 " * 60}, "mdi")
        self.assertIn("linuxcnc takes 254", err.lower())   # refused, never cut (R366 VM-I11, 254 since R367)

    def test_negative_spindle_speed_reaches_cmd_clamped_to_zero(self):
        r = self._send({"cmd": "spindle_forward", "speed": -5000})
        self.assertTrue(r["ok"])
        args = self.cmd.args_of("spindle")
        self.assertIsNotNone(args, "CMD.spindle was never called")
        self.assertGreaterEqual(args[-1], 0, "negative RPM reached CMD.spindle")

    def test_feed_override_clamped_to_the_ini_ceiling(self):
        # The handler used to hardcode 2.0; this machine declares 1.5.
        r = self._send({"cmd": "set_feed_override", "scale": 2.0})
        self.assertTrue(r["ok"])
        self.assertAlmostEqual(r["scale"], 1.5)
        self.assertAlmostEqual(self.cmd.args_of("feedrate")[0], 1.5)

    def test_conforming_command_still_reaches_cmd_unchanged(self):
        # The bounds pass must not disturb a valid payload.
        r = self._send({"cmd": "set_feed_override", "scale": 1.2})
        self.assertTrue(r["ok"])
        self.assertAlmostEqual(self.cmd.args_of("feedrate")[0], 1.2)


class TestFusionWorkerSubprocess(unittest.TestCase):
    """The harness proved in-thread decode trips the watchdog at the cap — large
    imports now run in a real subprocess (own GIL). Round-trip a blob through it."""

    def test_worker_roundtrip(self):
        lib = ('{"data":[{"type":"flat end mill","unit":"millimeters",'
               '"post-process":{"number":3},"geometry":{"DC":6.0},'
               '"description":"6mm endmill"}]}').encode()
        parsed, skipped = gw_state._bulk._run_tool_import_worker_blocking(lib, "mm", timeout=30.0)
        self.assertEqual(parsed[0]["T"], 3)
        self.assertEqual(parsed[0]["D"], 6.0)
        self.assertEqual(skipped, [])

    def test_worker_invalid_library_maps_to_valueerror(self):
        with self.assertRaises(ValueError):
            gw_state._bulk._run_tool_import_worker_blocking(b'{"nope":1}', "mm", timeout=30.0)


class TestGoToZeroAndJogStopDispatch(unittest.TestCase):
    """2026-09-04: the → Zero handler through the REAL payload shape, and the
    jog-stop / mode-switch holes that made it 'sometimes work'."""

    def setUp(self):
        connect_fake(self)
        # XYZAC (wire indices 0..4): these tests jog A, index 3 — the fake's
        # default XYZ made them pass only after an earlier test had widened
        # it (Codex R63: five failed when the class ran alone)
        current().stat.axis_mask = 0b101111
        # The interpreter idle: every mode switch is admitted at its write
        # only onto a KNOWN idle interpreter; a jog reads power and homing
        # now (button gates package E).
        current().stat.interp_state, current().stat.paused = linuxcnc.INTERP_IDLE, False
        current().stat.estop, current().stat.enabled = False, True
        current().stat.joints, current().stat.homed = 5, (1,) * 5 + (0,) * 4
        # no homing runs (R219 BG-35), every joint and axis inside its window,
        # motion in teleop (a jog reads all of it now, admission stage 2)
        window = {"min_position_limit": -1e6, "max_position_limit": 1e6}
        current().stat.joint = tuple({"homing": 0, **window} for _ in range(9))
        current().stat.axis = (window,) * 9
        current().stat.joint_position = current().stat.joint_actual_position = (0.0,) * 16
        current().stat.position = (0.0,) * 9
        current().stat.motion_mode = linuxcnc.TRAJ_MODE_TELEOP
        # standing (the binding always reads it): SL returns to teleop only
        # on a confirmed standstill (plan v2 §2.6)
        current().stat.inpos, current().stat.current_vel = True, 0.0
        # the payload bounds are cached per session (get_machine_limits): a
        # previous test's XYZ counts would refuse axis 3/4 ("above maximum 2")
        self._limits = gw_facts._session.machine_limits
        gw_facts._session.machine_limits = None
        self.addCleanup(lambda: setattr(gw_facts._session, "machine_limits", self._limits))
        self.cmd = _RemapCmd(self)
        use(self, cmd=self.cmd)
        self._switchable = gw_facts._kins_is_switchable
        self._capable = gw_facts._twp_capable
        self._reader_get = gw_state._reader_get
        self._reader_is_stale = gw_state._reader_is_stale
        self._identity_first = gw_facts._identity_first
        self._kins_cmd_cache = gw_facts._session.kins_mode_commands
        self._prov = dict(gw_facts._session.prov)
        gw_facts._session.prov.clear()
        self._skip_flag = gw_start._skip_flag_unknown
        gw_start._skip_flag_unknown = False   # these starts are about the mode, not the flag
        # A fresh, empty reader by default (the eoffset pin read off): a stale
        # one refuses every eoffset-guarded handler (button gates BG-12).
        self._reader()
        # F-G5X step 1: these are the dbd14cab touch-off's own guards — the
        # explicit `interim` delivery keeps exactly that admission (Q511-1);
        # the coordinate admission has its guards in test_coord_gateway
        coord_fixture.interim(self)
        coord_fixture.without_records(self)

    def tearDown(self):
        gw_start._skip_flag_unknown = self._skip_flag
        gw_facts._kins_is_switchable = self._switchable
        gw_facts._twp_capable = self._capable
        gw_state._reader_get = self._reader_get
        gw_state._reader_is_stale = self._reader_is_stale
        gw_facts._identity_first = self._identity_first
        gw_facts._session.kins_mode_commands = self._kins_cmd_cache
        gw_facts._session.prov.clear()
        gw_facts._session.prov.update(self._prov)

    def _reader(self, **pins):
        """Scripted HAL-reader snapshot — the controller's own answer, as
        distinct from the published status payload (R-02). A FRESH one that
        carries the eoffset pin like the real reader: unknown refuses
        (button gates BG-12)."""
        self._explicit = dict(pins)
        pins.setdefault("z_eoffset_enable", False)
        self._held = dict(pins)
        publish_reader(self, gateway, self._held)   # the live connection's too (admission stage 1)

    # The two shipped switchkins configurations, read from the remap subs
    # THEMSELVES rather than restated here (R-01): the point of the finding is
    # that the M-code → switchkins-type mapping is a per-configuration fact,
    # so a test that hardcodes it would be testing the same assumption that
    # was wrong. Asserted against literals in
    # test_command_policy.TestShippedRemapsDeclareTheirKinsTypes.
    @staticmethod
    def _shipped_cmds(subdir):
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                            "examples", "sim_config", subdir, "remap_subs")

        def _source(name):
            path = os.path.join(root, name + ".ngc")
            if not os.path.isfile(path):
                return None
            with open(path, encoding="utf-8", errors="replace") as fh:
                return fh.read()
        return kins_mode_commands(["M428 modalgroup=10 ngc=428remap",
                                   "M429 modalgroup=10 ngc=429remap",
                                   "M430 modalgroup=10 ngc=430remap"], _source)

    @property
    def TWP_CMDS(self):
        return self._shipped_cmds("twp")

    @property
    def TRT_CMDS(self):
        return self._shipped_cmds(".")

    def _kins_config(self, cmds, *, twp, identity_first=False):
        gw_facts._kins_is_switchable = lambda: True
        gw_facts._twp_capable = lambda: twp
        gw_facts._identity_first = lambda: identity_first
        gw_facts._session.kins_mode_commands = dict(cmds)

    def _send(self, msg, **state):
        gw_state._shared_status = _payload(**state)
        self._mirror(state)
        return _run(gateway.handle_command(msg, True))

    _MIRRORED_PINS = ("kins_type", "twp_active", "twp_defined", "twp_pose_a", "twp_pose_b", "twp_pose_c")

    def _mirror(self, state):
        """The controller reads NOW what the snapshot says (admission package
        stage 1 judges the deciding fields on a current read): the reader
        pins the snapshot carries — a pin the test scripted itself
        (`_reader`) wins — and STAT's fixture and rotaries. A snapshot and a
        controller that DISAGREE are test_admission_fields'."""
        pins = {k: state[k] for k in self._MIRRORED_PINS if k in state}
        if "eoffset_enabled" in state:
            pins["z_eoffset_enable"] = state["eoffset_enabled"]
        self._held.clear()
        self._held.update({"z_eoffset_enable": False, "z_eoffset": 0.0, **pins, **self._explicit})
        # STAT: a field the test set itself stays (a controller that moved
        # past the snapshot is the point of some tests here); one this
        # mirror set follows the next snapshot
        st = current().stat
        mirrored = self.__dict__.setdefault("_stat_mirrored", set())
        pos = None
        if "rotary_abc" in state:
            a, b, c = state["rotary_abc"]
            pos = (0.0, 0.0, 0.0, a, b, c, 0.0, 0.0, 0.0)
        for field, value in (("g5x_index", state.get("g5x_index")), ("actual_position", pos)):
            if value is not None and (field in mirrored or not hasattr(st, field)):
                setattr(st, field, value)
                mirrored.add(field)

    def _remap_effect(self, line):
        """What the machine's own remap does after an M-code that selects a
        switchkins type: the reader's pin follows (the handler reads it back,
        _settle_kins_type) — unless the test scripted the pin itself."""
        raw = {v: k for k, v in (gw_facts._session.kins_mode_commands or {}).items()}.get(line)
        if raw is not None and "kins_type" not in self._explicit:
            self._held["kins_type"] = raw

    def _mdi_lines(self):
        return [a[0] for n, a, _k in self.cmd.calls if n == "mdi"]

    # A defined plane whose orient stamp matches the live rotaries (TWP-04).
    ALIGNED = dict(twp_defined=True, twp_pose_a=0.0, twp_pose_b=0.0, twp_pose_c=0.0,
                   rotary_abc=[0.0, 0.0, 0.0])

    def test_machine_frame_calls_the_subroutine_at_the_stamp_angle(self):
        gw_facts._kins_is_switchable = lambda: True
        gw_facts._twp_capable = lambda: True   # the TWP stack (trsrn)
        gw_facts._session.prov[1] = {"kins": 0.0, "a": 20.0, "x": 0.0, "y": 0.0, "z": 0.0}
        r = self._send({"cmd": "go_to_zero"}, kins_type=0, twp_active=False, g5x_index=1)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self._mdi_lines(), ["O<go_to_zero> CALL [20.0000]"])

    def test_plane_frame_dispatches_the_twp_goto_zero_sub(self):
        # TWP-01: one o-call with the clearance in machine units and the
        # units flag — the sub owns G90/G21 under M73, never bare G0 lines.
        gw_facts._kins_is_switchable = lambda: True
        gw_facts._twp_capable = lambda: True   # the TWP stack (trsrn)
        r = self._send({"cmd": "go_to_zero"}, kins_type=2, twp_active=True, g5x_index=6,
                       work_pos=[1.0, 2.0, -5.0], **self.ALIGNED)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self._mdi_lines(), ["O<twp_goto_zero> CALL [25.0000] [1]"])

    def test_plane_frame_does_not_need_work_pos(self):
        # The live plane Z is read inside the interpreter now; a payload
        # without work_pos is not a refusal.
        gw_facts._kins_is_switchable = lambda: True
        gw_facts._twp_capable = lambda: True   # the TWP stack (trsrn)
        r = self._send({"cmd": "go_to_zero"}, kins_type=2, twp_active=True, g5x_index=6,
                       **self.ALIGNED)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self._mdi_lines(), ["O<twp_goto_zero> CALL [25.0000] [1]"])

    def test_plane_frame_go_zero_refused_when_the_head_moved(self):
        # TWP-04: a B move after the orient — the frozen frame's Z is no
        # longer the tool axis, so the retract promise cannot be kept.
        gw_facts._kins_is_switchable = lambda: True
        gw_facts._twp_capable = lambda: True   # the TWP stack (trsrn)
        r = self._send({"cmd": "go_to_zero"}, kins_type=2, twp_active=True, g5x_index=6,
                       **{**self.ALIGNED, "rotary_abc": [0.0, 5.0, 0.0]})
        self.assertFalse(r["ok"]); self.assertIn("Orient", r["error"])
        self.assertEqual(self._mdi_lines(), [])

    def test_set_kins_mode_0_sends_m428(self):
        self._kins_config(self.TWP_CMDS, twp=True)   # the TWP stack (trsrn)
        r = self._send({"cmd": "set_kins_mode", "mode": 0}, kins_type=2, g5x_index=6)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self._mdi_lines(), ["M428"])

    def test_set_kins_mode_2_sends_m430_when_aligned(self):
        self._kins_config(self.TWP_CMDS, twp=True)   # the TWP stack (trsrn)
        r = self._send({"cmd": "set_kins_mode", "mode": 2}, kins_type=0, g5x_index=1, **self.ALIGNED)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self._mdi_lines(), ["M430"])

    def test_machine_and_tcp_send_the_shipped_trt_configuration_commands(self):
        """R-01 (implementation review 2026-09-15): on the shipped TCP
        trunnion (xyzac-trt-kins sparm=identityfirst) M428's remap selects
        switchkins type 1 — the trt WORLD kins — and M429 selects identity.
        The handler used to map mode 0 → M428 unconditionally, so picking
        Machine entered TCP and picking TCP entered Machine."""
        self._kins_config(self.TRT_CMDS, twp=False, identity_first=True)
        r = self._send({"cmd": "set_kins_mode", "mode": 0}, kins_type=1, g5x_index=1)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["kins_type"], 0)          # identityfirst: raw 0 IS identity
        self.assertEqual(self._mdi_lines(), ["M429"])
        self.cmd.calls.clear()
        r = self._send({"cmd": "set_kins_mode", "mode": 1}, kins_type=0, g5x_index=1)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["kins_type"], 1)
        self.assertEqual(self._mdi_lines(), ["M428"])

    def test_a_trt_without_identityfirst_maps_the_other_way(self):
        """Same remaps, no sparm: raw 0 is the world kins and raw 1 identity
        (xyzac-trt-kins.c switchkinsSetup), so Machine is M428 here."""
        self._kins_config(self.TRT_CMDS, twp=False, identity_first=False)
        r = self._send({"cmd": "set_kins_mode", "mode": 0}, kins_type=0, g5x_index=1)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["kins_type"], 1)
        self.assertEqual(self._mdi_lines(), ["M428"])

    def test_plane_is_refused_on_a_family_that_has_no_plane_mode(self):
        self._kins_config(self.TRT_CMDS, twp=False, identity_first=True)
        r = self._send({"cmd": "set_kins_mode", "mode": 2}, kins_type=0, g5x_index=1)
        self.assertFalse(r["ok"], r)
        self.assertEqual(self._mdi_lines(), [])

    def test_refuses_when_no_remap_selects_the_wanted_type(self):
        """A configuration whose remaps cannot reach a mode gets a refusal
        naming the gap — never a guessed M-code."""
        self._kins_config({0: "M429"}, twp=False, identity_first=True)
        r = self._send({"cmd": "set_kins_mode", "mode": 1}, kins_type=0, g5x_index=1)
        self.assertFalse(r["ok"], r)
        self.assertIn("REMAP", r["error"])
        self.assertEqual(self._mdi_lines(), [])

    def test_a_readback_that_disagrees_with_the_scrape_is_reported(self):
        """The remap source says what SHOULD happen; the pin says what did."""
        self._kins_config(self.TWP_CMDS, twp=True)
        self._reader(kins_type=2.0)                  # pin never leaves TOOL
        r = self._send({"cmd": "set_kins_mode", "mode": 0}, kins_type=2, g5x_index=6)
        self.assertFalse(r["ok"], r)
        self.assertIn("switchkins-type", r["error"])
        self.assertEqual(self._mdi_lines(), ["M428"])

    def test_a_verified_readback_reports_the_raw_type(self):
        self._kins_config(self.TWP_CMDS, twp=True)
        self._reader(kins_type=0.0)
        r = self._send({"cmd": "set_kins_mode", "mode": 0}, kins_type=2, g5x_index=6)
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["mode"], r["kins_type"]), (0, 0))

    def test_set_kins_mode_2_refused_when_stale(self):
        gw_facts._kins_is_switchable = lambda: True
        gw_facts._twp_capable = lambda: True   # the TWP stack (trsrn)
        # C moved since the orient
        r = self._send({"cmd": "set_kins_mode", "mode": 2}, kins_type=0, g5x_index=1,
                       **{**self.ALIGNED, "rotary_abc": [0.0, 0.0, 3.0]})
        self.assertFalse(r["ok"]); self.assertIn("Orient", r["error"])
        # no orient yet (sentinel) — unknown is closed, and says so
        r = self._send({"cmd": "set_kins_mode", "mode": 2}, kins_type=0, g5x_index=1,
                       **{**self.ALIGNED, "twp_pose_b": -1e9})
        self.assertFalse(r["ok"]); self.assertIn("Orient", r["error"])
        # no plane
        r = self._send({"cmd": "set_kins_mode", "mode": 2}, kins_type=0, g5x_index=1,
                       **{**self.ALIGNED, "twp_defined": False})
        self.assertFalse(r["ok"]); self.assertIn("No plane defined", r["error"])
        self.assertEqual(self._mdi_lines(), [])
        # an out-of-range mode is a payload rejection, not a silent M-code
        r = self._send({"cmd": "set_kins_mode", "mode": 3}, kins_type=0, g5x_index=1)
        self.assertFalse(r["ok"])

    def test_tcp_is_refused_with_its_reason(self):
        gw_facts._kins_is_switchable = lambda: True
        gw_facts._twp_capable = lambda: True   # the TWP stack (trsrn)
        r = self._send({"cmd": "go_to_zero"}, kins_type=1, twp_active=False, g5x_index=1)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], "Machine frame and Plane only")

    def test_touchoff_refuses_when_expect_disagrees_with_live_state(self):
        # U-03: the keypad was opened under Plane · G59; by confirm time the
        # machine is Machine · G54 — the value must not land there.
        gw_facts._kins_is_switchable = lambda: True
        gw_facts._twp_capable = lambda: True   # the TWP stack (trsrn)
        current().stat.g5x_index = 1
        r = self._send({"cmd": "touchoff", "axes": {"X": 1.5}, "expect": {"kins_type": 2, "g5x_index": 6}},
                       kins_type=0, g5x_index=1)
        self.assertFalse(r["ok"], r)
        self.assertIn("target changed", r["error"])
        self.assertIn("Plane · G59", r["error"]); self.assertIn("Machine · G54", r["error"])
        self.assertEqual(self._mdi_lines(), [])
        # A fixture-only change refuses too; a matching expect goes through.
        r = self._send({"cmd": "touchoff", "axes": {"X": 1.5}, "expect": {"kins_type": 0, "g5x_index": 2}},
                       kins_type=0, g5x_index=1)
        self.assertFalse(r["ok"]); self.assertIn("target changed", r["error"])
        r = self._send({"cmd": "touchoff", "axes": {"X": 1.5}, "expect": {"kins_type": 0, "g5x_index": 1}},
                       kins_type=0, g5x_index=1)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self._mdi_lines(), ["G10 L20 P1 X1.500000"])

    def test_touchoff_without_expect_is_unchanged(self):
        gw_facts._kins_is_switchable = lambda: True
        gw_facts._twp_capable = lambda: True   # the TWP stack (trsrn)
        current().stat.g5x_index = 1
        r = self._send({"cmd": "touchoff", "axes": {"X": 1.5}}, kins_type=0, g5x_index=1)
        self.assertTrue(r["ok"], r)

    def test_touchoff_refuses_when_the_controller_moved_past_the_published_snapshot(self):
        """R-02 (implementation review 2026-09-15): the published snapshot and
        the keypad both say G54 while STAT has already reached G55. Checking
        the snapshot alone accepted it and the P0 write landed on G55."""
        gw_facts._kins_is_switchable = lambda: True
        gw_facts._twp_capable = lambda: True
        current().stat.g5x_index = 2                      # controller: G55
        r = self._send({"cmd": "touchoff", "axes": {"X": 1.5},
                        "expect": {"kins_type": 0, "g5x_index": 1}},
                       kins_type=0, g5x_index=1)        # snapshot: G54
        self.assertFalse(r["ok"], r)
        self.assertIn("target changed", r["error"])
        self.assertIn("Machine · G55", r["error"])
        self.assertEqual(self._mdi_lines(), [])

    def test_touchoff_refuses_when_the_controller_kins_moved_past_the_snapshot(self):
        """The same window on the kinematics half: the reader pin is read at
        the write boundary, not as published."""
        gw_facts._kins_is_switchable = lambda: True
        gw_facts._twp_capable = lambda: True
        current().stat.g5x_index = 1
        self._reader(kins_type=1.0)                     # controller: TCP
        r = self._send({"cmd": "touchoff", "axes": {"X": 1.5},
                        "expect": {"kins_type": 0, "g5x_index": 1}},
                       kins_type=0, g5x_index=1)        # snapshot: Machine
        self.assertFalse(r["ok"], r)
        self.assertIn("target changed", r["error"])
        self.assertEqual(self._mdi_lines(), [])

    def test_touchoff_refuses_a_route_change_even_without_an_expectation(self):
        """A legacy client carries no expectation, but the route computed from
        the stale snapshot must still be the route the controller is in: the
        plain G10 of a Machine-frame touch-off is not what a Plane-frame
        machine needs."""
        gw_facts._kins_is_switchable = lambda: True
        gw_facts._twp_capable = lambda: True
        current().stat.g5x_index = 6
        self._reader(kins_type=2.0)                     # controller: Plane
        r = self._send({"cmd": "touchoff", "axes": {"X": 1.5}},
                       kins_type=0, g5x_index=1, twp_active=True)
        self.assertFalse(r["ok"], r)
        self.assertEqual(self._mdi_lines(), [])

    def test_touchoff_names_the_fixture_it_validated(self):
        """The write is `G10 L20 P<n>`, never P0: a fixture change after the
        check can no longer redirect the datum (G10 L20 computes the offset
        for the NAMED system — interp_convert.cc convert_setup)."""
        gw_facts._kins_is_switchable = lambda: True
        gw_facts._twp_capable = lambda: True
        current().stat.g5x_index = 3
        self._reader(z_eoffset=0.0)   # a Z touch-off adds the comp offset back
        r = self._send({"cmd": "touchoff", "axes": {"Z": -4.25},
                        "expect": {"kins_type": 0, "g5x_index": 3}},
                       kins_type=0, g5x_index=3)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["index"], 3)
        self.assertEqual(self._mdi_lines(), ["G10 L20 P3 Z-4.250000"])

    def test_the_offsets_read_back_are_the_touched_rows(self):
        gw_facts._kins_is_switchable = lambda: True
        gw_facts._twp_capable = lambda: True
        rows = [row.copy() for row in gw_state._status_runtime.wcs_cache]

        def restore():
            for row, was in zip(gw_state._status_runtime.wcs_cache, rows):
                row.clear()
                row.update(was)
        self.addCleanup(restore)
        stat = current().stat
        stat.g5x_index = 3
        self.addCleanup(setattr, stat, "g5x_offset", getattr(stat, "g5x_offset", None))
        stat.g5x_offset = [11.0, 12.0, 13.0]
        r = self._send({"cmd": "touchoff", "axes": {"X": 1.5}}, kins_type=0, g5x_index=3)
        self.assertTrue(r["ok"], r)
        self.assertEqual([gw_state._status_runtime.wcs_cache[2][k] for k in "xyz"], [11.0, 12.0, 13.0])
        self.assertEqual([row for i, row in enumerate(gw_state._status_runtime.wcs_cache) if i != 2],
                         [row for i, row in enumerate(rows) if i != 2])

    def test_touchoff_does_not_adopt_a_readback_from_a_different_row(self):
        """If the active fixture changed across the write, STAT.g5x_offset
        describes a different row — the cache must not take it."""
        gw_facts._kins_is_switchable = lambda: True
        gw_facts._twp_capable = lambda: True
        current().stat.g5x_index = 1
        before = [row.copy() for row in gw_state._status_runtime.wcs_cache]

        class _FlippingStat:
            """Answers G54 until the G10 has been sent, G55 from then on."""
            def __init__(self, stat, cmd):
                self._stat, self._cmd = stat, cmd
                self.g5x_offset = [99.0, 99.0, 99.0]
                self.g5x_index = 1
            def poll(self):
                wrote = any(n == "mdi" for n, _a, _k in self._cmd.calls)
                self.g5x_index = 2 if wrote else 1
            def __getattr__(self, name):
                return getattr(self._stat, name)

        use(self, stat=_FlippingStat(current().stat, self.cmd))
        r = self._send({"cmd": "touchoff", "axes": {"X": 1.5},
                        "expect": {"kins_type": 0, "g5x_index": 1}},
                       kins_type=0, g5x_index=1)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["index"], 1)
        self.assertEqual(self._mdi_lines(), ["G10 L20 P1 X1.500000"])
        self.assertEqual([row.copy() for row in gw_state._status_runtime.wcs_cache], before)

    def test_touchoff_g59_on_plain_mill_dispatches_g10_l20(self):
        # TWP-08a: a trivkins mill sitting in G59 touches off with a plain
        # G10 L20 — the reserved-row refusal is a TWP-machine rule only.
        gw_facts._kins_is_switchable = lambda: False
        current().stat.g5x_index = 6
        r = self._send({"cmd": "touchoff", "axes": {"X": 1.5}}, g5x_index=6)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["route"], "mdi")
        self.assertEqual(self._mdi_lines(), ["G10 L20 P6 X1.500000"])

    def test_jog_stop_during_an_executing_mdi_never_switches_mode(self):
        # Releasing the A jog while → Zero moves used to force MANUAL and
        # abort the MDI wherever it was.
        current().stat.task_mode = linuxcnc.MODE_MDI
        current().stat.interp_state = linuxcnc.INTERP_READING
        r = self._send({"cmd": "jog_stop", "axis": 3})
        self.assertTrue(r["ok"])
        self.assertIsNone(self.cmd.args_of("mode"), "mode switch would abort the MDI")
        self.assertIsNone(self.cmd.args_of("jog"))
        r = self._send({"cmd": "jog_stop_multi", "axes": [0, 3]})
        self.assertTrue(r["ok"])
        self.assertIsNone(self.cmd.args_of("mode"))

    def test_mode_switch_ignored_while_jogging_is_refused_loudly(self):
        # emcTaskSetMode ignores the request while a jog is active and still
        # answers DONE; task stays MANUAL. The MDI must NOT be issued and the
        # reply must carry the reason (it used to be ok:true + "Must be in MDI
        # mode" in the trace, → Zero pressed while the A jog was held).
        gw_lane._jogs.rows.clear()
        r = self._send({"cmd": "jog_cont", "axis": 3, "vel": 2.0})   # a jog the gateway started
        self.assertTrue(r["ok"], r)
        self.assertIn(3, gw_lane._jogs.rows)
        current().stat.task_mode = linuxcnc.MODE_MANUAL   # the fake never changes it
        r = self._send({"cmd": "mdi", "text": "G0 X1"})
        self.assertFalse(r["ok"])
        self.assertIn("a jog is active — release it", r["error"])
        self.assertIsNone(self.cmd.args_of("mdi"), "MDI issued into the wrong mode")

    def test_an_ignored_switch_without_a_jog_never_names_one(self):
        # Codex R62: restoring the XYZAC sim, an UNHOMED machine's ignored
        # switch to AUTO said "a jog is still active — release the jog". The
        # reply names what is seen: here the unhomed joints, no jog.
        gw_lane._jogs.rows.clear()
        current().stat.task_mode = linuxcnc.MODE_MANUAL
        current().stat.joints = 5                      # setUp's STAT is this test's own
        current().stat.homed = (1, 1, 0, 1, 1) + (0,) * 4
        # the switch's own reply is under test: the line's class on a current
        # read (3b-2 B) would refuse the unhomed machine before the switch
        p = unittest.mock.patch.object(gw_state, "_gate_admit", lambda gate, armed: (lambda: None))
        p.start()
        self.addCleanup(p.stop)
        r = self._send({"cmd": "mdi", "text": "G0 X1"})
        self.assertFalse(r["ok"])
        self.assertNotIn("jog", r["error"].lower())
        self.assertIn("kept MANUAL (asked for MDI)", r["error"])
        self.assertIn("not all joints are homed", r["error"])
        self.assertIsNone(self.cmd.args_of("mdi"), "MDI issued into the wrong mode")

    def test_jog_stop_without_an_active_jog_is_a_noop(self):
        # A late release with nothing the gateway started still moving: no
        # mode switch (that aborted a fresh MDI), no CMD.jog.
        gw_lane._jogs.rows.clear()
        current().stat.task_mode = linuxcnc.MODE_MANUAL
        r = self._send({"cmd": "jog_stop", "axis": 3})
        self.assertTrue(r["ok"])
        self.assertIsNone(self.cmd.args_of("jog"))
        self.assertIsNone(self.cmd.args_of("mode"))
        r = self._send({"cmd": "jog_stop_multi", "axes": [0, 3]})
        self.assertTrue(r["ok"])
        self.assertIsNone(self.cmd.args_of("jog"))

    def test_mdi_clears_active_jogs_so_a_late_stop_cannot_abort_it(self):
        gw_lane._jogs.rows.clear()
        self._send({"cmd": "jog_cont", "axis": 3, "vel": 2.0})
        self.assertIn(3, gw_lane._jogs.rows)
        self._send({"cmd": "mdi", "text": "G0 X1"})       # a switch to MDI means no jog is active
        self.assertEqual(gw_lane._jogs.rows, {})
        self.cmd.calls.clear()
        r = self._send({"cmd": "jog_stop", "axis": 3})
        self.assertTrue(r["ok"])
        self.assertIsNone(self.cmd.args_of("mode"))
        self.assertIsNone(self.cmd.args_of("jog"))

    def test_jog_stop_still_stops_a_real_jog_in_manual(self):
        gw_lane._jogs.rows.clear()
        self._send({"cmd": "jog_cont", "axis": 3, "vel": 1.0})
        self.cmd.calls.clear()
        current().stat.task_mode = linuxcnc.MODE_MANUAL
        current().stat.interp_state = linuxcnc.INTERP_IDLE
        r = self._send({"cmd": "jog_stop", "axis": 3})
        self.assertTrue(r["ok"])
        self.assertIsNotNone(self.cmd.args_of("jog"))

    def test_refused_mode_switch_is_a_loud_reply_not_a_silent_mdi(self):
        class _RefusingCmd(_RecordingCmd):
            def __getattr__(self, name):
                if name == "mode":
                    def refuse(*a, **k):
                        self.calls.append(("mode", a, k)); return None
                    return refuse
                if name == "wait_complete":
                    return lambda *a, **k: getattr(linuxcnc, "RCS_ERROR", 3)
                return super().__getattr__(name)
        self.cmd = _RefusingCmd()
        use(self, cmd=self.cmd)
        current().stat.task_mode = linuxcnc.MODE_MANUAL
        current().stat.interp_state = linuxcnc.INTERP_IDLE
        r = self._send({"cmd": "mdi", "text": "G0 X0"})
        self.assertFalse(r["ok"])
        self.assertIn("refused the mode switch", r["error"])
        self.assertEqual(self._mdi_lines(), [])


class TestProgramText(unittest.TestCase):
    """Codex R17 XZ-07: the text the operator sees names its fingerprint —
    the bytes served and the fingerprint are one read, so the dialog can
    bind Run from line to exactly the text it showed."""

    def test_gcode_serves_the_text_with_its_fingerprint(self):
        import hashlib, tempfile, unittest.mock
        with tempfile.TemporaryDirectory() as d:
            prog = os.path.join(d, "a.ngc")
            Path(prog).write_bytes(b"G0 X1\nM2\n")
            with unittest.mock.patch.object(gw_files, "get_nc_files_dir", return_value=d):
                r = gateway.get_gcode(prog)
        self.assertEqual(r.body, b"G0 X1\nM2\n")
        self.assertEqual(r.headers["x-program-source"], hashlib.sha256(b"G0 X1\nM2\n").hexdigest())
