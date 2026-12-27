"""The coordinate basis (F-G5X step 1; plans v1–v6, Codex R508–R513). PURE.

What the gateway may claim about the coordinate frame LinuxCNC's INTERPRETER
applies, against the controller STATUS the DRO and the preview read. The
status can lag the interpreter: an abort drops queued SET_G5X / G92 / TLO
messages (native: an equal-code start ran VERIFIED at X14.0904 Y10.8335
while the preview showed X10 Y10, run 20261126T143949-fgx-eq at dbd14cab).

Three quantities kept apart (MT511-01):
- the PATH: the read this LinuxCNC INSTANCE offers — PYTHON (a full component
  read through the interpreter's Python binding), DETECTOR (no [PYTHON]: only
  the bounded point detector over `#<_…>` names), UNKNOWN (no start record, or
  the INI changed since) — fixed per instance from the launcher's start record;
- the CAPABILITY of that instance's full read: untried / ok / failed / error /
  unavailable;
- the BASIS per need — CONFIRMED (a full read, nothing booked since, the same
  Link), UNCONFIRMED, INCONSISTENT — and, apart from all three, the static
  DELIVERY mode (active | interim).

The ledger books every own write's possible effect BEFORE the effect, by NML
operation (v2 §2.2, v3 §2.2, v4 §4.2); cache writers only invalidate; a read
adopts only if no booking came between (rev). Nothing here imports the
gateway or linuxcnc; the gateway feeds facts in and asks.
"""
from __future__ import annotations

import math
import re
import threading
from dataclasses import dataclass, field, replace
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Tuple

U = 2.0 ** -53                      # the binary64 unit roundoff
AXES = ("x", "y", "z", "a", "b", "c", "u", "v", "w")
ANGULAR = frozenset(("a", "b", "c"))
MM_PER_IN = 25.4

# ---------------------------------------------------------------------------
# Inputs and effects
# ---------------------------------------------------------------------------

INDEX = "index"                     # the applied fixture (_setup.origin_index)
INDEX_STORED = "index_stored"       # #5220
ORIGIN = "origin"                   # the applied active row (all axes) + rotation
G92 = "g92"                         # the applied G92/G52 vector
G92_STORED = "g92_stored"           # #5210 enable + #5211–#5219
TLO = "tlo"                         # the applied tool length offset vector
TOOLTABLE = "tooltable"             # the table incl. #5400–#5413 (never the applied TLO)
UNITS = "units"
ROWS = tuple(f"row{n}" for n in range(1, 10))   # the STORED rows G54…G59.3

ALL = frozenset((INDEX, INDEX_STORED, ORIGIN, G92, G92_STORED, TLO, TOOLTABLE, UNITS) + ROWS)
NOTHING: FrozenSet[str] = frozenset()

Effect = FrozenSet[str]


def row(n: int) -> str:
    return ROWS[n - 1]


SELECT = frozenset((INDEX, INDEX_STORED, ORIGIN))


# ---------------------------------------------------------------------------
# The MDI scan (v2 §7, v3 §7): active comments first, then the words
# ---------------------------------------------------------------------------

_ACTIVE_PY = ("py,", "pyrun,", "pyreload")
_EXPANDING = ("debug,", "print,", "log,")
_WORD = re.compile(r"([A-Za-z])\s*([-+]?\s*(?:\d+\.?\d*|\.\d+))")


def _comments(line: str) -> Tuple[Optional[str], List[str]]:
    """The line's code with its comments removed, and the comments' texts;
    code None: a comment left open or nested (an interpreter error)."""
    out, comments, i = [], [], 0
    while i < len(line):
        ch = line[i]
        if ch == ";":
            comments.append(line[i + 1:])
            break
        if ch == "(":
            close = line.find(")", i + 1)
            if close < 0:
                return None, comments
            body = line[i + 1:close]
            if "(" in body:
                return None, comments          # "Nested comment found"
            comments.append(body)
            i = close + 1
            continue
        out.append(ch)
        i += 1
    return "".join(out), comments


def comment_effect(text: str) -> Effect:
    """One comment's effect (`convert_comment`, interp_convert.cc:1499–1597):
    Python forms and ABORT open ALL; an expanding form with a NAMED parameter
    may call Python (a namedparams module) — ALL; the rest writes no
    coordinate input."""
    lc = text.lstrip().lower()
    if lc.startswith(_ACTIVE_PY) or lc.startswith("abort,"):
        return ALL
    if lc.startswith(_EXPANDING) and "#<" in lc:
        return ALL
    return NOTHING


_NOTHING_G = frozenset((0, 1, 2, 3, 4, 5, 5.1, 5.2, 5.3, 7, 8, 17, 17.1, 18, 18.1, 19, 19.1, 28, 28.1, 30, 30.1,
                        33, 33.1, 38.2, 38.3, 38.4, 38.5, 40, 41, 41.1, 42, 42.1, 53, 61, 61.1, 64, 73, 76,
                        80, 81, 82, 83, 84, 85, 86, 87, 88, 89, 90, 90.1, 91, 91.1, 93, 94, 95, 96, 97, 98, 99))
_NOTHING_M = frozenset((0, 1, 3, 4, 5, 7, 8, 9, 19, 48, 49, 50, 51, 52, 53, 60, 62, 63, 64, 65, 66, 67, 68))
_FIXTURE_G = {54: 1, 55: 2, 56: 3, 57: 4, 58: 5, 59: 6, 59.1: 7, 59.2: 8, 59.3: 9}


def _num(s: str) -> float:
    return float(s.replace(" ", ""))


#: The provenance stamp rows the GATEWAY writes: #5231+20(n-1) … +5 for
#: fixture n = 1..9. They lie in the gap #5211+20n … #5220+20n of every
#: row, which LinuxCNC 2.9.4 never reads or writes: a row is #5201+20n …
#: #5210+20n (interp_convert.cc / interp_find.cc, n = 1..9); the literal
#: 52xx/53xx numbers of the interpreter (interp_array.cc, rs274ngc_pre.cc,
#: interp_convert.cc) name none of them — #5399 is M66's, outside every row.
PROV_STAMP_PARAMS: FrozenSet[int] = frozenset(5231 + 20 * (n - 1) + k for n in range(1, 10) for k in range(6))
#: The WebUI's var-file numbers (#3000–#3999 — probe.set_vars, the
#: toolsetter sync, the #3116 skip-flag clear): user parameters, read by a
#: routine only when it runs (and that run books by its own operation),
#: never a coordinate input.
WEBUI_VAR_PARAMS: FrozenSet[int] = frozenset(range(3000, 4000))
#: every target a gateway-constructed parameter write may name and book NONE
OWN_PARAM_TARGETS: FrozenSet[int] = PROV_STAMP_PARAMS | WEBUI_VAR_PARAMS
#: the gateway's ONE spelling of an assignment: `#n=%.6f` (a finite number)
_OWN_ASSIGN = re.compile(r"#(\d+)=(-?\d+\.\d+)")


def own_param_write_effect(text: str, allowed: FrozenSet[int] = OWN_PARAM_TARGETS) -> Effect:
    """The coordinate effect of a parameter write the GATEWAY constructed —
    decided by the caller's ORIGIN (an own-write object) and this parse,
    never by a pattern on a user's MDI (that stays mdi_effect: any `#` is
    ALL, v2 §7). NOTHING only when the line is exactly space-separated
    `#n=<literal>` items in the gateway's own spelling and EVERY target n is
    in `allowed`; anything else — another word, an expression, a comment, a
    reference on the right, one target outside — ALL (fail closed)."""
    items = text.split(" ")
    if not text or any(not it for it in items):
        return ALL
    for it in items:
        m = _OWN_ASSIGN.fullmatch(it)
        if m is None or int(m.group(1)) not in allowed:
            return ALL
    return NOTHING


