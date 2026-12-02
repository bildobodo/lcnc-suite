"""The guided driver's sequencing with a stand-in for the operator, the page
and the gateway (plan guided v1 §3, v2 §6: the dry run proves the sequencing
only — refused / late prompts, missing confirmations, the mode difference;
Codex R562 MT562-04). No socket, no browser, no machine.

    /home/cnc/lcnc-suite-checks/lcnc-gateway/.venv/bin/python3 -m pytest -q test_checks_guided.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import stat

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import checks_guided as cg      # noqa: E402


@pytest.fixture(autouse=True)
def _private_heavy_lock(tmp_path, monkeypatch):
    """No test — and no mutant of the driver under test — ever takes the REAL
    heavy lock (the H4 mutant of 2026-12-02 reached it for a moment): the
    lock module's file is a test's own."""
    sys.path.insert(0, str(cg.WT / "scripts"))
    import test_support.heavy_lock as hl
    monkeypatch.setattr(hl, "LOCK", tmp_path / "private-heavy.lock")
    yield
    # the frozen spaces (0500) thawed so the test's folder can be removed
    import os as _os
    for d, dirs, files in _os.walk(tmp_path):
        for x in dirs:
            try:
                _os.chmod(_os.path.join(d, x), 0o700, follow_symlinks=False)
            except (OSError, NotImplementedError):
                pass


class World:
    """A fake clock driving a fake page (perf rows every 3 s, marks and
    action rows when the stand-in acts) and a fake gateway."""
    WALL0 = 1_800_000_000.0

    def __init__(self, trace: Path, page="P", device="D", build="index-X.js"):
        self.t = 0.0
        self.trace, self.page, self.device, self.build = trace, page, device, build
        self.events: list[tuple[float, callable]] = []
        self.next_perf = 0.0
        self.conn = 1
        self.seq = 0
        self.gid = 0
        trace.write_text("")

    def clock(self): return self.t
    def wall(self): return self.WALL0 + self.t

    def sleep(self, dt):
        end = self.t + dt
        while True:
            due = [e for e in self.events if e[0] <= end]
            nxt = min([e[0] for e in due] + [self.next_perf] + [end])
            self.t = max(self.t, nxt)
            if self.t >= self.next_perf:
                for pg in [self.page] + getattr(self, "extra_pages", []):
                    keep, self.page = self.page, pg
                    self.row("viewer.perf", {"device": self.device, "build": self.build, "conn": self.conn, "win_start": 0, "win_end": 0,
                                             "marks": {"sim": getattr(self, "sim", None)}})
                    self.page = keep
                self.next_perf = self.t + 3
            for e in [e for e in self.events if e[0] <= self.t]:
                self.events.remove(e)
                e[1]()
            if self.t >= end:
                return

    def at(self, dt, fn):
        self.events.append((self.t + dt, fn))

    def row(self, kind, fields):
        with open(self.trace, "a") as f:
            f.write(json.dumps({"tag": f"browser.{kind}", "page": self.page, "t_wall_ns": int(self.wall() * 1e9), **fields}) + "\n")

    def mark(self, mark_kind, **kw):
        self.seq += 1
        self.row("mark", {"mark": mark_kind, "seq": self.seq, **kw})


class FakeGateway:
    def __init__(self, world):
        self.w = world
        self.error = None
        self.safety_trip = None
        self.clients = []
        self.status = {"interp_state": 1, "paused": False}
        self.requests: list[tuple[str, dict]] = []
        self.armed = False
        self.run_basis = None
        self.runs = 0

    @property
    def last_frame(self): return self.w.t

    def request(self, cmd, **kw):
        self.requests.append((cmd, kw))
        if cmd == "arm":
            self.armed = kw.get("armed")
        if cmd == "cycle_resume":
            self.status.update(paused=False, interp_state=2)
        if cmd == "abort":
            self.status.update(paused=False, interp_state=1)
        return {"ok": True}

    def start_program(self, cmd, consent_kind="unchecked", **kw):
        self.requests.append((cmd, {"consent_kind": consent_kind}))
        assert self.armed, "a start only from the driver's own arm"
        self.status.update(interp_state=2, paused=False)
        self.runs += 1
        self.run_basis = {"run_id": 40 + self.runs, "state": "sent"}
        return {"ok": True}


class StandIn:
    """The operator: acts on prompts as told (`skip`: steps it ignores once
    or always; `late`: a delay)."""
    def __init__(self, world, gw, skip=(), never=(), late=0.0, reload_at=None, reconnect_at=None):
        self.w, self.gw, self.skip, self.never, self.late = world, gw, set(skip), set(never), late
        self.prompts: list[str] = []
        self.reload_at, self.reconnect_at = reload_at, reconnect_at
        self.req = 0

    def prompt(self, step, text):
        self.prompts.append(step)
        if step in self.never or step in self.skip:
            self.skip.discard(step)
            return
        w, d = self.w, self.late
        if self.reload_at == step:
            w.at(d + 1, lambda: setattr(w, "page", "P2"))
        if self.reconnect_at == step:
            self.reconnect_at = None
            w.at(d + 1, lambda: setattr(w, "conn", w.conn + 1))
        if step.endswith("-sim"):
            on = step.startswith("check")
            w.at(d + 2, lambda: (setattr(w, "sim", on), w.mark("sim", on=on)))
        elif step.endswith("camera"):
            w.gid += 1
            g = w.gid
            w.at(d + 1, lambda: w.mark("camera_start", gesture=g))
            w.at(d + 26, lambda: w.mark("camera", gesture=g, final=True, part=1))
        elif step.endswith("dialog"):
            w.at(d + 2, lambda: w.mark("dialog", state="open", id="dlg-1", title="Settings"))
            w.at(d + 27, lambda: w.mark("dialog", state="closed", id="dlg-1", title="Settings"))
        elif step.endswith("pause"):
            self.req += 1
            rid = f"t-{self.req}"
            w.at(d + 2, lambda: (w.row("action", {"action": "pause", "outcome": "done", "req_id": rid}),
                                 self.gw.status.update(paused=True, interp_state=3)))
        elif step.endswith("abort"):
            self.req += 1
            rid = f"t-{self.req}"
            w.at(d + 2, lambda: (w.row("action", {"action": "abort", "outcome": "done", "req_id": rid}),
                                 self.gw.status.update(paused=False, interp_state=1)))


VALID = {"status": "valid attempt", "problems": []}


def session(tmp_path, evaluate=None, **op):
    """The fake world; the on-the-spot judgement a stub (VALID unless the test
    says otherwise) — the real one runs in test_the_driver_session_goes_through_the_report."""
    w = World(tmp_path / "trace.ndjson")
    gw = FakeGateway(w)
    stand = StandIn(w, gw, **op)
    w.sleep(3.5)   # the page's first rows
    s = cg.Session(gw, cg.TraceTail(w.trace, from_end=False), stand, device_id="D", build="index-X.js",
                   out=tmp_path / "run", clock=w.clock, sleep=w.sleep, wall=w.wall,
                   evaluate=evaluate or (lambda rec: dict(VALID)))
    return w, gw, stand, s


def steps(s):
    return [(x["name"], x.get("attempt"), x.get("outcome")) for x in s.steps if "outcome" in x]


def test_the_whole_sequence_with_a_willing_operator(tmp_path):
    w, gw, stand, s = session(tmp_path)
    s.run()
    out = steps(s)
    for mode in ("baseline", "check"):
        assert (f"{mode}-sim", 1, "confirmed") in out
        for name in ("camera", "dialog", "run-camera", "pause", "abort", "idle"):
            assert (f"{mode}-{name}", 1, "admitted") in out, (mode, name, out)
    cmds = [c for c, _ in gw.requests]
    assert "mdi" not in cmds, "never a prompt through MDI"
    assert cmds.count("cycle_start") == 2 and cmds.count("cycle_resume") == 2
    assert "abort" not in cmds, "the operator's Abort ended each run: no backstop"
    # armed only around its own commands
    arms = [kw["armed"] for c, kw in gw.requests if c == "arm"]
    assert arms == [True, False] * 4 and not gw.armed
    saved = json.loads((tmp_path / "run" / "session.json").read_text())
    assert saved["page"] == "P" and saved["conn"] == 1 and saved["breach"] is None
    assert all("g0" in x and "g1" in x for x in saved["steps"] if x.get("kind") in ("camera", "dialog", "idle", "run_camera"))
    # the run phase's steps carry the run the driver started
    assert {x.get("run_id") for x in saved["steps"] if x.get("kind") in ("run_camera", "action")} == {41, 42}
    # the marks and the measurement are apart (R566 MT-I89)
    cam = next(x for x in saved["steps"] if x["name"] == "check-camera")
    assert cam["marks"] == "confirmed" and cam["measurement"] == "valid attempt"


def test_a_refused_prompt_gets_a_new_named_attempt(tmp_path):
    w, gw, stand, s = session(tmp_path, skip=("baseline-camera",))
    s.run(modes=("baseline",))
    out = steps(s)
    assert ("baseline-camera", 1, "not admitted") in out and ("baseline-camera", 2, "admitted") in out


def test_a_late_operator_is_not_confirmed_and_a_missing_confirmation_stays_named(tmp_path):
    w, gw, stand, s = session(tmp_path, never=("baseline-dialog",))
    s.run(modes=("baseline",))
    out = steps(s)
    assert [o for n, _, o in out if n == "baseline-dialog"] == ["not admitted", "not admitted"]
    assert all(x["marks"] == "not confirmed" for x in s.steps if x.get("name") == "baseline-dialog")
    assert stand.prompts.count("baseline-dialog") == 2


def test_r566_missing_evidence_on_the_spot_is_a_new_named_attempt_a_valid_bad_one_stays(tmp_path):
    seen = []

    def judge(rec):
        seen.append((rec["name"], rec["attempt"]))
        if rec["name"] == "baseline-camera" and rec["attempt"] == 1:
            return {"status": "not proven", "problems": ["camera activity 9.0 s < 15 s"]}
        if rec["name"] == "baseline-dialog":
            return {"status": "valid attempt", "problems": [], "targets": {"status_age_p95_lt_50": "NOT MET"}}
        return dict(VALID)
    w, gw, stand, s = session(tmp_path, evaluate=judge)
    s.run(modes=("baseline",))
    out = steps(s)
    assert ("baseline-camera", 1, "not admitted") in out and ("baseline-camera", 2, "admitted") in out
    assert [o for n, _, o in out if n == "baseline-dialog"] == ["admitted"], "a valid attempt that misses a target is kept"
    first = next(x for x in s.steps if x["name"] == "baseline-camera")
    assert first["problems"] == ["camera activity 9.0 s < 15 s"], "the first attempt stays with its numbers"
    dlg = next(x for x in s.steps if x["name"] == "baseline-dialog")
    assert dlg["targets"] == {"status_age_p95_lt_50": "NOT MET"}


def test_an_abort_tap_that_never_comes_ends_by_the_backstop(tmp_path):
    w, gw, stand, s = session(tmp_path, never=("baseline-abort",))
    s.run(modes=("baseline",))
    cmds = [c for c, _ in gw.requests]
    assert cmds[-2:] == ["abort", "arm"] and gw.requests[-1][1] == {"armed": False}
    assert any(x.get("name") == "backstop-abort" for x in s.steps)
    assert [o for n, _, o in steps(s) if n == "baseline-abort"] == ["not admitted", "not admitted"]
    assert cmds.count("cycle_start") == 2, "a new run for the repeated Abort"
    assert gw.status["interp_state"] == 1


def test_r566_a_pause_not_admitted_is_resumed_and_asked_again(tmp_path):
    def judge(rec):
        return {"status": "not proven", "problems": ["no effect after the fire"]} if (rec["name"], rec["attempt"]) == ("baseline-pause", 1) else dict(VALID)
    w, gw, stand, s = session(tmp_path, evaluate=judge)
    s.run(modes=("baseline",))
    out = steps(s)
    assert [o for n, _, o in out if n == "baseline-pause"] == ["not admitted", "admitted"]
    assert [c for c, _ in gw.requests].count("cycle_resume") == 2


def _run_end_session(tmp_path, stop_after, in_judgement=False):
    """The program ends `stop_after` s after the run-camera prompt (or inside
    the judgement); the judgement stub reads the driver's note the way the
    real one reads the frames: a run end before the window's end is no
    admission."""
    def judge(rec):
        if in_judgement and rec.get("kind") == "run_camera":
            gw.status.update(interp_state=1)
        ended = rec.get("run_ended_g")
        # the gesture's window ends 26 s after the prompt in this world (StandIn)
        if rec.get("kind") == "run_camera" and ended is not None and ended < rec["g0"] + 26_000:
            return {"status": "not proven", "problems": ["the run through the window: not running"]}
        return dict(VALID)
    w, gw, stand, s = session(tmp_path, evaluate=judge)
    plain = stand.prompt

    def prompt(step, text):
        plain(step, text)
        if step.endswith("run-camera") and not in_judgement:
            w.at(stop_after, lambda: gw.status.update(interp_state=1))
    stand.prompt = prompt
    s.run(modes=("baseline",))          # never an unhandled exception
    return w, gw, s


@pytest.mark.parametrize("stop_after,stage", [(10, "gesture"), (26.5, "quiet wait"), (31, "follow-up")])
def test_r567_a_run_end_in_any_stage_finishes_and_records_the_attempt(tmp_path, stop_after, stage):
    w, gw, s = _run_end_session(tmp_path, stop_after)
    rc = [x for x in s.steps if x.get("name") == "baseline-run-camera"]
    assert len(rc) == 1, stage
    assert rc[0]["run_ended_g"] is not None and rc[0]["marks"] == "confirmed"
    # inside the window: not admitted; after the window's end: its evidence admits it
    assert rc[0]["outcome"] == ("not admitted" if stage == "gesture" else "admitted"), (stage, rc[0])
    saved = json.loads((tmp_path / "run" / "session.json").read_text())
    assert any(x.get("name") == "baseline-run-camera" for x in saved["steps"])


def test_r567_a_run_end_during_the_judgement_is_recorded(tmp_path):
    w, gw, s = _run_end_session(tmp_path, 0, in_judgement=True)
    rc = [x for x in s.steps if x.get("name") == "baseline-run-camera"]
    assert len(rc) == 1 and rc[0]["outcome"] == "admitted"


def test_r567_the_final_report_is_reached_after_a_driver_error(tmp_path, monkeypatch):
    """main()'s session: any error is named, the backstop and the artefacts
    come, and the report after them (the flow, with the LAN parts faked)."""
    import guided_report as gr
    w, gw, stand, s = session(tmp_path)

    def boom(*_a, **_k):
        raise ValueError("synthetic driver fault")
    s.camera = boom
    try:
        s.run(modes=("baseline",))
    except ValueError as e:
        s.breach = f"driver error: {e}"
    s.write(); s.save_trace([], [])
    rep = gr.report(tmp_path / "run")
    assert "phases" in rep and json.loads((tmp_path / "run" / "session.json").read_text())["breach"].startswith("driver error")
    src = Path(cg.__file__).read_text()
    assert "except Exception as e:  # noqa: BLE001 — named in the session" in src, "main() catches every driver error"


def test_r566_a_connection_change_of_the_same_page_discards_the_attempt(tmp_path):
    w, gw, stand, s = session(tmp_path, reconnect_at="baseline-dialog")
    s.run(modes=("baseline",))
    out = steps(s)
    assert ("baseline-dialog", 1, "discarded") in out and ("baseline-dialog", 2, "admitted") in out
    assert s.page == "P" and s.conn == 2


def test_another_client_armed_is_a_breach(tmp_path):
    w, gw, stand, s = session(tmp_path)
    w.at(60, lambda: gw.clients.append({"ip": "10.0.0.9", "armed": True}))
    with pytest.raises(cg.Breach):
        s.run(modes=("baseline",))
    assert "other client" in s.breach


def test_a_trip_admits_no_further_send_but_the_abort_and_disarm(tmp_path):
    w, gw, stand, s = session(tmp_path)
    gw.safety_trip = {"id": "x"}
    with pytest.raises(cg.NotAdmitted):
        s.send("cycle_resume")
    gw.status["interp_state"] = 2
    s.backstop_abort("trip")
    assert [c for c, _ in gw.requests] == ["abort", "arm"] and gw.requests[-1][1] == {"armed": False}
    assert not any(c in ("safety_trip_ack", "estop_reset", "machine_on") for c, _ in gw.requests)


def test_a_reload_mid_step_discards_it_and_binds_again(tmp_path):
    w, gw, stand, s = session(tmp_path, reload_at="baseline-dialog")
    s.run(modes=("baseline",))
    out = steps(s)
    assert ("baseline-dialog", 1, "discarded") in out
    assert s.page == "P2"


def test_two_pages_of_the_device_bind_none(tmp_path):
    w, gw, stand, s = session(tmp_path)
    w.extra_pages = ["Q"]          # a second tab of the same device stays open
    w.sleep(4)
    with pytest.raises(cg.Refused, match="2 live pages"):
        s.bind()


def test_the_machine_mode_is_not_built():
    with pytest.raises(SystemExit):
        cg.main(["session", "--candidate", "abc", "--device", "D", "--program", "p", "--out", "o", "--target", "machine"])


def test_the_fixture_proposal():
    text = cg.guided_fixture(4)
    assert "G43.1 Z1.6" in text and "Z-189.900" in text
    assert "X660.000 Y450.000" in text and "M2" in text


def test_the_watchdog_log_is_read_with_the_gateway_clock(tmp_path):
    """R566 MT-I87: each read stamped before AND after itself; a missing file,
    a rotation and a shorter file are failed reads, never empty ones."""
    log = tmp_path / "hal_watchdog.log"
    log.write_text("[HB-RECV] +10ms watchdog ready\n")
    t = {"ms": 1000.0}

    def clock():
        t["ms"] += 1.0          # every stamp a moment later: before < after
        return t["ms"]
    lt = cg.LogTail(log, clock)
    assert lt.head["line"].startswith("[HB-RECV]") and lt.head["ino"] == log.stat().st_ino
    with open(log, "a") as f:
        f.write("[HB-RISING] +5000ms True-to-True gap 260ms\n")
    lt.poll()
    lt.poll()
    a, b = lt.reads
    assert a["ok"] and a["lines"] == ["[HB-RISING] +5000ms True-to-True gap 260ms"] and a["t_before"] < a["t_after"]
    assert b["ok"] and b["lines"] == [] and b["t_before"] > a["t_after"]
    log.write_text("short\n")                          # truncated in place
    lt.poll()
    assert not lt.reads[-1]["ok"] and "shorter" in lt.reads[-1]["why"]
    log.unlink()
    lt.poll()
    assert not lt.reads[-1]["ok"]
    log.write_text("[HB-RECV] +1ms watchdog ready\n")   # recreated: another inode (most file systems)
    lt.poll()
    assert not lt.reads[-1]["ok"]


def test_a_log_that_never_existed_reads_nothing_successfully(tmp_path):
    lt = cg.LogTail(tmp_path / "never.log", lambda: 0.0)
    for _ in range(5):
        lt.poll()
    assert lt.head["ino"] is None and not any(r["ok"] for r in lt.reads)


def test_the_driver_session_goes_through_the_report(tmp_path):
    """The driver's own session.json — its binding, switch, run and backstop
    notes beside the phases — read by guided_report.report without a crash:
    the notes are notes, every phase and action step is evaluated."""
    import guided_report as gr
    w, gw, stand, s = session(tmp_path, never=("baseline-abort",))
    s.run(modes=("baseline",))
    s.save_trace([], [])
    rep = gr.report(tmp_path / "run")
    names = {p["name"] for p in rep["phases"]}
    assert {"baseline-idle", "baseline-camera", "baseline-dialog", "baseline-run-camera"} <= names
    assert {n["name"] for n in rep["notes"]} >= {"bind", "baseline-sim", "baseline-run", "backstop-abort"}
    assert all(p["status"] in ("not proven", "valid attempt", "discarded") for p in rep["phases"])


def test_the_driver_shown_armed_a_moment_after_its_own_disarm_is_no_breach(tmp_path):
    w, gw, stand, s = session(tmp_path)
    plain = gw.request

    def lagging(cmd, **kw):
        r = plain(cmd, **kw)
        if cmd == "arm" and kw.get("armed"):
            gw.clients = [{"ip": "127.0.0.1", "armed": True}]
        elif cmd == "arm":
            w.at(0.5, lambda: setattr(gw, "clients", [{"ip": "127.0.0.1", "armed": False}]))   # the next publication
        return r
    gw.request = lagging
    s.run(modes=("baseline",))
    assert s.breach is None
    # a client armed past the grace is a breach
    gw.clients = [{"ip": "10.0.0.9", "armed": True}]
    w.sleep(3)
    with pytest.raises(cg.Breach):
        s.guard()


def test_a_trackpad_scroll_is_a_camera_attempt(tmp_path):
    w, gw, stand, s = session(tmp_path)
    w.gid += 1
    g = w.gid

    def wheel_operator(step, text):
        stand.prompts.append(step)
        w.at(26, lambda: w.mark("camera", gesture=g, input="wheel", final=True, part=1))
    s.op = type("Op", (), {"prompt": staticmethod(wheel_operator)})()
    s.bind()
    s.camera("check")
    assert ("check-camera", 1, "admitted") in steps(s)


def test_the_real_on_the_spot_judgement_runs_on_the_session_rows(tmp_path):
    """No stub: guided_report judges each attempt from the rows read so far —
    the fake page has no heartbeat pairs, so nothing is admitted, and every
    step says why."""
    w = World(tmp_path / "trace.ndjson")
    gw = FakeGateway(w)
    stand = StandIn(w, gw)
    w.sleep(3.5)
    s = cg.Session(gw, cg.TraceTail(w.trace, from_end=False), stand, device_id="D", build="index-X.js",
                   out=tmp_path / "run", clock=w.clock, sleep=w.sleep, wall=w.wall)
    s.bind()
    s.camera("baseline")
    cam = [x for x in s.steps if x.get("name") == "baseline-camera"]
    assert [x["outcome"] for x in cam] == ["not admitted", "not admitted"]
    assert all(x["marks"] == "confirmed" and x["measurement"] == "not proven" and x["problems"] for x in cam)


# ═══ R566 MT-I88: the admission at EVERY send, with the REAL start helper ═══
def real_client():
    sys.path.insert(0, str(cg.WT / "scripts"))
    from test_support.live_session import SimulatorClient
    return SimulatorClient("dummy", auto_confirm=False)


def test_r566_a_trip_with_the_start_question_sends_no_consent(tmp_path):
    client = real_client()
    sent = []

    def wire(command):
        sent.append(dict(command))
        if len(sent) == 1:
            client.safety_trip = {"id": 1}            # the trip arrives with the ask
            client.replies.put({"cmd": "cycle_start", "ok": False, "ask": {"ask_id": 3, "offers": ["unchecked"]}})
        else:
            client.replies.put({"cmd": command["cmd"], "ok": True})
    client.send = wire
    sess = cg.Session(client, None, None, device_id="D", build="B", out=tmp_path)
    with pytest.raises(cg.NotAdmitted):
        sess.admitted(lambda: client.start_program("cycle_start", consent_kind="unchecked"))
    assert [c["cmd"] for c in sent] == ["cycle_start"] and "consent" not in sent[0], "no consent after the trip"
    # the backstop's abort and disarm still go out; a heartbeat too
    client.send({"cmd": "heartbeat"})
    client.replies.put({"cmd": "abort", "ok": True})
    client.request("abort")
    client.send({"cmd": "arm", "armed": False})
    assert [c["cmd"] for c in sent] == ["cycle_start", "heartbeat", "abort", "arm"]
    with pytest.raises(cg.NotAdmitted):
        client.send({"cmd": "arm", "armed": True})
    with pytest.raises(cg.NotAdmitted):
        client.send({"cmd": "cycle_resume"})


def test_r566_a_lost_link_between_ask_and_consent_sends_no_consent(tmp_path):
    client = real_client()
    sent = []

    def wire(command):
        sent.append(dict(command))
        client.replies.put({"cmd": "cycle_start", "ok": False, "ask": {"ask_id": 3, "offers": ["unchecked"]}})
        client.error = "synthetic connection lost"
    client.send = wire
    sess = cg.Session(client, None, None, device_id="D", build="B", out=tmp_path)
    with pytest.raises((cg.NotAdmitted, RuntimeError)):
        sess.admitted(lambda: client.start_program("cycle_start", consent_kind="unchecked"))
    assert [c["cmd"] for c in sent] == ["cycle_start"]


def test_r566_the_control_without_a_trip_sends_the_consent(tmp_path):
    client = real_client()
    sent = []

    def wire(command):
        sent.append(dict(command))
        client.replies.put({"cmd": "cycle_start", "ok": len(sent) > 1, **({} if len(sent) > 1 else {"ask": {"ask_id": 3, "offers": ["unchecked"]}})})
    client.send = wire
    sess = cg.Session(client, None, None, device_id="D", build="B", out=tmp_path)
    sess.admitted(lambda: client.start_program("cycle_start", consent_kind="unchecked"))
    assert [c.get("consent", {}).get("kind") for c in sent] == [None, "unchecked"]


def test_a_breach_during_the_run_ends_it_by_the_backstop(tmp_path):
    w, gw, stand, s = session(tmp_path)
    plain = stand.prompt

    def prompt(step, text):
        plain(step, text)
        if step.endswith("run-camera"):
            w.at(5, lambda: gw.clients.append({"ip": "10.0.0.9", "armed": True}))
    stand.prompt = prompt
    with pytest.raises(cg.Breach):
        s.run(modes=("baseline",))
    assert any(x.get("name") == "backstop-abort" for x in s.steps)
    assert [c for c, _ in gw.requests][-2:] == ["abort", "arm"] and gw.status["interp_state"] == 1


# ═══ Codex R568 (MT-I89 B rest): a run folder never mixes two runs ═══
def _r568_session(run, reader):
    """Codex's probe setup: a real Session over the R566 run-camera data and a
    REAL GatewayLogTail; it writes its session and artefacts into `run`."""
    import test_guided as fx
    from types import SimpleNamespace
    case = fx.TestR566Run()
    trace = [r for rs in case.trace().values() for r in rs] + [
        {"tag": "boot", "proc": "gateway", "pid": 123, "t0_mono": 0, "t_mono_ms": 0},
        {"tag": "boot.start", "pid": 123, "t_mono_ms": 0}] + fx.wd_trace(-15_000, 30_000)
    rec = {"name": "check-run-camera", "kind": "run_camera", "mode": "check", "page": "P", "run_id": 41, "g0": -1, "g1": 21_000}
    gw = SimpleNamespace(error=None, safety_trip=None, frames_log=case.frames())
    s = cg.Session(gw, SimpleNamespace(records=trace, poll=lambda: []), None, device_id="D", build="B", out=run, gwlog=reader)
    s.page, s.steps = "P", [dict(rec)]
    return s, rec


def _r568_run(root, run, live, state):
    """One run through the real path: reader → spot judgement → write →
    save_trace → report. `state`: empty / wake_at_entry / missing / rotated."""
    import guided_report as gr
    if live.exists():
        live.unlink()
    if state != "missing":
        live.write_text("")
    reader = cg.GatewayLogTail(live)
    if state == "wake_at_entry":
        live.write_text("[HB-WAKE] +50ms drift=70ms\n")
    elif state == "rotated":
        live.rename(root / "old-live.log")
        live.write_text("")
    reader.poll()
    s, rec = _r568_session(run, reader)
    spot = s._evaluate(rec)
    s.write()
    s.save_trace([], [])
    final = gr.report(run)["phases"][0]
    return {k: spot[k] for k in ("status", "problems")}, {k: final[k] for k in ("status", "problems")}


@pytest.mark.parametrize("state,status", [("empty", "valid attempt"), ("wake_at_entry", "not proven"),
                                          ("missing", "not proven"), ("rotated", "not proven")])
def test_r568_fresh_folder_controls(tmp_path, state, status):
    spot, final = _r568_run(tmp_path, cg.claim_out(tmp_path / "out"), tmp_path / "live.log", state)
    assert spot == final and spot["status"] == status, (spot, final)


def test_r568_a_used_run_folder_is_refused_before_the_session(tmp_path, monkeypatch):
    import types
    # the lock and the LAN are never reached by this test, a mutant included
    fake = types.ModuleType("test_support.heavy_lock")

    def reached(*_a, **_k):
        raise AssertionError("main() reached the heavy lock with a used run folder")
    fake.heavy_lock = reached
    monkeypatch.setitem(sys.modules, "test_support.heavy_lock", fake)
    monkeypatch.setattr(cg, "preconditions", reached)
    run = cg.claim_out(tmp_path / "out")
    with pytest.raises(cg.Refused, match="exists"):
        cg.claim_out(run)
    (tmp_path / "empty").mkdir()
    with pytest.raises(cg.Refused):
        cg.claim_out(tmp_path / "empty")          # an empty existing folder too
    # main() refuses it before the lock, the LAN and the session
    with pytest.raises(cg.Refused):
        cg.main(["session", "--candidate", "abc", "--device", "D", "--program", "p", "--out", str(run)])


@pytest.mark.parametrize("state", ["missing", "rotated"])
def test_r568_a_forced_reuse_after_a_good_run_stays_unknown(tmp_path, state):
    """Codex's two counter-cases, the folder reused by force (the driver
    refuses it): the old log copy never makes the current source known."""
    run, live = cg.claim_out(tmp_path / "out"), tmp_path / "live.log"
    spot0, final0 = _r568_run(tmp_path, run, live, "empty")
    assert final0["status"] == "valid attempt"
    spot, final = _r568_run(tmp_path, run, live, state)
    assert spot == final and final["status"] == "not proven" and any("unknown" in p for p in final["problems"])
    assert not (run / "logs" / "gateway.log").exists(), "the earlier run's log copy is gone"


def test_r568_a_forced_reuse_after_a_failed_run_is_the_new_source(tmp_path):
    run, live = cg.claim_out(tmp_path / "out"), tmp_path / "live.log"
    _, final0 = _r568_run(tmp_path, run, live, "missing")
    assert final0["status"] == "not proven"
    spot, final = _r568_run(tmp_path, run, live, "empty")
    assert spot == final and final["status"] == "valid attempt"
    assert not (run / "logs" / "gateway.log.unread").exists(), "the earlier run's marker is gone"


def test_r568_a_hand_written_folder_the_marker_wins(tmp_path):
    import guided_report as gr
    run, live = cg.claim_out(tmp_path / "out"), tmp_path / "live.log"
    _r568_run(tmp_path, run, live, "empty")
    (run / "logs" / "gateway.log.unread").write_text("no gateway log at the start\n")   # beside a log file
    final = gr.report(run)["phases"][0]
    assert final["status"] == "not proven" and any("unknown" in p for p in final["problems"])


def test_r568_the_reviewers_finding_on_the_old_code():
    probe = json.loads((HERE / "fixtures" / "maschinentag.r568.codex-probe.json").read_text())["results"]
    for key in ("reused_missing", "reused_rotated"):
        assert probe[key]["onsite"]["status"] == "not proven" and probe[key]["final"]["status"] == "valid attempt"


# ═══ plan v6 §2: the LAN target rule, the build stamp, the production take, the machine prep ═══
import os
import re
import shutil

LAN_DIR = Path.home() / "linuxcnc/configs/lcnc_suite_sim_look"
LAN_TREE = Path("/home/cnc/lcnc-suite-gates")
TEST_INI = "lcnc_suite_sim_3axis_xyz_test.ini"
SIBLING = "lcnc_suite_sim_3axis_xyz.ini"
needs_lan = pytest.mark.skipif(not (LAN_DIR / TEST_INI).is_file() or not (LAN_TREE / "examples/sim_config").is_dir(),
                               reason="the LAN look config / tree is not on this host")


def lan_copy(tmp_path) -> Path:
    """The LAN config copied (links kept — config/bin points into the LAN
    tree), its token lines replaced by a dummy: no real token is kept."""
    d = tmp_path / "lcnc_suite_sim_look"
    shutil.copytree(LAN_DIR, d, symlinks=True)
    # hallib is a LINK into the LAN tree: materialised, so an edited HAL file
    # of a refusal case never writes through into the tree (a first version
    # of this test did — reverted at once)
    hal = d / "hallib"
    if hal.is_symlink():
        target = hal.resolve()
        hal.unlink()
        shutil.copytree(target, hal, symlinks=False)
    for ini in d.glob("*.ini"):
        assert not ini.is_symlink()
        ini.write_text(re.sub(r"(?m)^(\s*WEBUI_TOKEN\s*=).*$", r"\1 dummy-token-for-tests", ini.read_text()))
    return d


def run_path(d: Path) -> str:
    return f"{d / 'bin'}:/usr/bin:/bin"


def edit(p: Path, fn) -> None:
    """Only a file of the test's own copy, never through a link."""
    real = os.path.realpath(p)
    assert real.startswith("/tmp/") and not any(Path(*p.parts[:i]).is_symlink() for i in range(2, len(p.parts) + 1)), \
        f"refusing to edit {p} → {real}: outside the test's copy"
    p.write_text(fn(p.read_text()))


