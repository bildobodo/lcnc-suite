#!/usr/bin/env python3
"""Subprocess: parse a G-code file via LinuxCNC's RS274NGC interpreter.

Reads a msgpack context from stdin, writes a msgpack result to stdout.
Isolated from the gateway's event loop by an OS process boundary — the
gateway awaits this process via asyncio.create_subprocess_exec while its
own _heartbeat_loop continues to tick.

Context shape (msgpack dict):
  file:        absolute path to .ngc/.nc
  ini_path:    LinuxCNC INI path (read for RS274NGC.PARAMETER_FILE,
               AXIS_0..2.MAX_VELOCITY, EMCIO.RANDOM_TOOLCHANGER)
  units:       "mm" | "in" (machine linear units)
  var_patches: { "<param_num>": "<float_str>", ... } — rotation patches
               applied to the temp parameter file before parse
  g5x_index:   1..9, live active WCS. Forced into the interpreter via an
               initcode so the preview matches the controller when the
               program doesn't explicitly select a WCS (param 5220 on
               disk is stale — LinuxCNC only writes it at shutdown).

Result shape (msgpack dict):
  feed:        [[x, y, z], ...]   work-coord polyline (feed moves)
  feed_lines:  [lineno, ...]      parallel line numbers for feed
  feed_seq:    [seq, ...]         global execution-order sequence per point;
               feed and rapid each ascending — merging the two streams on
               seq reconstructs true program order (scrub track, stage 2)
  rapid:       [[x, y, z], ...]   work-coord polyline (rapid moves)
  rapid_lines: [lineno, ...]      parallel line numbers for rapid
  rapid_seq:   [seq, ...]         see feed_seq
  rapid_ustart: u8 per rapid point (schema 6, only when any set): 1 = the
               point is a suppressed first-move ENDPOINT — the segment into
               it is an unknown path (client brk semantics), the vertex is
               a real commanded pose with 0 s / 0 dist
  feed_cline / rapid_cline: u16 per point (schema 7, only when any span
               attributed): the text-verified UNIQUE main-file call/trigger
               line of the marked sub span the point sits in; 0 = none
  stats:       { feedMoves, rapidMoves, linearMoves, arcMoves, feedDist,
                 rapidDist, linearDist, arcDist, feedTime, rapidTime,
                 totalTime, feedRates, toolChanges, toolsUsed, unit,
                 fileSize }  or None
  bounds:      { min: [x,y,z], max: [x,y,z] }  or None — cut envelope
               (X/Y over feed+rapid, Z over feed only)
  motion_bounds: same shape or None — full feed+rapid envelope (overflow)
  violations:  [{line, axis, value, limit, kind}, ...] per-line soft-limit
               overtravels (all axes incl. rotary, joint-side w/ TLO), capped
               at 200 — or None when the INI has no MIN/MAX_LIMIT to check
               against (unchecked ≠ clean)
  violations_total: distinct (line, axis) violation count before the cap
  feed_dep / rapid_dep, *_dep_basis, *_dep_f, start_believed: the program's
               start-dependent beginning (parity-ef plan E8, see the emission)
"""

import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
from itertools import chain
from typing import List, Optional, cast

import msgspec
import numpy as np
import linuxcnc
import gcode

import lcnc_trace as _trace
_trace.init("gcode_parse_worker")

# Ensure local-dir imports resolve when invoked from anywhere
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gcode_canon
from gcode_canon import PreviewCanon, apply_var_patches
import threading

# ── M1 (machine day 2026-12-05): the witnesses after the read ──
# The read phase is witnessed by check_abort (gcode_canon `TICK`); every
# later phase says its start once (`PHASE`) and its long loops count
# (`progress`); a reporter thread writes `PROGRESS` once a second ONLY when
# the count moved — a loop that makes no progress falls silent, a plain
# heartbeat would not. All of it goes to the witness pipe (gcode_canon.witness).
_PROG = [None, 0]          # [phase, count]
# The work bounds (gcode_canon.PreviewCanon.seg_cap / quiet_ticks): the
# gateway passes them in LCNC_PREVIEW_WORK_BOUNDS (main) — never in the
# context, which is the parse's identity; a probe may name them in the
# context's `work_bounds` instead.
WORK_BOUNDS: dict = {}


def phase(name: str) -> None:
    """A real phase change: one PHASE witness (a repeated name is none)."""
    if _PROG[0] != name:
        _PROG[0] = name
        gcode_canon.witness(f"PHASE\t{name}")


def progress(k: int = 1) -> None:
    _PROG[1] += k


# the long limit checks in gateway_util witness through the same count
# (R585 MT-I93: the world / TRSRN inverse-kinematics samples)
import gateway_util as _gateway_util  # noqa: E402
_gateway_util.PROGRESS_HOOK = progress


def _report(stop: threading.Event, interval: float) -> None:
    last = _PROG[1]
    while not stop.wait(interval):
        n = _PROG[1]
        if n != last:
            last = n
            gcode_canon.witness(f"PROGRESS\t{_PROG[0]}\t{n}")


def start_reporter(interval: float = 1.0) -> threading.Event:
    stop = threading.Event()
    threading.Thread(target=_report, args=(stop, interval), daemon=True, name="m1-witness").start()
    return stop
from gateway_util import (
    scan_tool_stats, read_axis_limits, check_limit_violations,
    live_joint_limits, segment_outside_flags, trsrn_segment_outside_flags,
    world_segment_outside_flags, reduce_outside_flags,
    check_limit_violations_world, merge_violation_records,
    wcs_basis_terms, parse_kins_config, kins_type_flags,
    kins_nonidentity_flags, kins_frame_indices, check_limit_violations_trsrn,
    kins_marker_policy, mode_boundary_indices, event_boundary_indices,
    classify_motion_lines, line_trust_flags, resolve_sub_indices,
    attribute_sub_callers, resolve_sub_callers, refusal_payload, main_file_tool_changes, limit_scope_of,
    main_file_event_lines,
    read_var_snapshot, TOOLSETTER_BASIS_KEYS, toolsetter_assigned_keys,
    foreign_m600_codes, m_code_lines, RemapEnv, remap_reach_lines,
    insert_flip_relabels, read_var_wcs_rows, wcs_event_rewritten,
    wcs_rewrite_targets, ustart_start_tuple, dep_nan,
    PREVIEW_SCHEMA, should_ship_abc, rotary_sync_initcode,
    rotary_seed_values, override_rotary_position,
    rotary_word_lines, first_rotary_commands, seq_boundary_indices, band_anchor_indices,
    list_change_indices,
    position_write_lines, position_read_lines, suite_python_reads,
    LINE_RAPID, LINE_FEED, LINE_EITHER,
    seed_kins_events, program_end_kins_type, wcs_offset_flat_from_var,
    seeded_tool_meta, seeded_spindle_row, PIN_UNSUPPORTED_EXIT,
    start_tlo_seed, start_tlo_initcode, percent_delimiter_line,
    compare_preview_payloads,
    find_unmarked_subs, resolve_subroutine_dirs,
)


_EMPTY = {"feed": [], "feed_lines": [], "rapid": [], "stats": None,
          "violations": None, "violations_total": 0,
          "parse_error": None, "error_line": None,
          "preview_schema": PREVIEW_SCHEMA}

# RDP decimation tolerance in machine units (mm or in — caller passes the
# scaled epsilon). 0.005 mm is sub-pixel at typical viewport zoom (~0.2
# mm/pixel) and well below the chord error CAM posts emit (typically
# 0.01-0.1 mm). Keeps visual parity while collapsing collinear runs.
_RDP_EPS_MM = 0.005


def _turning_points(q, w2):
    """Indices (of `q`) where a course turns back: along its own chord
    q[0] → q[-1], or on the step before (by more than a right angle — to and
    fro ACROSS the chord, which its own direction does not see). Between two of
    them the points run one way. `q`: the TRANSMITTED values — f32, held in f64
    — of the chord's points in order, one row each; `w2`: the squared weight of
    each column (the rotary columns in pose units). Exact: what is compared is
    the sign of a product of two differences of transmitted values, computed in
    f64 and, where its terms cancel to within the computation's own error, with
    rationals — a way back the wire carries is one however small, the error of
    the computation never is. A course that returns to its first point without
    such a turn turns at its farthest. Pure."""
    import fractions
    steps = np.diff(q, axis=0)

    def signs(a0, a1, b0, b1):
        # of (a1 - a0)·(b1 - b0) per row. The f64 error: at most 10 roundings
        # per term (two differences, two products, the weight, five additions)
        # of 2^-53 each — 16 taken; a single term has the sign it has
        terms = (a1 - a0) * (b1 - b0) * w2
        t = terms.sum(axis=1)
        doubt = (np.abs(t) <= 16 * 2.0 ** -53 * np.abs(terms).sum(axis=1)) & (np.count_nonzero(terms, axis=1) > 1)
        out = np.sign(t)
        for k in (int(i) for i in np.flatnonzero(doubt)):
            f = fractions.Fraction
            x = sum((f(b) - f(a)) * (f(d) - f(c)) * f(w)
                    for a, b, c, d, w in zip(a0[k].tolist(), a1[k].tolist(), b0[k].tolist(), b1[k].tolist(), w2.tolist()))
            out[k] = (x > 0) - (x < 0)
        return out

    moving = np.flatnonzero(steps.any(axis=1))          # steps that move; step k ends at q[k + 1]
    if not len(moving):
        return []
    a, b = moving[:-1], moving[1:]
    turns = {int(k) + 1 for k in a[signs(q[a], q[a + 1], q[b], q[b + 1]) < 0]}
    m = len(moving)
    along = signs(q[moving], q[moving + 1], np.broadcast_to(q[0], (m, q.shape[1])), np.broadcast_to(q[-1], (m, q.shape[1])))
    ahead = moving[np.flatnonzero(along)]               # … along or against the chord
    turns.update(int(k) + 1 for k in ahead[np.flatnonzero(np.diff(along[np.flatnonzero(along)]))])
    if not turns and not (q[-1] != q[0]).any():
        turns.add(int(np.argmax(((q - q[0]) ** 2 * w2).sum(axis=1))))
    return sorted(turns)


def _rdp_keep(points, anchors, eps_sq, times=None, wire=None, weights=None) -> List[int]:
    """Iterative RDP that preserves a set of anchor indices and the course of
    the motion: a chord replaces the points between its ends only when

      1. each lies within the tolerance of it,
      2. they run along it ONE WAY (Codex R487 H1): `G0 Z40 / Z-10 / Z15 /
         Z-5 / Z20` lies on the chord Z-10 → Z20 point for point, and driven
         as that chord it crossed a part once instead of three times, up to
         14 mm from where the machine was,
      3. with `times` (the stream's cumulative seconds) each was, at ITS time,
         within the tolerance of where the chord is at that time — the same
         line at two speeds is no chord. Both run straight and evenly between
         the points, so the bound holds at every time between them too.

    Rule 2 (_turning_points) is judged on the course as it SHIPS (`wire`,
    float32), exactly and without a tolerance (Codex R489: a bound from the
    largest coordinate took represented ways back for rounding, and a short
    chord was not asked). The rounding to f32 makes no way back of its own on a
    straight run: it is monotone in each coordinate, so a coordinate that only
    grows never shrinks on the wire.

    points  -- np.ndarray of shape (N, 3) or (N, 6), float64, in pose units
    anchors -- iterable of indices that must be kept, in any order
    eps_sq  -- squared chord tolerance
    times   -- np.ndarray of shape (N,), ascending, or None (no time axis: the
               client then times the path by its length — rules 1 and 2)
    wire    -- the same points as they ship, (N, 3) or (N, 6) float32 (None:
               `points` rounded)
    weights -- what one unit of each wire column is in pose units (None: 1)

    Returns: sorted list of kept indices.
    """
    n = len(points)
    if n <= 2:
        return list(range(n))
    keep = np.zeros(n, dtype=bool)
    keep[0] = True
    keep[-1] = True
    _a = np.fromiter(anchors, dtype=np.int64)
    keep[_a[(_a >= 0) & (_a < n)]] = True
    anchor_idx = np.flatnonzero(keep)
    if wire is None:
        wire = np.asarray(points, dtype=np.float32)
    w2 = np.ones(wire.shape[1]) if weights is None else np.asarray(weights, dtype=np.float64) ** 2
    gaps = np.flatnonzero(np.diff(anchor_idx) >= 2)
    for lo, hi in ((int(anchor_idx[g]), int(anchor_idx[g + 1])) for g in gaps):
        # Iterative RDP between anchors using an explicit stack — Python's
        # default recursion limit (1000) would blow on long anchored spans.
        stack = [(lo, hi)]
        while stack:
            i0, i1 = stack.pop()
            if i1 - i0 < 2:
                continue
            p0 = points[i0]
            p1 = points[i1]
            seg = p1 - p0
            seg_len_sq = float(np.dot(seg, seg))
            interior = points[i0 + 1:i1]
            rel = interior - p0
            if seg_len_sq > 0.0:
                along = (rel @ seg) / seg_len_sq
                t = np.clip(along, 0.0, 1.0)
                proj = p0 + t[:, None] * seg
                diff = interior - proj
            else:
                diff = rel
            dist_sq = (diff * diff).sum(axis=1)
            max_idx = int(np.argmax(dist_sq))
            if float(dist_sq[max_idx]) > eps_sq:
                splits = [i0 + 1 + max_idx]
            else:
                splits = _course_splits(points, times, i0, i1, seg, rel, eps_sq, wire, w2)
            if splits:
                keep[splits] = True
                ends = [i0, *splits, i1]
                stack.extend(zip(ends, ends[1:]))
    return [int(i) for i in np.flatnonzero(keep)]


def _course_splits(points, times, i0, i1, seg, rel, eps_sq, wire, w2):
    """Where a chord that lies within the spatial tolerance of its points must
    be split to keep their course (rules 2 and 3 of _rdp_keep); empty = it may
    stand. Every turning point at once (an axis run to and fro many times is
    one pass, not one per turn). Pure."""
    turns = _turning_points(wire[i0:i1 + 1].astype(np.float64), w2)
    if turns:
        return [i0 + k for k in turns]
    if times is not None:
        t0, t1 = float(times[i0]), float(times[i1])
        if t1 > t0:
            off = rel - ((times[i0 + 1:i1] - t0) / (t1 - t0))[:, None] * seg
            off_sq = (off * off).sum(axis=1)
            worst = int(np.argmax(off_sq))
            if float(off_sq[worst]) > eps_sq:
                # every point that is off even between its own neighbours (a
                # change of speed); else the worst one
                a, b, c = points[i0:i1 - 1], points[i0 + 1:i1], points[i0 + 2:i1 + 1]
                ta, tb, tc = times[i0:i1 - 1], times[i0 + 1:i1], times[i0 + 2:i1 + 1]
                dt = tc - ta
                u = np.divide(tb - ta, dt, out=np.zeros_like(dt), where=dt > 0)
                d = b - a - u[:, None] * (c - a)
                own = np.flatnonzero((d * d).sum(axis=1) > eps_sq)
                return [i0 + 1 + int(k) for k in own] if len(own) else [i0 + 1 + worst]
    return []

# g5x_index → RS274 WCS word. Interpreter starts in G54 unless the initcode
# selects another; param 5220 on disk is stale until LinuxCNC shutdown, so
# relying on the var file would produce a preview that doesn't match the
# active WCS the operator is running under.
_WCS_CODES = {
    1: "G54", 2: "G55", 3: "G56", 4: "G57", 5: "G58",
    6: "G59", 7: "G59.1", 8: "G59.2", 9: "G59.3",
}


