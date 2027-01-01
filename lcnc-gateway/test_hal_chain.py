"""What leaves for the HAL safety chain is decided when it leaves
(hal_chain.py, HalBridge.watchdog_send): never a frame made before what
overtook it, no edge while an order to LinuxCNC is open."""
import ast
import contextlib
import json
import os
import random
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

import hal_bridge
from hal_chain import Frame, HalChain

UP, DOWN = {"heartbeat": True, "connected": True}, {"heartbeat": False, "connected": True}


def leaves(frame, arrived=True):
    try:
        return frame.decide()
    finally:
        frame.over(arrived)


class TestTheFrames(unittest.TestCase):
    def setUp(self):
        self.lives = True
        self.chain = HalChain(lambda: self.lives)

    def test_a_living_screen_is_an_edge_a_beat(self):
        self.assertEqual([leaves(self.chain.beat()) for _ in range(3)], [UP, DOWN, UP])

    def test_the_end_is_one_edge_and_stays_down(self):
        leaves(self.chain.beat())
        self.lives = False
        both = {"heartbeat": False, "connected": False}
        self.assertEqual([leaves(self.chain.end()) for _ in range(2)], [both, both])
        self.lives = True
        self.assertEqual((leaves(self.chain.beat()), leaves(self.chain.last())), (UP, both))

    def test_a_frame_says_what_is_true_when_it_leaves(self):
        """Made before the E-Stop, sent after it."""
        made = [self.chain.beat(), self.chain.now()]
        self.chain.hold()
        self.assertEqual([leaves(f)["connected"] for f in made], [False, False])
        self.assertEqual((self.chain.held, self.chain.connected), (True, False))

    def test_the_reset_against_an_estop_behind_it(self):
        since = [False]
        self.chain.hold()
        pulse = self.chain.pulse(lambda: since[0])
        self.assertEqual(leaves(pulse), {"trip_reset": True})
        self.assertTrue(self.chain.release(lambda: since[0]))
        self.assertEqual(leaves(self.chain.now()), {"connected": True})
        self.chain.hold()
        since[0] = True
        self.assertIsNone(leaves(pulse), "the pulse is no more")
        self.assertFalse(self.chain.release(lambda: since[0]))
        self.assertEqual(leaves(self.chain.now()), {"connected": False})

    def test_the_way_to_linuxcnc_is_lost(self):
        """No edge, no reset, no screen takes the chain up; a new writer
        leaves it held down until the operator's reset."""
        down = {"connected": False}
        for held in (False, True):
            with self.subTest(held=held):
                self.setUp()
                leaves(self.chain.beat())
                if held:
                    self.chain.hold()
                    leaves(self.chain.now())          # it was told: beats went on
                made = [self.chain.beat(), self.chain.now(), self.chain.end(), self.chain.last()]
                self.chain.lose("no answer")
                self.chain.lose("the process ended")
                self.assertEqual(([leaves(f) for f in made], self.chain.lost), ([down] * 4, "no answer"))
                self.assertIsNone(leaves(self.chain.pulse(lambda: False)))
                self.assertTrue(self.chain.release(lambda: False))
                self.assertEqual((leaves(self.chain.now()), leaves(self.chain.beat())), (down, down))
                self.chain.regain()
                self.assertEqual((leaves(self.chain.beat(), None), leaves(self.chain.beat())), (down, down),
                                 "no edge before `connected: false` has arrived")
                self.assertEqual((leaves(self.chain.beat())["connected"], self.chain.held, self.chain.lost),
                                 (False, True, None))
                self.assertTrue(self.chain.release(lambda: False))
                self.assertEqual(leaves(self.chain.now()), {"connected": True})

    def test_a_dead_heartbeat_is_not_taken_up_by_the_reset(self):
        self.lives = False
        self.assertTrue(self.chain.release(lambda: False))
        self.assertEqual(leaves(self.chain.now()), {"connected": False})


