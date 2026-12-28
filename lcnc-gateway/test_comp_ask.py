"""The surface compensation's questions (surface map stage 2): what opens and
ends one (comp_ask.py, pure), and what an answer does at the gateway — switch,
see it on the machine, go on, in this order."""
import asyncio
import itertools
import re
import threading
import time
import unittest
import unittest.mock
from dataclasses import replace
from pathlib import Path

import comp_proof
import gateway
import gw_state
import gw_lane
import link_fixture
import linuxcnc
import test_button_gates as base
from comp_ask import AGAIN, BACK, DRAIN_LOOKS, END, MEASURE, CompAsks
from command_policy import COMMAND_GATES, COMP_COMING, COMP_HALTED, GATE_REQUIREMENTS, THREE_AXIS_ONLY, gate_refusal
from link_fixture import current
from test_command_policy import state

HALT1, HALT2 = "WEBUI_COMP_HALT=1 T5.000000", "WEBUI_COMP_HALT=2 T5.000000"
ROUTINE = Path(__file__).parents[1] / "subroutines/tool_length_probe/tool_touch_off.ngc"


def cyc(a, state, *messages, comp_on=True, program=True, on_map=7.0):
    """One status cycle: `state` idle | run | paused | unread."""
    a.step(idle=None if state == "unread" else state == "idle", paused=state == "paused", program=program, comp_on=comp_on, on_map=on_map)
    return [a.message(m, on_map) for m in messages]


class TestTheQuestion(unittest.TestCase):
    def kind(self, a, paused=True):
        s = a.shown(paused)
        return s and s["kind"]

    def test_the_routines_messages_are_the_ones_read_here(self):
        said = re.findall(r"\(DEBUG, (WEBUI_COMP_HALT=.*)\)", ROUTINE.read_text())
        self.assertEqual(said, ["WEBUI_COMP_HALT=1 T#<tool_selected>", "WEBUI_COMP_HALT=2 T#<tool_selected>"])
        a = CompAsks()
        for text, want in ((HALT1, (MEASURE, 5)), (HALT2, (AGAIN, 5)), ("WEBUI_COMP_HALT=1", (MEASURE, None))):
            self.assertTrue(a.message(text, 1.0))
            self.assertEqual((a.now.kind, a.now.tool), want)
        for other in ("WEBUI_COMP_HALT=3", "say WEBUI_COMP_HALT=1", "", None):
            self.assertFalse(a.message(other, 1.0), other)

    def test_a_halt_is_shown_while_the_program_stands_and_ends_with_its_pause(self):
        a = CompAsks()
        cyc(a, "run")
        self.assertEqual(cyc(a, "run", "hello", HALT1), [False, True])
        self.assertIsNone(self.kind(a, paused=False), "the message comes before its pause")
        cyc(a, "run")
        self.assertIsNotNone(a.now, "not paused yet is not gone on")
        cyc(a, "paused")
        self.assertEqual(self.kind(a), MEASURE)
        cyc(a, "run", comp_on=False)
        self.assertIsNone(a.now, "gone on, by whomever")
        cyc(a, "run", HALT2, comp_on=False, on_map=9.0)
        cyc(a, "paused", comp_on=False)
        self.assertEqual((self.kind(a), a.now.map), (AGAIN, 7.0), "the first stop's map")
        cyc(a, "idle", comp_on=False)
        self.assertIsNone(a.now, "aborted, the compensation is off: nothing to ask")

    def test_an_abort_at_the_first_halt_ends_in_the_question_at_the_end(self):
        a = CompAsks()
        cyc(a, "run", HALT1)
        cyc(a, "paused")
        first = a.now.id
        cyc(a, "idle")
        self.assertEqual(self.kind(a, paused=False), END)
        self.assertNotEqual(a.now.id, first)

    def test_an_abort_before_its_pause_was_seen_ends_it_too(self):
        a = CompAsks()
        cyc(a, "run", HALT1)
        cyc(a, "idle", comp_on=None)
        self.assertIsNone(a.now)

    def test_a_map_not_read_at_the_first_stop_is_taken_while_it_stands(self):
        a = CompAsks()
        cyc(a, "run", HALT1, on_map=None)
        cyc(a, "paused", on_map=None)
        cyc(a, "paused", on_map=7.0)
        asked = a.now
        cyc(a, "paused", on_map=9.0)
        self.assertIs(a.now, asked, "the same question")
        cyc(a, "run", on_map=None)
        cyc(a, "run", HALT2, comp_on=False, on_map=None)
        self.assertEqual((a.now.kind, a.now.map), (AGAIN, 7.0))
        a = CompAsks()
        cyc(a, "run", HALT1, on_map=None)
        cyc(a, "paused", on_map=None)
        cyc(a, "run", comp_on=False, on_map=None)
        cyc(a, "run", comp_on=False, on_map=9.0)
        cyc(a, "run", HALT2, comp_on=False, on_map=9.0)
        self.assertIsNone(a.now.map, "gone on: what comes later is no first stop's")

    def off_for(self, *cycles, comp_on=False):
        """Switched off for T5's measurement, then gone on."""
        a = CompAsks()
        cyc(a, "run", HALT1)
        cyc(a, "paused")
        a.switched(a.now)
        cyc(a, "paused", comp_on=comp_on)
        a.answered(a.now)
        cyc(a, "run", comp_on=comp_on)
        for c in cycles:
            cyc(a, c, comp_on=False)
        return a

    def test_stopped_during_the_measurement_it_is_asked_back(self):
        """A failed probe, an abort at the M6, an E-Stop: the compensation is
        off since the answer, and the job is not started without it unseen
        (Fable F1)."""
        a = self.off_for("idle")
        self.assertEqual((self.kind(a, paused=False), a.now.tool, a.now.map), (BACK, 5, 7.0))
        asked = a.now
        cyc(a, "idle", comp_on=False)
        self.assertIs(a.now, asked)
        a.answered(asked)
        cyc(a, "idle", comp_on=False)
        self.assertIsNone(a.now, "asked once")
        for then, on in (("idle", True), ("run", False)):
            a = self.off_for("idle")
            cyc(a, then, comp_on=on)
            self.assertIsNone(a.now, then)

    def test_a_measurement_brought_to_its_end_is_not_asked_back(self):
        a = self.off_for()
        cyc(a, "run", HALT2, comp_on=False)
        cyc(a, "paused", comp_on=False)
        a.answered(a.now)       # without
        cyc(a, "run", comp_on=False)
        cyc(a, "idle", comp_on=False)
        self.assertIsNone(a.now)

    def test_an_abort_while_the_offset_drains_asks_back_not_whether_it_stays(self):
        a = self.off_for(comp_on=True)
        for _ in range(3):
            cyc(a, "idle", comp_on=True)
            self.assertIsNone(a.now, "its OFF is on the way")
        cyc(a, "idle", comp_on=False)
        self.assertEqual(self.kind(a, paused=False), BACK)
        a = self.off_for(comp_on=True)
        for _ in range(DRAIN_LOOKS + 1):
            cyc(a, "idle", comp_on=True)
        self.assertEqual(self.kind(a, paused=False), END, "it did not go off yet")

    def test_an_off_that_comes_late_is_asked_back_all_the_same(self):
        """Codex R825 MT-I319: the question at the end meanwhile, answered or
        not, does not forget what the OFF was for."""
        for keep in (False, True):
            a = self.off_for(comp_on=True)
            for _ in range(DRAIN_LOOKS + 1):
                cyc(a, "idle", comp_on=True)
            if keep:
                a.answered(a.now)
                cyc(a, "idle", comp_on=True)
                self.assertIsNone(a.now)
            cyc(a, "idle", comp_on=False)
            self.assertEqual((self.kind(a, paused=False), a.now.tool, a.now.map), (BACK, 5, 7.0), keep)

    def test_what_is_decided_later_ends_what_an_off_was_for(self):
        """The switch by hand, on or off, and another program's own stop."""
        for then in (lambda a: a.switched(), lambda a: a.message(HALT1, 9.0)):
            a = self.off_for(comp_on=True)
            then(a)
            for on in (True, False):
                cyc(a, "idle", comp_on=on)
            self.assertNotEqual(a.now and a.now.kind, BACK)

    def test_the_end_asks_once_after_a_program_with_the_compensation_on(self):
        a = CompAsks()
        cyc(a, "idle")
        self.assertIsNone(a.now, "nothing ran")
        cyc(a, "run", program=False)
        cyc(a, "idle")
        self.assertIsNone(a.now, "an MDI line is no program")
        cyc(a, "run")
        cyc(a, "unread")
        self.assertIsNone(a.now)
        cyc(a, "idle", comp_on=None)
        self.assertIsNone(a.now, "unread is no ON")
        cyc(a, "idle")
        self.assertEqual(self.kind(a, paused=False), END)
        asked = a.now
        cyc(a, "idle")
        self.assertIs(a.now, asked)
        a.answered(asked)
        cyc(a, "idle")
        self.assertIsNone(a.now, "answered once")

    def test_the_end_leaves_with_an_off_and_with_the_next_program(self):
        for then, on in (("idle", False), ("run", True)):
            a = CompAsks()
            cyc(a, "run")
            cyc(a, "idle")
            cyc(a, then, comp_on=on)
            self.assertIsNone(a.now, then)

    def test_an_answer_ends_only_its_own_question(self):
        a = CompAsks()
        a.message(HALT1, 1.0)
        old = a.now
        a.message(HALT2, 1.0)
        a.answered(old)
        self.assertEqual(a.now.kind, AGAIN)


