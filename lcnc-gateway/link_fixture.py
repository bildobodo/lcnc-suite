"""Test support (package 2b, plan vor-maschine R352/R353 VM352-02): THE seam
through which a test gives the gateway its connection to LinuxCNC — one
helper installs the whole connection state and restores ALL of it after the
test, so no test leaves its fakes behind for the next.

    conn = connect_fake(self)                 # fresh fakes: no status claimed
    conn = connect_fake(self, stat=MyStat())  # the test's own stat / cmd / err
    conn.stat.interp_state = linuxcnc.INTERP_IDLE
    current().stat                            # the installed fakes, read anywhere
    is_connected()                            # does the gateway hold a connection
    use(self, cmd=MyCmd())                    # a new connection: these channels, the rest kept
    with using(cmd=spy): ...                  # the same for a block
    disconnect(self) / with without_connection(): ...   # no connection (the negative case)
    swap_connection(new)                      # a replacement mid-test (the test restores)
    restore_after(self)                       # the test connects via try_connect_lcnc itself

Nothing is filled in on the test's behalf: a default stat is the fake's
empty status (every field unknown until the test sets it), a failed poll or
an unknown instance stays the test's explicit negative case.

The Link's TWO status channels (Codex R695 MT-I145) are both views of that
one fake: the write thread's own (OwnChannel) holds what its last poll
copied, as the binding's does — a field the test changes afterwards is not
seen there before the next poll; the shared one (SharedStatus) is the fake
itself, and notes every field a write's thread reads there (SHARED_READS —
conftest fails the test), also a write that never asked for its own channel
(_writes_now). `conn.stat` stays the fake.

THE CONTROLLER AT REST (3b-2 A): an MDI line, a synch and a switch go out
only to a controller at rest. A test module whose subject is something else
says `CONTROLLER_RESTS = True`: a field of the rest its fake does NOT set
reads as a controller's that finished every command at once — DONE, no line
waiting, standing, no joint homing, the echo of the last command written. A
field the test sets wins, `None` included; without the constant an unset
field stays unread and refuses, as in the product.

The MESSAGE SOURCE (F-FLOOD): production Links carry err_client's
ReaderSource — the reader's stream, writes admitted only while it is ready,
never a fallback. A test's `err` is a fake channel (`poll()`); the fixture
gives the Link a READY source over it (PollSource: the old poller's read,
packets and drains, admission open). A test that needs a refusing source
installs one itself. The product never imports this.
"""
from __future__ import annotations

import asyncio
import contextlib
import copy
import itertools
import sys
import threading
import time
import unittest
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from typing import Any, Optional
from unittest import mock

import linuxcnc

import command_wire
import command_writer
import err_client
import gateway
import gw_link
import gw_facts
import gw_state
import gw_instance
import gw_toolsetter
import gateway_source
from hal_chain import HalChain
from jog_lease import Shown
from lcnc_iface import OPTIONAL_STAT_FIELDS, STAT_FIELDS


class PollSource:
    """TEST SUPPORT ONLY — a ready message source over a fake error channel:
    `read` polls it like the pre-F-FLOOD poller did (status_runtime's
    read_errors: one packet, a drain to the empty poll), `settle` returns
    that read's proof, writes are admitted. Attribute reads reach the fake
    (a test's `.queue`, `.fail`)."""

    def __init__(self, raw: Any) -> None:
        self.raw = raw

    def __getattr__(self, name: str) -> Any:
        return getattr(self.raw, name)

    async def read(self, drain: bool) -> err_client.Batch:
        msgs, why = gw_state._status_runtime.read_errors(self.raw, drain=drain)
        return err_client.Batch(msgs, why=why)

    def settle(self, batch: err_client.Batch) -> Optional[str]:
        return batch.why

    def abandon(self, batch: err_client.Batch, why: str) -> None:
        pass

    def admission(self) -> Optional[str]:
        return None

    def banner(self) -> Optional[str]:
        return None


