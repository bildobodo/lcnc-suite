"""Whether what the page shows still fits the machine: the drift decision, opened
by the end of an action or by the machine coming to rest, ended by "nothing
changed" or by the parse it began. The end of an action is told here because
that is what it opens.

Used as `gw_drift.name`, never `from gw_drift import` (gateway_source.py)."""
from typing import Any, Dict, Optional
import lcnc_trace as _trace
from calc_lifetime import Action as _Action
import gw_state
import gw_start
import gw_lane


# ---- The drift decision (P2b-2, plan v4 — variant 1, MT439-02) ----
# An idle check waits for the gateway's FIRST drift decision after an idle
# transition or an input action's end — `pending` until the next complete
# evaluation of the drift edges says `none`, or a parse is scheduled
# (`parse {job}`; its end — published version or why not — rides along) —
# per (program generation, input generation). The page waits at most 3 s
# for a decision (its named one-time fallback), a named parse under the
# parse's own bound and its adoption.
# (from the start: none — no idle transition or action of this process yet;
# the field rides every frame, so a page never has to guess)
# Each decision is a ROUND with its own number on the wire (Codex R446
# MT-I26): an idle edge opens a new round without any input write, so the
# generation alone cannot tell two rounds apart — the page's deadline and its
# one fallback belong to the round, never to a guess from `pending`.
_dd_round = 0


_drift_decision: Optional[Dict[str, Any]] = {"state": "none", "gen": [0, 0], "round": 0, "why": "start"}


_dd_prev_idle: Optional[bool] = None


def _dd_pending(why: str) -> None:
    global _drift_decision, _dd_round
    _dd_round += 1
    _drift_decision = {"state": "pending", "gen": list(gw_start._calc_gen.snapshot()), "round": _dd_round, "why": why}


def _dd_decide(state: str, job: Optional[int] = None) -> None:
    """The pending decision ends: `none` or `parse` (with its job) — in its
    round. A decision already made stays until the next pending. A named
    job's end is kept IN the decision (Codex R446 MT-I27: the bounded job
    store may drop it while the decision is still sent)."""
    global _drift_decision
    if _drift_decision is None or _drift_decision["state"] != "pending":
        return
    _drift_decision = {"state": state, "gen": _drift_decision["gen"], "round": _drift_decision["round"],
                       **({"job": job} if job is not None else {})}
    if job is not None and job in gw_state._bulk.job_ends:
        _drift_decision.update(gw_state._bulk.job_ends[job])   # it ended already
    _trace.emit("gcode.drift_decision", state=state, job=job, gen=_drift_decision["gen"],
                round=_drift_decision["round"])


def _dd_job_ended(job: int, end: Dict[str, Any]) -> None:
    """A parse job ended (bulk_pipeline's on_job_end): the decision that
    names it keeps its terminal state for as long as it is sent."""
    d = _drift_decision
    if d is not None and d.get("state") == "parse" and d.get("job") == job:
        d.update(end)


def _dd_idle_edge(idle: bool) -> None:
    """The interpreter's idle transition opens a decision."""
    global _dd_prev_idle
    if idle and _dd_prev_idle is False:
        _dd_pending("idle")
    _dd_prev_idle = idle


def _release_action(action: Optional[_Action], how: str) -> None:
    """An input action's queue ownership ends (P2b-3): its handler ended —
    `ok` / `error` / `cancelled` — or its queued job was dropped (superseded
    by a stop, the client gone). Its observers own it on."""
    if action is None:
        return
    gw_lane._actions.release(action, how)
    _trace_ended_actions()


def _trace_ended_actions() -> None:
    for a in gw_lane._actions.take_ended():
        if a.outcome != "refused_before_write":
            _dd_pending(f"action:{a.what}")   # its end opens a drift decision (P2b-2)
        _trace.emit("action.ended", what=a.what, outcome=a.outcome, handler=a.handler,
                    writes=sum(1 for o in a.observers if o.state != "refused"),
                    held_ms=round(((a.end_t or a.t) - a.t) * 1000))
