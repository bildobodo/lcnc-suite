"""Jog leases: a continuous jog lives only while its page renews it (P1b,
machine day 2026-11-21; plan agreed with Codex R423–R426).

A continuous jog used to end only by its `jog_stop`. The release that sends
it (a finger, a key, a stick back at rest) is handled by the page's MAIN
thread; a page that hangs for 0.5–1.6 s (measured on the operator's panel)
left the axis moving for as long as it hung. The connection's heartbeat comes
from a worker and keeps beating through such a hang — it proves the
connection, never the operator's input path (Codex R399).

So a continuous jog from the WebUI carries a LEASE: an id the page chose for
the input gesture (a pointer on a jog button, a held key, a stick or a D-pad
from leaving rest to returning), renewed by `jog_renew` frames that only the
page's main thread sends (every 100 ms). The gateway:

- anchors the deadline at RECEIPT — the reader that reads the frame — to
  `t_receipt + TTL`; queue and lock time never extend it;
- renews in the reader (no handler, no queue, no lock), and only a lease that
  is still alive: a lease past its deadline is dead and stays dead;
- binds it to the picture the operator SEES (status truth S4b, 2026-12-25;
  plan agreed with Codex R807, R810–R812): each start, change and renewal
  names the `shown` status — the number of the adopted frame, one this
  connection was sent in this visibility epoch and under this Link
  (`ShownStatuses`). Only a NEWER number than the lease's last moves the
  deadline, to min(receipt + TTL, that status' poll + SHOWN_LIMIT_S): frames
  that wait in the network are received fresh by the page, and only this
  clock knows their age. The same number again extends nothing and ends
  nothing; an unknown one starts nothing;
- checks the deadline at EVERY write the lease admits (the switch to MANUAL,
  each jog), in the write's own thread;
- books every written axis with its owner (`(conn_key, id)`), a write
  generation and the controller Link of the write; the expiry stops only
  the axes still booked under the lease, through that Link (Codex R427
  MT-I09);
- keeps an ENDED lease listed with its timer until the stop of the path that
  ended it ran (Codex R427 MT-I08): an end stops new starts at once, its stop
  stays owed — a refused or dropped end is stopped at the deadline.

This module holds the decisions, pure and on `time.monotonic()` values the
caller passes in; the gateway owns the timers, the writes and the replies.
The lease ids of one connection only grow: an id at or below the highest one
begun on the connection that is not alive is DEAD, so an ended lease that was
already forgotten is never revived by a late frame.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from collections import OrderedDict
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from write_gate import Gate

#: the lease's validity (operator decision Q423-1, 2026-11-21): at 3000 mm/min
#: 500 ms are 25 mm of travel; the real overrun after a page stops renewing is
#: larger by the transport, the stop's processing and the deceleration (it is
#: measured in the sim probe, never promised here)
JOG_LEASE_TTL_S = 0.5
#: the page renews every 100 ms (jogLease.ts RENEW_MS — a test holds them
#: together): four renewals may be lost before a healthy page's lease ends
JOG_RENEW_EXPECTED_S = 0.1
#: how old the status a leased jog goes by may be, from its poll (S4b)
SHOWN_LIMIT_S = 1.5
#: the sent statuses remembered per connection: past SHOWN_LIMIT_S at 30 Hz
SHOWN_KEPT = 64
#: one renew frame names at most this many leases (a page has a few gestures)
RENEW_IDS_MAX = 16

#: the replies a dead lease's commands get
JOG_LEASE_DEAD = "Jog expired — release and press again"
JOG_LEASE_FOREIGN_LINK = "Connection to LinuxCNC changed — release and press again"
#: a start or change that names no status of this screen, or one too old
#: (the page's own words for it: jogEvidence.ts JOG_NOT_CURRENT)
JOG_NOT_SHOWN = "Position display not current — press again"

LeaseKey = Tuple[str, int]


class Shown(NamedTuple):
    """A status one connection was sent: its number and when its poll began
    (monotonic, this process)."""
    gen: int
    t_poll: float


class ShownStatuses:
    """The statuses one connection was sent, by their number — each with the
    visibility epoch and the controller Link it was recorded for. Written and
    read on the event loop."""

    def __init__(self) -> None:
        self._sent: "OrderedDict[int, Tuple[float, Optional[int], Any]]" = OrderedDict()

    def sent(self, gen: int, t_poll: float, epoch: Optional[int], link: Any) -> None:
        self._sent[gen] = (t_poll, epoch, link)
        while len(self._sent) > SHOWN_KEPT:
            self._sent.popitem(last=False)

    def named(self, raw: Any, epoch: Optional[int], link: Any) -> Optional[Shown]:
        """The status a frame names as shown; None: no number, never sent to
        this connection, of another visibility epoch or of another Link."""
        if not isinstance(raw, int) or isinstance(raw, bool):   # True == 1
            return None
        row = self._sent.get(raw)
        if row is None or row[1] != epoch or link is None or row[2] is not link:
            return None
        return Shown(raw, row[0])


@dataclass
class Lease:
    """One gesture's lease. `state`: live → ended (its source said so, or a
    stop of this client ended it) or expired (no renewal by the deadline).

    Ended is NOT settled (Codex R427 MT-I08): an end stops new starts at
    once, but its STOP is still owed until it ran — the lease stays listed
    with its timer until the path that ended it stopped its axes (`settle`),
    or the timer finds it unsettled at its deadline and stops them itself.
    `ended_by` names that path (source, abort, estop, disarm, hb_stall,
    not_connected, disconnect, stop_failed — a reported failed stop ends its
    lease, Codex R429 MT-I14; refused — a start of it was refused, admission
    package stage 2)."""
    conn_key: str
    lease_id: int
    link: Any                 # the controller Link it began on (identity compared)
    deadline: float           # monotonic
    began: float
    shown: int = -1           # the newest status number that moved the deadline
    state: str = "live"
    renewals: int = 0         # frames that moved the deadline
    repeats: int = 0          # frames that named no newer status
    least_left: Optional[float] = None   # the least time left when one moved it
    oldest_shown: float = 0.0            # the oldest status one of them named
    timer: Any = None         # the gateway's TimerHandle (owned there)
    stop_scheduled: bool = False
    ended_by: Optional[str] = None
    extra: Dict[str, Any] = field(default_factory=lambda: dict[str, Any]())

    @property
    def key(self) -> LeaseKey:
        return (self.conn_key, self.lease_id)


class LeaseTable:
    """Every lease of every connection. The event loop thread mutates it; a
    write thread only READS one lease's `state` and `deadline` (is_live) —
    single attribute reads. A lease ENDS in the gate's block (write_gate.py):
    wholly before a write's last question or wholly after it."""

    def __init__(self, ttl: float = JOG_LEASE_TTL_S, gate: Optional[Gate] = None) -> None:
        self.ttl = ttl
        self._gate = gate if gate is not None else Gate()
        self._leases: Dict[LeaseKey, Lease] = {}
        self._max_id: Dict[str, int] = {}

    # --- receipt -----------------------------------------------------------
    def receive_start(self, conn_key: str, lease_id: int, link: Any, now: float,
                      shown: Optional[Shown]) -> Tuple[Optional[Lease], Optional[str]]:
        """A frame that starts or changes a jog under `lease_id` was READ now;
        `shown`: the status it names (ShownStatuses.named).

        A new id (above every id this connection began) begins a lease — on a
        status that is known and not past SHOWN_LIMIT_S. A live lease's frame
        is a renewal: it, too, came from the page's main thread. A known lease
        past its deadline, an ended one, or a forgotten id (at or below the
        highest begun) is dead: (None, the reason) — nothing may start under
        it. (lease, a reason): the lease lives on, this frame starts nothing."""
        key = (conn_key, lease_id)
        lease = self._leases.get(key)
        current = shown is not None and now < shown.t_poll + SHOWN_LIMIT_S
        if lease is not None:
            if self._alive(lease, now):
                self._renewed(lease, now, shown)
                return lease, None if current else JOG_NOT_SHOWN
            self._mark_dead(lease, now)
            return None, JOG_LEASE_DEAD
        if lease_id <= self._max_id.get(conn_key, 0):
            return None, JOG_LEASE_DEAD
        self._max_id[conn_key] = lease_id
        if shown is None or not current:
            return None, JOG_NOT_SHOWN
        lease = Lease(conn_key=conn_key, lease_id=lease_id, link=link, shown=shown.gen,
                      deadline=min(now + self.ttl, shown.t_poll + SHOWN_LIMIT_S), began=now,
                      oldest_shown=now - shown.t_poll)
        self._leases[key] = lease
        return lease, None

    def renew(self, conn_key: str, ids: List[int], now: float, shown: Optional[Shown]) -> List[int]:
        """A `jog_renew` frame READ now, naming `shown`. A live lease moves its
        deadline when that status is newer than its last (_renewed); the ids
        that are dead (past the deadline, ended, forgotten or never begun) are
        returned — nothing revives them."""
        dead: List[int] = []
        for lease_id in ids:
            lease = self._leases.get((conn_key, lease_id))
            if lease is not None and self._alive(lease, now):
                self._renewed(lease, now, shown)
                continue
            if lease is not None:
                self._mark_dead(lease, now)
            dead.append(lease_id)
        return dead

    # --- queries -----------------------------------------------------------
    def get(self, key: LeaseKey) -> Optional[Lease]:
        return self._leases.get(key)

    def is_live(self, key: LeaseKey, now: float) -> bool:
        """The write's check (any thread): the lease exists, nothing ended it
        and its deadline is ahead. Decided by the deadline — never by whether
        the expiry timer has run yet."""
        lease = self._leases.get(key)
        return lease is not None and lease.state == "live" and now < lease.deadline

    def leases_of(self, conn_key: str) -> List[Lease]:
        return [lz for lz in self._leases.values() if lz.conn_key == conn_key]

    def __len__(self) -> int:
        return len(self._leases)

    # --- endings -----------------------------------------------------------
    def end(self, key: LeaseKey, by: str = "source") -> Optional[Lease]:
        """The source ended the gesture (or a stop of its client ended every
        gesture): no more starts under it. Returns the lease — still listed
        with its timer: its stop is owed until the caller's path ran it and
        forgot the lease — or None when unknown."""
        lease = self._leases.get(key)
        if lease is not None and lease.state == "live":
            self._ends(lease, "ended", by)
        return lease

    def unsettled(self, by: Tuple[str, ...], conn_key: Optional[str] = None) -> List[Lease]:
        """The ended leases whose stop is still owed, ended by one of `by`
        (of `conn_key` only, when given)."""
        return [lz for lz in self._leases.values()
                if lz.state == "ended" and lz.ended_by in by
                and (conn_key is None or lz.conn_key == conn_key)]

    def due(self, key: LeaseKey, now: float) -> Optional[float]:
        """The expiry timer fired: the seconds left when the lease is still
        alive (a renewal moved the deadline — re-arm for that), else None:
        the lease is now dead (marked expired unless something ended it
        first) and the caller handles its stop."""
        lease = self._leases.get(key)
        if lease is None:
            return None
        if self._alive(lease, now):
            return lease.deadline - now
        self._mark_dead(lease, now)
        return None

    def forget(self, key: LeaseKey) -> None:
        """Drop a dead lease once its stop was handled. Its id stays dead:
        the connection's highest id is kept."""
        lease = self._leases.get(key)
        if lease is not None and lease.state != "live":
            del self._leases[key]

    def drop_connection(self, conn_key: str) -> List[Lease]:
        """The connection ended: every live lease of it ends with it (by
        `disconnect`) and stays listed until its stop ran (MT-I08); the
        connection's id floor goes — a new connection has a new key."""
        gone = self.leases_of(conn_key)
        for lease in gone:
            if lease.state == "live":
                self._ends(lease, "ended", "disconnect")
        self._max_id.pop(conn_key, None)
        return gone

    # --- internals ---------------------------------------------------------
    def _renewed(self, lease: Lease, now: float, shown: Optional[Shown]) -> None:
        """A live lease's frame: only a status newer than its last moves the
        deadline (never back: receipt and poll both only grow)."""
        if shown is None or shown.gen <= lease.shown:
            lease.repeats += 1
            return
        left = lease.deadline - now
        lease.least_left = left if lease.least_left is None else min(lease.least_left, left)
        lease.oldest_shown = max(lease.oldest_shown, now - shown.t_poll)
        lease.shown = shown.gen
        lease.deadline = max(lease.deadline, min(now + self.ttl, shown.t_poll + SHOWN_LIMIT_S))
        lease.renewals += 1

    @staticmethod
    def _alive(lease: Lease, now: float) -> bool:
        return lease.state == "live" and now < lease.deadline

    def _ends(self, lease: Lease, state: str, by: Optional[str] = None) -> None:
        """The ONE place a lease stops living."""
        with self._gate.ending(by or state, lease=lease.key):
            lease.state = state
            lease.ended_by = by

    def _mark_dead(self, lease: Lease, now: float) -> None:
        if lease.state == "live":
            self._ends(lease, "expired")
            lease.extra.setdefault("dead_at", now)


def parse_renew_ids(raw: Any) -> Optional[List[int]]:
    """`jog_renew`'s `ids`: a list of 1..RENEW_IDS_MAX positive JSON integers
    (no booleans), else None (the frame renews nothing — a malformed renewal
    lets the lease run out, the safe direction)."""
    if not isinstance(raw, list):
        return None
    items: List[Any] = list(raw)  # pyright: ignore[reportUnknownArgumentType]
    if not 1 <= len(items) <= RENEW_IDS_MAX:
        return None
    out: List[int] = []
    for v in items:
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v < 2**53:
            return None
        out.append(v)
    return out


def lease_id_of(raw: Any) -> Optional[int]:
    """A command's `lease`: a positive JSON integer, else None."""
    if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw < 2**53:
        return None
    return raw