def source(raw: Any = None) -> Any:
    """A ready message source over `raw` (a fresh fake channel if None) —
    for a test that builds a Link itself. A source passes unchanged."""
    raw = linuxcnc.error_channel() if raw is None else raw
    return raw if hasattr(raw, "admission") else PollSource(raw)


class InProcess:
    """TEST SUPPORT ONLY — the writer's contract (command_writer.CommandWriter)
    over a test's fake command channel, in this process: the call is made in
    the write's own thread, once the last question has given and its gate let
    go. test_writer_contract.py runs both through the same cases. Every other
    name is the fake's."""
    _OWN = ("raw", "lost", "gen", "asked_for", "_turn", "_mine", "_closing")

    def __init__(self, raw: Any) -> None:
        for name, value in (("raw", raw), ("lost", None), ("gen", 0), ("asked_for", []), ("_turn", threading.Lock()), ("_mine", None)):
            object.__setattr__(self, name, value)

    def __getattr__(self, name: str) -> Any:
        return getattr(object.__getattribute__(self, "raw"), name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in self._OWN:
            object.__setattr__(self, name, value)
        else:
            setattr(self.raw, name, value)

    def __delattr__(self, name: str) -> None:
        delattr(self.raw, name)

    @property
    def busy(self) -> bool:
        return self._turn.locked() and self._mine != threading.get_ident()

    def write(self, name: str, args: tuple, *, begin: Any, last: Any, over: Any, stop: bool = False, owed: bool = False,
              wait: float = 0.0, good_until: Any = None, opens: Any = lambda: True, closes: Any = lambda: None) -> Any:
        command_wire.arguments(args)
        with self._turn:
            self._mine = threading.get_ident()
            if self.lost is not None:
                raise command_writer.NotSent(f"no writer: {self.lost}")
            if not opens():
                raise command_writer.NotSent("the heartbeat's edge did not end")
            closes()
            begin()
            sent, opened, back = False, False, []
            try:
                opened = opens()
                if not opened:
                    raise command_writer.NotSent("the heartbeat's edge did not end")
                until: list = []

                def give() -> Any:
                    until.append(float("inf") if stop or good_until is None else good_until())
                    return back.append
                why = last(give)
                if why is not None:
                    raise command_writer.Refused(why)
                if not until:
                    raise command_writer.NotSent("the last question gave nothing")
                if back:
                    raise command_writer.TakenBack(back[0])
                if time.monotonic() >= until[0]:
                    raise command_writer.NotSent("the writer took it too late")
                called = self._call(name, args)
                sent = called.after != called.before
                return called
            except command_writer.Refused as e:
                sent = not owed and not isinstance(e, command_writer.TakenBack)
                raise
            finally:
                if stop and not sent:
                    self.lost = f"a stop did not go out: {name}"
                if opened:
                    closes()
                over()

    def _call(self, name: str, args: tuple) -> Any:
        before, raised = getattr(self.raw, "serial", None), None
        try:
            getattr(self.raw, name)(*args)
        except Exception as e:  # noqa: BLE001 - as the child says it
            raised = (type(e).__name__, str(e))
        after = getattr(self.raw, "serial", None)
        # a fake that counts nothing: it was called
        called = (command_writer.Called(before, after, None if after == before else True)
                  if isinstance(before, int) and isinstance(after, int) else command_writer.Called(0, 1, True))
        if raised is not None:
            raise command_writer.BindingRaised(*raised, called)
        return called

    def wait_complete(self, serial: int, timeout: float) -> int:
        self.asked_for.append(serial)
        return self.raw.wait_complete(timeout)


def writer(raw: Any) -> Any:
    """A Link's writer over a fake command channel; one passes unchanged."""
    return raw if isinstance(raw, InProcess) else InProcess(raw)


def raw_command(cmd: Any) -> Any:
    """The test's fake channel behind a Link's writer."""
    return cmd.raw if isinstance(cmd, InProcess) else cmd


def raw_channel(err: Any) -> Any:
    """The test's fake channel behind a Link's source."""
    return err.raw if isinstance(err, PollSource) else err


#: the fields of a Link's SHARED status a write's thread read: the write's
#: admission must read its own channel
SHARED_READS: list[str] = []
#: the same in every channel: the mmap, and the constants of the instance
#: (the gateway reads those from the shared status on purpose, R749)
_SAME_IN_EVERY_CHANNEL = {"tool_table", *gw_facts._INSTANCE_CONSTANTS}
#: worker threads that may read the shared status while a command runs
_MAY_READ_SHARED = {
    "poll_status",           # the poller: it is the poller's status
    "poll_and_serialize",
    "_tool_load_preview",    # shown, then judged again at the write
    "_tool_edit_basis",      # the edit's basis: the write asks again
    "_features_change_refusal",   # a settings save: refuses while a command runs
    "build_viewer_init",     # what a page draws, read beside the loop (stage 3, G2)
}


#: a WAIT in a write's thread after its decision's image was taken (3b-2 B,
#: Codex R749 MT-I208/209: the write went out on an image older than the
#: wait) — the settings store (its lock), an INI (gw_link._ini_file, its
#: find/findall), a file open, the log's lock — to the CALL itself, past the
#: window's release (R750 MT-I211: the booking's trace waited there);
#: conftest fails the test. Not counted: the tool load's table read before
#: its `renew`
#: (every term decided again on a new image, Codex R491 MT-I47) and what a
#: test's own code does in the window (a frame of a test file below the
#: gateway's).
AGED_WAITS: list[str] = []
#: `.write` = the _WriteStatus whose window was released with an image and
#: whose call has not gone out yet
_released = threading.local()


def _image_taken() -> bool:
    mine = getattr(gw_link._writing, "mine", None)
    return mine is not None and (mine[1].imaged or getattr(_released, "write", None) is mine[1])


def _note_wait(what: str) -> None:
    """`what` waits now: noted when this thread's window has its image."""
    if not _image_taken():
        return
    frame = sys._getframe(2)
    where: list[str] = []
    in_gateway = False
    while frame is not None:
        path, name = frame.f_code.co_filename, frame.f_code.co_name
        if name == "_read_table_bytes":
            return
        base = path.rsplit("/", 1)[-1]
        if base.startswith("test_") and not in_gateway:
            return              # the test's own code in the window
        in_gateway = in_gateway or gateway_source.is_part(base)
        if len(where) < 8 and "/logging/" not in path and base != "lcnc_trace.py":
            where.append(f"{base}:{name}:{frame.f_lineno}")
        frame = frame.f_back
    AGED_WAITS.append(f"{what} at {' < '.join(where)}")


class _IniSeen:
    """An INI the gateway opened: its reads noted like the open."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def find(self, *a: Any) -> Any:
        _note_wait("ini.find")
        return self._inner.find(*a)

    def findall(self, *a: Any) -> Any:
        _note_wait("ini.findall")
        return self._inner.findall(*a)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


_installed: list[bool] = []


def _install_wait_notes() -> None:
    """Once per process: every wait the gateway can do in a write's thread
    is noted (AGED_WAITS) — the store's methods, the INI opener, open()."""
    import builtins

    import lcnc_trace
    import settings_store
    if _installed:
        return
    _installed.append(True)
    for name, fn in list(vars(settings_store.SettingsStore).items()):
        if name.startswith("_") or not callable(fn) or isinstance(fn, (staticmethod, classmethod)):
            continue

        def noted(self: Any, *a: Any, _fn: Any = fn, _name: str = name, **k: Any) -> Any:
            _note_wait(f"store.{_name}")
            return _fn(self, *a, **k)
        setattr(settings_store.SettingsStore, name, noted)
    opener = gw_link._ini_file      # the file itself: a kept answer (_WriteIni) is memory

    def ini_file(path: str) -> Any:
        _note_wait("ini.open")
        return _IniSeen(opener(path))
    gw_link._ini_file = ini_file
    release, note_write = gw_link._WriteStatus.release, gw_state._note_write

    def released(self: Any) -> None:
        # on a refusal's way out nothing goes out: no call to be late for
        # (a HAL message follows its release at once)
        nml = sys._getframe(1).f_code.co_name == "_send"
        _released.write = self if nml and self.imaged and sys.exc_info()[0] is None else None
        release(self)

    def about_to_call() -> None:     # the last line before the NML call, and after it
        _released.write = None
        note_write()
    gw_link._WriteStatus.release = released   # type: ignore[method-assign]
    gw_state._note_write = about_to_call
    lock = lcnc_trace.CoordinatedFileHandler._lock

    def log_lock(self: Any) -> Any:
        _note_wait("trace.lock")
        return lock(self)
    lcnc_trace.CoordinatedFileHandler._lock = log_lock   # type: ignore[method-assign]
    real_open = builtins.open

    def noted_open(*a: Any, **k: Any) -> Any:
        _note_wait("open")
        return real_open(*a, **k)
    builtins.open = noted_open


_install_wait_notes()


def _writes_now(status: Any) -> bool:
    """Is this the thread of a write — one that says so (_write_status), or
    a worker thread at work while a command holds `_cmd_lock`: a write that
    forgot to say it (_MAY_READ_SHARED names the others)."""
    mine = getattr(gw_link._writing, "mine", None)
    if mine is not None:
        return mine[0].status is status
    lock = gw_link._cmd_lock
    if lock is None or not lock.locked() or threading.current_thread() is threading.main_thread():
        return False
    with contextlib.suppress(RuntimeError):
        asyncio.get_running_loop()      # the event loop's thread (TestClient runs it in one of its own)
        return False
    frame = sys._getframe(2)
    while frame is not None:
        if frame.f_code.co_name in _MAY_READ_SHARED:
            return False
        frame = frame.f_back
    return True


#: this test's module says its controller rests (conftest)
RESTS = False
_UNSET = object()


def _at_rest(raw: Any, cmd: Any, name: str) -> Any:
    """What `name` reads on a controller at rest, where the test claims none
    (_UNSET: no field of the rest, or no test at rest)."""
    if not RESTS:
        return _UNSET
    if name == "echo_serial_number":
        serial = getattr(cmd, "serial", None)
        return serial if isinstance(serial, int) else _UNSET
    if name == "joint":
        n = getattr(raw, "joints", None)
        return tuple({"homing": 0} for _ in range(n if isinstance(n, int) and n > 0 else 3))
    return {"state": linuxcnc.RCS_DONE, "queued_mdi_commands": 0, "inpos": True, "current_vel": 0.0,
            }.get(name, _UNSET)


def home(name: str) -> Any:
    """What holds a name of the gateway: the session caches, else the part it
    lives in (gateway_source.LAYERS) — a move takes no test with it that asks
    here."""
    parts = [sys.modules[part[:-3]] for part in gateway_source.LAYERS]
    if name in gw_facts._session.__slots__:
        assert not any(name in vars(held) for held in (gateway, *parts)), f"{name}: the cache or the function? Name it yourself"
        return gw_facts._session
    for held in parts:
        if name in vars(held) and name not in vars(gateway):
            return held
    return gateway


@contextlib.contextmanager
def replaced(**values: Any) -> Iterator[None]:
    """`mock.patch.multiple` over the gateway's names, each where it lives."""
    with contextlib.ExitStack() as stack:
        for name, value in values.items():
            stack.enter_context(mock.patch.object(home(name), name, value))
        yield


@contextlib.contextmanager
def unread(names: Iterable[str]) -> Iterator[None]:
    """Those facts not read yet, as after a connect; then as they were."""
    with contextlib.ExitStack() as stack:
        for name in names:
            stack.enter_context(mock.patch.object(home(name), name, None))
        yield


def work_frame(stat, **over):
    """A work system as every real STAT names one: G54 at zero, not turned,
    in mm — and the tool in the spindle."""
    for name, value in {**dict(tool_in_spindle=0, g5x_index=1, g5x_offset=(0.0,) * 9, g92_offset=(0.0,) * 9, tool_offset=(0.0,) * 9,
                               rotation_xy=0.0, program_units=2), **over}.items():
        setattr(stat, name, value)


class SharedStatus:
    """The shared status channel: `raw`, the test's fake, under every name."""

    def __init__(self, raw: Any, cmd: Any = None) -> None:
        object.__setattr__(self, "raw", raw)
        object.__setattr__(self, "cmd", cmd)

    def __getattr__(self, name: str) -> Any:
        if name != "poll" and name not in _SAME_IN_EVERY_CHANNEL and _writes_now(self):
            SHARED_READS.append(name)
        try:
            return getattr(self.raw, name)
        except AttributeError:
            # `joint` only for the write's own look at the homing (OwnChannel)
            value = _UNSET if name == "joint" else _at_rest(self.raw, self.cmd, name)
            if value is _UNSET:
                raise
            return value

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self.raw, name, value)

    def __delattr__(self, name: str) -> None:
        delattr(self.raw, name)


