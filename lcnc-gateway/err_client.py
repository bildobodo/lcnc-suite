"""The gateway's side of the message reader (F-FLOOD, plans v1–v5, Codex
R528–R532). No `linuxcnc`, no gateway import: the gateway owns ONE
`ErrSource` and runs ONE `ErrLink` task for it.

The gateway never reads LinuxCNC's error channel itself (Q-F1: no
fallback): err_reader.py is its only reader, and this module turns that
reader's stream into the three things the gateway needs —

1. **the messages**, in seq order, for the status cycle's consumers
   (calibration book, Collector, error booking, message center);
2. **drain proofs**: a barrier sent after a status cycle, answered behind
   message k, resolves EMPTY only once the consumers PROCESSED every
   delivered message ≤ k, inside a released boundary, with no loss since
   (v2 §2, v4 §1, v5 §1);
3. **the write admission** (Q528-1): ordinary NML writes only while the
   reader is `ready` — admitted, its epoch known, the hand-over done, no
   loss pending, and a ping whose SOURCE time (the reader's last successful
   poll, CLOCK_MONOTONIC on the same host) is within T_live 300 ms, with
   the successful-poll count rising (v3 §3).

States: `starting` (no stream yet) → `recovering` (a stream, its boundary or
hand-over not passed) → `ready`; `degraded` = a stall (recoverable through a
fresh CUT hand-over, v4 §4) or a dead stream (closed, a protocol error, an
epoch change: until LinuxCNC restarts — no reconnect, no restart).

Loss (v3 §2, v4 §1): a new loss version, an unknown loss at the stream start
or a dead stream acts AT ONCE through `on_loss` (the gateway books ALL,
names it in the message center and fails every operation in flight); a new
boundary b is then released only as a COMPLETE prefix — the reader's CUT(b)
processed, every delivered message ≤ b processed by every consumer, every
undelivered seq ≤ b inside a loss of version ≤ the CUT's.

Thread use: the event loop feeds frames and takes messages; the write
threads read the admission. One lock over the state."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from err_proto import Decoder, Loss, StreamError

SOCK_PATH = "/tmp/webui-errreader.sock"
T_LIVE = 0.3                 # the reader's progress must be this fresh (s, its source time)
QUEUE_MAX = 5_000            # delivered messages waiting for a cycle: past it the socket is not read
#: a loss EPISODE ends this long after its last release of b with no new
#: loss in between (one burst = one episode: the native E = 16 burst released
#: b three times within 80 ms) — or at once when the reader is gone
EPISODE_QUIET_S = 2.0
BARRIERS_KEPT = 64           # answered barrier records kept for their verdicts
#: a loss whose consequences failed is retried this often (s) — from the
#: event loop's own paths only (processed, frame): they set asyncio futures
OWED_RETRY_S = 0.5
#: the write refusal (v2 §3, ≤ 60 characters)
WRITES_PAUSED = "Message reader not running — writes paused"
#: the banner reason (v4 §3)
BANNER = "Message reader missing — writes locked"
#: a loss whose consequences are not complete (Codex R536 MT-I68): its own
#: refusal and banner — the reader runs, the gateway's booking failed
WRITES_OWED = "Message loss not booked — writes paused"
BANNER_OWED = "Message loss not booked — writes locked"
#: drain verdicts
NOT_PROVEN = "Messages not proven — message reader"
LOST = "Messages lost — not proven"
OWED = "Message loss not booked — not proven"
#: a consumer of the status cycle failed: its messages unsecured (MT-I67)
UNSECURED = "Messages not processed"
WAITING = "Messages still waiting"
NOT_ANSWERED = "Message reader did not answer"


@dataclass
class _Barrier:
    epoch: Optional[int]
    gen: int                   # the boundary generation it was sent in
    released: bool             # sent inside a released boundary
    k: Optional[int] = None    # the answer: every seq ≤ k is ahead of it


@dataclass
class Batch:
    """One status cycle's read: the messages for the consumers and what
    settles their proof after them."""
    messages: List[Tuple[int, str]]
    seqs: List[int] = field(default_factory=list)
    barrier: Optional[int] = None
    why: Optional[str] = None        # a read that proves nothing says why


class ErrSource:
    """The reader's stream as the gateway sees it. Pure (the clock injected)."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic,
                 on_loss: Callable[[str], None] = lambda why: None,
                 on_notice: Callable[[str], None] = lambda text: None,
                 emit: Callable[..., None] = lambda *a, **k: None) -> None:
        self._clock = clock
        self._on_loss = on_loss
        self._on_notice = on_notice
        # the open loss EPISODE (operator principle "fewer messages",
        # coordinator 2026-11-30): its notices, never its bookings
        self.episode: Optional[Dict[str, Any]] = None
        self._emit = emit
        self._lock = threading.RLock()
        self.dead: Optional[str] = None
        self.started = False
        self.instance: Optional[List[int]] = None
        self.epoch: Optional[int] = None
        self.last_seq = 0            # the highest seq delivered or closed by a cut
        self.floor = 0               # nothing ≤ floor may arrive any more (the start's c, a CUT's b)
        self.queue: Deque[Tuple[int, int, str]] = deque()
        self.taken: List[int] = []   # handed to the consumers, not yet processed
        self.loss: Optional[Loss] = None
        self.acted_version = 0
        self.gen = 0                 # the boundary generation: +1 at every loss act
        # a loss act whose consequences (on_loss) did not complete: no release,
        # no hand-over, no proof, no write until a retry completes them (MT-I68)
        self.owed: Optional[str] = None
        self._owed_at = 0.0
        self.released = False
        self.boundary = 0            # the released b
        self.cut_req: Optional[int] = None
        self.cut_got: Optional[Tuple[int, int]] = None      # (b, v) of the answered cut, not yet released
        self.handover_rid: Optional[int] = None
        self.handover_done = False
        self.stalled = False
        self.progress: Optional[Tuple[float, int]] = None   # (source time of the last good poll, its count)
        self.barriers: Dict[int, _Barrier] = {}
        self.out: List[Dict[str, Any]] = []
        self._next_id = 1
        self.protocol_errors = 0

    # ── the stream ───────────────────────────────────────────────────────────

    def frame(self, t: str, body: Dict[str, Any]) -> None:
        """One frame of the admitted stream, in arrival order. Anything that
        breaks the protocol ends the stream (dead): no proof, no write."""
        with self._lock:
            if self.dead is not None:
                return
            try:
                self._frame(t, body)
            except (StreamError, KeyError, TypeError, ValueError) as e:
                self.protocol_errors += 1
                self._die(f"protocol error: {e}")
            self._catch_up()

    def _frame(self, t: str, b: Dict[str, Any]) -> None:
        if not self.started and t != "S":
            raise StreamError(f"{t} before STREAM_START")
        if t == "S":
            if self.started:
                raise StreamError("a second STREAM_START")
            self.started = True
            self.instance, self.epoch = list(b["i"]), int(b["e"])
            c = int(b["c"])
            self.last_seq = self.floor = self.boundary = c
            self.released = True                  # nothing ≤ c will arrive (v4 §1)
            self._emit("errsrc.stream_start", epoch=self.epoch, cut=c, discarded=b.get("d"))
            if c > 0:
                self._act(f"Messages before the connection unknown (≤ {c})")
                self.released = True              # b = c needs no cut: nothing ≤ c follows
                self._close_episode()
            self._loss_seen(Loss.parse(b.get("L")))
            self._handover()
            return
        if t != "P" and int(b["e"]) != self.epoch:
            raise StreamError("another epoch on this stream")
        if t == "P":
            s = int(b["s"])
            if s <= self.floor or s <= self.last_seq:
                raise StreamError(f"payload {s} at or below {max(self.floor, self.last_seq)}")
            self._gap_covered(self.last_seq + 1, s - 1)
            self.queue.append((s, int(b["k"]), str(b["t"])))
            self.last_seq = s
        elif t == "G":
            self._loss_seen(Loss.parse(b.get("L")))
            self._ping(b.get("p"), int(b["ok"]))
        elif t == "X":
            self._loss_seen(Loss.parse(b.get("L")))
        elif t == "B":
            self._loss_seen(Loss.parse(b.get("L")))
            k = int(b["k"])
            if k < self.last_seq:
                raise StreamError(f"barrier answer k={k} below delivered {self.last_seq}")
            self._gap_covered(self.last_seq + 1, k)
            self.last_seq = k
            rec = self.barriers.get(int(b["r"]))
            if rec is not None and rec.k is None:
                rec.k = k
            self._handover()
        elif t == "C":
            self._loss_seen(Loss.parse(b.get("L")))
            cb, v = int(b["b"]), int(b["v"])
            if cb < self.last_seq:
                raise StreamError(f"cut b={cb} below delivered {self.last_seq}")
            self._gap_covered(self.last_seq + 1, cb)
            self.last_seq = self.floor = cb       # no frame ≤ b after it (v5 §1)
            if int(b["r"]) == self.cut_req:
                self.cut_got = (cb, v)
                self._try_release()
            else:
                self._emit("errsrc.cut_ignored", r=b.get("r"), outstanding=self.cut_req)
        else:
            raise StreamError(f"unexpected frame {t}")

    def _gap_covered(self, lo: int, hi: int) -> None:
        """Seqs lo..hi will never be delivered: they must lie in the loss
        the reader named (an enclosing interval, v3 §2)."""
        if lo > hi:
            return
        loss = self.loss
        if loss is None or lo < loss.first or hi > loss.last:
            raise StreamError(f"seqs {lo}–{hi} missing without a loss record")

    def _loss_seen(self, loss: Optional[Loss]) -> None:
        if loss is None:
            return
        if loss.version > self.acted_version:
            prev, self.loss = self.loss, loss
            self.acted_version = loss.version
            self._act(f"Messages lost ({loss.count} in {loss.first}–{loss.last})", prev=prev, counted=True)
            self._need_cut("loss")
        elif loss.version == self.acted_version and self.loss is not None:
            self.loss = Loss(loss.version, min(loss.first, self.loss.first), max(loss.last, self.loss.last),
                             max(loss.count, self.loss.count))

    def _act(self, why: str, *, prev: Optional[Loss] = None, counted: bool = False) -> None:
        """A loss's consequences AT ONCE (v4 §1 step 1): a new generation —
        every operation in flight fails, nothing heals backwards. ONE act per
        loss version (v3 §2): the booking (on_loss) is never coalesced; the
        operator's NOTICE is, per episode (_notice)."""
        self.gen += 1
        self._emit("errsrc.loss", level="warn", why=why, gen=self.gen)
        self._consequences(why)
        self._notice(why, prev, counted)

    def _consequences(self, why: str, *, retry: bool = False) -> None:
        """The loss's consequences through on_loss — the gateway's ONE
        callback, every step idempotent (ALL booked, every operation in
        flight failed). A failure leaves them OWED (Codex R536 MT-I68): no
        release, no hand-over, no proof, no write until a later run of them
        completes — a new act's or the retry's (_catch_up). One complete run
        covers every act owed before it: the steps fail what is in flight
        NOW, whatever the act."""
        try:
            self._on_loss(why)
        except Exception as e:  # noqa: BLE001 - owed: the state below refuses until a run completes
            # a failed retry keeps the act's own words — never a growing "retry: retry: …"
            self.owed, self._owed_at = (self.owed if (retry and self.owed is not None) else why), self._clock()
            self._emit("errsrc.on_loss_failed", level="error", why=why[:200], retry=retry, error=repr(e)[:200])
            return
        if self.owed is not None:
            self._emit("errsrc.loss_caught_up", owed=self.owed, by=why)
            self.owed = None

    def _catch_up(self) -> None:
        """The owed consequences retried (event loop only: on_loss sets
        asyncio futures), at most every OWED_RETRY_S; once complete, what
        waited for them — the release, the hand-over — goes on."""
        if self.owed is None or self._clock() - self._owed_at < OWED_RETRY_S:
            return
        self._consequences(self.owed, retry=True)
        if self.owed is None:
            self._try_release()
            self._handover()

    def _notice(self, why: str, prev: Optional[Loss], counted: bool) -> None:
        """The message center, per loss EPISODE (operator principle "fewer
        messages", coordinator 2026-11-30): the episode's first act is said at
        once — in the episode's OWN count and range; its later acts are only
        counted; its end says ONE summary when there was more than one act.
        The end: EPISODE_QUIET_S after its last release of b with no new loss
        (tick) — one burst is one episode, however often b is released inside
        it — or at once when the reader is gone. At most two entries."""
        if self.episode is None:
            self.episode = {"acts": 1, "unknown": not counted, "released_at": None, "shown": None,
                            "count0": prev.count if (counted and prev is not None) else 0,
                            "first": ((prev.last + 1) if prev is not None else self.loss.first)
                            if (counted and self.loss is not None) else None}
            ep = self.episode
            shown = self._episode_total(ep)
            if shown is not None:
                ep["shown"] = shown              # what the first entry said: the end compares (MT-I69)
                self._say(f"Messages lost ({shown[0]} in {shown[1]}–{shown[2]})")
            else:
                self._say(why)
            return
        ep = self.episode
        ep["released_at"] = None                  # a new loss: the episode goes on
        ep["acts"] += 1
        if counted and ep["first"] is None and self.loss is not None:
            ep["first"] = (prev.last + 1) if prev is not None else self.loss.first
            ep["count0"] = prev.count if prev is not None else 0
        if not counted:
            ep["unknown"] = True

    def _episode_total(self, ep: Dict[str, Any]) -> Optional[Tuple[int, int, int]]:
        """The episode's count and range now: (count, first, last), or None
        while it holds no counted loss."""
        if ep["first"] is None or self.loss is None:
            return None
        return (self.loss.count - ep["count0"], ep["first"], self.loss.last)

    def _close_episode(self, gone: Optional[str] = None) -> None:
        """The episode's end: ONE summary when it had more than one act OR
        its total is not what its first entry said — one loss version that
        grew after it was said ("1 in 2–2", then 8 in 2–9) ends with its
        final total (Codex R536 MT-I69); nothing booked for it."""
        ep, self.episode = self.episode, None
        if ep is None:
            return
        total = self._episode_total(ep)
        if ep["acts"] < 2 and total == ep["shown"]:
            return
        parts = []
        if total is not None:
            parts.append(f"Messages lost ({total[0]} in {total[1]}–{total[2]}) in all")
        else:
            parts.append(f"Messages lost in {ep['acts']} events")
        if ep["unknown"]:
            parts.append("and an unknown number")
        if gone:
            parts.append(f"the reader is gone ({gone})")
        self._say(" — ".join(parts))

    def _say(self, text: str) -> None:
        try:
            self._on_notice(text)
        except Exception as e:  # noqa: BLE001 - a notice never changes the state
            self._emit("errsrc.on_notice_failed", level="error", error=repr(e)[:200])

    def _need_cut(self, why: str) -> None:
        self.released = False
        self.cut_got = None
        self.cut_req = self._id()
        self.out.append({"type": "cut", "id": self.cut_req})
        self._emit("errsrc.cut_requested", why=why, id=self.cut_req)

    def _ping(self, p: Optional[float], ok: int) -> None:
        if p is None:
            return                                # no successful poll yet: no progress
        prev = self.progress
        if prev is not None and ok <= prev[1]:
            return                                # no new successful poll: no progress
        if prev is not None and p - prev[0] > T_LIVE and not self.stalled:
            self._stall(f"reader gap {p - prev[0]:.3f} s")
        self.progress = (float(p), ok)
        if self.stalled and self.cut_req is None and self._clock() - float(p) <= T_LIVE:
            self._need_cut("stall over")          # fresh progress: the hand-over begins (v4 §4)

    def _stall(self, why: str) -> None:
        self.stalled = True
        self.released = False
        self.cut_req = None                       # a cut asked before the stall hands nothing over
        self.cut_got = None
        self._emit("errsrc.stall", level="warn", why=why)

    def _try_release(self) -> None:
        """v5 §1: the CUT processed, every delivered message ≤ b processed by
        all consumers, every undelivered seq ≤ b in a loss of version ≤ v."""
        if self.cut_got is None or self.released:
            return
        if self.owed is not None:
            return                                # the loss's consequences first (MT-I68): _catch_up releases
        b, v = self.cut_got
        if v < self.acted_version:
            self._emit("errsrc.cut_stale", b=b, v=v, known=self.acted_version)
            self._need_cut("stale cut")           # a late CUT of an older loss never releases
            return
        if (self.queue and self.queue[0][0] <= b) or any(s <= b for s in self.taken):
            return                                # still with the consumers
        self.released, self.boundary, self.cut_got, self.cut_req = True, b, None, None
        if self.stalled:
            self.stalled = False
        self._emit("errsrc.released", b=b, v=v, gen=self.gen)
        if self.episode is not None:              # the boundary complete: the episode may end (tick, quiet)
            self.episode["released_at"] = self._clock()
        self._handover()

    def _handover(self) -> None:
        """The epoch's first barrier EMPTY (v4 §3): asked once a boundary is
        released, decided once its messages are processed."""
        if self.handover_done or not self.released or self.dead is not None or self.owed is not None:
            return
        if self.handover_rid is None:
            self.handover_rid = self._barrier()
            return
        rec = self.barriers.get(self.handover_rid)
        if rec is None or rec.k is None:
            return
        why = self._verdict(self.handover_rid)
        if why is None:
            self.handover_done = True
            self._emit("errsrc.ready", epoch=self.epoch, k=rec.k)
        elif why != WAITING:
            self.handover_rid = None              # ask again inside the next released boundary
            self._handover()

    def stream_ended(self, why: str) -> None:
        """The admitted stream closed or broke: a dead reader (v4 §4) —
        degraded until LinuxCNC restarts; what it held is unknown loss."""
        with self._lock:
            if self.dead is None and self.started:
                self._die(why)

    def _die(self, why: str) -> None:
        self.dead = why
        self.released = False
        self._emit("errsrc.dead", level="error", why=why)
        self._act(f"Message reader gone — {why}")
        self._close_episode(gone=why)             # the reader gone (or another epoch): the episode's end

    # ── requests ─────────────────────────────────────────────────────────────

    def _id(self) -> int:
        i = self._next_id
        self._next_id += 1
        return i

    def _barrier(self) -> int:
        rid = self._id()
        # a barrier sent while a loss's consequences are owed proves nothing, ever
        self.barriers[rid] = _Barrier(self.epoch, self.gen, self.released and self.owed is None)
        while len(self.barriers) > BARRIERS_KEPT:
            self.barriers.pop(next(iter(self.barriers)))
        self.out.append({"type": "barrier", "id": rid})
        return rid

    def barrier(self) -> Optional[int]:
        """A drain's barrier, sent after its status cycle's poll (v2 §2)."""
        with self._lock:
            if self.dead is not None or not self.started:
                return None
            return self._barrier()

    def answered(self, rid: int) -> bool:
        with self._lock:
            rec = self.barriers.get(rid)
            return self.dead is not None or (rec is not None and rec.k is not None)

    def take_out(self) -> List[Dict[str, Any]]:
        with self._lock:
            out, self.out = self.out, []
            return out

    # ── the consumers ────────────────────────────────────────────────────────

    def take(self, limit: int) -> Tuple[List[int], List[Tuple[int, str]]]:
        """Up to `limit` messages in seq order for this cycle's consumers."""
        with self._lock:
            seqs: List[int] = []
            msgs: List[Tuple[int, str]] = []
            while self.queue and len(msgs) < limit:
                s, k, t = self.queue.popleft()
                seqs.append(s)
                msgs.append((k, t))
            self.taken.extend(seqs)
            return seqs, msgs

    def processed(self) -> None:
        """Every consumer is through with the messages taken so far: the
        processed watermark moves (v2 §2.5)."""
        with self._lock:
            self.taken.clear()
            self._catch_up()
            self._try_release()
            self._handover()

    def abandon(self, why: str) -> None:
        """The consumers failed between `take` and `processed`: what they
        held is named unsecured — a loss act and a new boundary, never a
        proof (v4 §1: processed, or explicitly treated as unsecured)."""
        with self._lock:
            if not self.taken:
                self._catch_up()
                return
            self.taken.clear()
            if self.dead is None:
                self._act(f"{UNSECURED} — {why}")
                self._need_cut("abandoned")

    def verdict(self, rid: Optional[int]) -> Optional[str]:
        """After `processed`: None = the barrier proves every message ≤ k
        processed, inside a released boundary, no loss since it was sent."""
        with self._lock:
            return self._verdict(rid)

    def _verdict(self, rid: Optional[int]) -> Optional[str]:
        if self.dead is not None:
            return f"{NOT_PROVEN} gone"
        if self.owed is not None:
            return OWED
        rec = self.barriers.get(rid) if rid is not None else None
        if rec is None:
            return f"{NOT_PROVEN} not asked"
        if rec.k is None:
            return NOT_ANSWERED
        if rec.epoch != self.epoch or rec.gen != self.gen or not rec.released or not self.released:
            return LOST
        if self.stalled:
            return f"{NOT_PROVEN} stalled"
        if (self.queue and self.queue[0][0] <= rec.k) or any(s <= rec.k for s in self.taken):
            return WAITING
        return None

    # ── the admission ────────────────────────────────────────────────────────

    def tick(self, now: Optional[float] = None) -> None:
        """A stall is also seen while no ping arrives at all."""
        with self._lock:
            now = self._clock() if now is None else now
            if (self.dead is None and self.started and not self.stalled and self.progress is not None
                    and now - self.progress[0] > T_LIVE):
                self._stall(f"no progress for {now - self.progress[0]:.3f} s")
            ep = self.episode
            if ep is not None and ep.get("released_at") is not None and now - ep["released_at"] >= EPISODE_QUIET_S:
                # quiet since its last release (no new loss): the episode's end —
                # a stall since is no loss and holds no words back (a loss after
                # it is an episode of its own)
                self._close_episode()

    def state(self, now: Optional[float] = None) -> str:
        with self._lock:
            self.tick(now)
            if self.dead is not None or self.owed is not None:
                return "degraded"                 # dead, or a loss's consequences not booked (MT-I68)
            if not self.started:
                return "starting"
            if self.stalled or self.progress is None:
                return "degraded" if self.stalled else "recovering"
            if not self.released or not self.handover_done:
                return "recovering"
            return "ready"

    def admission(self, now: Optional[float] = None) -> Optional[str]:
        """None: an ordinary NML write may start now (checked at the write's
        entry AND at its start in the write thread, v3 §3)."""
        with self._lock:
            now = self._clock() if now is None else now
            if self.state(now) != "ready":
                return WRITES_OWED if (self.owed is not None and self.dead is None) else WRITES_PAUSED
            assert self.progress is not None
            if now - self.progress[0] > T_LIVE:
                return WRITES_PAUSED
            return None

    def banner(self, now: Optional[float] = None) -> Optional[str]:
        """The safety-chain banner's reason (banner only, v4 §3)."""
        with self._lock:
            if self.state(now) == "ready":
                return None
            return BANNER_OWED if (self.owed is not None and self.dead is None) else BANNER

    def wire(self, now: Optional[float] = None) -> Dict[str, Any]:
        with self._lock:
            return {"state": self.state(now), "dead": self.dead, "owed": self.owed, "epoch": self.epoch,
                    "seq": self.last_seq,
                    "boundary": self.boundary, "loss": self.loss.wire() if self.loss else None,
                    "queued": len(self.queue)}


