#!/usr/bin/env python3
"""The guided visible acceptance's report (plans guided v1–v4, Codex
R562–R565): every phase edge and proof from the BOUND operator page, on the
clock of its `viewer.perf` rows — no conversion of the browser's windows.

    python3 guided_report.py <run-dir>      (reads <run-dir>/session.json,
                                             the trace and the gateway log)

What it decides, per phase of the session (`session.json` from
checks_guided.py: the bound page and each step's span on the gateway's
monotonic clock):

- the BINDING: the page's rows only (`page`), one connection, one gateway
  pid, the worker relation of one generation — and the gateway ↔ page
  relation FIXED AT THE ENTRY (guided_clock.bind_phase); without it the
  phase is not proven;
- the WINDOW from the page's own marks: a camera attempt is its whole
  bounded gesture window (first start … last end); its change intervals
  (gaps ≤ 250 ms) are the ACTIVITY proof only (≥ 15 s; every gap listed, a
  stall in a gap reported); a dialog from its open to its close mark; the
  idle reference by ABSENCE (≥ 20 s: rows chained, visible, in_n 0, the mark
  counter unchanged, no gesture held, no dialog open, the simulation
  constant, no telemetry dropped);
- the VISIBLE PAGE over that window (checks_report.visible_page on the
  page's rows; refused holds by their own page stamp);
- the GATEWAY EVENTS (lag.window, HB-WAKE, wd.hb_edge, safety.*, crash.*)
  placed IN / OUT / OPEN through the fixed relation;
- in a check phase the LOAD on source times per shard (load_proof);
- the ACTION rows (pause / abort taps) as single measurements.

A missing mark, binding or load is "not proven" (a new named attempt); a
valid attempt that misses a target stays in the report as it is.
"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path
from typing import Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, "/home/cnc/claude-work/checks/natives")
import guided_clock as gc                       # noqa: E402
from checks_report import visible_page          # noqa: E402

CAMERA_GAP_MS = 250
CAMERA_MIN_ACTIVITY_MS = 15_000
IDLE_MIN_MS = 20_000
SHARD_GAP_MS = 1_000
CHAIN_TOL_MS = 0.2
SPAN_MARGIN_MS = 2_000
INTERP_RUNNING = (2, 4)      # READING, WAITING


# ── reading ──
def read_trace(path: Path) -> list[dict]:
    out = []
    with open(path, errors="replace") as f:
        for line in f:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def page_rows(trace: list[dict], page: str) -> dict[str, list[dict]]:
    """Every browser row of ONE page by its kind (`browser.<kind>`)."""
    by: dict[str, list[dict]] = {}
    for r in trace:
        tag = r.get("tag", "")
        if tag.startswith("browser.") and r.get("page") == page:
            by.setdefault(tag[len("browser."):], []).append(r)
    by.setdefault("viewer.perf", []).sort(key=lambda r: r.get("win_start", 0))
    return by


def pages_of(trace: list[dict], device: Optional[str] = None) -> dict[str, dict]:
    """The pages with perf rows (of one device), their builds, connections,
    first/last row on their own clock."""
    out: dict[str, dict] = {}
    for r in trace:
        if r.get("tag") != "browser.viewer.perf" or (device is not None and r.get("device") != device):
            continue
        p = out.setdefault(r.get("page"), {"builds": set(), "conns": set(), "devices": set(), "first": math.inf, "last": -math.inf,
                                           "rows": 0, "first_wall_ns": r.get("t_wall_ns"), "last_wall_ns": None})
        p["builds"].add(r.get("build")); p["conns"].add(r.get("conn")); p["devices"].add(r.get("device"))
        p["first"] = min(p["first"], r.get("win_start", math.inf)); p["last"] = max(p["last"], r.get("win_end", -math.inf))
        p["rows"] += 1; p["last_wall_ns"] = r.get("t_wall_ns")
    return out


def bind_page(trace: list[dict], device: str, build: Optional[str], live_after_ns: int) -> dict:
    """EXACTLY one live page of the device (rows received after
    `live_after_ns`, gateway wall), on the candidate's build."""
    live = {k: v for k, v in pages_of(trace, device).items() if (v["last_wall_ns"] or 0) >= live_after_ns}
    if not live:
        return {"ok": False, "why": f"no live page of device {device}"}
    if len(live) > 1:
        return {"ok": False, "why": f"{len(live)} live pages of device {device} — close all but one", "pages": sorted(live)}
    page, v = next(iter(live.items()))
    if build is not None and v["builds"] != {build}:
        return {"ok": False, "why": f"the page runs build {sorted(map(str, v['builds']))}, the candidate is {build}", "page": page}
    return {"ok": True, "page": page, "builds": sorted(map(str, v["builds"])), "conns": sorted(map(str, v["conns"]))}


# ── gateway events on gateway monotonic ms ──
def mono_anchors(trace: list[dict]) -> dict[int, float]:
    """Each process' trace origin: abs monotonic ms = anchor + t_mono_ms."""
    return {r["pid"]: r["t0_mono"] * 1000 for r in trace if r.get("tag") == "boot" and "t0_mono" in r}


EVENT_TAGS = ("lag.window", "wd.hb_edge", "wd.trip_reset")
EVENT_PREFIXES = ("safety.", "crash.")


