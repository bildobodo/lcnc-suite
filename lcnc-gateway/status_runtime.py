"""Status runtime (M2).

Owns status sampling and serialization, the WCS and parameter-file caches,
program-timer state, and the adaptive poll-timing decision:

- ``StatusPayload`` — the per-tick status snapshot dataclass.
- ``StatusRuntime.poll_status()`` / ``poll_and_serialize()`` — STAT + reader
  sampling into an immutable payload (the dict is consumed via ``.copy()`` by
  per-client send loops; no internal mutable cache is handed out: the WCS
  table is row-copied into every payload).
- WCS cache seeded from the var file (mtime-invalidated; the var-file path is
  memoized per INI — resolving parses the INI, wasteful at 30 Hz, P2.1).
- Server-authoritative program timer (``update_program_timer``).
- ``poll_is_active`` — the adaptive-poll rate decision (review #6 / safety:
  unknown or stale status must read as ACTIVE, never coast on uncertainty).

The poller *loop* stays in gateway.py — it orchestrates reconnect logic and
bulk caches (M4 territory) — as do status generation/event publication
(rebound there until M3 moves consumption into ws_fanout).

Dependencies are injected per the modularization plan: STAT/ERR accessors
(rebound on reconnect, so accessors not objects), the reader snapshot
accessor (hal_bridge.reader_get — M6), the INI-cached tool-table path
resolver, the tool-library loader, and the spindle feedback scale. The
module never imports gateway.

No-silent-fallback rule: absent STAT fields and absent reader snapshots
propagate as None all the way to the frontend.
"""
import math
import os
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Tuple, TypeVar

import linuxcnc

import comp_proof as _comp_proof
import cycle_parts as _cycle_parts
from side_read import RETRY_S, Answer, SideRead
import lcnc_trace as _trace
from command_policy import (
    MachineState as _PolicyMachineState,
    permissions_with_reasons,
    motion_still_of,
    tilt_comp_refusal,
)
from gateway_util import (
    joint_window_sides, PROV_A_EPS, atomic_write_bytes, canonical_path, canonical_to_joint_order,
    twp_head_aligned,
                          LOAD_RECORD_UNSETTLED, LoadedProgram, read_load_record,
                          withdraw_load_record, write_load_record)
from tool_table import parse_tool_table, _merge_tool_data

WCS_BASES = [5220, 5240, 5260, 5280, 5300, 5320, 5340, 5360, 5380]
WCS_NAMES = ["G54", "G55", "G56", "G57", "G58", "G59", "G59.1", "G59.2", "G59.3"]
WCS_AXIS_KEYS = ["x", "y", "z", "a", "b", "c", "u", "v", "w"]

#: Canonical 9-slot indices of the rotary axes (X Y Z A B C U V W).
_ROTARY_SLOTS = (3, 4, 5)
#: How far a rotary may sit from zero and still count as "not tilted". Sized to
#: reject servo dither on a parked rotary, not to tolerate a deliberate tilt —
#: any real 3+2 orientation is degrees away, not hundredths.
ROTARY_ZERO_TOL_DEG = 0.05


def rotary_at_zero(canonical_pos: Optional[List[float]], axis_mask: Any) -> Optional[bool]:
    """Are all CONFIGURED rotary axes parked at zero? Whole turns count as zero:
    the axis points where it did. tool_touch_off.ngc asks the same for itself.

    `canonical_pos` is the 9-wide X..W array (STAT.actual_position), NOT the
    joint-ordered machine_pos — on a non-trivkins machine those index
    differently, and this would read the wrong number on exactly the machines
    that have rotaries. Returns True on a machine with no rotary axes — its
    position is not asked — and None when the axes or the position are
    unreadable (the caller must refuse, not assume). Pure.
    """
    if not axes_read(axis_mask):
        return None
    configured = [s for s in _ROTARY_SLOTS if int(axis_mask) & (1 << s)]
    if not configured:
        return True          # 3-axis machine: nothing can be tilted
    if canonical_pos is None or len(canonical_pos) < 6:
        return None
    turned = [math.remainder(canonical_pos[s], 360.0) if math.isfinite(canonical_pos[s]) else None
              for s in configured]
    if None in turned:
        return None
    return all(abs(t) <= ROTARY_ZERO_TOL_DEG for t in turned if t is not None)


def axes_read(axis_mask: Any) -> bool:
    """STAT.axis_mask names a machine: no machine has no axis. Pure."""
    try:
        return int(axis_mask) > 0
    except (TypeError, ValueError):
        return False


def _axes_among(axis_mask: Any, table_axes: Iterable[str], table: bool) -> int:
    """The configured axes without the table's (`table`: the table's alone), by
    their canonical place — neither a joint nor a place in the axis list."""
    bits = sum(1 << (3 + "ABC".index(L)) for L in table_axes)
    return int(axis_mask) & (bits if table else ~bits)


def head_upright(rotary_abc: Optional[List[float]], axis_mask: Any, table_axes: Iterable[str]) -> Optional[bool]:
    """Does the tool stand on machine Z — every rotary axis at zero that is not
    a proven TABLE axis (rotary_sides)? None: the axes or an angle this needs
    are not read. Pure."""
    if not axes_read(axis_mask):
        return None
    head = _axes_among(axis_mask, table_axes, False)
    return rotary_at_zero(None if rotary_abc is None else [0.0, 0.0, 0.0, *rotary_abc], head) if head else None


def table_turned(rotary_abc: Optional[List[float]], axis_mask: Any, table_axes: Iterable[str]) -> bool:
    """A proven table axis stands off zero: what is probed now holds for this
    angle. One is enough, whatever another one's angle that was not read
    (Codex R853 MT-I373). Pure."""
    if rotary_abc is None or not axes_read(axis_mask):
        return False
    tables = _axes_among(axis_mask, table_axes, True)
    return any(rotary_at_zero([0.0, 0.0, 0.0, *rotary_abc], tables & 1 << s) is False for s in _ROTARY_SLOTS)


def can_tilt(axis_mask: Any, kins_switchable: bool, kins_read: bool) -> bool:
    """Can this machine tilt or turn the tool against the work? A rotary axis
    configured, or kinematics that switch — and yes, too, while one of the two
    is not read. compensation.py keeps the same rule for itself
    (test_compensation_component holds the two together). Pure."""
    return (not axes_read(axis_mask) or not kins_read or bool(kins_switchable)
            or any(int(axis_mask) & (1 << s) for s in _ROTARY_SLOTS))


#: Reader field names for the TWP plane. The drawn position is the SUM of
#: the work offset (twp_o* — helper's -world pins) and the plane-origin
#: vector (twp_po* — "from the work-offset to the twp origin"): upstream's
#: vismach composition. Both halves are in the TABLE frame — the plane is
#: stored relative to the A table, datum'd to coincide with machine coords
#: at A=0 — so the sum is a table-frame point, which is exactly the frame
#: the viewer's work group draws in. All-or-nothing: a partial set is not
#: a plane.
_TWP_PLANE_FIELDS = ("twp_ox", "twp_oy", "twp_oz",
                     "twp_pox", "twp_poy", "twp_poz",
                     "twp_zx", "twp_zy", "twp_zz",
                     "twp_xx", "twp_xy", "twp_xz")


def assemble_twp_datum(reader_get) -> Optional[List[float]]:
    """The WORKPIECE datum the plane is built on — the remap's saved work
    offset (G54 at definition, or the last Plane-mode touch-off), published
    by the helper as twp-o*-world, TABLE frame. The viewer draws it as the
    G54 triad while a reserved fixture is active; None unless all three."""
    vals = [reader_get(k) for k in _TWP_PLANE_FIELDS[:3]]
    if any(v is None for v in vals):
        return None
    return [float(v) for v in vals]


def datum_changed(before: Optional[Sequence[float]], now: Optional[Sequence[float]],
                  eps: float = 1e-6) -> Optional[bool]:
    """Did the helper's datum move between two reads? None when either side
    is unreadable (no claim), True once any of X/Y/Z differs by more than
    eps. The settle after M535 keys on this — never on a fixed dwell."""
    if before is None or now is None or len(before) < 3 or len(now) < 3:
        return None
    return any(abs(float(now[i]) - float(before[i])) > eps for i in range(3))


def datum_seq_advanced(before_seq, now_seq) -> Optional[bool]:
    """Did the helper's datum-write epoch (twp-helper-comp.twp-datum-seq,
    bumped by M535 AFTER it published the datum) move between two reads?
    None when either side is unreadable — a helper that predates the pin,
    or no snapshot — so the caller can say so and fall back to the
    value-keyed test. Any change counts: the counter wraps, the reader
    floats it, and floats hold integers exactly far beyond 2^32."""
    if before_seq is None or now_seq is None:
        return None
    return float(now_seq) != float(before_seq)


def spindle_tool_dims(tool_number, tool_table, tool_offset):
    """(diameter, length, table_z) of the spindle tool as the status carries
    them: from its table row (length = |Z offset|, table_z signed), else the
    length from the applied offset; None where unknown. One derivation for
    the status and a run's start snapshot (plan „Prüfung im Lauf“ 1a)."""
    diameter = length = table_z = None
    if tool_number is not None and tool_table:
        for t in tool_table:
            if t.id == tool_number:
                diameter = float(t.diameter)
                length = abs(float(t.zoffset))
                table_z = float(t.zoffset)
                break
    if length is None and tool_offset:
        length = abs(float(tool_offset[2]))
    return diameter, length, table_z


def seed_wcs_row_xyz(wcs_cache: List[Dict[str, Any]], index0: int,
                     xyz: Sequence[float]) -> None:
    """Overwrite x/y/z of ONE cached fixture row in place (the gateway holds
    the same list object). Used after the remap wrote a NON-ACTIVE fixture
    (M535: G10 L2 P1 while G59 is active) — STAT only refreshes the active
    row and the var file is written only at a synch or at shutdown, so without this the row
    froze at the pre-touch-off value and twpDatumStale fired for a datum
    that never moved. ValueError on a non-finite value or bad index: never
    a partial row."""
    if not (0 <= index0 < len(wcs_cache)):
        raise ValueError(f"wcs row index {index0} out of range")
    vals = []
    for v in xyz[:3]:
        f = float(v)
        if not math.isfinite(f):
            raise ValueError(f"non-finite datum component {v!r}")
        vals.append(f)
    if len(vals) < 3:
        raise ValueError("datum needs three components")
    row = wcs_cache[index0]
    row["x"], row["y"], row["z"] = vals


def assemble_twp_plane(reader_get) -> Optional[List[float]]:
    """The live TWP plane [ox,oy,oz, zx,zy,zz, xx,xy,xz] in the TABLE frame
    (origin already composed: work offset + plane-origin vector) from the
    helper comp's display pins, or None unless every component is present."""
    vals = [reader_get(k) for k in _TWP_PLANE_FIELDS]
    if any(v is None for v in vals):
        return None
    f = [float(v) for v in vals]
    return [f[0] + f[3], f[1] + f[4], f[2] + f[5]] + f[6:]


def to_float_list(x) -> Optional[List[float]]:
    if x is None:
        return None
    try:
        return [float(v) for v in x]
    except Exception:
        return None


def read_var_file(path: str, wanted: set) -> Dict[str, float]:
    """Read var file, return {var_number_str: float_value} for wanted keys."""
    result: Dict[str, float] = {}
    with open(path) as f:
        for line in f:
            parts = line.split()
            if len(parts) >= 2 and parts[0] in wanted:
                result[parts[0]] = float(parts[1])
    return result


def write_var_file_updates(var_file: str, str_vars: Dict[str, float]) -> None:
    """Read var_file, replace/insert each {var: value}, atomically write back.

    Sync helper — call via asyncio.to_thread from async handlers so the
    blocking I/O can't stall the event loop.
    """
    with open(var_file) as f:
        lines = f.readlines()
    found = set()
    for i, line in enumerate(lines):
        parts = line.split()
        if len(parts) >= 2 and parts[0] in str_vars:
            lines[i] = f"{parts[0]}\t{str_vars[parts[0]]:.6f}\n"
            found.add(parts[0])
    missing = {k: v for k, v in str_vars.items() if k not in found}
    if missing:
        for k, v in missing.items():
            lines.append(f"{k}\t{v:.6f}\n")
        def _var_key(line):
            try: return int(line.split()[0])
            except (ValueError, IndexError): return 999999
        lines.sort(key=_var_key)
    atomic_write_bytes(var_file, "".join(lines).encode("utf-8"))


