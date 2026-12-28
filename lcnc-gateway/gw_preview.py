"""When the preview is parsed anew: what it was read under and what has changed
since, a program loaded behind the gateway's back, the wait for actions to end,
and the toolsetter's read-back a parse waits for. The parse itself is
`bulk_pipeline`; whether what is shown still fits, `gw_drift` says.

Used as `gw_preview.name`, never `from gw_preview import` (gateway_source.py)."""
import asyncio
import time
import os
import linuxcnc
from typing import Any, Dict, Optional, Tuple
import lcnc_trace as _trace
import side_read
from side_read import SideRead
from gateway_util import read_var_snapshot, PREVIEW_SCHEMA, evaluate_tlo_drift, evaluate_start_drift, TOOLSETTER_BASIS_KEYS, toolsetter_basis_view, evaluate_rotary_drift, drift_gate_open, inflight_stale_reason, preview_file_changed, preview_file_edge_action, midrun_table_gate_open, midrun_table_action, rotary_drift_settled, evaluate_kins_drift, wcs_offset_flat_from_table, evaluate_wcs_offset_drift, evaluate_limits_drift, inflight_doomed_reason, pinned_parse_outlived, rotary_hold_settled, preview_hold_reasons
from command_policy import motion_still_of
from probe_book import PROBE_KEYS
from calc_lifetime import inflight_outdated
import gw_facts
import gw_state
import gw_link
import gw_turn
import gw_tools
import gw_zeros
import gw_toolsetter
import gw_start
import gw_lane
import gw_drift
import gw_params


# ---- M4 bulk pipeline instance ----
# Versioned immutable cached payloads (preview/surface/grid) + the parse
# subprocess lifecycle. Reassigned-scalar state lives as instance ATTRIBUTES
# (not rebinds — rebinding wouldn't track reassignment), so call sites read
# _bulk.<attr> directly. Deps late-bound: STAT rebinds on reconnect, and
# get_machine_units/_build_wcs_rotation_patches are defined further down.
def _live_kins_for_parse():
    """(live switchkins type, live plane frame [p,t1,t2]) for the parse ctx
    — the fifth freshness input. Reader-sourced, same pins the status
    snapshot carries; None on untracked configs / absent snapshot (the
    worker then seeds nothing, honestly)."""
    kt = gw_state._reader_get("kins_type")
    fr = (gw_state._reader_get("kins_pre_rot"), gw_state._reader_get("kins_primary_angle"),
          gw_state._reader_get("kins_secondary_angle"))
    read = [v for v in fr if v is not None]
    frame = [float(v) for v in read] if len(read) == len(fr) else None   # all three, or none
    return (int(round(kt)) if kt is not None else None, frame)


def _live_kins_frame_of(st):
    """Status-snapshot view of the live plane frame — all three pins or
    nothing (a partial frame makes no claim)."""
    f = (st.kins_pre_rot, st.kins_primary_angle, st.kins_secondary_angle)
    return [float(v) for v in f] if all(v is not None for v in f) else None


_program_time_side: SideRead[Optional[float]] = SideRead("program time", gw_state._file_time, refresh_s=0.1)


def _program_time(path: str) -> side_read.Answer[Optional[float]]:
    """The program file's time, bound to the latest parse: that one looked at
    the file itself, a time read before it is no edit after it."""
    asked = (path, gw_state._bulk.last_scheduled_job)
    return gw_state._look(_program_time_side, asked)


