"""R618: MT-I101 closed; overlapping gestures leave the new cleanup owner wrong."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/cnc/lcnc-suite')
COPY = Path('/tmp/r618-review')
PREVIOUS = Path('/tmp/r618-base')
DOCS = ROOT / 'docs/reviews'


def git(*args):
    return subprocess.check_output(['git', '-C', str(ROOT), *args], text=True).strip()


def observations(name, marker):
    return [json.loads(line.split(marker, 1)[1])
            for line in (COPY / name).read_text().splitlines() if marker + '{' in line]


base = git('rev-parse', 'e2b717ce')
head = git('rev-parse', 'b4daab40')
previous = git('rev-parse', 'bce63be0')
manifest = []
for name in git('diff', '--name-only', base, head).splitlines():
    blob = git('rev-parse', f'{head}:{name}')
    isolated = git('hash-object', str(COPY / name))
    old_blob = git('rev-parse', f'{previous}:{name}')
    old_isolated = git('hash-object', str(PREVIOUS / name))
    manifest.append({'path': name, 'head_blob': blob, 'isolated_blob': isolated,
                     'previous_blob': old_blob, 'previous_isolated_blob': old_isolated,
                     'matches': blob == isolated and old_blob == old_isolated})
assert len(manifest) == 13 and all(x['matches'] for x in manifest)
checks = json.loads((COPY / 'results.json').read_text())
probes = json.loads((COPY / 'overlap-results.json').read_text())
assert len(checks) == 3 and all(c['exit'] == 0 for c in checks)
assert [p['exit'] for p in probes] == [1, 0, 0]
gate = json.loads((DOCS / 'maschinentag.r613-answer.round-gate.json').read_text())
assert gate['base'] == base and gate['head'] == head and gate['verdict'] == 'PASS' and gate['uncommitted'] == 0

originals = {}
for source, dest in [
    ('maschinentag.r611.codex-reset-order.test.ts', 'src/r618-reset-order.test.ts'),
    ('maschinentag.r611.codex-reset-order.spec.ts', 'e2e/r618-reset-order.spec.ts'),
    ('maschinentag.r613.codex-unmount.spec.ts', 'e2e/r618-unmount.spec.ts'),
]:
    original = DOCS / source
    assert original.read_bytes() == (COPY / 'lcnc-webui' / dest).read_bytes()
    originals[source] = hashlib.sha256(original.read_bytes()).hexdigest()
probe = COPY / 'lcnc-webui/e2e/r618-overlap.spec.ts'
assert probe.read_bytes() == (PREVIOUS / 'lcnc-webui/e2e/r618-overlap.spec.ts').read_bytes()
assert probe.read_bytes() == (DOCS / 'maschinentag.r618.codex-overlap.spec.ts').read_bytes()
reset = observations('camera-features-devices.log', 'R611_RESET ')
unmount = observations('camera-features-devices.log', 'R613_UNMOUNT ')
assert len(reset) == 2 and all(x['visible'] and x['held'] == x['after'] for x in reset)
assert len(unmount) == 2 and all(not x['visible'] and x['remounted']['h'] == 210 for x in unmount)
now = observations('overlap-head.log', 'R618_OVERLAP ')
before = observations('overlap-base.log', 'R618_OVERLAP ')
assert len(now) == len(before) == 2
assert now[0]['before'] == now[0]['after']
assert now[1]['before']['left'] == 704 and now[1]['after']['left'] == 716
assert all(p['before'] == p['after'] for p in before)
assert all(e['trusted'] for p in now + before for e in p['events'])
assert now[1]['events'] == before[1]['events']
assert now[1]['events'][-1]['buttons'] == 0
result = {
    'review': 'R618', 'verdict': 'findings', 'base': base, 'head': head,
    'previous_review_head': previous, 'source_manifest': manifest,
    'submitted_round_gate': {k: gate[k] for k in ('kind', 'base', 'head', 'verdict', 'uncommitted', 'pending')},
    'own_checks': checks, 'own_counterprobe_checks': probes,
    'counts': {'camera_card_unit': 9, 'settings_unit': 17, 'unchanged_R611_unit': 6,
               'camera_features_devices_browser': 57, 'unchanged_R611_browser': 2,
               'unchanged_R613_browser': 2, 'overlap_head': {'passed': 1, 'failed': 1},
               'overlap_previous': {'passed': 2, 'failed': 0}},
    'unchanged_original_probe_sha256': originals,
    'closed': {'id': 'MT-I101', 'observations': unmount},
    'retained_MT_I100': reset,
    'finding': {
        'id': 'MT-I102', 'priority': 'P2',
        'description': 'A second simultaneous gesture overwrites gestureOff. Ending it clears that slot, so the first gesture never removes its listeners; after all releases, unpressed mouse movement still moves the camera card.',
        'head_observations': now, 'previous_observations': before,
        'source': ['lcnc-webui/src/CameraPip.vue:314', 'lcnc-webui/src/CameraPip.vue:342',
                   'lcnc-webui/src/CameraPip.vue:363', 'lcnc-webui/src/CameraPip.vue:394',
                   'lcnc-webui/src/CameraPip.vue:418'],
    },
    'setup_and_limits': [
        'Exact git archives b4daab40 and bce63be0; dependencies copied from the submitted worktree; no candidate source changes.',
        'Extra review browser specs held outside e2e during candidate build (unused copied helpers); added after build.',
        'All builds and browser runs used scripts/test_support/heavy_lock.py, with no owed-marker changes. All runs ended.',
        'Overlap probe uses Chromium CDP Input.dispatchTouchEvent, then Playwright mouse.move. All recorded PointerEvents are browser-generated and isTrusted=true; no DOM dispatchEvent or product function/ref manipulation in that probe.',
        'Observed order: touch down on header, touch down on resize, resize up/lost capture, header up/lost capture, mouse move with buttons=0.',
        'Same probe and same observed input events on previous head: both cases pass. Head: single-contact control passes, overlapping contacts fail.',
        'R613 original unmount probe still injects window blur; that older probe does not establish native OS focus switching.',
        'Submitted live reset trace was read, not independently rerun. No machine/service actions, deployment, merge or full merge gate. Firefox not independently rerun.',
        'Q-CT4: MT-I101 closed; no merge agreement at b4daab40 because of MT-I102. One merge gate at the corrected reviewed head; camera-machine remains pending before main.',
    ],
    'evidence_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                       for p in sorted(DOCS.glob('maschinentag.r618.codex-*'))
                       if p.name != 'maschinentag.r618.codex-audit.json'},
}
print(json.dumps(result, ensure_ascii=False, indent=2))
