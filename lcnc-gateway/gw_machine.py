"""What the viewer draws of the machine: machine.json with its STLs, the unit
it is drawn in, and what is wrong with either (the config banner's words).

Used as `gw_machine.name`, never `from gw_machine import` (gateway_source.py)."""
import json
import time
import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
import lcnc_trace as _trace
import side_read
from gateway_util import kins_pivot_warning, rotary_model_warning
import gw_facts
import gw_link


# Machine viewer-model dir (machine.json + STLs). Overridable per-config via
# INI [DISPLAY] WEBUI_MACHINE_DIR (exported by the launcher) so e.g. the
# 5-axis sim can ship its own model without touching the default one. A
# missing/broken dir is NOT silent: _load_machine_config() already raises the
# operator-visible config warning banner in that case.
_machine_dir_env = os.environ.get("LCNC_WEBUI_MACHINE_DIR", "").strip()


MACHINE_DIR = Path(_machine_dir_env).expanduser() if _machine_dir_env else gw_facts.BASE_DIR / "machine"


# ── Config-fallback degraded state (issue #21) ──
# A unit-system or machine-geometry fallback is dangerous for a CNC, so it is
# surfaced to the operator (status_msg["config_warning"]) instead of silently
# becoming a normal default. Flags latch until a subsequent successful read.
_units_fallback_active = False


_units_fallback_reason = ""


_config_warning_active = False


_config_warning_reason = ""


# Viewer-config smells computed in build_viewer_init (review D4/D5): trt
# kins declared without INI-HALCMD pivot params, rotary axes on a model
# that articulates none. Rides the same config_warning banner; "" = clean.
_viewer_config_warning = ""


def _set_units_fallback(active: bool, reason: str = "") -> None:
    global _units_fallback_active, _units_fallback_reason
    if active and not _units_fallback_active:
        _trace.emit("config.units_fallback", level="warn", reason=reason)
    _units_fallback_active = active
    _units_fallback_reason = reason if active else ""


def get_machine_units() -> str:
    """Return 'in' or 'mm' based on INI [TRAJ]LINEAR_UNITS.

    Falling back to 'mm' is unit-ambiguous and unsafe for visualization/motion,
    so each fallback is surfaced via _set_units_fallback (issue #21) rather than
    silently returning a default.
    """
    if gw_facts._in_status_cycle():
        owner = gw_link.current_link()
        facts = gw_facts._link_facts.ask(owner.seq) if owner is not None else None
        if facts is None or facts.value is None:
            raise side_read.NotYet("LINEAR_UNITS")
        return "in" if facts.value.unit == "in" else "mm"
    if not gw_link._stat_now() or not getattr(gw_link._stat_now(), "ini_filename", None):
        _set_units_fallback(True, "no INI loaded")
        return "mm"
    try:
        lu = gw_facts._linear_units_word(gw_link.link().stat.ini_filename)
        if not lu:
            _set_units_fallback(True, "[TRAJ]LINEAR_UNITS missing")
            return "mm"
        _set_units_fallback(False)
        return "in" if lu.strip().lower() in ("inch", "in", "imperial") else "mm"
    except Exception as e:
        _set_units_fallback(True, f"INI parse error: {type(e).__name__}")
        return "mm"


def _load_machine_config() -> dict:
    """Load machine model config from machine.json, or return hardcoded defaults."""
    global _config_warning_active, _config_warning_reason
    cfg_path = MACHINE_DIR / "machine.json"
    if cfg_path.exists():
        try:
            with open(cfg_path) as f:
                cfg = json.load(f)
            print(f"[VINIT] Loaded machine config: {cfg.get('name', '?')}", flush=True)
            # A successful (re)load clears any earlier machine.json warning —
            # the operator fixed the file; don't keep bannering the old state.
            _config_warning_active = False
            _config_warning_reason = ""
            gw_facts._take_table_joints(cfg)
            return cfg
        except Exception as e:
            # Wrong geometry is an operator-visible degraded state, not a silent
            # default (issue #21).
            _trace.emit_exc("config.machine_json_load_failed", e, level="warn")
            _config_warning_active = True
            _config_warning_reason = f"machine.json load failed ({type(e).__name__}) — using default geometry"
    else:
        _trace.emit("config.machine_json_missing", level="warn", path=str(cfg_path))
        _config_warning_active = True
        _config_warning_reason = "machine.json missing — using default geometry"
    gw_facts._take_table_joints(None)
    # Fallback: hardcoded defaults (original PM-25MV setup)
    return {
        "name": "Default",
        "groups": [
            {"id": "x", "parent": "root"},
            {"id": "y", "parent": "root"},
            {"id": "z", "parent": "y"},
            {"id": "tool", "parent": "z"},
        ],
        "parts": [
            {"id": "frame",  "file": "frame.stl",  "group": None, "translate": [-760, -122, -294]},
            {"id": "x_axis", "file": "x_axis.stl", "group": "x",  "translate": [319, 398, -244]},
            {"id": "y_axis", "file": "y_axis.stl", "group": "y",  "translate": [-140, 0, 21]},
            {"id": "z_axis", "file": "z_axis.stl", "group": "z",  "translate": [0, 0, 0]},
        ],
        "kinematics": [
            {"group": "x", "joint": 0, "direction": "x", "sign": -1},
            {"group": "y", "joint": 1, "direction": "y", "sign":  1},
            {"group": "z", "joint": 2, "direction": "z", "sign":  1},
        ],
        "workGroup": "x",
        "toolGroup": "tool",
    }