class TestTheProof(unittest.TestCase):
    """comp_proof.py: number 9 is this ON for map 7, number 8 this OFF."""

    def run_(self, want, *frames, tol=0.001):
        """`frames`: (at, over) or (at, over, conn); the time it was proven."""
        p = comp_proof.CompProof(8 if want is None else 9, want, tol)
        up = {"comp_on_done": 9, "comp_map_on": 7, "z_eoffset_enable": True, "z_eoffset": -0.4}
        down = {"comp_on_done": 8, "comp_map_on": 0, "z_eoffset_enable": False, "z_eoffset": 0.0}
        for f in frames:
            fr = f and comp_proof.Frame({**(down if want is None else up), **f[1]}, f[0], f[2] if len(f) > 2 else 1)
            p.look(fr)
            if p.proven(fr, f[0] if f else 0.0):
                return f[0], p, fr
        return None

    @staticmethod
    def every(start, end, over=None, conn=1):
        return [(start + i / 30, over or {}, conn) for i in range(round((end - start) * 30) + 1)]

    def test_an_on_stands_still_and_an_off_is_seen_twice(self):
        self.assertAlmostEqual(self.run_(7, *self.every(0, 1))[0], 0.3, delta=0.04)
        self.assertEqual(self.run_(None, *self.every(0, 1))[0], 1 / 30)

    def test_what_is_no_proof(self):
        still = self.every(0, 0.2)
        for name, want, frames in (
                ("the same one again", 7, [(1.0, {})] * 20), ("the same OFF again", None, [(1.0, {})] * 20),
                ("a hole", 7, [*still, *self.every(0.4, 0.6)]), ("another connection", 7, [*still, *self.every(7 / 30, 0.4, conn=2)]),
                ("no reader between", 7, [*still, None, *self.every(7 / 30, 0.4)]),
                ("moving", 7, [(i / 30, {"z_eoffset": -0.01 * i}) for i in range(30)]),
                ("creeping", 7, [(i / 30, {"z_eoffset": -0.0002 * i}) for i in range(30)]),
                ("another number", 7, self.every(0, 1, {"comp_on_done": 11})), ("another map", 7, self.every(0, 1, {"comp_map_on": 8})),
                ("not up", 7, self.every(0, 1, {"z_eoffset_enable": False})), ("no height", 7, self.every(0, 1, {"z_eoffset": None})),
                ("an OFF not answered", None, self.every(0, 1, {"comp_on_done": 6})), ("a map still on", None, self.every(0, 1, {"comp_map_on": 7})),
                ("an offset left", None, self.every(0, 1, {"z_eoffset": 0.002})), ("an enable not read", None, self.every(0, 1, {"z_eoffset_enable": None}))):
            with self.subTest(name):
                self.assertIsNone(self.run_(want, *frames))
        self.assertIsNone(self.run_(None, *self.every(0, 1, {"z_eoffset": 0.0005}), tol=0.001 / 25.4), "an inch machine")

    def test_still_so_is_asked_of_the_picture_of_now(self):
        at, p, last = self.run_(7, *self.every(0, 1))
        self.assertTrue(p.proven(last, at))
        self.assertFalse(p.proven(None, at))

        def later(dt, over=None, conn=1):
            return comp_proof.Frame({**last.snap, **(over or {})}, at + dt, conn)
        self.assertTrue(p.proven(later(0.03), at + 0.03), "one the look has not come to")
        for over, conn in (({"z_eoffset": -0.3}, 1), ({"comp_on_done": 10}, 1), ({"z_eoffset_enable": False}, 1), ({}, 2)):
            self.assertFalse(p.proven(later(0.03, over, conn), at + 0.03), (over, conn))
        # Codex R827 MT-I324: behind a hole the same picture is no proof, nor is an old one
        self.assertFalse(p.proven(later(0.24), at + 0.24))
        self.assertFalse(p.proven(last, at + 0.24))
        p.look(later(0.24))
        self.assertFalse(p.proven(later(0.24), at + 0.24), "it begins anew")

    def test_one_the_reader_numbered_and_nobody_saw_is_a_hole(self):
        def run(numbers):
            p, f = comp_proof.CompProof(9, 7, 0.001), None
            for i, n in enumerate(numbers):
                f = comp_proof.Frame({"seq": n, "comp_on_done": 9, "comp_map_on": 7, "z_eoffset_enable": True, "z_eoffset": -0.4}, i / 30, 1)
                p.look(f)
            return p, f
        whole, last = run(range(50, 62))
        self.assertTrue(whole.proven(last, last.at))
        for step, want in ((1, True), (2, False)):
            then = last._replace(snap={**last.snap, "seq": 61 + step}, at=last.at + 0.03)
            self.assertIs(whole.proven(then, then.at), want, "one the look has not come to")
        holed, last = run([*range(50, 56), *range(57, 63)])
        self.assertFalse(holed.proven(last, last.at))

    def test_an_offs_answer_is_no_ons_whatever_map_is_still_on(self):
        """Codex R827 MT-I323: an OFF is answered before its map is off Z."""
        p = comp_proof.CompProof(24, 7, 0.001)
        for i in range(30):
            f = comp_proof.Frame({"comp_on_done": 24, "comp_map_on": 7, "z_eoffset_enable": True, "z_eoffset": -0.4}, i / 30, 1)
            p.look(f)
            self.assertFalse(p.proven(f, f.at))


