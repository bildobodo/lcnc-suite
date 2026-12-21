# R740 · Gegenproben zum Laufbeginn · 21. Dezember 2026

Geprüft wurde `53417794..769fc821` in einem temporären Auszug. Der
vorliegende Bericht `rg-fixb4.json` nennt `769fc821`, Basis `2ff44538`,
22 Prüfungen und PASS. Eigene reguläre Tests am Kopf umfassten
193 Vitest-Fälle in `runDisplay`, `runWatcher`, `runStartGuard`,
`scrubTrack`, `trackHighlight` und `ws/statusStore` sowie acht
Chromium-Fälle in `layout.spec.ts` und `sim-panel.viewer.spec.ts`.
Alle bestanden. Chromium lief unter der Projektsperre mit einem
lokalen Test-Gateway. Kein Zugriff auf LAN-Sim oder Maschine.

## MT-I198 · Kollidierende Zeilennummer während einer Lücke

In einer Kopie von `e2e/layout.spec.ts` die Funktion `openSubRun` als
`open740` verdoppeln. Nur die erste Unterprogrammzeile von 339 in 3
ändern. Die Folge ist `feed_lines: [1,2,3,340,3]`, mit unveränderten
`feed_lineok: [1,1,0,0,1]` und `feed_sub: [255,255,0,0,255]`.
Die letzte 3 ist eine echte Hauptzeile. Damit hat die Anzeige eine
Zeile, die sie fälschlich hervorheben kann. Die ursprüngliche 339
liegt außerhalb des vierzeiligen Hauptprogramms.

Mit `open740(page,context,2)` und angehaltener Automatik des Mocks drei
`status_delta` für AUTO, laufend, `motion_line: 3` senden. Jeweils
`joint_pos` und `actual_position` gleich [X,0,0], Feed-Override aktiv.
Vor jeder Ablesung auf den Feed in `.rateRow .rateValue` warten und
`settleLayout(page)` ausführen. Alle drei Posen liegen noch auf dem
Segment des Unterprogramms zwischen X = 10 und 20.

| X | Feed | Werkzeugversatz | Sim-Zeile | Aktive Hauptzeile | Programm-Tab |
|---:|---:|---|---|---|---|
| 15 | 65 % | [0,0,0] | `···` | keine | 0 / 4 (0 %) |
| 16 | 66 % | null | **L3** | **3** | **3 / 4 (75 %)** |
| 17 | 67 % | [0,0,0] | `···` | keine | 0 / 4 (0 %) |

Die zusätzliche Vitest-Probe verwendet die Hilfen aus
`src/viewer/runDisplay.test.ts`. Ihr Kriterium ist die von
`App.vue` tatsächlich ermittelte Hauptzeile.

```ts
import { mainLinesTrusted } from "./scrubTrack";

function collision740() {
  const t = lineTrack(5);
  t.lines.set([1, 2, 3, 340, 3]);
  t.lineIndex = buildLineIndex(t.lines, t.cum);
  Object.assign(t, {
    lineOk: Uint8Array.from([1, 1, 0, 0, 1]),
    sub: Uint8Array.from([255, 255, 0, 0, 255]), subNames: ["s"],
  });
  return t;
}

it("keeps the sub's raw line out through gaps before the first own move", async () => {
  const seen: (number | null)[] = [];
  const sample = async () => {
    await nextTick();
    const t = viewerGcode.value?.scrubTrack;
    seen.push(resolveCurrentLine({
      rls: runLineState.value, running: true, motionLine: 3,
      linesUntrusted: false, trustedLines: t ? mainLinesTrusted(t) : null,
    }));
  };
  await freshRun(collision740());
  await startAtEnd();
  runAt(1.5, 0, 0, 3); await sample();
  runAt(1.6, 0, 0, 3, { offset: null }); await sample();
  runAt(1.7, 0, 0, 3); await sample();
  adopt({interp_state: RUNNING, task_mode: AUTO, motion_line: 3,
         tool_offset: [0,0,0]}, {runBasis: rb(7)}); await sample();
  runAt(1.7, 0, 0, 3); await sample();
  viewerGcode.value = {scrubTrack: collision740()}; await sample();
  viewerGcode.value = null; await sample();
  runAt(1.8, 0, 0, 3); await sample();
  viewerGcode.value = {scrubTrack: collision740()}; await sample();
  runAt(1.9, 0, 0, 3); await sample();
  expect(seen).toEqual(Array(10).fill(null));
});
```

Am Kopf ergibt sich `[null,3,null,3,null,3,3,3,3,null]`. Der Wechsel
der Spur ist hier unmittelbar nach dem Vue-Update belegt. Bei einer
späteren Ablesung nach erneuter Veröffentlichung im Browser war die
Zeile bereits wieder leer.

In der Versuchskopie hing die Unterdrückung bei fehlender Spur,
fehlenden Gelenken oder fehlendem Versatz sowie im Spur-Watcher
zusätzlich an `hide?.guarded`. Damit bleiben alle zehn Werte null.
Auch die neun Browserfälle mit der neuen Prüfung waren grün. Die
mittlere Zeile der Tabelle bleibt nun bei `···`, ohne Hervorhebung,
mit 0 %. Der Produktzweig blieb unverändert.

## MT-I199 · Lebensdauer der gespeicherten Spur