class TestAnOpenOrder(unittest.TestCase):
    def setUp(self):
        self.lives = True
        self.chain = HalChain(lambda: self.lives)

    def test_the_heartbeat_is_not_sent_at_all(self):
        leaves(self.chain.beat())
        self.assertTrue(self.chain.opens(0.0))
        self.assertEqual([leaves(self.chain.beat()) for _ in range(3)], [{"connected": True}] * 3)
        self.chain.hold()
        self.assertEqual(leaves(self.chain.beat()), {"connected": False})
        self.lives = False
        self.assertEqual([leaves(self.chain.end()), leaves(self.chain.last())], [{"connected": False}] * 2, "no falling edge")
        self.chain.closes()
        self.assertEqual(leaves(self.chain.end()), {"heartbeat": False, "connected": False})

    def test_the_edge_that_was_due_follows(self):
        self.chain.opens(0.0)
        self.chain.opens(None)
        self.chain.closes()
        self.assertEqual(leaves(self.chain.beat()), {"connected": True}, "the other one is still open")
        self.chain.closes()
        self.assertEqual(leaves(self.chain.beat()), UP)

    def test_a_beat_held_back_is_told_as_the_last_order_closes(self):
        owed = []
        self.chain.tells(lambda: owed.append(1))
        self.chain.opens(0.0)
        self.chain.closes()
        self.assertEqual(owed, [], "no beat was due")
        self.chain.opens(0.0)
        self.chain.opens(None)
        leaves(self.chain.beat())
        leaves(self.chain.beat())
        self.chain.closes()
        self.assertEqual(owed, [], "the other one is still open")
        self.chain.closes()
        self.assertEqual((owed, self.chain.owed), ([1], True))
        self.assertEqual(leaves(self.chain.made_up()), UP)
        self.assertEqual((leaves(self.chain.made_up(), None), self.chain.owed), (None, False), "once")
        self.chain.opens(0.0)
        self.chain.closes()
        self.assertEqual(owed, [1], "paid")
        self.assertEqual(leaves(self.chain.beat()), DOWN, "nothing was sent: the level is still known")

    def test_one_made_up_for_that_is_lost_is_still_owed(self):
        self.chain.opens(0.0)
        leaves(self.chain.beat())
        self.chain.closes()
        self.assertEqual((leaves(self.chain.made_up(), False), self.chain.owed), (UP, True))
        self.assertEqual((leaves(self.chain.beat()), self.chain.owed), (UP, False), "the next beat pays it")

    def test_it_is_decided_as_it_leaves_whether_one_is_still_owed(self):
        """What came between the order's end and the frame is heard: a beat
        that paid it, another order, all that lets the chain down (Codex R916)."""
        for what, owed in (("beat", False), ("order", True), ("held", True), ("lost", True), ("gone", True), ("end", False)):
            with self.subTest(what=what):
                self.setUp()
                leaves(self.chain.beat())
                self.chain.opens(0.0)
                leaves(self.chain.beat())
                self.chain.closes()
                made = self.chain.made_up()
                if what == "beat":
                    self.assertEqual(leaves(self.chain.beat()), DOWN)
                elif what == "order":
                    self.chain.opens(0.0)
                elif what == "held":
                    self.chain.hold()
                    leaves(self.chain.now())
                elif what == "lost":
                    self.chain.lose("no answer")
                elif what == "gone":
                    self.lives = False
                else:
                    leaves(self.chain.end())
                self.assertEqual((leaves(made, None), self.chain.owed), (None, owed))

    def test_a_beat_that_left_meanwhile_is_owed_no_more(self):
        """…nor is one for a chain that is down: nothing to keep up."""
        for what in ("left", "end", "lost", "held"):
            with self.subTest(what=what):
                owed = []
                self.setUp()
                self.chain.tells(lambda: owed.append(1))
                self.chain.opens(0.0)
                leaves(self.chain.beat() if what != "end" else self.chain.end())
                if what == "left":
                    self.chain._open = 0
                    self.assertIn("heartbeat", leaves(self.chain.beat()))
                    self.chain._open = 1
                elif what == "lost":
                    self.chain.lose("no answer")
                elif what == "held":
                    self.chain.hold()
                self.chain.closes()
                self.assertEqual(owed, [])

    def test_who_is_told_is_told_outside_the_small_lock(self):
        free = []
        self.chain.tells(lambda: free.append(self.chain._small.acquire(blocking=False)))
        self.chain.opens(0.0)
        leaves(self.chain.beat())
        self.chain.closes()
        self.assertEqual(free, [True])
        self.chain._small.release()

    def test_an_edge_on_its_way_is_waited_for(self):
        for within, comes, ok in ((1.0, True, True), (0.03, False, False), (0.0, False, False), (None, False, True)):
            with self.subTest(within=within):
                chain = HalChain(lambda: True)
                edge = chain.beat()
                edge.decide()
                if comes:
                    threading.Timer(0.05, edge.over, (True,)).start()
                t0 = time.monotonic()
                self.assertIs(chain.opens(within), ok)
                took = time.monotonic() - t0
                self.assertGreaterEqual(took, 0.045 if comes else within or 0.0)
                self.assertLess(took, 0.9)
                self.assertEqual("heartbeat" not in leaves(chain.beat()), ok, "not opened: edges go on")

    def test_a_beat_without_an_edge_is_nothing_to_wait_for(self):
        self.chain.opens(0.0)
        level = self.chain.beat()
        level.decide()
        self.assertTrue(self.chain.opens(0.0))

    def test_what_is_over_twice_counts_once(self):
        edge = self.chain.beat()
        leaves(edge)
        edge.over(True)
        other = self.chain.beat()
        other.decide()
        self.assertFalse(self.chain.opens(0.0))