def gateway_events(trace: list[dict], hb_lines: list[str] = ()) -> list[dict]:
    anchors = mono_anchors(trace)
    out = []
    for r in trace:
        tag = r.get("tag", "")
        if not (tag in EVENT_TAGS or tag.startswith(EVENT_PREFIXES)) or r.get("pid") not in anchors:
            continue
        g = anchors[r["pid"]] + r["t_mono_ms"]
        lo = g - float(r.get("window_ms") or 0) if tag == "lag.window" else g
        out.append({"kind": tag, "g_lo": lo, "g_hi": g, "pid": r.get("pid"), "detail": {k: r.get(k) for k in ("drift_ms", "window_ms", "edge", "dominant_phase", "reason") if k in r}})
    # [HB-WAKE] +Nms: N since the gateway's _T0 (time.monotonic() at import), whose
    # boot.start record follows it — _T0 lies in [boot.start − 50 ms, boot.start]
    bs = [r for r in trace if r.get("tag") == "boot.start" and r.get("pid") in anchors]
    if bs and hb_lines:
        t0 = anchors[bs[-1]["pid"]] + bs[-1]["t_mono_ms"]
        for line in hb_lines:
            m = re.match(r"^\[HB-WAKE\] \+(\d+)ms", line)
            if m:
                n = int(m.group(1))
                out.append({"kind": "HB-WAKE", "g_lo": t0 - 50 + n - 1, "g_hi": t0 + n + 1, "pid": bs[-1]["pid"], "detail": {"line": line[:160]}})
    return out


def place_events(events: list[dict], rel: gc.Relation, entry: float, exit_: float, pid: Optional[int]) -> dict:
    out = {"IN": [], "OPEN": [], "OUT": 0, "other_gateway": 0}
    for e in events:
        if pid is not None and e["kind"] not in ("wd.hb_edge", "wd.trip_reset") and e.get("pid") != pid:
            out["other_gateway"] += 1
            continue
        cls, page = gc.place(e["g_lo"], e["g_hi"], rel, entry, exit_)
        if cls == "OUT":
            out["OUT"] += 1
        else:
            out[cls].append({"kind": e["kind"], "page": [round(page[0], 1), round(page[1], 1)], **e["detail"]})
    return out


# ── the session's spans → the page clock ──
def span_to_page(perf: list[dict], g0: float, g1: float) -> Optional[tuple[float, float]]:
    """A driver span (gateway monotonic) on the page clock, widened by the
    relation's width from the pairs within 10 s of it, and SPAN_MARGIN_MS. A
    search bound only — every edge comes from the page's own marks."""
    thetas = []
    for r in perf:
        if r.get("clk_l") is None:
            continue
        for p in r.get("hb_pairs") or []:
            if g0 - 10_000 <= p["g"] <= g1 + 10_000:
                thetas.append(gc.pair_interval(p, r["clk_l"], r["clk_u"]))
    if not thetas:
        return None
    lo = min(t[0] for t in thetas)
    hi = max(t[1] for t in thetas)
    return (g0 - hi - SPAN_MARGIN_MS, g1 - lo + SPAN_MARGIN_MS)


# ── camera ──
def gestures(marks: list[dict]) -> list[dict]:
    """The camera marks joined per gesture — its parts 1 … final COMPLETE and
    each once (R566 MT-I86): a missing, doubled or late part, a final part
    that is not the last, or cumulative fields that go back or name a gap
    no listed break shows make the gesture `incomplete` (with why) — a
    missing part never adds activity."""
    by: dict[int, list[dict]] = {}
    for m in (m for m in marks if m.get("mark") == "camera"):
        by.setdefault(m["gesture"], []).append(m)
    out = []
    for gid, ms in by.items():
        ms = sorted(ms, key=lambda m: m.get("part", 1))
        last = ms[-1]
        g = {"gesture": gid, "kind": last.get("kind"), "breaks": [], "parts": len(ms), "final": bool(last.get("final"))}
        for k in ("start", "end", "changes", "first_change", "last_change", "max_change_gap_ms", "starts"):
            g[k] = last.get(k)
        why = []
        parts = [m.get("part", 1) for m in ms]
        if parts != list(range(1, len(ms) + 1)):
            why.append(f"parts {parts} are not 1 … {len(ms)} each once")
        if not last.get("final") or any(m.get("final") for m in ms[:-1]):
            why.append("the final part is missing or not the last")
        seqs = [m.get("seq") for m in ms]
        if None in seqs or any(b <= a for a, b in zip(seqs, seqs[1:])):
            why.append(f"the parts' sequence numbers {seqs} do not increase")
        for a, b in zip(ms, ms[1:]):
            if (b.get("changes") or 0) < (a.get("changes") or 0) or (b.get("max_change_gap_ms") or 0) < (a.get("max_change_gap_ms") or 0) \
               or a.get("first_change") != b.get("first_change") or (b.get("last_change") or 0) < (a.get("last_change") or 0):
                why.append(f"the cumulative fields go back from part {a.get('part')} to {b.get('part')}")
                break
        for m in ms:
            g["breaks"].extend(tuple(x) for x in m.get("breaks") or [])
        largest = max((b - a for a, b in g["breaks"]), default=0.0)
        if (g.get("max_change_gap_ms") or 0) > 100 and abs(largest - g["max_change_gap_ms"]) > 1:
            why.append(f"the largest gap {g['max_change_gap_ms']} ms is not among the listed breaks (largest {largest:.0f})")
        g["incomplete"] = why
        out.append(g)
    return sorted(out, key=lambda g: g["start"] if g["start"] is not None else math.inf)


def activity_intervals(g: dict, gap_ms: float = CAMERA_GAP_MS) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """A gesture's change intervals (a gap > gap_ms ends one) and its gaps."""
    if not g.get("changes") or g.get("first_change") is None:
        return [], []
    ivs, gaps, cur = [], [], g["first_change"]
    for a, b in sorted(g["breaks"]):
        if b - a > gap_ms:
            ivs.append((cur, a)); gaps.append((a, b)); cur = b
    ivs.append((cur, g["last_change"]))
    return ivs, gaps


