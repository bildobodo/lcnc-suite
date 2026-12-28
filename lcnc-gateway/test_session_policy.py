"""Gateway-side session-binding policy under the fake binding.

Bind-once is OFF under the fake (test_ws_lifecycle relies on the legacy
"back to disconnected, not exited" contract); here it is forced ON per test
with `_request_process_shutdown` recorded instead of signalling anything.
"""
import asyncio
import os
import time
import unittest
from unittest import mock

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_state  # noqa: E402
import gw_instance  # noqa: E402
import link_fixture  # noqa: E402
from link_fixture import is_connected, restore_after, swap_connection  # noqa: E402
import session_bind  # noqa: E402
import side_read  # noqa: E402


_the_pid = gw_instance._get_lcnc_pid      # the real one: each test here says the pid itself


def looked():
    """One look at LinuxCNC's process, taken over at once."""
    return gw_instance.check_lcnc_instance(gw_instance._look_at_instance(gw_instance._instance_key()))


class _Policy(unittest.TestCase):
    def setUp(self):
        restore_after(self)   # the connection the tests make through try_connect_lcnc
        rt = gw_state._status_runtime
        self.addCleanup(setattr, rt, "_wcs_var_file_mtime", rt._wcs_var_file_mtime)
        self.saved = {k: getattr(link_fixture.home(k), k) for k in (
            "_bound_instance", "_instance_ended", "_shutdown_requested",
            "_lcnc_pid", "_get_lcnc_pid", "_nml_connectable",
            "_bind_once_enabled", "_request_process_shutdown", "_gw_start_mono")}
        self.saved_ifp = session_bind.instance_for_pid
        self.shutdowns = []
        self.emits = []
        self.real_emit = gateway._trace.emit
        gateway._trace.emit = lambda tag, **kw: self.emits.append((tag, kw))
        gw_instance._request_process_shutdown = lambda reason: self.shutdowns.append(reason)
        gw_instance._nml_connectable = lambda: True
        gw_instance._get_lcnc_pid = lambda: os.getpid()   # a real, live /proc entry
        gw_instance._bound_instance = None
        gw_link._instance_ended = False
        gw_instance._shutdown_requested = False
        swap_connection(None)   # the tests start without a connection (restore_after puts it back)
        gw_state._hal_bridge._wd_reject_reason = None
        gw_state._hal_bridge._reader_reject_reason = None

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(link_fixture.home(k), k, v)
        session_bind.instance_for_pid = self.saved_ifp
        gateway._trace.emit = self.real_emit
        gw_state._hal_bridge._wd_reject_reason = None
        gw_state._hal_bridge._reader_reject_reason = None

    def _tags(self):
        return [t for t, _ in self.emits]


