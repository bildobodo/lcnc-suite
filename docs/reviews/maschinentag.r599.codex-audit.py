"""R599: verify the rebased tree is exactly the two reviewed changes combined."""
from pathlib import Path
import hashlib
import json
import subprocess

ROOT = Path('/home/cnc/lcnc-suite')
OUT = ROOT / 'docs/reviews'

def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT)

def tree(rev):
    out = {}
    for row in git('ls-tree', '-r', '-z', rev).split(b'\0'):
        if not row:
            continue
        meta, name = row.split(b'\t', 1)
        mode, kind, oid = meta.decode().split()
        out[name.decode()] = {'mode': mode, 'kind': kind, 'oid': oid}
    return out

def blob(rev, f):
    return git('show', rev + ':' + f)

revs = {n: git('rev-parse', r).decode().strip() for n, r in {
    'common_base': '1f71d47b', 'labels_reviewed': '893ba1b3',
    'g1_reviewed': '0e7fdd92', 'candidate': 'd51ed88e'}.items()}
t = {n: tree(r) for n, r in revs.items()}
base, labels, g1, candidate = [t[n] for n in revs]
changed = lambda a, b: {f for f in a.keys() | b.keys() if a.get(f) != b.get(f)}
label_paths, g1_paths = changed(base, labels), changed(base, g1)
shared = label_paths & g1_paths
assert shared == {'docs/decisions.md'}
expected = dict(base)
for branch, paths in [(labels, label_paths), (g1, g1_paths)]:
    for f in paths:
        if f in branch:
            expected[f] = branch[f]
        else:
            expected.pop(f, None)
assert changed(expected, candidate) <= shared
f = 'docs/decisions.md'
b, l, g, c = [blob(revs[n], f) for n in revs]
assert l.startswith(b) and g.startswith(b)
combined = b + g[len(b):] + l[len(b):]
assert c == combined, 'The shared document differs from the two appended reviewed entries'
assert candidate[f]['mode'] == base[f]['mode']

range_diff = git('range-diff', '1f71d47b..893ba1b3', '0e7fdd92..d51ed88e')
(OUT / 'maschinentag.r599.codex-range-diff.txt').write_bytes(range_diff)
provided = OUT / 'maschinentag.r599.labels-range-diff.txt'
provided_same = provided.read_bytes() == range_diff
assert git('diff', '--check', '0e7fdd92..d51ed88e') == b''
assert git('merge-base', '--is-ancestor', '0e7fdd92', 'd51ed88e') == b''
gatefile = OUT / 'maschinentag.merge-gate-g1.json'
gate = json.loads(gatefile.read_text())
assert gate['head'] == revs['g1_reviewed'] and gate['verdict'] == 'PASS' and gate['uncommitted'] == 0
audit = {
    'review': 'R599', 'verdict': 'agreement', 'commits': revs,
    'method': 'Compare every tracked path, mode and blob against the union of both reviewed deltas; shared document reconstructed from exact appended bytes.',
    'tracked_paths': len(candidate), 'labels_paths': sorted(label_paths), 'g1_paths': sorted(g1_paths),
    'shared_paths': sorted(shared), 'unexplained_tree_differences': [],
    'shared_document_exact_combination': True,
    'manifest': [{'file': f, 'candidate': candidate.get(f), 'labels': labels.get(f), 'g1': g1.get(f)}
                 for f in sorted(label_paths | g1_paths)],
    'submitted_range_diff_identical': provided_same,
    'range_diff_sha256': hashlib.sha256(range_diff).hexdigest(),
    'g1_merge_gate': {'path': str(gatefile), 'sha256': hashlib.sha256(gatefile.read_bytes()).hexdigest(),
                     'head': gate['head'], 'verdict': gate['verdict'], 'checks':
                     [{'name': x['name'], 'status': x['status']} for x in gate['checks']]},
    'limits': ['No new runtime tests: reviewed product, browser specifications and G1 tools are unchanged.',
               'Full merge gate at d51ed88e is still owed.',
               'Operator visual acceptance on the Mac is still required before merge.'],
}
(OUT / 'maschinentag.r599.codex-audit.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2) + '\n')
print(json.dumps({'tracked': len(candidate), 'label_paths': len(label_paths), 'g1_paths': len(g1_paths),
                  'shared': sorted(shared), 'exact_combination': True, 'provided_range_diff_identical': provided_same}, indent=2))
