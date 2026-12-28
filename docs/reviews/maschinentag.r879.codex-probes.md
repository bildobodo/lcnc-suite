# R879 · Gegenproben zu den Vorwahlen · 28. Dezember 2026

Stand `c13b7cdaa882d6cef78f2a75f2069b390c5593e2`, Vergleich mit `07698b60` und Paketbasis `e249634d`. Eigene Testkopie aus `git archive`. Keine Änderung der Produktdateien, keine Verbindung zur Maschine.

## Ergebnisse

Die ersten neun Beobachtungen wiederholen [R878](maschinentag.r878.codex-probes.md) mit der neuen Übergabe von Entwurf und Drehzahlschutz. Beim Jog folgt jetzt auf die Laufkennung noch eine Bewegung mit spätem Loslassen. Beide Male stehen nach der Kennung 3.000 mm/min am Regler, der Tastaturbefehl fordert 50 mm/s an und die Geste ändert nichts mehr. Die alte Drehzahlprobe liefert 800 mit Schutz nach Neuladen und 1.600 ohne Schutz nach Neustart und neuer Meldung. Bei unbenanntem Lauf bleibt die gespeicherte 5 stehen. Das Zollraster endet bei 0,20 mit allen neun Zeigerzielen. Die Teilsuche meldet ihre Grenze bei 0, 1 und 301 Treffern. Das eingegebene Wort bleibt erhalten.

### MT-I401 · Erster Start nach einer Achssperre

Die allgemeine Jog-Freigabe bleibt offen. Die Richtungsprüfung erfolgt getrennt, wie in `App.vue:986–989` und `useGamepad.ts:265–269`. Ein Y-Limit sperrt X, ebenso ein unbekannter Grenzzustand. Der Test übernimmt Status 41 und 42 mit `handleStatusMessage`. Für X steht jeweils 1,000 auf der nachgebildeten Positionsanzeige. Die echte Prüfung `jogEvidence([0])` muss beide Male erfolgreich sein.

| Variante | Während Entwurf 3.000 | Nach Abbruch bei 300 und freiem X | Erster Befehl |
|---|---|---|---|
| `open` | X von Anfang an frei | kein zweiter Start | 50 mm/s in Status 41 |
| `blocked` | Y über der Grenze, kein Befehl | X-Stick bleibt ausgelenkt | **50 mm/s in Status 42** |
| `unknown` | Grenzzustand unbekannt, kein Befehl | X-Stick bleibt ausgelenkt | **50 mm/s in Status 42** |
| `neutral` | Y über der Grenze, kein Befehl | Stick dazwischen neutral, dann neu ausgelenkt | 5 mm/s in Status 42 |
| `committed` | wie `blocked`, nur die bisherige Übergabe der übernommenen Vorwahl | X-Stick bleibt ausgelenkt | 5 mm/s in Status 42 |

Die Sendelisten sind kumulativ. `open` hält das Tempo des tatsächlich begonnenen Jogs. Bei `blocked` und `unknown` gab es vor der Freigabe noch keinen Jog und keine Lease. Alle fünf Varianten enden nach Rückkehr in Neutralstellung und neuem Ausschlag mit 5 mm/s. Der Test benutzt das echte `useGamepad`, den echten Regler und eine dem App-Aufruf entsprechende berechnete Vorwahl. Die Testumgebung stellt Freigabe, Gamepad, sichtbare X-Zahl, Geometrie, Ereignisse und Zeitpunkte. Der Sender protokolliert ausschließlich die vom Client angeforderten Befehle.

### MT-I402 · Eine neuere Wahl verliert nach Bestätigung ihren Vorrang

Lauf 1:1, unter 1.500 ist noch 800 vorgemerkt. Neue Seite, vor der Laufkennung 1.200 eingegeben. `control` ohne Bestätigung behält 1.200. `taken` mit bestätigten 1.200 und `turns` mit anschließend 1.300 fallen beide bei der Kennung auf 800 mit Schutz zurück. Die Werte im Protokoll sind Feld, Schutz und Tab-Speicher.

