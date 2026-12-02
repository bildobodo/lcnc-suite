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
    """The watchdog's log, read with the gateway's clock (R566 MT-I87): each
    read is stamped BEFORE and AFTER it (`t_before`, `t_after`) with its file
    identity (inode, size) and whether it SUCCEEDED — a missing file, a
    rotation (another inode) or a shorter file is a failed read, never an
    empty one. A new line was written between the previous read's start and
    its own read's end. `head` is the file's first line and inode when the
    driver first read it (the watchdog's ready line of its boot)."""
    def __init__(self, path: Path, clock_ms):
        self.path, self.clock_ms = path, clock_ms
        self.reads: list[dict] = []
        self.head: dict = {}
        self.off = 0
        self.ino = None
        try:
            st = path.stat()
            with open(path, "rb") as f:
                first = f.readline().decode(errors="replace").rstrip("\n")
            self.head = {"ino": st.st_ino, "line": first[:200]}
            self.ino, self.off = st.st_ino, st.st_size
        except OSError as e:
            self.head = {"ino": None, "line": "", "why": type(e).__name__}

    def poll(self) -> None:
        t0 = self.clock_ms()
        rec = {"t_before": t0, "t_after": t0, "ok": False, "why": None, "ino": None, "size": None, "lines": []}
        try:
            st = self.path.stat()
            rec["ino"], rec["size"] = st.st_ino, st.st_size
            if self.ino is None or st.st_ino != self.ino:
                rec["why"] = "another file (rotated or recreated)" if self.ino is not None else "no file at the start"
            elif st.st_size < self.off:
                rec["why"] = "the file got shorter"
            else:
                with open(self.path, "rb") as f:
                    f.seek(self.off)
                    data = f.read()
                end = data.rfind(b"\n") + 1
                self.off += end
                rec["lines"] = [l[:200] for l in data[:end].decode(errors="replace").splitlines()]
                rec["ok"] = True
        except OSError as e:
            rec["why"] = f"{type(e).__name__}: {e}"[:120]
        rec["t_after"] = self.clock_ms()
        self.reads.append(rec)


class GatewayLogTail:
    """The gateway log's `[HB…]` lines (HB-WAKE / HB-STALL), read during the
    session from its offset at the start — the SAME source the on-the-spot
    judgement and the final report use (R567 MT-I89 rest B). A missing file,
    another inode or a shorter file is a failed read: `ok` turns false for
    good and the events stay unknown (never an empty set)."""
    def __init__(self, path: Path):
        self.path = path
        self.lines: list[str] = []
        self.ok = True
        self.why: Optional[str] = None
        try:
            st = path.stat()
            self.ino, self.off = st.st_ino, st.st_size
        except OSError as e:
            self.ino, self.off, self.ok, self.why = None, 0, False, f"no gateway log at the start ({type(e).__name__})"

    def poll(self) -> None:
        if not self.ok:
            return
        try:
            st = self.path.stat()
            if st.st_ino != self.ino or st.st_size < self.off:
                self.ok, self.why = False, "the gateway log was rotated or truncated during the session"
                return
            with open(self.path, "rb") as f:
                f.seek(self.off)
                data = f.read()
            end = data.rfind(b"\n") + 1
            self.off += end
            self.lines += [l for l in data[:end].decode(errors="replace").splitlines() if l.startswith("[HB")]
        except OSError as e:
            self.ok, self.why = False, f"{type(e).__name__}: {e}"[:120]

    def source(self) -> Optional[list[str]]:
        return list(self.lines) if self.ok else None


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
#: what may still go out after a trip or a lost link (R384): the stop, the
#: disarm and the liveness heartbeat — never a start, a consent or a resume
ALWAYS_ADMITTED = ("heartbeat", "abort")


def admitted_on_trip(command: dict) -> bool:
    return command.get("cmd") in ALWAYS_ADMITTED or (command.get("cmd") == "arm" and command.get("armed") is False)