class OwnChannel:
    """One thread's own channel (the write's, the spindle look's) over the same fake: poll() polls the
    fake (what the test lets happen at a poll happens) and copies its fields.
    `tool_table` is read live, as the binding reads it (the mmap)."""

    def __init__(self, raw: Any, cmd: Any = None) -> None:
        self._raw = raw
        self._cmd = cmd
        self._seen: dict[str, Any] = {}

    def poll(self) -> None:
        self._raw.poll()
        seen: dict[str, Any] = {}
        # dir(): whatever the test set; the rest for a fake that passes names on
        for name in {*dir(self._raw), *STAT_FIELDS, *OPTIONAL_STAT_FIELDS, "axis"}:
            if not name.startswith("_") and name != "tool_table":
                with contextlib.suppress(AttributeError):   # declared, not set by the test
                    value = getattr(self._raw, name)
                    if not callable(value):
                        seen[name] = copy.deepcopy(value)
        for name in ("state", "queued_mdi_commands", "inpos", "current_vel", "echo_serial_number", "joint"):
            if name not in seen and (value := _at_rest(self._raw, self._cmd, name)) is not _UNSET:
                seen[name] = value
        self._seen = seen

    def __getattr__(self, name: str) -> Any:
        if name == "tool_table":
            return self._raw.tool_table
        try:
            return self._seen[name]
        except KeyError:
            raise AttributeError(name) from None


