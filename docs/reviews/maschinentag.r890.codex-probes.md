# R890 · Nachprüfung von MT-I412 und MT-I413

Basis `2164c121`, Zwischenstand `68febee4`, gemeinsamer Kopf `23aaccb5`. Geprüft wurde der eine neue Commit. Gegenüber R889 ändern sich `gateway_util.py`, `test_gateway_util.py` und `docs/decisions.md`. Die vorher geprüften Änderungen an Reichweite, Grenzrechnung und Jog-Test sind unverändert. `git diff --check 2164c121 23aaccb5` ist sauber.

## MT-I412 · Wo die Werkzeugdaten geschrieben werden

Jeder Versuch lief in einem temporären Abzug, mit einem künstlichen HOME schon für den Elternprozess. Vor jedem Versuch lag darin eine 28-Byte-Prüfdatei. Die Prüfung des Inhalts erfolgte mit `cmp`.

| Lauf | Prüfung in pytest | Datei im Eltern-HOME |
| --- | --- | --- |
| R889, nur Interpretertest | grün | ersetzt, 112129 Byte |
| R890, vollständige `test_gateway_util.py` | 460 Tests und 1971 Untertests grün | 28 Byte, inhaltsgleich |
| R890, nur die Übergabe von HOME an den Unterprozess entfernt | rot an `test_gateway_util.py:5057` | ersetzt, 112129 Byte |

Der letzte Versuch zeigt, dass die neue Prüfung den Fehler erkennt. Das Verzeichnis `d` ist im Test frisch. Die dort geforderte `.tool.mmap` kann daher aus keinem früheren Lauf stammen.

## MT-I413 · Vom Programm zur Darstellung

Jeweils ein eigener Prozess für `native_start_probe.py`, temporäre Dateien, Achsmaske 15, A auf 0, Maschinenbefehle gesperrt. Alle 16 Programme wurden auf allen drei Ständen ohne Parsefehler gelesen. Für die ersten zehn Fälle gingen die kodierten Ergebnisse zusätzlich durch `decodePreviewStreams`, `buildScrubTrack` und `roomEndOf` mit A als Tischachse. Angegeben ist die Anzahl der raumfesten Punkte von jeweils drei.

| Fälle im Skript, ab 0 | Basis | R889 | R890 |
| --- | ---: | ---: | ---: |
| 0–2, Spindelauswahl mit acos, asin und atan | 3 | 1 | 3 |
| 3–5, dieselben Funktionen in Polarwörtern | 3 | 1 | 3 |
| 6–8, zusätzlich ein echter A-Befehl beim Startwinkel | 3 | 1 | 1 |
| 9, A mit Leerzeichen nach dem Plus, Kommentar und Parameterzuweisung | 1 | 1 | 1 |

Für 0–5 stimmen die vollständigen dekodierten Nutzdaten des Kopfs wieder mit der Basis überein. Für 6–8 ist die Abweichung von der Basis richtig. Der explizite A-Befehl gilt ab Sequenz 2. Die 89 Bestandstests zu `reachController` und `scrubTrack` und der zusätzliche Vergleich der zehn Programme bestanden.

In den Fällen 10 und 11 erkennt der Textscan ABC. Der Worker bleibt bei `unknown=2` wie in R889, weil die gesonderte Zeilenklassifikation die Schreibweise keinem Eilgang sicher zuordnet. Das begrenzt den raumfesten Teil ebenfalls auf die Punkte vor Sequenz 2. Die Fälle 12–15 setzen keine Drehgrenze. Eine zusätzliche Prüfung mit `rs274 -g` aus A/B/C = 20/30/40 bestätigte bei zwölf zulässigen Beispielen die Achsenauswahl, darunter `G+0028.0`, `G+28.1`, `G+30 X0`, `G + 9 2 A5` und `G+28 M5 $acos[1] A0`. Zwei zusätzliche Kombinationen von G28 mit Polarkoordinaten lehnte der Interpreter ab.

Sechs weitere Änderungen in einer Wegwerfkopie wurden einzeln von den Bestandstests erkannt. Entfernen von `$`, `@` oder `^` aus der Wortklasse ließ jeweils den festen und den zufälligen Interpretervergleich scheitern. Rücknahme der Vorzeichen bei Referenzfahrt oder Versatz ließ die festen Fälle scheitern. Rücknahme nur im Vorfilter ließ `test_both_ways_say_the_same` scheitern.

## Gegenprobe in einem frischen Abzug

Vorausgesetzt werden die lokale Testumgebung mit LinuxCNC und die installierten UI-Abhängigkeiten. Für die alte Fassung ist das künstliche Eltern-HOME besonders wichtig. Hier wird es bereits vor dem ersten pytest-Aufruf gesetzt.

