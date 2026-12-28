"""LinuxCNC's parameter file: whose turn it is there (`_get_var_file_lock`), how it
is read and written without a stop waiting for it, how the interpreter is made
to write its own values into it, and the values the WebUI hands a routine.

Used as `gw_params.name`, never `from gw_params import` (gateway_source.py)."""
import asyncio
import linuxcnc
from typing import Any, Callable, Dict, List, Optional, Tuple
import lcnc_trace as _trace
from gateway_util import finite_float
from toolsetter_rules import canonical as canonical_param
from command_policy import mdi_line_refusal
import status_runtime as _status_runtime_mod
import gw_state
import gw_link
import gw_coords
import gw_toolsetter
import gw_start
import gw_lane
import gw_sources


# The parameter (var) file's writers inside the gateway (Codex R23/R24):
# _apply_probe_vars' file half, _ensure_prov_var_rows, and the G30 commands
# for their WHOLE synch-and-read-back — a G30 proof is a NEW inode after
# task_plan_synch, and a gateway write in between would fake it. Order:
# _cmd_lock before _var_file_lock, never the reverse (_ensure_prov_var_rows
# takes only this one). It coordinates the gateway's own writers — never an
# external editor. Non-reentrant; _var_file_thread takes no lock.
_var_file_lock: Optional[asyncio.Lock] = None


def _get_var_file_lock() -> asyncio.Lock:
    global _var_file_lock
    if _var_file_lock is None:
        _var_file_lock = asyncio.Lock()
    return _var_file_lock


async def _var_file_thread(fn, *args):
    """Run a parameter-file read or write in a thread, to its end (the
    caller's _var_file_lock is never released under a write still running); no
    stop waits for it (Codex R765 MT-I239) — none takes that lock."""
    async with gw_link._get_cmd_lock().aside():
        return await gw_link._thread_to_end(asyncio.ensure_future(asyncio.to_thread(fn, *args)))


_write_var_file_updates = _status_runtime_mod.write_var_file_updates


def _var_file_write_began(why: str) -> Callable[[str, Dict[str, Any]], Any]:
    """The parameter file's writer within its effect (P2b-3, R446 MT-I25):
    in the write's thread, begun right before the file is replaced, ended
    when the writer returned or raised."""
    def run(path: str, values: Dict[str, Any]) -> Any:
        with gw_sources._file_effect(why):
            return _write_var_file_updates(path, values)
    return run


def reject_if_auto_running() -> Optional[Dict[str, Any]]:
    gw_link.link().stat.poll()
    mode = gw_link.safe_get("task_mode", None)
    interp = gw_link.safe_get("interp_state", None)

    # If we're in AUTO and interpreter isn't idle, don't allow mode switches / jog / mdi
    if mode == linuxcnc.MODE_AUTO and interp != linuxcnc.INTERP_IDLE:
        return {
            "ok": False,
            "error": "Busy in AUTO (interpreter not IDLE) — command rejected",
            "task_mode": mode,
            "interp_state": interp,
        }
    # MDI commands are fire-and-forget — guard against overlapping commands
    if mode == linuxcnc.MODE_MDI and interp != linuxcnc.INTERP_IDLE:
        return {
            "ok": False,
            "error": "MDI command in progress — command rejected",
            "task_mode": mode,
            "interp_state": interp,
        }
    return None


async def _apply_probe_vars(vars_to_set: Dict[str, Any], armed: bool,
                            admit: Optional[Callable[[], Optional[str]]] = None):
    """(persisted, mdi_set) of _apply_probe_vars_detail — the four callers'
    pair; `persisted` covers only the keys the interpreter took."""
    r = await _apply_probe_vars_detail(vars_to_set, armed, admit)
    return r["persisted"], r["mdi_set"]