def _preview_step(st: Any) -> Tuple[bool, float]:
    """The preview's decision of the cycle: parse, cancel, re-parse or leave.
    Answers whether the program file changed, and the time it decided at."""
    # Gcode preview: parse once (in subprocess) on file change, share
    # to all clients via version counter. Single-flight via
    # _bulk.refresh_running so rapid-fire loads don't stack
    # subprocesses. Parse output is WCS-invariant (worker un-rotates
    # and un-offsets), so rotation edits and WCS switches never
    # trigger a re-parse — frontend re-applies LIVE origin+rotation
    # as scene-graph updates.
    # Edge on either the path OR the file's mtime: re-loading the same
    # path after an in-place edit (web editor Save, or an external
    # edit) keeps active_file constant, so without the mtime check the
    # preview would never re-parse and the UI would show stale content.
    if gw_state._bulk.published_tlo is not None:
        gw_tools._tool_table_time(gw_state._bulk.published_tlo)     # (asked every cycle: at a drift check it is of now)
    if st.active_file:
        _read = _program_time(st.active_file)
        if not _read.ready:
            return False, time.monotonic()        # nothing is decided on a file not looked at yet
        # File momentarily absent (e.g. mid atomic-write swap):
        # leave _bulk.last_mtime as-is; next tick re-checks.
        _cur_mtime = _read.value if _read.value is not None else gw_state._bulk.last_mtime
    else:
        _cur_mtime = None
    # The edge is the program IDENTITY (P2b-F1-1, Codex R449/R450 C1):
    # a reload of the same path and A→B→A are new loads, each parses
    # its own; within ONE program the file's path/mtime edge stays.
    # No edge while no program is proven (the load window, an
    # unresolved change): a parse there would read the old path under
    # the new generation and turn the real load into a restart.
    _pid = st.program_id
    _pub_active = bool(_pid) and _pid == gw_state._bulk.published_program
    file_changed = preview_file_changed(st.active_file, _cur_mtime, gw_state._bulk.last_file, gw_state._bulk.last_mtime,
                                        _pid, gw_state._bulk.published_program)
    # reparse_pending: an operator Reparse that arrived during an
    # in-flight parse (or any Reparse — the flag is the request,
    # the cache keys are no longer cleared for it).
    _now = time.monotonic()
    gw_state._bulk.hold_pose(st.rotary_abc, _now)
    # M1 (R584 rest A): a failed attempt of this program at this file
    # time still standing — its full attempt key read from the LIVE
    # inputs, publication or not — is no file edge: one failure, one
    # attempt. A changed input clears it here and the edge plans.
    # (one statement: the file edge's chain is read from here on —
    # test_calc_lifetime_gateway's `_file_edge_chain`)
    _fe = preview_file_edge_action(
        file_changed, gw_state._bulk.reparse_pending, gw_state._bulk.refresh_running,
        gw_state._bulk.inflight, st.active_file if st.program_id else None, _cur_mtime,
        failed_hold=(file_changed and gw_state._bulk.failed_attempt is not None
                     and gw_state._bulk.failed_holds(st.program_id, st.active_file, _cur_mtime)))
    _rw = _restart_wait(st, file_changed) if _fe == "schedule" else None
    if _rw is not None:
        # A restart (reparse_pending) waits for the input actions'
        # observed end and the debounce, a discarded one for idle too
        # (P2b-3); a new file never waits
        if gw_state._bulk.wait_is_news():
            _trace.emit("gcode.parse_waits_for_actions", why=_rw, reason=gw_state._bulk.reparse_pending_reason)
        _fe = None
    if _fe == "schedule" and not rotary_hold_settled(gw_state._bulk.rotary_hold, st.rotary_abc, _now):
        # A parse spawned mid-jog seeds the moving pose and is doomed
        # on the next tick (inflight_doomed_reason below): the START
        # waits for the rotary pose to hold still for 1 s. Linear
        # motion never defers — the payload does not depend on XYZ.
        if gw_state._bulk.wait_is_news():
            _trace.emit("gcode.parse_waits_for_settle", live=st.rotary_abc)
        _fe = None
    # (`and st.active_file`: what preview_file_edge_action already
    # requires for any action — said here for the type check)
    if _fe is not None and st.active_file:
        if _fe == "schedule":
            gw_state._bulk.wait_is_over()
            if gw_state._bulk.schedule_refresh(
                    st.active_file,
                    gw_state._bulk.reparse_pending_reason or ("file" if file_changed else "reparse"),
                    _spawn_preview_task, program_id=st.program_id):
                gw_drift._dd_decide("parse", gw_state._bulk.last_scheduled_job)
        else:
            # The running parse is for another file/mtime, or the
            # operator asked for a fresh one: its result is stale
            # before it lands. Cancel it; this branch re-fires as
            # soon as the flag clears (cancel_inflight is idempotent
            # per parse). A running parse for THIS file+mtime is
            # left alone (preview_file_edge_action) — file_changed
            # holds until it publishes.
            gw_state._bulk.cancel_inflight(_fe.split(":", 1)[1])
    elif (
        # Doomed in-flight parse (2026-09-12): the rotary pose has
        # ALREADY left the running parse's seed — its result is wrong
        # whatever happens next, so cancel NOW (every tick, no settle,
        # no debounce) instead of letting it run through the whole
        # jog. reparse_pending restarts it, and the settle gate above
        # holds that restart until the pose has come to rest.
        gw_state._bulk.refresh_running
        and gw_state._bulk.inflight is not None
        and bool(st.active_file)
        and (_doom := inflight_doomed_reason(gw_state._bulk.inflight, st.rotary_abc)) is not None
    ):
        _trace.emit("gcode.inflight_doomed", reason=_doom,
                    seed=gw_state._bulk.inflight.get("rotary_seed"), live=st.rotary_abc)
        gw_state._bulk.ask_reparse(_doom)
        gw_state._bulk.cancel_inflight(_doom)
    elif (
        # P2b-3: a running parse of an older generation — an input
        # write began after its snapshot, or another program: its
        # publication is banned already; its process ends too (its
        # load on the machine is the point). Under the same program
        # the restart is asked for; it waits for the actions' end
        # and idle (_restart_wait).
        gw_state._bulk.refresh_running
        and gw_state._bulk.inflight is not None
        and inflight_outdated(gw_state._bulk.inflight.get("gen"), gw_start._calc_gen.snapshot())
    ):
        if gw_start._calc_gen.snapshot()[0] == gw_state._bulk.inflight["gen"][0]:
            gw_state._bulk.ask_reparse(f"discarded:{gw_start._calc_gen.last_why() or 'input'}")
        gw_state._bulk.cancel_inflight("generation")
    elif (
        # A pinned (mid-run) parse whose run has ended (operator
        # 2026-10-20): its preview is for no run any more, and the
        # idle edges below re-parse from the machine's state now —
        # cancel it at once, they decide (one parse, not two).
        gw_state._bulk.refresh_running
        and gw_state._bulk.inflight is not None
        and (_ended := pinned_parse_outlived(
            gw_state._bulk.inflight, st.interp_state == linuxcnc.INTERP_IDLE)) is not None
    ):
        gw_state._bulk.cancel_inflight(_ended)
    elif (
        # In-flight supersede (2026-09-05): the drift edges below are
        # gated on `not refresh_running`, so an edge raised DURING a
        # parse — a touch-off while the rotary-drift parse from
        # → Zero still runs, i.e. every zeroing sequence live — was
        # not even evaluated until that parse published, and then
        # queued a second full parse behind it (41–167 s to a
        # correct preview on the 1.18 M-line program). Evaluate the
        # same edges against the RUNNING parse's input snapshot and
        # cancel it when one fires; reparse_pending restarts it with
        # fresh inputs. Same idle gate, settle guards and 2 s
        # debounce (inflight_stale_reason, pure).
        gw_state._bulk.refresh_running
        and gw_state._bulk.inflight is not None
        and bool(st.active_file)
        and drift_gate_open(
            st.active_file, False, True,
            st.interp_state == linuxcnc.INTERP_IDLE, st.current_vel,
            time.monotonic() - gw_state._bulk.tlo_check_ts)
    ):
        gw_state._bulk.inputs_looked_at()
        _wflat = wcs_offset_flat_from_table(st.wcs_table, st.g92_offset)
        _stale = inflight_stale_reason(
            gw_state._bulk.inflight, st.rotary_abc, gw_state._bulk.rotary_check_prev,
            st.kins_type, _live_kins_frame_of(st), _wflat,
            gw_state._bulk.wcsoff_check_prev, live_start=gw_state._bulk.live_start(st))
        gw_state._bulk.pose_seen(st.rotary_abc)
        gw_state._bulk.offsets_seen(_wflat)
        if _stale:
            gw_state._bulk.ask_reparse(_stale)
            gw_state._bulk.cancel_inflight(_stale)
    elif (
        # Schema edge (P1): the published payload's wire-format stamp
        # disagrees with the schema this gateway was started with —
        # the cache key (file+mtime) can't see a code upgrade, so the
        # stamp is the missing key component. Latched per (file,
        # mtime): if the mismatch survives one reparse (the worker on
        # disk genuinely emits a different schema than this process
        # imported — a half-upgraded install), respawning every tick
        # fixes nothing; the client banner carries the signal instead.
        bool(st.active_file)
        and _pub_active   # (the active program's own publication — P2b-F1-1)
        and not gw_state._bulk.refresh_running
        and gw_state._bulk.preview_available()
        and gw_state._bulk.published_schema != PREVIEW_SCHEMA
        and gw_state._bulk.schema_reparse_attempted != (gw_state._bulk.last_file, gw_state._bulk.last_mtime)
    ):
        gw_state._bulk.schema_reparse_tried()
        _trace.emit("gcode.schema_stale_reparse", level="warn",
                    published=gw_state._bulk.published_schema, expected=PREVIEW_SCHEMA)
        gw_state._bulk.schedule_refresh(st.active_file, "schema", _spawn_preview_task, program_id=st.program_id)
    elif st.active_file and _pub_active and midrun_table_gate_open(   # (the file, and its own publication — P2b-F1-1)
        # Mid-run tool-table edge (operator 2026-09-29): the program
        # measured a tool (T13 M600 → G10 L1) and goes on cutting —
        # the idle edge below never gets its turn before M2, so the
        # preview stayed muted on the old length for the whole run.
        # Re-parse NOW with the published parse's start state
        # PINNED (bulk_pipeline.pinned_ctx) and the table read live,
        # niced; only the table signals count (evaluate_tlo_drift
        # table_only) — the run's own G43 / M6 are no drift.
        st.active_file, gw_state._bulk.refresh_running, gw_state._bulk.preview_available(),
        st.task_mode == linuxcnc.MODE_AUTO,
        st.interp_state == linuxcnc.INTERP_IDLE,
        time.monotonic() - gw_state._bulk.tlo_check_ts,
    ):
        gw_state._bulk.inputs_looked_at()
        _mdrift = None
        if gw_state._bulk.published_tlo is not None:
            _tt_cur, _rows = gw_tools._tool_table_now(gw_state._bulk.published_tlo)
            _mdrift = evaluate_tlo_drift(
                gw_state._bulk.published_tlo, _tt_cur, None,
                table_rows=_rows, table_only=True)
        _mact, _mwhy = midrun_table_action(
            _mdrift,
            bool(gw_state._bulk.published_ctx) and gw_state._bulk.published_ctx.get("file") == st.active_file and _pub_active,
            bool(gw_state._bulk.published_params) and gw_state._bulk.published_params.get("text") is not None,
            gw_state._bulk.pin_unsupported)
        # (an action only with a drift — midrun_table_action — and a
        # "stale" one always with its reason: said for the type check)
        if (_mact == "pinned" and _mdrift and gw_state._bulk.failed_attempt is not None
                and gw_state._bulk.failed_holds(st.program_id, st.active_file, _cur_mtime, pinned=True)):
            pass    # the pinned attempt failed on this table: no new one (M1, Fable on R590)
        elif _mact == "pinned" and _mdrift:
            _trace.emit("gcode.reparse_table_midrun", reason=_mdrift,
                        tool=st.tool_number)
            gw_state._bulk.schedule_refresh(st.active_file, "midrun:" + _mdrift,
                                   _spawn_preview_task, pinned=True,
                                   run=_run_for_pin(st.active_file), program_id=st.program_id)
        elif _mact == "stale" and _mdrift and _mwhy:
            # No faithful re-parse before idle: the viewer keeps the
            # path muted and says why (MR-I04).
            gw_state._bulk.mark_table_stale(_mdrift, _mwhy)
    elif (
        # TLO drift edge (W2 P4): the per-line limit flags bake the
        # parse-time tool table, so a toolsetter re-measure after
        # load leaves them stale (11,532 false Z-max flags live).
        # Idle-gated — never reparse under a run (the client's
        # parse_tlos hint covers that window) — and debounced to one
        # check per 2 s so MDI/touch-off sequences settle first.
        # The rotary / kins / WCS-offset edges below share this
        # gate. They used to sit under `published_tlo is not None`
        # too, so a payload whose __TLO__ line was absent or
        # malformed never re-seeded its rotary pose at all.
        st.active_file and _pub_active and drift_gate_open(   # (drift of the active program's own publication — P2b-F1-1)
            st.active_file, gw_state._bulk.refresh_running, gw_state._bulk.preview_available(),
            st.interp_state == linuxcnc.INTERP_IDLE, st.current_vel,
            time.monotonic() - gw_state._bulk.tlo_check_ts)
        # P2b-3: no input action held or observed, all clients, and
        # the debounce from its OBSERVED end
        and _actions_quiet()
    ):
        gw_state._bulk.inputs_looked_at()
        _drift = None
        _dd_unsettled = False   # an edge still settling decides nothing yet (P2b-2)
        _tlo_meta = gw_state._bulk.published_tlo
        if _tlo_meta is not None:
            _tt_cur, _rows = gw_tools._tool_table_now(_tlo_meta)
            _drift = evaluate_tlo_drift(
                _tlo_meta, _tt_cur, st.tool_number, table_rows=_rows)
            if _drift is None:
                # The START tool state (VP-I20): the next run starts
                # under the live applied offset — any actual change
                # is VERIFIED by a parse at it, published only when
                # a consumer would see a difference (bulk_pipeline).
                _drift = evaluate_start_drift(
                    _tlo_meta, gw_state._bulk.tool_basis, gw_state._bulk.live_start(st))
        if _drift is None:
            # Rotary-pose drift (W6): the payload poses every
            # uncommanded-rotary segment at the PARSE-time pose; a
            # run that parks the table tilted makes that stale (the
            # sim then shows an orient sweep the next run will not
            # perform — the arc-vs-plunge class). Same idle gate and
            # debounce; reparse re-seeds from the current pose.
            # SETTLE GUARD: interp is IDLE while jogging, so drift
            # alone would reparse every 2 s DURING a rotary jog and
            # the preview chases the head in laggy snaps (operator-
            # caught). Fire only once the pose has held still for a
            # full debounce interval, and never while the trajectory
            # reports motion.
            _rdrift = evaluate_rotary_drift(
                gw_state._bulk.published_rotary_seed, st.rotary_abc)
            _rsettled = (
                not st.current_vel
                and rotary_drift_settled(
                    gw_state._bulk.rotary_check_prev, st.rotary_abc)
            )
            gw_state._bulk.pose_seen(st.rotary_abc)
            _dd_unsettled = bool(_rdrift and not _rsettled)
            if _rdrift and _rsettled:
                _trace.emit("gcode.reparse_rotary_drift",
                            reason=_rdrift,
                            seed=gw_state._bulk.published_rotary_seed,
                            live=st.rotary_abc)
                _drift = _rdrift
            elif _rdrift is None:
                # Switchkins drift (fifth freshness input): the
                # payload's segment modes start from the PARSE-time
                # switchkins type (and, in TOOL kins, its plane
                # frame). An M428/M430 or G53.x/G69 issued after
                # load — or a program parking the machine in TOOL
                # kins — makes that stale (the 855-unit class). A
                # type/frame change is a discrete step (no settle
                # needed); same idle gate and 2 s debounce.
                _kdrift = evaluate_kins_drift(
                    gw_state._bulk.published_kins_seed, st.kins_type,
                    _live_kins_frame_of(st))
                if _kdrift:
                    _trace.emit("gcode.reparse_kins_drift",
                                reason=_kdrift,
                                seed=gw_state._bulk.published_kins_seed,
                                live=st.kins_type)
                    _drift = _kdrift
                else:
                    # WCS-offset drift: a touch-off changes the
                    # offsets the payload's abc peel and soft-limit
                    # flags were baked with, with NO pose change —
                    # no other edge sees it (live-caught: Zero All
                    # on a tilted head wrote the rotary pose into
                    # G54's rotary offsets; the client re-added
                    # them onto the payload's unpeeled values and
                    # the sim posed A at double the real angle).
                    # Burst-settled: a multi-G10 Zero All reparses
                    # once, after the last write.
                    _wflat = wcs_offset_flat_from_table(
                        st.wcs_table, st.g92_offset)
                    _wdrift = evaluate_wcs_offset_drift(
                        gw_state._bulk.published_wcs_off, _wflat)
                    _wsettled = (_wflat is not None
                                 and _wflat == gw_state._bulk.wcsoff_check_prev)
                    gw_state._bulk.offsets_seen(_wflat)
                    _dd_unsettled = bool(_wdrift and not _wsettled)
                    if _wdrift and _wsettled:
                        _trace.emit("gcode.reparse_wcsoff_drift",
                                    reason=_wdrift)
                        _drift = _wdrift
                    elif _wdrift is None or not _wsettled:
                        # Soft-limit window drift (2026-09-12): the
                        # payload's per-line records and per-vertex
                        # outside flags were checked against the
                        # LIVE joint window at parse time; a runtime
                        # window change (ini.N.* pins) makes both
                        # stale. Fires only for a live-sourced
                        # window, so it cannot loop.
                        _ldrift = evaluate_limits_drift(
                            gw_state._bulk.published_limits, st.joint_limits,
                            gw_facts._axes_from_mask(int(getattr(st, "axis_mask", 0) or 0)))
                        if _ldrift:
                            _trace.emit("gcode.reparse_limits_drift",
                                        reason=_ldrift)
                            _drift = _ldrift
        elif _drift:
            _trace.emit("gcode.reparse_tlo_drift", reason=_drift,
                        tool=st.tool_number)
        # The toolsetter basis (M600 plan, section 2): read the values
        # back once while unconfirmed, re-parse when they changed.
        _ts_reason = _ts_poll(st)
        if not _drift and _ts_reason:
            _drift = _ts_reason
            _trace.emit("gcode.reparse_toolsetter", version=gw_toolsetter._ts_basis_version)
        if _drift:
            _de = _drift_edge(st, st.active_file, _drift, _ts_reason)
            if _de == "scheduled":
                gw_drift._dd_decide("parse", gw_state._bulk.last_scheduled_job)
            elif _de == "failed":
                gw_drift._dd_decide("none")   # no parse comes: the attempt failed on these inputs (M1)
        elif not _dd_unsettled and _ts_hold_reason(st) is None:
            gw_drift._dd_decide("none")   # a complete evaluation: no edge (P2b-2)
    elif not st.active_file and (gw_state._bulk.last_file is not None
                                 or gw_state._bulk.preview_available()):
        # Unload: one contract (clear_preview — it was dead code
        # diverged from an inline copy here). The preview_available
        # term keeps the branch reachable when the keys were cleared
        # by something other than an unload.
        gw_start._calc_gen.new_program("unload")   # P2b-3: a late parse end publishes nothing
        gw_state._bulk.cancel_inflight("unload")
        gw_state._bulk.clear_preview()
        gw_state._bulk.no_reparse()
    return file_changed, _now


