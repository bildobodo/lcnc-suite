"""R547: audit saved reports and isolated review artifacts, no product imports."""
import collections
import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path('/tmp/codex-r547-review')
HEAD = '42e987ebc8a83ae675b82c7e5439b9b4ff2977e8'
GATE = Path('/home/cnc/gate-tmp/sl-6.json')
NATIVE = Path('/home/cnc/claude-work/softlimit/natives/runs/20261130T163503-sl/report.json')

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def cases(path):
    tree = ET.parse(path).getroot()
    rows = tree.findall('.//testcase')
    assert not any(c.find('error') is not None or c.find('skipped') is not None for c in rows)
    return rows, [c.attrib for c in rows if c.find('failure') is not None], tree.find('testsuite').attrib

def main():
    gate, native = json.loads(GATE.read_text()), json.loads(NATIVE.read_text())
    assert gate['head'] == native['commit'] == HEAD
    assert gate['verdict'] == native['verdict'] == 'PASS'
    assert gate['uncommitted'] == 0 and len(gate['checks']) == 21
    assert all(c['status'] == 'PASS' for c in gate['checks'])
    assert len(native['rows']) == 14 and all(r['status'] == 'PASS' for r in native['rows'])
    assert native['restore']['outcome'] == 'complete'
    assert native['restore']['isolation'] == native['restore']['cleanup'] == native['crashes'] == []
    assert native['servo_unload'] == 'unloaded'
    proofs = {}
    for row in native['rows']:
        if row['case'] not in ('sl-release-midway', 'sl-abort', 'sl-slow-stop'):
            continue
        ev = row['evidence']
        base, proof = ev['base'], ev['proof']
        assert isinstance(ev['serial'], int) and not isinstance(ev['serial'], bool)
        assert base['r0'] > ev['t0']
        assert base['r0'] <= base['r1'] < proof['r0'] <= proof['r1']
        assert proof['clock_a'] >= base['clock_a'] + 2 * ev['period']
        assert base['clock_a'] <= base['clock_b'] <= proof['clock_a'] <= proof['clock_b']
        assert proof['vel'] == 0 and proof['inpos'] is True
        assert abs(proof['pos'] - row['x']) < 1e-8
        proofs[row['case']] = {'evidence': ev, 'instance': row['instance'],
          'first_saved_base_already_at_rest': base['vel'] == 0 and base['inpos'] is True}
    assert len(proofs) == 3
    assert len({tuple(v['instance']) for v in proofs.values()}) == 1
    slow = next(r for r in native['rows'] if r['case'] == 'sl-slow-stop')
    assert slow['seen'] == {'braking_with_record': True, 'first_free_inpos': True}
    assert slow['latch_timeouts'] == 1
    rows, failed, suite = cases(ROOT/'tests.xml')
    assert len(rows) == 284 and not failed
    originals = [c.attrib for c in rows if c.attrib['classname'].split('.')[0] == 'test_codex_r545']
    assert len(originals) == 8
    assert digest(ROOT/'tree/lcnc-gateway/test_codex_r545.py') == digest(Path('/home/cnc/lcnc-suite/docs/reviews/maschinentag.r545.codex-probe.py'))
    probes, failures, probe_suite = cases(ROOT/'counterchecks.xml')
    assert len(probes) == 4 and len(failures) == 2
    assert {f['name'] for f in failures} == {'test_disconnected_real_bridge_does_not_admit_its_cached_snapshot',
                                            'test_teleop_return_rechecks_standstill_at_its_own_write'}
    browser = json.loads((ROOT/'browser.json').read_text())
    assert browser['stats']['expected'] == 9 and browser['stats']['unexpected'] == 0
    assert browser['stats']['flaky'] == browser['stats']['skipped'] == 0
    pointers = {}
    for flag in ('false','true'):
        before = json.loads((ROOT/f'pointer-{flag}.json').read_text())
        after = json.loads((ROOT/f'pointer-up-{flag}.json').read_text())
        # Measured AFTER slide-off ended the gesture: the published refusal may now wrap the button.
        assert before['heldElementConnected'] == (flag == 'false')
        for data in (before,after):
            assert sum(c['cmd']=='jog_lease_end' for c in data['commands']) == 1
        pointers[flag] = {'after_slide_before_pointerup':before,'after_pointerup':after}
    source_paths = ['lcnc-gateway/gateway.py','lcnc-gateway/hal_bridge.py','lcnc-gateway/soft_limit.py',
      'lcnc-gateway/test_sl_gateway.py','lcnc-gateway/test_soft_limit.py',
      'lcnc-webui/src/JogStrip.vue','lcnc-webui/src/useJogPointers.ts','lcnc-webui/src/MachineBtn.vue',
      'lcnc-webui/e2e/soft-limit.spec.ts']
    evidence = [GATE,NATIVE,ROOT/'tests.txt',ROOT/'tests.xml',ROOT/'counterchecks.txt',ROOT/'counterchecks.xml',
      ROOT/'browser.txt',ROOT/'browser.json',ROOT/'dist-hashes.json',ROOT/'probe-initial.py',
      ROOT/'initial-counterchecks.txt',ROOT/'initial-counterchecks.xml',
      ROOT/'tree/lcnc-gateway/test_codex_r547.py',ROOT/'tree/lcnc-webui/e2e/codex-r547.spec.ts',
      ROOT/'tree/lcnc-webui/playwright.r547.config.ts']
    return {'review':'R547','head':HEAD,'verdict':'findings',
      'backend':{'testcase_nodes_passed':len(rows),'junit_suite_attributes':suite,
        'testcases_by_file':dict(collections.Counter(c.attrib['classname'].split('.')[0] for c in rows)),
        'r545_probe_unmodified':True,'r545_probe_passed':len(originals),
        'counterchecks':{'controls_passed':2,'failures':failures,'junit_suite_attributes':probe_suite}},
      'browser':{'stats':browser['stats'],'pointer':pointers},
      'gate':{'path':str(GATE),'verdict':gate['verdict'],
        'checks':[{k:c[k] for k in ('name','status','tests','passed','failed','flaky') if k in c} for c in gate['checks']],
        'pending':gate['pending']},
      'native':{'path':str(NATIVE),'verdict':native['verdict'],
        'rows':[{k:r[k] for k in ('case','status','detail')} for r in native['rows']],
        'proofs_checked':proofs,'slow_stop_seen':slow['seen'],'latch_timeouts':slow['latch_timeouts'],
        'restore':native['restore'],'crashes':native['crashes'],'servo_unload':native['servo_unload']},
      'source_sha256':{p:digest(ROOT/'tree'/p) for p in source_paths},
      'evidence_sha256':{str(p):digest(p) for p in evidence},
      'source_references':[
        'https://raw.githubusercontent.com/LinuxCNC/linuxcnc/v2.9.4/src/emc/task/emctaskmain.cc',
        'https://raw.githubusercontent.com/LinuxCNC/linuxcnc/v2.9.4/src/emc/task/taskintf.cc'],
      'limits':['No native/live run by reviewer; saved 14/14 result audited.',
        'No complete round/merge gate rerun by reviewer.',
        'Browser uses copied candidate dist, no independent rebuild; one Chromium worker, mouse input.',
        'Counterchecks use fake Controller and in-memory HAL transport, not native motion.',
        'Backend count is testcase elements (284); the suite attribute reports 972, retained without equating them.',
        'Initial two counterchecks retained; final four add controls and replace direct state setup with real EOF cleanup.']}

if __name__ == '__main__':
    print(json.dumps(main(),ensure_ascii=False,indent=2))
