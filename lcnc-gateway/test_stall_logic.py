"""The stall observer's conclusions (plan v7; the numbers are its cases)."""
import struct
import zlib

import pytest

import stall_logic as L
from stall_logic import MS, Frames, Incidents, Notes, Source


def raw(type_, seq, t, w=(0, 0, 0, 0), code=0, part=0, parts=1):
    body = struct.pack("<IBBBBQQ4QI", L.MAGIC, type_, code, part, parts, seq, t, *w, 0)
    return body + struct.pack("<I", zlib.crc32(body))


def kind(name):
    return struct.unpack("<QQ", name.encode()[:16].ljust(16, b"\0"))


class Gateway:
    """The producers as stallnote.c keeps them; `lose` = the ring was full."""

    def __init__(self):
        self.f = dict(lseq=0, beat=(0, 0, 0, 0), wseq=0, begin=(0, 0, 0, 0), end=(0, 0, 0, 0), ends=0)
        self.ring = [[], []]
        self.done, self.lost_ring, self.lost_pipe = [0, 0], [0, 0], [0, 0]
        self.refused, self.kept = 0, 0
        self.ends_done = self.stand_no = self.stands_lost = 0
        self.clear = [1, 1]
        self.foreign = (0, 0)

    def _push(self, i, data, lose):
        if lose:
            self.lost_ring[i] += 1
        else:
            self.ring[i].append(data)

    def beat(self, t, on=1, ident=(9, 8), lose=False):
        self.f["lseq"] += 1
        self.f["beat"] = (on, t, *ident)
        self._push(0, (L.BEAT, self.f["lseq"], raw(L.BEAT, self.f["lseq"], t, (*ident, 0, 0), on)), lose)

    def begin(self, t, op="mdi", lose=False):
        self.f["wseq"] += 1
        call = self.f["begin"][2] + 1
        self.f["begin"] = (*kind(op), call, t)
        self._push(1, (L.BEGIN, self.f["wseq"], raw(L.BEGIN, self.f["wseq"], t, (*kind(op), call, 0))), lose)

    def end(self, t, outcome=0, lose=False):
        self.f["wseq"] += 1
        self.f["ends"] += 1
        call, dur = self.f["begin"][2], t - self.f["begin"][3]
        self.f["end"] = (call, outcome, t, dur)
        self.refused, self.kept = self.refused + lose, int(not lose)
        self._push(1, (L.END, self.f["wseq"], raw(L.END, self.f["wseq"], t, (dur, 0, call, self.f["ends"]), outcome)), lose)

    def send(self, i, pipe_full=False):
        out = b""
        for type_, seq, data in self.ring[i]:
            self.done[i] = seq
            self.ends_done += type_ == L.END
            self.lost_pipe[i] += pipe_full
            out += b"" if pipe_full else data
        self.ring[i] = []
        return out

    def stand(self, t, late=0):
        self.stand_no += 1
        f, cl, cw = self.f, *self.clear
        zero = (0, 0, 0, 0)
        w = [(late, self.stands_lost, 0, 0),
             (f["lseq"] if cl else 0, self.done[0], self.lost_ring[0], self.lost_pipe[0]),
             f["beat"] if cl else zero,
             (f["wseq"] if cw else 0, self.done[1], self.lost_ring[1], self.lost_pipe[1]),
             f["begin"] if cw else zero, f["end"] if cw else zero,
             (f["ends"], self.ends_done, self.refused, self.kept) if cw else (0, self.ends_done, 0, 0), (*self.foreign, 0, 0)]
        code = [1, cl, cl, cw, cw, cw, cw, 1]
        return b"".join(raw(L.STAND, self.stand_no, t, w[i], code[i], i, 8) for i in range(8))

    def flow(self, t):
        return self.stand(t) + self.send(0) + self.send(1)


class Reader:
    def __init__(self):
        self.frames, self.notes = Frames(), Notes()

    def read(self, data):
        return [row for r in self.frames.feed(data) for row in self.notes.take(r)]


@pytest.fixture
def gw():
    return Gateway()


# -- the frames --------------------------------------------------------------

def test_a_reader_that_takes_over_mid_record_finds_the_next_boundary(gw):   # 15
    for i in range(1, 5):
        gw.beat(i * 30 * MS)
    r = Reader()
    r.read(gw.send(0)[32:])
    assert r.notes.beat.seq == 4 and r.frames.dropped == 32


