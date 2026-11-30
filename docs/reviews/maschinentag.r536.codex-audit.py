"""R536 read-only evidence audit; writes only a scratch copy in /tmp.
Does not import the gateway, open NML, run a simulator, or alter source reports.
Usage: python3 audit.py > audit.json
"""
import ast
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path('/home/cnc/claude-work/flood')
SESSION = ROOT / 'natives/runs/flood-20261130T025726-28090a8d'
CODE = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('/tmp/codex-r536-review')
HEAD = '28090a8d5ebcac80380d80d717b9c35eca29ad18'

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def load(p):
    return json.loads(p.read_text())

# The existing native verdict is a pure function; extract only that function,
# without executing native_run's imports or any orchestration.
mod = ast.parse((CODE / 'scripts/native_run.py').read_text())
fn = next(n for n in mod.body if isinstance(n, ast.FunctionDef) and n.name == 'verdict')
ns = {}
exec(compile(ast.Module(body=[fn], type_ignores=[]), 'native_run.verdict', 'exec'), ns)
rows = []
for d in sorted(SESSION.iterdir()):
    if not (d / 'report.json').is_file():
        continue
    rep = load(d / 'report.json')
    assert rep['commit'] == HEAD
    post = load(d / 'restore-post.json')
    assert post['outcome'] == 'complete' and post['isolation'] == [] and post['cleanup'] == []
    assert post['owed'] == 'settled'
    trace = [json.loads(s) for s in (d / 'logs/trace.ndjson').read_text().splitlines() if s.strip()]
    crash = [json.loads(s) for s in (d / 'logs/crash.log').read_text().splitlines() if s.strip()]
    errors = [x for x in crash if x.get('level') == 'error']
    assert len(errors) == len(rep['crashes'])
    groups = defaultdict(list)
    for t in trace:
        s = str(t.get('text', ''))
        if t.get('tag') == 'nml.error' and s.startswith(('FFLOOD ', 'NRW ')):
            a = s.split()
            groups[' '.join(a[:2])].append((t, int(float(a[2].split('/')[0]))))
    samples = {}
    for k, v in groups.items():
        nums = [n for _, n in v]
        samples[k] = dict(n=len(nums), first=nums[:3], last=nums[-3:],
                          exactly_1_to_M=nums == list(range(1, len(nums) + 1)))
        if not k.endswith('SC150'):
            assert samples[k]['exactly_1_to_M']
        else:
            assert len(nums) == 96 and len(set(range(1,151)) - set(nums)) == 54
    record = dict(run=d.name, commit=rep['commit'], restore=post, crash_errors=errors,
                  native_verdict=ns['verdict'](rep), trace_rows=len(trace), sequences=samples,
                  hashes={f: digest(d / f) for f in ('report.json', 'restore-post.json',
                                                      'logs/trace.ndjson', 'logs/crash.log')})
    f = rep['flood']
    if 'F2_cpipe_full' in f:
        c = f['F2_cpipe_full']
        record['F2_overlap_limit'] = dict(c_written=c['c_flood']['written'],
            c_sink=c['c_flood']['sink_bytes'], cd_before_burst=c['reader_before']['cd'],
            cd_after_burst=c['reader']['cd'],
            statement='All 2 MiB beyond the sink budget were already counted before the MDI burst; no simultaneous C flood proved.')
    if 'W_positive' in f:
        pos = f['W_positive']
        g = groups['NRW ' + pos['rid']]
        assert len(g) == 47 < pos['N']
        first, last = g[0][0]['t_wall_ns'], g[-1][0]['t_wall_ns']
        abort = next(t for t in trace if t.get('tag') == 'stop_lane.job_written'
                     and t['t_wall_ns'] >= first and t.get('kind') == 'abort')
        ends = [t for t in trace if t.get('tag') == 'coord.read_end' and t.get('adopted') is True
                and t.get('outcome') == 'ok' and t['t_wall_ns'] > max(last, abort['t_wall_ns'])]
        assert ends and pos['closing_read']['confirmed'] is True
        close = ends[0]
        voids = [t for t in trace if first <= t['t_wall_ns'] <= close['t_wall_ns'] and
                 t.get('tag') in ('errsrc.loss', 'errsrc.dead', 'errsrc.stream_start',
                                  'errsrc.cut_requested', 'errsrc.stall')]
        assert not voids
        assert pos['override']['echo'] < pos['events']['abort_sent']
        record['witness'] = dict(M=47, N=20000, raw_window_voids=voids,
            closing_read_id=close['id'], closing_outcome=close['outcome'],
            abort_job_id=abort['job_id'], echo_before_abort_call=True,
            negative_pin=f['W_negative']['pin_at_override'], negative_count=f['W_negative']['received']['count'],
            scope='Raw messages and clean window independently counted; echo timestamps are driver observations, not a new live measurement.')
    rows.append(record)
assert sum(bool(r['crash_errors']) for r in rows) == 2

# Replay the author's summarizer on copies of the SAME reports. It writes
# summary.json only in this temporary directory, never in the source run.
with tempfile.TemporaryDirectory(prefix='codex-r536-summary-') as td:
    td = Path(td)
    for name in ('flood_summary.py', 'witness.py'):
        shutil.copy2(ROOT / name, td / name)
    data = td / 'runs'
    data.mkdir()
    for r in rows:
        dest = data / r['run']
        dest.mkdir()
        shutil.copy2(SESSION / r['run'] / 'report.json', dest / 'report.json')
    res = subprocess.run([sys.executable, '-B', str(td/'flood_summary.py'), str(data)],
                         text=True, capture_output=True, timeout=10)
    counts = Counter(x['verdict'] for x in load(data/'summary.json') if x['verdict'] != 'RUN')
    assert res.returncode == 0 and counts['PASS'] == 44 and not counts['FAIL']
    summary = dict(exit=res.returncode, counts=dict(counts), stdout=res.stdout,
                   defect='Two report.crashes lists are nonempty and native_run.verdict is FAIL, but summary exits zero.')

gate = load(Path('/home/cnc/gate-tmp/flood-5.json'))
assert gate['head'] == HEAD and gate['verdict'] == 'PASS' and gate['uncommitted'] == 0
mutations = {}
for name in ('mutants_reader.28090a8d.log','mutants_gateway.28090a8d.log'):
    p = ROOT / name
    s = p.read_text()
    red = [ln for ln in s.splitlines() if ln.startswith('RED ')]
    mutations[name] = dict(red=len(red), all_red='ALL RED' in s, sha256=digest(p))
print(json.dumps(dict(head=HEAD, runs=rows, summary_replay=summary,
    gate={k:gate[k] for k in ('base','head','verdict','uncommitted','omitted','pending')},
    gate_sha256=digest(Path('/home/cnc/gate-tmp/flood-5.json')), mutations=mutations,
    source_hashes={n:digest(ROOT/n) for n in ('flood_native.py','flood_summary.py','witness.py')},
    limits=['No new native or browser run.', 'No claim to recheck every native case verdict.',
            'The measured crash entries are retained; their KeyboardInterrupt cause is not independently diagnosed.',
            'F3 is a paced long flood, not proof of a deliberately stopped receiver.',
            'P5 mixed-result/error-under-flood and native gateway restart are not supplied in these four runs.']),
    indent=2,ensure_ascii=False))
