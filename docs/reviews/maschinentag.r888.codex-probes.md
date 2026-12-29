# R888 · Belege zu MT-I411 und MT-I410

Verglichen wurden `2164c121` und `a8641bee`. Alle eigenen Proben liefen mit lokalen Kopien, synthetischem Status oder Fake-Bindung. Die Variante ändert ausschließlich den Vorfilter in einer dritten temporären Kopie.

## MT-I411 · Explizites A bei Startwert 0

```gcode
G21 G90
G0 X0 Y0 Z0
G0 X1 A+ 0 ; A
#1 = 7
G1 X2 F100
M2
```

Der native Offline-Interpreter akzeptiert das Programm. `native_start_probe.py` setzt die Achsmaske auf 15 und die Istpositionen auf 0. Der Aufruf von `linuxcnc.command` ist in der Probe gesperrt. Die beiden dekodierten Nutzdaten unterscheiden sich ausschließlich in `rotary_cmd`. In allen Fällen sind `seed.A = 0`, `unknown = null` und die Bahnfolge `[1, 2, 3]` gleich.

| Stand | `rotary_word_lines` | `rotary_cmd.A` | `roomEndOf(t, ["A"])` |
| --- | --- | --- | --- |
| Basis | `{3: "A"}` | 2 | 1 von 3 |
| Kopf | `{}` | null | 3 von 3 |
| Kopf mit erweitertem Vorfilter | `{3: "A"}` | 2 | 1 von 3 |

`gateway_util.py:5904,5951–5965` prüft vor dem Aufruf von `rotary_letters_on_line` den unveränderten Text. Der Vorfilter lässt Platz vor dem Vorzeichen zu, hinter dem Vorzeichen erwartet er direkt den Wert. Die vollständige Funktion entfernt den Kommentar und alle Leerzeichen und erkennt `A+0` korrekt. Die Basis fand die Zeile zufällig über `A\n#` am Ende des Kommentars. Die neue zweite Suche je Zeile verwirft diesen Treffer. Ohne Kommentar verlieren beide Stände das A, bei `A+0` erkennen es beide. Die Korrektur sollte die gültige Schreibweise direkt abdecken, damit Kommentar und nächste Zeile keinen Einfluss haben.

`gcode_parse_worker.py:1265–1270,1886–1893` übernimmt für die bei gleichem Winkel allein entscheidende Textprüfung das Ergebnis des Vorfilters. `scrubTrack.ts:325–337,363–370` zählt bei fehlender Grenze alle Punkte als geerbt. `ThreeViewer.vue:3261–3274` verwendet diesen Anteil für die raumfeste Darstellung bei Identitätskinematik. Die letzte Spalte wurde mit dem Decoder und den echten Bahn-Funktionen aus den jeweiligen MessagePack-Dateien ermittelt.

## Wiederholen

Für die beiden Programme unten die Dateien `sample.py` und `review888.test.ts` in einem leeren temporären Verzeichnis ablegen. Vom Repository aus mit `D` als absolutem Pfad zu diesem Verzeichnis ausführen. Die verwendete Python-Umgebung enthält die nativen Module des Offline-Interpreters.

```sh
PY="$PWD/lcnc-gateway/.venv/bin/python"
mkdir "$D/base" "$D/variant"
git archive 2164c121 lcnc-gateway | tar -x --strip-components 1 -C "$D/base"
git archive a8641bee lcnc-gateway | tar -x --strip-components 1 -C "$D/variant"
git archive a8641bee lcnc-gateway scripts/test_fixtures lcnc-webui/src lcnc-webui/package.json 'lcnc-webui/tsconfig*.json' 'lcnc-webui/vite*.ts' | tar -x -C "$D"
ln -s "$PWD/lcnc-webui/node_modules" "$D/node_modules"
cd "$D"
"$PY" -B sample.py
cp review888.test.ts lcnc-webui/src/
cd lcnc-webui
../node_modules/.bin/vitest run src/review888.test.ts --no-cache --reporter=verbose --silent=false
```

### sample.py

