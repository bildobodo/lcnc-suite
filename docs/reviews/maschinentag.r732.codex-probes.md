# R732 · Gegenproben an `7fa6e542` · Codex · 20. Dezember 2026

In `~/lcnc-suite-f729/lcnc-webui` auf `feat/speeds-c-f729`. Die Probe
bündelt die Vue-Komponenten aus dem Arbeitsbaum. Die Rohwerte und
Sperrgründe stammen aus dem Ausschnitt von App.vue. Die Spindelzeile
läuft mit `useOverrideRate`, offener Berechtigung und einem lokalen
Empfänger. Gezählt sind die an ihn übergebenen Faktoren. Alle Seiten
sind lokal, Netzanforderungen gesperrt. Kein Gateway, keine Maschine.

## Ergebnisse

Der Regler beginnt bei 100 %. Die Maus bewegt sich vom Daumen um
34 CSS-Pixel nach rechts. Die verschiedenen Endwerte des ersten
Zugs ergeben sich aus den nativen Reglern ohne das Seitenstylesheet.
Jede Zeile beginnt in einem eigenen Browserkontext. Die Messung
nach dem Loslassen folgt auf eine weitere Timer-Aufgabe, damit
`endPress` Zeit hatte. Die Spalten zeigen die Übergaben in Reihenfolge.

| Fall | Chromium 148 | Firefox 160 |
|---|---|---|
| Normal ziehen und loslassen | 1,30 | 1,25 |
| Tab, weiterziehen, loslassen | keine | keine |
| Tab, Umschalt+Tab zurück, Umschalt allein, weiterziehen, loslassen | **1,10** | keine |
| Ebenso mit Pfeil rechts anstelle von Umschalt allein | 1,05 und **1,10** | 1,05 |
| Zurück auf 100, loslassen | keine | keine |
| Zurück auf 100, Status 65, loslassen, Pfeil rechts | **1,00 und 1,05** | **1,00 und 1,05** |
| Derselbe Statuswechsel mit Regler aus `6650a50b` | nur 0,70 | nur 0,70 |
| Auf dem geänderten Wert bleiben, Status 65, loslassen, beide Stände | 1,30 | 1,25 |

Bei `tab-shift` und `tab-back` ist die Maustaste bis zum letzten
Schritt durchgehend gedrückt. Beim Zurückkehren wird kein weiterer
`pointerdown` ausgelöst. Chromium liefert weitere `input` und beim
Loslassen ein `change`. Der Aufruf `hasPointerCapture` am Input ergibt
selbst beim aktiven nativen Zug in beiden Browsern false. Er genügt
hier nicht, um ein verlorenes Loslassen zu erkennen.

Bei `start-new-status` ist der neue Rohwert vor dem Loslassen schon
0,65. Beide Browser liefern beim Loslassen kein `change`. Allein
`MachineSlider.vue` wechselt für den Vergleich im Compiler auf
`6650a50b`. Die Anzeige nach dem Loslassen wechselt damit von 100
auf 65 und der folgende Pfeil übergibt 0,70.

## Weitere Kontrollen

Die [Fokusprobe aus R731](maschinentag.r731.codex-probes.md) läuft
auch mit echtem Seitenwechsel. Nach Fokusverlust und Loslassen auf
der anderen Seite bleibt die Übergabeliste in beiden Browsern leer.
Nach Rückkehr erscheint der neue Wert 65. Pfeil rechts übergibt ohne
Hilfsklick einmal 0,70. Das gilt auch nach Rückkehr auf den Startwert
vor dem Fokusverlust.

Die Chromium-Kontrolle für MT-I189 ergibt 105 Kombinationen ohne
Abweichung. Beim `keydown` im `change` des Loslassens ist
`defaultPrevented` false, die Übergabe 1,30. Der folgende echte
Pfeil übergibt 1,35. Die fünf Vitest-Dateien bestehen mit 66/66.

## Wiederholung

