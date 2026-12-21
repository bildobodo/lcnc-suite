# R745 · Nachprüfung MT-I201 · 21. Dezember 2026

Geprüft wurde `8574edac..866019359a9c485b7e01b5b5311c4b06e6afb70e`
in einem temporären Auszug. Der vorliegende Bericht `rg-fixb10.json`
nennt diesen Kopf, Basis `2ff44538`, und 22/22 PASS. Eigene Prüfungen
liefen lokal mit Vitest und gespeicherten Aufnahmen. Kein eigener
Zugriff auf die laufende LAN-Sim oder die Maschine.

## Sperre und Freigabe

- 244/244 Vitest-Fälle mit einem Worker und `--expose-gc` in
  `runDisplay`, `runWatcher`, `runStartGuard`, `scrubTrack`,
  `trackHighlight`, `statusStore` und `viewerPerf`.
- Die [sechs Wechselproben aus R744](maschinentag.r744.codex-probes.md)
  zusätzlich zum neuen Test unverändert ausgeführt. Alle sechs halten
  die 229 bei X 399,9 und 400 gesperrt. Die 19 übernimmt jeweils bei 55.
- Mit dem echten `ws/statusStore` an `useRunDisplay` und synthetischen
  Statusbildern die Epochenfolge 1, null, 3, 3, 3 wiederholt. Die
  Zeilen 30, 229, 248, 229, 19 ergeben `[205, null, null, null, 55]`.
  Beim zweiten Auftreten der 229 bleibt die angezeigte Zeile 0.
- Längere Gegenprobe auf der Parkspur ab 30 mit 22 Epochenwechseln.
  Die ersten positiven Nummern sind 31, 32, 229, 33, 31, 30 und
  34 bis 49. Je Wechsel zuerst 0 und null, dann die Nummer, bei
  ungerader Epoche ohne Versatz, danach alle bisherigen Nummern mit
  Versatz wiederholt. Alle bleiben ohne Position und mit SUPPRESS.
  Die neue 19 übernimmt bei 55. Separat nach 30 → 31 → 32 → 33 mit
  jeweils neuer Lauf-ID ein Idle auf 229 eingeschoben. Die zuvor
  gesperrte 31 übernimmt im nächsten Lauf sofort bei 215.
- [Vier Offline-Wiedergaben aus R743](maschinentag.r743.codex-probes.md)
  mit 6600 laufenden AUTO-Bildern und acht Startentscheidungen.
  Die Ergebnisdateien stimmen byteweise mit R744 überein. Diese
  Aufnahmen enthalten innerhalb der Läufe keinen Besitzerwechsel.

## Rotproben

Jeweils die beiden Fälle mit „after a hidden tail“ und „before the
release keeps every“ aus `runDisplay.test.ts` mit einer einzelnen
Änderung an `runDisplay.ts` ausgeführt.

| Variante | Beobachteter Fehler |
|---|---|
| Vorgänger `8574edac` | Alte 229 erhält Index 34 |
| MI201a, Set ersetzen | Alte 229 erhält Index 34 |
| MI201b, Set beim nächsten Wechsel leeren | Alte 229 erhält Index 34 |
| MF1a, kein Eintrag | 549,9 statt leer |
| MF1b, bestehende Sperre ohne `first` | 400 statt leer |
| MF1c, Set bei Freigabe ignorieren | 549,9 statt leer |
| MF1d, `first` bleibt gesetzt | 19 bleibt leer |
| MF1e, neue Sperre ohne `first` | 550 statt leer |

## Q744-2 · Welches Idle trägt die 229?

Die [Pufferprobe aus R744](maschinentag.r744.codex-probes.md#q744-2--zusammengefasste-läufe)
zweimal am neuen Kopf ausgeführt. Nur `motion_line` des ersten
übernommenen Idle bei X 399,9 geändert. Im nächsten Flush kommen
bei +100 ms der laufende Status der ID 7, bei +400 ms das Idle der
ID 7 und bei +700 ms der laufende Status der ID 8, alle auf 229.
Nur der letzte wird übernommen.

| Erstes Idle | Entscheidung | ID 8 bei X 400 auf 229 | Danach Zeile 19 |
|---|---|---|---|
| 0 | armed, 700 ms | 550, `atEnd` | 55 |
| 229 | armed, 700 ms | leer, SUPPRESS | 55 |

Der Unterschied folgt aus `runDisplay.ts:334,350–356`. Regel 6
sperrt die Nummer des übernommenen Idle. Im zweiten Fall bleibt die
229 deshalb gesperrt. Die unabhängige Kontrolle mit echter erster
Zeile 19 bei Z 45 und 40 liefert weiterhin 55 und 60.
