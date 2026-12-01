from pathlib import Path
import hashlib
import json
import os
import subprocess

ROOT = Path('/tmp/codex-r559-review')
WEB = ROOT / 'tree/lcnc-webui'
ENV = dict(os.environ)
ENV['PATH'] = str(WEB / 'node_modules/.bin') + os.pathsep + ENV.get('PATH', '')
ENV['LCNC_E2E_WORKERS'] = '1'
ENV['LCNC_E2E_EVENTS'] = str(ROOT / 'mock-events.jsonl')
results = []

def run(name, command, expected=0):
    env = {**ENV, 'LCNC_E2E_RUN': 'codex-r559-' + name,
           'PLAYWRIGHT_JSON_OUTPUT_NAME': str(ROOT / (name + '.json'))}
    with (ROOT / (name + '.txt')).open('w') as log:
        r = subprocess.run(command, cwd=WEB, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=240)
    results.append({'name': name, 'command': command, 'exit': r.returncode, 'expected': expected})
    (ROOT / 'results.json').write_text(json.dumps(results, indent=2)+'\n')
    print(name, r.returncode, flush=True)
    assert r.returncode == expected, name

browser = ['./node_modules/.bin/playwright', 'test', '-c', 'playwright.gate.config.ts',
           'e2e/mdi-send-hold.spec.ts', '--workers=1', '--reporter=line,json', '--trace=off']
run('build', ['npm', 'run', 'build'])
run('unit', ['./node_modules/.bin/vitest', 'run', 'src/realTimeHolds.test.ts', '--retry=0',
             '--reporter=default', '--reporter=junit', '--outputFile.junit='+str(ROOT/'unit.xml')])
run('browser', browser)
f = WEB / 'src/MachineBtn.vue'
source = f.read_bytes()
before = b'      gesture = null;\n      holding.value = false;\n      disarmHoldGuards();\n      // Gate may have closed mid-hold'
after = b'      gesture = null;\n      disarmHoldGuards();\n      // Gate may have closed mid-hold'
assert source.count(before) == 1
try:
    f.write_bytes(source.replace(before, after))
    run('mutant-build', ['npm', 'run', 'build'])
    run('mutant-browser', browser + ['-g', 'a complete hold'], expected=1)
    red = (ROOT/'mutant-browser.txt').read_text()
    assert 'Selection changed — hold again' in red and 'hints:' in red
finally:
    f.write_bytes(source)
assert hashlib.sha256(f.read_bytes()).digest() == hashlib.sha256(source).digest()
run('restored-build', ['npm', 'run', 'build'])
run('restored-browser', browser + ['-g', 'a complete hold'])
print('G1 rejected at hint assertion; restored candidate green', flush=True)
