"""The gateway's side of the stall observer: build, load and call ``stallnote.c``.

The three calls (``beat``, ``begin``, ``end``) are no-ops until ``start``
succeeded, and stay no-ops where the library or the pipe is missing. They never
raise into their caller: the heartbeat loop and the command thread. Importing
this module starts nothing — no thread, no pipe, no compiler.

``python3 stallnote.py --build`` is the launcher's build step, on the way the
machine takes (a pull and a restart, never ``install.sh``): the library's name
carries its source's hash, so a changed source is a missing library.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Optional

NATIVE = Path(__file__).resolve().parent / "native"
SOURCE = NATIVE / "stallnote.c"
FLAGS = ("-std=gnu11", "-O2", "-Wall", "-Wextra", "-fPIC", "-shared", "-pthread")
BUILD_TIMEOUT_S = 20.0


def library(source: Path = SOURCE) -> Path:
    digest = hashlib.sha256(source.read_bytes() + " ".join(FLAGS).encode()).hexdigest()[:12]
    return source.parent / "build" / f"stallnote-{digest}-{platform.machine()}.so"


def build(source: Path = SOURCE, compiler: str = "") -> Dict[str, Any]:
    """The library for this source, compiled when it is missing. Published by a
    rename: a half-written one is never loaded."""
    try:
        out = library(source)
        if out.is_file():
            return {"ok": True, "path": str(out), "built": False}
        out.parent.mkdir(exist_ok=True)
        tmp = out.with_name(f".{out.name}.{os.getpid()}")
        cc = compiler or os.environ.get("CC") or "cc"
        try:
            r = subprocess.run([cc, *FLAGS, "-o", str(tmp), str(source)],
                               capture_output=True, text=True, timeout=BUILD_TIMEOUT_S)
            if r.returncode:
                return {"ok": False, "why": f"{cc}: {(r.stderr or r.stdout).strip()[:300]}"}
            os.replace(tmp, out)
        finally:
            tmp.unlink(missing_ok=True)
        for old in out.parent.glob("stallnote-*.so"):
            if old != out:
                old.unlink(missing_ok=True)   # another source's
        return {"ok": True, "path": str(out), "built": True}
    except FileNotFoundError as e:
        return {"ok": False, "why": f"not found: {e.filename}"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "why": f"the compiler took longer than {BUILD_TIMEOUT_S:.0f} s"}
    except OSError as e:
        return {"ok": False, "why": f"{type(e).__name__}: {e}"}


RETURNED, NOT_SENT, RAISED = 0, 1, 2

_beat: Optional[Callable[[int, int, int], None]] = None
_begin: Optional[Callable[[bytes], None]] = None
_end: Optional[Callable[[int], None]] = None
_on_failed: Callable[[str], None] = lambda why: None


def _give_up(e: Exception) -> None:
    """A call that cannot work is not tried again: from here on no notes."""
    global _beat, _begin, _end
    _beat = _begin = _end = None
    _on_failed(f"{type(e).__name__}: {e}")


def beat(beating: bool, pid: int = 0, ticks: int = 0) -> None:
    """The event loop, every heartbeat tick: does it beat, for which linuxcncsvr."""
    if _beat is not None:
        try:
            _beat(1 if beating else 0, pid, ticks)
        except Exception as e:
            _give_up(e)


def begin(kind: str) -> None:
    """The command thread, right before the binding: the command's kind only."""
    if _begin is not None:
        try:
            _begin(kind.encode())
        except Exception as e:
            _give_up(e)


def end(outcome: int) -> None:
    """…and right after it, whatever it did."""
    if _end is not None:
        try:
            _end(outcome)
        except Exception as e:
            _give_up(e)


def start(pipe: Optional[str], on_failed: Callable[[str], None]) -> Dict[str, Any]:
    """Load the built library and start its sender (once per process). Never
    compiles: a gateway without the library runs without notes. `on_failed`
    hears it once should a note fail later on (never raises, never waits)."""
    global _beat, _begin, _end, _on_failed
    _on_failed = on_failed
    if pipe is None:
        return {"state": "off", "why": "no pipe named (no launcher)"}
    if not pipe:
        return {"state": "unavailable", "why": "the launcher could not make the pipe"}
    try:
        path = library()
        if not path.is_file():
            return {"state": "unavailable", "why": "stallnote is not built"}
        # the notes keep the GIL (PyDLL: no thread change in the write path);
        # the start may wait and gives it up (CDLL)
        slow, quick = ctypes.CDLL(str(path)), ctypes.PyDLL(str(path))
        slow.stallnote_start.argtypes = [ctypes.c_char_p]
        rc = slow.stallnote_start(os.fsencode(pipe))
        if rc:
            return {"state": "unavailable", "why": os.strerror(-rc)}
        quick.stallnote_beat.argtypes = [ctypes.c_int, ctypes.c_uint32, ctypes.c_uint64]
        quick.stallnote_begin.argtypes = [ctypes.c_char_p]
        quick.stallnote_end.argtypes = [ctypes.c_int]
        for f in (quick.stallnote_beat, quick.stallnote_begin, quick.stallnote_end):
            f.restype = None
        _beat, _begin, _end = quick.stallnote_beat, quick.stallnote_begin, quick.stallnote_end
        return {"state": "on", "pipe_bytes": int(slow.stallnote_pipe_bytes())}
    except (OSError, AttributeError) as e:
        return {"state": "unavailable", "why": f"{type(e).__name__}: {e}"}


def main(argv: list[str]) -> int:
    if argv != ["--build"]:
        print("usage: stallnote.py --build", file=sys.stderr)
        return 2
    r = build()
    print(f"stallnote: {'built' if r.get('built') else 'up to date'} ({r['path']})" if r["ok"]
          else f"stallnote: NOT AVAILABLE — {r['why']}")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
