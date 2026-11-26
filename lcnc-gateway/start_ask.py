"""The start question (start message, plans v2 + v3, Codex R502–R504) — pure.

A start from idle (Cycle Start, a Step from idle, Run from line) asks the
operator when its run would not be checked: the gateway's own start verdict
is not verified (the published preview is not this start), the page that sent
it says its collision check of the shown publication is not finished (or not
possible), the page's finished check is of another publication, or the start
is a run from line (never checked, P6-d0). The start command itself is the
question: the gateway decides with ONE rule — at the handler's entry before
anything is written, again at the run record, and once more as the AUTO
write's last admission — and answers `ask` instead of starting. The operator's
choice comes back as a consent naming that ask; it is redeemed ONCE at the
entry into an immutable proof of this start job, which the record and the
write check against their situation (never the ask store again).

Consent kinds (what the dialog's action promised):
  continue  — "the collision check goes on during the run": bound to the ask's
              verified publication and a still running page check;
  limited   — "Start without a complete collision check": an ended check with
              a named limit (only while the policy asks for it, Q-S6);
  unchecked — "this run is not checked": promises no coverage; every ask
              offers it.

Nothing here reads the controller, a file or a clock: the gateway supplies the
situation; this module decides. `gateway.py` owns the stores and the wiring.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

#: the consent kinds, weakest last
CONSENT_KINDS = ("continue", "limited", "unchecked")
#: the page's claim: is its own check calculation running, ended, not possible, none?
CLAIM_CALCS = ("running", "ended", "not_checked", "none")
#: an ended check's result class
CLAIM_RESULTS = ("full-clear", "full-findings", "restricted")
#: the start actions that take a new run record
START_ACTIONS = ("start", "step", "rfl")

#: Q-S6 (operator question, open): does an ENDED check with a named limit
#: ("start not checked", "checked to the end", "stopped at 75 %") ask at every
#: start? Default False — today's behaviour (the limit is named on the bar);
#: the `limited` consent stays dormant until the operator answers "ask".
ASK_RESTRICTED = False

#: the reply's error words when the gateway asks (≤ 60 characters)
ASK_ERROR = "Check not finished — confirm the start"
#: a client that sent no claim (an old cached page) cannot answer an ask
OLD_CLIENT_ERROR = "Reload the page to confirm this start"


@dataclass(frozen=True)
class Claim:
    """What the page that sent the start says of its OWN collision check of
    the publication it shows (never a gateway fact)."""
    version: Optional[int]
    calc: str
    result: Optional[str]


def parse_claim(raw: Any) -> Optional[Claim]:
    """The command's `check`; None when absent (an old client). A malformed
    claim reads as a check still running — the safe side: it asks."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        return Claim(None, "running", None)
    calc = raw.get("calc")
    result = raw.get("result")
    v = raw.get("version")
    version = v if isinstance(v, int) and not isinstance(v, bool) else None
    if calc not in CLAIM_CALCS:
        return Claim(version, "running", None)
    if calc == "ended" and result not in CLAIM_RESULTS:
        return Claim(version, "running", None)
    return Claim(version, calc, result if calc == "ended" else None)


@dataclass(frozen=True)
class Situation:
    """The gateway's facts at ONE decision point: its start verdict (the
    published preview is this start), the publication it compared with, the
    loaded program's identity and the start's own target."""
    verified: bool
    why: Optional[str]
    program_id: Optional[str]          # the active load
    pub_program: Optional[str]         # the publication's identity
    pub_version: Optional[int]         # the publication's version (None: none)
    action: str
    start_line: int


@dataclass(frozen=True)
class OpenAsk:
    """An ask the gateway gave ONE connection — redeemable once, by the same
    attempt, for exactly this start job."""
    ask_id: int
    conn: str
    attempt: int
    program_id: Optional[str]
    version: Optional[int]
    verified: bool
    why: Optional[str]
    reason: str
    action: str
    start_line: int
    offers: Tuple[str, ...]
    job_digest: str
    run_seq: int


