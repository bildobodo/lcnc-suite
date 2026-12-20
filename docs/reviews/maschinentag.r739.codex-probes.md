# R739 · Gegenproben zum Startschutz B · 20. Dezember 2026

Geprüft wurde `42db60ed..53417794`. Die Änderungen der Regeln 7 und 8
standen zur Diskussion. Die Versuche dazu betreffen den vorgeschlagenen
Ablauf und die bereits vorhandenen Funktionen. Sie sind kein Test einer
fertigen Umsetzung dieser Regeln.

## MT-I195 bis MT-I197

- Vitest am Kopf, 97/97 in `runDisplay`, `runStartGuard`, `runWatcher`,
  `lcncWs.exports` und `ws/statusStore`.
- Pytest mit Fake-Bindung, 71/71 in `test_run_start_wire.py`,
  `test_ws_lifecycle.py` und `test_quiet_send.py`. Der erste Versuch
  endete nach meiner Zeitgrenze von 60 s. Der vollständige Lauf dauerte
  rund 113 s. Aus `joint_linear_of`, `joint_count_of` und
  `viewer_init_joints` kommen für (Anzahl, Typenlänge) (4,3), (0,3)
  und (None,3) jeweils zwei Nullfelder, für (4,4) vier und für (3,4)
  drei lineare Gelenke.
- Chromium und lokaler Test-Gateway unter der Projektsperre. Der erste
  Browserlauf erfasste im Feature-Worktree die drei vorhandenen Fälle.
  Danach im temporären Auszug mit den [fünf Zusätzen aus R738](maschinentag.r738.codex-probes.md)
  alle acht zusammen grün. Gleicher Aufruf wie dort. Nach dem erneuten
  Aufbau bleibt der Start ab Zeile 10 bei 24 Minuten. Bei anderer ID
  ohne Idle sowie beim Einstieg nach Trennung stehen vier Minuten und L4.
- Zusätzliche Kontrolle für die Verbindung allein. Im R738-Fall
  `different run behind a reconnect` in beiden laufenden Meldungen nach
  der Trennung `frame738(page,2,4,8,0,pos)` durch
  `frame738(page,2,4,7,10,pos)` ersetzen. Der Feed von 65 % belegt
  die Übernahme. Am Kopf erscheinen vier Minuten und L4. Ersetzt man
  in einer Kopie ausschließlich
  `now.conn !== runOwner.conn || now.epoch !== runOwner.epoch` durch
  `false` und baut neu, bleibt die bisherige Probe mit ID-Wechsel grün,
  die mit gleicher ID wird rot. Sie erhält `~0:24:00/1:56:00`.
  Der getrennte Vitest für die gleiche Nummer ist im Paket vorhanden.

## MT739-01 · Zweites bewegtes Bild

Die folgende isolierte Vitest-Probe benutzt den echten Beobachter und
Projektor. Der injizierte Projektor ersetzt allein beim ersten Aufruf
den Suchbereich durch den Vorschlag 8b. Nach dem ersten Treffer gilt
wie vorgeschlagen A. Die erste Markierung `probed` des Beobachters
beschreibt in diesem Versuch dessen ursprünglichen Aufruf. Maßgeblich
sind die tatsächlich übergebenen Fenster. Alle Achsen außer X und Y
stehen auf null. Die Maschine kommt vom Parkpunkt (120,8).

```ts
import { expect, it } from "vitest";
import { buildLineIndex } from "./lineIndex";
import { projectOntoTrack, type ScrubTrack } from "./scrubTrack";
import { createRunWatcher } from "./runWatcher";

it("Parkanfahrt ohne Zeile", () => {
  const xy = [[0,0],[50,0],[100,0],[150,0],[200,0],[250,0],
              [250,50],[200,50],[150,50],[120,50],[120,8]];
  const cum = Float32Array.from([0,50,100,150,200,250,300,350,400,430,472]);
  const lines = Uint32Array.from(xy.map((_, i) => i+1));
  const count = xy.length;
  const track = {
    count, cum, lines, timeBased: false, lineIndex: buildLineIndex(lines,cum),
    pos: Float32Array.from(xy.flatMap(([x,y]) => [x,y,0])),
    abc: new Float32Array(count*3), rapid: new Uint8Array(count),
  } as unknown as ScrubTrack;
  const wcs = {g5x: [], g92: [], rotationDeg: 0, tool: [0,0,0]};
  let first = true;
  const w = createRunWatcher((t,m,b,e,win,stride) => {
    const actual = first ? {lo:-50,hi:150} : win;
    first = false;
    return projectOntoTrack(t,m,b,e,actual,stride);
  });
  const a = [8.02,10.5].map((y,i) =>
    w.update({track, machine:[120,y,0,0,0,0], wcs, nowMs:i*33}));
  expect(a.map(x => x.cum)).toEqual([120,469.5]);
  expect(a[1]!.probed).toBe("full");
});
```

| Bild | Fenster | Ergebnis | Abstand² |
|---|---|---:|---:|
| Y = 8,02 | −50 bis 150 | 120 | 64,3204 |
| Y = 10,5 | 70 bis 270 | 120 | 110,25 |
| dasselbe Bild, volle Suche | ganze Spur | 469,5 | 0 |

Der erste Treffer liegt mitten im erlaubten Bereich. Selbst ein striktes
Beschneiden dieses Bereichs beseitigt den Sprung auf 99,47 % im zweiten
Bild nicht.

## MT739-02 · Welche Segmente der Projektor benutzt

