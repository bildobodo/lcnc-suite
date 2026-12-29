"""Which LinuxCNC this process belongs to: the one instance it is bound to,
how a connection is tried, and what the instance's end means — this process
ends too, by a deadline nothing can hold up.

Who stands above and hears of a connect registers itself (`_instance_tells`).

Used as `gw_instance.name`, never `from gw_instance import` (gateway_source.py)."""
import asyncio
import os
import subprocess
import threading
import time
import linuxcnc
from pathlib import Path
from typing import Any, Callable, ContextManager, NamedTuple, Optional, Tuple
import lcnc_trace as _trace
import session_bind as _session_bind
from side_read import SideRead
from gateway_util import no_command_queue
from command_writer import CommandWriter
import gw_facts
import gw_state
import gw_link
import sys
import signal


_lcnc_pid: Optional[int] = None  # tracks linuxcncsvr PID


# serialises try_connect_lcnc (the WS endpoint and the poller may both
# connect): one attempt at a time, so a failing one never revokes the Link
# another just published
_connect_lock = threading.Lock()


# ---- Session binding (2026-09-13): one gateway process, ONE LinuxCNC instance ----
# (linuxcncsvr pid, kernel start ticks), set on the first successful NML
# connect and carried in the hello to both HAL helpers. When that instance
# ends the gateway shuts down instead of re-binding to whatever linuxcncsvr
# appears next — the path by which an orphaned gateway attached itself to a
# fresh session. WEBUI_ALLOW_REBIND=1 restores the legacy behaviour for dev
# harnesses that restart LinuxCNC under one gateway (never for a machine).
_bound_instance: Optional[Tuple[int, int]] = None


_ALLOW_REBIND = os.environ.get("WEBUI_ALLOW_REBIND", "").strip() == "1"


def _bind_once_enabled() -> bool:
    """Bind-once + exit-on-instance-end is off only under the fake binding
    (tests) or the explicit dev escape hatch."""
    return not getattr(linuxcnc, "__lcnc_fake__", False) and not _ALLOW_REBIND


_hal_disconnect = gw_state._hal_bridge.watchdog_disconnect


#: how often LinuxCNC's process is looked at (one /proc read)
_INSTANCE_LOOK_S = 0.9


async def _instance_watch_loop() -> None:
    """Client-independent liveness of the BOUND LinuxCNC instance (1 s).

    The status poller only runs its instance check while clients are
    connected — exactly the state an orphan sits in (the 2026-09-13 orphan
    served nobody for 14 minutes and never noticed its LinuxCNC was gone).
    One /proc stat read per second, beside the loop and in no pool a file
    that does not answer could fill.
    """
    while True:
        await asyncio.sleep(0.25)
        if gw_link._instance_ended or not _bound_for_good():
            continue
        seen = _instance_look.ask(_instance_key())
        if seen.ready and seen.why is None and seen.value is False:
            _on_instance_ended("instance watch")


def _get_lcnc_pid() -> Optional[int]:
    """Return PID of linuxcncsvr if running, else None.
    Fast path: check /proc/<pid>/comm for known PID (<0.1ms).
    Slow path: /proc scan for the newest LIVE linuxcncsvr — the same identity
    rule as the HAL helpers (session_bind.discover_instance; zombies are not
    instances). No subprocess.
    """
    # Fast path: verify known PID is still alive and correct process
    if _lcnc_pid is not None:
        try:
            with open(f"/proc/{_lcnc_pid}/comm") as f:
                if f.read().strip() == "linuxcncsvr" and \
                        _session_bind.instance_for_pid(_lcnc_pid) is not None:  # not a zombie
                    return _lcnc_pid
        except FileNotFoundError:
            pass  # PID is stale — process exited, fall through to pgrep
        except OSError as e:
            # ENOENT is "process gone" (legit). Anything else (EACCES, EIO)
            # is unexpected on /proc and worth surfacing.
            _trace.emit("pid.proc_comm_read_failed", level="warn",
                        pid=_lcnc_pid, exc=type(e).__name__, msg=str(e))
    # Slow path: discover via /proc (only when PID unknown or stale)
    try:
        inst, found = _session_bind.discover_instance()
    except Exception as e:
        _trace.emit("pid.discover_failed", level="warn",
                    exc=type(e).__name__, msg=str(e))
        return None
    if len(found) > 1:
        # Ambiguous: NML attaches to whoever owns the shm, which need not be
        # the newest. Refuse to guess (the poller retries in 2 s).
        _trace.emit("session.multiple_instances", level="error",
                    pids=[i[0] for i in found])
        return None
    return inst[0] if inst is not None else None


