"""What the stall observer concludes — no clock, no /proc, no pipe (M9 part 1).

Three parts, each fed by ``stall_observer.py`` and by the tests alike:

- ``Frames``: bytes from the pipe → whole, checked records (``stallnote.c``).
- ``Notes``: records → what the gateway's two producers did last, what is known
  to be missing, and the slow writes.
- ``Incidents``: the sources' states → begin, added cause, end.

All times are CLOCK_MONOTONIC nanoseconds, the clock both processes share.
What is not known is said as unknown, never as "nothing open".
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

REC = struct.Struct("<IBBBBQQ4QII")
SIZE = REC.size
MAGIC = 0x4E4C5453
_MAGIC = struct.pack("<I", MAGIC)
BEAT, BEGIN, END, STAND = 1, 2, 3, 4
STAND_PARTS = 8
KINDS = 512                  # calls remembered by name: more than the ring and the stands hold
OUTCOMES = {0: "returned", 1: "not_sent", 2: "raised"}

MS = 1_000_000
SLOW_NS = 40 * MS            # a write worth a line of its own
SILENT_NS = 300 * MS         # no beat (trigger 2)
FRESH_NS = 150 * MS          # a living sender's stand is 50 ms old at most; an older one says nothing about now
TASK_NS = 500 * MS           # milltask without a context switch (trigger 1)
CALM_NS = 1000 * MS          # a source runs again once it ran this long
OWN_GAP_NS = 150 * MS        # the observer itself slept
CAUSES = 16                  # standstills listed in an incident's end; the rest are counted


@dataclass(frozen=True)
class Rec:
    type: int
    code: int
    part: int
    parts: int
    seq: int
    t: int
    w: Tuple[int, int, int, int]


class Frames:
    """The pipe's bytes as records. A reader that took over mid-record finds the
    next boundary by the magic word AND the checksum; what it drops is counted."""

    def __init__(self) -> None:
        self._buf = b""
        self.dropped = 0      # bytes

    def feed(self, data: bytes) -> List[Rec]:
        buf, out, at = self._buf + data, [], 0
        while len(buf) - at >= SIZE:
            raw = buf[at:at + SIZE]
            f = REC.unpack(raw)
            if f[0] == MAGIC and f[-1] == zlib.crc32(raw[:-4]):
                out.append(Rec(f[1], f[2], f[3], f[4], f[5], f[6], f[7:11]))
                at += SIZE
                continue
            nxt = buf.find(_MAGIC, at + 1)
            # no word ahead: its first three bytes may still be the tail
            nxt = nxt if nxt >= 0 else max(at + 1, len(buf) - len(_MAGIC) + 1)
            self.dropped += nxt - at
            at = nxt
        self._buf = buf[at:]
        return out


def kind_name(w0: int, w1: int) -> str:
    return struct.pack("<QQ", w0, w1).rstrip(b"\0").decode("ascii", "replace")


@dataclass
class Beat:
    seq: int
    t: int
    beating: bool
    ident: Tuple[int, int]   # linuxcncsvr: pid, start ticks


@dataclass
class Write:
    call: int
    kind: str
    t: int


@dataclass
class End:
    call: int
    outcome: str
    t: int
    dur: int


@dataclass
class Stand:
    no: int
    t: int
    late: int
    stands_lost: int
    errors: int
    errno: int
    lost: Tuple[int, int]            # loop, writer: ring + pipe
    ends_done: int                   # ends taken from the ring (sent or lost in the pipe)
    refused: Optional[int]           # ends the full ring refused; None = the writer's part is not cleared up
    beat_clear: bool
    write_clear: bool
    foreign: Tuple[int, int]


class Notes:
    """What the gateway noted. Two views that never mix:

    - the newest state (`beat`, `begin`, `end`): from whatever names it first, a
      record or a stand; an older record read later never sets it back;
    - the account of the ends: every end the gateway produced is seen, refused by
      the full ring, or was taken from the ring and lost in the pipe — each
      counted by the side that knows it, never estimated from the other.

    A record and its command belong together by the call number alone."""

    def __init__(self) -> None:
        self.beat: Optional[Beat] = None
        self.begin: Optional[Write] = None
        self.end: Optional[End] = None
        self.stand: Optional[Stand] = None
        self._parts: List[Rec] = []
        self._beat_read = 0                 # the newest beat `new_beats` told of
        self._beats: Dict[int, int] = {}    # beats since then: seq → time
        self._kinds: Dict[int, str] = {}    # call → its command, of the calls still to come
        self._seen_ends = 0                 # end records since the last stand
        self._seen_call = 0                 # the last end record's call
        self._stand_call = 0                # the last stand's end
        self._refused: Optional[int] = None  # as last read
        # ends a stand named whose record is still in the ring: call → (the end,
        # how many ends the sender has taken once it was this one's turn)
        self._due: Dict[int, Tuple[End, int]] = {}
        self._slow: List[Dict[str, Any]] = []

    # -- the records -------------------------------------------------------

    def take(self, r: Rec) -> List[Dict[str, Any]]:
        if r.type == BEAT:
            self._beat(Beat(r.seq, r.t, bool(r.code), (r.w[0], r.w[1])))
        elif r.type == BEGIN:
            self._begin(Write(r.w[2], kind_name(r.w[0], r.w[1]), r.t))
        elif r.type == END:
            end = End(r.w[2], OUTCOMES.get(r.code, str(r.code)), r.t, r.w[0])
            self._seen_ends += 1
            self._seen_call = end.call
            self._due.pop(end.call, None)
            self._note_slow(end)
            self._end(end)
        elif r.type == STAND:
            return self._stand_part(r)
        return []

    def _beat(self, b: Beat) -> None:
        if b.seq > self._beat_read:
            self._beats[b.seq] = b.t
        if self.beat is None or b.seq > self.beat.seq:
            self.beat = b

    def new_beats(self) -> Optional[int]:
        """The time of the oldest beat read since the last call; None = no new
        one, 0 = one before it is missing, so its time is not known."""
        if not self._beats:
            return None
        first, last, n = min(self._beats), max(self._beats), len(self._beats)
        whole = last - first + 1 == n and first == (self._beat_read or first - 1) + 1
        oldest, self._beat_read = self._beats[first] if whole else 0, last
        self._beats.clear()
        return oldest

    def _begin(self, b: Write) -> None:
        self._kinds[b.call] = b.kind
        while len(self._kinds) > KINDS:
            del self._kinds[next(iter(self._kinds))]
        if self.begin is None or b.call > self.begin.call:
            self.begin = b

    def _end(self, e: End) -> None:
        if self.end is None or e.call > self.end.call:
            self.end = e

    def _note_slow(self, e: End) -> None:
        if e.dur > SLOW_NS:              # `op` None: its begin was lost
            self._slow.append({"op": self._kinds.get(e.call), "call": e.call,
                               "ms": round(e.dur / MS, 1), "outcome": e.outcome, "t_end": e.t})

    def _stand_part(self, r: Rec) -> List[Dict[str, Any]]:
        if r.part != len(self._parts) or (self._parts and r.seq != self._parts[0].seq):
            self._parts = []
        if r.part == len(self._parts):
            self._parts.append(r)
        if len(self._parts) < STAND_PARTS or r.parts != STAND_PARTS:
            return []
        parts, self._parts = self._parts, []
        return self._whole_stand([p.w for p in parts], parts)

    def _whole_stand(self, w: List[Tuple[int, int, int, int]], p: List[Rec]) -> List[Dict[str, Any]]:
        beat_clear, write_clear = bool(p[1].code), bool(p[3].code)
        s = Stand(no=p[0].seq, t=p[0].t, late=w[0][0], stands_lost=w[0][1], errors=w[0][2], errno=w[0][3],
                  lost=(w[1][2] + w[1][3], w[3][2] + w[3][3]), ends_done=w[6][1],
                  refused=w[6][2] if write_clear else None, beat_clear=beat_clear, write_clear=write_clear, foreign=(w[7][0], w[7][1]))
        if beat_clear and w[1][0]:
            self._beat(Beat(w[1][0], w[2][1], bool(w[2][0]), (w[2][2], w[2][3])))
        if write_clear and w[4][2]:
            self._begin(Write(w[4][2], kind_name(w[4][0], w[4][1]), w[4][3]))
            if w[5][0]:
                end = End(w[5][0], OUTCOMES.get(w[5][1], str(w[5][1])), w[5][2], w[5][3])
                self._end(end)
                self._stand_end(end, kept=bool(w[6][3]), turn=w[6][0] - w[6][2], done=s.ends_done)
        for call in [c for c, (_, turn) in self._due.items() if turn <= s.ends_done]:
            self._note_slow(self._due.pop(call)[0])    # its turn is over and it never came
        return self._close_section(s)

    def _stand_end(self, e: End, kept: bool, turn: int, done: int) -> None:
        """An end only a stand may ever name: the ring refused it, or it is lost
        in the pipe — which the sender's count tells once its turn is over."""
        new, self._stand_call = e.call > self._stand_call, max(self._stand_call, e.call)
        if not new or self._seen_call >= e.call:
            return
        if self.stand is None and (not kept or turn <= done):
            return                              # before this reader's time
        if kept:
            self._due[e.call] = (e, turn)
        else:
            self._note_slow(e)

    # -- the slow writes ---------------------------------------------------

    def _close_section(self, s: Stand) -> List[Dict[str, Any]]:
        """Between two stands: every slow write a line, and whether "every" holds."""
        old, self.stand = self.stand, s
        seen, self._seen_ends = self._seen_ends, 0
        slow, self._slow = self._slow, []
        missed: Optional[int] = None           # what a predecessor saw is unknown
        if s.refused is not None and self._refused is not None and old is not None:
            refused = s.refused - self._refused
            if old.write_clear or not refused:  # else: in this section or in the unread one before it
                missed = max(0, s.ends_done - old.ends_done - seen) + refused
        if s.refused is not None:
            self._refused = s.refused
        if not missed and old is not None and s.foreign[1] != old.foreign[1]:
            missed = None                      # another thread wrote too: its writes are in no account
        rows = [{"tag": "write.slow", **r, "complete": None if missed is None else missed == 0, "unseen": missed} for r in slow]
        if missed and not rows:
            rows.append({"tag": "write.unseen", "writes": missed + seen, "seen": seen, "unseen": missed})
        if old is not None and s.lost != old.lost:
            rows.append({"tag": "stall.notes_lost", "beats": s.lost[0] - old.lost[0], "writes": s.lost[1] - old.lost[1]})
        if old is not None and s.foreign != old.foreign:
            rows.append({"tag": "stall.foreign_note", "loop": s.foreign[0], "writer": s.foreign[1]})
        return rows

    # -- what is known now -------------------------------------------------

    def stand_age(self, now: int) -> Optional[int]:
        return None if self.stand is None else max(0, now - self.stand.t)

    def silent(self, now: int) -> bool:
        """No note from the gateway at all: no beat, and no stand that is fresh.
        Judged when the beat's limit is over: the last stand came up to 50 ms
        after the last beat, so the beat's limit would still call it fresh."""
        return (self.beat is not None or self.stand is not None) \
            and (self.beat is None or now - self.beat.t > SILENT_NS) \
            and (self.stand is None or now - self.stand.t > FRESH_NS)

    def write_view(self, now: int) -> Dict[str, Any]:
        """The command thread: `open` true / false, or None = not known (no
        fresh stand, or one whose writer part was not cleared up)."""
        age = self.stand_age(now)
        known = age is not None and age <= FRESH_NS and self.stand is not None and self.stand.write_clear \
            and not self.stand.foreign[1]      # another thread writes too: its begins are in no stand
        b, e = self.begin, self.end
        is_open = b is not None and (e is None or b.call > e.call)
        view: Dict[str, Any] = {"open": is_open if known else None,
                                "stand_age_ms": None if age is None else round(age / MS)}
        if b is not None and is_open:
            view["last"] = {"op": b.kind, "call": b.call, "began_ms_ago": round((now - b.t) / MS), "ended": False}
        elif e is not None:                    # `op` None: its begin was lost
            view["last"] = {"op": self._kinds.get(e.call), "call": e.call,
                            "began_ms_ago": round((now - e.t + e.dur) / MS),
                            "ended": True, "outcome": e.outcome, "ms": round(e.dur / MS, 1)}
        return view


