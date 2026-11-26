#!/usr/bin/env python3
"""Start message, P2 again (local, never committed): a FALSE VERIFIED?

The first P1–P3 run measured P2's start before the idle re-parse had come
(its settle did not wait for the publication). Here every step that should
re-parse waits for a NEW publication. Same profile, same stage, --commit
dbd14cab (the unchanged product).

G54 X0 Y0 R0, G55 X50 Y30 R10. The program has no fixture word: a 4 s
dwell, G0 X10 Y10, a 3 s dwell, M2. In G54 the machine stands at X10 Y10 in
the second dwell; in G55 at X58.11 Y41.58.

P2: MDI G55; an inactive fixture write (G10 L2 P3 X7) re-parses at idle →
a publication made with the status in G55. Start, abort in the first dwell
(the interpreter has read ahead to M2: G54). Start again: the record's
verdict, and where the machine stands in the second dwell.
R:  the stale state again — the strip's WCS choice (MDI G54), a DRO
touch-off, Offsets' set_wcs G54: which resyncs the status, which row the
touch-off writes; after the resync and its re-parse, the verdict.
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p1p3_native import DEBUG_KEYS, PROGRAM  # noqa: E402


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
            return {"settled": False, "s": round(time.monotonic() - t0, 2)}

        def pub_version():
            return (c.preview_origin or {}).get("version")

        def wait_pub(v0, label, timeout=90.0):
            t0 = time.monotonic()
            while time.monotonic() - t0 < timeout:
                if pub_version() != v0 and c.preview_refresh is None:
                    s = settle()
                    rep["seq"].append({"label": f"{label}: new publication", "from": v0, "to": pub_version(),
                                       "reason": (c.preview_origin or {}).get("reason"), "s": round(time.monotonic() - t0, 2),
                                       "settle": s})
                    return True
                time.sleep(0.1)
            rep["seq"].append({"label": f"{label}: NO new publication in {timeout} s", "version": v0})
            return False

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

        def state(label, interp=True):
            rec = {"label": label, "stat": stat_view(), "pub": {"version": pub_version(),
                                                                "reason": (c.preview_origin or {}).get("reason")}}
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
            n0 = len(rb_log)
            last = rb_log[-1][1].get("run_id") if rb_log else None
            out = {"label": label, "pub_at_start": pub_version()}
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
                    out["sample"] = {"t": round(time.monotonic() - t0, 2),
                                     "machine_pos": (c.status.get("machine_pos") or [None])[:3],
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

        # ---- setup ----
        nr._home_joints(c, 3)
        for line in ("G54", "G92.1", "G49", "G10 L2 P1 X0 Y0 Z0 R0", "G10 L2 P2 X50 Y30 Z0 R10",
                     "G10 L2 P3 X0 Y0 Z0 R0"):
            nr._short(c, line)
        nr._routine(c, "G53 G0 Z0", require_busy=False, deadline=60.0)
        nr._routine(c, "G53 G0 X0 Y0", require_busy=False, deadline=60.0)
        v0 = pub_version()
        nr._load_program(ctx, c, "start_p2.ngc", PROGRAM, timeout=120)
        wait_pub(v0, "load")
        state("baseline G54")

        # ---- P2 ----
        mdi("G55")
        state("P2: after MDI G55")
        v = pub_version()
        mdi("G10 L2 P3 X7")
        wait_pub(v, "P2: G10 L2 P3 X7")
        state("P2: published with the status in G55")
        start("P2: start in G55, abort in the first dwell", abort_after=1.0)
        state("P2: after the abort (stale?)")
        start("P2: the next start — verdict and where the machine goes", run_to_end=True, sample_at=5.5)
        state("P2: after the run to M2")
        v = pub_version()
        mdi("G10 L2 P3 X0")
        wait_pub(v, "P2: G10 L2 P3 X0")

        # ---- R: the resync controls ----
        mdi("G55")
        v = pub_version()
        mdi("G10 L2 P3 X7")
        wait_pub(v, "R: G10 L2 P3 X7")
        start("R: start in G55, abort in the first dwell", abort_after=1.0)
        state("R: after the abort (stale?)")
        mdi("G54")   # the strip's WCS choice sends exactly this
        state("R: after MDI G54 (the strip's WCS choice)")
        v = pub_version()
        req("R: touchoff X=5 (DRO)", "touchoff", axes={"X": 5.0})
        state("R: after the DRO touch-off")
        wait_pub(v, "R: touchoff", timeout=30)
        v = pub_version()
        mdi("G10 L2 P2 X50 Y30 Z0 R10")   # G55 back (the touch-off wrote it)
        wait_pub(v, "R: G55 back", timeout=30)
        state("R: G55 back")
        v = pub_version()
        req("R: set_wcs G54 x=0 (Offsets)", "set_wcs", target="G54", x=0.0)
        state("R: after set_wcs G54")
        wait_pub(v, "R: set_wcs", timeout=30)
        start("R: start after the resync", abort_after=0.0)
        v = pub_version()
        mdi("G10 L2 P3 X0")
        wait_pub(v, "R: cleanup", timeout=30)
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
        print("p2_native: runs only in the user unit `native-run` with the restore as its ExecStopPost")
        return 2
    steps = [nr.make_tree(a.commit, "3axis_xyz"), nr.make_copy("3axis_xyz"), nr.start_copy(), nr.connect_client(),
             make_step(nr)]
    with heavy_lock("startplan", wait=3600):
        try:
            report = nr.run(SystemHost(), steps, a.run_dir)
        except rl.TakeOverRefused as e:
            print(f"p2_native: refused — {e}")
            return 2
    nr.write_json(a.run_dir / "report.json", report)
    print(f"p2_native: {'error: ' + report['error'] if report.get('error') else 'done'} — restore "
          f"{report['restore']['outcome']} → {a.run_dir / 'report.json'}")
    return 0 if not report.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