def own_row_write_effect(text: str, g10: str, remapped: FrozenSet[str] = frozenset()) -> Effect:
    """A G10 the GATEWAY built that carries stamp rows in its own block
    (gateway_util.wcs_unknown_words): the G10's effect and the assignments',
    each by its own rule; anything but exactly `g10`, one space and
    assignments: ALL."""
    if not g10 or not text.startswith(g10 + " "):
        return ALL
    return mdi_effect(g10, remapped) | own_param_write_effect(text[len(g10) + 1:], PROV_STAMP_PARAMS)


def mdi_effect(text: str, remapped: FrozenSet[str] = frozenset()) -> Effect:
    """The coordinate inputs ONE MDI line may change (v2 §7 + v3 §7). The
    default is ALL: a parameter write, an expression, an O-word, a user or
    remapped code, an unknown code, an unparsable line. `remapped`: the INI's
    REMAP codes, upper case ("M6", "G88.1", "T")."""
    code, comments = _comments(text)
    if code is None:
        return ALL
    eff: set = set()
    for c in comments:
        eff |= comment_effect(c)
    if eff >= ALL:
        return ALL
    if "#" in code or "[" in code:
        return ALL                             # a parameter write or an expression
    s = code.strip()
    if not s:
        return frozenset(eff)
    words = _WORD.findall(s)
    # every non-blank character must belong to a word
    if re.sub(r"\s+", "", _WORD.sub("", s)):
        return ALL
    letters = [w[0].upper() for w in words]
    if "O" in letters:
        return ALL
    gs = [_num(v) for l, v in words if l.upper() == "G"]
    ms = [_num(v) for l, v in words if l.upper() == "M"]
    vals = {l.upper(): _num(v) for l, v in words}
    for g in gs:
        key = f"G{g:g}"
        if key in remapped:
            return ALL
    for m in ms:
        if f"M{m:g}" in remapped:
            return ALL
    # every remappable WORD class of 2.9.4 (rs274ngc_pre.cc:651–666: T, S, F
    # beside the G/M codes): a configured remap is an opaque job (R518 MT-I59)
    for w in ("T", "S", "F"):
        if w in letters and w in remapped:
            return ALL
    for g in gs:
        if g in _FIXTURE_G:
            eff |= SELECT
        elif g == 10:
            lval, pval = vals.get("L"), vals.get("P")
            if lval in (2, 20):
                if pval is None or pval == 0 or pval != int(pval) or not 1 <= int(pval) <= 9:
                    eff |= set(ROWS) | SELECT
                else:
                    eff |= {row(int(pval)), ORIGIN}   # ORIGIN: the row may be the active one
            elif lval in (1, 10, 11):
                eff |= {TOOLTABLE, TLO}
            else:
                return ALL
        elif g in (92, 92.1, 92.2, 92.3, 52):
            eff |= {G92, G92_STORED}
        elif g in (43, 43.1, 43.2, 49):
            eff |= {TLO}
        elif g in (20, 21):
            eff |= {UNITS}
        elif g in _NOTHING_G:
            pass
        else:
            return ALL
    for m in ms:
        if m in (6, 61):
            eff |= {TLO, TOOLTABLE}
        elif m in (2, 30):
            eff |= SELECT | {G92, G92_STORED}
        elif m in _NOTHING_M:
            pass
        else:
            return ALL                          # M70–M73, user M100–M199, unknown
    return frozenset(eff)


# ---------------------------------------------------------------------------
# The NML-operation table (v3 §2.2 + v4 §4.2)
# ---------------------------------------------------------------------------

MODE_MANUAL, MODE_AUTO, MODE_MDI = 1, 2, 3
STATE_ESTOP, STATE_ESTOP_RESET, STATE_OFF, STATE_ON = 1, 2, 3, 4
AUTO_RUN, AUTO_PAUSE, AUTO_RESUME, AUTO_STEP = 0, 1, 2, 3

_NO_EFFECT_OPS = frozenset((
    "jog", "home", "unhome", "teleop_enable", "spindle", "flood", "mist", "feedrate", "spindleoverride",
    "rapidrate", "maxvel", "set_optional_stop", "set_block_delete", "set_feed_override", "set_spindle_override",
    "set_adaptive_feed", "set_feed_hold", "brake", "set_digital_output", "set_analog_output", "debug",
    "set_max_limit", "set_min_limit", "traj_mode", "override_limits"))
#: NR7 (native): a switch to MDI / AUTO on an empty queue changed nothing
MDI_AUTO_EMPTY_EXCEPTION_PROVEN = True
#: NR17 (owed): the dispatcher's MANUAL path (emctaskmain.cc:2125–2169)
MANUAL_EMPTY_EXCEPTION_PROVEN = False


@dataclass(frozen=True)
class OpContext:
    """What the booking knows at the write's BEGIN (the write thread)."""
    task_mode: Optional[int] = None          # the mode before the write
    interp_idle: Optional[bool] = None
    queue_empty_proven: bool = False         # §2.3: echo == last own serial, DONE, IDLE, nothing booked since
    hook_configured: bool = True             # [RS274NGC] ON_ABORT_COMMAND
    remapped: FrozenSet[str] = frozenset()


def asks_nothing(name: str, args: Sequence[Any]) -> bool:
    """Its effect is nothing, whatever the machine does: no context is read
    for it."""
    return name == "auto" and bool(args) and args[0] in (AUTO_RESUME, AUTO_PAUSE)


def op_effect(name: str, args: Sequence[Any], ctx: OpContext) -> Effect:
    """The coordinate inputs ONE controller write may change — classified by
    the NML operation, never by the web command that wrote it. Unknown: ALL."""
    if name == "mdi":
        return mdi_effect(str(args[0]) if args else "", ctx.remapped)
    if name == "auto":
        sub = args[0] if args else None
        if sub == AUTO_RUN:
            return ALL
        if sub == AUTO_STEP:
            return ALL if ctx.interp_idle is not False else NOTHING   # a step from idle starts a program
        if asks_nothing(name, args):
            return NOTHING
        return ALL
    if name == "abort":
        # Interp::reset; in AUTO the state restore re-selects G5x/G43/G92
        # (interp_convert.cc:2857–2895); emcAbortCleanup runs the hook
        if ctx.hook_configured or ctx.task_mode in (None, MODE_AUTO):
            return ALL
        return NOTHING if ctx.queue_empty_proven else ALL
    if name == "state":
        target = args[0] if args else None
        return NOTHING if target == STATE_ON else ALL
    if name == "mode":
        target = args[0] if args else None
        if target == MODE_MANUAL and ctx.task_mode == MODE_MANUAL:
            return NOTHING                           # the dispatcher's MANUAL path does not run
        if target in (MODE_MDI, MODE_AUTO):          # also a forced switch into the same mode
            return NOTHING if (MDI_AUTO_EMPTY_EXCEPTION_PROVEN and ctx.queue_empty_proven) else ALL
        if target == MODE_MANUAL:
            if ctx.task_mode == MODE_MANUAL:
                return NOTHING
            return NOTHING if (MANUAL_EMPTY_EXCEPTION_PROVEN and ctx.queue_empty_proven) else ALL
        return ALL
    if name in ("task_plan_synch", "program_open", "reset_interpreter"):
        return ALL
    if name in ("tool_offset", "load_tool_table"):
        return frozenset((TOOLTABLE,))
    if name in _NO_EFFECT_OPS or name.startswith("jog") or name.startswith("spindle"):
        return NOTHING
    return ALL


# ---------------------------------------------------------------------------
# The read values and the ledger
# ---------------------------------------------------------------------------

Vec = Tuple[float, ...]


