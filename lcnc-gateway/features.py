"""The switchable suite functions (settings split package 3, plan R335–R337).

A machine section `features`: six switches, each ON unless the server holds
it OFF (an install without the section works as before). "Off" is the
suite's OPERATING function (operator OP2): its controls leave the UI and its
recognisable jobs and routes are refused here — free MDI, programs and the
remaps stay general NC paths, never searched for M600 or an O-call.

The parameter writes name their PURPOSE (R336, SS334-01 rest A): each
purpose has its own variable set and its own switch, so a shared transport
never ties one function to another (the toolsetter's values went through
the probe's `set_probe_vars`). A set outside its purpose — mixed, or one
number too many — is refused WHOLE before the first write. Pure: no
gateway state, no linuxcnc.
"""
from typing import Dict, FrozenSet, Iterable, Optional

from json_types import JsonValue

FEATURES = ("probing", "toolsetter", "surfaceMap", "camera", "macros", "gamepad")

LABELS = {
    "probing": "Probing",
    "toolsetter": "Toolsetter",
    "surfaceMap": "Surface map",
    "camera": "Camera",
    "macros": "Macros",
    "gamepad": "Gamepad",
}


def _span(lo: int, hi: int) -> FrozenSet[int]:
    return frozenset(range(lo, hi + 1))


#: The probe tip offset #3032 belongs to NO purpose: it has one writer, the
#: gateway, from the active calibration (P5-1 c, plan v6) — a page never
#: sends it.
OFFSET_VAR = 3032
OFFSET_REFUSAL = "The calibration offset is set by Apply or Reset"

#: Each purpose's variables (CLAUDE.md "Toolsetter Var-File Mapping", the
#: probe panel's #3014–#3035 without the offset — a calibration adds its axis
#: choice #3036 —, surface_scan.ngc's inputs) and its switch.
_PROBE_VARS = _span(3014, 3035) - {OFFSET_VAR}
PURPOSE_VARS: Dict[str, FrozenSet[int]] = {
    "probe": _PROBE_VARS,
    "calibration": _PROBE_VARS | {3036},
    "surface": _span(3050, 3059) | {3014, 3021},
    "toolsetter": _span(3004, 3013) | _span(3100, 3115),
}
PURPOSE_FEATURE = {"probe": "probing", "calibration": "probing", "surface": "surfaceMap",
                   "toolsetter": "toolsetter"}
#: The purposes whose lengths and feeds are the probing form's — in the
#: machine's unit, so the interpreter's program unit must be that one (P5-1
#: c, MT440-01).
UNIT_PURPOSES = frozenset({"probe", "calibration", "surface"})

#: The recognisable jobs and their switch — the gateway's ONE table of what a
#: switch refuses over WS (the inventory guard reads it). `set_params` is
#: switched by its purposes, `set_compensation` only when it switches ON.
COMMAND_FEATURES = {
    "probe_run": "probing",
    "twp_face_point": "probing",
    "twp_define_points": "probing",
    "twp_points_reset": "probing",
    "twp_plane_measure": "probing", "twp_results_reset": "probing", "twp_result_commit": "probing", "twp_restore_plane": "probing",
    # P5: the calibration candidate is probing's (plan v6: the switch at the commit)
    "cal_apply": "probing",
    "cal_discard": "probing",
    "cal_reset": "probing",
    "surface_scan_run": "surfaceMap",
    "set_compensation_method": "surfaceMap",
    "tool_measure": "toolsetter",
    "tool_unload_measure": "toolsetter",
    "run_macro": "macros",
}
#: The commands a switch refuses by their payload — the dispatch's own rule
#: (gateway `_command_feature_refusal`), named for the inventory.
VARIANT_COMMANDS = {
    "set_params": "the switch of each of its purposes (PURPOSE_FEATURE) — any off refuses the whole",
    "set_compensation": "surfaceMap when it switches ON — OFF is always admitted",
    "comp_answer": "surfaceMap when the answer switches ON again — every other answer is always admitted",
    "auto_run": "toolsetter with run from line's pre-measurement (pre_tool)",
}
#: The HTTP routes a switch refuses (macro writes; the camera's two).
ROUTE_FEATURES = {
    "PUT /macro": "macros",
    "POST /macro-upload": "macros",
    "DELETE /macro": "macros",
    "GET /camera/stream": "camera",
    "GET /camera/status": "camera",
}