@dataclass
class StatusPayload:
    ts: float

    # safety / state
    estop: bool
    enabled: bool
    # HAL safety-chain truth. STAT.estop and STAT.enabled are derived from
    # task_state, which iocontrol drives via *edge* detection on this pin.
    # A chain that was already LOW at the time of an estop_reset / machine_on
    # command is silently missed (issue #14). None ⇒ reader snapshot stale
    # or pin unavailable; the existing reader_stale banner surfaces that.
    emc_enable_in: Optional[bool]
    homed: Optional[bool]  # LinuxCNC stat truth (normalized)
    homed_joints: Optional[list]  # per-joint homed mask (configured joints only)
    # Joint LETTERS whose position lies outside the joint's own soft-limit
    # window (gateway_util.joint_window_sides). Non-empty ⇒ motion refuses
    # every world-mode move; the gateway jogs in joint mode meanwhile and the
    # UI says so. None = STAT exposes no joint limits (never silently empty).
    joints_beyond_limit: Optional[List[str]]
    # Per-joint soft-limit window [min, max] (machine units / degrees) as
    # STAT reports it, joint order — LIVE (2026-09-12): the TWP sim switches
    # its Z window by kins mode through a HAL mux (hallib/limit_window.hal),
    # which the INI file the viewer used to draw its machine-bounds box never
    # showed. None = STAT exposes no joint info; a joint whose limits are
    # unreadable is None inside the list (never a synthetic number).
    joint_limits: Optional[List[Optional[List[float]]]]

    # task/motion
    task_mode: Optional[int]
    interp_state: Optional[int]
    paused: Optional[bool]
    state: Optional[int]
    motion_mode: Optional[int]  # TRAJ_MODE_FREE=1, TRAJ_MODE_COORD=2, TRAJ_MODE_TELEOP=3
    inpos: Optional[bool]       # machine is at commanded position
    axis_mask: Optional[int]    # bitmask of configured axes (bit0=X, bit1=Y, bit2=Z, …)
    program_units: Optional[int]  # 1=inch, 2=mm, 3=cm
    current_line: Optional[int]   # interpreter line (read-ahead, ahead of motion_line)
    read_line: Optional[int]      # line being parsed
    call_level: Optional[int]     # subroutine nesting depth

    # offsets and positions
    g5x_index: Optional[int]  # 1-based: 1=G54, 2=G55 … 6=G59 … 9=G59.3 (STAT.g5x_index)
    g5x_offset: Optional[List[float]]
    g92_offset: Optional[List[float]]
    rotation_xy: Optional[float]
    wcs_table: Optional[List[Dict[str, Any]]]  # all 9 WCS slots (G54–G59.3) w/ per-axis + rotation
    # W1 provenance: the table angle each fixture was touched off at (9 entries,
    # None = no stamp). The client refuses a datum-moved claim on a tilted stamp
    # (the row is not table-frame there).
    wcs_prov_a: Optional[List[Optional[float]]]
    # which fixtures' records are unknown (9 entries; None = no A axis): not
    # read from the interpreter yet, or changed and not recorded. Its angle
    # above is None then — and no claim that it was touched off at A=0.
    wcs_prov_open: Optional[List[bool]]
    joint_pos: Optional[List[float]]
    tool_offset: Optional[List[float]]
    machine_pos: Optional[List[float]]
    work_pos: Optional[List[float]]
    dtg: Optional[List[float]]

    # misc
    feed_override: Optional[float]
    spindle_override: Optional[float]
    rapid_override: Optional[float]
    feed_override_enabled: Optional[bool]
    spindle_override_enabled: Optional[bool]
    block_delete: Optional[bool]           # block delete (/) switch
    optional_stop: Optional[bool]          # optional stop (M1) switch
    feed_hold_enabled: Optional[bool]      # feed hold allowed
    adaptive_feed_enabled: Optional[bool]  # adaptive feed active
    current_vel: Optional[float]
    spindle_speed: Optional[float]       # commanded (S word)
    spindle_speed_actual: Optional[float] # after override
    spindle_load: Optional[float]        # load % from configurable HAL pin
    kins_type: Optional[float]           # live motion.switchkins-type (raw HAL value;
                                         # sampled only on switchable-kins configs — None
                                         # = not sampled/reader absent, never a default)
    # Live TWP plane frame — the three pins the TWP remap set_p's at G53.x.
    # UNITS MIRROR THE PINS, including upstream's own asymmetry: pre_rot is
    # RADIANS, the two angles DEGREES. Sampled only on xyzacb-trsrn configs;
    # None = not sampled, never a default. All three or none — a partial trio
    # is not a frame, and the client refuses to build one from it.
    kins_pre_rot: Optional[float]
    kins_primary_angle: Optional[float]
    kins_secondary_angle: Optional[float]
    # Live TWP state from the twp-helper comp (P3 operator surface).
    # Sampled only on xyzacb-trsrn configs; None = not sampled, never a
    # default. twp_plane is the FULL plane definition — [ox,oy,oz (machine
    # frame), zx,zy,zz (plane normal), xx,xy,xz (plane X)] — assembled
    # all-or-nothing from the helper's nine display pins.
    twp_defined: Optional[bool]
    twp_active: Optional[bool]
    twp_plane: Optional[List[float]]
    # The datum the plane rides on (G54 as the remap holds it), TABLE frame —
    # the helper's twp-o*-world pins. None = not sampled.
    twp_datum: Optional[List[float]]
    # Machine-frame A (deg) the HEAD was last oriented at (G53.x). The plane
    # is stored table-relative and rides the workpiece, so it cannot go stale;
    # the head solve can. Raw — the remap's "no orient yet" sentinel (-1e9)
    # rides through so the client interprets it in one place; None still means
    # "not sampled".
    twp_pose_a: Optional[float]
    # TWP-04: the B/C stamps of the same orient (same sentinel/None rules).
    twp_pose_b: Optional[float]
    twp_pose_c: Optional[float]
    spindle_direction: Optional[int]
    active_file: Optional[str]
    # The interpreter's open file after a gateway restart with no load record
    # for this LinuxCNC (Codex R16 XZ-08): named, never loaded or previewed —
    # the operator loads it (or another) to resolve it. None otherwise.
    program_unconfirmed: Optional[str]
    # The loaded program's IDENTITY `<gateway epoch>.<program generation>`
    # (P2b-F1-1, Codex R449 MT449-02): every load is a new one (the same path
    # again, A→B→A); None while no program is proven (nothing loaded, a
    # change pending or unresolved, an unconfirmed open file). Every preview
    # publication names the identity it was parsed for; the page shows only
    # a publication of THIS identity.
    program_id: Optional[str]
    motion_line: Optional[int]
    # Canonical [A, B, C] actual position (degrees) — the gateway's
    # rotary-drift reparse edge compares this against the payload's
    # parse-time seed (W6). Canonical slots, NOT joint order: the seed is
    # slot-based. None = STAT exposes no canonical position.
    rotary_abc: Optional[List[float]]

    # program elapsed (server-authoritative, mid-program reconnects see true value)
    program_elapsed_ms: Optional[int]

    # active modal codes
    gcodes: Optional[List[float]]     # to_float_list of the binding's int codes (×10: G21 = 210)
    mcodes: Optional[List[float]]

    # tool (stat-only)
    tool_number: Optional[int]
    tool_diameter: Optional[float]
    tool_length: Optional[float]   # Z length offset (positive magnitude)
    # The spindle tool's TABLE Z offset with its SIGN — the physical tool the
    # viewer draws (Codex R45 ST-I04: tool_length is a magnitude, and a
    # negative table offset drawn from it put the tip 2 × L off). None: no
    # table row (never the active offset standing in).
    tool_table_z: Optional[float]

    # tool change (HAL iocontrol)
    tool_change_requested: Optional[bool]
    #: The pending request's identity (button gates BG-17, Codex R205): a
    #: confirmation names the request it answers. None while none is pending.
    tool_change_seq: Optional[int]
    tool_change_tool: Optional[int]
    tool_change_info: Optional[dict]

    # probing
    probe_tripped: Optional[bool]
    probe_input: Optional[bool]
    probing: Optional[bool]
    probed_position: Optional[List[float]]

    # external offset (surface compensation)
    eoffset_z: Optional[float]
    eoffset_enabled: Optional[bool]
    comp_method: Optional[int]  # 0=nearest, 1=linear, 2=cubic
    comp_grid_version: Optional[int]
    #: Every configured rotary axis is within ROTARY_ZERO_TOL_DEG of zero.
    #: True on a machine with no rotary axes at all. None when the position is
    #: unreadable — the gate then refuses rather than assuming zero. Surface-map
    #: Z compensation is a 3-AXIS feature (a number for axis Z, added before
    #: the inverse kinematics, valid only with the tool normal to the mapped
    #: surface and the map's XY grid aligned to the work), so probing or
    #: applying it tilted is directionally wrong.
    rotary_at_zero: Optional[bool]
    #: A proven table axis stands off zero (table_turned): a zero probed now
    #: holds for this angle only.
    table_turned: bool
    #: The tool can be tilted or turned against the work here (can_tilt): no
    #: surface map. The page says so before anything is probed for one.
    can_tilt: bool
    #: Why nothing that turns, starts or goes on is admitted there: something
    #: is, or may be, in Z (command_policy.tilt_comp_refusal). None: nothing.
    tilt_refusal: Optional[str]

    # coolant
    flood: Optional[bool]
    mist: Optional[bool]

    # backend-authoritative permission classes (issue #19) — mirror of
    # permissions.ts evaluatePermissions(). The frontend CONSUMES this instead
    # of recomputing. Computed with armed=True (the status payload is a single
    # shared broadcast, so per-client `armed`/`busy` are overlaid client-side).
    # Trailing default so the (unreachable) bare constructor stays valid.
    permissions: Optional[Dict[str, bool]] = None
    # Why each CLOSED gate is closed (U-06, review 2026-09-14): the same
    # first-unmet message a denied command would carry, so a dimmed control
    # can explain itself. Open gates absent.
    permission_reasons: Optional[Dict[str, str]] = None
    # estop/enabled merged with the HAL safety chain (issue #14). Computed ONCE
    # in policy_state_from_payload and broadcast here so the frontend banner/DRO
    # consume the same merged truth the command policy uses — no duplicated merge
    # (review #5). None until the first poll.
    is_estop: Optional[bool] = None
    is_enabled: Optional[bool] = None
    # Home / Unhome per axis (package 3a F-HOME.S2b): per wire axis
    # {letter, joint, home, unhome} — the joint the button addresses and why
    # Home / Unhome is closed (None = open; a home group names its axes).
    # The strip reads the joint for its homed state, never the axis index.
    home_axes: Optional[List[Dict[str, Any]]] = None
    # The HAL reader's snapshot was fresh when this payload was built. The
    # reader-derived POLICY inputs (kins mode, the plane, the eoffset, the
    # tool-change request) count only then; the displayed values keep their
    # last reading and the reader_stale banner says so (button gates BG-12).
    # False by default: a payload that does not say is stale.
    reader_fresh: bool = False
    # Equality-only identity of this publication's plane reader + controller.
    # None if its source was not captured. Never a restore permission.
    plane_session: Optional[str] = None
    # The planner's position in joint order, from this same STAT poll. The
    # guide invalidates a shown solve on a commanded move, not encoder dither.
    joint_commanded_pos: Optional[List[float]] = None
    # A joint is homing (STAT joint[i].homing, the configured joints). None =
    # unreadable — the task-mode gates refuse (button gates BG-04).
    homing_active: Optional[bool] = None
    #: task holds an error of an earlier command (STAT.state == RCS_ERROR,
    #: until the next command it reads): commands that need a controller at
    #: rest are refused, Manual is the way out (3b-2 A). None: not read
    controller_error: Optional[bool] = None
    # SL (plan SL v1–v5): the soft-limit states per wire axis ([] none, None
    # unknown — every jog closes), and the move-off record (None: none). The
    # jog buttons, the keyboard and the gamepad read ONE rule from both.
    limit_state: Optional[List[Dict[str, Any]]] = None
    move_off: Optional[Dict[str, Any]] = None