@dataclass(frozen=True)
class ReadValues:
    """A completed read, in MACHINE units for lengths, degrees for angles.
    `full`: a component read (PYTHON) — only it can confirm."""
    link_seq: int
    read_id: str
    at: float
    full: bool
    index: Optional[int] = None              # applied
    index_stored: Optional[int] = None
    origin: Optional[Vec] = None             # applied active row, 9 axes
    rotation: Optional[float] = None         # applied R
    g92: Optional[Vec] = None                # applied
    tlo: Optional[Vec] = None                # applied
    rows: Mapping[int, Vec] = field(default_factory=dict)        # stored, 9 axes + R (10)
    g92_stored: Optional[Vec] = None         # #5210 enable + 9
    position: Optional[Vec] = None           # the machine position the read was bound to
    program_point: Optional[Vec] = None      # the interpreter's program point (machine units)


@dataclass(frozen=True)
class Snapshot:
    rev: int = 0
    link_seq: Optional[int] = None
    values: Optional[ReadValues] = None
    open: FrozenSet[str] = ALL
    inconsistent: Mapping[str, str] = field(default_factory=dict)   # input → finding text
    point: Optional[Tuple[Vec, int, int, float]] = None              # (position, rev, link, at): DETECTOR agreement
    #: nothing booked since the last adopted read on this Link (v3 §2.3's
    #: "nothing booked in the ledger since the last confirmed read") — a
    #: need-restricted read leaves other inputs open, so `open` cannot say it
    quiet: bool = False
    #: why the last full read left inputs it READ unconfirmed (v6 §4.2: the
    #: XY self-check outside |R| <= 360 deg is UNPROVEN, never a finding)
    unproven: Optional[str] = None


CONFIRMED, UNCONFIRMED, INCONSISTENT = "CONFIRMED", "UNCONFIRMED", "INCONSISTENT"


class Ledger:
    """ONE immutable snapshot replaced under a lock. `book` runs in the
    write thread BEFORE the effect; `adopt` binds a read to the rev it began
    at — a booking between makes it adopt nothing."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._s = Snapshot()

    def snapshot(self) -> Snapshot:
        with self._lock:
            return self._s

    def book(self, effect: Effect, why: str = "") -> int:
        """An own write may change `effect`. Empty: nothing, the rev stays."""
        with self._lock:
            if not effect:
                return self._s.rev
            inc = {k: v for k, v in self._s.inconsistent.items() if k not in effect}
            self._s = replace(self._s, rev=self._s.rev + 1, open=self._s.open | effect, inconsistent=inc,
                              point=None, quiet=False)
            return self._s.rev

    def link(self, seq: Optional[int]) -> None:
        """A Link published: values of another Link confirm nothing."""
        with self._lock:
            if seq != self._s.link_seq:
                # a new Link starts UNCONFIRMED: an old finding is no finding
                # of this Link (R518 MT-I61) — its read values stay as
                # history, bound to their own Link
                self._s = replace(self._s, rev=self._s.rev + 1, link_seq=seq, open=ALL, point=None, quiet=False,
                                  inconsistent={})

    def adopt(self, values: ReadValues, findings: Mapping[str, str], rev0: int,
              covers: Optional[Iterable[str]] = None, unproven: Optional[str] = None) -> bool:
        """Adopt a completed read in ONE step under the lock: only if no
        booking came since `rev0` and the Link is the read's. A FULL read
        confirms exactly the inputs it COVERS (default: what it read —
        `read_covers`); the rest keep their state, rows of an earlier read
        that nothing re-opened stay with it. A DETECTOR read confirms
        nothing — it only records its findings."""
        with self._lock:
            s = self._s
            if s.rev != rev0 or values.link_seq != s.link_seq:
                return False
            if values.full:
                cov = frozenset(read_covers(values) if covers is None else covers)
                old = s.values if (s.values is not None and s.values.full
                                   and s.values.link_seq == values.link_seq) else None
                if old is not None:
                    kept = {n: r for n, r in old.rows.items() if row(n) not in s.open and n not in values.rows}
                    values = replace(values, rows={**kept, **dict(values.rows)})
                inc = {k: v for k, v in s.inconsistent.items() if k not in cov}
                inc.update(findings)
                self._s = replace(s, rev=s.rev + 1, values=values, open=s.open - cov, inconsistent=inc,
                                  point=None, quiet=True, unproven=unproven)
            else:
                inc = dict(s.inconsistent)
                inc.update(findings)
                self._s = replace(s, rev=s.rev + 1, inconsistent=inc)
            return True

    def point_statement(self, position: Vec, rev: int, at: float) -> bool:
        """The DETECTOR's agreement: bound to (position, rev, Link)."""
        with self._lock:
            if self._s.rev != rev:
                return False
            lk = self._s.link_seq if self._s.link_seq is not None else -1
            self._s = replace(self._s, point=(tuple(position), rev, lk, at))
            return True


def read_covers(v: ReadValues) -> FrozenSet[str]:
    """The inputs a full read READ (a need-restricted read covers its need
    only: a row it did not read stays open — advisor 2026-11-26 on stage 1)."""
    out = {UNITS}
    if v.index is not None:
        out.add(INDEX)
    if v.index_stored is not None:
        out.add(INDEX_STORED)
    if v.origin is not None and v.rotation is not None:
        out.add(ORIGIN)
    if v.g92 is not None:
        out.add(G92)
    if v.g92_stored is not None:
        out.add(G92_STORED)
    if v.tlo is not None:
        out.add(TLO)
    out |= {row(n) for n in v.rows if 1 <= n <= 9}
    return frozenset(out)


def classify(s: Snapshot, need: Iterable[str], link_seq: Optional[int]) -> str:
    need = frozenset(need)
    if any(k in s.inconsistent for k in need):
        return INCONSISTENT
    v = s.values
    if v is None or not v.full or s.link_seq != link_seq or v.link_seq != link_seq or (need & s.open):
        return UNCONFIRMED
    return CONFIRMED


def point_statement_holds(s: Snapshot, position: Sequence[float], link_seq: Optional[int],
                          bound: float) -> bool:
    """v4 §3.2: an agreement holds only at its machine position, its rev
    and its Link — a jog ends it."""
    if s.point is None:
        return False
    pos, rev, lk, _at = s.point
    if rev != s.rev or lk != (link_seq if link_seq is not None else -1):
        return False
    return all(abs(float(a) - float(b)) <= bound for a, b in zip(pos, position))


def need_display() -> FrozenSet[str]:
    return frozenset((INDEX, ORIGIN, G92, TLO))


def need_start(rows_selected: Iterable[int]) -> FrozenSet[str]:
    return frozenset((INDEX, INDEX_STORED, ORIGIN, G92, G92_STORED, TLO, UNITS)) | {row(n) for n in rows_selected}


def need_touchoff(target: int) -> FrozenSet[str]:
    return frozenset((INDEX, ORIGIN, G92, G92_STORED, TLO, UNITS, row(target)))


# ---------------------------------------------------------------------------
# PATH, CAPABILITY, DELIVERY (MT511-01, MT512-02)
# ---------------------------------------------------------------------------

PATH_PYTHON, PATH_DETECTOR, PATH_UNKNOWN = "python", "detector", "unknown"
CAP_UNTRIED, CAP_OK, CAP_FAILED, CAP_ERROR, CAP_UNAVAILABLE = "untried", "ok", "failed", "error", "unavailable"
OUT_OK, OUT_TRANSPORT, OUT_JOB_ERROR, OUT_PLUGIN_UNINIT = "ok", "transport", "job_error", "plugin_uninit"
DELIVERY_ACTIVE, DELIVERY_INTERIM = "active", "interim"
PLUGIN_UNINIT_TEXT = "Python plugin not initialized"   # interp_python.cc:282