Gerade in X mit `cum = X = [0,50,100,150,200]`, Zeilen 1 bis 5,
übrige Achsen und Versätze null. Die Segmentnummer ist der obere
Punktindex. Alle Ergebnisse stammen aus den Funktionen an `53417794`.

| Eingabe | Ergebnis |
|---|---|
| `projectOntoTrack`, X = 199,98, Fenster [−50,150] | 199,98 auf Index 4 |
| `createRunWatcher().update`, X = 199,98, `hintSpan = lineRange(...,4)` = Index 3 bis 3 | `window`, 199,98 auf Index 4, Zeile 5 |
| Gleiche Gerade mit Zeilen [1,4,5,4,9], Hinweis 4 und X = 80 | `window`, 80 auf Index 2, Zeile 5. `startCumOf(t,4,false)` verwirft die mehrdeutige Spanne. |
| Start ab Zeile 5 bei S = 150, X = 110, Fenster [100,300] | 110 vor dem Start |
| Gerade verkürzt auf [0,50,100], X = 99,98, Fenster [−50,150] | 99,98 |

Bei der ersten Geraden ist w = 200. Das letzte Segment berührt die
obere Grenze 150 und geht mit seiner ganzen Länge in die Minimierung
ein. Die Hinweise mit Ergebnis `window` kamen ohne volle Nachsuche aus.

## Vergleich mit den Aufzeichnungen

Wiedergabe wie in R738. Empfang und Übernahme gleich `row.at`, eine
sichtbare Epoche, Verbindung 1, Idle-Zeile 229, XYZ linear in mm.
`lu` ist in den vier Läufen durchgehend falsch. Die Spurrekonstruktion
setzt `lineOk` auf 1. Eigene Vertrauenswerte pro Punkt und
Unterprogramm-Markierungen fehlen in den alten Aufzeichnungen.

In einer zweiten Versuchskopie darf der erste Treffer nach dem Schutz
nur von der entsperrten, durch `startCumOf` auf Eindeutigkeit geprüften
Hinweiszeile kommen. Dazu wurden außerhalb der Indexspanne alle Segmente
über `brk` ausgeschlossen, die vorhandenen Unterbrechungen innerhalb
beibehalten und nur ein Treffer mit Abstand² ≤ 100 dem Beobachter zur
ersten Übernahme gegeben. Dieses Maskieren ist eine Referenzrechnung
für die Probe. Für den Bau direkt über die erlaubten Indizes gehen.

| Lauf | Endtreffer vor Bewegung A → Kopf | Spätere Abweichungen Kopf zu A | Erste eigene Bahnzeile nach Bewegung, Beobachtungsindex Kopf → Versuch |
|---|---:|---:|---|
| a5 | 0 → 0 | 0 | 19, 330 → 330 |
| b3 | 7 → 0 | 0 | 19, 278 → 278 |
| b5 | 6 → 0 | 0 | 19, 238 → 238 |
| c5 | 0 → 0 | 0 | 19, 278 → 279 |

Die einzige spätere Abweichung der Versuchskopie liegt bei c5,
`rows[278]`. Der Hinweis 601 hat nur Punkt 18 mit `brk=1`. A ordnet
bereits Zeile 19 zu. Die strenge Rechnung wartet auf `rows[279]`
mit Hinweis 19. Die beiden Beobachtungen liegen 516 ms auseinander.
Daraus folgt keine Anzahl dazwischen gerenderter Bilder. Die bisherige
Forderung nach Gleichheit jeder späteren Zuordnung würde diese
beabsichtigte Lücke als Fehler zählen.

## MT739-03 · Zwei Starts mit identischem sichtbarem Verlauf

Vitest mit dem echten `ws/statusStore`, `testGlobals` und Fake-Timern.
`noteConnectionEdge()`, dann `e = noteVisibility(false)`.
Mit `handleStatusMessage` jeweils `type: "status"`, `vis_epoch: e`,
AUTO, unveränderte XYZ-Pose null und `start_line: 10` einlesen.
Die Zeiten sind Abstände des mitgegebenen Empfangszeitpunkts zum
jeweiligen Aufruf. Der letzte Block simuliert gepufferte Zustellungen.

| Eingaben vor einem Flush | Übernahme durch `onStatusAdopted` |
|---|---|
| Idle 6 sent, vor 4 ms | Idle 6 sent |
| Idle 7 sending, vor 4 ms | Idle 7 sending |
| Lauf 7 sent vor 300 ms, Idle 7 sent vor 160 ms, extern gestarteter Lauf mit unverändertem 7 sent vor 3 ms | Lauf mit 7 sent |

Nach jedem Block 16 ms vorrücken, vor dem letzten zusätzlich 350 ms.
Alle drei Übernahmen qualifizieren sich. `guardArms` ergibt bei
372 ms Alter wahr. `parseRunBasis` liefert am letzten Bild 7 und
Zeile 10. Der externe Start ist die angenommene Herkunft der letzten
Meldung im Gegenbeispiel. Auf dem Draht gibt es dafür kein eigenes
Merkmal. Dieselben Übernahmen entstehen auch dann, wenn ausschließlich
der angeforderte Lauf 7 beginnt. Keine dieser Folgen wurde als echter
Maschinenablauf ausgegeben.

Bei `acc-c5-obs.json` steht in `rows[239]` ID 7 sent, in `rows[240]`
ID 8 **sent**, in `rows[241]` ebenfalls ID 8 sent. Das letzte Idle
liegt 20 ms vor der Kante.
