#!/usr/bin/env python3
"""R573 counterexamples at the pinned head; only /tmp and synthetic clocks.
Use the gateway venv Python (pytest is imported by the test-world helper).
No real systemd, heavy lock, LinuxCNC or network calls.
"""
import argparse
import json
import os
import pathlib
import subprocess
import sys
import tempfile

HEAD = "cdf9c189d0454b912a74e65e5b7dc81eaf4e3968"
ap = argparse.ArgumentParser()
ap.add_argument("--repo", default="/home/cnc/lcnc-suite")
ap.add_argument("--out", required=True)
args = ap.parse_args()
root = pathlib.Path(tempfile.mkdtemp(prefix="codex-r573-", dir="/tmp"))
for name in ("checks_guided.py", "test_checks_guided.py", "guided_report.py", "guided_clock.py", "checks_report.py", "checks_native.py"):
    group = "checks-natives" if name in ("checks_report.py", "checks_native.py") else "checks-guided"
    path = f"docs/reviews/maschinentag.{group}.{name}"
    (root / name).write_bytes(subprocess.check_output(["git", "-C", args.repo, "show", f"{HEAD}:{path}"]))
sys.path.insert(0, str(root))
import checks_guided as cg
import test_checks_guided as test
import guided_report as gr

result = {"head": HEAD, "synthetic": True, "preopen_controls": {}}
for case in ("own", "edited", "symlink"):
    work = root / case
    work.mkdir()
    w, gw, sess, prog = test._renew_world(work)
    p = pathlib.Path(sess.fixture["path"])
    foreign = work / "operator.ngc"
    foreign.write_text("(operator)\nM2\n")
    if case == "edited":
        p.write_text(foreign.read_text())
    elif case == "symlink":
        p.unlink()
        p.symlink_to(foreign)
    renewal = sess.ensure_check("idle")
    result["preopen_controls"][case] = {
        "outcome": renewal["outcome"], "load_count": sum(c == "load_file" for c, _ in gw.requests),
        "removal": cg.remove_fixture(sess.fixture), "foreign_unchanged": foreign.read_text() == "(operator)\nM2\n",
    }
assert result["preopen_controls"]["own"]["load_count"] == 1
assert result["preopen_controls"]["edited"]["load_count"] == 0
assert result["preopen_controls"]["symlink"]["load_count"] == 0

# Swap the pathname after the fd ownership proof, immediately before writing.
# The old fd is still written correctly; the later load_file uses the NEW path.
work = root / "after-open"
work.mkdir()
w, gw, sess, prog = test._renew_world(work)
p = pathlib.Path(sess.fixture["path"])
moved = work / "opened-own-file.ngc"
write, load, request = cg._write_all, cg.load_fixture, gw.request
loads = []
def swap_then_write(fd, data):
    p.rename(moved)
    p.write_text("(operator)\nG0 X99\nM2\n")
    return write(fd, data)
def observe_load(cmd, **kw):
    if cmd == "load_file":
        loads.append(pathlib.Path(kw["path"]).read_text())
    return request(cmd, **kw)
cg._write_all = swap_then_write
cg.load_fixture = lambda s, rec, **kw: load(s, rec, timeout=5, **kw)
gw.request = observe_load
try:
    sess.ensure_check("idle")
    eventual = "returned"
except cg.Refused as e:
    eventual = str(e)
finally:
    cg._write_all, cg.load_fixture = write, load
result["postopen_swap"] = {"load_count": len(loads), "content_at_load_command": loads,
                           "eventual_result": eventual, "opened_file_after": moved.read_text(),
                           "replacement_after": p.read_text()}
assert loads == ["(operator)\nG0 X99\nM2\n"]
assert "not the fixture" in eventual

