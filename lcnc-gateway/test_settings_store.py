"""Unit tests for settings_store (issue #33; device profiles, settings split
R334–R337). Pure — a temp file + an injected INI-key callable; no
linuxcnc/gateway import."""
import contextlib
import errno
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import settings_store
from settings_store import (CONFIRMED_DEVICE_SECTIONS, DEVICE_SECTIONS, FREE_SECTIONS, STRICT_SECTIONS,
                            MACHINE_SECTIONS, VALID_SECTIONS, DeviceExists, SettingsStore, Stale,
                            UnknownDevice, section_needs_arm, token_hash)

TOK_A = "a" * 32
TOK_B = "b" * 32


class _Base(unittest.TestCase):
    def setUp(self):
        fd, p = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        os.unlink(p)  # start with no file on disk
        self.path = Path(p)
        self.store = SettingsStore(self.path, lambda: "ini-A")

    def tearDown(self):
        if self.path.exists():
            self.path.unlink()

    @contextlib.contextmanager
    def held_write(self):
        """The disk holds the first write until `let_go`: (it began, let_go)."""
        begun, let_go, real = threading.Event(), threading.Event(), settings_store.atomic_write_bytes

        def disk(path, data):
            begun.set()
            let_go.wait(10)
            return real(path, data)
        with patch("settings_store.atomic_write_bytes", disk):
            yield begun, let_go

    def in_time(self, read):
        got = []
        t = threading.Thread(target=lambda: got.append(read()), daemon=True)
        t.start()
        t.join(2)
        self.assertTrue(got, "the read waits for the write")
        return got[0]

    def save(self, section, data, device=None, writer="w1", store=None):
        """A save on the section's current revision."""
        store = store or self.store
        rev = store.view_for(device)["revs"][section]
        return store.save_section(section, data, device=device, base_rev=rev, writer=writer)

    def file_entry(self, ini="ini-A"):
        return json.loads(self.path.read_text())[ini]

    def device(self, token, name="Dev", address=None, store=None):
        """A SAVED device (M8: only its own "Save device" makes a profile)."""
        return (store or self.store).save_device(token_hash(token), name, address)


