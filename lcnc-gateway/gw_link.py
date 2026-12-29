"""The connection to LinuxCNC: which Link there is, whose turn the command
channel has, and what a write reads while it decides.

A Link is a channel set prepared and checked AS A WHOLE (four status
channels, command, message source, the instance it reached) and published in
ONE step; a failed connect publishes nothing. "Connected" means: a Link is
published. A write belongs to the Link it was prepared on.

`_link_lock` guards only the REFERENCE: a compare or a swap, never a poll, an
NML call or an await. Lock order: `_cmd_lock` (asyncio, a whole command) →
`_link_lock` (threading, a moment). Who keeps something of a Link registers
what forgets it (`_link_tells`): this file knows nothing of what stands above
it. How a connect is tried, and what an instance's end means for the process,
stands in gw_instance (`_try_connect_lcnc`, `_on_instance_ended`).

Used as `gw_link.name`, never `from gw_link import` (gateway_source.py)."""
from typing import Concatenate, ParamSpec
from lcnc_iface import COMMAND_METHODS
import asyncio
from concurrent.futures import ThreadPoolExecutor
import contextlib
import contextvars
import threading
import linuxcnc
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any, Callable, ContextManager, Dict, Iterator, Optional, Tuple, TypeVar
import lcnc_trace as _trace
from command_lock import CommandLock
from command_writer import CommandWriter
from write_gate import Gate


class NotConnected(Exception):
    """No connection to LinuxCNC now. Each entry path answers it in its own
    way (the WS command reply, the HTTP 503, a background task's trace) —
    never as a client disconnect (the reader treats RuntimeError as one)."""

    def __init__(self, what: str = "LinuxCNC not connected") -> None:
        super().__init__(what)


@dataclass(frozen=True, eq=False)
class Link:
    """One published connection: its channels and the instance it reached
    (None when it could not be identified). Identity is the Link object.

    FOUR status channels (Codex R695 MT-I145): `status` is shared — the
    poller's thread and the event loop poll it, and a poll replaces every
    field at once; `write_status` belongs to the thread that writes to the
    machine (_write_status), whose last admission reads many fields one by
    one: from the shared one it could take the world position of one poll and
    the joints of the next, and admit what each poll refuses. Each
    `linuxcnc.stat()` has its own channel and its own copy of the status
    (emcmodule.cc Stat_init / poll). `watch_status` is the poller thread's
    alone, polled only while run from line's spindle is open: its record ends
    by fields that stood in ONE image (Codex R760 MT-I230). `file_status`
    belongs to the thread that writes a file under the command lock (the tool
    table), which a stop does not wait for: it writes meanwhile, by
    `write_status` (3b-3). `stat` is the right one for the thread that asks — read it there, never hand it to another thread."""
    status: linuxcnc.stat
    write_status: linuxcnc.stat
    watch_status: linuxcnc.stat
    file_status: linuxcnc.stat
    #: the way to LinuxCNC's command channel: a process of its own
    cmd: CommandWriter
    #: the MESSAGE SOURCE (F-FLOOD): production's err_client.ReaderSource —
    #: never an NML error channel; the gateway reads none (Q-F1, no fallback)
    err: Any
    pid: Optional[int]
    seq: int
    #: held by the one thread `write_status` belongs to now
    write_status_lock: threading.Lock = dataclass_field(default_factory=threading.Lock)
    #: … and by the one `file_status` belongs to
    file_status_lock: threading.Lock = dataclass_field(default_factory=threading.Lock)

    @property
    def stat(self) -> linuxcnc.stat:
        mine = getattr(_writing, "mine", None)
        return mine[1] if mine is not None and mine[0] is self else self.status


#: a held window's reader snapshot not taken yet (None is a snapshot: none fresh)
_HAL_UNTAKEN = object()


