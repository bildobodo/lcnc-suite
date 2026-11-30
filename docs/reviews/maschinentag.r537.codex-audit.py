"""R537 evidence audit. Reads saved reports/traces; no simulator contact.
Runs the supplied summary only with --out in a temporary directory.
Usage: python3 audit.py [isolated archive root] > audit.json
"""
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

CODE=Path(sys.argv[1]) if len(sys.argv)>1 else Path('/tmp/codex-r537-review')
F=Path('/home/cnc/claude-work/flood')
ROOT=F/'natives/runs/flood-20261130T042229-3336f7f9'
OLD=F/'natives/runs/flood-20261130T025726-28090a8d'
HEAD='3336f7f9a2cab903057dbc8a993d6763ff9a2a7f'
NAMES=['20261130T042229-3axis_xyz-flood','20261130T042411-3axis_xyz-small-cap',
       '20261130T042514-3axis_xyz-no-line','20261130T042616-3axis_xyz-witness',
       '20261130T042708-3axis_xyz-p5-mixed','20261130T044535-3axis_xyz-restart']

def load(p):return json.loads(p.read_text())
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def lines(p):return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]

out=[]
for n in NAMES:
 d=ROOT/n;r=load(d/'report.json');f=r['flood'];post=load(d/'restore-post.json')
 assert r['commit']==HEAD and not r.get('error') and not r.get('cleanup_error') and r['crashes']==[]
 assert post['outcome']=='complete' and post['isolation']==[] and not post['cleanup'] and post['owed']=='settled'
 trace=lines(d/'logs/trace.ndjson');crash=lines(d/'logs/crash.log') if (d/'logs/crash.log').exists() else []
 assert not [x for x in crash if x.get('level')=='error']
 groups=defaultdict(list)
 for x in trace:
  m=re.search(r'\b(FFLOOD|NRW) (\S+) ([\d.]+)(?:/(\d+))?',str(x.get('text','')))
  if x.get('tag')=='nml.error' and m:groups[m[1]+' '+m[2]].append((int(float(m[3])),x))
 counts={k:dict(n=len(v),first=[a for a,_ in v[:3]],last=[a for a,_ in v[-3:]],
        exact_1_to_M=[a for a,_ in v]==list(range(1,len(v)+1))) for k,v in groups.items()}
 rec=dict(run=n,commit=r['commit'],restore=post,trace_rows=len(trace),crash_records=crash,
          groups=counts,hashes={k:sha(d/k) for k in ('report.json','restore-post.json','logs/trace.ndjson')})
 if 'F2_cpipe_full' in f:
  for tag,count in [('F1',150),('F2',2000),('F3',20000),('F4',150)]:
   assert counts['FFLOOD '+tag]['n']==count and counts['FFLOOD '+tag]['exact_1_to_M']
  ov=f['F2_cpipe_full']['overlap'];lo,hi=ov['burst_window']
  inside=[x for x in ov['samples'] if lo <= x[0] <= hi]
  rises=sum(b[1]>a[1] for a,b in zip(inside,inside[1:]))
  assert [x[:2] for x in inside]==ov['inside'] and rises==ov['rises_inside']==23
  assert 150<inside[0][2]<inside[-1][2]<2150
  rec['F2_overlap']=dict(samples_inside=len(inside),rises=rises,first=inside[0],last=inside[-1],
                        interpretation='Source cd rises while reader h progresses inside F2 payload seq 151..2150.')
 if 'P5_mixed' in f:
  p=f['P5_mixed'];rid=p['run_id']
  tagged=lambda tag:[x for x in trace if x.get('tag')==tag and x.get('run')==rid]
  opened,result,error,ended=[tagged(t) for t in ('cal.run_opened','cal.result','cal.run_error','cal.run_ended')]
  assert all(len(x)==1 for x in (opened,result,error,ended))
  for t,count in [('P5S',1000),('P5A',300),('P5B',300)]:
   assert counts['FFLOOD '+t]['n']==count and counts['FFLOOD '+t]['exact_1_to_M']
  pre_error=[x for x in trace if x.get('tag')=='nml.error' and 'FFLOOD P5 pre-error' in str(x.get('text'))]
  assert len(pre_error)==1 and pre_error[0]['t_mono_ms']<opened[0]['t_mono_ms']
  assert groups['FFLOOD P5S'][-1][1]['t_mono_ms']<opened[0]['t_mono_ms']
  assert opened[0]['t_mono_ms']<result[0]['t_mono_ms']<error[0]['t_mono_ms']<ended[0]['t_mono_ms']
  assert error[0]['text'].strip()=='FFLOOD P5 run-error' and ended[0]['offered'] is False
  assert result[0]['value']==p['candidate']['value'] and p['candidate']['state']=='stale'
  assert p['interpreter_3032']==0.123
  bookings=[x for x in trace if x.get('tag')=='coord.booked' and x.get('effect')=='ALL'
    and x.get('op')=='error_message' and error[0]['t_mono_ms']<=x['t_mono_ms']<ended[0]['t_mono_ms']]
  assert bookings and not tagged('cal.run_messages_lost')
  rec['P5']=dict(run=rid,value=result[0]['value'],opened_ms=opened[0]['t_mono_ms'],
    result_ms=result[0]['t_mono_ms'],error_ms=error[0]['t_mono_ms'],ended_ms=ended[0]['t_mono_ms'],
    all_booking_ms=bookings[0]['t_mono_ms'],candidate=p['candidate']['state'],parameter_3032=p['interpreter_3032'],
    pre_after_send_limit='The helper compares trace-relative t_mono_ms with absolute monotonic seconds * 1000; this diagnostic is not used as proof.')
 if 'R_restart' in f:
  p=f['R_restart']
  assert len(p['reader_pids_before'])==1 and p['reader_pids_before']==p['reader_pids_between']==p['reader_pids_after']
  starts=[x for x in trace if x.get('tag')=='errsrc.stream_start']
  assert len(starts)==2 and starts[0]['epoch']==starts[1]['epoch'] and starts[0]['cut']==0 and starts[1]['cut']==20
  assert starts[0]['pid']!=starts[1]['pid'] and starts[0]['t_wall_ns']<starts[1]['t_wall_ns']
  readers=[x for x in trace if x.get('tag')=='errreader.started'];assert len(readers)==1
  after=[x for x in trace if x.get('pid')==starts[1]['pid']]
  losses=[x for x in after if x.get('tag')=='errsrc.loss']
  ready=[x for x in after if x.get('tag')=='errsrc.ready']
  assert ready
  before_ready=[x for x in losses if x['t_wall_ns']<ready[0]['t_wall_ns']]
  assert len(before_ready)==1 and 'before the connection unknown' in before_ready[0]['why']
  assert all(x['why']=='Message reader gone — stream closed' for x in losses if x not in before_ready)
  assert p['burst']['received']==150 and p['burst']['in_order'] and not p['burst']['notices']
  rec['restart']=dict(reader_pid=p['reader_pids_before'][0],gateway_pids=[x['pid'] for x in starts],
      epoch=starts[0]['epoch'],cut=20,unknown_losses=1,first_write=p['first_write'],launcher_1_rc=p['launcher_1_rc'], losses=losses)
 out.append(rec)

