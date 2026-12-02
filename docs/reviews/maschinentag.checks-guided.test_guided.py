"""The guided acceptance's evaluators against every counter-case the reviewer
named (Codex R562–R565; its probe files' data shapes under fixtures/), the
fresh controls beside them, and the bounds of plan v3/v4.

    /home/cnc/lcnc-suite-checks/lcnc-gateway/.venv/bin/python3 -m pytest -q test_guided.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import guided_clock as gc        # noqa: E402
import guided_report as gr       # noqa: E402

FIX = HERE / "fixtures"
R564 = json.loads((FIX / "maschinentag.r564.codex-probes.json").read_text())
R565 = json.loads((FIX / "maschinentag.r565.codex-probes.json").read_text())
R563C = json.loads((FIX / "maschinentag.r563.codex-progress-countermodel.json").read_text())


# ── synthetic page rows ──
def perf_rows(t0, t1, *, theta=50.0, worker=500.0, leg_out=100.0, leg_back=100.0, pid=123, conn=2, clk_gen=1,
              pairs_every=1000, win=3000, step=None, extra=None, page="P"):
    """viewer.perf rows on the PAGE clock from t0 to t1; each window carries
    its heartbeat pairs (gateway − page = theta(t), worker − page = worker,
    the legs as given) and the worker relation exactly [worker, worker]."""
    rows, t = [], t0
    while t < t1:
        pairs = []
        for k in range(int(t // pairs_every) * pairs_every, int(t + win), pairs_every):
            if not (t <= k < t + win):
                continue
            th = theta(k) if callable(theta) else theta
            p = pid(k) if callable(pid) else pid
            pairs.append({"seq": k, "hs": k + worker - leg_out, "hr": k + worker + leg_back, "g": k + th, "pid": p})
        r = {"tag": "browser.viewer.perf", "page": page, "win_start": t, "win_end": t + win, "win_ms": win,
             "vis": "visible", "vis_changes": 0, "age_h": {"10": 90}, "age_max_ms": 10, "frames": 90, "raf_ticks": 180,
             "renders": 120, "in_n": 0, "clk_l": worker, "clk_u": worker, "clk_conflicts": 0,
             "clk_gen": clk_gen(t) if callable(clk_gen) else clk_gen, "conn": conn(t) if callable(conn) else conn,
             "hb_pairs": pairs, "t_wall_ms": t, "marks": {"seq": 0, "dialogs": 0, "gesture": False, "sim": True, "stray_changes": 0}}
        if extra:
            r.update(extra(t) or {})
        rows.append(r)
        t += win
    return rows


def sweep_start(rid=7, cap=None, page="P", run_gen=None, t_perf=-3_000.0):
    """The page's own start record of a request: the cap it ran at (v6 §1, null = the product cap)."""
    return {"tag": "browser.collision.sweep_start", "page": page, "id": rid, "run_gen": run_gen, "max_samples": cap,
            "t_perf_ms": t_perf}


def word_rows(words_by_receipt, rid=7, run_gen=3, k=2, shards=(("0", "A"), ("1", "B")), replaced=None):
    """collision.progress rows, one per receipt: words (shard, instance, wseq, wt, progress, state)."""
    rows = []
    for rx, ws in words_by_receipt:
        expect = {"k": k, "shards": [{"shard": int(s) if s != "-" else None, "instance": i, "state": "computing"} for s, i in shards]}
        if replaced:
            expect["replaced"] = replaced
        w = []
        for (sh, inst, wseq, wt, prog, *st) in ws:
            item = [wseq, wt - rx, 0.0, prog] + ([st[0]] if st and st[0] != "computing" else [])
            w.append({"shard": sh, "instance": inst, "gen": 0, "list": [item]})
        rows.append({"id": rid, "run_gen": run_gen, "req_kind": "run", "base": rx, "expect": expect, "w": w})
    return rows


def wd_trace(g0_ms, g1_ms, pid=77, cadence=33.4, snap_every=10):
    """The watchdog's own summaries (a REAL HbGapTracker on an injected
    clock) covering gateway ms [g0, g1] at a steady heartbeat cadence, with
    the boot anchor on the same clock (stamp − t1 = 0.005 ms)."""
    hb, ref = _tracker_mods()
    clock = ref.Clock(int(g0_ms * 1e6))
    t = hb.HbGapTracker(clock, pid=pid)
    rows = [{"tag": "boot", "proc": "hal_watchdog", "pid": pid, "t0_mono": 0.0, "t_mono_ms": 0.0}]
    i = 0
    while clock.now < g1_ms * 1e6:
        clock.step(cadence)
        t.true_receipt()
        i += 1
        if i % snap_every == 0:
            snap = t.snapshot()
            rows.append({"tag": "wd.tick_summary", "pid": pid, "t_mono_ms": snap["t1_ns"] / 1e6 + 0.005, **snap})
    return rows


def exact_clock(instance, at=-5000, theta=0.0):
    """An exchange that fixes the instance's relation at theta (± slack)."""
    return {"n": 1, "instance": instance, "p0": at, "w": at + theta, "p1": at}


# ═══ the gateway ↔ page relation (v4 §1; R563 rest A, R564) ═══
class TestRelation:
    def test_r564_later_narrow_pair_never_clears_an_open_event(self, monkeypatch):
        monkeypatch.setattr(gc, "PAIR_ROUND_MS", 3.0)        # R564's padding
        c = R564["clock"]
        rows = perf_rows(-12_000, 24_000, theta=50, leg_out=100, leg_back=100)
        b = gc.bind_phase(rows, 0, 20_000)
        assert b.ok and (b.relation.lo, b.relation.hi) == tuple(c["pre_and_in_phase_relation"])
        cls, _ = gc.place(c["event_g"], c["event_g"], b.relation, 0, 20_000)
        assert cls == c["before"]["class"] == "OPEN"
        # the narrow pair at X + 500 lies in the window: it overlaps, so it is
        # admitted — and changes nothing (R565: OPEN → OPEN)
        lp = c["later_pair"]
        rows[-1]["hb_pairs"].append({"seq": 99, "hs": lp["hs"], "hr": lp["hr"], "g": lp["g"], "pid": 123})
        b2 = gc.bind_phase(rows, 0, 20_000)
        assert b2.ok and (b2.relation.lo, b2.relation.hi) == (b.relation.lo, b.relation.hi)
        assert gc.place(c["event_g"], c["event_g"], b2.relation, 0, 20_000)[0] == "OPEN"
        assert R565["clock"]["classification_after"] == "OPEN"

    def test_r565_a_contrary_later_pair_invalidates(self):
        rows = perf_rows(-12_000, 24_000, theta=lambda k: 50 if k < 10_000 else 505)
        b = gc.bind_phase(rows, 0, 20_000)
        assert not b.ok and "contradicts" in b.why

    def test_asymmetric_legs_hold_the_true_relation(self):
        rows = perf_rows(-12_000, 24_000, theta=50, leg_out=3, leg_back=400)
        b = gc.bind_phase(rows, 0, 20_000)
        assert b.ok and b.relation.lo <= 50 <= b.relation.hi
        # an event truly at page 10 000 (gateway 10 050) is IN, never OUT
        assert gc.place(10_050, 10_050, b.relation, 0, 20_000)[0] == "IN"

    def test_a_worker_page_offset_is_taken_through_the_row_relation(self):
        rows = perf_rows(-12_000, 24_000, theta=50, worker=2_000)
        b = gc.bind_phase(rows, 0, 20_000)
        assert b.ok and b.relation.lo <= 50 <= b.relation.hi and b.relation.hi - b.relation.lo < 220

    def test_a_gateway_restart_inside_the_phase(self):
        rows = perf_rows(-12_000, 24_000, pid=lambda k: 123 if k < 9_000 else 456)
        b = gc.bind_phase(rows, 0, 20_000)
        assert not b.ok and "another gateway" in b.why

    def test_missing_pairs(self):
        rows = perf_rows(-12_000, 24_000)
        for r in rows:
            if 3_000 <= r["win_start"] < 15_000:
                r["hb_pairs"] = []
        assert "gap over 10 s" in gc.bind_phase(rows, 0, 20_000).why
        rows = perf_rows(-12_000, 24_000)
        for r in rows:
            if r["win_end"] <= 0:
                r["hb_pairs"] = []
        b = gc.bind_phase(rows, 0, 20_000)
        assert not b.ok and "two needed" in b.why

    def test_a_clock_step_inside_the_phase(self):
        # the VM paused: the gateway's clock stands still 5 s against the page
        rows = perf_rows(-12_000, 24_000, theta=lambda k: 50 if k < 12_000 else -4_950)
        assert not gc.bind_phase(rows, 0, 20_000).ok

    def test_events_at_each_edge_are_open(self):
        rel = gc.Relation(45, 55)
        assert gc.place(45, 60, rel, 0, 20_000)[0] == "OPEN"            # straddles the entry
        assert gc.place(20_040, 20_060, rel, 0, 20_000)[0] == "OPEN"    # straddles the exit
        assert gc.place(10_000, 10_000, rel, 0, 20_000)[0] == "IN"
        assert gc.place(30_000, 30_000, rel, 0, 20_000)[0] == "OUT"

    def test_a_relation_begun_anew_or_contradicted_inside_the_phase_binds_nothing(self):
        assert "began anew" in gc.bind_phase(perf_rows(-12_000, 24_000, clk_gen=lambda t: 1 if t < 9_000 else 2), 0, 20_000).why
        rows = perf_rows(-12_000, 24_000)
        rows[5]["clk_conflicts"] = 1
        assert "contradicted" in gc.bind_phase(rows, 0, 20_000).why
        rows = perf_rows(-12_000, 24_000)
        rows[5]["clk_l"] = None
        assert "not valid" in gc.bind_phase(rows, 0, 20_000).why

    def test_a_new_connection_inside_the_phase(self):
        assert "another connection" in gc.bind_phase(perf_rows(-12_000, 24_000, conn=lambda t: 2 if t < 9_000 else 3), 0, 20_000).why