class ErrLink:
    """The ONE connection to the reader: connect and say hello until
    admitted, then read frames into the source until the stream ends —
    never a second connection in this process (a dead stream is dead until
    LinuxCNC restarts, v4 §4)."""

    def __init__(self, src: ErrSource, *, hello: Callable[[], Dict[str, Any]], path: str = SOCK_PATH,
                 emit: Callable[..., None] = lambda *a, **k: None, retry_s: float = 0.5,
                 reply_s: float = 2.0) -> None:
        self.src, self._hello, self.path, self._emit = src, hello, path, emit
        self._retry, self._reply = retry_s, reply_s
        self._wake = asyncio.Event()
        self._room = asyncio.Event()
        self._room.set()
        self._answers = asyncio.Event()
        self.admitted = False

    def wake(self) -> None:
        """Requests are waiting (a barrier); room in the queue."""
        self._wake.set()
        if len(self.src.queue) < QUEUE_MAX:
            self._room.set()

    async def wait_answer(self, rid: int, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        self.wake()
        while not self.src.answered(rid):
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            self._answers.clear()
            if self.src.answered(rid):
                break
            try:
                await asyncio.wait_for(self._answers.wait(), left)
            except asyncio.TimeoutError:
                return self.src.answered(rid)
        return True

    async def run(self) -> None:
        while not self.admitted:
            hello = self._hello()
            if hello.get("instance") is None:
                await asyncio.sleep(self._retry)
                continue
            try:
                reader, writer = await asyncio.open_unix_connection(self.path, limit=1 << 20)
            except OSError:
                await asyncio.sleep(self._retry)
                continue
            try:
                writer.write((json.dumps(hello) + "\n").encode())
                await writer.drain()
                line = await asyncio.wait_for(reader.readline(), self._reply)
                verdict = json.loads(line.decode("utf-8", errors="replace")) if line else None
            except (OSError, asyncio.TimeoutError, ValueError) as e:
                verdict = {"type": "error", "reason": repr(e)[:120]}
            if not isinstance(verdict, dict) or verdict.get("type") != "welcome":
                self._emit("errsrc.not_admitted", level="warn",
                           verdict=verdict if isinstance(verdict, dict) else None)
                writer.close()
                await asyncio.sleep(self._retry)
                continue
            self.admitted = True
            self._emit("errsrc.admitted")
            await self._stream(reader, writer)

    async def _stream(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        dec = Decoder()
        sender = asyncio.ensure_future(self._send(writer))
        why = "stream closed"
        try:
            while True:
                if len(self.src.queue) >= QUEUE_MAX:
                    self._room.clear()
                    await self._room.wait()       # backpressure: the reader's ring takes it (and its loss)
                data = await reader.read(65536)
                if not data:
                    break
                for t, body in dec.feed(data):
                    self.src.frame(t, body)
                self._answers.set()
                if self.src.out:
                    self._wake.set()
                if self.src.dead is not None:
                    why = self.src.dead
                    break
        except StreamError as e:
            why = f"stream error: {e}"
        except (OSError, asyncio.IncompleteReadError) as e:
            why = f"stream failed: {e!r}"[:160]
        finally:
            sender.cancel()
            self.src.stream_ended(why)
            self._answers.set()
            writer.close()

    async def _send(self, writer: asyncio.StreamWriter) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            for req in self.src.take_out():
                writer.write((json.dumps(req) + "\n").encode())
            await writer.drain()


#: one status cycle takes at most this many messages; a drain this many
#: (the old poller's ERR_PACKET / ERR_PACKET × ERR_DRAIN_PACKETS)
TAKE_CYCLE = 50
TAKE_DRAIN = 1_000
DRAIN_WAIT_S = 0.5           # a drain's barrier answer is awaited this long (the old ERR_DRAIN_S)
NOT_ASKED = "Messages not proven — no drain asked"


class ReaderSource:
    """THE production message source of the gateway's Links: the reader's
    stream (ErrSource) and the one connection to it (ErrLink). The status
    cycle reads through it, settles a drain's proof after ALL consumers,
    and every NML write asks its admission."""

    def __init__(self, *, hello: Callable[[], Dict[str, Any]], on_loss: Callable[[str], None],
                 on_notice: Callable[[str], None] = lambda text: None,
                 emit: Callable[..., None] = lambda *a, **k: None, path: str = SOCK_PATH) -> None:
        self.src = ErrSource(on_loss=on_loss, on_notice=on_notice, emit=emit)
        self.link = ErrLink(self.src, hello=hello, path=path, emit=emit)

    async def read(self, drain: bool) -> Batch:
        rid: Optional[int] = None
        if drain:
            rid = self.src.barrier()           # after this cycle's status poll (v2 §2 step 3)
            if rid is not None:
                await self.link.wait_answer(rid, DRAIN_WAIT_S)
        seqs, msgs = self.src.take(TAKE_DRAIN if drain else TAKE_CYCLE)
        self.link.wake()                       # room in the queue again
        why = None if drain else NOT_ASKED
        if drain and rid is None:
            why = f"{NOT_PROVEN} not connected"
        return Batch(msgs, seqs, rid, why)

    def settle(self, batch: Batch) -> Optional[str]:
        """After every consumer took the batch: the watermark moves, and a
        drain's verdict is decided now — never before (v2 §2.5)."""
        self.src.processed()
        if batch.barrier is None:
            return batch.why
        return self.src.verdict(batch.barrier)

    def abandon(self, batch: Batch, why: str) -> None:
        self.src.abandon(why)

    def admission(self) -> Optional[str]:
        return self.src.admission()

    def banner(self) -> Optional[str]:
        st = self.src.state()
        if st not in ("starting", "degraded"):
            return None
        return self.src.banner()

    def wire(self) -> Dict[str, Any]:
        return self.src.wire()
