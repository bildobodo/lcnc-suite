# R884 · Gehaltene Jog-Regler · 28. Dezember 2026

Kopf `43d38123200e1e91d93c76fd137c1ee7d06dba4a` gegen `e249634d`, Vergleich mit `89b354ea`. Lokale Testkopien, Vitest 4.1.8. Kein eigener Browserlauf, kein Maschinenzugriff.

## MT-I408

Alle zehn [Folgen aus R883](maschinentag.r883.codex-probes.md) bestehen am Kopf. Für den Anschluss an App kam in den Props von `SpeedsStrip` nur `run:run.value` hinzu. Der Fall `equal` zeigt den Entwurf vor dem Wechsel, nach der Kennung und nach dem Loslassen. Zuletzt steht der angeforderte X-Schritt. Bei einem neuen Lauf mit derselben Einheit (`same-unit`) wird der Entwurf ebenfalls verworfen. Bei erneuter Meldung desselben Laufs mit gleicher Einheit (`same-run`) bleibt er erhalten.

```text
["equal",[["96 mm/min",0.6,1.6,{"run":"1:1","values":{},"pending":[]}],["36 in/min",0.6,null,{"run":"2:2","values":{},"pending":[]}],["36 in/min",0.6,null,{"run":"2:2","values":{},"pending":[]}]],[{"cmd":"jog_incr","axis":0,"vel":0.6,"distance":0.01}]]
```

Die sechs [Folgen aus R882](maschinentag.r882.codex-probes.md) für bereits übernommene Werte liefern dasselbe Protokoll wie in R883. Die 264 bestehenden Tests aus 14 Dateien sind grün, einschließlich der beiden Modellläufe mit `VITE_ORDERS=6`.

## Was beendet die Geste?

Jeweils Touch, Maus und Stift auf den beiden Jog-Reglern sowie den Overrides für Vorschub, Spindel und Eilgang. Freigaben und Zahlenwerte bleiben gleich. Nach einem ersten Ausschlag ändert die Probe die übergebenen Maschinendaten. Sie prüft den Entwurf nach dem Vue-Update und bewegt den Zeiger vor dem Loslassen noch einmal. Nach dem Abbruch darf weder ein weiterer Entwurf noch eine Übergabe folgen. Bei unveränderter Grundlage und bei den Overrides muss genau eine Übergabe folgen.

| Übergang | Jog-Regler am Kopf | Fehler am Kopf | Fehler an R883 | Fehler nur mit Laufkennung |
|---|---|---:|---:|---:|
| Gleicher Lauf, gleiche Einheit | weiter | 0 | 0 | 0 |
| Neuer Lauf, gleiche Einheit | Abbruch | 0 | 6 | 0 |
| Gleiche Kennung, andere Einheit | Abbruch | 0 | 6 | 6 |
| Neuer Lauf und andere Einheit | Abbruch | 0 | 6 | 0 |
| Beide Kennungen fehlen, andere Einheit | Abbruch | 0 | 6 | 6 |
| Kennung fällt weg, gleiche Einheit | Abbruch | 0 | 6 | 0 |
| Erste Kennung, gleiche Einheit | Abbruch | 0 | 6 | 0 |
| **Gesamt aus 105 Fällen** | | **0** | **36** | **12** |

Bei den Overrides trat in keinem Lauf ein Fehler auf. Die letzte Spalte ist eine Gegenprobe. Nur beim Laden des Tests nimmt sie die Einheit aus `basis`. Die beiden Fälle mit isoliertem Einheitenwechsel prüfen genau diesen Anteil. Der Fall unveränderter Kennung mit anderer Einheit prüft die Komponente mit gezielt variierten Props. Der Fall ohne beide Kennungen kommt ohne eine Änderung der INI eines bekannten Laufs aus.

## Wiederholung

In einer separaten Kopie unter `lcnc-webui` mit installierten Abhängigkeiten die beiden folgenden Dateien anlegen. Der kleine Renderer ersetzt die Elemente, Maße, Zeigerereignisse, Berechtigungen und Teile der Umgebung. `SpeedsStrip`, `RateRow`, `MachineSlider` und die Übernahme der Entwürfe durch die Zeile stammen vom geprüften Stand. Die Probe prüft das Verhalten der Vue-Komponenten ohne eine echte Browseroberfläche. Für die Gegenprobe die zusätzliche Zeile aus dem letzten Block vor der allgemeinen Vue-Umwandlung einfügen.