class TestMachineSections(_Base):
    def test_save_then_load_section(self):
        self.save("keyboard", {"x": 1})
        self.assertEqual(self.store.load(), {"keyboard": {"x": 1}})
        self.assertEqual(self.store.load_section("keyboard"), {"x": 1})

    def test_machine_sections_stay_where_schema_1_had_them(self):
        # an older gateway still reads them (downgrade)
        self.save("toolsetter", {"x": 1})
        self.assertEqual(self.file_entry()["toolsetter"], {"x": 1})

    def test_version_bumps_on_save_and_reset(self):
        pid = self.device(TOK_A)
        v0 = self.store.version
        self.save("keyboard", {})
        self.assertEqual(self.store.version, v0 + 1)
        self.store.reset_device(pid)
        self.assertEqual(self.store.version, v0 + 2)

    def test_writes_preserve_other_inis(self):
        self.save("keyboard", {"a": 1})
        b = SettingsStore(self.path, lambda: "ini-B")
        self.save("keyboard", {"b": 2}, store=b)
        self.assertEqual(SettingsStore(self.path, lambda: "ini-A").load(), {"keyboard": {"a": 1}})
        self.assertEqual(SettingsStore(self.path, lambda: "ini-B").load(), {"keyboard": {"b": 2}})

    def test_a_section_must_be_saved_in_its_own_class(self):
        pid = self.device(TOK_A)
        with self.assertRaises(ValueError):
            self.store.save_section("display", {}, base_rev=0)
        with self.assertRaises(ValueError):
            self.store.save_section("keyboard", {}, device=pid, base_rev=0)

    def test_a_save_without_its_base_revision_is_refused(self):
        for bad in (None, "0", -1, True, 1.0):
            with self.assertRaises(ValueError):
                self.store.save_section("keyboard", {}, base_rev=bad)
        self.assertFalse(self.path.exists())

    def test_refuses_to_clobber_unparseable_file(self):
        self.path.write_text("{ not valid json")
        errors = []
        store = SettingsStore(self.path, lambda: "ini-A", on_load_error=errors.append)
        with self.assertRaises(RuntimeError):
            store.save_section("keyboard", {"x": 1}, base_rev=0)
        self.assertEqual(len(errors), 1)  # on_load_error fired once
        self.assertEqual(self.path.read_text(), "{ not valid json")
        self.assertEqual(store.version, 0)

    # Review round 7, UI-I12 rest A: the cache — the state every settings
    # blob to the WebUI is built from — only ever holds a WRITTEN state.
    def test_failed_write_leaves_cache_file_and_version_at_the_stored_state(self):
        self.save("keyboard", {"abort": "F8"})
        v = self.store.version
        full = OSError(errno.ENOSPC, "No space left on device")
        with patch("settings_store.atomic_write_bytes", side_effect=full):
            with self.assertRaises(OSError):
                self.save("keyboard", {"abort": "F9"})
        self.assertEqual(self.store.load(), {"keyboard": {"abort": "F8"}})
        self.assertEqual(self.store.version, v)
        self.assertEqual(self.file_entry()["keyboard"], {"abort": "F8"})
        self.assertEqual(SettingsStore(self.path, lambda: "ini-A").load(), {"keyboard": {"abort": "F8"}})
        self.assertEqual(self.store.view_for(None)["revs"]["keyboard"], 1)

    def test_no_read_waits_for_a_write(self):
        """Codex R819 MT-I304: the disk does not answer a write — every read
        goes on with the state from before it, and has the new one after."""
        pid = self.device(TOK_A)
        self.save("viewer", {"a": 1}, device=pid)
        self.save("toolsetter", {"x": 1})
        self.store.migrate_calibration("mm", lambda: None, ini="ini-A")
        st, v = self.store, self.store.version
        reads = {
            "load": st.load, "section": lambda: st.load_section("toolsetter"), "switches": st.features,
            "view": lambda: st.view_for(pid), "device": lambda: st.find_device(TOK_A), "list": st.list_devices,
            "calibration": st.calibration,
        }
        before = {n: r() for n, r in reads.items()}
        with self.held_write() as (begun, let_go):
            w = threading.Thread(target=lambda: self.save("viewer", {"a": 2}, device=pid))
            w.start()
            self.addCleanup(w.join, 5)
            self.addCleanup(let_go.set)
            self.assertTrue(begun.wait(5))
            for n, r in reads.items():
                with self.subTest(n):
                    self.assertEqual(self.in_time(r), before[n])
            self.assertEqual(st.version, v)
            let_go.set()
            w.join(5)
        self.assertEqual((st.view_for(pid)["settings"]["viewer"], st.version), ({"a": 2}, v + 1))

    def test_the_switches_wait_for_their_own_save(self):
        """Its admission asks whether a command runs: a command that began
        after it reads what this save stores."""
        off = {**self.store.features(), "probing": False}
        at_admission = []
        with self.held_write() as (begun, let_go):
            rev = self.store.view_for(None)["revs"]["features"]
            w = threading.Thread(target=lambda: self.store.save_section(
                "features", off, base_rev=rev, admit=lambda: at_admission.append(self.store.switching)))
            w.start()
            self.addCleanup(w.join, 5)
            self.addCleanup(let_go.set)
            self.assertTrue(begun.wait(5))
            self.assertEqual((at_admission, self.store.switching), ([True], True))
            got = []
            r = threading.Thread(target=lambda: got.append(self.store.features()["probing"]))
            r.start()
            r.join(0.2)
            self.assertEqual(got, [], "waits")
            let_go.set()
            r.join(5)
            w.join(5)
        self.assertEqual((got, self.store.switching), ([False], False))

        def refuse():
            raise PermissionError("no")
        with self.assertRaises(PermissionError):
            self.store.save_section("features", off, base_rev=rev + 1, admit=refuse)
        self.assertFalse(self.store.switching, "a refused one is over")
        self.save("machine", {}, None)
        self.assertFalse(self.store.switching)

    def test_failed_first_write_leaves_the_section_absent(self):
        with patch("settings_store.atomic_write_bytes", side_effect=OSError(errno.ENOSPC, "full")):
            with self.assertRaises(OSError):
                self.save("keyboard", {"abort": "F9"})
        self.assertEqual(self.store.load(), {})
        self.assertEqual(self.store.version, 0)

    def test_failed_reset_keeps_the_settings(self):
        pid = self.device(TOK_A)
        self.save("display", {"a": 1}, device=pid)
        v = self.store.version
        with patch("settings_store.atomic_write_bytes", side_effect=OSError(errno.EIO, "io")):
            with self.assertRaises(OSError):
                self.store.reset_device(pid)
        self.assertEqual(self.store.view_for(pid)["settings"]["display"], {"a": 1})
        self.assertEqual(self.store.version, v)

    def test_a_refusing_admission_writes_and_bumps_nothing(self):
        def refuse():
            raise PermissionError("Not armed — press Arm")
        with self.assertRaises(PermissionError):
            self.store.save_section("keyboard", {"a": 1}, base_rev=0, writer="w", admit=refuse)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.store.version, 0)
        self.assertEqual(self.store.view_for(None)["revs"]["keyboard"], 0)


class TestClassification(unittest.TestCase):
    def test_the_sections(self):
        self.assertEqual(MACHINE_SECTIONS & DEVICE_SECTIONS, frozenset())
        self.assertEqual(VALID_SECTIONS, MACHINE_SECTIONS | DEVICE_SECTIONS)
        self.assertEqual(FREE_SECTIONS, DEVICE_SECTIONS)
        self.assertTrue(CONFIRMED_DEVICE_SECTIONS <= DEVICE_SECTIONS)
        self.assertIn("simulation", CONFIRMED_DEVICE_SECTIONS)
        self.assertIn("macroBar", DEVICE_SECTIONS)
        self.assertIn("macros", MACHINE_SECTIONS)
        for s in MACHINE_SECTIONS:
            self.assertTrue(section_needs_arm(s))
        for s in DEVICE_SECTIONS:
            self.assertFalse(section_needs_arm(s))
        self.assertTrue(section_needs_arm("nonsense"))


