"""The surface scan as a run: when one began, whether it ended whole, and the map
it left handed to the compensation.

Used as `gw_scan.name`, never `from gw_scan import` (gateway_source.py)."""
import asyncio
import time
import os
import uuid
import linuxcnc
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple
import lcnc_trace as _trace
from side_read import SideRead
from serials import serial_reached
import surface_map as _surface_map
import scan_run as _scan_runs
import gw_state
import gw_link
import gw_lane


_surface_scans = 0      # finished scans: each one's file is another


# The scan → the map (surface map stage 1, surface_map.py). The scan's file is
# looked at when the interpreter comes to rest — after a scan that ended or was
# aborted, whoever started it — and once per connection; what is no complete
# scan leaves the map as it is. Whether its heights were read under the
# compensation stands in the file, point by point: nothing seen here decides it.
_SCAN_SESSION = uuid.uuid4().hex[:12]   # this gateway's life


_homings = 0                            # how often it saw the machine become homed


_was_homed: Optional[bool] = None


_scan_link: Optional[int] = None        # the connection the next three belong to


#: the file there when the connection, or the newest run, began (id): no end
#: seen since is its end, so the homing it was made under is not known.
#: ANY_SCAN: whichever is there (that look failed, or an end was missed)
_scan_there: Optional[str] = None


_scan_seen: Optional[str] = None        # the file last looked at (id)


_scan_idle: Optional[bool] = None


#: the session at the OLDEST rest the file was not looked at since; None: none.
#: Taken there, not at the look: a homing between them is a later one
_scan_owed: Optional[str] = None


#: a new, whole scan that waits for the compensation to be off: its id and session
_scan_waits: Optional[Tuple[Optional[str], str]] = None


_scan_begins = False    # a run began: which file is there is still to be asked


_scan_looks = False     # a look runs


def _map_session() -> str:
    """What a map was made under. Machine coordinates are those of ONE homing:
    under another session the part, or the machine's zero, may lie elsewhere.
    Another connection is another session: nobody watched between them."""
    lk = gw_link.current_link()
    return f"{_SCAN_SESSION}.{lk.seq if lk is not None else '-'}.{_homings}"


def _homing_sent() -> None:
    """Home went out from here. Counted at the command too: a machine that
    homes in place is unhomed for less than a status cycle."""
    global _homings, _scan_there
    _homings += 1
    if _scan_idle is False:     # nothing homes under a run: its end was missed, and the next one is another's
        _scan_there = _surface_map.ANY_SCAN


# The scan that runs now, or ran last on this connection (scan_run.py): what
# its file shows of it while it grows. A display alone: nothing is decided by it.
_scan_run: Optional[_scan_runs.ScanRun] = None


_scan_run_count = 0


#: what the newest file looked at came to (its reason is told only once)
_scan_took: Optional[_surface_map.Taken] = None


#: the looks that opened the scan's file so far, and how many of them did before
#: the newest scan's CALL: what one of those finds is of an earlier scan
_scan_look_count = 0


_scan_looks_before = 0


_scan_side: SideRead[Optional[_scan_runs.Seen]] = SideRead("scan points", lambda k: _scan_runs.read_file(k[0]), refresh_s=0.4)


def _scan_run_watch(conn: gw_link.Link, values: Mapping[str, Any]) -> Dict[str, Callable[..., None]]:
    """The hooks of a scan's CALL, in its write's thread. The file there
    before is known when it was looked at since the last run's end; no file is
    read here (the command lock is held)."""
    grid = _scan_runs.grid_of(values)
    if grid is None:
        return {}
    made: List[_scan_runs.ScanRun] = []

    def began() -> None:
        global _scan_run_count, _scan_took, _scan_looks_before
        _scan_run_count += 1
        _scan_took, _scan_looks_before = None, _scan_look_count
        looked = _scan_link == conn.seq and not _scan_looks and _scan_owed is None
        before = _scan_runs.UNKNOWN if not looked else _scan_waits[0] if _scan_waits is not None else _scan_seen
        made.append(_scan_runs.ScanRun(f"{_SCAN_SESSION}.{_scan_run_count}", conn.seq, grid, before))

    def written(serial: Optional[int]) -> None:
        global _scan_run
        run = made[0]
        run.serial, run.sent_t = serial, time.monotonic()
        _scan_run = run
    # (raised: the binding refuses an mdi unsent, and one whose end is unknown took the writer
    # along — the last number there is bounds the run in both)
    return {"began": began, "written": written, "raised": lambda _e: written(gw_link._cmd_serial(conn.cmd))}


