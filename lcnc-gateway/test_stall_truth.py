"""The stall observer against a known truth (M9, Codex R773–R775).

Random standstills, wanted silence, an unreadable `milltask`, a sleeping
observer, lost records and a full pipe go the whole way: the C side's frames
through a real pipe into `Observer.tick`. What `stall.end` then says is held
against what happened. STALL_TRUTH_RUNS=6000 for a long run by hand.
"""
import copy
import os
import random

import pytest

import stall_observer as so
from stall_logic import CAUSES
from test_stall_logic import MS, Gateway

RUNS = int(os.environ.get("STALL_TRUTH_RUNS", "80"))
END = 40_000                     # ms; the last nine seconds run undisturbed
LIMIT = {"gateway": 300, "milltask": 500}
IN_TIME = 155                    # a movement is known this long after it at the latest, else the length is open
POLL = 105                       # two ticks: what the sampling itself cannot tell apart


class Phases:
    """What one source does when: a list of (from, kind)."""

    def __init__(self, rnd, kinds):
        self.list, t = [], 0
        while t < END - 9000:
            self.list.append((t, rnd.choice(kinds)))
            t += rnd.choice([100, 250, 400, 700, 1500, 3000, 6000]) + rnd.randint(0, 40)
        self.list.append((END - 9000, "run"))

    def at(self, t):
        return next((kind for since, kind in reversed(self.list) if since <= t), "run")


def put(gw, fd, make):
    """One write as the sender's: whole, or without room nothing is taken."""
    before = copy.deepcopy(gw)
    data = make(gw)
    try:
        assert not data or os.write(fd, data) == len(data)
        return gw, True
    except BlockingIOError:
        return before, False


def flow(gw, fd, t):
    """A stand, then the rings in batches of 64 — while there is room."""
    gw, room = put(gw, fd, lambda g: g.stand(t))
    for i in (0, 1):
        while room and gw.ring[i]:
            rest, gw.ring[i] = gw.ring[i][64:], gw.ring[i][:64]
            gw, room = put(gw, fd, lambda g, i=i: g.send(i))
            gw.ring[i] = gw.ring[i] + rest
    return gw


def happen(seed, monkeypatch, folder):
    """Let it happen: (the observer's lines, the movements, the wanted silence, the observer's sleeps)."""
    rnd = random.Random(seed)
    lossy, sleepy = rnd.random() < 0.4, rnd.choice([0, 0.01, 0.04])
    plan = {"gateway": Phases(rnd, rnd.choice([["run", "stop"], ["run", "run", "stop", "off"]])),
            "milltask": Phases(rnd, rnd.choice([["run", "stop"], ["run", "run", "stop", "gone"]]))}
    moves = {"gateway": [], "milltask": []}
    lines, silent, sleeps, now = [], [], [], 0
    monkeypatch.setattr(so.session_bind, "proc_start_ticks", lambda pid: 1)
    monkeypatch.setattr(so.session_bind, "find_pids_by_comm",
                        lambda name: [7] if name == "milltask" and plan["milltask"].at(now) != "gone" else [])
    monkeypatch.setattr(so, "started_with", lambda pid, ini: True)
    monkeypatch.setattr(so, "switches", lambda pid: None if plan["milltask"].at(now) == "gone" else len(moves["milltask"]))
    monkeypatch.setattr(so._trace, "emit", lambda tag, **row: lines.append((now, tag, row)))
    observer = so.Observer(2, "machine.ini", "", folder)
    monkeypatch.setattr(observer, "status", lambda t: None)
    monkeypatch.setattr(observer, "sample", lambda t: None)
    monkeypatch.setattr(observer, "wall", lambda t, then: then)
    gw = Gateway()
    observer.fd, fd = os.pipe2(os.O_NONBLOCK)
    next_beat, next_tick, last_tick = 0, 50, 0
    try:
        for now in range(5, END, 5):
            kind = plan["gateway"].at(now)
            if now >= next_beat and kind != "stop":
                gw.beat(now * MS, on=int(kind == "run"), lose=len(gw.ring[0]) >= 256 or (lossy and rnd.random() < 0.02))
                (moves["gateway"] if kind == "run" else silent).append(now)
            next_beat = now + 33 if now >= next_beat else next_beat
            if now % 20 == 0 and plan["milltask"].at(now) == "run":
                moves["milltask"].append(now)
            if now % 50 == 0:
                gw = flow(gw, fd, now * MS)
            if now >= next_tick:
                observer.tick(now * MS, (now - last_tick) * MS)
                sleeps.append((last_tick, now))
                last_tick = now
                asleep = rnd.random() < sleepy and now < END - 16_000
                next_tick = now + (rnd.choice([200, 900, 3000, 7000]) if asleep else 50)
    finally:
        os.close(observer.fd)
        os.close(fd)
        observer.buf.close()
    return lines, moves, silent, sleeps


def check_length(begin, cause, moves, silent, sleeps):
    """A length that is given: from the last movement to a return that was a
    run, with no whole second of running and nothing unseen in between."""
    limit, since = LIMIT[cause["source"]], begin["last_move_wall_ns"] // MS
    back = since + cause["ms"]
    assert cause["ended"] == "runs"
    assert any(back - IN_TIME <= m <= back for m in moves), "nothing moved at the return"
    inside, ran = [m for m in moves if since + 55 < m < back - IN_TIME], 0
    for a, b in zip(inside, inside[1:]):
        ran = ran + b - a if b - a <= limit else 0
        assert ran < 1250, "it ran for a whole second in between"
    after = [m for m in moves if back - IN_TIME <= m <= back + 950] + [back + 950]
    assert all(b - a <= limit + POLL for a, b in zip(after, after[1:])), "no run after the return"
    if cause["source"] == "gateway":
        assert not any(since + 55 < m < back - 55 for m in silent), "wanted silence in between"
    assert not any(a < m < b - 150 for a, b in sleeps for m in inside), "a movement read late"


@pytest.mark.parametrize("seed", range(RUNS))
def test_what_the_end_says_is_what_happened(seed, monkeypatch, tmp_path):
    lines, moves, silent, sleeps = happen(seed, monkeypatch, tmp_path)
    begun = []
    for at, tag, row in lines:
        if tag in ("stall.begin", "stall.cause_added"):
            assert row["last_move_wall_ns"] // MS <= at - LIMIT[row["source"]]
            begun.append(row)
        if tag != "stall.end":
            continue
        causes, left = row["causes"], 2 - len(row["not_counted"])
        assert [b["source"] for b in begun[:CAUSES]] == [c["source"] for c in causes]
        assert len(begun) == len(causes) + row["causes_more"]
        for b, c in zip(begun, causes):
            if c["ms"] is not None:
                check_length(b, c, moves[c["source"]], silent, sleeps)
        if not row["causes_more"]:
            back = [c["ended"] == "runs" for c in causes]
            assert row["outcome"] == ("unresolved" if not left or not any(back) else "recovered" if all(back) else "partly_unresolved")
        begun = []
    assert not begun, "an incident that never ended"
