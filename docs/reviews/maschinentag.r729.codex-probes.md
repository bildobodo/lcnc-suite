# R729 · Gegenproben · Codex · 20. Dezember 2026

## Speeds an `6433d7da`

Arbeitsverzeichnis `~/lcnc-suite-f729/lcnc-webui`. Das Rundengate
`~/gate-tmp/rg-speeds3.json` meldet PASS an `525bf4a8`.
Am angefragten Kopf habe ich die folgenden fünf Testdateien ausgeführt.
Alle 66 Tests bestanden.

```sh
node_modules/.bin/vitest run --configLoader runner --no-cache --maxWorkers 1 \
  src/sliderGesture.test.ts src/pendingRate.test.ts src/overrideRate.test.ts \
  src/viewer/toolOffsetState.test.ts src/inputSession.test.ts
```

### MT-I185 Rest, MT-I187, MT-I188 und Q729-5

Lokales Chromium unter der Projektsperre. Keine Netzwerkabrufe,
keine Maschine. Wie in R728 laufen die Vue-Komponenten im Speicher.
Die generelle Freigabe ist offen, Erklärung und Telemetrie sind ersetzt.
Die Zeile hat den echten `disabled`-Eingang. Der Ausgang bildet für die
gesperrte Zeile die zusätzliche Ablehnung aus App.vue nach. Die Werte
sind Aufrufe dieses lokalen Empfängers. Die Eingaben kommen von
Playwright und CDP. Feed startet bei 100 %, Schritt 5.

| Probe | Beobachtung |
|---|---|
| Maus zurück zum Start, dann Status 65 und + | kein Versand beim Loslassen, dann 0,70 |
| Mauszug und Sperre, auch bei Öffnen vor dem Loslassen | keine Übergabe aus dem Zug |
| Fokus + und Enter bei Touch-Entwurf 160 | nur 1,05 bei Abbruch wie bei Ende |
| Fokus Regler, Touch-Entwurf 160, Pfeil rechts, Abbruch | 1,65 schon vor `pointercancel` |
| Dasselbe mit regulärem Ende | 1,65 und 1,60 |
| Maus auf 160 halten, Pfeil rechts, weiter auf 140, loslassen | 1,65 bereits unter Druck, dann 1,40 |
| Pfeil allein bzw. Mauszug allein | 1,05 bzw. 1,60, jeweils einmal |
| Nur Zeilensperre | Minus, Regler und Plus disabled. Reset frei, Klick ohne weitere Übergabe |
| Helferwunsch während echter Touch-Geste mit `heldThroughPress` | unter Druck Höhe 36, nach Ende Höhe 0, eine Übergabe 1,60 |
| Sichtbarkeit separat erzwungen, ohne `heldThroughPress` | trotz verdecktem Regler bei Ende 1,60 |

Für den Helfer ist der Umschaltwunsch ein Ref. Die Dokumentlistener
und die Verzögerung stammen aus `inputSession.ts`. Die Probe öffnet
keine echte Tastatur mit einem zweiten Finger. Sie trennt die Regel
in App.vue von der Wirkung eines erzwungenen `display:none`.

Der HUD-Versuch isoliert `fitHud`, `fitDro`, ihren Watcher, die Faltung
und `HudToolDetails` mit einer festen Ersatzfläche für die übrige Karte.
Er setzt beim Öffnungsversuch direkt `toolDetailsOpen`. Er misst die
Freigabe und das Schließen, keine Pixel des gesamten Viewers. Die
Maße sind Versuchswerte. Einzig die Beschreibung wechselt.

| Schritt | detailsRoom | toolDetailsOpen | geschlossene Höhe |
|---|---|---|---|
| kurz | true | false | 120 |
| lang | true | false | 120 |
| Öffnungsversuch | false | false | 120 |
| wieder kurz | false | false | 120 |
| explizit fitHud ohne weitere Änderung | true | false | 120 |