### MT-I403 · Die erste Meldung des neuen Laufs kommt nach seiner Kennung

Die drei letzten Proben verwenden die echten Status- und Viewer-Speicher. Die alte Verbindung endet ohne vorherigen `status_error`. `resetOnClose` nimmt die Frische zurück, der letzte Sollwert bleibt lesbar. Alle neuen Läufe melden Stillstand und haben 2.400 als INI-Startwert. Nur `status first` liefert 2.400. `init first` und `initially mirrored` speichern 1.500 bereits bei `statusFresh=false`, mit und ohne alten Entwurf. Im Protokoll folgen auf die Phase die Statusfrische, der zuletzt lesbare Sollwert, Feld, Schutz und Tab-Speicher.

## Wiederholen

Die folgenden beiden TypeScript-Blöcke in einer Testkopie mit installierten Abhängigkeiten unter `lcnc-webui/` ablegen. Node 22.24.0, Vitest 4.1.8. Die 20 Fälle protokollieren die Istwerte. Der Vitest-Exit allein bewertet sie nicht.

```sh
: > probe.log
node node_modules/vitest/vitest.mjs run --config r879.config.ts --maxWorkers=1 src/r879.test.ts
cat probe.log
```

### r879.config.ts

```ts
import {stripTypeScriptTypes} from 'node:module'
import {parse,compileScript} from '@vue/compiler-sfc'
export default {plugins:[{name:'sfc',enforce:'pre',transform(code,id) {
 if (id.endsWith('.vue')) return {code:stripTypeScriptTypes(compileScript(parse(code,{filename:id}).descriptor,{id:"r878",inlineTemplate:true}).content), map:null}
}}], test:{environment:'node'}}
```

### src/r879.test.ts