class TestTheGatewaysOwnSection(_Base):
    """The active probe calibration (P5-1 c): the gateway alone writes it."""

    def admit(self, *_a):
        return None

    def test_every_client_save_is_refused(self):
        from settings_store import GATEWAY_SECTIONS
        self.assertEqual(GATEWAY_SECTIONS, {"probeCalibration"})
        self.assertTrue(GATEWAY_SECTIONS <= MACHINE_SECTIONS)
        for kw in ({}, {"device": "x"}):
            with self.assertRaisesRegex(PermissionError, "^Set by Apply or Reset$"):
                self.store.save_section("probeCalibration", {"value": 1}, base_rev=0, writer="w", **kw)
        self.assertIsNone(self.store.calibration())
        self.assertFalse(self.path.exists())

    def test_the_probe_section_loses_the_key_on_every_save(self):
        dropped = []
        s = SettingsStore(self.path, lambda: "ini-A", on_dropped=lambda *a: dropped.append(a))
        s.save_section("probe", {"slowFr": 5, "calOffset": 0.2}, base_rev=0, writer="w")
        self.assertEqual(s.load()["probe"], {"slowFr": 5})
        self.assertEqual(dropped, [("probe", "calOffset")])
        self.assertIsNone(s.calibration(), "a save migrates nothing")

    def test_a_save_before_the_migration_keeps_the_stored_offset(self):
        # MT-I39 (Codex R470): the persisted value, never the client's
        legacy = json.dumps({"ini-A": {"probe": {"calOffset": 0.2, "slowFr": 5}}})
        for data in ({"slowFr": 6, "calOffset": 0.2}, {"slowFr": 6}, {"slowFr": 6, "calOffset": 0.9}):
            self.path.write_text(legacy)
            s = SettingsStore(self.path, lambda: "ini-A")
            s.save_section("probe", data, base_rev=0, writer="w")
            self.assertEqual(json.loads(self.path.read_text())["ini-A"]["probe"], {"slowFr": 6, "calOffset": 0.2}, data)
            s.save_section("probe", {"slowFr": 7}, base_rev=1, writer="w")
            self.assertEqual(json.loads(self.path.read_text())["ini-A"]["probe"], {"slowFr": 7, "calOffset": 0.2})
            # a client sees the section as it was saved
            self.assertEqual(s.view_for(None)["settings"]["probe"], {"slowFr": 7})
            with self.assertRaises(Stale) as stale:
                s.save_section("probe", {"slowFr": 8}, base_rev=0, writer="another")
            self.assertEqual(stale.exception.data, {"slowFr": 7})

    def test_a_migrated_ini_s_save_carries_nothing(self):
        # a key an older version left beside the record: no source any more
        self.path.write_text(json.dumps({"ini-A": {"probe": {"calOffset": 0.2}, "probeCalibration": {"value": 0.1, "rev": 1}}}))
        s = SettingsStore(self.path, lambda: "ini-A")
        s.save_section("probe", {"slowFr": 6}, base_rev=0, writer="w")
        self.assertEqual(json.loads(self.path.read_text())["ini-A"]["probe"], {"slowFr": 6})

    def test_a_client_s_offset_never_becomes_the_source(self):
        for legacy in ({}, {"slowFr": 5}):
            self.path.write_text(json.dumps({"ini-A": {"probe": legacy}}))
            s = SettingsStore(self.path, lambda: "ini-A")
            s.save_section("probe", {"slowFr": 6, "calOffset": 0.9}, base_rev=0, writer="old page")
            self.assertEqual(json.loads(self.path.read_text())["ini-A"]["probe"], {"slowFr": 6})

    def test_an_unstored_save_leaves_the_source(self):
        self.path.write_text(json.dumps({"ini-A": {"probe": {"calOffset": 0.2, "slowFr": 5}}}))
        s = SettingsStore(self.path, lambda: "ini-A")
        before = self.path.read_bytes()
        with patch("settings_store.atomic_write_bytes", side_effect=OSError(errno.ENOSPC, "full")):
            with self.assertRaises(OSError):
                s.save_section("probe", {"slowFr": 6}, base_rev=0, writer="w")
        self.assertEqual((self.path.read_bytes(), s.load()["probe"]), (before, {"calOffset": 0.2, "slowFr": 5}))

    def test_the_migration_is_one_write_and_happens_once(self):
        self.path.write_text(json.dumps({"ini-A": {"probe": {"calOffset": 0.2, "slowFr": 5}},
                                         "ini-B": {"probe": {"calOffset": 0.9}}}))
        with patch("settings_store.atomic_write_bytes", side_effect=OSError(errno.ENOSPC, "full")):
            with self.assertRaises(OSError):
                self.store.migrate_calibration("mm", self.admit, ini="ini-A")
        self.assertIsNone(self.store.calibration())
        self.assertEqual(self.store.load()["probe"], {"slowFr": 5, "calOffset": 0.2}, "all or nothing")
        rec, made = self.store.migrate_calibration("mm", self.admit, ini="ini-A")
        self.assertTrue(made)
        self.assertEqual({k: rec[k] for k in ("value", "unit", "unit_basis", "state", "rev")},
                         {"value": 0.2, "unit": "mm", "unit_basis": "declared_legacy", "state": "active", "rev": 1})
        self.assertEqual(self.store.load()["probe"], {"slowFr": 5})
        self.assertEqual(self.store.view_for(None)["revs"]["probe"], 1, "the section changed")
        self.assertEqual(self.store.migrate_calibration("in", self.admit, ini="ini-A"), (rec, False))
        self.assertEqual(json.loads(self.path.read_text())["ini-B"], {"probe": {"calOffset": 0.9}}, "another INI's is its own")
        self.assertEqual(SettingsStore(self.path, lambda: "ini-A").calibration(), rec)

    def test_a_storage_job_names_its_ini_and_the_store_uses_exactly_it(self):
        # MT-I38 (Codex R470): never the key of the moment, never 'default'
        self.path.write_text(json.dumps({"ini-B": {"probe": {"calOffset": 0.9}}}))
        self.store.write_calibration({"value": 0.1, "unit": "mm", "state": "active"}, self.admit, ini="ini-B")
        self.assertEqual((self.store.calibration(), self.store.calibration("ini-B")["value"]), (None, 0.1))
        self.store.migrate_calibration("mm", self.admit, ini="ini-C")
        self.assertEqual(self.store.calibration("ini-C")["state"], "none")
        before = self.path.read_bytes()
        for ini in ("", "default"):
            with self.assertRaisesRegex(ValueError, "no machine INI"):
                self.store.write_calibration({"value": 0.5}, self.admit, ini=ini)
            with self.assertRaisesRegex(ValueError, "no machine INI"):
                self.store.migrate_calibration("mm", self.admit, ini=ini)
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_refused_migration_stores_nothing_and_stays_open(self):
        self.path.write_text(json.dumps({"ini-A": {"probe": {"calOffset": 0.2}}}))
        self.store = SettingsStore(self.path, lambda: "ini-A")
        before, v = self.path.read_bytes(), self.store.version

        def refuse():
            raise PermissionError("the origin went")
        with self.assertRaises(PermissionError):
            self.store.migrate_calibration("mm", refuse, ini="ini-A")
        self.assertEqual((self.path.read_bytes(), self.store.version, self.store.calibration()), (before, v, None))
        self.assertEqual(self.store.migrate_calibration("mm", self.admit, ini="ini-A")[0]["value"], 0.2)

    def test_a_write_s_admission_decides_under_the_lock(self):
        self.store.migrate_calibration("mm", self.admit, ini="ini-A")
        seen = []
        rec = self.store.write_calibration({"value": 0.1, "unit": "mm", "state": "active"},
                                           lambda r, f: seen.append((r["rev"], r["state"], f["probing"])), ini="ini-A")
        self.assertEqual((seen, rec["rev"], rec["value"]), ([(1, "none", True)], 2, 0.1))

        def refuse(_r, _f):
            raise PermissionError("Not armed — press Arm")
        v = self.store.version
        with self.assertRaises(PermissionError):
            self.store.write_calibration({"value": 0.5}, refuse, ini="ini-A")
        self.assertEqual((self.store.calibration(), self.store.version), (rec, v))

    def test_a_client_sees_it_with_the_machine_s_sections(self):
        self.store.write_calibration({"value": 0.1, "unit": "mm", "state": "active"}, self.admit, ini="ini-A")
        view = self.store.view_for(None)
        self.assertEqual(view["settings"]["probeCalibration"]["value"], 0.1)
        self.assertEqual(view["revs"]["probeCalibration"], 1)