Vitest mit `--pool=forks --execArgv=--expose-gc`. Eine Hilfsfunktion
erzeugt zwei `parkTrack()`, zeigt den ersten mit `freshRun`,
`startAtPark()` und `runAt(0,0,45,19)`, prüft die erfolgte Zuordnung,
geht über `idleAt()` ins Idle und setzt `viewerGcode.value = null`.
Nach jeder Änderung `await nextTick()`. Die Funktion gibt nur zwei
`WeakRef` zurück. Vor jeder Abfrage viermal einen neuen Task abwarten
und GC auslösen. Die zweite Spur ist die unbenutzte Kontrolle.

| Zeitpunkt | Alte Spur am Kopf | Kontrolle | Mit Leeren im Spur-Watcher |
|---|---|---|---|
| Vorschau entfernt | erreichbar | frei | frei |
| Andere Vorschau geladen | erreichbar | frei | frei |
| Erste eigene Projektion der anderen Spur | frei | frei | frei |

Die Gegenprobe setzt im Spur-Watcher `ownCacheTrack = null` und
`ownCache.clear()`. Das Problem betrifft eine potenziell große
Vorgängerspur. Eine stetig wachsende Zahl alter Spuren wurde nicht
beobachtet.

## Wiedergabe und Abnahme

Mit den [Annahmen aus R738](maschinentag.r738.codex-probes.md) und
dem Code aus `769fc821` gibt es vor der ersten Bewegung in allen
vier Aufzeichnungen null Endtreffer. A hat sieben in b3 und sechs
in b5. Die einzige spätere Abweichung der Bahnzeile zu A ist c5
bei Index 278. Hinweis 601 zeigt nur auf einen Bruch, der erste
Treffer auf 19 folgt bei Index 279. Die Aufzeichnungen liefern
keine echten Empfangszeiten und keine Punktmasken für diese Wiedergabe.

### MT740-01 · Treiber

Statische Prüfung in `~/claude-work/runbar`. `acc-three9.sh` ruft
für a, b und c jeweils `acc-one9.sh` auf. Dieses startet in Zeilen
15–21 jeweils einen neuen Beobachter und `acc.py`. Dort stehen in
Zeile 52 ein unbedingtes `load_file` und ab Zeile 57 ein einziger
Start mit eventueller Bestätigung. Die älteren Treiberdateien für
a5, b5 und c5 nennen entsprechend die Programm-IDs
`4ce7e8a8.6`, `4ce7e8a8.7` und `4ce7e8a8.8`.

### MT740-02 · Welcher Datensatz zur Übernahme gehört

Mit dem echten Statusspeicher und Fake-Timern, nach
`noteConnectionEdge()` und `noteVisibility(false)`, ein Idle mit
ID 6 sent empfangen und 16 ms vorrücken. Einen laufenden Status
mit ID 7 sent empfangen und die beiden Datenquellen sofort sowie
nach weiteren 16 ms lesen. Beide Status tragen die richtige Epoche
und einen Empfangszeitpunkt.

| Ablesung | `status.value.data.interp_state` | `status.value.run_basis.run_id` | `runBasis.value.runId` | Übernahme qualifiziert |
|---|---:|---:|---:|---|
| Vor dem nächsten Flush | 1 | 6 | 7 | ja |
| Danach | 2 | 7 | 7 | ja |

Die Beobachtung in c5 aus R739 benennt die im Mitschrieb gespeicherte
ID. Auch `observer8` las die separate Referenz. Das belegt allein
keine gleiche ID im tatsächlich übernommenen Idle.

### MT740-03 · Beweiskraft des Richters

Geprüft mit `observer9.cjs` (SHA-256 beginnt mit `f5f5f65f`) und
`accjudge.v6.py` (`64784dd1`). Nur den Richter offline ausgeführt.
Unveränderte Daten und passender Treiber mit `--whole` ergeben
a5 PASS, b5 FAIL, c5 PASS.

Für die Gegenproben jeweils eine eigene Kopie von a5 mit dem
Originaltreiber verwenden. Übernahmezeiten synthetisch gleich
`row.at`, Verbindung 1, Epoche 0, qualifiziert. `bar=null`,
`fill="0%"`, `rsp={cum:0}` in den ersten 43 laufenden Beobachtungen,
sonst null. Die erste laufende Zeile ist `rows[287]`.

| Änderung je Kopie | Ergebnis v6 |
|---|---|
| Erstes `rsp.cum` auf den Endwert von `tracks[1]` setzen | FAIL |
| Dasselbe, zusätzlich nur die Zeiten in `tracks[-1].cum` verdoppeln | PASS |
| Alle `ad=null`, `rsp="n/a"`, `runCum` entfernen | PASS |
| Erste Kante unqualifiziert, andere Verbindung und Epoche, `rsp=null` | PASS |
| Erstes `rsp.cum=300` trotz belegtem Start ab 0 | PASS |
| Bei Index 294 `ml=3`, `rls=null`, Anzeige `3 / 232 (1 %)` | PASS |

In a5 wurde die letzte Spur erst **409 ms nach der letzten laufenden
Beobachtung** protokolliert. Die verdoppelte Zeit ist eine künstliche
Negativkontrolle. Sie zeigt, dass eine spätere Spur die Bewertung eines
bereits abgeschlossenen Laufs ändern kann.
