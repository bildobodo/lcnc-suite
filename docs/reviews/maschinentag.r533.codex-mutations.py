"""Review-only mutations in an explicitly supplied disposable archive."""
import json
from pathlib import Path
import subprocess
import sys

root = Path(sys.argv[1]).resolve()
assert root == Path('/tmp/codex-r533-review')
src = root / 'lcnc-gateway/gateway.py'
original = src.read_text()
cases = [
    ('skip-coordinate-booking',
     '            _coord_book_begin(conn, command, coord_job, coord_own)   # before the effect (F-G5X v2 §2.2)',
     '            pass   # R533 mutant: lost coordinate booking at integration',
     'coordinate_booking_inside_fence'),
    ('lose-fence-release',
     '                _calc_gen.fence_release(start_ctx.token)',
     '                pass  # R533 mutant: lost release including coordinate-booking exceptions',
     'releases_its_fence'),
    ('read-after-unchecked',
     '    if unchecked:\n        _trace.emit("coord.start_read_skipped", why=why, by="unchecked consent")',
     '    if False:\n        _trace.emit("coord.start_read_skipped", why=why, by="unchecked consent")',
     'failed_slot_then_consent'),
]
results = []
try:
    for name, old, new, selection in cases:
        assert original.count(old) == 1, name
        src.write_text(original.replace(old, new))
        proc = subprocess.run([sys.executable, '-B', '-m', 'pytest', '--override-ini', 'addopts=', '-q',
                               '-p', 'conftest', '-p', 'no:cacheprovider', 'test_codex_r533.py', '-k', selection],
                              cwd=src.parent, text=True, capture_output=True, timeout=45)
        (root / f'mutant-{name}.txt').write_text(proc.stdout + proc.stderr)
        results.append({'name': name, 'selection': selection, 'returncode': proc.returncode,
                        'red': proc.returncode == 1})
        src.write_text(original)
finally:
    src.write_text(original)
(root / 'mutations.json').write_text(json.dumps(results, indent=2) + '\n')
print(json.dumps(results, indent=2))
assert all(r['red'] for r in results)
