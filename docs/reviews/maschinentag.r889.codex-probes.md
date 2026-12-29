# R889 · Behobenes A-Wort, Werkzeugdaten und Spindelauswahl

Verglichen wurden `2164c121`, `a8641bee` und `68febee4`. Die Korrekturen wurden nur in einer temporären Kopie geprüft. Keine VM, kein Maschinenzugriff, kein eigener Browser- oder Gate-Lauf.

## MT-I412 · Der neue Interpretertest schreibt ins geerbte HOME

`lcnc-gateway/test_gateway_util.py:5045–5050` startet `rs274 -g` mit `cwd=d`. Das ändert das Arbeitsverzeichnis, während der Unterprozess weiter das HOME von pytest erbt. Im ersten Lauf in der Schreibsandbox scheiterte der Test mit `tool_mmap_creator() lseek fail: Bad file descriptor`. Für die Gegenprobe habe ich ausschließlich künstliche HOME-Verzeichnisse benutzt. Bereits der grüne Lauf in einem leeren Test-HOME hinterließ dort `.tool.mmap`.

| Versuch mit bestehender Prüfdatei im temporären Eltern-HOME | Vorher | Nachher | Test |
| --- | ---: | ---: | --- |
| `68febee4` | 28 Byte | 112129 Byte | grün |
| Nur für den Unterprozess `env={**os.environ, "HOME": d}` und den Ort der Datei geprüft | 28 Byte | 28 Byte, inhaltsgleich | grün |

Das Risiko für eine laufende Instanz ist im Projekt bereits belegt. Siehe `docs/testing.md:127–129`, `test_cal_routines.py:12–15,89–93` und `native_start_probe.py:1153–1161`. Die Probe trifft keine Aussage über den Zustand einer realen Maschine oder den HOME-Wert früherer Läufe.

## MT-I413 · Der Scanner beginnt mitten im Wert von `$`

```gcode
G21 G90
G0 X0 Y0 Z0
G0 X1 M5 $acos[1]
G0 X2
M2
```

In Zeile 3 bezeichnet `$acos[1]` die Spindel 0. Der lokale LinuxCNC-Quellstand 2.9.4 ruft in `interp_read.cc:399–410` aus `read_dollar` die Funktion `read_real_value` auf. Der eigenständige Interpreter mit A/B/C auf 20/30/40 behielt diese Winkel. Der native Offline-Worker mit Achsmaske 15 und A auf 0 akzeptierte das Programm in allen vier Kopien ohne Parsefehler. Nur das Feld `rotary_cmd` unterschied sich beim Vergleich von Basis und Kopf. Für die A-Tischachse ergab das Decodieren der jeweiligen Nutzdaten mit den Funktionen der Seite Folgendes.

| Stand | `rotary_cmd.A` | `unknown` | `roomEndOf(t, ["A"])` bei Sequenzen 1, 2, 3 |
| --- | --- | --- | --- |
| `2164c121` | null | null | 3 |
| `a8641bee` | null | null | 3 |
| `68febee4` | 2 | null | 1 |
| Kopf mit `([A-Z$])` als Wortanfang | null | null | 3 |

Hinter `$` beginnt `_LINE_WORD_RE.finditer` bei `ACOS0` und liest A mit dem Wert `COS0`. Auch `M5 $asin[0]` und `M5 $atan[0]/[1]` ergeben fälschlich A. Die Variante verschluckt den echten Befehl in `G0 X1 M5 $0 A cos[90]` nicht. Als Generatorerweiterung bieten sich zusammengehörige Paare aus `M5` und einer Auswahl mit Wert 0 an.

## Reproduktion beider Befunde

Im Repository starten. Das folgende Beispiel setzt **vor dem Test** ein privates Eltern-HOME und schreibt die Prüfdatei nur dort. Die Python-Umgebung benötigt die nativen Module und `rs274`. Die Bezeichnungen `base`, `prior`, `lcnc-gateway` und `variant` entsprechen den vier Tabellenzeilen.