# ═══ R562: page, clocks and the real phase edges ═══
def gesture(start, end, changes, gid=1, part=1, final=True, seq=None):
    """A camera mark from change times (its own sequence number)."""
    ch = sorted(changes)
    breaks = [[a, b] for a, b in zip(ch, ch[1:]) if b - a > 100]
    gaps = [b - a for a, b in zip(ch, ch[1:])]
    return {"tag": "browser.mark", "page": "P", "mark": "camera", "gesture": gid, "input": "pointer", "part": part, "final": final,
            "start": start, "end": end, "starts": 1, "changes": len(ch), "first_change": ch[0] if ch else None,
            "last_change": ch[-1] if ch else None, "max_change_gap_ms": max(gaps, default=0), "breaks": breaks, "t": end,
            "seq": seq if seq is not None else gid * 100 + part}


class TestR562:
    def _trace(self, lead=60_000):
        """A Mac 60 s ahead: an earlier light window and the true heavy one."""
        light = perf_rows(100_000 - 12_000, 130_000, extra=lambda t: {"age_h": {"10": 90}, "age_max_ms": 10})
        heavy = perf_rows(130_000, 190_000, extra=lambda t: {"age_h": {"100": 90}, "age_max_ms": 100})
        marks = [gesture(160_000, 180_000, list(range(160_000, 180_001, 50)))]
        return light + heavy + marks

    def test_a_clock_lead_selects_the_true_rows_from_the_page_marks(self):
        tr = self._trace()
        rows = gr.page_rows(tr, "P")
        ph = gr.evaluate_phase(rows, {"name": "camera", "kind": "camera", "mode": "baseline", "span_page": (150_000, 190_000)}, [])
        assert ph["window"]["window"] == (160_000, 180_000)
        assert ph["visible"]["status_age_ms"]["target_p95_lt_50"] == "NOT MET"
        # the unconverted VM window (R562's failing reading) would pick the light rows
        old = gr.visible_page({"wall_entry": 100_000, "wall_exit": 120_000}, rows["viewer.perf"], [], [])
        assert old["status_age_ms"]["target_p95_lt_50"] == "met"

    def test_a_foreign_page_never_fills_the_bound_page(self):
        tr = [dict(r, page="other") for r in self._trace()]
        rows = gr.page_rows(tr, "P")
        assert rows["viewer.perf"] == [] and "mark" not in rows
        ph = gr.evaluate_phase(rows, {"name": "camera", "kind": "camera", "mode": "check", "span_page": (150_000, 190_000)}, [])
        assert ph["status"] == "not proven" and ph["why"] == "no camera gesture in the step"

    def test_two_live_pages_of_the_device_bind_none(self):
        tr = [dict(r, device="D", t_wall_ns=10, build="b") for r in perf_rows(0, 9_000)] + \
             [dict(r, device="D", t_wall_ns=10, page="Q", build="b") for r in perf_rows(0, 9_000)]
        assert not gr.bind_page(tr, "D", "b", 0)["ok"]
        one = [dict(r, device="D", t_wall_ns=10, build="b") for r in perf_rows(0, 9_000)]
        assert gr.bind_page(one, "D", "b", 0) == {"ok": True, "page": "P", "builds": ["b"], "conns": ["2"]}
        assert not gr.bind_page(one, "D", "other-build", 0)["ok"]

    def test_a_reload_mid_phase_leaves_the_gesture_unended(self):
        tr = perf_rows(140_000, 190_000) + [gesture(160_000, None, list(range(160_000, 170_000, 50)), final=False)]
        rows = gr.page_rows(tr, "P")
        ph = gr.evaluate_phase(rows, {"name": "camera", "kind": "camera", "mode": "baseline", "span_page": (150_000, 190_000)}, [])
        assert ph["status"] == "not proven" and "the final part is missing" in ph["why"]

    def test_no_binding_without_pairs(self):
        tr = [dict(r, hb_pairs=[]) for r in perf_rows(140_000, 190_000)] + [gesture(160_000, 180_000, list(range(160_000, 180_001, 50)))]
        ph = gr.evaluate_phase(gr.page_rows(tr, "P"), {"name": "c", "kind": "camera", "mode": "baseline", "span_page": (150_000, 190_000)}, [])
        assert ph["status"] == "not proven" and not ph["binding"]["ok"]

    def test_a_lost_confirmation_is_no_phase(self):
        ph = gr.evaluate_phase(gr.page_rows(perf_rows(140_000, 190_000), "P"),
                               {"name": "c", "kind": "camera", "mode": "baseline", "span_page": (150_000, 190_000)}, [])
        assert ph["status"] == "not proven" and "no camera gesture" in ph["why"]


# ═══ R563 / R564: camera activity, the whole attempt window ═══
class TestCamera:
    def test_r563_a_held_press_without_change_is_no_activity(self):
        a = gr.camera_attempt([gesture(0, 20_000, [])], (-1, 21_000))
        assert a["ok"] and a["window"] == (0, 20_000) and a["activity_ms"] == 0 and not a["enough_activity"]

    def test_r563_two_short_drags_with_a_pause_are_not_twenty_seconds(self):
        a = gr.camera_attempt([gesture(0, 500, [100, 400], gid=1), gesture(19_500, 20_000, [19_600, 19_900], gid=2)], (-1, 21_000))
        # two changes each 300 ms apart inside its gesture: points, no activity
        assert a["window"] == (0, 20_000) and a["activity_ms"] == 0 and not a["enough_activity"]
        assert any(g["ms"] > 19_000 for g in a["gaps_ms"]), "the pause between the gestures is listed"

    def test_r564_a_stall_in_the_gap_stays_in_the_evaluated_window(self):
        ch = list(range(0, 8_001, 50)) + list(range(12_000, 20_001, 50))
        tr = perf_rows(-12_000, 24_000) + [gesture(0, 20_000, ch)] + [
            {"tag": "browser.stall", "page": "P", "win_start": 9_000, "win_end": 11_000, "n": 1, "max_ms": 4000}]
        ph = gr.evaluate_phase(gr.page_rows(tr, "P"), {"name": "c", "kind": "camera", "mode": "baseline", "span_page": (-1, 21_000)}, [])
        assert ph["window"]["window"] == tuple(R564["camera"]["held_gesture"])
        assert ph["window"]["activity_ms"] == R564["camera"]["selected_duration_ms"] == 16_000
        assert ph["window"]["enough_activity"]
        assert ph["visible"]["stalls"]["rows"] == 1, "the stall at 10 s is in the report"
        assert [g["ms"] for g in ph["window"]["gaps_ms"]] == [4000]
        # the control without the break: the same window
        ctl = gr.camera_attempt([gesture(0, 20_000, list(range(0, 20_001, 50)))], (-1, 21_000))
        assert ctl["window"] == (0, 20_000) and ctl["activity_ms"] == 20_000

    def test_the_whole_attempt_from_first_start_to_last_end_never_the_change_span(self):
        tr = perf_rows(-12_000, 24_000) + [gesture(0, 20_000, list(range(2_000, 18_001, 50)))] + [
            {"tag": "browser.stall", "page": "P", "win_start": 500, "win_end": 1_500, "n": 1, "max_ms": 800}]
        ph = gr.evaluate_phase(gr.page_rows(tr, "P"), {"name": "c", "kind": "camera", "mode": "baseline", "span_page": (-1, 21_000)}, [])
        assert ph["window"]["window"] == (0, 20_000) and ph["window"]["activity_ms"] == 16_000
        assert ph["visible"]["stalls"]["rows"] == 1, "a stall before the first change is in the attempt"

    def test_a_long_gesture_in_parts_joins_its_gaps(self):
        ch = list(range(0, 20_001, 300))
        g1 = gesture(0, None, ch[:30], part=1, final=False)
        g2 = gesture(0, 20_000, ch, part=2, final=True)
        g2["breaks"] = [b for b in g2["breaks"] if b[0] >= ch[29]]
        a = gr.camera_attempt([g1, g2], (-1, 21_000))
        assert a["ok"] and a["activity_ms"] == 0, "every gap is 300 ms > 250: no interval longer than a point"


# ═══ idle by absence (v4 §3; R564 Q-G5) ═══
class TestIdle:
    def test_a_quiet_stretch_of_rows_is_idle(self):
        w = gr.idle_window(perf_rows(0, 36_000), [], (0, 40_000))
        assert w["ok"] and w["window"] == (3_000, 36_000)

    @pytest.mark.parametrize("what,change", [
        ("a dialog open at the entry", {"marks": {"seq": 0, "dialogs": 1, "gesture": False, "sim": True, "stray_changes": 0}}),
        ("a gesture held", {"marks": {"seq": 0, "dialogs": 0, "gesture": True, "sim": True, "stray_changes": 0}}),
        ("an input", {"in_n": 1}),
        ("hidden", {"vis": "hidden"}),
        ("a mark", {"marks": {"seq": 1, "dialogs": 0, "gesture": False, "sim": True, "stray_changes": 0}}),
    ])
    def test_anything_in_the_middle_breaks_it(self, what, change):
        rows = perf_rows(0, 45_000, extra=lambda t: change if 21_000 <= t < 24_000 else None)
        w = gr.idle_window(rows, [], (0, 45_000))
        assert not w["ok"], what

    def test_a_lost_row_or_dropped_telemetry_is_no_absence(self):
        rows = [r for r in perf_rows(0, 45_000) if r["win_start"] != 21_000]
        assert not gr.idle_window(rows, [], (0, 45_000))["ok"]
        assert not gr.idle_window(perf_rows(0, 36_000), [{"t_wall_ms": 12_000}], (0, 40_000))["ok"]

    def test_the_simulation_changed_is_no_reference(self):
        rows = perf_rows(0, 45_000, extra=lambda t: {"marks": {"seq": 0, "dialogs": 0, "gesture": False, "sim": t < 21_000, "stray_changes": 0}})
        w = gr.idle_window(rows, [], (0, 45_000))
        assert w["ok"] and w["window"][0] >= 21_000, "no window spans the change"
        rows = perf_rows(0, 40_000, extra=lambda t: {"marks": {"seq": 0, "dialogs": 0, "gesture": False, "sim": t < 18_000, "stray_changes": 0}})
        assert not gr.idle_window(rows, [], (0, 40_000))["ok"]