#: the debounce after an input action's observed end (the drift gate's 2 s)
ACTION_QUIET_S = 2.0


def _actions_quiet() -> bool:
    """No input action held or observed (all clients) and ACTION_QUIET_S
    since the last one's observed end — the idle parse's restart condition
    (P2b-3). The handler's return is no end: its observers own the action."""
    q = gw_lane._actions.quiet_s()
    return q is not None and q >= ACTION_QUIET_S


def _restart_wait(st, file_changed: bool) -> Optional[str]:
    """Why a parse restart (reparse_pending) waits this tick — None: it may
    start (P2b-3). A real LOAD — a new program generation whose parse has not
    been spawned yet — never waits. Every RESTART (a schedule of the same
    program generation again, whatever reason cancelled it) waits for the
    input actions' observed end and the debounce, then for the interpreter
    idle and the machine still: it reads live inputs, and an unpinned parse
    never starts under a run (a program start's switch to AUTO begins a
    generation). `file_changed` alone is no load (Codex R446/R447 MT-I28): it
    compares with the last PUBLISHED path and stays true through a first load
    whose parse was cancelled unpublished — by a discard or a rotary edge
    alike (the preview waits, named; Cycle Start is not blocked)."""
    if gw_state._bulk.unloading:
        return "unloading"
    # a real LOAD: a new program generation whose parse has not been spawned
    # yet — bound to the program's identity, never to a reason's text
    # (Codex R447 MT-I28 A: a rotary cancel of the first load's parse
    # carried "rotary:A" and the restart ran under the program). Only a
    # load THIS process wrote (P2b-F1-1: a restored record is a restart), and
    # it skips the actions' quiet window only — never the run or a move
    # (Codex R450 MT450-01: a first parse held by the rotary settle, then
    # Cycle Start, read its live basis under the run).
    if not (file_changed and _own_load_unparsed()) and not _actions_quiet():
        return gw_lane._actions.busy() or "debounce"
    if not (st.interp_state == linuxcnc.INTERP_IDLE and not st.current_vel):
        return "not_idle"   # a parse reads live inputs: never under a run or a move
    return None


