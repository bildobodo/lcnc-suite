"""A tool library whose texts were damaged on their way into the file (operator
2026-12-15: "Intarsienfräser … 5.7°" read wrong three times over): the import
undoes it, names it in the preview and stores nothing about it. stdlib only."""
import json
import unittest

from freecad_import import parse_freecad_data
from fusion_import import parse_fusion_library
from tool_import import decode_tool_blob, undo_misread
from tool_refresh import plan_metadata_refresh
from tool_table import _TOOL_META_FIELDS

NAMES = ("Intarsienfräser D6x20x50 5.7° R1", "6mm 20° Engraving Tool", "ÄÖÜ äöü ß Ø6 ±0.1 µm ½ é",
         "Größe „lang“ – 5 € ≤ 3 ⌀8", "Łódź řezák",
         "6 – 8 mm", "Fresa 30° ad alta velocità", "Сверло 5°", "ドリル ±0.1",
         # two real signs side by side that make ONE valid letter: once right
         # again, not read on into "ų", "İC", "COUPɠ" (Codex R708)
         "Volumen 5 Å³", "Ä°C 20", "COUPÉ\xa0: 5", "PRÈ\xa0: 5", "Storlek Å\xa05")


def damaged(text, times, codec="latin-1"):
    for _ in range(times):
        raw = text.encode()
        # what cp1252 leaves open the programs that read so keep as it is
        text = raw.decode("latin-1") if codec == "latin-1" else "".join(
            bytes((b,)).decode("cp1252") if b not in (0x81, 0x8D, 0x8F, 0x90, 0x9D) else chr(b) for b in raw)
    return text


def library(*names, **more):
    return {"data": [{"type": "flat end mill", "unit": "millimeters", "description": n, "guid": f"g{i}",
                      "post-process": {"number": i}, "geometry": {"DC": 6, "LB": 30, "OAL": 50}, **more}
                     for i, n in enumerate(names, 1)]}


class TestUndoMisread(unittest.TestCase):
    def test_once_or_several_times_in_either_reading(self):
        for name in NAMES:
            for codec in ("latin-1", "cp1252"):
                for times in (1, 2, 3, 4):
                    with self.subTest(name=name, codec=codec, times=times):
                        bad = damaged(name, times, codec)
                        self.assertNotEqual(bad, name)
                        self.assertEqual(undo_misread(bad), name)

    def test_the_mills_own_bytes(self):
        """T12 as it stood in the mill's table after the import of 2026-12-15."""
        self.assertEqual(undo_misread("Intarsienfr\xc3\x83\xc2\x83\xc3\x82\xc2\xa4ser D6x20x50 "
                                      "5.7\xc3\x83\xc2\x82\xc3\x82\xc2\xb0 R1"), NAMES[0])

    def test_a_right_text_stays(self):
        for text in ("", "6mm Endmill", *NAMES, "Ã", "Â 5", "ß°", "É°", "Ø°", "Fräser 5Â", "Сверло", "ドリル", "\udce4",
                     "Äµm", "Ä± 0.005", "Ä€ 12,50", "Ä'90", "Î© 5", "Ï† 30"):
            with self.subTest(text=text):
                self.assertEqual(undo_misread(text), text)

    def test_the_last_round_stays_where_it_could_be_either(self):
        """The price (Codex R708): Greek, Polish or Cyrillic letters alone leave
        no Â / Ã / â when read wrong once. Beside an umlaut or ° they do."""
        for name in ("φ 30", "Ω 5", "frez ł", "Сверло"):
            for codec in ("latin-1", "cp1252"):
                for times in (1, 2, 3):
                    with self.subTest(name=name, codec=codec, times=times):
                        self.assertEqual(undo_misread(damaged(name, times, codec)), damaged(name, 1, codec))
                        self.assertEqual(undo_misread(damaged(name + " 5°", times, codec)), name + " 5°")

    def test_damaged_in_part_is_left_alone(self):
        text = "Fräser " + damaged("6°", 1)
        self.assertEqual(undo_misread(text), text)


