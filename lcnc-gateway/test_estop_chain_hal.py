"""The shipped E-Stop chain ends in the servo thread too (2026-12-05).

`iocontrol.0.emc-enable-in` makes task E-Stop the machine — but only while
task's main loop runs (emctaskmain.cc handles the aux E-Stop there). A VM
fault test with milltask stopped kept the axes moving for 11 s after the
latch had dropped. `motion.enable` is read by the motion controller in the
servo thread (control.c:786, "motion stopped by enable input") and stops
motion without task. The shipped HAL must drive BOTH from the one final
signal, and nothing else may drive `motion.enable`.
"""
import glob
import os
import re
import unittest

_HALLIB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                       "examples", "sim_config", "hallib")


def _nets(path):
    """Every `net <signal> <pins…>` of a HAL file: signal → its pin names
    (arrows dropped, comments stripped)."""
    out = {}
    with open(path) as f:
        for raw in f:
            line = raw.split("#", 1)[0].strip()
            if not line.startswith("net "):
                continue
            words = [w for w in line.split()[1:] if w not in ("=>", "<=", "<=>")]
            out.setdefault(words[0], []).extend(words[1:])
    return out


class TestEstopChainEnds(unittest.TestCase):
    def setUp(self):
        self.webui = _nets(os.path.join(_HALLIB, "lcnc_webui.hal"))

    def test_the_final_signal_reaches_task_and_the_servo_thread(self):
        pins = self.webui.get("webui-estop-final", [])
        self.assertIn("iocontrol.0.emc-enable-in", pins)
        self.assertIn("motion.enable", pins,
                      "a hung task must not keep the axes moving: the chain's end goes to motion.enable too")
        self.assertIn("and2.2.out", pins, "the final signal is the chain's last AND")

    def test_nothing_else_in_the_shipped_hal_drives_motion_enable(self):
        drivers = []
        for path in sorted(glob.glob(os.path.join(_HALLIB, "*.hal"))):
            for sig, pins in _nets(path).items():
                if "motion.enable" in pins:
                    drivers.append((os.path.basename(path), sig))
            with open(path) as f:
                text = f.read()
            self.assertIsNone(re.search(r"^\s*(setp|linkps|linksp)\b.*\bmotion\.enable\b", text, re.M),
                              f"{os.path.basename(path)} sets or links motion.enable outside the chain")
        self.assertEqual(drivers, [("lcnc_webui.hal", "webui-estop-final")])


if __name__ == "__main__":
    unittest.main()
