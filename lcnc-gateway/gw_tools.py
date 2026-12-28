"""The tools: the table LinuxCNC reads and the library beside it — reading both as
one state, writing an edit and proving that LinuxCNC took it, telling the pages
what changed, and the confirmation of a tool change.

Used as `gw_tools.name`, never `from gw_tools import` (gateway_source.py)."""
import asyncio
import time
import os
import copy
import itertools
import contextvars
import threading
from pathlib import Path
import linuxcnc
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple, Union
from fastapi import HTTPException
import lcnc_trace as _trace
from side_read import SideRead
from tool_table import parse_tool_table, parse_tool_table_bytes, tool_table_bytes, write_tool_table, ToolTableUnreadable, ToolTableUnwritable, _merge_tool_data, FORM_PAYLOAD_FIELDS, tool_visual_metadata, tool_row_conflict
from tool_store import ToolLibraryStore, ToolLibraryUnreadable
import tool_proof as _tool_proof_mod
from tool_proof import scan_table as _tool_scan, compare as _tool_compare, changed_while_read as _tool_changed, edit_basis_refusal as _tool_edit_refusal, EDIT_CHANGED as _TOOL_EDIT_CHANGED, load_refusal as _tool_load_refusal_of, LoadRead as _ToolLoadJudged, load_differences as _tool_load_differences, memory_rev as _tool_memory_rev, content_rev as _tool_content_rev, CHANGED as _TOOL_CHANGED_WHILE_READ, LOAD_TABLE_UNREAD as _TOOL_LOAD_TABLE_UNREAD
from tool_refresh import metadata_refresh_revision, plan_metadata_refresh
import gw_facts
import gw_state
import gw_link
import gw_instance
import gw_start
import gw_lane
import gw_sources


# A tool_meta read that failed or answered from the library's fallback is
# asked again after this long (Codex R653 MT-I118): each retry is a booking
# frame, so not every tick.
_TOOL_META_RETRY_S = 5.0


#: so long a frame waits for the geometry of a tool just selected (a page would
#: draw the plain cylinder for one frame), once: then it goes without
_TOOL_META_FIRST_S = 0.05


#: bumped at a gateway table write job's end (LinuxCNC shows it), by the file
#: watch and the metadata refresh; per-client trackers in status_loop send a
#: `tool_table_changed` ping so other clients refetch
_tool_table_version: int = int(time.time())


_table_time_side: SideRead[Optional[float]] = SideRead("tool table time", gw_state._file_time, refresh_s=0.1)


def _tool_table_time(tlo_meta: Any) -> Optional[float]:
    """The tool table's time; None: unreadable, or not looked at since the
    publication it is compared with."""
    asked = ((tlo_meta or {}).get("table_path"), gw_state._bulk.preview_version)
    return gw_state._look(_table_time_side, asked).value


# ---- Tool Table ----
TOOL_LIBRARY_PATH = gw_facts.BASE_DIR / "tool_library.json"


# Raised on every tool-metadata change (a library write, the metadata
# refresh): each connection resends `tool_meta` until its own mark holds
# the version (Q-F16-1 v3.2 §4 — a shared flag was cleared by the first
# connection that read it, Codex R651 MT651-01).
_tool_meta_version = 0


def _tool_table_changed() -> None:
    """Every client reads the table again."""
    global _tool_table_version
    _tool_table_version += 1


def _tool_library_changed() -> None:
    """What was built from the tool library is built anew."""
    global _tool_meta_version
    _tool_meta_version += 1


#: the bound of the post-write wait — COOPERATIVE: checked between
#: STAT.tool_table calls (each in a thread); one call can wait on the mmap's entry
#: mutex with the GIL held (tooldata_mmap.cc: 10 s per entry before it goes
#: on without it — an existing exposure the status loop shares), so this is
#: no hard 2 s and no instant-cancel guarantee (Codex R465)
TOOL_RELOAD_WAIT_S = 2.0


TOOL_RELOAD_POLL_S = 0.01


#: a read's attempts (rule R) and their spacing — an io save's window is
#: microseconds; after a gateway write the job made the first attempt hold
TOOL_READ_ATTEMPTS = 3


TOOL_READ_RETRY_S = 0.02


@dataclass
class _ToolLoad:
    """A load REQUESTED of the file as it stands (TF-2) and what was observed
    of it afterwards: values only, never that LinuxCNC took the request (plan
    v3 §1.4: a dropped one and a foreign write of the same values look the
    same)."""
    rev: str                        # the sha256 of the file's bytes the request was admitted on
    basis: str                      # the read it was admitted on: "partial" / "complete"
    values: Optional[str] = None    # "shown" / "not shown"; None: still observed
    why: Optional[str] = None       # not shown: in time / file changed / controller changed / superseded / unknown


@dataclass
class _ToolWriteJob:
    """One gateway write of tool.tbl — its file IS replaced — and what came
    of the rest: the reload, the wait for LinuxCNC to show it, the metadata.
    All of it is the write's own owner's (Codex R471 MT-I41)."""
    seq: int
    scan: Any                       # tool_proof.scan_table of the bytes written
    owner: gw_sources._ToolOwner             # the Link, instance, configuration and table it belongs to
    task: Optional[asyncio.Task] = None
    # the reload's outcome: confirmed / unconfirmed / not checked / superseded / controller changed /
    # reload not sent / reload failed (the NML write raised: its effect is unknown) / failed (the wait) / cancelled
    outcome: Optional[str] = None
    metadata: Optional[str] = None  # None: saved; else what came of it ("not saved")
    preempted: bool = False         # the writing client's wait was cut while its section still ran
    load: Optional["_ToolLoad"] = None  # a LOAD REQUEST (TF-2): no file was written

    @property
    def link(self) -> Optional[gw_link.Link]:
        return self.owner.link

    @property
    def scope(self) -> Optional[str]:
        return self.owner.scope


_tool_write_seq = 0


#: the NEWEST write's job (its `outcome` None: LinuxCNC's load still awaited)
_tool_write_job: Optional[_ToolWriteJob] = None


def _book_tool_write(**what: Any) -> _ToolWriteJob:
    """The newest write's (or load's) job, under the next number."""
    global _tool_write_seq, _tool_write_job
    _tool_write_seq += 1
    _tool_write_job = job = _ToolWriteJob(seq=_tool_write_seq, **what)
    return job


#: the post-write jobs of the command running in this context (handle_command
#: waits for them once _cmd_lock is released — the editing client's reply
#: follows LinuxCNC's load of its write)
_tool_jobs_of_command: contextvars.ContextVar[Optional[List[_ToolWriteJob]]] = \
    contextvars.ContextVar("_tool_jobs_of_command", default=None)


def _stat_tool_table(owner: Optional[gw_link.Link] = None) -> Optional[tuple]:
    """STAT.tool_table as read NOW (it reads the mmap live — no poll), or
    None when it cannot be read (no Link, the binding's error); an EMPTY
    tuple (binding not initialised) is passed on as read — rule R calls both
    "controller not read", never "no tools"."""
    try:
        s = owner.stat if owner is not None else gw_link._stat_now()
        if s is None:
            return None
        return tuple(s.tool_table)
    except (AttributeError, TypeError, linuxcnc.error, gw_link.NotConnected) as e:
        _trace.emit("tools.stat_table_unread", level="warn", exc=type(e).__name__, msg=str(e))
        return None


def _tool_owner() -> gw_sources._ToolOwner:
    """The owner NOW: the command's Link (current_link: none when its pin is
    no longer the published one — refusal() then says so). It may open the
    INI: a coroutine asks beside the event loop (_beside)."""
    return gw_sources._ToolOwner(link=gw_link.current_link(), instance=gw_instance._bound_instance, ini_key=gw_facts._current_ini_path(),
                      table=gw_sources.get_tool_tbl_path(), scope=gw_sources._tool_table_scope())


