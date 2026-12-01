#!/usr/bin/env python3
"""The guided visible acceptance — the driver (plans guided v1–v4, Codex
R562–R565). VM mode only (`--target vm`); the machine's read-only mode is
named in the plan and built only after the operator's go.

A REAL browser of the operator (the Mac now) runs the phases; this driver
never touches that page: no CDP, no MDI, no WebUI prompt. Its prompts are
PRINTED (`PROMPT <step>: …`) — the coordinator relays them in the chat — and
every confirmation is the bound page's own mark in the trace (a camera
gesture, a dialog's open and close, the simulation switch as ADOPTED, a tap's
action row). A prompt without its mark in time is "not confirmed": the step
is offered again as a new, named attempt (at most --attempts); nothing is
inferred from the prompt's send.

Its own machine commands, on the LAN sim only, from its own armed client —
armed only around them: the program's load and start (the start question
answered `unchecked`), the resume after the operator's Pause, and the
BACKSTOP abort (an Abort tap that did not end the run, a guard breach). It
never acknowledges a trip, never resets an E-Stop, never powers the machine
(R384: a trip or a lost link received before a send sends nothing more; on a
trip only abort and disarm go out).

The guard (drive2's): every status envelope fresh (≤ 2 s), no other client
armed, no trip — a breach ends the session (a running program aborted) and
says why.

Before a session (`session`): the review flag absent, the shared heavy lock
taken (bounded wait), the LAN sim AT THE CANDIDATE (restore_lan.record: the
tree's HEAD), its production build (the tree's dist/index.html entry = the
page's `build`), the INI a shipped simulator (live_target.validate_sim_target).
The LAN sim is moved by `lan_move.py` (which takes the heavy lock itself,
wait=0): `prepare` prints the move there, `restore` the move back — this
driver never moves it.

    python3 checks_guided.py prepare  --candidate <sha>
    python3 checks_guided.py session  --candidate <sha> --device <name|id> --program <file> --out <run-dir>
    python3 checks_guided.py restore  --candidate <sha> --back <sha>
    python3 guided_report.py <run-dir>
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Callable, Optional

HERE = Path(__file__).resolve().parent
WT = Path(os.environ.get("GUIDED_TREE", "/home/cnc/lcnc-suite-checks"))
FLAG = Path("/home/cnc/claude-work/live-tier/codex-review.flag")
LAN_MOVE = Path("/home/cnc/claude-work/flood/lan_move.py")
sys.path.insert(0, str(HERE))
import guided_report as gr      # noqa: E402

FRESH_S = 2.0
OWN_GRACE_S = 2.0     # a publication may still show the driver armed this long after its own disarm
POLL_S = 0.25
LOCK_WAIT_S = 600
INTERP_IDLE, INTERP_PAUSED = 1, 3

# the phases, in order, per mode (v2 §3): idle, camera on an idle machine,
# the dialog, the run (camera during it, a Pause tap, the driver's resume, an
# Abort tap from the RUNNING program)
STEPS = ("sim", "idle", "camera", "dialog", "run")
PROMPTS = {
    "sim_off": "Settings › Devices: switch THIS device's simulation OFF, then close Settings.",
    "sim_on": "Settings › Devices: switch THIS device's simulation ON, then close Settings. Wait until the check runs (the bar shows a percentage).",
    "idle": "Hands off for 40 s: no mouse, no keys, no dialog. I say when it is over.",
    "camera": "Drag the 3D view continuously for 25 s (rotate it, keep the button pressed and moving), then let go.",
    "dialog": "Open Settings (the gear), leave it open for 25 s without touching anything, then close it.",
    "run_camera": "The program runs: drag the 3D view continuously for 25 s, then let go.",
    "pause": "Tap Pause ONCE (the program's Pause button).",
    "abort": "The program runs again: tap Abort ONCE.",
}


class Refused(RuntimeError):
    """A precondition does not hold — nothing of the machine was touched past it."""


class NotAdmitted(RuntimeError):
    """A trip or a lost link was received: the send is refused (R384)."""


class Breach(RuntimeError):
    """The guard ended the session."""


# ── the trace, read as it grows (rotation followed) ──
class TraceTail:
    def __init__(self, path: Path, from_end: bool = True):
        self.path = path
        self.records: list[dict] = []
        self._ino = None
        self._off = 0
        if from_end and path.exists():
            st = path.stat()
            self._ino, self._off = st.st_ino, st.st_size

    def poll(self) -> list[dict]:
        new: list[dict] = []
        try:
            st = self.path.stat()
        except FileNotFoundError:
            return new
        if self._ino is not None and st.st_ino != self._ino:
            # rotated: the rest of the old file, then the new one from 0
            old = self.path.with_name(self.path.name + ".1")
            if old.exists() and old.stat().st_ino == self._ino:
                new += self._read(old, self._off)
            self._off = 0
        self._ino = st.st_ino
        new += self._read(self.path, self._off, advance=True)
        self.records += new
        return new

    def _read(self, path: Path, off: int, advance: bool = False) -> list[dict]:
        out = []
        with open(path, "rb") as f:
            f.seek(off)
            data = f.read()
        end = data.rfind(b"\n") + 1          # only whole lines
        for line in data[:end].splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        if advance:
            self._off = off + end
        return out


class LogTail:
    """The watchdog's log, read with the gateway's clock: each new line is
    stamped with the read before it and its own read (written in between) —
    the anchor of its `[HB-RISING]` lines without an E-Stop reset. A read
    without a new line is kept once a second (the reads span the session)."""
    def __init__(self, path: Path, clock_ms):
        self.path, self.clock_ms = path, clock_ms
        self.off = path.stat().st_size if path.exists() else 0
        self.t_prev = clock_ms()
        self.lines: list[dict] = []
        self._last_keep = -1e18

    def poll(self) -> None:
        t = self.clock_ms()
        new = []
        if self.path.exists():
            if self.path.stat().st_size < self.off:
                self.off = 0                                   # truncated / restarted
            with open(self.path, "rb") as f:
                f.seek(self.off)
                data = f.read()
            end = data.rfind(b"\n") + 1
            self.off += end
            new = data[:end].decode(errors="replace").splitlines()
        for line in new:
            self.lines.append({"t_prev": self.t_prev, "t_read": t, "line": line[:200]})
        if not new and t - self._last_keep >= 1000:
            self.lines.append({"t_prev": self.t_prev, "t_read": t, "line": ""})
            self._last_keep = t
        self.t_prev = t


# ── the operator ──
class ChatOperator:
    """Prompts printed; the coordinator relays them in the chat."""
    def prompt(self, step: str, text: str) -> None:
        print(f"PROMPT {step}: {text}", flush=True)


class ScriptOperator:
    """A stand-in (tests, the Playwright dry run): `act(step, text)`."""
    def __init__(self, act: Callable[[str, str], None]):
        self.act = act

    def prompt(self, step: str, text: str) -> None:
        print(f"PROMPT {step}: {text}", flush=True)
        self.act(step, text)


class PlaywrightOperator:
    """The dry run's stand-in (operator_stand_in.mjs): each prompt goes to
    its stdin as one JSON line; it acts on its own page while the driver
    waits for the marks — the prompt never waits for the act."""
    def __init__(self, url: str, extra: list[str]):
        import subprocess
        self.proc = subprocess.Popen(["node", str(HERE / "operator_stand_in.mjs"), url, *extra],
                                     stdin=subprocess.PIPE, text=True, env={**os.environ, "GUIDED_TREE": str(WT)})

    def prompt(self, step: str, text: str) -> None:
        print(f"PROMPT {step}: {text}", flush=True)
        self.proc.stdin.write(json.dumps({"step": step, "text": text}) + "\n")
        self.proc.stdin.flush()

    def close(self) -> None:
        try:
            self.proc.stdin.write(json.dumps({"quit": True}) + "\n")
            self.proc.stdin.close()
            self.proc.wait(timeout=30)
        except Exception:            # noqa: BLE001 — a stand-in that will not end is ended
            self.proc.kill()


# ── the session ──
class Session:
    def __init__(self, gw, tail: TraceTail, operator, *, device_id: str, build: Optional[str], out: Path,
                 program: Optional[str] = None, attempts: int = 2, clock=time.monotonic, sleep=time.sleep,
                 wall=time.time, timeouts: Optional[dict] = None, wdtail: Optional[LogTail] = None):
        self.gw, self.tail, self.op = gw, tail, operator
        self.device_id, self.build, self.out, self.program = device_id, build, out, program
        self.attempts, self.clock, self.sleep, self.wall = attempts, clock, sleep, wall
        self.t = {"sim": 120, "camera_start": 60, "camera_end": 90, "quiet": 3, "dialog_open": 60, "dialog_close": 90,
                  "idle": 40, "action": 60, "effect": 15, "running": 30, "backstop": 60, "bind": 15, **(timeouts or {})}
        self.page: Optional[str] = None
        self.wdtail = wdtail
        self.steps: list[dict] = []
        self.started = wall()
        self.armed = False
        self.disarmed_at = -1e9
        self.breach: Optional[str] = None

    # ── R384: admitted at every send ──
    def _lost(self) -> Optional[str]:
        if self.gw.error:
            return f"the connection is lost ({self.gw.error})"
        if self.gw.safety_trip is not None:
            return "a safety trip waits"
        return None

    def send(self, cmd: str, **kw):
        why = self._lost()
        if why:
            raise NotAdmitted(f"{why} — {cmd} not sent")
        return self.gw.request(cmd, **kw)

    def admitted(self, fn):
        """`fn` (a send of its own) only while admitted (R384)."""
        why = self._lost()
        if why:
            raise NotAdmitted(f"{why} — not sent")
        return fn()

    def armed_for(self, fn):
        """Arm, run `fn`, disarm — the driver's arm lasts its own command."""
        self.send("arm", armed=True)
        self.armed = True
        try:
            return fn()
        finally:
            try:
                if not self.gw.error:
                    self.gw.request("arm", armed=False)        # a disarm is always sent (also on a trip)
            finally:
                self.armed = False
                self.disarmed_at = self.clock()

    def backstop_abort(self, why: str) -> None:
        """The driver's abort — a STOP needs no arm (gate `abort`, BG-08): on
        a trip, too, only abort and a disarm go out, never an acknowledgement,
        a reset or power."""
        if self.gw.error:
            return
        try:
            self.gw.request("abort")
        finally:
            self.gw.request("arm", armed=False)
            self.armed = False
            self.disarmed_at = self.clock()
        self.note({"name": "backstop-abort", "why": why, "g": self.g()})

    # ── the guard ──
    def guard(self) -> None:
        why = None
        if self.gw.error:
            why = f"connection lost: {self.gw.error}"
        elif self.gw.safety_trip is not None:
            why = f"safety trip {self.gw.safety_trip}"
        elif self.clock() - self.gw.last_frame > FRESH_S:
            why = f"no fresh status for {self.clock() - self.gw.last_frame:.1f} s"
        else:
            # the client list is the PUBLICATION's (built at its poll): it may
            # still show the driver armed for a moment after its own disarm
            own = 1 if self.armed or self.clock() - self.disarmed_at < OWN_GRACE_S else 0
            others = sum(1 for c in (self.gw.clients or []) if c.get("armed")) - own
            if others > 0:
                why = f"{others} other client(s) armed"
        if why:
            self.breach = why
            raise Breach(why)

    def g(self) -> float:
        """The gateway's clock (CLOCK_MONOTONIC on this host), ms."""
        return self.clock() * 1000

    # ── the page ──
    def rows(self, kind: str) -> list[dict]:
        return [r for r in self.tail.records if r.get("tag") == f"browser.{kind}" and r.get("page") == self.page]

    def bind(self) -> None:
        """EXACTLY one live page of the device on the candidate's build (its
        perf rows come every 3 s while the status flows: a bounded wait)."""
        b = {"ok": False, "why": "no rows yet"}
        end = self.clock() + self.t["bind"]
        while self.clock() < end:
            self.tail.poll()
            b = gr.bind_page(self.tail.records, None if self.device_id == "@only" else self.device_id, self.build, live_after_ns=int((self.wall() - 10) * 1e9))
            if b["ok"]:
                break
            self.sleep(POLL_S)
        if not b["ok"]:
            raise Refused(f"binding: {b['why']}")
        self.page = b["page"]
        self.note({"name": "bind", "page": self.page, "builds": b["builds"], "conns": b["conns"], "g": self.g()})

    def still_bound(self) -> Optional[str]:
        """A reload (a new live page of the device) or a new connection: the
        open phase is discarded and the binding renewed."""
        b = gr.bind_page(self.tail.records, None if self.device_id == "@only" else self.device_id, self.build, live_after_ns=int((self.wall() - 10) * 1e9))
        if not b["ok"]:
            return b["why"]
        if b["page"] != self.page:
            return f"the page changed ({self.page} → {b['page']}: a reload)"
        return None

    def wait_for(self, pred: Callable[[], Optional[dict]], timeout: float) -> Optional[dict]:
        end = self.clock() + timeout
        while self.clock() < end:
            self.tail.poll()
            if self.wdtail:
                self.wdtail.poll()
            self.guard()
            hit = pred()
            if hit is not None:
                return hit
            self.sleep(POLL_S)
        return None

    def note(self, step: dict) -> None:
        self.steps.append(step)
        self.write()

    def save_trace(self, boots: list[dict], hb_lines: list[str]) -> None:
        """The run's own copy: the processes' boot records (the monotonic
        anchors) and every record read since the session began; the
        gateway's [HB…] lines of the session."""
        self.out.mkdir(parents=True, exist_ok=True)
        with open(self.out / "trace.ndjson", "w") as f:
            for r in boots + self.tail.records:
                f.write(json.dumps(r) + "\n")
        (self.out / "logs").mkdir(exist_ok=True)
        if self.wdtail:
            (self.out / "watchdog_lines.json").write_text(json.dumps(self.wdtail.lines))
        (self.out / "logs" / "gateway.log").write_text("\n".join(hb_lines) + "\n")

    def write(self) -> None:
        self.out.mkdir(parents=True, exist_ok=True)
        tmp = self.out / "session.json.tmp"
        tmp.write_text(json.dumps({"target": "vm", "device": self.device_id, "build": self.build, "started": self.started,
                                   "page": self.page, "breach": self.breach, "steps": self.steps}, indent=2, default=str))
        tmp.replace(self.out / "session.json")

    # ── the steps ──
    def _mark_after(self, mark_kind: str, t_g: float, **match) -> Callable[[], Optional[dict]]:
        """The page's first `mark` of `mark_kind` received after gateway time t_g
        (the trace's own receipt stamp — a search bound, not an edge)."""
        def pred():
            for r in self.rows("mark"):
                if r.get("mark") == mark_kind and r.get("t_wall_ns", 0) >= (self.wall_of(t_g)) and all(r.get(k) == v for k, v in match.items()):
                    return r
            return None
        return pred

    def wall_of(self, t_g: float) -> float:
        """A gateway-monotonic ms on the trace's wall stamp (this host's
        clocks, read together now: a search bound only)."""
        return (self.wall() * 1000 - (self.g() - t_g)) * 1e6

    def step(self, name: str, kind: str, mode: str, run: Callable[[dict], bool]) -> dict:
        for attempt in range(1, self.attempts + 1):
            rec = {"name": f"{mode}-{name}", "kind": kind, "mode": mode, "attempt": attempt, "page": self.page}
            ok = run(rec)
            gone = self.still_bound()
            if gone:
                rec.update(outcome="discarded", why=gone)
                self.note(rec)
                self.bind()
                continue
            rec["outcome"] = "confirmed" if ok else "not confirmed"
            self.note(rec)
            if ok:
                return rec
        return rec

    def sim(self, mode: str) -> bool:
        on = mode == "check"
        prompt = PROMPTS["sim_on" if on else "sim_off"]

        def run(rec):
            rec["g0"] = self.g()
            self.op.prompt(rec["name"], prompt)
            hit = self.wait_for(self._mark_after("sim", rec["g0"], on=on), self.t["sim"])
            # the state may already be the wanted one (no edge): the LATEST
            # perf row says it
            if hit is None:
                rows = self.rows("viewer.perf")
                hit = rows[-1] if rows and (rows[-1].get("marks") or {}).get("sim") == on else None
            rec["g1"] = self.g()
            return hit is not None
        return self.step("sim", "sim", mode, run)["outcome"] == "confirmed"

    def idle(self, mode: str) -> None:
        def run(rec):
            self.op.prompt(f"{mode}-idle", PROMPTS["idle"])
            rec["g0"] = self.g()
            end = self.clock() + self.t["idle"]
            while self.clock() < end:
                self.tail.poll()
                if self.wdtail:
                    self.wdtail.poll()
                self.guard()
                self.sleep(POLL_S)
            rec["g1"] = self.g()
            print(f"PROMPT {mode}-idle-end: Idle is over — thank you.", flush=True)
            return True           # the report decides absence from the page's rows
        self.step("idle", "idle", mode, run)

    def camera(self, mode: str, name: str = "camera", kind: str = "camera") -> None:
        def run(rec):
            rec["g0"] = self.g()
            self.op.prompt(rec["name"], PROMPTS["run_camera" if kind == "run_camera" else "camera"])
            # a held gesture says `camera_start`; a trackpad scroll (wheel
            # events) is a series whose one mark comes at its end
            first_start, first_wheel = self._mark_after("camera_start", rec["g0"]), self._mark_after("camera", rec["g0"], kind="wheel")
            started = self.wait_for(lambda: first_start() or first_wheel(), self.t["camera_start"])
            if started is None:
                rec["g1"] = self.g(); rec["why"] = "no gesture began"
                return False
            gid = started.get("gesture")
            done = started if started.get("mark") == "camera" else \
                self.wait_for(self._mark_after("camera", rec["g0"], gesture=gid, final=True), self.t["camera_end"])
            if done is None:
                rec["g1"] = self.g(); rec["why"] = "the gesture did not end in time"
                return False
            # the attempt ends when no new gesture begins for a moment: a
            # gesture begun meanwhile is waited for to its end (bounded)
            last_g = gid
            while True:
                t_q = self.g()
                nxt = self.wait_for(self._mark_after("camera_start", t_q), self.t["quiet"])
                if nxt is None or nxt.get("gesture") == last_g:
                    break
                last_g = nxt.get("gesture")
                if self.wait_for(self._mark_after("camera", t_q, gesture=last_g, final=True), self.t["camera_end"]) is None:
                    rec["g1"] = self.g(); rec["why"] = "a later gesture did not end in time"
                    return False
            rec["g1"] = self.g()
            return True
        self.step(name, kind, mode, run)

    def dialog(self, mode: str) -> None:
        def run(rec):
            rec["g0"] = self.g()
            rec["title"] = "Settings"
            self.op.prompt(rec["name"], PROMPTS["dialog"])
            opened = self.wait_for(self._mark_after("dialog", rec["g0"], state="open", title="Settings"), self.t["dialog_open"])
            if opened is None:
                rec["g1"] = self.g(); rec["why"] = "no Settings dialog opened"
                return False
            closed = self.wait_for(self._mark_after("dialog", rec["g0"], state="closed", id=opened.get("id")), self.t["dialog_close"])
            rec["g1"] = self.g()
            if closed is None:
                rec["why"] = "the dialog was not closed in time"
            return closed is not None
        self.step("dialog", "dialog", mode, run)

    # the run
    def interp(self) -> Optional[int]:
        return (self.gw.status or {}).get("interp_state")

    def running(self) -> bool:
        st = self.gw.status or {}
        return st.get("interp_state") in (2, 4) and not st.get("paused")

    def wait_state(self, pred, timeout) -> bool:
        return self.wait_for(lambda: {} if pred() else None, timeout) is not None

    def action_after(self, action: str, t_g: float) -> Callable[[], Optional[dict]]:
        def pred():
            for r in self.rows("action"):
                if r.get("action") == action and r.get("t_wall_ns", 0) >= self.wall_of(t_g) and r.get("outcome") != "not_fired":
                    return r
            return None
        return pred

    def run_phase(self, mode: str) -> None:
        rec = {"name": f"{mode}-run", "kind": "run", "mode": mode, "page": self.page, "g0": self.g()}
        if self.interp() != INTERP_IDLE:
            raise Refused("the interpreter is not idle before the run")
        self.armed_for(lambda: self.admitted(lambda: self.gw.start_program("cycle_start", consent_kind="unchecked")))
        if not self.wait_state(self.running, self.t["running"]):
            rec.update(outcome="not running", g1=self.g()); self.note(rec)
            return
        rec["started_g"] = self.g()
        self.note(rec)
        try:
            self.camera(mode, "run-camera", "run_camera")
            # a Pause tap, confirmed by the paused state
            pause = {"name": f"{mode}-pause", "kind": "action", "action": "pause", "mode": mode, "page": self.page, "g0": self.g()}
            self.op.prompt(pause["name"], PROMPTS["pause"])
            row = self.wait_for(self.action_after("pause", pause["g0"]), self.t["action"])
            paused = self.wait_state(lambda: (self.gw.status or {}).get("paused") is True, self.t["effect"])
            pause.update(g1=self.g(), outcome="confirmed" if row and paused else "not confirmed", req_id=(row or {}).get("req_id"))
            self.note(pause)
            if paused:
                self.armed_for(lambda: self.send("cycle_resume"))
                if not self.wait_state(self.running, self.t["running"]):
                    self.note({"name": f"{mode}-resume", "outcome": "not running", "g": self.g()})
                    return
            if not self.running():
                return
            # an Abort tap from the RUNNING program
            ab = {"name": f"{mode}-abort", "kind": "action", "action": "abort", "mode": mode, "page": self.page, "g0": self.g()}
            self.op.prompt(ab["name"], PROMPTS["abort"])
            row = self.wait_for(self.action_after("abort", ab["g0"]), self.t["action"])
            idle = self.wait_state(lambda: self.interp() == INTERP_IDLE, self.t["effect"])
            ab.update(g1=self.g(), outcome="confirmed" if row and idle else "not confirmed", req_id=(row or {}).get("req_id"))
            self.note(ab)
        finally:
            if self.interp() not in (None, INTERP_IDLE) and not self.gw.error:
                self.backstop_abort("the run did not end by the operator's Abort")

    def run(self, modes=("baseline", "check")) -> None:
        self.bind()
        for mode in modes:
            if not self.sim(mode):
                self.note({"name": f"{mode}-sim", "outcome": "skipped mode", "why": "the simulation switch was not adopted"})
                continue
            self.idle(mode)
            self.camera(mode)
            self.dialog(mode)
            self.run_phase(mode)