@dataclass(frozen=True)
class StartProof:
    """A redeemed consent — owned by its start job alone (its handler, or the
    run-from-line sequence it created)."""
    ask_id: int
    conn: str
    attempt: int
    program_id: Optional[str]
    version: Optional[int]
    kind: str
    action: str
    start_line: int
    job_digest: str


@dataclass(frozen=True)
class Go:
    """Start. `needed`: a consent was needed and its proof matched."""
    needed: bool


@dataclass(frozen=True)
class Ask:
    """Do not start: ask (again) with these facts."""
    reason: str
    why: Optional[str]
    offers: Tuple[str, ...]


def job_digest(action: str, start_line: int, job: Optional[Dict[str, Any]] = None) -> str:
    """The start job's identity: the action, the start line and — for a run
    from line — every frozen option of the confirmed job (program, text,
    version, line, pre-measure tool and its values, retract, entry pose,
    frame and unit, spindle). Canonical JSON; a float keeps its repr."""
    body = {"action": action, "start_line": start_line, "job": job or {}}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def consent_reason(sit: Situation, claim: Optional[Claim], ask_restricted: Optional[bool] = None) -> Optional[str]:
    """Why this start needs the operator's consent — None when it needs none.
    `claim` None (an old client) or calc "none" (a device that runs no check)
    adds no reason of the page's. `ask_restricted` None: the ONE switch
    (ASK_RESTRICTED), read at the call."""
    if ask_restricted is None:
        ask_restricted = ASK_RESTRICTED
    if sit.start_line > 0:
        return "run_from_line"            # never checked (P6-d0)
    if not sit.verified:
        return "unverified"               # the preview is not this start
    if claim is not None and claim.calc != "none":
        if claim.calc == "running":
            return "check_running"
        if claim.calc == "not_checked":
            return "check_not_possible"
        if claim.version is None or claim.version != sit.pub_version:
            return "publication_changed"  # the page's finished check is of another publication
        if claim.result == "restricted" and ask_restricted:
            return "check_restricted"
    return None


def offers_for(sit: Situation, claim: Optional[Claim], ask_restricted: Optional[bool] = None) -> Tuple[str, ...]:
    """The consent kinds an ask offers: `unchecked` always; `continue` for a
    verified start from 0 whose page check still runs on THIS publication;
    `limited` for one whose page check ended with a named limit (policy)."""
    if ask_restricted is None:
        ask_restricted = ASK_RESTRICTED
    offers = ["unchecked"]
    same_pub = claim is not None and claim.version is not None and claim.version == sit.pub_version
    if sit.verified and sit.start_line == 0 and claim is not None and same_pub:
        if claim.calc == "running":
            offers.insert(0, "continue")
        elif claim.calc == "ended" and claim.result == "restricted" and ask_restricted:
            offers.insert(0, "limited")
    return tuple(offers)


def redeem(ask: Optional[OpenAsk], *, conn: str, attempt: Optional[int], program_id: Optional[str],
           active_program_id: Optional[str], action: str, start_line: int, digest: str,
           consent: Any, run_seq: int) -> Optional[StartProof]:
    """The consent of THIS command against the connection's open ask — a
    proof, or None (nothing redeemed). Every binding must hold: the ask, the
    same attempt, connection, program (the active load too), action, start
    line and job, no run begun since the ask, and a kind the ask OFFERED (a
    page never widens an ask)."""
    if ask is None or not isinstance(consent, dict):
        return None
    kind = consent.get("kind")
    if (consent.get("ask_id") != ask.ask_id or attempt is None or attempt != ask.attempt
            or conn != ask.conn or program_id is None or program_id != ask.program_id
            or program_id != active_program_id or action != ask.action or start_line != ask.start_line
            or digest != ask.job_digest or run_seq != ask.run_seq or kind not in ask.offers):
        return None
    return StartProof(ask_id=ask.ask_id, conn=conn, attempt=ask.attempt, program_id=ask.program_id,
                      version=ask.version, kind=kind, action=action, start_line=start_line, job_digest=digest)