@needs_lan
def test_v6_the_lan_variant_passes_with_its_closed_list(tmp_path):
    d = lan_copy(tmp_path)
    ini = str(d / TEST_INI)
    r = cg.validate_lan_target(ini, ini, LAN_TREE, run_path(d))
    assert r["lan_lines"] == sorted(cg.lan_lines(LAN_TREE)), r
    # the sibling itself (a shipped name) passes with no LAN line
    sib = str(d / SIBLING)
    assert cg.validate_lan_target(sib, sib, LAN_TREE, run_path(d))["lan_lines"] == []


@needs_lan
@pytest.mark.parametrize("line", ["WEBUI_JOINT_JOG_BEFORE_HOMING", "WEBUI_SPINDLE_BEFORE_HOMING", "TOPLEVEL"])
def test_v6_each_closed_line_kind_is_optional(tmp_path, line):
    d = lan_copy(tmp_path)
    edit(d / TEST_INI, lambda t: re.sub(rf"(?m)^{line}\s*=.*\n", "", t))
    ini = str(d / TEST_INI)
    assert line not in " ".join(cg.validate_lan_target(ini, ini, LAN_TREE, run_path(d))["lan_lines"])


@needs_lan
@pytest.mark.parametrize("case", ["altered jog line", "toplevel elsewhere", "repeated line", "non-LAN drift", "shipped line removed", "HAL line",
                                  "HAL file changed", "token-like drift", "another directory", "shell PATH",
                                  "not a variant name", "sibling missing"])
