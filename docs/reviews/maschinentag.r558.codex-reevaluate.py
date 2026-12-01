from pathlib import Path
import ast
import collections
import contextlib
import copy
import hashlib
import importlib.util
import json
from types import SimpleNamespace

ROOT = Path('/tmp/codex-r558-review')
TREE = ROOT / 'tree'
SOURCE = TREE / 'docs/reviews/maschinentag.checks-natives.checks_report.py'
spec = importlib.util.spec_from_file_location('report_r558', SOURCE)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod.ESBUILD = ROOT / 'esbuild'
summary = []
raw_checks = []
mutants = []
phase_source = TREE / 'lcnc-webui/e2e/phaseProof.ts'

def key(w):
    return (w['request'], w['shard'], w['gen'], w['instance'])

def strict_two_shards(inp):
    """Independent R556 scenario condition, stronger than the general phase verdict."""
    e, x = inp['phase']['entry'], inp['phase']['exit']
    ticks = {t['tick']: t['at'] for t in inp['ticks']}
    ids = {key(s) for s in inp['shards']}
    assert len(ids) == 2 and {k[1] for k in ids} == {0, 1}
    out = []
    for k in sorted(ids):
        mine = [w for w in inp['words'] if key(w) == k]
        assert not [a for a in inp['ends'] if key(a) == k and a['recv'] <= x], 'ended before phase exit'
        inside = sorted((w for w in mine if ticks[w['tick']] >= e and w['recv'] <= x), key=lambda w: w['tick'])
        assert inside
        assert all(w['recv'] >= ticks[w['tick']] for w in mine)
        a = inside[0]['recv'] - e
        b = max((q['recv'] - ticks[p['tick']] for p, q in zip(inside, inside[1:])), default=0)
        c = x - ticks[inside[-1]['tick']]
        assert max(a, b, c) <= 1000, 'whole-phase bound'
        follow = [w for w in mine if ticks[w['tick']] > x]
        assert follow, 'own follow-up absent'
        assert inside[-1]['progress'] > inside[0]['progress'], 'no progress'
        out.append({'identity': list(k), 'confirmed': len(inside), 'first_ms': a, 'max_gap_ms': b,
                    'last_ms': c, 'follow_tick': follow[0]['tick'],
                    'follow_issue_ms': ticks[follow[0]['tick']] - x,
                    'follow_recv_ms': follow[0]['recv'] - x,
                    'progress': [inside[0]['progress'], inside[-1]['progress']]})
    return out

for p in sorted((ROOT / 'measurements').iterdir()):
    assert (p / 'phaseProof.ts').read_bytes() == phase_source.read_bytes()
    rep = json.loads((p / 'report.json').read_text())
    ck = rep['checks']; probe = ck['probe']; trace = ck['instruments']['trace']
    assert rep['commit'] == '329631eeb3cbaf689133d1b24d92cced4a979818'
    assert ck['limits'] == {'max_samples': 2000000000, 'shards': None}
    assert ck['program']['z'] == -191.8 and ck['program']['rows'] == 210000 and ck['program']['pitch'] == 350
    assert ck['spindle_tool'] == 0 and ck['procedure'] == {'renew_each': True, 'finish_s': 0.0}
    assert ck['instrumentation']['base_instrumented'] is False
    assert not rep.get('error') and not rep['crashes'] and not probe['errors']
    assert rep['restore']['outcome'] == json.loads((p / 'restore-post.json').read_text())['outcome'] == 'complete'
    assert json.loads((p / 'probe.json').read_text()) == probe
    starts = [t for t in trace if t['tag'] == 'browser.collision.sweep_start']
    assert [s['id'] for s in starts] == [2, 4, 6, 8]
    assert all(s['max_shards'] is None and s['max_samples'] == 2000000000 for s in starts)
    pid_pairs = collections.Counter((t['proc'], t['pid']) for t in trace)
    assert len({k[1] for k in pid_pairs if k[0] == 'gateway'}) == 1
    assert len({k[1] for k in pid_pairs if k[0] == 'hal_watchdog'}) == 1
    for witness in [False, True]:
        suffix = '-witness-only' if witness else ''
        old = json.loads((p / f'checks-report{suffix}.json').read_text())
        with (p / f'codex-reevaluate{suffix}.txt').open('w') as log, contextlib.redirect_stdout(log):
            result = mod.main(p, witness_only=witness)
        new = json.loads((p / f'checks-report{suffix}.json').read_text())
        assert result == 0 and new['phases_ok'] and old['verdicts'] == new['verdicts']
        assert all(ph['accepted'] and ph['hal_heartbeat']['status'] == 'bound' and not ph['events'] for ph in new['phases'])
        assert all(v['computingAtExit'] == 2 and len(v['shards']) == 2 for v in new['verdicts'])
        summary.append({'run': p.name, 'witness_only': witness, 'exit_code': result,
                        'same_verdicts': old['verdicts'] == new['verdicts'], 'phases_ok': new['phases_ok'],
                        'phases': new['phases'], 'restore': new['restore'], 'events': new['events']})
    for ph in probe['phases']:
        if ph['name'].startswith('base_'): continue
        w = ph['witness']; reqs = {x['request'] for x in w['words']}; assert len(reqs) == 1
        req = next(iter(reqs)); assert req in [4, 6, 8]
        models = [m for m in probe['models'] if m['request'] == req]
        assert len(models) == 2 and all(not m['built'] for m in models)
        shards = [{**{k: m[k] for k in ['request', 'shard', 'instance']}, 'gen': 0} for m in models]
        inp = {'phase': {'name': ph['name'], 'entry': ph['entry'], 'exit': ph['exit']},
               'ticks': w['ticks'], 'words': w['words'], 'ends': probe['ends'], 'shards': shards}
        proved = strict_two_shards(inp)
        raw_checks.append({'run': p.name, 'phase': ph['name'], 'duration_ms': ph['exit'] - ph['entry'], 'shards': proved,
                           'pids': [{'proc': k[0], 'pid': k[1]} for k in pid_pairs]})
        # Both shards are required here, unlike the generic "at least one at X" condition.
        ticks = {t['tick']: t['at'] for t in inp['ticks']}
        x, e = ph['exit'], ph['entry']
        cases = {}
        for shard in [0, 1]:
            m = copy.deepcopy(inp)
            m['words'] = [a for a in m['words'] if not (a['shard'] == shard and ticks[a['tick']] > x)]
            cases[f'no_follow_{shard}'] = m
            m = copy.deepcopy(inp)
            m['words'] = [a for a in m['words'] if not (a['shard'] == shard and e+4000 < a['recv'] < e+8000)]
            cases[f'gap_{shard}'] = m
            m = copy.deepcopy(inp)
            for a in m['words']:
                if a['shard'] == shard and ticks[a['tick']] > x: a['instance'] += '-other'
            cases[f'foreign_follow_{shard}'] = m
        for name, m in cases.items():
            try: strict_two_shards(m)
            except AssertionError as ex: mutants.append({'run': p.name, 'phase': ph['name'], 'mutation': name, 'rejected': str(ex)})
            else: raise AssertionError(f'mutation survived: {name}')

