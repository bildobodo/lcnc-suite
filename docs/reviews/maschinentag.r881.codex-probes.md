# R881 · Richtungswechsel und Drehzahl nach Wiederverbindung · 28. Dezember 2026

Geprüft an `a15df1d6aec74ab6827a4330cd479fb317611bda` gegen `e249634d` in einer separaten Testkopie. Nur lokale UI-Tests mit nachgebildeten Eingaben und Statusmeldungen. Kein Maschinenzugriff.

## Wiederholung von R880

251 Tests in 13 Dateien grün. Im Verzeichnis `lcnc-webui` der Testkopie lief folgender Befehl.

```sh
node node_modules/vitest/vitest.mjs run --maxWorkers=1 src/{preselections,fileRows,guideHeights,surfaceGrid,rpmPreselect,realTimeHolds,useGamepad,permissions,jogLease,jogEvidence,jogGesture,jointJog,actionAdmission}.test.ts
```

Die 35 bisherigen Beobachtungen aus [R880](maschinentag.r880.codex-probes.md) liefen mit dem zusätzlichen Argument `fresh` für `usePreselections`. Die beiden Aufrufe mit dem Statusspeicher verwenden `statusFresh`, die übrigen `ref(true)`. Von 99 Protokollzeilen bleiben 91 gleich. Alle acht Unterschiede treffen die beiden Befunde.

- **MT-I404.** Beim nächsten Start nach abgewiesener Umkehr liefern `rejected`, `away`, `twice-refused`, `other-limit` und `slow-start` der Reihe nach 5, −5, −5, 5 und 50 mm/s. Das entspricht der Anzeige. Die erlaubte Umkehr behält den Betrag 50 im selben Zug.
- **MT-I405.** Bei `last`, `stopped` und `reverse` steht zur Kennung 1.300 im Feld, danach 1.400, jeweils ohne offene Wahl. Bei 810 statt 800 bleibt die offene 800 erhalten.

## MT-I406 · Erst nach dem Stillstand kommt die neue Laufkennung

Die Seite kennt den Lauf 1:1 bereits. Die Verbindung endet bei 1.500 U/min. Auf der neuen Verbindung übernimmt die Seite 1.600 und dann 0 in getrennten Bildern. Nur der Zeitpunkt der Kennung 2:2 variiert. Der Bediener macht nach der Trennung keine Eingabe.

| Kennung 2:2 | Ohne alte Wahl | Mit offener 800 in 1:1 | Gespeicherte Werte für 2:2 |
|---|---:|---:|---|
| vor 1.600 | 1.600 | 1.600 | `{"rpm":1600}` |
| zwischen 1.600 und 0 | 1.600 | 1.600 | `{"rpm":1600}` |
| nach 0 | **2.400** | **2.400** | `{}` |

Die 2.400 sind der INI-Startwert. Bei −1.600 und anschließender 0 vor der Kennung tritt derselbe Verlust auf. Meldet die neue Verbindung ausschließlich Stillstand, sind 2.400 richtig. Wird 1:1 erneut bestätigt, stehen ohne Entwurf 1.600 im Feld. Eine offene 800 bleibt in diesem Fall geschützt. Fehlte die erste Kennung ganz, bleibt ohne Entwurf die 1.600 auch bei später Kennung 2:2 erhalten, wie im bestehenden Fall in `rpmPreselect.test.ts:244–248`.

### Kleine Gegenprobe mit dem vorhandenen Helfer

Den Block in einer Kopie von `src/rpmPreselect.test.ts` direkt vor dem letzten `});` einfügen. Mit `node node_modules/vitest/vitest.mjs run --maxWorkers=1 src/r881red.test.ts -t MT-I406` bestehen vier Fälle. Beide Fälle mit `at === 2` liefern `[2400, false]` statt `[1600, false]`.

```ts
  for (const draft of [false, true]) {
    for (const at of [0, 1, 2]) {
      it(`MT-I406 · named restart, init after ${at}, draft ${draft}`, async () => {
        sessionStorage.clear();
        const a = page();
        await a.init("1:1");
        await a.turns(1500);
        if (draft) { a.set(800); await nextTick(); }
        await a.lost();
        if (at === 0) await a.init("2:2");
        await a.turns(1600);
        if (at === 1) await a.init("2:2");
        await a.turns(0);
        if (at === 2) await a.init("2:2");
        const actual = a.now();
        a.close();
        expect(actual).toEqual([1600, false]);
      });
    }
  }
```

