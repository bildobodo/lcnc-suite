# R880 · Richtungswechsel und Laufkennung · 28. Dezember 2026

Prüfstand `ac1b8eb1eec5458dae24ba50cfe1535e52dab214`, Basis `e249634d`. Separater Auszug des Kopfes, Node 22.24.0 und Vitest 4.1.8. Kein Browser, keine Maschine. Die Proben zeichnen angeforderte Befehle auf. Die Statusmeldungen, Antworten, Zeiger, Positionstexte und das Gamepad sind nachgebildet. Die Vue-Komponenten, die Richtungs- und Positionsprüfung sowie die Statusübernahme stammen aus dem Prüfstand.

## Nachprüfung

- 242 Tests aus 13 Dateien grün. Die 20 Beobachtungen aus [R879](maschinentag.r879.codex-probes.md) wurden mit dem neuen Argument `fresh` wiederholt. Aufhebung der Sperre bei gehaltenem X sendet in `blocked` und `unknown` nichts. Nach der Mitte kommt 5 mm/s. Die auf der neuen Seite gewählte und bestätigte 1.200 bleibt erhalten, auch nach Weiterlauf auf 1.300. Nach Verbindungsverlust und Neustart mit Stillstand ergibt sich in beiden Reihenfolgen 2.400. Die neun ursprünglichen R878-Fälle bleiben korrekt.
- Dazu acht Richtungsfolgen und sieben Drehzahlfolgen. Die 35 Beobachtungen liefern zusammen 99 Protokollzeilen. Maßgeblich sind die protokollierten Werte, ein erfolgreicher Testlauf allein prüft sie nicht.

## MT-I404 · Welches Tempo nimmt die nächste Bewegung nach einem reinen Stopp?

`other-limit` beginnt mit einer Vorwahl von 5 mm/s und einem Touch-Entwurf von 50 mm/s. Die erste Bewegung in X+ beginnt bei 50. Danach wird der Entwurf abgebrochen. Der Regler zeigt 300 mm/min. Während Y über seiner Grenze steht, wird X− angefordert. Die lokale Sperre führt zu einem reinen Stopp für X. Die Probe liefert dafür eine erfolgreiche Antwort. Auch nach Freigabe von X bleibt X− still. Dann folgt X+ ohne erfasste Mittelstellung. Es gibt einen neuen `jog_cont`. Die laufende Lease allein entscheidet also nicht, ob eine Achse noch fährt. Der Stopp ohne neue Achsen wird in `gateway.py:12326–12339` bei Erfolg mit `ok` beantwortet.

| Folge | Ergebnis am Kopf | Kontrolllauf |
|---|---|---|
| `other-limit`, Y über der Grenze | 50 statt 5 mm/s | 5 |
| `rejected`, Grenzen unbekannt | 50 statt 5 | 5 |
| `away`, gesperrte Gegenrichtung an X | −50 statt −5 | −5 |
| `twice-refused`, beide Richtungen nacheinander gesperrt | −50 statt −5 | −5 |
| `slow-start`, Entwurf langsamer als die spätere Vorwahl | 4,1 statt 50 | 50 |
| `rest`, nach dem Stopp ein Bild in der Mitte | 5 | 5 |
| `permitted`, direkte erlaubte Umkehr | −50, dann 50 im selben Zug | unverändert |
| `initial`, erster Versuch schon gesperrt | direkte Gegenrichtung −5 | unverändert |

Der Kontrolllauf ändert ausschließlich beim Laden von `useGamepad.ts` im Test die abgelehnte Umkehr. Er löscht dort auch `stickMaxVel[axis]`. Nur die fünf genannten Einträge für `back` ändern sich. Die übrigen 94 Zeilen einschließlich der Stopps bleiben identisch. Die 95 bestehenden Tests aus `useGamepad` und `jogLease` bleiben grün. Die Produktdateien blieben unverändert.

## MT-I405 · Zwei Sollwerte vor der Laufkennung

Alle sieben Fälle beginnen mit der im Tab für Lauf 1:1 ausstehenden 800. Auf der neuen Seite erfolgt keine Eingabe. Jede Meldung wird in einem eigenen Bild übernommen. Im Protokoll steht je Messpunkt das Tupel `[Lauf, statusFresh, Sollwert, Feld, pending]`.

