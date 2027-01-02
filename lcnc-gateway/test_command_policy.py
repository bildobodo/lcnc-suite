"""Unit tests for command_policy — the pure, linuxcnc-free backend authz policy
(issue #19). Run via ``python3 -m unittest test_command_policy`` or pytest.
"""

import re
import os
import unittest

import command_policy
from command_policy import (
    ROTARY_FIRST,
    ROTARY_NOT_READ,
    THREE_AXIS_ONLY,
    measure_refusal,
    Z_NOT_FLAT,
    gate_refusal,
    tilt_comp_refusal,
    permission_reasons,
    semantic_kins,
    plane_frame_check,
    MachineState,
    MachineLimits,
    twp_capture_check,
    evaluate_permissions,
    check_command,
    validate_payload,
    COMMAND_GATES,
    COMMAND_SCHEMA,
    READ_ONLY_COMMANDS,
    GATE_REQUIREMENTS,
    touchoff_route,
    touchoff_expect_check,
    raw_kins_for_semantic,
    kins_runnable,
    machine_frame_required, goto_zero_plan,
    RESERVED_FIXTURES,
    CALIBRATION_GATE,
    HEAD_NOT_UPRIGHT,
    REST_GATES,
)
import gateway_source
from gateway_util import kins_mode_commands


def _gateway_src() -> str:
    return gateway_source.text()


def _function_body(src: str, signature: str) -> str:
    """Source text of one top-level function, from its `def` to the next one."""
    start = src.index(signature)
    rest = src[start + 1:]
    m = re.search(r"\n(?:async def|def) \w", rest)
    return rest[: m.start()] if m else rest


def _dispatch_source(src: str = "") -> str:
    """The command dispatch as ONE text: _handle_command_impl and every
    command group it runs — read from its own _COMMAND_GROUPS, so a group
    added there is scanned too (package 2b split the 1600-line ladder into
    groups for the type check)."""
    src = src or _gateway_src()
    m = re.search(r"\n_COMMAND_GROUPS = \(([^)]*)\)", src)
    assert m, "the dispatch's _COMMAND_GROUPS is gone — read the dispatch where it went"
    groups = re.findall(r"\w+", m.group(1))
    assert groups, "no command group named"
    return "\n".join([_function_body(src, "async def _handle_command_impl")]
                     + [_function_body(src, f"async def {g}(") for g in groups])


def _dispatched_commands() -> set:
    """Command names the gateway ACTUALLY dispatches, parsed from the
    ``_handle_command_impl`` source (its ``cmd == "..."`` ladder) rather than a
    hand-maintained copy — so a newly added handler that wasn't gated fails the
    coverage test below (review #2). Reads the source as text; no linuxcnc import."""
    return set(re.findall(r'cmd == "([^"]+)"', _dispatch_source()))


def _inline_commands() -> set:
    """Command names handled INLINE in the websocket receive loop, before the
    ``handle_command`` dispatch boundary.

    Why this exists: the coverage contract below used to parse only the
    ``_handle_command_impl`` ladder, so its guarantee was silently scoped to
    that one path. Four commands — ``set_compensation``,
    ``set_compensation_method``, ``simulate_probe_trip``, ``confirm_tool_change``
    — sat in the inline ladder authorized by ``client.armed`` alone, invisible
    to this test by construction. Fixing those four without fixing the test
    boundary would have guaranteed a fifth: the next inline handler would land
    ungated and unseen too.

    So: every command reachable on ANY path must be gated, read-only, or listed
    in INLINE_EXEMPT with a reason."""
    return set(re.findall(r'msg(?:\.get\("cmd"\)|\["cmd"\]) == "([^"]+)"',
                          _function_body(_gateway_src(), "async def ws_endpoint")))


# Inline handlers that legitimately need no machine-state gate. Each must have a
# reason; "it was already like that" is not one.
INLINE_EXEMPT = frozenset({
    "heartbeat",        # transport liveness; no machine effect
    "hello",            # session handshake, runs before any state exists
    "safety_trip_ack",  # clears an unacked trip — MUST work while in ESTOP
    "get_settings",     # read
    "save_settings",    # UI preferences; server-side section allowlist is its gate
    "device_rename",    # a device profile: own device free, another armed (settings split)
    "device_reset",     # a device profile back to the template: own free, another armed
    "device_delete",    # another device's profile, armed, refused while it is connected
    "device_save",      # the own UNSAVED device's first profile (M8): no arm, like renaming the own device
    "client_diag",      # browser telemetry
    "timing_log",       # dev instrumentation
    "halshow_live",     # diagnostics subscribe toggle (read)
    "halshow_refresh",  # diagnostics pin dump (read)
    "tab_visibility",   # client-side hint for status throttling
    "jog_renew",        # the jog lease's renewal (P1b): bookkeeping in the reader, starts nothing
})

DISPATCHED_COMMANDS = _dispatched_commands()
INLINE_COMMANDS = _inline_commands()
ALL_HANDLED_COMMANDS = DISPATCHED_COMMANDS | INLINE_COMMANDS


def state(**over) -> MachineState:
    """A homed, idle, enabled, armed machine — override fields per test."""
    base = dict(
        armed=True, is_estop=False, is_enabled=True, is_homed=True,
        is_idle=True, is_running=False, is_paused=False, eoffset_enabled=False,
        rotary_at_zero=True, head_upright=True, can_tilt=False, z_flat=True, frame_read=True,
        # A plain (non-switchable) machine sitting in G54 with the table at
        # zero — the touch-off gates are open here; TWP tests override.
        kins_switchable=False, kins_type=None, g5x_index=1, twp_active=False,
        a_at_zero=True,
        # The interpreter state was read (button gates BG-12: unread is not
        # idle) and iocontrol asks for no tool change.
        interp_known=True, tool_change_pending=False,
        # Button gates D: MANUAL, no homing under way, no safety trip waiting.
        task_mode=1, homing_active=False, trip_unacked=False,
    )
    base.update(over)
    return MachineState(**base)



#: a well-formed tool-edit row state (P4-2)
_TOOL_EXPECT = {"table": {"path": "/cfg/tool.tbl", "instance": "100:200"}, "tool": 5,
                "fields": {f: None for f in ("P", "D", "Z", "remark", "description", "type", "flutes", "oal",
                                             "flute_length", "corner_radius", "body_length", "shaft_diameter",
                                             "taper_angle", "point_angle", "tip_diameter", "material", "holder")}}

class TestCoverage(unittest.TestCase):
    def test_command_set_was_actually_parsed(self):
        # Guard: a broken source parse must not let the coverage checks pass
        # vacuously on an empty set. Both ladders must have been found.
        self.assertGreater(len(DISPATCHED_COMMANDS), 40)
        self.assertGreater(len(INLINE_COMMANDS), 8)

    def test_every_command_is_gated_or_read_only(self):
        # Covers BOTH dispatch paths — the inline recv-loop ladder included.
        for cmd in ALL_HANDLED_COMMANDS:
            self.assertTrue(
                cmd in COMMAND_GATES or cmd in READ_ONLY_COMMANDS or cmd in INLINE_EXEMPT,
                f"command {cmd!r} has no policy gate, is not read-only, and is not "
                f"an explained INLINE_EXEMPT — a new command may not land ungated",
            )

    def test_no_stale_gate_entries(self):
        # Catch a gate entry for a command the gateway no longer handles.
        for cmd in COMMAND_GATES:
            self.assertIn(cmd, ALL_HANDLED_COMMANDS, f"stale gate for {cmd!r}")

    def test_no_stale_inline_exemptions(self):
        # An exemption for a command that no longer exists (or that moved behind
        # the dispatch boundary and is now properly gated) must not linger.
        for cmd in INLINE_EXEMPT:
            self.assertIn(cmd, INLINE_COMMANDS, f"stale INLINE_EXEMPT for {cmd!r}")

    def test_inline_exemptions_are_not_also_gated(self):
        # A command cannot be both "needs no gate" and gated — that ambiguity is
        # how the four escapees hid. `arm` is the deliberate exception: it is
        # handled inline AND carries an 'always' gate for the dispatched path.
        for cmd in INLINE_EXEMPT:
            self.assertNotIn(cmd, COMMAND_GATES,
                             f"{cmd!r} is both INLINE_EXEMPT and gated — pick one")

    def test_gates_reference_real_permission_classes(self):
        valid = set(evaluate_permissions(state()).keys())
        for cmd, gate in COMMAND_GATES.items():
            self.assertIn(gate, valid, f"{cmd!r} -> unknown gate {gate!r}")


class TestPermissionPort(unittest.TestCase):
    """Spot-check the port matches permissions.ts semantics."""

    def test_disconnected_allows_only_unconditional(self):
        p = evaluate_permissions(state(armed=False))
        self.assertFalse(p["ready"])
        self.assertFalse(p["safety"])
        self.assertTrue(p["always"])

    def test_base_requires_armed_estop_enabled(self):
        self.assertFalse(evaluate_permissions(state(is_enabled=False))["ready"])
        self.assertFalse(evaluate_permissions(state(is_estop=True))["ready"])

    def test_ready_needs_homed_and_idle(self):
        self.assertTrue(evaluate_permissions(state())["ready"])
        self.assertFalse(evaluate_permissions(state(is_homed=False))["ready"])
        self.assertFalse(evaluate_permissions(state(is_idle=False))["ready"])

    def test_eoffset_blocks_probe_and_zero_only(self):
        p = evaluate_permissions(state(eoffset_enabled=True))
        self.assertFalse(p["probe"])
        self.assertFalse(p["zero"])
        self.assertTrue(p["ready"])  # ready is NOT eoffset-gated

    def test_pause_resume_are_mutually_exclusive(self):
        running = evaluate_permissions(state(is_idle=False, is_running=True))
        self.assertTrue(running["pause"])
        self.assertFalse(running["resume"])
        paused = evaluate_permissions(state(is_idle=False, is_paused=True))
        self.assertTrue(paused["resume"])
        self.assertFalse(paused["pause"])

    def test_safety_works_during_estop(self):
        # Machine On/Off must be reachable to clear estop flows; safety drops the
        # enabled/idle terms.
        self.assertTrue(evaluate_permissions(state(is_enabled=False))["safety"])


