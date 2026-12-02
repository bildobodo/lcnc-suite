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
armed only around them: the machine prep of the take's OWN fresh instance
(plan v6 §2: E-Stop reset, machine on, every joint homed — refused with a
trip waiting), the program's load and start (the start question answered
`unchecked`), the resume after the operator's Pause, and the BACKSTOP abort
(an Abort tap that did not end the run, a guard breach). It never
acknowledges a trip (R384: a trip or a lost link received before a send sends
nothing more; on a trip only abort and disarm go out).

The guard (drive2's): every status envelope fresh (≤ 2 s), no other client
armed, no trip — a breach ends the session (a running program aborted) and
says why.

Before a session (`session`, plans v5 §2 / v6 §2 — the PRODUCTION TAKE): the
review flag absent, the shared heavy lock taken (bounded wait); ONE
restore_lan.record of the LAN sim (a trip waiting refuses), the tree AT THE
CANDIDATE and clean, the LAN target rule (`validate_lan_target`: the running
LAN variant of a shipped profile — its sibling passes check_copy against the
LAN tree's own templates with the instance's PATH, the variant adds only the
closed list of LAN lines); `npm run build` in the LAN tree → a build stamp
{head, bundle}; the owed-return marker; stop_lan (both recorded units stay
stopped); the production variant as the run's OWN test unit
`lcnc-sim-guided-<run>` (the recorded command, folder and environment +
LCNC_WEBUI_DEV=0; the native stage's state contract, so end_test_resources
ends it on every return path); /ready; `GET /` serves the stamp's bundle; the
machine prep; the session; restore_lan.restore in `finally`. The session runs
as a systemd unit whose ExecStopPost is `restore_lan.py --from <out>/pre.json`
(that final restore settles the owed marker — `prepare` prints the line). The
LAN tree is moved to the candidate by `lan_move.py` first (it takes the heavy
lock itself, wait=0) — this driver never moves it.

    python3 checks_guided.py prepare  --candidate <sha>
    python3 checks_guided.py session  --candidate <sha> --device <name|id> --program <file> --out <run-dir> \
                                      --declared-max-samples <n> [--product-cap-control]
    python3 checks_guided.py restore  --candidate <sha> --back <sha>
    python3 guided_report.py <run-dir>
"""
from __future__ import annotations

import argparse
import json
import os
import hashlib
import re
import stat
import shutil
import subprocess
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
    "page": ("Open the WebUI on port 8000 of the LAN sim in THIS device's browser (reload the tab if it is open — "
             "the page now comes from the production build), keep that one tab in front, nothing else of the WebUI open."),
    "sim_off": "Settings › Devices: switch THIS device's simulation OFF, then close Settings.",
    "sim_on": "Settings › Devices: switch THIS device's simulation ON, then close Settings. Wait until the check runs (the bar shows a percentage).",
    "idle": "Hands off for 40 s: no mouse, no keys, no dialog. I say when it is over.",
    "camera": "Drag the 3D view continuously for 25 s (rotate it, keep the button pressed and moving), then let go.",
    "dialog": "Open Settings (the gear), leave it open for 25 s without touching anything, then close it.",
    "run_camera": "The program runs: drag the 3D view continuously for 25 s, then let go.",
    "pause": "Tap Pause ONCE (the program's Pause button).",
    "abort": "The program runs again: tap Abort ONCE.",
    # plan v6 §1: the declared sample cap (the load acceptance's deviation from the product configuration)
    "cap": ("Open the browser console on THIS page (Safari: Develop › Show JavaScript Console; Chrome: View › "
            "Developer › JavaScript Console), run  __viewerDiag.setCollisionMaxSamples({n})  and close the console."),
    "control": ("Settings › Devices: switch THIS device's simulation ON, then close Settings, do NOT set anything in "
                "the console yet, and wait hands off until I say the check has ended."),
    "withdraw": "The session is over: reload this page now (the console setting goes with it).",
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
#: the waits for an operator's own act when a person answers through the
#: chat relay (prompt → the coordinator → the person): the phase lengths and
#: every machine wait unchanged
CHAT_TIMEOUTS = {"bind": 300, "sim": 300, "camera_start": 180, "dialog_open": 180, "withdraw": 300, "action": 180}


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
                 evaluate=None, boots: Optional[list] = None, gwlog: Optional[GatewayLogTail] = None,
                 declared_max_samples: Optional[int] = None, control: bool = False):
        self.gw, self.tail, self.op = gw, tail, operator
        # plan v6 §1: the declared lifted sample cap (None = the product's) and the optional product-cap control
        self.declared_max_samples, self.control = declared_max_samples, control
        self.device_id, self.build, self.out, self.program = device_id, build, out, program
        self.attempts, self.clock, self.sleep, self.wall = attempts, clock, sleep, wall
        self.t = {"renew": 240, "renew_quiet": 30, "renew_clock": 90, "sim": 120, "camera_start": 60, "camera_end": 90, "quiet": 3, "dialog_open": 60, "dialog_close": 90,
                  "idle": 40, "action": 60, "effect": 15, "running": 30, "backstop": 60, "bind": 15, "follow": 4,
                  "prep_status": 30, "prep_step": 10, "prep_home": 60, "control_start": 120, "control_end": 900,
                  "withdraw": 90, **(timeouts or {})}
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
        if getattr(self, "page_prompt", False):
            # a person (the chat): the production page opened — or reloaded — now
            self.op.prompt("page", PROMPTS["page"])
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
                                   "declared_max_samples": self.declared_max_samples,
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
        step = {**rec, "page": self.page, "declared_max_samples": self.declared_max_samples}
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
            if mode == "check" and kind in RENEWED_KINDS:
                # a FRESH check for each attempt (dry run #5: one check per
                # phase ended inside its second attempt)
                ren = self.ensure_check(f"{name}-{attempt}")
                if ren.get("outcome") not in ("computing", "not renewed"):
                    # no fresh check: the attempt ends here, the operator is not asked
                    self.note({"name": f"{mode}-{name}", "kind": kind, "mode": mode, "attempt": attempt, "page": self.page,
                               "outcome": "not admitted", "why": f"renewal: {ren.get('outcome')}", **(extra or {})})
                    continue
            rec = {"name": f"{mode}-{name}", "kind": kind, "mode": mode, "attempt": attempt, "page": self.page, **(extra or {})}
            ok = run(rec)
            rec["marks"] = "confirmed" if ok else "not confirmed"
            gone = self.still_bound()
            if gone:
                rec.update(outcome="discarded", why=gone)
                self.note(rec)
                self.bind()
                # a reload clears the memory-only cap (S9): asked again before the next attempt
                self.cap_prompt(f"the binding was renewed ({gone})")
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
            first_start, first_wheel = self._mark_after("camera_start", rec["g0"]), self._mark_after("camera", rec["g0"], input="wheel")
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

    # ── plan v6: the machine prep, the product-cap control, the declared cap, its withdrawal ──
    def _prep_wait(self, pred, timeout: float, what: str) -> None:
        end = self.clock() + timeout
        while self.clock() < end:
            if self.gw.error:
                raise Refused(f"prep: the connection is lost ({self.gw.error})")
            if self.gw.safety_trip is not None:
                # the first wait already: a trip waiting refuses the prep before any send
                raise Refused(f"prep: a safety trip waits ({self.gw.safety_trip}) — the operator's to acknowledge")
            if pred(self.gw.status or {}):
                return
            self.sleep(POLL_S)
        raise Refused(f"prep: {what} not confirmed within {timeout:g} s")

    def prepare_machine(self) -> dict:
        """The take's OWN fresh instance made runnable (v6 §2, promoted from
        the dry-run adapter): a trip waiting refuses — never acknowledged;
        E-Stop reset, machine on, each joint homed, every step confirmed by
        the status within its bound; armed only around the commands."""
        self._prep_wait(lambda st: st.get("is_estop") is not None, self.t["prep_status"], "the first status")
        keys = ("is_estop", "is_enabled", "homed_joints", "interp_state", "task_mode")
        before = {k: (self.gw.status or {}).get(k) for k in keys}

        def steps():
            if (self.gw.status or {}).get("is_estop"):
                self.send("estop_reset")
                self._prep_wait(lambda st: st.get("is_estop") is False, self.t["prep_step"], "E-Stop reset")
            if not (self.gw.status or {}).get("is_enabled"):
                self.send("machine_on")
                self._prep_wait(lambda st: st.get("is_enabled") is True, self.t["prep_step"], "machine on")
            homed = list((self.gw.status or {}).get("homed_joints") or [])
            if not homed:
                raise Refused("prep: the joint count is unknown (no homed_joints in the status)")
            for j in range(len(homed)):
                if not ((self.gw.status or {}).get("homed_joints") or [False] * len(homed))[j]:
                    self.send("home", axis=j)
                    self._prep_wait(lambda st, j=j: bool((st.get("homed_joints") or [False] * len(homed))[j]) and bool(st.get("inpos")),
                                    self.t["prep_home"], f"joint {j} homed")
        self.armed_for(steps)
        after = {k: (self.gw.status or {}).get(k) for k in keys}
        rec = {"name": "prep", "kind": "prep", "before": before, "after": after, "g": self.g()}
        self.note(rec)
        return rec

    def _sweep(self, kind: str, after_g: float, **match) -> Callable[[], Optional[dict]]:
        def pred():
            for r in self.rows(f"collision.{kind}"):
                if r.get("t_wall_ns", 0) >= self.wall_of(after_g) and all(r.get(k) == v for k, v in match.items()):
                    return r
            return None
        return pred

    def control_check(self) -> dict:
        """The OPTIONAL product-cap control (v6 §1), before the cap is set:
        one check at the product cap to its natural end; only its own
        records count (the report), nothing is estimated."""
        rec = {"name": "product-cap-control", "kind": "control", "page": self.page, "g0": self.g()}
        self.op.prompt(rec["name"], PROMPTS["control"])
        start = self.wait_for(self._sweep("sweep_start", rec["g0"], max_samples=None), self.t["control_start"])
        if start is None:
            rec.update(g1=self.g(), outcome="not confirmed", why="no check at the product cap began")
            self.note(rec)
            return rec
        rec["request"] = start.get("id")
        ended = self.wait_for(lambda: next((r for k in ("sweep_done", "sweep_cancelled", "sweep_failed")
                                            for r in [self._sweep(k, rec["g0"], id=rec["request"])()] if r is not None), None),
                              self.t["control_end"])
        rec.update(g1=self.g(), outcome="ended" if ended is not None else "not ended",
                   end=(ended or {}).get("tag"))
        print(f"PROMPT {rec['name']}-end: the control check has ended — thank you.", flush=True)
        self.note(rec)
        return rec

    def cap_prompt(self, why: str = "before the baseline") -> None:
        """The declared cap (v6 §1) asked for — its proof is each check
        phase's own request (the report), never this prompt."""
        if self.declared_max_samples is None:
            return
        self.op.prompt("cap", PROMPTS["cap"].format(n=self.declared_max_samples))
        self.note({"name": "cap", "kind": "cap", "declared_max_samples": self.declared_max_samples, "why": why, "g": self.g()})

    def withdraw(self) -> dict:
        """After the last phase (v6 §1): the reload that withdraws the
        memory-only cap — a NEW page of the device (the report proves it
        from the trace; this wait only paces the operator)."""
        rec = {"name": "withdraw", "kind": "withdraw", "page": self.page, "g0": self.g()}
        self.op.prompt(rec["name"], PROMPTS["withdraw"])
        old = self.page

        def new_page():
            self.tail.poll()
            pages = gr.pages_of(self.tail.records, self._device())
            fresh = [p for p, v in pages.items() if p != old and (v["first_wall_ns"] or 0) >= self.wall_of(rec["g0"])]
            return {"page": fresh[0]} if fresh else None
        hit = self.wait_for(new_page, self.t["withdraw"])
        rec.update(g1=self.g(), new_page=(hit or {}).get("page"), outcome="reloaded" if hit else "not reloaded")
        self.note(rec)
        return rec

    def ensure_check(self, phase: str) -> dict:
        """Before a check-mode phase (not the run phase — its run check starts
        with the program): a FRESH main check of the bound page. The idle
        check of one publication ends long before the session does, so the
        driver publishes its OWN fixture file again with a renewal comment on
        its first line (the toolpath unchanged; never an offset, a setting or
        any machine state — the native stage's offset renewal would change
        the operator's own config), waits for exactly that publication and
        for the new check's first computing shard word on the bound page."""
        rec = {"name": f"check-{phase}-renew", "kind": "renew", "page": self.page, "g0": self.g()}
        space = getattr(self, "fixture_space", None)
        if space is None:
            rec.update(outcome="not renewed", why="no fixture space of this run")
            self.note(rec)
            return rec
        if space.lost:
            rec.update(outcome="fixture not this run's", why=space.lost)
            self.note(rec)
            return rec
        self._renewals = getattr(self, "_renewals", 0) + 1
        try:
            fx = space.publish()                  # a NEW write-once file, the space frozen again
        except Refused as e:
            rec.update(outcome="fixture not this run's", why=str(e), renewal=self._renewals)
            self.note(rec)
            return rec
        t_pub = self.g()
        try:
            load_fixture(self, fx, clock=self.clock, sleep=self.sleep, verify=lambda: space.verify(fx["name"]))
        except Refused as e:
            rec.update(outcome="fixture not this run's", why=str(e), renewal=self._renewals)
            self.note(rec)
            return rec
        wall0 = self.wall_of(t_pub)

        # the NEW check is the page's first idle sweep_start AFTER the page saw
        # this publication's re-parse (`preview.parse_seen` on, reason file —
        # both on the page's own clock): a request id bound read from the tail
        # took the sim switch's check (its rows were still in a telemetry
        # flush — dry run #9)
        def adopted():
            for r in self.rows("preview.parse_seen"):
                if r.get("t_wall_ns", 0) >= wall0 and r.get("state") == "on" and r.get("reason") == "file" \
                        and isinstance(r.get("t_wall_ms"), (int, float)):
                    return {"t": r["t_wall_ms"]}
            return None
        pub = self.wait_for(adopted, self.t["renew"])
        if pub is None:
            rec.update(g1=self.g(), renewal=self._renewals, request=None, outcome="the page did not see the publication")
            self.note(rec)
            return rec

        def computing():
            starts = sorted((r for r in self.rows("collision.sweep_start") if r.get("run_gen") is None
                             and isinstance(r.get("id"), int) and (r.get("t_wall_ms") or 0) >= pub["t"]),
                            key=lambda r: r["t_wall_ms"])
            if not starts:
                return None
            rid = starts[0]["id"]
            for r in self.rows("collision.progress"):
                if r.get("id") == rid and r.get("req_kind") == "idle" and \
                        any(w.get("state") == "computing" for w in r.get("w") or []):
                    return {"id": rid}
            return None
        hit = self.wait_for(computing, self.t["renew"])
        quiet = None
        if hit:
            # the older requests' last words (their cancel) land before the
            # phase begins — a phase sees ONE request (dry run #4: [3, 6])
            def older_quiet():
                old = [r.get("t_wall_ns", 0) for r in self.rows("collision.progress")
                       if isinstance(r.get("id"), int) and r["id"] < hit["id"]]
                return {} if not old or self.wall() * 1e9 - max(old) >= OLD_QUIET_S * 1e9 else None
            quiet = self.wait_for(older_quiet, self.t["renew_quiet"]) is not None
        narrow = None
        if hit and quiet:
            # every instance computing the new request has a worker↔page
            # relation narrow enough to place its words on the 1 s grid (dry
            # run #5: [-4.4, 1360.6] right after the renewal — the workers
            # answered their pings late while they started)
            def relations_narrow():
                # the relation the EVALUATOR places the words with: the one
                # riding the new request's own progress rows (dry run #6: the
                # clock rows were narrow while the rows around the entry still
                # carried n=5, [-9.9, 2909.6])
                # over the EXPECTED shard set: every one of its k shards has
                # its instance and computes (dry run #7: one instance was
                # narrow while the second had not yet spoken)
                expect, latest = None, {}
                for r in self.rows("collision.progress"):
                    if r.get("id") != hit["id"]:
                        continue
                    if isinstance(r.get("expect"), dict):
                        expect = r["expect"]
                    for i, rel in (r.get("rel") or {}).items():
                        if isinstance(rel, dict):
                            latest[i] = rel
                shards = (expect or {}).get("shards") or []
                if not expect or not isinstance(expect.get("k"), int) or len(shards) != expect["k"] or \
                        any(not sh.get("instance") or sh.get("state") != "computing" for sh in shards):
                    return None
                inst = {sh["instance"] for sh in shards}
                ok = all(i in latest and latest[i].get("u") is not None and latest[i].get("l") is not None
                         and latest[i]["u"] - latest[i]["l"] <= CLOCK_NARROW_MS for i in inst)
                return {"instances": sorted(inst)} if ok else None
            narrow = self.wait_for(relations_narrow, self.t["renew_clock"]) is not None
            if narrow:
                # a LEAD before the phase: the page's rows reach the trace up
                # to a telemetry flush (2 s) after they were made, and the
                # step's span maps onto the page clock conservatively (its
                # entry may lie before the step began) — the narrow relation
                # must already ride the rows made BEFORE that entry (dry run
                # #8: narrow rows made 0.7 s after the entry). One exchange
                # period and more, then narrow still.
                end = self.clock() + NARROW_LEAD_S
                while self.clock() < end:
                    self.tick()
                    self.sleep(POLL_S)
                narrow = relations_narrow() is not None
        rec.update(g1=self.g(), renewal=self._renewals, request=(hit or {}).get("id"), older_quiet=quiet,
                   relations_narrow=narrow,
                   outcome=("computing" if narrow else "worker clock relation not narrow" if quiet
                            else "older request still emitting") if hit else "no computing check")
        self.note(rec)
        return rec

    def run(self, modes=("baseline", "check")) -> None:
        self.bind()
        if self.control:
            self.control_check()
        self.cap_prompt()
        for mode in modes:
            if not self.sim(mode):
                self.note({"name": f"{mode}-sim", "outcome": "skipped mode", "why": "the simulation switch was not adopted"})
                continue
            self.idle(mode)
            self.camera(mode)
            self.dialog(mode)
            self.run_phase(mode)
        if self.declared_max_samples is not None:
            self.withdraw()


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