```sh
node_modules/.bin/vitest run --configLoader runner --no-cache --maxWorkers 1 \
  src/sliderGesture.test.ts src/pendingRate.test.ts src/overrideRate.test.ts \
  src/viewer/toolOffsetState.test.ts src/inputSession.test.ts

probe=$(mktemp --suffix=.cjs)
cat > "$probe" <<'JS'
const req=require('node:module').createRequire(process.cwd()+'/package.json')
const fs=require('node:fs'),{parse,compileScript}=req('@vue/compiler-sfc'),esbuild=req('esbuild')
async function main(){
const pre=process.argv.includes('pre')
const app=fs.readFileSync('src/App.vue','utf8')
const b=await esbuild.build({stdin:{contents:`
import {createApp,h,ref,computed} from "vue"
import SpeedsStrip from "./SpeedsStrip.vue"
import {useOverrideRate} from "./overrideRate"
const st=window.st=ref({feed_override:.65,feed_override_enabled:false,spindle_override:.65,spindle_override_enabled:null,rapid_override:null})
${app.slice(app.indexOf("const feedOverrideValue ="),app.indexOf("const taskMode = computed",app.indexOf("const feedOverrideValue =")))}
const calls=window.calls=[]
createApp({setup(){
 const sr=window.sr=useOverrideRate(spindleOverrideValue,ref(true),v=>{if(!spindleOvrEnabled.value)return null;calls.push(v);return 'q'+calls.length},fn=>{window.adopt=fn;return ()=>{}})
 return ()=>h(SpeedsStrip,{
  axes:['X','Y','Z'],jogVel:10,angularJogVel:10,defaultJogVel:10,defaultAngularJogVel:10,linearUnit:'mm',minJogVel:1,maxJogVel:100,minAngularJogVel:1,maxAngularJogVel:100,
  feed:65,feedPending:false,spindle:sr.shown.value,spindlePending:sr.pending.value,rapid:null,rapidPending:false,
  feedOvrReason:feedOvrReason.value,spindleOvrReason:spindleOvrReason.value,rapidOvrReason:RAPID_OVR_REASON,
  feedOvrEnabled:feedOvrEnabled.value,spindleOvrEnabled:spindleOvrEnabled.value,rapidOvrAvailable:rapidOvrAvailable.value,
  maxFeedOverride:200,minSpindleOverride:50,maxSpindleOverride:150,onOverride:(k,v)=>{if(k==='spindle')sr.commit(v)}})
}}).mount('#app')
`,loader:"ts",resolveDir:process.cwd()+'/src'},platform:'browser',bundle:true,write:false,
define:{__VUE_OPTIONS_API__:'false',__VUE_PROD_DEVTOOLS__:'false',__VUE_PROD_HYDRATION_MISMATCH_DETAILS__:'false','process.env.NODE_ENV':'"production"'},
plugins:[{name:'local',setup(api){
api.onLoad({filter:/\/defaults\.ts$/},({path})=>({contents:fs.readFileSync(path,"utf8").split("\n").filter(x=>/^export const STEP_(RAPID_)?OVERRIDE =/.test(x)).join("\n")}))
api.onLoad({filter:/\.vue$/},({path})=>({contents:compileScript(parse(pre&&path.endsWith('/MachineSlider.vue')?require('node:child_process').execFileSync('git',['show','6650a50b:lcnc-webui/src/MachineSlider.vue'],{encoding:'utf8'}):fs.readFileSync(path,'utf8'),{filename:path}).descriptor,{inlineTemplate:true,id:'probe'}).content,loader:'ts'}))
api.onLoad({filter:/\/(permissions|actionTelemetry|btnHint|telemetry)\.ts$/},()=>({contents:`
import {ref} from 'vue'
export const usePermissions=()=>ref({always:true,override:true}),usePermissionReasons=()=>ref({}),explainKeydown=()=>{},
dispatchFromControl=(e,f)=>f(),emitTelemetry=()=>{},showBtnHint=()=>{}`}))
}}]})
if(process.argv[2]==='build')return
for(const name of ["chromium","firefox"]){
const browser=await req("playwright")[name].launch(name==="firefox"?
 {headless:true,channel:"moz-firefox",executablePath:require("node:child_process").execFileSync("python3",["-B","../scripts/fetch_firefox.py","path"],{encoding:"utf8"}).trim(),
 env:Object.fromEntries(Object.entries(process.env).filter(([k])=>!["DISPLAY","WAYLAND_DISPLAY"].includes(k)))}:{headless:false})
try{
console.log(name,browser.version())
for(const mode of (pre?["start-new-status","changed","return"]:["up","tab-key","tab-back","tab-shift","start-new-status","changed","return"])){
const ctx=await browser.newContext()
try{
const page=await ctx.newPage()
page.setDefaultTimeout(3000)
page.on("pageerror",e=>console.error(e.message))
await ctx.route("**/*",route=>route.abort())
await page.setContent('<div id="app"></div>')
await page.addScriptTag({content:b.outputFiles[0].text})
const other=await ctx.newPage()
await other.setContent('<div>Another tab</div>')
await page.bringToFront()
if(name==="chromium"){
 for(const p of [page,other])await (await ctx.newCDPSession(p)).send("Emulation.setFocusEmulationEnabled",{enabled:false})
}
const input=page.locator('input[aria-label="Spindle override"]')
await page.evaluate(()=>{st.value.spindle_override_enabled=true;st.value.spindle_override=1})
await input.focus()
const box=await input.boundingBox(),x=box.x+box.width/2,y=box.y+box.height/2
await input.evaluate(input=>{
 window.lastId=null;input.addEventListener('pointerdown',e=>window.lastId=e.pointerId)
 window.events=[];window.addEventListener("blur",e=>events.push("capture blur "+(e.target===window?"window":e.target===input?"input":"other")),true)
 for(const t of ['blur','focus','visibilitychange','pointerdown','pointerup','pointercancel','lostpointercapture','change','keydown','input']){
   window.addEventListener(t,e=>{if((e.type==='blur'||e.type==='focus')&&![window,input].includes(e.target))return
   events.push((e.target===window?'window.':'')+t+(e.defaultPrevented?'!':'')+(e.type==="change"?"="+input.value+" focus="+document.hasFocus():""))})
 }
 window.getStatus=()=>[input.closest(".rateRow").querySelector(".rateValue").textContent,input.value,st.value.spindle_override,document.hasFocus(),document.activeElement===input,calls,window.lastId!=null&&input.hasPointerCapture(window.lastId),events.splice(0)]
})
const see=async s=>console.log(mode,s,JSON.stringify(await page.evaluate(()=>getStatus())))
await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(x+34,y,{steps:4})
await see("held")
if(mode.startsWith("tab-")){
 await page.keyboard.press("Tab")
 if(mode!=='tab-key'){
  await page.keyboard.press("Shift+Tab")
  if(mode==='tab-back')await page.keyboard.press("ArrowRight")
  if(mode==='tab-shift')await page.keyboard.press("Shift")
 }
 await see("key")
 await page.mouse.move(x+10,y,{steps:3});await see("moved")
}
if(mode==='start-new-status'||mode==='return'){
 await page.mouse.move(x,y,{steps:4})
 if(mode==='start-new-status')await page.evaluate(()=>st.value.spindle_override=.65)
 await see("start")
}
if(mode==='changed'){
 await page.evaluate(()=>st.value.spindle_override=.65)
 await see("changed status")
}
await page.mouse.up()
await page.evaluate(()=>new Promise(r=>setTimeout(r,0)))
await see("release")
if(mode==='start-new-status'){
 await input.focus();await page.keyboard.press('ArrowRight');await see('step')
}
}finally{await ctx.close()}
}
}finally{await browser.close()}
}
}
main().catch(e=>{console.error(e);process.exitCode=1})
JS
python3 -I ../scripts/test_support/heavy_lock.py --who Codex-R732 --wait 2 -- xvfb-run -a node "$probe"
python3 -I ../scripts/test_support/heavy_lock.py --who Codex-R732 --wait 2 -- xvfb-run -a node "$probe" pre
```

