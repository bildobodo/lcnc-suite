# R710 · Kennungen beim Auffrischen der Werkzeugdaten

17. Dezember 2026 · `2f741f10..df3c4f0b` · Werkzeugimport, Teil A

## Wiederholung

Archivkopie von `df3c4f0b`, Verzeichnis `lcnc-gateway`, Testbindung und
temporäre Dateien. Die älteren Proben stammen unverändert aus
[R709](maschinentag.r709.codex-probes.md) und
[R708, Teil A](maschinentag.r708.codex-probes.md).

| Probe | Ergebnis am Kopf |
|---|---|
| R709, T-Nummern getauscht, Teildateien und Kontrollen | 24/24 grün |
| R708, Textfälle | 32/32 grün |
| R708, Zuordnung | 3/4 grün. Der alte Test erwartet auch bei geänderter Kennung ein Update |
| R710, Vorschau und Schreibversuch für beide Formate | 6/6 grün |
| Acht Testsuiten im Gateway | 136 Tests und 795 Untertests grün |

Der rote R708-Fall speichert die dreimal fehlgelesene Kennung
`Volumen 5 Å³` und liefert dieselbe Zeichenfolge unbeschädigt nach.
Die Vorschau meldet `updated=[]` und `Imported tool identity differs`.
„Alt“ mit 40 mm bleibt erhalten. Bei zwei identischen sauberen Kennungen
kommt „Neu“ mit 60 mm an. Das ist die beabsichtigte Grenze des Vergleichs.
`tool_refresh.py` hat an Basis und Kopf die Git-Objekt-ID
`918821e2fd5c6aa34e3559fe99b0ae0048228b99`.

## Neue Probe

Die Ausgangsdaten stammen aus den Quelladaptern vor der Textkorrektur.
Die Probe verwendet pro Quelle dreimal dieselbe Werkzeugnummer T1 und D6.
Sie übergibt bei jedem Schreibversuch die aktuelle Revision der Vorschau.

| Eingabe | Fusion | FreeCAD |
|---|---|---|
| Beschädigter Text, identische Kennung, UTF-8 | T1 aktualisiert, Halter und Presetname repariert, Preset-GUID erhalten | T1 aktualisiert, Material repariert, Kennung und Quellobjekt erhalten |
| Sauberer Text, identische Kennung, UTF-16 | T1 aktualisiert, kein Reparaturmerkmal | T1 aktualisiert, kein Reparaturmerkmal |
| Andere GUID bzw. bereinigte Kennung, UTF-8 | `Fusion tool identity differs` | `Imported tool identity differs` |

Bei beiden Konflikten hat die Datei keine weitere Zeile zum Aktualisieren.
Auch der direkte Aufruf mit der Vorschau-Revision endet mit HTTP 400.
Die Bibliothek bleibt bytegleich, der Speichervorgang wird nicht
aufgerufen und die beiden Versionszähler bleiben gleich. In allen
sechs Fällen bleibt die komplette `tool.tbl` einschließlich P7 und
Z−42,300000 bytegleich.

## Wiederholen

```sh
python3 -B -I -m pytest -p no:cacheprovider -o addopts= --tb=short -sq test_r709.py test_r708_a.py -k 'test_swap or test_708'
python3 -B -I -m pytest -p no:cacheprovider -o addopts= --tb=short -sq test_r710.py -k test_710
python3 -B -I -m pytest -p no:cacheprovider -o addopts= --tb=short -q test_tool_text_repair.py test_tool_refresh.py test_fusion_import.py test_freecad_import.py test_example_tool_library.py test_tool_table.py test_tool_store.py test_tool_commit_gateway.py
```

### test_r710.py