def _read_table_bytes(tbl_path: str) -> Tuple[bytes, bool, float]:
    """The file's bytes from one fd (fstat, read, fstat, then the path's
    stat): (bytes, the three signatures agree — else it changed under the
    read —, when it was last modified). OSError propagates."""
    with open(tbl_path, "rb") as f:
        st0 = os.fstat(f.fileno())
        data = f.read()
        st1 = os.fstat(f.fileno())
    st2 = os.stat(tbl_path)

    def sig(st: os.stat_result) -> Tuple[int, int, int, int]:
        return (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
    return data, sig(st0) == sig(st1) == sig(st2), st1.st_mtime


def _owner_tool_table(owner: gw_sources._ToolOwner) -> Optional[tuple]:
    """STAT.tool_table of the OWNER's Link — never of one published since."""
    return None if owner.link is None else _stat_tool_table(owner.link)


def _spindle_tool(conn: Optional[gw_link.Link]) -> Optional[int]:
    """The tool in the spindle (0: none) as `conn`'s status polled NOW says
    it, or None (no Link, a failed poll, no such field)."""
    if conn is None:
        return None
    try:
        conn.stat.poll()
        raw = getattr(conn.stat, "tool_in_spindle", None)
        return int(raw) if raw is not None else None
    except (AttributeError, ValueError, TypeError, linuxcnc.error) as e:
        _trace.emit("tools.current_tool_poll_failed", level="warn",
                    exc=type(e).__name__, msg=str(e))
        return None


def _tool_files_attempt(tbl_path: str, scope: Optional[str],
                        owner: Optional[gw_sources._ToolOwner] = None) -> Tuple[bytes, Any, Dict[str, Any]]:
    """ONE attempt of rule R, in ONE thread: the file's bytes from one fd
    (_read_table_bytes — differing signatures: the file changed under the
    read, nothing is proven), THEN STAT.tool_table — the `owner`'s, else the
    command's — (during an io save the memory already holds the new values,
    so a memory read after the bytes never pairs a torn prefix with an older
    memory it would match), then the comparison. (data, scan, proof). OSError
    propagates (the file not read)."""
    data, same, _mtime = _read_table_bytes(tbl_path)
    scan = _tool_scan(data)
    if not same:
        return data, scan, _tool_changed(scan)
    if scope is not None:
        return data, scan, _tool_compare(scan, None, scope)
    return data, scan, _tool_compare(scan, _stat_tool_table() if owner is None else _owner_tool_table(owner), scope)


#: the tool table file is not what this write put there any more
TOOL_RELOAD_FILE_CHANGED = "Tool table file changed again — load it in LinuxCNC"


async def _reload_tool_table(data: bytes, owner: gw_sources._ToolOwner) -> _ToolWriteJob:
    """Ask the write's OWN controller to load the table just written (`data`,
    its bytes) and book the write's JOB (not started: _finish_tool_write
    starts it once the metadata are written too). The file IS replaced, so
    this never raises: a reload that did not happen is the job's outcome
    (Codex R471 MT-I42). Only the owner's Link is ever asked (MT-I41), judged
    in the write's thread right before the NML write: a Link, an instance or
    a configuration that is no longer the gateway's — or no connection —
    ends it as "reload not sent", nothing reached a controller, and nothing
    is sent again after a reconnect; a write that raised once it had begun
    is "reload failed": whether LinuxCNC took it is unknown, the next read
    of the table says what it holds. The file's signature after OUR write
    becomes the watch's baseline (P4-2: the watch does not count our own
    write a second time) — under the owner's name, and only while the
    gateway still is the owner's. Inside a writer section (under _cmd_lock).

    A follow-up of the replaced file (admission package stage 3a): it goes
    out whoever disarmed meanwhile — the file and the controller would part
    otherwise —, once, and only for the bytes this write put there: the file
    is read again before it, between two questions to the owner — the second
    one the write's last (Codex R697 MT697-03). LinuxCNC opens the file itself
    after that; a change in between it alone sees. The command lock is LENT
    for that read: a disk that hangs holds up every other command, no stop
    (R704 MT-I162)."""
    outcome: Optional[str] = None
    began: List[bool] = []

    def file_changed() -> Optional[str]:
        try:
            now, same, _mtime = _read_table_bytes(owner.table or "")
        except OSError as e:
            return f"Tool table not read — {e.strerror or type(e).__name__}"
        return None if same and now == data else TOOL_RELOAD_FILE_CHANGED
    try:
        if owner.link is None:
            raise gw_link.NotConnected()
        with gw_state._follow_up("tool_table_reload", owner.link, ("load_tool_table",)):
            why = owner.refusal()
            if why is None:
                why = await gw_state._beside(file_changed)
            if why:
                raise gw_state._WriteRefused(why)
            await gw_lane._cmd_blocking(owner.link, gw_link.op(linuxcnc.command.load_tool_table), wait=None,
                                admit=owner.refusal, began=lambda: began.append(True))
    except Exception as e:  # noqa: BLE001 — named: the table is written, its reload alone did not happen
        tried = began and not isinstance(e, gw_lane._NotSent)
        outcome = "reload failed" if tried else "reload not sent"
        _trace.emit("tools.reload_failed" if tried else "tools.reload_not_sent", level="warn",
                    seq=_tool_write_seq + 1, exc=type(e).__name__, msg=str(e))
    if owner.table:
        try:
            sig = await gw_state._beside(_tool_table_file_sig, owner.table, owner)
        except Exception as e:  # noqa: BLE001 — named; the watch then counts our write too: one ping more
            sig = None
            _trace.emit_exc("tools.watch_baseline_failed", e)
        if sig is not None and owner.refusal() is None:
            _tool_table_watch["sig"] = sig
    return _book_tool_write(scan=_tool_scan(data), owner=owner, outcome=outcome)


async def _finish_tool_write(data: bytes, library: dict, owner: gw_sources._ToolOwner) -> _ToolWriteJob:
    """The rest of a tool-table write whose file IS replaced — a state of its
    own, never an error of the write (Codex R471 MT-I42): the reload on the
    owner's controller, then the metadata prepared before the write, under
    the owner's configuration, WHATEVER came of the reload, then the job's
    start. A metadata write that fails is the job's `metadata` ("not saved";
    the table stays written, nothing is put back — atomic_write_bytes
    replaced nothing). The job starts last: its end is the version ping, and
    a client that reads on it finds the table AND its metadata. Inside a
    writer section, whose end this is."""
    job = await _reload_tool_table(data, owner)
    try:
        await gw_state._beside(save_tool_library, library, ini_key=owner.ini_key)
    except Exception as e:  # noqa: BLE001 — named: the table is written, its metadata alone are not
        job.metadata = "not saved"
        _trace.emit_exc("tools.metadata_not_saved", e, seq=job.seq, ini_key=owner.ini_key)
    job.task = gw_state.register_bg_task(asyncio.ensure_future(_confirm_tool_write(job)))
    jobs = _tool_jobs_of_command.get()
    if jobs is not None:
        jobs.append(job)
    return job


def _tool_job_compare(job: _ToolWriteJob) -> Dict[str, Any]:
    """Rule R of a job's written bytes against its controller's table NOW."""
    return _tool_compare(job.scan, _stat_tool_table(job.link), None)


async def _confirm_tool_write(job: _ToolWriteJob) -> None:
    """The write job's wait: STAT.tool_table every TOOL_RELOAD_POLL_S until
    rule R finds the WRITTEN bytes complete against it (LinuxCNC loaded
    them), at most TOOL_RELOAD_WAIT_S (cooperative — see there). Bound to
    its write, judged again after EACH comparison (a thread: a newer write or
    another controller can come meanwhile): a newer write job ends it and it
    publishes nothing; another controller — the write's owner no longer the
    gateway's (Link, instance, configuration) — ends it unproven. It never
    writes, reloads or replays a table, and it never raises: the write is
    committed, a wait that fails (traced) answers no error for it. Its end —
    confirmed, unconfirmed (traced with what differs), not checkable (a
    random changer, a tool database), no reload (its outcome is named
    already), another controller, a failure or a cancel — bumps the version
    once while it is the newest job: every client reads the table again (the
    ping claims no state)."""
    t0 = time.monotonic()
    proof: Optional[Dict[str, Any]] = None
    try:
        if job.outcome is not None:     # no reload to wait for (_reload_tool_table named it)
            return
        if job.scope is not None:
            job.outcome = "not checked"
            return
        deadline = t0 + TOOL_RELOAD_WAIT_S
        while True:
            # the STAT read and the comparison off the loop: a table of
            # 1000 tools is a few ms of Python per poll (the GIL is shared —
            # the loop gets its switch interval, never a whole poll's stall)
            proof = await asyncio.to_thread(_tool_job_compare, job)
            if job.seq != _tool_write_seq:
                job.outcome = "superseded"
                return
            if job.owner.refusal() is not None:
                job.outcome = "controller changed"
                _trace.emit("tools.reload_controller_changed", level="warn", seq=job.seq)
                return
            if proof["state"] == "complete":
                job.outcome = "confirmed"
                return
            if time.monotonic() >= deadline:
                job.outcome = "unconfirmed"
                _trace.emit("tools.reload_unconfirmed", level="warn", seq=job.seq,
                            ms=round((time.monotonic() - t0) * 1000), why=proof["why"],
                            differs=[d["T"] for d in proof["differs"]][:20], missing=proof["missing"][:20],
                            extra=proof["extra"][:20])
                return
            await asyncio.sleep(TOOL_RELOAD_POLL_S)
    except Exception as e:  # noqa: BLE001 — named: the write is committed, its wait alone failed
        job.outcome = "failed"
        _trace.emit_exc("tools.reload_wait_failed", e, seq=job.seq)
    finally:
        if job.outcome is None:
            job.outcome = "cancelled"
        if job.outcome != "superseded" and job.seq == _tool_write_seq:
            _tool_table_changed()
        if job.outcome == "confirmed":
            _trace.emit("tools.reload_confirmed", seq=job.seq, ms=round((time.monotonic() - t0) * 1000))


def _tool_write_outcome(job: _ToolWriteJob) -> Dict[str, Any]:
    """What a reply to a WRITTEN table says of the rest — the WS edits' and
    the import's one source: `reload`, the outcome's name ("not awaited": its
    wait was cut), and `metadata` only when the metadata were not saved. A
    load request's reply is _tool_load_outcome."""
    if job.load is not None:
        return _tool_load_outcome(job.load)
    out: Dict[str, Any] = {"reload": job.outcome or "not awaited"}
    if job.metadata is not None:
        out["metadata"] = job.metadata
    return out


async def _after_tool_write(job: _ToolWriteJob, reply: Dict[str, Any]) -> Dict[str, Any]:
    """A committed table write's reply, once LinuxCNC shows the write — run
    AFTER _cmd_lock is released (handle_command): it holds no lock, so no
    stop waits for it but the writing client's own queued commands (its
    worker is FIFO; an abort / E-Stop preempts it). The wait is the job's;
    a preemption here — or before, while the write's section still ran
    (`preempted`) — ends only this client's wait: the write is committed and
    its job goes on, so the reply stays the write's `ok`, naming that
    LinuxCNC's load was not awaited ("Preempted by abort" for a written table
    would tell the operator it may not be)."""
    task = job.task
    # a load request on a `complete` basis: the values matched before it, so a
    # wait adds nothing — the reply goes at once, its job runs on to the bound
    waited = job.load is None or job.load.basis != "complete"
    if task is not None and waited and not job.preempted:
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            _preempted_tool_wait(job)
    return {**reply, **_tool_write_outcome(job)}


def _preempted_tool_wait(job: _ToolWriteJob) -> None:
    """A cancel (abort, E-Stop, a disconnect) reached a client whose table IS
    written: it ends the client's wait and goes no further."""
    job.preempted = True
    me = asyncio.current_task()
    while me is not None and me.cancelling():
        me.uncancel()
    _trace.emit("tools.reload_wait_cancelled", level="warn", seq=job.seq)


TOOL_LOAD_OTHER = "Another LinuxCNC or table file — check again"


TOOL_LOAD_FILE_CHANGED = "The file changed — check again"


TOOL_LOAD_MEMORY_CHANGED = "LinuxCNC's table changed — check again"


TOOL_LOAD_REMOVED_CHANGED = "Removed tools not confirmed — check again"


TOOL_LOAD_PREEMPTED = "Preempted — nothing requested"


@dataclass(frozen=True)
class _ToolLoadRead:
    """One attempt for a load: the bytes, then LinuxCNC's table and spindle
    tool of the owner's Link (`table` None: not read, or no rule R)."""
    data: bytes
    saved_at: float
    scan: Any
    proof: Dict[str, Any]
    table: Optional[tuple]
    spindle: Optional[int]

    @property
    def rev(self) -> str:
        return _tool_content_rev(self.data)

    @property
    def memory(self) -> Optional[str]:
        return _tool_memory_rev(self.table, self.spindle)


def _tool_load_awaited() -> bool:
    """Is the newest write's or load's job still observed?"""
    job = _tool_write_job
    return job is not None and job.outcome is None


def _tool_load_words(data: bytes, scan: Any, proof: Dict[str, Any], spindle: Optional[int]) -> Optional[str]:
    """Why LinuxCNC is not asked to load the file as read (tool_proof.
    load_refusal — ONE function for the preview, the read and the commit)."""
    return _tool_load_refusal_of(_ToolLoadJudged(data, scan, proof, spindle, _tool_load_awaited()))


def _link_name(conn: Optional[gw_link.Link]) -> Optional[str]:
    """A Link's name on the wire: this gateway's run and the Link's number."""
    return None if conn is None else f"{gw_state._TRIP_EPOCH}.{conn.seq}"


def _tool_load_owner(owner: gw_sources._ToolOwner) -> Dict[str, Optional[str]]:
    """What a comparison is of, and a request must still be of."""
    name = _tool_table_name(owner.table, owner.instance) if owner.table else {"path": None, "instance": None}
    return {"path": name["path"], "instance": name["instance"], "ini": owner.ini_key, "link": _link_name(owner.link)}


def _tool_load_read(owner: gw_sources._ToolOwner) -> _ToolLoadRead:
    """ONE attempt, in ONE thread: the file, then the owner's STAT (polled
    here for its spindle tool). OSError propagates."""
    data, same, saved_at = _read_table_bytes(owner.table or "")
    return _tool_load_against(owner, data, same, saved_at, None)


def _tool_load_against(owner: gw_sources._ToolOwner, data: bytes, same: bool, saved_at: float,
                       polled: Optional[Any]) -> _ToolLoadRead:
    """The file's bytes as read against LinuxCNC's table NOW and its spindle
    tool: `polled` the status the caller has just polled (its
    tool_in_spindle, never a poll of its own), else the owner's Link polled
    here."""
    scan = _tool_scan(data)
    table = _owner_tool_table(owner) if owner.scope is None else None
    proof = _tool_compare(scan, table, owner.scope) if same else _tool_changed(scan)
    if polled is None:
        spindle = _spindle_tool(owner.link)
    else:
        raw = getattr(polled, "tool_in_spindle", None)
        spindle = raw if type(raw) is int else None
    return _ToolLoadRead(data, saved_at, scan, proof, table, spindle)


def _tool_load_preview(owner: gw_sources._ToolOwner) -> Dict[str, Any]:
    """The preview's reply but its owner's last word (in a thread)."""
    read = _tool_load_read(owner)
    refusal = _tool_load_words(read.data, read.scan, read.proof, read.spindle)
    reply: Dict[str, Any] = {"ok": True, "refusal": refusal, "base": None, "basis": read.proof["state"],
                             "saved_at": read.saved_at, "spindle": read.spindle}
    if refusal is not None:
        return reply
    names = {row["T"]: row["remark"] for row in read.scan[0]}
    try:
        library = load_tool_library(strict=True, ini_key=owner.ini_key)
        names.update({int(t): m["description"] for t, m in library.items()
                      if t.isdecimal() and isinstance(m, dict) and m.get("description")})
    except ToolLibraryUnreadable as e:      # the names alone are missing: the load touches no library
        _trace.emit("tools.library_unread", level="warn", msg=str(e))
    differences = _tool_load_differences(read.scan, read.table or (), read.proof, names)
    off = bool(differences["removed"]) and not _tool_proof_mod.REMOVAL_ALLOWED
    reply.update(base={**_tool_load_owner(owner), "rev": read.rev, "memory": read.memory},
                 removal_refusal=_tool_proof_mod.REMOVAL_OFF if off else None, **differences)
    return reply


async def _preview_tool_load() -> Dict[str, Any]:
    """tool_table_preview: what a load of the file would change in LinuxCNC's
    table, or why it is not asked — a read (it sends nothing). Its owner
    (Link, instance, configuration) is judged last: a change on the way
    discards the result."""
    owner = await gw_state._beside(_tool_owner)
    if not owner.table:
        return {"ok": False, "error": "Tool table path not available"}
    try:
        reply = await gw_state._beside(_tool_load_preview, owner)
    except OSError as e:
        _trace.emit("tools.table_unread", level="warn", tbl_path=owner.table, exc=type(e).__name__, msg=str(e))
        return {"ok": False, "error": f"Tool table not read — {e.strerror or type(e).__name__}"}
    why = owner.refusal()
    return {"ok": False, "error": why} if why else reply


def _tool_load_commit(owner: gw_sources._ToolOwner, base: Dict[str, Any], removed: List[int], data: bytes, same: bool,
                      saved_at: float, polled: Any, got: List[_ToolLoadRead]) -> Optional[str]:
    """The comparison again, inside the LAST admission (Codex R491 MT-I47):
    the file's bytes this commit read, against LinuxCNC's table read right
    after that admission's own poll and the spindle tool OF that poll — the
    one controller state the standstill, the prepared tool and the
    interpreter were judged on too, never one read before it. Both sides
    still what the operator was shown, the file still one LinuxCNC may be
    asked to load, the tools it removes exactly the confirmed ones. Why not,
    else None and the read in `got`."""
    read = _tool_load_against(owner, data, same, saved_at, polled)
    memory = read.memory
    if memory is not None and memory != base["memory"]:     # (an unread side is no change: load_refusal names it)
        return TOOL_LOAD_MEMORY_CHANGED
    why = _tool_load_words(read.data, read.scan, read.proof, read.spindle)
    if why:
        return why
    if memory is None:
        return _TOOL_LOAD_TABLE_UNREAD
    if sorted(removed) != read.proof["missing"]:
        return TOOL_LOAD_REMOVED_CHANGED
    if removed and not _tool_proof_mod.REMOVAL_ALLOWED:
        return _tool_proof_mod.REMOVAL_OFF
    got.append(read)
    return None


async def _send_tool_load(base: Dict[str, Any], removed: List[int], conn_key) -> Dict[str, Any]:
    """tool_table_load: ask LinuxCNC once to load its tool table file. The
    caller holds _cmd_lock (handle_command). Everything that decides it runs
    in the write's own thread right before the NML write (_cmd_blocking's
    `admit`) but the file's read, which comes right before it with the lock's
    door open (3b-3: no stop waits for a disk; LinuxCNC opens the file itself
    after the write — a change in between it alone sees, as at a reload):
    the shared tool-table admission first (no reads for a writer
    already refused), ONE read of the file's bytes (their revision), then the
    admission once more with those bytes — standstill and a prepared tool
    (tool guard) — and, on ITS poll, the comparison again (_tool_load_commit:
    one controller state decides it all, Codex R491 MT-I47), whose last word
    is the writer, the owner and the claims, from memory alone (MT-I35);
    _cmd_blocking then checks the Link.
    An abort before the write began sends nothing; from the begin on the
    request is booked as a JOB (the next `seq`) whatever cancels the client,
    and the reply says it was requested. A refusal raises _WriteRefused (the
    bounded reply), traced."""
    owner = await gw_state._beside(_tool_owner)
    if owner.link is None or _tool_load_owner(owner) != {k: base[k] for k in ("path", "instance", "ini", "link")}:
        _trace.emit("tools.load_refused", level="warn", reason=TOOL_LOAD_OTHER)
        return {"ok": False, "error": TOOL_LOAD_OTHER}
    conn = owner.link
    got: List[_ToolLoadRead] = []
    jobs: List[_ToolWriteJob] = []
    preempted = threading.Event()
    file: Tuple[bytes, bool, float] = (b"", False, 0.0)

    def before_the_read() -> Optional[str]:
        return gw_sources._write_admission_refusal(conn_key, tool_table=True, owner=owner)

    def read_it() -> Union[str, Tuple[bytes, bool, float]]:
        try:
            read = _read_table_bytes(owner.table or "")
        except OSError as e:
            _trace.emit("tools.table_unread", level="warn", tbl_path=owner.table, exc=type(e).__name__, msg=str(e))
            return f"Tool table not read — {e.strerror or type(e).__name__}"
        return read if _tool_content_rev(read[0]) == base["rev"] else TOOL_LOAD_FILE_CHANGED

    def admit() -> Optional[str]:
        # its image is taken here, AFTER the file's read (R491 MT-I47)
        data, same, saved_at = file
        got.clear()
        why = gw_sources._write_admission_refusal(
            conn_key, tool_table=True, owner=owner, load=data,
            controller=lambda polled: _tool_load_commit(owner, base, removed, data, same, saved_at, polled, got))
        return why or (TOOL_LOAD_PREEMPTED if preempted.is_set() else None)

    async def section() -> None:
        nonlocal file
        began: List[bool] = []
        unclear: Optional[str] = None
        try:
            why = await gw_link._in_write_status(conn, before_the_read)
            read_now = why or await gw_state._beside(read_it)
            if isinstance(read_now, str):
                raise gw_state._WriteRefused(read_now)
            file = read_now
            await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.load_tool_table), wait=None, admit=admit,
                                began=lambda: began.append(True))
        except Exception as e:  # noqa: BLE001 — before its begin: refused; after it: whether it reached LinuxCNC is unknown
            if not began or isinstance(e, gw_lane._NotSent):
                _trace.emit("tools.load_refused", level="warn", reason=str(e), exc=type(e).__name__)
                raise
            unclear = f"{type(e).__name__}: {e}"
        read = got[0]
        job = _book_tool_write(scan=read.scan, owner=owner,
                               load=_ToolLoad(rev=read.rev, basis=read.proof["state"],
                                              why="unknown" if unclear else None))
        jobs.append(job)
        _trace.emit("tools.load_requested", level="warn" if unclear else "info", seq=job.seq, rev=read.rev,
                    basis=read.proof["state"], changed=len(read.proof["differs"]), added=len(read.proof["extra"]),
                    removed_count=len(removed), removed=sorted(removed)[:20], unclear=unclear)
        job.task = gw_state.register_bg_task(asyncio.ensure_future(_observe_tool_load(job)))
        mine = _tool_jobs_of_command.get()
        if mine is not None:
            mine.append(job)
    try:
        await gw_sources._section(section(), on_cancel=preempted.set)
    except asyncio.CancelledError:
        if not jobs:
            raise               # nothing reached LinuxCNC
        _preempted_tool_wait(jobs[-1])
    return {"ok": True}