def speeds_unbounded(read: Any) -> Any:
    """`gw_facts._read_ini_config` for a test whose fake NAMES no INI (the
    fake's empty status; a machine always names its own): that machine
    declares no speed bound, so its starts are judged by what the test is
    about. A test that names an INI gets the product's own read, one that
    fails included (SPEED_LIMIT_UNREAD, Codex R751 MT-I214); limits it puts
    in place itself are its own."""
    def read_or_none_named(owner: Any) -> tuple[dict, bool]:
        config, was_read = read(owner)
        if owner is not None and not was_read and not gw_facts._link_const(owner, "ini_filename"):
            config = {**dict.fromkeys(gateway.SPEED_LIMITS), **config}
        return config, was_read
    return read_or_none_named


def stop_limits_unbounded(limits: Any) -> Any:
    """The same for a stop's limits from memory (`gateway._stop_limits`): on
    a fake that names no INI a `jog_change` starts its axes unbounded."""
    def read_or_none_named() -> Any:
        got, owner = limits(), gw_link.current_link()
        named = owner is not None and gw_facts._link_const(owner, "ini_filename")
        return got if named else replace(got, unread=frozenset())
    return read_or_none_named


def basis_by_hand(basis: Any) -> Any:
    """A test that sets `gw_state._shared_status` itself set it now, of the
    current Link (status truth stage 3, G3). A status the poller published
    keeps its own age and Link."""
    def now() -> Any:
        real = basis()
        if real is None and gw_state._shared_status is not None:
            return (time.monotonic(), gw_link.current_link())
        return real
    return now


