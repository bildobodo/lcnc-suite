"""Guided plane definition and staged orientation. No UI and no probing cycle.

Every write belongs to the command's pinned Link, with a fresh admission.
A stopped sequence sends no cleanup, rollback, or delayed activation.
"""
import asyncio
import math
import time
from typing import Any, Optional, cast

import linuxcnc
import lcnc_trace as _trace
import plane_setup
from plane_head import head_solution, upright_solution
from status_runtime import ROTARY_ZERO_TOL_DEG
from command_policy import COMMAND_GATES, MACHINE_BUSY, MachineLimits, validate_payload, mdi_line_refusal
from gateway_util import CONTROLLER_BUSY, read_var_snapshot, TWP_POSE_EPS_DEG
from plane_motion import commanded_joints, commanded_xyz, FeedbackNotSettled, LINEAR_FOLLOW_TOL_MM, PARAMETER_FILE_TOL
import gw_link
import gw_facts
import gw_state
import gw_lane
import gw_params
import gw_zeros

_PLANE_UNREAD = "Plane not confirmed — wait for a fresh reading"
_PLANE_CHANGED = "Plane changed — review it and try again"
_PLANE_BASIS = "Machine basis changed — review it and try again"
_PLANE_STOP = "Plane setup stopped — review position and retry"
_PLANE_G54 = "G54 not confirmed — check the work offset"
_PLANE_TOP = "Z height not confirmed — check position and retry"
_PLANE_LINK = "Connection changed — reconnect and review the plane"
# Existing commanded Z-top proof tolerance, shared by plan and motion.
# This ignores arithmetic roundoff at machine Z0, not feedback settling.
PLANE_TOP_TOL_MM = 2e-6
# A bounded allowance after OUR completed motion, not a looser admission:
# 0.5 s leaves 0.3 s beyond the 0.2 s settling regression. No minimum delay;
# abort is checked on each poll, separated by 10 ms cooperative sleeps.
FEEDBACK_SETTLE_SECONDS = 0.5


class _PlaneMeasurementClaim:
    """One measurement across Face and Local, owned before the first await."""
    def __init__(self):
        self.owner: Any = None

    def take(self, owner) -> None:
        if self.owner is not None:
            raise ValueError('A plane measurement is running — stop it or wait')
        self.owner = owner

    def release(self, owner) -> None:
        if self.owner is owner:
            self.owner = None

    def owns(self, owner) -> bool:
        return self.owner is owner


_plane_measurement_claim = _PlaneMeasurementClaim()


class _PlaneProbeFlight:
    """The one stroke, not merely its reusable Link, owns any late stop."""
    def __init__(self, run):
        self.run = run
        self.owner = run.owner
        self.pending = False
        self.serial: Optional[int] = None
        self.stopping = False
        self.stop_done = asyncio.Event()
        self.stop_state = 'not_needed'

    def began(self) -> None:
        self.pending = self.run.stroke_unconfirmed = True
        self.stop_state = 'not_requested'

    def written(self, serial: Optional[int]) -> None:
        self.serial = serial

    def completed(self) -> None:
        self.pending = self.run.stroke_unconfirmed = False
        self.stop_state = 'not_needed'

    def refusal(self) -> Optional[str]:
        if not self.pending or self.run.flight is not self or not _plane_measurement_claim.owns(self.run):
            return 'Probe stroke ended — no late stop'
        if not gw_link._link_is_current(self.owner):
            return 'Probe connection changed — stop not confirmed'
        if self.serial is not None and gw_link._cmd_serial(self.owner.cmd) != self.serial:
            return 'Another command was written — no late stop'
        return None


def _plane_error(reason: str) -> dict[str, Any]:
    _trace.emit("plane.refused", level="warn", reason=reason)
    return {"ok": False, "error": reason if len(reason) <= 60 else
            "Machine state changed — check status and retry"}


def _plane_numbers(values: Any, length: int) -> tuple[float, ...]:
    if not isinstance(values, (list, tuple)) or len(values) != length:
        raise ValueError(_PLANE_UNREAD)
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
        raise ValueError(_PLANE_UNREAD)
    return tuple(float(v) for v in values)