def _tool_load_round(job: _ToolWriteJob) -> str:
    """One round of a load job's observation, in a thread: "shown" — V, the
    bound bytes complete against the owner's table, and then S, one whole
    attempt of that owner complete on the same revision —, "file changed" (a
    whole read of another revision), else "not yet". An unreadable file
    proves neither."""
    owner, load = job.owner, job.load
    assert load is not None
    try:
        if _tool_job_compare(job)["state"] != "complete":
            data, same, _mtime = _read_table_bytes(owner.table or "")
            return "file changed" if same and _tool_content_rev(data) != load.rev else "not yet"
        data, _scan_now, proof = _tool_files_attempt(owner.table or "", owner.scope, owner)
    except OSError as e:
        _trace.emit("tools.table_unread", level="warn", tbl_path=owner.table, exc=type(e).__name__, msg=str(e))
        return "not yet"
    if proof["why"] == _TOOL_CHANGED_WHILE_READ:
        return "not yet"
    if _tool_content_rev(data) != load.rev:
        return "file changed"
    return "shown" if proof["state"] == "complete" else "not yet"


async def _observe_tool_load(job: _ToolWriteJob) -> None:
    """A load request's observation, outside _cmd_lock: do LinuxCNC's values
    show the file's (_tool_load_round), at most TOOL_RELOAD_WAIT_S
    (cooperative, as a write's wait). On a `partial` basis it looks every
    TOOL_RELOAD_POLL_S and ends with the first answer; on a `complete` one
    the values match before LinuxCNC took anything, so it looks ONCE, at the
    bound — a load that failed and left the table empty is read then. Bound
    to its request: a newer job or another controller ends it unproven. It
    sends nothing and never raises. Its end bumps the table version once
    while it is the newest job: every client reads again, and what the read
    shows is the truth — this says what was seen, no more."""
    load = job.load
    assert load is not None
    t0 = time.monotonic()
    try:
        if load.why is not None:        # the NML write raised once begun: its outcome is unknown
            return
        deadline = t0 + TOOL_RELOAD_WAIT_S
        if load.basis == "complete":
            await asyncio.sleep(TOOL_RELOAD_WAIT_S)
            deadline = time.monotonic()     # one look, the last
        while True:
            seen = await asyncio.to_thread(_tool_load_round, job)
            if job.seq != _tool_write_seq:
                load.why = "superseded"
            elif job.owner.refusal() is not None:
                load.why = "controller changed"
            elif seen == "shown":
                load.values = "shown"
            elif seen == "file changed":
                load.why = "file changed"
            elif time.monotonic() >= deadline:
                load.why = "in time"
            if load.values is not None or load.why is not None:
                return
            await asyncio.sleep(TOOL_RELOAD_POLL_S)
    except Exception as e:  # noqa: BLE001 — named: the request is sent, its observation alone failed
        load.why = "unknown"
        _trace.emit_exc("tools.load_observation_failed", e, seq=job.seq)
    finally:
        if load.values is None:
            load.values, load.why = "not shown", load.why or "unknown"
        job.outcome = load.values
        if load.why != "superseded" and job.seq == _tool_write_seq:
            _tool_table_changed()
        ms = round((time.monotonic() - t0) * 1000)
        if load.values == "shown":
            _trace.emit("tools.load_values_shown", seq=job.seq, ms=ms)
        else:
            _trace.emit("tools.load_values_not_shown", level="warn", seq=job.seq, why=load.why, ms=ms)