class _WriteStatus:
    """`write_status` for ONE write: a field is what a poll of THIS write
    gave. The first read polls when nothing did yet; after a poll that failed
    — or when another thread holds the channel — every field is unread
    (AttributeError, what `getattr(…, None)` and safe_get take as unknown),
    never an earlier write's value.

    HELD (`hold` … `release`, 3b-2 B, Codex R748 MT-I206): from a write's
    admission to its booking the decision has ONE image — the first poll
    after `hold` takes it, every later poll() of the window reads that image
    (a failed one stays unread: poll() raises again), and the reader
    snapshot of the window is one too (`hal_snapshot`). The class, the
    target, the idle term and the booking judged two polls: a change seen by
    the second went out under the first's admission."""
    __slots__ = ("_channel", "_seen", "_held", "_hal", "inis")

    def __init__(self, channel: Optional[linuxcnc.stat]) -> None:
        self._channel = channel
        self._seen: Optional[bool] = None    # None: not polled yet
        self._held = False
        self._hal: Any = _HAL_UNTAKEN
        #: the INIs this write read (_ini_open), by (Link, path)
        self.inis: Dict[Tuple[Any, str], _WriteIni] = {}

    def hold(self) -> None:
        """The decision's window opens: the next read polls, and that image
        is the window's."""
        self._held = True
        self._seen = None
        self._hal = _HAL_UNTAKEN

    def release(self) -> None:
        """The window closes (after the booking, before the begin's own
        record and the NML call). The STAT image stays until an EXPLICIT
        poll(): a field read alone after the release still sees the image
        the decision and its booking judged; `began`'s file read polls
        anew (_open_file_at_the_write; Codex R749 Q749-1).
        The reader snapshot is taken anew at its next read."""
        self._held = False
        self._hal = _HAL_UNTAKEN

    @property
    def imaged(self) -> bool:
        """A held window whose image is taken (a poll tried, or the reader
        snapshot): from here to the release nothing may wait — the suite's
        tripwire reads it (link_fixture.AGED_WAITS, Codex R749)."""
        return self._held and (self._seen is not None or self._hal is not _HAL_UNTAKEN)

    def hal_snapshot(self, take: Callable[[], Any]) -> Any:
        """The reader snapshot of a held window (ONE, taken at its first
        read); outside a window `take()` as it is."""
        if not self._held:
            return take()
        if self._hal is _HAL_UNTAKEN:
            self._hal = take()
        return self._hal

    def poll(self) -> None:
        if self._held and self._seen is not None:
            # one decision, one image: the window's poll is taken
            if not self._seen:
                raise linuxcnc.error("status not read for this write")
            return
        self._seen = False
        if self._channel is None:
            raise linuxcnc.error("status channel in use by another write")
        self._channel.poll()
        self._seen = True

    def __getattr__(self, name: str) -> Any:
        if self._seen is None:
            try:
                self.poll()
            except Exception as e:  # noqa: BLE001 - unread is the answer, the reader decides
                _trace.emit_exc("lcnc.write_status_unread", e, field=name)
        if not self._seen:
            raise AttributeError(name)
        return getattr(self._channel, name)


#: `.mine` = (Link, _WriteStatus) in a thread inside _write_status. The
#: THREAD's, not a context variable: a callback handed to the event loop
#: copies the context, and the loop must never read the writer's channel.
_writing = threading.local()


@contextlib.contextmanager
def _write_status(conn: Optional[Link], files: bool = False) -> Iterator[None]:
    """In a thread that writes to the machine or its tool table, or proves
    what a write did, under `_cmd_lock`: `conn.stat` is that thread's own
    channel until the end. The lock holds one such thread at a time; a second
    one is a defect — traced, and its status stays unread (its admission
    refuses; the stops that ask no state still go out), never shared and never waited for.
    `files`: a thread that writes a file, beside which a stop writes — on the
    channel of its own (Link.file_status)."""
    if conn is None:     # no connection: nothing to read, the admission says so
        yield
        return
    channel, lock = ((conn.file_status, conn.file_status_lock) if files
                     else (conn.write_status, conn.write_status_lock))
    free = lock.acquire(blocking=False)
    if not free:
        _trace.emit("lcnc.write_status_in_use", level="error", seq=conn.seq, files=files)
    before = getattr(_writing, "mine", None)
    _writing.mine = (conn, _WriteStatus(channel if free else None))
    try:
        yield
    finally:
        _writing.mine = before
        if free:
            lock.release()


_T = TypeVar("_T")


#: the thread that talks to LinuxCNC's command channel — its own, not one of
#: the threads the files are read and written from: with those all waiting for
#: a disk, a stop had its turn and no thread (Codex R705). ONE: the command
#: lock lets one command at a time use the channel
_command_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="command")


async def _in_command_thread(fn: Callable[[], _T]) -> _T:
    """asyncio.to_thread, in the command thread: its context (a write's right)
    a copy of the caller's."""
    return await asyncio.get_running_loop().run_in_executor(_command_pool, contextvars.copy_context().run, fn)