def _nml_connectable() -> bool:
    """Test NML connectivity in a disposable subprocess.
    Prevents the main process from touching stale/unready NML."""
    try:
        result = subprocess.run(
            [sys.executable, "-c",
             "import linuxcnc; s=linuxcnc.stat(); s.poll(); print('OK')"],
            capture_output=True, text=True, timeout=5,
        )
        return result.returncode == 0 and "OK" in result.stdout
    except Exception:
        return False


_ever_connected = False     # set True on first successful connection


class _InstanceTells(NamedTuple):
    """What a connect and the end of the process ask and tell above them."""
    launcher: Callable[[], _session_bind.LauncherBinding]   # who started this process
    source: Callable[[], Any]           # the message source a new Link carries
    connected: Callable[[], None]       # a Link was published
    let_go: Callable[[], None]          # the LinuxCNC there was is gone, or another one is there
    changed: Callable[[], None]         # its pid is another one than at the last look (or none)
    is_lost: Callable[[], bool]         # … is that so now? Then gw_regain connects, nobody else
    well: Callable[[], Callable[[], ContextManager[bool]]]   # from now on: held, was no writer lost since?
    lost: Callable[[str], None]         # no command reaches LinuxCNC any more: any thread, under the writer's lock


_instance_told: Optional[_InstanceTells] = None


def _instance_tells(tells: _InstanceTells) -> None:
    """Who hears of a connect registers itself, before the first one."""
    global _instance_told
    _instance_told = tells


def _tells_of_the_instance() -> _InstanceTells:
    if _instance_told is None:
        raise RuntimeError("the connect was not told who hears of it")
    return _instance_told


_shutdown_requested = False


#: the hard deadline from an end on: os._exit(1) this long after it was armed
SHUTDOWN_DEADLINE_S = 5.0


_shutdown_deadline: Optional[threading.Timer] = None


def _arm_shutdown_deadline() -> bool:
    """Arm the hard deadline ONCE: a daemon timer that ends the process with
    os._exit(1) after SHUTDOWN_DEADLINE_S — an orphan has no launcher
    `_wait_or_kill`, and a self-SIGTERM needs a responsive event loop.

    No I/O, never raises (Codex R370 VM-I14): both ends — the instance-ended
    chain and every shutdown request — arm it right after their one-time
    flag, BEFORE any trace or console line. A diagnostic that raises (a raw,
    closed stderr) or blocks (a full pipe nobody reads, the trace sink's
    error report on its way there) can then delay the process' end by the
    deadline at most, never keep it alive. Not under the fake binding
    (tests). Returns whether a deadline is armed.

    A deadline that cannot be armed (no thread left to start) ends the
    process HERE, with os._exit(1) and no output (Codex R371 VM-I14): the
    end is decided, and nothing after this call may then depend on a trace,
    a console, the event loop or a later call — every caller's next step
    is a diagnostic. A self-restart ends this way too instead of exec'ing,
    as its failed execv does (the launcher does not respawn: the display
    ends, and with it the heartbeat — the HAL latch trips)."""
    global _shutdown_deadline
    if _shutdown_deadline is not None:
        return True
    if getattr(linuxcnc, "__lcnc_fake__", False):
        return False
    try:
        deadline = threading.Timer(SHUTDOWN_DEADLINE_S, os._exit, [1])
        deadline.daemon = True
        deadline.start()
    except BaseException:  # noqa: BLE001 — no independent end left: end now, before any diagnostic
        os._exit(1)
    _shutdown_deadline = deadline
    return True


