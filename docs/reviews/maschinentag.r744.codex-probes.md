# R744 · Lauf-Anzeige B nach zwei Besitzerwechseln · 21. Dezember 2026

Geprüft wurde `4ecf3679..8574edacfa115c38f341fb98a95311e9c6f66552`.
Eigene Versuche in einem temporären Auszug, ohne Zugriff auf die laufende
LAN-Sim oder die Maschine. `git diff --check` ist sauber. Der vorliegende
Bericht `rg-fixb9.json` nennt diesen Kopf, PASS und 22 Prüfungen.

## Kontrollen

- Vitest mit einem Worker und `--expose-gc` in `runDisplay`, `runWatcher`,
  `runStartGuard`, `scrubTrack`, `trackHighlight`, `statusStore` und
  `viewerPerf` ergibt 243/243.
- Der neue Fall „after a hidden tail“ scheitert mit `runDisplay.ts` aus
  `4ecf3679` bei 550. Die fünf Gegenänderungen aus § 1 einzeln am neuen
  Kopf wiederholt. MF1a und MF1c zeigen 549,9, MF1b zeigt 400, MF1d lässt
  die 19 leer und MF1e zeigt 550. Alle fünf werden erkannt.
- [Offline-Wiedergabe aus R743](maschinentag.r743.codex-probes.md) mit
  den vier Aufnahmen wiederholt. Keine Abweichung auf den 6600 laufenden
  AUTO-Bildern, alle acht Entscheidungen wieder `armed`. In jedem der
  acht Läufe ist das Tripel Verbindung, Epoche und Lauf-ID über alle
  laufenden Bilder konstant. Damit ist dies eine Kontrolle der bisherigen
  Anzeige. Den Doppelwechsel prüfen die folgenden synthetischen Folgen.

## MT-I201 · Vor der Freigabe geht eine gesperrte Zeile verloren

Gleiche Parkspur wie im F1-Test. Mit dem echten `ws/statusStore` an
`useRunDisplay` über `status` und `statusAdoptionOf` nachgestellt.
Je Zeile ein `handleStatusMessage` und ein Flush mit anschließendem
`nextTick`. Konstante Verbindung, Lauf 7, AUTO laufend, Y und Versatz 0.
Nach Bild 1 `noteVisibility(true)`, dann `noteVisibility(false)`.
Bild 2 trägt noch keine Epoche, Bild 3 die neue. Ein solches Zwischenbild
ist nach `gateway.py:19971–19972,20085,20906–20909` möglich.

| Bild | Epoche | qualifiziert | X / Z | motion_line | runCum am Kopf | mit erhaltener Sperre |
|---|---|---|---|---:|---:|---:|
| 1 | 1 | ja | 105 / 0 | 30 | 205 | 205 |
| 2 | null | nein | 400 / 50 | 229 | leer | leer |
| 3 | 3 | ja | 400 / 50 | 248 | leer | leer |
| 4 | 3 | ja | 399,9 / 50 | 229 | **549,9** | leer |
| 5 | 3 | ja | 0 / 45 | 19 | 55 | 55 |

In Bild 2 ist `stale = 30` und `also = 229`. Bild 3 setzt erst
`first = true`, dann `also = 248`. Die 248 hat auf dieser Spur keinen
eigenen Abschnitt. Sie ist selbst die erste positive Nummer hinter der
zweiten Lücke. Es gab noch keine freigebende Nummer. In Bild 4 löscht
die 229 trotzdem die Sperre und die Anzeige markiert Zeile 229. Bei
X 400 setzt sie sogar `atEnd = true`. Auch eine 0 vor der 248 im neuen
Zeitabschnitt verhindert den Fehler nicht.

Kontrolle mit der 229 noch in Epoche 1 und nur einem Wechsel zur 248
in Epoche 3 ergibt anschließend bei X 399,9 keine Position. Der
zusätzliche Wechsel macht hier den Unterschied.

### Ausführbare Probe

Am Ende einer Kopie von `src/viewer/runDisplay.test.ts` ergänzen.
Der Helfer `adopt` setzt mit `?? 1` auch eine explizit fehlende Epoche
auf 1. Deshalb die Übernahme vor `nextTick` ausdrücklich korrigieren.

