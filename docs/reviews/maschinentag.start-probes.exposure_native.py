#!/usr/bin/env python3
"""Start message, (b) — exposure probes for the fix package (local, never
committed; Codex R507 additions). The run tree of --commit, the 3-axis
profile, the native stage with its restore. Starts are the page's (attempt,
program id, the check claim); an ask is answered `unchecked` so the probe
runs. Each state is recorded twice: PASSIVE first (the status as it is), then
the interpreter through a DEBUG MDI (a mode switch and a synch — recorded as
such), and the parameter file as the last synch wrote it.

B0 the first case before ANY coordinated motion (no valid motion tag):
   MDI G55, G43 H1, G92 X1; a program reading G49 / G92.1 / M2 ahead; abort
   in the dwell — which status fields stay stale without a restore.
B1 the strip's fixture choice (MDI G55), then a REAL-length program naming
   its own G54, T1 M600, G43 H1 — abort (i) during its M600, (ii) mid-run,
   (iii) near the end.
B2 the same active WCS with changed values and rotation read ahead.
B3 G43 H1 → G43 H2 read ahead (G43 stays).
B4 G92 / G52: on and off read ahead; the motion tag with and without G92 —
   which hook delivers the status's G92 (G92a / G92b).
B5 a repeated abort.
B6 E-Stop, machine off, an interpreter error in a run, an aborted MDI
   (T1 M600 by MDI, inside its remap), AUTO→MANUAL and a program change.
B7 the inactive-slot G10 ONCE with a program that selects that row.
R  recovery candidates from the P2 state, each with its side effects:
   MDI toggle, an M2-only program, Unload (abort + reset_interpreter).
T  the tell: the status's active codes against its fixture index (what the
   strip's active-codes button and the WCS title read).
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

DWELL = (
    "(exposure: dwell first)\n"
    "G21 G90 G17 G94\n"
    "G4 P4\n"
    "{body}"
    "M2\n")


def real_program(lines: int = 500) -> str:
    out = ["(exposure: real length — its own fixture, M600, G43)", "G21 G90 G94 G17", "G54", "T1 M600",
           "G43 H1", "G0 X10 Y10"]
    x, y = 10.0, 10.0
    for i in range(lines):
        # a square zig-zag inside 10..90, 5 mm steps at F3000
        if i % 2 == 0:
            x = 90.0 if x < 50 else 10.0
            out.append(f"G1 X{x:.1f} F3000")
        else:
            y = 10.0 + ((i // 2) % 16) * 5.0
            out.append(f"G1 Y{y:.1f} F3000")
    out += ["G0 X10 Y10", "M2"]
    return "\n".join(out) + "\n"


DEBUG_KEYS = {
    "p5220": "#5220", "coord": "#<_coord_system>", "p5210": "#5210", "p5211": "#5211", "p5212": "#5212",
    "tlo_on": "#<_tool_offset>", "p5400": "#5400", "p5403": "#5403", "ix": "#<_x>", "iy": "#<_y>", "iz": "#<_z>",
    "p5221": "#5221", "p5222": "#5222", "p5230": "#5230", "p5241": "#5241", "p5242": "#5242", "p5250": "#5250",
    "p5261": "#5261",
}
VAR_KEYS = ("5210", "5211", "5212", "5220", "5221", "5222", "5230", "5241", "5242", "5250", "5261")


class CaseStop(RuntimeError):
    pass


def make_step(nr):
    def step(ctx):
        c = ctx["client"]
        sys.path.insert(0, str(Path(ctx["tree"]) / "lcnc-gateway"))
        import gateway_util as gu
        rep = ctx["report"].setdefault("exposure", {"cases": {}, "case_errors": {}})
        ini = Path(ctx["ini"])
        var_file = None
        for line in ini.read_text().splitlines():
            m = re.match(r"\s*PARAMETER_FILE\s*=\s*(\S+)", line)
            if m:
                var_file = (ini.parent / m.group(1)).resolve()
        rb_log: list = []
        orig_take = c.take

        def take(msg, confirmed=None):
            out = orig_take(msg, confirmed)
            if isinstance(msg, dict) and "run_basis" in msg:
                rb = msg.get("run_basis")
                if rb and (not rb_log or rb_log[-1][1] != rb):
                    rb_log.append((time.monotonic(), rb))
            return out
        c.take = take

        def settle(quiet=3.0, timeout=90.0):
            t_ok = None
            t0 = time.monotonic()
            while time.monotonic() - t0 < timeout:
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
            return {"settled": False, "s": round(time.monotonic() - t0, 2)}

        def pub():
            return (c.preview_origin or {}).get("version")

        def wait_pub(v0, label, timeout=90.0):
            t0 = time.monotonic()
            while time.monotonic() - t0 < timeout:
                if pub() is not None and pub() != v0 and c.preview_refresh is None:
                    return {"from": v0, "to": pub(), "s": round(time.monotonic() - t0, 2), "settle": settle()}
                time.sleep(0.1)
            raise CaseStop(f"{label}: no new publication within {timeout} s (from {v0})")

        def passive():
            st = c.status
            keys = ("gcodes", "mcodes", "g5x_index", "g5x_offset", "rotation_xy", "g92_offset", "tool_offset",
                    "tool_in_spindle", "task_mode", "interp_state", "active_file", "program_id", "feed_override",
                    "spindle_override", "rapid_override", "spindle_speed", "spindle_direction", "flood", "mist",
                    "machine_pos", "work_pos", "homed_joints", "enabled", "is_estop", "is_enabled")
            out = {k: st.get(k) for k in keys}
            out["term"] = gu.coordinate_state_contradiction(st.get("gcodes"), st.get("g5x_index"), st.get("tool_offset"))
            out["pub"] = pub()
            return out

        def var_read():
            if var_file is None:
                return {"file": None}
            try:
                s = os.stat(var_file)
                vals = {}
                for line in var_file.read_text().splitlines():
                    p = line.split()
                    if len(p) >= 2 and p[0] in VAR_KEYS:
                        vals[p[0]] = float(p[1])
                return {"ino": s.st_ino, "mtime": s.st_mtime, "vals": vals}
            except OSError as e:
                return {"error": repr(e)}

        def debug_read(tries=3):
            body = " ".join(f"{k}={v}" for k, v in DEBUG_KEYS.items())
            for _ in range(tries):
                k = int(time.monotonic() * 1000) % 10**9
                while "3116" in f"(DEBUG,EXPO{k} {body})":
                    k += 1
                tag = f"EXPO{k}"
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

        def state(with_interp=True):
            out = {"passive": passive(), "var_passive": var_read()}
            if with_interp:
                out["interp"] = debug_read()
                out["after_read"] = {"passive": passive(), "var": var_read()}
            return out

        attempt = {"n": 0}

        def raw(cmd, timeout=30.0, **kw):
            c.send({"cmd": cmd, **kw})
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                try:
                    r = c.replies.get(timeout=0.5)
                except Exception:  # noqa: BLE001 - queue.Empty
                    continue
                if r.get("cmd") == cmd:
                    return {k: v for k, v in r.items() if k != "type"}
            return {"no_reply": True}

        def new_rb(n0, last):
            new = [r for _, r in rb_log[n0:] if r.get("run_id") != last]
            return new[-1] if new else None

        def page_start(cmd="cycle_start"):
            """A page start; an ask answered `unchecked` (the probe runs)."""
            attempt["n"] += 1
            n0 = len(rb_log)
            last = rb_log[-1][1].get("run_id") if rb_log else None
            base = {"attempt": attempt["n"], "program_id": c.status.get("program_id"),
                    "check": {"calc": "ended", "result": "full-clear", "version": pub()}}
            out = {"t0": time.monotonic()}
            r = raw(cmd, **base)
            out["reply"] = r
            if not r.get("ok") and isinstance(r.get("ask"), dict):
                a = r["ask"]
                out["ask"] = {k: a.get(k) for k in ("at", "why", "verified", "reason", "offers")}
                r = raw(cmd, **base, consent={"ask_id": a["ask_id"], "kind": "unchecked"})
                out["consent_reply"] = r
            end = time.monotonic() + 5
            while time.monotonic() < end and r.get("ok"):
                rb = new_rb(n0, last)
                if rb is not None and rb.get("state") in ("sent", "unsent"):
                    out["run_basis"] = {k: rb.get(k) for k in ("run_id", "state", "verified", "why", "version")}
                    break
                time.sleep(0.02)
            return out

        def abort_at(t0, after):
            while time.monotonic() - t0 < after:
                time.sleep(0.05)
            r = raw("abort")
            return {"abort": r, "settle": settle()}

        def mdi(text, deadline=60.0):
            r = nr._routine(c, text, require_busy=False, deadline=deadline)
            return {"text": text, "errors": r.get("errors"), "settle": settle()}

        def load(name, text):
            v = pub()
            nr._load_program(ctx, c, name, text, timeout=120)
            try:
                return {"pub": wait_pub(v, f"load {name}")}
            except CaseStop as e:
                return {"pub": f"none: {e}"}

        def reset_fixtures():
            for line in ("G54", "G92.1", "G49", "G10 L2 P1 X0 Y0 Z0 R0", "G10 L2 P2 X50 Y30 Z0 R10",
                         "G10 L2 P3 X0 Y0 Z0 R0"):
                nr._short(c, line)
            # the status in step again: set_wcs on the interpreter's own G54
            raw("set_wcs", target="G54", x=0.0)
            settle()

        def case(name, fn):
            try:
                rep["cases"][name] = fn()
            except CaseStop as e:
                rep["case_errors"][name] = f"stopped: {e}"
            except Exception as e:  # noqa: BLE001
                import traceback
                rep["case_errors"][name] = f"{type(e).__name__}: {e} | {traceback.format_exc()[-800:]}"
            try:
                if c.status.get("interp_state") != 1:
                    raw("abort")
                    settle()
            except Exception:  # noqa: BLE001
                pass

        # ---- B0: before ANY coordinated motion (homing is no TP motion) ----
        nr._home_joints(c, 3)

        def b0():
            out = {"mdi": [mdi("G55"), mdi("G43 H1"), mdi("G92 X1")]}
            out["load"] = load("expo_b0.ngc", DWELL.format(body="G49\nG92.1\nG0 X10 Y10\n"))
            out["before"] = state(with_interp=False)
            s = page_start()
            out["start"] = s
            out["abort"] = abort_at(s["t0"], 1.0)
            out["after"] = state()
            return out
        case("B0_no_motion_tag", b0)
        reset_fixtures()
        nr._routine(c, "G53 G0 Z0", require_busy=False, deadline=60.0)
        nr._routine(c, "G53 G0 X0 Y0", require_busy=False, deadline=60.0)

        # ---- (a) again, clean: the routine sequences on a publication of
        # the status as it is (the first run's A2–A4 met the index-only edge
        # its own resync left: "another fixture")
        sig_prog = "(signal)\nG21 G90 G17 G94\nG4 P4\nG0 X10 Y10\nG4 P3\nM2\n"

        def a_clean():
            out = {"load": load("expo_signal.ngc", sig_prog), "state": passive()}
            s = page_start()
            out["A2_run"] = s
            out["A2_end"] = settle(timeout=60)
            s = page_start()
            out["A2_start_after_m2"] = s
            out["A2_abort"] = abort_at(s["t0"], 0)
            s = page_start()
            out["A3_start_after_abort"] = s
            out["A3_abort"] = abort_at(s["t0"], 0)
            out["A4_jog"] = {"jog": raw("jog_incr", axis=0, vel=10.0, distance=2.0), "settle": settle()}
            s = page_start()
            out["A4_start_after_jog"] = s
            out["A4_abort"] = abort_at(s["t0"], 0)
            out["after"] = passive()
            return out
        case("A_clean_routine_starts", a_clean)

        # ---- B1: the strip's choice, then a real-length program ----
        real = real_program()

        def b1():
            from test_support import tool_change as tc
            out = {"load": load("expo_real.ngc", real)}
            n = real.count("\n")
            for label in ("i_during_m600", "ii_mid_run", "iii_near_end"):
                r = {"g55": mdi("G55"), "before": state(with_interp=False)}
                cursor = len(c.frames)
                s = page_start()
                r["start"] = s
                t0 = s["t0"]
                if label == "i_during_m600":
                    def done(t, st, t0=t0):
                        return time.monotonic() - t0 >= 3.0
                elif label == "ii_mid_run":
                    def done(t, st):
                        return (st.get("motion_line") or 0) >= 250
                else:
                    def done(t, st):
                        return (st.get("motion_line") or 0) >= n - 12
                try:
                    served = tc.serve(c, tc.ToolChanges([1]), done, 600.0, cursor)
                    r["served"] = len(served)
                except tc.ToolChangeError as e:
                    r["serve_error"] = str(e)
                r["abort"] = {"at_line": c.status.get("motion_line"), "t": round(time.monotonic() - t0, 2),
                              **abort_at(time.monotonic(), 0)}
                r["after"] = state()
                out[label] = r
                reset_fixtures()
            return out
        case("B1_real_program", b1)

        # ---- B2 .. B5 ----
        def stale_case(name, prep, body, after=1.0, label_after="after"):
            out = {"prep": [mdi(x) for x in prep]}
            out["load"] = load(f"expo_{name}.ngc", DWELL.format(body=body))
            out["before"] = state(with_interp=False)
            s = page_start()
            out["start"] = s
            out["abort"] = abort_at(s["t0"], after)
            out[label_after] = state()
            return out

        case("B2_same_wcs_new_values", lambda: stale_case("b2", ["G54"], "G10 L2 P1 X5 R5\nG0 X10 Y10\n"))
        reset_fixtures()
        case("B3_g43_other_h", lambda: stale_case("b3", ["G43 H1"], "G43 H2\nG0 X10 Y10\n"))
        reset_fixtures()
        case("B4_g92_on_read_ahead", lambda: stale_case("b4a", ["G92.1"], "G92 X3\nG0 X10 Y10\n"))
        reset_fixtures()
        case("B4_g92_off_read_ahead", lambda: stale_case("b4b", ["G92 X1"], "G92.1\nG0 X10 Y10\n"))
        reset_fixtures()
        case("B4_g52_on_read_ahead", lambda: stale_case("b4c", ["G92.1"], "G52 X2\nG0 X10 Y10\n"))
        reset_fixtures()
        # G92a: the last motion WITHOUT G92, then G92 X1 by MDI: the restore
        # compares the tag's G92.2 with the interpreter's G92.3
        case("B4_g92a_tag_without_g92", lambda: stale_case("b4d", ["G92.1", "G0 X5", "G92 X1"], "G0 X10 Y10\n"))
        reset_fixtures()
        # G92b: G92 X1, then a motion WITH it applied (the tag has G92)
        case("B4_g92b_tag_with_g92", lambda: stale_case("b4e", ["G92.1", "G92 X1", "G0 X5"], "G0 X10 Y10\n"))
        reset_fixtures()

        def b5():
            out = stale_case("b5", ["G55"], "G0 X10 Y10\n")
            out["abort2"] = {"abort": raw("abort"), "settle": settle()}
            out["after2"] = state()
            s = page_start()
            out["start2"] = s
            out["abort3"] = abort_at(s["t0"], 1.0)
            out["after3"] = state()
            return out
        case("B5_repeated_abort", b5)
        reset_fixtures()

        # ---- B6 ----
        def b6_estop(which):
            def fn():
                # off the switches first: a lost homing re-homes from there
                nr._to(c, *nr.HOME_OFF_SWITCH)
                out = {"prep": [mdi("G55")]}
                out["load"] = load(f"expo_{which}.ngc", DWELL.format(body="G0 X10 Y10\n"))
                s = page_start()
                out["start"] = s
                while time.monotonic() - s["t0"] < 1.0:
                    time.sleep(0.05)
                out["stop"] = raw("estop" if which == "estop" else "machine_off")
                time.sleep(2.0)
                out["stopped"] = state(with_interp=False)
                if which == "estop":
                    out["estop_reset"] = raw("estop_reset", timeout=30)
                out["machine_on"] = raw("machine_on", timeout=30)
                time.sleep(1.0)
                out["homed_after_on"] = c.status.get("homed_joints")
                if not all(c.status.get("homed_joints") or [False]):
                    raw("home_all")
                    nr._wait(c, lambda st: (st.get("homed_joints") or []) == [True] * 3 and st.get("inpos"), 90,
                             "homed again")
                out["settle"] = settle()
                out["after"] = state()
                return out
            return fn
        case("B6_estop", b6_estop("estop"))
        reset_fixtures()
        case("B6_machine_off", b6_estop("machine_off"))
        reset_fixtures()

        def b6_error():
            out = {"prep": [mdi("G54")]}
            out["load"] = load("expo_err.ngc", DWELL.format(body="G55\nG1 X5 F0\nG0 X10 Y10\n"))
            s = page_start()
            out["start"] = s
            out["settle"] = settle()
            out["errors"] = [(k, x) for _, k, x in c.errors[-6:]]
            out["after"] = state()
            return out
        case("B6_interp_error", b6_error)
        reset_fixtures()

        def b6_mdi():
            ts = {**nr._vars(c, nr.TOOLSETTER_VARS), 3005: nr.M600_SLOW}
            out = {"prep": [mdi("G55")], "before": state(with_interp=False)}
            t0 = time.monotonic()
            c.send({"cmd": "mdi", "text": "T1 M600", "vars": {str(k): v for k, v in ts.items()}})
            while time.monotonic() - t0 < 4.0:
                time.sleep(0.05)
            out["abort"] = {"abort": raw("abort"), "settle": settle()}
            out["after"] = state()
            return out
        case("B6_aborted_mdi_remap", b6_mdi)
        reset_fixtures()

        def b6_mode():
            out = stale_case("b6m", ["G55"], "G0 X10 Y10\n")
            out["manual"] = raw("set_mode", mode=1)
            time.sleep(1.0)
            out["after_manual"] = state(with_interp=False)
            out["load_other"] = load("expo_other.ngc", DWELL.format(body="G0 X20 Y20\n"))
            out["after_load"] = state()
            return out
        case("B6_auto_to_manual_and_program_change", b6_mode)
        reset_fixtures()

        # ---- B7: the inactive slot, a program that selects it ----
        def b7():
            out = {"load": load("expo_g56.ngc", "G21 G90 G17 G94\nG56\nG4 P2\nG0 X10 Y10\nG4 P3\nM2\n")}
            out["raw_g10"] = mdi("G10 L2 P3 X7")
            out["before"] = state(with_interp=False)
            s = page_start()
            out["start"] = s
            while time.monotonic() - s["t0"] < 4.5:
                time.sleep(0.05)
            out["sample"] = {"machine_pos": c.status.get("machine_pos"), "motion_line": c.status.get("motion_line")}
            out["end"] = settle()
            out["after"] = state(with_interp=False)
            out["clean"] = mdi("G10 L2 P3 X0")
            return out
        case("B7_inactive_slot_selected", b7)
        reset_fixtures()

        # ---- R: recovery candidates from the P2 state, with side effects ----
        def stale_p2(name):
            out = {"prep": [mdi("G55")]}
            out["load"] = load(f"expo_{name}.ngc", DWELL.format(body="G0 X10 Y10\n"))
            s = page_start()
            out["start"] = s
            out["abort"] = abort_at(s["t0"], 1.0)
            out["stale"] = state(with_interp=False)
            return out

        def r_toggle():
            out = stale_p2("r1")
            out["g55"] = mdi("G55")
            out["mid"] = state(with_interp=False)
            out["g54"] = mdi("G54")
            out["after"] = state()
            return out
        case("R1_mdi_toggle", r_toggle)
        reset_fixtures()

        def r_m2():
            out = stale_p2("r2")
            out["load_m2"] = load("expo_m2only.ngc", "M2\n")
            out["start_m2"] = page_start()
            out["settle"] = settle()
            out["after"] = state()
            return out
        case("R2_m2_only_program", r_m2)
        reset_fixtures()

        def r_unload():
            out = stale_p2("r3")
            out["before_unload"] = state(with_interp=False)
            out["unload"] = raw("unload_file", timeout=60)
            out["settle"] = settle()
            out["after"] = state()
            return out
        case("R3_unload_reset_interpreter", r_unload)
        reset_fixtures()
        rep["errors"] = [(k, x) for _, k, x in c.errors[-60:]]
        return []
    return ("exposure", step)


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
        print("exposure_native: runs only in the user unit `native-run` with the restore as its ExecStopPost")
        return 2
    steps = [nr.make_tree(a.commit, "3axis_xyz"), nr.make_copy("3axis_xyz"), nr.start_copy(), nr.connect_client(),
             make_step(nr)]
    with heavy_lock("startplan", wait=3600):
        try:
            report = nr.run(SystemHost(), steps, a.run_dir)
        except rl.TakeOverRefused as e:
            print(f"exposure_native: refused — {e}")
            return 2
    nr.write_json(a.run_dir / "report.json", report)
    print(f"exposure_native: {'error: ' + report['error'] if report.get('error') else 'done'} — restore "
          f"{report['restore']['outcome']} → {a.run_dir / 'report.json'}")
    return 0 if not report.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