### Gegenprobe mit den Statusfunktionen der Seite

Die folgende Ergänzung zu den 35 Beobachtungen lief in derselben Testkopie. Sie protokolliert für beide Varianten je sieben Folgen. Die Zahlen kommen aus der tatsächlichen Statusübernahme der Seite. Die Probe ruft den angeforderten Bildrückruf nach jeder Meldung auf und wartet auf Vue. Der Test protokolliert Werte, die Sollprüfung erfolgt im kleinen Test oben.

```ts
it.each(["first","between","last","negative","only0","same","unnamed"])("run change %s",async order=>{
 for(const draft of [false,true]){
 sessionStorage.clear()
 let showFrame
 vi.stubGlobal("requestAnimationFrame",cb=>{showFrame=cb;return 1})
 connected.value=true;resetOnClose();noteVisibility(true)
 let epoch=noteVisibility(false)
 const setRun=async run=>{
  handleViewerInit({data:{axes:["X","Y","Z"],ini_config:{default_spindle_speed:2400},lcnc_run:run}})
  await nextTick()
 }
 const update=async (rpm)=>{
  handleStatusMessage({type:"status",data:{spindle_speed:rpm,spindle_direction:rpm<0?-1:rpm?SPINDLE_FORWARD:0},vis_epoch:epoch},performance.timeOrigin+performance.now(),1)
  showFrame(performance.now());await nextTick()
 }
 handleViewerInit({data:null})
 status.value=null
 const scope=effectScope()
 const {p,r}=scope.run(()=>{
   const p=usePreselections({fresh:statusFresh,run:computed(()=>viewerInit.value?.lcnc_run??null),
     before:{rpm:1000},starts:computed(()=>viewerInit.value&&{rpm:viewerInit.value.ini_config.default_spindle_speed})})
   const r=useRpmPreselect({fresh:statusFresh,speed:computed(()=>st.value.spindle_speed??null),
     spinning:computed(()=>Math.abs(st.value.spindle_direction)===1),field:p.values.rpm,pending:p.pending.rpm,
     choose:v=>p.choose("rpm",v),mirror:v=>p.mirror("rpm",v)})
   return {p,r}
 })

 const trace=[]
 const capture=()=>trace.push([viewerInit.value?.lcnc_run??null,statusFresh.value,st.value.spindle_speed,p.values.rpm.value,p.pending.rpm.value,JSON.parse(sessionStorage.getItem(PRESELECT_KEY)??"null")])
 if(order!=="unnamed")await setRun("1:1")
 await update(1500)
 if(draft){r.set(800);await nextTick()}
 capture()
 connected.value=false;resetOnClose();resetBulkVersionsOnClose();await nextTick();capture()
 connected.value=true;noteVisibility(true);epoch=noteVisibility(false)
 if(order==="first")await setRun("2:2")
 if(order!=="only0"){await update(order==="negative"?-1600:1600);capture()}
 if(order==="between")await setRun("2:2")
 await update(0);capture()
 if(order!=="first"&&order!=="between")await setRun(order==="same"?"1:1":"2:2")
 capture()
 note("run change",order,draft,trace)
 scope.stop();resetOnClose();connected.value=false
 }
})
```

Die beiden Folgen mit später Kennung zeigen je Bild die zuletzt bekannte Kennung, `statusFresh`, den Sollwert, das Feld, `pending` und den Speicherinhalt.

```text
["run change","last",false,[["1:1",true,1500,1500,false,{"run":"1:1","values":{"rpm":1500},"pending":[]}],["1:1",false,1500,1500,false,{"run":"1:1","values":{"rpm":1500},"pending":[]}],["1:1",true,1600,1600,false,{"run":"1:1","values":{"rpm":1600},"pending":[]}],["1:1",true,0,1600,false,{"run":"1:1","values":{"rpm":1600},"pending":[]}],["2:2",true,0,2400,false,{"run":"2:2","values":{},"pending":[]}]]]
["run change","last",true,[["1:1",true,1500,800,true,{"run":"1:1","values":{"rpm":800},"pending":["rpm"]}],["1:1",false,1500,800,true,{"run":"1:1","values":{"rpm":800},"pending":["rpm"]}],["1:1",true,1600,800,true,{"run":"1:1","values":{"rpm":800},"pending":["rpm"]}],["1:1",true,0,800,true,{"run":"1:1","values":{"rpm":800},"pending":["rpm"]}],["2:2",true,0,2400,false,{"run":"2:2","values":{},"pending":[]}]]]
```