def _request_process_shutdown(reason: str) -> None:
    """End this gateway process through the normal lifespan teardown.

    Signals the LAUNCHER (our parent) so the exit routes through its `_term`
    trap and LinuxCNC sees a clean DISPLAY exit; self-SIGTERM when there is
    no launcher parent (standalone). Idempotent. Under the fake binding
    (tests) it only records the request.

    Once the flag is set every later call returns at once, so nothing after
    it may stop this one: the hard deadline FIRST (`_arm_shutdown_deadline`,
    no I/O — Codex R370 VM-I14: a trace whose error report raised or blocked
    used to stop the chain before it), then the record, every console line
    through `_trace.console` (never raises), then the signal.
    """
    global _shutdown_requested
    if _shutdown_requested:
        return
    _shutdown_requested = True
    armed = _arm_shutdown_deadline()
    fake = getattr(linuxcnc, "__lcnc_fake__", False)
    _trace.emit("session.shutdown_requested", level="warn", reason=reason,
                deadline_s=SHUTDOWN_DEADLINE_S if armed else None)
    _trace.console(f"[SAFETY] shutdown requested: {reason}")
    if fake:
        return
    bind = _instance_told.launcher() if _instance_told is not None else None
    launcher_pid = bind.get("launcher_pid") if bind is not None and bind.get("mode") == "launcher" else None
    try:
        if launcher_pid and os.getppid() == launcher_pid:
            os.kill(launcher_pid, signal.SIGTERM)
        else:
            raise ProcessLookupError("no launcher parent")
    except (ProcessLookupError, PermissionError) as e:
        # No launcher (standalone) or it is gone — exit cleanly via
        # uvicorn's lifespan path ourselves.
        _trace.console(f"Shutdown: launcher signal unavailable ({e}); self-signaling")
        signal.raise_signal(signal.SIGTERM)


def _lcnc_run() -> Optional[str]:
    """Names the LinuxCNC run this gateway is bound to — process id and start
    ticks, another name after every restart; None while unbound. A page keeps
    its preselections with it (operator 2026-12-28)."""
    return None if _bound_instance is None else "%d:%d" % _bound_instance


def _bound_instance_alive() -> bool:
    return _bound_instance is not None and \
        _session_bind.instance_for_pid(_bound_instance[0]) == _bound_instance


def _bound_for_good() -> bool:
    return _bound_instance is not None and _bind_once_enabled()


def _instance_key() -> Tuple[Any, Optional[int], Optional[int]]:
    """What a look at LinuxCNC's process is about: an answer to an earlier
    instance or connection is none."""
    owner = gw_link.current_link()
    return (_bound_instance if _bound_for_good() else None, _lcnc_pid, owner.seq if owner is not None else None)


def _look_at_instance(key: Tuple[Any, Optional[int], Optional[int]]) -> Any:
    """The read alone, for check_lcnc_instance: whether the bound instance
    lives, else the pid of the LinuxCNC there is (None: none)."""
    return _session_bind.instance_for_pid(key[0][0]) == key[0] if key[0] is not None else _get_lcnc_pid()


_instance_look = SideRead("instance", _look_at_instance, refresh_s=_INSTANCE_LOOK_S)


def _on_instance_ended(where: str) -> None:
    """The bound LinuxCNC instance died or was replaced. Never re-bind:
    disconnect HAL and end the process (the launcher then returns to
    LinuxCNC's Cleanup; a standalone gateway just exits).

    From the latch on, every later call returns at once — so nothing after
    it may stop this one: the hard deadline FIRST (no I/O — Codex R370
    VM-I14), then the record, the HAL disconnect (a failure traced, never
    raised), the shutdown request, and the console line LAST through
    `_trace.console`. The 3a merge gate's install probe saw the old order
    break: the print came first, raised on the launcher's closed pipe, and
    the watch task died before the trace, the disconnect and the request."""
    if not gw_link._end_link(_arm_shutdown_deadline):
        return
    inst_pid, inst_start = _bound_instance if _bound_instance is not None else (None, None)
    _trace.emit("session.instance_ended", level="error", where=where,
                instance_pid=inst_pid, instance_start=inst_start)
    try:
        _hal_disconnect()
    except Exception as e:
        _trace.emit_exc("session.hal_disconnect_failed", e, level="error")
    _request_process_shutdown("linuxcnc instance ended")
    _trace.console(f"[SAFETY] bound LinuxCNC instance pid={inst_pid} ended ({where}) — "
                   f"this gateway will not re-bind; shutting down")