def _tool_load_outcome(load: _ToolLoad) -> Dict[str, Any]:
    """What a load request's reply says: it was requested, and apart from
    that what LinuxCNC's table showed ("not awaited": a `complete` basis, or
    the client's wait was cut)."""
    out: Dict[str, Any] = {"load": "requested", "values": load.values or "not awaited", "basis": load.basis}
    if load.why is not None:
        out["why"] = load.why
    return out


# ---- The tool table file watched (P4-2, machine day F15, Codex MT433-01) ----
# LinuxCNC writes tool.tbl itself (a G10 L1 of an M600 measurement); nothing
# told the clients — the Tools tab and the strip showed the old length until
# a reload. Once a second, off the loop, the file's signature (inode, mtime,
# size) on its canonical path and the bound instance: a change bumps the
# version (`tools.table_file_changed`); an unreadable file says so once and
# claims no new known state (the baseline stays). The row check of an edit
# is the writer's (_tool_edit_check) — this ping only makes the clients read.
TOOL_TABLE_WATCH_S = 1.0


_tool_table_watch: Dict[str, Any] = {"sig": None, "failed": False}


def _tool_table_file_sig(path: str, owner: Optional[gw_sources._ToolOwner] = None) -> Optional[Tuple[str, str, int, int, int]]:
    """The file's signature under the bound instance — or, for a write's own
    baseline, under the instance it belongs to (`owner`)."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    ident = _tool_table_identity(path) if owner is None else _tool_table_name(path, owner.instance)
    return (ident["path"], ident["instance"], st.st_ino, st.st_mtime_ns, st.st_size)


def _tool_table_watch_step(sig: Optional[Tuple[str, str, int, int, int]]) -> bool:
    """One watch reading: True when it is a change the clients must read.
    The first reading (and the first after another path or instance) sets the
    baseline and is a change only when there was another one before."""
    if sig is None:
        if not _tool_table_watch["failed"]:
            _tool_table_watch["failed"] = True
            _trace.emit("tools.table_file_unread", level="warn")
        return False
    _tool_table_watch["failed"] = False
    old = _tool_table_watch["sig"]
    _tool_table_watch["sig"] = sig
    if old is None or old == sig:
        return False
    _trace.emit("tools.table_file_changed", same_table=old[:2] == sig[:2], ino=sig[2], size=sig[4])
    _tool_table_changed()
    return True


async def _tool_table_watch_loop() -> None:
    while True:
        await asyncio.sleep(TOOL_TABLE_WATCH_S)
        path = await gw_state._beside(gw_sources.get_tool_tbl_path)
        if not path:
            continue
        try:
            _tool_table_watch_step(await asyncio.to_thread(_tool_table_file_sig, path))
        except Exception as e:  # noqa: BLE001 — named; the next second tries again
            _trace.emit("tools.table_watch_failed", level="warn", exc=type(e).__name__, msg=str(e))


def _tool_lib_error(event: str, level: str, e: Exception) -> None:
    _trace.emit(event, level=level, path=str(TOOL_LIBRARY_PATH),
                exc=type(e).__name__, msg=str(e))


# tool_library.json persistence lives in tool_store.py (issue #33). The store
# owns the mtime cache + the strict refuse-to-clobber write; the current-INI key
# (_current_ini_path → STAT) and trace are injected. Thin wrappers below keep the
# existing call sites stable.
def _tool_library_seed_path():
    table = gw_sources.get_tool_tbl_path()
    return Path(table).with_suffix('.seed.json') if table else None


_tool_lib_store = ToolLibraryStore(TOOL_LIBRARY_PATH, gw_facts._current_ini_path,
                                   on_error=_tool_lib_error,
                                   seed_path=_tool_library_seed_path)


def load_tool_library(*, strict: bool = False, ini_key: Optional[str] = None) -> dict:
    return _tool_lib_store.load(strict, ini_key=ini_key)


def load_tool_library_marked() -> Tuple[dict, bool]:
    """The status loop's tool_meta read: the tolerant library and whether it
    answered from a fallback (ToolLibraryStore.load_marked, MT-I118)."""
    return _tool_lib_store.load_marked()


def _read_tool_meta(key: Tuple[tuple, int]) -> Tuple[Any, bool, Optional[Tuple[str, str]]]:
    """(tool_meta or None, read — not answered from a fallback —, what the
    read raised) for the selection `key[0]` = (tool number, versions …)."""
    try:
        lib, fallback = load_tool_library_marked()
        # a missing key is no entry; a value that is no object — JSON null
        # too — is no geometry: a failed read, never "no entry" booked
        # (the library's own form: load_marked, R654; null: Codex R655)
        entry = lib.get(str(key[0][0]), {})
        if not isinstance(entry, dict):
            raise TypeError(f"entry is {type(entry).__name__}, not an object")
        return (tool_visual_metadata(entry) or None) if entry else None, not fallback, None
    except Exception as e:  # noqa: BLE001 - closed by construction (Fable QF10-01): whatever the read raises (a deeply nested file's RecursionError, the INI lookup) is a failed read, traced by its type — never the end of the status loop
        return None, False, (type(e).__name__, str(e))


_tool_meta_side = SideRead("tool geometry", _read_tool_meta)


_tool_meta_tries = itertools.count(1)


class _ToolMetaRead:
    """One connection's tool_meta read (Q-F16-1 v3.2 §4): the mark itself is
    `ClientState.tool_meta_sent`, booked by the loop only after the frame went
    out. A read that raised or that the tolerant library answered from its
    fallback books nothing and is asked again after _TOOL_META_RETRY_S (Codex
    R653 MT-I118); the wait belongs to the selection that failed — a new one
    is read at once (Fable QF9-01) — and such a read forces no frame unless it
    brings this connection a different tool_meta (QF9-02): compared WITH its
    tool number, the same geometry for another tool is new (Codex R654 MT-I118).
    The file is read beside the loop: a frame waits _TOOL_META_FIRST_S for it,
    once per selection, then goes without (Codex R817 MT-I299)."""

    __slots__ = ("retry_at", "failed_sel", "last_meta", "waited_sel", "tries")

    def __init__(self) -> None:
        self.retry_at = 0.0
        self.failed_sel: Optional[tuple] = None
        # (tool number, tool_meta) this connection last got
        self.last_meta: Optional[Tuple[int, Any]] = None
        self.waited_sel: Optional[tuple] = None
        self.tries = 0      # which read is waited for: one selected or tried anew is its own

    def due(self, sel: tuple, sent: Optional[tuple]) -> bool:
        """A selection this connection has not got yet — a failed one only
        after its retry wait."""
        return sel != sent and (sel != self.failed_sel or time.monotonic() >= self.retry_at)

    async def read(self, tool_number: Optional[int], sel: tuple) -> Tuple[Any, bool, bool]:
        """(tool_meta or None, ok, book): `ok` — the read neither raised nor
        answered from a fallback, so the mark may be booked; `book` — the
        frame is forced (a booking). Under way: nothing of it — the next
        frame asks again, and takes only what was read for its selection."""
        if tool_number is None:
            return None, True, True
        until = 0.0
        if self.waited_sel != sel:
            self.waited_sel, until = sel, time.monotonic() + _TOOL_META_FIRST_S
            self.tries = next(_tool_meta_tries)     # (the file as it is now, not as an earlier page read it)
        answer = _tool_meta_side.ask((sel, self.tries))
        while not answer.ready and answer.why is None:
            if time.monotonic() >= until:
                return None, False, False
            await asyncio.sleep(0.002)
            answer = _tool_meta_side.ask((sel, self.tries))
        meta: Any = None
        if answer.value is not None:
            meta, ok, failed = answer.value
            if ok:
                return meta, True, True
            self.tries = next(_tool_meta_tries)
            if failed is not None and self.failed_sel != sel:
                _trace.emit("status.tool_meta_failed", level="warn", tool=tool_number, exc=failed[0], msg=failed[1])
        self.failed_sel = sel
        self.retry_at = time.monotonic() + _TOOL_META_RETRY_S
        if meta is None or (tool_number, meta) == self.last_meta:
            return None, False, False
        return meta, False, True


def load_tool_library_with_rev(*, strict: bool = False, ini_key: Optional[str] = None) -> Tuple[dict, str]:
    """The library and its revision, of one object (ToolLibraryStore.rev_of)."""
    library = load_tool_library(strict=strict, ini_key=ini_key)
    return library, _tool_lib_store.rev_of(library)


def save_tool_library(library: dict, *, ini_key: Optional[str] = None):
    _tool_lib_store.save(library, ini_key=ini_key)


def _tool_table_now(tlo_meta):
    """The tool-table inputs of the TLO drift edges: the table file's time
    now (None when unreadable) and the live STAT rows [(id, z)] for every
    tool (schema 8: a re-measure of a tool that is NOT loaded stales the
    per-segment pose too). STAT was polled this tick."""
    cur = _tool_table_time(tlo_meta)
    try:
        rows = [(int(t.id), float(t.zoffset))
                for t in (getattr(gw_link._stat_now(), "tool_table", None) or [])]
    except (AttributeError, TypeError, ValueError):
        rows = None
    return cur, rows


def _tool_basis_refusal(proof: Dict[str, Any], scan: Any, load_why: Optional[str]) -> Optional[str]:
    """Why an edit on this read is refused, or None (tool_proof). Here is
    known whether LinuxCNC's load of the file as it stands is still awaited:
    the newest write's job waits and the file holds exactly its rows — the
    table then differs only until the load. `load_why`: why LinuxCNC may not
    be asked to load it (_tool_load_words)."""
    job = _tool_write_job
    loading = job is not None and job.outcome is None and job.scan == scan
    return _tool_edit_refusal(proof, scan, loading, load_why)


def _tool_edit_basis(tbl_path: str) -> List[Dict[str, Any]]:
    """The table an edit rewrites, from ONE byte read in this thread: admitted
    by rule R (MT-TF1, Codex R465: a clean prefix of a torn file passes the
    strict parse and would lose its missing rest in the rewrite — the basis
    must be `complete` against LinuxCNC's table; _ToolBasisRefused naming
    the cause and the way out, never a repair by load_tool_table: that would
    replace LinuxCNC's whole table with the cut file), and read STRICTLY (a
    line the reader does not understand would be dropped by the rewrite —
    Codex R323 FI-I50; the refusal names it before, the strict parse stands
    behind it: ToolTableUnreadable). The rows of those same bytes."""
    data, scan, proof = _tool_files_attempt(tbl_path, gw_sources._tool_table_scope())
    # a partial read: what is wrong with the file (or with what is known of
    # it) is named by the load's own rule
    load_why = (_tool_load_words(data, scan, proof, _spindle_tool(gw_link.current_link()))
                if proof["state"] == "partial" else None)
    why = _tool_basis_refusal(proof, scan, load_why)
    if why is not None:
        _trace.emit("tools.edit_basis_refused", level="warn", state=proof["state"], why=proof["why"], reason=why,
                    differs=[d["T"] for d in proof["differs"]][:20], missing=proof["missing"][:20],
                    extra=proof["extra"][:20], duplicates=proof["duplicates"][:20], unread=scan[1][:20],
                    ends_newline=proof["ends_newline"])
        raise _ToolBasisRefused(why, proof["state"])
    return parse_tool_table_bytes(data, True)


class _ToolBasisRefused(PermissionError):
    """MT-TF1: the table an edit would rewrite is not proven by LinuxCNC's
    own (rule R; `state`: partial or unchecked) — nothing written. A
    PermissionError: the bounded reply."""

    def __init__(self, why: str, state: str):
        super().__init__(why)
        self.state = state


async def _tool_table_for_edit(tbl_path: str) -> Tuple[Optional[List[Dict[str, Any]]], gw_sources._ToolOwner, Optional[str]]:
    """(tools, owner, None) — the table as a tool edit rewrites it
    (_tool_edit_basis) and what it was read under — or (None, owner, the
    refusal): nothing is written."""
    owner = await gw_state._beside(_tool_owner)
    try:
        return await gw_state._beside(_tool_edit_basis, tbl_path), owner, None
    except ToolTableUnreadable as e:
        _trace.emit("tools.table_unreadable", level="warn", tbl_path=tbl_path, msg=str(e))
        return None, owner, f"{e} — nothing written"
    except _ToolBasisRefused as e:
        return None, owner, owner.refusal() or str(e)
    except OSError as e:
        _trace.emit("tools.table_unread", level="warn", tbl_path=tbl_path, exc=type(e).__name__, msg=str(e))
        return None, owner, f"Tool table not read ({e.strerror}) — nothing written"


TOOL_CHANGED = "Tool changed meanwhile — reopen"


class _ToolEditConflict(Exception):
    """The row a tool edit was opened on is not the row the table holds now
    (P4-2): the names of what differs. Nothing was written."""

    def __init__(self, fields: List[str]):
        super().__init__(", ".join(fields))
        self.fields = fields


def _tool_conflict_reply(cmd: str, tool: int, e: "_ToolEditConflict") -> Dict[str, Any]:
    _trace.emit("tools.edit_conflict", level="warn", cmd=cmd, tool=tool, fields=e.fields)
    return {"ok": False, "conflict": True, "error": TOOL_CHANGED, "fields": e.fields}


def _tool_table_identity(tbl_path: str) -> Dict[str, str]:
    """The table a tool row belongs to (P4-2, MT433-01): its canonical path
    and the LinuxCNC instance this gateway is bound to — never the file's
    inode (the gateway's own writer replaces the file: every write would be
    a new table)."""
    return _tool_table_name(tbl_path, gw_instance._bound_instance)


def _tool_table_name(tbl_path: str, inst: Optional[Tuple[int, int]]) -> Dict[str, str]:
    """The table's identity under `inst`: a read or an edit is named by the
    instance it began under (_ToolOwner), never by the one bound at its end."""
    return {"path": tbl_path,            # resolved already (get_tool_tbl_path): no disk is asked here
            "instance": f"{inst[0]}:{inst[1]}" if inst is not None else "unbound"}


def _tool_edit_check(tbl_path: str, base: List[Dict[str, Any]], owner: gw_sources._ToolOwner,
                     expected: Optional[Dict[str, Any]] = None,
                     tool: Optional[int] = None) -> Callable[[], Optional[List[str]]]:
    """The writer-side check of EVERY tool edit (save / add / delete /
    renumber), run in the write's own thread right before the write, on ONE
    byte read of the table NOW: read strictly (unreadable is unknown,
    refused), admitted by rule R (MT-TF1, Codex R465 — the basis check at
    the edit's start replaces neither this one nor the base compare; a
    refusal raises _ToolBasisRefused — the basis WAS complete, so a partial
    read here is a change meanwhile), the row the dialog was opened on
    (`expected`, save / renumber: P4-2, Codex MT433-01) still the row there
    — in the table named by what the edit began under (`owner`) —, and the
    table still the one the edit was built from (`base`: LinuxCNC writes the
    file itself — a G10 L1 of an M600, a foreign NML client's tool_offset —
    and a rewrite from an older read would put another row back). It decides
    no admission: that is asked again AFTER it (_write_tool_table_admitted)."""
    base = copy.deepcopy(base)

    def check() -> Optional[List[str]]:
        try:
            rows = _tool_edit_basis(tbl_path)
        except ToolTableUnreadable:
            return ["table unreadable"]
        except _ToolBasisRefused as e:
            why = owner.refusal() or (_TOOL_EDIT_CHANGED if e.state == "partial" else str(e))
            raise _ToolBasisRefused(why, e.state) from None
        if expected is not None:
            conflict = tool_row_conflict(expected, _tool_table_name(tbl_path, owner.instance), rows,
                                         load_tool_library(ini_key=owner.ini_key), tool if tool is not None else -1)
            if conflict:
                return conflict
        return None if rows == base else ["table"]
    return check


def _write_tool_table_admitted(tbl_path: str, tools: list, conn_key,
                               check: Callable[[], Optional[List[str]]], owner: gw_sources._ToolOwner,
                               update_library: Callable[[dict], Any]) -> Tuple[bytes, dict]:
    """A WS tool edit's write, admitted at the write itself, in its thread
    (button gates BG-14): its connection armed NOW (BG-23); the handler
    holds _cmd_lock, which every start needs — but not the event loop, which
    disarms or unregisters the writer. The admission is asked TWICE (Codex
    R468 MT-I35): before `check` (no reads for a writer already refused) and
    AFTER it, right before the file is replaced — `check` reads the table,
    STAT and the library in this thread, and a disarm, a lost connection or
    a start during those reads writes nothing. A refusal is a
    PermissionError — the bounded reply (MT-TF1's _ToolBasisRefused one of
    them); a row or a table that changed since the edit read it is a
    _ToolEditConflict (`check`, _tool_edit_check — every edit has one) — all
    before anything is written. `owner`: what the basis was read under (the
    Link, the instance) is still the gateway's. The library the edit changes
    is read HERE, before the second admission, strictly and under the owner's
    configuration, and changed HERE (`update_library`, a copy, in place): an
    unreadable one — or one the change fails on — refuses before anything is
    written, and the metadata that follows the table needs no look at the
    Link, which may go meanwhile (it was read and saved as "default" then).
    The file about to be written is built before that admission too — a line
    LinuxCNC would read as something else refuses by name — and is what the
    admission judges the reload on (tool guard: standstill, a prepared tool).
    A stop that came in while the files were read holds the edit back like
    any command (_held_back). A write once begun is not taken back: the
    section runs to its end (_persist_tool_edit), its reload the table's own
    follow-up. The bytes written, and the library to save."""
    why = gw_sources._write_admission_refusal(conn_key, tool_table=True, owner=owner)
    if why:
        raise PermissionError(why)
    conflict = check()
    if conflict:
        raise _ToolEditConflict(conflict)
    try:
        library = copy.deepcopy(load_tool_library(strict=True, ini_key=owner.ini_key))
    except ToolLibraryUnreadable as e:
        _trace.emit("tools.library_unread", level="warn", msg=str(e))
        raise PermissionError(f"Tool library {e} — check tool_library.json") from None
    update_library(library)
    try:
        data = tool_table_bytes(tools)
    except ToolTableUnwritable as e:
        _trace.emit("tools.line_refused", level="warn", reason=str(e))
        raise PermissionError(str(e)) from None
    why = gw_sources._write_admission_refusal(conn_key, tool_table=True, owner=owner, load=data) or gw_start._held_back()
    if why:
        _trace.emit("tools.edit_admission_lost", level="warn", reason=why)
        raise PermissionError(why)
    with gw_sources._file_effect("tool_table_file"):   # begun right before the file is replaced, ended at its end (P2b-3)
        return write_tool_table(tbl_path, tools), library


async def _persist_tool_edit(tbl_path: str, tools: list, conn_key, update_library,
                             *, check: Callable[[], Optional[List[str]]], owner: gw_sources._ToolOwner,
                             meta_dirty: bool = False) -> None:
    """A WS tool edit's persist as ONE section, to its END (button gates
    BG-22, Codex R211): the table write (admitted in its thread, `check`
    there — _tool_edit_check; `update_library(library)` changes the library
    read there), then the rest (_finish_tool_write): the reload, the
    metadata, the write job. The caller holds _cmd_lock (handle_command). An
    abort preempts WS handlers: a cancel — a second one too — waits for the
    section (_thread_to_end), so the lock never passes to the next writer
    under a write still running, and an admitted table never goes without
    its reload and its metadata; then it goes on as the handler's end when
    nothing was written, and ends only the client's wait when the table IS
    (the reply names the write, Codex R471 MT-I42). A refusal raises
    before anything is written. The cost to the abort that waits for the
    lock: one table write, one load_tool_table (no wait_complete), one
    library read and write — the wait for LinuxCNC to show the table is the
    write job's, after the lock (handle_command → _after_tool_write)."""
    written: List[_ToolWriteJob] = []

    async def section():
        data, library = await gw_link._in_write_status(owner.link, _write_tool_table_admitted, tbl_path, tools, conn_key,
                                               check, owner, update_library, files=True)
        written.append(await _finish_tool_write(data, library, owner))
        if meta_dirty:
            _tool_library_changed()
    try:
        await gw_sources._section(section())
    except asyncio.CancelledError:
        if not written:
            raise       # refused or failed: nothing is written
        _preempted_tool_wait(written[-1])


