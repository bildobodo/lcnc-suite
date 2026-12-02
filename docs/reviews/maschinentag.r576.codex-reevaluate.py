#!/usr/bin/env python3
"""R576: read-only recomputation and supplementary raw-word checks.
Extracts pinned evaluators to /tmp. Never starts a browser, service or machine.
The supplementary check reuses only decoding and the fixed clock relation;
it checks source-time entry, chain and follow-up itself.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HEAD = "c995436aca40d1776c866e4a5d8110f260896e34"
ap = argparse.ArgumentParser()
ap.add_argument("--repo", default="/home/cnc/lcnc-suite")
ap.add_argument("--run", default="/home/cnc/claude-work/checks/guided/runs/20261202T195816-mac")
ap.add_argument("--out", required=True)
a = ap.parse_args()
tmp = Path(tempfile.mkdtemp(prefix="codex-r576-eval-", dir="/tmp"))
sources = {}
for name in ("guided_report.py", "guided_clock.py", "checks_report.py"):
    group = "checks-natives" if name == "checks_report.py" else "checks-guided"
    path = f"docs/reviews/maschinentag.{group}.{name}"
    data = subprocess.check_output(["git", "-C", a.repo, "show", f"{HEAD}:{path}"])
    (tmp / name).write_bytes(data)
    sources[path] = hashlib.sha256(data).hexdigest()
sys.path.insert(0, str(tmp))
import checks_report
import guided_report as gr
import guided_clock as gc

run = Path(a.run)
report = json.loads(json.dumps(gr.report(run), default=str))
saved = json.loads((run / "guided-report.json").read_text())
review_copy = json.loads((Path(a.repo) / "docs/reviews/maschinentag.r576.mac-session-report.json").read_text())
assert report == saved == review_copy
session = json.loads((run / "session.json").read_text())
assert session == json.loads((Path(a.repo) / "docs/reviews/maschinentag.r576.mac-session.json").read_text())
trace = [json.loads(s) for s in (run / "trace.ndjson").read_text().splitlines() if s.strip()]
page = session["page"]
rows = [r for r in trace if r.get("page") == page]
progress = [r for r in rows if r.get("tag") == "browser.collision.progress"]
clocks = [r for r in rows if r.get("tag") == "browser.collision.clock"]
words = gr.words_of(progress)
starts = [r for r in rows if r.get("tag") == "browser.collision.sweep_start"]
assert {r["pid"] for r in rows} == {597097}
assert session["conn"] == 2 and session["breach"] is None
assert len(report["phases"]) == 8 and all(p["status"] == "valid attempt" and not p["problems"] for p in report["phases"])
assert len(report["actions"]) == 4 and all(x["measurement_valid"] for x in report["actions"])

def raw_chain(mine, entry, exit_):
    mine = sorted(mine, key=lambda w: w["wseq"])
    assert mine and len({w["gen"] for w in mine}) == 1
    assert not any(w["state"] != "computing" and w["src"][0] <= exit_ for w in mine)
    steps = [w for w in mine if w["state"] == "computing"]
    first = next((w for w in steps if entry <= w["src"][0] and w["src"][1] <= entry + 1000), None)
    tail = next((w for w in steps if exit_ < w["src"][0] and w["src"][1] <= exit_ + 1000), None)
    assert first is not None and tail is not None
    chain = [w for w in steps if first["wseq"] <= w["wseq"] <= tail["wseq"]]
    assert all(b["wseq"] > a["wseq"] and b["progress"] >= a["progress"] for a, b in zip(chain, chain[1:]))
    gap = max(b["src"][1] - a["src"][0] for a, b in zip(chain, chain[1:]))
    assert gap <= 1000 and tail["progress"] > first["progress"]
    return {"words": len(chain), "max_gap_ms": round(gap, 3),
            "entry_after_ms": [round(t-entry, 3) for t in first["src"]],
            "follow_after_ms": [round(t-exit_, 3) for t in tail["src"]],
            "progress_first": first["progress"], "progress_last": tail["progress"]}

raw, mutations, phases, instrumentation = [], [], [], []
for p in report["phases"]:
    v = p["visible"]
    entry, exit_ = p["window"]["window"]
    phases.append({"name": p["name"], "status": p["status"], "activity_ms": p["window"].get("activity_ms"),
                   "status_age_p95_ms": v["status_age_ms"]["all"]["p95"],
                   "status_cadence_p50_ms": v["status_cadence_ms"]["p50"],
                   "raf_ticks_s": v["frames_per_s"], "renders_s": v["renders_per_s"],
                   "raf_gap_max_ms": v["raf_gap_max_ms"], "main_thread_late_max_ms": v["main_thread_late_max_ms"],
                   "input_max_ms": v["input_delay_ms"]["max"], "stalls": v["stalls"],
                   "watchdog_summary": p["watchdog_summary"], "gateway_events": p["gateway_events"],
                   "targets": p["targets"]})
    instrumentation.append({"name": p["name"], "window_ms": round(exit_-entry, 1),
        "clock_exchanges_completed_inside": sum(entry <= r.get("p1", -1) <= exit_ for r in clocks),
        "progress_envelopes_base_inside": sum(entry <= r.get("base", -1) <= exit_ for r in progress),
        "perf_windows_fully_inside": sum(r.get("tag") == "browser.viewer.perf" and
                                        entry <= r.get("win_start", -1) and r.get("win_end", float('inf')) <= exit_ for r in rows),
        "meaning": "event counts, not CPU cost; clock/progress instrumentation is additional check work"})
    if p["mode"] != "check":
        continue
    load = p["load"]
    assert load["verdict"] == "proven" and load["k"] == 2
    assert sorted(s["shard"] for s in load["shards"]) == [0, 1]
    start = [s for s in starts if s["id"] == load["request"]]
    assert len(start) == 1 and start[0]["max_samples"] == 2000000000 and start[0]["max_shards"] is None
    if p["kind"] == "run_camera":
        assert load["req_kind"] == "run" and load["run_gen"] == 1
        assert any(r.get("tag") == "browser.collision.run_check_start" and r.get("gen") == 1 and r.get("run") == 2 for r in rows)
    for shard in load["shards"]:
        rel, why = gc.worker_relation(clocks, shard["instance"], entry)
        assert rel is not None and not gc.worker_contradiction(clocks, shard["instance"], rel, entry, exit_+1000)
        mine = [{**w, "src": (w["wt"]-rel.hi, w["wt"]-rel.lo)} for w in words
                if w["id"] == load["request"] and w["shard"] == shard["shard"] and w["instance"] == shard["instance"]]
        result = raw_chain(mine, entry, exit_)
        assert round(result["max_gap_ms"], 1) == shard["largest_step_gap_ms"]
        raw.append({"phase": p["name"], "request": load["request"], "shard": shard["shard"],
                    "instance": shard["instance"], **result})
        mid = (entry + exit_) / 2
        for name, bad in (("no_followup", [w for w in mine if w["src"][0] <= exit_]),
                          ("missing_shard", []),
                          ("three_second_gap", [w for w in mine if not mid-1500 < w["src"][0] < mid+1500])):
            try:
                raw_chain(bad, entry, exit_)
            except AssertionError:
                mutations.append({"phase": p["name"], "shard": shard["shard"], "case": name, "refused": True})
            else:
                raise AssertionError((p["name"], shard["shard"], name))

files = [p for p in run.rglob('*') if p.is_file()]
hashes = {str(p): {"sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "bytes": p.stat().st_size} for p in files}
out = {"head": HEAD, "run": str(run), "sources": sources, "inputs": hashes,
       "report_equal": True, "review_copy_equal": True, "session_copy_equal": True,
       "page": page, "gateway_pid": 597097, "connection": 2, "browser": report["browser"],
       "phases": phases, "raw_shard_chains": raw, "raw_countercases": mutations,
       "instrumentation_counts": instrumentation, "actions": report["actions"],
       "withdrawn": report["withdrawn"], "summary": report["summary"]}
Path(a.out).write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n")
print(json.dumps({"report_equal": True, "valid_phases": len(phases), "raw_shard_chains": len(raw),
                  "countercases_refused": len(mutations), "valid_actions": len(report["actions"])}))
