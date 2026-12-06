from pathlib import Path
import os
import subprocess

r = Path('/tmp/r589-review')
w = r / 'tree/lcnc-webui'
py = '/home/cnc/lcnc-suite-m1/lcnc-gateway/.venv/bin/python3'
with (r/'backend-sequence.txt').open('w') as log:
    p = subprocess.run([py, '-m', 'pytest', '-p', 'conftest', '-p', 'no:cacheprovider',
                        'test_r589_review.py', '-q', '--junitxml=/tmp/r589-review/backend-sequence.xml'],
                       cwd=r/'tree/lcnc-gateway', env={**os.environ, 'PYTHONDONTWRITEBYTECODE':'1'},
                       stdout=log, stderr=subprocess.STDOUT)
assert p.returncode == 0, 'pipeline sequence'
with (r/'browser-final.txt').open('w') as log:
    p = subprocess.run(['node', 'node_modules/@playwright/test/cli.js', 'test', '--config',
                        'r589-final.config.ts', '--grep', 'a failed refresh also invalidates'],
                       cwd=w, stdout=log, stderr=subprocess.STDOUT)
assert p.returncode == 1, 'expected candidate counterexample to fail'
source = w/'src/previewValidity.ts'
saved = source.read_bytes()
old = subprocess.check_output(['git', 'show', 'd3b21fbf:lcnc-webui/src/previewValidity.ts'],
                              cwd='/home/cnc/lcnc-suite-m1')
try:
    source.write_bytes(old)
    with (r/'control-build.txt').open('w') as log:
        p = subprocess.run(['node', 'node_modules/vite/bin/vite.js', 'build', '--configLoader', 'runner'],
                           cwd=w, stdout=log, stderr=subprocess.STDOUT)
    assert p.returncode == 0, 'control build'
    with (r/'browser-control.txt').open('w') as log:
        p = subprocess.run(['node', 'node_modules/@playwright/test/cli.js', 'test', '--config',
                            'r589-control.config.ts', '--grep', 'a failed refresh also invalidates'],
                           cwd=w, stdout=log, stderr=subprocess.STDOUT)
    assert p.returncode == 0, 'old-rule control expected green'
finally:
    source.write_bytes(saved)
print('PASS: pipeline sequence; candidate counterexample red; old-rule control green; candidate source restored')
