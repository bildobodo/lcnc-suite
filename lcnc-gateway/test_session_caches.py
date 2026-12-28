"""What the gateway keeps of one connection (session_caches; refactoring R2d)."""
import ast
import unittest

import fake_linuxcnc
fake_linuxcnc.install()

import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gateway_source  # noqa: E402
import link_fixture  # noqa: E402
import linuxcnc  # noqa: E402
from session_caches import VIEWER_INITS_MAX, SessionCaches  # noqa: E402


class TestTheCaches(unittest.TestCase):
    def setUp(self):
        self.c = SessionCaches()

    def test_nothing_is_kept_at_first_and_after_the_clear(self):
        held = (self.c.viewer_init, self.c.prov, self.c.prov_rows_ensured)
        for name in self.c.ONE:
            self.assertIsNone(getattr(self.c, name))
            self.c.keep(name, name)
            self.assertEqual(getattr(self.c, name), name)
        self.c.keep_viewer_init(("k",), {"a": 1})
        self.c.prove(1, {})
        self.c.rows_are_there("/m.var")
        self.assertEqual(held, ({("k",): {"a": 1}}, {1: {}}, {"/m.var"}))
        self.c.clear()
        self.assertEqual({getattr(self.c, name) for name in self.c.ONE}, {None})
        self.assertEqual(held, ({}, {}, set()), "emptied where they are: a reader may hold one")
        self.assertTrue(all(a is b for a, b in zip(held, (self.c.viewer_init, self.c.prov, self.c.prov_rows_ensured))))

    def test_only_its_own_names(self):
        for name in ("limits", "prov", "viewer_init", "clear"):
            with self.subTest(name), self.assertRaises(AttributeError):
                self.c.keep(name, 1)
        with self.assertRaises(AttributeError):
            self.c.limits = 1

    def test_the_oldest_viewer_data_goes(self):
        for i in range(VIEWER_INITS_MAX + 1):
            self.c.keep_viewer_init((i,), {})
        self.assertEqual(list(self.c.viewer_init), [(i,) for i in range(1, VIEWER_INITS_MAX + 1)])

    def test_an_unknown_record_is_no_entry(self):
        self.c.prove(2, {"a": 1.0})
        self.c.prove(2, None)
        self.c.prove(3, None)
        self.assertEqual(self.c.prov, {})


class TestTheyAreTheLinks(unittest.TestCase):
    def full(self):
        for name in gw_facts._session.ONE:
            gw_facts._session.keep(name, {"old": name})
        gw_facts._session.keep_viewer_init(("k",), {"old": 1})
        gw_facts._session.prove(1, {"a": 1.0})
        gw_facts._session.rows_are_there("/old.var")

    def test_what_an_old_link_read_is_kept_by_nobody(self):
        """A → B with the same INI: the late reader of A stores nothing."""
        link_fixture.connect_fake(self)
        old = gw_link.current_link()
        link_fixture.publish(linuxcnc.stat())
        self.assertIsNot(gw_link.current_link(), old)
        for name in gw_facts._session.ONE:
            was = getattr(gw_facts._session, name)
            self.assertFalse(gw_facts._keep(name, old, {"old": name}))
            self.assertIs(getattr(gw_facts._session, name), was)
            self.assertTrue(gw_facts._keep(name, gw_link.current_link(), {"new": name}))
            self.assertEqual(getattr(gw_facts._session, name), {"new": name})
        self.assertFalse(gw_facts._keep("ini_config", None, {}))

    def test_each_is_kept_somewhere(self):
        """A getter that dropped its `_keep` would read the file each time."""
        kept = {n.args[0].value for n in ast.walk(gateway_source.tree()) if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Name) and n.func.id == "_keep"}
        self.assertEqual(kept, gw_facts._session.ONE)

    def test_each_end_of_a_link_empties_them(self):
        link_fixture.connect_fake(self)
        self.full()
        gw_link._revoke_link("test")
        self.assertEqual({getattr(gw_facts._session, name) for name in gw_facts._session.ONE}, {None})
        self.assertEqual((gw_facts._session.viewer_init, gw_facts._session.prov, gw_facts._session.prov_rows_ensured), ({}, {}, set()))
        self.full()
        link_fixture.publish(linuxcnc.stat())
        left = {name for name in gw_facts._session.ONE if getattr(gw_facts._session, name) is not None}
        self.assertLessEqual(left, {"axis_joint_map"}, "the new Link's own mapping, read before anyone can use it")
        self.assertNotEqual(gw_facts._session.axis_joint_map, {"old": "axis_joint_map"})
        self.assertEqual((gw_facts._session.viewer_init, gw_facts._session.prov, gw_facts._session.prov_rows_ensured), ({}, {}, set()))


if __name__ == "__main__":
    unittest.main()