# ═══ the load on source times (R563 rest, R564, R565) ═══
def fresh(shard, inst, t0, t1, every=40, start_seq=1, lag=10, state_at=None):
    out, s = [], start_seq
    for t in range(t0, t1, every):
        out.append((t + lag, (shard, inst, s, t, round(0.1 + s * 1e-4, 6))))
        s += 1
    return out


def rows_of(*streams, **kw):
    allw = sorted((w for st in streams for w in st), key=lambda x: x[0])
    return word_rows([(rx, [w]) for rx, w in allw], **kw)


CLOCKS = [exact_clock("A"), exact_clock("B")]


class TestLoad:
    def test_two_fresh_shards_are_proven(self):
        pr = rows_of(fresh(0, "A", -2_000, 22_000), fresh(1, "B", -2_000, 22_000))
        v = gr.load_proof(pr, CLOCKS, 0, 20_000)
        assert v["verdict"] == "proven", v
        assert all(s["verdict"] == "proven" for s in v["shards"])

    def test_r563_a_frozen_shard_under_a_live_page_timer(self):
        # A frozen at 0.4 from before E (its one old word, repeated by the
        # countermodel's rows), B growing — the rows chain perfectly
        rows = R563C["rows"]
        a_words = [(r["t"], (0, "A", 1, -500, 0.4)) for r in rows]          # the same word every row: a repeated old vector
        b_words = [(r["t"], (1, "B", i + 1, r["t"] - 10, s["progress"])) for i, r in enumerate(rows)
                   for s in r["shards"] if s["instance"] == "B"]
        v = gr.load_proof(rows_of(a_words, b_words), CLOCKS, 0, 20_000)
        a = next(s for s in v["shards"] if s["instance"] == "A")
        assert v["verdict"] == "NOT proven" and a["verdict"] == "NOT proven"
        assert "no own step made in [E, E + 1 s]" in a["why"]

    def test_r564_backlog_fails_at_the_entry_and_the_follow_up_fresh_control_passes(self):
        bl = R564["shards"]["backlog_rows"]
        pr = word_rows([(r["receipt"], [(w["shard"] if isinstance(w["shard"], int) else ("0" if w["shard"] == "A" else "1"),
                                          w["instance"], w["wseq"], w["wt"], w["progress"]) for w in r["shards"]]) for r in bl],
                       shards=(("0", "A1"), ("1", "B1")))
        for r in pr:
            for s in r["w"]:
                s["shard"] = 0 if s["instance"] == "A1" else 1
        v = gr.load_proof(pr, [exact_clock("A1"), exact_clock("B1")], 0, 20_000)
        a = next(s for s in v["shards"] if s["instance"] == "A1")
        b = next(s for s in v["shards"] if s["instance"] == "B1")
        assert a["verdict"] == "NOT proven"
        assert "no own step made in [E, E + 1 s]" in a["why"] and "no own follow-up step" in a["why"]
        assert b["verdict"] == "proven", b
        assert R565["shards"]["R564_backlog_A"]["admitted"] is False and R565["shards"]["fresh_B_control"]["admitted"] is True
        # its delivery ages are flagged as backlog — it still counts at its source time only
        assert a["delivery"]["backlog"] > 0

    def test_a_missing_shard(self):
        pr = rows_of(fresh(0, "A", -2_000, 22_000))
        for r in pr:
            r["expect"]["shards"][1] = {"shard": 1, "instance": None, "state": "missing"}
        v = gr.load_proof(pr, CLOCKS, 0, 20_000)
        assert v["verdict"] == "NOT proven" and "missing" in v["shards"][1]["why"]

    def test_a_replacement_under_the_same_request(self):
        pr = rows_of(fresh(0, "A", -2_000, 22_000), fresh(1, "B", -2_000, 22_000))
        pr[len(pr) // 2]["expect"]["replaced"] = [{"shard": 1, "instance": "B0", "gen": 0}]
        assert gr.load_proof(pr, CLOCKS, 0, 20_000)["verdict"] == "NOT proven"

    def test_an_early_end_before_the_exit(self):
        a = fresh(0, "A", -2_000, 15_000) + [(15_010, (0, "A", 99_999, 15_000, 1.0, "ended"))]
        v = gr.load_proof(rows_of(a, fresh(1, "B", -2_000, 22_000)), CLOCKS, 0, 20_000)
        sa = v["shards"][0]
        assert v["verdict"] == "NOT proven" and "ended before the exit" in sa["why"]

    def test_a_follow_up_only_after_x_plus_one_second_is_none(self):
        a = fresh(0, "A", -2_000, 20_000) + [(21_600, (0, "A", 99_999, 21_500, 0.9))]
        v = gr.load_proof(rows_of(a, fresh(1, "B", -2_000, 22_000)), CLOCKS, 0, 20_000)
        assert "no own follow-up step" in v["shards"][0]["why"]

    def test_a_gap_over_one_second_on_source_times(self):
        a = fresh(0, "A", -2_000, 8_000) + fresh(0, "A", 9_200, 22_000, start_seq=1000)
        v = gr.load_proof(rows_of(a, fresh(1, "B", -2_000, 22_000)), CLOCKS, 0, 20_000)
        assert "step gap" in v["shards"][0]["why"]

    def test_no_relation_before_the_entry_is_open_and_a_later_exchange_admits_nothing(self):
        pr = rows_of(fresh(0, "A", -2_000, 22_000), fresh(1, "B", -2_000, 22_000))
        v = gr.load_proof(pr, [exact_clock("A"), {**exact_clock("B"), "p0": 5_000, "w": 5_000, "p1": 5_000}], 0, 20_000)
        assert v["verdict"] == "OPEN" and v["shards"][1]["verdict"] == "OPEN"

    def test_a_contradicting_later_exchange_unbinds_the_instance(self):
        pr = rows_of(fresh(0, "A", -2_000, 22_000), fresh(1, "B", -2_000, 22_000))
        later = {"n": 9, "instance": "B", "p0": 10_000, "w": 10_500, "p1": 10_001}
        v = gr.load_proof(pr, CLOCKS + [later], 0, 20_000)
        assert v["shards"][1]["verdict"] == "OPEN" and "contradicts" in v["shards"][1]["why"]

    def test_two_requests_around_the_phase(self):
        pr = rows_of(fresh(0, "A", -2_000, 22_000)) + rows_of(fresh(0, "A", 10_000, 22_000, start_seq=5000), rid=8)
        assert "more than one check request" in gr.load_proof(pr, CLOCKS, 0, 20_000)["why"]


# ═══ R565 Q-G6: the worker relation and the delivery age ═══
class TestQG6:
    def test_the_forwarded_exchange_bounds_the_relation(self):
        rel, why = gc.worker_relation([{"n": 1, "instance": "S", "p0": 1000, "w": 1510, "p1": 1020}], "S", 1500, slack=0)
        assert why is None and (rel.lo, rel.hi) == tuple(R565["Q_G6"]["worker_relation_example"]) == (490, 510)
        assert gc.source_interval(1800, rel) == tuple(R565["Q_G6"]["source_interval_example"]) == (1290, 1310)

    def test_the_delivery_age_is_an_interval_with_three_classes(self):
        for case in R565["Q_G6"]["age_checks"]:
            lo, hi = case["age_interval_ms"]
            age = gc.delivery_age(1000, (1000 - hi, 1000 - lo))
            assert age == (lo, hi)
            want = {"within_bound": "within", "threshold_unresolved": "unclear", "definite_backlog": "backlog"}[case["result"]]
            assert gc.backlog_class(age) == want
        assert gc.backlog_class((200, 400)) == "unclear", "[200, 400] is never '200 ms, no backlog'"

    def test_an_answer_of_the_old_instance_never_binds_its_replacement(self):
        rel, why = gc.worker_relation([{"n": 1, "instance": "old", "p0": 0, "w": 0, "p1": 1}], "new", 100)
        assert rel is None and "no clock exchange of instance new" in why


# ═══ the action chain (v2 §1, v3 §4; R562 MT562-02, R566 MT-I84) ═══
def action(**kw):
    run = {"id": 7, "state": "sent"}
    obs = lambda gen, tp, prev: {"gen": gen, "t_pub_ms": tp, "prev_gen": gen - 1, "prev_t_pub_ms": prev, "run": run, "conn": 2,
                                 "state": {"interp": 3, "paused": True}, "t": 10_200}
    a = {"action": "pause", "req_id": "t-1", "via": "pointer", "outcome": "done", "release": "released", "t_down": 10_000,
         "t_up": 10_060, "t_fire": 10_070, "t_sent_seen": 10_075, "t_reply": 10_090, "t_status": 10_200, "effect_at_fire": False,
         "before": {"interp": 2, "paused": False}, "run": run, "conn": 2,
         "status": obs(12, 10_400 + 50, 10_300 + 50), "status2": obs(13, 10_433 + 50, 10_400 + 50)}
    a.update(kw)
    return a


class TestActions:
    rows = perf_rows(-2_000, 24_000)

    def test_a_pause_tap_with_its_effect_recorded_after_the_fire(self):
        r = gr.action_result(action(), self.rows)
        assert r["measurement_valid"] and r["recorded_after_fire"] == "yes" and r["observation"] == "first"
        assert r["ms"]["down_to_fire"] == 70 and r["ms"]["fire_to_sent_seen"] == 5
        assert r["attribution"].startswith("not proven"), "causality is never claimed"

    def test_the_next_observation_proves_it_when_the_first_cannot(self):
        a = action()
        a["status"]["prev_t_pub_ms"] = 10_050 + 50          # its lower bound before the fire
        r = gr.action_result(a, self.rows)
        assert r["measurement_valid"] and r["observation"] == "next"

    def test_r566_an_effect_published_before_the_fire(self):
        # Codex: down 10 000, fire 10 350; the idle publication of 10 250, its
        # predecessor 10 150 — both before the fire: never "after the tap"
        a = action(action="abort", t_fire=10_350, t_up=10_340,
                   status={"gen": 12, "t_pub_ms": 10_250 + 50, "prev_gen": 11, "prev_t_pub_ms": 10_150 + 50,
                           "run": {"id": 7, "state": "sent"}, "conn": 2}, status2=None)
        r = gr.action_result(a, self.rows)
        assert not r["measurement_valid"] and r["recorded_after_fire"] == "no"

    def test_r566_the_probe_rows_never_pass(self):
        probe = json.loads((FIX / "maschinentag.r566.codex-action-probe.json").read_text())
        perf = perf_rows(-12_000, 24_000, theta=0, worker=0, leg_out=1, leg_back=1)
        for case in ("different_run_supplies_effect", "effect_published_before_fire",
                     "reply_and_effect_before_release", "keyboard_after_cancelled_disabled_press"):
            for row in probe[case]:
                r = gr.action_result(row["fields"], perf)
                assert not r["measurement_valid"], (case, r)

    def test_r566_a_row_without_its_effect_stamp(self):
        r = gr.action_result(action(t_status=None), self.rows)
        assert not r["measurement_valid"] and any("t_status" in w for w in r["why_not"])

    @pytest.mark.parametrize("change,why", [
        ({"via": "other"}, "not a tap"), ({"outcome": "no_effect"}, "outcome"), ({"effect_at_fire": True}, "already"),
        ({"before": {"interp": 3, "paused": True}}, "not RUNNING"), ({"before": {"interp": 1, "paused": False}}, "not RUNNING"),
        ({"release": "missing"}, "release"), ({"t_up": None}, "missing"),
        ({"conn": 3}, "another connection"), ({"run": {"id": 6, "state": "sent"}}, "wrong run"),
    ])
    def test_what_never_makes_a_valid_measurement(self, change, why):
        r = gr.action_result(action(**change), self.rows)
        assert not r["measurement_valid"] and any(why in w for w in r["why_not"]), r["why_not"]

    def test_the_report_takes_exactly_the_steps_request(self, tmp_path):
        rows = [dict(r) for r in self.rows]
        acts = [dict(action(req_id=k), tag="browser.action", page="P") for k in ("t-1", "t-2")]
        (tmp_path / "trace.ndjson").write_text("\n".join(json.dumps(r) for r in rows + acts))
        steps = [{"name": "check-pause", "kind": "action", "action": "pause", "page": "P", "req_id": "t-2"},
                 {"name": "check-abort", "kind": "action", "action": "abort", "page": "P"}]
        (tmp_path / "session.json").write_text(json.dumps({"steps": steps}))
        rep = gr.report(tmp_path)
        assert [a["req_id"] for a in rep["actions"]] == ["t-2", None]
        assert not rep["actions"][1]["measurement_valid"], "no req_id: no action, never all actions of the page"


# ═══ the report end to end on a synthetic run ═══
def test_report_end_to_end(tmp_path):
    t0 = 1_000_000.0
    rows = perf_rows(t0 - 12_000, t0 + 60_000, theta=-t0 + 5_000_000)        # gateway clock far from the page's
    camera = gesture(t0 + 5_000, t0 + 25_000, [t0 + 5_000 + k for k in range(0, 20_001, 40)])
    prog = rows_of(fresh(0, "A", int(t0) - 2_000, int(t0) + 28_000), fresh(1, "B", int(t0) - 2_000, int(t0) + 28_000))
    clocks = [dict(exact_clock("A", at=t0 - 5_000), tag="browser.collision.clock", page="P"),
              dict(exact_clock("B", at=t0 - 5_000), tag="browser.collision.clock", page="P")]
    for r in prog:
        r.update(tag="browser.collision.progress", page="P")
    # the gateway is 4 000 000 ms ahead of the page: page t0 + 10 s = gateway 5 010 000
    lag = {"tag": "lag.window", "pid": 123, "t_mono_ms": 5_010_000.0 - 1_000_000.0, "window_ms": 30}
    boot = {"tag": "boot", "pid": 123, "t0_mono": 1_000.0}
    trace = rows + [camera] + prog + clocks + [boot, lag] + wd_trace(4_980_000, 5_070_000) + [sweep_start()]
    (tmp_path / "trace.ndjson").write_text("\n".join(json.dumps(r) for r in trace))
    g = lambda page_t: page_t + (-t0 + 5_000_000)
    session = {"device": "D", "steps": [
        {"name": "check-camera", "kind": "camera", "mode": "check", "page": "P", "g0": g(t0 + 4_000), "g1": g(t0 + 26_000)}]}
    (tmp_path / "session.json").write_text(json.dumps(session))
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "gateway.log").write_text("")     # read, no [HB…] line
    rep = gr.report(tmp_path)
    ph = rep["phases"][0]
    assert ph["status"] == "valid attempt", ph.get("problems")
    assert ph["load"]["verdict"] == "proven"
    # the lag window lies at page t0 + 10 s (± the relation): inside the camera window
    assert [e["kind"] for e in ph["gateway_events"]["IN"]] == ["lag.window"]