def _plane_view(snap: Any) -> dict[str, Any]:
    """ALL fields from this ONE snapshot; never reader_get once per field."""
    if not isinstance(snap, dict) or any(snap.get(k) not in (0, 1) for k in ("twp_defined", "twp_active")):
        raise ValueError(_PLANE_UNREAD)
    defined, active = bool(snap["twp_defined"]), bool(snap["twp_active"])
    if active and not defined:
        raise ValueError(_PLANE_UNREAD)
    if not defined:
        return {"defined": False, "active": False}
    origin = _plane_numbers([snap.get("twp_po"+a) for a in "xyz"], 3)
    datum = _plane_numbers([snap.get("twp_o"+a) for a in "xyz"], 3)
    x = _plane_numbers([snap.get("twp_x"+a) for a in "xyz"], 3)
    z = _plane_numbers([snap.get("twp_z"+a) for a in "xyz"], 3)
    y = (z[1]*x[2]-z[2]*x[1], z[2]*x[0]-z[0]*x[2], z[0]*x[1]-z[1]*x[0])
    rotation = tuple(zip(x, y, z))
    plane = plane_setup.Plane(cast(plane_setup.Vec3, origin), cast(plane_setup.Mat3, rotation))
    return {"origin": plane.origin, "rotation": plane.rotation, "datum": datum,
            "defined": True, "active": active}


def _plane_equal(want: dict, got: dict, flags: bool = True) -> bool:
    if want.get("defined") is not got.get("defined"):
        return False
    if flags and want.get("active") is not got.get("active"):
        return False
    if not want.get("defined"):
        return True
    try:
        match = plane_setup.definition_matches(plane_setup.Plane(want["origin"], want["rotation"]),
                                               plane_setup.Plane(got["origin"], got["rotation"]))
        a, b = _plane_numbers(want["datum"], 3), _plane_numbers(got["datum"], 3)
        return match is True and max(abs(x-y) for x, y in zip(a, b)) <= 2e-6
    except (KeyError, TypeError, ValueError):
        return False


def _plane_facts() -> dict[str, Any]:
    """Read configuration off the loop, before the admission's STAT poll."""
    decl = gw_facts._parse_kins_decl()
    path = getattr(gw_link._stat_now(), "ini_filename", None)
    if not path or not decl:
        raise ValueError("Head geometry unknown — check machine setup")
    ini = gw_facts._ini_open(path)
    windows = {}
    raw_windows = {
        "B": (ini.find("AXIS_B", "MIN_LIMIT"), ini.find("AXIS_B", "MAX_LIMIT"),
              ini.find("JOINT_4", "MIN_LIMIT"), ini.find("JOINT_4", "MAX_LIMIT")),
        "C": (ini.find("AXIS_C", "MIN_LIMIT"), ini.find("AXIS_C", "MAX_LIMIT"),
              ini.find("JOINT_5", "MIN_LIMIT"), ini.find("JOINT_5", "MAX_LIMIT")),
    }
    for axis, raw in raw_windows.items():
        try:
            low, high, jlow, jhigh = map(float, raw)
        except (TypeError, ValueError) as exc:
            raise ValueError("Head limits unknown — check machine setup") from exc
        windows[axis] = (max(low, jlow), min(high, jhigh))
    return {"declaration": decl, "limits": windows, "unit": gw_facts._declared_linear_unit(),
            "identity": gw_facts._kins_mode_commands().get(0), "mapping": gw_facts._axis_joint_map(),
            "joints": getattr(gw_link._stat_now(), "joints", None),
            "axis_mask": getattr(gw_link._stat_now(), "axis_mask", None)}


async def _plane_before_queue(msg: dict, armed: bool) -> Optional[dict]:
    try:
        validate_payload(msg["cmd"], msg, MachineLimits())
        owner = gw_link.current_link()
        # Read only these declaration facts off the loop. _command_facts
        # owns per-turn INI bookkeeping and belongs UNDER the command lock.
        facts = await gw_state._beside(gw_facts._decl_facts)
        if owner is None or not gw_link._link_is_current(owner):
            return _plane_error(_PLANE_LINK)
        why = gw_state._gate_on(COMMAND_GATES[msg["cmd"]], gw_state._controller_read(armed, facts), armed)
        return _plane_error(why) if why else None
    except (ValueError, gw_link.NotConnected) as exc:
        return _plane_error(str(exc))


