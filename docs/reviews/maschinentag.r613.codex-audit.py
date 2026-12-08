"""R613: original reset-order probes fixed; gesture lifetime counterexample."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/cnc/lcnc-suite')
COPY = Path('/tmp/r613-review')
DOCS = ROOT / 'docs/reviews'


def git(*args):
    return subprocess.check_output(['git', '-C', str(ROOT), *args], text=True).strip()


base = git('rev-parse', 'e2b717ce')
head = git('rev-parse', 'bce63be0')
manifest = []
for name in git('diff', '--name-only', base, head).splitlines():
    blob = git('rev-parse', f'{head}:{name}')
    isolated = git('hash-object', str(COPY / name))
    manifest.append({'path': name, 'git_blob': blob, 'isolated_blob': isolated, 'matches': blob == isolated})
assert len(manifest) == 13 and all(x['matches'] for x in manifest)
checks = json.loads((COPY / 'results.json').read_text())
probes = json.loads((COPY / 'unmount-results.json').read_text())
assert len(checks) == 3 and all(c['exit'] == 0 for c in checks)
assert len(probes) == 1 and probes[0]['exit'] == 1
gate = json.loads((DOCS / 'maschinentag.r611-answer.round-gate.json').read_text())
assert gate['base'] == base and gate['head'] == head and gate['verdict'] == 'PASS' and gate['uncommitted'] == 0

originals = {}
for extension, dest in [('spec.ts', 'e2e'), ('test.ts', 'src')]:
    original = DOCS / f'maschinentag.r611.codex-reset-order.{extension}'
    copied = COPY / 'lcnc-webui' / dest / f'r613-reset-order.{extension}'
    assert original.read_bytes() == copied.read_bytes()
    originals[original.name] = hashlib.sha256(original.read_bytes()).hexdigest()
assert (DOCS / 'maschinentag.r613.codex-unmount.spec.ts').read_bytes() == (COPY / 'lcnc-webui/e2e/r613-unmount.spec.ts').read_bytes()


def observations(name, marker):
    return [json.loads(line.split(marker, 1)[1]) for line in (COPY / name).read_text().splitlines()
            if marker + '{' in line]


reset = observations('camera-features-devices.log', 'R611_RESET ')
assert len(reset) == 2 and all(x['visible'] and x['held'] == x['after'] for x in reset)
unmount = observations('unmount-probe.log', 'R613_UNMOUNT ')
assert len(unmount) == 2
assert unmount[0]['release'] == 'before unmount' and unmount[0]['visible'] is False
assert unmount[1]['release'] == 'outside page' and unmount[1]['visible'] is True
assert unmount[0]['remounted'] == unmount[1]['remounted']

result = {
    'review': 'R613', 'verdict': 'findings', 'base': base, 'head': head,
    'source_manifest': manifest,
    'submitted_round_gate': {k: gate[k] for k in ('kind', 'base', 'head', 'verdict', 'uncommitted', 'pending')},
    'own_checks': checks, 'own_probes': probes,
    'counts': {'camera_card_unit': 7, 'settings_unit': 17, 'unchanged_R611_unit': 6,
               'camera_features_devices_browser': 54, 'unchanged_R611_browser': 2,
               'unmount_control_green': 1, 'unmount_counterexample_red': 1},
    'unchanged_original_probe_sha256': originals,
    'closed': {'id': 'MT-I100', 'browser_observations': reset},
    'finding': {
        'id': 'MT-I101', 'priority': 'P2',
        'description': 'The module gesture latch survives CameraPip unmount after window focus loss; a later successful own reset is ignored even after remount and release.',
        'browser_observations': unmount,
        'source': ['lcnc-webui/src/cameraCard.ts:47', 'lcnc-webui/src/cameraCard.ts:72',
                   'lcnc-webui/src/cameraCard.ts:111', 'lcnc-webui/src/CameraPip.vue:423'],
    },
    'probe_setup': [
        'Isolated git archive bce63be0; dependencies copied from submitted worktree; no candidate source mutations.',
        'The initial build included copied probes with unused helpers, causing TS6133. Moved the extra browser probes aside during build; candidate build passes. First log retained.',
        'Initial unmount attempt failed its setup: featureShown correctly defers feature-off while a trusted pointer is held; the control also had an unsettled own save. These failures are not used as product evidence.',
        'Second setup waits for saves plus a subsequent theme frame; its control passes. Opening another Playwright page in headless Chromium did not cause window blur, so unmount still did not occur; no product finding from that failure.',
        'Final probe injects window Event(blur) to exercise the actual inputSession window-focus-loss handler. It does not change internal refs or call product functions. Real Playwright mouse events start and release the resize.',
        'The shared features section is switched off via foreignSave (full blob, incremented revision); disappearance is asserted before mouse release. Feature on remounts the same local card.',
        'A new reset is sent through real UI controls after remount; successful reply is observed. foreignSave supplies a full new settings blob and incremented camera revision; the grid change witnesses receipt. Control hides the card; counterexample retains it.',
        'The final event log shows pointerup on the page instead of the removed resize grip, and lostpointercapture with no component handler.',
    ],
    'limits': [
        'Every own build/browser run used the shared heavy lock; all runs ended.',
        'Focus loss is injected, not a native OS window-switch acceptance measurement; no claim about its frequency on Mac or machine.',
        'No machine/service actions, deployment, merge or full merge gate; Firefox not independently rerun.',
        'One merge gate at the resulting reviewed head after correction; camera-machine remains pending before main.',
    ],
    'evidence_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in sorted(DOCS.glob('maschinentag.r613.codex-*'))
                        if p.name != 'maschinentag.r613.codex-audit.json'},
}
print(json.dumps(result, ensure_ascii=False, indent=2))