def _systemctl_show(unit: str) -> dict:
    out = subprocess.run(["systemctl", "--user", "show", unit, "-p", "Id", "-p", "InvocationID", "-p", "ExecStopPost",
                          "--no-pager"], capture_output=True, text=True, check=True, timeout=10).stdout
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def own_unit(cgroup_text: str) -> Optional[str]:
    """The systemd service unit this process runs in: the last `.service`
    component of its (unified) cgroup path; None in a scope or no unit."""
    for line in cgroup_text.splitlines():
        path = line.split(":", 2)[-1]
        units = [x for x in path.split("/") if x.endswith(".service") and not x.startswith("user@")]
        if units:
            return units[-1]
    return None


def hook_argv(out: Path) -> list[str]:
    """THE return hook's command — the ONE source of its form (Codex R573
    MT-I91): `prepare` prints it, `verify_return_hook` demands exactly it.
    The guided tree's venv Python, `-I`, the tree's restore_lan.py, this
    run's pre.json and restore-post.json."""
    out = Path(out).resolve()
    return [str(WT / "lcnc-gateway" / ".venv" / "bin" / "python3"), "-I",
            str(WT / "scripts" / "test_support" / "restore_lan.py"),
            "--from", str(out / "pre.json"), "--out", str(out / "restore-post.json")]


