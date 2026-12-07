import json
import os
from pathlib import Path
import subprocess
import time

root = Path('/tmp/r606-review')
env = dict(os.environ, CI='1', PYTHONDONTWRITEBYTECODE='1', LCNC_E2E_WORKERS='1')
results = []
for name, spec, grep in [
    ('two-tabs', 'e2e/r606-two-tabs.spec.ts', None),
    ('late-hint', 'e2e/r606-late-hint.spec.ts', 'fill starts at the press'),
    ('no-late-hint', 'e2e/r606-no-late-hint.spec.ts', 'fill starts at the press'),
]:
    cmd = ['npx', 'playwright', 'test', spec, '--project=e2e', '--workers=1', '--reporter=line', '--trace=off']
    if grep:
        cmd += ['-g', grep]
    print('START', name, flush=True)
    started = time.monotonic()
    with (root / (name + '.log')).open('w') as log:
        p = subprocess.run(cmd, cwd=root / 'lcnc-webui', env=env, stdout=log, stderr=subprocess.STDOUT)
    results.append({'name': name, 'command': cmd, 'exit': p.returncode,
                    'seconds': round(time.monotonic() - started, 2)})
    (root / 'probe-results.json').write_text(json.dumps(results, indent=2) + '\n')
    print('END', results[-1], flush=True)