## Mitschrieb

Je Fall und Schritt folgen Zeilentext, Daumenwert, Rohfaktor,
Dokumentfokus, Fokus auf dem Regler, bisherige Übergaben,
`hasPointerCapture` und Ereignisse seit der letzten Ablesung.

### Kopf `7fa6e542`

```text
chromium 148.0.7778.0
up held ["130 %","130",1,true,true,[],false,["pointerdown","input","input","input","input"]]
up release ["130 %","130",1,true,true,[1.3],false,["pointerup","change=130 focus=true","lostpointercapture"]]
tab-key held ["130 %","130",1,true,true,[],false,["pointerdown","input","input","input","input"]]
tab-key key ["100 %","100",1,true,false,[],false,["keydown","change=130 focus=true","capture blur input"]]
tab-key moved ["100 %","100",1,true,false,[],false,["input","input","input"]]
tab-key release ["100 %","100",1,true,false,[],false,["pointerup","lostpointercapture"]]
tab-back held ["130 %","130",1,true,true,[],false,["pointerdown","input","input","input","input"]]
tab-back key ["105 %","105",1,true,true,[1.05],false,["keydown","change=130 focus=true","capture blur input","keydown","keydown","capture blur other","keydown","input","change=105 focus=true"]]
tab-back moved ["110 %","110",1,true,true,[1.05],false,["input","input","input"]]
tab-back release ["110 %","110",1,true,true,[1.05,1.1],false,["pointerup","change=110 focus=true","lostpointercapture"]]
tab-shift held ["130 %","130",1,true,true,[],false,["pointerdown","input","input","input","input"]]
tab-shift key ["100 %","100",1,true,true,[],false,["keydown","change=130 focus=true","capture blur input","keydown","keydown","capture blur other","keydown"]]
tab-shift moved ["110 %","110",1,true,true,[],false,["input","input","input"]]
tab-shift release ["110 %","110",1,true,true,[1.1],false,["pointerup","change=110 focus=true","lostpointercapture"]]
start-new-status held ["130 %","130",1,true,true,[],false,["pointerdown","input","input","input","input"]]
start-new-status start ["100 %","100",0.65,true,true,[],false,["input","input","input","input"]]
start-new-status release ["100 %","100",0.65,true,true,[1],false,["pointerup","lostpointercapture"]]
start-new-status step ["105 %","105",0.65,true,true,[1,1.05],false,["keydown","input","change=105 focus=true"]]
changed held ["130 %","130",1,true,true,[],false,["pointerdown","input","input","input","input"]]
changed changed status ["130 %","130",0.65,true,true,[],false,[]]
changed release ["130 %","130",0.65,true,true,[1.3],false,["pointerup","change=130 focus=true","lostpointercapture"]]
return held ["130 %","130",1,true,true,[],false,["pointerdown","input","input","input","input"]]
return start ["100 %","100",1,true,true,[],false,["input","input","input","input"]]
return release ["100 %","100",1,true,true,[],false,["pointerup","lostpointercapture"]]
firefox 160.0
up held ["125 %","125",1,true,true,[],false,["pointerdown","input","input","input","input"]]
up release ["125 %","125",1,true,true,[1.25],false,["pointerup","change=125 focus=true"]]
tab-key held ["125 %","125",1,true,true,[],false,["pointerdown","input","input","input","input"]]
tab-key key ["100 %","100",1,true,false,[],false,["keydown","change=125 focus=true","capture blur input"]]
tab-key moved ["100 %","100",1,true,false,[],false,[]]
tab-key release ["100 %","100",1,true,false,[],false,["pointerup"]]
tab-back held ["125 %","125",1,true,true,[],false,["pointerdown","input","input","input","input"]]
tab-back key ["105 %","105",1,true,true,[1.05],false,["keydown","change=125 focus=true","capture blur input","keydown","keydown","capture blur other","keydown","input","change=105 focus=true"]]
tab-back moved ["105 %","105",1,true,true,[1.05],false,[]]
tab-back release ["105 %","105",1,true,true,[1.05],false,["pointerup"]]
tab-shift held ["125 %","125",1,true,true,[],false,["pointerdown","input","input","input","input"]]
tab-shift key ["100 %","100",1,true,true,[],false,["keydown","change=125 focus=true","capture blur input","keydown","keydown","capture blur other","keydown"]]
tab-shift moved ["100 %","100",1,true,true,[],false,[]]
tab-shift release ["100 %","100",1,true,true,[],false,["pointerup"]]
start-new-status held ["125 %","125",1,true,true,[],false,["pointerdown","input","input","input","input"]]
start-new-status start ["100 %","100",0.65,true,true,[],false,["input","input","input","input"]]
start-new-status release ["100 %","100",0.65,true,true,[1],false,["pointerup"]]
start-new-status step ["105 %","105",0.65,true,true,[1,1.05],false,["keydown","input","change=105 focus=true"]]
changed held ["125 %","125",1,true,true,[],false,["pointerdown","input","input","input","input"]]
changed changed status ["125 %","125",0.65,true,true,[],false,[]]
changed release ["125 %","125",0.65,true,true,[1.25],false,["pointerup","change=125 focus=true"]]
return held ["125 %","125",1,true,true,[],false,["pointerdown","input","input","input","input"]]
return start ["100 %","100",1,true,true,[],false,["input","input","input","input"]]
return release ["100 %","100",1,true,true,[],false,["pointerup"]]
```