class TestCheckCommand(unittest.TestCase):
    def test_cycle_start_blocked_unhomed(self):
        self.assertIsNotNone(check_command("cycle_start", state(is_homed=False)))
        self.assertIn("homed", check_command("cycle_start", state(is_homed=False)).lower())

    def test_cycle_start_allowed_when_ready(self):
        self.assertIsNone(check_command("cycle_start", state()))

    def test_mdi_blocked_while_running(self):
        self.assertIsNotNone(check_command("mdi", state(is_idle=False, is_running=True)))

    def test_jog_stop_always_allowed(self):
        # Even fully disarmed / estopped — stopping must never be policy-denied.
        self.assertIsNone(check_command("jog_stop", state(armed=False, is_estop=True)))
        self.assertIsNone(check_command("jog_stop_multi", state(armed=False)))

    def test_jog_blocked_unhomed(self):
        self.assertIsNotNone(check_command("jog_cont", state(is_homed=False)))

    def test_touchoff_blocked_with_eoffset(self):
        r = check_command("set_wcs", state(eoffset_enabled=True))
        self.assertIsNotNone(r)
        self.assertIn("compensation", r.lower())

    def test_tool_table_edit_needs_idle_not_enabled(self):
        # setup gate: armed + !estop + idle, but NOT machine-on.
        self.assertIsNone(check_command("save_tool", state(is_enabled=False)))
        self.assertIsNotNone(check_command("save_tool", state(is_idle=False, is_running=True)))

    # ---- commands rescued from the inline ladder (2026-08-20) ----
    # Until then these were authorized by `armed` alone and never reached
    # check_command at all. A direct websocket client could enable machine-Z
    # compensation on an unhomed or running machine.

    def test_set_compensation_blocked_while_running(self):
        # (what an ON needs beyond idle, homed among it, is asked at its write:
        # test_admission_fields TestCompensation; an OFF needs none of it)
        self.assertIsNone(check_command("set_compensation", state(is_homed=False, comp_coming=True)))
        self.assertIsNotNone(check_command("set_compensation", state(is_idle=False, is_running=True)))
        self.assertIsNone(check_command("set_compensation", state()))

    def test_set_compensation_still_allowed_while_eoffset_active(self):
        # The toggle must be usable in the DISABLE direction once compensation
        # is on, so its gate must NOT carry _R_NO_EOFFSET (that is why it is
        # `idle` and not `probe`/`zero`).
        self.assertIsNone(check_command("set_compensation", state(eoffset_enabled=True)))

    def test_set_compensation_method_blocked_while_eoffset_active(self):
        # Changing interpolation method under a live Z shim: `probe` gate.
        r = check_command("set_compensation_method", state(eoffset_enabled=True))
        self.assertIsNotNone(r)
        self.assertIn("compensation", r.lower())

    def test_confirm_tool_change_survives_pause_and_run(self):
        # Its real precondition is a PENDING request (handler-side
        # require_tool_change_pending), not machine state — the operation must
        # stay available while a program is paused at M6.
        self.assertIsNone(check_command("confirm_tool_change", state(
            is_idle=False, is_running=True, tool_change_pending=True)))
        self.assertIsNone(check_command("confirm_tool_change", state(
            is_paused=True, tool_change_pending=True)))
        self.assertIsNotNone(check_command("confirm_tool_change", state(
            armed=False, tool_change_pending=True)))
        # ...and only while one is pending (button gates BG-17).
        self.assertIsNotNone(check_command("confirm_tool_change", state(
            is_idle=False, is_running=True, tool_change_pending=False)))

    # ---- surface-map rotary gate ----

    def test_a_surface_map_is_for_machines_that_cannot_tilt(self):
        """Operator 2026-12-27: whether a rotary stands at 0 is no question."""
        self.assertTrue(evaluate_permissions(state(rotary_at_zero=False))["surfaceComp"])
        tilts = state(can_tilt=True, g92_xyz_clean=True)
        self.assertEqual({g for g, open_ in evaluate_permissions(tilts).items() if open_},
                         {g for g, open_ in evaluate_permissions(state(g92_xyz_clean=True)).items() if open_} - {"surfaceComp", "surfaceScan"})
        for gate in ("surfaceComp", "surfaceScan"):
            self.assertEqual(gate_refusal(gate, tilts), THREE_AXIS_ONLY)
        self.assertLessEqual(len(THREE_AXIS_ONLY), 60)

    def test_a_tool_is_measured_with_every_rotary_at_zero_alone(self):
        """The routine's G53 moves take the tip to the setter only then. A plain
        change and an unload measure nothing, a probe has its own rule."""
        said = {True: None, False: ROTARY_FIRST, None: ROTARY_NOT_READ}
        for at_zero, why in said.items():
            with self.subTest(at_zero):
                s = state(rotary_at_zero=at_zero)
                self.assertEqual(check_command("tool_measure", s), why)
                self.assertEqual(measure_refusal(s), why)
                for cmd in ("tool_change", "tool_unload_measure"):
                    self.assertIsNone(check_command(cmd, s), cmd)
        turned = evaluate_permissions(state(rotary_at_zero=False))
        self.assertEqual({g for g, open_ in evaluate_permissions(state()).items() if open_}
                         - {g for g, open_ in turned.items() if open_}, {"toolMeasure"})
        for s in (state(kins_switchable=True, identity_first=True, kins_type=1), state(is_homed=False),
                  state(eoffset_enabled=True, can_tilt=True), state(is_enabled=False)):
            self.assertEqual(gate_refusal("toolMeasure", s), gate_refusal("machineFrame", s))
            self.assertIsNotNone(gate_refusal("toolMeasure", s))
        self.assertLessEqual(max(map(len, (ROTARY_FIRST, ROTARY_NOT_READ))), 60)

    def test_a_probing_cycle_needs_the_head_upright_and_no_more(self):
        """The table may stand at an angle (rotary_at_zero False): the zero
        holds for it. A calibration cycle needs every rotary at 0."""
        for upright, why in {True: None, False: HEAD_NOT_UPRIGHT, None: ROTARY_NOT_READ}.items():
            with self.subTest(upright):
                s = state(head_upright=upright, rotary_at_zero=False)
                self.assertEqual(check_command("probe_run", s), why)
                self.assertEqual(gate_refusal(CALIBRATION_GATE, s), ROTARY_FIRST)
        tilted = evaluate_permissions(state(head_upright=False))
        self.assertEqual({g for g, open_ in evaluate_permissions(state()).items() if open_}
                         - {g for g, open_ in tilted.items() if open_}, {"probeCycle"})
        for s in (state(kins_switchable=True, identity_first=True, kins_type=1), state(is_homed=False),
                  state(eoffset_enabled=True, can_tilt=True), state(is_enabled=False)):
            self.assertEqual(gate_refusal("probeCycle", s), gate_refusal("machineFrame", s))
            self.assertIsNotNone(gate_refusal("probeCycle", s))
        self.assertIn(CALIBRATION_GATE, REST_GATES)
        self.assertLessEqual(len(HEAD_NOT_UPRIGHT), 60)

    #: what makes the interpreter run or go on, or a joint move, by itself
    GOES = ("ready", "run", "step", "machineFrame", "probeCycle", "toolMeasure", "goZero", "g30Write", "probe", "zero", "touchoff", "touchoffRotary", "twpCapture")

    def test_under_a_foreign_on_nothing_starts_where_the_tool_can_tilt(self):
        """A pin set by hand: the way in through the gateway is closed (Codex
        R828). Known to be off, and none on its way — or nothing starts."""
        foreign = {"on": dict(eoffset_enabled=True), "unread": dict(eoffset_enabled=None), "on its way": dict(comp_coming=True),
                   "left in Z": dict(z_flat=False), "Z unread": dict(z_flat=None)}
        ready = dict(motion_still=True, twp_defined=False, g92_xyz_clean=True, rotary_offsets_clean=True)
        paused = dict(is_paused=True, is_idle=False)
        for what, comp in foreign.items():
            for gate in (*self.GOES, "planeFrame"):
                with self.subTest(what, gate=gate):
                    self.assertIsNotNone(gate_refusal(gate, state(can_tilt=True, **ready, **comp)))
            for gate in ("resume", "step"):
                with self.subTest(what, gate=gate):
                    self.assertIsNone(gate_refusal(gate, state(can_tilt=True, **paused)))
                    self.assertIsNotNone(gate_refusal(gate, state(can_tilt=True, **paused, **comp)))
                    self.assertIsNone(gate_refusal(gate, state(**paused, **comp)), "a 3-axis machine as before")
            with self.subTest(what, gate="the tool change's confirmation"):
                asked = dict(tool_change_pending=True, is_running=True, is_idle=False)
                self.assertIsNone(gate_refusal("toolChangeConfirm", state(can_tilt=True, **asked)))
                self.assertIsNotNone(gate_refusal("toolChangeConfirm", state(can_tilt=True, **asked, **comp)))
                self.assertIsNone(gate_refusal("toolChangeConfirm", state(**asked, **comp)), "a 3-axis machine as before")
            with self.subTest(what, gate="the ways out"):
                on = state(can_tilt=True, **comp)
                for gate in ("abort", "always", "spindleStop", "idle"):
                    self.assertIsNone(gate_refusal(gate, on))
                self.assertIsNone(gate_refusal("pause", state(can_tilt=True, is_running=True, is_idle=False, **comp)))
        self.assertEqual(COMMAND_GATES["set_compensation"], "idle")
        for gate in ("ready", "run", "step"):
            for comp in ("on", "unread", "left in Z", "Z unread"):
                self.assertIsNone(gate_refusal(gate, state(**foreign[comp])), "a 3-axis machine as before")

    def test_what_is_left_in_z_says_how_it_goes(self):
        """The enable is off and Z still carries it: motion takes it back with
        the next Machine on (Codex R842 MT-I350)."""
        self.assertEqual(gate_refusal("ready", state(can_tilt=True, z_flat=False)), Z_NOT_FLAT)
        self.assertEqual(gate_refusal("ready", state(can_tilt=True, eoffset_enabled=True, z_flat=False)),
                         gate_refusal("ready", state(can_tilt=True, eoffset_enabled=True)), "on: that first")
        self.assertIn("unknown", gate_refusal("ready", state(can_tilt=True, z_flat=None)) or "")
        self.assertLessEqual(len(Z_NOT_FLAT), 60)
        for gate in ("safety", "zero"):     # the way there is open: power off and on
            self.assertEqual(gate_refusal(gate, state(can_tilt=True, z_flat=False)) is None, gate == "safety")

    def test_the_plane_frame_is_no_way_round_it(self):
        plane = dict(can_tilt=True, kins_switchable=True, twp_capable=True, kins_type=0, twp_defined=True, twp_active=True, twp_aligned=True)
        self.assertIsNone(gate_refusal("planeFrame", state(**plane)))
        self.assertIsNotNone(gate_refusal("planeFrame", state(**plane, eoffset_enabled=True)))

    def test_a_state_that_does_not_say_is_the_closed_one(self):
        """What a builder forgets: the tool can tilt, Z, the frame and the rotary axes unread."""
        s = MachineState(armed=True, is_estop=False, is_enabled=True, is_homed=True, is_idle=True, is_running=False,
                         is_paused=False, eoffset_enabled=False)
        self.assertEqual((s.can_tilt, s.z_flat, s.frame_read, s.rotary_at_zero, s.head_upright), (True, None, False, None, None))

    def test_what_moves_from_an_idle_controller_waits_for_its_rest(self):
        for cmd in ("probe_run", "surface_scan_run", "mdi", "cycle_start"):
            with self.subTest(cmd=cmd):
                self.assertTrue(command_policy.needs_rest({"cmd": cmd}))

    def test_z_gets_away_under_a_foreign_on_only_in_the_machine_s_own_frame(self):
        for comp in (dict(eoffset_enabled=True), dict(eoffset_enabled=None), dict(comp_coming=True), dict(z_flat=False), dict(z_flat=None)):
            on = dict(can_tilt=True, **comp)
            with self.subTest(comp):
                self.assertIsNone(gate_refusal("jog", state(**on)), "homed, identity")
                self.assertIsNone(gate_refusal("jog", state(**on, kins_switchable=True, kins_type=0, twp_capable=True)))
                self.assertIsNotNone(gate_refusal("jog", state(**on, kins_switchable=True, kins_type=1, twp_capable=True)))
                self.assertIsNotNone(gate_refusal("jog", state(**on, kins_switchable=True, kins_type=None)))
                self.assertIsNotNone(gate_refusal("jog", state(**on, is_homed=False, joint_jog_before_homing=True)))
                self.assertIsNotNone(gate_refusal("jog", state(**on, frame_read=False)), "a frame nobody read is not the machine's own")
                self.assertIsNone(gate_refusal("jog", state(**comp, is_homed=False, joint_jog_before_homing=True)))
                self.assertIsNotNone(tilt_comp_refusal(state(**on)), "a rotary axis asks this")
        self.assertIsNone(tilt_comp_refusal(state(can_tilt=True)))
        self.assertIsNone(tilt_comp_refusal(state(eoffset_enabled=True)))

    def test_surface_comp_is_probe_and_more(self):
        # It must inherit every requirement of `probe`, not just add one.
        self.assertFalse(evaluate_permissions(state(is_homed=False))["surfaceComp"])
        self.assertFalse(evaluate_permissions(state(eoffset_enabled=True))["surfaceComp"])
        self.assertFalse(evaluate_permissions(state(is_idle=False, is_running=True))["surfaceComp"])

    def test_a_scan_wants_no_g92_the_compensation_does_not_mind(self):
        # The routine cancels G92: a grid laid out under one is scanned
        # beside where it was drawn (Codex R829 MT-I328).
        self.assertIsNone(check_command("surface_scan_run", state(g92_xyz_clean=True)))
        self.assertIn("G92", check_command("surface_scan_run", state(g92_xyz_clean=False)) or "")
        self.assertTrue(evaluate_permissions(state(g92_xyz_clean=False))["surfaceComp"])

    def test_the_compensation_s_off_asks_for_no_machine(self):
        # OFF is the SAFE direction and stays available everywhere; ON is
        # guarded handler-side.
        self.assertIsNone(check_command("set_compensation", state(can_tilt=True, eoffset_enabled=True)))

    def test_a_machine_nobody_described_gets_no_surface_map(self):
        # MachineState defaults can_tilt to True: a caller that never supplies
        # it gets the closed gate, not the open one.
        bare = MachineState(armed=True, is_estop=False, is_enabled=True, is_homed=True,
                            is_idle=True, is_running=False, is_paused=False,
                            eoffset_enabled=False, interp_known=True)
        self.assertEqual(gate_refusal("surfaceComp", bare), THREE_AXIS_ONLY)

    def test_simulate_probe_trip_requires_armed_only(self):
        # Gating it on idle/ready would break its only purpose: exercising a
        # probe cycle's reaction WHILE that cycle runs.
        self.assertIsNone(check_command("simulate_probe_trip", state(is_idle=False, is_running=True)))
        self.assertIsNotNone(check_command("simulate_probe_trip", state(armed=False)))

    def test_not_armed_reason(self):
        self.assertEqual(check_command("cycle_start", state(armed=False)), "Not armed — press Arm")

    def test_unknown_command_not_policy_denied(self):
        self.assertIsNone(check_command("totally_made_up", state(armed=False)))

    def test_read_only_not_policy_denied(self):
        self.assertIsNone(check_command("get_tool_table", state(armed=False)))

    def test_machine_on_blocked_in_estop(self):
        self.assertIsNotNone(check_command("machine_on", state(is_estop=True)))


