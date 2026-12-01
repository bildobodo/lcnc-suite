#!/usr/bin/env python3
"""R566 offline counterprobes. No browser/socket/native service is started.
Run with the candidate venv (pytest needed):
  /home/cnc/lcnc-suite-checks/lcnc-gateway/.venv/bin/python3 \
    docs/reviews/maschinentag.r566.codex-probes.py --out /tmp/r566-replay
The tested Python and TS sources are extracted from the fixed commit. Only
status/telemetry sinks are stubbed for TS; the real SimulatorClient uses a
fake send/reply queue. Data are synthetic, not live measurements.
"""
import argparse
import importlib.util
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HEAD = "482156f49fc8807b5d1a9f40e8232d9088636278"
REVIEW = "4606721920b18f0868f41ee17be13ef5e5219548"
parser = argparse.ArgumentParser()
parser.add_argument("--repo", default="/home/cnc/lcnc-suite")
parser.add_argument("--deps", default="/home/cnc/lcnc-suite-checks")
parser.add_argument("--out", required=True)
args = parser.parse_args()
output = Path(args.out).resolve()
output.mkdir(parents=True, exist_ok=True)
tmp = tempfile.TemporaryDirectory(prefix="r566-sources-")
work = Path(tmp.name)
def extract(commit, source, dest):
    target = work / dest
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(subprocess.check_output(["git", "-C", args.repo, "show", f"{commit}:{source}"]))
for f in ("guided_clock.py", "guided_report.py", "checks_guided.py", "test_guided.py", "test_checks_guided.py"):
    extract(HEAD, "docs/reviews/maschinentag.checks-guided." + f, f)
extract(HEAD, "docs/reviews/maschinentag.checks-natives.checks_report.py", "checks_report.py")
extract(HEAD, "scripts/test_support/live_session.py", "scripts/test_support/live_session.py")
for f in ("actionTelemetry.ts", "guidedMarks.ts", "lcnc.ts"):
    extract(HEAD, "lcnc-webui/src/" + f, "src/" + f)
for f in ("maschinentag.r563.codex-progress-countermodel.json", "maschinentag.r564.codex-probes.json", "maschinentag.r565.codex-probes.json", "maschinentag.r564.codex-probes.py", "maschinentag.r565.codex-probes.py"):
    extract(REVIEW, "docs/reviews/" + f, "fixtures/" + f)
sys.path.insert(0, str(work))
# Pin checks_report despite the reviewed guided_report's absolute sys.path.
spec = importlib.util.spec_from_file_location("checks_report", work/"checks_report.py")
module = importlib.util.module_from_spec(spec)
sys.modules["checks_report"] = module
spec.loader.exec_module(module)
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
import copy
import json
import sys
import tempfile
from pathlib import Path

import guided_clock as gc
import guided_report as gr
import checks_guided as cg
import test_guided as fx
import test_checks_guided as dx

out = {}
pr = fx.rows_of(fx.fresh(0, 'A', -2000, 22000), fx.fresh(1, 'B', -2000, 22000))
clocks = fx.CLOCKS
out['load_control'] = gr.load_proof(pr, clocks, 0, 20000)['verdict']
cross = clocks + [{'instance':'A', 'n':2, 'p0':-10, 'w':10100, 'p1':100}]
out['clock_straddles_entry'] = gr.load_proof(pr, cross, 0, 20000)['verdict']
out['same_contradiction_started_after_entry'] = gr.load_proof(pr, clocks + [{**cross[-1], 'p0':10}], 0, 20000)['verdict']
incomplete = copy.deepcopy(pr)
for r in incomplete:
    r['expect']['shards'] = r['expect']['shards'][:1]
    r['w'] = [s for s in r['w'] if s['shard'] == 0]
out['k2_but_only_one_shard'] = gr.load_proof(incomplete, clocks, 0, 20000)
for r in incomplete:
    r['expect']['shards'] = []
out['k2_but_empty_expected_list'] = gr.load_proof(incomplete, clocks, 0, 20000)['verdict']

marks = [fx.gesture(0, 20000, list(range(0, 20001, 50)))]
# A missing intermediate gesture part carries the only long activity gap.
# The final cumulative fields still say that gap existed.
marks[0].update(part=2, first_change=0, last_change=20000, changes=322,
                max_change_gap_ms=4000, breaks=[])
out['missing_gesture_part'] = gr.camera_attempt(marks, (-1,21000))