def camera_attempt(marks: list[dict], span: tuple[float, float]) -> dict:
    """The attempt inside the step's span: its WHOLE window (first start …
    last end) and the activity (the change intervals, never the window) —
    only from complete gestures."""
    gs = [g for g in gestures(marks) if g["start"] is not None and span[0] <= g["start"] <= span[1]]
    if not gs:
        return {"ok": False, "why": "no camera gesture in the step"}
    bad = [f"gesture {g['gesture']}: {'; '.join(g['incomplete'])}" for g in gs if g["incomplete"]]
    if bad:
        return {"ok": False, "why": "an incomplete gesture record — " + " | ".join(bad)}
    if any(g.get("end") is None or not g["final"] for g in gs):
        return {"ok": False, "why": "a gesture without its end (the page left or the gesture is still held)"}
    ivs, gaps = [], []
    prev_last = None
    for g in gs:
        i, gp = activity_intervals(g)
        if i and prev_last is not None:
            gaps.append((prev_last, i[0][0]))          # between gestures: never merged
        ivs.extend(i); gaps.extend(gp)
        if i:
            prev_last = i[-1][1]
    window = (min(g["start"] for g in gs), max(g["end"] for g in gs))
    activity = sum(b - a for a, b in ivs)
    return {"ok": True, "window": window, "gestures": len(gs), "changes": sum(g["changes"] or 0 for g in gs),
            "activity_ms": round(activity, 1), "intervals": [(round(a, 1), round(b, 1)) for a, b in ivs],
            "gaps_ms": [{"from": round(a, 1), "to": round(b, 1), "ms": round(b - a, 1)} for a, b in gaps if b - a > CAMERA_GAP_MS],
            "enough_activity": activity >= CAMERA_MIN_ACTIVITY_MS}


def seq_lost(rows: dict[str, list[dict]], t0: float, t1: float) -> list[int]:
    """The page's mark/action sequence numbers that should exist from the
    perf row ending at or before t0 to the first ending at or after t1 and
    were NOT received (a lost or truncated row — R566 MT-I86). Empty when
    every one came; [-1] when the rows cannot bound the window."""
    perf = sorted(rows.get("viewer.perf", []), key=lambda r: r.get("win_end", 0))
    before = [r for r in perf if r.get("win_end", 0) <= t0 and (r.get("marks") or {}).get("seq") is not None]
    after = [r for r in perf if r.get("win_end", 0) >= t1 and (r.get("marks") or {}).get("seq") is not None]
    if not before or not after:
        return [-1]
    s0, s1 = before[-1]["marks"]["seq"], after[0]["marks"]["seq"]
    got = {r.get("seq") for k in ("mark", "action") for r in rows.get(k, [])}
    return [n for n in range(s0 + 1, s1 + 1) if n not in got]


# ── dialog ──
def dialog_window(marks: list[dict], span: tuple[float, float], title: Optional[str] = None) -> dict:
    opens = [m for m in marks if m.get("mark") == "dialog" and m.get("state") == "open" and span[0] <= m["t"] <= span[1]
             and (title is None or m.get("title") == title)]
    for o in opens:
        close = next((m for m in sorted(marks, key=lambda m: m["t"]) if m.get("mark") == "dialog" and m.get("state") == "closed"
                      and m.get("id") == o.get("id") and m["t"] >= o["t"]), None)
        if close:
            return {"ok": True, "window": (o["t"], close["t"]), "title": o.get("title"), "id": o.get("id")}
    return {"ok": False, "why": "no dialog opened and closed in the step" if not opens else "the dialog's close mark is missing"}


# ── idle by absence ──
def idle_window(perf: list[dict], dropped: list[dict], span: tuple[float, float], min_ms: float = IDLE_MIN_MS) -> dict:
    """The largest qualifying interval inside the span (v4 §3): built from
    chained rows; it begins at the END of its first row (the state there is
    known) and every row through it shows no mark (counter unchanged), no
    input, no gesture, no dialog, the page visible, the simulation, the
    connection and the worker relation constant, and no telemetry loss."""
    rows = sorted(perf, key=lambda r: r["win_start"])

    def quiet(r):
        m = r.get("marks") or {}
        return (r.get("vis") == "visible" and not r.get("vis_changes") and not r.get("in_n") and not r.get("in_odd")
                and m.get("gesture") is False and m.get("dialogs") == 0)

    def same(a, b):
        ma, mb = a.get("marks") or {}, b.get("marks") or {}
        return (ma.get("seq") == mb.get("seq") and ma.get("sim") == mb.get("sim") and ma.get("stray_changes") == mb.get("stray_changes")
                and a.get("conn") == b.get("conn") and a.get("clk_gen") == b.get("clk_gen"))
    runs, cur = [], []
    for r in rows:
        if cur and quiet(r) and abs(r["win_start"] - cur[-1]["win_end"]) <= CHAIN_TOL_MS and same(cur[0], r):
            cur.append(r)
        else:
            if len(cur) >= 2:
                runs.append(cur)
            cur = [r] if quiet(r) else []
    if len(cur) >= 2:
        runs.append(cur)
    best = None
    for run in runs:
        a, b = max(run[0]["win_end"], span[0]), min(run[-1]["win_end"], span[1])
        # rows wholly inside [a, b] must be part of the run (the run is chained)
        wall = (run[0].get("t_wall_ms", 0), run[-1].get("t_wall_ms", 0))
        lost = [d for d in dropped if wall[0] <= d.get("t_wall_ms", 0) <= wall[1] + 2500]
        if lost:
            continue
        if b - a >= min_ms and (best is None or b - a > best[1] - best[0]):
            best = (a, b)
    if best is None:
        return {"ok": False, "why": f"no interval of {min_ms / 1000:.0f} s without any mark, input, gesture or dialog in the step"}
    return {"ok": True, "window": best, "ms": round(best[1] - best[0], 1)}


