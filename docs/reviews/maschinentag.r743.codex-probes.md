# R743 · Lauf-Anzeige B · Gegenproben vom 21. Dezember 2026

Geprüft wurde `9a995c3e..4ecf3679796fa539797f647d80cce601a0c17cb1`.
Eigene Läufe in einem temporären Auszug mit lokalem Mock, Build und
Chromium unter der Projektsperre. Die LAN-Aufnahmen und der Trace wurden
offline gelesen. Kein eigener Zugriff auf die laufende Sim oder die
Maschine. `git diff --check` ist sauber. Der vorliegende Bericht
`rg-fixb8.json` nennt diesen Kopf und 22/22 PASS.

## Wechsel und Anzeige

- Vitest mit einem Worker und `--expose-gc` in `runDisplay`, `runWatcher`,
  `runStartGuard`, `scrubTrack`, `trackHighlight`, `statusStore` und
  `viewerPerf` ergibt 242/242.
- [Parkprobe aus R742](maschinentag.r742.codex-probes.md) mit dem
  liefernden Empfang wiederholt. X vor der Lücke 400, 399,98 oder 385
  auf Zeile 229, jeweils Wechsel der Verbindung, Epoche oder Lauf-ID.
  Bei X 399,9 und weiter 229 bleibt die Position neunmal leer. Bei
  (0, 0, 45) auf Zeile 19 folgt neunmal 55. Damit ist auch das
  verpasste Abschlussbild abgedeckt.
- Chromium mit einem Worker, Projekt `e2e`, 11/11 aus
  `collisions.viewer.spec.ts`, `layout.spec.ts` und `sim-panel.viewer.spec.ts`.
  Filter `bar.s slot says|R740|subroutine|park point back|start without a proven place|Codex R738`.
  Der Fall mit Idle zeigt wieder die eigene 7. Die Fälle mit
  Besitzerwechsel ohne Idle und mit leerer Zeit bleiben grün.

### Zusatzmessung zu Q743-2

Im temporären Test auf L7 zuerst die Zeit mit „~“ verlangt. Dann ohne
Idle die ID 15 auf 16 gewechselt, L7 und Ort behalten, auf `noPos`
und leeren Text gewartet und nach zwei Animationsbildern die Rechtecke
wie im Test auf 0,1 px gelesen. Zwei Varianten mit je drei Ansichten.
Mit Startzeile 0 → 7 wird in den breiten Ansichten auch der
Prüfhinweis zweizeilig. Zur Trennung der Effekte deshalb nochmals
mit Startzeile 0 → 0 gemessen.

| Ansicht | Zeitfeld y in px | Höhe in px | Breite in px | Leiste, Schieber und Prüffeld bei 0 → 0 |
|---|---|---|---:|---|
| desktop | 652,8 → 650,9 | 16,5 → 20,3 | 45 | alle vier Koordinaten je Box gleich |
| touch-fullhd | 728,8 → 726,9 | 16,5 → 20,3 | 45 | gleich |
| touch-portrait | 613,8 → 611,9 | 16,5 → 20,3 | 45 | gleich |

## Vier Aufnahmen, acht Läufe

Alle acht Einträge von `tools-frozen-r743.sha256` stimmen. Für jede
Aufnahme `acc-<Name>-obs.json` mit passendem `-driver.json` den Richter
`accjudge.v9.py` und die Gegenproben `acc-neg12.py` erneut ausgeführt.
Für die Gegenproben nur das temporäre Verzeichnis verlegt. Alle acht
Ausgaben stimmen byteweise mit den gespeicherten Ergebnissen überein.
Je Aufnahme 80/80 mit erwartetem Grund, insgesamt 320/320.

