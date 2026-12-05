#!/usr/bin/env python3
"""Shared G-code preview canon + var-file patching.

Lives outside gateway.py so the subprocess worker (gcode_parse_worker.py)
can import the same class without dragging gateway state in. Gateway uses
apply_var_patches() when building the context handed to the worker.
"""

import math
import os
import sys
import time
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
from rs274.interpret import Translated, ArcsToSegmentsMixin, StatMixin

from gateway_util import (
    parse_kinstype_marker, parse_twpframe_marker, parse_sub_marker, parse_m600_marker, parse_pos_marker,
)


# Adaptive arc tessellation (A1). Chord tolerance in canon units (inches —
# LinuxCNC internal). 0.001 in ≈ 0.025 mm — sub-pixel at typical viewports.
# Bounds prevent both pathological coarsness on tiny arcs and runaway segment
# counts on huge-radius arcs where the controller would still emit a smooth
# enough preview at 64 segments per full circle.
_ARC_EPS = 0.001
_ARC_MIN_SEGS = 8
_ARC_MAX_SEGS = 64

# The interpreter's OWN word on where a callback comes from (Codex R107,
# measured natively on 2.9.4): gcode.parse runs LinuxCNC's interpreter in
# this process, and its Python face — the module `interpreter`, built into
# gcode.so — is importable while a parse runs (not before the first one).
# `interpreter.this` is that interpreter: `call_level`, `remap_level`,
# `filename`, `sequence_number`, `blocks[1..remap_level].executing_remap
# .name` (the remapped codes running, outermost first: "M200", "M600",
# "G88.1") and `sub_context[k]` — each calling frame's `filename` and the
# byte `position` just after the line it called from. next_line tells none
# of it: it fires only when the sequence number CHANGES, so a body line
# numbered like the line before it reports nothing at all (Codex R107
# VP-I61: a foreign M600's `G53 G0 Z0` on its line 2 after the main
# program's line 2).
_INTERP = None


def interp_this():
    """`interpreter.this`, or None outside a parse or without the module."""
    global _INTERP
    if _INTERP is None:
        try:
            # the embedded interpreter's module exists only inside a parse: its
            # stub (typings/interpreter.pyi) has no source anywhere else
            import interpreter as _INTERP   # noqa: F811  # pyright: ignore[reportMissingModuleSource]
        except ImportError:
            return None
    return getattr(_INTERP, "this", None)




# M1: the witness channel — its own pipe (the gateway passes its write end
# and names it in LCNC_PREVIEW_WITNESS_FD), never stderr: a witness written
# from the worker's reporter thread could land inside a long stderr line the
# main thread is writing (a `__LIMITS__` JSON past the buffer). Each witness
# is ONE os.write of one short line (< PIPE_BUF: atomic). None: no channel
# (a unit test, a run without the gateway) — the witnesses go nowhere.
_witness_fd: Optional[int] = None


def set_witness_fd(fd: Optional[int]) -> None:
    global _witness_fd
    _witness_fd = fd


def witness(line: str) -> None:
    if _witness_fd is not None:
        os.write(_witness_fd, (line + "\n").encode())


class ParseCapReached(Exception):
    """A work bound of the preview parse was reached (M1): the parse stops;
    the `__CAP__` line names the bound."""