# machine.json is mtime-cached: edits (or the file appearing/disappearing)
# are picked up on the next viewer_init build — no gateway restart needed.
# The viewer_init cache key includes the mtime so stale payloads can't serve.
_machine_cfg: Dict[str, Any] = {}


_machine_cfg_mtime: Optional[float] = None


def _machine_json_mtime() -> float:
    try:
        return (MACHINE_DIR / "machine.json").stat().st_mtime
    except OSError:
        return 0.0


def get_machine_cfg() -> Dict[str, Any]:
    """Current machine model config, reloading machine.json when its mtime changes."""
    global _machine_cfg, _machine_cfg_mtime
    mtime = _machine_json_mtime()
    if _machine_cfg_mtime is None or mtime != _machine_cfg_mtime:
        _machine_cfg = _load_machine_config()
        _machine_cfg_mtime = mtime
    return _machine_cfg


def _stl_versioned(filename: str) -> str:
    """Append ?v=<mtime> for immutable browser caching with automatic invalidation."""
    p = MACHINE_DIR / filename
    mtime = int(p.stat().st_mtime) if p.exists() else 0
    return f"{filename}?v={mtime}"


def _viewer_init_cache_key(stl_base_url: str, cfg: Dict[str, Any], cfg_mtime: float) -> Tuple:
    ini_filename = getattr(gw_link._stat_now(), "ini_filename", None) if gw_link._stat_now() else None
    if ini_filename and os.path.exists(ini_filename):
        try:
            ini_mtime = int(os.path.getmtime(ini_filename))
        except OSError:
            ini_mtime = 0
    else:
        ini_mtime = 0
    stl_mtimes: Tuple[int, ...] = tuple(
        int((MACHINE_DIR / p["file"]).stat().st_mtime)
        if (MACHINE_DIR / p["file"]).exists() else 0
        for p in cfg.get("parts", [])
    )
    axis_mask = getattr(gw_link._stat_now(), "axis_mask", 0) if gw_link._stat_now() else 0
    max_v = gw_link.safe_get("max_velocity", 0.0) or 0.0
    return (
        stl_base_url,
        ini_filename or "",
        ini_mtime,
        cfg_mtime,
        int(axis_mask),
        round(float(max_v), 3),
        stl_mtimes,
    )