# ── the load on source times (v4 §2, R565) ──
def words_of(progress: list[dict]) -> list[dict]:
    out = []
    for r in progress:
        base = r.get("base", 0)
        for s in r.get("w") or []:
            for item in s.get("list") or []:
                out.append({"id": r.get("id"), "run_gen": r.get("run_gen"), "shard": s.get("shard"), "instance": s.get("instance"),
                            "gen": s.get("gen"), "wseq": item[0], "wt": base + item[1], "rx": base + item[2],
                            "progress": item[3] if len(item) > 3 else None,
                            "state": item[4] if len(item) > 4 else "computing"})
    return out


def _expect_at(progress: list[dict], rid, entry: float) -> Optional[dict]:
    rows = sorted((r for r in progress if r.get("id") == rid), key=lambda r: r.get("base", 0))
    before = [r for r in rows if r.get("base", 0) <= entry]
    return (before[-1] if before else (rows[0] if rows else None))


def load_proof(progress: list[dict], clocks: list[dict], entry: float, exit_: float, gap_ms: float = SHARD_GAP_MS,
               run: Optional[dict] = None) -> dict:
    """Every expected shard computes from E to X on its OWN source times:
    a step in [E, E + 1 s], consecutive steps ≤ 1 s apart (upper bound of the
    later − lower bound of the earlier), a follow-up step wholly in
    (X, X + 1 s]; one request, instance and generation; no end before X. A
    word received after X but made before it proves nothing; no relation for
    an instance → OPEN. The expected set must be WHOLE (R566 MT-I86): k slots,
    each shard once (0 … k−1, or the one null of a worker alone), each
    instance once, every one proven — an empty or short set never passes.
    `run` (a run phase, R566 MT-I89): the request must be a RUN check
    (`req_kind` run with its run_gen) of that run — {"run_gen_run": {gen: run
    id}, "run_id": the run the driver started}."""
    words = words_of(progress)
    # the requests that COMPUTED words received in [E, X + 1 s] (a superseded
    # check's own end word delivered late is no second request)
    inside = [w for w in words if entry <= w["rx"] <= exit_ + gap_ms]
    reqs = sorted({w["id"] for w in inside if w["state"] == "computing"})
    if not reqs:
        return {"verdict": "NOT proven", "why": "no computing shard word received in the phase"}
    if len(reqs) > 1:
        return {"verdict": "NOT proven", "why": f"more than one check request computed in the phase {reqs} "
                                                 "(replaced — e.g. a run check's provisional → full: the phase is repeated)"}
    rid = reqs[0]
    ex = _expect_at(progress, rid, entry)
    if not ex or not ex.get("expect") or ex["expect"].get("k") is None:
        return {"verdict": "NOT proven", "why": f"request {rid}: no expected shard set"}
    replaced = [r for r in progress if r.get("id") == rid and (r.get("expect") or {}).get("replaced")
                and entry - gap_ms <= r.get("base", 0) <= exit_ + gap_ms]
    k, slots = ex["expect"]["k"], ex["expect"].get("shards") or []
    head = {"request": rid, "run_gen": ex.get("run_gen"), "req_kind": ex.get("req_kind"), "k": k,
            "resolution": "1 s on source times — no gapless compute time"}
    idx = [sl.get("shard") for sl in slots]
    insts = [sl.get("instance") for sl in slots if sl.get("instance") is not None]
    want = [None] if k == 1 else list(range(k)) if isinstance(k, int) and k > 1 else None
    if want is None or len(slots) != k or sorted(idx, key=lambda x: -1 if x is None else x) != want or len(set(insts)) != len(insts):
        return {**head, "verdict": "NOT proven", "shards": slots,
                "why": f"the expected set is not whole: k {k}, slots {idx}, instances {insts}"}
    if run is not None:
        if ex.get("req_kind") != "run" or ex.get("run_gen") is None:
            return {**head, "verdict": "NOT proven", "shards": slots,
                    "why": f"no RUN check computed (req_kind {ex.get('req_kind')}, run_gen {ex.get('run_gen')})"}
        bound_run = (run.get("run_gen_run") or {}).get(ex["run_gen"])
        if run.get("run_id") is None or bound_run != run["run_id"]:
            return {**head, "verdict": "NOT proven", "shards": slots,
                    "why": f"the run check (run_gen {ex['run_gen']} → run {bound_run}) is not the run started ({run.get('run_id')})"}
    shards_out, verdicts = [], []
    for slot in slots:
        sh, inst = slot.get("shard"), slot.get("instance")
        res = {"shard": sh, "instance": inst}
        shards_out.append(res)
        if inst is None or slot.get("state") == "missing":
            res.update(verdict="NOT proven", why="missing — not heard from"); verdicts.append("NOT"); continue
        rel, why = gc.worker_relation(clocks, inst, entry)
        if rel is None:
            res.update(verdict="OPEN", why=why); verdicts.append("OPEN"); continue
        bad = gc.worker_contradiction(clocks, inst, rel, entry, exit_ + gap_ms)
        if bad:
            res.update(verdict="OPEN", why=f"a later clock exchange contradicts the relation fixed at the entry ({bad})"); verdicts.append("OPEN"); continue
        res["relation"] = [round(rel.lo, 1), round(rel.hi, 1), rel.n]
        mine = sorted((w for w in words if w["id"] == rid and w["shard"] == sh and w["instance"] == inst), key=lambda w: w["wseq"])
        gens = {w["gen"] for w in mine}
        for w in mine:
            w["src"] = gc.source_interval(w["wt"], rel)
            w["age"] = gc.delivery_age(w["rx"], w["src"])
        # every word RECEIVED in the phase (a stale word delivered then is backlog)
        ages = [gc.backlog_class(w["age"]) for w in mine if entry <= w["rx"] <= exit_ + gap_ms]
        res["delivery"] = {k: ages.count(k) for k in ("within", "unclear", "backlog")}
        res["worst_age_ms"] = [round(x, 1) for x in max((w["age"] for w in mine if entry <= w["rx"] <= exit_ + gap_ms),
                                                         key=lambda a: a[0], default=(0, 0))]
        steps = [w for w in mine if w["state"] == "computing"]
        ends = [w for w in mine if w["state"] != "computing" and w["src"][0] <= exit_]
        reasons = []
        if len(gens) > 1:
            reasons.append(f"more than one generation {sorted(map(str, gens))}")
        if ends:
            reasons.append(f"{ends[0]['state']} before the exit (word {ends[0]['wseq']})")
        entry_step = next((w for w in steps if entry <= w["src"][0] and w["src"][1] <= entry + gap_ms), None)
        follow = next((w for w in steps if exit_ < w["src"][0] and w["src"][1] <= exit_ + gap_ms), None)
        if entry_step is None:
            reasons.append("no own step made in [E, E + 1 s]")
        if follow is None:
            reasons.append("no own follow-up step made in (X, X + 1 s]")
        if entry_step is not None and follow is not None:
            chain = [w for w in steps if entry_step["wseq"] <= w["wseq"] <= follow["wseq"]]
            worst = max((b["src"][1] - a["src"][0] for a, b in zip(chain, chain[1:])), default=0)
            res["largest_step_gap_ms"] = round(worst, 1)
            if worst > gap_ms:
                reasons.append(f"a step gap of {worst:.0f} ms on source times (> {gap_ms:.0f})")
            seqs = [w["wseq"] for w in chain]
            if any(b <= a for a, b in zip(seqs, seqs[1:])):
                reasons.append("own counter not increasing")
            prog = [w["progress"] for w in chain if w["progress"] is not None]
            if any(b < a for a, b in zip(prog, prog[1:])):
                reasons.append("progress went back")
            res["steps"] = len(chain)
            res["lost_words"] = sum(b - a - 1 for a, b in zip(seqs, seqs[1:]) if b - a > 1)
        if reasons:
            res.update(verdict="NOT proven", why="; ".join(reasons)); verdicts.append("NOT")
        else:
            res["verdict"] = "proven"; verdicts.append("OK")
    proven = [r for r in shards_out if r.get("verdict") == "proven"]
    whole = len(verdicts) == k and len(proven) == k                    # never all([]) on an empty set
    verdict = "proven" if whole and not replaced else ("NOT proven" if "NOT" in verdicts or replaced or not verdicts else "OPEN")
    return {**head, "verdict": verdict, "shards": shards_out, **({"replaced": True} if replaced else {})}


