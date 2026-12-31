#!/usr/bin/env python3
"""Pure, dependency-light helpers shared by the gateway.

This module deliberately imports NOTHING from ``linuxcnc`` (or any other
machine-coupled binding) so it can be imported and unit-tested on a plain
developer machine — ``gateway.py`` itself does ``import linuxcnc`` at module
top and is therefore unimportable under pytest without the binding.

Keep this file pure: stdlib only, no side effects at import time.
"""

import functools
import hashlib
import json
import math
import os
import re
import tempfile
import threading
import hmac
from dataclasses import dataclass
from urllib.parse import urlsplit
from typing import Mapping, Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Tuple

from serials import serial_reached

#: M1 (machine day 2026-12-05, Codex R585 MT-I93): a progress witness the
#: preview worker installs (gcode_parse_worker.progress) so its long
#: limit checks — the world / TRSRN inverse-kinematics samples — prove they
#: compute. None everywhere else: _progress does nothing.
PROGRESS_HOOK: Optional[Callable[[int], None]] = None


def _progress(k: int = 1) -> None:
    hook = PROGRESS_HOOK
    if hook is not None:
        hook(k)



# File-upload allow-list. Lives here (not gateway.py) so validate_extension is
# self-contained and testable.
ALLOWED_EXTENSIONS = {".ngc", ".nc", ".gcode", ".tap", ".txt"}

# Preview wire-format generation. Single source for the parse worker (stamps
# every payload as `preview_schema` + a `__SCHEMA__\t<n>` stderr line), the
# gateway poller (auto-reparses a published payload whose stamp disagrees with
# the schema this process was started with), and — mirrored as
# EXPECTED_PREVIEW_SCHEMA in ws/bulkData.ts — the client, which banners a
# payload with an absent or different stamp and offers Reparse. The stamp
# exists because the gateway cache keys on file+mtime only: a gateway process
# that outlives a code upgrade keeps serving pre-upgrade payloads to
# hot-reloaded clients with nothing saying so. Absence ≡ legacy payload,
# bannered — never silently accepted. Bump on EVERY preview wire-shape change
# (adding/removing/renaming fields or changing field semantics), and bump the
# client constant in the same commit.
#
# Log: 1 = stamp introduced (W2 P1); 2 = feed_abc/rapid_abc ship on
# pose-dependence (should_ship_abc), not only on a peeled-stream sweep (W2
# P3 — a pre-2 payload of a TWP program lacks the abc channel entirely);
# 3 = parse_tlos snapshot rides the wire and the gateway auto-reparses on
# tool-table drift (W2 P4 — pre-3 payloads keep per-line limit flags baked
# with a re-measured-away tool length); 4 = per-point line trust
# (feed_lineok/rapid_lineok) + subroutine spans (feed_sub/rapid_sub +
# sub_names), and lines_untrusted means "NO point trusts" instead of "any
# point is doubtful" (W2 P6 — pre-4 payloads disable the whole run
# highlight the moment one subroutine call appears); 5 = uncommanded
# rotaries rebased to the LIVE machine pose (the offline interp assumed
# program-zero of the active fixture — a pre-5 TWP payload can pose a
# parked rotary a whole fixture-offset wrong; the bump forces warm caches
# to reparse the wrong pose away); 6 = suppressed first-move endpoints ship
# as zero-length unknown-start rapids (`rapid_ustart`, W3 P1) plus the
# `unmarked_subs` advisory (W3 P5) — pre-6 the program's own first rapid
# vanished entirely, so the sim entry lerped straight to remap-internal
# motion (the collapsed two-stage TWP approach) and preamble kins flips
# fell before the first recorded segment (the 962 mm phantom); 7 =
# call-site line attribution (`feed_cline`/`rapid_cline` u16, W4): points
# inside a marked sub span whose UNIQUE main-file call/trigger line is
# text-verified carry that line, so the highlight tracks the o-call or
# remap trigger instead of going dark — pre-7 payloads show chip-only;
# 8 = per-segment TLO/tool events (`tlo_events` [seq, xo, yo, zo, tool],
# machine units, present only when the program changes tool or offset)
# and a diameter column on `parse_tlos` — the sixth run-time state input:
# pre-8 the client applied ONE live tool offset to the whole track, so a
# program applying its own G43 before motion posed every joint a tool
# length high on a fresh boot (the corpus gate's 22.000 catch); 9 = the
# validator's per-vertex outside-limits verdict on the wire
# (`feed_outside`/`rapid_outside`, one byte per shipped vertex: the
# segment ENDING there put a joint beyond the live joint window) and the
# `__LIMITS__` stderr line naming the window it was judged against —
# the client draws the overlay from the flags and derives nothing;
# 10 = the START tool state (VP-I20): `tlo_start` / `start_known` /
# `start_reason` — the offset the parse was seeded with, so the client
# resolves every move before the first `tlo_events` row to it and
# normalises to a verified tool basis — and `violations_reason`
# ("start_unknown": no verdict, never a clean one); a `%` file's initcode
# block is init, not program (no phantom point at program 0,0,0 from the
# rotary sync, no seed row);
# 11 = what a schema-10 reader would show without: the positions a tool
# change leaves unknown (`stale_offset_lines` / `stale_offset_untracked`,
# Codex R92–R110), M600 in the preview (`probe_unpredicted`,
# `toollen_table`), the probe's braking range (`probe_bands` /
# `probe_notes`, plan parity-ef F) and the program's start-dependent
# beginning (`feed_dep` / `rapid_dep` with `*_dep_basis` / `*_dep_f`,
# `start_believed`, `start_unbound`, `start_writes_untracked`,
# `position_read_lines`, `start_dep_unavailable`; plan parity-ef E) — each
# shipped as an optional key while the suite ran, the bump at the suite
# stop of 2026-10-11 re-parses every cached schema-10 payload.
PREVIEW_SCHEMA = 11


def sanitize_filename(name: str) -> str:
    name = os.path.basename(name)
    name = name.replace("\x00", "")
    name = name.lstrip(".")
    if not name:
        name = "uploaded.ngc"
    return name


def validate_extension(filename: str) -> bool:
    _, ext = os.path.splitext(filename)
    return ext.lower() in ALLOWED_EXTENSIONS


def validate_path_within(path: str, root: str) -> bool:
    # realpath resolves symlinks on BOTH the candidate and the root (issue #20).
    # Resolving the root too keeps an intentionally symlinked NC-files root
    # working (a common setup), while a symlink *inside* the root that points
    # outside now resolves out and is correctly rejected. realpath also collapses
    # `..`, and on a not-yet-existing upload target it resolves the existing
    # parent and appends the literal tail — exactly what containment needs.
    real_path = os.path.realpath(path)
    real_root = os.path.realpath(root)
    return real_path == real_root or real_path.startswith(real_root + os.sep)


def token_ok(presented: Optional[str], configured: str) -> bool:
    """Constant-time pre-shared-token check.

    When no token is configured (empty string) auth is disabled and every
    caller is allowed — this keeps loopback/dev setups frictionless. When a
    token IS configured, the caller must present a matching one.
    """
    if not configured:
        return True  # auth disabled
    if not presented:
        return False
    return hmac.compare_digest(str(presented), str(configured))


def _origin_host_matches(origin: str, host: Optional[str]) -> bool:
    """True if the Origin header's host[:port] equals the request Host header."""
    if not host:
        return False
    netloc = urlsplit(origin).netloc
    return bool(netloc) and netloc.lower() == host.lower()


def origin_allowed(
    origin: Optional[str],
    host: Optional[str],
    allowlist: Optional[Iterable[str]] = None,
    extra_allowed: Optional[Iterable[str]] = None,
) -> bool:
    """Decide whether a WebSocket/CORS Origin is acceptable.

    Policy (Origin defends against *browser* drive-by; the token is the real
    gate for everything else):

    - No Origin header  → allow. Browsers ALWAYS send Origin on WS handshakes,
      so a missing one means a non-browser client, which the token gates.
    - Same host as the request (Origin host[:port] == Host header) → allow.
      This is the gateway's own served page on whatever LAN IP was browsed to,
      and needs no configuration.
    - Origin listed in the explicit allowlist or dev extras → allow.
    - Otherwise → reject.

    The explicit allowlist ADDS to the same-host default rather than replacing
    it, so configuring it can never lock out the gateway's own page.
    """
    if not origin:
        return True
    if _origin_host_matches(origin, host):
        return True
    if allowlist and origin in set(allowlist):
        return True
    if extra_allowed and origin in set(extra_allowed):
        return True
    return False


def finite_float(x, default=0.0, lo=None, hi=None) -> float:
    """float() that rejects NaN/Infinity and (optionally) out-of-range values.

    Used for machine-motion values (velocity, distance, override scale, tool
    offsets) where a non-finite number is dangerous — and silently dangerous,
    since ``float("inf")`` does NOT raise and would otherwise flow straight into
    the tool table or a motion command. Raises ValueError/TypeError on bad input
    so the dispatch-boundary handler can turn it into a structured error reply.
    """
    if x is None:
        x = default
    v = float(x)
    if not math.isfinite(v):
        raise ValueError(f"non-finite numeric value: {x!r}")
    if lo is not None and v < lo:
        raise ValueError(f"value {v} below minimum {lo}")
    if hi is not None and v > hi:
        raise ValueError(f"value {v} above maximum {hi}")
    return v


def finite_int(x, default=None, lo=None, hi=None) -> int:
    """int() that rejects NaN/Infinity, missing values, and out-of-range values.

    A bare ``int()`` on a websocket field is unsafe in two ways the dispatch
    boundary does not cover: JSON can deliver ``inf`` (``json.loads("1e999")``)
    and ``int(inf)`` raises OverflowError (NOT caught by the boundary, so it
    tears the socket down); and ``int(None)`` on a missing field silently
    becomes a default elsewhere. This coerces safely and raises ValueError on
    anything non-finite, missing, non-numeric, or outside ``[lo, hi]``.

    Unlike :func:`finite_float`, a ``None`` value with no explicit ``default``
    is an error (missing required field) rather than ``0`` — so callers cannot
    accidentally turn an absent axis/joint into index 0. Floats are truncated
    toward zero (``int(1.9) == 1``), matching prior bare-``int()`` behaviour.
    """
    if x is None:
        if default is None:
            raise ValueError("missing required integer value")
        x = default
    f = float(x)
    if not math.isfinite(f):
        raise ValueError(f"non-finite integer value: {x!r}")
    v = int(f)
    if lo is not None and v < lo:
        raise ValueError(f"integer {v} below minimum {lo}")
    if hi is not None and v > hi:
        raise ValueError(f"integer {v} above maximum {hi}")
    return v


def trip_latch_input(reader_state, now: float, stale_sec: float) -> Tuple[Any, Dict[str, Any]]:
    """The trip latch's evaluation input and where it came from, from ONE
    read of the reader's state (package 3b latch-sticky contract, Codex
    R375 VM375-01 / R376 / R377).

    `reader_state` is HalBridge.reader_state(): (snapshot, arrival) or None.
    The INPUT is exactly what reader_get("trip_latched") gives — the newest
    snapshot's field, no age check (a stale TRUE still trips, as before); a
    missing snapshot or field is None. The PROVENANCE never changes the
    input: the reader's `seq`, the bracketed latch read `latch_read`
    ([before, after], monotonic), the gateway's `arrival` stamp, and `stale`
    (the arrival older than `stale_sec` at `now`). Absent → None. Pure."""
    if reader_state is None:
        return None, {"latched": None, "reader_seq": None, "read": None, "arrival": None, "stale": None}
    snap, arrival = reader_state
    latched = snap.get("trip_latched") if isinstance(snap, dict) else None
    get = snap.get if isinstance(snap, dict) else (lambda _k: None)
    return latched, {"latched": latched, "reader_seq": get("seq"), "read": get("latch_read"),
                     "arrival": arrival, "stale": (now - arrival) > stale_sec}


def latch_read_began(basis: Dict[str, Any]) -> Optional[float]:
    """When the latch's reading of trip_latch_input's provenance began — a
    bracket is two finite times in their order, over by its arrival; None for
    anything else, never a raise: the heartbeat's loop asks (Codex R900 / R901
    MT-I428). Without a bracket: the arrival. Pure."""
    read, arrival = basis["read"], basis["arrival"]
    if read is None:
        return arrival
    if (not isinstance(read, (list, tuple)) or len(read) != 2 or arrival is None
            or not all(isinstance(t, (int, float)) and not isinstance(t, bool) for t in read)):
        return None
    try:
        begun, ended = float(read[0]), float(read[1])
    except OverflowError:                 # a whole number no float holds
        return None
    return begun if math.isfinite(begun) and begun <= ended <= arrival else None


#: LinuxCNC reads an NML file in pieces of 254 bytes (LINELEN); no line of a
#: plain one comes near
NML_LINE_MAX = 240
_PLAIN = frozenset(b"\t\n") | frozenset(range(0x20, 0x7f))


def no_command_queue(nml: bytes) -> Optional[str]:
    """Why this NML file does not prove LinuxCNC's command buffer a queue, None:
    it does. LinuxCNC takes the first line that BEGINS with the letter B and
    whose second word is the buffer's name, reads it in pieces, joins what a
    backslash continues, and looks for the option as a word of its own behind
    the eighth (cms_cfg.cc, cms.cc). Its reader is not rebuilt here: only a
    file every reader takes alike is proof — short lines, none continued, and
    ONE that names the buffer, as LinuxCNC ships it (Codex R900 / R901 MT-I423). Pure."""
    lines = nml.split(b"\n")
    if any(c not in _PLAIN for c in nml):         # words are parted by blanks and tabs alone (Codex R902)
        return "its NML file holds other characters than plain text"
    if any(len(line) > NML_LINE_MAX or line.rstrip().endswith(b"\\") for line in lines):
        return "its NML file has long or continued lines"
    named = [line for line in lines if [w.lower() for w in line.split()[1:2]] == [b"emccommand"]]
    if len(named) != 1:
        return f"its NML file names {len(named)} command buffers"
    words = named[0].split()
    if not named[0].startswith(b"B") or words[:3] != [b"B", b"emcCommand", b"SHMEM"]:
        return "its command buffer's line is not the usual one"
    return None if b"QUEUE" in [w.upper() for w in words[8:32]] else "its command buffer is no queue"


class HeartbeatLife:
    """Whether the HAL heartbeat beats: one state, asked by every tick of the
    gateway's heartbeat loop (operator 2026-12-16; Codex R708).

    It beats while the newest sign of life of ANY screen is at most `limit`
    seconds old, and ends at the second overdue tick in a row: after a stall
    of the loop the signs lie unread in the sockets, and the receivers run
    between the two ticks.

    Once ended it is HELD until the HAL latch is secured for this end. The
    latch hears only the oneshot, which every edge of the pin restarts: a
    screen back within its width would keep it up — motion stopped, no latch,
    no banner. `settle` is longer than that width (0.5 s) and any frame on its
    way: released is it by a reading of the latch begun `settle` after the end
    that says "tripped". No such reading (the reader is gone, the pin not
    read): held. A configuration whose latch was never read at all (None) has
    nothing to secure."""

    def __init__(self, limit: float, settle: float = 1.0) -> None:
        self.limit, self.settle = limit, settle
        self.last_sign: Optional[float] = None
        self.beating = False
        self.ended_at: Optional[float] = None
        self._overdue = 0
        self._has_latch = False

    def sign(self, now: float) -> None:
        self.last_sign = now

    def fresh(self, sign: Optional[float], now: float) -> bool:
        """Exactly `limit` still is."""
        return sign is not None and now - sign <= self.limit

    @property
    def held(self) -> bool:
        return self.ended_at is not None

    def tick(self, now: float, latched: Optional[bool], read_at: Optional[float]) -> bool:
        """Beats it at this tick? `latched`, `read_at`: the latch's newest
        reading and when it began (None: there is none)."""
        due = self.fresh(self.last_sign, now)
        self._has_latch = self._has_latch or latched is not None
        if self.beating:
            self._overdue = 0 if due else self._overdue + 1
            if self._overdue >= 2:
                self.beating, self.ended_at = False, now
            return self.beating
        if (self.ended_at is not None and (latched or not self._has_latch)
                and read_at is not None and read_at > self.ended_at + self.settle):
            self.ended_at = None
        self.beating, self._overdue = due and not self.held, 0
        return self.beating


def evaluate_trip_latch(fault_latched, last_latched, baseline_seen) -> dict:
    """Pure state machine deriving the operator trip banner from the HAL latch.

    Issue #34: the heartbeat trip latch now lives in HAL (``estop_latch`` in the
    servo thread) so it latches in the same ~1 ms cycle as the trip, instead of
    a 100 ms Python poller that loses the race against a ~1 ms oneshot re-arm and
    can silently auto-recover from ESTOP. The gateway therefore reads the latch
    *level* (``webui-hb-latch.fault-out``, TRUE while latched) rather than a
    poller-incremented counter.

    Because the level is sticky and read by a poller that can itself be frozen,
    we edge-detect it, with one wrinkle: the latch boots faulted (LinuxCNC starts
    in ESTOP), so a first-seen TRUE is ambiguous (fresh boot vs. a trip that
    occurred while the gateway was absent). We surface that honestly as a
    ``faulted_on_connect`` audit signal but do NOT raise the operator banner for
    it — the real ESTOP state is already visible via STAT. Only a clean
    FALSE→TRUE transition *after* a known-good baseline is a bannered trip.

    Args:
        fault_latched: current latch level — ``True``/``False``, or ``None`` when
            the reader has pushed no snapshot yet (no data → no decision).
        last_latched: previously observed level (``None`` if none yet).
        baseline_seen: have we ever observed the latch *clear* (level ``False``)?

    Returns a dict the caller applies verbatim:
        ``tripped``            — a fresh trip just occurred → set the banner.
        ``faulted_on_connect`` — first-sight TRUE (boot/absent ambiguity) → emit
                                 an audit trace, no banner.
        ``last_latched`` / ``baseline_seen`` — carry forward to the next call.
    """
    out = {
        "tripped": False,
        "faulted_on_connect": False,
        "last_latched": last_latched,
        "baseline_seen": baseline_seen,
    }
    if fault_latched is None:
        return out  # reader has no snapshot yet — make no decision
    if not fault_latched:
        # Latch clear — establish/refresh the known-good baseline.
        out["last_latched"] = False
        out["baseline_seen"] = True
        return out
    # fault_latched is True from here.
    out["last_latched"] = True
    if not baseline_seen and not last_latched:
        # First time we see the latch, and we never saw it clear: ambiguous
        # boot-faulted vs. tripped-while-absent. Audit it; do not banner.
        out["faulted_on_connect"] = True
    elif baseline_seen and not last_latched:
        # Clean FALSE→TRUE after a known-good baseline = a genuine trip.
        out["tripped"] = True
    # else: already latched (no change) — no banner.
    return out


# How long a requested program_open may take to show up in STAT.file.
# program_open is fire-and-forget; task opens the file within a cycle or two,
# or refuses it — a refused load must not leave a window a later flip matches.
# It starts when the load's handler is through its wait for the open's answer.
LOAD_WINDOW_S = 5.0
# How long that answer may stay out at most (the handler itself waits 5 s): a
# handler that never says how its load ended leaves it to the observation.
LOAD_ANSWER_CAP_S = 30.0


def canonical_path(path):
    """A path as the filesystem resolves it (~, relative parts, symlinks)."""
    return os.path.realpath(os.path.expanduser(path)) if path else None


class ProgramView(NamedTuple):
    """The loaded program at ONE moment (LoadedProgram.view). Whoever needs
    two of these values takes them from one view: file and identity read one
    after the other can belong to two loads (Codex R702 MT-I155)."""
    loaded: Optional[str] = None
    gen: Optional[int] = None        # the program generation this load began under
    own: bool = False                # this process wrote the load
    unconfirmed: Optional[str] = None
    change_pending: bool = False     # a load not yet observed, or a change unresolved
    seen: bool = False

    def program_id(self, epoch) -> Optional[str]:
        """The loaded program's identity `<epoch>.<gen>` — None while no
        program is proven: nothing loaded, a change pending or unresolved,
        an unconfirmed open file."""
        if self.loaded is None or self.gen is None or self.change_pending or self.unconfirmed is not None:
            return None
        return f"{epoch}.{self.gen}"


#: STAT.file could not be read right before a load's open: an open file's name
#: says nothing about that load, only the open's own answer does
FILE_UNREAD = object()


@dataclass
class _LoadAttempt:
    """One load from its open's begin to its outcome."""
    path: str                 # canonical
    raw: str                  # as given to the open: STAT.file names it so
    began: float              # monotonic: a status read begun before shows nothing of it
    before: Any               # the canonical open file right before the open, or FILE_UNREAD
    gen: Optional[int]
    deadline: float           # of the wait for the answer, then of the observation
    #: "awaited" — its handler still waits for LinuxCNC's answer; "done" — the
    #: open's own success; "none" — no answer came, the observation decides
    answer: str = "awaited"


def _one_change_at_a_time(method):
    """LoadedProgram's changes come from three threads: a load begins in its
    write's, the status tick runs in the poller's, a change ends on the event
    loop (R701 MT-I150). The lock is held for the state alone, never over a
    path lookup or a file (the loop waits for it, R702 MT-I155), and what
    came out is published as one `view`."""
    @functools.wraps(method)
    def run(self, *args, **kw):
        with self._lock:
            try:
                return method(self, *args, **kw)
            finally:
                self.view = ProgramView(self._loaded, self._gen, self._own, self._unconfirmed,
                                        self._attempt is not None or self._unresolved is not None, self._seen)
    return run


class LoadedProgram:
    """The program the operator loaded — not the interpreter's open file.

    ``STAT.file`` follows the interpreter's CURRENTLY open file: it flips to
    subroutine paths while a program's remap or an MDI call executes (M6
    remap → tool_touch_off.ngc, o-word probes) — mirroring it raw re-parsed
    the subroutine as the program mid-run ("Stats button vanishes while
    running"). And after an MDI call that ends in an ERROR with no program
    loaded it STAYS on the subroutine: adopting the raw file at idle made
    remap_subs/m600.ngc the loaded program, previewed (live 2026-09-27,
    Codex R15 B2). So a new file is adopted only from a LOAD CONTEXT — the
    gateway's own load_file (``request_load`` arms a window, program_open
    being fire-and-forget) — never from a flip, busy or idle. The
    interpreter LOSING its file at idle (unload, reset) is adopted: showing a
    program task no longer has open would be the lie; an explicit unload
    (``request_unload``) clears it at once.

    First sight (a gateway restarted under a running LinuxCNC) has no load
    context either (Codex R16 XZ-08): the proof is the gateway's own LOAD
    RECORD for this LinuxCNC instance (``restore``, read by the status
    runtime — see read_load_record). Without one the open file is
    UNCONFIRMED — named in the status, never loaded or previewed — and
    follows the interpreter's open file at idle until a load, an unload or
    an empty interpreter resolves it. No directory hint: PROGRAM_PREFIX and
    the subroutine path say where a file was found, not what it is.

    A load or unload is settled only by what the interpreter shows (Codex
    R18 XZ-08): a load stays pending through its window whatever ended the
    handler — a cancel lands after program_open went out — and a window
    that runs out, or an unload cut short, leaves the change UNRESOLVED: no
    program loaded, the open file named unconfirmed, no settled record until
    a load, an unload or an empty interpreter resolves it. Never the old
    program again: task sets its file only on a successful open, so after a
    refused one STAT.file still names the old program, which the
    interpreter may have closed (lazy close — emctaskmain.cc, Interp::open).
    For the same reason a load is settled only by the open's OWN success
    (Codex R19): its RCS status (``confirm_open``), or STAT.file changing TO
    the path — never a name that was there before the request (a refused
    reload of the loaded or the unconfirmed file left it standing).

    While its handler waits, a load settles on that ANSWER alone (Codex R702
    MT-I153): the same file can be opened for another reason in between (an
    MDI call of it), and a name seen then was taken over although the open
    itself was refused. Only a load whose answer never came (cancelled, timed
    out, its LinuxCNC connection replaced) is left to the observation.

    ``update`` returns trace events [(tag, fields)] — each ignored raw value
    once, not per tick — so the caller keeps every skipped decision auditable.
    """

    def __init__(self):
        self._lock = threading.Lock()
        #: what is loaded, as ONE value — replaced whole, readable without the lock
        self.view = ProgramView()
        self._loaded: Optional[str] = None
        self._loaded_canon: Optional[str] = None
        # The program IDENTITY (P2b-F1-1, Codex R449 MT449-02): the program
        # generation THIS load began under — a reload of the same path and
        # A→B→A are new loads — and whether this process wrote it (a
        # restored record is no own load: its first parse is a restart).
        self._gen: Optional[int] = None
        self._own = False
        # the program generation now (the gateway's Generation; a restore
        # takes it at the first sight)
        self.gen_now: Callable[[], int] = lambda: 0
        self._unconfirmed: Optional[str] = None   # first sight without proof: the open file, named
        self._seen = False
        self._record: Optional[Tuple[Optional[str], Optional[str]]] = None   # this instance's record: (path, canonical)
        self._unsettled = False   # the record says a load/unload was under way (R17 XZ-08)
        self._void = False        # a change began: what the record said counts no more
        self._attempt: Optional[_LoadAttempt] = None
        self._unresolved: Optional[str] = None    # why a change ended without its outcome (R18 XZ-08)
        self._ignored: Optional[str] = None       # the raw value last reported as ignored

    # one value each; two that belong together: `view`
    loaded = property(lambda self: self.view.loaded)
    loaded_gen = property(lambda self: self.view.gen)
    loaded_own = property(lambda self: self.view.own)
    unconfirmed = property(lambda self: self.view.unconfirmed)
    change_pending = property(lambda self: self.view.change_pending)
    seen = property(lambda self: self.view.seen)
    record_void = property(lambda self: self._void)

    def program_id(self, epoch) -> Optional[str]:
        return self.view.program_id(epoch)

    def restore(self, loaded):
        """The gateway's own load record for THIS LinuxCNC instance: the
        program it last loaded, or None (it unloaded). Before the first sight."""
        self.restore_resolved(loaded, canonical_path(loaded))

    @_one_change_at_a_time
    def restore_resolved(self, loaded, canon):
        """`restore` with the path resolved already. The record is read
        beside the status: one that comes after a change began — or after the
        first sight — proves nothing (Codex R811 MT811-01)."""
        if not self._void and not self._seen:
            self._record = (loaded, canon)

    @_one_change_at_a_time
    def restore_unsettled(self):
        """The gateway's record for THIS instance says a load or unload was
        under way when it stopped: proof of neither program (Codex R17
        XZ-08). Before the first sight."""
        self._record, self._unsettled = None, True

    @_one_change_at_a_time
    def void_record(self):
        """A load or unload begins: the record proves the old program no
        more, read already or not."""
        self._record, self._void = None, True

    def resolved(self, raw):
        """The canonical path of `raw` if a load under way resolved it, or None."""
        attempt = self._attempt
        return attempt.path if attempt is not None and raw == attempt.raw else None

    def request_load(self, path, now, before=None, gen=None, names: Optional[Mapping[str, Optional[str]]] = None):
        """A load's open BEGINS — called right before it, in its write thread
        (gateway `_program_began`), never earlier: only a status read from
        here on can show this load (Codex R701 MT-I150; `now`, as `update`'s,
        is monotonic). `before` = STAT.file read there (FILE_UNREAD: it could
        not be), `gen` its own program generation. Its handler owes it
        `open_answered`. `names`: the canonical paths resolved before the
        write, by name — then no disk is asked here, and an open file they do
        not hold counts as unread."""
        canon = canonical_path(path) if names is None else names.get(path)
        if canon is None:
            raise ValueError("request_load needs the program's path")
        was = (before if before is FILE_UNREAD else canonical_path(before or None) if names is None
               else names.get(before, FILE_UNREAD) if before else None)
        self._begin(_LoadAttempt(canon, path, now, was, gen, now + LOAD_ANSWER_CAP_S))

    @_one_change_at_a_time
    def _begin(self, attempt: _LoadAttempt) -> None:
        self._attempt, self._unresolved = attempt, None

    @_one_change_at_a_time
    def open_answered(self, gen, ok: Optional[bool], now):
        """The load of generation `gen` is through its wait, in ONE step with
        what came of it: True — LinuxCNC's own success, the next status that
        shows the file adopts it; False — its refusal, which holds whatever
        was open meanwhile (the interpreter may have closed the old file);
        None — no answer, the observation decides. Its window starts now."""
        attempt = self._attempt
        if attempt is None or attempt.gen != gen:
            # taken over after its handler had gone silent (LOAD_ANSWER_CAP_S):
            # a refusal still holds
            if ok is False and gen is not None and self._own and self._gen == gen:
                self._abandon("the open was refused")
            return
        if ok is False:
            self._abandon("the open was refused")
            return
        attempt.answer, attempt.deadline = "done" if ok else "none", now + LOAD_WINDOW_S

    def _abandon(self, why):
        self._loaded = self._loaded_canon = self._attempt = self._gen = None
        self._own, self._unresolved = False, why

    @_one_change_at_a_time
    def abandon_change(self, why="the change ended without its outcome"):
        """A change that may have reached the interpreter ended without its
        outcome (an unload refused, cancelled or failed on its way)."""
        self._abandon(why)

    @_one_change_at_a_time
    def request_unload(self):
        self._loaded = self._loaded_canon = self._attempt = self._gen = None
        self._own, self._seen, self._unconfirmed, self._unresolved = False, True, None, None

    def update(self, raw_file, interp_idle, now):
        """One status; `now` = when its read BEGAN: one begun before a load's
        open shows nothing of that load, however late it is used."""
        raw = raw_file or None
        return self.update_resolved(raw, canonical_path(raw), interp_idle, now)

    def _adopt_attempt(self, attempt: _LoadAttempt) -> None:
        # the load in flight is the loaded program now — its own identity
        self._gen = attempt.gen if attempt.gen is not None else self.gen_now()
        self._own = attempt.gen is not None
        self._attempt = None

    @_one_change_at_a_time
    def deadlines(self, now):
        """A status whose file is not resolved yet: a load's time runs on,
        nothing else is said of it."""
        return self._deadlines(now)

    def _deadlines(self, now):
        events = []
        attempt = self._attempt
        if attempt is not None and now > attempt.deadline:
            name = os.path.basename(attempt.path)
            if attempt.answer == "awaited":
                # its handler never said how it ended: no load waits forever
                events.append(("status.load_answer_missing", {"path": name}))
                attempt.answer, attempt.deadline = "none", now + LOAD_WINDOW_S
            else:
                events.append(("status.load_not_observed", {"path": name}))
                self._abandon("the load was not observed in its window")
        return events

    @_one_change_at_a_time
    def update_resolved(self, raw, canon, interp_idle, now):
        """`update` with the open file's path resolved already."""
        events = self._deadlines(now)
        attempt = self._attempt
        first, self._seen = not self._seen, True
        if first and attempt is None:              # (a load under way says itself what is loaded)
            if raw is None:
                return events                      # nothing open: nothing loaded
            recorded, recorded_canon = self._record if self._record else (None, None)
            if recorded is not None:
                self._loaded, self._loaded_canon = recorded, recorded_canon
                # restored, not loaded by this process (P2b-F1-1)
                self._gen, self._own = self.gen_now(), False
                events.append(("status.program_restored", {"path": os.path.basename(recorded)}))
                if canon != recorded_canon:
                    events.append(("status.file_flip_ignored",
                                   {"raw_file": os.path.basename(raw), "loaded": os.path.basename(recorded),
                                    "reason": "restored from the load record"}))
                    self._ignored = raw
                return events
            self._unconfirmed = self._ignored = raw
            events.append(("status.program_unconfirmed",
                           {"raw_file": os.path.basename(raw),
                            "reason": "the last load or unload was not recorded" if self._unsettled
                            else "no load record for this LinuxCNC" if self._record is None
                            else "the load record names no program"}))
            return events
        if self._unresolved:
            if raw is None:
                if interp_idle:     # nothing open: nothing loaded, settled
                    self._unresolved, self._ignored, self._unconfirmed = None, None, None
            elif interp_idle and raw != self._unconfirmed:
                self._unconfirmed = self._ignored = raw
                events.append(("status.program_unconfirmed",
                               {"raw_file": os.path.basename(raw), "reason": self._unresolved}))
            return events
        if raw is None:
            if interp_idle:
                self._loaded, self._loaded_canon, self._ignored, self._unconfirmed = None, None, None, None
                self._gen, self._own = None, False
            return events
        shown = None        # the load in flight, when this status proves it
        if attempt is not None and canon == attempt.path and now >= attempt.began:
            if attempt.answer == "awaited":     # neither taken over nor reported as foreign
                return events
            if attempt.answer == "done" or (attempt.before is not FILE_UNREAD and canon != attempt.before):
                shown = attempt
        if raw == self._loaded or canon == self._loaded_canon:
            self._ignored = None
            if shown is not None:
                self._adopt_attempt(shown)     # a reload of the same program, opened: a new load (P2b-F1-1)
            return events
        if shown is not None:
            self._loaded, self._loaded_canon, self._ignored, self._unconfirmed = raw, canon, None, None
            self._adopt_attempt(shown)
            return events
        if self._unconfirmed is not None and interp_idle and raw != self._unconfirmed:
            # Still unproven: the candidate is what the interpreter has open.
            self._unconfirmed = self._ignored = raw
            events.append(("status.program_unconfirmed",
                           {"raw_file": os.path.basename(raw), "reason": "the open file changed"}))
            return events
        if raw != self._ignored:
            events.append(("status.file_flip_ignored",
                           {"raw_file": os.path.basename(raw),
                            "loaded": os.path.basename(self._loaded or ""),
                            "reason": "running" if not interp_idle else "no load context"}))
            self._ignored = raw
        return events


def program_source(path) -> Optional[str]:
    """A program text's identity: the sha256 of its bytes, or None when it
    cannot be read (Codex R17 XZ-07). What a publication was parsed from,
    what GET /gcode served and what Run from line is bound to — a content
    fingerprint, not a stat: timestamps can be preserved, and a write inside
    one kernel tick keeps mtime and ctime."""
    if not path:
        return None
    try:
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    except OSError:
        return None


LOAD_RECORD_NAME = "loaded_program.json"


LOAD_RECORD_UNSETTLED = "unsettled"


def read_load_record(path, instance):
    """(loaded,) from the gateway's load record when it belongs to THIS
    LinuxCNC instance ((linuxcncsvr pid, start ticks), session_bind), else
    None — no record, another instance, an unbound gateway or an unreadable
    file prove nothing. `loaded` may be None: the gateway unloaded.
    LOAD_RECORD_UNSETTLED: a load or unload was under way — no proof of
    either program (Codex R17 XZ-08)."""
    if instance is None:
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("instance") != list(instance):
        return None
    if data.get("changing"):
        return LOAD_RECORD_UNSETTLED
    loaded = data.get("loaded")
    return (loaded if isinstance(loaded, str) and loaded else None,)


def write_load_record(path, instance, loaded):
    """Record what the gateway has loaded for this LinuxCNC instance — the
    proof a restarted gateway adopts it by (Codex R16 XZ-08). Atomic."""
    if instance is None:
        return
    atomic_write_bytes(path, json.dumps({"instance": list(instance), "loaded": loaded}).encode())


def withdraw_load_record(path, instance):
    """Before a load or unload reaches the interpreter: the record stops
    proving the old program (Codex R17 XZ-08) — a restart between the
    command and its observation used to adopt the OLD program from it.
    Marks it unsettled; when that write fails, removes it. True when no
    record proves the old program any more; False when it could be neither
    marked nor removed (the caller refuses the change)."""
    try:
        atomic_write_bytes(path, json.dumps({"instance": list(instance), "changing": True}).encode())
        return True
    except OSError:
        pass
    try:
        os.unlink(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


def atomic_write_bytes(path: str, data: bytes, fsync: bool = False) -> None:
    """Atomically write ``data`` to ``path`` via tempfile + os.replace.

    Cleans up the temp file if anything fails. Used everywhere we persist user
    data (settings, tool table, var file, uploads); the atomic primitive stays
    single-purpose, with caller-side text/JSON encoding done before the call.

    ``fsync=True`` flushes the data to stable storage before the rename, so a
    crash/power-loss can't leave the renamed file pointing at unflushed (zeroed)
    blocks — required for durable atomic publication of machine-control files.
    fsync blocks on the disk, so on-event-loop callers must run this via an
    executor (``run_in_executor``/``to_thread``); the default stays ``False`` so
    small/offloaded callers don't pay for it unasked.
    """
    dir_name = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=dir_name, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            if fsync:
                f.flush()
                os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass  # safe-silent: best-effort temp cleanup, already-gone is fine
        raise


# ---- Browser telemetry ingestion (M1: pure, bounded validation) ----

TELEMETRY_BODY_MAX = 256 * 1024   # bytes — far above legit ~1 KB/s/tab batches
TELEMETRY_EVENTS_MAX = 500        # events per batch


def parse_telemetry_batch(raw: bytes, max_events: int = TELEMETRY_EVENTS_MAX):
    """Parse an untrusted NDJSON telemetry batch into (kind, fields) pairs.

    Pure and bounded: a malformed line is dropped (counted, not 500'd), a
    non-object line is dropped, and events beyond ``max_events`` are rejected —
    a hostile or buggy client can't expand one POST into unbounded parse work.
    The caller owns transport concerns (body-size cap, peer labeling, trace
    emission). Returns ``(events, rejected)`` with events as
    ``list[(kind, fields_dict)]``; ``kind`` falls back tag → "event".
    """
    events = []
    rejected = 0
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if len(events) >= max_events:
            rejected += 1
            continue
        try:
            evt = json.loads(line)
        except Exception:
            rejected += 1
            continue
        if not isinstance(evt, dict):
            rejected += 1
            continue
        kind = str(evt.get("kind") or evt.get("tag") or "event")
        fields = {k: v for k, v in evt.items() if k not in ("kind", "tag")}
        events.append((kind, fields))
    return events, rejected


# ---- Textual tool-change scan (program stats) ----
#
# Python port of the frontend's scanToolchangesBefore word matchers
# (lcnc-webui/src/gcodeRfl.ts) applied to the WHOLE program: M6, and this
# machine's remapped M600/M601, all count as tool changes. M0*6 must not match
# M60/M66/M600 — (?!\d) guards the tail; M600/M601 are removed before the M6
# test so RE_M6 needs no lookahead gymnastics.

_RE_TC_M600 = re.compile(r"(?<![A-Z0-9.])M0*60[01](?!\d)", re.IGNORECASE)
_RE_TC_M6 = re.compile(r"(?<![A-Z0-9.])M0*6(?!\d)", re.IGNORECASE)
_RE_TC_T = re.compile(r"(?<![A-Z0-9.])T0*(\d+)(?!\d)", re.IGNORECASE)
_RE_TC_PAREN = re.compile(r"\([^)]*\)")


def scan_tool_stats(text: str):
    """Count tool-change statements (M6 / M600 / M601) in program text.

    Returns ``(changes, tools)`` — total change count and the set of T numbers
    in modal effect at each change (T0 = unload is counted as a change but not
    a tool, matching PreviewCanon.change_tool). A change whose T number is
    unknown (no T word yet, or a T[expr]/T#var the scanner can't evaluate)
    still counts but contributes no tool.
    """
    changes = 0
    tools = set()
    pending = None  # last T word seen (modal prepare), None = unknown
    for raw in text.splitlines():
        if "T" not in raw and "t" not in raw and "M" not in raw and "m" not in raw:
            continue
        semi = raw.find(";")
        line = raw if semi == -1 else raw[:semi]
        line = _RE_TC_PAREN.sub(" ", line)
        if not line.strip():
            continue
        t_words = _RE_TC_T.findall(line)
        if t_words:
            pending = int(t_words[-1])
        hits = len(_RE_TC_M600.findall(line))
        hits += len(_RE_TC_M6.findall(_RE_TC_M600.sub(" ", line)))
        if hits:
            changes += hits
            if pending:
                tools.add(pending)
    return changes, tools


# ---------------------------------------------------------------------------
# Per-line soft-limit validation (Stage 1 of the offline dry run).
#
# Pure so it unit-tests without linuxcnc: the parse worker feeds it canon
# segments + INI limits; the result rides the preview wire to the G-code
# panel as line-anchored violation markers.
# ---------------------------------------------------------------------------

AXIS_LETTERS = "XYZABCUVW"
_ROTARY_AXES = frozenset("ABC")

# Float-noise guard in machine units (mm/inch for linear, degrees for rotary).
# Canon trig can land ~1e-9 past an exactly-at-limit move; 1e-6 is far below
# any physical resolution while never masking a real overtravel.
_LIMIT_EPS = 1e-6


def canonical_to_joint_order(values, axis_mask):
    """Re-index a CANONICAL per-axis array into trivkins JOINT order.

    STAT's offset vectors (g5x_offset, g92_offset, tool_offset) and
    position/actual_position are canonical 9-wide: X Y Z A B C U V W at
    fixed indices. joint_actual_position is JOINT-indexed: the machine's
    configured axes in ascending canonical order (= [TRAJ]COORDINATES for
    trivkins), compacted. On XYZAC the two layouts agree through A and
    silently diverge at C (joint 4, canonical 5); on XYZBC both rotaries
    land wrong (B: joint 3 vs canonical 4). Mixing them subtracted B's
    work offset from C's angle — the "Zero B does nothing" bug.

    Returns a list with one element per set axis_mask bit (ascending),
    values pulled from their canonical slots (0.0 when absent). None in →
    None out.
    """
    if values is None:
        return None
    out = []
    for ci in range(9):
        if axis_mask & (1 << ci):
            out.append(float(values[ci]) if ci < len(values) else 0.0)
    return out


def rs274_effective_xy_offset(g5x_x, g5x_y, g92_x, g92_y, rotation_deg):
    """Single post-rotation XY offset equivalent to RS274's offset order.

    rs274.interpret.Translated.rotate_and_translate (the interpreter's own
    preview canon, and the semantics the running interp applies) is:

        machine = g5x + Rz(theta) . (program + g92)

    i.e. g92 is applied BEFORE the rotation, g5x after. Folding that into a
    single post-rotation offset gives  o = g5x + Rz(theta) . g92 , so that

        machine = o + Rz(theta) . program
        program = Rz(-theta) . (machine - o)

    hold exactly. The naive o = g5x + g92 (what this codebase used before)
    deviates by (Rz(theta) - I) . g92 whenever G92 and G10 L2 R rotation
    are both active. Z and rotary axes are never rotated — plain sums stay
    correct there. Pure; unit-tested against rotate_and_translate itself.

    Returns (ox, oy) in the same units as the inputs.
    """
    th = math.radians(rotation_deg or 0.0)
    c, s = math.cos(th), math.sin(th)
    return (g5x_x + g92_x * c - g92_y * s,
            g5x_y + g92_x * s + g92_y * c)


def evaluate_safety_chain(grace_expired, watchdog_connected, reader_fresh,
                          trip_latched_present, extra_reason=None, message_reader=None):
    """Suite safety-chain completeness -> None (healthy/indeterminate) or a
    reason string for the operator banner.

    Closes the review's worst silent gap: a config missing lcnc_webui.hal
    runs completely normally with the advertised safety chain absent —
    heartbeats are dropped on the floor (hal_bridge send with no socket)
    and the only witness was a trace.ndjson line. Detections:

    - watchdog socket down: hal_watchdog.py (webui-safety) isn't reachable,
      so gateway heartbeats reach nothing. The heartbeat loop retries the
      connect continuously, making this a live, self-healing indicator.
    - trip latch absent: the reader snapshot is FRESH but has no
      trip_latched field — webui-hb-latch (the servo-thread estop_latch,
      #34) isn't loaded, so a heartbeat stall would trip nothing. Only
      asserted on a fresh snapshot: a stale/absent reader is its own
      banner (reader_stale), not evidence about the latch.
    - extra_reason: caller-supplied (e.g. the one-shot estop-loop
      writer check) — appended verbatim.
    - message_reader: the message source's banner reason (F-FLOOD v4 §3:
      "Message reader missing — writes locked") — the BANNER only; the write
      lock is the source's own admission, from the first moment, never
      delayed by this grace.

    grace_expired must be False during startup (processes come up
    concurrently); the helper returns None then. Pure; unit-tested.
    """
    if not grace_expired:
        return None
    reasons = []
    if not watchdog_connected:
        reasons.append("watchdog (webui-safety) not connected — heartbeat "
                       "safety inactive")
    if reader_fresh and not trip_latched_present:
        reasons.append("trip latch (webui-hb-latch) not in HAL — stall "
                       "would not trip ESTOP")
    if message_reader:
        reasons.append(message_reader)
    if extra_reason:
        reasons.append(extra_reason)
    return "; ".join(reasons) if reasons else None


def unwritten_estop_signal(signals, name="estop-loop"):
    """Detect the stuck-in-ESTOP trap: `name` exists with NO writer pin.

    lcnc_webui.hal nets the sim's `estop-loop` signal into the enable
    chain (and2.0.in0). On a real config whose e-stop signal is named
    differently, HAL silently creates a NEW unwritten `estop-loop` —
    permanently FALSE — and the machine can never leave ESTOP with no
    message saying why. `signals` is the gateway's parsed
    `halcmd -s show sig` topology ({"name", "pins": [{"arrow", "pin"}]}):
    arrow "<==" marks a writer. Returns a reason string, or None when the
    signal is absent (user rewired it — their chain, their names) or has
    a writer. Pure; unit-tested.
    """
    for sig in signals or []:
        if sig.get("name") == name:
            if any(p.get("arrow") == "<==" for p in sig.get("pins", [])):
                return None
            return (f"'{name}' signal has no writer — e-stop input stuck "
                    f"FALSE (wire your machine's e-stop into it, or adapt "
                    f"lcnc_webui.hal)")
    return None


_KINS_FAMILY = {
    "trivkins": "trivkins",
    "xyzac-trt-kins": "xyzac-trt",
    "xyzbc-trt-kins": "xyzbc-trt",
    # upstream TWP machine (TCP+TWP plan phase 3): halcompiled from the
    # comp vendored at scripts/kins_oracle/xyzacb_trsrn.comp
    "xyzacb_trsrn": "xyzacb-trsrn",
}
_KINS_PARAM_PINS = (
    "x-rot-point", "y-rot-point", "z-rot-point",
    "x-offset", "y-offset", "z-offset",
)
# xyzacb_trsrn static geometry (NOT tool-offset-z: that pin is netted from
# motion.tooloffset.z - live TLO, carried as wcs.tool by the client).
# Snake_cased these become the TrsrnParams keys the twins consume.
_TRSRN_PARAM_PINS = (
    "y-pivot", "z-pivot", "x-offset", "y-offset",
    "y-rot-axis", "z-rot-axis", "nut-angle",
)


def parse_kins_config(kinematics_value, halcmd_values):
    """[KINS]KINEMATICS + [HAL]HALCMD lines -> viewer kins declaration.

    Single-source rule (v2 trunnion lesson): the INI already names the kins
    module and sets its pivot pins — machine.json never duplicates either.
    Parses the module token, the switchkins `sparm=identityfirst` flag
    (startup mode is identity => the whole-track preview stays trivkins
    until phase 2's per-segment modes), and any static pivot params set by
    direct `setp <module>.<pin> <value>` HALCMD lines.

    Deliberately NOT parsed: `tool-offset` — on real configs it is netted
    from motion.tooloffset.z (live TLO, already carried as wcs.tool by the
    client transform; a static copy here would double-count), and any pin
    driven via net/sets signals (dynamic by definition). Unknown modules
    ship verbatim as type=module so the client can refuse LOUDLY rather
    than silently posing trivkins.

    Returns None when kinematics_value is None/empty; otherwise
    {"module", "type", "identity_first", "params"} (params values float,
    machine units). Pure; unit-tested.
    """
    if not kinematics_value:
        return None
    tokens = str(kinematics_value).split()
    module = tokens[0]
    identity_first = any(
        t.startswith("sparm=") and "identityfirst" in t for t in tokens[1:]
    )
    ktype = _KINS_FAMILY.get(module, module)
    params = {}
    if ktype == "xyzacb-trsrn":
        # the trsrn comp creates its pins under "<module>_kins." (its C
        # body prefixes the comp name), unlike trt where prefix == module
        prefix = module + "_kins."
        param_pins = _TRSRN_PARAM_PINS
    else:
        prefix = module + "."
        param_pins = _KINS_PARAM_PINS
    for line in halcmd_values or []:
        parts = str(line).split()
        if len(parts) != 3 or parts[0] != "setp" or not parts[1].startswith(prefix):
            continue
        pin = parts[1][len(prefix):]
        if pin not in param_pins:
            continue
        try:
            params[pin.replace("-", "_")] = float(parts[2])
        except ValueError:
            continue
    return {
        "module": module,
        "type": ktype,
        "identity_first": identity_first,
        "params": params,
    }


def wcs_basis_terms(basis):
    """(g5x9, g929, rotation_deg) -> (ox, oy, oz, oa, ob, oc, theta_deg).

    The offset the preview extraction subtracts from every canon endpoint. XY
    goes through rs274_effective_xy_offset (g5x + Rz(theta)*g92 — a plain sum
    deviates when G92 and a G10 R rotation are both active, which the rs274
    golden fixtures pin); the remaining axes are plain sums, and theta rides
    along because the extraction also un-rotates XY by it.

    `basis` is what PreviewCanon.wcs_basis() returns, in CANON units (inches);
    the caller applies unit_scale to the resulting coordinates, not to these
    terms — same as the endpoints they are subtracted from. Pure.
    """
    g5x, g92, theta_deg = basis
    ox, oy = rs274_effective_xy_offset(g5x[0], g5x[1], g92[0], g92[1], theta_deg)
    return (ox, oy,
            g5x[2] + g92[2],      # Z
            g5x[3] + g92[3],      # A
            g5x[4] + g92[4],      # B
            g5x[5] + g92[5],      # C
            theta_deg)


_KINSTYPE_MARKER = re.compile(r"^\s*WEBUI_KINSTYPE\s*=\s*(\d+)\s*$", re.IGNORECASE)


def parse_kinstype_marker(text):
    """Comment text -> switchkins-type value, or None if not a marker.

    Convention (TCP+TWP plan phase 2): the switchkins toggle remaps emit
    `(WEBUI_KINSTYPE=<n>)` right where they set motion.switchkins-type —
    the component that PERFORMS the switch announces it. Comments are the
    one channel the preview canon receives in execution order (remapped
    M-codes never appear in active mcodes; M68 is swallowed by the C
    preview canon), and they are silent in task. Programs/configs that
    switch kins without the marker are invisible to the preview — tracked
    honestly as "no mode data" (absent wire fields), never guessed.
    """
    m = _KINSTYPE_MARKER.match(text or "")
    return int(m.group(1)) if m else None


_TWPFRAME_MARKER = re.compile(
    r"^\s*WEBUI_TWPFRAME\s*=\s*"
    r"([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*$",
    re.IGNORECASE)


def parse_twpframe_marker(text):
    """Comment text -> (pre_rot_rad, primary_deg, secondary_deg), or None.

    TCP+TWP plan phase 3: the forked TWP remap's g53x_core emits
    `(WEBUI_TWPFRAME=p,t1,t2)` right where it set_p's the kins comp's
    pre-rot / primary-angle / secondary-angle pins - the three values
    that pin the TOOL-kins (case 2) plane frame. Units mirror the pins
    (and the upstream remap's own asymmetry): pre-rot RADIANS,
    primary/secondary DEGREES - exactly the TrsrnParams the twins take.
    Same execution-ordered comment channel as WEBUI_KINSTYPE. Pure.
    """
    m = _TWPFRAME_MARKER.match(text or "")
    if not m:
        return None
    try:
        return (float(m.group(1)), float(m.group(2)), float(m.group(3)))
    except ValueError:
        return None


def kins_type_flags(seqs, events):
    """Per-segment RAW switchkins type from execution-ordered marker events.

    `seqs`: segment sequence numbers (any order); `events`: [(seq_at_marker,
    kinstype)] as recorded by the canon — a marker seen at canon seq N
    applies to segments with seq > N. Startup kinstype is 0 (switchkins
    boot default). Two markers can share a seq (back-to-back toggles with
    no motion between): the LAST recorded one governs, so the sort must
    key on seq alone — a plain tuple sort would reorder same-seq events by
    kinstype. Returns raw type ints aligned with `seqs` — the wire ships
    these (phase 3: type 1/TCP and type 2/TOOL have DIFFERENT joint
    mappings on trsrn, so a world/identity bool is not enough). Pure.
    """
    evs = sorted(events, key=lambda e: e[0])
    out = []
    for s in seqs:
        k = 0
        for es, ek in evs:
            if es < s:
                k = ek
            else:
                break
        out.append(k)
    return out


#: Why a jog before homing is closed (button gates package E, BG-07) —
#: "why — what to do", at most 60 characters.
JOINT_ORDER_UNDECLARED = "Joint order not declared — set WEBUI_JOINT_AXES"
GANTRY_AXIS = "Gantry axis — jog it after Home All"
NO_JOINT_FOR_AXIS = "No joint declared — jog it after Home All"
NO_JOINT_MAX_VEL = "Joint has no MAX_VELOCITY — set it in the INI"
_JOINT_LETTERS = "XYZABCUVW"


def parse_joint_letters(value):
    """[DISPLAY] WEBUI_JOINT_AXES → the axis letter of each joint in joint
    order, or None when absent; ValueError on anything else. Accepts
    "X Y Z A C", "X,Y,Z" and "XYZAC". Pure."""
    if value is None or not str(value).strip():
        return None
    tokens = [t for t in str(value).replace(",", " ").split() if t]
    if len(tokens) == 1 and len(tokens[0]) > 1:
        tokens = list(tokens[0])
    letters = [t.upper() for t in tokens]
    bad = [t for t in letters if len(t) != 1 or t not in _JOINT_LETTERS]
    if bad:
        raise ValueError(f"not axis letters: {bad}")
    return letters


def kins_joint_orders(kinematics_value):
    """The joint orders the kinematics line states itself: the letters of each
    `coordinates=` of whichever module, in joint order; [] for one that is no
    such list. Pure."""
    said = [t.split("=", 1)[1].upper() for t in str(kinematics_value or "").split()[1:]
            if t.lower().startswith("coordinates=")]
    return [list(letters) if all(c in _JOINT_LETTERS for c in letters) else [] for letters in said]


def trivkins_coordinates(kinematics_value):
    """trivkins' own joint order — its `coordinates=` parameter, letters in
    joint order (XYYZ: two joints carry Y) — or None: another module, or
    trivkins without the parameter (its default is not guessed). Pure."""
    orders = kins_joint_orders(kinematics_value) if str(kinematics_value or "").split()[:1] == ["trivkins"] else []
    return (orders[0] or None) if orders else None


def joint_agreed(rows, orders, joints, axes):
    """The letters of `rows` (axis_joint_rows) whose joint every one of
    `orders` names too: where two declared orders contradict each other
    nobody knows which axis the joint turns (Codex R853 MT-I370). Pure."""
    others = [{r["letter"]: r["joint"] for r in axis_joint_rows(said, joints, axes)[0]} for said in orders]
    return frozenset(r["letter"] for r in rows
                     if r["joint"] is not None and all(o.get(r["letter"]) == r["joint"] for o in others))


def axis_joint_rows(joint_letters, joints, axes):
    """The declared joint of each configured axis (package 3a, Codex R363–
    R365) — the MAPPING alone, no jog switch, cap or speed: Home/Unhome per
    axis and the step jog's target read it, the jog before homing builds on
    it (joint_jog_map). From a DECLARED joint order, never the axis-list index
    guessed as a joint number.

    `joint_letters`: each joint's axis letter in joint order, or None;
    `joints`: STAT.joints; `axes`: the configured axis letters in axis-list
    order (the wire index). Returns (rows, why): one row per axis {letter,
    joint, reason} — joint None and the reason where the axis has no single
    joint — and `why`, a reason for the whole map (every row closed then). A
    letter two or more joints carry is a synchronised group (a gantry). Pure."""
    def closed(reason):
        return [{"letter": L, "joint": None, "reason": reason} for L in axes], reason
    if joint_letters is None:
        return closed(JOINT_ORDER_UNDECLARED)
    if not isinstance(joints, int) or len(joint_letters) != joints:
        return closed(f"Joint order names {len(joint_letters)} joints, machine has {joints}")
    foreign = [L for L in joint_letters if L not in axes]
    if foreign:
        return closed(f"Joint order names {foreign[0]}, not a machine axis")
    rows = []
    for L in axes:
        carriers = [j for j, jl in enumerate(joint_letters) if jl == L]
        if len(carriers) > 1:
            rows.append({"letter": L, "joint": None, "reason": GANTRY_AXIS})
        elif not carriers:
            rows.append({"letter": L, "joint": None, "reason": NO_JOINT_FOR_AXIS})
        else:
            rows.append({"letter": L, "joint": carriers[0], "reason": None})
    return rows, None


def joint_jog_map(joint_letters, joints, axes, max_vels):
    """Which joint a jog BEFORE homing moves for each configured axis (button
    gates package E, BG-07): the declared mapping (axis_joint_rows) plus the
    joint's [JOINT_n] MAX_VELOCITY the cap is a share of — a joint without one
    closes its row. Returns (rows, why): {letter, joint, max_vel, reason}
    per axis. Pure."""
    base, why = axis_joint_rows(joint_letters, joints, axes)
    rows = []
    for r in base:
        if r["joint"] is None:
            rows.append({**r, "max_vel": None})
            continue
        j = r["joint"]
        mv = max_vels[j] if j < len(max_vels) else None
        if mv is None or not mv > 0:
            rows.append({"letter": r["letter"], "joint": None, "max_vel": None, "reason": NO_JOINT_MAX_VEL})
            continue
        rows.append({"letter": r["letter"], "joint": j, "max_vel": float(mv), "reason": None})
    return rows, why


#: the step jog's target has no known travel (package 3a, Q363-1: closed)
STEP_TRAVEL_UNKNOWN = "Step jog closed — travel unknown"


def step_span_refusal(entries, joint_mode, rows):
    """Is every step of `entries` (wire axis, vel, distance — None for a
    continuous jog) within the travel of the target it ADDRESSES (package 3a,
    Codex R364 VM364-01)? `joint_mode`: the jog's joint_flag; `rows`: per
    wire axis {letter, joint, joint_span, axis_span}. Joint mode: the
    mapped joint's span ([JOINT_n] MAX−MIN); teleop: the axis' span
    ([AXIS_L] MAX−MIN). An unknown target or span closes the step jog. None
    = every step fits, else the refusal. Continuous entries are not
    judged. Pure."""
    for axis, _vel, dist in entries:
        if dist is None:
            continue
        row = rows[axis] if 0 <= axis < len(rows) else None
        if row is None:
            return STEP_TRAVEL_UNKNOWN
        if joint_mode:
            if row.get("joint") is None:
                return STEP_TRAVEL_UNKNOWN
            span, what = row.get("joint_span"), f"joint {row['joint']}"
        else:
            span, what = row.get("axis_span"), f"axis {row.get('letter')}"
        if not (isinstance(span, (int, float)) and math.isfinite(span) and span > 0):
            return STEP_TRAVEL_UNKNOWN
        if abs(dist) > span:
            return f"Step {abs(dist):g} past the travel of {what} ({span:g}) — choose a smaller step"
    return None


def limit_span(lo, hi):
    """MAX_LIMIT − MIN_LIMIT of an INI section, or None when either is
    missing, not finite, or the window is not positive. Pure."""
    try:
        a, b = float(lo), float(hi)
    except (TypeError, ValueError):
        return None
    span = b - a
    return span if math.isfinite(span) and span > 0 else None


def kins_world_flags(seqs, events, identity_first):
    """Per-segment world-mode flags (trt families) from marker events.

    Mapping (matches the kins module's sparm semantics): identity_first
    => type 1 is the world kins; plain => type 0 is. Type 2 (userk)
    defaults to identity math in the stock trt template — treated as
    identity. Thin wrapper over kins_type_flags. Returns 0/1 ints
    aligned with `seqs`. Pure.
    """
    return [1 if (k == 1 if identity_first else k == 0) else 0
            for k in kins_type_flags(seqs, events)]


def kins_frame_indices(seqs, frame_events):
    """Per-segment index into the TWP frame list, or None when no frame
    governs yet.

    `frame_events`: canon.kins_frames [(seq_at_marker, pre_rot, th1, th2)]
    in recorded order — the wire ships this list verbatim, so consumers
    key segments to frames by INDEX. Same resolution convention as the
    type markers (an event at seq N governs segments with seq > N; two
    events on one seq: the last recorded wins — sort keys on seq alone).
    A type-2 segment resolving to None is the bare-M430 case: the plane
    frame lives only in the kins pins, unknowable to a parse — those
    segments are counted UNCHECKED, never guessed. Pure.
    """
    evs = sorted(range(len(frame_events)), key=lambda i: frame_events[i][0])
    out = []
    for s in seqs:
        idx = None
        for i in evs:
            if frame_events[i][0] < s:
                idx = i
            else:
                break
        out.append(idx)
    return out


def kins_nonidentity_flags(types, kins_cfg):
    """Per-segment 'this is NOT the identity kins' flags, family-aware.

    The identity mapping is a property of the kins MODULE: trt families
    follow sparm (world = type 1 under identityfirst, else type 0; userk
    type 2 = identity in the stock template); xyzacb-trsrn boots identity
    as type 0 with types 1 (TCP) and 2 (TOOL) both non-identity — with
    DIFFERENT math, which is why the wire carries raw types. Consumers:
    identity-side limit check exclusion, and the unchecked-segment count
    for declared kins without a routed twin. Pure.
    """
    if kins_cfg and kins_cfg.get("type") == "xyzacb-trsrn":
        return [1 if t != 0 else 0 for t in types]
    idf = bool(kins_cfg and kins_cfg.get("identity_first"))
    return [1 if (t == 1 if idf else t == 0) else 0 for t in types]


def kins_marker_policy(kins_cfg):
    """What `(WEBUI_KINSTYPE=n)` markers mean under the declared kins.

    'ignore'    — trivkins or no [KINS] declaration: the machine cannot
                  switch kins, so markers are stale noise (a program
                  written for a TCP machine, or a hand-typed comment).
                  Emitting mode flags here would gut the identity limit
                  check and mislabel the whole track (startup type 0 maps
                  to "world" without sparm=identityfirst).
    'twin'      — a joint-side twin exists (trt families, xyzacb-trsrn):
                  full world/non-identity limit checking. (trsrn still
                  reports its frameless type-2 segments — bare M430 —
                  as an unchecked count.)
    'unchecked' — a declared non-trivial module without a twin: the
                  switches are real, so mode flags ship, but world
                  segments cannot be limit-checked and must be reported
                  as an explicit unchecked count, never as clean. Pure.
    """
    if kins_cfg is None or kins_cfg.get("type") == "trivkins":
        return "ignore"
    ktype = kins_cfg.get("type")
    return "twin" if (ktype in _TRT_LETTERS or ktype == "xyzacb-trsrn") else "unchecked"


def kins_pivot_warning(kins_cfg):
    """Reason string when a kins with a twin is declared without the full set
    of geometry pins parsed from [HAL]HALCMD (review D4).

    parse_kins_config reads setp lines from the INI's [HAL]HALCMD ONLY —
    the normal .hal-file `setp xyzac-trt-kins.y-offset …` idiom configures
    the real kins but is invisible here, so the viewer's TCP math would
    silently run with every pivot at zero. A machine genuinely pivoted at
    the origin silences this with explicit `HALCMD = setp … 0` lines.

    PARTIAL sets are reported too, and that is the load-bearing half:
    parse_kins_config skips any pin name it does not recognise, so ONE
    misspelling parses as ABSENT and the twin quietly substitutes 0. On the
    trsrn machine a mistyped `nut-angle` collapses the entire nutating
    solution with nothing else wrong anywhere — the all-or-nothing check
    that used to live here could not see it.

    None when the full expected set is present or the kins has no twin. Pure.
    """
    if not kins_cfg or kins_marker_policy(kins_cfg) != "twin":
        return None
    module = kins_cfg.get("module")
    params = kins_cfg.get("params") or {}
    expected = (_TRSRN_PARAM_PINS if kins_cfg.get("type") == "xyzacb-trsrn"
                else _KINS_PARAM_PINS)
    missing = [p for p in expected if p.replace("-", "_") not in params]
    if not missing:
        return None
    if not params:
        return (f"{module} declared but no pivot setp lines in "
                f"[HAL]HALCMD — viewer TCP math would use pivot zeros; put the "
                f"setp lines in the INI (README: 5-Axis and TCP)")
    return (f"{module}: [HAL]HALCMD sets only {len(params)} of {len(expected)} "
            f"kins geometry pins — missing {', '.join(missing)}. A misspelled "
            f"pin name parses as ABSENT and the viewer substitutes 0; set every "
            f"pin explicitly, including the ones that are 0")


def rotary_model_warning(axes, kinematics):
    """Reason string when the machine has rotary axes but the viewer model
    articulates none of them (review D5).

    The silently-wrong-3D case: a rotary config left on the default 3-axis
    model shows correct DRO numbers while the backplot/toolpath ride a
    workGroup that never rotates. `axes` is the viewer_init letter list
    (from axis_mask); `kinematics` is machine.json's entry list (absent
    `type` means translate). None when consistent — including the
    no-rotary machine and the model that articulates at least one rotary
    (partial models are a deliberate-simplification judgment call, not a
    provable misconfig). Pure.
    """
    rot = [a for a in (axes or []) if a in ("A", "B", "C")]
    if not rot:
        return None
    if any((k or {}).get("type") == "rotate" for k in (kinematics or [])):
        return None
    return (f"machine has rotary axes ({'/'.join(rot)}) but the machine model "
            f"articulates none — 3D backplot/preview will be wrong; point "
            f"[DISPLAY] WEBUI_MACHINE_DIR at a rotary model (README: Machine Model)")


def mode_boundary_indices(mode):
    """Vertex indices that must survive decimation at kins-mode flips.

    Mode is a per-segment flag carried on the segment's END vertex, so a
    flip at index i means vertex i-1 ENDS the old-mode span and i starts
    the new one. BOTH must be RDP anchors: keeping only i lets a
    collinear old-mode span collapse into one segment j->i that inherits
    the NEW mode — and mode drives joint derivation downstream, so a
    mislabeled span poses through the wrong kins. Pure.
    """
    out = set()
    for i in range(1, len(mode)):
        if mode[i] != mode[i - 1]:
            out.add(i - 1)
            out.add(i)
    return out


def seq_boundary_indices(seqs, bounds):
    """Vertex indices that must survive decimation at every seq BOUNDARY in
    `bounds` (the rotary-command seqs, 2026-09-11): the segment at seq >= b
    is governed differently from the one before, so — exactly as
    mode_boundary_indices — BOTH the last vertex before the boundary and
    the first at/after it anchor, or a collinear run collapses across it
    and the client (which stamps a segment with its END vertex) draws real
    inherited motion riding the table. Vectorized (searchsorted + diff):
    a 2 M-vertex stream is one C pass. Pure."""
    import numpy as np
    if not bounds or not len(seqs):
        return set()
    b = np.asarray(sorted(set(int(x) for x in bounds)), dtype=np.int64)
    governed = np.searchsorted(b, np.asarray(seqs, dtype=np.int64), side="right")
    flips = np.flatnonzero(np.diff(governed) != 0)     # change between i and i+1
    return set(int(i) for i in flips) | set(int(i) + 1 for i in flips)


def list_change_indices(seqs, other):
    """Vertex indices of ONE preview stream that must survive decimation
    because the program changed streams there (2026-11-25): consecutive
    vertices i and i+1 with a vertex of the OTHER stream executed between
    them — both anchor, in both streams.

    The two streams are one path, merged by seq (buildScrubTrack). Thinned
    each for itself, a rapid vertex on a chord of the RAPID list was dropped
    although feeds ran between, and the merge joined its neighbours with a
    segment of the wrong kind or place: a G83's pecks became one feed from
    the clearance plane and one rapid plunge through the part; `G0 Z-2` into
    the block followed by a feed arrived as a feed; a ramp entered at Z3 was
    driven from Z40, 15.6 mm off its corner. With both sides kept, every
    chord spans vertices of ONE run — motion that really followed one
    another — and the first segment of a run starts where the run before it
    ended. A stream's own first and last vertex _rdp_keep keeps.

    Decided on the execution order of the un-thinned lists (the seqs, each
    ascending), never on adjacency: the seqs are doubled where relabel
    vertices were inserted, and those lie in the rapid stream like any other
    vertex. Pure."""
    import numpy as np
    if len(seqs) < 2 or not len(other):
        return set()
    before = np.searchsorted(np.asarray(other, dtype=np.int64), np.asarray(seqs, dtype=np.int64))
    flips = np.flatnonzero(np.diff(before) != 0)       # other-stream vertices between i and i+1
    return {int(i) for i in flips} | {int(i) + 1 for i in flips}


def band_anchor_indices(seqs, bands):
    """Vertex indices the decimation must keep for the probe's braking ranges
    (docs/reviews/parity-ef.plan.md F2): every vertex of a band (seq_start <
    seq <= seq_end — the hull's turning points are where it reaches its
    ends, and a band is a handful of vertices) and both sides of each band
    boundary (seq_boundary_indices), so no kept segment spans band and
    non-band motion — the client flags a segment by its END vertex. `bands`
    rows start (seq_start, seq_end, ...). Pure."""
    if not bands or not len(seqs):
        return set()
    out = set()
    for i, q in enumerate(seqs):
        q = int(q)
        for b in bands:
            if int(b[0]) < q <= int(b[1]):
                out.add(i)
                break
    bounds = set()
    for b in bands:
        bounds.add(int(b[0]) + 1)
        bounds.add(int(b[1]) + 1)
    return out | seq_boundary_indices(seqs, bounds)


def event_boundary_indices(seqs, events):
    """Vertex indices that must survive decimation at a seq-keyed EVENT
    boundary (schema 8: tlo_events). Same rule as mode_boundary_indices —
    both the last vertex governed by the old event and the first governed
    by the new one anchor — applied to the per-segment event index that
    kins_frame_indices resolves (None before the first event). A G43
    followed by a FEED makes no vertex of its own (only a traverse does,
    via first_move), so a collinear run across the change would otherwise
    collapse into one segment carrying the wrong offset. Pure."""
    if not events or not seqs:
        return set()
    idx = kins_frame_indices(seqs, events)
    return mode_boundary_indices([-1 if i is None else i for i in idx])


def should_ship_abc(kins_marked, raw_abc, peeled_abc, eps=1e-9):
    """Whether per-vertex A/B/C must ride the preview wire (W2 P3).

    True when the tool-vs-work POSE depends on abc — NOT merely when a
    rotary sweeps. Three sufficient conditions, OR'd:

    1. switchkins markers present — under TCP/TOOL modes the pose math
       consumes abc even when constant;
    2. any RAW canon rotary endpoint ≠ 0 — the per-epoch extraction PEELS
       fixture rotary offsets, so a constant tilt held in the fixture's
       ABC offsets (the TWP pattern: G54 carries A/B/C while canon abc
       never moves) leaves the PEELED stream at zero. Testing the peeled
       stream here is exactly the defect this replaces (flat-in-XY preview,
       sim head posed B0/C0): raw endpoints are the honest input;
    3. any PEELED value ≠ 0 — a client without the channel zero-fills abc
       and re-adds the epoch's rotary offsets, so a nonzero peeled value
       (however constant — e.g. a live-rebased parked rotary under a
       nonzero fixture offset, schema 5) reconstructs wrong without the
       wire data. Subsumes the earlier variation test: a varying stream
       cannot be identically zero.

    `raw_abc` may be a one-shot iterable (generator) of (a, b, c) — it is
    consumed at most once and short-circuits on the first hit. `peeled_abc`
    is a sequence of (a, b, c). Pure.
    """
    if kins_marked:
        return True
    for t in raw_abc:
        if abs(t[0]) > eps or abs(t[1]) > eps or abs(t[2]) > eps:
            return True
    for t in peeled_abc:
        if abs(t[0]) > eps or abs(t[1]) > eps or abs(t[2]) > eps:
            return True
    return False


def rotary_sync_initcode(axis_mask, actual_position):
    """The initcode that syncs the preview interp's ROTARY position to the
    live machine (schema 5 — the parity gate's wave-2 find).

    The offline interpreter starts every axis at program-zero of the
    active fixture, so an axis the program never commands is posed at the
    fixture's rotary offset while the real machine holds its parked pose
    (measured: derived A = 19.05° — exactly G54's A offset — machine A =
    0; the work-side faceplate 19° off in the sim, ~340 mm of tip error
    at the work radius). Task syncs its position from the machine at run
    start; this gives the preview interp the same sync, the same way a
    program would state it: one `G53 G0` carrying the live rotary values
    — no motion is recorded (the canon's first-move suppression eats it
    and re-arms at the first real program line), no value is guessed, and
    axes the program DOES command behave exactly as the run will (the
    command becomes a real recorded change from the live pose).

    XYZ are deliberately NOT synced: the linear entry move is run-time
    state that changes between parse and run, and the client already
    prepends it from the live position at sim entry — baking a parse-time
    copy would go stale. Rotary pose is equally run-time state, but the
    canon needs it to POSE every segment, so parse-time is the honest
    best (a re-parse refreshes it, same as WCS).

    Returns the initcode string, or None when the machine has no rotary
    axes or no live position is available (absence = no sync, the honest
    pre-5 behavior). Pure.
    """
    if actual_position is None:
        return None
    words = []
    for bit, slot, letter in ((3, 3, "A"), (4, 4, "B"), (5, 5, "C")):
        if axis_mask & (1 << bit):
            try:
                words.append(f"{letter}{float(actual_position[slot]):.9f}")
            except (TypeError, IndexError, ValueError):
                return None   # partial live data: no sync beats a wrong one
    if not words:
        return None
    return "G53 G0 " + " ".join(words)


# ── touch-off provenance (W1) ───────────────────────────────────────────
# NOTHING in LinuxCNC records the machine state an offset was established
# in. That is fine on a 3-axis mill and false on a rotary table: an offset
# touched off at A=20 is only true at A=20, and the same three numbers mean
# different things depending on whether TCP kinematics were active when
# they were set. The TWP stack read the active offset as a TABLE-frame
# point and therefore carried a STANDING PRECONDITION — "touch off with A
# at 0" — that no code could check. This is what makes it checkable.
#
# Storage: LinuxCNC's fixture table is 20 parameters wide but the
# interpreter defines only the first ten (G54 X..R = 5221..5230, then
# G55_X at 5241). The second ten are unassigned, and any parameter present
# in the var file persists across a restart. So every fixture has ten free,
# persistent, G-code-readable slots at 5231 + (i-1)*20 — verified against
# the var file's own layout, whose gaps (5230->5241, 5250->5261, ...) are
# exactly this stride.
WCS_PROV_BASE = 5231
WCS_PROV_STRIDE = 20
#: value of the `stamped` slot that means "this record is present".
PROV_STAMPED = 1.0
#: value of the `kins` slot that means "changed, its angle not recorded"
#: (3b-2 D, plan v14). No new flag value: a reader that does not know it
#: refuses a kinematics it cannot convert, where a flag it does not know reads
#: as "never recorded, so A=0".
PROV_UNKNOWN_KINS = -1.0


def wcs_prov_params(index):
    """Provenance parameter numbers for fixture `index` (1=G54 .. 9=G59.3).

    `stamped` is a PRESENCE FLAG, not a sentinel value in the data. That is
    deliberate and was learned the hard way: the first cut used -1e9 in the
    `kins` slot to mean "never recorded", and a var-file round-trip brought
    it back as 0.000000 — which is a perfectly valid kins type (identity).
    A never-stamped offset would have read as "touched off in identity kins
    at A=0", confidently and wrongly. A flag whose absent value is the 0
    that a fresh var file is already full of cannot fail that way.

    `kins` and `a` are the state at touch-off. `x`/`y`/`z` are the offset
    values AS WRITTEN, which is what makes the record falsifiable — see
    evaluate_wcs_provenance. Pure.
    """
    i = int(index)
    if not 1 <= i <= 9:
        raise ValueError(f"fixture index out of range: {index}")
    b = WCS_PROV_BASE + (i - 1) * WCS_PROV_STRIDE
    return {"stamped": b, "kins": b + 1, "a": b + 2,
            "x": b + 3, "y": b + 4, "z": b + 5}


def evaluate_wcs_provenance(prov, offset_xyz, eps=1e-6):
    """Is the recorded touch-off provenance still TRUE of this offset?

    We stamp only the writes we control (the gateway's own G10 L2). A
    program's `G10 L2`, another GUI, or a hand-typed MDI line changes the
    offset and leaves the stamp behind — and a STALE provenance is worse
    than none, because it reads as authoritative while describing an offset
    that no longer exists. So the stamp carries the values it was written
    for, and is believed only while they still match.

    `prov` is {kins, a, x, y, z} as read from the parameters; `offset_xyz`
    is the fixture's live X/Y/Z. Returns one of:

      ("valid", {"kins": int, "a": float})  -- trustworthy
      ("absent", None)                      -- never stamped (sentinel/missing)
      ("stale",  {...})                     -- stamped, but the offset moved
                                               underneath it; includes the
                                               recorded values so the caller
                                               can say what changed.

    Absence and staleness are DIFFERENT answers and callers must not
    collapse them: absent means "unknown, proceed by the old rules", stale
    means "someone changed this behind our back", which is worth saying out
    loud. A stamp with NO live offset to check against is a fourth answer,
    ("unknown", {...recorded}) — the stamp exists but nothing can falsify
    it right now, so no claim is made either way. (The first cut here
    substituted zeros for the missing live triple, which could MANUFACTURE
    a "stale" verdict — live_xyz=[0,0,0] — out of absent data.) Pure.
    """
    if not prov:
        return ("absent", None)
    try:
        stamped = float(prov["stamped"])
        kins = float(prov["kins"])
        a = float(prov["a"])
        rec = [float(prov["x"]), float(prov["y"]), float(prov["z"])]
    except (KeyError, TypeError, ValueError):
        return ("absent", None)
    # The flag is the ONLY presence test. A fresh var file is all zeros, so
    # "never stamped" needs no magic value that a round-trip could mangle.
    if abs(stamped - PROV_STAMPED) > 1e-9:
        return ("absent", None)
    if offset_xyz is None or len(offset_xyz) < 3:
        return ("unknown", {"kins": int(round(kins)), "a": a,
                            "recorded_xyz": rec})
    live = [float(v) for v in offset_xyz[:3]]
    if any(abs(r - l) > eps for r, l in zip(rec, live)):
        return ("stale", {"kins": int(round(kins)), "a": a,
                          "recorded_xyz": rec, "live_xyz": live})
    return ("valid", {"kins": int(round(kins)), "a": a})


def wcs_unknown_words(index):
    """"Angle unknown" for fixture `index`, to stand in the SAME block as the
    G10 that changes it: the interpreter takes both and saves both together
    (rs274ngc_pre.cc `_execute`: parameters first, so a G10 that fails while
    executing leaves the old offset and "unknown" — which is why the finished
    stamp never stands there). Pure."""
    n = wcs_prov_params(index)
    return f"#{n['stamped']}={PROV_STAMPED:.6f} #{n['kins']}={PROV_UNKNOWN_KINS:.6f}"


#: A stamp the offset saved beside it refutes. Not a stamp: it has no angle.
WCS_REFUTED = {"kins": PROV_UNKNOWN_KINS}


def wcs_record_fits(rec, offset):
    """The stamp `rec` was made for this `offset` ({"x": …}, the axes asked
    for): the same number as the parameter file writes it, six decimals. The
    stamp was read from there, so its rounding is spent; equal there means at
    most 1e-6 apart — the remap's own rule on the interpreter's full numbers
    (twp_prov.PROV_XYZ_EPS) holds too. One step apart it cannot be told, and
    that is no confirmation (Codex R767 MT-I244, R769). Pure."""
    return all(float("%.6f" % float(rec[k])) == float("%.6f" % float(v)) for k, v in offset.items())


def wcs_record_of(values, index):
    """The record of fixture `index` in a parameter file's `values`
    (read_var_snapshot): {} proven never recorded, the stamp, WCS_REFUTED
    where the offset of the SAME file is another one, or None — unknown, a
    missing row and an unreadable number included. Pure."""
    n = wcs_prov_params(index)
    row = {k: values.get(str(v)) for k, v in n.items()}
    if any(v is None for v in row.values()):
        return None
    if row["stamped"] == 0.0:
        return {}
    if abs(row["stamped"] - PROV_STAMPED) > 1e-9 or row["kins"] < 0.0:
        return None
    rec = {k: float(row[k]) for k in ("kins", "a", "x", "y", "z")}
    off = {k: values.get(str(WCS_VAR_BASES[index - 1] + i)) for i, k in enumerate("xyz", 1)}
    if any(v is None for v in off.values()) or not wcs_record_fits(rec, off):
        return WCS_REFUTED
    return rec


#: Table-pose agreement window for provenance stamping, degrees. Wide enough
#: to absorb servo dither on a parked rotary, far below any deliberate move.
PROV_A_EPS = 0.01

#: Head-alignment window, degrees: the A/B/C pose the head was last oriented
#: at vs the live rotaries. Twin of lcnc-webui/src/twpPose.ts TWP_POSE_EPS_DEG
#: and of the remap's ROTARY_READBACK_TOL_DEG (TWP-04).
TWP_POSE_EPS_DEG = 0.05
#: The remap's "no orient yet" sentinel is -1e9; anything at or below this is
#: "none". Twin of twpPose.ts TWP_POSE_NONE_BELOW.
TWP_POSE_NONE_BELOW = -1e8


def rotary_delta_deg(a, b):
    """Signed shortest angular difference a − b, degrees, in [-180, 180)."""
    return ((float(a) - float(b) + 180.0) % 360.0) - 180.0


def twp_head_aligned(pose_abc, live_abc, defined, tol_deg=TWP_POSE_EPS_DEG,
                     none_below=TWP_POSE_NONE_BELOW):
    """Is the HEAD still aligned with the plane it was last oriented into?

    True: every stamped rotary (A, B, C) matches the live one within
    `tol_deg`, wrap-aware. False: some rotary moved since the orient. None:
    UNKNOWN — no plane, no orient yet (sentinel), a missing or non-finite
    stamp or live reading. Unknown never reads as aligned: the caller
    collapses None to the CLOSED gate. Python twin of twpPose.ts
    twpPoseStale / twpPoseOriented (TWP-04, review 2026-09-14). Pure."""
    if defined is not True:
        return None
    try:
        pose = [None if v is None else float(v) for v in (pose_abc or ())][:3]
        live = [None if v is None else float(v) for v in (live_abc or ())][:3]
    except (TypeError, ValueError):
        return None
    if len(pose) < 3 or len(live) < 3:
        return None
    for pv, lv in zip(pose, live):
        if pv is None or lv is None or not math.isfinite(pv) or not math.isfinite(lv):
            return None
        if pv <= none_below:
            return None
    return all(abs(rotary_delta_deg(lv, pv)) <= tol_deg for pv, lv in zip(pose, live))


def wcs_stamp_decision(prior, kept, current_a, current_kins, eps_deg=PROV_A_EPS):
    """Does this touch-off write end with a STAMP, or stay "unknown"?

    The stamp records ONE (kins, A) per fixture, claiming the whole X/Y/Z
    triple was established there. A PARTIAL write (the everyday Z-only
    touch-off) merges new components into old ones, and if those were
    established at a different table pose, no single pose describes the
    result: then the row keeps the "unknown" its G10 wrote (wcs_unknown_words).

    `prior`: the row's record as it was read for this write — None: unknown,
    {}: proven never recorded, else the stamp, or WCS_REFUTED. `kept`: the
    axes the write did NOT name, {"x": the value they have after it}.
      - full X/Y/Z write (nothing kept)               -> "stamp"
      - partial, a stamp of the same pose and kins
        whose offset the kept axes still have         -> "stamp"
      - partial, proven never recorded, at the
        A=0 identity datum                            -> "stamp" (what the
        historical rule already claims for the components it leaves)
      - else: unknown, another pose, a stamp the row's own X/Y/Z refute (a
        foreign G10, Codex R766), or a kept axis somebody changed between the
        read and the write (R768 MT-I246)             -> "unknown"
    Pure."""
    if not kept:
        return "stamp"
    if prior is None or prior is WCS_REFUTED:
        return "unknown"
    if not prior:
        return "stamp" if abs(float(current_a)) <= eps_deg and int(round(current_kins)) == 0 else "unknown"
    if not wcs_record_fits(prior, kept):
        return "unknown"
    same = (abs(float(prior["a"]) - float(current_a)) <= eps_deg
            and int(round(prior["kins"])) == int(round(current_kins)))
    return "stamp" if same else "unknown"


def override_rotary_position(actual_position, pose):
    """`actual_position` with its A/B/C slots replaced by `pose`.

    The preview seeds its rotary pose from the LIVE machine, which is right
    for the gateway and wrong for a GOLDEN: it makes the recorded payload a
    function of wherever the table happened to be parked when the gate ran.
    Observed here — a golden generated with the table at A=0 drifts as soon
    as a session leaves it at A=35, reported as `swept_axes [] -> ['B','C']`
    with nothing to say the cause was the machine and not the code.

    Substituting at the shared INPUT rather than at each call site is
    deliberate: `rotary_sync_initcode` (what the interp is seeded with) and
    `rotary_seed_values` (what the drift edge later compares against) must
    describe the same pose or the payload lies about its own baseline.

    `pose` is {letter: degrees}; letters absent from it keep their live
    value. Returns a list, or None if there is nothing to override. Pure.
    """
    if actual_position is None or not pose:
        return actual_position
    out = list(actual_position)
    for slot, letter in ((3, "A"), (4, "B"), (5, "C")):
        if letter in pose and slot < len(out):
            out[slot] = float(pose[letter])
    return out


def rotary_seed_values(axis_mask, actual_position):
    """The rotary {letter: value} the sync initcode seeds (schema 5) — the
    parse-time snapshot the gateway's drift edge compares against the live
    pose (W6). Same mask/slot/failure rules as rotary_sync_initcode: None
    when no sync happens (no rotary axes, or partial live data). Pure."""
    if actual_position is None:
        return None
    out = {}
    for bit, slot, letter in ((3, 3, "A"), (4, 4, "B"), (5, 5, "C")):
        if axis_mask & (1 << bit):
            try:
                out[letter] = float(actual_position[slot])
            except (TypeError, IndexError, ValueError):
                return None
    return out or None



def drift_gate_open(active_file, refresh_running, preview_available, interp_idle,
                    current_vel, since_last_check_s, debounce_s=2.0):
    """May the idle drift edges (TLO / rotary / kins / WCS-offset) evaluate now?

    One predicate for all four edges. `interp_idle` alone is a single poll
    sample: LinuxCNC reports INTERP_IDLE as soon as the interpreter has read
    the last block, while the motion queue still drains — a short program's
    tail is "idle" with the axes moving, and a kins 0→2 step or a G10 L2 from
    the program would otherwise schedule a reparse MID-RUN (the preview would
    swap under a running program). The rotary edge already required
    `not current_vel`; this hoists it to the shared gate (2026-09-03). Pure.
    """
    return (bool(active_file)
            and not refresh_running
            and bool(preview_available)
            and bool(interp_idle)
            and not current_vel
            and since_last_check_s >= debounce_s)

def seeded_tool_meta(live_applied, live_spindle, seed_tool=None):
    """The tool state a parse REPORTS in its `__TLO__` meta, and the extra
    tools whose table rows ride `parse_tlos`.

    Returns (applied_tlo [x, y, z] | None, loaded_tool int, extra_tools
    set). An ordinary parse reports the live applied offset and spindle
    tool. A PINNED parse (`seed_tool`, the mid-run tool-table edge,
    operator 2026-09-29) reports the start state it was seeded with — the
    published parse's applied offset and loaded tool — never the running
    program's own G43 / M6: the idle edge compares the loaded tool with
    THIS after the run and re-parses once when the program changed it (a
    live read here would make that re-parse silently disappear). The
    applied offset is reported, never compared (evaluate_tlo_drift: the
    payload does not depend on it). Both the seeded and the live spindle
    tool's rows ride parse_tlos — they are table rows. Pure."""
    try:
        applied = [float(live_applied[i]) for i in range(3)] if live_applied is not None else None
    except (TypeError, IndexError, ValueError):
        applied = None
    try:
        spindle = int(live_spindle or 0)
    except (TypeError, ValueError):
        spindle = 0
    extra = {spindle} if spindle > 0 else set()
    if seed_tool:
        applied = seed_tool.get("applied_tlo")
        try:
            spindle = int(seed_tool.get("loaded_tool") or 0)
        except (TypeError, ValueError):
            spindle = 0
        if spindle > 0:
            extra.add(spindle)
    return applied, spindle, extra


#: Group-8 codes of the G43 family as STAT.gcodes reports them (G43, G43.1,
#: G43.2) and G49's.
_G43_FAMILY = (430, 431, 432)
_G49_CODE = 490


#: STAT.gcodes' coordinate-system codes (modal group 12, ×10), mapped
#: EXPLICITLY by fixture index: G54 … G59 = 540 … 590, G59.1 … G59.3 = 591,
#: 592, 593 (interp_write.cc write_g_codes gez[8]: 530 + 10·i for i < 7,
#: 584 + i above). No other modal group reports a value among them.
G5X_CODE_BY_INDEX = {1: 540, 2: 550, 3: 560, 4: 570, 5: 580, 6: 590, 7: 591, 8: 592, 9: 593}
G5X_CODES = tuple(G5X_CODE_BY_INDEX.values())
#: STAT.gcodes' layout (interp_base.hh ACTIVE_G_CODES = 17; write_g_codes):
#: [0] the sequence number, [8] the coordinate system, [9] G43 / G49
STAT_GCODES_LEN = 17
STAT_GCODE_G5X = 8
STAT_GCODE_TLO = 9

#: The named numeric rule for "an offset is applied" (machine units): a tool
#: offset component counts as applied when |value| > TLO_ZERO_TOL — the FULL
#: vector (X … W), never Z alone.
TLO_ZERO_TOL = 1e-6

#: The whys of `coordinate_state_contradiction` (the page names each,
#: startCheck.ts). It names a contradiction, not its direction (Codex R507).
COORD_INCONSISTENT = "controller coordinate state is inconsistent"
COORD_UNREAD = "controller coordinate state not read"


def coordinate_state_contradiction(gcodes, g5x_index, tool_offset) -> Optional[str]:
    """Does ONE controller snapshot contradict ITSELF about the coordinate
    state (start message, Step-0 P1–P3; Codex R507)? While the interpreter is
    idle (or the task not in AUTO) STAT.gcodes is the interpreter's own modal
    state (2.9.4 emctask.cc emcTaskUpdate 715–730: interp.active_g_codes);
    in AUTO with the interpreter not idle it is the motion's state TAG —
    so this is a START-FROM-IDLE term, never a running gate. g5x_index and
    tool_offset are written only when the canon message queued for them
    EXECUTES (emctaskmain.cc emcTaskIssueCommand, EMC_TRAJ_SET_G5X /
    _SET_OFFSET); an abort drops that queue (emctask.cc emcTaskAbort:
    interp_list.clear()) after the read-ahead changed the interpreter —
    measured on the VM: #5220 1, gcodes 540, g5x_index 2, the program ran
    G54 while a G55 preview was verified.

    A contradiction: the fixture index's code (G5X_CODE_BY_INDEX) is not the
    coordinate-system code at its POSITION ([8]); G49 with any applied
    component of the full tool offset vector, or a G43-family code (the
    interpreter's offset is non-zero — write_g_codes gez[9]) with none
    applied (TLO_ZERO_TOL). A missing, ambiguous or unreadable value never
    counts as a match: COORD_UNREAD. No contradiction is no confirmation:
    a G43 code confirms no offset VALUE, an equal code no row's values,
    rotation or G92 (the unconfirmed coordinate basis is its own source).
    Pure."""
    try:
        codes = [int(round(float(c))) for c in (gcodes or ())]
        idx = int(g5x_index)
    except (TypeError, ValueError):
        return COORD_UNREAD
    # BY POSITION, never by membership: STAT.gcodes[0] is the sequence
    # (line) number — line 540 or 490 would read as a code — [8] the
    # coordinate system, [9] the tool length offset (write_g_codes gez[8],
    # gez[9]; ACTIVE_G_CODES = 17)
    want = G5X_CODE_BY_INDEX.get(idx)
    if want is None or len(codes) != STAT_GCODES_LEN:
        return COORD_UNREAD
    g5x, tlo = codes[STAT_GCODE_G5X], codes[STAT_GCODE_TLO]
    if g5x not in G5X_CODES or not (tlo == _G49_CODE or tlo in _G43_FAMILY):
        return COORD_UNREAD
    try:
        vals = [float(v) for v in (tool_offset or ())]
    except (TypeError, ValueError):
        return COORD_UNREAD
    if len(vals) != 9 or not all(math.isfinite(v) for v in vals):
        return COORD_UNREAD
    if g5x != want:
        return COORD_INCONSISTENT
    applied = any(abs(v) > TLO_ZERO_TOL for v in vals)
    if tlo == _G49_CODE and applied:
        return COORD_INCONSISTENT
    if tlo in _G43_FAMILY and not applied:
        return COORD_INCONSISTENT
    return None


def start_tlo_seed(applied, gcodes, axis_mask, override=None, seed_tool=None):
    """The tool offset a program STARTS with (VP-I20, Codex R51–R57): the
    machine inherits its modal G43 state at program start, so the preview
    interpreter must start there too — else every move before the program's
    own G43/G49 is limit-checked without the offset the machine runs it with.

    ONE read point for all three sources, so the seeded and the reported
    start can never disagree:
    - `override` {"xyz": [x, y, z], "mode": 430|490}: the offline gates'
      fixed value (the gateway never sets it — like `rotary_pose`);
    - `seed_tool` {"applied_tlo", "start_mode"}: a PINNED parse reproduces
      the published parse's start; a seed without a mode (a parse published
      before this rule) is no start state → unknown;
    - else the live STAT: `applied` = tool_offset (9 values), `gcodes` =
      the active G-codes (490 → G49, a G43-family code → G43).

    Returns {"known": bool, "xyz": [x, y, z] | None, "mode": 430|490|None,
    "reason": str|None}. Unknown — no value, not finite, a mode the codes do
    not name, a G49 with a non-zero vector, a non-zero A–W component (the
    client's TLO is XYZ throughout; plan Fassung 3 E) or a non-zero component
    on an axis the machine lacks — is never guessed: the worker then seeds
    nothing and withholds the limit verdict (`start_unknown`). Machine
    units. Pure."""
    def _unknown(reason):
        return {"known": False, "xyz": None, "mode": None, "reason": reason}

    if override is not None:
        vec, mode, src = override.get("xyz"), override.get("mode"), "override"
    elif seed_tool:
        vec, mode, src = seed_tool.get("applied_tlo"), seed_tool.get("start_mode"), "seed"
        if mode is None:
            return _unknown("pinned parse without a start seed")
    else:
        vec, src = applied, "stat"
        try:
            codes = set(int(c) for c in (gcodes or ()))
        except (TypeError, ValueError):
            codes = set()
        mode = (_G49_CODE if _G49_CODE in codes
                else 430 if codes & set(_G43_FAMILY) else None)
        if vec is None:
            return _unknown("no tool offset read")
        if mode is None:
            return _unknown("no tool offset mode read")
    try:
        vals = [float(v) for v in list(vec)]
    except (TypeError, ValueError):
        return _unknown(f"{src}: tool offset not a vector")
    if len(vals) < 3 or not all(math.isfinite(v) for v in vals):
        return _unknown(f"{src}: tool offset not finite")
    if any(v != 0.0 for v in vals[3:]):
        return _unknown("tool offset in A–W")
    xyz = vals[:3]
    try:
        mode = int(mode)
    except (TypeError, ValueError):
        return _unknown(f"{src}: tool offset mode {mode!r}")
    if mode == _G49_CODE:
        if any(v != 0.0 for v in xyz):
            return _unknown("G49 with a non-zero tool offset")
    elif mode not in _G43_FAMILY:
        return _unknown(f"{src}: tool offset mode {mode}")
    else:
        mode = 430
    for i, letter in enumerate("XYZ"):
        if xyz[i] != 0.0 and not (int(axis_mask or 0) >> i) & 1:
            return _unknown(f"tool offset on {letter}, which the machine lacks")
    return {"known": True, "xyz": xyz, "mode": mode, "reason": None}


def start_tlo_initcode(seed, axis_mask):
    """The init line that puts the preview interpreter in the program's start
    tool state: `G43.1` with the start vector on the machine's X/Y/Z (in
    machine units — it runs after the unit code) for a G43 start; nothing for
    G49 (the interpreter starts there) or an unknown start. Only axes the
    machine has: the interpreter refuses an axis word it lacks ("Bad
    character 'w' used", plan Fassung 2). Pure."""
    if not seed or not seed.get("known") or seed.get("mode") != 430:
        return None
    words = []
    for i, letter in enumerate("XYZ"):
        if (int(axis_mask or 0) >> i) & 1:
            words.append("%s%.9f" % (letter, seed["xyz"][i]))
    return "G43.1 " + " ".join(words) if words else None


#: Payload fields that ARE the parse's start basis, not an outcome of it: a
#: verify compares the payload normalised to the new basis, so they differ by
#: construction (VP-I20, plan Fassungen 4–5).
VERIFY_BASIS_KEYS = frozenset(("tlo_start", "start_known", "start_reason"))
#: Point geometry: compared after the normalisation (pre-first-row points
#: shifted to the new basis) within float32 precision.
VERIFY_POINT_KEYS = ("feed", "rapid")
#: Boxes the worker computes over those points: compared as the client
#: recomputes them from the normalised points (boundsOf), within the same
#: precision.
VERIFY_BOX_KEYS = ("bounds", "motion_bounds")
#: Relative float32 tolerance for the normalised points: two roundings of
#: one value to float32 (each ≤ half an ulp, 2^-24 relative) — the payload's
#: own representation precision, nothing physical.
VERIFY_F32_REL = 2.0 ** -22


def _payload_boxes(feed, rapid):
    """bounds / motion_bounds exactly as the worker defines them (X/Y over
    feed + rapid, Z over feed only; motion over both), over (n, 3) arrays."""
    import numpy as np
    bounds = motion = None
    if len(feed):
        mn, mx = feed.min(axis=0).astype(float), feed.max(axis=0).astype(float)
        if len(rapid):
            rmn, rmx = rapid.min(axis=0), rapid.max(axis=0)
            mn[:2] = np.minimum(mn[:2], rmn[:2])
            mx[:2] = np.maximum(mx[:2], rmx[:2])
        bounds = {"min": mn.tolist(), "max": mx.tolist()}
    pts = [a for a in (feed, rapid) if len(a)]
    if pts:
        allp = np.concatenate(pts)
        motion = {"min": allp.min(axis=0).astype(float).tolist(),
                  "max": allp.max(axis=0).astype(float).tolist()}
    return bounds, motion


def compare_preview_payloads(old, new):
    """Would every consumer get the same inputs from the published payload
    `old`, normalised to the start basis of the fresh payload `new`, as from
    `new` itself? (VP-I20, plan Fassungen 4–6, Codex R55/R56.)

    The client uses each point's resolved tool offset twice — axis position
    (point + offset) and tip / tool body (the point itself) — so equal
    machine points are not enough (VP55-01). It NORMALISES a payload to a
    tool basis b: the points before the first TLO row become p + tlo_start −
    b with offset b; every later point keeps p and its row. Hence:

    - both starts known, and the TLO rows (vectors and tools) byte-equal —
      they are the offset of every later point;
    - points before the first row (seq ≤ its seq; all points without rows):
      old p + (old tlo_start − new tlo_start) equals new p within float32
      precision (VERIFY_F32_REL, relative to the larger of 1 and |p|);
    - points after it: bit-equal;
    - bounds / motion_bounds: recomputed from the normalised old points equal
      the fresh payload's within the same precision (the client recomputes
      them so after a normalisation);
    - `start_believed` (the start the parse assumed, before every row):
      shifted like those points;
    - every other field byte-equal (limit verdict, outside flags, stream
      structure, rotary values, stats, tool changes, sub spans, refusals …),
      except the basis fields (VERIFY_BASIS_KEYS).

    Returns (same: bool, why: str) — `why` names the first difference. Pure.
    """
    import numpy as np
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False, "payload missing"
    if not old.get("start_known") or not new.get("start_known"):
        return False, "start unknown"
    s_old, s_new = old.get("tlo_start"), new.get("tlo_start")
    if not (isinstance(s_old, list) and isinstance(s_new, list) and len(s_old) == len(s_new) == 3):
        return False, "start basis missing"
    if set(old) != set(new):
        return False, "fields differ: " + ",".join(sorted(set(old) ^ set(new)))
    special = VERIFY_BASIS_KEYS | set(VERIFY_POINT_KEYS) | set(VERIFY_BOX_KEYS) | {"start_believed"}
    for k in sorted(set(new) - special):
        if old[k] != new[k]:
            return False, f"field {k} differs"
    rows = new.get("tlo_events") or []
    first_row_seq = rows[0][0] if rows else None
    shift = np.asarray(s_old, dtype=np.float64) - np.asarray(s_new, dtype=np.float64)
    # the start the parse assumed (parity-ef plan E5) stands before every
    # TLO row: shifted like those points
    sb_o, sb_n = old.get("start_believed"), new.get("start_believed")
    if (sb_o is None) != (sb_n is None):
        return False, "field start_believed differs"
    if sb_o is not None:
        a = np.asarray(sb_o, dtype=np.float64) + shift
        b = np.asarray(sb_n, dtype=np.float64)
        if a.shape != b.shape or bool((np.abs(a - b) > VERIFY_F32_REL * np.maximum(1.0, np.abs(b))).any()):
            return False, "field start_believed differs"
    norm = {}
    for k in VERIFY_POINT_KEYS:
        ob, nb = old.get(k), new.get(k)
        if not isinstance(ob, (bytes, bytearray)) or not isinstance(nb, (bytes, bytearray)):
            if ob != nb:
                return False, f"field {k} differs"
            norm[k] = np.zeros((0, 3))
            continue
        if len(ob) != len(nb):
            return False, f"{k}: point count differs"
        op = np.frombuffer(ob, dtype="<f4").reshape(-1, 3)
        npts = np.frombuffer(nb, dtype="<f4").reshape(-1, 3)
        seq = np.frombuffer(new.get(k + "_seq") or b"", dtype="<u4")
        if len(seq) != len(op):
            return False, f"{k}: seq missing"
        pre = np.ones(len(op), dtype=bool) if first_row_seq is None else seq <= first_row_seq
        # after the first row: the same bits
        if not np.array_equal(op[~pre].view("<u4"), npts[~pre].view("<u4")):
            return False, f"{k}: a point after the first TLO row differs"
        o64 = op.astype(np.float64)
        o64[pre] += shift
        n64 = npts.astype(np.float64)
        tol = VERIFY_F32_REL * np.maximum(1.0, np.abs(n64[pre]))
        d = np.abs(o64[pre] - n64[pre])
        if d.size and bool((d > tol).any()):
            return False, f"{k}: a point before the first TLO row differs ({float(d.max()):.6g})"
        norm[k] = o64
    ob_box = _payload_boxes(norm["feed"], norm["rapid"])
    for k, ob in zip(VERIFY_BOX_KEYS, ob_box):
        nbx = new.get(k)
        if (ob is None) != (nbx is None):
            return False, f"field {k} differs"
        if ob is None or nbx is None:
            continue
        a = np.asarray(ob["min"] + ob["max"], dtype=np.float64)
        b = np.asarray(list(nbx["min"]) + list(nbx["max"]), dtype=np.float64)
        if bool((np.abs(a - b) > VERIFY_F32_REL * np.maximum(1.0, np.abs(b))).any()):
            return False, f"field {k} differs"
    return True, "same"


#: Bit-noise floor for "the applied offset changed", machine units — no
#: physical tolerance (plan Fassung 4: every actual change is verified).
TLO_BASIS_EPS = 1e-9


def start_offset_changed(basis, live, eps=TLO_BASIS_EPS):
    """Does the live start tool state differ from `basis` (both in
    start_tlo_seed's shape, `basis` may also be {"xyz", "mode"})? An unknown
    live state differs from a known basis; two unknown ones do not. Pure."""
    b_known = basis.get("known", True) and basis.get("xyz") is not None
    l_known = bool(live and live.get("known"))
    if not b_known or not l_known:
        return b_known != l_known
    if basis.get("mode") != live.get("mode"):
        return True
    return max(abs(float(a) - float(b)) for a, b in zip(basis["xyz"], live["xyz"])) > eps


def evaluate_start_drift(meta, tool_basis, live_start, eps=TLO_BASIS_EPS):
    """The idle edge of the start tool state (VP-I20, plan Fassungen 4–6).

    The published payload was parsed under a start (`meta` = its __TLO__
    line: start_known, tlo_start, start_mode); a verify may since have
    confirmed it at another one (`tool_basis` {"xyz", "mode"}). The next run
    starts under `live_start` (start_tlo_seed of the live STAT):
    - "tool_offset": it differs from the basis — by any amount over the bit
      noise, mode included, or the start became unknown → a VERIFY parse at
      the actual offset (bulk_pipeline) publishes only what changed;
    - "start_unknown": the published start was unknown and the live one is
      known → one ordinary parse;
    - None otherwise, and for a meta without the start fields (a worker
      before VP-I20: no claim, the next file or table edge re-parses).
    Never loops: after either outcome the basis is the live start. Pure."""
    if not meta or "start_known" not in meta:
        return None
    if not meta.get("start_known"):
        return "start_unknown" if (live_start and live_start.get("known")) else None
    basis = tool_basis or {"xyz": meta.get("tlo_start"), "mode": meta.get("start_mode")}
    return "tool_offset" if start_offset_changed(basis, live_start, eps) else None


def percent_delimiter_line(lines):
    """The line number of a program's leading `%` delimiter, or None.

    RS274NGC: the first non-blank line of a file may hold nothing but `%`
    (whitespace around it), and then the interpreter runs the initcode block
    after it — every initcode callback arrives numbered 1, the number the
    interpreter gives the `%` line whatever blank lines precede it (native,
    VP-I20: the rotary sync move recorded as a phantom point at program
    0,0,0, the start-offset G43.1 recorded as a TLO row). The canon opens
    its init phase there (PreviewCanon.percent_delimited). `lines` is any iterable of
    text lines (a file object reads only up to the first non-blank line).
    Pure."""
    for n, line in enumerate(lines, start=1):
        s = line.strip()
        if not s:
            continue
        return n if s == "%" else None
    return None


#: The worker's exit code when a PINNED parse cannot pin the start state
#: (a random toolchanger): the gateway keeps the stale-marked preview and
#: stops asking for pinned parses on this config (Codex R40 MR-I01).
PIN_UNSUPPORTED_EXIT = 4

#: rs274.interpret's empty spindle pocket: id -1, no offsets, no geometry.
EMPTY_SPINDLE_ROW = (-1,) + (0.0,) * 12 + (0,)


def seeded_spindle_row(tools, loaded_tool):
    """Pocket 0 of a PINNED parse's tool table: the row of the tool the
    published parse STARTED with, as the table holds it NOW (a measured
    length is the reason for the parse), found by id among the pockets
    1..n — never the tool the running program has loaded since (Codex R40
    MR-I01: `G43` without H read the live spindle pocket). No tool loaded
    at the start, or its row gone from the table → the empty pocket (a
    `G43` without H then applies no offset, as it would have). Pure."""
    try:
        want = int(loaded_tool or 0)
    except (TypeError, ValueError):
        want = 0
    if want > 0:
        for row in list(tools)[1:]:
            try:
                if int(row[0]) == want:
                    return row
            except (TypeError, ValueError, IndexError):
                continue
    return EMPTY_SPINDLE_ROW


def midrun_table_gate_open(active_file, refresh_running, preview_available,
                           task_mode_auto, interp_idle,
                           since_last_check_s, debounce_s=2.0):
    """May the MID-RUN tool-table edge evaluate now? (operator 2026-09-29)

    The idle drift edges (drift_gate_open) never re-parse under a run, so a
    tool measured by the program (T13 M600 → G10 L1) left the preview stale
    — muted, its limit flags on the old length — for the whole run: the
    program starts cutting right after the measurement and the interpreter
    is not idle again before M2. This edge evaluates the TABLE during a run;
    midrun_table_action decides whether the change re-parses pinned (the
    published parse's start state — the program as the machine executes
    it, from the same start, with the table it now holds) or marks the
    preview stale until idle.

    AUTO only: an MDI (Measure Current) also makes the interpreter busy, but
    the idle edge re-parses with live seeds seconds later anyway. Pure."""
    return (bool(active_file)
            and not refresh_running
            and bool(preview_available)
            and bool(task_mode_auto)
            and not interp_idle
            and since_last_check_s >= debounce_s)


def midrun_table_action(drift, published_for_file, has_params, pin_unsupported):
    """What the mid-run edge does with a table drift (Codex R41 MR-I04):

    ("pinned", None)  — re-parse with the published start state pinned;
    ("stale", why)    — it cannot: the preview is marked stale until the
                        idle edge re-parses — why = "unsupported" (a random
                        toolchanger, the worker refused) or "no-basis" (no
                        published ctx / parameter basis for this file);
    (None, None)      — no drift. Pure."""
    if not drift:
        return None, None
    if pin_unsupported:
        return "stale", "unsupported"
    if not published_for_file or not has_params:
        return "stale", "no-basis"
    return "pinned", None


def joint_window_sides(joint_pos, limits, eps=1e-6):
    """({joint: "min" | "max"}, [unread joints]): the joints whose position
    lies OUTSIDE [min, max] by more than eps, with the side they left it on,
    and the joints whose position or window was not read (missing, None, not
    finite) — unknown, never inside (Codex R693 MT693-02). `limits` is a
    sequence of (min, max) per joint (STAT.joint[i] min_position_limit /
    max_position_limit). Pure.

    Why this exists (2026-09-05, TWP sim, Z0 = top of travel): under TCP/TOOL
    kins the WORLD Z window is lifted, so a +Z teleop jog toward the top can
    drive joint Z past its ceiling; motion's backup check then aborts the jog
    ("Exceeded POSITIVE soft limit … Hint: switch to joint mode to jog off
    soft limit") and REFUSES every further world-mode move — teleop jogs and
    MDI alike — while the joint sits outside its window. STAT's per-joint
    max_soft_limit flag read 0 in that state; the position vs its limits is
    the truth. The gateway jogs in JOINT mode while a joint stands outside."""
    pos, lims = list(joint_pos or []), list(limits or [])
    sides, unread = {}, []
    for i in range(max(len(pos), len(lims))):
        try:
            p, lo, hi = float(pos[i]), float(lims[i][0]), float(lims[i][1])
        except (TypeError, ValueError, IndexError):
            unread.append(i)
            continue
        if not (math.isfinite(p) and math.isfinite(lo) and math.isfinite(hi)):
            unread.append(i)
        elif p < lo - eps:
            sides[i] = "min"
        elif p > hi + eps:
            sides[i] = "max"
    return sides, unread


def evaluate_rotary_drift(seed, rotary_abc, eps=0.01):
    """Has the machine's ROTARY pose moved since the preview was parsed?
    (W6 — the arc-vs-plunge class: a run leaves the table tilted, `;g69`
    style programs restore nothing, and the cached preview still poses
    every uncommanded-rotary segment at the parse-time values — the sim
    then shows an orient sweep from a pose the next run never visits,
    while the real machine plunges straight.)

    seed       -- the worker's __ABCSEED__ snapshot {letter: degrees}.
    rotary_abc -- live canonical [A, B, C] degrees (status snapshot).

    Returns "rotary:<letters>" naming the drifted axes, or None. Absent
    live data makes no claim. The CALLER owns idle-gating and debounce
    (same contract as evaluate_tlo_drift). Pure."""
    if not seed or not rotary_abc:
        return None
    drifted = ""
    for i, letter in enumerate("ABC"):
        v = seed.get(letter)
        if v is None or i >= len(rotary_abc) or rotary_abc[i] is None:
            continue
        if abs(float(rotary_abc[i]) - float(v)) > eps:
            drifted += letter
    return ("rotary:" + drifted) if drifted else None



def program_end_kins_type(program_events):
    """The switchkins type a program LEAVES the machine in, from its own
    `(WEBUI_KINSTYPE=n)` markers (execution-ordered (seq, type) pairs, BEFORE
    the live seed is prepended): the last marker's type, or None when the
    program never switches — a markerless program is not at fault for the
    mode it was started in (the live seed is the operator's state). Non-zero
    = the program does not restore identity before M2: M2 restores G54 but
    not the kins pin, so the next program would run in that frame (the trap
    the TWP demo walks into). Pure; unit-tested.
    """
    if not program_events:
        return None
    try:
        return int(program_events[-1][1])
    except (TypeError, ValueError, IndexError):
        return None

def seed_kins_events(events, frames, live_type, live_frame):
    """Seed the parse-time kins state from the LIVE machine (the FIFTH
    run-time freshness input — the 855-unit class: a plain-G54 program run
    after the TWP demo executes under TOOL kins because M2 restores G54
    but NOT the switchkins type, while the parse hard-assumed startup
    type 0).

    Prepends a synthetic marker event at seq -1 (strictly before every
    canon seq, and still strictly before after the relabel pass doubles
    seqs) so the ONE existing resolution path (kins_type_flags /
    kins_frame_indices) applies it — no second code path. A type-2 seed
    also prepends the live plane frame when the reader supplied one; a
    frameless type-2 seed degrades exactly like a bare M430 (segments ride
    the wire as unchecked, honestly). A program whose own first marker
    fires before any motion simply overrides the seed.

    live_type None (untracked/absent) or 0 (identity — the flags' default)
    seeds nothing. Returns (events, frames) as NEW lists. Pure."""
    if live_type in (None, 0):
        return list(events), list(frames)
    ev = [(-1, int(live_type))] + list(events)
    fr = list(frames)
    if int(live_type) == 2 and live_frame is not None and len(live_frame) == 3 \
            and all(isinstance(v, (int, float)) for v in live_frame):
        fr = [(-1, float(live_frame[0]), float(live_frame[1]),
               float(live_frame[2]))] + fr
    return ev, fr


def evaluate_kins_drift(seed, live_type, live_frame, eps=1e-4):
    """Has the machine's switchkins STATE moved since the preview was
    parsed? (Fifth freshness input, drift side.)

    seed       -- the worker's __KINSSEED__ snapshot
                  {"type": int|None, "frame": [p,t1,t2]|None}: what the
                  parse ASSUMED (ctx values, echoed verbatim).
    live_type  -- current motion.switchkins-type (status snapshot).
    live_frame -- current [pre_rot, primary, secondary] pins, or None.

    Returns "kins:type" when the live type left the seeded one,
    "kins:frame" when both sit in TOOL kins (2) but the plane frame pins
    moved past eps, else None. Either side absent makes no claim (an
    untracked config must never develop a drift edge). The CALLER owns
    idle-gating and debounce, same contract as evaluate_rotary_drift.
    Pure."""
    if not seed or live_type is None:
        return None
    seed_type = seed.get("type")
    if seed_type is None:
        return None
    if int(live_type) != int(seed_type):
        return "kins:type"
    if int(live_type) == 2:
        sf = seed.get("frame")
        if sf is None or live_frame is None or len(sf) != 3 \
                or len(live_frame) != 3:
            return None
        for a, b in zip(sf, live_frame):
            if a is None or b is None:
                return None
            if abs(float(a) - float(b)) > eps:
                return "kins:frame"
#: Flat WCS-offset snapshot layout: 9 rows (G54..G59.3) × 10 slots
#: (x y z a b c u v w r) + 9 g92 slots = 99 entries.
_WCSOFF_ROW_KEYS = ("x", "y", "z", "a", "b", "c", "u", "v", "w", "r")
_WCSOFF_NAMES = ("G54", "G55", "G56", "G57", "G58", "G59",
                 "G59.1", "G59.2", "G59.3")


def wcs_offset_flat_from_var(var_rows, g92_offset):
    """Parse-time WCS-offset snapshot from read_var_wcs_rows' dict + the
    canonical g92, flattened to the 99-entry layout. The abc peel and the
    per-line soft-limit flags bake these values into the payload — an
    operator touch-off afterwards makes them stale with NO pose change,
    so the drift edge needs this snapshot to compare against. None when
    the rows are unreadable/incomplete (no claim). Pure."""
    if not var_rows:
        return None
    out = []
    for i in range(1, 10):
        ent = var_rows.get(i)
        if ent is None:
            return None
        offs, rot = ent
        if offs is None or len(offs) < 9:
            return None
        out.extend(float(v) for v in offs[:9])
        out.append(float(rot))
    for j in range(9):
        try:
            out.append(float(g92_offset[j]))
        except (TypeError, IndexError, ValueError):
            out.append(None)
    return out


def wcs_offset_flat_from_table(wcs_table, g92_offset):
    """The LIVE side of the same snapshot, from the status wcs_table rows
    (list of dicts keyed x..w + r). None when the table is absent or
    short (no claim). Pure."""
    if not wcs_table or len(wcs_table) < 9:
        return None
    out = []
    for i in range(9):
        row = wcs_table[i]
        for k in _WCSOFF_ROW_KEYS:
            v = row.get(k)
            out.append(None if v is None else float(v))
    for j in range(9):
        try:
            out.append(float(g92_offset[j]))
        except (TypeError, IndexError, ValueError):
            out.append(None)
    return out


def evaluate_wcs_offset_drift(snap_flat, live_flat, eps=1e-3):
    """Has any WCS offset (all nine rows incl. rotation, plus g92) moved
    since the preview was parsed? The class the rotary Zero All exposed:
    the payload's rotary channel is peeled with the PARSE-time offsets and
    the client re-adds the LIVE ones — a touch-off with no pose change
    double-counts the rotary offset (A jogged to 116°, zeroed, sim derives
    233°), and the per-line soft-limit flags go stale the same silent way.

    Returns "wcsoff:<row>:<letter>" naming the first drifted slot, or
    None. Absent data on either side (or a None slot) makes no claim.
    The CALLER owns idle-gating, debounce, and burst-settling. Pure."""
    if not snap_flat or not live_flat or len(snap_flat) != len(live_flat):
        return None
    for i, (a, b) in enumerate(zip(snap_flat, live_flat)):
        if a is None or b is None:
            continue
        if abs(float(a) - float(b)) > eps:
            if i < 90:
                return (f"wcsoff:{_WCSOFF_NAMES[i // 10]}:"
                        f"{_WCSOFF_ROW_KEYS[i % 10]}")
            return f"wcsoff:g92:{_WCSOFF_ROW_KEYS[i - 90]}"
    return None



_NO_IDENTITY = object()


def preview_file_changed(active_file, mtime, last_file, last_mtime,
                         program_id=_NO_IDENTITY, published_program=None) -> bool:
    """The poller's file edge (F-LOAD.S3): the loaded program is another path
    than the published one, or the same path with another mtime — a reload
    after an in-place edit (the editor's Save, an external edit) re-parses; the
    same path at the same mtime does not (the Reparse action is for that).

    With the program IDENTITY (P2b-F1-1, Codex R449/R450 C1): the edge is
    another identity than the published one — a reload of the same path and
    A→B→A are new loads, each parses its own — and within ONE identity the
    path/mtime edge above; no edge while no program is proven (`program_id`
    None: the load window — a parse there would read the old path under the
    new generation)."""
    if program_id is not _NO_IDENTITY:
        if not active_file or not program_id:
            return False
        if program_id != published_program:
            return True
    return bool(active_file) and (active_file != last_file or mtime != last_mtime)


def preview_hold_reasons(*, unloading: bool, skip_quiet: bool, busy: List[str], quiet: bool,
                         interp_idle: bool, current_vel, rotary_settled: bool) -> List[str]:
    """EVERY reason that holds a parse of the active program this tick
    (P2b-F1-3, Codex R449 MT449-03) — the record the page names; the
    decision itself stays `_restart_wait`'s (its first reason, its order).
    `running` (the interpreter not idle, paused too) and `moving` (idle, the
    machine not still) are told apart; every open action (`held:` /
    `observed:` / `overdue:`), else the quiet window (`debounce`) — skipped
    only for an own load's first parse; the rotary pose's settle; an
    unload under way. No deadline: a reason holds while its condition does.
    Pure."""
    out: List[str] = []
    if unloading:
        out.append("unloading")
    if not skip_quiet:
        if busy:
            out.extend(busy)
        elif not quiet:
            out.append("debounce")
    if not interp_idle:
        out.append("running")
    elif current_vel:
        out.append("moving")
    if not rotary_settled:
        out.append("settle:rotary")
    return out


def preview_file_edge_action(file_changed, reparse_pending, refresh_running, inflight,
                             active_file, cur_mtime, failed_hold=False):
    """What the poll loop's file/reparse edge does this tick (pure).

    Returns "schedule" (start a parse now), "cancel:file" (the running
    parse is for another file or mtime — supersede it), "cancel:reparse"
    (an operator Reparse arrived during a parse — supersede it), or None
    (nothing to do: no edge, or the running parse IS this file+mtime and
    must be left to finish).

    The last case is the 2026-09-05 live catch: `file_changed` stays true
    until the parse PUBLISHES (last_file/last_mtime move at publish), so a
    branch that cancelled whenever a parse was running killed every load
    parse ~33 ms after its spawn, forever — the first supersede wave never
    delivered a preview on the acceptance run."""
    if not active_file:
        return None
    if failed_hold:
        # M1 (MT583-02 / R584 rest A): a failed attempt of this program at
        # this file time still stands on the LIVE inputs — the file edge is
        # no new attempt (one failure, one attempt); an operator Reparse
        # (reparse_pending) still asks
        file_changed = False
    if not (file_changed or reparse_pending):
        return None
    if not refresh_running:
        return "schedule"
    inf = inflight or {}
    same = inf.get("file") == active_file and inf.get("mtime") == cur_mtime
    if file_changed and not same:
        return "cancel:file"
    if reparse_pending and not file_changed:
        return "cancel:reparse"
    return None

def inflight_stale_reason(inflight, rotary_abc, rotary_prev, kins_type, kins_frame,
                          wcs_flat, wcs_prev, live_start=None):
    """Does an edge raised DURING a running parse stale that parse?
    (cancel-and-restart, 2026-09-05.) `inflight` is bulk_pipeline's input
    snapshot of the running parse — {"rotary_seed", "kins_seed",
    "wcs_off"} in the published seeds' shapes — and the live arguments are
    the same samples the post-publish drift edges use. Same rules, same
    order, same settle guards as those edges: rotary drift only once the
    pose held still across two checks, WCS-offset drift only once the
    table held still (a multi-G10 Zero All restarts once), kins type/frame
    as a discrete step. TLO drift is NOT evaluated in flight (it cannot
    come from the zeroing workflow; the post-publish edge still catches
    it) — but the START tool state is (VP-I20): a G43 by hand while the
    parse runs left its seed (`tlo_seed`, start_tlo_seed's shape) behind,
    compared with `live_start` like the idle edge (start_offset_changed).
    Returns the reason string or None; an absent snapshot makes no
    claim. Pure."""
    if not inflight:
        return None
    if live_start is not None and inflight.get("tlo_seed") is not None \
            and start_offset_changed(inflight["tlo_seed"], live_start):
        return "tool_offset"
    r = evaluate_rotary_drift(inflight.get("rotary_seed"), rotary_abc)
    if r and rotary_drift_settled(rotary_prev, rotary_abc):
        return r
    k = evaluate_kins_drift(inflight.get("kins_seed"), kins_type, kins_frame)
    if k:
        return k
    w = evaluate_wcs_offset_drift(inflight.get("wcs_off"), wcs_flat)
    if w and wcs_flat is not None and wcs_flat == wcs_prev:
        return w
    return None

def inflight_doomed_reason(inflight, rotary_abc, eps=0.01):
    """Has the ROTARY pose already left the running parse's seed? (2026-09-12)

    Evaluated EVERY tick with NO settle guard, unlike inflight_stale_reason:
    a parse whose rotary seed no longer matches the live pose is wrong
    whatever happens next, so the cancel need not wait for the jog to end
    (it used to run — a full core plus gzip — through the whole jog and be
    cancelled 2–4 s after the pose came to rest). Only the RESTART waits for
    the pose to settle (rotary_hold_settled). Linear motion never dooms a
    parse: the payload does not depend on where X/Y/Z sit. Returns
    "rotary:<letters>" or None; an absent snapshot or absent live data makes
    no claim. A PINNED parse (the mid-run tool-table edge) is never doomed:
    its seed is the published start state on purpose — mid-run the live
    pose is the program's own. Pure."""
    if not inflight or inflight.get("pinned"):
        return None
    return evaluate_rotary_drift(inflight.get("rotary_seed"), rotary_abc, eps=eps)

def pinned_parse_outlived(inflight, interp_idle):
    """Has the run a PINNED parse was made for ended? (operator 2026-10-20)

    The mid-run tool-table edge re-parses for the run going on; a run that
    ends before that parse publishes — a limit refusal right after the
    measurement, an abort, M2 — leaves it computing a preview for no run
    (14 s on the operator's program, the machine stopped 1.7 s after it began),
    and the idle edges re-parse after it from the machine's state now: the
    table it measured and the start it left. Cancel it; those edges decide,
    one parse. The interpreter idle is the end: a paused run is not idle.
    Returns "run_ended" or None. Pure."""
    if not inflight or not inflight.get("pinned"):
        return None
    return "run_ended" if interp_idle else None

def rotary_hold_update(hold, rotary_abc, now, eps=0.01):
    """How long has the live rotary pose held still? `hold` is
    {"abc": [...], "since": t} or None. Returns the SAME hold while the pose
    stays within eps of it, a fresh hold stamped `now` when the pose moved
    (or none existed). No rotary data → None (rotary_hold_settled treats
    that as "nothing can move"). Pure."""
    if not rotary_abc:
        return None
    prev = (hold or {}).get("abc")
    if prev and len(prev) == len(rotary_abc) and all(
            abs(a - b) <= eps for a, b in zip(prev, rotary_abc)):
        return hold
    return {"abc": list(rotary_abc), "since": now}

def rotary_hold_settled(hold, rotary_abc, now, min_s=1.0):
    """May a (re)parse start now? The rotary pose must have held still for
    min_s (a parse spawned mid-jog is doomed on the next tick — see
    inflight_doomed_reason). A config with no rotary data is always settled;
    a config WITH rotary data and no hold yet is NOT (no silent go). Pure."""
    if not rotary_abc:
        return True
    if not hold:
        return False
    return (now - hold.get("since", now)) >= min_s

def rotary_drift_settled(prev_abc, rotary_abc, eps=0.01):
    """Is the live rotary pose STATIONARY between two consecutive drift
    checks? The drift edge must never fire mid-jog: interp is IDLE while
    jogging, so without this guard every 2 s check reparses against a pose
    that is still moving and the preview visibly chases the jog in laggy
    snaps (operator-caught on the trsrn A axis). The caller passes the
    PREVIOUS check's live sample; only a pose unchanged (<= eps per axis)
    across the full debounce interval may trigger a reparse.

    Returns False when either sample is absent or malformed — a pose we
    cannot prove settled is not settled (no silent go). Pure."""
    if not prev_abc or not rotary_abc or len(prev_abc) != len(rotary_abc):
        return False
    for a, b in zip(prev_abc, rotary_abc):
        if a is None or b is None:
            return False
        if abs(float(a) - float(b)) > eps:
            return False
    return True


def evaluate_tlo_drift(meta, cur_mtime, tool_number, eps=1e-4,
                       table_rows=None, table_only=False):
    """Has the tool-length picture moved since the preview was parsed? (W2 P4)

    The per-line limit validator bakes the PARSE-TIME tool table into its
    flags; a toolsetter re-measure afterwards leaves them stale (live
    defect: 11,532 false Z-max flags after tool_touch_off re-measured
    156.56 → 56.63 mm). Drift signals, first hit wins:

    - "table_mtime": the tool-table FILE changed since the parse snapshot
      (G10 L1 writes through to disk) — the broad signal, catches every
      tool.
    - "tool_loaded": a different tool is in the spindle than at parse time
      (`meta["loaded_tool"]`) — the interpreter's spindle pocket, which a
      `G43` without H reads.
    - "table_row": a parse row for ANY tool the program touches differs
      from the live table's Z for that id (schema 8: the per-segment TLO
      the sim poses with comes from the parse-time rows, so a re-measure
      of a NOT-loaded program tool stales the pose too). `table_rows`
      = [(id, zoffset), ...] from STAT.tool_table; None = skip (legacy).

    The APPLIED offset is no signal (operator 2026-09-30: after every run
    that measured its tool, the program's own G43 with the new length
    re-parsed the whole program a second time — "between those two parses
    nothing happens"). The parse's interpreter starts with no offset and
    takes the program's G43 / G49 from the table; the client applies the
    live offset to the segments before the program's first TLO row
    (tloEvents.ts). Parses that differ only in the applied offset give the
    same payload byte for byte (native_pinned_probe
    `the_applied_offset_never_reaches_the_payload`).

    `table_only` (the mid-run edge, operator 2026-09-29): only the TABLE
    signals — `table_mtime` and `table_row`. Mid-run the loaded tool is the
    PROGRAM's own state (its M6), never a drift of the start state the
    payload was seeded with.

    `meta` is the worker's parse-time snapshot {"table_mtime": float|None,
    "tlos": [[tool, xo, yo, zo(, diameter)], ...], "loaded_tool": int}.
    Returns the reason string or None. The CALLER owns idle-gating and
    debounce. Pure.
    """
    if not meta:
        return None
    m0 = meta.get("table_mtime")
    if m0 is not None and cur_mtime is not None and cur_mtime != m0:
        return "table_mtime"
    if not table_only:
        loaded_then = meta.get("loaded_tool")
        if (loaded_then is not None and tool_number is not None
                and int(loaded_then) != int(tool_number)):
            return "tool_loaded"
    if table_rows:
        live = {}
        for tid, z in table_rows:
            try:
                live.setdefault(int(tid), float(z))
            except (TypeError, ValueError):
                continue
        for row in meta.get("tlos") or []:
            if not row:
                continue
            lz = live.get(int(row[0]))
            if lz is not None and abs(float(row[3]) - lz) > eps:
                return "table_row"
    return None


#: Var-file numbered-parameter bases for the nine fixtures (G54 … G59.3):
#: axis offsets at base+1..+9, rotation at base+10. MACHINE units on disk
#: (settled by experiment — see gateway._build_wcs_rotation_patches).
WCS_VAR_BASES = (5220, 5240, 5260, 5280, 5300, 5320, 5340, 5360, 5380)


def read_var_wcs_rows(path):
    """WCS fixture rows from a LinuxCNC var file.

    Returns {g5x_index: ([9 axis offsets], rotation_deg)} for indices 1..9,
    absent params read as 0.0 (LinuxCNC's own default for unset numbered
    parameters). The parse worker reads the TEMP var file it just patched
    with the live table, so these are the fixture values the machine
    actually holds at parse time — the comparison baseline that exposes a
    program REWRITING its fixtures (G10 L2 mid-program, the normal TWP
    path). Unreadable file -> {} (the caller must treat that as "cannot
    tell", never as "not rewritten"). Pure aside from the read."""
    params = {}
    try:
        with open(path, "r") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        params[int(parts[0])] = float(parts[1])
                    except ValueError:
                        continue
    except OSError:
        return {}
    rows = {}
    for i, base in enumerate(WCS_VAR_BASES):
        rows[i + 1] = ([params.get(base + 1 + j, 0.0) for j in range(9)],
                       params.get(base + 10, 0.0))
    return rows


#: RS274 is whitespace-insensitive ("spaces and tabs are allowed anywhere on a
#: line and do not change its meaning") and word order is free: the scans
#: read WORDS (nc_block_norm since Codex R106), never a spaced, ordered phrase
#: — a `\b`-anchored `G\s*10 ... L ... P` missed `N10G10L2P1X5`, `G10 P1 L2`
#: and every `P#100` form, and a word regex missed `G9.99999` (G10) and read
#: `L1.99999` as L1.
_NAMED_PARAM_RE = re.compile(r"#<[^>]*>")


#: Candidate lines for position_write_lines: a settings or store word.
#: LinuxCNC reads `G1 0` as G10 (spaces count nowhere): the candidate
#: allows them; the decision is taken on the line without whitespace.
#: A literal reads as G10 / G28 / G30 / G52 / G92 within 1e-4 (read_g), so
#: its integer part is the code's or the one below (`G91.99999` is G92,
#: natively — Codex R106's near forms; TestNearLiterals proves it).
#: A value that is no literal starts with `[`, `#` or a function (`ABS[92]`).
#: Any run of signs may precede it — read_real_value reads a sign before a
#: value that is no number as a unary sign, recursively: `G-[-10]` is G10,
#: `G--28.1` is G28.1 (natively, Codex R107 VP-I64; a literal's own last
#: sign is the number's).
_POSWRITE_CANDIDATE_RE = re.compile(
    r"G[\s+-]*[\s0]*(?:1\s*0|9\s*2|5\s*2|2\s*8|3\s*0|9\s*\.|9\s*1\s*\.|5\s*1\s*\.|2\s*7\s*\.|2\s*9\s*\.|[\[#]"
    r"|[A-Z][A-Z\s]*\[)", re.I)
#: The same for a G10 (wcs_rewrite_targets): `10`, `9.99999`, or no literal.
_G10_CANDIDATE_RE = re.compile(r"G[\s+-]*[\s0]*(?:1\s*0|9\s*\.|[\[#]|[A-Z][A-Z\s]*\[)", re.I)


# ── ONE reader of a block's words, the interpreter's way (Codex R105 VP-I59,
# VP-I61; interp_read.cc read_items): comments out, whitespace counting
# nowhere, upper case. A word is a letter and a real value
# (read_real_value): a number with an optional sign, `[expr]`, a parameter
# (`#n`, `##n`, `#<name>`), a unary function (`ABS[…]`, `ATAN[…]/[…]`), or a
# sign before any of them; a parameter setting is `#target=value`. The
# scanners asking "does this line say M600 / write #3009 / call o<x>" read
# it here, and every value the text does not settle — or a block the reader
# cannot read — is a possible yes: an empty set of matches is no proof of
# none. Which spellings the interpreter takes is pinned natively
# (test_m600_preview_worker TestNcSpellings), never recalled.
_NC_FUNCS = ("EXISTS", "ACOS", "ASIN", "ATAN", "ROUND", "SQRT", "ABS", "COS", "EXP",
             "FIX", "FUP", "SIN", "TAN", "LN")
_NC_NUMBER_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)")
_NC_NAME_RE = re.compile(r"<[^<>]*>")
_NC_INNER_BRACKET_RE = re.compile(r"\[[^\[\]]*\]")


def nc_norm(raw) -> str:
    """One block as the interpreter reads it: comments out, no whitespace,
    upper case. Pure."""
    return "".join(strip_gcode_comments(raw or "").split()).upper()


def nc_int(v) -> Optional[int]:
    """read_integer_value's rounding: within 1e-4 of an integer, else None
    (the interpreter refuses the block)."""
    n = math.floor(v)
    d = v - n
    if d > 0.9999:
        return int(n) + 1
    return int(n) if d <= 0.0001 else None


def nc_g10(v) -> Optional[int]:
    """read_g's reading: the value ×10 within 1e-3 of an integer (G53.3 =
    533), else None."""
    x = v * 10.0
    n = math.floor(x)
    d = x - n
    if d > 0.999:
        return int(n) + 1
    return int(n) if d <= 0.001 else None


def _nc_value(s, i):
    """(end, number) of the real value at s[i] of a flattened block; the
    number None for a value the text does not settle. ValueError where the
    reading fails."""
    if i >= len(s):
        raise ValueError(i)
    c = s[i]
    if c == "@":
        return i + 1, None
    if c == "#":
        if s.startswith("<>", i + 1):
            return i + 3, None
        return _nc_value(s, i + 1)[0], None
    if c in "+-" and i + 1 < len(s) and not (s[i + 1].isdigit() or s[i + 1] == "."):
        # a unary sign (read_real_value): `--10` is 10, `-+10` is -10
        j, v = _nc_value(s, i + 1)
        return j, (None if v is None else (-v if c == "-" else v))
    if c.isalpha():
        for f in _NC_FUNCS:
            if s.startswith(f + "@", i):
                j = i + len(f) + 1
                if f == "ATAN" and s.startswith("/@", j):
                    j += 2
                return j, None
        raise ValueError(i)
    m = _NC_NUMBER_RE.match(s, i)
    if not m:
        raise ValueError(i)
    return m.end(), float(m.group())


def nc_block_norm(s):
    """The reading of one normalised block (nc_norm): (words, settings,
    oword) — words [(letter, number|None)], the parameter settings' targets
    [number | None (not settled by the text) | "name" (`#<…>`)], oword True
    when the block is an o-word statement (its words are `_flow_of_block`'s).
    None when the block cannot be read. Pure."""
    if s in ("", "%"):
        return [], [], False
    f = _NC_NAME_RE.sub("<>", s)
    while "[" in f:
        g = _NC_INNER_BRACKET_RE.sub("@", f)
        if g == f:
            return None
        f = g
    if "]" in f or "<" in f.replace("<>", "") or ">" in f.replace("<>", ""):
        return None
    i = 1 if f.startswith("/") else 0
    words, sets = [], []
    try:
        while i < len(f):
            c = f[i]
            if c == "O":
                return words, sets, True
            if c == "#":
                if f.startswith("<>", i + 1):
                    j, tgt = i + 3, "name"
                else:
                    j, tgt = _nc_value(f, i + 1)
                if j >= len(f) or f[j] != "=":
                    return None
                i = _nc_value(f, j + 1)[0]
                sets.append(tgt)
            elif "A" <= c <= "Z":
                i, v = _nc_value(f, i + 1)
                words.append((c, v))
            else:
                return None
    except ValueError:
        return None
    return words, sets, False


def nc_block(raw):
    """nc_block_norm of one raw line. Pure."""
    return nc_block_norm(nc_norm(raw))


#: The parameters that read the POSITION (docs/reviews/parity-ef.plan.md E4):
#: #5420–#5428 and the names `_x` … `_w`, `_abs_x` … `_abs_w`, each for its
#: axis (canonical index, "XYZABCUVW").
_POS_READ_NAMES = {**{"_" + c: i for i, c in enumerate("XYZABCUVW")},
                   **{"_ABS_" + c: i for i, c in enumerate("XYZABCUVW")}}


def position_reads_norm(n):
    """The axes one normalised block (nc_norm: comments out — a LOG / DEBUG
    text reads nothing that moves —, no whitespace, upper case) may read
    from the position: a frozenset of canonical axis indices, None = any (a
    parameter number the text does not settle — `#[…]`, `##1`, a function —
    or a `#` the reader cannot read). Every `#` counts, an assignment's
    target too. Pure."""
    if "#" not in n:
        return frozenset()
    out = set()
    i = n.find("#")
    while i >= 0:
        j = i + 1
        if n.startswith("<", j):
            k = n.find(">", j)
            if k < 0:
                return None
            ax = _POS_READ_NAMES.get(n[j + 1:k])
            if ax is not None:
                out.add(ax)
            i = n.find("#", k + 1)
            continue
        try:
            _end, v = _nc_value(n, j)
        except ValueError:
            return None
        p = None if v is None else nc_int(v)
        if p is None:
            return None
        if 5420 <= p <= 5428:
            out.add(p - 5420)
        i = n.find("#", j)
    return frozenset(out)


def position_read_lines(text, env=None):
    """What the MAIN file's lines may read FROM THE POSITION (parity-ef plan
    E4): {1-based line: frozenset of axes | None (any)}. A line counts with
    its own parameters (position_reads_norm) and with the bodies of the
    remapped codes its words trigger (RemapEnv.reads — None for an opaque or
    unreadable body, an M whose value the text does not settle beside a P
    word); a block the reader cannot read that may trigger a remap counts as
    any. Lines that read nothing are left out. The order the lines run in is
    position_write_lines' `mode`. Pure but for the body files env reads."""
    out = {}
    for no, raw in enumerate((text or "").splitlines(), 1):
        n = nc_norm(raw)
        if not n:
            continue
        r = position_reads_norm(n)
        if r is not None and env is not None and env.remaps and env._may_matter(n):
            b = nc_block_norm(n)
            if b is None:
                r = None
            elif not b[2]:
                words = b[0]
                has_p = any(w == "P" for w, _ in words)
                for letter, v in words:
                    ks = env.word_keys(letter, v, has_p)
                    if ks is None:
                        r = None
                        break
                    for k in ks:
                        kr = env.reads(k)
                        if kr is None:
                            r = None
                            break
                        r = r | kr
                    if r is None:
                        break
        if r is None or r:
            out[no] = r
    return out


#: Lines that may hold an o-word or an M98 / M99 — in any spelling of the M
#: word's value (`M[98]`, `M#1`) — after which the main file's lines no
#: longer run in text order: `_flow_of_block` decides on the line read.
_FLOW_CANDIDATE_RE = re.compile(r"[OM]", re.I)


def _text_pos_writes(text):
    """Whether one text's own lines may write a register FROM the position
    (position_write_lines: any target but "explicit"). Pure."""
    wl, _mode = position_write_lines(text)
    return any(t != "explicit" for t in wl.values())


def position_write_lines(text):
    """What the MAIN file's lines may write FROM THE MACHINE'S POSITION, for
    the preview's unknown-position rule (gcode_canon `stale`, Codex R95
    VP-I53): ({1-based line: target}, ordered).

    After a tool change at a position the preview cannot see, an offset, a
    tool offset or a stored position computed from the position is the
    preview's guess for good — an absolute move repairs the program
    coordinate, never such a value. No canon call tells an L2 (explicit
    values) from an L20 (from the position), and an L20 on an inactive
    fixture or a G28.1 makes no call at all, so the text decides. target:
      "explicit"  a settings line whose values do not depend on the position
                  (G10 L1 / L2 and G52 with literal values, G92.1/.2/.3);
      int n       G10 L20 Pn / L2 Pn with an expression — fixture n (1 = G54);
      "active"    the same with P0, no P or a P the text cannot settle;
      "all"       G92, G28.1, G30.1, G10 L10 / L11 (tool table from the
                  position), a dynamic L, an expression in G1 L1 / G52.
    `mode` says what the line numbers a canon sees mean: "ordered" — no
    o-words, no M98/M99: the lines run in text order; "inline" — o-words
    whose every called subroutine is defined in this file: the numbers are
    this file's, but a gap between two of them proves nothing ran (a branch
    not taken, Codex R96 VP-I54); "foreign" — a call into another file (an
    `o<name> call` without its `sub` here), M98, or an o-word it cannot read
    (a name that is no literal — `o+100`, `oABS[-100]` — or a word LinuxCNC
    does not know, Codex R98/R99): a number may be another file's. Both
    questions — is the order lost, and how — take ONE reading per line,
    `_flow_of_block`. Comments are stripped, named parameters and o-word
    names neutralised; a block-delete line counts (it may run). Pure."""
    out = {}
    t = text or ""
    flow = False
    line_no, pos, done = 1, 0, 0
    for m in _POSWRITE_CANDIDATE_RE.finditer(t):
        line_no += t.count("\n", pos, m.start())
        pos = m.start()
        if line_no == done:
            continue
        done = line_no
        ls = t.rfind("\n", 0, pos) + 1
        le = t.find("\n", pos)
        raw = t[ls:(len(t) if le < 0 else le)]
        # the words read the interpreter's way (nc_block_norm, Codex R106: a
        # G word regex missed `GABS[92]` and `G+[92]`); a line it cannot read
        # may be a write
        n = nc_norm(raw)
        b = nc_block_norm(n)
        if b is None:
            out[line_no] = "all"
            continue
        words = b[0]
        expr = "#" in n or "[" in n
        codes = {None if v is None else nc_g10(v) for w, v in words if w == "G"}
        if None in codes:
            out[line_no] = "all"                 # a G word the text cannot settle (Codex R96)
        elif codes & {281, 301, 920}:
            out[line_no] = "all"
        elif codes & {921, 922, 923}:
            out[line_no] = "explicit"
        elif 520 in codes:
            out[line_no] = "all" if expr else "explicit"
        elif 100 in codes:
            lv = [v for w, v in words if w == "L"]
            pv = [v for w, v in words if w == "P"]
            l_no = nc_int(lv[0]) if lv and lv[0] is not None else None
            p_no = nc_int(pv[0]) if pv and pv[0] is not None else None
            if not lv:
                out[line_no] = "explicit"        # no L word: writes nothing (an error)
            elif l_no is None or l_no in (10, 11):
                out[line_no] = "all"             # an L it cannot settle is no proof of none (R97)
            elif l_no in (1, 2) and not expr:
                out[line_no] = "explicit"
            elif l_no == 1:
                out[line_no] = "all"
            elif l_no in (2, 20):
                out[line_no] = "all" if pv and p_no is None else (p_no if p_no else "active")
            else:
                out[line_no] = "all"
    # ONE reading decides both whether the order is lost and how
    # (`_flow_of_block`, the interpreter's): a line it cannot read is never
    # "no o-word" (Codex R99: `o+100 call` passed the old early filter).
    last = -1
    for m in _FLOW_CANDIDATE_RE.finditer(t):
        ls = t.rfind("\n", 0, m.start()) + 1
        if ls == last:
            continue
        last = ls
        le = t.find("\n", m.start())
        if _flow_of_block(t[ls:(len(t) if le < 0 else le)])[0] != "none":
            flow = True
            break
    if not flow:
        return out, "ordered"
    # "inline" only when every o-word is read and every call's subroutine is
    # defined here; anything it cannot read, or an M98, is "foreign" (an
    # empty set of calls it could read is no proof of none, Codex R98).
    defined, called = set(), set()
    for raw in t.splitlines():
        kind, name = _flow_of_block(raw)
        if kind == "foreign":
            return out, "foreign"
        if kind == "sub":
            defined.add(name)
        elif kind == "call":
            called.add(name)
    return out, ("foreign" if called - defined else "inline")


def _flow_of_block(raw):
    """What one line of G-code says about the order lines run in, read the
    interpreter's way (interp_read.cc read_items): comments out, whitespace
    counting nowhere (`o<touch> c a l l` is a call, Codex R98), and an o-word
    is the statement at the block's START, after an optional block delete
    and line number — so `ROUND`, `MOD`, `OR` in an expression and an O
    inside a name are none. (kind, name): "none"; "local" (a loop, a branch,
    a return, M99); "sub" / "call" with the literal name; "foreign" — an
    M98, or an o-word whose name is no literal `<name>` or digit string (a
    sign, a function, an expression, a decimal: `o+100`, `oABS[-100]`,
    `o[100]`, `o100.0`, Codex R99) or whose word LinuxCNC does not know."""
    return _flow_of_norm(nc_norm(raw))


def _flow_of_norm(n):
    """_flow_of_block on a block nc_norm read. An M word is read by
    nc_block_norm: M98 in any spelling is a call into another file, and so
    is an M word whose value the text does not settle (`M[98]`, `M#1`) or a
    block with an M the reader cannot read (Codex R105 VP-I61)."""
    s = _NAMED_PARAM_RE.sub("#0", n)
    m = _OWORD_BLOCK_RE.match(s)
    if m:
        w = _OWORD_NAME_KW_RE.match(s, m.end())
        if not w or w.group(2) not in _OWORD_KEYWORDS:
            return "foreign", None
        kw = w.group(2)
        return ("sub" if kw == "SUB" else "call" if kw == "CALL" else "local"), w.group(1)
    if "M" in n:
        b = nc_block_norm(n)
        if b is None:
            return "foreign", None
        ms = [v for letter, v in b[0] if letter == "M"]
        if any(v is None or nc_int(v) == 98 for v in ms):
            return "foreign", None
        if any(nc_int(v) == 99 for v in ms):
            return "local", None
    return "none", None


#: The o-word statement at a block's start (after `/` and an N word), its
#: literal name and keyword (`<TOUCH>CALL`, `100IF`), and the keywords
#: LinuxCNC knows (O-codes, 2.9).
_OWORD_BLOCK_RE = re.compile(r"/?(?:N\d*(?:\.\d*)?)?O")
_OWORD_NAME_KW_RE = re.compile(r"(<[^>]*>|\d+)([A-Z]+)")
_OWORD_KEYWORDS = frozenset(("SUB", "ENDSUB", "RETURN", "CALL", "DO", "WHILE", "ENDWHILE", "IF", "ELSEIF",
                             "ELSE", "ENDIF", "BREAK", "CONTINUE", "REPEAT", "ENDREPEAT"))


def wcs_rewrite_targets(text):
    """Fixtures the PROGRAM TEXT writes: (explicit_indices, writes_active).

    The value comparison in `wcs_event_rewritten` cannot see a G10 L2 that
    writes the SAME numbers the var file already holds — and a program that
    re-asserts its own offsets every run (the corpus does exactly this) then
    looks operator-owned, so the client re-adds the LIVE row and a touch-off
    between parse and display moves the preview somewhere the machine will
    never go. The source text settles it: a fixture the program writes is
    program-owned whatever the numbers say.

    `P0` means "the active fixture", which is not statically knowable, so it
    returns writes_active=True and the caller must treat EVERY epoch as
    rewritten — cannot tell degrades to the snapshot, never to the live row.
    The same degradation applies to anything the text cannot settle: a
    dynamic P or L word (`P#100`, `L[#5]`), or a G10 with no P at all.
    Scope: the caller hands in the MAIN file only — a G10 inside a called
    sub is invisible here (differing values are still caught by the value
    comparison). Pure; comments stripped first so a commented-out G10 does
    not count."""
    explicit, active = set(), False
    for raw in (text or "").splitlines():
        if not _G10_CANDIDATE_RE.search(strip_gcode_comments(raw)):
            continue
        # read the interpreter's way (nc_block_norm, Codex R106): G9.99999 is
        # G10, L1.99999 is L2, L+2 is L2 — a regex took the first for none
        # and the second for L1
        n = nc_norm(raw)
        if "G" not in n:
            continue
        b = nc_block_norm(n)
        if b is None:
            active = True            # a block it cannot read: cannot tell
            continue
        words = b[0]
        gs = [v for w, v in words if w == "G"]
        if not any(v is None or nc_g10(v) == 100 for v in gs):
            continue
        ls = [v for w, v in words if w == "L"]
        if not ls:
            continue                 # a G10 with no L word writes nothing
        lv = ls[0]
        if lv is None or nc_int(lv) is None or any(v is None for v in gs):
            active = True            # dynamic L or G: cannot tell -> snapshot
            continue
        if nc_int(lv) not in (2, 20):
            continue                 # L1 tool table, L10/L11 tool offsets
        ps = [v for w, v in words if w == "P"]
        pv = ps[0] if ps else None
        if pv is None or nc_int(pv) is None:
            active = True            # missing/dynamic P: cannot tell
            continue
        p = nc_int(pv)
        if p == 0:
            active = True
        else:
            explicit.add(p)
    return explicit, active


def wcs_event_rewritten(basis, g5x_index, var_rows, epoch0_g92, unit_scale,
                        eps=1e-3):
    """Did the PROGRAM write this epoch's offsets, rather than the operator?

    Compares the epoch's captured basis against the parse-time var-file row
    for its fixture (g5x axes + rotation — what G10 L2 writes), plus the
    epoch's g92 against EPOCH 0's g92 (a mid-program G92 change; the var
    file can't referee g92 — it is not patched with live values). True
    means the client must re-add the PARSE snapshot for this epoch's
    segments: the live table row is not authoritative for a fixture the
    program overwrites at run time. Empty var_rows (unreadable file) ->
    True — "cannot tell" must degrade to the snapshot, never to trusting
    a table we could not read. Pure."""
    if not var_rows or g5x_index not in var_rows:
        return True
    g5x_m = _basis_to_machine_units(basis[0], unit_scale)
    var_g5x, var_rot = var_rows[g5x_index]
    if any(abs(a - b) > eps for a, b in zip(g5x_m, var_g5x)):
        return True
    if abs(float(basis[2]) - var_rot) > eps:
        return True
    return any(abs(float(a) - float(b)) > 1e-9
               for a, b in zip(basis[1], epoch0_g92))


#: Canonical 9-slot offset indices holding LENGTHS (X Y Z U V W) — A B C are
#: angles and never scale with the linear unit. (Twin of the parse worker's
#: _LINEAR_OFFSET_SLOTS — needed here for the var-file comparison.)
_LINEAR_SLOTS = frozenset((0, 1, 2, 6, 7, 8))


def _basis_to_machine_units(vals, unit_scale):
    return [v * unit_scale if i in _LINEAR_SLOTS else v
            for i, v in enumerate(vals)]


def _kins_flip_pose(kins_cfg, ktype, frame, tlo, unit_scale, world=None, joints=None):
    """One side of a kins flip: world -> joints (pass `world`) or joints ->
    world (pass `joints`), routed through the family's Python twin with the
    same TLO conventions as the limit checkers (world coords TLO-inclusive;
    trsrn mode 1 folds TLO z into the pivot, mode 2 ignores it by upstream
    design; trt world folds it into `tool_offset`). Returns a 6-list in
    SCALED machine units, or None when this side cannot be evaluated (no
    twin for the family, or a type-2 segment with no governing frame —
    the bare-M430 case, never guessed). Pure."""
    pose = world if world is not None else joints
    if pose is None or (world is not None and joints is not None):
        raise ValueError("_kins_flip_pose: pass exactly one of world / joints")
    family = (kins_cfg or {}).get("type")
    params0 = {k: float(v) for k, v in ((kins_cfg or {}).get("params") or {}).items()}
    tlz = (tlo[2] if tlo is not None else 0.0) * unit_scale
    if family == "xyzacb-trsrn":
        if ktype == 0:
            return list(pose)
        params = dict(params0)
        if ktype == 1:
            params["tool_offset_z"] = tlz
        elif ktype == 2:
            if frame is None:
                return None
            params["pre_rot"] = frame[0]
            params["primary_angle"] = frame[1]
            params["secondary_angle"] = frame[2]
        else:
            return None
        if world is not None:
            return list(trsrn_kins_inverse(world, params, ktype))
        return list(trsrn_kins_forward(pose, params, ktype))
    if family in _TRT_LETTERS:
        world_type = 1 if (kins_cfg or {}).get("identity_first") else 0
        if ktype != world_type:
            return list(pose)
        bc = family == "xyzbc-trt"
        params = params0
        if tlz:
            params = dict(params0)
            params["tool_offset"] = tlz
        if world is not None:
            j5 = trt_kins_inverse(world, params, bc=bc)
            # required-coordinates order back to the canonical 6-slot layout
            return ([j5[0], j5[1], j5[2], 0.0, j5[3], j5[4]] if bc
                    else [j5[0], j5[1], j5[2], j5[3], 0.0, j5[4]])
        j5 = ([pose[0], pose[1], pose[2], pose[4], pose[5]] if bc
              else [pose[0], pose[1], pose[2], pose[3], pose[5]])
        return list(trt_kins_forward(j5, params, bc=bc))
    return None


def insert_flip_relabels(feed, rapid, kins_events, kins_frames, wcs_events,
                         kins_cfg, unit_scale=1.0, ustart_seqs=frozenset(),
                         start_type=0, start_frame=None, offset_seqs=frozenset()):
    """Insert the RELABELED start vertex at every kins or WCS-epoch flip.

    KINS flips (the W8 phantom-jump defect): a switchkins flip swaps the
    world<->joint mapping at a stationary pose — joints hold (G53.6
    capture: servo dither) while world coords jump. The offline interpreter
    has no motion controller so its position is never resynced — the
    canon's first post-flip segment therefore STARTS at the pre-flip
    position, bundling [frame relabel + the real entry move] into one
    segment ~931 units long on the recorded probe. Interpolating it is
    wrong in BOTH directions: phantom travel where the machine relabels,
    and the real entry move (the G53.3 rotary swing) swept along a path
    the machine never takes. The relabeled position is computed through
    the family twins: joints of the pre-flip endpoint under the OLD side,
    forward under the NEW side.

    WCS-EPOCH flips (the metre-off TWP preview, review P2): a fixture
    switch or G10 L2 rewrite changes which basis the extraction subtracts
    from subsequent endpoints (canon.wcs_events). The machine does NOT
    move at the switch, so the relabeled position is the following
    segment's own canon start verbatim (W2 P2: the interpreter's `lo`, not
    the previous tuple's end — canon-suppressed moves land only in the
    former) — but the vertex must EXIST so that pose gets re-expressed in
    the new epoch's frame on the wire, giving the drawn section, the scrub
    lerp, and the sweep a same-frame start for the following real move.
    No twins involved.

    TOOL-OFFSET flips (2026-10-07, operator: haus.ngc L18 `G43 Z15. H13`
    took 0 s and was swept at its end only): a G43 / G49 / G43.1 moves
    nothing either — the canon re-expresses its `lo` in the new offset's
    frame (gcode_canon.tool_offset) and records the next move from there, so
    the relabel is that move's canon start verbatim, like an epoch flip.
    `offset_seqs` = RAW canon seqs of those events (the last emitted seq):
    EVERY event relabels, whatever its value, so the payload's structure
    never depends on the start offset (the VP-I20 verify compares parses at
    two starts — a value test inserted a vertex at 10.005 and none at 10).

    Either way the inserted vertex is a zero-length rapid: the segment
    INTO it is the relabel (flagged via the returned seq set -> wire
    `brk` -> never drawn/swept/timed), the segment OUT of it is the real
    move with its true start (the next tuple's canon `start` is patched,
    so distance/time stats and the joint-side limit subdivision follow
    the real path too). A combined kins+epoch flip (TWP G53.x switches
    fixture and kins back-to-back) gets ONE vertex: twin-relabeled pose,
    new epoch.

    `feed`/`rapid` are the canon tuple lists; all OUTPUT seqs are DOUBLED
    (2*orig; inserted vertices take odd seqs 2*next-1) so an inserted
    vertex can sit between two previously-adjacent seqs — kins events,
    frames, and wcs events are returned re-keyed the same way, which
    preserves every strict seq comparison downstream (client and server
    both resolve markers with `event_seq < seq`).

    `ustart_seqs` = RAW canon seqs of unknown-start (zero-length) tuples
    (W3 P1/P2): the k=0 seed correction skips such a first tuple — its
    start is a synthetic copy of its end, and relabeling it would turn a
    zero-length vertex into a phantom segment.

    A relabel re-expresses a POSITION, so it must be CARRIED FORWARD: every
    axis the following blocks leave uncommanded keeps the pre-flip value in
    the un-resynced interpreter, and correcting only the post-flip segment's
    start manufactures motion the moment that segment holds an axis. See the
    carry block below. Relabel invariant, enforced by construction: a relabel
    may neither create nor destroy motion — an axis whose RAW segment delta is
    zero has a zero delta afterwards too.

    Returns (feed2, rapid2, events2, frames2, wcs_events2, relabel_seqs,
    unresolved, carry_spans): `relabel_seqs` = doubled seqs of the inserted
    vertices; `unresolved` counts kins flips this family/frame data could NOT
    evaluate — those keep the raw (wrong) segment and drop the carry, and the
    caller must ship the count rather than pretend the track is clean;
    `carry_spans` counts tuples whose shipped geometry the carry moved, which
    the caller ships too: canon-endpoint replay cannot tell "axis held" from
    "axis commanded to exactly the stale value", so the reach of every carry
    is reported rather than assumed. Pure.
    """
    feed = [list(t) for t in feed]
    rapid = [list(t) for t in rapid]
    events2 = [(e[0] * 2, e[1]) for e in kins_events]
    frames2 = [(f[0] * 2,) + tuple(f[1:]) for f in kins_frames]
    wcs_events2 = [(w[0] * 2,) + tuple(w[1:]) for w in wcs_events]
    for t in feed:
        t[5] *= 2
    for t in rapid:
        t[4] *= 2
    if (not kins_events and len(wcs_events) < 2 and not offset_seqs) \
            or (not feed and not rapid):
        return feed, rapid, events2, frames2, wcs_events2, set(), 0, 0

    # Execution-ordered view: (seq2, stream_list, index). Both lists are
    # seq-ascending (canon appends in execution order), so a plain merge
    # by seq reconstructs program order — same convention as the client.
    merged = sorted(
        [(t[5], feed, i) for i, t in enumerate(feed)]
        + [(t[4], rapid, i) for i, t in enumerate(rapid)])
    seqs2 = [m[0] for m in merged]
    types = kins_type_flags(seqs2, events2)
    fidx = kins_frame_indices(seqs2, frames2)
    eidx = kins_frame_indices(seqs2, wcs_events2)
    frames_vals = [tuple(f[1:]) for f in frames2]

    relabel_seqs = set()
    inserts = []  # (position-in-rapid, tuple) collected, applied afterwards
    unresolved = 0

    # ---- the relabel CARRY (the post-g69 phantom, 2026-08-29) --------------
    # A relabel re-expresses a POSITION, and the offline interpreter is never
    # resynced — so every axis the following blocks do not command keeps the
    # PRE-flip value for as long as it stays uncommanded. Patching only the
    # post-flip segment's start (what this function used to do) therefore
    # manufactures motion the moment that segment holds an axis: the trailing
    # `g0 a0` of a g69 tail is start==end, and moving only its start invented
    # 897 mm of travel. The k=0 branch already knew this hazard ("relabeling
    # it would turn a zero-length vertex into a phantom segment"); the k-loop
    # did not.
    #
    # So the correction is carried forward per axis until that axis is
    # re-commanded:
    #   corr[i]   raw -> true, in CANON units (a displacement: world/unit_scale,
    #             so it is invariant to any per-tuple TLO difference)
    #   live[i]   the correction still applies
    #   anchor[i] the RAW WORLD value when it was established. Retirement
    #             compares against this FIXED anchor, never a running
    #             position, so a later re-command to the same number cannot
    #             resurrect a retired axis.
    # Retirement is evaluated on the start AND on the end, against the same
    # anchor, which is what makes the relabel invariant hold by construction:
    # an axis with a zero raw delta gets the same treatment at both ends.
    corr = [0.0] * 6
    live = [False] * 6
    anchor = [0.0] * 6
    carry_spans = 0          # tuples whose shipped geometry the carry moved
    _EPS = 1e-9

    def _world(coords, tlo):
        out = [0.0] * 6
        for i in range(6):
            v = float(coords[i])
            if i < 3:
                v = (v + (tlo[i] if tlo is not None else 0.0)) * unit_scale
            out[i] = v
        return out

    def _retire(coords, tlo):
        """Drop the carry for every axis that has left its anchor."""
        w = _world(coords, tlo)
        for i in range(6):
            if live[i] and abs(w[i] - anchor[i]) > _EPS:
                live[i] = False

    def _apply(coords):
        if not any(live):
            return list(coords), False
        out = list(coords)
        moved = False
        for i in range(6):
            if live[i]:
                out[i] = float(coords[i]) + corr[i]
                moved = True
        return out, moved

    # k=0 seed correction (W3 P2 — the 962 mm phantom): markers that fire
    # BEFORE the first recorded segment produce no k-loop flip (types[] and
    # fidx[] are uniform from index 0), yet merged[0]'s canon start is still
    # expressed in the STARTUP labeling (type 0, no frame — the
    # initcode-seeded pose). On the TWP capture that allocated a ~962 mm /
    # ~4.8 s phantom to the first scrub segment and polluted the stats and
    # the joint-side limit subdivision. Re-express the start through the
    # twins exactly like the k-loop and PATCH in place — no vertex
    # insertion: the wire ships endpoints only, so this corrects time/dist/
    # limit subdivision without touching geometry. Skipped for an
    # unknown-start first tuple (start is a synthetic copy of its end —
    # relabeling it would fabricate a segment out of a zero-length vertex).
    # The FROM side of the k=0 correction is the PARSE-TIME LIVE labeling
    # (start_type/start_frame — the fifth freshness input), not a
    # hardcoded 0: the initcode pose comes from actual_position, which is
    # expressed under whatever kins the machine is parked in. Pre-seed
    # code assumed startup type 0 — correct only while the parse itself
    # assumed it. A seeded parse whose first segment carries the seed
    # labeling converts FROM==TO (identity, no patch), exactly right.
    _sfr = tuple(start_frame) if start_frame is not None else None
    ustart2 = {s * 2 for s in ustart_seqs}
    _fr0 = frames_vals[fidx[0]] if merged and fidx[0] is not None else None

    offset_raw = frozenset(offset_seqs)
    for k in range(len(merged)):
        seq_n, lst_n, i_n = merged[k]
        nxt = lst_n[i_n]
        nxt_start = nxt[1]
        nxt_end = nxt[2]
        tlo_n = nxt[4] if lst_n is feed else nxt[3]
        # a G43 / G49 between the previous tuple and this one (its event seq
        # is the previous tuple's raw seq — seqs are doubled here)
        # — not in front of an unknown start: no pose there to re-express
        tlo_flip = k > 0 and (merged[k - 1][0] // 2) in offset_raw and seq_n not in ustart2

        if k == 0:
            # k=0 is a PATCH IN PLACE, never an insertion: the wire ships
            # endpoints only, so re-expressing the very first start corrects
            # time/distance/limit subdivision without inventing geometry.
            kins_flip = ((types[0] != start_type or _fr0 != _sfr)
                         and seq_n not in ustart2)
            flip = kins_flip
            fr_p, fr_n = _sfr, _fr0
            type_p = start_type
        else:
            kins_flip = types[k] != types[k - 1] or fidx[k] != fidx[k - 1]
            flip = kins_flip or eidx[k] != eidx[k - 1] or tlo_flip
            fr_p = frames_vals[fidx[k - 1]] if fidx[k - 1] is not None else None
            fr_n = frames_vals[fidx[k]] if fidx[k] is not None else None
            type_p = types[k - 1]

        # Retire first, so an axis this tuple has already left cannot be
        # corrected, then carry what survives into the start.
        _retire(nxt_start, tlo_n)
        start_c, start_moved = _apply(nxt_start)

        end = None
        if flip and kins_flip:
            # The FROM side is the TRUE pre-flip pose — raw PLUS any live
            # carry — so a relabel that follows another relabel composes.
            w0 = _world(start_c, tlo_n)
            j = _kins_flip_pose(kins_cfg, type_p, fr_p, tlo_n, unit_scale,
                                world=w0)
            w1 = None if j is None else \
                _kins_flip_pose(kins_cfg, types[k], fr_n, tlo_n, unit_scale,
                                joints=j)
            if w1 is None:
                # Never guess: drop the carry entirely and let the caller
                # ship the count rather than pretend the track is clean.
                unresolved += 1
                corr[:] = [0.0] * 6
                live[:] = [False] * 6
                continue
            end = list(nxt_start)
            for i in range(3):
                end[i] = w1[i] / unit_scale - (tlo_n[i] if tlo_n is not None else 0.0)
            for i in range(3, 6):
                end[i] = w1[i]
            # Establish the carry: raw -> true, anchored at the raw pose it
            # was computed from.
            _raw_w = _world(nxt_start, tlo_n)
            for i in range(6):
                corr[i] = end[i] - float(nxt_start[i])
                anchor[i] = _raw_w[i]
                live[i] = abs(corr[i]) > _EPS
            start_c = list(end)
        elif flip:
            # Epoch or tool-offset flip: the machine holds still at a fixture
            # switch or a G43 / G49, so the relabel is the post-flip start
            # verbatim (carry included); only its epoch or offset differs.
            end = list(start_c)
        elif not any(live):
            continue          # nothing to relabel and nothing to carry

        # The tuple's own motion retires whatever it commands; an axis with a
        # zero raw delta keeps the same live state at both ends, so a relabel
        # can never create or destroy motion.
        _retire(nxt_end, tlo_n)
        end_c, end_moved = _apply(nxt_end)

        if start_moved or end_moved:
            carry_spans += 1

        if not flip:
            # Carry-only tuple: no vertex, no relabel — just the corrected
            # geometry.
            lst_n[i_n] = list(nxt)
            lst_n[i_n][1] = tuple(start_c)
            lst_n[i_n][2] = tuple(end_c)
            continue

        if k == 0:
            if max(abs(start_c[i] - float(nxt_start[i]))
                   for i in range(6)) >= _EPS:
                lst_n[i_n] = list(nxt)
                lst_n[i_n][1] = tuple(start_c)
                lst_n[i_n][2] = tuple(end_c)
            continue

        if kins_flip and eidx[k] == eidx[k - 1] and \
                max(abs(start_c[i] - float(nxt_start[i]))
                    for i in range(6)) < _EPS:
            continue  # relabel lands where the segment already starts
        end = tuple(start_c)
        # The relabel vertex is seeded from the TRUE canon start of the first
        # post-flip segment (W2 P2): the interpreter's own `lo` tracks through
        # moves the canon SUPPRESSES (a G43 shift, a deduped first move), which
        # the previous tuple's END never sees. nxt's start coords were TLO-peeled
        # with nxt's OWN tlo, so that same tlo un-peels them (and parameterizes
        # BOTH twin sides: the TLO fold makes the recovered joints invariant to
        # which consistent tlo is used, while mixing prev's tlo into nxt's coords
        # would shift the physical pose by any G43 delta at the boundary).
        rl_seq = seq_n - 1
        # Zero-length rapid AT the relabeled pose; the next segment now really
        # STARTS there — and, via the carry, ENDS where it truly ends instead
        # of snapping back to the un-relabeled position (the g69-tail phantom).
        inserts.append((i_n if lst_n is rapid else None,
                        [nxt[0], end, end, tlo_n, rl_seq]))
        lst_n[i_n] = list(nxt)
        lst_n[i_n][1] = end
        lst_n[i_n][2] = tuple(end_c)
        relabel_seqs.add(rl_seq)

    # Apply rapid insertions back-to-front so indices stay valid; flips whose
    # next segment is a FEED still insert into rapid, positioned by seq.
    for at, tup in sorted(inserts, key=lambda x: x[1][4], reverse=True):
        if at is not None:
            rapid.insert(at, tup)
        else:
            pos = 0
            while pos < len(rapid) and rapid[pos][4] < tup[4]:
                pos += 1
            rapid.insert(pos, tup)
    return ([tuple(t) for t in feed], [tuple(t) for t in rapid],
            events2, frames2, wcs_events2, relabel_seqs, unresolved,
            carry_spans)


def trt_kins_forward(joints, params, bc=False):
    """xyzac/xyzbc-trt world kinematics, forward (joints -> world).

    Python twin of the TS mirror in lcnc-webui/src/viewer/kins.ts — BOTH
    are line-for-line mirrors of LinuxCNC v2.9.4 trtfuncs.c
    (xyzac/xyzbcKinematicsForward) and BOTH are pinned by the one fixture
    set scripts/gen_kins_fixtures.py generates from the compiled C oracle
    (scripts/kins_oracle/). Never edit one mirror without the other — the
    shared fixtures make divergence a red test.

    `joints` is the 5-tuple in required-coordinates order (X Y Z A C for
    xyzac, X Y Z B C for xyzbc). `params` maps the kins HAL pin names
    (x_rot_point, y_rot_point, z_rot_point, x_offset, y_offset, z_offset,
    tool_offset; missing keys = 0). Returns [x, y, z, a, b, c].
    Needed at parse time: TCP soft limits must check JOINTS, not program
    words (phase-0 capture: joint X hit -22.4 on a program whose X words
    never left -20..20).
    """
    xr = params.get("x_rot_point", 0.0)
    yr = params.get("y_rot_point", 0.0)
    zr = params.get("z_rot_point", 0.0)
    dx = params.get("x_offset", 0.0)
    dy = params.get("y_offset", 0.0)
    dz = params.get("z_offset", 0.0) + params.get("tool_offset", 0.0)
    jx, jy, jz, jr1, jc = (float(v) for v in joints)
    cc, sc = math.cos(math.radians(jc)), math.sin(math.radians(jc))
    if not bc:
        ca, sa = math.cos(math.radians(jr1)), math.sin(math.radians(jr1))
        return [
            cc * (jx - xr) + sc * ca * (jy - dy - yr)
            + sc * sa * (jz - dz - zr) + sc * dy + xr,
            -sc * (jx - xr) + cc * ca * (jy - dy - yr)
            + cc * sa * (jz - dz - zr) + cc * dy + yr,
            -sa * (jy - dy - yr) + ca * (jz - dz - zr) + dz + zr,
            jr1, 0.0, jc,
        ]
    cb, sb = math.cos(math.radians(jr1)), math.sin(math.radians(jr1))
    return [
        cc * cb * (jx - dx - xr) + sc * (jy - yr)
        - cc * sb * (jz - dz - zr) + cc * dx + xr,
        -sc * cb * (jx - dx - xr) + cc * (jy - yr)
        + sc * sb * (jz - dz - zr) - sc * dx + yr,
        sb * (jx - dx - xr) + cb * (jz - dz - zr) + dz + zr,
        0.0, jr1, jc,
    ]


def trt_kins_inverse(world, params, bc=False):
    """xyzac/xyzbc-trt world kinematics, inverse (world -> joints).

    Twin of trt_kins_forward (see its docstring for the mirror/oracle
    contract). `world` is [x, y, z, a, b, c]; returns the 5-list of
    joints in required-coordinates order.
    """
    xr = params.get("x_rot_point", 0.0)
    yr = params.get("y_rot_point", 0.0)
    zr = params.get("z_rot_point", 0.0)
    dx = params.get("x_offset", 0.0)
    dy = params.get("y_offset", 0.0)
    dz = params.get("z_offset", 0.0) + params.get("tool_offset", 0.0)
    wx, wy, wz = (float(world[i]) for i in range(3))
    r1 = float(world[4] if bc else world[3])
    c = float(world[5])
    cc, sc = math.cos(math.radians(c)), math.sin(math.radians(c))
    if not bc:
        ca, sa = math.cos(math.radians(r1)), math.sin(math.radians(r1))
        px = cc * (wx - xr) - sc * (wy - yr) + xr
        py = (sc * ca * (wx - xr) + cc * ca * (wy - yr)
              - sa * (wz - zr) - ca * dy + sa * dz + dy + yr)
        pz = (sc * sa * (wx - xr) + cc * sa * (wy - yr)
              + ca * (wz - zr) - sa * dy - ca * dz + dz + zr)
    else:
        cb, sb = math.cos(math.radians(r1)), math.sin(math.radians(r1))
        dpx = -cb * dx - sb * dz + dx
        dpz = sb * dx - cb * dz + dz
        px = (cc * cb * (wx - xr) - sc * cb * (wy - yr)
              + sb * (wz - zr) + dpx + xr)
        py = sc * (wx - xr) + cc * (wy - yr) + yr
        pz = (-cc * sb * (wx - xr) + sc * sb * (wy - yr)
              + cb * (wz - zr) + dpz + zr)
    return [px, py, pz, r1, c]


def _trsrn_terms(params, mode, rot_a, rot_b, rot_c):
    """Shared trig/frame terms for the trsrn twins (one place, two callers).

    Mirrors the comp's variable block: in TCP (mode 1) the frame comes from
    the CURRENT rotary values (world a/b/c == joints, rotary passthrough);
    in TOOL (mode 2) from the remap-written pins primary/secondary/pre-rot.
    UNIT ASYMMETRY (upstream remap.py set_p): pre_rot is RADIANS, the
    angles are DEGREES.
    """
    nu = params.get("nut_angle", 0.0)
    sv, cv = math.sin(math.radians(nu)), math.cos(math.radians(nu))
    tc = params.get("pre_rot", 0.0)  # radians
    stc, ctc = math.sin(tc), math.cos(tc)
    sw, cw = math.sin(math.radians(rot_a)), math.cos(math.radians(rot_a))
    if mode == 1:
        ss, cs = math.sin(math.radians(rot_b)), math.cos(math.radians(rot_b))
        sp, cp = math.sin(math.radians(rot_c)), math.cos(math.radians(rot_c))
    else:
        th1 = params.get("primary_angle", 0.0)
        th2 = params.get("secondary_angle", 0.0)
        ss, cs = math.sin(math.radians(th2)), math.cos(math.radians(th2))
        sp, cp = math.sin(math.radians(th1)), math.cos(math.radians(th1))
    cvss, svss = cv * ss, sv * ss
    r = cs + sv * sv * (1 - cs)
    s = cs + cv * cv * (1 - cs)
    t = sv * cv * (1 - cs)
    return sw, cw, ss, cs, sp, cp, stc, ctc, cvss, svss, r, s, t


def trsrn_kins_forward(joints, params, mode):
    """xyzacb_trsrn switchable kinematics, forward (6 joints -> world).

    Python twin of the TS mirror (lcnc-webui/src/viewer/kins.ts TrsrnKins)
    — BOTH are line-for-line mirrors of the upstream TWP machine's comp
    (master @493926b56c, vendored in scripts/kins_oracle/) and BOTH are
    pinned by the trsrn_sets fixtures gen_kins_fixtures.py generates from
    the compiled C, live-validated against the 2.9.4 spike captures.
    Never edit one mirror without the other.

    `joints` = 6 values j0..j5 = X Y Z A B C (the comp hardcodes indices).
    `params` maps the kins pin names: y_pivot, z_pivot, x_offset, y_offset,
    y_rot_axis, z_rot_axis, nut_angle (deg), tool_offset_z, pre_rot (RAD),
    primary_angle (deg, table C), secondary_angle (deg, spindle B); missing
    keys = 0. `mode` = switchkins type 0|1|2. Returns [x, y, z, a, b, c].
    TLO note: mode 2 ignores tool_offset_z by upstream design (motion
    applies TLO before the kins in plane mode).
    """
    ly = params.get("y_pivot", 0.0)
    lz = params.get("z_pivot", 0.0)
    dx = params.get("x_offset", 0.0)
    dy = params.get("y_offset", 0.0)
    dray = params.get("y_rot_axis", 0.0) - (dy + ly)
    draz = params.get("z_rot_axis", 0.0) - lz
    dt = params.get("tool_offset_z", 0.0)
    px, py, pz, j3, j4, j5 = (float(v) for v in joints[:6])
    if mode == 0:
        return [px, py, pz, j3, j4, j5]
    sw, cw, ss, cs, sp, cp, stc, ctc, cvss, svss, r, s, t = \
        _trsrn_terms(params, mode, j3, j4, j5)
    if mode == 1:
        wx = (-(cp * svss - sp * t) * (dt + lz) - cp * dx
              + (cp * cvss + sp * r) * ly + dy * sp + dx + px)
        wy = (-cp * cw * dy - cw * dx * sp - cw * (dray - py)
              - (cw * sp * svss + cp * cw * t - sw * s) * (dt + lz)
              + (cvss * cw * sp - cp * cw * r + sw * t) * ly
              + (draz - pz) * sw + dray + dy + ly)
        wz = (-cp * dy * sw - dx * sp * sw - cw * (draz - pz)
              - (sp * svss * sw + cp * sw * t + cw * s) * (dt + lz)
              + (cvss * sp * sw - cp * sw * r - cw * t) * ly
              - (dray - py) * sw + draz + dt + lz)
    else:
        wx = (((cs * ctc - cvss * stc) * cp - (ctc * cvss + stc * r) * sp) * (dx + px)
              - (cs * ctc - cvss * stc) * dx
              + ((ctc * cvss + stc * r) * cp
                 + (cs * ctc - cvss * stc) * sp) * (dy + ly + py)
              - (ctc * cvss + stc * r) * dy
              - (ctc * svss - stc * t) * (lz + pz) - ly * stc)
        wy = (-((ctc * cvss + cs * stc) * cp - (cvss * stc - ctc * r) * sp) * (dx + px)
              + (ctc * cvss + cs * stc) * dx
              - ((cvss * stc - ctc * r) * cp
                 + (ctc * cvss + cs * stc) * sp) * (dy + ly + py)
              + (cvss * stc - ctc * r) * dy
              - ctc * ly + (stc * svss + ctc * t) * (lz + pz))
        wz = ((cp * svss - sp * t) * (dx + px)
              + (sp * svss + cp * t) * (dy + ly + py)
              - dx * svss + (lz + pz) * s - dy * t - lz)
    return [wx, wy, wz, j3, j4, j5]


def trsrn_kins_inverse(world, params, mode):
    """xyzacb_trsrn switchable kinematics, inverse (world -> 6 joints).

    Twin of trsrn_kins_forward (see its docstring for the mirror/oracle
    contract). `world` is [x, y, z, a, b, c]; returns j0..j5. The comp
    reads the CURRENT rotary joints for the frame terms; motion seeds them
    with actuals, which in steady state equal world a/b/c (rotary
    passthrough) — mirrored here the same way the oracle harness seeds.
    """
    ly = params.get("y_pivot", 0.0)
    lz = params.get("z_pivot", 0.0)
    dx = params.get("x_offset", 0.0)
    dy = params.get("y_offset", 0.0)
    dray = params.get("y_rot_axis", 0.0) - (dy + ly)
    draz = params.get("z_rot_axis", 0.0) - lz
    dt = params.get("tool_offset_z", 0.0)
    qx, qy, qz, wa, wb, wc = (float(v) for v in world[:6])
    if mode == 0:
        return [qx, qy, qz, wa, wb, wc]
    sw, cw, ss, cs, sp, cp, stc, ctc, cvss, svss, r, s, t = \
        _trsrn_terms(params, mode, wa, wb, wc)
    if mode == 1:
        j0 = ((cp * svss - sp * t) * (dt + lz) + cp * dx
              - (cp * cvss + sp * r) * ly - dy * sp - dx + qx)
        j1 = (cp * dy + dx * sp - cw * (dray + dy + ly - qy)
              + (sp * svss + cp * t) * (dt + lz)
              - (cvss * sp - cp * r) * ly
              - (draz + dt + lz - qz) * sw + dray)
        j2 = ((dt + lz) * s + ly * t - cw * (draz + dt + lz - qz)
              + (dray + dy + ly - qy) * sw + draz)
    else:
        j0 = (cp * dx - (cp * cvss + sp * r) * ly + (cp * svss - sp * t) * lz
              + ((cp * cs - cvss * sp) * ctc
                 - (cp * cvss + sp * r) * stc) * qx
              - ((cp * cvss + sp * r) * ctc + (cp * cs - cvss * sp) * stc) * qy
              + (cp * svss - sp * t) * qz - dy * sp - dx)
        j1 = (cp * dy - (cvss * sp - cp * r) * ly + (sp * svss + cp * t) * lz
              + ((cp * cvss + cs * sp) * ctc - (cvss * sp - cp * r) * stc) * qx
              - ((cvss * sp - cp * r) * ctc + (cp * cvss + cs * sp) * stc) * qy
              + (sp * svss + cp * t) * qz + dx * sp - dy - ly)
        j2 = (-(ctc * svss - stc * t) * qx + (stc * svss + ctc * t) * qy
              + lz * s + qz * s + ly * t - lz)
    return [j0, j1, j2, wa, wb, wc]


_TRT_LETTERS = {"xyzac-trt": ("X", "Y", "Z", "A", "C"),
                "xyzbc-trt": ("X", "Y", "Z", "B", "C")}
_JOINT_MOVE_EPS = 1e-9
_USTART_SEED_EPS = 1e-5   # degrees — a rotary "at the seed" (initcode %f round-trip)


def ustart_start_tuple(end, seed_abc, eps=_USTART_SEED_EPS):
    """Partial START tuple for an UNKNOWN-START segment (W3 P1 endpoint-only
    rapid): None for every axis the run reaches via a path no parse can
    know — XYZ/UVW, and any rotary the program COMMANDED away from the
    parse-time seed — but the endpoint value itself for a rotary that still
    SITS at the seed. That axis was never commanded: it is parked live
    state, not motion, and the checkers' parked-axis rule must exempt it.
    Before this the whole tuple was None, so the seeded, uncommanded rotary
    was checked unconditionally — and the seed is wherever the PREVIOUS run
    parked (corpus: twp_g69_tail run2 vertex 0 carries run1's end pose;
    that program walks machine C ~153 deg per orient with no unwind, so a
    few back-to-back runs put the parked C past the ±320 limit and the
    HUD reported an exceedance on a pose the fresh run never visits).
    seed_abc: {"A": deg, ...} (rotary_seed_values) or None → fully unknown,
    the pre-existing convention. Pure."""
    n = len(end)
    out = [None] * n
    if seed_abc:
        for slot, letter in ((3, "A"), (4, "B"), (5, "C")):
            sv = seed_abc.get(letter)
            if slot < n and sv is not None and abs(float(end[slot]) - float(sv)) <= eps:
                out[slot] = end[slot]
    return tuple(out)


def dep_nan(point, mask):
    """A canon point with its START-DEPENDENT axes (docs/reviews/parity-ef.plan.md
    E7: bit 0 X, 1 Y, 2 Z — the preview's guess of where the machine stood
    when the program started, plus the deltas since) read as NaN for the
    limit checks: no verdict on a value no parse knows. NaN compares false
    every way, so a known end beyond a limit still flags after a dependent
    start (the move is no parked axis), and a dependent end never flags.
    None (a wholly unknown start) and None slots stay as they are. Pure."""
    if point is None or not mask:
        return point
    return tuple(float("nan") if k < 3 and (mask >> k) & 1 and v is not None else v
                 for k, v in enumerate(point))


def _fill_unknown_start(start, end):
    """(filled_start, unknown_axis_indices) for the joint-side checkers:
    an axis is UNKNOWN when start is None or its slot is None (see
    ustart_start_tuple); filled_start substitutes the endpoint there so the
    sweep interpolation degenerates to the endpoint sample. Pure."""
    n = len(end)
    if start is None:
        return list(end), set(range(n))
    unknown = set()
    filled = []
    for i in range(n):
        sv = start[i] if i < len(start) else None
        if sv is None:
            unknown.add(i)
            filled.append(end[i])
        else:
            filled.append(sv)
    return filled, unknown


def _joint_unknown(jno, letter, unknown_axes):
    """Parked-joint exemption applies only to KNOWN motion: linear joints
    are unknown if any linear axis is (they mix under world kins); a
    rotary joint is its own axis (passthrough in every twin)."""
    if jno < 3:
        return bool(unknown_axes & {0, 1, 2})
    return AXIS_LETTERS.index(letter) in unknown_axes


#: The violating stretches a limit record carries at most (Codex R177
#: VP-I130): its bands and its jump come from them, `nruns` counts them all.
LIMIT_RUN_CAP = 32


def _limit_scope_key(scope):
    """Sort key of a record's origin: the main program, then a subroutine by
    name and call line."""
    return (0, "", 0) if scope is None else (1, scope[0], scope[1])


def _seq_runs(seqs):
    """Seqs → [[first, last], ...] ascending: a new run wherever the sequence
    has a gap — another segment ran between."""
    runs = []
    for q in sorted(set(seqs)):
        if runs and q == runs[-1][1] + 1:
            runs[-1][1] = q
        else:
            runs.append([q, q])
    return runs


def _segment_seq(sg, slot):
    """A canon segment tuple's seq — its trailing slot, absent in a caller
    that does not bind records to their motion (tests, legacy)."""
    return int(sg[slot]) if len(sg) > slot and sg[slot] is not None else None


def _limit_records(worst, hits, max_report):
    """A check's records from its worst map {(line, axis, scope): [value,
    limit, kind]} and the seqs of the segments that violated per key (Codex
    R177 VP-I130: a record is bound to the motion that made it and to where
    it ran — the raw line of a called file is no line of the program). A
    scope is None (the main program) or (subroutine, its call line | 0) —
    `sub` / `site` on the record; the violating stretches ride as `runs`
    [[first seq, last seq], ...] (at most LIMIT_RUN_CAP, `nruns` all of
    them). Sorted by the first violating segment — execution order — and
    without seqs by line, then axis. Returns (records, total). Pure."""
    order = {letter: i for i, letter in enumerate(AXIS_LETTERS)}
    runs = {k: _seq_runs(v) for k, v in hits.items() if v}
    keys = sorted(worst, key=lambda k: (runs[k][0][0] if k in runs else -1, k[0],
                                        order.get(k[1], 9), _limit_scope_key(k[2])))
    records = []
    for k in keys[:max_report]:
        rec = worst[k]
        out = {"line": k[0], "axis": k[1], "value": round(rec[0], 4),
               "limit": round(rec[1], 4), "kind": rec[2]}
        if k[2] is not None:
            out["sub"], out["site"] = k[2][0], int(k[2][1])
        if k in runs:
            out["runs"] = runs[k][:LIMIT_RUN_CAP]
            out["nruns"] = len(runs[k])
        records.append(out)
    return records, len(keys)


def _limit_hit(hits, key, seq):
    if seq is not None:
        hits.setdefault(key, []).append(seq)


def check_limit_violations_world(segments, limits, kins_cfg, unit_scale=1.0,
                                 rot_step_deg=4.0, max_report=200, scope_of=None, *, flags=None):
    """JOINT-side soft limits for WORLD-mode (TCP) segments.

    Under world kins the program/world words say nothing about the joints:
    phase-0 capture — joint X hit -22.36 on a program whose X words never
    left +/-20, MID-segment (a C sweep at fixed world XY: jx traces
    -sqrt(wx^2+wy^2); both endpoints were inside the limits). So each
    segment is SUBDIVIDED by its rotary sweep (rot_step_deg, the client's
    4-degree rule; capped 256) and every sample runs through the Python
    kins twin (trt_kins_inverse — oracle-pinned) before checking.

    segments: (lineno, start9, end9, tlo3) canon tuples of the WORLD
    segments only (canon inches / degrees). World coords are TLO-INCLUSIVE
    (limits act on joints; the kins' tool_offset param gets the same TLO z
    so the pivot math is right — the phase-1d/2b audit).
    Attribution: a joint is flagged only when it MOVES within the segment
    (min/max span > eps — endpoint comparison would call a full C turn
    "parked" while its X excursion is the whole point).

    Returns (records, total) shaped exactly like check_limit_violations,
    or (None, n_segments) when the declared kins type has no twin — those
    segments are UNCHECKED (never checked wrongly as identity).
    """
    ktype = (kins_cfg or {}).get("type")
    letters = _TRT_LETTERS.get(ktype) if isinstance(ktype, str) else None
    segments = list(segments)
    if letters is None:
        return None, len(segments)
    if not limits or not segments:
        return [], 0
    bc = ktype == "xyzbc-trt"
    params0 = {k: float(v) for k, v in ((kins_cfg.get("params") or {}).items())}
    bounds = []
    for jno, letter in enumerate(letters):
        b = limits.get(letter)
        if b is not None:
            bounds.append((jno, letter, b[0], b[1]))
    if not bounds:
        return [], 0

    worst = {}
    hits = {}
    jmin = [0.0] * 5
    jmax = [0.0] * 5
    for k, sg in enumerate(segments):
        _progress()
        lineno, start, end, tlo = sg[0], sg[1], sg[2], sg[3]
        seq = _segment_seq(sg, 4)
        scope = scope_of(seq) if scope_of is not None and seq is not None else None
        # start=None (or None slots — ustart_start_tuple) = UNKNOWN-PATH
        # axes (W3 P1): only the endpoint is known there, so sample it
        # alone and skip the joint-moved attribution for those joints —
        # the machine does move there, so an out-of-bounds endpoint joint
        # must flag its line. A rotary slot that IS known (parked at the
        # parse-time seed) keeps the parked exemption.
        start, unknown_axes = _fill_unknown_start(start, end)
        rotd = max(abs(end[i] - start[i]) for i in (3, 4, 5))
        steps = min(256, max(1, math.ceil(rotd / rot_step_deg)))
        params = params0
        if tlo is not None and tlo[2]:
            params = dict(params0)
            params["tool_offset"] = tlo[2] * unit_scale
        for si in range(steps + 1):
            t = si / steps
            w = [0.0] * 6
            for i in range(6):
                v = start[i] + (end[i] - start[i]) * t
                if i < 3:
                    v = (v + (tlo[i] if tlo is not None else 0.0)) * unit_scale
                w[i] = v
            joints = trt_kins_inverse(w, params, bc=bc)
            if si == 0:
                for j in range(5):
                    jmin[j] = jmax[j] = joints[j]
            else:
                for j in range(5):
                    if joints[j] < jmin[j]:
                        jmin[j] = joints[j]
                    elif joints[j] > jmax[j]:
                        jmax[j] = joints[j]
        if flags is not None:
            # A NaN in the first sample stays in the extremes, where the flags'
            # own rule still sees a later finite sample: asked itself then.
            flags[k] = (world_segment_outside_flags([sg[:4]], limits, kins_cfg, unit_scale, rot_step_deg) == [True]
                        if any(math.isnan(v) for v in jmin) else
                        any((mn is not None and jmin[jno] < mn - _LIMIT_EPS)
                            or (mx is not None and jmax[jno] > mx + _LIMIT_EPS)
                            for jno, _letter, mn, mx in bounds))
        for jno, letter, mn, mx in bounds:
            if (not _joint_unknown(jno, letter, unknown_axes)
                    and jmax[jno] - jmin[jno] <= _JOINT_MOVE_EPS):
                continue  # joint parked this segment — culprit line already flagged
            if mn is not None and jmin[jno] < mn - _LIMIT_EPS:
                key = (lineno, letter, scope)
                rec = worst.get(key)
                if rec is None or jmin[jno] < rec[0]:
                    worst[key] = [jmin[jno], mn, "min"]
                _limit_hit(hits, key, seq)
            if mx is not None and jmax[jno] > mx + _LIMIT_EPS:
                key = (lineno, letter, scope)
                rec = worst.get(key)
                if rec is None or jmax[jno] > rec[0]:
                    worst[key] = [jmax[jno], mx, "max"]
                _limit_hit(hits, key, seq)

    return _limit_records(worst, hits, max_report)


_TRSRN_LETTERS = ("X", "Y", "Z", "A", "B", "C")


def _check_limit_violations_trsrn_scalar(segments, limits, kins_cfg, unit_scale=1.0,
                                         rot_step_deg=4.0, max_report=200, scope_of=None):
    """SCALAR ORACLE TWIN of check_limit_violations_trsrn (per-segment Python
    loop). Kept verbatim so the vectorized checker below is pinned to it in
    tests (TestVectorizedLimitChecks); never called by the worker.

    JOINT-side soft limits for xyzacb-trsrn non-identity segments.

    Sibling of check_limit_violations_world with the trsrn twist: the raw
    switchkins TYPE picks the joint mapping per segment — type 1 (TCP)
    routes through trsrn_kins_inverse mode 1 with the live TLO folded
    into the pivot (`tool_offset_z`), type 2 (TOOL/plane) through mode 2
    with the governing WEBUI_TWPFRAME values (pre-rot rad, primary/
    secondary deg — the kins pin trio; mode-2 math ignores TLO by
    upstream design, capture-verified to the µm). A type-2 segment with
    NO governing frame (bare M430 — the frame lives only in the kins
    pins) is UNCHECKED, never guessed. World coords are TLO-INCLUSIVE
    like the trt path (canon subtracts TLO; both twins' live validation
    matched stat.position with TLO added back).

    segments: (lineno, start9, end9, tlo3, kinstype, frame) — frame is
    (pre_rot, th1, th2) or None. Rotary subdivision mirrors the trt rule
    (mode-1 orient sweeps bend the joint path mid-segment; parked-rotary
    plane moves get steps=1 for free). Attribution: only a joint that
    MOVES within the segment is flagged.

    Returns (records, total, unchecked) — records/total shaped like
    check_limit_violations; unchecked counts the frameless type-2
    segments (rides the wire as violations_world_unchecked). Pure.
    """
    segments = list(segments)
    if not limits or not segments:
        return [], 0, sum(1 for s in segments if s[4] == 2 and s[5] is None)
    params0 = {k: float(v) for k, v in ((kins_cfg or {}).get("params") or {}).items()}
    bounds = []
    for jno, letter in enumerate(_TRSRN_LETTERS):
        b = limits.get(letter)
        if b is not None:
            bounds.append((jno, letter, b[0], b[1]))

    unchecked = 0
    worst = {}
    hits = {}
    jmin = [0.0] * 6
    jmax = [0.0] * 6
    for sg in segments:
        _progress()
        lineno, start, end, tlo, ktype, frame = sg[0], sg[1], sg[2], sg[3], sg[4], sg[5]
        seq = _segment_seq(sg, 6)
        scope = scope_of(seq) if scope_of is not None and seq is not None else None
        if ktype == 2 and frame is None:
            unchecked += 1
            continue
        if ktype not in (1, 2):
            continue  # identity segs belong to the caller's identity check
        # start=None / None slots = UNKNOWN-PATH axes (W3 P1): endpoint-
        # only sample, no joint-moved attribution skip for those joints —
        # same convention as the identity and trt checkers (see
        # ustart_start_tuple for the seeded-rotary exemption).
        start, unknown_axes = _fill_unknown_start(start, end)
        params = dict(params0)
        tz = (tlo[2] if tlo is not None else 0.0) * unit_scale
        if ktype == 1:
            params["tool_offset_z"] = tz
        else:
            params["pre_rot"] = frame[0]
            params["primary_angle"] = frame[1]
            params["secondary_angle"] = frame[2]
        if not bounds:
            continue
        rotd = max(abs(end[i] - start[i]) for i in (3, 4, 5))
        steps = min(256, max(1, math.ceil(rotd / rot_step_deg)))
        for si in range(steps + 1):
            t = si / steps
            w = [0.0] * 6
            for i in range(6):
                v = start[i] + (end[i] - start[i]) * t
                if i < 3:
                    v = (v + (tlo[i] if tlo is not None else 0.0)) * unit_scale
                w[i] = v
            joints = trsrn_kins_inverse(w, params, ktype)
            if si == 0:
                for j in range(6):
                    jmin[j] = jmax[j] = joints[j]
            else:
                for j in range(6):
                    if joints[j] < jmin[j]:
                        jmin[j] = joints[j]
                    elif joints[j] > jmax[j]:
                        jmax[j] = joints[j]
        for jno, letter, mn, mx in bounds:
            if (not _joint_unknown(jno, letter, unknown_axes)
                    and jmax[jno] - jmin[jno] <= _JOINT_MOVE_EPS):
                continue  # joint parked this segment — culprit line already flagged
            if mn is not None and jmin[jno] < mn - _LIMIT_EPS:
                key = (lineno, letter, scope)
                rec = worst.get(key)
                if rec is None or jmin[jno] < rec[0]:
                    worst[key] = [jmin[jno], mn, "min"]
                _limit_hit(hits, key, seq)
            if mx is not None and jmax[jno] > mx + _LIMIT_EPS:
                key = (lineno, letter, scope)
                rec = worst.get(key)
                if rec is None or jmax[jno] > rec[0]:
                    worst[key] = [jmax[jno], mx, "max"]
                _limit_hit(hits, key, seq)

    records, total = _limit_records(worst, hits, max_report)
    return records, total, unchecked


_ZERO3 = (0.0, 0.0, 0.0)
_NAN3 = (float("nan"),) * 3


def _segment_arrays(segs, width):
    """(end, start, unknown, tlo) as numpy arrays for a list of canon-shaped
    segment tuples whose slots [1]=start, [2]=end, [3]=tlo. end/start are
    (n, width) float64; unknown is (n, width) bool marking start=None /
    None slots (W3 P1 unknown-path axes — see ustart_start_tuple), where
    start carries the ENDPOINT value like _fill_unknown_start; tlo is
    (n, 3) with zeros for None. Tuples shorter than `width` pad with NaN
    (never compared equal, never flagged — the scalar twins skip those
    slots). Fast path: one array build per field; only rows with a None
    take the per-row fallback."""
    import numpy as np
    n = len(segs)
    unknown = np.zeros((n, width), dtype=bool)
    nan_row = (float("nan"),) * width

    def _rows(field):
        out = []
        bad = []
        for i, sg in enumerate(segs):
            v = sg[field]
            if v is None or len(v) < width or None in v[:width]:
                bad.append(i)
                out.append(nan_row)
            else:
                out.append(v[:width])
        return np.array(out, dtype=np.float64).reshape(n, width), bad

    end, _bad_end = _rows(2)
    start, bad_start = _rows(1)
    for i in bad_start:
        st = segs[i][1]
        if st is None:
            unknown[i, :] = True
            start[i, :] = end[i, :]
            continue
        for k in range(width):
            v = st[k] if k < len(st) else None
            if v is None:
                unknown[i, k] = True
                start[i, k] = end[i, k]
            else:
                start[i, k] = v
    tlo = np.array([sg[3] if sg[3] is not None else _ZERO3 for sg in segs],
                   dtype=np.float64).reshape(n, 3)
    return end, start, unknown, tlo


def _trsrn_inverse_np(w, params0, mode, tz=None, frame=None):
    """Vectorized twin of trsrn_kins_inverse for S world samples.

    w: (S, 6) TLO-inclusive world [x y z a b c]; mode 1 takes `tz` (S,)
    per-sample tool_offset_z, mode 2 `frame` (S, 3) per-sample
    (pre_rot rad, primary deg, secondary deg). Returns (S, 6) joints.
    The expressions are the scalar twin's, term for term and in the same
    operation order (no reassociation), so the two agree to the ULP; the
    scalar (oracle-pinned to the compiled comp) stays the reference in
    tests. Mode 2 ignores TLO by upstream design, like the scalar.
    """
    import numpy as np
    ly = params0.get("y_pivot", 0.0)
    lz = params0.get("z_pivot", 0.0)
    dx = params0.get("x_offset", 0.0)
    dy = params0.get("y_offset", 0.0)
    dray = params0.get("y_rot_axis", 0.0) - (dy + ly)
    draz = params0.get("z_rot_axis", 0.0) - lz
    qx, qy, qz = w[:, 0], w[:, 1], w[:, 2]
    wa, wb, wc = w[:, 3], w[:, 4], w[:, 5]
    nu = params0.get("nut_angle", 0.0)
    sv, cv = math.sin(math.radians(nu)), math.cos(math.radians(nu))
    sw, cw = np.sin(np.radians(wa)), np.cos(np.radians(wa))
    if mode == 1:
        tc = params0.get("pre_rot", 0.0)  # radians (upstream set_p convention)
        stc, ctc = math.sin(tc), math.cos(tc)
        ss, cs = np.sin(np.radians(wb)), np.cos(np.radians(wb))
        sp, cp = np.sin(np.radians(wc)), np.cos(np.radians(wc))
        dt = tz if tz is not None else params0.get("tool_offset_z", 0.0)
    else:
        if frame is None:
            raise ValueError("_trsrn_inverse_np: mode 2 needs the plane frame")
        tc, th1, th2 = frame[:, 0], frame[:, 1], frame[:, 2]
        stc, ctc = np.sin(tc), np.cos(tc)
        ss, cs = np.sin(np.radians(th2)), np.cos(np.radians(th2))
        sp, cp = np.sin(np.radians(th1)), np.cos(np.radians(th1))
        dt = params0.get("tool_offset_z", 0.0)
    cvss, svss = cv * ss, sv * ss
    r = cs + sv * sv * (1 - cs)
    s = cs + cv * cv * (1 - cs)
    t = sv * cv * (1 - cs)
    if mode == 1:
        j0 = ((cp * svss - sp * t) * (dt + lz) + cp * dx
              - (cp * cvss + sp * r) * ly - dy * sp - dx + qx)
        j1 = (cp * dy + dx * sp - cw * (dray + dy + ly - qy)
              + (sp * svss + cp * t) * (dt + lz)
              - (cvss * sp - cp * r) * ly
              - (draz + dt + lz - qz) * sw + dray)
        j2 = ((dt + lz) * s + ly * t - cw * (draz + dt + lz - qz)
              + (dray + dy + ly - qy) * sw + draz)
    else:
        j0 = (cp * dx - (cp * cvss + sp * r) * ly + (cp * svss - sp * t) * lz
              + ((cp * cs - cvss * sp) * ctc
                 - (cp * cvss + sp * r) * stc) * qx
              - ((cp * cvss + sp * r) * ctc + (cp * cs - cvss * sp) * stc) * qy
              + (cp * svss - sp * t) * qz - dy * sp - dx)
        j1 = (cp * dy - (cvss * sp - cp * r) * ly + (sp * svss + cp * t) * lz
              + ((cp * cvss + cs * sp) * ctc - (cvss * sp - cp * r) * stc) * qx
              - ((cvss * sp - cp * r) * ctc + (cp * cvss + cs * sp) * stc) * qy
              + (sp * svss + cp * t) * qz + dx * sp - dy - ly)
        j2 = (-(ctc * svss - stc * t) * qx + (stc * svss + ctc * t) * qy
              + lz * s + qz * s + ly * t - lz)
    out = np.empty((w.shape[0], 6), dtype=np.float64)
    out[:, 0] = j0
    out[:, 1] = j1
    out[:, 2] = j2
    out[:, 3:6] = w[:, 3:6]
    return out


def check_limit_violations_trsrn(segments, limits, kins_cfg, unit_scale=1.0,
                                 rot_step_deg=4.0, max_report=200, scope_of=None, *, extremes=None):
    """JOINT-side soft limits for xyzacb-trsrn non-identity segments —
    VECTORIZED (2026-09-05). Contract, rules and return shape are exactly
    _check_limit_violations_trsrn_scalar's (read its docstring); this one
    builds every rotary-subdivided sample of every segment as one numpy
    batch, runs the vectorized inverse twin once per mode, and reduces
    per-segment joint extremes with reduceat. Only the VIOLATING segments
    go through Python (in segment order, so the per-(line, axis) worst
    record resolves identically). Pinned to the scalar twin by
    TestVectorizedLimitChecks. Why: 1.18 M plane-mode segments cost ~18 s
    in the scalar loop (2.36 M inverse solves in pure Python) — 40 % of a
    46 s re-parse the operator waits on after every touch-off.
    """
    import numpy as np
    segments = list(segments)
    if not limits or not segments:
        return [], 0, sum(1 for s in segments if s[4] == 2 and s[5] is None)
    params0 = {k: float(v) for k, v in ((kins_cfg or {}).get("params") or {}).items()}
    bounds = []
    for jno, letter in enumerate(_TRSRN_LETTERS):
        b = limits.get(letter)
        if b is not None:
            bounds.append((jno, letter, b[0], b[1]))
    keep = []
    unchecked = 0
    for sg in segments:
        kt = sg[4]
        if kt == 2 and sg[5] is None:
            unchecked += 1
            continue
        if kt not in (1, 2):
            continue  # identity segs belong to the caller's identity check
        keep.append(sg)
    if not bounds or not keep:
        return [], 0, unchecked
    jmin, jmax, unknown = extremes or _trsrn_joint_extremes(keep, params0, unit_scale, rot_step_deg)
    lin_unknown = unknown[:, :3].any(axis=1)
    linenos = [sg[0] for sg in keep]
    seqs = [_segment_seq(sg, 6) for sg in keep]
    worst = {}
    hits = {}
    for jno, letter, mn, mx in bounds:
        unk = lin_unknown if jno < 3 else unknown[:, jno]
        # Parked-joint exemption applies only to KNOWN motion (see
        # _joint_unknown): a known joint that did not move this segment
        # was flagged on its culprit line already.
        exempt = (~unk) & ((jmax[:, jno] - jmin[:, jno]) <= _JOINT_MOVE_EPS)
        below = (~exempt) & (jmin[:, jno] < mn - _LIMIT_EPS) if mn is not None else None
        above = (~exempt) & (jmax[:, jno] > mx + _LIMIT_EPS) if mx is not None else None
        either = below if above is None else (above if below is None else (below | above))
        if either is None:
            continue
        for i in np.flatnonzero(either):
            seq = seqs[i]
            key = (linenos[i], letter,
                   scope_of(seq) if scope_of is not None and seq is not None else None)
            if below is not None and below[i]:
                v = float(jmin[i, jno])
                rec = worst.get(key)
                if rec is None or v < rec[0]:
                    worst[key] = [v, mn, "min"]
            if above is not None and above[i]:
                v = float(jmax[i, jno])
                rec = worst.get(key)
                if rec is None or v > rec[0]:
                    worst[key] = [v, mx, "max"]
            _limit_hit(hits, key, seq)
    records, total = _limit_records(worst, hits, max_report)
    return records, total, unchecked

_TRSRN_CHUNK = 20_000


def _trsrn_joint_extremes(keep, params0, unit_scale, rot_step_deg):
    """Per trsrn non-identity segment (type 1/2 with a frame where type 2):
    the (n, 6) joint minima and maxima over its rotary-subdivided samples
    (the trt/client 4-degree rule, cap 256) through the vectorized inverse
    twin, plus the (n, 6) unknown-start mask. Shared by the per-line
    checker and the per-segment outside flags (2026-09-12). In pieces of
    _TRSRN_CHUNK segments, each a progress witness (M1, R585 MT-I93): one
    numpy block over every sample of a large program was a long silence;
    the pieces are independent, so the result is the same."""
    import numpy as np
    if len(keep) <= _TRSRN_CHUNK:
        out = _trsrn_joint_extremes_piece(keep, params0, unit_scale, rot_step_deg)
        _progress()
        return out
    parts = []
    for i in range(0, len(keep), _TRSRN_CHUNK):
        parts.append(_trsrn_joint_extremes_piece(keep[i:i + _TRSRN_CHUNK], params0, unit_scale, rot_step_deg))
        _progress()
    return tuple(np.concatenate([p[k] for p in parts]) for k in range(3))


def _trsrn_joint_extremes_piece(keep, params0, unit_scale, rot_step_deg):
    import numpy as np
    n = len(keep)
    end, start, unknown, tlo = _segment_arrays(keep, 6)
    ktype = np.fromiter((sg[4] for sg in keep), dtype=np.int8, count=n)
    frame = np.array([sg[5] if sg[5] is not None else _NAN3 for sg in keep],
                     dtype=np.float64).reshape(n, 3)
    rotd = np.max(np.abs(end[:, 3:6] - start[:, 3:6]), axis=1)
    steps = np.minimum(256, np.maximum(1, np.ceil(rotd / rot_step_deg))).astype(np.int64)
    cnt = steps + 1
    seg_start = np.cumsum(cnt) - cnt
    total_samples = int(cnt.sum())
    seg_idx = np.repeat(np.arange(n), cnt)
    si = np.arange(total_samples) - np.repeat(seg_start, cnt)
    tt = si / steps[seg_idx]
    s0 = start[seg_idx]
    w = s0 + (end[seg_idx] - s0) * tt[:, None]
    w[:, :3] = (w[:, :3] + tlo[seg_idx]) * unit_scale
    joints = np.empty((total_samples, 6), dtype=np.float64)
    kt_s = ktype[seg_idx]
    m1 = kt_s == 1
    if m1.any():
        tz = (tlo[:, 2] * unit_scale)[seg_idx][m1]
        joints[m1] = _trsrn_inverse_np(w[m1], params0, 1, tz=tz)
    m2 = ~m1
    if m2.any():
        joints[m2] = _trsrn_inverse_np(w[m2], params0, 2, frame=frame[seg_idx][m2])
    jmin = np.minimum.reduceat(joints, seg_start, axis=0)
    jmax = np.maximum.reduceat(joints, seg_start, axis=0)
    return jmin, jmax, unknown


def trsrn_segment_outside_flags(segments, limits, kins_cfg, unit_scale=1.0,
                                rot_step_deg=4.0, *, extremes=None):
    """Per segment (the tuples check_limit_violations_trsrn takes, in the
    same order): True when ANY rotary-subdivided sample puts a bounded joint
    beyond [min − eps, max + eps]. The raw geometric verdict for the drawn
    path (2026-09-12: the viewer paints these — one source of truth with
    the per-line records), so NO parked exemption and no attribution:
    every move whose joints are outside would be refused by motion.
    Identity segments and frameless type-2 (unchecked) segments read
    False — unchecked ≠ clean; the unchecked count rides the wire. numpy
    bool array, len(segments)."""
    import numpy as np
    segments = list(segments)
    out = np.zeros(len(segments), dtype=bool)
    if not limits or not segments:
        return out
    bounds = []
    for jno, letter in enumerate(_TRSRN_LETTERS):
        b = limits.get(letter)
        if b is not None:
            bounds.append((jno, b[0], b[1]))
    idx = [i for i, sg in enumerate(segments)
           if sg[4] in (1, 2) and not (sg[4] == 2 and sg[5] is None)]
    if not bounds or not idx:
        return out
    params0 = {k: float(v) for k, v in ((kins_cfg or {}).get("params") or {}).items()}
    keep = [segments[i] for i in idx]
    jmin, jmax, _unknown = extremes or _trsrn_joint_extremes(keep, params0, unit_scale, rot_step_deg)
    flag = np.zeros(len(keep), dtype=bool)
    for jno, mn, mx in bounds:
        if mn is not None:
            flag |= jmin[:, jno] < mn - _LIMIT_EPS
        if mx is not None:
            flag |= jmax[:, jno] > mx + _LIMIT_EPS
    out[idx] = flag
    return out


def world_segment_outside_flags(segments, limits, kins_cfg, unit_scale=1.0,
                                rot_step_deg=4.0):
    """trt world-mode twin of trsrn_segment_outside_flags: per segment
    (lineno, start9, end9, tlo3), True when any subdivided sample's joint
    leaves a bounded window. list[bool], or None when the declared kins has
    no twin (those segments are UNCHECKED — the caller leaves them unflagged
    and the unchecked count says so)."""
    ktype = (kins_cfg or {}).get("type")
    letters = _TRT_LETTERS.get(ktype) if isinstance(ktype, str) else None
    segments = list(segments)
    if letters is None:
        return None
    out = [False] * len(segments)
    if not limits or not segments:
        return out
    bc = ktype == "xyzbc-trt"
    params0 = {k: float(v) for k, v in ((kins_cfg.get("params") or {}).items())}
    bounds = []
    for jno, letter in enumerate(letters):
        b = limits.get(letter)
        if b is not None:
            bounds.append((jno, b[0], b[1]))
    if not bounds:
        return out
    for k, (_lineno, start, end, tlo) in enumerate(segments):
        _progress()
        start, _unknown = _fill_unknown_start(start, end)
        rotd = max(abs(end[i] - start[i]) for i in (3, 4, 5))
        steps = min(256, max(1, math.ceil(rotd / rot_step_deg)))
        params = params0
        if tlo is not None and tlo[2]:
            params = dict(params0)
            params["tool_offset"] = tlo[2] * unit_scale
        for si in range(steps + 1):
            t = si / steps
            w = [0.0] * 6
            for i in range(6):
                v = start[i] + (end[i] - start[i]) * t
                if i < 3:
                    v = (v + (tlo[i] if tlo is not None else 0.0)) * unit_scale
                w[i] = v
            joints = trt_kins_inverse(w, params, bc=bc)
            hit = False
            for jno, mn, mx in bounds:
                jv = joints[jno]
                if (mn is not None and jv < mn - _LIMIT_EPS) or (mx is not None and jv > mx + _LIMIT_EPS):
                    hit = True
                    break
            if hit:
                out[k] = True
                break
    return out


def segment_outside_flags(segments, limits, unit_scale=1.0, *, arrays=None):
    """Per IDENTITY segment (the tuples check_limit_violations takes):
    True when the segment's END — TLO-inclusive XYZ, unit-scaled; rotaries
    raw — lies beyond a bounded axis window. Joints are affine in the words
    under identity kins, so the endpoints carry the extremes; the start is
    the previous segment's end and is flagged there. The raw geometric
    verdict the viewer paints (2026-09-12), so NO parked exemption and no
    per-line attribution — see trsrn_segment_outside_flags. Vectorized;
    numpy bool array, len(segments)."""
    import numpy as np
    segments = list(segments)
    out = np.zeros(len(segments), dtype=bool)
    if not limits or not segments:
        return out
    width = len(AXIS_LETTERS)
    end, _start, _unknown, tlo = _segment_arrays(segments, width) if arrays is None else arrays
    for idx, letter in enumerate(AXIS_LETTERS):
        b = limits.get(letter)
        if b is None or idx >= width:
            continue
        mn, mx = b
        scale = 1.0 if letter in _ROTARY_AXES else unit_scale
        v = (end[:, idx] + tlo[:, idx] if idx < 3 else end[:, idx]) * scale
        if mn is not None:
            out |= v < mn - _LIMIT_EPS
        if mx is not None:
            out |= v > mx + _LIMIT_EPS
    return out


def reduce_outside_flags(flags, keep):
    """Per-canon-segment outside flags → per KEPT vertex after decimation:
    kept vertex k_j reads True when any canon segment in (k_{j-1}, k_j]
    (the run its drawn segment stands for) was outside; the first kept
    vertex covers [0, k_0]. `keep` ascending. Returns a list of 0/1."""
    out = []
    prev = -1
    for k in keep:
        v = 0
        for i in range(prev + 1, k + 1):
            if flags[i]:
                v = 1
                break
        out.append(v)
        prev = k
    return out


def live_joint_limits(stat_joints, axis_mask):
    """The machine's ACTUAL per-joint soft-limit window from STAT
    (joint[i].min/max_position_limit — what motion enforces), keyed by
    axis letter in joint order: {letter: (min, max)}. Empty dict when the
    joint info is absent or unreadable — the caller falls back to the INI
    file's window and says so. Pure."""
    letters = [AXIS_LETTERS[i] for i in range(9) if int(axis_mask or 0) & (1 << i)]
    out = {}
    if not stat_joints:
        return out
    for j, letter in enumerate(letters):
        if j >= len(stat_joints):
            break
        jd = stat_joints[j]
        if not isinstance(jd, dict):
            continue
        mn, mx = jd.get("min_position_limit"), jd.get("max_position_limit")
        if isinstance(mn, (int, float)) and isinstance(mx, (int, float)):
            out[letter] = (float(mn), float(mx))
    return out


def evaluate_limits_drift(published, live_joint_limits_list, joint_letters, eps=1e-6):
    """Has the live per-joint soft-limit window left the window the
    published payload's soft-limit verdicts (per-line records AND the
    per-vertex outside flags) were checked against? `published` is the
    worker's __LIMITS__ record ({"source": "live"|"ini", "limits": {letter:
    [min, max]}}); only a LIVE-sourced window can drift (an INI-sourced one
    was used because STAT had none — nothing to compare, no loop).
    Returns "limits:<letter>" naming the first drifted joint, or None.
    Absent data on either side makes no claim. The CALLER owns idle
    gating and debounce. Pure."""
    if not published or published.get("source") != "live":
        return None
    lims = published.get("limits") or {}
    if not lims or not live_joint_limits_list or not joint_letters:
        return None
    for j, letter in enumerate(joint_letters):
        if j >= len(live_joint_limits_list):
            break
        live = live_joint_limits_list[j]
        pub = lims.get(letter)
        if not live or not pub or len(live) < 2 or len(pub) < 2:
            continue
        for a, b in zip(pub[:2], live[:2]):
            if a is None or b is None:
                continue
            if abs(float(a) - float(b)) > eps:
                return f"limits:{letter}"
    return None


def merge_violation_records(a, b, max_report=200):
    """Union of two violation reports (identity-checked + world-checked).

    One record per (line, axis, origin — `sub` / `site`, Codex R177 VP-I130):
    the worst excursion beyond the limit wins, the violating stretches of
    both are united (`runs`, adjacent ones joined; `nruns` counts them).
    Sorted like _limit_records: by the first violating segment, else by line
    then axis. Returns (records, total distinct keys). Pure.
    """
    worst = {}
    runs = {}
    extra = {}
    for rec in list(a or []) + list(b or []):
        key = (rec["line"], rec["axis"], rec.get("sub"), rec.get("site"))
        cur = worst.get(key)
        if cur is None or abs(rec["value"] - rec["limit"]) > abs(cur["value"] - cur["limit"]):
            worst[key] = rec
        if rec.get("runs"):
            runs.setdefault(key, []).extend([list(r) for r in rec["runs"]])
            extra[key] = extra.get(key, 0) + int(rec.get("nruns", len(rec["runs"]))) - len(rec["runs"])
    merged = {}
    for key, rs in runs.items():
        out = []
        for r in sorted(rs):
            if out and r[0] <= out[-1][1] + 1:
                out[-1][1] = max(out[-1][1], r[1])
            else:
                out.append(r)
        merged[key] = out
    order = {letter: i for i, letter in enumerate(AXIS_LETTERS)}
    keys = sorted(worst, key=lambda k: (merged[k][0][0] if k in merged else -1, k[0],
                                        order.get(k[1], 9), _limit_scope_key(
                                            None if k[2] is None else (k[2], k[3] or 0))))
    records = []
    for k in keys[:max_report]:
        rec = dict(worst[k])
        if k in merged:
            rec["runs"] = merged[k][:LIMIT_RUN_CAP]
            rec["nruns"] = len(merged[k]) + extra.get(k, 0)
        records.append(rec)
    return records, len(keys)


#: G-codes that command motion on their own (the rest need an axis word).
#: G28/G30 move with no axis words (return to reference — common in headers;
#: flagging them disabled the highlight on clean single-file programs), but
#: G28.1/G30.1 only STORE the reference — hence the (?!\.). G80 CANCELS
#: motion, so the canned-cycle range starts at 81.
_MOTION_GCODES = re.compile(
    r"\bg\s*0*(?:0|1|2|3|28(?!\.)|30(?!\.)|33(?:\.1)?|38(?:\.[2-5])?"
    r"|73|76|8[1-9](?:\.\d)?|53\.[136])\b",
    re.I)
#: An axis word with a value — under a modal motion mode this moves the machine.
_AXIS_WORD = re.compile(r"[XYZABCUVW]\s*[-+]?[\d.]", re.I)
#: Settings codes whose axis words do NOT move the machine (G10 offset
#: writes, G92 offsets, G52 shifts). A line whose only G-codes are these
#: is not motion-capable even with axis words on it.
_SETTINGS_GCODES = re.compile(r"\bg\s*0*(?:10|92(?:\.[123])?|52)\b", re.I)


def strip_gcode_comments(line: str) -> str:
    """Drop ``;`` trailing comments and ``(...)`` inline comments.

    Fast path (2026-09-05): a line with neither ``(`` nor ``;`` is returned
    as-is — the character loop below would rebuild it unchanged. Nearly
    every line of CAM output is such a line, and this function runs three
    times per source line per parse (line classification, G10 target
    scan, sub-caller attribution): on a 1.18 M-line program the loop was
    ~10 s of a 23 s parse."""
    if "(" not in line and ";" not in line:
        return line
    out, depth = [], 0
    for ch in line:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif ch == ";" and depth == 0:
            break
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def check_line_attribution(source_text, line_numbers):
    """Are these motion line numbers actually lines of THIS program?

    LinuxCNC reports a motion's line number as the line within whichever file
    was executing — a called subroutine or an ngc/python remap. Those numbers
    collide with the main program's own numbering (``square.ngc`` line 7 is
    indistinguishable from the main file's line 7), and nothing in the canon
    or in ``stat`` says which file a queued motion came from: ``call_level``
    and ``stat.file`` track where the interpreter is READING, which runs ahead
    and is routinely back at level 0 while the sub's motion is still executing.

    So the number cannot be corrected — but it CAN be caught. A motion
    attributed to a main-file line that is blank, comment-only, or carries no
    motion G-code and no axis word did not come from that line. Any such hit
    means the whole attribution is untrustworthy: highlighting it would point
    the operator at an unrelated line (the observed case parks the highlight on
    ``g53.3`` forever and never reaches the ``o<...> call`` that is really
    running).

    Returns ``(untrusted, bad_lines, reason)``. Conservative in the safe
    direction: it only ever reports MORE doubt, never less.
    """
    cls = classify_motion_lines(source_text)
    n = len(cls)
    bad, out_of_range = [], 0
    for ln in sorted({int(v) for v in (line_numbers or []) if int(v) > 0}):
        if ln > n:
            out_of_range += 1
            bad.append(ln)
            continue
        # classify_motion_lines is the single source of "can this line
        # move" (W2 P6): LINE_NONE covers blank/comment lines AND axis
        # words that are arguments to pure settings codes (G10 L2 P1 X0
        # writes an offset, it moves nothing) — without that, a sub line
        # colliding with such a line stays trusted and the wrong highlight
        # survives.
        if cls[ln - 1] == LINE_NONE:
            bad.append(ln)
    if not bad:
        return False, [], ""
    why = []
    if out_of_range:
        why.append(f"{out_of_range} beyond the file's {n} lines")
    inrange = len(bad) - out_of_range
    if inrange:
        why.append(f"{inrange} on lines that cannot move the machine")
    return True, bad, (
        "motion line numbers come from a called subroutine or remap, not this "
        "file (" + ", ".join(why) + ")")


#: Motion codes that emit RAPID canon segments. G53.x and canned cycles are
#: deliberately NOT here — see classify_motion_lines.
_RAPID_ONLY_GCODES = re.compile(r"\bg\s*0*(?:0|28(?!\.)|30(?!\.))\b", re.I)
#: Motion codes that emit FEED canon segments.
_FEED_ONLY_GCODES = re.compile(
    r"\bg\s*0*(?:1|2|3|33(?:\.1)?|38(?:\.[2-5])?|73|76)\b", re.I)

#: classify_motion_lines kinds.
LINE_NONE, LINE_RAPID, LINE_FEED, LINE_EITHER = 0, 1, 2, 3


def parse_sub_marker(text):
    """Comment text -> ("start", name, caller|None) / ("end", None, None),
    or None.

    W2 P6: our shipped subroutines and the TWP remap wrappers carry
    `(WEBUI_SUB=<name>)` after their `o<...> sub` line and `(WEBUI_SUB_END)`
    before `endsub`. Comments are the one execution-ordered channel the
    preview canon receives from CALLED files, so these spans are how the
    worker knows which motion belongs to a sub — whose line numbers collide
    with the main file's and must never be highlighted there. Unmarked subs
    stay invisible (their motion falls to the line-classification tests),
    never guessed.

    W4: an optional `CALLER=<token>` after the name declares the main-file
    text that invokes this sub (e.g. `CALLER=g53.3` for a remap wrapper) —
    the verification token for call-site line attribution. The name is the
    first whitespace-separated token; markers without CALLER parse as
    before. o-word subs need no token (`o<name> call` is verifiable from
    the name alone).
    """
    m = _SUB_MARKER.match(text or "")
    if m:
        parts = m.group(1).strip().split()
        caller = None
        for p in parts[1:]:
            if p.upper().startswith("CALLER="):
                caller = p[len("CALLER="):].strip() or None
        return ("start", parts[0], caller)
    if _SUB_END_MARKER.match(text or ""):
        return ("end", None, None)
    return None


_SUB_MARKER = re.compile(r"^\s*WEBUI_SUB\s*=\s*([^)]+?)\s*$", re.IGNORECASE)
_PAREN_COMMENT_RE = re.compile(r"\(([^()]*)\)")


def _comment_texts(raw):
    """The texts of a line's `( … )` comments, as the canon's comment()
    receives them."""
    return _PAREN_COMMENT_RE.findall(raw or "")
_SUB_END_MARKER = re.compile(r"^\s*WEBUI_SUB_END\s*$", re.IGNORECASE)


# M600 in the preview (docs/reviews/m600-preview.plan.md, Codex R102–R104):
# the bundled tool_touch_off.ngc's preview branch says where it stops
# predicting, `(WEBUI_PROBE_UNPREDICTED=<reason>)` at the probe's start, and
# that the length its G10 / G43 apply is the table's, `(WEBUI_TOOLLEN_TABLE)`.
# Both only in the preview (#<_task> EQ 0), on the comment channel like the
# sub-span markers. The reasons the routine writes, and the gateway's own
# for a toolsetter whose values the preview cannot know.
PROBE_UNPREDICTED_REASONS = ("length", "setter_z", "travel", "feed", "retract", "slow_limit",
                             "toolsetter_unknown", "toolsetter_not_set_up", "foreign_remap")
_PROBE_UNPREDICTED_MARKER = re.compile(r"^\s*WEBUI_PROBE_UNPREDICTED\s*=\s*([a-z_]+)\s*$", re.IGNORECASE)
_TOOLLEN_TABLE_MARKER = re.compile(r"^\s*WEBUI_TOOLLEN_TABLE\s*$", re.IGNORECASE)
# The probe's braking range (docs/reviews/parity-ef.plan.md F2, Codex R122–R125):
# from `(WEBUI_PROBE_BAND)` after the trip point to `(WEBUI_PROBE_BAND_END)` the
# routine moves only Z through a MODELED hull — the stop lies somewhere in it —
# and `(WEBUI_PROBE_NOTE=<reason>)` says where the modeled sequence may not hold.
PROBE_NOTE_REASONS = ("retract", "slow_limit", "brake_unknown")
_PROBE_BAND_MARKER = re.compile(r"^\s*WEBUI_PROBE_BAND\s*$", re.IGNORECASE)
_PROBE_BAND_END_MARKER = re.compile(r"^\s*WEBUI_PROBE_BAND_END\s*$", re.IGNORECASE)
_PROBE_NOTE_MARKER = re.compile(r"^\s*WEBUI_PROBE_NOTE\s*=\s*([a-z_]+)\s*$", re.IGNORECASE)
# The routine's position reads (docs/reviews/parity-ef.plan.md E4): the
# preview canon takes the state of X, Y, Z at a save, hands it to the return
# move (X/Y at the top of travel since 2026-11-05 — Z stays up), and requires
# known axes where the routine reads them.
_POS_SAVE_MARKER = re.compile(r"^\s*WEBUI_POS_SAVE\s*$", re.IGNORECASE)
_POS_RETURN_MARKER = re.compile(r"^\s*WEBUI_POS_RETURN\s*$", re.IGNORECASE)
_POS_READ_MARKER = re.compile(r"^\s*WEBUI_POS_READ\s*=\s*([XYZABCUVW]+)\s*$", re.IGNORECASE)


def parse_pos_marker(text):
    """Comment text -> ("save", None) / ("return", None) / ("read", axes) /
    None; axes a frozenset of canonical indices ("XYZABCUVW"). Pure."""
    t = text or ""
    if _POS_SAVE_MARKER.match(t):
        return ("save", None)
    if _POS_RETURN_MARKER.match(t):
        return ("return", None)
    m = _POS_READ_MARKER.match(t)
    if m:
        return ("read", frozenset("XYZABCUVW".index(c) for c in m.group(1).upper()))
    return None


def unmarked_position_reads(text):
    """The 1-based lines of a text that read the position (position_reads_norm:
    an axis or any) without a WEBUI_POS marker comment on the same line — the
    routine's own guard (parity-ef plan E4: each read carries its marker).
    Pure."""
    out = []
    for no, raw in enumerate((text or "").splitlines(), 1):
        if "#" not in raw:
            continue
        r = position_reads_norm(nc_norm(raw))
        if r is not None and not r:
            continue
        if not any(parse_pos_marker(c) is not None for c in _comment_texts(raw)):
            out.append(no)
    return out


#: The bundled routine whose position reads carry their WEBUI_POS markers
#: (parity-ef plan E4 / E4a): bound by CONTENT — a file with these bytes reads
#: nothing for the text scan, its markers act in the canon. Any edit of the
#: routine changes the hash; the guard (test_start_dep_worker) then fails
#: until it is checked again.
MARKED_POS_ROUTINES = frozenset({"38cedf45d16ece234d4149f551675cb062ca4dcf95f04442a842a3a59db48fb3"})  # subroutines/tool_length_probe/tool_touch_off.ngc


#: The suite's TWP Python remaps (docs/reviews/parity-ef.plan.md E4a,
#: Fassung 7, Codex R129–R131): the axes each entry's call graph may READ
#: from the position (canonical indices; the attributes POS_READ_ATTRS), as
#: reviewed for the sources whose sha256 SUITE_PY_SHA256 pins. At a parse
#: the table holds only for an entry whose every link — the entry the
#: interpreter calls (`sys.modules["remap"].<name>`) and each helper its graph
#: reaches, in the namespace that calls it — is bound to the definition the
#: worker compiles itself from those exact bytes (suite_python_reads); any
#: other Python body reads every axis. test_start_dep_worker recomputes the
#: graph and the hashes from the repository.
SUITE_PY_MODULES = ("remap", "twp_params", "twp_prov", "twp_transform", "util")
SUITE_PY_SHA256 = {
    "remap": "8072a5acd30b56cf7128e93fc9560897e572059a29c37edea6629931c709c761",
    "twp_params": "013e4de636cab748b7178e48ae018e38cba5026a55c35806c2e810b02d7bf190",
    "twp_prov": "7326056c9485345f115e6fe84c20f68f6e0f2048d99e679efe86f2a9d3e72ed3",
    "twp_transform": "fcb77cda067790e21a558fd922152d90137a5a4f6fbc8371c568e018da2876cf",
    "util": "aee8b6917d7a2a504b835112b03e03e5c598138729c0e2e985ca2e8f8c79fcd5",
}
SUITE_PY_READS = {
    "g682": frozenset(), "g684": frozenset(), "g69_core": frozenset(),
    "g683": frozenset((3, 4, 5)), "g53x_core": frozenset((3, 4, 5)),
    "twp_touchoff": frozenset((0, 1, 2, 3, 4, 5)),
}
#: The interpreter attributes that read the position, by axis.
POS_READ_ATTRS = {"current_x": 0, "current_y": 1, "current_z": 2, "AA_current": 3, "BB_current": 4,
                  "CC_current": 5, "u_current": 6, "v_current": 7, "w_current": 8}


def py_module_graph(src, filename):
    """One Python module's own graph, from its bytes: (functions, imports,
    codes) — functions {top-level name: (axes it reads directly through
    POS_READ_ATTRS, names it calls by name)}, imports {alias: (module, name)}
    of its `from … import`, codes {name: the code object compile() gives the
    top-level def}. Pure."""
    import ast
    import types
    tree = ast.parse(src, filename)
    functions, imports = {}, {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            axes = {POS_READ_ATTRS[n.attr] for n in ast.walk(node)
                    if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load) and n.attr in POS_READ_ATTRS}
            calls = {n.func.id for n in ast.walk(node)
                     if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
            functions[node.name] = (frozenset(axes), frozenset(calls))
        elif isinstance(node, ast.ImportFrom) and node.module:
            for a in node.names:
                if a.name != "*":
                    imports[a.asname or a.name] = (node.module, a.name)
    code = compile(src, filename, "exec", dont_inherit=True)
    codes = {c.co_name: c for c in code.co_consts
             if isinstance(c, types.CodeType) and c.co_name in functions}
    return functions, imports, codes


def suite_graph_reads(graphs, entry):
    """The axes `entry` of `remap` may read through its call graph over the
    modules in `graphs` ({module: py_module_graph(…)}) and the links it walks
    [(module, name)]. Pure."""
    axes, links, seen = set(), [], set()
    stack = [("remap", entry)]
    while stack:
        mod, name = stack.pop()
        if (mod, name) in seen:
            continue
        seen.add((mod, name))
        links.append((mod, name))
        functions, imports, _codes = graphs[mod]
        f_axes, calls = functions[name]
        axes |= f_axes
        for c in calls:
            if c in functions:
                stack.append((mod, c))
            elif c in imports and imports[c][0] in graphs and imports[c][1] in graphs[imports[c][0]][0]:
                stack.append((imports[c][0], imports[c][1]))
    return frozenset(axes), links


def suite_python_reads(modules, sha256=None, table=None):
    """{entry: axes} for the suite's Python remaps the interpreter WILL call
    as reviewed (parity-ef plan E4a, Fassung 7): each module of
    SUITE_PY_MODULES loaded (`modules`, i.e. sys.modules) from a file with
    the pinned sha256; the entry `modules["remap"].<name>` and every helper
    its graph reaches — looked up in the `__globals__` of the function that
    calls it, import aliases included — a function whose code object equals
    the one compiled from those bytes, from that file, in that module's
    namespace. An entry failing any of it is left out: it reads every axis.
    Reads the module files; else pure."""
    import os as _os
    sha256 = SUITE_PY_SHA256 if sha256 is None else sha256
    table = SUITE_PY_READS if table is None else table
    graphs, files, spaces = {}, {}, {}
    for m in SUITE_PY_MODULES:
        mm = modules.get(m)
        path = getattr(mm, "__file__", None)
        if mm is None or not path:
            return {}
        try:
            with open(path, "rb") as f:
                raw = f.read()
        except OSError:
            return {}
        if hashlib.sha256(raw).hexdigest() != sha256.get(m):
            return {}
        try:
            graphs[m] = py_module_graph(raw, path)
        except (SyntaxError, ValueError):
            return {}
        files[m] = _os.path.realpath(path)
        spaces[m] = getattr(mm, "__dict__", None)
    out = {}
    for entry, axes in table.items():
        fn = getattr(modules["remap"], entry, None)
        ok = fn is not None
        stack = [("remap", entry, fn)]
        seen = set()
        while ok and stack:
            mod, name, obj = stack.pop()
            if (mod, name) in seen:
                continue
            seen.add((mod, name))
            functions, imports, codes = graphs[mod]
            code = getattr(obj, "__code__", None)
            if (name not in codes or code is None or code != codes[name]
                    or _os.path.realpath(code.co_filename) != files[mod]
                    or getattr(obj, "__globals__", None) is not spaces[mod]):
                ok = False
                break
            g = spaces[mod]     # the condition above: obj.__globals__ IS this namespace
            for c in functions[name][1]:
                if c in functions:
                    stack.append((mod, c, g.get(c)))
                elif c in imports and imports[c][0] in graphs and imports[c][1] in graphs[imports[c][0]][0]:
                    stack.append((imports[c][0], imports[c][1], g.get(c)))
        if ok:
            out[entry] = frozenset(axes)
    return out


class RemapEnv:
    """The configured REMAPs and what their bodies MAY do (Codex R106,
    VP-I59 / VP-I61 rests): a remapped code runs a body the text scan never
    reads — `M200` writing #3009, an M200 whose body calls a foreign M600.
    Per remapped code (key: ("M", 600), ("G", 533) by read_g's ×10, ("T",
    None) for a remap of a whole letter — T, S, F) `effect(key)` answers
    (writes, reaches): the toolsetter basis keys the body may write and the
    remapped codes it may invoke, each None = any. Conservative by
    construction: `python=` / `prolog=` / `epilog=` is opaque (None, None) —
    a name or a marker proves nothing; a body is EVERY file of its name on
    the search path (`dirs`, the INI folder first), so LinuxCNC's first-hit
    order need not be reproduced; a file not found, not readable, a block
    the reader cannot read, an o-word it cannot read, an M98, a setting
    whose target it does not settle — None. A literal word of a remapped
    code is that code; a value the text does not settle reaches every remap
    of its letter — an M without a P word cannot be an M98 (the interpreter
    refuses it, natively: TestNcSpellings), with one it is None. o-calls
    are followed into their files; cycles end as "nothing new".
    `RemapEnv.unknown()` (no INI read) answers None for every word."""

    def __init__(self, remap_lines, search_dirs, max_read=262144, keys=None):
        self.known = remap_lines is not None
        self.dirs = list(search_dirs or ())
        self.max_read = max_read
        # the parameter numbers whose writes the bodies are read for — part
        # of every cached result of this instance (P5: the probe's too)
        self.keys = frozenset(TOOLSETTER_BASIS_KEYS if keys is None else keys)
        self.remaps = {}
        for raw in remap_lines or ():
            parts = str(raw or "").split()
            if not parts:
                continue
            key = self.code_key(parts[0])
            if key is None:
                continue
            opts = dict(p.split("=", 1) for p in parts[1:] if "=" in p)
            opts = {k.strip().lower(): v.strip() for k, v in opts.items()}
            opaque = any(opts.get(k) for k in ("python", "prolog", "epilog"))
            ngc = opts.get("ngc")
            if ngc and ngc.lower().endswith(".ngc"):
                ngc = ngc[:-4]
            self.remaps[key] = {"ngc": (ngc or "").lower() or None, "opaque": opaque or not ngc,
                                "name": parts[0].lower(),
                                "hooks": [opts[k] for k in ("python", "prolog", "epilog") if opts.get(k)]}
        self._effect = {}
        self._file = {}
        self._reads = {}
        self._file_reads = {}
        self._file_pos_writes = {}
        # Files whose position reads carry their WEBUI_POS markers, by
        # content (sha256): the bundled routine (parity-ef plan E4a).
        self.marked_files = MARKED_POS_ROUTINES
        # The Python functions whose reads are bound (suite_python_reads,
        # set by the worker once the interpreter has loaded them); any other
        # hook reads every axis.
        self.python_reads = {}

    @classmethod
    def unknown(cls):
        return cls(None, ())

    def _may_matter(self, flat):
        """A lossless prefilter for one whitespace-free, upper-cased line
        (comments in: a superset): only a setting (`=`), an o-word, an M98
        (its letter beside "97" / "98", or a value that is no literal) or a
        word of a remapped letter — beside the code's near integer parts
        (_near_int_parts: a literal within 1e-4) or a value that is no
        literal — can write a key, call a file or trigger a remap."""
        if "=" in flat or "O" in flat:
            return True
        if not hasattr(self, "_near"):
            near: Dict[str, Optional[set]] = {"M": {"97", "98"}}
            for letter, code in self.remaps:
                if code is None:
                    near[letter] = None
                    continue
                parts = near.setdefault(letter, set())
                if parts is not None:       # None: the letter's every code is a remap
                    parts.update(_near_int_parts(code / 10.0 if letter == "G" else float(code)))
            self._near = near
        open_value = "[" in flat or "#" in flat
        for letter, parts in self._near.items():
            if letter in flat and (parts is None or open_value or any(d in flat for d in parts)):
                return True
        return False

    @staticmethod
    def code_key(code):
        """("M", 600) / ("G", 533) / ("T", None) for a REMAP's code."""
        c = str(code or "").strip().upper()
        if not c or not c[0].isalpha():
            return None
        if len(c) == 1:
            return (c, None)
        try:
            v = float(c[1:])
        except ValueError:
            return None
        n = nc_g10(v) if c[0] == "G" else nc_int(v)
        return None if n is None else (c[0], n)

    def word_keys(self, letter, v, has_p):
        """The remapped codes one word triggers; None when it may trigger
        anything (an M whose value the text does not settle beside a P word:
        a possible M98)."""
        if (letter, None) in self.remaps:
            return [(letter, None)]
        if v is None:
            if letter == "M" and has_p:
                return None
            return [k for k in self.remaps if k[0] == letter]
        n = nc_g10(v) if letter == "G" else nc_int(v)
        return [(letter, n)] if (letter, n) in self.remaps else []

    def effect(self, key):
        """(writes, reaches) of a remapped code's body, transitively."""
        if not self.known:
            return None, None
        if key not in self.remaps:
            return frozenset(), frozenset()
        if key not in self._effect:
            self._effect[key] = self._closure([key], [])
        return self._effect[key][:2]

    def marks(self, key):
        """The sub-span markers (`(WEBUI_SUB=<name>)`, the names) the body of a
        remapped code may run, transitively — None = any (an opaque or
        unreadable body). A span of such a name may come from a line with
        this code (attribute_sub_callers, Codex R107 VP-I63)."""
        if not self.known:
            return None
        if key not in self.remaps:
            return frozenset()
        self.effect(key)
        return self._effect[key][2]

    def reads(self, key):
        """The axes (canonical indices) a remapped code's body may READ from
        the position (parity-ef plan E4), transitively through its o-calls
        and remapped words — None = any: an opaque body (`python=`,
        `prolog=`, `epilog=`), a file not found or not readable, a block the
        reader cannot read, an M98. A file in `marked_files` (by content)
        reads nothing here: its markers act in the canon. A code without a
        REMAP reads nothing."""
        if not self.known:
            return None
        if key not in self.remaps:
            return frozenset()
        if key not in self._reads:
            self._reads[key] = self._read_closure([key], [])
        return self._reads[key]

    def text_reads(self, text):
        """reads() of a text — a program whose o-calls run other files: its
        own position reads, the remapped codes its words trigger and the
        files its o-calls run, followed to the end. None = any."""
        if not self.known:
            return None
        own = self._own_text(text)
        if own is None:
            return None
        _w, keys, names, _m = own
        r = self._text_own_reads(text)
        if r is None:
            return None
        got = self._read_closure(list(keys), list(names))
        return None if got is None else r | got

    def pos_writes(self, text, own=True):
        """Whether a text MAY write a register FROM the position where no
        canon call shows it (parity-ef plan E6, Codex R133 VP-I88): its own
        lines (`own`; position_write_lines — any target but "explicit": G92,
        G10 L20 / L10 / L11, G28.1, G30.1, an expression) and, followed to
        the end, the bodies of the remapped codes its words trigger and the
        files its o-calls run. A file in `marked_files` (by content) writes
        nothing here: a value it could write from a start-dependent position
        it READS first, and its read markers make the axes unknown (E4). A
        bound suite Python hook neither: what it executes stores no position
        by itself (G10 L2 with values it computes — no G92, G28.1, G30.1,
        L10 / L11 / L20; test-pinned), and a computed value depends on X, Y,
        Z only through a read SUITE_PY_READS lists (E4a). True = may: an
        unreadable text or file, a hook not bound, a file not found, an M98.
        Existence, not timing: a write that runs only after X, Y and Z are
        known counts too, and so does one a callback reports (G92, an active
        fixture's L20) — named limit."""
        if not self.known:
            return True
        o = self._own_text(text)
        if o is None:
            return True
        if own and _text_pos_writes(text):
            return True
        _w, keys, names, _m = o
        return self._pos_write_closure(list(keys), list(names))

    def _pos_write_closure(self, keys, names):
        seen_k, seen_n = set(), set()
        while keys or names:
            if keys:
                key = keys.pop()
                if key in seen_k:
                    continue
                seen_k.add(key)
                r = self.remaps.get(key)
                if r is None:
                    continue
                if r["opaque"]:
                    if not r["hooks"] or any(self.python_reads.get(h) is None for h in r["hooks"]):
                        return True
                    if not r["ngc"]:
                        continue
                names.append(r["ngc"])
                continue
            name = names.pop()
            if name in seen_n:
                continue
            seen_n.add(name)
            paths = [os.path.join(d, name + ".ngc") for d in self.dirs]
            paths = [p for p in paths if os.path.isfile(p)]
            if not paths:
                return True
            for p in paths:
                rp = os.path.realpath(p)
                own = self._own_file(rp)
                if own is None:
                    return True
                if rp not in self._file_pos_writes:
                    self._file_pos_writes[rp] = self._file_own_pos_writes(rp)
                if self._file_pos_writes[rp]:
                    return True
                _w, ks, ns, _ms = own
                keys.extend(ks)
                names.extend(ns)
        return False

    def _file_own_pos_writes(self, path):
        try:
            with open(path, "rb") as f:
                raw = f.read(self.max_read + 1)
        except OSError:
            return True
        if len(raw) > self.max_read:
            return True
        if hashlib.sha256(raw).hexdigest() in self.marked_files:
            return False
        return _text_pos_writes(raw.decode("utf-8", errors="replace"))

    def remap_names(self, keys):
        """The interpreter's names of these remapped codes ("m600", "g68.2")."""
        return frozenset(self.remaps[k]["name"] for k in keys if k in self.remaps)

    def _read_closure(self, keys, names):
        reads = set()
        seen_k, seen_n = set(), set()
        while keys or names:
            if keys:
                key = keys.pop()
                if key in seen_k:
                    continue
                seen_k.add(key)
                r = self.remaps.get(key)
                if r is None:
                    continue
                if r["opaque"]:
                    # python=, prolog=, epilog= each (Codex R129 VP129-02):
                    # a hook reads what its bound graph reads, else any
                    if not r["hooks"]:
                        return None
                    for h in r["hooks"]:
                        hr = self.python_reads.get(h)
                        if hr is None:
                            return None
                        reads |= hr
                    if not r["ngc"]:
                        continue
                names.append(r["ngc"])
                continue
            name = names.pop()
            if name in seen_n:
                continue
            seen_n.add(name)
            paths = [os.path.join(d, name + ".ngc") for d in self.dirs]
            paths = [p for p in paths if os.path.isfile(p)]
            if not paths:
                return None
            for p in paths:
                rp = os.path.realpath(p)
                own = self._own_file(rp)
                if own is None:
                    return None
                if rp not in self._file_reads:
                    self._file_reads[rp] = self._file_own_reads(rp)
                fr = self._file_reads[rp]
                if fr is None:
                    return None
                reads |= fr
                _w, ks, ns, _ms = own
                keys.extend(ks)
                names.extend(ns)
        return frozenset(reads)

    def _file_own_reads(self, path):
        try:
            with open(path, "rb") as f:
                raw = f.read(self.max_read + 1)
        except OSError:
            return None
        if hashlib.sha256(raw).hexdigest() in self.marked_files:
            return frozenset()
        return self._text_own_reads(raw.decode("utf-8", errors="replace"))

    @staticmethod
    def _text_own_reads(text):
        """The position reads of one text's own lines; None = any."""
        if text is None:
            return None
        out = set()
        for raw in text.splitlines():
            if "#" not in raw:
                continue
            r = position_reads_norm(nc_norm(raw))
            if r is None:
                return None
            out |= r
        return frozenset(out)

    def text_effect(self, text):
        """(writes, reaches) of a text — an MDI line, a program, a body: its
        own settings, the remapped codes its words trigger and the files its
        o-calls run, followed to the end."""
        if not self.known:
            return None, None
        own = self._own_text(text)
        if own is None:
            return None, None
        w, keys, names, _marks = own
        got_w, got_r, _m = self._closure(list(keys), list(names))
        if got_w is None:
            return None, None
        return frozenset(w) | got_w, got_r

    def _closure(self, keys, names):
        """Every node reachable from `keys` (remapped codes) and `names`
        (sub files by name), each visited once: the union of their OWN
        writes (and span markers) is the closure whatever the order — a
        cycle ends there. (writes, reaches, marks), each None = any."""
        writes, reaches, marks = set(), set(), set()
        seen_k, seen_n = set(), set()
        while keys or names:
            if keys:
                key = keys.pop()
                if key in seen_k:
                    continue
                seen_k.add(key)
                reaches.add(key)
                r = self.remaps.get(key)
                if r is None:
                    continue
                if r["opaque"]:
                    return None, None, None
                names.append(r["ngc"])
                continue
            name = names.pop()
            if name in seen_n:
                continue
            seen_n.add(name)
            paths = [os.path.join(d, name + ".ngc") for d in self.dirs]
            paths = [p for p in paths if os.path.isfile(p)]
            if not paths:
                return None, None, None
            for p in paths:
                own = self._own_file(os.path.realpath(p))
                if own is None:
                    return None, None, None
                w, ks, ns, ms = own
                writes |= w
                marks |= ms
                keys.extend(ks)
                names.extend(ns)
        return frozenset(writes), frozenset(reaches), frozenset(marks)

    def _own_file(self, path):
        if path not in self._file:
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    text = f.read(self.max_read + 1)
            except OSError:
                text = None
            self._file[path] = None if text is None or len(text) > self.max_read else self._own_text(text)
        return self._file[path]

    def _own_text(self, text):
        """(writes, keys, names, marks) of one text alone — its settings, the
        remapped codes its words trigger, the subs its o-calls name, the span
        markers it carries — or None."""
        writes, keys, calls, defined, marks = set(), set(), set(), set(), set()
        for raw in (text or "").splitlines():
            if "WEBUI_SUB" in raw.upper():
                for c in _comment_texts(raw):
                    sub = parse_sub_marker(c)
                    if sub is not None and sub[0] == "start":
                        marks.add(sub[1])
            if not self._may_matter("".join(raw.split()).upper()):
                continue
            n = nc_norm(raw)
            if not n:
                continue
            b = nc_block_norm(n)
            if b is None:
                return None
            words, sets, oword = b
            if oword:
                kind, oname = _flow_of_norm(n)
                if kind == "foreign":
                    return None
                if kind in ("call", "sub"):
                    (calls if kind == "call" else defined).add((oname or "").strip("<>").lower())
                continue
            for tgt in sets:
                if tgt == "name":
                    continue
                k = None if tgt is None else nc_int(tgt)
                if k is None or k < 0:
                    return None
                if k in self.keys:
                    writes.add(k)
            has_p = any(w == "P" for w, _ in words)
            for letter, v in words:
                if letter == "M" and v is not None and nc_int(v) == 98:
                    return None
                ks = self.word_keys(letter, v, has_p)
                if ks is None:
                    return None
                keys.update(ks)
        # a sub this text defines is read with it; another is a file — by
        # name; a numbered one LinuxCNC looks up nowhere else
        names = calls - defined
        if any(not nm or nm.isdigit() for nm in names):
            return None
        return writes, keys, names, marks


def foreign_m600_codes(remap_lines, search_dirs, max_read=65536) -> frozenset:
    """The M600 / M601 remaps that are not the suite's (M600 plan, section 4,
    last row): a REMAP for the code whose ngc file — the first hit on the
    search path, LinuxCNC's rule — carries no `(WEBUI_SUB=m600)` /
    `(WEBUI_SUB=m601)` marker or cannot be found or read, or a remap without
    an ngc (python=). The preview cannot know what such a call does to the
    tool and the machine's state. A `python=`, `prolog=` or `epilog=` hook
    makes it foreign too, whatever its ngc carries. A code without a REMAP
    is none. Lower-case codes ("m600", "m601"). Reads the files, else
    pure."""
    out = set()
    for raw in remap_lines or ():
        parts = str(raw or "").split()
        if not parts or parts[0].lower() not in ("m600", "m601"):
            continue
        code = parts[0].lower()
        if re.search(r"\b(?:python|prolog|epilog)\s*=", str(raw), re.IGNORECASE):
            # a Python hook beside or instead of the ngc body runs what the
            # preview cannot see (parity-ef plan E4a, Codex R129 VP129-02)
            out.add(code)
            continue
        m = re.search(r"\bngc\s*=\s*(\S+)", str(raw), re.IGNORECASE)
        if not m:
            out.add(code)
            continue
        name = m.group(1).strip().lower()
        name = name[:-4] if name.endswith(".ngc") else name
        text = None
        for d in search_dirs or ():
            path = os.path.join(d, name + ".ngc")
            if os.path.isfile(path):
                try:
                    with open(path, encoding="utf-8", errors="replace") as f:
                        text = f.read(max_read)
                except OSError:
                    text = None
                break
        if text is None or not re.search(r"\(\s*WEBUI_SUB\s*=\s*" + code + r"\b", text, re.IGNORECASE):
            out.add(code)
    return frozenset(out)


def remap_reach_lines(source_text, env: "RemapEnv", targets) -> frozenset:
    """The main file's lines (1-based) whose block MAY run one of `targets`
    (RemapEnv keys, ("M", 600)) through ANOTHER remap's body — an M200 whose
    body calls a foreign M600 (Codex R106, VP-I61 rest): a word of a remapped
    code whose body may reach it, or whose body is opaque, a value the text
    does not settle for a letter with remaps, a block the reader cannot
    read. o-calls are the flow mode's (a call into another file is unknown
    from the program's start). Pure but for the body files `env` reads."""
    targets = set(targets)
    out = set()
    for i, raw in enumerate((source_text or "").splitlines()):
        n = nc_norm(raw)
        if not n:
            continue
        b = nc_block_norm(n)
        if b is None:
            out.add(i + 1)
            continue
        words, _sets, oword = b
        if oword:
            continue
        has_p = any(w == "P" for w, _ in words)
        for letter, v in words:
            keys = env.word_keys(letter, v, has_p) if env.known else None
            if keys is None:
                out.add(i + 1)
                break
            hit = False
            for k in keys:
                if k in targets:
                    continue          # the code itself: m_code_lines' question
                _w, r = env.effect(k)
                if r is None or r & targets:
                    hit = True
                    break
            if hit:
                out.add(i + 1)
                break
    return frozenset(out)


def m_code_lines(source_text, codes) -> frozenset:
    """The main file's lines (1-based) whose block MAY carry one of `codes`
    ("m600" …) as an M word, read by nc_block_norm: in any spelling
    (`T2M600`, `M+600`, `M0600.0`), and every M word whose value the text
    does not settle (`M[600]`, `M#1`) or a block with an M the reader cannot
    read — a regex that found none proved nothing (Codex R105 VP-I61).
    Pure."""
    want = set()
    for c in codes or ():
        if c.lower().startswith("m") and c[1:].isdigit():
            want.add(int(c[1:]))
    if not want:
        return frozenset()
    out = set()
    for i, raw in enumerate((source_text or "").splitlines()):
        if "m" not in raw and "M" not in raw:
            continue
        n = nc_norm(raw)
        if "M" not in n:
            continue
        b = nc_block_norm(n)
        if b is None or any(letter == "M" and (v is None or nc_int(v) in want) for letter, v in b[0]):
            out.add(i + 1)
    return frozenset(out)


def parse_m600_marker(text):
    """Comment text -> ("unpredicted", reason) / ("table", None) /
    ("band", None) / ("band_end", None) / ("note", reason) / None.
    A reason the list does not know stays a reason (lower case): a newer
    routine's word is still a stop (or a note), never a prediction. Pure."""
    t = text or ""
    m = _PROBE_UNPREDICTED_MARKER.match(t)
    if m:
        return ("unpredicted", m.group(1).lower())
    if _TOOLLEN_TABLE_MARKER.match(t):
        return ("table", None)
    if _PROBE_BAND_MARKER.match(t):
        return ("band", None)
    if _PROBE_BAND_END_MARKER.match(t):
        return ("band_end", None)
    m = _PROBE_NOTE_MARKER.match(t)
    if m:
        return ("note", m.group(1).lower())
    return None


def classify_motion_lines(source_text):
    """Per-line motion classification of the MAIN program (W2 P6).

    Returns a list where entry i classifies source line i+1:

      LINE_NONE    cannot move the machine (blank, comment, settings-only)
      LINE_RAPID   commands rapid motion only (G0/G28/G30)
      LINE_FEED    commands feed motion only (G1/2/3/33/38.x/73/76)
      LINE_EITHER  could produce either stream: both kinds on one line,
                   bare axis words under a modal motion mode, canned cycles
                   (G81-89 emit rapids AND feeds from one line), or motion
                   codes with no fixed stream (G53.x entries).

    Per-point trust ANDs this against the canon stream a point sits in: a
    FEED point attributed to a rapid-only line (or vice versa) is a sub's
    colliding line number, not that line. Conservative in the safe
    direction — uncertainty classifies EITHER, which can only under-report
    doubt for a line that genuinely moves. Pure.
    """
    out = []
    for raw in (source_text or "").splitlines():
        src = strip_gcode_comments(raw).strip()
        if not src:
            out.append(LINE_NONE)
            continue
        if "G" not in src and "g" not in src:   # no G word: axis words under a modal motion, or no motion
            out.append(LINE_EITHER if _AXIS_WORD.search(src) else LINE_NONE)
            continue
        rapid = bool(_RAPID_ONLY_GCODES.search(src))
        feed = bool(_FEED_ONLY_GCODES.search(src))
        if rapid and feed:
            out.append(LINE_EITHER)
        elif rapid:
            out.append(LINE_RAPID)
        elif feed:
            out.append(LINE_FEED)
        elif bool(_MOTION_GCODES.search(src)) or (
                bool(_AXIS_WORD.search(src)) and not _SETTINGS_GCODES.search(src)):
            # Moves, but the stream is not determined by the text alone.
            out.append(LINE_EITHER)
        else:
            out.append(LINE_NONE)
    return out


def line_trust_flags(line_numbers, cls, is_rapid_stream):
    """Per-point trust of one canon stream's line numbers (W2 P6). Pure.

    A point trusts its line iff the line exists in the main file, can move
    the machine, and its classified kind is compatible with the stream the
    point came from. The caller ANDs in sub-span membership separately.
    """
    n = len(cls)
    out = []
    for ln in line_numbers:
        ln = int(ln)
        if ln < 1 or ln > n:
            out.append(0)
            continue
        k = cls[ln - 1]
        if k == LINE_EITHER:
            out.append(1)
        elif k == LINE_NONE:
            out.append(0)
        else:
            out.append(1 if (k == LINE_RAPID) == bool(is_rapid_stream) else 0)
    return out


#: Rotary-command text scan (2026-09-11, "decouple the path from A in
#: machine mode"). A rotary axis WORD candidate: the letter followed by a
#: value start (number, sign, `#` parameter or `[` expression). Runs over
#: the WHOLE source once (C speed) as a prefilter — an XYZ-only CAM file
#: pays one scan and no per-line work; the per-line test decides. NOT
#: `_AXIS_WORD`, which requires a digit/dot/sign right after the letter and
#: so misses `A#100`, `A[#1+2]` and `A#<ang>` — the forms a post that
#: parameterises its rotary uses.
# Candidate lines of rotary_word_lines, which rotary_letters_on_line decides:
# a letter A, B or C anywhere, or a G28/G30 (TWP-10, review 2026-09-14: bare,
# they command every axis) with the blanks the interpreter drops. Wider than
# the word on purpose (Codex R888 MT-I411): asked for the word's own form, it
# missed `A+ 0`, and a line that commands A at its start angle was no boundary.
_ROT_CANDIDATE_RE = re.compile(r"[ABC]|G[-+\s0]*(?:2\s*8|3\s*0)", re.I)
#: A line as a CAM writes it: a line number, one G0-G3, then words with plain
#: numbers and spaces between them. What this pattern does not know (comments,
#: parameters, compact `G1A5`, further codes) goes the long way: it costs time,
#: never an answer.
_PLAIN_MOVE_RE = re.compile(
    r"(?:N[0-9]+[ \t]+)?(?:G0*[0-3](?:[ \t]+|$))?"
    r"((?:[XYZABCUVWIJKRF][-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[ \t]+|$))*)", re.I)
#: A word as the interpreter reads it (interp_read.cc `read_real_value`), on a
#: compact upper-case line whose `[...]` are reduced to `0`: a letter and its
#: value — a number, or signs, `#` and functions in front of one (`A--5`,
#: `A-COS0`, `ASIN0` = A sin[..]). Read from the left, so the `ACOS` in
#: `XACOS0` is X's value and no A; an assignment `#1=ACOS0` is taken whole.
#: `$` (the spindle), `@` and `^` (polar) are letters with a value as well.
_VALUE = r"(?:[-+#]|A?SIN|A?COS|A?TAN|ABS|EXP|EXISTS|FIX|FUP|LN|ROUND|SQRT)*(?:\d+\.?\d*|\.\d+)(?:/0)?"
_LINE_WORD_RE = re.compile(rf"#{_VALUE}={_VALUE}|([A-Z$@^]){_VALUE}")
_INNER_BRACKETS_RE = re.compile(r"\[[^\[\]]*\]")
_OWORD_NAME_RE = re.compile(r"O<[^>]*>", re.I)
#: On a whitespace-free upper-cased line: G10 / G92(.1/.2/.3) / G52 — their
#: axis words write offsets, never motion (`_SETTINGS_GCODES` needs word
#: boundaries that a stripped `N10G10L2P1A30` no longer has).
_SETTINGS_WORD_RE = re.compile(r"G[-+]*0*(?:10|92(?:\.[123])?|52)(?![\d.])")
#: A bare return-to-reference: G28/G30 with no axis words home every axis;
#: the `.1` forms only store the reference.
_BARE_HOME_RE = re.compile(r"G[-+]*0*(?:28|30)(?:\.0*)?(?![.\d])")


def rotary_letters_on_line(raw):
    """Rotary axis letters (a subset of "ABC", sorted) that this source line
    COMMANDS: a word of that letter with any value the interpreter takes,
    after comments are stripped, whitespace removed (`A 10` and `X5A10` are
    both words), and named params (`#<name>` -> `#0`) and o-word names
    (`o<name>` -> `O0`) neutralised so a letter inside them can never read
    as a word. Settings lines (G10/G92/G52) command nothing: their axis
    words write offsets. A bare `G28`/`G30` (no axis words) homes every axis
    -> "ABC". Pure."""
    plain = _PLAIN_MOVE_RE.fullmatch(raw)
    if plain:
        words = plain[1].upper()
        return "".join(c for c in "ABC" if c in words)
    s = strip_gcode_comments(raw)
    if not s.strip():
        return ""
    # the blanks first, as the interpreter does: `A # <q>` is A's parameter q
    s = re.sub(r"\s+", "", s).upper()
    s = _NAMED_PARAM_RE.sub("#0", s)
    s = _OWORD_NAME_RE.sub("O0", s)
    if _SETTINGS_WORD_RE.search(s):
        return ""
    while "[" in s:
        s, inner = _INNER_BRACKETS_RE.subn("0", s)
        if not inner:
            break
    words = {m[1] for m in _LINE_WORD_RE.finditer(s)}
    if _BARE_HOME_RE.search(s) and words.isdisjoint("XYZABCUVW"):
        return "ABC"
    return "".join(c for c in "ABC" if c in words)


def rotary_word_lines(source_text):
    """{1-based line number: letters} for every MAIN-file line that commands
    a rotary axis (rotary_letters_on_line). One regex pass over the whole
    text first: a program without a rotary word costs no walk. Pure."""
    out = {}
    text = source_text or ""
    candidate = _ROT_CANDIDATE_RE.search
    if not candidate(text):
        return out
    for line_no, line in enumerate(text.split("\n"), 1):
        if candidate(line):
            letters = rotary_letters_on_line(line)
            if letters:
                out[line_no] = letters
    return out


def first_rotary_commands(streams, seed, rot_lines, relabel_seqs=(), eps=_USTART_SEED_EPS):
    """Where the PROGRAM first commands each rotary axis (2026-09-11, the
    rotary-boundary wire field): {"A": seq | None, "B": ..., "C": ...,
    "unknown": seq | None}, one key per letter in `seed`.

    Every segment before an axis's first command INHERITS the parse-time
    seed pose for that axis (the interp was seeded with the live machine),
    so a client may hold those vertices ROOM-FIXED under identity kins
    instead of riding the table until a reparse re-bakes them. The client
    cannot derive this: an explicit `G0 A0 C0` at the top of a 5-axis post
    equals the seed value yet must ride the part (the run moves A back to
    0), while an XYZ-only program must stay in the room.

    Two tests per segment, either one commands the letter at that seq:
      (a) the RAW canon endpoint (machine-frame degrees — never the
          per-epoch peeled wire value) differs from the seed by > eps: the
          axis moved, so it was commanded (a mid-program `G10 L2` rotary
          offset write also moves it: reported as commanded — conservative,
          the segment rides);
      (b) the segment's source line carries the letter as a word (the
          explicit-equal-to-seed case — only the text can tell) — consulted
          only where the line number can be trusted to be THIS file's:
          `consultable` = lineno >= 1, at sub-span depth 0, the line's
          motion kind matches the stream, and no unmarked external sub in
          play.
    "unknown" = the first non-relabel seq whose text cannot be consulted
    while some letter is still uncommanded there: from that seq on the
    answer is "cannot tell" (unchecked != clean) and a client must treat
    everything after it as commanded (rides the part). Letters found after
    it by either test are still reported (a genuine command is a command);
    a client takes the minimum over the letters it cares about and unknown.

    streams: iterable of (seqs, lines, abc, consultable) — one per canon
    stream, index-aligned per stream (abc = raw [a,b,c] per endpoint); any
    seq order (they are merged by seq value). relabel_seqs: the inserted
    flip-relabel vertices (stationary, never a command). Vectorized: an
    XYZ-only 1.18 M-line program is three numpy passes. Pure."""
    import numpy as np
    letters = [l for l in ("A", "B", "C") if seed and seed.get(l) is not None]
    out: Dict[str, Optional[int]] = {l: None for l in letters}
    out["unknown"] = None
    if not letters:
        return out
    col = {"A": 0, "B": 1, "C": 2}
    rel = np.asarray(sorted(relabel_seqs), dtype=np.int64) if relabel_seqs else None
    prepared = []
    for seqs, lines, abc, consultable in streams:
        seqs = np.asarray(seqs, dtype=np.int64)
        if seqs.size == 0:
            continue
        lines = np.asarray(lines, dtype=np.int64)
        abc = np.asarray(abc, dtype=np.float64).reshape(-1, 3)
        cons = np.asarray(consultable, dtype=bool)
        skip = np.isin(seqs, rel) if rel is not None and rel.size else np.zeros(seqs.shape, dtype=bool)
        prepared.append((seqs, lines, abc, cons, skip))
    for l in letters:
        text_lines = np.asarray([ln for ln, ls in (rot_lines or {}).items() if l in ls], dtype=np.int64)
        best = None
        for seqs, lines, abc, cons, skip in prepared:
            hit = (np.abs(abc[:, col[l]] - float(seed[l])) > eps) & ~skip
            if text_lines.size:
                hit |= cons & np.isin(lines, text_lines)
            idx = np.flatnonzero(hit)
            if idx.size:
                s0 = int(seqs[idx].min())
                best = s0 if best is None else min(best, s0)
        out[l] = best
    # Some letter is still uncommanded at seq s iff s < max over letters of
    # (found seq, or +inf when never found).
    found = (out[l] for l in letters)
    horizon = max((s if s is not None else int(np.iinfo(np.int64).max)) for s in found)
    unk = None
    for seqs, lines, abc, cons, skip in prepared:
        cand = np.flatnonzero(~cons & ~skip & (seqs < horizon))
        if cand.size:
            s0 = int(seqs[cand].min())
            unk = s0 if unk is None else min(unk, s0)
    out["unknown"] = unk
    return out


def resolve_sub_indices(seqs, sub_events, name_index):
    """Per-point subroutine index for one canon stream (W2 P6). Pure.

    seqs       -- the stream's ascending per-point seq list.
    sub_events -- [(seq, name | None)] in execution order; None = span end.
                  Marker convention: an event at seq N governs points with
                  seq > N (strict — same rule as every other marker).
    name_index -- {name: index}; points outside any span get 0xff.

    Nesting is a stack (a marked sub calling another marked sub reports the
    INNER name); an unbalanced end pops nothing.
    """
    out = []
    stack = []
    ei = 0
    n_ev = len(sub_events)
    for s in seqs:
        while ei < n_ev and sub_events[ei][0] < s:
            nm = sub_events[ei][1]
            if nm is None:
                if stack:
                    stack.pop()
            else:
                stack.append(nm)
            ei += 1
        out.append(name_index.get(stack[-1], 0xff) if stack else 0xff)
    return out


def _near_int_parts(val):
    """The integer parts a number reading as `val` (within 1e-4, the
    interpreter's integer / G-code reading) is written with: "599" and "600"
    for 600, "53" for 53.3."""
    return {str(int(math.floor(val - 2e-4))), str(int(math.floor(val + 2e-4)))}


def _caller_site(n, name, caller_token):
    """Does the MAIN-file block `n` (nc_norm) invoke sub `name`: "site" —
    its `o<name> call` statement, or the marker-declared CALLER token as a
    word in any spelling (`T2M600`, `G 53.3`; `g53.3` never `g53.36`, `g69`
    never `g69.1`) —, "maybe" — an o-word or an M98 the reader cannot settle,
    a value of the token's letter it cannot settle, a block it cannot read —
    else None. Codex R105 (found with VP-I61): the regex this replaces
    missed `T2M600`, and with one other M600 line it put BOTH calls on that
    line. Pure."""
    if "O" in n or "M" in n:
        kind, oname = _flow_of_norm(n)
        if kind == "call" and oname and oname.strip("<>").lower() == name.lower():
            return "site"
        if kind == "foreign":
            return "maybe"
    if not caller_token:
        return None
    letter = caller_token[0].upper()
    try:
        val = float(caller_token[1:])
    except ValueError:
        return None
    # the letter is required for a word of it. A literal that reads as the
    # code lies within 1e-4 of it (nc_int / nc_g10), so its integer part is
    # the code's or the one below — M599.99999 is 600 (Codex R106: a filter
    # on "600" missed it and put two calls on the other line); else the value
    # is no literal (`[`, `#`). TestNcSpellings proves it over the near forms.
    if letter not in n:
        return None
    if "[" not in n and "#" not in n and not any(d in n for d in _near_int_parts(val)):
        return None
    b = nc_block_norm(n)
    if b is None:
        return "maybe"
    want = nc_g10(val) if letter == "G" else nc_int(val)
    for w, v in b[0]:
        if w != letter:
            continue
        if v is None:
            return "maybe"
        if (nc_g10(v) if letter == "G" else nc_int(v)) == want:
            return "site"
    return None


def attribute_sub_callers(sub_events, source_text, env=None, notes=None):
    """Verified call-site MAIN-file line per sub-span START event (W4).

    sub_events  -- canon tuples [(seq, name|None, caller_token|None[, main])];
                   name None = span end; main = the MAIN-file line the
                   interpreter executed at the start marker
                   (gcode_canon.PreviewCanon.main_line), None where it could
                   not tell.
    source_text -- the main program's text.
    env         -- RemapEnv or None: a line whose remapped word may run a body
                   carrying the span's marker may be its origin too.
    notes       -- a list the disagreements are appended to (the worker's
                   stderr note), or None.

    Returns (caller_by_event, unattributed_names): caller_by_event maps
    the EVENT INDEX of a depth-0 start event to the verified main-file
    line; unattributed_names lists depth-0 span names (first-seen order,
    deduped) with no attribution — the worker's stderr note. The display
    degrades to the sub-name chip there, never a guessed line.

    Rule: the INTERPRETER's word first (Codex R107 VP-I63, measured
    natively): a depth-0 span whose start event carries `main` — the line
    of the deepest frame running the main file: a remap trigger, an o-call
    or M98 line, an inline sub's own line; per occurrence, so a loop's or
    several sites' spans each get theirs — takes that line, unless the text
    scan below claims a different unique site: then none, and the
    disagreement is noted (a contract of the interpreter's face the native
    pins no longer hold must not turn into a wrong line). Without it, the
    UNIQUE-site text scan alone: a main-file line attributes iff it is the
    ONLY line invoking the sub (`o<name> call`, or the marker-declared
    CALLER token — `_caller_site`, read the interpreter's way) and no other
    line MAY invoke it — a call into another file, or a word whose remap
    body may run the span's marker (`env.marks`; a body that calls
    `o<m600>` makes a span of m600 that no M600 wrote, Codex R107); zero or
    several sites yield no claim. Nested spans (depth > 0) are never
    attributed. Pure."""
    lines = None
    out = {}
    unattributed = []
    site_cache = {}
    depth = 0
    for idx, ev in enumerate(sub_events):
        name = ev[1]
        if name is None:
            depth = max(0, depth - 1)
            continue
        if depth == 0:
            key = (name, ev[2])
            if key not in site_cache:
                if lines is None:
                    lines = [nc_norm(ln) for ln in (source_text or "").splitlines()]
                hits, maybe = [], False
                for i, n in enumerate(lines):
                    k = _caller_site(n, name, ev[2])
                    if k == "site":
                        hits.append(i + 1)
                    elif k == "maybe" or (env is not None and _runs_marker(n, name, env)):
                        maybe = True
                site_cache[key] = hits[0] if len(hits) == 1 and not maybe else None
            line = site_cache[key]
            main = ev[3] if len(ev) > 3 else None
            if main is not None:
                if main <= 0:
                    line = None          # the interpreter names no main-file line
                elif line is not None and line != main:
                    if notes is not None:
                        notes.append(f"{name}: the interpreter ran L{main}, the text names L{line}")
                    line = None
                else:
                    line = int(main)
            if line is not None:
                out[idx] = line
            elif name not in unattributed:
                unattributed.append(name)
        depth += 1
    return out, unattributed


def _runs_marker(n, name, env):
    """May the normalised main-file line `n` run a body carrying the span
    marker `name` through a remapped word (RemapEnv.marks)? A line the reader
    cannot read, and any line where the remaps are not known: yes."""
    if not env.known:
        return bool(n)
    if not env._may_matter(n):
        return False
    b = nc_block_norm(n)
    if b is None:
        return True
    words, _sets, oword = b
    if oword:
        return False                 # _caller_site judges the o-words
    has_p = any(w == "P" for w, _ in words)
    for letter, v in words:
        ks = env.word_keys(letter, v, has_p)
        if ks is None:
            return True
        for k in ks:
            m = env.marks(k)
            if m is None or name in m:
                return True
    return False


def _norm_gcode_line(text):
    return re.sub(r"\s+", "", strip_gcode_comments(text or "")).lower()


def refusal_payload(refusal, sub_events, caller_by_event, source_text=None):
    """Operator-facing record of a remap refusal in PREVIEW (2026-09-05).

    refusal         -- the fork's webui_preview_refusal: {"line": the
                       interp's sequence_number at the refusal, "file",
                       "call_level", "message"}.
    sub_events      -- canon triples [(seq, name|None, caller_token|None)].
    caller_by_event -- attribute_sub_callers' map (depth-0 start-event
                       index → verified main-file line).
    source_text     -- the main program's text, for the UNIQUE-site match:
                       the interp's sequence_number reads 0 inside a remap
                       (measured 2026-09-05) and the canon never fires
                       next_line for a remap trigger line (W4), so outside a
                       sub span the line is recovered from the refusal's
                       `linetext` (the trigger block's text) — the ONE
                       comment-stripped main-file line with that text — or,
                       failing that, the one line carrying the G-word the
                       message opens with ("G68.2 ERROR: …"). Zero or
                       several candidates yield None: never a guess.

    Returns {"line": main-file line or None, "message"} — plus "sub" and
    "sub_line" when the parse ended INSIDE a marked sub span: the refusal's
    own line is that file's numbering (a G53.x refusal reports the
    g533remap.ngc wrapper line), so `line` becomes the span's verified
    caller line, or None when the site is not unique. Never a guessed
    line. Pure."""
    msg = str((refusal or {}).get("message") or "refused")
    own = (refusal or {}).get("line")
    own = int(own) if isinstance(own, (int, float)) and own > 0 else None
    depth = 0
    open_idx = None
    open_name = None
    for idx, ev in enumerate(sub_events or ()):
        name = ev[1]
        if name is None:
            depth = max(0, depth - 1)
            if depth == 0:
                open_idx, open_name = None, None
            continue
        if depth == 0:
            open_idx, open_name = idx, name
        depth += 1
    if open_name is not None:
        caller = (caller_by_event or {}).get(open_idx)
        return {"line": int(caller) if caller else None, "sub": open_name,
                "sub_line": own, "message": msg}
    if own is None and source_text:
        lines = [_norm_gcode_line(ln) for ln in source_text.splitlines()]
        want = _norm_gcode_line((refusal or {}).get("linetext") or "")
        hits = [i + 1 for i, ln in enumerate(lines) if want and ln == want]
        if not hits:
            m = re.match(r"\s*(g\d+(?:\.\d+)?)\b", msg, re.IGNORECASE)
            if m:
                rx = re.compile(r"(?<![a-z0-9_.])" + re.escape(m.group(1).lower()) + r"(?![0-9.])")
                hits = [i + 1 for i, ln in enumerate(lines) if rx.search(ln)]
        if len(hits) == 1:
            own = hits[0]
    return {"line": own, "message": msg}


def resolve_sub_callers(seqs, sub_events, caller_by_event):
    """Per-point call-site line for one canon stream (W4). Pure.

    Same span-walk as resolve_sub_indices (event at seq N governs points
    with seq > N, strict). A point takes its OUTERMOST open span's verified
    caller line — the ultimate main-file cause of the motion; only depth-0
    events ever appear in caller_by_event, so inner spans contribute 0.
    Points outside any span, or under unverified spans, get 0 (= none).
    """
    out = []
    stack = []
    ei = 0
    n_ev = len(sub_events)
    for s in seqs:
        while ei < n_ev and sub_events[ei][0] < s:
            if sub_events[ei][1] is None:
                if stack:
                    stack.pop()
            else:
                stack.append(caller_by_event.get(ei, 0))
            ei += 1
        out.append(stack[0] if stack else 0)
    return out


def limit_scope_of(sub_events, caller_by_event):
    """seq → where a canon segment ran, for its limit record (Codex R177
    VP-I130): None for the main program, else (the innermost marked
    subroutine, the verified call line of the OUTERMOST open span | 0). The
    span walk of resolve_sub_indices / resolve_sub_callers — an event at seq
    N governs the segments with seq > N, nesting is a stack, an unbalanced
    end pops nothing — as one lookup per seq (a bisection over the events),
    for the few segments that violate. Pure."""
    import bisect
    ev_seqs = [int(e[0]) for e in sub_events]
    states = []
    names, callers = [], []
    for ei, ev in enumerate(sub_events):
        if ev[1] is None:
            if names:
                names.pop()
                callers.pop()
        else:
            names.append(ev[1])
            callers.append(int(caller_by_event.get(ei, 0) or 0))
        states.append((names[-1], callers[0]) if names else None)

    def scope_of(seq):
        k = bisect.bisect_left(ev_seqs, seq)
        return states[k - 1] if k > 0 else None
    return scope_of


def main_file_tool_changes(events, sub_events, caller_by_event):
    """The canon's tool changes as MAIN-file lines (M600 in the preview).

    events          -- [(lineno, tool, k[, main])] in execution order; k = how
                       many sub-span markers had been seen when the M6 ran,
                       main = the main-file line the interpreter executed
                       then (gcode_canon main_line), None where it could not
                       tell.
    sub_events      -- canon tuples [(seq, name|None, caller|None[, main])].
    caller_by_event -- attribute_sub_callers' map (depth-0 start event
                       index -> verified main-file line).

    An M6 inside a marked span — the bundled M600 routine's own — carries
    the SUB file's line, which collides with this file's (a mark at L263 of
    a long program): it takes the outermost span's verified call line, else
    it is dropped (the text scan still finds the M600 line,
    toolChangeScan.ts). One outside every marked span takes the line the
    interpreter executed — an M6 in an unmarked remap body or a called file
    carries that file's number too (Codex R107) — else its own. Pure.
    """
    out = []
    at = main_file_event_lines([e[2] for e in events], sub_events, caller_by_event)
    for ev, call in zip(events, at):
        line, tool = ev[0], ev[1]
        main = ev[3] if len(ev) > 3 else None
        if call is None:
            at_line = int(main if main is not None else line)
            if at_line > 0:          # 0: the interpreter names no main-file line
                out.append([at_line, int(tool)])
        elif call > 0:
            out.append([int(call), int(tool)])
    return out


def main_file_event_lines(ks, sub_events, caller_by_event):
    """Per canon event, in execution order, recorded with k = how many
    sub-span markers had been seen: None outside every marked span (the
    event's own line holds), else the OUTERMOST span's verified call line —
    0 when it is not verified (attribute_sub_callers). The M600 preview's
    tool changes and its measurement events read it, so a note lands on the
    call it belongs to, never on every line of the same tool (Codex R105
    VP-I63). Pure."""
    out = []
    stack = []
    ei = 0
    for k in ks:
        while ei < min(k, len(sub_events)):
            ev = sub_events[ei]
            if ev[1] is None:
                if stack:
                    stack.pop()
            else:
                stack.append(caller_by_event.get(ei, 0))
            ei += 1
        out.append(int(stack[0]) if stack else None)
    return out




def find_unmarked_subs(source_text, search_dirs, max_read=65536):
    """Names of EXTERNAL `o<name> call` subroutines whose files carry no
    `(WEBUI_SUB=…)` marker (W3 P5 — the unmarked-sub advisory).

    The offline interpreter exposes no file identity, so motion inside an
    unmarked external sub carries THAT file's line numbers, which collide
    with the main program's — and can false-positively trust (the square
    demo lit main lines 4/6/7 from the sub's own numbering). No robust
    point-level counter-signal exists (the W2 P6 no-monotonicity decision
    is precedent against guessing), so this is a FILE-level advisory only:
    which called files lack markers. No per-point behavior changes; markers
    remain the only trust mechanism.

    source_text -- the main program's text.
    search_dirs -- resolved INI [RS274NGC]SUBROUTINE_PATH entries, in
                   order; first hit wins (LinuxCNC's own rule). A name
                   whose file cannot be found or read yields NO claim.

    Returns the unmarked names in first-call order, deduped.
    """
    # the o-words read the interpreter's way (_flow_of_block: `N5 o <x> call`
    # is a call too), one reading with the call sites (Codex R105)
    in_file, calls = set(), []
    for raw in (source_text or "").splitlines():
        if "o" not in raw and "O" not in raw:
            continue
        kind, name = _flow_of_block(raw)
        if kind in ("sub", "call") and name and name.startswith("<"):
            (in_file.add if kind == "sub" else calls.append)(name.strip("<>").lower())
    out = []
    seen = set()
    for name in calls:
        if name in in_file or name in seen:
            continue
        seen.add(name)
        for d in search_dirs:
            path = os.path.join(d, name + ".ngc")
            if not os.path.isfile(path):
                continue
            try:
                with open(path, "r", errors="replace") as f:
                    text = f.read(max_read)
            except OSError:
                break   # unreadable ≠ unmarked — no claim
            if "WEBUI_SUB" not in text:
                out.append(name)
            break
    return out


#: Bare o-word subroutine name — no path separators ever (W5 subfile route).
SUBFILE_NAME_RE = re.compile(r"^[a-z0-9_.\-]+$", re.IGNORECASE)


_REMAP_MCODE_RE = re.compile(r"^\s*(M\d+)\b", re.I)
_REMAP_NGC_RE = re.compile(r"\bngc\s*=\s*([A-Za-z0-9_.\-]+)")
#: `#<kinstype> = N` — the switchkins type an M-code's remap selects. The
#: remap sets this local and passes it to M-code 428/429/430's HAL pin write,
#: so it is the machine's own statement of what that M-code does.
_KINSTYPE_ASSIGN_RE = re.compile(r"^\s*#<kinstype>\s*=\s*([-+]?\d+)", re.I | re.M)


def kins_mode_commands(remap_lines, source_for) -> Dict[int, str]:
    """{raw switchkins type: the M-code word that selects it} for this machine.

    R-01 (implementation review 2026-09-15): which M-code enters which
    kinematics is a per-CONFIGURATION fact, not a family constant. The TWP
    fork's remaps set identity on M428 and TCP on M429; the shipped TCP
    trunnion (examples/sim_config/remap_subs, adapted from LinuxCNC's own
    table-rotary-tilting sample) does the OPPOSITE — M428 selects the trt
    world kins, M429 identity. A hardcoded table is therefore right for one
    of the two and silently reversed on the other.

    `remap_lines` are the INI's [RS274NGC]REMAP entries verbatim;
    `source_for(name)` returns the named .ngc's text (SUBROUTINE_PATH
    resolution, the interpreter's own lookup) or None. Only `ngc=` remaps of
    M-codes are considered — a `python=` remap has no scrapeable assignment
    — and the first M-code claiming a type wins, so a config with duplicates
    is deterministic. Pure: all I/O is the caller's `source_for`.
    """
    out: Dict[int, str] = {}
    for line in remap_lines or []:
        m = _REMAP_MCODE_RE.match(str(line))
        if not m:
            continue
        ngc = _REMAP_NGC_RE.search(str(line))
        if not ngc:
            continue
        try:
            text = source_for(ngc.group(1))
        except Exception:  # noqa: BLE001 - an unreadable sub is simply not a mapping
            text = None
        if not text:
            continue
        hit = _KINSTYPE_ASSIGN_RE.search(text)
        if not hit:
            continue
        raw = int(hit.group(1))
        out.setdefault(raw, m.group(1).upper())
    return out


def resolve_subfile(name, search_dirs):
    """Absolute path of `<name>.ngc` through the resolved SUBROUTINE_PATH
    dirs, first hit wins — LinuxCNC's own lookup rule (W5: source for the
    inline sub view). None unless the name is a bare o-word token AND the
    hit's realpath stays inside the dir it was found in (symlink/traversal
    containment). A first-dir hit that escapes containment yields None —
    never a fallback to a later dir the interpreter would not have used.
    """
    if not name or not SUBFILE_NAME_RE.match(name):
        return None
    for d in search_dirs:
        path = os.path.join(d, name + ".ngc")
        if not os.path.isfile(path):
            continue
        real = os.path.realpath(path)
        droot = os.path.realpath(d)
        try:
            contained = os.path.commonpath([real, droot]) == droot
        except ValueError:
            contained = False
        return path if contained else None
    return None


def resolve_subroutine_dirs(sub_path, ini_path):
    """Split an INI SUBROUTINE_PATH into absolute dirs (W3 P5). Colon-
    separated; `~` expanded; relative entries resolve against the INI's
    directory (LinuxCNC resolves relative to PROGRAM_PREFIX/config dir —
    the config dir is the honest approximation available here). Pure
    string work; existence is the caller's lookup concern."""
    dirs = []
    base = os.path.dirname(os.path.abspath(ini_path)) if ini_path else "."
    for d in (sub_path or "").split(":"):
        d = os.path.expanduser(d.strip())
        if not d:
            continue
        if not os.path.isabs(d):
            d = os.path.normpath(os.path.join(base, d))
        dirs.append(d)
    return dirs


# ---- G30: the stored tool-change position (operator point P4, Codex R21–R24)
# #5181..#5189 hold G30's position for X..W (canonical order) — what G30.1
# stores (interp_convert.cc convert_savehome) and what our G30 routines
# address with G53 moves: MACHINE-frame coordinates in machine units.
G30_BASE_PARAM = 5181


def g30_param(letter: str) -> int:
    """The var number holding G30's position for axis `letter`."""
    return G30_BASE_PARAM + AXIS_LETTERS.index(letter.upper())


def var_file_numbers(lines: Iterable[str]) -> frozenset:
    """The parameter numbers a var file declares: each line's first token
    that is an integer (LinuxCNC's `<number> <value>` rows). Pure — the
    gateway's writable set (`_declared_var_numbers`) and the replay's
    offline check (scripts/test_select/replay.py) read a var file the same way."""
    nums = set()
    for line in lines:
        tok = line.split()
        if tok:
            try:
                nums.add(int(tok[0]))
            except ValueError:
                pass
    return frozenset(nums)


def read_var_snapshot(path: str, keys) -> Tuple[int, Dict[str, Optional[float]]]:
    """ONE snapshot of the parameter file: the inode (fstat) and the values
    from the SAME open descriptor — a rename between a stat and a read would
    pair one file's identity with another's content (Codex R23). A key that
    is missing, unparsable or non-finite is None, never 0. OSError when the
    file cannot be opened."""
    fd = os.open(path, os.O_RDONLY)
    with os.fdopen(fd, "r") as f:
        ino = os.fstat(f.fileno()).st_ino
        values: Dict[str, Optional[float]] = {str(k): None for k in keys}
        for line in f:
            parts = line.split()
            if len(parts) >= 2 and parts[0] in values:
                try:
                    v = float(parts[1])
                except ValueError:
                    continue
                values[parts[0]] = v if math.isfinite(v) else None
    return ino, values


# ---- The toolsetter basis (M600 in the preview, plan section 2, Codex R102–R104) ----
# The values the bundled tool_touch_off.ngc reads are the INTERPRETER's: a
# value saved in the parameter file is not one the interpreter took over
# (VP102-01). The gateway books, per key, the value and where it is known
# from: `applied` (a chunk of _apply_probe_vars that carried it ended
# RCS_DONE), `read` (a confirmed read: task_plan_synch RCS_DONE and a new
# inode — save_parameters writes every line of the file from the
# interpreter, rs274ngc_pre.cc), `assumed` (the file's value, unconfirmed in
# this process: at start, or after an MDI line or a program that may write
# it) and `unknown` (a chunk that carried it failed, was cut short or timed
# out — the take-over is no transaction). A value of None: the file has no
# line for it.
TOOLSETTER_BASIS_KEYS = (3004, 3005, 3006, 3007, 3009, 3010, 3013, 3014) + tuple(range(3100, 3116))
TOOLSETTER_ORIGINS = ("applied", "read", "assumed", "unknown")


def toolsetter_assigned_keys(text, env: "RemapEnv") -> Optional[frozenset]:
    """The toolsetter keys a program or an MDI line may write
    (param_assigned_keys over TOOLSETTER_BASIS_KEYS); None: any."""
    return param_assigned_keys(text, env, TOOLSETTER_BASIS_KEYS)


def param_assigned_keys(text, env: "RemapEnv", keys) -> Optional[frozenset]:
    """The parameters of `keys` a program or an MDI line may write: every
    parameter setting's target read the interpreter's way (nc_block_norm —
    `#3 0 0 9=`, `#+3009=`, `#3009.0=` are #3009). None when it may write
    any: a target the text does not settle (`##1=`, `#[3000+9]=`,
    `#ABS[…]=`), one the interpreter would refuse, a block with a `=` the
    reader cannot read, or a call into another file whose text is not read
    (an o-word of no sub this text defines, M98: position_write_lines'
    `foreign`). A setting it did not recognise never proves "writes
    nothing" (Codex R105 VP-I59). A word of a remapped code adds what its
    body may write (`env`, the configured REMAPs — RemapEnv; Codex R106: an
    M200 whose body writes #3009 was "writes nothing"); an `env` not read for
    every key asked proves nothing about them (P5: its bodies were never
    looked at for the others) — None. Pure but for the body files `env`
    reads."""
    want = frozenset(keys)
    if not want <= env.keys:
        return None
    _, mode = position_write_lines(text or "")
    if mode == "foreign":
        return None
    body, _reach = env.text_effect(text or "")
    if body is None:
        return None
    out = set(body & want)
    for raw in (text or "").splitlines():
        if "=" not in raw:
            continue
        n = nc_norm(raw)
        if "=" not in n:
            continue
        b = nc_block_norm(n)
        if b is None:
            return None
        for tgt in b[1]:
            if tgt == "name":
                continue
            k = None if tgt is None else nc_int(tgt)
            if k is None or k < 0:
                return None
            if k in want:
                out.add(k)
    return frozenset(out)


def toolsetter_basis_view(basis: dict) -> dict:
    """The basis in one word for the preview and the UI: `confirmed` (every
    key applied or read — `origin` and `t` of the latest confirmation),
    `assumed` (some key only from the file), `unknown` (some key's value is
    not known), `not_set_up` (the file holds none of them: never stored).
    `basis` maps a key to {"value", "origin", "t"}. Pure."""
    entries = [basis.get(k) for k in TOOLSETTER_BASIS_KEYS]
    missing = [k for k, e in zip(TOOLSETTER_BASIS_KEYS, entries) if e is None or e.get("value") is None]
    unknown = [k for k, e in zip(TOOLSETTER_BASIS_KEYS, entries) if e is not None and e.get("origin") == "unknown"]
    assumed = [k for k, e in zip(TOOLSETTER_BASIS_KEYS, entries) if e is not None and e.get("origin") == "assumed"]
    confirmed = [e for e in entries if e is not None and e.get("origin") in ("applied", "read")]
    if len(missing) == len(TOOLSETTER_BASIS_KEYS):
        state = "not_set_up"
    elif unknown or missing:
        state = "unknown"
    elif assumed:
        state = "assumed"
    else:
        state = "confirmed"
    latest = max(confirmed, key=lambda e: e.get("t") or 0, default=None)
    return {"state": state, "unknown": sorted(set(unknown) | set(missing)) if state == "unknown" else [],
            "assumed": assumed,
            **({"origin": latest.get("origin"), "t": latest.get("t")} if latest else {})}


def toolsetter_ctx(basis: dict, version: int) -> dict:
    """The parse ctx's `toolsetter`: the confirmed values as parameter-file
    patches (an assumed key keeps the file's value; #3116 is 0 — every start
    from idle clears it first, _start_guard), the reason the preview cannot
    predict the routine (`toolsetter_unknown` / `toolsetter_not_set_up`, else
    None), the view and the version. Pure."""
    view = toolsetter_basis_view(basis)
    patches = {str(k): f"{e['value']:.6f}" for k, e in basis.items()
               if k in TOOLSETTER_BASIS_KEYS and e.get("value") is not None
               and e.get("origin") in ("applied", "read")}
    patches["3116"] = f"{0:.6f}"
    unpred = {"unknown": "toolsetter_unknown", "not_set_up": "toolsetter_not_set_up"}.get(view["state"])
    return {"version": int(version), "patches": patches, "unpredictable": unpred, "view": view}


def toolsetter_inputs_equal(a: Optional[Dict[str, Any]], b: Optional[Dict[str, Any]]) -> bool:
    """Do two parse ctx `toolsetter` entries (toolsetter_ctx) give the parse
    the SAME evidenced input (P2a-1, Codex R427 MT427-02)? Only when both are
    fully CONFIRMED — every key applied or read, none assumed, unknown or
    missing (view state `confirmed`), nothing unpredictable — and their
    parameter patches are equal. A confirmed key reaches the worker as a
    patch the job itself carries (apply_var_patches); an ASSUMED key is read
    from the worker's own copy of the parameter file, which the booking does
    not evidence (the file may be replaced between the booking and the copy):
    such an input is equal to nothing. `applied` and `read` of one value are
    the same input. Pure."""
    def confirmed(ts: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not isinstance(ts, dict) or ts.get("unpredictable") is not None:
            return None
        view = ts.get("view")
        patches = ts.get("patches")
        if not isinstance(view, dict) or view.get("state") != "confirmed" or not isinstance(patches, dict):
            return None
        return patches
    pa, pb = confirmed(a), confirmed(b)
    return pa is not None and pb is not None and pa == pb


def g30_window_refusal(values: Dict[str, float], letters, limits) -> Optional[str]:
    """None when every value is a configured axis inside its window, else the
    refusal (≤ 60 chars). `limits` = read_axis_limits(): AXIS_<L>, else
    JOINT_<n>; a bound absent from both is open — only finiteness is
    checked there, and the reply says so (open_axes)."""
    for letter, v in values.items():
        L = letter.upper()
        if L not in letters:
            return f"{L} is not an axis of this machine"
        if not math.isfinite(v):
            return f"{L}: not a number"
        lo, hi = limits.get(L, (None, None))
        if (lo is not None and v < lo) or (hi is not None and v > hi):
            lo_s = "−∞" if lo is None else f"{lo:g}"
            hi_s = "+∞" if hi is None else f"{hi:g}"
            return f"G30 {L} {v:g} outside {lo_s}…{hi_s} — not saved"
    return None


def mode_switch_ignored_message(want: str, actual: str, *, jogging: bool,
                                machine_on: Optional[bool], homed: Optional[bool],
                                coordinated: bool) -> str:
    """The reply when task IGNORED a mode switch (rc DONE, mode unchanged).

    It says what was asked and what stayed, plus only the states that are
    SEEN — never a guessed cause (Codex R62: every ignored switch used to say
    "a jog is still active — release the jog"; restoring the XYZAC sim, an
    UNHOMED machine read the same while LinuxCNC itself said "all joints must
    be homed before going into coordinated mode"). `jogging` = a jog the
    gateway started and has not seen end; `coordinated` = MDI/AUTO asked
    (homing matters there); None = not known, never claimed."""
    seen = []
    if jogging:
        seen.append("a jog is active — release it")
    if machine_on is False:
        seen.append("the machine is off")
    if coordinated and homed is False:
        seen.append("not all joints are homed")
    head = f"LinuxCNC kept {actual} (asked for {want})"
    return f"{head}: {'; '.join(seen)}" if seen else head


def wrap_rotary(v: float) -> float:
    """G30.1's normalisation for a WRAPPED_ROTARY axis: [0, 360)."""
    r = math.fmod(v, 360.0)
    return r + 360.0 if r < 0 else r


def read_axis_limits(ini_find, axis_mask: int):
    """Per-axis soft limits from the active INI, for every axis in the mask.

    ini_find   -- callable(section, var) -> str | None (linuxcnc.ini().find)
    axis_mask  -- STAT.axis_mask bitmask (bit i = AXIS_LETTERS[i])

    Returns {letter: (min | None, max | None)} in INI machine units (linear
    axes) / degrees (rotary). AXIS_<letter> is preferred, JOINT_<n> is the
    fallback (n = the axis's position among the set mask bits — trivkins
    joint order, same rule the viewer_init axes list uses). A bound absent
    from both sections is None = unbounded (LinuxCNC's own default is
    ±1e99); an axis with neither bound is omitted entirely.
    """
    letters = [AXIS_LETTERS[i] for i in range(9) if axis_mask & (1 << i)]
    limits = {}
    for joint_idx, letter in enumerate(letters):
        def bound(var):
            for section in (f"AXIS_{letter}", f"JOINT_{joint_idx}"):
                raw = ini_find(section, var)
                if raw is not None:
                    try:
                        return float(raw)
                    except (TypeError, ValueError):
                        continue
            return None
        mn = bound("MIN_LIMIT")
        mx = bound("MAX_LIMIT")
        if mn is not None or mx is not None:
            limits[letter] = (mn, mx)
    return limits


def _check_limit_violations_scalar(segments, limits, unit_scale: float = 1.0,
                                   max_report: int = 200, scope_of=None):
    """SCALAR ORACLE TWIN of check_limit_violations (per-segment Python
    loop). Kept verbatim so the vectorized checker below is pinned to it in
    tests (TestVectorizedLimitChecks); never called by the worker.

    Check canon motion segments against per-axis soft limits.

    segments   -- iterable of (lineno, start9, end9, tlo3): start9/end9 =
                  canon tuples in canon linear units (inches) / degrees,
                  machine frame (g5x + g92 + rotation applied); tlo3 =
                  (xo, yo, zo) tool offset in effect, added back to X/Y/Z
                  because soft limits act on the JOINT, not the tool tip
                  (G43 Z joint = tip + length).

    Attribution rule: a segment flags an axis only when that axis MOVES in
    the segment (start != end in the machine frame) — the line that parks A
    at -104 is the culprit; the 500 lines that follow with A still sitting
    there are not re-flagged. Exact comparison is safe: parked axes pass
    through rotate_and_translate deterministically, and under XY rotation a
    "parked" program axis that still produces machine-frame motion is real
    motion, correctly flagged.
    limits     -- {letter: (min | None, max | None)} in machine units, from
                  read_axis_limits(). Rotary bounds are degrees.
    unit_scale -- canon → machine-unit factor for LINEAR axes (25.4 on a mm
                  machine); rotary values are degrees on both sides.
    max_report -- cap on returned records. Aggregation is per (line, axis):
                  one record per source line per axis, keeping the worst
                  excursion, so an arc tessellated into 64 segments reports
                  once.

    Returns (records, total): records sorted by line then axis order, each
    {"line", "axis", "value", "limit", "kind": "min"|"max"} with values
    rounded to 4 decimals; total = distinct (line, axis) pairs in violation,
    which exceeds len(records) when max_report truncates.
    """
    if not limits:
        return [], 0
    # Dense per-axis plan so the inner loop does no dict/string work.
    plan = []
    for idx, letter in enumerate(AXIS_LETTERS):
        bounds = limits.get(letter)
        if bounds is None:
            continue
        mn, mx = bounds
        scale = 1.0 if letter in _ROTARY_AXES else unit_scale
        plan.append((idx, letter, scale,
                     None if mn is None else mn - _LIMIT_EPS,
                     None if mx is None else mx + _LIMIT_EPS,
                     mn, mx))
    worst = {}  # (line, axis, scope) -> [value, limit, kind]
    hits = {}   # (line, axis, scope) -> the violating segments' seqs
    for sg in segments:
        _progress()
        lineno, start, end, tlo = sg[0], sg[1], sg[2], sg[3]
        seq = _segment_seq(sg, 4)
        scope = scope_of(seq) if scope_of is not None and seq is not None else None
        n = len(end)
        for idx, letter, scale, mn_eps, mx_eps, mn, mx in plan:
            if idx >= n:
                continue
            v = end[idx]
            # start=None = UNKNOWN-PATH segment (W3 P1: a suppressed
            # first-move endpoint) — the machine moves there via a path no
            # parse can know, so every axis counts as moved-to and the
            # parked-axis attribution skip must not hide an out-of-bounds
            # endpoint. A PARTIAL start (ustart_start_tuple: None slots =
            # unknown, a rotary parked at the parse-time seed keeps its
            # value) exempts only the parked seed slots.
            if start is not None and idx < len(start) and start[idx] == v:
                continue  # axis parked this segment — culprit line already flagged
            if idx < 3 and tlo is not None:
                v += tlo[idx]
            v *= scale
            if mn_eps is not None and v < mn_eps:
                key = (lineno, letter, scope)
                rec = worst.get(key)
                if rec is None:
                    worst[key] = [v, mn, "min"]
                elif rec[2] == "min" and v < rec[0]:
                    rec[0] = v
                _limit_hit(hits, key, seq)
            elif mx_eps is not None and v > mx_eps:
                key = (lineno, letter, scope)
                rec = worst.get(key)
                if rec is None:
                    worst[key] = [v, mx, "max"]
                elif rec[2] == "max" and v > rec[0]:
                    rec[0] = v
                _limit_hit(hits, key, seq)
    return _limit_records(worst, hits, max_report)


def check_limit_violations(segments, limits, unit_scale: float = 1.0,
                           max_report: int = 200, scope_of=None, *, arrays=None):
    """Canon motion segments against per-axis soft limits — VECTORIZED
    (2026-09-05). Contract, attribution rule and return shape are exactly
    _check_limit_violations_scalar's (read its docstring); the per-axis
    parked test, TLO add-back, unit scale and bound compares run as numpy
    column ops, and only the VIOLATING segments go through Python, in
    segment order, so the kind-locked per-(line, axis) worst record
    resolves identically. Pinned to the scalar twin by
    TestVectorizedLimitChecks. Why: ~2 s of every identity re-parse of a
    1.18 M-line program.
    """
    import numpy as np
    if not limits:
        return [], 0
    segments = list(segments)
    if not segments:
        return [], 0
    plan = []
    for idx, letter in enumerate(AXIS_LETTERS):
        b = limits.get(letter)
        if b is None:
            continue
        mn, mx = b
        scale = 1.0 if letter in _ROTARY_AXES else unit_scale
        plan.append((idx, letter, scale,
                     None if mn is None else mn - _LIMIT_EPS,
                     None if mx is None else mx + _LIMIT_EPS,
                     mn, mx))
    width = len(AXIS_LETTERS)
    end, start, unknown, tlo = _segment_arrays(segments, width) if arrays is None else arrays
    # _segment_arrays fills unknown START slots with the endpoint; the
    # identity rule compares start == end to mean PARKED, so those slots
    # must read as not-parked (None never equals a float in the scalar).
    start = np.where(unknown, np.nan, start)
    linenos = [sg[0] for sg in segments]
    seqs = [_segment_seq(sg, 4) for sg in segments]
    scopes = {}  # segment index -> its scope, asked once per violating segment
    worst = {}  # (line, axis, scope) -> [value, limit, kind]
    hits = {}
    for idx, letter, scale, mn_eps, mx_eps, mn, mx in plan:
        if idx >= width:
            continue
        raw = end[:, idx]
        parked = start[:, idx] == raw
        v = raw + tlo[:, idx] if idx < 3 else raw
        v = v * scale
        below = (~parked) & (v < mn_eps) if mn_eps is not None else None
        above = (~parked) & (v > mx_eps) if mx_eps is not None else None
        if below is not None and above is not None:
            above = above & ~below   # the scalar's elif
        either = below if above is None else (above if below is None else (below | above))
        if either is None:
            continue
        for i in np.flatnonzero(either):
            i = int(i)
            seq = seqs[i]
            if scope_of is not None and seq is not None:
                if i not in scopes:
                    scopes[i] = scope_of(seq)
                scope = scopes[i]
            else:
                scope = None
            key = (linenos[i], letter, scope)
            val = float(v[i])
            rec = worst.get(key)
            if below is not None and below[i]:
                if rec is None:
                    worst[key] = [val, mn, "min"]
                elif rec[2] == "min" and val < rec[0]:
                    rec[0] = val
            else:
                if rec is None:
                    worst[key] = [val, mx, "max"]
                elif rec[2] == "max" and val > rec[0]:
                    rec[0] = val
            _limit_hit(hits, key, seq)
    return _limit_records(worst, hits, max_report)


# The parse asks both questions of the same segments: which lines are named
# (the check, with its parked rule) and what the viewer paints (the flags, the
# raw verdict). Each pair below computes the segments' arrays or joint extremes
# once and answers both; nothing is kept past the call.
def check_and_flag(segments, limits, unit_scale=1.0, scope_of=None):
    """(records, total, flags): check_limit_violations + segment_outside_flags."""
    segments = list(segments)
    arrays = _segment_arrays(segments, len(AXIS_LETTERS)) if segments and limits else None
    records, total = check_limit_violations(segments, limits, unit_scale, scope_of=scope_of, arrays=arrays)
    return records, total, segment_outside_flags(segments, limits, unit_scale, arrays=arrays)


def check_and_flag_trsrn(segments, limits, kins_cfg, unit_scale=1.0, scope_of=None):
    """(records, total, unchecked, flags): check_limit_violations_trsrn +
    trsrn_segment_outside_flags."""
    segments = list(segments)
    keep = [s for s in segments if s[4] in (1, 2) and not (s[4] == 2 and s[5] is None)]
    extremes = None
    if keep and limits and any(limits.get(letter) is not None for letter in _TRSRN_LETTERS):
        params = {k: float(v) for k, v in ((kins_cfg or {}).get("params") or {}).items()}
        extremes = _trsrn_joint_extremes(keep, params, unit_scale, 4.0)
    records, total, unchecked = check_limit_violations_trsrn(
        segments, limits, kins_cfg, unit_scale, scope_of=scope_of, extremes=extremes)
    return records, total, unchecked, trsrn_segment_outside_flags(
        segments, limits, kins_cfg, unit_scale, extremes=extremes)


def check_and_flag_world(segments, limits, kins_cfg, unit_scale=1.0, scope_of=None):
    """(records, total, flags): check_limit_violations_world +
    world_segment_outside_flags — flags None where the kinematics has no twin."""
    segments = list(segments)
    flags = [False] * len(segments)
    records, total = check_limit_violations_world(
        segments, limits, kins_cfg, unit_scale, scope_of=scope_of, flags=flags)
    return records, total, None if records is None else flags


# ── Home and Unhome per axis (package 3a F-HOME.S2b; operator Q349-1, Q363-4;
#    Codex R363–R365) ───────────────────────────────────────────────────────
#: the effective home sequences are not all read (the reader stale, a pin
#: missing): Home per axis is closed
HOME_SEQUENCE_UNKNOWN = "Home sequence not read — Home All"


def home_targets(seqs, joint):
    """The joints LinuxCNC starts for `home(joint)` — homing.c 2.9.4
    do_home_one_joint: a NEGATIVE sequence homes every joint whose sequence
    has the same magnitude (positive ones too — [-1, 0, 1]: home(0) starts
    0 and 2), synchronised; a sequence ≥ 0 homes that joint alone. `seqs`:
    the effective sequence per joint (ini.N.home_sequence), None unread.
    Returns a frozenset, or None when a sequence it needs is unread. Pure."""
    if not (isinstance(joint, int) and 0 <= joint < len(seqs)) or seqs[joint] is None:
        return None
    s = seqs[joint]
    if s >= 0:
        return frozenset({joint})
    if any(v is None for v in seqs):
        return None
    return frozenset(i for i, v in enumerate(seqs) if abs(v) == abs(s))


def home_admission(rows, seqs, axis):
    """Home per axis (Q349-1 + Q363-4): (joint, None) when the axis has ONE
    declared joint (axis_joint_rows) AND home(joint) homes that joint alone;
    else (None, the reason) — a group names its axes and sends to Home All.
    `rows`: the mapping per wire axis {letter, joint, reason}. Pure."""
    row = rows[axis] if isinstance(axis, int) and 0 <= axis < len(rows) else None
    if row is None:
        return None, f"No axis {axis}"
    j = row.get("joint")
    if j is None:
        return None, row.get("reason") or NO_JOINT_FOR_AXIS
    targets = home_targets(seqs, j)
    if targets is None:
        return None, HOME_SEQUENCE_UNKNOWN
    if targets != {j}:
        by_joint = {r["joint"]: r["letter"] for r in rows if r.get("joint") is not None}
        names = " ".join(by_joint.get(t, f"J{t}") for t in sorted(targets))
        return None, f"Homes {names} together (HOME_SEQUENCE {seqs[j]}) — Home All"
    return j, None


def unhome_admission(rows, axis):
    """Unhome per axis: (joint, None) when the axis has ONE declared joint —
    unhoming one joint has no sequence rule (homing.c 2.9.4
    base_set_unhomed); else (None, the reason). Pure."""
    row = rows[axis] if isinstance(axis, int) and 0 <= axis < len(rows) else None
    if row is None:
        return None, f"No axis {axis}"
    if row.get("joint") is None:
        return None, row.get("reason") or NO_JOINT_FOR_AXIS
    return row["joint"], None


# ---- The controller is through with a written command (P2b-3, Codex R441) ----
# ONE decision for the start claims (gateway._release_start_claims) and the
# action observers of P2b-3: what a fresh status of the Link proves about a
# command written on it. Extracted unchanged from the start claims (Codex
# R70 VP-I30, R360 / R361 VM-I09; test_macros_gateway.py holds it there).

CONTROLLER_RCS_DONE = 1
CONTROLLER_RCS_ERROR = 3
CONTROLLER_INTERP_IDLE = 1
CONTROLLER_EXEC_DONE = 2


#: Task holds an error of an earlier command (RCS_ERROR stays until a NEWLY read
#: command, emctaskmain.cc 3396-3407): Manual is the operator's own way out
CONTROLLER_ERROR = "Controller error — choose Manual, then retry"
#: … while a joint stands outside its soft limit (on_soft_limit)
CONTROLLER_ERROR_AT_LIMIT = "Outside a soft limit — jog back inside, then retry"
#: work of an earlier command still under way or waiting (a queued MDI line)
CONTROLLER_BUSY = "Controller busy — try again"
CONTROLLER_UNREAD = "Controller state unknown — try again"


def controller_rest_refusal(fields: dict, serial: Optional[int], consts: Optional[dict] = None) -> Optional[str]:
    """None: the controller RESTS — nothing of an earlier command is under
    way or waiting, by ONE status image `fields` = {echo, state, interp_state,
    queued}; else why not (3b-2 A). Pure.

    IDLE alone proves nothing: a queued MDI line waits at IDLE
    (emctaskmain.cc 1428-1440), and handed on it is counted 0 a cycle before
    it runs (670-678). RCS_DONE is task's own overall condition (3552-3561);
    `serial`, the last command written on this channel, must have been echoed
    in the same image, else the image is the predecessor's (Codex R715
    MT715-03; the compare is LinuxCNC's own, serial_reached). RCS_ERROR is no
    rest whatever the rest shows (R746 MT746-01). An unread field refuses."""
    c = consts or {}
    state, queued, interp = fields.get("state"), fields.get("queued"), fields.get("interp_state")
    if state == c.get("RCS_ERROR", CONTROLLER_RCS_ERROR):
        return CONTROLLER_ERROR
    if state is None or queued is None or interp is None or fields.get("echo") is None or serial is None:
        return CONTROLLER_UNREAD
    if (state != c.get("RCS_DONE", CONTROLLER_RCS_DONE) or queued != 0
            or interp != c.get("INTERP_IDLE", CONTROLLER_INTERP_IDLE) or not serial_reached(fields["echo"], serial)):
        return CONTROLLER_BUSY
    return None


def controller_settling(fields: dict, serial: Optional[int], consts: Optional[dict] = None) -> bool:
    """The controller is only not THROUGH yet with a command already written:
    the interpreter idle, no line waiting, no error, but the last command
    written not echoed or task still at it. A tool-table load took 3-96 ms, an
    Abort a few, the clean-up behind a probe move without contact 305
    (measured 2026-12-22). A program, a waiting line, an error or
    a field not read is no such moment. Pure."""
    c = consts or {}
    state = fields.get("state")
    if None in (state, fields.get("queued"), fields.get("echo"), serial):
        return False
    return (state != c.get("RCS_ERROR", CONTROLLER_RCS_ERROR) and fields["queued"] == 0
            and fields.get("interp_state") == c.get("INTERP_IDLE", CONTROLLER_INTERP_IDLE)
            and (state != c.get("RCS_DONE", CONTROLLER_RCS_DONE) or not serial_reached(fields["echo"], serial)))


def controller_follow_refusal(fields: dict, serial: Optional[int], follows: int,
                              consts: Optional[dict] = None) -> Optional[str]:
    """None: the ONE line behind the gateway's own command `follows` (the
    length offset after its M6) may go out while that command runs: it is the
    last command written here (`serial`), the status echoes EXACTLY it — a
    later echo is a foreign command (Codex R717 MT717-01) —, no line waits
    and no error stands. Pure. It proves nothing about the command's own
    outcome."""
    c = consts or {}
    if fields.get("state") == c.get("RCS_ERROR", CONTROLLER_RCS_ERROR):
        return CONTROLLER_ERROR
    if fields.get("state") is None or fields.get("queued") is None or fields.get("echo") is None or serial is None:
        return CONTROLLER_UNREAD
    return None if serial == follows == fields["echo"] and fields["queued"] == 0 else CONTROLLER_BUSY


def controller_done(fields: dict, obs: dict, polled_at: float, owner_seq: int, proof_window_s: float,
                    consts: Optional[dict] = None) -> Tuple[Optional[str], Tuple[Optional[float], Optional[tuple]]]:
    """(outcome, mark) for ONE written command `obs` = {state, serial, sent_t,
    link_seq, err_since, err_proof} against a status `fields` = {echo, state,
    interp_state, queued, exec_state} read from the Link `owner_seq` by a poll
    begun at `polled_at`. Pure.

    - "done": a poll begun after the write on the SAME Link, the echo has
      reached the serial (serial_reached — LinuxCNC's signed 32-bit compare),
      RCS_DONE and the interpreter idle (task's DONE needs every queue empty).
    - "error": the command's OWN error — echo == serial, RCS_ERROR, idle,
      nothing queued, execution done — over an unbroken window of
      `proof_window_s` (two polls; a queued line moves on within a cycle).
      A LATER command's error is not this one's; a later echo alone proves
      nothing.
    - "relinked": written on an EARLIER Link — the controller quiet (idle,
      done or error, nothing queued, execution done) over the window on THIS
      Link, from a poll begun after the write.
    - None: not proven (any field unread is no proof).
    `mark` = the new (err_since, err_proof): the window's start and which
    proof it belongs to, (None, None) to restart it."""
    c = consts or {}
    rcs_done = c.get("RCS_DONE", CONTROLLER_RCS_DONE)
    rcs_error = c.get("RCS_ERROR", CONTROLLER_RCS_ERROR)
    interp_idle = c.get("INTERP_IDLE", CONTROLLER_INTERP_IDLE)
    exec_done_v = c.get("EXEC_DONE", CONTROLLER_EXEC_DONE)
    echo = fields.get("echo")
    state = fields.get("state")
    idle = fields.get("interp_state") == interp_idle
    queued = fields.get("queued")
    exec_done = fields.get("exec_state") == exec_done_v
    done = idle and state == rcs_done
    err_quiet = idle and state == rcs_error and queued == 0 and exec_done
    quiet = idle and state in (rcs_done, rcs_error) and queued == 0 and exec_done
    sent_t, serial = obs.get("sent_t"), obs.get("serial")
    since, proof_now = obs.get("err_since"), obs.get("err_proof")
    if obs.get("state") == "sent" and obs.get("link_seq") is not None and obs.get("link_seq") != owner_seq:
        proof = ("relinked", owner_seq)
        if quiet and sent_t is not None and sent_t < polled_at:
            if since is None or proof_now != proof:
                return None, (polled_at, proof)
            if polled_at - since >= proof_window_s:
                return "relinked", (since, proof_now)
            return None, (since, proof_now)
        return None, (None, None)
    seen = (obs.get("state") == "sent" and sent_t is not None and sent_t < polled_at
            and serial is not None and echo is not None)
    if seen and done and serial_reached(echo, serial):
        return "done", (since, proof_now)
    proof = ("error", owner_seq)
    if seen and err_quiet and echo == serial:
        if since is None or proof_now != proof:
            return None, (polled_at, proof)
        if polled_at - since >= proof_window_s:
            return "error", (since, proof_now)
        return None, (since, proof_now)
    return None, (None, None)