class TestTouchoffRoute(unittest.TestCase):
    """Touch-off under kinematics modes (2026-08-30). The datum lives in G54
    (table frame); G59..G59.3 are the TWP remap's scratch rows; Plane mode
    routes to the remap. Every branch of touchoff_route is pinned here, plus
    the two gates that are DEFINED through it."""

    def twp(self, **over):
        # The shipped trsrn TWP machine: switchable AND TWP-capable (the
        # remap stack owns G59..G59.3).
        base = dict(kins_switchable=True, twp_capable=True, kins_type=0, g5x_index=1,
                    twp_active=False, a_at_zero=True)
        base.update(over)
        return state(**base)

    # ---- the live poison case ----
    def test_plane_mode_rotary_touchoff_refused(self):
        # Zero All in Plane mode wrote A/B/C into G59 (the var file held
        # A -46.5 B -162.8 C 268.3) and the orient then landed the head
        # solution+offset. This is the exact request; it must refuse.
        s = self.twp(kins_type=2, g5x_index=6, twp_active=True)
        for letters in (("A",), ("X", "Y", "Z", "A", "B", "C"), ("C",)):
            route, reason = touchoff_route(s, letters)
            self.assertIsNone(route, letters)
            self.assertIn("Machine", reason)

    def test_plane_mode_linear_routes_to_remap(self):
        s = self.twp(kins_type=2, g5x_index=6, twp_active=True)
        self.assertEqual(touchoff_route(s, ("Z",)), ("plane", None))
        self.assertEqual(touchoff_route(s, ("x", "y", "z")), ("plane", None))

    def test_plane_mode_needs_active_plane_and_g59(self):
        route, reason = touchoff_route(self.twp(kins_type=2, g5x_index=6, twp_active=False), ("Z",))
        self.assertIsNone(route); self.assertIn("Orient", reason)
        route, reason = touchoff_route(self.twp(kins_type=2, g5x_index=1, twp_active=True), ("Z",))
        self.assertIsNone(route); self.assertIn("G59", reason)

    # ---- identity ----
    def test_identity_linear_into_operator_fixtures(self):
        for g in range(1, 6):
            self.assertEqual(touchoff_route(self.twp(g5x_index=g), ("X", "Y", "Z")), ("mdi", None))

    def test_identity_reserved_rows_refused(self):
        for g in RESERVED_FIXTURES:
            route, reason = touchoff_route(self.twp(g5x_index=g), ("Z",))
            self.assertIsNone(route, g)
            self.assertIn("reserved", reason)

    def test_rotary_identity_g54_only(self):
        self.assertEqual(touchoff_route(self.twp(g5x_index=1), ("A",)), ("mdi", None))
        route, reason = touchoff_route(self.twp(g5x_index=2), ("A",))
        self.assertIsNone(route); self.assertIn("G54", reason)
        route, reason = touchoff_route(self.twp(kins_type=1, g5x_index=1), ("B",))
        self.assertIsNone(route); self.assertIn("Machine", reason)

    def test_non_switchable_machine_is_identity(self):
        # A trivkins mill has no kins pin at all: kins_type None means
        # identity, certainly — not unknown.
        self.assertEqual(touchoff_route(state(kins_switchable=False, kins_type=None), ("Z",)),
                         ("mdi", None))
        self.assertEqual(touchoff_route(state(kins_switchable=False, kins_type=None), ("A",)),
                         ("mdi", None))

    def test_non_switchable_g59_to_g59_3_linear_touchoff_is_mdi(self):
        # TWP-08a (review 2026-09-14): the reserved-row rule leaked onto every
        # machine — a plain trivkins mill runs no TWP remap, so G59..G59.3 are
        # ordinary fixtures there and a DRO touch-off into them is plain MDI.
        # The G54-only test above never exercised the reserved rows.
        for g in sorted(RESERVED_FIXTURES):
            for letters in (("X",), ("Z",), ("X", "Y", "Z")):
                self.assertEqual(touchoff_route(state(g5x_index=g), letters),
                                 ("mdi", None), (g, letters))

    def test_switchable_non_twp_machine_admits_reserved_fixtures(self):
        # A TCP trunnion (xyzac-trt, switchkins) is switchable but runs no TWP
        # stack either: nothing rewrites its G59 rows, so they are the
        # operator's. Capability, not switchability, reserves the rows.
        for g in sorted(RESERVED_FIXTURES):
            s = state(kins_switchable=True, kins_type=0, twp_capable=False, g5x_index=g)
            self.assertEqual(touchoff_route(s, ("Z",)), ("mdi", None), g)

    def test_switchable_machine_with_unknown_kins_refuses(self):
        route, reason = touchoff_route(self.twp(kins_type=None), ("Z",))
        self.assertIsNone(route); self.assertIn("unknown", reason)

    # ---- TCP ----
    def test_tcp_linear_at_datum_allowed(self):
        self.assertEqual(touchoff_route(self.twp(kins_type=1, a_at_zero=True), ("Z",)), ("mdi", None))

    def test_tcp_tilted_table_refused(self):
        # The remap's to_storage_frame admits kins 1 only at A=0; the UI
        # refuses where the remap would, not three steps later.
        route, reason = touchoff_route(self.twp(kins_type=1, a_at_zero=False), ("Z",))
        self.assertIsNone(route); self.assertIn("A at 0", reason)

    def test_tcp_reserved_rows_refused(self):
        route, _ = touchoff_route(self.twp(kins_type=1, g5x_index=6), ("Z",))
        self.assertIsNone(route)

    # ---- inputs ----
    def test_unknown_letter_and_empty(self):
        self.assertIsNone(touchoff_route(self.twp(), ("Q",))[0])
        self.assertIsNone(touchoff_route(self.twp(), ())[0])
        self.assertIsNone(touchoff_route(self.twp(g5x_index=None), ("Z",))[0])

    # ---- the gates are the route ----
    def test_gates_follow_the_route(self):
        cases = [
            self.twp(), self.twp(g5x_index=6), self.twp(kins_type=1),
            self.twp(kins_type=1, a_at_zero=False),
            self.twp(kins_type=2, g5x_index=6, twp_active=True),
            self.twp(kins_type=2, g5x_index=6, twp_active=False),
            self.twp(kins_type=None), state(),
        ]
        for s in cases:
            p = evaluate_permissions(s)
            self.assertEqual(p["touchoff"], touchoff_route(s, ("X",))[0] is not None, s)
            self.assertEqual(p["touchoffRotary"], touchoff_route(s, ("A",))[0] is not None, s)

    def test_gates_inherit_probe(self):
        for over in (dict(is_homed=False), dict(eoffset_enabled=True),
                     dict(is_idle=False, is_running=True), dict(armed=False)):
            p = evaluate_permissions(state(**over))
            self.assertFalse(p["touchoff"], over)
            self.assertFalse(p["touchoffRotary"], over)

    def test_bare_state_closes_touchoff(self):
        # Defaults: switchable + unknown kins + unknown fixture = closed.
        bare = MachineState(armed=True, is_estop=False, is_enabled=True, is_homed=True,
                            is_idle=True, is_running=False, is_paused=False,
                            eoffset_enabled=False)
        p = evaluate_permissions(bare)
        self.assertFalse(p["touchoff"]); self.assertFalse(p["touchoffRotary"])

    def test_touchoff_command_is_gated_on_touchoff(self):
        self.assertEqual(COMMAND_GATES["touchoff"], "touchoff")
        self.assertIsNone(check_command("touchoff", state()))
        self.assertIsNotNone(check_command("touchoff", self.twp(g5x_index=6)))