class TestWhatArrived(unittest.TestCase):
    """The level is what arrived, not what was decided."""

    def setUp(self):
        self.chain = HalChain(lambda: True)
        leaves(self.chain.beat())                            # the pin is up

    def test_a_beat_cut_off_is_sent_again(self):
        self.assertEqual(leaves(self.chain.beat(), False), DOWN)
        self.assertEqual(leaves(self.chain.beat()), DOWN, "the pin is still up: this one is its edge")

    def test_after_a_broken_stream_the_first_beat_is_up(self):
        """The watchdog lets both pins down with a stream that ends."""
        for beats in (1, 2):
            with self.subTest(beats=beats):
                chain = HalChain(lambda: True)
                for _ in range(beats):
                    leaves(chain.beat())
                leaves(chain.now(), None)
                self.assertEqual([leaves(chain.beat()) for _ in range(2)], [UP, DOWN])

    def test_an_estop_that_was_not_heard_is_said_without_an_edge(self):
        """Every beat says it again — without one until it arrived."""
        low = {"connected": False}
        for lost in (False, None):
            with self.subTest(lost=lost):
                chain = HalChain(lambda: True)
                leaves(chain.beat())
                chain.hold()
                self.assertEqual([leaves(chain.now(), lost), leaves(chain.beat(), lost), leaves(chain.beat())], [low] * 3)
                self.assertEqual([leaves(chain.beat())["connected"] for _ in range(2)], [False, False])
                self.assertIn("heartbeat", leaves(chain.beat()), "heard: the beat goes on")
                self.assertTrue(chain.release(lambda: False))
                chain.hold()
                self.assertEqual(leaves(chain.beat()), low, "the next E-Stop is told anew")

    def test_a_frame_from_before_it_tells_nothing(self):
        """Decided, then the E-Stop, then it arrives: `connected` was up in it."""
        for made in (self.chain.beat(), self.chain.now()):
            with self.subTest(frame=made.name):
                chain, self.chain = self.chain, HalChain(lambda: True)
                self.assertTrue(made.decide()["connected"])
                chain.hold()
                made.over(True)
                self.assertEqual(leaves(chain.beat()), {"connected": False})
                chain.release(lambda: False)
                self.chain = chain

    def test_one_that_was_heard_costs_no_beat(self):
        self.chain.hold()
        leaves(self.chain.now())
        self.assertEqual(leaves(self.chain.beat()), {"heartbeat": False, "connected": False})


class _Pins:
    """The watchdog's pins behind a stream (hal_watchdog.py `_consume_buf`)."""

    def __init__(self, rx):
        self.rx, self.buf, self.heartbeat, self.edges, self.connected = rx, b"", False, 0, False
        rx.setblocking(False)

    def read(self):
        with contextlib.suppress(BlockingIOError):
            while True:
                self.buf += self.rx.recv(65536)
        *lines, self.buf = self.buf.split(b"\n")
        for line in lines:
            with contextlib.suppress(ValueError):
                msg = json.loads(line)
                level = msg.get("heartbeat", self.heartbeat)
                self.edges += level != self.heartbeat
                self.heartbeat, self.connected = level, msg.get("connected", self.connected)
        return self.edges


class TestThePinBehindAFullBuffer(unittest.TestCase):
    """Codex R897 MT-I415: a frame cut off, then an order that opens."""

    def test_no_edge_while_open_and_one_after(self):
        for fill in (b" ", b"x"):
            chain = HalChain(lambda: True)
            b = hal_bridge.HalBridge(set_phase=lambda _s: None)
            tx, rx = socket.socketpair()
            with self.subTest(fill=fill), tx, rx:
                tx.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
                tx.settimeout(hal_bridge._WD_IO_TIMEOUT)
                b._wd_sock, b._wd_state = tx, "admitted"
                pins = _Pins(rx)
                for n in (1, 2, 3):
                    self.assertIs(b.watchdog_send(chain.beat()), True)
                    self.assertEqual(pins.read(), n)
                tx.setblocking(False)
                with contextlib.suppress(BlockingIOError):
                    while True:
                        tx.send(fill * 1024)
                tx.settimeout(hal_bridge._WD_IO_TIMEOUT)
                self.assertIsNone(b.watchdog_send(chain.beat()))
                self.assertTrue(b._wd_frame_open)
                self.assertTrue(chain.opens(0.0))
                chain.hold()
                self.assertEqual((pins.read(), pins.connected), (3, True))
                for _ in range(3):
                    self.assertIs(b.watchdog_send(chain.beat()), True)
                self.assertEqual((pins.read(), pins.connected), (3, False), "the E-Stop arrives, no edge")
                chain.closes()
                self.assertIs(b.watchdog_send(chain.beat()), True)
                self.assertEqual(pins.read(), 4, "the first beat after it is one")


