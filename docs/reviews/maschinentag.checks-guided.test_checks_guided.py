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

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import checks_guided as cg      # noqa: E402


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
        w.at(26, lambda: w.mark("camera", gesture=g, kind="wheel", final=True, part=1))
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