# ── actions ──
ACTION_FIELDS = ("req_id", "t_down", "t_up", "t_fire", "t_sent_seen", "t_reply", "t_status", "status", "conn", "run")
ATTRIBUTION = {
    "abort": "not proven: a natural end of the program or another client's abort give the same idle",
    "pause": "not proven: a programmed pause (M0/M1) or another client's pause give the same paused state",
    "resume": "not proven: another client's resume gives the same running state",
    "start": "not proven: another client's start gives a new running run too",
}


def action_result(a: dict, perf: list[dict]) -> dict:
    """One tap as a single measurement (R566 MT-I84): its chain — the
    concrete press, its release, fire, the receipt of `sent`, the reply —
    and an effect observation of the same connection and run RECORDED AFTER
    THE FIRE (the latest publication before it published after t_fire,
    through the relation fixed at the fire; the first observation or the
    next one). Every field must be there. That the tap CAUSED the effect is
    not in these data: said as such (`attribution`), never claimed."""
    out = {"action": a.get("action"), "req_id": a.get("req_id"), "outcome": a.get("outcome"), "via": a.get("via"),
           "attribution": ATTRIBUTION.get(a.get("action"), "not proven")}
    reasons = []
    missing = [k for k in ACTION_FIELDS if a.get(k) is None]
    if missing:
        reasons.append(f"missing {missing}")
    if a.get("via") != "pointer":
        reasons.append("not a tap (no concrete press dispatched it)")
    if a.get("release") not in (None, "released"):
        reasons.append(f"its release: {a.get('release')}")
    if a.get("outcome") != "done":
        reasons.append(f"outcome {a.get('outcome')}")
    before = a.get("before") or {}
    if a.get("action") in ("pause", "abort") and not (before.get("interp") in INTERP_RUNNING and not before.get("paused")):
        reasons.append("the program was not RUNNING at the fire")
    if a.get("effect_at_fire"):
        reasons.append("the effect showed already at the fire")
    run0, conn0 = a.get("run") or {}, a.get("conn")
    obs = [o for o in (a.get("status"), a.get("status2")) if isinstance(o, dict)]
    for o in obs:
        orun = o.get("run") or {}
        if o.get("conn") != conn0:
            reasons.append(f"an effect observation of another connection ({o.get('conn')} ≠ {conn0})")
        same_run = orun.get("id") == run0.get("id")
        if (a.get("action") == "start") == same_run or orun.get("state") != "sent":
            reasons.append(f"an effect observation of the wrong run ({orun} vs {run0} at the fire)")
    tf = a.get("t_fire")
    d = lambda x, y: None if x is None or y is None else round(x - y, 1)
    out["ms"] = {"down_to_up": d(a.get("t_up"), a.get("t_down")), "down_to_fire": d(tf, a.get("t_down")),
                 "fire_to_sent_seen": d(a.get("t_sent_seen"), tf), "fire_to_reply": d(a.get("t_reply"), tf),
                 "fire_to_status_adopted": d(a.get("t_status"), tf)}
    if tf is not None and obs:
        b = gc.bind_phase(perf, tf, a.get("t_status") or tf)
        if not b.ok:
            out["recorded_after_fire"] = "not proven"
            reasons.append(f"no binding at the fire: {b.why}")
        else:
            classes = []
            for o in obs:
                if o.get("prev_t_pub_ms") is None:
                    classes.append("not proven")
                    continue
                lo = gc.gateway_to_page(o["prev_t_pub_ms"], b.relation)
                classes.append("yes" if lo[0] > tf else "OPEN" if lo[1] > tf else "no")
            first_yes = next((i for i, c in enumerate(classes) if c == "yes"), None)
            out["recorded_after_fire"] = "yes" if first_yes is not None else ("OPEN" if "OPEN" in classes else classes[0])
            if first_yes is not None:
                o = obs[first_yes]
                lo = gc.gateway_to_page(o["prev_t_pub_ms"], b.relation)
                hi = gc.gateway_to_page(o["t_pub_ms"], b.relation) if o.get("t_pub_ms") is not None else None
                out["observation"] = "first" if first_yes == 0 else "next"
                out["recording_bound_after_fire_ms"] = [round(lo[0] - tf, 1), round(hi[1] - tf, 1) if hi else None]
            else:
                reasons.append(f"no effect observation recorded after the fire: {out['recorded_after_fire']}")
    out["measurement_valid"] = not reasons
    out["why_not"] = reasons
    out["note"] = "a single measurement; the status bounds the reaction in status cadence, no servo standstill"
    return out