```ts
it("R744: keep the 229 through a second change of owner", async () => {
  for (const [a, b, noEpoch] of [
    [{}, { epoch: 3 }, true],
    [{ runBasis: rb(8) }, { runBasis: rb(9) }, false],
    [{ conn: 2 }, { conn: 2, runBasis: rb(8) }, false],
  ] as const) {
    for (const x of [399.9, 400]) {
      await freshRun(parkTrack());
      runAt(105, 0, 0, 30); await nextTick();
      expect(runCum.value).toBeCloseTo(205, 3);
      runAt(400, 0, 50, 229, a);
      if (noEpoch) {
        const env = status.value!;
        adoptions.set(env, { ...(adoptions.get(env) as object), epoch: null, qualifies: false });
      }
      await nextTick(); noClaim("first gap");
      runAt(400, 0, 50, 248, b); await nextTick(); noClaim("second gap");
      runAt(x, 0, 50, 229, b); await nextTick(); noClaim("still locked");
      runAt(0, 0, 45, 19, b); await nextTick();
      expect(runCum.value).toBeCloseTo(55, 3);
    }
  }
});
```

Am Kopf rot mit `still locked: no playhead`, Index 34. Separat alle
Ergebnisse gesammelt. Epoche, zweimalige ID-Änderung sowie Verbindung
gefolgt von ID liefern jeweils 549,9 und 550. Danach übernimmt die 19.

### Gegenänderung nur in der Versuchskopie

Den ursprünglichen Wert `stale` behalten. `also?: Set<number>` erst
anlegen, wenn eine weitere Nummer hinzukommt. Das Set lebt nur bis
zur Freigabe oder zum Zurücksetzen der Sperre.

```ts
if (lock.first) {
  lock.first = false;
  if (ml !== lock.stale) (lock.also ??= new Set<number>()).add(ml);
} else if (ml !== lock.stale && !lock.also?.has(ml)) lock = null;
```

Damit bleiben alle sechs Fälle bis zur 19 bei SUPPRESS und leerer
Position, danach 55. Die 243 Unit-Tests und alle vier Wiedergaben bleiben
grün. Eine Wiederholung von 30 oder 31 nach den Wechseln auf 31 und 32
gibt ebenfalls nicht frei. Die nächste neue 33 übernimmt bei 235.

## Q744-2 · Zusammengefasste Läufe

Mit dem echten Statuspuffer und synthetischen Empfangszeiten. Zuerst
Idle bei X 399,9, Z 50, Zeile 0, ID 6 übernehmen. Danach in demselben
Puffer vor dem nächsten Flush bei gleicher Epoche und Z 50 einspeisen.

| Abstand zum ersten Idle | Zustand | ID | X | Zeile |
|---:|---|---:|---:|---:|
| 100 ms | laufend | 7 | 399,95 | 229 |
| 400 ms | Idle | 7 | 400 | 229 |
| 700 ms | laufend | 8 | 400 | 229 |

Der Wächter meldet `armed` mit 700 ms. Der Beobachter kennt nur das erste
Idle und den letzten Lauf. Der Ortswechsel reicht für die Freigabe und
das Bild zeigt 550. Dieser Versuch belegt das Verhalten bei den genannten
Eingaben. Die Häufigkeit auf einer Maschine ist unbekannt.

Bei einem pauschalen `first: true` auch am bewachten Start bleibt das
Bild leer. Gegenprobe mit Idle auf 229 bei (0, 0, 50) und den ersten
beiden laufenden Bildern auf 19 bei Z 45 und 40. Der Kopf liefert 55
und 60. Die pauschale Variante unterdrückt beides. Diese Abwägung ist
unabhängig von MT-I201.

## Q744-3 · Erste Sicht

Zwei laufende Bilder ohne Epoche auf 30, dann mit Epoche auf 30, 31
und 32 ergeben wie in § 3 `[205, 206, null, 215, 225]`. Beginnt die
bestätigte Epoche schon auf 31, lautet die Folge für 30, 30, 31, 32
`[205, 206, null, 225]`. Die erste Sicht ohne Vorbesitzer und der
anschließende Wechsel sind getrennte Schritte.
