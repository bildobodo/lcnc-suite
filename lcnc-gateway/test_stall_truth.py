"""The stall observer against a known truth (M9, Codex R773–R775, Fable).

Random standstills, wanted silence, a `milltask` that cannot be read or is
replaced, slow writes, a sleeping observer, lost records and a full pipe go the
whole way: the C side's frames through a real pipe into `Observer.tick`. Every
line it says, and the lead it keeps, is held against what happened.
STALL_TRUTH_RUNS=6000 for a long run by hand.
"""
import copy
import os
import random
from bisect import bisect_left, bisect_right
from types import SimpleNamespace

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

    def born(self, t):
        """Since when the process of time `t` is there ("new" = replaced)."""
        return max([since for since, kind in self.list if since <= t and kind == "new"], default=0)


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
    rnd = random.Random(seed)
    lossy, sleepy = rnd.random() < 0.4, rnd.choice([0, 0.01, 0.04])
    plan = {"gateway": Phases(rnd, rnd.choice([["run", "stop"], ["run", "run", "stop", "off"]])),
            "milltask": Phases(rnd, rnd.choice([["run", "stop"], ["run", "run", "stop", "gone", "new"]]))}
    task = plan["milltask"]
    w = SimpleNamespace(plan=plan, moves={"gateway": [], "milltask": []}, silent=[], sleeps=[], lines=[], writes={}, lead=[],
                        watched=not (lossy or sleepy))
    now, busy = 0, None
    w.count = lambda t: 5 + bisect_right(w.moves["milltask"], t) - bisect_left(w.moves["milltask"], task.born(t))
    monkeypatch.setattr(so.session_bind, "proc_start_ticks", lambda pid: 1)
    monkeypatch.setattr(so.session_bind, "find_pids_by_comm",
                        lambda name: [1000 + task.born(now)] if name == "milltask" and task.at(now) != "gone" else [])
    monkeypatch.setattr(so, "started_with", lambda pid, ini: True)
    monkeypatch.setattr(so, "switches", lambda pid: None if task.at(now) == "gone" or pid != 1000 + task.born(now)
                        else w.count(now))
    monkeypatch.setattr(so._trace, "emit", lambda tag, **row: w.lines.append((now, tag, row)))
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
                (w.moves["gateway"] if kind == "run" else w.silent).append(now)
            next_beat = now + 33 if now >= next_beat else next_beat
            if now % 20 == 0 and task.at(now) in ("run", "new"):
                w.moves["milltask"].append(now)
            lose = len(gw.ring[1]) >= 256 or (lossy and rnd.random() < 0.05)
            if busy and now >= busy[1]:
                gw.end(now * MS, lose=lose)
                w.writes[gw.f["begin"][2]] = (busy[2], now - busy[0], now)
                busy = None
            elif not busy and rnd.random() < 0.01:
                busy = (now, now + rnd.choice([5, 20, 60, 400]), rnd.choice(["mdi", "abort", "state on"]))
                gw.begin(now * MS, busy[2], lose=lose)
            if now % 50 == 0:
                gw = flow(gw, fd, now * MS)
            if now >= next_tick:
                observer.tick(now * MS, (now - last_tick) * MS)
                w.lead.append((now, observer.lead[-1]))
                w.sleeps.append((last_tick, now))
                last_tick = now
                asleep = rnd.random() < sleepy and now < END - 16_000
                next_tick = now + (rnd.choice([200, 900, 3000, 7000]) if asleep else 50)
    finally:
        os.close(observer.fd)
        os.close(fd)
        observer.buf.close()
    return w


def check_begin(w, at, row):
    """Since when it stands: the true last movement, or said as not known."""
    name = row["source"]
    moves = [m for m in w.moves[name] if m <= at and (name == "gateway" or m >= w.plan[name].born(at))]
    true = max(moves, default=0)
    assert LIMIT[name] <= row["stood_ms"] <= at - true, "it stood shorter than that"
    if row["last_move_wall_ns"] is None:
        asleep = any(a < true <= b for a, b in w.sleeps if b - a > 150)
        first_seen = true <= 50 or any(k in ("gone", "new") and t <= at for t, k in w.plan[name].list)
        assert name == "milltask" and (asleep or first_seen), "its last movement was seen"
        return None
    last = row["last_move_wall_ns"] // MS
    assert last == at - row["stood_ms"] and true <= last <= true + (0 if name == "gateway" else IN_TIME), "not its last movement"
    return last