```ts
import "./testGlobals";
import { it, vi } from "vitest";
import { ref, computed, effectScope, nextTick, createRenderer, h } from "vue";
import { usePreselections,PRESELECT_KEY } from "./preselections";
import { useRpmPreselect } from "./rpmPreselect";
import RateRow from "./RateRow.vue";
import { useKeyboardShortcuts } from "./useKeyboardShortcuts";
import { PERMISSIONS_KEY, PERMISSION_REASONS_KEY } from "./permissions";
import FileBrowser from "./FileBrowser.vue";
vi.mock("./MachineBtn.vue",()=>({default:{render:()=>null}}))
vi.mock("./MachineInput.vue",()=>({default:{props:["modelValue"],emits:["update:modelValue"],render(){return h("search",{modelValue:this.modelValue,set:(v)=>this.$emit("update:modelValue",v)})}}}))
import {appendFileSync} from "node:fs"
function note(...args){appendFileSync("probe.log",JSON.stringify(args)+"\n")}
const events={}
const noop=()=>{}
const el=(tag)=>({tag,style:{},getBoundingClientRect:()=>({left:0,top:0,width:496,height:167}),props:{},children:[],addEventListener:noop,removeEventListener:noop,setPointerCapture:noop,hasPointerCapture:()=>true})
const renderer=createRenderer({
  createElement:el,createText:el,createComment:el,patchProp:(e,k,o,v)=>e.props[k]=v,
  insert:(e,p,a)=>{e.parent=p; if(a)p.children.splice(p.children.indexOf(a),0,e);else p.children.push(e)},remove:(e)=>{e.parent.children=e.parent.children.filter(c=>c!==e)},
  parentNode:e=>e.parent,nextSibling:e=>e.parent.children[e.parent.children.indexOf(e)+1]??null,setText:(e,t)=>e.text=t,setElementText:(e,t)=>e.text=t,setScopeId:noop
})
function flat(e){return [e,...e.children.flatMap(flat)]}
function mount(setup){
 vi.stubGlobal("window",{addEventListener:(n,f,c)=>{if(!c)events[n]=f},removeEventListener:noop});
 vi.stubGlobal("ResizeObserver",class{observe(){this.cb([{contentBoxSize:[{inlineSize:216}],contentRect:{width:496,height:167}}])}constructor(cb){this.cb=cb}disconnect(){}})
 vi.stubGlobal("getComputedStyle",()=>({getPropertyValue:()=>"",writingMode:"horizontal-tb",direction:"ltr"}))
 const app=renderer.createApp({setup}), root=el("root")
 app.provide(PERMISSIONS_KEY,ref({always:true,jog:true}))
 app.provide(PERMISSION_REASONS_KEY,ref({}))
 app.mount(root)
 return {root,app}
}
it.each([false,true])("late, back = %s",async back=>{
 sessionStorage.setItem(PRESELECT_KEY,JSON.stringify({run:"1:1",values:{jogVel:50,jogIncrement:0.1}}))
 const init=ref(null), sent=[]
 const {app,root}=mount(()=>{
  const p=usePreselections({before:{jogVel:10,jogIncrement:0},starts:computed(()=>init.value&&{jogVel:10,jogIncrement:0}),run:computed(()=>init.value?.lcnc_run??null)})
  const draft=ref(null),shownVel=computed(()=>draft.value??p.values.jogVel.value)
  const k=useKeyboardShortcuts({...p.values,jogVel:shownVel,angularJogVel:ref(10),axes:computed(()=>init.value?["X","Y","Z"]:[]),permissions:computed(()=>({jog:!!init.value})),modalOpen:ref(false),jogAxisRefusal:()=>null,send:c=>sent.push(c)})
  k.keyboardConfig.value={...k.keyboardConfig.value,jogEnabled:true,mapping:{"jog_x+":"ArrowRight"}}
  return ()=>h(RateRow,{label:"Jog",name:"jog speed",kind:"jog",gate:"jogSpeed",modelValue:p.values.jogVel.value,
    format:v=>Math.round(60*v)+" mm/min",resetValue:10,resetText:"600",resetLabel:"Reset",min:0.1,max:50,step:0.1,pressStep:3,onDraft:v=>draft.value=v,onCommit:v=>p.choose("jogVel",v)})
 })
 const inp=flat(root).find(e=>e.tag==="input")
 const shown=()=>flat(root).find(e=>String(e.props.class).includes("rateValue")).text
 const point={pointerId:1,pointerType:"touch",clientX:150}
 note("start",shown())
 inp.props.onPointerdown(point)
 inp.props.onPointermove({...point,clientX:129.6})
 await nextTick()
 note("draft",shown())
 if(back) inp.props.onPointermove(point)
 await nextTick()
 note("before init",shown())
 init.value={lcnc_run:"1:1"}
 await nextTick()
 events.keydown({key:"ArrowRight",code:"ArrowRight",preventDefault:noop})
 note("late",shown(),inp.props["aria-valuetext"],sent)
 inp.props.onPointermove({...point,clientX:120})
 inp.props.onPointerup({...point,type:"pointerup"})
 await nextTick()
 note("late release",shown())
 app.unmount()
})
function page(start="1:1"){
 const scope=effectScope()
 return scope.run(()=>{
  const spin=ref(false),speed=ref(null),run=ref(start)
  const p=usePreselections({run,before:{rpm:1000},starts:ref({rpm:2400})})
  const r=useRpmPreselect({speed,spinning:spin,field:p.values.rpm,pending:p.pending.rpm,choose:v=>p.choose("rpm",v),mirror:v=>p.mirror("rpm",v)})
  const status=async rpm=>{spin.value=true; speed.value=rpm;await nextTick()}
  const show=id=>note(id,p.values.rpm.value,p.pending.rpm.value,sessionStorage.getItem(PRESELECT_KEY))
  return {scope,run,r,status,show}
 })
}
it("pending and reload",async()=>{
 sessionStorage.clear()
 const a=page()
 await a.status(1500)
 a.r.set(800); await nextTick()
 a.show("chosen");a.scope.stop()
 const b=page()
 b.show("restored")
 await b.status(1500)
 b.show("after status");b.scope.stop()
})
it("restart",async()=>{
 sessionStorage.clear()
 const a=page()
 a.r.set(800);await nextTick()
 a.run.value="2:2";await nextTick();a.show("restart")
 await a.status(1600);a.show("restart speed")
 a.scope.stop()
})
it("unnamed",async()=>{
 sessionStorage.clear()
 const run=ref("1:1"),p=usePreselections({run,before:{jogVel:10},starts:ref({jogVel:50})})
 p.choose("jogVel",5); await nextTick()
 note("before null",sessionStorage.getItem(PRESELECT_KEY))
 run.value=null; await nextTick()
 p.choose("jogVel",20);await nextTick()
 note("in null",sessionStorage.getItem(PRESELECT_KEY))
 const again=usePreselections({run:ref("1:1"),before:{jogVel:10},starts:ref({jogVel:50})})
 note("next named page",again.values.jogVel.value)
})
import GridPicture from "./GridPicture.vue"
import {dragGrip,dragStep,gridRefusal} from "./surfaceGrid"
it("inch",()=>{
 const rect=dragGrip({x0:.15,x1:1.15,y0:0,y1:1},{x:"x1"},-1.01,0,dragStep(true))
 note("inch",rect,gridRefusal({...rect,nx:4,ny:4}))
})
it("partial",async()=>{
 let count=0
 const {root,app}=mount(()=>()=>h(FileBrowser,{label:"Find",emptyText:"none",
  loadDirectory:async (sub,sig,deep)=>({directory:"/nc",subdir:"",entries:deep?[{name:"y.ngc",path:"/nc/y.ngc",type:"file"},...Array.from({length:count},(_,i)=>({name:"x"+i+".ngc",path:"/nc/x"+i+".ngc",type:"file"}))]:[],whole:!deep}),selectFile:noop}))
 const flush=async()=>{for(let i=0;i<5;i++)await nextTick()}
 await flush()
 for (count of [0,1,301]){
  flat(root).find(e=>e.tag==="search").props.set("x")
  await flush()
  note("whole=false",count,flat(root).filter(e=>String(e.props.class).includes("emptyBrowser")).map(e=>e.text))
  flat(root).find(e=>e.tag==="search").props.set("")
  await flush()
 }
 app.unmount()
})

it("side",async()=>{
 vi.stubGlobal("cancelAnimationFrame",noop)
 const grid={x0:.15,x1:1.15,y0:0,y1:1,nx:4,ny:4}
 const {root,app}=mount(()=>()=>h(GridPicture,{grid,cuts:null,zero:"G54",inch:true,editable:true}))
 await nextTick()
 const grips=()=>flat(root).filter(e=>e.props["data-grip"])
 const g=grips().find(e=>e.props["data-grip"]==="x1")
 const point={pointerId:1,button:0,currentTarget:g,clientX:304,clientY:75}
 const before=grips().length
 g.props.onPointerdown(point)
 g.props.onPointermove({...point,clientX:186})
 await nextTick()
 note("grip count",before,grips().length)
 app.unmount()
})
it("busy",async()=>{
 let finish
 const pending=new Promise(r=>{finish=r})
 const listing={directory:"/nc",subdir:"",entries:[],whole:true}
 const {root,app}=mount(()=>()=>h(FileBrowser,{label:"Find",emptyText:"none",loadDirectory:(sub,sig,deep)=>deep?Promise.resolve(listing):pending,selectFile:noop}))
 const input=()=>flat(root).find(e=>e.tag==="search")
 input().props.set("job")
 await nextTick()
 const before=input().props.modelValue
 finish(listing)
 for(let i=0;i<5;i++)await nextTick()
 note("search",before,input().props.modelValue)
 app.unmount()
})
import {useGamepad} from "./useGamepad"
import {GAMEPAD_FALLBACK} from "./defaults"
import {jogDirectionRefusal} from "./jointJog"
import {_resetJogLeasesForTest} from "./jogLease"
import {jogEvidence} from "./jogEvidence"
import {connected} from "./lcncWs"
import {resetOnClose,handleStatusMessage,noteVisibility,status} from "./ws/statusStore"
import {viewerInit} from "./ws/bulkData"
it.each(["open","blocked","neutral","committed","unknown"])("stick %s",async mode=>{
 _resetJogLeasesForTest()
 let frame,pad,showFrame,receiving=false
 const tick=()=>frame(performance.now())
 vi.stubGlobal("requestAnimationFrame",cb=>{if(receiving)showFrame=cb;else frame=cb;return 1})
 vi.stubGlobal("cancelAnimationFrame",noop)
 const axes=[0,0,0,0]
 const gp={id:"test",index:0,mapping:"standard",axes,buttons:Array.from({length:16},()=>({pressed:false}))}
 vi.stubGlobal("navigator",{getGamepads:()=>[gp]})
 const sent=[],draft=ref(null),v=ref(5),shownVel=computed(()=>draft.value??v.value)
 let limits=mode==="open"?[]:mode==="unknown"?null:[{axis:1,letter:"Y",joint:1,kind:"past",side:"max",away:-1}]
 const {app,root}=mount(()=>{
   pad=useGamepad({jogVel:mode==="committed"?v:shownVel,angularJogVel:ref(5),jogIncrement:ref(0),
     permissions:computed(()=>({jog:true})),send:c=>{sent.push(c)},fire:noop,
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
 const point={pointerId:1,pointerType:"touch",clientX:10}
 inp.props.onPointerdown(point)
 inp.props.onPointermove({...point,clientX:210})
 await nextTick()
 axes[0]=1;tick();note(mode,"draft",shown(),sent)
 inp.props.onPointercancel(point)
 await nextTick()
 tick();note(mode,"cancel",shown(),sent)
 if(mode==="neutral"){axes[0]=0;tick()}
 limits=[];showStatus(42);axes[0]=1
 tick();note(mode,"clear",shown(),sent)
 axes[0]=0;tick();axes[0]=1;tick()
 note(mode,"rest + new",shown(),sent)
 pad.stop()
 _resetJogLeasesForTest();resetOnClose();connected.value=false
 app.unmount()
})
it.each(["taken","control","turns"])("pending before init %s",async mode=>{
 sessionStorage.clear()
 const a=page()
 await a.status(1500);a.r.set(800);await nextTick();a.scope.stop()
 const b=page(null)
 await b.status(1500)
 b.r.set(1200);await nextTick()
 if(mode!=="control")await b.status(1200)
 if(mode==="turns")await b.status(1300)
 b.show(mode+" before init")
 b.run.value="1:1";await nextTick();b.show(mode+" after init")
 b.scope.stop()
})
import {statusFresh} from "./ws/statusStore"
import {handleViewerInit,resetBulkVersionsOnClose} from "./ws/bulkData"
import {machineStatus as st} from "./machineState"
import {SPINDLE_FORWARD} from "./lcnc"
it.each(["init first","status first","initially mirrored"])("disconnect, new run %s",async order=>{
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
  handleStatusMessage({type:"status",data:{spindle_speed:rpm,spindle_direction:rpm?SPINDLE_FORWARD:0},vis_epoch:epoch},performance.timeOrigin+performance.now(),1)
  showFrame(performance.now());await nextTick()
 }
 await setRun("1:1")
 const scope=effectScope()
 const {p,r}=scope.run(()=>{
  const p=usePreselections({run:computed(()=>viewerInit.value.lcnc_run),before:{rpm:1000},starts:computed(()=>({rpm:viewerInit.value.ini_config.default_spindle_speed}))})
  const r=useRpmPreselect({speed:computed(()=>st.value.spindle_speed??null),
    spinning:computed(()=>st.value.spindle_direction===SPINDLE_FORWARD),field:p.values.rpm,pending:p.pending.rpm,
    choose:v=>p.choose("rpm",v),mirror:v=>p.mirror("rpm",v)})
  return {p,r}
 })
 await update(1500)
 if(order!=="initially mirrored")r.set(800);await nextTick()
 const show=label=>note(order,label,statusFresh.value,st.value.spindle_speed,p.values.rpm.value,p.pending.rpm.value,sessionStorage.getItem(PRESELECT_KEY))
 show("before")
 connected.value=false;resetOnClose();resetBulkVersionsOnClose();await nextTick()
 connected.value=true;noteVisibility(true);epoch=noteVisibility(false)
 if(order==="status first")await update(0)
 await setRun("2:2")
 show("named")
 if(order!=="status first")await update(0)
 show("after stopped")
 scope.stop();resetOnClose();connected.value=false
})
```

