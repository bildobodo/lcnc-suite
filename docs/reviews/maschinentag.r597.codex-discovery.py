from pathlib import Path
import subprocess, os, json

r = Path('/tmp/r597-review')
cli = '/home/cnc/lcnc-suite-g1s/lcnc-webui/node_modules/playwright/cli.js'
env = {k: v for k, v in os.environ.items() if not k.startswith('PLAYWRIGHT_JSON_OUTPUT_')}
env.update(LCNC_E2E_RUN='codex-r597-discovery', PYTHONDONTWRITEBYTECODE='1')
for name, config, selection in [
    ('base', 'base.config.ts', None),
    ('full', 'playwright.gate.config.ts', None),
    ('regular', 'playwright.select.config.ts', ['help-icons']),
    ('tail', 'playwright.select.config.ts', ['checks-through.viewer']),
    ('mixed', 'playwright.select.config.ts', ['help-icons', 'checks-through.viewer']),
]:
    e = env.copy()
    if selection:
        p = r / (name + '-selection.json')
        p.write_text(json.dumps(selection))
        e['LCNC_E2E_SELECTION'] = str(p)
    p = subprocess.run(['node', cli, 'test', '-c', config, '--list', '--reporter=json'],
                       cwd=r, env=e, capture_output=True, text=True, timeout=40)
    (r / (name + '.json')).write_text(p.stdout)
    (r / (name + '.err')).write_text(p.stderr)
    print(name, 'exit', p.returncode, 'bytes', len(p.stdout), p.stderr[:400], flush=True)
    assert p.returncode == 0
p = subprocess.run(['node', '/home/cnc/lcnc-suite-g1s/lcnc-webui/node_modules/vitest/vitest.mjs',
                    'run', 'src/playwrightProjects.test.ts', '--maxWorkers=1', '--no-cache', '--reporter=json'],
                   cwd=r, env=env, capture_output=True, text=True, timeout=40)
(r / 'unit.json').write_text(p.stdout)
(r / 'unit.err').write_text(p.stderr)
print('unit', p.returncode, p.stdout[:500], p.stderr[:400], flush=True)
assert p.returncode == 0
