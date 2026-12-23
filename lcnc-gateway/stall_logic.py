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
OUTCOMES = {0: "returned", 1: "not_sent", 2: "raised"}

MS = 1_000_000
SLOW_NS = 40 * MS            # a write worth a line of its own
SILENT_NS = 300 * MS         # no beat (trigger 2)
FRESH_NS = 150 * MS          # a living sender's stand is 50 ms old at most; an older one says nothing about now
TASK_NS = 500 * MS           # milltask without a context switch (trigger 1)
CALM_NS = 1000 * MS          # a source runs again once it ran this long
OWN_GAP_NS = 150 * MS        # the observer itself slept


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
    ends: Optional[int]              # produced; None = the writer's part is not cleared up
    ends_done: int                   # taken from the ring (sent or lost in the pipe)
    beat_clear: bool
    write_clear: bool
    foreign: Tuple[int, int]


class Notes:
    """What the gateway noted. A stand carries the producers' last note beside
    the ring, so a lost record is known at the next stand; an older record read
    later never sets the state back."""

    def __init__(self) -> None:
        self.beat: Optional[Beat] = None
        self.begin: Optional[Write] = None
        self.end: Optional[End] = None
        self.stand: Optional[Stand] = None
        self._parts: List[Rec] = []
        self._seen_ends = 0                 # end records since the last stand
        self._slow: List[Dict[str, Any]] = []
        self._named = 0                     # the last end named from a stand

    # -- the records -------------------------------------------------------

    def take(self, r: Rec) -> List[Dict[str, Any]]:
        if r.type == BEAT:
            self._beat(Beat(r.seq, r.t, bool(r.code), (r.w[0], r.w[1])))
        elif r.type == BEGIN:
            self._begin(Write(r.w[2], kind_name(r.w[0], r.w[1]), r.t))
        elif r.type == END:
            self._seen_ends += 1
            end = End(r.w[2], OUTCOMES.get(r.code, str(r.code)), r.t, r.w[0])
            if end.dur > SLOW_NS and end.call > self._named:
                self._slow.append(self._slow_row(end))
            self._end(end)
        elif r.type == STAND:
            return self._stand_part(r)
        return []

    def _beat(self, b: Beat) -> None:
        if self.beat is None or b.seq > self.beat.seq:
            self.beat = b

    def _begin(self, b: Write) -> None:
        if self.begin is None or b.call > self.begin.call:
            self.begin = b

    def _end(self, e: End) -> None:
        if self.end is None or e.call > self.end.call:
            self.end = e

    def _slow_row(self, e: End) -> Dict[str, Any]:
        known = self.begin is not None and self.begin.call == e.call
        return {"op": self.begin.kind if known and self.begin else None, "call": e.call,
                "ms": round(e.dur / MS, 1), "outcome": e.outcome, "t_end": e.t}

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
                  lost=(w[1][2] + w[1][3], w[3][2] + w[3][3]), ends=w[6][0] if write_clear else None,
                  ends_done=w[6][1], beat_clear=beat_clear, write_clear=write_clear, foreign=(w[7][0], w[7][1]))
        if beat_clear and w[1][0]:
            self._beat(Beat(w[1][0], w[2][1], bool(w[2][0]), (w[2][2], w[2][3])))
        lost_end = None
        if write_clear and w[4][2]:
            refused = self.stand is not None and s.lost[1] != self.stand.lost[1]
            if w[5][0] and (s.ends == s.ends_done or refused) and (self.end is None or w[5][0] > self.end.call):
                # it left the ring and never came, or the ring refused records:
                # maybe only the stand names it — once, should its record still come
                lost_end = End(w[5][0], OUTCOMES.get(w[5][1], str(w[5][1])), w[5][2], w[5][3])
            self._begin(Write(w[4][2], kind_name(w[4][0], w[4][1]), w[4][3]))
            if w[5][0]:
                self._end(End(w[5][0], OUTCOMES.get(w[5][1], str(w[5][1])), w[5][2], w[5][3]))
        return self._close_section(s, lost_end)

    # -- the slow writes ---------------------------------------------------

    def _close_section(self, s: Stand, lost_end: Optional[End]) -> List[Dict[str, Any]]:
        """Between two stands: every slow write a line, and whether "every" holds."""
        old, self.stand = self.stand, s
        seen, self._seen_ends = self._seen_ends, 0
        slow, self._slow = self._slow, []
        if old is None:
            missed: Optional[int] = None       # what a predecessor saw is unknown
        else:
            # records the ring refused are in no `ends_done`; the produced count
            # has them — unread on either side, nobody knows how many ends they were
            total: Optional[int] = s.ends_done - old.ends_done
            if s.lost[1] != old.lost[1]:
                total = None if s.ends is None or old.ends is None else max(total or 0, s.ends - old.ends)
            missed = None if total is None else max(0, total - seen)
        if lost_end is not None and lost_end.dur > SLOW_NS and old is not None:
            slow.append(self._slow_row(lost_end))
            self._named = lost_end.call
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
        is_open = self.begin is not None and (self.end is None or self.begin.call > self.end.call)
        view: Dict[str, Any] = {"open": is_open if known else None,
                                "stand_age_ms": None if age is None else round(age / MS)}
        if self.begin is not None:
            view["last"] = {"op": self.begin.kind, "call": self.begin.call, "began_ms_ago": round((now - self.begin.t) / MS)}
            if is_open:
                view["last"]["ended"] = False
            elif self.end is not None:
                view["last"].update(ended=True, outcome=self.end.outcome, ms=round(self.end.dur / MS, 1))
        return view