def verify_return_hook(out: Path, env, show=_systemctl_show, cgroup_text: Optional[str] = None) -> dict:
    """Before anything is taken (Codex R572 MT-I91): the session runs in a
    systemd unit of THIS invocation whose ExecStopPost returns THIS run's
    take — `restore_lan.py --from <out>/pre.json --out <out>/restore-post.json`
    of the guided tree. An invocation id alone proves no hook; a missing, a
    foreign or an unreadable hook refuses before the LAN stops."""
    inv = env.get("INVOCATION_ID")
    if not inv:
        raise Refused("run the session as a systemd unit with ExecStopPost=restore_lan.py --from <out>/pre.json "
                      "(`prepare` prints the line): its final restore settles the owed return")
    try:
        cg = cgroup_text if cgroup_text is not None else Path("/proc/self/cgroup").read_text()
    except OSError as e:
        raise Refused(f"the session's own unit could not be read ({type(e).__name__})") from None
    unit = own_unit(cg)
    if not unit:
        raise Refused("the session runs in no systemd service unit — no return hook can be proven")
    try:
        props = show(unit)
    except Exception as e:  # noqa: BLE001 — unread is a refusal, never a pass
        raise Refused(f"the unit {unit} could not be read ({type(e).__name__})") from None
    if props.get("InvocationID") != inv:
        raise Refused(f"the unit {unit} is not this process's invocation")
    want = hook_argv(out)
    real = lambda x: os.path.realpath(x)

    def exact(path: str, argv: list[str]) -> bool:
        # the CLOSED form: the program is the argv's first word, every word
        # in its place, the file arguments as the same files, nothing more
        # the INVOCATION path itself (Codex R574): the venv's python3 is a
        # link to the system's — a resolved comparison admitted
        # /usr/bin/python3, which lacks the venv's modules (`websockets`) and
        # could never finish the return; program and argv[0] are THIS string
        if len(argv) != len(want) or path != want[0] or argv[0] != want[0]:
            return False
        return (argv[1] == want[1] and real(argv[2]) == real(want[2]) and argv[3] == want[3]
                and real(argv[4]) == real(want[4]) and argv[5] == want[5] and real(argv[6]) == real(want[6]))
    entries = re.findall(r"\{ path=(.*?) ; argv\[\]=(.*?) ; ", props.get("ExecStopPost", ""))
    if len(entries) != 1:
        raise Refused(f"the unit {unit} has {len(entries)} ExecStopPost entries — exactly ONE, the run's return, is admitted")
    path, argv = entries[0][0], entries[0][1].split()
    if not exact(path, argv):
        raise Refused(f"the unit {unit}'s ExecStopPost is not this run's return ({' '.join(want)})")
    return {"unit": unit, "invocation": inv}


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


