#!/usr/bin/env python3
"""F-G5X "NR-src" (Codex R509 MT509-01 / -02 / -03): which source delivers
the interpreter's REAL applied values? Local, never committed to the product.
The run tree of --commit, the 3-axis profile, the native stage, its restore.

Variant A (the shipped INI):
  TLO   T1 loaded; G43 H1, G43 H2 (H ≠ the loaded tool), G43.1 Z7, G43 H1 +
        G43.2 H2 (additive), G49 with T1 still loaded. Per case: STAT, the
        540x parameters (the SPINDLE tool's table entry), #<_tool_offset>,
        #<_x>…#<_z>, and the vector DERIVED from the standing machine
        position: machine − program − active row − G92 (rotation 0 here).
        (PY, …) without a [PYTHON] section: what the interpreter answers.
  INDEX G54, then #5220=2 by MDI: #5220 against #<_coord_system> and STAT;
        a move — which row applies; the var file after a synch. Stored
        against applied: #5221=5 by MDI with G54 active.
  G92   G92 X3, G92.2, G92.3, an M2 program, G52 X2 and M2 (persistence on).
  ABORT G91 + M50 P0 (+ M3/M8) at idle, abort with an EMPTY queue — in MDI
        and in AUTO idle: which of them the ON_ABORT_COMMAND hook reverts.
  ORDER every DEBUG read timed at the client (send, first idle frame,
        message); the gateway's own order from its trace (claim release on
        the DONE poll vs nml.error) — evaluated after the run.
Variant B (the copy's INI patched: DISABLE_G92_PERSISTENCE = 1 and a
  [PYTHON] section with an empty TOPLEVEL):
  G92 X3 then an M2 program: the parameters against the applied offset;
  (PY, …) reading `this.tool_offset` into an operator message.
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

DEBUG_KEYS = {
    "p5220": "#5220", "coord": "#<_coord_system>", "p5221": "#5221", "p5222": "#5222", "p5223": "#5223",
    "p5230": "#5230", "p5241": "#5241", "p5243": "#5243", "p5210": "#5210", "p5211": "#5211", "p5212": "#5212",
    "p5213": "#5213", "p5400": "#5400", "p5401": "#5401", "p5402": "#5402", "p5403": "#5403",
    "tlo_on": "#<_tool_offset>", "cur": "#<_current_tool>", "sel": "#<_selected_tool>",
    "metric": "#<_metric>", "metric_m": "#<_metric_machine>", "ix": "#<_x>", "iy": "#<_y>", "iz": "#<_z>",
}


def make_patch(variant):
    def step(ctx):
        if variant != "B":
            return []
        ini = Path(ctx["ini"])
        text = ini.read_text()
        out, done = [], False
        for line in text.splitlines():
            out.append(line)
            if line.strip() == "[RS274NGC]" and not done:
                out.append("DISABLE_G92_PERSISTENCE = 1")
                done = True
        py = ini.parent / "nrsrc_py"
        py.mkdir(exist_ok=True)
        (py / "toplevel.py").write_text("# NR-src: an empty toplevel — the Python plugin only\n")
        out += ["", "[PYTHON]", f"PATH_APPEND = {py}", f"TOPLEVEL = {py / 'toplevel.py'}"]
        ini.write_text("\n".join(out) + "\n")
        ctx["report"]["patched_ini"] = {"disable_g92_persistence": done, "python": str(py)}
        return []
    return ("patch", step)


def make_step(nr, variant):
    def step(ctx):
        c = ctx["client"]
        rep = ctx["report"].setdefault("nrsrc", {"cases": {}, "case_errors": {}, "reads": []})

        def settle(quiet=2.0, timeout=60.0):
            t_ok = None
            t0 = time.monotonic()
            while time.monotonic() - t0 < timeout:
                st = c.status
                dd = c.drift_decision or {}
                busy = ((c.preview_refresh is not None or dd.get("state") == "pending") and st.get("active_file")
                        or st.get("interp_state") != 1)
                if busy:
                    t_ok = None
                elif t_ok is None:
                    t_ok = time.monotonic()
                elif time.monotonic() - t_ok >= quiet:
                    return {"settled": True, "s": round(time.monotonic() - t0, 2)}
                time.sleep(0.05)
            return {"settled": False, "s": round(time.monotonic() - t0, 2)}

        def passive():
            st = c.status
            keys = ("gcodes", "mcodes", "g5x_index", "g5x_offset", "rotation_xy", "g92_offset", "tool_offset",
                    "tool_in_spindle", "task_mode", "interp_state", "machine_pos", "work_pos", "feed_override_enabled",
                    "spindle_speed", "spindle_direction", "flood", "mist", "active_file")
            return {k: st.get(k) for k in keys}

        def debug_read(label, tries=3):
            """The DEBUG reads, timed — the keys in groups that fit LinuxCNC's
            254-byte line: the send, the first idle status frame after it, the
            message's arrival at this client. One merged result."""
            groups, cur = [], []
            for k2, v2 in DEBUG_KEYS.items():
                trial = cur + [(k2, v2)]
                if len("(DEBUG,NRS000000000 " + " ".join(f"{a}={b}" for a, b in trial) + ")") > 240:
                    groups.append(cur)
                    cur = [(k2, v2)]
                else:
                    cur = trial
            if cur:
                groups.append(cur)
            merged = {}
            for gi, group in enumerate(groups):
                body = " ".join(f"{a}={b}" for a, b in group)
                got = None
                for attempt in range(tries):
                    k = int(time.monotonic() * 1000) % 10**9
                    while "3116" in f"(DEBUG,NRS{k} {body})":
                        k += 1
                    tag = f"NRS{k}"
                    seen_e, seen_f = len(c.errors), len(c.frames)
                    t_send = time.monotonic()
                    nr._short(c, f"(DEBUG,{tag} {body})")
                    t_done = time.monotonic()
                    end = time.monotonic() + 5.0
                    line, t_msg = None, None
                    while time.monotonic() < end:
                        hit = next(((t, x) for t, _, x in c.errors[seen_e:] if tag in x), None)
                        if hit:
                            t_msg, line = hit
                            break
                        time.sleep(0.01)
                    idle_t = next((t for t, st in c.frames[seen_f:] if t >= t_send and st.get("interp_state") == 1), None)
                    rep["reads"].append({"label": label, "group": gi, "tag": tag, "attempt": attempt, "t_send": t_send,
                                         "t_routine_end": t_done, "t_first_idle_frame": idle_t, "t_msg": t_msg})
                    if line:
                        got = dict(re.findall(r"(\w+)=(-?[\d.]+)", line))
                        break
                for a2, _ in group:
                    merged[a2] = float(got[a2]) if got and a2 in got else None
            return merged

        def derive(p, i):
            """The applied offsets derived from the standing machine position
            and the interpreter's program position (rotation 0 here):
            machine − program = row + G92 + TLO (per axis)."""
            m = (p.get("machine_pos") or [None] * 3)[:3]
            if i.get("ix") is None or None in m:
                return None
            idx = int(round(i["coord"])) if i.get("coord") else None
            row = {540: ("p5221", "p5222", "p5223"), 550: ("p5241", None, "p5243")}.get(idx)
            g92_on = i.get("p5210") == 1.0
            total = [m[0] - i["ix"], m[1] - i["iy"], m[2] - i["iz"]]
            g92 = [i.get("p5211") or 0.0, i.get("p5212") or 0.0, i.get("p5213") or 0.0] if g92_on else [0.0, 0.0, 0.0]
            rowv = [i.get(k) or 0.0 if k else None for k in row] if row else [None] * 3
            tlo_z = None if rowv[2] is None else total[2] - rowv[2] - g92[2]
            return {"total": [round(v, 6) for v in total], "row_params": rowv, "g92_params": g92,
                    "tlo_z_derived": None if tlo_z is None else round(tlo_z, 6),
                    "x_offset_derived_minus_g92": round(total[0] - g92[0], 6)}

        def snap(label):
            p = passive()
            i = debug_read(label)
            after = passive()
            return {"stat": p, "interp": i, "stat_after": after, "derived": derive(after, i)}

        def mdi(text, deadline=60.0, declared=()):
            r = nr._routine(c, text, require_busy=False, deadline=deadline, declared=list(declared))
            return {"text": text, "errors": [x for _, x in r.get("errors") or []][-4:], "settle": settle()}

        def raw(cmd, timeout=30.0, **kw):
            c.send({"cmd": cmd, **kw})
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                try:
                    r = c.replies.get(timeout=0.5)
                except Exception:  # noqa: BLE001
                    continue
                if r.get("cmd") == cmd:
                    return {k: v for k, v in r.items() if k != "type"}
            return {"no_reply": True}

        def case(name, fn):
            try:
                rep["cases"][name] = fn()
            except Exception as e:  # noqa: BLE001
                import traceback
                rep["case_errors"][name] = f"{type(e).__name__}: {e} | {traceback.format_exc()[-800:]}"

        def run_program(name, text):
            nr._load_program(ctx, c, name, text, timeout=120)
            settle()
            attempt = int(time.monotonic() * 1000) % 10**6
            v = (c.preview_origin or {}).get("version")
            base = {"attempt": attempt, "program_id": c.status.get("program_id"),
                    "check": {"calc": "ended", "result": "full-clear", "version": v}}
            r = raw("cycle_start", **base)
            if not r.get("ok") and isinstance(r.get("ask"), dict):
                r = raw("cycle_start", **base, consent={"ask_id": r["ask"]["ask_id"], "kind": "unchecked"})
            return {"reply": r, "settle": settle(timeout=60)}

        nr._home_joints(c, 3)
        for line in ("G54", "G92.1", "G49", "G90", "G10 L2 P1 X0 Y0 Z0 R0", "G10 L2 P2 X50 Y30 Z0 R0"):
            nr._short(c, line)
        nr._routine(c, "G53 G0 Z0", require_busy=False, deadline=60.0)
        nr._routine(c, "G53 G0 X10 Y10", require_busy=False, deadline=60.0)
        rep["tools"] = {t: nr._tool_z(c, t) for t in (1, 2, 3)}

        if variant == "A":
            def tlo():
                out = {"load_t1": mdi("T1 M6", declared=[1]), "base": snap("T1 loaded, G49")}
                for name, lines in (("G43_H1", ["G43 H1"]), ("G43_H2_not_loaded", ["G43 H2"]),
                                    ("G43_1_Z7", ["G43.1 Z7"]), ("G43_H1_plus_G43_2_H2", ["G43 H1", "G43.2 H2"]),
                                    ("G49_T1_loaded", ["G49"])):
                    out[name] = {"mdi": [mdi(x) for x in lines], "snap": snap(name)}
                try:
                    seen = len(c.errors)
                    out["py_comment"] = mdi(";py,print(this.tool_offset)")
                    time.sleep(0.5)
                    out["py_messages"] = [x for _, _, x in c.errors[seen:]][-4:]
                except Exception as e:  # noqa: BLE001
                    out["py_comment"] = f"{type(e).__name__}: {e}"
                out["after_py"] = snap("after PY")
                return out
            case("TLO", tlo)

            def index():
                out = {"g54": mdi("G54"), "base": snap("G54")}
                out["set5220"] = mdi("#5220=2")
                out["after_set"] = snap("#5220=2")
                out["move"] = mdi("G0 X12")
                out["after_move"] = snap("#5220=2 then G0 X12")
                out["manual"] = raw("set_mode", mode=1)
                time.sleep(1.0)
                out["mdi_again"] = mdi("G0 X10")
                out["after_mode_round"] = snap("after a mode round")
                out["var_5220"] = None
                try:
                    vf = Path(ctx["ini"]).parent / "xyz3" / "sim.var"
                    for ln in vf.read_text().splitlines():
                        if ln.split()[:1] == ["5220"]:
                            out["var_5220"] = ln
                except OSError as e:
                    out["var_5220"] = repr(e)
                out["restore"] = mdi("#5220=1")
                out["stored_vs_applied"] = {"mdi": mdi("#5221=5"), "snap": snap("#5221=5 with G54 active")}
                out["reselect_same"] = {"mdi": mdi("G54"), "snap": snap("G54 again")}
                out["reselect_round"] = {"mdi": [mdi("G55"), mdi("G54")], "snap": snap("G55 then G54")}
                out["clean"] = mdi("G10 L2 P1 X0")
                return out
            case("INDEX", index)

            def g92():
                out = {"g92": {"mdi": mdi("G92 X3"), "snap": snap("G92 X3")}}
                out["g92_2"] = {"mdi": mdi("G92.2"), "snap": snap("G92.2")}
                out["g92_3"] = {"mdi": mdi("G92.3"), "snap": snap("G92.3")}
                out["m2"] = {"run": run_program("nrsrc_m2.ngc", "M2\n"), "snap": snap("M2, persistence on")}
                out["g92_1"] = mdi("G92.1")
                out["g52"] = {"mdi": mdi("G52 X2"), "snap": snap("G52 X2")}
                out["g52_m2"] = {"run": run_program("nrsrc_m2b.ngc", "M2\n"), "snap": snap("G52 then M2")}
                out["clean"] = mdi("G92.1")
                return out
            case("G92", g92)

            def abort_effects():
                out = {}
                for mode in ("mdi", "auto"):
                    prep = [mdi("G91"), mdi("M50 P0"), mdi("M3 S500"), mdi("M8")]
                    if mode == "auto":
                        # AUTO and idle by the mode switch itself (emcTaskSetMode
                        # AUTO runs emcTaskAbort but not the abort hook): what
                        # the SWITCH reverts, apart from the abort's
                        prep.append(raw("set_mode", mode=2))
                        time.sleep(1.0)
                        prep.append({"after_switch": passive()})
                    before = snap(f"before an empty-queue abort ({mode})") if mode == "mdi" else {"stat": passive()}
                    a = raw("abort")
                    s = settle()
                    out[mode] = {"prep": prep, "before": before, "abort": a, "settle": s,
                                 "after": snap(f"after an empty-queue abort ({mode})")}
                    mdi("G90")
                    mdi("M5")
                    mdi("M9")
                    mdi("M50 P1")
                return out
            case("ABORT_EFFECTS", abort_effects)

            def order():
                out = []
                for n in range(30):
                    out.append(debug_read(f"order {n}") is not None)
                return {"reads": len(out)}
            case("ORDER", order)
        else:
            def g92_m2_disabled():
                out = {"g92": {"mdi": mdi("G92 X3"), "snap": snap("G92 X3 (persistence off)")}}
                out["m2"] = {"run": run_program("nrsrc_m2.ngc", "M2\n"), "snap": snap("M2, persistence off")}
                out["move"] = {"mdi": mdi("G0 X11"), "snap": snap("a move after M2")}
                out["clean"] = mdi("G92.1")
                return out
            case("G92_M2_DISABLED", g92_m2_disabled)

            def py_read():
                out = {"g43": mdi("T1 M6", declared=[1]), "h1": mdi("G43 H1")}
                seen = len(c.errors)
                # a parenthesis comment cannot hold parentheses ("Nested comment
                # found", the first B run): the ';py,' line form passes the
                # unmutilated line (interp_read.cc read_semicolon)
                out["py"] = mdi(";py,import emccanon;emccanon.MESSAGE('NRSPY H1 %r' % (this.tool_offset.tran.z,))")
                out["py_repr"] = mdi(";py,import emccanon;emccanon.MESSAGE('NRSPY R ' + repr(this.tool_offset))")
                time.sleep(1.0)
                out["messages"] = [x for _, _, x in c.errors[seen:]][-6:]
                out["h2"] = mdi("G43 H2")
                seen = len(c.errors)
                out["py2"] = mdi(";py,import emccanon;emccanon.MESSAGE('NRSPY H2 %r' % (this.tool_offset.tran.z,))")
                out["g49_then"] = mdi("G49")
                out["py3"] = mdi(";py,import emccanon;emccanon.MESSAGE('NRSPY G49 %r' % (this.tool_offset.tran.z,))")
                out["no_python_hint"] = "the shipped 3-axis INI has no [PYTHON]: variant A records what ';py,' answers there"
                time.sleep(1.0)
                out["messages2"] = [x for _, _, x in c.errors[seen:]][-6:]
                out["stat"] = passive()
                out["g49"] = mdi("G49")
                return out
            case("PY_READ", py_read)
        rep["errors"] = [(k, x) for _, k, x in c.errors[-80:]]
        return []
    return ("nrsrc", step)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scripts", type=Path, required=True)
    ap.add_argument("--run-dir", type=Path, required=True)
    ap.add_argument("--commit", required=True)
    ap.add_argument("--variant", choices=("A", "B"), default="A")
    a = ap.parse_args(argv)
    sys.path.insert(0, str(a.scripts.resolve() / "scripts"))
    import native_run as nr
    from test_support.heavy_lock import heavy_lock
    from test_support.system_host import SystemHost
    from test_support import restore_lan as rl
    if not nr.in_restore_unit():
        print("nrsrc_native: runs only in the user unit `native-run` with the restore as its ExecStopPost")
        return 2
    steps = [nr.make_tree(a.commit, "3axis_xyz"), nr.make_copy("3axis_xyz"), make_patch(a.variant), nr.start_copy(),
             nr.connect_client(), make_step(nr, a.variant)]
    with heavy_lock("startplan", wait=3600):
        try:
            report = nr.run(SystemHost(), steps, a.run_dir)
        except rl.TakeOverRefused as e:
            print(f"nrsrc_native: refused — {e}")
            return 2
    nr.write_json(a.run_dir / "report.json", report)
    print(f"nrsrc_native: {'error: ' + report['error'] if report.get('error') else 'done'} — restore "
          f"{report['restore']['outcome']} → {a.run_dir / 'report.json'}")
    return 0 if not report.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
