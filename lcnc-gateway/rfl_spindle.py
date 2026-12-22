"""Run from line's spindle does not run on alone (3b-2 C, plan v13 C.1–C.7).

Run from line starts the spindle itself and hands it to the program with its
AUTO start. Between the two a refusal, a cancel or a disarm leaves a spindle
nobody owns. This book holds, per spindle start of a run from line, what is
KNOWN of it — written by the write's own thread, the status poll's thread and
the event loop, whoever saw it; the handler that began it may be long gone.

- A record OPENS before the write and is withdrawn only when nothing went out.
- It ENDS only by what was SEEN on its own Link (`observe`): the own direction
  running and a later image showing it off; the machine's power seen falling
  with the spindle off in the same image (a change proves a fresh motion copy —
  task echoes a command over an old spindle field too, taskintf.cc 1998-2044);
  or the own AUTO start confirmed. Never by a write, an echo, a second poll —
  nor by an ERROR to the start: it proves neither that nothing came nor that
  the next image is fresh (Codex R758 MT-I224).
- LEFT without an owner (`leave`) it is switched off exactly once, and only
  when all of it is proven (`refusal`): it stood before, the start went out,
  the own direction was seen, nothing that may take the spindle went out since.
- What stays open is SAID (`shown`), on every screen.

Pure: no LinuxCNC, no gateway. Thread-safe by its one lock, held for memory
only — no file, no trace, nothing waited for."""
import itertools
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from gateway_util import serial_reached

#: how long a spindle left alone may take to show its direction before the
#: switch-off is given up, and how long the banner waits for its end
GRACE_S = 1.5

FORWARD, REVERSE = 1, -1       # stat.spindle[0]["direction"], linuxcnc.SPINDLE_*

NOT_PROVEN_STOOD = "the spindle's state before the start is not proven"
NOT_SENT = "the spindle start is not proven sent"
TAKEN_OVER = "another command may own the spindle"
PROGRAM_UNCLEAR = "the program start may have gone out"
UNSEEN = "the spindle was not seen running"
TOO_LATE = "the spindle was seen running too late"
NOT_OURS = "the spindle does not run in the started direction"
OTHER_LINK = "LinuxCNC connection changed"
ENDED = "the spindle's start has ended"


@dataclass(frozen=True)
class Image:
    """One status poll of one Link, bracketed by the reader's own clock:
    begun before the poll, ended after its last field was read."""
    link: int
    began: float
    ended: float
    echo: Optional[int]
    power: Optional[bool]              # motion.traj.enabled
    program_runs: bool                 # AUTO and the interpreter not idle
    on: Optional[bool]                 # the REPORTED spindle, never its measured speed
    direction: Optional[int]

    @property
    def off(self) -> bool:
        return self.on is False and self.direction == 0


def image_of(stat: Any, link: int, began: float, auto_mode: int, interp_idle: int) -> Image:
    """The image of the poll `stat` has just made in this thread. The fields
    are read in this order on purpose: should another thread's poll fall
    between two of them, every later one is only NEWER — a spindle seen off
    was off at the power's fall or after it, never before. "The program runs"
    is said of the echoed command: the number is read again behind it, and one
    that changed proves nothing for either (Codex R759 MT-I225)."""
    def read(name: str) -> Any:
        return getattr(stat, name, None)
    echo = read("echo_serial_number")
    power = read("enabled")
    mode, interp = read("task_mode"), read("interp_state")
    one_poll = read("echo_serial_number") == echo
    spindles = read("spindle")
    on: Optional[bool] = None
    direction: Optional[int] = None
    try:
        s0 = spindles[0]
        if s0["enabled"] is not None:
            on, direction = bool(s0["enabled"]), int(s0["direction"])
    except (TypeError, KeyError, IndexError, ValueError):
        on = direction = None          # unread: neither on nor off
    return Image(link=link, began=began, ended=time.monotonic(),
                 echo=echo if isinstance(echo, int) else None,
                 power=None if power is None else bool(power),
                 program_runs=one_poll and mode == auto_mode and interp is not None and interp != interp_idle,
                 on=on, direction=direction)