# ── the LAN sim's gateway client (SimulatorClient + the envelope's clients) ──
def make_client(token: str):
    sys.path.insert(0, str(WT / "scripts"))
    from test_support.live_session import SimulatorClient

    class GuidedClient(SimulatorClient):
        def __init__(self, tok):
            super().__init__(tok, session="checks-guided", auto_confirm=False)
            self.clients = []
            self.last_frame = time.monotonic()

        def take(self, msg, confirmed=None):
            if msg.get("type") in ("status", "status_delta"):
                self.last_frame = time.monotonic()
                if isinstance(msg.get("clients"), list):
                    self.clients = msg["clients"]
            return super().take(msg, confirmed)
    return GuidedClient(token)


def candidate_build(tree: Path) -> Optional[str]:
    html = (tree / "lcnc-webui" / "dist" / "index.html")
    if not html.exists():
        return None
    m = re.search(r'src="[^"]*/(index-[^"/]+\.js)"', html.read_text())
    return m.group(1) if m else None


def guided_fixture(rows: int) -> str:
    """The proposal of v2 §3 (to be validated by a short VM run before the
    session): G43.1 Z1.6, G53 moves at joint Z −189.9 along the pitch-350
    diagonal X 100..660 / Y 100..450 (checks_native.near_program's shape)."""
    sys.path.insert(0, "/home/cnc/claude-work/checks/natives")
    from checks_native import near_program
    text = near_program(-189.9, rows, 560.0, 350.0)
    return text.replace("G21 G90 G17 G94\n", "G21 G90 G17 G94\nG43.1 Z1.6\n", 1)


