"""The HAL watchdog's heartbeat-receipt gap telemetry (Codex R567 Q567-C1).

Three layers, none of them imports HAL or starts the watchdog:

- `hal_hb_gap.HbGapTracker` against an injected clock: a fresh control, a gap
  across one and across several summary boundaries, missing True receipts, a
  lost summary, a restart, the rounding, a failure inside, bounded state;
- `phase_bound`, the REFERENCE READER of the summaries — the rule
  docs/architecture/safety-and-permissions.md ("The watchdog's receipt-gap
  telemetry") states for an evaluator: it returns a bound only for one boot,
  consecutive seq, each t0 the previous t1, a True of that boot before the
  phase and no gap_err;
- hal_watchdog.py's OWN parser (`_consume_buf`) and summary callback
  (`_wd_extras`) executed from its source, as test_button_gates' receiver()
  does: the stamps come from True heartbeats only, after the pin write; the
  pin writes are identical with the real tracker, a no-op one, one whose
  clock raises and with the telemetry statement stripped from the parser;
  and an AST guard that the tracker is referenced in exactly three places,
  none of them a decision.

The process-level wiring (the real watchdog writing these fields into its
`wd.tick_summary` records, and a restart) is in test_helpers_admission.py.
"""
import ast
import collections
import json
import unittest
from pathlib import Path
from types import SimpleNamespace

import hal_hb_gap
from hal_hb_gap import HbGapTracker

HERE = Path(__file__).resolve().parent
WATCHDOG = HERE / "hal_watchdog.py"
MS = 1_000_000          # ns per ms
T_START = 7_000_000_000_123   # an arbitrary CLOCK_MONOTONIC instant, not on a ms grid


class Clock:
    """An injected `time.monotonic_ns`: `now` in ns, `step(ms)` advances."""

    def __init__(self, ns: int = T_START):
        self.now = ns
        self.fail = False

    def __call__(self) -> int:
        if self.fail:
            raise OSError("clock probe failure")
        return self.now

    def step(self, ms: float) -> int:
        self.now += round(ms * MS)
        return self.now


def phase_bound(rows, a_ns, b_ns):
    """The reference reader: the largest receipt gap (ms) that touches the
    phase [a_ns, b_ns], or None — no positive bound.

    The chain starts at the last summary that ENDED at or before a and had
    seen a True (a gap open at a then began at a True of this boot and is
    measured in full) and follows seq + 1 of the same boot, each t0 equal to
    the previous t1, until a summary ends at or after b. A missing seq, a
    broken t0 chain, a gap_err, another boot's summary touching the phase,
    or no True before the phase: None. The bound is the largest gap_max_ms
    and open_gap_ms of the chain after its head — every gap that ENDED in
    (head.t1, last.t1] in full, and the part up to last.t1 of a gap still
    open there."""
    rows = [r for r in rows if "t1_ns" in r]
    heads = [r for r in rows if r["t1_ns"] <= a_ns and r["last_true_ns"] is not None]
    if not heads:
        return None
    head = max(heads, key=lambda r: r["t1_ns"])
    by_key = {(r["boot"], r["seq"]): r for r in rows}
    chain = [head]
    while chain[-1]["t1_ns"] < b_ns:
        prev = chain[-1]
        nxt = by_key.get((prev["boot"], prev["seq"] + 1))
        if nxt is None or nxt["t0_ns"] != prev["t1_ns"]:
            return None
        chain.append(nxt)
    if any("gap_err" in r for r in chain):
        return None
    if any(r["boot"] != head["boot"] and r["t1_ns"] >= a_ns and r["t0_ns"] <= b_ns for r in rows):
        return None
    vals = [r["open_gap_ms"] for r in chain[1:]]
    vals += [r["gap_max_ms"] for r in chain[1:] if r["gap_max_ms"] is not None]
    return max(vals)


def run_cadence(t: HbGapTracker, clock: Clock, *, n: int, every_ms: float, snap_every: int, rows: list):
    """n True receipts `every_ms` apart, a snapshot after every `snap_every`."""
    for i in range(n):
        clock.step(every_ms)
        t.true_receipt()
        if (i + 1) % snap_every == 0:
            rows.append(t.snapshot())


