# R905 · Koordinatorausfall bei offener Veröffentlichung · 30. Dezember 2026

Geprüft an `c5119392108c41f0ffe1faa09e2d5cd1b58f04de`. MT-I430 betrifft die Seite nach einem Fehler des Koordinators. Die Wiederholung nach Ausfall eines einzelnen Helfers ist ein anderer Pfad.

## MT-I430

Die Probe nutzt `viewerFns` aus `checkWiring.test.ts`, die Funktionen der Sitzung einschließlich `_colFail`, den echten `ContactPublisher` und einen Vue-Watcher. Den Worker, die Zeit und die Zustellung der Folgeschritte gibt die Probe vor. Es gibt keine Geometrie zu zeichnen. Die Seite hat die betreffende Nachricht **vor** dem Fehler angenommen. Nach dem Fehler kommt keine weitere Nachricht von außen.

- **Zwischenstand.** Die letzte Veröffentlichung dauerte im Modell 30 ms. Damit wartet der nächste Fortschritt gemäß `_colKick(false)` bis zu 300 ms. Der Fehler tritt in dieser Wartezeit ein.
- **Parken.** Die erste Veröffentlichung ist noch in Arbeit. Die Parkantwort wird bereits angenommen, der Fehler tritt vor ihrer Verarbeitung ein. Das Ende der nächsten Veröffentlichung und ein Aufruf von `continueCollisionCheck` werden abgewartet. Ohne Worker kehrt die Funktion sofort zurück.

| Ablauf nach dem Fehler | Worker | Busy | Fortschritt | Zwischenstand | Ergebnis | Fortsetzbar |
| --- | --- | --- | ---: | --- | --- | --- |
| Fortschritt in Warteschlange | weg | nein | 25 % | ja | nein | nein |
| Parkantwort in Warteschlange | weg | nein | 0 % | nein | ja | ja |
| Beide mit verworfener Anfrage | weg | nein | 0 % | nein | nein | nein |

Ohne Ausfall bleiben beide positiven Kontrollen grün. Am Kopf sind beide Ausfallfälle rot. Mit `R905_FIX=yes` wird nur im eingelesenen Text der Fehlerbehandlung die Anfrage vor dem Zurücksetzen entwertet und danach `_colReleaseContacts()` aufgerufen. Damit bestehen alle vier Fälle. Die neue Anfrage muss eine eigene Nummer bekommen. Das Verwerfen gehört zum Abbruch des Koordinators, damit der Ausfall eines einzelnen Helfers weiterhin die schon übernommenen Kontakte seiner Generation übertragen kann.

Auch beim Vergleich mit `4d936475` erschienen die beiden alten Zustände wieder. Dort blieb zusätzlich die Worker-Referenz stehen. Der Vergleich verwendete den damaligen Konstruktor als Attrappe und las die Veröffentlichung direkt nach dem Fehler.

### Nachstellen

Im temporären Auszug des Kopfes unter `lcnc-webui/src/viewer` beginnen. Die erste Ausführung soll zwei rote Fälle liefern. Der zweite Aufruf prüft die Gegenprobe. Die Produktdateien bleiben unverändert.