#: Canonical 9-slot indices whose offsets are LENGTHS (X Y Z … U V W). A B C
#: are angles and never scale with the machine's linear unit.
_LINEAR_OFFSET_SLOTS = frozenset((0, 1, 2, 6, 7, 8))


def _basis_to_machine(vals, unit_scale):
    """Canon offsets (inches) -> machine units, leaving the rotary slots alone."""
    return [v * unit_scale if i in _LINEAR_OFFSET_SLOTS else v
            for i, v in enumerate(vals)]


#: a main-file line that hands execution to another routine — an o-word call
#: or M98 (P4-7, Codex R437 MT-I21): an error reported there may be the
#: called routine's, whatever the numbers say
_CALL_LINE = re.compile(r"o\s*(<[^>]*>|\d+)\s*call\b|\bm\s*0*98(?![0-9])", re.I)
_NGC_COMMENT = re.compile(r"\([^)]*\)|;.*$")


def _main_line_text(canon, n: int) -> Optional[str]:
    try:
        with open(canon.main_file, "rb") as f:
            lines = f.read().split(b"\n")
    except OSError:
        return None
    return lines[n - 1].decode("utf-8", "replace") if 1 <= n <= len(lines) else None


def proven_error_line(canon) -> Optional[int]:
    """The MAIN file's line a parse error stands on — only where its origin
    is proven (P4-7, measured on the real interpreter 2026-11-22/23):
    1. the interpreter's main context (no call, no remap, the main file) at
       sequence number N >= 1, AND the failing block's byte offset inside
       line N of the main file;
    2. N is not the line of the LAST call: after an error in a CALLED file
       the interpreter unwinds to its caller — filename, call level and
       sequence number the caller's, the block offset possibly the called
       file's, which can fall inside the call line by number alone (Codex
       R437 MT-I21: "G21 G90 / o<bad_sub> call / M2" named line 2). The
       caller's frame (sub_context[0]) keeps the line it called from: equal
       to N, the error may be the called routine's — no line;
    3. line N is no call line (an o-word call, M98) — the minimum rule.
    A frame an earlier call left behind names an earlier line and proves
    nothing either way. Otherwise no line. None outside a parse's
    interpreter."""
    t = gcode_canon.interp_this()
    if t is None or getattr(canon, "main_file", None) is None:
        return None
    try:
        n = int(t.sequence_number)
        if n < 1 or int(t.call_level) != 0 or int(t.remap_level) != 0:
            return None
        if not canon._is_main(t.filename):
            return None
        at = canon._byte_line(int(t.blocks[0].offset) + 1)
        caller = t.sub_context[0]
        called_from_here = canon._is_main(caller.filename) and int(caller.sequence_number) == n
    except (AttributeError, IndexError, TypeError, ValueError):
        return None
    if at != n or called_from_here:
        return None
    text = _main_line_text(canon, n)
    if text is None or _CALL_LINE.search(_NGC_COMMENT.sub("", text)):
        return None
    return n


