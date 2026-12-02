#!/usr/bin/env python3
"""R569: R568 round trip repeated after the storage correction through the real gateway-log reader and report.

Run with pytest available, e.g. the candidate's lcnc-gateway/.venv/bin/python3:
  python3 docs/reviews/maschinentag.r569.codex-probes.py --out /tmp/r569-replay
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

HEAD = "f7e6e812d09c459b99f8239e2511c39658b9da98"
REVIEW = "4b5fab63147745292acd635a5033880b0c749132"
p = argparse.ArgumentParser()
p.add_argument("--repo", default="/home/cnc/lcnc-suite")
p.add_argument("--out", required=True)
a = p.parse_args()
out = Path(a.out).resolve()
out.mkdir(parents=True, exist_ok=True)
sys.dont_write_bytecode = True
sources = tempfile.TemporaryDirectory(prefix="r569-source-")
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
        with tempfile.TemporaryDirectory(prefix="r569-case-") as td:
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

# Same R568 cases, now every round trip must agree.
assert results["fresh_empty"]["onsite"]["status"] == "valid attempt"
assert results["fresh_wake_at_entry"]["onsite"]["status"] == "not proven"
for key, result in results.items():
    assert result["equal"], (key, result)
    if key.endswith(("missing", "rotated")):
        assert result["onsite"]["status"] == "not proven", result
        assert not result["gateway_log_exists"] and result["unread_marker_exists"]

additional = {}
for next_state in ("empty", "wake_at_entry"):
    with tempfile.TemporaryDirectory(prefix="r569-reverse-") as td:
        root = Path(td)
        live, run = root / "live.log", root / "out"
        old = session(run, cg.GatewayLogTail(live))
        old.write()
        old.save_trace([], [])
        assert gr.report(run)["phases"][0]["status"] == "not proven"
        live.write_text("")
        reader = cg.GatewayLogTail(live)
        if next_state == "wake_at_entry":
            live.write_text("[HB-WAKE] +50ms drift=70ms\n")
        reader.poll()
        current = session(run, reader)
        spot = brief(current._evaluate(rec))
        current.write()
        current.save_trace([], [])
        final = brief(gr.report(run)["phases"][0])
        assert spot == final
        assert final["status"] == ("valid attempt" if next_state == "empty" else "not proven")
        assert not (run / "logs/gateway.log.unread").exists()
        additional["unknown_then_" + next_state] = {"onsite": spot, "final": final, "old_marker_removed": True}
        # A conflicting explicit failure marker must dominate even a readable log.
        (run / "logs/gateway.log.unread").write_text("read failure\n")
        conflict = brief(gr.report(run)["phases"][0])
        assert conflict["status"] == "not proven" and any("unknown" in x for x in conflict["problems"])
        additional["conflicting_marker_" + next_state] = conflict

with tempfile.TemporaryDirectory(prefix="r569-claim-") as td:
    root = Path(td)
    run = cg.claim_out(root / "nested/new")
    assert run.is_dir()
    paths = {"existing_empty": run, "existing_used": root / "used", "file": root / "file", "symlink": root / "link"}
    paths["existing_used"].mkdir()
    (paths["existing_used"] / "evidence").write_text("keep this")
    paths["file"].write_text("keep this too")
    paths["symlink"].symlink_to(paths["existing_used"], target_is_directory=True)
    for key, path in paths.items():
        try:
            cg.claim_out(path)
        except cg.Refused as e:
            additional["claim_" + key] = {"refused": True, "reason": str(e).replace(td, "<temporary>")}
        else:
            raise AssertionError((key, "existing output accepted"))
    assert (paths["existing_used"] / "evidence").read_text() == "keep this"
    assert paths["file"].read_text() == "keep this too"

report = {"head": HEAD, "review": REVIEW, "synthetic": True, "results": results, "additional": additional}
(out / "probe.json").write_text(json.dumps(report, indent=2) + "\n")
for key, result in results.items():
    print(f"{key}: {result['onsite']['status']} -> {result['final']['status']}; equal={result['equal']}")
print("Reverse ordering, conflicting markers, exclusive folder claims: PASS")
