"""Surface compensation answers by its delivery (Codex R265, the function
inventory's F-COMP S3): only a message written in full is ok — nothing written
says so, an unclear send is never ok — and a request names its value: no
default stands in for a missing switch or method."""
import unittest
import unittest.mock

import gateway
import test_button_gates as base


class TestCompensationDelivery(base._Handlers):
    def _set(self, msg, outcome):
        sent = []
        with unittest.mock.patch.object(gateway, "_hal_send", lambda m: sent.append(m) or outcome), \
                unittest.mock.patch.object(gateway, "_surface_map_refusal", lambda: None), \
                unittest.mock.patch.object(gateway, "check_command", lambda *_a: None):
            r = self._send(msg)
        return r, sent

    def test_a_delivered_request_is_ok(self):
        for msg, pin in (({"cmd": "set_compensation", "enable": True}, {"compensation_enable": True}),
                         ({"cmd": "set_compensation", "enable": False}, {"compensation_enable": False}),
                         ({"cmd": "set_compensation_method", "method": 1}, {"compensation_method": 1})):
            with self.subTest(msg=msg):
                self.assertEqual(self._set(msg, True), ({"ok": True}, [pin]))

    def test_nothing_written_is_not_sent(self):
        for msg in ({"cmd": "set_compensation", "enable": False}, {"cmd": "set_compensation_method", "method": 0}):
            with self.subTest(msg=msg):
                r, _ = self._set(msg, False)
                self.assertEqual(r, {"ok": False, "error": "Compensation not sent — try again"})

    def test_an_unclear_send_is_never_ok(self):
        for msg in ({"cmd": "set_compensation", "enable": True}, {"cmd": "set_compensation_method", "method": 2}):
            with self.subTest(msg=msg):
                r, _ = self._set(msg, None)
                self.assertEqual(r, {"ok": False, "error": "Compensation unclear — check the display"})

    def test_on_without_a_map_sends_nothing_off_asks_for_none(self):
        sent = []
        with unittest.mock.patch.object(gateway, "_hal_send", lambda m: sent.append(m) or True), \
                unittest.mock.patch.object(gateway, "_surface_map_refusal", lambda: gateway._NO_MAP), \
                unittest.mock.patch.object(gateway, "check_command", lambda *_a: None):
            self.assertEqual(self._send({"cmd": "set_compensation", "enable": True}), {"ok": False, "error": gateway._NO_MAP})
            self.assertEqual(sent, [])
            self.assertEqual(self._send({"cmd": "set_compensation", "enable": False}), {"ok": True})

    def test_an_on_that_ended_at_the_component_is_asked_for_anew(self):
        """compensation.py ends an ON it has no usable file for; the pin is
        still TRUE then, and only an edge is a new ON."""
        on, off = {"compensation_enable": True}, {"compensation_enable": False}
        with unittest.mock.patch.object(gateway, "_COMP_EDGE_S", 0), unittest.mock.patch.object(gateway, "_COMP_LOADS_S", 0.0), \
                unittest.mock.patch.object(gateway, "_reader_get", lambda _n: shown):
            for shown, enable, want in ((False, True, [on]), (True, True, [on]), (False, True, [off, on]), (None, True, [on]),
                                        (True, False, [off]), (False, True, [on])):
                r, sent = self._set({"cmd": "set_compensation", "enable": enable}, True)
                self.assertEqual((r, sent), ({"ok": True}, want), (shown, enable))
            # an ON still loading its map gets no OFF before a second one
            with unittest.mock.patch.object(gateway, "_COMP_LOADS_S", 3.0):
                shown = False
                self.assertEqual(self._set({"cmd": "set_compensation", "enable": True}, True), ({"ok": True}, [on]))
            # an OFF that did not leave: no edge, so no ON is claimed
            gateway._comp_on_sent, shown = 0.0, False
            for answer, error in ((False, "Compensation not sent — try again"), (None, "Compensation unclear — check the display")):
                r, sent = self._set({"cmd": "set_compensation", "enable": True}, answer)
                self.assertEqual((r, sent), ({"ok": False, "error": error}, [off]))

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