class TestTwpCapture(unittest.TestCase):
    """twp_capture_check — the Capture-plane admission rule (2026-08-31).
    The `twpCapture` gate is defined through the check; the last test pins
    that they can never disagree."""

    def _capture_state(self, **over):
        base = dict(kins_switchable=True, twp_capable=True, kins_type=0, g5x_index=1,
                    twp_defined=False, rotary_offsets_clean=True,
                    g92_xyz_clean=True)
        base.update(over)
        return state(**base)

    def test_switchable_non_twp_machine_cannot_capture(self):
        # A TCP trunnion is switchable but has no G68.2 / G53.x remap: the
        # button must not exist there, and the gate says why (TWP-08b).
        reason = twp_capture_check(self._capture_state(twp_capable=False))
        self.assertIsNotNone(reason); self.assertIn("No plane capture", reason)

    def test_defaults_are_closed(self):
        # A builder that forgets the capture fields gets a refusal, never an
        # open gate (rotary_offsets_clean / g92_xyz_clean default False).
        s = state(kins_switchable=True, kins_type=0, g5x_index=1)
        self.assertIsNotNone(twp_capture_check(s))

    def test_happy_g54_identity(self):
        self.assertIsNone(twp_capture_check(self._capture_state()))

    def test_happy_from_tcp_any_table_angle(self):
        # The stated workflow: align in the TCP jog frame, tip on the face.
        # No A=0 rule — g683 converts a live tilt into the table frame itself.
        self.assertIsNone(twp_capture_check(
            self._capture_state(kins_type=1, a_at_zero=False)))

    def test_happy_from_dead_tool_kins(self):
        # TOOL kins without a plane (the limbo state): G69 normalizes.
        self.assertIsNone(twp_capture_check(self._capture_state(kins_type=2)))

    def test_refuses_non_switchable_machine(self):
        # A plain mill: neither switchable nor TWP-capable.
        self.assertIn("No plane capture",
                      twp_capture_check(self._capture_state(kins_switchable=False,
                                                            twp_capable=False)))

    def test_refuses_unknown_kins(self):
        self.assertIn("unknown",
                      twp_capture_check(self._capture_state(kins_type=None)))

    def test_refuses_unknown_fixture(self):
        self.assertIn("unknown",
                      twp_capture_check(self._capture_state(g5x_index=None)))

    def test_refuses_plane_already_defined(self):
        # User decision 2026-08-31: refuse, never silently discard.
        r = twp_capture_check(self._capture_state(twp_defined=True))
        self.assertIn("Clear plane", r)

    def test_refuses_g55(self):
        # G69 inside the sub FORCES G54 — starting from G55 would silently
        # switch the datum fixture, so it must refuse above the sub.
        r = twp_capture_check(self._capture_state(g5x_index=2))
        self.assertIn("G54", r)

    def test_refuses_reserved_fixture(self):
        self.assertIsNotNone(twp_capture_check(self._capture_state(g5x_index=6)))

    def test_refuses_rotary_offsets(self):
        r = twp_capture_check(self._capture_state(rotary_offsets_clean=False))
        self.assertIn("Rotary offset", r)

    def test_refuses_g92_xyz(self):
        r = twp_capture_check(self._capture_state(g92_xyz_clean=False))
        self.assertIn("G92", r)

    def test_gate_and_check_agree(self):
        # The twpCapture gate must be exactly `probe`-tier + the check.
        for s in (self._capture_state(),
                  self._capture_state(twp_defined=True),
                  self._capture_state(g5x_index=2),
                  self._capture_state(kins_type=None),
                  self._capture_state(rotary_offsets_clean=False),
                  state()):
            perms = evaluate_permissions(s)
            self.assertEqual(perms["twpCapture"],
                             perms["probe"] and twp_capture_check(s) is None,
                             f"gate/check disagree for {s}")


class TestSingleSource(unittest.TestCase):
    """#6: the decision (evaluate_permissions) and the deny message
    (check_command) both derive from GATE_REQUIREMENTS — no parallel chain."""

    def test_every_command_gate_has_requirements(self):
        # check_command indexes GATE_REQUIREMENTS[gate]; a missing entry would
        # KeyError at runtime.
        for cmd, gate in COMMAND_GATES.items():
            self.assertIn(gate, GATE_REQUIREMENTS, f"{cmd!r} -> {gate!r} missing")

    def test_evaluate_permissions_keys_match_requirements(self):
        self.assertEqual(set(evaluate_permissions(state()).keys()),
                         set(GATE_REQUIREMENTS.keys()))

    def test_disarmed_denies_with_first_requirement_message(self):
        # Every gated command denies when disarmed, reporting the table's first
        # requirement message; 'always' commands are never denied.
        # The stops need no arm (button gates BG-08 / BG-18): Abort is as
        # unconditional as E-Stop; Pause and the spindle stop judge the state.
        from command_policy import STATELESS_GATES
        stops_by_state = {"pause", "spindleStop"}
        for cmd, gate in COMMAND_GATES.items():
            r = check_command(cmd, state(armed=False))
            if gate in STATELESS_GATES:
                self.assertIsNone(r, f"{cmd!r} should be unconditional")
            elif gate in stops_by_state:
                self.assertNotEqual(r, "Not armed — press Arm", f"{cmd!r} is a stop")
            else:
                self.assertEqual(r, "Not armed — press Arm", f"{cmd!r}")

    def test_deny_message_names_a_genuinely_unmet_requirement(self):
        # For a denied command, the returned message must be one of that gate's
        # requirement messages (so the message can't drift from the decision).
        denied = check_command("set_wcs", state(eoffset_enabled=True))  # probe gate
        msgs = [m for _ok, m in GATE_REQUIREMENTS["probe"]]
        self.assertIn(denied, msgs)