class TestMigration(_Base):
    def schema1(self):
        self.path.write_text(json.dumps({"ini-A": {
            "display": {"theme": "dark"}, "viewer": {"projection": "perspective"},
            "panels": {"tabs": ["viewer"]}, "camera": {"showGrid": True},
            "macros": {"macros": [{"old": 1}], "bar": ["probe_z", "park"]},
            "keyboard": {"abort": "F8"},
        }, "ini-B": {"keyboard": {"abort": "F2"}}}))
        self.store = SettingsStore(self.path, lambda: "ini-A")

    def test_the_template_is_made_from_the_schema_1_display_sections_and_the_bar(self):
        self.schema1()
        v = self.store.view_for(None)
        s = v["settings"]
        self.assertEqual(s["display"], {"theme": "dark"})
        self.assertEqual(s["viewer"], {"projection": "perspective"})
        self.assertEqual(s["panels"], {"tabs": ["viewer"]})
        self.assertEqual(s["camera"], {"showGrid": True})
        self.assertEqual(s["macroBar"], {"bar": ["probe_z", "park"]})
        self.assertEqual(s["simulation"], {"enabled": False})
        self.assertEqual(s["keyboard"], {"abort": "F8"})
        # the earlier macros pass through; the bar is the device's now
        self.assertEqual(s["macros"], {"macros": [{"old": 1}]})
        self.assertEqual(v["device"], {"id": None, "name": ""})

    def test_a_read_never_writes(self):
        self.schema1()
        before = self.path.read_text()
        self.store.view_for(None)
        self.store.list_devices()
        self.store.find_device(TOK_A)
        self.assertEqual(self.path.read_text(), before)

    def test_the_first_write_stores_schema_2_and_keeps_every_schema_1_section(self):
        self.schema1()
        self.device(TOK_A)
        e = self.file_entry()
        self.assertEqual(e["_v2"]["schema"], 2)
        # schema 1 left as it was: an older gateway still reads its sections
        self.assertEqual(e["display"], {"theme": "dark"})
        self.assertEqual(e["macros"], {"macros": [{"old": 1}], "bar": ["probe_z", "park"]})
        self.assertEqual(self.file_entry("ini-B"), {"keyboard": {"abort": "F2"}})

    def test_the_migration_is_made_once(self):
        self.schema1()
        self.device(TOK_A)
        # a later schema-1 write (an older gateway) does not remake the template
        raw = json.loads(self.path.read_text())
        raw["ini-A"]["display"] = {"theme": "light"}
        self.path.write_text(json.dumps(raw))
        store = SettingsStore(self.path, lambda: "ini-A")
        self.assertEqual(store.view_for(None)["settings"]["display"], {"theme": "dark"})

    def test_an_empty_file_gives_every_device_section_empty_and_simulation_off(self):
        # M8 (Codex R625/R626): `{}` where the template has none — the
        # client reads it as its defaults, the same as a missing section
        s = self.store.view_for(None)["settings"]
        self.assertEqual(s, {"display": {}, "viewer": {}, "panels": {}, "camera": {}, "macroBar": {},
                             "simulation": {"enabled": False}})