```python
import json, subprocess, sys
from pathlib import Path
import msgspec

root = Path.cwd()
f = root / "variant/gateway_util.py"
s = f.read_text()
a = r'_ROT_CANDIDATE_RE = re.compile(r"[ABC]\s*[-+]?'
assert s.count(a) == 1
f.write_text(s.replace(a, r'_ROT_CANDIDATE_RE = re.compile(r"[ABC]\s*(?:[-+]\s*)?'))
program = "G21 G90\nG0 X0 Y0 Z0\nG0 X1 A+ 0 ; A\n#1 = 7\nG1 X2 F100\nM2\n"
req = root / "case.json"
req.write_text(json.dumps([program, "mm", 0, [490], {"rotary": True}]))
data = []
for folder in ("base", "lcnc-gateway", "variant"):
    path = root / (folder + ".msgpack")
    subprocess.run([sys.executable, "-B", "native_start_probe.py", "@"+str(req), str(path)],
                   cwd=root/folder, stdout=subprocess.DEVNULL, check=True)
    record = msgspec.msgpack.decode(path.read_bytes())
    print(folder, record.get("parse_error"), record["rotary_cmd"])
    data.append(record)
print([k for k in set(data[0]) | set(data[1]) if data[0].get(k) != data[1].get(k)])
assert data[0] == data[2]
```

### review888.test.ts

Die Erwartung für den Kopf hält hier den beobachteten Fehler fest. Nach der Korrektur ist für alle drei Stände der Wert 1 zu erwarten.

```ts
import { it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { decode } from "@msgpack/msgpack";
import { decodePreviewStreams } from "./previewDecode";
import { buildScrubTrack, roomEndOf } from "./viewer/scrubTrack";

it("compares inherited prefixes from both parses", () => {
  for (const folder of ["base", "lcnc-gateway", "variant"]) {
    const g = decode(readFileSync("../" + folder + ".msgpack"));
    const d = decodePreviewStreams(g as Parameters<typeof decodePreviewStreams>[0]);
    const t = buildScrubTrack(d.feed, d.rapid, d.kinsFrames, d.wcsEvents, d.subNames,
      d.tloEvents, d.rotaryCmd, d.startBelieved, d.startUnbound)!;
    console.log(folder, Array.from(t.seq!), t.count, roomEndOf(t, ["A"]));
    expect(roomEndOf(t, ["A"])).toBe(folder === "lcnc-gateway" ? 3 : 1);
  }
});
```

## Weitere Prüfungen

- Für 144 Textvarianten aus A/B/C, beiden Vorzeichen, Leerzeichen oder Tab, `0`/`#2`/`[0]`, mit oder ohne `; A` sowie Folgezeile `#1=7` oder `M2` fand die vollständige Zeilenfunktion immer die Achse. Die Basis verlor 108, der Kopf 144, die Variante 0. Diese Matrix prüft den Textscan. Die native Gegenprobe oben prüft das konkrete Programm.
- 256 Vergleiche der neuen gekoppelten Rechnungen mit den getrennten Funktionen aus `2164c121`. Pro Kinematik acht Zufallsfolgen à 137 Segmente aus `TestVectorizedLimitChecks._segments` und `_bound` mit Seeds 8880 bis 8887, vier Grenzsätze, Faktoren 1 und 25,4. Identität, XYZAC-TRT, XYZBC-TRT und XYZACB-TRSRN lieferten jeweils dieselben Meldungen, Zähler und Flags.
- `test_gateway_util.py` am Kopf und mit dem geänderten Vorfilter jeweils 458 Tests und 1971 Untertests grün. `test_parse_witness.py`, `test_preview_wait.py`, `test_trace_bundle.py` und `test_coord_gateway.py` am Kopf jeweils separat grün. In der Sandbox blieb schon ein isolierter `asyncio.to_thread`-Aufruf hängen. Die asynchronen Tests liefen deshalb außerhalb der Sandbox.
- MT-I410 mit `reachController.test.ts` gegen den alten Controller vier rote und zwei grüne Fälle, am Kopf alle sechs grün. Mit `scrubTrack.test.ts` zusammen 89 grüne Tests, zusätzlich die obige Gegenprobe. Kein Browser- oder Gate-Lauf, kein Maschinenzugriff. `git diff --check 2164c121 a8641bee` sauber.
