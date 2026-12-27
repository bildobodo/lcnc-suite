# R831 · Surface Map · Gegenproben am 27. Dezember 2026

Geprüft im Archiv von `643d02a872bb63485854db6d62e93c3130783ced` auf `6025623f`. Die Gegenproben betreffen den Nachtrag seit `9c0d25f6`. Lokale Projektabhängigkeiten, Fake-Bindung, temporäre Scandateien und Vue unter Node. Kein Zugriff auf Maschine oder VM, kein Browserlauf. `git diff --check 6025623f 643d02a8` war sauber.

## R830 nachgeprüft

In `lcnc-gateway` mit der Projektumgebung und der unveränderten Datei `test_r830.py` aus [R830](maschinentag.r830.codex-probes.md) ausgeführt.

```sh
python3 -m pytest -q -o addopts= test_scan_run.py test_surface_map.py test_surface_gateway.py
python3 -m pytest -q -o addopts= -s test_r830.py -k test_830
```

95 Bestandstests und alle sechs eigenen Fälle bestanden. Sowohl die direkte Lesung als auch `SideRead.ask` ergaben am Ende sechs Treffer oder fünf Treffer und den Fehlpunkt `[[0, 1]]`. Die Nachlese endete jeweils mit `gone=False, open=False`. Beide ORDER-Fälle ergaben bei einer Kartenübernahme `stopped` mit `WHOSE`.

In `lcnc-webui` bestanden 255 Tests aus 13 Dateien.

```sh
node_modules/.bin/vitest run src/{compAsk,surface*,scanRun,confirmedCallers,holdGuard,permissions,probeJob,fieldState,confirmedSaves}.test.ts --maxWorkers=1
```

Die zwei zusätzlichen Rasterproben unten nehmen wie die Führung jetzt `missedPlaces` vor `GridPicture`. Bei 45 × 45 und 400 × 400 Fehlstellen blieb der letzte Punkt enthalten und es entstanden jeweils 2000 Kreuze. Die Prüfungen für fehlende, abgelehnte und abgebrochene Vorschauen aus R830 sind jetzt im Bestand enthalten.

## MT-I334 · Die Vorschau wechselt innerhalb einer Ladung

`gateway.py:3066–3077,3114–3118` behandelt eine Dateiänderung innerhalb derselben Programmkennung. `bulk_pipeline.py:1815–1822` führt die Kennung mit der neuen Version fort. Die Probe benutzt `handleViewerGcodeReady`, dessen echte Antwortverarbeitung sowie die reaktiven Werte für Dialog und Meldung. Der Worker und der Abruf des Programmtexts sind Testdoubles. Die Fit-Spalte prüft, ob `programCuts` bei sauberem G92 verwertbare Schnitte ohne `part` liefert, wie in `SurfaceGuide.vue:99–100,306`. Es wurde kein Knopf betätigt.

Karte bis X 20, Kompensation an, Interpreter in Ruhe. Die erste Vorschau reicht bis X 10. Nach einer Änderung derselben Datei reicht die zweite bis X 40. Während `previewRefresh.reason === "file"` gilt erwartungsgemäß `waits`. Danach meldet das Gateway die fertige Version 2, die Seite hält bis zum erfolgreichen Einlesen noch Version 1. Der erste Einleseversuch scheitert absichtlich.

| Zeitpunkt | Angekündigt / auf der Seite | Deckung am Kopf | Fit möglich | Dialoghinweis | Neue Meldung |
| --- | --- | --- | --- | --- | --- |
| A.7, erste Vorschau | 1 / 1 | within | ja | keiner | keine |
| A.7, Nachfolger unterwegs | 2 / 1 | within | ja | keiner | keine |
| A.7, Nachfolger fehlgeschlagen | 2 / 1 | within | ja | keiner | keine |
| A.7, Wiederholung erfolgreich | 2 / 2 | beside | ja | Überschreitung | Überschreitung |
| A.8, neuer Ladevorgang desselben Pfads | – / – | unknown | nein | unbekannt | unbekannt |
| A.8, erste eigene Vorschau bis X 10 | 3 / 3 | within | ja | keiner | vorherige Meldung bleibt |

