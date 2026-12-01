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
    """The camera marks joined per gesture (its parts' gaps together)."""
    by: dict[int, dict] = {}
    for m in sorted((m for m in marks if m.get("mark") == "camera"), key=lambda m: (m["gesture"], m.get("part", 1))):
        g = by.setdefault(m["gesture"], {"gesture": m["gesture"], "kind": m.get("kind"), "breaks": [], "parts": 0, "final": False})
        g["breaks"].extend(tuple(b) for b in m.get("breaks") or [])
        g["parts"] += 1
        for k in ("start", "end", "changes", "first_change", "last_change", "max_change_gap_ms", "starts"):
            g[k] = m.get(k)
        g["final"] = g["final"] or bool(m.get("final"))
    return sorted(by.values(), key=lambda g: g["start"])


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
    last end) and the activity (the change intervals, never the window)."""
    gs = [g for g in gestures(marks) if g["start"] is not None and span[0] <= g["start"] <= span[1]]
    if not gs:
        return {"ok": False, "why": "no camera gesture in the step"}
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


def load_proof(progress: list[dict], clocks: list[dict], entry: float, exit_: float, gap_ms: float = SHARD_GAP_MS) -> dict:
    """Every expected shard computes from E to X on its OWN source times:
    a step in [E, E + 1 s], consecutive steps ≤ 1 s apart (upper bound of the
    later − lower bound of the earlier), a follow-up step wholly in
    (X, X + 1 s]; one request, instance and generation; no end before X. A
    word received after X but made before it proves nothing; no relation for
    an instance → OPEN."""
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
    shards_out, verdicts = [], []
    for slot in ex["expect"]["shards"]:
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
    verdict = "proven" if all(v == "OK" for v in verdicts) and not replaced else (
        "NOT proven" if "NOT" in verdicts or replaced else "OPEN")
    return {"verdict": verdict, "request": rid, "run_gen": ex.get("run_gen"), "req_kind": ex.get("req_kind"),
            "k": ex["expect"]["k"], "shards": shards_out, **({"replaced": True} if replaced else {}),
            "resolution": "1 s on source times — no gapless compute time"}


# ── actions ──
def action_result(a: dict, perf: list[dict]) -> dict:
    """One tap as a single measurement: its chain, whether the effect status
    was RECORDED after the tap (its prev publication mapped through the
    relation fixed at the tap), and the reasons it is no operator result."""
    out = {"action": a.get("action"), "req_id": a.get("req_id"), "outcome": a.get("outcome"), "via": a.get("via")}
    reasons = []
    if a.get("via") != "pointer":
        reasons.append("not a tap")
    if a.get("outcome") != "done":
        reasons.append(f"outcome {a.get('outcome')}")
    before = a.get("before") or {}
    if a.get("action") in ("pause", "abort") and not (before.get("interp") in INTERP_RUNNING and not before.get("paused")):
        reasons.append("the program was not RUNNING at the fire")
    if a.get("effect_at_fire"):
        reasons.append("the effect showed already at the fire")
    td = a.get("t_down")
    d = lambda x, y: None if x is None or y is None else round(x - y, 1)
    out["ms"] = {"down_to_up": d(a.get("t_up"), td), "down_to_fire": d(a.get("t_fire"), td),
                 "fire_to_sent_seen": d(a.get("t_sent_seen"), a.get("t_fire")), "fire_to_reply": d(a.get("t_reply"), a.get("t_fire")),
                 "down_to_status_adopted": d(a.get("t_status"), td)}
    st = a.get("status") or {}
    if td is not None and a.get("t_status") is not None:
        b = gc.bind_phase(perf, td, a["t_status"])
        if not b.ok:
            out["recorded_after_tap"] = "not proven"; reasons.append(f"no binding at the tap: {b.why}")
        elif st.get("prev_t_pub_ms") is None:
            out["recorded_after_tap"] = "not proven"; reasons.append("no publication before the effect status was received")
        else:
            lo_page = gc.gateway_to_page(st["prev_t_pub_ms"], b.relation)
            hi_page = gc.gateway_to_page(st["t_pub_ms"], b.relation) if st.get("t_pub_ms") is not None else None
            out["recorded_after_tap"] = ("yes" if lo_page[0] > td else "OPEN" if lo_page[1] > td else "no")
            out["recording_bound_ms"] = [round(lo_page[0] - td, 1), round(hi_page[1] - td, 1) if hi_page else None]
            if out["recorded_after_tap"] != "yes":
                reasons.append(f"the effect status recorded after the tap: {out['recorded_after_tap']}")
    out["operator_result"] = not reasons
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
def watchdog_bound(lines: list[dict], trace: list[dict], rel: gc.Relation, entry: float, exit_: float) -> dict:
    """No `[HB-RISING]` True-to-True gap over 200 ms placed IN or OPEN in the
    phase = every receipt gap < 201 ms there (p99 < 300 ms met). A line is
    placed by the driver's own reads of the log (it appeared between two
    reads: written in [t_prev, t_read] on the gateway's clock) — no E-Stop
    reset anchor is needed; the watchdog's own trace records (tick
    summaries, exactly anchored) must cover the phase."""
    anchors = mono_anchors(trace)
    ticks = sorted(anchors[r["pid"]] + r["t_mono_ms"] for r in trace
                   if r.get("tag") == "wd.tick_summary" and r.get("pid") in anchors)
    pe = (entry + rel.lo, exit_ + rel.hi)                        # the phase on the gateway clock (widest)
    inside = [t for t in ticks if pe[0] - 3000 <= t <= pe[1] + 3000]
    holes = [b - a for a, b in zip(inside, inside[1:])]
    if not inside or inside[0] > pe[0] + 3000 or inside[-1] < pe[1] - 3000 or (holes and max(holes) > 3000):
        return {"status": "not proven", "why": "the watchdog's own records do not cover the phase"}
    if not lines:
        return {"status": "not proven", "why": "the watchdog log was not read through the session"}
    reads = sorted(l["t_read"] for l in lines)
    if reads[0] > pe[0] or reads[-1] < pe[1]:
        return {"status": "not proven", "why": "the driver's reads of the watchdog log do not span the phase"}
    gaps = []
    for l in lines:
        m = re.match(r"^\[HB-RISING\] \+(\d+)ms True-to-True gap (\d+)ms", l.get("line", ""))
        if not m:
            continue
        gap = int(m.group(2))
        cls, page = gc.place(l["t_prev"] - gap, l["t_read"], rel, entry, exit_)
        if cls != "OUT":
            gaps.append({"gap_ms": gap, "class": cls, "page": [round(page[0], 1), round(page[1], 1)]})
    if gaps:
        return {"status": "GAPS", "gaps": gaps}
    return {"status": "bound", "statement": "no receipt gap over 200 ms: every gap < 201 ms (p99 < 300 ms met)"}


PHASE_KINDS = ("camera", "run_camera", "dialog", "idle")


# ── a phase ──
def evaluate_phase(rows: dict[str, list[dict]], step: dict, events: list[dict], wd: Optional[dict] = None) -> dict:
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
            out["watchdog"] = watchdog_bound(wd["lines"], wd["trace"], b.relation, entry, exit_)
    if step.get("mode") == "check":
        out["load"] = load_proof(rows.get("collision.progress", []), rows.get("collision.clock", []), entry, exit_)
    problems = []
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
    wdf = run / "watchdog_lines.json"
    wd = {"lines": json.loads(wdf.read_text()), "trace": trace} if wdf.exists() else None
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
            for a in rows.get("action", []):
                if step.get("action") and a.get("action") != step["action"]:
                    continue
                sp = span_to_page(rows.get("viewer.perf", []), step["g0"], step["g1"]) if step.get("g0") is not None else None
                if sp and a.get("t_fire") is not None and not (sp[0] <= a["t_fire"] <= sp[1]):
                    continue
                out["actions"].append({"step": step["name"], **action_result(a, rows.get("viewer.perf", []))})
            continue
        out["phases"].append(evaluate_phase(rows, step, events, wd))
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
        print(f"{a['step']:24} {a['action']:8} operator result {a['operator_result']} {a['ms']} {a['why_not']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
