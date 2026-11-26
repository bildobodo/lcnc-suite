#!/usr/bin/env python3
"""Start message, Step-0 follow-up P1–P3 (+P4 a/b/c/e) — local, never
committed. The VM's real LinuxCNC (3-axis profile) through the native stage:
run tree of --commit (dbd14cab, the unchanged product), confined copy,
restore as the unit's ExecStopPost.

G54 X0 Y0 R0, G55 X50 Y30 R10 — clearly unequal. The probe program has NO
fixture word: a 4 s dwell, ONE rapid G0 X10 Y10, a 3 s dwell, M2. Machine
position during the second dwell: G54 → X10 Y10; G55 (R10) → X58.11 Y41.58.

P1: MDI G55, start, abort in the first dwell (the interpreter has read ahead
    to M2), then run the program to its end and read the machine position.
P2: re-create that state, let an INACTIVE fixture write (G10 L2 P3) re-parse
    at idle, start: is the record VERIFIED, and where does the machine go?
P3: after an abort, every modal status field against the interpreter's own
    values (DEBUG: #5220, _coord_system, #5210–#5213, _tool_offset, #5400,
    #5403, _x/_y/_z), with a program that also reads G49 and G92.1 ahead.
P4: a run to M2 then start; an abort with no change then start; a jog then
    start; unhome + home then start (verdicts only — the start variant runs
    them with the question). The resync controls: the strip's WCS choice
    (MDI G54), Offsets' set_wcs G54, a DRO touch-off.
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

PROGRAM = (
    "(start-message P1-P3 probe: no fixture word)\n"
    "G21 G90 G17 G94\n"
    "G4 P4\n"
    "G0 X10 Y10\n"
    "G4 P3\n"
    "M2\n")

# P3: the same, plus G49 and G92.1 read ahead (executed only after the dwell)
PROGRAM_MODAL = (
    "(start-message P3 probe: modal read-ahead)\n"
    "G21 G90 G17 G94\n"
    "G4 P4\n"
    "G49\n"
    "G92.1\n"
    "G0 X10 Y10\n"
    "M2\n")

DEBUG_KEYS = {
    "p5220": "#5220", "coord": "#<_coord_system>", "p5210": "#5210", "p5211": "#5211", "p5212": "#5212",
    "p5213": "#5213", "tlo_on": "#<_tool_offset>", "p5400": "#5400", "p5403": "#5403",
    "ix": "#<_x>", "iy": "#<_y>", "iz": "#<_z>", "p5221": "#5221", "p5241": "#5241", "p5250": "#5250",
}


def make_step(nr):
    def step(ctx):
        c = ctx["client"]
        rep = ctx["report"].setdefault("p1p3", {"seq": []})
        rb_log: list = []
        orig_take = c.take

        def take(msg, confirmed=None):
            if isinstance(msg, dict) and "run_basis" in msg:
                rb = msg.get("run_basis")
                if rb and (not rb_log or rb_log[-1][1] != rb):
                    rb_log.append((time.monotonic(), rb))
            return orig_take(msg, confirmed)
        c.take = take

        def settle(quiet=3.0, timeout=90.0):
            t_ok = None
            t0 = time.monotonic()
            end = t0 + timeout
            while time.monotonic() < end:
                st = c.status
                dd = c.drift_decision or {}
                busy = (c.preview_refresh is not None or dd.get("state") == "pending"
                        or st.get("interp_state") != 1)
                if busy:
                    t_ok = None
                elif t_ok is None:
                    t_ok = time.monotonic()
                elif time.monotonic() - t_ok >= quiet:
                    return {"settled": True, "s": round(time.monotonic() - t0, 2)}
                time.sleep(0.1)
            return {"settled": False, "s": round(time.monotonic() - t0, 2),
                    "refresh": c.preview_refresh, "drift": c.drift_decision,
                    "interp": c.status.get("interp_state")}

        def debug_read(tries=3):
            body = " ".join(f"{k}={v}" for k, v in DEBUG_KEYS.items())
            for _ in range(tries):
                k = int(time.monotonic() * 1000) % 10**9
                while "3116" in f"(DEBUG,PROBE{k} {body})":
                    k += 1
                tag = f"PROBE{k}"
                seen = len(c.errors)
                nr._short(c, f"(DEBUG,{tag} {body})")
                end = time.monotonic() + 3.0
                while time.monotonic() < end:
                    line = next((x for _, _, x in c.errors[seen:] if tag in x), None)
                    if line:
                        vals = dict(re.findall(r"(\w+)=(-?[\d.]+)", line))
                        return {k2: float(vals[k2]) if k2 in vals else None for k2 in DEBUG_KEYS}
                    time.sleep(0.05)
            return {k2: None for k2 in DEBUG_KEYS}

        def stat_view():
            s = c.status
            table = s.get("wcs_table") or []

            def row(i):
                r = table[i] if len(table) > i else {}
                return [r.get("x"), r.get("y"), r.get("z"), r.get("r")]
            gc = s.get("gcodes")
            return {"g5x_index": s.get("g5x_index"), "g5x_offset": (s.get("g5x_offset") or [None])[:3],
                    "g92_offset": (s.get("g92_offset") or [None])[:3], "rotation_xy": s.get("rotation_xy"),
                    "tool_offset_z": (s.get("tool_offset") or [None] * 3)[2], "tool_in_spindle": s.get("tool_in_spindle"),
                    "gcodes_5x": [g for g in (gc or []) if g is not None and 540 <= g <= 593],
                    "machine_pos": (s.get("machine_pos") or [None])[:3], "work_pos": (s.get("work_pos") or [None])[:3],
                    "task_mode": s.get("task_mode"), "interp_state": s.get("interp_state"),
                    "row_g54": row(0), "row_g55": row(1), "row_g56": row(2)}

        def snap():
            o = c.preview_origin or {}
            return {"version": o.get("version"), "reason": o.get("reason"), "drift": c.drift_decision}

        def state(label, interp=True):
            rec = {"label": label, "stat": stat_view(), "pub": snap()}
            if interp:
                rec["interp"] = debug_read()
                rec["stat_after_read"] = stat_view()
            rep["seq"].append(rec)
            return rec

        def new_rb(n0, last):
            new = [r for _, r in rb_log[n0:] if r.get("run_id") != last]
            return new[-1] if new else None

        def rb_view(rb):
            return None if rb is None else {k: rb.get(k) for k in (
                "run_id", "state", "verified", "why", "version", "start_line", "program_id")}

        def start(label, abort_after=0.0, sample_at=None, run_to_end=False):
            """Cycle Start; the record; abort at `abort_after` s (0: at once
            after the record) — or, with run_to_end, sample the machine
            position at `sample_at` s and wait for idle."""
            n0 = len(rb_log)
            last = rb_log[-1][1].get("run_id") if rb_log else None
            out = {"label": label}
            t0 = time.monotonic()
            try:
                out["reply"] = {k: v for k, v in c.request("cycle_start").items() if k != "type"}
            except Exception as e:  # noqa: BLE001
                out["reply_error"] = f"{type(e).__name__}: {e}"
                rep["seq"].append(out)
                return out
            end = time.monotonic() + 5
            rb = None
            while time.monotonic() < end:
                rb = new_rb(n0, last)
                if rb is not None and rb.get("state") in ("sent", "unsent"):
                    break
                time.sleep(0.02)
            out["run_basis"] = rb_view(rb)
            if run_to_end:
                if sample_at is not None:
                    while time.monotonic() - t0 < sample_at:
                        time.sleep(0.05)
                    out["sample"] = {"t": round(time.monotonic() - t0, 2), "machine_pos": (c.status.get("machine_pos") or [None])[:3],
                                     "work_pos": (c.status.get("work_pos") or [None])[:3],
                                     "g5x_index": c.status.get("g5x_index"), "motion_line": c.status.get("motion_line")}
                out["end"] = settle(timeout=60)
            else:
                while time.monotonic() - t0 < abort_after:
                    time.sleep(0.05)
                try:
                    c.request("abort")
                except Exception as e:  # noqa: BLE001
                    out["abort_error"] = f"{type(e).__name__}: {e}"
                out["after_abort"] = settle()
            out["rb_final"] = rb_view(new_rb(n0, last))
            rep["seq"].append(out)
            return out

        def mdi(text):
            r = nr._routine(c, text, require_busy=False, deadline=60.0)
            s = settle()
            rep["seq"].append({"label": f"MDI {text}", "errors": r.get("errors"), "settle": s})

        def req(label, cmd, **kw):
            try:
                r = {k: v for k, v in c.request(cmd, **kw).items() if k not in ("type", "table")}
            except Exception as e:  # noqa: BLE001
                r = {"error": f"{type(e).__name__}: {e}"}
            rep["seq"].append({"label": label, "reply": r, "settle": settle()})

        def load(name, text):
            nr._load_program(ctx, c, name, text, timeout=120)
            rep["seq"].append({"label": f"load {name}", "settle": settle()})

        def stale_g55(label):
            """MDI G55, start, abort in the first dwell (read-ahead to M2)."""
            mdi("G55")
            state(f"{label}: after MDI G55")
            start(f"{label}: start in G55, abort in the dwell", abort_after=1.0)
            state(f"{label}: after the abort")

        # ---- setup ----
        nr._home_joints(c, 3)
        for line in ("G54", "G92.1", "G49", "G10 L2 P1 X0 Y0 Z0 R0", "G10 L2 P2 X50 Y30 Z0 R10",
                     "G10 L2 P3 X0 Y0 Z0 R0"):
            nr._short(c, line)
        nr._routine(c, "G53 G0 Z0", require_busy=False, deadline=60.0)
        nr._routine(c, "G53 G0 X0 Y0", require_busy=False, deadline=60.0)
        load("start_p1p3.ngc", PROGRAM)
        state("baseline G54")
        start("baseline start", abort_after=0.0)
        state("after the baseline abort")

        # ---- P1 ----
        stale_g55("P1")
        mdi("G54")  # what the strip's WCS choice sends
        state("P1: after MDI G54 (the strip's WCS choice)")
        start("P1: the discriminating run (no fixture word)", run_to_end=True, sample_at=5.5)
        state("P1: after the run to M2")

        # ---- P2 ----
        stale_g55("P2")
        mdi("G10 L2 P3 X7")   # an inactive fixture: the table edge re-parses at idle
        state("P2: after G10 L2 P3 X7 (re-parse)")
        start("P2: start after the re-parse (verified?)", run_to_end=True, sample_at=5.5)
        state("P2: after the run to M2")
        mdi("G10 L2 P3 X0")

        # ---- the resync controls ----
        stale_g55("R")
        req("R: touchoff X=5 (DRO)", "touchoff", axes={"X": 5.0})
        state("R: after the DRO touch-off")
        req("R: set_wcs G54 x=0 (Offsets)", "set_wcs", target="G54", x=0.0)
        state("R: after set_wcs G54")
        start("R: start after set_wcs", abort_after=0.0)
        # put G55 back (the touch-off may have written it)
        mdi("G10 L2 P2 X50 Y30 Z0 R10")
        mdi("G54")

        # ---- P3: modal read-ahead ----
        load("start_p3_modal.ngc", PROGRAM_MODAL)
        mdi("G55")
        mdi("G43 H1")
        mdi("G92 X1 Y2")
        state("P3: before the start (G55 G43 H1 G92 X1 Y2)")
        start("P3: start, abort in the dwell", abort_after=1.0)
        state("P3: after the abort")
        start("P3: the next start's verdict", abort_after=0.0)
        mdi("G92.1")
        mdi("G49")
        req("P3: set_wcs G54 x=0 (resync)", "set_wcs", target="G54", x=0.0)
        mdi("G54")
        state("P3: cleaned up")

        # ---- P4 (verdicts) ----
        load("start_p1p3.ngc", PROGRAM)
        start("P4a: run to M2", run_to_end=True)
        start("P4a: start after a run to M2", abort_after=0.0)
        start("P4b: start after an abort with no change", abort_after=0.0)
        try:
            c.request("jog_incr", axis=0, vel=10.0, distance=2.0)
            rep["seq"].append({"label": "P4c: jog X+2", "settle": settle()})
        except Exception as e:  # noqa: BLE001
            rep["seq"].append({"label": "P4c: jog X+2", "error": f"{type(e).__name__}: {e}"})
        start("P4c: start after a jog", abort_after=0.0)
        try:
            c.request("unhome_all")
            nr._wait(c, lambda s: s.get("homed_joints") is not None and not any(s["homed_joints"]), 15, "unhomed")
            nr._home_joints(c, 3)
            rep["seq"].append({"label": "P4e: unhome + home", "settle": settle()})
        except Exception as e:  # noqa: BLE001
            rep["seq"].append({"label": "P4e: unhome + home", "error": f"{type(e).__name__}: {e}"})
        start("P4e: first start after homing", abort_after=0.0)
        state("end")
        rep["errors"] = [(k, x) for _, k, x in c.errors[-60:]]
        return []
    return ("p1p3", step)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scripts", type=Path, required=True)
    ap.add_argument("--run-dir", type=Path, required=True)
    ap.add_argument("--commit", required=True)
    a = ap.parse_args(argv)
    sys.path.insert(0, str(a.scripts.resolve() / "scripts"))
    import native_run as nr
    from test_support.heavy_lock import heavy_lock
    from test_support.system_host import SystemHost
    from test_support import restore_lan as rl
    if not nr.in_restore_unit():
        print("p1p3_native: runs only in the user unit `native-run` with the restore as its ExecStopPost")
        return 2
    steps = [nr.make_tree(a.commit, "3axis_xyz"), nr.make_copy("3axis_xyz"), nr.start_copy(), nr.connect_client(),
             make_step(nr)]
    with heavy_lock("startplan", wait=3600):
        try:
            report = nr.run(SystemHost(), steps, a.run_dir)
        except rl.TakeOverRefused as e:
            print(f"p1p3_native: refused — {e}")
            return 2
    nr.write_json(a.run_dir / "report.json", report)
    print(f"p1p3_native: {'error: ' + report['error'] if report.get('error') else 'done'} — restore "
          f"{report['restore']['outcome']} → {a.run_dir / 'report.json'}")
    return 0 if not report.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
