"""Where the proven table axes come from in the gateway: the INI line of the
Link and every machine model loaded (rotary_sides), put together anew at each
question."""
import json
import unittest
import unittest.mock

import test_command_dispatch as td  # noqa: F401 - the fake binding first, then gateway
import gateway
import gw_facts
import gw_machine
import gw_state
import rotary_sides
from link_fixture import connect_fake, current

XYZAC = 0b101111


class TestTableAxes(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir, self.traces = Path(d.name), []
        for target, name, value in ((gw_facts, "_table_joints", rotary_sides.TableJoints()), (gw_machine, "MACHINE_DIR", self.dir),
                                    (gw_machine, "_machine_cfg", {}), (gw_machine, "_machine_cfg_mtime", None),
                                    (gw_machine, "_config_warning_active", False), (gw_machine, "_config_warning_reason", ""),
                                    (gw_facts._session, "axis_joint_map", None),
                                    (gateway._trace, "emit", lambda tag, **kw: self.traces.append((tag, kw)))):
            p = unittest.mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def link(self, *lines, kins="xyzac-trt-kins"):
        said = dict(line.split(" = ") for line in lines)

        class Ini:
            def find(self, section, key):
                return said.get(key) if section == "DISPLAY" else kins if key == "KINEMATICS" else None

            def findall(self, _section, _key):
                return []
        p = unittest.mock.patch.object(gw_facts, "_ini_open", lambda _path: Ini())
        p.start()
        self.addCleanup(p.stop)
        connect_fake(self)
        st = current().stat
        st.ini_filename, st.joints, st.axis_mask = "/x/mill.ini", 5, XYZAC
        gw_facts._session.axis_joint_map = None

    def loads(self, table="AC", text=None):
        """machine.json, as the viewer's thread reads it."""
        model = {"groups": [{"id": "head", "parent": "root"}, {"id": "table", "parent": "root"}], "workGroup": "table", "toolGroup": "head",
                 "kinematics": [{"group": "table" if L in table else "head", "joint": j, "type": "rotate", "direction": "x" if L == "A" else "z"} for j, L in ((3, "A"), (4, "C"))]}
        (self.dir / "machine.json").write_text(json.dumps(model) if text is None else text)
        gw_machine._load_machine_config()

    def said(self, tag):
        return [kw for t, kw in self.traces if t == tag]

    BOTH = ("WEBUI_JOINT_AXES = X Y Z A C", "WEBUI_TABLE_AXES = A C")

    def test_the_ini_and_the_model_name_them(self):
        self.link(*self.BOTH)
        self.assertEqual(gw_facts._table_axes(), frozenset(), "no model yet")
        self.loads()
        self.assertEqual(gw_facts._table_axes(), {"A", "C"})
        self.assertEqual(gw_facts._decl_facts()["table_axes"], {"A", "C"})
        self.assertEqual(gw_state._NO_DECL_FACTS.keys(), gw_facts._decl_facts().keys())
        self.assertEqual(gw_state._status_runtime._get_table_axes(), {"A", "C"}, "the published status asks the same")

    def test_without_a_line_or_the_joint_order_there_is_none(self):
        for lines in (self.BOTH[:1], self.BOTH[1:]):
            with self.subTest(lines):
                self.link(*lines)
                self.loads()
                self.assertEqual(gw_facts._table_axes(), frozenset())
        self.assertEqual(self.said("policy.table_axes_invalid"), [])

    def test_an_axis_whose_joint_two_orders_name_differently_is_none(self):
        """Codex R853 MT-I370: joint 3 turns the table — A by the display's
        order, C by the kinematics' own."""
        for kins, left in (("trivkins coordinates=XYZCA", ""), ("trivkins coordinates=xyzac kinstype=BOTH", "AC"), ("trivkins", "AC"),
                           ("xyzac-trt-kins coordinates=XYZCA", ""), ("xyzac-trt-kins coordinates=XYZAC", "AC"),
                           ("trivkins coordinates=XYZAB", ""), ("trivkins coordinates=XYZACA", ""), ("trivkins coordinates=XYZA?", ""),
                           ("trivkins coordinates=", ""), ("trivkins coordinates=YXZAC", "AC"),
                           ("trivkins coordinates=XYZAC coordinates=XYZCA", "")):
            with self.subTest(kins):
                self.traces.clear()
                self.link(*self.BOTH, kins=kins)
                self.loads()
                self.assertEqual(gw_facts._table_axes(), frozenset(left))
                unsure = sorted(set("AC") - set(left))
                self.assertEqual([t["axes"] for t in self.said("policy.table_axes_joint_unsure")], [unsure] if unsure else [])
                self.assertEqual([r["joint"] for r in gw_facts._axis_joint_map()["axes"]], [0, 1, 2, 3, 4], "the jog's mapping is the display's")

    def test_only_the_axis_they_differ_on_is_none(self):
        self.link("WEBUI_JOINT_AXES = X Y Z A C", "WEBUI_TABLE_AXES = A C", kins="xyzac-trt-kins coordinates=XYZAZ")
        self.loads()
        self.assertEqual(gw_facts._table_axes(), {"A"})

    def test_a_line_that_is_wrong_is_none_and_said(self):
        self.link(self.BOTH[0], "WEBUI_TABLE_AXES = A B")
        self.loads()
        self.assertEqual(gw_facts._table_axes(), frozenset())
        self.assertEqual(len(self.said("policy.table_axes_invalid")), 1)

    def test_a_model_edited_meanwhile_takes_away_and_never_gives_back(self):
        self.link(*self.BOTH)
        self.loads()
        self.loads("C")
        self.assertEqual(gw_facts._table_axes(), {"C"})
        self.loads()
        self.assertEqual(gw_facts._table_axes(), {"C"})
        self.assertEqual([(t["before"], t["joints"]) for t in self.said("policy.table_joints")], [(None, [3, 4]), ([3, 4], [4])])

    def test_a_broken_or_missing_model_closes_until_the_restart(self):
        for how in ("broken", "missing"):
            with self.subTest(how):
                gw_facts._table_joints = rotary_sides.TableJoints()
                self.traces.clear()
                self.link(*self.BOTH)
                self.loads()
                if how == "broken":
                    self.loads(text="{")
                else:
                    (self.dir / "machine.json").unlink()
                    gw_machine._load_machine_config()
                self.assertEqual(gw_facts._table_axes(), frozenset())
                self.assertEqual(self.said("policy.table_joints")[-1]["joints"], [])
                self.assertEqual(self.said("policy.table_joints")[-1]["level"], "warn")
                self.loads()
                self.assertEqual(gw_facts._table_axes(), frozenset())

    def test_the_question_reads_no_file(self):
        """The status cycle and a write's thread ask it."""
        self.link(*self.BOTH)
        self.loads()
        self.assertEqual(gw_facts._table_axes(), {"A", "C"})
        with unittest.mock.patch.object(gw_facts, "_ini_open", side_effect=AssertionError("a file")), \
                unittest.mock.patch.object(gw_machine, "_load_machine_config", side_effect=AssertionError("a file")):
            self.assertEqual(gw_facts._table_axes(), {"A", "C"})


if __name__ == "__main__":
    unittest.main()