# ---- The wait for a program's own preview (P2b-F1-3, Codex R449 MT449-03) ----
# While the active program has no publication of its own and no parse of it
# is scheduled or running, the status names EVERY reason that holds it, every
# frame — recomputed each poll tick from the conditions themselves (no
# deadline, no countdown); a new load replaces it (another identity), its
# job's schedule ends it (`preview_refresh` names that job from then on), an
# unload ends it. The record decides nothing; the page's guard ends only
# with matching data.
_preview_wait: Optional[Dict[str, Any]] = None


def _preview_wait_tick(st, file_changed: bool, now: float) -> None:
    global _preview_wait
    pid = st.program_id
    if not pid or not st.active_file or gw_state._bulk.published_program == pid:
        _preview_wait = None
        return
    inf, sch = gw_state._bulk.inflight, gw_state._bulk.scheduled
    if gw_state._bulk.refresh_running and ((inf is not None and gw_state._bulk.program_id_of(inf.get("gen")) == pid)
                                  or (inf is None and sch is not None and sch.get("program_id") == pid)):
        _preview_wait = None   # its parse is scheduled or running: preview_refresh names it
        return
    reasons = preview_hold_reasons(
        unloading=gw_state._bulk.unloading, skip_quiet=bool(file_changed) and _own_load_unparsed(),
        busy=gw_lane._actions.busy_all(), quiet=_actions_quiet(),
        interp_idle=st.interp_state == linuxcnc.INTERP_IDLE, current_vel=st.current_vel,
        rotary_settled=rotary_hold_settled(gw_state._bulk.rotary_hold, st.rotary_abc, now))
    prev = _preview_wait
    end = gw_state._bulk.last_unpublished_end
    _preview_wait = {
        "program_id": pid, "file": os.path.basename(st.active_file), "reasons": reasons,
        "since_ms": prev["since_ms"] if prev is not None and prev.get("program_id") == pid else int(time.time() * 1000),
        **({"last_end": {"job": end["job"], "why": end["why"]}}
           if end is not None and end.get("program_id") == pid else {}),
    }