def test_v6_what_the_lan_rule_refuses(tmp_path, case):
    d = lan_copy(tmp_path)
    ini = d / TEST_INI
    running, path = str(ini), run_path(d)
    if case == "altered jog line":
        edit(ini, lambda t: t.replace("WEBUI_JOINT_JOG_BEFORE_HOMING = 1", "WEBUI_JOINT_JOG_BEFORE_HOMING = 0"))
    elif case == "toplevel elsewhere":
        edit(ini, lambda t: t.replace(f"TOPLEVEL = {LAN_TREE}/", "TOPLEVEL = /home/cnc/lcnc-suite/"))
    elif case == "repeated line":
        edit(ini, lambda t: t.replace("WEBUI_SPINDLE_BEFORE_HOMING = 1\n", "WEBUI_SPINDLE_BEFORE_HOMING = 1\nWEBUI_SPINDLE_BEFORE_HOMING = 1\n"))
    elif case == "non-LAN drift":
        edit(ini, lambda t: re.sub(r"(?m)^(MAX_LINEAR_VELOCITY\s*=\s*).*$", r"\g<1>999", t, count=1))
    elif case == "shipped line removed":
        edit(ini, lambda t: re.sub(r"(?m)^MAX_LINEAR_VELOCITY\s*=.*\n", "", t, count=1))
    elif case == "HAL line":
        edit(ini, lambda t: t.replace("HALFILE = hallib/lcnc_webui.hal", "HALFILE = hallib/lcnc_webui.hal\nHALFILE = hallib/extra.hal"))
    elif case == "HAL file changed":
        # only the sibling's check_copy reads the HAL files' contents
        edit(d / "hallib/sim_cannon.hal", lambda t: t + "\nsetp extra-for-tests.pin 1\n")
    elif case == "token-like drift":
        edit(ini, lambda t: t.replace("[DISPLAY]\n", "[DISPLAY]\nSECRET_TOKEN = s3cr3t-value\n", 1))
    elif case == "another directory":
        other = tmp_path / "other"
        other.mkdir()
        shutil.copy(ini, other / TEST_INI)
        running = str(other / TEST_INI)
    elif case == "shell PATH":
        if not (Path.home() / ".local/bin/compensation.py").exists():
            pytest.skip("no compensation.py on the shell's PATH here")
        path = f"{Path.home() / '.local/bin'}:/usr/bin:/bin"
    elif case == "not a variant name":
        ini.rename(d / "lcnc_suite_sim_3axis_xyz_look.ini")
        ini = d / "lcnc_suite_sim_3axis_xyz_look.ini"
        running = str(ini)
    elif case == "sibling missing":
        (d / SIBLING).unlink()
    with pytest.raises(cg.Refused) as e:
        cg.validate_lan_target(str(ini), running, LAN_TREE, path)
    assert "s3cr3t-value" not in str(e.value) and "dummy-token" not in str(e.value), e.value


