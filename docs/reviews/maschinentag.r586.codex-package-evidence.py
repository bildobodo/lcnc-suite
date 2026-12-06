import base64
import hashlib
import json
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

repo = Path('/home/cnc/lcnc-suite')
src = Path('/tmp/r586-review')
dst = repo / 'docs/reviews'
prefix = 'maschinentag.r586.codex-'
def git(*args):
    return subprocess.check_output(['git', *args], cwd=repo)
def sha(data):
    return hashlib.sha256(data).hexdigest()
def save(name, data):
    (dst / (prefix + name)).write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n')

names = ['prior-probe.py', 'prior-probe.json', 'lifecycle-probe.py', 'lifecycle-probe.json',
         'held-pipe-probe.py', 'held-pipe-probe.json', 'pipeline-pipe-probe.py', 'pipeline-pipe-probe.json',
         'retry-state.py', 'backend.xml', 'backend.txt', 'unit.json', 'unit.txt',
         'build.txt', 'browser.json', 'browser.txt', 'run-python.sh', 'run-browser.sh', 'run-native.sh',
         'world-parent.py', 'world-child.py', 'world-result.json', 'world-case.json', 'package-evidence.py']
for name in names:
    shutil.copyfile(src / name, dst / (prefix + name))
extra = {
    'retry-state.json': 'retry-state-raw.txt',
    'world-progress.jsonl.incomplete': 'world-progress-part1.jsonl',
    'world-progress.jsonl': 'world-progress-part2.jsonl',
    'world-progress-all.jsonl': 'world-progress.jsonl',
    'world.txt.incomplete': 'world.txt',
    'tree/lcnc-webui/e2e/r586-review.spec.ts': 'probe.spec.ts',
    'tree/lcnc-webui/src/r586-review.test.ts': 'probe.test.ts',
    'tree/lcnc-webui/r586.config.ts': 'probe.config.ts',
}
for name, target in extra.items():
    shutil.copyfile(src / name, dst / (prefix + target))
raw = (src / 'retry-state.json').read_text()
retry, _ = json.JSONDecoder().raw_decode(raw[raw.index('{'):])
save('retry-state.json', retry)

report = json.loads((src / 'browser.json').read_text())
states, local_artifacts = [], []
def walk(suite):
    for spec in suite.get('specs', []):
        for test in spec['tests']:
            for result in test['results']:
                for att in result.get('attachments', []):
                    if att.get('contentType') == 'application/json' and att.get('body'):
                        states.append({'test': spec['title'], 'name': att['name'],
                                       'data': json.loads(base64.b64decode(att['body']))})
                    if att.get('path'):
                        p = Path(att['path'])
                        local_artifacts.append({'path': str(p), 'bytes': p.stat().st_size, 'sha256': sha(p.read_bytes())})
    for child in suite.get('suites', []):
        walk(child)
for suite in report['suites']:
    walk(suite)
save('browser-states.json', states)

paths = git('diff', '--name-only', 'd0a71a85..dab85856').decode().splitlines()
source_hashes = {}
for path in paths:
    expected = git('show', 'dab85856:' + path)
    actual = (src / 'tree' / path).read_bytes()
    assert expected == actual, path
    source_hashes[path] = sha(actual)
root = ET.parse(src / 'backend.xml').getroot()
suites = list(root.iter('testsuite'))
backend = {k: sum(int(s.attrib.get(k, 0)) for s in suites) for k in ('tests', 'failures', 'errors', 'skipped')}
unit = json.loads((src / 'unit.json').read_text())
progress = [json.loads(line) for line in (src / 'world-progress-all.jsonl').read_text().splitlines()]
assert all(row['samples'] == (i+1)*100000 for i, row in enumerate(progress))
audit = {
    'request': 'R586', 'date': '2026-12-06',
    'base': git('rev-parse', 'd0a71a85').decode().strip(),
    'head': git('rev-parse', 'dab85856').decode().strip(),
    'request_document_head': '370db1f24843e617df25b615d869482f5ac5eeb2',
    'candidate_worktree': '/home/cnc/lcnc-suite-m1', 'isolated_copy': str(src / 'tree'),
    'setup': 'git archive dab85856 extracted under /tmp; node_modules symlink to candidate; candidate Python venv; fake LinuxCNC in Python probes; pytest -p conftest; no product edits',
    'backend': backend,
    'unit': {k: unit[k] for k in ('numTotalTests', 'numPassedTests', 'numFailedTests', 'success')},
    'browser': report['stats'],
    'browser_meaning': 'Three existing specs pass; two independent counterexamples fail on four behavioral assertions; no setup failure or retry.',
    'pipe_failure': json.loads((src / 'pipeline-pipe-probe.json').read_text()),
    'native': json.loads((src / 'world-result.json').read_text()),
    'native_observer': {'rows': len(progress), 'first': progress[0], 'last': progress[-1], 'continuous_sample_sequence': True,
                        'additional_progress_injection': False},
    'native_harness_note': 'One native run. Its processes were invisible in the sandbox ps view; the append-only observer log was renamed while it was still running. A proposed repeat was refused by the shared lock; no second native worker started. Both original log parts and their checked concatenation are retained. The original run then finished rc 0.',
    'retry_state_note': 'retry-state-raw.txt preserves startup/GC text; retry-state.json extracts only the JSON object. The real reparse handler is called on a synthetic BulkPipeline, with no machine commands.',
    'held_pipe_note': 'Only _reap join bound changed from 10 s to 0.05 s in the probe; the real descendant self-ends after 1.5 s. Both leftover readers were joined by the probe after observation.',
    'heavy_lock': {'path': '/home/cnc/claude-work/live-tier/heavy.lock',
                   'native_owner': 'codex-r586-native', 'final_probe_owner': 'codex-r586-pipe-consumer',
                   'all_started_runs_ended': True, 'repeat_refused_while_original_owned_lock': True},
    'scope_limits': ['No machine commands or running-service changes', 'No full round/merge gate rerun',
                     'No Plane-mode acceptance measurement', 'No N100 memory or 21 MB measurement',
                     'No claim or test of machine-side Cycle Start authorization bypass'],
    'local_browser_artifacts': local_artifacts,
    'changed_source_sha256_all_match_candidate': source_hashes,
}
save('audit.json', audit)
manifest = {p.name: sha(p.read_bytes()) for p in sorted(dst.glob(prefix + '*')) if p.name != prefix + 'manifest.json'}
save('manifest.json', manifest)
print(json.dumps({'artifacts': len(manifest), 'backend': backend, 'unit': audit['unit'], 'native': audit['native']}, indent=2))
