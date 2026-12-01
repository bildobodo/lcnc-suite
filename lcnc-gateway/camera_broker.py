"""The camera slot, its viewers and their responses (P3 / M5; CAM plan v1–v3,
Codex R546–R550).

The broker owns ONE camera slot: at most one live reader thread
(camera_source.Reader) at any time — counted until the thread really ends,
across epoch ends, the HTTP→cv2 hand-over and a new source. A stop only
SIGNALS the reader; a watcher on the loop looks at `is_alive()` every 0.1 s
and shows the slot `stuck` once the predecessor outlives STOP_BOUND_S. A new
start while it lives starts nothing (plan v2 §1.2, v3 §1).

One producer task publishes the reader's NEWEST frame on its own monotonic
deadline: at most `CAMERA_FPS` per second (a cap), only a new `(gen, seq)`,
no catch-up burst after a delay, no loop wake-up per source frame (plan v1
§2.3). Every viewer awaits a newer `(gen, seq)` and streams the same bytes
(newest-wins: a slow viewer drops frames, never the producer).

A viewer is a BOOKING: `subscribe` returns a `Subscription` token (or a
refusal, nothing booked) and only that token is released, once (v3 §2). The
booking and the return happen in one synchronous step after the last await.
The client's `viewer` label only names the booking for the status (none_yet
/ active / gone) — never its key; a second live booking under one label is
refused.

The epoch (settings split package 3, Codex R343/R344): the camera switched
off ends every stream of the epoch at once, frames or not, and a
subscription that read the switch before it is refused; a late release of
an old epoch never counts against a newer one. Ending an epoch clears the
reader's AND the broker's frame: a new viewer never receives a frame of an
ended source (MT546-04).

No camera I/O runs here, on the loop or on the default executor: every
blocking call lives in the reader thread.
"""
from __future__ import annotations

import asyncio
import json
import time
import weakref
from typing import Any, Awaitable, Callable, NamedTuple, Optional

from starlette.responses import Response

import camera_source
from camera_source import NEEDS_OPENCV, STREAMING, Reader, SourceConfig

STOP_BOUND_S = 2.0       # a reader that outlives its stop by this is `stuck`
WATCH_S = 0.1            # the watcher's look at a stopping reader
RESTART_S = 5.0          # a reader that ended on its own: the next start
VIEWER_STALL_S = 5.0     # D-CAM-2: a transport send blocked this long ends the response
REAP_S = 0.5             # the bound on reaping a response's helper tasks
STUCK = "stuck"
IDLE = "idle"
UNCONFIGURED = "unconfigured"
OFF = "off"
NEEDS_CV2_MSG = "Camera needs OpenCV"
NO_CAMERA_MSG = "No camera configured"
PART_HEAD = b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"
MEDIA_TYPE = "multipart/x-mixed-replace; boundary=frame"


class Subscription(NamedTuple):
    """One booking: its epoch and its number — unique per booking."""
    epoch: int
    n: int


class Refusal(NamedTuple):
    """subscribe refused: nothing was booked."""
    status: int
    error: str


class _Booking:
    __slots__ = ("label", "t_booked", "t_sent")

    def __init__(self, label: Optional[str], now: float) -> None:
        self.label = label
        self.t_booked = now
        self.t_sent: Optional[float] = None


