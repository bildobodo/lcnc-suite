"""The checks behind the permission gate that no other test noticed missing
(the counter-checks of 2026-12-28 over the parts of the refactoring): a gate
judges the published status, these judge what holds at the act itself. Each is
asked directly — behind an open gate nothing else would show it."""
import asyncio
import unittest
from unittest import mock

import linuxcnc

from test_g30 import _G30Case
import gw_facts  # noqa: E402  (test_g30 installed the fake binding first)
import gw_g30  # noqa: E402
import gw_params  # noqa: E402
import gw_state  # noqa: E402
import gw_tools  # noqa: E402
from link_fixture import connect_fake, current  # noqa: E402

CONTROLLER_RESTS = True     # (link_fixture: the synch of the G30 cases asks for it)


class TestNoCommandIntoARunningInterpreter(unittest.TestCase):
    def test_auto_and_mdi_refuse_unless_the_interpreter_is_idle(self):
        connect_fake(self)
        st = current().stat
        busy = (linuxcnc.INTERP_READING, linuxcnc.INTERP_PAUSED, linuxcnc.INTERP_WAITING, None)
        for mode, words in ((linuxcnc.MODE_AUTO, "Busy in AUTO"), (linuxcnc.MODE_MDI, "MDI command in progress")):
            st.task_mode = mode
            for interp in busy:
                with self.subTest(mode=mode, interp=interp):
                    st.interp_state = interp
                    r = gw_params.reject_if_auto_running()
                    self.assertIsNotNone(r)
                    self.assertEqual((r["ok"], r["error"][:len(words)], r["interp_state"]), (False, words, interp))
            st.interp_state = linuxcnc.INTERP_IDLE
            self.assertIsNone(gw_params.reject_if_auto_running())


class TestAToolChangeIsConfirmedOnlyOnAFreshRequest(unittest.TestCase):
    def test_no_snapshot_and_no_request_are_no_request(self):
        run = gw_state._status_runtime
        with mock.patch.object(run, "tool_change_seq", 7), mock.patch.object(run, "tool_change_tool", 8), \
             mock.patch.object(gw_tools, "_tool_change_confirmed", None):
            asked = {"tool_change": True, "tool_prep_number": 8}
            self.assertIsNone(gw_tools._tool_change_request_refusal(7, asked))
            self.assertEqual(gw_tools._tool_change_request_refusal(7, None),
                             "Tool change request unknown — HAL reader stale")
            for pin in (False, None):        # withdrawn, or not read
                self.assertEqual(gw_tools._tool_change_request_refusal(7, {**asked, "tool_change": pin}),
                                 "No tool change pending")
            self.assertEqual(gw_tools._tool_change_request_refusal(7, {"tool_prep_number": 8}), "No tool change pending")


class TestTheG30Values(_G30Case):
    def test_a_capture_without_a_whole_position_takes_nothing_over(self):
        for pos in (None, (), (10.0, 20.0, -5.0)):
            with self.subTest(pos=pos):
                current().stat.position = pos
                r = self.send({"cmd": "capture_g30"})
                self.assertEqual((r["ok"], r["error"]), (False, "No machine position — nothing taken over"), r)
                self.assertNotIn("current", r)
                self.assertEqual(r["values"], self.stored())

    def test_a_value_missing_in_the_fresh_file_confirms_nothing(self):
        del self.task.params[5183]
        r = self.send({"cmd": "read_g30"})
        self.assertEqual((r["ok"], r["confirmed"], r["error"]),
                         (False, False, "G30 not confirmed — values missing in the file"), r)

    def test_without_a_parameter_file_nothing_is_synched(self):
        with mock.patch.object(gw_state, "_resolve_var_file_path", lambda: None):
            r = self.send({"cmd": "read_g30"})
        self.assertEqual((r["ok"], r["error"]), (False, "No parameter file — G30 not confirmed"), r)
        self.assertEqual(self.task.calls, [])


class TestTheWrappedRotaries(unittest.TestCase):
    def test_only_a_rotary_the_ini_declares_wrapped(self):
        connect_fake(self)
        current().stat.axis_mask = (1 << 0) | (1 << 1) | (1 << 2) | (1 << 3) | (1 << 5)
        current().stat.ini_filename = "/nowhere/machine.ini"
        said = {("AXIS_X", "WRAPPED_ROTARY"): "1", ("AXIS_A", "WRAPPED_ROTARY"): "0", ("AXIS_C", "WRAPPED_ROTARY"): " 1 "}

        class Ini:
            def __init__(self, *_a):
                pass

            def find(self, section, key):
                return said.get((section, key))
        with mock.patch.object(gw_facts, "_ini_open", Ini):
            self.assertEqual(gw_g30._g30_wrapped(), {"C"})
            said[("AXIS_A", "WRAPPED_ROTARY")] = "1"
            self.assertEqual(gw_g30._g30_wrapped(), {"A", "C"})


class TestAMetadataPreviewIsOfOneConfiguration(unittest.TestCase):
    def test_a_machine_changed_while_the_plan_was_built_gives_no_plan(self):
        def planned(contexts):
            it = iter(contexts)
            with mock.patch.object(gw_tools, "_metadata_refresh_context", lambda _unit: next(it)), \
                 mock.patch.object(gw_tools, "parse_tool_table", lambda _p: []), \
                 mock.patch.object(gw_tools, "load_tool_library", lambda: {}):
                return asyncio.run(gw_tools._plan_current_metadata_refresh(b"{}", [], [], "mm"))
        a, b, c = ("/m/a.ini", "/m/a.tbl"), ("/m/b.ini", "/m/a.tbl"), ("/m/a.ini", "/m/b.tbl")
        self.assertEqual(planned([a, a])["ini_key"], "/m/a.ini")
        for other in (b, c):
            with self.subTest(other=other), self.assertRaisesRegex(ValueError, "Machine configuration changed"):
                planned([a, other])


if __name__ == "__main__":
    unittest.main()
