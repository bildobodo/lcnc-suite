#!/usr/bin/env python3
"""checks-through: the VM measurement's report (plans checks v2 §3.3, v3 §3).
Reads a run's report.json (checks_native.py) and judges:

- per check phase, the phase proof by e2e/phaseProof.ts of the RUN TREE — the
  same module as the specs (esbuild-transformed, run in node); the follow-up
  (a word for a tick issued after the exit) reported apart;
- the costs per shard on the worker's own clock (sweep_done shard_costs),
  never subtracted from a page time;
- the VISIBLE page per phase (its viewer.perf windows overlapping the phase:
  status age / gap / input delay; stall and long tasks) — a hidden page's
  status age is not measurable and enters no visible percentile;
- the gateway: every [HB-WAKE] (wall time = boot.start + N ms), lag.window,
  wd.hb_edge and safety event, each placed in a phase or between phases —
  every one is listed; an unattributed one keeps the proof OPEN. An event is
  attributed only by <run-dir>/attributions.json ({event id: reason}, written
  by whoever investigated it) — never by this script;
- a REAL hidden phase (baseline or check) counts only when the browser hid
  the page (visibilityState "hidden") AND the canary (a 100 ms page timer)
  shows the browser's background policy (its hidden rate under half its
  visible rate); else it is "not measurable" with the reason — never a pass;
- the phase set the driver ran (--phases), the browser and its launch, the
  frames pre-check, the production shard rule (no max_shards in any
  request), the measurement seam (max_samples, deviation 15) as set, the
  rates (each shard's progress per second in a phase; samples per second
  from a finished sweep's own costs).

    python3 checks_report.py <run-dir>
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

EVAL = r"""
import { readFileSync } from "node:fs";
const { evaluatePhase } = await import(process.argv[2]);
const inputs = JSON.parse(readFileSync(process.argv[3], "utf8"));
console.log(JSON.stringify(inputs.map(i => evaluatePhase(i))));
"""


ESBUILD = Path("/home/cnc/lcnc-suite-checks/lcnc-webui/node_modules/esbuild/bin/esbuild")


def evaluate(source: Path, inputs: list) -> list:
    """The run tree's own e2e/phaseProof.ts (copied into the run dir by the
    driver: the restore releases the tree), transformed by esbuild."""
    with tempfile.TemporaryDirectory() as d:
        mod = Path(d, "phaseProof.mjs")
        subprocess.run([str(ESBUILD), str(source), "--format=esm", f"--outfile={mod}"], check=True, capture_output=True)
        Path(d, "eval.mjs").write_text(EVAL)
        Path(d, "in.json").write_text(json.dumps(inputs))
        r = subprocess.run(["node", str(Path(d, "eval.mjs")), str(mod), str(Path(d, "in.json"))],
                           capture_output=True, text=True, check=True)
        return json.loads(r.stdout)


def canary(hidden: dict | None) -> dict:
    """The page timer's cadence: visible (the 2 s before the switch), hidden
    (entry → exit), and late (from 300 s after the entry on, the long phase:
    Chromium's intensive throttling of chained timers)."""
    c = (hidden or {}).get("canary") or []
    at = {x["at"]: x for x in c if x.get("at") in ("visible", "before", "entry", "exit")}

    def rate(a, b):
        if not a or not b or a.get("n") is None or b.get("n") is None or b["page"] <= a["page"]:
            return None
        return round((b["n"] - a["n"]) * 1000 / (b["page"] - a["page"]), 3)
    out = {"visible_per_s": rate(at.get("visible"), at.get("before")), "hidden_per_s": rate(at.get("entry"), at.get("exit")),
           "samples": len(c)}
    e = at.get("entry")
    if e:
        late = [x for x in c if x.get("at") in ("during", "exit") and x["page"] - e["page"] >= 300_000]
        first60 = [x for x in c if x.get("at") in ("during", "exit") and x["page"] - e["page"] <= 61_000]
        out["first_60s_per_s"] = rate(e, first60[-1]) if first60 else None
        out["late_per_s"] = rate(late[0], late[-1]) if len(late) >= 2 else None
        out["late_from_s"] = round((late[0]["page"] - e["page"]) / 1000, 1) if len(late) >= 2 else None
    v, h = out["visible_per_s"], out["hidden_per_s"]
    out["throttled"] = bool(v and h is not None and h < 0.5 * v)
    if out.get("late_per_s") is not None and out.get("first_60s_per_s"):
        out["late_drop"] = out["late_per_s"] < 0.5 * out["first_60s_per_s"]
    return out


def hidden_proof(ph: dict) -> tuple[bool, str | None, dict]:
    """A real hidden phase is measurable only when the browser hid the page
    and throttled its timers (the canary)."""
    hid = ph.get("hidden") or {}
    vis = hid.get("vis", ph.get("vis"))
    can = canary(hid)
    if vis != "hidden":
        return False, f"not measurable: the browser did not hide the page (visibilityState {vis!r}, {hid.get('how')})", can
    if not can["throttled"]:
        return False, (f"not measurable: hidden, browser throttling not shown (canary {can['hidden_per_s']}/s hidden vs "
                       f"{can['visible_per_s']}/s visible)"), can
    return True, None, can


def shard_rates(words: list, entry: float, exit_: float) -> list:
    """Each shard's progress per second inside the phase (its own words)."""
    by = {}
    for w in words:
        if w.get("progress") is None or not (entry <= w["recv"] <= exit_):
            continue
        by.setdefault(f"{w['request']}/{w['shard'] if w['shard'] is not None else '-'}/{w['gen'] if w['gen'] is not None else '-'}/{w['instance']}", []).append(w)
    out = []
    for k, ws in sorted(by.items()):
        ws.sort(key=lambda w: w["recv"])
        a, b = ws[0], ws[-1]
        if b["recv"] > a["recv"] and b["progress"] > a["progress"]:
            r = (b["progress"] - a["progress"]) * 1000 / (b["recv"] - a["recv"])
            out.append({"shard": k, "progress_per_s": round(r, 6), "full_check_s": round(1 / r, 1),
                        "progress_from": round(a["progress"], 4), "progress_to": round(b["progress"], 4)})
        else:
            out.append({"shard": k, "progress_per_s": None, "words": len(ws)})
    return out


# ── the visible page (plan v2 §3.3; the browser-PC report's method, ~/claude-work/bpc/bpc2.py) ──
def _width(lo: float) -> float:
    """viewerPerf.binOf's bin width at its lower edge."""
    return 1 if lo < 20 else 2 if lo < 100 else 10 if lo < 500 else 50 if lo < 2000 else 500


def _pool(rows: list, key: str) -> dict:
    h = {}
    for r in rows:
        for lo, n in (r.get(key) or {}).items():
            h[float(lo)] = h.get(float(lo), 0) + n
    return h


def _quant(h: dict, qs=(0.5, 0.95, 0.99)) -> dict:
    """Quantiles of a pooled histogram, each the bin's UPPER edge."""
    n = sum(h.values())
    if not n:
        return {"n": 0}
    out, bins = {"n": n}, sorted(h)
    for q in qs:
        need, acc = math.ceil(q * n), 0
        for lo in bins:
            acc += h[lo]
            if acc >= need:
                out[f"p{int(q * 100)}"] = lo + _width(lo)
                break
    return out


def visible_page(ph: dict, perf: list, stalls: list, refused: list) -> dict:
    """The page's own rows for one phase: rows overlapping it ("all") and
    rows wholly inside it ("interior"); a hidden row (vis not visible, a
    visibility change in its window) is no visible-page row. Status age p95
    < 50 ms is MET only when both readings agree, no receipt is unbound or
    contradicted, and the rows chain through the phase (each window starts
    where the one before ended; the edges within 4.5 s) — else not proven."""
    a, b = ph["wall_entry"], ph["wall_exit"]
    rows = sorted([r for r in perf if r.get("win_end", 0) > a and r.get("win_start", 0) < b], key=lambda r: r.get("win_start", 0))
    vis = [r for r in rows if r.get("vis") == "visible" and not r.get("vis_changes")]
    inner = [r for r in vis if r["win_start"] >= a and r["win_end"] <= b]
    chain = all(abs(y["win_start"] - x["win_end"]) <= 0.2 for x, y in zip(rows, rows[1:]))
    covered = bool(rows) and rows[0]["win_start"] <= a + 4500 and rows[-1]["win_end"] >= b - 4500 and chain
    q_all, q_in = _quant(_pool(vis, "age_h")), _quant(_pool(inner, "age_h"))
    unbound = sum(r.get("age_unbound", 0) for r in vis)
    conflicts = sum(r.get("clk_conflicts", 0) for r in vis)
    neg = sum(r.get("age_neg", 0) for r in vis)
    if not q_all.get("n"):
        age_v = "not proven: no aged status frame"
    elif unbound or conflicts or neg:
        age_v = f"not proven: receipts unbound {unbound}, clock contradictions {conflicts}, ages below zero {neg}"
    elif not covered:
        age_v = "not proven: the rows do not chain through the phase"
    elif not q_in.get("n") or (q_all["p95"] < 50) != (q_in["p95"] < 50):
        age_v = "not proven: the phase edges decide it"
    else:
        age_v = "met" if q_all["p95"] < 50 else "NOT MET"
    wms = sum(r.get("win_ms", 0) for r in (inner or vis))
    ticks = sum(r.get("raf_ticks", 0) for r in (inner or vis))
    renders = sum(r.get("renders", 0) for r in (inner or vis))
    st = [r for r in stalls if r.get("win_end", 0) > a and r.get("win_start", 0) < b]
    rf = [r for r in refused if a / 1000 <= r["t_wall_ns"] / 1e9 <= b / 1000]
    return {
        "rows": {"overlapping": len(rows), "visible": len(vis), "interior": len(inner), "chained_and_covered": covered},
        "status_age_ms": {"all": q_all, "interior": q_in, "max": max((r.get("age_max_ms", 0) for r in vis), default=None),
                          "target_p95_lt_50": age_v, "is": "an upper bound (the receipt at its earliest page time)"},
        "status_cadence_ms": {**_quant(_pool(vis, "gap_h")), "max": max((r.get("gap_max_ms", 0) for r in vis), default=None),
                              "frames": sum(r.get("frames", 0) for r in vis)},
        "input_delay_ms": {"presses": sum(r.get("in_n", 0) for r in vis), **_quant(_pool(vis, "in_delay_h")),
                           "max": max((r.get("in_delay_max_ms", 0) for r in vis), default=None),
                           "slow_to_paint_16ms": {**_quant(_pool(vis, "ev_dur_h")), "max": max((r.get("ev_dur_max_ms", 0) for r in vis), default=None)}},
        "frames_per_s": round(ticks * 1000 / wms, 1) if wms else None,
        "renders_per_s": round(renders * 1000 / wms, 1) if wms else None,
        "raf_gap_max_ms": max((r.get("raf_gap_max_ms", 0) for r in vis), default=None),
        "main_thread_late_max_ms": max((r.get("mt_late_max_ms", 0) for r in vis), default=None),
        "stalls": {"rows": len(st), "over_150ms": sum(r.get("n", 0) for r in st), "max_gap_ms": max((r.get("max_ms", 0) for r in st), default=None),
                   "long_tasks": sum(r.get("lt_n", 0) for r in st), "lt_max_ms": max((r.get("lt_max_ms", 0) for r in st), default=None),
                   "note": "rows overlapping the phase (a row may reach past its edges); a hold across a stall over 150 ms is refused"},
        "holds_refused": len(rf),
    }


def watchdog_bound(run: Path, inst: dict, phases: list) -> dict:
    """The HAL heartbeat's receipt in the watchdog, per phase (bpc2's rule): no
    [HB-RISING] True-to-True gap over 200 ms in the phase is the BOUND "every
    receipt gap < 201 ms" (p99 < 300 ms met) — only with the anchor (the
    driver's E-Stop reset: one [HB-DUMP] reason=trip_reset line and its
    wd.trip_reset record), the watchdog's own records covering the phase and
    no VM clock step; else not proven. The gateway side: [HB-WAKE] (> 100 ms
    pre-send gap) by time, [HB-STALL] (> 200 ms) placed by its neighbours."""
    try:
        wd = (run / "logs" / "hal_watchdog.log").read_text(errors="replace")
    except OSError as e:
        return {ph["name"]: {"status": "not proven", "why": f"no hal_watchdog.log ({e})"} for ph in phases}
    resets = [r for r in inst.get("trace", []) if r.get("tag") == "wd.trip_reset"]
    dumps = [int(m.group(1)) for m in re.finditer(r"\[HB-DUMP\] \+(\d+)ms reason=trip_reset", wd)]
    ticks = sorted(r["t_wall_ns"] / 1e6 for r in inst.get("trace", []) if r.get("tag") == "wd.tick_summary")
    steps = [int(m.group(1)) for line in inst.get("hb_lines", []) for m in [re.search(r"\[HB\] .* skew=(-?\d+)ms", line)]
             if m and abs(int(m.group(1))) > 1000]
    boot = inst.get("boot_wall_ns")
    # the gateway's HB lines in order: a [HB-STALL] at the time of the timed line before it
    gw, last_ms = [], None
    for line in inst.get("hb_lines", []):
        m = re.search(r"^\[HB(?:-WAKE)?\] \+(\d+)ms", line)
        if m:
            last_ms = int(m.group(1))
        if line.startswith(("[HB-WAKE]", "[HB-STALL]")) and boot and last_ms is not None:
            gw.append((boot / 1e6 + last_ms, line))
    out = {}
    for ph in phases:
        a, b = ph["wall_entry"], ph["wall_exit"]
        gws = [l for t, l in gw if a <= t <= b]
        if len(resets) != 1 or len(dumps) != 1:
            out[ph["name"]] = {"status": "not proven", "why": f"anchor: {len(resets)} wd.trip_reset records, {len(dumps)} trip_reset dumps",
                               "gateway": gws}
            continue
        t0 = resets[0]["t_wall_ns"] / 1e6 - dumps[0]
        inside = [t for t in ticks if a - 3000 <= t <= b + 3000]
        holes = [y - x for x, y in zip(inside, inside[1:])]
        if not inside or inside[0] > a + 2000 or inside[-1] < b - 2000 or (holes and max(holes) > 3000):
            out[ph["name"]] = {"status": "not proven", "why": "the watchdog's own records do not cover the phase", "gateway": gws}
            continue
        if steps:
            out[ph["name"]] = {"status": "not proven", "why": f"VM clock steps {steps} ms", "gateway": gws}
            continue
        gaps = [int(m.group(2)) for m in re.finditer(r"\[HB-RISING\] \+(\d+)ms True-to-True gap (\d+)ms", wd)
                if a <= t0 + int(m.group(1)) <= b]
        out[ph["name"]] = ({"status": "bound", "statement": "no receipt gap over 200 ms: every gap < 201 ms (p99 < 300 ms met)", "gateway": gws}
                           if not gaps else {"status": "GAPS", "gaps_ms": gaps, "gateway": gws})
    return out


def main(run: Path, witness_only: bool = False) -> int:
    rep = json.loads((run / "report.json").read_text())
    ck = rep.get("checks") or {}
    probe = ck.get("probe") or {}
    inst = ck.get("instruments") or {}
    # every model word and compute end of the run, from every record of it:
    # the probe's kept lists, the logs it cleared, the phases' own drains and
    # the page's telemetry in the trace (the same page clock: rx_ms) — an end
    # received before a phase's entry releases its shard there (finishedBefore)
    models, ends, seen_m, seen_e = [], [], set(), set()

    def add_model(m):
        k = (m["request"], m["shard"], m["instance"])
        if k not in seen_m:
            seen_m.add(k)
            models.append(m)

    def add_end(e):
        k = (e["request"], e["shard"], e["gen"], e["instance"], e["tick"])
        if k not in seen_e:
            seen_e.add(k)
            ends.append(e)
    for m in probe.get("models", []):
        add_model(m)
    for e in probe.get("ends", []):
        add_end(e)
    for lg in (probe.get("logs") or {}).values():
        for m in ((lg or {}).get("witness") or {}).get("models", []):
            add_model(m)
        for e in ((lg or {}).get("witness") or {}).get("ends", []):
            add_end(e)
    for ph in probe.get("phases", []):
        for e in (ph.get("witness") or {}).get("ends", []):
            add_end(e)
    # --witness-only (the control): the page's witness log alone, no trace telemetry
    for e in ([] if witness_only else inst.get("trace", [])):
        if e.get("tag") in ("browser.collision.model_built", "browser.collision.model_reused") and e.get("id") is not None:
            add_model({"request": e["id"], "shard": e.get("shard"), "instance": e.get("instance"), "built": e["tag"].endswith("built"),
                       "recv": None})
        elif e.get("tag") == "browser.collision.sweep_compute_end" and e.get("id") is not None:
            add_end({"request": e["id"], "shard": e.get("shard"), "gen": e.get("gen"), "instance": e.get("instance"),
                     "tick": e.get("tick"), "recv": e.get("rx_ms")})
    sel = ck.get("phases_selected") or {"set": "all", "base": [], "check": ["check_camera", "check_dialog",
              "check_hidden_synthetic", "check_hidden_real", "check_hidden_real_long", "check_run"]}
    phases = probe.get("phases", [])
    inputs, names, skipped, hidden = [], [], [], {}
    run_gen_of = {e["id"]: e.get("run_gen") for e in inst.get("trace", [])
                  if e.get("tag") == "browser.collision.sweep_start" and e.get("id") is not None}
    for ph in phases:
        if ph.get("kind") == "hidden_real":
            hidden[ph["name"]] = hidden_proof(ph)
        # a baseline phase has no check to prove (its ticks are instrumentation only)
        if not ph.get("ticks") or ph.get("base") or ph["name"].startswith("base_"):
            continue
        if ph.get("kind") == "hidden_real" and (ph.get("hidden") or {}).get("vis", ph.get("vis")) != "hidden":
            skipped.append({"phase": ph["name"], "why": hidden[ph["name"]][1]})
            continue
        w = ph.get("witness") or {}
        words = w.get("words", [])
        # each request in its own window (the run's provisional and full checks
        # are two requests — a named deviation); one request for the others
        # (the run phase: only the run's own requests — after the one the page
        # had before the run began, `before`)
        # the run's own requests are its RUN checks (the page's sweep_start
        # names their run generation): an idle check posted after `before`
        # — the driver's G54 restore before the start renews the idle check,
        # which the run's check then cancels — is no run request (full run 3,
        # 2026-12-01: request 6, run_gen None, cancelled at the run check's start)
        # (a request whose sweep_start is not in the trace is no proven run check)
        reqs = (sorted({x["request"] for x in words if x["request"] > ph.get("before", -1)
                        and run_gen_of.get(x["request"]) is not None})
                if ph.get("kind") == "run" else ([words[-1]["request"]] if words else [-1]))
        if ph.get("kind") == "run" and not reqs:
            other = sorted({x["request"] for x in words if x["request"] > ph.get("before", -1)})
            skipped.append({"phase": ph["name"], "why": "no run check computed in the run phase (no request with a run generation; "
                                                       f"other requests with words: {other} — idle checks or no sweep_start in the trace)"})
            continue
        for req in reqs:
            gen = next((x["gen"] for x in words if x["request"] == req), 0)
            mine = [m for m in models if m["request"] == req]
            shards = [{"request": req, "shard": m["shard"], "gen": gen, "instance": m["instance"]} for m in mine]
            entry = (max([ph["entry"]] + [m["recv"] for m in mine if m.get("recv") is not None]) if len(reqs) > 1
                     else ph["entry"])
            inputs.append({"phase": {"name": f"{ph['name']}#{req}", "entry": entry, "exit": ph["exit"]}, "ticks": w.get("ticks", []),
                           "words": [x for x in words if x["request"] == req],
                           "ends": [x for x in ends if x["request"] == req and x.get("recv") is not None], "shards": shards})
            names.append(f"{ph['name']}#{req}")
    source = run / "phaseProof.ts"
    verdicts = evaluate(source, inputs) if inputs else []
    # in the run phase only its LAST request must be proven computing at the
    # exit; an earlier one (the provisional range) ends inside it by its rules
    last = {}
    for n in names:
        last[n.split("#")[0]] = n
    for n, v in zip(names, verdicts):
        if last[n.split("#")[0]] != n:
            v["why"] = [w for w in v["why"] if not w.startswith("no shard proven computing at the exit")]
            v["ok"] = not v["why"]
    boot = inst.get("boot_wall_ns")
    wakes = []
    for line in inst.get("hb_wake", []):
        m = re.search(r"\+(\d+)ms .*gap (\d+)ms", line)
        if m and boot:
            wakes.append({"wall": boot / 1e9 + int(m.group(1)) / 1000, "gap_ms": int(m.group(2))})

    def where(t: float) -> str:
        for ph in phases:
            if ph["wall_entry"] / 1000 <= t <= ph["wall_exit"] / 1000:
                return ph["name"]
        return "between phases"
    # every gateway event, OPEN unless attributions.json (an investigation) names its cause
    att = {}
    if (run / "attributions.json").exists():
        att = json.loads((run / "attributions.json").read_text())
    near_src = [(e["t"], {k: v for k, v in e.items() if k != "t"}) for e in (ck.get("driver_events") or [])]
    near_src += [(r["t"] / 1000, {"probe": r.get("kind"), **({"name": r["name"]} if "name" in r else {})})
                 for r in probe.get("records", []) if r.get("kind") in ("phase", "ensure", "vis_after_enter", "vis_after_exit", "sim", "finish")]
    events = []

    def add(tag, t, fields):
        eid = f"{tag}@{time.strftime('%H:%M:%S', time.localtime(t))}.{int(t * 1000) % 1000:03d}"
        events.append({"id": eid, "tag": tag, "at": where(t), "wall": round(t, 3), **fields,
                       "near": [x for tt, x in near_src if abs(tt - t) <= 10][:6],
                       "attribution": att.get(eid, "OPEN")})
    for e in inst.get("trace", []):
        tag = e.get("tag", "")
        if tag.startswith(("lag.window", "wd.hb_edge", "safety.")):
            add(tag, e["t_wall_ns"] / 1e9, {k: e.get(k) for k in ("drift_ms", "window_ms", "dominant_phase", "last_phase", "level",
                                                                  "edge", "gap_ms", "reason", "proc") if k in e})
    for w in wakes:
        add("HB-WAKE", w["wall"], {"gap_ms": w["gap_ms"]})
    events.sort(key=lambda e: e["wall"])
    perf = [e for e in inst.get("trace", []) if e.get("tag") == "browser.viewer.perf"]
    visible = {}
    for ph in phases:
        rows = [e for e in perf if ph["wall_entry"] * 1e6 <= e["t_wall_ns"] <= ph["wall_exit"] * 1e6 + 5e9]
        visible[ph["name"]] = {"rows": len(rows), "vis": sorted({str(r.get("vis")) for r in rows}),
                               **{k: [r.get(k) for r in rows][:12] for k in ("gap_p95_ms", "gap_max_ms", "age_max_ms", "in_delay_max_ms",
                                                                        "mt_late_max_ms", "jank_ms")}}
    costs = [{"id": e.get("id"), "ms": e.get("ms"), "sweep_ms": e.get("sweep_ms"), "shards": e.get("shards"), "samples": e.get("samples"),
              "coarsened": e.get("coarsened"), "truncated": e.get("truncated"), "covered": e.get("covered"),
              "shard_costs": e.get("shard_costs"),
              # the findings (the near fixture must have none: its clearance stays outside the margin)
              "intervals": len(e.get("intervals") or []) if isinstance(e.get("intervals"), list) else e.get("intervals"),
              # the measured rate: samples per shard-second of the shards' OWN active compute (and per wall second)
              "samples_per_shard_s": (round(e["samples"] * 1000 / sum(c["sweep_ms"] for c in e["shard_costs"]))
                                      if e.get("samples") and e.get("shard_costs") and sum(c["sweep_ms"] for c in e["shard_costs"]) else None),
              "samples_per_wall_s": round(e["samples"] * 1000 / e["ms"]) if e.get("samples") and e.get("ms") else None}
             for e in inst.get("trace", []) if e.get("tag") == "browser.collision.sweep_done"]
    starts = [{"id": e.get("id"), "max_samples": e.get("max_samples"), "max_shards": e.get("max_shards"), "run_gen": e.get("run_gen"),
               "points": e.get("points")} for e in inst.get("trace", []) if e.get("tag") == "browser.collision.sweep_start"]
    shard_rule = {"requests": len(starts), "with_max_shards": [s for s in starts if s["max_shards"] is not None],
                  "held": bool(starts) and all(s["max_shards"] is None for s in starts)}
    # per phase: the verdict(s), the hidden proof, the shards that took part, the rates, the follow-up, the events
    by_phase = {}
    for n, v in zip(names, verdicts):
        by_phase.setdefault(n.split("#")[0], []).append((n, v))
    # a run recorded before the driver collected the watchdog's records: read from its logs
    if not any(e.get("tag") == "wd.trip_reset" for e in inst.get("trace", [])):
        extra = []
        for tf in sorted((run / "logs").glob("trace.ndjson*")):
            for line in open(tf, errors="replace"):
                if '"tag":"wd.trip_reset"' in line or '"tag":"wd.tick_summary"' in line or '"tag":"browser.hold.refused"' in line:
                    try:
                        extra.append(json.loads(line))
                    except ValueError:
                        pass
        inst = {**inst, "trace": inst.get("trace", []) + extra}
    stalls = [e for e in inst.get("trace", []) if e.get("tag") == "browser.stall"]
    refused = [e for e in inst.get("trace", []) if e.get("tag") == "browser.hold.refused"]
    wdb = watchdog_bound(run, inst, phases)
    stops = {k[:-len("_stop")]: v for e in (ck.get("driver_events") or []) for k, v in e.items() if k.endswith("_stop")}
    per_phase = []
    for ph in phases:
        name = ph["name"]
        hp = hidden.get(name)
        row = {"phase": name, "kind": ph.get("kind"), "ticks": ph.get("ticks"), "ms": round(ph["exit"] - ph["entry"]),
               "hidden": ({"vis": (ph.get("hidden") or {}).get("vis", ph.get("vis")), "how": (ph.get("hidden") or {}).get("how"),
                           "windows": (ph.get("hidden") or {}).get("windows"), "canary": hp[2], "measurable": hp[0], "why": hp[1]}
                          if hp else None),
               "events": [e["id"] + " " + e["attribution"] for e in events if e["at"] == name],
               "visible_page": visible_page(ph, perf, stalls, refused) if not ph.get("kind", "").startswith("hidden") else None,
               # the instrumentation's own cost, apart (Codex R556): ticks the driver issued,
               # witness words the page received, their telemetry rows in the trace
               "instrumentation": {"ticks": len((ph.get("witness") or {}).get("ticks", [])),
                                   "witness_words": len((ph.get("witness") or {}).get("words", [])),
                                   "sweep_witness_rows": sum(1 for e in inst.get("trace", []) if e.get("tag") == "browser.collision.sweep_witness"
                                                             and ph["wall_entry"] <= e["t_wall_ns"] / 1e6 <= ph["wall_exit"])},
               "hal_heartbeat": wdb.get(name),
               "stop_tap": ({**(stops.get("base_run" if name == "base_run" else "run") or {}), "page": ph.get("tap")}
                            if ph.get("kind") == "run" else None)}
        if ph.get("ticks") and not (ph.get("base") or name.startswith("base_")):
            row["verdicts"] = [{"request": n.split("#")[1], "ok": v["ok"], "why": v["why"], "computingAtExit": v["computingAtExit"],
                                "issueGapMs": v.get("issueGapMs"),
                                "shards": [{"key": s["key"], "ok": s["ok"], "why": s["why"], "confirmed": len(s["confirmed"]),
                                            "leftAt": s["leftAt"], "finishedBefore": s["finishedBefore"],
                                            "computingAtExit": s["computingAtExit"]} for s in v["shards"]]}
                               for n, v in by_phase.get(name, [])]
            row["follow_up"] = ph.get("follow")
            # each shard's own follow-up word (a tick issued after X), from the phase's words
            w_all = (ph.get("witness") or {}).get("words", [])
            iss = {t["tick"]: t["at"] for t in (ph.get("witness") or {}).get("ticks", [])}
            fol = {}
            for w in w_all:
                k = f"{w['request']}/{w['shard'] if w['shard'] is not None else '-'}/{w['gen'] if w['gen'] is not None else '-'}/{w['instance']}"
                if iss.get(w["tick"], -1) > ph["exit"] and k not in fol:
                    fol[k] = {"tick": w["tick"], "issued_after_X_ms": round(iss[w["tick"]] - ph["exit"], 1),
                              "recv_after_X_ms": round(w["recv"] - ph["exit"], 1)}
            row["follow_up_per_shard"] = fol
            w = ph.get("witness") or {}
            row["rates"] = shard_rates(w.get("words", []), ph["entry"], ph["exit"])
            reqs = {int(x["request"]) for x in row["verdicts"] if x["request"].lstrip("-").isdigit()}
            row["instances"] = sorted({f"req {m['request']} shard {m['shard']} {m['instance']} {'built' if m.get('built') else 'reused'}"
                                       for m in models if m["request"] in reqs})
            row["accepted"] = (bool(row["verdicts"]) and all(x["ok"] for x in row["verdicts"])
                               and (hp is None or hp[0]))
        else:
            row["accepted"] = hp[0] if hp else None
        per_phase.append(row)
    lim = probe.get("limits") or {}
    asked = (ck.get("limits") or {})
    out = {"run": str(run), "commit": rep.get("commit"), "phase_set": sel, "browser": {"driver": ck.get("browser"), "launch": probe.get("launch")},
           "restore": {"report": (rep.get("restore") or {}).get("outcome"),
                       "post": (json.loads((run / "restore-post.json").read_text()).get("outcome")
                                if (run / "restore-post.json").exists() else None)},
           "seam": (f"maxSamples lifted to {asked.get('max_samples')} (measurement seam, deviation 15; the page held "
                    f"{lim.get('maxSamples')})" if asked.get("max_samples") else "none — the product's own sample limit"),
           "shard_rule": shard_rule, "phases": per_phase, "skipped": skipped,
           "verdicts": [{"phase": n, "ok": v["ok"], "why": v["why"], "computingAtExit": v["computingAtExit"],
                         "issueGapMs": v.get("issueGapMs"),
                         "shards": [{"key": s["key"], "ok": s["ok"], "n": len(s["confirmed"]), "leftAt": s["leftAt"]} for s in v["shards"]]}
                        for n, v in zip(names, verdicts)],
           "follow_up": {ph["name"]: ph.get("follow") for ph in phases if ph.get("ticks")},
           "events": events, "visible": visible, "costs": costs, "driver_events": ck.get("driver_events"),
           "probe_errors": probe.get("errors"), "console_errors": len(probe.get("console", [])), "headful": probe.get("headful"),
           "program": ck.get("program"),
           # the display the page ran on and the pre-check (frames/s, WebGL, cores), and its frames after each real hidden spell
           "display": probe.get("display"), "raf_check": probe.get("raf_check"),
           "raf_after_hidden": [r.get("raf") for r in probe.get("records", []) if r.get("kind") == "vis_after_exit"],
           "ensure": [{k: r.get(k) for k in ("renewed", "remaining_s", "need_ms", "ready_to_go_ms", "go_to_busy_ms", "rate_per_s")}
                      for r in probe.get("records", []) if r.get("kind") == "ensure"],
           "finish": [{k: r.get(k) for k in ("waited_ms", "ended")} for r in probe.get("records", []) if r.get("kind") == "finish"],
           # each camera phase's drag: did it move the camera (else it proves nothing)
           "camera_moved": [r.get("moved") for r in probe.get("records", []) if r.get("kind") == "camera_moved"],
           "spindle_tool": ck.get("spindle_tool"),
           # the measurement's diag seams as asked and as the page held them (deviation 15)
           "limits": {"asked": asked, "page": lim},
           # every check the page started, with the limit and shards its request named
           "requests": starts, "crashes": rep.get("crashes"), "error": rep.get("error")}
    want = set(sel["check"]) | set(sel.get("base", []))
    got = {r["phase"]: r for r in per_phase}
    missing = sorted(want - set(got))
    ok = (not missing and not out["error"] and all(got[n]["accepted"] for n in sel["check"])
          and all(got[n]["accepted"] is not False for n in sel.get("base", []))
          and shard_rule["held"] and not [e for e in events if e["attribution"] == "OPEN"])
    out["missing"] = missing
    out["phases_ok"] = ok
    out["witness_only"] = witness_only
    suffix = "-witness-only" if witness_only else ""
    (run / f"checks-report{suffix}.json").write_text(json.dumps(out, indent=1))
    # the lines: per phase ok / why, shards, computing at exit, follow-up, issue gap, canary, events
    lines = [f"run {run.name}  commit {out['commit']}  set {sel['set']}  browser {(probe.get('launch') or {}).get('browser')} "
             f"{(probe.get('launch') or {}).get('version')}  restore {out['restore']['report']}/{out['restore']['post']}",
             f"launch: {(probe.get('launch') or {}).get('method')}"
             + (f"; prefs SET BY THE PROBE {(probe.get('launch') or {}).get('prefs_set_by_probe')} "
                f"({(probe.get('launch') or {}).get('prefs_note')})" if (probe.get('launch') or {}).get('prefs_set_by_probe') else ""),
             f"pre-check: {(probe.get('raf_check') or {}).get('per_s')} frames/s, WebGL {(probe.get('raf_check') or {}).get('gl')}, "
             f"cores {(probe.get('raf_check') or {}).get('cores')}, precheck {(probe.get('display') or {}).get('precheck')}",
             f"seam: {out['seam']}",
             f"shard rule: {'held' if shard_rule['held'] else 'NOT held'} ({shard_rule['requests']} requests, "
             f"{len(shard_rule['with_max_shards'])} with max_shards)"]
    for r in per_phase:
        h = r["hidden"]
        hs = (f" hidden={h['vis']} ({h['how']}) canary {h['canary'].get('visible_per_s')}/s -> {h['canary'].get('hidden_per_s')}/s"
              + (f", after {h['canary'].get('late_from_s')} s {h['canary'].get('late_per_s')}/s" if h["canary"].get("late_per_s") is not None else "")
              + (f" [{h['why']}]" if h["why"] else "")) if h else ""
        lines.append(f"{r['phase']}: accepted={r['accepted']}{hs}")
        for v in r.get("verdicts", []):
            lines.append(f"  req {v['request']}: ok={v['ok']} why={v['why']} computingAtExit={v['computingAtExit']} issueGapMs={v['issueGapMs']}")
            for s in v["shards"]:
                lines.append(f"    shard {s['key']}: ok={s['ok']} confirmed={s['confirmed']} leftAt={s['leftAt']} "
                             f"computingAtExit={s['computingAtExit']} finishedBefore={s['finishedBefore']}"
                             f" follow-up={(r.get('follow_up_per_shard') or {}).get(s['key'])}{' why=' + s['why'] if s['why'] else ''}")
        ins = r.get("instrumentation") or {}
        if ins.get("ticks") or ins.get("sweep_witness_rows"):
            lines.append(f"  instrumentation: {ins['ticks']} driver ticks, {ins['witness_words']} witness words, "
                         f"{ins['sweep_witness_rows']} sweep_witness telemetry rows")
        if r.get("ticks"):
            lines.append(f"  follow-up: {r.get('follow_up')}")
            for x in r.get("rates", []):
                lines.append(f"  rate {x}")
        vp = r.get("visible_page")
        if vp:
            ag, inp = vp["status_age_ms"], vp["input_delay_ms"]
            lines.append(f"  visible page: status age p95 {ag['all'].get('p95')} ms (interior {ag['interior'].get('p95')}), max {ag['max']} -> "
                         f"{ag['target_p95_lt_50']}; cadence p95 {vp['status_cadence_ms'].get('p95')} max {vp['status_cadence_ms'].get('max')}; "
                         f"frames/s {vp['frames_per_s']} (renders/s {vp['renders_per_s']}, rAF gap max {vp['raf_gap_max_ms']}); "
                         f"main thread late max {vp['main_thread_late_max_ms']}")
            lines.append(f"  input: {inp['presses']} presses, delay p95 {inp.get('p95')} max {inp['max']}; slow-to-paint p95 "
                         f"{inp['slow_to_paint_16ms'].get('p95')} max {inp['slow_to_paint_16ms'].get('max')}; stalls over 150 ms "
                         f"{vp['stalls']['over_150ms']} (max gap {vp['stalls']['max_gap_ms']}, long tasks {vp['stalls']['long_tasks']}); "
                         f"holds refused {vp['holds_refused']}; rows {vp['rows']}")
        hb = r.get("hal_heartbeat")
        if hb:
            lines.append(f"  HAL heartbeat: {hb.get('status')} {hb.get('statement') or hb.get('why') or hb.get('gaps_ms')}; gateway {hb.get('gateway')}")
        sp = r.get("stop_tap")
        if sp:
            lines.append(f"  stop tap: input delay {sp.get('tap_input_delay_ms')} ms ({sp.get('tap_label')!r}), status idle "
                         f"{sp.get('idle_after_tap_ms')} ms after the tap event ({sp.get('idle_after_click_call_ms')} after the click call), "
                         f"interp at the tap {sp.get('interp_at_tap')}, error {sp.get('tap_error')}")
        for e in r["events"]:
            lines.append(f"  event {e}")
    for e in events:
        if e["at"] == "between phases":
            lines.append(f"between phases: {e['id']} {e['attribution']} {({k: e[k] for k in ('drift_ms', 'dominant_phase', 'gap_ms') if k in e})}")
    for c in costs:
        lines.append(f"sweep_done {c['id']}: samples {c['samples']} shards {c['shards']} {c['samples_per_shard_s']}/shard-s "
                     f"{c['samples_per_wall_s']}/wall-s truncated {c['truncated']} coarsened {c['coarsened']} findings {c['intervals']}")
    for sk in skipped:
        lines.append(f"not evaluated: {sk['phase']} — {sk['why']}")
    lines.append(f"missing phases: {missing}  probe errors: {probe.get('errors')}  run error: {out['error']}")
    lines.append(f"PHASES_OK={ok}")
    (run / f"checks-report{suffix}.txt").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    # python3 checks_report.py <run-dir> [--witness-only]
    raise SystemExit(main(Path(sys.argv[1]), witness_only="--witness-only" in sys.argv[2:]))