def record_path(record: Optional[Mapping[str, Any]], instance: Optional[Sequence[int]],
                instance_start_wall: Optional[float]) -> Tuple[str, str]:
    """The PATH a launcher START RECORD gives this instance (v6 §2.1):
    (path, why). The record belongs to exactly this instance; its mtime must
    not be newer than the instance's start (the stated limit: a replacement
    with an OLD mtime during LinuxCNC's own start is not detected); hash,
    TOPLEVEL and metadata come from ONE read of the effective INI."""
    if not record:
        return PATH_UNKNOWN, "no start record"
    if instance is None or list(record.get("instance") or ()) != list(instance):
        return PATH_UNKNOWN, "the start record is another instance's"
    if not record.get("sha256") or record.get("mtime") is None:
        return PATH_UNKNOWN, "the start record is incomplete"
    if instance_start_wall is None or float(record["mtime"]) > float(instance_start_wall):
        return PATH_UNKNOWN, "the INI changed after LinuxCNC started"
    return (PATH_PYTHON if record.get("python_toplevel") else PATH_DETECTOR), "start record"


def current_path(start_path: str, record_sha: Optional[str], current_sha: Optional[str],
                 latched_unknown: bool) -> Tuple[str, bool]:
    """The PATH NOW: the start record's, unless the INI's bytes differ from
    the recorded ones — then UNKNOWN, LATCHED until a new instance (R513: a
    hash that matches again later does not lift it). (path, latched)."""
    if latched_unknown:
        return PATH_UNKNOWN, True
    if start_path == PATH_UNKNOWN:
        return PATH_UNKNOWN, False
    if current_sha is None or record_sha is None or current_sha != record_sha:
        return PATH_UNKNOWN, True
    return start_path, False


def next_capability(cap: str, outcome: str) -> str:
    return {OUT_OK: CAP_OK, OUT_TRANSPORT: CAP_FAILED, OUT_JOB_ERROR: CAP_ERROR,
            OUT_PLUGIN_UNINIT: CAP_UNAVAILABLE}.get(outcome, cap)


#: LinuxCNC keeps 254 characters of an operator text (a 255-byte buffer;
#: measured natively, the NR runs 20261129T150413 / T150605: every plugin
#: error of the job's first line arrived cut at 254)
TEXT_CAP = 254


def plugin_uninit(text: str, lines: Sequence[str] = ()) -> bool:
    """The plugin did not start (`py_execute(<code>): Python plugin not
    initialized`, interp_python.cc:282): the full reason anywhere, or — the
    text cut at LinuxCNC's cap behind the job's own long line — the echo of
    ONE OF THE JOB'S LINES followed by a prefix of ": Python plugin not
    initialized" of at least ": P". A traceback (the echo, then ":\n") or a
    text cut before the reason is no init failure (stays `error`)."""
    t = str(text)
    if PLUGIN_UNINIT_TEXT in t:
        return True
    if len(t) < TEXT_CAP:
        return False
    reason = ": " + PLUGIN_UNINIT_TEXT
    for ln in lines:
        if not ln.startswith(";py,"):
            continue
        head = "py_execute(" + ln[len(";py,"):] + ")"
        if t.startswith(head):
            rest = t[len(head):]
            if len(rest) >= 3 and reason.startswith(rest):
                return True
    return False


def job_outcome(completion_error: bool, transport_ok: bool, texts: Iterable[str],
                lines: Sequence[str] = ()) -> str:
    """Classify a full read's end by the job's OWN completion, not by a
    message text alone (a second reader can take the text); `lines`: the
    job's own lines, whose echo identifies a cut init-failure text."""
    if completion_error:
        if any(plugin_uninit(t, lines) for t in texts):
            return OUT_PLUGIN_UNINIT
        return OUT_JOB_ERROR
    return OUT_OK if transport_ok else OUT_TRANSPORT


def may_attempt_full(path: str, cap: str, deliberate: bool) -> bool:
    """A full read may be written: PYTHON only; never after `unavailable`;
    after `error` only on a deliberate action (Offsets → Read)."""
    if path != PATH_PYTHON or cap == CAP_UNAVAILABLE:
        return False
    if cap == CAP_ERROR:
        return deliberate
    return True


def may_detect(path: str) -> bool:
    """The `#<_…>` detector — ONLY on a DETECTOR path (no plugin that could
    shadow a name); never on PYTHON or UNKNOWN, in any capability state."""
    return path == PATH_DETECTOR


def delivery_mode(value: Optional[str]) -> Tuple[str, Optional[str]]:
    """[DISPLAY] WEBUI_COORD_PROTECTION: exactly `interim` selects the
    interim; anything else is `active` (an invalid value named)."""
    v = (value or "").strip().lower()
    if v in ("", DELIVERY_ACTIVE):
        return DELIVERY_ACTIVE, None
    if v == DELIVERY_INTERIM:
        return DELIVERY_INTERIM, None
    return DELIVERY_ACTIVE, f"WEBUI_COORD_PROTECTION={value!r} is neither active nor interim"


# ---------------------------------------------------------------------------
# Tolerance (v4 §5, v5 §4, v6 §4)
# ---------------------------------------------------------------------------

ANGLE_DOMAIN_DEG = 360.0


def q_debug(printed_unit_mm: float, machine_unit_mm: float) -> float:
    """Half the `%.6f` quantum of a printed value, in machine units."""
    return 0.5e-6 * printed_unit_mm / machine_unit_mm


def e_component(a: float, b: float) -> float:
    return 4.0 * U * (abs(a) + abs(b))


def e_point(operands: Iterable[float]) -> float:
    return 32.0 * U * sum(abs(float(o)) for o in operands)


def e_theta(theta_deg: float, rho: float) -> float:
    """One rotation where the canon (`r*M_PI/180.0`, emccanon.cc:174–185) and
    the interpreter (`r*(M_PI/180.)`, interp_internal.hh:45) paths meet."""
    return (4.0 * U * abs(math.radians(theta_deg)) + 4.0 * U) * rho


def angle_in_domain(theta_deg: Optional[float]) -> bool:
    return theta_deg is not None and math.isfinite(theta_deg) and abs(theta_deg) <= ANGLE_DOMAIN_DEG


def finite(*vals: Optional[float]) -> bool:
    return all(v is not None and math.isfinite(float(v)) for v in vals)


# ---------------------------------------------------------------------------
# Mirrors of LinuxCNC's own arithmetic
# ---------------------------------------------------------------------------

def canon_d2r(deg: float) -> float:
    return deg * math.pi / 180.0                 # emccanon.cc:175 — (r)*M_PI/180.0


def interp_d2r(deg: float) -> float:
    return deg * (math.pi / 180.0)               # interp_internal.hh:45 — r * (M_PI / 180.)


def canon_rotate(x: float, y: float, theta_deg: float) -> Tuple[float, float]:
    t = canon_d2r(theta_deg)
    return x * math.cos(t) - y * math.sin(t), x * math.sin(t) + y * math.cos(t)


def interp_rotate(x: float, y: float, theta_deg: float) -> Tuple[float, float]:
    t = interp_d2r(theta_deg)
    return x * math.cos(t) - y * math.sin(t), x * math.sin(t) + y * math.cos(t)


def canon_unoffset(pos: Vec, tlo: Vec, g5x: Vec, rot_deg: float, g92: Vec) -> Vec:
    """emccanon.cc:226–239 on the STATUS's offsets: the program point the
    status implies for `pos` (already minus the external offset)."""
    r = [p - t for p, t in zip(pos, tlo)]
    r = [p - o for p, o in zip(r, g5x)]
    r[0], r[1] = canon_rotate(r[0], r[1], -rot_deg)
    return tuple(p - g for p, g in zip(r, g92))


