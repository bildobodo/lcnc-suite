# R882 · Vorwahl bei einem Wechsel der Maschinenmaße · 28. Dezember 2026

Geprüft an `12806e4ed5d4856fcb351812368ba70a38c723d3` gegen `e249634d`, Vergleichslauf an `a15df1d6`. Getrennte Testkopien mit Vitest 4.1.8. Die Gegenprobe beobachtet den Befehl am Ausgang der Seite. Kein Befehl ging an eine Maschine.

## MT-I406 und Reihenfolgen

- 262 bestehende Tests aus 14 Dateien grün. Die sechs Zusatzfälle aus [R881](maschinentag.r881.codex-probes.md) bestehen jetzt alle. Bei bekanntem altem Lauf bleibt die letzte 1.600 in der Vorwahl, auch wenn die neue Kennung nach dem Stillstand kommt.
- Alle 35 früheren Beobachtungen und die 14 Verbindungsfolgen mit dem Statusspeicher wiederholt. Beim Anschluss an die neue API verwende ich `connected` für die Vorwahlen, `fresh` für die Drehzahl, `choose(k, v, open)` und `turnsAt(k, v)`. Die ersten 99 Protokollzeilen stimmen mit R881 überein. Vier spätere Fälle wechseln von 2.400 auf 1.600 (beide Richtungen, mit und ohne alte Wahl). Bei unbenannter erster Verbindung verschwindet auch deren offene 800 mit ihr. Die neue Verbindung behält 1.600.
- `VITE_ORDERS=6` auf dem Original und zusätzlich auf der folgenden Variante, beide grün. Der Unterschied betrifft die Zeit **nach** einer unbenannt geschlossenen Verbindung in einem dem Tab noch unbekannten Lauf. Wenn der Tab diesen Lauf noch nie kannte, verwirft die Variante die Wahl der beendeten Verbindung. Sobald eine Kennung da ist, prüft sie wieder. Die Regel für eine Eingabe bei geschlossener Verbindung bleibt erhalten.

```diff
-      if (open && !named && run !== knows) unknown = true;
+      if (open && !named && run !== knows) choice = null;
-      if (!named || unknown) continue;
+      if (!named) continue;
```

Gezählt über die sechs erzeugten Schritte jeder Folge, ohne die feste Einleitung. Ein Vergleich zählt jedes Erreichen der Sollprüfung in `preselectionOrders.test.ts:68–69`. Die zusätzlichen Vergleiche sind die Stellen mit `named && unknown` im Original.

| Ausgangslage | Folgen erzeugt | Ende vorzeitig bei Reload (Z. 60) | Vergleiche im Original | Zusätzliche Vergleiche |
|---|---:|---:|---:|---:|
| Neue Seite | 531.441 | 230.452 | 491.269 | 24.327 |
| Benannter Lauf mit 1.500 | 531.441 | 142.572 | 1.237.575 | 2.565 |

Das sind Grenzen der Aussage zur Abdeckung. Beispiel auf neuer Seite mit `turns 800, close, name, set 900, turns 1300, name`. Auch die ausdrücklich gewählte 900 nach der ersten Kennung prüft das Original hier nicht mehr. Neuladen ohne Kennung bleibt in beiden Läufen ausgenommen.

## MT-I407 · Eingaben mit der bisherigen Längeneinheit

Lauf 1:1 hat `linear_units=mm`. Auf der noch offenen Seite wird per Pfeiltaste am Regler von 36 auf 30 mm/min gestellt und der Schritt 0,1 mm gewählt. Lauf 2:2 hat in den beiden Fehlerfällen `linear_units=in`, ein Starttempo von 0,2 in/s und die Standardliste. Die Liste enthält die Zahl 0,1 in beiden Systemen. Das ist ein Wechsel der nativen INI-Einheit beim Neustart. G20/G21 bleiben unberührt.

| Zeitpunkt der Wahl | Stand an `12806e4e` nach der Kennung | Vergleich an `a15df1d6` |
|---|---|---|
| `same-run`, getrennt, 1:1 kommt zurück | 30 mm/min, 0,1 mm | ebenso |
| `unchanged`, getrennt, 2:2 ebenfalls mm | 30 mm/min, 0,1 mm | 36 mm/min, Cont |
| `before`, vor der Trennung | 12 in/min, Cont | ebenso |
| `gap`, in der Trennung | **30 in/min, 0,1 in** | 12 in/min, Cont |
| `early`, wieder verbunden, vor der Kennung | **30 in/min, 0,1 in** | 12 in/min, Cont |
| `after`, ausdrücklich in Zoll gewählt | 18 in/min, 0,1 in | ebenso |

