"""The G30 position: read from the interpreter's own file, written and proven, and
the machine's state for "use current position".

Used as `gw_g30.name`, never `from gw_g30 import` (gateway_source.py)."""
import os
import linuxcnc
from dataclasses import replace as _dc_replace
from typing import Any, Dict, List
import lcnc_trace as _trace
from gateway_util import AXIS_LETTERS, g30_param, g30_window_refusal, read_axis_limits, read_var_snapshot, wrap_rotary, finite_float
from command_policy import MOTION_UNKNOWN, MACHINE_MOVING, motion_still_of, check_command, COMMAND_GATES, mdi_line_refusal
import status_runtime as _status_runtime_mod
import gw_facts
import gw_machine
import gw_state
import gw_link
import gw_lane
import gw_params


to_float_list = _status_runtime_mod.to_float_list


_G30_NO_STATUS = "Machine status not read — capture again"


def _controller_capture_state(armed: bool):
    """The G30 capture's admission at the TAKE-OVER, on a CURRENT controller
    read — (state, None), or (None, why) when there is none (Codex R26/R27
    OP-I02). The published snapshot lags up to a status cycle, and a frame
    switch in that window would hand over a position in the wrong frame.

    A read that did not happen is no read (the touch-off's decision reads
    the same way since 3b-2, MT-I202: _controller_read). The STAT poll must succeed (a failed one leaves the LAST poll's
    position and motion in the object); the kins frame is the reader pin
    read NOW, and an absent value or a stale reader is unknown — the policy
    then refuses on a switchable machine (_KINS_UNKNOWN) and needs no pin on
    one whose DECLARATION cannot switch (semantic_kins: identity). The
    compensation (its enable, what Z carries of it) is read NOW too: it is in
    the position this poll gives. The
    interpreter state and the motion come from this poll; the rest of the
    admission (estop, power, homed) from the snapshot — none of it changes
    what the captured numbers mean."""
    if gw_state._shared_status is None:
        return None, _G30_NO_STATUS
    base = gw_state._live_policy_state(armed)
    try:
        gw_link.link().stat.poll()
    except Exception as e:  # noqa: BLE001 - no poll, no take-over
        _trace.emit_exc("g30.capture_poll_failed", e)
        return None, _G30_NO_STATUS
    pins = gw_state._reader_fresh_snapshot()   # the live connection's (admission package stage 1)
    fresh, pins = pins is not None, pins or {}
    kins, mask = pins.get("kins_type"), gw_link.safe_get("axis_mask", None)
    interp = gw_link.safe_get("interp_state", None)
    task_mode = gw_link.safe_get("task_mode", None)
    return _dc_replace(
        base,
        kins_type=None if kins is None else int(round(float(kins))),
        eoffset_enabled=_status_runtime_mod.eoffset_state(pins.get("z_eoffset_enable"), fresh, mask),
        z_flat=_status_runtime_mod.eoffset_flat(pins.get("z_eoffset"), fresh, mask, gw_link.safe_get("linear_units", None)),
        is_idle=base.is_idle if interp is None else interp == linuxcnc.INTERP_IDLE,
        # the synch rule (button gates BG-13): the mode NOW
        task_mode=base.task_mode if task_mode is None else task_mode,
        motion_still=motion_still_of(gw_link.safe_get("inpos", None), gw_link.safe_get("current_vel", None))), None


class _G30Unconfirmed(Exception):
    """A G30 read or write whose outcome is not proven; the reply says so."""


def _g30_letters() -> List[str]:
    mask = int(getattr(gw_link._stat_now(), "axis_mask", 0) or 0)
    return [AXIS_LETTERS[i] for i in range(9) if mask & (1 << i)]


def _g30_ini():
    ini_path = getattr(gw_link._stat_now(), "ini_filename", None)
    return gw_facts._ini_open(ini_path) if ini_path else None


def _g30_limits() -> Dict[str, tuple]:
    """The axis windows G30 values are checked against (AXIS_<L>, else
    JOINT_<n>; an absent bound is open — read_axis_limits)."""
    ini = _g30_ini()
    return read_axis_limits(ini.find, int(getattr(gw_link._stat_now(), "axis_mask", 0) or 0)) if ini else {}


