"""Record the R611 candidate and the independent reset-order counterexample."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/cnc/lcnc-suite')
COPY = Path('/tmp/r611-review')
DOCS = ROOT / 'docs/reviews'


def git(*args):
    return subprocess.check_output(['git', '-C', str(ROOT), *args], text=True).strip()


base = git('rev-parse', 'e2b717ce')
head = git('rev-parse', 'ec5276ee')
manifest = []
for name in git('diff', '--name-only', base, head).splitlines():
    blob = git('rev-parse', f'{head}:{name}')
    isolated = git('hash-object', str(COPY / name))
    manifest.append({'path': name, 'git_blob': blob, 'isolated_blob': isolated, 'matches': blob == isolated})
assert len(manifest) == 13 and all(x['matches'] for x in manifest)
checks = json.loads((COPY / 'results.json').read_text())
probes = json.loads((COPY / 'reset-results.json').read_text())
assert all(c['exit'] == 0 for c in checks)
assert len(probes) == 2 and all(c['exit'] == 1 for c in probes)
gate = json.loads((DOCS / 'maschinentag.camtab.round-gate.json').read_text())
assert gate['base'] == base and gate['head'] == head and gate['verdict'] == 'PASS' and gate['uncommitted'] == 0
for name in ('lcnc-webui/src/defaults.ts', 'lcnc-webui/src/settingsDraft.test.ts'):
    assert git('rev-parse', f'0e7fdd92:{name}') == git('rev-parse', f'{head}:{name}')
browser = (COPY / 'reset-order-browser.log').read_text()
observations = [json.loads(line.split('R611_RESET ', 1)[1])
                for line in browser.splitlines() if 'R611_RESET {' in line]
assert len(observations) == 2
assert observations[0]['visible'] and observations[0]['held'] == observations[0]['after']
assert observations[1]['held']['h'] == 210 and observations[1]['visible'] is False
result = {
    'review': 'R611', 'verdict': 'findings', 'base': base, 'head': head,
    'source_manifest': manifest,
    'submitted_round_gate': {k: gate[k] for k in ('kind', 'base', 'head', 'verdict', 'uncommitted', 'pending')},
    'own_checks': checks, 'own_probes': probes,
    'counts': {'settings_unit': 17, 'camera_card_unit': 5, 'camera_features_devices_browser': 52,
               'reset_unit_positive_controls': 5, 'reset_unit_new_counterexample_red': 1,
               'reset_browser_control_green': 1, 'reset_browser_counterexample_red': 1},
    'finding': {
        'id': 'MT-I100', 'priority': 'P2',
        'description': 'A successful reset reply closes the modal before its independently delivered settings frame; the pending reset then overwrites a newer local card edit or hides the card during a held resize.',
        'browser_observations': observations,
        'unit_expected': {'x': 120, 'y': 20, 'w': 400, 'h': 330, 'visible': True},
        'unit_received': {'x': -1, 'y': 20, 'w': 400, 'h': 240, 'visible': False},
        'source': ['lcnc-webui/src/cameraCard.ts:66', 'lcnc-webui/src/cameraCard.ts:92',
                   'lcnc-webui/src/DevicesSettings.vue:147'],
    },
    'probe_setup': [
        'Isolated git archive ec5276ee in /tmp/r611-review; dependency directory copied from submitted worktree.',
        'The browser uses the real reset UI and mock success reply, then explicitly delivers its settings_changed frame; grid on witnesses receipt. No candidate product mutation.',
        'The first browser setup tried to grow 30 px at the viewer bottom; the clamp allowed only 15 px. Both cases stopped at this precondition, before testing reset delivery. Saved as reset-setup-first.txt; no product verdict from that run.',
        'The corrected probe shrinks 30 px instead, and waits for the actual 210 px height. Before-gesture control passes; during-gesture case fails because the card becomes hidden before mouse up.',
        'The unit probe reuses the five submitted positive controls unchanged, adding one local-edit-after-reply case.',
    ],
    'limits': [
        'Shared heavy lock held for every build/browser run; all own processes finished and released it.',
        'No machine/service actions, live reset, deployment, merge or full merge gate.',
        'Firefox not independently rerun; the submitted round gate contains its PASS.',
        'The operator decision supersedes the earlier cross-tab-follow contract; that behavior is not requested back.',
        'One merge gate after correction and agreement at the resulting head; camera-machine remains pending before main.',
    ],
    'evidence_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in sorted(DOCS.glob('maschinentag.r611.codex-*'))
                        if p.name != 'maschinentag.r611.codex-audit.json'},
}
print(json.dumps(result, ensure_ascii=False, indent=2))