# ── the sources and the incident ───────────────────────────────────────────

RUNS, STANDS, OFF, UNKNOWN = "runs", "stands", "off", "unknown"


@dataclass
class Source:
    """One thing that must move. Coming back from off or unknown restarts its
    limit; a new identity closes the old series as incomplete."""

    name: str
    limit: int
    state: str = UNKNOWN
    ident: Any = None
    moved: int = 0                # its last movement
    exact: bool = False           # that time is known; else it moved then at the latest
    watched: int = 0              # the limit counts from here at the earliest
    since: int = 0                # in this state since
    changed: bool = False         # another identity took over at this tick
    unwatched: bool = False       # at this tick: it moved, or may have, while nobody watched

    def see(self, now: int, ident: Any, moved: Optional[int], wanted: bool = True, oldest: Optional[int] = None,
            exact: bool = True, known: Optional[int] = None) -> None:
        """`moved` = the time of its last movement (`exact`: else at the latest);
        None = not readable. `oldest` = of the movements first known at this
        tick, the oldest one's time. Reading takes time: it was all done by
        `now`, and what was not seen to move is known to stand until `known`,
        the time before it (None: they are one)."""
        known = now if known is None else known
        if oldest is not None and now - oldest > OWN_GAP_NS:
            self.unwatched = True
        self.changed = ident is not None and self.ident is not None and ident != self.ident
        if ident is not None:
            self.ident = ident
        if moved is None:
            return self._to(UNKNOWN, now)
        if not wanted:                     # said long ago: whether it still is, is not known
            return self._to(OFF if known - moved <= self.limit else UNKNOWN, now)
        anew = self.state in (OFF, UNKNOWN) or self.changed
        if anew or moved > self.moved:
            self.moved, self.exact = moved, exact
        if anew:
            self.watched = self.since = now
            self.state = RUNS
            return None
        return self._to(STANDS if known - max(self.moved, self.watched) > self.limit else RUNS, now)

    def own_gap(self, now: int) -> None:
        """The observer slept: what it did not watch triggers nothing, the limit
        counts anew. One that stood goes on standing until it is seen to move."""
        if self.state != STANDS:
            self.watched = now
        if self.state == RUNS:
            self.since, self.unwatched = now, True

    def _to(self, state: str, now: int) -> None:
        if state != self.state:
            self.state, self.since = state, now


