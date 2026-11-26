#!/usr/bin/env python3
"""F-G5X native additions (local; the coordinator's 2026-11-26 asks).

--variant eq   the equal-codes false VERIFIED on the DEPLOYED head (run the
               run tree of dbd14cab): the last move in G54 (non-zero), a
               program reading G10 L2 P1 X5 R5 ahead, aborted 1 s into its
               dwell; then a plain program (no fixture word, no G10) — its
               run_basis record and where the machine stands in its second
               dwell (preview X10 Y10; G54 X5 R5 → X14.09 Y10.83).
--variant pyA  a copy's INI with [PYTHON] whose TOPLEVEL file is MISSING
--variant pyB  ... whose TOPLEVEL has a syntax error
--variant pyC  ... a minimal valid TOPLEVEL
               each: does LinuxCNC start, what reaches the unit's journal and
               the error channel, homing, a normal program run to M2, and the
               ';py,' read of this.tool_offset / origin_* / axis_offset_*.
Only the run's own copy is patched; never a shipped config.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

PLAIN = "G21 G90 G17 G94\nG4 P2\nG0 X10 Y10\nG4 P3\nM2\n"
NORMAL = "(normal run)\nG21 G90 G17 G94\nG0 X20 Y20\nG1 X40 F600\nG1 Y30\nG0 X10 Y10\nM2\n"
PY1 = (";py,import emccanon as e;t=this;e.MESSAGE('NRPY1 %d %r %r %r %r %d'%(t.origin_index,"
       "t.origin_offset_x,t.origin_offset_y,t.origin_offset_z,t.rotation_xy,t.length_units))")
PY2 = (";py,import emccanon as e;t=this;o=t.tool_offset.tran;e.MESSAGE('NRPY2 %r %r %r %r %r %r'%("
       "t.axis_offset_x,t.axis_offset_y,t.axis_offset_z,o.x,o.y,o.z))")


def make_patch(variant):
    def step(ctx):
        if not variant.startswith("py"):
            return []
        ini = Path(ctx["ini"])
        py = ini.parent / "fgx_py"
        py.mkdir(exist_ok=True)
        top = py / "toplevel.py"
        if variant == "pyB":
            top.write_text("# F-G5X pyB: a broken toplevel\ndef broken(:\n    pass\n")
        elif variant == "pyC":
            top.write_text("# F-G5X pyC: a minimal valid toplevel\n")
        # pyA: the file is never written
        text = ini.read_text().rstrip("\n")
        text += f"\n\n[PYTHON]\nPATH_APPEND = {py}\nTOPLEVEL = {top}\n"
        ini.write_text(text)
        ctx["report"]["patched"] = {"variant": variant, "toplevel": str(top), "exists": top.exists()}
        return []
    return ("patch", step)


def make_step(nr, variant):
    def step(ctx):
        c = ctx["client"]
        rep = ctx["report"].setdefault("fgx", {})
        rb_log: list = []
        orig_take = c.take

        def take(msg, confirmed=None):
            out = orig_take(msg, confirmed)
            if isinstance(msg, dict) and "run_basis" in msg:
                rb = msg.get("run_basis")
                if rb and (not rb_log or rb_log[-1] != rb):
                    rb_log.append(rb)
            return out
        c.take = take
        rep["errors_at_connect"] = [(k, x) for _, k, x in c.errors[:20]]

        def settle(quiet=2.0, timeout=90.0):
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
                    return True
                time.sleep(0.1)
            return False

        def load(name, text):
            v = (c.preview_origin or {}).get("version")
            nr._load_program(ctx, c, name, text, timeout=120)
            t0 = time.monotonic()
            while time.monotonic() - t0 < 120:
                if (c.preview_origin or {}).get("version") not in (None, v) and c.preview_refresh is None:
                    settle()
                    return (c.preview_origin or {}).get("version")
                time.sleep(0.1)
            return None

        def start(abort_after=None, sample_at=None):
            n0 = len(rb_log)
            t0 = time.monotonic()
            r = c.request("cycle_start")
            out = {"reply_ok": r.get("ok")}
            if sample_at is not None:
                while time.monotonic() - t0 < sample_at:
                    time.sleep(0.05)
                out["sample"] = {"machine_pos": (c.status.get("machine_pos") or [])[:3],
                                 "motion_line": c.status.get("motion_line")}
                out["end"] = settle(timeout=60)
            elif abort_after is not None:
                while time.monotonic() - t0 < abort_after:
                    time.sleep(0.05)
                c.request("abort")
                out["settle"] = settle()
            else:
                out["end"] = settle(timeout=60)
            new = rb_log[n0:]
            out["run_basis"] = [{k: rb.get(k) for k in ("run_id", "state", "verified", "why", "version")} for rb in new][-2:]
            return out

        def mdi(text):
            r = nr._routine(c, text, require_busy=False, deadline=60.0)
            settle()
            return [x for _, x in r.get("errors") or []][-4:]

        def pyread():
            out = {}
            for tag, line in (("NRPY1", PY1), ("NRPY2", PY2)):
                seen = len(c.errors)
                try:
                    nr._routine(c, line, require_busy=False, deadline=20.0)
                except Exception as e:  # noqa: BLE001
                    out[tag] = f"{type(e).__name__}: {e}"
                    continue
                end = time.monotonic() + 3
                got = None
                while time.monotonic() < end:
                    got = next((x for _, _, x in c.errors[seen:] if tag in x), None)
                    if got:
                        break
                    time.sleep(0.02)
                out[tag] = got or [x for _, _, x in c.errors[seen:]][-3:]
            return out

        t_home = time.monotonic()
        nr._home_joints(c, 3)
        rep["homing_s"] = round(time.monotonic() - t_home, 1)
        for line in ("G54", "G92.1", "G49", "G90", "G10 L2 P1 X0 Y0 Z0 R0"):
            nr._short(c, line)
        nr._routine(c, "G53 G0 Z0", require_busy=False, deadline=60.0)
        nr._routine(c, "G53 G0 X10 Y10", require_busy=False, deadline=60.0)

        if variant == "eq":
            rep["prep"] = [mdi("G54"), mdi("G0 X12 Y12"), mdi("G0 X10 Y10")]
            rep["load_b9"] = load("fgx_b9.ngc", "G21 G90\nG4 P4\nG10 L2 P1 X5 R5\nG0 X10 Y10\nM2\n")
            rep["start_b9"] = start(abort_after=1.0)
            st = c.status
            rep["stale"] = {"g5x_index": st.get("g5x_index"), "g5x_offset": (st.get("g5x_offset") or [])[:3],
                            "rotation_xy": st.get("rotation_xy"), "gcodes": st.get("gcodes")}
            rep["load_plain"] = load("fgx_plain.ngc", PLAIN)
            rep["start_plain"] = start(sample_at=3.5)
            rep["clean"] = mdi("G10 L2 P1 X0 Y0 R0")
        else:
            rep["load_normal"] = load("fgx_normal.ngc", NORMAL)
            rep["normal_run"] = start()
            rep["normal_end_pos"] = (c.status.get("machine_pos") or [])[:3]
            rep["g43"] = mdi("G43 H1")
            rep["g92"] = mdi("G92 X3")
            rep["py"] = pyread()
            rep["clean"] = [mdi("G92.1"), mdi("G49")]
        rep["errors"] = [(k, x) for _, k, x in c.errors[-40:]]
        return []
    return ("fgx", step)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scripts", type=Path, required=True)
    ap.add_argument("--run-dir", type=Path, required=True)
    ap.add_argument("--commit", required=True)
    ap.add_argument("--variant", choices=("eq", "pyA", "pyB", "pyC"), required=True)
    a = ap.parse_args(argv)
    sys.path.insert(0, str(a.scripts.resolve() / "scripts"))
    import native_run as nr
    from test_support.heavy_lock import heavy_lock
    from test_support.system_host import SystemHost
    from test_support import restore_lan as rl
    if not nr.in_restore_unit():
        print("fgx_native: runs only in the user unit `native-run` with the restore as its ExecStopPost")
        return 2
    steps = [nr.make_tree(a.commit, "3axis_xyz"), nr.make_copy("3axis_xyz"), make_patch(a.variant), nr.start_copy(),
             nr.connect_client(), make_step(nr, a.variant)]
    with heavy_lock("startplan", wait=3600):
        try:
            report = nr.run(SystemHost(), steps, a.run_dir)
        except rl.TakeOverRefused as e:
            print(f"fgx_native: refused — {e}")
            return 2
    # the LinuxCNC unit's own journal (milltask's Python messages land there)
    try:
        st = json.loads((a.run_dir / "state.json").read_text())
        unit = st.get("test_unit") or st.get("test_unit_intent")
        if unit:
            j = subprocess.run(["journalctl", "--user", "-u", unit, "--no-pager", "-o", "cat", "-n", "400"],
                               capture_output=True, text=True).stdout
            report["journal"] = [ln for ln in j.splitlines()
                                 if re.search(r"(?i)python|toplevel|plugin|syntax|error|traceback|exception", ln)][-60:]
            report["journal_lines"] = len(j.splitlines())
    except Exception as e:  # noqa: BLE001
        report["journal_error"] = repr(e)
    # LinuxCNC's own print / debug files (the linuxcnc script's mktemp under
    # /tmp; a stopped instance leaves them): the newest of this run
    try:
        t0 = (a.run_dir / "pre.json").stat().st_mtime
        for kind in ("print", "debug"):
            files = sorted((p for p in Path("/tmp").glob(f"linuxcnc.{kind}.*") if p.stat().st_mtime >= t0),
                           key=lambda p: p.stat().st_mtime)
            if files:
                text = files[-1].read_text(errors="replace")
                report[f"lcnc_{kind}"] = {"file": str(files[-1]), "lines": [ln for ln in text.splitlines()
                    if re.search(r"(?i)python|toplevel|plugin|syntax|error|exception|traceback", ln)][-40:]}
    except Exception as e:  # noqa: BLE001
        report["lcnc_files_error"] = repr(e)
    nr.write_json(a.run_dir / "report.json", report)
    print(f"fgx_native: {'error: ' + report['error'] if report.get('error') else 'done'} — restore "
          f"{report['restore']['outcome']} → {a.run_dir / 'report.json'}")
    return 0 if not report.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