```sh
probe=$(mktemp --suffix=.cjs)
cat > "$probe" <<'JS'
const req=require('node:module').createRequire(process.cwd()+'/package.json')
const fs=require('node:fs'),{parse,compileScript}=req('@vue/compiler-sfc'),esbuild=req('esbuild')
async function main(){
const viewer=fs.readFileSync("src/ThreeViewer.vue","utf8")
const part=(a,b)=>viewer.slice(viewer.indexOf(a),viewer.indexOf(b,viewer.indexOf(a)))
const hudCss=part('.hudCard {','/* The head\'s corner')+parse(fs.readFileSync('src/HudToolDetails.vue','utf8')).descriptor.styles[0].content
const b=await esbuild.build({stdin:{contents:`
import {createApp,h,ref,reactive,watch,nextTick} from "vue"
import {heldThroughPress,pressHolds} from './inputSession'
import HudToolDetails from './HudToolDetails.vue'
const helper=window.helper=ref(null)
const held=heldThroughPress(()=>helper.value,v=>v===null)
window.pressHolds=pressHolds
watch(held,v=>document.querySelector("#app").style.display=v===null?"":"none")
const wrapEl=ref(document.querySelector('#w')),hudEl=ref(document.querySelector('#card')),bottomEl=ref(null),simBannerEl=ref(null)
const NARROW_VIEWER_PX=640,toolDetailsOpen=window.openRef=ref(false),notesOpen=ref(false),hudCfg=ref({scale:'md'}),hudFit=window.hf=reactive({fold:1,scale:'md'})
const desc=window.desc=ref("Short")
createApp(()=>h(HudToolDetails,{class:"hudTool hudDetails",toolNumber:7,row:{P:1,type:"",description:desc.value},offsetState:{kind:"applied",mode:"G43"}})).mount('#details')
${part("const HUD_SCALES =", "\n")}
${part("function fitHud()", "// The sim banner mounts")}
${part("watch(() => [hudCfg.value.scale,", "\n")}
watch([toolDetailsOpen,()=>hudFit.fold],()=>hudEl.value.classList.toggle("hudFoldDetails",hudFit.fold>=1||!toolDetailsOpen.value))
const ro=new ResizeObserver(()=>fitHud())
for(const el of [wrapEl.value,hudEl.value])ro.observe(el)
window.fit=fitHud
import RateRow from "./RateRow.vue"
import {useOverrideRate} from "./overrideRate"
let owner
window.start=()=>{
owner?.unmount()
const s=window.s=ref(1),disabled=window.disabled=ref(false)
const sent=window.sent=[], events=window.events=[]
for(const t of ['input','change','pointercancel','click'])document.addEventListener(t,e=>events.push([t,e.target.value,e.target.matches(':disabled')]),true)
owner=createApp({setup(){
 const r=useOverrideRate(s,ref(true),v=>{if(disabled.value)return null;sent.push(v);return 'q'+sent.length},()=>()=>{})
 return ()=>h(RateRow,{kind:"override",gate:"feedOverride",label:"Feed",name:"feed override",format:v=>String(v),min:0,max:200,step:5,pressStep:5,
  resetValue:100,resetText:"100",resetLabel:"Reset",modelValue:r.shown.value,pending:r.pending.value,disabled:disabled.value,onCommit:r.commit,onReset:()=>r.commit(100)})
}})
owner.mount("#app")
}
window.start()
`,loader:"ts",resolveDir:process.cwd()+'/src'},platform:'browser',bundle:true,write:false,
define:{__VUE_OPTIONS_API__:'false',__VUE_PROD_DEVTOOLS__:'false',__VUE_PROD_HYDRATION_MISMATCH_DETAILS__:'false','process.env.NODE_ENV':'"production"'},
plugins:[{name:'local',setup(api){
api.onLoad({filter:/\.vue$/},({path})=>({contents:compileScript(parse(fs.readFileSync(path,'utf8'),{filename:path}).descriptor,{inlineTemplate:true,id:'probe'}).content,loader:'ts'}))
api.onLoad({filter:/\/(permissions|gateExplain|actionTelemetry|btnHint|telemetry)\.ts$/},()=>({contents:`
import {ref} from 'vue'
export const usePermissions=()=>ref({always:true,override:true}),GATE_SCOPE_KEY=Symbol(),
useGateExplain=()=>({active:ref(false),reason:ref(null),label:ref(""),explain:()=>{}}),
dispatchFromControl=(e,f)=>f(),emitTelemetry=()=>{},showBtnHint=()=>{}`}))
}}]})
if(process.argv[2]==='build')return
const browser=await req("playwright").chromium.launch({headless:true})
try{
const page=await browser.newPage({hasTouch:true})
page.setDefaultTimeout(2400)
page.on('pageerror',e=>console.error(e.message))
await page.route('**/*',route=>route.abort())
await page.setContent('<style>input{width:220px;height:28px;touch-action:none;--range-thumb:20px} #w{width:800px;height:280px} #card{width:260px;--fs-sm:14px}</style><div id="app"></div><div id="w"><div id="card" class="hudFoldDetails hudCard"><div style="height:120px"></div><div id="details"></div></div></div>')
await page.addStyleTag({content:hudCss})
await page.addScriptTag({content:b.outputFiles[0].text})
const mount=async()=>{await page.evaluate(()=>window.start());await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))))}
await mount()
const cd=await page.context().newCDPSession(page)
const input=page.locator("input"),up=page.locator('[aria-label="Raise feed override"]')
const box=await input.boundingBox(),x=box.x+box.width/2,y=box.y+box.height/2
const snap=async(name)=>console.log(name,await page.evaluate(()=>[document.querySelector(".rateValue").textContent,document.querySelector("input").value,s.value,sent,events]))
const tp=(type,dx)=>cd.send('Input.dispatchTouchEvent',{type,touchPoints:dx==null?[]:[{x:x+dx,y,id:1}]})

const wait=()=>page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))))
const state=async n=>{await wait();console.log(n,await page.evaluate(()=>[hf.detailsRoom,openRef.value,document.querySelector('#card').offsetHeight]))}
await state("short")
await page.evaluate(()=>desc.value="Long description ".repeat(12))
await state("long")
await page.evaluate(()=>openRef.value=true)
await state("click")
await page.evaluate(()=>desc.value="Short")
await state("short again")
await page.evaluate(()=>fit())
await state("forced fit")
await tp("touchStart",0);await tp("touchMove",60)
await page.evaluate(()=>helper.value="text");await wait()
console.log("hold",await page.evaluate(()=>[pressHolds.value,document.querySelector("#app").offsetHeight]))
await tp("touchEnd");await page.waitForTimeout(550)
console.log("end",await page.evaluate(()=>[pressHolds.value,document.querySelector("#app").offsetHeight,sent]))
await page.evaluate(()=>{helper.value=null;disabled.value=true});await wait()
console.log("disabled",await page.evaluate(()=>[...document.querySelectorAll(".rateRow input,.rateRow button")].map(el=>[el.getAttribute("aria-label"),el.disabled])))
await page.locator('[aria-label="Reset"]').click();await snap("reset disabled")
await mount()
await snap('start')
await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(x+50,y);await page.mouse.move(x,y);await page.mouse.up();await page.evaluate(()=>new Promise(r=>setTimeout(r,0)))
await snap('returned');await page.evaluate(()=>{s.value=.65});await snap('status65')
await up.click();await snap('step')
await mount()
await up.focus();await tp('touchStart',0);await tp('touchMove',60);await snap('draft')
await page.keyboard.press("Enter");await tp('touchCancel');await snap('enter-cancel')
await mount()
await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(x+50,y)
await page.evaluate(()=>{disabled.value=true});await snap('before-up');await page.mouse.up();await snap('up');await page.evaluate(()=>{s.value=.65;disabled.value=false})
await snap('disabled65');await up.click();await snap('step2')
await mount()
await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(x+50,y)
await page.evaluate(()=>{disabled.value=true})
await page.evaluate(()=>{disabled.value=false})
await page.mouse.up();await snap("reopen-then-up")
await mount()
await up.focus();await tp('touchStart',0);await tp('touchMove',60);await page.keyboard.press("Enter");await tp('touchEnd');await snap("enter-up")

for(const end of ['touchCancel','touchEnd']){
 await mount();await input.focus();await tp('touchStart',0);await tp('touchMove',60);
 await page.keyboard.press("ArrowRight");await tp(end);await snap('range-key-'+end)
}
await mount();await tp('touchStart',0);await tp('touchMove',60)
await page.evaluate(()=>{document.querySelector("#app").style.display="none"})
await tp('touchEnd');await snap("hidden")
await page.evaluate(()=>{document.querySelector("#app").style.display=""})

for (const key of ['ArrowRight','Home']) {
 await mount();await input.focus();await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(x+60,y)
 await page.keyboard.press(key);await snap("mouse-key "+key)
 await page.mouse.move(x+40,y);await page.mouse.up();await snap("after up")
}
await mount();await input.focus();await page.keyboard.press("ArrowRight");await snap("keyboard alone")
await mount();await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(x+60,y);await page.mouse.up();await snap("mouse alone")

}finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
JS
python3 -I ../scripts/test_support/heavy_lock.py --who Codex-R729 --wait 2 -- node "$probe"
```