# ═══ the advisor's gaps: the simulation per phase, the run's requests, the watchdog, truncated rows ═══
class TestSimState:
    def test_a_baseline_with_the_simulation_on_is_no_baseline(self):
        tr = perf_rows(-12_000, 24_000) + [gesture(0, 20_000, list(range(0, 20_001, 50)))]      # rows: sim ON
        ph = gr.evaluate_phase(gr.page_rows(tr, "P"), {"name": "c", "kind": "camera", "mode": "baseline", "span_page": (-1, 21_000)}, [])
        assert ph["status"] == "not proven" and any("not OFF" in p for p in ph["problems"])
        ph = gr.evaluate_phase(gr.page_rows(tr, "P"), {"name": "c", "kind": "camera", "mode": "check", "span_page": (-1, 21_000)}, [])
        assert not any("simulation" in p for p in ph["problems"])

    def test_a_switch_inside_the_window(self):
        tr = perf_rows(-12_000, 24_000) + [gesture(0, 20_000, list(range(0, 20_001, 50))),
                                            {"tag": "browser.mark", "page": "P", "mark": "sim", "on": True, "t": 9_000}]
        assert gr.sim_state(gr.page_rows(tr, "P")["viewer.perf"], gr.page_rows(tr, "P")["mark"], 0, 20_000, "check") \
            == "the simulation switched inside the window"


class TestRunRequests:
    def test_the_cancelled_idle_check_then_the_run_check(self):
        idle_words = fresh(0, "A", -8_000, -3_000) + [(100, (0, "A", 99_999, -2_900, 0.3, "cancelled"))]
        run = fresh(0, "A", -2_000, 22_000, start_seq=200_000) + fresh(1, "B", -2_000, 22_000, start_seq=1)
        pr = rows_of(idle_words, rid=5) + rows_of(run, rid=6)
        v = gr.load_proof(pr, CLOCKS, 0, 20_000)
        assert v["verdict"] == "proven" and v["request"] == 6, v

    def test_provisional_to_full_inside_the_window_is_a_replacement(self):
        prov = fresh(0, "A", -2_000, 9_000) + fresh(1, "B", -2_000, 9_000, start_seq=1)
        full = fresh(0, "A", 9_100, 22_000, start_seq=50_000) + fresh(1, "B", 9_100, 22_000, start_seq=50_000)
        v = gr.load_proof(rows_of(prov, rid=7) + rows_of(full, rid=8), CLOCKS, 0, 20_000)
        assert v["verdict"] == "NOT proven" and "provisional" in v["why"]


