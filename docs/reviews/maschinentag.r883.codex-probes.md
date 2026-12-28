# R883 · Einheitenwechsel bei gehaltenem Jog-Regler · 28. Dezember 2026

Kopf `89b354ea9422e27006e6b33de9dac8e13f1e470e`, Basis `e249634d`. Getrennte Testkopie, Vitest 4.1.8. Die Proben beobachten die Seite, den Tab-Speicher und den ausgehenden Befehl. Kein Maschinenzugriff.

## Nachprüfung von R882

- 264 bestehende Tests in 14 Dateien grün, einschließlich der beiden Modelle mit `VITE_ORDERS=6`. Der alte Ausschluss über `unknown` ist entfallen. Die Annahmen zu Neustart, letzter Drehzahl und neuer Seite stimmen mit der beschriebenen Regel überein.
- Alle sechs [Einheitenproben aus R882](maschinentag.r882.codex-probes.md) sind mit `unit, lengths: ["jogVel","jogIncrement"]` grün. Während der Trennung und nach Wiederverbindung vor der Kennung eingegebene Werte fallen beim Wechsel zu 2:2 auf dessen Startwerte zurück. Das gilt auch bei gleicher Einheit. Kommt 1:1 wieder, bleiben 30 mm/min und 0,1 mm. Die nach der neuen Kennung eingegebenen Werte bleiben ebenfalls erhalten.
- Die 35 früheren Beobachtungen, die 14 Verbindungsfolgen und die sechs gezielten Fälle zu [MT-I406](maschinentag.r881.codex-probes.md) wiederholt. Die ersten 99 Protokollzeilen sind gegenüber R881 unverändert. Die neue Verbindung behält auch nach dem Stopp die vor der Kennung gemeldeten 1.600 U/min in beiden Richtungen. Die alte offene 800 blockiert sie beim Neustart nicht.

## MT-I408 · Der Entwurf überlebt den Einheitenwechsel bei gleichem Zahlenwert

Auf der Seite mit Lauf 1:1 beträgt das übernommene Tempo 0,6 mm/s. Während der Trennung mit Touch von 36 auf 96 mm/min ziehen und halten. Mit dem nächsten `viewer_init` gilt für Lauf 2:2 die native Einheit Zoll, Starttempo 0,6 in/s. Nach dem Vue-Update den Finger ohne eine weitere Bewegung lösen. Erst danach wählt die Probe einen Schritt von 0,01 und drückt bei nachgebildeter Freigabe einmal `ArrowRight`.

| Zustand | Stand am Kopf | Kontrolllauf |
|---|---|---|
| Beim Ziehen | 96 mm/min | 96 mm/min |
| Nach der neuen Kennung, Finger unten | 96 in/min, Entwurf 1,6 | 36 in/min, kein Entwurf |
| Nach dem Lösen | 1,6 für 2:2 gespeichert | Startwert 0,6, keine Wahl gespeichert |
| Nächster X-Schritt | `vel: 1.6` | `vel: 0.6` |

Erst der Tastendruck erzeugt einen Jog. Die neue Einheit steht schon vor dem Loslassen richtig am Regler. Die Zahl stammt aus der früheren Bewegung in Millimetern. Der Fehler bleibt nach der Kennung und nach Freigabe des Reglers bestehen.

### Kontrollen

Am Kopf scheitern fünf der zehn Folgen. In `equal` sind beide Startwerte numerisch gleich. In `picked` ist der alte Startwert 1,0 und der übernommene Wert 0,6 gleich dem neuen Startwert. In `early` beginnt die Geste erst nach dem Wiederverbinden. In `unnamed` kommt die neue Einheit ohne Laufkennung, der Wert wirkt lokal. In `cancel` bleibt der Entwurf bis zum nachfolgenden Abbruch sichtbar, danach ist das Tempo korrekt. In allen fünf Fällen verletzt bereits der Entwurf nach dem Wechsel die Erwartung.