def interp_forward(cur: Vec, g92: Vec, origin: Vec, tlo: Vec, rot_deg: float) -> Vec:
    """The interpreter's own machine point (`#<_abs_…>`,
    interp_namedparams.cc:725–762): rotate(cur + G92) + origin + TLO."""
    x, y = interp_rotate(cur[0] + g92[0], cur[1] + g92[1], rot_deg)
    out = [x + origin[0] + tlo[0], y + origin[1] + tlo[1]]
    out += [cur[i] + g92[i] + origin[i] + tlo[i] for i in range(2, len(cur))]
    return tuple(out)


# ---------------------------------------------------------------------------
# Compares
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Finding:
    input: str
    text: str


def point_compare(program_point: Vec, axes: Sequence[int], pos: Vec, eoff: Vec, tlo: Vec, g5x: Vec, rot: float,
                  g92: Vec, q: float) -> Tuple[Optional[List[str]], Optional[str]]:
    """The DETECTOR's point compare (v4 §3, v6 §4): the interpreter's program
    point against canon's unoffset mirrored on STAT — X and Y together. All
    values in machine units. (differing axis letters | [] agree, UNPROVEN
    reason for XY outside the angle domain). Agreement confirms nothing."""
    vals = list(program_point) + list(pos) + list(eoff) + list(tlo) + list(g5x) + list(g92) + [rot]
    if not finite(*vals):
        return None, "a value is not finite"
    base = [p - e for p, e in zip(pos, eoff)]
    ps = canon_unoffset(tuple(base), tlo, g5x, rot, g92)
    differ: List[str] = []
    unproven = None
    for i in axes:
        if i in (0, 1):
            continue
        s_ops = (pos[i], eoff[i], tlo[i], g5x[i], g92[i])
        if abs(program_point[i] - ps[i]) > q + e_point(s_ops):
            differ.append(AXES[i].upper())
    if 0 in axes or 1 in axes:
        if not angle_in_domain(rot):
            unproven = "Rotation outside the checked range"
        else:
            s_ops = [pos[j] for j in (0, 1)] + [eoff[j] for j in (0, 1)] + [tlo[j] for j in (0, 1)] \
                    + [g5x[j] for j in (0, 1)] + [g92[j] for j in (0, 1)]
            rho = sum(abs(base[j] - tlo[j] - g5x[j]) for j in (0, 1))
            bound = q + e_point(s_ops) + 4.0 * U * rho
            for j in (0, 1):
                if j in axes and abs(program_point[j] - ps[j]) > bound:
                    differ.append(AXES[j].upper())
    return differ, unproven


def tlo_flag_finding(interp_tool_offset_flag: Optional[float], stat_tlo: Vec) -> Optional[str]:
    """v6 §6: `#<_tool_offset>` against STAT's TLO — a named finding of its
    own (the compensated first-TLO case agrees at the point)."""
    if interp_tool_offset_flag is None:
        return None
    interp_on = bool(interp_tool_offset_flag)
    stat_on = any(float(v) != 0.0 for v in stat_tlo)
    if interp_on and not stat_on:
        return "Tool length: interpreter applied · status none"
    if stat_on and not interp_on:
        return "Tool length: interpreter none · status applied"
    return None


def full_compare(read: ReadValues, axes: Sequence[int], stat_index: int, stat_g5x: Vec, stat_rot: float,
                 stat_g92: Vec, stat_tlo: Vec, q: float = 0.0) -> Dict[str, str]:
    """A FULL read's components against STAT (v5 §1.1): input → finding.
    Component bounds; `q` the read's print quantum (0 for `%r`)."""
    out: Dict[str, str] = {}
    if read.index != stat_index:
        out[INDEX] = f"Interpreter: {fixture_name(read.index)} · Status: {fixture_name(stat_index)}"

    def vec(name: str, a: Optional[Vec], b: Vec, label: str) -> None:
        if a is None:
            out[name] = f"{label} not read"
            return
        for i in axes:
            if not finite(a[i], b[i]) or abs(a[i] - b[i]) > q + e_component(a[i], b[i]):
                out[name] = (f"{label} {AXES[i].upper()}: interpreter {fmt(a[i])} · status {fmt(b[i])}")
                return
    vec(ORIGIN, read.origin, stat_g5x, fixture_name(read.index))
    if ORIGIN not in out and (read.rotation is None or not finite(read.rotation, stat_rot)
                              or abs(read.rotation - stat_rot) > q + e_component(read.rotation, stat_rot)):
        out[ORIGIN] = f"Rotation: interpreter {fmt(read.rotation)} · status {fmt(stat_rot)}"
    vec(G92, read.g92, stat_g92, "G92")
    vec(TLO, read.tlo, stat_tlo, "Tool length")
    return out


def fixture_name(index: Optional[int]) -> str:
    names = {1: "G54", 2: "G55", 3: "G56", 4: "G57", 5: "G58", 6: "G59", 7: "G59.1", 8: "G59.2", 9: "G59.3"}
    return names.get(index or 0, "G5x?")


def fmt(v: Optional[float]) -> str:
    return "?" if v is None else f"{v:.4f}".rstrip("0").rstrip(".") if math.isfinite(v) else str(v)


def decode_coord_system(v: float) -> Optional[int]:
    """`#<_coord_system>` (interp_namedparams.cc:571–575): 540…590, 591…593."""
    iv = int(round(v))
    if abs(v - iv) > 1e-6:
        return None
    if 540 <= iv <= 590 and iv % 10 == 0:
        return (iv - 530) // 10
    if 591 <= iv <= 593:
        return iv - 584
    return None


# ---------------------------------------------------------------------------
# L20's full after-effect (v6 §1, Codex R513: 2.560 cases agree)
# ---------------------------------------------------------------------------

def l20_after(requested: Mapping[int, float], p: Vec, origin_a: Vec, row_s: Vec, g92_a: Vec, g92_s_eff: Vec,
              rot: float) -> Vec:
    """The work point AFTER `G10 L20 P<active>` with `requested` {axis
    index: value}, in machine units, R_a = R_s = rot (v6 §1.1's table). The
    short form "an unnamed axis keeps its stored value" holds for non-XY
    axes and for neither X nor Y; with one of X/Y named the plane couples."""
    d_o = [origin_a[i] - row_s[i] for i in range(len(p))]
    out = list(p)
    for i in range(2, len(p)):
        if i in requested:
            out[i] = requested[i] + (g92_s_eff[i] - g92_a[i])
        else:
            out[i] = p[i] + d_o[i]
    rx, ry = interp_rotate(d_o[0], d_o[1], -rot)          # Rot(−R)·ΔO_xy
    has_x, has_y = 0 in requested, 1 in requested
    if has_x:
        out[0] = requested[0] + (g92_s_eff[0] - g92_a[0])
    if has_y:
        out[1] = requested[1] + (g92_s_eff[1] - g92_a[1])
    if not has_x:
        out[0] = p[0] + rx
    if not has_y:
        out[1] = p[1] + ry
    return tuple(out)


def touchoff_refusal(requested: Mapping[int, float], axes: Sequence[int], p: Vec, origin_a: Vec, rot_a: float,
                     row_s: Vec, rot_s: float, g92_a: Vec, g92_s_eff: Vec) -> Optional[str]:
    """The touch-off's own L20 terms on a CONFIRMED read (v5 §5, v6 §1.2) —
    each with its own reason, none an interpreter/status contradiction:
    L20-R, L20-G92 (requested axes only), L20-ROW (no unrequested coordinate
    moves; never "healing"). None: admitted by these terms."""
    vals = list(p) + list(origin_a) + list(row_s) + list(g92_a) + list(g92_s_eff) + [rot_a, rot_s]
    vals += list(requested.values())
    if not finite(*vals):
        return "Touch-off refused — a coordinate value is not finite"
    if abs(rot_a - rot_s) > e_component(rot_a, rot_s):
        return "Touch-off refused — stored rotation not in effect"
    if (0 in axes or 1 in axes) and not angle_in_domain(rot_s):
        return "Touch-off refused — rotation outside the checked range"
    for i in requested:
        if abs(g92_s_eff[i] - g92_a[i]) > e_component(g92_s_eff[i], g92_a[i]):
            return "Touch-off refused — G92 parameters differ from G92 in effect"
    after = l20_after(requested, p, origin_a, row_s, g92_a, g92_s_eff, rot_s)
    for i in axes:
        if i in requested:
            continue
        ops = (p[i], origin_a[i], row_s[i])
        bound = e_point(ops) + (e_theta(rot_s, abs(origin_a[0] - row_s[0]) + abs(origin_a[1] - row_s[1]))
                                if i in (0, 1) else 0.0)
        if abs(after[i] - p[i]) > bound:
            return f"Touch-off refused — would also change {AXES[i].upper()}"
    return None