class _Watchdog:
    """The other end of the stream."""

    def __init__(self, test, admit=True):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "wd")
        self.srv = socket.socket(socket.AF_UNIX)
        self.srv.bind(self.path)
        self.srv.listen()
        self.got, self.ends = [], []
        self.streams = []                    # what came, by the stream it came on
        self.reads = threading.Event()
        self.reads.set()
        threading.Thread(target=self.run, args=(admit,), daemon=True).start()
        test.addCleanup(self.close)

    def run(self, admit):
        with contextlib.suppress(OSError):
            while True:
                s, _ = self.srv.accept()
                self.ends.append(s)
                self.streams.append([])
                f = s.makefile("rb")
                with contextlib.suppress(OSError):       # one that is gone again: the next one is accepted
                    f.readline()
                    if admit:
                        s.sendall(b'{"type": "welcome"}\n')
                threading.Thread(target=self.read, args=(f, self.streams[-1]), daemon=True).start()

    def read(self, f, mine):
        with contextlib.suppress(OSError, ValueError):
            for line in f:
                self.reads.wait()
                self.got.append(json.loads(line))
                mine.append(self.got[-1])

    def close(self):
        self.reads.set()
        for s in (self.srv, *self.ends):
            s.close()
        os.unlink(self.path)
        os.rmdir(self.dir)

    def bridge(self):
        return hal_bridge.HalBridge(set_phase=lambda _s: None, watchdog_path=self.path, hello=lambda: {"instance": [1, 2]})


class TestTheBridgesTurn(unittest.TestCase):
    def test_it_is_asked_after_the_connection_and_right_before_the_frame(self):
        wd = _Watchdog(self)
        b = wd.bridge()
        seen = []
        f = Frame("x", lambda: (seen.append((b.watchdog_connected, b._wd_lock._is_owned())), {"n": 1})[1],
                  lambda arrived: seen.append(arrived))
        self.assertIn(b.watchdog_send(f), (True, None))
        self.assertEqual(seen, [(True, True), True])

    def test_without_a_stream_nothing_is_decided(self):
        b = hal_bridge.HalBridge(set_phase=lambda _s: None, watchdog_path="/nonexistent/wd", hello=lambda: {"instance": [1, 2]})
        chain = HalChain(lambda: True)
        self.assertIs(b.watchdog_send(chain.beat()), False)
        self.assertEqual(leaves(chain.beat()), UP, "the lost beat turned no level")
        chain = HalChain(lambda: True)
        with mock_busy(b):
            self.assertIs(b.watchdog_send(chain.beat()), False)
        self.assertEqual(leaves(chain.beat()), UP)

    def test_one_that_is_no_more_is_not_sent(self):
        wd = _Watchdog(self)
        b = wd.bridge()
        chain = HalChain(lambda: True)
        self.assertIs(b.watchdog_send(chain.pulse(lambda: True)), False)
        b.watchdog_send({"last": 1})
        end = time.monotonic() + 2
        while not wd.got and time.monotonic() < end:
            time.sleep(0.005)
        self.assertEqual(wd.got, [{"last": 1}])

    def test_a_send_that_fails_ends_its_edge(self):
        wd = _Watchdog(self)
        b = wd.bridge()
        chain = HalChain(lambda: True)
        b.watchdog_send(chain.beat())
        b._wd_sock.close()                                # the frame meets a dead socket
        self.assertIs(b.watchdog_send(chain.beat()), False)
        self.assertTrue(chain.opens(0.0))
        chain.closes()
        for beats in (0, 1):                              # whichever way the pin stood when it broke
            for _ in range(beats):
                b.watchdog_send(chain.beat())
            if beats:                                     # the watchdog has taken the stream by then
                b._wd_sock.close()
                self.assertIs(b.watchdog_send(chain.beat()), False)
            b.watchdog_send({"first": beats})
            b.watchdog_send(chain.beat())
            end = time.monotonic() + 2
            while wd.streams[-1:] != (want := [[{"first": beats}, UP]]) and time.monotonic() < end:
                time.sleep(0.005)
            self.assertEqual(wd.streams[-1:], want)

        def broken():
            raise RuntimeError("planted")
        heard = []
        with self.assertRaises(RuntimeError):
            b.watchdog_send(Frame("x", broken, heard.append))
        self.assertEqual(heard, [None])
        self.assertTrue(b._wd_lock.acquire(blocking=False), "the stream was let go")
        b._wd_lock.release()

    def test_edges_against_open_orders_and_an_estop(self):
        """Two senders of edges, orders that open and close, one E-Stop: no
        edge is sent inside an open order, nothing raises the pin again."""
        b = hal_bridge.HalBridge(set_phase=lambda _s: None, watchdog_path="/nonexistent/wd")
        frames, level = [], [False]
        rnd = random.Random(7)

        def sink(what):
            msg = what.decide()
            time.sleep(rnd.random() * 2e-4)
            frames.append((time.monotonic(), msg))
            return True
        b._watchdog_send_locked, b._wd_sock = sink, object()
        chain, stop = HalChain(lambda: True), threading.Event()

        def beats():
            while not stop.is_set():
                b.watchdog_send(chain.beat())
        senders = [threading.Thread(target=beats) for _ in range(2)]
        for t in senders:
            t.start()
        spans = []
        end = time.monotonic() + 1.0
        while time.monotonic() < end:
            self.assertTrue(chain.opens(1.0))
            t0 = time.monotonic()
            time.sleep(rnd.random() * 1e-3)
            spans.append((t0, time.monotonic()))
            chain.closes()
            time.sleep(rnd.random() * 1e-3)
        chain.hold()
        b.watchdog_send(chain.now())
        down = time.monotonic()
        time.sleep(0.02)
        stop.set()
        for t in senders:
            t.join()
        edges = []
        for t, m in frames:
            if m.get("heartbeat", level[0]) != level[0]:
                level[0] = m["heartbeat"]
                edges.append(t)
        self.assertGreater(len(edges), 50)
        self.assertGreater(len(spans), 50)
        self.assertEqual([t for t in edges if any(a < t < z for a, z in spans)], [])
        self.assertEqual([m for t, m in frames if t > down and m["connected"]], [])