def test_a_magic_word_inside_a_record_is_no_boundary():
    inner = L.MAGIC | L.MAGIC << 32
    good = raw(L.BEAT, 2, 5, (inner, inner, inner, 0), 1)
    f = Frames()
    assert [r.seq for r in f.feed(good[8:] + good)] == [2] and f.dropped == 56


def test_a_damaged_record_is_dropped_and_counted_and_the_next_one_read():
    a, b = bytearray(raw(L.BEAT, 1, 5)), raw(L.BEAT, 2, 6)
    a[20] ^= 1
    f = Frames()
    assert [r.seq for r in f.feed(bytes(a) + b)] == [2] and f.dropped == 64


@pytest.mark.parametrize("cut", range(0, 130, 7))
def test_a_record_split_over_two_reads_is_whole(cut):
    data = raw(L.BEAT, 1, 5) + raw(L.BEAT, 2, 6) + raw(L.BEAT, 3, 7)
    f = Frames()
    assert [r.seq for part in (data[:cut], data[cut:]) for r in f.feed(part)] == [1, 2, 3] and not f.dropped


# -- what the producers did last ---------------------------------------------

def test_a_begin_without_its_end_is_open_and_named(gw):
    r = Reader()
    gw.begin(100 * MS, "mdi")
    r.read(gw.flow(110 * MS))
    v = r.notes.write_view(130 * MS)
    assert v["open"] is True and v["last"] == {"op": "mdi", "call": 1, "began_ms_ago": 30, "ended": False}


def test_a_begin_whose_record_was_lost_is_open_at_the_next_stand(gw):   # 4, 16
    r = Reader()
    r.read(gw.flow(10 * MS))
    gw.begin(20 * MS, "auto", lose=True)
    r.read(gw.flow(60 * MS))
    assert r.notes.write_view(70 * MS)["open"] is True and r.notes.begin.kind == "auto"


@pytest.mark.parametrize("on", [1, 0])
def test_a_last_beat_whose_record_was_lost_is_known_by_its_own_time(gw, on):   # 16
    r = Reader()
    gw.beat(10 * MS)
    r.read(gw.flow(11 * MS))
    gw.beat(40 * MS, on, lose=True)
    r.read(gw.stand(900 * MS))       # a fresh stand reports an old beat
    assert (r.notes.beat.t, r.notes.beat.beating) == (40 * MS, bool(on))


def test_an_older_record_read_after_the_stand_sets_nothing_back(gw):
    r = Reader()
    gw.begin(10 * MS)
    gw.end(20 * MS)
    gw.beat(20 * MS)
    gw.beat(50 * MS)
    gw.begin(52 * MS)
    gw.end(55 * MS)
    r.read(gw.stand(60 * MS))
    for data in (gw.send(0)[:64], gw.send(1)[:128]):      # the first beat, the first begin and end
        r.read(data)
        assert (r.notes.beat.t, r.notes.end.call, r.notes.begin.call) == (50 * MS, 2, 2)
    assert r.notes.write_view(61 * MS)["open"] is False


def test_without_a_fresh_stand_the_writer_is_unknown_even_while_beats_arrive(gw):   # 4, 19
    r = Reader()
    gw.begin(10 * MS)
    gw.end(12 * MS)
    r.read(gw.flow(20 * MS))
    for t in range(50, 900, 30):
        gw.beat(t * MS)
        r.read(gw.send(0))
    v = r.notes.write_view(900 * MS)
    assert v["open"] is None and v["stand_age_ms"] == 880 and not r.notes.silent(900 * MS)


def test_a_part_that_was_not_cleared_up_leaves_that_producer_unknown_only(gw):   # 20
    r = Reader()
    gw.begin(10 * MS)
    gw.beat(10 * MS)
    r.read(gw.flow(20 * MS))
    gw.clear = [1, 0]
    gw.beat(60 * MS, lose=True)
    r.read(gw.stand(70 * MS))
    assert r.notes.write_view(71 * MS)["open"] is None and r.notes.beat.t == 60 * MS
    gw.clear = [0, 1]
    gw.beat(90 * MS, lose=True)
    r.read(gw.stand(120 * MS))
    assert r.notes.write_view(121 * MS)["open"] is True and r.notes.beat.t == 60 * MS


def test_only_a_whole_stand_counts(gw):
    r = Reader()
    gw.begin(10 * MS, lose=True)
    a, b = gw.stand(20 * MS), gw.stand(70 * MS)
    r.read(a[:5 * 64] + b[5 * 64:])           # the head of one, the tail of the next
    assert r.notes.stand is None and r.notes.write_view(71 * MS)["open"] is None
    r.read(gw.stand(120 * MS))
    assert r.notes.stand.no == 3 and r.notes.write_view(121 * MS)["open"] is True


