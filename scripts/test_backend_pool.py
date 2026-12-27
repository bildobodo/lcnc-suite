"""scripts/backend_pool.py: several processes prove as much as one did. A part
that dies, hangs or runs short of a test is red — also when it ends with 0."""
import json
import os
import signal
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backend_pool as bp  # noqa: E402

POOL = Path(bp.__file__)
CONF = '[tool.pytest.ini_options]\naddopts = "-q --ignore=test_left_out.py"\ntestpaths = ["."]\n'
GOOD = {
    "test_a.py": "import pytest\n@pytest.mark.parametrize('n', [1, 2])\ndef test_n(n): pass\n@pytest.mark.skip\ndef test_not_now(): pass\n",
    "test_b.py": ("import unittest\nclass T(unittest.TestCase):\n"
                  "    def test_subs(self):\n        for i in range(3):\n            with self.subTest(i=i): self.assertTrue(i < 3)\n"
                  "    @unittest.skip('not here')\n    def test_skipped(self): pass\n"),
    "test_c.py": ("import pytest\ndef test_c(tmp_path): assert tmp_path.is_dir()\n"
                  "class TestIn:\n    @pytest.mark.parametrize('w', ['a[0]::b/c.py', 'ä\\x01 <&>'])\n    def test_w(self, w): pass\n"),
    "test_left_out.py": "def test_never(): assert False\n",
}


def tree(tmp_path: Path, **files: str) -> Path:
    gw = tmp_path / "gw"
    gw.mkdir()
    (gw / "pyproject.toml").write_text(CONF)
    for name, text in {**GOOD, **{f"{k}.py": v for k, v in files.items()}}.items():
        (gw / name).write_text(text)
    return gw


def command(gw: Path, out: Path, timeout: float = 60) -> list[str]:
    return [sys.executable, str(POOL), "--gateway", str(gw), "--out", str(out), "--suite", "run-7", "--workers", "3",
            "--timeout", str(timeout)]


def pool(gw: Path, out: Path, timeout: float = 60) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST")}
    r = subprocess.run(command(gw, out, timeout), capture_output=True, text=True, timeout=90, env=env)
    return r.returncode, r.stdout + r.stderr


def alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:
        return False


def test_every_test_runs_once_and_the_junit_is_one(tmp_path):
    rc, said = pool(tree(tmp_path), tmp_path / "out")
    assert rc == 0, said
    assert "3 parts, 8 tests, 2 skipped" in said
    suites = list(ET.parse(tmp_path / "out/backend.junit.xml").getroot().iter("testsuite"))
    assert [s.get("name") for s in suites] == ["run-7"]
    cases = {(c.get("classname"), c.get("name")) for c in suites[0].iter("testcase")}
    assert {("test_a", "test_n[1]"), ("test_a", "test_n[2]"), ("test_b.T", "test_skipped"), ("test_c", "test_c")} <= cases
    assert (suites[0].get("failures"), suites[0].get("errors"), suites[0].get("skipped")) == ("0", "0", "2")
    ran = [t for i in range(3) for t in json.loads((tmp_path / f"out/backend-parts/part{i}.json").read_text())["done"]]
    assert sorted(ran) == ["test_a.py::test_n[1]", "test_a.py::test_n[2]", "test_a.py::test_not_now", "test_b.py::T::test_skipped",
                           "test_b.py::T::test_subs", "test_c.py::TestIn::test_w[\\xe4\\x01 <&>]",
                           "test_c.py::TestIn::test_w[a[0]::b/c.py]", "test_c.py::test_c"]


@pytest.mark.parametrize("bad, word", [
    ("def test_x(): assert False\n", "FAILED test_x.py::test_x"),
    ("import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        with self.subTest(i=1): self.fail()\n", "SUBFAILED"),
    ("import pytest\n@pytest.fixture\ndef f():\n    yield\n    assert False\ndef test_x(f): pass\n", "ERROR test_x.py::test_x"),
    ("import nothing_of_that_name\n", "the list of tests was not collected"),
    # the process gone in the middle, and with 0
    ("import os\ndef test_x(): os._exit(0)\n", "it did not reach its end"),
    ("import os\ndef test_x(): os.kill(os.getpid(), 9)\n", "it did not reach its end"),
    # the rest of the part left out
    ("import pytest\ndef test_x(): pytest.exit('enough', returncode=0)\n", "ran to the end 0 times, expected 1"),
], ids=["fails", "subtest", "teardown", "import", "exit-0", "killed", "left"])
def test_a_part_that_is_not_whole_is_red(tmp_path, bad, word):
    rc, said = pool(tree(tmp_path, test_x=bad), tmp_path / "out")
    assert rc == 1, said
    assert word in said
    assert "FAIL (" in said.splitlines()[-1]