#: the writer process (command_child.py) and the binding it must find: this one's
_WRITER_PROGRAM: Tuple[str, ...] = (sys.executable, "-B", str(Path(__file__).with_name("command_child.py")),
                                    str(getattr(linuxcnc, "__file__", None)))
#: the gateway ends: no writer is started any more
_no_more_writers = False
#: the one writer whose child may live, and how many there were
_writer: Optional[CommandWriter] = None
_writer_gen = 0
#: LinuxCNC's command buffer as the writer in use found it (_command_buffer);
#: None: no writer was in use yet, nothing was sent but a way back's own E-Stop
_buffer_in_use: Optional[Tuple[Optional[str], bytes]] = None


def _writer_is(new: Optional[CommandWriter]) -> Optional[CommandWriter]:
    """… from now on `new`; returns the one before."""
    global _writer
    old, _writer = _writer, new
    return old


def _wall_start(instance: Tuple[int, int]) -> float:
    """When it started, on the clock files are dated with."""
    return time.time() - time.clock_gettime(time.CLOCK_BOOTTIME) + instance[1] / os.sysconf("SC_CLK_TCK")


def _command_buffer(ini: Optional[str], instance: Optional[Tuple[int, int]]) -> Tuple[Optional[str], bytes]:
    """Why LinuxCNC's command buffer is not proven a queue (None: it is), and
    the NML file that says so. Every process reads that file for itself as it
    connects: task as LinuxCNC started, a writer's child as it does — so it
    must be the one the INI names, both of them older than LinuxCNC (an INI
    changed since may have named another: Codex R901 MT-I423), and the same
    before and behind the child's start. Taken for granted: nobody swaps the
    FOLDER of either for another one under a LinuxCNC that runs — a rename
    shows in no file's date (Codex R902). Reads files; never raises."""
    try:
        if instance is None:
            return "which LinuxCNC runs is not known", b""
        if not ini:
            return "the INI is not known", b""
        named = gw_facts._ini_open(ini).find("EMC", "NML_FILE")
        if named and named != linuxcnc.nmlfile:
            return f"LinuxCNC's NML file is not the binding's: {named}", b""
        if any(os.path.realpath(path) != os.path.abspath(path) for path in (ini, linuxcnc.nmlfile)):
            return "its INI or NML file is reached over a link", b""      # what that named at the start shows in no date
        with open(linuxcnc.nmlfile, "rb") as f:
            text = f.read()
            dated = {"NML file": os.fstat(f.fileno()), "INI": os.stat(ini)}      # behind what was read
        for name, at in dated.items():
            if max(at.st_mtime, at.st_ctime) >= _wall_start(instance):
                return f"its {name} is younger than LinuxCNC", text
        return no_command_queue(text), text
    except Exception as e:  # noqa: BLE001 - what is not read proves nothing
        return f"{type(e).__name__}: {e}", b""


def _start_writer(instance: Optional[Tuple[int, int]]) -> CommandWriter:
    """A new writer process at this LinuxCNC. The one before is gone first:
    never two that send. Raises: there is none. Waits; under _connect_lock."""
    global _writer_gen
    _end_writer()
    if _no_more_writers:
        raise RuntimeError("the gateway ends")
    _writer_gen += 1
    new = CommandWriter(_writer_gen, _WRITER_PROGRAM, on_lost=_tells_of_the_instance().lost)
    new.start()
    _writer_is(new)
    if _no_more_writers:          # it ended while this one started, and may have looked before
        _end_writer()
        raise RuntimeError("the gateway ends")
    if (new.nmlfile, new.instance) != (linuxcnc.nmlfile, instance):
        raise RuntimeError(f"the writer process found another LinuxCNC: {new.nmlfile} {new.instance}")
    _trace.emit("lcnc.writer_started", gen=_writer_gen, pid=new.pid)
    return new