def test_no_note_at_all_is_silence_not_an_open_write(gw):   # 3, 17
    r = Reader()
    assert not r.notes.silent(10**12)          # nothing was ever noted
    gw.beat(10 * MS)
    r.read(gw.flow(20 * MS))
    assert not r.notes.silent(310 * MS) and r.notes.silent(311 * MS)
    r.read(gw.stand(200 * MS))                 # the sender goes on, only the beat stopped
    assert not r.notes.silent(350 * MS) and r.notes.silent(351 * MS)


def test_the_last_stand_before_a_stop_is_not_taken_for_fresh_at_the_trigger(gw):   # 3
    """The stand comes up to 50 ms after the last beat: when the beat is 0.3 s
    old the stand is not, and "no open command" would be its old claim."""
    r = Reader()
    gw.begin(5 * MS)
    gw.end(6 * MS)
    gw.beat(10 * MS)
    r.read(gw.send(0) + gw.send(1) + gw.stand(59 * MS))
    assert r.notes.write_view(209 * MS)["open"] is False
    assert r.notes.write_view(210 * MS)["open"] is None and r.notes.silent(311 * MS)


# -- the slow writes ---------------------------------------------------------

def rows(got, tag="write.slow"):
    return [x for x in got if x["tag"] == tag]


def test_a_slow_write_followed_by_a_quick_one_is_named(gw):   # 8
    r = Reader()
    r.read(gw.flow(0))
    gw.begin(1 * MS, "state")
    gw.end(43 * MS)
    gw.begin(44 * MS)
    gw.end(46 * MS)
    r.read(gw.send(1))
    got = rows(r.read(gw.stand(50 * MS)))
    assert [(x["op"], x["ms"], x["complete"], x["unseen"]) for x in got] == [("state", 42.0, True, 0)]


def test_forty_milliseconds_are_no_slow_write(gw):
    r = Reader()
    r.read(gw.flow(0))
    gw.begin(1 * MS)
    gw.end(41 * MS)
    r.read(gw.send(1))
    assert r.read(gw.stand(50 * MS)) == []


def test_an_end_the_sender_had_not_taken_yet_is_not_missing(gw):   # 18
    r = Reader()
    r.read(gw.flow(0))
    gw.begin(1 * MS, "mdi")
    gw.end(43 * MS)
    assert r.read(gw.stand(44 * MS)) == []      # known to the stand, still in the ring
    r.read(gw.send(1))
    got = r.read(gw.stand(94 * MS))
    assert [(x["ms"], x["complete"]) for x in got] == [(42.0, True)]


@pytest.mark.parametrize("where", ["ring", "pipe"])
def test_a_lost_slow_end_is_named_by_the_stand_and_every_no_longer_holds(gw, where):
    r = Reader()
    r.read(gw.flow(0))
    gw.begin(1 * MS, "mdi")
    r.read(gw.send(1))
    gw.end(43 * MS, lose=where == "ring")
    if where == "pipe":
        assert gw.send(1, pipe_full=True) == b""
    got = r.read(gw.stand(50 * MS))
    assert [(x["op"], x["ms"], x["complete"], x["unseen"]) for x in rows(got)] == [("mdi", 42.0, False, 1)]
    assert rows(got, "stall.notes_lost") == [{"tag": "stall.notes_lost", "beats": 0, "writes": 1}]


def test_a_slow_end_named_by_the_stand_is_not_named_again_by_its_record(gw):
    r = Reader()
    r.read(gw.flow(0))
    gw.begin(1 * MS, "auto", lose=True)        # the ring refused the begin, its end is still in it
    gw.end(43 * MS)
    got = rows(r.read(gw.stand(50 * MS)) + r.read(gw.send(1)) + r.read(gw.stand(100 * MS)))
    assert [(x["op"], x["ms"]) for x in got] == [("auto", 42.0)]


def test_an_end_is_paired_with_its_own_begin_not_with_the_newest(gw):   # MT-I249 A
    r = Reader()
    r.read(gw.flow(0))
    gw.begin(1 * MS, "state reset")
    r.read(gw.send(1))
    gw.end(47 * MS)
    gw.begin(48 * MS, "jog")
    got = rows(r.read(gw.flow(50 * MS)) + r.read(gw.stand(100 * MS)))
    assert [(x["call"], x["op"], x["complete"]) for x in got] == [(1, "state reset", True)]