def _g30_wrapped() -> set:
    """Rotary axes configured WRAPPED_ROTARY: G30.1 stores them in [0, 360)."""
    ini = _g30_ini()
    out = set()
    for letter in _g30_letters():
        if ini and letter in "ABC":
            raw = ini.find(f"AXIS_{letter}", "WRAPPED_ROTARY")
            if raw is not None and str(raw).strip() not in ("", "0"):
                out.add(letter)
    return out


async def _g30_synch_read(path: str, keys: List[str]) -> Dict[str, float]:
    """A synch (_synch_interp_params), then ONE snapshot of the fresh file.
    Raises _G30Unconfirmed unless synch answered RCS_DONE AND the file's inode
    changed AND every key holds a finite value. Caller holds _cmd_lock and
    _var_file_lock."""
    try:
        ino0, _ = await gw_params._var_file_thread(read_var_snapshot, path, keys)
    except OSError:
        raise _G30Unconfirmed("G30 not confirmed — parameter file unreadable")
    rc, how = await gw_params._synch_interp_params()
    if rc != getattr(linuxcnc, "RCS_DONE", 1):
        _trace.emit("g30.not_synched", level="warn", rc=rc, how=how)
        if how == "auto":
            raise _G30Unconfirmed("G30 not confirmed in AUTO — switch to MDI first")
        raise _G30Unconfirmed("G30 not confirmed — LinuxCNC did not synch")
    try:
        ino1, values = await gw_params._var_file_thread(read_var_snapshot, path, keys)
    except OSError:
        raise _G30Unconfirmed("G30 not confirmed — parameter file unreadable")
    if ino1 == ino0:
        raise _G30Unconfirmed("G30 not confirmed — parameters not saved")
    if any(v is None for v in values.values()):
        raise _G30Unconfirmed("G30 not confirmed — values missing in the file")
    if not gw_link._own_link_current():
        # synched and read through a Link replaced meanwhile: no
        # confirmation for this one (Fable's check of f4ba0f31 — the read-
        # back's shape; read_g30 / set_g30 / capture_g30 confirm from here)
        raise _G30Unconfirmed("G30 not confirmed — the connection changed, read again")
    return values