# ── plan v6 §2: the LAN target rule ──
GUIDED_UNIT = "lcnc-sim-guided"
GATEWAY_UNIT = "lcnc-sim-gates"
HAL_KEYS = (("HAL", "HALFILE"), ("HAL", "POSTGUI_HALFILE"), ("HAL", "SHUTDOWN"), ("HAL", "HALCMD"))


def lan_lines(tree: Path) -> tuple[str, ...]:
    """The CLOSED list of lines the LAN variant adds to its shipped profile
    (v6 §0, read 2026-12-02): two jog/spindle switches and the tree's own
    [PYTHON] TOPLEVEL — normalised `KEY = value`."""
    return ("WEBUI_JOINT_JOG_BEFORE_HOMING = 1", "WEBUI_SPINDLE_BEFORE_HOMING = 1", "[PYTHON]",
            f"TOPLEVEL = {Path(tree)}/examples/sim_config/python/read_toplevel.py")


def _norm(line: str) -> str:
    return re.sub(r"\s*=\s*", " = ", line.strip(), count=1)


def _shown(line: str) -> str:
    """A drift line as it may be printed: never a token's value."""
    return "<a token line>" if "TOKEN" in line.upper() else line.strip()[:120]


def instance_path(pid: int, proc: Path = Path("/proc")) -> str:
    """The PATH of a process of the running LinuxCNC instance (its config's
    bin first — what a `loadusr` resolves), never the shell's."""
    try:
        raw = (Path(proc) / str(pid) / "environ").read_bytes()
    except OSError as e:
        raise Refused(f"the LAN instance's PATH was not read ({e})") from None
    for kv in raw.split(b"\0"):
        if kv.startswith(b"PATH="):
            return kv[5:].decode(errors="replace")
    raise Refused(f"the LAN instance (pid {pid}) has no PATH")


