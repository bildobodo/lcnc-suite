"""The gateway's notes: the C core's own checks (native/stallnote_check.c),
the build, and a gateway that has no notes (plan v7, M9 part 1)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import stallnote

HERE = Path(__file__).resolve().parent
CHECK = HERE / "native" / "stallnote_check.c"
CC = ["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-pthread"]
TSAN = ("-O1", "-g", "-fsanitize=thread")
ASAN = ("-O1", "-g", "-fsanitize=address,undefined")


@pytest.fixture(scope="module")
def check(tmp_path_factory):
    folder, built = tmp_path_factory.mktemp("stallnote"), {}

    def run(mode, *args, flags=("-O2",)):
        if flags not in built:
            built[flags] = folder / f"check{len(built)}"
            subprocess.run([*CC, *flags, "-o", str(built[flags]), str(CHECK)], check=True, timeout=120)
        return subprocess.run([str(built[flags]), mode, *args], capture_output=True, text=True, timeout=120)
    return run


@pytest.mark.parametrize("flags", [("-O2",), TSAN, ASAN], ids=["plain", "tsan", "asan"])
def test_the_core_holds(check, flags):
    """A full ring, a jammed pipe, a producer inside its note, the boundary of
    what was worked off (cases 4, 16, 18, 19, 20)."""
    r = check("cases", flags=flags)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize("flags", [("-O2",), TSAN, ASAN], ids=["plain", "tsan", "asan"])
def test_two_producers_at_speed_never_mix_a_record_or_a_stand(check, flags):   # 11
    r = check("race", "1.5", flags=flags)
    assert r.returncode == 0, r.stdout + r.stderr


def test_a_note_makes_no_system_call_and_no_page_fault(check):   # 12
    r = check("quiet")
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_system_call_check_sees_one(check):
    assert check("quiet-counter").returncode == -31   # SIGSYS


# -- the build ---------------------------------------------------------------

@pytest.fixture
def source(tmp_path):
    shutil.copy(stallnote.SOURCE, tmp_path / "stallnote.c")
    return tmp_path / "stallnote.c"


def test_a_changed_source_is_built_anew_and_the_old_library_goes(source):
    first = stallnote.build(source)
    assert first["ok"] and first["built"] and not stallnote.build(source)["built"]
    source.write_text(source.read_text() + "\n/* another */\n")
    second = stallnote.build(source)
    assert second["built"] and [str(p) for p in (source.parent / "build").iterdir()] == [second["path"]]


@pytest.mark.parametrize("compiler, source_text, why", [
    ("/no/such/cc", None, "not found: /no/such/cc"),
    ("", "this is no C\n", "error"),
])
def test_a_failed_build_says_why_and_leaves_nothing(source, compiler, source_text, why):
    if source_text:
        source.write_text(source_text)
    r = stallnote.build(source, compiler)
    assert not r["ok"] and why in r["why"] and not list((source.parent / "build").iterdir())


# -- a gateway without notes, and one whose notes fail ------------------------

def _python(code, **env):
    r = subprocess.run([sys.executable, "-c", code], cwd=HERE, capture_output=True, text=True, timeout=60,
                       env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **env})
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


CALLS = "stallnote.beat(True, 1, 2); stallnote.begin('mdi'); stallnote.end(stallnote.RETURNED)"


def test_importing_starts_nothing_and_the_calls_do_nothing():
    assert _python(f"import stallnote, os; {CALLS}; print(len(os.listdir('/proc/self/task')))") == "1"


@pytest.mark.parametrize("make, state, why", [
    ("None", "off", "no pipe"),
    ("''", "unavailable", "could not make the pipe"),
    ("'/no/such/pipe'", "unavailable", "No such file"),
    ("__file__", "unavailable", "Device not a stream"),
])
def test_without_a_pipe_it_says_so_and_the_calls_do_nothing(make, state, why):
    assert stallnote.build()["ok"]
    code = ("import stallnote; __file__ = stallnote.__file__\n"
            f"r = stallnote.start({make}, print); {CALLS}; print(r['state'], r['why'])")
    out = _python(code)
    assert out.startswith(state) and why in out


def test_without_the_library_it_says_so(tmp_path):
    code = ("import stallnote, pathlib\n"
            f"stallnote.library = lambda: pathlib.Path({str(tmp_path / 'none.so')!r})\n"
            f"r = stallnote.start('/x', print); {CALLS}; print(r)")
    assert _python(code) == "{'state': 'unavailable', 'why': 'stallnote is not built'}"


def test_a_note_that_fails_is_said_once_and_never_raised(tmp_path):
    assert stallnote.build()["ok"]
    pipe = tmp_path / "p"
    os.mkfifo(pipe)
    out = _python(f"import stallnote; r = stallnote.start({str(pipe)!r}, lambda w: print('FAILED', w[:13])); print(r['state'])\n"
                  f"stallnote.begin(7); stallnote.begin(7); {CALLS}")
    assert out.splitlines() == ["on", "FAILED AttributeErro"]


def test_a_forked_child_notes_nothing_and_the_parent_goes_on(tmp_path):
    """The rings are the parent's (MADV_DONTFORK): a note in a child would
    otherwise be a crash."""
    assert stallnote.build()["ok"]
    pipe = tmp_path / "p"
    os.mkfifo(pipe)
    code = f"""
import os, stallnote, time
fd = os.open({str(pipe)!r}, os.O_RDWR | os.O_NONBLOCK)
print(stallnote.start({str(pipe)!r}, print)["state"])
{CALLS}
pid = os.fork()
if pid == 0:
    {CALLS}
    os._exit(0)
print(os.waitpid(pid, 0)[1])
time.sleep(0.05)
os.read(fd, 65536)
{CALLS}
time.sleep(0.05)
import stall_logic as L
print(sorted({{(r.type, r.seq) for r in L.Frames().feed(os.read(fd, 65536)) if r.type != L.STAND}}))
"""
    assert _python(code).splitlines() == ["on", "0", "[(1, 2), (2, 3), (3, 4)]"]
