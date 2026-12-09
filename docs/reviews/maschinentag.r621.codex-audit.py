"""R621: stable gesture handle and head control exclusion; unchanged prior probes."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/cnc/lcnc-suite')
COPY = Path('/tmp/r621-review')
DOCS = ROOT / 'docs/reviews'


def git(*args):
    return subprocess.check_output(['git', '-C', str(ROOT), *args], text=True).strip()


def observations(marker):
    return [json.loads(line.split(marker, 1)[1])
            for line in (COPY / 'camera-features-devices.log').read_text().splitlines()
            if marker + '{' in line]


base = git('rev-parse', 'e2b717ce')
head = git('rev-parse', 'ffbf5811')
manifest = []
for name in git('diff', '--name-only', base, head).splitlines():
    blob = git('rev-parse', f'{head}:{name}')
    isolated = git('hash-object', str(COPY / name))
    manifest.append({'path': name, 'head_blob': blob, 'isolated_blob': isolated,
                     'matches': blob == isolated})
assert len(manifest) == 13 and all(x['matches'] for x in manifest)
checks = json.loads((COPY / 'results.json').read_text())
assert len(checks) == 3 and all(c['exit'] == 0 for c in checks)
assert '73 passed' in (COPY / 'camera-features-devices.log').read_text()
gate = json.loads((DOCS / 'maschinentag.r620-followup.round-gate.json').read_text())
assert gate['base'] == base and gate['head'] == head and gate['verdict'] == 'PASS' and gate['uncommitted'] == 0
originals = {}
for source, dest in [
    ('maschinentag.r611.codex-reset-order.test.ts', 'src/r621-reset-order.test.ts'),
    ('maschinentag.r611.codex-reset-order.spec.ts', 'e2e/r621-reset-order.spec.ts'),
    ('maschinentag.r613.codex-unmount.spec.ts', 'e2e/r621-unmount.spec.ts'),
    ('maschinentag.r618.codex-overlap.spec.ts', 'e2e/r621-overlap.spec.ts'),
    ('maschinentag.r620.codex-resize-owner.spec.ts', 'e2e/r621-resize-owner.spec.ts'),
]:
    original = DOCS / source
    assert original.read_bytes() == (COPY / 'lcnc-webui' / dest).read_bytes()
    originals[source] = hashlib.sha256(original.read_bytes()).hexdigest()

reset = observations('R611_RESET ')
unmount = observations('R613_UNMOUNT ')
overlap = observations('R618_OVERLAP ')
resize = observations('R620_RESIZE ')
assert len(reset) == 2 and all(x['visible'] and x['held'] == x['after'] for x in reset)
assert len(unmount) == 2 and all(not x['visible'] and x['remounted']['h'] == 210 for x in unmount)
assert len(overlap) == 2 and all(x['before'] == x['after'] for x in overlap)
assert len(resize) == 2 and all(x['ended'] == x['after'] for x in resize)
assert resize[0]['release'] == 'head first' and resize[0]['ended']['h'] == 190
assert resize[1]['release'] == 'resize first' and resize[1]['ended']['h'] == 210
assert all(e['trusted'] for x in overlap + resize for e in x['events'])

result = {
    'review': 'R621', 'verdict': 'agreement', 'base': base, 'head': head,
    'focus_diff': ['22e87973', 'ffbf5811'], 'source_manifest': manifest,
    'submitted_round_gate': {k: gate[k] for k in ('kind', 'base', 'head', 'verdict', 'uncommitted', 'pending')},
    'own_checks': checks,
    'counts': {'camera_card_unit': 9, 'settings_unit': 17, 'unchanged_R611_unit': 6,
               'camera_features_devices_browser': 65, 'unchanged_R611_browser': 2,
               'unchanged_R613_browser': 2, 'unchanged_R618_browser': 2,
               'resize_owner_mirror': 2, 'total_browser': 73},
    'unchanged_original_probe_sha256': originals,
    'retained_MT_I102': {'id': 'MT-I102', 'unchanged_probe_observations': overlap,
               'resize_owner_mirror_observations': resize},
    'handle_fix': 'Capture and listeners use currentTarget; head button presses never start a drag. Submitted icon-swap and resize-owner guards all pass.',
    'retained_MT_I100': reset, 'retained_MT_I101': unmount, 'findings': [],
    'setup_and_limits': [
        'Exact git archive ffbf5811; dependencies copied from the submitted worktree; no candidate source changes.',
        'Extra review browser specs held outside e2e during product build (unused copied helpers), restored for tests.',
        'Build and browser runs used scripts/test_support/heavy_lock.py, with no owed-marker changes. All runs ended.',
        'Unchanged R618 and R620 resize mirror use Chromium CDP touch input and Playwright mouse movement; recorded PointerEvents are isTrusted=true, no product refs or handler calls.',
        'Resize-owner mirror verifies both release orders: the other finger neither moves nor ends resize; after owner release, the remaining finger moves nothing; saved height matches the reached height; hovering head and grip changes nothing.',
        'R613 original unmount probe and the submitted two-touch unmount case inject window blur; no new native OS focus-switch acceptance measurement.',
        'No machine/service actions, deployment, merge or full merge gate. Firefox and LAN-sim live reset not independently rerun.',
        'Q-CT6: handle fix accepted and MT-I100/I101/I102 remain closed, one merge gate at ffbf5811; camera-machine remains pending before main.',
    ],
    'evidence_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                       for p in sorted(DOCS.glob('maschinentag.r621.codex-*'))
                       if p.name != 'maschinentag.r621.codex-audit.json'},
}
print(json.dumps(result, ensure_ascii=False, indent=2))