def which_on(path: str) -> Callable[[str], Optional[str]]:
    return lambda name: shutil.which(name, path=path)


def validate_lan_target(ini: str, running_ini: Optional[str], tree: Path, run_path: str) -> dict:
    """The running LAN variant of a shipped simulator profile (v6 §2), or
    Refused with the reason (never a traceback, never a token value):
    - the INI LinuxCNC runs;
    - named `<profile>.ini` or `<profile>_test.ini` of the LAN tree's own
      profiles; its sibling `<profile>.ini` in the same folder passes
      check_copy against the LAN tree's OWN templates with the instance's
      PATH (every HAL file and program the shipped one);
    - the running INI differs from the rendered template by nothing but the
      CLOSED list of LAN lines (each at most once; nothing missing) and runs
      the sibling's HAL lines."""
    tree = Path(tree)
    req = os.path.realpath(os.path.expanduser(ini))
    if not running_ini or req != os.path.realpath(os.path.expanduser(running_ini)):
        raise Refused("the INI is not the one LinuxCNC runs")
    sys.path.insert(0, str(WT / "scripts"))
    from test_support import live_target as lt
    from config_sync_check import drifted_lines
    from install_examples import render_ini, python_read_migration, PYTHON_MIGRATION_FILE, PYTHON_TOPLEVEL_ASSET
    sim = tree / "examples" / "sim_config"
    try:
        names = [p["ini"] for p in json.loads((sim / "profiles.json").read_text())["profiles"]]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Refused(f"the LAN tree's profiles were not read ({e})") from None
    name = os.path.basename(req)
    profile = name if name in names else (name[:-len("_test.ini")] + ".ini" if name.endswith("_test.ini") else None)
    if profile not in names:
        raise Refused(f"{name} is no LAN variant of a shipped profile of {tree.name}")
    sibling = os.path.join(os.path.dirname(req), profile)
    if not os.path.isfile(sibling):
        raise Refused(f"the sibling {profile} is missing beside {name}")
    try:
        lt.check_copy(sibling, sim_config=str(sim), which=which_on(run_path))
    except ValueError as e:
        raise Refused(f"the sibling {profile}: {e}") from None
    text = Path(req).read_text()
    template = (sim / profile).read_text()
    expected = render_ini(template, template, tree)
    try:
        owned = json.loads((Path(req).parent / PYTHON_MIGRATION_FILE).read_text())
    except (OSError, ValueError):
        owned = {}
    if isinstance(owned, dict) and isinstance(owned.get(profile), dict):
        expected, _own = python_read_migration(expected, profile, owned[profile].get("profile"),
                                               str(tree / PYTHON_TOPLEVEL_ASSET), None, False, [])
    missing, local = drifted_lines(expected, text, ini=True)
    if missing:
        raise Refused(f"{name} lacks a line of the shipped profile ({_shown(missing[0][1])})")
    allowed = lan_lines(tree)
    seen: dict[str, int] = {}
    for _n, line in local:
        key = _norm(line)
        if key not in allowed:
            raise Refused(f"{name} differs beyond the LAN lines ({_shown(line)})")
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            raise Refused(f"{name} repeats a LAN line ({_shown(line)})")
    got, sib = lt.ini_values(text), lt.ini_values(Path(sibling).read_text())
    for key in HAL_KEYS:
        if got.get(key, []) != sib.get(key, []):
            raise Refused(f"{name} runs other {key[1]} lines than {profile}")
    return {"ini": req, "sibling": sibling, "lan_lines": sorted(seen)}


# ── plan v6 §2: the candidate's build and its stamp ──
def build_candidate(tree: Path, candidate: str, run=subprocess.run, clock=time.time) -> dict:
    """`npm run build` in the LAN tree: before AND after, HEAD is the
    candidate and the tracked files are clean; the build REWROTE
    dist/index.html (a stale bundle is no candidate build); the stamp is
    {head, bundle, built_at}."""
    tree = Path(tree)

    def git(*a) -> str:
        r = run(["git", "-C", str(tree), *a], capture_output=True, text=True)
        if r.returncode != 0:
            raise Refused(f"git {a[0]} in the LAN tree failed (exit {r.returncode})")
        return r.stdout.strip()

    def at_candidate(when: str) -> str:
        head = git("rev-parse", "HEAD")
        if not head.startswith(candidate):
            raise Refused(f"{when}: the LAN tree is at {head[:8]}, not the candidate {candidate}")
        if git("status", "--porcelain", "--untracked-files=no"):
            raise Refused(f"{when}: the LAN tree has tracked changes — not the candidate's build")
        return head
    head = at_candidate("before the build")
    html = tree / "lcnc-webui" / "dist" / "index.html"
    t0 = clock()
    r = run(["npm", "run", "build"], cwd=str(tree / "lcnc-webui"), capture_output=True, text=True)
    if r.returncode != 0:
        tail = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()[-1:] or [""]
        raise Refused(f"the build failed (exit {r.returncode}): {tail[0][:160]}")
    if at_candidate("after the build") != head:
        raise Refused("the LAN tree's HEAD moved during the build")
    try:
        mtime = html.stat().st_mtime
    except OSError:
        raise Refused("the build left no dist/index.html") from None
    if mtime < t0 - 1:
        raise Refused("the build did not rewrite dist/index.html — a stale bundle is no candidate build")
    bundle = candidate_build(tree)
    if bundle is None:
        raise Refused("dist/index.html names no index-*.js bundle")
    return {"head": head, "bundle": bundle, "built_at": clock()}


def write_json(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, default=str) + "\n")
    tmp.replace(path)