def _scan_run_step(polled_at: float, polled_link: Optional[gw_link.Link]) -> None:
    """Once per status cycle, before _scan_step."""
    global _scan_run, _scan_owed
    run, lk, ini = _scan_run, gw_link.current_link(), getattr(gw_link._stat_now(), "ini_filename", None)
    if run is None:
        return
    if lk is None or lk.seq != run.link:
        _scan_run = None        # nobody saw how it went on
        return
    if (run.state == "running" and polled_link is lk and polled_at > run.sent_t
            and serial_reached(gw_link.safe_get("echo_serial_number", None), run.serial)
            and gw_link.safe_get("interp_state", None) == linuxcnc.INTERP_IDLE
            and gw_link.safe_get("state", None) in (linuxcnc.RCS_DONE, linuxcnc.RCS_ERROR)):
        # what became of it is said by a look of AFTER its rest: one still
        # running, or done, may have found the scan before it, or half of this one
        run.rests(_scan_look_count)
        if _scan_owed is None:
            _scan_owed = _map_session()
    if run.open and ini:
        # the scan it came to is in the key: what was read before that is known
        # is a point short of it, not another scan's file (Codex R830 MT-I333)
        got = gw_state._look(_scan_side, (os.path.dirname(ini), run.n, run.result.scan_id if run.result else None))
        if got.ready:
            run.look(got.value, time.monotonic())


def _scan_run_took(got: _surface_map.Taken, look: int) -> None:
    """What the look number `look` came to."""
    global _scan_took
    if look <= _scan_looks_before:
        return
    if _scan_took is None or got.scan_id != _scan_took.scan_id or got.made or got.why:
        _scan_took = got
    run = _scan_run
    if run is not None and _scan_link == run.link:
        run.taken(_scan_took, look)


def _scan_step(idle: bool, homed: Optional[bool]) -> None:
    """Once per status cycle."""
    global _was_homed, _scan_idle, _scan_owed, _scan_begins, _scan_looks
    if homed is True and _was_homed is not True:    # not read is not seen: it may have been homed there
        _homing_sent()
    _was_homed = homed
    if idle and _scan_idle is False and _scan_owed is None:
        _scan_owed = _map_session()
    if not idle and _scan_idle is not False:
        _scan_begins = True
    _scan_idle = idle
    lk, ini = gw_link.current_link(), getattr(gw_link._stat_now(), "ini_filename", None)
    if lk is None or not ini or _scan_looks:
        return
    if not (_scan_link != lk.seq or _scan_begins or (idle and (_scan_owed is not None or (
            _scan_waits is not None and _comp_is_off())))):
        return
    _scan_looks = True
    gw_state.register_bg_task(asyncio.create_task(_look_at_scan(lk, os.path.dirname(ini), idle)))


