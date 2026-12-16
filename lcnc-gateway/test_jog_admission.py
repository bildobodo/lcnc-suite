"""A jog's admission on a current read (admission package stage 2; plan v1 /
v2, Codex R682, R683, R693 and R694 in docs/reviews/maschinentag.review.md).

A: a jog START is an ordinary write, also as jog_change's second half — the
stop class of the command carries its stops alone."""
import asyncio
from unittest import mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()

import gateway  # noqa: E402
import soft_limit as sl  # noqa: E402
from test_button_gates import _run  # noqa: E402
from test_jog_lease_gateway import JC, JS, _Lease  # noqa: E402


class TestAStartIsNoStop(_Lease):
    """Codex R683 MT683-04: the start half of jog_change went past the message
    reader's admission and the soft-limit fence with the stop class."""

    def setUp(self):
        super().setUp()
        self.controller(motion_mode=linuxcnc.TRAJ_MODE_TELEOP)
        self.assertTrue(self.jog(1)["ok"])
        self.cmd.calls.clear()

    def reversed_with(self, name, value):
        with mock.patch.object(gateway, name, return_value=value):
            r = self.change(1, [0], [{"axis": 0, "vel": -5.0}])
        self.assertFalse(r["ok"], r)
        self.assertEqual(self.calls(), [("jog", (JS, 0, 0))], "the stop went out, nothing else did")
        self.assertEqual(gateway._active_jogs, {})
        return r

    def test_a_silent_message_reader_holds_the_start_half(self):
        self.assertEqual(self.reversed_with("_err_admission", "reader not ready")["error"], "reader not ready")

    def test_the_soft_limit_fence_holds_the_start_half(self):
        self.assertEqual(self.reversed_with("_sl_latch_holds", True)["error"], sl.FENCE_PENDING)

    def test_both_leave_every_stop_open(self):
        for name, value in (("_err_admission", "reader not ready"), ("_sl_latch_holds", True)):
            with self.subTest(name), mock.patch.object(gateway, name, return_value=value):
                self.assertEqual(self.send_as({"cmd": "jog_stop", "axis": 0}), {"ok": True})
                self.assertEqual(self.calls(), [("jog", (JS, 0, 0))])
            self.jog(2)
            self.cmd.calls.clear()

    def test_an_exception_or_a_cancel_in_the_start_half_gives_the_class_back(self):
        for end in (RuntimeError("x"), asyncio.CancelledError()):
            seen = []

            async def start(*_a):
                seen.append(gateway._stop_write.get())
                raise end

            async def change():
                tok = gateway._stop_write.set(True)
                try:
                    with self.assertRaises(type(end)):
                        await gateway._start_jogs("jog_change", True, [(0, 5.0, None)], (self.ck, 1))
                    return gateway._stop_write.get(), gateway._write_lease.get()
                finally:
                    gateway._stop_write.reset(tok)
            with self.subTest(type(end).__name__), mock.patch.object(gateway, "_start_jogs_admitted", start):
                self.assertEqual(_run(change()), (True, None))
                self.assertEqual(seen, [False])