Ein anderer Startwert (`changed`, 0,2), Loslassen vor dem Wechsel (`released`) und ein Druck ohne Bewegung (`no-move`) ergeben die jeweiligen Startwerte. `same-run` und `same-unit` ohne Einheitenwechsel sind reine Beobachtungen. Sie zeigen bei unverändertem Grundwert in beiden Läufen 96 mm/min nach dem Lösen. Der Kontrolllauf ergänzt nur für den linearen Jog die Einheit als weiteren Auslöser von `cancel()`. Alle zehn Folgen sind dann grün.

### Protokoll des Falls `equal`

Zuerst der Kopf, dann die Kontrolle. Jeweils Anzeige, übernommener Zahlenwert, Entwurf und Speicher bei den drei Aufnahmen, anschließend die aufgezeichneten Befehle.

```text
["equal",[["96 mm/min",0.6,1.6,{"run":"1:1","values":{},"pending":[]}],["96 in/min",0.6,1.6,{"run":"2:2","values":{},"pending":[]}],["96 in/min",1.6,null,{"run":"2:2","values":{"jogVel":1.6},"pending":[]}]],[{"cmd":"jog_incr","axis":0,"vel":1.6,"distance":0.01}]]
["equal",[["96 mm/min",0.6,1.6,{"run":"1:1","values":{},"pending":[]}],["36 in/min",0.6,null,{"run":"2:2","values":{},"pending":[]}],["36 in/min",0.6,null,{"run":"2:2","values":{},"pending":[]}]],[{"cmd":"jog_incr","axis":0,"vel":0.6,"distance":0.01}]]
```

### Wiederholung