class TestPayloadSchema(unittest.TestCase):
    """#27: bounds come from what the machine declares, not from literals."""

    LIM = MachineLimits(
        n_axes=5, n_joints=5, max_jog_velocity=50.0, max_spindle_speed=3000.0,
        max_feed_override=1.5, min_spindle_override=0.5, max_spindle_override=1.2,
        max_linear_velocity=100.0, declared_vars=frozenset({3014, 3100, 3101, 5221}),
    )

    def _reject(self, cmd, payload):
        with self.assertRaises(ValueError) as cm:
            validate_payload(cmd, payload, self.LIM)
        return str(cm.exception)

    # ---- the holes this table exists to close ----

    def test_infinite_wcs_word_rejected(self):
        # Shipped `G10 L2 P1 Xinf` into the MDI before #27.
        self.assertIn("finite", self._reject("set_wcs", {"target": "G54", "x": float("inf")}))
        self.assertIn("finite", self._reject("set_wcs", {"target": "G54", "r": float("nan")}))

    def test_renumber_bounds_both_numbers_the_ui_sends(self):
        # Test strategy step 2: the schema bounded a `new_number` the UI never
        # sends; `old_tool_number` had no bound, pocket and diameter none for a
        # renumber (save and add bound them). Both numbers, pocket, diameter.
        ok = {"old_tool_number": 5, "tool_number": 7, "pocket": 7, "diameter": 6.0, "expected": _TOOL_EXPECT}
        self.assertEqual(validate_payload("renumber_tool", ok, self.LIM), {})
        for field, bad in (("old_tool_number", -1), ("old_tool_number", 10 ** 9), ("tool_number", -2),
                           ("pocket", 10 ** 9), ("diameter", -1.0)):
            self.assertIn(field, self._reject("renumber_tool", {**ok, field: bad}), (field, bad))

    def test_a_tool_edit_carries_the_row_it_was_opened_on(self):
        # P4-2 (Codex MT433-01): save and renumber name the row state — required,
        # exactly its keys, the table's two strings, the edited fields exactly,
        # each null, a finite number or a short string
        import copy
        from command_policy import TOOL_EDIT_FIELDS
        for cmd, base in (("save_tool", {"tool_number": 5}), ("renumber_tool", {"old_tool_number": 5, "tool_number": 6})):
            with self.subTest(cmd=cmd):
                self.assertEqual(validate_payload(cmd, {**base, "expected": _TOOL_EXPECT}, self.LIM), {})
                self.assertIn("expected", self._reject(cmd, base))
                bad = []
                for mutate in (lambda e: e.pop("tool"), lambda e: e.update(extra=1),
                               lambda e: e["table"].pop("instance"), lambda e: e["table"].update(path=5),
                               lambda e: e["fields"].pop("Z"), lambda e: e["fields"].update(X=1.0),
                               lambda e: e["fields"].update(Z=True), lambda e: e["fields"].update(Z=[1]),
                               lambda e: e["fields"].update(remark="x" * 256), lambda e: e.update(tool=-1)):
                    e = copy.deepcopy(_TOOL_EXPECT)
                    mutate(e)
                    bad.append(self._reject(cmd, {**base, "expected": e}))
                self.assertTrue(all("expected" in b for b in bad), bad)
                e = copy.deepcopy(_TOOL_EXPECT)
                e["fields"].update(Z=-42.5, type="flat", flutes=None)
                self.assertEqual(validate_payload(cmd, {**base, "expected": e}, self.LIM), {})
        self.assertEqual(set(_TOOL_EXPECT["fields"]), set(TOOL_EDIT_FIELDS))

    def test_axis_and_joint_indices_bounded_by_the_machine(self):
        self.assertIn("maximum 4", self._reject("jog_cont", {"axis": 7, "vel": 1.0}))
        self.assertIn("maximum 4", self._reject("home", {"axis": 99}))
        # package 3a (R363 N8, F-HOME): "all" is home_all alone — -1 and the
        # retired joint field are refused
        self.assertIn("minimum 0", self._reject("home", {"axis": -1}))
        self.assertIn("retired", self._reject("home", {"axis": 0, "joint": -1}))

    def test_jog_multi_axes_list_is_capped(self):
        # Each entry issues a CMD.jog under the command lock — an uncapped list
        # is an unbounded loop holding it.
        self.assertIn("maximum", self._reject("jog_cont_multi", {"axes": [0] * 10_000}))

    def test_mdi_length_rejected_not_truncated(self):
        msg = self._reject("mdi", {"text": "G1 X1 " * 60})
        self.assertIn("LinuxCNC takes 254", msg)        # refused, never cut: bytes since R366 VM-I11, 254 since R367

    def test_compensation_method_is_a_closed_set(self):
        self.assertIn("not one of", self._reject("set_compensation_method", {"method": 9}))
        self.assertEqual(validate_payload("set_compensation_method", {"method": 1}, self.LIM), {})

    # ---- continuous inputs clamp and report; structural ones reject ----

    def test_override_clamped_to_ini_ceiling_not_a_literal(self):
        # The handler hardcoded 2.0; this machine's builder declared 1.5.
        self.assertEqual(validate_payload("set_feed_override", {"scale": 2.0}, self.LIM),
                         {"scale": 1.5})

    def test_negative_spindle_speed_clamps_to_zero_not_reverse(self):
        self.assertEqual(validate_payload("spindle_forward", {"speed": -500}, self.LIM),
                         {"speed": 0})

    def test_jog_velocity_is_SIGNED_and_must_survive_the_clamp(self):
        # Regression: this schema originally declared jog `vel` with lo=0,
        # reading it as an unsigned slider. It is not — the UI sends
        # `vel = v * dir`, and for jog_cont the SIGN IS THE DIRECTION (the
        # handler passes it to CMD.jog unabs'd). Clamping at 0 turned every
        # negative jog into vel 0: the button moved nothing, and since
        # continuous values clamp silently it reported nothing either. Every
        # axis, both jog modes, every machine.
        #
        # Contrast the spindle case directly above, where lo=0 is CORRECT
        # because a negative speed there is a direction error, not a sign.
        for cmd, extra in (("jog_cont", {}), ("jog_incr", {"distance": 1.0})):
            self.assertEqual(
                validate_payload(cmd, {"axis": 0, "vel": -10.0, **extra}, self.LIM), {},
                f"{cmd}: an in-range NEGATIVE jog velocity must pass untouched")
            # The magnitude is still bounded — symmetrically.
            self.assertEqual(
                validate_payload(cmd, {"axis": 0, "vel": -999.0, **extra}, self.LIM),
                {"vel": -50.0},
                f"{cmd}: over-speed clamps to -max, preserving direction")
            self.assertEqual(
                validate_payload(cmd, {"axis": 0, "vel": 999.0, **extra}, self.LIM),
                {"vel": 50.0})

    def test_contradictory_bounds_refuse_and_never_clamp(self):
        """Codex R752 MT-I215: a negative ceiling mirrored into a floor above
        it turned +50 into -7. No bound that contradicts itself moves a value;
        a stop under one is widened, never refused."""
        for ceiling in (-7.0, float("nan")):
            lim = MachineLimits(n_axes=3, n_joints=3, max_jog_velocity=ceiling, max_spindle_speed=ceiling)
            for cmd, msg in (("jog_cont", {"axis": 0, "vel": 50.0}), ("jog_cont", {"axis": 0, "vel": -50.0}),
                             ("spindle_forward", {"speed": 500})):
                with self.subTest(ceiling=ceiling, cmd=cmd), self.assertRaisesRegex(ValueError, "no usable limit"):
                    validate_payload(cmd, msg, lim)
            change = {"lease": 1, "stop": [0], "axes": [{"axis": 1, "vel": 50.0}]}
            _out, fault, _all = command_policy.widen_stop("jog_change", change, lim)   # a fault: it ends its gesture
            self.assertIn("no usable limit", fault or "")
            self.assertEqual(command_policy.widen_stop("jog_stop", {"axis": 0}, lim)[1:], (None, False))

    def test_in_range_values_are_left_alone(self):
        self.assertEqual(validate_payload("set_feed_override", {"scale": 1.2}, self.LIM), {})
        self.assertEqual(validate_payload("jog_cont", {"axis": 2, "vel": 10.0}, self.LIM), {})

    def test_absent_fields_are_not_invented(self):
        # The schema fabricates no value: a REQUIRED field missing or null is
        # refused (package 3a, R363 — the handler defaults acted: Home All, the
        # active offset zeroed); an OPTIONAL one left out stays out.
        self.assertIn("missing", self._reject("jog_cont", {}))
        self.assertIn("null", self._reject("mdi", {"text": None}))
        self.assertEqual(validate_payload("mdi", {"text": "G0 X1"}, self.LIM), {})

    def test_unschemad_command_passes_through(self):
        # An unknown EXTRA field is not judged (N8); an unknown COMMAND is
        # refused (every gated command has an entry, package 3a N1).
        self.assertEqual(validate_payload("estop", {"anything": 1}, self.LIM), {})
        self.assertIn("unknown command", self._reject("no_such_command", {}))

    # ---- touchoff: letters structural, values finite ----

    def test_touchoff_expect_is_schemad(self):
        # U-03: the expected target rides the payload; only its two keys,
        # int or null.
        self.assertEqual(validate_payload("touchoff", {"axes": {"Z": 0.0},
                                                       "expect": {"kins_type": 2, "g5x_index": 6}}, self.LIM), {})
        self.assertEqual(validate_payload("touchoff", {"axes": {"Z": 0.0},
                                                       "expect": {"kins_type": None, "g5x_index": None}}, self.LIM), {})
        self.assertIn("must name exactly",
                      self._reject("touchoff", {"axes": {"Z": 0.0}, "expect": {"mode": 2}}))
        self.assertIn("must be a mapping", self._reject("touchoff", {"axes": {"Z": 0.0}, "expect": [2, 6]}))
        self.assertIn("integer", self._reject("touchoff", {"axes": {"Z": 0.0},
                                                          "expect": {"kins_type": 1.5, "g5x_index": None}}))

    def test_touchoff_target_text(self):
        from command_policy import touchoff_target_text
        self.assertEqual(touchoff_target_text(2, 6), "Plane · G59")
        self.assertEqual(touchoff_target_text(0, 1), "Machine · G54")
        self.assertEqual(touchoff_target_text(None, 1), "G54")
        self.assertEqual(touchoff_target_text(None, None), "unknown")
        self.assertEqual(touchoff_target_text(1, 9), "TCP · G59.3")

    def test_touchoff_axes_map(self):
        self.assertEqual(validate_payload("touchoff", {"axes": {"Z": 0.0, "x": 12.5}}, self.LIM), {})
        self.assertIn("not an axis letter", self._reject("touchoff", {"axes": {"Q": 1.0}}))
        self.assertIn("finite", self._reject("touchoff", {"axes": {"Z": float("nan")}}))
        self.assertIn("non-empty", self._reject("touchoff", {"axes": {}}))
        self.assertIn("non-empty", self._reject("touchoff", {"axes": [1, 2]}))

    # ---- set_params: machine-declared, system space denied (VarNumbers in every purpose set) ----

    def test_system_parameter_space_denied_even_when_declared(self):
        # 5221 IS in this machine's var file (WCS offsets are persistent) and
        # must still be refused — G10 L2 owns it.
        msg = self._reject("set_params", {"sets": {"toolsetter": {"5221": 1.0}}})
        self.assertIn("reserved system parameter space", msg)
        self.assertIn("reserved", self._reject("set_params", {"sets": {"toolsetter": {"5": 1.0}}}))

    def test_undeclared_var_rejected_with_actionable_message(self):
        msg = self._reject("set_params", {"sets": {"toolsetter": {"3200": 1.0}}})
        self.assertIn("not in this machine's var file", msg)

    def test_declared_probe_var_accepted(self):
        self.assertEqual(
            validate_payload("set_params", {"sets": {"toolsetter": {"3100": 10.0, "3014": 99}}}, self.LIM),
            {})

    def test_unreadable_var_file_still_denies_system_space(self):
        # declared_vars=None (var file unreadable): the machine-declared check
        # cannot run, but the system-range deny is unconditional.
        lim = MachineLimits(declared_vars=None)
        with self.assertRaises(ValueError):
            validate_payload("set_params", {"sets": {"toolsetter": {"5221": 1.0}}}, lim)
        self.assertEqual(validate_payload("set_params", {"sets": {"toolsetter": {"3200": 1.0}}}, lim), {})

    # ---- the table itself ----

    def test_no_stale_schema_entries(self):
        for cmd in COMMAND_SCHEMA:
            self.assertIn(cmd, ALL_HANDLED_COMMANDS, f"schema for unhandled {cmd!r}")

    def test_schema_commands_are_gated(self):
        # A bounds-checked command that nothing authorizes would be a gap —
        # but a read-only query (no gate by design) has its entry too since
        # package 3a: two of them reach the handlers after the check (R366).
        for cmd in COMMAND_SCHEMA:
            self.assertTrue(cmd in COMMAND_GATES or cmd in READ_ONLY_COMMANDS,
                            f"{cmd!r} has bounds but no gate and is no read-only query")

    def test_undeclared_bounds_degrade_to_type_check_only(self):
        # An INI that declares nothing must not crash the pass or invent limits.
        empty = MachineLimits()
        self.assertEqual(validate_payload("jog_cont", {"axis": 3, "vel": 1e6}, empty), {})
        self.assertIn("finite", str(self._reject_with("set_wcs", {"target": "G54", "x": float("inf")}, empty)))

    def _reject_with(self, cmd, payload, limits):
        with self.assertRaises(ValueError) as cm:
            validate_payload(cmd, payload, limits)
        return cm.exception