def test_v6_the_instance_path_comes_from_its_environ(tmp_path):
    (tmp_path / "42").mkdir()
    (tmp_path / "42" / "environ").write_bytes(b"HOME=/x\0PATH=/cfg/bin:/usr/bin\0LANG=C\0")
    assert cg.instance_path(42, proc=tmp_path) == "/cfg/bin:/usr/bin"
    (tmp_path / "43").mkdir()
    (tmp_path / "43" / "environ").write_bytes(b"HOME=/x\0")
    with pytest.raises(cg.Refused, match="no PATH"):
        cg.instance_path(43, proc=tmp_path)
    with pytest.raises(cg.Refused, match="not read"):
        cg.instance_path(44, proc=tmp_path)


class FakeRun:
    """git and npm for build_candidate: HEAD, the tracked changes, the build."""
    def __init__(self, tree: Path, head="c0ffee12" + "0" * 32, dirty="", rc=0, writes=True, head_after=None, dirty_after=None):
        self.tree, self.head, self.dirty, self.rc, self.writes = tree, head, dirty, rc, writes
        self.head_after, self.dirty_after = head_after, dirty_after
        self.cmds: list[list[str]] = []
        self.built = False

    def __call__(self, cmd, **kw):
        from types import SimpleNamespace
        self.cmds.append(cmd)
        if cmd[0] == "npm":
            self.built = True
            if self.writes:
                html = self.tree / "lcnc-webui/dist/index.html"
                html.write_text('<script type="module" crossorigin src="/assets/index-NEW1.js"></script>')
            return SimpleNamespace(returncode=self.rc, stdout="", stderr="build error line" if self.rc else "")
        if cmd[3] == "rev-parse":
            return SimpleNamespace(returncode=0, stdout=(self.head_after if self.built and self.head_after else self.head), stderr="")
        if cmd[3] == "status":
            return SimpleNamespace(returncode=0, stdout=(self.dirty_after if self.built and self.dirty_after is not None else self.dirty), stderr="")
        raise AssertionError(cmd)