class TheTracker(unittest.TestCase):

    def test_fresh_control_a_steady_cadence_is_bounded(self):
        clock = Clock()
        t = HbGapTracker(clock, pid=4242)
        rows = []
        run_cadence(t, clock, n=120, every_ms=33.4, snap_every=10, rows=rows)
        self.assertEqual([r["seq"] for r in rows], list(range(1, 13)))
        self.assertEqual({r["boot"] for r in rows}, {f"4242:{T_START}"})
        self.assertEqual(rows[0]["t0_ns"], T_START)
        for prev, nxt in zip(rows, rows[1:]):
            self.assertEqual(nxt["t0_ns"], prev["t1_ns"])
        self.assertEqual(sum(r["true_n"] for r in rows), 120)
        # each window: ten 33.4 ms gaps, rounded UP to 34; the open gap at the end 0
        self.assertEqual({r["gap_max_ms"] for r in rows}, {34})
        self.assertEqual({r["open_gap_ms"] for r in rows}, {0})
        self.assertEqual(rows[-1]["last_true_ns"], clock.now)
        bound = phase_bound(rows, rows[2]["t1_ns"] + 5 * MS, rows[9]["t0_ns"] + 5 * MS)
        self.assertEqual(bound, 34)
        self.assertLess(bound, 201)

    def test_a_fresh_tracker_before_any_true(self):
        clock = Clock()
        t = HbGapTracker(clock, pid=1)
        clock.now += 250 * MS + 1           # 250 ms + 1 ns
        r = t.snapshot()
        self.assertEqual(r, {"seq": 1, "boot": f"1:{T_START}", "t0_ns": T_START, "t1_ns": clock.now,
                             "true_n": 0, "gap_max_ms": None, "last_true_ns": None, "open_gap_ms": 251})
        # the first True is measured from the tracker's start: no earlier receipt is known
        clock.step(100)
        t.true_receipt()
        r2 = t.snapshot()
        self.assertEqual((r2["seq"], r2["true_n"], r2["gap_max_ms"], r2["open_gap_ms"]), (2, 1, 351, 0))
        # no True before the phase → no bound, however small the gaps after it
        self.assertIsNone(phase_bound([r, r2], r["t1_ns"] - MS, r2["t1_ns"]))

    def test_a_gap_across_a_summary_boundary_keeps_its_full_length(self):
        clock = Clock()
        t = HbGapTracker(clock, pid=7)
        rows = []
        run_cadence(t, clock, n=30, every_ms=33, snap_every=10, rows=rows)
        # a 250 ms gap: the summary falls 120 ms into it
        clock.step(120)
        rows.append(t.snapshot())
        self.assertEqual((rows[-1]["true_n"], rows[-1]["gap_max_ms"], rows[-1]["open_gap_ms"]), (0, None, 120))
        clock.step(130)
        t.true_receipt()
        run_cadence(t, clock, n=19, every_ms=33, snap_every=19, rows=rows)
        after = rows[-1]
        self.assertEqual(after["gap_max_ms"], 250, "the gap ending here counts from the True BEFORE the boundary")
        self.assertEqual(after["true_n"], 20)
        # a phase whose start lies inside the gap still sees all of it
        gap_start = rows[2]["last_true_ns"]
        self.assertEqual(phase_bound(rows, gap_start + 200 * MS, after["t1_ns"]), 250)
        # a phase that ends inside the gap sees the open part up to the summary after its end
        self.assertEqual(phase_bound(rows, rows[1]["t1_ns"] + MS, rows[3]["t1_ns"] - 10 * MS), 120)

    def test_a_gap_across_several_boundaries(self):
        clock = Clock()
        t = HbGapTracker(clock, pid=7)
        rows = []
        run_cadence(t, clock, n=20, every_ms=33, snap_every=10, rows=rows)
        last = rows[-1]["last_true_ns"]
        for _ in range(3):                 # 700 ms without a True, summaries every 200 ms
            clock.step(200)
            rows.append(t.snapshot())
        self.assertEqual([r["open_gap_ms"] for r in rows[-3:]], [200, 400, 600])
        self.assertEqual([r["gap_max_ms"] for r in rows[-3:]], [None, None, None])
        self.assertEqual({r["last_true_ns"] for r in rows[-3:]}, {last})
        clock.step(100)
        t.true_receipt()
        clock.step(33)
        t.true_receipt()
        rows.append(t.snapshot())
        self.assertEqual(rows[-1]["gap_max_ms"], 700)
        self.assertEqual(phase_bound(rows, rows[3]["t0_ns"] + MS, rows[-1]["t1_ns"]), 700)

    def test_missing_true_receipts_never_read_as_small(self):
        # True receipts stop (the False frames reach the pin, no True does —
        # the watchdog stamps only Trues): the windows show no ended gap
        # (null, never 0) and the open gap grows; the reader's bound is it.
        clock = Clock()
        t = HbGapTracker(clock, pid=9)
        rows = []
        run_cadence(t, clock, n=20, every_ms=33, snap_every=10, rows=rows)
        for _ in range(4):
            clock.step(150)
            rows.append(t.snapshot())
        self.assertEqual([r["true_n"] for r in rows[-4:]], [0, 0, 0, 0])
        self.assertEqual([r["gap_max_ms"] for r in rows[-4:]], [None] * 4)
        self.assertEqual([r["open_gap_ms"] for r in rows[-4:]], [150, 300, 450, 600])
        bound = phase_bound(rows, rows[1]["t1_ns"], rows[-1]["t1_ns"])
        self.assertEqual(bound, 600)
        self.assertGreaterEqual(bound, 201)

    def test_a_lost_summary_gives_no_bound(self):
        clock = Clock()
        t = HbGapTracker(clock, pid=11)
        rows = []
        run_cadence(t, clock, n=100, every_ms=33, snap_every=10, rows=rows)
        a, b = rows[2]["t1_ns"] + MS, rows[8]["t1_ns"] - MS
        self.assertEqual(phase_bound(rows, a, b), 33)              # the control
        lost = rows[:5] + rows[6:]
        self.assertIsNone(phase_bound(lost, a, b))
        # the data says so by itself: the seq jumps and the window chain breaks
        self.assertEqual(lost[5]["seq"] - lost[4]["seq"], 2)
        self.assertNotEqual(lost[5]["t0_ns"], lost[4]["t1_ns"])
        # a summary lost OUTSIDE the chain costs nothing
        self.assertEqual(phase_bound(rows[:1] + rows[2:], a, b), 33)

    def test_a_restart_gives_no_bound(self):
        clock = Clock()
        first = HbGapTracker(clock, pid=500)
        rows = []
        run_cadence(first, clock, n=50, every_ms=33, snap_every=10, rows=rows)
        end_first = rows[-1]["t1_ns"]
        clock.step(400)                     # the process ends; HAL loads it again
        second = HbGapTracker(clock, pid=500)   # even under the SAME pid
        self.assertNotEqual(second.boot, first.boot)
        run_cadence(second, clock, n=50, every_ms=33, snap_every=10, rows=rows)
        new = rows[5:]
        self.assertEqual([r["seq"] for r in new], [1, 2, 3, 4, 5])
        self.assertEqual(new[0]["t0_ns"], int(second.boot.split(":")[1]))
        # its first gap counts from ITS start, never from the old process' last True
        self.assertEqual(new[0]["gap_max_ms"], 33)
        # a phase across the restart: no bound
        self.assertIsNone(phase_bound(rows, rows[3]["t1_ns"], new[2]["t1_ns"]))
        # a phase that starts right after the restart, before a full summary of the
        # new process: no True of this boot BEFORE it is known — no bound
        self.assertIsNone(phase_bound(rows, end_first + 450 * MS, new[3]["t1_ns"]))
        # a phase well inside the new process: bounded
        self.assertEqual(phase_bound(rows, new[1]["t1_ns"] + MS, new[3]["t1_ns"]), 33)

    def test_rounding_is_up_and_instants_are_exact(self):
        clock = Clock()
        t = HbGapTracker(clock, pid=3)
        clock.step(10)
        t.true_receipt()
        clock.now += 200 * MS               # exactly 200 ms
        t.true_receipt()
        r = t.snapshot()
        self.assertEqual(r["gap_max_ms"], 200)
        clock.now += 200 * MS + 1           # 200 ms + 1 ns
        t.true_receipt()
        clock.now += 1                      # 1 ns open
        r = t.snapshot()
        self.assertEqual((r["gap_max_ms"], r["open_gap_ms"]), (201, 1))
        self.assertEqual(r["t1_ns"], clock.now)
        self.assertEqual(r["last_true_ns"], clock.now - 1)
        for k in ("t0_ns", "t1_ns", "last_true_ns", "gap_max_ms", "open_gap_ms", "true_n", "seq"):
            self.assertIs(type(r[k]), int, k)

    def test_a_failure_inside_is_named_never_raised(self):
        clock = Clock()
        t = HbGapTracker(clock, pid=5)
        rows = []
        run_cadence(t, clock, n=20, every_ms=33, snap_every=10, rows=rows)
        clock.fail = True
        t.true_receipt()                     # must not raise
        failed = t.snapshot()                # must not raise
        self.assertEqual(set(failed), {"gap_err"})
        self.assertIn("OSError", failed["gap_err"])
        clock.fail = False
        clock.step(33)
        t.true_receipt()
        nxt = t.snapshot()
        # the window and seq go on from the last good summary; the error stays
        self.assertEqual(nxt["seq"], 3)
        self.assertEqual(nxt["t0_ns"], rows[-1]["t1_ns"])
        self.assertIn("OSError", nxt["gap_err"])
        rows += [failed, nxt]
        self.assertIsNone(phase_bound(rows, rows[0]["t1_ns"], nxt["t1_ns"]))

    def test_the_state_is_bounded(self):
        clock = Clock()
        t = HbGapTracker(clock, pid=5)
        self.assertFalse(hasattr(t, "__dict__"))
        for i in range(20_000):
            clock.step(33)
            t.true_receipt()
            if i % 10 == 0:
                t.snapshot()
        for name in HbGapTracker.__slots__:
            v = getattr(t, name)
            self.assertTrue(v is None or isinstance(v, (int, str)) or callable(v), name)

    def test_the_module_is_pure(self):
        tree = ast.parse(Path(hal_hb_gap.__file__).read_text())
        mods = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                mods |= {a.name for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                mods.add(n.module or "")
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
                self.assertNotIn(n.func.id, {"print", "open", "input"}, "no I/O in the tracker")
        self.assertLessEqual(mods, {"__future__", "os", "time", "typing"})


# ── hal_watchdog.py's own code, executed from its source ──────────────────

def _watchdog_tree():
    return ast.parse(WATCHDOG.read_text())


def _function(tree, name):
    return next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)


