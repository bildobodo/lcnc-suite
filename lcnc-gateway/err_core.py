"""The message reader's logic (F-FLOOD, plans v1–v5, Codex R528–R532) — pure,
so every rule is testable without HAL, NML or sockets. err_reader.py is the
process around it.

The one rule everything here serves: **draining NML never waits on anybody**
(MT528-01). A step polls NML a bounded number of times, appends frames to
bounded per-stream buffers and hands bytes to non-blocking sockets; when a
buffer is full the frame is DROPPED and the loss recorded — never waited for.

Streams. The admitted gateway has ONE stream (the contract's stream);
observers (the TWP native drivers, MT528-05) get their own copies with their
own bounds and losses — they never slow the gateway's stream or the drain.

Per stream, in order:
- `S` STREAM_START first. On a RECONNECT the cut c = the highest seq assigned
  so far; nothing ≤ c is ever delivered on this stream (R530 MT528-02). The
  epoch's FIRST connection gets c = 0 and everything buffered since the
  reader started (bounded like any stream; an overflow a named loss) — a
  deliberate deviation from v4's wording, decided on milestone 1: startup
  messages reach the message center instead of an unknown loss at every
  regular start.
- payload `P` and the in-band control frames `B` (barrier answer) and `C`
  (cut) in seq order: an answer travels BEHIND every payload it covers.
- between frames (never inside one), the priority slot: a new loss state
  `X`, then the newest ping `G` (overwritten every 100 ms, offered without a
  delivery promise — MT528-03 A).

Loss: a payload that does not fit is dropped, its seq still assigned; the
stream's loss is the ENCLOSING interval [first, last] with the count; its
`version` grows with each new loss event, monotonic over the whole epoch
(R529). A NEW event is a drop after a payload got through OR after the loss
state was published in a barrier answer or a cut: the gateway acts once per
version (v3 §2), so a drop behind a proof that named version n must never
hide under n. A poll that raised may have consumed a message (the binding
reads the NML entry before it builds the text — emcmodule.cc Error_poll), so
it takes a seq of its own and is recorded as lost."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Deque, List, Optional, Tuple

from err_proto import Loss, encode

#: one step's bounds (v2 §1)
POLL_BATCH = 64            # K: NML polls per step
REQUESTS_PER_STEP = 8      # C: control requests per step
FLUSH_BYTES = 64 * 1024    # B: bytes handed to one socket per step
PING_EVERY = 0.1           # the ping slot is refreshed this often (s)
#: the gateway stream's payload bounds (v2 §1)
MAX_ENTRIES = 20_000
MAX_BYTES = 8 * 1024 * 1024
#: in-band control frames (barrier / cut answers) beyond the payload bounds
CONTROL_RESERVE = 256
#: barrier requests waiting for their empty poll
BARRIERS_MAX = 64
#: an observer's bounds (MT528-05: it never slows the drain)
OBSERVER_ENTRIES = 4_000
OBSERVER_BYTES = 1024 * 1024


@dataclass
class Stream:
    """One receiver's ordered stream: its buffer, its loss, its pending bytes."""
    max_entries: int
    max_bytes: int
    ring: Deque[Tuple[bool, bytes]] = field(default_factory=deque)   # (is_payload, frame)
    payload_entries: int = 0
    payload_bytes: int = 0
    control_entries: int = 0
    loss_first: Optional[int] = None
    loss_last: Optional[int] = None
    loss_count: int = 0
    loss_version: int = 0
    loss_unsent: bool = False
    next_drop_is_new_event: bool = True
    ping: Optional[bytes] = None
    start: Optional[bytes] = None        # STREAM_START: always the stream's first frame
    out: bytearray = field(default_factory=bytearray)
    out_off: int = 0
    delivered: int = 0
    control_dropped: int = 0

    def loss(self) -> Optional[Loss]:
        if self.loss_first is None or self.loss_last is None:
            return None
        return Loss(self.loss_version, self.loss_first, self.loss_last, self.loss_count)

    def offer(self, seq: int, frame: bytes, next_version: Callable[[], int]) -> bool:
        """A payload frame: buffered, or dropped and recorded. True: buffered."""
        if self.payload_entries + 1 > self.max_entries or self.payload_bytes + len(frame) > self.max_bytes:
            self.lose(seq, next_version)
            return False
        self.ring.append((True, frame))
        self.payload_entries += 1
        self.payload_bytes += len(frame)
        self.next_drop_is_new_event = True
        return True

    def lose(self, seq: int, next_version: Callable[[], int]) -> None:
        """`seq` will never be delivered on this stream: recorded in the loss."""
        if self.next_drop_is_new_event:
            self.loss_version = next_version()           # a NEW loss event
            self.next_drop_is_new_event = False
        self.loss_first = seq if self.loss_first is None else min(self.loss_first, seq)
        self.loss_last = seq if self.loss_last is None else max(self.loss_last, seq)
        self.loss_count += 1
        self.loss_unsent = True

    def proof(self, frame: bytes) -> bool:
        """A barrier answer or a cut: an in-band control frame that publishes
        the loss state — the next drop is a new loss event."""
        self.next_drop_is_new_event = True
        return self.control(frame)

    def control(self, frame: bytes) -> bool:
        """An in-band control frame (barrier / cut answer). Its own reserve;
        past it the frame is not sent — the requester's deadline then
        reports "not proven" (never a false answer)."""
        if self.control_entries >= CONTROL_RESERVE:
            self.control_dropped += 1
            return False
        self.ring.append((False, frame))
        self.control_entries += 1
        return True

    def _next_frame(self, epoch: int) -> Optional[bytes]:
        """At a frame boundary: STREAM_START before anything else, then the
        priority slot (loss, then ping), then the ordered ring."""
        if self.start is not None:
            f, self.start = self.start, None
            self.delivered += 1
            return f
        if self.loss_unsent:
            self.loss_unsent = False
            loss = self.loss()
            return encode("X", {"e": epoch, "L": loss.wire() if loss else None})
        if self.ping is not None:
            p, self.ping = self.ping, None
            return p
        if self.ring:
            is_payload, frame = self.ring.popleft()
            if is_payload:
                self.payload_entries -= 1
                self.payload_bytes -= len(frame)
            else:
                self.control_entries -= 1
            self.delivered += 1
            return frame
        return None

    def pending_bytes(self, epoch: int, limit: int) -> bytes:
        """The bytes to hand to the socket now (at most `limit`, a copy — no
        view pins the buffer); whole new frames are taken only when the
        previous ones are fully written."""
        if self.out_off >= len(self.out):
            self.out.clear()
            self.out_off = 0
            while len(self.out) < limit:
                f = self._next_frame(epoch)
                if f is None:
                    break
                self.out += f
        return bytes(self.out[self.out_off:self.out_off + limit])

    def sent(self, n: int) -> None:
        """`n` bytes were accepted by the socket (a partial write continues
        at the right offset on the next step)."""
        self.out_off += n


