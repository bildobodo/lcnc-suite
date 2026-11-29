#!/usr/bin/env python3
"""Read-only R535 audit: saved traces, test sources and failed gate reports.

No product imports, browser/server starts or simulator connections.
"""
import hashlib
import json
import re
import subprocess
from pathlib import Path

REPO = Path('/home/cnc/lcnc-suite')
ABORT = Path('/home/cnc/claude-work/abort')
BASE = '2dfa48dbb04b2b57e48b33ce7a508a9c37d7f1e0'
HEAD = '90a3f293eb7296e9c9045ad7e180bbf519d4b535'
files = []


def git(*args):
    return subprocess.check_output(['git', '-C', str(REPO), *args])


def contents(p):
    files.append(p)
    return p.read_bytes()


def read_json(p):
    return json.loads(contents(p))


def clean_log(p):
    return re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', contents(p).decode())


changed = git('diff', '--name-only', BASE, HEAD).decode().splitlines()
assert changed == ['docs/testing.md', 'lcnc-webui/e2e/banner-abort.spec.ts',
                   'lcnc-webui/scripts/bannerAbortZoom.mjs']
spec = git('show', f'{HEAD}:lcnc-webui/e2e/banner-abort.spec.ts')
assert spec == contents(ABORT / 'mt65-spec-fixed.ts')
assert git('show', f'{BASE}:lcnc-webui/e2e/banner-abort.spec.ts') == contents(ABORT / 'mt65-spec-orig.ts')
zoom = git('show', f'{HEAD}:lcnc-webui/scripts/bannerAbortZoom.mjs')
assert zoom == contents(Path('/tmp/codex-r533-review/bannerAbortZoom-read.mjs'))
segment = spec.decode().split('// A reconnect to ANOTHER configuration under a held press.')[1].split('\n});')[0]
ordered = [
    'await page.mouse.down();',
    'expect(await initsNamed(page, "another_machine_configuration")',
    'await ctl({ op: "setViewerInit", data: named("another_machine_configuration") });',
    'await ctl({ op: "refuseWs", on: false });',
    'await expect.poll(() => initsNamed(page, "another_machine_configuration")',
    'await expect(pill).toHaveText("3axis_xyz");',
    'await page.mouse.up();',
    'await expect(pill).toHaveText("another_machine_configuration");',
]
positions = [segment.index(s) for s in ordered]
assert positions == sorted(positions)

probes = []
for p in sorted((ABORT / 'mt65-probe').glob('*.json')):
    record = read_json(p)
    events = record['probe']
    down = [e for e in events if e['e'] == 'pointerdown'][-1]
    assert down['trusted'] and down['buttons'] == 1
    after = [e for e in events if e['t'] > down['t']]
    assert not any(e['e'] in ('pointerup', 'pointercancel', 'blur', 'visibilitychange')
                   or (e['e'] == 'pointermove' and e['buttons'] == 0) for e in after)
    dom_before = [e for e in events if e['e'] == 'dom' and e['t'] < down['t']]
    new_name = [e for e in events if e['e'] == 'dom' and e['pill'] == 'another_machine_configuration']
    failed = p.name.startswith('FAIL-')
    if failed:
        assert record['words'] == 'another_machine_configuration'
        assert new_name and new_name[0]['t'] < down['t']
        assert dom_before[-1]['pill'] == 'another_machine_configuration'
    else:
        assert record['words'] == '3axis_xyz'
        assert not new_name
        assert dom_before[-1]['pill'] == '3axis_xyz'
    probes.append({'file': p.name, 'outcome': 'FAIL' if failed else 'pass',
                   'pointerdown_ms': down['t'],
                   'new_name_precedes_press_ms': down['t'] - new_name[0]['t'] if failed else None,
                   'press_end_event_after_pointerdown': False})
assert len(probes) == 30 and sum(p['outcome'] == 'FAIL' for p in probes) == 5
proof = ABORT / 'mt65proof-20261129T225122'
logs = {k: clean_log(proof / (k + '.log')) for k in ('forced', 'fixed30', 'mutant')}
assert re.search(r'\n\s+3 failed\s*\n', logs['forced'])
assert logs['forced'].count('Received: "another_machine_configuration"') == 3
assert re.search(r'\n\s+30 passed\b', logs['fixed30'])
assert not re.search(r'\n\s+\d+ (failed|flaky)\b', logs['fixed30'])
assert re.search(r'\n\s+1 failed\s*\n', logs['mutant'])
assert 'Error: the name moved the held Abort' in logs['mutant']
assert 'spec.ts:281:49' in logs['mutant']  # width sweep, not an isolated reconnect mutation

gates = []
for name, failed_check in [('mg-integ', 'install-probe'), ('mg-integ2', 'browser-full')]:
    report = read_json(Path('/home/cnc/gate-tmp') / (name + '.json'))
    assert report['head'] == BASE and report['kind'] == 'merge'
    assert report['verdict'] == 'FAIL' and report['uncommitted'] == 0
    assert [c['name'] for c in report['checks'] if c['status'] != 'PASS'] == [failed_check]
    gates.append({'name': name, 'head': report['head'], 'verdict': report['verdict'],
                  'checks': [{k: c[k] for k in ('name', 'status', 'passed', 'failed', 'flaky', 'seconds') if k in c} for c in report['checks']]})
gate_log = clean_log(Path('/home/cnc/gate-tmp/mg-integ2.logs/browser-full.log'))
assert 'banner-abort.spec.ts:320:22' in gate_log
assert 'Received: "another_machine_configuration"' in gate_log
assert 'Expected: "3axis_xyz"' in gate_log

for p in [ABORT / 'mt65-spec-forced.ts', ABORT / 'mt65-proof.sh', ABORT / 'mt65-repro.sh',
          ABORT / 'chain-mt65.sh', ABORT / 'chain-mt65-proof.sh',
          ABORT / 'mt65-20261129T222543/summary', proof / 'summary']:
    contents(p)

print(json.dumps({
    'review': 'R535', 'result': 'PASS', 'base': BASE, 'head': HEAD,
    'changed_paths': changed, 'no_product_changes': True,
    'fixed_test_matches_run_artifact': True, 'zoom_matches_r533_reviewed_artifact': True,
    'reconnect_source_order_checked': ordered, 'original_probes': probes,
    'saved_proof': {'forced_old_order': '3/3 failed at expected old-name assertion',
                    'corrected': '30/30 passed',
                    'removed_hold': '1/1 failed in width sweep before reconnect'},
    'merge_gates': gates,
    'files': [{'path': str(p), 'sha256': hashlib.sha256(p.read_bytes()).hexdigest(), 'bytes': p.stat().st_size} for p in sorted(set(files))],
    'limits': ['Offline review of supplied evidence, no independent browser rerun.',
               'The mutation shows the shared hold guard remains effective; it does not separately mutate only the reconnect case.',
               'Zoom unreachable cases remain untested, as in R533/R534.',
               'Both prior merge gates remain FAIL; a new complete merge gate at HEAD is required.']
}, ensure_ascii=False, indent=2))