```sh
set -eo pipefail
D=$(mktemp -d)
PY="$PWD/lcnc-gateway/.venv/bin/python"
mkdir "$D/base" "$D/prior" "$D/variant" "$D/parent"
git archive 2164c121 lcnc-gateway | tar -x --strip-components 1 -C "$D/base"
git archive a8641bee lcnc-gateway | tar -x --strip-components 1 -C "$D/prior"
git archive 68febee4 lcnc-gateway | tar -x --strip-components 1 -C "$D/variant"
git archive 68febee4 lcnc-gateway scripts/test_fixtures lcnc-webui/src lcnc-webui/package.json 'lcnc-webui/tsconfig*.json' 'lcnc-webui/vite*.ts' | tar -x -C "$D"
ln -s "$PWD/lcnc-webui/node_modules" "$D/node_modules"
cd "$D"
export HOME="$D/parent"
"$PY" -B - <<'PY'
from pathlib import Path
u = Path("variant/gateway_util.py")
s = u.read_text()
assert s.count("([A-Z]){_VALUE}") == 1
u.write_text(s.replace("([A-Z]){_VALUE}", "([A-Z$]){_VALUE}"))
p = Path("variant/test_gateway_util.py")
s = p.read_text()
before = 'r = subprocess.run([str(rs274), "-g", ngc], cwd=d, capture_output=True, text=True, timeout=60)'
after = '''r = subprocess.run([str(rs274), "-g", ngc], cwd=d, env={**os.environ, "HOME": d},
                               capture_output=True, text=True, timeout=60)
            self.assertTrue(os.path.exists(os.path.join(d, ".tool.mmap")))'''
assert s.count(before) == 1
p.write_text(s.replace(before, after))
PY
printf 'test file in temporary HOME\n' > sentinel
for folder in lcnc-gateway variant; do
  cp sentinel "$HOME/.tool.mmap"
  (cd "$folder" && "$PY" -B -m pytest -o addopts='' -q -p no:cacheprovider test_gateway_util.py::TestRotaryCommands::test_the_interpreter_moves_the_axes_the_scan_names)
  wc -c "$HOME/.tool.mmap"
  if [ "$folder" = variant ]; then cmp sentinel "$HOME/.tool.mmap"; fi
done
"$PY" -B - <<'PY'
import json, subprocess, sys
from pathlib import Path
import msgspec
root = Path.cwd()
program = "G21 G90\nG0 X0 Y0 Z0\nG0 X1 M5 $acos[1]\nG0 X2\nM2\n"
req = root / "case.json"
req.write_text(json.dumps([program, "mm", 0, [490], {"rotary": True}]))
data = []
for folder in ("base", "prior", "lcnc-gateway", "variant"):
    path = root / (folder + ".msgpack")
    subprocess.run([sys.executable, "-B", "native_start_probe.py", "@"+str(req), str(path)],
                   cwd=root/folder, stdout=subprocess.DEVNULL, check=True)
    record = msgspec.msgpack.decode(path.read_bytes())
    print(folder, record.get("parse_error"), record["rotary_cmd"])
    data.append(record)
assert data[0]==data[1]==data[3]
print([k for k in set(data[0]) | set(data[2]) if data[0].get(k) != data[2].get(k)])
PY
cd lcnc-webui
mkdir -p node_modules
cat >src/review889.test.ts <<'TS'
import { it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { decode } from "@msgpack/msgpack";
import { decodePreviewStreams } from "./previewDecode";
import { buildScrubTrack, roomEndOf } from "./viewer/scrubTrack";

it("compares inherited prefixes from both parses", () => {
  for (const folder of ["base","prior","lcnc-gateway","variant"]) {
    const g = decode(readFileSync("../" + folder + ".msgpack"));
    const d = decodePreviewStreams(g as Parameters<typeof decodePreviewStreams>[0]);
    const t = buildScrubTrack(d.feed, d.rapid, d.kinsFrames, d.wcsEvents, d.subNames,
      d.tloEvents, d.rotaryCmd, d.startBelieved, d.startUnbound)!;
    console.log(folder, Array.from(t.seq!), t.count, roomEndOf(t, ["A"]));
    expect(roomEndOf(t, ["A"])).toBe(folder === "lcnc-gateway" ? 1 : 3);
  }
});
TS
../node_modules/.bin/vitest run src/review889.test.ts --silent=false --no-cache --reporter=verbose
```

Die Erwartung für `lcnc-gateway` hält den beobachteten Fehler fest. Nach der Korrektur wäre der erwartete Wert für alle Stände 3.

## Weitere Proben

- [R888](maschinentag.r888.codex-probes.md) mit `G0 X1 A+ 0 ; A` und anschließender Parameterzuweisung erneut geprüft. Basis und neuer Kopf liefern gleiche Nutzdaten, `A=2`, `unknown=null` und einen raumfesten Punkt. MT-I411 ist geschlossen.
- `G28.0` und `G2 8` ergeben im Textscan ABC. Mit `G0 X5 Y0 Z0` davor und `G0 X2` danach liefert der Worker beim Startwinkel A=0 für beide `A=null, unknown=2`, für `G28` dagegen `A=2, unknown=null`. Die Zeilenklasse erlaubt bei den ersten beiden keine Zuordnung zum Eilgang. Der Test mit simuliertem vertrauenswürdigem Segment prüft nur den Scanner und die anschließende Grenzregel. `G+28` und `G+30` akzeptiert der Interpreter ebenfalls. Sie fehlen im Textscan, der Worker meldet im selben Beispiel auch hier `unknown=2`. Die Darstellung nimmt jeweils die konservative Grenze 2.
- `test_gateway_util.py` in privatem HOME am Kopf und in der Variante jeweils 460 Tests und 1971 Untertests grün. `reachController.test.ts` und `scrubTrack.test.ts` zusammen 89 grün, außerdem die beiden Vergleiche mit den Worker-Daten.
- Die [41 Jog-Fälle von R887](maschinentag.r887.codex-probes.md) mit simulierter Uhr für `2164c121` und `68febee4` ergaben identische Urteile, Rundenzahlen und Anmerkungszahlen. Vor jedem Druck bei `runs` die Intervalle 5 × 200, 201, 1600, 5 × 200 und 20 ms eingespeist. Erst der letzte Tick beendet die Wartezeit. Der Test prüft damit die Zeitbedingung. Die Ursache der gemeldeten WebGL-Pausen habe ich nicht selbst vermessen.
