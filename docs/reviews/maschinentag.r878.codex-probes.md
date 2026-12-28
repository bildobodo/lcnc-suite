# R878 · Gegenproben am Stand 07698b60 · 28. Dezember 2026

Geprüft in einer separaten Kopie von `07698b60befb99d5b5033df0d3dd1f6c0bfd511f` gegen `e249634d`. Der Produktcode blieb unverändert.

## Umfang und Grenzen

- 70 Tests in `preselections`, `fileRows`, `guideHeights`, `surfaceGrid`, `rpmPreselect`, `realTimeHolds` grün. 39 Gateway-Tests und 19 Untertests in `test_program_files.py`, `test_tool_files.py`, `test_run_start_wire.py` und `test_cycle_reads.py` grün. `git diff --check e249634d 07698b60` sauber.
- Die neun Beobachtungen unten liefen mit Node 22.24.0 und Vitest 4.1.8. Sie protokollieren den Iststand. Maßgeblich sind die Werte im Protokoll. Ein erfolgreicher Durchlauf belegt nur, dass die Proben bis zum Ende kamen.
- Vue rendert die Komponenten in einen kleinen Testbaum. Der Test stellt Zeigerereignisse, Größen, Tastaturbelegung, Freigaben, Dateilisten und die Eingabe des Suchtexts bereit. Die echte `RateRow` enthält den echten `MachineSlider`. Die Vorwahl und der Tastaturpfad teilen sich wie in `App.vue` dieselben Refs. `send` legt das Kommando in eine Liste. Kein Browserlauf, kein Merge-Gate, kein Maschinenzugriff. Die Jog-Werte bezeichnen die vom Client angeforderte Geschwindigkeit.

## Einordnung

1. Bei beiden Touch-Proben gilt zunächst die lokale Vorwahl 10 mm/s. Erst nach `viewer_init` ist Tastatur-Jog freigegeben. Vor der Pfeiltaste wurde Vue mit `nextTick` aktualisiert. Die Zahlen bei `late` sind Kopftext, `aria-valuetext` und Sendeliste. In der zweiten Probe fährt der Finger **vor** dem Einlesen auf den Ausgangswert zurück und bleibt unten. Der INI-Start bleibt 10 mm/s. Nur die Wiederherstellung aus dem Tab bringt 50 mm/s. In beiden Fällen zeigt erst der Abbruch 3.000 mm/min.
2. Für die Drehzahl beendet `scope.stop()` die alte Seite. Auf der neuen Seite trifft der Status nach der gespeicherten Vorwahl ein. Die gesonderte Neustartprobe wechselt den Lauf auf der offenen Seite und liefert dann eine Drehzahl. Die Werte hinter dem Namen sind Feld, `pending` und Tab-Speicher.
3. Bei `in null` wurde nach einem benannten Lauf ausdrücklich ein unbenannter gemeldet. Ein weiterer Aufruf mit der alten Kennung liest den im unbenannten Lauf gewählten Wert.
4. Für den Zollfall führt einmal die reine Funktion und einmal der neue rechte Seitengriff der gerenderten `GridPicture` zum selben Problem. Gezählt werden alle Elemente mit `data-grip` einschließlich der Fläche. Die Probe endet vor dem Loslassen.
5. Bei der Teilsuche ist mindestens eine Datei vorhanden. `y.ngc` passt nicht zum Wort `x`. Die Zahlen 0, 1 und 301 bezeichnen die passenden Dateien. Die letzte Probe hält das normale Öffnen desselben Ordners bis nach der Eingabe von `job` zurück.

## Protokoll

```text
["start","600 mm/min"]
["draft","300 mm/min"]
["before init","300 mm/min"]
["late","300 mm/min","300 mm/min",[{"cmd":"jog_incr","axis":0,"vel":50,"distance":0.1}]]
["cancel","3000 mm/min"]
["start","600 mm/min"]
["draft","300 mm/min"]
["before init","600 mm/min"]
["late","600 mm/min","600 mm/min",[{"cmd":"jog_incr","axis":0,"vel":50,"distance":0.1}]]
["cancel","3000 mm/min"]
["chosen",800,true,"{\"run\":\"1:1\",\"values\":{\"rpm\":800}}"]
["restored",800,false,"{\"run\":\"1:1\",\"values\":{\"rpm\":800}}"]
["after status",1500,false,"{\"run\":\"1:1\",\"values\":{\"rpm\":1500}}"]
["restart",2400,true,"{\"run\":\"2:2\",\"values\":{}}"]
["restart speed",2400,true,"{\"run\":\"2:2\",\"values\":{\"rpm\":2400}}"]
["before null","{\"run\":\"1:1\",\"values\":{\"jogVel\":5}}"]
["in null","{\"run\":\"1:1\",\"values\":{\"jogVel\":20}}"]
["next named page",20]
["inch",{"x0":0.15,"x1":0.15,"y0":0,"y1":1},"X Max must be above X Min"]
["whole=false",0,["No matching files"]]
["whole=false",1,["Not every folder was searched — open one first"]]
["whole=false",301,["1 more — add a word"]]
["grip count",9,0]
["search","job",""]
```

## Wiederholen

In einer Testkopie mit den Abhängigkeiten des Kopfes unter `lcnc-webui/` die zwei folgenden Blöcke als `r878.config.ts` und `src/r878.test.ts` ablegen. Die Konfiguration kompiliert die Vue-Dateien für den Node-Test. Dann dort ausführen.

```sh
: > probe.log
node node_modules/vitest/vitest.mjs run --config r878.config.ts --maxWorkers=1 src/r878.test.ts
cat probe.log
```

### r878.config.ts

```ts
import {stripTypeScriptTypes} from 'node:module'
import {parse,compileScript} from '@vue/compiler-sfc'
export default {plugins:[{name:'sfc',enforce:'pre',transform(code,id) {
 if (id.endsWith('.vue')) return {code:stripTypeScriptTypes(compileScript(parse(code,{filename:id}).descriptor,{id:"r878",inlineTemplate:true}).content), map:null}
}}], test:{environment:'node'}}
```

### src/r878.test.ts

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
  const k=useKeyboardShortcuts({...p.values,angularJogVel:ref(10),axes:computed(()=>init.value?["X","Y","Z"]:[]),permissions:computed(()=>({jog:!!init.value})),modalOpen:ref(false),jogAxisRefusal:()=>null,send:c=>sent.push(c)})
  k.keyboardConfig.value={...k.keyboardConfig.value,jogEnabled:true,mapping:{"jog_x+":"ArrowRight"}}
  return ()=>h(RateRow,{label:"Jog",name:"jog speed",kind:"jog",gate:"jogSpeed",modelValue:p.values.jogVel.value,
    format:v=>Math.round(60*v)+" mm/min",resetValue:10,resetText:"600",resetLabel:"Reset",min:0.1,max:50,step:0.1,pressStep:3,onCommit:v=>p.choose("jogVel",v)})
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
 inp.props.onPointercancel(point)
 await nextTick()
 note("cancel",shown())
 app.unmount()
})
function page(){
 const scope=effectScope()
 return scope.run(()=>{
  const spin=ref(false),speed=ref(null),run=ref("1:1")
  const p=usePreselections({run,before:{rpm:1000},starts:ref({rpm:2400})})
  const r=useRpmPreselect({speed,spinning:spin,field:p.values.rpm,written:()=>p.chosen("rpm")})
  const status=async rpm=>{spin.value=true; speed.value=rpm;await nextTick()}
  const show=id=>note(id,p.values.rpm.value,r.pending.value,sessionStorage.getItem(PRESELECT_KEY))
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
```
