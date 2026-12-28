"""3b-2 C: run from line's spindle does not run on alone — through BOTH real
paths (the handler's direct start and the background sequence), the real write
thread and the real stop lane, asserting what reaches the fake controller. The
rules themselves: test_rfl_spindle.py.

    ended between the spindle and AUTO, whatever ended it  -> ONE spindle stop
    not provably ours (ran before, taken over, unclear)    -> no stop, said
    nothing went out                                       -> no stop, not said
    the program took it                                    -> no stop, not said
"""
import asyncio
import math
import threading
import time
import unittest
from unittest import mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()   # MUST precede `import gateway`
import command_lock  # noqa: E402
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_start  # noqa: E402
import gw_lane  # noqa: E402
import gateway_source  # noqa: E402
import rfl_spindle  # noqa: E402
import test_start_coord as start  # noqa: E402
import test_write_right as wire  # noqa: E402
from coord_fixture import with_poller  # noqa: E402
from reader_fixture import ReaderStandIn  # noqa: E402
import link_fixture  # noqa: E402
from link_fixture import FakeConnection, swap_connection, work_frame  # noqa: E402
from test_command_dispatch import _payload  # noqa: E402
import ws_fanout  # noqa: E402

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest

FWD, OFF = linuxcnc.SPINDLE_FORWARD, linuxcnc.SPINDLE_OFF
STANDS = ({"enabled": False, "direction": 0, "speed": 0.0},)
RUNS = ({"enabled": True, "direction": 1, "speed": 1000.0},)


# the product's own admission of a start; the fixture below replaces it
START_ADMISSION = {name: getattr(link_fixture.home(name), name) for name in ("_start_admit", "_program_start_refusal")}


