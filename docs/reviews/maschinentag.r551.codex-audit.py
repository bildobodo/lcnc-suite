"""R551: audit saved artifacts only; no product imports and no live connection."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

ROOT = Path('/tmp/codex-r551-review')
REPO = Path('/home/cnc/lcnc-suite')
HEAD = '8dd85bcfb689f92ef10b8b4c86437ace06feb81a'
GATE = Path('/home/cnc/gate-tmp/sl-8.json')
NATIVE = Path('/home/cnc/claude-work/softlimit/natives/runs/20261130T194859-sl/report.json')
TWP = Path('/home/cnc/lcnc-suite-slv/runlogs/test-suite/20261130T194020Z-live-twp/report.json')
RETURN = Path('/home/cnc/claude-work/live-checks/twp-live-sl2.json')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    gate, native, twp, returned = [json.loads(p.read_text()) for p in (GATE, NATIVE, TWP, RETURN)]
    assert gate['head'] == native['commit'] == twp['commit'] == returned['head'] == HEAD
    assert gate['verdict'] == native['verdict'] == 'PASS'
    assert gate['uncommitted'] == 0 and len(gate['checks']) == 21
    assert gate['base'] == '6a8c4b40a325a3770f180d8016e6785840c5a6fa'
    assert all(c['status'] == 'PASS' for c in gate['checks'])
    assert len(native['rows']) == 14 and all(r['status'] == 'PASS' for r in native['rows'])
    assert native['restore']['outcome'] == 'complete'
    assert native['restore']['isolation'] == native['restore']['cleanup'] == native['crashes'] == []
    assert isinstance(native['servo_unload'], str)
    native_state = json.loads((NATIVE.parent/'state.json').read_text())
    native_post = json.loads((NATIVE.parent/'restore-post.json').read_text())
    assert native_state['test_ended'] is True
    assert native_post['outcome'] == 'complete' and native_post['owed'] == 'settled'
    assert native_post['isolation'] == native_post['cleanup'] == []
    proofs = {}
    for row in native['rows']:
        if row['case'] not in ('sl-release-midway', 'sl-abort', 'sl-slow-stop'):
            continue
        ev = row['evidence']
        base, proof = ev['base'], ev['proof']
        assert type(ev['serial']) is int
        assert base['r0'] > ev['t0']
        assert base['r0'] <= base['r1'] < proof['r0'] <= proof['r1']
        assert proof['clock_a'] >= base['clock_a'] + 2 * ev['period']
        assert base['clock_a'] <= base['clock_b'] <= proof['clock_a'] <= proof['clock_b']
        assert proof['vel'] == 0 and proof['inpos'] is True
        assert abs(proof['pos'] - row['x']) < 1e-8
        proofs[row['case']] = {'evidence': ev, 'instance': row['instance'],
                              'base_already_at_rest': base['vel'] == 0 and base['inpos'] is True}
    assert len(proofs) == 3 and len({tuple(v['instance']) for v in proofs.values()}) == 1
    slow = next(r for r in native['rows'] if r['case'] == 'sl-slow-stop')
    assert slow['seen'] == {'braking_with_record': True, 'first_free_inpos': True}
    assert slow['latch_timeouts'] == 1

    tree = ET.parse(ROOT/'tests.xml').getroot()
    cases = tree.findall('.//testcase')
    assert len(cases) == 501
    assert not any(c.find(tag) is not None for c in cases for tag in ('failure', 'error', 'skipped'))
    suite = tree.find('testsuite').attrib
    assert all(suite[k] == '0' for k in ('failures', 'errors', 'skipped'))
    counts = dict(Counter(c.attrib['classname'].split('.')[0] for c in cases))
    assert counts['test_codex_r545'] == 8 and counts['test_codex_r547'] == 4
    for r in (545, 547):
        assert digest(ROOT/f'tree/lcnc-gateway/test_codex_r{r}.py') == digest(REPO/f'docs/reviews/maschinentag.r{r}.codex-probe.py')

    assert twp['status'] == 'pass' and twp['tracked_changes'] == [] and twp['changed_file_sha256'] == {}
    assert twp['omitted_gates'] == twp['not_run'] == []
    assert len(twp['gates']) == 9
    assert all(g['status'] == 'pass' and g['exit_code'] == 0 for g in twp['gates'])
    runner = subprocess.check_output(['git', '-C', str(REPO), 'show', HEAD + ':scripts/test_suite.py'])
    assert hashlib.sha256(runner).hexdigest() == twp['runner_sha256']
    ini = Path(twp['ini'])
    assert digest(ini) == twp['ini_sha256']
    buttons = TWP.parent/'twp_buttons_check.log'
    text = buttons.read_text()
    assert 'ALL PASS (43 pass, 4 skip)' in text
    assert 'PASS | Plane   | Plane: after the fault a UI −Z jog moves the joint back inside (joint mode), the report clears, and MDI works again' in text
    assert returned['install_rc'] == returned['live_twp_rc'] == 0
    restore = returned['restore']
    assert restore['outcome'] == 'complete' and restore['isolation'] == restore['cleanup'] == []
    assert restore['instance'] != returned['lan_before']['instance']

    noclock_path = NATIVE.parent.parent/'20261130T195036-sl-noclock/report.json'
    noclock = json.loads(noclock_path.read_text())
    assert noclock['commit'] == HEAD and noclock['verdict'] == 'PASS'
    assert noclock['steps'] == ['tree', 'copy', 'strip-clock', 'start', 'connect', 'servo', 'home', 'sl-noclock']
    assert len(noclock['rows']) == 7 and all(r['status'] == 'PASS' for r in noclock['rows'])
    assert noclock['restore']['outcome'] == 'complete'
    assert noclock['restore']['cleanup'] == noclock['restore']['isolation'] == noclock['crashes'] == []
    assert noclock['servo_clock_stripped']['removed'] == ['addf webui-servo-clock servo-thread',
        'loadrt integ names=webui-servo-clock', 'setp webui-servo-clock.in 1']
    nr = {r['case']: r for r in noclock['rows']}
    ready = nr['sl-noclock-ready']
    assert ready['frames'] >= 10 and ready['stale'] == 0 and ready['banners'] == []
    assert ready['uptime_s'] > 15 and len(ready['first']) == 1
    ordinary = nr['sl-noclock-ordinary-jog']
    assert abs(ordinary['after_step'] - ordinary['before'] - 1) < .001
    assert ordinary['after_hold'] > ordinary['after_step'] + .05 and ordinary['teleop'] is True
    refusal = nr['sl-noclock-refusals']
    assert refusal['x_before'] == refusal['x_after'] and refusal['teleop'] is True
    for key in ['held away', 'step away']:
        assert refusal['replies'][key].endswith('Move-off needs the servo clock — see HAL setup')
    noclock_state = json.loads((noclock_path.parent/'state.json').read_text())
    noclock_post = json.loads((noclock_path.parent/'restore-post.json').read_text())
    assert noclock_state['test_ended'] is True
    assert noclock_post['outcome'] == 'complete' and noclock_post['owed'] == 'settled'
    assert noclock_post['isolation'] == noclock_post['cleanup'] == []
    mutation = ET.parse(ROOT/'missing-precheck.xml').getroot()
    failing = mutation.findall('.//failure')
    assert len(mutation.findall('.//testcase')) == 1 and len(failing) == 1
    assert 'teleop_enable' in failing[0].get('message', '')
    merge = json.loads((ROOT/'merge-audit.json').read_text())
    assert len(merge['files']) == 8 and all(r['added_removed_lines_identical'] for r in merge['files'])
    for ancestor in ('6a8c4b40', 'dafa5bdb'):
        subprocess.run(['git', '-C', str(REPO), 'merge-base', '--is-ancestor', ancestor, HEAD], check=True)

    source_paths = ['lcnc-gateway/gateway.py', 'lcnc-gateway/hal_bridge.py',
                    'lcnc-gateway/soft_limit.py', 'lcnc-gateway/test_sl_gateway.py',
                    'lcnc-gateway/test_hal_bridge.py', 'lcnc-gateway/test_payload_contract.py',
                    'lcnc-gateway/coord_basis.py', 'lcnc-webui/src/startCheck.ts',
                    'scripts/native_run.py', 'scripts/test_support/live_session.py']
    source_hashes = {}
    for path in source_paths:
        data = subprocess.check_output(['git', '-C', str(REPO), 'show', HEAD + ':' + path])
        sha = hashlib.sha256(data).hexdigest()
        assert digest(ROOT/'tree'/path) == sha
        source_hashes[path] = sha
    evidence = [GATE, NATIVE, TWP, RETURN, ini, ROOT/'tests.txt', ROOT/'tests.xml',
                ROOT/'tree/lcnc-gateway/test_codex_r545.py', ROOT/'tree/lcnc-gateway/test_codex_r547.py']
    evidence.extend(TWP.parent/g['log'] for g in twp['gates'])
    evidence.extend([noclock_path, NATIVE.parent/'state.json', NATIVE.parent/'restore-post.json',
                     noclock_path.parent/'state.json', noclock_path.parent/'restore-post.json',
                     ROOT/'missing-precheck.txt', ROOT/'missing-precheck.xml', ROOT/'merge-audit.json'])
    return {
        'review': 'R551', 'head': HEAD, 'verdict': 'agreement',
        'scope': 'Joint head after R549 plus missing-clock early refusal',
        'merge': merge,
        'missing_precheck_mutation': {'result': 'FAIL at the intended assertion',
            'gateway': '1d1568bf', 'failure': failing[0].get('message')},
        'noclock': {'path': str(noclock_path), 'report': {k: v for k, v in noclock.items() if k not in ('venv', 'servo')},
                    'state': noclock_state, 'final_restore': noclock_post},
        'native_final_restore': {'state': native_state, 'restore': native_post},
        'nonblocking_harness_note': {'id': 'R551-H1',
            'native_servo_unload': native['servo_unload'], 'noclock_servo_unload': noclock['servo_unload'],
            'assessment': 'Failed sampler unload is named; both test instances ended and final restores settled. No claim of successful sampler unload or a measured absence of residual shared memory.'},
        'own_tests': {'testcase_nodes_passed': len(cases), 'suite_attributes': suite,
                     'by_file': counts, 'r545_r547_probes_unchanged': True},
        'gate': {'path': str(GATE), 'verdict': gate['verdict'],
                 'checks': [{k: c[k] for k in ('name', 'status', 'tests', 'passed', 'failed', 'flaky') if k in c}
                            for c in gate['checks']], 'pending_as_recorded': gate['pending']},
        'native': {'path': str(NATIVE), 'verdict': native['verdict'],
                   'rows': [{k: r[k] for k in ('case', 'status', 'detail')} for r in native['rows']],
                   'proofs_checked': proofs, 'restore': native['restore'],
                   'servo_unload': native['servo_unload'], 'crashes': native['crashes']},
        'twp': {'path': str(TWP), 'status': twp['status'], 'head': twp['commit'],
                'clean': True, 'runner_matches_commit': True, 'ini_matches_saved_hash': True,
                'ini': str(ini), 'gates': twp['gates'],
                'buttons': {'passed': 43, 'skipped': 4, 'joint_limit_recovery_pass': True,
                            'skips': ['Machine: goZero from above Z0', 'Machine: goHome from above Z0',
                                      'Machine: goG30 from above Z0', 'Machine: M600 run']},
                'return_record': returned},
        'source_sha256': source_hashes,
        'evidence_sha256': {str(p): digest(p) for p in evidence},
        'limits': ['Own tests use fake controllers and temporary/in-memory HAL transports, no native motion.',
                   'Native, TWP and round gate were audited as saved evidence, not rerun by reviewer.',
                   'JUnit: 501 testcase elements; independent suite counter 1264 retained without equating them.',
                   'Only accepted F-G5X reason strings imported into frontend; no new reviewer browser run.',
                   'Merge gate, Fable, perf-matrix before main and operator-machine drift remain as requested.',
                   'The 0.5 s latch and fail-closed unclear case remain the accepted R547 limitation.']}


if __name__ == '__main__':
    print(json.dumps(main(), ensure_ascii=False, indent=2))
