# R832 · Surface Map · Versionswechsel und verspätete Antworten · 27. Dezember 2026

Geprüft im Archiv von `343aec5e9cea324ccd5c0224efb6a092a5c9e67c`. Der Nachtrag auf `643d02a8` ist ein Commit. Beide Stände haben für `lcnc-gateway` denselben Git-Baum `8184fb87e109c1bedb62338c571e68a2e87e41f9`. Die Ergebnisse der [Gateway-Gegenproben aus R831](maschinentag.r831.codex-probes.md) gelten damit weiter. `git diff --check 6025623f 343aec5e` war sauber.

## Bestand und Wiederholung

Aus `lcnc-webui` mit den Projektabhängigkeiten, Bash und dem Gateway-Verzeichnis desselben Archivs ausgeführt. Für die zweite Zeile die unveränderte `src/r831.test.ts` aus [R831](maschinentag.r831.codex-probes.md) verwenden.

```sh
node_modules/.bin/vitest run src/{compAsk,surface*,scanRun,confirmedCallers,holdGuard,permissions,probeJob,fieldState,confirmedSaves,lcncWs.exports,ws/bulkData,ws/statusStore,previewValidity,previewWait,previewDecode,runBasis}.test.ts --maxWorkers=1
node_modules/.bin/vitest run --config vite.config.ts src/r831.test.ts --reporter=verbose --silent=false
```

401 Tests in 19 Dateien bestanden. In einem ersten, auf die Seite beschränkten Archiv fehlte `lcnc-gateway/command_policy.py` für den Wortlautvergleich in `fieldState.test.ts`. Mit dem Gateway aus demselben Commit bestand auch dieser Test. Alle drei zusätzlichen R831-Fälle bestanden, einschließlich beider Rasterbilder mit 2000 Kreuzen. Die Versionsprobe ergab die folgende Folge.

| Lage bei einer Karte bis X 20 | Deckung | Fit aus dem Weg möglich | Neue Meldung |
| --- | --- | --- | --- |
| A.7, Version 1 bis X 10 | within | ja | keine |
| A.7, Version 2 angekündigt, 1 angezeigt | waits | nein | keine |
| A.7, Dekodierung von 2 gescheitert | unknown | nein | unbekannt |
| A.7, Version 2 bis X 40 übernommen | beside | ja | Überschreitung |
| A.8, neuer Ladevorgang desselben Pfads | waits | nein | keine |
| A.8, eigene Vorschau bis X 10 | within | ja | keine |

Bei `waits` und `unknown` enthält der Dialog den Hinweis zur unbekannten Deckung. Fit ist wie in R831 aus der Antwort für die Führung geprüft.

## Zusätzliche Gegenprobe

Die Probe führt die Statusnachrichten durch `handleStatusMessage` und dessen Bildpuffer, die Ankündigungen und Antworten durch `handleViewerGcodeReady` und den eingerichteten Nachrichtenhandler. Worker, Textabruf und Zeit sind simuliert. Version 5 kommt vor dem zugehörigen Status. Version 6 antwortet nach der Ankündigung von 7. Auf einen Lesefehler folgen Wiederholung und Erfolg, auf die überholte 8 die Ankündigung von 9. Nach Verbindungswechsel und Versionsneustart auf B/1 kommen verspätete Antworten von A/1 und A/9. Es blieben genau die beiden berechtigten Meldungen erhalten. B/1 ergab `within`. Die Ausgabe `preview load failed intentional` stammt aus dem absichtlich ausgelösten Fehler für A/7.

Als `lcnc-webui/src/r832.test.ts` ablegen und aus `lcnc-webui` ausführen. Der Fall bestand.

```sh
node_modules/.bin/vitest run src/r832.test.ts --reporter=verbose --silent=false
```

```ts
import "./testGlobals";
import {it, expect, vi} from "vitest";
import {effectScope,nextTick} from "vue";
import {handleViewerGcodeReady,previewJob,resetBulkVersionsOnClose,viewerGcode} from "./ws/bulkData";
import {handleStatusMessage,messages,surfaceMap,resetOnClose} from "./ws/statusStore";
import {useCoverage,useCoverageNotice,NOTICE} from "./surfaceCoverage";

it("two publication signals, delayed replies, retry and a new load",async()=>{
  vi.useFakeTimers();
  let w:any;
  vi.stubGlobal("Worker",class {
    constructor(){w=this}
    postMessage(m:any){w.q=m}
  });
  vi.stubGlobal("fetch",async()=>new Response("G1",{headers:{"X-Program-Source":"s"}}));
  const file="/nc/a.ngc";
  const scope=effectScope();
  const cover=scope.run(()=>useCoverage(()=>surfaceMap.value))!;
  scope.run(useCoverageNotice);
  const check=async(want:string)=>{
    await nextTick();
    expect(cover.value).toBe(want);
  };
  const status=async(program_id:string,version:number)=>{
    handleStatusMessage({type:"status",
      data:{program_id,active_file:file,interp_state:1,eoffset_enabled:true,
        g5x_index:1,g5x_offset:[0,0,0],g92_offset:[0,0,0],rotation_xy:0},
      surface_map:{id:77,fixture:1,zero_z:0,earlier:false,points:4,z:[0,1],at:1,
        corners:[[0,0],[20,0],[20,10],[0,10]]},
      preview_origin:{file,program_id,version,source:"s",reason:"file",tool_basis_rev:1,tool_basis_rev_now:1}});
    await vi.advanceTimersByTimeAsync(17);
    await nextTick();
  };
  const announce=(program_id:string,version:number)=>{
    handleViewerGcodeReady({file,program_id,version,origin:{source:"s"}});
    return w.q;
  };
  const ok=(q:any,x:number)=>w.onmessage({data:{...q,gcode:{file,feedPos:new Float32Array([0,0,0,x,5,0])}}});
  const fail=(q:any)=>w.onmessage({data:{...q,error:"intentional"}});
  await status("A",1);
  const first=announce("A",1);
  await status("A",4);
  ok(announce("A",4),10);
  await check("within");
  ok(announce("A",5),40);
  await check("waits");
  expect(messages.value).toHaveLength(0);
  await status("A",5);
  await check("beside");
  expect(messages.value.map(m=>m.text)).toEqual([NOTICE.beside]);
  await status("A",6);
  await check("waits");
  const late=announce("A",6);
  await status("A",7);
  const seven=announce("A",7);
  fail(late);
  ok(late,1);
  await check("waits");
  expect(previewJob.value).toEqual({programId:"A",version:7,failed:false});
  fail(seven);
  await check("unknown");
  expect(messages.value.map(m=>m.text)).toEqual([NOTICE.beside,NOTICE.unknown]);
  ok(announce("A",7),10);
  await check("within");
  const lost=announce("A",8);
  w.onmessage({data:{...lost,superseded:true}});
  await check("waits");
  const old=announce("A",9);
  await status("A",9);
  await check("waits");
  resetOnClose();
  resetBulkVersionsOnClose();
  await status("B",1);
  await check("waits");
  const one=announce("B",1);
  fail(first);
  ok(first,40);
  fail(old);
  ok(old,40);
  await check("waits");
  ok(one,10);
  await check("within");
  expect(viewerGcode.value).toMatchObject({programId:"B",publishedVersion:1});
  expect(messages.value).toHaveLength(2);
  scope.stop();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});
```