def _preview_wait_status() -> Optional[Dict[str, Any]]:
    """The status wire's `preview_wait` (P2b-F1-3): the record, in every
    frame while it holds."""
    w = _preview_wait
    return dict(w) if w is not None else None


def _own_load_unparsed() -> bool:
    """The active program is a load THIS process wrote whose program
    generation has not spawned a parse yet (P2b-F1-1)."""
    prog = gw_state._status_runtime.program.view
    return prog.own and prog.program_id(gw_state._TRIP_EPOCH) is not None and gw_state._bulk.spawned_program_gen != prog.gen


def _parse_begin_refusal() -> Optional[str]:
    """The begin admission of an unpinned parse (P2b-F1-1 V5a, Codex R450
    MT450-01; R451: the fresh-read pattern of _controller_capture_state): a
    CURRENT controller read — the interpreter idle and the machine standing,
    else why not. A poll that failed, or a field it did not deliver, is no
    read: refused ("unread") — never the last poll's values."""
    try:
        gw_link.link().stat.poll()
    except Exception as e:  # noqa: BLE001 - no poll: no begin
        _trace.emit_exc("gcode.begin_poll_failed", e)
        return "unread"
    interp = gw_link.safe_get("interp_state", None)
    still = motion_still_of(gw_link.safe_get("inpos", None), gw_link.safe_get("current_vel", None))
    if interp is None or still is None:
        return "unread"
    if interp != linuxcnc.INTERP_IDLE:
        return "running"
    if not still:
        return "moving"
    return None


