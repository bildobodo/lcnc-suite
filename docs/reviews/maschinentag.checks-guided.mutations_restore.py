"""R571 MT571-02 mutations of restore_lan / system_host (in the v6 worktree),
each IN PLACE, its guard run, the file restored. Every line must read RED.
    python3 mutations_restore.py   (cwd irrelevant; WT fixed below)"""
import subprocess
from pathlib import Path

WT = Path("/home/cnc/lcnc-suite-guided")
RL = WT / "scripts/test_support/restore_lan.py"; SH = WT / "scripts/test_support/system_host.py"
PY = "/home/cnc/lcnc-suite-checks/lcnc-gateway/.venv/bin/python3"
GUARD = ([PY, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "test_native_stage.py", "-k", "r571"], WT / "scripts")
MUTS = [
    ("R1 the environment not compared", RL, [("        if env_live != env_rec:", "        if False:")]),
    ("R2 the working directory not compared", RL, [('        if live.get("WorkingDirectory", "") != spec.get("WorkingDirectory", ""):', "        if False:")]),
    ("R3 the serving mode not compared", RL, [('    if "serving" in pre:\n        mode = host.serving_mode()', '    if False:\n        mode = host.serving_mode()')]),
    ("R4 an unreadable unit view passes", RL, [('            reasons.append(f"{name}: its unit could not be read ({type(e).__name__})")\n            continue', "            continue")]),
    ("R5 an unread serving mode at the return passes", RL, [("        if mode is None:\n            reasons.append", "        if False:\n            reasons.append")]),
    ("R6 the record takes an unread serving mode", RL, [("    if serving is None:\n        raise TakeOverRefused", "    if False:\n        raise TakeOverRefused")]),
    ("R7 a reason prints the environment value", RL, [('            keys = sorted({e.split("=", 1)[0] for e in env_live ^ env_rec})', "            keys = sorted(env_live ^ env_rec)")]),
    ("R8 any 404 is dev", SH, [('    if status == 404 and content_type.startswith("application/json"):', "    if status == 404:")]),
    ("R9 a page without its bundle is production", SH, [('        return f"production:{m.group(1)}" if m else None', '        return f"production:{m.group(1)}" if m else "production:?"')]),
    ("R10 an old record compared (or the note dropped)", RL, [('    out["serving"] = pre["serving"] if "serving" in pre else "not compared: the record has no serving mode (older code)"', '    out["serving"] = pre.get("serving")')]),
]
for name, path, edits in MUTS:
    src = path.read_text()
    if any(src.count(o) != 1 for o, _ in edits):
        print(f"{'NOT APPLIED':12} {name}", flush=True)
        continue
    mut = src
    for o, n in edits:
        mut = mut.replace(o, n)
    path.write_text(mut)
    try:
        r = subprocess.run(GUARD[0], cwd=GUARD[1], capture_output=True, text=True, timeout=600,
                           env={"PYTHONDONTWRITEBYTECODE": "1", "PATH": "/usr/bin:/bin", "HOME": "/home/cnc"})
        print(f"{'RED' if r.returncode else 'GREEN (!)':12} {name}", flush=True)
    finally:
        path.write_text(src)