Bei `first` und `between` kommt die Kennung vor oder zwischen 800 und 1.300. Das Feld folgt bis 1.400. Bei `last` trifft die gleiche Kennung nach den beiden Meldungen ein. Die bereits erreichten 800 werden erneut ausstehend. `reverse` mit −800 und `stopped` mit zusätzlichem Stillstand zeigen dasselbe. Zwei Kontrollen trennen die Fälle. Bei `never` kam nur 810, dort sollen 800 geschützt bleiben. Bei `other` gehört die Wahl zu einem anderen Lauf und wird korrekt verworfen. Mehrere Statusmeldungen vor der Kennung sind möglich, solange `gateway.py:15271–15284,18276–18292` noch auf den Aufbau von `viewer_init` wartet.

## Auszug aus dem Lauf am Kopf

```text
["blocked","draft","3000 mm/min",[]]
["blocked","cancel","300 mm/min",[]]
["blocked","clear","300 mm/min",[]]
["blocked","rest + new","300 mm/min",[{"cmd":"jog_cont","axis":0,"vel":5,"lease":3,"shown":42}]]
["taken after init",1200,false,"{\"run\":\"1:1\",\"values\":{\"rpm\":1200},\"pending\":[]}"]
["control after init",1200,true,"{\"run\":\"1:1\",\"values\":{\"rpm\":1200},\"pending\":[\"rpm\"]}"]
["turns after init",1300,false,"{\"run\":\"1:1\",\"values\":{\"rpm\":1300},\"pending\":[]}"]
["init first","after stopped",true,0,2400,false,"{\"run\":\"2:2\",\"values\":{},\"pending\":[]}"]
["status first","after stopped",true,0,2400,false,"{\"run\":\"2:2\",\"values\":{},\"pending\":[]}"]
["initially mirrored","after stopped",true,0,2400,false,"{\"run\":\"2:2\",\"values\":{},\"pending\":[]}"]
["other-limit","begin","3000 mm/min",[{"cmd":"jog_cont","axis":0,"vel":50,"lease":15,"shown":41}]]
["other-limit","cross","300 mm/min",[{"cmd":"jog_cont","axis":0,"vel":50,"lease":15,"shown":41},{"cmd":"jog_change","lease":15,"stop":[0],"axes":[],"shown":42}]]
["other-limit","held","300 mm/min",[{"cmd":"jog_cont","axis":0,"vel":50,"lease":15,"shown":41},{"cmd":"jog_change","lease":15,"stop":[0],"axes":[],"shown":42}]]
["other-limit","back","300 mm/min",[{"cmd":"jog_cont","axis":0,"vel":50,"lease":15,"shown":41},{"cmd":"jog_change","lease":15,"stop":[0],"axes":[],"shown":42},{"cmd":"jog_cont","axis":0,"vel":50,"lease":15,"shown":43}]]
["rpm","first",[["1:1",true,800,800,false],["1:1",true,1300,1300,false],["1:1",true,1300,1300,false],["1:1",true,1400,1400,false]]]
["rpm","between",[[null,true,800,800,false],["1:1",true,1300,1300,false],["1:1",true,1300,1300,false],["1:1",true,1400,1400,false]]]
["rpm","last",[[null,true,800,800,false],[null,true,1300,1300,false],["1:1",true,1300,800,true],["1:1",true,1400,800,true]]]
["rpm","stopped",[[null,true,800,800,false],[null,true,1300,1300,false],[null,true,0,1300,false],["1:1",true,0,800,true],["1:1",true,1400,800,true]]]
["rpm","never",[[null,true,810,810,false],[null,true,1300,1300,false],["1:1",true,1300,800,true],["1:1",true,1400,800,true]]]
["rpm","other",[[null,true,800,800,false],[null,true,1300,1300,false],["2:2",true,1300,1300,false],["2:2",true,1400,1400,false]]]
["rpm","reverse",[[null,true,-800,800,false],[null,true,1300,1300,false],["1:1",true,1300,800,true],["1:1",true,1400,800,true]]]
```

## Wiederholung in einer Testkopie

Im Verzeichnis `lcnc-webui/` der Kopie mit installierten Abhängigkeiten `REVIEWS` auf den Pfad der beiden Belegdateien setzen. Der erste Block baut die Tests aus den R879-Proben und den zwei folgenden TypeScript-Blöcken auf.