def test_a_part_without_its_end_leaves_no_junit_not_even_an_old_one(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "backend.junit.xml").write_text("<testsuites/>")
    rc, _ = pool(tree(tmp_path, test_x="import os\ndef test_x(): os._exit(0)\n"), out)
    assert rc == 1 and not (out / "backend.junit.xml").exists()


HANGS = ("import os, subprocess, time\nfrom pathlib import Path\n"
         "def test_x():\n    c = subprocess.Popen(['sleep', '300'])\n"
         "    Path({!r}).write_text(f'{{os.getpid()}} {{c.pid}}')\n    time.sleep(300)\n")


def test_a_part_that_hangs_ends_at_the_limit_with_what_it_started(tmp_path):
    pids = tmp_path / "pids"
    t0 = time.monotonic()
    rc, said = pool(tree(tmp_path, test_x=HANGS.format(str(pids))), tmp_path / "out", timeout=6)
    assert time.monotonic() - t0 < 25
    assert rc == 1 and "stopped at the time limit" in said, said
    assert not any(alive(int(p)) for p in pids.read_text().split())


@pytest.mark.parametrize("sig, code", [(signal.SIGTERM, 143), (signal.SIGHUP, 129), (signal.SIGKILL, -9)])
def test_the_pool_stopped_from_outside_leaves_no_part_running(tmp_path, sig, code):
    pids = tmp_path / "pids"
    p = subprocess.Popen(command(tree(tmp_path, test_x=HANGS.format(str(pids))), tmp_path / "out"),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        until = time.monotonic() + 30
        while not (pids.exists() and len(pids.read_text().split()) == 2) and time.monotonic() < until:
            time.sleep(0.05)
        p.send_signal(sig)
        assert p.wait(timeout=9) == code     # test_suite.py waits ten seconds
    finally:
        if p.poll() is None:
            p.kill()
    part, child = (int(q) for q in pids.read_text().split())
    if sig == signal.SIGKILL:       # no hand of the pool's: the part ends with it, what the part started does not
        until = time.monotonic() + 5
        while alive(part) and time.monotonic() < until:
            time.sleep(0.02)
        os.kill(child, signal.SIGKILL)
        assert not alive(part)
    else:
        assert not alive(part) and not alive(child)


A = {"ids": ["f::a", "f::b"], "done": ["f::a", "f::b"], "exit": 0}
B = {"ids": ["g::c"], "done": ["g::c"], "exit": 0}
WANT = {"ids": ["f::a", "f::b", "g::c"], "done": [], "exit": 0}


def test_the_judgement_of_a_whole_run():
    assert bp.judge(WANT, [A, B], [0, 0, 0]) == []


@pytest.mark.parametrize("want, parts, exits, word", [
    (WANT, [A, B], [0, 1, 0], "part 1: exit 1"),
    (WANT, [A, B], [0, None, 0], "part 1: stopped at the time limit"),
    (WANT, [A, None], [0, 0, 0], "part 1: no record"),
    (WANT, [A, {**B, "exit": 1}], [0, 0, 0], "recorded exit 1, ended with 0"),
    (WANT, [A, {**B, "done": []}], [0, 0, 0], "g::c: ran to the end 0 times"),
    (WANT, [A, {"ids": [], "done": [], "exit": 0}], [0, 0, 0], "g::c: collected 0 times"),
    (WANT, [A, {**B, "done": ["g::c", "g::c"]}], [0, 0, 0], "g::c: ran to the end 2 times"),
    (WANT, [A, A], [0, 0, 0], "f::a: collected 2 times"),
    (WANT, [A, {**B, "ids": ["g::c", "h::d"]}], [0, 0, 0], "h::d: collected 1 times, expected 0"),
    (None, [A, B], [0, 0, 0], "not collected"),
    ({**WANT, "exit": 2}, [A, B], [0, 0, 0], "not collected"),
    ({**WANT, "ids": []}, [A, B], [0, 0, 0], "not collected"),
    # the collecting process: its list was whole, its end was not (Codex R840 MT-I345)
    (WANT, [A, B], [0, 0, 17], "the list: exit 17"),
    (WANT, [A, B], [0, 0, None], "the list: stopped at the time limit"),
])
def test_the_judgement_names_what_is_missing(want, parts, exits, word):
    assert any(word in w for w in bp.judge(want, parts, exits))


def test_a_damaged_part_makes_no_junit(tmp_path):
    (tmp_path / "p.xml").write_text("<testsuites><testsuite")
    assert bp.one_junit([(tmp_path / "p.xml", "own", A)], "s", tmp_path / "d.xml") and not (tmp_path / "d.xml").exists()


CASE = '<testcase classname="f" name="{}"/>'


@pytest.mark.parametrize("name, tests, good", [
    ("own", ("a", "b"), True),
    ("another-run", ("a", "b"), False),
    ("own", ("a",), False),                 # one of the part's is missing
    ("own", ("a", "b", "other"), False),    # one ran elsewhere
    (None, (), False),
], ids=["its own", "another run's", "short", "a foreign test", "empty"])
def test_a_junit_is_taken_only_as_the_part_made_it(tmp_path, name, tests, good):
    """Codex R840 MT-I346: any readable file got this run's name."""
    p, d = tmp_path / "p.xml", tmp_path / "d.xml"
    p.write_text("<testsuites>" + (f'<testsuite name="{name}" tests="{len(tests)}">' + "".join(map(CASE.format, tests)) + "</testsuite>"
                                   if name else "") + "</testsuites>")
    assert (bp.one_junit([(p, "own", A)], "s", d) == [], d.exists()) == (good, good)
    assert bp.one_junit([(p, "own", None)], "s", tmp_path / "none.xml") and not (tmp_path / "none.xml").exists()


AFTER = """
import os, time
from pathlib import Path
def pytest_unconfigure(config):
    record = Path(os.environ["BACKEND_POOL_RECORD"])
    assert record.exists()      # written: what comes now comes behind it
    if config.option.collectonly == {collects}:
        {what}
"""


@pytest.mark.parametrize("collects, what, word", [
    (True, "os._exit(17)", "the list: exit 17"),
    (True, "time.sleep(60)", "the list: stopped at the time limit"),
    (False, "os._exit(17)", "part 0: exit 17"),
    (False, "record.with_suffix('.xml').write_text('<testsuites/>')", "not this part's own"),
])
def test_what_goes_wrong_behind_the_record_is_red(tmp_path, collects, what, word):
    gw = tree(tmp_path)
    (gw / "conftest.py").write_text(AFTER.format(collects=collects, what=what))
    rc, said = pool(gw, tmp_path / "out", timeout=8)
    assert rc == 1 and word in said, said
    assert (tmp_path / "out/backend.junit.xml").exists() == ("own" not in word)


def test_a_junit_that_was_not_made_makes_the_run_red(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bp, "one_junit", lambda *_a: ["part0.xml: not read"])
    before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        assert bp.run(tree(tmp_path), tmp_path / "out", 2, "s", 60) == 1
    finally:
        for s, h in before.items():
            signal.signal(s, h)
    assert "NOT COMPLETE: part0.xml: not read" in capsys.readouterr().out


def test_each_file_goes_to_one_part_and_the_long_ones_apart():
    files = bp.test_files(bp.GATEWAY)
    parts = bp.share(files, 5)
    assert sorted(f for p in parts for f in p) == files and parts == bp.share(files, 5)
    longest = sorted(bp.LONG_S, key=lambda f: -bp.LONG_S[f])[:5]
    assert sorted(sum(f in p for f in longest) for p in parts) == [1] * 5
    assert len(bp.share(["test_a.py"], 6)) == 1


def test_the_long_files_exist():
    assert set(bp.LONG_S) <= set(bp.test_files(bp.GATEWAY))
