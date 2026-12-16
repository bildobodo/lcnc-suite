"""scripts/merge_development.py — no push into development without the merge
gate's PASS and a green GitHub run, both for the exact commit.

A temp repository with its own bare origin and a stub `gh`. Run:
  python3 -m pytest scripts/test_merge_development.py
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent / "merge_development.py"
URL = "https://example.invalid/run"


class Repo:
    def __init__(self, tmp: Path):
        self.tmp, self.work, self.origin = tmp, tmp / "work", tmp / "origin.git"
        (tmp / "bin").mkdir()
        self.env = {**os.environ, "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}",
                    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
                    **{f"GIT_{who}_{what}": "t@t" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}}
        self.git("init", "-q", "--bare", "-b", "development", str(self.origin), cwd=tmp)
        self.git("init", "-q", "-b", "development", str(self.work), cwd=tmp)
        (self.work / "scripts").mkdir()
        shutil.copy(SCRIPT, self.work / "scripts" / SCRIPT.name)
        self.git("add", "scripts")
        self.git("remote", "add", "origin", str(self.origin))
        self.base = self.commit("base")
        self.git("push", "-q", "origin", "development")
        self.head = self.commit("work")
        self.gate()
        self.ci([self.run_row()])

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.work, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, text):
        self.git("commit", "-q", "--allow-empty", "-m", text)
        return self.git("rev-parse", "HEAD")

    def gate(self, **change):
        record = {"kind": "merge", "verdict": "PASS", "head": self.head, "base": self.base, "uncommitted": 0,
                  "omitted": [], "checks": [{"name": "build", "status": "PASS"}], **change}
        (self.tmp / "gate.json").write_text(json.dumps(record))

    def run_row(self, **change):
        return {"headSha": self.head, "status": "completed", "conclusion": "success",
                "createdAt": "2026-12-16T18:00:00Z", "url": URL, **change}

    def ci(self, rows, code=0, meanwhile=()):
        """GitHub's answer; `meanwhile`: a git command run while it is asked."""
        gh = self.tmp / "bin" / "gh"
        gh.write_text("#!/usr/bin/env python3\nimport json, subprocess, sys\n"
                      f"{list(meanwhile)!r} and subprocess.run(['git', *{list(meanwhile)!r}], check=True, capture_output=True)\n"
                      f"open({str(self.tmp / 'gh.args')!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
                      f"print({(rows if isinstance(rows, str) else json.dumps(rows))!r}); sys.exit({code})\n")
        gh.chmod(0o755)

    def merge(self, *more, commit=None):
        return subprocess.run([sys.executable, "-I", "scripts/merge_development.py", commit or self.head,
                               "--gate", str(self.tmp / "gate.json"), *more],
                              cwd=self.work, env=self.env, capture_output=True, text=True, check=False)

    def development(self):
        return self.git("rev-parse", "refs/heads/development", cwd=self.origin)


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path)


def test_everything_holds(repo):
    r = repo.merge()
    assert (r.returncode, repo.development()) == (0, repo.base), "without --push nothing moves"
    args = json.loads((repo.tmp / "gh.args").read_text())
    assert args[args.index("--workflow") + 1] == "ci.yml" and args[args.index("--commit") + 1] == repo.head
    r = repo.merge("--push")
    assert (r.returncode, repo.development()) == (0, repo.head), r.stdout


def refused(repo, *says):
    r = repo.merge("--push")
    assert (r.returncode, repo.development()) == (1, repo.base), r.stdout
    for text in says:
        assert text in r.stdout


@pytest.mark.parametrize("change", [
    {"kind": "round"}, {"verdict": "FAIL"}, {"head": "0" * 40}, {"base": "0" * 40}, {"uncommitted": 1},
    {"omitted": [{"check": "backend", "reason": "not selected"}]}, {"omitted": None},
    {"checks": []}, {"checks": None}, {"checks": [{"name": "build", "status": "PASS"}, {"name": "probe", "status": "FAIL"}]}])
def test_another_gate_is_no_proof(repo, change):
    repo.gate(**change)
    refused(repo, "gate: ")


def test_a_gate_record_that_cannot_be_read(repo):
    (repo.tmp / "gate.json").write_text("{")
    refused(repo, "gate: the gate record was not read")
    (repo.tmp / "gate.json").unlink()
    refused(repo, "gate: the gate record was not read")


@pytest.mark.parametrize("rows,says", [
    ([], "no CI run"),
    ([{"headSha": "0" * 40}], "no CI run"),
    ([{"conclusion": "failure"}], "ended failure"),
    ([{"conclusion": "cancelled"}], "ended cancelled"),
    ([{"status": "in_progress", "conclusion": ""}], "is in_progress"),
    ([{"createdAt": "2026-12-16T18:00:00Z"}, {"conclusion": "failure", "createdAt": "2026-12-16T19:00:00Z"}], "ended failure"),
])
def test_no_green_run_for_this_commit(repo, rows, says):
    repo.ci([repo.run_row(**row) for row in rows])
    refused(repo, f"ci: {'the CI run ' if 'no' not in says[:2] else ''}{says}")


def test_the_newest_run_decides_in_any_order(repo):
    repo.ci([repo.run_row(createdAt="2026-12-16T19:00:00Z"), repo.run_row(conclusion="failure")])
    assert repo.merge().returncode == 0


@pytest.mark.parametrize("other", [{"conclusion": "failure"}, {"status": "in_progress", "conclusion": ""}])
def test_of_two_newest_runs_none_may_be_red_or_running(repo, other):
    """Codex R701 MT-I152: one second, two runs — the list's order decided."""
    rows = [repo.run_row(), repo.run_row(**other)]
    for order in (rows, rows[::-1]):
        repo.ci(order)
        refused(repo, "ci: the CI run ")
    repo.ci([repo.run_row(), repo.run_row()])
    assert repo.merge().returncode == 0


@pytest.mark.parametrize("answer,code", [("no network", 1), ("no json", 0), ('{"a": 1}', 0)])
def test_github_unread_is_no_proof(repo, answer, code):
    repo.ci(answer, code)
    refused(repo, "ci: ")


def test_development_moved_meanwhile(repo):
    repo.git("checkout", "-q", "-b", "other", repo.base)
    other = repo.commit("another merge")
    repo.git("push", "-q", "origin", "other:development")
    r = repo.merge("--push")
    assert (r.returncode, repo.development()) == (1, other)
    assert "ff: " in r.stdout and "gate: the gate record's base" in r.stdout


@pytest.mark.parametrize("moved", ["on", "away"])
def test_the_push_goes_onto_the_checked_tip_only(repo, moved):
    """Codex R701 MT-I151: development moved after the fetch, to a commit the
    candidate contains — a plain push took it, with a gate from another base."""
    middle, repo.head = repo.head, repo.commit("next")
    repo.gate()
    ref = "refs/heads/development"
    repo.ci([repo.run_row()], meanwhile=("push", "-q", "origin", f"{middle}:{ref}") if moved == "on"
            else ("--git-dir", str(repo.origin), "update-ref", "-d", ref))
    r = repo.merge("--push")
    assert r.returncode == 1 and "NOT MERGED — push: " in r.stdout, r.stdout + r.stderr
    left = repo.git("for-each-ref", "--format=%(objectname)", ref, cwd=repo.origin)
    assert left == (middle if moved == "on" else "")


def test_only_a_commits_full_name(repo):
    for name in (repo.head[:12], "development", "HEAD"):
        assert repo.merge("--push", commit=name).returncode == 2
    assert repo.merge("--push", commit="f" * 40).returncode == 1
    assert repo.development() == repo.base