def stale_tree(tmp_path) -> Path:
    tree = tmp_path / "tree"
    (tree / "lcnc-webui/dist").mkdir(parents=True)
    html = tree / "lcnc-webui/dist/index.html"
    html.write_text('<script type="module" crossorigin src="/assets/index-OLD0.js"></script>')
    os.utime(html, (1_000_000_000, 1_000_000_000))       # an old build
    return tree


def test_v6_the_build_stamp(tmp_path):
    tree = stale_tree(tmp_path)
    run = FakeRun(tree)
    st = cg.build_candidate(tree, "c0ffee12", run=run)
    assert st["bundle"] == "index-NEW1.js" and st["head"].startswith("c0ffee12")
    assert [c[0] for c in run.cmds].count("npm") == 1


@pytest.mark.parametrize("case,match", [("other head", "not the candidate"), ("dirty", "tracked changes"),
                                        ("build fails", "build failed"), ("stale", "did not rewrite"),
                                        ("head moved", "not the candidate|moved"), ("dirty after", "tracked changes")])
def test_v6_what_the_build_refuses(tmp_path, case, match):
    tree = stale_tree(tmp_path)
    run = {"other head": lambda: FakeRun(tree, head="deadbeef" + "0" * 32),
           "dirty": lambda: FakeRun(tree, dirty=" M lcnc-webui/src/App.vue"),
           "build fails": lambda: FakeRun(tree, rc=2),
           "stale": lambda: FakeRun(tree, writes=False),
           "head moved": lambda: FakeRun(tree, head_after="c0ffee12" + "1" * 32),
           "dirty after": lambda: FakeRun(tree, dirty_after=" M package-lock.json")}[case]()
    with pytest.raises(cg.Refused, match=match):
        cg.build_candidate(tree, "c0ffee12", run=run)
    if case in ("other head", "dirty"):
        assert not run.built, "nothing built for a tree that is not the candidate"


GW_SPEC = {"ExecStart": ["/usr/bin/env", "-u", "DISPLAY", "LCNC_WEBUI_BROWSER=0", "linuxcnc", TEST_INI],
           "WorkingDirectory": "/home/cnc/linuxcnc/configs/lcnc_suite_sim_look", "Environment": ["HOME=/home/cnc", "PATH=/usr/bin"]}


class TakeHost:
    """The host the take sees; every call logged in order."""
    def __init__(self, out: Path, serving="production:index-NEW1.js", still_active=(), invocation="inv-1", ready=True):
        self.out, self.serving, self.still, self.invocation, self.ready = out, serving, set(still_active), invocation, ready
        self.log: list = []
        self.active = {"lcnc-sim-gates", "bg-keepalive"}
        self.started: dict = {}

    def gateway_ini(self):
        return f"{GW_SPEC['WorkingDirectory']}/{TEST_INI}"

    def is_active(self, u):
        return u in self.active or u in self.still

    def start(self, name, spec):
        st = json.loads((self.out / "state.json").read_text())
        self.log.append(("start", name, st))
        self.started[name] = spec
        self.active.add(name)

    def unit_status(self, name):
        self.log.append(("unit_status", name))
        return {"invocation": self.invocation}

    def wait_ready(self, s):
        self.log.append(("ready",))
        return self.ready

    def lan_instance(self):
        return ("linuxcncsvr", 777, 1)

    def unit_owns(self, unit, pid):
        return unit in self.started and pid == 777

    def serving_mode(self):
        self.log.append(("serving",))
        return self.serving


class TakeRL:
    def __init__(self, host, trip=None, head="c0ffee12" + "0" * 32, units=None):
        self.host, self.trip, self.head = host, trip, head
        self.units = {"lcnc-sim-gates": dict(GW_SPEC), "bg-keepalive": {"ExecStart": ["k"], "WorkingDirectory": "/", "Environment": []}} \
            if units is None else units
        self.restored = None

    def record(self, host):
        self.host.log.append(("record",))
        if self.trip:
            raise RuntimeError(f"the LAN instance has an unacknowledged trip ({self.trip})")
        return {"units": self.units, "ini": host.gateway_ini(), "head": self.head, "tree": "/home/cnc/lcnc-suite-gates",
                "instance": ["linuxcncsvr", 123, 9]}

    def stop_lan(self, host, pre):
        self.host.log.append(("stop_lan",))
        assert json.loads((self.host.out / "pre.json").read_text())["head"] == pre["head"], "pre.json on disk before the stop"
        assert ("owe",) in self.host.log, "the return is owed before the stop"
        host.active -= set(pre["units"])
        pre["hashes"] = {"config": "h"}

    def restore(self, host, pre, state, first=None, save=None):
        self.host.log.append(("restore", dict(state)))
        self.restored = state
        return {"outcome": "complete"}


class TakeHeavy:
    def __init__(self, host):
        self.host = host

    def owe(self, run):
        self.host.log.append(("owe",))


def make_take(tmp_path, **kw):
    out = tmp_path / "20261202T090000-guided"
    out.mkdir()
    host = TakeHost(out, **{k: v for k, v in kw.items() if k in ("serving", "still_active", "invocation", "ready")})
    rl = TakeRL(host, **{k: v for k, v in kw.items() if k in ("trip", "head", "units")})
    built = []
    take = cg.Take(host, out, "c0ffee12", rl=rl, heavy=TakeHeavy(host),
                   build=lambda tree, cand: built.append(tree) or {"head": "c0ffee12" + "0" * 32, "bundle": "index-NEW1.js"},
                   path_of=lambda pid: "/cfg/bin:/usr/bin",
                   validate=lambda ini, running, tree, path: host.log.append(("validate", path)) or {"ini": ini})
    return take, host, rl, built


def test_v6_the_take_in_its_order_with_the_own_unit(tmp_path):
    take, host, rl, built = make_take(tmp_path)
    res = cg.with_take(take, lambda begun: "session")
    kinds = [x[0] for x in host.log]
    assert kinds[:4] == ["record", "validate", "owe", "stop_lan"], kinds
    assert kinds.index("start") < kinds.index("unit_status") < kinds.index("ready") < kinds.index("serving") < kinds.index("restore")
    name, = host.started
    assert name == take.unit == "lcnc-sim-guided-20261202T090000-guided", "the run's OWN unit, never a recorded name"
    spec = host.started[name]
    assert spec["ExecStart"] == GW_SPEC["ExecStart"] and spec["WorkingDirectory"] == GW_SPEC["WorkingDirectory"]
    assert spec["Environment"] == GW_SPEC["Environment"] + ["LCNC_WEBUI_DEV=0"]
    # the intent on disk BEFORE the start; the ownership after
    st_at_start = next(x[2] for x in host.log if x[0] == "start")
    assert st_at_start == {"test_unit_intent": name, "test_unit_wd": GW_SPEC["WorkingDirectory"], "test_ini": TEST_INI}
    assert rl.restored["test_unit"] == name and rl.restored["test_unit_invocation"] == "inv-1"
    assert res["body"] == "session" and res["restore"] == {"outcome": "complete"}
    assert json.loads((take.out / "build_stamp.json").read_text())["bundle"] == "index-NEW1.js"
    assert json.loads((take.out / "take.json").read_text())["restore"]["outcome"] == "complete"
    assert "lcnc-sim-gates" not in host.active and "bg-keepalive" not in host.active, "both recorded units stay stopped"


def test_v6_a_recorded_dev_override_is_replaced(tmp_path):
    units = {"lcnc-sim-gates": {**GW_SPEC, "Environment": ["HOME=/home/cnc", "LCNC_WEBUI_DEV=1"]}}
    take, host, rl, _ = make_take(tmp_path, units=units)
    cg.with_take(take, lambda b: None)
    assert host.started[take.unit]["Environment"] == ["HOME=/home/cnc", "LCNC_WEBUI_DEV=0"]


@pytest.mark.parametrize("case,match", [("serving dev", "serves 'dev'"), ("serving unread", "serves None"),
                                        ("no serving_mode", "serves None"), ("still active", "still active"),
                                        ("no invocation", "InvocationID"), ("not ready", "/ready")])
def test_v6_a_take_that_fails_after_the_stop_still_returns(tmp_path, case, match):
    kw = {"serving dev": {"serving": "dev"}, "serving unread": {"serving": None}, "no serving_mode": {},
          "still active": {"still_active": ("bg-keepalive",)}, "no invocation": {"invocation": None},
          "not ready": {"ready": False}}[case]
    take, host, rl, _ = make_take(tmp_path, **kw)
    if case == "no serving_mode":
        host.serving_mode = None
    body = []
    with pytest.raises(cg.Refused, match=match):
        cg.with_take(take, lambda b: body.append(b))
    assert not body, "no session on a failed take"
    assert rl.restored is not None, "the return runs on every failure after the stop"


@pytest.mark.parametrize("case,match", [("trip", "take-over is refused"), ("other head", "not the candidate"),
                                        ("no gateway unit", "not active")])
def test_v6_a_take_refused_before_the_stop_touches_nothing(tmp_path, case, match):
    kw = {"trip": {"trip": "hb-1"}, "other head": {"head": "deadbeef" + "0" * 32},
          "no gateway unit": {"units": {"bg-keepalive": {"ExecStart": ["k"], "WorkingDirectory": "/", "Environment": []}}}}[case]
    take, host, rl, built = make_take(tmp_path, **kw)
    with pytest.raises(cg.Refused, match=match):
        cg.with_take(take, lambda b: None)
    kinds = [x[0] for x in host.log]
    assert "owe" not in kinds and "stop_lan" not in kinds and not built and rl.restored is None, kinds


def test_v6_a_session_error_mid_take_still_returns(tmp_path):
    take, host, rl, _ = make_take(tmp_path)

    def body(begun):
        raise RuntimeError("a driver error in the session")
    with pytest.raises(RuntimeError):
        cg.with_take(take, body)
    assert [x[0] for x in host.log][-1] == "restore"