def hal_frame(what: Any) -> Optional[dict]:
    """What a send to the watchdog says when it leaves (hal_chain.Frame), as
    the bridge asks it; None: it is no more, nothing leaves."""
    if isinstance(what, dict):
        return dict(what)
    try:
        return what.decide()
    finally:
        what.over(True)


def hal_into(said: list) -> Any:
    """`_hal_send` that writes down every frame that leaves."""
    def send(what: Any) -> bool:
        frame = hal_frame(what)
        if frame is not None:
            said.append(frame)
        return frame is not None
    return send


def chain(held: bool = False) -> HalChain:
    """A `gateway._chain` of its own, under an E-Stop's hold or not."""
    made = HalChain(lambda: gateway._hb_life.beating)
    if held:
        made.hold()
    return made


def raw_status(stat: Any) -> Any:
    """The test's fake behind a Link's shared status."""
    return stat.raw if isinstance(stat, SharedStatus) else stat


def _channels(stat: Any, cmd: Any = None) -> tuple[Any, Any, Any, Any]:
    """The four status channels of a Link over one fake, as in production."""
    return SharedStatus(stat, cmd), OwnChannel(stat, cmd), OwnChannel(stat, cmd), OwnChannel(stat, cmd)


def link_over(stat: Any, cmd: Any, err: Any, seq: int) -> gw_link.Link:
    """A Link over the test's fakes."""
    status, write_status, watch_status, file_status = _channels(stat, raw_command(cmd))
    return gw_link.Link(status=status, write_status=write_status, watch_status=watch_status, file_status=file_status,
                        cmd=writer(cmd), err=err, pid=None, seq=seq)