class TestWatchdog:
    """R566 MT-I87: a missing file, a rotation, read gaps, no closing proof
    and a silent channel are never "bound"."""
    REL = gc.Relation(45, 55)          # gateway − page
    HEAD = {"ino": 77, "line": "[HB-RECV] +12ms watchdog ready, instrumentation active"}

    def trace(self, t0=-10_000, t1=30_000, pid=9, hb_ok=True):
        return [{"tag": "boot", "proc": "hal_watchdog", "pid": pid, "t0_mono": 0.0, "t_mono_ms": -60_000.0}] + [
            {"tag": "wd.tick_summary", "pid": pid, "t_mono_ms": float(t), "hb_ok": hb_ok, "msgs": 30} for t in range(t0, t1, 1_000)]

    def reads(self, extra=None, t0=-5_000, t1=26_000, every=250, ino=77):
        out = []
        for t in range(t0, t1, every):
            r = {"t_before": float(t), "t_after": float(t) + 2, "ok": True, "ino": ino, "size": 100, "lines": []}
            if extra and t in extra:
                r["lines"] = [extra[t]]
            out.append(r)
        return out

    def wd(self, reads, head=None):
        return {"reads": reads, "head": head or self.HEAD}

    def test_r567_an_earlier_written_line_proves_no_gap_free_phase(self):
        # R566 accepted "an unrelated line proves the channel" — R567: no
        # positive bound from today's silent channel, even after a write
        r = gr.watchdog_bound(self.wd(self.reads({-4_000: "[HB-RISING] +5ms True-to-True gap 210ms"})), self.trace(), self.REL, 0, 20_000)
        assert r["status"] == "not proven" and "no positive receipt record" in r["why"], r

    def test_r566_a_never_created_log_is_not_proven(self, tmp_path):
        import checks_guided as cg
        t = [-5_000.0]
        tail = cg.LogTail(tmp_path / "never-created.log", lambda: t[0])
        for n in range(-5_000, 26_001, 250):
            t[0] = float(n); tail.poll()
        r = gr.watchdog_bound({"reads": tail.reads, "head": tail.head}, self.trace(), self.REL, 0, 20_000)
        assert r["status"] == "not proven", r
        probe = json.loads((FIX / "maschinentag.r566.codex-probe.json").read_text())
        assert probe["missing_watchdog_file"]["status"] == "bound", "the reviewer's finding on the old code"

    def test_a_silent_channel_is_not_proven(self):
        r = gr.watchdog_bound(self.wd(self.reads()), self.trace(), self.REL, 0, 20_000)
        assert r["status"] == "not proven" and "no positive receipt record" in r["why"]

    def test_a_gap_placed_by_the_reads_around_it(self):
        r = gr.watchdog_bound(self.wd(self.reads({10_000: "[HB-RISING] +99ms True-to-True gap 260ms"})), self.trace(), self.REL, 0, 20_000)
        assert r["status"] == "GAPS" and r["gaps"][0]["class"] == "IN"

    def test_a_gap_read_after_the_exit_that_reaches_into_the_phase_is_open(self):
        r = gr.watchdog_bound(self.wd(self.reads({20_250: "[HB-RISING] +99ms True-to-True gap 260ms"})), self.trace(), self.REL, 0, 20_000)
        assert r["status"] == "GAPS" and r["gaps"][0]["class"] == "OPEN"

    @pytest.mark.parametrize("what", ["failed read", "rotated", "shorter", "read gap", "no closing", "late start",
                                      "another process", "head", "no ticks"])
    def test_what_is_never_a_bound(self, what):
        line = {-4_000: "[HB-RISING] +5ms True-to-True gap 210ms"}
        reads, trace, head = self.reads(line), self.trace(), None
        if what == "failed read":
            reads[60] = {**reads[60], "ok": False, "why": "missing"}
        elif what == "rotated":
            for r in reads[60:]:
                r["ino"] = 78
        elif what == "shorter":
            reads[60] = {**reads[60], "size": 10}
        elif what == "read gap":
            reads = [r for r in reads if not (8_000 <= r["t_before"] <= 10_000)]
        elif what == "no closing":
            trace = self.trace(t1=20_400)
        elif what == "late start":
            reads = [r for r in reads if r["t_before"] >= 1_000]
        elif what == "another process":
            trace = trace + [{"tag": "boot", "proc": "hal_watchdog", "pid": 10, "t0_mono": 0.0, "t_mono_ms": 5_000.0}]
        elif what == "head":
            head = {"ino": 77, "line": "  +5ms hb=T"}
        elif what == "no ticks":
            trace = self.trace(t0=12_000)
        r = gr.watchdog_bound(self.wd(reads, head), trace, self.REL, 0, 20_000)
        assert r["status"] == "not proven", (what, r)


def test_truncated_browser_rows_are_named(tmp_path):
    (tmp_path / "trace.ndjson").write_text("\n".join(json.dumps(r) for r in [
        {"tag": "browser.viewer.perf", "truncated": True, "msg": ""}, {"tag": "gateway.x", "truncated": True}]))
    (tmp_path / "session.json").write_text(json.dumps({"steps": []}))
    assert gr.report(tmp_path)["truncated_browser_rows"] == {"n": 1, "tags": ["browser.viewer.perf"]}


@pytest.mark.parametrize("probe,result", [("maschinentag.r564.codex-probes.py", "maschinentag.r564.codex-probes.json"),
                                          ("maschinentag.r565.codex-probes.py", "maschinentag.r565.codex-probes.json")])
def test_the_reviewers_probes_still_give_the_fixtures_used_here(probe, result):
    """The data shapes above are the reviewer's own (its probe files, run
    unchanged): their outputs are the fixtures these tests read."""
    import subprocess
    r = subprocess.run([sys.executable, "-I", str(FIX / probe)], capture_output=True, text=True, cwd=str(FIX), check=True)
    assert json.loads(r.stdout) == json.loads((FIX / result).read_text())


# ═══ Codex R566: the counter-cases, permanent ═══
R566 = json.loads((FIX / "maschinentag.r566.codex-probe.json").read_text())


class TestR566Clock:
    """MT-I85: an exchange or a pair that straddles the entry is checked for
    contradiction — never used to narrow, never skipped."""
    PR = None

    def pr(self):
        return rows_of(fresh(0, "A", -2_000, 22_000), fresh(1, "B", -2_000, 22_000))

    def test_the_fresh_control_and_a_harmless_straddling_exchange(self):
        assert gr.load_proof(self.pr(), CLOCKS, 0, 20_000)["verdict"] == "proven" == R566["load_control"]
        ok = CLOCKS + [{"instance": "A", "n": 2, "p0": -10, "w": 45, "p1": 100}]
        assert gr.load_proof(self.pr(), ok, 0, 20_000)["verdict"] == "proven"

    def test_a_contradicting_exchange_that_straddles_the_entry(self):
        cross = CLOCKS + [{"instance": "A", "n": 2, "p0": -10, "w": 10_100, "p1": 100}]
        assert R566["clock_straddles_entry"] == "proven", "the reviewer's finding on the old code"
        assert gr.load_proof(self.pr(), cross, 0, 20_000)["verdict"] == "OPEN"
        late = CLOCKS + [{"instance": "A", "n": 2, "p0": 10, "w": 10_100, "p1": 100}]
        assert gr.load_proof(self.pr(), late, 0, 20_000)["verdict"] == "OPEN" == R566["same_contradiction_started_after_entry"]

    def test_a_gateway_pair_straddling_the_entry_is_checked(self):
        rows = perf_rows(-12_000, 24_000)
        wide = {"tag": "browser.viewer.perf", "page": "P", "win_start": -400, "win_end": -390, "win_ms": 10, "vis": "visible",
                "vis_changes": 0, "clk_l": 300.0, "clk_u": 700.0, "clk_conflicts": 0, "clk_gen": 1, "conn": 2,
                "hb_pairs": [{"seq": 9_999, "hs": -50 + 500 - 100, "hr": -50 + 500 + 100, "g": -50 + 50, "pid": 123}]}
        ctl = gc.bind_phase(rows + [wide], 0, 20_000)
        assert ctl.ok, "a harmless straddling pair changes nothing"
        wide["hb_pairs"][0]["g"] = -50 + 5_000                  # a contradicting one
        b = gc.bind_phase(rows + [wide], 0, 20_000)
        assert not b.ok and "contradicts" in b.why


class TestR566Completeness:
    """MT-I86: missing camera parts never add activity; the expected shard
    set is whole or nothing passes."""
    ROWS = json.loads((FIX / "maschinentag.r566.codex-camera-rows.json").read_text())

    def marks(self):
        return [dict(r["fields"], tag="browser.mark", page="P") for r in self.ROWS]

    def test_the_real_split_gesture_whole_and_with_its_first_part_lost(self):
        ms = [m for m in self.marks() if m.get("mark") == "camera"]
        whole = gr.camera_attempt(ms, (-1, 21_000))
        assert whole["ok"] and whole["activity_ms"] == 12_000 and not whole["enough_activity"]
        lost = gr.camera_attempt([m for m in ms if m["part"] != 1], (-1, 21_000))
        assert not lost["ok"] and "parts [2]" in lost["why"]
        res = json.loads((FIX / "maschinentag.r566.codex-camera-result.json").read_text())
        assert res["lost_first_part"]["enough_activity"], "the reviewer's finding on the old code"

    def test_a_final_mark_naming_a_gap_no_break_shows(self):
        m = gesture(0, 20_000, list(range(0, 20_001, 50)))
        m.update(part=2, max_change_gap_ms=4_000, breaks=[])
        a = gr.camera_attempt([m], (-1, 21_000))
        assert not a["ok"] and R566["missing_gesture_part"]["enough_activity"]

    def test_a_lost_mark_row_is_seen_by_the_sequence(self):
        ms = self.marks()
        rows = perf_rows(-12_000, 24_000, extra=lambda t: {"marks": {"seq": 0 if t < 0 else 3, "dialogs": 0, "gesture": False,
                                                                       "sim": True, "stray_changes": 0}})
        tr = rows + ms
        assert gr.seq_lost(gr.page_rows(tr, "P"), 0, 20_050) == []
        tr = rows + [m for m in ms if m.get("seq") != 2]
        assert gr.seq_lost(gr.page_rows(tr, "P"), 0, 20_050) == [2]

    def test_k2_with_one_slot_or_none_never_passes(self):
        pr = rows_of(fresh(0, "A", -2_000, 22_000), fresh(1, "B", -2_000, 22_000))
        for r in pr:
            r["expect"]["shards"] = r["expect"]["shards"][:1]
            r["w"] = [s for s in r["w"] if s["shard"] == 0]
        assert gr.load_proof(pr, CLOCKS, 0, 20_000)["verdict"] == "NOT proven"
        assert R566["k2_but_only_one_shard"]["verdict"] == "proven"
        for r in pr:
            r["expect"]["shards"] = []
        assert gr.load_proof(pr, CLOCKS, 0, 20_000)["verdict"] == "NOT proven"
        assert R566["k2_but_empty_expected_list"] == "proven"

    def test_doubled_slots_or_instances(self):
        pr = rows_of(fresh(0, "A", -2_000, 22_000), fresh(1, "B", -2_000, 22_000))
        for r in pr:
            r["expect"]["shards"][1] = {"shard": 0, "instance": "A", "state": "computing"}
        assert gr.load_proof(pr, CLOCKS, 0, 20_000)["verdict"] == "NOT proven"