# ---------------------------------------------------------------------------
# The publication binding (v4 §2.4, R511)
# ---------------------------------------------------------------------------

def publication_refusal(read: ReadValues, axes: Sequence[int], pub_index: int, active_patch: Vec,
                        pub_g92: Vec, pub_tlo: Vec, later_rows: Mapping[int, Vec], q_patch: float,
                        q_read: float = 0.0) -> Optional[str]:
    """Is the publication built from the values the interpreter has? Its
    initial state against the read's APPLIED values; the patched rows of
    every system the program selects LATER (the active one too, when it is
    re-selected after another) against the read's STORED rows."""
    if read.index != pub_index:
        return "publication built for another fixture"
    if read.origin is None or read.g92 is None or read.tlo is None:
        return "coordinates not read"
    for i in axes:
        a, b = read.origin[i], active_patch[i]
        if abs(a - b) > q_patch + q_read + e_component(a, b):
            return f"publication built from another {fixture_name(pub_index)} {AXES[i].upper()}"
        if abs(read.g92[i] - pub_g92[i]) > q_read + e_component(read.g92[i], pub_g92[i]):
            return "publication built from another G92"
        if abs(read.tlo[i] - pub_tlo[i]) > q_read + e_component(read.tlo[i], pub_tlo[i]):
            return "publication built from another tool length"
    if read.rotation is not None and len(active_patch) > 9:
        if abs(read.rotation - active_patch[9]) > q_patch + q_read + e_component(read.rotation, active_patch[9]):
            return f"publication built from another {fixture_name(pub_index)} rotation"
    for n, patch in later_rows.items():
        stored = read.rows.get(n)
        if stored is None:
            return f"{fixture_name(n)} table not read"
        for i in list(axes) + ([9] if len(patch) > 9 and len(stored) > 9 else []):
            if abs(stored[i] - patch[i]) > q_patch + q_read + e_component(stored[i], patch[i]):
                return f"publication built from another {fixture_name(n)} table"
    return None


# ---------------------------------------------------------------------------
# The reason a start / caller sees (af48's seam consumes this)
# ---------------------------------------------------------------------------

def basis_reason(s: Snapshot, need: Iterable[str], link_seq: Optional[int], path: str, cap: str) -> Optional[str]:
    """None: the need is CONFIRMED. Else the reason (≤ 60 characters), the
    finding first. The contract af48's `_coord_basis_unconfirmed()` reads."""
    need = frozenset(need)
    cls = classify(s, need, link_seq)
    # the PATH first: only a PYTHON path can hold a confirmation (R518
    # MT-I60 — an UNKNOWN latch never leaves an old one standing)
    if cls == CONFIRMED and path == PATH_PYTHON:
        return None
    if cls == INCONSISTENT:
        for k in sorted(need):
            if k in s.inconsistent:
                return s.inconsistent[k]
    if (s.unproven and path == PATH_PYTHON and s.values is not None and s.values.link_seq == link_seq
            and need & s.open & frozenset((ORIGIN, G92, TLO))):
        return s.unproven
    if path == PATH_DETECTOR:
        return "Coordinates not confirmed — no full read here"
    if path != PATH_PYTHON:
        return "Coordinate read unknown — restart LinuxCNC"
    if cap == CAP_UNAVAILABLE:          # the plugin did not start: only a new LinuxCNC session helps
        return "Full coordinate read unavailable — restart LinuxCNC"
    if cap == CAP_ERROR:                # the job raised: Offsets → Read is the agreed retry (v5 §2.2)
        return "Full coordinate read failed — read again in Offsets"
    if cap == CAP_FAILED:
        return "Full coordinate read failed — no reply"
    return "Coordinate basis not confirmed"


# ---------------------------------------------------------------------------
# The read jobs and their replies (v3 §3, v4 §5, v5 §2)
# ---------------------------------------------------------------------------

LINE_BOUND = 240                     # sent AND worst-case printed (NR-src)
DEBUG_VALUE_WIDTH = 18               # sign + 9 digits + '.' + 6 + space: |v| < 1e9
DEBUG_RANGE = 1e9
PY_VALUE_WIDTH = 25                  # repr of a double ≤ 24 + space
HEADER_WIDTH = 26                    # "F5X" + 16 hex + " " + "pp/nn" + " "


def pack(refs: Sequence[str], prefix_len: int, ref_cost, value_width: int, suffix_len: int) -> List[List[str]]:
    """Greedy packing under BOTH bounds (sent bytes, worst-case printed)."""
    lines: List[List[str]] = []
    cur: List[str] = []
    for r in refs:
        trial = cur + [r]
        sent = prefix_len + sum(ref_cost(x) for x in trial) + suffix_len
        printed = HEADER_WIDTH + value_width * len(trial) + 3
        if cur and (sent > LINE_BOUND or printed > LINE_BOUND):
            lines.append(cur)
            cur = [r]
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def debug_lines(refs: Sequence[str], nonce: str) -> List[str]:
    """The DETECTOR job: `(DEBUG,F5X<nonce> p/n %.6f<ref> … END)`."""
    groups = pack(refs, len("(DEBUG,F5X") + len(nonce) + len(" 00/00 %.6f"), lambda x: len(x) + 1,
                  DEBUG_VALUE_WIDTH, len("END)"))
    n = len(groups)
    return [f"(DEBUG,F5X{nonce} {i + 1}/{n} %.6f" + " ".join(g) + " END)" for i, g in enumerate(groups)]


def python_lines(fields: Sequence[str], nonce: str) -> List[str]:
    """The FULL job (v5 §2.1, measured form): fixed generated field accesses
    of `this`, no client text, no named built-in."""
    pre = ";py,import emccanon;emccanon.MESSAGE('F5X" + nonce + " 00/00 "
    groups = pack(fields, len(pre), lambda x: len("this.") + len(x) + 1 + 3, PY_VALUE_WIDTH, len("END'%())"))
    n = len(groups)
    out = []
    for i, g in enumerate(groups):
        fmt_s = " ".join("%r" for _ in g)
        args = ",".join(f"this.{f}" for f in g) + ("," if len(g) == 1 else "")
        out.append(f";py,import emccanon;emccanon.MESSAGE('F5X{nonce} {i + 1}/{n} {fmt_s} END'%({args}))")
    return out


_REPLY = re.compile(r"^\s*F5X([0-9a-f]{16})\s+(\d+)/(\d+)\s+(.*?)\s*END\s*$", re.IGNORECASE)
_REPLY_HEAD = re.compile(r"^\s*F5X([0-9a-f]{16})\s", re.IGNORECASE)