INCOMPLETE_TEMPLATE = {"ini-A": {"_v2": {"schema": 2, "devices": {}, "revs": {},
                                         "template": {"display": {"theme": "dark"},
                                                      "simulation": {"enabled": True}}}}}


class TestDevices(_Base):
    # M8 (operator 2026-12-06, plan Codex R622–R626): no automatic profile —
    # a token the store does not know makes NOTHING; only the device's own
    # explicit "Save device" makes its profile.
    def test_an_unknown_token_makes_no_profile_and_writes_nothing(self):
        unsaved = []
        pid = self.store.bind(TOK_A, "10.0.0.2", claim=lambda p: self.fail("claimed"),
                              claim_unsaved=lambda h: unsaved.append((h, self.store._lock.locked())))
        self.assertIsNone(pid)
        self.assertEqual(unsaved, [(token_hash(TOK_A), True)], "marked unsaved under the lock, by its hash")
        self.assertFalse(self.path.exists(), "nothing written")
        self.assertEqual(self.store.list_devices(), [])
        self.assertIsNone(self.store.find_device(TOK_A))
        self.assertEqual(self.store.devices_version, 0)

    def test_a_saved_device_starts_from_the_template_simulation_off_named(self):
        self.path.write_text(json.dumps(INCOMPLETE_TEMPLATE))
        store = SettingsStore(self.path, lambda: "ini-A")
        v0, d0 = store.version, store.devices_version
        pid = self.device(TOK_A, "  Panel  ", "10.0.0.2", store=store)
        v = store.view_for(pid)
        self.assertEqual(v["settings"]["display"], {"theme": "dark"})
        self.assertEqual(v["settings"]["simulation"], {"enabled": False})   # OP1
        self.assertEqual(v["device"], {"id": pid, "name": "Panel"})
        [d] = store.list_devices()
        self.assertEqual((d["id"], d["name"], d["last_address"]), (pid, "Panel", "10.0.0.2"))
        self.assertIsNotNone(d["last_seen"], "last seen = the save")
        self.assertEqual(d["created"], d["last_seen"])
        self.assertNotIn("changed", d, "no 'never changed' any more")
        self.assertEqual(store.find_device(TOK_A), pid)
        self.assertEqual((store.version, store.devices_version), (v0 + 1, d0 + 1),
                         "the views and the list changed")

    # Codex R625/R626: an incomplete template gives the new profile EVERY
    # device section — `{}` where the template has none, its values kept
    def test_the_save_materialises_every_missing_device_section_as_empty(self):
        self.path.write_text(json.dumps(INCOMPLETE_TEMPLATE))
        store = SettingsStore(self.path, lambda: "ini-A")
        pid = self.device(TOK_A, store=store)
        stored = json.loads(self.path.read_text())["ini-A"]["_v2"]["devices"][pid]["sections"]
        self.assertEqual(stored, {"display": {"theme": "dark"}, "viewer": {}, "panels": {}, "camera": {},
                                  "macroBar": {}, "simulation": {"enabled": False}})
        # the template itself is unchanged
        self.assertEqual(json.loads(self.path.read_text())["ini-A"]["_v2"]["template"],
                         INCOMPLETE_TEMPLATE["ini-A"]["_v2"]["template"])

    def test_the_reset_materialises_every_missing_device_section_as_empty(self):
        self.path.write_text(json.dumps(INCOMPLETE_TEMPLATE))
        store = SettingsStore(self.path, lambda: "ini-A")
        pid = self.device(TOK_A, store=store)
        self.save("viewer", {"projection": "parallel"}, device=pid, store=store)
        self.save("simulation", {"enabled": True}, device=pid, store=store)
        # an old profile: a section missing (from the time of the automatic profiles)
        raw = json.loads(self.path.read_text())
        del raw["ini-A"]["_v2"]["devices"][pid]["sections"]["camera"]
        self.path.write_text(json.dumps(raw))
        store = SettingsStore(self.path, lambda: "ini-A")
        self.assertNotIn("camera", store.view_for(pid)["settings"], "an old profile is not filled up by a read")
        store.reset_device(pid)
        self.assertEqual({k: store.view_for(pid)["settings"][k] for k in DEVICE_SECTIONS},
                         {"display": {"theme": "dark"}, "viewer": {}, "panels": {}, "camera": {},
                          "macroBar": {}, "simulation": {"enabled": False}})

    def test_a_template_value_is_never_replaced_by_empty(self):
        self.path.write_text(json.dumps({"ini-A": {"_v2": {"schema": 2, "devices": {}, "revs": {}, "template": {
            "display": {"theme": "dark"}, "viewer": {"projection": "parallel"}, "panels": {"tabs": ["x"]},
            "camera": {"showGrid": True}, "macroBar": {"bar": ["park"]}, "simulation": {"enabled": False}}}}}))
        store = SettingsStore(self.path, lambda: "ini-A")
        pid = self.device(TOK_A, store=store)
        s = store.view_for(pid)["settings"]
        self.assertEqual((s["viewer"], s["panels"], s["camera"], s["macroBar"]),
                         ({"projection": "parallel"}, {"tabs": ["x"]}, {"showGrid": True}, {"bar": ["park"]}))

    def test_the_save_names_the_device_one_to_forty_characters(self):
        for bad in ("", "   ", "x" * 41, None, 5):
            with self.assertRaises(ValueError):
                self.store.save_device(token_hash(TOK_A), bad, None)
        self.assertFalse(self.path.exists(), "nothing written")
        self.assertEqual(self.store.view_for(self.device(TOK_A, "x" * 40))["device"]["name"], "x" * 40)

    def test_a_malformed_hash_is_refused(self):
        for bad in ("", "a" * 63, "A" * 64, TOK_A):
            with self.assertRaises(ValueError):
                self.store.save_device(bad, "Panel", None)
        self.assertFalse(self.path.exists())

    def test_the_save_publishes_its_binding_only_after_the_write_under_the_lock(self):
        order = []

        def admit():
            order.append(("admit", self.store._lock.locked(), self.path.exists()))

        def claim(pid):
            order.append(("claim", self.store._lock.locked(), self.path.exists()))
        pid = self.store.save_device(token_hash(TOK_A), "Panel", None, admit, claim)
        self.assertEqual(order, [("admit", True, False), ("claim", True, True)])
        self.assertEqual(self.store.find_device(TOK_A), pid)

    def test_a_refusing_admission_writes_nothing(self):
        def gone():
            raise PermissionError("Connection gone")
        with self.assertRaises(PermissionError):
            self.store.save_device(token_hash(TOK_A), "Panel", None, gone, lambda p: self.fail("bound"))
        self.assertFalse(self.path.exists())
        self.assertEqual((self.store.version, self.store.devices_version), (0, 0))

    def test_a_failed_write_binds_nothing(self):
        with patch("settings_store.atomic_write_bytes", side_effect=OSError(errno.ENOSPC, "full")):
            with self.assertRaises(OSError):
                self.store.save_device(token_hash(TOK_A), "Panel", None, None, lambda p: self.fail("bound"))
        self.assertIsNone(self.store.find_device(TOK_A))
        self.assertEqual(self.store.list_devices(), [])

    def test_a_second_save_of_the_same_token_makes_no_second_profile(self):
        pid = self.device(TOK_A)
        with self.assertRaises(DeviceExists):
            self.store.save_device(token_hash(TOK_A), "Again", None, None, lambda p: self.fail("bound"))
        self.assertEqual([d["id"] for d in self.store.list_devices()], [pid])

    def test_a_hello_after_the_save_binds_the_profile(self):
        pid = self.device(TOK_A, address="10.0.0.2")
        claimed = []
        self.assertEqual(self.store.bind(TOK_A, "10.0.0.3", claim=claimed.append,
                                         claim_unsaved=lambda h: self.fail("unsaved")), pid)
        self.assertEqual(claimed, [pid])
        [d] = self.store.list_devices()
        self.assertEqual(d["last_address"], "10.0.0.3", "a later hello records its address")

    def test_the_same_token_binds_the_same_profile(self):
        pid = self.device(TOK_A)
        self.assertEqual(self.store.bind(TOK_A, "a"), pid)
        self.assertEqual(self.store.bind(TOK_A, "b"), pid)
        self.assertEqual(self.store.find_device(TOK_A), pid)
        self.assertIsNone(self.store.find_device(TOK_B))
        [d] = self.store.list_devices()
        self.assertEqual(d["last_address"], "b")

    def test_only_the_tokens_hash_is_stored_and_the_list_never_shows_it(self):
        pid = self.device(TOK_A)
        text = self.path.read_text()
        self.assertNotIn(TOK_A, text)
        self.assertIn(token_hash(TOK_A), text)
        self.assertNotIn(pid, TOK_A)
        for d in self.store.list_devices():
            self.assertNotIn("token_sha256", d)
            self.assertNotIn(token_hash(TOK_A), json.dumps(d))
        self.assertNotIn("token_sha256", json.dumps(self.store.view_for(pid)))

    def test_a_malformed_token_is_refused_and_never_found(self):
        for bad in (None, "", "A" * 32, "a" * 31, "g" * 32, 123):
            with self.assertRaises(ValueError):
                self.store.bind(bad, None)
            self.assertIsNone(self.store.find_device(bad))
        self.assertFalse(self.path.exists())

    def test_device_sections_belong_to_their_device(self):
        a = self.device(TOK_A)
        b = self.device(TOK_B)
        self.save("simulation", {"enabled": True}, device=a)
        self.save("display", {"theme": "dark"}, device=a)
        self.assertEqual(self.store.view_for(a)["settings"]["simulation"], {"enabled": True})
        self.assertEqual(self.store.view_for(b)["settings"]["simulation"], {"enabled": False})
        self.assertEqual(self.store.view_for(b)["settings"]["display"], {})
        self.assertNotIn("simulation", self.store.load())

    def test_machine_sections_are_the_same_for_every_device(self):
        a = self.device(TOK_A)
        b = self.device(TOK_B)
        self.save("keyboard", {"abort": "F8"})
        self.assertEqual(self.store.view_for(a)["settings"]["keyboard"], {"abort": "F8"})
        self.assertEqual(self.store.view_for(b)["settings"]["keyboard"], {"abort": "F8"})

    def test_a_save_for_an_unknown_device_is_refused(self):
        with self.assertRaises(UnknownDevice):
            self.store.save_section("display", {}, device="nope", base_rev=0, writer="w")

    # R336/R337 (Codex): a saved device keeps its confirmed settings.
    def test_a_saved_device_keeps_its_profile_and_values(self):
        pid = self.device(TOK_A)
        self.save("simulation", {"enabled": True}, device=pid)
        self.store.rename_device(pid, "Panel")
        store = SettingsStore(self.path, lambda: "ini-A")   # later: a restarted gateway
        self.assertEqual(store.bind(TOK_A, None), pid)
        v = store.view_for(pid)
        self.assertEqual(v["settings"]["simulation"], {"enabled": True})
        self.assertEqual(v["device"]["name"], "Panel")

    def test_only_the_simulation_changes_the_list(self):
        # M8: the list's "never changed" is gone; a device section other than
        # the simulation does not change what the list shows
        pid = self.device(TOK_A)
        dv = self.store.devices_version
        self.save("display", {"theme": "dark"}, device=pid)
        self.assertEqual(self.store.devices_version, dv)
        self.save("simulation", {"enabled": True}, device=pid)
        self.assertEqual(self.store.devices_version, dv + 1)
        self.store.rename_device(pid, "Panel")
        self.assertEqual(self.store.devices_version, dv + 2)
        self.assertNotIn("changed", json.loads(self.path.read_text())["ini-A"]["_v2"]["devices"][pid])

    def test_an_old_profile_is_a_saved_device(self):
        # from the time of the automatic profiles: nameless, "changed" false
        self.path.write_text(json.dumps({"ini-A": {"_v2": {"schema": 2, "revs": {}, "template": {}, "devices": {
            "old1": {"token_sha256": token_hash(TOK_A), "name": "", "created": "2026-11-07T20:00:00",
                     "last_seen": "2026-12-05T08:00:00", "last_address": "127.0.0.1", "changed": False,
                     "sections": {"simulation": {"enabled": False}}, "revs": {}}}}}}))
        store = SettingsStore(self.path, lambda: "ini-A")
        self.assertEqual(store.bind(TOK_A, "127.0.0.1", claim_unsaved=lambda h: self.fail("unsaved")), "old1")
        [d] = store.list_devices()
        self.assertEqual((d["id"], d["name"], d["last_address"]), ("old1", "", "127.0.0.1"))
        self.assertNotIn("changed", d)

    def test_the_binding_is_claimed_under_the_stores_lock(self):
        # R338 SS-I04: the connection holds the profile before a delete can ask
        pid = self.device(TOK_A)
        held = []
        self.assertEqual(self.store.bind(TOK_A, None, claim=lambda p: held.append((p, self.store._lock.locked()))),
                         pid)
        self.assertEqual(held, [(pid, True)])

    def test_a_deleted_device_comes_back_unsaved(self):
        pid = self.device(TOK_A)
        self.store.delete_device(pid)
        unsaved = []
        self.assertIsNone(self.store.bind(TOK_A, None, claim=lambda p: self.fail("claimed"),
                                          claim_unsaved=unsaved.append))
        self.assertEqual(unsaved, [token_hash(TOK_A)])
        self.assertIsNone(self.store.find_device(TOK_A), "nothing is made on its own")
        # its own save makes a NEW profile, a new public id
        pid2 = self.device(TOK_A)
        self.assertNotEqual(pid2, pid)

    def test_reset_device_returns_the_template_with_simulation_off_and_keeps_the_name(self):
        pid = self.device(TOK_A)
        self.store.rename_device(pid, "Laptop")
        self.save("simulation", {"enabled": True}, device=pid)
        self.save("display", {"theme": "dark"}, device=pid)
        self.store.reset_device(pid)
        v = self.store.view_for(pid)
        self.assertEqual(v["settings"]["simulation"], {"enabled": False})
        self.assertEqual(v["settings"]["display"], {})
        self.assertEqual(v["device"]["name"], "Laptop")

    def test_rename_trims_and_bounds_the_name(self):
        pid = self.device(TOK_A)
        self.store.rename_device(pid, "  Panel  ")
        self.assertEqual(self.store.view_for(pid)["device"]["name"], "Panel")
        with self.assertRaises(ValueError):
            self.store.rename_device(pid, "x" * 41)
        with self.assertRaises(UnknownDevice):
            self.store.rename_device("nope", "x")

    def test_delete_is_the_only_way_a_profile_leaves(self):
        pid = self.device(TOK_A)
        self.store.delete_device(pid)
        self.assertEqual(self.store.list_devices(), [])
        self.assertIsNone(self.store.find_device(TOK_A))

    def test_a_refused_delete_keeps_the_profile(self):
        pid = self.device(TOK_A)

        def connected():
            raise PermissionError("Device connected — close it first")
        with self.assertRaises(PermissionError):
            self.store.delete_device(pid, admit=connected)
        self.assertEqual([d["id"] for d in self.store.list_devices()], [pid])

    def test_nothing_in_the_store_removes_a_profile_but_delete(self):
        # R337: no timer, no clean-up — the source has ONE place that drops a profile
        src = Path(__file__).with_name("settings_store.py").read_text()
        # (the profiles are reached through _devices since 2a's strict typing)
        self.assertEqual(src.count("del devices["), 1)
        self.assertEqual(src.count('["devices"]'), 0)
        for drop in ("devices.pop(", "devices.clear(", "devices.popitem("):
            self.assertNotIn(drop, src)
        self.assertNotIn("Timer(", src)
        self.assertNotIn("time.monotonic", src)

    def test_only_the_save_makes_a_profile(self):
        # M8: the source has ONE place that adds a profile — save_device
        src = Path(__file__).with_name("settings_store.py").read_text()
        self.assertEqual(src.count("devices[pid] = {"), 1)
        body = src[src.index("    def save_device("):src.index("    def _stale(")]
        self.assertIn("devices[pid] = {", body)


