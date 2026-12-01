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

Phases (--phases): `all` (the default) — a BASELINE with the simulation
off (camera, dialog, a real hidden tab — no check), then the check on:
camera, dialog, hidden (synthetic), hidden (real, 60 s), hidden (real,
330 s — Chromium's intensive throttling of chained timers from 5 min), and a
run: the program started (the start question answered "unchecked" when
asked) while its run check computes. `hidden` — the HIDDEN page only (Codex
R555 Q555-C1 (a)): the baseline's real hidden tab, then hidden (synthetic),
hidden (real, 60 s), hidden (real, 330 s); the visible phases are not
measurable on this VM (software WebGL), so the frames pre-check is recorded,
not a refusal. `hidden-short` — the calibration: `hidden` without the 330 s
phase. The hidden sets end by letting the last check compute to its end
(its sweep_done: samples and the shards' costs — the measured rate).

Browser (--browser): chromium (the tree's Playwright build) or firefox (the
PINNED Mozilla Firefox of the repo's gate, e2e/firefox.json, from
scripts/fetch_firefox.py's cache). How each is launched so that a
background tab is REAL: checks_page_probe.mjs's header.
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
#: the phase sets (--phases): the baseline's phases (simulation off, no
#: ticks) and the check's, each (kind, ms)
PHASE_SETS = {
    "all": ((("camera", 20_000), ("dialog", 20_000), ("hidden_real", 60_000), ("run", 60_000)),
            (("camera", 20_000), ("dialog", 20_000), ("hidden_synthetic", 20_000), ("hidden_real", 60_000),
             ("hidden_real", 330_000), ("run", 60_000))),
    "hidden": ((("hidden_real", 60_000),),
               (("hidden_synthetic", 20_000), ("hidden_real", 60_000), ("hidden_real", 330_000))),
    "hidden-short": ((("hidden_real", 60_000),),
                     (("hidden_synthetic", 20_000), ("hidden_real", 60_000))),
}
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


def near_program(z: float, rows: int, length: float, pitch: float, x0: float = 100.0, y0: float = 100.0,
                 band_mm: float = 500.0) -> str:
    """A contact-near path (plan A, 2026-11-29): a zigzag of DIAGONAL lines at
    one machine height where the closest pair stays just outside the 2 mm
    margin — every move costs the sweep its finest steps (MIN_ADV), not its
    line count (the 200 k-line raster cost the page 3-5 s per bake on the VM).
    One line per row, across X by `length`, up Y by `pitch`, wrapping on ONE
    500 mm band of the table. The height comes from fixture_estimate.ts.
    The band's far edge is a row too: with --pitch 350 every line is the
    diagonal (100,100)↔(660,450), 660 mm — long lines (a 140 000-line program
    blocked the page's main thread for seconds at load, 2026-12-01). NOT
    --pitch 500 for a run: that diagonal (to Y 600) crosses the 3-axis sim's
    surface workpiece (sim_surface.hal: a probe disc at X550 Y550 r40, top
    near Z -169) and the RUN stops with "Probe tripped during non-probe
    move" ~10 s in (full run 2026-12-01); the 350 diagonal passes 143 mm
    from its centre.
    --band-mm 0 keeps every line at ONE Y (x0 <-> x0 + length along X): the
    both-shards fixture (Codex R556 Q556-C1) runs where the spindle head AND
    the tool sit 2.2 mm over the machine frame (z_axis-frame, tool-frame:
    two pairs the production split puts on different shards; both depend on
    Y and Z only — fixture_shards.ts)."""
    lines = ["(checks-through VM measurement: contact-near zigzag)", "G21 G90 G17 G94", "G53 G0 Z-5",
             f"G53 G0 X{x0:.3f} Y{y0:.3f}", f"G53 G1 Z{z:.3f} F3000"]
    band = (max(1, int(band_mm // pitch)) + 1) if band_mm > 0 else 1
    for r in range(rows):
        x = x0 + length if r % 2 == 0 else x0
        y = y0 + ((r + 1) % band) * pitch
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
            text = near_program(args.z, args.rows, args.length, args.pitch, args.x0, args.y0, args.band_mm)
            prog = {"fixture": "near", "z": args.z, "rows": args.rows, "length": args.length, "pitch": args.pitch,
                    "x0": args.x0, "y0": args.y0, "band_mm": args.band_mm, "tool": args.tool, "lines": text.count("\n")}
        else:
            text = big_program(args.lines)
            prog = {"fixture": "raster", "lines": args.lines}
        nr._load_program(ctx, c, "checks_big.ngc", text, timeout=600)
        settle(timeout=600)
        rep["program"] = {**prog, "load_s": round(time.time() - t0, 1)}
        # the near fixture's height assumes the sweep's default tool body (no tool data): the spindle tool, recorded
        rep["spindle_tool"] = c.status.get("tool_number")

        base_set, check_set = PHASE_SETS[args.phases]
        steps = [{"do": "wait", "ms": 5000}]
        # --base-instrumented (Codex R556, the visible acceptance): the
        # baseline carries the SAME driver instrumentation as the check
        # phases — the witness seam on, a tick every 200 ms, the drains, the
        # tick after the exit and the follow-up loop. What still differs is
        # inherent and reported apart: the simulation is off (no check, no
        # worker words and their telemetry), and a check phase is preceded by
        # its `ensure` (6 s of progress polling, a renewal when due)
        bi = bool(args.base_instrumented)
        if bi:
            steps.append({"do": "witness_on"})
        rep["instrumentation"] = {"base_instrumented": bi, "differs": (
            ["simulation off in the baseline: no check, no witness words, no sweep_witness telemetry (counted per phase)",
             "a check phase follows its ensure step (progress polling 6 s; a renewal re-bakes the path when due)"]
            if bi else ["the baseline has no driver ticks, drains or follow-up loop, and the witness seam is off"])}
        # the BASELINE: this new device's simulation is off — no check
        for kind, ms in base_set:
            if kind == "run":
                # the baseline's run: the program started and aborted, no check
                steps.append({"do": "phase", "name": "base_run", "kind": "run", "ms": ms, "ticks": bi, "base": True,
                              "ready": str(run / "base_run.ready"), "go": str(run / "base_run.go"),
                              "done": str(run / "base_run.done")})
            else:
                steps.append({"do": "phase", "name": f"base_{kind}", "kind": kind, "ms": ms, "ticks": bi, "base": True})
        if args.max_samples is not None or args.shards is not None:
            # the measurement's diag seams, before the first check (deviation 15)
            steps.append({"do": "limits", "maxSamples": args.max_samples, "shards": args.shards})
        rep["limits"] = {"max_samples": args.max_samples, "shards": args.shards}
        rep["procedure"] = {"renew_each": bool(args.renew_each), "finish_s": args.finish_s}
        steps += ([] if bi else [{"do": "witness_on"}]) + [{"do": "sim", "on": True}, {"do": "computing", "timeout": 600_000},
                  {"do": "log", "name": "first", "clear": True}]
        n = 0
        names = []
        for kind, ms in check_set:
            if kind == "run":
                continue
            n += 1
            steps.append({"do": "ensure", "ready": str(run / f"ensure{n}.ready"), "go": str(run / f"ensure{n}.go"),
                          "need_ms": ms + 15_000, "force": bool(args.renew_each)})
            name = f"check_{kind}" + ("_long" if ms > 100_000 else "")
            names.append(name)
            steps.append({"do": "phase", "name": name, "kind": kind, "ms": ms, "ticks": True})
            # the log per phase (it is bounded): read, then cleared
            steps.append({"do": "log", "name": name, "clear": True})
        if any(kind == "run" for kind, _ in check_set):
            steps.append({"do": "ensure", "ready": str(run / "ensure_run.ready"), "go": str(run / "ensure_run.go"),
                          "need_ms": 30_000})
            steps.append({"do": "phase", "name": "check_run", "kind": "run", "ms": 60_000, "ticks": True,
                          "ready": str(run / "run.ready"), "go": str(run / "run.go"), "done": str(run / "run.done")})
            steps.append({"do": "log", "name": "check_run", "clear": True})
            names.append("check_run")
        else:
            # the hidden sets: the last check to its end (the measured rate), then its log
            # (--finish-s 0: none — a shard of the both-shards fixture runs ~25 min more)
            if args.finish_s > 0:
                steps.append({"do": "finish", "timeout": int(args.finish_s * 1000)})
            # the page's telemetry goes out in 2 s batches: its sweep_done and
            # last compute end reach the trace before the page closes (lost in
            # the first Chromium run, 2026-12-01)
            steps.append({"do": "wait", "ms": 10_000})
            steps.append({"do": "log", "name": "finish", "clear": True})
        # what the report expects: every check phase of the set, and the baseline's
        rep["phases_selected"] = {"set": args.phases, "base": [f"base_{k}" for k, _ in base_set], "check": names}
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, dir=str(run))
        json.dump(steps, f)
        f.close()
        out = run / "probe.json"
        env = dict(os.environ)
        env["CHECKS_DISPLAY_MODE"] = args.display
        # the full set refuses a page below the frames floor; the hidden sets record it (Q555-C1)
        env["CHECKS_PRECHECK"] = "refuse" if args.phases == "all" else "record"
        env["CHECKS_BROWSER"] = args.browser
        rep["browser"] = {"asked": args.browser}
        if args.browser == "firefox":
            # the pinned binary (the cache fetch_firefox.py keeps) and the RUN TREE's pin
            env["CHECKS_FIREFOX"] = firefox_binary(ctx["tree"])
            env["CHECKS_FIREFOX_PIN"] = json.loads((ctx["tree"] / "lcnc-webui/e2e/firefox.json").read_text())["version"]
            rep["browser"].update(binary=env["CHECKS_FIREFOX"], pin=env["CHECKS_FIREFOX_PIN"])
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
        # every interpreter-state change the status shows, wall clock, at the
        # loop's 10 ms (the stop tap's end: the first idle after the tap)
        interp_log, last_interp = [], object()

        def note_interp():
            nonlocal last_interp
            ist = c.status.get("interp_state")
            if ist != last_interp:
                interp_log.append((time.time(), ist))
                last_interp = ist
        while p.poll() is None:
            note_interp()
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
                    if z != 0.0:
                        # the publication was parsed at the load with G54 Z 0; a
                        # renewal's G10 raises no re-parse, so a start on the
                        # renewed table asks "another fixture table" and offers
                        # only "unchecked" — the run then goes unchecked, no run
                        # check (full run 2026-12-01, start.downgraded). The
                        # table back to the published one first (the page
                        # renews its idle check: the run cancels it anyway)
                        z = 0.0
                        nr._short(c, f"G10 L2 P1 Z{z}")
                        events.append({"t": time.time(), "restore_z_before": tag, "z": z})
                        time.sleep(3.0)
                    v = (c.preview_origin or {}).get("version")
                    base = {"attempt": attempt, "program_id": c.status.get("program_id"),
                            "check": {"calc": calc, **({"version": v} if calc != "none" else {})}}
                    r = raw("cycle_start", **base)
                    ask = r.get("ask") if not r.get("ok") and isinstance(r.get("ask"), dict) else None
                    if ask:
                        # "continue" = the collision check goes on during the run
                        # (start_ask.py) — the run phase's meaning; "unchecked"
                        # downgrades the run to not checked (no run check at all:
                        # full runs of 2026-12-01). Continue whenever offered.
                        kind = "continue" if "continue" in (ask.get("offers") or []) else "unchecked"
                        r = raw("cycle_start", **base, consent={"ask_id": ask["ask_id"], "kind": kind})
                    events.append({"t": time.time(), f"{tag}_start": {**{k: r.get(k) for k in ("ok", "error")},
                                                                     "ask": ({k: ask.get(k) for k in ("reason", "why", "offers")}
                                                                             if ask else None),
                                                                     "consent": kind if ask else None}})
                    (run / f"{tag}.go").write_text("go")
                if (run / f"{tag}.done").exists() and not any(f"{tag}_abort" in e for e in events):
                    # the page's stop TAP (the probe tapped Abort): when the
                    # gateway's status first shows the interpreter idle — on
                    # the wall clock the probe's tap times share (one host),
                    # at the status cadence — then this driver's own abort
                    # as a backstop (a stop: harmless when already idle)
                    try:
                        tap = json.loads((run / f"{tag}.done").read_text() or "{}")
                    except ValueError:
                        time.sleep(0.05)
                        tap = json.loads((run / f"{tag}.done").read_text() or "{}")
                    st0 = dict(c.status)
                    ev = (tap.get("events") or [{}])[-1] if isinstance(tap, dict) else {}
                    t_tap = (ev.get("wall_event") or tap.get("wall_before") or 0) / 1000
                    seen, end = None, time.monotonic() + 15.0
                    while time.monotonic() < end:
                        note_interp()
                        # the first idle the status showed at or after the tap event
                        idle = [t for t, v in interp_log if v == 1 and t >= t_tap]
                        if idle:
                            seen = idle[0]
                            break
                        time.sleep(0.01)
                    events.append({"t": time.time(), f"{tag}_stop": {
                        # the interpreter state the status showed AT the tap (the run still running: not 1)
                        "interp_at_tap": next((v for t, v in reversed(interp_log) if t < t_tap), None),
                        "interp_when_done_read": st0.get("interp_state"), "idle_seen_wall": seen,
                        "tap_wall_before": tap.get("wall_before"), "tap_event_wall": ev.get("wall_event"),
                        "tap_input_delay_ms": ev.get("input_delay_ms"), "tap_label": ev.get("label"), "tap_error": tap.get("error"),
                        "idle_after_tap_ms": (round(seen * 1000 - ev["wall_event"], 1) if seen and ev.get("wall_event") else None),
                        "idle_after_click_call_ms": (round(seen * 1000 - tap["wall_before"], 1) if seen and tap.get("wall_before") else None)}})
                    events.append({"t": time.time(), f"{tag}_abort": raw("abort")})
                    settle()
            time.sleep(0.01)
        o, e = p.communicate()
        rep["driver_events"] = events
        rep["interp_log"] = interp_log
        rep["probe_stdout"] = (o or "")[-2000:]
        rep["probe_stderr"] = (e or "")[-2000:]
        rep["probe"] = json.loads(out.read_text()) if out.exists() else None
        rep["instruments"] = instruments(logs)
        # the evaluator of THIS tree: the restore releases the tree
        (run / "phaseProof.ts").write_text((ctx["tree"] / "lcnc-webui/e2e/phaseProof.ts").read_text())
        return []
    return ("checks", step)


def firefox_binary(tree: Path) -> str:
    """The pinned Firefox's binary (scripts/fetch_firefox.py path: the cache
    entry whose marker names the pinned archive), or a refusal."""
    r = subprocess.run([sys.executable, "-I", str(tree / "scripts/fetch_firefox.py"), "path"], capture_output=True, text=True)
    path = r.stdout.strip()
    if r.returncode or not path or not Path(path).exists():
        raise RuntimeError(f"no pinned Firefox: fetch_firefox.py path → {r.returncode} {path!r} {r.stderr.strip()[-200:]}")
    return path


def instruments(logs: Path) -> dict:
    """The gateway's and the page's own records of the whole run (raw)."""
    out = {"hb_wake": [], "trace": [], "boot_wall_ns": None}
    tags = ("lag.window", "wd.hb_edge", "safety.", "browser.viewer.perf", "browser.stall", "browser.longtask",
            "browser.ws.hb_delivery_stall", "browser.collision.", "ws.slow_client_drop", "ws.connection_ended", "ws.tab_visibility",
            # the watchdog's own records (the receipt bound's coverage and anchor) and refused holds
            "wd.tick_summary", "wd.trip_reset", "browser.hold.refused")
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
            if line.startswith(("[HB-WAKE]", "[HB-STALL]", "[HB] ")):
                # every heartbeat line IN ORDER: HB-STALL has no time of its
                # own, it is placed by the timed lines around it
                out.setdefault("hb_lines", []).append(line.strip()[:200])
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
    ap.add_argument("--x0", type=float, default=100.0, help="near: the lines' start X (G53)")
    ap.add_argument("--y0", type=float, default=100.0, help="near: the band's start Y (G53)")
    ap.add_argument("--band-mm", type=float, default=500.0, help="near: the Y band the rows wrap on; 0 = every row at y0")
    ap.add_argument("--tool", type=int, default=None,
                    help="near: the spindle tool (M61 Q + G43 H) whose offset lowers the tip — T8 (Z 68) with --z -123.8")
    ap.add_argument("--max-samples", type=int, default=None,
                    help="the measurement's lifted runaway backstop (diag seam, deviation 15); absent = the product's")
    ap.add_argument("--shards", type=int, default=None, help="the check's shard count (diag seam); absent = the worker's")
    ap.add_argument("--display", choices=["xvfb", "screen", "headless"], default="xvfb",
                    help="xvfb: headful on xvfb-run -a; screen: the VM's :0; headless: no window")
    ap.add_argument("--phases", choices=sorted(PHASE_SETS), default="all",
                    help="all: every phase; hidden: the hidden page only (Q555-C1 a); hidden-short: hidden without the 330 s phase")
    ap.add_argument("--renew-each", action="store_true",
                    help="a fresh check before every check phase (the both-shards fixture: the estimate reads the slowest shard)")
    ap.add_argument("--finish-s", type=float, default=900.0,
                    help="the hidden sets' wait for the last check's end (its sweep_done); 0 = no wait")
    ap.add_argument("--base-instrumented", action="store_true",
                    help="the baseline phases with the check phases' driver ticks, drains, follow-up and witness seam (Codex R556)")
    ap.add_argument("--browser", choices=["chromium", "firefox"], default="chromium",
                    help="chromium: the tree's Playwright build; firefox: the pinned Mozilla Firefox (e2e/firefox.json)")
    a = ap.parse_args(argv)
    if a.fixture == "near" and a.z is None:
        print("checks_native: --fixture near needs --z (from fixture_estimate.ts)")
        return 2
    if a.display == "xvfb" and not shutil.which("xvfb-run"):
        print("checks_native: --display xvfb needs xvfb-run (not installed) — or --display screen / headless")
        return 2
    if a.browser == "firefox":
        # before the lock and the LAN stop: no pinned binary, nothing touched
        try:
            firefox_binary(a.scripts.resolve())
        except RuntimeError as e:
            print(f"checks_native: {e}")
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
