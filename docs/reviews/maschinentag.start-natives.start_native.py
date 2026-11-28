#!/usr/bin/env python3
"""Start message natives N1–N7 + run from line (plan v2 §8.3, v3 §D): the
run tree of --commit, the 3-axis profile, the native stage with its restore.
A real page (start_page_probe.mjs, headless Chromium on the copy's gateway)
does what the operator does; this driver prepares the machine, reads the
gateway's trace (start.ask / run_basis.start / start.redeemed) and the
status, and aborts what a case started. Raw records; judged in the report.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROBE = HERE / "start_page_probe.mjs"
URL = "http://127.0.0.1:8000/"
PROG = ("(start natives)\nG21 G90 G17 G94\nG4 P1\nG0 Z-5\nG0 X20 Y20\nG1 X60 F600\nG1 Y40\nG1 X20\n"
        "G0 Z0\nG0 X10 Y10\nM2\n")   # every axis set: the check can finish (start2: no Z word → start-dependent to its end)


def big_program(n: int) -> str:
    lines = ["(start natives: big)", "G21 G90 G17 G94", "G0 X10 Y10"]
    lines += [f"G1 X{10 + (i % 2) * 50} Y{10 + (i % 400) * 0.25:.2f} F3000" for i in range(n)]
    return "\n".join(lines + ["M2"]) + "\n"


def make_step(nr, only=None):
    def step(ctx):
        c = ctx["client"]
        rep = ctx["report"].setdefault("start", {"cases": {}, "case_errors": {}})
        trace = Path(ctx["run"]) / "logs" / "trace.ndjson"

        def events(since_ns, tags=("start.ask", "run_basis.start", "start.redeemed", "start.asks_voided",
                                    "start.downgraded", "start.consent_unredeemed")):
            out = []
            try:
                for line in open(trace):
                    if '"proc":"gateway"' not in line:
                        continue
                    if not any(f'"tag":"{t}"' in line for t in tags):
                        continue
                    d = json.loads(line)
                    if d.get("t_wall_ns", 0) >= since_ns:
                        out.append({k: d.get(k) for k in ("tag", "at", "why", "reason", "verified", "offers", "kind",
                                                          "run_id", "start_line", "version", "file", "claim")
                                    if d.get(k) is not None})
            except OSError as e:
                out.append({"error": repr(e)})
            return out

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

        def probe(steps, background=False):
            f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, dir=str(ctx["run"]))
            json.dump(steps, f)
            f.close()
            args = ["node", str(PROBE), str(ctx["tree"]), URL, f.name]
            if background:
                return subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            r = subprocess.run(args, capture_output=True, text=True, timeout=600)
            return parse(r.stdout, r.stderr)

        def parse(stdout, stderr):
            lines = [ln for ln in (stdout or "").splitlines() if ln.startswith("{")]
            return json.loads(lines[-1]) if lines else {"records": [], "errors": [(stderr or "")[-600:]]}

        def abort_all():
            if c.status.get("interp_state") != 1:
                raw("abort")
            settle()

        def load(name, text, wait_pub=True):
            v = (c.preview_origin or {}).get("version")
            nr._load_program(ctx, c, name, text, timeout=120)
            if not wait_pub:
                return None
            t0 = time.monotonic()
            while time.monotonic() - t0 < 120:
                if (c.preview_origin or {}).get("version") not in (None, v) and c.preview_refresh is None:
                    settle()
                    return (c.preview_origin or {}).get("version")
                time.sleep(0.1)
            return None

        def case(name, fn):
            if only and not any(name.startswith(o) for o in only):
                return
            t_ns = time.time_ns()
            try:
                rep["cases"][name] = fn()
            except Exception as e:  # noqa: BLE001
                import traceback
                rep["case_errors"][name] = f"{type(e).__name__}: {e} | {traceback.format_exc()[-600:]}"
            rep["cases"].setdefault(name, {})
            if isinstance(rep["cases"][name], dict):
                rep["cases"][name]["trace"] = events(t_ns)
            abort_all()

        nr._home_joints(c, 3)
        for line in ("G54", "G92.1", "G49", "G90", "G10 L2 P1 X0 Y0 Z0 R0"):
            nr._short(c, line)
        nr._routine(c, "G53 G0 Z0", require_busy=False, deadline=60.0)
        nr._routine(c, "G53 G0 X10 Y10", require_busy=False, deadline=60.0)

        # N1: an unverified start from line 0 (plan v2 §8.3 N1's class): the
        # preview is not this start's — an index-only fixture switch (G55 with
        # G54's offsets) has no idle edge, so it stays "another fixture"
        # (start2/start3: a text change or a big program re-published before
        # the page could press)
        def n1():
            load("start_n1.ngc", PROG)
            prep = [nr._short(c, "G10 L2 P2 X0 Y0 Z0 R0"), nr._short(c, "G55")]
            settle()
            p = probe([{"do": "arm"}, {"do": "sim_on"}, {"do": "hold_start"}, {"do": "dialog"}, {"do": "cancel"},
                       {"do": "wait", "ms": 1500}, {"do": "hold_start"}, {"do": "dialog"}, {"do": "confirm"},
                       {"do": "wait", "ms": 3000}, {"do": "words"}])
            out = {"prep": [str(x)[:80] for x in prep], "page": p, "status_after": {"interp": c.status.get("interp_state")}}
            abort_all()
            nr._short(c, "G54")
            return out
        case("N1_unverified_early_start", n1)

        load("start_prog.ngc", PROG)

        # N3: the page's check still running on a current preview (a fresh page)
        def n3():
            return {"page": probe([{"do": "arm"}, {"do": "sim_on"}, {"do": "hold_start", "ms": 700}, {"do": "dialog"}, {"do": "confirm"},
                                   {"do": "wait", "ms": 2500}, {"do": "words"}])}
        case("N3_check_running", n3)

        # N3b: a finished idle check → no dialog
        def n3b():
            return {"page": probe([{"do": "arm"}, {"do": "sim_on"}, {"do": "wait_check_done", "timeout": 240000}, {"do": "hold_start"},
                                   {"do": "dialog"}, {"do": "wait", "ms": 1500}, {"do": "words"}])}
        case("N3b_check_finished", n3b)

        # N2: within 2 s of an MDI T1 M600 (the WebUI's measurement)
        def n2():
            p = probe([{"do": "arm"}, {"do": "sim_on"}, {"do": "wait_check_done", "timeout": 240000},
                       {"do": "wait_file", "ready": str(ctx["run"] / "n2.ready"), "go": str(ctx["run"] / "n2.go")},
                       {"do": "hold_start"}, {"do": "dialog"}, {"do": "cancel"},
                       {"do": "wait_check_done", "timeout": 240000}, {"do": "hold_start"}, {"do": "dialog"}],
                      background=True)
            t0 = time.monotonic()
            while not (ctx["run"] / "n2.ready").exists() and time.monotonic() - t0 < 300:
                time.sleep(0.1)
            ts = {**nr._vars(c, nr.TOOLSETTER_VARS), 3005: nr.M600_SLOW}
            r = nr._routine(c, "T1 M600", vars=ts, declared=[1], deadline=180.0,
                            extra=lambda st: st.get("tool_number") == 1)
            (ctx["run"] / "n2.go").write_text("go")
            o, e = p.communicate(timeout=900)
            return {"m600_errors": r.get("errors"), "page": parse(o, e)}
        case("N2_after_m600", n2)

        # N4: run from line 3, variant A; a raw auto_run without consent
        def n4():
            # run from line is a setting (default off): the machine section
            # saved with it on, as the Settings form does (its revision named)
            sec = dict(((c.settings or {}).get("machine") or {}))
            sec.update(runFromLine=True, rflSpindleDir="off")
            rev = (c.settings_revs or {}).get("machine")
            saved = raw("save_settings", section="machine", data=sec, base_rev=rev if isinstance(rev, int) else 0)
            time.sleep(1.0)
            out = {"setting": {k: saved.get(k) for k in ("ok", "error", "rev")}}
            out["page"] = probe([{"do": "arm"}, {"do": "sim_on"}, {"do": "select_line", "n": 3}, {"do": "rfl_open", "n": 3},
                                  {"do": "rfl_hold"}, {"do": "wait", "ms": 3000}, {"do": "dialog"}, {"do": "words"}])
            abort_all()
            import hashlib
            f = c.status.get("active_file")
            v = (c.preview_origin or {}).get("version")
            source = hashlib.sha256(Path(f).read_bytes()).hexdigest() if f else None
            out["raw_auto_run"] = raw("auto_run", attempt=1, program_id=c.status.get("program_id"), file=f, line=3,
                                      version=v, source=source,
                                      check={"calc": "ended", "result": "full-clear", "version": v})
            out["interp_after_raw"] = c.status.get("interp_state")
            return out
        case("N4_run_from_line", n4)

        # N5: a program that writes a toolsetter key and runs the routine
        def n5():
            load("start_n5.ngc", "G21 G90\n#3104=5\nT1 M600\nG0 X20 Y20\nM2\n")
            return {"page": probe([{"do": "arm"}, {"do": "sim_on"}, {"do": "hold_start"}, {"do": "dialog"}, {"do": "cancel"}])}
        case("N5_program_writes_toolsetter", n5)
        load("start_prog.ngc", PROG)

        # N6: Space held 2 s
        def n6():
            return {"page": probe([{"do": "arm"}, {"do": "sim_on"}, {"do": "space", "ms": 2000}, {"do": "dialog"}, {"do": "cancel"}])}
        case("N6_space_held", n6)

        # N7: the dialog open, another client starts → it closes. The page's
        # question made sure: an unverified start (an index-only fixture switch;
        # start3's page found its check finished and started without one)
        def n7():
            nr._short(c, "G10 L2 P2 X0 Y0 Z0 R0")
            nr._short(c, "G55")
            settle()
            p = probe([{"do": "arm"}, {"do": "sim_on"}, {"do": "hold_start", "ms": 700}, {"do": "dialog"},
                       {"do": "wait_file", "ready": str(ctx["run"] / "n7.ready"), "go": str(ctx["run"] / "n7.go")},
                       {"do": "wait", "ms": 2500}, {"do": "dialog", "settle": 100}], background=True)
            t0 = time.monotonic()
            while not (ctx["run"] / "n7.ready").exists() and time.monotonic() - t0 < 120:
                time.sleep(0.1)
            v = (c.preview_origin or {}).get("version")
            base = {"attempt": 7, "program_id": c.status.get("program_id"),
                    "check": {"calc": "ended", "result": "full-clear", "version": v}}
            r = raw("cycle_start", **base)
            if not r.get("ok") and isinstance(r.get("ask"), dict):
                r = raw("cycle_start", **base, consent={"ask_id": r["ask"]["ask_id"], "kind": "unchecked"})
            (ctx["run"] / "n7.go").write_text("go")
            o, e = p.communicate(timeout=300)
            out = {"other_client_start": {k: r.get(k) for k in ("ok", "error")}, "page": parse(o, e)}
            abort_all()
            nr._short(c, "G54")
            return out
        case("N7_other_client_starts", n7)
        return []
    return ("start", step)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scripts", type=Path, required=True)
    ap.add_argument("--run-dir", type=Path, required=True)
    ap.add_argument("--commit", required=True)
    ap.add_argument("--only", nargs="*", default=None)
    a = ap.parse_args(argv)
    sys.path.insert(0, str(a.scripts.resolve() / "scripts"))
    import native_run as nr
    from test_support.heavy_lock import heavy_lock
    from test_support.system_host import SystemHost
    from test_support import restore_lan as rl
    if not nr.in_restore_unit():
        print("start_native: runs only in the user unit `native-run` with the restore as its ExecStopPost")
        return 2
    steps = [nr.make_tree(a.commit, "3axis_xyz"), nr.make_copy("3axis_xyz"), nr.start_copy(), nr.connect_client(),
             make_step(nr, a.only)]
    with heavy_lock("startplan", wait=None):   # as a gate: behind every holder
        try:
            report = nr.run(SystemHost(), steps, a.run_dir)
        except rl.TakeOverRefused as e:
            print(f"start_native: refused — {e}")
            return 2
    nr.write_json(a.run_dir / "report.json", report)
    print(f"start_native: {'error: ' + report['error'] if report.get('error') else 'done'} — restore "
          f"{report['restore']['outcome']} → {a.run_dir / 'report.json'}")
    return 0 if not report.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