async def _in_write_status(conn: Optional[Link], fn: Callable[..., _T], *args: Any,
                           on_cancel: Optional[Callable[[], None]] = None, files: bool = False) -> _T:
    """`fn(*args)` with the writer's status channel, to its END (_thread_to_end:
    the caller's `_cmd_lock` is never released under it) — in the command
    thread; `files`: work that writes a file, in one of the others, a stop let
    in meanwhile (CommandLock.aside)."""
    def run() -> _T:
        with _write_status(conn, files):
            return fn(*args)
    if files:
        async with _get_cmd_lock().aside():
            return await _thread_to_end(asyncio.ensure_future(asyncio.to_thread(run)), on_cancel=on_cancel)
    return await _thread_to_end(asyncio.ensure_future(_in_command_thread(run)), on_cancel=on_cancel)


_link: Optional[Link] = None


_link_lock = threading.Lock()


_link_seq = 0


@dataclass(frozen=True)
class _Pin:
    """The Link a sequence was pinned to — None: it began with NO connection
    (a Link published later is not its own either)."""
    link: Optional["Link"]


#: The Link a COMMAND runs on (handle_command pins the published one for the
#: command's whole run, the tasks it starts inherit it; a background sequence
#: of several steps pins its own — _pinned_link): every write of it goes to
#: one Link — one that outlives its Link (a reconnect in between, or a first
#: connect after it began without one) answers LINK_CHANGED instead of
#: continuing on another one with decisions read from the first.
_command_link: "contextvars.ContextVar[Optional[_Pin]]" = contextvars.ContextVar("_command_link", default=None)


#: a command whose Link was replaced or revoked while it ran
LINK_CHANGED = "Connection to LinuxCNC changed — try again"


def current_link() -> Optional[Link]:
    """The Link a reader may use now, or None — for a reader that tolerates
    no connection (a status read answers "unknown" without one). Inside a
    command: its pinned Link while it is still the published one."""
    current = _link
    pin = _command_link.get()
    if pin is not None and pin.link is not current:
        return None
    return current


def link() -> Link:
    """The Link — for a path that needs the connection: NotConnected without
    one; inside a command its pinned Link, NotConnected(LINK_CHANGED) once
    that is no longer the published one."""
    current = _link
    pin = _command_link.get()
    if pin is not None and pin.link is not current:
        raise NotConnected(LINK_CHANGED)
    if current is None:
        raise NotConnected()
    return current


@contextlib.contextmanager
def _pinned_link() -> Iterator[None]:
    """Pin the Link published NOW (or none) for this context and the tasks it
    starts — a command (handle_command) or a background sequence of several
    steps (the reserved-fixture heal, the toolsetter read-back): every
    link() inside answers that Link or NotConnected(LINK_CHANGED)."""
    token = _command_link.set(_Pin(_link))
    try:
        yield
    finally:
        _command_link.reset(token)


def _stat_now() -> Optional[linuxcnc.stat]:
    """The usable Link's status channel (current_link), None without one (a
    tolerant read: `getattr(_stat_now(), "x", None)`). A path that NEEDS it
    takes link().stat — NotConnected without one."""
    current = current_link()
    return None if current is None else current.stat


def safe_get(attr: str, default: Any = None) -> Any:
    """One status field of the usable Link; `default` without one."""
    stat = _stat_now()
    return default if stat is None else getattr(stat, attr, default)


def _ini_file(path: str) -> Any:
    """The file itself (_ini_open's one caller of the binding's parser)."""
    return linuxcnc.ini(path)


class _WriteIni:
    """One INI for ONE write: the open and every find / findall answered from
    memory after the first time — its exception as well."""
    __slots__ = ("_ini", "_error", "_answers")

    def __init__(self, path: str) -> None:
        self._ini: Any = None
        self._error: Optional[Exception] = None
        self._answers: Dict[Tuple[Any, ...], Tuple[Any, Optional[Exception]]] = {}
        try:
            self._ini = _ini_file(path)
        except Exception as e:  # noqa: BLE001 - kept: every reader of this write gets it
            self._error = e

    def opened(self) -> "_WriteIni":
        if self._error is not None:
            raise self._error.with_traceback(None)
        return self

    def _ask(self, how: str, args: Tuple[Any, ...]) -> Any:
        key = (how, *args)
        if key not in self._answers:
            try:
                self._answers[key] = (getattr(self._ini, how)(*args), None)
            except Exception as e:  # noqa: BLE001 - kept like the open's
                self._answers[key] = (None, e)
        value, error = self._answers[key]
        if error is not None:
            raise error.with_traceback(None)
        return value

    def find(self, *args: Any) -> Any:
        return self._ask("find", args)

    def findall(self, *args: Any) -> Any:
        return self._ask("findall", args)