def test_an_end_whose_begin_was_lost_is_nobody_elses(gw):   # MT-I249 B
    r = Reader()
    r.read(gw.flow(0))
    gw.begin(1 * MS, "mdi")
    gw.end(3 * MS)
    r.read(gw.send(1) + gw.stand(50 * MS))
    gw.begin(51 * MS, "abort")
    gw.send(1, pipe_full=True)
    gw.end(94 * MS, outcome=2)
    r.read(gw.send(1))
    assert r.notes.write_view(96 * MS)["last"] == {"op": None, "call": 2, "began_ms_ago": 45, "ended": True,
                                                   "outcome": "raised", "ms": 43.0}
    got = rows(r.read(gw.stand(100 * MS)))       # the stand still knows which one it was
    assert [(x["op"], x["call"], x["complete"]) for x in got] == [(None, 2, True)]


def test_an_end_known_to_a_stand_and_then_lost_in_the_pipe_is_named_once(gw):   # MT-I250 C
    r = Reader()
    r.read(gw.flow(0))
    gw.begin(1 * MS, "abort")
    r.read(gw.send(1))
    gw.end(47 * MS)
    assert r.read(gw.stand(50 * MS)) == []        # still in the ring: its record may come
    gw.send(1, pipe_full=True)
    got = rows(r.read(gw.stand(100 * MS)))
    assert [(x["op"], x["call"], x["complete"], x["unseen"]) for x in got] == [("abort", 1, False, 1)]
    assert r.read(gw.stand(150 * MS)) == []


def _full(gw, first=0):
    if first:
        gw.begin(1 * MS, "mdi")
        gw.end(1 * MS + first)
    for i in range(127 if first else 128):
        gw.begin(46 * MS + 100_000 * i, "jog")
        gw.end(46 * MS + 100_000 * i + 50_000)
    assert len(gw.ring[1]) == 256


def test_a_refused_end_counts_beside_a_ring_that_is_worked_off(gw):   # MT-I250 D
    r = Reader()
    r.read(gw.flow(0))
    _full(gw)
    r.read(gw.stand(60 * MS))
    gw.begin(61 * MS, "state reset", lose=True)
    gw.end(105 * MS, lose=True)
    got = rows(r.read(gw.send(1)) + r.read(gw.stand(110 * MS)))
    assert [(x["op"], x["call"], x["complete"], x["unseen"]) for x in got] == [("state reset", 129, False, 1)]


def test_a_refused_end_hides_no_slow_one_still_in_the_ring(gw):   # MT-I250 I
    r = Reader()
    r.read(gw.flow(0))
    _full(gw, first=44 * MS)
    gw.begin(60 * MS, "abort", lose=True)
    gw.end(104 * MS, lose=True)
    got = rows(r.read(gw.flow(105 * MS)))
    assert [(x["op"], x["call"], x["complete"], x["unseen"]) for x in got] == [("abort", 129, False, 1)]
    got = rows(r.read(gw.stand(155 * MS)))
    assert [(x["op"], x["call"], x["complete"], x["unseen"]) for x in got] == [("mdi", 1, True, 0)]


def test_a_refusal_first_read_after_an_unread_part_is_in_no_section_for_sure(gw):
    r = Reader()
    r.read(gw.flow(0))
    gw.begin(1 * MS, lose=True)
    gw.end(2 * MS, lose=True)
    gw.clear = [1, 0]
    r.read(gw.stand(50 * MS))
    gw.clear = [1, 1]
    gw.begin(51 * MS)
    gw.end(95 * MS)
    r.read(gw.send(1))
    assert [(x["complete"], x["unseen"]) for x in rows(r.read(gw.stand(100 * MS)))] == [(None, None)]
    gw.clear = [1, 0]
    r.read(gw.stand(150 * MS))
    gw.clear = [1, 1]
    gw.begin(151 * MS)
    gw.end(195 * MS)
    r.read(gw.send(1))                            # nothing refused in either section: this one is whole
    assert [(x["complete"], x["unseen"]) for x in rows(r.read(gw.stand(200 * MS)))] == [(True, 0)]


def test_a_successor_names_no_end_of_before_its_time(gw):
    for lose in (True, False):
        gw.begin(1 * MS)
        gw.end(50 * MS, lose=lose)
        gw.send(1)
        r = Reader()
        assert r.read(gw.stand(60 * MS)) + r.read(gw.stand(110 * MS)) == []
    gw.begin(120 * MS, "auto")
    gw.end(170 * MS)                              # still in the ring at its first stand, then lost
    r = Reader()
    assert r.read(gw.stand(175 * MS)) == []
    gw.send(1, pipe_full=True)
    assert [(x["op"], x["complete"], x["unseen"]) for x in rows(r.read(gw.stand(220 * MS)))] == [("auto", False, 1)]