async def _look_at_scan(lk: gw_link.Link, folder: str, idle: bool) -> None:
    global _scan_link, _scan_there, _scan_seen, _scan_owed, _scan_waits, _scan_begins, _scan_looks, _scan_look_count
    silent, look = True, 0
    try:
        if _scan_link != lk.seq:
            _scan_link, _scan_seen, _scan_waits, _scan_owed, _scan_begins = lk.seq, None, None, None, True
        # (an end not looked at yet: the file is judged by the run before this one)
        begins, _scan_begins = _scan_begins and _scan_owed is None, False
        if begins:
            _scan_there = _surface_map.ANY_SCAN
            there = await asyncio.to_thread(_surface_map.scan_id_in, folder)
            # a scan that waits keeps the session of its own end
            _scan_there = None if _scan_waits is not None and there == _scan_waits[0] else there
            if not idle:
                return      # … and looked into at the next rest
        # the oldest of the rests it may be from: which one made it is not known
        owed, waited = _scan_owed, _scan_waits
        _scan_owed = None
        look = _scan_look_count = _scan_look_count + 1      # with the owed one taken: an end owed from here on gets a look of its own
        session = waited[1] if waited is not None else owed if owed is not None else ""
        silent = waited is None and owed is None
        unit = gw_link.safe_get("linear_units", None)
        if not unit:
            raise RuntimeError("machine unit not read")
        got = await asyncio.to_thread(_surface_map.take_scan, folder, float(unit), session, _scan_seen, time.time(),
                                      there=_scan_there, hold=not _comp_is_off())
        if got.waits:
            _scan_waits = got.scan_id, "" if got.found else session
            return
        _scan_seen, _scan_waits = got.scan_id, None
        _scan_run_took(got, look)
        silent = silent or got.found      # nobody just scanned
        if _scan_there == _surface_map.ANY_SCAN:
            _scan_there = got.scan_id
        if got.made:
            _trace.emit("surface.map_made", points=got.made, scan=got.scan_id)
            gw_state._err_notes.message(f"Surface scan complete — {got.made} points")
            _surface_scan_ended()
        elif got.why:
            _trace.emit("surface.scan_refused", level="warn", why=got.why, scan=got.scan_id, found=got.found)
            if not silent:
                gw_state._err_notes.error(got.why)
    except Exception as e:  # noqa: BLE001 - named; the map stands as it was
        _scan_there = _surface_map.ANY_SCAN     # its rest is over: a later look no longer knows whose it was
        _trace.emit_exc("surface.scan_look_failed", e)
        _scan_run_took(_surface_map.Taken(_surface_map.ANY_SCAN, why="Surface scan not read — map unchanged"), look)
        if not silent:
            gw_state._err_notes.error("Surface scan not read — map unchanged")
    finally:
        _scan_looks = False


def _surface_scan_ended() -> None:
    """There is a new map: it is read for the clients, and — whatever becomes
    of that — the compensation hears of it."""
    global _surface_scans
    _surface_scans += 1
    gw_state._bulk.surface_is_another()
    # the scan's own connection, taken before anything waits (stage 3a)
    gw_state.register_bg_task(asyncio.create_task(_comp_reload(gw_link.current_link())))


async def _comp_reload(scan_lk: Optional[gw_link.Link]) -> None:
    """compensation.py told to load the file. It may not be loaded in all configs."""
    try:
        with gw_state._follow_up("comp_reload", scan_lk, gw_lane._CALL_COMP_RELOAD):
            why_reload = gw_state._write_refusal(gw_lane._CALL_COMP_RELOAD)
        if why_reload:
            raise gw_state._WriteRefused(why_reload)
        gw_state._note_write()   # the reload bump is a HAL write (Q-F16-1 v3.1 A)
        await gw_state._reader_request("set_p", pin="compensation.reload-req", value=str(int(time.time())))
    except Exception as e:
        _trace.emit("comp.reload_req_failed", level="warn",
                    exc=type(e).__name__, msg=str(e),
                    hint="compensation.py not loaded?")
    finally:
        gw_state._note_write()   # …and from the write's end (Codex R653 MT-I119)


def _comp_is_off() -> bool:
    """Z takes no map and no ON is on its way: another map may lie there now.
    Not read is not off."""
    snap = gw_state._reader_fresh_snapshot()
    return (gw_state._comp_open is None and gw_state._comp_owed is None and snap is not None
            and snap.get("z_eoffset_enable") is False and snap.get("comp_map_on") == 0)
