import json
import os
from pathlib import Path
import subprocess
import time

root = Path('/tmp/r620-review')
env = dict(os.environ, CI='1', PYTHONDONTWRITEBYTECODE='1', LCNC_E2E_WORKERS='1')
jobs = [
    ('build', ['npm', 'run', 'build']),
    ('settings-unit', ['npx', 'vitest', 'run', 'src/cameraCard.test.ts', 'src/settingsDraft.test.ts', 'src/r620-reset-order.test.ts']),
    ('camera-features-devices', ['npx', 'playwright', 'test', 'e2e/camera.spec.ts', 'e2e/feature-switches.spec.ts', 'e2e/devices.spec.ts', 'e2e/r620-reset-order.spec.ts', 'e2e/r620-unmount.spec.ts', 'e2e/r620-overlap.spec.ts', 'e2e/r620-resize-owner.spec.ts', '--project=e2e', '--workers=1', '--reporter=line', '--trace=off']),
]
results = []
for name, cmd in jobs:
    print('START', name, flush=True)
    started = time.monotonic()
    # Standalone review probes reuse helpers from camera.spec; build the
    # candidate before adding them, as in R611 (unused helpers are not product).
    held = []
    if name == 'build':
        (root / 'probe-hold').mkdir(exist_ok=True)
        for probe in (root / 'lcnc-webui/e2e').glob('r620-*.spec.ts'):
            dest = root / 'probe-hold' / probe.name
            probe.rename(dest)
            held.append((probe, dest))
    try:
        with (root / (name + '.log')).open('w') as log:
            p = subprocess.run(cmd, cwd=root / 'lcnc-webui', env=env, stdout=log, stderr=subprocess.STDOUT)
    finally:
        for probe, dest in held:
            dest.rename(probe)
    results.append({'name': name, 'command': cmd, 'exit': p.returncode,
                    'seconds': round(time.monotonic() - started, 2)})
    (root / 'results.json').write_text(json.dumps(results, indent=2) + '\n')
    print('END', results[-1], flush=True)
    if name == 'build' and p.returncode:
        break