@dataclass
class Collector:
    """The reply side of ONE read (v3 §3.3): registered before the first
    write; the poller feeds every operator-display text; complete = every
    part once with END. Values are range-checked after parsing (END proves
    completeness only)."""
    nonce: str
    parts: int
    debug: bool
    got: Dict[int, List[float]] = field(default_factory=dict)
    failure: Optional[str] = None

    def feed(self, text: str) -> bool:
        """True: the text was this read's (consumed)."""
        m = _REPLY.match(str(text))
        if not m:
            h = _REPLY_HEAD.match(str(text))
            if h and h.group(1).lower() == self.nonce.lower():
                self.failure = "reply unreadable"      # this read's, cut off (no END)
                return True
            return False
        if m.group(1).lower() != self.nonce.lower():
            return False
        part, n = int(m.group(2)), int(m.group(3))
        if n != self.parts or not 1 <= part <= n or part in self.got:
            self.failure = "reply unreadable"
            return True
        try:
            vals = [float(t) for t in m.group(4).split()]
        except ValueError:
            self.failure = "reply unreadable"
            return True
        if self.debug and any(math.isfinite(v) and abs(v) >= DEBUG_RANGE for v in vals):
            self.failure = "reply unreadable"
            return True
        self.got[part] = vals
        return True

    def complete(self) -> bool:
        return self.failure is None and len(self.got) == self.parts

    def values(self) -> List[float]:
        return [v for i in range(1, self.parts + 1) for v in self.got.get(i, [])]


# ---------------------------------------------------------------------------
# The read JOB — provenance is the object, never the text (v3 §3.1, MT509-02)
# ---------------------------------------------------------------------------

#: the interpreter's applied fields per axis (interpmodule.cc:910–1011)
_PY_ORIGIN = ("origin_offset_x", "origin_offset_y", "origin_offset_z", "AA_origin_offset", "BB_origin_offset",
              "CC_origin_offset", "u_origin_offset", "v_origin_offset", "w_origin_offset")
_PY_G92 = ("axis_offset_x", "axis_offset_y", "axis_offset_z", "AA_axis_offset", "BB_axis_offset",
           "CC_axis_offset", "u_axis_offset", "v_axis_offset", "w_axis_offset")
_PY_TLO = ("tool_offset.tran.x", "tool_offset.tran.y", "tool_offset.tran.z", "tool_offset.a", "tool_offset.b",
           "tool_offset.c", "tool_offset.u", "tool_offset.v", "tool_offset.w")
_PY_CURRENT = ("current_x", "current_y", "current_z", "AA_current", "BB_current", "CC_current", "u_current",
               "v_current", "w_current")
_PY_INT = frozenset(("origin_index", "length_units"))     # printed with %d (the NR-src form)
LINEAR = (0, 1, 2, 6, 7, 8)
#: CANON_UNITS_INCHES 1, _MM 2, _CM 3 (canon.hh) → mm per program unit
_PROGRAM_UNIT_MM = {1: 25.4, 2: 1.0, 3: 10.0}


def row_base(n: int) -> int:
    """The stored row n's parameter base (#5221 = G54 X … #5230 = G54 R)."""
    return 5200 + 20 * n


@dataclass(frozen=True, eq=False)
class ReadJob:
    """ONE generated read: its lines, nonce and the field each value is.
    `eq=False`: identity — the booking exempts exactly this object (v3
    §3.1), never a line that only looks like it. `full`: the PYTHON job (a
    component read that can confirm); else the DETECTOR's DEBUG job."""
    nonce: str
    full: bool
    lines: Tuple[str, ...]
    fields: Tuple[Tuple[str, ...], ...]       # per line, in value order
    axes: Tuple[int, ...]
    rows: Tuple[int, ...]

    def owns(self, name: str, args: Sequence[Any]) -> bool:
        return name == "mdi" and bool(args) and str(args[0]) in self.lines


def _py_lines(fields: Sequence[str], nonce: str) -> List[List[str]]:
    pre = ";py,import emccanon;emccanon.MESSAGE('F5X" + nonce + " 00/00 "
    return pack(fields, len(pre), lambda x: len("this.") + len(x) + 1 + 3, PY_VALUE_WIDTH, len("END'%())"))


def python_read_job(axes: Sequence[int], rows: Iterable[int], nonce: str) -> ReadJob:
    """The FULL job (v5 §2.1): applied, units and stored in separate groups;
    fixed generated field accesses of `this`, no client text, no named
    built-in (`#<_…>` can be shadowed by a namedparams module: native 999)."""
    ax = tuple(sorted(set(int(i) for i in axes if 0 <= int(i) <= 8)))
    rws = tuple(sorted(set(int(n) for n in rows if 1 <= int(n) <= 9)))
    fields: List[str] = ["origin_index", "length_units", "rotation_xy"]
    fields += [_PY_ORIGIN[i] for i in ax] + [_PY_G92[i] for i in ax] + [_PY_TLO[i] for i in ax]
    fields += [_PY_CURRENT[i] for i in ax]
    fields += ["params[5220]", "params[5210]"] + [f"params[{5211 + i}]" for i in ax]
    for n in rws:
        fields += [f"params[{row_base(n) + 1 + i}]" for i in ax] + [f"params[{row_base(n) + 10}]"]
    groups = _py_lines(fields, nonce)
    n = len(groups)
    lines = []
    for k, g in enumerate(groups):
        fmt_s = " ".join("%d" if f in _PY_INT else "%r" for f in g)
        args = ",".join(f"this.{f}" for f in g) + ("," if len(g) == 1 else "")
        lines.append(f";py,import emccanon;emccanon.MESSAGE('F5X{nonce} {k + 1}/{n} {fmt_s} END'%({args}))")
    return ReadJob(nonce=nonce, full=True, lines=tuple(lines), fields=tuple(tuple(g) for g in groups), axes=ax,
                   rows=rws)


def debug_read_job(axes: Sequence[int], rows: Iterable[int], nonce: str) -> ReadJob:
    """The DETECTOR job (v3 §3.2, v4 §3): numeric stored values, the
    interpreter's program point, its machine-point self-check and the flags
    — `#<_…>` names, read ONLY on a DETECTOR path (no plugin can shadow)."""
    ax = tuple(sorted(set(int(i) for i in axes if 0 <= int(i) <= 8)))
    rws = tuple(sorted(set(int(n) for n in rows if 1 <= int(n) <= 9)))
    refs: List[str] = ["#<_coord_system>", "#<_metric>", "#<_metric_machine>", "#<_tool_offset>", "#5220"]
    refs += [f"#<_{AXES[i]}>" for i in ax] + [f"#<_abs_{AXES[i]}>" for i in ax if i <= 5]
    refs += ["#5210"] + [f"#{5211 + i}" for i in ax]
    for n in rws:
        refs += [f"#{row_base(n) + 1 + i}" for i in ax] + [f"#{row_base(n) + 10}"]
    groups = pack(refs, len("(DEBUG,F5X") + len(nonce) + len(" 00/00 %.6f"), lambda x: len(x) + 1,
                  DEBUG_VALUE_WIDTH, len("END)"))
    n = len(groups)
    lines = tuple(f"(DEBUG,F5X{nonce} {k + 1}/{n} %.6f" + " ".join(g) + " END)" for k, g in enumerate(groups))
    return ReadJob(nonce=nonce, full=False, lines=lines, fields=tuple(tuple(g) for g in groups), axes=ax, rows=rws)


def job_values(job: ReadJob, values: Sequence[float]) -> Optional[Dict[str, float]]:
    """field → value, None when the count does not match the job."""
    names = [f for g in job.fields for f in g]
    if len(names) != len(values):
        return None
    return dict(zip(names, (float(v) for v in values)))


# ---------------------------------------------------------------------------
# Evaluating a completed read against the re-check poll (v3 §3.4, v4 §2–3)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class StatSide:
    """The STATUS side of the read's moment — the re-check poll, machine
    units. `eoffset`: the external offset per axis (only Z is ever set)."""
    index: Optional[int]
    position: Vec
    g5x: Vec
    rotation: float
    g92: Vec
    tlo: Vec
    eoffset: Vec
    machine_unit_mm: float