class TestRevisions(_Base):
    """A save names the revision it was made on (SS334-06): a section another
    writer changed since is refused with its current state."""

    def test_a_save_on_an_older_revision_by_another_writer_is_stale(self):
        pid = self.device(TOK_A)
        base = self.store.view_for(pid)["revs"]["simulation"]
        # the laptop (armed) switches the panel off …
        self.store.save_section("simulation", {"enabled": False}, device=pid, base_rev=base, writer="laptop")
        # … an old panel tab saves its earlier state later
        with self.assertRaises(Stale) as cm:
            self.store.save_section("simulation", {"enabled": True}, device=pid, base_rev=base, writer="panel")
        self.assertEqual(cm.exception.data, {"enabled": False})
        self.assertEqual(cm.exception.rev, base + 1)
        self.assertEqual(self.store.view_for(pid)["settings"]["simulation"], {"enabled": False})

    def test_a_strict_sections_save_names_exactly_the_current_revision(self):
        # MT780-02: the page-hide save (300 on revision 1) lands after the
        # newer WS save (400 on revision 1) of the SAME connection
        self.assertEqual(STRICT_SECTIONS, MACHINE_SECTIONS | {"simulation"})
        pid = self.device(TOK_A)
        for section in sorted(STRICT_SECTIONS - {"probeCalibration", "features"}):
            device = pid if section == "simulation" else None
            with self.subTest(section):
                base = self.store.view_for(device)["revs"][section]
                self.store.save_section(section, {"v": 400}, device=device, base_rev=base, writer="tab")
                with self.assertRaises(Stale) as cm:
                    self.store.save_section(section, {"v": 300}, device=device, base_rev=base, writer="tab")
                self.assertEqual((cm.exception.data, cm.exception.rev), ({"v": 400}, base + 1))
                self.assertEqual(self.store.view_for(device)["settings"][section], {"v": 400})
                self.assertEqual(self.store.save_section(section, {"v": 300}, device=device,
                                                         base_rev=base + 1, writer="tab"), base + 2)

    def test_a_writers_second_save_after_its_own_first_passes(self):
        # a free section: the tab's next change goes out before the reply to its first
        pid = self.device(TOK_A)
        base = self.store.view_for(pid)["revs"]["display"]
        self.store.save_section("display", {"a": 1}, device=pid, base_rev=base, writer="tab")
        rev = self.store.save_section("display", {"a": 2}, device=pid, base_rev=base, writer="tab")
        self.assertEqual(rev, base + 2)
        self.assertEqual(self.store.view_for(pid)["settings"]["display"], {"a": 2})

    def test_once_another_writer_came_between_the_chain_is_stale(self):
        pid = self.device(TOK_A)
        base = self.store.view_for(pid)["revs"]["display"]
        self.store.save_section("display", {"a": 1}, device=pid, base_rev=base, writer="tab")
        self.store.save_section("display", {"b": 1}, device=pid, base_rev=base + 1, writer="other")
        with self.assertRaises(Stale):
            self.store.save_section("display", {"a": 2}, device=pid, base_rev=base, writer="tab")

    def test_an_anonymous_writer_never_passes_a_newer_revision(self):
        pid = self.device(TOK_A)
        base = self.store.view_for(pid)["revs"]["display"]
        self.store.save_section("display", {"a": 1}, device=pid, base_rev=base, writer=None)
        with self.assertRaises(Stale):
            self.store.save_section("display", {"a": 2}, device=pid, base_rev=base, writer=None)

    def test_after_a_restart_only_the_current_revision_passes(self):
        self.save("keyboard", {"a": 1})
        store = SettingsStore(self.path, lambda: "ini-A")
        self.assertEqual(store.view_for(None)["revs"]["keyboard"], 1)
        with self.assertRaises(Stale):
            store.save_section("keyboard", {"a": 2}, base_rev=0, writer="w1")
        self.assertEqual(store.save_section("keyboard", {"a": 2}, base_rev=1, writer="w1"), 2)

    def test_a_revision_from_the_future_is_stale(self):
        with self.assertRaises(Stale):
            self.store.save_section("keyboard", {"a": 1}, base_rev=5, writer="w")

    def test_a_reset_makes_every_earlier_save_stale(self):
        pid = self.device(TOK_A)
        base = self.store.view_for(pid)["revs"]["display"]
        self.store.reset_device(pid)
        with self.assertRaises(Stale):
            self.store.save_section("display", {"theme": "dark"}, device=pid, base_rev=base, writer="w")
        # the file holds the new revisions: after a restart too
        store = SettingsStore(self.path, lambda: "ini-A")
        self.assertEqual(store.view_for(pid)["revs"]["display"], base + 1)
        with self.assertRaises(Stale):
            store.save_section("display", {"theme": "dark"}, device=pid, base_rev=base, writer="w")

    def test_revisions_are_per_device(self):
        a = self.device(TOK_A)
        b = self.device(TOK_B)
        self.save("display", {"theme": "dark"}, device=a)
        self.assertEqual(self.store.view_for(a)["revs"]["display"], 1)
        self.assertEqual(self.store.view_for(b)["revs"]["display"], 0)
        self.save("display", {"theme": "light"}, device=b, writer="other")


if __name__ == "__main__":
    unittest.main()
