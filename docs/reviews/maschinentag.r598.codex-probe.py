"""R598: grouping may aggregate evidence, never substitute an identity."""
import copy
import importlib.util
from pathlib import Path
import sys

import pytest

TREE = Path('/home/cnc/lcnc-suite-g1s')
sys.path.insert(0, str(TREE / 'scripts/inventory'))
spec = importlib.util.spec_from_file_location('r598_cases', TREE / 'scripts/inventory/test_coverage.py')
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)
c = h.coverage

def records(project='e2e-alone', result='passed'):
    docs = h.ran('e2e', (*h.T1[:3], result))
    for d in docs.values():
        d['suites'][0]['specs'][0]['tests'][0]['projectName'] = project
    return docs

def sent(report):
    return h._fn(report, 'F-TOUCHOFF')['triggered']['commands']['touchoff']['e2e']

def replay():
    return h.replay('e2e', h.att('e2e-alone'), per_attempt={h.ATT: {'touchoff': 3}})

@pytest.mark.parametrize('damage', ['report-project', 'replay-project', 'test-id', 'run-id', 'duplicate', 'failed', 'missing-result'])
def test_tail_identity_is_not_replaced_by_group_membership(tmp_path, damage):
    docs, r = records(), replay()
    if damage == 'report-project':
        docs['playwright.json']['suites'][0]['specs'][0]['tests'][0]['projectName'] = 'e2e'
    elif damage == 'replay-project':
        r['attempt_list'][0]['project'] = 'e2e'
    elif damage == 'test-id':
        r['attempt_list'][0]['test'] = 'unlisted'
    elif damage == 'run-id':
        r['run'] = 'another-run'
    elif damage == 'duplicate':
        r['attempt_list'].append(copy.deepcopy(r['attempt_list'][0]))
    elif damage == 'failed':
        docs = records(result='failed')
    else:
        docs['playwright.json']['suites'] = []
    report = h._run_with(tmp_path, **docs, **{'replay.json': r})
    assert sent(report) == 'not sent'
    assert any('replay.json:' in e for e in report['errors'])

def test_same_test_id_in_the_two_projects_keeps_its_own_result(tmp_path):
    # The ordinary project's failure must not replace the tail's success,
    # nor may that success turn the ordinary attempt into evidence.
    docs = h.ran('e2e', ('t-1', 'a.spec.ts', 'ordinary', 'failed'))
    tdocs = records()
    for name in docs:
        docs[name]['suites'] += tdocs[name]['suites']
    ordinary = h.att('e2e', name='a.spec.ts › ordinary [retry 0]')
    r = h.replay('e2e', ordinary, h.att('e2e-alone'), per_attempt={
        ordinary['name']: {'touchoff': 9}, h.ATT: {'touchoff': 3}})
    report = h._run_with(tmp_path, **docs, **{'replay.json': r})
    assert sent(report) == {'touchoff': 3}
    assert any("the report has 'failed'" in e for e in report['errors'])

def test_both_chromium_projects_contribute_in_one_run(tmp_path):
    docs = h.ran('e2e', ('t-2', 'a.spec.ts', 'ordinary', 'passed'))
    tdocs = records()
    for name in docs:
        docs[name]['suites'] += tdocs[name]['suites']
    ordinary = h.att('e2e', name='a.spec.ts › ordinary [retry 0]', test='t-2')
    r = h.replay('e2e', ordinary, h.att('e2e-alone'), per_attempt={
        ordinary['name']: {'touchoff': 2}, h.ATT: {'touchoff': 3}})
    report = h._run_with(tmp_path, **docs, **{'replay.json': r})
    assert sent(report) == {'touchoff': 5}
    assert h._identity_errors(report) == []
    assert not any('replay.json:' in e for e in report['errors'])

def test_tail_is_not_a_firefox_project(tmp_path):
    docs = h.ran('firefox-core', h.T1)
    for d in docs.values():
        d['suites'][0]['specs'][0]['tests'][0]['projectName'] = 'e2e-alone'
    r = h.replay('firefox-core', h.att('e2e-alone'), per_attempt={h.ATT: {'touchoff': 3}})
    report = h._run_with(tmp_path, **docs, **{'firefox-replay.json': r})
    assert any("is of project 'e2e-alone', not firefox-core" in e for e in report['errors'])
    assert h._fn(report, 'F-TOUCHOFF')['triggered']['commands']['touchoff']['firefox-core'] == 'not sent'
