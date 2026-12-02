#!/usr/bin/env python3
"""R574: pinned tools, synthetic gateway, real /tmp permissions.
No service, shared lock, network or machine. The interpreter probe only
imports the return reader's dependencies and stops BEFORE its first IO.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace

HEAD = "c94a28d1cab2f2e0ed61f8dcd44412fff8a917b0"
ap = argparse.ArgumentParser()
ap.add_argument("--repo", default="/home/cnc/lcnc-suite")
ap.add_argument("--out", required=True)
args = ap.parse_args()
root = Path(tempfile.mkdtemp(prefix="codex-r574-probes-", dir="/tmp"))
for name in ("checks_guided.py", "guided_report.py", "guided_clock.py", "checks_report.py"):
    group = "checks-natives" if name == "checks_report.py" else "checks-guided"
    src = f"docs/reviews/maschinentag.{group}.{name}"
    (root / name).write_bytes(subprocess.check_output(["git", "-C", args.repo, "show", f"{HEAD}:{src}"]))
support = root / "test_support"
support.mkdir()
(support / "__init__.py").touch()
for name in ("system_host.py", "live_target.py"):
    (support / name).write_bytes(subprocess.check_output([
        "git", "-C", args.repo, "show", f"{HEAD}:scripts/test_support/{name}"]))
sys.path.insert(0, str(root))
import checks_report  # pin before guided_report inserts an external directory
import checks_guided as cg

out = root / "hook-run"
out.mkdir()
want = cg.hook_argv(out)
py = want[0]
system = "/usr/bin/python3"
forms = {
    "correct_venv": (py, want),
    "bin_true": ("/bin/true", ["/bin/true", *want[1:]]),
    "python_c_pass": (py, [py, "-c", "pass", *want[2:]]),
    "duplicate_from": (py, [*want, "--from", str(root / "wrong/pre.json")]),
    "path_bin_true_argv_python": ("/bin/true", want),
    "python_c_same_length": (py, [py, "-c", *want[2:]]),
    "system_python_both": (system, [system, *want[1:]]),
    "system_python_argv_only": (py, [system, *want[1:]]),
    "system_python_path_only": (system, want),
}
result = {"head": HEAD, "hooks": {}, "interpreter_probe": {}}
for name, (exe, argv) in forms.items():
    props = {"InvocationID": "inv", "ExecStopPost":
             "{ path=" + exe + " ; argv[]=" + " ".join(argv) + " ; ignore_errors=no ; }"}
    try:
        cg.verify_return_hook(out, {"INVOCATION_ID": "inv"}, show=lambda _: props,
                              cgroup_text="0::/user.slice/checks-guided.service\n")
        admitted = True
    except cg.Refused:
        admitted = False
    result["hooks"][name] = admitted
assert result["hooks"]["correct_venv"]
assert all(not result["hooks"][n] for n in (
    "bin_true", "python_c_pass", "duplicate_from", "path_bin_true_argv_python", "python_c_same_length"))
assert all(result["hooks"][n] for n in (
    "system_python_both", "system_python_argv_only", "system_python_path_only"))
result["same_binary_realpath"] = os.path.realpath(py) == os.path.realpath(system)
code = '''import sys, json
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
from test_support.system_host import SystemHost
class BeforeIO(Exception): pass
def stop(): raise BeforeIO("stopped before reading any INI or connecting")
r = {"prefix": sys.prefix, "executable": sys.executable}
try:
    SystemHost.lan_trip(SimpleNamespace(gateway_ini=stop))
except BeforeIO:
    r["result"] = "dependencies present; stopped before IO"
except Exception as e:
    r.update(result=type(e).__name__, error=str(e))
print(json.dumps(r))
'''
for name, executable in (("venv", py), ("system", system)):
    cp = subprocess.run([executable, "-I", "-c", code, str(root)],
                        capture_output=True, text=True, check=True)
    result["interpreter_probe"][name] = json.loads(cp.stdout)
assert result["interpreter_probe"]["venv"]["result"].startswith("dependencies present")
assert result["interpreter_probe"]["system"]["result"] == "ModuleNotFoundError"

programs = root / "programs"
programs.mkdir()
space = cg.FixtureSpace(programs, "own", "G0 X1\nM2\n")
a, b = space.publish(), space.publish()
original = Path(a["path"]).read_bytes()
denied = []
for name, act in (
    ("rename", lambda: Path(b["path"]).rename(space.root / "moved.ngc")),
    ("unlink", lambda: Path(b["path"]).unlink()),
    ("create", lambda: (space.root / "foreign.ngc").write_text("M2\n")),
    ("symlink", lambda: (space.root / "link.ngc").symlink_to(a["path"])),
):
    try:
        act()
    except PermissionError:
        denied.append(name)
assert denied == ["rename", "unlink", "create", "symlink"]
assert Path(a["path"]).read_bytes() == original and a["path"] != b["path"]
space.verify(b["name"])
result["frozen_space"] = {"denied": denied, "own_old_bytes_unchanged": True,
                          "distinct_publications": True, "close": space.close(),
                          "both_still_present": all(Path(p["path"]).is_file() for p in (a, b))}

# The expressly proposed Q-G11 boundary, WITHOUT chmod: exchange the
# directory NAME after verification, at the load command's pathname open.
space = cg.FixtureSpace(programs, "boundary", "G0 X1\nM2\n")
rec = space.publish()
gw = SimpleNamespace(preview_origin=None)
loads = []
def send(cmd, **kw):
    assert cmd == "load_file"
    space.root.rename(programs / "moved-frozen")
    space.root.mkdir()
    Path(kw["path"]).write_text("(foreign)\nG0 X99\nM2\n")
    data = Path(kw["path"]).read_bytes()
    loads.append(data.decode())
    gw.preview_origin = {"file": kw["path"], "source": hashlib.sha256(data).hexdigest()}
sess = SimpleNamespace(gw=gw, armed_for=lambda fn: fn(), send=send)
continued_to_start = False
try:
    cg.load_fixture(sess, rec, verify=lambda: space.verify(rec["name"]))
    continued_to_start = True
except cg.Breach as e:
    refusal = str(e)
assert not continued_to_start and len(loads) == 1
foreign = Path(rec["path"]).read_bytes()
closed = space.close()
assert Path(rec["path"]).read_bytes() == foreign
result["q_g11_boundary"] = {"chmod_used": False, "content_at_load": loads,
                            "outcome": refusal, "continued_to_start": continued_to_start,
                            "foreign_untouched_by_close": True, "close": closed}

# Replacement already visible at verify is refused BEFORE the load.
space = cg.FixtureSpace(programs, "precheck", "M2\n")
rec = space.publish()
space.root.rename(programs / "precheck-moved")
space.root.mkdir()
try:
    space.verify(rec["name"])
except cg.Refused as e:
    first = str(e)
try:
    space.publish()
except cg.Refused as e:
    second = str(e)
assert first == second
result["precheck_replacement"] = {"refusal": first, "permanent": True, "close": space.close()}

Path(args.out).write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
print(json.dumps({"hooks": result["hooks"], "interpreter_probe": result["interpreter_probe"],
                  "frozen_operations_denied": denied, "boundary_stops_before_start": not continued_to_start}, indent=2))