# ── plan v6 §2: the production take ──
class Take:
    """The LAN sim taken for the session in its PRODUCTION form and given
    back (v6 §2). `begin`: ONE record (a trip waiting refuses), the tree at
    the candidate, the LAN target rule, the build and its stamp, pre.json and
    the owed-return marker, stop_lan (both recorded units stay stopped), the
    run's OWN test unit (the recorded gateway command and folder, its
    environment + LCNC_WEBUI_DEV=0; intent on disk before the start, the
    InvocationID after — restore_lan's state contract), /ready, the instance
    in that unit, `GET /` serving the stamp's bundle. `end`: restore_lan.
    restore (end_test_resources ends the own unit, the recorded ones return
    with their proofs) — the final restore of the session unit's ExecStopPost
    settles the marker."""
    def __init__(self, host, out: Path, candidate: str, *, rl, heavy, build=build_candidate,
                 path_of=instance_path, validate=validate_lan_target, ready_s: float = 180.0):
        self.host, self.out, self.candidate = host, Path(out), candidate
        self.rl, self.heavy, self.build, self.path_of, self.validate = rl, heavy, build, path_of, validate
        self.ready_s = ready_s
        self.unit = f"{GUIDED_UNIT}-{self.out.name}"       # one name per run, never reused (R287)
        self.state: dict = {}
        self.pre: Optional[dict] = None
        self.stopped = False
        self.info: dict = {"unit": self.unit}

    def _save(self, st=None) -> None:
        write_json(self.out / "state.json", self.state if st is None else st)

    def begin(self) -> dict:
        try:
            pre = self.rl.record(self.host)
        except Exception as e:  # noqa: BLE001 — TakeOverRefused and an unread host alike: nothing touched
            raise Refused(f"the take-over is refused: {e}") from None
        if not str(pre.get("head") or "").startswith(self.candidate):
            raise Refused(f"the LAN sim runs {str(pre.get('head'))[:8]}, not the candidate {self.candidate} — "
                          f"move it first (prepare)")
        gw_spec = (pre.get("units") or {}).get(GATEWAY_UNIT)
        if not gw_spec:
            raise Refused(f"{GATEWAY_UNIT} is not active — nothing to take in its production form")
        tree = Path(pre["tree"])
        self.info["target"] = self.validate(pre["ini"], self.host.gateway_ini(), tree, self.path_of(pre["instance"][1]))
        stamp = self.build(tree, self.candidate)
        self.info["stamp"] = stamp
        write_json(self.out / "build_stamp.json", stamp)
        st = self.out.stat()
        pre["run_id"] = [st.st_dev, st.st_ino]
        write_json(self.out / "pre.json", pre)
        # from the stop on the LAN instance's return is OWED (Codex R331 FI-I60 A)
        self.heavy.owe(str(self.out.resolve()))
        self.pre = pre
        self.stopped = True
        self.rl.stop_lan(self.host, pre)
        write_json(self.out / "pre.json", pre)            # with the hashes the stop left
        still = [u for u in pre["units"] if self.host.is_active(u)]
        if still:
            raise Refused(f"recorded unit(s) still active after the stop: {still}")
        env = [e for e in gw_spec.get("Environment", []) if not e.startswith("LCNC_WEBUI_DEV=")] + ["LCNC_WEBUI_DEV=0"]
        spec = {"ExecStart": list(gw_spec["ExecStart"]), "WorkingDirectory": gw_spec["WorkingDirectory"], "Environment": env}
        self.info["spec_env_keys"] = sorted(e.split("=", 1)[0] for e in env)
        # what identifies the start if this process dies before its ownership is written (R288)
        self.state.update(test_unit_intent=self.unit, test_unit_wd=spec["WorkingDirectory"], test_ini=spec["ExecStart"][-1])
        self._save()
        self.host.start(self.unit, spec)
        invocation = self.host.unit_status(self.unit).get("invocation")
        if not invocation:
            raise Refused(f"{self.unit} started without an InvocationID — its ownership is not proven")
        self.state.update(test_unit=self.unit, test_unit_invocation=invocation)
        self._save()
        if not self.host.wait_ready(self.ready_s):
            raise Refused(f"the production gateway did not answer /ready within {self.ready_s:g} s")
        inst = self.host.lan_instance()
        if not inst or not self.host.unit_owns(self.unit, inst[1]):
            raise Refused(f"no LinuxCNC instance of {self.unit} found")
        serving = getattr(self.host, "serving_mode", None)
        mode = serving() if callable(serving) else None
        self.info["serving"] = mode
        if mode != f"production:{stamp['bundle']}":
            raise Refused(f"the gateway serves {mode!r}, not the stamp's bundle {stamp['bundle']}")
        return {"pre": pre, **self.info}

    def end(self) -> Optional[dict]:
        """The return — only once something was taken (the stop began)."""
        if not self.stopped:
            return None
        out = self.rl.restore(self.host, self.pre, self.state, first=self.out / "restore.json", save=self._save)
        self._save()
        self.info["restore"] = out
        write_json(self.out / "take.json", self.info)
        return out


def with_take(take: Take, body: Callable[[dict], object]) -> dict:
    """begin → body → end in `finally`: whatever the body raises, the return
    runs (the session unit's ExecStopPost restores again from pre.json)."""
    result: dict = {}
    try:
        result["begin"] = take.begin()
        result["body"] = body(result["begin"])
    finally:
        result["restore"] = take.end()
    return result


def preconditions(candidate: str, lock_wait: float):
    """Inside the lock: the review flag absent and the host the take reads
    (the tree's own SystemHost — GUIDED_TREE)."""
    sys.path.insert(0, str(WT / "scripts"))
    from test_support import restore_lan as rl
    from test_support import heavy_lock as heavy
    from test_support.system_host import SystemHost
    if FLAG.exists():
        raise Refused("codex-review.flag is set — not now")
    return SystemHost(), rl, heavy