_CAPTURE_OFFSET_EPS = 1e-6  # matches the remap's rotary_offsets_nonzero


def capture_rotary_offsets_clean(wcs_table, g92_offset) -> bool:
    """G54's A/B/C row AND G92's rotary components all ~0 — the capture-gate
    mirror of the remap's rotary_offsets_nonzero (g683 refuses those states
    loudly; the button closes for them with the reason). None/absent/short
    inputs read DIRTY (closed): a gate that cannot see the offsets must
    refuse, never assume clean. Pure; unit-tested."""
    try:
        row = wcs_table[0]
        rot = [float(row[k]) for k in ("a", "b", "c")]
        g92r = [float(g92_offset[i]) for i in range(3, 6)]
    except (TypeError, KeyError, IndexError, ValueError):
        return False
    return all(abs(v) <= _CAPTURE_OFFSET_EPS for v in rot + g92r)


def capture_g92_xyz_clean(g92_offset) -> bool:
    """G92 X/Y/Z all ~0 — a live G92 would displace the captured plane origin
    (#<_x> includes it; G68.3's origin words are G54-relative). None/short
    reads DIRTY (closed). Pure; unit-tested."""
    try:
        g92l = [float(g92_offset[i]) for i in range(3)]
    except (TypeError, IndexError, ValueError):
        return False
    return all(abs(v) <= _CAPTURE_OFFSET_EPS for v in g92l)


#: Canonical Z bit of STAT.axis_mask.
_Z_AXIS_BIT = 1 << 2


def _no_z_axis(axis_mask) -> bool:
    """A machine without a Z, as READ: a mask of 0 names no machine at all, so
    it explains no missing pin (Codex R842 MT-I352)."""
    try:
        mask = int(axis_mask)
    except (TypeError, ValueError):
        return False
    return mask > 0 and not mask & _Z_AXIS_BIT


def eoffset_state(value, reader_fresh: bool, axis_mask) -> Optional[bool]:
    """Surface compensation's Z eoffset as a policy input: True / False, or
    None = unknown (closed). A stale reader is unknown. A fresh reader without
    the pin is unknown on a machine with a Z axis (the pin failed to read) —
    and off on a machine without one: there is no axis.z.eoffset-enable to be
    on (BG-12, Codex R203: a declaration, not a guess). Pure."""
    if not reader_fresh:
        return None
    if value is not None:
        return bool(value)
    return False if _no_z_axis(axis_mask) else None


def eoffset_flat(value, reader_fresh: bool, axis_mask, per_mm) -> Optional[bool]:
    """Does Z carry nothing of an external offset? The enable does not say:
    motion keeps what is left when it goes (Codex R842 MT-I350). None = not
    known, by eoffset_state's rule. `per_mm`: STAT.linear_units; not read: the
    smaller of the two units. Pure."""
    if not reader_fresh:
        return None
    if value is None:
        return True if _no_z_axis(axis_mask) else None
    try:
        z = float(value)
    except (TypeError, ValueError):
        return None
    return abs(z) <= _comp_proof.none_in(per_mm) if math.isfinite(z) else None


def policy_reader_fields(hal) -> Dict[str, Any]:
    """The payload's reader-derived POLICY inputs from ONE reader snapshot, in
    the payload's names and conversions (admission package stage 1, Codex
    R682): the gateway's current controller read builds a payload-shaped
    object from them and runs policy_state_from_payload on it, so the
    snapshot and the current read follow one rule (the payload build sets the
    same fields from reader_get — test_admission_fields holds the two equal).
    `hal` None: no fresh snapshot of the live connection — every field
    unknown, reader_fresh False. A field the snapshot lacks is None. Pure."""
    def get(name):
        return None if hal is None else hal.get(name)
    twpd, twpa = get("twp_defined"), get("twp_active")
    return dict(
        reader_fresh=hal is not None,
        emc_enable_in=get("emc_enable_in"),
        kins_type=get("kins_type"),
        twp_defined=None if twpd is None else bool(twpd),
        twp_active=None if twpa is None else bool(twpa),
        twp_pose_a=get("twp_pose_a"), twp_pose_b=get("twp_pose_b"), twp_pose_c=get("twp_pose_c"),
        eoffset_enabled=get("z_eoffset_enable"), eoffset_z=get("z_eoffset"),
        tool_change_requested=get("tool_change"),
    )


def interp_terms(interp, paused) -> Dict[str, bool]:
    """The interpreter's policy terms from STAT.interp_state / STAT.paused —
    one rule for the snapshot and the gateway's current read (Codex R216).
    An unread interpreter state is UNKNOWN, not idle (BG-12): every idle /
    running / paused gate closes and says so. INTERP_PAUSED counts as paused
    even if the STAT.paused flag lags — matching update_program_timer;
    otherwise both pause and resume close in that transient and the
    operator can't resume a paused program (review #1). Pure."""
    known = interp is not None
    is_paused = known and (bool(paused) or interp == linuxcnc.INTERP_PAUSED)
    return dict(interp_known=known,
                is_idle=known and interp == linuxcnc.INTERP_IDLE,
                is_running=(not is_paused) and interp in (linuxcnc.INTERP_READING, linuxcnc.INTERP_WAITING),
                is_paused=is_paused)


def homed_of(homed_val, joints) -> Optional[bool]:
    """Every configured joint homed. STAT.homed is a fixed-length tuple of int
    (one slot per possible joint, e.g. length 16); STAT.joints is the
    configured count — sliced to it so unused slots don't drag homed False.
    None when either is unread. Pure."""
    if not homed_val or not joints:
        return None
    return all(bool(x) for x in homed_val[:joints])


def joint_windows_of(jpos, jinfo, joints) -> Optional[Tuple[Dict[int, str], List[int]]]:
    """The configured joints against their own soft-limit windows, from one
    STAT read (`joint_actual_position`, `joint`, `joints`): ({joint: side},
    [joints not read]) — gateway_util.joint_window_sides; None when the
    arrays themselves were not read. ONE calculation for the published
    `joints_beyond_limit` and for the jog's own current read (admission
    package stage 2). A malformed array raises; the caller says so. Pure."""
    if jpos is None or not jinfo:
        return None
    nj = int(joints or 0) or len(jinfo)
    lims = [(j.get("min_position_limit"), j.get("max_position_limit"))
            if isinstance(j, dict) else (None, None) for j in jinfo[:nj]]
    return joint_window_sides(list(jpos)[:nj], lims + [(None, None)] * (nj - len(lims)))


def homing_active_of(jinfo, joints) -> Optional[bool]:
    """Homing under way on a configured joint (button gates BG-04): None when
    STAT lists no joints or a joint lacks the flag — never "no". A malformed
    list raises; the caller says so. Pure."""
    if not jinfo:
        return None
    nj = int(joints or 0) or len(jinfo)
    flags = [j.get("homing") if isinstance(j, dict) else None for j in jinfo[:nj]]
    return None if any(f is None for f in flags) else any(bool(f) for f in flags)


def joint_linear_of(jinfo, joints) -> Optional[Tuple[bool, ...]]:
    """Per configured joint: is it a LINEAR joint (STAT joint[i].jointType
    1)? None when STAT lists no joints or a type is missing or unknown —
    every place then compares exactly (Q-F16-1 v3.2 §10). Pure."""
    if not jinfo:
        return None
    try:
        nj = int(joints or 0) or len(jinfo)
        types = [j.get("jointType") if isinstance(j, dict) else None for j in jinfo[:nj]]
    except (TypeError, ValueError, AttributeError):
        return None
    if any(t not in (1, 2) for t in types):
        return None
    return tuple(t == 1 for t in types)


def joint_count_of(joints) -> Optional[int]:
    """STAT.joints as the configured joint count: a positive int, else None
    (unread, zero, a bool or another type) — never the length of a list
    (Codex R738 MT-I197). Pure."""
    if isinstance(joints, bool) or not isinstance(joints, int) or joints <= 0:
        return None
    return joints


def axis_linear_of(axis_mask) -> Optional[Tuple[bool, ...]]:
    """Per configured axis in canonical order (the axis-ordered vectors'
    layout): is it a length (X Y Z U V W)? None without a mask. Pure."""
    try:
        m = int(axis_mask or 0)
    except (TypeError, ValueError):
        return None
    if not m:
        return None
    lin = (True, True, True, False, False, False, True, True, True)
    return tuple(lin[i] for i in range(9) if m & (1 << i))


def quiet_reason(st, reader_stale: bool, eoffset_ref: Optional[float],
                 tol: float, queued_mdi: Optional[int]) -> Tuple[Optional[str], Optional[float]]:
    """The quiet send's P1 rule (Q-F16-1 v3.1 A, v3.2 §7): None when the ONLY
    reason for the fast poll is the MDI/AUTO mode — the state read, the
    interpreter idle and not paused, the MDI queue known empty (read in the
    same poll — Codex R653 MT-I117), a finite velocity within the bound and
    in position, no tool change, no homing, the eoffset steady. Else the
    reason (for the trace).
    MANUAL (and anything but MDI/AUTO) is "mode": the poller already runs at
    the idle rate there and every publication is sent. The eoffset is steady
    while within `tol` of a reference that follows it; a step past it is one
    active cycle and the new reference. Returns (reason, the reference)."""
    if st is None or reader_stale:
        return "unknown", None
    if (getattr(st, "interp_state", None) is None or getattr(st, "task_mode", None) is None
            or getattr(st, "current_vel", None) is None or getattr(st, "inpos", None) is None):
        return "unknown", None
    if st.task_mode not in (linuxcnc.MODE_MDI, linuxcnc.MODE_AUTO):
        return "mode", eoffset_ref
    if st.interp_state != linuxcnc.INTERP_IDLE:
        return "interp", eoffset_ref
    if getattr(st, "paused", None) is not False:
        return "paused", eoffset_ref
    if queued_mdi is None:
        return "mdi_queue_unknown", eoffset_ref
    if queued_mdi != 0:
        return "mdi_queue", eoffset_ref
    v = st.current_vel
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
        return "velocity_unknown", eoffset_ref
    if abs(v) > 0.001:
        return "motion", eoffset_ref
    if st.inpos is not True:
        return "inpos", eoffset_ref
    if getattr(st, "tool_change_requested", None) is not False:
        return "tool_change", eoffset_ref
    if getattr(st, "homing_active", None) is not False:
        return "homing", eoffset_ref
    e = getattr(st, "eoffset_z", None)
    if not isinstance(e, (int, float)) or isinstance(e, bool) or not math.isfinite(e):
        return "eoffset_unknown", None
    if eoffset_ref is None or abs(e - eoffset_ref) > tol:
        return "eoffset", float(e)
    return None, eoffset_ref