In den beiden hervorgehobenen Fällen hat der Bediener 0,1 mm bei 30 mm/min gewählt. Nach dem Wechsel entsprechen die gespeicherten Zahlen 2,54 mm bei 762 mm/min. Die Anzeige gibt die neue Einheit richtig wieder. Nur bei einem Schritt größer null drückt die Probe anschließend mit nachgebildeter Jog-Freigabe `ArrowRight`. Bei Cont bleibt die Taste unberührt. Es gibt keinen automatischen Start.

### Wiederholung

In einer Testkopie von `lcnc-webui` mit Abhängigkeiten und der [Konfiguration aus R879](maschinentag.r879.codex-probes.md#L43) den folgenden Block als `src/r882.test.ts` speichern. Ausführen mit `node node_modules/vitest/vitest.mjs run --config r879.config.ts --maxWorkers=1 src/r882.test.ts`. Für den Vergleich am Vorgänger nur im Aufruf von `usePreselections` das Argument `connected` durch `fresh` ersetzen.

Der kleine Vue-Renderer übernimmt `RateRow`, `MachineSlider`, `JogStrip`, `usePreselections` und die Tastatur aus dem jeweiligen Stand. Die Eingabe der Schrittwahl erfolgt über das nachgebildete Auswahlfeld. Die Verkabelung aus App, die Verbindungsereignisse, die INI-Werte und die Freigabe sind nachgebildet. Die beiden Fehlerfälle haben explizite Prüfungen gegen die unveränderten Zahlen in Zoll. Für die vier Kontrollfälle sind die protokollierten Werte maßgeblich.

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

import JogStrip from "./JogStrip.vue"
vi.mock("./ChoiceGroup.vue",()=>({default:{render:()=>null}}))
vi.mock("./HelpIcon.vue",()=>({default:{render:()=>null}}))
vi.mock("./MachineSelect.vue",()=>({default:{props:["modelValue"],emits:["update:modelValue"],render(){return h("steps",{modelValue:this.modelValue,choose:v=>this.$emit("update:modelValue",v)},this.$slots.default?.())}}}))
it.each(["same-run","unchanged","before","gap","early","after"])("unit change %s", async when=>{
 sessionStorage.clear()
 const connected=ref(true),fresh=ref(true),generation=ref(0),unit=ref("mm"),run=ref("1:1"),sent=[]
 let select
 const {app,root}=mount(()=>{
  const p=usePreselections({connected,run,before:{jogVel:10,jogIncrement:0},starts:computed(()=>{void generation.value; return {jogVel:unit.value==="in"?0.2:0.6,jogIncrement:0}})})
  select=v=>p.choose("jogVel",v)
  const k=useKeyboardShortcuts({...p.values,angularJogVel:ref(10),axes:ref(["X","Y","Z"]),permissions:computed(()=>({jog:connected.value})),modalOpen:ref(false),jogAxisRefusal:()=>null,send:c=>sent.push(c)})
  k.keyboardConfig.value={...k.keyboardConfig.value,jogEnabled:true,mapping:{"jog_x+":"ArrowRight"}}
  return ()=>h("surface",{},[
    h(RateRow,{label:"Jog",name:"jog speed",kind:"jog",gate:"jogSpeed",modelValue:p.values.jogVel.value,
     format:v=>Math.round(60*v)+" "+unit.value+"/min",resetValue:0.6,resetText:"36",resetLabel:"Reset",min:0.1,max:unit.value==="in"?2:10,step:0.1,pressStep:0.1,onCommit:select}),
    h(JogStrip,{modeAct:noop,frameAct:noop,axes:["X","Y","Z"],angularJogVel:10,linearUnit:unit.value,jogVel:p.values.jogVel.value,
     jogIncrement:p.values.jogIncrement.value,iniIncrements:null,jogDisabled:!connected.value,taskMode:1,controllerError:null,
     "onUpdate:jogIncrement":v=>p.choose("jogIncrement",v)})])
 })
 const steps=()=>flat(root).find(e=>e.tag==="steps")
 const snapshot=()=>[flat(root).find(e=>String(e.props.class).includes("rateValue")).text,
   flat(root).find(e=>e.text?.startsWith("Step ("))?.text,steps().props.modelValue,flat(steps()).filter(e=>e.tag==="option").map(e=>e.props.value)]
 if(when!=="before"){connected.value=fresh.value=false;await nextTick()}
 if(when==="early"){connected.value=true;await nextTick()}
 if(when==="after"){unit.value="in";run.value="2:2";connected.value=true;await nextTick()}
 const slider=flat(root).find(e=>e.tag==="input" && e.props.type==="range")
 slider.props.onKeydown({key:when==="after"?"ArrowRight":"ArrowLeft",preventDefault:noop})
 await nextTick()
 steps().props.choose(0.1);await nextTick()
 const before=snapshot()
 if(when==="before"){connected.value=false;await nextTick()}
 connected.value=true
 if(when!=="unchanged"&&when!=="same-run")unit.value="in"
 if(when!=="same-run")run.value="2:2"
 generation.value++;fresh.value=true;await nextTick()
 if(steps().props.modelValue>0)events.keydown({key:"ArrowRight",code:"ArrowRight",preventDefault:noop})
 note(when,before,snapshot(),sent,sessionStorage.getItem(PRESELECT_KEY))
 const [shown,stepUnit,increment]=snapshot()
 app.unmount()
 if(when==="gap"||when==="early"){
  expect(stepUnit).toBe("Step (in)")
  expect.soft(shown).not.toBe("30 in/min")
  expect.soft(increment).not.toBe(0.1)
 }
})
```

### Protokoll an `12806e4e`

Je Fall stehen die Anzeigen bei der Wahl und nach der Kennung mit Schritt und angebotener Liste, dann der Befehlsausgang und der Tab-Speicher.

```text
["same-run",["30 mm/min","Step (mm)",0.1,[0,0.001,0.01,0.1,1]],["30 mm/min","Step (mm)",0.1,[0,0.001,0.01,0.1,1]],[{"cmd":"jog_incr","axis":0,"vel":0.5,"distance":0.1}],"{\"run\":\"1:1\",\"values\":{\"jogVel\":0.5,\"jogIncrement\":0.1},\"pending\":[]}"]
["unchanged",["30 mm/min","Step (mm)",0.1,[0,0.001,0.01,0.1,1]],["30 mm/min","Step (mm)",0.1,[0,0.001,0.01,0.1,1]],[{"cmd":"jog_incr","axis":0,"vel":0.5,"distance":0.1}],"{\"run\":\"2:2\",\"values\":{\"jogVel\":0.5,\"jogIncrement\":0.1},\"pending\":[]}"]
["before",["30 mm/min","Step (mm)",0.1,[0,0.001,0.01,0.1,1]],["12 in/min","Step (in)",0,[0,0.0001,0.001,0.01,0.1]],[],"{\"run\":\"2:2\",\"values\":{},\"pending\":[]}"]
["gap",["30 mm/min","Step (mm)",0.1,[0,0.001,0.01,0.1,1]],["30 in/min","Step (in)",0.1,[0,0.0001,0.001,0.01,0.1]],[{"cmd":"jog_incr","axis":0,"vel":0.5,"distance":0.1}],"{\"run\":\"2:2\",\"values\":{\"jogVel\":0.5,\"jogIncrement\":0.1},\"pending\":[]}"]
["early",["30 mm/min","Step (mm)",0.1,[0,0.001,0.01,0.1,1]],["30 in/min","Step (in)",0.1,[0,0.0001,0.001,0.01,0.1]],[{"cmd":"jog_incr","axis":0,"vel":0.5,"distance":0.1}],"{\"run\":\"2:2\",\"values\":{\"jogVel\":0.5,\"jogIncrement\":0.1},\"pending\":[]}"]
["after",["18 in/min","Step (in)",0.1,[0,0.0001,0.001,0.01,0.1]],["18 in/min","Step (in)",0.1,[0,0.0001,0.001,0.01,0.1]],[{"cmd":"jog_incr","axis":0,"vel":0.3,"distance":0.1}],"{\"run\":\"2:2\",\"values\":{\"jogVel\":0.3,\"jogIncrement\":0.1},\"pending\":[]}"]
```