# ── the simulation's state through a phase ──
def sim_state(perf: list[dict], marks: list[dict], entry: float, exit_: float, mode: Optional[str]) -> Optional[str]:
    """A baseline runs with this device's simulation OFF, a check with it ON
    — ADOPTED (the marks' state in every row overlapping the window) and no
    switch inside the window. None when it holds."""
    if mode not in ("baseline", "check"):
        return None
    want = mode == "check"
    rows = [r for r in perf if r.get("win_end", 0) > entry and r.get("win_start", 0) < exit_]
    states = {(r.get("marks") or {}).get("sim") for r in rows}
    if not rows or states != {want}:
        return f"the simulation is not {'ON' if want else 'OFF'} through the window (rows say {sorted(map(str, states))})"
    if any(m.get("mark") == "sim" and entry <= m.get("t", -math.inf) <= exit_ for m in marks):
        return "the simulation switched inside the window"
    return None


# ── the watchdog's receipt (v1 §2): its log lines placed by the driver's reads ──
WD_READ_GAP_MS = 1_000
WD_CLOSE_MS = 500          # the HAL oneshot: hb_ok True at T means a rising edge in [T − 500 ms, T]


def watchdog_bound(wd: dict, trace: list[dict], rel: gc.Relation, entry: float, exit_: float) -> dict:
    """No `[HB-RISING]` True-to-True gap over 200 ms IN or OPEN in the phase =
    every receipt gap < 201 ms there (p99 < 300 ms met) — only with (R566
    MT-I87): ONE watchdog process (its boot before, none during; its own tick
    records covering the phase), its log FILE (the head the driver read at
    the start is this process's ready line, one inode, never shorter), the
    driver's SUCCESSFUL reads covering the phase without a gap over 1 s (a
    missing file or a rotation is no read), a CLOSING proof (a tick record
    with hb_ok and messages at ≥ X + 500 ms, and a read begun after it: a gap
    open at X has ended and was written by then) and a WORKING channel (a
    line this process wrote in the session — its write errors are swallowed,
    hal_watchdog.py:153–158). A line is placed by the reads around it:
    written in [the previous read's start, its read's end]."""
    anchors = mono_anchors(trace)
    reads = sorted(wd.get("reads") or [], key=lambda r: r["t_before"])
    head = wd.get("head") or {}
    g0, g1 = entry + rel.lo, exit_ + rel.hi                      # the phase on the gateway clock (widest)
    wd_boots = [r for r in trace if r.get("tag") == "boot" and r.get("proc") == "hal_watchdog" and r.get("pid") in anchors]
    ticks = sorted(((anchors[r["pid"]] + r["t_mono_ms"], r) for r in trace
                    if r.get("tag") == "wd.tick_summary" and r.get("pid") in anchors), key=lambda x: x[0])
    near = [(t, r) for t, r in ticks if g0 - 3000 <= t <= g1 + 3000]
    pids = {r["pid"] for _, r in near}
    if len(pids) != 1:
        return {"status": "not proven", "why": f"the watchdog's own records around the phase come from {sorted(pids)} process(es)"}
    pid = next(iter(pids))
    if any(r["pid"] != pid and anchors[r["pid"]] + r["t_mono_ms"] >= g0 - 10_000 for r in wd_boots):
        return {"status": "not proven", "why": "another watchdog started around the phase"}
    tt = [t for t, _ in near]
    holes = [b - a for a, b in zip(tt, tt[1:])]
    if tt[0] > g0 + 3000 or tt[-1] < g1 - 3000 or (holes and max(holes) > 3000):
        return {"status": "not proven", "why": "the watchdog's own records do not cover the phase"}
    close = next((t for t, r in ticks if r["pid"] == pid and t >= g1 + WD_CLOSE_MS and r.get("hb_ok") is True and (r.get("msgs") or 0) > 0), None)
    if close is None:
        return {"status": "not proven", "why": "no closing proof: no watchdog record with a heartbeat after the exit"}
    if not head.get("line", "").startswith("[HB-RECV]") or "watchdog ready" not in head.get("line", ""):
        return {"status": "not proven", "why": "the log's head is not this watchdog's ready line"}
    span = [r for r in reads if r["t_after"] >= g0 - WD_READ_GAP_MS and r["t_before"] <= close + WD_READ_GAP_MS]
    bad = [r for r in span if not r.get("ok")]
    if bad:
        return {"status": "not proven", "why": f"a read of the log failed around the phase ({bad[0].get('why')})"}
    if not span or span[0]["t_after"] > g0 or not any(r["t_before"] >= close for r in span):
        return {"status": "not proven", "why": "the driver's reads of the log do not span the phase and its closing proof"}
    if {r.get("ino") for r in span} != {head.get("ino")}:
        return {"status": "not proven", "why": "the log file changed (another inode) around the phase"}
    if any(b.get("size", 0) < a.get("size", 0) for a, b in zip(span, span[1:])):
        return {"status": "not proven", "why": "the log file got shorter (truncated) around the phase"}
    rgaps = [b["t_before"] - a["t_after"] for a, b in zip(span, span[1:])]
    if rgaps and max(rgaps) > WD_READ_GAP_MS:
        return {"status": "not proven", "why": f"a read gap of {max(rgaps):.0f} ms around the phase"}
    gaps, wrote = [], False
    for prev, r in zip(span, span[1:]):
        for line in r.get("lines") or []:
            wrote = True
            m = re.match(r"^\[HB-RISING\] \+(\d+)ms True-to-True gap (\d+)ms", line)
            if not m:
                continue
            gap = int(m.group(2))
            cls, page = gc.place(prev["t_before"] - gap, r["t_after"], rel, entry, exit_)
            if cls != "OUT":
                gaps.append({"gap_ms": gap, "class": cls, "page": [round(page[0], 1), round(page[1], 1)]})
    if gaps:
        return {"status": "GAPS", "gaps": gaps}
    if not wrote and not any(r.get("lines") for r in reads):
        return {"status": "not proven", "why": "the log channel showed no write in the session — its write errors are "
                                               "swallowed (hal_watchdog.py), so no line is no proof"}
    return {"status": "bound", "statement": "no receipt gap over 200 ms: every gap < 201 ms (p99 < 300 ms met)"}


