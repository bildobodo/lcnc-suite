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
def gesture(start, end, changes, gid=1, part=1, final=True):
    """A camera mark from change times."""
    ch = sorted(changes)
    breaks = [[a, b] for a, b in zip(ch, ch[1:]) if b - a > 100]
    gaps = [b - a for a, b in zip(ch, ch[1:])]
    return {"tag": "browser.mark", "page": "P", "mark": "camera", "gesture": gid, "kind": "pointer", "part": part, "final": final,
            "start": start, "end": end, "starts": 1, "changes": len(ch), "first_change": ch[0] if ch else None,
            "last_change": ch[-1] if ch else None, "max_change_gap_ms": max(gaps, default=0), "breaks": breaks, "t": end}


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
        assert ph["status"] == "not proven" and "without its end" in ph["why"]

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


# ═══ the action chain (v2 §1, v3 §4; R562 MT562-02) ═══
def action(**kw):
    a = {"action": "pause", "req_id": "t-1", "via": "pointer", "outcome": "done", "t_down": 10_000, "t_up": 10_060,
         "t_fire": 10_070, "t_sent_seen": 10_075, "t_reply": 10_090, "t_status": 10_200, "effect_at_fire": False,
         "before": {"interp": 2, "paused": False}, "status": {"gen": 12, "t_pub_ms": 10_400 + 50, "prev_gen": 11, "prev_t_pub_ms": 10_300 + 50}}
    a.update(kw)
    return a


class TestActions:
    rows = perf_rows(-2_000, 24_000)

    def test_a_pause_tap_with_its_effect_recorded_after_it(self):
        r = gr.action_result(action(), self.rows)
        assert r["operator_result"] and r["recorded_after_tap"] == "yes"
        assert r["ms"]["down_to_fire"] == 70 and r["ms"]["fire_to_sent_seen"] == 5

    def test_an_effect_recorded_before_the_tap_is_no_result(self):
        r = gr.action_result(action(status={"gen": 12, "t_pub_ms": 10_050, "prev_gen": 11, "prev_t_pub_ms": 9_000}), self.rows)
        assert not r["operator_result"] and r["recorded_after_tap"] == "no"

    def test_an_effect_at_the_edge_is_open(self):
        r = gr.action_result(action(status={"gen": 12, "t_pub_ms": 10_200, "prev_gen": 11, "prev_t_pub_ms": 10_050}), self.rows)
        assert r["recorded_after_tap"] == "OPEN" and not r["operator_result"]

    @pytest.mark.parametrize("change,why", [
        ({"via": "other"}, "not a tap"), ({"outcome": "no_effect"}, "outcome"), ({"effect_at_fire": True}, "already"),
        ({"before": {"interp": 3, "paused": True}}, "not RUNNING"), ({"before": {"interp": 1, "paused": False}}, "not RUNNING"),
    ])
    def test_what_never_makes_an_operator_result(self, change, why):
        r = gr.action_result(action(**change), self.rows)
        assert not r["operator_result"] and any(why in w for w in r["why_not"])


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
    trace = rows + [camera] + prog + clocks + [boot, lag]
    (tmp_path / "trace.ndjson").write_text("\n".join(json.dumps(r) for r in trace))
    g = lambda page_t: page_t + (-t0 + 5_000_000)
    session = {"device": "D", "steps": [
        {"name": "check-camera", "kind": "camera", "mode": "check", "page": "P", "g0": g(t0 + 4_000), "g1": g(t0 + 26_000)}]}
    (tmp_path / "session.json").write_text(json.dumps(session))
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
    REL = gc.Relation(45, 55)          # gateway − page

    def trace(self, t0=-10_000, t1=30_000):
        return [{"tag": "boot", "pid": 9, "t0_mono": 0.0}] + [
            {"tag": "wd.tick_summary", "pid": 9, "t_mono_ms": float(t)} for t in range(t0, t1, 1_000)]

    def lines(self, extra=()):
        reads = [{"t_prev": t - 250, "t_read": t, "line": ""} for t in range(-5_000, 26_000, 1_000)]
        return sorted(reads + list(extra), key=lambda l: l["t_read"])

    def test_no_rising_gap_in_the_session_is_the_bound(self):
        r = gr.watchdog_bound(self.lines(), self.trace(), self.REL, 0, 20_000)
        assert r["status"] == "bound"

    def test_a_gap_placed_by_the_driver_reads(self):
        gap = {"t_prev": 10_000, "t_read": 10_250, "line": "[HB-RISING] +99ms True-to-True gap 260ms"}
        r = gr.watchdog_bound(self.lines([gap]), self.trace(), self.REL, 0, 20_000)
        assert r["status"] == "GAPS" and r["gaps"][0]["class"] == "IN"
        late = {"t_prev": 40_000, "t_read": 40_250, "line": "[HB-RISING] +99ms True-to-True gap 260ms"}
        assert gr.watchdog_bound(self.lines([late]), self.trace(t1=45_000), self.REL, 0, 20_000)["status"] == "bound"

    def test_a_gap_read_after_the_exit_that_reaches_into_the_phase_is_open(self):
        # written between the reads at gateway 20 050 and 20 300 — its 260 ms
        # gap may lie in the phase's last moments: OPEN, never "bound"
        gap = {"t_prev": 20_050, "t_read": 20_300, "line": "[HB-RISING] +99ms True-to-True gap 260ms"}
        r = gr.watchdog_bound(self.lines([gap]), self.trace(), self.REL, 0, 20_000)
        assert r["status"] == "GAPS" and r["gaps"][0]["class"] == "OPEN"

    def test_without_the_watchdog_records_or_the_reads_nothing_is_bound(self):
        assert gr.watchdog_bound(self.lines(), self.trace(t0=12_000), self.REL, 0, 20_000)["status"] == "not proven"
        assert gr.watchdog_bound([], self.trace(), self.REL, 0, 20_000)["status"] == "not proven"
        short = [l for l in self.lines() if l["t_read"] < 15_000]
        assert gr.watchdog_bound(short, self.trace(), self.REL, 0, 20_000)["status"] == "not proven"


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