class Session:
    """`evaluate(step_record) -> evaluation`: the phase judged ON THE SPOT
    after its follow-up (R566 MT-I89) — default: guided_report on the rows
    read so far. `gw` is the driver's client; its `send` is wrapped so the
    R384 admission holds at EVERY send, a helper's sub-commands included
    (R566 MT-I88)."""
    def __init__(self, gw, tail: TraceTail, operator, *, device_id: str, build: Optional[str], out: Path,
                 program: Optional[str] = None, attempts: int = 2, clock=time.monotonic, sleep=time.sleep,
                 wall=time.time, timeouts: Optional[dict] = None, wdtail: Optional[LogTail] = None,
                 evaluate=None, boots: Optional[list] = None, gwlog: Optional[GatewayLogTail] = None):
        self.gw, self.tail, self.op = gw, tail, operator
        self.device_id, self.build, self.out, self.program = device_id, build, out, program
        self.attempts, self.clock, self.sleep, self.wall = attempts, clock, sleep, wall
        self.t = {"sim": 120, "camera_start": 60, "camera_end": 90, "quiet": 3, "dialog_open": 60, "dialog_close": 90,
                  "idle": 40, "action": 60, "effect": 15, "running": 30, "backstop": 60, "bind": 15, "follow": 4,
                  **(timeouts or {})}
        self.page: Optional[str] = None
        self.conn = None
        self.wdtail = wdtail
        self.boots = boots or []
        self.steps: list[dict] = []
        self.started = wall()
        self.armed = False
        self.disarmed_at = -1e9
        self.breach: Optional[str] = None
        self.run_required = False
        self.run_ended_g: Optional[float] = None
        self.gwlog = gwlog
        self.evaluate = evaluate or self._evaluate
        self._wrap_send()

    # ── R384: admitted at every send ──
    def _lost(self) -> Optional[str]:
        if self.gw.error:
            return f"the connection is lost ({self.gw.error})"
        if self.gw.safety_trip is not None:
            return "a safety trip waits"
        return None

    def _wrap_send(self) -> None:
        """The client's ONE send point: a trip or a lost link received before
        it sends nothing but a stop, a disarm or a heartbeat (R384, R566
        MT-I88 — a start helper's consent is a send of its own)."""
        plain = getattr(self.gw, "send", None)
        if plain is None or getattr(plain, "_r384", False):
            return

        def send(command):
            if not admitted_on_trip(command):
                why = self._lost()
                if why:
                    raise NotAdmitted(f"{why} — {command.get('cmd')} not sent")
            return plain(command)
        send._r384 = True
        self.gw.send = send

    def send(self, cmd: str, **kw):
        why = self._lost()
        if why and not admitted_on_trip({"cmd": cmd, **kw}):
            raise NotAdmitted(f"{why} — {cmd} not sent")
        return self.gw.request(cmd, **kw)

    def admitted(self, fn):
        """`fn` only while admitted — and every send inside it is admitted
        again at the send (the wrapper above)."""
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

    def _device(self):
        return None if self.device_id == "@only" else self.device_id

    def bind(self) -> None:
        """EXACTLY one live page of the device on the candidate's build, on
        ONE connection (its perf rows come every 3 s while the status flows:
        a bounded wait)."""
        b = {"ok": False, "why": "no rows yet"}
        end = self.clock() + self.t["bind"]
        while self.clock() < end:
            self.tail.poll()
            b = gr.bind_page(self.tail.records, self._device(), self.build, live_after_ns=int((self.wall() - 10) * 1e9))
            if b["ok"]:
                b["conn"] = self.latest_conn(b["page"])
                if b["conn"] is not None:
                    break
                b = {"ok": False, "why": "the page's connection is not known yet"}
            self.sleep(POLL_S)
        if not b["ok"]:
            raise Refused(f"binding: {b['why']}")
        self.page, self.conn = b["page"], b["conn"]
        self.note({"name": "bind", "page": self.page, "conn": self.conn, "builds": b["builds"], "g": self.g()})

    def latest_conn(self, page: str):
        rows = [r for r in self.tail.records if r.get("tag") == "browser.viewer.perf" and r.get("page") == page]
        return rows[-1].get("conn") if rows else None

    def still_bound(self) -> Optional[str]:
        """A reload (a new live page of the device) or a new CONNECTION of the
        same page (R566 MT-I89): the open attempt is discarded and the
        binding renewed."""
        self.tail.poll()
        b = gr.bind_page(self.tail.records, self._device(), self.build, live_after_ns=int((self.wall() - 10) * 1e9))
        if not b["ok"]:
            return b["why"]
        if b["page"] != self.page:
            return f"the page changed ({self.page} → {b['page']}: a reload)"
        conn = self.latest_conn(self.page)
        if conn != self.conn:
            return f"the page's connection changed ({self.conn} → {conn})"
        return None

    def wait_for(self, pred: Callable[[], Optional[dict]], timeout: float) -> Optional[dict]:
        end = self.clock() + timeout
        while self.clock() < end:
            self.tick()
            hit = pred()
            if hit is not None:
                return hit
            self.sleep(POLL_S)
        return None

    def tick(self) -> None:
        self.tail.poll()
        if self.wdtail:
            self.wdtail.poll()
        if self.gwlog:
            self.gwlog.poll()
        # a run phase: the run's end is NOTED (its time), never thrown — the
        # attempt is finished, recorded and judged by its evidence (R567)
        if self.run_required and self.run_ended_g is None and not self.running():
            self.run_ended_g = self.g()
        self.guard()

    def follow(self) -> None:
        """The bounded follow-up before an on-the-spot judgement: the load's
        follow-up (X + 1 s), the telemetry batch (2 s), the coalescing."""
        end = self.clock() + self.t["follow"]
        while self.clock() < end:
            self.tick()
            self.sleep(POLL_S)

    def note(self, step: dict) -> None:
        self.steps.append(step)
        self.write()

    def frames(self) -> list[dict]:
        return list(getattr(self.gw, "frames_log", []) or [])

    def save_trace(self, boots: list[dict], hb_lines: list[str]) -> None:
        """The run's own copy: the processes' boot records (the monotonic
        anchors) and every record read since the session began; the
        gateway's [HB…] lines of the session; the watchdog log's reads; the
        driver's own status frames (a run phase's proof)."""
        self.out.mkdir(parents=True, exist_ok=True)
        with open(self.out / "trace.ndjson", "w") as f:
            for r in boots + self.tail.records:
                f.write(json.dumps(r) + "\n")
        (self.out / "logs").mkdir(exist_ok=True)
        if self.wdtail:
            (self.out / "watchdog_reads.json").write_text(json.dumps({"head": self.wdtail.head, "reads": self.wdtail.reads}))
        (self.out / "driver_status.json").write_text(json.dumps(self.frames()))
        # the gateway log as read: its lines when every read succeeded — else
        # no gateway.log (the report then says the events are unknown)
        # ONE of the two, the other removed: a run's source status is never
        # mixed with an earlier one's (R568 — the run folder is fresh anyway,
        # claim_out; this keeps a forced reuse consistent)
        src = self.gwlog.source() if self.gwlog else hb_lines
        log, unread = self.out / "logs" / "gateway.log", self.out / "logs" / "gateway.log.unread"
        if src is not None:
            unread.unlink(missing_ok=True)
            log.write_text("\n".join(src) + "\n")
        else:
            log.unlink(missing_ok=True)
            unread.write_text((self.gwlog.why if self.gwlog else "not read") + "\n")

    def write(self) -> None:
        self.out.mkdir(parents=True, exist_ok=True)
        tmp = self.out / "session.json.tmp"
        tmp.write_text(json.dumps({"target": "vm", "device": self.device_id, "build": self.build, "started": self.started,
                                   "page": self.page, "conn": self.conn, "breach": self.breach, "steps": self.steps},
                                  indent=2, default=str))
        tmp.replace(self.out / "session.json")

    # ── the on-the-spot judgement (R566 MT-I89) ──
    def _evaluate(self, rec: dict) -> dict:
        """guided_report's ONE judgement on what has been read so far — the
        same sources as the final report: the trace, the gateway log's [HB…]
        lines (unknown when not read: a problem, never an empty set), the
        watchdog reads, the driver's frames (R567 MT-I89 rest B)."""
        trace = self.boots + self.tail.records
        step = {**rec, "page": self.page}
        if rec.get("kind") == "action":
            r = gr.action_from_sources(trace, step)
            return {"status": "valid attempt" if r["measurement_valid"] else "not proven", "problems": r["why_not"], "action": r}
        wd = {"head": self.wdtail.head, "reads": self.wdtail.reads, "trace": trace} if self.wdtail else None
        hb = self.gwlog.source() if self.gwlog else None
        ph = gr.phase_from_sources(trace, step, hb, wd, self.frames())
        return {"status": ph.get("status"), "problems": ph.get("problems") or ([ph["why"]] if ph.get("why") else []),
                "targets": ph.get("targets")}

    def judge(self, rec: dict) -> bool:
        """The marks came: after the follow-up, the measurement is ADMITTED or
        not. A VALID attempt that misses a target is admitted (it stays, no
        repetition); missing evidence is not (a new named attempt)."""
        self.follow()
        ev = self.evaluate(rec)
        rec["measurement"] = ev.get("status")
        rec["problems"] = ev.get("problems")
        if ev.get("targets"):
            rec["targets"] = ev["targets"]
        return ev.get("status") == "valid attempt"

    # ── the steps ──
    def _mark_after(self, mark_kind: str, t_g: float, **match) -> Callable[[], Optional[dict]]:
        """The page's first `mark` of `mark_kind` received after gateway time
        t_g (the trace's receipt stamp — a SEARCH window only: a mark made up
        to the telemetry batch before the prompt may be found; the judgement
        binds the phase by the page's own clock)."""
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

    def step(self, name: str, kind: str, mode: str, run: Callable[[dict], bool], extra: Optional[dict] = None,
             may_retry: Callable[[], bool] = lambda: True) -> dict:
        rec: dict = {}
        for attempt in range(1, self.attempts + 1):
            if attempt > 1 and not may_retry():
                break
            rec = {"name": f"{mode}-{name}", "kind": kind, "mode": mode, "attempt": attempt, "page": self.page, **(extra or {})}
            ok = run(rec)
            rec["marks"] = "confirmed" if ok else "not confirmed"
            gone = self.still_bound()
            if gone:
                rec.update(outcome="discarded", why=gone)
                self.note(rec)
                self.bind()
                continue
            if not ok:
                if self.run_required:
                    rec["run_ended_g"] = self.run_ended_g
                rec["outcome"] = "not admitted"
                self.note(rec)
                continue
            if self.run_required:
                rec["run_ended_g"] = self.run_ended_g
            admitted = self.judge(rec)
            if self.run_required:
                # the run's end as the driver saw it, a later one included (the
                # evidence decides; a missing closing proof is a named open
                # attempt, never lost)
                rec["run_ended_g"] = self.run_ended_g
            rec["outcome"] = "admitted" if admitted else "not admitted"
            self.note(rec)
            if admitted:
                return rec
        return rec

    def sim(self, mode: str) -> bool:
        on = mode == "check"
        prompt = PROMPTS["sim_on" if on else "sim_off"]
        for attempt in range(1, self.attempts + 1):
            rec = {"name": f"{mode}-sim", "kind": "sim", "mode": mode, "attempt": attempt, "page": self.page, "g0": self.g()}
            self.op.prompt(rec["name"], prompt)
            hit = self.wait_for(self._mark_after("sim", rec["g0"], on=on), self.t["sim"])
            # the state may already be the wanted one (no edge): the LATEST
            # perf row says it
            if hit is None:
                rows = self.rows("viewer.perf")
                hit = rows[-1] if rows and (rows[-1].get("marks") or {}).get("sim") == on else None
            rec["g1"] = self.g()
            rec["outcome"] = "confirmed" if hit is not None else "not confirmed"
            self.note(rec)
            if hit is not None:
                return True
        return False

    def idle(self, mode: str) -> None:
        def run(rec):
            self.op.prompt(rec["name"], PROMPTS["idle"])
            rec["g0"] = self.g()
            end = self.clock() + self.t["idle"]
            while self.clock() < end:
                self.tick()
                self.sleep(POLL_S)
            rec["g1"] = self.g()
            print(f"PROMPT {rec['name']}-end: Idle is over — thank you.", flush=True)
            return True           # absence is judged from the page's rows (judge)
        self.step("idle", "idle", mode, run)

    def camera(self, mode: str, name: str = "camera", kind: str = "camera", extra: Optional[dict] = None,
               may_retry: Callable[[], bool] = lambda: True) -> dict:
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
        return self.step(name, kind, mode, run, extra, may_retry)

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
        """The page's COMPLETE action row (it goes out once its press was
        released) of `action` received after t_g — a search window."""
        def pred():
            for r in self.rows("action"):
                if r.get("action") == action and r.get("t_wall_ns", 0) >= self.wall_of(t_g) and r.get("outcome") != "not_fired":
                    return r
            return None
        return pred

    def run_id(self):
        rb = getattr(self.gw, "run_basis", None) or {}
        return rb.get("run_id") if rb.get("state") == "sent" else None

    def start_run(self) -> Optional[object]:
        """The driver's own start (armed for it; every send admitted); the
        run id once it runs."""
        if self.interp() != INTERP_IDLE:
            raise Refused("the interpreter is not idle before the run")
        self.armed_for(lambda: self.admitted(lambda: self.gw.start_program("cycle_start", consent_kind="unchecked")))
        if not self.wait_state(self.running, self.t["running"]):
            return None
        return self.run_id()

    def tap(self, mode: str, action: str, rec_extra: dict) -> tuple[dict, bool]:
        """One prompted tap: its complete action row, its state effect, the
        on-the-spot judgement of its row."""
        rec = {"name": f"{mode}-{action}", "kind": "action", "action": action, "mode": mode, "page": self.page,
               "g0": self.g(), **rec_extra}
        self.op.prompt(rec["name"], PROMPTS[action])
        row = self.wait_for(self.action_after(action, rec["g0"]), self.t["action"])
        rec.update(g1=self.g(), req_id=(row or {}).get("req_id"), marks="confirmed" if row else "not confirmed")
        admitted = False
        if row is not None:
            admitted = self.judge(rec)
        rec["outcome"] = "admitted" if admitted else "not admitted"
        self.note(rec)
        return rec, admitted

    def run_phase(self, mode: str) -> None:
        rec = {"name": f"{mode}-run", "kind": "run", "mode": mode, "page": self.page, "g0": self.g()}
        run_id = self.start_run()
        rec.update(run_id=run_id, started_g=self.g(), outcome="running" if run_id is not None else "not running")
        self.note(rec)
        if run_id is None:
            return
        try:
            # the camera during the run: the run's identity and its running
            # through every attempt (a stop ends the step — no repetition)
            self.run_required, self.run_ended_g = True, None
            try:
                self.camera(mode, "run-camera", "run_camera", extra={"run_id": run_id}, may_retry=self.running)
            finally:
                self.run_required = False
            # a Pause tap; after one not admitted the driver resumes and asks again
            for attempt in range(1, self.attempts + 1):
                if not self.running():
                    break
                _, ok = self.tap(mode, "pause", {"attempt": attempt, "run_id": run_id})
                if self.wait_state(lambda: (self.gw.status or {}).get("paused") is True, 2):
                    self.armed_for(lambda: self.send("cycle_resume"))
                    if not self.wait_state(self.running, self.t["running"]):
                        self.note({"name": f"{mode}-resume", "outcome": "not running", "g": self.g()})
                        return
                if ok:
                    break
            # an Abort tap from the RUNNING program; one not admitted: a new run, asked again
            for attempt in range(1, self.attempts + 1):
                if not self.running():
                    run_id = self.start_run()
                    self.note({"name": f"{mode}-run", "kind": "run", "mode": mode, "page": self.page, "run_id": run_id,
                               "attempt": attempt, "outcome": "running" if run_id is not None else "not running", "g": self.g()})
                    if run_id is None:
                        return
                _, ok = self.tap(mode, "abort", {"attempt": attempt, "run_id": run_id})
                self.wait_state(lambda: self.interp() == INTERP_IDLE, self.t["effect"])
                if ok:
                    break
                if self.interp() not in (None, INTERP_IDLE):
                    self.backstop_abort("the Abort tap did not end the run")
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
            # every status frame's publication and state (a run phase's proof
            # that the program ran through its window — R566 MT-I89)
            self.frames_log = []

        def take(self, msg, confirmed=None):
            status_frame = msg.get("type") in ("status", "status_delta")
            if status_frame:
                self.last_frame = time.monotonic()
                if isinstance(msg.get("clients"), list):
                    self.clients = msg["clients"]
            out = super().take(msg, confirmed)
            tb = msg.get("trip_basis") if status_frame else None
            if isinstance(tb, dict) and isinstance(tb.get("gen"), int) and isinstance(tb.get("t_pub"), (int, float)):
                rb = self.run_basis or {}
                self.frames_log.append({"gen": tb["gen"], "t_pub_ms": round(tb["t_pub"] * 1000, 3), "r": round(self.last_frame * 1000, 1),
                                        "interp": self.status.get("interp_state"), "paused": self.status.get("paused"),
                                        "run_id": rb.get("run_id") if rb.get("state") == "sent" else None})
            return out
    return GuidedClient(token)