@contextlib.contextmanager
def mock_busy(b):
    """Another sender has the stream for longer than a send waits."""
    has, go = threading.Event(), threading.Event()

    def hold():
        with b._wd_lock:
            has.set()
            go.wait(5)
    t = threading.Thread(target=hold)
    t.start()
    has.wait(5)
    try:
        yield
    finally:
        go.set()
        t.join()


class TestTheOnePlace(unittest.TestCase):
    PINS = {"heartbeat", "connected", "trip_reset"}

    def test_no_frame_for_the_chain_is_made_elsewhere(self):
        here = Path(__file__).resolve().parent
        found = {}
        for p in sorted(here.glob("*.py")):
            if p.name.startswith(("test_", "fake_")) or p.name in ("hal_watchdog.py", "link_fixture.py"):
                continue
            for n in ast.walk(ast.parse(p.read_text())):
                if isinstance(n, ast.Dict):
                    keys = {k.value for k in n.keys if isinstance(k, ast.Constant)} & self.PINS
                    if keys:
                        found.setdefault(p.name, []).append(sorted(keys))
        chain = found.pop("hal_chain.py")
        self.assertEqual(sorted(chain), [["connected"], ["connected"], ["heartbeat"], ["trip_reset"]])
        self.assertEqual({f: k for f, k in found.items() if f != "gateway.py" and f != "hal_bridge.py"}, {})
        self.assertEqual([k for f in ("gateway.py", "hal_bridge.py") for k in found.get(f, [])], [])

    def test_and_a_frame_is_asked_by_the_bridge_alone(self):
        """Asked elsewhere its edge would be on its way for ever."""
        here = Path(__file__).resolve().parent
        asks = [(p.name, ast.unparse(n)) for p in sorted(here.glob("*.py")) if not p.name.startswith("test_")
                for n in ast.walk(ast.parse(p.read_text())) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr in ("decide", "over") and ast.unparse(n.func.value) in ("what", "msg", "frame")]
        self.assertEqual(sorted(asks), [("hal_bridge.py", "msg.over(arrived)"), ("hal_bridge.py", "what.decide()"),
                                ("link_fixture.py", "what.decide()"), ("link_fixture.py", "what.over(True)")])


if __name__ == "__main__":
    unittest.main()
