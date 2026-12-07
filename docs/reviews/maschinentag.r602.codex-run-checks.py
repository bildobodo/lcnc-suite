import json
import os
from pathlib import Path
import subprocess
import time

root = Path('/tmp/r602-review')
env = dict(os.environ, CI='1', PYTHONDONTWRITEBYTECODE='1', LCNC_E2E_WORKERS='1')
jobs = [
 ('build', 'lcnc-webui', ['npm', 'run', 'build']),
 ('unit', 'lcnc-webui', ['npx', 'vitest', 'run', 'src/viewerLayerGroups.test.ts', 'src/viewer/kins.test.ts']),
 ('backend', 'lcnc-gateway', ['/home/cnc/lcnc-suite-cam2/lcnc-gateway/.venv/bin/python', '-B', '-m', 'pytest', '-p', 'conftest', '-p', 'no:cacheprovider', '-q', 'test_sl_gateway.py']),
 ('camera', 'lcnc-webui', ['npx', 'playwright', 'test', 'e2e/camera.spec.ts', '--project=e2e', '--workers=1', '--reporter=line', '--trace=off']),
 ('changed-browser', 'lcnc-webui', ['npx', 'playwright', 'test', 'e2e/hold-stall-mouse.spec.ts', 'e2e/press-release.spec.ts', 'e2e/joint-jog.spec.ts', 'e2e/soft-limit.spec.ts', 'e2e/layout.spec.ts', 'e2e/toolsetter.viewer.spec.ts', 'e2e/scenes.viewer.spec.ts', '--project=e2e', '--workers=1', '--reporter=line', '--trace=off', '-g', 'fill starts at the press|jog pad.s Stop acts on its release|before homing the keyboard refuses|keyboard follows the same rule|Settings: as wide as|Settings › Layers: an On top column|injected reach soup|reach chain with two visible']),
 ('codex-camera', 'lcnc-webui', ['npx', 'playwright', 'test', 'e2e/r602-codex.spec.ts', '--project=e2e', '--workers=1', '--reporter=line', '--trace=off']),
]
results = []
for name, folder, cmd in jobs:
    started = time.monotonic()
    print(f'R602 START {name}', flush=True)
    with (root / (name+'.log')).open('w') as log:
        p = subprocess.run(cmd, cwd=root/folder, env=env, stdout=log, stderr=subprocess.STDOUT)
    r = dict(name=name, command=cmd, exit=p.returncode, seconds=round(time.monotonic()-started, 2))
    results.append(r)
    (root/'checks.json').write_text(json.dumps(results, indent=2)+'\n')
    print(f'R602 END {name}: {r}', flush=True)
    if name == 'build' and p.returncode:
        break
