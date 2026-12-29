"""The way back after the writer process was lost (command_writer.py): no
command reaches LinuxCNC, nobody knows what the last one did, and the HAL
chain is down (HalChain.lose). It is taken up again only when all of this
holds, in this order (plan v3 D) — a point that fails begins it anew, a second
loss too:

1. the old order's thread is through with its bookings, its child reaped;
2. a new child at the same LinuxCNC has sent an E-Stop of its own, number E.
   The command buffer is a queue: what the old one still had in it, task has
   read before E;
3. ONE status image echoes exactly E, in E-Stop, done, the interpreter idle,
   no line waiting. An echo beyond E: somebody else sent — a new E;
4. the safety latch is READ as tripped, in a reading begun a second or more
   after the loss: the machine is off by HAL alone, whatever LinuxCNC did;
5. then the new connection, and what the lost starts still held.

What holds the machine then is an E-Stop like every other: acknowledge, Reset,
Power. Until then the banner says so. Never read latch, or a command buffer
that is no queue: it stays locked until the gateway starts anew.

Used as `gw_regain.name`, never `from gw_regain import` (gateway_source.py)."""
import asyncio
import contextlib
import threading
import time
import linuxcnc
from typing import Any, Callable, ContextManager, Iterator, NamedTuple, Optional, Tuple
import lcnc_trace as _trace
import stallnote as _stallnote
from command_writer import CommandWriter
from gateway_util import controller_rest_refusal
from hal_chain import HalChain
from serials import serial_passed
import gw_state
import gw_link
import gw_instance
import gw_start
import gw_lane
import gw_turn

#: how long after a loss the latch's reading must have begun: HAL's half
#: second, and any frame on its way
LATCH_SETTLE_S = 1.0
#: between two attempts, and how long one looks for LinuxCNC's answer to its E-Stop
AGAIN_S = 1.0
ANSWER_S = 2.0
#: E-Stops of one attempt that somebody else's command may pass by
TRIES = 3
#: not back for so long: the banner names the other way. It is looked for on and on
LONG_S = 30.0
#: what the banner says while there is a way back, and where there is none
LOST = "No commands reach LinuxCNC — reconnecting"
LOST_FOR_GOOD = "No commands reach LinuxCNC — restart LinuxCNC"


class _RegainTells(NamedTuple):
    """What the way back asks and tells above it."""
    chain: Callable[[], HalChain]
    latch: Callable[[], Tuple[Any, Optional[float]]]      # the newest reading: tripped?, and when it began
    spawn: Callable[[Any], Any]                           # a task of the gateway's own
    run: Callable[[Callable[[], Any]], Any]               # … awaited: in the thread connections are made in
    done: Callable[[], None]                              # a new connection is there, the machine in its E-Stop


_regain_told: Optional[_RegainTells] = None
_regain_loop: Optional[asyncio.AbstractEventLoop] = None
_regain_task: Optional["asyncio.Task[None]"] = None
#: when the last loss was noted, and the first since the chain was well (a
#: writer of the way back may be lost over its own E-Stop, again and again);
#: how many there were; and why there is no way back
_lost_at = 0.0
_lost_since = 0.0
_losses = 0
_for_good: Optional[str] = None
_loss_lock = threading.Lock()


def _regain_tells(tells: _RegainTells) -> None:
    global _regain_told
    _regain_told = tells


def _regain_runs_on(loop: asyncio.AbstractEventLoop) -> None:
    """The gateway's loop: a loss is noted in any thread, told on this one."""
    global _regain_loop
    _regain_loop = loop
    if _losses:
        loop.call_soon(_tell_the_loss)


def chain_well() -> Callable[[], ContextManager[bool]]:
    """From now on: what a connection is published under. Held, no loss is
    noted; it says whether none was since."""
    seen = _losses

    @contextlib.contextmanager
    def held() -> Iterator[bool]:
        with _loss_lock:
            yield _losses == seen
    return held


def writer_lost(why: str) -> None:
    """Any thread, under the writer's own lock, before anybody can see it:
    notes, and sends nothing."""
    global _lost_at, _lost_since, _losses
    with _loss_lock:                    # one step: `_regained` counts under it
        now, first = time.monotonic(), True
        if _regain_told is not None:
            first = _regain_told.chain().lost is None
            _regain_told.chain().lose(why)
        _lost_at, _losses = now, _losses + 1
        _lost_since = now if first else _lost_since
    if _regain_loop is not None:
        try:
            _regain_loop.call_soon_threadsafe(_tell_the_loss)
        except RuntimeError:            # the loop is closed: the gateway has ended
            pass


def _tell_the_loss() -> None:
    """On the loop: the frame that lowers the chain, now and not with the next
    beat; the record; and the way back begins."""
    global _regain_task
    assert _regain_told is not None
    chain = _regain_told.chain()
    sent = gw_state._hal_send(chain.now())
    _trace.emit("lcnc.writer_lost", level="error", why=chain.lost, losses=_losses, delivered=sent)
    if _regain_task is None or _regain_task.done():
        _regain_task = asyncio.get_running_loop().create_task(_regain())
        _regain_told.spawn(_regain_task)