### MT-I186 · Übernahme und Empfang

`statusStore.ts` und `useOverrideRate` im selben Vue-Kontext. Der
Status mit Empfang 99 wird vor der zweiten Übergabe gepuffert und
erst danach übernommen. Bei 99, fehlendem Stempel und 100 bleibt
`pending` gesetzt. Bei 101 endet es trotz gleicher Zahl. Status
65 und + ergeben als gesamte Folge `[0.95, 1, 0.7]`. Die Zeitpunkte
sind vorgegeben. Die Probe trifft keine Aussage zur Abtastung im Gateway.

```sh
node <<'JS'
const fs=require('fs'),raf=[]
global.localStorage={getItem:()=>null,setItem:()=>{}}
global.requestAnimationFrame=f=>raf.push(f)
const src=fs.readFileSync("src/ws/statusStore.ts","utf8").replace(/^import .* from ".\/telemetry";/m,"const emitTelemetry=()=>{}")
const code=require('esbuild').buildSync({stdin:{contents:src+'\nexport {useOverrideRate} from "../overrideRate"',loader:"ts",resolveDir:process.cwd()+"/src/ws"},bundle:true,platform:"node",write:false,format:"cjs",external:["vue"]}).outputFiles[0].text
const m={exports:{}}
new Function("module","exports","require",code)(m,m.exports,require)
const d=m.exports,t0=performance.timeOrigin
const {ref,computed,effectScope}=require("vue")
const scope=effectScope(),sent=[]
let hand=90
const r=scope.run(()=>d.useOverrideRate(computed(()=>d.status.value?.data.feed_override),ref(true),
 v=>{sent.push(v);return 'ok'}, fn=>d.onStatusAdopted(st=>fn(d.statusReceiptOf(st))),()=>t0+hand))
function frame(t,x=1){d.handleStatusMessage({type:"status",data:{feed_override:x},vis_epoch:d.currentVisEpoch()},t?t0+t:undefined)}
function flush(){for(const f of raf.splice(0))f();console.log([d.statusReceiptOf(d.status.value)-t0,r.pending.value,r.shown.value])}
frame(10);flush();r.commit(95);frame(99);hand=100;r.commit(100);flush();frame(0);flush();frame(100);flush();frame(101);flush();frame(102,.65);flush();r.commit(r.shown.value+5);console.log(sent)
scope.stop()
JS
```

