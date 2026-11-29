"""R533 read-only audit of saved evidence. No controller or server connection."""
import hashlib
import json
from pathlib import Path

HEAD = '2dfa48dbb04b2b57e48b33ce7a508a9c37d7f1e0'
files = {}
def read(path):
    path = Path(path)
    raw = path.read_bytes()
    files[str(path)] = hashlib.sha256(raw).hexdigest()
    return json.loads(raw)

joint = Path('/home/cnc/claude-work/start/integ-natives/runs')
nr = Path('/home/cnc/claude-work/fg5x/nr-natives/runs/integ-20261129T180745-2dfa48db')
runs = {}
for root in (joint, nr):
    for p in sorted(root.glob('20261129T*')):
        if not p.name.startswith(('20261129T17', '20261129T18')):
            continue
        d = read(p / 'report.json')
        r = read(p / 'restore-post.json')
        assert d['commit'] == HEAD, p
        assert not d.get('error') and not d.get('crashes'), p
        assert d['restore']['outcome'] == r['outcome'] == 'complete', p
        assert r['owed'] == 'settled', p
        runs[p.name] = {'commit': d['commit'], 'restore': r['outcome'], 'owed': r['owed']}
assert len(runs) == 11

d = read(joint / '20261129T174943-fg5x-5axis_xyzac-python-wcs/report.json')['fg5x']
assert d['W0_read']['confirmed'] and d['W0_basis_after']['state'] == 'confirmed'
assert d['W1_set_g54']['ok'] and d['W1_basis']['state'] == 'confirmed'
assert d['W1_row_g54']['5221'] == 7 and d['W1_row_g54']['5222'] == 3
assert d['W1_prov_g54'] == dict(stamped=1, kins=0, a=0, x=7, y=3, z=0)
assert d['W2_row_g55']['5241'] == 5 and d['W2_row_g55']['5242'] == -2
assert d['W3_clear_g55']['ok'] and all(v == 0 for v in d['W3_row_g55'].values())
assert d['W3_row_g54'] == d['W1_row_g54']
assert d['W4_clear_all']['ok'] and d['W4_read']['confirmed'] and d['W4_basis']['state'] == 'confirmed'
for n in range(1, 6):
    assert all(v == 0 for v in d['W4_rows'][str(n)].values())
for n in range(6, 10):
    assert d['W4_rows'][str(n)] == d['W4_seed_rows'][str(n)]

a = read(joint / '20261129T173651-abort/report.json')
abort_rows = [r for r in a['rows'] if r['case'].startswith('abort-')]
assert len(abort_rows) == 7 and all(r['status'] == 'PASS' for r in abort_rows)
s = read(joint / '20261129T171939-start/report.json')['start']
assert s['case_errors'] == {}
assert s['cases']['N2_after_m600']['m600_errors'] == []
assert s['cases']['N2_after_m600']['page']['errors'] == []
trace = joint / '20261129T171939-start/logs/trace.ndjson'
raw = trace.read_bytes(); files[str(trace)] = hashlib.sha256(raw).hexdigest()
events = [json.loads(l) for l in raw.splitlines()]
window = [e for e in events if 1795970081 < e.get('t_wall_ns', 0)/1e9 < 1795970083]
beg = next(e for e in window if e['tag'] == 'coord.read_begin')
end = next(e for e in window if e['tag'] == 'coord.read_end')
run = next(e for e in window if e['tag'] == 'run_basis.start')
assert beg['full'] and end['adopted'] and not end['reason'] and not end['findings']
assert beg['id'] == end['id'] == run['coord']['read']['id']
assert run['verified'] and run['run_id'] == 4 and run['why'] is None
assert not any(e['tag'] == 'start.ask' for e in window)
n2 = [{k:v for k,v in e.items() if k not in ('proc', 'pid', 't_mono_ms')} for e in window
      if e['tag'] in ('start.coord_pending', 'coord.read_begin', 'coord.read_end', 'run_basis.start', 'coord.booked')]

d = read(nr / '20261129T180745-3axis_xyz-nr-python/report.json')['fg5x']
for k in ('NR14_basis', 'NR15_basis_r30', 'NR15_basis_tlo', 'NR12_b_basis', 'NR12_d_basis'):
    assert d[k]['state'] == 'confirmed', k
assert d['NR12_b_on']['motion.eoffset-active'] == 'TRUE'
assert all(x['motion.eoffset-active'] == 'FALSE' for x in d['NR12_c_drain'])
assert d['NR12_d_read_after']['confirmed']
summary = read(nr / 'summary.json')

zoom = {}
for root in ('zoom-integ-20261129T171621', 'zoom2-20261129T183911'):
    zroot = Path('/home/cnc/claude-work/abort') / root
    for p in sorted(zroot.glob('*.json')):
        d = read(p)
        if root.startswith('zoom2-'):
            assert d['fail'] == [], p
        else:
            assert all('helper cases did not complete' in x for x in d['fail']), p
        zs = []
        for w in d['windows']:
            assert w['real'] and w['metrics']['frames'] and w['metrics']['dpr'] == 1.5
            rest = next(r['rect'] for r in w['rows'] if r['state'] == 'rest')
            assert all(r['ok'] and r['rect'] == rest and not r['disabled'] for r in w['rows'])
            zs.append({'window': w['name'], 'rows': len(w['rows']), 'rect': rest,
                       'dpr': w['metrics']['dpr'], 'css_height': w['metrics'].get('innerHeight')})
        zoom[f'{root}/{p.name}'] = {'windows': zs, 'fail': d['fail'], 'unreachable': d.get('unreachable', [])}

gate = read('/home/cnc/gate-tmp/integ-3.json')
assert gate['head'] == HEAD and gate['uncommitted'] == 0 and gate['verdict'] == 'PASS'
out = {'head': HEAD, 'runs': runs, 'wcs': 'W0-W4 assertions passed',
       'abort': [{'case': r['case'], 'status': r['status']} for r in abort_rows],
       'start_cases': list(s['cases']), 'n2_after_m600_trace': n2,
       'nr': 'report fields checked for NR14/15 and NR12 applied/off residual; summary remains the builder evaluation',
       'zoom': zoom, 'gate': {k:gate[k] for k in ('kind','head','uncommitted','verdict','plan','omitted','pending')},
       'source_sha256': files,
       'limits': ['No own live or browser run.', 'Zoom unreachable cases are NOT passes.',
                  'No claim that NR20 or stored-row cache invalidation is implemented/proven by these checks.',
                  'N2 covers the post-M600 start sequence; not every M600 machine configuration.']}
Path('/tmp/codex-r533-review/evidence-audit.json').write_text(json.dumps(out, indent=2, ensure_ascii=False)+'\n')
print('Audit passed: 11 exact-head reports and restores; W0-W4; 7 Abort rows; N2/read/run join; NR12/14/15; zoom scopes; round gate.')