def proof_matches(proof: StartProof, sit: Situation, claim: Optional[Claim], digest: str) -> bool:
    """Does the proof cover THIS point's situation? `continue` / `limited`:
    the ask's own verified publication, unchanged, and the claim the consent
    was given for; `unchecked`: the same program, action, line and job —
    any publication, any verdict, no coverage promised."""
    if (proof.program_id != sit.program_id or proof.action != sit.action
            or proof.start_line != sit.start_line or proof.job_digest != digest):
        return False
    if proof.kind == "unchecked":
        return True
    if not sit.verified or sit.pub_program != proof.program_id or sit.pub_version != proof.version:
        return False
    if claim is None or claim.version != proof.version:
        return False
    if proof.kind == "continue":
        return claim.calc == "running"
    if proof.kind == "limited":
        return claim.calc == "ended" and claim.result == "restricted"
    return False


def decide(sit: Situation, claim: Optional[Claim], proof: Optional[StartProof], digest: str,
           ask_restricted: Optional[bool] = None) -> "Go | Ask":
    """ONE rule, the same at every point: start when no consent is needed
    (an ordinary start, whatever proof came along), or when the proof covers
    this situation; else ask with the current facts."""
    reason = consent_reason(sit, claim, ask_restricted)
    if reason is None:
        return Go(needed=False)
    if proof is not None and proof_matches(proof, sit, claim, digest):
        return Go(needed=True)
    return Ask(reason=reason, why=sit.why if not sit.verified else None,
               offers=offers_for(sit, claim, ask_restricted))


@dataclass
class AskBook:
    """The open asks, one per connection (gateway-owned; this class only
    keeps the bookkeeping rules in one place). An ask is voided by a NEW
    attempt of its connection, by the connection's end and — read at the
    redemption — by a program change or a run begun since."""
    _next: int = 0
    open: Dict[str, OpenAsk] = field(default_factory=dict)

    def issue(self, *, conn: str, attempt: int, sit: Situation, claim: Optional[Claim], ask: Ask,
              digest: str, run_seq: int) -> OpenAsk:
        self._next += 1
        oa = OpenAsk(ask_id=self._next, conn=conn, attempt=attempt, program_id=sit.program_id,
                     version=sit.pub_version, verified=sit.verified, why=ask.why, reason=ask.reason,
                     action=sit.action, start_line=sit.start_line, offers=ask.offers,
                     job_digest=digest, run_seq=run_seq)
        self.open[conn] = oa
        return oa

    def take(self, conn: str, attempt: Optional[int], has_consent: bool) -> Optional[OpenAsk]:
        """The connection's open ask for a start command of `attempt`: a
        command of ANOTHER attempt voids it (a really new attempt) and gets
        none; the confirming command of the same attempt gets it — and the
        redemption consumes it (`consume`). A command of the same attempt
        WITHOUT a consent is a new question of that attempt: the old ask
        goes."""
        oa = self.open.get(conn)
        if oa is None:
            return None
        if attempt is None or attempt != oa.attempt or not has_consent:
            self.open.pop(conn, None)
            return None
        return oa

    def consume(self, conn: str, ask_id: int) -> None:
        oa = self.open.get(conn)
        if oa is not None and oa.ask_id == ask_id:
            self.open.pop(conn, None)

    def drop_conn(self, conn: Optional[str]) -> None:
        if conn is not None:
            self.open.pop(conn, None)


def ask_reply(oa: OpenAsk, at: str, old_client: bool) -> Dict[str, Any]:
    """The reply of a start that asks. An old client (no claim) cannot answer
    an ask: it gets the reload words instead."""
    if old_client:
        return {"ok": False, "error": OLD_CLIENT_ERROR}
    return {"ok": False, "error": ASK_ERROR,
            "ask": {"ask_id": oa.ask_id, "attempt": oa.attempt, "program_id": oa.program_id,
                    "version": oa.version, "verified": oa.verified, "why": oa.why, "reason": oa.reason,
                    "action": oa.action, "start_line": oa.start_line, "offers": list(oa.offers), "at": at,
                    "ask_restricted": ASK_RESTRICTED}}