# Execute only the pure step-construction portion, never native lifecycle or sockets.
native_source = TREE / 'docs/reviews/maschinentag.checks-natives.checks_native.py'
tree = ast.parse(native_source.read_text())
sets = next(n for n in tree.body if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'PHASE_SETS' for t in n.targets))
make = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'make_step')
step = next(n for n in make.body if isinstance(n, ast.FunctionDef) and n.name == 'step')
start = next(i for i, n in enumerate(step.body) if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Tuple) and ast.unparse(n.targets[0]) == '(base_set, check_set)')
stop = next(i for i, n in enumerate(step.body) if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and n.targets[0].id == 'f')
pure = ast.Module(body=[sets, *step.body[start:stop]], type_ignores=[])
plans = []
for phase_set in ['all', 'hidden', 'hidden-short']:
    for enabled in [False, True]:
        ns = {'args': SimpleNamespace(phases=phase_set, base_instrumented=enabled, max_samples=2000000000,
                                     shards=None, renew_each=True, finish_s=0), 'rep': {}, 'run': ROOT / 'unused-plan-path'}
        exec(compile(pure, str(native_source), 'exec'), ns)
        steps = ns['steps']; bases = [s for s in steps if s['do'] == 'phase' and s.get('base')]
        checks = [s for s in steps if s['do'] == 'phase' and not s.get('base')]
        assert all(s['ticks'] == enabled for s in bases) and all(s['ticks'] for s in checks)
        assert sum(s['do'] == 'witness_on' for s in steps) == 1
        witness_at = next(i for i,s in enumerate(steps) if s['do'] == 'witness_on')
        base_at = next(i for i,s in enumerate(steps) if s in bases)
        assert (witness_at < base_at) == enabled
        assert all(s.get('base') is True for s in bases)
        plans.append({'phase_set': phase_set, 'base_instrumented': enabled,
                      'instrumentation': ns['rep']['instrumentation'], 'steps': steps})

(ROOT / 'reevaluation.json').write_text(json.dumps(summary, indent=2)+'\n')
(ROOT / 'raw-checks.json').write_text(json.dumps(raw_checks, indent=2)+'\n')
(ROOT / 'mutations.json').write_text(json.dumps(mutants, indent=2)+'\n')
(ROOT / 'instrumentation-plans.json').write_text(json.dumps(plans, indent=2)+'\n')
print(json.dumps({'report_recalculations': len(summary), 'phase_scenarios': len(raw_checks),
                  'shard_phase_proofs': sum(len(p['shards']) for p in raw_checks), 'rejected_mutations': len(mutants),
                  'step_lists': len(plans), 'phase_proof_sha256': hashlib.sha256(phase_source.read_bytes()).hexdigest()}))