class CameraBroker:
    _GRACE_S = 2.0

    def __init__(
        self,
        config: Callable[[], SourceConfig],
        register_bg_task: Callable[[asyncio.Task], asyncio.Task],
        *,
        start_reader: Callable[..., Reader] = camera_source.start_reader,
        trace: Optional[Callable[..., None]] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._config = config
        self._register = register_bg_task
        self._start_reader = start_reader
        self._trace = trace or (lambda *a, **k: None)
        self._clock = clock
        self._lock = asyncio.Lock()           # admission: subscribe / end_epoch / aclose / grace stop
        self._cond = asyncio.Condition()
        self._bookings: dict[int, _Booking] = {}
        self._labels: dict[str, int] = {}
        self._n = 0
        self.epoch = 0
        self._epoch_ended: dict[int, asyncio.Event] = {}
        self._gen = 0
        self._reader: Optional[Reader] = None
        self._stuck = False
        self._final: Optional[str] = None      # a final reader state, latched until teardown / epoch end
        self._ended_at: Optional[float] = None  # a reader that ended on its own
        self._latest: Optional[tuple[int, int, bytes]] = None
        self._producer: Optional[asyncio.Task] = None
        self._watcher: Optional[asyncio.Task] = None
        self._watched: Optional[Reader] = None
        self._stop_handle: Optional[asyncio.TimerHandle] = None
        self._cfg: Optional[SourceConfig] = None
        # a test seam: runs right after a booking, before subscribe returns
        self._on_booked: Optional[Callable[[], None]] = None

    # ── what the routes ask ──────────────────────────────────────────────
    @property
    def _subscribers(self) -> int:
        return len(self._bookings)

    def unavailable(self) -> Optional[str]:
        """Why no stream can be served at all, else None — read only."""
        cfg = self._config()
        if not cfg.source.strip():
            return NO_CAMERA_MSG
        if camera_source.reader_kind_for(cfg.source) != "http" and cfg.cv2 is None:
            return NEEDS_CV2_MSG
        return None

    def epoch_ended(self, epoch: int) -> asyncio.Event:
        ev = self._epoch_ended.get(epoch)
        if ev is None:
            ev = self._epoch_ended[epoch] = asyncio.Event()
            if epoch != self.epoch:
                ev.set()
        return ev

    # ── bookings ─────────────────────────────────────────────────────────
    async def subscribe(self, epoch: Optional[int] = None, label: Optional[str] = None):
        """A `Subscription` — or a `Refusal` / None, with nothing booked:
        None when `epoch` (read before the caller checked its switch) has
        ended meanwhile; a Refusal when no camera can serve or `label` is
        booked already. The booking and the return happen without an await
        between them; anything raised there rolls the booking back."""
        async with self._lock:
            if epoch is not None and epoch != self.epoch:
                return None
            why = self.unavailable()
            if why is not None:
                return Refusal(503, why)
            if label is not None and label in self._labels:
                return Refusal(409, "Viewer already open")
            # ── booked from here on, no await until the return ──
            if self._stop_handle is not None:     # a viewer within the grace
                self._stop_handle.cancel()
                self._stop_handle = None
            self._n += 1
            n = self._n
            self._bookings[n] = _Booking(label, self._clock())
            if label is not None:
                self._labels[label] = n
            try:
                self._want_reader()
                self._ensure_producer()
                if self._on_booked is not None:
                    self._on_booked()
            except BaseException:
                self._unbook(n)
                raise
            return Subscription(self.epoch, n)

    def release(self, token: Any) -> None:
        """Release exactly this booking, once; anything else is a no-op —
        an old epoch's booking was counted out by end_epoch already."""
        if not isinstance(token, Subscription) or token.epoch != self.epoch:
            return
        if token.n not in self._bookings:
            return
        self._unbook(token.n)
        if not self._bookings and self._stop_handle is None and (self._producer is not None or self._reader is not None):
            loop = asyncio.get_event_loop()
            self._stop_handle = loop.call_later(
                self._GRACE_S, lambda: self._register(asyncio.ensure_future(self._grace_stop())))

    def _unbook(self, n: int) -> None:
        b = self._bookings.pop(n, None)
        if b is not None and b.label is not None and self._labels.get(b.label) == n:
            del self._labels[b.label]

    def mark_sent(self, token: Subscription) -> None:
        """A frame's send to this booking completed (its own token only)."""
        if token.epoch == self.epoch:
            b = self._bookings.get(token.n)
            if b is not None:
                b.t_sent = self._clock()

    def viewer_status(self, label: Optional[str]) -> dict[str, Any]:
        n = self._labels.get(label) if label else None
        b = self._bookings.get(n) if n is not None else None
        if b is None:
            return {"state": "gone", "send_age_s": None}
        if b.t_sent is None:
            return {"state": "none_yet", "send_age_s": None}
        return {"state": "active", "send_age_s": round(self._clock() - b.t_sent, 3)}

    # ── frames ───────────────────────────────────────────────────────────
    def _live(self, token: Subscription) -> bool:
        return token.epoch == self.epoch and token.n in self._bookings

    async def next_frame(self, token: Subscription,
                         last: Optional[tuple[int, int]]) -> Optional[tuple[tuple[int, int], bytes]]:
        """The newest frame newer than `last` — None once the booking or
        its epoch ended."""
        async with self._cond:
            await self._cond.wait_for(lambda: not self._live(token) or (
                self._latest is not None and self._latest[:2] != last))
            if not self._live(token) or self._latest is None:
                return None
            gen, seq, jpeg = self._latest
            return (gen, seq), jpeg

    async def frames(self, token: Subscription):
        """The frames of one booking, as an iterator (tests)."""
        last = None
        while True:
            got = await self.next_frame(token, last)
            if got is None:
                return
            last, jpeg = got
            yield jpeg

    # ── the slot ─────────────────────────────────────────────────────────
    def _alive(self) -> bool:
        r = self._reader
        return r is not None and r.thread.is_alive()

    def _want_reader(self) -> None:
        """Start a reader unless one lives (sync, never blocks): a
        predecessor still alive blocks every new start."""
        if self._final is not None:
            return
        r = self._reader
        if r is not None:
            if r.thread.is_alive():
                return                      # running, or stopping (the watcher starts the next)
            self._reader = None
            self._stuck = False
        if self._ended_at is not None and self._clock() - self._ended_at < RESTART_S:
            return                          # ended on its own: the producer restarts it
        self._ended_at = None
        self._gen += 1
        self._latest = None
        self._cfg = self._config()
        self._reader = self._start_reader(self._gen, self._cfg, trace=self._trace)

    def _stop_reader(self) -> None:
        """Signal the reader to stop; never wait for it. Its watcher frees
        the slot once the thread really ended."""
        r = self._reader
        if r is None:
            return
        if not r.stopping:
            r.stop()
        if self._watched is not r:
            self._watched = r
            self._watcher = self._register(asyncio.ensure_future(self._watch(r)))

    async def _watch(self, r: Reader) -> None:
        since = self._clock()
        while r.thread.is_alive():
            if (not self._stuck and self._reader is r and self._clock() - since > STOP_BOUND_S):
                self._stuck = True
                self._trace("camera.reader_stuck", level="warn", gen=r.gen,
                            kind=r.snap.kind, source=camera_source.sanitize_source(r.cfg.source))
            await asyncio.sleep(WATCH_S)
        if self._reader is r:
            self._reader = None
            if self._stuck:
                self._stuck = False
                self._trace("camera.reader_ended", gen=r.gen)
            if self._bookings:
                self._want_reader()
                self._ensure_producer()

    def _ensure_producer(self) -> None:
        if self._producer is None or self._producer.done():
            self._producer = self._register(asyncio.ensure_future(self._produce()))

    def _fps(self) -> float:
        cfg = self._cfg or self._config()
        try:
            f = float(cfg.fps_cap)
        except (TypeError, ValueError):
            f = 15.0
        return f if f > 0 else 15.0

    async def _produce(self) -> None:
        period = 1.0 / self._fps()
        next_t = self._clock()
        while True:
            if self._tick():
                async with self._cond:
                    self._cond.notify_all()
            now = self._clock()
            next_t += period
            if next_t < now:              # late: no catch-up burst
                next_t = now + period
            await asyncio.sleep(max(0.0, next_t - now))

    def _tick(self) -> bool:
        """One publication instant: the newest frame of the CURRENT gen, if
        new (True: published); a reconnect hides the last one."""
        r = self._reader
        if r is None:
            if self._bookings and self._final is None and not self._stuck:
                self._want_reader()
            return False
        if not r.thread.is_alive() and not r.stopping and r.gen == self._gen:
            # ended on its own: a final state latches, anything else restarts later
            snap = r.snap
            self._reader = None
            if snap.state == NEEDS_OPENCV:
                self._final = NEEDS_OPENCV
            else:
                self._ended_at = self._clock()
            self._hide()
            return False
        snap = r.snap
        if snap.gen != self._gen:
            return False
        if snap.state != STREAMING or snap.jpeg is None:
            self._hide()
            return False
        if self._latest is not None and self._latest[:2] == (snap.gen, snap.seq):
            return False
        self._latest = (snap.gen, snap.seq, snap.jpeg)
        return True

    def _hide(self) -> None:
        self._latest = None

    # ── transitions ──────────────────────────────────────────────────────
    async def _grace_stop(self) -> None:
        async with self._lock:
            self._stop_handle = None
            if self._bookings:                 # re-subscribed during the grace
                return
            self._teardown()

    def _teardown(self) -> None:
        """Stop the producer and signal the reader — nothing waits for it."""
        if self._producer is not None:
            self._producer.cancel()
            self._producer = None
        self._stop_reader()
        self._gen += 1                         # whatever the old reader still reports is old
        self._latest = None
        self._final = None
        self._ended_at = None

    async def end_epoch(self) -> int:
        """End every stream of this epoch now — frames or not; the reader is
        signalled, never awaited. Returns the number of viewers it ended."""
        async with self._lock:
            n = len(self._bookings)
            if self._stop_handle is not None:
                self._stop_handle.cancel()
                self._stop_handle = None
            old = self.epoch
            self.epoch += 1
            self.epoch_ended(old).set()
            self._bookings.clear()
            self._labels.clear()
            self._teardown()
            async with self._cond:
                self._cond.notify_all()
            return n

    async def aclose(self) -> None:
        """Lifespan shutdown: no viewer, no producer, the reader signalled.
        A reader that does not end is a daemon: the exit never waits."""
        async with self._lock:
            if self._stop_handle is not None:
                self._stop_handle.cancel()
                self._stop_handle = None
            self._bookings.clear()
            self._labels.clear()
            self._teardown()
            if self._watcher is not None:
                self._watcher.cancel()
            async with self._cond:
                self._cond.notify_all()

    # ── the status (side-effect free) ────────────────────────────────────
    def state(self) -> str:
        cfg = self._config()
        if not cfg.source.strip():
            return UNCONFIGURED
        if camera_source.reader_kind_for(cfg.source) != "http" and cfg.cv2 is None:
            return NEEDS_OPENCV
        if self._stuck:
            return STUCK
        if self._final is not None:
            return self._final
        r = self._reader
        if r is None:
            return IDLE if not self._bookings else camera_source.CONNECTING
        snap = r.snap
        if snap.gen != self._gen or r.stopping:
            return camera_source.CONNECTING if self._bookings else IDLE
        if snap.state == NEEDS_OPENCV:
            return NEEDS_OPENCV
        if snap.state == camera_source.STOPPED:
            return camera_source.RECONNECTING
        return snap.state

    def status(self, label: Optional[str] = None) -> dict[str, Any]:
        cfg = self._config()
        st = self.state()
        r = self._reader
        snap = r.snap if r is not None else None
        age = None
        if st == STREAMING and snap is not None and snap.t_frame is not None:
            age = round(max(0.0, self._clock() - snap.t_frame), 3)
        out: dict[str, Any] = {
            "configured": bool(cfg.source.strip()),
            "state": st,
            "viewers": len(self._bookings),
            "frame_age_s": age,
            "reader": snap.kind if snap is not None and snap.gen == self._gen else None,
            "fps_cap": self._fps(),
        }
        if label is not None:
            out["viewer"] = self.viewer_status(label)
        return out


async def _reap(tasks: "set[asyncio.Future[Any]]") -> None:
    """Cancel `tasks` and wait for their end, at most REAP_S. A cancel of the
    caller during this wait does not cut the reap short: it is raised once
    the wait is over (Codex R553 MT-I77 — a repeated cancel in the cleanup)."""
    pending = {t for t in tasks if not t.done()}
    for t in pending:
        t.cancel()
    loop = asyncio.get_running_loop()
    end = loop.time() + REAP_S
    cancelled = False
    while pending:
        left = end - loop.time()
        if left <= 0:
            break
        try:
            _done, pending = await asyncio.wait(pending, timeout=left)
        except asyncio.CancelledError:
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError()


# ── The response that owns its booking (MT546-03) ────────────────────────
class CameraStream(Response):
    """`/camera/stream` as an ASGI response that books its viewer INSIDE its
    own call and releases exactly that booking in its `finally`. Every wait
    — the booking's admission aside, the header send, the frame wait, each
    body send — also ends on the client's disconnect and the epoch's end;
    a body send blocked VIEWER_STALL_S (transport back-pressure, D-CAM-2)
    ends the response without a closing chunk.

    Every task it starts — a send included — is ITS task (Codex R553
    MT-I77): cancelled and reaped within REAP_S when the response ends for
    any reason, an outer cancel too and a cancel repeated during that
    cleanup; no send it started writes after it ended. `_created` holds
    them weakly, by reference, for the guards."""

    media_type = MEDIA_TYPE

    def __init__(self, broker: CameraBroker, epoch: int, label: Optional[str] = None, *,
                 off_error: str = "Camera off", trace: Optional[Callable[..., None]] = None) -> None:
        self.broker = broker
        self.off_error = off_error
        self.epoch = epoch
        self.label = label
        self.status_code = 200
        self.background = None
        self.raw_headers = [(b"content-type", MEDIA_TYPE.encode()), (b"cache-control", b"no-store")]
        self._trace = trace or (lambda *a, **k: None)
        self._created: "weakref.WeakSet[asyncio.Future[Any]]" = weakref.WeakSet()

    def _spawn(self, coro: Any, owned: "set[asyncio.Future[Any]]") -> "asyncio.Future[Any]":
        t = asyncio.ensure_future(coro)
        self._created.add(t)
        owned.add(t)
        return t

    async def __call__(self, scope: Any, receive: Callable[[], Awaitable[Any]],
                       send: Callable[[Any], Awaitable[None]]) -> None:
        token: Optional[Subscription] = None
        owned: set[asyncio.Future[Any]] = set()
        try:
            # the hand-over: booked and returned with no await between (v3 §2)
            got = await self.broker.subscribe(self.epoch, self.label)
            token = got if isinstance(got, Subscription) else None
            if token is None:
                await self._refuse(send, got)
                return
            disc = self._spawn(self._listen(receive), owned)
            ended = self._spawn(self.broker.epoch_ended(token.epoch).wait(), owned)
            stops = (disc, ended)
            if not await self._send(send, {"type": "http.response.start", "status": 200,
                                           "headers": self.raw_headers}, stops, token, owned):
                return
            last: Optional[tuple[int, int]] = None
            while True:
                waiter = self._spawn(self.broker.next_frame(token, last), owned)
                await asyncio.wait({waiter, *stops}, return_when=asyncio.FIRST_COMPLETED)
                if not waiter.done():
                    break                                    # disconnect or epoch end
                owned.discard(waiter)
                got_frame = waiter.result()
                if got_frame is None:
                    break                                    # the booking's epoch ended
                last, jpeg = got_frame
                if not await self._send(send, {"type": "http.response.body",
                                               "body": PART_HEAD + jpeg + b"\r\n", "more_body": True},
                                        stops, token, owned):
                    return
                self.broker.mark_sent(token)
            if not disc.done():
                await self._send(send, {"type": "http.response.body", "body": b"", "more_body": False},
                                 (disc,), token, owned)
        finally:
            if token is not None:
                self.broker.release(token)               # first, synchronously: exactly once
            await _reap(owned)

    async def _listen(self, receive: Callable[[], Awaitable[Any]]) -> None:
        while True:
            message = await receive()
            if message.get("type") == "http.disconnect":
                return

    async def _send(self, send: Callable[[Any], Awaitable[None]], message: Any,
                    stops: tuple, token: Subscription, owned: "set[asyncio.Future[Any]]") -> bool:
        """One send, raced against the stops and the stall bound. True when
        it completed; False when the response must end now. The send task
        is reaped here whatever ends the wait — a cancel from outside too."""
        t = self._spawn(send(message), owned)
        try:
            done, _ = await asyncio.wait({t, *stops}, timeout=VIEWER_STALL_S,
                                         return_when=asyncio.FIRST_COMPLETED)
            if t in done:
                t.result()
                return True
            if not done:
                self._trace("camera.viewer_stalled", level="warn", viewer=self.label, epoch=token.epoch,
                            stall_s=VIEWER_STALL_S)
            return False
        finally:
            if t.done():
                owned.discard(t)
            else:
                await _reap({t})
                if t.done():
                    owned.discard(t)

    async def _refuse(self, send: Callable[[Any], Awaitable[None]], got: Any) -> None:
        if got is None:
            status, error = 403, self.off_error
        else:
            status, error = got.status, got.error
        body = json.dumps({"error": error}).encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body, "more_body": False})