def parse(ctx: dict) -> dict:
    filename = ctx.get("file") or ""
    ini_path = ctx.get("ini_path")
    machine_units = ctx.get("units", "mm")
    var_patches = ctx.get("var_patches") or {}
    g5x_index = ctx.get("g5x_index")

    if not filename or not os.path.isfile(filename) or not ini_path:
        return _EMPTY

    ini = linuxcnc.ini(ini_path)
    random_tc = int(ini.find("EMCIO", "RANDOM_TOOLCHANGER") or 0)

    # The tool table's file time BEFORE the status read (operator
    # 2026-09-29): a G10 L1 writes the file and io reloads STAT.tool_table
    # separately — read after the poll, a parse could take the OLD rows and
    # the NEW time, and the drift edge (time equal) would never re-fire.
    # Read before it, the worst case is a newer table than its time, which
    # re-fires once (the `table_row` signal settles it either way).
    _tt_file = ini.find("EMCIO", "TOOL_TABLE")
    _tt_path = None
    _tt_mtime = None
    if _tt_file:
        _tt_path = os.path.normpath(os.path.join(
            os.path.dirname(os.path.abspath(ini_path)),
            os.path.expanduser(_tt_file)))
        try:
            _tt_mtime = os.path.getmtime(_tt_path)
        except OSError:
            _tt_mtime = None   # honest None — the drift edge skips mtime then

    # Reader-only STAT — shared memory allows multiple readers; no conflict
    # with the gateway's STAT in the parent process.
    s = linuxcnc.stat()
    s.poll()
    seed_tool = ctx.get("seed_tool")
    if seed_tool and random_tc:
        # A random toolchanger maps tools to pockets through the run's own
        # swaps — the start state cannot be pinned faithfully here, so a
        # pinned parse refuses and the gateway keeps the stale-marked
        # preview (Codex R40 MR-I01).
        print("__PIN_UNSUPPORTED__\trandom toolchanger", file=sys.stderr, flush=True)
        sys.exit(PIN_UNSUPPORTED_EXIT)
    canon = PreviewCanon(s, random_tc)
    # M600 (docs/reviews/m600-preview.plan.md): the gateway's word that the
    # toolsetter values the routine would read are not known — then nothing
    # is predicted from the routine's start (gcode_canon.probe_events).
    # The toolsetter BASIS the gateway booked (plan section 2): the values the
    # interpreter took over or a confirmed read showed, patched into the
    # parameter copy below; why the routine cannot be predicted (unknown or
    # never stored values), else None.
    _ts = ctx.get("toolsetter") or {}
    _ts_used = None
    # An M600 / M601 remap that is not the suite's (M600 plan, section 4): its
    # call lines from the main file's text — read here only when there is one.
    _remap_lines = ini.findall("RS274NGC", "REMAP") or []
    _sub_dirs = (resolve_subroutine_dirs(ini.find("DISPLAY", "PROGRAM_PREFIX"), ini_path)
                 + resolve_subroutine_dirs(ini.find("RS274NGC", "SUBROUTINE_PATH"), ini_path))
    # What the configured remaps' bodies may write or invoke (Codex R106):
    # every file of a body's name, the INI folder (milltask's) first.
    _remap_env = RemapEnv(_remap_lines, [os.path.dirname(os.path.abspath(ini_path))] + _sub_dirs)
    # The interpreter's own word on which main-file line runs (Codex R107,
    # gcode_canon.main_line): the call sites, the tool changes, the
    # position-write walk and the foreign remap's start read it.
    canon.set_main_file(filename)
    _foreign = foreign_m600_codes(_remap_lines, _sub_dirs)
    canon.foreign_codes = _foreign
    if _foreign:
        try:
            with open(filename, "r", errors="replace") as f:
                _ftext = f.read()
            # The interpreter says when the remap runs (gcode_canon
            # _foreign_gate); the text adds what the machine may run where
            # the preview does not (a body's branch on a value only the run
            # has): every line that MAY call it (m_code_lines reads the words
            # the interpreter's way), or may run it through another remap's
            # body (remap_reach_lines, Codex R106) — from the first in text
            # order; a call into another file (M98, an o-word of no sub
            # defined here) may run it there — from the program's start then:
            # no line of this text says when (R105).
            _flines = m_code_lines(_ftext, _foreign) | remap_reach_lines(
                _ftext, _remap_env, {RemapEnv.code_key(c) for c in _foreign})
            _, _fmode = position_write_lines(_ftext)
            if _fmode == "foreign":
                _flines = _flines | {0}
            canon.foreign_m600_lines = _flines
            if canon.foreign_m600_lines:
                canon.foreign_m600_mode = _fmode
                print(f"foreign remap {sorted(_foreign)}: not predicted from "
                      f"{'the program start' if _fmode != 'ordered' else 'its first possible call'}",
                      file=sys.stderr, flush=True)
        except OSError as e:
            # unreadable: every line may be one — from the program's start
            canon.foreign_m600_lines = frozenset({0})
            canon.foreign_m600_mode = "unread"
            _trace.emit_exc("gcode.foreign_remap_scan_failed", e)
    canon.toolsetter_unpredictable = ctx.get("toolsetter_unpredictable") or _ts.get("unpredictable") or None
    # The controller's own motion at an M6 (gcode_canon.tool_change_moves):
    # only a tool change position makes the move after it start where no
    # parse can know — on the axes it names (X Y Z [A B C [U V W]]).
    _tcp = (ini.find("EMCIO", "TOOL_CHANGE_POSITION") or "").split()
    canon.tool_change_moves = bool(_tcp)
    if _tcp:
        if len(_tcp) in (3, 6, 9):
            canon.tool_change_axes = tuple(range(len(_tcp)))
        else:
            canon.tool_change_axes = tuple(range(9))
            print(f"TOOL_CHANGE_POSITION has {len(_tcp)} values (3, 6 or 9 expected) — "
                  "every axis taken as unknown after an M6", file=sys.stderr, flush=True)
    # What the main file may write FROM the position (Codex R95 VP-I53):
    # after such an M6 — and from the program's start, where X/Y/Z stand
    # wherever the machine does (parity-ef plan E6) — only the text tells an
    # explicit G10 L2 from an L20, and sees the writes no canon call
    # reports. Unreadable text: the canon falls back to its callbacks, and
    # the note says so.
    try:
        with open(filename, "r", errors="replace") as f:
            canon.write_lines, canon.write_mode = position_write_lines(f.read())
    except OSError as e:
        _trace.emit_exc("gcode.write_scan_failed", e)
    # the start labeling: a start-dependent axis lives only under identity
    # kinematics (gcode_canon._dep_step reads the canon's kins state). A live
    # type the gateway could not read is identity only where the declared
    # kinematics cannot switch at all; else it is not known, and the start
    # is out of scope (Codex R132 VP-I81) — never `or 0`.
    _kcfg0 = parse_kins_config(ini.find("KINS", "KINEMATICS"), ini.findall("HAL", "HALCMD") or [])
    canon.kins_markers_ignored = kins_marker_policy(_kcfg0) == "ignore"
    _kt0 = ctx.get("kins_type")
    try:
        canon.start_kins_type = int(_kt0) if _kt0 is not None else (0 if canon.kins_markers_ignored else None)
    except (TypeError, ValueError):
        canon.start_kins_type = None
    # Position READS (parity-ef plan E4): a text in order hands its read
    # lines to the canon (placed by the walk and the line's first callback),
    # every remapped code whose body may read is judged where the
    # interpreter runs it; a text out of order that may read an axis that
    # is start-dependent (X, Y, Z) or may become unknown (the axes a tool
    # change position names) is unknown from the program's start — no line
    # says when. Unreadable: from the start too.
    # Set up at the parse's first callback: a Python remap's reads hold only
    # for the functions the interpreter has LOADED, bound as reviewed
    # (suite_python_reads, plan E4a) — the plugin loads TOPLEVEL before it.
    def _setup_reads():
        _remap_env.python_reads = suite_python_reads(sys.modules)
        _py = sorted({h for r in _remap_env.remaps.values() for h in r["hooks"]})
        if _py:
            print("python remap reads: bound " + (",".join(sorted(_remap_env.python_reads)) or "none")
                  + "; every axis: " + (",".join(h for h in _py if h not in _remap_env.python_reads) or "none"),
                  file=sys.stderr, flush=True)
        try:
            with open(filename, "r", errors="replace") as f:
                _rtext = f.read()
            _rlines = position_read_lines(_rtext, _remap_env)
            _maybe = {0, 1, 2} | (set(canon.tool_change_axes) if canon.tool_change_moves else set())
            _hits = lambda r: r is None or bool(r & _maybe)
            if canon.write_lines is not None and canon.write_mode == "ordered":
                canon.read_lines = _rlines or None
            elif any(_hits(r) for r in _rlines.values()):
                canon.read_from_start = True
            elif canon.write_mode == "foreign" and _hits(_remap_env.text_reads(_rtext)):
                canon.read_from_start = True
            canon.read_remaps = {r["name"]: _remap_env.reads(k) for k, r in _remap_env.remaps.items()
                                 if _remap_env.reads(k) is None or _remap_env.reads(k)}
            # Writes FROM the position the canon does not see (Codex R133
            # VP-I88): out of text order the program's own lines too (an
            # inline sub's G30.1, a branch), in any order the bodies its
            # remapped codes and o-calls run. X, Y, Z depend on the start
            # from the program's first line, so such a write MAY store the
            # start's position wherever it runs — named whenever it exists,
            # never from a mask (existence, not timing).
            canon.start_writes_untracked = bool(
                _remap_env.pos_writes(_rtext, own=canon.write_lines is None or canon.write_mode != "ordered"))
        except OSError as e:
            canon.read_from_start = True
            canon.start_writes_untracked = True
            _trace.emit_exc("gcode.read_scan_failed", e)
    canon._read_setup = _setup_reads
    # The tool state the program STARTS with (VP-I20, Codex R51–R57): the
    # machine runs every move before the program's own G43/G49 under its
    # inherited modal G43, so the interpreter starts there too — read ONCE
    # here (the gates' `applied_tlo` override, else a pinned parse's seed,
    # else this STAT read), seeded as an init-line G43.1 and reported as
    # `tlo_start` from the same value. Unknown → nothing seeded and the
    # limit verdict withheld below (never 0, never live).
    _start = start_tlo_seed(getattr(s, "tool_offset", None), getattr(s, "gcodes", None),
                            getattr(s, "axis_mask", 0), ctx.get("applied_tlo"), seed_tool)
    if seed_tool:
        # The interpreter reads the spindle tool from pocket 0 of the canon's
        # table (G43 without H, M6 bookkeeping): a PINNED parse starts with
        # the tool the published parse started with — its row from the
        # table NOW (the measured length is the point), never the tool the
        # running program has loaded since (Codex R40 MR-I01).
        canon.tools[0] = seeded_spindle_row(canon.tools, seed_tool.get("loaded_tool"))

    parameter = ini.find("RS274NGC", "PARAMETER_FILE")
    parse_error = None  # set if the interpreter errors partway through
    error_line = None
    td = tempfile.mkdtemp()
    try:
        temp_param = os.path.join(td, os.path.basename(parameter or "linuxcnc.var"))
        # The parameter BASIS (fixtures before the live patches, G92, G28/G30,
        # every numbered parameter the program reads): a pinned parse gets
        # the published parse's text back (`param_text`), never the file as
        # the running program has meanwhile persisted it (Codex R40 MR-I02).
        param_text = ctx.get("param_text")
        if param_text is None and parameter:
            param_path = parameter if os.path.isabs(parameter) else os.path.join(os.path.dirname(ini_path), parameter)
            if os.path.exists(param_path):
                with open(param_path, encoding="utf-8", errors="replace") as f:
                    param_text = f.read()
        if param_text is not None:
            with open(temp_param, "w", encoding="utf-8") as f:
                f.write(param_text)
        apply_var_patches(temp_param, {**var_patches, **(_ts.get("patches") or {})})
        canon.parameter_file = temp_param
        # The values the routine reads in THIS parse (the payload says which
        # basis it was predicted from: the client compares them with the
        # Settings section — "Settings has newer values").
        if _ts:
            try:
                _, _tsv = read_var_snapshot(temp_param, [str(k) for k in TOOLSETTER_BASIS_KEYS])
                _ts_used = {**(_ts.get("view") or {}), "version": _ts.get("version"), "values": _tsv}
            except OSError as e:
                _trace.emit_exc("gcode.toolsetter_values_unread", e)
        # Fixture rows as the machine holds them at parse time (the temp copy
        # was just patched with the live table) — the baseline that exposes a
        # program REWRITING its fixtures via G10 L2 (review P2, `rewritten`
        # flag on the wcs_frames wire rows). Read here: the temp dir is gone
        # by extraction time.
        var_wcs_rows = read_var_wcs_rows(temp_param)

        unitcode = "G%d" % (20 + (s.linear_units == 1))
        initcodes = [unitcode, "G90"]
        if canon.toolsetter_unpredictable:
            # The toolsetter values are not vouched for: the routine's preview
            # branch returns at once (tool_touch_off.ngc -0-), the canon names
            # it from the routine's start — never a parse error from values
            # the machine may not hold.
            initcodes.append("#<_webui_toolsetter_stop> = 1")
        # Rotary position sync (schema 5): seed the preview interp's rotary
        # pose from the LIVE machine — the same sync task performs at run
        # start. Without it every uncommanded axis sits at program-zero of
        # the active fixture (= the fixture's rotary offset in machine
        # frame; measured: derived A = 19.05° vs machine A = 0 on the TWP
        # config). The G53 move is eaten by the canon's first-move
        # suppression (re-armed at the first real program line), so it
        # seeds position without recording any motion. XYZ deliberately
        # not synced — see rotary_sync_initcode's docstring.
        # LCNC-SUITE: `rotary_pose` pins that live read to a stated pose.
        # Only the offline gates set it — the gateway never does, so live
        # behaviour is unchanged — and it is what makes a preview golden a
        # property of the CODE instead of a property of wherever the table
        # was parked when the gate ran. Applied once, at the shared input,
        # so the seeded pose and the recorded seed cannot disagree.
        _actual_pos = override_rotary_position(
            getattr(s, "actual_position", None), ctx.get("rotary_pose"))
        _rot_sync = rotary_sync_initcode(
            getattr(s, "axis_mask", 0), _actual_pos)
        if _rot_sync:
            initcodes.append(_rot_sync)
        # The seeded values, captured at the same read (W6): stderr snapshot
        # for the gateway's rotary-drift reparse edge — a later run that
        # leaves the rotaries elsewhere makes every uncommanded-rotary
        # segment of this payload stale (the arc-vs-plunge class).
        _rot_seed = rotary_seed_values(
            getattr(s, "axis_mask", 0), _actual_pos)
        # The start tool state (above): after the unit code (its values are
        # machine units) and the rotary sync (a G53 move the offset must not
        # touch), before the fixture code. Absent for a G49 start (the
        # interpreter starts there) and for an unknown one.
        _tlo_init = start_tlo_initcode(_start, getattr(s, "axis_mask", 0))
        if _tlo_init:
            initcodes.append(_tlo_init)
        wcs_code = _WCS_CODES.get(g5x_index if isinstance(g5x_index, int) else 0)
        if wcs_code:
            initcodes.append(wcs_code)
        # TWP preview state reset (phase 3): the forked TWP remap module
        # mirrors HAL state (twp defined/active, pre-rot) in module globals
        # for the preview interpreter, and the module stays cached in
        # sys.modules across parses — without this hook a previous
        # program's TWP state would leak into the next parse. First parse:
        # the module isn't imported yet (interp init loads it), nothing to
        # reset. Non-TWP configs never import a module named "remap" here.
        _remap_mod = sys.modules.get("remap")
        _reset = getattr(_remap_mod, "webui_preview_reset", None)
        if _reset is not None:
            _reset()
        # A leading `%` line: the interpreter runs the initcodes right after
        # it (native) — the canon's init phase (PreviewCanon._in_init).
        try:
            with open(filename, "r", errors="replace") as _f:
                _pct = percent_delimiter_line(_f)
        except OSError:
            _pct = None
        canon.percent_delimited = _pct is not None
        _bounds = ctx.get("work_bounds") or WORK_BOUNDS
        canon.seg_cap = _bounds.get("seg_cap")
        canon.quiet_ticks = _bounds.get("quiet_ticks")
        phase("read")
        t0 = time.monotonic()
        result, seq = gcode.parse(filename, canon, initcodes, "")
        t1 = time.monotonic()
        canon.close_band()      # a braking range a parse error cut short ends there
        if result > gcode.MIN_ERROR:
            # The interpreter hit an error partway through. We still return the
            # polyline collected so far, but flag it so the gateway/UI can badge
            # the preview as PARTIAL instead of presenting a truncated path as a
            # complete one (silent partial-success was the bug).
            parse_error = gcode.strerror(result)
            # The line only where its origin is PROVEN (machine day F29, P4-7,
            # Codex R433): parse()'s `seq` is no line — one past it for an
            # error found while reading, the line for one found while
            # executing, 0 or 1 inside a remap ("(line 0)" on the machine).
            error_line = proven_error_line(canon)
            # Machine-readable marker so the gateway can raise the structured
            # parse_partial event WITHOUT decoding the (multi-MB) stdout payload.
            print(f"__PARTIAL__\t{'' if error_line is None else error_line}\t{parse_error}\t{seq}",
                  file=sys.stderr, flush=True)
        print(f"gcode.parse feed={len(canon.feed)} rapid={len(canon.rapid)} parse_ms={(t1-t0)*1000:.0f}", file=sys.stderr, flush=True)
        if canon.lineno is not None and canon.lineno >= 1 and gcode_canon.interp_this() is None:
            # without the interpreter's own word (gcode_canon.interp_this) the
            # call sites, tool changes and writes fall back to the text and
            # a foreign remap stops the preview from the program's start
            print("__INTERP__\tunavailable", file=sys.stderr, flush=True)
            _trace.emit("gcode.interp_state_unavailable", level="warn", file=filename)
        # Remap refusal in preview (2026-09-05): the gcode module's
        # CANON_ERROR is a stub and the fork's refusals `yield INTERP_EXIT`,
        # which gcode.parse reports as 1 (< MIN_ERROR) — a refused program
        # parses as an EMPTY success. The fork records the first refusal on
        # its module; re-fetched here because a worker's FIRST parse imports
        # the module DURING gcode.parse (the pre-parse handle above is None).
        _refusal = getattr(sys.modules.get("remap"), "webui_preview_refusal", None)
    finally:
        shutil.rmtree(td, ignore_errors=True)

    # Canon outputs in inches (LinuxCNC internal) in translated+rotated coords.
    # Subtract WCS origin AND un-rotate so the polyline is in raw program
    # coords — frontend re-applies LIVE origin (workOrigin.position) and LIVE
    # rotation (workRotGroup.rotation.z) from STAT. Symmetric with XYZ.
    # RS274 order (rotate_and_translate): machine = g5x + Rz(θ)·(program+g92),
    # so the single subtractable origin is g5x + Rz(θ)·g92 — NOT g5x+g92,
    # which mis-places g92 under an active G10 R rotation. Z/rotary are never
    # rotated; plain sums stay exact there.
    unit_scale = 25.4 if machine_units == "mm" else 1.0
    # WHICH basis: the state at PROGRAM START — after the initcodes force the
    # machine's active WCS, before the program's first line. The client re-adds
    # the LIVE active WCS when it renders, so this is the only basis that makes
    # `live + shipped == true machine position`.
    #
    # This used to be the END-OF-PARSE state, which is wrong for every program
    # that ends in M2 (i.e. nearly all of them): M2 resets the interpreter to
    # G54, so a program run in any other WCS rendered displaced by the whole
    # fixture delta — the path shape was right, the whole thing sat at the
    # wrong fixture. Pinned by canon_fixtures.gen.json / test_canon_basis.py,
    # which also pin why "first motion" is NOT the answer.
    _basis = canon.basis_at_start
    if _basis is None:
        # No program line ever ran (empty file, or an error on line 1). Fall
        # back to the end state and say so — never silently.
        _basis = canon.wcs_basis()
        print("wcs basis: no program-start snapshot (no line executed) — "
              "using end-of-parse state", file=sys.stderr, flush=True)
    # NOTE (review P2): the extraction below no longer subtracts THIS basis —
    # each endpoint subtracts its own EPOCH's basis (canon.wcs_events; see the
    # per-epoch block before the extraction loops). basis_at_start remains the
    # wire's `wcs_basis` staleness comparator: it is the state the machine's
    # ACTIVE fixture held at parse time, which is what a touch-off changes.
    # For a program that never switches or rewrites offsets, epoch 0 IS this
    # basis and the shipped coordinates are unchanged.
    # Source text read ONCE — the tool scan and the line-trust
    # classification (W2 P6) reuse it.
    _src_text = ""
    try:
        with open(filename, "r", errors="replace") as f:
            _src_text = f.read()
    except OSError as e:
        _trace.emit_exc("gcode.tool_scan_failed", e)

    # Per-line soft-limit validation (offline dry run stage 1). Runs on the
    # FULL canon segment list — the RDP decimation below can shave up to eps
    # off an extreme excursion, so post-RDP data is not trustworthy for
    # limits. Canon ends are machine-frame (g5x+g92+rotation applied at
    # parse time): exactly the frame soft limits act in. Touch-off after
    # load shifts that frame — the annotations refresh on the next re-parse.
    phase("limits")
    axis_limits = read_axis_limits(ini.find, s.axis_mask)
    # The LIVE joint window (2026-09-12) — what motion actually enforces —
    # when STAT carries it; the INI file's window is the offline fallback.
    # Which one was used rides a stderr line for the gateway's limits
    # drift edge (a runtime window change reparses; a persistent INI-vs-
    # live difference never loops because the live window IS the source).
    _live_lims = live_joint_limits(getattr(s, "joint", None), getattr(s, "axis_mask", 0))
    _limits_source = "ini"
    if _live_lims:
        axis_limits = _live_lims
        _limits_source = "live"
    print("__LIMITS__\t" + json.dumps({"source": _limits_source,
                                       "limits": {k: list(v) for k, v in axis_limits.items()}}),
          file=sys.stderr, flush=True)
    # Switchkins mode resolution (phase 2) — computed here because BOTH the
    # limit check (2c: joint-side for world segments) and the wire mode
    # arrays (2a, further down) consume it. Flags align 1:1 with the
    # pre-RDP canon.feed / canon.rapid lists.
    kins_cfg = None
    feed_types = rapid_types = None
    feed_world = rapid_world = None
    world_unchecked = 0
    relabel_seqs = set()
    flips_unresolved = 0
    flips_carry_spans = 0
    flips_handled = False
    kins_active = False
    live_kins_type = ctx.get("kins_type")
    live_kins_frame = ctx.get("kins_frame")
    # The program's OWN markers, before the live seed is prepended: the
    # load-time "does not restore identity before M2" lint reads these.
    kins_end_type = program_end_kins_type(list(canon.kins_events))
    if canon.kins_events or live_kins_type not in (None, 0):
        kins_cfg = parse_kins_config(ini.find("KINS", "KINEMATICS"),
                                     ini.findall("HAL", "HALCMD") or [])
        if kins_marker_policy(kins_cfg) == "ignore":
            # Declared kins can't switch (trivkins / no [KINS]): markers
            # are stale noise. Emitting flags anyway would map startup
            # type 0 to "world" (no sparm), pull nearly every segment out
            # of the identity limit check, and ship a meaningless mode
            # track — said once here, then checked as plain identity.
            # (Any WEBUI_TWPFRAME markers are dropped with them.)
            print(f"kins markers={len(canon.kins_events)} IGNORED "
                  f"(declared kinematics "
                  f"{kins_cfg.get('module') if kins_cfg else None} cannot switch)",
                  file=sys.stderr, flush=True)
        else:
            kins_active = True
            # FIFTH freshness input: seed the startup kins state from the
            # live pin (ctx, sampled by the gateway via hal_reader). The
            # 855-unit class: a markerless program run while the machine
            # is PARKED in TOOL kins (the demo's M2 restores G54, not the
            # kins type) used to parse as identity throughout.
            if live_kins_type not in (None, 0):
                canon.kins_events, canon.kins_frames = seed_kins_events(
                    canon.kins_events, canon.kins_frames,
                    live_kins_type, live_kins_frame)
                print(f"kins seeded from live pin: type={live_kins_type} "
                      f"frame={'yes' if canon.kins_frames and canon.kins_frames[0][0] == -1 else 'no'}",
                      file=sys.stderr, flush=True)
    if kins_active or len(canon.wcs_events) > 1 or canon.offset_events:
        # Flip relabels (W8 phantom jump + review P2): a switchkins flip
        # relabels the frame at a stationary pose but the offline interp
        # never resyncs, so the first post-flip canon segment starts at the
        # PRE-flip position — bundling the relabel jump with the real entry
        # move; a WCS-epoch flip (fixture switch / G10 L2 rewrite) likewise
        # needs the pre-flip pose re-expressed under the new epoch's basis.
        # Insert the relabeled start vertices BEFORE anything reads the
        # canon lists: limit subdivision then follows the real entry path,
        # the time/distance stats drop the phantom length, and the wire
        # gains per-point `brk` flags marking the relabel connectors as
        # not-motion. All seqs come back doubled (inserted vertices sit at
        # odd seqs) — kins events, frames, and wcs events re-keyed to
        # match, every strict `<` comparison downstream unaffected. In
        # marker-ignore mode the kins events are dropped here (enforcing
        # the policy) while epoch flips are still handled.
        (canon.feed, canon.rapid, canon.kins_events, canon.kins_frames,
         canon.wcs_events, relabel_seqs, flips_unresolved,
         flips_carry_spans) = insert_flip_relabels(
            canon.feed, canon.rapid,
            canon.kins_events if kins_active else [],
            canon.kins_frames if kins_active else [],
            canon.wcs_events, kins_cfg, unit_scale,
            ustart_seqs=frozenset(canon.unknown_start),
            # G43 / G49 / G43.1 on a program line: the machine stands, the
            # next move starts at the pose re-expressed in the new frame.
            offset_seqs=frozenset(canon.offset_events),
            # Fifth input: the initcode pose is expressed under the LIVE
            # parse-time kins — the k=0 correction converts FROM it.
            start_type=(live_kins_type if (kins_active and
                                           live_kins_type is not None) else 0),
            start_frame=(live_kins_frame if (kins_active and
                                             live_kins_type == 2) else None))
        flips_handled = True
        # Sub-span markers re-key with the same seq doubling (W2 P6) — their
        # strict `<` comparisons must stay aligned with the doubled per-point
        # seqs (inserted relabel vertices at odd seqs resolve consistently).
        canon.sub_events = [(_ev[0] * 2,) + tuple(_ev[1:])
                            for _ev in canon.sub_events]
        # TLO/tool events (schema 8) re-key the same way, and the M600 ones.
        canon.tlo_events = [(_ev[0] * 2,) + tuple(_ev[1:])
                            for _ev in canon.tlo_events]
        canon.probe_events = tuple((_ev[0] * 2,) + tuple(_ev[1:]) for _ev in canon.probe_events)
        canon.toollen_events = tuple((_ev[0] * 2,) + tuple(_ev[1:]) for _ev in canon.toollen_events)
        canon.probe_bands = tuple((_ev[0] * 2, _ev[1] * 2) + tuple(_ev[2:]) for _ev in canon.probe_bands)
        canon.probe_notes = tuple((_ev[0] * 2,) + tuple(_ev[1:]) for _ev in canon.probe_notes)
        if relabel_seqs or flips_unresolved or flips_carry_spans:
            print(f"flips: {len(relabel_seqs)} relabel vertices inserted "
                  f"({len(canon.wcs_events)} wcs epochs), {flips_unresolved} "
                  f"UNRESOLVED (no twin/frame — those keep the raw segment), "
                  f"{flips_carry_spans} segment(s) moved by the relabel carry",
                  file=sys.stderr, flush=True)
    # Unknown-start seqs (W3 P1) in the same seq space as the tuples —
    # doubled iff the relabel pass ran and doubled everything else.
    ustart_seqs = {(_s * 2 if flips_handled else _s) for _s in canon.unknown_start}
    # The start-dependent axes (parity-ef plan E2): per segment seq the masks
    # (before, after) and the time basis, re-keyed like ustart; an inserted
    # relabel vertex (odd seq) re-expresses the point before it — its mask.
    _dmul = 2 if flips_handled else 1
    dep_seg = {_q * _dmul: _v for _q, _v in canon.dep_seg.items()}
    dep_time = {_q * _dmul: _v for _q, _v in canon.dep_time.items()}

    def _dep_masks(seq):
        if seq in dep_seg:
            return dep_seg[seq]
        if seq in relabel_seqs and (seq - 1) in dep_seg:
            return (dep_seg[seq - 1][1], dep_seg[seq - 1][1])
        return (0, 0)
    if kins_active:
        # Raw switchkins type per segment — the wire ships these
        # (phase 3: trsrn type 1/TCP and type 2/TOOL have different
        # joint mappings, a world bool cannot carry that). The
        # identity-vs-not split for the limit check below is a
        # property of the kins family, resolved here once.
        feed_types = kins_type_flags([t[5] for t in canon.feed], canon.kins_events)
        rapid_types = kins_type_flags([t[4] for t in canon.rapid], canon.kins_events)
        feed_world = kins_nonidentity_flags(feed_types, kins_cfg)
        rapid_world = kins_nonidentity_flags(rapid_types, kins_cfg)
    _any_world = bool(feed_world and any(feed_world)) or bool(rapid_world and any(rapid_world))
    feed_out = [0] * len(canon.feed)
    rapid_out = [0] * len(canon.rapid)
    # After an unpredicted probe (or a routine whose toolsetter values are
    # unknown) every position is unknown in the machine frame — the offset
    # the routine applies is what the probe measures: no limit verdict from
    # there on, neither a record nor a flag (`probe_unpredicted` says so).
    _limit_cut = canon.probe_events[0][0] if canon.probe_events else None
    if _limit_cut is not None:
        _cut_f = {i for i, t in enumerate(canon.feed) if t[5] > _limit_cut}
        _cut_r = {i for i, t in enumerate(canon.rapid) if t[4] > _limit_cut}
    else:
        _cut_f = _cut_r = frozenset()
    # Where each limit record's motion ran (Codex R177 VP-I130): the main
    # program, or a marked subroutine with the verified call line of its
    # outermost span — the span walk of the per-point attribution below,
    # which reuses this call-site attribution.
    _caller_notes = []
    _caller_map, _unattributed = {}, None
    if canon.sub_events:
        phase("attribution")
        _caller_map, _unattributed = attribute_sub_callers(
            canon.sub_events, _src_text, _remap_env, _caller_notes)
    _limit_scope = limit_scope_of(canon.sub_events or [], _caller_map)
    if axis_limits:
        def _identity_segs():
            # Unknown-start segments yield a PARTIAL start (W3 P1 +
            # ustart_start_tuple): None for the axes reached via an unknown
            # path (moved-to, always checked) and the endpoint value for a
            # rotary still parked at the parse-time seed (never commanded —
            # the previous run's park pose, exempt like any parked axis).
            # Relabel connectors (relabel_seqs → wire `brk`) are skipped
            # outright: the machine does not move at a kins/epoch flip.
            # A start-dependent axis (parity-ef plan E7) has the preview's
            # guess, not the run's value: NaN there — never a limit record.
            for _i, (_lineno, _start, _end, _rate, _tlo, _seq) in enumerate(canon.feed):
                if not _i & 0xFFF:
                    progress()
                if not (feed_world and feed_world[_i]) and _i not in _cut_f:
                    _b, _a = _dep_masks(_seq)
                    yield _lineno, dep_nan(_start, _b), dep_nan(_end, _a), _tlo, _seq
            for _i, (_lineno, _start, _end, _tlo, _seq) in enumerate(canon.rapid):
                if not _i & 0xFFF:
                    progress()
                if _seq in relabel_seqs or _i in _cut_r:
                    continue  # a kins/epoch RELABEL connector (a re-expression, not motion), or past the cut
                if not (rapid_world and rapid_world[_i]):
                    _b, _a = _dep_masks(_seq)
                    yield (_lineno, dep_nan(ustart_start_tuple(_end, _rot_seed) if _seq in ustart_seqs else _start, _b),
                           dep_nan(_end, _a), _tlo, _seq)
        phase("limit-check")
        violations, violations_total = check_limit_violations(
            _identity_segs(), axis_limits, unit_scale, scope_of=_limit_scope)
        phase("outside-flags")
        # Per-segment OUTSIDE flags (2026-09-12): the raw joint-side verdict
        # the viewer paints — same segments, same window, no attribution —
        # aligned 1:1 with canon.feed / canon.rapid; reduced onto the kept
        # vertices after decimation below. Relabel connectors stay 0.
        _fi_idx = [i for i in range(len(canon.feed)) if not (feed_world and feed_world[i]) and i not in _cut_f]
        _ri_idx = [i for i, t in enumerate(canon.rapid)
                   if t[4] not in relabel_seqs and not (rapid_world and rapid_world[i]) and i not in _cut_r]
        _f_flags = segment_outside_flags(
            [(canon.feed[i][0], dep_nan(canon.feed[i][1], _dep_masks(canon.feed[i][5])[0]),
              dep_nan(canon.feed[i][2], _dep_masks(canon.feed[i][5])[1]), canon.feed[i][4]) for i in _fi_idx],
            axis_limits, unit_scale)
        _r_flags = segment_outside_flags(
            [(canon.rapid[i][0], dep_nan(canon.rapid[i][1], _dep_masks(canon.rapid[i][4])[0]),
              dep_nan(canon.rapid[i][2], _dep_masks(canon.rapid[i][4])[1]), canon.rapid[i][3]) for i in _ri_idx],
            axis_limits, unit_scale)
        for k, i in enumerate(_fi_idx):
            feed_out[i] = int(_f_flags[k])
        for k, i in enumerate(_ri_idx):
            rapid_out[i] = int(_r_flags[k])
        if _any_world and kins_cfg and kins_cfg.get("type") == "xyzacb-trsrn":
            # trsrn non-identity segments: joint-side check through the
            # trsrn twin, per-segment TYPE (1=TCP w/ TLO-in-pivot,
            # 2=TOOL w/ its governing WEBUI_TWPFRAME) — frames resolved
            # by seq exactly like the type markers. Frameless type-2
            # (bare M430) rides the wire as the unchecked count.
            # set together with feed_world above (_any_world implies the types)
            assert feed_types is not None and rapid_types is not None
            _f_frame = kins_frame_indices([t[5] for t in canon.feed], canon.kins_frames)
            _r_frame = kins_frame_indices([t[4] for t in canon.rapid], canon.kins_frames)
            _frames = [(f[1], f[2], f[3]) for f in canon.kins_frames]

            def _trsrn_segs():
                for _i, (_lineno, _start, _end, _rate, _tlo, _seq) in enumerate(canon.feed):
                    if feed_world and feed_world[_i] and _i not in _cut_f:
                        _fi = _f_frame[_i]
                        yield (_lineno, _start, _end, _tlo, feed_types[_i],
                               _frames[_fi] if _fi is not None else None, _seq)
                for _i, (_lineno, _start, _end, _tlo, _seq) in enumerate(canon.rapid):
                    if _seq in relabel_seqs or _i in _cut_r:
                        continue  # relabel connector, not motion (see _identity_segs)
                    if rapid_world and rapid_world[_i]:
                        _fi = _r_frame[_i]
                        yield (_lineno, ustart_start_tuple(_end, _rot_seed) if _seq in ustart_seqs else _start,
                               _end, _tlo, rapid_types[_i],
                               _frames[_fi] if _fi is not None else None, _seq)
            w_records, w_total, world_unchecked = check_limit_violations_trsrn(
                _trsrn_segs(), axis_limits, kins_cfg, unit_scale, scope_of=_limit_scope)
            _tf_idx = [i for i in range(len(canon.feed)) if feed_world and feed_world[i] and i not in _cut_f]
            _tr_idx = [i for i, t in enumerate(canon.rapid)
                       if t[4] not in relabel_seqs and rapid_world and rapid_world[i] and i not in _cut_r]
            _t_flags = trsrn_segment_outside_flags(list(_trsrn_segs()), axis_limits, kins_cfg, unit_scale)
            for k, i in enumerate(_tf_idx + _tr_idx):
                if k < len(_t_flags) and _t_flags[k]:
                    (feed_out if k < len(_tf_idx) else rapid_out)[i] = 1
            if world_unchecked:
                print(f"limits: {world_unchecked} type-2 segments UNCHECKED "
                      f"(no TWP frame marker — bare M430?)",
                      file=sys.stderr, flush=True)
            violations, _merged_total = merge_violation_records(violations, w_records)
            violations_total = max(_merged_total, violations_total, w_total)
        elif _any_world:
            # World-mode segments: joint-side check through the kins twin
            # (subdivided — the joint path between world endpoints is
            # nonlinear; endpoint checks miss the phase-0 -22.36 class).
            def _world_segs(with_seq=False):
                for _i, (_lineno, _start, _end, _rate, _tlo, _seq) in enumerate(canon.feed):
                    if feed_world and feed_world[_i] and _i not in _cut_f:
                        yield (_lineno, _start, _end, _tlo) + ((_seq,) if with_seq else ())
                for _i, (_lineno, _start, _end, _tlo, _seq) in enumerate(canon.rapid):
                    if _seq in relabel_seqs or _i in _cut_r:
                        continue  # relabel connector, not motion (see _identity_segs)
                    if rapid_world and rapid_world[_i]:
                        yield ((_lineno, ustart_start_tuple(_end, _rot_seed) if _seq in ustart_seqs else _start, _end, _tlo)
                               + ((_seq,) if with_seq else ()))
            w_records, w_total = check_limit_violations_world(
                _world_segs(True), axis_limits, kins_cfg, unit_scale, scope_of=_limit_scope)
            _wf_idx = [i for i in range(len(canon.feed)) if feed_world and feed_world[i] and i not in _cut_f]
            _wr_idx = [i for i, t in enumerate(canon.rapid)
                       if t[4] not in relabel_seqs and rapid_world and rapid_world[i] and i not in _cut_r]
            _w_flags = world_segment_outside_flags(list(_world_segs()), axis_limits, kins_cfg, unit_scale)
            if _w_flags is not None:
                for k, i in enumerate(_wf_idx + _wr_idx):
                    if k < len(_w_flags) and _w_flags[k]:
                        (feed_out if k < len(_wf_idx) else rapid_out)[i] = 1
            if w_records is None:
                # No twin for the declared kins: those segments are
                # UNCHECKED — carried on the wire as an explicit count
                # (the UI must say "not validated", never imply a pass)
                # and said loudly here too.
                world_unchecked = w_total
                print(f"limits: {w_total} world-mode segments UNCHECKED "
                      f"(no kins twin for {kins_cfg.get('type') if kins_cfg else None})",
                      file=sys.stderr, flush=True)
            else:
                violations, _merged_total = merge_violation_records(violations, w_records)
                # Truncation-safe total: the merge only sees capped lists.
                violations_total = max(_merged_total, violations_total, w_total)
        print(f"limits axes={''.join(sorted(axis_limits))} violations={violations_total}"
              + (" (world-checked)" if _any_world else ""),
              file=sys.stderr, flush=True)
    else:
        # No MIN/MAX_LIMIT anywhere in the INI: unchecked, NOT clean — None
        # (not []) so the UI can say "not validated" instead of implying a pass.
        violations, violations_total = None, 0
        print("limits UNCHECKED — no MIN/MAX_LIMIT in INI", file=sys.stderr, flush=True)
    # The seq boundaries of every reported limit stretch: both sides survive
    # the decimation below (Codex R177 VP-I130).
    _limit_bounds = set()
    for _rec in violations or []:
        for _r in _rec.get("runs") or []:
            _limit_bounds.add(int(_r[0]))
            _limit_bounds.add(int(_r[1]) + 1)

    phase("epochs")
    # Per-epoch subtraction terms (review P2 — the metre-off TWP preview):
    # every endpoint subtracts ITS OWN epoch's basis instead of one
    # program-start basis, so a program cutting in several fixtures — or one
    # that G10-rewrites its fixture mid-run, which is the NORMAL TWP path
    # (G53.x writes the plane origin into G59) — ships every section in that
    # section's own program frame. The client re-adds each epoch's live
    # fixture row (or the parse snapshot for program-rewritten epochs). The
    # terms are exactly what rotate_and_translate applied to each segment:
    # canon.wcs_events snapshots the basis at every change, sampled in the
    # same _next_seq call that stamps the segment. Single-epoch programs
    # produce coordinates identical to the old single-basis path.
    _ep = []
    for _ev in canon.wcs_events:
        _et = wcs_basis_terms(_ev[2])
        _erad = math.radians(_et[6]) if _et[6] else 0.0
        _ep.append((_et[0], _et[1], _et[2], _et[3], _et[4], _et[5],
                    math.cos(_erad), math.sin(_erad)))
    feed_epoch = kins_frame_indices([t[5] for t in canon.feed], canon.wcs_events)
    rapid_epoch = kins_frame_indices([t[4] for t in canon.rapid], canon.wcs_events)

    # Rapid velocities from the INI — needed up front for the time axis.
    # Linear: min of AXIS_0..2 MAX_VELOCITY (machine units/s). Rotary: min of
    # AXIS_A/B/C MAX_VELOCITY (deg/s), falling back to the linear rate under
    # the 1° ≙ 1 unit equivalence when absent. No linear velocity at all →
    # no time axis (the client falls back to the distance axis — honest).
    def _ini_vel(section, key):
        _v = ini.find(section, key)
        if not _v:
            return None
        try:
            return float(_v)
        except (ValueError, TypeError):
            return None

    def _min_axis_vel(letters):
        _best = None
        for _axl in letters:
            _fv = _ini_vel(f"AXIS_{_axl}", "MAX_VELOCITY")
            if _fv is not None:
                _best = _fv if _best is None else min(_best, _fv)
        return _best

    # [TRAJ] caps are canonical; per-axis sections next (letter style, then
    # the legacy numbered style — the old numbered-only read left rapidTime
    # silently 0 on joints-style INIs).
    rapid_vel = _ini_vel("TRAJ", "MAX_LINEAR_VELOCITY") \
        or _min_axis_vel(("X", "Y", "Z")) or _min_axis_vel(("0", "1", "2"))
    rot_rapid_vel = _ini_vel("TRAJ", "MAX_ANGULAR_VELOCITY") or _min_axis_vel(("A", "B", "C"))
    time_axis = rapid_vel is not None

    feed = []
    feed_lines = []
    feed_abc = []
    feed_abc_raw = []     # machine-frame rotary endpoints (the boundary test compares these)
    feed_seq = []
    feed_tcum = []
    _ftc = 0.0
    total_feed_dist = 0.0
    total_feed_time = 0.0
    feed_rates = set()
    phase("extract")
    for i, (lineno, start, end, rate, _tlo, seq) in enumerate(canon.feed):
        if not i & 0xFFF:
            progress()
        e = _ep[feed_epoch[i]]
        dx = end[0] - e[0]
        dy = end[1] - e[1]
        feed.append([
            (dx * e[6] + dy * e[7]) * unit_scale,
            (-dx * e[7] + dy * e[6]) * unit_scale,
            (end[2] - e[2]) * unit_scale,
        ])
        feed_abc.append([end[3] - e[3], end[4] - e[4], end[5] - e[5]])
        feed_abc_raw.append(end[3:6])
        feed_lines.append(lineno)
        feed_seq.append(seq)
        sdx = (end[0] - start[0]) * unit_scale
        sdy = (end[1] - start[1]) * unit_scale
        sdz = (end[2] - start[2]) * unit_scale
        dist = (sdx * sdx + sdy * sdy + sdz * sdz) ** 0.5
        total_feed_dist += dist
        if rate > 0:
            # Segment time: F governs the larger of linear distance and
            # rotary sweep (1° ≙ 1 unit — exact for G94 linear moves,
            # honest approximation for rotary/G93).
            _rotd = max(abs(end[3] - start[3]), abs(end[4] - start[4]), abs(end[5] - start[5]))
            _ftc += max(dist, _rotd) / (rate * unit_scale)
            total_feed_time = _ftc
            feed_rates.add(round(rate * unit_scale * 60.0, 1))
        feed_tcum.append(_ftc)

    rapid = []
    rapid_abc = []
    rapid_abc_raw = []
    rapid_lines = []
    rapid_seq = []
    rapid_tcum = []
    _rtc = 0.0
    total_rapid_dist = 0.0

    def _rapid_seg_t(dist, start, end):
        # max(linear, rotary) — axes run simultaneously, the slower governs.
        if not time_axis:
            return 0.0
        lin_t = dist / rapid_vel
        rotd = max(abs(end[3] - start[3]), abs(end[4] - start[4]), abs(end[5] - start[5]))
        rot_t = rotd / (rot_rapid_vel if rot_rapid_vel else rapid_vel)
        return max(lin_t, rot_t)

    for i, (lineno, start, end, _tlo, seq) in enumerate(canon.rapid):
        if not i & 0xFFF:
            progress()
        e = _ep[rapid_epoch[i]]
        dx = end[0] - e[0]
        dy = end[1] - e[1]
        rapid.append([
            (dx * e[6] + dy * e[7]) * unit_scale,
            (-dx * e[7] + dy * e[6]) * unit_scale,
            (end[2] - e[2]) * unit_scale,
        ])
        rapid_abc.append([end[3] - e[3], end[4] - e[4], end[5] - e[5]])
        rapid_abc_raw.append(end[3:6])
        rapid_lines.append(lineno)
        rapid_seq.append(seq)
        sdx = (end[0] - start[0]) * unit_scale
        sdy = (end[1] - start[1]) * unit_scale
        sdz = (end[2] - start[2]) * unit_scale
        _d = (sdx * sdx + sdy * sdy + sdz * sdz) ** 0.5
        total_rapid_dist += _d
        _rtc += _rapid_seg_t(_d, start, end)
        rapid_tcum.append(_rtc)

    total_rapid_time = _rtc if time_axis else 0.0

    # The start-dependent axes per shipped point (parity-ef plan E2/E7/E8):
    # the mask after the move ending there (1 X, 2 Y, 4 Z), and the move's
    # time basis while a mask is set — 1 rapid, 2 a feed at F (machine units
    # per minute), 3 a feed whose time the start changes in a way this cannot
    # say (G93, G95, no F). A relabel vertex takes its predecessor's mask.
    def _dep_point(seq):
        _b, _a = _dep_masks(seq)
        tb = dep_time.get(seq)
        if tb is None and seq in relabel_seqs and (seq - 1) in dep_time:
            tb = (1, 0.0)
        basis, rate = tb if tb is not None else (0, 0.0)
        return (_a, basis, round(rate * unit_scale * 60.0, 6) if basis == 2 else 0.0)
    feed_depp = [_dep_point(q) for q in feed_seq] if dep_seg else []
    rapid_depp = [_dep_point(q) for q in rapid_seq] if dep_seg else []

    # Per-line motion classification (W2 P6) and the unmarked-sub advisory
    # (W3 P5) — computed here, ahead of the rotary boundary that consults
    # them; reused by the per-point trust flags on the shipped lists below.
    _line_cls = classify_motion_lines(_src_text)
    unmarked_subs = []
    if _src_text:
        unmarked_subs = find_unmarked_subs(
            _src_text,
            resolve_subroutine_dirs(ini.find("RS274NGC", "SUBROUTINE_PATH"),
                                    ini_path))
        if unmarked_subs:
            print(f"unmarked subs: {unmarked_subs} — line highlight may be "
                  f"unreliable during their motion (add WEBUI_SUB markers)",
                  file=sys.stderr, flush=True)

    # Rotary boundary (2026-09-11, "decouple the path from A in machine
    # mode"): where the PROGRAM first commands each rotary axis. Every
    # segment before that inherits the parse-time seed for the axis, so the
    # client may draw it room-fixed under identity kins instead of riding
    # the table until the next reparse re-bakes it. The value test uses the
    # RAW canon endpoints (machine-frame degrees); the text test is
    # consulted only where a line number is provably this file's: at
    # sub-span depth 0, motion kind matching the stream, and no unmarked
    # external sub in play (an unmarked sub's colliding line could carry —
    # or lack — an A word the main file does not). See
    # first_rotary_commands for the "unknown" contract.
    _rot_cmd = None
    _rot_bounds = []
    if _rot_seed is not None:
        _cls_arr = np.asarray(_line_cls, dtype=np.int64)
        _span_idx = {_ev[1]: 0 for _ev in canon.sub_events if _ev[1] is not None}

        def _consultable(lines, seqs, is_rapid):
            ln = np.asarray(lines, dtype=np.int64)
            ok = (ln >= 1) & (ln <= _cls_arr.size)
            if _cls_arr.size:
                kinds = _cls_arr[np.clip(ln - 1, 0, _cls_arr.size - 1)]
                ok &= (kinds == LINE_EITHER) | (kinds == (LINE_RAPID if is_rapid else LINE_FEED))
            else:
                ok &= False
            if unmarked_subs:
                ok &= False
            elif _span_idx and ln.size:
                # 0xff = outside every marked span (resolve_sub_indices)
                ok &= np.asarray(resolve_sub_indices(seqs, canon.sub_events, _span_idx),
                                 dtype=np.int64) == 0xff
            return ok

        _rot_cmd = first_rotary_commands(
            [(feed_seq, feed_lines, feed_abc_raw, _consultable(feed_lines, feed_seq, False)),
             (rapid_seq, rapid_lines, rapid_abc_raw, _consultable(rapid_lines, rapid_seq, True))],
            _rot_seed, rotary_word_lines(_src_text), relabel_seqs)
        _rot_bounds = sorted({v for v in _rot_cmd.values() if v is not None})
        print("__ROTCMD__\t" + json.dumps({**_rot_cmd, "seed": _rot_seed}),
              file=sys.stderr, flush=True)

    # Flip relabel flags for the wire (W8 phantom jump + review P2 epochs).
    # brk[i]=1 means the segment INTO point i is a frame relabel — zero
    # machine motion — inserted by insert_flip_relabels (always into the
    # rapid stream). Shipped whenever the insertion pass ran, zeros
    # included, so the client can tell "flips handled" from a legacy
    # payload.
    rapid_brk = None
    if flips_handled:
        rapid_brk = [1 if s in relabel_seqs else 0 for s in rapid_seq]

    # Unknown-start flags (W3 P1): ustart[i]=1 means point i is a suppressed
    # first-move ENDPOINT — the machine reaches it via a path no parse can
    # know (program start, post-M6 excursion, post-G43 shift). The client
    # unions these into brk (never draw/sweep/time across the connector)
    # while keeping the channel distinct (relabel = stationary, ustart =
    # unknown motion). Present only when the program has suppressed moves —
    # absence under schema >= 6 means "none", not "legacy".
    rapid_ustart = None
    if ustart_seqs:
        rapid_ustart = [1 if s in ustart_seqs else 0 for s in rapid_seq]

    # Kins mode (TCP+TWP phase 2a, raw types since phase 3): per-segment
    # switchkins TYPE from the `(WEBUI_KINSTYPE=n)` markers, resolved
    # above at the limit-check site (aligned 1:1 with the pre-RDP canon
    # lists, which these extraction lists mirror). Present ONLY when
    # markers were seen — absent = no mode data (untracked ≠ identity),
    # so ordinary programs pay zero wire cost and the client never
    # guesses. The client maps type → world/identity per the declared
    # kins family (worldModeForType / TrsrnKins mode selection).
    feed_mode = feed_types
    rapid_mode = rapid_types
    if canon.kins_events:
        print(f"kins markers={len(canon.kins_events)} "
              f"frames={len(canon.kins_frames)} "
              f"nonidentity_feed={sum(feed_world or [])}/{len(feed_mode or [])} "
              f"nonidentity_rapid={sum(rapid_world or [])}/{len(rapid_mode or [])}",
              file=sys.stderr, flush=True)

    arc_dist_scaled = canon.arc_dist * unit_scale
    linear_dist = total_feed_dist - arc_dist_scaled
    linear_moves = len(canon.feed) - canon.arc_moves

    # abc ship condition (W2 P3): per-vertex A/B/C must ride the wire
    # whenever the tool-vs-work POSE depends on it — not only when a rotary
    # sweeps. The TWP defect this replaces: the tilt lived in fixture ROTARY
    # OFFSETS + kins markers while canon abc stayed constant; the old
    # peeled-sweep test said "no rotary", abc never shipped, and the client
    # drew the plane flat in XY and posed the sim head at B0/C0.
    # should_ship_abc (gateway_util, truth-table tested) ORs: kins markers
    # present, any RAW canon rotary ≠ 0 (the peel subtracts fixture offsets
    # — exactly the case being fixed — so raw endpoints are the honest
    # input), any peeled-stream variation (fixture rotary offsets can
    # differ across epochs even with raw abc ≡ 0).
    _abc_all = feed_abc + rapid_abc
    ship_abc = should_ship_abc(
        bool(canon.kins_events),
        chain(((t[2][3], t[2][4], t[2][5]) for t in canon.feed),
              ((t[2][3], t[2][4], t[2][5]) for t in canon.rapid)),
        _abc_all)

    phase("decimate")
    # A2: RDP decimation (within _RDP_EPS_MM) of the two streams. Stats above
    # use the full canon.feed / canon.rapid counts so they remain accurate.
    # The streams are ONE path, merged by seq on the client: a vertex next to
    # a change of stream is an anchor in both (list_change_indices), so a
    # chord only ever spans motion that ran one move after the other.
    # eps is in display units (mm or inches) — the polylines are already
    # converted by the unit_scale multiplication above.
    #
    # Whenever abc ships, RDP runs in 6D (xyz + abc scaled by deg_to_unit)
    # so a straight-XYZ run with a rotary sweep only collapses when the
    # sweep is LINEAR across the run — which is lossless, because the
    # frontend re-subdivides rotary deltas by linear interpolation.
    # Constant abc columns contribute zero deviation, so the 6D pass on a
    # constant-tilt program decimates exactly like the 3D pass. _rdp_keep
    # is dimension-agnostic.
    eps = _RDP_EPS_MM if machine_units == "mm" else _RDP_EPS_MM / 25.4
    eps_sq = eps * eps
    deg_to_unit = 1.0 if machine_units == "mm" else 1.0 / 25.4  # 1° ≙ 1 mm
    pre_feed = len(feed)
    pre_rapid = len(rapid)

    def _rdp_points(xyz_list, abc_list):
        pts = np.asarray(xyz_list, dtype=np.float64)
        if ship_abc:
            abc = np.asarray(abc_list, dtype=np.float64) * deg_to_unit
            pts = np.hstack([pts, abc])
        return pts

    def _rdp_wire(xyz_list, abc_list):
        # the values as they ship (feed_bin / rapid_bin, *_abc: "<f4") and what
        # one unit of each is in the pose space of _rdp_points
        w = np.asarray(xyz_list, dtype=np.float32)
        if not ship_abc:
            return w, (1.0, 1.0, 1.0)
        return np.hstack([w, np.asarray(abc_list, dtype=np.float32)]), (1.0, 1.0, 1.0, deg_to_unit, deg_to_unit, deg_to_unit)

    def _rdp_times(tcum):
        return np.asarray(tcum, dtype=np.float64) if time_axis else None

    def _line_anchors(lines, seqs) -> List[int]:
        """Both sides of every change of the source line of a stream — at
        least one rendered point per source line (the run-from-line highlight
        maps onto it), and no chord takes the end of one line into the next: a
        segment reads the line of its END vertex, so the last move of a line
        of several (a loop, an arc) read as the line after it, and rapids that
        run straight on over several lines read their last one — a contact on
        `G0 Z20` was named `G0 Z5` (Codex R487 H1 and after). The same at a
        marked subroutine's ends: the line number there is another file's."""
        flips = np.flatnonzero(np.diff(np.asarray(lines, dtype=np.int64)))
        out = cast(List[int], np.unique(np.concatenate((flips, flips + 1))).tolist())
        if canon.sub_events:
            out.extend(seq_boundary_indices(seqs, {int(e[0]) + 1 for e in canon.sub_events}))
        return out

    _feed_q, _rapid_q = np.asarray(feed_seq, dtype=np.int64), np.asarray(rapid_seq, dtype=np.int64)
    _feed_changes = list_change_indices(_feed_q, _rapid_q)
    _rapid_changes = list_change_indices(_rapid_q, _feed_q)
    if len(feed) > 2:
        anchors = _line_anchors(feed_lines, feed_seq)
        anchors.extend(_feed_changes)      # _rdp_keep takes them in any order
        # Mode boundaries must survive decimation — a straight run crossing
        # a kins switch would otherwise collapse into one mixed segment
        # (both flip vertices: see mode_boundary_indices).
        if feed_mode:
            anchors = sorted(set(anchors) | mode_boundary_indices(feed_mode))
        if canon.tlo_events:
            # TLO/tool event boundaries (schema 8): a G43 followed by a feed
            # has no vertex of its own — anchor both sides so the offset
            # change survives decimation (see event_boundary_indices).
            anchors = sorted(set(anchors)
                             | event_boundary_indices(feed_seq, canon.tlo_events))
        if relabel_seqs:
            # A relabel vertex's exec-order predecessor (seq+1 = the inserted
            # vertex) must survive too: dropping it would extend the brk
            # connector backwards over REAL motion. Frame-only flips share a
            # mode, so mode_boundary_indices alone cannot anchor these.
            anchors = sorted(set(anchors)
                             | {i for i, s in enumerate(feed_seq) if s + 1 in relabel_seqs})
        if _rot_bounds:
            # Rotary-command boundaries (2026-09-11): both flip vertices,
            # like mode boundaries — the client stamps a segment with its
            # END vertex, so a collapsed run across the boundary would draw
            # real inherited motion riding the table.
            anchors = sorted(set(anchors) | seq_boundary_indices(feed_seq, _rot_bounds))
        if canon.probe_bands:
            anchors = sorted(set(anchors) | band_anchor_indices(feed_seq, canon.probe_bands))
        if _limit_bounds:
            # both ends of every reported limit stretch (Codex R177 VP-I130):
            # the jump poses a move that IS outside, never a chord's end
            anchors = sorted(set(anchors) | seq_boundary_indices(feed_seq, _limit_bounds))
        if feed_depp:
            # a mask or time-basis change and its predecessor (Codex R122
            # VP-I01): within one run every point moves by the same Δ — RDP
            # on the believed coordinates is exact for the corrected ones
            anchors = sorted(set(anchors) | mode_boundary_indices(feed_depp))
        keep = _rdp_keep(_rdp_points(feed, feed_abc), anchors, eps_sq, _rdp_times(feed_tcum), *_rdp_wire(feed, feed_abc))
        if len(keep) < len(feed):
            feed = [feed[i] for i in keep]
            feed_lines = [feed_lines[i] for i in keep]
            feed_abc = [feed_abc[i] for i in keep]
            feed_seq = [feed_seq[i] for i in keep]
            if feed_mode:
                feed_mode = [feed_mode[i] for i in keep]
            # CUMULATIVE time — sampling kept indices preserves the dropped
            # interior segments' durations in the next kept point's delta.
            feed_tcum = [feed_tcum[i] for i in keep]
            feed_out = reduce_outside_flags(feed_out, keep)
            if feed_depp:
                feed_depp = [feed_depp[i] for i in keep]
    if len(rapid) > 2:
        r_anchors = _line_anchors(rapid_lines, rapid_seq)
        r_anchors.extend(_rapid_changes)
        if rapid_mode:
            r_anchors = sorted(set(r_anchors) | mode_boundary_indices(rapid_mode))
        if canon.tlo_events:
            r_anchors = sorted(set(r_anchors)
                               | event_boundary_indices(rapid_seq, canon.tlo_events))
        if relabel_seqs:
            # Relabel vertices AND their in-stream predecessors (see the feed
            # anchor note): a dropped relabel vertex loses the brk flag; a
            # dropped predecessor stretches the brk connector over real motion.
            r_anchors = sorted(set(r_anchors)
                               | {i for i, s in enumerate(rapid_seq)
                                  if s in relabel_seqs or s + 1 in relabel_seqs})
        if _rot_bounds:
            r_anchors = sorted(set(r_anchors) | seq_boundary_indices(rapid_seq, _rot_bounds))
        if ustart_seqs:
            # Unknown-start vertices are ZERO-LENGTH (collinear by
            # construction — plain RDP would silently drop them) and their
            # in-stream predecessors bound the unknown connector; anchor
            # both, same reasoning as the relabel anchors above.
            _u_idx = {i for i, s in enumerate(rapid_seq) if s in ustart_seqs}
            r_anchors = sorted(set(r_anchors) | _u_idx
                               | {i - 1 for i in _u_idx if i > 0})
        if canon.probe_bands:
            r_anchors = sorted(set(r_anchors) | band_anchor_indices(rapid_seq, canon.probe_bands))
        if _limit_bounds:
            r_anchors = sorted(set(r_anchors) | seq_boundary_indices(rapid_seq, _limit_bounds))
        if rapid_depp:
            r_anchors = sorted(set(r_anchors) | mode_boundary_indices(rapid_depp))
        keep = _rdp_keep(_rdp_points(rapid, rapid_abc), r_anchors, eps_sq, _rdp_times(rapid_tcum), *_rdp_wire(rapid, rapid_abc))
        if len(keep) < len(rapid):
            rapid = [rapid[i] for i in keep]
            rapid_abc = [rapid_abc[i] for i in keep]
            rapid_lines = [rapid_lines[i] for i in keep]
            rapid_seq = [rapid_seq[i] for i in keep]
            rapid_tcum = [rapid_tcum[i] for i in keep]
            rapid_out = reduce_outside_flags(rapid_out, keep)
            if rapid_mode:
                rapid_mode = [rapid_mode[i] for i in keep]
            if rapid_brk:
                rapid_brk = [rapid_brk[i] for i in keep]
            if rapid_ustart:
                rapid_ustart = [rapid_ustart[i] for i in keep]
            if rapid_depp:
                rapid_depp = [rapid_depp[i] for i in keep]
    print(
        f"rdp feed {pre_feed}->{len(feed)} rapid {pre_rapid}->{len(rapid)} eps={eps:.5f} ship_abc={ship_abc}",
        file=sys.stderr, flush=True,
    )

    phase("bounds")
    # Bounding boxes over the rendered (post-RDP) polylines, in the same
    # raw-program coords as the points, computed here so the frontend skips an
    # O(n) main-thread scan per load (P4.1). Two boxes with different jobs:
    #
    #   bounds        — the *cut envelope* shown as the toolpath bounds box.
    #                   X/Y span feed + rapid (positioning moves belong to the
    #                   footprint); Z spans feed only, so retract/safe-height
    #                   rapids don't inflate the displayed Z extent.
    #   motion_bounds — the *full* motion envelope (feed + rapid, all axes),
    #                   used for the machine-limit overflow check: a rapid past
    #                   the machine bounds must still flag.
    #
    # `null` when the respective source polylines are empty (a rapid-only
    # program has a motion envelope but no cut envelope).
    bounds = None
    motion_bounds = None
    _mn = [float("inf"), float("inf"), float("inf")]
    _mx = [float("-inf"), float("-inf"), float("-inf")]
    _mmn = [float("inf"), float("inf"), float("inf")]
    _mmx = [float("-inf"), float("-inf"), float("-inf")]
    _any_feed = False
    _any_pt = False
    for _p in feed:
        _any_feed = _any_pt = True
        for _k in range(3):
            if _p[_k] < _mn[_k]:
                _mn[_k] = _p[_k]
            if _p[_k] > _mx[_k]:
                _mx[_k] = _p[_k]
            if _p[_k] < _mmn[_k]:
                _mmn[_k] = _p[_k]
            if _p[_k] > _mmx[_k]:
                _mmx[_k] = _p[_k]
    for _p in rapid:
        _any_pt = True
        for _k in range(2):
            if _p[_k] < _mn[_k]:
                _mn[_k] = _p[_k]
            if _p[_k] > _mx[_k]:
                _mx[_k] = _p[_k]
        for _k in range(3):
            if _p[_k] < _mmn[_k]:
                _mmn[_k] = _p[_k]
            if _p[_k] > _mmx[_k]:
                _mmx[_k] = _p[_k]
    if _any_feed:
        bounds = {"min": _mn, "max": _mx}
    if _any_pt:
        motion_bounds = {"min": _mmn, "max": _mmx}

    try:
        file_size = os.path.getsize(filename)
    except OSError:
        file_size = 0

    # Tool stats need BOTH sources. The interpreter only fires change_tool on
    # an executed M6 — the M600/M601 remap reaches its inner M6 via
    # tool_touch_off.ngc, which runs in the preview since the M600 plan, but
    # not where the toolsetter values are not vouched for, nor for a foreign
    # remap or a branch the preview does not take. The textual scan sees
    # M6/M600/M601 in the program text but can't expand subroutine loops the
    # interpreter does execute. Max/union of the two is the best honest
    # estimate.
    text_changes = 0
    text_tools = set()
    if _src_text:   # read once, further up (rotary-rebase command scan)
        text_changes, text_tools = scan_tool_stats(_src_text)

    stats = {
        "feedMoves": len(canon.feed),
        "rapidMoves": len(canon.rapid),
        "linearMoves": linear_moves,
        "arcMoves": canon.arc_moves,
        "feedDist": round(total_feed_dist, 2),
        "rapidDist": round(total_rapid_dist, 2),
        "linearDist": round(linear_dist, 2),
        "arcDist": round(arc_dist_scaled, 2),
        "feedTime": round(total_feed_time, 1),
        "rapidTime": round(total_rapid_time, 1),
        "totalTime": round(total_feed_time + total_rapid_time, 1),
        "feedRates": sorted(feed_rates),
        "toolChanges": max(canon.tool_changes, text_changes),
        "toolsUsed": sorted(canon.tools_used | text_tools),
        "unit": machine_units,
        "fileSize": file_size,
    }

    phase("wire")
    # Flat little-endian binaries for the wire (P4.1 end-state): feed/rapid as
    # float32 xyz triplets, feed_lines as uint32 (msgspec encodes bytes as msgpack
    # bin). vs nested [[x,y,z],...] lists this is ~12 B/point instead of ~28 B
    # (44.5 MB → ~14 MB on a heavy file), gzip/encode/decode get proportionally
    # cheaper at every hop, and the browser worker builds its Float32Array with
    # one memcpy instead of flattening 1M+ per-point JS arrays. Index alignment
    # is unchanged: point i ↔ feed_lines[i] ↔ float offset i*3.
    feed_bin = np.asarray(feed, dtype="<f4").tobytes() if feed else b""
    rapid_bin = np.asarray(rapid, dtype="<f4").tobytes() if rapid else b""
    feed_lines_bin = np.asarray(feed_lines, dtype="<u4").tobytes() if feed_lines else b""
    # Scrub-track ordering (stage 2): global execution-order sequence per point
    # (feed and rapid each sorted, interleaving recoverable by merging on seq)
    # + rapid source lines so the scrub can label rapids like feeds.
    feed_seq_bin = np.asarray(feed_seq, dtype="<u4").tobytes() if feed_seq else b""
    rapid_seq_bin = np.asarray(rapid_seq, dtype="<u4").tobytes() if rapid_seq else b""
    rapid_lines_bin = np.asarray(rapid_lines, dtype="<u4").tobytes() if rapid_lines else b""
    # Time axis (unified timeline phase 1): per-point CUMULATIVE seconds within
    # each stream — the client diffs per stream while merging, so the merged
    # track's cum parameter is program time. Absent when the INI lacks
    # MAX_VELOCITY (time_axis False) — client falls back to the distance axis.
    feed_tcum_bin = np.asarray(feed_tcum, dtype="<f4").tobytes() if (time_axis and feed_tcum) else b""
    rapid_tcum_bin = np.asarray(rapid_tcum, dtype="<f4").tobytes() if (time_axis and rapid_tcum) else b""

    # Per-point line trust (W2 P6): a point trusts its line number iff the
    # line exists in THIS file, can move the machine, its classified motion
    # kind is compatible with the stream the point sits in
    # (classify_motion_lines / line_trust_flags), AND the point is not
    # inside a marked `(WEBUI_SUB=…)` span — motion executed in a called
    # sub or remap carries THAT file's line numbers, which collide with the
    # main program's (see gateway_util.check_line_attribution for why the
    # number itself is unfixable). Computed on the SHIPPED (post-RDP)
    # lists: trust is a pure per-point function of (line, seq, stream), so
    # decimation commutes with it. Wholesale `lines_untrusted` — the run
    # highlight's kill switch — now means NO shipped point trusts; a main
    # program that calls subs keeps its own lines highlightable (pre-
    # schema-4 payloads disabled the whole highlight instead).
    feed_lineok = line_trust_flags(feed_lines, _line_cls, False)
    rapid_lineok = line_trust_flags(rapid_lines, _line_cls, True)
    sub_names = []
    feed_sub = rapid_sub = None
    feed_cline = rapid_cline = None
    if canon.sub_events:
        for _ev in canon.sub_events:
            _nm = _ev[1]
            if _nm is not None and _nm not in sub_names:
                sub_names.append(_nm)
        sub_names = sub_names[:254]   # u8 channel; 0xff = "no sub"
        _nm_index = {nm: i for i, nm in enumerate(sub_names)}
        feed_sub = resolve_sub_indices(feed_seq, canon.sub_events, _nm_index)
        rapid_sub = resolve_sub_indices(rapid_seq, canon.sub_events, _nm_index)
        # Call-site line attribution (W4): a span whose main-file call or
        # trigger line is known — the interpreter's word, the text scan its
        # cross-check (Codex R107) — stamps its points with that line (u16
        # wire channel, 0 = none) so the text-panel highlight tracks the
        # o-call/remap line instead of going dark. Unattributed spans keep
        # the chip-only display — noted, never guessed. Lines beyond the u16
        # range make no claim (same honest degradation).
        # the call sites were attributed with the limit records (above)
        for _note in _caller_notes:
            print(f"call-site attribution: {_note} — no line", file=sys.stderr, flush=True)
            _trace.emit("gcode.caller_disagrees", level="warn", note=_note)
        if _caller_map:
            feed_cline = [c if 0 < c <= 0xffff else 0 for c in
                          resolve_sub_callers(feed_seq, canon.sub_events,
                                              _caller_map)]
            rapid_cline = [c if 0 < c <= 0xffff else 0 for c in
                           resolve_sub_callers(rapid_seq, canon.sub_events,
                                               _caller_map)]
        if _unattributed:
            print(f"call-site attribution: no unique main-file site for "
                  f"{_unattributed} — those spans keep chip-only display",
                  file=sys.stderr, flush=True)
        feed_lineok = [0 if sb != 0xff else ok
                       for ok, sb in zip(feed_lineok, feed_sub)]
        rapid_lineok = [0 if sb != 0xff else ok
                        for ok, sb in zip(rapid_lineok, rapid_sub)]
    _n_pts = len(feed_lineok) + len(rapid_lineok)
    _n_ok = sum(feed_lineok) + sum(rapid_lineok)
    lines_untrusted = _n_pts > 0 and _n_ok == 0
    lines_untrusted_reason = "" if not lines_untrusted else (
        "no motion point attributes to a line of this file that could have "
        "produced it — the motion runs in called subroutines or remaps "
        "whose line numbers collide with this file's")
    if _n_pts and _n_ok < _n_pts:
        print(f"line trust: {_n_ok}/{_n_pts} shipped points trust their "
              f"line (marked subs: {sub_names or 'none'})",
              file=sys.stderr, flush=True)

    # (Unmarked-sub advisory, W3 P5: computed above, ahead of the rotary
    # boundary, into `unmarked_subs`.)

    # Include "file" so this dict is the EXACT GET /preview wire shape: the
    # gateway publishes these bytes verbatim (no decode + re-encode), which is
    # what keeps the multi-MB polyline from ever becoming Python objects on the
    # event-loop process (mmw#4 GC pressure).

    # Parse-time TLO snapshot (W2 P4): the tool-table rows this parse baked
    # into its per-line limit flags (canon TLO modeling reads s.tool_table),
    # for the tools the program touches plus the spindle tool. Rides the
    # payload as `parse_tlos` (client staleness hint + per-tool DIMS for the
    # collision sweep / scrub marker since schema 8: [id, xo, yo, zo,
    # diameter]) AND stderr as a `__TLO__` line (the gateway's drift edge —
    # the payload bytes are passthrough and never decoded there).
    # table_mtime anchors the broad drift signal: any re-measure writes the
    # file (G10 L1 saves through).
    _live_spindle = int(getattr(s, "tool_in_spindle", 0) or 0)
    _live_applied = getattr(s, "tool_offset", None)
    # A PINNED parse (the mid-run tool-table edge) reports the start state it
    # was seeded with, never the running program's own G43 / M6 (see
    # seeded_tool_meta); the live spindle tool's row still rides parse_tlos.
    _applied_tlo, _spindle_tool, _tlo_extra = seeded_tool_meta(
        _live_applied, _live_spindle, ctx.get("seed_tool"))
    _tlo_tools = set(int(t) for t in canon.tools_used) | _tlo_extra
    parse_tlos = []
    _tlo_seen = set()
    for _t in (getattr(s, "tool_table", None) or []):
        _tid = int(getattr(_t, "id", -1))
        # Dedupe by id: with a non-random toolchanger the spindle pocket
        # (index 0) repeats the loaded tool's id alongside its home pocket.
        if _tid > 0 and _tid in _tlo_tools and _tid not in _tlo_seen:
            _tlo_seen.add(_tid)
            parse_tlos.append([_tid, float(_t.xoffset), float(_t.yoffset),
                               float(_t.zoffset), float(_t.diameter)])
    # The APPLIED tool offset this parse was seeded with + the loaded tool
    # (TWP-09, review 2026-09-14): the drift edge compares the live applied
    # offset with THIS, like with like — the table row is only what a bare
    # G43 would apply; `G43 H<other>` or `G43.1` never matched it and the
    # gateway reparsed every debounce interval forever.
    print("__TLO__\t" + json.dumps(
        {"table_path": _tt_path, "table_mtime": _tt_mtime, "tlos": parse_tlos,
         "applied_tlo": _applied_tlo, "loaded_tool": _spindle_tool,
         # The start tool state this parse was seeded with (VP-I20): the
         # basis the verify edge compares the live offset with, and what a
         # pinned re-parse reproduces (bulk_pipeline.pinned_ctx).
         "start_known": _start["known"], "tlo_start": _start["xyz"],
         "start_mode": _start["mode"], "start_reason": _start["reason"]}),
        file=sys.stderr, flush=True)
    if _rot_seed is not None:
        # Rotary pose this parse was seeded with (W6) — the gateway's
        # drift edge. Absent line = no rotary sync (3-axis config).
        print("__ABCSEED__\t" + json.dumps(_rot_seed),
              file=sys.stderr, flush=True)
    # Switchkins state this parse ASSUMED (fifth freshness input): the ctx
    # values verbatim — None type on untracked configs, where the drift
    # edge then makes no claim. (kins_marker_policy gating in the gateway
    # means a type can only arrive on configs whose kins can switch.)
    print("__KINSSEED__\t" + json.dumps(
        {"type": live_kins_type, "frame": live_kins_frame}),
        file=sys.stderr, flush=True)
    # WCS offsets this parse baked (abc peel + soft-limit flags): the
    # gateway's offset-drift edge reparses when a touch-off moves them
    # with no pose change — the rotary Zero-All double-count class, and
    # the stale-soft-limit-flags-after-touch-off class. Absent line =
    # unreadable var rows (no claim).
    _g92_used = ctx.get("g92_offset")
    if _g92_used is None:
        _g92_used = getattr(s, "g92_offset", None)
    _wcs_off = wcs_offset_flat_from_var(var_wcs_rows, _g92_used)
    if _wcs_off is not None:
        print("__WCSOFF__\t" + json.dumps(_wcs_off),
              file=sys.stderr, flush=True)
    # The parameter basis this parse ran on (Codex R40 MR-I02): the raw text
    # before the live fixture patches, and the G92 it reports — a pinned
    # re-parse of the published payload gets both back.
    try:
        _g92_list = [float(v) for v in _g92_used] if _g92_used is not None else None
    except (TypeError, ValueError):
        _g92_list = None
    # The toolsetter basis (M600 plan, section 2): does the program run the
    # bundled routine (the gateway reads its values back when unconfirmed,
    # and re-parses when they change), and which of them may it write itself
    # (null: any — those turn "assumed" when it starts).
    _ts_writes = toolsetter_assigned_keys(_src_text or "", _remap_env)
    print("__TOOLSETTER__\t" + json.dumps({
        "routine": any(_ev[1] == "tool_touch_off" for _ev in canon.sub_events),
        "writes": None if _ts_writes is None else sorted(_ts_writes)}), file=sys.stderr, flush=True)
    print("__PARAMS__\t" + json.dumps({"text": param_text, "g92": _g92_list,
                                        "g5x_selects": list(getattr(canon, "g5x_selects", None) or [])}),
          file=sys.stderr, flush=True)

    phase("result")
    result = {"file": filename,
              # Parse-time tool-table rows [[tool, xo, yo, zo]…] for the
              # tools involved (W2 P4) — lets the client say "parsed with a
              # different T3 length" while a run is holding off the
              # gateway's idle-gated auto-reparse. Machine units.
              "parse_tlos": parse_tlos,
              # Wire-format generation (P1): the client banners an absent or
              # different stamp (EXPECTED_PREVIEW_SCHEMA) and offers Reparse;
              # the gateway poller auto-reparses on mismatch with its own
              # imported constant. Read fresh from gateway_util at every spawn
              # — this subprocess always reflects the code on disk, which is
              # exactly what makes a stale long-lived gateway detectable.
              "preview_schema": PREVIEW_SCHEMA,
              "feed": feed_bin, "feed_lines": feed_lines_bin,
              "feed_seq": feed_seq_bin, "rapid_seq": rapid_seq_bin,
              "rapid_lines": rapid_lines_bin,
              "feed_tcum": feed_tcum_bin, "rapid_tcum": rapid_tcum_bin,
              "rapid_rate": rapid_vel, "rot_rapid_rate": rot_rapid_vel,
              "tool_change_lines": main_file_tool_changes(canon.tool_change_events,
                                                          canon.sub_events, _caller_map),
              # M600 (docs/reviews/m600-preview.plan.md): where the routine
              # stopped predicting — [seq, tool, reason]; from the first one on
              # every point is an unknown-start endpoint and nothing is
              # limit-checked — and where its G43 applied the TABLE's length
              # (assumed, never measured) — [seq, tool, length].
              # [seq, tool, reason | length, line]: line = the verified
              # MAIN-file call the event belongs to, 0 when not verified —
              # the client puts a note on that call's row only (VP-I63).
              # (a position read names its own main-file line — the walk's
              # or the interpreter's, parity-ef plan E4; 0 = from the start)
              **({"probe_unpredicted": [[int(q), int(t), str(r),
                                         int((canon.position_read_lines[0] if r == "position_read"
                                              and canon.position_read_lines else at) or 0)]
                                        for (q, t, r, _k), at in zip(
                  canon.probe_events, main_file_event_lines([e[3] for e in canon.probe_events],
                                                            canon.sub_events, _caller_map))]}
                 if canon.probe_events else {}),
              **({"toollen_table": [[int(q), int(t), float(z) * unit_scale, int(at or 0)] for (q, t, z, _k), at in zip(
                  canon.toollen_events, main_file_event_lines([e[3] for e in canon.toollen_events],
                                                              canon.sub_events, _caller_map))]}
                 if canon.toollen_events else {}),
              # The probe's braking range (docs/reviews/parity-ef.plan.md F2):
              # [seq_start, seq_end, tool, line] — the segments seq_start <
              # seq <= seq_end run through a MODELED hull (findings there are
              # "possible", nothing there is certified); every point after
              # seq_start depends on the measurement (conditional). And the
              # notes where the modeled sequence may not hold: [seq, tool,
              # reason, line]. line as for probe_unpredicted.
              **({"probe_bands": [[int(a), int(b), int(t), int(at or 0)] for (a, b, t, _k), at in zip(
                  canon.probe_bands, main_file_event_lines([e[3] for e in canon.probe_bands],
                                                           canon.sub_events, _caller_map))]}
                 if canon.probe_bands else {}),
              **({"probe_notes": [[int(q), int(t), str(r), int(at or 0)] for (q, t, r, _k), at in zip(
                  canon.probe_notes, main_file_event_lines([e[3] for e in canon.probe_notes],
                                                           canon.sub_events, _caller_map))]}
                 if canon.probe_notes else {}),
              # the toolsetter basis the routine was read with (state, origin,
              # time, the values) — present when the gateway sent one
              **({"toolsetter_basis": {**_ts_used, "routine": any(_ev[1] == "tool_touch_off"
                                                                   for _ev in canon.sub_events)}}
                 if _ts_used else {}),
              # Lines that wrote an offset or a stored position while the
              # position was unknown after a tool change (Codex R95 VP-I53):
              # the axes stay unknown to the end; the check's note names it.
              **({"stale_offset_lines": list(canon.stale_offset_lines)} if canon.stale_offset_lines else {}),
              # The beginning untracked: the interpreter's words were not
              # available (Codex R132 VP-I80) — X, Y, Z unknown from the start.
              **({"start_dep_unavailable": canon.start_dep_unavailable} if canon.start_dep_unavailable else {}),
              # X, Y, Z unknown at the program's first point (Codex R133
              # VP-I84): no start can be bound there — no entry move.
              **({"start_unbound": list(canon.start_unbound)} if canon.start_unbound else {}),
              # ...and a beginning whose writes the text cannot place (o-words,
              # M98, an unreadable file): offsets or stored positions written
              # from the start's position there are not tracked (Codex R132,
              # the R132 table's point 8) — named, never assumed.
              **({"start_writes_untracked": True} if canon.start_writes_untracked else {}),
              # Lines whose position READ made every axis unknown to the end
              # (parity-ef plan E4; 0 = the text out of order may read
              # anywhere, from the program's start).
              **({"position_read_lines": list(canon.position_read_lines)} if canon.position_read_lines else {}),
              # ...and a program whose writes the text cannot place (o-words,
              # M98, an unreadable file): the note says they are not tracked.
              **({"stale_offset_untracked": True}
                 if canon.ever_stale and (canon.write_lines is None or canon.write_mode != "ordered") else {}),
              "rapid": rapid_bin, "stats": stats, "bounds": bounds,
              "motion_bounds": motion_bounds,
              "violations": violations, "violations_total": violations_total,
              # The start tool state (VP-I20): the offset the points before
              # the first TLO row were parsed under — the client's resolver
              # basis for them (tloEvents.ts). Absent with `start_known:
              # false`: nothing seeded, the limit verdict withheld below.
              "start_known": _start["known"],
              **({"tlo_start": _start["xyz"]} if _start["known"] else
                 {"start_reason": _start["reason"]}),
              # Whether the per-point line numbers actually index THIS file.
              # A program that calls an external subroutine or a remap gets
              # motion tagged with that file's line numbers, which collide with
              # the main program's. Unfixable (see check_line_attribution), but
              # detectable — and a wrong highlight is worse than none.
              "lines_untrusted": lines_untrusted,
              "lines_untrusted_reason": lines_untrusted_reason,
              # Which WCS this preview is expressed relative to, and which
              # fixtures the program actually cut in (W5d). `wcs_basis_index`
              # is the active WCS the parse was forced into — the one the
              # client re-adds; anything in `wcs_used` that differs from it is
              # a fixture the program moves to but the operator's DRO does not
              # read. Authoritative (sampled at motion), replacing a regex over
              # the first 8 KB of source that saw only the first WCS word.
              "wcs_basis_index": g5x_index if isinstance(g5x_index, int) else None,
              "wcs_used": list(canon.wcs_used),
              # The offsets this preview was actually parsed against, in MACHINE
              # units so the client can compare them straight against the live
              # status values. Differing means the preview is STALE — a touch-off
              # after load — and the client can say so and offer a re-parse
              # instead of the operator wondering why the path moved.
              "wcs_basis": {
                  "g5x": _basis_to_machine(_basis[0], unit_scale),
                  "g92": _basis_to_machine(_basis[1], unit_scale),
                  "rotation": _basis[2],
              },
              "parse_error": parse_error, "error_line": error_line}
    if _rot_cmd is not None:
        # Rotary-command boundary (2026-09-11): per rotary letter the seq of
        # the segment that first COMMANDS it (None = never — every vertex
        # inherits the seed for that axis), "unknown" = the seq from which
        # the text can no longer tell (a client treats everything at/after
        # it as commanded), and the seed itself. Absent = no rotary seed
        # (3-axis config / legacy) — the client keeps today's picture.
        result["rotary_cmd"] = {**_rot_cmd, "seed": _rot_seed}
    if ship_abc:
        # Per-vertex abc (degrees, per-epoch-peeled program coords),
        # index-aligned with feed/rapid. Present whenever abc is NEEDED to
        # pose tool-vs-work (should_ship_abc, W2 P3): a rotary sweeps, raw
        # abc ≠ 0 anywhere (a constant tilt — the per-epoch peel can zero
        # it), or switchkins markers are present. Absence still means
        # "programmed preview is already exact".
        result["feed_abc"] = np.asarray(feed_abc, dtype="<f4").tobytes() if feed_abc else b""
        result["rapid_abc"] = np.asarray(rapid_abc, dtype="<f4").tobytes() if rapid_abc else b""
    if _n_pts:
        # Per-point line trust (W2 P6), u8 0/1, index-aligned with
        # feed/rapid — which points may drive the text-panel highlight.
        result["feed_lineok"] = np.asarray(feed_lineok, dtype="<u1").tobytes() if feed_lineok else b""
        result["rapid_lineok"] = np.asarray(rapid_lineok, dtype="<u1").tobytes() if rapid_lineok else b""
    if feed_sub is not None:
        # Marked-subroutine membership (W2 P6): u8 index into sub_names,
        # 0xff = not in a marked sub — lets the UI say "in subroutine
        # (name)" instead of highlighting a colliding main-file line.
        # Present only when `(WEBUI_SUB=…)` markers executed.
        result["feed_sub"] = np.asarray(feed_sub, dtype="<u1").tobytes() if feed_sub else b""
        result["rapid_sub"] = np.asarray(rapid_sub, dtype="<u1").tobytes() if rapid_sub else b""
        result["sub_names"] = sub_names
    if feed_cline is not None:
        # Call-site attribution (W4, schema 7): u16 main-file line per
        # point, 0 = none. Present only when some span attributed.
        result["feed_cline"] = np.asarray(feed_cline, dtype="<u2").tobytes() if feed_cline else b""
        result["rapid_cline"] = np.asarray(rapid_cline, dtype="<u2").tobytes() if rapid_cline else b""
    if feed_mode is not None:
        # Per-vertex RAW switchkins type (u8), index-aligned with
        # feed/rapid — present ONLY when the program carried switchkins
        # markers (absence = no mode data, not "all identity"). Renamed
        # from the phase-2 feed_mode/rapid_mode world bools: a client
        # that predates the rename sees no mode field and degrades to
        # the honest "untracked" path instead of misreading types.
        result["feed_kinstype"] = np.asarray(feed_mode, dtype="<u1").tobytes() if feed_mode else b""
        result["rapid_kinstype"] = np.asarray(rapid_mode, dtype="<u1").tobytes() if rapid_mode else b""
        if canon.kins_frames:
            # TWP plane frames, execution-ordered: [seq, pre_rot_rad,
            # primary_deg, secondary_deg] — a frame at seq N governs
            # type-2 segments with seq > N (same convention as the type
            # markers). A handful per program, so a plain list rides the
            # msgpack wire; per-vertex resolution happens client-side.
            result["kins_frames"] = [
                [int(s), float(p), float(t1), float(t2)]
                for s, p, t1, t2 in canon.kins_frames]
    if rapid_brk is not None:
        # Flip relabel flags (u8), index-aligned with rapid: brk[i]=1 ⇒ the
        # segment INTO point i is a frame relabel at a stationary pose
        # (insert_flip_relabels — kins flips AND WCS-epoch flips), zero
        # machine motion — the client must never draw, sweep, time, or lerp
        # across it. Present (zeros included) whenever the insertion pass
        # ran, so absence identifies a legacy payload whose flip segments
        # still carry the raw phantom.
        result["rapid_brk"] = np.asarray(rapid_brk, dtype="<u1").tobytes() if rapid_brk else b""
    if rapid_ustart is not None:
        # Unknown-start flags (u8, W3 P1), index-aligned with rapid:
        # ustart[i]=1 ⇒ point i is a suppressed first-move ENDPOINT — the
        # segment into it is an unknown path (brk semantics client-side),
        # the vertex itself is a real commanded pose with 0 s / 0 dist.
        # Present only when the program has suppressed moves (schema ≥ 6).
        result["rapid_ustart"] = np.asarray(rapid_ustart, dtype="<u1").tobytes() if rapid_ustart else b""
    # The program's start-dependent beginning (docs/reviews/parity-ef.plan.md
    # E8): per stream, the points up to the last that carries a mask or a
    # time basis — a point past the arrays' end has neither. `*_dep` u8 (bit 0
    # X, 1 Y, 2 Z: the axis still holds the start's value plus the deltas
    # since; present only when a bit is set), `*_dep_basis` u8 (the move
    # ending there, from a start-dependent position: 1 rapid, 2 feed at
    # `*_dep_f` machine units / min, 3 a feed whose time this cannot say —
    # G93, G95, no F), `*_dep_f` f32. `start_believed` [x, y, z]: the start
    # the parse assumed, in the program frame of the first point's epoch and
    # machine units like every point — the client's Δ is the bound start
    # basis minus it.
    def _dep_prefix(depp):
        n = 0
        for i, (m, b, _f) in enumerate(depp):
            if m or b:
                n = i + 1
        return depp[:n]
    _fd, _rd = _dep_prefix(feed_depp), _dep_prefix(rapid_depp)
    if _fd or _rd:
        if any(m for m, _b, _f in chain(_fd, _rd)):
            result["feed_dep"] = np.asarray([m for m, _b, _f in _fd], dtype="<u1").tobytes()
            result["rapid_dep"] = np.asarray([m for m, _b, _f in _rd], dtype="<u1").tobytes()
        result["feed_dep_basis"] = np.asarray([b for _m, b, _f in _fd], dtype="<u1").tobytes()
        result["rapid_dep_basis"] = np.asarray([b for _m, b, _f in _rd], dtype="<u1").tobytes()
        result["feed_dep_f"] = np.asarray([f for _m, _b, f in _fd], dtype="<f4").tobytes()
        result["rapid_dep_f"] = np.asarray([f for _m, _b, f in _rd], dtype="<f4").tobytes()
    if any(b == 3 for _m, b, _f in chain(_fd, _rd)):
        # The limits the planner never exceeds (plan E7, Codex R123/R124): a
        # feed in the beginning whose time this cannot say (G93, G95, no F)
        # takes the shortest duration they allow — per axis MAX_VELOCITY and
        # [TRAJ] MAX_LINEAR_VELOCITY, machine units / s; a missing or invalid
        # one is null: no invented finite duration.
        _pos = lambda v: v if v is not None and v > 0 and math.isfinite(v) else None
        result["axis_vmax"] = [_pos(_ini_vel(f"AXIS_{_l}", "MAX_VELOCITY")) for _l in "XYZ"]
        result["traj_vmax"] = _pos(_ini_vel("TRAJ", "MAX_LINEAR_VELOCITY"))
    if canon.start_lo is not None and (canon.feed or canon.rapid):
        _first = min(([(canon.feed[0][5], feed_epoch[0])] if canon.feed else [])
                     + ([(canon.rapid[0][4], rapid_epoch[0])] if canon.rapid else []))
        _e = _ep[_first[1]]
        _dx, _dy = canon.start_lo[0] - _e[0], canon.start_lo[1] - _e[1]
        result["start_believed"] = [float((_dx * _e[6] + _dy * _e[7]) * unit_scale),
                                    float((-_dx * _e[7] + _dy * _e[6]) * unit_scale),
                                    float((canon.start_lo[2] - _e[2]) * unit_scale)]
    if flips_unresolved:
        # Flips the twins could not evaluate (no twin for the family, or
        # a frameless type-2 side): their segments keep the raw phantom
        # geometry. Unhandled ≠ handled — the count rides the wire so
        # the sweep/UI can say so instead of implying a clean track.
        result["kins_flips_unresolved"] = flips_unresolved
    if flips_carry_spans:
        # Segments whose geometry a relabel CARRY moved (the post-g69 class):
        # an axis the post-flip blocks never command keeps the pre-flip value
        # in the un-resynced offline interpreter, so the correction is carried
        # until that axis is re-commanded. Canon-endpoint replay cannot tell
        # "held" from "commanded to exactly the stale value", so the reach of
        # the carry rides the wire instead of being silently assumed.
        result["kins_carry_spans"] = flips_carry_spans
    if canon.wcs_events:
        # WCS epoch rows (review P2), execution-ordered: [seq, g5x_index,
        # rotation_deg, rewritten, g5x x6, g92 x6] — MACHINE units, the
        # basis each epoch's endpoints were peeled against. An event at seq
        # N governs segments with seq > N (marker convention). `rewritten`
        # = the PROGRAM wrote these offsets (G10 L2 / mid-program G92) so
        # the live table row is not authoritative for this epoch — the
        # client re-adds the snapshot instead of the live row. Always ≥1
        # row when motion exists, so absence unambiguously means a legacy
        # payload. A handful of small rows — GC discipline intact.
        _e0_g92 = canon.wcs_events[0][2][1]
        # The value comparison alone misses a G10 L2 that writes the SAME
        # numbers the var row already holds — a program re-asserting its own
        # offsets every run then reads as operator-owned, and the client
        # re-adds the LIVE row, so a touch-off between parse and display
        # moves the preview somewhere the machine will never go. Union in
        # what the SOURCE says the program writes.
        _wr_explicit, _wr_active = wcs_rewrite_targets(_src_text)
        result["wcs_frames"] = []
        for _eseq, _eidx, _ebasis in canon.wcs_events:
            _rw = (wcs_event_rewritten(_ebasis, _eidx, var_wcs_rows,
                                       _e0_g92, unit_scale)
                   or _wr_active or (_eidx in _wr_explicit))
            result["wcs_frames"].append(
                [int(_eseq), int(_eidx or 0), float(_ebasis[2]),
                 1 if _rw else 0]
                + [float(v) for v in _basis_to_machine(_ebasis[0], unit_scale)[:6]]
                + [float(v) for v in _basis_to_machine(_ebasis[1], unit_scale)[:6]])
    if canon.tlo_events:
        # TLO/tool event rows (schema 8), execution-ordered: [seq, xo, yo,
        # zo, tool] — MACHINE units, the offset + tool the program itself
        # put in effect at that point (G43/G43.1/G49 and executed M6 on
        # program lines; tool -1 = no M6 executed yet, inherit the loaded
        # tool). A row at seq N governs segments with seq > N; two rows at
        # one seq resolve last-wins. Segments BEFORE the first row ran
        # under the START tool state the parse was seeded with — `tlo_start`
        # (VP-I20); the client resolves "no row" to the tool basis it
        # normalises to (tloEvents.ts). Absent = the program never changes
        # tool or offset: every point is "before the first row".
        result["tlo_events"] = [
            [int(_s), float(_xo) * unit_scale, float(_yo) * unit_scale,
             float(_zo) * unit_scale, int(_tool)]
            for _s, _xo, _yo, _zo, _tool in canon.tlo_events]
    if kins_end_type is not None and kins_active:
        # Load-time lint (2026-09-03): the type the program's LAST switchkins
        # marker leaves in effect. M2 restores G54 but not the kins pin, so a
        # program ending in TOOL/TCP kins strands the machine in that frame
        # (the demo's `;g69`). Present only when the program itself switched
        # — absent = not applicable, never "0 = fine". kins_active: on a
        # non-switchable declaration the markers are stale noise (above).
        result["kins_end_type"] = kins_end_type
        if kins_end_type != 0:
            print(f"kins at end: type {kins_end_type} — the program does not "
                  f"restore identity (G69 / M428) before M2", file=sys.stderr, flush=True)
    if axis_limits:
        # Per-vertex outside-limits verdict (2026-09-12): the segment ENDING
        # at each shipped vertex (its decimated run included) had a joint
        # beyond the checked window. Absent = unchecked (no window).
        result["feed_outside"] = np.asarray(feed_out, dtype="<u1").tobytes() if feed_out else b""
        result["rapid_outside"] = np.asarray(rapid_out, dtype="<u1").tobytes() if rapid_out else b""
    if world_unchecked:
        # World-mode segments with no kins twin to check against —
        # unchecked ≠ clean, so the count rides the wire and the UI says
        # "not validated" instead of implying a pass.
        result["violations_world_unchecked"] = world_unchecked
    if unmarked_subs:
        # Unmarked-sub advisory (W3 P5, schema 6): called external subs
        # with no WEBUI_SUB markers — the stats dialog shows one info-tier
        # hint. Present only when non-empty.
        result["unmarked_subs"] = unmarked_subs
    if not _start["known"]:
        # Unknown start (plan Fassung 3 A, Codex R54): every point before the
        # program's own G43/G49 — and X/Y alike — ran under an offset nobody
        # knows, so no verdict is given at all: unchecked ≠ clean.
        result["violations"] = None
        result["violations_total"] = 0
        result["violations_reason"] = "start_unknown"
        result.pop("feed_outside", None)
        result.pop("rapid_outside", None)
        result.pop("violations_world_unchecked", None)
        print(f"limits: start tool offset unknown ({_start['reason']}) — no verdict",
              file=sys.stderr, flush=True)
    if _refusal:
        # Present only when a remap refused the program — the operator's
        # reason for an otherwise clean, EMPTY payload (task would refuse
        # the same line). Machine-readable stderr twin for the gateway
        # trace, like __PARTIAL__.
        _pr = refusal_payload(_refusal, canon.sub_events, _caller_map,
                              source_text=_src_text)
        result["parse_refused"] = _pr
        print(f"__REFUSED__\t{_pr.get('line') or ''}\t{_pr['message']}",
              file=sys.stderr, flush=True)
    return result


