# R741 · Gegenproben zur Lauf-Anzeige B · 21. Dezember 2026

Basis `769fc821`, Kopf `88d99461`. Alle eigenen Läufe in einem
temporären Auszug des Kopfes. Die Varianten unten betreffen nur diesen
Auszug. Kein Zugriff auf die LAN-Sim oder die Maschine.

## Nachprüfung von R740

- `git diff --check 769fc821..88d99461` sauber. Der vorliegende Bericht
  `rg-fixb5.json` nennt den vollständigen Kopf, PASS und 22 Prüfungen.
- Vitest mit einem Worker und `--expose-gc`. 196/196 in `runDisplay`,
  `runWatcher`, `runStartGuard`, `trackHighlight`, `scrubTrack` und
  `statusStore`. Vite-Build und Chromium mit dem lokalen Test-Gateway
  unter der Projektsperre, 8/8 in `layout.spec.ts` und
  `sim-panel.viewer.spec.ts` (Filter
  `subroutine|park point back|start without a proven place|Codex R738`).
- [Unabhängige Fälle aus R740](maschinentag.r740.codex-probes.md)
  wiederholt. In allen zehn Zuständen liefert `resolveCurrentLine`
  null. Die reine `brk`-Zeile liefert null und `runOffPath=false`.
  Nach Entladen sind die geprüfte Spur und die unbenutzte Kontrolle
  bereits beim ersten GC-Prüfpunkt unerreichbar.
- Zusätzlich vier Offline-Wiedergaben der alten Mitschnitte über
  `useRunDisplay` mit und ohne Startschutz. Wie in R740 sind die
  Übernahmezeiten modelliert (Zeit des Bildes, Verbindung 1, Epoche 0,
  qualifiziert), Idle-Zeile 229, XYZ in mm, Spuren als vertraut ohne
  Unterprogrammkennzeichnung. Diese Wiedergaben dienen dem Vergleich.

| Mitschnitt | Laufende Bilder | Treffer auf 229 vor Bewegung ohne / mit Schutz | Andere Abspielkopfzeile ab Bewegung |
|---|---:|---:|---:|
| a5 | 889 | 0 / 0 | 0 |
| b3 | 884 | 7 / 0 | 0 |
| b5 | 895 | 6 / 0 | 0 |
| c5 | 889 | 0 / 0 | 1 |

In c5 bleibt Bild 278 bei `motion_line=601` ohne Position. Auf Bild
279 kommt Zeile 19. Die Bilder sind ab null gezählt.

## F2 und F3 mit den Hilfen aus runDisplay.test.ts

**F2.** In `parkTrack()` die letzte Zeile durch 453 ersetzen
(`t.lines[34] = 453`), den Zeilenindex neu bauen und alle Punkte als
vertraut markieren. Die Spur kennt keinen Unterprogrammzweig 453.
Nach `freshRun(t)` und `startAtPark()` jeweils `runAt(x,0,50,453)`
und `await nextTick()`. Bei X=0 liefert der Kopf `runCum=null`,
`runOffPath=true` und die aufgelöste Hauptzeile 453. In der Kopie mit
`noClaim(SUPPRESS)` bei einer verfehlten ersten Projektion sind es
null, false und keine Zeile. Bei X=399,9 liefern beide Varianten 549,9
und 453. Der nahe Fall bleibt mit diesen Eingängen mehrdeutig.

**F3.** Vor jedem Fall eine neue `parkTrack()` mit Länge 550.
Jeweils nach jedem Status ein `nextTick()`. Zwei Ausgangslagen

1. `startAtPark()` und `runAt(399.98,0,50,229)`. Der Lauf hat sich
   bewegt, die letzte Idle-Zeile ist noch gesperrt.
2. Einstieg schon laufend über `runAt(400,0,50,229)`. Abspielkopf
   auf 550, keine Sperre. Damit lässt sich ein verpasster Start nach
   einer bereits gezeigten Endposition nachstellen.

Dann `runAt(399.9,0,50,229,wechsel)`, anschließend
`runAt(0,0,45,19,wechsel)`. Drei getrennte Varianten von `wechsel`
ändern nur die Epoche (2), nur die Verbindung (2, im Test an
`adopt` durchgereicht) oder nur die Laufnummer (8 statt 7).
Alle drei Wechsel liefern jeweils dieselben Ergebnisse.

| Behandlung beim Wechsel | 229 noch gesperrt | 229 vorher angezeigt | Danach 19 in beiden Fällen |
|---|---:|---:|---:|
| Kopf | 549,9 | 549,9 | 55 |
| (i) und bestehende Sperre behalten, dazu (a) | null | 549,9 | 55 |
| Zusätzlich ohne Sperre die letzte positive Zeile vor der Lücke sperren | null | null | 55 |

