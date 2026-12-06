from pathlib import Path
import hashlib
import json
import shutil
import subprocess
import xml.etree.ElementTree as ET

root = Path('/home/cnc/lcnc-suite')
out = root / 'docs/reviews'
work = Path('/tmp/r592-review')
candidate = Path('/home/cnc/lcnc-suite-m6')
prefix = 'maschinentag.r592.codex-'
def git(*args):
    return subprocess.check_output(['git',*args],cwd=candidate)
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def put(name,obj):
    (out/(prefix+name)).write_text(json.dumps(obj,indent=2,ensure_ascii=False)+'\n')

head=git('rev-parse','1f71d47b').decode().strip()
base=git('rev-parse','848ceaf3').decode().strip()
assert not git('status','--porcelain')
hashes={}
for name in git('diff','--name-only',base,head).decode().splitlines():
    p=work/'tree'/name
    assert p.read_bytes()==git('show',f'{head}:{name}'),name
    hashes[name]=sha(p)

files={
    name: work/name for name in ['backend.txt','backend.xml','unit.json','unit.txt','build.txt',
        'browser.json','browser.txt','browser-setup-failed.json','browser-setup-failed.txt',
        'run-python.sh','run-browser.sh','run-browser-confirm.sh','package-evidence.py']
}
files.update({'backend-probe.py':work/'tree/lcnc-gateway/test_r592_review.py',
              'probe.spec.ts':work/'tree/lcnc-webui/e2e/r592-review.spec.ts',
              'probe.config.ts':work/'tree/lcnc-webui/r592.config.ts'})
for name,p in files.items(): shutil.copyfile(p,out/(prefix+name))

native_path=out/'maschinentag.r592.native-sl.json'
native=json.loads(native_path.read_text())
run=Path('/home/cnc/claude-work/live-tier/20261206T163858')
trace=run/'logs/trace.ndjson'
lines=[json.loads(l) for l in trace.read_text().splitlines()]
marks=[i for i,x in enumerate(lines) if str(x.get('native_mark','')).startswith('sl-creep.')]
assert len(marks)==2
events=lines[marks[0]:marks[1]+1]
writes=[x for x in events if x.get('tag')=='jog.cmd' and x.get('cmd')=='move_off']
ends=[x for x in events if x.get('tag')=='sl.move_off_end']
assert len(writes)==len(ends)==1
write,end=writes[0],ends[0]
assert write['vel']==2.0 and write['serial']==end['jog_serial']==90
assert end['result']=='stopped'
e=end['evidence']
assert e['kind']=='stop' and e['serial']==91
assert e['base']['r0']>e['t0']
assert e['proof']['clock_a']>=e['base']['clock_a']+1.5*e['period']
assert e['proof']['inpos'] and e['proof']['vel']==0
row=next(x for x in native['rows'] if x['case']=='sl-creep')
assert row['evidence']==e
assert native['commit']==head and native['restore']['outcome']=='complete'
put('native-readback.json',{
    'report':str(native_path),'report_sha256':sha(native_path),
    'source_trace':str(trace),'trace_sha256':sha(trace),
    'commit':native['commit'],'verdict':native['verdict'],
    'rows':[{k:r[k] for k in ['case','status','detail']} for r in native['rows']],
    'creep_row':row,'creep_window':events,
    'proof_matches_report':True,'restore':native['restore'],
    'servo_unload_note':native.get('servo_unload'),
    'scope':'Read existing native artifacts only; no independent live motion run.'})

backend=ET.parse(work/'backend.xml').getroot().find('testsuite').attrib
unit=json.loads((work/'unit.json').read_text())
browser=json.loads((work/'browser.json').read_text())
assert backend['tests']=='144' and backend['failures']==backend['errors']==backend['skipped']=='0'
assert unit['numTotalTests']==unit['numPassedTests']==13
assert browser['stats']['expected']==18 and not browser['stats']['unexpected'] and not browser['stats']['flaky']
gate_path=out/'maschinentag.r592.m6-round-gate.json'
gate=json.loads(gate_path.read_text())
assert gate['head']==head and gate['base']==base and gate['uncommitted']==0 and gate['verdict']=='PASS'
put('audit.json',{
    'request':'R592','date':'2026-12-06','verdict':'agreement','base':base,'head':head,
    'document_head_at_request':'bf56a7e3',
    'setup':'git archive candidate into /tmp/r592-review/tree; candidate dependencies; pytest -p conftest -p no:cacheprovider; fake controller only',
    'backend':backend,'independent_backend_cases':31,
    'backend_coverage':'Actual handlers and recording write thread: held/step, both signs, mm/inch, slower requested speed; missing/zero/negative/nonfinite/bool units refuse before every write; XYA mapping with degrees/radians or unread angular units; ordinary jog remains 50.',
    'unit':{k:unit[k] for k in ['numTotalTests','numPassedTests','numFailedTests','success']},
    'browser':browser['stats'],'independent_browser_cases':6,
    'browser_coverage':'Seven soft-limit cases, five before-homing joint-jog cases, six independent amber checks for both directions of X/Y/Z including state clearance.',
    'initial_browser_setup_failure':'All 18 cases failed in the fixture before their test body: my isolated copy lacked test-results for mock-events.jsonl after outputDir was moved. Both failed report and log retained; created directory, reran same tests against unchanged source/build, 18/18 pass.',
    'submitted_gate':{k:gate[k] for k in ['kind','base','head','uncommitted','verdict']},
    'gate_sha256':sha(gate_path),
    'gate_checks':[{k:c[k] for k in ['name','status','exit','passed','failed','listed'] if k in c} for c in gate['checks']],
    'units_reference':'https://www.linuxcnc.org/docs/2.9/html/config/python-interface.html',
    'units_reference_meaning':'linear_units is machine units per mm; angular_units is machine units per degree; multiplied by 2 for the fixed physical speed.',
    'native':'Existing 15/15 report at exact candidate and sl-creep trace read; 2.0 velocity, serial 90 -> stop 91, 0.650 mm moved, matching HAL proof, restore complete; unloadrt sampler error retained in readback note.',
    'heavy_lock_owners':['codex-r592-python','codex-r592-browser','codex-r592-browser-confirm'],
    'all_own_runs_ended':True,'candidate_clean':True,
    'changed_source_sha256_all_match_candidate':hashes,
    'limits':['Full merge gate still required at the agreed head','No independent native run or machine/service actions','The operator machine check remains owed; live checks before main remain per docs/testing.md']})
manifest={p.name:sha(p) for p in sorted(out.glob(prefix+'*')) if not p.name.endswith('manifest.json')}
put('manifest.json',manifest)
print(f'Packaged {len(manifest)} evidence files for R592')