```sh
python3 - <<'PY'
from pathlib import Path
import os, re
def blocks(n):
    doc = (Path(os.environ["REVIEWS"]) / f"maschinentag.r{n}.codex-probes.md").read_text()
    return re.findall(r"^```ts\n(.*?)\n```$", doc, re.S | re.M)
cfg, old = blocks(879)
extra, control = blocks(880)
old = old.replace("useRpmPreselect({speed,spinning:spin,", "useRpmPreselect({speed,spinning:spin,fresh:ref(true),")
old = old.replace("useRpmPreselect({speed:computed", "useRpmPreselect({fresh:statusFresh,speed:computed")
Path("r879.config.ts").write_text(cfg + "\n")
Path("src/r880.test.ts").write_text(old + "\n" + extra + "\n")
Path("r880control.config.ts").write_text(control + "\n")
PY
: > probe.log
node node_modules/vitest/vitest.mjs run --config r879.config.ts --maxWorkers=1 src/r880.test.ts
cp probe.log actual.log
: > probe.log
node node_modules/vitest/vitest.mjs run --config r880control.config.ts --maxWorkers=1 src/r880.test.ts src/useGamepad.test.ts src/jogLease.test.ts
diff -u actual.log probe.log
```

### Zusätzliche Fälle

```ts
import * as channel from "./lcncWs"
it.each(["rejected","rest","permitted","away","initial","twice-refused","other-limit","slow-start"])("stick %s",async mode=>{
 _resetJogLeasesForTest()
 const reply=vi.spyOn(channel,"awaitReply").mockResolvedValue({ok:true})
 let frame,pad,showFrame,receiving=false
 const tick=()=>frame(performance.now())
 vi.stubGlobal("requestAnimationFrame",cb=>{if(receiving)showFrame=cb;else frame=cb;return 1})
 vi.stubGlobal("cancelAnimationFrame",noop)
 const axes=[0,0,0,0]
 const gp={id:"test",index:0,mapping:"standard",axes,buttons:Array.from({length:16},()=>({pressed:false}))}
 vi.stubGlobal("navigator",{getGamepads:()=>[gp]})
 const sent=[],draft=ref(null),v=ref(mode==="slow-start"?50:5),shownVel=computed(()=>draft.value??v.value)
 const closed=[{axis:0,letter:"X",joint:0,kind:"past",side:"max",away:-1}]
 let limits=mode==="initial"?closed:[]
 const {app,root}=mount(()=>{
   pad=useGamepad({jogVel:mode==="committed"?v:shownVel,angularJogVel:ref(5),jogIncrement:ref(0),
     permissions:computed(()=>({jog:true})),send:c=>{sent.push(c);return "r880-"+sent.length},fire:noop,
     jogAxisRefusal:(a,s)=>jogDirectionRefusal(null,true,status.value.data.limit_state,null,a,s),
     config:ref({...GAMEPAD_FALLBACK,jogEnabled:true,mapping:{...GAMEPAD_FALLBACK.mapping,btn_rt:"none"}}),
     axes:computed(()=>["X","Y","Z"]),gated:ref(false)})
   return ()=>h(RateRow,{label:"Jog",name:"jog speed",kind:"jog",gate:"jogSpeed",modelValue:v.value,
    format:n=>Math.round(60*n)+" mm/min",resetValue:5,resetText:"300",resetLabel:"Reset",min:0.1,max:50,step:0.1,pressStep:3,onDraft:n=>draft.value=n,onCommit:n=>v.value=n})
 })
 connected.value=true;resetOnClose();noteVisibility(true)
 const epoch=noteVisibility(false)
 viewerInit.value={axes:["X","Y","Z"]}
 window.innerWidth=1000;window.innerHeight=800
 vi.stubGlobal("HTMLInputElement",class {})
 const box=()=>({left:50,top:60,right:110,bottom:80})
 const drawn=(textContent,dataset)=>({textContent,dataset,getClientRects:()=>[1],getBoundingClientRect:box})
 const nodes={'[data-pos-axis="0"]':drawn("1.000",{posAxis:"0",posPlace:"card",posLetter:"X"}),'[data-pos-name="card:0"]':drawn("X",{})}
 vi.stubGlobal("document",{...document,querySelector:()=>null,querySelectorAll:k=>nodes[k]?[nodes[k]]:[],
   createRange:()=>({selectNodeContents:noop,getBoundingClientRect:box})})
 const showStatus=gen=>{
   receiving=true
   handleStatusMessage({type:"status",data:{work_pos:[1,limits?.length?100.05:99.95,0],limit_state:limits},trip_basis:{gen},vis_epoch:epoch},performance.timeOrigin+performance.now(),1)
   receiving=false
   showFrame(performance.now())
   if(jogEvidence([0])!==null)throw Error(jogEvidence([0]))
 }
 showStatus(41)
 pad.start();tick()
 const inp=flat(root).find(e=>e.tag==="input")
 const shown=()=>flat(root).find(e=>String(e.props.class).includes("rateValue")).text
 const point={pointerId:1,pointerType:"touch",clientX:mode==="slow-start"?140:10}
 inp.props.onPointerdown(point)
 inp.props.onPointermove({...point,clientX:mode==="slow-start"?(-44):210})
 await nextTick()
 const first=mode==="away"?-1:1
 axes[0]=first;tick();note(mode,"begin",shown(),sent)
 inp.props.onPointercancel(point)
 await nextTick()
 limits=mode==="other-limit"?[{axis:1,letter:"Y",joint:1,kind:"past",side:"max",away:-1}]:mode==="permitted"?[]:(mode==="away"||mode==="initial")?closed:null
 showStatus(42)
 axes[0]=-first;tick();await nextTick();note(mode,"cross",shown(),sent)
 if(mode==="twice-refused"){axes[0]=first;tick();note(mode,"second refusal",shown(),sent)}
 limits=[]
 showStatus(43)
 tick();note(mode,"held",shown(),sent)
 if(mode==="rest"){axes[0]=0;tick()}
 axes[0]=mode==="twice-refused"?-first:first;tick()
 note(mode,"back",shown(),sent)
 pad.stop()
 _resetJogLeasesForTest();resetOnClose();connected.value=false
 reply.mockRestore();app.unmount()
})

it.each(["first","between","last","stopped","never","other","reverse"])("two speeds on reload %s",async order=>{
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
 const a=page()
 await a.status(1500);a.r.set(800);await nextTick();a.scope.stop()
 handleViewerInit({data:null})
 status.value=null
 const scope=effectScope()
 const p=scope.run(()=>{
   const p=usePreselections({run:computed(()=>viewerInit.value?.lcnc_run??null),
     before:{rpm:1000},starts:computed(()=>viewerInit.value&&{rpm:viewerInit.value.ini_config.default_spindle_speed})})
   useRpmPreselect({fresh:statusFresh,speed:computed(()=>st.value.spindle_speed??null),
     spinning:computed(()=>Math.abs(st.value.spindle_direction)===1),field:p.values.rpm,pending:p.pending.rpm,
     choose:v=>p.choose("rpm",v),mirror:v=>p.mirror("rpm",v)})
   return p
 })
 const trace=[]
 const capture=()=>trace.push([viewerInit.value?.lcnc_run??null,statusFresh.value,st.value.spindle_speed,p.values.rpm.value,p.pending.rpm.value])
 if(order==="first")await setRun("1:1")
 await update(order==="never"?810:order==="reverse"?-800:800);capture()
 if(order==="between")await setRun("1:1")
 await update(1300);capture()
 if(order==="stopped"){await update(0);capture()}
 if(!viewerInit.value)await setRun(order==="other"?"2:2":"1:1")
 capture()
 await update(1400);capture()
 note("rpm",order,trace)
 scope.stop();resetOnClose();connected.value=false
})
```

### Kontrolllauf im Testprozess

```ts
import base from "./r879.config"
export default {...base, plugins:[...base.plugins,{name:"r880-control",enforce:"pre",
 transform(code,id) {
   if(!id.endsWith("/useGamepad.ts")) return
   const orig="else lastSentVel[axis] = 0;"
   if(code.split(orig).length!==2) throw Error("expected one refused reversal")
   return {code:code.replace(orig,"else { lastSentVel[axis] = 0; delete stickMaxVel[axis]; }"),map:null}
 }}]}
```