class _Spin(start._StartCoord):
    GRACE = 0.15

    def setUp(self):
        super().setUp()
        self.st, self.cmd = self.conn.stat, self.ctl.conn.cmd
        self.st.spindle, self.st.task_mode, self.st.state = STANDS, linuxcnc.MODE_MANUAL, linuxcnc.RCS_DONE
        self.sent = []                       # spindle directions, "auto", MDI lines
        self.st.joint = tuple({"homing": 0} for _ in range(9))
        self.st.inpos, self.st.current_vel = True, 0.0
        work_frame(self.st)
        self.obeys = True                    # the spindle does as told, at once
        self.at_spindle = lambda: None       # after the start's effect, in its write's thread
        self.at_auto = lambda: None
        real_spindle, real_auto, real_mdi = self.cmd.spindle, self.cmd.auto, self.cmd.mdi

        def spindle(direction, *a):
            self.sent.append(direction)
            real_spindle(direction, *a)
            if self.obeys:
                self.st.spindle = STANDS if direction == OFF else RUNS
            if direction != OFF:
                self.at_spindle()

        def auto(*a):
            self.at_auto()
            self.sent.append("auto")
            real_auto(*a)
            self.st.task_mode, self.st.interp_state = linuxcnc.MODE_AUTO, linuxcnc.INTERP_READING

        def mdi(line):
            self.sent.append(line)
            real_mdi(line)
        self.cmd.spindle, self.cmd.auto, self.cmd.mdi = spindle, auto, mdi
        self.book = gw_lane.SpindleBook()
        for target, name, value in ((gw_lane, "_rfl_spindles", self.book), (gateway, "_stop_lane", gateway._StopLaneState()),
                                    (rfl_spindle, "GRACE_S", self.GRACE), (gw_start, "_rfl_status", None),
                                    (gw_state, "_shared_status", _payload(task_mode=linuxcnc.MODE_MANUAL))):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    # ---- the two ways ----
    WAYS = ("direct", "sequence")

    def prepare(self, way):
        if way == "sequence":
            return lambda: gateway._rfl_sequence(2, 0, False, "forward", 1000)
        msg = self.start("rfl", spindle_dir="forward", spindle_speed=1000)
        ask = self.send(msg)["ask"]
        msg = {**msg, "consent": {"ask_id": ask["ask_id"], "kind": "unchecked"}}
        return lambda: gateway.handle_command(msg, True, self.key)

    def poll(self):
        """One cycle of the status poller, as far as it concerns the spindle."""
        gw_state._status_runtime.on_poll(gw_link.link().status)
        gateway._rfl_spindle_tick()

    async def polls(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.poll()
            await asyncio.sleep(0.01)

    def go(self, way, then=None, after=0.1):
        """The run from line by `way`, then `then(its task)`, then the poller
        for `after` seconds. What the way answered (None: cancelled)."""
        begin = self.prepare(way)
        self.sent.clear()
        gw_state._shared_status = _payload(task_mode=linuxcnc.MODE_MANUAL)

        async def body():
            task = asyncio.ensure_future(begin())
            if then is not None:
                await then(task)
            r = None
            try:
                r = await task
            except asyncio.CancelledError:
                pass
            await self.polls(after)
            return dict(gw_start._rfl_status) if way == "sequence" else r
        return start._run(with_poller(self.ctl, body()))

    def each(self):
        for way in self.WAYS:
            with self.subTest(way=way):
                self.tearDown()
                self.doCleanups()
                self.setUp()
                yield way

    def offs(self):
        return self.sent.count(OFF)

    def refuse_auto(self):
        """What comes up behind the spindle start refuses the switch to AUTO."""
        self.at_spindle = lambda: setattr(self.st, "paused", True) or self.closed.append(1)
        self.closed = []
        p = mock.patch.object(gw_lane, "set_mode", self._mode_refuses(gw_lane.set_mode))
        p.start()
        self.addCleanup(p.stop)

    def _mode_refuses(self, real):
        async def set_mode(mode, *a, **k):
            if mode == linuxcnc.MODE_AUTO:
                raise gw_state._WriteRefused("no start now")
            return await real(mode, *a, **k)
        return set_mode


class TestEndedBetween(_Spin):
    def test_a_refusal_behind_the_spindle_stops_it_once(self):
        for way in self.each():
            self.refuse_auto()
            self.go(way)
            self.assertEqual(self.sent, [FWD, OFF])
            self.assertFalse(self.book.watching(self.link.seq), "the stop was seen")
            self.assertIsNone(self.book.shown())

    def test_a_pause_leaves_it_to_the_one_who_took_it(self):
        """The pause flag up refuses the start, not this stop — that another
        write took the spindle meanwhile does (Codex R840 MT-I348)."""
        for way in self.each():
            self.refuse_auto()
            pause = self.at_spindle
            self.at_spindle = lambda pause=pause: pause() or self.book.takeover(self.link.seq)
            self.go(way)
            self.assertTrue(self.st.paused)
            self.assertEqual(self.sent, [FWD])

    def test_a_disarm_at_the_auto_write(self):
        # nothing of this client's goes out any more — the stop is no such write
        def refusal(call=(), job=None):
            return "Not armed" if call[:1] == ("auto",) or call[:2] == ("spindle", OFF) else None
        for way in self.each():
            with mock.patch.object(gw_state, "_write_refusal", refusal):
                self.go(way)
            self.assertEqual(self.sent, [FWD, OFF])

    def test_the_start_looks_itself_and_needs_no_poll(self):
        for way in self.each():
            self.refuse_auto()
            with mock.patch.object(self, "poll", lambda: None):
                self.go(way)
            self.assertEqual(self.sent, [FWD, OFF])

    def test_the_start_question_comes_before_the_spindle(self):
        # a program changed since the entry must ask: nothing turns
        begin = self.prepare("direct")
        self.sent.clear()
        real = gw_start._start_before_spindle

        async def late(sctx, stopped):
            sctx.proof = None
            await real(sctx, stopped)

        async def body():
            return await begin()
        with mock.patch.object(gw_start, "_start_before_spindle", late):
            r = start._run(with_poller(self.ctl, body()))
        self.assertEqual((r["ok"], r["ask"]["at"]), (False, "spindle"))
        self.assertEqual(self.sent, [])

    def test_the_class_closed_before_the_spindle_starts_nothing(self):
        for way in self.each():
            with mock.patch.object(gw_state, "_write_refusal",
                                   lambda call=(), job=None: "Not armed" if call[:1] == ("spindle",) else None):
                self.go(way)
            self.assertEqual(self.sent, [])
            self.assertFalse(self.book.watching(self.link.seq))

    def test_the_class_is_asked_at_every_write_of_the_step(self):
        # closed from the n-th write on: nothing from there goes out, and a
        # spindle that went out before it is stopped
        for n, sent in ((0, []), (1, ["mode"]), (2, ["mode", FWD, OFF]), (3, ["mode", FWD, "mode", OFF])):
            with self.subTest(closed_at=n):
                self.tearDown()
                self.doCleanups()
                self.setUp()
                self.st.task_mode = linuxcnc.MODE_MDI
                mode = self.cmd.mode
                self.cmd.mode = lambda m: (self.sent.append("mode"), mode(m), setattr(self.st, "task_mode", m))[1]
                self.sent.clear()

                def admit():
                    return "closed" if len([x for x in self.sent if x != OFF]) >= n else None

                async def body():
                    async with gw_link._get_cmd_lock():
                        with self.assertRaises(gw_state._WriteRefused):
                            await gateway._rfl_start_run(2, "forward", 1000, admit, None)
                    await self.polls(0.1)
                start._run(with_poller(self.ctl, body()))
                self.assertEqual(self.sent, sent)

    def test_a_cancel_while_the_spindle_starts(self):
        for way in self.each():
            in_wait, waiting = threading.Event(), {"on": True}

            def wait_complete(_t=None):
                in_wait.set()
                time.sleep(0.01)
                return -1 if waiting["on"] else linuxcnc.RCS_DONE
            self.cmd.wait_complete = wait_complete

            async def cancel(task):
                await asyncio.to_thread(in_wait.wait, 3)
                task.cancel()
                task.cancel()
            self.go(way, cancel)
            waiting["on"] = False
            self.assertEqual(self.sent, [FWD, OFF], "exactly once, no program")

    def test_a_spindle_seen_only_later_is_stopped_then(self):
        # MT716-03: the first image after the echo still shows it off
        for way in self.each():
            self.obeys = False
            self.refuse_auto()
            begin = self.prepare(way)
            self.sent.clear()
            gw_state._shared_status = _payload(task_mode=linuxcnc.MODE_MANUAL)

            async def body():
                try:
                    await begin()
                except gw_state._WriteRefused:
                    pass
                self.poll()
                await asyncio.sleep(0.02)
                self.assertEqual(self.sent, [FWD], "an off never seen on ends and stops nothing")
                self.assertTrue(self.book.watching(self.link.seq))
                self.st.spindle = RUNS
                self.poll()
                await self.settled(lambda: self.offs() == 1)
                self.poll()
                self.assertTrue(self.book.watching(self.link.seq), "the write alone ends nothing")
                self.st.spindle = STANDS
                self.poll()
                self.assertFalse(self.book.watching(self.link.seq))
                await self.polls(self.GRACE)
            start._run(with_poller(self.ctl, body()))
            self.assertEqual(self.offs(), 1)

    async def settled(self, until):
        end = time.monotonic() + 3
        while not until():
            if time.monotonic() > end:
                self.fail("not reached")
            await asyncio.sleep(0.005)


class TestNotProvablyOurs(_Spin):
    def open_and_said(self, offs=0):
        self.assertEqual(self.offs(), offs)
        self.assertEqual(self.book.shown(), {"direction": 1, "speed": 1000})

    def test_it_ran_before(self):
        for way in self.each():
            self.st.spindle = RUNS
            self.refuse_auto()
            self.go(way, after=2 * self.GRACE)
            self.open_and_said()

    def test_never_seen_running(self):
        for way in self.each():
            self.obeys = False
            self.refuse_auto()
            self.go(way, after=2 * self.GRACE)
            self.open_and_said()
            self.st.enabled = False            # the power's fall, the spindle off with it
            self.poll_alone()
            self.assertIsNone(self.book.shown())

    def poll_alone(self):
        gw_state._status_runtime.on_poll(gw_link.link().status)

    def test_the_power_and_the_spindle_of_two_polls_end_nothing(self):
        """Codex R760 MT-I230: the event loop polls the shared status between
        two fields of the look. The power falls with the spindle still
        reported on (backward: never seen as asked), the next poll says off."""
        def frame(power, direction):
            self.st.enabled = power
            self.st.spindle = STANDS if direction == OFF else ({**RUNS[0], "direction": direction},)

        for at in ("enabled", "spindle"):
            for power in (False, True):          # … the power back on by then
                with self.subTest(at=at, power=power):
                    self.obeys = False
                    self.refuse_auto()
                    self.go("direct", after=2 * self.GRACE)
                    self.open_and_said()
                    frame(True, -FWD)
                    self.poll_alone()
                    frame(False, -FWD)
                    look, polled = gateway._spindle_image, []

                    class Read:
                        def __init__(self, channel):
                            self.channel = channel

                        def __getattr__(self, name):
                            before = getattr(self.channel, name) if name == "enabled" else None
                            if name == at and not polled:
                                polled.append(at)
                                frame(power, OFF)
                                gw_link.link().status.poll()
                            return before if name == "enabled" else getattr(self.channel, name)
                    with mock.patch.object(gateway, "_spindle_image", lambda st, *a: look(Read(st), *a)):
                        self.poll_alone()
                    self.assertEqual(polled, [at])
                    self.poll_alone()
                    self.assertIsNotNone(self.book.shown())
                    self.tearDown()
                    self.doCleanups()
                    self.setUp()

    def taken_by(self, command):
        """The start is given up while another screen's command holds the lock
        and goes out before the stop: the spindle is that command's."""
        for way in self.each():
            self.refuse_auto()
            real = gateway._rfl_spindle_off

            async def later(rec):
                async with gw_link._get_cmd_lock():
                    await gw_lane._cmd_blocking(gw_link.link(), command(), wait=None)
                return await real(rec)
            with mock.patch.object(gateway, "_rfl_spindle_off", later), \
                    mock.patch.object(gw_lane, "_rest_refusal", lambda *a, **k: None):
                self.go(way, after=2 * self.GRACE)
            self.open_and_said()

    def test_another_screens_spindle_start_in_the_same_direction(self):
        self.taken_by(lambda: gw_link.op(linuxcnc.command.spindle, FWD, 1000))

    def test_another_screens_mdi_line(self):
        self.taken_by(lambda: gw_link.op(linuxcnc.command.mdi, "M3 S1000"))

    def test_the_gateways_own_skip_flag_clear_takes_nothing(self):
        may = gw_lane._may_take_spindle
        for command, kind, takes in ((gw_link.op(linuxcnc.command.mdi, "#3116=0"), "mdi", False),
                                     (gw_link.op(linuxcnc.command.mdi, "#3116=5"), "mdi", True),
                                     (gw_link.op(linuxcnc.command.mdi, "M3 S1000"), "mdi", True),
                                     (gw_link.op(linuxcnc.command.auto, linuxcnc.AUTO_RESUME), "auto", True),
                                     (gw_link.op(linuxcnc.command.auto, linuxcnc.AUTO_PAUSE), None, False),
                                     (gw_link.op(linuxcnc.command.spindle, OFF), None, True),
                                     (gw_link.op(linuxcnc.command.mode, linuxcnc.MODE_AUTO), None, False)):
            with self.subTest(command.name, args=command.args):
                self.assertEqual(may(command, kind, None), takes)

    def test_the_connection_replaced(self):
        for way in self.each():
            self.refuse_auto()
            real = gateway._rfl_spindle_off
            other = FakeConnection()

            async def later(rec):
                swap_connection(other)
                return await real(rec)
            with mock.patch.object(gateway, "_rfl_spindle_off", later):
                self.go(way, after=2 * self.GRACE)
            self.open_and_said()

    def test_the_program_start_unclear(self):
        for way in self.each():
            def broken():
                raise RuntimeError("the call did not come back")
            self.at_auto = broken
            self.go(way, after=2 * self.GRACE)
            self.assertNotIn("auto", self.sent)
            self.open_and_said()

    def test_the_spindle_start_unclear(self):
        for way in self.each():
            def broken():
                raise RuntimeError("the call did not come back")
            self.at_spindle = broken
            self.go(way, after=2 * self.GRACE)
            self.assertNotIn("auto", self.sent)
            self.open_and_said()

    def test_the_stop_fails(self):
        for way in self.each():
            self.refuse_auto()
            real = self.cmd.spindle

            def spindle(direction, *a):
                if direction == OFF:
                    self.sent.append(OFF)
                    raise RuntimeError("no")
                real(direction, *a)
            self.cmd.spindle = spindle
            self.go(way, after=2 * self.GRACE)
            self.open_and_said(offs=1)
            self.assertFalse(self.book.stopping())

    def test_the_stops_class_closed(self):
        for way in self.each():
            self.refuse_auto()
            self.at_spindle = lambda: setattr(self.st, "interp_state", linuxcnc.INTERP_READING)
            self.go(way, after=2 * self.GRACE)
            self.open_and_said()


class TestTheStartsOwnAnswer(_Spin):
    """Codex R757 MT-I220: no program without its spindle's completion."""

    def answers(self, rc, then=None):
        """LinuxCNC's answer to the spindle start alone; -1: none in time."""
        real, said = self.cmd.wait_complete, []

        def wait(seconds):
            if self.sent and self.sent[-1] == FWD and (rc == -1 or not said):
                said.append(rc)
                if rc == -1:
                    time.sleep(seconds)
                return rc
            return real(seconds)
        self.cmd.wait_complete = wait

    def why(self, r):
        return r["error"]

    def test_an_error_starts_no_program_though_done_follows(self):
        for way in self.each():
            self.answers(linuxcnc.RCS_ERROR)
            r = self.go(way)
            self.assertEqual((r["ok"], self.why(r)), (False, gateway.RFL_SPINDLE_FAILED))
            self.assertEqual(self.sent, [FWD, OFF], "it runs all the same: ours to stop")
            self.assertIsNone(self.book.shown())

    def test_an_error_and_no_spindle_is_said_too(self):
        """Codex R758 MT-I224: neither the ERROR nor an off seen later proves
        that nothing comes — task echoes over an old spindle field."""
        for way in self.each():
            self.obeys = False
            self.answers(linuxcnc.RCS_ERROR)
            r = self.go(way, after=3 * self.GRACE)
            self.assertEqual((r["ok"], self.sent), (False, [FWD]))
            self.assertIsNotNone(self.book.shown())
            self.assertTrue(self.book.watching(self.link.seq))

    def test_no_answer_in_time_starts_no_program(self):
        for runs in (True, False):
            for way in self.each():
                self.obeys = runs
                self.answers(-1)
                with mock.patch.object(gateway, "_RFL_SPINDLE_WAIT_S", 0.1):
                    r = self.go(way, after=2 * self.GRACE)
                self.assertEqual((r["ok"], self.why(r)), (False, gateway.RFL_SPINDLE_OPEN))
                self.assertEqual(self.sent, [FWD, OFF] if runs else [FWD])
                self.assertEqual(self.book.shown() is None, runs, "it may still come: said")

    def test_a_spindle_stop_meanwhile_waits_for_no_answer(self):
        """The stop needs the lock the start holds: the wait ends for it, and
        no program starts past it — answered or not."""
        for rc in (-1, linuxcnc.RCS_DONE):
            for way in self.each():
                self.answers(rc)
                box = {}

                async def stop(_task):
                    loop = asyncio.get_running_loop()
                    came = asyncio.Event()
                    if rc == linuxcnc.RCS_DONE:      # in line before the start's thread answers
                        self.at_spindle = lambda: (loop.call_soon_threadsafe(came.set), time.sleep(0.1))
                    else:
                        self.at_spindle = lambda: loop.call_soon_threadsafe(came.set)
                    await came.wait()
                    t0 = time.monotonic()
                    box["r"] = await gateway.handle_command({"cmd": "spindle_stop"}, True, self.key)
                    box["took"] = time.monotonic() - t0
                with mock.patch.object(gateway, "_RFL_SPINDLE_WAIT_S", 5.0):
                    r = self.go(way, then=stop, after=2 * self.GRACE)
                self.assertTrue(box["r"]["ok"], box)
                self.assertLess(box["took"], 1.0)
                self.assertEqual((r["ok"], self.why(r)), (False, gw_state.STOP_CAME_BEHIND))
                self.assertNotIn("auto", self.sent)
                self.assertEqual(self.st.spindle, STANDS)
                self.assertIsNone(self.book.shown())

    def test_a_stop_of_its_own_page_meanwhile_too(self):
        """It stands in the page's queue, behind the start itself, and in no
        line at the lock: told by its receipt — beside what stands there. One sent before the start ends
        nothing; one that comes before the spindle leaves it standing. In the
        background the page's worker is free, and what it stops comes to the
        lock by itself: a key it lets go ends no run there."""
        for stop_at, way, sent in (("while it waits", "direct", [FWD, OFF]), ("before the spindle", "direct", []),
                                   ("another screen's, in line", "direct", [FWD, OFF]),
                                   ("before the start", "direct", [FWD, "auto"]),
                                   ("while it waits", "sequence", [FWD, "auto"])):
            with self.subTest(stop_at, way=way):
                self.tearDown()
                self.doCleanups()
                self.setUp()
                page = ws_fanout.ClientState(ip="", ws=mock.Mock())
                page.armed, page.armed_link = True, gw_link.link()

                def stop():
                    page.stop_came = gw_state._arrivals.next()
                line = []
                if stop_at in ("while it waits", "another screen's, in line"):
                    self.at_spindle = stop if stop_at == "while it waits" else lambda: line.append(1)
                    if way == "direct":
                        self.answers(-1)
                real, before = gateway._rfl_start_run, gw_start._start_before_spindle

                async def of_the_page(*a, **kw):
                    if stop_at == "before the start":
                        stop()
                    gw_state._write_right.set(gateway._receipt_right(page))
                    return await real(*a, **kw)

                async def asks(*a):
                    if stop_at == "before the spindle":
                        stop()
                    return await before(*a)
                t0 = time.monotonic()
                with mock.patch.object(gateway, "_RFL_SPINDLE_WAIT_S", 5.0), \
                        mock.patch.object(command_lock.CommandLock, "stop_waits", lambda _lock: bool(line)), \
                        mock.patch.object(gw_start, "_start_before_spindle", asks), \
                        mock.patch.object(gateway, "_rfl_start_run", of_the_page):
                    r = self.go(way, after=2 * self.GRACE)
                self.assertLess(time.monotonic() - t0, 3.0)
                self.assertEqual(self.sent, sent, r)
                if "auto" not in sent:
                    self.assertEqual((r["ok"], self.why(r)), (False, gw_state.STOP_CAME_BEHIND))


class TestNothingToSay(_Spin):
    def test_the_program_takes_it(self):
        for way in self.each():
            self.go(way, after=2 * self.GRACE)
            self.assertEqual(self.sent, [FWD, "auto"])
            self.assertFalse(self.book.watching(self.link.seq))

    def test_the_binding_sent_nothing(self):
        # the call came back, the number unchanged (_NotSent)
        for way in self.each():
            def spindle(direction, *a):
                self.sent.append(direction)
            self.cmd.spindle = spindle
            self.go(way, after=2 * self.GRACE)
            self.assertEqual(self.sent, [FWD])
            self.assertFalse(self.book.watching(self.link.seq))
            self.assertIsNone(self.book.shown())

    def test_a_program_start_that_sent_nothing_stops_the_spindle(self):
        for way in self.each():
            def auto(*a):
                self.sent.append("auto")
            self.cmd.auto = auto
            self.go(way)
            self.assertEqual(self.sent, [FWD, "auto", OFF])

    def test_an_abort_that_stopped_it_leaves_no_second_stop(self):
        for way in self.each():
            self.refuse_auto()
            real = gateway._rfl_spindle_off

            async def later(rec):
                self.st.spindle = STANDS          # the abort's effect, before the job's turn
                return await real(rec)
            with mock.patch.object(gateway, "_rfl_spindle_off", later):
                self.go(way, after=2 * self.GRACE)
            self.assertEqual(self.sent, [FWD])
            self.assertIsNone(self.book.shown())


class TestTheLane(_Spin):
    def test_two_records_two_jobs_an_abort_joins_neither(self):
        recs = []
        for serial in (1, 2):
            self.book.takeover(self.link.seq)
            rec = self.book.begin(self.link.seq, 1, 1000, True)
            self.book.sent(rec, serial)
            rec.seen, rec.turn = True, 2
            recs.append(rec)
        ran = []

        async def run(job):
            ran.append((job.kind, job.record))
            return {"ok": True}

        async def body():
            with mock.patch.object(gateway, "_run_stop_job", run):
                for rec in recs:
                    self.book.leave(rec, "x")
                gateway._rfl_spindle_tick()
                gateway._stop_lane_admit("abort", 1, self.writer, {"cmd": "abort"})
                gateway._rfl_spindle_tick()
                await asyncio.sleep(0.05)
        start._run(body())
        self.assertEqual(ran, [("rfl_spindle_off", recs[0]), ("rfl_spindle_off", recs[1]), ("abort", None)])

    def test_the_skip_flags_clear_waits_for_the_stop(self):
        # a pre-measured tool, given up behind the spindle: the clear's MDI
        # line would close the spindle stop's class
        self.refuse_auto()
        gw_start._skip_flag_unknown = True

        async def body():
            real, stop = gateway._rfl_start_run, gateway._rfl_spindle_off

            async def run(*a, **k):
                try:
                    await real(*a, **k)
                finally:
                    gateway._rfl_clear_flag()

            async def busy_lane(rec):          # longer than the clear's own wait for idle (0.3 s)
                await asyncio.sleep(0.6)
                return await stop(rec)
            with mock.patch.object(gateway, "_rfl_start_run", run), \
                    mock.patch.object(gateway, "_rfl_spindle_off", busy_lane):
                await gateway._rfl_sequence(2, 0, False, "forward", 1000)
                await self.polls(1.4)
        with mock.patch.object(gateway, "_rfl_wait_interp_idle", lambda t: asyncio.sleep(0, (True, ""))):
            start._run(with_poller(self.ctl, body()))
        self.assertEqual(self.sent, [FWD, OFF, "#3116=0"])

    def test_a_job_its_loop_never_ran_is_given_up_and_still_said(self):
        self.book.takeover(self.link.seq)
        rec = self.book.begin(self.link.seq, 1, 1000, True)
        self.book.sent(rec, 1)
        rec.seen = True

        async def left():
            self.book.leave(rec, "x")
            gateway._rfl_spindle_tick()        # queued; this loop ends before the lane runs
            gateway._stop_lane.task.cancel()
        start._run(left())
        self.assertTrue(self.book.stopping())

        async def next_loop():
            gateway._start_stop_lane()
            await asyncio.sleep(self.GRACE)
        start._run(next_loop())
        self.assertFalse(self.book.stopping())
        self.assertIsNotNone(self.book.shown())

    def test_the_poller_and_the_envelope_ask_the_book(self):
        poller = gateway_source.source_of("_status_poller")
        self.assertLess(poller.index("_note_poll(t0, polled_link)"), poller.index("_rfl_spindle_tick()"))
        self.assertIn("rfl_spindle_open=_rfl_spindles.shown()", gateway_source.source_of("ws_endpoint"))


class TestTheLastPageGone(_Spin):
    """Codex R761 MT-I231: the only page closes during the start. The product's
    own poller, the real grace, no client."""
    GRACE = 1.5

    def scenario(self, way="direct", meanwhile=lambda: None, until=lambda rec: rec.job in ("done", "declined")):
        """(the record, how long its job stood)"""
        begin, reached, on = self.prepare(way), threading.Event(), threading.Event()
        self.sent.clear()
        real_wait, clients = self.cmd.wait_complete, dict(gw_state._clients)

        def wait(*a):
            if self.sent != [FWD]:
                return real_wait(*a)
            if not reached.is_set():
                reached.set()
                self.assertTrue(on.wait(3))
            return -1                            # no answer before the cancel lands either
        self.cmd.wait_complete = wait

        async def body():
            task = asyncio.ensure_future(begin())
            await asyncio.to_thread(reached.wait, 3)
            gw_state._clients.clear()             # the page's end …
            task.cancel()                        # … and its handler's
            on.set()
            await asyncio.gather(task, return_exceptions=True)
            rec, = self.book._s.records
            self.assertEqual((rec.job, rec.seen), ("wanted", False))
            meanwhile()
            poller, t0 = asyncio.ensure_future(gateway._status_poller()), time.monotonic()
            while not until(rec) and time.monotonic() - t0 < 2.5:
                await asyncio.sleep(0.01)
            took = time.monotonic() - t0
            poller.cancel()
            await asyncio.gather(poller, return_exceptions=True)
            return rec, took
        try:
            return start._run(body())
        finally:
            gw_state._clients.update(clients)

    def test_the_spindle_is_switched_off_once(self):
        for way in self.each():
            rec, took = self.scenario(way)
            self.assertEqual((self.sent, rec.job), ([FWD, OFF], "done"))
            self.assertLess(took, self.GRACE)

    def test_a_look_that_fails_or_another_connection_switches_nothing_off(self):
        def unread():
            self.enterContext(mock.patch.object(type(self.link.watch_status), "poll",
                                                mock.Mock(side_effect=linuxcnc.error("not read"))))

        def replaced():
            swap_connection(FakeConnection(stat=self.st, cmd=self.cmd))
        for case in (unread, replaced):
            for way in self.each():
                with self.subTest(case.__name__):
                    rec, took = self.scenario(way, case)
                    self.assertEqual((self.sent, rec.job, rec.job_why), ([FWD], "declined", rfl_spindle.UNSEEN))
                    self.assertGreater(took, self.GRACE - 0.1)

    def test_nothing_is_read_once_no_switch_off_is_wanted(self):
        rec, _ = self.scenario()
        polls = mock.Mock()
        self.enterContext(mock.patch.object(type(self.link.watch_status), "poll", polls))

        async def idle():
            with mock.patch.object(gw_state, "_clients", {}), mock.patch.object(gateway, "_POLLER_WITHOUT_A_PAGE_S", 0.01):
                poller = asyncio.ensure_future(gateway._status_poller())
                await asyncio.sleep(0.1)
                poller.cancel()
                await asyncio.gather(poller, return_exceptions=True)
        for watched in (False, True):
            if watched:                          # open, but no job: a program's
                self.book.takeover(self.link.seq)
                other = self.book.begin(self.link.seq, 1, 1000, True)
                self.book.sent(other, self.cmd.serial)
            start._run(idle())
            polls.assert_not_called()


class TestTheLastPagesSocket(wire._Wire):
    """The same through the endpoint: the socket's close cancels the start,
    and the poller the server started looks on."""

    def test_the_socket_closes_while_the_spindle_starts(self):
        waiting, on = threading.Event(), threading.Event()
        book, st = gw_lane.SpindleBook(), link_fixture.current().stat
        st.task_mode, st.spindle = linuxcnc.MODE_MANUAL, STANDS

        def wait(*_a):
            waiting.set()
            self.assertTrue(on.wait(3))
            return -1
        self.cmd.wait_complete = wait

        async def begin(_msg, _armed, _key=None):
            async with gw_link._get_cmd_lock():
                await gateway._rfl_start_run(2, "forward", 1000, lambda: None, None, in_its_worker=True)
            return {"ok": True}

        def spindle():
            return [args[0] for name, args, _ in self.cmd.calls if name == "spindle"]

        def soon(cond, seconds=2.0):
            end = time.monotonic() + seconds
            while not cond() and time.monotonic() < end:
                time.sleep(0.005)
            self.assertTrue(cond())
        with mock.patch.object(gw_lane, "_rfl_spindles", book), mock.patch.object(gateway, "handle_command", begin), \
                self.http() as http:
            with self.page(http) as ws:
                ws.send_json({"cmd": "auto_run", "line": 2, "spindle_dir": "forward", "spindle_speed": 1000})
                self.assertTrue(waiting.wait(2))
            soon(lambda: self.tags("ws.command_cancelled_on_disconnect"))
            self.assertEqual((spindle(), gw_state._clients), ([FWD], {}))
            on.set()
            soon(book.stopping)
            st.echo_serial_number, st.spindle = self.cmd.serial, RUNS
            soon(lambda: spindle() == [FWD, OFF])
            self.assertNotIn("auto", self.cmd.names())


class TestAPageEndsThePauseWithoutOne(wire._Wire):
    """With no page the poller pauses; the next page ends the pause, whatever
    is left of it (native case last-screen-back: 0.4 s). Its first frame may
    still be the picture from before it: what counts is the new one."""

    def new_picture(self, ws, before):
        self.frames = []
        self.pump(ws, 2, until=lambda f: (f.get("trip_basis") or {}).get("gen", 0) > before)
        self.assertTrue([f for f in self.frames if (f.get("trip_basis") or {}).get("gen", 0) > before])

    def test_a_page_that_comes_during_the_look(self):
        """Codex R858 MT-I375: the look runs in its executor, no pause is there
        to be ended yet — none follows."""
        looks, on, woke = threading.Event(), threading.Event(), threading.Event()
        end = gateway._end_idle_rest

        def look(_stat):
            looks.set()
            on.wait(3)

        def wake():
            self.assertIsNone(gateway._poll_rest)
            end()
            woke.set()
        with mock.patch.object(gateway, "_WATCH_WITHOUT_A_PAGE_S", 60.0), \
                mock.patch.object(gw_lane._rfl_spindles, "stopping", lambda: True), \
                mock.patch.object(gateway, "_rfl_spindle_seen", look), \
                mock.patch.object(gateway, "_end_idle_rest", wake), self.http() as http:
            self.addCleanup(on.set)
            self.assertTrue(looks.wait(2))
            before = gw_state._status_gen
            with http.websocket_connect("/ws") as ws:
                self.assertTrue(woke.wait(2))
                on.set()
                self.new_picture(ws, before)

    def test_a_page_that_returns(self):
        def soon(cond, seconds=2.0):
            end = time.monotonic() + seconds
            while not cond() and time.monotonic() < end:
                time.sleep(0.005)
            self.assertTrue(cond())
        for owed in (False, True):               # each of the two pauses
            with self.subTest(owed=owed), \
                    mock.patch.object(gateway, "_POLLER_WITHOUT_A_PAGE_S", 0.02 if owed else 60.0), \
                    mock.patch.object(gateway, "_WATCH_WITHOUT_A_PAGE_S", 60.0 if owed else 0.02), \
                    mock.patch.object(gateway, "_watch_without_a_page", mock.AsyncMock()), \
                    mock.patch.object(gw_lane._rfl_spindles, "stopping", lambda: owed), self.http() as http:
                with self.page(http):
                    pass
                soon(lambda: not gw_state._clients and gateway._poll_rest is not None)
                before = gw_state._status_gen
                with http.websocket_connect("/ws") as ws:
                    self.new_picture(ws, before)


class TestAStopBetweenItsWrites(_Spin):
    """Codex R758 MT-I223, MT-I227, MT-I228: the operator's Spindle Stop while
    the start holds the command lock, wherever the start stands."""

    async def stop(self, box):
        box["t0"] = time.monotonic()
        box.update(await gateway.handle_command({"cmd": "spindle_stop"}, True, self.key))
        box["took"] = time.monotonic() - box["t0"]

    def in_line(self, way, at, ways_off):
        """The start halted `at` a place until the stop stands in line."""
        reached, on, box = threading.Event(), threading.Event(), {}

        async def then(_task):
            while not reached.is_set():
                await asyncio.sleep(0.001)
            job = asyncio.ensure_future(self.stop(box))
            while not gw_link._get_cmd_lock().stop_waits():
                await asyncio.sleep(0.001)
            on.set()
            await job

        def halt():
            reached.set()
            self.assertTrue(on.wait(3))
        with at(halt):
            r = self.go(way, then=then, after=2 * self.GRACE)
        self.assertEqual((r["ok"], r["error"], self.sent), (False, gw_state.STOP_CAME_BEHIND, ways_off))
        self.assertTrue(box["ok"], box)
        self.assertIsNone(self.book.shown())

    def at_mode(self, mode):
        def at(halt):
            real = self.cmd.mode

            def switch(m):
                real(m)
                self.st.task_mode = m
                if m == mode:
                    halt()
            return mock.patch.object(self.cmd, "mode", switch)
        return at

    def test_at_the_switch_to_auto(self):
        for way in self.each():
            self.in_line(way, self.at_mode(linuxcnc.MODE_AUTO), [FWD, OFF])

    def test_at_the_switch_to_manual_the_spindle_stays_off(self):
        for way in self.each():
            self.st.task_mode = linuxcnc.MODE_AUTO
            self.in_line(way, self.at_mode(linuxcnc.MODE_MANUAL), [OFF])

    def test_before_each_writes_own_status_read(self):
        # the stop comes to the line behind the write's first question, before
        # its admission has read a thing: asked again behind every read, the
        # write does not begin (Codex R759 MT-I223)
        for before, sent, ways_off in ((linuxcnc.MODE_AUTO, [], [OFF]), (linuxcnc.MODE_MANUAL, [], [OFF]),
                                       (linuxcnc.MODE_MANUAL, [FWD], [FWD, OFF]),
                                       (linuxcnc.MODE_AUTO, [FWD], [FWD, OFF])):
            def at(halt, before=before, sent=sent):
                real, once = gw_link._WriteStatus.poll, []

                def poll(window):
                    if (window._held and window._seen is None and not once
                            and (self.st.task_mode, self.sent) == (before, sent)):
                        once.append(1)
                        halt()
                    return real(window)
                return mock.patch.object(gw_link._WriteStatus, "poll", poll)
            for way in self.each():
                with self.subTest(before=before, sent=sent), link_fixture.replaced(**START_ADMISSION):
                    if not sent:
                        self.st.task_mode = before
                    self.in_line(way, at, ways_off)
                    self.assertEqual(self.st.task_mode, before)      # no switch went out either

    def test_the_stop_is_the_reason_before_the_class(self):
        shut = []

        def at(halt):
            return self.at_mode(linuxcnc.MODE_AUTO)(lambda: (halt(), shut.append("Not armed")))
        for way in self.each():
            shut.clear()
            with mock.patch.object(gw_start, "_start_admit", lambda *a, **_kw: lambda: shut[0] if shut else None):
                self.in_line(way, at, [FWD, OFF])

    def test_at_the_run_record(self):
        def at(halt):
            real = gw_start._begin_run_basis

            async def record(*a, **kw):
                await asyncio.to_thread(halt)
                return await real(*a, **kw)
            return mock.patch.object(gw_start, "_begin_run_basis", record)
        self.in_line("direct", at, [FWD, OFF])

    def test_the_file_read_before_the_spindle_holds_up_no_stop(self):
        """It comes in while the disk is slow, and is through and gone when
        the file is there: the start ends all the same."""
        reading, on, box = threading.Event(), threading.Event(), {}
        real, begin = gateway.program_source, gw_start._start_before_spindle

        def slow(path):
            reading.set()
            self.assertTrue(on.wait(3))
            return real(path)

        async def before(*a):
            with mock.patch.object(gateway, "program_source", slow):
                return await begin(*a)

        async def then(_task):
            while not reading.is_set():
                await asyncio.sleep(0.001)
            try:
                await asyncio.wait_for(self.stop(box), 1.0)
                box["wrote"] = list(self.sent)
            finally:
                on.set()
        with mock.patch.object(gw_start, "_start_before_spindle", before):
            r = self.go("direct", then=then)
        self.assertEqual((box["ok"], box["wrote"]), (True, [OFF]))
        self.assertEqual((r["ok"], r["error"], self.sent), (False, gw_state.STOP_CAME_BEHIND, [OFF]))

    def test_the_gateways_own_switch_off_ends_nothing_of_others(self):
        """Another page's command waits for its settings: nobody stopped it."""
        page, box = ws_fanout.ClientState(ip="", ws=mock.Mock()), {}
        self.refuse_auto()

        async def then(task):
            saved = asyncio.get_running_loop().create_future()
            page.settings_work[gw_state._arrivals.next()] = saved

            async def waits():
                gw_state._write_right.set(gateway._receipt_right(page))
                return await gateway._begins(page, {"cmd": "mdi", "text": "G0 X1"})
            older = asyncio.ensure_future(waits())
            await asyncio.sleep(0)
            passed = gw_state._arrivals.passed
            await asyncio.wait({task})
            await self.polls(0.1)
            saved.set_result(None)
            box.update(begins=await older, passed=gw_state._arrivals.passed - passed)
        self.go("direct", then=then)
        self.assertEqual((self.offs(), box, page.passed_by), (1, {"begins": True, "passed": 0}, 0))

    def test_the_gateways_own_switch_off_in_line_is_no_stop_to_a_new_start(self):
        """It has a stop's place, but the start that holds the lock goes on:
        its own spindle write takes the older record's job away."""
        self.book.takeover(self.link.seq)
        rec = self.book.begin(self.link.seq, 1, 1000, True)

        async def line():
            lock = gw_link._get_cmd_lock()
            async with lock:
                off = asyncio.ensure_future(gateway._rfl_spindle_off(rec))
                await asyncio.sleep(0.01)
                waits = (len(lock._line), lock.stop_waits())
            return waits, await off
        waits, r = start._run(line())
        self.assertEqual((waits, r["ok"], self.sent), ((1, False), False, []))

    def test_running_seen_too_late_is_said_not_stopped(self):
        """Codex R758 MT-I226: no poll for longer than the grace."""
        self.obeys = False
        self.refuse_auto()

        async def then(task):
            await asyncio.wait({task})
            await asyncio.sleep(self.GRACE + 0.05)
            self.st.spindle = RUNS
        self.go("direct", then=then, after=0.1)
        self.assertEqual(self.offs(), 0)
        self.assertIsNotNone(self.book.shown())


if __name__ == "__main__":
    unittest.main()


class TestAStopReceivedAfterTheStart(_Spin):
    """Codex R766 MT766-04 / R767 MT767-01: the run from line was received
    first and comes to its writes after the other page's Pause, Spindle Stop or
    Machine Off (R771) had their turn."""
    STOPS = {"cycle_pause": gw_state.STOP_FIRST_PRESS, "spindle_stop": gw_state.STOP_FIRST_PRESS,
             "machine_off": gw_state.OFF_CAME_FIRST}
    first = ""                  # the stop that has its turn before the start's first write

    def prepare(self, way):
        begin = super().prepare(way)
        if not self.first:
            return begin
        page = self.other_page()

        async def late():
            right = gateway._receipt_right(page, "auto_run")
            # nothing runs yet: a pause is refused, and counts all the same
            await asyncio.create_task(self.stopping(page, self.first))
            self.sent.clear()                       # the stop's own write
            gw_state._write_right.set(right)
            try:
                return await begin()
            except PermissionError as refused:      # worded by the dispatcher
                return {"ok": False, "error": str(refused)}
        return late

    def other_page(self):
        page = ws_fanout.ClientState(ip="", ws=mock.Mock())
        page.armed, page.armed_link = True, gw_link.link()
        return page

    async def stopping(self, page, stop):
        """The stop with the place of its own receipt."""
        gw_state._write_right.set(gateway._receipt_right(page, stop))
        return await gateway.handle_command({"cmd": stop}, True, self.key)

    def test_before_the_spindle_nothing_goes_out(self):
        for stop, why in self.STOPS.items():
            for way in self.each():
                self.first = stop
                r = self.go(way, after=2 * self.GRACE)
                self.assertEqual((r["ok"], r["error"], self.sent), (False, why, []))
                self.assertIsNone(self.book.shown())

    def test_after_the_spindle_it_is_switched_off(self):
        """(A Machine Off that comes now has its turn behind the start and ends
        what it began.)"""
        for stop in ("cycle_pause", "spindle_stop"):
            for way in self.each():
                self.first = ""

                async def then(_task, stop=stop):
                    loop, came = asyncio.get_running_loop(), asyncio.Event()
                    self.at_spindle = lambda: (loop.call_soon_threadsafe(came.set), time.sleep(0.1))
                    await asyncio.wait_for(came.wait(), 3)
                    await self.stopping(self.other_page(), stop)
                r = self.go(way, then=then, after=2 * self.GRACE)
                self.assertEqual((r["ok"], r["error"]), (False, gw_state.STOP_CAME_BEHIND))
                self.assertNotIn("auto", self.sent)
                self.assertEqual((self.sent[0], self.st.spindle), (FWD, STANDS))
                self.assertIsNone(self.book.shown())

    def test_a_pause_before_a_spindle_by_hand(self):
        """The pause holds back a program's spindle, not the operator's."""
        for cmd, held in (("auto_run", True), ("spindle_forward", False)):
            right = gateway._receipt_right(ws_fanout.ClientState(ip="", ws=mock.Mock()), cmd)
            gw_state._arrivals.stopped("program", gw_state._arrivals.next())
            self.assertEqual(gw_state._stopped_since(right, ("spindle", FWD, 1000.0), None) is not None, held)


class TestTheMachineAtEachStep(_Spin):
    """Codex R844 MT-I355: a compensation switched on, an offset left in Z or an
    unread one on a machine that can tilt, come up at ANY point of a run from
    line, ends it before its next write. The handler judged the start; its last
    step runs minutes later. What takes back goes out all the same: the skip
    flag's clear, the spindle's own off."""
    SEQUENCE = ["T5 M600", "#3116=5", "G53 G0 Z0", "G90 G0 X15.0000 Y25.0000", FWD, "auto"]
    MASK = 0b101111                             # X Y Z A C
    WCS = None                                  # the work system the entry names
    COMES_UP = {"switched on": dict(z_eoffset_enable=True, z_eoffset=-0.4),
                "left in Z": dict(z_eoffset_enable=False, z_eoffset=-0.4),
                "Z unread": dict(z_eoffset_enable=False, z_eoffset=None),
                "homing lost": dict(homed=False)}      # the start's whole class, not this rule alone

    def setUp(self):
        super().setUp()
        st = self.st
        st.axis_mask, st.linear_units, st.joints, st.homed = self.MASK, 1.0, 5, (1,) * 5 + (0,) * 11
        st.position, st.tool_offset = (0.0, 0.0, -10.0) + (0.0,) * 6, (0.0, 0.0, 45.0) + (0.0,) * 6
        st.actual_position = (0.0,) * 9
        st.tool_in_spindle = 5
        self.reader = ReaderStandIn(self, gateway)
        self.reader.ticks = True
        self.pins()
        self.changes_after, self.change = None, {}
        self.at_entry = {}                  # what else is so once the entry line went out
        self.at_measure = {}                # … once the measurement did
        self.enterContext(link_fixture.replaced(**START_ADMISSION, _rfl_wait_interp_idle=lambda t: asyncio.sleep(0, (True, ""))))
        p = mock.patch.multiple(gw_facts, _kins_is_switchable=lambda: False, _kins_are_read=lambda: True,
                                _declared_linear_unit=lambda: "mm")
        p.start()
        self.addCleanup(p.stop)
        real_mdi, real_spindle = self.cmd.mdi, self.cmd.spindle

        def mdi(line):
            real_mdi(line)
            for name, value in (self.at_measure if line.endswith("M600") else {}).items():
                setattr(st, name, value)
            if line.startswith("G53"):
                st.position = (0.0,) * 9
            elif "G90" in line:
                st.position = (15.0, 25.0) + (0.0,) * 7
                for name, value in self.at_entry.items():
                    setattr(st, name, value)
            self.sent_one()

        def spindle(*a):
            real_spindle(*a)
            self.sent_one()
        self.cmd.mdi, self.cmd.spindle = mdi, spindle

    def pins(self, homed=True, **over):
        self.st.homed = (int(homed),) * 5 + (0,) * 11
        self.reader.snapshot(**{**dict(kins_type=0, z_eoffset_enable=False, z_eoffset=0.0, comp_map_on=0), **over})

    def sent_one(self):
        if len(self.sent) == self.changes_after:
            self.pins(**self.change)

    def prepare(self, way):
        if way == "direct":
            return super().prepare(way)
        if way == "retract":                # the direct one's job through the sequence, by the same handler
            msg = self.start("rfl", spindle_dir="forward", spindle_speed=1000, safe_z=True)
            msg["consent"] = {"ask_id": self.send(msg)["ask"]["ask_id"], "kind": "unchecked"}

            async def handled():
                r = await gateway.handle_command(msg, True, self.key)
                if gw_start._rfl_task is None:
                    return r
                await gw_start._rfl_task
                return gw_start._rfl_status
            return handled
        entry = {"x": 15.0, "y": 25.0, "wcs": self.WCS, "units": None}
        return lambda: gateway._rfl_sequence(2, 5, True, "forward", 1000, entry)

    async def polls(self, seconds):
        # the long look is for a spindle of its own; else the flag's clear is all that is on its way
        if FWD in self.sent:
            return await super().polls(seconds)
        end = time.monotonic() + seconds
        while gw_start._rfl_flag_task is not None and not gw_start._rfl_flag_task.done() and time.monotonic() < end:
            await super().polls(0.01)

    def run_with(self, way, after=None, change=None):
        """The run, `change` published once `after` writes are out."""
        self.changes_after, self.change = after, change or {}
        if after == 0 and way == "direct":
            begin = self.prepare(way)           # its question was asked before
            with mock.patch.object(self, "prepare", lambda _w: (self.pins(**self.change), begin)[1]):
                return self.go(way, after=0.6)
        if after == 0:
            self.pins(**self.change)
        return self.go(way, after=0.6)

    def test_nothing_comes_up_and_it_runs(self):
        for way in self.each():
            r = self.run_with(way)
            self.assertTrue(r["ok"], r)
            self.assertEqual(self.sent, self.SEQUENCE if way == "sequence" else [FWD, "auto"])

    def test_what_comes_up_after_any_write_ends_it_before_the_next(self):
        for name, change in self.COMES_UP.items():
            for way in self.each():
                writes = self.SEQUENCE if way == "sequence" else [FWD, "auto"]
                for n in range(len(writes)):
                    with self.subTest(what=name, after=n):
                        self.doCleanups()
                        self.setUp()
                        r = self.run_with(way, n, change)
                        self.assertFalse(r["ok"], r)
                        self.assertEqual(self.sent[:n], writes[:n])
                        # what is given back, and nothing else
                        back = ([OFF] if FWD in writes[:n] else []) + (["#3116=0"] if "#3116=5" in writes[:n] else [])
                        self.assertEqual(sorted(map(str, self.sent[n:])), sorted(map(str, back)))
                        self.assertNotIn("not cleared", r["error"])

    def test_what_comes_up_with_the_switch_to_mdi_stops_the_line(self):
        for name, change in self.COMES_UP.items():
            with self.subTest(what=name):
                self.doCleanups()
                self.setUp()
                real = self.cmd.mode
                self.cmd.mode = lambda mode, real=real, change=change: (real(mode), self.pins(**change))[0]
                r = self.run_with("sequence")
                self.assertEqual((r["ok"], self.sent), (False, []), r)

    #: each write behind the reading of the height, and where Z must no longer be for it
    HEIGHT = {"G53 G0 Z0": (0.0, 1.0), "G90 G0 X15.0000 Y25.0000": (-0.6, -3.0), FWD: (-0.6, -3.0), "auto": (-0.6, -3.0)}

    def moved_before(self, write, z=None, stat=None, first=None, at_entry=None, at_measure=None, way="sequence", **pins):
        """The run from line, Z elsewhere (or its reading another) from the
        moment `write` is handed to its thread: read, decided, and then moved."""
        self.doCleanups()
        self.setUp()
        self.at_entry, self.at_measure = at_entry or {}, at_measure or {}
        for name, value in (first or {}).items():
            setattr(self.st, name, value)
        real, seen = gw_lane._cmd_blocking, []

        async def blocking(conn, command, **kw):
            if write in (command.name, *command.args) and not seen:
                seen.append(1)
                if z is not None:
                    self.st.position = (*self.st.position[:2], z, *self.st.position[3:])
                for name, value in (stat or {}).items():
                    setattr(self.st, name, value)
                self.reader.ticks = "z_place" not in pins    # a place said here stays
                self.pins(**pins)
            return await real(conn, command, **kw)
        with mock.patch.object(gw_lane, "_cmd_blocking", blocking):
            r = self.run_with(way)
        self.assertEqual(seen, [1])
        return r

    def ended_before(self, write, r, why):
        out = self.SEQUENCE[:self.SEQUENCE.index(write)]
        back = ([OFF] if FWD in out else []) + (["#3116=0"] if "#3116=5" in out else [])
        self.assertFalse(r["ok"], r)
        self.assertIn(why, r["error"])
        self.assertEqual(self.sent[:len(out)], out)
        self.assertEqual(sorted(map(str, self.sent[len(out):])), sorted(map(str, back)))

    def test_z_moved_behind_the_reading_ends_it_before_the_write(self):
        """Codex R846 MT-I360: a G53 decided at -1 went out at +1, down; X/Y,
        the spindle and the program went out below the top."""
        for write, places in self.HEIGHT.items():
            for z in places:
                with self.subTest(write=write, z=z):
                    self.ended_before(write, self.moved_before(write, z), "Z moved meanwhile")

    def test_a_height_lost_behind_the_reading_ends_it_too(self):
        now = time.monotonic
        for write in self.HEIGHT:
            fits = -10.0 if write == "G53 G0 Z0" else 0.0
            for name, place in {"none": lambda: None, "no number": lambda: {"r0": now(), "z": math.nan, "r1": now()},
                                "old": lambda fits=fits: {"r0": now() - gateway._RFL_Z_READ_S, "z": fits, "r1": now()}}.items():
                with self.subTest(write=write, place=name):
                    self.ended_before(write, self.moved_before(write, z_place=place()), "Z position not read")

    def test_what_the_sequence_found_out_holds_to_the_last_write(self):
        """The same for the tool, the work frame and X/Y at the entry: a jog or
        a line of another page may come between two steps."""
        far = dict(position=(15.0, 26.0) + (0.0,) * 7)
        tool = {"another tool": dict(tool_in_spindle=6), "no length": dict(tool_offset=(0.0,) * 9),
                "another length": dict(tool_offset=(0.0, 0.0, 44.9) + (0.0,) * 6),
                "turned round": dict(tool_offset=(0.0, 0.0, -45.0) + (0.0,) * 6), "beside": dict(tool_offset=(5.0, 0.0, 45.0) + (0.0,) * 6)}
        place = {"Y jogged": far, "no number": dict(position=(15.0, math.nan) + (0.0,) * 7)}
        frame = {"zero moved": dict(g5x_offset=(1.0,) + (0.0,) * 8), "G92 moved": dict(g92_offset=(0.0, 1.0) + (0.0,) * 7),
                 "Z moved": dict(g5x_offset=(0.0, 0.0, -5.0) + (0.0,) * 6), "G92 in Z": dict(g92_offset=(0.0, 0.0, 5.0) + (0.0,) * 6),
                 "turned": dict(rotation_xy=90.0), "in inches": dict(program_units=1), "the number alone": dict(g5x_index=2),
                 # a place that fits the new system and not the entry's
                 "G55, gone there": dict(g5x_index=2, g5x_offset=(10.0,) + (0.0,) * 8, position=(25.0, 25.0) + (0.0,) * 7)}
        unread = {n: {n: None} for n in ("g5x_index", "g5x_offset", "g92_offset", "rotation_xy", "tool_offset", "tool_in_spindle", "program_units")}
        for facts, writes, why in ((tool, self.SEQUENCE, "Tool or its length changed"), (place, self.SEQUENCE[4:], "X/Y moved meanwhile"),
                                   (frame, self.SEQUENCE, "changed meanwhile"), (unread, self.SEQUENCE, "unit not read")):
            for name, stat in facts.items():
                for write in writes:
                    with self.subTest(what=name, write=write):
                        self.ended_before(write, self.moved_before(write, stat=stat), why)

    def test_a_length_below_zero_is_a_length_and_keeps_its_sign(self):
        """Codex R847 MT-I362: the magnitude alone was held."""
        def tool(z):
            return dict(tool_offset=(0.0, 0.0, z) + (0.0,) * 6)
        for write in self.SEQUENCE[2:]:
            with self.subTest(write=write):
                self.ended_before(write, self.moved_before(write, first=tool(-45.0), stat=tool(45.0)), "Tool or its length changed")
        self.assertTrue(self.moved_before("auto", first=tool(-45.0), stat=tool(-45.0))["ok"])
        # the smallest one cancelled is a change too
        self.ended_before("auto", self.moved_before("auto", first=tool(5e-7), stat=tool(0.0)), "Tool or its length changed")

    def test_a_run_that_measures_nothing_holds_tool_and_frame_too(self):
        """Codex R848 MT-I365: a tool of the same length went to AUTO — with an
        entry and without one, an empty spindle too."""
        length, six, moved = (dict(tool_offset=(0.0, 0.0, 40.0) + (0.0,) * 6), dict(tool_in_spindle=6),
                              dict(g5x_offset=(0.0, 0.0, 10.0) + (0.0,) * 6))
        entries = {"G54": {"x": 15.0, "y": 25.0, "wcs": "G54", "units": None}, "none": None,
                   "modal": {"x": 15.0, "y": 25.0, "wcs": None, "units": None}}
        for name, entry in entries.items():
            line = [] if entry is None else [("G54 " if entry["wcs"] else "") + self.SEQUENCE[3]]
            writes = [self.SEQUENCE[2], *line, FWD, "auto"]
            with mock.patch.object(self, "prepare", lambda _way, e=entry: lambda: gateway._rfl_sequence(2, 0, True, "forward", 1000, e)):
                self.assertTrue(self.moved_before("auto")["ok"])
                self.assertEqual(self.sent, writes)
                self.assertTrue(self.moved_before("auto", first=dict(tool_in_spindle=0, tool_offset=(0.0,) * 9))["ok"])
                for change, why in ((length, "Tool or its"), (six, "Tool or its"), (moved, "Work offsets changed")):
                    for n, write in enumerate(writes):
                        with self.subTest(entry=name, change=change, write=write):
                            r = self.moved_before(write, stat=change)
                            self.assertIn(why, r["error"])
                            self.assertEqual(self.sent, writes[:n] + ([OFF] if FWD in writes[:n] else []))
                    if entry is not None:
                        with self.subTest(entry=name, change=change, write="on the way"):
                            r = self.moved_before(self.SEQUENCE[2], at_entry=change)
                            self.assertIn(why, r["error"])
                            self.assertEqual(self.sent, writes[:2])

    def test_with_and_without_a_retract_the_same_holds(self):
        """Codex R849 MT-I366: the direct way — no step before the spindle —
        let another tool, length or zero go to AUTO behind it."""
        def z(v):
            return (0.0, 0.0, v) + (0.0,) * 6
        first = dict(position=(0.0,) * 9)                    # at the top: neither way moves
        changes = {"T6": dict(tool_in_spindle=6), "length": dict(tool_offset=z(65.0)), "G92": dict(g92_offset=z(10.0)),
                   "G5x": dict(g5x_offset=z(10.0)), "turned": dict(rotation_xy=90.0), "G55": dict(g5x_index=2),
                   "inches": dict(program_units=1),
                   **{n: {n: None} for n in ("tool_in_spindle", "tool_offset", "g92_offset", "g5x_offset", "rotation_xy", "g5x_index", "program_units")}}
        for way in ("direct", "retract"):
            r = self.moved_before("auto", first=first, way=way)
            self.assertTrue(r["ok"], r)
            self.assertEqual(self.sent, [FWD, "auto"])
            for name, change in changes.items():
                for write, out in ((FWD, []), ("auto", [FWD, OFF])):
                    with self.subTest(way=way, what=name, write=write):
                        r = self.moved_before(write, first=first, stat=change, way=way)
                        self.assertEqual((r["ok"], self.sent), (False, out), r)
                        self.assertRegex(r["error"], "not read" if None in change.values() else "changed meanwhile")

    def test_the_direct_way_holds_from_before_its_first_step(self):
        for change, why in ((dict(tool_in_spindle=6), "Tool or its length changed"), (dict(program_units=1), "Program unit")):
            with self.subTest(change=change):
                self.doCleanups()
                self.setUp()
                begin = self.prepare("direct")
                self.sync_effect = lambda change=change: ([setattr(self.st, n, v) for n, v in change.items()], (None, None))[1]
                with mock.patch.object(self, "prepare", lambda _w, b=begin: b):
                    r = self.run_with("direct")
                self.assertEqual((r["ok"], self.sent), (False, []), r)
                self.assertIn(why, r["error"])
        self.doCleanups()
        self.setUp()
        begin = self.prepare("direct")
        self.st.g5x_offset = None
        with mock.patch.object(self, "prepare", lambda _w: begin):
            r = self.run_with("direct")
        self.assertEqual((r, self.sent), ({"ok": False, "error": gateway._RFL_FRAME_UNREAD}, []))

    def test_the_direct_way_reads_its_frame_now(self):
        """Nothing older than the start itself: another page's tool, there since
        the last read, is the one this start holds. One not read is no frame,
        though it can be read a moment later."""
        for old, new, starts in ((3, 5, True), (None, 5, True), (5, None, False)):
            with self.subTest(old=old, new=new):
                self.doCleanups()
                self.setUp()
                begin, entry = self.prepare("direct"), gateway._start_entry

                async def asked(*a, entry=entry, old=old, new=new):
                    r = await entry(*a)
                    self.st.tool_in_spindle, real = old, self.st.poll      # what the last read left
                    self.st.poll = lambda: (setattr(self.st, "tool_in_spindle", new), real())[1]
                    return r

                def back():                                                # read again, in the steps before the spindle
                    self.st.poll = lambda: None
                    self.st.tool_in_spindle = 5
                    return None, None
                self.sync_effect = back
                with mock.patch.object(gateway, "_start_entry", asked), mock.patch.object(self, "prepare", lambda _w, b=begin: b):
                    r = self.run_with("direct")
                self.assertEqual((r["ok"], self.sent), (starts, [FWD, "auto"] if starts else []), r)
                if not starts:
                    self.assertEqual(r["error"], gateway._RFL_FRAME_UNREAD)

    def test_another_text_of_the_program_never_starts(self):
        """Codex R850 MT-I368: seen before the spindle or at the start's record,
        it was a start not verified, and `unchecked` covered that."""
        def edited(text):
            self.enterContext(mock.patch.object(gateway, "program_source", lambda _f: text))
        for way in ("direct", "retract"):
            for text, said in (("0" * 64, "changed on disk"), (None, "was not read")):
                for when, out in (("in the steps before", []), ("before the spindle's check", []), ("the spindle turns", [FWD, OFF]),
                                  ("the switch to AUTO", [FWD, OFF]), ("the switch to AUTO, no spindle", [])):
                    with self.subTest(way=way, text=text, when=when):
                        self.doCleanups()
                        self.setUp()
                        self.st.position = (0.0,) * 9
                        if "no spindle" in when:
                            real_start = self.start
                            self.start = lambda action, spindle_dir=None, spindle_speed=None, **over: real_start(action, **over)
                            self.addCleanup(lambda: vars(self).pop("start", None))
                        begin, edit = self.prepare(way), lambda text=text: edited(text)
                        if when == "in the steps before":
                            self.sync_effect = lambda edit=edit: (edit(), (None, None))[1]
                        elif when == "before the spindle's check":
                            check = gw_start._start_before_spindle
                            self.enterContext(mock.patch.object(gw_start, "_start_before_spindle", lambda *a, edit=edit, check=check: (edit(), check(*a))[1]))
                        elif when == "the spindle turns":
                            self.at_spindle = edit
                        else:
                            mode = self.cmd.mode
                            self.cmd.mode = lambda m, edit=edit, mode=mode: (mode(m), edit() if m == linuxcnc.MODE_AUTO else None)[0]
                        gw_start._run_basis = None
                        with mock.patch.object(self, "prepare", lambda _w, b=begin: b):
                            r = self.run_with(way)
                        self.assertEqual((r["ok"], self.sent), (False, out), r)
                        self.assertIn(said, r["error"])
                        self.assertIn("confirm Run from line again", r["error"])
                        rb = gw_start._run_basis
                        self.assertEqual(rb and (rb["state"], rb["refused"]), ("unsent", "text") if out or "no spindle" in when else None)

    def test_an_interpreter_busy_at_the_record_starts_nothing(self):
        """Codex R851 MT-I369: the last reading of the text fell away with the
        record, and the write saw the interpreter idle again."""
        for way in ("direct", "retract"):
            for spindle in (True, False):
                with self.subTest(way=way, spindle=spindle):
                    self.doCleanups()
                    self.setUp()
                    self.st.position = (0.0,) * 9
                    if not spindle:
                        real_start = self.start
                        self.start = lambda action, spindle_dir=None, spindle_speed=None, **over: real_start(action, **over)
                        self.addCleanup(lambda: vars(self).pop("start", None))
                    begin, real = self.prepare(way), gw_start._begin_run_basis

                    async def busy(*a, real=real, **k):
                        self.st.interp_state = linuxcnc.INTERP_READING
                        try:
                            return await real(*a, **k)
                        finally:
                            self.st.interp_state = linuxcnc.INTERP_IDLE
                    gw_start._run_basis = None
                    with mock.patch.object(gw_start, "_begin_run_basis", busy), \
                            mock.patch.object(self, "prepare", lambda _w, b=begin: b):
                        r = self.run_with(way)
                    self.assertEqual((r["ok"], self.sent), (False, [FWD, OFF] if spindle else []), r)
                    self.assertIn(gw_start._STEP_STATE_CHANGED, r["error"])
                    self.assertIsNone(gw_start._run_basis)

    def test_a_new_preview_of_the_same_text_is_no_other_program(self):
        for way in ("direct", "retract"):
            with self.subTest(way=way):
                self.doCleanups()
                self.setUp()
                self.st.position = (0.0,) * 9
                begin = self.prepare(way)
                self.at_spindle = lambda: setattr(gw_state._bulk, "preview_version", 11)
                with mock.patch.object(self, "prepare", lambda _w, b=begin: b):
                    r = self.run_with(way)
                self.assertEqual((r["ok"], self.sent), (True, [FWD, "auto"]), r)

    def test_the_entry_is_in_the_unit_that_was_in_effect(self):
        """Codex R849 MT-I367: X1 Y2 went out in inches and was looked for in mm."""
        for word, first, runs_in in ((None, 2, 2), (None, 1, 1), ("G20", 2, 1), ("G21", 1, 2), ("G20", 1, 1)):
            entry = {"x": 1.0, "y": 2.0, "wcs": None, "units": word}
            line = (word + " " if word else "") + "G90 G0 X1.0000 Y2.0000"
            scale = 25.4 if runs_in == 1 else 1.0
            there = dict(program_units=runs_in, position=(scale, 2 * scale) + (0.0,) * 7)
            other = dict(program_units=3 - runs_in)
            whole = ["G53 G0 Z0", line, FWD, "auto"]

            def run(write, line_prepares=entry, first=first, there=there, **kw):
                with mock.patch.object(self, "prepare", lambda _w: lambda: gateway._rfl_sequence(2, 0, True, "forward", 1000, line_prepares)):
                    return self.moved_before(write, first=dict(program_units=first), **{"at_entry": there, **kw})
            with self.subTest(word=word, first=first):
                r = run("auto")
                self.assertTrue(r["ok"], r)
                self.assertEqual(self.sent, whole)
                for change in (dict(program_units=3 - first), dict(program_units=None)):    # another page's G20 before the line
                    r = run(line, stat=change)
                    self.assertEqual((r["ok"], self.sent), (False, whole[:1]), r)
                r = run("G53 G0 Z0", at_entry={**there, **other})                           # not the one the line went out in
                self.assertIn("Program unit", r["error"])
                self.assertEqual(self.sent, whole[:2])
                r = run(FWD, stat=other)
                self.assertIn("Program unit", r["error"])
                self.assertEqual(self.sent, whole[:2])

    def test_the_measurement_changes_the_tool_and_nothing_else(self):
        new = dict(tool_in_spindle=5, tool_offset=(0.0, 0.0, 62.0) + (0.0,) * 6)
        old = dict(tool_in_spindle=3, tool_offset=(0.0, 0.0, 45.0) + (0.0,) * 6)
        r = self.moved_before("auto", first=old, at_measure=new)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.sent, self.SEQUENCE)
        for change, why in ((dict(g5x_offset=(0.0, 0.0, 10.0) + (0.0,) * 6), "Work offsets changed"), (dict(g5x_index=2), "Work offsets changed"),
                            (dict(program_units=1), "Program unit"), (dict(rotation_xy=None), "unit not read")):
            with self.subTest(change=change):
                r = self.moved_before("T5 M600", first=old, at_measure={**new, **change})
                self.assertIn(why, r["error"])
                self.assertEqual(self.sent, ["T5 M600"])

    def test_a_frame_not_read_starts_nothing(self):
        for name in ("tool_in_spindle", "tool_offset", "g5x_index", "program_units"):
            with self.subTest(name=name):
                self.doCleanups()
                self.setUp()
                setattr(self.st, name, None)
                r = self.run_with("sequence")
                self.assertEqual((r["ok"], self.sent), (False, []), r)
                self.assertIn("unit not read", r["error"])

    def test_the_entry_holds_for_the_system_its_line_went_out_in(self):
        """Codex R847 MT-I363: changed while the line ran, though X/Y fits it."""
        entry = self.SEQUENCE[3]
        other = dict(g5x_index=2, g5x_offset=(10.0,) + (0.0,) * 8, position=(25.0, 25.0) + (0.0,) * 7)
        r = self.moved_before("T5 M600", at_entry=other)
        self.assertFalse(r["ok"], r)
        self.assertIn("Work offsets changed", r["error"])
        self.assertEqual(self.sent, [*self.SEQUENCE[:4], "#3116=0"])
        self.ended_before(entry, self.moved_before(entry, stat=dict(rotation_xy=None)), "unit not read")

    def test_a_named_system_that_is_active_already_is_held_whole(self):
        """Codex R848 MT-I364: naming G54 gave up what its line went out with."""
        def z(v):
            return (0.0, 0.0, v) + (0.0,) * 6
        with mock.patch.object(type(self), "WCS", "G54"):
            named = ["G54 G90 G0 X15.0000 Y25.0000" if "G90" in str(s) else s for s in self.SEQUENCE]
            self.assertTrue(self.moved_before("auto")["ok"])
            self.assertEqual(self.sent, named)
            for change, why in ((dict(g5x_offset=z(10.0)), "Work offsets changed"), (dict(g92_offset=z(10.0)), "Work offsets changed"),
                                (dict(tool_offset=z(70.0)), "Tool or its"), (dict(tool_in_spindle=6), "Tool or its")):
                with self.subTest(change=change):
                    r = self.moved_before("T5 M600", at_entry=change)
                    self.assertIn(why, r["error"])
                    self.assertEqual(self.sent, [*named[:4], "#3116=0"])

    def test_a_turned_work_system_is_no_reason_to_stop(self):
        turned = dict(rotation_xy=90.0, g5x_offset=(40.0, 10.0) + (0.0,) * 7)      # its X15 Y25 is machine 15 / 25
        r = self.moved_before("auto", first=turned)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.sent, self.SEQUENCE)

    def test_a_named_system_is_the_entrys(self):
        # G55's own values come with it: its X15 Y25 is machine 15 / 25
        up = dict(g5x_index=2, g5x_offset=(40.0, 10.0, 10.0) + (0.0,) * 6, rotation_xy=90.0)
        with mock.patch.object(type(self), "WCS", "G55"):
            named = ["G55 G90 G0 X15.0000 Y25.0000" if "G90" in str(s) else s for s in self.SEQUENCE]
            r = self.moved_before("auto", at_entry=up)                     # the line itself switches to it
            self.assertTrue(r["ok"], r)
            self.assertEqual(self.sent, named)
            r = self.moved_before("T5 M600")                               # it did not come up
            self.assertIn("Work offsets changed", r["error"])
            self.assertEqual(self.sent, [*named[:4], "#3116=0"])
            for change, why in ((dict(g92_offset=(0.0, 0.0, 10.0) + (0.0,) * 6), "Work offsets changed"), (dict(tool_in_spindle=6), "Tool or its"),
                                (dict(tool_offset=(0.0, 0.0, 70.0) + (0.0,) * 6), "Tool or its")):
                with self.subTest(change=change):                          # what no switch of system brings
                    r = self.moved_before("T5 M600", at_entry={**up, **change})
                    self.assertIn(why, r["error"])
                    self.assertEqual(self.sent, [*named[:4], "#3116=0"])
            r = self.moved_before("auto", at_entry=up, stat=dict(g5x_index=1))
            self.assertIn("Work offsets changed", r["error"])
            self.assertNotIn("auto", self.sent)

    def test_z_where_the_retract_may_end_goes_on(self):
        for write in list(self.HEIGHT)[1:]:
            for z in (-0.4, 5.0):
                with self.subTest(write=write, z=z):
                    r = self.moved_before(write, z)
                    self.assertTrue(r["ok"], r)
                    self.assertEqual(self.sent, self.SEQUENCE)

    def test_a_rotary_off_zero_stops_the_measuring_line_alone(self):
        """Turned since the handler's look: no tool is measured there. Behind the
        measurement the table may stand anywhere."""
        turned = (0.0,) * 5 + (90.0, 0.0, 0.0, 0.0)
        self.st.actual_position = turned
        r = self.run_with("sequence")
        self.assertEqual((r["ok"], r["error"], self.sent), (False, "Rotary axes to 0 first", []))
        self.doCleanups()
        self.setUp()
        real = self.cmd.mdi

        def mdi(line):
            real(line)
            self.st.actual_position = turned
        self.cmd.mdi = mdi
        self.assertTrue(self.run_with("sequence")["ok"])
        self.assertEqual(self.sent, self.SEQUENCE)

    def test_an_on_that_is_on_its_way_is_waited_for(self):
        """The operator's answer behind the measurement: a moment later it is
        settled, and the run goes on. Unanswered, the step refuses."""
        for settles in (True, False):
            with self.subTest(settles=settles):
                self.doCleanups()
                self.setUp()
                asked = []

                def coming(asked=asked, settles=settles):
                    if "#3116=5" not in self.sent:
                        return False
                    asked.append(1)
                    return not settles or len(asked) < 4
                with link_fixture.replaced(_comp_coming=coming, _COMP_ANSWER_S=3.0 if settles else 0.2):
                    r = self.run_with("sequence")
                if settles:
                    self.assertTrue(r["ok"], r)
                    self.assertEqual(self.sent, self.SEQUENCE)
                else:
                    self.assertIn("switching on", r["error"])
                    self.assertEqual(self.sent, ["T5 M600", "#3116=5", "#3116=0"])


if __name__ == "__main__":
    unittest.main()
