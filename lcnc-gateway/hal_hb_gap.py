"""The HAL watchdog's heartbeat-receipt gap telemetry (Codex R567 Q567-C1).

TELEMETRY ONLY. hal_watchdog.py stamps every True heartbeat right after it
wrote it to `webui-safety.heartbeat` (`true_receipt`) and merges one
`snapshot()` into each `wd.tick_summary` record it already emits. Nothing in
the watchdog branches on this, writes a pin from it or waits for it
(test_hal_hb_gap.py holds that on hal_watchdog.py's source); a failure in
here is never raised — it becomes the `gap_err` field, and with it the data
gives no bound. No I/O, stdlib only (the HAL siblings run under the system
python), a fixed set of scalars (no growth). A gateway's admission or EOF
never resets it: a gap across a reconnect stays one gap.

The fields of a snapshot:

  seq            1, 2, … per process. A missing number is a lost summary.
  boot           "<pid>:<start_ns>" — this process' start. A new value is a
                 restart: seq starts at 1 again and nothing carries over.
  t0_ns, t1_ns   the window on CLOCK_MONOTONIC (`time.monotonic_ns()`, the
                 clock behind every suite process' `time.monotonic()` — an
                 evaluator's `boot.t0_mono * 1000 + t_mono_ms` is the same
                 clock in ms). t0 is EXACTLY the previous snapshot's t1 (the
                 first: the start). Exact integers, no rounding.
  true_n         True receipts stamped in the window.
  gap_max_ms     the longest True-to-True receipt gap that ENDED in the
                 window, rounded UP to the whole ms. A window's first gap is
                 measured from the last True before it, whichever window that
                 was — a gap across a summary boundary keeps its full length;
                 the first True of the process is measured from the start
                 (no earlier receipt is known). null: no gap ended here
                 (never 0).
  last_true_ns   the last True receipt so far; null before the first.
  open_gap_ms    t1 − the last True (before the first: − the start), rounded
                 UP — the gap still open at the window's end.
  gap_err        only after a failure in here, in every later snapshot: no
                 bound from this process. A snapshot that fails itself is
                 `{gap_err}` alone and commits nothing (the next one carries
                 on from the last good window and seq).

The quantity is the gap between True RECEIPTS as the watchdog applied them,
the quantity of the `[HB-RISING]` line — not the HAL oneshot's retrigger gap
(it retriggers on both edges: a repeated True is a receipt but no edge). The
rule an evaluator applies to these records is in
docs/architecture/safety-and-permissions.md ("The watchdog's receipt-gap
telemetry").
"""
from __future__ import annotations

import os
import time
from typing import Any, Callable

_NS_PER_MS = 1_000_000


def _ceil_ms(ns: int) -> int:
    return -(-ns // _NS_PER_MS)


class HbGapTracker:
    __slots__ = ("_clock", "boot", "_start", "_seq", "_t0", "_last_true", "_true_n", "_gap_max", "_err")

    def __init__(self, clock_ns: Callable[[], int] = time.monotonic_ns, pid: int | None = None) -> None:
        self._clock = clock_ns
        start = clock_ns()
        self.boot = f"{os.getpid() if pid is None else pid}:{start}"
        self._start = start
        self._seq = 0
        self._t0 = start
        self._last_true: int | None = None
        self._true_n = 0
        self._gap_max: int | None = None
        self._err: str | None = None

    def true_receipt(self) -> None:
        """One True heartbeat, applied to the pin just now. Never raises."""
        try:
            now = self._clock()
            gap = now - (self._start if self._last_true is None else self._last_true)
            if self._gap_max is None or gap > self._gap_max:
                self._gap_max = gap
            self._last_true = now
            self._true_n += 1
        except Exception as e:
            self._fail(e)

    def snapshot(self) -> dict[str, Any]:
        """The window since the previous snapshot; starts the next one.
        Computed first, committed after. Never raises."""
        try:
            t1 = self._clock()
            last = self._last_true
            out: dict[str, Any] = {
                "seq": self._seq + 1,
                "boot": self.boot,
                "t0_ns": self._t0,
                "t1_ns": t1,
                "true_n": self._true_n,
                "gap_max_ms": None if self._gap_max is None else _ceil_ms(self._gap_max),
                "last_true_ns": last,
                "open_gap_ms": _ceil_ms(t1 - (self._start if last is None else last)),
            }
        except Exception as e:
            self._fail(e)
            return {"gap_err": self._err}
        if self._err is not None:
            out["gap_err"] = self._err
        self._seq += 1
        self._t0 = t1
        self._true_n = 0
        self._gap_max = None
        return out

    def _fail(self, e: Exception) -> None:
        if self._err is None:
            try:
                self._err = f"{type(e).__name__}: {e}"[:120]
            except Exception:
                self._err = type(e).__name__
