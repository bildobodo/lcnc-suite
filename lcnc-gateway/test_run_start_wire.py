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

import gw_facts  # noqa: E402
import gw_instance  # noqa: E402
import gw_machine  # noqa: E402
import link_fixture  # noqa: E402
import ws_fanout  # noqa: E402


class TheRunsName(unittest.TestCase):
    """`viewer_init.lcnc_run`: a page keeps its preselections with it
    (operator 2026-12-28) — another run, another name; unbound, none."""

    def test_the_name(self):
        for bound, name in ((None, None), ((7, 100), "7:100"), ((7, 101), "7:101")):
            with mock.patch.object(gw_instance, "_bound_instance", bound):
                self.assertEqual(gw_instance._lcnc_run(), name)


class TheJointsOfTheTick(unittest.TestCase):
    """`viewer_init_joints`: the tick's types against its own configured
    count, or nothing (Codex R738 MT-I197: never a count from the list)."""

    NONE = {"joints": None, "joint_linear": None}

    def test_the_types_in_joint_order(self):
        self.assertEqual(ws_fanout.viewer_init_joints((True, True, False, True), 4),
                         {"joints": 4, "joint_linear": [True, True, False, True]})

    def test_unread_types_are_none_never_a_guess(self):
        for unread in (None, ()):
            self.assertEqual(ws_fanout.viewer_init_joints(unread, 4), self.NONE,
                             f"{unread!r}: the guard must stay off")

    def test_a_short_list_or_an_unknown_count_is_none(self):
        """Four configured joints and three types, or three types with the
        count unread / zero / not an int: the guard stays off — the fourth
        joint's motion would go unseen."""
        three = (True, True, True)
        for count in (4, None, 0, -1, True, 3.0, "3"):
            self.assertEqual(ws_fanout.viewer_init_joints(three, count), self.NONE,
                             f"count {count!r} with three types")

    def test_surplus_entries_are_cut(self):
        self.assertEqual(ws_fanout.viewer_init_joints((True, False, True, True), 3),
                         {"joints": 3, "joint_linear": [True, False, True]})

    def test_the_count_of_the_poll(self):
        """The poll reads STAT.joints as a positive int or None."""
        import status_runtime
        for raw, want in ((4, 4), (0, None), (None, None), (True, None), (-2, None), (4.0, None)):
            self.assertEqual(status_runtime.joint_count_of(raw), want, repr(raw))
        # the poll's two place facts from ONE tick: a type list cut to the
        # count, and the count itself (Codex's probe: 4 joints, 3 types)
        jl = status_runtime.joint_linear_of([{"jointType": 1}] * 3, 4)
        self.assertEqual(ws_fanout.viewer_init_joints(jl, status_runtime.joint_count_of(4)), self.NONE)
        jl4 = status_runtime.joint_linear_of([{"jointType": 1}] * 4, 4)
        self.assertEqual(ws_fanout.viewer_init_joints(jl4, status_runtime.joint_count_of(4)),
                         {"joints": 4, "joint_linear": [True] * 4})



class TheDeclaredUnit(unittest.TestCase):
    """`linear_unit` in the build: the declared word or None."""

    def setUp(self):
        saved = dict(gw_facts._session.viewer_init)
        self.addCleanup(lambda: (gw_facts._session.viewer_init.clear(), gw_facts._session.viewer_init.update(saved)))
        gw_facts._session.viewer_init.clear()
        link_fixture.connect_fake(self)

    def test_mm_inch_and_unknown(self):
        for declared in ("mm", "in", None):
            gw_facts._session.viewer_init.clear()
            with mock.patch.object(gw_facts, "_declared_linear_unit", lambda *_a, _d=declared: _d):
                out = gw_machine.build_viewer_init("/assets/")
            self.assertIn("linear_unit", out)
            self.assertEqual(out["linear_unit"], declared,
                             "the declared unit, None when unread — never a default mm")

    def test_what_is_wrong_with_the_model_reaches_the_banner(self):
        """Both words, joined; and gone again once nothing is wrong."""
        self.addCleanup(setattr, gw_machine, "_viewer_config_warning", gw_machine._viewer_config_warning)
        for pivot, rotary, said in (("no pivot", "no rotary", "no pivot; no rotary"), ("no pivot", None, "no pivot"),
                                    (None, "no rotary", "no rotary"), (None, None, "")):
            gw_facts._session.viewer_init.clear()
            with self.subTest(said), mock.patch.object(gw_machine, "kins_pivot_warning", lambda *_a, _p=pivot: _p), \
                    mock.patch.object(gw_machine, "rotary_model_warning", lambda *_a, _r=rotary: _r):
                gw_machine.build_viewer_init("/assets/")
                self.assertEqual(gw_machine._viewer_config_warning, said)


if __name__ == "__main__":
    unittest.main()