class PrepGateway(FakeGateway):
    """A fresh instance: E-Stop, off, unhomed; each command takes effect."""
    def __init__(self, world, joints=3, dead=()):
        super().__init__(world)
        self.dead = set(dead)
        self.status.update(is_estop=True, is_enabled=False, homed_joints=[False] * joints, inpos=True, task_mode=1)

    def request(self, cmd, **kw):
        out = super().request(cmd, **kw)
        if cmd in self.dead:
            return out
        if cmd == "estop_reset":
            self.status["is_estop"] = False
        elif cmd == "machine_on":
            self.status["is_enabled"] = True
        elif cmd == "home":
            h = list(self.status["homed_joints"]); h[kw["axis"]] = True; self.status["homed_joints"] = h
        return out


def prep_session(tmp_path, **gwkw):
    w = World(tmp_path / "trace.ndjson")
    gw = PrepGateway(w, **gwkw)
    s = cg.Session(gw, cg.TraceTail(w.trace, from_end=False), StandIn(w, gw), device_id="D", build="index-X.js",
                   out=tmp_path / "run", clock=w.clock, sleep=w.sleep, wall=w.wall, evaluate=lambda rec: dict(VALID))
    return w, gw, s


def test_v6_the_machine_prep(tmp_path):
    w, gw, s = prep_session(tmp_path)
    rec = s.prepare_machine()
    assert [(c, kw.get("axis", kw.get("armed"))) for c, kw in gw.requests] == \
        [("arm", True), ("estop_reset", None), ("machine_on", None), ("home", 0), ("home", 1), ("home", 2), ("arm", False)]
    assert rec["after"]["homed_joints"] == [True] * 3 and rec["before"]["is_estop"] is True
    assert any(x.get("kind") == "prep" for x in s.steps)


def test_v6_a_trip_at_the_prep_is_refused_never_acknowledged(tmp_path):
    w, gw, s = prep_session(tmp_path)
    gw.safety_trip = {"id": "e-1"}
    with pytest.raises(cg.Refused, match="trip"):
        s.prepare_machine()
    assert gw.requests == [], "nothing sent: no acknowledgement, no reset, no arm"


@pytest.mark.parametrize("dead,match", [("estop_reset", "E-Stop reset"), ("machine_on", "machine on"), ("home", "joint 0 homed")])
def test_v6_a_prep_step_not_confirmed_is_refused_and_disarmed(tmp_path, dead, match):
    w, gw, s = prep_session(tmp_path, dead=(dead,))
    with pytest.raises(cg.Refused, match=match):
        s.prepare_machine()
    assert gw.requests[-1] == ("arm", {"armed": False}) and not gw.armed


def test_v6_no_joint_count_no_prep(tmp_path):
    w, gw, s = prep_session(tmp_path, joints=0)
    with pytest.raises(cg.Refused, match="joint count"):
        s.prepare_machine()


def test_v6_the_session_needs_a_declared_cap_and_a_unit_before_the_lock(tmp_path, monkeypatch):
    import types
    fake = types.ModuleType("test_support.heavy_lock")

    def reached(*_a, **_k):
        raise AssertionError("main() reached the heavy lock")
    fake.heavy_lock = reached
    monkeypatch.setitem(sys.modules, "test_support.heavy_lock", fake)
    base = ["session", "--candidate", "abc", "--device", "D", "--program", "p"]
    with pytest.raises(cg.Refused, match="declared-max-samples"):
        cg.main(base + ["--out", str(tmp_path / "a")], env={"INVOCATION_ID": "x"})
    with pytest.raises(cg.Refused, match="systemd unit"):
        cg.main(base + ["--out", str(tmp_path / "b"), "--declared-max-samples", "2000000000"], env={})


class CapStandIn(StandIn):
    """Also acts on the cap, the control and the withdrawal."""
    def prompt(self, step, text):
        w = self.w
        if step == "product-cap-control":
            self.prompts.append(step)
            w.at(2, lambda: w.row("collision.sweep_start", {"id": 5, "max_samples": None}))
            w.at(30, lambda: w.row("collision.sweep_done", {"id": 5, "samples": 32_000_002, "truncated": "samples"}))
            return
        if step == "withdraw":
            self.prompts.append(step)
            w.at(2, lambda: setattr(w, "page", "P3"))
            return
        if step == "cap":
            self.prompts.append(step)
            self.cap_text = text
            return
        return super().prompt(step, text)


def cap_session(tmp_path, **kw):
    w = World(tmp_path / "trace.ndjson")
    gw = FakeGateway(w)
    stand = CapStandIn(w, gw, **{k: v for k, v in kw.items() if k in ("reload_at",)})
    w.sleep(3.5)
    s = cg.Session(gw, cg.TraceTail(w.trace, from_end=False), stand, device_id="D", build="index-X.js",
                   out=tmp_path / "run", clock=w.clock, sleep=w.sleep, wall=w.wall, evaluate=lambda rec: dict(VALID),
                   declared_max_samples=2_000_000_000, control=kw.get("control", False))
    return w, gw, stand, s


def test_v6_the_declared_cap_is_asked_for_recorded_and_withdrawn(tmp_path):
    w, gw, stand, s = cap_session(tmp_path)
    s.run()
    assert stand.prompts[stand.prompts.index("cap") + 1] == "baseline-sim", "asked for before the baseline"
    assert "2000000000" in stand.cap_text and "__viewerDiag.setCollisionMaxSamples" in stand.cap_text
    assert stand.prompts[-1] == "withdraw"
    saved = json.loads((tmp_path / "run" / "session.json").read_text())
    assert saved["declared_max_samples"] == 2_000_000_000
    wd = next(x for x in saved["steps"] if x.get("kind") == "withdraw")
    assert wd["outcome"] == "reloaded" and wd["new_page"] == "P3"
    assert not any(x.get("kind") == "control" for x in saved["steps"]), "no control unless asked"


def test_v6_a_reload_mid_step_asks_for_the_cap_again(tmp_path):
    w, gw, stand, s = cap_session(tmp_path, reload_at="baseline-camera")
    s.run()
    assert stand.prompts.count("cap") == 2, stand.prompts


def test_v6_the_product_cap_control_records_its_request(tmp_path):
    w, gw, stand, s = cap_session(tmp_path, control=True)
    s.run()
    c = next(x for x in s.steps if x.get("kind") == "control")
    assert c["request"] == 5 and c["outcome"] == "ended" and c["end"] == "browser.collision.sweep_done"
    assert stand.prompts.index("product-cap-control") < stand.prompts.index("cap"), "the control BEFORE the cap"


# ═══ the session's program: the run's OWN frozen space (Codex R573 MT-I90 A/B) ═══
def test_the_space_is_exclusive_write_once_frozen_and_left_in_place(tmp_path):
    prog = tmp_path / "nc"
    prog.mkdir()
    sp = cg.FixtureSpace(prog, "run1", "G0 X1\nM2\n")
    a = sp.publish()
    b = sp.publish()
    root = sp.root
    assert root.name == ".checks-guided-run1" and stat.S_IMODE(root.stat().st_mode) == 0o500, "frozen"
    assert Path(a["path"]).read_text() == "G0 X1\nM2\n" and Path(b["path"]).read_text() == "(checks-guided renewal 1)\nG0 X1\nM2\n"
    assert a["path"] != b["path"] and all(stat.S_IMODE(Path(x["path"]).stat().st_mode) == 0o444 for x in (a, b)), "write-once"
    for act in (lambda: Path(a["path"]).rename(root / "x.ngc"), lambda: Path(a["path"]).unlink(),
                lambda: (root / "new.ngc").write_text("x"), lambda: (root / "l.ngc").symlink_to("/etc/hostname")):
        with pytest.raises(PermissionError):
            act()                                 # nothing in a frozen space can change without a deliberate chmod
    assert sp.close().startswith("left in place") and root.exists() and Path(a["path"]).exists(), "never deleted"
    with pytest.raises(cg.Refused, match="never reused"):
        cg.FixtureSpace(prog, "run1", "G0\n")


def test_the_phases_wait_for_the_published_fixture(tmp_path):
    from types import SimpleNamespace
    rec = {"path": str(tmp_path / "fixture-000.ngc"), "digest": "d1"}
    sent = []
    gw = SimpleNamespace(preview_origin={"file": "/other.ngc", "source": "d0"})
    sess = SimpleNamespace(gw=gw, armed_for=lambda fn: fn(), send=lambda cmd, **kw: sent.append((cmd, kw)))
    t = [0.0]
    # the previous publication first (another write-once name), then this one
    flips = {3: {"file": str(tmp_path / "fixture-prev.ngc"), "source": "d0"}, 6: {"file": rec["path"], "source": "d1"}}

    def sleep(dt):
        t[0] += 1
        if int(t[0]) in flips:
            gw.preview_origin = flips[int(t[0])]
    cg.load_fixture(sess, rec, timeout=100, clock=lambda: t[0], sleep=sleep)
    assert sent == [("load_file", {"path": rec["path"]})] and t[0] == 6, "not before its file AND its text"
    gw.preview_origin = {"file": "/other.ngc", "source": "d1"}
    t[0] = 0
    with pytest.raises(cg.Refused, match="not the fixture"):
        cg.load_fixture(sess, rec, timeout=3, clock=lambda: t[0], sleep=lambda dt: t.__setitem__(0, t[0] + 1))