class TestNoBarePayloadCasts(unittest.TestCase):
    """#9: every numeric coercion of a websocket command field must go through
    finite_int/finite_float (which reject NaN/Inf/missing/out-of-range and feed
    the bounded-error dispatch boundary). A bare int(msg...)/float(msg...)
    reintroduces the OverflowError + silent-Inf hazards this branch closed —
    fail if one slips back in. finite_int/finite_float are NOT matched (no word
    boundary before 'int'/'float' in 'finite_int'/'finite_float')."""

    def test_no_bare_int_or_float_on_command_payload(self):
        src = _gateway_src()
        bad = re.findall(r"\b(?:int|float)\((?:msg|entry)\b", src)
        self.assertEqual(bad, [], f"bare payload casts — use finite_int/finite_float: {bad}")

    def test_no_bare_cast_of_payload_derived_local(self):
        """The direct-cast check above only matches the literal names `msg` and
        `entry`, so a value laundered through a local escaped it:

            val = msg.get(axis)
            parts.append(f"{axis.upper()}{float(val):.6f}")   # shipped Xinf

        Three such sites existed (set_wcs twice, set_probe_vars — now set_params — once) and put
        `G10 L2 P1 Xinf` on the MDI and arbitrary `#N=inf` into the parameter
        file. Catch the shape: a bare cast of any short local inside the command
        dispatch, where every numeric coercion must be finite_*."""
        body = _dispatch_source()
        found = set(re.findall(
            r"[^_\w]((?:int|float)\([a-z_][a-z0-9_]{0,12})[\)\.,\[]", body))
        # Casts of values that are NOT payload-derived are legitimate. Naming
        # them keeps this honest rather than making the regex cleverer — adding
        # a name here is a claim that the value came from STAT or the INI, not
        # from the websocket.
        ALLOWED = {
            "int(raw",      # safe_get("tool_in_spindle") — from STAT
            "int(current",  # current tool/pocket read back from the tool table
        }
        self.assertEqual(
            sorted(found - ALLOWED), [],
            "bare cast of a payload-derived local inside the dispatch — use "
            "finite_int/finite_float, or add the name to ALLOWED with a reason")



class TestSemanticKins(unittest.TestCase):
    """semantic_kins — raw switchkins types resolved per kins FAMILY (TWP-08b,
    review 2026-09-14). The policy used to read raw 0 as identity on every
    switchable machine; on a plain xyzac-trt raw 0 is the world (TCP) kins."""

    def _trt(self, raw, idf):
        return state(kins_switchable=True, twp_capable=False, identity_first=idf,
                     kins_type=raw, g5x_index=1)

    def test_trt_without_identityfirst_raw0_is_world_raw1_is_identity(self):
        self.assertEqual(semantic_kins(self._trt(0, False)), 1)
        self.assertEqual(semantic_kins(self._trt(1, False)), 0)
        # G53 routines are admitted only under the ACTUAL identity mode.
        self.assertIsNotNone(machine_frame_required(self._trt(0, False)))
        self.assertIsNone(machine_frame_required(self._trt(1, False)))
        self.assertEqual(touchoff_route(self._trt(1, False), ("Z",)), ("mdi", None))

    def test_trt_identityfirst_unchanged(self):
        self.assertEqual(semantic_kins(self._trt(0, True)), 0)
        self.assertEqual(semantic_kins(self._trt(1, True)), 1)
        self.assertIsNone(machine_frame_required(self._trt(0, True)))
        self.assertIn("Machine frame only", machine_frame_required(self._trt(1, True)))

    def test_trsrn_raw_modes_pass_through(self):
        for raw in (0, 1, 2):
            self.assertEqual(
                semantic_kins(state(kins_switchable=True, twp_capable=True, kins_type=raw)), raw)

    def test_unsupported_type_refuses_everywhere_and_is_not_unknown(self):
        s = self._trt(2, True)   # userk on a trt: the policy has no rule for it
        self.assertEqual(semantic_kins(s), 3)
        for fn in (machine_frame_required, kins_runnable):
            msg = fn(s)
            self.assertIsNotNone(msg, fn.__name__)
            self.assertIn("unsupported", msg)
            self.assertNotIn("unknown", msg)
        route, reason = touchoff_route(s, ("Z",))
        self.assertIsNone(route); self.assertIn("unsupported", reason)
        lines, why = goto_zero_plan(s, 0.0, 25.0)
        self.assertIsNone(lines); self.assertIn("unsupported", why)
        # Unknown stays unknown — a different refusal.
        self.assertIsNone(semantic_kins(self._trt(None, True)))
        self.assertIn("unknown", machine_frame_required(self._trt(None, True)))

    def test_non_switchable_is_identity_regardless_of_raw(self):
        self.assertEqual(semantic_kins(state(kins_switchable=False, kins_type=None)), 0)
        self.assertEqual(semantic_kins(state(kins_switchable=False, kins_type=2)), 0)


class TestPlaneFrame(unittest.TestCase):
    """plane_frame_check / the planeFrame gate / set_kins_mode (TWP-04)."""

    def _s(self, **over):
        base = dict(kins_switchable=True, twp_capable=True, kins_type=0, g5x_index=1,
                    twp_defined=True, twp_active=True, twp_aligned=True)
        base.update(over)
        return state(**base)

    def test_plane_frame_needs_capability_definition_and_alignment(self):
        self.assertIsNone(plane_frame_check(self._s()))
        self.assertIn("No Plane frame", plane_frame_check(self._s(twp_capable=False)))
        self.assertIn("unknown", plane_frame_check(self._s(kins_type=None)))
        self.assertIn("No plane defined", plane_frame_check(self._s(twp_defined=False)))
        self.assertIn("Orient", plane_frame_check(self._s(twp_active=False)))
        self.assertIn("Orient", plane_frame_check(self._s(twp_aligned=False)))
        # A plain mill: the first rule, never a later one.
        self.assertIn("No Plane frame", plane_frame_check(state()))

    def test_gate_and_check_agree(self):
        for over in (dict(), dict(twp_capable=False), dict(kins_type=None),
                     dict(twp_defined=False), dict(twp_aligned=False),
                     dict(is_homed=False), dict(is_idle=False, is_running=True)):
            s = self._s(**over)
            open_ = evaluate_permissions(s)["planeFrame"]
            self.assertEqual(open_, plane_frame_check(s) is None and s.is_homed and s.is_idle, over)

    def test_set_kins_mode_is_gated_and_schemad(self):
        self.assertEqual(COMMAND_GATES["set_kins_mode"], "ready")
        self.assertIsNone(check_command("set_kins_mode", self._s()))
        self.assertIsNotNone(check_command("set_kins_mode", self._s(is_homed=False)))
        limits = MachineLimits()
        self.assertEqual(validate_payload("set_kins_mode", {"mode": 2}, limits), {})
        with self.assertRaises(ValueError):
            validate_payload("set_kins_mode", {"mode": 3}, limits)
        with self.assertRaises(ValueError):
            validate_payload("set_kins_mode", {"mode": "plane"}, limits)