class _PlaneRun:
    def __init__(self, cmd: str, armed: bool, *, origin=None, angles=None, replace=False, asked_plane=None,
                 definition: Optional[plane_setup.Plane] = None, extra_admit=None, before_read=None,
                 fixed_joints: Optional[tuple[int, ...]] = None, expected_target=None):
        # Only schema-validated fields cross this boundary, never a raw msg.
        self.cmd, self.armed_at_entry = cmd, armed
        self.origin, self.angles, self.replace, self.asked_plane = origin, angles, replace, asked_plane
        self.expected_target = expected_target
        self.head_target: Optional[tuple[float, float]] = None
        self.owner = gw_link.link()
        self.reader_generation = gw_state._hal_bridge.reader_connection
        self.gate = COMMAND_GATES[cmd]
        self.last_confirmed = "none"
        self.last_snapshot: Optional[dict] = None
        self.reply_after = 0.0
        self.plane_change_unconfirmed = False
        self.plane_change_started = False
        self.expected: Optional[dict] = None
        self.basis: Optional[dict] = None
        self.g54: Optional[tuple[float, ...]] = None
        self.g54_unchanged: Optional[bool] = None
        self.top_required = False
        self.retract = False
        self.nutation: Optional[float] = None
        self.original_modal: Optional[tuple[int, int]] = None
        self.definition = definition
        self.extra_admit = extra_admit
        self.before_read = before_read
        self.fixed_joints = fixed_joints
        self.flight: Optional[_PlaneProbeFlight] = None
        self.stroke_unconfirmed = False
        self.stop_requested = False
        self.frame_mode: Optional[int] = None
        self.frame_fixture: Optional[tuple] = None
        self.stroke_joints: Optional[tuple[float, ...]] = None
        self.stroke_xyz: Optional[tuple[float, ...]] = None
        self.record_read = False
        self.record_ready = False
        self.record_reason: Optional[str] = None
        self.coord_read: Optional[dict] = None

    def fixture_basis(self) -> tuple:
        st = self.owner.stat
        return (getattr(st, 'g5x_index', None),
                *_plane_numbers(list(getattr(st, 'g5x_offset', ()) or ()), 9),
                *_plane_numbers([getattr(st, 'rotation_xy', None)], 1))

    def frame_confirmed(self, mode: int, fixture: int) -> None:
        """Adopt ONLY the frame our completed, read-back line selected."""
        self.owned()
        self.owner.stat.poll()
        row = self.fixture_basis()
        if self.last_snapshot is None or self.last_snapshot.get('kins_type') != mode or row[0] != fixture:
            raise ValueError(_PLANE_BASIS)
        if fixture == 1 and self.g54 is not None and max(abs(a-b) for a, b in zip(row[1:], self.g54)) > PARAMETER_FILE_TOL:
            raise ValueError(_PLANE_G54)
        self.frame_mode, self.frame_fixture = mode, row

    def hold_stroke_start(self) -> None:
        self.stroke_joints = commanded_joints(self.owner.stat)
        self.stroke_xyz = commanded_xyz(self.owner.stat)

    def plane_began(self) -> Optional[str]:
        """The last word before a plane line goes out, in its write's thread.

        A subclass takes its measured set over here, in one step against the
        status cycle's booking (R913); a reason refuses the line unwritten.
        """
        return None

    def owned(self) -> None:
        if not gw_link._link_is_current(self.owner) or self.reader_generation != gw_state._hal_bridge.reader_connection:
            raise ValueError(_PLANE_LINK)
        sign = gw_state._cmd_abort_sign.get()
        if self.stop_requested or sign is not None and sign.is_set():
            raise ValueError(_PLANE_STOP)

    def stat_basis(self) -> dict:
        st = self.owner.stat
        joints = commanded_joints(st)
        tool = _plane_numbers(list(getattr(st, "tool_offset", ()) or ()), 9)
        g92 = _plane_numbers(list(getattr(st, "g92_offset", ()) or ()), 9)
        units = getattr(st, "program_units", None)
        codes = list(getattr(st, "gcodes", ()) or ())
        distance = 90 if 900 in codes else 91 if 910 in codes else None
        number = getattr(st, "tool_in_spindle", None)
        if units not in (1, 2) or distance is None or not isinstance(number, int) or any(abs(v) > 1e-9 for v in g92):
            raise ValueError(_PLANE_BASIS)
        return {"joints": joints, "tool": tool, "tool_number": number, "units": units, "distance": distance}

    def admit_plane(self) -> Optional[str]:
        try:
            self.owned()
            if self.before_read is not None:
                self.before_read()
            read = gw_state._controller_read(self.armed_at_entry)
            why = gw_state._gate_on(self.gate, read, self.armed_at_entry)
            if why:
                return why
            if self.extra_admit is not None:
                why = self.extra_admit()
                if why:
                    return why
            now = self.stat_basis()
            if self.cmd == 'twp_upright' and abs(math.remainder(now['joints'][3], 360.)) > ROTARY_ZERO_TOL_DEG:
                return 'Table must be at 0'
            mode, fixture = (read.hal or {}).get('kins_type'), self.fixture_basis()
            if self.frame_mode is None:
                self.frame_mode, self.frame_fixture = mode, fixture
            if mode != self.frame_mode or fixture != self.frame_fixture:
                return _PLANE_BASIS
            if self.stroke_joints is not None and max(abs(a-b) for a, b in zip(now['joints'], self.stroke_joints)) > 2e-6:
                return _PLANE_BASIS
            if self.stroke_xyz is not None and max(abs(a-b) for a, b in zip(commanded_xyz(self.owner.stat), self.stroke_xyz)) > 2e-6:
                return _PLANE_BASIS
            if self.basis is not None:
                for key in ("tool", "tool_number", "units", "distance"):
                    if now[key] != self.basis[key]:
                        return _PLANE_BASIS
                indices = self.fixed_joints if self.fixed_joints is not None else range(6)
                if any(abs(now["joints"][i]-self.basis["joints"][i]) > 2e-6 for i in indices):
                    return _PLANE_BASIS
            if self.expected is not None and not _plane_equal(self.expected, _plane_view(read.hal)):
                return _PLANE_CHANGED
            if self.nutation is not None and (read.hal or {}).get("twp_nutation") != self.nutation:
                return _PLANE_BASIS
            if self.g54 is not None and getattr(self.owner.stat, "g5x_index", None) == 1:
                row = (*_plane_numbers(list(getattr(self.owner.stat, "g5x_offset", ()) or ()), 9),
                       float(getattr(self.owner.stat, "rotation_xy", math.nan)))
                if any(not math.isfinite(v) for v in row) or max(abs(x-y) for x, y in zip(row, self.g54)) > PARAMETER_FILE_TOL:
                    return _PLANE_G54
            if self.top_required or self.retract:
                place = (read.hal or {}).get("z_place", {})
                z, began = place.get("z"), place.get("r0")
                if not isinstance(z, (int, float)) or not math.isfinite(z) or not isinstance(began, (int, float)) or time.monotonic()-began > .25:
                    return _PLANE_TOP
                commanded_z = now['joints'][2]
                if abs(z-commanded_z) > LINEAR_FOLLOW_TOL_MM:
                    return _PLANE_TOP
                if (self.retract and commanded_z >= 0) or (self.top_required and commanded_z < -PLANE_TOP_TOL_MM):
                    return _PLANE_TOP
        except (ValueError, TypeError, gw_link.NotConnected) as exc:
            return str(exc)
        return None

    async def idle_plane(self, timeout: float = 10) -> float:
        end = time.monotonic()+timeout
        while time.monotonic() < end:
            self.owned()
            read = gw_state._controller_read(self.armed_at_entry)  # poll NOW, including the echo of this line
            if read.state is None:
                raise ValueError("Controller not read — wait for a fresh status")
            why = gw_lane._due_refusal(self.owner, still=True)
            if why is None:
                return time.monotonic()
            if why not in (CONTROLLER_BUSY, MACHINE_BUSY):
                raise ValueError("Controller not ready — check messages and retry")
            await asyncio.sleep(.01)
        raise ValueError("Controller still busy — check messages and retry")

    async def snapshot(self, after: float, accept=None) -> dict:
        end = time.monotonic()+2
        while time.monotonic() < end:
            self.owned()
            generation = gw_state._hal_bridge.reader_connection
            snap = await gw_state._reader_request("snapshot")
            self.owned()
            if generation != gw_state._hal_bridge.reader_connection:
                raise ValueError(_PLANE_LINK)
            if not isinstance(snap, dict) or not isinstance(snap.get("read_started"), (int, float)) or snap["read_started"] <= after:
                raise ValueError(_PLANE_UNREAD)
            try:
                view = _plane_view(snap)
                if accept is None or accept(view, snap):
                    self.last_snapshot = snap
                    if snap['read_started'] > self.reply_after:
                        self.plane_change_unconfirmed = False
                    return view
            except (ValueError, TypeError):
                pass
            await asyncio.sleep(.01)
        raise ValueError(_PLANE_UNREAD)

    async def mdi(self, line: str, stage: str, *, modal: Optional[tuple[int, int]] = None,
                  probe_effect=gw_lane._BY_TEXT, began=None, written=None, completed=None,
                  wait_timeout: float = 120.) -> float:
        why = mdi_line_refusal(line) or self.admit_plane()
        if why:
            raise ValueError(why)
        changes_plane = stage in ("cleared", "definition_sent", "identity", "plane_inactive", "activation_sent")
        def started():
            if changes_plane:
                lost = self.plane_began()
                if lost:
                    raise gw_state._WriteRefused(lost)
                self.reply_after = math.inf  # no accepted readback of THIS line yet
                self.plane_change_started = self.plane_change_unconfirmed = True
            if began is not None:
                began()
        errors = gw_state._err_notes.total
        rc = await gw_lane._cmd_blocking(self.owner, gw_link.op(linuxcnc.command.mdi, line), wait=wait_timeout,
                                        admit=self.admit_plane, probe_effect=probe_effect, began=started, written=written,
                                        until=lambda: self.stop_requested or not gw_link._link_is_current(self.owner))
        if rc != getattr(linuxcnc, "RCS_DONE", 1):
            raise ValueError("Plane command failed — check controller messages")
        ended = await self.idle_plane()
        if completed is not None:
            completed()
        if changes_plane:
            self.reply_after = ended
        if gw_state._err_notes.total != errors:
            raise ValueError("Plane command failed — check controller messages")
        if modal is not None and self.basis is not None:
            self.basis.update(units=modal[0], distance=modal[1])
        self.last_confirmed = stage
        return ended

    async def settle_feedback(self, *, cartesian: bool = False) -> None:
        """inpos means planner done, not feedback settled (LinuxCNC 2.9.4).

        Only called after our own completed motion. A new command, abort,
        loss of power/reference or unread state ends the wait immediately.
        The next write still performs its full, strict admission.
        """
        deadline = time.monotonic()+FEEDBACK_SETTLE_SECONDS
        held = None
        while True:
            self.owned()
            read = gw_state._controller_read(self.armed_at_entry)
            state = read.state
            if state is None or not state.armed or state.is_estop or not state.is_enabled or not state.is_homed:
                raise ValueError(_PLANE_STOP)
            why = gw_lane._due_refusal(self.owner, still=True)
            if why:
                raise ValueError(why)
            now = commanded_joints(self.owner.stat, feedback_indices=())
            if held is not None and max(abs(a-b) for a, b in zip(now, held)) > 2e-6:
                raise ValueError(_PLANE_BASIS)
            held = now if held is None else held
            try:
                commanded_joints(self.owner.stat)
                if cartesian:
                    commanded_xyz(self.owner.stat)
                return
            except FeedbackNotSettled:
                if time.monotonic() >= deadline:
                    raise
            await asyncio.sleep(.01)

    async def read_g54(self) -> tuple[float, ...]:
        records = gw_zeros._wcs_record_keys([1]) if self.record_read and self.record_ready else []
        values = await self.read_parameters(list(range(5221, 5231)), optional_keys=records)
        if self.record_read and self.record_ready:
            gw_zeros._wcs_records_adopt(self.owner, [1], values)
            self.record_reason = gw_zeros._wcs_record_note([1]).get('record')
        return _plane_numbers([values[str(k)] for k in range(5221, 5231)], 10)

    async def read_g54_final(self) -> tuple[float, ...]:
        """Use the final existing save for provenance, before the full read.

        Missing optional rows stay unknown, while the numeric G54 read can
        still succeed. Row repair is admitted in MDI and precedes this save.
        """
        if gw_zeros._records_an_angle():
            try:
                await gw_zeros._ensure_prov_var_rows(self.owner, self.admit_plane)
                path = await gw_state._beside(gw_state._resolve_var_file_path)
                self.record_ready = bool(path and path in gw_facts._session.prov_rows_ensured)
            except gw_lane._NOT_WRITTEN as exc:
                self.record_reason = str(exc)
            if not self.record_ready:
                gw_zeros._wcs_records_adopt(self.owner, [1], {})
                self.record_reason = self.record_reason or gw_zeros.WCS_RECORD_NO_ROWS
        self.record_read = True
        try:
            return await self.read_g54()
        finally:
            self.record_read = False

    async def prove_g54(self) -> None:
        began = time.monotonic()
        self.coord_read = {'confirmed': False, 'reason': 'G54 read stopped', 'seconds': 0.0}
        try:
            self.coord_read = await gw_zeros._plane_coord_proof(self.owner, self.admit_plane, self.cmd)
            why = self.admit_plane()
            if why:
                self.coord_read.update(confirmed=False, reason=why)
            if not self.coord_read['confirmed']:
                raise ValueError(f"G54 not confirmed — {self.coord_read['reason']}")
        finally:
            self.coord_read['seconds'] = time.monotonic() - began

    async def read_parameters(self, keys: list[int], *, optional_keys: Optional[list[int]] = None) -> dict:
        """A fresh interpreter save, same owner/admission as each plane write."""
        path = await gw_state._beside(gw_state._resolve_var_file_path)
        if not path:
            raise ValueError(_PLANE_G54)
        wanted = list(dict.fromkeys([*keys, *(optional_keys or [])]))
        async with gw_lane._file_turn(gw_params._get_var_file_lock()):
            before, _ = await gw_params._var_file_thread(read_var_snapshot, path, wanted)
            rc = await gw_lane._cmd_blocking(self.owner, gw_link.op(linuxcnc.command.task_plan_synch), wait=5, admit=self.admit_plane,
                                            until=lambda: self.stop_requested or not gw_link._link_is_current(self.owner))
            if rc != getattr(linuxcnc, "RCS_DONE", 1):
                raise ValueError(_PLANE_G54)
            await self.idle_plane()
            after, values = await gw_params._var_file_thread(read_var_snapshot, path, wanted)
        self.owned()
        if after == before:
            raise ValueError(_PLANE_G54)
        try:
            _plane_numbers([values[str(k)] for k in keys], len(keys))
            return values
        except (KeyError, ValueError) as exc:
            raise ValueError(_PLANE_G54) from exc

    async def height(self) -> float:
        asked = await self.idle_plane()
        def at_height(view, snap):
            place = snap.get("z_place", {})
            return (isinstance(place.get("r0"), (int, float)) and place["r0"] > asked
                    and isinstance(place.get("z"), (int, float)) and math.isfinite(place["z"]))
        await self.snapshot(asked, at_height)
        assert self.last_snapshot is not None
        why = self.admit_plane()
        if why:
            raise ValueError(why)
        command = self.stat_basis()['joints'][2]
        if abs(self.last_snapshot['z_place']['z']-command) > LINEAR_FOLLOW_TOL_MM:
            raise ValueError(_PLANE_TOP)
        return command

    async def define(self) -> None:
        assert self.expected is not None and self.g54 is not None
        if self.expected["defined"]:
            ended = await self.mdi("G69", "cleared")
            self.expected = await self.snapshot(ended, lambda view, snap: not view["defined"] and snap.get("kins_type") == 0)
            self.frame_confirmed(0, 1)
        plane = self.definition
        if plane is None:
            assert self.angles is not None
            i, j, k = self.angles
            plane = plane_setup.Plane(self.origin, plane_setup.matrix_from_angles(i, j, k))
        line = plane_setup.definition_command(plane)
        if line is None:
            raise ValueError("Plane incomplete — enter origin and all angles")
        wanted = {"origin": plane.origin, "rotation": plane.rotation, "datum": self.g54[:3], "defined": True, "active": False}
        ended = await self.mdi(line, "definition_sent")
        self.expected = await self.snapshot(ended, lambda view, snap: _plane_equal(wanted, view))
        self.last_confirmed = "defined"

    def head_geometry(self, facts: dict) -> None:
        assert self.expected is not None and self.basis is not None and self.last_snapshot is not None
        decl = facts["declaration"]
        # This kinematics hardcodes 0=identity and XYZABC joint order; it has
        # NO sparm=identityfirst. The generic declaration's flag is false.
        if decl.get("module") != "xyzacb_trsrn" or not facts["identity"]:
            raise ValueError("Head geometry unsupported — check machine setup")
        mapping = facts["mapping"]
        order = dict(zip("XYZABC", range(6)))
        if facts["joints"] != 6 or facts["axis_mask"] != 63 or any(
                r["joint"] is not None and order.get(r["letter"]) != r["joint"] for r in mapping["axes"]):
            raise ValueError("Head joints unknown — check machine setup")

    def solve(self, facts: dict) -> tuple[float, float]:
        self.head_geometry(facts)
        assert self.expected is not None and self.basis is not None and self.last_snapshot is not None
        # Both AXIS and JOINT windows constrain the physical B/C move.
        joints = self.basis["joints"]
        rotation = self.expected["rotation"]
        b, c = head_solution([row[2] for row in rotation], joints[3], joints[4], joints[5], self.last_snapshot["twp_nutation"],
                             facts["limits"]["B"], facts["limits"]["C"])
        self.nutation = self.last_snapshot["twp_nutation"]
        return b, c

    def solve_upright(self, facts: dict) -> tuple[float, float]:
        self.head_geometry(facts)
        assert self.basis is not None and self.last_snapshot is not None
        self.nutation = _plane_numbers([self.last_snapshot.get('twp_nutation')], 1)[0]
        joints = self.basis['joints']
        return upright_solution(joints[4], joints[5], facts['limits']['B'], facts['limits']['C'])

    async def move_head(self, facts: dict, target: tuple[float, float]) -> tuple[float, float, float]:
        assert self.expected is not None and self.basis is not None
        b, c = target
        joints = self.basis["joints"]
        ended = await self.mdi(facts["identity"], "identity")
        previous = self.expected
        self.expected = await self.snapshot(ended, lambda view, snap: snap.get("kins_type") == 0 and _plane_equal(previous, view))
        self.frame_confirmed(0, 1)
        # Keep the matrix, revoke the permission to enter its old frame.
        # twp-is-active follows M68 via the helper, not synchronously. The
        # new common snapshot must really prove defined AND inactive before
        # any following motion. The turn guard also covers the gap above.
        inactive = {**self.expected, "active": False}
        ended = await self.mdi("M68 E2 Q1", "plane_inactive")
        self.expected = await self.snapshot(ended, lambda view, snap: _plane_equal(inactive, view) and snap.get("kins_type") == 0)
        z = await self.height()
        if z < -PLANE_TOP_TOL_MM:
            self.retract = True
            try:
                await self.mdi("G53 G0 Z0", "retracted")
                await self.settle_feedback()
                target_joints = (*joints[:2], 0., *joints[3:])
                if max(abs(a-b) for a, b in zip(self.stat_basis()['joints'], target_joints)) > 2e-6:
                    raise ValueError(_PLANE_BASIS)
                self.basis['joints'] = target_joints
            finally:
                self.retract = False
        # Also required when the move was skipped: a second, fresh proof.
        if await self.height() < -PLANE_TOP_TOL_MM:
            raise ValueError(_PLANE_TOP)
        self.top_required = True
        self.last_confirmed = "z_confirmed"
        await self.mdi(f"G53 G0 B{b:.9f} C{c:.9f}", "bc_reached")
        await self.settle_feedback()
        actual = self.stat_basis()["joints"]
        target_joints = (*self.basis['joints'][:4], b, c)
        if max(abs(a-b) for a, b in zip(actual, target_joints)) > 2e-6:
            raise ValueError("Head position not confirmed — check and retry")
        self.basis['joints'] = target_joints
        return joints[3], b, c

    async def orient(self, facts: dict, target: tuple[float, float]) -> None:
        pose = await self.move_head(facts, target)
        await self.activate_pose(pose)
        self.top_required = False
        self.last_confirmed = "oriented"

    async def upright(self, facts: dict, target: tuple[float, float]) -> None:
        await self.move_head(facts, target)
        # Confirm the ending frame from one fresh picture; never activate
        # the saved plane after the head has deliberately left its normal.
        expected = self.expected
        self.expected = await self.snapshot(await self.idle_plane(), lambda view, snap:
            snap.get('kins_type') == 0 and view['defined'] and not view['active'] and _plane_equal(expected or {}, view))
        self.frame_confirmed(0, 1)
        self.top_required = False
        self.last_confirmed = 'upright'

    async def activate_pose(self, pose: tuple[float, float, float]) -> None:
        """Q2 adopts this proven pose, never another solver branch."""
        assert self.expected is not None
        ended = await self.mdi("M530 P0 Q2", "activation_sent")
        wanted = {**self.expected, "active": True}
        pose_tolerance = TWP_POSE_EPS_DEG
        self.expected = await self.snapshot(ended, lambda view, snap: _plane_equal(wanted, view) and snap.get("kins_type") == 2
                                            and max(abs(float(snap.get("twp_pose_"+axis, math.inf))-angle)
                                                    for axis, angle in zip("abc", pose)) < pose_tolerance)
        self.frame_confirmed(2, 6)

    def reply(self, error: Optional[str] = None) -> dict:
        snap = self.last_snapshot
        if gw_link._link_is_current(self.owner) and self.reader_generation == gw_state._hal_bridge.reader_connection:
            current = gw_state._reader_fresh_snapshot()
            if current is None:
                snap = None
            elif snap is None or current.get("read_started", 0) >= snap.get("read_started", 0):
                snap = dict(current)
        else:
            snap = None
        if self.plane_change_unconfirmed or snap is not None and snap.get("read_started", 0) <= self.reply_after:
            snap = None
        try:
            view = _plane_view(snap)
        except (ValueError, TypeError):
            view = None
        state = "unknown" if view is None else "active" if view["active"] else "defined" if view["defined"] else "none"
        frames: dict[Any, str] = {0: "identity", 1: "tcp", 2: "plane"}
        frame = frames.get((snap or {}).get("kins_type"), "unknown")
        modal = None
        if gw_link._link_is_current(self.owner):
            try:
                st = self.stat_basis()
                modal = {"units": st["units"], "distance": st["distance"], "tool_offset": st["tool"]}
            except (ValueError, TypeError):
                pass
        return {**(_plane_error(error or "Plane setup failed — check messages and retry") if error is not None else {"ok": True}), "last_confirmed": self.last_confirmed,
                "plane_state": state, "plane": view if view and view["defined"] else None,
                "frame": frame, "modal": modal, "g54_unchanged": self.g54_unchanged,
                'coord_read': self.coord_read, **({'record': self.record_reason} if self.record_reason else {}),
                **({'target': dict(zip(('b', 'c'), self.head_target))} if self.cmd == 'twp_upright' and self.head_target is not None else {})}

    async def run_plane(self) -> dict:
        try:
            why = self.admit_plane()
            if why:
                raise ValueError(why)
            self.basis = self.stat_basis()
            self.original_modal = (self.basis["units"], self.basis["distance"])
            facts = await gw_state._beside(_plane_facts)
            self.owned()
            if facts["unit"] != "mm":
                raise ValueError("Plane needs millimetres — check machine units")
            self.expected = await self.snapshot(await self.idle_plane())
            if self.expected["defined"]:
                if self.cmd == "twp_define_angles" and self.replace is not True:
                    raise ValueError("A plane exists — confirm its replacement")
                if not _plane_equal(self.asked_plane or {}, self.expected):
                    raise ValueError(_PLANE_CHANGED)
            elif self.cmd in ("twp_orient", "twp_upright") or self.replace is True or self.asked_plane is not None:
                raise ValueError(_PLANE_CHANGED)
            elif getattr(self.owner.stat, "g5x_index", None) != 1:
                raise ValueError("Define needs G54 — select G54 first")
            target = self.solve(facts) if self.cmd == "twp_orient" else self.solve_upright(facts) if self.cmd == 'twp_upright' else None
            self.head_target = target
            if target is not None and self.expected_target is not None and any(
                    abs(value-self.expected_target[axis]) > 1e-6 for axis, value in zip(('b', 'c'), target)):
                raise ValueError("Head target changed — check it again")
            await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=self.admit_plane)
            self.g54 = await self.read_g54()
            if self.expected["defined"] and max(abs(a-b) for a, b in zip(self.g54[:3], self.expected["datum"])) > 2e-6:
                raise ValueError(_PLANE_G54)
            if any(abs(self.g54[i]) > 1e-9 for i in (3, 4, 5, 9)):
                raise ValueError("G54 is rotated — clear rotary offsets and R")
            if self.original_modal != (2, 90):
                await self.mdi("G21 G90", "modal_prepared", modal=(2, 90))
            if self.cmd == "twp_define_angles":
                await self.define()
            elif self.cmd == 'twp_upright':
                assert target is not None
                await self.upright(facts, target)
            else:
                assert target is not None
                await self.orient(facts, target)
            if self.original_modal != (2, 90):
                units, distance = self.original_modal
                await self.mdi(f"G{20 if units == 1 else 21} G{distance}", "modal_restored", modal=self.original_modal)
            after = await self.read_g54_final()
            self.g54_unchanged = max(abs(a-b) for a, b in zip(self.g54, after)) <= 1e-9
            if not self.g54_unchanged:
                raise ValueError("G54 changed — check the work offset")
            why = self.admit_plane()
            if why:
                raise ValueError(why)
            await self.prove_g54()
            return self.reply()
        except asyncio.CancelledError:
            # The stop already owns its independent lane. No await and NO
            # write here; return the remaining frame/plane with the refusal.
            return self.reply(_PLANE_STOP)
        except (ValueError, TypeError, OSError, RuntimeError, gw_link.NotConnected) as exc:
            return self.reply(str(exc))