# ── the run through a run phase (R566 MT-I89) ──
def running_through(frames: list[dict], rel: gc.Relation, entry: float, exit_: float, run_id) -> Optional[str]:
    """The program RAN through the window, by the driver's own status frames
    (each publication's gen, t_pub and state): a publication recorded at or
    before the earliest gateway time of the entry and one whose predecessor
    was published after the latest gateway time of the exit, every
    publication between them received, all running (not paused) with the
    one run id the driver started. None when it holds, else why."""
    if run_id is None:
        return "the run the driver started is not known"
    fs = sorted((f for f in frames if f.get("gen") is not None and f.get("t_pub_ms") is not None), key=lambda f: f["gen"])
    g0, g1 = entry + rel.lo, exit_ + rel.hi
    first = [f for f in fs if f["t_pub_ms"] <= g0]
    if not first:
        return "no status publication before the window"
    a = first[-1]
    by = {f["gen"]: f for f in fs}
    b = next((f for f in fs if f["gen"] > a["gen"] and (by.get(f["gen"] - 1) or {}).get("t_pub_ms", -math.inf) >= g1), None)
    if b is None:
        return "no status publication after the window"
    for gen in range(a["gen"], b["gen"] + 1):
        f = by.get(gen)
        if f is None:
            return f"publication {gen} not received — the state there is unknown"
        if f.get("interp") not in INTERP_RUNNING or f.get("paused") or f.get("run_id") != run_id:
            return f"publication {gen}: not the started run running (interp {f.get('interp')}, paused {f.get('paused')}, run {f.get('run_id')})"
    return None


PHASE_KINDS = ("camera", "run_camera", "dialog", "idle")


# ── a phase ──
def run_checks_of(rows: dict[str, list[dict]]) -> dict:
    """The page's run checks: run generation → the gateway run id it was
    started for (`browser.collision.run_check_start` {gen, run})."""
    return {r.get("gen"): r.get("run") for r in rows.get("collision.run_check_start", []) if r.get("gen") is not None}


def evaluate_phase(rows: dict[str, list[dict]], step: dict, events: list[dict], wd: Optional[dict] = None,
                   frames: Optional[list[dict]] = None) -> dict:
    """One attempt. `frames`: the driver's own status frames (a run phase's
    proof that the program ran through the window)."""
    perf = rows.get("viewer.perf", [])
    marks = rows.get("mark", [])
    span = step.get("span_page")
    out = {"name": step["name"], "kind": step["kind"], "mode": step.get("mode"), "attempt": step.get("attempt", 1)}
    if span is None:
        return {**out, "status": "not proven", "why": "the step's span is not on the page clock (no heartbeat pairs)"}
    if step["kind"] in ("camera", "run_camera"):
        w = camera_attempt(marks, span)
    elif step["kind"] == "dialog":
        w = dialog_window(marks, span, step.get("title"))
    elif step["kind"] == "idle":
        w = idle_window(perf, rows.get("telemetry.dropped", []), span)
    else:
        return {**out, "status": "not a phase kind"}
    out["window"] = w
    if not w.get("ok"):
        return {**out, "status": "not proven", "why": w["why"]}
    entry, exit_ = w["window"]
    sim_problem = sim_state(perf, marks, entry, exit_, step.get("mode"))
    b = gc.bind_phase(perf, entry, exit_)
    out["binding"] = {"ok": b.ok, "why": b.why, "pairs_before": b.pairs_before, "later_checked": b.later_checked,
                      **({"theta": [round(b.relation.lo, 1), round(b.relation.hi, 1)]} if b.relation else {})}
    vp = visible_page({"wall_entry": entry, "wall_exit": exit_}, perf, rows.get("stall", []), [])
    vp["holds_refused"] = sum(1 for r in rows.get("hold.refused", []) if r.get("t") is not None and entry <= r["t"] <= exit_)
    vp["holds_refused_unstamped"] = sum(1 for r in rows.get("hold.refused", []) if r.get("t") is None)
    out["visible"] = vp
    if b.ok:
        out["gateway_events"] = place_events(events, b.relation, entry, exit_, b.pid)
        if wd is not None:
            out["watchdog"] = watchdog_bound(wd, wd["trace"], b.relation, entry, exit_)
    run_phase = step["kind"] == "run_camera"
    if step.get("mode") == "check":
        out["load"] = load_proof(rows.get("collision.progress", []), rows.get("collision.clock", []), entry, exit_,
                                 run={"run_gen_run": run_checks_of(rows), "run_id": step.get("run_id")} if run_phase else None)
    problems = []
    lost = seq_lost(rows, entry, exit_)
    if lost:
        problems.append("the page's mark/action rows around the window cannot be bounded" if lost == [-1]
                        else f"{len(lost)} mark/action row(s) of the page lost (seq {lost[:5]})")
    if run_phase:
        why = running_through(frames or [], b.relation, entry, exit_, step.get("run_id")) if b.ok else "no binding"
        if why:
            problems.append(f"the run through the window: {why}")
    if sim_problem:
        problems.append(sim_problem)
    if not b.ok:
        problems.append(f"binding: {b.why}")
    if step["kind"] in ("camera", "run_camera") and not w.get("enough_activity"):
        problems.append(f"camera activity {w['activity_ms'] / 1000:.1f} s < 15 s — a new named attempt (this one stays)")
    if out.get("load") and out["load"]["verdict"] != "proven":
        problems.append(f"load {out['load']['verdict']}: {out['load'].get('why', '')}")
    if b.ok and out["gateway_events"]["OPEN"]:
        problems.append(f"{len(out['gateway_events']['OPEN'])} gateway event(s) OPEN at the edges")
    out["status"] = "valid attempt" if not problems else "not proven"
    out["problems"] = problems
    out["targets"] = {"status_age_p95_lt_50": vp["status_age_ms"]["target_p95_lt_50"]}
    return out