def _strip_tracker(stmts):
    """The statement list without every statement that references `_hb_gap`
    (and an `if` left empty by that) — the parser as it was without telemetry."""
    out = []
    for s in stmts:
        for field in ("body", "orelse", "finalbody"):
            if isinstance(getattr(s, field, None), list):
                setattr(s, field, _strip_tracker(getattr(s, field)))
        for h in getattr(s, "handlers", []) or []:
            h.body = _strip_tracker(h.body)
        compound = isinstance(s, (ast.If, ast.For, ast.While, ast.With, ast.Try))
        if compound:
            if not s.body:
                if getattr(s, "orelse", None):
                    s.body = [ast.Pass()]
                else:
                    continue
        elif any(isinstance(n, ast.Name) and n.id == "_hb_gap" for n in ast.walk(s)):
            continue
        out.append(s)
    return out


class Pins(dict):
    """`comp` with a journal of every write, in order."""

    def __init__(self):
        super().__init__()
        self.journal = []

    def __setitem__(self, key, value):
        self.journal.append((key, value))
        super().__setitem__(key, value)


def receiver(tracker, *, strip=False, clock=None):
    """`_consume_buf` from hal_watchdog.py's source with its globals stubbed
    (no HAL, no log file, no console). `clock` drives `time.monotonic()`."""
    fn = _function(_watchdog_tree(), "_consume_buf")
    if strip:
        fn.body = _strip_tracker(fn.body)
        ast.fix_missing_locations(fn)
    clock = clock or Clock()
    calls = []
    state = {
        "buf": "", "comp": Pins(), "json": json, "_wd_msgs_processed": 0,
        "time": SimpleNamespace(monotonic=lambda: clock.now / 1e9),
        "_T0": T_START / 1e9, "_hb_recv_ring": collections.deque(maxlen=256),
        "_HB_DUMP_GAP_MS": 400, "_RESET_PULSE_S": 0.05, "_reset_pulse_off_at": None,
        "_last_hb_recv": None, "_last_hb_recv_true": None,
        "_hb_recv_print": lambda line: calls.append(("print", line)),
        "_hb_recv_flush": lambda reason: calls.append(("flush", reason)),
        "print": lambda *a, **k: calls.append(("console", a)),
        "_trace": SimpleNamespace(emit=lambda *a, **k: calls.append(("emit", a, tuple(sorted(k))))),
        "_hb_gap": tracker,
    }
    helpers = [_function(_watchdog_tree(), name) for name in ("_u32", "_compensation")]
    exec(compile(ast.Module(body=[*helpers, fn], type_ignores=[]), str(WATCHDOG), "exec"), state)
    state["calls"] = calls
    return state


