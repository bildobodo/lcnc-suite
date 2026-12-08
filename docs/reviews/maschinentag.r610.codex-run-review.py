import json
import os
from pathlib import Path
import subprocess
import time

root = Path('/tmp/r610-review')
env = dict(os.environ, CI='1', PYTHONDONTWRITEBYTECODE='1', LCNC_E2E_WORKERS='1')
jobs = [
    ('build', ['npm', 'run', 'build']),
    ('settings-unit', ['npx', 'vitest', 'run', 'src/settingsDraft.test.ts', 'src/viewerLayerGroups.test.ts']),
    ('camera-and-hold', ['npx', 'playwright', 'test', 'e2e/camera.spec.ts', 'e2e/hold-stall-mouse.spec.ts', '--project=e2e', '--workers=1', '--reporter=line', '--trace=off']),
]
jobs += [
 ('camera-order', ['npx', 'playwright', 'test', 'e2e/r610-camera-order.spec.ts', 'e2e/r610-camera-order-control.spec.ts', '--project=e2e', '--workers=1', '--reporter=line', '--trace=off', '-g', 'R606:']),
 ('f13-counterprobes', ['npx', 'playwright', 'test', 'e2e/r606p-latehint.spec.ts', 'e2e/r606p-latefire.spec.ts', 'e2e/r606p-latefirectl.spec.ts', 'e2e/r606p-stallfirst.spec.ts', '--project=e2e', '--workers=1', '--reporter=line', '--trace=off', '-g', 'fill starts at the press']),
]
results = []
for name, cmd in jobs:
    print('START', name, flush=True)
    started = time.monotonic()
    with (root / (name + '.log')).open('w') as log:
        p = subprocess.run(cmd, cwd=root / 'lcnc-webui', env=env, stdout=log, stderr=subprocess.STDOUT)
    results.append({'name': name, 'command': cmd, 'exit': p.returncode,
                    'seconds': round(time.monotonic() - started, 2)})
    (root / 'results.json').write_text(json.dumps(results, indent=2) + '\n')
    print('END', results[-1], flush=True)
    if name == 'build' and p.returncode:
        break
