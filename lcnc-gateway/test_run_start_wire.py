"""The run start guard's wire (plan run-playhead B v8 rule 2, Codex R728
Q728-1 (b)): `viewer_init` carries the configured joints — their count and
per joint LINEAR or rotary, the types the poll derives for the quiet send —
and the DECLARED linear unit ([TRAJ] LINEAR_UNITS through
`_declared_linear_unit`, never get_machine_units()'s mm for an unknown word).
The client compares the idle pose per joint in its own tolerance (0.01 mm
in the machine's unit, 0.01°); anything unknown leaves its guard off.
"""
import unittest
from unittest import mock

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import gateway  # noqa: E402
import link_fixture  # noqa: E402
import ws_fanout  # noqa: E402


class TheJointsOfTheTick(unittest.TestCase):
    """`viewer_init_joints`: the tick's types as they are, or nothing."""

    def test_the_types_in_joint_order(self):
        self.assertEqual(ws_fanout.viewer_init_joints((True, True, False, True)),
                         {"joints": 4, "joint_linear": [True, True, False, True]})

    def test_unread_types_are_none_never_a_guess(self):
        for unread in (None, ()):
            self.assertEqual(ws_fanout.viewer_init_joints(unread), {"joints": None, "joint_linear": None},
                             f"{unread!r}: the guard must stay off")



class TheDeclaredUnit(unittest.TestCase):
    """`linear_unit` in the build: the declared word or None."""

    def setUp(self):
        saved = dict(gateway._viewer_init_cache)
        self.addCleanup(lambda: (gateway._viewer_init_cache.clear(), gateway._viewer_init_cache.update(saved)))
        gateway._viewer_init_cache.clear()
        link_fixture.connect_fake(self)

    def test_mm_inch_and_unknown(self):
        for declared in ("mm", "in", None):
            gateway._viewer_init_cache.clear()
            with mock.patch.object(gateway, "_declared_linear_unit", lambda *_a, _d=declared: _d):
                out = gateway.build_viewer_init("/assets/")
            self.assertIn("linear_unit", out)
            self.assertEqual(out["linear_unit"], declared,
                             "the declared unit, None when unread — never a default mm")


if __name__ == "__main__":
    unittest.main()