class PreviewCanon(Translated, ArcsToSegmentsMixin, StatMixin):
    # Does the CONTROLLER move the machine at an M6 where the preview cannot
    # see it? Only [EMCIO] TOOL_CHANGE_POSITION does — task's CHANGE_TOOL
    # issues that motion itself, no canon call. Then the move after the
    # change starts where no parse can know (first_move). The interpreter's
    # own quill-up (TOOL_CHANGE_QUILL_UP) and G30 (TOOL_CHANGE_AT_G30) moves
    # are STRAIGHT_TRAVERSE canon calls before CHANGE_TOOL (interp_convert.cc
    # convert_tool_change) and recorded here like a remap's own moves, so
    # without a tool change position the next move starts where the machine
    # stands. The worker sets it from the INI; the default keeps the unknown
    # start.
    tool_change_moves = True
    # The axes that unseen move changes (canonical 0–8, X Y Z A B C U V W):
    # the ones TOOL_CHANGE_POSITION names. The worker sets it; default all.
    tool_change_axes = tuple(range(9))
    # Axes whose REAL value the preview cannot know (Codex R92 VP-I51): after
    # such an M6 the controller stands at the tool change position, but the
    # preview interpreter resyncs from its own last endpoint (gcodemodule's
    # GET_EXTERNAL_POSITION_* answer in C, never through this canon), so
    # every axis a block leaves out, an arc's centre and an incremental move
    # are computed from the old position. While any axis is stale, every
    # motion — traverse, feed, probe, tap or arc — is recorded as a
    # zero-length unknown-start endpoint at its end: no invented path, no
    # duration, the sweep names it. A block re-establishes the axes whose
    # PROGRAM coordinate differs between where the block began and where it
    # ENDED (`_program`: a rotated frame turns an X move into a machine X and
    # Y change — Codex R93 VP-I51 B; a G76 ends with X on its drive line, the
    # stale start, so X stays stale — R94 C) — only once the block
    # has run and only if it ran ABSOLUTE: the distance mode a block runs in
    # shows at the NEXT line (the state arrives before its block), so nothing
    # is re-established inside a block (a G91 G81 in one block recorded its
    # feed and retract as known — R93 A) and a G90 G0 X Y Z makes the next
    # block known. A change of the XY rotation while X or Y is stale makes
    # both stale: the new program X holds the unknown old Y (R94 D). A canned
    # cycle under G98 never re-establishes its plane's normal axis: it
    # retracts to max(the height before the cycle, R) — the real, unknown
    # height when that lies above R, whatever the preview believes
    # (interp_cycles `if (old_cc < r) … clear_cc = old_cc`). An OFFSET, a
    # tool offset or a stored position written FROM the position while an
    # axis is stale (G92, G10 L20 / L10 / L11, G28.1, G30.1) is the preview's
    # guess for good: an absolute move repairs the program coordinate, never
    # such a value, so those axes stay stale to the program's end
    # (`_frame_unknown`; Codex R95 VP-I53). No canon call tells an L20 from
    # an explicit L2, and an L20 on an inactive fixture or a G28.1 makes no
    # call at all, nor does the state show them reliably (a following G90
    # overwrites the block's non-modal code before any next_line sees it —
    # measured), so the MAIN file's text decides (`write_lines`, from
    # gateway_util.position_write_lines, set by the worker with a tool change
    # position): at each next_line the lines run since the last one. An
    # inactive fixture's write takes effect at the switch to it
    # (`_reg_unknown`). Out of text order (`write_mode` inline / foreign) the
    # text speaks only for lines known to have run, and the active
    # registers' callbacks report every write as an EVENT (Codex R97: a value
    # computed equal is no proof of none). The lines go to the check's note
    # (`stale_offset_lines`).
    # Always REASSIGNED (frozenset / tuple / dict): the class values are the
    # shared defaults.
    stale = frozenset()
    _frame_unknown = frozenset()
    stale_offset_lines = ()
    # the worker sets it per parse; DECLARED only — LinuxCNC's gcode module asks
    # whether the canon carries it, so no class default may stand in
    parameter_file: str
    write_lines: Optional[dict] = None
    write_mode: str = "ordered"          # gateway_util.position_write_lines: ordered | inline | foreign
    _switch_g92_line = None
    ever_stale = False
    _reg_unknown = {}
    _pending_offset_lines = ()
    _block_start = None
    # The program's START (docs/reviews/parity-ef.plan.md E, Codex R122–R125):
    # X, Y and Z stand where the machine stands when the program starts — a
    # value no parse knows; the client binds it to the check's start basis.
    # `dep`: the axes whose value still depends on it. Every axis at the
    # program's start; an axis leaves it when a block commands it ABSOLUTELY
    # — read from the interpreter's own words in the callback
    # (blocks[0].x_flag…z_flag, g_modes[0]: 530 G53 / 280 G28 / 300 G30,
    # distance_mode), never from a changed value (`G0 X0` at a believed X0
    # commands X). Only straight moves under identity kinematics, X/Y
    # unrotated, keep it (a per-axis translation, the same for the believed
    # and the real path); any other motion hands the dep axes to `stale`
    # (unknown, never bound). Per emitted segment `dep_seg[seq] = (before,
    # after)` masks (1 X, 2 Y, 4 Z) and, while one is set, `dep_time[seq] =
    # (basis, rate)`: 1 a rapid, 2 a feed in units per minute at `rate`
    # (canon units / s, like `feed`), 3 a feed whose time the start changes in
    # a way this cannot say (G93, G95, no F).
    dep: frozenset[int] = frozenset()
    # The believed start (`start_believed` on the wire; P6-a, machine-day F9,
    # plan docs/reviews/maschinentag.r457.p6a-plan-v3.md, Codex R456/R457):
    # the interpreter's position in the callback that records the program's
    # FIRST point — the position every dependent axis of that point is made
    # of (an axis a block leaves out keeps `current_*`). Not the canon's
    # initial `lo` (machine zero, not program zero: the whole fixture off on
    # every config without a rotary sync initcode), and not a read at the
    # program's begin: there the interpreter may already be in a frame, unit
    # or offset the canon has not been told yet, or its position may still be
    # reset by an M6 / M61 / G10 L0 / probe before the first motion. In the
    # canon frame of that point (its offsets: the epoch `_next_seq` stamps)
    # and re-based to the tool offset at the program's begin (`_start_tlo`,
    # the start tool basis the client binds in). None — no believed start,
    # X, Y, Z unbound — wherever that callback gives no read.
    start_lo = None
    _start_tlo = (0.0, 0.0, 0.0)
    # The read of the motion callback now running, while no point is
    # recorded yet: set at the handler's top, gone when it returns — only
    # `_next_seq` at the first point turns it into `start_lo`, so a callback
    # that records nothing (suppressed, a zero-segment arc, an initcode)
    # leaves no read for a later one, and a recorder no handler covers finds
    # none (fail closed).
    _start_proof = None
    start_kins_type: Optional[int] = 0
    _block_moves = 0
    _internal_move = False
    # Position READS (plan E4): a value read from the position while the
    # axis it reads is start-dependent or unknown is the preview's guess —
    # it may become a later absolute target, an offset or a branch — so from
    # there EVERY axis is unknown to the program's end (reason
    # "position_read", its line in `position_read_lines`). The worker hands
    # in where: `read_lines` {main-file line: axes | None (any)} for a text
    # that runs in order (the walk below places a line without a callback;
    # a line with one is judged at its first callback, before its motion),
    # `read_remaps` {interpreter name: axes | None} for the remapped codes
    # whose bodies may read (judged at every callback the interpreter shows
    # inside one), `read_from_start` for a text out of order that may read
    # anywhere. The bundled routine marks its own reads (WEBUI_POS_*):
    # `_pos_saved` the X/Y/Z state at its save, `_pos_return` the return
    # move still to take it (one: X/Y at the top of travel — Z stays up).
    read_lines: Optional[dict] = None
    read_remaps = {}
    read_from_start = False
    _read_setup: Optional[Callable[[], None]] = None              # the worker's, run once at the first callback
    # Without the interpreter's words no block can be told to command an
    # axis (Codex R132 VP-I80): the beginning is unknown, said on the wire.
    start_dep_unavailable = None
    # The worker's: a write FROM the position the canon cannot see may run
    # in this program (Codex R133 VP-I88) — the start's position may be
    # stored, the moves after the beginning may run elsewhere.
    start_writes_untracked = False
    # X, Y, Z that are unknown (not start-dependent) at the program's FIRST
    # point (Codex R133 VP-I84): a tool change at a position no parse sees,
    # a rotated frame, a write from the position before it. That point is no
    # start a live pose can be bound to — no entry move.
    start_unbound = None
    # The declared kinematics cannot switch: kins markers are noise (the
    # worker's kins_marker_policy "ignore"), the labeling stays identity.
    kins_markers_ignored = False
    position_read_lines = ()
    _read_done = frozenset()
    _pos_saved = None
    _pos_return = 0
    # M600 in the preview (docs/reviews/m600-preview.plan.md, Codex R102–R104):
    # the bundled tool_touch_off.ngc runs in the preview. Where its probe
    # cannot be predicted it stops at the probe's start with
    # `(WEBUI_PROBE_UNPREDICTED=<reason>)`: the machine's probe may trip
    # anywhere on its travel, the length it measures and the offset the
    # routine applies are unknown, so from there EVERY axis is unknown to the
    # program's end — `_frame_unknown`, which no move re-establishes (the
    # state table's rows from the probe's start on). The worker says so
    # (`toolsetter_unpredictable`) where the toolsetter's values are unknown:
    # then from the routine's start. `probe_events` [(seq, tool, reason, k)],
    # k = the sub-span markers seen (gateway_util.main_file_event_lines).
    # `(WEBUI_TOOLLEN_TABLE)` before the routine's G10 / G43 says the length
    # they apply is the TABLE's (assumed): paired with the next G43 of the
    # same call only — any sub marker before it (the call's end) discards it.
    # `toollen_events` [(seq, tool, zo, k)].
    probe_events: Tuple[tuple, ...] = ()
    toollen_events: Tuple[tuple, ...] = ()
    # The probe's braking range (docs/reviews/parity-ef.plan.md F2): from
    # `(WEBUI_PROBE_BAND)` (just after the trip point) to `(WEBUI_PROBE_BAND_END)`
    # the routine moves only Z through a modeled hull — [(seq_start, seq_end,
    # tool, k)]: the segments seq_start < seq <= seq_end are the band. And
    # `(WEBUI_PROBE_NOTE=<reason>)` where the modeled sequence may not hold —
    # [(seq, tool, reason, k)]. k as for probe_events.
    probe_bands: Tuple[tuple, ...] = ()
    probe_notes: Tuple[tuple, ...] = ()
    _band_open = None
    toolsetter_unpredictable = None
    _probe_unknown = False
    _toollen_open = False
    # An M600 / M601 remap that is not the suite's (gateway_util
    # foreign_m600_codes): the preview cannot know what the call does — from
    # it, every axis is unknown. Its lines from the main file's text; in
    # text order (`ordered`) the mark lands where the block BEFORE the call
    # has run (a remap trigger line gets no next_line), else — lines that
    # need not run in text order — at the program's start.
    # The lines come with the remapped codes (`foreign_codes`, "m600"): the
    # interpreter says when one of them runs (`remaps_running`) — from that
    # callback on, before anything it records, all is unknown. The text adds
    # what the preview may not run where the machine does (a body's branch
    # on a value only the run has): in text order from the first main-file
    # line that may call it (`main_line`, the interpreter's), else from the
    # program's start; without the interpreter's word from the start too.
    foreign_m600_lines = frozenset()
    foreign_m600_mode = "ordered"
    foreign_codes = frozenset()
    # The MAIN program (the worker sets it, set_main_file): its real path and
    # bytes — a frame's `position` is a byte offset (a `%` file with CRLF and
    # UTF-8 comments measured too).
    main_file = None
    _main_raw = None
    _main_nl = None
    _main_names = {}
    interp = staticmethod(interp_this)    # a fake in the unit tests
    # The position-write walk in MAIN-file lines: where the last next_line
    # ran, and every stale set seen while it ran (a remap body's blocks run
    # inside the line that called it).
    _walk_line = 0
    _walk_stale = frozenset()
    _CYCLES = frozenset((730, 810, 820, 830, 840, 850, 860, 870, 880, 890))
    _PLANE_NORMAL = {170: 2, 180: 1, 190: 0, 171: 8, 181: 7, 191: 6}

    """Lightweight canon that collects feed/rapid polylines for 3D preview."""

    def __init__(self, s, random=0):
        StatMixin.__init__(self, s, random)
        self.feed = []          # [(lineno, start_9, end_9, feedrate, tlo_3, seq)]
        self.rapid = []         # [(lineno, start_9, end_9, tlo_3, seq)]
        # Global segment sequence across feed AND rapid. The two lists are
        # each in execution order, but interleaving between them is lost —
        # seq restores it so the scrub track can replay segments in true
        # program order (feed[i] before/after rapid[j] is undecidable from
        # line numbers alone once subroutine loops revisit lines).
        self.seq = 0
        self.lineno = -1
        self.feedrate = 1.0
        self.lo = (0,) * 9
        self.first_move = True
        self.suppress = 0
        self.arc_dist = 0.0
        self.arc_moves = 0
        self.tools_used = set()
        self.tool_changes = 0
        # [(lineno, tool_idx, k, main)] in execution order; k = the sub-span
        # markers seen so far (len(sub_events)): an M6 inside a marked sub —
        # the M600 routine's own — carries the SUB file's line; main = the
        # main-file line the interpreter ran (main_line, None where it
        # cannot tell) — gateway_util.main_file_tool_changes
        self.tool_change_events = []
        # Switchkins mode markers `(WEBUI_KINSTYPE=n)` from the toggle
        # remaps (TCP+TWP phase 2): [(seq_at_marker, kinstype)] in
        # execution order — a marker at seq N applies to segments seq > N.
        self.kins_events = []
        # TWP plane-frame markers `(WEBUI_TWPFRAME=p,t1,t2)` from the
        # forked TWP remap's g53x_core (phase 3): [(seq_at_marker,
        # pre_rot_rad, primary_deg, secondary_deg)] in execution order —
        # the three kins-pin values that pin the TOOL-kins (type 2) frame.
        self.kins_frames = []
        # WCS basis captured at the first real program line — see next_line().
        # None means no line ever ran (empty/failed parse); the caller must
        # then fall back and say so rather than silently using end-of-parse.
        self.basis_at_start = None
        # Work coordinate systems that actually PRODUCED MOTION (g5x indices,
        # 1=G54 … 9=G59.3), in first-use order. This is the authoritative
        # answer to "which fixtures does this program cut in" — the viewer used
        # to guess it with a regex over the first 8 KB of source, which sees
        # only the first WCS word and misses a mid-program switch entirely.
        #
        # Recorded at MOTION, not at the G-code word, so M2's reset to G54
        # (which happens after the last move) never counts as a fixture used.
        self.wcs_used = []
        self._last_motion_g5x = None
        # every fixture the PROGRAM switches to, in order, returns included
        # (F-G5X step 1, v4 §2.4): a system selected after the start loads
        # its STORED row — the publication binding compares exactly those
        # rows with the interpreter's stored values; M2's reset counts too
        self.g5x_selects = []
        # WCS EPOCH events (review P2 — the metre-off TWP preview): the
        # effective basis (g5x + g92 + rotation, per wcs_basis()) sampled at
        # every motion, recorded when it CHANGES: [(seq_at_change, g5x_index,
        # basis)]. One channel covers both fixture switches (G54→G59) and
        # mid-program G10 L2 rewrites of the governing fixture — either way
        # the value the canon's rotate_and_translate applied to subsequent
        # segments changed, and the extraction must subtract per-epoch
        # instead of one program-start basis. Seq convention matches the
        # kins markers: an event at seq N governs segments with seq > N.
        self.wcs_events = []
        self._last_wcs_basis = None
        # The basis can only change through the three canon setters below
        # (the interpreter never writes the offset attributes directly —
        # rs274.interpret.Translated owns them and only its setters assign).
        # They raise this flag; _next_seq re-snapshots ONLY when it is set.
        # Before: a 19-getattr snapshot + two 9-tuple compares on EVERY
        # segment — 60 % of the canon's share of a 1.18 M-line parse.
        self._wcs_dirty = True
        # Subroutine span markers `(WEBUI_SUB=name [CALLER=tok])` /
        # `(WEBUI_SUB_END)` from our shipped subs and the TWP remap
        # wrappers (W2 P6): [(seq_at_marker, name | None, caller_token |
        # None, main | None)] in execution order; name None = span end.
        # Motion inside a span carries the SUB file's line numbers —
        # colliding with the main program's — so the worker marks those
        # points untrusted (with the sub's name for the UI) instead of
        # letting the text-panel highlight land on an unrelated main line.
        # The interpreter fires next_line only for plainly-executed blocks —
        # never for remap trigger lines, o-call lines, blanks, or
        # comment-only lines (W4) — but its own state names the call site:
        # `main` at a start marker is the main-file line it ran
        # (main_line, Codex R107), the call-site line attribution's first
        # word (attribute_sub_callers); the CALLER token (W4) declares the
        # main-file text that invokes the sub, its cross-check.
        self.sub_events = []
        # Seqs of ZERO-LENGTH rapids recorded at suppressed-move endpoints
        # (W3 P1): a first_move rapid's PRIOR position is unknown, but its
        # END is a commanded pose the run will visit — dropping the whole
        # segment (pre-schema-6) erased the program's own first rapid, so
        # the sim entry lerped straight to remap-internal motion (the
        # collapsed two-stage TWP approach). The endpoint ships as a
        # start==end tuple; the segment INTO it is unknown-path (client
        # brk semantics, `rapid_ustart` on the wire).
        self.unknown_start = []
        self.dep_seg = {}
        self.dep_time = {}
        # TLO / tool EVENTS (schema 8 — the sixth run-time state input):
        # [(seq, xo, yo, zo, tool)] in execution order, CANON units, recorded
        # at every G43/G43.1/G49 (tool_offset) and every executed M6
        # (change_tool) on a PROGRAM line. Same seq convention as the other
        # channels — a row at seq N governs segments with seq > N; two rows
        # at one seq (`m6 t3 g43 h3`) resolve last-wins. Rows carry FULL
        # state (a G43 row the current tool, an M6 row the current tlo).
        # `tool` is -1 until the first executed M6 (= inherit the loaded
        # tool). Segments BEFORE the first row run under the machine's START
        # tool state (its inherited modal G43): the worker seeds it with an
        # init-line `G43.1` and ships it as `tlo_start` (VP-I20) — an
        # initcode-driven tool_offset (lineno 0) is that seed, never "the
        # program asserted it" (the ustart lineno rule). Absent = the program
        # never changes tool or offset.
        self.tlo_events = []
        # Seqs at which a PROGRAM line changed the tool offset (G43 / G49 /
        # G43.1 — tool_offset, never an M6): the last emitted seq, so the
        # next tuple starts in the new frame. The parse worker inserts a
        # relabel vertex there for EVERY such event, whatever the value —
        # the payload's structure must not depend on the start offset
        # (the VP-I20 verify compares two parses at different starts).
        self.offset_events = []
        self.cur_tool = -1
        self.xo = self.yo = self.zo = 0.0
        self.ao = self.bo = self.co = 0.0
        self.uo = self.vo = self.wo = 0.0
        self.g5x_index = 1
        self.plane = 1
        self.arcdivision = _ARC_MAX_SEGS

    # Axis-offset attribute suffixes, canonical order (rs274.interpret).
    _WCS_SUFFIXES = ("x", "y", "z", "a", "b", "c", "u", "v", "w")
    # Class default so a canon built without __init__ (test harnesses) still
    # snapshots on its first segment; __init__ sets it too.
    _wcs_dirty = True

    def wcs_basis(self):
        """The WCS state right now: (g5x9, g929, rotation_xy).

        Canon/interpreter length units (INCHES) — the extraction multiplies by
        unit_scale, same as the endpoints these offsets are subtracted from."""
        return (
            tuple(getattr(self, "g5x_offset_" + s, 0.0) for s in self._WCS_SUFFIXES),
            tuple(getattr(self, "g92_offset_" + s, 0.0) for s in self._WCS_SUFFIXES),
            float(getattr(self, "rotation_xy", 0.0) or 0.0),
        )

    # The INIT PHASE of a `%`-delimited file (VP-I20, native, Codex R58
    # VP-I22): the interpreter reports the `%` line as sequence 1 — whatever
    # blank lines precede it — and runs the initcode block right AFTER that
    # next_line: the rotary sync move, the start-offset G43.1 and the
    # fixture code arrive numbered 1. The phase is decided by what was
    # OBSERVED, never by a line number: it opens at the first next_line ≥ 1
    # of such a file and ends for good at the next one — a later line 1 (a
    # subroutine's) is program. Without `%` the initcodes run at line 0.
    # Inside it: no recorded motion (the phantom zero-length rapid at
    # program 0,0,0), no TLO row, no start snapshot. The worker sets
    # `percent_delimited` from the source text (percent_delimiter_line).
    percent_delimited = False
    _pct_line_seen = False
    _in_init = False

    _program_started = False

    def _program_line(self):
        """Is the current callback from the PROGRAM (not the initcodes)? A line
        number ≥ 1 — or, once the program has begun, any: a Python remap's
        `self.execute(...)` without a line number arrives as line 0 (Codex
        R109 VP-I65; the initcodes run before the first program line)."""
        return not self._in_init and ((self.lineno or 0) >= 1 or self._program_started)

    def set_main_file(self, path):
        """The main program, for main_line (the worker)."""
        self.main_file = os.path.realpath(path)
        self._main_nl = None
        self._main_names = {}

    def _is_main(self, name):
        if not name:
            return False
        got = self._main_names.get(name)
        if got is None:
            got = self._main_names[name] = os.path.realpath(name) == self.main_file
        return got

    def _byte_line(self, pos):
        """The 1-based main-file line holding byte pos − 1: a frame's position
        is the byte after the line it called from. None when the file cannot
        be read."""
        if self._main_nl is None:
            if self.main_file is None:
                return None
            try:
                with open(self.main_file, "rb") as f:
                    raw = f.read()
            except OSError:
                return None
            self._main_nl = np.flatnonzero(np.frombuffer(raw, dtype=np.uint8) == 10)
        return int(np.searchsorted(self._main_nl, pos - 1, side="left")) + 1

    def main_line(self):
        """The MAIN file's line the interpreter executes at this callback —
        its current line where the main file runs (an inline or M98 sub's own
        line too), else the line the deepest frame of the main file called
        from: a remap trigger, an o-call or M98 line (measured natively,
        Codex R107); in a remap of the main file whose code keeps its file (a
        Python remap) the trigger's line (R109). None outside a parse or
        without the interpreter's word; 0 where it names no main-file line
        (the initcodes, a Python remap triggered in another file)."""
        if self.main_file is None:
            return None
        t = self.interp()
        if t is None:
            return None
        if int(t.remap_level) == 0 and self._is_main(t.filename):
            return int(t.sequence_number)
        for k in range(int(t.call_level) - 1, -1, -1):
            c = t.sub_context[k]
            if self._is_main(c.filename):
                return self._byte_line(int(c.position))
        if int(t.remap_level) >= 1 and self._is_main(t.filename):
            # A Python remap keeps the file it was triggered in and records no
            # frame of it (filename "", position 0); its sequence number is
            # whatever its execute() passed, or 0 (Codex R109). The remap's
            # controlling block — the trigger — carries its byte offset in
            # that file (measured: `blocks[1].offset`, the outermost one).
            line = self._byte_line(int(t.blocks[1].offset) + 1)
            return line if line is not None else 0
        return 0

    def _in_main_file(self):
        """Does this callback come from the MAIN file's own text (a line of
        it, an inline or M98 sub's too)? None without the interpreter's
        word."""
        if self.main_file is None:
            return None
        t = self.interp()
        if t is None:
            return None
        # a remap's own code — NGC or Python, whose file stays the one it was
        # triggered in — is never the main text's (Codex R109)
        return int(t.remap_level) == 0 and self._is_main(t.filename)

    def remaps_running(self):
        """The remapped codes the interpreter runs now, lower case, outermost
        first ("m200", "m600"); () without its word."""
        t = self.interp()
        if t is None:
            return ()
        out = []
        for i in range(1, int(t.remap_level) + 1):
            r = t.blocks[i].executing_remap
            if r is not None:
                out.append(str(r.name).lower())
        return tuple(out)

    _foreign_first = None

    def _foreign_gate(self):
        """Before a callback records anything: does a foreign M600 / M601 run,
        or may it have run (the text)? Then all is unknown from here."""
        if not self.foreign_codes or self._probe_unknown or not self._program_line():
            return
        if not self.foreign_codes.isdisjoint(self.remaps_running()):
            self._mark_probe_unknown("foreign_remap")
            return
        lines = self.foreign_m600_lines
        if not lines:
            return
        if self.foreign_m600_mode != "ordered" or 0 in lines:
            self._mark_probe_unknown("foreign_remap")
            return
        if self._foreign_first is None:
            self._foreign_first = min(lines)
        m = self.main_line()
        if m is None or m == 0 or m >= self._foreign_first:
            self._mark_probe_unknown("foreign_remap")

    def next_line(self, st):
        self.state = st
        self._ensure_reads()
        if (st.sequence_number or 0) < 0:
            # A motion the interpreter makes itself inside the current block —
            # an M6's quill-up or G30 move (TOOL_CHANGE_QUILL_UP /
            # TOOL_CHANGE_AT_G30, interp_convert.cc STRAIGHT_TRAVERSE(-1, …))
            # arrives as line -1: it belongs to the block that runs it, and a
            # -1 on the wire's uint32 line arrays ended every such parse in an
            # OverflowError (found 2026-10-08 with Codex R91's R92 notes) —
            # also when that block is a Python remap's execute("M6") numbered
            # 0 (Codex R110 VP-I66): no new block, no line of its own.
            self._internal_move = True      # (parity-ef E: no word of the block says where it goes)
            return
        self._internal_move = False
        # A new block: the one that ran before it ran in the modes this
        # state shows — absolute (G90, not 910) re-establishes the stale
        # axes whose program coordinate it ENDED away from where it
        # began (but a G98 cycle's normal axis), G91 none. Slot 0 is the
        # sequence NUMBER — line 910 is no G91, line 810 no G81.
        prev = int(self.lineno or 0)
        # The program begins at this line (Codex R132 VP-I78): X, Y, Z depend
        # on the start BEFORE the walk below judges the call-less lines from
        # the program's first line to here (`#1 = #5420` before any motion).
        n0 = int(st.sequence_number or 0)
        begins = (not self._program_started and n0 >= 1
                  and not (self.percent_delimited and not self._pct_line_seen))
        if begins:
            self._begin_program()
        stale_in_block = self.stale | self.dep
        self._block_moves = 0           # G28 / G30: its legs are this block's callbacks
        gs = tuple(getattr(st, "gcodes", None) or ())
        if self._block_start is not None:
            g = gs[1:]
            if 910 not in g:
                keep = frozenset()
                if 980 in g and not self._CYCLES.isdisjoint(g):
                    keep = frozenset(self._PLANE_NORMAL[c] for c in g if c in self._PLANE_NORMAL)
                p0, p1 = self._program(self._block_start), self._program(self.lo)
                self.stale = self.stale - frozenset(
                    i for i in self.stale - keep - self._frame_unknown if abs(p1[i] - p0[i]) > 1e-9)
            self._block_start = None
        # The writes on the lines run since the previous next_line: the
        # previous line's own under the stale set of its block (a group-0
        # word runs before the block's motion), the lines without a canon
        # call after it under the set its end left.
        # In text order the call-less lines between the two ran too. With
        # o-words a gap proves nothing ran (a branch not taken — Codex R96
        # VP-I54): only the line that had its own next_line is known to
        # have run (inline subs keep this file's numbers); with a call
        # into another file a number may be that file's — callbacks only.
        n = int(st.sequence_number or 0)
        if self.write_lines or self.read_lines:
            # In MAIN-file lines, the interpreter's word (Codex R107): a
            # remap body's or a called file's blocks carry their own
            # numbers — taken for this file's, a body's high line ran the
            # walk ahead (range(prev, it)) and a main line after it,
            # lower, never counted. A line's own writes count under
            # every stale set seen while it ran, its body's blocks too.
            m = self.main_line()
            if m is not None:
                seen = self._walk_stale | stale_in_block
                prev, stale_in_block = self._walk_line, seen
                if m >= 1 and m != prev:
                    self._walk_line, self._walk_stale = m, frozenset()
                else:
                    # the same line still runs — or the interpreter names
                    # none (0): nothing is known to have run since (a
                    # guard: no native path found — an o-call or an NGC
                    # remap from a Python remap's execute() is refused,
                    # "call stack underrun", Codex R109)
                    self._walk_stale = seen
                    m = prev
                n = m
        if (self.write_lines or self.read_lines) and (prev >= 1 or begins) and n != prev:
            if self.write_mode == "ordered" and n > prev:
                lines = range(max(prev, 1), n)
            elif self.write_mode == "inline":
                lines = (prev,)
            else:
                lines = ()
            for line in lines:
                # a read on a line without a callback (`#1 = #5420`), under
                # the axes held while it ran (plan E4)
                if self.read_lines and line in self.read_lines and line not in self._read_done:
                    self._read_done = self._read_done | {line}
                    if (not self._probe_unknown and self._read_hits(
                            self.read_lines[line], stale_in_block if line == prev else (self.stale | self.dep))):
                        self._mark_position_read(line)
                if not self.write_lines:
                    continue
                t = self.write_lines.get(line)
                if t is not None and t != "explicit":
                    axes = stale_in_block if line == prev else (self.stale | self.dep)
                    if axes:
                        self._position_write(line, t, axes)
        self.lineno = st.sequence_number
        if (self.lineno or 0) >= 1:
            if self.percent_delimited and not self._pct_line_seen:
                self._pct_line_seen = True     # the `%` line: the init block follows
                self._in_init = True
            else:
                self._begin_program()          # program from here on, for good
        self._enter()

    def _begin_program(self):
        """The program's first callback — a positive line, or one the
        interpreter places in the program before any (`_phase`): the init
        phase ends for good, and the PROGRAM-START basis is taken.

        The basis: the offsets in effect after the gateway's initcodes (which
        force the machine's ACTIVE WCS) and before the program's first
        command. This is the basis the extraction must subtract, because the
        CLIENT re-adds the live active WCS. End-of-parse is wrong: M2 resets
        the interpreter to G54, so a program run in any other WCS would render
        displaced by the whole fixture delta. First-MOTION is also wrong: a
        program whose preamble selects a different WCS than the active one
        would then be drawn at the wrong fixture. Both verified against the
        real interpreter (scripts/gen_canon_fixtures.py). Every callback
        enters here before it applies anything, so a program opening with a
        Python remap's G92 is measured before it (Codex R110)."""
        self._in_init = False
        if self._program_started:
            return
        self._program_started = True
        if self.basis_at_start is None:
            self.basis_at_start = self.wcs_basis()
            # Re-arm the first-move suppression for the PROGRAM (schema 5):
            # the rotary-sync initcode (gateway_util.rotary_sync_initcode)
            # is a G53 move that consumed the one suppression while seeding
            # self.lo with the machine's live rotary pose. The program's
            # own first move must stay suppressed exactly as before — its
            # prior XYZ position is still unknown. A parse without the
            # sync initcode leaves first_move already True; this is a no-op.
            self.first_move = True
            # X, Y, Z stand where the machine stands (parity-ef plan E): the
            # believed start ships along — the client's Δ — read at the
            # first point (`_start_read`), in the tool basis of HERE.
            # Without the interpreter's words (the module missing — the
            # worker says so, `gcode.interp_state_unavailable`) no block can
            # be told to command an axis: X, Y, Z are unknown from the start
            # (re-established by the stale rule), and the payload says why.
            if self.interp() is not None:
                self.dep = frozenset((0, 1, 2))
            else:
                # never the assumed start as a known path (Codex R132 VP-I80)
                self._to_stale((0, 1, 2))
                self.start_dep_unavailable = "interpreter"
            self._start_tlo = (self.xo, self.yo, self.zo)
            if self.read_from_start:
                # a text out of order that may read the position somewhere:
                # no line says when (plan E4)
                self._mark_position_read(0)

    def _phase(self):
        """Before the program's first positive callback: has it begun? The
        interpreter's word (Codex R110 VP-I65): a remap runs only in the
        program — the worker's initcodes (units, G90, the rotary sync's G53,
        the start offset's G43.1, the fixture) trigger none. The file proves
        nothing: the initcodes run with the program already open (measured,
        sequence 0). A program opening with a Python remap whose execute()
        passes no line number reaches its callbacks with line 0 only (an
        o-call's sub lines are numbered)."""
        if self._program_started or self.main_file is None:
            return
        t = self.interp()
        if t is None:
            return
        if int(t.remap_level) >= 1:
            self._begin_program()

    def _enter(self):
        """Every callback's first step: the program's phase, then a foreign
        remap's boundary."""
        self._ensure_reads()
        self._phase()
        self._foreign_gate()
        self._read_gate()

    def _ensure_reads(self):
        f = self._read_setup
        if f is not None:
            self._read_setup = None
            f()

    @staticmethod
    def _read_hits(axes, held):
        return bool(held) if axes is None else bool(axes & held)

    def _mark_position_read(self, line):
        """A position read from a guess: every axis unknown to the end."""
        if self._probe_unknown:
            return
        self.position_read_lines = self.position_read_lines + (int(line or 0),)
        self._mark_probe_unknown("position_read")

    def _read_gate(self):
        """Before a callback records anything: does the block that runs read
        the position from an axis that depends on the start or is unknown —
        in a remapped body the interpreter runs now, or on its main-file
        line (judged once, at the line's first callback: the parameters of a
        block are read before its motion)?"""
        if self._probe_unknown or not self._program_line():
            return
        if not (self.read_remaps or self.read_lines):
            return
        held = self.stale | self.dep
        if self.read_remaps and held:
            for name in self.remaps_running():
                if name in self.read_remaps and self._read_hits(self.read_remaps[name], held):
                    self._mark_position_read(self.main_line() or 0)
                    return
        if self.read_lines:
            m = self.main_line()
            if m and m in self.read_lines and m not in self._read_done:
                self._read_done = self._read_done | {m}
                if self._read_hits(self.read_lines[m], held):
                    self._mark_position_read(m)

    def set_feed_rate(self, f): self.feedrate = f / 60.0
    def set_spindle_rate(self, _): pass
    def select_plane(self, _): pass
    def comment(self, text):
        self._enter()
        k = parse_kinstype_marker(text)
        if k is not None:
            self.kins_events.append((self.seq, k))
            return
        fr = parse_twpframe_marker(text)
        if fr is not None:
            self.kins_frames.append((self.seq, fr[0], fr[1], fr[2]))
            return
        sub = parse_sub_marker(text)
        if sub is not None:
            # a start carries the main-file line the interpreter ran
            # (attribute_sub_callers, Codex R107 VP-I63)
            self.sub_events.append((self.seq, sub[1], sub[2],
                                    self.main_line() if sub[0] == "start" else None))
            self._toollen_open = False
            if sub[0] != "start":
                self.close_band()          # a call that returns ends its band
            if sub[0] == "start" and sub[1] == "tool_touch_off" and self.toolsetter_unpredictable:
                self._mark_probe_unknown(self.toolsetter_unpredictable)
            return
        pm = parse_pos_marker(text)
        if pm is not None:
            if self._program_line():
                self._pos_marker(pm)
            return
        mark = parse_m600_marker(text)
        if mark is not None and self._program_line():
            if mark[0] == "unpredicted":
                self._mark_probe_unknown(mark[1])
            elif mark[0] == "band_end":
                self.close_band()
            elif self._probe_unknown:
                pass
            elif mark[0] == "table":
                self._toollen_open = True
            elif mark[0] == "band":
                self.close_band()
                self._band_open = (self.seq, self.cur_tool, len(self.sub_events))
            elif mark[0] == "note":
                self.probe_notes = self.probe_notes + (
                    (self.seq, self.cur_tool, mark[1], len(self.sub_events)),)

    def _pos_marker(self, pm):
        """The routine's position reads (plan E4): SAVE takes the state of X,
        Y, Z; RETURN hands it to the next move (the return to the saved X/Y
        at the top of travel — Z stays up, operator 2026-11-05); READ
        requires the axes known — else the measurement is not predicted
        (reason "position")."""
        if pm[0] == "save":
            self._pos_saved = {a: ("stale" if a in self.stale else "dep" if a in self.dep else "known")
                               for a in (0, 1, 2)}
            self._pos_return = 0
        elif pm[0] == "return":
            self._pos_return = 1
        elif pm[0] == "read":
            if not self._probe_unknown and pm[1] & (self.stale | self.dep):
                self._mark_probe_unknown("position")

    def close_band(self):
        """End an open braking range at the last emitted segment."""
        if self._band_open is not None:
            q, tool, k = self._band_open
            self._band_open = None
            self.probe_bands = self.probe_bands + ((q, self.seq, tool, k),)

    def _mark_probe_unknown(self, reason):
        """From here every axis is unknown to the program's end."""
        self.probe_events = self.probe_events + ((self.seq, self.cur_tool, reason, len(self.sub_events)),)
        self._toollen_open = False
        if not self._probe_unknown:
            self._probe_unknown = True
            every = frozenset(range(9))
            self._frame_unknown = every
            self.stale = every
            self.dep = frozenset()          # unknown to the end outranks start-dependent
            self._pos_return = 0
            self._pending_offset_lines = ()
    def message(self, _): pass

    # ── M1 (machine day 2026-12-05): the parse's witnesses and work bounds ──
    # No total time limit: the gateway stops a worker only when no witness
    # came for its stall time. In the READ phase the witness is check_abort —
    # LinuxCNC 2.9.x calls it from the read loop after a returned read(),
    # once a new wall-clock second began (gcodemodule.cc, `wait = 1`): one
    # `TICK` witness per call. Two bounds stop a parse that only grows or
    # never ends, each named with the bound it reached (reaching one proves
    # no endless loop): `seg_cap` STORED segments (checked in _next_seq,
    # before the segment is stored — arc pieces count), and `quiet_ticks`
    # ticks in a row in which the stored path did not grow — only a new
    # stored segment resets it; a feed word, an offset, a dwell or any other
    # callback does not (Codex R584: an endless O-while of F100/F101 calls
    # the canon millions of times and stores nothing). None = unbounded.
    seg_cap: Optional[int] = None
    quiet_ticks: Optional[int] = None
    _ticks = 0
    _tick_seq = 0
    _quiet = 0
    _quiet_t0: Optional[float] = None

    def check_abort(self):
        self._ticks += 1
        if self.seq > self._tick_seq:
            self._quiet, self._quiet_t0 = 0, None
        else:
            self._quiet += 1
            if self._quiet_t0 is None:
                self._quiet_t0 = time.monotonic()
        self._tick_seq = self.seq
        witness(f"TICK\t{self._ticks}\t{self.seq}")
        if self.quiet_ticks is not None and self._quiet >= self.quiet_ticks:
            ran = 0 if self._quiet_t0 is None else round((time.monotonic() - self._quiet_t0) * 1000)
            print(f"__CAP__\tquiet\t{self._quiet}\t{ran}", file=sys.stderr, flush=True)
            return True      # gcodemodule: KeyboardInterrupt "Load aborted"
        return False

    def user_defined_function(self, i, p, q): pass
    def dwell(self, _): pass

    def change_tool(self, idx):
        """An M6. LinuxCNC names the tool by its ROW in the tool table
        (CHANGE_TOOL(slot); StatMixin moves that row to the spindle pocket),
        never by its number: the two coincide only in a table that lists T1,
        T2 … in order. The number is the row's id — a library tool ahead of
        T1 made every T1 a 37 (XYZAC sim, live 2026-10-09), and the program's
        tools had no length or diameter on the client. Index 0 is "unload"
        only for a non-random toolchanger (StatMixin empties the pocket, id
        −1); a random one swaps pocket 0 with itself and the loaded tool
        stays (Codex R118 VP-I72). An empty pocket is tool 0."""
        self._enter()
        StatMixin.change_tool(self, idx)
        tool = max(int(self.tools[0][0]), 0)
        if self.tool_change_moves and self._program_line():
            # the controller moved these where the preview does not see it:
            # unknown, and no longer start-dependent (Codex R132 VP-I79)
            self._to_stale(frozenset(self.tool_change_axes) | self._frame_unknown)
        self.tool_changes += 1
        # (lineno, tool) per executed M6 — timeline event markers. NOTE: only
        # canon-executed changes appear here (an M600 remap whose body is
        # preview-skipped contributes none — same honesty rule as the stats).
        self.tool_change_events.append((self.lineno, tool, len(self.sub_events), self.main_line()))
        if tool > 0:
            self.tools_used.add(tool)
        self.cur_tool = tool
        if self._program_line():
            self.tlo_events.append((self.seq, self.xo, self.yo, self.zo, tool))

    def tool_offset(self, xo, yo, zo, ao, bo, co, uo, vo, wo):
        self._enter()
        # G43 / G49 move nothing: the machine stands, and only the frame the
        # program's coordinates are read in changes — `lo` is re-expressed in
        # it below (LinuxCNC's canon moves its end point the same way). So the
        # NEXT move starts at the new `lo`, a known pose: it is recorded as a
        # real segment (timed, limit-checked, swept along its path), and the
        # parse worker inserts the re-expression as a relabel vertex
        # (insert_flip_relabels, a tool-offset flip). Before 2026-10-07 this
        # set first_move like axis' preview does — the move after a G43
        # became a zero-length unknown-start endpoint: 0 s on the timeline,
        # checked for collisions at its end only (operator, haus.ngc L18
        # `G43 Z15. H13`). A first move still unknown stays so.
        x, y, z, a, b, c, u, v, w = self.lo
        self.lo = (x - xo + self.xo, y - yo + self.yo, z - zo + self.zo,
                   a - ao + self.ao, b - bo + self.bo, c - co + self.co,
                   u - uo + self.uo, v - vo + self.vo, w - wo + self.wo)
        self.xo, self.yo, self.zo = xo, yo, zo
        self.ao, self.bo, self.co = ao, bo, co
        self.uo, self.vo, self.wo = uo, vo, wo
        # G49 when already zero IS recorded: the program asserting zero
        # differs from "inherit live" (see tlo_events in __init__).
        if self._program_line():
            self.tlo_events.append((self.seq, xo, yo, zo, self.cur_tool))
            self.offset_events.append(self.seq)
            if self._toollen_open:
                self._toollen_open = False
                self.toollen_events = self.toollen_events + ((self.seq, self.cur_tool, zo, len(self.sub_events)),)

    # rotate_and_translate keeps straight moves in the same translated frame
    # gcode.arc_to_segments produces for arcs; WCS offsets subtract once at
    # extraction time (not here).
    def _next_seq(self):
        # Called exactly once per emitted segment, by every motion emitter —
        # so it is also where the fixture-in-use is sampled (an int compare)
        # and where the WCS epoch snapshot is taken: the offsets sampled here
        # are EXACTLY the values rotate_and_translate just applied to this
        # segment, so per-epoch subtraction at extraction is per-segment
        # exact by construction. Cost: two 9-tuples per segment; the tuple
        # compare short-circuits on the first differing float.
        idx = getattr(self, "g5x_index", None)
        if idx != self._last_motion_g5x:
            self._last_motion_g5x = idx
            if idx is not None and idx not in self.wcs_used:
                self.wcs_used.append(idx)
        if self._wcs_dirty:
            self._wcs_dirty = False
            basis = self.wcs_basis()
            if basis != self._last_wcs_basis:
                self._last_wcs_basis = basis
                self.wcs_events.append((self.seq, idx, basis))
        if self.seq == 0:
            # The program's first point: the believed start is THIS
            # callback's read (`_start_proof`) — or none. No read, no start a
            # live pose could be bound by: X, Y, Z unbound (the comp queue,
            # no interpreter words, a unit gcodemodule does not convert, a
            # recorder no handler covers).
            self.start_lo, self._start_proof = self._start_proof, None
            if self.start_unbound is None:
                self.start_unbound = ((0, 1, 2) if self.start_lo is None
                                      else tuple(a for a in (0, 1, 2) if a in self.stale))
        if self.seg_cap is not None and self.seq >= self.seg_cap:
            # before this segment is stored: the path never grows past it
            print(f"__CAP__\tsegs\t{self.seg_cap}", file=sys.stderr, flush=True)
            raise ParseCapReached(f"path over {self.seg_cap} segments")
        self.seq += 1
        return self.seq

    # The interpreter's length unit → what gcodemodule divides a coordinate by
    # before it calls the canon (gcodemodule.cc USE_LENGTH_UNITS: `metric = u
    # == CANON_UNITS_MM`; STRAIGHT_TRAVERSE / _FEED / ARC_FEED: `if(metric) x
    # /= 25.4`): CANON_UNITS_INCHES 1, CANON_UNITS_MM 2. CANON_UNITS_CM (3)
    # is passed on unconverted — no inch frame to read it into: no read.
    _CANON_UNIT_DIV = {1: 1.0, 2: 25.4}

    def _start_read(self):
        """The believed start as THIS motion callback sees it (Codex R457:
        the read belongs to the callback that records point 0). Called at a
        motion handler's top while no point is recorded, after the handler's
        begin decision (`_enter` / `_ensure_reads` + `_phase`: a Python
        remap's motion may be the program's first callback) and before
        anything in it reads `lo`.

        At a motion callback every converter of the blocks before it has
        returned and the interpreter has not yet written this move's end
        (LinuxCNC 2.9.4 interp_convert.cc, convert_straight: STRAIGHT_TRAVERSE
        4835 → current_* 4838; convert_arc2: ARC_FEED 605 → 607; convert_home:
        2582 → 2586), so `current_*` is the start this move's unaddressed axes keep
        — in the frame, unit and offsets this callback's segment is stamped
        with. Carried into the canon frame the way the point is (the unit as
        gcodemodule divides it, the canon's own rotate_and_translate), then
        re-based from the tool offset in effect to the one at the program's
        begin (`tool_offset` re-expresses `lo` by the difference): the start
        tool basis the client binds the start in (scrubTrack buildEntryTrack
        `startTlo`).

        None: the program has not begun, no interpreter words, a callback of
        the cutter-compensation queue (interp_convert.cc convert_straight
        4812: `cutter_comp_side && cutter_comp_radius > 0` — the move is
        queued, its callback runs inside a LATER block whose `current_*` is
        already past it; G40 dequeues before it clears the side, 1915–1926),
        a length unit gcodemodule does not convert, an unreadable or
        non-finite value. Never a guess."""
        if not self._program_started:
            return None
        t = self.interp()
        if t is None:
            return None
        try:
            if int(t.cutter_comp_side) and float(t.cutter_comp_radius) > 0.0:
                return None
            d = self._CANON_UNIT_DIV.get(int(t.length_units))
            if d is None:
                return None
            x, y, z = float(t.current_x) / d, float(t.current_y) / d, float(t.current_z) / d
        except Exception:
            return None
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
            return None
        lx, ly, lz = self.rotate_and_translate(x, y, z, 0, 0, 0, 0, 0, 0)[:3]
        sx, sy, sz = self._start_tlo
        return (lx + (self.xo - sx), ly + (self.yo - sy), lz + (self.zo - sz))

    def _position_write(self, line, target, axes):
        """A value written from the position while `axes` are stale: the
        active frame's (or every fixture's) axes stay stale to the end; an
        inactive fixture's wait for the switch to it. After an unpredicted
        probe every axis already is, for its own reason (probe_events)."""
        if self._probe_unknown:
            return
        idx = getattr(self, "g5x_index", None)
        if target in ("all", "active") or target == idx:
            self._frame_unknown = self._frame_unknown | axes
            self.stale = self.stale | axes
            self.dep = self.dep - axes      # written from the start's position: unknown for good
            # named once a move runs in it (a reset at M2 is no cause)
            if line not in self.stale_offset_lines + self._pending_offset_lines:
                self._pending_offset_lines = self._pending_offset_lines + (line,)
        else:
            had = self._reg_unknown.get(target)
            self._reg_unknown = {**self._reg_unknown,
                                 target: ((had[0] | axes) if had else axes, had[1] if had else line)}

    def _register_write(self):
        """The controller reports a write of an active register (a callback:
        G92 / G52, a G10 on the active fixture, a reset at M2). The EVENT is
        the evidence, never the value — a G92 Z40 at a believed Z40 computes
        the old offset again (Codex R97); re-selecting the active fixture
        makes no call at all (measured). Where this file's text speaks for
        the line, an explicit write is no cause, and in text order a listed
        one is the scan's (taken at the next line) — but only a write OF that
        text: a remap body's or a called file's callback is a write the line
        does not show, named by the main line, never excused by it (Codex
        R108 VP-I65: `G10 L2 P1 X0 M200`, the body's G92 from the unknown
        position). Everything else counts: a line the scan missed ("not
        found" is no proof of none), a listed line out of text order, any
        line of another file."""
        if not ((self.stale or self.dep) and self._program_line()):
            return
        n = self._write_line()
        inm = self._in_main_file()
        # With a call into another file a number may be that file's — but
        # not a callback the interpreter places in the main file's own text
        # (`inm` True, its line the main line): an explicit line of it is no
        # cause there either (parity-ef plan E6: X/Y/Z depend on the start
        # from the program's first line, and a `G10 L2 P0 …` before the first
        # absolute move is the TWP corpus's shape).
        if self.write_lines is not None and (
                (self.write_mode in ("ordered", "inline") and inm is not False)
                or (self.write_mode == "foreign" and inm is True)):
            t = self.write_lines.get(n)
            if t == "explicit" or (t is not None and self.write_mode == "ordered"):
                return
        self._position_write(self._backstop_line(), "all", self.stale | self.dep)

    # WCS basis writers (rs274.interpret.Translated): the ONLY paths that
    # change what wcs_basis() returns — flag, then let the parent assign.
    def set_g5x_offset(self, *args, **kw):
        self._enter()
        self._wcs_dirty = True
        before = getattr(self, "g5x_index", None)
        r = super().set_g5x_offset(*args, **kw)
        idx = getattr(self, "g5x_index", None)
        if self._program_line():
            if idx != before:
                if isinstance(idx, int):
                    # setdefault: a canon built without __init__ (the backstop's unit tests) records too
                    self.__dict__.setdefault("g5x_selects", []).append(idx)
                # a switch reads the table (and re-applies G92 next: that call
                # is the switch's, not a write)
                self._switch_g92_line = self.lineno
                if idx in self._reg_unknown:
                    axes, line = self._reg_unknown[idx]
                    self._position_write(line, "all", axes)   # its offsets were the guess
            else:
                self._register_write()
        return r

    def set_g92_offset(self, *args, **kw):
        self._enter()
        self._wcs_dirty = True
        r = super().set_g92_offset(*args, **kw)
        if self._switch_g92_line is not None and self._switch_g92_line == self.lineno:
            self._switch_g92_line = None
        else:
            self._register_write()
        return r

    def _backstop_line(self):
        """The line a callback-caught write is named by: where every number is
        the main file's (ordered or inline text) its line, else 0 — with a
        call into another file a number may be that file's, and a main-file
        write listed under the same number proves no shared origin (Codex R98
        VP-I56): a note must not name the wrong main-file line."""
        if self.write_lines is not None and self.write_mode in ("ordered", "inline"):
            return self._write_line()
        return 0

    def _write_line(self):
        """The main-file line a callback-caught write ran in: the
        interpreter's word (a remap body's line is its own file's, Codex
        R107), else the current number."""
        m = self.main_line()
        return m if m is not None else int(self.lineno or 0)

    def set_xy_rotation(self, *args, **kw):
        self._enter()
        self._wcs_dirty = True
        before = getattr(self, "rotation_xy", 0) or 0
        r = super().set_xy_rotation(*args, **kw)
        # A turned frame mixes the program's X and Y: one of them unknown
        # makes both unknown (Codex R94 VP-I51 D).
        if self.stale & {0, 1} and abs((getattr(self, "rotation_xy", 0) or 0) - before) > 1e-12:
            self._to_stale({0, 1})
        return r

    def _program(self, p):
        """A translated point back in the PROGRAM frame of the offsets in
        effect now — rotate_and_translate inverted (rs274.interpret: + G92,
        rotate by the XY rotation, + G5x). `lo` is the machine-frame point
        (less the tool offset, which tool_offset re-expresses), so this is
        the interpreter's own program position for it."""
        x, y, z, a, b, c, u, v, w = (p[i] - getattr(self, "g5x_offset_" + s, 0.0)
                                     for i, s in enumerate(self._WCS_SUFFIXES))
        if getattr(self, "rotation_xy", 0):
            x, y = (x * self.rotation_cos + y * self.rotation_sin,
                    -x * self.rotation_sin + y * self.rotation_cos)
        q = (x, y, z, a, b, c, u, v, w)
        return tuple(q[i] - getattr(self, "g92_offset_" + s, 0.0) for i, s in enumerate(self._WCS_SUFFIXES))

    _STRAIGHT = frozenset((0, 10))
    _PLANE_AXES = {1: frozenset((0, 1)), 2: frozenset((0, 2)), 3: frozenset((1, 2))}

    def _kins_now(self):
        """The labeling now: the program's last kins marker, else the start's
        (None = not known — never identity by default, Codex R132 VP-I81)."""
        if self.kins_events and not self.kins_markers_ignored:
            return self.kins_events[-1][1]
        return self.start_kins_type

    def _to_stale(self, axes):
        """Axes the preview no longer knows: unknown is never start-dependent
        at the same time (Codex R132 VP-I79)."""
        axes = frozenset(axes)
        if axes:
            self.stale = self.stale | axes
            self.dep = self.dep - axes
            self.ever_stale = True

    def _dep_step(self, motion):
        """Before a motion callback records (parity-ef plan E2/E3): which
        start-dependent axes this move keeps, which it hands to `stale` (a
        move outside the contract) and which it commands absolutely. motion:
        "traverse", "feed" (a probe too), "arc", "other" (a tap). Returns
        (before, after) masks, None when no axis depends on the start."""
        if not self.dep and not self._pos_return:
            return None
        before: frozenset[int] = self.dep
        out: set[int] = set()
        known: set[int] = set()
        t = self.interp()
        try:
            if t is None:
                raise LookupError("no interpreter outside a parse")
            b = t.blocks[0]
            words = {i for i, f in enumerate((b.x_flag, b.y_flag, b.z_flag)) if f}
            g0, g1, dist = int(b.g_modes[0]), int(b.g_modes[1]), int(t.distance_mode)
        except Exception:
            g0 = g1 = dist = None
            words = None
        if words is None or self._kins_now() != 0 or self._internal_move:
            # no interpreter word, a world / TWP labeling, or the
            # interpreter's own move at an M6 (quill-up, G30: line -1)
            out = set(before)
        else:
            if abs(getattr(self, "rotation_xy", 0) or 0) > 1e-12:
                out |= {0, 1} & before        # a turned frame mixes X and Y (Z is about it)
            if motion == "other":
                out |= before
            elif motion == "arc":
                out |= self._PLANE_AXES.get(self.plane, frozenset()) & before   # its centre is relative
            if g0 in (280, 300):
                self._block_moves += 1
                leg = self._block_moves
                if leg > 2 or motion != "traverse":
                    # a callback the two-leg rule does not know: a third, or a
                    # feed (Codex R132 VP-I82) — never the stored position
                    out |= before
                elif leg == 1:
                    known = words if dist == 0 else set()
                else:
                    known = words if words else {0, 1, 2}
            elif g0 == 530:
                known = words                 # G53: absolute, machine frame (G91 G53 is refused)
            elif g1 in self._STRAIGHT and motion in ("traverse", "feed") or motion == "arc":
                known = words if dist == 0 else set()
            else:
                out |= before                 # a probe, a cycle, a spindle-synced move, a spline
        readd, make_stale = set(), set()
        if self._pos_return > 0:
            # The return to the routine's saved X/Y (plan E4): its words
            # take the state the axes had at the save, never "known" by
            # themselves. Unknown to the end stays; unknown at the save is
            # unknown; start-dependent at the save is start-dependent again.
            self._pos_return -= 1
            saved = self._pos_saved or {}
            for a in list(known):
                st_a = saved.get(a, "stale")
                if a in self._frame_unknown or st_a == "stale":
                    known.discard(a)
                    make_stale.add(a)
                elif st_a == "dep":
                    known.discard(a)
                    readd.add(a)
        if out:
            self.stale = self.stale | (out & before)
            self.ever_stale = True
        if make_stale:
            self.stale = self.stale | make_stale
            self.ever_stale = True
        after = ((before - out) - known) | readd
        self.dep = frozenset(after)
        mask = lambda a: sum(1 << i for i in a)
        return mask(before), mask(after)

    def _dep_note(self, dp, seq0, basis):
        """The masks and the time basis of the segments this callback emitted."""
        if dp is None or self.seq == seq0:
            return
        for q in range(seq0 + 1, self.seq + 1):
            self.dep_seg[q] = dp
            self.dep_time[q] = basis

    def _feed_basis(self):
        t = self.interp()
        try:
            if t is None:
                raise LookupError("no interpreter outside a parse")
            mode = int(t.feed_mode)
        except Exception:
            mode = None
        return (2, float(self.feedrate)) if mode == 0 and self.feedrate > 0 else (3, 0.0)

    def _unknown_move(self, end):
        """A motion from a position with a stale axis: its end as a
        zero-length unknown-start endpoint (rapid stream, like the program's
        own first move); the block's start is noted (the next line compares
        the block's end with it)."""
        if self._program_line():
            seq = self._next_seq()
            self.rapid.append((self.lineno, end, end, (self.xo, self.yo, self.zo), seq))
            self.unknown_start.append(seq)
            if self._pending_offset_lines:
                self.stale_offset_lines = self.stale_offset_lines + self._pending_offset_lines
                self._pending_offset_lines = ()
        if self._block_start is None:
            self._block_start = self.lo
        self.lo = end

    # the interpreter calls it with the nine axes; Translated declares *args —
    # named parameters keep the parse's hot path free of an unpack
    def straight_traverse(self, x, y, z, a, b, c, u, v, w):  # pyright: ignore[reportIncompatibleMethodOverride]
        self._enter()
        if self.suppress > 0: return
        try:
            if self.seq == 0:
                self._start_proof = self._start_read()
            dp = self._dep_step("traverse") if self._program_line() else None
            seq0 = self.seq
            self._straight_traverse(x, y, z, a, b, c, u, v, w)
            self._dep_note(dp, seq0, (1, 0.0))
        finally:
            self._start_proof = None      # this callback's read is never a later one's

    def _straight_traverse(self, x, y, z, a, b, c, u, v, w):
        l = self.rotate_and_translate(x, y, z, a, b, c, u, v, w)
        if self.stale:
            self.first_move = False
            self._unknown_move(l)
            return
        if self.first_move:
            # First motion after program start / tool change / G43: the PRIOR
            # position is unknown (machine parked spot, post-M6 pre-position),
            # so the segment can't be plotted — but its END is a commanded,
            # known position the run will visit. Record it as a ZERO-LENGTH
            # rapid (W3 P1) and mark the seq unknown-start: 0 s / 0 dist by
            # construction, the endpoint keeps its line/epoch/kins stamps,
            # and the client renders the connector into it as a gap instead
            # of a false straight line. Only PROGRAM lines (lineno >= 1)
            # record — the rotary-sync initcode's G53 move (lineno 0) stays
            # fully suppressed: its endpoint IS the live parked pose the
            # client-built entry move already starts from. (gremlin keeps
            # suppressing until the first FEED, which silently drops entire
            # leading rapid sequences — the scrub track and collision sweep
            # need those lines: a low rapid traverse before the first cut is
            # exactly the classic crash.)
            self.first_move = False
            if self._program_line():
                seq = self._next_seq()
                self.rapid.append((self.lineno, l, l, (self.xo, self.yo, self.zo), seq))
                self.unknown_start.append(seq)
        else:
            self.rapid.append((self.lineno, self.lo, l, (self.xo, self.yo, self.zo), self._next_seq()))
        self.lo = l

    # the interpreter calls it with the nine axes; Translated declares *args —
    # named parameters keep the parse's hot path free of an unpack
    def straight_feed(self, x, y, z, a, b, c, u, v, w):  # pyright: ignore[reportIncompatibleMethodOverride]
        self._enter()
        if self.suppress > 0: return
        try:
            if self.seq == 0:
                self._start_proof = self._start_read()
            dp = self._dep_step("feed") if self._program_line() else None
            seq0 = self.seq
            basis = self._feed_basis()
            l = self.rotate_and_translate(x, y, z, a, b, c, u, v, w)
            if self.stale:
                self.first_move = False
                self._unknown_move(l)
            elif self.first_move and self._program_line():
                # The program's first move is a feed: its start is the machine's
                # (parity-ef plan E) — the same zero-length unknown-start endpoint
                # as a first rapid, its time basis the feed's (`dep_time`). It
                # used to be a feed segment from the believed start, program zero.
                self.first_move = False
                seq = self._next_seq()
                self.rapid.append((self.lineno, l, l, (self.xo, self.yo, self.zo), seq))
                self.unknown_start.append(seq)
                self.lo = l
            else:
                self.first_move = False
                self.feed.append((self.lineno, self.lo, l, self.feedrate, (self.xo, self.yo, self.zo), self._next_seq()))
                self.lo = l
            self._dep_note(dp, seq0, basis)
        finally:
            self._start_proof = None

    straight_probe = straight_feed

    def rigid_tap(self, x, y, z):
        self._enter()
        if self.suppress > 0: return
        try:
            if self.seq == 0:
                self._start_proof = self._start_read()
            self.first_move = False
            if self._program_line():
                self._dep_step("other")
            if self.stale:
                self._unknown_move(self.lo)   # a tap ends where it began
                return
            l = self.rotate_and_translate(x, y, z, 0, 0, 0, 0, 0, 0)[:3]
            l += (self.lo[3], self.lo[4], self.lo[5],
                  self.lo[6], self.lo[7], self.lo[8])
            self.feed.append((self.lineno, self.lo, l, self.feedrate, (self.xo, self.yo, self.zo), self._next_seq()))
            self.feed.append((self.lineno, l, self.lo, self.feedrate, (self.xo, self.yo, self.zo), self._next_seq()))
        finally:
            self._start_proof = None

    def straight_arcsegments(self, segs):
        self._enter()
        dp = self._dep_step("arc") if self._program_line() and segs else None
        seq0 = self.seq
        basis = self._feed_basis()
        self._straight_arcsegments(segs)
        self._dep_note(dp, seq0, basis)

    def _straight_arcsegments(self, segs):
        self.first_move = False
        if self.stale and segs:
            # The whole arc was computed from the old position (its centre is
            # relative to it): only its end, and only as an unknown start.
            self._unknown_move(segs[-1])
            return
        lo = self.lo
        for l in segs:
            self.feed.append((self.lineno, lo, l, self.feedrate, (self.xo, self.yo, self.zo), self._next_seq()))
            dx, dy, dz = l[0] - lo[0], l[1] - lo[1], l[2] - lo[2]
            self.arc_dist += (dx * dx + dy * dy + dz * dz) ** 0.5
            self.arc_moves += 1
            lo = l
        self.lo = lo

    def arc_feed(self, x1, y1, cx, cy, rot, z1, a, b, c, u, v, w):
        # The arc's own callback (gcodemodule ARC_FEED): its segments are
        # recorded below, through straight_arcsegments — the read belongs
        # here, after the begin decision and before the segment count reads
        # `lo` (straight_arcsegments' _enter repeats both steps: idempotent).
        self._ensure_reads()
        self._phase()
        try:
            if self.seq == 0:
                self._start_proof = self._start_read()
            # Pick a per-arc segment count that keeps chord error below _ARC_EPS.
            # Active plane decides which two coordinates form the arc circle:
            # plane 1 = XY, 2 = XZ, 3 = YZ. cx/cy are in those active-plane axes.
            if self.plane == 1:
                r_dx, r_dy = self.lo[0] - cx, self.lo[1] - cy
            elif self.plane == 2:
                r_dx, r_dy = self.lo[0] - cx, self.lo[2] - cy
            else:
                r_dx, r_dy = self.lo[1] - cx, self.lo[2] - cy
            radius = math.hypot(r_dx, r_dy)
            if radius > _ARC_EPS:
                ratio = max(-1.0, 1.0 - _ARC_EPS / radius)
                seg_angle = 2.0 * math.acos(ratio)
                if seg_angle > 0.0:
                    n = int(math.ceil(2.0 * math.pi / seg_angle))
                    self.arcdivision = max(_ARC_MIN_SEGS, min(_ARC_MAX_SEGS, n))
                else:
                    self.arcdivision = _ARC_MAX_SEGS
            else:
                self.arcdivision = _ARC_MIN_SEGS
            super().arc_feed(x1, y1, cx, cy, rot, z1, a, b, c, u, v, w)
        finally:
            self._start_proof = None