def check_cause(w, at, since, cause):
    name, moves = cause["source"], w.moves[cause["source"]]
    if cause["ended"] == "off":
        assert name == "gateway" and any(at - 7500 < m <= at for m in w.silent)
    if cause["ended"] in ("unknown", "identity_changed"):
        assert name == "milltask" and any(k in ("gone", "new") and t <= at for t, k in w.plan[name].list)
    if cause["ms"] is None:
        return
    assert cause["ended"] == "runs" and since is not None
    limit, back = LIMIT[name], since + cause["ms"]
    assert any(back - IN_TIME <= m <= back for m in moves), "nothing moved at the return"
    inside, ran = [m for m in moves if since + 55 < m < back - IN_TIME], 0
    for a, b in zip(inside, inside[1:]):
        ran = ran + b - a if b - a <= limit else 0
        assert ran < 1250, "it ran for a whole second in between"
    after = [m for m in moves if back - IN_TIME <= m <= back + 950] + [back + 950]
    assert all(b - a <= limit + POLL for a, b in zip(after, after[1:])), "no run after the return"
    if name == "gateway":
        assert not any(since + 55 < m < back - 55 for m in w.silent), "wanted silence in between"
    else:
        assert w.plan[name].born(back) <= since + 55, "another process in between"
    assert not any(a < m < b - 150 for a, b in w.sleeps for m in inside), "a movement read late"


def check_end(w, at, row, begun):
    causes = row["causes"]
    assert [b["source"] for _, b in begun[:CAUSES]] == [c["source"] for c in causes]
    assert len(begun) == len(causes) + row["causes_more"]
    for (_, b), c in zip(begun, causes):
        check_cause(w, at, None if b["last_move_wall_ns"] is None else b["last_move_wall_ns"] // MS, c)
    for name, state in row["not_counted"].items():
        assert (name, state) in (("gateway", "off"), ("milltask", "unknown"), ("gateway", "unknown"))
    if not row["causes_more"]:
        back, left = [c["ended"] == "runs" for c in causes], len(row["not_counted"]) < 2
        assert row["outcome"] == ("unresolved" if not left or not any(back) else "recovered" if all(back) else "partly_unresolved")
    if w.watched and {k for p in w.plan.values() for _, k in p.list} <= {"run", "stop"}:
        assert row["outcome"] == "recovered"
        assert all(c["ms"] is not None or b["last_move_wall_ns"] is None for (_, b), c in zip(begun, causes)), "seen, and not said"


@pytest.mark.parametrize("seed", range(RUNS))
def test_what_it_says_is_what_happened(seed, monkeypatch, tmp_path):
    w = happen(seed, monkeypatch, tmp_path)
    begun, named = [], []
    for at, tag, row in w.lines:
        if tag in ("stall.begin", "stall.cause_added"):
            check_begin(w, at, row)
            begun.append((at, row))
        if tag == "stall.end":
            check_end(w, at, row, begun)
            begun = []
        if tag == "write.slow":
            op, ms, ended = w.writes[row["call"]]
            assert row["op"] in (op, None) and (row["ms"], row["t_end_wall_ns"] // MS) == (ms, ended)
            named.append(row["call"])
    assert not begun, "an incident that never ended"
    assert len(named) == len(set(named)), "a write named twice"
    slow = {call for call, (_, ms, ended) in w.writes.items() if ms > 40 and ended < END - 200}
    assert set(named) >= slow or not w.watched, "a slow write nobody named"
    for at, (_, count, *_) in w.lead:
        assert count is None or (w.plan["milltask"].at(at) != "gone" and count == w.count(at))