# The tool-change request the gateway last confirmed (button gates BG-17):
# a request is confirmed once.
_tool_change_confirmed: Optional[int] = None


def _tool_change_request_refusal(request, snap: Optional[Mapping[str, Any]]) -> Optional[str]:
    """Does this confirmation answer the CURRENT request? None = yes, else the
    refusal (button gates BG-17, Codex R205): a press begun on one request
    must not confirm the one that replaced it — the number the dialog showed
    must be the current one, and the tool asked for now must be the one that
    number was given for (the next request raised between two polls) — and a
    request is confirmed once: a second client's late confirm is refused.
    Booked only after the message was delivered (_book_tool_change_confirmed,
    BG-20).

    The request pin and the prepared tool come from ONE fresh reader
    snapshot of the live connection, `snap` (admission package stage 1, Codex
    R683 MT683-02): judged before the queue and again inside the write's
    thread, right before the HAL message — a request withdrawn or replaced
    between the two is never confirmed. Only a FRESH pending request is
    confirmed (BG-12): no snapshot is no request — asserting tool-changed
    into a handshake nobody asked for desynchronises it; the reader_stale
    banner says why, Abort stays."""
    if snap is None:
        return "Tool change request unknown — HAL reader stale"
    if snap.get("tool_change") is not True:
        return "No tool change pending"
    current = gw_state._status_runtime.tool_change_seq
    prep = snap.get("tool_prep_number")
    if (not isinstance(request, int) or isinstance(request, bool) or request != current
            or prep is None or int(round(float(prep))) != gw_state._status_runtime.tool_change_tool):
        return "Tool change request changed — confirm again"
    if request == _tool_change_confirmed:
        return "Tool change already confirmed"
    return None


