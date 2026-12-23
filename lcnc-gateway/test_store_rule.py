"""The settings store's revision rule against the sequences the WebUI's model
of it plays too (lcnc-webui/src/storeRule.cases.json, storeRule.test.ts): the
random test of the page's save path is only as good as that model."""
import json
import tempfile
import unittest
from pathlib import Path

import settings_store
from settings_store import SettingsStore, Stale

RULE = json.loads((Path(__file__).resolve().parent.parent / "lcnc-webui/src/storeRule.cases.json").read_text())


class TestStoreRule(unittest.TestCase):
    def test_the_kept_history(self):
        self.assertEqual(settings_store._WRITES_KEPT, RULE["history"])

    def test_every_sequence(self):
        self.assertEqual({c["strict"] for c in RULE["cases"]}, {True, False})
        for case in RULE["cases"]:
            with self.subTest(case["name"]), tempfile.TemporaryDirectory() as tmp:
                store = SettingsStore(Path(tmp) / "settings.json", lambda: "ini")
                section = "keyboard" if case["strict"] else "display"
                self.assertEqual(section in settings_store.STRICT_SECTIONS, case["strict"])
                device = None if case["strict"] else store.save_device(settings_store.token_hash("a" * 32), "T", None)

                def save(writer, base, value, section=section, device=device, store=store):
                    return store.save_section(section, {"v": value}, device=device, base_rev=base, writer=writer)

                for i in range(case.get("repeat", 0)):
                    self.assertEqual(save(case["writer"], i, -1), i + 1)
                for writer, base, value, want in case["steps"]:
                    before = store.view_for(device)
                    held, rev = before["settings"].get(section), before["revs"][section]
                    if want == "stale":
                        with self.assertRaises(Stale) as cm:
                            save(writer, base, value)
                        self.assertEqual((cm.exception.data, cm.exception.rev), (held, rev))
                        self.assertEqual(store.view_for(device)["settings"].get(section), held)
                    else:
                        self.assertEqual(save(writer, base, value), want)
                        self.assertEqual(store.view_for(device)["settings"][section], {"v": value})


if __name__ == "__main__":
    unittest.main()