def _run_for_pin(file: Optional[str]) -> Optional[Dict[str, Any]]:
    """The run a pinned parse of `file` belongs to: the run basis when it is
    verified, sent and of that program — else None (the parse is no run's)."""
    rb = gw_start._run_basis
    if rb is None or not rb.get("verified") or rb.get("state") != "sent" or not file:
        return None
    # (both are the loaded program's path as its view gives it: compared as
    # they are — the status cycle asks, no file is resolved there)
    if rb.get("file") != file:
        return None
    # the run's program identity is the active one's (P2b-F1-1)
    if rb.get("program_id") is None or rb.get("program_id") != gw_start._active_program_id():
        return None
    return rb


def _spawn_preview_task(coro):
    """spawn callable for BulkPipeline.schedule_refresh — the gateway's
    background-task registry + loop, kept out of bulk_pipeline."""
    task = asyncio.create_task(coro)
    gw_state.register_bg_task(task)
    return task


#: the longest the toolsetter edge waits for its read-back (P2a-2): a read-back
#: that is not admitted may retry, the hold ends this long after the booking
TS_HOLD_MAX_S = 30.0


async def _ts_read_back(file: str, attempt: Optional[tuple], lk: Optional[gw_link.Link]) -> None:
    """A confirmed read of the toolsetter values (the G30 contract): the
    interpreter writes every line of the parameter file from its own values
    at a synch (_synch_interp_params; rs274ngc_pre.cc save_parameters), a
    NEW inode proves the fresh file (a failed write keeps it). Nothing is
    written to the machine. Under _cmd_lock then _var_file_lock; an abort cancels it
    (_preempt_inflight). A failure leaves the basis as it was, said. `lk`: the
    Link the poll planned it on — it synchs there or not at all (stage 3a)."""
    # the same synch confirms the probe's values (P5), and the offset records
    # the page shows (3b-2 D)
    records = range(1, 10) if gw_zeros._records_an_angle() else range(0)
    keys = [str(k) for k in (*sorted(gw_lane._REMAP_KEYS), *gw_zeros._wcs_record_keys(records))]
    if attempt is None:
        attempt = gw_toolsetter._ts_attempt_key()   # a direct call; the poll passes the one it created
    try:
        async with gw_turn._errand_turn():
            async with gw_lane._file_turn(gw_params._get_var_file_lock()):
                # the parameter file, the synch's mode check, the synch, its
                # wait, the file read AND the booking on ONE Link (package 2b,
                # Codex R359 / R360 VM-I06): a completion whose Link was
                # replaced meanwhile books nothing
                if lk is None or not gw_link._link_is_current(lk):
                    raise gw_link.NotConnected(gw_link.LINK_CHANGED)
                with gw_link._pinned_link(), gw_state._follow_up("toolsetter_read_back", lk, gw_lane._CALL_SYNCH):
                    path = await gw_state._beside(gw_state._resolve_var_file_path)
                    if not path:
                        _trace.emit("toolsetter.read_back_failed", level="warn", why="no parameter file")
                        gw_toolsetter._ts_readback_ended(attempt, "failed")
                        return
                    ino0, _ = await gw_params._var_file_thread(read_var_snapshot, path, keys)
                    rc, how = await gw_params._synch_interp_params()
                    if rc != getattr(linuxcnc, "RCS_DONE", 1):
                        _trace.emit("toolsetter.read_back_failed", level="warn", why="not synched", rc=rc, how=how)
                        gw_toolsetter._ts_readback_ended(attempt, "failed")
                        return
                    ino1, vals = await gw_params._var_file_thread(read_var_snapshot, path, keys)
                    if ino1 == ino0:
                        _trace.emit("toolsetter.read_back_failed", level="warn", why="not saved")
                        gw_toolsetter._ts_readback_ended(attempt, "failed")
                        return
                    owner = gw_link.link()     # the owner, admitted again for the booking (no await between)
                    gw_toolsetter._ts_book({k: vals.get(str(k)) for k in TOOLSETTER_BASIS_KEYS}, "read")
                    gw_lane._probe_book.book({k: vals.get(str(k)) for k in PROBE_KEYS}, "read", owner.seq, "read")
                    gw_zeros._wcs_records_adopt(owner, records, vals)
                    gw_toolsetter._ts_readback_ended(attempt, "confirmed")
    except gw_lane._NOT_WRITTEN as e:
        # no connection, or its Link changed: the synch's own write refused
        # (_WriteRefused) — nothing synched and nothing booked; due again on
        # the next idle poll (the latch that keeps it to once per version and
        # program is released). Only for THESE: a file PermissionError is the
        # file's (below) and keeps the latch (Fable's check of f4ba0f31).
        gw_toolsetter._ts_readback_due_again()
        gw_toolsetter._ts_readback_ended(attempt, "not_admitted")
        _trace.emit("toolsetter.read_back_failed", level="warn", why="link", exc=type(e).__name__, msg=str(e))
        return
    except OSError as e:
        gw_toolsetter._ts_readback_ended(attempt, "failed")
        _trace.emit("toolsetter.read_back_failed", level="warn", why="file", exc=type(e).__name__, msg=str(e))
        return
    except asyncio.CancelledError:
        # an abort ended it (_preempt_inflight): this attempt confirmed nothing
        gw_toolsetter._ts_readback_ended(attempt, "aborted")
        raise
    _trace.emit("toolsetter.read_back", file=os.path.basename(file), version=gw_toolsetter._ts_basis_version,
                state=toolsetter_basis_view(gw_toolsetter._ts_basis)["state"])