def preconditions(candidate: str, lock_wait: float):
    """Flag, lock, target: returns (lock context, record) or raises Refused."""
    sys.path.insert(0, str(WT / "scripts"))
    from test_support import restore_lan as rl
    from test_support.system_host import SystemHost
    from test_support.live_target import validate_sim_target
    if FLAG.exists():
        raise Refused("codex-review.flag is set — not now")
    host = SystemHost()
    pre = rl.record(host)
    if not str(pre["head"]).startswith(candidate):
        raise Refused(f"the LAN sim runs {pre['head'][:8]}, not the candidate {candidate} — move it first (prepare)")
    validate_sim_target(pre["ini"], host.gateway_ini())
    return host, pre


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare"); p.add_argument("--candidate", required=True); p.add_argument("--from-head")
    r = sub.add_parser("restore"); r.add_argument("--candidate", required=True); r.add_argument("--back", required=True)
    s = sub.add_parser("session")
    s.add_argument("--candidate", required=True)
    s.add_argument("--device", required=True, help="the device's public id (Settings › Devices); "
                                                    "@only = the one live page of any device (the dry run's stand-in)")
    s.add_argument("--operator", choices=("chat", "playwright"), default="chat",
                   help="playwright: the dry run — operator_stand_in.mjs acts (sequencing only)")
    s.add_argument("--stand-in-url", default="http://127.0.0.1:8000/")
    s.add_argument("--stand-in-arg", action="append", default=[], help="passed on, e.g. --skip baseline-camera")
    s.add_argument("--program", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--target", choices=("vm",), default="vm", help="machine (read-only) is built after the operator's go")
    s.add_argument("--lock-wait", type=float, default=LOCK_WAIT_S)
    s.add_argument("--attempts", type=int, default=2)
    s.add_argument("--log-dir", help="the LAN sim's log dir (default: <tree>/runlogs)")
    a = ap.parse_args(argv)
    if a.cmd == "prepare":
        print(f"move the LAN sim to the candidate (lan_move takes the heavy lock itself, wait=0):\n"
              f"  {WT}/lcnc-gateway/.venv/bin/python3 -I {LAN_MOVE} {a.from_head or '<the LAN head>'} {a.candidate} <out.json>\n"
              f"then build its frontend in the LAN tree (production, WEBUI_DEV=0) before the session.")
        return 0
    if a.cmd == "restore":
        print(f"  {WT}/lcnc-gateway/.venv/bin/python3 -I {LAN_MOVE} {a.candidate} {a.back} <out.json>")
        return 0
    sys.path.insert(0, str(WT / "scripts"))
    from test_support.heavy_lock import heavy_lock
    from test_support import live_target as lt
    out = Path(a.out)
    with heavy_lock(f"checks_guided {a.candidate[:8]}", wait=a.lock_wait):
        host, pre = preconditions(a.candidate, a.lock_wait)
        tree = Path(pre["tree"])
        build = candidate_build(tree)
        if build is None:
            raise Refused(f"no production build in {tree}/lcnc-webui/dist")
        token = (lt.ini_values(Path(pre["ini"]).read_text()).get(("DISPLAY", "WEBUI_TOKEN")) or [""])[-1]
        log_dir = Path(a.log_dir) if a.log_dir else tree / "runlogs"
        trace_path = log_dir / "trace.ndjson"
        # the processes' monotonic anchors and the pages' browser records,
        # emitted at their start, before the session's tail begins
        boots = [r for r in TraceTail(trace_path, from_end=False).poll() if r.get("tag") in ("boot", "boot.start", "browser.ws.client_env")
                 or (r.get("tag") == "browser.mark" and r.get("mark") == "env")]
        gwlog = log_dir / "gateway.log"
        gw_off = gwlog.stat().st_size if gwlog.exists() else 0
        tail = TraceTail(trace_path, from_end=True)
        wdtail = LogTail(log_dir / "hal_watchdog.log", lambda: time.monotonic() * 1000)
        gw = make_client(token)
        gw.start(arm=False)
        op = PlaywrightOperator(a.stand_in_url, a.stand_in_arg) if a.operator == "playwright" else ChatOperator()
        sess = Session(gw, tail, op, device_id=a.device, build=build, out=out, program=a.program, attempts=a.attempts,
                       wdtail=wdtail)
        try:
            sess.armed_for(lambda: sess.send("load_file", path=a.program))
            sess.run()
        except (Breach, NotAdmitted) as e:
            print(f"SESSION ENDED: {e}", flush=True)
            if sess.interp() not in (None, INTERP_IDLE):
                sess.backstop_abort(str(e))
        finally:
            sess.write()
            hb = []
            if gwlog.exists():
                with open(gwlog, "rb") as f:
                    f.seek(gw_off)
                    hb = [l for l in f.read().decode(errors="replace").splitlines() if l.startswith("[HB")]
            sess.save_trace(boots, hb)
            gw.stop.set()
            gw.ws.close()
            if isinstance(op, PlaywrightOperator):
                op.close()
    rep = gr.report(out) if (out / "session.json").exists() else None
    if rep is not None:
        (out / "guided-report.json").write_text(json.dumps(rep, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
