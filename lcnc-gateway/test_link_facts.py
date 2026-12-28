"""The Link's INI facts where they are read (gw_facts): what a fact says when
its read did not come, and through which Link it was read. What the facts
decide is their users' tests."""
import unittest
from unittest import mock

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import gw_facts  # noqa: E402
import gw_link  # noqa: E402
import link_fixture  # noqa: E402

MACHINE = {("KINS", "KINEMATICS"): "trivkins coordinates=XYZ", ("TRAJ", "LINEAR_UNITS"): "mm",
           ("EMCMOT", "SERVO_PERIOD"): "1000000",
           ("DISPLAY", "WEBUI_JOINT_JOG_BEFORE_HOMING"): "1",
           **{(f"JOINT_{j}", "MAX_VELOCITY"): "50" for j in range(3)},
           **{(f"JOINT_{j}", "MAX_ACCELERATION"): "500" for j in range(3)}}


class _Ini:
    """`linuxcnc.ini` of one machine; a question in `fails` cannot be read."""

    def __init__(self, says, fails=()):
        self.says, self.fails = says, fails

    def find(self, section, option, num=1):
        if (section, option) in self.fails:
            raise OSError("the disk did not answer")
        return self.says.get((section, option)) if num == 1 else None

    def findall(self, section, option):
        got = self.find(section, option)
        return [] if got is None else [got]


class _Facts(unittest.TestCase):
    def setUp(self):
        link_fixture.connect_fake(self)
        self.stat = link_fixture.current().stat
        self.stat.ini_filename = "/x/machine.ini"
        self.stat.kinematics_type = linuxcnc.KINEMATICS_IDENTITY
        self.stat.joints, self.stat.axis_mask = 3, 7
        self.says, self.fails = dict(MACHINE), set()
        self.enterContext(mock.patch.object(gw_facts, "_ini_open", lambda path: _Ini(self.says, self.fails)))
        self.enterContext(link_fixture.unread(
            ("kins_decl", "axis_joint_map", "coord_without_homing", "spindle_before_homing", "joint_jog",
             "ini_config", "_servo_period_cache", "_joint_acc_cache")))


class TestTheReadBesideTheCycle(_Facts):
    def test_the_cycle_asks_for_a_fact_it_has_not(self):
        seq = gw_link.current_link().seq
        with mock.patch.object(gw_facts._cycle_thread, "poll", True, create=True), \
                mock.patch.object(gw_facts._link_facts, "ask") as ask, \
                mock.patch.object(gw_facts, "_ini_open") as opened:
            self.assertIsNone(gw_facts._parse_kins_decl(), "unread until the read has come")
        ask.assert_called_with(seq)
        opened.assert_not_called()

    def test_a_whole_read_says_the_unit(self):
        self.assertEqual(gw_facts._read_link_facts(gw_link.current_link().seq), gw_facts._LinkFacts("mm"))

    def test_one_fact_that_stayed_unread_fails_the_whole_read(self):
        """Else the side read keeps an answer, and nobody asks again."""
        every = ("kins_decl", "axis_joint_map", "coord_without_homing", "spindle_before_homing", "joint_jog",
                 "_servo_period_cache", "_joint_acc_cache")
        for ask, names in ((("KINS", "KINEMATICS"), "kinematics, joints, jog before homing"),
                           (("JOINT_1", "MAX_VELOCITY"), "joints, jog before homing"),
                           (("TRAJ", "NO_FORCE_HOMING"), "NO_FORCE_HOMING"),
                           (("DISPLAY", "WEBUI_SPINDLE_BEFORE_HOMING"), "spindle before homing"),
                           (("DISPLAY", "WEBUI_JOINT_JOG_BEFORE_HOMING"), "jog before homing"),
                           (("EMCMOT", "SERVO_PERIOD"), "servo period"),
                           (("JOINT_1", "MAX_ACCELERATION"), "joint accelerations")):
            with self.subTest(names):
                self.fails.clear()
                self.fails.add(ask)
                with link_fixture.unread(every), \
                        self.assertRaisesRegex(gw_facts._LinkFactsUnread, f"not read: {names}$"):
                    gw_facts._read_link_facts(gw_link.current_link().seq)


class TestWhatAFactSays(_Facts):
    def test_a_joint_without_a_usable_speed_does_not_jog_before_homing(self):
        """The cap is a share of [JOINT_n] MAX_VELOCITY: without one there is none."""
        for speed in (None, "0", "-5", "fast"):
            with self.subTest(speed=speed), link_fixture.unread(("joint_jog", "axis_joint_map")):
                self.says[("JOINT_1", "MAX_VELOCITY")] = speed
                rows = {r["letter"]: r for r in gw_facts._joint_jog_facts()["axes"]}
                self.assertEqual((rows["X"]["joint"], rows["Y"]["joint"], rows["Z"]["joint"]), (0, None, 2))
                self.assertEqual(rows["Y"]["reason"], gw_facts.NO_JOINT_MAX_VEL)

    def test_kinematics_nobody_can_say_count_as_switchable(self):
        with mock.patch.object(gw_facts, "_parse_kins_decl", side_effect=RuntimeError("no answer")):
            self.assertTrue(gw_facts._kins_is_switchable())
        self.assertFalse(gw_facts._kins_is_switchable(), "trivkins, read")

    def test_settings_are_the_asked_links(self):
        """The cache is the published Link's: one that was replaced reads its own."""
        old = gw_link.current_link()
        self.says[("DISPLAY", "MAX_LINEAR_VELOCITY")] = "11"
        self.assertEqual(gw_facts._ini_config_of(old)[0]["max_jog_velocity"], 11.0)
        link_fixture.swap_connection(link_fixture.FakeConnection())
        new = gw_link.current_link()
        self.assertIsNot(new, old)
        with mock.patch.object(gw_facts._session, "ini_config", {"max_jog_velocity": 99.0}):
            self.assertEqual(gw_facts._ini_config_of(new)[0]["max_jog_velocity"], 99.0, "in memory")
            self.assertEqual(gw_facts._ini_config_of(old)[0]["max_jog_velocity"], 11.0)


if __name__ == "__main__":
    unittest.main()
