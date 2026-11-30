"""R545: read saved reports only; no product imports or live connection."""
import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path('/tmp/codex-r545-review')
HEAD = '1ce2142e3b6fe3dcad63a3053a781d85325fbf67'
GATE = Path('/home/cnc/gate-tmp/sl-3.json')
NATIVE = Path('/home/cnc/claude-work/softlimit/natives/runs/20261130T134733-sl/report.json')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    gate = json.loads(GATE.read_text())
    native = json.loads(NATIVE.read_text())
    assert gate['head'] == native['commit'] == HEAD
    assert gate['verdict'] == native['verdict'] == 'PASS'
    assert gate['uncommitted'] == 0
    assert len(native['rows']) == 13
    assert all(r['status'] == 'PASS' for r in native['rows'])
    assert native['restore']['outcome'] == 'complete'
    assert native['restore']['isolation'] == native['restore']['cleanup'] == native['crashes'] == []
    proofs = {}
    for row in native['rows']:
        if row['case'] not in ('sl-release-midway', 'sl-abort'):
            continue
        ev = row['evidence']
        base, proof = ev['base'], ev['proof']
        assert isinstance(ev['serial'], int)
        assert base['r0'] > ev['t0']
        assert base['r0'] <= base['r1'] < proof['r0'] <= proof['r1']
        assert proof['clock_a'] >= base['clock_a'] + 2 * ev['period']
        assert base['clock_a'] <= base['clock_b'] <= proof['clock_a'] <= proof['clock_b']
        assert proof['vel'] == 0 and proof['inpos'] is True
        proofs[row['case']] = {'evidence': ev, 'instance': row['instance'],
                               'first_saved_base_already_at_rest': base['vel'] == 0 and base['inpos'] is True}
    assert proofs['sl-release-midway']['instance'] == proofs['sl-abort']['instance']
    cases = ET.parse(ROOT / 'tests-final.xml').getroot().findall('.//testcase')
    failed = [c.attrib for c in cases if c.find('failure') is not None]
    assert len(cases) == 57 and len(failed) == 8
    assert not [c for c in cases if c.find('error') is not None or c.find('skipped') is not None]
    assert all('test_codex_r545' in c['classname'] for c in failed)
    browser = json.loads((ROOT / 'browser.json').read_text())
    assert browser['stats']['expected'] == 1 and browser['stats']['unexpected'] == 1
    assert browser['stats']['flaky'] == browser['stats']['skipped'] == 0
    pointer = {}
    for flag in ('false', 'true'):
        before = json.loads((ROOT / f'pointer-{flag}.json').read_text())
        after = json.loads((ROOT / f'pointer-up-{flag}.json').read_text())
        ends = lambda data: sum(c['cmd'] == 'jog_lease_end' for c in data['commands'])
        assert before['heldElementConnected'] == (flag == 'false')
        assert ends(before) == (1 if flag == 'false' else 0)
        assert ends(after) == 1
        pointer[flag] = {'before_pointerup': before, 'after_pointerup': after}
    source_paths = [
        'lcnc-gateway/gateway.py', 'lcnc-gateway/soft_limit.py',
        'lcnc-gateway/hal_reader.py', 'lcnc-gateway/test_sl_gateway.py',
        'lcnc-webui/src/jointJog.ts', 'lcnc-webui/src/JogStrip.vue',
        'lcnc-webui/src/MachineBtn.vue', 'lcnc-webui/src/useJogPointers.ts',
    ]
    sources = {p: digest(ROOT / 'tree' / p) for p in source_paths}
    evidence = [GATE, NATIVE, ROOT / 'tests-final.txt', ROOT / 'tests-final.xml',
                ROOT / 'browser-final.txt', ROOT / 'browser.json', ROOT / 'dist-hashes.json',
                ROOT / 'tree/lcnc-gateway/test_codex_r545.py',
                ROOT / 'tree/lcnc-webui/e2e/codex-r545.spec.ts',
                ROOT / 'tree/lcnc-webui/playwright.r545.config.ts']
    return {
        'review': 'R545', 'head': HEAD, 'verdict': 'findings',
        'backend': {'total': len(cases), 'candidate_tests_passed': 49,
                    'counterchecks_failed_as_expected': 8, 'failures': failed},
        'browser': {'stats': browser['stats'], 'pointer': pointer},
        'gate': {'path': str(GATE), 'verdict': gate['verdict'],
                 'checks': [{k: c[k] for k in ('name', 'status', 'tests', 'passed', 'failed', 'flaky') if k in c}
                            for c in gate['checks']], 'pending': gate['pending']},
        'native': {'path': str(NATIVE), 'verdict': native['verdict'],
                   'rows': [{k: r[k] for k in ('case', 'status', 'detail')} for r in native['rows']],
                   'proofs_checked': proofs, 'restore': native['restore'],
                   'crashes': native['crashes'], 'servo_unload_note': native['servo_unload']},
        'source_sha256': sources, 'evidence_sha256': {str(p): digest(p) for p in evidence},
        'limits': ['No native/live test rerun; native numbers are audited saved evidence.',
                   'Fake LinuxCNC and per-worker browser mock only; no product code edited.',
                   'Browser used copied candidate dist; no independent frontend rebuild.',
                   'Initial sandbox pytest timeout and initial browser configuration failure are not successful runs.',
                   'No complete round or merge gate rerun by reviewer.'],
    }


if __name__ == '__main__':
    print(json.dumps(main(), ensure_ascii=False, indent=2))