with tempfile.TemporaryDirectory() as d:
    t=[-5000.0]
    tail=cg.LogTail(Path(d)/'never-created.log', lambda:t[0])
    for n in range(-5000,26001,1000):
        t[0]=float(n); tail.poll()
    wd=fx.TestWatchdog()
    out['missing_watchdog_file'] = gr.watchdog_bound(tail.lines, wd.trace(), wd.REL, 0,20000)

run_pr=copy.deepcopy(pr)
for r in run_pr:
    r.update(tag='browser.collision.progress',page='P',req_kind='idle',run_gen=None)
trace=fx.perf_rows(-12000,24000)+[fx.gesture(0,20000,list(range(0,20001,50)))]+run_pr
trace += [{**c,'tag':'browser.collision.clock','page':'P'} for c in clocks]
phase=gr.evaluate_phase(gr.page_rows(trace,'P'),{'name':'run-camera','kind':'run_camera','mode':'check','span_page':(-1,21000)},[])
out['run_camera_with_only_idle_check']={k:phase[k] for k in ['status','problems','load']}

# Real SimulatorClient's two-send start with a trip arriving in the ask.
sys.path.insert(0,str(work/'scripts'))
from test_support.live_session import SimulatorClient
client=SimulatorClient('dummy',auto_confirm=False)
sent=[]
def wire(command):
    sent.append(copy.deepcopy(command))
    if len(sent)==1:
        client.safety_trip={'id':1}
        client.replies.put({'cmd':'cycle_start','ok':False,'ask':{'ask_id':3,'offers':['unchecked']}})
    else:
        client.replies.put({'cmd':'cycle_start','ok':True})
client.send=wire
with tempfile.TemporaryDirectory() as d:
    sess=cg.Session(client,None,None,device_id='D',build='B',out=Path(d))
    sess.admitted(lambda:client.start_program('cycle_start',consent_kind='unchecked'))
out['trip_between_ask_and_consent']={'trip':client.safety_trip,'sent':sent}

out['action_missing_effect_stamp'] = gr.action_result(fx.action(t_status=None),fx.TestActions.rows)

# Existing evaluator/driver tests, with the pinned module already imported.
import pytest
from contextlib import redirect_stdout, redirect_stderr
with (output/"existing-tests.txt").open("w") as f, redirect_stdout(f), redirect_stderr(f):
    rc = pytest.main(["-q", "-p", "no:cacheprovider", str(work/"test_guided.py"), str(work/"test_checks_guided.py")])
assert rc == 0, rc

env = {**os.environ, "R566_SRC": str(work/"src"), "R566_OUT": str(output),
       "R566_ESBUILD": str(Path(args.deps)/"lcnc-webui/node_modules/esbuild")}
subprocess.run(["node", str(Path(__file__).with_name("maschinentag.r566.codex-action-probe.cjs"))], env=env, check=True)
actions = json.loads((output/"action-probe.json").read_text())
perf = fx.perf_rows(-12000, 24000, theta=0, worker=0, leg_out=1, leg_back=1)
for case in ("different_run_supplies_effect", "effect_published_before_fire"):
    for row in actions[case]:
        row["report"] = gr.action_result(row["fields"], perf)
        assert row["report"]["operator_result"] is True
assert len(actions["reply_and_effect_before_release"]) == 1
assert actions["reply_and_effect_before_release"][0]["fields"]["t_up"] is None
assert actions["keyboard_after_cancelled_disabled_press"][0]["fields"]["via"] == "pointer"
marks = [r["fields"] for r in json.loads((output/"camera-rows.json").read_text()) if r["fields"].get("mark") == "camera"]
camera = {"control":gr.camera_attempt(marks,(-1,21000)),
          "lost_first_part":gr.camera_attempt([m for m in marks if m["part"] != 1],(-1,21000))}
assert camera["control"]["activity_ms"] == 12000 and not camera["control"]["enough_activity"]
assert camera["lost_first_part"]["activity_ms"] == 20000 and camera["lost_first_part"]["enough_activity"]
assert out["load_control"] == out["clock_straddles_entry"] == "proven"
assert out["same_contradiction_started_after_entry"] == "OPEN"
assert out["k2_but_only_one_shard"]["verdict"] == out["k2_but_empty_expected_list"] == "proven"
assert out["missing_watchdog_file"]["status"] == "bound"
assert out["run_camera_with_only_idle_check"]["status"] == "valid attempt"
assert len(out["trip_between_ask_and_consent"]["sent"]) == 2
assert out["action_missing_effect_stamp"]["operator_result"] is True
for name, value in (("probe.json",out),("action-probe.json",actions),("camera-result.json",camera)):
    (output/name).write_text(json.dumps(value,indent=2)+"\n")
print("R566: reproduced every recorded counterexample; existing 77 tests pass. Results:",output)