# Deterministically exercise the explicitly mentioned lstat -> unlink window.
work = root / "unlink"
work.mkdir()
src = work / "source.ngc"
src.write_text("M2\n")
rec = cg.place_fixture(work, src)
p = pathlib.Path(rec["path"])
original_unlink = pathlib.Path.unlink
def swap_before_unlink(self, *a, **kw):
    if self == p:
        self.rename(work / "original.ngc")
        self.write_text("(operator replacement)\nM2\n")
    return original_unlink(self, *a, **kw)
pathlib.Path.unlink = swap_before_unlink
try:
    outcome = cg.remove_fixture(rec)
finally:
    pathlib.Path.unlink = original_unlink
result["unlink_swap"] = {"outcome": outcome, "replacement_deleted": not p.exists(),
                         "original_still_present": (work / "original.ngc").exists()}
assert result["unlink_swap"]["replacement_deleted"] and outcome == "removed"

# A directory fd does not turn unlink into a compare-and-remove by file inode.
work = root / "dirfd"
work.mkdir()
(work / "fixture.ngc").write_text("own\n")
dfd = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
try:
    before = os.stat("fixture.ngc", dir_fd=dfd, follow_symlinks=False)
    (work / "fixture.ngc").rename(work / "original.ngc")
    (work / "fixture.ngc").write_text("foreign\n")
    different = os.stat("fixture.ngc", dir_fd=dfd).st_ino != before.st_ino
    os.unlink("fixture.ngc", dir_fd=dfd)
finally:
    os.close(dfd)
result["unlink_dirfd"] = {"identity_changed": different, "replacement_deleted": not (work / "fixture.ngc").exists()}
assert result["unlink_dirfd"] == {"identity_changed": True, "replacement_deleted": True}

# All these hooks contain the right strings; only the control EXECUTES them.
out = root / "hook-run"
out.mkdir()
py = str(cg.WT / "lcnc-gateway/.venv/bin/python3")
script = str(cg.WT / "scripts/test_support/restore_lan.py")
correct = [py, "-I", script, "--from", str(out / "pre.json"), "--out", str(out / "restore-post.json")]
hooks = {
    "control": (py, correct),
    "true_executable": ("/bin/true", ["/bin/true", *correct[1:]]),
    "python_command_instead_of_script": (py, [py, "-c", "pass", *correct[2:]]),
    "duplicate_from": (py, [*correct, "--from", str(root / "other-run/pre.json")]),
    "path_differs_from_argv0": ("/bin/true", correct),
}
result["hooks"] = {}
for name, (exe, argv) in hooks.items():
    view = {"Id": "checks-guided.service", "InvocationID": "inv",
            "ExecStopPost": "{ path=" + exe + " ; argv[]=" + " ".join(argv) + " ; ignore_errors=no ; }"}
    try:
        admitted = cg.verify_return_hook(out, {"INVOCATION_ID": "inv"}, show=lambda _: view, cgroup_text=test.CG_UNIT)
    except cg.Refused as e:
        admitted = {"refused": str(e)}
    result["hooks"][name] = {"admitted": "unit" in admitted}
assert all(v["admitted"] for v in result["hooks"].values())
# Execute ONLY the harmless /bin/true counterexample, never any restore command.
done = subprocess.run(hooks["true_executable"][1], check=True)
result["hooks"]["true_executable"].update(exit=done.returncode, restore_record_created=(out / "restore-post.json").exists())

result["isolation"] = {}
for case, iso in (("unchanged", []), ("unknown", None), ("changes", ["macros changed", "nc_files changed", "config changed"])):
    work = root / ("isolation-" + case)
    work.mkdir()
    (work / "trace.ndjson").write_text("")
    (work / "session.json").write_text(json.dumps({"steps": []}))
    (work / "take.json").write_text(json.dumps({"restore": {"outcome": "complete", "isolation": iso}}))
    result["isolation"][case] = gr.report(work)["summary"]
assert "expected" not in result["isolation"]["changes"]["isolation"]

pathlib.Path(args.out).write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
print(json.dumps(result, indent=2, ensure_ascii=False))