@dataclass
class Incident:
    no: int
    begin: int
    #: each standstill of a source, over once it ran for CALM_NS (a shorter run
    #: belongs to it) or another identity took over; a closed one stays as it ended
    causes: List[Dict[str, Any]] = field(default_factory=list)
    recorded: bool = True


class Incidents:
    """One incident at a time; a second source that stops joins it."""

    def __init__(self, sources: List[Source], every: int = 30_000 * MS) -> None:
        self.sources = sources
        self.every = every
        self.now: Optional[Incident] = None
        self._count = 0
        self._recorded_at: Optional[int] = None
        self._unrecorded = 0

    def tick(self, now: int) -> List[Dict[str, Any]]:
        """`now` = until when the sources are known to stand or to run."""
        out: List[Dict[str, Any]] = []
        for s in self.sources:
            cause = next((c for c in self.now.causes if c["source"] == s.name and "ended" not in c), None) if self.now else None
            if s.changed and cause is not None:
                cause["ended"], cause = "identity_changed", None
            if s.state == STANDS and cause is None:
                out.append(self._stopped(s, now))
            elif cause is not None:
                self._follow(cause, s, now)
            s.unwatched = False
        if self.now is not None:
            out += self._ended(now)
        return out

    @staticmethod
    def _follow(cause: Dict[str, Any], s: Source, now: int) -> None:
        """An open standstill: when its source came back, and since when for good.
        Its length is known only if every movement up to there was seen in time."""
        cause["unwatched"] = cause.get("unwatched") or s.unwatched or s.state not in (RUNS, STANDS)
        if s.state != RUNS:
            cause.pop("back", None)
            return
        cause.setdefault("back", s.since)
        if now - s.since >= CALM_NS:
            cause["ended"] = RUNS
            if not cause["unwatched"]:
                cause["ms"] = round((cause["back"] - cause["since"]) / MS)

    def _stopped(self, s: Source, now: int) -> Dict[str, Any]:
        # `last_move` None: it moved while nobody watched, `stood_ms` is the least
        row = {"source": s.name, "last_move": s.moved if s.exact else None, "stood_ms": round((now - s.moved) / MS)}
        cause = {"source": s.name, "ident": s.ident, "since": s.moved, "unwatched": not s.exact}
        if self.now is not None:
            self.now.causes.append(cause)
            return {"tag": "stall.cause_added", "no": self.now.no, **row}
        self._count += 1
        record = self._recorded_at is None or now - self._recorded_at >= self.every
        if record:
            self._recorded_at = now
        else:
            self._unrecorded += 1
        self.now = Incident(self._count, now, [cause], record)
        return {"tag": "stall.begin", "no": self._count, "recorded": record, "unrecorded": self._unrecorded, **row}

    def _ended(self, now: int) -> List[Dict[str, Any]]:
        assert self.now is not None
        in_it = [s for s in self.sources if s.state in (RUNS, STANDS)]
        if any(s.state == STANDS or now - s.since < CALM_NS for s in in_it):
            return []
        state = {s.name: s.state for s in self.sources}      # `ms` None: how long is not known
        causes = [{"source": c["source"], "ident": c["ident"], "ended": c.get("ended", state[c["source"]]), "ms": c.get("ms")}
                  for c in self.now.causes]
        recovered = any(c["ended"] == RUNS for c in causes)
        clear = all(c["ended"] == RUNS for c in causes)
        row = {"tag": "stall.end", "no": self.now.no,
               "outcome": "unresolved" if not (recovered and in_it) else "recovered" if clear else "partly_unresolved",
               "ms": round((now - self.now.begin) / MS), "causes": causes[:CAUSES], "causes_more": len(causes[CAUSES:]),
               "not_counted": {n: v for n, v in state.items() if v in (OFF, UNKNOWN)}}
        self.now = None
        return [row]
