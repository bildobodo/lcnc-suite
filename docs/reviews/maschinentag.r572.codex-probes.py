#!/usr/bin/env python3
"""R572 offline counterexamples. Reads pinned Git sources, writes only /tmp.
Run with the gateway venv Python (pytest is used by the test world's module).
No actual units, LinuxCNC, network, or shared heavy lock are touched.
"""
import argparse
import contextlib
import json
import pathlib
import subprocess
import sys
import tempfile

HEAD = "8f74a657bedd16b15bf3426bf3cec175663bc8fe"
ap = argparse.ArgumentParser()
ap.add_argument("--repo", default="/home/cnc/lcnc-suite")
ap.add_argument("--out", required=True)
args = ap.parse_args()
root = pathlib.Path(tempfile.mkdtemp(prefix="codex-r572-probes-", dir="/tmp"))
for name in ("checks_guided.py", "test_checks_guided.py", "guided_report.py", "guided_clock.py", "checks_report.py", "checks_native.py"):
    group = "checks-natives" if name in ("checks_report.py", "checks_native.py") else "checks-guided"
    path = f"docs/reviews/maschinentag.{group}.{name}"
    (root / name).write_bytes(subprocess.check_output(["git", "-C", args.repo, "show", f"{HEAD}:{path}"]))
sys.path.insert(0, str(root))
import checks_guided as cg
import test_checks_guided as test
import guided_report as gr

results = {"head": HEAD, "synthetic": True, "fixture": {}}
for case in ("control", "edited", "symlink"):
    work = root / case
    work.mkdir()
    w, gw, sess, prog = test._renew_world(work)
    fixture = pathlib.Path(sess.fixture["path"])
    foreign = work / "operator.ngc"
    foreign.write_text("(operator content)\nG0 X999\nM2\n")
    if case == "edited":
        fixture.write_text(foreign.read_text())
    elif case == "symlink":
        fixture.unlink()
        fixture.symlink_to(foreign)
    before = fixture.read_text()
    outcome = sess.ensure_check("idle")
    after = fixture.read_text()
    removed = cg.remove_fixture(sess.fixture)
    results["fixture"][case] = {
        "outcome": outcome["outcome"], "before": before, "after": after,
        "load_count": sum(c == "load_file" for c, _ in gw.requests),
        "removal": removed, "exists_after_removal": fixture.exists(),
        "foreign_after": foreign.read_text() if case == "symlink" else None,
    }
assert results["fixture"]["control"]["removal"] == "removed"
assert results["fixture"]["edited"]["load_count"] == 1
assert results["fixture"]["edited"]["removal"] == "removed"
assert results["fixture"]["symlink"]["foreign_after"].startswith("(checks-guided renewal 1)")

# A unit without a return hook must not get past pre-admission. Intercept
# BEFORE any host view is read or a take is created. A fake context manager
# substitutes the heavy lock; it never opens its real file.
sys.path.insert(0, str(cg.WT / "scripts"))
from test_support import heavy_lock as heavy
class ReachedPreconditions(Exception):
    pass
def intercepted(*_a):
    raise ReachedPreconditions()
@contextlib.contextmanager
def no_lock(*_a, **_kw):
    yield
saved_pre, saved_lock = cg.preconditions, heavy.heavy_lock
cg.preconditions, heavy.heavy_lock = intercepted, no_lock
results["backstop_admission"] = {}
try:
    for case, env in (("no_unit", {}), ("invocation_only_no_hook", {"INVOCATION_ID": "00000000000000000000000000000001"})):
        command = ["session", "--candidate", HEAD, "--device", "D", "--program", str(root / "unused.ngc"),
                   "--out", str(root / ("admit-" + case)), "--declared-max-samples", "2000000000"]
        try:
            cg.main(command, env=env)
        except ReachedPreconditions:
            result = "reached preconditions; no return-hook inspection"
        except cg.Refused:
            result = "refused before preconditions"
        results["backstop_admission"][case] = result
finally:
    cg.preconditions, heavy.heavy_lock = saved_pre, saved_lock
assert results["backstop_admission"]["no_unit"].startswith("refused")
assert results["backstop_admission"]["invocation_only_no_hook"].startswith("reached")

# The report must not call arbitrary changed operator data "expected".
results["isolation"] = {}
for case, changed in (("control", []), ("settings", ["settings changed"]),
                      ("macros_and_programs", ["macros changed", "nc_files changed"]),
                      ("unclassified_config", ["config changed"])):
    work = root / ("report-" + case)
    work.mkdir()
    (work / "trace.ndjson").write_text("")
    (work / "session.json").write_text(json.dumps({"steps": [], "device": "D"}))
    (work / "take.json").write_text(json.dumps({"restore": {"outcome": "complete", "isolation": changed}}))
    results["isolation"][case] = gr.report(work)["summary"]["isolation"]
assert results["isolation"]["control"] == "unchanged"
assert "expected" in results["isolation"]["macros_and_programs"]

out = pathlib.Path(args.out)
out.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")
print(json.dumps(results, indent=2, ensure_ascii=False))