def feed(rx, clock, frames):
    """Each frame (a dict, or a raw line) after its time step in ms."""
    for step_ms, frame in frames:
        clock.step(step_ms)
        rx["buf"] += (frame if isinstance(frame, str) else json.dumps(frame)) + "\n"
        rx["_consume_buf"]()


def _frames():
    frames = [(0, {"connected": True, "heartbeat": False})]
    hb = False
    for _ in range(30):
        hb = not hb
        frames.append((33, {"heartbeat": hb, "connected": True}))
    frames += [
        (450, {"heartbeat": True}),          # a near-trip stall: the [HB-RISING] line and the ring dump
        (33, {"heartbeat": False}),
        (5, {"tool_changed": True}),
        (5, '{"heartbeat": tru'),            # a cut frame: dropped as bad json
        (5, {"compensation_enable": True, "compensation_number": 7, "compensation_map": 3, "compensation_method": 1}),
        (33, {"heartbeat": True}),
        (33, {"heartbeat": True}),           # a repeated True is a receipt too
        (5, {"trip_reset": True}),
        (33, {"heartbeat": False, "connected": False}),
    ]
    return frames


class TheWatchdogsParser(unittest.TestCase):

    def test_stamps_come_from_true_heartbeats_after_their_pin_write(self):
        clock = Clock()
        stamps = []
        seen = {}

        def stamp_clock():
            if "rx" in seen:                 # not the tracker's own start
                stamps.append((clock.now, list(seen["rx"]["comp"].journal)))
            return clock.now
        tracker = HbGapTracker(stamp_clock, pid=1)
        rx = seen["rx"] = receiver(tracker, clock=clock)
        feed(rx, clock, _frames())
        trues = [i for i, (k, v) in enumerate(rx["comp"].journal) if k == "heartbeat" and v is True]
        self.assertEqual(len(stamps), len(trues))
        for (_ns, journal), idx in zip(stamps, trues):
            self.assertEqual(journal[-1], ("heartbeat", True), "stamped AFTER the pin write")
            self.assertEqual(len(journal), idx + 1)
        snap = tracker.snapshot()
        self.assertEqual(snap["true_n"], len(trues))
        self.assertEqual(snap["last_true_ns"], stamps[-2][0])   # [-1] is the snapshot's own t1

    def test_false_and_other_frames_are_no_receipt(self):
        clock = Clock()
        tracker = HbGapTracker(clock, pid=1)
        rx = receiver(tracker, clock=clock)
        feed(rx, clock, [(33, {"heartbeat": False}), (33, {"connected": True}), (33, {"tool_changed": True}),
                         (33, {"heartbeat": 0}), (33, '{"heartbeat": true'), (33, {"heartbeat": False})])
        r = tracker.snapshot()
        self.assertEqual((r["true_n"], r["gap_max_ms"], r["last_true_ns"]), (0, None, None))
        self.assertIn(("heartbeat", False), rx["comp"].journal)

    def test_the_trip_path_is_identical_with_and_without_telemetry(self):
        def run(variant):
            clock = Clock()
            if variant in ("real", "stripped"):
                tracker = HbGapTracker(clock, pid=1)
            elif variant == "noop":
                tracker = SimpleNamespace(true_receipt=lambda: None, snapshot=lambda: {})
            else:                            # "raising": the real tracker, its clock failing
                failing = Clock()
                tracker = HbGapTracker(failing, pid=1)
                failing.fail = True
            rx = receiver(tracker, strip=(variant == "stripped"), clock=clock)
            feed(rx, clock, _frames())
            return {"pins": rx["comp"].journal, "calls": rx["calls"], "ring": list(rx["_hb_recv_ring"]),
                    "last_true": rx["_last_hb_recv_true"], "pulse": rx["_reset_pulse_off_at"],
                    "msgs": rx["_wd_msgs_processed"], "buf": rx["buf"]}, tracker
        base, _ = run("stripped")
        self.assertIn(("heartbeat", True), base["pins"])
        self.assertIn(("trip-reset-out", True), base["pins"])
        self.assertTrue(any(c[0] == "flush" for c in base["calls"]), "the near-trip dump ran")
        for variant in ("real", "noop", "raising"):
            got, tracker = run(variant)
            self.assertEqual(got, base, variant)
        _, raising = run("raising")
        self.assertIn("gap_err", raising.snapshot())

    def test_the_tracker_reaches_no_decision(self):
        """Every reference to `_hb_gap` in hal_watchdog.py is one of three: its
        creation, the stamp (its own statement, alone in `if _new_val:`, right
        after `comp["heartbeat"] = _new_val`) and the merge into the summary's
        extras. Nothing branches on it, nothing writes a pin from it."""
        tree = _watchdog_tree()
        refs = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == "_hb_gap"]
        self.assertEqual(len(refs), 3, [ast.dump(r) for r in refs])
        create = [s for s in tree.body if isinstance(s, ast.Assign)
                  and any(isinstance(t, ast.Name) and t.id == "_hb_gap" for t in s.targets)]
        self.assertEqual(len(create), 1)
        self.assertEqual(ast.unparse(create[0].value), "HbGapTracker()")

        parser = _function(tree, "_consume_buf")
        stamp = [(blk, i) for blk in _blocks(parser) for i, s in enumerate(blk)
                 if ast.unparse(s) == "if _new_val:\n    _hb_gap.true_receipt()"]
        self.assertEqual(len(stamp), 1)
        blk, i = stamp[0]
        self.assertGreater(i, 0)
        self.assertEqual(ast.unparse(blk[i - 1]), "comp['heartbeat'] = _new_val")

        extras = _function(tree, "_wd_extras")
        merge = [s for s in extras.body if ast.unparse(s) == "out.update(_hb_gap.snapshot())"]
        self.assertEqual(len(merge), 1)
        # the merge comes after the existing fields and their msgs reset, right before the return
        self.assertIs(extras.body[-2], merge[0])
        self.assertEqual(ast.unparse(extras.body[-3]), "_wd_msgs_processed = 0")


