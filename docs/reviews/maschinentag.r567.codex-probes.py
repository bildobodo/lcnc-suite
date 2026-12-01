#!/usr/bin/env python3
"""R567 offline counterprobes. No browser/socket/native service is started.
Run with the candidate venv (pytest needed):
  /home/cnc/lcnc-suite-checks/lcnc-gateway/.venv/bin/python3 \
    docs/reviews/maschinentag.r567.codex-probes.py --out /tmp/r567-replay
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

HEAD = "d80095680b9a4009ffa8d90d76fdb6dc6e462be4"
REVIEW = "b3bf3d40b1f3c2a63892dca7433a6081af8d63a0"
parser = argparse.ArgumentParser()
parser.add_argument("--repo", default="/home/cnc/lcnc-suite")
parser.add_argument("--deps", default="/home/cnc/lcnc-suite-checks")
parser.add_argument("--out", required=True)
args = parser.parse_args()
output = Path(args.out).resolve()
output.mkdir(parents=True, exist_ok=True)
tmp = tempfile.TemporaryDirectory(prefix="r567-sources-")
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
extract(HEAD, "lcnc-gateway/hal_watchdog.py", "hal_watchdog.py")
extract(HEAD, "docs/reviews/maschinentag.checks-natives.checks_native.py", "checks_native.py")
for f in ("maschinentag.r566.codex-probe.json", "maschinentag.r566.codex-action-probe.json", "maschinentag.r566.codex-camera-rows.json", "maschinentag.r566.codex-camera-result.json"):
    extract(REVIEW, "docs/reviews/" + f, "fixtures/" + f)
sys.path.insert(0, str(work))
# Pin checks_report despite the reviewed guided_report's absolute sys.path.
spec = importlib.util.spec_from_file_location("checks_report", work/"checks_report.py")
module = importlib.util.module_from_spec(spec)
sys.modules["checks_report"] = module
spec.loader.exec_module(module)
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

spec = importlib.util.spec_from_file_location("checks_native", work/"checks_native.py")
module = importlib.util.module_from_spec(spec)
sys.modules["checks_native"] = module
spec.loader.exec_module(module)
import ast, copy, json, sys, tempfile
from pathlib import Path
sys.path.insert(0,str(work))
import guided_clock as gc
import guided_report as gr
import checks_guided as cg
import test_guided as fx
import test_checks_guided as dx
cg.WT = work
out={}
# Reuse original real code for swallowed file-write errors, not a model of it.
source=(work/'hal_watchdog.py').read_text()
fn=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name=='_hb_recv_print')
code=compile(ast.Module(body=[fn],type_ignores=[]),'hal_watchdog.py','exec')
for fail in (False,True):
 with tempfile.TemporaryDirectory() as td:
  fpath=Path(td)/'hal_watchdog.log'
  fpath.write_text('[HB-RECV] +12ms watchdog ready, instrumentation active\n')
  class Writer:
   def write(self,line):
    if fail and 'gap 350ms' in line: raise OSError('induced lost diagnostic write')
    with fpath.open('a') as f: return f.write(line)
  ns={'_hb_recv_log':Writer()};exec(code,ns)
  clock=[-5000.0]; tail=cg.LogTail(fpath,lambda:clock[0])
  for t in range(-5000,26000,250):
   clock[0]=float(t)
   if t == -4000: ns['_hb_recv_print']('[HB-RISING] +2000ms True-to-True gap 210ms')
   if t == 10000: ns['_hb_recv_print']('[HB-RISING] +16000ms True-to-True gap 350ms')
   tail.poll()
  wd=fx.TestWatchdog()
  out['watchdog_'+('lost_gap_write' if fail else 'control')] = gr.watchdog_bound({'head':tail.head,'reads':tail.reads},wd.trace(),wd.REL,0,20000)
# Complete gesture, then program ends in bounded follow-up.
for stop in (10,31):
 with tempfile.TemporaryDirectory() as td:
  w,gw,op,s=dx.session(Path(td));orig=op.prompt
  def prompt(step,text):
   orig(step,text)
   if step.endswith('run-camera'): w.at(stop,lambda:gw.status.update(interp_state=1))
  op.prompt=prompt
  try: s.run(modes=('baseline',)); error=None
  except Exception as e: error={'type':type(e).__name__,'message':str(e)}
  out['run_ends_after_'+str(stop)]={'error':error,'camera_records':[r for r in s.steps if r.get('kind')=='run_camera'],'steps':dx.steps(s)}
# All source-time positives from R566 have been closed.
pr=fx.rows_of(fx.fresh(0,'A',-2000,22000),fx.fresh(1,'B',-2000,22000))
out['load_control']=gr.load_proof(pr,fx.CLOCKS,0,20000)['verdict']
out['clock_straddles_entry']=gr.load_proof(pr,fx.CLOCKS+[{'instance':'A','n':2,'p0':-10,'w':10100,'p1':100}],0,20000)['verdict']
for name,slots in [('short',1),('empty',0)]:
 inc=copy.deepcopy(pr)
 for r in inc: r['expect']['shards']=r['expect']['shards'][:slots]
 out['shards_'+name]=gr.load_proof(inc,fx.CLOCKS,0,20000)['verdict']
# Malformed observation and no release? Lower priority form checks.
a=fx.action(status={},status2=None)
out['empty_status']=gr.action_result(a,fx.TestActions.rows)


# The on-the-spot evaluation omits gateway.log; final report includes it.
from types import SimpleNamespace
case=fx.TestR566Run()
rows=case.trace()
trace=[r for rs in rows.values() for r in rs]
trace += [{'tag':'boot','proc':'gateway','pid':123,'t0_mono':0,'t_mono_ms':0},
          {'tag':'boot.start','pid':123,'t_mono_ms':0}]
with tempfile.TemporaryDirectory() as td:
 p=Path(td)
 gw=SimpleNamespace(error=None,safety_trip=None,frames_log=case.frames())
 s=cg.Session(gw,SimpleNamespace(records=trace),None,device_id='D',build='B',out=p)
 s.page='P'
 rec={'name':'check-run-camera','kind':'run_camera','mode':'check','page':'P','run_id':41,'g0':-1,'g1':21000}
 onsite=s._evaluate(rec)
 (p/'session.json').write_text(json.dumps({'steps':[rec]}))
 (p/'trace.ndjson').write_text('\n'.join(json.dumps(r) for r in trace))
 (p/'driver_status.json').write_text(json.dumps(case.frames()))
 (p/'logs').mkdir();(p/'logs/gateway.log').write_text('[HB-WAKE] +50ms drift=70ms\n')
 final=gr.report(p)['phases'][0]
 out['onsite_vs_final_HB_WAKE']={'onsite':onsite,'final_status':final['status'],'final_problems':final['problems'],'final_gateway_events':final['gateway_events']}



# R566 admission probe at the real helper, with fresh and tripped controls.
sys.path.insert(0,str(work/"scripts"))
from test_support.live_session import SimulatorClient
for trip in (False, True):
    client=SimulatorClient("dummy",auto_confirm=False)
    sent=[]
    def wire(command):
        sent.append(copy.deepcopy(command))
        if len(sent)==1:
            if trip: client.safety_trip={"id":1}
            client.replies.put({"cmd":"cycle_start","ok":False,"ask":{"ask_id":3,"offers":["unchecked"]}})
        else: client.replies.put({"cmd":"cycle_start","ok":True})
    client.send=wire
    with tempfile.TemporaryDirectory() as d:
        session=cg.Session(client,None,None,device_id="D",build="B",out=Path(d))
        try: session.admitted(lambda:client.start_program("cycle_start",consent_kind="unchecked")); error=None
        except Exception as e: error=type(e).__name__
    out["trip_admission" if trip else "start_control"]={"sent":sent,"error":error}
# R566 real split gesture data, unchanged.
marks=[r["fields"] for r in json.loads((work/"fixtures/maschinentag.r566.codex-camera-rows.json").read_text()) if r["fields"].get("mark")=="camera"]
out["camera_control"]=gr.camera_attempt(marks,(-1,21000))
out["camera_missing_part"]=gr.camera_attempt([r for r in marks if r["part"]!=1],(-1,21000))
import pytest
from contextlib import redirect_stdout, redirect_stderr
with (output/"existing-tests.txt").open("w") as f, redirect_stdout(f), redirect_stderr(f):
    rc=pytest.main(["-q","-p","no:cacheprovider",str(work/"test_guided.py"),str(work/"test_checks_guided.py")])
assert rc == 0, rc
subprocess.run(["node",str(Path(__file__).with_name("maschinentag.r567.codex-action-probe.cjs"))],check=True,
    env={**os.environ,"R567_SRC":str(work/"src"),"R567_OUT":str(output),"R567_ESBUILD":str(Path(args.deps)/"lcnc-webui/node_modules/esbuild")})
actions=json.loads((output/"action-probe.json").read_text())
a=actions["next_observation"][0]["fields"]
actions["next_observation_report"]=gr.action_result(a,fx.perf_rows(-12000,24000,theta=0,worker=0,leg_out=1,leg_back=1))
actions["chosen_observation_delay"]=a["status2"]["t"]-a["t_fire"]
assert actions["next_observation_report"]["measurement_valid"] is True
assert actions["next_observation_report"]["observation"] == "next"
assert actions["next_observation_report"]["ms"]["fire_to_status_adopted"] == 150
assert actions["chosen_observation_delay"] == 9750
assert not actions["before_release"] and actions["after_release"][0]["fields"]["t_up"] == 11500
assert actions["different_run"][0]["fields"]["outcome"] == "no_effect"
assert out["watchdog_control"]["status"] == "GAPS"
assert out["watchdog_lost_gap_write"]["status"] == "bound"
assert out["run_ends_after_10"]["camera_records"] and out["run_ends_after_10"]["error"] is None
assert not out["run_ends_after_31"]["camera_records"] and out["run_ends_after_31"]["error"]["type"] == "RunEnded"
assert out["onsite_vs_final_HB_WAKE"]["onsite"]["status"] == "valid attempt"
assert out["onsite_vs_final_HB_WAKE"]["final_status"] == "not proven"
assert out["load_control"] == "proven" and out["clock_straddles_entry"] == "OPEN"
assert out["shards_short"] == out["shards_empty"] == "NOT proven"
assert len(out["start_control"]["sent"]) == 2 and out["start_control"]["error"] is None
assert len(out["trip_admission"]["sent"]) == 1 and out["trip_admission"]["error"] == "NotAdmitted"
assert out["camera_control"]["activity_ms"] == 12000 and not out["camera_missing_part"]["ok"]
(output/"action-probe.json").write_text(json.dumps(actions,indent=2)+"\n")
(output/"probe.json").write_text(json.dumps(out,indent=2)+"\n")
print("R567: all recorded controls/counterexamples reproduced, existing 121 tests pass;",output)
