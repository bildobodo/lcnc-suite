# R728 · Gegenproben · Codex · 20. Dezember 2026

## Speeds an `7db3b2d1`

Im Web-Verzeichnis von `~/lcnc-suite-speeds-s2`. Das vorliegende
`~/gate-tmp/rg-speeds2.json` nennt diesen Kopf, Basis `41bf4c97`, 22 grüne
Prüfungen, 3896 + 104 Einheitstests, 1401 Chromium- und 106 Firefox-Fälle.
Eigener Teillauf mit 44/44 grün.

```sh
node_modules/.bin/vitest run --configLoader runner --no-cache --maxWorkers 1 \
  src/sliderGesture.test.ts src/pendingRate.test.ts src/overrideRate.test.ts \
  src/viewer/toolOffsetState.test.ts
```

### MT-I183 bis MT-I185 · Eingaben im Browser

Chromium unter der Projektsperre, leere lokale Seite mit Netzsperre.
Die Probe übersetzt die SFCs `RateRow`, `MachineSlider`, `MachineBtn` und
`Btn` im Speicher und benutzt `useOverrideRate`. Sie gibt die allgemeinen
Berechtigungen frei, ersetzt Erklärungen und Telemetrie durch leere
Funktionen und sammelt die Skalierungen im Übergabecallback. Die
zeileneigene Sperre ist die echte Prop `disabled`. Es gibt keine Verbindung
zu einem Gateway. Die Zahlen sind Übergaben am Seitenausgang dieses
Versuchs. Über die Annahme durch eine Maschine sagen sie nichts aus.

Jede Gruppe startet mit 100 % Feed, Schritt 5, Status 1. Der Balken ist
220 px breit. Der Mitschrieb enthält Zeilentext, Eingabewert,
Status, Übergaben und die Ereignisse mit dem jeweiligen
`:disabled`-Zustand. Die folgenden Ergebnisse waren in beiden Durchläufen
gleich, der zweite Lauf enthält außerdem die Fälle Wiederöffnen und Loslassen.

| Eingabe | Beobachtung |
|---|---|
| Maus zur Mitte, drücken, +50 px, zurück zur Mitte, loslassen | `input 150`, `input 100`, Klick, kein `change`, keine Übergabe |
| Im selben Fall Status 0,65 | Zeile und Input weiter 100, nächstes + übergibt 1,05 |
| Maus ziehen auf 150 und währenddessen sperren | `change 150` bereits mit `:disabled=true`, Übergabe 1,5 **vor** Maus-Up |
| Wie zuvor, vor Maus-Up wieder öffnen | Übergabe 1,5 bleibt |
| + fokussiert, Touch ab Mitte +60 px, Enter, Touch-Abbruch | Entwurf 160, Übergabe 1,65 vor `pointercancel` |
| Statt Abbruch regulär loslassen | Übergaben 1,65 und danach 1,6 |


```sh
probe=$(mktemp --suffix=.cjs)
cat > "$probe" <<'JS'
const req=require('node:module').createRequire(process.cwd()+'/package.json')
const fs=require('node:fs'),{parse,compileScript}=req('@vue/compiler-sfc'),esbuild=req('esbuild')
async function main(){
const b=await esbuild.build({stdin:{contents:`
import {createApp,h,ref} from "vue"
import RateRow from "./RateRow.vue"
import {useOverrideRate} from "./overrideRate"
const s=window.s=ref(1),disabled=window.disabled=ref(false)
const sent=window.sent=[], events=window.events=[]
for(const t of ['input','change','pointercancel','click'])document.addEventListener(t,e=>events.push([t,e.target.value,e.target.matches(':disabled')]),true)
createApp({setup(){
 const r=useOverrideRate(s,ref(true),v=>{sent.push(v);return 'q'+sent.length})
 return ()=>h(RateRow,{kind:"override",gate:"feedOverride",label:"Feed",name:"feed override",format:v=>String(v),min:0,max:200,step:5,pressStep:5,
  resetValue:100,resetText:"100",resetLabel:"Reset",modelValue:r.shown.value,pending:r.pending.value,disabled:disabled.value,onCommit:r.commit,onReset:()=>r.commit(100)})
}}).mount("#app")
`,resolveDir:process.cwd()+'/src'},platform:'browser',bundle:true,write:false,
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
await page.setContent('<style>input{width:220px;height:28px;touch-action:none;--range-thumb:20px}</style><div id="app"></div>')
const mount=async()=>{await page.addScriptTag({content:b.outputFiles[0].text});await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))))}
await mount()
const cd=await page.context().newCDPSession(page)
const input=page.locator("input"),up=page.locator('[aria-label="Raise feed override"]')
const box=await input.boundingBox(),x=box.x+box.width/2,y=box.y+box.height/2
const snap=async(name)=>console.log(name,await page.evaluate(()=>[document.querySelector(".rateValue").textContent,document.querySelector("input").value,s.value,sent,events]))
const tp=(type,dx)=>cd.send('Input.dispatchTouchEvent',{type,touchPoints:dx==null?[]:[{x:x+dx,y,id:1}]})
await snap('start')
await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(x+50,y);await page.mouse.move(x,y);await page.mouse.up()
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
}finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
JS
python3 -I ../scripts/test_support/heavy_lock.py --who Codex-R728 --wait 2 -- node "$probe"
```

### MT-I186, HUD und Start ab Zeile