def test_the_names_kept_are_bounded(gw):
    r = Reader()
    for i in range(L.KINDS + 50):
        gw.begin(i * MS)
        gw.end(i * MS + 1)
        r.read(gw.send(1))
    assert len(r.notes._kinds) == L.KINDS and not r.notes._due


def test_lost_ends_are_counted_when_none_was_slow(gw):
    r = Reader()
    r.read(gw.flow(0))
    for t in (1, 3, 5):
        gw.begin(t * MS)
        gw.end((t + 1) * MS)
    gw.send(1, pipe_full=True)
    gw.begin(8 * MS)
    gw.end(9 * MS)
    r.read(gw.send(1))
    got = r.read(gw.stand(50 * MS))
    assert rows(got, "write.unseen") == [{"tag": "write.unseen", "writes": 4, "seen": 1, "unseen": 3}]


def _said(got):
    return [(r["tag"], r["writes"]) for r in got if r["tag"] in ("write.unseen", "write.slow", "stall.notes_lost")]


def test_a_loss_is_said_before_the_write_it_hid(gw):
    """A stand between a lost begin and its lost end: the record is missing
    already, the write is not over — its line is the next stand's."""
    r = Reader()
    r.read(gw.flow(0))
    gw.begin(49 * MS, lose=True)
    assert _said(r.read(gw.stand(50 * MS))) == [("stall.notes_lost", 1)]
    gw.end(51 * MS, lose=True)
    assert _said(r.read(gw.stand(100 * MS))) == [("write.unseen", 1), ("stall.notes_lost", 1)]


def test_a_loss_behind_an_unread_count_is_said_as_records_only(gw):
    """The last stand before the jam met the writer inside a note: how many
    writes went unseen since then is not known, now or later."""
    r = Reader()
    r.read(gw.flow(0))
    gw.clear = [1, 0]
    r.read(gw.stand(50 * MS))
    gw.clear = [1, 1]
    for t in (51, 53, 55):
        gw.begin(t * MS, lose=True)
        gw.end((t + 1) * MS, lose=True)
    assert _said(r.read(gw.stand(100 * MS))) == [("stall.notes_lost", 6)]
    assert _said(r.read(gw.stand(150 * MS))) == []


def test_records_lost_beside_an_unread_count_leave_every_unknown(gw):   # Fable F1
    r = Reader()
    r.read(gw.flow(0))
    for t in (1, 3, 5):
        gw.begin(t * MS, lose=True)
        gw.end((t + 1) * MS, lose=True)
    gw.begin(8 * MS)
    gw.end(60 * MS)
    r.read(gw.send(1))
    gw.clear = [1, 0]                           # the command thread inside a note
    assert [(x["ms"], x["complete"], x["unseen"]) for x in rows(r.read(gw.stand(62 * MS)))] == [(52.0, None, None)]


def test_another_thread_that_writes_leaves_the_writer_unknown(gw):   # Fable F2
    r = Reader()
    gw.foreign = (0, 3)
    got = r.read(gw.flow(10 * MS)) + r.read(gw.flow(60 * MS))
    assert r.notes.write_view(61 * MS)["open"] is None and rows(got, "stall.foreign_note") == []
    gw.foreign = (0, 4)
    assert rows(r.read(gw.flow(110 * MS)), "stall.foreign_note") == [{"tag": "stall.foreign_note", "loop": 0, "writer": 4}]


def test_every_is_not_said_while_another_thread_writes(gw):   # Codex R774 O
    r = Reader()
    r.read(gw.flow(0))
    gw.begin(1 * MS)
    gw.end(56 * MS)
    gw.foreign = (0, 2)
    got = r.read(gw.send(1) + gw.stand(60 * MS))
    assert [(x["complete"], x["unseen"]) for x in rows(got)] == [(None, None)]
    gw.begin(61 * MS)
    gw.end(120 * MS)
    assert [x["complete"] for x in rows(r.read(gw.send(1) + gw.stand(130 * MS)))] == [True]


def test_a_successor_never_claims_a_count_for_what_it_did_not_watch(gw):   # 14
    first = Reader()
    first.read(gw.flow(0))
    gw.begin(1 * MS, "mdi")
    gw.end(43 * MS)
    first.read(gw.send(1))                      # read, then replaced before the output
    second = Reader()
    gw.beat(50 * MS)
    assert second.read(gw.flow(51 * MS)) == []
    assert second.notes.end.dur == 42 * MS and second.notes.write_view(52 * MS)["open"] is False
    gw.begin(60 * MS)
    r2 = second.read(gw.send(1)) + second.read(gw.stand(101 * MS))
    assert r2 == []                             # from its first stand on it is complete
    gw.end(103 * MS)
    second.read(gw.send(1))
    assert [x["complete"] for x in second.read(gw.stand(151 * MS))] == [True]