### Vergleich mit `MachineSlider.vue` aus `6650a50b`

```text
chromium 148.0.7778.0
start-new-status held ["130 %","130",1,true,true,[],false,["pointerdown","input","input","input","input"]]
start-new-status start ["100 %","100",0.65,true,true,[],false,["input","input","input","input"]]
start-new-status release ["65 %","65",0.65,true,true,[],false,["pointerup","lostpointercapture"]]
start-new-status step ["70 %","70",0.65,true,true,[0.7],false,["keydown","input","change=70 focus=true"]]
changed held ["130 %","130",1,true,true,[],false,["pointerdown","input","input","input","input"]]
changed changed status ["130 %","130",0.65,true,true,[],false,[]]
changed release ["130 %","130",0.65,true,true,[1.3],false,["pointerup","change=130 focus=true","lostpointercapture"]]
return held ["130 %","130",1,true,true,[],false,["pointerdown","input","input","input","input"]]
return start ["100 %","100",1,true,true,[],false,["input","input","input","input"]]
return release ["100 %","100",1,true,true,[],false,["pointerup","lostpointercapture"]]
firefox 160.0
start-new-status held ["125 %","125",1,true,true,[],false,["pointerdown","input","input","input","input"]]
start-new-status start ["100 %","100",0.65,true,true,[],false,["input","input","input","input"]]
start-new-status release ["65 %","65",0.65,true,true,[],false,["pointerup"]]
start-new-status step ["70 %","70",0.65,true,true,[0.7],false,["keydown","input","change=70 focus=true"]]
changed held ["125 %","125",1,true,true,[],false,["pointerdown","input","input","input","input"]]
changed changed status ["125 %","125",0.65,true,true,[],false,[]]
changed release ["125 %","125",0.65,true,true,[1.25],false,["pointerup","change=125 focus=true"]]
return held ["125 %","125",1,true,true,[],false,["pointerdown","input","input","input","input"]]
return start ["100 %","100",1,true,true,[],false,["input","input","input","input"]]
return release ["100 %","100",1,true,true,[],false,["pointerup"]]
```