def claim_out(out: Path) -> Path:
    """The run folder, created EXCLUSIVELY for this session (R568): an
    existing one — empty or not — is refused before anything starts, so the
    artefacts of two runs (a session, a trace, an old gateway log) never mix."""
    out = Path(out)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.mkdir(exist_ok=False)
    except FileExistsError:
        raise Refused(f"the run folder {out} exists — a session writes only into a new one") from None
    return out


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
    out = claim_out(Path(a.out))      # before the lock and anything else: a new folder or nothing
    sys.path.insert(0, str(WT / "scripts"))
    from test_support.heavy_lock import heavy_lock
    from test_support import live_target as lt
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
        gwlog = GatewayLogTail(log_dir / "gateway.log")
        tail = TraceTail(trace_path, from_end=True)
        wdtail = LogTail(log_dir / "hal_watchdog.log", lambda: time.monotonic() * 1000)
        gw = make_client(token)
        gw.start(arm=False)
        op = PlaywrightOperator(a.stand_in_url, a.stand_in_arg) if a.operator == "playwright" else ChatOperator()
        sess = Session(gw, tail, op, device_id=a.device, build=build, out=out, program=a.program, attempts=a.attempts,
                       wdtail=wdtail, boots=boots, gwlog=gwlog)
        try:
            sess.armed_for(lambda: sess.send("load_file", path=a.program))
            sess.run()
        except (Breach, NotAdmitted) as e:
            print(f"SESSION ENDED: {e}", flush=True)
        except Exception as e:  # noqa: BLE001 — named in the session; the report and the cleanup still come
            sess.breach = f"driver error: {type(e).__name__}: {e}"
            print(f"SESSION ENDED BY A DRIVER ERROR: {e!r}", flush=True)
        finally:
            # the allowed cleanup: a run left running ends by the driver's stop
            try:
                if sess.interp() not in (None, INTERP_IDLE):
                    sess.backstop_abort(sess.breach or "the session ended with the program running")
            except Exception as e:  # noqa: BLE001 — named, the artefacts are still written
                print(f"BACKSTOP FAILED: {e!r}", flush=True)
            sess.write()
            sess.save_trace(boots, [])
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