def report(run: Path) -> dict:
    session = json.loads((run / "session.json").read_text())
    trace_path = next((p for p in (run / "trace.ndjson", run / "logs" / "trace.ndjson") if p.exists()), None)
    if trace_path is None:
        return {"error": "no trace"}
    trace = read_trace(trace_path)
    gwlog = run / "logs" / "gateway.log"
    hb = [l for l in gwlog.read_text(errors="replace").splitlines() if l.startswith("[HB")] if gwlog.exists() else []
    events = gateway_events(trace, hb)
    wdf = run / "watchdog_reads.json"
    wd = {**json.loads(wdf.read_text()), "trace": trace} if wdf.exists() else None
    dsf = run / "driver_status.json"
    frames = json.loads(dsf.read_text()) if dsf.exists() else []
    out = {"session": {k: session.get(k) for k in ("device", "build", "target", "started")}, "phases": [], "actions": []}
    # a browser row over the trace's line cap is replaced by a stub without
    # its fields (lcnc_trace._MAX_LINE_BYTES): named, never silent
    trunc = [r for r in trace if str(r.get("tag", "")).startswith("browser.") and r.get("truncated")]
    out["truncated_browser_rows"] = {"n": len(trunc), "tags": sorted({r["tag"] for r in trunc})}
    out["notes"] = []
    for step in session.get("steps", []):
        page = step.get("page")
        # the driver's session also notes its binding, the switch, the run's
        # start, a backstop: session notes, no phase
        if step.get("kind") not in PHASE_KINDS + ("action",):
            out["notes"].append(step)
            continue
        if step.get("outcome") == "discarded":
            out["phases"].append({"name": step["name"], "attempt": step.get("attempt"), "status": "discarded", "why": step.get("why")})
            continue
        if not page:
            out["phases"].append({"name": step["name"], "status": "not proven", "why": "no bound page"})
            continue
        rows = page_rows(trace, page)
        if step.get("g0") is not None and step.get("g1") is not None and step.get("kind") != "action":
            sp = span_to_page(rows.get("viewer.perf", []), step["g0"], step["g1"])
            step = {**step, "span_page": sp}
        if step.get("kind") == "action":
            # EXACTLY the action the driver confirmed for this step (its
            # req_id) — no time window, never every action of the page
            mine = [a for a in rows.get("action", []) if step.get("req_id") is not None and a.get("req_id") == step["req_id"]]
            if len(mine) != 1:
                out["actions"].append({"step": step["name"], "action": step.get("action"), "req_id": step.get("req_id"),
                                       "measurement_valid": False, "ms": None,
                                       "why_not": [f"{len(mine)} action rows of the step's request (exactly one needed)"]})
            else:
                out["actions"].append({"step": step["name"], **action_result(mine[0], rows.get("viewer.perf", []))})
            continue
        out["phases"].append(evaluate_phase(rows, step, events, wd, frames))
    # the measured browser: the bound pages' env marks and client env rows
    bound = {st.get("page") for st in session.get("steps", []) if st.get("page")}
    out["browser"] = [{k: r.get(k) for k in ("page", "ua", "cores", "renderer", "viewport", "dpr", "build")}
                      for r in trace if r.get("page") in bound and (r.get("tag") == "browser.ws.client_env"
                                                                    or (r.get("tag") == "browser.mark" and r.get("mark") == "env"))]
    return out


def main(argv: list[str]) -> int:
    run = Path(argv[1])
    rep = report(run)
    (run / "guided-report.json").write_text(json.dumps(rep, indent=2, default=str))
    for ph in rep.get("phases", []):
        print(f"{ph['name']:24} {ph.get('status', '?'):16} {'; '.join(ph.get('problems', [])) or ph.get('why', '')}")
    for a in rep.get("actions", []):
        print(f"{a['step']:24} {str(a.get('action')):8} valid {a['measurement_valid']} {a.get('ms')} {a['why_not']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