```bash
sed '/^function owner()/,$d' checkWiring.test.ts > r905Probe.test.ts
cat >>r905Probe.test.ts <<'EOF'
import { shallowRef, nextTick, watch } from "vue"
function probe() {
  return viewerFns(["_colProgress","_colClkTimer","_colClkExchange","_colProgressEnd",
    "_colGetWorker","_colOnMessage","_colKick","_intervalRows","_colFail","_colOnStageChange",
    "_colStage","_colContactOwners","_colReleaseContacts","_colDropEntry","_colCancelSide",
    "continueCollisionCheck"], `
    const setInterval=()=>0, clearInterval=()=>{}, emitTelemetry=()=>{}, emit=()=>{}
    let _colWorker=null, _colModelSent=null, _colSide=null, _colReqId=12, _colKeepShown=false, _colJob=1
    let _colPartialReq=null, _colResultReq=null, _colPendingCtx=null, _colPendingTrack={}, _colStopPending=false
    const collisionBusy=ref(true), collisionProgress=ref(0), collisionResult=ref(null), collisionTrack=ref(null),
      collisionPartial=ref(null), collisionPartialTrack=ref(null), collisionStopped=ref(null), collisionResumable=ref(false),
      collisionContext=ref(null), collisionEntry=ref(null), collisionSideFirst=ref(null), collisionRun=ref(null),
      collisionRunSide=ref(null), collisionResultShown=collisionResult, collisionPartialShown=collisionPartial,
      collisionPartialTrackShown=collisionPartialTrack, collisionEntryResult=ref(null), collisionPrevious=ref(null),
      collisionContextStale=ref(false), collisionRunCheckView=ref(null), simulationOn=ref(true)
    const _colNotChecked=()=>false, _colStartedAt=0, _colReqRunGen=null, _colWitnessReqs=new Map()
    const CONTACTS_VIEW_MS=500, _contactsLog={messages:0,acks:0,maxDeltaRows:0}
    const tasks=[], timers=new Map(), setTimeout=f=>{timers.set(f,f);return f}, clearTimeout=f=>timers.delete(f)
    let _contactsTimer, clock=0, last
    const _contacts=new ContactPublisher({
      tracks:()=>[], specOf:()=>null, *build(){return null}, effect:m=>_colOnMessage(m),
      stage:()=>_colStage(), publish:s=>{last=s}, ack:()=>{}, owners:()=>_colContactOwners(),
      now:()=>clock++, schedule:f=>tasks.push(f)
    })
    const createOwnedCollisionWorker=()=>({ended:false,terminate(){this.ended=true},postMessage(){}})
    const worker=()=>_colGetWorker()
    const post=data=>worker().onmessage({data:{id:12,...data}})
    const state=()=>({worker:!!_colWorker,busy:last?.busy,progress:last?.progress,partial:!!last?.partial,
      result:!!last?.result,resumable:last?.resumable})
    const flush=async()=>{await nextTick();for(let i=0;i<100&&(tasks.length||timers.size);i++){
      const f=tasks.shift()??timers.keys().next().value;timers.delete(f);f();await nextTick()
    }}
    const start=()=>watch(()=>_colStage(),_colOnStageChange)
    const slow=()=>{_contacts.lastPassMs=30}
    const running=()=>_contacts.running
    `, {ContactPublisher, CollisionProgressTelemetry, CLK_EVERY_MS, contactOwners, ref:shallowRef, watch, nextTick},
    ["worker","post","state","flush","start","slow","running"])
}
for (const failure of [false,true]) for (const mode of ["partial","parked"]) it(`failure=${failure}, pending ${mode}`,async()=>{
  const ui=probe(),stop=ui.start(),w=ui.worker()
  if(mode==="partial")ui.slow()
  ui.post({progress:0.25,partial:result({truncated:{covered:0.25,reason:"running"}})})
  if(mode==="parked"){
    expect(ui.running()).toBe(true)
    ui.post({stopped:true,result:result({truncated:{covered:0.25,reason:"stopped"}})})
  }
  if (failure) w.onerror({message:"intentional"})
  expect(w.ended).toBe(failure)
  await ui.flush();stop()
  if (failure && mode==="parked")ui.continueCollisionCheck()
  console.log(failure, mode, JSON.stringify(ui.state()))
  if (!failure) {
    expect(ui.state()).toMatchObject(mode==="partial"?{worker:true,partial:true,progress:0.25}:{worker:true,result:true,resumable:true})
    return
  }
  expect(ui.state()).toEqual({worker:false,busy:false,progress:0,partial:false,result:false,resumable:false})
})
EOF
sed -i 's/const file = fs.readFileSync(path.resolve(__dirname, "collisionSession.ts"), "utf8");/const raw = fs.readFileSync(path.resolve(__dirname, "collisionSession.ts"), "utf8");\n  const file = process.env.R905_FIX ? raw.replace("_colProgressEnd();\\n        console.error", "_colProgressEnd();\\n        _colReqId++;\\n        console.error").replace("_colFail();\\n      };", "_colFail();\\n        _colReleaseContacts();\\n      };") : raw;/' r905Probe.test.ts
cd ../..
node_modules/.bin/vitest run --no-cache --maxWorkers=1 --configLoader runner src/viewer/r905Probe.test.ts
R905_FIX=yes node_modules/.bin/vitest run --no-cache --maxWorkers=1 --configLoader runner src/viewer/r905Probe.test.ts
```

## Übrige Nachweise

- Aus der Basis habe ich `command_policy.py` getrennt geladen. Für `states(5000)` aus `test_status_permissions.py` stimmen alle 39 Rechte sowie die mit `msgspec.msgpack.encode` kodierten Paare aus Rechten und Gründen mit der Basis überein.
- Die beiden Referenzfunktionen für Boxabstände und Netzschluss stimmen nach Umbenennen mit dem entsprechenden Code in `4d936475` überein. Zusätzlich 800 Vergleiche mit nur einem der beiden Ausgabepunkte und 3.906 Folgen aus null bis fünf Dreiecken gegen die Referenzen, jeweils grün.
- `test_status_permissions.py` und `test_command_policy.py` mit den ausgelieferten Remaps ergaben 152 bestandene Tests und 116 bestandene Untertests.
- 173 bestandene Fälle aus zwölf Vitest-Dateien. Geprüft wurden `collisionWorker`, `collisionWorkerOwner`, `collisionWorkerTransport`, `collisionInside`, `checkWiring`, `stockMutePaths`, `boxEdges`, `bvhBoxDistance`, `insideCheck`, `meshClosureExact`, `sweepShards` und `contactPublisher`. Nach Ergänzung der Beispieldateien im Auszug liefen alle zwölf Dateien mit dem Filter `-t '^(?!the merged shards against)'`. Die drei aufwendigen Gesamtvergleiche aus `sweepShards` waren ausgenommen.
