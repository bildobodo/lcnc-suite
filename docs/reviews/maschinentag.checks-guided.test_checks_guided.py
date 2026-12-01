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
                    self.row("viewer.perf", {"device": self.device, "build": self.build, "conn": 1, "win_start": 0, "win_end": 0,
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
        return {"ok": True}


class StandIn:
    """The operator: acts on prompts as told (`skip`: steps it ignores once
    or always; `late`: a delay)."""
    def __init__(self, world, gw, skip=(), never=(), late=0.0, reload_at=None):
        self.w, self.gw, self.skip, self.never, self.late = world, gw, set(skip), set(never), late
        self.prompts: list[str] = []
        self.reload_at = reload_at

    def prompt(self, step, text):
        self.prompts.append(step)
        if step in self.never or step in self.skip:
            self.skip.discard(step)
            return
        w, d = self.w, self.late
        if self.reload_at == step:
            w.at(d + 1, lambda: setattr(w, "page", "P2"))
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
            w.at(d + 2, lambda: (w.row("action", {"action": "pause", "outcome": "done", "req_id": "t-1"}),
                                 self.gw.status.update(paused=True, interp_state=3)))
        elif step.endswith("abort"):
            w.at(d + 2, lambda: (w.row("action", {"action": "abort", "outcome": "done", "req_id": "t-2"}),
                                 self.gw.status.update(paused=False, interp_state=1)))


def session(tmp_path, **op):
    w = World(tmp_path / "trace.ndjson")
    gw = FakeGateway(w)
    stand = StandIn(w, gw, **op)
    w.sleep(3.5)   # the page's first rows
    s = cg.Session(gw, cg.TraceTail(w.trace, from_end=False), stand, device_id="D", build="index-X.js",
                   out=tmp_path / "run", clock=w.clock, sleep=w.sleep, wall=w.wall)
    return w, gw, stand, s


def steps(s):
    return [(x["name"], x.get("attempt"), x.get("outcome")) for x in s.steps if "outcome" in x]


def test_the_whole_sequence_with_a_willing_operator(tmp_path):
    w, gw, stand, s = session(tmp_path)
    s.run()
    out = steps(s)
    for mode in ("baseline", "check"):
        for name in ("sim", "camera", "dialog", "run-camera"):
            assert (f"{mode}-{name}", 1, "confirmed") in out, (mode, name, out)
        assert any(n == f"{mode}-pause" and o == "confirmed" for n, _, o in out)
        assert any(n == f"{mode}-abort" and o == "confirmed" for n, _, o in out)
    cmds = [c for c, _ in gw.requests]
    assert "mdi" not in cmds, "never a prompt through MDI"
    assert cmds.count("cycle_start") == 2 and cmds.count("cycle_resume") == 2
    assert "abort" not in cmds, "the operator's Abort ended each run: no backstop"
    # armed only around its own commands
    arms = [kw["armed"] for c, kw in gw.requests if c == "arm"]
    assert arms == [True, False] * 4 and not gw.armed
    saved = json.loads((tmp_path / "run" / "session.json").read_text())
    assert saved["page"] == "P" and saved["breach"] is None
    assert all("g0" in x and "g1" in x for x in saved["steps"] if x.get("kind") in ("camera", "dialog", "idle", "run_camera"))


def test_a_refused_prompt_gets_a_new_named_attempt(tmp_path):
    w, gw, stand, s = session(tmp_path, skip=("baseline-camera",))
    s.run(modes=("baseline",))
    out = steps(s)
    assert ("baseline-camera", 1, "not confirmed") in out and ("baseline-camera", 2, "confirmed") in out


def test_a_late_operator_is_not_confirmed_and_a_missing_confirmation_stays_named(tmp_path):
    w, gw, stand, s = session(tmp_path, never=("baseline-dialog",))
    s.run(modes=("baseline",))
    out = steps(s)
    assert [o for n, _, o in out if n == "baseline-dialog"] == ["not confirmed", "not confirmed"]
    assert stand.prompts.count("baseline-dialog") == 2


def test_an_abort_tap_that_never_comes_ends_by_the_backstop(tmp_path):
    w, gw, stand, s = session(tmp_path, never=("baseline-abort",))
    s.run(modes=("baseline",))
    cmds = [c for c, _ in gw.requests]
    assert cmds[-2:] == ["abort", "arm"] and gw.requests[-1][1] == {"armed": False}
    assert any(x.get("name") == "backstop-abort" for x in s.steps)
    assert gw.status["interp_state"] == 1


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
    log = tmp_path / "hal_watchdog.log"
    log.write_text("[HB-RECV] +10ms watchdog ready\n")
    t = {"ms": 1000.0}
    lt = cg.LogTail(log, lambda: t["ms"])
    t["ms"] = 1250.0
    with open(log, "a") as f:
        f.write("[HB-RISING] +5000ms True-to-True gap 260ms\n")
    lt.poll()
    t["ms"] = 2600.0
    lt.poll()                       # nothing new: a read kept (the reads span)
    lines = [l for l in lt.lines if l["line"]]
    assert lines == [{"t_prev": 1000.0, "t_read": 1250.0, "line": "[HB-RISING] +5000ms True-to-True gap 260ms"}]
    assert lt.lines[-1]["t_read"] == 2600.0, "the line before the session is not taken; a quiet read is kept"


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
    assert ("check-camera", 1, "confirmed") in steps(s)
