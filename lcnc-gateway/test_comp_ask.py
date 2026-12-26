"""The surface compensation's questions (surface map stage 2): what opens and
ends one (comp_ask.py, pure), and what an answer does at the gateway — switch,
see it on the machine, go on, in this order."""
import asyncio
import re
import unittest
import unittest.mock
from dataclasses import replace
from pathlib import Path

import gateway
import linuxcnc
import test_button_gates as base
from comp_ask import AGAIN, BACK, DRAIN_LOOKS, END, MEASURE, CompAsks
from command_policy import COMP_HALTED, gate_refusal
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
        a.switched_off(a.now)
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
        self.assertEqual(self.kind(a, paused=False), END, "it never went off")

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


OFF, ON = {"compensation_enable": False}, {"compensation_enable": True, "compensation_map": 7}


class TestTheAnswer(base._Handlers):
    """The HAL, the pin and the offset are stood in; the order of what goes
    out is the point: `out` holds the HAL messages and the resume."""

    def setUp(self):
        super().setUp()
        self.asks, self.out, self.hal = CompAsks(), [], {"z_eoffset_enable": True, "z_eoffset": -0.4, "comp_map_on": 7}
        self.follows, self.answer, self.map, self.homing = True, True, {"id": 7, "earlier": False}, 1

        def hal_send(m):
            on, number = m["compensation_enable"], m["compensation_number"]
            self.assertEqual(number % 2, on)
            self.out.append({k: v for k, v in m.items() if k != "compensation_number"})
            if self.answer is True:
                self.hal.update(comp_on_done=number, comp_map_on=m["compensation_map"] if on else 0)
                if self.follows:
                    self.hal.update(z_eoffset_enable=on, z_eoffset=-0.4 if on else 0.0)
            return self.answer
        auto = self.cmd.auto

        def resume(*a):
            self.out.append(("auto", *a))
            return auto(*a)
        self.cmd.auto = resume
        for name, value in (("_comp_asks", self.asks), ("_hal_send", hal_send), ("_surface_map_now", {"v": self.map}),
                            ("_reader_fresh_snapshot", lambda: dict(self.hal)), ("_COMP_PROOF_S", 0.15),
                            ("_COMP_QUIET_S", 0.05), ("_COMP_ANSWER_S", 0.3), ("_comp_open", None),
                            ("_map_session", lambda: self.homing)):
            p = unittest.mock.patch.object(gateway, name, value)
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
        for text, choice, want in ((HALT1, "off", [OFF, self.RESUME]), (HALT2, "without", [OFF, self.RESUME]),
                                   (HALT2, "on", [OFF, ON, self.RESUME])):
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
        self.halt(HALT2)
        # every value once, and every value twice: one reading seen by two
        # looks in a row (the reader sends at 30 Hz) is no standstill
        for looks in (1, 2):
            n = [0]

            def snap():
                if ON not in self.out:
                    return dict(self.hal)
                n[0] += 1
                return {**self.hal, "z_eoffset_enable": True, "z_eoffset": -0.01 * (n[0] // looks)}
            with unittest.mock.patch.object(gateway, "_reader_fresh_snapshot", snap):
                self.assertEqual(self.say("on")["error"], "Compensation not on yet — try again", looks)
            self.assertEqual(self.out, [OFF, ON])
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
        with unittest.mock.patch.object(gateway._comp_asks, "now", replace(gateway._comp_asks.now, map=None)):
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
        self.halt(HALT2)
        self.follows, self.hal["comp_on_done"] = False, 1
        with unittest.mock.patch.object(gateway, "_hal_send", lambda m: self.out.append(m) or True):
            self.assertEqual(self.say("on"), {"ok": False, "error": gateway._COMP_SILENT})
        self.assertEqual([m["compensation_enable"] for m in self.out], [False])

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
        self.asks.switched_off(self.asks.now)
        self.asks.answered(self.asks.now)
        cyc(self.asks, "idle", comp_on=False)

    def test_asked_back_it_comes_on_like_by_the_switch_or_stays_off(self):
        self.back()
        self.assertEqual(self.say("on", paused=False), {"ok": True})
        self.assertEqual(self.out, [OFF, ON])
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
        self.assertNotIn(ON, self.out)
        self.out.clear()
        self.assertEqual(self.say("without", paused=False), {"ok": True})
        self.assertEqual(self.out, [])
        self.assertIsNone(self.asks.now)

    def test_a_reader_that_is_gone_is_named(self):
        self.follows = False
        self.halt(HALT1)
        with unittest.mock.patch.object(gateway, "_reader_fresh_snapshot", lambda: None):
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
