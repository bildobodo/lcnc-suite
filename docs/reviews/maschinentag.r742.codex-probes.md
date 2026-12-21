# R742 · Nachprüfung und Gegenproben zur Lauf-Anzeige B · 21. Dezember 2026

Untersucht wurde `88d99461..9a995c3e`. Alle eigenen Tests liefen in
temporären Auszügen. Die Mitschnitte blieben lokal. Kein eigener
Zugriff auf LAN-Sim oder Maschine.

## Stand und wiederholte Prüfungen

- `git diff --check` sauber. Der vorliegende Bericht `rg-fixb6.json`
  nennt `9a995c3e603fdc5236810116affa75597dc28916`, PASS und 22 Prüfungen.
- Vitest mit einem Worker und `--expose-gc` in `runDisplay`, `runWatcher`,
  `runStartGuard`, `trackHighlight`, `scrubTrack` und `statusStore`
  mit 198/198. Lokaler Build und Chromium unter der Projektsperre
  mit 8/8 aus `layout.spec.ts` und `sim-panel.viewer.spec.ts`
  (Filter `subroutine|park point back|start without a proven place|Codex R738`).
- Die [Proben aus R741](maschinentag.r741.codex-probes.md) mit 453
  und den sechs Wechseln wiederholt. Der ferne Fall bleibt ohne
  Zeile und ohne `offPath`. Die räumlich nahe 453 bleibt die bekannte
  Grenze. Bei noch gesperrter 229 und bei exakt 550 vor dem Wechsel
  tritt die 549,9 in keinem der sechs Fälle auf. Danach übernimmt 19.
- Alle sieben Prüfsummen aus `tools-frozen-r742b.sha256` stimmen.
  Lokale Neuauswertung mit `accjudge.v8.py` und den jeweiligen
  Treiberdateien liefert für alle sechs Dateien dieselbe Ausgabe wie
  die vorliegenden `-judge.txt`. Mit `acc-neg11.py` für a und b je
  54/54 samt Grund reproduziert, nur das temporäre Verzeichnis verlegt.

| Datei | Lauf 1 | Lauf 2 | Alter an der zweiten Kante in ms |
|---|---|---|---:|
| b742 | 1 gültig | 2 gültig | 45 |
| a742 | 3 gültig | 4 gültig | 871 |
| c742 | 5 gültig | 6 INVALID | 1689 |
| bs742 | 1 gültig | 2 INVALID | 1688 |
| A742 | zusammen CONTROL-NOT-RED | | |
| As742 | zusammen CONTROL-NOT-RED | | |

Die beiden ungültigen Paare liefern **kein** grünes Gesamtergebnis
der Gegenproben. In beiden vorliegenden Negativprotokollen stimmen
37 von 54 Einzelurteilen samt Grund. Die ungültige Kante verdeckt
spätere Fehler des zweiten Laufs. Die 1670 ms bei bs742 sind
`idle.at − idle.rx`, die 1688 ms sind `edge.at − idle.rx`.

## MT-I200 · Fehlendes Abschlussbild

Mit den Hilfen aus `runDisplay.test.ts` jeweils `freshRun(parkTrack())`,
dann drei Bilder mit je einem `nextTick()` nach jedem `runAt`.

```ts
runAt(x, 0, 50, 229);
runAt(399.9, 0, 50, 229, change);
runAt(0, 0, 45, 19, change);
```

`change` ist jeweils nur `{epoch:2}`, `{conn:2}` oder
`{runBasis:rb(8)}`. Jede der drei Varianten ergibt dieselben Werte.

| X vorher | Vorherige Position | Nach Wechsel am Kopf | Ohne Bedingung `endShown` | Danach 19 in beiden |
|---:|---:|---:|---:|---:|
| 400 | 550 | null | null | 55 |
| 399,98 | 549,98 | 549,9 | null | 55 |
| 385 | 535 | 549,9 | null | 55 |