def apply_var_patches(path: str, patches: Dict[str, str]) -> None:
    """Overwrite numeric-parameter lines in a LinuxCNC var file in place.

    LinuxCNC writes the var file only at a synch (a switch to MDI/AUTO,
    task_plan_synch) or at shutdown, so runtime edits (e.g. G10 L2 R
    rotation) may not have reached disk yet. Gateway hands us the fresh
    values; we rewrite the temp copy the parser will read.
    """
    if not patches:
        return
    lines: List[str] = []
    seen: set = set()
    try:
        with open(path, "r") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2 and parts[0] in patches:
                    lines.append(f"{parts[0]}\t{patches[parts[0]]}\n")
                    seen.add(parts[0])
                else:
                    lines.append(line)
        # A parameter the file lacks goes IN ORDER: LinuxCNC reads the file
        # ascending only ("Parameter file out of order" — a toolsetter key
        # appended after the 52xx fixture rows refused the whole parse).
        add = sorted((int(p), p) for p in patches if p not in seen)
        if add:
            def _num(line):
                parts = line.split()
                try:
                    return int(parts[0]) if len(parts) >= 2 else None
                except ValueError:
                    return None
            out: List[str] = []
            ai = 0
            for line in lines:
                n = _num(line)
                while ai < len(add) and n is not None and add[ai][0] < n:
                    out.append(f"{add[ai][1]}\t{patches[add[ai][1]]}\n")
                    ai += 1
                out.append(line if line.endswith("\n") else line + "\n")
            for _, p in add[ai:]:
                out.append(f"{p}\t{patches[p]}\n")
            lines = out
        with open(path, "w") as f:
            f.writelines(lines)
    except Exception as e:
        print(f"[GCODE] var file patch failed: {e}")