@dataclass(eq=False)
class Record:
    """One spindle start of a run from line. Written under the book's lock."""
    id: int
    link: int
    direction: int
    speed: float
    stood: Optional[bool]              # reported off on the admission's image; None: unread
    turn: int                          # the Link's takeovers, the own start among them
    state: str = "begun"               # begun -> sent | unclear
    serial: Optional[int] = None
    at: float = 0.0                    # the write's end, or where it was cut
    last: float = 0.0                  # the end of the newest image judged
    seen: bool = False                 # the own direction, by an image after the start
    powered: bool = False              # the newest such image showed the power on
    auto: Optional[str] = None         # the own AUTO start: begun -> sent | unclear
    auto_serial: Optional[int] = None
    auto_at: float = 0.0
    auto_turn: int = 0                 # the Link's takeovers, the own AUTO start among them
    left_at: Optional[float] = None    # nobody owns it since
    left_why: str = ""
    job: Optional[str] = None          # wanted -> handed -> done | declined
    job_why: str = ""
    ended: Optional[str] = None


@dataclass
class _State:
    records: List[Record] = field(default_factory=list)
    turns: Dict[int, int] = field(default_factory=dict)


class SpindleBook:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._s = _State()
        self._ids = itertools.count(1)

    # ── the writes ────────────────────────────────────────────────────────
    def takeover(self, link: int) -> None:
        """A write that may take the spindle begins on `link` (the own start
        and the own AUTO too). Counted before its effect and never taken back:
        a write that did not go out costs an automatic stop, never a wrong one."""
        with self._lock:
            self._s.turns[link] = self._s.turns.get(link, 0) + 1

    def begin(self, link: int, direction: int, speed: float, stood: Optional[bool]) -> Record:
        """The start's write begins, its takeover already counted."""
        with self._lock:
            rec = Record(id=next(self._ids), link=link, direction=direction, speed=speed, stood=stood,
                         turn=self._s.turns.get(link, 0))
            self._s.records.append(rec)
            return rec

    def withdraw(self, rec: Record) -> None:
        """Proven not sent: there is nothing to say."""
        with self._lock:
            rec.ended = "not sent"
            self._drop()

    def sent(self, rec: Record, serial: Optional[int]) -> None:
        with self._lock:
            rec.at = time.monotonic()
            rec.serial = serial
            rec.state = "sent" if serial is not None else "unclear"

    def unclear(self, rec: Record) -> None:
        with self._lock:
            rec.at, rec.state = time.monotonic(), "unclear"

    def auto_begin(self, rec: Record) -> None:
        """The own AUTO start's write begins, its takeover already counted."""
        with self._lock:
            rec.auto, rec.auto_turn = "begun", self._s.turns.get(rec.link, 0)

    def auto_not_sent(self, rec: Record) -> None:
        """The own AUTO start proven not sent: its takeover was none."""
        with self._lock:
            rec.auto = None
            rec.turn += 1

    def auto_unclear(self, rec: Record) -> None:
        with self._lock:
            rec.auto = "unclear"

    def auto_sent(self, rec: Record, serial: Optional[int]) -> None:
        with self._lock:
            rec.auto_at = time.monotonic()
            rec.auto_serial = serial
            rec.auto = "sent" if serial is not None else "unclear"

    # ── what was seen ─────────────────────────────────────────────────────
    @staticmethod
    def _after(rec: Record, img: Image) -> bool:
        """The image shows the time after the start: its number echoed, or —
        no number known — a poll begun after the write was cut."""
        if rec.state == "sent":
            return serial_reached(img.echo, rec.serial)
        return rec.state == "unclear" and img.began >= rec.at

    def _program_took_it(self, rec: Record, img: Image) -> bool:
        """The OWN program runs: exactly its AUTO start echoed — or a later
        number while nothing that may start a program went out since (a feed
        override goes on its own). A later program says nothing of this start
        (Codex R758 MT-I225)."""
        return (rec.auto == "sent" and img.program_runs and serial_reached(img.echo, rec.auto_serial)
                and (img.echo == rec.auto_serial or self._s.turns.get(rec.link, 0) == rec.auto_turn))

    def observe(self, img: Image) -> List[Tuple[Record, str]]:
        """Judge the open records on one image; what ended by it. An image
        begun before the newest judged one ended proves no ORDER: skipped."""
        out: List[Tuple[Record, str]] = []
        with self._lock:
            for rec in self._s.records:
                if rec.link != img.link or img.began < rec.last or not self._after(rec, img):
                    continue
                rec.last = img.ended
                if self._program_took_it(rec, img):
                    rec.ended = "program"
                elif img.off and rec.seen:
                    rec.ended = "seen off"
                elif img.off and img.power is False and rec.powered:
                    rec.ended = "power off"
                if rec.ended is not None:
                    out.append((rec, rec.ended))
                    continue
                rec.powered = img.power is True
                rec.seen = rec.seen or (img.on is True and img.direction == rec.direction)
            if out:
                self._drop()
        return out

    def _drop(self) -> None:
        self._s.records = [r for r in self._s.records if r.ended is None]

    # ── left alone ────────────────────────────────────────────────────────
    def _not_ours(self, rec: Record) -> Optional[str]:
        if rec.auto is not None:
            return PROGRAM_UNCLEAR
        if rec.state != "sent":
            return NOT_SENT
        if rec.stood is not True:
            return NOT_PROVEN_STOOD
        if self._s.turns.get(rec.link, 0) != rec.turn:
            return TAKEN_OVER
        return None

    def leave(self, rec: Record, why: str) -> None:
        """The run from line gives the record up (a refusal, a cancel, a
        failure): from here the switch-off is wanted, or declined by name.
        Not for a start whose AUTO went out — that waits for its program."""
        with self._lock:
            if rec.ended is not None or rec.left_at is not None or rec.auto == "sent":
                return
            now = time.monotonic()
            if rec.state == "begun":
                rec.at, rec.state = now, "unclear"
            rec.left_at, rec.left_why = now, why
            not_ours = self._not_ours(rec)
            rec.job, rec.job_why = ("wanted", "") if not_ours is None else ("declined", not_ours)

    def due(self) -> Tuple[List[Record], List[Record]]:
        """(to hand over now, given up now). Handed over once the own
        direction was seen — so the stop lane never waits for an image. The
        grace is asked first: a gateway that did not look for longer hands no
        late switch-off over (Codex R758 MT-I226); the record is watched on."""
        go: List[Record] = []
        up: List[Record] = []
        with self._lock:
            now = time.monotonic()
            for rec in self._s.records:
                if rec.job != "wanted" or rec.left_at is None:
                    continue
                if now - rec.left_at > GRACE_S:
                    rec.job, rec.job_why = "declined", TOO_LATE if rec.seen else UNSEEN
                    up.append(rec)
                elif rec.seen:
                    rec.job = "handed"
                    go.append(rec)
        return go, up

    def refusal(self, rec: Record, img: Image) -> Optional[str]:
        """Why the switch-off may NOT be written, by the image its own thread
        has just read — None: all of it is proven."""
        with self._lock:
            if rec.ended is not None:
                return ENDED
            if img.link != rec.link:
                return OTHER_LINK
            not_ours = self._not_ours(rec)
            if not_ours is not None:
                return not_ours
            if not self._after(rec, img) or img.on is not True or img.direction != rec.direction:
                return NOT_OURS
            return None

    def job_done(self, rec: Record, why: Optional[str] = None) -> None:
        with self._lock:
            rec.job, rec.job_why = ("done", "") if why is None else ("declined", why)

    # ── what the others ask ───────────────────────────────────────────────
    def watching(self, link: int) -> bool:
        """Does a poll of `link` have anything to prove here?"""
        with self._lock:
            return any(r.link == link for r in self._s.records)

    def stopping(self) -> bool:
        """A switch-off is wanted or on its way: the gateway's own follow-up
        lines wait for it (an MDI under way closes the spindle stop's class)."""
        with self._lock:
            return any(r.job in ("wanted", "handed") for r in self._s.records)

    def shown(self) -> Optional[Dict[str, Any]]:
        """The banner's state: a spindle that may still run with no owner —
        left alone, or its program's start never confirmed — past the grace."""
        with self._lock:
            now = time.monotonic()
            for rec in self._s.records:
                since = rec.left_at if rec.left_at is not None else rec.auto_at if rec.auto == "sent" else None
                if since is not None and now - since >= GRACE_S:
                    return {"direction": rec.direction, "speed": rec.speed}
        return None
