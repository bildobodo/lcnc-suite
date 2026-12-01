#!/usr/bin/env python3
"""The guided visible acceptance's clocks (plan guided v3 §1, v4 §1–§2; Codex
R563–R565). Pure: no clock read, no file, no gateway.

THE GATEWAY ↔ PAGE RELATION (v4 §1). The bound page's `viewer.perf` rows
carry its heartbeat pairs `{seq, hs, hr (WS-worker clock), g (gateway
CLOCK_MONOTONIC ms), pid}` and the row's worker ↔ page relation
`clk_l/clk_u` (θ_w = worker − page ∈ [clk_l, clk_u], so page = worker − θ_w).
The gateway stamped `g` between the worker's send `hs` and its receipt `hr`,
so θ = gateway − page ∈ [g − hr + clk_l, g − hs + clk_u], widened by the
stamps' rounding — an INTERVAL, no equal legs assumed.

  * One binding = one page, one gateway pid, one connection (`conn`), one
    worker relation generation (`clk_gen`) with no contradiction.
  * A phase's relation is FIXED AT ITS ENTRY: the intersection of the pairs
    of its binding from entry − 10 s up to the entry (at least two). Later
    pairs (in the phase and up to exit + 10 s) can only CONTRADICT it (an
    interval that does not overlap → the phase is invalid); they never
    narrow it, so an event OPEN under the fixed relation stays OPEN (R564's
    pair at X + 500 ms).
  * No binding: fewer than two pairs before the entry, a pair gap over 10 s
    in [entry − 10 s, exit], another pid / connection / relation generation,
    an invalid or contradicted worker relation in a row of the phase.

A gateway event `[g_lo, g_hi]` (gateway monotonic ms) lies on the page at
[g_lo − θ_hi, g_hi − θ_lo]: wholly inside the phase → IN, wholly outside →
OUT, else OPEN — an OPEN event keeps a phase from "no relevant events".

THE COLLISION WORKER ↔ PAGE RELATION (v4 §2, R565 Q-G6), per instance, from
the page's `browser.collision.clock` exchanges {p0, w, p1} (p0/p1 page,
w that instance's clock): θ = worker − page ∈ [w − p1, w − p0] ± slack —
the whole forwarding through the coordinator lies inside [p0, p1]. Fixed at
the phase entry from the instance's exchanges before it (after its last
contradiction); a later exchange only contradicts. A word's source time
`wt` lies on the page at [wt − θ_hi, wt − θ_lo]; its delivery age at receipt
r is the interval [r − s_hi, r − s_lo]: lower bound > 250 → backlog, upper
bound ≤ 250 → within, between → unclear (R565).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional

PAIR_WINDOW_MS = 10_000      # the pairs that fix a phase's relation: entry − 10 s … entry
PAIR_GAP_MS = 10_000         # a longer pair gap inside the phase: no binding
PAIR_ROUND_MS = 2.0          # hs / hr coarsened ≤ 1 ms each, g to the µs, clk to 1 µs
WORKER_SLACK_MS = 4.2        # the page's CLK_SLACK_MS (4) + the rows' 0.1 ms rounding
BACKLOG_MS = 250


@dataclass
class Relation:
    lo: float
    hi: float
    n: int = 0

    def overlaps(self, lo: float, hi: float) -> bool:
        return lo <= self.hi and hi >= self.lo


@dataclass
class Binding:
    """A phase's gateway relation fixed at its entry, or why there is none."""
    ok: bool
    why: Optional[str] = None
    relation: Optional[Relation] = None
    pid: Optional[int] = None
    later_checked: int = 0
    contradicted_by: Optional[dict] = None
    pairs_before: int = 0
    details: dict = field(default_factory=dict)


def pair_interval(p: dict, clk_l: float, clk_u: float, rnd: Optional[float] = None) -> tuple[float, float]:
    """θ = gateway − page for one heartbeat pair."""
    rnd = PAIR_ROUND_MS if rnd is None else rnd
    return (p["g"] - p["hr"] + clk_l - rnd, p["g"] - p["hs"] + clk_u + rnd)