class TestBindOnce(_Policy):
    def test_off_under_fake_binding(self):
        self.assertFalse(gw_instance._bind_once_enabled())

    def test_first_connect_binds_to_live_instance(self):
        gw_instance._bind_once_enabled = lambda: True
        self.assertTrue(gw_instance.try_connect_lcnc())
        self.assertEqual(gw_instance._bound_instance, session_bind.instance_for_pid(os.getpid()))
        self.assertIn("session.bound", self._tags())
        self.assertTrue(gw_instance._bound_instance_alive())
        self.assertFalse(looked())   # bound + alive → nothing to do
        self.assertEqual(self.shutdowns, [])
        hello = gw_state._hal_bridge._hello()
        self.assertEqual(hello["instance"], {"pid": os.getpid(), "start": gw_instance._bound_instance[1]})

    def test_instance_end_shuts_down_and_never_rebinds(self):
        gw_instance._bind_once_enabled = lambda: True
        self.assertTrue(gw_instance.try_connect_lcnc())
        # The bound instance dies (simulated: /proc no longer identifies it).
        session_bind.instance_for_pid = lambda pid, proc_root="/proc": None
        self.assertFalse(looked())
        self.assertTrue(gw_link._instance_ended)
        self.assertFalse(is_connected())
        self.assertEqual(self.shutdowns, ["linuxcnc instance ended"])
        self.assertIn("session.instance_ended", self._tags())
        # A new instance appearing must NOT be adopted.
        session_bind.instance_for_pid = lambda pid, proc_root="/proc": (pid, 999)
        self.assertFalse(gw_instance.try_connect_lcnc())
        self.assertFalse(looked())
        self.assertEqual(len(self.shutdowns), 1)          # idempotent
        gw_instance._nml_connectable = lambda: self.fail("no connect is tried after the end")
        self.assertFalse(gw_instance.try_connect_lcnc())

    def test_the_same_pid_of_a_later_process_is_another_instance(self):
        gw_instance._bind_once_enabled = lambda: True
        self.assertTrue(gw_instance.try_connect_lcnc())
        session_bind.instance_for_pid = lambda pid, proc_root="/proc": (pid, 999)
        self.assertFalse(looked())
        self.assertEqual(self.shutdowns, ["linuxcnc instance ended"])

    def test_two_linuxcncs_are_none_to_connect_to(self):
        gw_instance._lcnc_pid = None
        for found, pid in (([(11, 1)], 11), ([(12, 2), (11, 1)], None), ([], None)):
            with self.subTest(found=found), mock.patch.object(
                    session_bind, "discover_instance", lambda _f=found: (_f[0] if _f else None, _f)):
                self.assertEqual(_the_pid(), pid)
        self.assertEqual([kw["pids"] for t, kw in self.emits if t == "session.multiple_instances"], [[12, 11]])

    def test_reconnect_to_different_instance_is_refused(self):
        gw_instance._bind_once_enabled = lambda: True
        self.assertTrue(gw_instance.try_connect_lcnc())
        session_bind.instance_for_pid = lambda pid, proc_root="/proc": (pid, 999)  # different start
        self.assertFalse(gw_instance.try_connect_lcnc())
        self.assertFalse(is_connected())
        self.assertIn("session.instance_changed", self._tags())
        self.assertEqual(self.shutdowns, ["linuxcnc instance ended"])

    def test_rebind_allowed_follows_new_instance(self):
        gw_instance._bind_once_enabled = lambda: False     # WEBUI_ALLOW_REBIND=1 / fake
        self.assertTrue(gw_instance.try_connect_lcnc())
        first = gw_instance._bound_instance
        session_bind.instance_for_pid = lambda pid, proc_root="/proc": (pid, 999)
        self.assertTrue(gw_instance.try_connect_lcnc())
        self.assertEqual(gw_instance._bound_instance, (os.getpid(), 999))
        self.assertNotEqual(gw_instance._bound_instance, first)
        self.assertIn("session.rebind", self._tags())
        self.assertEqual(self.shutdowns, [])

    def test_a_connect_carries_the_message_source_and_arms_the_warnings_anew(self):
        rt = gw_state._status_runtime
        rt._machine_pos_warned = rt._spindle_warned = rt._err_poll_warned = True
        self.assertTrue(gw_instance.try_connect_lcnc())
        self.assertIs(gw_link._link.err, gateway._message_source)
        self.assertEqual((rt._machine_pos_warned, rt._spindle_warned, rt._err_poll_warned), (False, False, False))

    def test_another_pid_has_the_work_zeros_read_anew(self):
        rt = gw_state._status_runtime
        gw_instance._lcnc_pid, rt._wcs_var_file_mtime = 1, 12.0
        self.assertTrue(looked())
        self.assertIsNone(rt._wcs_var_file_mtime)

    def test_a_pid_that_is_gone_ends_the_connection(self):
        cuts = []
        with link_fixture.replaced(_hal_disconnect=lambda: cuts.append(1)):
            self.assertTrue(gw_instance.try_connect_lcnc())
            gw_instance._lcnc_pid = os.getpid()
            self.assertTrue(gw_instance.check_lcnc_instance(None))
        self.assertFalse(is_connected())
        self.assertEqual((cuts, self.shutdowns), ([1], []))

    def test_a_connect_nobody_hears_of_is_refused_loudly(self):
        with link_fixture.replaced(_instance_told=None), self.assertRaisesRegex(RuntimeError, "not told who hears"):
            gw_instance.try_connect_lcnc()
        self.assertFalse(is_connected())

    def test_unresolved_pid_connects_unbound(self):
        gw_instance._bind_once_enabled = lambda: True
        gw_instance._get_lcnc_pid = lambda: 424242          # no such /proc entry (test_ws_lifecycle style)
        self.assertTrue(gw_instance.try_connect_lcnc())
        self.assertIsNone(gw_instance._bound_instance)
        self.assertIn("session.bind_unresolved", self._tags())
        self.assertIsNone(gw_state._hal_bridge._hello()["instance"])  # helpers would not admit us
        self.assertEqual(self.shutdowns, [])

    def test_watch_loop_detects_end_without_clients(self):
        gw_instance._bind_once_enabled = lambda: True
        self.assertTrue(gw_instance.try_connect_lcnc())
        session_bind.instance_for_pid = lambda pid, proc_root="/proc": None

        async def run():
            task = asyncio.create_task(gw_instance._instance_watch_loop())
            try:
                for _ in range(40):
                    if self.shutdowns:
                        break
                    await asyncio.sleep(0.05)
            finally:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

        asyncio.run(run())
        self.assertEqual(self.shutdowns, ["linuxcnc instance ended"])

    def test_a_look_that_brought_nothing_is_no_end(self):
        """/proc not answered yet, or not readable: LinuxCNC may well live."""
        gw_instance._bind_once_enabled = lambda: True
        self.assertTrue(gw_instance.try_connect_lcnc())
        Answer = side_read.Answer
        looks = [Answer(False), Answer(False, None, "the read failed"), Answer(True, False, "the latest read failed"),
                 Answer(True, None), Answer(True, True)]

        class Look:
            asked = 0

            def ask(self, _key):
                self.asked += 1
                return looks[min(self.asked, len(looks)) - 1]

        async def run(look):
            task = asyncio.create_task(gw_instance._instance_watch_loop())
            for _ in range(100):
                if look.asked >= len(looks):
                    break
                await asyncio.sleep(0.05)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        look = Look()
        with link_fixture.replaced(_instance_look=look):
            asyncio.run(run(look))
        self.assertGreaterEqual(look.asked, len(looks))
        self.assertEqual((self.shutdowns, gw_link._instance_ended), ([], False))

    def test_helper_rejection_policy(self):
        gw_instance._bind_once_enabled = lambda: True
        gateway._on_helper_rejected("reader", "duplicate_gateway")
        self.assertEqual(self.shutdowns, [])
        gateway._on_helper_rejected("watchdog", "stale_instance")
        self.assertEqual(self.shutdowns, ["HAL watchdog rejected this gateway as stale"])
        self.assertEqual([kw["reason"] for t, kw in self.emits if t == "session.helper_rejected"],
                         ["duplicate_gateway", "stale_instance"])

    def test_banner_carries_helper_reason(self):
        gateway._gw_start_mono = time.monotonic() - 1000  # grace expired
        gw_state._hal_bridge._wd_reject_reason = "duplicate_gateway"
        reason = gateway._safety_chain_reason()
        self.assertIn("duplicate_gateway", reason)


class TestShutdownRequest(unittest.TestCase):
    def test_fake_binding_only_records(self):
        emits = []
        real_emit = gateway._trace.emit
        gateway._trace.emit = lambda tag, **kw: emits.append((tag, kw))
        saved = gw_instance._shutdown_requested
        gw_instance._shutdown_requested = False
        try:
            gw_instance._request_process_shutdown("test")
            gw_instance._request_process_shutdown("test again")   # idempotent
            self.assertEqual([t for t, _ in emits], ["session.shutdown_requested"])
            self.assertEqual(emits[0][1]["reason"], "test")
        finally:
            gw_instance._shutdown_requested = saved
            gateway._trace.emit = real_emit


if __name__ == "__main__":
    unittest.main()