def _on_sigterm(signum, frame):
    # The gateway cancels a superseded parse with SIGTERM
    # (bulk_pipeline.cancel_inflight): leave through SystemExit so parse()'s
    # `finally` removes the temp var-file dir. Raised inside a canon
    # callback it propagates out of gcode.parse (gcodemodule counts the
    # failed callback and returns); the gateway ignores the exit code of a
    # parse it cancelled, and kills after 2 s if this never ran.
    raise SystemExit(143)


def apply_nice(level) -> None:
    """Lower this process's CPU priority by `level` (the pinned mid-run
    parse yields CPU to LinuxCNC's task during a run — a priority, not a
    latency guarantee). A
    refused nice is reported and the parse goes on — the preview is still
    wanted, and the trace says it ran un-niced."""
    if not level:
        return
    try:
        got = os.nice(int(level))
        print(f"__NICE__\t{got}", file=sys.stderr, flush=True)
    except (OSError, TypeError, ValueError) as e:
        print(f"__NICE__\tfailed {type(e).__name__}: {e}", file=sys.stderr, flush=True)


def verify_same(path, out) -> bool:
    """Compare this parse's encoded payload with the published one at `path`
    (raw or gzip msgpack, written by the gateway). Both sides go through the
    same decode, so the comparison sees exactly what a client would. Any
    failure to read is "not the same" — the fresh payload is then published.
    Says why on a `__VERIFY__` stderr line."""
    import gzip
    try:
        with open(path, "rb") as f:
            raw = f.read()
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        same, why = compare_preview_payloads(msgspec.msgpack.decode(raw),
                                             msgspec.msgpack.decode(out))
    except Exception as e:  # noqa: BLE001 — any doubt publishes
        same, why = False, f"published payload unreadable: {type(e).__name__}: {e}"
    print("__VERIFY__\t" + json.dumps({"same": same, "why": why}), file=sys.stderr, flush=True)
    return same