## Plan B v7 · Zwischen erster Bewegung und erstem Anschluss

Die bestehenden Aufnahmen haben nach der ersten Verschiebung in
b3 noch 34 und in b5 noch 35 Beobachtungen ohne angehängten Punkt.
Die nächste belegte Zeile liegt in beiden Fällen bei Index 41 ab
AUTO-Kante, 13 763 bzw. 13 772 ms nach der ersten Verschiebung.
Das sind Zeitabstände der Aufzeichnungen, keine lückenlosen
Bildmessungen. Die unten wiederholte Probe am bisherigen ScrubBar
zeigt mit `runCum=null` für Lücke und `off path` weiter 128 und
`~100 %`. Das ist die Ausgangslage für einen Test von Regel 7.
B v7 ist ein Plan.

```sh
python3 -I -B - <<'PY'
from pathlib import Path
import json
root=Path.home()/'claude-work/runbar'
for n in ('a5','b3','b5','c5','reda'):
 rows=json.loads((root/('acc-'+n+'-obs.json')).read_text())['rows']
 k=next(i for i,r in enumerate(rows) if r.get('tm')==2 and not r.get('idle'))
 idle=rows[k-1]
 assert idle['is']==1
 print(n,[(r['at']-rows[k]['at'],r['is'],r['rb']['id'],r['rb']['st'],r['rb']['sl']) for r in rows[k-2:k+1]])
 if n in ('b3','b5'):
  run=rows[k:]
  j=next(j for j,r in enumerate(run) if any(abs(a-b)>.01 for a,b in zip(idle['jp'],r['jp'])))
  i=next(i for i,v in enumerate(run[j:],j) if v.get("phLine") is not None)
  print(n,"first displacement",j,"next phLine",i,"distance ms",run[i]['at']-run[j]['at'],"first readings",[(r['phLine'],r['off'],r.get("runCum")) for r in run[j:j+3]])
PY
node <<'JS'
const {ref,computed,watch,nextTick}=require('vue')
const s=require("fs").readFileSync("src/ScrubBar.vue","utf8").split("\n")
const take=(i,j)=>s.slice(i-1,j).join("\n")
const running=ref(true),simMode=ref(false),entryTrack=ref(null),baseTrack=ref({timeBased:false}),track=baseTrack,cumMax=ref(128),runCum=ref(null),runOffPath=ref(false),runLineState=ref(null),viewerGcode=ref({lines_untrusted:false}),st=ref({motion_line:229}),playing=ref(false)
const code=[take(205,205),take(272,272),take(402,418),take(461,468),take(580,589),take(595,596),take(601,638),take(648,648),"({sPos,lineText,posText})"].join("\n")
const ui=eval(require('esbuild').transformSync(code,{loader:'ts'}).code)
;(async()=>{
 const see=tag=>console.log(tag,ui.sPos.value,ui.posText.value,ui.lineText.value)
 runCum.value=128;await nextTick();see("previous")
 running.value=false;runCum.value=null;await nextTick();see("idle")
 running.value=true;runLineState.value={line:0,trusted:false,subName:null};await nextTick();see("guard")
 runLineState.value=null;await nextTick();see("gap");runOffPath.value=true;await nextTick();see("off")
})()
JS
```