Separater Versuch nur mit `guarded:true` statt false, bei Wechsel der
Epoche in Fall 1. Mit Zeile 1 in beiden bewegten Bildern fällt 549,9
weg. Mit durchgehend 229 bleibt 549,9. Die stärkere Variante merkt
sich die vorige positive Nummer vor Verarbeitung des Wechselbilds,
verwirft wie am Kopf Pose, Idle-Bezug, Position und Startzeile und
wendet die bestehende Freigabe durch eine andere positive Nummer an.

## Beobachter und Richter

Geprüfte Kopien aus `~/claude-work/runbar`, SHA-256 jeweils gekürzt
auf zwölf Stellen. `observer10.cjs` hat `ef1c1a95c4eb`, `acc10.py`
`512d985e10d5` und `accjudge.v7.py` `bca6de5d098d`.

**Store.** In der Vitest-Umgebung von `ws/statusStore.test.ts` auf
`onStatusAdopted` und wie der Beobachter synchron und post auf
`status.value` hören. Ein laufender Status mit `flushRaf()`, dann
`mergeStatusPatch({clients:[]})` und `noteBulkData("surface_points",1,[])`,
dazwischen jeweils ein Vue-Tick. Eine echte Übernahme, drei synchrone
und drei Post-Aufrufe. `!!statusAdoptionOf(sv)` ergibt true, false, false.

**Richter.** Synthetische Zweilaufdatei zum isolierten Test des
unveränderten v7. Aus `acc-a5-obs.json` zweimal die Zeilen 286–1176
einschließlich beider Idle-Bilder, Zeitversatz 500 s, eine Programm-ID,
Läufe 6 und 7, davor jeweils ID 5 bzw. 6. Spur 1 des Mitschnitts mit
`lineOk=1`, `sub=255` als Spur 0 der Probe. `runCum`, `rsp`,
`rls` und `phLine` aus der obigen B-Wiedergabe, vor der ersten
Position Etikett 0 / 232. Synthetisch ergänzt sind auch `shown=true`,
laufende `seq`, `ti=0`, Empfang vier ms vor Übernahme und passende
Treiberangaben. Kein echter observer10-Mitschnitt. Erster Treffer bei
Laufbild 43 auf 19, erste Arbeitsbewegung bei 45, Zeile 26 ab 50.

Jede Änderung einzeln ab der grünen Kontrolle mit
`python3 -I accjudge.v7.py obs.json --driver driver.json` geprüft.
Die sechs vorgeschlagenen Proben werden rot. Bei Nr. 4 kommt es auf
die Seite der Kante an.

| Änderung | Ergebnis v7 |
|---|---|
| Unverändert oder vorab gleiche ID und bis zum Treffer `rsp={cum:null}` | PASS |
| Endwert im ersten Bild, auch bei Verdopplung nur der späteren Spur | FAIL jeweils auch wegen 434,8 ≥ 433,8 |
| Alle Übernahmefakten fehlen oder nur Idle hat `q=false` | INVALID |
| Verborgener Start 300 oder vorzeitige Hauptzeile 3 bei `ml=0` | FAIL |
| Nur laufende Kante hat `q=false`, Idle-Empfang fehlt oder Alter 1001 ms | jeweils PASS |
| Nur andere Programm-ID an der Spur oder Treiber-Startzeile 41 statt 0 | jeweils PASS |
| Zweiter Lauf bleibt durchgehend `sending` oder Treiberreihenfolge vertauscht | jeweils PASS |
| Schon im Idle ID 7, vor dem ersten Treffer `rsp=null` | PASS |
| Vom ersten Treffer bis zum Ende durchgehend `rsp={cum:null}` | PASS |
| Noch auf der Idle-Pose schon 19, Index 21, `runCum=0`, Start ab da aufgehoben | PASS |
| Idle-Zeile 19, bis zum Treffer nur 0, dann dieselbe 19 | PASS |
| Beim Treffer auf 19 der Nachbarindex 22, Zeile 20 und gemeinsamer Grenzwert `cum[21]` | PASS |
| Laufbilder 43–49 ohne Anspruch, erste Anzeige erst auf 26 | PASS |
| Vor dem Treffer `off=true`, Etikett 19 bei `ml=19` | PASS, relevant für (a) |
| Feldangebot von A mit `ad=null` und `rsp='n/a'`, auch mit Ende und 229 am Start | jeweils INVALID |

Beim ausgelassenen Arbeitsbeginn bleiben von den 15 Bildern ab Bild
45 fünf ohne Treffer, zehn auf 26. Das Kriterium aus v6 hätte damit
keine einzige Zeile zwischen 18 und 24 gefunden.