Die Vergleichskopie ändert an der Entscheidung nur
`if (!lock && lastLine != null) lock = { stale: lastLine };`.
Alle 33 vorhandenen Fälle aus `runDisplay.test.ts` bleiben grün.
Bei identischer weiterlaufender Nummer nach der Lücke verlängert
sich die Zeit ohne Position bis zur nächsten anderen positiven Nummer.

**Zusätzliche Mutation von b742.** Nur die Übernahmen 1082, 1107,
1108, 1109, 1148 übernehmen, mit der jeweiligen Spur. Damit fehlt
das Idle. Ausschließlich bei 1107 und 1108 die alte `ml=229` statt
der aufgezeichneten 0 annehmen. Das ist ein künstlicher Wechsel von
ID 1 auf 2. Der Kopf zeigt nach 434,484 zweimal 434,758 auf 229.
Die Vergleichskopie lässt die Anzeige leer. Beide treffen anschließend
19 bei 0,06955. Im Originalmitschnitt ist 1082 das letzte laufende
Bild von Lauf 1 und zeigt 99 % auf 229 ohne `atEnd`.

## Q742-1 · Zwei verschiedene Zeitabstände mit derselben Aufzeichnung

Im echten Store jeweils zwei `handleStatusMessage` mit gleicher
sichtbarer Epoche vor einem `flushRaf()`. Bei beiden Schüben stammt
`data` im übernommenen Bild aus der zweiten Nachricht. Die angegebene
`receipt` stammt jeweils aus der ersten.

| Empfänge Idle | Empfänge laufend | Abstand laut bisherigem rx-Paar | Abstand der letzten Empfänge |
|---|---|---:|---:|
| 1000, 1500 | 1834, 1900 | 834 | 400 |
| 1000, 1500 | 1834, 2600 | 834 | 1100 |

Beide Paare tragen in der Probe `q=true` auf beiden Seiten.
Ob c742 Lauf 6 mit der neuen Regel qualifiziert hätte, ist offen.

## Q742-3 · Dieselben vier Eingaben auf A und B

Die unveränderte Datei `acc-b742-obs.json` ist bereits ein brauchbarer
Vergleich. Die folgenden Ergebnisse stammen aus der Offline-Wiedergabe
der beiden Originalmodule. Der LAN-Lauf dieser Datei war auf B.
Die beiden separaten Live-Kontrollen auf A bleiben CONTROL-NOT-RED.

| seq | Zustand | motion_line | A, Index / Zeile / runCum | B, Index / Zeile / runCum |
|---:|---|---:|---|---|
| 1106 | Idle, ID 1 | 0 | leer | leer |
| 1107 | AUTO, ID 2, noch am Parkpunkt | 0 | 970 / 229 / 434,757904 | leer |
| 1108 | weiterhin dort | 0 | 970 / 229 / 434,757904 | leer |
| 1109 | erste beobachtete Bewegung | 248 | kein Index, Wert 434,757904 bleibt | leer |

Zum Nachstellen in je einem Auszug von `2ff44538` und `9a995c3e`
als `lcnc-webui/src/viewer/contrast742.test.ts` mit Vitest starten.
`OBS` zeigt auf die lokale Datei, `BASE` ist A bzw. B. Die Probe liest
die gespeicherten Eingänge und baut die XYZ-Spur nach. Sie nimmt
drei lineare Achsen in mm, keine Drehachsen und eine gemeinsame
WCS-Basis an. Sie bewertet den Abspielkopf, keine DOM-Beschriftung.
Der Test enthält weder Programmtext noch die aufgezeichnete Spur.