async def _g30_command(cmd: str, msg: Dict[str, Any], armed: bool) -> Dict[str, Any]:
    """read_g30 (a confirmed read), capture_g30 (+ the current machine
    position), set_g30 {values, based_on} (a confirmed write). Every step
    under _cmd_lock (the caller) and _var_file_lock; nothing claims a value
    the fresh file did not show (Codex R21–R24)."""
    path = await gw_state._beside(gw_state._resolve_var_file_path)
    if not path:
        return {"ok": False, "confirmed": False, "error": "No parameter file — G30 not confirmed"}
    wrapped = await gw_state._beside(_g30_wrapped) if cmd == "capture_g30" else set()
    gw_link.link().stat.poll()
    letters = _g30_letters()
    keys = {L: str(g30_param(L)) for L in letters}
    values: Dict[str, float] = {}
    open_axes: List[str] = []
    based: Dict[str, float] = {}   # set_g30's basis (the other two never compare one)
    if cmd == "set_g30":
        values = {str(k).upper(): finite_float(v) for k, v in msg["values"].items()}
        based = {str(k).upper(): finite_float(v) for k, v in (msg.get("based_on") or {}).items()}
        limits = await gw_state._beside(_g30_limits)
        why = g30_window_refusal(values, letters, limits)
        if why:
            return {"ok": False, "error": why}
        if any(L not in based for L in values):
            return {"ok": False, "error": "G30 draft has no basis — reload"}
        # the line the write sends, judged before the synch (Codex R366 VM-I11:
        # an axis without a declared window bounds no value)
        why = mdi_line_refusal(" ".join(f"#{keys[L]}={v:.6f}" for L, v in values.items() if L in keys))
        if why:
            return {"ok": False, "error": f"set_g30: {why}"}
        open_axes = [L for L in values if L not in limits]
    async with gw_lane._file_turn(gw_params._get_var_file_lock()):
        try:
            stored = await _g30_synch_read(path, list(keys.values()))
        except _G30Unconfirmed as e:
            return {"ok": False, "confirmed": False, "error": str(e)}
        by_letter = {L: stored[k] for L, k in keys.items()}
        if cmd == "read_g30":
            return {"ok": True, "confirmed": True, "values": by_letter}
        if cmd == "capture_g30":
            # Admitted at the request; the synch was awaited since, so the
            # take-over re-checks on a CURRENT controller read (Codex
            # R25–R27 OP-I02): a poll that succeeded, the kins frame from
            # the reader pin read NOW (never the published snapshot a cycle
            # behind, never an unread pin), and the machine STANDS (an idle
            # interpreter alone is no standstill).
            state, deny = _controller_capture_state(armed)
            if deny is None and state is not None:   # (a state exactly when nothing is denied)
                deny = check_command(cmd, state)
            if deny is not None:
                return {"ok": False, "confirmed": True, "values": by_letter, "error": deny}
            still = motion_still_of(gw_link.safe_get("inpos", None), gw_link.safe_get("current_vel", None))
            if still is not True:
                return {"ok": False, "confirmed": True, "values": by_letter,
                        "error": MACHINE_MOVING if still is False else MOTION_UNKNOWN}
            pos = to_float_list(gw_link.safe_get("position", None))
            if not pos or len(pos) < 9:
                return {"ok": False, "confirmed": True, "values": by_letter,
                        "error": "No machine position — nothing taken over"}
            current = {L: wrap_rotary(pos[AXIS_LETTERS.index(L)]) if L in wrapped else pos[AXIS_LETTERS.index(L)]
                       for L in letters}
            return {"ok": True, "confirmed": True, "values": by_letter, "current": current,
                    "units": gw_machine.get_machine_units()}
        if any(abs(by_letter[L] - based[L]) > 1e-6 for L in values):
            return {"ok": False, "confirmed": True, "values": by_letter,
                    "error": "G30 changed meanwhile — reload"}
        # 3b-2 B: the class (`g30Write`: the machine frame) on a current read
        # after the synch was awaited, and again at the switch and the write
        admit = gw_state._gate_admit(COMMAND_GATES[cmd], armed)
        why = admit()
        if why:
            return {"ok": False, "confirmed": True, "values": by_letter, "error": why}
        await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=admit)
        conn = gw_link.link()
        rc = await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.mdi, " ".join(f"#{keys[L]}={v:.6f}" for L, v in values.items())), wait=5,
                                 admit=admit)
        if gw_lane._cmd_rc_failed(rc):
            return {"ok": False, "confirmed": False, "error": "LinuxCNC did not take the G30 values"}
        try:
            with gw_state._follow_up("g30_confirm", conn, gw_lane._CALL_SYNCH):   # LinuxCNC took them: shown, whoever disarmed
                after = await _g30_synch_read(path, list(keys.values()))
        except _G30Unconfirmed as e:
            return {"ok": False, "confirmed": False, "error": str(e)}
        except gw_lane._NOT_WRITTEN as refused:    # the values ARE in: only their proof did not go out (R701 MT-I149)
            return {"ok": False, "confirmed": False, "error": f"G30 sent, not confirmed — {gw_lane._cut_short(refused)}"}
        after_l = {L: after[k] for L, k in keys.items()}
        # %f: six decimals whatever the magnitude — equal to 1e-6.
        wrong = [L for L, v in values.items() if abs(after_l[L] - v) > 1e-6]
        if wrong:
            return {"ok": False, "confirmed": False, "values": after_l,
                    "error": f"G30 not confirmed — {', '.join(wrong)} read back differently"}
        _trace.emit("g30.saved", values=after_l)
        reply: Dict[str, Any] = {"ok": True, "confirmed": True, "values": after_l}
        if open_axes:
            reply["open_axes"] = open_axes
        return reply


def _read_g30_vars():
    """The stored G30 position as of the last synch, for every configured
    axis — a DISPLAY, no machine command: a missing row is None, never 0.0
    (it used to be), and the file's time says how old it is."""
    path = gw_state._resolve_var_file_path()
    if not path:
        return {"ok": False, "error": "No parameter file"}
    letters = _g30_letters()
    try:
        _ino, vals = read_var_snapshot(path, [str(g30_param(L)) for L in letters])
        mtime = os.stat(path).st_mtime
    except OSError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "values": {L: vals[str(g30_param(L))] for L in letters},
            "mtime_ms": int(mtime * 1000), "units": gw_machine.get_machine_units()}