# ═══ a fresh check before each check-mode phase (dry run #3, 2026-12-02: the
# idle check of one publication ended before the later phases) ═══
def _renew_world(tmp_path, computes=True, publishes=True, late_rel=None, adopts=True):
    w, gw, stand, s = session(tmp_path)
    s.page = "P"
    prog = tmp_path / "nc"
    prog.mkdir()
    s.fixture_space = cg.FixtureSpace(prog, "run", "G0 X1\nM2\n")
    s.fixture_space.publish()                      # the session's first publication (run_session)
    gw.preview_origin = None
    # the OLD check's last computing word, before the renewal: never taken for the new one
    w.row("collision.progress", {"id": 5, "req_kind": "idle", "w": [{"shard": 0, "state": "computing"}]})
    w.sleep(1)
    real = gw.request

    def request(cmd, **kw):
        out = real(cmd, **kw)
        if cmd == "load_file" and publishes:
            text = Path(kw["path"]).read_text()
            w.at(3, lambda: setattr(gw, "preview_origin", {"file": kw["path"], "source": cg._sha(text)}))
            # the page adopts the publication (its page clock = the world's wall)
            if adopts:
                w.at(3.5, lambda: w.row("preview.parse_seen", {"state": "on", "reason": "file", "t_wall_ms": w.wall() * 1000}))
            # the OLD check's sweep_start, made BEFORE the adoption but reaching
            # the trace only now (a telemetry flush — dry run #9): never the new one
            w.at(3.8, lambda: w.row("collision.sweep_start", {"id": 5, "run_gen": None, "t_wall_ms": (w.wall() - 2) * 1000}))
            if computes:
                w.at(4, lambda: w.row("collision.sweep_start", {"id": 77, "run_gen": None, "t_wall_ms": w.wall() * 1000}))
                # the old request keeps emitting a while after the publication (its words, then its cancel)
                for dt in (2, 4, 6):
                    w.at(dt, lambda: w.row("collision.progress", {"id": 5, "req_kind": "idle", "w": [{"shard": 0, "state": "computing"}]}))
                w.at(7, lambda: w.row("collision.progress", {"id": 5, "req_kind": "idle", "w": [{"shard": 0, "state": "cancelled"}]}))
                w.at(5, lambda: w.row("collision.progress", {"id": 77, "req_kind": "idle", "w": [{"shard": 0, "instance": "I0", "state": "computing"}],
                                                             "expect": {"k": 2, "shards": [{"shard": 0, "instance": "I0", "state": "computing"}, {"shard": 1, "instance": None, "state": "missing"}]}}))
                # the instance's relation riding the request's own rows: wide first
                # (its pings answered late), narrow later; a NARROW clock row
                # alone (dry run #6) never lets the phase begin
                # shard 0 narrow early, shard 1 not yet speaking: never enough (dry run #7)
                w.at(10, lambda: w.row("collision.progress", {"id": 77, "req_kind": "idle", "w": [{"shard": 0, "instance": "I0", "state": "computing"}],
                                                             "expect": {"k": 2, "shards": [{"shard": 0, "instance": "I0", "state": "computing"}, {"shard": 1, "instance": None, "state": "missing"}]}, "rel": {"I0": {"l": -4.4, "u": 4.3, "n": 7}}}))
                w.at(13, lambda: w.row("collision.progress", {"id": 77, "req_kind": "idle", "w": [{"shard": 1, "instance": "I1", "state": "computing"}],
                                                             "expect": {"k": 2, "shards": [{"shard": 0, "instance": "I0", "state": "computing"}, {"shard": 1, "instance": "I1", "state": "computing"}]}, "rel": {"I0": {"l": -4.4, "u": 4.3, "n": 7}, "I1": {"l": -4.4, "u": 1360.6, "n": 5}}}))
                w.at(11, lambda: w.row("collision.clock", {"instance": "I0", "rel": {"l": -4.4, "u": 4.3, "n": 6}}))
                w.at(16, lambda: w.row("collision.progress", {"id": 77, "req_kind": "idle", "w": [{"shard": 1, "instance": "I1", "state": "computing"}],
                                                              "expect": {"k": 2, "shards": [{"shard": 0, "instance": "I0", "state": "computing"}, {"shard": 1, "instance": "I1", "state": "computing"}]},
                                                              "rel": {"I0": {"l": -4.4, "u": 4.3, "n": 14}, "I1": late_rel or {"l": -4.4, "u": 4.3, "n": 14}}}))
        return out
    gw.request = request
    return w, gw, s, prog


def test_a_check_phase_gets_a_fresh_check_by_publishing_the_drivers_own_file_again(tmp_path):
    w, gw, s, prog = _renew_world(tmp_path)
    rec = s.ensure_check("idle")
    assert rec["outcome"] == "computing" and rec["request"] == 77 and rec["renewal"] == 1 and rec["older_quiet"], rec
    assert rec["relations_narrow"] and w.clock() >= 16 + cg.NARROW_LEAD_S, \
        "the phase begins only once EVERY expected instance's relation is narrow — and has been for the lead"
    assert w.clock() >= 7 + cg.OLD_QUIET_S, "the phase begins only after the older request fell silent"
    root = s.fixture_space.root
    assert (root / "fixture-001.ngc").read_text() == "(checks-guided renewal 1)\nG0 X1\nM2\n", "the toolpath unchanged, one comment line"
    assert [c for c, _ in gw.requests if c not in ("arm",)] == ["load_file"], "nothing but the load — no offset, no setting"
    rec = s.ensure_check("camera")
    assert (root / "fixture-002.ngc").read_text() == "(checks-guided renewal 2)\nG0 X1\nM2\n", "a NEW file per renewal"
    assert (root / "fixture-001.ngc").read_text() == "(checks-guided renewal 1)\nG0 X1\nM2\n", "never rewritten"
    assert sorted(os.listdir(root)) == ["fixture-000.ngc", "fixture-001.ngc", "fixture-002.ngc"]


def test_no_computing_check_after_the_renewal_is_named(tmp_path):
    w, gw, s, prog = _renew_world(tmp_path, computes=False)
    s.t["renew"] = 20
    rec = s.ensure_check("dialog")
    assert rec["outcome"] == "no computing check" and rec["request"] is None, rec


def test_no_renewal_without_a_fixture_of_this_run(tmp_path):
    w, gw, stand, s = session(tmp_path)
    rec = s.ensure_check("idle")
    assert rec["outcome"] == "not renewed" and not [c for c, _ in gw.requests if c == "load_file"], rec


def test_the_renewal_runs_before_each_attempt_of_a_check_phase_never_in_the_baseline_or_the_run(tmp_path):
    w, gw, stand, s = session(tmp_path)
    seen = []
    s.ensure_check = lambda tag: seen.append(tag) or {}
    s.judge = lambda rec: False                       # every attempt repeated: both attempts seen
    for mode in ("baseline", "check"):
        s.step("idle", "idle", mode, lambda rec: True)
        s.step("camera", "camera", mode, lambda rec: True)
        s.step("dialog", "dialog", mode, lambda rec: True)
        s.step("run-camera", "run_camera", mode, lambda rec: True)
    assert seen == ["idle-1", "idle-2", "camera-1", "camera-2", "dialog-1", "dialog-2"], seen


def test_a_relation_that_never_narrows_is_named(tmp_path):
    w, gw, s, prog = _renew_world(tmp_path)
    s.t["renew_clock"] = 3
    rec = s.ensure_check("idle")
    assert rec["outcome"] == "worker clock relation not narrow" and rec["relations_narrow"] is False, rec
    # wide by its LOWER bound (the width is u − l, whatever the signs)
    (tmp_path / "b").mkdir()
    w, gw, s, prog = _renew_world(tmp_path / "b", late_rel={"l": -1000.0, "u": 4.0, "n": 9})
    s.t["renew_clock"] = 20
    rec = s.ensure_check("idle")
    assert rec["outcome"] == "worker clock relation not narrow", rec

def test_an_older_request_that_never_falls_silent_is_named(tmp_path):
    w, gw, s, prog = _renew_world(tmp_path)
    s.t["renew_quiet"] = 10
    for k in range(40):
        w.at(1 + k, lambda: w.row("collision.progress", {"id": 5, "req_kind": "idle", "w": [{"shard": 0, "state": "computing"}]}))
    rec = s.ensure_check("idle")
    assert rec["outcome"] == "older request still emitting" and rec["request"] == 77, rec


def test_a_publication_the_page_never_adopts_is_named(tmp_path):
    w, gw, s, prog = _renew_world(tmp_path, adopts=False)
    s.t["renew"] = 20
    rec = s.ensure_check("idle")
    assert rec["outcome"] == "the page did not see the publication" and rec["request"] is None, rec



# ═══ Codex R572/R573 MT-I90: the ownership contract up to the loader's open ═══
def _thawed(root):
    os.chmod(root, 0o700)


def _two_renewals(tmp_path, between, loads=0, during_load=None):
    """One clean renewal, then `between(root)` (another writer, deliberately
    thawing the space), then a second renewal; `during_load(root, path)` runs
    at the load request (after the last verification): returns (world,
    gateway, session, root, rec2)."""
    w, gw, s, prog = _renew_world(tmp_path)
    rec1 = s.ensure_check("idle")
    assert rec1["outcome"] == "computing", rec1
    root = s.fixture_space.root
    between(root)
    if during_load is not None:
        real = gw.request

        def request(cmd, **kw):
            if cmd == "load_file":
                during_load(root, Path(kw["path"]))
            return real(cmd, **kw)
        gw.request = request
    loads_before = [c for c, _ in gw.requests if c == "load_file"]
    s.t["renew"] = 5
    rec2 = s.ensure_check("camera")
    loads_after = [c for c, _ in gw.requests if c == "load_file"]
    assert len(loads_after) - len(loads_before) == loads, "nothing loaded after a refusal; one load for the own file"
    return w, gw, s, root, rec2


def test_mt_i90_a_foreign_entry_in_the_space_is_never_loaded(tmp_path):
    def add(root):
        _thawed(root)
        (root / "fixture-002.ngc").write_text("(someone's)\nG0 X9\n")   # takes the next name
        os.chmod(root, 0o500)
    w, gw, s, root, rec = _two_renewals(tmp_path, add)
    assert rec["outcome"] == "fixture not this run's", rec
    assert (root / "fixture-002.ngc").read_text() == "(someone's)\nG0 X9\n", "never overwritten"
    assert s.ensure_check("dialog")["outcome"] == "fixture not this run's", "lost for good"


def test_mt_i90_a_thawed_space_is_never_used(tmp_path):
    w, gw, s, root, rec = _two_renewals(tmp_path, _thawed)
    assert rec["outcome"] == "fixture not this run's" and "thawed" in rec["why"], rec


