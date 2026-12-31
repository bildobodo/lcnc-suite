#!/usr/bin/env python3
"""The native stage: cases on the VM's REAL LinuxCNC (plan Codex R282–R285,
the run contract R268/R269 FI265-04). Build step 1, the vertical slice:

  heavy lock → record the LAN instance (a trip nobody acknowledged refuses)
  → stop it, hash the operator's files → a run tree of the tested commit
  (its own build, a REAL node_modules copy) → the copy (install_examples
  --nc-files/--macro-dir relative, --confine the run) → the target check
  BEFORE the start (the copy as the template renders it, every mutable path
  and folder in the run, every helper the HAL starts by name the run tree's)
  → start (DISPLAY absolute, PATH=<run>/bin with the run tree's helpers)
  → the process proof → the cases (Home All, Home per joint 0/1/2, jog per
  axis and sign) → the report → the restore in `finally`.

Build step 2a (plan R283–R285): Z probing on the plate (+ the miss beyond the
search depth, a planted plate 1 mm off), M600 (unload T0, measure T1 with the
override lock, #3102 planted 1 mm off, the reset read back) and the M6 hold.
The client confirms nothing itself: every routine runs under the M6 helper
(test_support/tool_change.py) with its declared changes, fed the frames the
client RECEIVED, in order (R292 FI-I24); a routine ends on the interpreter
seen busy, then idle, AND its effect, judged on every frame (FI-I25).
Step 2b, run from line (contract FI292-01): the run writes and loads its
program, sends ONE auto_run as the UI does and judges the frames received
(the witness of line 7, the line's and the program's end, no earlier line
seen, the start point, the L+1 counter). The start point, the override
plateau and the retract path wait for the servo measurement, step 2c.

Never imports linuxcnc or hal: the gateway by its WebSocket, HAL by halcmd.
It runs only as a user unit whose ExecStopPost is the restore, so a killed
orchestrator still gives the LAN instance back:

  RUN=~/claude-work/live-tier/$(date +%Y%m%dT%H%M%S); PY=<worktree>/lcnc-gateway/.venv/bin/python3
  systemd-run --user --unit=native-run -p WorkingDirectory=<worktree> \\
    -p "ExecStopPost=$PY -I <worktree>/scripts/test_support/restore_lan.py --from $RUN/pre.json --out $RUN/restore-post.json" \\
    $PY -I <worktree>/scripts/native_run.py --run-dir $RUN --commit <commit>
"""
from __future__ import annotations

import argparse
import json
from contextlib import contextmanager
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_support import live_target as lt  # noqa: E402
from test_support import native_cases as nc  # noqa: E402
from test_support import restore_lan as rl  # noqa: E402
from test_support import heavy_lock as heavy  # noqa: E402
from test_support.heavy_lock import heavy_lock  # noqa: E402

PROFILES = {"3axis_xyz": ("lcnc_suite_sim_3axis_xyz.ini", 3)}
UNIT = "native-sim"
#: The suite's programs the copy's HAL starts by name — linked in <run>/bin to the RUN tree's.
HELPERS = {"hal_reader.py": "lcnc-gateway/hal_reader.py", "hal_watchdog.py": "lcnc-gateway/hal_watchdog.py",
           "err_reader.py": "lcnc-gateway/err_reader.py",
           "compensation.py": "subroutines/surfacemap/compensation.py", "lcnc-suite": "lcnc-suite"}
NC_FILES, MACROS = "nc_files", "macros"
JOG_START = (300.0, 300.0, -50.0)   # G53, inner: away from every limit (R283 FI282-05)
#: the case ids, LITERAL: a native evidence names its case and the binder
#: finds the title in this file (an f-string over expressions it cannot)
HOME_CASES = (("home-all", None), ("home-joint-0", 0), ("home-joint-1", 1), ("home-joint-2", 2))
#: where X and Y leave their sim home switches open: the switches close at
#: motor X > 1, Y > 0.5 (simulated_home_probe_basic.hal, hysteresis 0.02) and
#: a homed X or Y rests ON its latch (HOME = HOME_OFFSET = 0) — LinuxCNC
#: refuses a home with its shared switch closed ("Cannot home while shared
#: home switch is closed", live run 2026-11-05); the X/Y limit is -0.1
HOME_OFF_SWITCH = (-0.08, -0.08, 0.0)
JOG_CASES = (("jog-x+", 0, 1), ("jog-x-", 0, -1), ("jog-y+", 1, 1), ("jog-y-", 1, -1), ("jog-z+", 2, 1),
             ("jog-z-", 2, -1))
#: the same jogs judged from servo samples (step 2c) — F-JOG.S5 binds these
JOG_SERVO_CASES = {"jog-x+": "jog-x+.servo", "jog-x-": "jog-x-.servo", "jog-y+": "jog-y+.servo",
                   "jog-y-": "jog-y-.servo", "jog-z+": "jog-z+.servo", "jog-z-": "jog-z-.servo"}
#: what a case reads from a status frame — kept per frame, the rest is not
FRAME_KEYS = ("joint_pos", "current_vel", "interp_state", "inpos", "feed_override_enabled", "tool_number",
              "tool_offset", "tool_table_z", "tool_change_requested", "tool_change_seq", "tool_change_tool",
              "g5x_index", "g5x_offset", "motion_line", "call_level", "task_mode", "spindle_direction",
              "spindle_speed", "is_estop", "is_enabled", "eoffset_z", "eoffset_enabled", "comp_method",
              "comp_grid_version", "g92_offset", "rotation_xy")
# step 2a (plan R283–R285 FI282-05): the probe tool T99 at L0 = 50, started
# 8 mm over its contact (joint Z = plate + L0) inside #3020 = 10; the miss 15
# mm over it; the toolsetter's values as the copy ships them, #3005 slow 20
PROBE_TOOL, PROBE_L0 = 99, 50.0
PROBE_OVER, MISS_OVER = 8.0, 15.0
PROBE_VARS = (3014, 3015, 3016, 3017, 3020, 3021, 3030)          # what probe_z_minus_wco reads
TOOLSETTER_VARS = (3004, 3005, 3006, 3007, 3009, 3010, 3013) + tuple(range(3100, 3116))   # toolsetterVarMap
#: package G2 (Codex R326): the surface scan as the probe panel starts it —
#: the grid #3050–#3059 over the workpiece (nc.SCAN_AXIS: 5 × 5, X/Y
#: 518…582), fast 1500 / slow 50 mm/min, safe Z 15 and depth 25 in the WCS
#: (G54 Z = nc.SURFACE_BASE), the retract #3021 1 mm, #3014 the probe tool —
#: since plan R381 read from the panel's own job (probe_panel_jobs.json,
#: `surface_scan`), the one number source the browser case holds the page to
#: what the routine writes, and the map the gateway makes of it when it is complete
SCAN_FILE, MAP_FILE = "probe-scan.txt", "probe-results.txt"
SCAN_DEADLINE = 600.0
#: the compensation's readouts: program Z 12 under G43 H99 → the control
#: point −175 + 50 + 12 = −113; Q on the edge (534,550)–(550,550) at a
#: quarter (no node: there all three methods agree), A the centre node, B a
#: corner node 7.475 mm lower on the workpiece
COMP_Z, COMP_Q, COMP_A, COMP_B = 12.0, (538.0, 550.0), (550.0, 550.0), (518.0, 582.0)
COMP_EDGE = ((534.0, 550.0), (550.0, 550.0))      # Q's nearer and farther node
COMP_FEED = 1000.0                                # mm/min, the XY move A → B with compensation on
SETTLE_DEADLINE = 20.0      # s for a reading to settle (nc.settled_window), else it is not one
AT_TOL = 0.001              # mm: a readout move already there is not sent (no travel, no end)
METHOD_CONFIRM_S = 15.0     # s for a method switch and its reloaded map
OVERRIDE_CONFIRM_S = 5.0    # s for a status frame after M50 P1 to show the override free
MAP_RELOAD_S = 15.0         # s after the scan's end for the map's reload (its file → the map → reload-req → load)
#: the workpiece's chain in its thread order (hallib/sim_surface.hal)
SURFACE_CHAIN = ("surf-dx", "surf-dy", "surf-dx2", "surf-dy2", "surf-tilt", "surf-curve", "surf-z")
M600_SLOW = 20.0
#: M600's return (#3106 = 1) ends at the top of travel — the routine's
#: drive-free G53 Z0 (Z0 is the top on every config); since 2026-11-05 it
#: never puts the new TIP back at the start Z (from the top with a longer tool
#: that asked for the spindle past the Z limit — the first live runs)
M600_TOP_Z = 0.0
#: a write or start right after a routine waits this long for the gateway to
#: release the routine's start claim (~0.3 s after an error, live run 2026-11-05)
CLAIM_WAIT_S = 3.0
#: parameters per tagged DEBUG read ("P3100=#3100 " is 12 characters)
VARS_PER_READ = 12
MEASURED_TOOL = 1       # its case ids below name it literally ("m600-t1")
HOLD_S = 5.0
M6_DEADLINE = 60.0      # s for the held change to complete
# step 2b, run from line (Codex R292 FI292-01): the program the run writes
# into the copy's nc_files. Line 7 starts from the entry the dialog derives
# (X100 Y100 in G54, G21 — scanEntryPositionBefore); every Z keeps the joint
# within its window with T1's 50 mm (program Z + length ≤ 0). Z descends only
# by the program's own words (the dialog: "Z descends from safe height per the
# program's own words"): lines 7 and 8 run at the safe height the entry left,
# line 9 takes the joint to -30 (live run 2026-11-05 — the first expectation,
# line 7 at the skipped G0 Z-100, was the test's error)
RFL_PROGRAM = "\n".join([
    "(native stage: run from line - Codex R292 FI292-01)",
    "G21 G90 G94 G17 G54",
    "T1 M600",
    "S1000 M3",
    "G0 X100 Y100",
    "G0 Z-100",
    "G61.1 G1 X200 F3000",
    "G1 Y200",
    "G0 Z-80",
    "M5",
    "M2"]) + "\n"
RFL_FILE, RFL_LINE, RFL_ENTRY, RFL_SPEED = "native_rfl.ngc", 7, (100.0, 100.0), 1000.0
RFL_Z_LINE, RFL_Z_END = -100.0, -80.0
#: 2c-b (Codex R309–R310): G61.1 on line 7 itself (exact stop, modal: 8 and 9
#: too — a skipped line would not set it), so each line's axes are its own in
#: the servo stream; the routine's motion lines (from the run tree's text)
#: never meet the program's 1…N
#: — each text bound to the one checked (Codex R311 FI-I42): the routine is
#: MARKED_POS_ROUTINES' (gateway_util), the wrapper has no motion line
ROUTINE_TEXTS = {
    "subroutines/tool_length_probe/tool_touch_off.ngc":
        "38cedf45d16ece234d4149f551675cb062ca4dcf95f04442a842a3a59db48fb3",
    "subroutines/tool_length_probe/m600.ngc": "acbaeb68313eb7f769eea45f5b1bf83455d55976515857f47811c1d0d773e919"}
RFL_SAFE_Z = 0.0        # the joint Z the safe-Z step leaves (G53 Z0) — lines 7 and 8 run there
#: P2 (Codex R308–R309): a PROGRAM's M600 after a section saved with the
#: machine off; then a program with no motion — the same section, no write
TS_FILE, TS_IDLE_FILE = "native_ts_sync.ngc", "native_ts_idle.ngc"
TS_PROGRAM = f"G21 G90\nT{MEASURED_TOOL} M600\nM2\n"
TS_IDLE_PROGRAM = "G21 G90\nM2\n"
TS_DEADLINE = 240.0
#: step 3, the latch (plan Codex R283–R285, R313–R316): the gateway stopped
#: past the 0.5 s oneshot budget, then the post window; the recovery's own
#: post window. A variant is a run of its own — one instance each (R313 point 2)
LATCH_STOP_S, LATCH_POST_S, RECOVERY_POST_S = 0.9, 1.5, 1.0
#: how long the latch step waits for the first frame after the continue
LATCH_RESUME_WAIT_S = 10.0
VARIANTS = ("latch-delayed", "jog-lease", "parse-basis", "p4", "p2b", "p2b-builds", "p5", "abort", "sl", "sl-noclock",
            "right", "last-screen", "rest", "rfl-spindle")
#: the last screen (operator 2026-12-16): without a screen for this long in the
#: reload case (the marks and the hello still fit into the 3 s); watched on after the end (the oneshot's 0.5 s and the hold's
#: 1 s inside it); X moves at F1500 through every case, 12 s to its target
LS_RELOAD_S, LS_POST_S, LS_END_WAIT_S = 1.5, 2.0, 6.0
#: P5: the rect-boss calibration over the 3-axis sim's workpiece — a solid
#: 80 × 80 mm body (nc.SURFACE: the component's window is ± 40 mm of the
#: CONTROL POINT, so a side is touched at 510 / 590 whatever the tip's
#: diameter). Named 80 wide, the routine measures 80 − D and its error is
#: D / 2 of the probe tool's table diameter.
CAL_ROUTINE, CAL_WIDTH = "probe_cal_square_boss", 2 * nc.SURFACE["half"]
CAL_VARS = {3014: 99, 3015: 100, 3016: 400, 3017: 2500, 3018: 20, 3019: 2, 3020: 15, 3021: 2, 3022: 8, 3023: 10,
            3024: 0.5, 3025: 0, 3026: 0, 3027: 0, 3028: 0, 3029: 0, 3030: 1, 3031: 0, 3033: 0,
            3034: CAL_WIDTH, 3035: CAL_WIDTH, 3036: 0}
CAL_OVER, CAL_MISS = 5.0, 40.0          # mm over the body's top: inside, beyond #3020
CAL_PLANT = 0.123                       # a foreign #3032 the run must leave alone
CAL_DEADLINE = 240.0
#: the routine as upstream has it — the bundle before P5 (development)
CAL_BEFORE = "6c78780c"
CAL_OLD_NAME = "p5_old_square_boss"
#: P2a (machine day F24, 2026-11-21: one ~30 s full re-parse per probe op with
#: unchanged values): a loaded program that runs the toolsetter routine
#: (T1 M600 — `routine`), padded so its parse is felt; a warm-up probe op
#: applies the values once; then three probe-z ops with exactly those values.
#: The re-parses inside the window, by reason, are the measure.
PB_FILE = "native_parse_basis.ngc"
PB_PADDING = 20000
#: no parse running for this long = quiet (the drift poll runs at idle, the
#: read-back after it); bounded by PB_QUIET_MAX_S
PB_QUIET_S, PB_QUIET_MAX_S = 4.0, 240.0
#: how often the quiet wait re-reads the trace for the last op's owed read-back
PB_OWED_EVERY_S = 0.5
#: P4-1 (MT418-05): the E-Stop Reset's observed outcome — resets with the
#: chain closed, then held open at its head (the sim's e-stop loop into the
#: WebUI chain, hallib/lcnc_webui.hal), then closed again
ESTOP_RESET_CLOSED_N, ESTOP_RESET_OPEN_N = 5, 3
ESTOP_CHAIN_PIN = "and2.0.in0"
#: the gateway's settle window (gateway.ESTOP_RESET_SETTLE_S — read from its
#: records, this is only the fallback name for the report)
ESTOP_RESET_HOLD_S = 0.5
#: P4-7 (machine day F29, Codex R433): a parse error's line on the real task
#: — a tool the table lacks, named three ways, its word on line 8 (the
#: machine's T14 in line 8 said "(LINE 0)"). A number the example tables do
#: not hold: nothing is deleted from the run's table.
ERROR_LINE_TOOL, ERROR_LINE_AT = 97, 8
ERROR_LINE_PROGRAMS = (("error-line-m600", "T{t} M600"), ("error-line-m6", "T{t} M6"), ("error-line-t", "T{t}"))
#: step 3, the disconnect (SYS-CONN.S4): X back and forth at F6000 in the
#: machine frame (~20 s); a helper client A in its own process starts it and
#: goes away; the event read from the trace, then the window W
DISC_FILE = "native_disconnect.ngc"
DISC_PROGRAM = "\n".join(["G21 G90 G94", "G53 G0 Z0", "G53 G0 X100 Y300", "G53 G1 X600 F6000",
                           "G53 G1 X100", "G53 G1 X600", "G53 G1 X100", "M2"]) + "\n"
DISC_EVENT_S = {"close": 10.0, "heartbeat": 8.0}   # the gateway's own event, at most this long after
DISC_WINDOW_S = 3.0                                # observed after W (≥ 2 s proven from the periods)
#: step 3, many clients (SYS-CONN.S1): the perf matrix's big program (its
#: random walk, seed 42, 40 MB) without its tool change; N unarmed clients
#: fetch /preview at once after the load is published
CLIENTS_N, CLIENTS_MB = (("clients-4", 4), ("clients-8", 8)), 40   # literal case ids (R292)
CLIENTS_PRE_S, CLIENTS_TAIL_S, CLIENTS_POST_S = 1.3, 5.0, 1.3
CLIENTS_PUBLISH_S = 600.0
RFL_DEADLINE = 300.0    # s: the pre-measurement, the entry and the program
# step 2c (plan Codex R299–R301)
PLATEAU_START, PLATEAU_END, PLATEAU_FEED = (100.0, 300.0, -50.0), 500.0, 6000.0
GOTO_START, GOTO_G54 = (200.0, 200.0, -60.0), (100.0, 100.0)
SHORT_GRACE = 2.0       # s: a block too short to show busy ends after this idle time (the gateway's own rule)
DEBUG_WAIT = 3.0        # s for a DEBUG line to come back through the error channel, per attempt


class Refused(RuntimeError):
    """A precondition of the run does not hold — nothing of the machine was touched past it."""


class NotAdmitted(RuntimeError):
    """A finish's send refused at the send: a trip or a lost link was already
    received — nothing is sent (Codex R383 VM-I23)."""


class StepFailed(RuntimeError):
    """A step that ends the run after measuring: its rows stay in the report
    (a sequence that ends FAIL takes its instance down — R283 FI282-02)."""

    def __init__(self, rows: list[dict], reason: str):
        super().__init__(reason)
        self.rows = rows


def write_json(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, default=str) + "\n")
    tmp.replace(path)


def run(host, steps, run_dir: Path) -> dict:
    """The core: record, stop, the steps, the restore in `finally`. `steps`
    is a list of (name, fn(ctx)) — fn returns rows or raises. pre.json is on
    disk from the record on, with the hashes from the stop on: whatever kills
    this process, ExecStopPost restores from it."""
    # a NEW, empty run folder — nothing in it was put there before the run (R286 FI-I20)
    run_dir.parent.mkdir(parents=True, exist_ok=True)
    run_dir.mkdir()
    report: dict = {"started": time.time(), "steps": [], "rows": []}
    pre = rl.record(host)                     # raises TakeOverRefused: nothing touched
    # the run folder's identity, on disk before the stop: what lies in it is
    # the run's — a restore after an abort may remove the run's own tree even
    # before git made it a clone (Codex R331 FI-I62)
    st = run_dir.stat()
    pre["run_id"] = [st.st_dev, st.st_ino]
    pre_path = run_dir / "pre.json"
    write_json(pre_path, pre)
    # from the stop on the LAN instance's return is OWED: the heavy lock is this
    # run's restore's alone until it is settled — a killed run's ExecStopPost
    # restore takes it before any waiting gate (Codex R331 FI-I60 A)
    heavy.owe(str(run_dir.resolve()))
    # what the run OWNS — its tree, its test unit — on disk before each exists
    # (R286 FI-I19): ExecStopPost ends them from here when this process died
    ctx = {"run": run_dir, "pre": pre, "report": report, "state": {}}
    try:
        rl.stop_lan(host, pre)
        write_json(pre_path, pre)             # with the hashes the stop left
        for name, fn in steps:
            report["steps"].append(name)
            ctx["rows"] = []            # the step's rows as it measures them: kept on ANY exception
            rows = fn(ctx) or []
            report["rows"] += rows
    except Exception as e:  # noqa: BLE001 — every failure ends in the restore and the report
        rows = getattr(e, "rows", None)
        report["rows"] += rows if rows is not None else ctx.get("rows", [])
        report["error"] = f"{type(e).__name__}: {e}"
        report["traceback"] = traceback.format_exc()
    finally:
        cleanup = ctx.get("cleanup")
        if cleanup:
            try:
                cleanup()
            except Exception as e:  # noqa: BLE001
                report["cleanup_error"] = f"{type(e).__name__}: {e}"
        report["restore"] = rl.restore(host, pre, ctx["state"], first=run_dir / "restore.json",
                                       save=lambda st: write_json(run_dir / "state.json", st))
        write_json(run_dir / "state.json", ctx["state"])
        # after the restore: the run's processes have ended, their last words included.
        # A check that raises is no proof of a clean run and never costs the
        # report: its failure is a damaged record (Codex R371 VM-I15)
        try:
            report["crashes"] = run_crashes(run_dir / "logs")
        except Exception as e:  # noqa: BLE001 — named in the report, which still gets written
            report["crashes"] = [{"file": "crash.log*",
                                  "damaged": f"the crash check raised {type(e).__name__}: {str(e)[:120]}"}]
        # the owed return stays owed: the run's FINAL restore — its unit's
        # ExecStopPost, the record a gate demands — settles it (Codex R332 A1:
        # settled here, a waiting gate came in before that restore)
        report["ended"] = time.time()
        write_json(run_dir / "report.json", report)
    return report


#: the trace's levels (lcnc_trace.emit's callers and the launcher's own lines)
TRACE_LEVELS = frozenset({"debug", "info", "warn", "error"})
#: what lcnc_trace._CrashFilter admits to crash.log
CRASH_TAG_PREFIXES = ("crash.", "browser.error.")


def _crash_record_problem(rec: object) -> str | None:
    """Why a crash.log line is no classifiable record, or None: the fields
    the verdict rests on — a known level and a tag the crash filter admits
    (Codex R370 VM-I15: `{}`, a null level and "erorr" each read as clean)."""
    if not isinstance(rec, dict):
        return "not a JSON object"
    tag, level = rec.get("tag"), rec.get("level")
    if not (isinstance(tag, str) and any(tag.startswith(p) and len(tag) > len(p) for p in CRASH_TAG_PREFIXES)):
        return f"no crash tag ({str(tag)[:60]!r})"
    # the type BEFORE the set lookup: a list or an object is unhashable and
    # raised out of the run's completion — no report.json (Codex R371 VM-I15)
    if not (isinstance(level, str) and level in TRACE_LEVELS):
        return f"no known level ({str(level)[:20]!r})"
    return None