def pair_page_time(p: dict, clk_l: float, clk_u: float) -> tuple[float, float]:
    """When the pair's answer reached the page (worker receipt hr → page)."""
    return (p["hr"] - clk_u, p["hr"] - clk_l)


def _pairs_of(rows: Iterable[dict]) -> list[dict]:
    out = []
    for r in rows:
        for p in r.get("hb_pairs") or []:
            out.append({**p, "_clk_l": r.get("clk_l"), "_clk_u": r.get("clk_u"), "_clk_gen": r.get("clk_gen"),
                        "_conn": r.get("conn"), "_conflicts": r.get("clk_conflicts", 0), "_row_end": r.get("win_end")})
    return out


def bind_phase(rows: list[dict], entry: float, exit_: float) -> Binding:
    """The phase's gateway ↔ page relation, fixed at `entry` (page ms), from
    the bound page's perf rows (already filtered to ONE page)."""
    lo_w, hi_w = entry - PAIR_WINDOW_MS, exit_ + PAIR_WINDOW_MS
    # the rows that matter: from the window before the entry to exit + 10 s
    span = [r for r in rows if r.get("win_end", 0) > lo_w and r.get("win_start", 0) < hi_w]
    if not span:
        return Binding(False, "no perf rows around the phase")
    for r in span:
        if r.get("clk_l") is None or r.get("clk_u") is None:
            return Binding(False, f"the worker relation is not valid in a row ending {r.get('win_end')}")
        if r.get("clk_conflicts", 0):
            return Binding(False, f"the worker relation was contradicted in a row ending {r.get('win_end')}")
    gens = {r.get("clk_gen") for r in span}
    if len(gens) != 1 or None in gens:
        return Binding(False, f"the worker relation began anew around the phase (generations {sorted(map(str, gens))})")
    conns = {r.get("conn") for r in span}
    if len(conns) != 1 or None in conns:
        return Binding(False, f"another connection around the phase ({sorted(map(str, conns))})")
    pairs = _pairs_of(span)
    for p in pairs:
        p["_page"] = pair_page_time(p, p["_clk_l"], p["_clk_u"])
        p["_theta"] = pair_interval(p, p["_clk_l"], p["_clk_u"])
    pairs.sort(key=lambda p: p["_page"][0])
    pids = {p["pid"] for p in pairs}
    if len(pids) > 1:
        return Binding(False, f"another gateway around the phase (pids {sorted(pids)})")
    before = [p for p in pairs if p["_page"][0] >= lo_w and p["_page"][1] <= entry]
    if len(before) < 2:
        return Binding(False, f"{len(before)} heartbeat pair(s) in the 10 s before the entry (two needed)")
    lo = max(p["_theta"][0] for p in before)
    hi = min(p["_theta"][1] for p in before)
    if lo > hi:
        return Binding(False, "the pairs before the entry contradict each other", pairs_before=len(before))
    rel = Relation(lo, hi, len(before))
    # pair gaps through the phase: from the last pair before the entry to the
    # exit, none longer than PAIR_GAP_MS (the exit itself counts as an edge)
    times = [p["_page"][0] for p in pairs if lo_w <= p["_page"][0] <= exit_]
    gaps = [b - a for a, b in zip(times, times[1:])] + [exit_ - times[-1]]
    if max(gaps) > PAIR_GAP_MS:
        return Binding(False, f"a heartbeat pair gap over {PAIR_GAP_MS // 1000} s in the phase (largest {max(gaps):.0f} ms)",
                       relation=rel, pairs_before=len(before))
    # every OTHER pair around the phase — later ones, and those straddling the
    # entry (p_lo < E < p_hi) or the window's start (R566 MT-I85): they can
    # only contradict the fixed relation, never narrow it; an uncertain edge
    # never hides contradicting evidence
    used = {id(p) for p in before}
    later = [p for p in pairs if id(p) not in used and p["_page"][1] >= lo_w and p["_page"][0] <= hi_w]
    for p in later:
        if not rel.overlaps(*p["_theta"]):
            return Binding(False, "a later heartbeat pair contradicts the relation fixed at the entry (a clock step)",
                           relation=rel, pid=next(iter(pids)), later_checked=len(later), pairs_before=len(before),
                           contradicted_by={"seq": p.get("seq"), "theta": p["_theta"]})
    return Binding(True, relation=rel, pid=next(iter(pids)), later_checked=len(later), pairs_before=len(before))