class TestR566Run:
    """MT-I89: a run phase needs a RUN check of the started run and the
    program running through the window."""

    def trace(self, kind="run", run_gen=3, run=41, cap=None):
        pr = rows_of(fresh(0, "A", -2_000, 22_000), fresh(1, "B", -2_000, 22_000))
        for r in pr:
            r.update(tag="browser.collision.progress", page="P", req_kind=kind, run_gen=run_gen)
        tr = perf_rows(-12_000, 24_000) + [gesture(0, 20_000, list(range(0, 20_001, 50)))] + pr + [sweep_start(cap=cap, run_gen=run_gen)]
        tr += [{**c, "tag": "browser.collision.clock", "page": "P"} for c in CLOCKS]
        tr += [{"tag": "browser.collision.run_check_start", "page": "P", "gen": run_gen, "run": run}]
        return gr.page_rows(tr, "P")

    @staticmethod
    def frames(run_id=41, t0=-3_000, t1=24_000, every=33, stop_at=None, skip=None):
        out, gen = [], 100
        for t in range(t0, t1, every):
            gen += 1
            if skip is not None and gen == skip:
                continue
            ran = stop_at is None or t < stop_at
            out.append({"gen": gen, "t_pub_ms": float(t), "interp": 2 if ran else 1, "paused": False, "run_id": run_id})
        return out

    def step(self, run_id=41):
        return {"name": "check-run-camera", "kind": "run_camera", "mode": "check", "span_page": (-1, 21_000), "run_id": run_id}

    def test_a_run_check_of_the_started_run_running_through(self):
        ph = gr.evaluate_phase(self.trace(), self.step(), [], None, self.frames())
        assert ph["status"] == "valid attempt", ph["problems"]

    def test_r566_an_idle_check_is_no_run_load(self):
        ph = gr.evaluate_phase(self.trace(kind="idle", run_gen=None), self.step(), [], None, self.frames())
        assert ph["status"] == "not proven" and "no RUN check" in ph["load"]["why"]
        assert R566["run_camera_with_only_idle_check"]["status"] == "valid attempt", "the reviewer's finding on the old code"

    def test_another_runs_check(self):
        ph = gr.evaluate_phase(self.trace(run=40), self.step(), [], None, self.frames())
        assert ph["status"] == "not proven" and "not the run started" in ph["load"]["why"]

    @pytest.mark.parametrize("frames,why", [
        ({"stop_at": 12_000}, "not the started run running"), ({"skip": 400}, "not received"),
        ({"run_id": 40}, "not the started run running"), ({"t0": 1_000}, "before the window"),
        ({"t1": 19_000}, "after the window"),
    ])
    def test_the_program_not_proven_running_through(self, frames, why):
        ph = gr.evaluate_phase(self.trace(), self.step(), [], None, self.frames(**frames))
        assert ph["status"] == "not proven" and any(why in p for p in ph["problems"]), ph["problems"]

    def test_no_run_identity(self):
        ph = gr.evaluate_phase(self.trace(), self.step(run_id=None), [], None, self.frames())
        assert ph["status"] == "not proven"


# ═══ Codex R567: the rests, permanent ═══
R567 = json.loads((FIX / "maschinentag.r567.codex-probe.json").read_text())


def test_r567_the_valid_actions_latency_is_its_selected_observations(tmp_path):
    """MT-I84 rest, product AND evaluator: the REAL actionTelemetry.ts (the
    reviewer's probe, run against this tree) makes the row — its first
    adoption 150 ms after the fire is published before the fire; the next
    one, 9750 ms after, is the one recorded after it: bound, adoption and
    latency all from that one; the first raw adoption only labelled."""
    import subprocess
    tree = Path("/home/cnc/lcnc-suite-checks/lcnc-webui")
    env = {"R567_SRC": str(tree / "src"), "R567_OUT": str(tmp_path), "R567_ESBUILD": str(tree / "node_modules/esbuild"),
           "PATH": "/usr/bin:/bin:/usr/local/bin"}
    import os
    env["PATH"] = os.environ.get("PATH", env["PATH"])
    subprocess.run(["node", str(FIX / "maschinentag.r567.codex-action-probe.cjs")], env=env, check=True, capture_output=True)
    rows = json.loads((tmp_path / "action-probe.json").read_text())
    a = rows["next_observation"][0]["fields"]
    assert (a["status"]["t"], a["status2"]["t"]) == (10_500, 20_100), "the product keeps both observations"
    r = gr.action_result(a, perf_rows(-12_000, 24_000, theta=0, worker=0, leg_out=1, leg_back=1))
    assert r["measurement_valid"] and r["observation"] == "next" and r["observation_gen"] == 14
    assert r["ms"]["fire_to_status_adopted"] == 9_750 == a["status2"]["t"] - a["t_fire"]
    lo, hi = r["recording_bound_after_fire_ms"]
    assert 9_600 < lo <= hi < 9_800, (lo, hi)
    assert r["first_adoption"] == {"fire_to_adopted_ms": 150, "selected": False}
    old = json.loads((FIX / "maschinentag.r567.codex-action-probe.json").read_text())["next_observation_report"]
    assert old["ms"]["fire_to_status_adopted"] == 150, "the reviewer's finding on the old code"


def _hb_recv_print_ns(writer):
    """The watchdog's OWN `_hb_recv_print`, taken unchanged from
    hal_watchdog.py (never a model of it)."""
    import ast
    src = Path("/home/cnc/lcnc-suite-checks/lcnc-gateway/hal_watchdog.py").read_text()
    fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "_hb_recv_print")
    ns = {"_hb_recv_log": writer}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "hal_watchdog.py", "exec"), ns)
    return ns["_hb_recv_print"]


@pytest.mark.parametrize("fail", [False, True])
def test_r567_a_swallowed_gap_write_is_never_a_bound(tmp_path, fail):
    import checks_guided as cg
    log = tmp_path / "hal_watchdog.log"
    log.write_text("[HB-RECV] +12ms watchdog ready, instrumentation active\n")

    class Writer:
        def write(self, line):
            if fail and "gap 350ms" in line:
                raise OSError("induced lost diagnostic write")
            with log.open("a") as f:
                return f.write(line)
    hb_print = _hb_recv_print_ns(Writer())
    clock = [-5_000.0]
    tail = cg.LogTail(log, lambda: clock[0])
    for t in range(-5_000, 26_000, 250):
        clock[0] = float(t)
        if t == -4_000:
            hb_print("[HB-RISING] +2000ms True-to-True gap 210ms")
        if t == 10_000:
            hb_print("[HB-RISING] +16000ms True-to-True gap 350ms")
        tail.poll()
    wd = TestWatchdog()
    r = gr.watchdog_bound({"head": tail.head, "reads": tail.reads}, wd.trace(), wd.REL, 0, 20_000)
    if fail:
        assert r["status"] == "not proven", r
        assert R567["watchdog_lost_gap_write"]["status"] == "bound", "the reviewer's finding on the old code"
    else:
        assert r["status"] == "GAPS" and r["gaps"][0]["class"] == "IN"


def test_r567_the_spot_and_the_final_judgement_agree_on_identical_sources(tmp_path):
    """MT-I89 rest B: the driver's on-the-spot judgement and the final report
    from the SAME sources — an HB-WAKE at the entry makes both OPEN; without
    the gateway log both say its events are unknown."""
    import checks_guided as cg
    from types import SimpleNamespace
    case = TestR566Run()
    rows = case.trace()
    trace = [r for rs in rows.values() for r in rs] + [
        {"tag": "boot", "proc": "gateway", "pid": 123, "t0_mono": 0, "t_mono_ms": 0}, {"tag": "boot.start", "pid": 123, "t_mono_ms": 0}] \
        + wd_trace(-15_000, 30_000)
    rec = {"name": "check-run-camera", "kind": "run_camera", "mode": "check", "page": "P", "run_id": 41, "g0": -1, "g1": 21_000}
    for hb in (["[HB-WAKE] +50ms drift=70ms"], [], None):
        d = tmp_path / str(len(hb) if hb is not None else "none")
        d.mkdir()
        gwlog = SimpleNamespace(source=lambda hb=hb: hb, poll=lambda: None) if hb is not None else None
        gw = SimpleNamespace(error=None, safety_trip=None, frames_log=case.frames())
        s = cg.Session(gw, SimpleNamespace(records=trace, poll=lambda: []), None, device_id="D", build="B", out=d, gwlog=gwlog)
        s.page = "P"
        spot = s._evaluate(rec)
        (d / "session.json").write_text(json.dumps({"steps": [rec]}))
        (d / "trace.ndjson").write_text("\n".join(json.dumps(r) for r in trace))
        (d / "driver_status.json").write_text(json.dumps(case.frames()))
        if hb is not None:
            (d / "logs").mkdir()
            (d / "logs" / "gateway.log").write_text("\n".join(hb) + "\n")
        final = gr.report(d)["phases"][0]
        assert (spot["status"], spot["problems"]) == (final["status"], final["problems"]), (hb, spot, final)
        if hb:
            assert spot["status"] == "not proven" and any("OPEN at the edges" in p for p in spot["problems"])
        elif hb == []:
            assert spot["status"] == "valid attempt"
        else:
            assert any("events are unknown" in p for p in spot["problems"])
    assert R567["onsite_vs_final_HB_WAKE"]["onsite"]["status"] == "valid attempt", "the reviewer's finding on the old code"


# ═══ the watchdog's own receipt record (Q567-C1, R570): wd.tick_summary in the report ═══
GW_DIR = "/home/cnc/lcnc-suite-checks/lcnc-gateway"


def _tracker_mods():
    sys.path.insert(0, GW_DIR)
    import hal_hb_gap                       # noqa: E402 — stdlib only, no HAL
    import test_hal_hb_gap as ref           # noqa: E402 — the REFERENCE reader phase_bound
    return hal_hb_gap, ref