def publish(stat: Any, cmd: Any = None, err: Any = None) -> Optional[gw_link.Link]:
    """The gateway's OWN publish (_publish_link: its traces, its cleared
    caches) of a Link over these fakes — the test restores (restore_after)."""
    cmd = cmd or linuxcnc.command()
    return gw_link._publish_link(*_channels(stat, raw_command(cmd)), writer(cmd), err or linuxcnc.error_channel(), None,
                                 gw_facts._first_facts(stat), lambda: contextlib.nullcontext(True))


@dataclass
class FakeConnection:
    """The channels a test installed — read and change them through here."""
    stat: Any = field(default_factory=lambda: linuxcnc.stat())
    cmd: Any = field(default_factory=lambda: linuxcnc.command())
    err: Any = field(default_factory=lambda: linuxcnc.error_channel())


def snapshot() -> dict[str, Any]:
    """The whole connection state now (restore() puts it back): the
    published Link and the pid the gateway tracks."""
    return {"link": gw_link._link, "pid": gw_instance._lcnc_pid}


def restore(saved: dict[str, Any]) -> None:
    with gw_link._link_lock:
        gw_link._link = saved["link"]
    gw_instance._lcnc_pid = saved["pid"]


_test_seq = 10_000


def _install(conn: Optional[FakeConnection]) -> None:
    """Publish `conn` as THE Link (None: no Link) — directly, without the
    gateway's publish / revoke traces, as a new Link each time (a write
    prepared on the previous one is refused, as after a reconnect)."""
    global _test_seq
    if conn is None:
        with gw_link._link_lock:
            gw_link._link = None
        return
    _test_seq += 1
    with gw_link._link_lock:
        gw_link._link = link_over(conn.stat, conn.cmd, source(conn.err), _test_seq)


def connect_fake(testcase: unittest.TestCase, *, stat: Any = None, cmd: Any = None,
                 err: Any = None) -> FakeConnection:
    """Install `stat` / `cmd` / `err` (fresh fakes where not given) as the
    gateway's connection for the test; everything is restored after it."""
    saved = snapshot()
    testcase.addCleanup(restore, saved)
    conn = FakeConnection()
    if stat is not None:
        conn.stat = stat
    if cmd is not None:
        conn.cmd = cmd
    if err is not None:
        conn.err = err
    _install(conn)
    return conn


