#!/usr/bin/env python3
"""Merge into development: the proofs that are machine-readable, read at the
EXACT commit, then one fast-forward push.

    python3 -I scripts/merge_development.py <full commit> --gate <record.json>
    python3 -I scripts/merge_development.py <full commit> --gate <record.json> --push

Without --push it only says what holds. The push happens when ALL of it does:
  gate  the record is a merge gate's PASS for this commit from the tip of
        origin/development, every check in it PASS;
  ci    the newest GitHub run of the CI workflow for this commit is completed
        and green. Until 2026-12-16 nobody had to read it: 31 pushes in a row
        were red, main's among them (docs/decisions.md);
  ff    the tip of origin/development is an ancestor — and still the tip when
        the push arrives.
A state that cannot be read is no proof. The two reviews (Codex, Fable) are
read by whoever merges. It knows no other branch: main is the operator's.

CI runs on a push to harden/** — push the candidate there first.
Exit codes: 0 all hold (pushed with --push), 1 something does not, 2 usage.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRANCH = "development"
WORKFLOW = "ci.yml"


def out(cmd: list[str]) -> str:
    """The command's output — or RuntimeError with what it said."""
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=120, check=False)
    if r.returncode:
        raise RuntimeError(f"{' '.join(cmd[:3])}: exit {r.returncode}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout.strip()


def gate_refusal(record: object, sha: str, tip: str) -> str | None:
    """Why this gate record is no proof for `sha` on top of `tip`."""
    if not isinstance(record, dict):
        return "the gate record is no object"
    for key, want in (("kind", "merge"), ("verdict", "PASS"), ("head", sha), ("base", tip), ("uncommitted", 0),
                      ("omitted", [])):
        if record.get(key) != want:
            return f"the gate record's {key} is {record.get(key)!r}, not {want!r}"
    checks = record.get("checks")
    if not isinstance(checks, list) or not checks:
        return "the gate record names no check"
    red = [str(c.get("name")) for c in checks if c.get("status") != "PASS"]
    return f"not PASS in the gate record: {', '.join(red)}" if red else None


def ci_refusal(runs: object, sha: str) -> str | None:
    """Why GitHub's runs are no proof for `sha`: the NEWEST one decides — a
    green run before a red one proves nothing about now. Several of one
    second are all the newest: none of them may be red or still running
    (Codex R701 MT-I152: the order of the list decided)."""
    if not isinstance(runs, list):
        return "GitHub's answer is no list of runs"
    mine = [r for r in runs if r.get("headSha") == sha]
    if not mine:
        return "no CI run for this commit (push it to harden/<name>)"
    last = max(r["createdAt"] for r in mine)
    for run in (r for r in mine if r["createdAt"] == last):
        if run.get("status") != "completed":
            return f"the CI run is {run.get('status')}: {run.get('url')}"
        if run.get("conclusion") != "success":
            return f"the CI run ended {run.get('conclusion')}: {run.get('url')}"
    return None


def refusals(sha: str, gate: Path) -> tuple[str, list[str]]:
    """The tip of origin/development everything was read against, and
    everything that does not hold, each read on its own."""
    found: list[str] = []
    try:
        out(["git", "fetch", "--quiet", "origin", f"+refs/heads/{BRANCH}:refs/remotes/origin/{BRANCH}"])
        tip = out(["git", "rev-parse", f"refs/remotes/origin/{BRANCH}"])
        if out(["git", "rev-parse", f"{sha}^{{commit}}"]) != sha:
            found.append("ff: the name is no commit's full one")
        elif subprocess.run(["git", "merge-base", "--is-ancestor", tip, sha], cwd=ROOT, check=False).returncode:
            found.append(f"ff: origin/{BRANCH} ({tip[:8]}) is no ancestor: rebase or merge it in, then gate again")
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        return "", [f"ff: {e}"]
    try:
        why = gate_refusal(json.loads(gate.read_text()), sha, tip)
    except (OSError, ValueError) as e:
        why = f"the gate record was not read: {e}"
    if why:
        found.append(f"gate: {why}")
    try:
        why = ci_refusal(json.loads(out(["gh", "run", "list", "--workflow", WORKFLOW, "--commit", sha, "--limit", "20",
                                         "--json", "headSha,status,conclusion,createdAt,url"])), sha)
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
        why = f"GitHub's runs were not read: {e}"
    if why:
        found.append(f"ci: {why}")
    return tip, found


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("commit", help="the full commit name (40 characters)")
    ap.add_argument("--gate", type=Path, required=True, help="the merge gate's record")
    ap.add_argument("--push", action="store_true", help=f"fast-forward origin/{BRANCH} when everything holds")
    a = ap.parse_args(argv)
    if not re.fullmatch(r"[0-9a-f]{40}", a.commit):
        ap.error("the commit must be its full name: an abbreviation or a branch can mean another one tomorrow")
    tip, found = refusals(a.commit, a.gate)
    for line in found:
        print(f"NOT MERGED — {line}")
    if found:
        return 1
    if not a.push:
        print(f"{a.commit[:8]} may go to {BRANCH}: gate, ci and ff hold (--push does it)")
        return 0
    # The lease is the CHECKED tip, never a force of anything: the ref moves
    # only from exactly the commit the gate merged onto and the ancestor check
    # read — moved on or deleted meanwhile, git refuses (Codex R701 MT-I151: a
    # plain push took any other tip the commit happened to contain).
    ref = f"refs/heads/{BRANCH}"
    try:
        out(["git", "push", f"--force-with-lease={ref}:{tip}", "origin", f"{a.commit}:{ref}"])
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        print(f"NOT MERGED — push: {e}")
        return 1
    print(f"{BRANCH} is {a.commit}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
