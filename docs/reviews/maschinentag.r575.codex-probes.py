#!/usr/bin/env python3
"""R575: R574 hook forms at base/head and the two new mutations.
Synthetic systemd views only. No unit, lock, network or return executed.
All extracted source and scratch files stay under /tmp.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

BASE = "c94a28d1cab2f2e0ed61f8dcd44412fff8a917b0"
HEAD = "f294c77d651009b0ef3bc125618d02f99120a6a2"
ap = argparse.ArgumentParser()
ap.add_argument("--repo", default="/home/cnc/lcnc-suite")
ap.add_argument("--out", required=True)
a = ap.parse_args()
root = Path(tempfile.mkdtemp(prefix="codex-r575-forms-", dir="/tmp"))
old = "if len(argv) != len(want) or real(path) != real(want[0]) or real(argv[0]) != real(want[0]):"
new = "if len(argv) != len(want) or path != want[0] or argv[0] != want[0]:"
code = '''import contextlib, io, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import checks_report
import checks_guided as cg
out = Path(sys.argv[1]) / "run"
out.mkdir()
w = cg.hook_argv(out)
py, system = w[0], "/usr/bin/python3"
forms = {
 "correct_venv": (py, w),
 "bin_true": ("/bin/true", ["/bin/true", *w[1:]]),
 "python_c_pass": (py, [py, "-c", "pass", *w[2:]]),
 "duplicate_from": (py, [*w, "--from", str(out / "other.json")]),
 "path_bin_true_argv_python": ("/bin/true", w),
 "python_c_same_length": (py, [py, "-c", *w[2:]]),
 "system_python_both": (system, [system, *w[1:]]),
 "system_python_path_only": (system, w),
 "system_python_argv_only": (py, [system, *w[1:]]),
}
r = {}
for name, (exe, argv) in forms.items():
 props = {"InvocationID": "inv", "ExecStopPost":
          "{ path=" + exe + " ; argv[]=" + " ".join(argv) + " ; ignore_errors=no ; }"}
 try:
  cg.verify_return_hook(out, {"INVOCATION_ID": "inv"}, show=lambda _: props,
                        cgroup_text="0::/user.slice/checks-guided.service\\n")
  r[name] = True
 except cg.Refused:
  r[name] = False
printed = io.StringIO()
with contextlib.redirect_stdout(printed):
 cg.main(["prepare", "--candidate", "abc", "--out", str(out)])
assert "ExecStopPost=" + " ".join(w) + "'" in printed.getvalue()
print(json.dumps({"admitted": r, "prepare_matches": True,
                  "contract_pass": r["correct_venv"] and not any(v for k,v in r.items() if k != "correct_venv")}))
'''
results = {}
for version in ("base", "head", "H8_realpath", "H9_argv0_unchecked"):
    work = root / version
    work.mkdir()
    for name in ("checks_guided.py", "guided_report.py", "guided_clock.py", "checks_report.py"):
        group = "checks-natives" if name == "checks_report.py" else "checks-guided"
        rev = BASE if version == "base" else HEAD
        source = subprocess.check_output([
            "git", "-C", a.repo, "show", f"{rev}:docs/reviews/maschinentag.{group}.{name}"], text=True)
        if name == "checks_guided.py" and version.startswith("H"):
            assert source.count(new) == 1
            replacement = old if version == "H8_realpath" else "if len(argv) != len(want) or path != want[0]:"
            source = source.replace(new, replacement)
        (work / name).write_text(source)
    cp = subprocess.run([sys.executable, "-I", "-c", code, str(work)], capture_output=True,
                        text=True, check=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    results[version] = json.loads(cp.stdout)
assert results["head"]["contract_pass"]
assert not any(results[v]["contract_pass"] for v in ("base", "H8_realpath", "H9_argv0_unchecked"))
for name in ("system_python_both", "system_python_path_only", "system_python_argv_only"):
    assert results["base"]["admitted"][name] and not results["head"]["admitted"][name]
Path(a.out).write_text(json.dumps({"base": BASE, "head": HEAD, "results": results}, indent=2) + "\n")
print(json.dumps({v: r["contract_pass"] for v, r in results.items()}))
