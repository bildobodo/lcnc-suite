"""Record the reviewed source and R610 offline/browser evidence."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/cnc/lcnc-suite')
COPY = Path('/tmp/r610-review')
DOCS = ROOT / 'docs/reviews'


def git(*args):
    return subprocess.check_output(['git', '-C', str(ROOT), *args]).decode().strip()


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


base = git('rev-parse', 'd51ed88e')
head = git('rev-parse', 'e2b717ce')
manifest = []
for name in git('diff', '--name-only', base, head).splitlines():
    blob = git('rev-parse', f'{head}:{name}')
    isolated = git('hash-object', str(COPY / name))
    manifest.append({'path': name, 'git_blob': blob, 'isolated_blob': isolated, 'matches': blob == isolated})
assert all(x['matches'] for x in manifest)
checks = json.loads((COPY / 'results.json').read_text()) + json.loads((COPY / 'stale-results.json').read_text())
assert all(c['exit'] == (1 if c['name'] == 'f13-counterprobes' else 0) for c in checks)
gate = json.loads((DOCS / 'maschinentag.r606-answer.round-gate-2.json').read_text())
assert gate['head'] == head and gate['base'] == base and gate['verdict'] == 'PASS' and gate['uncommitted'] == 0
result = {
    'review': 'R610', 'verdict': 'agreement', 'base': base, 'head': head,
    'followup_delta': '83960bd3..e2b717ce', 'source_manifest': manifest,
    'submitted_round_gate': {k: gate[k] for k in ('kind', 'head', 'base', 'uncommitted', 'verdict', 'pending')},
    'own_checks': checks,
    'counts': {'settings_unit': 28, 'layer_unit': 7, 'original_camera_and_hold': 26,
               'original_R606_camera_order_and_control': 2, 'additional_visible_stale_case': 1,
               'F13_expected_red': 2, 'F13_positive_controls': 2},
    'MT-I98': {
        'verdict': 'closed', 'original_order_and_control_final_height': 180,
        'visible_next_save': {'base': 3, 'server_revision': 4, 'refused_height': 320, 'final_height': 180},
        'description': 'The newest revision/content pair survives the intervening old frame; a later stale refusal retakes the already displayed server revision.',
    },
    'MT-I99': {
        'verdict': 'closed',
        'late_hint': {'read_holding': False, 'hints_at_read': [], 'sends_at_read': [],
                      'hint_after_read': 'Page delayed — hold again', 'expected': 'red', 'actual': 'red'},
        'late_fire': {'read_since_ms': 534.6999999046325, 'sends_at_read': [],
                      'send_since_ms': 715.5, 'fired_after': 1, 'expected': 'red', 'actual': 'red'},
        'fire_control': {'send_since_ms': 502, 'read_since_ms': 531.5000002861025,
                         'first_attempt_excused': True, 'second_attempt_valid': True, 'actual': 'green'},
        'stall_control': {'hint_at_read': 'Page delayed — hold again',
                          'first_attempt_excused': True, 'second_attempt_valid': True, 'actual': 'green'},
        'limits': 'Synthetic defects in isolated spec copies; not product faults. The RAF frame stamp is not a separate wall-clock timestamp of the callback read.',
    },
    'reproduction': [
        'Extract git archive e2b717ce into /tmp/r610-review; copy node_modules from the submitted worktree.',
        'Copy R606 camera-order and camera-order-control specs unchanged to e2e/r610-camera-order*.spec.ts.',
        'Run maschinentag.r606-answer.f13probes.py against the isolated e2e directory.',
        'Run codex-run-review.py and codex-run-stale.py through scripts/test_support/heavy_lock.py.',
        'The visible stale spec is retained beside this audit and copied to e2e/r610-camera-stale.spec.ts.',
    ],
    'limits': [
        'Shared heavy lock held for every own build/browser run; both runs finished and released it.',
        'Candidate product files not changed; probes only in isolated /tmp copy.',
        'No machine/service actions, LAN-Sim deployment, full merge gate or merge.',
        'Firefox not rerun independently; submitted round gate contains its PASS.',
        'One merge gate at the agreed common head, real-gateway two-tab check and operator Mac review remain required before the planned merge.',
        'camera-machine, perf-matrix and twp-buttons remain pending before main as in the submitted gate.',
    ],
    'evidence_sha256': {p.name: sha(p) for p in sorted(DOCS.glob('maschinentag.r610.codex-*'))
                        if p.name != 'maschinentag.r610.codex-audit.json'},
    'reused_probe_sources_sha256': {name: sha(DOCS / name) for name in (
        'maschinentag.r606.codex-camera-order.spec.ts', 'maschinentag.r606.codex-camera-order-control.spec.ts',
        'maschinentag.r606-answer.f13probes.py', 'maschinentag.r606-answer.round-gate-2.json')},
}
print(json.dumps(result, ensure_ascii=False, indent=2))
