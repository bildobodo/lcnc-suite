# R709 · Kollision beim Auffrischen der Werkzeugdaten

17. Dezember 2026 · `2f741f10` und `7e695db8` · nur Teil A

## Aufbau

In beiden Archivkopien laufen die echten Gateway-Handler für Vorschau und
„Update metadata“ mit der Testbindung und temporären Dateien. Der Test
übernimmt die Revision der Vorschau. Bei den ersten drei Varianten führt
er jedes angebotene Update aus und liest die Bibliothek zurück. In der
vierten Variante prüft er die Vorschau allein.

Beide Werkzeuge heißen „D6“, haben D6 und unterscheiden sich durch ihre
Rohkennung und Länge. Anfangs gehört A mit 40 mm zu T1, B mit 60 mm zu
T2. Bei den ZIP-Dateien ohne `bit.id` nimmt der FreeCAD-Adapter den
Dateinamen ohne Endung als Kennung (`freecad_import.py:208,300`).

| Quelle | Rohkennungen A und B im Kollisionsfall | Gemeinsamer Vergleichswert |
|---|---|---|
| FreeCAD-ZIP | `Fräser D6.fctb` und `FrÃ¤ser D6.fctb` als getrennte Archivpfade | `Fräser D6` |
| FreeCAD in gemischter Bibliothek | `Volumen 5 Å³` und `Volumen 5 ų`, beide dreimal fehlgelesen | `Volumen 5 Å³` |
| Fusion in gemischter Bibliothek | dieselben zwei Zeichenketten als synthetische `guid` | `Volumen 5 Å³` |

Zum Vergleich dienen zwei eindeutig verschiedene ZIP-Dateinamen sowie
die unbeschädigten Kennungen des R708-Paars. Die Fusion-Kennungen
demonstrieren den vom Adapter akzeptierten Eingabebereich. Die ZIP-Probe
kommt ganz ohne vorgegebene Kennungen aus.

## Ergebnis

Die Tabelle zeigt die Ergebnisse für jede der drei Quellen im Kollisionsfall.
Die Spalten mit T-Nummern geben `metadata_refresh.updated` wieder.

| Versuch | Basis | Kopf | Bibliothek am Kopf nach dem Update |
|---|---|---|---|
| A und B am bisherigen Platz | T1, T2 | T1, T2 | A 40, B 60 |
| B und A vertauscht | keine | T1, T2 | **B 60, A 40** |
| Datei enthält nur B als T1 | keine | T1 | **B 60, B 60** |
| Nur A ist gespeichert, Datei enthält B und A vertauscht | T2 | T1, T2 | nur Vorschau |

Bei der letzten Variante hat T2 keinen Bibliothekseintrag. Geprüft wird,
ob der bereits gebundene Eintrag T1 geschützt bleibt. Das Verhalten des
alten Nummernabgleichs für ungebundene Werkzeuge ist hier kein Prüfkriterium.

`tool.tbl` blieb bei allen ausgeführten Aktualisierungen bytegleich.
In der Vorschau blieb der Name jeweils „D6“ auf beiden Seiten, kein Werkzeug
trug `text_repaired`. Im ZIP-Fall kann die Seite also zwei äußerlich gleiche
Zeilen ohne Hinweis auf den Kennungswechsel zur Bestätigung anbieten.

Die Basis besteht alle 24 Untertests. Am Kopf bestehen 15, die neun Konflikte
sind rot. Unveränderte Zuordnungen und sämtliche Kontrollen mit getrennten
Vergleichswerten bestehen auch am Kopf.

## Weitere Prüfungen am Kopf

- Die unveränderte [R708-Probe A](maschinentag.r708.codex-probes.md) besteht
  beide Testmethoden und alle 36 Untertests. Der frühere Unterschied zwischen
  der sauberen und der dreimal beschädigten Å³-Kennung ist behoben.
- 71 Tests und 583 Untertests aus `test_tool_text_repair.py`,
  `test_tool_refresh.py`, `test_fusion_import.py`, `test_freecad_import.py`,
  `test_example_tool_library.py` und `test_tool_table.py` bestanden.

## test_r709.py