def place(g_lo: float, g_hi: float, rel: Relation, entry: float, exit_: float) -> tuple[str, tuple[float, float]]:
    """A gateway event [g_lo, g_hi] against the phase: IN / OUT / OPEN, and
    its page interval."""
    page = (g_lo - rel.hi, g_hi - rel.lo)
    if entry < page[0] and page[1] < exit_:
        return "IN", page
    if page[1] < entry or page[0] > exit_:
        return "OUT", page
    return "OPEN", page


def gateway_to_page(g: float, rel: Relation) -> tuple[float, float]:
    """A gateway instant on the page clock (an interval)."""
    return (g - rel.hi, g - rel.lo)


# ── the collision worker relations (per instance) ──
def worker_relation(exchanges: list[dict], instance: str, entry: float,
                    slack: Optional[float] = None) -> tuple[Optional[Relation], Optional[str]]:
    """The instance's relation fixed at `entry` from its exchanges answered
    before it (after the last contradiction among them)."""
    slack = WORKER_SLACK_MS if slack is None else slack
    ex = sorted((e for e in exchanges if e.get("instance") == instance and e.get("p1") is not None
                 and e["p1"] <= entry), key=lambda e: e["p1"])
    if not ex:
        return None, f"no clock exchange of instance {instance} before the entry"
    rel: Optional[Relation] = None
    for e in ex:
        lo, hi = e["w"] - e["p1"] - slack, e["w"] - e["p0"] + slack
        if rel is None or not rel.overlaps(lo, hi):
            rel = Relation(lo, hi, 1)      # the first, or anew after a contradiction
        else:
            rel = Relation(max(rel.lo, lo), min(rel.hi, hi), rel.n + 1)
    return rel, None


def worker_contradiction(exchanges: list[dict], instance: str, rel: Relation, entry: float, until: float,
                         slack: Optional[float] = None) -> Optional[dict]:
    """An exchange not used for the fixed relation — answered after the entry,
    INCLUDING one that straddles it (p0 < E < p1, R566 MT-I85) — up to
    `until`, that contradicts the fixed relation: the phase's source times
    are then unbound. It never narrows the relation."""
    slack = WORKER_SLACK_MS if slack is None else slack
    for e in exchanges:
        if e.get("instance") != instance or e.get("p0") is None or e.get("p1") is None:
            continue
        if not (e["p1"] > entry and e["p0"] <= until):
            continue
        lo, hi = e["w"] - e["p1"] - slack, e["w"] - e["p0"] + slack
        if not rel.overlaps(lo, hi):
            return {"n": e.get("n"), "theta": (lo, hi)}
    return None


def source_interval(wt: float, rel: Relation) -> tuple[float, float]:
    """A word's source time on the page clock."""
    return (wt - rel.hi, wt - rel.lo)


def delivery_age(receipt: float, src: tuple[float, float]) -> tuple[float, float]:
    """[r − s_hi, r − s_lo] (R565)."""
    return (receipt - src[1], receipt - src[0])


def backlog_class(age: tuple[float, float], bound: float = BACKLOG_MS) -> str:
    if age[0] > bound:
        return "backlog"
    if age[1] <= bound:
        return "within"
    return "unclear"