def _machine_on_in_auto(st) -> bool:
    """The machine ON in AUTO, as the STATUS PAYLOAD says it (Fable's merge
    check of P2a): `enabled` is STAT.enabled — task state ON, the payload
    carries no task_state — and `task_mode`. The payload's `state` is
    STAT.state, the RCS execution status (DONE / EXEC / ERROR), never
    STATE_ON: a test on it was dead. LinuxCNC takes no synch there (Codex
    R118); the synch itself stays the authority (_synch_interp_params)."""
    return getattr(st, "enabled", None) is True and getattr(st, "task_mode", None) == linuxcnc.MODE_AUTO


def _ts_read_back_due(st) -> bool:
    """Read the values back now? A loaded program that runs the routine, a
    basis not confirmed, once per (basis version, program), the machine
    standing with no command in flight (idle gate: the caller)."""
    pts = gw_state._bulk.published_toolsetter
    if not pts or not pts.get("routine") or gw_state._bulk.last_file != st.active_file or not gw_state._bulk.published_is_active():
        return False
    if toolsetter_basis_view(gw_toolsetter._ts_basis)["state"] == "confirmed":
        return False
    if gw_toolsetter._ts_readback_tried == gw_toolsetter._ts_attempt_key():
        return False
    if gw_toolsetter._ts_readback_task is not None and not gw_toolsetter._ts_readback_task.done():
        return False
    # Machine ON in AUTO, LinuxCNC takes no synch (Codex R118 VP-I71): not due
    # there — it becomes due once the task leaves AUTO, not tried in vain
    if _machine_on_in_auto(st):
        return False
    if gw_lane._due_refusal(gw_link.current_link(), still=True) is not None:
        return False           # not begun at an error: due again once the controller rests
    return not (gw_link._get_cmd_lock().locked() or gw_start._rfl_busy() or gw_lane._jogs.rows or st.current_vel)