class TestTheImport(unittest.TestCase):
    def decode(self, data, encoding="utf-8"):
        return decode_tool_blob(json.dumps(data, ensure_ascii=False).encode(encoding), "mm")

    def test_every_text_of_the_tool_is_repaired_and_named(self):
        bad = damaged(NAMES[0], 3)
        more = {"holder": {"description": damaged("Spannzange kurz ü", 3), "unit": "millimeters"},
                "start-values": {"presets": [{"name": damaged("Alu weich, Nässe", 3), "n": 18000}]}}
        (tool, plain), skipped = self.decode(library(bad, "6mm Endmill"))
        self.assertEqual((tool["description"], tool["text_repaired"]), (NAMES[0], True))
        self.assertEqual((plain, skipped), (parse_fusion_library(library("x", "6mm Endmill"), "mm")[0][1], []))
        tool = self.decode(library(bad, **more))[0][0]
        self.assertEqual((tool["holder"], tool["presets"]),
                         ("Spannzange kurz ü", [{"name": "Alu weich, Nässe", "n": 18000}]))

    def test_the_blank_at_a_names_end(self):
        """Fusion's names lose their blanks, never a no-break space: a damaged "à"
        ends on one (Codex R708), and so does a "Š" whose last round stays — cut
        there it read as a right "Å" (Fable). A trim alone is no repair."""
        names = ("Fresa 30° ad alta velocità", "Fräser", "6mm")
        for times in (0, 1, 3):
            for codec in ("latin-1", "cp1252"):
                data = library(*(f" {damaged(n, times, codec)}\t" for n in names), "Ø6\xa0", "plain ")
                data["data"].append({**data["data"][0]})            # its number twice: skipped, named right too
                mixed = {"format": "lcnc-tool-library", "version": 1,
                         "tools": [{"source": "fusion360", "data": d} for d in data["data"]]}
                for source in (data, mixed):
                    with self.subTest(times=times, codec=codec, mixed=source is mixed):
                        tools, skipped = self.decode(source)
                        self.assertEqual([t["description"] for t in tools + skipped],
                                         [*names, "Ø6\xa0", "plain", names[0]])
                        self.assertEqual([t.get("text_repaired", False) for t in tools + skipped],
                                         [times > 0, times > 0, False, False, False, times > 0])
                for n in ("Nóż Š", "Ø5 Š", "Š", "Frez z płytką"):
                    with self.subTest(n, times=times, codec=codec):
                        seen = self.decode(library(damaged(n, times, codec)))[0][0]["description"]
                        self.assertIn(seen, (n, damaged(n, 1, codec)), "whole, right or damaged once")
        bit = {"version": 2, "id": "a", "name": "6mm ", "shape": "endmill.fcstd",
               "parameter": {"Diameter": "6 mm", "Length": "50 mm", "CuttingEdgeHeight": "30 mm", "ShankDiameter": "6 mm"}}
        self.assertEqual(self.decode(bit)[0][0]["description"], "6mm ", "FreeCAD's was never trimmed")
        mixed["tools"][0]["data"]["description"] = 5
        with self.assertRaisesRegex(ValueError, "LCNC tool 1"):    # refused as before, with its place
            self.decode(mixed)

    def test_the_identity_stays_as_the_file_has_it(self):
        """What an earlier import stored from the same damaged file is compared
        with it at a refresh (Fable, 2026-12-17)."""
        bad = damaged("Fräser", 3)
        tool = self.decode(library(bad, guid=bad, **{"start-values": {"presets": [{"guid": bad, "name": bad}]}}))[0][0]
        self.assertEqual((tool["description"], tool["fusion_guid"], tool["presets"]),
                         ("Fräser", bad, [{"guid": bad, "name": "Fräser"}]))
        bit = {"version": 2, "id": bad, "name": bad, "shape": "endmill.fcstd", "attribute": {"Material": bad},
               "parameter": {"Diameter": "6 mm", "Length": "50 mm", "CuttingEdgeHeight": "30 mm", "ShankDiameter": "6 mm"}}
        tool = self.decode(bit)[0][0]
        self.assertEqual((tool["description"], tool["material"], tool["source_id"], tool["source_metadata"]),
                         ("Fräser", "Fräser", bad, bit))

    def test_a_refresh_knows_the_tool_whichever_side_is_damaged(self):
        """Both directions and both sources; another tool stays another tool —
        also one whose identity is what a round too far would make of it."""
        def bit(name):
            return {"version": 2, "id": name, "name": name, "shape": "endmill.fcstd",
                    "parameter": {"Diameter": "6 mm", "Length": "50 mm", "CuttingEdgeHeight": "30 mm",
                                  "ShankDiameter": "6 mm"}}
        for right, others in (("Fräser", ("Bohrer", "Fraser")), ("Volumen 5 Å³", ("Volumen 5 ų",))):
            bad = damaged(right, 3)
            pairs = [(bad, bad), (right, bad), (bad, right), (right, right)]
            for make in (bit, lambda name: library(name, guid=name)):
                for stored, file in pairs + [(o, f) for o in others for f in (bad, right)] + [(f, o) for o in others for f in (bad, right)]:
                    with self.subTest(stored=stored, file=file, source=make(right).get("shape", "fusion")):
                        old = (parse_freecad_data if make is bit else parse_fusion_library)(make(stored), "mm")[0][0]
                        plan = plan_metadata_refresh(self.decode(make(file))[0], [], [{"T": 1, "D": 6.0}], {"1": old})
                        self.assertEqual(plan["updated"], [1] if (stored, file) in pairs else [])
                        if plan["updated"]:
                            self.assertEqual(plan["library"]["1"]["description"], right)

    def test_a_right_file_is_imported_as_before(self):
        for encoding in ("utf-8", "utf-8-sig", "utf-16"):
            with self.subTest(encoding=encoding):
                data = library(*NAMES)
                self.assertEqual(self.decode(data, encoding), parse_fusion_library(data, "mm"))

    def test_a_tool_skipped_for_its_number_is_named_right_too(self):
        data = library("a", damaged(NAMES[1], 2))
        data["data"][1]["post-process"]["number"] = 1
        self.assertEqual(self.decode(data)[1][0]["description"], NAMES[1])

    def test_the_mark_is_the_previews_alone(self):
        self.assertNotIn("text_repaired", _TOOL_META_FIELDS)


if __name__ == "__main__":
    unittest.main()
