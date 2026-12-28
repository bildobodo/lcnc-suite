"""The stall observer beside real processes: a stand-in for milltask, a
gateway that only notes, and the observer as the launcher starts it (plan v7;
the numbers are its cases)."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import stallnote

HERE = Path(__file__).resolve().parent

GATEWAY = r"""
import ctypes, os, sys, threading, time
import stallnote
print(stallnote.start(os.environ["LCNC_STALL_PIPE"], print)["state"], flush=True)
beating = True
def beats():
    while True:
        if beating is not None:
            stallnote.beat(beating, 7, 8)
        time.sleep(1 / 30)
threading.Thread(target=beats, daemon=True).start()
gil = ctypes.PyDLL(None)
for line in sys.stdin:
    do, *arg = line.split()
    if do == "write":          # kind, ms: the call gives the GIL up
        stallnote.begin(arg[0]); time.sleep(float(arg[1]) / 1000); stallnote.end(stallnote.RETURNED)
    elif do == "hold":         # the binding holds the GIL, like wait_complete()
        stallnote.begin(arg[0]); gil.usleep(int(float(arg[1]) * 1000)); stallnote.end(stallnote.RETURNED)
    elif do == "beat":
        beating = {"on": True, "off": False, "none": None}[arg[0]]
    print("done", flush=True)