def build_viewer_init(stl_base_url: str) -> Dict[str, Any]:
    """Build viewer init payload from machine.json config + INI-derived bounds.

    Result is cached on (stl_base_url, ini mtime, axis_mask, max_velocity,
    stl_mtimes). Storm of 10+ reconnecting clients pays the build cost
    once and then hits cache; cache invalidates automatically if the
    operator edits the INI, swaps a machine STL, or changes max_velocity
    via the UI."""
    # Cache lookup. Misses fall through to the existing build below. The
    # entries are read through a Link (axis mask, limits, the INI): owner-
    # bound like every session cache (Fable's check of f4ba0f31, VM-I08).
    vi_owner = gw_link.current_link()
    cfg = get_machine_cfg()
    _cache_key = _viewer_init_cache_key(stl_base_url, cfg, _machine_cfg_mtime or 0.0)
    _cached = gw_facts._session.viewer_init.get(_cache_key)
    if _cached is not None:
        _trace.emit("viewer_init.cache_hit", dt_ms=0)
        return _cached

    # Per-step timing collected for [CONN] probe; survives normal startup with
    # negligible cost (a few time.monotonic() calls).
    _bvi_t0 = time.monotonic()
    _bvi_steps: Dict[str, float] = {}

    def _mark(step: str, t0: float) -> None:
        _bvi_steps[step] = (time.monotonic() - t0) * 1000

    _t = time.monotonic()
    vi_stat = gw_link._stat_now()   # ONE status for the limits and the INI path below (package 2b)
    limits = gw_facts.read_machine_limits_from_ini(vi_stat) if vi_stat else None
    _mark("read_machine_limits", _t)
    if limits:
        bounds_origin, bounds_size = limits
    else:
        bounds_origin, bounds_size = [0, 0, 0], [0, 0, 0]

    _t = time.monotonic()
    units = get_machine_units()
    _mark("get_machine_units", _t)

    # Axis letters from axis_mask (e.g. XYZ=7, XYZAC=39). If LinuxCNC hasn't
    # connected yet, we ship no axes — the client waits for viewer_init before
    # rendering axis-dependent UI.
    _t = time.monotonic()
    # (never polled here: it runs beside the poller, on what that one read)
    axes = gw_facts._axes_from_mask(vi_stat.axis_mask) if vi_stat else []
    _mark("axes", _t)

    # Build parts with cache-busted filenames
    parts = []
    for p in cfg.get("parts", []):
        parts.append({
            "id": p["id"],
            "file": _stl_versioned(p["file"]),
            "group": p.get("group"),
            "translate": p.get("translate"),
            "rotate": p.get("rotate"),
            # Optional default color [r,g,b] 0–1 from machine.json (STL has no
            # color channel); user per-part overrides still win client-side.
            "color": p.get("color"),
            # Optional stock flag: the ONE body class the tool may FEED into
            # (collision sweep cutting semantics). Machine parts never are.
            "stock": p.get("stock"),
            # Collision PROXY (2026-09-13): a coarser mesh the sweep checks
            # INSTEAD of the display mesh (it must contain it — one box per
            # component for rails/blocks); versioned like `file`.
            # `collide: false` keeps a decorative part out of the sweep
            # entirely — a crash into it is then NOT reported, by declaration.
            "collision": _stl_versioned(p["collision"]) if p.get("collision") else None,
            "collide": p.get("collide"),
        })

    # INI/static fields — delivered once per connect so the per-tick status
    # payload doesn't re-ship them to every client every cycle.
    _t = time.monotonic()
    ini_cfg = gw_facts.get_ini_config()
    _mark("get_ini_config", _t)
    ini_filename = getattr(vi_stat, "ini_filename", None) if vi_stat else None

    # Kins declaration (TCP+TWP plan phase 1d): module/type/identity_first/
    # pivot params, parsed from the INI — the single source that also
    # configures the real kins ([KINS]KINEMATICS + HALCMD setp lines).
    # Declaration only: the client STORES it but keeps trivkins for the
    # whole-track transform until phase 2 lands per-segment modes (and the
    # TLO-flow audit — the kins' tool-offset pin is live, wcs.tool already
    # carries it; activating without that audit would double-count TLO).
    kins_decl = gw_facts._parse_kins_decl()

    # Viewer-config smells (review D4/D5) — banner-visible, never trace-only.
    # Recomputed on every cache-miss build; a cache hit keeps the previous
    # value (same inputs, same verdict).
    global _viewer_config_warning
    _viewer_config_warning = "; ".join(filter(None, [
        kins_pivot_warning(kins_decl),
        rotary_model_warning(axes, cfg.get("kinematics")),
    ]))
    if _viewer_config_warning:
        _trace.emit("viewer_init.config_warning", level="warn",
                    reason=_viewer_config_warning)

    ini_config = {
        "ini_filename": ini_filename,
        "linear_units": ini_cfg.get("linear_units"),
        "max_velocity": gw_link.safe_get("max_velocity", None),
        "max_jog_velocity": gw_facts.get_max_jog_velocity(),
        # Jogging before homing (package E): what each axis moves and the cap
        "joint_jog": gw_facts._joint_jog_public(),
        "default_jog_velocity": ini_cfg.get("default_jog_velocity"),
        "min_jog_velocity": ini_cfg.get("min_jog_velocity"),
        "max_angular_jog_velocity": ini_cfg.get("max_angular_jog_velocity"),
        "default_angular_jog_velocity": ini_cfg.get("default_angular_jog_velocity"),
        "min_angular_jog_velocity": ini_cfg.get("min_angular_jog_velocity"),
        "increments": ini_cfg.get("increments"),
        "default_spindle_speed": ini_cfg.get("default_spindle_speed"),
        "min_spindle_speed": ini_cfg.get("min_spindle_speed"),
        "max_spindle_speed": ini_cfg.get("max_spindle_speed"),
        "min_spindle_override": ini_cfg.get("min_spindle_override"),
        "max_spindle_override": ini_cfg.get("max_spindle_override"),
        "max_feed_override": ini_cfg.get("max_feed_override"),
        "debug": ini_cfg.get("debug", False),
    }

    out = {
        "units": units,
        "stl_base_url": stl_base_url,
        "axes": axes,
        "machine_bounds": {
            "origin": bounds_origin,
            "size": bounds_size,
        },
        "groups": cfg.get("groups", []),
        "parts": parts,
        "kinematics": cfg.get("kinematics", []),
        "workGroup": cfg.get("workGroup"),
        "toolGroup": cfg.get("toolGroup"),
        "kins": kins_decl,
        "ini_config": ini_config,
        # [TRAJ] LINEAR_UNITS as declared ("mm" / "in"), None when unread or
        # unknown — never get_machine_units()'s mm for an unknown word (the
        # run start guard's tolerance, plan run-playhead B rule 2)
        "linear_unit": gw_facts._declared_linear_unit(),
    }
    _bvi_total = (time.monotonic() - _bvi_t0) * 1000
    _trace.emit(
        "viewer_init.timing",
        total_ms=round(_bvi_total, 1),
        steps={k: round(v, 1) for k, v in _bvi_steps.items()},
    )
    # Store under the same key we looked up with at the top — only while
    # the Link it was read through is the published one.
    gw_link._owned_store("viewer_init", vi_owner, lambda: gw_facts._session.keep_viewer_init(_cache_key, out))
    return out