async def _plane_command(cmd: str, msg: dict, armed: bool) -> dict:
    validate_payload(cmd, msg, MachineLimits())
    if cmd == "twp_define_angles":
        return await _PlaneRun(cmd, armed, origin=msg["origin"], angles=msg["angles"],
                               replace=msg.get("replace", False), asked_plane=msg.get("expected_plane")).run_plane()
    else:
        with gw_state._plane_orient_turn(gw_link.link()):
            return await _PlaneRun(cmd, armed, asked_plane=msg["expected_plane"], expected_target=msg.get("expected_target")).run_plane()


async def _plane_plan(msg: dict) -> dict:
    """A freely readable preview, never a saved plan or a write permission.

    Reuse the orient admission and solver with arm factored out ONLY for this
    read. No set_mode, synch, MDI or parameter save; starting still proves G54
    afresh. The shared command lock / bound Link own this short request too.
    """
    try:
        cmd = msg.get('cmd')
        if cmd not in ('twp_orient_plan', 'twp_upright_plan'):
            raise ValueError('Unknown head preview')
        validate_payload(cmd, msg, MachineLimits())
        run = _PlaneRun('twp_upright' if cmd == 'twp_upright_plan' else 'twp_orient', True, asked_plane=msg['expected_plane'])
        facts = await gw_state._beside(_plane_facts)
        why = run.admit_plane()
        if why:
            raise ValueError(why)
        run.basis = run.stat_basis()
        if facts['unit'] != 'mm':
            raise ValueError('Plane needs millimetres — check machine units')
        snap = gw_state._reader_fresh_snapshot()
        run.expected = _plane_view(snap)
        if not run.expected['defined'] or not _plane_equal(msg['expected_plane'], run.expected):
            raise ValueError(_PLANE_CHANGED)
        run.last_snapshot = dict(snap) if snap is not None else None
        fixture = run.fixture_basis()
        if fixture[0] == 1:
            # Only what is available without a synch. The full G54 proof is
            # still the starting command's existing parameter read.
            if max(abs(a-b) for a, b in zip(fixture[1:4], run.expected['datum'])) > PARAMETER_FILE_TOL:
                raise ValueError(_PLANE_G54)
        elif fixture[0] != 6 or not run.expected['active']:
            raise ValueError('Select G54 first')
        target = run.solve_upright(facts) if cmd == 'twp_upright_plan' else run.solve(facts)
        why = run.admit_plane()
        if why:
            raise ValueError(why)
        joints = run.basis['joints']
        return {'ok': True, 'target': dict(zip(('b', 'c'), target)),
                'retract': joints[2] < -PLANE_TOP_TOL_MM, 'from': {'b': joints[4], 'c': joints[5]}}
    except (ValueError, TypeError, OSError, RuntimeError, gw_link.NotConnected) as exc:
        return _plane_error(str(exc))