class TestWatchdogSummary:
    MS = 1_000_000
    REL = gc.Relation(45, 55)               # gateway − page (ms)
    T0 = 7_000_000_000_123                  # the watchdog's CLOCK_MONOTONIC at its start (ns)

    def make(self, every_ms=33.4, n=900, snap_every=10, gaps=(), pid=4242):
        """A real HbGapTracker driven by an injected clock: n True receipts
        `every_ms` apart (a gap {i: extra_ms} delays receipt i), a summary
        every `snap_every` receipts; returned as trace rows with the boot
        anchor on the SAME clock (anchor + t_mono_ms = the stamp ≥ t1)."""
        hb, ref = _tracker_mods()
        clock = ref.Clock(self.T0)
        t = hb.HbGapTracker(clock, pid=pid)
        anchor_ms = self.T0 / 1e6 - 500.0
        rows = [{"tag": "boot", "proc": "hal_watchdog", "pid": pid, "t0_mono": anchor_ms / 1000, "t_mono_ms": 0.0}]
        gaps = dict(gaps)
        for i in range(n):
            clock.step(every_ms + gaps.get(i, 0))
            t.true_receipt()
            if (i + 1) % snap_every == 0:
                s = t.snapshot()
                rows.append({"tag": "wd.tick_summary", "pid": pid, "t_mono_ms": s["t1_ns"] / 1e6 - anchor_ms + 0.005, **s})
        return rows

    def page_window(self, rows, i0, i1):
        """A page phase whose gateway superset [entry+lo, exit+hi] lies
        inside summaries i0..i1 (the relation subtracted)."""
        s = [r for r in rows if r["tag"] == "wd.tick_summary"]
        entry = s[i0]["t1_ns"] / 1e6 + 1 - self.REL.lo
        exit_ = s[i1]["t0_ns"] / 1e6 - 1 - self.REL.hi
        return entry, exit_

    def test_a_steady_cadence_is_bound_and_met(self):
        rows = self.make()
        e, x = self.page_window(rows, 5, 60)
        r = gr.watchdog_summary_bound(rows, self.REL, e, x)
        assert r["status"] == "bound" and r["bound_ms"] <= 34 and r["target_lt_201"] is True, r

    def test_a_260_ms_gap_inside_misses_the_target(self):
        rows = self.make(gaps={300: 226.6})
        e, x = self.page_window(rows, 5, 60)
        r = gr.watchdog_summary_bound(rows, self.REL, e, x)
        assert r["status"] == "bound" and r["bound_ms"] == 260 and r["target_lt_201"] is False, r

    def test_a_gap_open_at_the_exit_is_counted_to_the_next_summary(self):
        # the gap begins inside and is still open when the window ends: the
        # chain runs to the first summary ending after the exit
        rows = self.make(gaps={600: 300.0}, snap_every=1)
        s = [r for r in rows if r["tag"] == "wd.tick_summary"]
        e = s[100]["t1_ns"] / 1e6 + 1 - self.REL.lo
        x = s[599]["t1_ns"] / 1e6 + 100 - self.REL.hi            # 100 ms into the 333 ms gap
        r = gr.watchdog_summary_bound(rows, self.REL, e, x)
        assert r["status"] == "bound" and r["bound_ms"] >= 300 and r["target_lt_201"] is False, r

    @pytest.mark.parametrize("what", ["missing seq", "broken chain", "gap_err", "foreign boot", "no true before",
                                      "clock", "no anchor", "old watchdog", "chain ends early"])
    def test_what_is_never_a_bound(self, what):
        rows = self.make()
        e, x = self.page_window(rows, 5, 60)
        s = [r for r in rows if r["tag"] == "wd.tick_summary"]
        if what == "missing seq":
            rows.remove(s[30])
        elif what == "broken chain":
            s[30]["t0_ns"] += 1
        elif what == "gap_err":
            s[30]["gap_err"] = "OSError"
        elif what == "foreign boot":
            rows.append({**s[30], "boot": "9:1", "seq": 1})
        elif what == "no true before":
            for r in s[:20]:
                r["last_true_ns"] = None
            e, x = self.page_window(rows, 2, 60)
            for r in s[:3]:
                rows.remove(r)
        elif what == "clock":
            rows[0]["t0_mono"] += 1.0                            # the stamps one second off the summaries' clock
        elif what == "no anchor":
            rows.pop(0)
        elif what == "old watchdog":
            rows = [rows[0]] + [{k: v for k, v in r.items() if k not in ("seq", "t0_ns", "t1_ns")} for r in s]
        elif what == "chain ends early":
            for r in s[58:]:
                rows.remove(r)
            x = s[57]["t1_ns"] / 1e6 + 10 - self.REL.hi
        r = gr.watchdog_summary_bound(rows, self.REL, e, x)
        assert r["status"] == "not proven" and r["why"], (what, r)

    def test_equal_to_the_reference_reader(self):
        """`summary_chain` and the reference `phase_bound` of
        test_hal_hb_gap.py on the same rows: random cadences, gaps, lost
        summaries, errors, a second boot and windows — the same answer."""
        import random
        hb, ref = _tracker_mods()
        rnd = random.Random(570)
        n_bound = n_none = 0
        for case in range(150):
            clock = ref.Clock(self.T0 + rnd.randrange(10**9))
            rows = []
            t = hb.HbGapTracker(clock, pid=1)
            for i in range(rnd.randrange(60, 300)):
                clock.step(rnd.choice([33.4, 33.4, 33.4, 70, 120, 250, 0.5]))
                if rnd.random() < 0.85:
                    t.true_receipt()
                if rnd.random() < 0.2:
                    rows.append(t.snapshot())
                if rnd.random() < 0.004:
                    t = hb.HbGapTracker(clock, pid=2)          # a restart: a new boot
            if rnd.random() < 0.3 and rows:
                rows.pop(rnd.randrange(len(rows)))
            if rnd.random() < 0.15 and rows:
                rows[rnd.randrange(len(rows))]["gap_err"] = "X"
            if len(rows) < 2:
                continue
            for _ in range(20):
                a = rnd.uniform(rows[0]["t0_ns"], rows[-1]["t1_ns"])
                b = a + rnd.uniform(0, 3e9)
                want = ref.phase_bound(rows, a, b)
                got, why, _n = gr.summary_chain(rows, a, b)
                assert got == want, (case, a, b, got, want, why)
                n_bound += got is not None
                n_none += got is None
        assert n_bound > 300 and n_none > 300, (n_bound, n_none)

    def test_the_native_install_probe_reading(self):
        """The merge gate's install probe (5ce2594b, real HAL): 70 summaries
        of one boot — a phase inside them is bound at the cadence (69–74 ms)."""
        rows = json.loads((FIX / "wdgap-install-probe-summaries.json").read_text())
        s = [r for r in rows if r["tag"] == "wd.tick_summary"]
        e = s[5]["t1_ns"] / 1e6 + 1 - self.REL.lo
        x = s[60]["t0_ns"] / 1e6 - 1 - self.REL.hi
        r = gr.watchdog_summary_bound(rows, self.REL, e, x)
        assert r["status"] == "bound" and 60 <= r["bound_ms"] <= 80 and r["target_lt_201"] is True, r
        assert 0 <= r["clock_check_ms"][0] <= r["clock_check_ms"][1] < 1, r
        # the start: no True before the first summaries — no bound there
        e0 = s[0]["t0_ns"] / 1e6 + 1 - self.REL.lo
        assert gr.watchdog_summary_bound(rows, self.REL, e0, x)["status"] == "not proven"


class TestWatchdogInThePhase:
    """The phase's target: from the summaries; the log's IN gaps can only
    raise it; no trace = unknown (None), never met."""
    REL = gc.Relation(45, 55)

    def test_target_none_without_the_trace_and_raised_by_the_log(self, monkeypatch):
        tr = perf_rows(-12_000, 24_000) + [gesture(0, 20_000, list(range(0, 20_001, 50)))]
        step = {"name": "c", "kind": "camera", "mode": "baseline", "span_page": (-1, 21_000)}
        ph = gr.evaluate_phase(gr.page_rows(tr, "P"), step, [])
        assert ph["targets"]["watchdog_receipt_lt_201"] is None
        monkeypatch.setattr(gr, "watchdog_summary_bound", lambda *a: {"status": "bound", "bound_ms": 70, "target_lt_201": True})
        monkeypatch.setattr(gr, "watchdog_bound", lambda *a: {"status": "GAPS", "gaps": [{"gap_ms": 230, "class": "IN", "page": [1, 2]}]})
        ph = gr.evaluate_phase(gr.page_rows(tr, "P"), step, [], wd={"trace": tr}, trace=tr)
        if ph["binding"]["ok"]:
            assert ph["watchdog_summary"]["bound_ms"] == 230 and ph["targets"]["watchdog_receipt_lt_201"] is False, ph
            ph = gr.evaluate_phase(gr.page_rows(tr, "P"), step, [], trace=tr)
            assert ph["targets"]["watchdog_receipt_lt_201"] is True, ph
        else:
            pytest.fail(f"the fixture's binding: {ph['binding']}")


def test_the_window_is_the_relation_superset_not_its_narrow_side():
    """The phase on the gateway clock is [entry + lo, exit + hi]: a gap still
    open at exit + lo .. exit + hi counts with its age at exit + hi (the
    narrow side would read it 10 ms younger — under the target here)."""
    hb, ref = _tracker_mods()
    MS = 1_000_000
    REL = gc.Relation(45, 55)
    clock = ref.Clock(7_000_000_000_123)
    t = hb.HbGapTracker(clock, pid=7)
    anchor_ms = clock.now / 1e6 - 500.0
    rows = [{"tag": "boot", "proc": "hal_watchdog", "pid": 7, "t0_mono": anchor_ms / 1000, "t_mono_ms": 0.0}]

    def snap():
        s = t.snapshot()
        rows.append({"tag": "wd.tick_summary", "pid": 7, "t_mono_ms": s["t1_ns"] / 1e6 - anchor_ms + 0.005, **s})
    for _ in range(200):                      # a steady cadence, a summary per receipt
        clock.step(33.4); t.true_receipt(); snap()
    g = clock.now                             # the last True: the gap opens here
    for _ in range(400):                      # 400 ms without a True, a summary every ms
        clock.step(1); snap()
    entry = (g - 3_000 * MS) / 1e6 - REL.lo
    exit_ = g / 1e6 + 196 - REL.lo            # the narrow side reads the open gap at 196 ms
    r = gr.watchdog_summary_bound(rows, REL, entry, exit_)
    assert r["status"] == "bound" and r["bound_ms"] >= 205 and r["target_lt_201"] is False, r