"""


class Stage:
    def __init__(self, folder: Path) -> None:
        assert stallnote.build()["ok"]
        self.folder, self.ini = folder, folder / "machine.ini"
        self.pipe: Path | str = folder / "pipe"
        os.mkfifo(self.pipe, 0o600)
        self.env = {**os.environ, "LCNC_STALL_PIPE": str(self.pipe), "LCNC_LOG_DIR": str(folder),
                    "PYTHONDONTWRITEBYTECODE": "1"}
        self.env.pop("LCNC_LAUNCHER_PID", None)
        self.procs: list[subprocess.Popen] = []
        mill = folder / "milltask"
        mill.write_text("#!/bin/sh\nwhile :; do sleep 0.02; done\n")
        mill.chmod(0o755)
        self.mill_path = mill
        self.mill = self.start_mill()
        self.gw = self._popen([sys.executable, "-c", GATEWAY], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                              cwd=HERE)
        assert self.gw.stdout and self.gw.stdout.readline() == "on\n"

    def _popen(self, argv, **kw):
        p = subprocess.Popen(argv, env=self.env, start_new_session=True, **kw)
        self.procs.append(p)
        return p

    def start_mill(self):
        return self._popen([str(self.mill_path), "-ini", str(self.ini)])

    def observe(self):
        n = len(self.rows("stall.milltask"))
        p = self._popen([sys.executable, str(HERE / "stall_observer.py"), "--gateway", str(self.gw.pid),
                         "--ini", str(self.ini), "--pipe", str(self.pipe)])
        self.until(lambda: len(self.rows("stall.milltask")) > n)
        time.sleep(0.3)
        return p

    def tell(self, line, wait=True):
        assert self.gw.stdin and self.gw.stdout
        self.gw.stdin.write(line + "\n")
        self.gw.stdin.flush()
        if wait:
            assert self.gw.stdout.readline() == "done\n"

    def rows(self, *tags):
        try:
            lines = (self.folder / "trace.ndjson").read_text().splitlines()
        except FileNotFoundError:
            return []
        return [r for r in map(json.loads, lines) if not tags or r["tag"] in tags]

    def until(self, ok, within=8.0):
        end = time.monotonic() + within
        while not ok():
            assert time.monotonic() < end, [r for r in self.rows() if r["tag"].startswith(("stall", "write"))]
            time.sleep(0.02)

    def close(self):
        for p in self.procs:
            if p.poll() is None:
                os.kill(p.pid, signal.SIGCONT)
                os.killpg(p.pid, signal.SIGKILL)
            p.wait()
            for f in (p.stdin, p.stdout):
                if f:
                    f.close()


@pytest.fixture
def stage(tmp_path):
    s = Stage(tmp_path)
    yield s
    s.close()


def _records(stage):
    return [json.loads(p.read_text()) for p in sorted((stage.folder / "stalls").glob("*.json"))]


def test_milltask_stands_with_a_command_open(stage):   # 1, 9
    stage.observe()
    os.kill(stage.mill.pid, signal.SIGSTOP)
    stage.until(lambda: stage.rows("stall.begin"))
    begin = stage.rows("stall.begin")[0]
    assert begin["source"] == "milltask" and 500 <= begin["stood_ms"] < 1500 and begin["write"]["open"] is False
    stage.tell("hold mdi 700")            # the GIL held: no beat either
    stage.until(lambda: stage.rows("stall.cause_added"))
    added = stage.rows("stall.cause_added")[0]
    assert added["source"] == "gateway" and added["write"]["open"] is True and added["write"]["last"]["op"] == "mdi"
    os.kill(stage.mill.pid, signal.SIGCONT)
    stage.until(lambda: stage.rows("stall.end"))
    assert stage.rows("stall.end")[0]["outcome"] == "recovered" and len(stage.rows("stall.begin")) == 1
    stage.until(lambda: _records(stage)[0]["events"][-1]["tag"] == "stall.end")
    [rec] = _records(stage)
    assert [e["tag"] for e in rec["events"]][0] == "stall.begin" and rec["events"][-1]["tag"] == "stall.end"
    first = rec["samples"][0]["threads"]
    assert [t[1] for t in first[f"milltask:{stage.mill.pid}"].values()] == ["T"]
    assert "stallnote" in [t[0] for t in first[f"gateway:{stage.gw.pid}"].values()]
    assert any(s["write"]["open"] is True for s in rec["samples"]) and rec["lead"]


def test_the_open_command_is_seen_while_the_binding_holds_the_gil(stage):   # 13
    stage.observe()
    stage.tell("hold state 2000", wait=False)
    stage.until(lambda: stage.rows("stall.begin"))
    w = stage.rows("stall.begin")[0]["write"]
    assert w["open"] is True and w["last"]["op"] == "state" and w["stand_age_ms"] <= 150


def test_a_stopped_gateway_is_no_open_command(stage):   # 3
    stage.observe()
    stage.tell("write mdi 1")
    time.sleep(0.2)
    os.kill(stage.gw.pid, signal.SIGSTOP)
    stage.until(lambda: stage.rows("stall.begin"))
    b = stage.rows("stall.begin")[0]
    assert (b["source"], b["notes"], b["write"]["open"]) == ("gateway", "none", None)
    assert b["write"]["last"]["outcome"] == "returned"


def test_a_heartbeat_wanted_silent_is_no_stall(stage):
    stage.observe()
    stage.tell("beat off")
    time.sleep(1.0)
    assert not stage.rows("stall.begin")
    stage.tell("beat none")               # wanted silent, then gone for good: the loop's end
    time.sleep(0.6)
    assert not stage.rows("stall.begin")


def test_a_beat_that_stops_while_the_sender_goes_on(stage):   # 2
    stage.observe()
    stage.tell("beat none")
    stage.until(lambda: stage.rows("stall.begin"))
    b = stage.rows("stall.begin")[0]
    assert (b["source"], b["notes"], b["write"]["open"]) == ("gateway", "no beat", False)


def test_a_slow_write_has_its_line_and_a_quick_one_has_none(stage):   # 8
    stage.observe()
    stage.tell("write state 60")
    stage.tell("write mdi 2")
    stage.until(lambda: stage.rows("write.slow"))
    time.sleep(0.2)
    [w] = stage.rows("write.slow")
    assert w["op"] == "state" and 60 <= w["ms"] < 120 and w["complete"] and not stage.rows("stall.begin")


def test_the_observer_stopped_until_the_pipe_is_full(stage):   # 4, 7
    p = stage.observe()
    os.kill(p.pid, signal.SIGSTOP)
    for _ in range(600):                  # two records each: more than pipe and ring hold
        stage.tell("write mdi 0")
    t = time.monotonic()
    time.sleep(6)                         # …and the stands fill the rest
    stage.tell("write mdi 0")
    assert time.monotonic() - t < 7       # the gateway never waited
    os.kill(p.pid, signal.SIGCONT)
    # that writes are missing is said — in which line, and at which stand, hangs on where the last
    # stand before the jam met the writer (test_stall_logic: a loss is said before the write it hid)
    stage.until(lambda: any(r["writes"] for r in stage.rows("stall.notes_lost")))
    assert stage.rows("stall.observer_gap") and not stage.rows("stall.begin")
    stage.tell("write mdi 60")            # from here on it is complete again
    stage.until(lambda: [w for w in stage.rows("write.slow") if w["complete"]])


def test_a_successor_says_it_watches_from_here_on(stage):   # 14, 15
    p = stage.observe()
    stage.tell("write mdi 1")
    os.kill(p.pid, signal.SIGKILL)
    p.wait()
    fd = os.open(stage.pipe, os.O_RDONLY | os.O_NONBLOCK)
    stage.until(lambda: _try_read(fd, 32))        # a reader that took half a record along
    os.close(fd)
    stage.observe()
    assert len(stage.rows("stall.observer")) == 2 and stage.rows("stall.frames_dropped")[0]["bytes"] == 32
    stage.tell("write state 60")
    stage.until(lambda: stage.rows("write.slow"))
    assert stage.rows("write.slow")[0]["complete"] is True


def _try_read(fd, n):
    try:
        return len(os.read(fd, n)) == n
    except BlockingIOError:
        return False


def test_milltask_replaced_is_a_new_series(stage):   # 6
    stage.observe()
    os.kill(stage.mill.pid, signal.SIGSTOP)
    stage.until(lambda: stage.rows("stall.begin"))
    os.kill(stage.mill.pid, signal.SIGKILL)
    stage.mill.wait()
    stage.mill = stage.start_mill()
    stage.until(lambda: stage.rows("stall.end"))
    assert [c["ended"] for c in stage.rows("stall.end")[0]["causes"]] in (["identity_changed"], ["unknown"])
    assert stage.rows("stall.end")[0]["outcome"] == "unresolved"
    # the end comes with the old one's death, the new one's name when it is looked for next
    stage.until(lambda: [r["milltask"] for r in stage.rows("stall.milltask") if r["state"] == "resolved"][-1] == stage.mill.pid)


@pytest.mark.parametrize("folder", ["Mill", "Fräse"])
def test_milltask_is_known_by_its_whole_ini_path(tmp_path, folder):   # MT-I251
    import stall_observer as so
    (tmp_path / folder).mkdir()
    s = Stage(tmp_path / folder)
    try:
        ini = str(s.ini)
        assert [so.started_with(s.mill.pid, i) for i in (ini, ini[:-1], ini + ".bak", "machine.ini")] == [True, False, False, False]
        assert not so.started_with(s.mill.pid, "-ini")   # an argument, but not the one after -ini
        assert not so.started_with(2**22 + 1, ini)
    finally:
        s.close()


def test_the_status_line_and_the_end_with_the_gateway(stage):
    p = stage.observe()
    stage.until(lambda: len(stage.rows("proc.status")) >= 2)
    row = stage.rows("proc.status")[-1]
    assert row["gw_pid"] == stage.gw.pid and row["vm_rss_kb"] > 1000 and row["threads"] >= 3
    assert row["voluntary_ctxt"] > 0 and row["nonvoluntary_ctxt"] >= 0 and row["rq_wait_ns"] >= 0
    stage.gw.kill()
    stage.gw.wait()
    assert p.wait(timeout=5) == 0 and stage.rows("stall.observer_ended")
    assert not stage.rows("crash.signal", "crash.sys_excepthook")


def test_the_launchers_stop_is_no_crash(stage):
    p = stage.observe()
    p.send_signal(signal.SIGINT)          # a Ctrl-C in the terminal is the launcher's to answer
    time.sleep(0.2)
    assert p.poll() is None
    p.terminate()
    assert p.wait(timeout=5) == 0 and not stage.rows("crash.signal")


def test_without_a_pipe_it_watches_milltask_alone(stage):
    stage.pipe = ""
    stage.observe()
    os.kill(stage.mill.pid, signal.SIGSTOP)
    stage.until(lambda: stage.rows("stall.begin"))
    b = stage.rows("stall.begin")[0]
    assert b["source"] == "milltask" and b["write"]["open"] is None
    stage.until(lambda: len(_records(stage)) == 1)      # the line comes first, then the first sample


LAUNCHER = HERE.parent / "lcnc-suite"


def _launch(script, **env):
    """The launcher's own lines around the pipe; `rm` only says what it would take."""
    text = LAUNCHER.read_text()
    trap = text[text.index('_OWN_STALL_PIPE=""\n'):]
    trap = trap[:trap.index("' EXIT\n") + 7]
    prepare = text[text.index("_prepare_stall_notes() {"):text.index("_start_observer() {")]
    head = ("set -euo pipefail\nGATEWAY_DIR=.\nLCNC_FIFO=my-log\ntimeout() { echo built; }\n_log() { :; }\n"
            "_reap_children() { :; }\nrm() { shift; printf 'takes %s\\n' \"$@\"; }\nmkfifo() { return ${MKFIFO:-0}; }\n")
    r = subprocess.run(["bash", "-c", head + trap + prepare + script], capture_output=True, text=True, timeout=20,
                       env={**os.environ, "LCNC_STALL_PIPE": "inherited", **env})
    return r.returncode, r.stdout.splitlines()


def test_the_launcher_goes_on_without_a_pipe_and_takes_only_its_own():   # MT-I253 G, H
    say = '_prepare_stall_notes PROD\necho "gateway with [$(env | grep ^LCNC_STALL_PIPE)]"\n'
    assert _launch("exit 1\n") == (1, ["takes my-log"])
    for broken in ("mktemp() { return 1; }\n", "MKFIFO=1\n"):
        assert _launch(broken + say) == (0, ["built", "gateway with [LCNC_STALL_PIPE=]", "takes my-log"])
    rc, out = _launch("mktemp() { echo /tmp/own; }\n" + say)
    assert (rc, out) == (0, ["built", "gateway with [LCNC_STALL_PIPE=/tmp/own]", "takes my-log", "takes /tmp/own"])


def test_only_the_newest_records_are_kept(tmp_path):
    import stall_observer as so
    o = so.Observer(os.getpid(), "", "", tmp_path / "stalls")
    for i in range(so.FILES + 3):
        o.record, o.path = {"i": i}, o.folder / f"2026010{i // 10}T00000{i % 10}-1-{i:02d}.json"
        o.save()
    kept = sorted(p.name for p in o.folder.iterdir())
    assert len(kept) == so.FILES and kept[0].endswith("-03.json")