def _err_now() -> Any:
    current = current_link()
    return None if current is None else current.err


#: the one gate before every write (write_gate.py): its lock is a leaf —
#: `_link_lock` may be held around it, never taken under it
_gate = Gate(broke=lambda e: _trace.emit_exc("lcnc.take_back_failed", e))


def _is_link(candidate: Any) -> bool:
    """_link_is_current for the write's last question, asked under the gate's
    lock: a change of `_link` is made in that lock's block too."""
    return _link is candidate


def _link_is_current(candidate: Link) -> bool:
    with _link_lock:
        return _link is candidate


#: What ends with a connection, told in this order in the SAME step as every
#: change of the Link — published, revoked, its instance ended — under
#: _link_lock: reference assignments only, no I/O and no other lock that is
#: held across one (test_console_guard names each). Set once, by _link_tells,
#: before the first connect.
_on_link_change: Tuple[Callable[[], None], ...] = ()


def _link_tells(*steps: Callable[[], None]) -> None:
    """Who keeps something of a connection registers what forgets it. Once and
    before the first connect: a Link published to nobody would leave the
    caches of the one before it standing."""
    global _on_link_change
    if _on_link_change or _link_seq:
        raise RuntimeError("the connection's receivers are set once, before the first connect")
    _on_link_change = steps


def _link_changed() -> None:
    """The caller holds _link_lock and has just set `_link`."""
    for step in _on_link_change:
        step()


def _publish_link(status: linuxcnc.stat, write_status: linuxcnc.stat, watch_status: linuxcnc.stat,
                  file_status: linuxcnc.stat, cmd: CommandWriter, err: Any, pid: Optional[int],
                  first: Callable[[], None], may: Callable[[], ContextManager[bool]]) -> Optional[Link]:
    """Publish a prepared, checked channel set as THE connection — one step.
    None, nothing published, once the bound instance ENDED: the end and the
    publish decide under the same lock (Codex R359 VM-I07 — a connect that
    began before the end must not publish after it). `first`: what the new
    Link starts with, read before this call and kept once the old one's facts
    are gone (_first_facts). `may`: held over the step, says whether no
    writer was lost since this connect began (Codex R900 MT-I424)."""
    global _link, _link_seq
    new: Optional[Link] = None
    with may() as well, _link_lock:
        if well and not _instance_ended:
            _link_seq += 1
            new = Link(status=status, write_status=write_status, watch_status=watch_status, file_status=file_status,
                       cmd=cmd, err=err, pid=pid, seq=_link_seq)
            with _gate.ending("another connection", link=_link):
                _link = new
            _link_changed()
            first()
    if new is None:
        _trace.emit("lcnc.link_publish_refused", level="warn", reason="the bound instance ended" if well else "a writer was lost", pid=pid)
        return None
    _trace.emit("lcnc.link_published", seq=new.seq, pid=pid)
    return new


def _revoke_link(reason: str) -> None:
    """No connection from now on: a write prepared on the old Link is refused
    before it reaches a channel (its wait, already running, stays on it)."""
    global _link
    with _link_lock:
        with _gate.ending("connection revoked", link=_link):
            old, _link = _link, None
        _link_changed()
    if old is not None:
        _trace.emit("lcnc.link_revoked", level="warn", seq=old.seq, reason=reason)


def _end_link(first: Callable[[], Any]) -> bool:
    """The bound instance ended: no Link from now on, for good. False: it had
    ended already. The end and every publish decide under one lock (VM-I07);
    `first` is the shutdown's hard deadline — no I/O, before anything that
    could fail or block (VM-I14)."""
    global _instance_ended, _link
    with _link_lock:
        if _instance_ended:
            return False
        _instance_ended = True
        first()
        with _gate.ending("the instance ended", link=_link):
            old, _link = _link, None
        _link_changed()
    if old is not None:
        _trace.emit("lcnc.link_revoked", level="warn", seq=old.seq, reason="the bound instance ended")
    return True


