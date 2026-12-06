import base64
import hashlib
import json
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

root = Path('/home/cnc/lcnc-suite')
src = Path('/tmp/r587-review')
dst = root / 'docs/reviews'
prefix = 'maschinentag.r587.codex-'
def git(*args):
    return subprocess.check_output(['git', *args], cwd=root)
def sha(data):
    return hashlib.sha256(data).hexdigest()
def save(name, value):
    (dst / (prefix + name)).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
files = ['prior-probe.py','prior-probe.json','lifecycle-probe.py','lifecycle-probe.json',
         'pipeline-pipe-probe.py','pipeline-pipe-probe.json','retry-state.py','retry-state-raw.txt',
         'finish-probe.py','finish-probe.json','run-python.sh','run-browser.sh',
         'backend.xml','backend.txt','unit.json','unit.txt','build.txt',
         'browser-initial.json','browser-initial.txt','browser.json','browser.txt','probe-initial.spec.ts',
         'package-evidence.py']
for name in files:
    shutil.copyfile(src / name, dst / (prefix + name))
for name, target in {
    'tree/lcnc-webui/e2e/r587-review.spec.ts':'probe.spec.ts',
    'tree/lcnc-webui/src/r587-review.test.ts':'probe.test.ts',
    'tree/lcnc-webui/r587.config.ts':'probe.config.ts',
}.items():
    shutil.copyfile(src / name, dst / (prefix + target))
raw=(src/'retry-state-raw.txt').read_text()
retry,_=json.JSONDecoder().raw_decode(raw[raw.index('{'):])
save('retry-state.json',retry)
states=[]
for name in ['browser-initial.json','browser.json']:
    report=json.loads((src/name).read_text())
    def walk(s):
        for spec in s.get('specs',[]):
            for test in spec['tests']:
                for result in test['results']:
                    for att in result.get('attachments',[]):
                        if att.get('contentType')=='application/json' and att.get('body'):
                            states.append({'report':name,'test':spec['title'],'attachment':att['name'],
                                           'state':json.loads(base64.b64decode(att['body']))})
        for child in s.get('suites',[]): walk(child)
    for suite in report['suites']: walk(suite)
save('browser-states.json',states)
paths=git('diff','--name-only','dab85856..06a653b3').decode().splitlines()
hashes={}
for path in paths:
    data=(src/'tree'/path).read_bytes()
    assert data==git('show','06a653b3:'+path),path
    hashes[path]=sha(data)
unit=json.loads((src/'unit.json').read_text())
backend=ET.parse(src/'backend.xml').getroot()
gate=json.loads((dst/'maschinentag.r587.m1-round-gate.json').read_text())
audit={
    'request':'R587','date':'2026-12-06','verdict':'findings',
    'base':git('rev-parse','dab85856').decode().strip(),
    'head':git('rev-parse','06a653b3').decode().strip(),
    'document_head_at_request':'47337021f476f4721e2bf95059c4d755c70b6474',
    'candidate_worktree':'/home/cnc/lcnc-suite-m1','isolated_tree':str(src/'tree'),
    'setup':'git archive 06a653b3; node_modules symlink to candidate; candidate Python venv; fake_linuxcnc in own Python probes; pytest -p conftest; no product modifications',
    'backend':{k:sum(int(s.attrib.get(k,0)) for s in backend.iter('testsuite')) for k in ['tests','failures','errors','skipped']},
    'unit':{k:unit[k] for k in ['numTotalTests','numPassedTests','numFailedTests','success']},
    'browser_initial':json.loads((src/'browser-initial.json').read_text())['stats'],
    'browser_final':json.loads((src/'browser.json').read_text())['stats'],
    'browser_note':'Initial run: four candidate cases and both R586 counterexamples pass; one new case fails on four assertions. Final focused run adds complete preview_origin of server publication 587 and fails on the same four assertions. Both reports and both source revisions retained; no setup errors/retries. HTTP 503 is deliberately injected after the held request has been observed.',
    'repeat_command':'node node_modules/@playwright/test/cli.js test --config r587.config.ts --grep "new server publication"',
    'old_probe_adaptations':['Paths/head updated to R587; original witness and pipe-error injections unchanged',
                            'Browser failure includes new preview_invalid {program_id,version:586}; it persists across retry via mock envelope',
                            'Backend reparse probe records preview_invalid before and after the actual handler',
                            'Held-pipe probe accepts the new kill_first argument and expects WorkerTransportError; join bound only shortened to 0.05 s'],
    'finish_probe':json.loads((src/'finish-probe.json').read_text()),
    'gate_read':{'file':'maschinentag.r587.m1-round-gate.json','head':gate['head'],'uncommitted':gate['uncommitted'],'verdict':gate['verdict'],
                 'sha256':sha((dst/'maschinentag.r587.m1-round-gate.json').read_bytes())},
    'heavy_lock':{'path':'/home/cnc/claude-work/live-tier/heavy.lock','owners':['codex-r587-python','codex-r587-browser','codex-r587-finish','codex-r587-publication-origin'],'all_runs_ended':True},
    'limits':['No machine command, service change, merge or full gate rerun',
              'No new native TCP/Plane or N100 measurement; unchanged R586 computation code',
              'Counterexample proves local path/simulation state, not machine-side Cycle Start authorization'],
    'changed_source_sha256_all_match_candidate':hashes,
}
save('audit.json',audit)
manifest={p.name:sha(p.read_bytes()) for p in sorted(dst.glob(prefix+'*')) if p.name!=prefix+'manifest.json'}
save('manifest.json',manifest)
print(json.dumps({'artifacts':len(manifest),'backend':audit['backend'],'unit':audit['unit'],'head':audit['head']},indent=2))
