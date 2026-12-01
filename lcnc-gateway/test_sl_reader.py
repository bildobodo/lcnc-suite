"""The reader's servo witness bracket (plan SL v5 §1.3, Codex R542–R544).

The REAL hal_reader.py process over the fake HAL (values from a JSON file):
once the gateway sets `set_servo_read {joints}`, every snapshot carries ONE
bracket — monotonic r0, the servo clock, each joint's pos-cmd / vel-cmd /
in-position, the clock again, monotonic r1 — read in that snapshot, on the
host's CLOCK_MONOTONIC. A missing pin drops the whole bracket (never a
partial one); without the RPC there is none."""
import asyncio
import json
import os
import tempfile
import time

from test_helpers_admission import _HelperHarness
from test_trip_basis import LATCH_PIN

CLOCK = "webui-servo-clock.out"


def _values(n_joints, clock=12.345, drop=None):
    v = {LATCH_PIN: False, CLOCK: clock}
    for j in range(n_joints):
        v[f"joint.{j}.pos-cmd"] = 1.5 + j
        v[f"joint.{j}.vel-cmd"] = 0.0
        v[f"joint.{j}.in-position"] = True
    if drop:
        v.pop(drop, None)
    return v


class TheReaderBracketsTheServoWitness(_HelperHarness):
    script = "hal_reader.py"
    sock_env = "WEBUI_READER_SOCK"

    def setUp(self):
        fd, self.values = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        self._write(_values(2))
        self.addCleanup(os.unlink, self.values)
        os.environ["FAKE_HAL_VALUES"] = self.values
        self.addCleanup(os.environ.pop, "FAKE_HAL_VALUES", None)
        super().setUp()

    def _write(self, v):
        with open(self.values, "w") as f:
            json.dump(v, f)

    def _collect(self, joints, n=4, after=None):
        async def run():
            b = self._bridge(self.instance)
            task = asyncio.create_task(b.reader_recv_loop())
            seen = []
            try:
                end = time.monotonic() + 5.0
                while time.monotonic() < end and b.reader_state() is None:
                    await asyncio.sleep(0.01)
                if joints is not None:
                    await b.reader_request("set_servo_read", joints=joints)
                if after is not None:
                    after()
                t_conf = time.monotonic()
                while time.monotonic() < end and len(seen) < n:
                    st = b.reader_state()
                    if st is not None and st[1] > t_conf + 0.05 and (not seen or st[0]["seq"] != seen[-1][0]["seq"]):
                        seen.append(st)
                    await asyncio.sleep(0.01)
            finally:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            return seen
        return asyncio.run(run())

    def test_every_snapshot_carries_one_bracket_read_in_it(self):
        seen = self._collect(2)
        self.assertGreaterEqual(len(seen), 3)
        for snap, arrival in seen:
            sr = snap["servo_read"]
            self.assertLessEqual(sr["r0"], sr["r1"])
            self.assertLessEqual(sr["r1"], arrival, "read before the gateway's arrival: one clock on one host")
            self.assertLessEqual(sr["clock_a"], sr["clock_b"])
            self.assertEqual(sr["joints"], [[1.5, 0.0, True], [2.5, 0.0, True]])
        self.assertEqual(len({s["servo_read"]["r0"] for s, _ in seen}), len(seen), "a new bracket per snapshot")

    def test_a_missing_pin_drops_the_whole_bracket(self):
        seen = self._collect(2, after=lambda: self._write(_values(2, drop="joint.1.vel-cmd")))
        self.assertTrue(seen)
        for snap, _ in seen:
            self.assertNotIn("servo_read", snap)

    def test_a_missing_clock_drops_it_too(self):
        seen = self._collect(2, after=lambda: self._write(_values(2, drop=CLOCK)))
        self.assertTrue(seen)
        for snap, _ in seen:
            self.assertNotIn("servo_read", snap)

    def test_no_bracket_without_the_gateway_asking(self):
        seen = self._collect(None)
        self.assertTrue(seen)
        for snap, _ in seen:
            self.assertNotIn("servo_read", snap)