def test_mt_i90_the_space_replaced_under_its_name_is_never_loaded(tmp_path):
    def swap(root):
        # a frozen directory can still be RENAMED in its writable parent:
        # no thaw — the held space stays 0500, only its name is taken over
        root.rename(root.with_name("moved-away"))
        root.mkdir()                                # ANOTHER directory under the space's name
    w, gw, s, root, rec = _two_renewals(tmp_path, swap)
    assert rec["outcome"] == "fixture not this run's", rec


def test_mt_i90_a_link_in_the_spaces_place_is_never_followed(tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()

    def link(root):
        root.rename(root.with_name("moved-away"))   # frozen, renamed in its writable parent
        root.symlink_to(other)
    w, gw, s, root, rec = _two_renewals(tmp_path, link)
    assert rec["outcome"] == "fixture not this run's" and list(other.iterdir()) == [], rec


def test_mt_i90_a_swap_inside_the_frozen_space_after_the_check_fails_until_the_loaders_open(tmp_path):
    """Codex R573 rest A: after the last verification, before the loader
    opens the name — the frozen space refuses every rename, removal and
    create; the load goes out for the run's OWN file."""
    tried = []

    def swap(root, path):
        for act in (lambda: path.rename(root / "moved.ngc"), lambda: path.unlink(),
                    lambda: (root / "decoy.ngc").write_text("x")):
            try:
                act()
                tried.append("DONE")
            except PermissionError:
                tried.append("refused")
    w, gw, s, root, rec = _two_renewals(tmp_path, lambda r: None, loads=1, during_load=swap)
    assert tried == ["refused"] * 3 and rec["outcome"] == "computing", (tried, rec)


def test_mt_i90_the_named_boundary_a_replaced_space_name_at_the_loaders_open_ends_the_session(tmp_path):
    """The one boundary no path loader closes: the space's NAME in the
    operator's writable folder, swapped between the check and the open — the
    published text is not this run's: the session ends, before any start."""
    def swap(root, path):
        os.chmod(root, 0o700)
        root.rename(root.with_name("moved-away"))
        root.mkdir()
        path.write_text("(someone's program)\nG0 X9\n")
    w, gw, s, prog = _renew_world(tmp_path)
    real = gw.request

    def request(cmd, **kw):
        if cmd == "load_file":
            swap(s.fixture_space.root, Path(kw["path"]))
            text = Path(kw["path"]).read_text()
            w.at(1, lambda: setattr(gw, "preview_origin", {"file": kw["path"], "source": cg._sha(text)}))
            return {"ok": True}
        return real(cmd, **kw)
    gw.request = request
    with pytest.raises(cg.Breach, match="not this run's text"):
        s.ensure_check("idle")
    assert not [c for c, _ in gw.requests if c in ("cycle_start", "auto_run")], "nothing started"


def test_mt_i90_the_own_untouched_space_renews_with_a_new_file(tmp_path):
    w, gw, s, root, rec = _two_renewals(tmp_path, lambda r: None, loads=1)
    assert rec["outcome"] == "computing", rec
    assert (root / "fixture-002.ngc").read_text() == "(checks-guided renewal 2)\nG0 X1\nM2\n"


def test_mt_i90_an_attempt_whose_renewal_failed_ends_without_asking_the_operator(tmp_path):
    w, gw, stand, s = session(tmp_path)
    s.ensure_check = lambda tag: {"outcome": "fixture not this run's"}
    ran = []
    s.step("idle", "idle", "check", lambda rec: ran.append(rec) or True)
    assert ran == [] and [x.get("why") for x in s.steps if x.get("name") == "check-idle"] == \
        ["renewal: fixture not this run's"] * s.attempts


# ═══ Codex R572 MT-I91: the return hook of THIS run, before anything is taken ═══
CG_UNIT = "0::/user.slice/user-1000.slice/user@1000.service/app.slice/checks-guided.service\n"


def _entry(path, argv):
    return f"{{ path={path} ; argv[]={' '.join(argv)} ; ignore_errors=no ; start_time=[n/a] ; stop_time=[n/a] ; pid=0 ; code=(null) ; status=0/0 }}"


def _hook(out):
    argv = cg.hook_argv(out)
    return _entry(argv[0], argv)


def test_mt_i91_a_hook_bound_to_this_run_is_admitted(tmp_path):
    out = tmp_path / "run"
    out.mkdir()
    show = lambda unit: {"Id": unit, "InvocationID": "inv-1", "ExecStopPost": _hook(out)}
    r = cg.verify_return_hook(out, {"INVOCATION_ID": "inv-1"}, show=show, cgroup_text=CG_UNIT)
    assert r == {"unit": "checks-guided.service", "invocation": "inv-1"}


@pytest.mark.parametrize("case", ["no invocation", "a scope", "another invocation", "no hook", "another run's pre",
                                  "another run's post", "unreadable", "bin true with the script", "python -c pass",
                                  "a later second --from", "path bin true argv python", "two entries",
                                  "python -c with the script as code", "the system python",
                                  "system python as path only", "system python as argv0 only"])
def test_mt_i91_what_is_never_a_return_hook(tmp_path, case):
    out = tmp_path / "run"
    out.mkdir()
    env, cgt = {"INVOCATION_ID": "inv-1"}, CG_UNIT
    want = cg.hook_argv(out)
    props = {"Id": "checks-guided.service", "InvocationID": "inv-1", "ExecStopPost": _hook(out)}
    show = lambda unit: dict(props)
    other = str(tmp_path / "old-run")
    if case == "no invocation":
        env = {}
    elif case == "a scope":
        cgt = "0::/user.slice/user-1000.slice/session-31.scope\n"
    elif case == "another invocation":
        props["InvocationID"] = "inv-2"
    elif case == "no hook":
        props["ExecStopPost"] = ""
    elif case == "another run's pre":
        props["ExecStopPost"] = _entry(want[0], want[:4] + [other + "/pre.json"] + want[5:])
    elif case == "another run's post":
        props["ExecStopPost"] = _entry(want[0], want[:6] + [other + "/restore-post.json"])
    elif case == "unreadable":
        def show(unit):
            raise RuntimeError("systemctl show failed")
    elif case == "bin true with the script":                 # Codex R573: /bin/true -I <restore> --from … --out …
        props["ExecStopPost"] = _entry("/bin/true", ["/bin/true"] + want[1:])
    elif case == "python -c pass":
        props["ExecStopPost"] = _entry(want[0], [want[0], "-c", "pass"] + want[2:])
    elif case == "a later second --from":
        props["ExecStopPost"] = _entry(want[0], want + ["--from", other + "/pre.json"])
    elif case == "path bin true argv python":
        props["ExecStopPost"] = _entry("/bin/true", want)
    elif case == "the system python":                          # Codex R574: the venv's python3 resolves to it
        props["ExecStopPost"] = _entry("/usr/bin/python3", ["/usr/bin/python3"] + want[1:])
    elif case == "system python as path only":
        props["ExecStopPost"] = _entry("/usr/bin/python3", want)
    elif case == "system python as argv0 only":
        props["ExecStopPost"] = _entry(want[0], ["/usr/bin/python3"] + want[1:])
    elif case == "python -c with the script as code":           # the same length, not the same form
        props["ExecStopPost"] = _entry(want[0], [want[0], "-c"] + want[2:])
    elif case == "two entries":
        props["ExecStopPost"] = _hook(out) + " " + _entry("/bin/true", ["/bin/true"])
    with pytest.raises(cg.Refused):
        cg.verify_return_hook(out, env, show=show, cgroup_text=cgt)


def test_mt_i91_prepare_prints_exactly_the_verified_form(tmp_path, capsys):
    out = tmp_path / "run"
    cg.main(["prepare", "--candidate", "abc", "--out", str(out)])
    printed = capsys.readouterr().out
    assert f"ExecStopPost={' '.join(cg.hook_argv(out))}'" in printed, printed


def test_mt_i91_main_refuses_before_the_lock_and_the_take(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(cg, "preconditions", lambda *a, **k: seen.append("preconditions"))
    monkeypatch.setattr(cg, "own_unit", lambda text: None)        # a shell, not a unit
    with pytest.raises(cg.Refused, match="no systemd service unit"):
        cg.main(["session", "--candidate", "abc", "--device", "@only", "--program", str(tmp_path / "p.ngc"),
                 "--out", str(tmp_path / "run"), "--declared-max-samples", "5"], env={"INVOCATION_ID": "x"})
    assert seen == [], "nothing beyond the hook check"




def test_mt_i90_a_foreign_entry_of_another_name_is_never_loaded_beside(tmp_path):
    def add(root):
        _thawed(root)
        (root / "decoy.ngc").write_text("(someone's)\nG0 X9\n")
        os.chmod(root, 0o500)
    w, gw, s, root, rec = _two_renewals(tmp_path, add)
    assert rec["outcome"] == "fixture not this run's" and "foreign entry" in rec["why"], rec


def test_mt_i90_a_publication_changed_despite_0444_is_never_loaded(tmp_path):
    prog = tmp_path / "nc"
    prog.mkdir()
    sp = cg.FixtureSpace(prog, "r", "G0 X1\nM2\n")
    pub = sp.publish()
    os.chmod(pub["path"], 0o644)
    Path(pub["path"]).write_text("(changed)\n")
    with pytest.raises(cg.Refused, match="changed by another writer"):
        sp.verify(pub["name"])
    with pytest.raises(cg.Refused):
        sp.publish()                                 # lost for good


def test_the_chat_asks_the_person_to_open_the_page_before_each_binding(tmp_path):
    w, gw, stand, s = session(tmp_path)
    s.page_prompt = True
    s.bind()
    assert stand.prompts[:1] == ["page"] and s.page == "P", stand.prompts
    assert cg.CHAT_TIMEOUTS["bind"] >= 300 and cg.CHAT_TIMEOUTS["camera_start"] > 60, "a person answers through a relay"