def _book_tool_change_confirmed(request: int) -> None:
    """The request whose confirmation was DELIVERED (BG-20) — the one a
    second confirm is refused for."""
    global _tool_change_confirmed
    _tool_change_confirmed = request


async def _read_tool_files(tbl_path: str, have_library: object = None) -> Dict[str, Any]:
    """get_tool_table (P6 "tool files read", rule R): up to
    TOOL_READ_ATTEMPTS attempts TOOL_READ_RETRY_S apart while the read is
    `partial` (each: the bytes, then LinuxCNC's table, in one thread), then
    the library read STRICTLY (unreadable: ok false with the reason — never
    cached or empty metadata as the library). Runs under _cmd_lock
    (handle_command) like every gateway writer section: it reads a writer's
    after-state, never its middle (variant A, Codex R465 — it waits behind
    any other command). The reply: `tools`, `current_tool`, `table` as
    before, and `proof` {state complete / partial / unchecked, proven,
    differs, missing, extra, duplicates, why, attempts}, `unread`
    [{line, T}], `edit_refusal` (what an edit on this read is refused with —
    cause and way out, tool_proof.partial_reason — else None), `load_refusal`
    (why LinuxCNC is not asked to load this file, tool_proof.load_refusal —
    else None, TF-2), `owner` {ini, link} (this read's), `rev` {table:
    sha256 of the bytes read, library: sha256 of the canonical section},
    `version`. `partial` is no error: the rows go out with their names. The
    /tool-table download, the M6 info and the import preview are no rule-R
    reads (Codex R465).
    The read is ONE owner's (_ToolOwner, Codex R468 MT-I37): its Link, its
    instance and its library's configuration are captured at the start, the
    reply is named by them, and it is published only while they still are
    the gateway's — judged LAST, right before the reply, since the library
    and STAT reads come after the comparison. A change on the way discards
    the result (LINK_CHANGED): never a `complete` whose controller is gone,
    never the old proof under another instance's name. No lock over the
    file reads.
    `have_library` (P6-c plan v8 §1.8): the library revision the caller holds.
    When it is this read's, the rows leave out the form payload
    (tool_table.FORM_PAYLOAD_FIELDS, and nothing else) and `library.state` is
    "same", else "full"; any other value of it is "full"."""
    owner = await gw_state._beside(_tool_owner)
    table = _tool_table_name(tbl_path, owner.instance)
    scope = owner.scope
    attempt = 0
    try:
        while True:
            attempt += 1
            data, scan, proof = await gw_state._beside(_tool_files_attempt, tbl_path, scope, owner)
            if proof["state"] != "partial" or attempt >= TOOL_READ_ATTEMPTS:
                break
            await asyncio.sleep(TOOL_READ_RETRY_S)
    except OSError as e:
        _trace.emit("tools.table_unread", level="warn", tbl_path=tbl_path, exc=type(e).__name__, msg=str(e))
        return {"ok": False, "error": f"Tool table not read — {e.strerror or type(e).__name__}"}
    try:
        library, lib_rev = await gw_state._beside(load_tool_library_with_rev, strict=True, ini_key=owner.ini_key)
    except ToolLibraryUnreadable as e:
        _trace.emit("tools.library_unread", level="warn", msg=str(e))
        return {"ok": False, "error": f"Tool library {e} — check tool_library.json"}
    rows, unread = scan[0], scan[1]
    merged = _merge_tool_data(rows, library)
    same = have_library == lib_rev
    if same:
        for row in merged:
            for name in FORM_PAYLOAD_FIELDS:
                row.pop(name, None)
    if proof["state"] == "partial":
        _trace.emit("tools.read_partial", level="warn", attempts=attempt, why=proof["why"],
                    differs=[d["T"] for d in proof["differs"]][:20], missing=proof["missing"][:20],
                    extra=proof["extra"][:20], unread=len(unread), ends_newline=proof["ends_newline"])
    current_tool = _spindle_tool(owner.link)
    load_why = await gw_state._beside(_tool_load_words, data, scan, proof, current_tool)
    reply = {"ok": True, "tools": merged, "current_tool": current_tool,
             "table": table, "proof": {**proof, "attempts": attempt}, "unread": unread,
             "edit_refusal": _tool_basis_refusal(proof, scan, load_why), "load_refusal": load_why,
             "owner": {"ini": owner.ini_key, "link": _link_name(owner.link)},
             "rev": {"table": _tool_content_rev(data), "library": lib_rev},
             "library": {"state": "same" if same else "full", "rev": lib_rev},
             "version": _tool_table_version}
    why = owner.refusal()      # last: all of the above is this owner's, or nothing is published
    if why:
        _trace.emit("tools.read_owner_changed", level="warn", state=proof["state"])
        return {"ok": False, "error": why}
    return reply