def _end_writer() -> None:
    """The writer's child ends, the order in hand first. Waits: a thread's."""
    old = _writer_is(None)
    if old is not None:
        code = old.close()
        _trace.emit("lcnc.writer_ended", gen=old.gen, pid=old.pid, code=code, why=old.lost)


def _end_writers() -> None:
    """The gateway's end: this one, and none behind it. A connect in its
    thread is waited for, a moment: its child is seen then."""
    global _no_more_writers
    _no_more_writers = True
    held = _connect_lock.acquire(timeout=1.0)
    try:
        _end_writer()
    finally:
        if held:
            _connect_lock.release()


def try_connect_lcnc() -> bool:
    """One attempt at a time (_connect_lock — the WS endpoint and the poller
    may both connect); see _try_connect_lcnc."""
    found = gw_link._link
    tells = _tells_of_the_instance()
    with _connect_lock:
        if gw_link._link is not None and gw_link._link is not found:
            return True        # another caller's, made while this one waited
        well = tells.well()
        if tells.is_lost():
            return False       # the way back has its own proofs
        return _try_connect_lcnc(well)


def _try_connect_lcnc(well: Callable[[], ContextManager[bool]],
                      proven: Optional[Callable[[CommandWriter, linuxcnc.stat], None]] = None) -> bool:
    """Attempt to connect to LinuxCNC. Returns True on success.

    `well`: published only while it says so — a writer lost meanwhile has its
    way back, and this connection is none (Codex R900 MT-I424).

    `proven`: after a writer was lost (gw_regain.py) — what must hold on the
    new channels before they are published; it raises.

    Bind-once: the first success records the instance; a later connect to a
    DIFFERENT instance is refused (and ends the process) unless rebind is
    allowed — every caller (poller, WS endpoint, boot) inherits the rule.

    The channel set is prepared in locals, checked (a poll), identified and
    bound — and only then published as THE Link, in one step (package 2b,
    VM352-02). A failure on the way publishes nothing and revokes whatever
    was published before (the old Link's channels are not this attempt's)."""
    global _lcnc_pid, _ever_connected, _bound_instance, _buffer_in_use
    if gw_link._instance_ended:
        return False  # bound instance ended: never re-bind
    tells = _tells_of_the_instance()
    found = gw_link._link               # a failing attempt revokes only the Link it found
    # The session caches (INI config, payload bounds #27, kins declaration,
    # the homing / jog switches, the parameter file's path P2.1) are cleared
    # by the publish or revoke itself, in the same step as the Link change
    # (_link_changed, Codex R360 VM-I08) — not here, where the old
    # Link was still published and a reader could refill them from it.
    if not _nml_connectable():
        # LinuxCNC's NML server is not reachable: the Link this attempt found
        # is no connection any more (Codex R359 VM-I07)
        if found is not None and gw_link._link is found:
            gw_link._revoke_link("the NML server is not reachable")
        return False
    try:
        stat = linuxcnc.stat()
        write_status = linuxcnc.stat()   # the write thread's own (Link, Codex R695 MT-I145)
        watch_status = linuxcnc.stat()   # the poller's own, for the open spindle records
        file_status = linuxcnc.stat()    # … and of the thread that writes a file (3b-3)
        err = tells.source()     # never error_channel(): err_reader.py is its only reader (F-FLOOD)
        stat.poll()  # verify it actually works
        write_status.poll()
        watch_status.poll()
        file_status.poll()
        pid = _get_lcnc_pid()
        inst = _session_bind.instance_for_pid(pid)
        if _bound_instance is None:
            if inst is None:
                # Can't identify the instance (no live linuxcncsvr found for
                # the pid, or the fake binding): connect, but stay unbound —
                # the HAL helpers will not admit an unbound gateway.
                _trace.emit("session.bind_unresolved", level="warn", pid=pid)
            else:
                _bound_instance = inst
                print(f"[VINIT] session bound to linuxcncsvr pid={inst[0]} start={inst[1]}", flush=True)
                _trace.emit("session.bound", instance_pid=inst[0], instance_start=inst[1])
        elif inst != _bound_instance and not _bound_instance_alive():
            if _bind_once_enabled():
                _arm_shutdown_deadline()   # the end is decided: the deadline before any record (Codex R370 VM-I14)
                gw_link._revoke_link("a different LinuxCNC instance")
                _trace.emit("session.instance_changed", level="error",
                            old=list(_bound_instance), new=list(inst) if inst else None)
                _on_instance_ended("reconnect saw a different instance")
                return False
            _trace.emit("session.rebind", level="warn",
                        old=list(_bound_instance), new=list(inst) if inst else None)
            print(f"[SAFETY] re-binding to a new LinuxCNC instance {inst} (WEBUI_ALLOW_REBIND)", flush=True)
            _bound_instance = inst
        # LinuxCNC's command channel is the writer process' alone
        # (the bound one's: what this look at the pid found may be nothing)
        ini = getattr(stat, "ini_filename", None) or os.environ.get("LCNC_INI_FILE")
        buffer = _command_buffer(ini, _bound_instance)
        cmd = _start_writer(_bound_instance)
        if _command_buffer(ini, _bound_instance) != buffer:
            buffer = "its NML file changed as the writer started", b""
        before = _buffer_in_use
        if proven is not None:
            if buffer[0] is not None or before not in (None, buffer):
                raise RuntimeError(buffer[0] or "its NML file is not the one the lost writer read")
            proven(cmd, stat)
        _buffer_in_use = buffer
        if gw_link._publish_link(stat, write_status, watch_status, file_status, cmd, err, pid,
                         gw_facts._first_facts(stat), well) is None:
            _buffer_in_use = before
            _end_writer()
            return False   # the bound instance ended meanwhile, or a writer was lost: nothing published
        if buffer[0] is not None:      # said while nothing is lost: LinuxCNC's restart would be the only way back
            _trace.emit("lcnc.writer_no_way_if_lost", level="warn", why=buffer[0])
        _lcnc_pid = pid
        _ever_connected = True
        # Re-arm warn-once flags so a STAT field that disappears across a
        # reconnect produces a fresh log line instead of being suppressed.
        tells.connected()
        print(f"[VINIT] try_connect_lcnc OK, pid={_lcnc_pid}", flush=True)
        return True
    except Exception as e:
        print(f"[VINIT] try_connect_lcnc FAILED: {e}", flush=True)
        if proven is not None:
            _end_writer()
            _trace.emit("lcnc.writer_not_proven", level="warn", why=str(e))
            return False          # the status goes on where it was
        if gw_link._link is found:
            gw_link._revoke_link(f"connect failed: {type(e).__name__}")
            _end_writer()
        _lcnc_pid = None
        return False


