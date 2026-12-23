"""The stall observer against a known truth (M9, Codex R773–R776, Fable).

Random standstills, wanted silence, a `milltask` that cannot be read or is
replaced, slow writes, a sleeping observer, one that loses the processor inside
its tick, lost records and a full pipe go the whole way: the C side's frames through a real pipe into `Observer.tick`. Every
line it says, and the lead it keeps, is held against what happened.
STALL_TRUTH_RUNS=6000 for a long run by hand.
"""
import copy
import os
import random
import time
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
AHEAD = 10**18                   # the wall clock before the monotonic one, ns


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
    """Every 5 ms the rings in batches of 64, every 50 a stand before them — while there is room."""
    gw, room = put(gw, fd, lambda g: g.stand(t)) if t % (50 * MS) == 0 else (gw, True)
    for i in (0, 1):
        while room and gw.ring[i]:
            rest, gw.ring[i] = gw.ring[i][64:], gw.ring[i][:64]
            gw, room = put(gw, fd, lambda g, i=i: g.send(i))
            gw.ring[i] = gw.ring[i] + rest
    return gw


def happen(seed, monkeypatch, folder):
    rnd = random.Random(seed)
    lossy, sleepy = rnd.random() < 0.4, rnd.choice([0, 0.01, 0.04])
    halts = rnd.choice([[], [], [5, 10, 20], [5, 20, 60, 140], [20, 200, 900, 3000]])   # ms, inside a tick
    plan = {"gateway": Phases(rnd, rnd.choice([["run", "stop"], ["run", "run", "stop", "off"]])),
            "milltask": Phases(rnd, rnd.choice([["run", "stop"], ["run", "run", "stop", "gone", "new"]]))}
    task = plan["milltask"]
    w = SimpleNamespace(plan=plan, moves={"gateway": [], "milltask": []}, silent=[], looks=[], lines=[], writes={}, lead=[],
                        watched=not (lossy or sleepy or halts), slack=min(2 * max(halts, default=0), 150))
    now, busy, next_beat, counted = 0, None, 0, None
    observer, gw = None, Gateway()
    w.begins, w.records, w.lost = {}, [], set()
    w.count = lambda t: 5 + bisect_right(w.moves["milltask"], t) - bisect_left(w.moves["milltask"], task.born(t))

    def go_on(ms):
        """The world for `ms`; the observer has no part in it."""
        nonlocal now, busy, next_beat, gw
        for _ in range(0, ms, 5):
            now += 5
            kind = plan["gateway"].at(now)
            if now >= next_beat and kind != "stop":
                lose = len(gw.ring[0]) >= 256 or (lossy and rnd.random() < 0.02)
                gw.beat(now * MS, on=int(kind == "run"), lose=lose)
                w.lost.update([now] if lose else [])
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
                w.begins[gw.f["begin"][2]] = (now, busy[2])
            gw = flow(gw, fd, now * MS)

    def halting(f):
        """`f`, and now and then the observer loses the processor around it."""
        def call(*a, **k):
            for part in (0, 1):
                if halts and observer and now < END - 16_000 and rnd.random() < 0.03:
                    go_on(rnd.choice(halts))
                if not part:
                    got = f(*a, **k)
            return got
        return call

    def switches(pid):
        nonlocal counted
        counted = None if task.at(now) == "gone" or pid != 1000 + task.born(now) else w.count(now)
        return counted

    def emit(tag, **row):     # judged by `known`, said by `done`: the time of the line itself proves nothing
        w.lines.append((known if observer and observer.looked - w.last <= 150 * MS else done(), done(), tag, row))

    def done():
        return observer.looked // MS if observer else 0

    monkeypatch.setattr(so, "time", SimpleNamespace(time_ns=halting(lambda: now * MS + AHEAD), monotonic_ns=lambda: now * MS,
                                                    strftime=time.strftime, gmtime=time.gmtime))
    monkeypatch.setattr(so.session_bind, "proc_start_ticks", halting(lambda pid: 1))
    monkeypatch.setattr(so.session_bind, "find_pids_by_comm", halting(
        lambda name: [1000 + task.born(now)] if name == "milltask" and task.at(now) != "gone" else []))
    monkeypatch.setattr(so, "started_with", lambda pid, ini: True)
    monkeypatch.setattr(so, "switches", halting(switches))
    monkeypatch.setattr(so._trace, "emit", halting(emit))
    observer = so.Observer(2, "machine.ini", "", folder)
    monkeypatch.setattr(so, "threads", halting(lambda pid: {}))
    monkeypatch.setattr(observer, "status", lambda t: None)
    monkeypatch.setattr(observer, "save", lambda: w.records.append(observer.record))
    monkeypatch.setattr(observer, "drain", halting(observer.drain))
    observer.fd, fd = os.pipe2(os.O_NONBLOCK)
    w.last = known = 0
    try:
        go_on(50)
        while now < END - 5:
            w.last, before, known, counted = observer.looked, known, now, None
            observer.tick(now * MS, now * MS - w.last, lambda: now * MS)
            w.lead.append((counted, observer.lead[-1]))
            w.looks.append((before, w.last // MS, done()))
            asleep = rnd.random() < sleepy and now < END - 16_000
            go_on(rnd.choice([200, 900, 3000, 7000]) if asleep else max(5, known + 50 - now))
    finally:
        os.close(observer.fd)
        os.close(fd)
        observer.buf.close()
    return w


def check_begin(w, at, row):
    """Since when it stands: the true last movement, or said as not known."""
    name = row["source"]
    moves = [m for m in w.moves[name] if m <= at and (name == "gateway" or m >= w.plan[name].born(at))]
    if name == "gateway":         # a lost beat is known by the next stand, 50 ms later at the most
        moves = [m for m in moves if m not in w.lost or m <= at - 50]
    true = max(moves, default=0)
    assert LIMIT[name] <= row["stood_ms"] <= at - true, "it stood shorter than that"
    if row["last_move_wall_ns"] is None:
        asleep = any(a < true <= b for a, _, b in w.looks if b - a > 150)
        first_seen = true <= 50 or any(k in ("gone", "new") and t <= at for t, k in w.plan[name].list)
        assert name == "milltask" and (asleep or first_seen), "its last movement was seen"
        return None
    last = (row["last_move_wall_ns"] - AHEAD) // MS
    assert last == at - row["stood_ms"] and true <= last <= true + (0 if name == "gateway" else IN_TIME), "not its last movement"
    return last


def check_cause(w, at, since, cause):
    name, moves = cause["source"], w.moves[cause["source"]]
    if cause["ended"] == "off":
        assert name == "gateway" and any(at - 300 - w.slack <= m <= at for m in w.silent), "it was wanted to beat"
    if name == "gateway" and cause["ended"] == "unknown":
        assert min(w.silent, default=END) <= at and not (w.watched and any(at - 250 < m < at - 50 for m in moves + w.silent)), "it was heard of"
    elif cause["ended"] in ("unknown", "identity_changed"):
        assert name == "milltask" and any(k in ("gone", "new") and t <= at for t, k in w.plan[name].list)
    if cause["ms"] is None:
        return
    assert cause["ended"] == "runs" and since is not None
    limit, back = LIMIT[name], since + cause["ms"]
    assert any(back - IN_TIME <= m <= back for m in moves), "nothing moved at the return"
    inside, ran = [m for m in moves if since + 55 < m < back - IN_TIME], 0
    for a, b in zip(inside, inside[1:]):
        ran = ran + b - a if b - a <= limit else 0
        assert ran < 1250 + w.slack, "it ran for a whole second in between"
    after = [m for m in moves if back - IN_TIME <= m <= back + 950] + [back + 950]
    assert all(b - a <= limit + POLL + w.slack for a, b in zip(after, after[1:])), "no run after the return"
    if name == "gateway":
        assert not any(since + 55 < m < back - 55 - w.slack for m in w.silent), "wanted silence in between"
    else:
        assert w.plan[name].born(back) <= since + 55, "another process in between"
    assert not any(a < m < b - 150 for _, a, b in w.looks for m in inside), "a movement read late"


def check_write(w, at, view):
    """The command's state is that of the moment it names."""
    at, age, last = (at - AHEAD) // MS, view["stand_age_ms"], view.get("last")
    assert last is None or last["began_ms_ago"] == at - w.begins[last["call"]][0], "not its age then"
    if last and last["ended"]:
        assert w.writes[last["call"]][1:] == (last["ms"], w.writes[last["call"]][2]) and w.writes[last["call"]][2] <= at
    if view["open"] is None:
        return
    assert age <= 150, "a state that old says nothing"
    ends = {call: w.writes.get(call, (0, 0, END))[2] for call in w.begins}
    if view["open"]:
        assert ends[last["call"]] >= at - age, "it had ended"
    else:
        assert not any(began < at - age and ends[call] > at for call, (began, _) in w.begins.items()), "one was open"


def check_record(w, record):
    for event in record["events"]:
        assert event["tag"] == "gateway_ended" or event["wall_ns"] >= record["begin_wall_ns"]
        if "write" in event:
            assert 0 <= event["write_wall_ns"] - event["wall_ns"] <= 150 * MS
            check_write(w, event["write_wall_ns"], event["write"])
    for sample in record["samples"]:
        check_write(w, sample["wall_ns"], sample["write"])
    assert len(record["samples"]) > 0


def check_end(w, at, row, begun):
    causes = row["causes"]
    assert [b["source"] for _, b in begun[:CAUSES]] == [c["source"] for c in causes]
    assert len(begun) == len(causes) + row["causes_more"]
    for (_, b), c in zip(begun, causes):
        check_cause(w, at, None if b["last_move_wall_ns"] is None else (b["last_move_wall_ns"] - AHEAD) // MS, c)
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
    for known, at, tag, row in w.lines:
        assert not tag.startswith("stall.") or "wall_ns" not in row or (row["wall_ns"] - AHEAD) // MS in (known, at), "not its moment"
        if tag in ("stall.begin", "stall.cause_added"):
            check_begin(w, known, row)
            begun.append((at, row))
        if tag == "stall.end":
            check_end(w, at, row, begun)
            begun = []
        if tag == "write.slow":
            op, ms, ended = w.writes[row["call"]]
            assert row["op"] in (op, None) and (row["ms"], (row["t_end_wall_ns"] - AHEAD) // MS) == (ms, ended)
            named.append(row["call"])
    assert not begun, "an incident that never ended"
    for record in {id(r): r for r in w.records}.values():
        check_record(w, record)
    assert len(named) == len(set(named)), "a write named twice"
    slow = {call for call, (_, ms, ended) in w.writes.items() if ms > 40 and ended < END - 200}
    assert set(named) >= slow or not w.watched, "a slow write nobody named"
    assert all(count in (None, counted) for counted, (_, count, *_) in w.lead)


def watched(monkeypatch, folder, halt, count):
    """`Observer.run` by a clock of its own: `halt(where, ms)` = the time that
    passes there, `count(ms)` = milltask's switches."""
    now, said, seen = 0, [], []

    def rest(where, ms=0):
        nonlocal now
        now += (ms + halt(where, now // MS)) * MS

    def after(where, value):
        rest(where)
        return value

    def look(pid):
        rest("before the count")
        seen.append((now // MS, count(now // MS)))
        return after("after the count", seen[-1][1])

    monkeypatch.setattr(so, "time", SimpleNamespace(
        monotonic_ns=lambda: now, time_ns=lambda: after("between the clocks", now + AHEAD), sleep=lambda s: rest("asleep", round(s * 1000)),
        strftime=time.strftime, gmtime=time.gmtime))
    monkeypatch.setattr(so._trace, "emit", lambda tag, **row: said.append((now // MS, tag, row)))
    monkeypatch.setattr(so.session_bind, "proc_start_ticks", lambda pid: 1)
    monkeypatch.setattr(so, "switches", look)
    observer = so.Observer(2, "machine.ini", "", folder)
    observer.milltask = (7, 1)
    monkeypatch.setattr(observer, "gateway_lives", lambda: now < 7000 * MS)
    monkeypatch.setattr(observer, "drain", lambda: after("reading the pipe", []))
    monkeypatch.setattr(observer, "sample", lambda t: None)
    monkeypatch.setattr(observer, "status", lambda t: rest("at the end"))
    try:
        observer.run()
    finally:
        observer.buf.close()
    return said, seen


def halts_once(where, at, ms):
    left = [ms]
    return lambda w, t: left.pop() if left and w == where and t >= at else 0


PLACES = ["asleep", "reading the pipe", "before the count", "after the count", "between the clocks", "at the end"]


@pytest.mark.parametrize("where", PLACES)
def test_a_pause_is_a_gap_wherever_it_was(where, monkeypatch, tmp_path):
    """Two seconds without the processor while milltask moved, and what it did
    last is not known: the least it stood counts from the first look after them."""
    said, _ = watched(monkeypatch, tmp_path, halts_once(where, 500, 2000), lambda t: min(t, 2400) if t < 3350 else t)
    said = [(t, tag, row) for t, tag, row in said if tag in ("stall.observer_gap", "stall.begin", "stall.end")]
    (at, gap, row), (begun, begin, first), (_, end, last) = said
    assert (gap, begin, end) == ("stall.observer_gap", "stall.begin", "stall.end") and at <= 2550 and 2000 <= row["ms"] <= 2050
    assert first["last_move_wall_ns"] is None and 500 < first["stood_ms"] <= begun - 2400
    assert last["causes"][0]["ended"] == "runs" and last["causes"][0]["ms"] is None


@pytest.mark.parametrize("where", PLACES)
def test_a_pause_is_no_part_of_the_second_that_confirms_a_return(where, monkeypatch, tmp_path):
    said, seen = watched(monkeypatch, tmp_path, halts_once(where, 2200, 2000), lambda t: min(t, 500) if t < 1350 else t)
    (at, row), = [(t, row) for t, tag, row in said if tag == "stall.end"]
    woke = next(b for (a, _), (b, _) in zip(seen, seen[1:]) if b - a >= 2000)
    assert at >= woke + 1000 - 50 and row["causes"][0]["ms"] is None


def test_short_pauses_shift_no_time(monkeypatch, tmp_path):
    """A little lost at every step: known in time still, and never too long."""
    said, _ = watched(monkeypatch, tmp_path, lambda w, t: 20 if w in ("reading the pipe", "after the count") else 0,
                      lambda t: min(t, 500) if t < 1350 else t)
    rows = {tag: row for _, tag, row in said}
    assert "stall.observer_gap" not in rows and 500 <= rows["stall.begin"]["last_move_wall_ns"] // MS - AHEAD // MS <= 650
    assert rows["stall.begin"]["stood_ms"] > 500 and 700 <= rows["stall.end"]["causes"][0]["ms"] <= 1000


def test_the_two_clocks_are_read_as_one(monkeypatch, tmp_path):
    """Time between reading them would move every wall time in the record."""
    said, _ = watched(monkeypatch, tmp_path, halts_once("between the clocks", 1000, 120), lambda t: min(t, 500))
    begin = next(row for _, tag, row in said if tag == "stall.begin")
    assert begin["last_move_wall_ns"] == 500 * MS + AHEAD


@pytest.mark.parametrize("on, age, lost, state", [
    (True, 290, 0, "runs"), (True, 290, 60, "runs"), (True, 310, 0, "stands"),      # the 60 ms after the reading prove nothing
    (False, 290, 60, "off"), (False, 310, 0, "unknown"), (False, 50, 2000, "unknown")])
def test_what_the_last_beat_proves_and_until_when(on, age, lost, state, monkeypatch, tmp_path):
    monkeypatch.setattr(so._trace, "emit", lambda tag, **row: None)
    monkeypatch.setattr(so.session_bind, "find_pids_by_comm", lambda name: [])
    observer, gw, now = so.Observer(2, "machine.ini", "", tmp_path), Gateway(), 1000
    monkeypatch.setattr(observer, "status", lambda t: None)
    observer.fd, fd = os.pipe2(os.O_NONBLOCK)

    def drain(read=observer.drain):
        nonlocal now
        rows = read()
        now += lost if now == 1000 else 0
        return rows
    monkeypatch.setattr(observer, "drain", drain)
    try:
        gw.beat((1000 - age) * MS, on=int(on))
        os.write(fd, gw.send(0))
        for t in (1000 - age, 1000):          # seen there; then again, and nothing new came
            now = t
            observer.tick(t * MS, 50 * MS, lambda: now * MS)
    finally:
        os.close(observer.fd)
        os.close(fd)
        observer.buf.close()
    assert observer.beat.state == state


@pytest.mark.parametrize("where, view, sample", [
    ("nowhere", (0, True, 40), (0, True, 40, 0)), ("before the pipe", (80, True, 40), (80, True, 40, 0)),
    ("the line", (0, True, 40), (2000, None, 2040, 0)), ("the search", (0, True, 40), (2000, None, 2040, 0)),
    ("the threads", (0, True, 40), (0, True, 40, 2000))])
def test_the_commands_state_is_of_the_moment_it_names(where, view, sample, monkeypatch, tmp_path):
    now, said = 0, []

    def rest(at, value=None):
        nonlocal now
        if at == where and now == 1050 * MS:
            now += (80 if at == "before the pipe" else 2000) * MS
        return value
    monkeypatch.setattr(so, "time", SimpleNamespace(monotonic_ns=lambda: now, time_ns=lambda: now + AHEAD, strftime=time.strftime,
                                                    gmtime=time.gmtime))
    monkeypatch.setattr(so._trace, "emit", lambda tag, **row: said.append(row) or rest("the line"))
    monkeypatch.setattr(so.session_bind, "proc_start_ticks", lambda pid: 1)
    monkeypatch.setattr(so.session_bind, "find_pids_by_comm", lambda name: rest("the search", []))
    monkeypatch.setattr(so, "threads", lambda pid: rest("the threads", {}))
    monkeypatch.setattr(so, "switches", lambda pid: min(now // MS, 500))
    observer, gw = so.Observer(2, "machine.ini", "", tmp_path), Gateway()
    observer.milltask = (7, 1)
    monkeypatch.setattr(observer, "status", lambda t: None)
    observer.fd, fd = os.pipe2(os.O_NONBLOCK)
    read = observer.drain

    def drain():
        rest("before the pipe")
        if now >= 1050 * MS:
            gw.begin(now - 40 * MS, "abort")
        os.write(fd, gw.flow(now))
        return read()
    monkeypatch.setattr(observer, "drain", drain)
    try:
        for t in range(50, 1051, 50):
            now = t * MS
            observer.tick(now, now - observer.looked, lambda: now)
    finally:
        os.close(observer.fd)
        os.close(fd)
        observer.buf.close()
    record = observer.record
    begin, first, start = record["events"][0], record["samples"][0], 1050 * MS + AHEAD
    assert begin["wall_ns"] == record["begin_wall_ns"] == start == next(row["wall_ns"] for row in said if "stood_ms" in row)
    assert ((begin["write_wall_ns"] - start) // MS, begin["write"]["open"], begin["write"]["last"]["began_ms_ago"]) == view
    assert ((first["wall_ns"] - start) // MS, first["write"]["open"], first["write"]["last"]["began_ms_ago"], first["took_ms"]) == sample


@pytest.mark.parametrize("asked, state", [(990, "runs"), (1010, "stands")])
def test_milltask_stands_no_longer_than_it_was_asked(asked, state, monkeypatch, tmp_path):
    """It moved by 500 ms at the latest; the 60 ms the reading took prove nothing."""
    now = 0

    def switches(pid):
        nonlocal now
        now += 60 * MS if now == asked * MS else 0
        return 6 if now >= 500 * MS else 5
    monkeypatch.setattr(so._trace, "emit", lambda tag, **row: None)
    monkeypatch.setattr(so.session_bind, "proc_start_ticks", lambda pid: 1)
    monkeypatch.setattr(so, "switches", switches)
    observer = so.Observer(2, "machine.ini", "", tmp_path)
    observer.milltask = (7, 1)
    monkeypatch.setattr(observer, "status", lambda t: None)
    try:
        for t in (450, 500, asked):
            now = t * MS
            observer.tick(now, 50 * MS, lambda: now)
    finally:
        observer.buf.close()
    assert observer.task.state == state
