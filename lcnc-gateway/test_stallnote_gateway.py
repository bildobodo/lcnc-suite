"""Where the gateway leaves its notes for the stall observer (M9): every write
to LinuxCNC a begin and its end with the outcome, in the ONE command thread;
every tick of the heartbeat loop a beat, or that it is wanted silent."""
import asyncio
import threading
import unittest
from unittest import mock

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import gateway  # noqa: E402
import gw_state  # noqa: E402
import gw_instance  # noqa: E402
import gw_lane  # noqa: E402
import stallnote  # noqa: E402
import test_stop_order as so  # noqa: E402


class _Notes:
    def __init__(self):
        self.rows, self.threads = [], set()

    def add(self, *row):
        self.rows.append(row)
        self.threads.add(threading.current_thread().name)

    def on(self):
        return mock.patch.multiple(gateway._stallnote, begin=lambda kind: self.add("begin", kind),
                                   end=lambda outcome: self.add("end", outcome),
                                   beat=lambda *a: self.add("beat", *a))


class TestAWrite(so._Right):
    def setUp(self):
        super().setUp()
        self.cmd.__class__ = so._SerialCmd
        self.cmd.serial, self.cmd.broken = 40, set()
        self.notes = _Notes()
        self.enterContext(self.notes.on())

    def test_begin_and_end_around_each(self):
        self.assertTrue(self.send({"cmd": "abort"})["ok"])
        self.assertEqual(self.notes.rows, [("begin", "abort"), ("end", stallnote.RETURNED)])
        self.assertEqual({t.rsplit("_", 1)[0] for t in self.notes.threads}, {"command"})

    def test_which_state_it_sets(self):
        self.assertTrue(self.send({"cmd": "machine_off"})["ok"])
        self.assertIn(("begin", "state off"), self.notes.rows)
        for value, kind in ((linuxcnc.STATE_ESTOP_RESET, "state reset"), (99, "state"), ([], "state")):
            self.assertEqual(gw_lane._note_kind("state", (value,)), kind)
        self.assertEqual(gw_lane._note_kind("state", ()), "state", "a name never stops a send")
        self.assertEqual(gw_lane._note_kind("mdi", (linuxcnc.STATE_ON,)), "mdi")

    def test_one_that_was_not_sent(self):
        self.cmd.broken.add("abort")
        self.assertEqual(self.send({"cmd": "abort"}), {"ok": False, "error": gw_lane.NOT_SENT})
        self.assertEqual(self.notes.rows, [("begin", "abort"), ("end", stallnote.NOT_SENT)])

    def test_one_that_raises(self):
        with mock.patch.object(self.cmd, "abort", side_effect=RuntimeError("planted"), create=True):
            self.assertFalse(self.send({"cmd": "abort"})["ok"])
        self.assertEqual(self.notes.rows, [("begin", "abort"), ("end", stallnote.RAISED)])

    def test_a_refused_one_leaves_none(self):
        with mock.patch.object(gw_state, "_write_refusal", lambda *_a: "planted"):
            self.assertFalse(self.send(so.FWD)["ok"])
        self.assertNotIn(("begin", "spindle"), self.notes.rows)


class TestTheHeartbeat(unittest.TestCase):
    def ticks(self, *beats, fails=False):
        """One tick per entry: does the loop beat; then its end."""
        notes, left = _Notes(), list(beats)
        life = mock.Mock(beating=False, held=False, last_sign=0.0)

        def tick(*_a):
            if not left:
                raise RuntimeError("planted")
            return left.pop(0)
        life.tick.side_effect = tick

        async def go():
            task = asyncio.ensure_future(gateway._heartbeat_loop())
            while left:
                await asyncio.sleep(0)
            if not fails:
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        with notes.on(), mock.patch.object(gateway, "_hb_life", life), mock.patch.object(gw_state, "_hal_send"), \
                mock.patch.object(gateway, "POLL_HZ", 1000), mock.patch.object(gw_instance, "_bound_instance", (7, 8)):
            asyncio.run(go())
        return notes.rows

    def test_every_tick_and_the_intended_end(self):
        self.assertEqual(self.ticks(True, False), [("beat", True, 7, 8), ("beat", False, 7, 8), ("beat", False)])

    def test_a_loop_that_fails_says_no_intended_end(self):
        self.assertEqual(self.ticks(True, fails=True), [("beat", True, 7, 8)])


if __name__ == "__main__":
    unittest.main()
