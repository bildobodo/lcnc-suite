"""Surface compensation answers by its delivery (Codex R265, the function
inventory's F-COMP S3): only a message written in full is ok — nothing written
says so, an unclear send is never ok — and a request names its value: no
default stands in for a missing switch or method."""
import itertools
import threading
import unittest
import unittest.mock

import err_notes  # noqa: E402
import gateway
import gw_facts
import gw_state
import gw_start
import link_fixture
import test_button_gates as base
from link_fixture import current


ON_CMD = {"cmd": "set_compensation", "enable": True, "map": 77, "earlier": False}
OFF_CMD = {"cmd": "set_compensation", "enable": False}


def off(number):
    return {"compensation_enable": False, "compensation_number": number}


def on(number):
    return {"compensation_enable": True, "compensation_number": number, "compensation_map": 77, "compensation_halted": False}


CONTROLLER_RESTS = True


class TestCompensationDelivery(base._Handlers):
    """compensation.py is `component` here: called with each message that left,
    it changes the reader's snapshot — by default it answers at once."""

    def setUp(self):
        super().setUp()
        self.snap = {"z_eoffset_enable": False, "z_eoffset": 0.0, "comp_on_done": 5, "comp_map_on": 0}
        self.sent, self.open_at, self.refusals, self.pin_vars = [], [], [], True
        for name, value in (("_comp_open", None), ("_comp_owed", None), ("_comp_since", 0.0), ("_comp_count", itertools.count(10)),
                            ("_hal_pin_vars", lambda: self.pin_vars),
                            ("_reader_fresh_snapshot", lambda: self.snap), ("_err_notes", err_notes.MessageNotes()),
                            ("check_command", lambda *_a: None), ("_surface_map_refusal", self._refusal)):
            p = unittest.mock.patch.object(link_fixture.home(name), name, value)
            p.start()
            self.addCleanup(p.stop)

    def _refusal(self, want, asked):
        self.assertEqual((want, asked), (77, False))
        return self.refusals.pop(0) if self.refusals else None

    def answered(self, m):
        self.snap = {**self.snap, "comp_on_done": m["compensation_number"], "comp_map_on": m.get("compensation_map", 0)}

    def _set(self, msg, *outcomes, component=None):
        """The command's reply and the messages that left. `outcomes`: each
        message's delivery, the last one for the rest."""
        self.sent, self.open_at, left = [], [], list(outcomes)

        def hal_send(m):
            self.sent.append(m)
            self.open_at.append(gw_state._comp_open)
            out = left.pop(0) if len(left) > 1 else left[0]
            if out is not False and "compensation_number" in m:
                (component or self.answered)(m)
            return out
        with unittest.mock.patch.object(gw_state, "_hal_send", hal_send):
            r = self._send(msg)
        return r, self.sent

    def test_an_on_is_one_message_and_nothing_before_it(self):
        """Its number, its map and the enable together: nothing prepared before
        it can switch on (Codex R824 MT824-02), and no OFF of its own that
        would take another's away when the ON is refused (R825 MT-I314)."""
        self.assertEqual(self._set(ON_CMD, True), ({"ok": True}, [on(21)]))
        self.assertEqual((self.open_at, gw_state._comp_open), ([21], 21), "open before its write, until its answer")
        gw_state._comp_open_step()
        self.assertEqual((gw_state._comp_open, list(gw_state._err_notes.words)), (None, []))

    def test_no_on_goes_out_on_top_of_one_on_its_way(self):
        """Nor of an OFF. What the machine says now is of before it; an OFF by
        hand is the way out, whatever is on its way (Codex R826 MT826-02)."""
        def silent(_m):
            pass
        for what, open_, owed in ((ON_CMD, 21, True), (OFF_CMD, 22, False)):
            self._set(what, True, component=silent)
            self.assertEqual((gw_state._comp_open, gw_state._comp_owed is not None), (open_, owed))
            self.assertEqual(self._set(ON_CMD, True), ({"ok": False, "error": gateway._COMP_SWITCHING}, []))
            gw_state._comp_since -= gateway._COMP_ANSWER_S
            self.assertEqual(self._set(ON_CMD, True), ({"ok": False, "error": gateway._COMP_SILENT}, []))
            self.assertEqual(self._set(OFF_CMD, True)[0], {"ok": True})
            self.assertEqual(self._set(ON_CMD, True)[0], {"ok": True})
            self._set(OFF_CMD, True)
            gw_state._comp_open_step()
            gw_state._comp_count = itertools.count(11)

    def test_an_on_is_coming_until_one_that_ends_it_is_answered(self):
        """The ON itself, or whatever went out after it. An OFF that overtook
        it is no answer yet: compensation.py may be held in the middle of the
        ON (Codex R826 MT826-01)."""
        def silent(_m):
            pass

        def done(number, **over):
            self.snap = {**self.snap, "comp_on_done": number, **over}
            gw_state._comp_open_step()
            return gw_state._comp_coming()
        self.assertFalse(gw_state._comp_coming())
        self._set(OFF_CMD, True, component=silent)
        self.assertFalse(gw_state._comp_coming(), "an OFF brings nothing")
        for ends in ("on", "off", "watchdog"):
            gw_state._comp_count = itertools.count(10)
            done(8)
            gw_state._comp_open = None
            self._set(ON_CMD, True, component=silent)
            self.assertEqual(self._set(OFF_CMD, True, component=silent)[1], [off(22)])
            self.assertTrue(done(8), "an old answer")
            on = ends == "on"
            self.assertFalse(done({"on": 21, "off": 22, "watchdog": 22}[ends], comp_map_on=77 if on else 0, z_eoffset_enable=on))
            self.snap.update(comp_map_on=0, z_eoffset_enable=False)
        # what is not there (any more) brings none; not read says nothing new
        gw_state._comp_open = None
        self._set(ON_CMD, True, component=silent)
        self.snap = None
        self.assertTrue(gw_state._comp_coming())
        # no answer in this picture is not "not there": the reader says that
        # (Codex R827 MT-I321)
        for there, coming, error in ((None, True, gateway._COMP_SWITCHING), (True, True, gateway._COMP_SWITCHING), (False, False, gateway._COMP_NOT_THERE)):
            self.snap = {"z_eoffset_enable": False, "z_eoffset": 0.0, "comp_loaded": there}
            gw_state._comp_open_step()
            self.assertEqual(gw_state._comp_coming(), coming, there)
            self.assertEqual(self._set(ON_CMD, True), ({"ok": False, "error": error}, []), there)
        self.snap = {**self.snap, "comp_loaded": True, "comp_on_done": 0, "comp_map_on": 0}
        self.assertTrue(gw_state._comp_coming(), "loaded again, it finds the ON still asked for")

    def test_a_map_with_its_enable_still_down_is_an_on_that_comes(self):
        """Another gateway's ON, as an older compensation.py answers it (R825 PENDING)."""
        self.snap = {**self.snap, "comp_on_done": 23, "comp_map_on": 3}
        self.assertTrue(gw_state._comp_coming())
        self.assertEqual(self._set(ON_CMD, True), ({"ok": False, "error": gateway._COMP_STILL_ON}, []))

    def test_no_on_beside_a_start(self):
        """Idle as it reads: the start's claim, or a command the controller
        has not come to (Codex R826 MT826-02)."""
        with unittest.mock.patch.object(gw_start, "_source_claims", [object()]):
            self.assertEqual(self._set(ON_CMD, True), ({"ok": False, "error": gateway._COMP_STARTING}, []))
        with unittest.mock.patch.object(current().stat, "echo_serial_number", self.cmd.serial - 1, create=True):
            self.assertEqual(self._set(ON_CMD, True), ({"ok": False, "error": gateway._COMP_STARTING}, []))
        self.assertEqual(self._set(ON_CMD, True)[0], {"ok": True})

    def test_the_numbers(self):
        """Odd on, even off, never 0; the watchdog's own OFF is the next even one."""
        with unittest.mock.patch.object(gw_state, "_comp_count", itertools.count(2**31 - 1)):
            self.assertEqual([gw_state._comp_number(o) for o in (True, False, True)], [2**32 - 1, 2, 5])
        self.assertEqual([gw_state._comp_overtaken(n) for n in (7, 2**32 - 3, 2**32 - 1)], [8, 2**32 - 2, 2])

    def test_a_delivered_request_is_ok(self):
        self.assertEqual(self._set(OFF_CMD, True), ({"ok": True}, [off(20)]))
        self.assertEqual(self._set({"cmd": "set_compensation_method", "method": 1}, True), ({"ok": True}, [{"compensation_method": 1}]))

    def test_nothing_written_is_not_sent(self):
        for msg in (OFF_CMD, {"cmd": "set_compensation_method", "method": 0}):
            with self.subTest(msg=msg):
                r, _ = self._set(msg, False)
                self.assertEqual(r, {"ok": False, "error": "Compensation not sent — try again"})

    def test_an_unclear_send_is_never_ok(self):
        r, _ = self._set({"cmd": "set_compensation_method", "method": 2}, None)
        self.assertEqual(r, {"ok": False, "error": "Compensation unclear — check the display"})

    def test_only_what_may_have_left_is_open(self):
        """Else what was open before it is again: its answer is still owed."""
        for answer, still, coming in ((True, 21, True), (None, 21, True), (False, None, False)):
            gw_state._comp_open = gw_state._comp_owed = None
            gw_state._comp_count = itertools.count(10)
            self._set(ON_CMD, answer, component=lambda _m: None)
            self.assertEqual((gw_state._comp_open, gw_state._comp_owed is not None), (still, coming), answer)
        gw_state._comp_open, gw_state._comp_owed = 9, frozenset((9, 10))
        self._set(OFF_CMD, False)
        self.assertEqual((gw_state._comp_open, gw_state._comp_owed), (9, {9, 10}))
        self._set(OFF_CMD, True, component=lambda _m: None)
        self.assertEqual((gw_state._comp_open, gw_state._comp_owed), (24, {9, 10, 24}), "a delivery is no answer")

    def test_a_refused_on_sends_nothing_and_is_not_open(self):
        """Before the ON and inside its write: the OFF or ON that stands there
        stays (Codex R825 MT-I314, DUP and TILT)."""
        for nth in (0, 1):
            self.refusals = [None] * nth + [gateway._NO_MAP]
            r, sent = self._set(ON_CMD, True)
            self.assertEqual((r, sent, gw_state._comp_open, gw_state._comp_owed), ({"ok": False, "error": gateway._NO_MAP}, [], None, None), nth)
        self.assertEqual(self._set(ON_CMD, True)[0], {"ok": True})      # answered: not up yet as this reader saw it
        there = (gw_state._comp_open, dict(self.snap))
        self.refusals = [None, "changed"]
        self.assertEqual(self._set(ON_CMD, True)[1], [])
        self.assertEqual(self.snap, there[1])
        self.snap["z_eoffset_enable"] = True
        with unittest.mock.patch.object(current().stat, "actual_position", (0.0, 0.0, 0.0, 5.0, 0.0, 0.0, 0.0, 0.0, 0.0)):
            self.assertEqual(self._set(ON_CMD, True), ({"ok": False, "error": gateway._COMP_STILL_ON}, []))

    def test_a_routine_that_cannot_read_the_pins_gets_no_on(self):
        """tool_touch_off.ngc would measure under it unseen. An INI not read
        may say so: LinuxCNC's default is one of an INI that was (Codex R827
        MT-I322). An OFF always goes out."""
        for there, error in ((False, gateway._COMP_UNSEEN), (None, gateway._COMP_INI_UNREAD)):
            self.pin_vars = there
            self.assertEqual(self._set(ON_CMD, True), ({"ok": False, "error": error}, []))
            self.assertEqual(self._set(OFF_CMD, True)[0], {"ok": True})
            gw_state._comp_open_step()

    def test_an_ini_not_read_yet_is_read_for_the_on_and_no_answer_is_no_yes(self):
        """Off the loop, and once more with every try."""
        self.pin_vars, readable, reads = None, False, []

        def read(_owner):
            if threading.current_thread() is not threading.main_thread():
                reads.append(readable)
                self.pin_vars = readable or None
            return {}, readable
        with unittest.mock.patch.object(gw_facts, "_ini_config_of", read):
            self.assertEqual(self._set(ON_CMD, True), ({"ok": False, "error": gateway._COMP_INI_UNREAD}, []))
            readable = True
            self.assertEqual(self._set(ON_CMD, True)[0], {"ok": True})
        self.assertEqual(reads, [False, True])

    def test_an_offset_left_is_one_in_millimetres(self):
        for units, z, ok in ((1.0, 0.0005, True), (1.0, -0.0005, True), (1.0, 0.002, False), (1 / 25.4, 0.0005, False), (None, 0.0005, False)):
            gw_state._comp_open = gw_state._comp_owed = None
            self.snap = {"z_eoffset_enable": False, "z_eoffset": z, "comp_on_done": 5, "comp_map_on": 0}
            with unittest.mock.patch.object(current().stat, "linear_units", units, create=True):
                self.assertEqual(self._set(ON_CMD, True)[0]["ok"], ok, (units, z))

    def test_an_on_asks_for_an_off_that_was_read(self):
        for snap, error in ((None, gateway._COMP_NOT_READ), ({**self.snap, "z_eoffset_enable": None}, gateway._COMP_NOT_READ),
                            ({**self.snap, "z_eoffset": None}, gateway._COMP_NOT_READ), ({**self.snap, "comp_on_done": None}, gateway._COMP_NOT_THERE),
                            ({**self.snap, "z_eoffset_enable": True}, gateway._COMP_STILL_ON)):
            self.snap = snap
            self.assertEqual(self._set(ON_CMD, True), ({"ok": False, "error": error}, []))

    def test_an_on_without_its_map_is_not_sent(self):
        for msg in ({"cmd": "set_compensation", "enable": True}, {**ON_CMD, "earlier": None}):
            r, sent = self._set({k: v for k, v in msg.items() if v is not None}, True)
            self.assertEqual((r, sent), ({"ok": False, "error": "Compensation not sent — its map is missing"}, []))

    def test_a_missing_value_sends_nothing(self):
        # the payload contract (package 3a, R363–R365) refuses these at its ONE
        # check, before the handler's own wording — nothing sent either way
        for msg, error in (({"cmd": "set_compensation"}, "set_compensation: enable missing"),
                           ({"cmd": "set_compensation", "enable": "yes"}, "set_compensation: enable must be true or false"),
                           ({"cmd": "set_compensation_method"}, "set_compensation_method: method missing")):
            with self.subTest(msg=msg):
                self.assertEqual(self._set(msg, True), ({"ok": False, "error": error}, []))


if __name__ == "__main__":
    unittest.main()