def check_lcnc_instance(seen: Any) -> bool:
    """Takes over what _look_at_instance saw: has linuxcncsvr's PID changed?
    In memory only, on the loop. Returns True if reconnect needed
    (legacy/rebind mode only — with bind-once the end of the bound instance
    shuts the gateway down and this returns False)."""
    global _lcnc_pid
    if _bound_for_good():
        if not gw_link._instance_ended and seen is False:
            _on_instance_ended("instance check")
        return False
    tells = _tells_of_the_instance()
    pid = seen
    if pid == _lcnc_pid:
        if pid is None and gw_link.current_link() is not None:
            print("[VINIT] check_lcnc_instance: PID=None but was connected, resetting", flush=True)
            gw_link._revoke_link("no LinuxCNC pid")
            tells.let_go()
            return True
        return False
    # PID changed (appeared, disappeared, or different instance)
    old_pid = _lcnc_pid
    _lcnc_pid = pid
    tells.let_go()
    tells.changed()                         # the WCS rows are seeded anew from the var file on the next poll
    if pid is None:
        _trace.console(f"[VINIT] check_lcnc_instance: PID gone (was {old_pid}), disconnecting")
        gw_link._revoke_link("the LinuxCNC pid is gone")
        _hal_disconnect()
    else:
        print(f"[VINIT] check_lcnc_instance: PID changed {old_pid} -> {pid}", flush=True)
        _trace.emit("session.rebind_legacy", level="warn", old=old_pid, new=pid)
    return True