def regain_banner() -> Optional[str]:
    if _regain_told is None or _regain_told.chain().lost is None:
        return None
    return LOST if _for_good is None else LOST_FOR_GOOD


async def _regain() -> None:
    """Until the way is back or the instance has ended. What stands in it may
    pass (a file not read once, an attempt that failed): it is looked for on
    and on, by this one task — no further loss comes without a new writer."""
    assert _regain_told is not None
    while _regain_told.chain().lost is not None and not gw_link._instance_ended:
        tripped, why = False, None
        try:
            tripped = _tripped()
            if tripped:
                why = await _one_attempt()
        except Exception as e:  # noqa: BLE001 - said, and tried again
            why = f"the attempt failed: {type(e).__name__}: {e}"
            _trace.emit("lcnc.writer_attempt_failed", level="error", why=why)
        if why is None and time.monotonic() - _lost_since > LONG_S:
            why = "LinuxCNC proves no rest" if tripped else "the safety latch is not read as tripped"
        _no_way_is(why if _regain_told.chain().lost is not None else None)
        await asyncio.sleep(AGAIN_S if tripped else 0.1)


async def _one_attempt() -> Optional[str]:
    """Why there is no way back. The chain says whether this one was it."""
    assert _regain_told is not None
    run = _regain_told.run
    # no command is between its write and its bookings; a stop waits for no file
    # and no connect of this (Codex R900 MT-I427): it is told that nothing goes out
    async with gw_turn._errand_turn():
        why: Optional[str] = await gw_state._beside_in(run, _no_way)
        if why is None and await gw_state._beside_in(run, _regained):
            _regain_told.done()
        return why


def _no_way_is(why: Optional[str]) -> None:
    global _for_good
    if why is not None and why != _for_good:
        _trace.emit("lcnc.writer_no_way_back", level="error", why=why)
    _for_good = why


def _tripped() -> bool:
    """Has the latch been read as tripped, long enough behind the last loss?"""
    assert _regain_told is not None
    tripped, begun = _regain_told.latch()
    return tripped is True and begun is not None and begun >= _lost_at + LATCH_SETTLE_S


def _no_way() -> Optional[str]:
    """Why there is none: which LinuxCNC it is, or that the lost writer's
    command buffer was a queue, was not proven as it connected. A thread's: a
    connect on its way is waited for, what it finds is not in use."""
    with gw_instance._connect_lock:
        if gw_instance._bound_instance is None:
            return "which LinuxCNC runs is not known"
        return gw_instance._buffer_in_use[0] if gw_instance._buffer_in_use is not None else None


def _regained() -> bool:
    """Points 1 to 5, in the thread connections are made in. True: published,
    and the chain is an E-Stop's again."""
    assert _regain_told is not None
    seen, well = _losses, chain_well()
    with gw_instance._connect_lock:
        gw_instance._end_writer()
        if not gw_instance._try_connect_lcnc(well, proven=_at_rest):
            return False
    released = []
    with _loss_lock:
        back = _losses == seen           # a loss since then has its own way back, and proves nothing of this one
        if back:
            with gw_link._link_lock:     # as the poller's own release
                claims = gw_start._source_claims
                released = [c for c in claims if c.state == "unknown"]
                gw_start._keep_claims([c for c in claims if not any(c is g for g in released)])
            _regain_told.chain().regain()
    _trace.emit("lcnc.writer_regained", level="warn", back=back, released=[c.what for c in released])
    return back


def _at_rest(writer: CommandWriter, stat: Any) -> None:
    """Raises unless LinuxCNC stands in the E-Stop this writer sent."""
    why: Optional[str] = None
    if not _tripped():                  # the connect took its time
        raise RuntimeError("the safety latch is not read as tripped")
    for _ in range(TRIES):
        try:
            sent = writer.write("state", (linuxcnc.STATE_ESTOP,), last=lambda give: (give(), None)[1], over=lambda: None,
                                begin=lambda: _stallnote.begin(gw_lane._note_kind("state", (linuxcnc.STATE_ESTOP,))),
                                stop=True, owed=True)
        finally:
            _stallnote.end(_stallnote.RETURNED)
        if sent.after == sent.before:
            raise RuntimeError("its E-Stop was not sent")
        why = "no status"
        end = time.monotonic() + ANSWER_S
        while time.monotonic() < end:
            stat.poll()
            if serial_passed(stat.echo_serial_number, sent.after):
                why = "another command came behind its E-Stop"
                break
            why = controller_rest_refusal(gw_lane._rest_fields(stat), sent.after, gw_lane._CONTROLLER_CONSTS)
            if why is None and stat.task_state != linuxcnc.STATE_ESTOP:
                why = "LinuxCNC is not in E-Stop"
            if why is None:
                if not _tripped():
                    raise RuntimeError("the safety latch is not read as tripped")
                return
            time.sleep(0.01)
        else:
            raise RuntimeError(f"no rest behind its E-Stop: {why}")
    raise RuntimeError(str(why))