```python
import json
from fastapi import HTTPException
from freecad_import import parse_freecad_data
from fusion_import import parse_fusion_library
from test_tool_refresh import TestMetadataRefreshRoutes, gateway as g
from test_tool_text_repair import damaged, library
from tool_table import _TOOL_META_FIELDS


def fusion(key, text):
    return library(text, guid=key, **{
        "holder": {"description": text, "unit": "millimeters"},
        "start-values": {"presets": [{"guid": damaged("Fräser", 3), "name": text}]}})


def bit(key, text):
    return {"version": 2, "id": key, "name": text, "shape": "endmill.fcstd",
            "attribute": {"Material": text},
            "parameter": {"Diameter": "6 mm", "Length": "50 mm",
                          "CuttingEdgeHeight": "25 mm", "ShankDiameter": "6 mm"}}


class TestRoutes710(TestMetadataRefreshRoutes):
    async def test_710_refresh(self):
        name = "Intarsienfräser D6x20x50 5.7° R1"
        bad = damaged(name, 3)
        for make, parse, field, key, other, reason in (
            (fusion, parse_fusion_library, "fusion_guid", "fixed-1", "fixed-2", "Fusion"),
            (bit, parse_freecad_data, "source_id", damaged("Fräser", 3), "Fräser", "Imported"),
        ):
            original = make(key, bad)
            old = parse(original, "mm")[0][0]
            self.assertEqual(old["description"], bad)
            initial = {k: old[k] for k in (*_TOOL_META_FIELDS, "presets") if old.get(k) is not None}
            self.store.save({"1": dict(initial, local_note="keep"), "8": {"description": "other"}})
            for incoming, text, encoding in ((key, bad, "utf-8"), (key, name, "utf-16"),
                                              (other, "Fremd", "utf-8")):
                with self.subTest(source=make.__name__, encoding=encoding, same=incoming == key):
                    before = (self.root / "library.json").read_bytes()
                    counts = (len(self.saved_under_lock), g._tool_meta_version, g._tool_table_version)
                    doc = make(incoming, text)
                    self.raw = json.dumps(doc, ensure_ascii=False).encode(encoding)
                    data = json.loads((await g.import_tool_library(self.upload())).body)
                    self.assertIsNone(data["metadata_refresh_error"])
                    self.assertEqual(bool(data["tools"][0].get("text_repaired")), text == bad)
                    p = data["metadata_refresh"]
                    self.assertEqual((self.root / "library.json").read_bytes(), before)
                    if incoming == key:
                        self.assertEqual(p["updated"], [1])
                        result = await g.refresh_tool_library_metadata(
                            self.upload(), p["revision"], x_conn_key=self.conn_key)
                        self.assertEqual(result["updated"], 1)
                        meta = self.store.load()["1"]
                        self.assertEqual((meta[field], meta["description"], meta["local_note"]), (key, name, "keep"))
                        self.assertNotIn("text_repaired", meta)
                        if make is bit:
                            self.assertEqual((meta["material"], meta["source_metadata"]), (name, doc))
                        else:
                            self.assertEqual(meta["holder"], name)
                            self.assertEqual(meta["presets"], [{"guid": damaged("Fräser", 3), "name": name}])
                    else:
                        self.assertEqual(p["updated"], [])
                        self.assertEqual(p["rows"][0]["reason"], reason + " tool identity differs")
                        with self.assertRaises(HTTPException) as error:
                            await g.refresh_tool_library_metadata(
                                self.upload(), p["revision"], x_conn_key=self.conn_key)
                        self.assertEqual(error.exception.status_code, 400)
                        self.assertEqual(error.exception.detail, "No unambiguous existing tools to refresh")
                        self.assertEqual((self.root / "library.json").read_bytes(), before)
                        self.assertEqual((len(self.saved_under_lock), g._tool_meta_version, g._tool_table_version), counts)
                    self.assertEqual(self.store.load()["8"], {"description": "other"})
                    self.assertEqual(self.table.read_bytes(), self.table_bytes)
                    print("CASE", make.__name__, encoding, p["updated"], p["rows"][0]["reason"])
```

### Zählung in der Vorschau

Bei einem Werkzeug, dessen einziges beschädigtes Feld der Name
`φ 30` ist, bleibt die letzte mehrdeutige Runde bei allen drei Eingaben
stehen. Nach einer Fehlinterpretation fehlt `text_repaired`, nach zwei
und drei ist es jeweils `True`.

```python
from test_tool_text_repair import decode_tool_blob, library, damaged, json

for n in (1, 2, 3):
    t = decode_tool_blob(json.dumps(library(damaged("φ 30", n))).encode(), "mm")[0][0]
    print(n, repr(t["description"]), t.get("text_repaired"))
```