def restore_after(testcase: unittest.TestCase) -> None:
    """For a test that connects through the gateway's OWN connect path
    (try_connect_lcnc with the fake binding): the connection state before
    it is restored after the test. The Link it publishes carries the READY
    test source conftest gives every test as the gateway's message source."""
    testcase.addCleanup(restore, snapshot())


def disconnect(testcase: unittest.TestCase) -> None:
    """No connection for the test (restored after it)."""
    saved = snapshot()
    testcase.addCleanup(restore, saved)
    _install(None)


def swap_connection(conn: Optional[FakeConnection]) -> None:
    """Replace the connection NOW (mid-test — a reconnect, a revocation);
    the test's earlier connect_fake / disconnect restores at its end."""
    _install(conn)


def writes_no_toolsetter_value(test) -> None:
    """The loaded program is scanned and names none, and the booking is there:
    a start, a step and a resume read no file before they go out."""
    test.enterContext(mock.patch.object(gw_toolsetter, "_ts_program_writes", frozenset))
    test.enterContext(mock.patch.object(gw_toolsetter, "_ts_basis", {3009: {"value": 2.0, "origin": "read"}}))


_shown_numbers = itertools.count(1)


def shown_now() -> Shown:
    """What a jog's frame names in a test that is not about the picture: a
    status newer than every one before it, polled now (S4b)."""
    return Shown(next(_shown_numbers), time.monotonic())


def is_connected() -> bool:
    """Does the gateway hold a connection now — a published Link?"""
    return gw_link._link is not None


def current() -> FakeConnection:
    """The connection installed now (the test's handle on its fakes)."""
    current_link = gw_link._link
    if current_link is None:
        raise AssertionError("no connection installed — connect_fake first")
    return FakeConnection(stat=raw_status(current_link.status), cmd=raw_command(current_link.cmd), err=raw_channel(current_link.err))


def _kept(stat: Any, cmd: Any, err: Any) -> FakeConnection:
    """These channels, the installed ones where not given (fresh fakes when
    nothing is installed)."""
    conn = FakeConnection()
    installed = gw_link._link
    if installed is not None:
        conn.stat, conn.cmd, conn.err = raw_status(installed.status), raw_command(installed.cmd), raw_channel(installed.err)
    if stat is not None:
        conn.stat = stat
    if cmd is not None:
        conn.cmd = cmd
    if err is not None:
        conn.err = err
    return conn


def use(testcase: unittest.TestCase, *, stat: Any = None, cmd: Any = None,
        err: Any = None) -> FakeConnection:
    """A NEW connection with these channels and the installed ones for the
    rest — a test that replaces only the command channel, say. Restored
    after the test."""
    saved = snapshot()
    testcase.addCleanup(restore, saved)
    conn = _kept(stat, cmd, err)
    _install(conn)
    return conn


@contextlib.contextmanager
def using(*, stat: Any = None, cmd: Any = None, err: Any = None) -> Iterator[FakeConnection]:
    """`use` for a block: the previous connection state after it."""
    saved = snapshot()
    try:
        conn = _kept(stat, cmd, err)
        _install(conn)
        yield conn
    finally:
        restore(saved)


@contextlib.contextmanager
def without_connection() -> Iterator[None]:
    """No connection for a block: the previous connection state after it."""
    saved = snapshot()
    try:
        _install(None)
        yield
    finally:
        restore(saved)


def load_program(program: Any, path: str, *, now: Optional[float] = None, before: Any = None,
                 gen: Optional[int] = None) -> None:
    """`path` loaded, by a load's own steps (gateway_util.LoadedProgram): its
    open begins, LinuxCNC says done, the next status shows the file. A record
    nobody looked at yet sees an empty interpreter first."""
    t = time.monotonic() if now is None else now
    if not program.seen:
        program.update(None, True, t)
    program.request_load(path, t, before=before, gen=gen)
    program.open_answered(gen, True, t)
    program.update(path, True, t)