def main(argv=None, env=None) -> int:
    env = os.environ if env is None else env
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare"); p.add_argument("--candidate", required=True); p.add_argument("--from-head")
    p.add_argument("--out", default="<run-dir>")
    r = sub.add_parser("restore"); r.add_argument("--candidate", required=True); r.add_argument("--back", required=True)
    s = sub.add_parser("session")
    s.add_argument("--candidate", required=True)
    s.add_argument("--device", required=True, help="the device's public id (Settings › Devices); "
                                                    "@only = the one live page of any device (the dry run's stand-in)")
    s.add_argument("--operator", choices=("chat", "playwright"), default="chat",
                   help="playwright: the dry run — operator_stand_in.mjs acts (sequencing only)")
    s.add_argument("--stand-in-url", default="http://127.0.0.1:8000/")
    s.add_argument("--stand-in-arg", action="append", default=[], help="passed on, e.g. --skip baseline-camera")
    s.add_argument("--program", required=True, help="a local file: its text goes into the LAN program folder as "
                   f"a new write-once file in the run's own frozen space in the program folder (left in place)")
    s.add_argument("--out", required=True)
    s.add_argument("--target", choices=("vm",), default="vm", help="machine (read-only) is built after the operator's go")
    s.add_argument("--lock-wait", type=float, default=LOCK_WAIT_S)
    s.add_argument("--attempts", type=int, default=2)
    s.add_argument("--log-dir", help="the LAN sim's log dir (default: <tree>/runlogs)")
    s.add_argument("--declared-max-samples", type=int, default=None,
                   help="the lifted sample cap the operator sets in the console (v6 §1) — REQUIRED")
    s.add_argument("--product-cap-control", action="store_true",
                   help="before the cap: one check at the product cap to its natural end (v6 §1, optional)")
    a = ap.parse_args(argv)
    if a.cmd == "prepare":
        print(f"1. move the LAN sim to the candidate (lan_move takes the heavy lock itself, wait=0):\n"
              f"  {WT}/lcnc-gateway/.venv/bin/python3 -I {LAN_MOVE} {a.from_head or '<the LAN head>'} {a.candidate} <out.json>\n"
              f"2. run the session as a systemd unit whose ExecStopPost is the final restore (it settles the owed marker):\n"
              f"  systemd-run --user --unit=checks-guided -p WorkingDirectory={WT} -E GUIDED_TREE={WT} \\\n"
              f"    -p 'ExecStopPost={' '.join(hook_argv(Path(a.out)))}' \\\n"
              f"    {WT}/lcnc-gateway/.venv/bin/python3 -I {HERE}/checks_guided.py session --candidate {a.candidate} "
              f"--out {a.out} --declared-max-samples <n> …")
        return 0
    if a.cmd == "restore":
        print(f"  {WT}/lcnc-gateway/.venv/bin/python3 -I {LAN_MOVE} {a.candidate} {a.back} <out.json>")
        return 0
    out = claim_out(Path(a.out))      # before the lock and anything else: a new folder or nothing
    if a.declared_max_samples is None or a.declared_max_samples <= 0:
        raise Refused("--declared-max-samples <n> (a positive integer) is required: the check phases run at a "
                      "declared cap (v6 §1)")
    verify_return_hook(out, env)            # MT-I91: the hook of THIS run, before the lock and any take
    sys.path.insert(0, str(WT / "scripts"))
    from test_support.heavy_lock import heavy_lock
    from test_support import live_target as lt
    with heavy_lock(f"checks_guided {a.candidate[:8]}", wait=a.lock_wait):
        host, rl, heavy = preconditions(a.candidate, a.lock_wait)
        take = Take(host, out, a.candidate, rl=rl, heavy=heavy)

        def body(begun: dict):
            pre = begun["pre"]
            tree = Path(pre["tree"])
            build = begun["stamp"]["bundle"]
            values = lt.ini_values(Path(pre["ini"]).read_text())
            token = (values.get(("DISPLAY", "WEBUI_TOKEN")) or [""])[-1]
            prefix = (values.get(("DISPLAY", "PROGRAM_PREFIX")) or [""])[-1]
            if not prefix:
                raise Refused("the LAN INI names no [DISPLAY] PROGRAM_PREFIX — the fixture has no program folder")
            return run_session(a, out, tree, build, token, prog_dir=Path(os.path.expanduser(prefix)))
        result = with_take(take, body)
        rs = result.get("restore") or {}
        print(f"TAKE: restore {rs.get('outcome')}", flush=True)
    rep = gr.report(out) if (out / "session.json").exists() else None
    if rep is not None:
        (out / "guided-report.json").write_text(json.dumps(rep, indent=2, default=str))
    return 0


OLD_QUIET_S = 2.0          # the older check requests silent this long before a phase begins
NARROW_LEAD_S = 6.0        # the narrow relation held this long before a phase begins (a flush + the span's lead)
CLOCK_NARROW_MS = 250.0    # a worker↔page relation at most this wide before a phase begins (v4 §2's backlog flag)
RENEWED_KINDS = ("idle", "camera", "dialog")   # the check-mode phases that get a fresh check per attempt (not the run)


def _sha(text: str) -> str:
    import hashlib
    return hashlib.sha256(text.encode()).hexdigest()


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        view = view[n:]
    os.fsync(fd)