Die reine Node-Probe bildet den Eingang von `App.vue` als berechnete
Skalierung aus einem jeweils neuen Statusobjekt nach. Die nächste
Bestätigung wird innerhalb der Sekunde übernommen, die zwischenzeitliche
95 erscheint in keinem Status. Das kann auch bei zusammengefassten
Statusbildern geschehen.

| Schritt | Ist | Anzeige | Ausstehend | bisher übergeben |
|---|---:|---:|---|---|
| − und + | 1 | 100 | ja | 0,95 und 1 |
| neues Statusobjekt mit 1 | 1 | 100 | ja | 0,95 und 1 |
| neues Statusobjekt mit 0,65 | 0,65 | 100 | ja | 0,95 und 1 |
| + | 0,65 | 105 | ja | 0,95, 1 und 1,05 |

Die HUD-Probe ergibt `T8: length offset differs (65.000 in effect, table 65.000)`.
Für Zeile 19 ergibt die Probe `start = end = 2`, erster Punkt 128,
Bewegung von 10 bis 128. Die beiden Bahnhelfer sind an `41bf4c97`
und `7db3b2d1` identisch.

```sh
node <<'JS'
const {computed,ref,effectScope,nextTick}=require("vue")
const src=`
 export {useOverrideRate} from "./overrideRate"
 export {buildLineIndex,lineRange,lineCumOf} from "./viewer/lineIndex"
 export {lineSpanCum} from "./viewer/scrubTrack"
 export {toolOffsetWarning} from "./viewer/toolOffsetState"
`
const code=require('esbuild').buildSync({stdin:{contents:src,resolveDir:process.cwd()+"/src",loader:"ts"},bundle:true,platform:'node',write:false,format:"cjs",external:["vue"]}).outputFiles[0].text
const m={exports:{}}
new Function('module','exports','require',code)(m,m.exports,require)
const d=m.exports
const t={count:3,cum:[0,10,128],lines:[1,4,19]}
t.lineIndex=d.buildLineIndex(t.lines,t.cum)
console.log("rfl19",d.lineRange(t.lineIndex,19),d.lineCumOf(t.lineIndex,19),d.lineSpanCum(t,19))
console.log(d.toolOffsetWarning({tool_number:8,tool_table_z:65,tool_offset:[0,0,65.0004],gcodes:[431]}))
;(async()=>{
 const scope=effectScope(),status=ref({feed:1}),link=ref(true),sent=[]
 const r=scope.run(()=>d.useOverrideRate(computed(()=>status.value.feed),link,x=>{sent.push(x);return 'req'+sent.length}))
 r.commit(95); r.commit(100)
 const show=tag=>console.log(tag,status.value.feed,r.shown.value,r.pending.value,sent)
 show("start");status.value={feed:1};await nextTick();show("echo")
 status.value={feed:.65};await nextTick();show("foreign")
 r.commit(r.shown.value+5);show("plus")
 scope.stop()
})()
JS
```

## B v6 · Laufnummer vor der Kante

Die zwei neuen WS-Messungen in `rbspike/frames.ndjson` zeigen
9 → 10 und 10 → 11, jeweils `sent`, Startzeile 0. In den bisherigen
Browseraufnahmen sehen die letzten beiden Idle-Einträge und der
erste laufende Eintrag so aus. Zeiten relativ zum ersten Laufbild.

| Aufnahme | Vorletztes Idle | Letztes Idle | Lauf |
|---|---|---|---|
| a5 | 5 | 5 bei −21 ms | 6 |
| b3 | 1 | 1 bei −19 ms | 2 |
| b5 | 6 | 6 bei −41 ms | 7 |
| c5 | 7 | **8 sent** bei −20 ms | **8 sent** |
| reda | 4 | **5 sending** bei −18 ms | **5 sent** |

`observer8.cjs` liest die reaktive Basis neben dem übernommenen
Status. Diese Aufnahmen belegen die Reihenfolge für den Beobachter.
Der Store schreibt die Basis vor der rAF-Übernahme. Ob sie schon im
gleichen WS-Paket stand, lässt sich aus diesen Aufnahmen allein nicht
ableiten.

Die Variante von b5 übernimmt nur für den Vergleich der letzten
Idle-ID die Reihenfolge von c5. Dann verweist v6 Regel 7 auf A.
Dessen **sechs** Treffer 229 sind die tatsächlich aufgezeichneten
`phLine`-Werte. Die Probe prüft die Fallunterscheidung des Plans.
Die Anzeige mit aktivem Schutz ist noch nicht gebaut.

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
 if n=='b5':
  run=rows[k:]
  j=next(j for j,r in enumerate(run) if any(abs(a-b)>.01 for a,b in zip(idle['jp'],r['jp'])))
  print('b5 change ONLY last idle rb to first running rb')
  for prev in (idle['rb'],run[0]['rb']):
   guard=prev['id']!=run[0]['rb']['id']
   print('rule 7 permits guard?',guard,'end hits when unguarded', [r['phLine'] for r in run[:j] if not guard and r['phLine']==229])
a=[json.loads(x) for x in (root/'rbspike/frames.ndjson').open()]
for p,q in zip(a,a[1:]):
 if p['interp']==1 and q['interp']!=1:
  print('spike',[(r['interp'],r['rb']['run_id'],r['rb']['state'],r['rb']['start_line']) for r in (p,q)])
PY
```