# ── the sources and the incident ───────────────────────────────────────────

RUNS, STANDS, OFF, UNKNOWN = "runs", "stands", "off", "unknown"


@dataclass
class Source:
    """One thing that must move. Coming back from off or unknown restarts its
    clock; a new identity closes the old series as incomplete."""

    name: str
    limit: int
    state: str = UNKNOWN
    ident: Any = None
    moved: int = 0                # its last movement
    since: int = 0                # in this state since
    changed: bool = False         # another identity took over at this tick

    def see(self, now: int, ident: Any, moved: Optional[int], wanted: bool = True) -> None:
        """`moved` = the time of its last movement; None = not readable."""
        self.changed = ident is not None and self.ident is not None and ident != self.ident
        if ident is not None:
            self.ident = ident
        if moved is None:
            return self._to(UNKNOWN, now)
        if not wanted:
            return self._to(OFF, now)
        if self.state in (OFF, UNKNOWN) or self.changed:
            self.moved = now
            self.state, self.since = RUNS, now
            return None
        self.moved = max(self.moved, moved)
        return self._to(STANDS if now - self.moved > self.limit else RUNS, now)

    def own_gap(self, now: int) -> None:
        """The observer slept: what it did not watch proves nothing."""
        self.moved = max(self.moved, now)
        if self.state == RUNS:
            self.since = now

    def _to(self, state: str, now: int) -> None:
        if state != self.state:
            self.state, self.since = state, now


@dataclass
class Incident:
    no: int
    begin: int
    causes: Dict[str, Dict[str, Any]] = field(default_factory=dict)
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
        out: List[Dict[str, Any]] = []
        for s in self.sources:
            cause = self.now.causes.get(s.name) if self.now else None
            if s.changed and cause is not None and "ended" not in cause:
                cause.update(ended="identity_changed", at=now)
            if s.state == STANDS and (cause is None or "ended" in cause):
                out.append(self._stopped(s, now))
            elif cause is not None and "ended" not in cause and s.state == RUNS:
                cause.setdefault("back", s.since)
            elif cause is not None and s.state == STANDS:
                cause.pop("back", None)
        if self.now is not None:
            out += self._ended(now)
        return out

    def _stopped(self, s: Source, now: int) -> Dict[str, Any]:
        row = {"source": s.name, "last_move": s.moved, "stood_ms": round((now - s.moved) / MS)}
        if self.now is not None:
            self.now.causes[s.name] = {"since": s.moved, "seen": now}
            return {"tag": "stall.cause_added", "no": self.now.no, **row}
        self._count += 1
        record = self._recorded_at is None or now - self._recorded_at >= self.every
        if record:
            self._recorded_at = now
        else:
            self._unrecorded += 1
        self.now = Incident(self._count, now, {s.name: {"since": s.moved, "seen": now}}, record)
        return {"tag": "stall.begin", "no": self._count, "recorded": record, "unrecorded": self._unrecorded, **row}

    def _ended(self, now: int) -> List[Dict[str, Any]]:
        assert self.now is not None
        in_it = [s for s in self.sources if s.state in (RUNS, STANDS)]
        if any(s.state == STANDS or now - s.since < CALM_NS for s in in_it):
            return []
        causes = {}
        for name, c in self.now.causes.items():
            src = next(s for s in self.sources if s.name == name)
            if "ended" in c:
                causes[name] = {"ended": c["ended"], "ms": None}
            elif src.state == RUNS:
                causes[name] = {"ended": "runs", "ms": round((c.get("back", src.since) - c["since"]) / MS)}
            else:
                causes[name] = {"ended": src.state, "ms": None}
        recovered = any(c["ended"] == "runs" for c in causes.values())
        clear = all(c["ended"] == "runs" for c in causes.values())
        row = {"tag": "stall.end", "no": self.now.no,
               "outcome": "recovered" if clear else "partly_unresolved" if recovered and in_it else "unresolved",
               "ms": round((now - self.now.begin) / MS), "causes": causes,
               "not_counted": {s.name: s.state for s in self.sources if s.state in (OFF, UNKNOWN)}}
        self.now = None
        return [row]