```sh
set -eo pipefail
D=$(mktemp -d)
PY="$PWD/lcnc-gateway/.venv/bin/python"
mkdir "$D/parent" "$D/base" "$D/prior"
git archive 2164c121 lcnc-gateway | tar -x --strip-components 1 -C "$D/base"
git archive 68febee4 lcnc-gateway | tar -x --strip-components 1 -C "$D/prior"
git archive 23aaccb5 lcnc-gateway scripts/test_fixtures examples/sim_config subroutines lcnc-webui/src lcnc-webui/package.json 'lcnc-webui/tsconfig*.json' 'lcnc-webui/vite*.ts' | tar -x -C "$D"
ln -s "$PWD/lcnc-webui/node_modules" "$D/node_modules"
cd "$D"
export HOME="$D/parent" OPENBLAS_NUM_THREADS=1
printf 'test file in temporary HOME\n' > sentinel
cp sentinel "$HOME/.tool.mmap"
(cd prior && "$PY" -B -m pytest -o addopts='' -q -p no:cacheprovider test_gateway_util.py::TestRotaryCommands::test_the_interpreter_moves_the_axes_the_scan_names)
wc -c "$HOME/.tool.mmap"
cp sentinel "$HOME/.tool.mmap"
(cd lcnc-gateway && "$PY" -B -m pytest -o addopts='' -q -p no:cacheprovider test_gateway_util.py)
cmp sentinel "$HOME/.tool.mmap"
"$PY" -B - <<'PY'
import sys, subprocess, json
from pathlib import Path
import msgspec
sys.path.insert(0, 'lcnc-gateway')
import gateway_util as g

cases = [
    'G0 X1 M5 $acos[1]', 'G0 X1 M5 $asin[0]', 'G0 X1 M5 $atan[0]/[1]',
    'G0 @5 ^acos[.5]', 'G0 @asin[.5] ^30', 'G0 @atan[1]/[1] ^30',
    'G0 X1 M5 $0 A cos[90]', 'G0 @5 ^acos[.5] A+ 0', 'G0 @asin[.5] ^30 A sin[0]',
    'G0 X1 A+ 0 ; A\n#1 = 7', 'G+28','G - - 30', 'G+28 X0', 'G+92 A5', 'G+52 A5', 'G+10 L2 P1 A0'
]
for i,line in enumerate(cases):
    program = 'G21 G90\nG0 X0 Y0 Z0\n'+line+'\nG0 X2\nM2\n'
    req = Path('case.json').resolve()
    req.write_text(json.dumps([program, "mm", 0, [490], {"rotary":True}]))
    payloads = []
    for directory in ('base', 'prior', 'lcnc-gateway'):
        path = Path(f'{i}-{directory}.msgpack').resolve()
        p = subprocess.run([sys.executable, '-B','native_start_probe.py', '@'+str(req),str(path)], cwd=directory,capture_output=True,timeout=8,check=True)
        out = msgspec.msgpack.decode(path.read_bytes())
        assert not out.get('parse_error'), (line,directory,out['parse_error'])
        payloads.append(out)
    a,b,c = payloads
    rot = [(r['rotary_cmd']['A'],r['rotary_cmd']['unknown']) for r in payloads]
    print(i, repr(line), g.rotary_word_lines(line),rot, 'base=head',a==c)
PY
cmp sentinel "$HOME/.tool.mmap"
cd lcnc-webui
mkdir -p node_modules
cat >src/review890.test.ts <<'TS'
import { expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { decode } from "@msgpack/msgpack";
import { decodePreviewStreams } from "./previewDecode";
import { buildScrubTrack, roomEndOf } from "./viewer/scrubTrack";

it("distinguishes spindle, polar and explicit A", () => {
  for (let i=0; i<10; i++) {
    const results = ["base","prior","lcnc-gateway"].map(folder=>{
      const g = decode(readFileSync(`../${i}-${folder}.msgpack`));
      const d = decodePreviewStreams(g as Parameters<typeof decodePreviewStreams>[0]);
      const t = buildScrubTrack(d.feed,d.rapid,d.kinsFrames,d.wcsEvents,d.subNames,
        d.tloEvents,d.rotaryCmd,d.startBelieved,d.startUnbound)!;
      expect(Array.from(t.seq!)).toEqual([1,2,3]);
      return roomEndOf(t, ["A"]);
    });
    console.log(i,results);
    expect(results).toEqual(i<6 ? [3,1,3] : i<9 ? [3,1,1] : [1,1,1]);
  }
});
TS
../node_modules/.bin/vitest run src/review890.test.ts src/viewer/reachController.test.ts src/viewer/scrubTrack.test.ts --silent=false --no-cache
```