OFF = {"compensation_enable": False}
ON = {"compensation_enable": True, "compensation_map": 7, "compensation_halted": True}      # for the program that stands
ON_IDLE = {**ON, "compensation_halted": False}
#: the word the routine goes on by: on again, without
GO_ON, GO_OFF, GO_BACK = ("go", True), ("go", False), ("go", None)
CONTROLLER_RESTS = True


class TestTheAnswer(base._Handlers):
    """The HAL, the pin and the offset are stood in; the order of what goes
    out is the point: `out` holds the HAL messages and the resume."""

    def setUp(self):
        super().setUp()
        self.asks, self.out, self.hal = CompAsks(), [], {"z_eoffset_enable": True, "z_eoffset": -0.4, "comp_map_on": 7, "comp_on_done": 3, "comp_go": 0}
        self.follows, self.answer, self.map, self.homing = True, True, {"id": 7, "earlier": False}, 1

        def hal_send(m):
            if "compensation_go" in m:
                self.out.append(("go", m["compensation_go"] % 2 == 1 if m["compensation_go"] else None))
                if self.answer is True and self.follows:
                    self.hal["comp_go"] = m["compensation_go"]
                return self.answer
            on, number = m["compensation_enable"], m["compensation_number"]
            self.assertEqual(number % 2, on)
            self.out.append({k: v for k, v in m.items() if k != "compensation_number"})
            if self.answer is True:
                self.hal.update(comp_go=0, comp_on_done=number, comp_map_on=m["compensation_map"] if on else 0)
                if self.follows:
                    self.hal.update(z_eoffset_enable=on, z_eoffset=-0.4 if on else 0.0)
            return self.answer
        auto = self.cmd.auto

        def resume(*a):
            self.out.append(("auto", *a))
            return auto(*a)
        self.cmd.auto = resume
        for name, value in (("_comp_asks", self.asks), ("_hal_send", hal_send), ("_surface_map_now", {"v": self.map}),
                            ("_reader_fresh_snapshot", lambda: dict(self.hal)), ("_COMP_PROOF_S", 0.2), ("_COMP_PINS_S", 0.02), ("_COMP_WORD_BACK_S", 0.2),
                            ("_reader_current_now", lambda: (dict(self.hal), time.monotonic())),
                            ("_hal_pin_vars", lambda: True), ("_comp_open", None), ("_comp_owed", None), ("_comp_since", 0.0),
                            ("_map_session", lambda: self.homing)):
            p = unittest.mock.patch.object(link_fixture.home(name), name, value)
            p.start()
            self.addCleanup(p.stop)
        p = unittest.mock.patch.object(comp_proof, "QUIET_S", 0.05)
        p.start()
        self.addCleanup(p.stop)

    def halt(self, text):
        self.asks.message(HALT1, (7, self.homing))
        if text is HALT2:
            self.asks.message(HALT2, (0, self.homing))
            self.hal.update(z_eoffset_enable=False, z_eoffset=0.0, comp_map_on=0)
        stat = current().stat
        stat.task_mode, stat.interp_state, stat.paused = linuxcnc.MODE_AUTO, linuxcnc.INTERP_PAUSED, True

    def say(self, choice, ask=None, paused=True, **kw):
        over = dict(interp_state=linuxcnc.INTERP_PAUSED, paused=True) if paused else {}
        return self._send({"cmd": "comp_answer", "ask": self.asks.now.id if ask is None else ask, "choice": choice}, **over, **kw)

    RESUME = ("auto", linuxcnc.AUTO_RESUME)

    def test_each_answer_switches_first_and_goes_on_after(self):
        for text, choice, want in ((HALT1, "off", [OFF, self.RESUME]), (HALT2, "without", [OFF, GO_OFF, self.RESUME]),
                                   (HALT2, "on", [ON, GO_ON, self.RESUME])):
            with self.subTest(choice=choice):
                self.out.clear()
                self.halt(text)
                self.assertEqual(self.say(choice), {"ok": True})
                self.assertEqual(self.out, want)
                self.assertIsNone(self.asks.now)

    def test_not_seen_on_the_machine_is_not_gone_on_with(self):
        self.follows = False
        for text, choice, error in ((HALT1, "off", "Compensation not off yet — try again"),
                                    (HALT2, "on", "Compensation not on yet — try again")):
            self.out.clear()
            self.halt(text)
            self.assertEqual(self.say(choice), {"ok": False, "error": error})
            self.assertNotIn(self.RESUME, self.out)
            self.assertIsNotNone(self.asks.now, "the question stands")

    def test_a_pin_down_with_an_offset_left_is_not_off(self):
        self.follows = False
        self.halt(HALT1)
        self.hal.update(z_eoffset_enable=False, z_eoffset=-0.1)
        self.assertFalse(self.say("off")["ok"])
        self.assertNotIn(self.RESUME, self.out)

    def test_an_offset_still_moving_is_not_on(self):
        self.follows = False
        # every value once, and every value twice: one reading seen by two
        # looks in a row (the reader sends at 30 Hz) is no standstill
        for looks in (1, 2):
            self.halt(HALT2)
            n = [0]

            def snap():
                n[0] += 1
                return {**self.hal, "z_eoffset_enable": True, "z_eoffset": -0.01 * (n[0] // looks)}, time.monotonic()
            with unittest.mock.patch.object(gw_state, "_reader_current_now", snap):
                self.assertEqual(self.say("on")["error"], "Compensation not on yet — try again", looks)
            self.assertEqual(self.out, [ON])
            self.out.clear()

    def test_undelivered_goes_no_further(self):
        self.answer = False
        self.halt(HALT1)
        self.assertEqual(self.say("off"), {"ok": False, "error": "Compensation not sent — try again"})
        self.assertEqual(self.out, [OFF])

    def test_another_map_comes_not_back_on(self):
        for now, error in (({"id": 8, "earlier": False}, gateway._MAP_CHANGED), (None, gateway._NO_MAP)):
            self.out.clear()
            self.halt(HALT2)
            with unittest.mock.patch.object(gateway, "_surface_map_now", {"v": now}):
                self.assertEqual(self.say("on"), {"ok": False, "error": error})
            self.assertEqual(self.out, [])

    def test_a_map_never_read_is_said_to_be_that(self):
        self.halt(HALT2)
        with unittest.mock.patch.object(gw_state._comp_asks, "now", replace(gw_state._comp_asks.now, map=None)):
            self.assertEqual(self.say("on"), {"ok": False, "error": gateway._MAP_WAS_NOT_READ})
            self.assertEqual(self.out, [])
            self.assertTrue(self.say("without")["ok"])

    def test_an_earlier_map_comes_back_on_unless_homed_since(self):
        """Its part was confirmed when it was switched on; a homing since then
        is a new question, and the switch's."""
        self.map["earlier"] = True
        self.halt(HALT2)
        self.assertEqual(self.say("on"), {"ok": True})
        self.out.clear()
        self.halt(HALT2)
        self.homing += 1
        self.assertEqual(self.say("on"), {"ok": False, "error": gateway._MAP_EARLIER})
        self.assertEqual(self.out, [])

    def test_a_component_that_does_not_answer_goes_no_further(self):
        """No second ON on top of the first, however long it takes: an OFF is
        the way out, and it is the operator's (Codex R826 MT826-02)."""
        self.halt(HALT2)
        with unittest.mock.patch.object(gw_state, "_hal_send", lambda m: self.out.append(m) or True):
            self.assertEqual(self.say("on"), {"ok": False, "error": "Compensation not on yet — try again"})
            self.assertEqual(self.say("on"), {"ok": False, "error": gateway._COMP_SWITCHING})
            self.assertFalse(gateway._comp_unanswered())
            gw_state._comp_since -= gateway._COMP_ANSWER_S
            self.assertTrue(gateway._comp_unanswered())
            self.assertEqual(self.say("on"), {"ok": False, "error": gateway._COMP_SILENT})
            self.assertEqual([m["compensation_enable"] for m in self.out], [True])
        self.out.clear()
        self.assertEqual(self.say("without"), {"ok": True})
        self.assertEqual(self.out, [OFF, GO_OFF, self.RESUME])

    def frames(self, frame):
        """`frame(n)`: what the reader's n-th look since now finds."""
        n = itertools.count()
        p = unittest.mock.patch.object(gw_state, "_reader_current_now", lambda: frame(next(n)))
        p.start()
        self.addCleanup(p.stop)
        return p

    def test_one_picture_looked_at_again_proves_nothing(self):
        """Codex R825 MT-I316: the reader stopped right after the answer; its
        last picture is no standstill, however long it is looked at."""
        self.halt(HALT2)
        at = time.monotonic() + 0.05
        self.frames(lambda _n: (dict(self.hal), at))
        self.assertEqual(self.say("on")["error"], "Compensation not on yet — try again")
        self.assertEqual(self.out, [ON])

    def test_what_was_so_before_it_was_asked_proves_nothing(self):
        """Delivered, not answered: an OFF is no OFF yet though the pins say so."""
        self.halt(HALT2)
        with unittest.mock.patch.object(gw_state, "_hal_send", lambda m: self.out.append(m) or True):
            self.assertEqual(self.say("without")["error"], "Compensation not off yet — try again")
        self.assertEqual(len(self.out), 1)

    def test_proven_and_gone_again_goes_nowhere(self):
        """Asked in the write's own thread: the last picture is the one that counts."""
        for spoil in ({"z_eoffset_enable": False, "z_eoffset": 0.0, "comp_map_on": 0}, {"z_eoffset": -0.2}, {"comp_on_done": 99}, {"comp_go": 0}):
            self.out.clear()
            self.halt(HALT2)
            plain = gw_lane._cmd_blocking

            async def late(*a, **kw):
                self.hal.update(spoil)
                return await plain(*a, **kw)
            with unittest.mock.patch.object(gw_lane, "_cmd_blocking", late):
                self.assertEqual(self.say("on"), {"ok": False, "error": gateway._COMP_MOVED}, spoil)
            self.assertEqual(self.out, [ON, GO_ON, GO_BACK], "the word with it: no resume passes the stop on it")
            self.assertEqual(self.hal["comp_go"], 0)
            self.assertIsNotNone(self.asks.now)
            gw_state._comp_open = gw_state._comp_owed = None

    def test_a_hole_in_what_is_seen_after_the_proof_goes_nowhere(self):
        """Codex R827 MT-I324: 0.24 s without a frame, then the same picture."""
        for held in ("the resume", "the word"):
            self.out.clear()
            self.halt(HALT2)
            plain, stopped = gw_lane._cmd_blocking if held == "the resume" else gw_state._admitted_hal_write, [None]

            def frame():
                return dict(self.hal), stopped[0] or time.monotonic()

            async def late(*a, **kw):
                if held == "the resume" or "compensation_go" in a[0]:
                    stopped[0] = time.monotonic()
                    await asyncio.sleep(0.24)
                    stopped[0] = None
                return await plain(*a, **kw)
            name = "_cmd_blocking" if held == "the resume" else "_admitted_hal_write"
            with unittest.mock.patch.object(link_fixture.home(name), name, late), \
                    unittest.mock.patch.object(gw_state, "_reader_current_now", frame):
                self.assertEqual(self.say("on"), {"ok": False, "error": gateway._COMP_MOVED}, held)
            self.assertEqual(self.out, [ON, GO_ON, GO_BACK] if held == "the resume" else [ON])
            gw_state._comp_open = gw_state._comp_owed = None

    def at_the_end(self, change, before="the resume"):
        """The answer's ON with the reader's frames through the bridge; right
        before the write named, two buffered ones come at once: `change`,
        then as it was."""
        self.out.clear()
        self.halt(HALT2)
        bridge, send, resume, feeder = gw_state._hal_bridge, gw_state._admitted_hal_write, gw_lane._cmd_blocking, []

        def frame(over=None):
            bridge._reader_dispatch({**self.hal, "type": "snapshot", **(over or {})})

        async def feed():
            while True:
                frame()
                await asyncio.sleep(1 / 30)

        async def both():
            feeder[0].cancel()
            await asyncio.sleep(0.03)
            frame(change)
            frame()

        async def hal(msg, *a, **kw):
            if before == "the word" and "compensation_go" in msg:
                await both()
            out = await send(msg, *a, **kw)
            if msg.get("compensation_enable"):
                feeder.append(asyncio.create_task(feed()))
            return out

        async def late(*a, **kw):
            if before == "the resume":
                await both()
            return await resume(*a, **kw)
        with unittest.mock.patch.multiple(bridge, _reader_current=None, _reader_writer=object(), _reader_state=None), \
                link_fixture.replaced(_reader_current_now=bridge.reader_current, _admitted_hal_write=hal,
                                             _cmd_blocking=late, _COMP_PROOF_S=1.0):
            reply = self.say("on")
        gw_state._comp_open = gw_state._comp_owed = None
        return reply

    def test_every_frame_that_comes_in_is_looked_at(self):
        """Codex R828 MT-I324: two in one step of the loop, and whoever asks
        for the newest one sees the second."""
        self.assertEqual(self.at_the_end({}), {"ok": True}, "the control: two that say the same")
        for before in ("the word", "the resume"):
            for change in ({"z_eoffset": -0.45}, {"z_eoffset": None}, {"comp_map_on": 0}):
                with self.subTest(before=before, change=change):
                    self.assertFalse(self.at_the_end(change, before)["ok"])
                    self.assertNotIn(self.RESUME, self.out)
        self.assertEqual(gw_state._hal_bridge._reader_looks, [], "none looks on after its answer")

    def test_the_proof_and_the_word_are_of_one_frame(self):
        """Codex R828 MT-I324: Z moves between two looks of the write's thread."""
        self.halt(HALT2)
        plain, looks = gw_lane._cmd_blocking, []

        def frame():
            snap = dict(self.hal)
            if threading.current_thread() is not threading.main_thread():
                looks.append(1)
                if len(looks) > 1:
                    snap["z_eoffset"] = -0.45
            return snap, time.monotonic()

        async def late(*a, **kw):
            with unittest.mock.patch.object(gw_state, "_reader_current_now", frame):
                return await plain(*a, **kw)
        with unittest.mock.patch.object(gw_lane, "_cmd_blocking", late):
            self.assertTrue(self.say("on")["ok"])
        self.assertEqual(len(looks), 1)

    def test_a_word_not_gone_on_by_lets_nobody_past_the_stop(self):
        """Codex R828 MT-I325: another program's resume after the refusal, in
        the routine's own blocks."""
        import test_tool_touch_off_paths as routes
        self.halt(HALT2)
        plain, pins = gw_lane._cmd_blocking, []

        def as_pins(**over):
            h = {**self.hal, **over}
            return routes._pins(en=int(h["z_eoffset_enable"]), z=h["z_eoffset"], map=h["comp_map_on"],
                                number=h["comp_on_done"], done=h["comp_on_done"], go=h["comp_go"])

        async def moved(*a, **kw):
            pins.append(as_pins())
            self.hal["z_eoffset"] = -0.45
            return await plain(*a, **kw)
        with unittest.mock.patch.object(gw_lane, "_cmd_blocking", moved):
            self.assertEqual(self.say("on"), {"ok": False, "error": gateway._COMP_MOVED})
        for now, goes in ((pins[0], True), (as_pins(), False)):
            r = routes._Routine(routes._pins(**dict(routes.ON_NOW, map=7)), at_m0=lambda p: (p.clear(), p.update(routes._pins())))
            self.assertTrue(r.block("550"))
            r.at_m0 = lambda p, now=now: (p.clear(), p.update(now))
            self.assertIs(r.block("556"), goes, r.said)

    def test_the_word_goes_as_soon_as_its_proof_does(self):
        """… while it is awaited in the reader: no second proof is waited for."""
        self.halt(HALT2)
        plain = gw_state._hal_send

        def moved(m):
            if m.get("compensation_go"):
                self.out.append(GO_ON)
                self.hal["z_eoffset"] = -0.45
                return True
            return plain(m)
        with link_fixture.replaced(_hal_send=moved, _COMP_PROOF_S=30.0):
            self.assertEqual(self.say("on"), {"ok": False, "error": gateway._COMP_MOVED})
        self.assertEqual(self.out, [ON, GO_ON, GO_BACK])

    def test_a_word_that_stays_is_said(self):
        for answer in (False, True):
            self.out.clear()
            self.halt(HALT2)
            plain = gw_state._hal_send

            def stuck(m, answer=answer):
                if "compensation_go" in m and not m["compensation_go"]:
                    self.out.append(GO_BACK)
                    if not answer:      # not there yet, and what is behind it may still come
                        self.hal["comp_go"] = 0
                    return answer
                r = plain(m)
                if m.get("compensation_go"):
                    self.asks.now = None        # the program was aborted meanwhile
                return r
            with unittest.mock.patch.object(gw_state, "_hal_send", stuck):
                self.assertEqual(self.say("on"), {"ok": False, "error": gateway._COMP_WORD_LEFT})
            self.assertEqual(self.out, [ON, GO_ON, GO_BACK])
            gw_state._comp_open = gw_state._comp_owed = None

    def test_a_picture_read_before_it_was_taken_back_does_not_say_it_is_gone(self):
        self.halt(HALT2)
        plain, back = gw_state._hal_send, []

        def stuck(m):
            if "compensation_go" in m and not m["compensation_go"]:
                back.append(time.monotonic())
                return True
            r = plain(m)
            if m.get("compensation_go"):
                self.asks.now = None
            return r

        def now():
            early = bool(back) and time.monotonic() - back[0] < 0.01
            return {**self.hal, **({"comp_go": 0} if early else {})}, time.monotonic()
        with unittest.mock.patch.object(gw_state, "_hal_send", stuck), unittest.mock.patch.object(gw_state, "_reader_current_now", now):
            self.assertEqual(self.say("on"), {"ok": False, "error": gateway._COMP_WORD_LEFT})

    def test_a_word_not_read_any_more_is_not_one_taken_back(self):
        # what hal_reader leaves out of its picture (a failed read), and a word of somebody else's
        for left in ({}, {"comp_go": 99}):
            self.halt(HALT2)
            plain, back = gw_state._hal_send, []

            def stuck(m, back=back, plain=plain):
                if "compensation_go" in m and not m["compensation_go"]:
                    back.append(m)
                    return True
                r = plain(m)
                if m.get("compensation_go"):
                    self.asks.now = None
                return r

            def now(back=back, left=left):
                snap = {k: v for k, v in self.hal.items() if not (back and k == "comp_go")}
                return {**snap, **(left if back else {})}, time.monotonic()
            with link_fixture.replaced(_hal_send=stuck, _reader_current_now=now, _COMP_WORD_BACK_S=0.4):
                self.assertEqual(self.say("on"), {"ok": False, "error": gateway._COMP_WORD_LEFT}, left)
            gw_state._comp_open = gw_state._comp_owed = None

    def test_a_frame_and_its_connection_are_of_one_moment(self):
        class Bridge:
            reader_connection = 4
        bridge, moved = Bridge(), [True]

        def now():
            bridge.reader_connection += moved[0]
            return dict(self.hal), time.monotonic()
        with unittest.mock.patch.object(gw_state, "_hal_bridge", bridge), unittest.mock.patch.object(gw_state, "_reader_current_now", now):
            self.assertIsNone(gateway._comp_frame())
            moved[0] = False
            self.assertEqual(gateway._comp_frame().conn, 5)

    def test_a_cancelled_answer_takes_its_word_back(self):
        """An abort preempts it between the word and the resume."""
        self.halt(HALT2)

        async def cancelled(*_a, **_kw):
            raise asyncio.CancelledError
        with unittest.mock.patch.object(gw_lane, "_cmd_blocking", cancelled), self.assertRaises(asyncio.CancelledError):
            self.say("on")
        self.assertEqual(self.out, [ON, GO_ON, GO_BACK])

    def test_a_resume_that_may_be_out_or_not_takes_it_back_one_that_is_does_not(self):
        """Taken back under a resume that went: the routine ends at the top.
        Kept without one: somebody else's gets past."""
        for sent in (False, True):
            self.out.clear()
            self.halt(HALT2)
            plain = gw_lane._cmd_blocking

            async def broken(*a, sent=sent, plain=plain, **kw):
                if sent:
                    await plain(*a, **kw)
                raise OSError("no answer")
            with unittest.mock.patch.object(gw_lane, "_cmd_blocking", broken):
                try:
                    self.assertFalse(self.say("on")["ok"])
                except OSError:
                    pass
            self.assertEqual(self.out, [ON, GO_ON, self.RESUME] if sent else [ON, GO_ON, GO_BACK])
            gw_state._comp_open = gw_state._comp_owed = None

    def test_a_write_that_waits_for_its_turn_is_not_a_hole(self):
        """The frames go on meanwhile, and somebody looks at each."""
        self.halt(HALT2)
        plain = gw_lane._cmd_blocking

        async def late(*a, **kw):
            await asyncio.sleep(0.4)
            return await plain(*a, **kw)
        with unittest.mock.patch.object(gw_lane, "_cmd_blocking", late):
            self.assertEqual(self.say("on"), {"ok": True})
        self.assertEqual(self.out, [ON, GO_ON, self.RESUME])

    def test_a_switch_from_elsewhere_after_the_proof_goes_nowhere(self):
        """Another client's OFF, sent and not answered yet."""
        self.halt(HALT2)
        plain = gw_lane._cmd_blocking

        async def late(*a, **kw):
            gw_state._comp_open = 4242
            return await plain(*a, **kw)
        with unittest.mock.patch.object(gw_lane, "_cmd_blocking", late):
            self.assertEqual(self.say("on"), {"ok": False, "error": gateway._COMP_MOVED})
        self.assertNotIn(self.RESUME, self.out)

    def test_homed_while_it_is_awaited_goes_nowhere(self):
        """Codex R825 MT-I317: the map's homing is asked for at every write."""
        self.halt(HALT2)
        plain = gw_state._hal_send

        def homed(m):
            r = plain(m)
            self.homing += 1
            return r
        with unittest.mock.patch.object(gw_state, "_hal_send", homed):
            self.assertEqual(self.say("on"), {"ok": False, "error": gateway._MAP_EARLIER})
        self.assertEqual(self.out, [ON])

    def test_on_already_from_an_earlier_try_is_not_switched_again(self):
        """Its answer came later than the wait for it: the same switch goes on
        now, and no OFF or ON of its own moves Z under the question."""
        self.follows = False
        self.halt(HALT2)
        self.assertFalse(self.say("on")["ok"])
        self.hal.update(z_eoffset_enable=True, z_eoffset=-0.4)
        self.follows = True
        self.assertEqual(self.say("on"), {"ok": True})
        self.assertEqual(self.out, [ON, GO_ON, self.RESUME])
        # not by anybody's: an OFF is answered with the map still on Z (Codex
        # R827 MT-I323); nor by the ON of another stop's question
        earlier = self.hal["comp_on_done"]
        for number in (earlier + 1, earlier):
            self.out.clear()
            self.halt(HALT2)
            self.hal.update(z_eoffset_enable=True, z_eoffset=-0.4, comp_map_on=7, comp_on_done=number)
            self.assertEqual(self.say("on"), {"ok": False, "error": gateway._COMP_STILL_ON}, number)
            self.assertEqual(self.out, [])
        # nor by its own one with another switch since
        self.halt(HALT2)
        self.follows = False
        self.assertFalse(self.say("on")["ok"])
        self.out.clear()
        self.hal.update(z_eoffset_enable=True, z_eoffset=-0.4, comp_on_done=self.hal["comp_on_done"] + 1)
        self.assertEqual(self.say("on"), {"ok": False, "error": gateway._COMP_STILL_ON})
        self.assertEqual(self.out, [])
        self.follows = True
        # another map is on: not this one's
        self.out.clear()
        self.halt(HALT2)
        self.hal.update(z_eoffset_enable=True, z_eoffset=-0.4, comp_map_on=8)
        self.assertEqual(self.say("on"), {"ok": False, "error": gateway._COMP_STILL_ON})
        self.assertEqual(self.out, [])

    def test_no_word_for_the_routine_is_no_going_on(self):
        plain = gw_state._hal_send
        for answer, error in ((False, "Compensation not sent — try again"), (None, "Compensation unclear — check the display"), (True, "Compensation not off yet — try again")):
            self.out.clear()
            self.halt(HALT2)

            def send(m):
                if not m.get("compensation_go"):
                    return plain(m)
                self.out.append(GO_OFF)     # not seen in the reader either
                return answer
            with unittest.mock.patch.object(gw_state, "_hal_send", send):
                self.assertEqual(self.say("without"), {"ok": False, "error": error})
            self.assertEqual(self.out, [OFF, GO_OFF] if answer is False else [OFF, GO_OFF, GO_BACK], "it may have left")

    def test_a_routine_that_cannot_read_the_pins_gets_no_compensation(self):
        """HAL_PIN_VARS = 0: tool_touch_off.ngc would not see it is on."""
        self.halt(HALT2)
        with unittest.mock.patch.object(gateway, "_hal_pin_vars", lambda: False):
            self.assertEqual(self.say("on"), {"ok": False, "error": gateway._COMP_UNSEEN})
        self.assertEqual(self.out, [])

    def test_only_the_open_question_and_only_its_answers(self):
        self.halt(HALT1)
        self.assertEqual(self.say("off", ask=self.asks.now.id + 1), {"ok": False, "error": gateway._COMP_ASK_GONE})
        for wrong in ("on", "without", "keep"):
            self.assertEqual(self.say(wrong), {"ok": False, "error": "No answer to this question"})
        self.assertFalse(self.say("off", armed=False)["ok"])
        self.assertEqual(self.out, [])

    def test_a_question_that_ends_while_the_switch_is_awaited_resumes_nothing(self):
        self.follows = False
        self.halt(HALT1)
        real = asyncio.sleep

        async def ended(dt):
            self.asks.now = None
            self.hal.update(z_eoffset_enable=False, z_eoffset=0.0)
            await real(0)
        with unittest.mock.patch.object(gateway.asyncio, "sleep", ended):
            self.assertEqual(self.say("off"), {"ok": False, "error": gateway._COMP_ASK_GONE})
        self.assertNotIn(self.RESUME, self.out)

    def test_the_wait_ends_with_its_question(self):
        """An abort ends the question: the command lock is not held for the
        rest of the proof's time."""
        self.follows = False
        self.halt(HALT1)
        looks, real = [], asyncio.sleep

        async def ended(dt):
            looks.append(dt)
            self.asks.now = None
            await real(0)
        with unittest.mock.patch.object(gateway.asyncio, "sleep", ended):
            self.assertEqual(self.say("off"), {"ok": False, "error": gateway._COMP_ASK_GONE})
        self.assertLessEqual(len(looks), 2)

    def test_the_off_is_remembered_from_its_delivery(self):
        """An abort between the OFF and the resume: asked back all the same."""
        self.follows = False
        self.halt(HALT1)
        self.say("off")                                     # delivered, not seen
        cyc(self.asks, "idle", comp_on=False)
        self.assertEqual(self.asks.now.kind, BACK)
        self.answer = False
        self.halt(HALT1)
        self.asks._off_for = None
        self.say("off")                                     # not delivered
        cyc(self.asks, "idle", comp_on=False)
        self.assertIsNone(self.asks.now)

    def back(self):
        self.hal.update(z_eoffset_enable=False, z_eoffset=0.0, comp_map_on=0)
        self.asks.message(HALT1, (7, self.homing))
        self.asks.switched(self.asks.now)
        self.asks.answered(self.asks.now)
        cyc(self.asks, "idle", comp_on=False)

    def test_asked_back_it_comes_on_like_by_the_switch_or_stays_off(self):
        self.back()
        self.assertEqual(self.say("on", paused=False), {"ok": True})
        self.assertEqual(self.out, [ON_IDLE])
        self.assertIsNotNone(self.asks.now, "it ends with the pin")
        cyc(self.asks, "idle", comp_on=True)
        self.assertIsNone(self.asks.now)
        self.out.clear()
        self.back()
        with unittest.mock.patch.object(gateway, "_surface_map_now", {"v": None}):
            self.assertEqual(self.say("on", paused=False), {"ok": False, "error": gateway._NO_MAP})
        stat = current().stat
        homed, stat.homed = stat.homed, (0,) * 16
        self.assertFalse(self.say("on", paused=False)["ok"], "the switch's own class")
        stat.homed = homed
        self.assertEqual(self.out, [])
        self.out.clear()
        self.assertEqual(self.say("without", paused=False), {"ok": True})
        self.assertEqual(self.out, [])
        self.assertIsNone(self.asks.now)

    def test_a_reader_that_is_gone_is_named(self):
        self.follows = False
        self.halt(HALT1)
        with unittest.mock.patch.object(gw_state, "_reader_fresh_snapshot", lambda: None), \
                unittest.mock.patch.object(gw_state, "_reader_current_now", lambda: None):
            self.assertEqual(self.say("off"), {"ok": False, "error": "Compensation unknown — HAL reader stale"})

    def test_the_gates(self):
        paused = state(is_paused=True, is_idle=False, is_running=False)
        for ask, open_ in ((MEASURE, False), (AGAIN, False), (END, True), (BACK, True), (None, True)):
            for gate in ("resume", "step"):
                why = gate_refusal(gate, replace(paused, comp_ask=ask))
                self.assertEqual(why, None if open_ else COMP_HALTED, (gate, ask))
        for over, open_ in ((dict(comp_ask=MEASURE), True), (dict(comp_ask=END), True), (dict(comp_ask=BACK, is_paused=False, is_idle=True), True), (dict(comp_ask=None), False),
                            (dict(comp_ask=MEASURE, armed=False), False), (dict(comp_ask=END, armed=False), False),
                            (dict(comp_ask=AGAIN, is_paused=False, is_running=True), False)):
            self.assertEqual(gate_refusal("compAnswer", replace(paused, **over)) is None, open_, over)

    def test_the_gates_while_an_on_is_on_its_way(self):
        """What runs a program or an MDI line waits, or it runs without the
        correction asked for, or measures under it (Codex R825 MT-I315). What
        stops, stands or moves by hand does not."""
        idle = state(comp_coming=True)
        waits = {"ready", "run", "step", "machineFrame", "probeCycle", "toolMeasure", "goZero", "probe", "zero", "touchoff",
                 "touchoffRotary", "twpCapture", "surfaceComp"}
        self.assertEqual(COMMAND_GATES["set_compensation"], "idle", "an OFF is the way out")
        for gate in GATE_REQUIREMENTS:
            why = gate_refusal(gate, idle)
            if gate_refusal(gate, replace(idle, comp_coming=False)) is not None:
                continue            # closed at rest for a reason of its own
            self.assertEqual(why, COMP_COMING if gate in waits else None, gate)
        paused = state(is_paused=True, is_idle=False, is_running=False, comp_coming=True)
        for gate in ("resume", "step"):
            self.assertIsNone(gate_refusal(gate, paused), "a program that stands has its own stops")

    def test_where_the_tool_can_tilt_there_is_only_a_way_without(self):
        """Switched on by hand on a machine with a rotary axis (Codex R828):
        off and on it goes, never on; the end's question keeps its two."""
        for text, choice, want in ((HALT1, "off", [OFF, self.RESUME]), (HALT2, "without", [OFF, GO_OFF, self.RESUME]), (HALT2, "on", None)):
            with self.subTest(choice=choice):
                self.out.clear()
                self.halt(text)
                self.hal.update(comp_go=0)
                with unittest.mock.patch.object(current().stat, "axis_mask", 0b1111):
                    r = self.say(choice, axis_mask=0b1111)
                self.assertEqual((r, self.out), ({"ok": True}, want) if want else ({"ok": False, "error": THREE_AXIS_ONLY}, []))
        self.out.clear()
        self.asks.now = None
        self.hal.update(z_eoffset_enable=True, z_eoffset=-0.4, comp_map_on=7)
        cyc(self.asks, "run")
        cyc(self.asks, "idle")
        with unittest.mock.patch.object(current().stat, "axis_mask", 0b1111):
            self.assertEqual(self.say("off", paused=False, axis_mask=0b1111), {"ok": True})
        self.assertEqual(self.out, [OFF])

    def test_a_plain_resume_and_a_step_wait_for_the_answer(self):
        for text in (HALT1, HALT2):
            self.halt(text)
            for cmd in ("cycle_resume", "auto_step"):
                r = self._send({"cmd": cmd}, interp_state=linuxcnc.INTERP_PAUSED, paused=True)
                self.assertFalse(r["ok"], cmd)
                self.assertIn("Answer the compensation question first", r["error"])
        self.assertEqual(self.out, [])

    def test_the_end_switches_off_or_keeps(self):
        for choice, want in (("off", [OFF]), ("keep", [])):
            self.out.clear()
            cyc(self.asks, "run")
            cyc(self.asks, "idle")
            self.assertEqual(self.say(choice, paused=False), {"ok": True})
            self.assertEqual(self.out, want)
        self.assertIsNone(self.asks.now)