Der alte Fehler steht auch nach erfolgreicher Wiederholung noch in `previewDecodeFailure`. Die Zuordnung über den Dateinamen wirkt auf A.8 weiter. Die beiden Schritte mit 2 / 1 müssen für den Fit gesperrt bleiben. Beim Einlesen gilt `waits`, beim Fehler `unknown` mit Meldung. A.8 beginnt mit `waits` ohne Fehlermeldung.

### Wiederholung

Den Block als `lcnc-webui/src/r831.test.ts` ablegen. Der erste Fall schlägt am Kopf fehl. Die beiden Bildproben bestehen.

```sh
node_modules/.bin/vitest run --config vite.config.ts src/r831.test.ts --reporter=verbose --silent=false
```

```ts
import "./testGlobals";
import {it, expect, vi} from "vitest";
import {effectScope, nextTick, h} from "vue";
import {renderToString} from "vue/server-renderer";
import {handleViewerGcodeReady, gcodeRevision, previewDecodeFailure} from "./ws/bulkData";
import {messages,status,surfaceMap,viewerGcode,previewOrigin,previewRefresh,previewDecoding} from "./lcncWs";
import {useCoverage,useCoverageNotice,programState,NOTICE} from "./surfaceCoverage";
import {liveZero,programCuts} from "./surfaceProgram";
import {mapNotes} from "./surfaceMapView";
import {missedPlaces,DRAWN} from "./surfaceGrid";
import Picture from "./GridPicture.vue";

it("same load, a later publication",async()=>{
  const file="/nc/a.ngc";
  let programId="A.7";
  let worker:any;
  vi.stubGlobal("Worker", class {
    constructor(){worker=this}
    postMessage(m:any){worker.q=m}
  });
  vi.stubGlobal("fetch",async(url:string)=>{
    const v=new URL(url,"http://test").searchParams.get("v");
    return new Response(v==="2"?"G1 X40":"G1 X10",{headers:{"X-Program-Source":"s"+v}});
  });
  const d={program_id:programId,active_file:file,interp_state:1,eoffset_enabled:true,
    g5x_index:1,g5x_offset:[0,0,0],g92_offset:[0,0,0],rotation_xy:0};
  status.value={data:d} as any;
  const map={id:77,fixture:1,zeroZ:0,earlier:false,corners:[[0,0],[20,0],[20,10],[0,10]]} as any;
  surfaceMap.value=map;
  messages.value=[];
  await nextTick();
  const c=useCoverage(()=>surfaceMap.value);
  const scope=effectScope();
  scope.run(useCoverageNotice);
  function ready(version:number){
    const origin={file,programId,version,source:"s"+version,reason:"file",pinned:false,table:null,forRun:null,toolBasisRev:0,toolBasisRevNow:0};
    previewOrigin.value=origin;
    handleViewerGcodeReady({version,program_id:programId,file,origin});
  }
  const receive=(x:number)=>worker.onmessage({data:{...worker.q,gcode:{file,feedPos:new Float32Array([1,1,0,x,5,0])}}});
  function report(phase:string){
    const a=programCuts(viewerGcode.value,liveZero(d),undefined,map.corners,programState.value);
    const notes=mapNotes(map,{fixture:1,zeroZ:0,cover:c.value},"mm");
    console.log(phase,gcodeRevision.value,viewerGcode.value?.publishedVersion,previewDecoding.value,c.value,
      "fit", "cuts" in a && !a.part, "notes",notes,"messages",messages.value.map(m=>m.text));
    if(["pending","failed","reload pending"].includes(phase)){
      expect.soft("cuts" in a && !a.part).toBe(false);
      expect.soft(notes).toEqual([expect.stringContaining("Not known")]);
    }
  }
  ready(1);
  receive(10);
  await nextTick();
  report("old");
  expect(c.value).toBe("within");
  previewRefresh.value={reason:"file",first:false,programId} as any;
  await nextTick();
  expect(c.value).toBe("waits");
  previewRefresh.value=null;
  ready(2);
  await nextTick();
  report("pending");
  expect.soft(c.value).toBe("waits");
  worker.onmessage({data:{...worker.q,error:"test decode failed"}});
  await nextTick();
  expect(previewDecodeFailure.value?.version).toBe(2);
  report("failed");
  expect.soft(c.value).toBe("unknown");
  expect.soft(messages.value.map(m=>m.text)).toContain(NOTICE.unknown);
  ready(2);
  receive(40);
  await nextTick();
  report("recovered");
  expect(previewDecodeFailure.value?.version).toBe(2);
  expect(c.value).toBe("beside");
  expect(messages.value.map(m=>m.text)).toContain(NOTICE.beside);
  messages.value=[];
  programId="A.8";
  status.value={data:{...d,program_id:programId}} as any;
  previewOrigin.value=null;
  previewRefresh.value={reason:"file",first:true,programId} as any;
  await nextTick();
  report("reload pending");
  expect.soft(c.value).toBe("waits");
  expect.soft(messages.value).toHaveLength(0);
  previewRefresh.value=null;
  ready(3);
  receive(10);
  await nextTick();
  report("reload done");
  expect(c.value).toBe("within");
  scope.stop();
  vi.unstubAllGlobals();
});
it.each([45,400])("missed %i",async n=>{
  const grid = {x0:0,x1:n-1,y0:0,y1:n-1,nx:n,ny:n};
  const missedAt = missedPlaces(grid,Array.from({length:n*n},(_,i)=>[i%n,Math.floor(i/n)]));
  expect(missedAt.at(-1)).toEqual([n-1,n-1]);
  const html=await renderToString(h(Picture,{grid,cuts:null,inch:false,zero:"G54",editable:true,missedAt}));
  expect(html.split('class="missedPoint"').length-1).toBe(DRAWN);
});
```

