#!/usr/bin/env python3
"""checks-through: the VM measurement (plans checks v2 §3.3, v3 §3; Codex
R514–R516) — the merge precondition. The run tree of --commit, the 3-axis
profile, the native stage with its restore (the LAN sim back with proof). A
real page (checks_page_probe.mjs; headful Chromium on the VM's display)
runs the phases; this driver prepares the machine, answers the probe's
handshakes (a renewed check by an offset change; the run's start and abort)
and collects the instruments around every phase from the run's own logs:
the gateway's [HB-WAKE] lines (wall-anchored by its boot.start trace event),
lag.window, wd.hb_edge, safety trips, the page's viewer.perf / stall /
longtask rows and the collision telemetry. Raw records; the phase proofs
(e2e/phaseProof.ts, the SAME module as the specs) and the verdict are the
report's (checks_report.py).

Phases: a BASELINE with the simulation off (camera, dialog, a real hidden
tab — no check), then the check on: camera, dialog, hidden (synthetic),
hidden (real, 60 s), hidden (real, 330 s — Chromium's intensive throttling
of chained timers from 5 min), and a run: the program started (the start
question answered "unchecked" when asked) while its run check computes.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROBE = HERE / "checks_page_probe.mjs"
URL = "http://127.0.0.1:8000/"


def big_program(n: int) -> str:
    """A long raster low over the table: many short feed moves (every one a
    pose of the check) — the 3-axis model's sweep runs for minutes."""
    lines = ["(checks-through VM measurement: big raster)", "G21 G90 G17 G94", "G0 Z-5", "G0 X20 Y20", "G1 Z-170 F3000"]
    for i in range(n):
        y = 20 + ((i // 2) % 12000) * 0.05
        lines.append(f"G1 X{20 if i % 2 else 600} Y{y:.2f} F6000")
    return "\n".join(lines + ["G0 Z-5", "M2"]) + "\n"


def near_program(z: float, rows: int, length: float, pitch: float) -> str:
    """A contact-near path (plan A, 2026-11-29): a zigzag of DIAGONAL lines at
    one machine height where the closest pair stays just outside the 2 mm
    margin — every move costs the sweep its finest steps (MIN_ADV), not its
    line count (the 200 k-line raster cost the page 3-5 s per bake on the VM).
    One line per row, across X by `length`, up Y by `pitch`, wrapping on ONE
    500 mm band of the table. The height comes from fixture_estimate.ts."""
    lines = ["(checks-through VM measurement: contact-near zigzag)", "G21 G90 G17 G94", "G53 G0 Z-5",
             "G53 G0 X100 Y100", f"G53 G1 Z{z:.3f} F3000"]
    band = max(1, int(500 // pitch))
    for r in range(rows):
        x = 100 + length if r % 2 == 0 else 100
        y = 100 + ((r + 1) % band) * pitch
        lines.append(f"G53 G1 X{x:.3f} Y{y:.3f} F6000")
    return "\n".join(lines + ["G53 G0 Z-5", "M2"]) + "\n"


def make_step(nr, args):
    def step(ctx):
        c = ctx["client"]
        run: Path = ctx["run"]
        rep = ctx["report"].setdefault("checks", {})
        logs = run / "logs"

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

        def settle(quiet=2.0, timeout=120.0):
            t_ok, t0 = None, time.monotonic()
            while time.monotonic() - t0 < timeout:
                st = c.status
                busy = c.preview_refresh is not None or st.get("interp_state") != 1
                if busy:
                    t_ok = None
                elif t_ok is None:
                    t_ok = time.monotonic()
                elif time.monotonic() - t_ok >= quiet:
                    return True
                time.sleep(0.1)
            return False

        nr._home_joints(c, 3)
        for line in ("G54", "G92.1", "G49", "G90", "G10 L2 P1 X0 Y0 Z0 R0"):
            nr._short(c, line)
        if args.tool is not None:
            # the near fixture's tool: in the spindle without a change, its
            # length offset applied — the sweep places the tip that much lower
            # (the 3-axis model's Z limit is -190: without a tool the closest
            # approach to the table inside the limits is 4 mm, steps of 2 mm)
            nr._short(c, f"M61 Q{args.tool}")
            nr._short(c, f"G43 H{args.tool}")
        nr._routine(c, "G53 G0 Z-5", require_busy=False, deadline=60.0)
        t0 = time.time()
        if args.fixture == "near":
            text = near_program(args.z, args.rows, args.length, args.pitch)
            prog = {"fixture": "near", "z": args.z, "rows": args.rows, "length": args.length, "pitch": args.pitch,
                    "lines": text.count("\n")}
        else:
            text = big_program(args.lines)
            prog = {"fixture": "raster", "lines": args.lines}
        nr._load_program(ctx, c, "checks_big.ngc", text, timeout=600)
        settle(timeout=600)
        rep["program"] = {**prog, "load_s": round(time.time() - t0, 1)}
        # the near fixture's height assumes the sweep's default tool body (no tool data): the spindle tool, recorded
        rep["spindle_tool"] = c.status.get("tool_number")

        steps = [{"do": "wait", "ms": 5000}]
        # the BASELINE: this new device's simulation is off — no check
        for kind, ms in (("camera", 20_000), ("dialog", 20_000), ("hidden_real", 60_000)):
            steps.append({"do": "phase", "name": f"base_{kind}", "kind": kind, "ms": ms, "ticks": False})
        # the baseline's run: the program started and aborted, no check
        steps.append({"do": "phase", "name": "base_run", "kind": "run", "ms": 60_000, "ticks": False,
                      "ready": str(run / "base_run.ready"), "go": str(run / "base_run.go"), "done": str(run / "base_run.done")})
        if args.max_samples is not None or args.shards is not None:
            # the measurement's diag seams, before the first check (deviation 15)
            steps.append({"do": "limits", "maxSamples": args.max_samples, "shards": args.shards})
        rep["limits"] = {"max_samples": args.max_samples, "shards": args.shards}
        steps += [{"do": "witness_on"}, {"do": "sim", "on": True}, {"do": "computing", "timeout": 600_000},
                  {"do": "log", "name": "first", "clear": True}]
        n = 0
        for kind, ms in (("camera", 20_000), ("dialog", 20_000), ("hidden_synthetic", 20_000),
                         ("hidden_real", 60_000), ("hidden_real", 330_000)):
            n += 1
            steps.append({"do": "ensure", "ready": str(run / f"ensure{n}.ready"), "go": str(run / f"ensure{n}.go"),
                          "need_ms": ms + 15_000})
            name = f"check_{kind}" + ("_long" if ms > 100_000 else "")
            steps.append({"do": "phase", "name": name, "kind": kind, "ms": ms, "ticks": True})
            # the log per phase (it is bounded): read, then cleared
            steps.append({"do": "log", "name": name, "clear": True})
        steps.append({"do": "ensure", "ready": str(run / "ensure_run.ready"), "go": str(run / "ensure_run.go"),
                      "need_ms": 30_000})
        steps.append({"do": "phase", "name": "check_run", "kind": "run", "ms": 60_000, "ticks": True,
                      "ready": str(run / "run.ready"), "go": str(run / "run.go"), "done": str(run / "run.done")})
        steps.append({"do": "log", "name": "check_run", "clear": True})
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, dir=str(run))
        json.dump(steps, f)
        f.close()
        out = run / "probe.json"
        env = dict(os.environ)
        env["CHECKS_DISPLAY_MODE"] = args.display
        cmd = ["node", str(PROBE), str(ctx["tree"]), URL, f.name, str(out)]
        if args.display == "xvfb":
            # a private Xvfb display per run (-a: the first free number)
            env.pop("DISPLAY", None)
            env.pop("XAUTHORITY", None)
            cmd = [shutil.which("xvfb-run") or "xvfb-run", "-a", "-s", "-screen 0 1920x1200x24 -nolisten tcp", *cmd]
        elif args.display == "screen":
            env.setdefault("DISPLAY", ":0")
        else:
            env.pop("DISPLAY", None)
        rep["display"] = args.display
        rep["clock"] = {"wall": time.time(), "mono": time.monotonic()}
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        z = 0.0
        events = []
        while p.poll() is None:
            for ready in sorted(run.glob("ensure*.ready")):
                go = ready.with_suffix(".go")
                if go.exists():
                    continue
                # a new check: G54's Z moved by a micrometre (an input change)
                z = 0.001 if z == 0.0 else 0.0
                nr._short(c, f"G10 L2 P1 Z{z}")
                events.append({"t": time.time(), "renew": ready.name, "z": z})
                go.write_text("go")
            for tag, attempt, calc in (("base_run", 1, "none"), ("run", 2, "running")):
                ready = run / f"{tag}.ready"
                if ready.exists() and not (run / f"{tag}.go").exists():
                    v = (c.preview_origin or {}).get("version")
                    base = {"attempt": attempt, "program_id": c.status.get("program_id"),
                            "check": {"calc": calc, **({"version": v} if calc != "none" else {})}}
                    r = raw("cycle_start", **base)
                    if not r.get("ok") and isinstance(r.get("ask"), dict):
                        r = raw("cycle_start", **base, consent={"ask_id": r["ask"]["ask_id"], "kind": "unchecked"})
                    events.append({"t": time.time(), f"{tag}_start": {k: r.get(k) for k in ("ok", "error")}})
                    (run / f"{tag}.go").write_text("go")
                if (run / f"{tag}.done").exists() and not any(f"{tag}_abort" in e for e in events):
                    events.append({"t": time.time(), f"{tag}_abort": raw("abort")})
                    settle()
            time.sleep(0.1)
        o, e = p.communicate()
        rep["driver_events"] = events
        rep["probe_stdout"] = (o or "")[-2000:]
        rep["probe_stderr"] = (e or "")[-2000:]
        rep["probe"] = json.loads(out.read_text()) if out.exists() else None
        rep["instruments"] = instruments(logs)
        # the evaluator of THIS tree: the restore releases the tree
        (run / "phaseProof.ts").write_text((ctx["tree"] / "lcnc-webui/e2e/phaseProof.ts").read_text())
        return []
    return ("checks", step)


def instruments(logs: Path) -> dict:
    """The gateway's and the page's own records of the whole run (raw)."""
    out = {"hb_wake": [], "trace": [], "boot_wall_ns": None}
    tags = ("lag.window", "wd.hb_edge", "safety.", "browser.viewer.perf", "browser.stall", "browser.longtask",
            "browser.ws.hb_delivery_stall", "browser.collision.", "ws.slow_client_drop", "ws.connection_ended", "ws.tab_visibility")
    for tf in sorted(logs.glob("trace.ndjson*")):
        try:
            for line in open(tf):
                if '"tag":"boot.start"' in line and '"proc":"gateway"' in line:
                    out["boot_wall_ns"] = json.loads(line).get("t_wall_ns")
                if any(f'"tag":"{t}' in line for t in tags):
                    try:
                        out["trace"].append(json.loads(line))
                    except ValueError:
                        pass
        except OSError as e:
            out.setdefault("errors", []).append(repr(e))
    try:
        for line in open(logs / "gateway.log", errors="replace"):
            if "[HB-WAKE]" in line:
                out["hb_wake"].append(line.strip()[:200])
    except OSError as e:
        out.setdefault("errors", []).append(repr(e))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scripts", type=Path, required=True)
    ap.add_argument("--run-dir", type=Path, required=True)
    ap.add_argument("--commit", required=True)
    ap.add_argument("--lines", type=int, default=200_000)
    ap.add_argument("--fixture", choices=["raster", "near"], default="near")
    ap.add_argument("--z", type=float, default=None, help="near: the machine height (fixture_estimate.ts)")
    ap.add_argument("--rows", type=int, default=200)
    ap.add_argument("--length", type=float, default=400.0)
    ap.add_argument("--pitch", type=float, default=2.0)
    ap.add_argument("--tool", type=int, default=None,
                    help="near: the spindle tool (M61 Q + G43 H) whose offset lowers the tip — T8 (Z 68) with --z -123.8")
    ap.add_argument("--max-samples", type=int, default=None,
                    help="the measurement's lifted runaway backstop (diag seam, deviation 15); absent = the product's")
    ap.add_argument("--shards", type=int, default=None, help="the check's shard count (diag seam); absent = the worker's")
    ap.add_argument("--display", choices=["xvfb", "screen", "headless"], default="xvfb",
                    help="xvfb: headful on xvfb-run -a; screen: the VM's :0; headless: no window")
    a = ap.parse_args(argv)
    if a.fixture == "near" and a.z is None:
        print("checks_native: --fixture near needs --z (from fixture_estimate.ts)")
        return 2
    if a.display == "xvfb" and not shutil.which("xvfb-run"):
        print("checks_native: --display xvfb needs xvfb-run (not installed) — or --display screen / headless")
        return 2
    sys.path.insert(0, str(a.scripts.resolve() / "scripts"))
    import native_run as nr
    from test_support.heavy_lock import heavy_lock
    from test_support.system_host import SystemHost
    from test_support import restore_lan as rl
    if not nr.in_restore_unit():
        print("checks_native: runs only in the user unit `native-run` with the restore as its ExecStopPost")
        return 2
    steps = [nr.make_tree(a.commit, "3axis_xyz"), nr.make_copy("3axis_xyz"), nr.start_copy(), nr.connect_client(),
             make_step(nr, a)]
    with heavy_lock("checks-through VM measurement", wait=14400):
        # the review flag re-checked once the lock is held: set → released, nothing run
        if Path("/home/cnc/claude-work/live-tier/codex-review.flag").exists():
            print("checks_native: the codex-review flag is set at lock time — released, not run")
            return 5
        try:
            report = nr.run(SystemHost(), steps, a.run_dir)
        except rl.TakeOverRefused as e:
            print(f"checks_native: refused — {e}")
            return 2
    nr.write_json(a.run_dir / "report.json", report)
    print(f"checks_native: {'error: ' + report['error'] if report.get('error') else 'done'} — restore "
          f"{report['restore']['outcome']} → {a.run_dir / 'report.json'}")
    return 0 if not report.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