```ts
import "../testGlobals";
import { expect, it, vi } from "vitest";
import { effectScope, nextTick, ref, shallowRef } from "vue";
import { readFileSync } from "node:fs";
import { buildLineIndex } from "./lineIndex";
const facts = new WeakMap();
const status = shallowRef<any>(null), viewerGcode = shallowRef<any>(null);
vi.mock("../lcncWs", () => ({
  status, viewerGcode, statusAdoptionOf: (s: object) => facts.get(s),
  viewerInit: ref({ joints: 3, joint_linear: [true,true,true],
    linear_unit: "mm", axes: ["X","Y","Z"] }),
  gcodeContent: ref(null), emitTelemetry: () => {},
}));
const rd = await import("./runDisplay");
const { runPlayhead } = await import("./runPlayhead");

it("R742 b, zweiter Start", async () => {
  const d = JSON.parse(readFileSync(process.env.OBS!, "utf8"));
  const t = d.tracks[3], n = t.count;
  const lines = Uint32Array.from(t.lines), cum = Float32Array.from(t.cum);
  viewerGcode.value = { lines_untrusted: t.lu, scrubTrack: {
    count: n, lines, cum, timeBased: t.timeBased,
    pos: Float32Array.from(t.pos), abc: new Float32Array(n * 3),
    rapid: new Uint8Array(n), brk: Uint8Array.from(t.brk),
    lineOk: t.lineOk && Uint8Array.from(t.lineOk),
    sub: t.sub && Uint8Array.from(t.sub), subNames: t.subNames,
    lineIndex: buildLineIndex(lines, cum),
  }};
  const scope = effectScope();
  scope.run(() => rd.useRunDisplay());
  const seen = [];
  for (const r of d.rows.filter((v: any) => v.seq >= 1106 && v.seq <= 1109)) {
    expect(r.ti).toBe(3);
    const s = { data: {interp_state:r.is, task_mode:r.tm, motion_line:r.ml,
      joint_pos:r.jp, tool_offset:r.tool, g5x_offset:r.g5x, g92_offset:r.g92,
      rotation_xy:r.rot}, run_basis:{run_id:r.rb.id, start_line:r.rb.sl,
      state:r.rb.st, program_id:r.rb.pid} };
    facts.set(s, {qualifies:r.ad.q, conn:r.ad.c, epoch:r.ad.e,
      receipt:r.ad.rx, adoptedAt:r.ad.at});
    status.value = s;
    await nextTick();
    const p = runPlayhead.value;
    seen.push([r.seq, p?.index ?? null, p ? p.track.lines[p.index] : null, rd.runCum.value]);
  }
  scope.stop();
  console.log(JSON.stringify(seen));
  expect(seen.map(r => r[2])).toEqual(process.env.BASE === "A"
    ? [null,229,229,null] : [null,null,null,null]);
});
```

Zusätzliche Wiedergabe der vollständigen AUTO-Abschnitte mit den
aufgezeichneten Spurwechseln. Die berechnete Abspielkopfzeile des
jeweils beobachteten Standes stimmt in allen zwölf Läufen mit den
aufgezeichneten `phLine` überein. Bei den älteren b3/b5 mit modellierten
Übernahmefakten wie in R741 trifft A vor der Bewegung sieben bzw.
sechs Mal 229, B beide Male null Mal.

## Einzelne Mutationen gegen v8

Ausgangsdatei b742, jeweils nur die genannte Änderung im zweiten
Lauf. Mit dem unveränderten Richter erhält jede Kopie PASS.

| Änderung | Was der Richter damit übersieht |
|---|---|
| `seq=1148`, nur `jp[0] += 100` | Die erste Position bleibt auf 19/21, obwohl das Segment 100 mm entfernt ist. |
| `seq=1107`, `lab="0 / 232 (99 %)"`, `fill="99%"` | Der Balken zeigt schon am Start fast das Ende. |
| `seq=1107`, `lab=null`, `fill=null` | Die erste Anzeige ist nicht belegt. |
| Nur `runs[1].run_state="unsent"` im Treiber | Der Widerspruch zum durchgehend gesendeten Auftrag bleibt unbemerkt. |
| Idle-`ml=19`, vor dem ersten Treffer alle positiven Hinweise nur auf `shown:false` | Die Freigabe der gesperrten 19 beruht ausschließlich auf Bildern, die die Anzeige nicht verarbeitet hat. |

Für die letzte Probe bleiben die Zeitstempel erhalten. Entscheidend
ist der Unterschied zwischen `rs` und `shown` im Richter. Die echten
Aufnahmen enthalten nur gezeigte Übernahmen.
