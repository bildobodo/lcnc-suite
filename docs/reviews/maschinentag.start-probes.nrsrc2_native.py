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
    "ax": "#<_abs_x>", "ay": "#<_abs_y>", "az": "#<_abs_z>", "p5599": "#5599",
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
        (py / "namedparams.py").write_text("# NR-src 2: a namedparams module SHADOWING a built-in name\ndef _coord_system(self, *args):\n    return 999.0\n")
        (py / "toplevel.py").write_text("# NR-src 2: the Python plugin and a shadowing namedparams module\nimport namedparams\n")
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

        import linuxcnc as L
        lstat = L.stat()

        def lread():
            lstat.poll()
            return {"echo": lstat.echo_serial_number, "state": lstat.state, "exec": lstat.exec_state,
                    "interp": lstat.interp_state, "mode": lstat.task_mode}

        def varstat():
            try:
                vf = Path(ctx["ini"]).parent / "xyz3" / "sim.var"
                s = vf.stat()
                vals = {}
                for ln in vf.read_text().splitlines():
                    p = ln.split()
                    if len(p) >= 2 and p[0] in ("5210", "5211", "5220", "5221", "5222", "5230"):
                        vals[p[0]] = float(p[1])
                return {"ino": s.st_ino, "mtime": s.st_mtime, "vals": vals}
            except OSError as e:
                return {"error": repr(e)}

        PY1 = (";py,import emccanon as e;t=this;e.MESSAGE('NRPY1 %d %r %r %r %r %d'%(t.origin_index,"
               "t.origin_offset_x,t.origin_offset_y,t.origin_offset_z,t.rotation_xy,t.length_units))")
        PY2 = (";py,import emccanon as e;t=this;o=t.tool_offset.tran;e.MESSAGE('NRPY2 %r %r %r %r %r %r'%("
               "t.axis_offset_x,t.axis_offset_y,t.axis_offset_z,o.x,o.y,o.z))")

        def pyread():
            if variant != "B":
                return None
            out = {}
            for tag, line in (("NRPY1", PY1), ("NRPY2", PY2)):
                seen = len(c.errors)
                try:
                    nr._routine(c, line, require_busy=False, deadline=20.0)
                except Exception as e:  # noqa: BLE001
                    out[tag] = f"{type(e).__name__}: {e}"
                    continue
                end = time.monotonic() + 3
                while time.monotonic() < end:
                    hit = next((x for _, _, x in c.errors[seen:] if tag in x), None)
                    if hit:
                        out[tag] = hit
                        break
                    time.sleep(0.02)
            return out

        def snap2(label):
            s = snap(label)
            i = s["interp"]
            if i.get("az") is not None and i.get("iz") is not None:
                s["sums"] = {"x": round(i["ax"] - i["ix"], 6), "y": round(i["ay"] - i["iy"], 6),
                             "z": round(i["az"] - i["iz"], 6)}
            s["python"] = pyread()
            s["var"] = varstat()
            s["lstat"] = lread()
            return s

        def page_start(abort_after=None, sample_at=None):
            attempt = int(time.monotonic() * 1000) % 10**6
            v = (c.preview_origin or {}).get("version")
            base = {"attempt": attempt, "program_id": c.status.get("program_id"),
                    "check": {"calc": "ended", "result": "full-clear", "version": v}}
            t0 = time.monotonic()
            r = raw("cycle_start", **base)
            out = {"reply": {k: r.get(k) for k in ("ok", "error")}, "ask": (r.get("ask") or {}).get("why") if isinstance(r.get("ask"), dict) else None,
                   "ask_verified": (r.get("ask") or {}).get("verified") if isinstance(r.get("ask"), dict) else None}
            if not r.get("ok") and isinstance(r.get("ask"), dict):
                r = raw("cycle_start", **base, consent={"ask_id": r["ask"]["ask_id"], "kind": "unchecked"})
                out["consent"] = {k: r.get(k) for k in ("ok", "error")}
            # no ask = a start that needed no consent: verified (the claim
            # names the current publication as finished-clear)
            if sample_at is not None:
                while time.monotonic() - t0 < sample_at:
                    time.sleep(0.05)
                out["sample"] = {"machine_pos": (c.status.get("machine_pos") or [])[:3], "motion_line": c.status.get("motion_line")}
                out["end"] = settle(timeout=60)
            elif abort_after is not None:
                while time.monotonic() - t0 < abort_after:
                    time.sleep(0.05)
                out["abort"] = raw("abort")
                out["settle"] = settle()
            return out

        def load(name, text):
            v = (c.preview_origin or {}).get("version")
            nr._load_program(ctx, c, name, text, timeout=120)
            t0 = time.monotonic()
            while time.monotonic() - t0 < 60:
                if (c.preview_origin or {}).get("version") not in (None, v) and c.preview_refresh is None:
                    return {"pub": (c.preview_origin or {}).get("version"), "settle": settle()}
                time.sleep(0.1)
            return {"pub": None}

        nr._home_joints(c, 3)
        for line in ("G54", "G92.1", "G49", "G90", "G10 L2 P1 X0 Y0 Z0 R0", "G10 L2 P2 X50 Y30 Z0 R0"):
            nr._short(c, line)
        nr._routine(c, "G53 G0 Z0", require_busy=False, deadline=60.0)
        nr._routine(c, "G53 G0 X10 Y10", require_busy=False, deadline=60.0)

        def nr7():
            out = {"read1": snap2("NR7 read 1"), "ls_before": lread(), "var_before": varstat()}
            seen = len(c.errors)
            out["to_auto"] = raw("set_mode", mode=2)
            time.sleep(1.0)
            out["ls_auto"] = lread()
            out["var_auto"] = varstat()
            out["to_mdi"] = raw("set_mode", mode=3)
            time.sleep(1.0)
            out["ls_mdi"] = lread()
            out["var_mdi"] = varstat()
            out["channel_during"] = [x for _, _, x in c.errors[seen:]]
            out["read2"] = snap2("NR7 read 2")
            # the hook is not run by the switch: G91 + M50 P0 survive it
            out["g91"] = mdi("G91")
            out["m50"] = mdi("M50 P0")
            out["to_auto2"] = raw("set_mode", mode=2)
            time.sleep(1.0)
            st = c.status
            out["after_switch_codes"] = {"gcodes": st.get("gcodes"), "mcodes": st.get("mcodes"),
                                         "fo": st.get("feed_override_enabled")}
            out["back"] = [raw("set_mode", mode=3), mdi("G90"), mdi("M50 P1")]
            return out
        case("NR7", nr7)

        def transport():
            out = {}
            # T-e: the case of the comment text
            seen = len(c.errors)
            nr._short(c, "(DEBUG,NrSmIxEdCaSe Tag)")
            time.sleep(0.5)
            out["case"] = [x for _, _, x in c.errors[seen:]]
            # T-d: #5599 at boot (read above), then 0 → a DEBUG gives no reply
            out["p5599_boot"] = snap2("5599").get("interp", {}).get("p5599")
            nr._short(c, "#5599=0")
            seen = len(c.errors)
            nr._short(c, "(DEBUG,NRSOFF hello)")
            time.sleep(1.0)
            out["debug_with_5599_0"] = [x for _, _, x in c.errors[seen:]]
            nr._short(c, "#5599=1")
            # T-b: a second reader of the error channel takes messages away?
            import threading
            ec = L.error_channel()
            got, stop = [], threading.Event()

            def reader():
                while not stop.is_set():
                    m = ec.poll()
                    if m:
                        got.append(m[1])
                    time.sleep(0.005)
            th = threading.Thread(target=reader, daemon=True)
            th.start()
            seen = len(c.errors)
            tags = []
            for n in range(10):
                tag = f"NRSB{n:02d}"
                tags.append(tag)
                nr._short(c, f"(DEBUG,{tag})")
            time.sleep(1.0)
            stop.set()
            th.join(2)
            gw = [x for _, _, x in c.errors[seen:]]
            out["second_reader"] = {"sent": len(tags), "gateway_got": sum(1 for t in tags if any(t in x for x in gw)),
                                    "second_reader_got": sum(1 for t in tags if any(t in x for x in got))}
            # T-c: a flood — does a full buffer drop a message?
            prog = "".join(f"(DEBUG,NRSF{n:03d} xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx)\n" for n in range(300)) + "M2\n"
            out["flood_load"] = load("nrsrc2_flood.ngc", prog)
            seen = len(c.errors)
            out["flood_start"] = page_start()
            out["flood_end"] = settle(timeout=60)
            time.sleep(1.0)
            gw = [x for _, _, x in c.errors[seen:]]
            have = {int(m.group(1)) for x in gw for m in [re.search(r"NRSF(\d{3})", x)] if m}
            out["flood"] = {"sent": 300, "got": len(have), "missing_first": sorted(set(range(300)) - have)[:20]}
            return out
        case("TRANSPORT", transport)

        def counters():
            out = {"tools": rep.get("tools")}
            # C1 index: #5220=2 with G54 applied
            out["c1_set"] = mdi("#5220=2")
            out["c1"] = snap2("G54 then #5220=2")
            out["c1_back"] = mdi("#5220=1")
            # C4 TLO models: T1 loaded, G43 H1 / H2 / G43.1 / G43.2 / G49
            out["t1"] = mdi("T1 M6", declared=[1])
            for name, lines in (("G43_H1", ["G43 H1"]), ("G43_H2", ["G43 H2"]), ("G43_1_Z7", ["G43.1 Z7"]),
                                ("G43_2", ["G43 H1", "G43.2 H2"]), ("G49", ["G49"])):
                out[name] = {"mdi": [mdi(x) for x in lines], "snap": snap2(name)}
            # C5 units: G20 with G43 H1
            out["g20"] = {"mdi": [mdi("G43 H1"), mdi("G20")], "snap": snap2("G20, G43 H1")}
            out["g21"] = [mdi("G21"), mdi("G49")]
            # C3 G92 / G52 (variant B: DISABLE_G92_PERSISTENCE)
            out["g92"] = {"mdi": mdi("G92 X3"), "snap": snap2("G92 X3")}
            out["g92_m2"] = {"load": load("nrsrc2_m2.ngc", "M2\n"), "run": page_start(), "end": settle(timeout=30),
                             "snap": snap2("G92 then M2")}
            out["g92_clean"] = mdi("G92.1")
            return out
        case("COUNTERS", counters)

        def stale_cases():
            out = {}
            # C4 stale TLO: the last move under G49, then G43 H1 (no move), a
            # program reading G49 ahead, abort in the dwell (tag G49 = current)
            out["tlo_prep"] = [mdi("G49"), mdi("G0 X12"), mdi("G0 X10"), mdi("G43 H1")]
            out["tlo_load"] = load("nrsrc2_g49.ngc", "G21 G90\nG4 P4\nG49\nG0 X11\nM2\n")
            out["tlo_start"] = page_start(abort_after=1.0)
            out["tlo_stale"] = snap2("stale TLO: interp G49, status 50")
            out["tlo_clean"] = [mdi("G49"), mdi("G43 H1"), mdi("G49")]
            # C2 / B9-real: equal codes, stale row values — the last move in G54
            # (non-zero), a program reading G10 L2 P1 X5 R5 ahead, abort in the
            # dwell; then a plain program: its verdict and where the machine goes
            out["row_prep"] = [mdi("G54"), mdi("G0 X12 Y12"), mdi("G0 X10 Y10")]
            out["row_load"] = load("nrsrc2_b9.ngc", "G21 G90\nG4 P4\nG10 L2 P1 X5 R5\nG0 X10 Y10\nM2\n")
            out["row_start"] = page_start(abort_after=1.0)
            out["row_stale"] = snap2("stale row values, equal codes")
            out["plain_load"] = load("nrsrc2_plain.ngc", "G21 G90 G17 G94\nG4 P2\nG0 X10 Y10\nG4 P3\nM2\n")
            out["plain_start"] = page_start(sample_at=3.5)
            out["after"] = snap2("after the plain run")
            # the stored-equals-status counter-case: a stale row, then the
            # STORED active row written to the status's values
            out["row_clean"] = [mdi("G10 L2 P1 X0 Y0 R0")]
            return out
        case("STALE", stale_cases)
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
        print("nrsrc2_native: runs only in the user unit `native-run` with the restore as its ExecStopPost")
        return 2
    steps = [nr.make_tree(a.commit, "3axis_xyz"), nr.make_copy("3axis_xyz"), make_patch(a.variant), nr.start_copy(),
             nr.connect_client(), make_step(nr, a.variant)]
    with heavy_lock("startplan", wait=3600):
        try:
            report = nr.run(SystemHost(), steps, a.run_dir)
        except rl.TakeOverRefused as e:
            print(f"nrsrc2_native: refused — {e}")
            return 2
    nr.write_json(a.run_dir / "report.json", report)
    print(f"nrsrc2_native: {'error: ' + report['error'] if report.get('error') else 'done'} — restore "
          f"{report['restore']['outcome']} → {a.run_dir / 'report.json'}")
    return 0 if not report.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
