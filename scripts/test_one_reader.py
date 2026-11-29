"""ONE error-channel reader (F-FLOOD MT528-05): err_reader.py — every other
Python file in the repository opens none, under any name. The checker
(test_support/one_reader.py) is held red by its counter-cases first."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from test_support import one_reader  # noqa: E402

#: the one reader, and what may name the fake binding's channel
THE_READER = "lcnc-gateway/err_reader.py"
TEST_SUPPORT = {
    "lcnc-gateway/link_fixture.py": "the tests' fake channel behind a ready test source",
}
#: archived review evidence, never run by a harness (named, not globbed)
ARCHIVED = {
    "docs/reviews/button-gates.e.live-check.py": "R205 live check, archived",
    "docs/reviews/maschinentag.start-probes.nrsrc2_native.py": "NR-src probe of the machine-day review, archived",
}


def _python_files():
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "*.py"], capture_output=True, text=True, check=True).stdout
    return [line for line in out.splitlines() if line]


@pytest.mark.parametrize("src", [
    "import linuxcnc\ne = linuxcnc.error_channel()\n",
    "import linuxcnc as L\ne = L.error_channel()\n",                    # the renamed alias
    "from linuxcnc import error_channel as ec\ne = ec()\n",
    "from linuxcnc import error_channel\nf = error_channel\n",
    "import linuxcnc\nm = linuxcnc\nn = m\ne = n.error_channel()\n",       # a rebinding chain
    "import linuxcnc\nf = linuxcnc.error_channel\nf()\n",
    "import linuxcnc\ne = getattr(linuxcnc, 'error_channel')()\n",
    "e = __import__('linuxcnc').error_channel()\n",
    "import importlib\ne = importlib.import_module('linuxcnc').error_channel()\n",
    "from linuxcnc import *\n",
    "def f():\n    import linuxcnc as q\n    return q.error_channel()\n",
])
def test_the_checker_finds_every_form(src):
    assert one_reader.source_problems(src, "x.py"), src


@pytest.mark.parametrize("src", [
    "import linuxcnc\ndef f(e: linuxcnc.error_channel) -> linuxcnc.error_channel: ...\n",   # a type, opens nothing
    "import linuxcnc\nx: linuxcnc.error_channel\n",
    "class X:\n    def error_channel(self): ...\nX().error_channel()\n",           # not the module's
    "import fake\nfake.error_channel()\n",
    "s = 'linuxcnc.error_channel()'\n",
])
def test_the_checker_counts_no_mere_name(src):
    assert one_reader.source_problems(src, "x.py") == [], src


def test_err_reader_is_the_only_reader():
    found = {}
    for rel in _python_files():
        if rel in ARCHIVED or rel in TEST_SUPPORT:
            continue
        base = Path(rel).name
        if base.startswith("test_") or base == "conftest.py":
            continue                    # the tests drive the fake binding
        problems = one_reader.problems([ROOT / rel])
        if problems:
            found[rel] = problems
    assert set(found) == {THE_READER}, found
    assert len(found[THE_READER]) == 1, found[THE_READER]


def test_the_named_exceptions_exist():
    files = set(_python_files())
    for rel in [*ARCHIVED, *TEST_SUPPORT, THE_READER]:
        assert rel in files, f"{rel} no longer exists — drop it from the list"


def test_the_drivers_read_from_the_observer():
    drivers = sorted((ROOT / "scripts").glob("twp_*_check.py"))
    assert len(drivers) == 7
    assert one_reader.problems(drivers) == []
    for d in drivers:
        assert "err_observer.connect()" in d.read_text(), d.name