def _blocks(fn):
    """Every statement list inside a function."""
    for n in ast.walk(fn):
        for field in ("body", "orelse", "finalbody"):
            v = getattr(n, field, None)
            if isinstance(v, list) and v and isinstance(v[0], ast.stmt):
                yield v


class TheSummaryCallback(unittest.TestCase):

    def _extras(self, tracker, msgs=17):
        fn = _function(_watchdog_tree(), "_wd_extras")
        pins = {"trip-reset-out": False, "hb-ok-in": True}
        state = {"_wd_msgs_processed": msgs, "_client_inq": lambda _c: 3, "client": None,
                 "_gate": [1, 2], "comp": pins, "_hb_gap": tracker}
        exec(compile(ast.Module(body=[fn], type_ignores=[]), str(WATCHDOG), "exec"), state)
        return state

    def test_the_existing_fields_stay_and_the_gap_joins_them(self):
        clock = Clock()
        tracker = HbGapTracker(clock, pid=2)
        state = self._extras(tracker)
        clock.step(40)
        tracker.true_receipt()
        clock.step(10)
        out = state["_wd_extras"]()
        self.assertEqual({k: out[k] for k in ("msgs", "client_inq", "pending", "reset_out", "hb_ok")},
                         {"msgs": 17, "client_inq": 3, "pending": 2, "reset_out": False, "hb_ok": True})
        self.assertEqual(state["_wd_msgs_processed"], 0)
        self.assertEqual((out["seq"], out["true_n"], out["gap_max_ms"], out["open_gap_ms"]), (1, 1, 40, 10))
        self.assertEqual(out["boot"], tracker.boot)

    def test_a_failing_tracker_keeps_the_existing_fields(self):
        clock = Clock()
        tracker = HbGapTracker(clock, pid=2)
        state = self._extras(tracker)
        clock.fail = True
        out = state["_wd_extras"]()
        self.assertEqual(out["msgs"], 17)
        self.assertTrue(out["hb_ok"])
        self.assertIn("gap_err", out)
        self.assertNotIn("seq", out)


if __name__ == "__main__":
    unittest.main()