def _metadata_refresh_context(machine_unit: Optional[str]) -> tuple[str, str]:
    """Use a connected, identified configuration; never refresh the default bucket."""
    ini_key = gw_facts._current_ini_path()
    configured_ini = os.environ.get("LCNC_INI_FILE")
    tbl_path = gw_sources.get_tool_tbl_path()
    if (not configured_ini or not os.path.isabs(ini_key)
            or os.path.realpath(ini_key) != os.path.realpath(configured_ini)
            or not tbl_path or machine_unit not in ("mm", "in")):
        raise ValueError("Current machine configuration is unavailable for metadata refresh")
    return ini_key, tbl_path


async def _plan_current_metadata_refresh(raw: bytes, parsed: list, skipped: list,
                                         machine_unit: str) -> dict:
    # Caller holds _cmd_lock, shared with every WS tool edit. Keep I/O, copying
    # and JSON hashing off the event loop, just like the import decoder.
    ini_key, tbl_path = await gw_state._beside(_metadata_refresh_context, machine_unit)

    def build():
        table = parse_tool_table(tbl_path)
        library = load_tool_library()
        plan = plan_metadata_refresh(parsed, skipped, table, library)
        plan["revision"] = metadata_refresh_revision(raw, table, library, ini_key, machine_unit)
        plan["ini_key"] = ini_key
        plan["existing_count"] = len(table)
        return plan

    plan = await gw_state._beside(build)
    if await gw_state._beside(_metadata_refresh_context, machine_unit) != (ini_key, tbl_path):
        raise ValueError("Machine configuration changed; preview the library again")
    return plan


async def _save_refreshed_metadata(plan: dict, conn_key=None) -> None:
    # A disconnected HTTP request must not release _cmd_lock while its executor
    # write is still running. Finish that write and publish its version first.
    async def persist():
        def _save():
            why = gw_sources._write_admission_refusal(conn_key, tool_table=True)
            if why:
                raise HTTPException(status_code=409, detail=why)
            save_tool_library(plan["library"], ini_key=plan["ini_key"])
        await gw_link._in_write_status(gw_link._link, _save, files=True)
        _tool_table_changed()
        _tool_library_changed()

    # to its end through a second cancel too (button gates BG-22)
    await gw_sources._section(persist())