#: Where a command came from, when it says so: the gamepad's commands carry
#: `via: "gamepad"` (R336 named the key `source`; `auto_run.source` is the
#: program text's fingerprint, so the marker took its own key).
VIA_VALUES = frozenset({"gamepad"})
VIA_FEATURE = {"gamepad": "gamepad"}
#: Every command the gamepad sends (useGamepad.ts) — each carries `via`;
#: the stops among them pass with the gamepad off (the gateway's
#: _WS_STOP_CMDS).
GAMEPAD_COMMANDS = frozenset({
    "jog_cont", "jog_incr", "jog_stop", "jog_stop_multi", "jog_change", "jog_lease_end",
    "cycle_start", "cycle_resume", "cycle_pause", "abort", "estop",
    "spindle_stop", "flood_on", "flood_off", "mist_on", "mist_off", "home_all",
})

M600_MODE = "m600"


def features_of(section: JsonValue) -> Dict[str, bool]:
    """The switches as they act: the server's section, each switch ON where
    the section does not hold it (no section = every function on)."""
    out = {f: True for f in FEATURES}
    if isinstance(section, dict):
        for f in FEATURES:
            value = section.get(f)
            if isinstance(value, bool):
                out[f] = value
    return out


def validate_features(data: JsonValue) -> None:
    """A `features` save: exactly the six switches, each a boolean. Raises
    ValueError — a partial or unknown key is an older or other page."""
    if not isinstance(data, dict):
        raise ValueError("Features: not a mapping — reload the page")
    unknown = sorted(set(data) - set(FEATURES))
    if unknown:
        raise ValueError(f"Features: unknown switch {unknown[0]} — reload the page")
    missing = [f for f in FEATURES if f not in data]
    if missing:
        raise ValueError(f"Features: {missing[0]} missing — reload the page")
    for f in FEATURES:
        if not isinstance(data[f], bool):
            raise ValueError(f"Features: {f} must be on or off")


def off_reason(feature: str) -> str:
    label = LABELS[feature]
    return f"{label} {'are' if label.endswith('s') else 'is'} off — Settings › Features"


def purpose_refusal(purpose, keys: Iterable) -> Optional[str]:
    """None when every key belongs to `purpose`, else why the whole set is
    refused (before anything is written)."""
    allowed = PURPOSE_VARS.get(purpose) if isinstance(purpose, str) else None
    if allowed is None:
        return "Parameters without a known purpose — reload the page"
    for k in keys:
        try:
            n = int(k)
        except (TypeError, ValueError):
            return f"#{k} is not a parameter number"
        if n == OFFSET_VAR:
            return OFFSET_REFUSAL
        if n not in allowed:
            return f"#{n} is not a {purpose} parameter — nothing written"
    return None


def sets_refusal(sets) -> Optional[str]:
    """`set_params {sets: {purpose: vars}}` — a form's values for one or more
    purposes as ONE command (Codex R344 SS-I10: two commands left the second
    in the browser, where an abort never reached it). None when every set is
    its purpose's own and a number two sets share has one value; else why the
    whole is refused, before anything is written."""
    if not isinstance(sets, dict) or not sets:
        return "Missing parameter sets — reload the page"
    seen: Dict[int, float] = {}
    for purpose, values in sets.items():
        if purpose not in PURPOSE_VARS:
            return "Parameters without a known purpose — reload the page"
        if not isinstance(values, dict) or not values:
            return f"Missing {purpose} values"
        why = purpose_refusal(purpose, values.keys())
        if why:
            return why
        for k, v in values.items():
            try:
                f = float(v)
            except (TypeError, ValueError):
                return f"#{k} is not a number"
            n = int(k)
            if n in seen and seen[n] != f:
                return f"#{n} differs between the purposes — nothing written"
            seen[n] = f
    return None


def merged_sets(sets: dict) -> Dict[str, object]:
    """The sets as one write (after sets_refusal: a shared number is equal)."""
    out: Dict[str, object] = {}
    for values in sets.values():
        out.update({str(k): v for k, v in values.items()})
    return out


def conflict(machine: Optional[dict], features: Optional[dict], saved: str) -> Optional[str]:
    """The ONE cross-section rule (SS334-02): the toolsetter OFF while the
    tool change measures with M600 is no state the suite stores — whichever
    section the save changes, its reason names what to do first."""
    on = features_of(features)
    mode = (machine or {}).get("toolChangeMode") if isinstance(machine, dict) else None
    if on["toolsetter"] or mode != M600_MODE:
        return None
    if saved == "features":
        return "Tool change uses M600 — choose another tool change mode first"
    return "Toolsetter is off — turn it on first (Settings › Features)"