class TestPermissionReasons(unittest.TestCase):
    """permission_reasons (U-06): every closed gate carries the reason a
    denied command under it would carry; open gates carry nothing."""

    def test_closed_gates_have_reasons_open_gates_none(self):
        for over in (dict(), dict(is_homed=False), dict(armed=False), dict(eoffset_enabled=True),
                     dict(kins_switchable=True, twp_capable=True, kins_type=1, g5x_index=1)):
            s = state(**over)
            perms = evaluate_permissions(s)
            reasons = permission_reasons(s)
            for gate, open_ in perms.items():
                if open_:
                    self.assertNotIn(gate, reasons, (over, gate))
                else:
                    self.assertTrue(reasons.get(gate), (over, gate))

    def test_reason_equals_the_denied_command_message(self):
        s = state(kins_switchable=True, twp_capable=True, kins_type=1, g5x_index=1)
        self.assertEqual(permission_reasons(s)["goZero"], check_command("go_to_zero", s))
        self.assertEqual(permission_reasons(s)["machineFrame"], check_command("tool_change", s))
        self.assertEqual(permission_reasons(s)["goZero"], "Machine frame and Plane only")
        s2 = state(is_homed=False)
        self.assertEqual(permission_reasons(s2)["ready"], check_command("mdi", s2))
        self.assertEqual(permission_reasons(s2)["ready"], "Not homed — press Home All")

if __name__ == "__main__":
    unittest.main()


class TestKinsRunnable(unittest.TestCase):
    """Cycle Start / run-from-line refuse a stranded Plane-kins state (2026-09-03)."""

    def _twp(self, **over):
        base = dict(kins_switchable=True, twp_capable=True, kins_type=2, twp_active=True, g5x_index=6,
                    twp_defined=True, twp_aligned=True)
        base.update(over)
        return state(**base)

    def test_plain_machine_and_identity_and_tcp_run(self):
        self.assertIsNone(kins_runnable(state()))
        self.assertIsNone(kins_runnable(self._twp(kins_type=0, g5x_index=1)))
        self.assertIsNone(kins_runnable(self._twp(kins_type=1, g5x_index=1)))

    def test_plane_kins_with_its_plane_and_g59_runs(self):
        self.assertIsNone(kins_runnable(self._twp()))
        self.assertTrue(evaluate_permissions(self._twp())["run"])

    def test_plane_kins_without_a_plane_refuses(self):
        r = kins_runnable(self._twp(twp_active=False, g5x_index=1))
        self.assertIn("without a plane", r)
        self.assertFalse(evaluate_permissions(self._twp(twp_active=False, g5x_index=1))["run"])

    def test_plane_kins_with_g54_selected_refuses_the_post_m2_state(self):
        # The live 2026-09-03 state: M2 restored G54, kins stayed 2, plane active.
        s = self._twp(g5x_index=1)
        r = kins_runnable(s)
        self.assertIn("without G59", r)
        self.assertIn("select Plane", r)
        p = evaluate_permissions(s)
        self.assertFalse(p["run"])
        self.assertTrue(p["ready"])   # MDI (M428/M430/G69) stays available to fix it

    def test_check_command_names_the_exact_reason(self):
        s = self._twp(g5x_index=1)
        self.assertIn("without G59", check_command("cycle_start", s))
        self.assertIn("without G59", check_command("auto_run", s))
        self.assertIsNone(check_command("cycle_start", self._twp()))

    def test_unknown_kins_type_on_a_switchable_machine_refuses(self):
        # None = reader stale: unknown is not identity (touchoff_route's rule).
        r = kins_runnable(self._twp(kins_type=None))
        self.assertIn("unknown", r)
        self.assertIsNone(kins_runnable(state(kins_switchable=False, kins_type=None)))


class TestMachineFrameAndGoZero(unittest.TestCase):
    """G53 routines need identity kins; → Zero is mode-aware (2026-09-03)."""

    def _twp(self, **over):
        base = dict(kins_switchable=True, twp_capable=True, kins_type=2, twp_active=True, g5x_index=6,
                    twp_defined=True, twp_aligned=True)
        base.update(over)
        return state(**base)

    def test_machine_frame_rule(self):
        self.assertIsNone(machine_frame_required(state()))                      # plain machine
        self.assertIsNone(machine_frame_required(self._twp(kins_type=0)))
        self.assertIn("Machine frame only", machine_frame_required(self._twp(kins_type=1)))
        self.assertIn("Machine frame only", machine_frame_required(self._twp()))
        self.assertIn("unknown", machine_frame_required(self._twp(kins_type=None)))
        p = evaluate_permissions(self._twp())
        self.assertFalse(p["machineFrame"]); self.assertTrue(p["ready"])
        self.assertIn("Machine frame", check_command("tool_change", self._twp()))

    def test_go_zero_machine_frame_uses_the_subroutine_at_the_stamp_angle(self):
        # unstamped → the documented A=0 rule
        self.assertEqual(goto_zero_plan(state(), 12.0, 25.0), (["O<go_to_zero> CALL [0.0000]"], None))
        self.assertEqual(goto_zero_plan(self._twp(kins_type=0), None, 25.0), (["O<go_to_zero> CALL [0.0000]"], None))
        # stamped at A 20 in identity → the table goes back to 20 before X/Y
        lines, why = goto_zero_plan(self._twp(kins_type=0), None, 25.0, stamp={"kins": 0.0, "a": 20.0})
        self.assertIsNone(why)
        self.assertEqual(lines, ["O<go_to_zero> CALL [20.0000]"])
        self.assertEqual(goto_zero_plan(state(), 0.0, 25.0, stamp={"kins": 0, "a": -15.42})[0],
                         ["O<go_to_zero> CALL [-15.4200]"])

    def test_go_zero_refuses_a_fixture_stamped_under_another_kins(self):
        _, why = goto_zero_plan(self._twp(kins_type=0), None, 25.0, stamp={"kins": 1.0, "a": 0.0})
        self.assertIn("TCP", why)
        _, why = goto_zero_plan(self._twp(kins_type=0), None, 25.0, stamp={"kins": 2.0, "a": 0.0})
        self.assertIn("Plane", why)
        _, why = goto_zero_plan(state(), 0.0, 25.0, stamp={"kins": "x", "a": 1.0})
        self.assertIn("unreadable", why)

    def test_go_zero_plane_calls_the_modal_safe_sub_with_clearance_and_units(self):
        # TWP-01: bare `G0 Z25` / `G0 X0 Y0` MDI inherited G91/G20 from the
        # caller. The Plane branch is now ONE o-call; the sub owns G90 and the
        # units (M73 restores the caller's) and reads the live plane Z itself.
        lines, why = goto_zero_plan(self._twp(), None, 25.0, metric=True)
        self.assertIsNone(why)
        self.assertEqual(lines, ["O<twp_goto_zero> CALL [25.0000] [1]"])
        lines, _ = goto_zero_plan(self._twp(), 100.0, 1.0, metric=False)
        self.assertEqual(lines, ["O<twp_goto_zero> CALL [1.0000] [0]"])
        # never a raw G0, never a rotary word
        self.assertFalse(any(l.startswith("G0") for l in lines))
        self.assertFalse(any(ch in " ".join(lines).replace("CALL", "") for ch in "ABC"))
        # the status snapshot's Z is no longer an input
        self.assertEqual(goto_zero_plan(self._twp(), -5.0, 25.0)[0],
                         goto_zero_plan(self._twp(), None, 25.0)[0])

    def test_go_zero_plane_refuses_when_head_not_aligned(self):
        # TWP-04: the retract is "along the tool axis" only while the head
        # still points where the last orient put it. Unknown is closed too.
        lines, why = goto_zero_plan(self._twp(twp_aligned=False), None, 25.0)
        self.assertIsNone(lines); self.assertIn("Orient", why)
        self.assertFalse(evaluate_permissions(self._twp(twp_aligned=False))["goZero"])
        self.assertIn("Orient", check_command("go_to_zero", self._twp(twp_aligned=False)))

    def test_go_zero_refusals(self):
        self.assertEqual(goto_zero_plan(self._twp(kins_type=1), 0.0, 25.0)[1], "Machine frame and Plane only")
        self.assertIn("select Plane", goto_zero_plan(self._twp(g5x_index=1), 0.0, 25.0)[1])
        self.assertIn("Plane", goto_zero_plan(self._twp(twp_active=False), 0.0, 25.0)[1])
        self.assertIn("unknown", goto_zero_plan(self._twp(kins_type=None), 0.0, 25.0)[1])
        self.assertIn("clearance", goto_zero_plan(self._twp(), None, float("nan"))[1])
        p = evaluate_permissions(self._twp(kins_type=1))
        self.assertFalse(p["goZero"])
        self.assertTrue(evaluate_permissions(self._twp())["goZero"])
        self.assertEqual(check_command("go_to_zero", self._twp(kins_type=1)), "Machine frame and Plane only")


class TestTouchoffExpectCheck(unittest.TestCase):
    """R-02 (implementation review 2026-09-15): the pure half of the
    write-boundary target check. The handler runs it twice — on the published
    snapshot and on state polled from the controller — so the rule itself
    lives in one tested place."""

    def _s(self, **over):
        return state(**over)

    def test_no_expectation_is_never_a_refusal(self):
        for e in (None, {}, "nonsense", 7):
            self.assertIsNone(touchoff_expect_check(self._s(kins_type=0, g5x_index=1), e))

    def test_matching_target_passes(self):
        s = self._s(kins_type=0, g5x_index=1)
        self.assertIsNone(touchoff_expect_check(s, {"kins_type": 0, "g5x_index": 1}))

    def test_fixture_change_is_refused_and_names_both_targets(self):
        s = self._s(kins_type=0, g5x_index=2)
        why = touchoff_expect_check(s, {"kins_type": 0, "g5x_index": 1})
        self.assertIsNotNone(why)
        self.assertIn("Machine · G54", why)
        self.assertIn("Machine · G55", why)

    def test_kins_change_is_refused(self):
        s = self._s(kins_type=2, g5x_index=6)
        why = touchoff_expect_check(s, {"kins_type": 0, "g5x_index": 6})
        self.assertIsNotNone(why)
        self.assertIn("Plane · G59", why)

    def test_a_partial_expectation_checks_only_what_it_names(self):
        s = self._s(kins_type=1, g5x_index=1)
        self.assertIsNone(touchoff_expect_check(s, {"g5x_index": 1}))
        self.assertIsNotNone(touchoff_expect_check(s, {"kins_type": 0}))

    def test_unknown_live_field_refuses_rather_than_assuming(self):
        s = self._s(kins_type=None, g5x_index=None)
        self.assertIsNotNone(touchoff_expect_check(s, {"kins_type": 0}))
        self.assertIsNotNone(touchoff_expect_check(s, {"g5x_index": 1}))