def stamped_parse(ctx: dict, err=None) -> dict:
    """parse(ctx) between its own bounds on the VM's monotonic clock (Codex
    R185 VP185-01): `__PARSE_T0__` right before the call, `__PARSE_T1__`
    right after it returned — the browser-PC report binds a run check's slice
    to a parse by them; the gateway's spawn and done records lie outside the
    work by its waits. Each line goes out flushed as it happens: a parse cut
    short leaves its start and no end, never an invented one."""
    err = err if err is not None else sys.stderr
    print(f"__PARSE_T0__\t{time.monotonic_ns()}", file=err, flush=True)
    result = parse(ctx)
    print(f"__PARSE_T1__\t{time.monotonic_ns()}", file=err, flush=True)
    return result


def main() -> None:
    import signal
    signal.signal(signal.SIGTERM, _on_sigterm)
    t_main = time.monotonic()
    # M1: the witness pipe the gateway passed (its write end's number)
    _wfd = os.environ.get("LCNC_PREVIEW_WITNESS_FD")
    if _wfd:
        gcode_canon.set_witness_fd(int(_wfd))
    _wb = os.environ.get("LCNC_PREVIEW_WORK_BOUNDS")
    if _wb:
        WORK_BOUNDS.update(json.loads(_wb))
    phase("setup")
    start_reporter()
    raw = sys.stdin.buffer.read()
    try:
        ctx = msgspec.msgpack.decode(raw)
    except Exception as e:
        print(f"bad context: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        sys.exit(2)
    apply_nice(ctx.get("nice"))
    try:
        result = stamped_parse(ctx)
    except Exception as e:
        print(f"parse failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        sys.exit(3)
    t_parse_done = time.monotonic()
    phase("encode")
    out = msgspec.msgpack.encode(result)
    phase("output")
    if ctx.get("verify_against") and verify_same(ctx["verify_against"], out):
        # VERIFY at the actual offset (VP-I20, plan Fassungen 4–6): every
        # consumer gets the same inputs from the published payload,
        # normalised to this parse's start — nothing to publish. No stdout;
        # the gateway records the new tool basis from the __TLO__ line.
        print("__SAME__", file=sys.stderr, flush=True)
    else:
        sys.stdout.buffer.write(out)
        sys.stdout.buffer.flush()
    # Out-of-band schema stamp for the gateway (P1): the pipeline publishes
    # stdout as PASSTHROUGH bytes (GC discipline — it must never decode the
    # multi-MB payload), so the stamp it records at publish time rides stderr,
    # which it already line-parses for __PARTIAL__. Emitted only on success —
    # a failed parse publishes nothing.
    print(f"__SCHEMA__\t{PREVIEW_SCHEMA}", file=sys.stderr, flush=True)
    t_end = time.monotonic()
    print(
        f"worker total_ms={(t_end - t_main)*1000:.0f} "
        f"parse_section_ms={(t_parse_done - t_main)*1000:.0f} "
        f"encode_ms={(t_end - t_parse_done)*1000:.0f} "
        f"output={len(out)}B",
        file=sys.stderr, flush=True,
    )


if __name__ == "__main__":
    main()