### Kontrolle im zweiten Archiv

Nur zur Ursachenprüfung habe ich in einer Kopie den angezeigten Stand mit der aktiven Veröffentlichung verglichen und den Einlesefehler auf den noch fehlenden Stand eingeschränkt. Damit ergaben die betreffenden Schritte `waits`, `unknown`, `beside`, für A.8 dann `waits`, `within`. Die Rasterproben und fünf benachbarte Testdateien eingeschlossen bestanden alle 114 Fälle. Für die endgültige Lösung sollte die Worker-Antwort selbst ihre Programmkennung behalten, damit auch ein Versionsneustart eindeutig bleibt. Der folgende lokale Versuch deckt die gezeigte Folge mit steigenden Versionsnummern ab.

```python
from pathlib import Path
p=Path("src/surfaceCoverage.ts")
s=p.read_text().replace("activeProgramId, previewDecodeFailure,", "activeProgramId, previewOrigin, previewDecodeFailure, previewDecoding, gcodeRevision,")
i=s.index("  const now = {")
s=s[:i]+"""  const o = previewOrigin.value, g = viewerGcode.value, f = previewDecodeFailure.value;
  const published = id && o?.programId === id ? o : null;
  const rev = gcodeRevision.value;
  const older = !!g && ((!!published && (g.publishedVersion ?? -1) < published.version) ||
    (!!rev && rev !== g.file + "#" + g.publishedVersion));
  const broken = !!(id && f && !previewDecoding.value && (!g || older) &&
    (rev ? rev === f.file + "#" + f.version : published &&
       published.file === f.file && published.version === f.version));
  const now = {
    loaded: !!(id || file),
    failed: shownPreviewInvalid.value || broken,
    changed: older || (r?.reason === "file" && !r.first && r.programId === id),
  };
"""+s[s.index("  return before"):]
p.write_text(s)
```

```sh
node_modules/.bin/vitest run --config vite.config.ts src/{r831,surfaceCoverage,surfaceProgram,surfaceMap,surfaceGrid,surfaceGuide}.test.ts --maxWorkers=1 --reporter=verbose --silent=false
```