async def _apply_probe_vars_detail(vars_to_set: Dict[str, Any], armed: bool,
                                   admit: Optional[Callable[[], Optional[str]]] = None, *,
                                   job: str = "params", progress: Optional[List[Dict[str, Any]]] = None
                                   ) -> Dict[str, Any]:
    """The routine parameters (#3004–#3115 …) into the INTERPRETER, then the
    keys it took into the var file (P2, Codex R308–R309 FI308-03). Caller
    holds _cmd_lock. A cancel (abort/estop preemption) propagates:
    CancelledError is no Exception, and nothing is claimed persisted.

    1) One canonical number per key — the MDI's `#n=%.6f`, the booking's and
       the file's (the writer formats `%.6f` too).
    2) MDI (armed + machine on + not running), in chunks ≤ 250 bytes for
       LinuxCNC's 254-byte MDI line (command_policy.MDI_MAX_BYTES); `admit` at the switch and each write
       (default: the interpreter KNOWN idle). Each chunk is booked: RCS_DONE
       applied, a failure / timeout / cut unknown — no transaction, a taken
       chunk is not rolled back (Codex R103); a chunk never sent keeps its
       booking.
    3) The var file gets ONLY the taken chunks' keys with their sent numbers,
       AFTER the interpreter holds them: the mode switch's synch saves the
       interpreter's values, and written first the file lost the new value to
       it (live run 5, 2026-11-05). Nothing taken, no file write.

    {"mdi_set": every chunk taken, "applied_keys": the keys taken,
    "persisted": the file holds exactly those, "file_error": why not,
    "refused": a final chunk LinuxCNC would not take — nothing written}. A file
    failure after the take-over leaves the take-over as it is ("applied,
    persistence not confirmed"). A taken #3116=0 makes the skip flag known
    clear.

    "chunks" (P5-1 d, plan v6; also filled into `progress` as it goes, so a
    cancelled caller reads how far it came): per parameter chunk {"keys",
    "state"} — `not_written` (refused provenly before its begin, or never
    tried), `written_unknown` (its begin hook ran and no positive end
    followed: no RCS_DONE, a timeout, another Link, an exception IN the call,
    a cancel), `taken`. The mode switch is a write of its own and books no
    chunk. The probe booking follows them: a taken chunk its values
    (`job`), a chunk not written leaves what the machine holds."""
    states: List[Dict[str, Any]] = progress if progress is not None else []
    admit = admit or gw_lane._interp_idle_refusal
    vals = {str(k): canonical_param(finite_float(v)) for k, v in vars_to_set.items()}
    _trace.emit("probe.set_vars", vars=vals)
    applied: Dict[str, float] = {}
    mdi_ok = False
    why_not: Optional[str] = None      # why a chunk was not written
    not_written: Optional[str] = None  # its admission's reason: nothing went out (_NOT_WRITTEN)
    chunk_vals: List[Dict[int, float]] = []
    gw_link.link().stat.poll()
    if not (armed and bool(gw_link.safe_get("enabled", False)) and not reject_if_auto_running()):
        states.append({"keys": sorted(vals), "state": "not_written"})
        gw_lane._probe_book.refused({int(k): v for k, v in vals.items()}, "machine not ready")
    else:
        chunks: List[tuple] = []
        current, booked = "", {}
        for k, v in vals.items():
            item = f"#{int(k)}={v:.6f}"   # the number's one spelling — the check's (Codex R367)
            if current and len(current) + 1 + len(item) > 250:
                chunks.append((current, booked))
                current, booked = item, {int(k): v}
            else:
                current = f"{current} {item}".strip() if current else item
                booked[int(k)] = v
        if current:
            chunks.append((current, booked))
        # Every FINAL chunk judged before the mode switch, any booking and
        # the first write (Codex R367 VM-I11 rest A): one chunk LinuxCNC
        # would refuse refuses them all — never a first chunk written and a
        # later one refused.
        refused = next((w for w in (mdi_line_refusal(c) for c, _b in chunks) if w), None)
        chunk_states = [{"keys": sorted(str(k) for k in b), "state": "not_written"} for _c, b in chunks]
        chunk_vals.extend(dict(b) for _c, b in chunks)
        states.extend(chunk_states)
        if refused:
            _trace.emit("probe.set_vars_refused", level="warn", reason=refused)
            for b in chunk_vals:
                gw_lane._probe_book.refused(b, refused)
            return {"mdi_set": False, "applied_keys": [], "persisted": False, "file_error": None,
                    "refused": refused, "not_written": refused, "chunks": states}
        await gw_toolsetter._ts_ensure()
        inflight: Optional[Dict[int, Optional[float]]] = None
        try:
            # Not running by a current read at each write, as by the poll
            # above (Codex R217 — the executor queue lies between them).
            await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=admit)
            mdi_ok = True
            for (chunk, booked), state in zip(chunks, chunk_states):
                inflight = booked
                conn = gw_link.link()

                def begun(st: Dict[str, Any] = state) -> None:
                    st["state"] = "written_unknown"     # from here: an effect, until its end is proven
                ret = await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.mdi, chunk), wait=5, admit=admit,
                                          began=begun, probe_job=job, coord_own=gw_coords._OwnParamWrite(chunk))
                inflight = None
                if gw_lane._cmd_rc_failed(ret):   # success is RCS_DONE (1), not 0
                    mdi_ok = False
                    gw_toolsetter._ts_book({k: None for k in booked}, "unknown")
                elif not gw_link._own_link_current():
                    # done on a Link replaced meanwhile: the values went out,
                    # their effect is not confirmed on this one (VM-I06 class)
                    mdi_ok = False
                    gw_toolsetter._ts_book({k: None for k in booked}, "unknown")
                else:
                    state["state"] = "taken"
                    gw_toolsetter._ts_book(booked, "applied")
                    gw_lane._probe_book.book(booked, "applied", conn.seq, job)
                    applied.update({str(k): v for k, v in booked.items()})
        except asyncio.CancelledError:
            why_not = "cancelled"
            if inflight is not None:
                gw_toolsetter._ts_book({k: None for k in inflight}, "unknown")
            raise
        except Exception as e:
            mdi_ok = False
            why_not = str(e)
            if isinstance(e, gw_lane._NOT_WRITTEN):
                not_written = why_not
            if inflight is not None:
                gw_toolsetter._ts_book({k: None for k in inflight}, "unknown")
            _trace.emit("probe.mdi_set_failed", level="warn",
                        exc=type(e).__name__, msg=str(e))
        finally:
            for st, chunk_v in zip(chunk_states, chunk_vals):
                if st["state"] == "not_written" and why_not is not None:
                    gw_lane._probe_book.refused(chunk_v, why_not)
    persisted, file_error = False, None
    if applied:
        var_file = await gw_state._beside(gw_state._resolve_var_file_path)
        if not var_file:
            file_error = "no PARAMETER_FILE"
        else:
            try:
                async with gw_lane._file_turn(_get_var_file_lock()):
                    await _var_file_thread(_var_file_write_began("var_file"), var_file, applied)
                    gw_state._status_runtime.mark_var_file_written(var_file, await _var_file_thread(gw_state._file_time, (var_file,)))
                persisted = True
            except Exception as e:  # noqa: BLE001 — the take-over stands; the file's failure is named
                file_error = f"{type(e).__name__}: {e}"
                _trace.emit("probe.set_vars_file_failed", level="warn", msg=file_error)
        gw_lane._probe_book.persisted([int(k) for k in applied], persisted)
    if mdi_ok and vals.get("3116") == 0 and gw_link._own_link_current():
        gw_start._skip_flag_is(unknown=False)
    _trace.emit("probe.set_vars_result", mdi_set=mdi_ok, applied=sorted(applied), persisted=persisted,
                file_error=file_error)
    return {"mdi_set": mdi_ok, "applied_keys": sorted(applied), "persisted": persisted, "file_error": file_error,
            "refused": None, "not_written": not_written, "chunks": states}