def _owned_store(what: str, owner: Optional[Link], store: Callable[[], None]) -> bool:
    """Run `store` — one session-cache assignment of a value read through
    `owner` — only while `owner` is the published Link, compared under
    _link_lock (where every Link change clears the caches): a reader whose
    Link was replaced keeps its value for itself and stores nothing (traced
    after the lock). True when stored."""
    with _link_lock:
        stored = owner is not None and owner is _link
        if stored:
            store()
    if not stored:
        _trace.emit("lcnc.cache_store_refused", cache=what, seq=owner.seq if owner is not None else None)
    return stored


def _store_polled(stat: Any, store: Callable[[], None]) -> None:
    """Run `store` — what a poll of `stat` keeps beyond its own picture — only
    while that is the published Link's shared channel (the comparison and the
    store in one step, as in _owned_store; the poller names the dropped
    cycle)."""
    with _link_lock:
        if _link is not None and _link.status is stat:
            store()


def _own_link_current() -> bool:
    """A completion's re-admission inside a pinned sequence: is the Link it
    wrote and waited on still the published one? (Outside a pin: True.) A
    confirmation read through a replaced Link books nothing confirmed —
    the caller books "unknown" instead (Codex R360 VM-I06, the class)."""
    pin = _command_link.get()
    return pin is None or (pin.link is not None and pin.link is _link)


_instance_ended = False


# Serializes all CMD.* access. The LinuxCNC NML command channel is not
# thread-safe; concurrent handle_command coroutines with >=2 clients
# corrupted NML state and segfaulted the process before this lock existed.
# Must be held for every CMD.* call — direct, via _cmd_blocking, or via
# asyncio.to_thread. Non-reentrant: helpers (_cmd_blocking, set_mode) assume
# the caller already holds the lock. A pure stop takes it by `.stop()`: it may
# come in while the holder only works on a file: all file work of a command goes
# through _beside or its kin (command_lock.py, `.aside()`; 3b-3).
_cmd_lock: Optional[CommandLock] = None


def _get_cmd_lock() -> CommandLock:
    global _cmd_lock
    if _cmd_lock is None:
        _cmd_lock = CommandLock(_gate)
    return _cmd_lock


async def _thread_to_end(inner, on_cancel: Optional[Callable[[], None]] = None):
    """Await a thread's future — or an admitted write section's task — to its
    END. A cancel — a second one too — waits for it before it propagates, so
    a lock the caller holds is never released under an operation still
    running (the _cmd_blocking principle: a thread cannot be cancelled). For
    the parameter file's writers, the macro writers' publish under
    _source_lock (Codex R70 VP-I29: a cancelled PUT left the lock while its
    os.replace still ran), the tool table's write + reload + metadata under
    _cmd_lock (button gates BG-22, Codex R211) and every CMD write itself
    (_cmd_blocking, Codex R220). `on_cancel` runs at the first cancel (the
    write's wait loop ends its slices)."""
    try:
        return await asyncio.shield(inner)
    except asyncio.CancelledError:
        if on_cancel is not None:
            on_cancel()
        while not inner.done():
            try:
                await asyncio.wait({inner})
            except asyncio.CancelledError:
                continue
        if not inner.cancelled():
            inner.exception()   # retrieved: never "exception was never retrieved"
        raise


@dataclass(frozen=True)
class CmdOp:
    """One command for _cmd_blocking: the binding's method NAME and its
    positional arguments — run on the write's own Link."""
    name: str
    args: Tuple[object, ...]


_CmdP = ParamSpec("_CmdP")


def op(method: Callable[Concatenate[Any, _CmdP], object], *args: _CmdP.args, **kwargs: _CmdP.kwargs) -> CmdOp:
    """`op(linuxcnc.command.jog, linuxcnc.JOG_STOP, jf, axis)` — the method
    of the binding's CLASS (the type check holds the arguments to its
    overloads: the form the sub-operation needs) and its arguments. The name
    is the method's own (`_start_kind` reads it — a start's claim, run basis
    and toolsetter booking hang on it): only a command the code is known to
    call, never a keyword (the binding takes none)."""
    if kwargs:
        raise TypeError("the LinuxCNC binding takes positional arguments only")
    name = getattr(method, "__name__", "")
    if name not in COMMAND_METHODS:
        raise ValueError(f"not a LinuxCNC command the gateway calls: {name!r}")
    return CmdOp(name=name, args=tuple(args))


def _cmd_serial(cmd: Any) -> Optional[int]:
    """The number of the last command written on this channel; None: the
    binding offers none, so nothing is concluded from it."""
    serial = getattr(cmd, "serial", None)
    return serial if isinstance(serial, int) else None