def test_a_slow_end_before_the_first_stand_is_named_without_every(gw):
    gw.begin(1 * MS)
    gw.end(50 * MS)
    r = Reader()
    r.read(gw.send(1))
    assert [(x["complete"], x["unseen"]) for x in r.read(gw.stand(60 * MS))] == [(None, None)]


# -- the sources and the incident --------------------------------------------

class Watch:
    """50 ms ticks over the two sources; `task` / `beat` move while True."""

    def __init__(self):
        self.task, self.beat = Source("milltask", L.TASK_NS), Source("gateway", L.SILENT_NS)
        self.inc = Incidents([self.task, self.beat])
        self.t = 0
        self.moved = {"milltask": 0, "gateway": 0}
        self.oldest = {}                # of the movements read late: the oldest one's time
        self.out = []

    def run(self, ms, task=True, beat=True, task_ident=1, beat_wanted=True):
        for _ in range(ms // 50):
            self.t += 50 * MS
            for s, on, ident, wanted in ((self.task, task, task_ident, True), (self.beat, beat, 1, beat_wanted)):
                if on is True:
                    self.moved[s.name] = self.t
                s.see(self.t, ident if on is not None else None, None if on is None else self.moved[s.name], wanted, self.oldest.pop(s.name, None))
            self.out += self.inc.tick(self.t)
        return self

    @property
    def tags(self):
        return [(r["tag"], r.get("source")) for r in self.out]


def test_a_second_source_joins_the_incident_and_it_ends_when_both_run():   # 1
    w = Watch().run(1000).run(400, task=False)
    assert w.out == []
    w.run(200, task=False).run(600, task=False, beat=False)
    assert w.tags == [("stall.begin", "milltask"), ("stall.cause_added", "gateway")]
    w.run(900)
    assert len(w.out) == 2
    w.run(200)
    end = w.out[-1]
    assert (end["tag"], end["outcome"]) == ("stall.end", "recovered")
    assert end["causes"] == [{"source": "milltask", "ident": 1, "ended": "runs", "ms": 1250},
                             {"source": "gateway", "ident": 1, "ended": "runs", "ms": 650}]


def test_only_the_gateway_stands():   # 2, 3
    assert Watch().run(500).run(500, beat=False).tags == [("stall.begin", "gateway")]


def test_one_of_two_coming_back_is_no_end():   # 5
    w = Watch().run(500).run(800, task=False, beat=False).run(5000, beat=False)
    assert [t for t, _ in w.tags] == ["stall.begin", "stall.cause_added"]


def test_a_source_that_turns_unreadable_is_closed_as_unresolved():   # 5
    w = Watch().run(500).run(800, task=False, beat=False).run(1500, task=None)
    end = w.out[-1]
    assert end["outcome"] == "partly_unresolved" and [(c["ended"], c["ms"]) for c in end["causes"]] == [("runs", 850), ("unknown", None)]
    assert end["not_counted"] == {"milltask": "unknown"}


def test_nothing_left_to_judge_is_unresolved_never_recovered():
    w = Watch().run(500).run(800, beat=False).run(100, task=None, beat=None)
    assert w.out[-1]["outcome"] == "unresolved"


def test_nothing_left_to_judge_is_unresolved_whatever_returned_before():   # MT-I257 R
    def end(task):
        w = Watch().run(500).run(800, task=False, beat_wanted=False)
        return w.run(500, beat_wanted=False).run(650).run(50, task=task, beat_wanted=False).out[-1]
    for task, outcome, off in ((True, "recovered", {"gateway": "off"}), (None, "unresolved", {"milltask": "unknown", "gateway": "off"})):
        e = end(task)
        assert (e["outcome"], e["not_counted"], lengths(e, "milltask")) == (outcome, off, [("runs", 850)])


def test_a_replaced_milltask_closes_its_series_as_incomplete():   # 6
    w = Watch().run(500).run(800, task=False).run(1500, task_ident=2)
    end = w.out[-1]
    assert end["causes"] == [{"source": "milltask", "ident": 1, "ended": "identity_changed", "ms": None}]
    assert end["outcome"] == "unresolved" and w.task.state == L.RUNS


def test_a_replaced_milltask_stays_in_the_record_when_its_successor_stands_too():   # MT-I252 E
    w = Watch().run(500).run(800, task=False, beat=False)
    w.run(800, task=False, task_ident=2, beat=False).run(1200, task_ident=2)
    end = w.out[-1]
    assert [(c["source"], c["ident"], c["ended"]) for c in end["causes"]] == [
        ("gateway", 1, "runs"), ("milltask", 1, "identity_changed"), ("milltask", 2, "runs")]
    assert end["outcome"] == "partly_unresolved"


def test_a_source_out_of_sight_for_a_while_has_no_length():
    w = Watch().run(500).run(800, task=False, beat=False).run(100, task=None, beat=False).run(1500)
    end = w.out[-1]
    assert {c["source"]: (c["ended"], c["ms"] is None) for c in end["causes"]} == {
        "milltask": ("runs", True), "gateway": ("runs", False)}


def lengths(end, source="gateway"):
    return [(c["ended"], c["ms"]) for c in end["causes"] if c["source"] == source]


def test_two_standstills_of_one_source_are_two_entries():   # MT-I255 L
    w = Watch().run(500).run(800, task=False, beat=False)
    w.run(3000, task=False).run(800, task=False, beat=False).run(1200)
    assert w.tags == [("stall.begin", "gateway"), ("stall.cause_added", "milltask"), ("stall.cause_added", "gateway"), ("stall.end", None)]
    assert lengths(w.out[-1]) == [("runs", 850), ("runs", 850)]
    assert lengths(w.out[-1], "milltask") == [("runs", 4650)] and w.out[-1]["outcome"] == "recovered"


def test_what_a_source_does_later_does_not_rewrite_its_return():   # MT-I255 M
    w = Watch().run(500).run(800, task=False, beat=False)
    w.run(3000, task=False).run(300, task=False, beat_wanted=False).run(1200, beat_wanted=False)
    assert lengths(w.out[-1]) == [("runs", 850)] and w.out[-1]["not_counted"] == {"gateway": "off"}


def test_a_run_shorter_than_a_second_belongs_to_the_standstill():
    w = Watch().run(500).run(800, beat=False).run(600).run(800, beat=False).run(1200)
    assert [t for t, _ in w.tags] == ["stall.begin", "stall.end"] and lengths(w.out[-1]) == [("runs", 2250)]


def test_many_standstills_are_listed_up_to_a_bound_and_counted():
    w = Watch().run(500).run(600, task=False)
    for _ in range(20):
        w.run(400, task=False, beat=False).run(1200, task=False)
    end = w.run(1200).out[-1]
    assert (len(end["causes"]), end["causes_more"]) == (L.CAUSES, 21 - L.CAUSES)


def test_a_new_identity_restarts_the_clock():   # 6
    s = Source("milltask", L.TASK_NS)
    s.see(0, 1, 0)
    s.see(400 * MS, 2, 0)                       # replaced; its last move is the old one's
    assert (s.state, s.changed, s.watched) == (L.RUNS, True, 400 * MS)
    s.see(900 * MS, 2, 0)
    assert s.state == L.RUNS
    s.see(901 * MS, 2, 0)
    assert s.state == L.STANDS


def test_a_heartbeat_wanted_silent_is_no_stall_and_restarts_the_clock():
    w = Watch().run(500).run(3000, beat_wanted=False).run(300, beat=False, beat_wanted=False)
    assert w.out == [] and w.beat.state == L.OFF
    w.run(50, beat=False, beat_wanted=False)    # said too long ago to hold now
    assert w.out == [] and w.beat.state == L.UNKNOWN
    assert w.run(250, beat=False).out == []        # back on: a fresh 300 ms
    assert w.run(200, beat=False).tags == [("stall.begin", "gateway")]


def test_a_source_never_seen_never_stands():
    assert Watch().run(5000, task=None).out == []


def test_the_observers_own_sleep_proves_nothing():   # 7
    w = Watch().run(500)
    w.t += 2000 * MS
    for s in (w.task, w.beat):
        s.own_gap(w.t)
    assert w.run(200, task=False, beat=False).out == []
    assert w.run(1000).out == []


@pytest.mark.parametrize("moved_meanwhile, ms", [(False, 3250), (True, None)])
def test_the_observers_sleep_is_no_return_of_what_stood(moved_meanwhile, ms):   # MT-I256 N
    w = Watch().run(500).run(800, beat=False)
    w.t += 2000 * MS
    if moved_meanwhile:
        w.oldest["gateway"] = w.t - 250 * MS    # it came back, nobody saw when
    for s in (w.task, w.beat):
        s.own_gap(w.t)
    w.run(400, beat=moved_meanwhile)
    assert w.beat.state == (L.RUNS if moved_meanwhile else L.STANDS)
    w.run(1000 if not moved_meanwhile else 600)
    assert [t for t, _ in w.tags] == ["stall.begin"]     # a whole second must be watched
    w.run(100)
    assert lengths(w.out[-1]) == [("runs", ms)]


def test_waking_up_is_no_movement_of_what_stands():   # MT-I256 N, in numbers
    w = Watch().run(500).run(800, task=False)
    w.t += 2000 * MS
    for s in (w.task, w.beat):
        s.own_gap(w.t)
    w.run(400, task=False).run(950)                      # it moves 450 ms after the wake-up
    assert [t for t, _ in w.tags] == ["stall.begin"]
    assert lengths(w.run(100).out[-1], "milltask") == [("runs", 3250)]


def test_a_sleep_within_the_second_after_a_return_leaves_the_length_open():   # Fable, R775 F1
    w = Watch().run(500).run(800, task=False).run(700)
    w.t += 3000 * MS                                     # it may have stopped again: nobody watched
    for x in (w.task, w.beat):
        x.own_gap(w.t)
    w.run(950)
    assert [t for t, _ in w.tags] == ["stall.begin"]
    w.run(150)
    assert lengths(w.out[-1], "milltask") == [("runs", None)] and w.out[-1]["outcome"] == "recovered"


def test_a_standstill_the_observer_slept_into_counts_from_its_last_move():
    w = Watch().run(500).run(100, beat=False)
    w.t += 2000 * MS
    for x in (w.task, w.beat):
        x.own_gap(w.t)
    assert w.run(300, beat=False).out == []              # triggered by what it watches alone
    w.run(100, beat=False).run(1200)
    assert (w.tags[0], w.out[0]["stood_ms"]) == (("stall.begin", "gateway"), 2450)
    assert lengths(w.out[-1]) == [("runs", 2550)]


def test_a_movement_read_late_leaves_the_length_open():   # MT-I258 S, U
    w = Watch().run(500).run(800, beat=False)
    w.oldest["gateway"], w.moved["gateway"] = w.t - 700 * MS, w.t - 350 * MS    # it ran and stands again
    w.run(400, beat=False)
    assert [t for t, _ in w.tags] == ["stall.begin"]
    assert lengths(w.run(1200).out[-1]) == [("runs", None)]


def test_the_oldest_of_the_new_beats(gw):
    r = Reader()
    def beats(*at, lose=()):
        for t in at:
            gw.beat(t * MS, lose=t in lose)
        r.read(gw.flow(at[-1] * MS))
        return r.notes.new_beats()
    assert beats(10, 43) == 10 * MS and r.notes.new_beats() is None
    assert beats(76) == 76 * MS
    assert beats(110, 143, lose=(110,)) == 0                 # one is missing: when is not known
    assert beats(176) == 176 * MS


def test_a_last_movement_nobody_timed_is_not_said_as_known():   # Fable, R776 F1
    s = Source("milltask", L.TASK_NS)
    inc = Incidents([s])
    out = []
    for ms, moved, exact in ((50, 50, True), (3000, 3000, False), (3550, 3000, True), (4000, 4000, True), (4600, 4550, True), (5000, 5000, True)):
        s.see(ms * MS, 1, moved * MS, exact=exact)
        out += inc.tick(ms * MS)
    assert [(r["last_move"], r["stood_ms"]) for r in out if r["tag"] == "stall.begin"] == [(None, 550)]
    assert lengths(out[-1], "milltask") == [("runs", None)]


def test_a_source_back_from_silence_stands_since_its_own_last_beat():   # Fable, R776 F1 G
    w = Watch().run(1000, beat=False, beat_wanted=False)
    w.moved["gateway"] = w.t + 50 * MS
    w.t += 2000 * MS
    w.run(400, beat=False)
    assert (w.out[0]["last_move"], w.out[0]["stood_ms"]) == (1050 * MS, 2350)


def test_a_flood_of_incidents_is_counted_not_recorded():
    w = Watch().run(500)
    for _ in range(3):
        w.run(400, beat=False).run(1500)
    begins = [r for r in w.out if r["tag"] == "stall.begin"]
    assert [(b["recorded"], b["unrecorded"]) for b in begins] == [(True, 0), (False, 1), (False, 2)]
    w.run(30_000).run(400, beat=False)
    assert w.out[-1]["recorded"] is True