def policy_state_from_payload(p: "StatusPayload", armed: bool,
                              kins_switchable: bool = True,
                              twp_capable: bool = False,
                              identity_first: bool = False,
                              trip_unacked: bool = True,
                              coord_without_homing: bool = False,
                              spindle_before_homing: bool = False,
                              joint_jog_before_homing: bool = False,
                              comp_ask: Optional[str] = None,
                              comp_coming: bool = False,
                              kins_read: bool = False,
                              per_mm: Optional[float] = None,
                              table_axes: FrozenSet[str] = frozenset(),
                              plane_orienting: bool = False) -> _PolicyMachineState:
    """Build the command-policy MachineState from a status snapshot.

    `kins_switchable` is the machine's kins DECLARATION (gateway
    _kins_is_switchable), not a status field: it decides whether a missing
    kins_type means "identity, certainly" or "unknown" (closed touch-off
    gates). Defaults to True — unknown — so a caller that does not say what
    the machine is gets the closed reading.

    `twp_capable` / `identity_first` are declaration facts too (gateway
    _twp_capable / _identity_first): whether the TWP remap stack owns
    G59–G59.3 and plane actions exist at all, and which raw switchkins type
    is identity on this kins family. Both default CLOSED (no TWP rules, the
    module's own identityfirst default) — see command_policy.MachineState.

    `trip_unacked` (gateway _unacked_trip), `coord_without_homing` (motion's
    kinType identity AND NO_FORCE_HOMING) and `spindle_before_homing` (the
    WEBUI_SPINDLE_BEFORE_HOMING switch) are gateway facts for the recovery,
    the task-mode and the manual-spindle gates (button gates D);
    `joint_jog_before_homing` (the WEBUI_JOINT_JOG_BEFORE_HOMING switch with
    a valid joint order, package E) for the jog gate; each defaults CLOSED.
    `table_axes`: the rotary axes proven to carry the work (gateway
    _table_axes); none said, every rotary counts as the head's.
    `comp_ask` is the compensation's open question (gateway _comp_asks),
    `comp_coming` its ON that is still on its way (gateway _comp_coming).

    The estop/enabled HAL-merge lives here (issues #14 + #19): STAT.estop/enabled
    merged with the safety chain (emc_enable_in). poll_status broadcasts the
    result as is_estop/is_enabled, which the frontend banner/DRO consume — so the
    merge rule exists in ONE place (review #5). `armed` is supplied by the caller
    — True for the shared broadcast, the real per-client value for enforcement.

    `busy` is intentionally absent (see command_policy module docstring): it is a
    per-tab client debounce the gateway can't observe, overlaid client-side."""
    # The HAL reader's values are policy inputs only while it is fresh
    # (button gates BG-12): a stale snapshot keeps its last reading, and a
    # last "identity" / "no compensation" / "no request" is no answer now.
    fresh = getattr(p, "reader_fresh", False) is True

    def _reader(name):
        return getattr(p, name, None) if fresh else None

    emc, axis_mask = p.emc_enable_in, getattr(p, "axis_mask", None)
    return _PolicyMachineState(
        armed=armed,
        is_estop=bool(p.estop) or (emc is False),
        is_enabled=bool(p.enabled) and (emc is not False),
        is_homed=bool(p.homed),
        **interp_terms(p.interp_state, p.paused),
        eoffset_enabled=eoffset_state(_reader("eoffset_enabled"), fresh, axis_mask),
        tool_change_pending=(None if (_tc := _reader("tool_change_requested")) is None
                             else bool(_tc)),
        # None = the axes or their position are not read: the gate that asks
        # says so and refuses.
        rotary_at_zero=p.rotary_at_zero,
        head_upright=head_upright(getattr(p, "rotary_abc", None), axis_mask, table_axes),
        can_tilt=can_tilt(axis_mask, kins_switchable, kins_read),
        z_flat=eoffset_flat(_reader("eoffset_z"), fresh, axis_mask, per_mm),
        frame_read=bool(kins_read) and axes_read(axis_mask),
        # Touch-off gates (2026-08-30): the kins mode × active fixture rule.
        # kins_type is the raw switchkins pin (float) — rounded here, once.
        kins_switchable=bool(kins_switchable),
        twp_capable=bool(twp_capable),
        identity_first=bool(identity_first),
        # getattr: a partial payload (test doubles, an older envelope) reads as
        # UNKNOWN — the closed gate — never as identity/G54.
        kins_type=(None if (_kt := _reader("kins_type")) is None
                   else int(round(float(_kt)))),
        g5x_index=(None if (_gi := getattr(p, "g5x_index", None)) is None else int(_gi)),
        twp_active=(_reader("twp_active") is True),
        # Table A at the datum within the provenance window; an absent
        # canonical position reads as NOT at zero (closed), like the rotary
        # rule above.
        a_at_zero=((_ra := getattr(p, "rotary_abc", None)) is not None and len(_ra) > 0
                   and abs(float(_ra[0])) <= PROV_A_EPS),
        # Capture-plane gate inputs (2026-08-31): absent table/offset data
        # reads CLOSED, like every rule above.
        twp_defined=(_reader("twp_defined") is True),
        # Head aligned with the plane (TWP-04): the A/B/C orient stamp vs the
        # live rotaries; unknown (no stamp, sentinel, missing reading) is
        # CLOSED, never "aligned".
        twp_aligned=(twp_head_aligned(
            (_reader("twp_pose_a"), _reader("twp_pose_b"), _reader("twp_pose_c")),
            getattr(p, "rotary_abc", None), _reader("twp_defined")) is True),
        rotary_offsets_clean=capture_rotary_offsets_clean(
            getattr(p, "wcs_table", None), getattr(p, "g92_offset", None)),
        g92_xyz_clean=capture_g92_xyz_clean(getattr(p, "g92_offset", None)),
        # Standstill for the G30 capture (Codex R25 OP-I02); unreadable = None.
        motion_still=motion_still_of(getattr(p, "inpos", None), getattr(p, "current_vel", None)),
        # Button gates D: the task mode (G30 synch, the manual spindle's
        # exception), homing under way (the mode switch), and the gateway's
        # own facts — every one unread / unsaid reads CLOSED.
        task_mode=getattr(p, "task_mode", None),
        homing_active=getattr(p, "homing_active", None),
        coord_without_homing=bool(coord_without_homing),
        trip_unacked=bool(trip_unacked),
        spindle_before_homing=bool(spindle_before_homing),
        joint_jog_before_homing=bool(joint_jog_before_homing),
        comp_ask=comp_ask,
        comp_coming=bool(comp_coming),
        plane_orienting=bool(plane_orienting),
    )


_T = TypeVar("_T")


class PollFailed(RuntimeError):
    """LinuxCNC did not answer the poll itself — the ONE failure of a status
    cycle that speaks against the connection (stage 3, G1)."""


#: a fixture's numbers in the parameter file: number -> (row, field)
_WCS_VARS: Dict[str, Tuple[int, str]] = {
    str(base + n): (i, key) for i, base in enumerate(WCS_BASES)
    for n, key in [*((j + 1, k) for j, k in enumerate(WCS_AXIS_KEYS)), (10, "r")]}

#: the first sight of the open file waits so long for the load record
RECORD_WAIT_S = 2.0


def parameter_file_of(ini_path: str) -> Optional[str]:
    return linuxcnc.ini(ini_path).find("RS274NGC", "PARAMETER_FILE")