class ReaderCore:
    """The reader's state, driven by err_reader.py's loop (or a test)."""

    def __init__(self, instance: Tuple[int, int], epoch: int, *, clock: Callable[[], float],
                 max_entries: int = MAX_ENTRIES, max_bytes: int = MAX_BYTES,
                 poll_batch: int = POLL_BATCH) -> None:
        self.instance = instance
        self.epoch = epoch
        self.clock = clock
        self.max_entries, self.max_bytes = max_entries, max_bytes
        self.poll_batch = poll_batch
        self.seq = 0
        self.polls_ok = 0
        self.poll_errors = 0
        self.log_dropped = 0
        self.c_dropped = 0                       # C output bytes past the sink's budget (the writer's count)
        self.gw: Optional[Stream] = None
        # the epoch's FIRST connection receives everything since the reader
        # started, from seq 1 (coordinator's decision on milestone 1, a
        # deliberate deviation from v4's STREAM_START wording: startup
        # messages reach the message center; the stream stays complete, the
        # same ring caps, an overflow a named loss). Reconnects: the literal cut.
        self.first: Optional[Stream] = Stream(max_entries, max_bytes)
        self.observers: List[Stream] = []
        self._version = 0
        self._barriers: List[Tuple[int, bool]] = []      # (request id, armed by a poll begun after it)
        self._last_ping = float("-inf")
        self.discarded_no_client = 0
        self.barriers_dropped = 0
        self.last_ok: Optional[float] = None     # reader-monotonic time of the last successful poll
        self.last_empty: Optional[float] = None  # the begin of the last poll that came back EMPTY
        self.max_gap = 0.0                       # the largest gap between successful polls (s)

    def _next_version(self) -> int:
        self._version += 1
        return self._version

    # -- streams --

    def connect(self) -> Stream:
        """A newly admitted gateway: its stream's first frame is STREAM_START
        naming the cut — nothing ≤ cut is ever delivered on it. The epoch's
        first connection takes the stream buffered since the start (c = 0)."""
        if self.first is not None:
            s, self.first = self.first, None
            s.start = encode("S", {"i": list(self.instance), "e": self.epoch, "c": 0, "L": None, "d": 0})
        else:
            s = Stream(self.max_entries, self.max_bytes)
            s.start = encode("S", {"i": list(self.instance), "e": self.epoch, "c": self.seq,
                                   "L": None, "d": self.discarded_no_client})
        self.discarded_no_client = 0
        self._barriers.clear()
        self.gw = s
        return s

    def disconnect(self) -> None:
        self.gw = None
        self._barriers.clear()

    def add_observer(self) -> Stream:
        s = Stream(OBSERVER_ENTRIES, OBSERVER_BYTES)
        s.start = encode("S", {"i": list(self.instance), "e": self.epoch, "c": self.seq, "L": None, "d": 0})
        self.observers.append(s)
        return s

    def drop_observer(self, s: Stream) -> None:
        if s in self.observers:
            self.observers.remove(s)

    # -- the drain --

    def drain(self, poll: Callable[[], Optional[Tuple[int, str]]]) -> bool:
        """At most `poll_batch` NML polls. True: a poll came back EMPTY. A
        poll error ends the step (no empty proof)."""
        self._barriers = [(rid, True) for rid, _armed in self._barriers]   # this poll begins after them
        empty = False
        for _ in range(self.poll_batch):
            began = self.clock()
            try:
                m = poll()
            except Exception:  # noqa: BLE001 - counted, the step ends without a proof
                # the entry may have been consumed: its own seq, recorded as lost
                self.poll_errors += 1
                self.seq += 1
                target = self.gw or self.first
                if target is not None:
                    target.lose(self.seq, self._next_version)
                else:
                    self.discarded_no_client += 1
                for o in self.observers:
                    o.lose(self.seq, self._next_version_observer(o))
                return False
            self.polls_ok += 1
            t = began                    # a good poll counts from its BEGIN (conservative for freshness)
            if self.last_ok is not None and t - self.last_ok > self.max_gap:
                self.max_gap = t - self.last_ok
            self.last_ok = t
            if not m:
                self.last_empty = began  # an empty poll begun now: everything issued before is assigned
                empty = True
                break
            kind, text = m
            self.seq += 1
            frame = encode("P", {"s": self.seq, "k": int(kind), "t": str(text)})
            target = self.gw or self.first
            if target is not None:
                target.offer(self.seq, frame, self._next_version)
            else:
                self.discarded_no_client += 1
            for o in self.observers:
                o.offer(self.seq, frame, self._next_version_observer(o))
        if empty and self.gw is not None:
            armed = [rid for rid, a in self._barriers if a]
            self._barriers = [(rid, a) for rid, a in self._barriers if not a]
            for rid in armed:
                loss = self.gw.loss()
                self.gw.proof(encode("B", {"r": rid, "e": self.epoch, "i": list(self.instance), "k": self.seq,
                                           "L": loss.wire() if loss else None}))
        return empty

    @staticmethod
    def _next_version_observer(o: Stream) -> Callable[[], int]:
        return lambda: o.loss_version + 1

    # -- requests from the admitted gateway --

    def request(self, msg: dict) -> None:
        if self.gw is None or not isinstance(msg, dict):
            return
        t, rid = msg.get("type"), msg.get("id")
        if not isinstance(rid, int) or isinstance(rid, bool):
            return
        if t == "barrier":
            # answered from a poll BEGUN after this request that comes back empty
            if len(self._barriers) >= BARRIERS_MAX:
                self.barriers_dropped += 1                 # never answered: the requester's deadline
                return
            self._barriers.append((rid, False))
        elif t == "cut":
            loss = self.gw.loss()
            self.gw.proof(encode("C", {"r": rid, "e": self.epoch, "b": self.seq,
                                       "v": loss.version if loss else 0,
                                       "L": loss.wire() if loss else None}))

    # -- liveness --

    def tick(self, now: float) -> None:
        """Refresh the ping slot every PING_EVERY: the reader's own monotonic
        time, the time of its last SUCCESSFUL poll and the successful-poll
        counter (never mere loop iterations — MT528-03 A)."""
        if now - self._last_ping < PING_EVERY:
            return
        self._last_ping = now
        for s in ([self.gw] if self.gw is not None else []) + self.observers:
            loss = s.loss()
            s.ping = encode("G", {"e": self.epoch, "m": now, "p": self.last_ok, "ok": self.polls_ok,
                                  "er": self.poll_errors, "h": self.seq, "L": loss.wire() if loss else None,
                                  "ld": self.log_dropped, "cd": self.c_dropped, "mg": round(self.max_gap, 4),
                                  "z": self.last_empty})
