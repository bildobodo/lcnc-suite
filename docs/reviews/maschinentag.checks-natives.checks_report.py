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
  every one is listed; an unattributed one keeps the proof OPEN.

    python3 checks_report.py <run-dir>
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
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


def main(run: Path) -> int:
    rep = json.loads((run / "report.json").read_text())
    ck = rep.get("checks") or {}
    probe = ck.get("probe") or {}
    models = probe.get("models", [])
    inputs, names, skipped = [], [], []
    for ph in probe.get("phases", []):
        if not ph.get("ticks"):
            continue
        if ph.get("kind") == "hidden_real" and ph.get("vis") != "hidden":
            skipped.append({"phase": ph["name"], "why": f"the page was not hidden by the browser (visibilityState {ph.get('vis')!r})"})
            continue
        w = ph.get("witness") or {}
        words = w.get("words", [])
        # each request in its own window (the run's provisional and full checks
        # are two requests — a named deviation); one request for the others
        # (the run phase: only the run's own requests — after the one the page
        # had before the run began, `before`)
        reqs = (sorted({x["request"] for x in words if x["request"] > ph.get("before", -1)}) if ph.get("kind") == "run"
                else ([words[-1]["request"]] if words else [-1]))
        for req in reqs:
            gen = next((x["gen"] for x in words if x["request"] == req), 0)
            mine = [m for m in models if m["request"] == req]
            shards = [{"request": req, "shard": m["shard"], "gen": gen, "instance": m["instance"]} for m in mine]
            entry = max([ph["entry"]] + [m["recv"] for m in mine]) if len(reqs) > 1 else ph["entry"]
            inputs.append({"phase": {"name": f"{ph['name']}#{req}", "entry": entry, "exit": ph["exit"]}, "ticks": w.get("ticks", []),
                           "words": [x for x in words if x["request"] == req],
                           "ends": [x for x in w.get("ends", []) if x["request"] == req], "shards": shards})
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
    inst = ck.get("instruments") or {}
    boot = inst.get("boot_wall_ns")
    wakes = []
    for line in inst.get("hb_wake", []):
        m = re.search(r"\+(\d+)ms .*gap (\d+)ms", line)
        if m and boot:
            wakes.append({"wall": boot / 1e9 + int(m.group(1)) / 1000, "gap_ms": int(m.group(2))})
    phases = probe.get("phases", [])

    def where(t: float) -> str:
        for ph in phases:
            if ph["wall_entry"] / 1000 <= t <= ph["wall_exit"] / 1000:
                return ph["name"]
        return "between phases"
    events = []
    for e in inst.get("trace", []):
        tag = e.get("tag", "")
        if tag.startswith(("lag.window", "wd.hb_edge", "safety.")):
            events.append({"tag": tag, "at": where(e["t_wall_ns"] / 1e9), **{k: e.get(k) for k in ("culprit", "max_ms", "level") if k in e}})
    for w in wakes:
        events.append({"tag": "HB-WAKE", "at": where(w["wall"]), "gap_ms": w["gap_ms"]})
    perf = [e for e in inst.get("trace", []) if e.get("tag") == "browser.viewer.perf"]
    visible = {}
    for ph in phases:
        rows = [e for e in perf if ph["wall_entry"] * 1e6 <= e["t_wall_ns"] <= ph["wall_exit"] * 1e6 + 5e9]
        visible[ph["name"]] = {"rows": len(rows), "vis": sorted({str(r.get("vis")) for r in rows}),
                               **{k: [r.get(k) for r in rows][:12] for k in ("gap_p95_ms", "gap_max_ms", "age_max_ms", "in_delay_max_ms",
                                                                        "mt_late_max_ms", "jank_ms")}}
    costs = [{"id": e.get("id"), "ms": e.get("ms"), "sweep_ms": e.get("sweep_ms"), "shard_costs": e.get("shard_costs")}
             for e in inst.get("trace", []) if e.get("tag") == "browser.collision.sweep_done"]
    out = {"skipped": skipped, "verdicts": [{"phase": n, "ok": v["ok"], "why": v["why"], "computingAtExit": v["computingAtExit"],
                         "issueGapMs": v.get("issueGapMs"),
                         "shards": [{"key": s["key"], "ok": s["ok"], "n": len(s["confirmed"]), "leftAt": s["leftAt"]} for s in v["shards"]]}
                        for n, v in zip(names, verdicts)],
           "follow_up": {ph["name"]: ph.get("follow") for ph in phases if ph.get("ticks")},
           "events": events, "visible": visible, "costs": costs, "driver_events": ck.get("driver_events"),
           "probe_errors": probe.get("errors"), "headful": probe.get("headful"), "program": ck.get("program"),
           # the display the page ran on and the pre-check (frames/s, WebGL), and its frames after each real hidden spell
           "display": probe.get("display"), "raf_check": probe.get("raf_check"),
           "raf_after_hidden": [r.get("raf") for r in probe.get("records", []) if r.get("kind") == "vis_after_exit"],
           # each camera phase's drag: did it move the camera (else it proves nothing)
           "camera_moved": [r.get("moved") for r in probe.get("records", []) if r.get("kind") == "camera_moved"],
           "spindle_tool": ck.get("spindle_tool"),
           # the measurement's diag seams as asked and as the page held them (deviation 15)
           "limits": {"asked": ck.get("limits"), "page": probe.get("limits")},
           # every check the page started, with the limit and shards its request named
           "requests": [{"id": e.get("id"), "max_samples": e.get("max_samples"), "max_shards": e.get("max_shards"),
                         "run_gen": e.get("run_gen")}
                        for e in inst.get("trace", []) if e.get("tag") == "browser.collision.sweep_start"]}
    (run / "checks-report.json").write_text(json.dumps(out, indent=1))
    ok = all(v["ok"] for v in out["verdicts"]) and not skipped and len({n.split("#")[0] for n in names}) == 6
    print(json.dumps({"phases_ok": ok, "verdicts": [(v["phase"], v["ok"], v["why"][:2]) for v in out["verdicts"]],
                      "events": len(events), "errors": probe.get("errors")}, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))