failed=ROOT/'20261130T042930-3axis_xyz-restart'
bad=load(failed/'report.json');assert bad.get('error') and load(failed/'restore-post.json')['outcome']=='complete'
summary_file=ROOT/'summary-with-restart-rerun.json'
summary=load(summary_file);counts=Counter(x['verdict'] for x in summary if x['verdict']!='RUN')
assert counts=={'PASS':59,'MEASURED':1,'REFERENCE':1}
with tempfile.TemporaryDirectory(prefix='r537-summary-') as td:
 td=Path(td);script=CODE/'harness/flood_summary.py'
 argv=[sys.executable,'-B',str(script),str(ROOT),'--out',str(td/'new.json')]
 for n in NAMES:argv += ['--run',n]
 run=subprocess.run(argv,text=True,capture_output=True,timeout=10)
 assert run.returncode==0
 new=load(td/'new.json');assert Counter(x['verdict'] for x in new if x['verdict']!='RUN')==counts
 old=subprocess.run([sys.executable,'-B',str(script),str(OLD),'flood','small-cap','no-line','witness',
                     '--out',str(td/'old.json')],text=True,capture_output=True,timeout=10)
 old_rows=load(td/'old.json');fails=[x['case'] for x in old_rows if x['verdict']=='FAIL']
 assert old.returncode==1 and len(fails)==3
 summary_result=dict(new_exit=run.returncode,new_counts=dict(counts),old_exit=old.returncode,old_failures=fails)

mutants={}
for group,expected in [('reader',29),('gateway',43)]:
 files=sorted(F.glob('mutants_'+group+'.3336f7f9*.log'))
 ids=set();logs=[]
 for p in files:
  s=p.read_text();ids.update(re.findall(r'^RED\s+([MCG]\d+)\b',s,re.M))
  logs.append(dict(path=str(p),sha256=sha(p),tail=s.splitlines()[-4:]))
 assert len(ids)==expected
 mutants[group]=dict(unique_red=len(ids),ids=sorted(ids),logs=logs)
gate=load(Path('/home/cnc/gate-tmp/flood-6.json'))
assert gate['head']==HEAD and gate['uncommitted']==0 and gate['verdict']=='PASS'
print(json.dumps(dict(head=HEAD,runs=out,summary=summary_result,
 preserved_failed_restart=dict(error=bad['error'],report_sha256=sha(failed/'report.json')),
 gate={k:gate[k] for k in ('head','verdict','uncommitted','pending')},mutants=mutants,
 source_sha256={n:sha(F/n) for n in ('flood_native.py','flood_summary.py','flood_locked.py','witness.py')},
 limits=['No native repetition or simulator connection.',
 'Focused audit: all six report heads, restore and crashes; F2, P5 and restart raw evidence; other native cases are not fully re-evaluated independently.',
 'The first failed restart is preserved and excluded by name from the six successful final runs.',
 'Mutation logs read, mutations not independently repeated.']),indent=2,ensure_ascii=False))