class TestRawKinsForSemantic(unittest.TestCase):
    """R-01: the inverse of semantic_kins. The operator picks a FRAME; the
    pin carries a raw type whose meaning is per-family."""

    def test_twp_stack_is_identity_tcp_tool_in_order(self):
        self.assertEqual([raw_kins_for_semantic(s, True, False) for s in (0, 1, 2)], [0, 1, 2])
        # identity_first is a non-trsrn flag and must not disturb the stack
        self.assertEqual([raw_kins_for_semantic(s, True, True) for s in (0, 1, 2)], [0, 1, 2])

    def test_trt_with_identityfirst_has_raw_0_as_identity(self):
        # xyzac-trt-kins.c switchkinsSetup: "switchkins-type 0 is IDENTITY"
        self.assertEqual(raw_kins_for_semantic(0, False, True), 0)
        self.assertEqual(raw_kins_for_semantic(1, False, True), 1)

    def test_trt_without_identityfirst_has_raw_0_as_the_world_kins(self):
        self.assertEqual(raw_kins_for_semantic(0, False, False), 1)
        self.assertEqual(raw_kins_for_semantic(1, False, False), 0)

    def test_plane_exists_only_on_the_twp_stack(self):
        self.assertIsNone(raw_kins_for_semantic(2, False, True))
        self.assertIsNone(raw_kins_for_semantic(2, False, False))

    def test_an_unknown_semantic_mode_is_none(self):
        for s in (-1, 3, 7):
            self.assertIsNone(raw_kins_for_semantic(s, True, False))

    def test_round_trips_with_semantic_kins_on_every_family(self):
        for twp in (False, True):
            for ident in (False, True):
                for sem in (0, 1, 2):
                    raw = raw_kins_for_semantic(sem, twp, ident)
                    if raw is None:
                        continue
                    s = state(kins_switchable=True, twp_capable=twp,
                              identity_first=ident, kins_type=raw)
                    self.assertEqual(semantic_kins(s), sem,
                                     f"twp={twp} identity_first={ident} semantic={sem}")


class TestKinsModeCommands(unittest.TestCase):
    """The scrape that turns a machine's own remaps into {raw type: M-code}
    (gateway_util, pure — the file reads are the caller's)."""

    TWP = {   # examples/sim_config/twp/remap_subs
        "428remap": "o<428remap> sub\n  #<kinstype> = 0        ; identity\n",
        "429remap": "o<429remap> sub\n  #<kinstype> = 1        ; TCP\n",
        "430remap": "o<430remap> sub\n  #<kinstype> = 2        ; TOOL\n",
    }
    TRT = {   # examples/sim_config/remap_subs — the opposite convention
        "428remap": ";M428 by remap: kinstype==1\n  #<kinstype> = 1\n",
        "429remap": ";M429 by remap: kinstype==0\n  #<kinstype> = 0\n",
        "430remap": "  #<kinstype> = 2\n",
    }
    LINES = ["M428 modalgroup=10 ngc=428remap",
             "M429 modalgroup=10 ngc=429remap",
             "M430 modalgroup=10 ngc=430remap",
             "M530 modalgroup=10 python=g53x_core",
             "G68.2 modalgroup=1 argspec=pqxyzijkr python=g682"]

    def test_the_two_shipped_conventions_come_out_opposite(self):
        self.assertEqual(kins_mode_commands(self.LINES, self.TWP.get),
                         {0: "M428", 1: "M429", 2: "M430"})
        self.assertEqual(kins_mode_commands(self.LINES, self.TRT.get),
                         {1: "M428", 0: "M429", 2: "M430"})

    def test_python_remaps_and_g_codes_contribute_nothing(self):
        self.assertEqual(kins_mode_commands(["M530 modalgroup=10 python=g53x_core",
                                             "G68.2 modalgroup=1 python=g682"], self.TWP.get),
                         {})

    def test_an_unreadable_or_silent_sub_is_simply_not_a_mapping(self):
        self.assertEqual(kins_mode_commands(self.LINES, lambda _n: None), {})
        self.assertEqual(kins_mode_commands(self.LINES, lambda _n: "o<x> sub\nM2\n"), {})

        def _boom(_n):
            raise OSError("unreadable")
        self.assertEqual(kins_mode_commands(self.LINES, _boom), {})

    def test_the_first_m_code_claiming_a_type_wins(self):
        src = {"a": "#<kinstype> = 0", "b": "#<kinstype> = 0"}
        self.assertEqual(kins_mode_commands(["M428 ngc=a", "M429 ngc=b"], src.get),
                         {0: "M428"})

    def test_no_remaps_at_all_is_an_empty_map_not_a_default(self):
        self.assertEqual(kins_mode_commands([], self.TWP.get), {})
        self.assertEqual(kins_mode_commands(None, self.TWP.get), {})


class TestShippedRemapsDeclareTheirKinsTypes(unittest.TestCase):
    """The scrape against the ACTUAL shipped remap files — the review's
    observation, as a test: the two configurations really do disagree."""

    def _cmds(self, subdir):
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                            "examples", "sim_config", subdir, "remap_subs")

        def _source(name):
            path = os.path.join(root, name + ".ngc")
            if not os.path.isfile(path):
                return None
            with open(path, encoding="utf-8", errors="replace") as fh:
                return fh.read()
        lines = ["M428 modalgroup=10 ngc=428remap",
                 "M429 modalgroup=10 ngc=429remap",
                 "M430 modalgroup=10 ngc=430remap"]
        return kins_mode_commands(lines, _source)

    def test_the_twp_fork_selects_identity_with_m428(self):
        self.assertEqual(self._cmds("twp"), {0: "M428", 1: "M429", 2: "M430"})

    def test_the_tcp_trunnion_selects_its_world_kins_with_m428(self):
        self.assertEqual(self._cmds("."), {1: "M428", 0: "M429", 2: "M430"})


class TestReasonLength(unittest.TestCase):
    """Every operator reason is short — "why — what to do" in at most
    REASON_MAX_CHARS (design wave D1 live look, operator: "a short info why,
    not an abstract"). The reasons are what a dimmed control says at the
    touch and what a denied command replies; a sweep over random machine
    states reaches every rule, every composite branch (touch-off route,
    → Zero plan, runnable, machine frame) and the stamp refusals."""

    def test_every_reason_fits_the_cap(self):
        import dataclasses, random
        import command_policy as cp
        rng = random.Random(20260924)
        seen = {}
        fields = dataclasses.fields(MachineState)
        for _ in range(20000):
            kw = {}
            for f in fields:
                if f.name == "kins_type":
                    kw[f.name] = rng.choice([None, 0, 1, 2, 3])
                elif f.name == "g5x_index":
                    kw[f.name] = rng.choice([None, 1, 2, 6, 7])
                else:
                    kw[f.name] = rng.random() < 0.5
            s = MachineState(**kw)
            texts = list(permission_reasons(s).values())
            texts += [cp.touchoff_route(s, (l,))[1] for l in ("X", "A")]
            texts += [cp.kins_runnable(s), cp.machine_frame_required(s),
                      plane_frame_check(s), twp_capture_check(s)]
            for stamp in (None, {"kins": 1, "a": 0}, {"kins": 2, "a": 0}, {"kins": "x"}):
                texts.append(cp.goto_zero_plan(s, 0.0, 5.0, stamp)[1])
            for t in texts:
                if t:
                    seen.setdefault(t, s)
        too_long = sorted(t for t in seen if len(t) > cp.REASON_MAX_CHARS)
        self.assertEqual(too_long, [], "reasons over the cap")
        # the sweep really reached the composite branches
        self.assertGreater(len(seen), 30, sorted(seen))


class TestG30CaptureStandstill(unittest.TestCase):
    """G30 Capture takes the CURRENT position (Codex R25 OP-I02): machineFrame
    AND the machine stands — an idle interpreter is no standstill (a manual
    jog keeps INTERP_IDLE); an unreadable motion state refuses."""

    def test_motion_still_of_reads_unknown_as_none(self):
        from command_policy import motion_still_of
        self.assertIs(motion_still_of(True, 0.0), True)
        self.assertIs(motion_still_of(True, 0.001), True)
        self.assertIs(motion_still_of(True, 0.0011), False)
        self.assertIs(motion_still_of(False, 0.0), False)
        self.assertIs(motion_still_of(True, -12.0), False)
        self.assertIsNone(motion_still_of(None, 0.0))
        self.assertIsNone(motion_still_of(True, None))
        self.assertIsNone(motion_still_of(True, "fast"))

    def test_the_gate_needs_machine_frame_and_standstill(self):
        self.assertEqual(COMMAND_GATES["capture_g30"], "g30Capture")
        still = state(motion_still=True)
        self.assertTrue(evaluate_permissions(still)["g30Capture"])
        self.assertIsNone(check_command("capture_g30", still))
        for over, reason in (({"motion_still": False}, "Machine moving — capture once it stands"),
                             ({"motion_still": None}, "Motion state unknown — wait for status"),
                             ({"motion_still": True, "is_homed": False}, "Not homed — press Home All"),
                             # the position carries the compensation's offset, on a 3-axis machine too
                             ({"motion_still": True, "eoffset_enabled": True}, "Surface compensation on — switch it off first"),
                             ({"motion_still": True, "eoffset_enabled": None}, "Surface compensation state unknown — HAL reader stale"),
                             ({"motion_still": True, "comp_coming": True}, "Compensation switching on — wait, or switch it off"),
                             ({"motion_still": True, "z_flat": None}, "Surface compensation state unknown — HAL reader stale"),
                             ({"motion_still": True, "z_flat": False}, "Z offset left by a compensation — Power off, then on")):
            with self.subTest(over=over):
                s = state(**over)
                self.assertFalse(evaluate_permissions(s)["g30Capture"])
                self.assertEqual(check_command("capture_g30", s), reason)
                self.assertEqual(permission_reasons(s)["g30Capture"], reason)
        # the display read and the confirmed write do not take the position
        self.assertIsNone(check_command("set_g30", state(motion_still=False)))
