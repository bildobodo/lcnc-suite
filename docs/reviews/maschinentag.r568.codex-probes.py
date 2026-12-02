#!/usr/bin/env python3
"""R568: offline round trip through the real gateway-log reader and report.

Run with pytest available, e.g. the candidate's lcnc-gateway/.venv/bin/python3:
  python3 docs/reviews/maschinentag.r568.codex-probes.py --out /tmp/r568-replay
No socket, browser, gateway, watchdog or heavy test is started. Page/status
data are synthetic fixtures, not live measurements. Each reused-directory
case first persists a successful session with the actual Session.save_trace.
"""
import argparse
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HEAD = "d46f55e463e2e822bb7d9c1eeb598ffe9e0bfa6b"
REVIEW = "45485bc2b89ae7f5a4a949fabe2ce1119dc6a9c3"
p = argparse.ArgumentParser()
p.add_argument("--repo", default="/home/cnc/lcnc-suite")
p.add_argument("--out", required=True)
a = p.parse_args()
out = Path(a.out).resolve()
out.mkdir(parents=True, exist_ok=True)
sys.dont_write_bytecode = True
sources = tempfile.TemporaryDirectory(prefix="r568-source-")
work = Path(sources.name)

def extract(commit, path, dest):
    target = work / dest
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(subprocess.check_output(["git", "-C", a.repo, "show", f"{commit}:{path}"]))

for f in ("guided_clock.py", "guided_report.py", "checks_guided.py", "test_guided.py"):
    extract(HEAD, "docs/reviews/maschinentag.checks-guided." + f, f)
extract(HEAD, "docs/reviews/maschinentag.checks-natives.checks_report.py", "checks_report.py")
for f in (
    "maschinentag.r563.codex-progress-countermodel.json",
    "maschinentag.r564.codex-probes.json", "maschinentag.r565.codex-probes.json",
    "maschinentag.r566.codex-probe.json", "maschinentag.r566.codex-action-probe.json",
    "maschinentag.r566.codex-camera-rows.json", "maschinentag.r566.codex-camera-result.json",
    "maschinentag.r567.codex-probe.json", "maschinentag.r567.codex-action-probe.json",
):
    extract(REVIEW, "docs/reviews/" + f, "fixtures/" + f)
sys.path.insert(0, str(work))
spec = importlib.util.spec_from_file_location("checks_report", work / "checks_report.py")
module = importlib.util.module_from_spec(spec)
sys.modules["checks_report"] = module
spec.loader.exec_module(module)
import checks_guided as cg
import guided_report as gr
import test_guided as fx

case = fx.TestR566Run()
trace = [r for rs in case.trace().values() for r in rs] + [
    {"tag": "boot", "proc": "gateway", "pid": 123, "t0_mono": 0, "t_mono_ms": 0},
    {"tag": "boot.start", "pid": 123, "t_mono_ms": 0},
]
rec = {"name": "check-run-camera", "kind": "run_camera", "mode": "check",
       "page": "P", "run_id": 41, "g0": -1, "g1": 21_000}

def session(run, reader):
    gw = SimpleNamespace(error=None, safety_trip=None, frames_log=case.frames())
    s = cg.Session(gw, SimpleNamespace(records=trace, poll=lambda: []), None,
                   device_id="D", build="B", out=run, gwlog=reader)
    s.page, s.steps = "P", [dict(rec)]
    return s

def brief(result):
    return {k: result[k] for k in ("status", "problems")}

results = {}
for reused in (False, True):
    for state in ("empty", "wake_at_entry", "missing", "rotated"):
        with tempfile.TemporaryDirectory(prefix="r568-case-") as td:
            root = Path(td)
            run, live = root / "out", root / "live.log"
            if reused:
                live.write_text("")
                previous = session(run, cg.GatewayLogTail(live))
                previous.gwlog.poll()
                previous.write()
                previous.save_trace([], [])
                assert gr.report(run)["phases"][0]["status"] == "valid attempt"
                live.unlink()
            if state != "missing":
                live.write_text("")
            reader = cg.GatewayLogTail(live)
            if state == "wake_at_entry":
                live.write_text("[HB-WAKE] +50ms drift=70ms\n")
            elif state == "rotated":
                live.rename(root / "old-live.log")
                live.write_text("")
            reader.poll()
            current = session(run, reader)
            spot = brief(current._evaluate(rec))
            current.write()
            current.save_trace([], [])
            final = brief(gr.report(run)["phases"][0])
            key = ("reused_" if reused else "fresh_") + state
            results[key] = {
                "reader_ok": reader.ok, "reader_why": reader.why,
                "reader_source": reader.source(), "onsite": spot, "final": final,
                "equal": spot == final,
                "gateway_log_exists": (run / "logs/gateway.log").exists(),
                "unread_marker_exists": (run / "logs/gateway.log.unread").exists(),
            }

# Expected observations at the reviewed head, including the two counterexamples.
assert results["fresh_empty"]["onsite"]["status"] == "valid attempt"
assert results["fresh_wake_at_entry"]["onsite"]["status"] == "not proven"
for key, result in results.items():
    if key in ("reused_missing", "reused_rotated"):
        assert result["onsite"]["status"] == "not proven" and result["final"]["status"] == "valid attempt", result
        assert result["gateway_log_exists"] and result["unread_marker_exists"]
    else:
        assert result["equal"], (key, result)
report = {"head": HEAD, "review": REVIEW, "synthetic": True, "results": results}
(out / "probe.json").write_text(json.dumps(report, indent=2) + "\n")
for key, result in results.items():
    print(f"{key}: {result['onsite']['status']} -> {result['final']['status']}; equal={result['equal']}")