In einer Testkopie unter `lcnc-webui` den Test als `src/r883.test.ts` speichern. Der kleine Renderer verwendet `SpeedsStrip`, `RateRow`, `MachineSlider`, `usePreselections` und die Tastatur aus dem geprüften Stand. Die Verbindung, die INI-Werte, die Verdrahtung aus App, Freigabe, Touch-Ereignisse und Layout sind nachgebildet. Der Kontrolllauf ändert nur beim Laden im Test die zwei Komponenten. Für den ersten Lauf die [Konfiguration aus R879](maschinentag.r879.codex-probes.md#L43) nehmen, für den zweiten die unten stehende Variante.

```sh
: > probe.log
node node_modules/vitest/vitest.mjs run --config r879.config.ts --maxWorkers=1 src/r883.test.ts
cp probe.log actual-883.log
: > probe.log
node node_modules/vitest/vitest.mjs run --config r883control.config.ts --maxWorkers=1 src/r883.test.ts
```

#### src/r883.test.ts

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
const el=(tag)=>({tag,closest:()=>null,querySelectorAll:()=>[],style:{},getBoundingClientRect:()=>({left:0,top:0,width:496,height:167}),props:{},children:[],addEventListener:noop,removeEventListener:noop,setPointerCapture:noop,hasPointerCapture:()=>true})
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

import SpeedsStrip from "./SpeedsStrip.vue"
it.each(["equal","picked","early","changed","same-run","same-unit","unnamed","released","no-move","cancel"])("held %s",async mode=>{
 sessionStorage.clear()
 const connected=ref(true),unit=ref("mm"),run=ref("1:1"),base=ref(mode==="picked"?1:0.6),seq=ref(1),draft=ref(null),sent=[]
 let p
 const {app,root}=mount(()=>{
   p=usePreselections({connected,unit,lengths:["jogVel","jogIncrement"],run,
     before:{jogVel:10,angularJogVel:10,jogIncrement:0,rpm:1000},
     starts:computed(()=>{void seq.value;return {jogVel:base.value,angularJogVel:10,jogIncrement:0,rpm:2400}})})
   const k=useKeyboardShortcuts({...p.values,jogVel:computed(()=>draft.value??p.values.jogVel.value),
     axes:ref(["X","Y","Z"]),permissions:computed(()=>({jog:connected.value})),modalOpen:ref(false),jogAxisRefusal:()=>null,send:c=>sent.push(c)})
   k.keyboardConfig.value={...k.keyboardConfig.value,jogEnabled:true,mapping:{"jog_x+":"ArrowRight"}}
   return ()=>h(SpeedsStrip,{
     axes:["X","Y","Z"],linearUnit:unit.value,jogVel:p.values.jogVel.value,defaultJogVel:base.value,minJogVel:0.1,maxJogVel:unit.value==="mm"?10:2,
     angularJogVel:10,defaultAngularJogVel:10,minAngularJogVel:0.1,maxAngularJogVel:50,
     feed:100,spindle:100,rapid:100,feedPending:false,spindlePending:false,rapidPending:false,feedOvrEnabled:true,
     spindleOvrEnabled:true,rapidOvrAvailable:true,feedOvrReason:"",spindleOvrReason:"",rapidOvrReason:"",
     maxFeedOverride:150,minSpindleOverride:0,maxSpindleOverride:200,
     "onUpdate:jogVel":v=>p.choose("jogVel",v),onJogDraft:(which,v)=>{if(which==="linear")draft.value=v}
   })
 })
 const trace=[]
 const capture=()=>trace.push([flat(root).find(e=>String(e.props.class).includes("rateValue")).text,
   p.values.jogVel.value,draft.value,JSON.parse(sessionStorage.getItem(PRESELECT_KEY)??"null")])
 if(mode==="picked"){p.choose("jogVel",0.6);await nextTick()}
 connected.value=false;await nextTick()
 if(mode==="early"){connected.value=true;await nextTick()}
 const slider=flat(root).find(e=>e.tag==="input"&&e.props["data-control"]==="jogSpeed")
 const touch={pointerId:1,pointerType:"touch",clientX:100}
 slider.props.onPointerdown(touch)
 if(mode!=="no-move")slider.props.onPointermove({...touch,clientX:121})
 await nextTick();capture()
 if(mode==="released"){slider.props.onPointerup({...touch,clientX:121,type:"pointerup"});await nextTick()}
 connected.value=true
 if(mode!=="same-run"&&mode!=="same-unit")unit.value="in"
 base.value=mode==="changed"?0.2:0.6
 if(mode!=="same-run")run.value=mode==="unnamed"?null:"2:2"
 seq.value++;await nextTick();capture()
 if(mode==="cancel")slider.props.onPointercancel({...touch,clientX:121,type:"pointercancel"})
 slider.props.onPointerup({...touch,clientX:mode==="no-move"?100:121,type:"pointerup"});await nextTick();capture()
 p.choose("jogIncrement",0.01);await nextTick()
 events.keydown({key:"ArrowRight",code:"ArrowRight",preventDefault:noop})
 note(mode,trace,sent)
 app.unmount()
 if(unit.value==="in"){
  expect.soft(trace[1][2]).toBeNull()
  expect.soft(trace[2][1]).toBe(base.value)
  expect.soft(sent[0]?.vel).toBe(base.value)
 }
})
```

#### r883control.config.ts

```ts
import {stripTypeScriptTypes} from 'node:module'
import {parse,compileScript} from '@vue/compiler-sfc'
export default {plugins:[{name:'sfc',enforce:'pre',transform(code,id) {
 if (id.endsWith('/SpeedsStrip.vue')) code=code.replace(':modelValue="jogVel"',':jogUnit="linearUnit" :modelValue="jogVel"')
 if (id.endsWith('/RateRow.vue')) code=code.replace('kind: "jog" | "override";','kind: "jog" | "override"; jogUnit?: string;').replace('watch(() => props.modelValue,','watch([() => props.modelValue,() => props.jogUnit],')
 if (id.endsWith('.vue')) return {code:stripTypeScriptTypes(compileScript(parse(code,{filename:id}).descriptor,{id:"r878",inlineTemplate:true}).content), map:null}
}}], test:{environment:'node'}}
```