@dataclass(frozen=True)
class ReadResult:
    """What one completed read gives: the values (for the ledger), its
    findings (input → text), the inputs it covers, an UNPROVEN note, and a
    `failure` (the read confirms nothing and records nothing)."""
    values: Optional[ReadValues]
    findings: Mapping[str, str]
    covers: FrozenSet[str]
    unproven: Optional[str] = None
    failure: Optional[str] = None
    point_agrees: bool = False


def _vec9(get, names: Sequence[str], axes: Sequence[int], f: float = 1.0, linear_only: bool = True) -> Vec:
    out = [0.0] * 9
    for i in axes:
        v = get(names[i])
        out[i] = v * (f if (i in LINEAR or not linear_only) else 1.0)
    return tuple(out)


def evaluate_full(job: ReadJob, vals: Mapping[str, float], st: StatSide, link_seq: int, read_id: str,
                  at: float) -> ReadResult:
    """A FULL (Python) read: every applied component against its STAT field
    (the FULL class, v5 §1.1); the self-check — the machine point rebuilt
    from the applied components (the `#<_abs_…>` mirror) equals STAT's
    position minus the eoffset — is a CONDITION (v4 §2.2, never dropped);
    outside |R| <= 360 deg it is UNPROVEN: no XY confirmation, no finding."""
    get = vals.__getitem__
    try:
        lu = int(round(get("length_units")))
        if lu not in _PROGRAM_UNIT_MM:
            return ReadResult(None, {}, NOTHING, failure="reply unreadable")
        f = _PROGRAM_UNIT_MM[lu] / st.machine_unit_mm
        ax = job.axes
        idx_v = get("origin_index")
        if abs(idx_v - round(idx_v)) > 0 or not 1 <= int(round(idx_v)) <= 9:
            return ReadResult(None, {}, NOTHING, failure="reply unreadable")
        rot = get("rotation_xy")
        origin = _vec9(get, _PY_ORIGIN, ax, f)
        g92 = _vec9(get, _PY_G92, ax, f)
        tlo = _vec9(get, _PY_TLO, ax, f)
        cur = _vec9(get, _PY_CURRENT, ax, f)
        stored_idx = get("params[5220]")
        g92s = [get("params[5210]")] + [0.0] * 9
        for i in ax:
            g92s[1 + i] = get(f"params[{5211 + i}]")
        rows: Dict[int, Vec] = {}
        for n in job.rows:
            r = [0.0] * 10
            for i in ax:
                r[i] = get(f"params[{row_base(n) + 1 + i}]")
            r[9] = get(f"params[{row_base(n) + 10}]")
            rows[n] = tuple(r)
    except KeyError:
        return ReadResult(None, {}, NOTHING, failure="reply unreadable")
    allv = [rot, stored_idx] + list(origin) + list(g92) + list(tlo) + list(cur) + list(g92s) \
        + [x for r in rows.values() for x in r]
    if not finite(*allv):
        return ReadResult(None, {}, NOTHING, failure="reply unreadable")
    si = int(round(stored_idx))
    values = ReadValues(link_seq=link_seq, read_id=read_id, at=at, full=True, index=int(round(idx_v)),
                        index_stored=si if abs(stored_idx - si) == 0 else None, origin=origin, rotation=rot,
                        g92=g92, tlo=tlo, rows=rows, g92_stored=tuple(g92s), position=tuple(st.position),
                        program_point=cur)
    findings = full_compare(values, ax, st.index if st.index is not None else -1, st.g5x, st.rotation, st.g92,
                            st.tlo)
    covers = set(read_covers(values))
    unproven = None
    # the self-check: rotate(cur + G92) + origin + TLO == position − eoffset
    if (0 in ax or 1 in ax) and not angle_in_domain(rot):
        unproven = "Rotation outside the checked range"
        covers -= {ORIGIN, G92, TLO}
    fwd = interp_forward(cur, g92, origin, tlo, rot)
    for i in ax:
        if i > 5:
            continue                                     # #<_abs_…> has no U/V/W (interp_namedparams.cc:725–762)
        if i in (0, 1) and unproven:
            continue
        mach = st.position[i] - st.eoffset[i]
        ops = (st.position[i], st.eoffset[i], cur[i], g92[i], origin[i], tlo[i])
        bound = e_point(ops)
        if i in (0, 1):
            rho = abs(cur[0] + g92[0]) + abs(cur[1] + g92[1]) + abs(mach - tlo[0] - origin[0]) \
                + abs(st.position[1] - st.eoffset[1] - tlo[1] - origin[1])
            bound += 2.0 * e_theta(rot, rho)
        if abs(fwd[i] - mach) > bound:
            return ReadResult(None, {}, NOTHING, failure="reply unreadable")
    return ReadResult(values, findings, frozenset(covers), unproven=unproven)


def evaluate_detector(job: ReadJob, vals: Mapping[str, float], st: StatSide, link_seq: int, read_id: str,
                      at: float) -> ReadResult:
    """The DETECTOR (v4 §3, v5 §6): the applied index, the point compare
    (canon's unoffset mirrored on STAT, XY jointly) and the `tlo_on` flag —
    each a FINDING when it disagrees; an agreement confirms nothing (only
    a point statement bound to this position). The `#<_abs_…>` self-check
    is a condition (v4 §3.2)."""
    get = vals.__getitem__
    try:
        metric, metric_m = get("#<_metric>"), get("#<_metric_machine>")
        p_mm = 1.0 if metric == 1 else 25.4 if metric == 0 else None
        if p_mm is None or metric_m not in (0, 1):
            return ReadResult(None, {}, NOTHING, failure="reply unreadable")
        f = p_mm / st.machine_unit_mm
        q = q_debug(p_mm, st.machine_unit_mm)
        ax = job.axes
        idx = decode_coord_system(get("#<_coord_system>"))
        pp = [0.0] * 9
        absp = [0.0] * 9
        for i in ax:
            pp[i] = get(f"#<_{AXES[i]}>") * (f if i in LINEAR else 1.0)
            if i <= 5:
                absp[i] = get(f"#<_abs_{AXES[i]}>") * (f if i in LINEAR else 1.0)
        flag = get("#<_tool_offset>")
    except KeyError:
        return ReadResult(None, {}, NOTHING, failure="reply unreadable")
    if idx is None:
        return ReadResult(None, {}, NOTHING, failure="reply unreadable")
    for i in ax:
        if i > 5:
            continue
        mach = st.position[i] - st.eoffset[i]
        if abs(absp[i] - mach) > q + e_point((st.position[i], st.eoffset[i], absp[i])):
            return ReadResult(None, {}, NOTHING, failure="reply unreadable")
    values = ReadValues(link_seq=link_seq, read_id=read_id, at=at, full=False, index=idx,
                        position=tuple(st.position), program_point=tuple(pp))
    findings: Dict[str, str] = {}
    if st.index != idx:
        findings[INDEX] = f"Interpreter: {fixture_name(idx)} · Status: {fixture_name(st.index)}"
    differ, unproven = point_compare(tuple(pp), ax, st.position, st.eoffset, st.tlo, st.g5x, st.rotation, st.g92, q)
    if differ:
        a = differ[0]
        i = AXES.index(a.lower())
        ps = canon_unoffset(tuple(p - e for p, e in zip(st.position, st.eoffset)), st.tlo, st.g5x, st.rotation,
                            st.g92)
        findings[ORIGIN] = f"Work {a}: interpreter {fmt(pp[i])} · status {fmt(ps[i])}"
    tf = tlo_flag_finding(flag, st.tlo)
    if tf:
        findings[TLO] = tf
    return ReadResult(values, findings, NOTHING, unproven=unproven,
                      point_agrees=not findings and differ is not None and not unproven)