class StatusRuntime:
    def __init__(
        self,
        *,
        get_stat: Callable[[], Any],
        get_err: Callable[[], Any],
        reader_get: Callable[[str], Any],
        get_tool_tbl_path: Callable[[], Optional[str]],
        load_tool_library: Callable[[], dict],
        get_fb_scale: Callable[[], float],
        get_kins_switchable: Callable[[], bool] = lambda: True,
        get_kins_read: Callable[[], bool] = lambda: False,
        get_twp_capable: Callable[[], bool] = lambda: False,
        get_identity_first: Callable[[], bool] = lambda: False,
        get_trip_unacked: Callable[[], bool] = lambda: True,
        get_comp_ask: Callable[[], Optional[str]] = lambda: None,
        get_comp_coming: Callable[[], bool] = lambda: False,
        get_plane_orienting: Callable[[], bool] = lambda: False,
        get_coord_without_homing: Callable[[], bool] = lambda: False,
        get_spindle_before_homing: Callable[[], bool] = lambda: False,
        get_joint_jog_before_homing: Callable[[], bool] = lambda: False,
        get_table_axes: Callable[[], FrozenSet[str]] = frozenset,
        get_reader_fresh: Callable[[], bool] = lambda: False,
        get_plane_snapshot: Optional[Callable[[Any], Optional[Tuple[Optional[str], Mapping[str, Any]]]]] = None,
        get_home_axes: Callable[[], Optional[List[Dict[str, Any]]]] = lambda: None,
        get_soft_limit: Callable[[Any], Tuple[Optional[List[Dict[str, Any]]], Optional[List[str]]]] = lambda _p: ([], None),
        get_prov_a: Callable[[], Optional[List[Optional[float]]]] = lambda: None,
        get_prov_open: Callable[[], Optional[List[bool]]] = lambda: None,
        get_instance: Callable[[], Optional[tuple]] = lambda: None,
        load_record_path: Optional[str] = None,
        epoch: str = "",
        in_cycle: Callable[[], bool] = lambda: False,
        parameter_file: Callable[[str], Optional[str]] = parameter_file_of,
        store_polled: Callable[[Any, Callable[[], None]], None] = lambda _stat, put: put(),
    ) -> None:
        # the INI's PARAMETER_FILE — the gateway opens an INI one way (_ini_open)
        self._parameter_file = parameter_file
        # what a poll of `stat` keeps beyond its own picture: only while that
        # status channel is the published connection's (Codex R835 MT-I337)
        self._store_polled = store_polled
        # is this the status cycle? It waits for no file: what it needs of one
        # is read beside it (side_read.py). Any other caller reads here.
        self._in_cycle = in_cycle
        self._get_stat = get_stat
        # called right behind each STAT poll, in its thread, with the stat: who
        # looks at the controller in step with the poll (3b-2 C)
        self.on_poll: Optional[Callable[[Any], None]] = None
        # the quiet send's place types (Q-F16-1 v3.2 §10), set per poll
        self.joint_linear: Optional[Tuple[bool, ...]] = None
        # the CONFIGURED joint count of the same poll (STAT.joints), a
        # positive int or None — checked apart from the type list (Codex
        # R738 MT-I197: a short list must not shrink the count)
        self.joint_count: Optional[int] = None
        self.axis_linear: Optional[Tuple[bool, ...]] = None
        self.pos_origin: Dict[str, str] = {}
        self.queued_mdi: Optional[int] = None
        self._epoch = epoch   # the gateway process's epoch: the program identity's first part
        # Kins declaration for the touch-off gates; default "unknown" = closed
        # (see policy_state_from_payload). The gateway wires _kins_is_switchable,
        # _twp_capable and _identity_first (TWP-08).
        self._get_kins_switchable = get_kins_switchable
        self._get_kins_read = get_kins_read
        self._get_twp_capable = get_twp_capable
        self._get_identity_first = get_identity_first
        # Button gates D: the unacknowledged trip, COORD without homing, the
        # spindle-before-homing switch — CLOSED defaults (the gateway wires them).
        self._get_trip_unacked = get_trip_unacked
        self._get_comp_ask = get_comp_ask
        self._get_comp_coming = get_comp_coming
        self._get_plane_orienting = get_plane_orienting
        self._get_coord_without_homing = get_coord_without_homing
        self._get_spindle_before_homing = get_spindle_before_homing
        self._get_joint_jog_before_homing = get_joint_jog_before_homing
        self._get_table_axes = get_table_axes
        # The reader's freshness at build time — the policy inputs it feeds
        # count only while it is fresh (BG-12). Default stale = closed.
        self._get_reader_fresh = get_reader_fresh
        self._get_plane_snapshot = get_plane_snapshot
        self._get_home_axes = get_home_axes
        self._get_soft_limit = get_soft_limit
        self._get_prov_a = get_prov_a
        self._get_prov_open = get_prov_open
        self._get_err = get_err
        self._reader_get = reader_get
        self._get_tool_tbl_path = get_tool_tbl_path
        self._load_tool_library = load_tool_library
        self._get_fb_scale = get_fb_scale
        # WCS cache. The list object is STABLE for the runtime's lifetime —
        # gateway offset handlers mutate rows in place through a rebound
        # reference; payloads carry row copies, never the rows themselves.
        self.wcs_cache: List[Dict[str, Any]] = [
            {"name": n, "x": 0.0, "y": 0.0, "z": 0.0, "a": 0.0, "b": 0.0,
             "c": 0.0, "u": 0.0, "v": 0.0, "w": 0.0, "r": 0.0}
            for n in WCS_NAMES
        ]
        self._wcs_var_file_mtime: Optional[float] = None
        # Memoized resolved var-file path, keyed by the active INI filename
        # (P2.1): PARAMETER_FILE is static for a given INI, so the INI parse
        # runs once per INI, not per 30 Hz poll. Cleared on reconnect.
        # One value: read and stored from several threads.
        self._var_file_path_cache: Tuple[Optional[str], Optional[str]] = (None, None)
        self._var_path_epoch = 0        # a path asked for before the invalidation is not kept after it
        # the file's rows, read beside the status; what was read before the
        # gateway wrote the file or asked for it anew is no answer
        self._var_epoch = 0
        self._var_side = SideRead("parameter file", self._read_var_rows, refresh_s=0.1)
        # what the gateway knows of a row and the file does not: (the file's
        # time then, the row, its fields). A file of that time or older was
        # written before it and leaves these fields alone.
        self._var_ahead: Optional[Tuple[Optional[float], int, frozenset]] = None
        self._var_lock = threading.Lock()   # the rows and `_var_ahead`: one step (poll thread, event loop)
        # Program timer (server-authoritative elapsed clock)
        self._program_start_mono: Optional[float] = None
        # The manual tool-change request's identity (button gates BG-17):
        # a new number on every observed rising edge of iocontrol's
        # tool-change and on a tool change while it stays raised — the next
        # request came between two polls. A confirmation names its number.
        self.tool_change_seq = 0
        self.tool_change_tool: Optional[int] = None
        self._tc_prev: Optional[bool] = None
        self._program_paused_accum_ms = 0
        self._program_pause_start_mono: Optional[float] = None
        self._program_active_last = False
        self._program_paused_last = False
        # what the tool of a pending change is, by its request
        self._tc_info = SideRead("tool of the change", self._read_tc_info, refresh_s=1.0)
        # The loaded program (gateway_util.LoadedProgram): STAT.file flips to
        # subroutine paths while they run and can stay on one after an MDI
        # error, so active_file changes only from a load context — the
        # gateway's load_file / unload_file call request_load / request_unload.
        self.program = LoadedProgram()
        # Its proof across a gateway restart: the load record, per LinuxCNC
        # instance (read once before the first sight, written on change).
        self._get_instance = get_instance
        self._load_record_path = load_record_path
        self._record_read = False
        self._record_side = SideRead("load record", self._read_record)
        self._record_since: Optional[float] = None      # it is awaited since
        self._record_job: Optional[threading.Thread] = None
        self._record_tried = -math.inf
        self._canon_side = SideRead("program path", canonical_path, refresh_s=2.0)
        self._recorded: Any = object()   # sentinel: nothing written yet
        # the record file and `_recorded`: asked and written in one step — a
        # publication begun before a load cannot land on its withdrawal
        # (Codex R702 MT-I154). Held over disk work, so taken by the poller's
        # thread and the withdrawal's, never on the event loop.
        self._record_lock = threading.Lock()
        self._changing = False            # a load/unload between withdraw and request (R17 XZ-08)
        self._record_failing = False      # one trace per failure streak, not per tick
        # Warn-once flags (re-armed on reconnect so a STAT field that
        # disappears across a reconnect produces a fresh log line)
        self._machine_pos_warned = False
        self._spindle_warned = False
        self._err_poll_warned = False

    # ---- invalidation hooks (reconnect paths) ----

    def invalidate_var_file_path(self) -> None:
        """Another connection, or none (P2.1): the var-file path is resolved
        on the next use, and what was read of the file for the old one is no
        row of the new one's (Codex R836 MT-I340)."""
        with self._var_lock:
            self._var_path_epoch += 1
        self._var_file_path_cache = (None, None)

    def mark_var_file_written(self, path: str, at: Optional[float]) -> None:
        """The GATEWAY just wrote the var file (provenance rows, probe vars);
        `at`: its time since, read by the caller (never on the loop).
        Adopt its new mtime so the next poll does not reseed all nine axis
        rows from disk — those disk rows are the shutdown-stale values and
        would clobber a row the gateway seeded from the live datum."""
        with self._var_lock:
            self._wcs_var_file_mtime = at
            if at is not None and self._var_ahead is not None:
                # our write carries the file's old rows on: still behind
                self._var_ahead = (at, *self._var_ahead[1:])
            self._var_epoch += 1

    def var_file_time(self) -> Optional[float]:
        """The parameter file's time now; asks the disk, never on the loop."""
        path = self.resolve_var_file_path()
        try:
            return os.path.getmtime(path) if path else None
        except OSError:
            return None

    def adopt_wcs_row(self, index: int, row: Dict[str, float], file_at: Optional[float]) -> None:
        """Take over fields of a fixture row the file does not hold yet (M535
        wrote them in the interpreter). `file_at`: the file's time after that
        write, read before this — rows of that file, also those a read under
        way brings later, do not overwrite them; the next synch's do. None:
        it could not be read — then the first time read after this stands for
        it, and only a later one lifts it (Codex R817 MT-I300)."""
        with self._var_lock:
            if row:
                self._var_ahead = (file_at, index, frozenset(row))
                self._var_epoch += 1        # what was asked before answers nothing any more
            self.wcs_cache[index].update(row)

    def put_wcs_cells(self, cells: Iterable[Tuple[int, str, float]]) -> None:
        """What a command read back of the rows it wrote: (index, field,
        value), in place, each row object kept. No rule here: whether it is
        taken over is asked before (the gateway's _owned_store)."""
        for i, field, value in cells:
            self.wcs_cache[i][field] = value

    def invalidate_wcs_mtime(self) -> None:
        """Force re-seed of the WCS cache from the var file on next poll."""
        with self._var_lock:
            self._wcs_var_file_mtime = None
            self._var_epoch += 1

    def reset_warn_flags(self) -> None:
        self._machine_pos_warned = False
        self._spindle_warned = False
        self._err_poll_warned = False

    # ---- STAT helpers ----

    def safe_get(self, attr: str, default=None):
        stat = self._get_stat()
        if stat is None:
            return default
        return getattr(stat, attr, default)

    def normalize_homed(self, homed_val, safe_get: Optional[Callable[..., Any]] = None) -> Optional[bool]:
        """LinuxCNC homed confirmation. STAT.homed is a fixed-length tuple of int
        (one slot per possible joint, e.g. length 16); STAT.joints is the configured
        joint count. Slice to that count so unused slots don't drag homed False."""
        safe_get = safe_get or self.safe_get
        return homed_of(homed_val, safe_get("joints", 0))

    # `safe_get`: the reader of ONE status image (the poll's); without it, of the
    # connection there is now
    def get_spindle_override(self, safe_get: Optional[Callable[..., Any]] = None) -> Optional[float]:
        safe_get = safe_get or self.safe_get
        val = safe_get("spindle_override", None)
        if val is not None:
            try:
                result = float(val)
                if result > 0:
                    return result
            except (TypeError, ValueError):
                pass  # safe-silent: fallback chain handles below

        spindles = safe_get("spindle", None)
        if spindles is not None:
            try:
                s0 = spindles[0]
                if hasattr(s0, 'override'):
                    return float(s0.override)
                if isinstance(s0, dict) and 'override' in s0:
                    return float(s0['override'])
            except (IndexError, AttributeError, TypeError, ValueError, KeyError):
                pass  # safe-silent: last fallback, caller handles None

        return None

    def get_spindle_override_enabled(self, safe_get: Optional[Callable[..., Any]] = None) -> Optional[bool]:
        """Spindle 0's override switch (M51): the spindle row's
        `override_enabled` — 2.9.4 has no `stat.spindle_override_enabled` (the
        read of that name always got its default True). None when unread:
        never "enabled" for missing data (the UI reads only `=== true`)."""
        safe_get = safe_get or self.safe_get
        spindles = safe_get("spindle", None)
        try:
            return bool(spindles[0]["override_enabled"]) if spindles else None
        except (IndexError, KeyError, TypeError):
            return None

    def stat_poll_timed(self, caller: str = "?") -> None:
        """Drop-in replacement for STAT.poll() that times the call and emits
        `stat.poll_slow` on >30 ms. Use from main-thread call sites (handlers)
        so we can localize storm-time GIL contention. The shared poller has
        its own inline probe inside poll_status."""
        stat = self._get_stat()
        if stat is None:
            return
        t0 = time.monotonic()
        stat.poll()
        dt_ms = (time.monotonic() - t0) * 1000
        if dt_ms > 30:
            _trace.emit("stat.poll_slow", level="warn",
                        duration_ms=round(dt_ms, 1), caller=caller)

    # ---- WCS / var-file caches ----

    def program_tick(self, raw_file, interp_idle: bool, now: float) -> Optional[str]:
        """One status tick of the loaded program (gateway_util.LoadedProgram):
        before the first sight, restore the gateway's own load record for
        this LinuxCNC instance; after it, record every change of the loaded
        program — the proof a restarted gateway adopts it by. Events traced.
        Returns the loaded program."""
        raw = raw_file or None
        proven, (resolved, canon) = self._proof_known(), self._resolved(raw)
        for tag, fields in (self.program.update_resolved(raw, canon, interp_idle, now) if proven and resolved
                            else self.program.deadlines(now)):
            _trace.emit(tag, level="info", **fields)
        self._keep_record()
        return self.program.loaded

    def _resolved(self, raw: Optional[str]) -> Tuple[bool, Optional[str]]:
        """(known, the open file's canonical path)."""
        if raw is None:
            return True, None
        if not self._in_cycle():
            return True, canonical_path(raw)
        answer = self._canon_side.ask(raw)
        canon = answer.value if answer.ready else self.program.resolved(raw)
        return canon is not None, canon

    def _read_record(self, instance: tuple) -> Any:
        """The load record of `instance`: None, LOAD_RECORD_UNSETTLED, or its
        program and that one's canonical path."""
        record = read_load_record(self._load_record_path, instance)
        return record if record is None or record == LOAD_RECORD_UNSETTLED else (record[0], canonical_path(record[0]))

    def _proof_known(self) -> bool:
        """May the first sight be judged — is the load record read, or none to
        come? One that cannot be read proves nothing, nor does one the disk
        does not give within RECORD_WAIT_S: it is asked for no more."""
        if self._record_read or self.program.seen or self.program.record_void or not self._load_record_path:
            return True
        instance = self._get_instance()
        if instance is None:
            return True
        answer = self._look(self._record_side, instance)
        if not answer.ready and answer.why is None:
            since = self._record_since = self._record_since or time.monotonic()
            if time.monotonic() - since < RECORD_WAIT_S:
                return False
            _trace.emit("status.load_record_late", level="warn", path=self._load_record_path)
        self._record_read = True
        if answer.value == LOAD_RECORD_UNSETTLED:
            self.program.restore_unsettled()
        elif answer.value is not None:
            self.program.restore_resolved(*answer.value)
        return True

    def _keep_record(self) -> None:
        """`_record_loaded_program`, from the cycle in a thread of its own —
        only when there is something to write, again after RETRY_S."""
        if not self._in_cycle():
            self._record_loaded_program()
            return
        prog = self.program.view
        if (not self._load_record_path or self._changing or not prog.seen or prog.change_pending
                or prog.loaded == self._recorded or self._get_instance() is None
                or (self._record_job is not None and self._record_job.is_alive())
                or (self._record_failing and time.monotonic() - self._record_tried < RETRY_S)):
            return
        self._record_tried = time.monotonic()
        self._record_job = threading.Thread(target=self._record_loaded_program, name="load-record", daemon=True)
        self._record_job.start()

    def _record_loaded_program(self) -> None:
        """A settled record only for a settled state: never while a change is
        under way (withdrawn, sent, not yet observed) — that would prove the
        old program again (Codex R17 XZ-08)."""
        if not self._load_record_path or not self._record_lock.acquire(blocking=False):
            return      # a load or unload withdraws it just now: the next tick asks again
        try:
            # `_changing` FIRST: the other way round a whole load fits between
            # the two reads, and the old program is written over its withdrawal
            if self._changing:
                return
            prog = self.program.view
            if not prog.seen or prog.change_pending or prog.loaded == self._recorded:
                return
            instance = self._get_instance()
            if instance is None:
                return
            try:
                write_load_record(self._load_record_path, instance, prog.loaded)
                self._recorded = prog.loaded
                self._record_failing = False
            except OSError as e:
                # Retried every tick until it works — the record keeps
                # saying "under way" meanwhile; traced once per streak.
                if not self._record_failing:
                    _trace.emit("status.load_record_failed", level="warn",
                                exc=type(e).__name__, msg=str(e))
                self._record_failing = True
        finally:
            self._record_lock.release()

    def begin_program_change(self) -> None:
        """A load or unload is about to reach the interpreter: from here to
        end_program_change() no settled record and no program write — after
        it the load's own window holds the record until the change is
        observed (Codex R17 XZ-08). Its next step: withdraw_load_proof()."""
        self._changing = True
        self.program.void_record()

    def withdraw_load_proof(self) -> bool:
        """The record stops proving the old program, before the interpreter
        changes. In a THREAD: it writes a file and waits for a publication
        under way. False when the old proof could not be withdrawn: the
        caller changes nothing. Come late — its command gave up meanwhile —
        it leaves the proof as it is; given up during the write, the next
        settled tick writes the record again."""
        instance = self._get_instance() if self._load_record_path else None
        if instance is None:
            return True     # no record a restart could adopt
        with self._record_lock:
            if not self._changing:
                return False
            withdrawn = withdraw_load_record(self._load_record_path, instance)
            if withdrawn:
                self._recorded = object()   # the next settled state is written
        if not withdrawn:
            _trace.emit("status.load_record_failed", level="error", during="withdraw",
                        path=self._load_record_path)
        return withdrawn

    def end_program_change(self) -> None:
        """The change's handler is through — after it said what came of it
        (LoadedProgram.open_answered, request_unload, abandon_change)."""
        self._changing = False

    @property
    def program_changing(self) -> bool:
        """A load or unload is between its request and the interpreter's
        answer — a program write must not publish meanwhile (button gates
        BG-14)."""
        return self._changing

    def resolve_var_file_path(self) -> Optional[str]:
        """Resolve absolute path to the LinuxCNC var file from the active INI.

        Memoized by INI filename so the INI parse runs once per INI, not on every
        30 Hz poll. A successful resolve AND a configured-but-absent PARAMETER_FILE
        are both cached (both stable for the INI); only a transient failure to
        open the INI is left uncached so it retries next tick. It may open that
        file: a command asks beside the event loop (gateway._beside).
        """
        ini_path = self.safe_get("ini_filename", None)
        if not ini_path:
            return None
        key, val = self._var_file_path_cache
        if ini_path == key:
            return val
        epoch = self._var_path_epoch
        try:
            var_file = self._parameter_file(ini_path)
        except Exception:
            return None  # transient — don't poison the cache; retry next tick
        if var_file and not os.path.isabs(var_file):
            var_file = os.path.join(os.path.dirname(ini_path), var_file)
        if epoch == self._var_path_epoch:
            self._var_file_path_cache = (ini_path, var_file or None)
        return var_file or None

    def _read_var_rows(self, asked: Tuple[str, int, Optional[float], int]) -> Tuple[Optional[float], Dict[str, float]]:
        """The parameter file's time and, when that is not the time known, its
        fixture rows. No file for a moment (LinuxCNC replaces it): neither."""
        path = self.resolve_var_file_path()
        try:
            at = os.path.getmtime(path) if path else None
            return (at, read_var_file(path, set(_WCS_VARS)) if path and at != asked[2] else {})
        except FileNotFoundError:
            return None, {}

    def _wcs_from_file(self) -> None:
        """The rows of a parameter file somebody else wrote."""
        ini = self.safe_get("ini_filename", None)
        if not ini:
            return
        known, conn = self._wcs_var_file_mtime, self._var_path_epoch
        # (the connection in the key: the new one asks for itself, however long
        # the old one's read stands)
        asked = (ini, self._var_epoch, known, conn)
        got = self._look(self._var_side, asked)
        if got.value is None or got.value[0] is None:
            return
        # (the time known brings no rows — and stands for the one a take-over
        # could not read)
        self._put_wcs_rows(got.value[1], got.value[0], asked[1], conn, known)

    def _put_wcs_rows(self, rows: Dict[str, float], at: Optional[float], epoch: int, conn: int,
                      known: Optional[float]) -> None:
        """The rows of the file of the time `at`, asked for in `epoch`: none
        once the connection `conn` they were read for is another's. The time
        too, in the same step — unless the one `known` at the question is no
        longer the one known: our own write or a forced read said another
        meanwhile, and that one stands."""
        with self._var_lock:
            if conn != self._var_path_epoch:
                return
            if self._wcs_var_file_mtime == known:
                self._wcs_var_file_mtime = at
            ahead = self._var_ahead
            if ahead is not None and at is not None:
                if ahead[0] is None:
                    if epoch == self._var_epoch:    # (read after the take-over)
                        self._var_ahead = (at, *ahead[1:])
                elif at > ahead[0]:
                    ahead = self._var_ahead = None  # a later synch: the file knows it all
            for var_key, value in rows.items():
                idx, field = _WCS_VARS[var_key]
                if ahead is None or idx != ahead[1] or field not in ahead[2]:
                    self.wcs_cache[idx][field] = value

    def seed_wcs_cache(self) -> None:
        """Re-read the WCS cache from the var file. Safe to call repeatedly."""
        try:
            conn, known = self._var_path_epoch, self._wcs_var_file_mtime     # before the path: that is the connection's
            var_file = self.resolve_var_file_path()
            if not var_file:
                return
            epoch = self._var_epoch
            try:
                at = os.path.getmtime(var_file)     # before the rows: a file written meanwhile is read again
            except OSError:
                at = None
            self._put_wcs_rows(read_var_file(var_file, set(_WCS_VARS)), at, epoch, conn, known)
        except Exception as e:
            _trace.emit("wcs.seed_cache_failed", level="warn",
                        exc=type(e).__name__, msg=str(e))

    # ---- program timer ----

    def update_program_timer(self, interp_state: Optional[int], paused: bool) -> Optional[int]:
        """Advance the server-authoritative program-elapsed accumulator and
        return the current elapsed time in milliseconds (or None if no program
        has ever run since startup). Called once per status poll.

        Transitions handled:
          idle    → active   start new run (reset accumulator + start anchor)
          running → paused   open a pause segment
          paused  → running  commit pause segment into accumulator
          active  → idle     freeze the elapsed clock at "now"
        """
        active = interp_state is not None and interp_state != linuxcnc.INTERP_IDLE
        is_paused = active and (paused or interp_state == linuxcnc.INTERP_PAUSED)
        now_mono = time.monotonic()

        # idle → active: new run
        if active and not self._program_active_last:
            self._program_start_mono = now_mono
            self._program_paused_accum_ms = 0
            self._program_pause_start_mono = None

        # running → paused: start pause segment
        elif active and is_paused and not self._program_paused_last:
            self._program_pause_start_mono = now_mono

        # paused → running: commit pause segment
        elif active and not is_paused and self._program_paused_last and self._program_pause_start_mono is not None:
            self._program_paused_accum_ms += int((now_mono - self._program_pause_start_mono) * 1000)
            self._program_pause_start_mono = None

        # active → idle while running: freeze the clock at "now" so the final
        # elapsed value stays put after the program ends. If we went idle from
        # PAUSED, _program_pause_start_mono is already set — leave it alone.
        elif not active and self._program_active_last and self._program_pause_start_mono is None and self._program_start_mono is not None:
            self._program_pause_start_mono = now_mono

        self._program_active_last = active
        self._program_paused_last = is_paused

        if self._program_start_mono is None:
            return None
        anchor = self._program_pause_start_mono if self._program_pause_start_mono is not None else now_mono
        return max(0, int((anchor - self._program_start_mono) * 1000) - self._program_paused_accum_ms)

    # ---- poll timing ----

    def poll_is_active(self, st, reader_stale: bool) -> bool:
        """Adaptive-poll active decision (review #6 / safety).

        Returns True (→ 30 Hz) whenever the machine is doing something OR the status is
        incomplete/unknown/stale — we only drop to the idle rate for a CONFIDENTLY idle
        machine. A None key field or a stale reader means we don't actually know the
        machine is idle, so we must keep polling fast, never coast at the idle rate on
        uncertainty. (The old per-field `is not None and …` guards made an unknown field
        contribute nothing, so a fully-unknown status read as idle.) A joint homing is
        active too (it moves without a trajectory velocity). MDI/AUTO stay at the full
        rate — the handlers decide from the published image; there the quiet send
        (`quiet_reason`, Q-F16-1) thins the frames to the browsers instead."""
        if st is None or reader_stale:
            return True
        if (st.interp_state is None or st.task_mode is None
                or st.current_vel is None or st.inpos is None):
            return True
        return (
            st.interp_state != linuxcnc.INTERP_IDLE
            or st.task_mode in (linuxcnc.MODE_AUTO, linuxcnc.MODE_MDI)
            or abs(st.current_vel) > 0.001
            or st.inpos is False
            or st.tool_change_requested is True
            # a joint homing moves without a trajectory velocity (Q-F16-1
            # v3 QF4-06): the homing grid follows at the full rate
            or getattr(st, "homing_active", None) is True
        )

    # ---- error channel ----

    def read_errors_nonblocking(self) -> list:
        return self.read_errors(self._get_err())[0]

    #: one packet of a status cycle: caps an error flood's hold of the thread
    ERR_PACKET = 50
    #: a drain (P5): this many packets and this long at most
    ERR_DRAIN_PACKETS = 20
    ERR_DRAIN_S = 0.5

    def read_errors(self, err, *, drain: bool = False) -> Tuple[list, Optional[str]]:
        """(the messages, why the channel is NOT proven empty — None: an
        `err.poll()` came back empty). Since F-FLOOD the gateway reads no NML
        error channel (err_reader.py is its only reader): this reads a TEST
        double's channel for the tests' ready source (link_fixture.PollSource). ONE packet per cycle; `drain` (P5, plan
        v6: a calibration start's proof, a run's end) reads packet after
        packet to that empty poll, bounded. The messages stand beside the
        proof: no channel and a failed read give an empty list too, which
        proves nothing."""
        if err is None:
            return [], "no error channel"
        out: list = []
        packets = self.ERR_DRAIN_PACKETS if drain else 1
        t0 = time.monotonic()
        try:
            for _ in range(packets):
                for _ in range(self.ERR_PACKET):   # cap: prevents executor stall on pathological error floods
                    e = err.poll()
                    if not e:
                        return out, None
                    out.append(e)
                if time.monotonic() - t0 > self.ERR_DRAIN_S:
                    break
        except Exception as e:
            # Error buffer may be briefly invalid after reconnect — log first
            # failure per reconnect window so a persistent issue surfaces;
            # reset via reset_warn_flags() so each reconnect gets one log line max.
            if not self._err_poll_warned:
                _trace.emit("err_chan.poll_failed", level="warn",
                            exc=type(e).__name__, msg=str(e))
                self._err_poll_warned = True
            return out, f"error channel not read ({type(e).__name__})"
        return out, "more messages than one read takes"

    # ---- sampling ----

    def poll_status(self) -> StatusPayload:
        stat = self._get_stat()
        if stat is None:
            raise PollFailed("LinuxCNC not connected")

        # every field of this picture from the ONE channel it polls: asked for
        # anew, field by field, a connection that changed in between gave one
        # fixture's number with another one's offset (Codex R835 MT-I337)
        def safe_get(attr: str, default: Any = None) -> Any:
            return getattr(stat, attr, default)
        reader_get = self._reader_get
        # Time STAT.poll() in isolation. Trace shows status_poller.poll_and_serialize
        # holding the loop for 700+ms; we don't know yet whether it's STAT.poll
        # itself (LinuxCNC NML read), the var-file mtime check, or Python work.
        # Per-call probe surfaces the actual culprit. Threshold tight enough to
        # catch storm-time elevations (typical poll is <2 ms).
        _stat_t0 = time.monotonic()
        try:
            stat.poll()
        except Exception as e:
            raise PollFailed(f"{type(e).__name__}: {e}") from e
        _stat_dt_ms = (time.monotonic() - _stat_t0) * 1000
        # The plane, frame and source are one reader image. The fanout carries
        # this token as part of the payload; it never asks for a newer one.
        plane_source = self._get_plane_snapshot if self._get_twp_capable() else None
        plane_snapshot = plane_source(stat) if plane_source is not None else None
        plane_get = (plane_snapshot[1] if plane_snapshot is not None else {}).get if plane_source is not None else reader_get
        if self.on_poll is not None:
            with _cycle_parts.PARTS.part("spindle record's look"):
                self.on_poll(stat)
        if _stat_dt_ms > 30:
            _trace.emit("stat.poll_slow", level="warn",
                        duration_ms=round(_stat_dt_ms, 1), caller="poll_status")

        # ---- safety/state ----
        estop = bool(safe_get("estop", True))
        enabled = bool(safe_get("enabled", False))

        # ---- homing (stat-only truth) ----
        homed_val = safe_get("homed", None)
        homed = self.normalize_homed(homed_val, safe_get)

        nj = safe_get("joints", 0)
        homed_joints = [bool(x) for x in homed_val[:nj]] if homed_val and nj else None

        # ---- offsets ----
        g5x_index = safe_get("g5x_index", None)
        g5x = to_float_list(safe_get("g5x_offset", None))
        g92 = to_float_list(safe_get("g92_offset", None))
        rotation_xy = safe_get("rotation_xy", None)

        # Update WCS cache: re-seed from the var file whenever its mtime
        # changes. LinuxCNC writes that file at shutdown and on every
        # Interp::synch() — a switch to MDI/AUTO, task_plan_synch (verified
        # live 2026-09-28; decisions.md 2026-08-20 said "only at shutdown"),
        # so this path catches the interpreter's own state at a synch and the
        # DISK writers — the
        # gateway's own provenance/probe-var writes (which call
        # mark_var_file_written so they do not reseed axis rows they never
        # wrote) and foreign editors — never an interpreter-side G10 to an
        # inactive slot. The active slot is overwritten from STAT below (the
        # mid-motion authoritative source); an inactive slot written by the
        # remap (M535 → G10 L2 P1 while G59 is active) is seeded by the
        # gateway from the helper's datum pins (seed_wcs_row_xyz).
        with _cycle_parts.PARTS.part("parameter file"):
            self._wcs_from_file()
        if g5x_index is not None and g5x is not None:
            ci = g5x_index - 1  # STAT.g5x_index is 1-based
            if 0 <= ci < 9:
                active = {key: g5x[j] if len(g5x) > j else 0.0 for j, key in enumerate(WCS_AXIS_KEYS)}
                active["r"] = rotation_xy if rotation_xy is not None else 0.0
                self._store_polled(stat, lambda: self.wcs_cache[ci].update(active))

        # ---- positions ----
        # Prefer joint_actual_position (live encoder feedback, updates even when
        # machine is off/ESTOP) over actual_position (motion controller output,
        # stops updating when servo loop is disabled).  For trivkins machines
        # joint positions equal Cartesian axis positions VALUE-wise, but the
        # ARRAY LAYOUT differs: joint arrays are compacted to the configured
        # axes (joint order), canonical arrays are 9-wide X..W at fixed slots.
        # machine_pos is JOINT-ORDERED on the wire — the canonical fallbacks
        # are re-indexed to match.
        axis_mask = safe_get("axis_mask", 0) or 0
        if not axis_mask:
            # No mask = cannot re-index canonical offsets to joint slots.
            # Fall back to index-wise math (exact for XYZ-canonical-prefix
            # machines, the old behavior) — but never silently: STAT always
            # carries axis_mask on a loaded config, so this firing at all
            # means something upstream is wrong.
            if not getattr(self, "_axis_mask_warned", False):
                _trace.emit("poller.no_axis_mask", level="warn",
                            msg="STAT has no axis_mask — offsets applied index-wise (joint↔canonical re-indexing skipped)")
                self._axis_mask_warned = True
            axis_mask = 0b111111111
        # Canonical actual position, kept in slot order for the rotary-drift
        # edge (W6): the parse-time seed is canonical-slot-based (A/B/C =
        # slots 3/4/5), while machine_pos below is JOINT order.
        _canon_pos = to_float_list(safe_get("actual_position", None))
        rotary_abc = _canon_pos[3:6] if _canon_pos and len(_canon_pos) >= 6 else None
        machine_pos = to_float_list(safe_get("joint_actual_position", None))
        # where each position vector comes from — the quiet send's bound
        # follows the source, never the length (Codex R653 MT-I115)
        _machine_origin: Optional[str] = "joint" if machine_pos is not None else None
        if machine_pos is None:
            machine_pos = canonical_to_joint_order(_canon_pos, axis_mask)
            _machine_origin = "axis" if machine_pos is not None else None
        if machine_pos is None:
            machine_pos = canonical_to_joint_order(
                to_float_list(safe_get("position", None)), axis_mask)
            _machine_origin = "axis" if machine_pos is not None else None
        if machine_pos is None:
            if not self._machine_pos_warned:
                _trace.emit("poller.no_machine_pos", level="warn",
                            msg="STAT exposes no joint_actual_position / actual_position / position — DRO blank")
                self._machine_pos_warned = True

        # Tool offset vector (active tool length comp)
        tool_offset = to_float_list(safe_get("tool_offset", None))

        # Work position (matches AXIS / GMOCCAPY / QtPyVCP convention):
        #   rel = machine_pos − g5x − tool_offset
        #   rotate (rel.x, rel.y) by −rotation_xy
        #   work_pos = rel − g92
        # G92 is applied AFTER rotation per LinuxCNC coordinate-system spec, so a
        # G92 offset typed in the rotated WCS frame stays aligned with that frame.
        # The offsets are CANONICAL-indexed — re-index to joint order before
        # subtracting from the joint-ordered machine_pos (a plain index-wise
        # subtraction silently took B's offset from C's angle on XYZBC, and C's
        # from nothing on XYZAC — "Zero B/C does nothing").
        # ---- kins-mode work_pos source (2026-08-31, operator-caught) ----
        # The subtraction below is the trivkins identity: joints == world.
        # Under switchable kins mode 1/2 (TCP/TOOL) the world coords come
        # from the FORWARD KINS — subtracting G59 from joint values produced
        # DRO numbers that never read 0 at the plane origin. So: non-zero
        # live kins type sources the math from canonical actual_position
        # (the trajectory's forward-kins world output); identity keeps the
        # encoder-live joint path (updates with the machine off). A missing
        # world position under kins != 0 leaves the DRO BLANK (None) — never
        # joint-frame numbers posing as plane coordinates.
        _kt_raw = plane_get("kins_type")
        _kins_nonzero = _kt_raw is not None and int(round(float(_kt_raw))) != 0
        pos_src = machine_pos
        _work_origin = _machine_origin
        if _kins_nonzero:
            pos_src = canonical_to_joint_order(_canon_pos, axis_mask)
            _work_origin = "axis"
            if pos_src is None:
                if not getattr(self, "_world_pos_warned", False):
                    _trace.emit("poller.world_pos_missing", level="warn",
                                msg="kins mode != 0 but STAT has no actual_position — work_pos blank")
                    self._world_pos_warned = True
        work_pos = None
        if pos_src is not None:
            work_pos = pos_src.copy()

            g5x_j = canonical_to_joint_order(g5x, axis_mask)
            if g5x_j is not None:
                for i in range(min(len(work_pos), len(g5x_j))):
                    work_pos[i] -= g5x_j[i]

            tofs_j = canonical_to_joint_order(tool_offset, axis_mask)
            if tofs_j is not None:
                for i in range(min(len(work_pos), len(tofs_j))):
                    work_pos[i] -= tofs_j[i]

            if rotation_xy:
                # Rotate in the XY plane via the JOINT slots of X and Y —
                # index 0/1 only by accident of X,Y being the first two
                # configured axes (a lathe's joint 1 is Z). A letter's joint
                # index = number of set mask bits below its canonical bit.
                ix = 0 if (axis_mask & 1) else -1
                iy = bin(axis_mask & 0b1).count("1") if (axis_mask & 2) else -1
                if 0 <= ix < len(work_pos) and 0 <= iy < len(work_pos):
                    t = -math.radians(rotation_xy)
                    c, s = math.cos(t), math.sin(t)
                    x, y = work_pos[ix], work_pos[iy]
                    work_pos[ix] = x * c - y * s
                    work_pos[iy] = x * s + y * c

            g92_j = canonical_to_joint_order(g92, axis_mask)
            if g92_j is not None:
                for i in range(min(len(work_pos), len(g92_j))):
                    work_pos[i] -= g92_j[i]

        # RAW joint positions (for driving the machine model / spindle nose)
        jpos = safe_get("joint_actual_position", None)
        joints_beyond_limit = None
        jinfo = safe_get("joint", None)
        if jpos is not None and jinfo:
            try:
                windows = joint_windows_of(jpos, jinfo, safe_get("joints", 0))
                jl = [L for i, L in enumerate("XYZABCUVW") if int(axis_mask) & (1 << i)]
                joints_beyond_limit = None if windows is None else [jl[i] if i < len(jl) else f"J{i}"
                                                                    for i in sorted(windows[0])]
            except (TypeError, ValueError, AttributeError) as exc:
                _trace.emit("poller.joint_limits_unreadable", level="warn", error=repr(exc))
                joints_beyond_limit = None
        joint_limits = None
        if jinfo:
            try:
                nj_lim = int(safe_get("joints", 0) or 0) or len(jinfo)
                joint_limits = []
                for j in jinfo[:nj_lim]:
                    mn = j.get("min_position_limit") if isinstance(j, dict) else None
                    mx = j.get("max_position_limit") if isinstance(j, dict) else None
                    joint_limits.append(
                        [float(mn), float(mx)]
                        if isinstance(mn, (int, float)) and isinstance(mx, (int, float)) else None)
            except (TypeError, ValueError, AttributeError) as exc:
                _trace.emit("poller.joint_limits_unreadable", level="warn", error=repr(exc))
                joint_limits = None
        # Which joints / configured axes are lengths — the quiet send's
        # position bound applies only there (Q-F16-1 v3.2 §10). Never on
        # the wire: the poller reads them from the runtime.
        self.joint_linear = joint_linear_of(jinfo, safe_get("joints", 0))
        self.joint_count = joint_count_of(safe_get("joints", None))
        self.axis_linear = axis_linear_of(axis_mask)
        # The MDI queue of this poll (Codex R653 MT-I117): the quiet send
        # needs it KNOWN empty; internal, never on the wire.
        _q = safe_get("queued_mdi_commands", None)
        self.queued_mdi = _q if isinstance(_q, int) and not isinstance(_q, bool) else None
        # Homing under way on a configured joint (button gates BG-04).
        try:
            homing_active = homing_active_of(jinfo, safe_get("joints", 0))
        except (TypeError, ValueError, AttributeError) as exc:
            _trace.emit("poller.homing_unreadable", level="warn", error=repr(exc))
            homing_active = None
        if jpos is None:
            jpos = safe_get("joint_position", None)
        joint_pos = to_float_list(jpos)
        self.pos_origin = {k: o for k, o in (("joint_pos", "joint" if joint_pos is not None else None),
                                             ("machine_pos", _machine_origin),
                                             ("work_pos", _work_origin if work_pos is not None else None))
                           if o is not None}

        dtg = to_float_list(safe_get("dtg", None))

        # ---- velocity & spindle ----
        current_vel = safe_get("current_vel", None)
        try:
            current_vel = float(current_vel) if current_vel is not None else None
        except Exception:
            current_vel = None

        # Spindle speed and direction. STAT.spindle is a tuple of dicts; entry [0]
        # carries 'speed' (float) and 'direction' (int) for the primary spindle.
        spindle_speed = None
        spindle_direction = None
        spindles = safe_get("spindle", None)
        if spindles:
            s0 = spindles[0]
            spindle_speed = float(s0['speed'])
            spindle_direction = int(s0['direction'])
        else:
            if not self._spindle_warned:
                _trace.emit("poller.no_spindle_data", level="warn",
                            msg="STAT.spindle empty/missing — commanded spindle speed unavailable")
                self._spindle_warned = True

        # ---- tool (stat-only) ----
        # STAT.tool_table is a tuple of tool_result named tuples (id, xoffset..woffset,
        # diameter, frontangle, backangle, orientation). STAT.tool_offset is a 9-tuple
        # of floats holding the active G43 offset (Z at index 2).
        tool_number = safe_get("tool_in_spindle", None)
        tool_diameter, tool_length, tool_table_z = spindle_tool_dims(
            tool_number, safe_get("tool_table", None), safe_get("tool_offset", None))

        # Tool change request from HAL iocontrol (via webui-reader snapshot).
        # None means reader has no snapshot yet — pass that through honestly.
        tool_change_requested = reader_get("tool_change")  # Optional[bool]
        tool_change_tool = None
        tool_change_info = None
        if tool_change_requested is True:
            _tc_num = reader_get("tool_prep_number")
            # T0 (spindle unload) is a valid tool number — don't treat 0 as "no
            # tool". Only an absent reader snapshot (None) means "unknown".
            tool_change_tool = int(_tc_num) if _tc_num is not None else None

        tool_change_seq = self.track_tool_change(tool_change_requested, tool_change_tool)
        if tool_change_requested is True and tool_change_tool is not None:
            asked = (tool_change_tool, tool_change_seq)
            tool_change_info = self._look(self._tc_info, asked).value

        spindle_ovr = self.get_spindle_override(safe_get)

        # Spindle speed: pass None through if reader has no snapshot yet (or the
        # pin failed to read this tick). UI consumers handle null with `?? null`.
        _sp_in = reader_get("spindle_speed_in")
        spindle_speed_actual = _sp_in * self._get_fb_scale() if _sp_in is not None else None

        program_elapsed_ms = self.update_program_timer(
            safe_get("interp_state", None),
            bool(safe_get("paused", False)),
        )

        # Loaded program (see gateway_util.LoadedProgram): a new file only
        # from a load context or the gateway's own load record; every
        # ignored flip traced once.
        _interp = safe_get("interp_state", None)
        self.program_tick(
            safe_get("file", None), _interp is None or _interp == linuxcnc.INTERP_IDLE,
            _stat_t0)   # when this status was asked for (R701 MT-I150)
        prog = self.program.view    # file and identity of ONE load (R702 MT-I155)

        payload = StatusPayload(
            ts=time.time(),
            estop=estop,
            enabled=enabled,
            emc_enable_in=reader_get("emc_enable_in"),
            homed=homed,
            homed_joints=homed_joints,
            joints_beyond_limit=joints_beyond_limit,
            joint_limits=joint_limits,
            task_mode=safe_get("task_mode", None),
            interp_state=safe_get("interp_state", None),
            paused=bool(safe_get("paused", False)),
            state=safe_get("state", None),
            motion_mode=safe_get("motion_mode", None),
            inpos=bool(safe_get("inpos", 0)),
            axis_mask=safe_get("axis_mask", None),
            program_units=safe_get("program_units", None),
            current_line=safe_get("current_line", None),
            read_line=safe_get("read_line", None),
            call_level=safe_get("call_level", None),
            g5x_index=g5x_index,
            g5x_offset=g5x,
            g92_offset=g92,
            rotation_xy=rotation_xy,
            wcs_table=[row.copy() for row in self.wcs_cache],
            wcs_prov_a=self._get_prov_a(),
            wcs_prov_open=self._get_prov_open(),
            joint_pos=joint_pos,
            tool_offset=tool_offset,
            machine_pos=machine_pos,
            work_pos=work_pos,       # <-- tool-tip work coords
            dtg=dtg,
            feed_override=safe_get("feedrate", None),
            spindle_override=spindle_ovr,
            rapid_override=safe_get("rapidrate", None),
            feed_override_enabled=bool(safe_get("feed_override_enabled", True)),
            spindle_override_enabled=self.get_spindle_override_enabled(safe_get),
            block_delete=bool(safe_get("block_delete", 0)),
            optional_stop=bool(safe_get("optional_stop", 0)),
            feed_hold_enabled=bool(safe_get("feed_hold_enabled", 0)),
            adaptive_feed_enabled=bool(safe_get("adaptive_feed_enabled", 0)),
            current_vel=current_vel,
            spindle_speed=spindle_speed,
            spindle_speed_actual=spindle_speed_actual,
            spindle_load=reader_get("spindle_load"),
            kins_type=plane_get("kins_type"),
            kins_pre_rot=plane_get("kins_pre_rot"),
            kins_primary_angle=plane_get("kins_primary_angle"),
            kins_secondary_angle=plane_get("kins_secondary_angle"),
            twp_defined=(None if (_twpd := plane_get("twp_defined")) is None
                         else bool(_twpd)),
            twp_active=(None if (_twpa := plane_get("twp_active")) is None
                        else bool(_twpa)),
            twp_plane=assemble_twp_plane(plane_get),
            twp_datum=assemble_twp_datum(plane_get),
            twp_pose_a=plane_get("twp_pose_a"),
            twp_pose_b=plane_get("twp_pose_b"),
            twp_pose_c=plane_get("twp_pose_c"),
            spindle_direction=spindle_direction,
            active_file=prog.loaded,
            program_unconfirmed=prog.unconfirmed,
            program_id=prog.program_id(self._epoch),
            motion_line=safe_get("motion_line", None),
            rotary_abc=rotary_abc,
            program_elapsed_ms=program_elapsed_ms,
            gcodes=to_float_list(safe_get("gcodes", None)),
            mcodes=to_float_list(safe_get("mcodes", None)),
            tool_number=tool_number,
            tool_diameter=tool_diameter,
            tool_length=tool_length,
            tool_table_z=tool_table_z,
            tool_change_requested=tool_change_requested,
            tool_change_seq=tool_change_seq,
            tool_change_tool=tool_change_tool,
            tool_change_info=tool_change_info,
            probe_tripped=bool(safe_get("probe_tripped", 0)),
            probe_input=reader_get("probe_input"),
            probing=bool(safe_get("probing", 0)),
            probed_position=to_float_list(safe_get("probed_position", None)),
            flood=bool(safe_get("flood", 0)),
            mist=bool(safe_get("mist", 0)),
            eoffset_z=reader_get("z_eoffset"),
            eoffset_enabled=reader_get("z_eoffset_enable"),
            comp_method=reader_get("comp_method"),
            comp_grid_version=reader_get("comp_grid_version"),
            # Canonical (9-wide) position, never the joint-ordered machine_pos —
            # see rotary_at_zero().
            rotary_at_zero=rotary_at_zero(
                to_float_list(safe_get("actual_position", None)), axis_mask),
            table_turned=False, can_tilt=True, tilt_refusal=None,
        )
        payload.reader_fresh = bool(self._get_reader_fresh())
        payload.plane_session = plane_snapshot[0] if plane_snapshot is not None else None
        payload.joint_commanded_pos = to_float_list(safe_get("joint_position", None)) if self._get_twp_capable() else None
        payload.homing_active = homing_active
        payload.controller_error = None if payload.state is None else payload.state == linuxcnc.RCS_ERROR
        # Backend-authoritative permissions from this very snapshot (issue #19).
        # armed=True; the per-client armed/busy overlay happens client-side.
        # One safety-merge: build the policy state once, broadcast its merged
        # is_estop/is_enabled for the frontend banner, and reuse it for permissions
        # (review #5 — removes the duplicate merge that lived in App.vue).
        tables = self._get_table_axes()
        payload.table_turned = table_turned(rotary_abc, axis_mask, tables)
        _pstate = policy_state_from_payload(
            payload, armed=True, kins_read=self._get_kins_read(),   # first: see gateway _decl_facts
            kins_switchable=self._get_kins_switchable(),
            twp_capable=self._get_twp_capable(),
            identity_first=self._get_identity_first(),
            trip_unacked=self._get_trip_unacked(),
            comp_ask=self._get_comp_ask(),
            comp_coming=self._get_comp_coming(), per_mm=safe_get("linear_units", None),
            plane_orienting=self._get_plane_orienting(),
            coord_without_homing=self._get_coord_without_homing(),
            spindle_before_homing=self._get_spindle_before_homing(),
            joint_jog_before_homing=self._get_joint_jog_before_homing(), table_axes=tables)
        payload.can_tilt, payload.tilt_refusal = _pstate.can_tilt, tilt_comp_refusal(_pstate)
        payload.is_estop = _pstate.is_estop
        payload.is_enabled = _pstate.is_enabled
        payload.permissions, payload.permission_reasons = permissions_with_reasons(_pstate)
        payload.home_axes = self._get_home_axes()
        # SL: the states from THIS poll; on an identity machine the old
        # joints_beyond_limit is derived from them (one decision, G1). The
        # kinematics are THIS poll's policy, never the published snapshot's
        # (admission package stage 1, MT648-04)
        payload.limit_state, _jbl = self._get_soft_limit(_pstate)
        if _jbl is not None:
            payload.joints_beyond_limit = _jbl
        return payload

    def _look(self, side: SideRead[_T], key: Any) -> Answer[_T]:
        """Beside the status cycle, asked by it; here and now, by anyone else."""
        return side.ask(key) if self._in_cycle() else side.now(key)

    def _read_tc_info(self, asked: Tuple[int, Any]) -> Optional[dict]:
        """The requested tool's size and name, of the table and the library."""
        path = self._get_tool_tbl_path()
        if not path:
            raise ValueError("no tool table path known")
        tools = _merge_tool_data(parse_tool_table(path), self._load_tool_library())
        entry = next((t for t in tools if t["T"] == asked[0]), None)
        return {"D": entry["D"], "Z": entry["Z"], "description": entry.get("description", "")} if entry else None

    def track_tool_change(self, requested: Optional[bool], tool: Optional[int]) -> Optional[int]:
        """The pending request's number, or None while none is pending. A
        rising edge or a new tool while raised is a new request; an unread
        pin (None) keeps the last reading — no edge invented. Two requests
        for the SAME tool whose low phase falls between two polls stay one:
        nothing tells them apart at the reader's rate, and the second needs
        no new tool in the spindle."""
        if requested is True and (self._tc_prev is not True or tool != self.tool_change_tool):
            self.tool_change_seq += 1
            self.tool_change_tool = tool
        if requested is not None:
            self._tc_prev = requested
        return self.tool_change_seq if requested is True else None

    def poll_and_serialize(self):
        """Executor-thread helper: poll STAT + serialize to dict in one hop.

        Combines poll_status() and the dataclass→dict conversion so neither
        touches the event loop. Returns (StatusPayload, dict) — the dict is
        published as the tick's status_dict (StatusPublication) and consumed (via .copy()) by every
        per-client status_loop.

        The conversion uses `__dict__.copy()` rather than dataclasses.asdict().
        asdict() recursively deep-copies every field; for StatusPayload (no
        nested dataclasses, only primitives + flat lists) the deep copy
        produces the same shape as the shallow copy but cost 100–200 ms under
        storm-time GIL contention (measured 2026-05-02). Shallow copy is
        correct because no consumer mutates the dict's list values.

        Emits poll_status.slow on >50 ms total so we keep visibility on
        regressions.
        """
        _t0 = time.monotonic()
        st = self.poll_status()
        _t1 = time.monotonic()
        out = st.__dict__.copy()
        _t2 = time.monotonic()
        poll_ms = (_t1 - _t0) * 1000
        serialize_ms = (_t2 - _t1) * 1000
        total_ms = poll_ms + serialize_ms
        if total_ms > 50:
            _trace.emit(
                "poll_status.slow", level="warn",
                poll_ms=round(poll_ms, 1),
                serialize_ms=round(serialize_ms, 1),
                total_ms=round(total_ms, 1),
            )
        return st, out