async def _synch_interp_params() -> Tuple[Optional[int], str]:
    """Make the interpreter write the parameter file from its own values
    (Interp::synch → save_parameters), where LinuxCNC takes it: (rc, how) —
    rc None when nothing was sent, `how` the command or why not. Caller
    holds _cmd_lock.

    Machine ON in AUTO — where every loaded program leaves the task —
    refuses EMC_TASK_PLAN_SYNCH ("can't do that … in auto mode with the
    interpreter idle", emctaskmain.cc, an operator error; measured live
    2026-10-09). Nothing is sent there and the read is NOT confirmed: the
    switch to AUTO also synchs, but task honours it with the interpreter
    busy and aborts — a poll that saw it idle proves nothing about the
    moment task takes the command (Codex R118 VP-I71: a start written in
    between, or from another GUI, was aborted and the read then reported
    confirmed). In MANUAL and MDI, and with the machine off, task takes
    task_plan_synch; a start that lands first puts the task in AUTO, where
    the synch is refused — no abort."""
    gw_link.link().stat.poll()
    if (gw_link.safe_get("task_state", None) == linuxcnc.STATE_ON
            and gw_link.safe_get("task_mode", None) == linuxcnc.MODE_AUTO):
        return None, "auto"
    return await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.task_plan_synch), wait=5), "task_plan_synch"