def test_an_attempt_without_the_watchdog_bound_is_repeated():
    """The < 201 ms target needs the summaries' bound: the SAME sources
    without them (a watchdog before 5ce2594b, a lost summary) make the
    attempt "not proven" — the driver repeats it — never "met"."""
    case = TestR566Run()
    base = [r for rs in case.trace().values() for r in rs] + [
        {"tag": "boot", "proc": "gateway", "pid": 123, "t0_mono": 0, "t_mono_ms": 0}, {"tag": "boot.start", "pid": 123, "t_mono_ms": 0}]
    rec = {"name": "check-run-camera", "kind": "run_camera", "mode": "check", "page": "P", "run_id": 41, "g0": -1, "g1": 21_000}
    good = gr.phase_from_sources(base + wd_trace(-15_000, 30_000), rec, [], None, case.frames())
    assert good["status"] == "valid attempt" and good["targets"]["watchdog_receipt_lt_201"] is True, good.get("problems")
    bare = gr.phase_from_sources(base, rec, [], None, case.frames())
    assert bare["status"] == "not proven" and bare["targets"]["watchdog_receipt_lt_201"] is None
    assert any("watchdog's receipt not bound" in p for p in bare["problems"]), bare["problems"]
    lost = [r for r in wd_trace(-15_000, 30_000) if not (r.get("seq") == 80)]      # seq 80: gateway ~11.7 s, inside
    ph = gr.phase_from_sources(base + lost, rec, [], None, case.frames())
    assert ph["status"] == "not proven" and any("seq 80" in p for p in ph["problems"]), ph["problems"]


# ═══ plan v6 §1: the declared cap, its withdrawal, the product-cap control — no counter-calculation ═══
class TestDeclaredCap:
    def phase(self, cap, declared, starts=None):
        case = TestR566Run()
        rows = case.trace(cap=cap)
        if starts is not None:
            rows["collision.sweep_start"] = starts
        return gr.evaluate_phase(rows, {**case.step(), "declared_max_samples": declared}, [], None, case.frames())

    def test_the_declared_cap_is_admitted_and_labelled(self):
        ph = self.phase(2_000_000_000, 2_000_000_000)
        assert ph["status"] == "valid attempt", ph["problems"]
        assert ph["deviation"] == {"max_samples": 2_000_000_000, "from": "product configuration"}
        assert ph["cap"] == {"request": 7, "read": True, "max_samples": 2_000_000_000}

    @pytest.mark.parametrize("cap,declared,starts,why", [
        (None, 2_000_000_000, None, "the product cap"),
        (16_000_000, 2_000_000_000, None, "ran at 16000000"),
        (2_000_000_000, None, None, "declared None"),
        (2_000_000_000, 2_000_000_000, [], "unread cap"),
        (2_000_000_000, 2_000_000_000, "twice", "unread cap"),
    ])
    def test_an_undeclared_cap_is_not_proven(self, cap, declared, starts, why):
        if starts == "twice":
            starts = [sweep_start(cap=cap), sweep_start(cap=cap)]
        ph = self.phase(cap, declared, starts)
        assert ph["status"] == "not proven" and any("undeclared cap" in p and why in p for p in ph["problems"]), ph["problems"]

    def test_the_product_configuration_needs_no_label(self):
        ph = self.phase(None, None)
        assert ph["status"] == "valid attempt" and "deviation" not in ph, ph["problems"]


def _withdraw_trace(new_first_g, device="D", page_new="P2"):
    """Perf rows on the gateway clock (boot anchor pid 123 at 0): the bound
    page P before, a new page of the device first received at new_first_g."""
    tr = [{"tag": "boot", "pid": 123, "t0_mono": 0.0, "t_mono_ms": 0.0}]
    tr += [{"tag": "browser.viewer.perf", "pid": 123, "t_mono_ms": float(t), "page": "P", "device": device} for t in range(0, 60_000, 3_000)]
    if new_first_g is not None:
        tr += [{"tag": "browser.viewer.perf", "pid": 123, "t_mono_ms": float(t), "page": page_new, "device": device}
               for t in range(new_first_g, new_first_g + 9_000, 3_000)]
    return tr


SESSION_CAP = {"device": "D", "declared_max_samples": 2_000_000_000,
               "steps": [{"name": "check-camera", "kind": "camera", "page": "P", "g0": 1_000, "g1": 40_000},
                         {"name": "check-abort", "kind": "action", "page": "P", "g0": 41_000, "g1": 50_000}]}


@pytest.mark.parametrize("first_g,page,device,ok", [(52_000, "P2", "D", True), (45_000, "P2", "D", False),
                                                   (None, "P2", "D", False), (52_000, "P2", "E", False), (52_000, "P", "D", False)])
def test_the_deviation_is_withdrawn_only_by_a_new_page_after_the_last_phase(first_g, page, device, ok):
    r = gr.deviation_withdrawn(_withdraw_trace(first_g, device=device, page_new=page), SESSION_CAP)
    assert r["withdrawn"] is ok, r
    assert gr.deviation_withdrawn(_withdraw_trace(52_000), {**SESSION_CAP, "declared_max_samples": None}) is None


def _control_records(cap=None, end="sweep_done"):
    tr = [sweep_start(rid=5, cap=cap, t_perf=100.0),
          {"tag": "browser.collision.sweep_compute_end", "page": "P", "id": 5, "shard": 0, "instance": "A", "t_perf_ms": 17_600.0},
          {"tag": "browser.collision.sweep_compute_end", "page": "P", "id": 5, "shard": 1, "instance": "B", "t_perf_ms": 56_100.0}]
    if end:
        tr.append({"tag": f"browser.collision.{end}", "page": "P", "id": 5, "samples": 32_000_002, "truncated": "samples", "covered": 0.218})
    # another request's records never count
    tr += [sweep_start(rid=6, cap=None), {"tag": "browser.collision.sweep_done", "page": "P", "id": 6, "samples": 1}]
    return tr


def test_the_product_cap_control_from_its_own_records_only():
    step = {"name": "product-cap-control", "kind": "control", "page": "P", "request": 5, "outcome": "ended"}
    c = gr.product_cap_control(_control_records(), step)
    assert c["measured"] is True and c["samples"] == 32_000_002 and c["truncated"] == "samples" and c["covered"] == 0.218
    assert [x["compute_ms"] for x in c["shards"]] == [17_500.0, 56_000.0]
    assert not any(k for k in c if "would" in k or "estimate" in k), "no counter-calculation"
    for kw, why in (({"cap": 2_000_000_000}, "not the product's"), ({"end": None}, "0 end record"),
                    ({"end": "sweep_cancelled"}, None)):
        c = gr.product_cap_control(_control_records(**kw), step)
        assert c["measured"] is False and (why is None or why in c["why"]), c
    assert gr.product_cap_control(_control_records(), {**step, "request": None})["measured"] is False


def test_the_report_labels_the_deviation_and_builds_the_control_only_when_run(tmp_path):
    trace = _withdraw_trace(None) + _control_records()
    (tmp_path / "trace.ndjson").write_text("\n".join(json.dumps(r) for r in trace))
    (tmp_path / "session.json").write_text(json.dumps(SESSION_CAP))
    rep = gr.report(tmp_path)
    assert "a deviation from the product configuration" in rep["summary"]["deviation"]
    assert rep["summary"]["withdrawn"] == "deviation not withdrawn"
    assert "product_cap_control" not in rep, "no control step — no section"
    steps = SESSION_CAP["steps"] + [{"name": "product-cap-control", "kind": "control", "page": "P", "request": 5, "outcome": "ended"}]
    (tmp_path / "session.json").write_text(json.dumps({**SESSION_CAP, "steps": steps}))
    rep = gr.report(tmp_path)
    assert rep["product_cap_control"][0]["measured"] is True
    (tmp_path / "session.json").write_text(json.dumps({"device": "D", "steps": []}))
    summ = gr.report(tmp_path)["summary"]
    assert "deviation" not in summ and "withdrawn" not in summ, ("the product configuration: nothing to label", summ)


def test_v6_the_report_names_the_return_and_the_expected_isolation(tmp_path):
    (tmp_path / "session.json").write_text(json.dumps({"steps": []}))
    (tmp_path / "trace.ndjson").write_text("")
    assert gr.report(tmp_path)["summary"]["return"].startswith("no take record")
    (tmp_path / "take.json").write_text(json.dumps({"restore": {"outcome": "complete", "isolation": ["config changed"]}}))
    s = gr.report(tmp_path)["summary"]
    assert s["return"] == "complete" and s["isolation"].startswith("changed (found): config changed"), s
    assert "not resolved" in s["isolation"] and "expected" not in s["isolation"], s
    assert "NOT a classification" in s["isolation_expectation"], s
    (tmp_path / "take.json").write_text(json.dumps({"restore": {"outcome": "not_returned", "isolation": None}}))
    s = gr.report(tmp_path)["summary"]
    assert s["return"] == "not_returned" and s["isolation"] == "not proven", s



@pytest.mark.parametrize("found", [["macros changed"], ["nc_files changed"], ["config changed"],
                                   ["macros changed", "nc_files changed", "settings changed"]])
def test_mt_i92_no_deviation_is_declared_expected(tmp_path, found):
    """Codex R572 MT-I92: the report names what the hashes found, neutral and
    unresolved — never an all-clear for the program folder, the macros or a
    configuration directory whose changed file is unknown."""
    (tmp_path / "session.json").write_text(json.dumps({"steps": []}))
    (tmp_path / "trace.ndjson").write_text("")
    (tmp_path / "take.json").write_text(json.dumps({"restore": {"outcome": "complete", "isolation": found}}))
    s = gr.report(tmp_path)["summary"]
    assert s["isolation"] == f"changed (found): {'; '.join(found)} — not resolved to files (the hashes are per area)", s
    assert "expected" not in s["isolation"], s



def test_the_report_names_the_fixture_space_left_in_place(tmp_path):
    (tmp_path / "session.json").write_text(json.dumps({"steps": [
        {"name": "fixture-left", "kind": "fixture", "outcome": "left in place: /nc/.checks-guided-r (3 publication(s)) — remove it deliberately after the session"}]}))
    (tmp_path / "trace.ndjson").write_text("")
    assert gr.report(tmp_path)["summary"]["fixture_space"].startswith("left in place: /nc/.checks-guided-r")