```sh
node node_modules/vitest/vitest.mjs run --config r879.config.ts --maxWorkers=1 src/matrix884.test.ts
```

### r879.config.ts

```ts
import {stripTypeScriptTypes} from 'node:module'
import {parse,compileScript} from '@vue/compiler-sfc'
export default {plugins:[{name:'sfc',enforce:'pre',transform(code,id) {
 if (id.endsWith('.vue')) return {code:stripTypeScriptTypes(compileScript(parse(code,{filename:id}).descriptor,{id:"r878",inlineTemplate:true}).content), map:null}
}}], test:{environment:'node'}}
```

### src/matrix884.test.ts

```ts
import "./testGlobals";
import { expect, it, vi } from "vitest";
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
const el=(tag)=>({tag,focus:noop,closest:()=>null,querySelectorAll:()=>[],style:{},getBoundingClientRect:()=>({left:0,top:0,width:496,height:167}),props:{},children:[],addEventListener:noop,removeEventListener:noop,setPointerCapture:noop,hasPointerCapture:()=>true})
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
 app.provide(PERMISSIONS_KEY,ref({always:true,jog:true,override:true}))
 app.provide(PERMISSION_REASONS_KEY,ref({}))
 app.mount(root)
 return {root,app}
}

import SpeedsStrip from "./SpeedsStrip.vue"
const rows=["linear","rotary","feed","spindle","rapid"]
const cases=[
 ["same","1:1","1:1","mm"],["run","1:1","2:2","mm"],
 ["unit","1:1","1:1","in"],["both","1:1","2:2","in"],
 ["unnamed",null,null,"in"],["lost","1:1",null,"mm"],["first",null,"2:2","mm"]
]
for(const pointerType of ["touch","mouse","pen"]) for(const [which,from,to,u] of cases)
for(const [i,row] of rows.entries()) it([pointerType,which,row].join(" "),async()=>{
 const machine=ref({run:from,linearUnit:"mm"}), drafts=[], commits=[]
 const {app,root}=mount(()=>()=>h(SpeedsStrip,{
   ...machine.value,axes:["X","Y","Z","A"],jogVel:10,defaultJogVel:10,minJogVel:0.1,maxJogVel:100,
   angularJogVel:10,defaultAngularJogVel:10,minAngularJogVel:0.1,maxAngularJogVel:100,
   feed:100,spindle:100,rapid:75,feedPending:false,spindlePending:false,rapidPending:false,
   feedOvrEnabled:true,spindleOvrEnabled:true,rapidOvrAvailable:true,feedOvrReason:"",spindleOvrReason:"",rapidOvrReason:"",
   maxFeedOverride:150,minSpindleOverride:0,maxSpindleOverride:200,
   onJogDraft:(k,v)=>drafts.push([k,v]),onOverride:(k,v)=>commits.push([k,v]),
   "onUpdate:jogVel":v=>commits.push(["linear",v]),"onUpdate:angularJogVel":v=>commits.push(["rotary",v])
 }))
 try {
  await nextTick()
  const slider=flat(root).filter(e=>e.tag==="input"&&e.props.type==="range")[i]
  const shown=()=>flat(root).filter(e=>String(e.props.class).includes("rateValue"))[i].text
  const press={pointerType,pointerId:1,button:0,buttons:1,clientX:20,preventDefault:noop}
  const initial=shown()
  slider.props.onPointerdown(press)
  slider.props.onPointermove({...press,clientX:100})
  await nextTick()
  const moving=shown()
  expect(moving).not.toBe(initial)
  machine.value={run:to,linearUnit:u}
  await nextTick()
  const stop=i<2&&which!=="same"
  if(stop){
   expect(drafts.at(-1)).toEqual([row,null])
   expect(shown()).toBe("600 "+(i===0?u:"°")+"/min")
  }else expect(shown()).toBe(moving)
  const n=drafts.length
  slider.props.onPointermove({...press,clientX:165})
  slider.props.onPointerup({...press,type:"pointerup",buttons:0,clientX:165})
  await nextTick()
  if(stop)expect(drafts).toHaveLength(n)
  expect(commits.map(c=>c[0])).toEqual(stop?[]:[row])
  if(i<2)expect(drafts.at(-1)).toEqual([row,null])
 }finally{app.unmount()}
})
```

### Gegenprobe nur mit Laufkennung

```ts
 if (id.endsWith('/SpeedsStrip.vue')) code=code.replace('${props.run} ${props.linearUnit}', '${props.run}')
```