Zusätzlich die Übernahmen in Reihenfolge an `useRunDisplay` gespielt.
Status, Laufbasis und Übernahmezeiten aus der jeweiligen Zeile, Spur
aus den gespeicherten Punkten, Längen, Zeilen und Unterprogrammdaten,
Wechsel über `ti`, Vue jeweils bis `nextTick`. Verglichen wurden
`phIdx`, `phLine`, `off`, `rsp` und `runCum` (leer exakt, sonst
Toleranz 1e−5). Alle acht erzeugten Ereignisse stimmen mit den
`browser.run.start_guard`-Einträgen des Serien-Traces überein.

| Aufnahme | Laufende AUTO-Bilder | Abweichungen | Abstand der Empfänge je Start in ms | Altes Alter je Start in ms |
|---|---:|---:|---|---|
| b743 | 1770 | 0 | 26,1 / 22,8 | 36,5 / 38,4 |
| a743 | 1394 | 0 | 35,1 / 14,4 | 51,5 / 28,0 |
| c743 | 1728 | 0 | 23,3 / 522,0 | 36,4 / 4170,2 |
| bs743 | 1708 | 0 | 23,7 / 514,1 | 42,0 / 524,6 |

Diese Wiedergabe prüft die Anzeigeentscheidung für die aufgezeichneten
XYZ-Fälle. Die Aufnahmen zeigen die Programmleiste. Die Zeitleiste war
ausgeblendet und ist durch die separaten Browserfälle geprüft. Die
Wiedergabe reproduziert weder den realen Zeitverlauf noch die Grafiklast.

## Korrektur der letzten Spalte von § 7

`observer12.cjs:2–3,93` unterscheidet `lr` (Worker) und `lrp` (Seite).
Die letzte Spalte des Berichts lässt sich mit `ad.at − ad.lr`
nachstellen. Für den Vergleich mit `runDisplay.ts:157–160` und
`accjudge.v9.py:278–279` beide Zeitpunkte auf der Seite nehmen.
Je Datei über alle Übernahmen, p95 am sortierten Index ⌊0,95 n⌋.

| Aufnahme | n | Median in ms | p95 in ms | Maximum in ms | über 200 ms |
|---|---:|---:|---:|---:|---:|
| b743 | 1983 | 19,7 | 38,3 | 1133,5 | 7 |
| a743 | 1600 | 20,5 | 41,1 | 2160,8 | 5 |
| c743 | 1900 | 20,5 | 38,4 | 3673,3 | 6 |
| bs743 | 1902 | 20,3 | 38,1 | 1657,7 | 5 |

```python
import json
from pathlib import Path
from statistics import median

root = Path.home() / "claude-work/runbar"
for name in ("b743", "a743", "c743", "bs743"):
    rows = json.loads((root / f"acc-{name}-obs.json").read_text())["rows"]
    lag = sorted(r["ad"]["at"] - r["ad"]["lrp"] for r in rows)
    print(name, len(lag), median(lag), lag[int(.95 * len(lag))],
          lag[-1], sum(v > 200 for v in lag))
```

Bei b743, Folge 1093 auf Zeile 229, sind es 202,5 statt 198,5 ms.
Damit liegen 23 Übernahmen über 200 ms, weiterhin nur auf den
Zeilen 0, 587, 601 und 229. In c743 ist Folge 1045 bereits Idle
mit 229. In Folge 1046 liegen zwischen ältestem und letztem Empfang
3616,8 ms. Bis zur Übernahme des Idle vergehen ab dem letzten Empfang
43,7 ms. Folge 1047 kommt 522,0 ms nach dem liefernden Idle-Empfang
und wird 31,4 ms später übernommen. Das erklärt das alte Alter von
4170,2 ms. Der Richter und das Ereignis rechnen bereits richtig.

Für spätere Serien die Einzelbelege weiter prüfen. `acc-series743.sh`
übernimmt in `worst` in der Schleife nur den Rückgabewert von
`acc-one12.sh`. Der Ausgang der Gegenproben und die Zahl der
Trace-Ereignisse stehen im Protokoll. Allein der Rückgabewert der
Serie belegt diese beiden Punkte nicht.