def run_crashes(log_dir: Path) -> list[dict]:
    """Every error-level record in the run's crash.log (and its rotations):
    an unhandled exception in any of the run's processes is a finding,
    whatever the rows say. A line that is no classifiable record — no JSON,
    no object, no crash tag, no known level — is one too, as damaged
    evidence with its file and reason: an unknown level is no proof of a
    clean run (Codex R370 VM-I15). A valid record below error (crash.signal
    at info) is no finding.

    Package 3b: a BrokenPipeError out of the gateway's instance-ended chain
    sat in the crash.log of 28 of the 82 kept native and install run folders
    since 2026-11-01 (the first on 2026-11-06) — every report said PASS."""
    found: list[dict] = []
    for f in sorted(log_dir.glob("crash.log*")):
        for line in f.read_text(errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                found.append({"file": f.name, "unparsed": line[:200]})
                continue
            problem = _crash_record_problem(rec)
            if problem:
                found.append({"file": f.name, "damaged": problem, "line": line[:200]})
            elif rec.get("level") == "error":
                tb = [x.strip() for x in str(rec.get("tb_tail") or "").splitlines() if x.strip().startswith("File ")]
                found.append({"file": f.name, **{k: rec[k] for k in ("proc", "tag", "exc_type", "exc_msg", "message")
                                                 if k in rec},
                              **({"where": tb[-1][-160:]} if tb else {})})
    return found


def verdict(report: dict) -> str:
    """PASS only with every row PASS, no error, no crash record of the run's
    processes, the run's own resources ended, the LAN returned complete and
    its isolation proven (an empty list)."""
    if report.get("error") or report.get("cleanup_error") or report.get("crashes"):
        return "FAIL"
    r = report.get("restore", {})
    # isolation: [] is proven; a list names what changed; None was never proven (R286 FI-I21)
    if r.get("outcome") != "complete" or r.get("isolation") != [] or r.get("cleanup"):
        return "FAIL"
    # an informational row (the status-frame jog beside its servo row, R302
    # FI-I35) decides only with a contradiction — its missing proof never
    rows = [x for x in report.get("rows", []) if not (x.get("informational") and x["status"] != "FAIL")]
    if not rows or any(x["status"] != "PASS" for x in rows):
        return "FAIL" if any(x["status"] == "FAIL" for x in rows) else "incomplete"
    return "PASS"


# ── The real steps ──────────────────────────────────────────────────────

def in_restore_unit(unit: str = "native-run") -> bool:
    """This process runs in the user unit whose ExecStopPost is the restore."""
    if not os.environ.get("INVOCATION_ID"):
        return False
    out = subprocess.run(["systemctl", "--user", "show", unit, "-p", "ExecStopPost", "-p", "MainPID", "--no-pager"],
                         capture_output=True, text=True).stdout
    return "restore_lan.py" in out and f"MainPID={os.getpid()}" in out


def one_reader_preflight(tree: Path) -> list[str]:
    """F-FLOOD MT528-05: err_reader.py is the ONLY reader of the instance's
    error channel. Before a run: the run tree's product code and this
    harness (native_run.py and its test_support) open none — a second
    reader would take messages from the gateway and the run would prove
    nothing about them."""
    from test_support import one_reader
    product = [p for p in sorted((tree / "lcnc-gateway").glob("*.py"))
               if p.name not in ("err_reader.py", "fake_linuxcnc.py", "link_fixture.py", "conftest.py")
               and not p.name.startswith("test_")]
    harness = [HERE / "native_run.py", *sorted((HERE / "test_support").glob("*.py"))]
    return one_reader.problems(product + harness)


def make_tree(commit: str, profile: str):
    def step(ctx):
        run = ctx["run"]
        tree = run / "tree"
        ctx["state"].update(tree=str(tree), tree_of=str(HERE.parent))
        save_state(ctx)
        subprocess.run(["git", "-C", str(HERE.parent), "worktree", "add", "--detach", str(tree), commit],
                       check=True, capture_output=True)
        src = HERE.parent / "lcnc-webui/node_modules"
        subprocess.run(["cp", "-a", "--reflink=auto", str(src), str(tree / "lcnc-webui/node_modules")], check=True)
        same = lt.shared_inodes(tree / "lcnc-webui/node_modules", src)
        if same:
            raise Refused(f"node_modules shares files with the original ({', '.join(same)}) — no copy")
        venv = HERE.parent / "lcnc-gateway/.venv"
        (tree / "lcnc-gateway/.venv").symlink_to(venv.resolve())   # read-only shared resource (R269), its freeze in the report
        ctx["report"]["venv"] = {"path": str(venv.resolve()), "freeze": subprocess.run(
            [str(venv / "bin/python3"), "-m", "pip", "freeze"], capture_output=True, text=True).stdout}
        b = subprocess.run(["npm", "run", "build"], cwd=tree / "lcnc-webui", capture_output=True, text=True)
        if b.returncode:
            raise Refused(f"the run tree's build failed: {b.stdout[-400:]}{b.stderr[-400:]}")
        ctx["tree"] = tree
        problems = one_reader_preflight(tree)
        if problems:
            raise Refused("a second error-channel reader: " + "; ".join(problems[:5]))
        ctx["commit"] = ctx["report"]["commit"] = subprocess.run(["git", "-C", str(tree), "rev-parse", "HEAD"],
                                                                 capture_output=True, text=True, check=True).stdout.strip()
        ctx["report"]["profile"] = profile
        return []
    return ("tree", step)


def make_copy(profile: str):
    def step(ctx):
        run, tree = ctx["run"], ctx["tree"]
        config = run / "configs/sim"
        r = subprocess.run([sys.executable, "-I", str(tree / "scripts/install_examples.py"), "--repo", str(tree),
                            "--destination", str(config), "--backup-root", str(run / "config-backups/sim"),
                            "--nc-files", NC_FILES, "--macro-dir", MACROS, "--confine", str(run)],
                           capture_output=True, text=True)
        if r.returncode:
            raise Refused(f"the copy was refused: {r.stderr.strip()[-400:]}")
        # named .local/bin: the installed `linuxcnc` script puts ~/.local/bin (the
        # MAIN checkout's links) first when PATH holds no ".local/bin" (R286 FI-I18)
        bin_ = run / ".local/bin"
        bin_.mkdir(parents=True)
        for name, rel in HELPERS.items():
            (bin_ / name).symlink_to(tree / rel)
        ini = config / PROFILES[profile][0]
        path = f"{bin_}:/usr/local/bin:/usr/bin:/bin"
        effective = lt.linuxcnc_path(path)            # what HAL will search: the launcher's own rule
        which = lambda n: shutil.which(n, path=effective)  # noqa: E731
        try:
            lt.check_copy(str(ini), str(tree / "examples/sim_config"), which, nc_files=NC_FILES, macro_dir=MACROS)
        except ValueError as e:
            raise Refused(f"target check: {e}") from None
        problems = lt.confinement_problems(ini, run, tree)
        if problems:
            raise Refused("paths: " + "; ".join(problems))
        ctx.update(config=config, ini=ini, path=path)
        return []
    return ("copy", step)


def start_copy():
    def step(ctx):
        run, ini = ctx["run"], ctx["ini"]
        # HAL can fail before DISPLAY ever runs. Name the missing TWP body
        # before starting a unit, instead of waiting 180 s for /ready. Read
        # the run's copy: older six-axis commits do not load this component.
        if ini.name == "lcnc_suite_sim_6axis_twp_xyzabc.ini":
            core = ini.parent / "hallib/core_sim_6.hal"
            if core.is_file() and any(line.split("#", 1)[0].strip() == "source hallib/sim_twp_contact.hal"
                                      for line in core.read_text().splitlines()):
                from config_sync_check import component_problem
                problem = component_problem(ctx["tree"] / "examples/sim_config", "sim_twp_contact")
                if problem:
                    raise Refused(problem)
        env = {"PATH": ctx["path"], "LCNC_LOG_DIR": str(run / "logs"), "PYTHONPYCACHEPREFIX": str(run / "pycache"),
               "LCNC_WEBUI_BROWSER": "0", "LCNC_WEBUI_HOST": "127.0.0.1", "LCNC_WEBUI_DEV": "0"}
        (run / "logs").mkdir(exist_ok=True)
        # one unit name per run, never reused: a name intended is no unit owned
        # (R287 FI-I19 B) — ownership is the InvocationID the START gave
        unit = f"{UNIT}-{run.name}"
        # what identifies the start if this process dies before its ownership is written (R288)
        ctx["state"].update(test_unit_intent=unit, test_unit_wd=str(ctx["config"]), test_ini=str(ini))
        save_state(ctx)
        subprocess.run(["systemd-run", "--user", f"--unit={unit}", "-p", f"WorkingDirectory={ctx['config']}"]
                       + [f"-E{k}={v}" for k, v in env.items()] + ["linuxcnc", str(ini)], check=True, capture_output=True)
        from test_support.system_host import SystemHost
        sh = SystemHost()
        invocation = sh.unit_status(unit)["invocation"]
        if not invocation:
            raise Refused(f"{unit} started without an InvocationID — its ownership is not proven")
        ctx["state"].update(test_unit=unit, test_unit_invocation=invocation)
        save_state(ctx)
        if not rl_host_ready(180):
            raise Refused("the copy's gateway did not answer /ready within 180 s")
        inst = sh.lan_instance()
        if not inst or not sh.unit_owns(unit, inst[1]):
            raise Refused(f"no LinuxCNC instance of {unit} found")
        ctx["state"]["test_instance"] = [inst[1], inst[2]]
        save_state(ctx)
        procs = lt.read_procs()
        problems = lt.process_problems(procs, ctx["tree"], ini, venv=(HERE.parent / "lcnc-gateway/.venv").resolve())
        gw = next((p for p in procs if "gateway:app" in p["cmdline"]), None)
        problems += lt.log_problems(lt.open_files(gw["pid"]), run / "logs") if gw else []
        if problems:
            raise Refused("process proof: " + "; ".join(problems))
        problems = lt.launcher_log_problems(procs, run / "logs", lt.proc_env)
        if problems:
            raise Refused("; ".join(problems))
        return []
    return ("start", step)


def rl_host_ready(timeout) -> bool:
    from test_support.system_host import SystemHost
    return SystemHost().wait_ready(timeout)


def _stop_copy(ctx):
    """The client's own end (abort, disarm, close) — its failure is named.
    The test unit and the tree are the restore's (rl.end_test_resources),
    one code for `finally` and ExecStopPost."""
    reader = ctx.pop("servo_reader", None)
    if reader:
        reader.stop()
    client = ctx.pop("client", None)
    try:
        # before the unload: a failed `unloadrt` left the client's last Abort
        # open for 5 s (39 of 39 runs; 0 of 90 where it worked) — a stall of
        # the rig, booked as one of the suite (2026-12-23)
        if client:
            client.close(strict=True)
    finally:
        if reader:
            # the stream segment goes with the sampler — never left for the next run
            try:
                ctx["servo"].gate("unloadrt", "sampler")
                ctx["report"]["servo_unload"] = "unloaded"
            except Exception as e:  # noqa: BLE001 — named; the next run's setup clears it
                ctx["report"]["servo_unload"] = f"{type(e).__name__}: {e}"


def save_state(ctx):
    write_json(ctx["run"] / "state.json", ctx["state"])


def connect_client():
    def step(ctx):
        from test_support.live_session import SimulatorClient
        token = (lt.ini_values(ctx["ini"].read_text()).get(("DISPLAY", "WEBUI_TOKEN")) or [""])[-1]
        client = SimulatorClient(token, session="native-stage", auto_confirm=False, keep=FRAME_KEYS)
        ctx.update(client=client, frames=client.frames, cleanup=lambda: _stop_copy(ctx))
        client.start()
        # the gateway refuses every command with a state gate until its first
        # poll ("Machine status not read yet", BG-12) — live run 2026-11-05
        _wait(client, lambda s: s.get("is_estop") is not None, 30, "the gateway's first status")
        client.request("estop_reset")
        _wait(client, lambda s: s.get("is_estop") is False, 10, "E-Stop reset")
        client.request("machine_on")
        _wait(client, lambda s: s.get("is_enabled") is True, 10, "machine on")
        return []
    return ("connect", step)


def servo_device():
    """Step 2c (plan Codex R299–R301): the sampler loaded and wired into the
    TEST instance at run time, its reader started; the halcmd changes, the
    wiring and the thread as read back go into the report."""
    def step(ctx):
        from test_support import servo as sv
        ini_period = int(float((lt.ini_values(ctx["ini"].read_text()).get(("EMCMOT", "SERVO_PERIOD")) or ["0"])[-1]))
        gate = sv.HalGate()
        ctx["report"]["servo"] = setup = sv.setup(gate, clear=sv.clear_stale_stream)
        # the clock the periods are counted in, READ here (R317 FI-I45): every
        # time verdict needs it — another binary leaves every time row open
        from test_support import servo_time as stime
        ctx["clock"] = ctx["report"]["clock"] = stime.read_clock_contract()
        reader = sv.Reader()
        reader.start()
        ctx["servo_reader"] = reader
        ctx["servo"] = sv.Measurement(gate, reader, ini_period_ns=ini_period, period_ns=setup["thread"]["period_ns"])
        ctx["servo_period_s"] = setup["thread"]["period_ns"] / 1e9
        return []
    return ("servo", step)


@contextmanager
def _section(ctx, case: str):
    """ONE attempt's servo section for `case`: the start mark awaited before
    the body runs, the end mark set and read after it — on every path, so
    the gate closes. The section is in the yielded box afterwards, its audit
    (marks, number bounds, integrity, the HAL commands) in the report and its
    raw samples in a file beside it (R302 FI-I34). A failing END is kept as
    the box's "error" — the caller ends the run AFTER its rows (FI-I31)."""
    m = ctx["servo"]
    attempt = m.begin()
    box: dict = {"attempt": attempt}       # a step's own phase marks go through it (step 3)
    try:
        yield box
    finally:
        try:
            sec = m.end(attempt)
        except Exception as e:  # noqa: BLE001 — named and ends the run after the rows
            sec = None
            box["error"] = f"{type(e).__name__}: {e}"
        record = {"case": case, "attempt": attempt.get("k"), "end_error": box.get("error")}
        if "t_reply" in box:
            record["t_reply"] = box["t_reply"]     # the reply the case is judged from (R306)
        if sec is not None:
            sec["clock"] = ctx.get("clock")        # the time's unit, read in the run (R317 FI-I45)
            box["section"] = sec
            if sec.get("end_error"):
                box["error"] = sec["end_error"]
            record.update(start_mark=sec.get("start_mark"), end_mark=sec.get("end_mark"), first_n=sec.get("first_n"),
                          end_n=sec.get("end_n"), integrity=sec.get("integrity"), problems=sec.get("problems"),
                          hal=sec.get("hal"), samples=len(sec["samples"]), file=None, end_error=box.get("error"))
            if ctx.get("run"):
                name = f"servo-{case}.jsonl"
                try:
                    with (ctx["run"] / name).open("w") as f:
                        for t, n, vals in sec["samples"]:
                            f.write(json.dumps([t, n, list(vals)]) + "\n")
                    record["file"] = name
                    # the time evidence beside it (step 3, R315): t0, the phase
                    # marks and each sample's receipt, integer ns
                    write_json(ctx["run"] / f"servo-{case}.time.json",
                               {"t0_ns": sec.get("t0_ns"), "phases": sec.get("phases"),
                                "recv_ns": sorted((sec.get("recv_ns") or {}).items())})
                    record["time_file"] = f"servo-{case}.time.json"
                except OSError as e:
                    # the samples not written: named, kept in memory, the run ends after the rows (R303)
                    record["file_error"] = f"{type(e).__name__}: {e}"
                    box.setdefault("error", f"the servo samples not written — {record['file_error']}")
        ctx.setdefault("report", {}).setdefault("servo_sections", []).append(record)


def _servo_failed(box, rows, what):
    """A section whose END failed: the rows measured so far stay, the run ends."""
    if "error" in box:
        raise StepFailed(rows, f"{what}: the servo measurement failed — {box['error']}")


def _servo_prep(c):
    """The common preparation of every 2c case (R300): units, the fixture,
    no G92, no tool offset — read back where the status shows it."""
    for line in ("G21", "G90", "G94", "G54", "G92.1", "G49"):
        _short(c, line)


def _wait(client, pred, timeout, what):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if client.error:
            raise RuntimeError(client.error)
        if pred(client.status):
            return dict(client.status)
        time.sleep(0.02)
    raise RuntimeError(f"{what}: not reached within {timeout} s")


def home_cases(joints: int):
    def step(ctx):
        c, rows = ctx["client"], ctx.setdefault("rows", [])
        if len(HOME_CASES) != joints + 1:
            raise Refused(f"the home cases name {len(HOME_CASES) - 1} joints, the profile has {joints}")
        try:
            for case, joint in HOME_CASES:
                # each case from a start LinuxCNC homes from: every joint
                # homed, X and Y off their switches, then all unhomed
                _home_joints(c, joints)
                _to(c, *HOME_OFF_SWITCH)
                c.request("unhome_all")
                _wait(c, lambda s: s.get("homed_joints") is not None and not any(s["homed_joints"]), 15, "unhomed")
                expected = [True] * joints if joint is None else [j == joint for j in range(joints)]
                # per AXIS since package 3a (F-HOME.S2b): on the 3-axis profile
                # (trivkins coordinates=XYZ, sequences 1/1/0) axis i IS joint i
                c.request("home_all") if joint is None else c.request("home", axis=joint)
                try:
                    st = _wait(c, lambda s: (s.get("homed_joints") or []) == expected and s.get("inpos"), 60, case)
                    observed, completed = st.get("homed_joints"), True
                except RuntimeError:
                    # the bits alone are no PASS: the completion never came (R286 FI-I22)
                    observed, completed = c.status.get("homed_joints"), False
                rows.append(nc.eval_home(case, expected, observed, completed))
            _home_joints(c, joints)         # homed for the jogs
        except StepFailed:
            raise
        except RuntimeError as e:
            # the measured cases stay in the report (FI-I31's rule for every step)
            raise StepFailed(rows, f"the home step: {e}") from e
        return rows
    return ("home", step)


def _home_joints(c, joints: int):
    """Every joint homed: each one not homed ALONE, in joint order — a Home
    All would re-home the homed ones, which may rest on their switch."""
    for j in range(joints):
        if not (c.status.get("homed_joints") or [False] * joints)[j]:
            c.request("home", axis=j)      # axis i = joint i on the 3-axis profile (package 3a)
            _wait(c, lambda s, j=j: (s.get("homed_joints") or [False] * joints)[j] and s.get("inpos"), 60,
                  f"joint {j} homed")


def jog_cases(joints: int):
    def step(ctx):
        # every row as it is judged into the step's rows — a servo row too,
        # kept on any later exception (Codex R306 FI-I36)
        c, frames, rows = ctx["client"], ctx["frames"], ctx.setdefault("rows", [])
        start = "G53 G0 " + " ".join(f"{a}{v:g}" for a, v in zip("XYZ", JOG_START))
        if {axis for _, axis, _ in JOG_CASES} != set(range(joints)):
            raise Refused(f"the jog cases do not name the profile's {joints} axes")
        if "servo" in ctx:
            _servo_prep(c)
        for case, axis, sign in JOG_CASES:
            c.request("mdi", text=start)
            _wait(c, lambda s: s.get("inpos") and s.get("interp_state") == 1 and _near(s, JOG_START), 30, "the jog start")
            c.request("set_mode", mode=1)   # MANUAL for the jog
            p0 = c.status["joint_pos"][axis]
            with (_section(ctx, JOG_SERVO_CASES[case]) if "servo" in ctx else _no_section()) as box:
                c.request("jog_cont", axis=axis, vel=sign * nc.JOG_SPEED)
                time.sleep(0.3)
                c.request("jog_stop", axis=axis)
                t_reply = box["t_reply"] = time.monotonic()   # in the section's audit (R306)
                time.sleep(1.0)             # the post window: 1.0 s from the reply (R300)
            if "section" in box:
                from test_support import servo_cases as sc
                rows.append(sc.eval_jog_servo(JOG_SERVO_CASES[case], axis, sign, box["section"], t_reply))
            _servo_failed(box, rows, case)
            if c.error:
                raise RuntimeError(f"{case}: the session ended — {c.error}")
            seen = list(frames)
            # the bracket around the reply (R287 FI-I23): the last frame before it, every one after
            prior = [(t - t_reply, st) for t, st in seen if t < t_reply]
            before = (prior[-1][0], _pos(prior[-1][1], axis)) if prior else None
            samples = [(t - t_reply, _pos(st, axis), _vel(st)) for t, st in seen if t >= t_reply]
            row = nc.eval_jog(case, axis, sign, p0, before, samples)
            # with the servo measurement the status row informs: its missing
            # proof never holds back the servo row, a contradiction still counts (R302 FI-I35)
            rows.append({**row, "informational": True} if "servo" in ctx else row)
        if c.error:
            raise RuntimeError(f"the session ended after the jogs — {c.error}")
        return rows
    return ("jog", step)


@contextmanager
def _no_section():
    yield {}


#: the jog lease's native case (P1b, plan MT423-04): the client renews as the
#: page's main thread does, then stops — the gateway's expiry on the REAL
#: controller: the deadline, the JOG_STOP it wrote, the standstill, each seen
LEASE_SPEED = 20.0          # mm/s: 3 s of a kept jog stay well inside the travel
LEASE_RENEW_S = 0.1         # the page's period (jogLease.ts RENEW_MS)
LEASE_KEEP_S = 3.0          # renewed throughout: never interrupted
LEASE_HOLD_S = 1.0          # renewed, then not
LEASE_AFTER_S = 3.0         # watched after the last renewal


def _renew_for(c, lease: int, seconds: float) -> float:
    """`jog_renew` for `lease` every LEASE_RENEW_S for `seconds`; the last
    send's time."""
    end = time.monotonic() + seconds
    last = time.monotonic()
    while time.monotonic() < end:
        c.send({"cmd": "jog_renew", "ids": [lease]})
        last = time.monotonic()
        time.sleep(LEASE_RENEW_S)
    return last


def _raw_course(samples) -> list:
    """(t, position, velocity) rows as plain lists, for the report."""
    return [[round(t, 4), None if p is None else round(p, 4), None if v is None else round(v, 4)]
            for t, p, v in samples]


def _raw_events(events) -> list:
    """The client's lease notices (t, frame) as plain lists, for the report."""
    return [[round(t, 4), e] for t, e in list(events)]


def jog_lease_cases():
    def step(ctx):
        c, frames, rows = ctx["client"], ctx["frames"], ctx.setdefault("rows", [])
        axis = 0
        start = "G53 G0 " + " ".join(f"{a}{v:g}" for a, v in zip("XYZ", JOG_START))

        def to_start():
            c.request("mdi", text=start)
            _wait(c, lambda s: s.get("inpos") and s.get("interp_state") == 1 and _near(s, JOG_START), 30, "the jog start")
            c.request("set_mode", mode=1)   # MANUAL for the jog

        def course(t0):
            return [(t, _pos(st, axis), _vel(st)) for t, st in list(frames) if t >= t0]

        def first_moving(t0, p0, sign):
            for t, p, _v in course(t0):
                if p is not None and sign * (p - p0) > 0.05:
                    return t
            return None

        # renewed for 3 s: never interrupted, then the gesture's own end
        to_start()
        p0, t0 = c.status["joint_pos"][axis], time.monotonic()

        def kept():
            c.request("jog_cont", axis=axis, vel=-LEASE_SPEED, lease=1)
            t_end = _renew_for(c, 1, LEASE_KEEP_S)
            c.request("jog_lease_end", lease=1)
            _wait(c, lambda s: (_vel(s) is not None and _vel(s) <= nc.STANDSTILL), 10, "the kept jog's standstill")
            return t_end
        t_end, _window_kept = _framed(ctx, c, "jog-lease-kept", kept)
        kept_samples = course(t0)
        kept_moving = first_moving(t0, p0, -1)
        kept_row = nc.eval_lease_kept("jog-lease-kept", 1, kept_samples, kept_moving, t_end,
                                      list(c.lease_events))
        rows.append(kept_row)
        # the raw evidence, kept for a re-evaluation (Codex R427 MT-I10)
        raw = ctx["report"].setdefault("lease_raw", {})
        raw["kept"] = {"samples": _raw_course(kept_samples), "t_moving": kept_moving, "t_end": t_end,
                       "notices": _raw_events(c.lease_events)}
        # renewed for 1 s, then not: the gateway alone ends it
        to_start()
        p0, t0 = c.status["joint_pos"][axis], time.monotonic()

        def expired():
            c.request("jog_cont", axis=axis, vel=LEASE_SPEED, lease=2)
            t_last = _renew_for(c, 2, LEASE_HOLD_S)
            time.sleep(LEASE_AFTER_S)        # heartbeats go on (the client's own thread)
            return t_last
        t_last, window = _framed(ctx, c, "jog-lease-expired", expired)
        if not window["framed"]:
            rows.append(nc._row("jog-lease-expired", "incomplete", f"the trace window: {window['reason']}"))
        else:
            rows.append(nc.eval_lease_expired("jog-lease-expired", 2, axis, course(t0), first_moving(t0, p0, 1),
                                              t_last, list(c.lease_events), window["events"]))
        raw["expired"] = {"samples": _raw_course(course(t0)), "t_moving": first_moving(t0, p0, 1), "t_last": t_last,
                          "notices": _raw_events(c.lease_events),
                          "trace": [e for e in window.get("events", []) if str(e.get("tag", "")).startswith("jog.")]}
        # the counter: the expiry judge on the RENEWED run (its renewals ended
        # by the gesture's own end, never by a deadline) must not pass
        counter = nc.eval_lease_expired("jog-lease-expired.counter-kept", 1, axis, kept_samples, kept_moving,
                                        t_end, list(c.lease_events), _window_kept.get("events", []))
        rows.append(nc._row("jog-lease-expired.counter-kept", "PASS" if counter["status"] != "PASS" else "FAIL",
                            f"the expiry judge on the renewed jog: {counter['status']} — {counter['detail']}"))
        # the REAL page on this gateway (MT423-04): healthy for 3 s, then its
        # main thread blocked 2.5 s while it holds the jog
        to_start()
        wall0, mono0 = time.time(), time.monotonic()

        def to_mono(wall_s: float) -> float:
            return mono0 + (wall_s - wall0)
        t0 = time.monotonic()

        def page():
            r = subprocess.run(["node", str(HERE / "test_support" / "lease_page_probe.mjs"), str(ctx["tree"]),
                                "http://127.0.0.1:8000/"], capture_output=True, text=True, timeout=180)
            lines = [ln for ln in r.stdout.splitlines() if ln.startswith("{")]
            return json.loads(lines[-1]) if lines else {"marks": {}, "errors": [r.stderr[-600:]]}
        probe, window = _framed(ctx, c, "jog-lease-page", page)
        ctx["report"]["lease_page_probe"] = probe
        page_samples = course(t0)
        events = window["events"] if window["framed"] else []
        raw["page"] = {"samples": _raw_course(page_samples), "wall0": wall0, "mono0": mono0,
                       "trace": [e for e in events if e.get("tag") in ("jog.lease_expired", "browser.longtask")]}
        if not window["framed"]:
            rows.append(nc._row("jog-lease-page-kept", "incomplete", f"the trace window: {window['reason']}"))
            rows.append(nc._row("jog-lease-page-blocked", "incomplete", f"the trace window: {window['reason']}"))
        else:
            rows.append(nc.eval_lease_page_kept("jog-lease-page-kept", probe.get("marks", {}), page_samples, events, to_mono,
                                                probe.get("timer_gaps")))
            rows.append(nc.eval_lease_page_blocked("jog-lease-page-blocked", axis, probe.get("marks", {}), page_samples,
                                                   events, to_mono, probe.get("timer_gaps")))
        if c.error:
            raise RuntimeError(f"the session ended after the lease cases — {c.error}")
        return rows
    return ("jog-lease", step)


# ── SL: the safe move-off from a soft limit (plans v1–v5, Codex R539–R544) ──
#: X's place for the SL cases; the soft-limit states are made by the inihal
#: pins (ini.0.* = joint 0, ini.x.* = axis X) around it — the confined
#: instance's own HAL, restored after each case
SL_X = 10.0
SL_TOL = 1e-5               # TINY_DP at 1000 mm/s² and 1 ms is 1e-6; the sum's noise


def sl_cases():
    """SL through the gateway to the real LinuxCNC (plan v2 §4, v3 §4, v4 §5,
    v5 §5): the held move-off ends at the FIRST target despite the gesture's
    speed updates (LinuxCNC adds an increment to its planner target,
    command.c:875 — a fake without that addition hides it); a narrower joint
    window; a release mid-way and a new try; an Abort; the refusals; a frozen
    servo clock closes; the move-off and the teleop return with an ACTIVE
    external offset (plan v5 §1.6 / R544 (d))."""
    def step(ctx):
        c, rows = ctx["client"], ctx.setdefault("rows", [])
        gate = ctx["servo"].gate
        kept: dict = {}

        def setp(pin, value):
            if pin not in kept:
                kept[pin] = gate("getp", pin).strip()
            gate("setp", pin, f"{value}")

        def restore():
            for pin, v in list(kept.items()):
                gate("setp", pin, v)
            kept.clear()

        def x():
            return _pos(c.status or {}, 0)

        def to_place():
            c.request("mdi", text=f"G53 G0 X{SL_X:g} Y10 Z-10")
            _wait(c, lambda s: s.get("inpos") and s.get("interp_state") == 1 and _near(s, [SL_X, 10.0, -10.0]),
                  30, "the SL place")
            c.request("set_mode", mode=1)

        def state(letter="X"):
            return _wait(c, lambda s: any(e.get("letter") == letter for e in (s.get("limit_state") or [])),
                         10, f"{letter}'s soft-limit state")

        def no_record():
            _wait(c, lambda s: s.get("move_off") is None, 15, "the move-off record's end")

        def ends(events):
            return [e for e in events if e.get("tag") == "sl.move_off_end"]

        def held(lease, axis, vel, hold, updates=(), release_after=None):
            """jog_cont under `lease`, renewed every LEASE_RENEW_S; `updates`:
            the same gesture's speed updates, one per 0.2 s (the gamepad's)."""
            c.request("jog_cont", axis=axis, vel=vel, lease=lease)
            t0 = time.monotonic()
            nxt, ups = t0 + 0.2, list(updates)
            stop_at = t0 + (release_after if release_after is not None else hold)
            while time.monotonic() < stop_at:
                c.send({"cmd": "jog_renew", "ids": [lease]})
                if ups and time.monotonic() >= nxt:
                    c.request("jog_cont", axis=axis, vel=ups.pop(0), lease=lease)
                    nxt += 0.2
                time.sleep(LEASE_RENEW_S)
            c.request("jog_lease_end", lease=lease)

        def row(case, ok, detail, **m):
            rows.append(nc._row(case, "PASS" if ok else "FAIL", detail, **m))

        try:
            # 1. joint + axis MIN past by 0.4: the held move-off, the gamepad's
            #    speed updates absorbed — the FIRST target, one motion write
            to_place()
            setp("ini.0.min_limit", SL_X + 0.4)
            setp("ini.x.min_limit", SL_X + 0.4)
            state()
            # 0. still in teleop motion raises its error anew every cycle: the
            #    choice of Manual clears nothing, so the reason names the way back
            manual = _refused(c, "set_mode", mode=1, reselect=True)
            time.sleep(0.5)
            named = _refused(c, "mdi", text="G4 P0")
            row("sl-error-names-the-way", bool(named and "jog back inside" in named),
                f"Manual once more: {manual or 'taken'!r}; the line's refusal {named!r}")
            target = SL_X + 0.4 + 1.0

            def run1():
                held(11, 0, 2.0, 2.5, updates=(3.0, 1.0, 4.0, 2.0, 5.0))
                no_record()
            _v, win = _framed(ctx, c, "sl-held-updates", run1)
            ev = win.get("events", [])
            writes = [e for e in ev if e.get("tag") == "jog.cmd" and e.get("cmd") == "move_off"]
            absorbed = [e for e in ev if e.get("tag") == "jog.move_off_absorbed"]
            row("sl-held-updates", abs(x() - target) <= SL_TOL and len(writes) == 1
                and [e.get("result") for e in ends(ev)] == ["done"],
                f"X {x()} (target {target}); motion writes {len(writes)}; absorbed {len(absorbed)}; "
                f"ends {[e.get('result') for e in ends(ev)]}", x=x(), target=target, writes=len(writes),
                absorbed=len(absorbed))
            restore()

            # 2. the narrower joint window (R539 form 1): joint [x+0.1; x+0.5],
            #    axis [x+0.2; x+100] → T = x+0.2 + min(1, 0.15) = x+0.35
            to_place()
            setp("ini.0.min_limit", SL_X + 0.1)
            setp("ini.0.max_limit", SL_X + 0.5)
            setp("ini.x.min_limit", SL_X + 0.2)
            setp("ini.x.max_limit", SL_X + 100.0)
            state()

            def run2():
                held(12, 0, 2.0, 1.5)
                no_record()
            _v, win = _framed(ctx, c, "sl-narrow-joint", run2)
            row("sl-narrow-joint", abs(x() - (SL_X + 0.35)) <= SL_TOL,
                f"X {x()} (target {SL_X + 0.35}, inside the joint window)", x=x())
            restore()

            # 3. a release mid-way: stopped (the stop's exact DONE + a witnessed
            #    rest), still past — a new try after the real release finishes
            to_place()
            setp("ini.0.min_limit", SL_X + 0.4)
            setp("ini.x.min_limit", SL_X + 0.4)
            state()

            def run3():
                held(13, 0, 0.5, 3.0, release_after=0.4)
                no_record()
            _v, win = _framed(ctx, c, "sl-release-midway", run3)
            mid = x()
            e3 = ends(win.get("events", []))
            row("sl-release-midway", [e.get("result") for e in e3] == ["stopped"]
                and SL_X < mid < SL_X + 0.4 and bool(e3 and (e3[0].get("evidence") or {}).get("proof")),
                f"X {mid}; ends {[e.get('result') for e in e3]}", x=mid,
                evidence=e3[0].get("evidence") if e3 else None, instance=e3[0].get("instance") if e3 else None)

            def run3b():
                held(14, 0, 2.0, 2.0)
                no_record()
            _v, win = _framed(ctx, c, "sl-new-try", run3b)
            row("sl-new-try", abs(x() - target) <= SL_TOL, f"X {x()} (target {target})", x=x())
            restore()


            # 4. an Abort during a move-off: aborted (its own DONE + a witnessed rest)
            to_place()
            setp("ini.0.min_limit", SL_X + 0.4)
            setp("ini.x.min_limit", SL_X + 0.4)
            state()

            def run4():
                c.request("jog_cont", axis=0, vel=0.5, lease=15)
                for _ in range(4):
                    c.send({"cmd": "jog_renew", "ids": [15]})
                    time.sleep(LEASE_RENEW_S)
                c.request("abort")
                no_record()
            _v, win = _framed(ctx, c, "sl-abort", run4)
            e4 = ends(win.get("events", []))
            res = [e.get("result") for e in e4]
            row("sl-abort", res == ["aborted"] and bool(e4 and (e4[0].get("evidence") or {}).get("proof")),
                f"ends {res}; X {x()}", x=x(), evidence=e4[0].get("evidence") if e4 else None,
                instance=e4[0].get("instance") if e4 else None)

            # 5. the refusals (state still standing): toward, another axis,
            #    a script's lease-less jog_cont — nothing written
            state()
            toward = _refused(c, "jog_cont", axis=0, vel=-2.0, lease=16)
            other = _refused(c, "jog_cont", axis=1, vel=2.0, lease=17)
            leaseless = _refused(c, "jog_cont", axis=0, vel=2.0)
            row("sl-refusals", bool(toward and "jog X+" in toward) and bool(other and "Move X off" in other)
                and bool(leaseless and "held jog" in leaseless),
                f"toward {toward!r}; other {other!r}; lease-less {leaseless!r}")

            # 6. the servo clock FROZEN (its function out of the thread): closed
            gate("delf", "webui-servo-clock", "servo-thread")
            try:
                time.sleep(0.3)
                frozen = _refused(c, "jog_cont", axis=0, vel=2.0, lease=18)
            finally:
                gate("addf", "webui-servo-clock", "servo-thread")
            row("sl-frozen-clock", bool(frozen and ("Servo clock" in frozen or "servo clock" in frozen)),
                f"refusal {frozen!r}")
            restore()

            # 6b. a STEP move-off off a MAX limit: a one-shot — the distance
            #     carries the direction (negative here), the record ends by its
            #     proof alone, without a release packet
            to_place()
            setp("ini.0.max_limit", SL_X - 0.4)
            setp("ini.x.max_limit", SL_X - 0.4)
            state()

            def run6b():
                c.request("jog_incr", axis=0, vel=2.0, distance=-1.0)
                # first the record (or the motion) — a status from before the
                # write shows no record either (the third native run read it)
                _wait(c, lambda s: s.get("move_off") is not None or abs((_pos(s, 0) or SL_X) - SL_X) > 0.05,
                      5, "the step's record")
                no_record()
                _wait(c, lambda s: s.get("inpos") and _vel(s) is not None and _vel(s) <= nc.STANDSTILL,
                      10, "the step's standstill")
            _v, win = _framed(ctx, c, "sl-step-max", run6b)
            res = [e.get("result") for e in ends(win.get("events", []))]
            row("sl-step-max", res == ["done"] and abs(x() - (SL_X - 1.0)) <= SL_TOL,
                f"ends {res}; X {x()} (target {SL_X - 1.0})", x=x())
            restore()

            # 6c. a slow stop: joint 0's acceleration lowered to 0.5 mm/s²,
            #     released after 1 s → about 1 s of braking. STAT's DONE needs
            #     motion DONE — every joint in position (emctaskmain.cc:3551–
            #     3560; taskintf.cc:980–984, 1610–1613, 2073–2090) — so the
            #     stop's exact DONE comes only at the rest: the latch's 0.5 s
            #     bound passes mid-brake (sl.latch_timeout), the record stays
            #     published while the joint brakes and ends "stopped" by a
            #     proof at rest equal to the final position. NOT a native
            #     MT-I73 guard (Codex R545): a MOVING BASE after an exact DONE
            #     needs a stale STAT motion part or foreign motion — the unit
            #     guard and Codex's probe cover it. Lease 20: the ids rise
            #     (one below an id already used is an expired gesture)
            to_place()
            setp("ini.0.min_limit", SL_X + 0.4)
            setp("ini.x.min_limit", SL_X + 0.4)
            setp("ini.0.max_acceleration", 0.5)
            state()
            seen: dict = {"braking_with_record": False, "first_free_inpos": None}

            def run6c():
                held(20, 0, 1.0, 3.0, release_after=1.0)
                # released: the frames until the record's end — the joint
                # still moving (out of position, or its position changing)
                # while the record is published
                t_end, last = time.monotonic() + 15, None
                while time.monotonic() < t_end:
                    s = c.status or {}
                    if s.get("move_off") is None:
                        seen["first_free_inpos"] = s.get("inpos") is True
                        break
                    p = _pos(s, 0)
                    if s.get("inpos") is False or (last is not None and p is not None and p != last):
                        seen["braking_with_record"] = True
                    last = p
                    time.sleep(0.01)
                no_record()
            _v, win = _framed(ctx, c, "sl-slow-stop", run6c)
            ev6c = win.get("events", [])
            e6c = ends(ev6c)
            latch = [e for e in ev6c if e.get("tag") == "sl.latch_timeout"]
            evd = (e6c[0].get("evidence") or {}) if e6c else {}
            base, proof = evd.get("base") or {}, evd.get("proof") or {}
            x6c = x()
            row("sl-slow-stop", [e.get("result") for e in e6c] == ["stopped"] and bool(base) and bool(proof)
                and base.get("r0", 0) > evd.get("t0", float("inf")) and proof.get("vel") == 0.0
                and proof.get("inpos") is True and x6c is not None and abs(proof.get("pos", 1e9) - x6c) <= 1e-6
                and seen["braking_with_record"] and seen["first_free_inpos"] is True and len(latch) >= 1,
                f"ends {[e.get('result') for e in e6c]}; braking under the record {seen['braking_with_record']}; "
                f"first frame without it in position {seen['first_free_inpos']}; latch timeouts {len(latch)}; "
                f"PROOF pos {proof.get('pos')} vel {proof.get('vel')} inpos {proof.get('inpos')}; X {x6c}",
                x=x6c, evidence=evd, seen=seen, latch_timeouts=len(latch),
                instance=e6c[0].get("instance") if e6c else None)
            restore()

            # 7. an ACTIVE external offset on Z: the move-off in FREE keeps the
            #    offset frozen; the teleop return does not jump (v5 §1.6, R544 (d))
            to_place()
            for pin in ("axis.z.eoffset-counts", "axis.z.eoffset-enable", "axis.z.eoffset-scale"):
                gate("unlinkp", pin)
            gate("setp", "axis.z.eoffset-scale", "0.001")
            gate("setp", "axis.z.eoffset-enable", "1")
            gate("setp", "axis.z.eoffset-counts", "3000")
            _wait(c, lambda s: abs((_pos(s, 2) or 0) - (-7.0)) < 1e-3, 15, "the offset applied (Z -10 + 3)")
            setp("ini.2.max_limit", -7.4)
            setp("ini.z.max_limit", -7.4)
            state("Z")

            def run7():
                held(21, 2, -2.0, 2.0)
                no_record()
            _v, win = _framed(ctx, c, "sl-eoffset", run7)
            z_after = _pos(c.status or {}, 2)
            restore()

            before = _pos(c.status or {}, 2)
            # the next ordinary jog returns to teleop (a 0.1 step down): its
            # END is the moved position at rest — never the rest before it
            # started (the first native run read that old rest)
            c.request("jog_incr", axis=2, vel=1.0, distance=-0.1)   # the distance carries the direction
            try:
                _wait(c, lambda s: _pos(s, 2) is not None and abs(_pos(s, 2) - before) > 0.05 and s.get("inpos")
                      and (_vel(s) is not None and _vel(s) <= nc.STANDSTILL), 10, "the step's end")
            except Exception as e:  # noqa: BLE001 — the row says it
                rows.append(nc._row("sl-eoffset.step", "FAIL", f"the step after the return never ended: {e}"))
            after = _pos(c.status or {}, 2)
            teleop = (c.status or {}).get("motion_mode") == 3
            res = [e.get("result") for e in ends(win.get("events", []))]
            row("sl-eoffset", res == ["done"] and z_after is not None and abs(z_after - (-8.4)) <= SL_TOL
                and before is not None and after is not None and abs((after - before) - (-0.1)) <= 1e-3 and teleop,
                f"ends {res}; Z after the move-off {z_after} (target -8.4); teleop return: {before} → {after} "
                f"(teleop {teleop})", z=z_after, before=before, after=after, teleop=teleop)
            gate("setp", "axis.z.eoffset-counts", "0")

            # 8. M6 (machine day 2026-12-05): the move-off CREEPS — at most
            #    2 mm/s whatever the slider says. Held at 10 mm/s and released
            #    after 0.3 s, it moved at most ~0.6 mm (the slider's speed
            #    would have finished the 1.4 mm step); its record ends
            #    stopped with its proof, the state stands
            to_place()
            setp("ini.0.min_limit", SL_X + 0.4)
            setp("ini.x.min_limit", SL_X + 0.4)
            state()
            x0 = x()

            def run3c():
                held(25, 0, 10.0, 3.0, release_after=0.3)   # lease 25: the ids rise (21 before, 31 after)
                no_record()
            _v, win = _framed(ctx, c, "sl-creep", run3c)
            moved = x() - x0
            e3c = ends(win.get("events", []))
            row("sl-creep", 0.0 < moved <= 0.3 * 2.0 + 0.15 and [e.get("result") for e in e3c] == ["stopped"]
                and bool(e3c and (e3c[0].get("evidence") or {}).get("proof")),
                f"moved {moved:.3f} mm in 0.3 s at slider 10; ends {[e.get('result') for e in e3c]}", moved=moved,
                evidence=e3c[0].get("evidence") if e3c else None)
            restore()
        finally:
            try:
                restore()
            except Exception:  # noqa: BLE001 — the instance ends after the run
                pass
        return rows
    return ("sl", step)


#: the three servo-clock lines of lcnc_webui.hal (plan SL v5 §1.3) — a
#: machine updated WITHOUT them is the sl-noclock copy
SERVO_CLOCK_LINES = ("loadrt integ names=webui-servo-clock", "setp webui-servo-clock.in 1",
                     "addf webui-servo-clock servo-thread")


def strip_servo_clock():
    """The sl-noclock copy (lcnc-suite-e7 for Codex R549): the copy's
    lcnc_webui.hal WITHOUT the three servo-clock lines — the component does
    not exist (not a delf: sl-frozen-clock keeps the component). Exactly
    those three lines go, each found once; anything else refuses the run."""
    def step(ctx):
        hal = ctx["config"] / "hallib/lcnc_webui.hal"
        lines = hal.read_text().splitlines(keepends=True)
        hits = [i for i, ln in enumerate(lines) if ln.strip() in SERVO_CLOCK_LINES]
        found = sorted(lines[i].strip() for i in hits)
        if found != sorted(SERVO_CLOCK_LINES):
            raise Refused(f"the copy's lcnc_webui.hal does not carry the three servo-clock lines once each: {found}")
        hal.write_text("".join(ln for i, ln in enumerate(lines) if i not in hits))
        left = [ln.strip() for ln in hal.read_text().splitlines()
                if "webui-servo-clock" in ln and not ln.lstrip().startswith("#")]
        if left:
            raise Refused(f"servo-clock lines left in the copy: {left}")
        ctx["report"]["servo_clock_stripped"] = {"file": str(hal), "removed": found}
        return []
    return ("strip-clock", step)


def sl_noclock_cases():
    """sl-noclock (lcnc-suite-e7 for Codex R549): the operator's machine after
    an update WITHOUT the three servo-clock lines.
    (a) the gateway ready (start), the reader fresh, no safety-chain banner
        past its 15 s grace, the missing clock logged ONCE by the reader (then
        its 30 s reminder — never per tick; LinuxCNC sends the components'
        output to its print file, read through the launcher's fd 1);
    (b) no limit state: the ordinary jog runs — a step and a held jog — in teleop;
    (c) a limit state: every start's refusal named — the away jog (held and
        step) says NO_CLOCK ("see HAL setup"), never WITNESS_STALE ("wait for
        the HAL reader": the clock never comes) — and nothing is written:
        no motion, no record, motion stays in teleop."""
    def step(ctx):
        c, rows = ctx["client"], ctx.setdefault("rows", [])
        gate = ctx["servo"].gate
        unit = ctx["state"].get("test_unit")
        kept: dict = {}

        def setp(pin, value):
            if pin not in kept:
                kept[pin] = gate("getp", pin).strip()
            gate("setp", pin, f"{value}")

        def restore():
            for pin, v in list(kept.items()):
                gate("setp", pin, v)
            kept.clear()

        def row(case, ok, detail, **m):
            rows.append(nc._row(case, "PASS" if ok else "FAIL", detail, **m))

        def unit_show(prop):
            return subprocess.run(["systemctl", "--user", "show", unit, "-p", prop, "--value"],
                                  capture_output=True, text=True).stdout.strip()

        def x():
            return _pos(c.status or {}, 0)

        def to_place():
            c.request("mdi", text=f"G53 G0 X{SL_X:g} Y10 Z-10")
            _wait(c, lambda s: s.get("inpos") and s.get("interp_state") == 1 and _near(s, [SL_X, 10.0, -10.0]),
                  30, "the SL place")
            c.request("set_mode", mode=1)

        def standing():
            _wait(c, lambda s: s.get("inpos") and _vel(s) is not None and _vel(s) <= nc.STANDSTILL,
                  10, "standstill")
        try:
            # (a) ready, fresh, no banner, logged once — observed past the
            #     safety chain's 15 s grace from the unit's own start
            start_us = unit_show("ActiveEnterTimestampMonotonic")
            t_unit = int(start_us) / 1e6 if start_us.isdigit() and int(start_us) > 0 else None
            i0 = len(c.envelope_history)
            t_end = max(time.monotonic() + 3.0, (t_unit or 0.0) + 25.0)
            while time.monotonic() < t_end:
                time.sleep(0.2)
            env = c.envelope_history[i0:]
            stale = sum(1 for e in env if e[1])
            banners = sorted({str(e[2]) for e in env if e[2]})
            pid = unit_show("MainPID")
            try:
                printed = Path(f"/proc/{pid}/fd/1").read_text(errors="replace").splitlines()
            except OSError as e:
                printed, why = None, f"{type(e).__name__}: {e}"
            first = [ln for ln in (printed or []) if ln.startswith("[READER] read servo read (webui-servo-clock.out")]
            reminders = [ln for ln in (printed or []) if "still missing" in ln and "webui-servo-clock.out" in ln]
            up = time.monotonic() - t_unit if t_unit else None
            row("sl-noclock-ready", len(env) >= 10 and stale == 0 and not banners and printed is not None
                and len(first) == 1 and up is not None and len(reminders) <= up / 30.0 + 1
                and c.status.get("limit_state") == [],
                f"frames {len(env)} (to {round(up or -1)} s after the start); stale {stale}; banners {banners}; "
                f"the reader logged the clock {len(first)}× + {len(reminders)} reminder(s); "
                f"limit_state {c.status.get('limit_state')!r}" + ("" if printed is not None else f"; print file: {why}"),
                frames=len(env), stale=stale, banners=banners, first=first, reminders=len(reminders), uptime_s=up)

            # (b) no limit state: the ordinary jog runs, in teleop
            to_place()
            before = x()
            c.request("jog_incr", axis=0, vel=2.0, distance=1.0)
            _wait(c, lambda s: _pos(s, 0) is not None and before is not None and abs(_pos(s, 0) - (before + 1.0)) <= 1e-3
                  and s.get("inpos") and _vel(s) is not None and _vel(s) <= nc.STANDSTILL, 10, "the ordinary step")
            after_step = x()
            c.request("jog_cont", axis=0, vel=2.0, lease=31)
            for _ in range(3):
                c.send({"cmd": "jog_renew", "ids": [31]})
                time.sleep(LEASE_RENEW_S)
            c.request("jog_lease_end", lease=31)
            standing()
            after_hold = x()
            teleop = (c.status or {}).get("motion_mode") == 3
            row("sl-noclock-ordinary-jog", before is not None and after_step is not None and after_hold is not None
                and abs(after_step - (before + 1.0)) <= 1e-3 and after_hold > after_step + 0.05 and teleop
                and c.status.get("move_off") is None,
                f"step {before} → {after_step}; held → {after_hold}; teleop {teleop}",
                before=before, after_step=after_step, after_hold=after_hold, teleop=teleop)

            # (c) a limit state: each start's refusal, nothing written
            to_place()
            setp("ini.0.min_limit", SL_X + 0.4)
            setp("ini.x.min_limit", SL_X + 0.4)
            _wait(c, lambda s: any(e.get("letter") == "X" for e in (s.get("limit_state") or [])), 10, "X's state")
            x0 = x()
            replies = {
                "held away": _refused(c, "jog_cont", axis=0, vel=2.0, lease=32),
                "step away": _refused(c, "jog_incr", axis=0, vel=2.0, distance=1.0),
                "toward": _refused(c, "jog_cont", axis=0, vel=-2.0, lease=33),
                "other axis": _refused(c, "jog_cont", axis=1, vel=2.0, lease=34),
                "lease-less": _refused(c, "jog_cont", axis=0, vel=2.0),
            }
            time.sleep(0.5)                    # anything written would move X by now
            want = {"held away": "Move-off needs the servo clock — see HAL setup",
                    "step away": "Move-off needs the servo clock — see HAL setup",
                    "toward": "X past its min limit — jog X+ to move off",
                    "other axis": "Move X off its limit first",
                    "lease-less": "Move-off needs a held jog from the page"}
            got_ok = all(replies[k] is not None and replies[k].endswith(want[k]) for k in want)
            stale_advice = [k for k, v in replies.items() if v and "wait for the HAL reader" in v]
            teleop = (c.status or {}).get("motion_mode") == 3
            row("sl-noclock-refusals", got_ok and not stale_advice and x0 is not None and x() == x0
                and c.status.get("move_off") is None and teleop,
                f"{replies}; X {x0} → {x()}; move_off {c.status.get('move_off')!r}; teleop {teleop}",
                replies=replies, x_before=x0, x_after=x(), teleop=teleop)
        finally:
            try:
                restore()
            except Exception:  # noqa: BLE001 — the instance ends after the run
                pass
        return rows
    return ("sl-noclock", step)


def estop_reset_cases():
    """P4-1 on the real task (MT418-05, Codex R433/R434): E-Stop, then E-Stop
    Reset — ESTOP_RESET_CLOSED_N times with the chain closed (each must be
    confirmed), ESTOP_RESET_OPEN_N times with the chain held OPEN at its head
    (ESTOP_CHAIN_PIN unlinked and set FALSE — a hardware E-Stop held; each
    must be NOT confirmed), then once with the chain back on its signal
    (confirmed). The settle window is judged against the measured transition
    (the gateway's `estop.reset_outcome` records of each framed section)."""
    def step(ctx):
        from test_support import servo as sv
        from test_support.live_session import Refused as SessionRefused
        c, rows, gate = ctx["client"], ctx.setdefault("rows", []), ctx["servo"].gate

        def to_estop():
            c.request("estop")
            _wait(c, lambda s: s.get("is_estop") is True, 10, "E-Stop")

        def reset():
            try:
                c.request("estop_reset")
                return "confirmed"
            except SessionRefused as e:
                return str(e)
        closed, opened = [], []

        def closed_runs():
            for _ in range(ESTOP_RESET_CLOSED_N):
                to_estop()
                closed.append(reset())
                if closed[-1] == "confirmed":
                    _wait(c, lambda s: s.get("is_estop") is False, 10, "out of E-Stop")
        _v, w_closed = _framed(ctx, c, "estop-reset-closed", closed_runs)
        signal = sv.signal_of(gate("show", "pin", ESTOP_CHAIN_PIN), ESTOP_CHAIN_PIN)
        if not signal:
            raise Refused(f"{ESTOP_CHAIN_PIN} is on no signal — not the chain this case opens")
        ctx["report"]["estop_chain"] = {"pin": ESTOP_CHAIN_PIN, "signal": signal}
        gate("unlinkp", ESTOP_CHAIN_PIN)
        try:
            gate("setp", ESTOP_CHAIN_PIN, 0)

            def open_runs():
                for _ in range(ESTOP_RESET_OPEN_N):
                    to_estop()
                    opened.append(reset())
                    time.sleep(ESTOP_RESET_HOLD_S)
                    if c.status.get("is_estop") is not True:
                        opened[-1] = f"left E-Stop with the chain open: {opened[-1]}"
            _v, w_open = _framed(ctx, c, "estop-reset-open", open_runs)
        finally:
            gate("net", signal, ESTOP_CHAIN_PIN)     # back on its signal on every way out
        to_estop()
        after = reset()
        if after == "confirmed":
            _wait(c, lambda s: s.get("is_estop") is False, 10, "out of E-Stop")
        settle = next((e.get("settle_s") for e in w_closed.get("events", [])
                       if e.get("tag") == "estop.reset_outcome"), None)
        if not (w_closed["framed"] and w_open["framed"]):
            rows.append(nc._row("estop-reset", "incomplete",
                                f"the trace window: {w_closed.get('reason') or w_open.get('reason')}"))
        else:
            rows.append(nc.eval_estop_reset("estop-reset", closed, opened, after, w_closed["events"],
                                            w_open["events"], settle if isinstance(settle, (int, float)) else 0.0))
        ctx["report"]["estop_reset_raw"] = {
            "closed": [e for e in w_closed.get("events", []) if e.get("tag") == "estop.reset_outcome"],
            "open": [e for e in w_open.get("events", []) if e.get("tag") == "estop.reset_outcome"]}
        c.request("machine_on")
        _wait(c, lambda s: s.get("is_enabled") is True, 10, "machine on")
        return rows
    return ("estop-reset", step)


def error_line_cases():
    """P4-7 on the real task: each program fails to parse on the missing
    tool; the preview's line is the program's own line 8 or none — never
    another (the worker's proven line, gcode_parse_worker.proven_error_line).
    Which one it is for each form is the measurement (Codex R433: the native
    case decides)."""
    def step(ctx):
        c, rows = ctx["client"], ctx.setdefault("rows", [])
        if any(t.get("T") == ERROR_LINE_TOOL for t in c.request("get_tool_table")["tools"]):
            raise Refused(f"T{ERROR_LINE_TOOL} is in the run's table — not a missing tool")
        head = "G21 G90\nG0 X0\nG0 Y0\nG0 Z0\nG1 X1 F100\nG1 X2\nG1 X3\n"
        for case, word in ERROR_LINE_PROGRAMS:
            text = head + word.format(t=ERROR_LINE_TOOL) + "\nG1 X4\nM2\n"
            _v, window = _framed(ctx, c, case, lambda: _load_program(ctx, c, f"{case}.ngc", text))
            rows.append(nc.eval_error_line(case, window, ERROR_LINE_AT, ERROR_LINE_TOOL))
        _when_free(c, "unload_file")
        return rows
    return ("error-line", step)


# ── P5: the probe calibration's candidate ────────────────────────────────
def _probe_state(c, pred, timeout, what) -> dict:
    """The calibration state as received, once `pred` holds of it."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        st = c.probe_state
        if st and pred(st):
            return st
        time.sleep(0.05)
    raise Refused(f"{what}: not within {timeout} s — the state is {c.probe_state}")


def _settled(s) -> bool:
    """The gateway's own write of #3032 is over (its frames show it pending
    before its reply comes)."""
    return (((s.get("probe_calibration") or {}).get("machine") or {}).get("outcome")) != "write_pending"


def _tool_d(c, tool):
    row = next((t for t in c.request("get_tool_table")["tools"] if t.get("T") == tool), None)
    d = None if row is None else row.get("D")
    if not nc._finite(d) or d <= 0:
        raise Refused(f"T{tool} has no diameter in the table: {d}")
    return float(d)


def calibration_cases():
    """P5 on the real task: without a record a job that reads #3032 is
    refused; Reset sets 0; a calibration of the workpiece offers its
    candidate and moves neither the record nor a planted #3032; Apply stores
    it and writes it (read back from the interpreter and the parameter
    file); the routine as upstream has it measures the same; an error and an
    abort in the measurement offer nothing and change nothing — and the next
    calibration still starts; a program unit the form is not in refuses
    before any write. Every request under its admission."""
    def step(ctx):
        with _admitted_sends(ctx["client"]):
            return _calibration_steps(ctx)
    return ("calibration", step)


def _calibration_steps(ctx):
    c, rows = ctx["client"], ctx.setdefault("rows", [])
    _set_tool_length(c, PROBE_TOOL, PROBE_L0)
    for line in ("G21", "G90", "G94", "G54", "G92.1", "G10 L2 P1 X0 Y0 Z0 R0"):
        _short(c, line)
    _probe_tool(c)
    diameter = _tool_d(c, PROBE_TOOL)
    expected = diameter / 2
    names = {str(k): v for k, v in CAL_VARS.items()}
    boss = {k: v for k, v in names.items() if k not in ("3036",)}
    first = _vars(c, sorted(CAL_VARS) + [3032])
    ctx["report"]["calibration"] = {"diameter": diameter, "expected": expected, "first": {str(k): v for k, v in first.items()}}
    top = nc.SURFACE["c"]                      # the body's height at its centre (dx = dy = 0)

    def over(mm):
        _to(c, nc.SURFACE["cx"], nc.SURFACE["cy"], top + PROBE_L0 + mm)
        _short(c, f"G43 H{PROBE_TOOL}")
        _override_free(c)

    def start(case, over_mm, wait=True):
        """(reply, the routine's end) of one calibration from `over_mm`."""
        over(over_mm)
        if not wait:
            return _when_free(c, "probe_run", routine=CAL_ROUTINE, vars=names), None
        r = _probe_job(c, case, "probe_run", {"routine": CAL_ROUTINE, "vars": names}, deadline=CAL_DEADLINE)
        return r["reply"], r

    def offset():
        return _vars(c, [3032])[3032]

    def file_offset():
        text = (ctx["config"] / "xyz3" / "sim.var").read_text()
        row = next((line.split() for line in text.splitlines() if line.startswith("3032")), None)
        return float(row[1]) if row else None
    failure = None
    try:
        # no record yet (a fresh copy): a job that reads #3032 is refused by name
        over(CAL_OVER)
        rows.append(nc.eval_refusal_reply("cal-none", _refused(c, "probe_run", routine="probe_rect_boss", vars=boss),
                                          "No calibration offset — calibrate or Reset"))
        reply = _when_free(c, "cal_reset")
        st = _probe_state(c, lambda s: (s.get("probe_calibration") or {}).get("value") == 0 and _settled(s), 8, "cal-reset")
        rows.append(nc.combine("cal-reset", {
            "reply": nc.eval_cal_number("reply", 0.0 if reply.get("ok") else None, 0.0, "the reply"),
            "machine": nc._row("machine", "PASS" if st["probe_calibration"]["machine"]["outcome"] == "taken" else "FAIL",
                               str(st["probe_calibration"]["machine"])),
            "interpreter": nc.eval_cal_number("interpreter", offset(), 0.0, "#3032")}))
        # a foreign value in the interpreter: the run must leave it alone
        _short(c, f"#3032={CAL_PLANT:.6f}")
        _probe_state(c, lambda s: ((s.get("probe_booking") or {}).get("keys") or {}).get("3032", {}).get("outcome") == "unknown",
                     5, "the plant's booking")
        (reply, r), frame = _framed(ctx, c, "cal-candidate", lambda: start("cal-candidate", CAL_OVER))
        if r["error"]:
            rows += [nc.eval_wait_failed("cal-candidate", r["error"]), r["start"]]
            raise Refused(f"cal-candidate: {r['error']}")
        st = _probe_state(c, lambda s: (s.get("cal_candidate") or {}).get("run") == reply["run"], 10, "the candidate")
        # (the trace window closed at the routine's end: the run's end is the
        # poller's, so its records are read from a second mark after it)
        _v, frame2 = _framed(ctx, c, "cal-candidate.end", lambda: time.sleep(0.5))
        events = frame.get("events", []) + frame2.get("events", [])
        if not any(e.get("tag") == "cal.run_ended" for e in events):
            events += [e for e in _trace_events(ctx, lambda e: e.get("tag") == "cal.run_ended" and e.get("run") == reply["run"])]
        hit = nc.eval_cal_candidate("candidate", st, reply["run"], expected, 0.0, CAL_PLANT, events)
        rows.append(nc.combine("cal-candidate", {
            "candidate": hit, "interpreter": nc.eval_cal_number("interpreter", offset(), CAL_PLANT, "#3032"),
            "errors": nc._row("errors", "PASS" if not r["errors"] else "FAIL", str(r["errors"]))}))
        rows.append(nc.counter("cal-candidate.counter-0.02",
                               nc.eval_cal_candidate("candidate", st, reply["run"], expected + 0.02, 0.0, CAL_PLANT, events), hit))
        value = round(float(st["cal_candidate"]["value"]), 6)
        reply = _when_free(c, "cal_apply", run=st["cal_candidate"]["run"], value=value)
        st = _probe_state(c, lambda s: (s.get("cal_candidate") or {}).get("state") == "applied" and _settled(s), 8, "cal-apply")
        rows.append(nc.combine("cal-apply", {
            "applied": nc.eval_cal_applied("applied", reply, st, value),
            "interpreter": nc.eval_cal_number("interpreter", offset(), value, "#3032"),
            "file": nc.eval_cal_number("file", file_offset(), value, "the parameter file's 3032")}))
        # the routine as upstream has it, at the same place under #3032 = 0
        _old_routine(ctx, CAL_OLD_NAME)
        _plant(c, {**{k: float(v) for k, v in CAL_VARS.items()}, 3032: 0.0})
        over(CAL_OVER)
        r = _probe_job(c, "cal-old-routine", "mdi", {"text": f"o<{CAL_OLD_NAME}> call"}, deadline=CAL_DEADLINE)
        if r["error"]:
            rows += [nc.eval_wait_failed("cal-old-routine", r["error"]), r["start"]]
            raise Refused(f"cal-old-routine: {r['error']}")
        booked = ((c.probe_state.get("probe_booking") or {}).get("keys") or {}).get("3032")
        rows.append(nc.eval_cal_old("cal-old-routine", offset(), value, r["errors"], booked))
        # an error in the measurement: no contact in reach — nothing offered, nothing changed
        _plant(c, {3032: CAL_PLANT})
        reply, r = start("cal-error", CAL_MISS)
        st = _probe_state(c, lambda s: (s.get("cal_candidate") or {}).get("run") == reply["run"], 10, "cal-error")
        rows.append(nc.combine("cal-error", {
            "state": nc.eval_cal_not_offered("state", st, reply["run"], "the run ended with an error"),
            "record": nc.eval_cal_number("record", (st.get("probe_calibration") or {}).get("value"), value, "the record"),
            "interpreter": nc.eval_cal_number("interpreter", offset(), CAL_PLANT, "#3032")}))
        _override_free(c)
        # …and the next calibration starts (the error left standing is no dead
        # end); aborted in the measurement: nothing offered, nothing changed
        reply, _r = start("cal-abort", CAL_OVER, wait=False)
        _wait(c, lambda s: s.get("interp_state") != 1, 10, "the calibration running")
        time.sleep(4.0)
        c.request("abort")
        st = _probe_state(c, lambda s: (s.get("cal_candidate") or {}).get("run") == reply["run"], 10, "cal-abort")
        if not _standstill(c, STAND_S):
            raise Refused("cal-abort: no standstill after the abort")
        rows.append(nc.combine("cal-abort", {
            "state": nc.eval_cal_not_offered("state", st, reply["run"], "the run was aborted"),
            "record": nc.eval_cal_number("record", (st.get("probe_calibration") or {}).get("value"), value, "the record"),
            "interpreter": nc.eval_cal_number("interpreter", offset(), CAL_PLANT, "#3032")}))
        _override_free(c)
        # the program unit the form is not in: refused before any write
        _short(c, "G20")
        try:
            err, frame = _framed(ctx, c, "cal-units", lambda: _refused(c, "probe_run", routine=CAL_ROUTINE, vars=names))
        finally:
            _short(c, "G21")
        rows.append(nc.combine("cal-units", {
            "reply": nc.eval_refusal_reply("reply", err, "Probing values are in mm — the interpreter is in inch (G20): "
                                                         "switch to G21"),
            "window": nc.eval_no_job_window("window", frame)}))
    except Exception as e:  # noqa: BLE001 — the restore first, then the step ends with its rows
        failure = e
    f = _finish(c, [("units", lambda: _short(c, "G21")), ("override", lambda: _override_free(c)),
                    # straight up first: an abort may leave the tip beside the body, below its top
                    ("up", lambda: _to(c, *c.status["joint_pos"][:2], JOG_START[2])),
                    ("values", lambda: _plant(c, first))])
    rows.append({"case": "cal-restore", "status": "FAIL" if f["stopped"] or f["errors"] else "PASS",
                 "detail": str(f["stopped"] or f["errors"] or f"done {f['done']}")})
    if failure is not None:
        raise StepFailed(rows, f"{type(failure).__name__}: {failure}") from failure
    return rows


#: package 5b: G54 before each procedure — a job that sets the work zero must
#: leave none of it, one that only measures all of it
PROC_G54 = {"X": 3.0, "Y": -4.0, "Z": 2.0, "R": 3.0}
_S = nc.SURFACE
_EDGE = {"X": _S["cx"] - _S["half"], "Y": _S["cy"] - _S["half"]}
#: case, the panel's job, the start over the workpiece (G53 X, Y), what G54
#: holds after it (Z from the height at the start; None: as planted). The
#: angle case starts at X 540: its X zero IS the start, whatever G54 held
#: (upstream's routine set the work coordinate there).
PROC_CASES = (
    ("proc-corner", "corner", (_EDGE["X"] + 5, _EDGE["Y"] + 5), {**_EDGE, "R": 0.0}),
    ("proc-angle", "angle", (540.0, _EDGE["Y"] + 5), {"X": 540.0, "Y": _EDGE["Y"], "R": 0.0}),
    ("proc-angle-measure", "angle_measure", (540.0, _EDGE["Y"] + 5), None),
    # Set Rotation off: the zero is new, the rotation stays (upstream cleared it)
    ("proc-angle-keep", "angle_keep", (540.0, _EDGE["Y"] + 5), {"X": 540.0, "Y": _EDGE["Y"], "R": PROC_G54["R"]}),
    ("proc-rect-boss", "rect_boss", (_S["cx"], _S["cy"]), {"X": _S["cx"], "Y": _S["cy"], "R": 0.0}),
    ("proc-ridge-x", "ridge_x", (_S["cx"], _S["cy"]), {"X": _S["cx"], "Y": PROC_G54["Y"], "R": 0.0}),
    ("proc-calibrate", "calibrate", (_S["cx"], _S["cy"]), None),
)


def procedure_cases():
    """Package 5b on the real task: one probe of every procedure the sim's
    workpiece has a feature for — it is a solid block, so none of Inside, no
    pocket and no valley — each through `probe_run` with the panel's own job,
    every one from ONE stored panel with Auto Zero and Set Rotation on. A
    probe sets G54 where the block is; the measuring angle probe and the
    calibration leave G54 as it was (the calibration cancels G92, as every
    routine does); the same calibration routine at #3030 = 0 sets G54 — the
    proof can fail. Runs after `calibration`: it needs the active offset."""
    def step(ctx):
        with _admitted_sends(ctx["client"]):
            return _procedure_steps(ctx)
    return ("procedures", step)


def _procedure_steps(ctx):
    c, rows = ctx["client"], ctx.setdefault("rows", [])
    jobs = panel_jobs()
    for line in ("G21", "G90", "G94", "G54", "G92.1", "G10 L2 P1 X0 Y0 Z0 R0"):
        _short(c, line)
    _probe_tool(c)
    offset = (c.probe_state.get("probe_calibration") or {}).get("value")
    numbers = sorted({int(n) for _c, key, _s, _w in PROC_CASES for n in jobs[key]["job"]["vars"]} | {3032})
    first = _vars(c, numbers)
    ctx["report"]["procedures"] = {"offset": offset, "first": {str(k): v for k, v in first.items()}}

    def prepare(xy, rotation, g92=False):
        # the rotation off for the way there; G54 planted at the start, then
        # G92 for the calibration (its G92.1 is said in the help)
        _short(c, "G10 L2 P1 X0 Y0 Z0 R0")
        _to(c, *xy, nc.surface_z(*xy) + PROBE_L0 + CAL_OVER)
        _short(c, f"G43 H{PROBE_TOOL}")
        _override_free(c)
        _short(c, "G10 L2 P1 " + " ".join(f"{a}{v:g}" for a, v in {**PROC_G54, "R": rotation}.items()))
        if g92:
            _short(c, "G92 X1 Y2 Z3")
        _plant(c, {3032: CAL_PLANT})        # a foreign offset: the job brings the active one

    def after(case, r):
        if r["error"]:
            rows.extend([nc.eval_wait_failed(case, r["error"]), r["start"]])
            raise Refused(f"{case}: {r['error']}")
        return _vars(c, sorted(nc.G54_ROW) + [5210])
    failure = None
    try:
        if not nc._finite(offset) or offset <= 0:
            raise Refused(f"no active calibration offset: {offset}")
        for case, key, xy, zero in PROC_CASES:
            job, cal = jobs[key]["job"], key == "calibrate"
            # a turned G54 would turn the probing moves: only the angle
            # routines clear it themselves
            rotation = PROC_G54["R"] if key.startswith("angle") else 0.0
            prepare(xy, rotation, g92=cal)
            planted = _vars(c, [5210])[5210]
            r, frame = _framed(ctx, c, case, lambda: _probe_job(
                c, case, "probe_run", {"routine": job["routine"], "vars": dict(job["vars"])}, deadline=CAL_DEADLINE))
            read = after(case, r)
            values = {int(k): float(v) for k, v in job["vars"].items()}
            line = _job_line(job)
            if cal:
                line += f" [{r['reply'].get('run')}]"
            else:
                values[3032] = float(offset)
            want = ({**PROC_G54, "R": rotation} if zero is None else {**zero, "Z": nc.surface_z(*xy)})
            parts = {"reply": nc.eval_job_reply("reply", r["reply"], line),
                     "window": nc.eval_job_window("window", frame, "probe_run", line, values),
                     "g54": nc.eval_g54("g54", read, want),
                     "errors": nc._row("errors", "PASS" if not r["errors"] else "FAIL", str(r["errors"]))}
            if cal:
                ok = (planted, read[5210]) == (1.0, 0.0)
                parts["g92"] = nc._row("g92", "PASS" if ok else "FAIL", f"#5210 {planted} before, {read[5210]} after — "
                                       "the routine cancels G92")
            rows.append(nc.combine(case, parts))
        for case, how in ANGLE_STOPS:
            rows.append(_angle_stopped(ctx, c, case, jobs["angle_measure"]["job"], how, prepare))
            _override_free(c)
        # the calibration routine at the same place with the switch it must not get
        case = "proc-calibrate.with-auto-zero"
        job = jobs["calibrate"]["job"]
        prepare((_S["cx"], _S["cy"]), 0.0)
        _plant(c, {**{int(k): float(v) for k, v in job["vars"].items()}, 3030: 0.0, 3032: float(offset)})
        r = _probe_job(c, case, "mdi", {"text": f"O<{job['routine']}> CALL"}, deadline=CAL_DEADLINE)
        rows.append(nc.eval_g54(case, after(case, r), {"X": _S["cx"], "Y": _S["cy"], "Z": nc.surface_z(_S["cx"], _S["cy"]),
                                                       "R": 0.0}))
    except Exception as e:  # noqa: BLE001 — the restore first, then the step ends with its rows
        failure = e
    f = _finish(c, [("override", lambda: _override_free(c)), ("g92", lambda: _short(c, "G92.1")),
                    ("g54", lambda: _short(c, "G10 L2 P1 X0 Y0 Z0 R0")),
                    ("up", lambda: _to(c, *c.status["joint_pos"][:2], JOG_START[2])),
                    ("values", lambda: _plant(c, first))])
    rows.append({"case": "proc-restore", "status": "FAIL" if f["stopped"] or f["errors"] else "PASS",
                 "detail": str(f["stopped"] or f["errors"] or f"done {f['done']}")})
    if failure is not None:
        raise StepFailed(rows, f"{type(failure).__name__}: {failure}") from failure
    return rows


#: the angle probe that does not reach its end, by what stops it. The last
#: two are written by nobody: the search that meets nothing (LinuxCNC's own
#: abort, the machine stays on) and a chain that opens (a hardware E-Stop)
ANGLE_STOPS = (("proc-angle-wrong-tool", "tool"), ("proc-angle-abort", "abort"), ("proc-angle-off", "machine_off"),
               ("proc-angle-nothing-found", "search"), ("proc-angle-chain", "chain"))


def _angle_stopped(ctx, c, case, job, how, prepare) -> dict:
    """The measuring angle probe that does not reach its end, under a turned
    G54 and a G92 (Codex R786 MT-I270, R787 MT-I272…274). With another tool
    than the spindle's it is refused before it changes anything: both stay,
    nothing is said but LinuxCNC's own refusal. Stopped while it probes —
    after the status shows the rotation cleared — it leaves 0, nothing writes
    it back, and the gateway says so ONCE, whoever stopped it."""
    from test_support import servo as sv
    prepare((540.0, _EDGE["Y"] + 5), PROC_G54["R"], g92=True)
    seen, stopped = len(c.errors), how != "tool"
    vars_ = {**job["vars"], **{"tool": {"3014": PROBE_TOOL - 1}, "search": {"3018": 1}}.get(how, {})}
    _when_free(c, "probe_run", routine=job["routine"], vars=vars_)
    if stopped:
        _wait(c, lambda s: s.get("interp_state") != 1 and s.get("rotation_xy") == 0, 15, f"{case}: the rotation cleared")
    if how in ("abort", "machine_off"):
        c.request(how)
    elif how == "chain":
        gate = ctx["servo"].gate
        signal = sv.signal_of(gate("show", "pin", ESTOP_CHAIN_PIN), ESTOP_CHAIN_PIN)
        if not signal:
            raise Refused(f"{ESTOP_CHAIN_PIN} is on no signal — not the chain this case opens")
        gate("unlinkp", ESTOP_CHAIN_PIN)
        try:
            gate("setp", ESTOP_CHAIN_PIN, 0)
            _wait(c, lambda s: s.get("is_estop") is True, 10, f"{case}: E-Stop by the chain")
        finally:
            gate("net", signal, ESTOP_CHAIN_PIN)     # back on its signal on every way out
    elif how == "tool":
        _until_said(c, seen, "not in spindle")
    else:
        _until_said(c, seen, "without making contact", 30)
    if not _standstill(c, STAND_S):
        raise Refused(f"{case}: no standstill after the stop")
    time.sleep(0.5)                     # the message comes with the first status after the end
    said = [str(x) for _t, _k, x in c.errors[seen:]]
    if how == "chain":
        c.request("estop_reset")
        _wait(c, lambda s: s.get("is_estop") is False, 10, "out of E-Stop")
    if how in ("chain", "machine_off"):
        c.request("machine_on")
        _wait(c, lambda s: s.get("is_enabled") is True, 10, "machine on")
        if not all(c.status.get("homed_joints") or [False]):
            c.request("home_all")
            _wait(c, lambda s: all(s.get("homed_joints") or [False]) and s.get("inpos"), 60, "homed again")
    if how != "abort":
        c.request("set_mode", mode=1)   # an error end: MANUAL clears it before the next line
        time.sleep(0.3)
    read = _vars(c, sorted(nc.G54_ROW) + [5210])
    if stopped:                         # it may stand beside the block: straight up before the next way
        _to(c, *c.status["joint_pos"][:2], JOG_START[2])
    return nc.eval_angle_stopped(case, read, {**PROC_G54, "R": 0.0 if stopped else PROC_G54["R"]},
                                 0.0 if stopped else 1.0, said, stopped)


def _until_said(c, seen, words, timeout=10.0) -> None:
    """Until LinuxCNC's own message says so, or the time is over (the judge
    names what is missing)."""
    end = time.monotonic() + timeout
    while not any(words in str(x) for _t, _k, x in c.errors[seen:]) and time.monotonic() < end:
        time.sleep(0.05)


def _old_routine(ctx, name: str) -> None:
    """The calibration routine as upstream has it (the bundle before P5),
    under a name of its own in the copy's program folder — the interpreter
    finds it there; no bundled file is touched."""
    text = subprocess.run(["git", "-C", str(HERE), "show", f"{CAL_BEFORE}:subroutines/probe_basic/{CAL_ROUTINE}.ngc"],
                          capture_output=True, text=True, check=True).stdout
    if text.count(f"o<{CAL_ROUTINE}>") != 2 or "calibration_offset_3032" not in text:
        raise Refused(f"{CAL_BEFORE}: not the upstream form of {CAL_ROUTINE}")
    (ctx["config"] / NC_FILES / f"{name}.ngc").write_text(text.replace(f"o<{CAL_ROUTINE}>", f"o<{name}>"))


def plateau_cases():
    """F-OVERRIDE.S2 (R283, R299–R301): G1 X100 → X500 F6000 twice, override
    1.0 then 0.5 (confirmed in the status before the move), each its own
    servo section; the median speed in X 150…450 from adjacent samples; the
    first section re-judged against a planted 75 mm/s."""
    def step(ctx):
        from test_support import servo_cases as sc
        c, rows = ctx["client"], ctx.setdefault("rows", [])
        _servo_prep(c)
        sections = {}
        for scale, case in ((1.0, "override-plateau-100"), (0.5, "override-plateau-50")):
            _to(c, *PLATEAU_START)
            c.request("set_feed_override", scale=scale)
            _wait(c, lambda st: isinstance(st.get("feed_override"), (int, float))
                  and abs(st["feed_override"] - scale) < 1e-9, 10, f"feed override {scale}")
            with _section(ctx, case) as box:
                _routine(c, f"G53 G1 X{PLATEAU_END:g} F{PLATEAU_FEED:g}", deadline=60.0,
                         extra=lambda st: _near(st, (PLATEAU_END, PLATEAU_START[1], PLATEAU_START[2])))
                time.sleep(0.5)                 # the post window (R300)
            if "section" in box:
                sections[case] = box["section"]
                rows.append(sc.eval_plateau(case, box["section"], 100.0 * scale, ctx["servo_period_s"]))
            _servo_failed(box, rows, case)
        c.request("set_feed_override", scale=1.0)
        planted = sc.eval_plateau("override-plateau-100", sections["override-plateau-100"], 75.0,
                                  ctx["servo_period_s"])
        rows.append(nc.counter("override-plateau.counter-75", planted, rows[0]))
        return rows
    return ("plateau", step)


def goto_cases():
    """F-GOTO.S1c (R284, R299–R301): → Zero (gateway command), → Home and
    → G30 (their routines by mdi) from G53 X200 Y200 Z−60, each its own servo
    section judged by phase: Z up first with X/Y still, then X/Y with Z up,
    a G30 descent only after X/Y arrived, at rest on the target; an MDI pair
    moving X/Y first is refused against a passing → Zero."""
    def step(ctx):
        from test_support import servo_cases as sc
        from test_support import tool_change as tc
        c, rows = ctx["client"], ctx.setdefault("rows", [])
        _servo_prep(c)
        for line in (f"G10 L2 P1 X{GOTO_G54[0]:g} Y{GOTO_G54[1]:g} Z0", "G54", "G64 P0.001"):
            _short(c, line)
        g30 = c.request("read_g30")
        if not g30.get("confirmed"):
            raise Refused(f"G30 not read: {g30}")
        targets = {"goto-zero": (GOTO_G54[0], GOTO_G54[1], 0.0), "goto-home": (0.0, 0.0, 0.0),
                   "goto-g30": tuple(float(g30["values"][a]) for a in "XYZ")}
        ctx["report"]["goto"] = {"targets": targets, "g64": "G64 P0.001", "g54": GOTO_G54}

        def zero():
            cursor = len(c.frames)
            c.request("go_to_zero")
            tc.serve(c, tc.ToolChanges([]), tc.RoutineEnd(), 60.0, cursor=cursor)
        triggers = {"goto-zero": zero,
                    "goto-home": lambda: _routine(c, "O<go_to_home> CALL", deadline=60.0),
                    "goto-g30": lambda: _routine(c, "O<go_to_g30> CALL", deadline=60.0)}
        for case, fire in triggers.items():
            _to(c, *GOTO_START)
            with _section(ctx, case) as box:
                fire()
                time.sleep(0.5)                 # the post window (R300)
            if "section" in box:
                rows.append(sc.eval_retract_path(case, box["section"], start=GOTO_START, target=targets[case]))
            _servo_failed(box, rows, case)
        _to(c, *GOTO_START)
        with _section(ctx, "goto-zero.counter-xy-first") as box:
            _routine(c, f"G53 G0 X{GOTO_G54[0]:g} Y{GOTO_G54[1]:g}", deadline=60.0)
            _routine(c, "G53 G0 Z0", deadline=60.0)
            time.sleep(0.5)
        if "section" in box:
            xy_first = sc.eval_retract_path("goto-zero", box["section"], start=GOTO_START, target=targets["goto-zero"])
            rows.append(nc.counter("goto-zero.counter-xy-first", xy_first, rows[0]))
        _servo_failed(box, rows, "goto-zero.counter-xy-first")
        return rows
    return ("goto", step)



#: package 3a (R350): the three statements with no native evidence
IO_TOOL, IO_TOOL_DELTA = 3, 7.25        # a table tool no other case uses: edited, then put back
IO_TRIP_AT = (300.0, 300.0, 0.0)        # G53, at the top: no plate, no workpiece under the tool
IO_POST_S = 0.3                         # s after the reply in the trip's section: the reset's window
#: (case id — literal: the inventory binds a native row by it, the command word, its HAL output)
COOLANT_CASES = (("coolant-flood", "flood", "iocontrol.0.coolant-flood"),
                 ("coolant-mist", "mist", "iocontrol.0.coolant-mist"))
HAL_SETTLE_S = 2.0                      # s for a HAL output to follow its command


def _hal_bit(ctx, pin):
    """A bit pin as halcmd prints it — 1, 0, or None when unreadable."""
    try:
        return {"TRUE": 1, "FALSE": 0}.get(ctx["servo"].gate("getp", pin).strip())
    except Exception:  # noqa: BLE001 — unread is None, the row says so
        return None


def _hal_until(ctx, pin, want):
    """The pin once it reads `want`, or its last reading after HAL_SETTLE_S."""
    end, v = time.monotonic() + HAL_SETTLE_S, _hal_bit(ctx, pin)
    while v != want and time.monotonic() < end:
        time.sleep(0.05)
        v = _hal_bit(ctx, pin)
    return v


def _applied_z(c, tool):
    """The length LinuxCNC applies for `tool` from ITS table (`G43 H<tool>`,
    the status' tool_offset Z), then G49 again."""
    _short(c, f"G43 H{tool}")
    off = (c.status.get("tool_offset") or [None] * 3)[2]
    _short(c, "G49")
    return off


def io_cases():
    """F-SIMTRIP.S2b, F-COOLANT.S2, F-TOOLEDIT.S4b (package 3a, R350): what the
    browser and gateway tests can only send, read back on the real task — the
    trip's pulse in the servo samples of motion.probe-input, the coolant
    outputs with halcmd, a saved tool length applied by `G43 H<n>` from
    LinuxCNC's own table. Each with a counter case re-judging it."""
    def step(ctx):
        from test_support import servo as sv
        c, rows = ctx["client"], ctx.setdefault("rows", [])
        _servo_prep(c)
        # Sim-Trip: one section with the trip, one without (the counter)
        _to(c, *IO_TRIP_AT)
        bits = {}
        for case, trip in (("sim-trip", True), ("sim-trip.counter-silent", False)):
            with _section(ctx, case) as box:
                if trip:
                    _when_free(c, "simulate_probe_trip")
                time.sleep(IO_POST_S)
            sec = box.get("section")
            if sec is not None:
                bits[case] = ([v[sv.PROBE_IN] if len(v) > sv.PROBE_IN else None for _, _, v in sec["samples"]],
                              sec.get("problems") or ())
            _servo_failed(box, rows, case)
        trip_row = nc.eval_sim_trip("sim-trip", *bits["sim-trip"])
        rows.append(trip_row)
        rows.append(nc.counter("sim-trip.counter-silent", nc.eval_sim_trip("sim-trip", *bits["sim-trip.counter-silent"]),
                               trip_row))
        # the coolant outputs: each pin read in each phase, the OTHER pin too
        for case, name, pin in COOLANT_CASES:
            other = next(p for _, n, p in COOLANT_CASES if n != name)
            before, other_before = _hal_bit(ctx, pin), _hal_bit(ctx, other)
            _when_free(c, f"{name}_on")
            on, other_on = _hal_until(ctx, pin, 1), _hal_bit(ctx, other)
            _when_free(c, f"{name}_off")
            off, other_off = _hal_until(ctx, pin, 0), _hal_bit(ctx, other)
            row = nc.eval_coolant(case, pin, before, on, off)
            rows.append(row)
            rows.append(nc.counter(f"{case}.counter-other-pin",
                                   nc.eval_coolant(case, other, other_before, other_on, other_off), row))
        # the tool table: LinuxCNC applies what the save wrote
        original = _tool_z(c, IO_TOOL)
        if original is None:
            raise Refused(f"T{IO_TOOL} is not in the copy's tool table")
        written = round(original + IO_TOOL_DELTA, 6)
        before = _applied_z(c, IO_TOOL)
        _set_tool_length(c, IO_TOOL, written)
        try:
            after = _applied_z(c, IO_TOOL)
        finally:
            _set_tool_length(c, IO_TOOL, original)
        row = nc.eval_tool_reload("tool-reload", IO_TOOL, written, before, after, original)
        rows.append(row)
        rows.append(nc.counter("tool-reload.counter-old-length",
                               nc.eval_tool_reload("tool-reload", IO_TOOL, original, before, after, original), row))
        return rows
    return ("io", step)


def plate_from_hal(texts: list[str]) -> dict:
    """The sim tool setter's PHYSICAL plate from the copy's HAL (`setp
    <comp>.plate-x/-y/-z`): the independent measure the probe and M600 are
    held to — never the table or a var after the attempt (R283 FI282-05)."""
    import re
    found: dict = {}
    # instance 0 is the plate; instance 1 the 3-axis workpiece (G2, Codex R326)
    for text in texts:
        for m in re.finditer(r"^\s*setp\s+sim-toolsetter\.0\.plate-([xyz])\s+(-?[\d.]+)\s*$", text, re.M):
            found.setdefault(m.group(1), []).append(float(m.group(2)))
    twice = sorted(k for k, v in found.items() if len(v) > 1)
    if twice:
        raise Refused(f"the plate is declared more than once in the copy's HAL ({twice})")
    if set(found) != {"x", "y", "z"}:
        raise Refused(f"the plate is not fully declared in the copy's HAL (found {sorted(found)})")
    return {k: v[0] for k, v in found.items()}


def _hal_texts(ini: Path) -> list[str]:
    halfiles = lt.ini_values(ini.read_text()).get(("HAL", "HALFILE")) or []
    return [(ini.parent / h).read_text() for h in halfiles if (ini.parent / h).is_file()]


def _g54_z(st):
    off = st.get("g5x_offset")
    if st.get("g5x_index") != 1 or not isinstance(off, list) or len(off) < 3:
        return None
    return off[2]


def _routine(c, text, vars=None, declared=(), hold_s=0.0, deadline=120.0, require_busy=True, extra=None):
    """One `mdi` to its END (its reply means sent): every tool change it
    raises served by the M6 helper, only the declared ones (nothing declared:
    an M6 here ends the sequence). Returns the trigger time, the changes
    served and the errors received meanwhile."""
    from test_support import tool_change as tc
    changes = tc.ToolChanges(list(declared), hold_s=hold_s)

    def bounds():
        # the start's conditions, the frame and error cursors and the trigger
        # time of THIS attempt: a refused one's frames end nothing (FI-I37)
        refusal = changes.precheck(c.status)
        if refusal:
            raise RuntimeError(f"{text}: {refusal}")
        return len(c.errors), len(c.frames), time.monotonic()
    _, (seen, cursor, t0) = _when_free(c, "mdi", before=bounds,
                                       text=text, **({"vars": {str(k): v for k, v in vars.items()}} if vars else {}))
    end = tc.RoutineEnd(require_busy=require_busy, grace=SHORT_GRACE)

    def done(t, st):
        # BOTH on every frame: `extra` may latch what shows only while the
        # routine runs (the probe's M50 P0), never only on idle frames
        effect = extra(st) if extra else True
        return end(t, st) and effect
    served = tc.serve(c, changes, done, deadline, cursor=cursor)
    return {"t0": t0, "t_done": changes.ended_at, "served": served, "changes": changes,
            "errors": [(k, x) for _, k, x in c.errors[seen:]]}


def _short(c, text):
    """A block too short to show busy in a status frame (no motion, no M6)."""
    return _routine(c, text, require_busy=False, deadline=10.0)


def _read_params(c, nums, tries=3):
    """Interpreter parameters with no status field (#5070, #5063): a tagged
    DEBUG line through the error channel — a status tick a client skips
    loses its errors, so the read is repeated (it changes nothing)."""
    import re
    body = " ".join(f"P{n}=#{n}" for n in nums)
    if "3116" in body:
        raise ValueError(f"a read never names 3116 for the gateway: {list(nums)}")
    for attempt in range(tries):
        # the tag is a time counter: redrawn UPWARD until the line does not
        # name 3116 — the gateway's test is the text (`"3116" in text`), a
        # tag like NATIVE123116789 made its skip flag unknown (R382)
        k = int(time.monotonic() * 1000) % 10**9
        while "3116" in f"(DEBUG,NATIVE{k} {body})":
            k += 1
        tag = f"NATIVE{k}"
        seen = len(c.errors)
        _short(c, f"(DEBUG,{tag} {body})")
        end = time.monotonic() + DEBUG_WAIT
        while time.monotonic() < end:
            line = next((x for _, _, x in c.errors[seen:] if tag in x), None)
            if line:
                vals = dict(re.findall(r"P(\d+)=(-?[\d.]+)", line))
                return {n: float(vals[str(n)]) if str(n) in vals else None for n in nums}
            time.sleep(0.05)
    return {n: None for n in nums}


def _vars(c, nums) -> dict:
    """The INTERPRETER's values — what a routine reads. Not get_probe_vars:
    it reads the var FILE, which every interp synch rewrites from the
    interpreter's memory (live run 2026-11-05: a set_probe_vars' (now set_params) file write
    was overwritten by a synch before its MDI took the value — the file read
    the OLD #3102). Read in portions under LinuxCNC's 255-character line; a
    number not read ends the run."""
    nums, out = [int(n) for n in nums], {}
    for i in range(0, len(nums), VARS_PER_READ):
        out.update(_read_params(c, nums[i:i + VARS_PER_READ]))
    unread = [n for n in nums if out.get(n) is None]
    if unread:
        raise Refused(f"parameters not read from the interpreter: {unread}")
    return out


def _tool_z(c, tool):
    row = next((t for t in c.request("get_tool_table")["tools"] if t.get("T") == tool), None)
    return None if row is None else row.get("Z")


def _claim_refused(e) -> bool:
    """A KNOWN refusal for the start claim alone — the gateway answered and
    sent nothing. A lost transport or a missing reply is an unknown delivery
    whatever its text, never asked again (Codex R306 FI-I37)."""
    from test_support.live_session import Refused as SessionRefused
    return isinstance(e, SessionRefused) and "starting or running" in str(e)


#: A start from idle goes through the start question's protocol at the joint
#: head (start message × central Abort × F-G5X): an old client's raw start is
#: refused ("Reload the page to confirm this start").
START_CMDS = ("cycle_start", "auto_step", "auto_run")


def _when_free(c, cmd, before=None, at_send=None, **kw):
    """A write or a start right after a routine: the gateway refuses it while
    the routine's start claim is held ("A program or macro is starting or
    running — wait") and releases the claim on its next status proof — asked
    again for CLAIM_WAIT_S; any other refusal ends it at once. A refused
    command was not sent, so asking again sends it once. `before()` runs
    right before EACH attempt and its value is the accepted attempt's
    (a routine binds its frame and error bounds there — FI-I37). `at_send`
    is the client's send mark: called under its record lock in ONE region
    with the send (a probe start binds its baseline and cursor there —
    Codex R382 VM-I24); raising in it sends nothing."""
    end = time.monotonic() + CLAIM_WAIT_S
    starting = cmd in START_CMDS
    if starting and at_send is not None:
        raise ValueError(f"{cmd}: a start takes no send mark")
    while True:
        mark = before() if before else None
        try:
            if starting:        # the start question's protocol (SimulatorClient.start_program)
                reply = c.start_program(cmd, **kw)
            else:
                reply = c.request(cmd, **kw) if at_send is None else c.request(cmd, mark=at_send, **kw)
            return (reply, mark) if before else reply
        except RuntimeError as e:
            if not _claim_refused(e) or time.monotonic() >= end:
                raise
            time.sleep(0.1)


#: the merged row's fields a tool edit sends back whole — command_policy.
#: TOOL_EDIT_FIELDS (P4-2; test_native_stage holds the two equal: this file
#: never imports the gateway's modules)
TOOL_EDIT_FIELDS = ("P", "D", "Z", "remark", "description", "type", "flutes", "oal", "flute_length",
                    "corner_radius", "body_length", "shaft_diameter", "taper_angle", "point_angle",
                    "tip_diameter", "material", "holder")


def _tool_row_expect(c, tool):
    """The row state a save of `tool` names (P4-2, Codex MT433-01): the
    table and the row as the gateway's read shows them NOW — the harness
    edits a row it has just read, like a dialog opened on that read."""
    reply = c.request("get_tool_table")
    row = next((t for t in reply.get("tools") or [] if t.get("T") == tool), None)
    if row is None or not isinstance(reply.get("table"), dict):
        raise Refused(f"T{tool} or the table's identity not in the gateway's read")
    return {"table": reply["table"], "tool": tool, "fields": {f: row.get(f) for f in TOOL_EDIT_FIELDS}}


def _set_tool_length(c, tool, length):
    _when_free(c, "save_tool", tool_number=tool, z_offset=length, expected=_tool_row_expect(c, tool))
    back = _tool_z(c, tool)
    if back is None or abs(back - length) > nc.SAME:
        raise Refused(f"T{tool}'s length {length} not read back from the table (read {back})")


def _rules(ctx):
    """The run tree's toolsetter rule (P2): the gateway that runs judges the
    section with exactly this file."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("toolsetter_rules_run",
                                                  Path(ctx["tree"]) / "lcnc-gateway" / "toolsetter_rules.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _section_rev(c, section: str) -> int:
    """The revision a save of `section` names: the gateway's own view, or the
    reply to this client's last save where that is newer — the view of it may
    still be on its way, and a machine section is stored only on exactly the
    current revision (settings_store.STRICT_SECTIONS)."""
    rev = (c.settings_revs or {}).get(section)
    if not isinstance(rev, int) or isinstance(rev, bool):
        raise Refused(f"the {section} section's revision was not read from the gateway: {c.settings_revs}")
    return max(rev, getattr(c, "saved_revs", {}).get(section, 0))


def _save_section(c, section: str, data: dict) -> None:
    reply = _when_free(c, "save_settings", section=section, data=data, base_rev=_section_rev(c, section))
    if not reply or reply.get("ok") is False:
        raise Refused(f"the {section} section was not saved: {reply}")
    c.saved_revs = {**getattr(c, "saved_revs", {}), section: reply["rev"]}


def _save_toolsetter(ctx, c, values) -> dict:
    """The toolsetter section as the form saves it ({var: number} → the form's
    keys) — since P2 what a program start and run from line apply. Judged set
    up by the run tree's rule first; returns {"var": the canonical number}."""
    tr = _rules(ctx)
    inv = {v: k for k, v in tr.VAR_MAP.items()}
    section = {inv[int(k)]: v for k, v in values.items()}
    setup = tr.setup(section)
    if not setup["ok"]:
        raise Refused(f"the toolsetter section would not be set up: {setup}")
    _save_section(c, "toolsetter", section)
    return {str(k): v for k, v in setup["values"].items()}


def _load_program(ctx, c, name, text, timeout=60.0):
    """Write and load a program; wait until the gateway published exactly it
    (its file and the run's own hash of the text)."""
    import hashlib
    path = ctx["config"] / NC_FILES / name
    path.write_text(text)
    digest = hashlib.sha256(text.encode()).hexdigest()
    c.request("load_file", path=str(path))
    end = time.monotonic() + timeout
    while not (c.preview_origin and c.preview_origin.get("source") == digest
               and Path(str(c.preview_origin.get("file"))).resolve() == path.resolve()):
        if time.monotonic() > end:
            raise Refused(f"the published origin is not the program written: {c.preview_origin}")
        time.sleep(0.1)
    return path


def _to(c, x, y, z):
    """G53 move with NO tool offset applied — the joint start proven whatever
    G53 does with an active offset (G49 first), then waited for in joint space.

    The ARRIVAL ends it, not a busy frame (package 3a, live run 2026-11-14 at
    4857562e): the home step's 0.08 mm move off the switches ran 65 ms — the
    gateway's claim saw it done — and fell between two status frames, so no
    frame showed the interpreter busy and the wait ran out. Idle, in position
    and AT the target (after the gateway's short-block grace) is the end; a
    position already there before the send needs no move."""
    _short(c, "G49")
    if _near(c.status, (x, y, z)):
        return
    _routine(c, f"G53 G0 X{x:g} Y{y:g} Z{z:g}", deadline=60.0, require_busy=False,
             extra=lambda st: _near(st, (x, y, z)))


def _probe_tool(c):
    """T99 the UI's way (tool_change: T99 M6, then G43 H99) — the change declared."""
    from test_support import tool_change as tc
    changes = tc.ToolChanges([PROBE_TOOL])
    refusal = changes.precheck(c.status)
    if refusal:
        raise RuntimeError(f"T{PROBE_TOOL}: {refusal}")
    cursor = len(c.frames)
    c.request("tool_change", tool_number=PROBE_TOOL)
    end = tc.RoutineEnd()
    tc.serve(c, changes, lambda t, st: end(t, st) and st.get("tool_number") == PROBE_TOOL, 60.0, cursor=cursor)


# ── probe live through the UI's handlers (plan R380–R381) ────────────────
PANEL_JOBS = HERE / "test_fixtures" / "probe_panel_jobs.json"
#: the trace files a run's gateway may write: lcnc_trace's file and its
#: _TRACE_BACKUPS (5) rotations, newest first
TRACE_FILES = ("trace.ndjson",) + tuple(f"trace.ndjson.{i}" for i in range(1, 6))
MARK_WAIT_S = 5.0          # s for the end mark to show in the gateway's stream (client_diag has no reply)
STAND_S = 15.0             # s for the abort's standstill before a restore (plan R380 §6)
G54_PLANT = 12.345         # mm over the plate: a G54 Z the probe must overwrite (TS248-06 step 2)
#: the plant P (plan R380 §2): slower and shorter where probe_z_minus_wco
#: reads, measure only (#3030 = 1, as the shipped file), the wrong probe tool
#: (98: the routine refuses an undelivered set); every other number V + 0.5
PROBE_PLANT = {3014: 98.0, 3015: 40.0, 3016: 150.0, 3017: 800.0, 3020: 9.0, 3021: 1.5, 3030: 1.0}
#: the plant P_s (plan R381 Q-P1): the wrong probe tool (surface_scan.ngc
#: refuses before any motion) and a 3 × 3 grid a missed delivery would scan
SCAN_PLANT = {3014: 98.0, 3054: 3.0, 3055: 3.0}
PROBE_RUN_TEXT = {"not-a-routine": "Not a probe routine — reload the page",
                  "probing-off": "Probing is off — Settings › Features",
                  "surface-off": "Surface map is off — Settings › Features"}


def panel_jobs() -> dict:
    """The probe panel's jobs as the page sends them — the fixture the
    browser case compares the sent job with (Codex VM380-01) and the stage's
    one number source."""
    data = json.loads(PANEL_JOBS.read_text())
    return {k: v for k, v in data.items() if not k.startswith("_")}


def _job_values(entry) -> dict:
    return {int(k): float(v) for k, v in entry["job"]["vars"].items()}


def _job_line(job) -> str:
    return nc.JOB_LINES[job["cmd"]].format(routine=job.get("routine"))


def _trace_files(log_dir: Path):
    """Each trace file read through ONE descriptor: its inode and size from
    fstat, then those bytes (Codex R380 VM380-02). A missing rotation is no
    error; any other failure is named."""
    files, errors = [], []
    for name in TRACE_FILES:
        try:
            with open(log_dir / name, "rb") as f:
                st = os.fstat(f.fileno())
                files.append((name, st.st_ino, f.read(st.st_size)))
        except FileNotFoundError:
            continue
        except OSError as e:
            errors.append(f"{name}: {type(e).__name__}: {e}")
    return files, errors


def _window(ctx, token):
    """The framed window of `token` in THIS run's gateway stream — the end
    mark waited for (bounded): the gateway's reader writes it on its own
    time, and only its absence after the wait is no frame."""
    pid = ctx.get("gateway_pid") or ctx.setdefault("gateway_pid", _gateway_pid(ctx))
    end = time.monotonic() + MARK_WAIT_S
    while True:
        files, errors = _trace_files(ctx["run"] / "logs")
        frame = nc.frame_window(files, token, pid, errors)
        if frame["framed"] or time.monotonic() > end:
            return frame
        time.sleep(0.1)


def _framed(ctx, c, case, fn):
    """`fn()` between a start and an end mark in the gateway's trace
    (`client_diag`, the same connection as the command); the end mark is
    sent on every way out. Returns (its value, the window)."""
    import uuid
    token = f"{case}.{uuid.uuid4().hex}"
    c.send({"cmd": "client_diag", "data": {"native_mark": token, "edge": "start"}})
    try:
        value = fn()
    finally:
        c.send({"cmd": "client_diag", "data": {"native_mark": token, "edge": "end"}})
    return value, _window(ctx, token)


def _refused(c, cmd, **kw):
    """The refusal's text — None when the command was taken."""
    from test_support.live_session import Refused as SessionRefused
    try:
        _when_free(c, cmd, **kw)
    except SessionRefused as e:
        return str(e)
    return None


def _probe_job(c, case, cmd, payload, deadline=90.0):
    """ONE probe start (Codex R380–R381 VM380-03), the four probe cases' and
    the scan's: the override FREE in the last frame received before the send
    (the caller confirmed it with _override_free before its plant — never an
    M50 between the last read-back and the job), else nothing is sent; the
    routine's start is a lock RECEIVED after the send, its end the
    interpreter busy then idle in position after that start. The baseline,
    the cursor, the errors' bound and the send time are taken in the
    client's send mark — under its record lock, in one region with the send:
    a frame received before the send is before the cursor, whatever came
    between the preparation and the send (Codex R382 VM-I24). Returns the
    reply, the cursor, the send and end times, the errors received, the
    start row and `error` (the wait's, None when ended)."""
    from test_support import tool_change as tc
    changes = tc.ToolChanges([])

    def bounds():
        refusal = changes.precheck(c.status)
        if refusal:
            raise RuntimeError(f"{case}: {refusal}")
    at = {}

    def at_send(mark):
        # under the client's record lock, in ONE region with the send: a
        # trip or a lost link received before it sends no start (Codex R383 —
        # the case's admission at its send; the wrapper's own check runs
        # before the request waits for this lock)
        why = _lost(c)
        if why:
            raise NotAdmitted(f"{case}: {why} — nothing sent")
        frames = c.frames
        base = frames[-1][1].get("feed_override_enabled") if frames else None
        if base is not True:
            raise Refused(f"{case}: no free override baseline at the send ({base}) — nothing sent")
        at.update(seen=len(c.errors), cursor=len(frames), t0=mark[0])
    reply, _ = _when_free(c, cmd, before=bounds, at_send=at_send, **payload)
    seen, cursor, t0 = at["seen"], at["cursor"], at["t0"]
    end = tc.RoutineEnd(require_busy=True, grace=SHORT_GRACE)
    started = {"t": None}

    def done(t, st):
        # the start before the end, both from frames after the send — a
        # lock before the cursor never counts (serve feeds from it)
        if started["t"] is None and st.get("feed_override_enabled") is False:
            started["t"] = t
        return end(t, st) and started["t"] is not None
    error = None
    try:
        tc.serve(c, changes, done, deadline, cursor=cursor)
    except tc.ToolChangeError as e:
        error = str(e)
    frames = list(c.frames)
    last = frames[-1][1] if frames else {}
    ended = error is None or (last.get("interp_state") == tc.INTERP_IDLE and last.get("inpos") is True)
    return {"reply": reply, "cursor": cursor, "t0": t0, "t_done": changes.ended_at, "error": error,
            "errors": [(k, x) for _, k, x in c.errors[seen:]],
            "start": nc.eval_probe_start(f"{case}.start", frames, cursor, ended, t_send=t0)}


def _over_plate(c, plate, over):
    """The probe tool `over` mm above its contact (joint Z = plate + L0),
    moved in G53 — no G54 value changes the motion — then G43 H99 checked."""
    _to(c, plate["x"], plate["y"], plate["z"] + PROBE_L0 + over)
    _short(c, f"G43 H{PROBE_TOOL}")
    off = (c.status.get("tool_offset") or [None] * 3)[2]
    if off is None or abs(off - PROBE_L0) > nc.SAME:
        raise Refused(f"G43 H{PROBE_TOOL} applied {off}, not {PROBE_L0}")


def _plant(c, values: dict) -> None:
    """Raw `mdi` lines under 254 bytes, then read back from the interpreter.
    Never #3116: a line naming it makes the gateway's skip flag unknown and
    the next line clears it first (plan R380 §2) — and the gateway's test is
    the TEXT (`"3116" in text`), so a value written as `0.311600` names it
    too: refused before anything is sent."""
    if 3116 in values:
        raise ValueError("#3116 is never planted — its delivery is proven from the trace")
    items = [f"#{k}={v:.6f}" for k, v in sorted(values.items())]
    named = [item for item in items if "3116" in item]
    if named:
        raise ValueError(f"a line with these would name 3116 for the gateway: {named}")
    line = ""
    for item in items:
        if line and len(line) + 1 + len(item) > 200:
            _short(c, line)
            line = item
        else:
            line = f"{line} {item}".strip()
    if line:
        _short(c, line)
    back = _vars(c, sorted(values))
    wrong = {k: back[k] for k in values if abs(back[k] - values[k]) > nc.SAME}
    if wrong:
        raise Refused(f"planted values not read back: {wrong}")


def _snapshot(c, numbers) -> dict:
    """S (plan R380 §2): what a refused command must leave as it was — the
    numbers and #5070 from the interpreter, then the status after them."""
    vals = _vars(c, sorted(set(numbers) | {5070}))
    st = c.status
    return {"joint_pos": st.get("joint_pos"), "g54_z": _g54_z(st), "#5070": vals[5070],
            **{f"#{k}": vals[k] for k in sorted(numbers)}, "tool_number": st.get("tool_number"),
            "tool_offset_z": (st.get("tool_offset") or [None] * 3)[2],
            "feed_override_enabled": st.get("feed_override_enabled")}


def _features(ctx):
    """The run tree's switches (features.py: FEATURES, features_of)."""
    import importlib.util
    gw = str(Path(ctx["tree"]) / "lcnc-gateway")
    sys.path.insert(0, gw)
    try:
        spec = importlib.util.spec_from_file_location("features_run", Path(gw) / "features.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(gw)
    return mod


def _switches(ctx, c) -> dict:
    """The switches as they act now — from the section the gateway sent."""
    return _features(ctx).features_of((c.settings or {}).get("features"))


def _save_features(ctx, c, switches: dict) -> None:
    """The `features` section as the page saves it (all six switches, on its
    revision), read back from the view the gateway pushes."""
    _save_section(c, "features", dict(switches))
    end = time.monotonic() + OVERRIDE_CONFIRM_S
    while time.monotonic() < end:
        if _switches(ctx, c) == switches:
            return
        time.sleep(0.05)
    raise Refused(f"the features section not read back as {switches}: {(c.settings or {}).get('features')}")


def _standstill(c, timeout) -> bool:
    """A frame received after now: interpreter idle, in position, at rest."""
    from test_support import tool_change as tc
    i0, end = len(c.frames), time.monotonic() + timeout
    while time.monotonic() < end:
        new = c.frames[i0:]
        st = new[-1][1] if new else {}
        if (st.get("interp_state") == tc.INTERP_IDLE and st.get("inpos") is True
                and nc._finite(st.get("current_vel")) and abs(st["current_vel"]) <= nc.STANDSTILL):
            return True
        time.sleep(0.05)
    return False


def _lost(c):
    """What withdraws a finish's admission: the connection lost, a safety
    trip waiting (plan R380 §6, R381 VM380-03). None while admitted."""
    if c.error:
        return f"the connection is lost ({c.error})"
    if c.safety_trip is not None:
        return "a safety trip waits"
    return None


@contextmanager
def _admitted_sends(c):
    """Within a finish EVERY request is admitted at its send, not only between
    the steps (Codex R383 VM-I23): a step is itself a sequence of requests —
    `values` plants several blocks and reads them back over several DEBUG
    lines, `_when_free` asks again — and a trip or a lost link received
    before any of them sends nothing more: no further block, no read line,
    no retry. Judged immediately before the request, on what the client has
    received by then (`_lost`); the client is put back as it was on every
    exit."""
    plain, own = c.request, "request" in vars(c)

    def request(cmd, *args, **kw):
        why = _lost(c)
        if why:
            raise NotAdmitted(f"{why} — {cmd} not sent")
        return plain(cmd, *args, **kw)
    c.request = request
    try:
        yield
    finally:
        if own:
            c.request = plain
        else:
            del c.request


def _finish(c, steps) -> dict:
    """The agreed finish of a case, on EVERY exit (R381 VM380-03, Codex R382
    VM-I22/VM-I23, R383): admitted — connected, no trip — abort, then a
    standstill; then each step, and the admission judged AGAIN after every
    blocking wait and after every step (a trip or a lost link may come in
    the standstill wait or in a step — a step may move: the compensation's
    drain), and at EVERY request inside a step (`_admitted_sends`); before
    each step the standstill again. A lost admission or no standstill stops
    it: the steps not run are named — a step it cut off among them, named
    as interrupted — never worked off blindly after a failure. A step's own
    failure is named and the next is judged afresh. Reaches the frames only
    through _standstill."""
    out = {"done": [], "results": {}, "errors": [], "stopped": None, "left": []}
    names = [what for what, _ in steps]

    def stop(why, i):
        out["stopped"], out["left"] = why, names[i:]
        return out
    why = _lost(c)
    if why:
        return stop(f"nothing done — {why}", 0)
    with _admitted_sends(c):
        try:
            c.request("abort")
        except Exception as e:  # noqa: BLE001 — named, nothing more is done
            return stop(_lost(c) or f"the abort failed: {type(e).__name__}: {e}", 0)
        standing = _standstill(c, STAND_S)
        why = _lost(c) or (None if standing else f"no standstill within {STAND_S} s after the abort")
        if why:
            return stop(why, 0)
        for i, (what, fn) in enumerate(steps):
            if i:
                standing = _standstill(c, STAND_S)
                why = _lost(c) or (None if standing else f"no standstill within {STAND_S} s before {what}")
                if why:
                    return stop(why, i)
            try:
                out["results"][what] = fn()
                out["done"].append(what)
            except Exception as e:  # noqa: BLE001 — named; the next step is judged afresh
                why = _lost(c)
                if why:
                    # cut off by the lost admission: not done, named as interrupted
                    return stop(f"{why} — {what} interrupted ({type(e).__name__}: {e})", i)
                out["errors"].append(f"{what}: {type(e).__name__}: {e}")
            why = _lost(c)
            if why:
                return stop(why, i + 1)
    return out


def _finish_row(case, f) -> dict:
    """The finish of a start that ended without its case's restore (the old
    probe cases): aborted and standing, or what stopped it."""
    if f["stopped"]:
        return {"case": case, "status": "FAIL", "detail": f"not finished — {f['stopped']}"}
    return {"case": case, "status": "PASS", "detail": "aborted and standing — nothing read before it"}


def _release_seen(c, r) -> None:
    """Wait out the release window after the routine's end (as M600's)."""
    if r["t_done"] is None:
        return
    until = r["t_done"] + nc.RELEASE_WITHIN + 0.1
    while time.monotonic() < until and not any(t >= r["t_done"] and st.get("feed_override_enabled") is True
                                                for t, st in c.frames[-50:]):
        time.sleep(0.05)


def _probe_run(ctx, c, plate, rows: list) -> None:
    """The Z probe through the UI's handler (plan R380–R381, TS248-06 in the
    form of VM349-01): on the plant P, the two refusals (not a routine, the
    switch off), then `probe_run` with the panel's job — the hit and the miss.
    Every row proves its job from the gateway's own trace window. Restored on
    every exit, after abort and standstill (_probe_run_restore)."""
    entry = panel_jobs()["z_surface"]
    job = entry["job"]
    values, line = _job_values(entry), _job_line(job)
    numbers = sorted(values)
    payload = {"routine": job["routine"], "vars": dict(job["vars"])}
    switches0 = _switches(ctx, c)
    first = _vars(c, numbers)
    plant = {k: PROBE_PLANT.get(k, values[k] + 0.5) for k in numbers}
    g54_plant = plate["z"] + G54_PLANT
    ctx["report"]["probe_run"] = {"first": {str(k): v for k, v in first.items()}, "switches": switches0,
                                  "plant": {str(k): v for k, v in plant.items()}, "g54_plant": g54_plant}
    failure = None
    try:
        if switches0.get("probing") is not True:
            raise Refused(f"probing is off before the case: {switches0}")

        def prepare(over):
            # the position, the free override (VM380-03), then the plant —
            # the last read-back before the job is the snapshot's
            _over_plate(c, plate, over)
            _override_free(c)
            _short(c, f"G10 L2 P1 Z{g54_plant:.6f}")
            _short(c, "#5070=0")
            _plant(c, plant)
            s = _snapshot(c, numbers)
            if s["g54_z"] is None or abs(s["g54_z"] - g54_plant) > nc.SAME or s["#5070"] != 0:
                raise Refused(f"the plant not read back: G54 Z {s['g54_z']}, #5070 {s['#5070']}")
            return s
        s0 = prepare(PROBE_OVER)
        err, frame = _framed(ctx, c, "probe-run.not-a-routine",
                             lambda: _refused(c, "probe_run", routine="probe_nope", vars=dict(job["vars"])))
        s1 = _snapshot(c, numbers)
        rows.append(nc.combine("probe-run.not-a-routine", {
            "reply": nc.eval_refusal_reply("reply", err, PROBE_RUN_TEXT["not-a-routine"]),
            "window": nc.eval_no_job_window("window", frame), "state": nc.eval_unchanged("state", s0, s1)}))
        _save_features(ctx, c, {**switches0, "probing": False})
        err, frame = _framed(ctx, c, "probe-run.feature-off", lambda: _refused(c, "probe_run", **payload))
        s2 = _snapshot(c, numbers)
        rows.append(nc.combine("probe-run.feature-off", {
            "reply": nc.eval_refusal_reply("reply", err, PROBE_RUN_TEXT["probing-off"]),
            "window": nc.eval_no_job_window("window", frame, off_cmd="probe_run"),
            "state": nc.eval_unchanged("state", s1, s2)}))
        _save_features(ctx, c, switches0)
        # the hit: no mdi since the snapshot (s2), the switch saved back on
        r, frame = _framed(ctx, c, "probe-run", lambda: _probe_job(c, "probe-run", "probe_run", payload))
        if r["error"]:
            # the wait failed: nothing read — the restore's finish (abort,
            # standstill) comes first (Codex R382 VM-I22)
            rows += [nc.combine("probe-run", {"reply": nc.eval_job_reply("reply", r["reply"], line),
                                              "window": nc.eval_job_window("window", frame, "probe_run", line, values),
                                              "end": nc.eval_wait_failed("end", r["error"]),
                                              "values": nc.not_read("values"), "probe": nc.not_read("probe")}),
                     r["start"]]
            raise Refused(f"probe-run: {r['error']}")
        back = _vars(c, numbers + [5070])
        g54 = _g54_z(c.status)
        probe = nc.eval_probe_z("probe", back[5070], g54, expected=plate["z"], errors=r["errors"])
        rows += [nc.combine("probe-run", {"reply": nc.eval_job_reply("reply", r["reply"], line),
                                          "window": nc.eval_job_window("window", frame, "probe_run", line, values),
                                          "values": nc.eval_values("values", back, values), "probe": probe}),
                 nc.counter("probe-run.counter-plate-1",
                            nc.eval_probe_z("probe", back[5070], g54, expected=plate["z"] + 1, errors=r["errors"]),
                            probe),
                 r["start"]]
        # its own release (M50 P1), judged BEFORE any cleanup frees it
        _release_seen(c, r)
        rows.append(nc.eval_override_lock("probe-run-override-lock", [f for f in c.frames if f[0] >= r["t0"]], r["t0"]))
        s3 = prepare(MISS_OVER)
        r, frame = _framed(ctx, c, "probe-run-miss", lambda: _probe_job(c, "probe-run-miss", "probe_run", payload))
        if r["error"]:
            rows += [nc.combine("probe-run-miss", {"reply": nc.eval_job_reply("reply", r["reply"], line),
                                                   "window": nc.eval_job_window("window", frame, "probe_run", line,
                                                                                values),
                                                   "end": nc.eval_wait_failed("end", r["error"]),
                                                   "values": nc.not_read("values"), "miss": nc.not_read("miss")}),
                     r["start"]]
            raise Refused(f"probe-run-miss: {r['error']}")
        back = _vars(c, numbers + [5070])
        miss = nc.eval_probe_miss("miss", back[5070], s3["g54_z"], _g54_z(c.status), r["errors"])
        rows += [nc.combine("probe-run-miss", {"reply": nc.eval_job_reply("reply", r["reply"], line),
                                               "window": nc.eval_job_window("window", frame, "probe_run", line, values),
                                               "values": nc.eval_values("values", back, values), "miss": miss}),
                 r["start"]]
    except Exception as e:  # noqa: BLE001 — the restore first, then the step ends with its rows
        failure = e
    rows.append(_probe_run_restore(ctx, c, switches0, first))
    if failure is not None:
        raise StepFailed(rows, f"{type(failure).__name__}: {failure}") from failure


def _probe_run_restore(ctx, c, switches0, first) -> dict:
    """Every exit of the probe_run case (plan R380 §6, R381 VM380-03, Codex
    R382 VM-I23) through _finish: abort and standstill first; then — still
    connected, no trip, standing, judged again after every wait and step —
    the override free, the switches as first read, G54 Z0, the numbers as
    before, each read back. A lost admission does nothing more and names
    what is left."""
    case = "probe-run.restore"

    def left():
        st = c.status
        try:
            switches = _switches(ctx, c)
        except Exception as e:  # noqa: BLE001 — named in the row
            switches = f"not read ({type(e).__name__})"
        return f"left: override {st.get('feed_override_enabled')}, G54 Z {_g54_z(st)}, switches {switches}"
    f = _finish(c, [("override", lambda: _override_free(c)), ("features", lambda: _save_features(ctx, c, switches0)),
                    ("g54", lambda: _short(c, "G10 L2 P1 Z0")), ("values", lambda: _plant(c, first))])
    if f["stopped"]:
        return {"case": case, "status": "FAIL", "detail": f"not restored — {f['stopped']}; done {f['done']}, "
                f"not done {f['left']}" + "".join(f"; {e}" for e in f["errors"]) + f"; {left()}"}
    errors = list(f["errors"])
    g54 = _g54_z(c.status)
    if g54 is None or abs(g54) > nc.SAME:
        errors.append(f"G54 Z not back on 0: {g54}")
    if errors:
        return {"case": case, "status": "FAIL", "detail": "; ".join(errors) + f"; {left()}"}
    return {"case": case, "status": "PASS",
            "detail": "aborted and standing, then the override free, the switches as first read, G54 Z0 and the "
                      "numbers as before — read back"}


def probe_cases():
    """F-PROBE.S3 on the real task: probe_z_minus_wco with #3030 = 0 writes
    G54 Z = the plate; started beyond the search depth it records no contact
    and sets nothing; a planted plate 1 mm off is refused. Then the same
    routine as the UI starts it — `probe_run` with the panel's job, its
    refusals, the hit and the miss (plan R380–R381, _probe_run). Every probe
    start from a confirmed free override (Codex R380 VM380-03). Every
    request of the case under its admission (_admitted_sends, Codex R383):
    a trip or a lost link received sends nothing more."""
    def step(ctx):
        with _admitted_sends(ctx["client"]):
            return _probe_steps(ctx)
    return ("probe", step)


def _probe_steps(ctx):
    """probe_cases' body, under the case's admission."""
    c, rows = ctx["client"], ctx.setdefault("rows", [])
    plate = ctx["plate"] = plate_from_hal(_hal_texts(ctx["ini"]))
    ctx["report"]["plate"] = plate
    _set_tool_length(c, PROBE_TOOL, PROBE_L0)
    for line in ("G54", "G92.1", "G10 L2 P1 X0 Y0 Z0"):
        _short(c, line)
    _probe_tool(c)
    shipped = _vars(c, PROBE_VARS)
    probe_vars = {**shipped, 3030: 0}

    def probe_from(case, over, plant=()):
        # the position, the free override, THEN the plant and its
        # read-back — no mdi between that read-back and the job (R381)
        _over_plate(c, plate, over)
        _override_free(c)
        for line in plant:
            _short(c, line)
        if plant and _read_params(c, [5070])[5070] != 0:
            raise Refused(f"{case}: #5070 not planted 0")
        before = _g54_z(c.status)
        try:
            r = _probe_job(c, case, "mdi", {"text": "O<probe_z_minus_wco> CALL",
                                            "vars": {str(k): v for k, v in probe_vars.items()}})
        except Exception:
            # every exit of a start ends in the finish (Codex R382 VM-I22)
            rows.append(_finish_row(f"{case}.finish", _finish(c, [])))
            raise
        if r["error"]:
            # the wait failed: nothing read — abort and standstill first
            rows.extend([nc.eval_wait_failed(case, r["error"]), r["start"],
                         _finish_row(f"{case}.finish", _finish(c, []))])
            raise Refused(f"{case}: {r['error']}")
        p = _read_params(c, [5070, 5063])
        return p[5070], before, _g54_z(c.status), r

    contact, _, g54, r = probe_from("probe-z", PROBE_OVER)
    hit = nc.eval_probe_z("probe-z", contact, g54, expected=plate["z"], errors=r["errors"])
    hit["vars_sent"] = {str(k): v for k, v in probe_vars.items()}
    # the same measurement against a plate planted 1 mm off: refused only
    # because of the plant — it passed against the true one (R292 FI-I27)
    planted = nc.eval_probe_z("probe-z", contact, g54, expected=plate["z"] + 1, errors=r["errors"])
    rows += [hit, nc.counter("probe-z.counter-plate-1", planted, hit), r["start"]]
    # a G38.2 ending without contact aborts the routine and leaves #5070
    # as the LAST probe wrote it — 1 from the hit (live run 2026-11-05):
    # planted 0 and read back, its read after the miss is evidence again
    contact, before, after, r = probe_from("probe-z-miss", MISS_OVER, plant=("G10 L2 P1 Z0", "#5070=0"))
    rows.append(nc.eval_probe_miss("probe-z-miss", contact, before, after, r["errors"]))
    rows[-1]["vars_read_back"] = {str(k): v for k, v in _vars(c, PROBE_VARS).items()}
    rows.append(r["start"])
    # the hand-over: the override free whatever the miss's abort left
    _override_free(c)
    _probe_run(ctx, c, plate, rows)
    return rows


# ── P2a (machine day F24): the re-parses a probe op causes ─────────────────
def _pb_program() -> str:
    """A program that runs the toolsetter routine, padded with a zig-zag so
    a full parse costs seconds (it is parsed, never run)."""
    lines = ["G21 G90 G94", f"T{MEASURED_TOOL} M600", "G0 X10 Y10"]
    lines += [f"G1 X{10 + (i % 2) * 50} Y{10 + (i % 400) * 0.25:.2f} F3000" for i in range(PB_PADDING)]
    return "\n".join(lines + ["M2"]) + "\n"


def _gateway_events_since(ctx, t_ns: int) -> "nc.TraceSlice":
    """THIS run's gateway trace records from the slice's beginning on, as an
    observation (nc.TraceSlice, Codex R431 MT-I17 B): a file not read, a
    damaged line after the slice began and this gateway's own
    `trace.write_lost` after it (Codex R432 MT-I18 A — a lost booking may be
    the op's last) are its problems — never dropped, so an unreadable or
    incomplete moment settles no owed read-back; the wait's bound refuses.

    The generations are walked in their PROVEN order, the oldest first,
    BEFORE anything is cut (Codex R433): the slice begins at the first record
    stamped at or after wall `t_ns`, and once begun it goes on through every
    newer generation — never re-derived per file from the wall clock (a wall
    step at a rotation would drop the newer file). A file read under two
    names (one inode) is a rotation during the read: the order is not
    proven, the observation is incomplete."""
    pid = ctx.get("gateway_pid") or ctx.setdefault("gateway_pid", _gateway_pid(ctx))
    files, errors = _trace_files(ctx["run"] / "logs")
    problems = list(errors)
    seen: dict = {}
    for name, ino, _data in files:
        if ino in seen:
            problems.append(f"the trace rotated while it was read ({seen[ino]} and {name} are one file)")
        seen[ino] = name
    out: list = []
    inside = False
    for name, _ino, data in sorted(files, key=lambda f: -nc._generation(f[0])):   # the oldest first
        damaged, lost = 0, 0
        for line in data.split(b"\n")[:-1]:     # after the last newline: a line still being written
            try:
                e = json.loads(line)
            except ValueError:
                e = None
            if not isinstance(e, dict):
                damaged += inside
                continue
            if not inside and (e.get("t_wall_ns") or 0) >= t_ns:
                inside = True
            if not inside:
                continue
            if e.get("pid") == pid:
                out.append(e)
                if e.get("tag") == "trace.write_lost":
                    lost += int(e.get("count") or 1)
        if damaged:
            problems.append(f"{name}: {damaged} damaged line(s)")
        if lost:
            problems.append(f"{name}: the gateway lost {lost} trace record(s)")
    return nc.TraceSlice(out, problems)


def _pb_quiet(c, case: str, owed=None) -> float:
    """Wait until the last op owes nothing (`owed()` — its read-back or the
    hold for it ended, PROVEN by a readable trace: an unreadable, damaged or
    empty observation keeps it owed, Codex R430/R431 MT-I17; re-read every
    PB_OWED_EVERY_S) and
    then no parse has run for PB_QUIET_S (the status carries
    `preview_refresh` while one runs): a parse the ended read-back causes
    falls inside. The seconds waited. Refused past PB_QUIET_MAX_S — a
    read-back or a parse that never ends is no measure."""
    t0 = time.monotonic()
    quiet_since = None
    owed_now, owed_at = (owed() if owed else None), t0
    while True:
        now = time.monotonic()
        if owed and owed_now and now - owed_at >= PB_OWED_EVERY_S:
            owed_now, owed_at = owed(), now
        # the parse in flight is the envelope's (live_session.preview_refresh —
        # it never was in `data`: before P2b this read saw no parse at all)
        if owed_now or c.preview_refresh:
            quiet_since = None
        elif quiet_since is None:
            quiet_since = now
        elif now - quiet_since >= PB_QUIET_S:
            return round(now - t0, 1)
        if now - t0 > PB_QUIET_MAX_S:
            raise Refused(f"{case}: {owed_now or 'a parse still ran'} after {PB_QUIET_MAX_S:g} s")
        time.sleep(0.1)


def parse_basis_cases():
    """P2a's measure on the real task (plan R427 Teil 2): with a program
    loaded that runs the routine, three probe-z ops through the panel's
    `probe_run` with unchanged values —
    the toolsetter re-parses they cause (the base: one per op, F24; P2a:
    none), every drift re-parse's priority, the quiet time after the ops."""
    def step(ctx):
        with _admitted_sends(ctx["client"]):
            return _parse_basis_steps(ctx)
    return ("parse-basis", step)


def _parse_basis_steps(ctx):
    c, rows = ctx["client"], ctx.setdefault("rows", [])
    plate = ctx["plate"] = plate_from_hal(_hal_texts(ctx["ini"]))
    ctx["report"]["plate"] = plate
    _set_tool_length(c, PROBE_TOOL, PROBE_L0)
    for line in ("G54", "G92.1", "G10 L2 P1 X0 Y0 Z0"):
        _short(c, line)
    _probe_tool(c)
    # the PANEL's path (Codex R427): `probe_run` with the panel's own job
    # (probe_panel_jobs.json, z_surface) — the machine day's entry, not an
    # mdi with vars
    job = panel_jobs()["z_surface"]["job"]
    payload = {"routine": job["routine"], "vars": dict(job["vars"])}
    ctx["report"]["parse_basis_job"] = payload

    def probe(case):
        _over_plate(c, plate, PROBE_OVER)
        _override_free(c)
        try:
            r = _probe_job(c, case, "probe_run", payload)
        except Exception:
            rows.append(_finish_row(f"{case}.finish", _finish(c, [])))
            raise
        if r["error"]:
            rows.extend([nc.eval_wait_failed(case, r["error"]), _finish_row(f"{case}.finish", _finish(c, []))])
            raise Refused(f"{case}: {r['error']}")
        return r

    path = _load_program(ctx, c, PB_FILE, _pb_program(), timeout=PB_QUIET_MAX_S)

    def owed_since(t_ns):
        """What the op begun at wall `t_ns` still owes, from THIS gateway's trace."""
        return lambda: nc.pb_owed(_gateway_events_since(ctx, t_ns))
    try:
        t_op = time.time_ns()
        probe("parse-basis-warm")          # the values applied once, then read back
        ctx["report"]["parse_basis_warm_quiet_s"] = _pb_quiet(c, "parse-basis-warm", owed_since(t_op))

        def three():
            t_last = time.time_ns()
            for i in range(3):
                t_last = time.time_ns()
                probe(f"parse-basis-{i + 1}")
            return _pb_quiet(c, "parse-basis", owed_since(t_last))
        quiet_s, window = _framed(ctx, c, "parse-basis", three)
        rows.append(nc.eval_parse_basis("parse-basis", window, ops=3, quiet_s=quiet_s))
        rows.append(nc.eval_parse_nice("parse-basis.nice", window))
    finally:
        c.request("unload_file")
    ctx["report"]["parse_basis_file"] = path.name
    return rows


# ── P2b (plan v4 "Nativ"): the lifetime of a calculation on the real task ──
#: a program long enough that an unload lands inside its parse (the parse
#: of PB_PADDING lines takes ~1-2 s on the VM; four times that)
P2B_FILE, P2B_PADDING = "native_p2b.ngc", 80000
#: after the parse's end: this long for a late spawn or publication
P2B_AFTER_S = 6.0
P2B_END_WAIT_S = 120.0
#: guard 8's read-back half: a toolsetter value an MDI writes (tool_min_dis,
#: #3104 — read by the routine, never by a motion of this run)
P2B_READBACK_KEY = 3104


def p2b_cases():
    """P2b-3 on the real task (plan v4 guards 8 and 9): an unload while the
    parse of a big program runs publishes nothing and starts nothing; with a
    program loaded that runs the routine, `tool_measure` (the panel's job)
    parses exactly once — after its action's observed end and the
    read-back, the basis confirmed."""
    def step(ctx):
        with _admitted_sends(ctx["client"]):
            return _p2b_steps(ctx)
    return ("p2b", step)


def _p2b_program(padding: int) -> str:
    lines = ["G21 G90 G94", f"T{MEASURED_TOOL} M600", "G0 X10 Y10"]
    lines += [f"G1 X{10 + (i % 2) * 50} Y{10 + (i % 400) * 0.25:.2f} F3000" for i in range(padding)]
    return "\n".join(lines + ["M2"]) + "\n"


def _job_routine(c, cmd, payload, declared=(), deadline=180.0):
    """ONE feature job (`tool_measure` …) to its END, as _routine does for
    an mdi: every tool change it raises served by the M6 helper."""
    from test_support import tool_change as tc
    changes = tc.ToolChanges(list(declared))

    def bounds():
        refusal = changes.precheck(c.status)
        if refusal:
            raise RuntimeError(f"{cmd}: {refusal}")
        return len(c.errors), len(c.frames), time.monotonic()
    reply, (seen, cursor, t0) = _when_free(c, cmd, before=bounds, **payload)
    end = tc.RoutineEnd(require_busy=True, grace=SHORT_GRACE)
    served = tc.serve(c, changes, end, deadline, cursor=cursor)
    return {"reply": reply, "t0": t0, "served": served, "errors": [(k, x) for _, k, x in c.errors[seen:]]}


def _p2b_steps(ctx):
    c, rows = ctx["client"], ctx.setdefault("rows", [])
    # (1) an unload while the parse of a big program runs (guard 9)
    path = ctx["config"] / NC_FILES / P2B_FILE
    path.write_text(_p2b_program(P2B_PADDING))

    def unload_during():
        t_ns = time.time_ns()
        c.request("load_file", path=str(path))
        job, end = None, time.monotonic() + 30.0
        while job is None and time.monotonic() < end:
            pr = c.preview_refresh or {}
            if pr.get("file") == path.name and isinstance(pr.get("job"), int):
                job = pr["job"]
            else:
                time.sleep(0.02)
        if job is None:
            raise Refused("p2b-unload-during-parse: the load's parse was not seen running")
        c.request("unload_file")
        # the job's end in this gateway's trace, then a while for anything late
        end = time.monotonic() + P2B_END_WAIT_S
        while time.monotonic() < end:
            ev = _gateway_events_since(ctx, t_ns)
            if any(e.get("tag") in ("gcode.parse_cancelled", "gcode.parse_discarded", "gcode.publish")
                   and e.get("job") == job for e in ev):
                break
            time.sleep(0.2)
        time.sleep(P2B_AFTER_S)
        return job
    job, window = _framed(ctx, c, "p2b-unload-during-parse", unload_during)
    rows.append(nc.eval_unload_during_parse("p2b-unload-during-parse", window, job))
    ctx["report"]["p2b_unload_job"] = job

    # (2) tool_measure with a program loaded that runs the routine (guard 8)
    ts = {**_vars(c, TOOLSETTER_VARS), 3005: M600_SLOW}
    _save_toolsetter(ctx, c, ts)
    loaded = _load_program(ctx, c, PB_FILE, _pb_program(), timeout=PB_QUIET_MAX_S)
    _pb_quiet(c, "p2b-tool-measure-before")

    def owed_since(t_ns):
        return lambda: nc.pb_owed(_gateway_events_since(ctx, t_ns))

    def measure():
        t_ns = time.time_ns()
        r = _job_routine(c, "tool_measure", {"tool": MEASURED_TOOL}, declared=[MEASURED_TOOL])
        return r, _pb_quiet(c, "p2b-tool-measure", owed_since(t_ns))
    try:
        (r, quiet_s), window = _framed(ctx, c, "p2b-tool-measure", measure)
        rows.append(nc.eval_measure_parses_once("p2b-tool-measure", window, quiet_s))
        ctx["report"]["p2b_tool_measure"] = {"reply": r.get("reply"), "errors": r.get("errors"), "quiet_s": quiet_s}
    finally:
        c.request("unload_file")
    ctx["report"]["p2b_measure_file"] = loaded.name

    # (3) guard 8's read-back half (Codex R446): an MDI writing a toolsetter
    # value leaves the basis OPEN (assumed) — no artificial read-back in the
    # product; its own read-back confirms the new value, then exactly ONE
    # parse; the value is put back after the window
    key = P2B_READBACK_KEY
    _load_program(ctx, c, PB_FILE, _pb_program(), timeout=PB_QUIET_MAX_S)
    _pb_quiet(c, "p2b-readback-before")
    old = _vars(c, [key])[key]
    if old is None:
        raise Refused(f"p2b-readback-parse: #{key} has no value in the copy's parameter file")
    new = old + 1.0

    def write():
        t_ns = time.time_ns()
        _short(c, f"#{key}={new:.6f}")
        return _pb_quiet(c, "p2b-readback-parse", owed_since(t_ns))
    try:
        quiet_s, window = _framed(ctx, c, "p2b-readback-parse", write)
        rows.append(nc.eval_readback_parse("p2b-readback-parse", window, key))
        ctx["report"]["p2b_readback"] = {"key": key, "old": old, "new": new, "quiet_s": quiet_s}
    finally:
        t_ns = time.time_ns()
        _short(c, f"#{key}={old:.6f}")
        _pb_quiet(c, "p2b-readback-restore", owed_since(t_ns))
        ctx["report"]["p2b_readback_restored"] = _vars(c, [key])[key]
        c.request("unload_file")
    return rows


# ── P2b-1 acceptance (plan v4 "Vorher/Nachher-Lauf"): the model builds ─────
#: the machine day's load sequence on the VM sim: load → run with M600 →
#: tool change → load, a real page with the simulation on throughout
BC_FILE = "native_builds.ngc"
BC_PROGRAM = "\n".join(["G21 G90 G94", f"T{MEASURED_TOOL} M600", "G43", "G0 X100 Y100", "G0 Z-100",
                         "G1 X200 F3000", "G1 Y200", "G0 Z-80", "M2"]) + "\n"
BC_FIRST_S, BC_STEP_S, BC_QUIET_S = 600.0, 300.0, 6.0
BC_KINDS = ("browser.collision.sweep_start", "browser.collision.sweep_done", "browser.collision.sweep_cancelled",
            "browser.collision.sweep_failed", "browser.collision.model_built", "browser.collision.model_reused",
            "browser.collision.entry_start", "browser.collision.entry_done")


def _page_checks_settled(ctx, t_ns, timeout, case):
    """The page's collision checks since wall `t_ns` have settled: at least
    one finished, every started one ended, nothing new for BC_QUIET_S — from
    THIS gateway's trace (the page's telemetry). Bounded."""
    end, last_n, quiet_since = time.monotonic() + timeout, -1, None
    while time.monotonic() < end:
        ev = [e for e in _gateway_events_since(ctx, t_ns) if str(e.get("tag", "")).startswith("browser.collision.sweep")]
        starts = {e.get("id") for e in ev if e.get("tag") == "browser.collision.sweep_start"}
        ends = {e.get("id") for e in ev if e.get("tag") != "browser.collision.sweep_start"}
        done = any(e.get("tag") == "browser.collision.sweep_done" for e in ev)
        if len(ev) != last_n:
            last_n, quiet_since = len(ev), time.monotonic()
        elif done and starts <= ends and time.monotonic() - quiet_since >= BC_QUIET_S:
            return round(time.monotonic() - (end - timeout), 1)
        time.sleep(0.5)
    raise Refused(f"{case}: the page's checks did not settle in {timeout:g} s")


def builds_cases():
    """P2b-1's before/after measure on the VM sim (plan v4): a real page with
    the simulation on through load → run with M600 → tool change → load; the
    model builds per instance and model generation (the page's own words —
    the after tree) and by the tap's rule (a request with the bodies builds
    one model per shard it runs on — both trees), the main-thread windows
    late past 150 ms. Run once at the base commit and once at the head."""
    def step(ctx):
        with _admitted_sends(ctx["client"]):
            return _builds_steps(ctx)
    return ("p2b-builds", step)


def _builds_steps(ctx):
    c, rows = ctx["client"], ctx.setdefault("rows", [])
    from test_support import tool_change as tc
    _set_tool_length(c, PROBE_TOOL, PROBE_L0)
    ts = {**_vars(c, TOOLSETTER_VARS), 3005: M600_SLOW}
    _save_toolsetter(ctx, c, ts)
    proc = subprocess.Popen(["node", str(HERE / "test_support" / "build_count_probe.mjs"), str(ctx["tree"]),
                             "http://127.0.0.1:8000/"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
    marks, probe = {}, {}
    try:
        line = proc.stdout.readline() if proc.stdout else ""
        if '"ready"' not in line:
            ctx["report"]["p2b_builds_probe"] = line[:4000]
            raise Refused(f"p2b-builds: the page did not come up: {line[:300]}")

        def sequence():
            t_ns = marks["load1"] = time.time_ns()
            _load_program(ctx, c, BC_FILE, BC_PROGRAM, timeout=PB_QUIET_MAX_S)
            marks["load1_s"] = _page_checks_settled(ctx, t_ns, BC_FIRST_S, "p2b-builds.load")
            t_ns = marks["run"] = time.time_ns()
            changes = tc.ToolChanges([MEASURED_TOOL])
            _, (cursor, _err) = _when_free(c, "cycle_start", before=lambda: (len(c.frames), len(c.errors)))
            end = tc.RoutineEnd()
            tc.serve(c, changes, lambda t, st: end(t, st), TS_DEADLINE, cursor=cursor)
            marks["run_s"] = _page_checks_settled(ctx, t_ns, BC_STEP_S, "p2b-builds.run")
            t_ns = marks["tool"] = time.time_ns()
            _short(c, f"M61 Q{PROBE_TOOL} G43")
            marks["tool_s"] = _page_checks_settled(ctx, t_ns, BC_STEP_S, "p2b-builds.tool")
            t_ns = marks["load2"] = time.time_ns()
            _load_program(ctx, c, BC_FILE, BC_PROGRAM + "(again)\n", timeout=PB_QUIET_MAX_S)
            marks["load2_s"] = _page_checks_settled(ctx, t_ns, BC_STEP_S, "p2b-builds.load2")
        _, window = _framed(ctx, c, "p2b-builds", sequence)
    finally:
        try:
            # communicate() closes the probe's stdin itself — its end is the
            # probe's signal (a stdin closed here first made communicate()
            # raise "I/O operation on closed file", the tap lost)
            out, err = proc.communicate(timeout=60)
            lines = [ln for ln in out.splitlines() if ln.startswith("{")]
            probe = json.loads(lines[-1]) if lines else {"errors": [err[-600:]]}
        except Exception as e:  # noqa: BLE001 - the probe's end is reported, the run goes on to its restore
            proc.kill()
            probe = {"errors": [f"the probe did not end: {e}"]}
        c.request("unload_file")
    ctx["report"]["p2b_builds"] = {"marks": marks, "probe_errors": probe.get("errors"), "cores": (probe.get("tap") or {}).get("cores")}
    rows.append(nc.eval_build_count("p2b-builds", window, probe.get("tap"), marks))
    return rows


# ── Package G2 (Codex R326): the workpiece, the scan, the compensation ─────

def parse_signals(text: str) -> dict:
    """`halcmd show sig` → {signal: {"writers": [...], "readers": [...]}}."""
    sigs, cur = {}, None
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] in ("<==", "==>", "<=>") and cur is not None:
            sigs[cur]["writers" if parts[0] == "<==" else "readers"].append(parts[1])
        elif len(parts) == 3 and parts[0] in ("bit", "float", "s32", "u32", "s64", "u64", "port"):
            cur = parts[2]
            sigs[cur] = {"writers": [], "readers": []}
    return sigs


def surface_wiring() -> dict:
    """Signal → (its one writer, or None for none; the readers it must reach):
    the workpiece's chain, instance 1 and the whole probe path."""
    return {
        "sim-ts-x": ("joint.0.pos-fb", {"sim-toolsetter.0.x", "sim-toolsetter.1.x", "surf-dx.in0"}),
        "sim-ts-y": ("joint.1.pos-fb", {"sim-toolsetter.0.y", "sim-toolsetter.1.y", "surf-dy.in0"}),
        "sim-ts-z": ("joint.2.pos-fb", {"sim-toolsetter.0.z", "sim-toolsetter.1.z"}),
        "sim-ts-length": ("sim-toolsetter-feed.tool-length",
                          {"sim-toolsetter.0.tool-length", "sim-toolsetter.1.tool-length"}),
        "sim-ts-enable": ("sim-toolsetter-feed.enable", {"sim-toolsetter.0.enable", "sim-toolsetter.1.enable"}),
        "surf-dx": ("surf-dx.out", {"surf-dx2.in0", "surf-dx2.in1", "surf-tilt.in0"}),
        "surf-dy": ("surf-dy.out", {"surf-dy2.in0", "surf-dy2.in1", "surf-tilt.in1"}),
        "surf-dx2": ("surf-dx2.out", {"surf-curve.in0"}),
        "surf-dy2": ("surf-dy2.out", {"surf-curve.in1"}),
        "surf-tilt": ("surf-tilt.out", {"surf-z.in0"}),
        "surf-curve": ("surf-curve.out", {"surf-z.in1"}),
        "surf-height": ("surf-z.out", {"sim-toolsetter.1.plate-z"}),
        "probe-in": (None, {"sim-toolsetter.1.manual"}),
        "sim-ts-pass": ("sim-toolsetter.1.out", {"sim-toolsetter.0.manual"}),
        "probe-input": ("sim-toolsetter.0.out", {"motion.probe-input"}),
    }


def surface_constants(s: dict = nc.SURFACE) -> dict:
    """What the running HAL must hold for f = nc.surface_z — from the literal."""
    return {"surf-dx.offset": -s["cx"], "surf-dx.gain0": 1.0, "surf-dx.in1": 0.0,
            "surf-dy.offset": -s["cy"], "surf-dy.gain0": 1.0, "surf-dy.in1": 0.0,
            "surf-tilt.gain0": s["a"], "surf-tilt.gain1": s["b"], "surf-tilt.offset": 0.0,
            "surf-curve.gain0": -s["k"], "surf-curve.gain1": -s["k"], "surf-curve.offset": 0.0,
            "surf-z.gain0": 1.0, "surf-z.gain1": 1.0, "surf-z.offset": s["c"],
            "sim-toolsetter.1.plate-x": s["cx"], "sim-toolsetter.1.plate-y": s["cy"],
            "sim-toolsetter.1.radius": s["half"]}


def _hal_value(text: str):
    v = text.strip()
    if v in ("TRUE", "FALSE"):
        return v == "TRUE"
    try:
        return float(v)
    except ValueError:
        return None


def surface_fixture_problems(sigs: dict, functions: list, values: dict, length: float) -> list[str]:
    """The workpiece as the RUNNING HAL has it (Codex R326 Q326-2): every
    signal with its writer and readers, the thread order (the motion
    controller, the chain in its order, instance 1, instance 0), the
    constants equal to the literal, instance 1 fed the probe tool's length
    and enabled, the compensation without fade. Values alone prove no wiring."""
    problems = []
    for sig, (writer, readers) in surface_wiring().items():
        have = sigs.get(sig)
        if have is None:
            problems.append(f"signal {sig} missing")
            continue
        if have["writers"] != ([writer] if writer else []):
            problems.append(f"{sig} written by {have['writers']}, not {writer}")
        missing = readers - set(have["readers"])
        if missing:
            problems.append(f"{sig} does not reach {sorted(missing)}")
    order = ["motion-controller", *SURFACE_CHAIN, "sim-toolsetter.1", "sim-toolsetter.0"]
    idx = [functions.index(f) if f in functions else None for f in order]
    if None in idx:
        problems.append(f"not in the servo thread: {[f for f, i in zip(order, idx) if i is None]}")
    elif idx != sorted(idx):
        problems.append(f"servo thread order {[functions[i] for i in sorted(idx)]}, not {order}")
    for name, want in {**surface_constants(), "sim-toolsetter.1.tool-length": length,
                       "sim-toolsetter.1.enable": True, "compensation.fade-height": 0.0}.items():
        have = values.get(name)
        if isinstance(want, bool) or isinstance(have, bool):
            ok = have is want
        else:
            ok = isinstance(have, float) and abs(have - want) <= 1e-9
        if not ok:
            problems.append(f"{name} = {have}, not {want}")
    return problems


def _surface_fixture(ctx, length: float) -> dict:
    """The fixture check before the scan: read from the running HAL through
    the measurement's gate (show/getp only), recorded in the report; any
    problem ends the run before a probe moves."""
    from test_support import servo as sv
    gate = ctx["servo"].gate
    sigs = parse_signals(gate("show", "sig"))
    functions = sv.thread_of(gate("show", "thread"))["functions"]
    names = [*surface_constants(), "sim-toolsetter.1.tool-length", "sim-toolsetter.1.enable",
             "compensation.fade-height"]
    values = {n: _hal_value(gate("getp", n)) for n in names}
    problems = surface_fixture_problems(sigs, functions, values, length)
    record = {"signals": {s: sigs.get(s) for s in surface_wiring()}, "values": values,
              "thread": functions, "problems": problems,
              "latency": "the chain and both instances after the motion controller, instance 1 before 0: a "
                         "contact reaches motion.probe-input in the next servo period"}
    ctx["report"]["surface_fixture"] = record
    if problems:
        raise Refused("the workpiece fixture: " + "; ".join(problems))
    return record


def _limited(ctx):
    return _hal_value(ctx["servo"].gate("getp", "motion.eoffset-limited"))


def _comp_read(ctx, c, cond) -> dict:
    """A SETTLED reading from the frames received from now on (nc.settled_window
    with `cond`), or a reading marked not settled after SETTLE_DEADLINE —
    missing frames are never a standstill."""
    i0, end = len(c.frames), time.monotonic() + SETTLE_DEADLINE
    while time.monotonic() < end:
        if c.error:
            raise RuntimeError(c.error)
        win = nc.settled_window(c.frames[i0:], cond)
        if win:
            return {"settled": True, **_reading_of(win["status"]), "window_s": round(win["t_to"] - win["t_from"], 3),
                    "window": {"fields": win["frame_fields"], "frames": win["frames"]}, "limited": _limited(ctx)}
        time.sleep(0.05)
    return {"settled": False, "why": f"no settled window of {nc.SETTLE_S} s within {SETTLE_DEADLINE} s",
            **_reading_of(c.status)}


def _reading_of(st: dict) -> dict:
    """What a reading takes from its frame: the offset, the MEASURED joint
    X/Y/Z, the on/off state, the method, the map version."""
    jp = list(st.get("joint_pos") or [])[:3]
    jp += [None] * (3 - len(jp))
    return {"eoffset": st.get("eoffset_z"), "x": jp[0], "y": jp[1], "joint_z": jp[2],
            "enabled": st.get("eoffset_enabled"), "method": st.get("comp_method"),
            "version": st.get("comp_grid_version")}


def _comp_request(c, cmd, **kw):
    reply = _when_free(c, cmd, **kw)
    if not reply or reply.get("ok") is False:
        raise Refused(f"{cmd} {kw}: {reply}")


def _comp_off(ctx, c) -> dict:
    """Off and DRAINED: the enable confirmed off and the offset back to 0."""
    _comp_request(c, "set_compensation", enable=False)
    return _comp_read(ctx, c, lambda st: st.get("eoffset_enabled") is False
                      and nc._finite(st.get("eoffset_z")) and abs(st["eoffset_z"]) < nc.OFF_EOFFSET)


def _comp_on(ctx, c, method: str) -> dict:
    m = c.surface_map
    if not m:
        raise Refused("no surface map in the status to switch on")
    _comp_request(c, "set_compensation", enable=True, map=m["id"], earlier=m["earlier"])
    idx = nc.METHODS.index(method)
    return _comp_read(ctx, c, lambda st: st.get("eoffset_enabled") is True and st.get("comp_method") == idx)


def _comp_method(c, method: str) -> dict:
    """The method confirmed by the status AND its new map: compensation.py
    reloads on a method change (its grid version advances) — read before
    the offset may be (Codex R326). Returns the confirmation, `confirmed`
    False when it did not come within METHOD_CONFIRM_S."""
    idx, v0 = nc.METHODS.index(method), c.status.get("comp_grid_version")
    _comp_request(c, "set_compensation_method", method=idx)
    end = time.monotonic() + METHOD_CONFIRM_S
    while time.monotonic() < end:
        s = c.status
        if s.get("comp_method") == idx and nc._finite(s.get("comp_grid_version")) and s["comp_grid_version"] != v0:
            return {"confirmed": True, "method": idx, "version_before": v0, "version": s["comp_grid_version"]}
        time.sleep(0.05)
    s = c.status
    return {"confirmed": False, "method": s.get("comp_method"), "version_before": v0,
            "version": s.get("comp_grid_version")}


def _at(c, xy, feed=None):
    """To X/Y at program Z COMP_Z (G54 X/Y 0, G43 H99): Z first, then X/Y —
    each move only when it goes somewhere: a block without travel never
    shows busy and its end is never seen (live run 2026-11-06, `G0 Z12`
    already at Z12 waited out its 60 s). The control point's Z is the joint
    Z minus the external offset."""
    st = c.status
    jp = list(st.get("joint_pos") or [None] * 3)[:3]
    e = st.get("eoffset_z")
    control = nc.SURFACE_BASE + PROBE_L0 + COMP_Z
    if feed is None and not (nc._finite(jp[2], e) and abs(jp[2] - e - control) <= AT_TOL):
        _routine(c, f"G0 Z{COMP_Z:g}", deadline=60.0)
    if not (nc._finite(jp[0], jp[1]) and abs(jp[0] - xy[0]) <= AT_TOL and abs(jp[1] - xy[1]) <= AT_TOL):
        move = f"G1 X{xy[0]:g} Y{xy[1]:g} F{feed:g}" if feed else f"G0 X{xy[0]:g} Y{xy[1]:g}"
        _routine(c, move, deadline=60.0)


def _scan_points(path: Path):
    """The rows of the scan or the map as numbers (a word that is none stays
    None — the evaluator names it; `#` lines are the head); None if there is
    no file."""
    if not path.is_file():
        return None

    def num(w):
        try:
            return float(w)
        except ValueError:
            return None
    return [[num(w) for w in ln.split()] for ln in path.read_text().splitlines()
            if ln.strip() and not ln.startswith("#")]


def mapped_scipy(maps: str, read=lambda path: Path(path).read_text()) -> str:
    """The scipy a process has LOADED (Codex R327): the package its
    /proc/<pid>/maps maps its libraries from, the version in that package's
    version.py — one package, or it is named as not read."""
    import re
    roots = sorted({w[-1][:w[-1].index("/scipy/") + len("/scipy/")] for line in maps.splitlines()
                    if len(w := line.split()) >= 6 and "/scipy/" in w[-1]})
    if len(roots) != 1:
        return f"not read: scipy mapped from {roots or 'nowhere'}"
    m = re.search(r"^version\s*=\s*['\"]([^'\"]+)['\"]", read(roots[0] + "version.py"), re.M)
    return f"{m.group(1)} ({roots[0]})" if m else f"not read: no version in {roots[0]}version.py"


def _comp_python_versions(ctx) -> dict:
    """The scipy of the RUNNING compensation process, from what it mapped —
    beside the evaluator's (Codex R326 Q326-1, R327)."""
    out = {"evaluator": nc.scipy_version()}
    try:
        pids = subprocess.run(["pgrep", "-f", "compensation.py"], capture_output=True, text=True).stdout.split()
        if len(pids) != 1:
            raise RuntimeError(f"{len(pids)} compensation processes")
        out["compensation"] = mapped_scipy(Path(f"/proc/{pids[0]}/maps").read_text())
    except Exception as e:  # noqa: BLE001 — named in the report
        out["compensation"] = f"not read: {type(e).__name__}: {e}"
    return out


def surface_cases():
    """F-SURFACE.S2, F-OVERRIDE.S2c, F-COMP.S4 on the real task (Codex R326):
    the probe tool over the 3-axis workpiece, G54 Z at its base; the scan
    the panel's way; its file judged against the literal surface; the map's
    reload; the override locked through the scan; then the compensation:
    each method at Q, ON/OFF at A, ON after the XY move A → B and OFF at B.
    Cleanup on every path: compensation off and drained, the method back,
    G54 Z0, the override free. Every request of the case under its admission
    (_admitted_sends, Codex R383): a trip or a lost link received sends
    nothing more."""
    def step(ctx):
        with _admitted_sends(ctx["client"]):
            return _surface_steps(ctx)
    return ("surface", step)


def _surface_steps(ctx):
    """surface_cases' body, under the case's admission."""
    c, frames, rows = ctx["client"], ctx["frames"], ctx.setdefault("rows", [])
    _probe_tool(c)
    _set_tool_length(c, PROBE_TOOL, PROBE_L0)
    for line in ("G21", "G90", "G94", "G54", "G92.1", f"G10 L2 P1 X0 Y0 Z{nc.SURFACE_BASE:g} R0",
                 f"G43 H{PROBE_TOOL}"):
        _short(c, line)
    st = c.status
    basis = {"g5x_index": st.get("g5x_index"), "g5x_offset": st.get("g5x_offset"),
             "g92_offset": st.get("g92_offset"), "rotation_xy": st.get("rotation_xy"),
             "tool_offset_z": (st.get("tool_offset") or [None] * 3)[2], "eoffset_z": st.get("eoffset_z"),
             "eoffset_enabled": st.get("eoffset_enabled"), "comp_method": st.get("comp_method")}
    ctx["report"]["surface_basis"] = basis
    if (basis["g5x_index"] != 1 or not isinstance(basis["g5x_offset"], list)
            or any(not nc._finite(v) or abs(v) > nc.SAME for v in basis["g5x_offset"][:2])
            or abs(basis["g5x_offset"][2] - nc.SURFACE_BASE) > nc.SAME
            or any(abs(v) > nc.SAME for v in (basis["g92_offset"] or [1])[:3])
            or basis["rotation_xy"] not in (0, 0.0) or basis["tool_offset_z"] is None
            or abs(basis["tool_offset_z"] - PROBE_L0) > nc.SAME
            or basis["eoffset_enabled"] is not False or basis["eoffset_z"] is None
            or abs(basis["eoffset_z"]) >= nc.OFF_EOFFSET or basis["comp_method"] not in (0, 1, 2)):
        raise Refused(f"the scan's basis is not the planned one: {basis}")
    _surface_fixture(ctx, PROBE_L0)
    shipped = _vars(c, [3014])[3014]
    if shipped != PROBE_TOOL:
        raise Refused(f"the copy's probe tool #3014 is {shipped}, not T{PROBE_TOOL}")
    method0 = nc.METHODS[basis["comp_method"]]
    entry = panel_jobs()["surface_scan"]
    values = _job_values(entry)
    switches0 = _switches(ctx, c)
    first = _vars(c, sorted(values))
    ctx["report"]["surface_job"] = {"first": {str(k): v for k, v in first.items()}, "switches": switches0}
    failure = None
    try:
        if switches0.get("surfaceMap") is not True:
            raise Refused(f"the surface map is off before the scan: {switches0}")
        # the free override (Codex R380 VM380-03), then the plant P_s —
        # the snapshot after the refusal is the last read-back
        _override_free(c)
        _plant(c, SCAN_PLANT)
        s0 = _snapshot(c, sorted(values))
        _save_features(ctx, c, {**switches0, "surfaceMap": False})
        err, frame = _framed(ctx, c, "surface-scan.feature-off",
                             lambda: _refused(c, "surface_scan_run", vars=dict(entry["job"]["vars"])))
        s1 = _snapshot(c, sorted(values))
        rows.append(nc.combine("surface-scan.feature-off", {
            "reply": nc.eval_refusal_reply("reply", err, PROBE_RUN_TEXT["surface-off"]),
            "window": nc.eval_no_job_window("window", frame, off_cmd="surface_scan_run"),
            "state": nc.eval_unchanged("state", s0, s1)}))
        _save_features(ctx, c, switches0)
        _scan_and_compensate(ctx, c, frames, method0, rows, entry)
    except Exception as e:  # noqa: BLE001 — the cleanup first, then the step ends with its rows
        failure = e
    cleanup = _surface_cleanup(ctx, c, method0, switches0, first)
    ctx["report"]["surface_cleanup"] = cleanup
    if failure is not None:
        raise StepFailed(rows, f"{type(failure).__name__}: {failure}") from failure
    if cleanup.get("error"):
        raise StepFailed(rows, f"the surface cleanup: {cleanup['error']}")
    return rows


def _surface_cleanup(ctx, c, method0, switches0=None, first=None) -> dict:
    """Every path through _finish (Codex R382 VM-I23 — the same admission as
    the probe case's restore): abort and standstill first; then, still
    connected, no trip, standing — judged again after every wait and step —
    off and drained, the method back, G54 Z0, the override free, the
    switches as first read and the scan's numbers as before the plant (plan
    R381), each read back. A lost admission does nothing more and names
    what is left; a failure is named (and ends the step)."""
    out, errors = {}, []
    f = _finish(c, [("off", lambda: _comp_off(ctx, c)),
                    ("method", lambda: c.status.get("comp_method") == nc.METHODS.index(method0)
                     or _comp_method(c, method0)),
                    ("g54", lambda: _short(c, "G10 L2 P1 Z0")),
                    ("override", lambda: _override_free(c)),
                    ("features", lambda: switches0 is None or _save_features(ctx, c, switches0)),
                    ("values", lambda: first is None or _plant(c, first))])
    for what in f["done"]:
        res = f["results"].get(what)
        out[what] = res if isinstance(res, dict) else "done"
    errors += f["errors"]
    st = c.status
    out["after"] = {"eoffset_enabled": st.get("eoffset_enabled"), "eoffset_z": st.get("eoffset_z"),
                    "comp_method": st.get("comp_method"), "g54_z": _g54_z(st),
                    "feed_override_enabled": st.get("feed_override_enabled")}
    if f["stopped"]:
        out["stopped"], out["left"] = f["stopped"], f["left"]
        out["error"] = "; ".join([f"not cleaned up — {f['stopped']}; done {f['done']}, not done {f['left']}"]
                                 + errors)
        return out
    if not (isinstance(out.get("off"), dict) and out["off"].get("settled")):
        errors.append(f"compensation not confirmed off and drained: {out.get('off')}")
    if st.get("comp_method") != nc.METHODS.index(method0):
        errors.append(f"the method not back on {method0}: {st.get('comp_method')}")
    if _g54_z(st) is None or abs(_g54_z(st)) > nc.SAME:
        errors.append(f"G54 Z not back on 0: {_g54_z(st)}")
    if st.get("feed_override_enabled") is not True:
        errors.append(f"the override not free: {st.get('feed_override_enabled')}")
    if errors:
        out["error"] = "; ".join(errors)
    return out


def _override_free(c) -> dict:
    """M50 P1, then its EFFECT: a status frame received after the block
    ended shows the override free within OVERRIDE_CONFIRM_S (Codex R327
    FI-I58 — a block that ended is no proof)."""
    _short(c, "M50 P1")
    i0, end = len(c.frames), time.monotonic() + OVERRIDE_CONFIRM_S
    while time.monotonic() < end:
        new = c.frames[i0:]
        if new and new[-1][1].get("feed_override_enabled") is True:
            return {"confirmed_at": new[-1][0]}
        time.sleep(0.05)
    raise RuntimeError(f"the override not confirmed free within {OVERRIDE_CONFIRM_S} s after M50 P1 "
                       f"(status {c.status.get('feed_override_enabled')})")


def _scan_and_compensate(ctx, c, frames, method0, rows: list, entry) -> None:
    """The scan — the panel's job through `surface_scan_run` (plan R381 Q-P1),
    its handler proven from the gateway's trace — and the compensation, each
    row appended to the step's own list as it is judged (kept on every
    path)."""
    import hashlib
    results, made = ctx["config"] / SCAN_FILE, ctx["config"] / MAP_FILE
    aside = []
    for old in (results, made):
        if old.exists():
            to = old.with_name(f"{old.stem}.before-{int(time.time())}.txt")
            old.rename(to)
            aside.append(str(to))
    v_before = c.status.get("comp_grid_version")
    job = entry["job"]
    values, line = _job_values(entry), _job_line(job)
    r, frame = _framed(ctx, c, "surface-scan.job",
                       lambda: _probe_job(c, "surface-scan", "surface_scan_run", {"vars": dict(job["vars"])},
                                          deadline=SCAN_DEADLINE))
    if r["error"]:
        # the wait failed: nothing read — the cleanup's finish (abort,
        # standstill) comes first (Codex R382 VM-I22)
        rows += [nc.combine("surface-scan.job", {
            "reply": nc.eval_job_reply("reply", r["reply"], line),
            "window": nc.eval_job_window("window", frame, "surface_scan_run", line, values),
            "end": nc.eval_wait_failed("end", r["error"]), "values": nc.not_read("values")}), r["start"]]
        raise Refused(f"surface-scan: {r['error']}")
    back = _vars(c, sorted(values))
    rows += [nc.combine("surface-scan.job", {
        "reply": nc.eval_job_reply("reply", r["reply"], line),
        "window": nc.eval_job_window("window", frame, "surface_scan_run", line, values),
        "values": nc.eval_values("values", back, values)}), r["start"]]
    points = _scan_points(results)
    text = results.read_bytes() if results.is_file() else None
    scan = nc.eval_surface_scan("surface-scan", points, r["errors"])
    planted_node = nc.eval_surface_scan("surface-scan", points, r["errors"],
                                        expect=lambda x, y: nc.surface_z(x, y) + (1.0 if (x, y) == COMP_A else 0.0))
    planted_swap = nc.eval_surface_scan("surface-scan", points, r["errors"], expect=lambda x, y: nc.surface_z(y, x))
    rows += [scan, nc.counter("surface-scan.counter-node+1", planted_node, scan),
             nc.counter("surface-scan.counter-xy-swapped", planted_swap, scan)]
    # the release window is waited for, then judged (as M600's)
    until = r["t_done"] + nc.RELEASE_WITHIN + 0.1
    while time.monotonic() < until and not any(t >= r["t_done"] and st.get("feed_override_enabled") is True
                                                for t, st in frames[-50:]):
        time.sleep(0.05)
    rows.append(nc.eval_override_lock("surface-override-lock", [f for f in frames if f[0] >= r["t0"]], r["t0"]))
    # the map: made by the gateway of the complete scan, shown in the status,
    # loaded by compensation.py
    end = time.monotonic() + MAP_RELOAD_S
    while time.monotonic() < end and (c.status.get("comp_grid_version") == v_before
                                      or c.surface_map is None):
        time.sleep(0.05)
    rows.append(nc.eval_map_made("surface-scan.map-file", points, _scan_points(made), c.surface_map))
    rows.append(nc.eval_map_reload("surface-scan.map", v_before, c.status.get("comp_grid_version")))
    ctx["report"]["surface_scan"] = {
        "file": str(results), "moved_aside": aside,
        "sha256": hashlib.sha256(text).hexdigest() if text is not None else None,
        "t0": r["t0"], "t_done": r["t_done"], "version_before": v_before,
        "version_after": c.status.get("comp_grid_version"), "vars": dict(job["vars"]),
        "python": _comp_python_versions(ctx)}
    if scan["status"] != "PASS":
        raise StepFailed(rows, f"the scan did not pass ({scan['detail']}) — no compensation on its map")
    _compensation(ctx, c, points, method0, rows)


class _Unconfirmed(Exception):
    """A precondition of the cases still to come not confirmed (Codex R327
    FI-I55): they are not measured — incomplete, the results so far kept."""

    def __init__(self, what: str, record: dict):
        super().__init__(what)
        self.what, self.record = what, record


METHOD_CASES = {"nearest": "comp-nearest", "linear": "comp-linear", "cubic": "comp-cubic"}
METHOD_COUNTERS = {"nearest": "comp-nearest.counter-linear", "linear": "comp-linear.counter-cubic",
                   "cubic": "comp-cubic.counter-nearest"}


def _drained(ctx, c, what: str) -> dict:
    r = _comp_off(ctx, c)
    if not r.get("settled"):
        raise _Unconfirmed(what, r)
    return r


def _compensation(ctx, c, points, method0, rows: list) -> None:
    """Each method at Q, ON/OFF at A, ON after the move A → B and OFF there.
    Every step's precondition CONFIRMED before the next command that relies
    on it — the method and its map before the enable, the drain before the
    next switch, a confirmed ON at A before the move with it on (Codex R327
    FI-I55); each reading at its MEASURED X/Y (FI-I56)."""
    near, far = (nc.point_z(points, *xy) for xy in COMP_EDGE)
    recorded = {"near": near, "far": far}
    refs = {m: nc.comp_reference(points, m, COMP_Q) for m in nc.METHODS}
    f_dev = nc.surface_z(*COMP_Q) - nc.SURFACE_BASE
    ctx["report"]["comp_refs"] = {"q": list(COMP_Q), "refs": refs, "recorded": recorded, "f_dev": f_dev}
    control = nc.SURFACE_BASE + PROBE_L0 + COMP_Z
    switches = ctx["report"]["comp_method_switches"] = []
    pending = [METHOD_CASES[m] for m in nc.METHODS] + ["comp-on-off", "comp-after-xy"]
    try:
        _at(c, COMP_Q)
        # every switch a CHANGE (each one reloads the map): the start method last
        for m in [m for m in nc.METHODS if m != method0] + [method0]:
            sw = {"to": m, **_comp_method(c, m)}
            switches.append(sw)
            if not sw["confirmed"]:
                raise _Unconfirmed(f"the method {m} and its reloaded map", sw)
            r = _comp_on(ctx, c, m)
            i = nc.METHODS.index(m)
            row = nc.eval_comp_method(METHOD_CASES[m], m, r, refs, recorded, f_dev, control, COMP_Q)
            planted = nc.eval_comp_method(METHOD_CASES[m], m, r, {**refs, m: refs[nc.METHODS[(i + 1) % 3]]},
                                          recorded, f_dev, control, COMP_Q)
            rows += [row, nc.counter(METHOD_COUNTERS[m], planted, row)]
            pending.remove(METHOD_CASES[m])
            _drained(ctx, c, f"the compensation off and drained after {m}")
        # ON/OFF in place at A, then ON again and the XY move to B, OFF at B
        z_a, z_b = nc.point_z(points, *COMP_A), nc.point_z(points, *COMP_B)
        gap_on = COMP_Z
        gap_off = {xy: COMP_Z - (nc.surface_z(*xy) - nc.SURFACE_BASE) for xy in (COMP_A, COMP_B)}
        _at(c, COMP_A)
        a_on_r = _comp_on(ctx, c, method0)
        a_off_r = _comp_off(ctx, c)
        a_on = nc.eval_comp_reading("comp-on-off", a_on_r, True, z_a, gap_on, control, PROBE_L0, COMP_A)
        a_off = nc.eval_comp_reading("comp-on-off", a_off_r, False, z_a, gap_off[COMP_A], control, PROBE_L0, COMP_A)
        planted = nc.eval_comp_reading("comp-on-off", a_on_r, True, z_a, gap_on + 0.05, control, PROBE_L0, COMP_A)
        rows += [nc.eval_comp_pair("comp-on-off", a_on, a_off), nc.counter("comp-on-off.counter-gap+0.05", planted, a_on)]
        pending.remove("comp-on-off")
        if not a_off_r.get("settled"):
            raise _Unconfirmed("the compensation off and drained at A", a_off_r)
        # the move is judged only after a CONFIRMED ON at A: else none is sent
        pre = nc.eval_comp_reading("comp-after-xy", _comp_on(ctx, c, method0), True, z_a, gap_on, control,
                                   PROBE_L0, COMP_A)
        if pre["status"] != "PASS":
            row = nc.eval_comp_pair("comp-after-xy", pre)
            row["detail"] = f"ON at A before the move: {row['detail']} — no move sent"
            rows.append(row)
            pending.remove("comp-after-xy")
            return
        _at(c, COMP_B, feed=COMP_FEED)
        idx = nc.METHODS.index(method0)
        b_on_r = _comp_read(ctx, c, lambda st: st.get("eoffset_enabled") is True and st.get("comp_method") == idx)
        b_off_r = _comp_off(ctx, c)
        b_on = nc.eval_comp_reading("comp-after-xy", b_on_r, True, z_b, gap_on, control, PROBE_L0, COMP_B)
        b_off = nc.eval_comp_reading("comp-after-xy", b_off_r, False, z_b, gap_off[COMP_B], control, PROBE_L0, COMP_B)
        frozen = nc.eval_comp_reading("comp-after-xy", b_on_r, True, z_a, gap_on, control, PROBE_L0, COMP_B)
        rows += [nc.eval_comp_pair("comp-after-xy", pre, b_on, b_off),
                 nc.counter("comp-after-xy.counter-frozen", frozen, b_on)]
        pending.remove("comp-after-xy")
    except _Unconfirmed as u:
        rows += [nc._row(case, "incomplete", f"{u.what} not confirmed — not measured", precondition=u.record)
                 for case in pending]


def m600_cases():
    """M600 measures the tool on the real task: T<n> M600 → the table length
    = L0 (read BEFORE) ± 0.002 and G43 applies it; during its measuring
    phase the status says the feed override is locked, free after
    (F-OVERRIDE.S2b); #3102 planted 1 mm off is refused; then the table
    length and #3102 are put back and read back (a reset that fails ends the
    run: the sim's physical length IS the table length)."""
    def step(ctx):
        c, frames, plate, rows = ctx["client"], ctx["frames"], ctx["plate"], ctx.setdefault("rows", [])
        tool = MEASURED_TOOL
        l0 = _tool_z(c, tool)
        if l0 is None:
            raise Refused(f"T{tool} has no row in the copy's table")
        ts = {**_vars(c, TOOLSETTER_VARS), 3005: M600_SLOW}
        if abs(ts[3102] - plate["z"]) > nc.SAME:
            raise Refused(f"#3102 {ts[3102]} is not the plate {plate['z']} — the copy's setup differs")

        def measure(vars_):
            """T0 M600 then T1 M600 with `vars_`: each from another spindle
            tool; T1 from where the unload left the spindle (G30 — the top in
            the copy), the operator's own flow. Returns the call's and the
            end's joint positions too."""
            u = _routine(c, "T0 M600", vars=vars_, declared=[0], deadline=120.0,
                         extra=lambda st: st.get("tool_number") == 0)
            unload = (u, c.status.get("tool_number"), (c.status.get("tool_offset") or [None] * 3)[2])
            pre = c.status
            call = (list((pre.get("joint_pos") or [None] * 3)[:3]), pre.get("tool_number"),
                    (pre.get("tool_offset") or [None] * 3)[2])
            r = _routine(c, f"T{tool} M600", vars=vars_, declared=[tool], deadline=180.0,
                         extra=lambda st: st.get("tool_number") == tool)
            st = c.status
            end = list((st.get("joint_pos") or [None] * 3)[:3])
            return (unload, r, st.get("tool_table_z"), (st.get("tool_offset") or [None] * 3)[2],
                    st.get("tool_number"), call, end)

        unload, r, length, g43, _, call, end = measure(ts)
        rows.append(nc.eval_unload("m600-unload", unload[0]["served"], unload[1], unload[2]))
        row = nc.eval_m600("m600-t1", l0, length, g43, errors=r["errors"])
        row["table_on_disk"] = _tool_z(c, tool)
        rows.append(row)
        # the return (#3106 = 1): from the top with the longer T1, back at the
        # call's X/Y and Z still up; re-judged against a call planted 1 mm off
        # in X (Codex R307: the setting, the climb, the tool and its length shown)
        (cpos, ctool, coff), st_end = call, c.status
        ret = dict(errors=r["errors"], setting=ts.get(3106), call_tool=ctool, call_offset=coff, tool=tool,
                   end_tool=st_end.get("tool_number"), table=length, applied=g43)
        back = nc.eval_m600_return("m600-t1-return", cpos, end, M600_TOP_Z, **ret)
        planted = nc.eval_m600_return("m600-t1-return", [None if cpos[0] is None else cpos[0] + 1, *cpos[1:]],
                                      end, M600_TOP_Z, **ret)
        rows += [back, nc.counter("m600-t1-return.counter-x+1", planted, back)]
        # the release window is WAITED for (R292 FI-I26 B): a free frame at or
        # after the completion, or the window's end — then judged
        until = r["t_done"] + nc.RELEASE_WITHIN + 0.1
        while time.monotonic() < until and not any(t >= r["t_done"] and st.get("feed_override_enabled") is True
                                                    for t, st in frames[-50:]):
            time.sleep(0.05)
        rows.append(nc.eval_override_lock("m600-t1-override-lock", [f for f in frames if f[0] >= r["t0"]], r["t0"]))
        # the #3102 counter-probe: its OWN run, judged on its own (R292 FI-I27),
        # predicted from ITS base — the length the first measurement left,
        # which IS the sim's physical length (R293); L0 stays for the reset
        base_c = _tool_z(c, tool)
        _, rc, length_c, g43_c, tool_c, _, _ = measure({**ts, 3102: plate["z"] + 1})
        crow = nc.eval_m600_counter("m600-t1.counter-3102", base=base_c, true_3102=plate["z"],
                                    planted_3102=plate["z"] + 1, length=length_c, g43=g43_c, tool_after=tool_c,
                                    tool=tool, errors=rc["errors"])
        crow["l0"] = l0
        crow["table_on_disk"] = _tool_z(c, tool)
        rows.append(crow)
        # the reset, read back: the table length, #3102, the applied offset
        _set_tool_length(c, tool, l0)
        _when_free(c, "set_params", sets={"toolsetter": {"3102": plate["z"]}})
        back = _vars(c, [3102])[3102]
        if back is None or abs(back - plate["z"]) > nc.SAME:
            raise Refused(f"#3102 not put back: {back}")
        _short(c, f"G43 H{tool}")
        off = (c.status.get("tool_offset") or [None] * 3)[2]
        if off is None or abs(off - l0) > nc.SAME:
            raise Refused(f"T{tool}'s offset not put back: {off}")
        return rows
    return ("m600", step)


def m6_hold_case():
    """F-TOOLCHANGE.S2 on the real task: M6 waits for the explicit
    confirmation — held 5 s, every 20 Hz sample with the request open, the
    interpreter not idle, the spindle tool unchanged — and goes on with the
    new tool (the UI's tool_change: its G43 applies the new length)."""
    def step(ctx):
        from test_support import tool_change as tc
        c = ctx["client"]
        changes = tc.ToolChanges([PROBE_TOOL], hold_s=HOLD_S)
        refusal = changes.precheck(c.status)
        if refusal:
            raise RuntimeError(f"m6-hold: {refusal}")
        before = c.status.get("tool_number")
        cursor = len(c.frames)
        c.request("tool_change", tool_number=PROBE_TOOL)
        end = tc.RoutineEnd()
        try:
            tc.serve(c, changes, lambda t, st: end(t, st) and st.get("tool_number") == PROBE_TOOL, M6_DEADLINE,
                     cursor=cursor)
        except tc.ToolChangeError as e:
            # the run ends either way; the ROW says whether a frame disproved
            # the hold or the frames never showed it (R293 FI-I24)
            status = "incomplete" if e.cause == "unobserved" else "FAIL"
            raise StepFailed([{"case": "m6-hold", "status": status, "detail": str(e), "cause": e.cause,
                               "holds": changes.holds}], f"the M6 sequence ended: {e}") from None
        st = c.status
        return [nc.eval_m6_hold("m6-hold", changes.holds, before, st.get("tool_number"),
                                (st.get("tool_offset") or [None] * 3)[2], PROBE_TOOL, PROBE_L0, HOLD_S)]
    return ("m6-hold", step)


def ts_sync_cases():
    """P2 on the real task (Codex R308–R309): the toolsetter section saved
    with the machine OFF (the live red case — the form sends nothing then)
    reaches the interpreter at the PROGRAM start: Cycle Start's sync writes
    it before AUTO, and the program's T1 M600 measures with it — L0 (the
    table before) + |new #3102| − |old|, ± M600_TOL at #3005 = 20; only the
    new basis passes, an NML error is a FAIL; a counter re-judges it against
    the old basis. The booking this connection received says what the form
    projects (old #3102 before, every key the section's number after); a
    second start with the same section writes nothing. Put back: T1's length
    (the sim's physical one), the section, #3102, the applied offset."""
    def step(ctx):
        from test_support import tool_change as tc
        c, plate, rows = ctx["client"], ctx["plate"], ctx.setdefault("rows", [])
        tool = MEASURED_TOOL
        l0 = _tool_z(c, tool)
        if l0 is None:
            raise Refused(f"T{tool} has no row in the copy's table")
        ts = {**_vars(c, TOOLSETTER_VARS), 3005: M600_SLOW}
        if abs(ts[3102] - plate["z"]) > nc.SAME:
            raise Refused(f"#3102 {ts[3102]} is not the plate {plate['z']} — the copy's setup differs")
        # the machine holds the copy's values (an MDI write, booked applied),
        # the server the same section
        _when_free(c, "set_params", sets={"toolsetter": {str(k): v for k, v in ts.items()}})
        prepared = _save_toolsetter(ctx, c, ts)
        new = {**ts, 3102: plate["z"] + 1}
        c.request("machine_off")
        _wait(c, lambda s: s.get("is_enabled") is False, 10, "machine off")
        values = _save_toolsetter(ctx, c, new)
        c.request("machine_on")
        _wait(c, lambda s: s.get("is_enabled") is True, 10, "machine on")
        if not all(c.status.get("homed_joints") or [False]):
            c.request("home_all")
            _wait(c, lambda s: all(s.get("homed_joints") or [False]) and s.get("inpos"), 60, "homed again")
        before = _vars(c, [3102])[3102]
        _load_program(ctx, c, TS_FILE, TS_PROGRAM)
        changes = tc.ToolChanges([tool])
        refusal = changes.precheck(c.status)
        if refusal:
            raise RuntimeError(f"ts-sync: {refusal}")
        booking_before = c.toolsetter_booking
        # the observation bounds of the ACCEPTED start (FI-I37, R312 FI-I44)
        reply, (cursor, err_from) = _when_free(c, "cycle_start", before=lambda: (len(c.frames), len(c.errors)))
        end = tc.RoutineEnd()
        tc.serve(c, changes, lambda t, st: end(t, st) and st.get("tool_number") == tool, TS_DEADLINE, cursor=cursor)
        st = c.status
        length, g43 = st.get("tool_table_z"), (st.get("tool_offset") or [None] * 3)[2]
        errors = [(k, x) for _, k, x in c.errors[err_from:]]
        after = _vars(c, [3102])[3102]
        note = (reply or {}).get("toolsetter")

        def judge(new_3102):
            return nc.eval_ts_sync("ts-sync-program-m600", l0, ts[3102], new_3102, length, g43, note, before, after,
                                   errors=errors)
        row = judge(new[3102])
        rows += [row, nc.counter("ts-sync-program-m600.counter-old-basis", judge(ts[3102]), row),
                 nc.eval_ts_booking("ts-sync-booking", prepared, values, booking_before, c.toolsetter_booking,
                                    canon=_rules(ctx).canonical)]
        # the same section again: the named decision — nothing written; its
        # own attempt, its errors judged (R312 FI-I44)
        _load_program(ctx, c, TS_IDLE_FILE, TS_IDLE_PROGRAM)
        v0 = (c.toolsetter_booking or {}).get("version")
        reply, (cursor, err_from) = _when_free(c, "cycle_start", before=lambda: (len(c.frames), len(c.errors)))
        tc.serve(c, tc.ToolChanges([]), tc.RoutineEnd(require_busy=False, grace=SHORT_GRACE), 30.0, cursor=cursor)
        rows.append(nc.eval_ts_stable("ts-sync-stable", (reply or {}).get("toolsetter"), v0,
                                      (c.toolsetter_booking or {}).get("version"),
                                      errors=[(k, x) for _, k, x in c.errors[err_from:]]))
        # put back, read back
        _set_tool_length(c, tool, l0)
        _save_toolsetter(ctx, c, ts)
        _when_free(c, "set_params", sets={"toolsetter": {"3102": plate["z"]}})
        back = _vars(c, [3102])[3102]
        if back is None or abs(back - plate["z"]) > nc.SAME:
            raise Refused(f"#3102 not put back: {back}")
        _short(c, f"G43 H{tool}")
        off = (c.status.get("tool_offset") or [None] * 3)[2]
        if off is None or abs(off - l0) > nc.SAME:
            raise Refused(f"T{tool}'s offset not put back: {off}")
        return rows
    return ("ts-sync", step)


def _with_outcome(row: dict, outcome: dict | None) -> dict:
    """The attempt's outcome in its line's row: a known refusal or
    contradiction makes it a FAIL, a missing observation incomplete — a FAIL
    the evaluator found stays one; the cause is kept (R295 FI-I31)."""
    if not outcome:
        return row
    if row["status"] == "FAIL":
        return {**row, "cause": outcome["cause"], "detail": f"{row['detail']}; {outcome['detail']}"}
    return {**row, "status": outcome["status"], "cause": outcome["cause"],
            "detail": f"{outcome['detail']}; {row['detail']}"}


def rfl_cases():
    """F-RFL.S3 on the real task (Codex R292 FI292-01): EIN auto_run as the
    UI sends it — the loaded file, its published version and source (checked
    against the run's own hash of what it wrote), line 7 with the
    pre-measurement of T1 (the one change declared), the spindle's set
    value, the entry G54/G21. Judged on the frames RECEIVED: the witness (the
    first motion of the program itself is line 7, with its tool, length and
    spindle), line 7's end and the program's, no earlier line in what was
    seen, the start point (incomplete until step 2c), the L+1 counter."""
    def step(ctx):
        import hashlib
        from test_support import live_session as ls
        from test_support import tool_change as tc
        c, frames, rows = ctx["client"], ctx["frames"], ctx.setdefault("rows", [])
        tool = MEASURED_TOOL
        l0 = _tool_z(c, tool)
        if l0 is None:
            raise Refused(f"T{tool} has no row in the copy's table")
        ts = {**_vars(c, TOOLSETTER_VARS), 3005: M600_SLOW}
        # the dialog's values must be the server's section (P2): saved first
        _save_toolsetter(ctx, c, ts)
        for line in ("G54", "G92.1", "G10 L2 P1 X0 Y0 Z0"):
            _short(c, line)
        path = ctx["config"] / NC_FILES / RFL_FILE
        path.write_text(RFL_PROGRAM)
        digest = hashlib.sha256(RFL_PROGRAM.encode()).hexdigest()
        c.request("load_file", path=str(path))
        end = time.monotonic() + 60
        while not (c.preview_origin and c.preview_origin.get("source") == digest
                   and Path(str(c.preview_origin.get("file"))).resolve() == path.resolve()):
            if time.monotonic() > end:
                raise Refused(f"the published origin is not the program written: {c.preview_origin}")
            time.sleep(0.1)
        origin = dict(c.preview_origin)
        ctx["report"]["rfl_origin"] = {"file": origin["file"], "version": origin["version"], "source": digest,
                                       "before": {k: c.status.get(k) for k in ("tool_number", "joint_pos")}}
        changes = tc.ToolChanges([tool])
        refusal = changes.precheck(c.status)
        if refusal:
            raise RuntimeError(f"run from line: {refusal}")
        cursor, hist_from, err_from = len(c.frames), len(c.rfl_history), len(c.errors)
        # the servo stream of the whole attempt: the start point (2c-b, Codex
        # R309–R310) is judged from it, attributed by the texts' line sets
        with (_section(ctx, "rfl") if "servo" in ctx else _no_section()) as box:
            # ONE outcome of the attempt from the auto_run on (R295 FI-I31): a
            # known refusal or contradiction, an observed failure, a missing
            # observation — carried into the line's row on every path
            outcome = None
            try:
                c.start_program("auto_run", line=RFL_LINE, file=origin["file"], version=origin["version"],
                          source=origin["source"], program_id=origin.get("program_id"), spindle_dir="forward", spindle_speed=int(RFL_SPEED), pre_tool=tool,
                          probe_vars={str(k): v for k, v in ts.items()}, safe_z=True, entry_x=RFL_ENTRY[0],
                          entry_y=RFL_ENTRY[1], entry_wcs="G54", entry_units="G21")
            except ls.Refused as e:
                outcome = {"status": "FAIL", "cause": "refused", "detail": f"auto_run refused: {e}"}
            except (ls.NoReply, ls.TransportLost) as e:
                # no answer or a lost transport is no refusal (R296 FI-I31 A/B)
                outcome = {"status": "incomplete", "cause": "unobserved", "detail": f"auto_run not answered: {e}"}
            seen = {"program": False}

            def ran(st):
                seen["program"] = seen["program"] or (st.get("task_mode") == nc.MODE_AUTO and st.get("call_level") == 0
                                                      and isinstance(st.get("motion_line"), int)
                                                      and st["motion_line"] >= RFL_LINE)
                return seen["program"]

            def failed_phase():
                return next((p for _, p in c.rfl_history[hist_from:] if nc.rfl_failed(p)), None)

            def known_failure():
                return failed_phase() is not None or nc._failures([(k, x) for _, k, x in c.errors[err_from:]])
            routine_end = tc.RoutineEnd()

            def done(t, st):
                effect, end = ran(st), routine_end(t, st)
                # a known failure of THIS attempt ends it once idle — no program
                # witness is waited for (R294/R295 FI-I31)
                if known_failure() and st.get("interp_state") == 1:
                    return True
                return end and effect
            if outcome is None:
                try:
                    tc.serve(c, changes, done, RFL_DEADLINE, cursor=cursor)
                except tc.ToolChangeError as e:
                    outcome = {"status": "incomplete" if e.cause == "unobserved" else "FAIL", "cause": e.cause,
                               "detail": f"the attempt's tool changes ended: {e}"}
        # the rows on EVERY path, from what was received since this attempt began
        hist, run_frames = list(c.rfl_history[hist_from:]), frames[cursor:]
        errors = [(k, x) for _, k, x in c.errors[err_from:]]
        ctx["report"]["rfl_history"] = hist
        ctx["report"]["rfl_errors"] = errors
        common = dict(tool=tool, l0=l0, spindle_speed=RFL_SPEED, end_point=(200.0, None, RFL_SAFE_Z),
                      final=(200.0, 200.0, RFL_Z_END + l0), line_holds={1: RFL_ENTRY[1], 2: RFL_SAFE_Z},
                      errors=errors,
                      ended_at=changes.ended_at)
        line = _with_outcome(nc.eval_rfl_line("rfl-line", hist, run_frames, line=RFL_LINE, **common), outcome)
        planted = nc.eval_rfl_line("rfl-line", hist, run_frames, line=RFL_LINE + 1, **common)
        rows += [line, nc.counter("rfl-line.counter-line+1", planted, line),
                 nc.eval_rfl_no_earlier("rfl-no-earlier-line", hist, run_frames, line=RFL_LINE)]
        if "section" in box:
            from test_support import servo_cases as sc
            r_lines, sources, problem = sc.routine_sources(ctx["tree"], ROUTINE_TEXTS)
            sources = {**sources, "program": ctx["report"]["rfl_origin"]["source"]}
            judge = dict(line=RFL_LINE, safe_z=RFL_SAFE_Z, routine_lines=r_lines, sources=sources,
                         source_problem=problem, program_lines=frozenset(range(1, len(RFL_PROGRAM.splitlines()) + 1)))
            start = sc.eval_rfl_start_servo("rfl-start-point", box["section"], entry_xy=RFL_ENTRY, **judge)
            off = sc.eval_rfl_start_servo("rfl-start-point", box["section"],
                                          entry_xy=(RFL_ENTRY[0] + 1, RFL_ENTRY[1]), **judge)
            rows += [start, nc.counter("rfl-start-point.counter-entry-x+1", off, start)]
        else:
            rows.append(nc.eval_rfl_start_point("rfl-start-point", hist, run_frames, entry_xy=RFL_ENTRY))
        if "error" in box:
            why = outcome["detail"] if outcome is not None else "the attempt's own outcome stands in the rows"
            raise StepFailed(rows, f"the run from line ended: {why}; the servo measurement failed — {box['error']}")
        if outcome is not None or known_failure():
            # the instance goes down; a gap stays a gap in the rows
            why = outcome["detail"] if outcome is not None else (
                f"phase {failed_phase().get('phase')}" if failed_phase() is not None else
                f"the attempt reported: {nc._failures(errors)[0]}")
            raise StepFailed(rows, f"the run from line ended: {why}")
        return rows
    return ("rfl", step)


class Helper:
    """A client in its own process (test_support/proto_client.py): it can be
    dropped or stopped alone. The token goes in its environment."""

    def __init__(self, ctx, session: str):
        import queue
        import threading
        token = (lt.ini_values(ctx["ini"].read_text()).get(("DISPLAY", "WEBUI_TOKEN")) or [""])[-1]
        self.session, self.lines = session, queue.Queue()
        self.proc = subprocess.Popen([sys.executable, "-I", str(HERE / "test_support" / "proto_client.py"), session],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1,
                                     env={**os.environ, "LCNC_NATIVE_TOKEN": token})
        threading.Thread(target=lambda: [self.lines.put(json.loads(x)) for x in self.proc.stdout], daemon=True).start()
        self.hello = self._read(30)

    @property
    def pid(self):
        return self.proc.pid

    def _read(self, timeout):
        import queue
        try:
            return self.lines.get(timeout=timeout)
        except queue.Empty:
            raise Refused(f"the helper {self.session} did not answer within {timeout} s") from None

    def request(self, cmd, timeout=40, **kw):
        self.proc.stdin.write(json.dumps({"op": "request", "cmd": cmd, "kw": kw}) + "\n")
        self.proc.stdin.flush()
        out = self._read(timeout)
        if "error" in out:
            raise Refused(f"helper {cmd}: {out['error']}")
        return out["reply"]

    def start_program(self, cmd, timeout=40, **kw):
        """A start from idle in the start question's protocol (proto_client
        op `start` → SimulatorClient.start_program)."""
        self.proc.stdin.write(json.dumps({"op": "start", "cmd": cmd, "kw": kw}) + "\n")
        self.proc.stdin.flush()
        out = self._read(timeout)
        if "error" in out:
            raise Refused(f"helper {cmd}: {out['error']}")
        return out["reply"]

    def when_free(self, cmd, **kw):
        """A write right after the previous program's abort: the gateway holds
        the start claim until its next status proof ("starting or running —
        wait") — asked again for CLAIM_WAIT_S, like _when_free; any other
        refusal ends it at once. A start goes through the start protocol."""
        end = time.monotonic() + CLAIM_WAIT_S
        while True:
            try:
                return self.start_program(cmd, **kw) if cmd in START_CMDS else self.request(cmd, **kw)
            except Refused as e:
                if "starting or running" not in str(e) or time.monotonic() >= end:
                    raise
                time.sleep(0.1)

    def drop(self):
        self.proc.stdin.write(json.dumps({"op": "drop"}) + "\n")
        self.proc.stdin.flush()
        return self._read(10)

    def end(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=10)


def _trace_events(ctx, pred) -> list:
    """The events of THIS run's gateway (its own log folder) that match."""
    out = []
    try:
        with (ctx["run"] / "logs" / "trace.ndjson").open() as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if pred(e):
                    out.append(e)
    except OSError:
        pass
    return out


def _trace_wait(ctx, pred, timeout):
    end = time.monotonic() + timeout
    while True:
        found = _trace_events(ctx, pred)
        if found or time.monotonic() > end:
            return found[0] if found else None
        time.sleep(0.1)


def _bind_helper(ctx, helper) -> int:
    """The helper's client id (plan Codex R314–R315): its hello asked for a
    resume with its own fresh session — unarmed, and exactly ONE
    session.resume_denied_no_match with that session in the trace."""
    if "error" in helper.hello or (helper.hello.get("reply") or {}).get("armed") is not False:
        raise Refused(f"the helper's hello is no fresh unarmed session: {helper.hello}")
    _trace_wait(ctx, lambda e: e.get("tag") == "session.resume_denied_no_match"
                and e.get("session_id") == helper.session, 5)
    found = _trace_events(ctx, lambda e: e.get("tag", "").startswith("session.")
                          and e.get("session_id") == helper.session)
    if len(found) != 1 or found[0].get("tag") != "session.resume_denied_no_match":
        raise Refused(f"the helper's session is not bound to one client: {[e.get('tag') for e in found]}")
    return found[0]["client_id"]


def disconnect_cases():
    """SYS-CONN.S4 on the real task (plan Codex R313–R316): a helper client
    A in its own process (bound to its client id by its resume hello) arms,
    loads and starts the program; then it goes away — `close`: it drops its
    connection (no abort, no disarm); `heartbeat`: A2 is stopped (trip.stop)
    until the gateway's heartbeat timeout. The gateway's own event for
    exactly that client id is read from the trace, THEN the mark W is set;
    the window after it is judged (eval_disconnect); then the run's client B
    aborts the program."""
    def step(ctx):
        from test_support import servo_cases as sc
        from test_support import trip as tp
        c, rows, state = ctx["client"], ctx.setdefault("rows", []), ctx["state"]
        lines = frozenset(range(1, len(DISC_PROGRAM.splitlines()) + 1))

        def save(_state):
            save_state(ctx)
        for kind, letter, case in (("close", "A", "disconnect-close"), ("heartbeat", "A2", "disconnect-heartbeat")):
            helper = Helper(ctx, f"native-{letter}-{ctx['run'].name}")
            rec, event, frames_after, w_mark = None, None, [], None
            try:
                cid = _bind_helper(ctx, helper)
                if helper.request("arm", armed=True).get("armed") is not True:
                    raise Refused(f"the helper {letter} did not arm")
                path = ctx["config"] / NC_FILES / DISC_FILE
                path.write_text(DISC_PROGRAM)
                loaded = helper.when_free("load_file", path=str(path))
                pid = (loaded or {}).get("program_id")
                if not pid:
                    raise Refused(f"the load named no program identity: {loaded}")
                import hashlib
                digest = hashlib.sha256(DISC_PROGRAM.encode()).hexdigest()
                # THIS load's publication (2026-12-13): the second case loads the path
                # the first one loaded, so its digest is published already — B waits for
                # the load's own identity in the status AND in the publication, and the
                # start names it (the helper's frames may not hold it yet: the identity
                # of a same-path reload exists from the first poll pass after the open's
                # own status, and an `unchecked` consent binds only to a named program)
                _wait(c, lambda s: s.get("program_id") == pid
                      and (c.preview_origin or {}).get("program_id") == pid
                      and (c.preview_origin or {}).get("source") == digest, 60, "the program published")
                with _section(ctx, case) as box:
                    helper.when_free("cycle_start", program_id=pid)
                    _wait(c, lambda s: s.get("interp_state") not in (None, sc.INTERP_IDLE), 10, "the program runs")
                    time.sleep(1.0)
                    if kind == "close":
                        helper.drop()
                        tag = "ws.disconnect"
                    else:
                        rec = tp.stop(state, save, helper.pid, f"the helper client {letter}")
                        tag = "safety.hb_stall_disarmed"
                    event = _trace_wait(ctx, lambda e: e.get("tag") == tag and e.get("client_id") == cid,
                                        DISC_EVENT_S[kind])
                    if event is not None:
                        w_mark = ctx["servo"].phase(box["attempt"], 1)
                        i_f = len(c.frames)
                        time.sleep(DISC_WINDOW_S)
                        frames_after = list(c.frames[i_f:])
                sec = box.get("section") or {"samples": [], "problems": [box.get("error") or "no section"]}
                rows.append(sc.eval_disconnect(case, sec, w_mark, event, frames_after, lines))
                _servo_failed(box, rows, case)
            except Refused as e:
                rows.append({"case": case, "status": "incomplete", "detail": f"not judged: {e}"})
            finally:
                # B ends the program on every path, then the stopped helper is continued
                c.request("abort")
                _wait(c, lambda s: s.get("interp_state") == sc.INTERP_IDLE and s.get("inpos"), 15, "B's abort")
                if rec is not None:
                    tp.cont(state, save, rec)
                if kind == "heartbeat" and helper.proc.poll() is None:
                    try:
                        helper.drop()
                    except Refused:
                        pass
                helper.end()
        return rows
    return ("disconnect", step)


def _gen_load(path: Path, mb: int) -> None:
    """perf_matrix.gen_gcode's random walk (seed 42) without its T13 M600:
    the load is the parse, a tool change only bends it."""
    import random
    rng = random.Random(42)
    with path.open("w") as f:
        f.write("G21 G90\nG0 X0 Y0 Z5\n")
        size, x, y = 0, 0.0, 0.0
        while size < mb * 1_000_000:
            x = (x + rng.random()) % 200
            y = (y + rng.random()) % 200
            line = f"G1 X{x:.3f} Y{y:.3f} Z-{rng.random():.3f} F1200\n"
            f.write(line)
            size += len(line)
        f.write("G0 Z5\nM2\n")


def _fetch_preview(token: str, version) -> dict:
    import hashlib
    import urllib.request
    req = urllib.request.Request(f"http://127.0.0.1:8000/preview?v={version}",
                                 headers={"X-Auth-Token": token, "Accept-Encoding": "gzip"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            body = r.read()
            served = r.headers.get("X-Preview-Version")
            return {"status": r.status, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(),
                    "version": int(served) if served and served.isdigit() else None}
    except Exception as e:  # noqa: BLE001 — named in the row
        return {"status": getattr(e, "code", None), "error": f"{type(e).__name__}: {e}"}


def clients_cases():
    """SYS-CONN.S1 on the real task (plan Codex R283, R313–R316): for N = 4,
    then 8, N unarmed protocol clients connect; in ONE section — before
    (≥ 1 s), the window from the load to the last fetch + 5 s, after (≥ 1 s),
    split by the attempt's own marks — the run's client loads the big
    program, waits for its publication, and the N fetch /preview at once
    behind a barrier. eval_clients judges the heartbeat's edges across the
    window from the controller's periods."""
    def step(ctx):
        import hashlib
        import threading
        from test_support import servo_cases as sc
        from test_support.live_session import SimulatorClient
        c, rows = ctx["client"], ctx.setdefault("rows", [])
        token = (lt.ini_values(ctx["ini"].read_text()).get(("DISPLAY", "WEBUI_TOKEN")) or [""])[-1]
        for case, n in CLIENTS_N:
            path = ctx["config"] / NC_FILES / f"native_load_{n}.ngc"
            _gen_load(path, CLIENTS_MB)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            clients, hellos, results, published = [], [], [None] * n, {"ok": False}
            try:
                for i in range(n):
                    cl = SimulatorClient(token, session=f"native-load-{n}-{i}-{ctx['run'].name}", auto_confirm=False)
                    clients.append(cl)
                    cl.start(arm=False)
                    hellos.append({k: v for k, v in cl.hello_reply.items() if k != "conn_key"})
                with _section(ctx, case) as box:
                    time.sleep(CLIENTS_PRE_S)
                    w1 = ctx["servo"].phase(box["attempt"], 1)
                    c.request("load_file", path=str(path))
                    _wait(c, lambda s: (c.preview_origin or {}).get("source") == digest and Path(
                        str((c.preview_origin or {}).get("file"))).resolve() == path.resolve(),
                        CLIENTS_PUBLISH_S, f"{path.name} published")
                    published = {"ok": True, "file": path.name, "source": digest,
                                  "version": c.preview_origin.get("version")}
                    barrier = threading.Barrier(n)

                    def fetch(i):
                        barrier.wait(timeout=30)
                        results[i] = _fetch_preview(token, published["version"])
                    threads = [threading.Thread(target=fetch, args=(i,)) for i in range(n)]
                    for t in threads:
                        t.start()
                    for t in threads:
                        t.join(timeout=150)
                    time.sleep(CLIENTS_TAIL_S)
                    w2 = ctx["servo"].phase(box["attempt"], 2)
                    time.sleep(CLIENTS_POST_S)
                sec = box.get("section") or {"samples": [], "problems": [box.get("error") or "no section"]}
                rows.append(sc.eval_clients(case, sec, w1, w2, n, hellos, [r or {} for r in results], published))
                _servo_failed(box, rows, case)
            finally:
                for cl in clients:
                    cl.drop()            # unarmed watchers: no abort, no disarm
        return rows
    return ("clients", step)


# ── The central Abort's natives (plan v1 §10 N8/N9 + v2 §9; Codex R505/R506,
#    R514 Part 2). Case ids LITERAL (the binder finds them in this file). ──
ABORT_CASES = ("abort-n8-other-queue", "abort-n8-after-is-new", "abort-n9-m6-pending", "abort-n9-probe",
               # the joint head (start message × central Abort, Codex R526): an Abort after a CONFIRMED start
               "abort-n9-rfl-measuring", "abort-n9-rfl-running", "abort-n9-m6-confirmed")
ABORT_START = (300.0, 300.0, -50.0)      # G53, inner: X has 300 mm to its target
ABORT_TARGET_X = 600.0                   # B's victim MDI: a long G1 toward it
# read_g30s queued ahead of the victim (each a task_plan_synch): with the one in
# flight and the victim it stays under the connection's queue cap
# (_WS_CMD_QUEUE_MAX 32 non-stops) — the first run's 40 overfilled it: the cap
# refused the victim BEFORE the Abort (a harness error, 2026-11-28)
ABORT_READS = 20
ABORT_AFTER_S = 2.0                      # the window after A's Abort


def _samples_between(sec, m1, m2=None) -> list:
    """The servo samples from the phase mark m1 (incl.) to m2 (excl.; None:
    to the section's end). Marks are column MARK_INDEX of every sample."""
    from test_support import servo as sv
    out, on = [], False
    for _t, _n, vals in sec["samples"]:
        mk = vals[sv.MARK_INDEX]
        if mk == m1:
            on = True
        if m2 is not None and mk == m2:
            break
        if on:
            out.append(vals)
    return out


def abort_cases():
    """N8: B's MDI queued behind its own read_g30s when A's Abort ARRIVES is
    dropped — superseded by its req_id, never at the interpreter: joint X,
    sampled every servo period from before A's press to 2 s after, never moves
    toward B's target; the gateway's own trace names B's dropped mdi. Then B's
    MDI sent AFTER the Abort runs (a new operation, no lock-out). N9: an
    Abort over a pending M6 (nobody confirms) and over a probe move ends them
    — no continuation afterwards (motion observed before the Abort, standing
    after; the M6 request gone, the program not resumed)."""
    def step(ctx):
        from test_support import servo as sv
        from test_support import servo_cases as sc
        from test_support.live_session import SimulatorClient
        c, rows = ctx["client"], ctx.setdefault("rows", [])
        token = (lt.ini_values(ctx["ini"].read_text()).get(("DISPLAY", "WEBUI_TOKEN")) or [""])[-1]
        j0, vz = sv.CHANNELS.index("joint.0.pos-fb"), sv.CHANNELS.index("joint.2.vel-cmd")
        # ── N8 ──
        _to(c, *ABORT_START)
        x0 = _pos(c.status, 0)
        # B's client id: the accept event that is new after B's connect
        ids_before = {e.get("client_id") for e in _trace_events(ctx, lambda e: e.get("tag") == "ws.connect.accept")}
        b = SimulatorClient(token, session=f"native-abort-b-{ctx['run'].name}", auto_confirm=False)
        try:
            b.start(arm=True)
            b_ids = sorted({e.get("client_id") for e in _trace_events(
                ctx, lambda e: e.get("tag") == "ws.connect.accept")} - ids_before - {None})
            b_id = b_ids[0] if len(b_ids) == 1 else None
            replies: list = []
            with _section(ctx, "abort-n8-other-queue") as box:
                # the phase mark BEFORE the burst: a halcmd round trip between
                # B's first reply and A's Abort would let the queue drain
                ctx["servo"].phase(box["attempt"], 1)
                for i in range(ABORT_READS):
                    b.send({"cmd": "read_g30", "req_id": f"n8-r{i}"})
                b.send({"cmd": "mdi", "text": f"G53 G1 X{ABORT_TARGET_X:g} F3000", "req_id": "n8-victim"})
                first = None
                end = time.monotonic() + 10
                while first is None and time.monotonic() < end:
                    try:
                        first = b.replies.get(timeout=0.5)
                        replies.append(first)
                    except Exception:  # noqa: BLE001 - queue.Empty
                        pass
                c.request("abort")
                ctx["servo"].phase(box["attempt"], 2)
                time.sleep(ABORT_AFTER_S)
                while True:
                    try:
                        replies.append(b.replies.get(timeout=0.2))
                    except Exception:  # noqa: BLE001 - queue.Empty
                        break
            sec = box.get("section") or {"samples": []}
            victim = [r for r in replies if r.get("req_id") == "n8-victim"]
            xs = [vals[j0] for _t, _n, vals in sec["samples"]]
            towards = max(xs) - x0 if xs else None
            sup = _trace_events(ctx, lambda e: e.get("tag") == "ws.command_superseded" and e.get("by") == "abort"
                                and e.get("client_id") == b_id and "mdi" in (e.get("cmds") or []))
            problems = []
            if first is None:
                problems.append("B's first read never answered — the queue was not under way at the Abort")
            full = [r.get("req_id") for r in replies if "queue full" in str(r.get("error", ""))]
            if full:
                problems.append(f"harness: B's queue overfilled before the Abort — refused by the cap: {full}")
            if [r.get("error") for r in victim] != ["Superseded by abort from another client"]:
                problems.append(f"B's victim reply: {victim}")
            if towards is None or towards > 0.01:
                problems.append(f"joint X moved toward B's target by {towards} mm")
            if b_id is None:
                problems.append(f"B's client id not bound from the trace ({b_ids})")
            if not sup:
                problems.append("no ws.command_superseded naming B's mdi for B's client id")
            if not xs:
                problems.append("no servo samples")
            rows.append({"case": "abort-n8-other-queue", "status": "PASS" if not problems else "FAIL",
                         "problems": problems, "x0": x0, "max_x": max(xs) if xs else None, "samples": len(xs),
                         "b_client": b_id, "superseded": sup[:2], "victim_reply": victim,
                         "reads_answered": sum(1 for r in replies if str(r.get("req_id", "")).startswith("n8-r")),
                         "reads_superseded": sum(1 for r in replies if str(r.get("req_id", "")).startswith("n8-r")
                                                 and str(r.get("error", "")).startswith("Superseded"))})
            _servo_failed(box, rows, "abort-n8-other-queue")
            # read after the arrival: a new operation — it runs
            after = x0 + 5.0
            b.request("mdi", text=f"G53 G1 X{after:g} F3000")
            try:
                _wait(c, lambda s: s.get("interp_state") == sc.INTERP_IDLE and _near(s, (after, ABORT_START[1], ABORT_START[2]), 0.02), 20,
                      "B's later MDI ran")
                rows.append({"case": "abort-n8-after-is-new", "status": "PASS", "x": _pos(c.status, 0)})
            except RuntimeError as e:
                rows.append({"case": "abort-n8-after-is-new", "status": "FAIL", "detail": str(e)})
        finally:
            b.drop()
        _to(c, *ABORT_START)
        # ── N9: a pending M6, nobody confirms ──
        prog = "\n".join(["G21 G90 G94", f"T{PROBE_TOOL} M6", "G53 G0 X400", "M2", ""])
        _load_program(ctx, c, "native_abort_m6.ngc", prog)
        _when_free(c, "cycle_start")
        try:
            _wait(c, lambda s: s.get("tool_change_requested") is True, 20, "the M6 request")
            with _section(ctx, "abort-n9-m6-pending") as box:
                m1 = ctx["servo"].phase(box["attempt"], 1)
                c.request("abort")
                time.sleep(ABORT_AFTER_S)
            sec = box.get("section") or {"samples": []}
            st = dict(c.status)
            xs = [vals[j0] for vals in _samples_between(sec, m1)]
            problems = []
            if st.get("tool_change_requested"):
                problems.append("the M6 request still open")
            if st.get("interp_state") != sc.INTERP_IDLE:
                problems.append(f"interp {st.get('interp_state')}")
            if xs and max(abs(x - ABORT_START[0]) for x in xs) > 0.01:
                problems.append("X moved after the Abort (the program went on)")
            rows.append({"case": "abort-n9-m6-pending", "status": "PASS" if not problems else "FAIL",
                         "problems": problems, "samples": len(xs)})
            _servo_failed(box, rows, "abort-n9-m6-pending")
        except RuntimeError as e:
            rows.append({"case": "abort-n9-m6-pending", "status": "incomplete", "detail": str(e)})
            c.request("abort")
        _wait(c, lambda s: s.get("interp_state") == sc.INTERP_IDLE, 15, "idle after the M6 case")
        # ── N9: a probe move ──
        _to(c, *ABORT_START)
        c.request("mdi", text="G91 G38.3 Z-60 F120")
        with _section(ctx, "abort-n9-probe") as box:
            time.sleep(1.0)
            m1 = ctx["servo"].phase(box["attempt"], 1)
            c.request("abort")
            time.sleep(ABORT_AFTER_S)
        sec = box.get("section") or {"samples": []}
        pre = [vals for _t, _n, vals in sec["samples"]]
        mark_i = next((i for i, v in enumerate(pre) if v[sv.MARK_INDEX] == m1), None)
        moving_before = mark_i is not None and any(abs(v[vz]) > 1e-6 for v in pre[max(0, mark_i - 50):mark_i])
        tail = pre[mark_i + 300:] if mark_i is not None else []
        still_after = bool(tail) and all(abs(v[vz]) < 1e-9 for v in tail)
        st = dict(c.status)
        status = "PASS" if moving_before and still_after and st.get("interp_state") == sc.INTERP_IDLE else (
            "incomplete" if not moving_before else "FAIL")
        rows.append({"case": "abort-n9-probe", "status": status, "moving_before": moving_before,
                     "still_after_0_3s": still_after, "interp": st.get("interp_state"), "samples": len(pre)})
        _servo_failed(box, rows, "abort-n9-probe")
        _short(c, "G90")
        _abort_n9_confirmed(ctx, c, token, j0, rows)   # its rows go into the step's own list
        return rows
    return ("abort", step)


def _rfl_job(ctx, c, name) -> dict:
    """Run from line 7 of RFL_PROGRAM with the pre-measurement of T1 (the
    server's toolsetter section saved first, P2) — the job as the dialog
    sends it; the client's start protocol answers its ask `unchecked`.
    `name`: each job its OWN file — a second load of an already published
    file returned at once on the old publication (its source and file
    match), whose load and version a reload replaces ("Program changed").
    The job is read once the publication is QUIET: no parse in flight, no
    drift decision pending, 1.5 s unchanged (an M600 before it may have
    changed the table — the drift re-parse publishes anew)."""
    ts = {**_vars(c, TOOLSETTER_VARS), 3005: M600_SLOW}
    _save_toolsetter(ctx, c, ts)
    for line in ("G54", "G92.1", "G10 L2 P1 X0 Y0 Z0"):
        _short(c, line)
    path = _load_program(ctx, c, name, RFL_PROGRAM, timeout=120.0)
    return _rfl_job_now(c, path, ts)


def _rfl_job_now(c, path, ts) -> dict:
    """The RFL job of the file at `path` as the dialog would send it NOW: read
    once its publication is quiet (no parse in flight, no drift decision
    pending, the publication's load = the status's, 1.5 s unchanged) — the
    version and load a re-parse gave it included."""
    import hashlib
    digest = hashlib.sha256(RFL_PROGRAM.encode()).hexdigest()
    end, since, last = time.monotonic() + 120, None, None
    while True:
        o = dict(c.preview_origin or {})
        key = (o.get("version"), o.get("program_id"), c.status.get("program_id"))
        quiet = (c.preview_refresh is None and (c.drift_decision or {}).get("state") != "pending"
                 and o.get("source") == digest and o.get("program_id") == c.status.get("program_id")
                 and Path(str(o.get("file"))).resolve() == path.resolve())
        if not quiet or key != last or since is None:
            since, last = (time.monotonic() if quiet else None), key
        elif time.monotonic() - since >= 1.5:
            break
        if time.monotonic() > end:
            raise Refused(f"the RFL publication did not settle: {o} (status load {c.status.get('program_id')})")
        time.sleep(0.1)
    return dict(line=RFL_LINE, file=o["file"], version=o["version"], source=o["source"],
                program_id=o.get("program_id"), pre_tool=MEASURED_TOOL,
                probe_vars={str(k): v for k, v in ts.items()}, safe_z=True, entry_x=RFL_ENTRY[0],
                entry_y=RFL_ENTRY[1], entry_wcs="G54", entry_units="G21")


#: after an Abort, the tool-change request ends at iocontrol's next cycle
#: ([EMCIO] CYCLE_TIME 0.100 in every shipped sim profile) plus the reader's
#: 30 Hz — longer than this bound is a request the Abort left standing
REQUEST_END_S = 1.0


class _CaseEnded(Exception):
    """A case wrote its own row and ends here (its machine is aborted by the caller)."""


def _no_request(c, timeout=5.0, what="no tool change request open"):
    """No tool-change request open — read, never assumed (an unread pin is
    no clean start)."""
    _wait(c, lambda s: s.get("tool_change_requested") is False and s.get("tool_change_seq") is None, timeout, what)


def _request_after(c, t0, span=2.0):
    """The tool-change request after `t0` (monotonic) from the RECEIVED
    frames: (s to the first frame with none open — None if none within
    `span`, the frames' record (dt, requested, seq, tool, interp, mode))."""
    out, end_s = [], None
    for t, st in list(c.frames):
        if t < t0 or t > t0 + span:
            continue
        out.append((round(t - t0, 3), st.get("tool_change_requested"), st.get("tool_change_seq"),
                    st.get("tool_change_tool"), st.get("interp_state"), st.get("task_mode")))
        if end_s is None and st.get("tool_change_requested") is False and st.get("tool_change_seq") is None:
            end_s = round(t - t0, 3)
    return end_s, out


def _abort_n9_confirmed(ctx, c, token, j0, rows) -> None:
    """N9 on the joint head (start message × central Abort, Codex R526): an
    Abort after a CONFIRMED start, judged by the run's identity. Each case's
    row goes into `rows` (the step's own list) the moment it is made — a
    later case's failure never takes it.
      rfl-measuring: run from line with its pre-measurement, consented
        `unchecked`; the Abort lands while the M600 WAITS at its own M6 (the
        request for T1 open, nobody confirms) → the request ENDS within
        REQUEST_END_S (iocontrol's tool-change pin, from the received
        frames — the joint run of 2026-11-29 met it still open 26–77 ms
        after the Abort and could not tell a standing request from iocontrol's
        100 ms cycle); the spindle tool unchanged; its rfl_status ends
        `aborted` (ok false) under ITS seq_id and attempt; no run record
        after it; no skip-flag event (the flag is armed only after the
        M600 finished); interp idle.
      rfl-running: the same job with its ONE declared change (T1) confirmed
        (tool_change.ToolChanges, as rfl_cases) past its AUTO write
        (rfl_status running, the run record sent with the consent) → the
        Abort ends the run; the record stays that run's; the redeemed
        consent sent again starts nothing: the identical job is refused (any
        reason — the run's T1 re-published the preview, so the version guard
        answers first), the next job read from the current publication is
        asked anew.
      m6-confirmed: a Cycle Start of an M6 program confirmed through its ask
        (`unchecked`, the run record's `accepted`), the M6 request pending; a
        SECOND client holds an open ask → A's Abort
        ends the request (no continuation: X stands) and voids B's ask — B
        hears `start_ask_voided {ask_id, attempt, by: "abort"}` through its
        outbox; B's later consent of it starts nothing."""
    from test_support import servo_cases as sc
    from test_support import tool_change as tc
    from test_support.live_session import SimulatorClient

    def flag_events():
        return _trace_events(ctx, lambda e: e.get("tag") in ("rfl.flag_cleared", "rfl.flag_clear_failed"))
    # ── rfl-measuring: the Abort while the M600 waits at its own M6 ──
    try:
        _no_request(c, what="no tool change request open before rfl-measuring")
        job = _rfl_job(ctx, c, RFL_FILE)
        refusal = tc.ToolChanges([MEASURED_TOOL]).precheck(c.status)
        if refusal:
            raise Refused(f"rfl-measuring: {refusal}")
        hist_from, asks_from = len(c.rfl_history), len(c.start_asks)
        tool_before, rb_before = c.status.get("tool_number"), c.run_basis
        reply = c.start_program("auto_run", **job)
        seq, attempt = reply.get("seq_id"), c.start_attempt
        st_req = _wait(c, lambda s: s.get("tool_change_requested") is True
                       and s.get("tool_change_tool") == MEASURED_TOOL, 90, "the M600's own T1 request")
        req_seq = st_req.get("tool_change_seq")
        flags_before = len(flag_events())     # the start's own clear is before the Abort
        with _section(ctx, "abort-n9-rfl-measuring") as box:
            ctx["servo"].phase(box["attempt"], 1)
            t_abort = time.monotonic()
            c.request("abort")
            time.sleep(ABORT_AFTER_S)
        _wait(c, lambda s: s.get("interp_state") == sc.INTERP_IDLE, 20, "idle after the Abort")
        end_s, after = _request_after(c, t_abort)
        time.sleep(1.0)                       # a flag clear, were one armed, starts after 0.3 s idle
        flags_after = flag_events()[flags_before:]
        mine = [p for _, p in c.rfl_history[hist_from:] if p.get("seq_id") == seq]
        last = mine[-1] if mine else {}
        later_runs = [rb for t, rb in c.run_basis_history if t >= t_abort and rb != rb_before
                      and (rb or {}).get("state") == "sent"]
        asks = c.start_asks[asks_from:]
        problems = []
        if end_s is None or end_s > REQUEST_END_S:
            problems.append(f"the M600's tool-change request (seq {req_seq}, T{MEASURED_TOOL}) still open "
                            f"{'past 2 s' if end_s is None else f'{end_s} s'} after the Abort — iocontrol's "
                            f"tool-change stands: {after[:12]}")
        if c.status.get("tool_number") != tool_before:
            problems.append(f"the spindle tool changed: {tool_before} → {c.status.get('tool_number')}")
        if [a.get("reason") for a in asks] != ["run_from_line"]:
            problems.append(f"the entry's ask: {asks}")
        if (last.get("phase"), last.get("ok"), last.get("attempt")) != ("aborted", False, attempt):
            problems.append(f"the sequence's end under seq {seq} / attempt {attempt}: {last}")
        if later_runs:
            problems.append(f"a run was sent after the Abort: {later_runs}")
        if flags_after:
            problems.append(f"a skip-flag event after an Abort in the M600: {[(e.get('tag'), e.get('err')) for e in flags_after]}")
        rows.append({"case": "abort-n9-rfl-measuring", "status": "PASS" if not problems else "FAIL",
                     "problems": problems, "seq_id": seq, "attempt": attempt, "phases": [p.get("phase") for p in mine],
                     "request_seq": req_seq, "request_end_s": end_s, "frames_after_abort": after[:40],
                     "flag_after_abort": [e.get("tag") for e in flags_after]})
        _servo_failed(box, rows, "abort-n9-rfl-measuring")
    except (RuntimeError, KeyError) as e:
        rows.append({"case": "abort-n9-rfl-measuring", "status": "incomplete", "detail": str(e)})
        c.request("abort")
    _wait(c, lambda s: s.get("interp_state") == sc.INTERP_IDLE, 20, "idle after rfl-measuring")
    # ── rfl-running: the declared T1 change confirmed, the Abort in the AUTO run ──
    try:
        _no_request(c, what="no tool change request open before rfl-running")
        job = _rfl_job(ctx, c, "native_abort_rfl_b.ngc")
        changes = tc.ToolChanges([MEASURED_TOOL])
        refusal = changes.precheck(c.status)
        if refusal:
            raise Refused(f"rfl-running: {refusal}")
        hist_from = len(c.rfl_history)
        # a record stays "sent" at idle (R524): this start's is a NEW run_id
        prev_run = (c.run_basis or {}).get("run_id")
        cursor = len(c.frames)
        reply = c.start_program("auto_run", **job)
        seq, attempt = reply.get("seq_id"), c.start_attempt

        def running(t, st):
            rb_now = c.run_basis or {}
            return (any(p.get("seq_id") == seq and p.get("phase") == "running" for _, p in c.rfl_history[hist_from:])
                    and rb_now.get("state") == "sent" and rb_now.get("run_id") != prev_run
                    and rb_now.get("start_line") == RFL_LINE)
        try:
            tc.serve(c, changes, running, RFL_DEADLINE, cursor=cursor)   # confirms the M600's T1, nothing else
        except tc.ToolChangeError as e:
            rows.append({"case": "abort-n9-rfl-running", "status": "incomplete" if e.cause == "unobserved" else "FAIL",
                         "detail": f"the job's tool change: {e}", "cause": e.cause})
            raise _CaseEnded() from None
        rb = dict(c.run_basis)
        with _section(ctx, "abort-n9-rfl-running") as box:
            ctx["servo"].phase(box["attempt"], 1)
            c.request("abort")
            time.sleep(ABORT_AFTER_S)
        _wait(c, lambda s: s.get("interp_state") == sc.INTERP_IDLE, 20, "idle after the Abort")
        after = c.run_basis or {}
        used = c.start_asks[-1] if c.start_asks else {}
        problems = []
        if (rb.get("accepted") or {}).get("kind") != "unchecked" or rb.get("start_line") != RFL_LINE:
            problems.append(f"the run record: {rb}")
        if (rb.get("accepted") or {}).get("ask_id") != used.get("ask_id"):
            problems.append(f"the run record's consent is not the ask answered: {rb} / {used}")
        if after.get("run_id") != rb.get("run_id"):
            problems.append(f"the record changed at the Abort: {after}")
        if not used:
            problems.append("the run-from-line start was not asked")
        # the consent was redeemed once (StartProof): sent again it starts
        # nothing. The identical job meets the version guard first — the
        # run's measured T1 changed the table and the preview re-published
        # (joint run 2026-11-29: "Program changed — confirm Run from line
        # again", before the question). The NEXT job, read from the current
        # publication, reaches the question: the redeemed consent covers it
        # no more — the gateway asks anew, nothing starts.
        consent = {"ask_id": used.get("ask_id"), "kind": "unchecked"}
        same = {} if not used else c._raw_reply("auto_run", {**job, "attempt": used.get("attempt"), "consent": consent,
                                                             "check": {"calc": "ended", "result": "full-clear",
                                                                       "version": job["version"]}})
        if same.get("ok"):
            problems.append(f"the identical job started again on the used consent: {same}")
            c.request("abort")
            _wait(c, lambda s: s.get("interp_state") == sc.INTERP_IDLE, 20, "idle after an unexpected start")
        nxt = _rfl_job_now(c, Path(job["file"]), {int(k): v for k, v in job["probe_vars"].items()})
        again = {} if not used else c._raw_reply("auto_run", {**nxt, "attempt": used.get("attempt"), "consent": consent,
                                                              "check": {"calc": "ended", "result": "full-clear",
                                                                        "version": nxt["version"]}})
        if again.get("ok"):
            problems.append(f"the next job started on the used consent: {again}")
            c.request("abort")
        elif used and (again.get("ask") or {}).get("ask_id") in (None, used.get("ask_id")):
            problems.append(f"the next job on the used consent was not asked anew: {again}")
        rows.append({"case": "abort-n9-rfl-running", "status": "PASS" if not problems else "FAIL",
                     "problems": problems, "seq_id": seq, "attempt": attempt, "run_id": rb.get("run_id"),
                     "served": changes.served,
                     "identical_job": {k: same.get(k) for k in ("ok", "error")},
                     "next_job": {"version": nxt.get("version"), "was": job.get("version"), "ok": again.get("ok"),
                                  "error": again.get("error"), "ask_id": (again.get("ask") or {}).get("ask_id")}})
        _servo_failed(box, rows, "abort-n9-rfl-running")
    except _CaseEnded:
        c.request("abort")
    except (RuntimeError, KeyError) as e:
        rows.append({"case": "abort-n9-rfl-running", "status": "incomplete", "detail": str(e)})
        c.request("abort")
    _wait(c, lambda s: s.get("interp_state") == sc.INTERP_IDLE, 20, "idle after rfl-running")
    # ── m6-confirmed ──
    try:
        _no_request(c, what="no tool change request open before m6-confirmed")
        _to(c, *ABORT_START)
    except (RuntimeError, KeyError) as e:
        rows.append({"case": "abort-n9-m6-confirmed", "status": "incomplete", "detail": f"its start point: {e}"})
        return
    prog = "\n".join(["G21 G90 G94", f"T{PROBE_TOOL} M6", "G53 G0 X400", "M2", ""])
    _load_program(ctx, c, "native_abort_m6c.ngc", prog)
    b = SimulatorClient(token, session=f"native-abort-n9c-{ctx['run'].name}", auto_confirm=False)
    try:
        b.start(arm=True)
        v = (c.preview_origin or {}).get("version")
        if not isinstance(v, int):
            raise Refused(f"no publication shown for the M6 program: {c.preview_origin}")
        # a page whose check still RUNS on the shown publication: every start
        # asks (start_ask.consent_reason "check_running"); a claim "none" of a
        # verified start needs no consent — B would START the program
        running = {"calc": "running", "version": v}
        pid = {"program_id": c.status["program_id"]} if c.status.get("program_id") else {}
        b_ask = b._raw_reply("cycle_start", {"attempt": 1, "check": running, **pid})
        if b_ask.get("ok") or not isinstance(b_ask.get("ask"), dict):
            raise Refused(f"B's start was not asked: {b_ask}")
        asks_from, prev_run = len(c.start_asks), (c.run_basis or {}).get("run_id")
        _when_free(c, "cycle_start", check=running)
        _wait(c, lambda s: s.get("tool_change_requested") is True, 20, "the M6 request")
        a_rb = dict(c.run_basis or {})
        a_asks = c.start_asks[asks_from:]
        with _section(ctx, "abort-n9-m6-confirmed") as box:
            m1 = ctx["servo"].phase(box["attempt"], 1)
            c.request("abort")
            time.sleep(ABORT_AFTER_S)
        sec = box.get("section") or {"samples": []}
        xs = [vals[j0] for vals in _samples_between(sec, m1)]
        st = dict(c.status)
        heard = [m for _t, m in b.voided_asks]
        # B's consent of the voided ask, the same claim: unredeemed → asked
        # anew (the entry asks before any claim refusal), nothing starts
        late = b._raw_reply("cycle_start", {"attempt": 1, "check": running, **pid,
                                            "consent": {"ask_id": b_ask["ask"]["ask_id"], "kind": "unchecked"}})
        problems = []
        if len(a_asks) != 1 or (a_rb.get("accepted") or {}).get("kind") != "unchecked" \
                or (a_rb.get("accepted") or {}).get("ask_id") != a_asks[0].get("ask_id") \
                or a_rb.get("run_id") == prev_run or a_rb.get("state") != "sent":
            problems.append(f"A's start not confirmed through its ask: asks {a_asks}, record {a_rb}")
        if st.get("tool_change_requested"):
            problems.append("the M6 request still open")
        if xs and max(abs(x - ABORT_START[0]) for x in xs) > 0.01:
            problems.append("X moved after the Abort (the program went on)")
        want = {"type": "start_ask_voided", "ask_id": b_ask["ask"]["ask_id"], "attempt": 1, "by": "abort"}
        if heard != [want]:
            problems.append(f"B's void word: {heard}")
        if late.get("ok") or (late.get("ask") or {}).get("ask_id") in (None, b_ask["ask"]["ask_id"]):
            problems.append(f"B's late consent: {late}")
        rows.append({"case": "abort-n9-m6-confirmed", "status": "PASS" if not problems else "FAIL",
                     "problems": problems, "samples": len(xs), "b_heard": heard, "a_run": a_rb.get("run_id"),
                     "a_accepted": a_rb.get("accepted"), "b_late": {k: late.get(k) for k in ("ok", "error")}})
        _servo_failed(box, rows, "abort-n9-m6-confirmed")
        c.request("abort")
    except (RuntimeError, KeyError) as e:
        rows.append({"case": "abort-n9-m6-confirmed", "status": "incomplete", "detail": str(e)})
        c.request("abort")
    finally:
        b.drop()
    _wait(c, lambda s: s.get("interp_state") == sc.INTERP_IDLE, 20, "idle after m6-confirmed")


RIGHT_READS = 28                         # with the move under the queue's 32 non-stops
#: the burst starts this long after B's last heartbeat. A silent client loses
#: its right 3.5-4 s after it (the gateway's _HB_STALL_SEC and two looks of
#: _CLIENT_WATCH_S): the first reads run before that, the last (28 x ~45 ms)
#: and the move wait beyond it. At 3 s - 0.6 the whole burst was through, the
#: move rightly driven, before the right ended (main run 2026-12-25)
RIGHT_BURST_AT_S = 3.25


def _wait_beat(b, timeout=2.0) -> None:
    """B has sent a heartbeat (its stamp is the one the 3 s run from)."""
    end = time.monotonic() + timeout
    while b.last_beat is None:
        if time.monotonic() > end:
            raise Refused("B sent no heartbeat")
        time.sleep(0.02)


def right_cases():
    """Who may write is asked at the write (admission stage 3a; plan v5 §10).
    right-disarm-queued: B sends 28 reads (each a synch, ~45 ms), a move of
    300 mm and its disarm in one go — the disarm acts at its receipt, the
    reads not yet begun and the move are refused, joint X stands (every servo
    period). right-hb-queued: the same, the disarm is the end of B's heartbeat
    (3.5-4 s after the last); the gateway then closes the silent connection.
    right-rfl-disarmed: run from line with
    its measurement; disarmed once the tool change is confirmed and the
    routine moves — the measurement ends, then nothing."""
    def step(ctx):
        from test_support import servo as sv
        from test_support.live_session import SimulatorClient
        c, rows = ctx["client"], ctx.setdefault("rows", [])
        token = (lt.ini_values(ctx["ini"].read_text()).get(("DISPLAY", "WEBUI_TOKEN")) or [""])[-1]
        j0 = sv.CHANNELS.index("joint.0.pos-fb")
        for case, tag in (("right-disarm-queued", "safety.explicit_disarmed"),
                          ("right-hb-queued", "safety.hb_stall_disarmed")):
            _to(c, *ABORT_START)
            x0 = _pos(c.status, 0)
            accepted = {e.get("client_id") for e in _trace_events(ctx, lambda e: e.get("tag") == "ws.connect.accept")}
            # a client of its own per case: a silent one is disarmed, then evicted
            b = SimulatorClient(token, session=f"native-{case}-{ctx['run'].name}", auto_confirm=False)
            try:
                b.start(arm=True)
                b_ids = sorted({e.get("client_id") for e in _trace_events(
                    ctx, lambda e: e.get("tag") == "ws.connect.accept")} - accepted - {None})
                if len(b_ids) != 1:
                    raise Refused(f"B's client id not bound from the trace: {b_ids}")
                replies: list = []
                with _section(ctx, case) as box:
                    if case == "right-hb-queued":
                        _wait_beat(b)
                        b.mute.set()
                        time.sleep(max(0.0, b.last_beat + RIGHT_BURST_AT_S - time.monotonic()))
                    for i in range(RIGHT_READS):
                        b.send({"cmd": "read_g30", "req_id": f"{case}-r{i}"})
                    b.send({"cmd": "mdi", "text": f"G53 G1 X{ABORT_TARGET_X:g} F3000", "req_id": f"{case}-move"})
                    if case == "right-disarm-queued":
                        # among the queued reads, not before the first of them
                        time.sleep(0.2)
                        b.send({"cmd": "arm", "armed": False, "req_id": f"{case}-off"})
                    end = time.monotonic() + 8
                    while time.monotonic() < end and not any(r.get("req_id") == f"{case}-move" for r in replies):
                        try:
                            replies.append(b.replies.get(timeout=0.5))
                        except Exception:  # noqa: BLE001 - queue.Empty
                            pass
                    time.sleep(ABORT_AFTER_S)
                    while not b.replies.empty():
                        replies.append(b.replies.get_nowait())
                sec = box.get("section") or {"samples": []}
                xs = [vals[j0] for _t, _n, vals in sec["samples"]]
                event = _trace_events(ctx, lambda e, t=tag, n=b_ids[0]: e.get("tag") == t and e.get("client_id") == n)
                # the arm in the gateway's own words: the disarm's answer, the heartbeat's end
                said = [r.get("armed") for r in replies if r.get("req_id") == f"{case}-off"
                        or str(r.get("error", "")).startswith("Heartbeat timeout")]
                rows.append(nc.eval_right_queued(case, replies, RIGHT_READS, max(xs) - x0 if xs else None,
                                                 said[0] if len(said) == 1 else None, len(event) == 1))
                _servo_failed(box, rows, case)
            finally:
                b.drop()
        _right_rfl(ctx, c, rows)
        return rows
    return ("right", step)


def _flag_in_file(ctx, c):
    """The skip flag #3116 as the interpreter writes it at a synch (read_g30's,
    which proves a fresh file) — no MDI line of this run ever names it."""
    if c.request("read_g30").get("confirmed") is not True:
        return None
    for row in (ctx["config"] / "xyz3" / "sim.var").read_text().splitlines():
        if row.split()[:1] == ["3116"]:
            return float(row.split()[1])
    return None


def _right_rfl(ctx, c, rows) -> None:
    """right-rfl-disarmed (right_cases): the run's own client starts, confirms
    the one declared change, and disarms while the routine moves."""
    from test_support import servo_cases as sc
    from test_support import tool_change as tc
    case = "right-rfl-disarmed"

    def flags():
        return [e.get("tag") for e in _trace_events(ctx, lambda e: e.get("tag") in ("rfl.flag_cleared",
                                                                                    "rfl.flag_clear_failed"))]
    _no_request(c, what=f"no tool change request open before {case}")
    job = _rfl_job(ctx, c, "native_right_rfl.ngc")
    changes = tc.ToolChanges([MEASURED_TOOL])
    refusal = changes.precheck(c.status)
    if refusal:
        raise Refused(f"{case}: {refusal}")
    hist_from, cursor, rb_before = len(c.rfl_history), len(c.frames), c.run_basis
    reply = c.start_program("auto_run", **{**job, "spindle_dir": "forward", "spindle_speed": int(RFL_SPEED)})
    seq = reply.get("seq_id")
    flags_before = len(flags())

    def phase():
        mine = [p for _, p in c.rfl_history[hist_from:] if p.get("seq_id") == seq]
        return mine, (mine[-1].get("phase") if mine else None)
    try:
        # the change confirmed and the routine moving with its tool in: in the measurement
        tc.serve(c, changes, lambda t, st: st.get("tool_number") == MEASURED_TOOL
                 and st.get("interp_state") != sc.INTERP_IDLE and (_vel(st) or 0) > 0.1, 120, cursor=cursor)
        at, t_off = phase()[1], time.monotonic()
        off = c.request("arm", armed=False)
        if off.get("armed") is not False:
            raise Refused(f"the disarm's answer: {off}")
        end = time.monotonic() + RFL_DEADLINE
        while time.monotonic() < end and not any(p.get("ok") is False for p in phase()[0]):
            time.sleep(0.1)
        _wait(c, lambda s: s.get("interp_state") == sc.INTERP_IDLE, 30, "idle after the measurement")
        time.sleep(ABORT_AFTER_S)
        after = [st for t, st in list(c.frames) if t >= t_off]
        st = dict(c.status)
        length = (st.get("tool_offset") or [None] * 3)[2]
        runs = [rb for t, rb in c.run_basis_history if t >= t_off and rb != rb_before and (rb or {}).get("state") == "sent"]
        flag_events = flags()[flags_before:]
    finally:
        c.request("abort")
        _wait(c, lambda s: s.get("interp_state") == sc.INTERP_IDLE, 30, f"idle after {case}")
        c.request("arm", armed=True)
    rows.append(nc.eval_right_rfl(case, at, phase()[0], any((_vel(s) or 0) > 0.1 for s in after[2:]), st.get("tool_number"),
                                  length, [s.get("spindle_direction") for s in after if s.get("spindle_direction")],
                                  runs, flag_events, _flag_in_file(ctx, c)))


def _gateway_pid(ctx) -> int:
    """The gateway of THIS run's test instance: a `gateway:app` process in the
    test unit's own cgroup — never another instance's."""
    unit = ctx["state"].get("test_unit")
    for p in lt.read_procs():
        if "gateway:app" not in p["cmdline"]:
            continue
        try:
            if f"/{unit}.service" in Path(f"/proc/{p['pid']}/cgroup").read_text():
                return p["pid"]
        except OSError:
            continue
    raise Refused(f"no gateway in the test unit {unit}")


def latch_order():
    """The delayed variant (R284 FI282-04): webui-hb-latch moved before
    oneshot.0 through the measurement's gate, the order read back and kept in
    the report — the latch then sees the expiry one cycle late."""
    def step(ctx):
        from test_support import servo as sv
        gate = ctx["servo"].gate
        before = sv.thread_of(gate("show", "thread", "servo-thread"))["functions"]
        gate("delf", "webui-hb-latch", "servo-thread")
        rest = sv.thread_of(gate("show", "thread", "servo-thread"))["functions"]
        gate("addf", "webui-hb-latch", "servo-thread", rest.index("oneshot.0") + 1)
        after = sv.thread_of(gate("show", "thread", "servo-thread"))["functions"]
        ctx["report"]["latch_order"] = {"before": before, "after": after}
        if not (after.index("webui-hb-latch") < after.index("oneshot.0") and after[-1] == "sampler.0"):
            raise Refused(f"the delayed order did not take: {after}")
        return []
    return ("latch-order", step)


def latch_cases(variant=None):
    """F-ESTOP S4/S4b on the real task — the LAST step: a trip disturbs
    whatever follows. The gateway of this instance is stopped (its identity
    on disk first, test_support/trip.py) past the oneshot budget and
    continued; in the OUTAGE section the falling edge of oneshot.0.out, the
    latch, the heartbeat's return, the E-Stop Reset asked before the
    acknowledgement (refused) and the frames showing the waiting trip; then —
    only for the run's own proven trip — the RECOVERY in its own section:
    acknowledge, arm, E-Stop Reset, Machine On. `variant` "latch-delayed":
    the same with webui-hb-latch before oneshot.0 (latch_order) — its rows
    carry the variant and S4b's is the counter-evidence row."""
    def step(ctx):
        from test_support import servo_cases as sc
        from test_support import trip as tp
        from test_support.live_session import Refused as SessionRefused
        from test_support.system_host import SystemHost
        c, rows, state = ctx["client"], ctx.setdefault("rows", []), ctx["state"]
        delayed = variant == "latch-delayed"
        sh, unit = SystemHost(), state.get("test_unit")

        def save(_state):
            save_state(ctx)

        def tag(row):
            return {**row, "variant": variant} if variant else row
        before_trip = c.safety_trip
        if before_trip:
            raise Refused(f"a trip waits before the latch case ({before_trip}) — never acknowledged")
        inst_before = list((sh.unit_instance(unit) or ())[1:])
        pid = _gateway_pid(ctx)
        reset_reply = None
        # The section the display is judged over (the latch-sticky contract,
        # Codex R375–R377): from a frame received NOW, before the stop — the
        # baseline candidate — to right before the acknowledgement is sent.
        i_b = len(c.basis_history)
        end = time.monotonic() + 5
        while len(c.basis_history) <= i_b:
            if time.monotonic() > end:
                raise Refused("no status frame before the stop — no baseline for the display")
            time.sleep(0.02)
        t_stop, sigcont, sticky, end_mark = None, None, {}, {}
        sec_out = {"samples": [], "problems": ["no outage section"]}

        def end_at(mark):
            """The section's end, taken once: in the acknowledgement's send path
            (SimulatorClient.request's `mark`), or where the step ends without one."""
            end_mark.setdefault("mark", mark)

        def form_sticky():
            """The latch-sticky row, formed ONCE on every way out of the step
            (Codex R378 VM-I20) and only AFTER its section ended (VM-I19): every
            frame recorded before the end mark — the acknowledgement's send, or
            the step's end without one. The run's epoch: the last trip_basis
            received before the stop."""
            if "row" in sticky:
                return
            end_at(c.mark())
            _t_end, n_end = end_mark["mark"]
            frames = list(c.basis_history[i_b:n_end])
            before = t_stop if t_stop is not None else float("-inf")
            pre = [tb for t, tb, _ in frames if t < before and isinstance(tb, dict)]
            epoch = pre[-1].get("epoch") if pre else None
            sticky["row"] = tag(sc.eval_latch_sticky("latch-sticky", sec_out, reset_reply, frames, sigcont,
                                                     before, epoch))
            rows.append(sticky["row"])
        held: dict = {}
        try:
            try:
                with _section(ctx, "latch-outage") as box:
                    held["box"] = box
                    t_stop = time.monotonic()
                    rec = tp.stop(state, save, pid, "the test instance's gateway")
                    try:
                        time.sleep(LATCH_STOP_S)
                    finally:
                        tp.cont(state, save, rec)
                        sigcont = (state.get("continued") or [{}])[-1].get("sigcont")
                    # the early reset is asked after the FIRST frame received after
                    # the continue — after its SIGCONT bracket, the stored anchor,
                    # so a frame taken while cont() still wrote the state counts
                    # (Codex R378 VM-I21) — whatever its provenance or trip,
                    # never after a successful display (R370 4)
                    if not (isinstance(sigcont, (list, tuple)) and len(sigcont) == 2
                            and sc._finite(*sigcont)):
                        raise Refused(f"the continue carries no SIGCONT bracket ({sigcont!r}) — "
                                      "no anchor for the early reset")
                    s1 = sigcont[1]
                    end = time.monotonic() + LATCH_RESUME_WAIT_S
                    while not any(t > s1 for t, _tb, _tr in c.basis_history[i_b:]):
                        if time.monotonic() > end:
                            raise Refused("no status frame after the gateway was continued")
                        time.sleep(0.05)
                    try:
                        reset_reply = c.request("estop_reset")
                    except SessionRefused as e:
                        reset_reply = {"ok": False, "error": str(e)}
                    time.sleep(LATCH_POST_S)
            finally:
                box = held.get("box") or {}
                sec_out = box.get("section") or {"samples": [], "problems": [box.get("error") or "no section"]}
                # the HAL section's own row on EVERY way out of the outage — a
                # body that raised (no frame after the continue, no bracket)
                # recorded its section all the same (the class of R378 VM-I20)
                same = sc.eval_latch_same_cycle("latch-same-cycle.delayed-order" if delayed else "latch-same-cycle",
                                                sec_out, delayed=delayed)
                rows.append(tag(same))
            _servo_failed(box, rows, "the latch outage")
            why = tp.own_trip(before_trip, same.get("edge_index"), same.get("latch_clear_before"),
                              same.get("latched_after"), same.get("section_complete"), inst_before,
                              list((sh.unit_instance(unit) or ())[1:]))
            if why:
                raise StepFailed(rows, f"the trip is not proven the run's own: {why} — not acknowledged")
            with _section(ctx, "latch-recovery") as box:
                i_f, i_t = len(c.frames), len(c.trip_history)
                # the acknowledgement names ITS trip (package 3a, Codex R363 Q363-2)
                _wait(c, lambda s: isinstance(c.safety_trip, dict) and bool(c.safety_trip.get("id")), 10,
                      "the trip's id in the status")
                try:
                    # the section ends in the acknowledgement's send path
                    c.request("safety_trip_ack", id=c.safety_trip["id"], mark=end_at)
                finally:
                    form_sticky()
                c.request("arm", armed=True)
                c.request("estop_reset")
                _wait(c, lambda s: s.get("is_estop") is False, 10, "E-Stop reset after the trip")
                c.request("machine_on")
                _wait(c, lambda s: s.get("is_enabled") is True, 10, "machine on after the trip")
                time.sleep(RECOVERY_POST_S)
                # the frames received in the recovery, each with its own trip field
                frames = [(tr, st.get("is_estop"), st.get("is_enabled"))
                          for (_t, st), (_t2, tr) in zip(c.frames[i_f:], c.trip_history[i_t:])]
        finally:
            # every other way out — the outage, its END, the ownership, the
            # recovery's entry, the trip's id never shown — ends the section here
            form_sticky()
        sec = box.get("section") or {"samples": [], "problems": [box.get("error") or "no section"]}
        rows.append(tag(sc.eval_latch_recovered("latch-recovered", sec, frames)))
        _servo_failed(box, rows, "the latch recovery")
        return rows
    return ("latch", step)


def _ls_event(ctx, tag: str, offset: int, timeout: float):
    """The first `tag` in this run's trace after byte `offset`, looked for
    every 10 ms — the returning screen has half a second."""
    path, end = ctx["run"] / "logs" / "trace.ndjson", time.monotonic() + timeout
    while time.monotonic() < end:
        with path.open("rb") as f:
            f.seek(offset)
            for line in f.read().splitlines(keepends=True):
                if line.endswith(b"\n") and f'"tag":"{tag}"'.encode() in line:
                    return json.loads(line)
        time.sleep(0.01)
    return None


#: gateway.STATUS_NOT_CURRENT's words (test_native_stage holds the two together)
LS_STATUS_OLD = "Status not current"


def _ls_beating(ctx, timeout: float) -> bool:
    """The heartbeat is back in HAL after the trip: the watchdog's newest
    edge is a rising one. Until then the latch cannot clear. This driver
    resets 4 ms after it connects; on 2026-12-17 its reset pulse came 17 ms
    before the first beat, and the gateway answered "Reset not confirmed", as
    it should. No operator is that fast."""
    end = time.monotonic() + timeout
    while True:
        edges = _trace_events(ctx, lambda e: e.get("tag") == "wd.hb_edge")
        if edges and edges[-1].get("edge") == "rising":
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.02)


def _ls_early_reset(c, timeout: float = 0.8) -> dict:
    """The E-Stop Reset of a screen just back. With no screen for 3 s the
    gateway's last status is old, and that is refused first ("Status not
    current") — true, but it says nothing about the hold. So it asks again
    until a status is there; an accepted one ends it at once."""
    from test_support.live_session import Refused as SessionRefused
    end = time.monotonic() + timeout
    while True:
        try:
            r = c.request("estop_reset")
        except SessionRefused as e:      # the session's client raises a refusal
            r = {"ok": False, "error": str(e)}
        if r.get("ok") is True or LS_STATUS_OLD not in str(r.get("error")) or time.monotonic() >= end:
            return r
        time.sleep(0.02)


def last_screen_cases():
    """The last screen (operator 2026-12-16; Codex R708), each case with ONE
    screen. last-screen-kept: it closes its connection, a new one comes 1.5 s
    later — no trip. last-screen-closed and
    -back: it closes, the heartbeat ends 3 s later, and a new one comes as soon
    as the gateway's trace says the heartbeat ended, inside the oneshot's
    0.5 s — latched all the same, an E-Stop Reset asked at once refused.
    last-screen-silent: a process of its own is stopped (it answers nothing,
    its connection stays) — the heartbeat ends 3 s after its last sign. X runs
    through the last two until the end. Every trip is proven the run's own
    (trip.own_trip) before it is acknowledged."""
    def step(ctx):
        from test_support import servo_cases as sc
        from test_support import trip as tp
        from test_support.live_session import Refused as SessionRefused
        from test_support.live_session import SimulatorClient
        from test_support.system_host import SystemHost
        rows, state, unit = ctx.setdefault("rows", []), ctx["state"], ctx["state"].get("test_unit")
        token = (lt.ini_values(ctx["ini"].read_text()).get(("DISPLAY", "WEBUI_TOKEN")) or [""])[-1]
        sh, n = SystemHost(), 0

        def instance():
            return list((sh.unit_instance(unit) or ())[1:])

        def screen():
            nonlocal n
            n += 1
            c = SimulatorClient(token, session=f"native-last-{n}-{ctx['run'].name}", auto_confirm=False,
                                keep=FRAME_KEYS)
            ctx.update(client=c, frames=c.frames)
            c.start(arm=False)
            return c

        def leave(c):
            ctx.pop("client", None)      # gone: the run's end has nothing to close in it
            c.drop()

        def trace_end():
            return (ctx["run"] / "logs" / "trace.ndjson").stat().st_size

        def ready(c):
            """Armed, the machine on, X at its start."""
            _wait(c, lambda s: s.get("is_enabled") is True, 10, "the machine on")
            c.request("arm", armed=True)
            _to(c, *ABORT_START)

        def recover(c, case, row, inst):
            why = tp.own_trip(None, row.get("edge_index"), row.get("latch_clear_before"), row.get("latched_after"),
                              row.get("section_complete"), inst, instance())
            if why:
                raise StepFailed(rows, f"{case}: the trip is not proven the run's own: {why} — not acknowledged")
            _wait(c, lambda s: isinstance(c.safety_trip, dict) and bool(c.safety_trip.get("id")), 10,
                  "the trip's id in the status")
            _wait(c, lambda s: s.get("is_estop") is True and s.get("is_enabled") is False, 10, "LinuxCNC in E-Stop")
            c.request("safety_trip_ack", id=c.safety_trip["id"])
            c.request("arm", armed=True)
            if not _ls_beating(ctx, 10):
                raise StepFailed(rows, f"{case}: the heartbeat did not come back within 10 s — not reset")
            c.request("estop_reset")
            _wait(c, lambda s: s.get("is_estop") is False, 10, "E-Stop reset after the trip")
            c.request("machine_on")
            _wait(c, lambda s: s.get("is_enabled") is True, 10, "machine on after the trip")

        c = ctx["client"]
        if c.safety_trip:
            raise Refused(f"a trip waits before the case ({c.safety_trip}) — never acknowledged")
        move = f"G53 G1 X{ABORT_TARGET_X:g} F1500"
        # 1 — a reload
        case = "last-screen-kept"
        with _section(ctx, case) as box:
            time.sleep(0.3)
            leave(c)
            w1 = ctx["servo"].phase(box["attempt"], 1)
            time.sleep(LS_RELOAD_S)
            w2 = ctx["servo"].phase(box["attempt"], 2)
            c = screen()
            time.sleep(1.0)
        sec = box.get("section") or {"samples": [], "problems": [box.get("error") or "no section"]}
        rows.append(sc.eval_last_screen_kept(case, sec, w1, w2, int(LS_RELOAD_S * 0.9 * 1e9)))
        _servo_failed(box, rows, case)
        # 2 — back right after the end
        case, inst = "last-screen-back", instance()
        ready(c)
        early, back_ms = None, None
        with _section(ctx, case) as box:
            c.request("mdi", text=move)
            time.sleep(0.5)
            offset, t_gone = trace_end(), time.monotonic_ns()
            leave(c)
            w1 = ctx["servo"].phase(box["attempt"], 1)
            ended = _ls_event(ctx, "hal.heartbeat_ended", offset, LS_END_WAIT_S)
            time.sleep(0.1)
            c = screen()
            accepted = [e for e in _trace_events(ctx, lambda e: e.get("tag") == "ws.connect.accept")][-1]
            if ended:
                back_ms = accepted["t_mono_ms"] - ended["t_mono_ms"]
            try:
                c.request("arm", armed=True)
                early = _ls_early_reset(c)
            except SessionRefused as e:
                early = {"ok": False, "error": str(e)}
            time.sleep(LS_POST_S)
        sec = box.get("section") or {"samples": [], "problems": [box.get("error") or "no section"]}
        row = sc.eval_last_screen_back(case, sec, back_ms, early)
        rows += [sc.eval_last_screen_ended("last-screen-closed", sec, w1, t_gone, silent=False), row]
        _servo_failed(box, rows, case)
        recover(c, case, row, inst)
        # 3 — silent: a screen that answers nothing, its connection still there
        case, inst = "last-screen-silent", instance()
        ready(c)
        helper, rec = Helper(ctx, f"native-silent-{ctx['run'].name}"), None
        try:
            if helper.request("arm", armed=True).get("armed") is not True:
                raise Refused("the helper did not arm")
            leave(c)
            with _section(ctx, case) as box:
                helper.request("mdi", text=move)
                time.sleep(1.0)      # its heartbeats, every 0.5 s, are the newest signs now
                offset, t_gone = trace_end(), time.monotonic_ns()
                rec = tp.stop(state, lambda _s: save_state(ctx), helper.pid, "the only screen")
                w1 = ctx["servo"].phase(box["attempt"], 1)
                _ls_event(ctx, "hal.heartbeat_ended", offset, LS_END_WAIT_S)
                time.sleep(LS_POST_S)
        finally:
            helper.end()             # killed as it stands: it never comes back
            if rec is not None:
                tp.cont(state, lambda _s: save_state(ctx), rec)
        sec = box.get("section") or {"samples": [], "problems": [box.get("error") or "no section"]}
        row = sc.eval_last_screen_ended(case, sec, w1, t_gone, silent=True)
        rows.append(row)
        _servo_failed(box, rows, case)
        recover(screen(), case, row, inst)
        return rows
    return ("last-screen", step)


REST_START = (300.0, 300.0, -50.0)       # G53, inner
REST_ERROR_LINE = "G1 X1 F0"             # the interpreter refuses it: no feed rate, no motion
REST_SETTLE_S = 1.0                      # watched after a refusal: nothing it named moves


def _said(c, cmd, **kw):
    """The refusal's text or "taken" — one attempt, never asked again."""
    from test_support.live_session import Refused as SessionRefused
    try:
        c.start_program(cmd, **kw) if cmd in START_CMDS else c.request(cmd, **kw)
    except SessionRefused as e:
        return str(e).split(" refused: ", 1)[-1]
    return "taken"


def _line_before_a_stop(ctx, c, stat, off=False):
    """Codex R758 / R766 on the real task: page B's `M3 S300` waits
    behind its own reads when page A stops the spindle — `off`: switches the
    machine off and on again (R771). It does not go out after that, and the
    spindle never turns. (Behind a move of its own it has its turn during that
    move and is refused as busy, stop or not.)"""
    from test_support.live_session import SimulatorClient
    token = (lt.ini_values(ctx["ini"].read_text()).get(("DISPLAY", "WEBUI_TOKEN")) or [""])[-1]
    _to(c, *REST_START)
    b = SimulatorClient(token, session=f"native-stop-{ctx['run'].name}", auto_confirm=False)
    try:
        b.start(arm=True)
        for i in range(RIGHT_READS):
            b.send({"cmd": "read_g30", "req_id": f"a{i}"})
        b.send({"cmd": "mdi", "text": "M3 S300", "req_id": "spin"})
        # B's reader refuses this at once, beside the queue: M3 is received
        b.send({"cmd": "save_settings", "section": "-", "req_id": "received"})
        got, turned = {}, False

        def heard(rid, seconds):
            nonlocal turned
            end = time.monotonic() + seconds
            while time.monotonic() < end and rid not in got:
                stat.poll()
                turned = turned or stat.spindle[0]["direction"] != 0
                try:
                    msg = b.replies.get(timeout=0.01)
                except Exception:  # noqa: BLE001 - queue.Empty
                    continue
                got[msg.get("req_id")] = msg
            return got.get(rid)
        waited = heard("received", 5) is not None and "spin" not in got
        if off:
            for cmd, on in (("machine_off", False), ("machine_on", True)):
                _said(c, cmd)
                _wait(c, lambda s, on=on: s.get("enabled") is on, 5, cmd)
            waited = waited and heard("spin", 0.05) is None
        else:
            _said(c, "spindle_stop")
        reply = heard("spin", 10)
        end = time.monotonic() + 1.5
        while time.monotonic() < end:
            stat.poll()
            turned = turned or stat.spindle[0]["direction"] != 0
            time.sleep(0.01)
    finally:
        b.drop()
    said = (reply or {}).get("error")
    facts = [("it waited until the machine was on again" if off else "it waited when the stop came", True, waited),
             ("ok", False, None if reply is None else reply.get("ok")),
             ("refused with", nc.REST_OFF_WORD if off else nc.REST_STOP_WORD, None if reply is None else str(said)),
             ("the spindle turned", False, turned)]
    return {**nc.eval_rest("rest-line-before-an-off" if off else "rest-line-before-a-stop", facts), "said": said}


def rest_cases():
    """3b-2 A on the real task. An MDI line the interpreter refuses leaves the
    controller's error: the next line is refused, moves nothing and does not
    clear it; Manual clears it, then the line runs. Standing in MANUAL with an
    error, the plain choice changes nothing, Manual chosen AGAIN clears it —
    and is refused without an error. A program start at an error starts
    nothing. Lines another NML client queued (VP-I30) are not dropped: the
    gateway's line goes out only once they have all run."""
    def step(ctx):
        import linuxcnc
        c, rows = ctx["client"], ctx.setdefault("rows", [])
        raw, stat = linuxcnc.command(), linuxcnc.stat()
        MANUAL, MDI = linuxcnc.MODE_MANUAL, linuxcnc.MODE_MDI

        def error(want, what, mode=None):
            try:
                _wait(c, lambda s: s.get("controller_error") is want and mode in (None, s.get("task_mode")), 5, what)
            except RuntimeError:
                pass
            return c.status.get("controller_error")

        def moved(x0):
            """The farthest X left x0 in the settle time, rounded to 0.01."""
            far, end = 0.0, time.monotonic() + REST_SETTLE_S
            while time.monotonic() < end:
                far = max(far, abs(_pos(c.status, 0) - x0))
                time.sleep(0.02)
            return round(far, 2)

        def there(x):
            """At X and through: the next command finds the machine at rest."""
            _wait(c, lambda s: _near(s, (x, REST_START[1], REST_START[2]), 0.02), 20, f"X at {x:g}")
            _wait(c, lambda s: s.get("interp_state") == linuxcnc.INTERP_IDLE and s.get("inpos") is True, 5, "idle")
            time.sleep(0.3)

        def runs_to(x):
            """The line to X runs now (asked again only while busy)."""
            end = time.monotonic() + 5
            while (said := _said(c, "mdi", text=f"G53 G0 X{x:g}")) != "taken" and time.monotonic() < end:
                time.sleep(0.1)
            if said != "taken":
                return said
            try:
                there(x)
            except RuntimeError as e:
                return str(e)
            return "ran"

        def inject():
            """An error while task stands in MANUAL: another client's MDI line,
            which task refuses there."""
            raw.mdi("G4 P0")
            return error(True, "the injected error", MANUAL)

        # ── a refused line in MDI ──
        _to(c, *REST_START)
        facts = [("the wrong line", "taken", _said(c, "mdi", text=REST_ERROR_LINE)),
                 ("the error shows", True, error(True, "the error"))]
        facts += [("the next line", nc.REST_ERROR_WORD, _said(c, "mdi", text="G53 G0 X310")),
                  ("it moved X by", 0.0, moved(REST_START[0])),
                  ("the error still stands", True, c.status.get("controller_error")),
                  ("the task's mode", MDI, c.status.get("task_mode")),
                  ("Manual", "taken", _said(c, "set_mode", mode=MANUAL)),
                  ("the error after Manual", False, error(False, "Manual cleared it", MANUAL)),
                  ("the mode after Manual", MANUAL, c.status.get("task_mode")),
                  ("the line after Manual", "ran", runs_to(310.0))]
        rows.append(nc.eval_rest("rest-typo", facts))

        # ── Manual chosen again ──
        c.request("set_mode", mode=MANUAL)
        _wait(c, lambda s: s.get("task_mode") == MANUAL and s.get("controller_error") is False, 5, "MANUAL, no error")
        facts = [("again without an error", nc.REST_CHANGED_WORD, _said(c, "set_mode", mode=MANUAL, reselect=True)),
                 ("the injected error", True, inject()),
                 ("the plain choice", "taken", _said(c, "set_mode", mode=MANUAL))]
        time.sleep(REST_SETTLE_S)
        facts += [("the error behind it", True, c.status.get("controller_error")),
                  ("a line", nc.REST_ERROR_WORD, _said(c, "mdi", text="G53 G0 X320")),
                  ("it moved X by", 0.0, moved(310.0)),
                  ("the mode it left", MANUAL, c.status.get("task_mode")),
                  ("Manual again", "taken", _said(c, "set_mode", mode=MANUAL, reselect=True)),
                  ("the error after it", False, error(False, "Manual again cleared it", MANUAL)),
                  ("the line then", "ran", runs_to(320.0))]
        rows.append(nc.eval_rest("rest-reselect", facts))

        # ── a program start, with and without the spindle first ──
        path = _load_program(ctx, c, "native_rest.ngc", "G21 G90 G94\nG53 G0 X330\nM2\n")
        c.request("set_mode", mode=MANUAL)
        _wait(c, lambda s: s.get("task_mode") == MANUAL and s.get("controller_error") is False, 5, "MANUAL, no error")
        o = dict(c.preview_origin or {})
        facts = [("the injected error", True, inject()),
                 ("Cycle Start", nc.REST_ERROR_WORD, _said(c, "cycle_start")),
                 ("Run from line with the spindle", nc.REST_ERROR_WORD,
                  _said(c, "auto_run", line=2, file=str(path), version=o.get("version"), source=o.get("source"),
                        spindle_dir="forward", spindle_speed=1000))]
        spun, end = 0.0, time.monotonic() + REST_SETTLE_S
        while time.monotonic() < end:
            stat.poll()
            spun = max(spun, abs(stat.spindle[0]["speed"]), abs(stat.spindle[0]["direction"]))
            time.sleep(0.02)
        facts += [("the spindle", 0.0, float(spun)), ("X moved by", 0.0, moved(320.0)),
                  ("the mode they left", MANUAL, c.status.get("task_mode")),
                  ("Manual again", "taken", _said(c, "set_mode", mode=MANUAL, reselect=True)),
                  ("the error after it", False, error(False, "Manual again cleared it", MANUAL))]
        _when_free(c, "cycle_start")
        try:
            there(330.0)
            facts.append(("Cycle Start then", "ran", "ran"))
        except RuntimeError as e:
            facts.append(("Cycle Start then", "ran", str(e)))
        rows.append(nc.eval_rest("rest-start", facts))

        # ── another client's queued lines ──
        runs_to(300.0)
        _wait(c, lambda s: s.get("task_mode") == MDI, 5, "MDI")
        for line in ("G4 P0.4", "G53 G0 X304", "G4 P0.4", "G53 G0 X308", "G4 P0.4", "G53 G0 X312"):
            raw.mdi(line)
        refused, queued, end, x_at, said = 0, 0, time.monotonic() + 15, None, None
        while time.monotonic() < end:
            stat.poll()
            queued = max(queued, stat.queued_mdi_commands)
            x_at = round(stat.joint_actual_position[0], 2)
            said = _said(c, "mdi", text="G53 G0 X340")
            if said == "taken":
                break
            refused += 1
            time.sleep(0.02)
        try:
            there(340.0)
            ran = "ran"
        except RuntimeError as e:
            ran = str(e)
        row = nc.eval_rest("rest-foreign-queue", [
            ("lines waited in the queue", True, queued > 0), ("refused meanwhile", True, refused > 0),
            ("the gateway's line at last", "taken", said), ("X when it was sent", 312.0, x_at), ("it", "ran", ran)])
        rows.append({**row, "refused": refused, "most_queued": queued})
        rows += [_line_before_a_stop(ctx, c, stat), _line_before_a_stop(ctx, c, stat, off=True)]
        _when_free(c, "unload_file")
        return rows
    return ("rest", step)


RS_FILE, RS_LINE = "native_rfl_spindle.ngc", 3
RS_PROGRAM = "G21 G90 G94\nG4 P0\nG4 P0.5\nG53 G0 X330\nM5\nM2\n"
RS_RACES = 12           # tries to put an error between the spindle and the switch to AUTO
RS_END_S = 5.0          # the grace (1.5 s), the switch-off and its status


def rfl_spindle_cases():
    """3b-2 C on the real task: run from line starts the spindle, and an error
    another NML client puts in right behind it refuses the switch to AUTO.
    The spindle it started alone goes off again by itself, no warning is
    left and nothing moves; a spindle that ran BEFORE is not stopped — the
    warning stands until the operator stops it; and a start that succeeds
    hands the spindle to its program. The error has to land between two
    writes of the gateway: a lost race runs the program and is tried again."""
    def step(ctx):
        import threading
        import linuxcnc
        c, rows = ctx["client"], ctx.setdefault("rows", [])
        raw, stat = linuxcnc.command(), linuxcnc.stat()
        MANUAL, IDLE = linuxcnc.MODE_MANUAL, linuxcnc.INTERP_IDLE

        def spindle():
            stat.poll()
            return stat.spindle[0]["direction"], round(stat.spindle[0]["speed"])

        def at_rest(what, mode=None):
            _wait(c, lambda s: s.get("interp_state") == IDLE and s.get("inpos") is True
                  and s.get("controller_error") is False and mode in (None, s.get("task_mode")), 20, what)
            time.sleep(0.3)

        def start():
            o = dict(c.preview_origin or {})
            return _said(c, "auto_run", line=RS_LINE, file=o.get("file"), version=o.get("version"),
                         source=o.get("source"), spindle_dir="forward", spindle_speed=1000)

        def raced(before):
            """One refused start with the spindle out; how many tries it took."""
            for n in range(1, RS_RACES + 1):
                stop = threading.Event()
                mine = linuxcnc.stat()

                def disturb():
                    while not stop.is_set():
                        mine.poll()
                        if round(mine.spindle[0]["speed"]) == 1000:
                            raw.mdi("G4 P0")        # refused outside MDI: the error stands
                            return
                        time.sleep(0.0005)
                t = threading.Thread(target=disturb, daemon=True)
                t.start()
                try:
                    said = start()
                finally:
                    stop.set()
                    t.join(5)
                if said != "taken":
                    return n, said
                _wait(c, lambda s: _near(s, (330.0, REST_START[1], REST_START[2]), 0.02), 20, "the program's move")
                _wait(c, lambda s: s.get("interp_state") == IDLE and s.get("inpos") is True, 20, "the program's end")
                time.sleep(0.3)
                clear()
                _to(c, *REST_START)
                before()
            return RS_RACES, "the race was never won"

        def clear():
            _said(c, "set_mode", mode=MANUAL)
            if c.status.get("controller_error"):
                _said(c, "set_mode", mode=MANUAL, reselect=True)
            at_rest("MANUAL, no error", MANUAL)

        def settle(want):
            """Until the spindle reads `want`, at most RS_END_S; what it reads then."""
            end = time.monotonic() + RS_END_S
            while spindle() != want and time.monotonic() < end:
                time.sleep(0.02)
            return spindle()

        _to(c, *REST_START)
        _load_program(ctx, c, RS_FILE, RS_PROGRAM)
        c.request("spindle_stop")
        clear()

        # ── the spindle stood: it goes off again by itself ──
        n, said = raced(lambda: None)
        x0 = _pos(c.status, 0)
        went = settle((0, 0))
        time.sleep(2.0)            # past the grace: a warning would show
        rows.append({**nc.eval_rest("rfl-spindle-back", [
            ("the start", nc.REST_ERROR_WORD, said), ("the spindle", (0, 0), went), ("still", (0, 0), spindle()),
            ("no warning", True, c.rfl_spindle_open is None),
            ("X moved by", 0.0, round(abs(_pos(c.status, 0) - x0), 2))]), "tries": n})
        clear()

        # ── it ran before: never stopped, said instead ──
        def turning():
            c.request("spindle_forward", speed=500)
            settle((1, 500))
        turning()
        n, said = raced(turning)
        time.sleep(RS_END_S)
        warned, still = c.rfl_spindle_open, spindle()
        c.request("spindle_stop")
        off = settle((0, 0))
        time.sleep(0.5)
        rows.append({**nc.eval_rest("rfl-spindle-ran-before", [
            ("the start", nc.REST_ERROR_WORD, said), ("the spindle runs on", (1, 1000), still),
            ("the warning", True, warned is not None), ("the operator's stop", (0, 0), off),
            ("the warning after it", True, c.rfl_spindle_open is None)]), "tries": n, "warning": warned})
        clear()

        # ── the start succeeds: the program has the spindle ──
        said, seen, end = start(), [], time.monotonic() + 20
        while time.monotonic() < end:
            seen.append(spindle())
            if _near(c.status, (330.0, REST_START[1], REST_START[2]), 0.02):
                break
            time.sleep(0.02)
        at_rest("the program's end")
        time.sleep(2.0)
        rows.append(nc.eval_rest("rfl-spindle-handed-over", [
            ("the start", "taken", said), ("on until its last move", True, bool(seen) and set(seen[:-3]) == {(1, 1000)}),
            ("off at its M5", (0, 0), spindle()), ("no warning", True, c.rfl_spindle_open is None)]))
        clear()
        _when_free(c, "unload_file")
        return rows
    return ("rfl-spindle", step)


def _pos(st, axis):
    pos = st.get("joint_pos")
    return pos[axis] if isinstance(pos, list) and len(pos) > axis else None


def _vel(st):
    v = st.get("current_vel")
    return abs(v) if isinstance(v, (int, float)) else None   # unknown stays unknown, never 0


def _near(st, target, tol=0.01) -> bool:
    pos = st.get("joint_pos") or []
    return len(pos) >= len(target) and all(abs(p - t) <= tol for p, t in zip(pos, target))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", type=Path, required=True)
    ap.add_argument("--commit", default="HEAD")
    ap.add_argument("--profile", default="3axis_xyz", choices=sorted(PROFILES))
    ap.add_argument("--variant", choices=VARIANTS, help="a step-3 variant: its own run and instance")
    ap.add_argument("--lock-wait", type=float, default=0.0,
                    help="seconds to queue for the heavy lock like a gate (default 0: refused when it is held)")
    a = ap.parse_args(argv)
    if not in_restore_unit():
        print("native_run: runs only in the user unit `native-run` with the restore as its ExecStopPost (see --help)")
        return 2
    from test_support.system_host import SystemHost
    joints = PROFILES[a.profile][1]
    base = [make_tree(a.commit, a.profile), make_copy(a.profile), start_copy(), connect_client(), servo_device()]
    if a.variant == "latch-delayed":
        steps = base + [latch_order(), latch_cases(a.variant)]
    elif a.variant == "jog-lease":
        steps = base + [home_cases(joints), jog_lease_cases()]
    elif a.variant == "parse-basis":
        steps = base + [home_cases(joints), parse_basis_cases()]
    elif a.variant == "p2b-builds":
        steps = base + [home_cases(joints), builds_cases()]
    elif a.variant == "p2b":
        steps = base + [home_cases(joints), p2b_cases()]
    elif a.variant == "p4":
        steps = base + [estop_reset_cases(), error_line_cases()]
    elif a.variant == "p5":
        steps = base + [home_cases(joints), calibration_cases(), procedure_cases()]
    elif a.variant == "sl":
        steps = base + [home_cases(joints), sl_cases()]
    elif a.variant == "sl-noclock":
        # the copy without the servo clock: stripped after the copy's checks,
        # before LinuxCNC starts
        steps = (base[:2] + [strip_servo_clock()] + base[2:]
                 + [home_cases(joints), sl_noclock_cases()])
    elif a.variant == "abort":
        steps = base + [home_cases(joints), abort_cases()]
    elif a.variant == "right":
        steps = base + [home_cases(joints), right_cases()]
    elif a.variant == "rest":
        steps = base + [home_cases(joints), rest_cases()]
    elif a.variant == "rfl-spindle":
        steps = base + [home_cases(joints), rfl_spindle_cases()]
    elif a.variant == "last-screen":
        steps = base + [home_cases(joints), last_screen_cases()]
    else:
        steps = base + [home_cases(joints), jog_cases(joints), plateau_cases(), goto_cases(),
                        io_cases(), probe_cases(), surface_cases(), m600_cases(), m6_hold_case(), ts_sync_cases(), rfl_cases(),
                        right_cases(), disconnect_cases(), clients_cases(), latch_cases()]
    acquired = False
    try:
        # --lock-wait queues like a gate (central Abort's natives: the lock was
        # never free for a wait-0 taker while gates queued — 100 min of probes)
        with heavy_lock("native_run", wait=a.lock_wait):
            acquired = True
            try:
                report = run(SystemHost(), steps, a.run_dir)
            except rl.TakeOverRefused as e:
                # refused before anything was touched (record): no LAN instance
                # running, or a trip that is the operator's — named, never a
                # traceback (package 4: a down LAN sim was a TypeError)
                if a.run_dir.is_dir():
                    write_json(a.run_dir / "report.json", {"verdict": "REFUSED", "refused": str(e), "variant": a.variant})
                print(f"native_run: refused — {e}")
                return 2
    except TimeoutError as e:
        if acquired:
            raise
        print(f"native_run: the heavy lock stayed held — {e}")
        return 2
    report["variant"] = a.variant
    report["verdict"] = verdict(report)
    write_json(a.run_dir / "report.json", report)
    print(f"native_run: {report['verdict']} — restore {report['restore']['outcome']} → {a.run_dir / 'report.json'}")
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
