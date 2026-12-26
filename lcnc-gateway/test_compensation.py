"""Surface compensation answers by its delivery (Codex R265, the function
inventory's F-COMP S3): only a message written in full is ok — nothing written
says so, an unclear send is never ok — and a request names its value: no
default stands in for a missing switch or method."""
import asyncio
import collections
import itertools
import unittest
import unittest.mock

import gateway
import test_button_gates as base


ON_CMD = {"cmd": "set_compensation", "enable": True, "map": 77, "earlier": False}
OFF_CMD = {"cmd": "set_compensation", "enable": False}


def off(number):
    return {"compensation_enable": False, "compensation_number": number}


def on(number):
    return {"compensation_enable": True, "compensation_number": number, "compensation_map": 77}


class TestCompensationDelivery(base._Handlers):
    """compensation.py is `component` here: called with each message that left,
    it changes the reader's snapshot — by default it answers at once."""

    def setUp(self):
        super().setUp()
        self.snap = {"z_eoffset_enable": False, "comp_on_done": 5, "comp_map_on": 0}
        self.sent, self.open_at, self.refusals = [], [], []
        for name, value in (("_comp_open", None), ("_comp_count", itertools.count(10)), ("_COMP_ANSWER_S", 0.1),
                            ("_reader_fresh_snapshot", lambda: self.snap), ("_err_notices", collections.deque()),
                            ("check_command", lambda *_a: None), ("_surface_map_refusal", self._refusal),
                            ("_map_refusal", self._refusal)):
            p = unittest.mock.patch.object(gateway, name, value)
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
            self.open_at.append(gateway._comp_open)
            out = left.pop(0) if len(left) > 1 else left[0]
            if out is not False and "compensation_number" in m:
                (component or self.answered)(m)
            return out
        with unittest.mock.patch.object(gateway, "_hal_send", hal_send):
            r = self._send(msg)
        return r, self.sent

    def test_an_on_is_one_message_behind_an_off_that_was_answered(self):
        """Its number, its map and the enable together: nothing prepared before
        it can switch on (Codex R824 MT824-02)."""
        self.assertEqual(self._set(ON_CMD, True), ({"ok": True}, [off(20), on(23)]))
        self.assertEqual((self.open_at, gateway._comp_open), ([20, 23], 23), "open before its write, until its answer")
        gateway._comp_open_step()
        self.assertEqual((gateway._comp_open, list(gateway._err_notices)), (None, []))

    def test_no_on_goes_out_before_its_off_was_answered(self):
        """An ON the component has not come to yet: what it says now is old."""
        gateway._comp_open = 9
        for there, error in ((5, gateway._COMP_SILENT), (None, gateway._COMP_NOT_THERE)):
            self.snap["comp_on_done"] = there
            r, sent = self._set(ON_CMD, True, component=lambda _m: None)
            self.assertEqual((r, len(sent), sent[0]["compensation_enable"]), ({"ok": False, "error": error}, 1, False))
            self.assertEqual(gateway._comp_open, sent[0]["compensation_number"], "an OFF is on its way, nothing else")
        self.assertEqual(self._set(ON_CMD, True)[0], {"ok": True}, "the next one is the way out")

    def test_an_answer_that_shows_z_still_moved_sends_no_on(self):
        def drains(m):
            self.answered(m)
            self.snap["z_eoffset_enable"] = True
        r, sent = self._set(ON_CMD, True, component=drains)
        self.assertEqual((r, len(sent)), ({"ok": False, "error": gateway._COMP_STILL_ON}, 1))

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

    def test_an_off_that_did_not_leave_brings_no_on(self):
        for answer, error, still in ((False, "Compensation not sent — try again", 9),
                                     (None, "Compensation unclear — check the display", 22)):
            gateway._comp_open = 9
            r, sent = self._set(ON_CMD, answer)
            self.assertEqual((r, len(sent), gateway._comp_open), ({"ok": False, "error": error}, 1, still))

    def test_only_what_may_have_left_is_open(self):
        """Else what was open before it is again: its answer is still owed."""
        for answer, still in ((True, 23), (None, 27), (False, None)):
            gateway._comp_open = None
            self._set(ON_CMD, True, answer)
            self.assertEqual(gateway._comp_open, still, answer)
        gateway._comp_open = 9
        self._set(OFF_CMD, False)
        self.assertEqual(gateway._comp_open, 9)
        self._set(OFF_CMD, True, component=lambda _m: None)
        self.assertEqual(gateway._comp_open, 34, "a delivery is no answer")

    def test_a_refused_on_is_not_open(self):
        """Before the OFF, before the ON, inside its write."""
        for nth, left in ((0, 0), (1, 1), (2, 1)):
            self.refusals = [None] * nth + [gateway._NO_MAP]
            r, sent = self._set(ON_CMD, True)
            self.assertEqual((r, len(sent), gateway._comp_open), ({"ok": False, "error": gateway._NO_MAP}, left, None), nth)
            self.assertFalse(any(m["compensation_enable"] for m in sent))

    def test_a_scan_that_came_while_the_off_was_answered_sends_no_on(self):
        """Asked again before the ON is booked: from there on none is taken."""
        sent = []

        async def write(m, _admit, book):
            sent.append(m)
            self.answered(m)
            book(True)
            return True
        with unittest.mock.patch.object(gateway, "_admitted_hal_write", write), \
                unittest.mock.patch.object(gateway, "_surface_map_refusal", lambda *_a: gateway._MAP_COMES), \
                self.assertRaisesRegex(gateway._WriteRefused, "being read"):
            asyncio.run(gateway._comp_switch_on(lambda: None, 77, False))
        self.assertEqual([m["compensation_enable"] for m in sent], [False])

    def test_an_on_asks_for_an_off_that_was_read(self):
        for snap, error in ((None, gateway._COMP_NOT_READ), ({**self.snap, "z_eoffset_enable": None}, gateway._COMP_NOT_READ),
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