def _ts_poll(st) -> Optional[str]:
    """The idle drift block's toolsetter step: start the read-back when it is
    due; the re-parse reason when the published parse read another input —
    unless the edge is HELD for the read-back (P2a-2): the tick that starts
    the read-back never reports the drift it is about to confirm away."""
    if _ts_read_back_due(st):
        # the attempt and its identity taken HERE, at the task's creation
        # (Codex R430 MT-I15): a cancel before its first step still ends it
        attempt = gw_toolsetter._ts_attempt_key()
        gw_toolsetter._ts_readback_begins(attempt, _ts_read_back(st.active_file, attempt, gw_link.current_link()))
    reason = gw_toolsetter._ts_drift_reason()
    if reason is None or _ts_hold_reason(st) is not None:
        return None
    return reason


def _drift_edge(st, active_file: str, drift: str, ts_reason: Optional[str]) -> str:
    """An idle drift edge fired: "held" or "scheduled" (or "busy": a parse
    runs). The 30 s hold for EVERY idle edge (P2b-2, Codex R439 answer 3):
    owned by the one open confirmation — the read-back of the booking that
    left the toolsetter basis assumed, its anchor; another edge firing again
    and again never moves it; past it the edge parses, the basis named
    assumed. The toolsetter's own reason is held in _ts_poll already."""
    if drift != "toolsetter" and _ts_hold_reason(st) is not None:
        gw_toolsetter._ts_hold_note(gw_toolsetter._ts_attempt_key(), "edge_held", drift)
        return "held"
    # M1 (Fable on R590): a failed attempt of this program on the same live
    # inputs still stands — the drift against the publication is that
    # failure's, no new attempt. Asked BEFORE scheduling: the job-start check
    # comes after the schedule and the source hash, so a level edge would
    # hash the file and flip `preview_refresh` every debounce period.
    if gw_state._bulk.failed_attempt is not None:
        if gw_state._bulk.failed_holds(getattr(st, "program_id", None), active_file, _program_time(active_file).value):
            return "failed"
    # The specific edge ("wcsoff:G54:x", "rotary:A", "kins:type", "tlo:…") is
    # the reason the trace and the operator's banner carry — not the bare
    # "drift" it used to be.
    return "scheduled" if _schedule_drift_refresh(active_file, drift, ts_reason,
                                                  program_id=getattr(st, "program_id", None)) else "busy"


def _schedule_drift_refresh(active_file: str, drift: str, ts_reason: Optional[str],
                            program_id: Optional[str] = None) -> bool:
    """Schedule the idle drift re-parse for `drift`. A toolsetter reason
    books its attempt (once per revision and program); when ANOTHER edge
    takes the parse while the toolsetter input differs too, that parse
    reads the current toolsetter input as well — the reason is said
    (`gcode.reparse_toolsetter_masked`, never hidden behind the other edge)
    and its attempt booked (P2a, Codex R428). `program_id`: the status's
    identity of `active_file` — the job is bound to it (Codex R452 MT-I29)."""
    if not gw_state._bulk.schedule_refresh(active_file, drift, _spawn_preview_task, program_id=program_id):
        return False
    if drift == "toolsetter":
        gw_toolsetter._ts_reparse_asked()
    elif ts_reason:
        _trace.emit("gcode.reparse_toolsetter_masked", by=drift, version=gw_toolsetter._ts_basis_version)
        gw_toolsetter._ts_reparse_asked()
    return True


def _ts_hold_reason(st) -> Optional[str]:
    """Why the toolsetter edge waits now, or None (P2a-2, Codex R427/R428):
    the basis is ASSUMED and the one read-back of this attempt (revision,
    program) has not ended — whether it runs, or is not due for a passing
    reason (a write, a jog, motion, RFL). Its booked outcome ends the hold:
    failed or aborted → one parse; not_admitted retries, but the hold ends
    TS_HOLD_MAX_S after the booking that left the basis assumed (the anchor
    never moves with polls or retries). Not held: a confirmed basis, an
    unknown or unset one (nothing a read-back confirms), the machine ON in
    AUTO (no synch there, Codex R118)."""
    if toolsetter_basis_view(gw_toolsetter._ts_basis)["state"] != "assumed":
        return None
    if _machine_on_in_auto(st):
        return None
    key = gw_toolsetter._ts_attempt_key()
    outcome = gw_toolsetter._ts_readback_outcomes.get(key)
    if outcome in ("failed", "aborted", "confirmed"):
        gw_toolsetter._ts_hold_note(key, "ended", outcome)
        return None
    anchor = gw_toolsetter._ts_hold_anchor
    if anchor is None or anchor[0] != gw_toolsetter._ts_basis_version:
        gw_toolsetter._ts_hold_note(key, "ended", "no_anchor")
        return None
    if time.monotonic() - anchor[1] >= TS_HOLD_MAX_S:
        gw_toolsetter._ts_hold_note(key, "ended", "cap")
        return None
    why = "not_admitted" if outcome == "not_admitted" else "read_back"
    gw_toolsetter._ts_hold_note(key, "held", why)
    return why