## Vollständiges Protokoll

```text
["start","600 mm/min"]
["draft","300 mm/min"]
["before init","300 mm/min"]
["late","3000 mm/min","3000 mm/min",[{"cmd":"jog_incr","axis":0,"vel":50,"distance":0.1}]]
["late release","3000 mm/min"]
["start","600 mm/min"]
["draft","300 mm/min"]
["before init","600 mm/min"]
["late","3000 mm/min","3000 mm/min",[{"cmd":"jog_incr","axis":0,"vel":50,"distance":0.1}]]
["late release","3000 mm/min"]
["chosen",800,true,"{\"run\":\"1:1\",\"values\":{\"rpm\":800},\"pending\":[\"rpm\"]}"]
["restored",800,true,"{\"run\":\"1:1\",\"values\":{\"rpm\":800},\"pending\":[\"rpm\"]}"]
["after status",800,true,"{\"run\":\"1:1\",\"values\":{\"rpm\":800},\"pending\":[\"rpm\"]}"]
["restart",2400,false,"{\"run\":\"2:2\",\"values\":{},\"pending\":[]}"]
["restart speed",1600,false,"{\"run\":\"2:2\",\"values\":{\"rpm\":1600},\"pending\":[]}"]
["before null","{\"run\":\"1:1\",\"values\":{\"jogVel\":5},\"pending\":[]}"]
["in null","{\"run\":\"1:1\",\"values\":{\"jogVel\":5},\"pending\":[]}"]
["next named page",5]
["inch",{"x0":0.15,"x1":0.2,"y0":0,"y1":1},null]
["whole=false",0,["No matching files","Not every folder was searched — open one first"]]
["whole=false",1,["Not every folder was searched — open one first"]]
["whole=false",301,["1 more — add a word","Not every folder was searched — open one first"]]
["grip count",9,9]
["search","job","job"]
["open","draft","3000 mm/min",[{"cmd":"jog_cont","axis":0,"vel":50,"lease":1,"shown":41}]]
["open","cancel","300 mm/min",[{"cmd":"jog_cont","axis":0,"vel":50,"lease":1,"shown":41}]]
["open","clear","300 mm/min",[{"cmd":"jog_cont","axis":0,"vel":50,"lease":1,"shown":41}]]
["open","rest + new","300 mm/min",[{"cmd":"jog_cont","axis":0,"vel":50,"lease":1,"shown":41},{"cmd":"jog_lease_end","lease":1},{"cmd":"jog_cont","axis":0,"vel":5,"lease":2,"shown":42}]]
["blocked","draft","3000 mm/min",[]]
["blocked","cancel","300 mm/min",[]]
["blocked","clear","300 mm/min",[{"cmd":"jog_cont","axis":0,"vel":50,"lease":3,"shown":42}]]
["blocked","rest + new","300 mm/min",[{"cmd":"jog_cont","axis":0,"vel":50,"lease":3,"shown":42},{"cmd":"jog_lease_end","lease":3},{"cmd":"jog_cont","axis":0,"vel":5,"lease":4,"shown":42}]]
["neutral","draft","3000 mm/min",[]]
["neutral","cancel","300 mm/min",[]]
["neutral","clear","300 mm/min",[{"cmd":"jog_cont","axis":0,"vel":5,"lease":5,"shown":42}]]
["neutral","rest + new","300 mm/min",[{"cmd":"jog_cont","axis":0,"vel":5,"lease":5,"shown":42},{"cmd":"jog_lease_end","lease":5},{"cmd":"jog_cont","axis":0,"vel":5,"lease":6,"shown":42}]]
["committed","draft","3000 mm/min",[]]
["committed","cancel","300 mm/min",[]]
["committed","clear","300 mm/min",[{"cmd":"jog_cont","axis":0,"vel":5,"lease":7,"shown":42}]]
["committed","rest + new","300 mm/min",[{"cmd":"jog_cont","axis":0,"vel":5,"lease":7,"shown":42},{"cmd":"jog_lease_end","lease":7},{"cmd":"jog_cont","axis":0,"vel":5,"lease":8,"shown":42}]]
["unknown","draft","3000 mm/min",[]]
["unknown","cancel","300 mm/min",[]]
["unknown","clear","300 mm/min",[{"cmd":"jog_cont","axis":0,"vel":50,"lease":9,"shown":42}]]
["unknown","rest + new","300 mm/min",[{"cmd":"jog_cont","axis":0,"vel":50,"lease":9,"shown":42},{"cmd":"jog_lease_end","lease":9},{"cmd":"jog_cont","axis":0,"vel":5,"lease":10,"shown":42}]]
["taken before init",1200,false,"{\"run\":\"1:1\",\"values\":{\"rpm\":800},\"pending\":[\"rpm\"]}"]
["taken after init",800,true,"{\"run\":\"1:1\",\"values\":{\"rpm\":800},\"pending\":[\"rpm\"]}"]
["control before init",1200,true,"{\"run\":\"1:1\",\"values\":{\"rpm\":800},\"pending\":[\"rpm\"]}"]
["control after init",1200,true,"{\"run\":\"1:1\",\"values\":{\"rpm\":1200},\"pending\":[\"rpm\"]}"]
["turns before init",1300,false,"{\"run\":\"1:1\",\"values\":{\"rpm\":800},\"pending\":[\"rpm\"]}"]
["turns after init",800,true,"{\"run\":\"1:1\",\"values\":{\"rpm\":800},\"pending\":[\"rpm\"]}"]
["init first","before",true,1500,800,true,"{\"run\":\"1:1\",\"values\":{\"rpm\":800},\"pending\":[\"rpm\"]}"]
["init first","named",false,1500,1500,false,"{\"run\":\"2:2\",\"values\":{\"rpm\":1500},\"pending\":[]}"]
["init first","after stopped",true,0,1500,false,"{\"run\":\"2:2\",\"values\":{\"rpm\":1500},\"pending\":[]}"]
["status first","before",true,1500,800,true,"{\"run\":\"1:1\",\"values\":{\"rpm\":800},\"pending\":[\"rpm\"]}"]
["status first","named",true,0,2400,false,"{\"run\":\"2:2\",\"values\":{},\"pending\":[]}"]
["status first","after stopped",true,0,2400,false,"{\"run\":\"2:2\",\"values\":{},\"pending\":[]}"]
["initially mirrored","before",true,1500,1500,false,"{\"run\":\"1:1\",\"values\":{\"rpm\":1500},\"pending\":[]}"]
["initially mirrored","named",false,1500,1500,false,"{\"run\":\"2:2\",\"values\":{\"rpm\":1500},\"pending\":[]}"]
["initially mirrored","after stopped",true,0,1500,false,"{\"run\":\"2:2\",\"values\":{\"rpm\":1500},\"pending\":[]}"]
```