In der temporären Kopie unter `lcnc-gateway` ausführen.

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -sq --tb=short test_r709.py -k test_swap
```

```python
import json
import test_tool_refresh as routes
from tool_table import _TOOL_META_FIELDS
from tool_import import decode_tool_blob
from test_freecad_import import archive


def damaged(s, n):
    for _ in range(n):
        s = s.encode().decode("latin1")
    return s


def make_file(kind, ids, order):
    if kind == "zip":
        paths = [f"Bit/{name}.fctb" for name in ids]
        bits = {paths[i]: {"version": 2, "name": "D6", "shape": "endmill.fcstd",
                           "parameter": {"Diameter": "6 mm", "Length": f"{(40, 60)[i]} mm",
                                         "CuttingEdgeHeight": "25 mm", "ShankDiameter": "6 mm"}}
                for i in order}
        return archive(bits, [{"nr": t, "path": paths[i]} for t, i in enumerate(order, 1)])
    tools = []
    for t, i in enumerate(order, 1):
        length = (40, 60)[i]
        if kind == "freecad":
            bit = {"version": 2, "id": ids[i], "name": "D6", "shape": "endmill.fcstd",
                   "parameter": {"Diameter": "6 mm", "Length": f"{length} mm",
                                 "CuttingEdgeHeight": "25 mm", "ShankDiameter": "6 mm"}}
            entry = {"bit": bit, "nr": t}
        else:
            entry = {"type": "flat end mill", "description": "D6", "unit": "millimeters",
                     "guid": ids[i], "post-process": {"number": t},
                     "geometry": {"DC": 6, "LB": 30, "OAL": length}}
        tools.append({"source": kind, "data": entry})
    return json.dumps({"format": "lcnc-tool-library", "version": 1, "tools": tools}).encode()


class TestR709(routes.TestMetadataRefreshRoutes):
    async def test_swap(self):
        g = routes.gateway
        table = b"T1 P1 Z-41 D6 ; D6\nT2 P2 Z-65 D6 ; D6\n"
        self.table.write_bytes(table)
        for kind, field in (("freecad", "source_id"), ("fusion360", "fusion_guid"), ("zip", "source_id")):
            for n in ((0, 1) if kind == "zip" else (0, 3)):
                ids = [damaged(s, n) for s in ("Volumen 5 Å³", "Volumen 5 ų")]
                if kind == "zip":
                    ids = ["Fräser D6", damaged("Fräser D6", n) if n else "Fräser D6 lang"]
                parsed, _ = decode_tool_blob(make_file(kind, ids, (0, 1)), "mm")
                meta = {str(t["T"]): {k: t[k] for k in _TOOL_META_FIELDS if t.get(k) is not None}
                        for t in parsed}
                assert [meta[k][field] for k in ("1", "2")] == ids and ids[0] != ids[1]
                for order in ((0, 1), (1, 0), (1,)):
                    with self.subTest(kind=kind, n=n, order=order):
                        self.store.save(meta)
                        self.raw = make_file(kind, ids, order)
                        preview = json.loads((await g.import_tool_library(self.upload())).body)
                        p = preview["metadata_refresh"]
                        assert all(not t.get("text_repaired") for t in preview["tools"])
                        assert all(r["description"] == r["current_description"] == "D6" for r in p["rows"])
                        if p["updated"]:
                            await g.refresh_tool_library_metadata(self.upload(), p["revision"], x_conn_key=self.conn_key)
                        after = self.store.load()
                        lengths = [after[k]["oal"] for k in ("1", "2")]
                        stored = [ids.index(after[k][field]) for k in ("1", "2")]
                        print("ORDER", kind, n, order, p["updated"], lengths, stored)
                        assert self.table.read_bytes() == table
                        self.assertEqual(p["updated"], [1, 2] if order == (0, 1) else [])
                        self.assertEqual(lengths, [40, 60])
                        self.assertEqual(stored, [0, 1])

                with self.subTest(kind=kind, n=n, order="old T1 only"):
                    self.store.save({"1": meta["1"]})
                    self.raw = make_file(kind, ids, (1, 0))
                    preview = await self.preview()
                    print("OLD1", kind, n, preview["updated"])
                    self.assertNotIn(1, preview["updated"])
```
