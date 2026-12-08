import json
import os
from pathlib import Path
import subprocess
import time

root = Path('/tmp/r611-review')
env = dict(os.environ, CI='1', PYTHONDONTWRITEBYTECODE='1', LCNC_E2E_WORKERS='1')
jobs = [
    ('reset-order-unit', ['npx', 'vitest', 'run', 'src/r611-reset-order.test.ts']),
    ('reset-order-browser', ['npx', 'playwright', 'test', 'e2e/r611-reset-order.spec.ts', '--project=e2e', '--workers=1', '--reporter=line', '--trace=off']),
]
results = []
for name, cmd in jobs:
    print('START', name, flush=True)
    started = time.monotonic()
    with (root / (name + '.log')).open('w') as log:
        p = subprocess.run(cmd, cwd=root / 'lcnc-webui', env=env, stdout=log, stderr=subprocess.STDOUT)
    results.append({'name': name, 'command': cmd, 'exit': p.returncode,
                    'seconds': round(time.monotonic() - started, 2)})
    (root / 'reset-results.json').write_text(json.dumps(results, indent=2) + '\n')
    print('END', results[-1], flush=True)
    if name == 'build' and p.returncode:
        break