class FixtureSpace:
    """The run's OWN publication namespace in the LAN program folder (Codex
    R573 MT-I90 rests A/B): a hidden directory created EXCLUSIVELY
    (`.checks-guided-<run>`, held by a directory fd); every publication — the
    first included — a NEW write-once file (`O_EXCL` through that fd, 0444);
    the directory FROZEN (0500) from its last create through the loader's
    open, so no entry in it can be created, renamed, replaced or removed
    without a deliberate chmod; nothing is ever rewritten, renamed, reused or
    deleted by the driver — the directory is LEFT IN PLACE, its path in the
    report (the removal is a deliberate step after the session).
    The one boundary no path-based loader closes: the directory's own NAME
    lives in the operator's writable folder — covered after the load by the
    published digest (`load_fixture`), before anything starts."""

    PREFIX = ".checks-guided-"

    def __init__(self, prog_dir: Path, run_name: str, body: str):
        self.root = Path(prog_dir) / f"{self.PREFIX}{run_name}"
        try:
            os.mkdir(self.root, 0o700)
        except FileExistsError:
            raise Refused(f"{self.root} exists — a run's space is created exclusively, never reused") from None
        self.dfd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        st = os.fstat(self.dfd)
        self.ident = (st.st_dev, st.st_ino)
        self.body, self.k, self.files, self.lost = body, 0, {}, None
        os.fchmod(self.dfd, 0o500)

    def publish(self) -> dict:
        """A NEW file for this publication (thawed for exactly its create),
        frozen again, verified; returns {path, name, digest}."""
        if self.lost:
            raise Refused(self.lost)
        # the space as the run left it — frozen, its own, nothing foreign —
        # BEFORE the driver thaws it for its create (its own thaw would hide one)
        try:
            why = self._space_why()
        except OSError as e:
            why = f"the run's space cannot be read ({type(e).__name__})"
        if why:
            self.lost = f"{why} — nothing loaded"
            raise Refused(self.lost)
        k = self.k
        self.k += 1
        text = self.body if k == 0 else f"(checks-guided renewal {k})\n" + self.body
        name = f"fixture-{k:03d}.ngc"
        os.fchmod(self.dfd, 0o700)
        try:
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o444, dir_fd=self.dfd)
        except OSError as e:
            os.fchmod(self.dfd, 0o500)
            self.lost = f"the publication's name is taken in the run's space ({type(e).__name__}) — nothing loaded"
            raise Refused(self.lost) from None
        try:
            try:
                _write_all(fd, text.encode())
                st = os.fstat(fd)
            finally:
                os.close(fd)
        finally:
            os.fchmod(self.dfd, 0o500)
        self.files[name] = (st.st_dev, st.st_ino, _sha(text))
        self.verify(name)
        return {"path": str(self.root / name), "name": name, "digest": _sha(text)}

    def verify(self, name: str) -> None:
        """The space and its file still exactly the run's, the directory still
        frozen and reached by its name: else lost for good (Refused)."""
        try:
            why = self._why(name)
        except OSError as e:
            why = f"the run's space cannot be read ({type(e).__name__})"
        if why:
            self.lost = f"{why} — nothing loaded"
            raise Refused(self.lost)

    def _space_why(self) -> Optional[str]:
        st = os.fstat(self.dfd)
        if stat.S_IMODE(st.st_mode) != 0o500:
            return "the run's space was thawed by another writer"
        lst = os.lstat(self.root)
        if stat.S_ISLNK(lst.st_mode) or (lst.st_dev, lst.st_ino) != self.ident:
            return "the run's space was replaced under its name"
        entries = set(os.listdir(self.dfd))
        if entries - set(self.files):
            return f"a foreign entry in the run's space ({len(entries - set(self.files))})"
        return None

    def _why(self, name: str) -> Optional[str]:
        why = self._space_why()
        if why:
            return why
        fst = os.stat(name, dir_fd=self.dfd, follow_symlinks=False)
        dev, ino, digest = self.files[name]
        if not stat.S_ISREG(fst.st_mode) or (fst.st_dev, fst.st_ino) != (dev, ino):
            return "the publication was replaced"
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=self.dfd)
        try:
            data = b""
            while True:
                chunk = os.read(fd, 1 << 20)
                if not chunk:
                    break
                data += chunk
        finally:
            os.close(fd)
        if hashlib.sha256(data).hexdigest() != digest:
            return "the publication was changed by another writer"
        return None

    def close(self) -> str:
        """Left in place (never deleted by the driver); the report names it."""
        try:
            os.close(self.dfd)
        except OSError:
            pass
        return f"left in place: {self.root} ({len(self.files)} publication(s)) — remove it deliberately after the session"


def load_fixture(sess, rec: dict, timeout: float = 600.0, clock=time.monotonic, sleep=time.sleep,
                 verify: Optional[Callable[[], None]] = None) -> None:
    """`verify` (the run's space, frozen: Refused → no load), `load_file`
    (armed for that command only), then wait until the gateway PUBLISHED
    exactly this file and text (its preview origin: file + source hash) — the
    phases never start on another program or an unparsed one. A publication
    under the fixture's name with ANOTHER text (the space's name replaced in
    the operator's folder, the one boundary a path loader leaves) ends the
    session at once, before anything starts."""
    if verify is not None:
        verify()
    sess.armed_for(lambda: sess.send("load_file", path=rec["path"]))
    end = clock() + timeout
    while True:
        o = getattr(sess.gw, "preview_origin", None) or {}
        same_file = Path(str(o.get("file"))).resolve() == Path(rec["path"]).resolve()
        if same_file and o.get("source") == rec["digest"]:
            return
        if same_file and o.get("source") not in (None, rec["digest"]):
            raise Breach("the program published under the fixture's name is not this run's text — nothing starts")
        if clock() > end:
            raise Refused(f"the published program is not the fixture within {timeout:g} s")
        sleep(0.2)


def run_session(a, out: Path, tree: Path, build: str, token: str, prog_dir: Optional[Path] = None) -> None:
    """The session on the take's production instance: the driver's own client
    from the machine prep to the end (it covers the client gap)."""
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
    # a person answers through the coordinator's relay: the waits for the
    # operator's own acts are longer in the chat (the phases' lengths unchanged)
    timeouts = CHAT_TIMEOUTS if a.operator == "chat" else None
    sess = Session(gw, tail, op, device_id=a.device, build=build, out=out, program=a.program, attempts=a.attempts,
                   timeouts=timeouts,
                   wdtail=wdtail, boots=boots, gwlog=gwlog, declared_max_samples=a.declared_max_samples,
                   control=a.product_cap_control)
    space = None
    sess.page_prompt = a.operator == "chat"     # the person opens the production page when asked
    try:
        sess.prepare_machine()
        if prog_dir is None:
            raise Refused("no program folder for the fixture")
        space = FixtureSpace(prog_dir, out.name, Path(a.program).read_text())
        sess.fixture_space = space
        fx = space.publish()
        sess.note({"name": "fixture", "kind": "fixture", "space": str(space.root), **fx})
        load_fixture(sess, fx, verify=lambda: space.verify(fx["name"]))
        sess.run()
    except (Breach, NotAdmitted, Refused) as e:
        sess.breach = sess.breach or f"{type(e).__name__}: {e}"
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
        if space is not None:
            # never deleted by the driver (R573 MT-I90 B): left, named
            sess.note({"name": "fixture-left", "kind": "fixture", "outcome": space.close(), "space": str(space.root)})
        sess.write()
        sess.save_trace(boots, [])
        gw.stop.set()
        gw.ws.close()
        if isinstance(op, PlaywrightOperator):
            op.close()


if __name__ == "__main__":
    sys.exit(main())
