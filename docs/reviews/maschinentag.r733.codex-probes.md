# R733 · Gegenproben an `4e992dab` · Codex · 20. Dezember 2026

Arbeitsbaum `~/lcnc-suite-f729`, Ast `feat/speeds-c-f729`. Alle
Browserproben unter der Projektsperre, mit lokalem Übergabeempfänger
und gesperrten Netzanforderungen. Keine Verbindung zum Gateway oder
zur Maschine. Die Zahlen in den Übergabelisten sind Faktoren für
den Spindel-Override.

## MT-I190 und MT-I191

Die [R732-Probe](maschinentag.r732.codex-probes.md) ohne `pre`
und die [R731-Fokusprobe](maschinentag.r731.codex-probes.md) am neuen
Kopf ergeben die folgenden Übergaben.

| Versuch | Chromium 148 | Firefox 160 |
|---|---|---|
| Geänderter Zug, Loslassen | 1,30 | 1,25 |
| Tab während des Zugs, weiterziehen, loslassen | keine | keine |
| Nach Tab mit Umschalt+Tab zurück, Umschalt, weiterziehen und loslassen | keine | keine |
| Dieselbe Folge mit Pfeil rechts nach der Rückkehr | nur 1,05 | nur 1,05 |
| Zurück auf 100 %, Status 65 % vor dem Loslassen, dann Pfeil rechts | erst beim Pfeil 0,70 | erst beim Pfeil 0,70 |
| Geänderter Zug über neuem Status 65 % | 1,30 | 1,25 |
| In anderer Seite loslassen, zurück, Status 65 %, Pfeil rechts, mit und ohne Rückkehr auf 100 % vor dem Wechsel | nur 0,70 | nur 0,70 |

Die ergänzende Probe unten lädt auch `src/style.css`. Start bei 97 %
mit nativ gerundetem Daumen 95 %, wegziehen, zurück auf 95 %, neuer
Status 65 %, loslassen. Die Zeile folgt 65 % ohne Übergabe. Mit dem
Regler aus `7fa6e542` ging in beiden Browsern 0,95 hinaus. Beim
Pfeil im `change` des Loslassens geben beide Browser für den Zug auf
115 % unmittelbar 1,20 aus, der nächste echte Pfeil ergibt 1,25.

## MT-I192 · Zwei Zeiger auf demselben Regler

Chromium mit `hasTouch`, Maus über Playwright und Finger über
`Input.dispatchTouchEvent`. Jeder Fall beginnt mit leerer Liste in
einem neuen Browserkontext. Linke bzw. rechte Maustaste genau auf dem
Daumen bei 100 % drücken und halten. Zweiter Kontakt am selben Punkt.
**Nur den Finger** 60 CSS-Pixel nach rechts bewegen. Nach dem
Loslassen der Maus läuft eine weitere Timer-Aufgabe vor der Ablesung.
Erst danach wird der Touch-Zug abgebrochen. `touch-left` und
`touch-right` kehren die Reihenfolge der beiden Druckereignisse um.

| Variante | Bei Maus-up nach dem Timer | Nach Touch-Abbruch |
|---|---|---|
| Maus allein, unbewegt | keine Übergabe | entfällt |
| Touch allein | entfällt | keine Übergabe |
| Links oder rechts zuerst, Finger zieht | 1,25 bei weiter erfasstem Finger | 1,25 bleibt |
| Finger zuerst, links oder rechts dazu, Finger zieht | 1,25 bei weiter erfasstem Finger | 1,25 bleibt |
| Maus auf 115 %, dann Finger auf 125 % | 1,25 bei weiter erfasstem Finger | 1,25 bleibt |

Bei den vier unbewegten Mausfällen tritt kein natives `input` und
kein `change` auf. Die Maus hat keinen neuen Wert gewählt. Nur
`mouse1.pointerup` ist bisher eingetroffen. Beim Fall `touch-release`
wird zur Kontrolle zuerst der Finger regulär losgelassen. Erst sein
`pointerup` übergibt 1,25, das spätere Loslassen der Maus nichts mehr.

Für den Vergleich ersetzt die Probe nur `MachineSlider.vue` im
Compiler. Bei `7fa6e542` zeigt schon `left-touch` wie am Kopf 1,25.
Bei `6650a50b` bleiben die vier Listen mit ruhender Maus leer.
Damit betrifft der Befund die Übernahme des gemeinsamen Entwurfs
beim Loslassen der Maus, unabhängig vom neuen Tastenschritt.

## Wiederholung

In `~/lcnc-suite-f729/lcnc-webui`. 106/106 Vitest, 112/112 pytest.

```sh
node_modules/.bin/vitest run --configLoader runner --no-cache --maxWorkers 1 src/sliderGesture.test.ts src/pendingRate.test.ts src/overrideRate.test.ts src/viewer/toolOffsetState.test.ts src/inputSession.test.ts src/controlInventory.test.ts src/inventory/webAtoms.test.ts
(cd .. && ~/lcnc-suite/lcnc-gateway/.venv/bin/python3 -B -m pytest -p no:cacheprovider -q scripts/inventory/test_inventory.py scripts/inventory/test_coverage.py)

probe=$(mktemp --suffix=.cjs)
cat > "$probe" <<'JS'
const req=require('node:module').createRequire(process.cwd()+'/package.json')
const fs=require('node:fs'),{parse,compileScript}=req('@vue/compiler-sfc'),esbuild=req('esbuild')
async function main(){
const pre=process.argv.includes('pre') || process.argv.includes('older')
const ref=process.argv.includes('older')?'6650a50b':'7fa6e542'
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
api.onLoad({filter:/\.vue$/},({path})=>({contents:compileScript(parse(pre&&path.endsWith('/MachineSlider.vue')?require('node:child_process').execFileSync('git',['show',ref+':lcnc-webui/src/MachineSlider.vue'],{encoding:'utf8'}):fs.readFileSync(path,'utf8'),{filename:path}).descriptor,{inlineTemplate:true,id:'probe'}).content,loader:'ts'}))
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
for (const mode of (name==="chromium"?["touch","idle-mouse","left-touch","right-touch","touch-left","touch-right","mouse-touch","touch-mouse","touch-release","off-grid","mods","timer"]:["off-grid","mods","timer"])){
const ctx=await browser.newContext({hasTouch:mode.includes("touch")})
try{
const page=await ctx.newPage()
page.setDefaultTimeout(3000)
page.on("pageerror",e=>console.error(e.message))
await ctx.route("**/*",route=>route.abort())
await page.setContent('<div id="app"></div>')
await page.addStyleTag({content:fs.readFileSync('src/style.css','utf8')+'\n.speedsStrip{width:390px} '})
await page.addScriptTag({content:b.outputFiles[0].text})
const other=await ctx.newPage()
await other.setContent('<div>Another tab</div>')
await page.bringToFront()
if(name==="chromium"){
 for(const p of [page,other])await (await ctx.newCDPSession(p)).send("Emulation.setFocusEmulationEnabled",{enabled:false})
}
const input=page.locator('input[aria-label="Spindle override"]')
await page.evaluate(()=>{st.value.spindle_override_enabled=true;st.value.spindle_override=1})
await input.focus();await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))))
const box=await input.boundingBox(),x=box.x+box.width/2,y=box.y+box.height/2
await input.evaluate(input=>{
 window.fingerId=null;input.addEventListener('pointerdown',e=>{if(e.pointerType==='touch')window.fingerId=e.pointerId})
 window.events=[];window.addEventListener("blur",e=>events.push("capture blur "+(e.target===window?"window":e.target===input?"input":"other")),true)
 for(const t of ['blur','focus','visibilitychange','pointerdown','pointerup','pointercancel','lostpointercapture','change','keydown','input']){
   window.addEventListener(t,e=>{if((e.type==='blur'||e.type==='focus')&&![window,input].includes(e.target))return
   events.push((e.pointerType?e.pointerType+e.pointerId+'.':'')+(e.target===window?'window.':'')+t+(e.defaultPrevented?'!':'')+(e.type==="change"?"="+input.value+" focus="+document.hasFocus():""))})
 }
 window.getStatus=()=>[input.closest(".rateRow").querySelector(".rateValue").textContent,input.value,st.value.spindle_override,document.hasFocus(),document.activeElement===input,calls,window.fingerId!=null&&input.hasPointerCapture(window.fingerId),events.splice(0)]
})
const see=async s=>console.log(mode,s,JSON.stringify(await page.evaluate(()=>getStatus())))
const task=()=>page.evaluate(()=>new Promise(r=>setTimeout(r,0)))
if(mode==='idle-mouse'){
 await page.mouse.move(x,y);await page.mouse.down();await page.mouse.up();await task();await see("up")
}else if(mode.includes("touch")){
 const cdp=await ctx.newCDPSession(page)
 const touch=async(type,dx)=>cdp.send('Input.dispatchTouchEvent',{type,touchPoints:dx==null?[]:[{x:x+dx,y,id:1}]})
 const mouse=async()=>{await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(x+34,y,{steps:4});await see("mouse")}
 if(mode.startsWith('mouse-'))await mouse()
 const button=mode.includes('right')?'right':'left'
 if(['left-touch','right-touch','touch-release'].includes(mode)){
  await page.mouse.move(x,y);await page.mouse.down({button});await see('down')
 }
 await touch("touchStart",0)
 if(['touch-left','touch-right'].includes(mode)){
  await page.mouse.move(x,y);await page.mouse.down({button});await see('down')
 }
 await touch("touchMove",60)
 await see("touch-held")

 if(mode==="touch-mouse")await mouse()
 if(mode==="touch-release"){await touch("touchEnd");await task();await see("touch-up")}
 if(mode!=="touch"){await page.mouse.up({button});await task();await see("mouse-up")}
 if(mode!=="touch-release"){await touch("touchCancel");await task();await see("cancel")}
}else if(mode==="off-grid"){
 await page.evaluate(()=>st.value.spindle_override=.97)
 await see('start')
 const px=box.x+8+(box.width-16)*.45
 await page.mouse.move(px,y);await page.mouse.down();await page.mouse.move(x+34,y,{steps:4})
 await page.mouse.move(px,y,{steps:4});await see("moved-back")
 await page.evaluate(()=>st.value.spindle_override=.65)
 await page.mouse.up();await task();await see("release")
}else if(mode==="timer"){
 await input.evaluate(el=>el.addEventListener("change",()=>el.dispatchEvent(new KeyboardEvent("keydown",{key:'ArrowRight',bubbles:true,cancelable:true})),{once:true}))
 await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(x+34,y,{steps:4});await see("held")
 await page.mouse.up();await task();await see("release")
 await page.keyboard.press('ArrowRight');await see('next')
}else if(mode==="mods"){
 await page.evaluate(()=>st.value.spindle_override=.97)
 await see('init')
 for(const key of ["Control+ArrowRight","Meta+ArrowRight","Alt+ArrowUp","Shift+ArrowLeft"]){
  await page.keyboard.press(key);await see(key)
 }

}
}finally{await ctx.close()}
}
}finally{await browser.close()}
}
}
main().catch(e=>{console.error(e);process.exitCode=1})
JS
python3 -I ../scripts/test_support/heavy_lock.py --who Codex-R733 --wait 2 -- xvfb-run -a node "$probe"
python3 -I ../scripts/test_support/heavy_lock.py --who Codex-R733 --wait 2 -- xvfb-run -a node "$probe" pre
python3 -I ../scripts/test_support/heavy_lock.py --who Codex-R733 --wait 2 -- xvfb-run -a node "$probe" older
```

## Mitschrieb

Je Fall und Schritt folgen Zeilentext, Daumenwert, Rohfaktor,
Dokumentfokus, Fokus am Regler, bisherige Übergaben, aktive Erfassung
des **Touch**-Zeigers und Ereignisse seit der letzten Ablesung.
`keydown!` bedeutet, dass der Browserstandard verhindert wurde.

### Kopf `4e992dab`

```text
chromium 148.0.7778.0
touch touch-held ["125 %","125",1,true,true,[],true,["touch2.pointerdown"]]
touch cancel ["100 %","100",1,true,true,[],false,["touch2.pointercancel","touch2.lostpointercapture"]]
idle-mouse up ["100 %","100",1,true,true,[],false,["mouse1.pointerdown","mouse1.pointerup","mouse1.lostpointercapture"]]
left-touch down ["100 %","100",1,true,true,[],false,["mouse1.pointerdown"]]
left-touch touch-held ["125 %","125",1,true,true,[],true,["touch2.pointerdown"]]
left-touch mouse-up ["125 %","125",1,true,true,[1.25],true,["mouse1.pointerup","mouse1.lostpointercapture"]]
left-touch cancel ["125 %","125",1,true,true,[1.25],false,["touch2.pointercancel","touch2.lostpointercapture"]]
right-touch down ["100 %","100",1,true,true,[],false,["mouse1.pointerdown"]]
right-touch touch-held ["125 %","125",1,true,true,[],true,["touch2.pointerdown"]]
right-touch mouse-up ["125 %","125",1,true,true,[1.25],true,["mouse1.pointerup"]]
right-touch cancel ["125 %","125",1,true,true,[1.25],false,["touch2.pointercancel","touch2.lostpointercapture"]]
touch-left down ["100 %","100",1,true,true,[],true,["touch2.pointerdown","mouse1.pointerdown"]]
touch-left touch-held ["125 %","125",1,true,true,[],true,[]]
touch-left mouse-up ["125 %","125",1,true,true,[1.25],true,["mouse1.pointerup","mouse1.lostpointercapture"]]
touch-left cancel ["125 %","125",1,true,true,[1.25],false,["touch2.pointercancel","touch2.lostpointercapture"]]
touch-right down ["100 %","100",1,true,true,[],true,["touch2.pointerdown","mouse1.pointerdown"]]
touch-right touch-held ["125 %","125",1,true,true,[],true,[]]
touch-right mouse-up ["125 %","125",1,true,true,[1.25],true,["mouse1.pointerup"]]
touch-right cancel ["125 %","125",1,true,true,[1.25],false,["touch2.pointercancel","touch2.lostpointercapture"]]
mouse-touch mouse ["115 %","115",1,true,true,[],false,["mouse1.pointerdown","input","input","input"]]
mouse-touch touch-held ["125 %","125",1,true,true,[],true,["touch2.pointerdown"]]
mouse-touch mouse-up ["125 %","125",1,true,true,[1.25],true,["mouse1.pointerup","change=125 focus=true","mouse1.lostpointercapture"]]
mouse-touch cancel ["125 %","125",1,true,true,[1.25],false,["touch2.pointercancel","touch2.lostpointercapture"]]
touch-mouse touch-held ["125 %","125",1,true,true,[],true,["touch2.pointerdown"]]
touch-mouse mouse ["115 %","115",1,true,true,[],true,["mouse1.pointerdown","input","input","input","input"]]
touch-mouse mouse-up ["115 %","115",1,true,true,[1.15],true,["mouse1.pointerup","change=115 focus=true","mouse1.lostpointercapture"]]
touch-mouse cancel ["115 %","115",1,true,true,[1.15],false,["touch2.pointercancel","touch2.lostpointercapture"]]
touch-release down ["100 %","100",1,true,true,[],false,["mouse1.pointerdown"]]
touch-release touch-held ["125 %","125",1,true,true,[],true,["touch2.pointerdown"]]
touch-release touch-up ["125 %","125",1,true,true,[1.25],false,["touch2.pointerup","touch2.lostpointercapture"]]
touch-release mouse-up ["125 %","125",1,true,true,[1.25],false,["mouse1.pointerup","mouse1.lostpointercapture"]]
off-grid start ["97 %","95",0.97,true,true,[],false,[]]
off-grid moved-back ["95 %","95",0.97,true,true,[],false,["mouse1.pointerdown","input","input","input","input","input","input","input","input"]]
off-grid release ["65 %","65",0.65,true,true,[],false,["mouse1.pointerup","mouse1.lostpointercapture"]]
mods init ["97 %","95",0.97,true,true,[],false,[]]
mods Control+ArrowRight ["100 %","100",0.97,true,true,[1],false,["keydown","keydown","input","change=100 focus=true"]]
mods Meta+ArrowRight ["105 %","105",0.97,true,true,[1,1.05],false,["keydown","keydown","input","change=105 focus=true"]]
mods Alt+ArrowUp ["110 %","110",0.97,true,true,[1,1.05,1.1],false,["keydown","keydown","input","change=110 focus=true"]]
mods Shift+ArrowLeft ["105 %","105",0.97,true,true,[1,1.05,1.1,1.05],false,["keydown","keydown!"]]
timer held ["115 %","115",1,true,true,[],false,["mouse1.pointerdown","input","input","input"]]
timer release ["120 %","120",1,true,true,[1.2],false,["mouse1.pointerup","keydown!","change=120 focus=true","mouse1.lostpointercapture"]]
timer next ["125 %","125",1,true,true,[1.2,1.25],false,["keydown!"]]
firefox 160.0
off-grid start ["97 %","95",0.97,true,true,[],false,[]]
off-grid moved-back ["95 %","95",0.97,true,true,[],false,["mouse0.pointerdown","input","input","input","input","input","input","input","input"]]
off-grid release ["65 %","65",0.65,true,true,[],false,["mouse0.pointerup"]]
mods init ["97 %","95",0.97,true,true,[],false,[]]
mods Control+ArrowRight ["97 %","95",0.97,true,true,[],false,["keydown","keydown"]]
mods Meta+ArrowRight ["97 %","95",0.97,true,true,[],false,["keydown","keydown"]]
mods Alt+ArrowUp ["97 %","95",0.97,true,true,[],false,["keydown","keydown"]]
mods Shift+ArrowLeft ["95 %","95",0.97,true,true,[0.95],false,["keydown","keydown!"]]
timer held ["115 %","115",1,true,true,[],false,["mouse0.pointerdown","input","input","input"]]
timer release ["120 %","120",1,true,true,[1.2],false,["mouse0.pointerup","keydown!","change=120 focus=true"]]
timer next ["125 %","125",1,true,true,[1.2,1.25],false,["keydown!"]]
```

### Auszug mit Regler aus `7fa6e542`

```text
chromium 148.0.7778.0
left-touch down ["100 %","100",1,true,true,[],false,["mouse1.pointerdown"]]
left-touch touch-held ["125 %","125",1,true,true,[],true,["touch2.pointerdown"]]
left-touch mouse-up ["125 %","125",1,true,true,[1.25],true,["mouse1.pointerup","mouse1.lostpointercapture"]]
left-touch cancel ["125 %","125",1,true,true,[1.25],false,["touch2.pointercancel","touch2.lostpointercapture"]]
right-touch down ["100 %","100",1,true,true,[],false,["mouse1.pointerdown"]]
right-touch touch-held ["125 %","125",1,true,true,[],true,["touch2.pointerdown"]]
right-touch mouse-up ["125 %","125",1,true,true,[1.25],true,["mouse1.pointerup"]]
right-touch cancel ["125 %","125",1,true,true,[1.25],false,["touch2.pointercancel","touch2.lostpointercapture"]]
off-grid release ["95 %","95",0.65,true,true,[0.95],false,["mouse1.pointerup","mouse1.lostpointercapture"]]
timer release ["115 %","115",1,true,true,[1.15],false,["mouse1.pointerup","keydown","change=115 focus=true","mouse1.lostpointercapture"]]
firefox 160.0
off-grid release ["95 %","95",0.65,true,true,[0.95],false,["mouse0.pointerup"]]
timer release ["115 %","115",1,true,true,[1.15],false,["mouse0.pointerup","keydown","change=115 focus=true"]]
```

### Auszug mit Regler aus `6650a50b`

```text
chromium 148.0.7778.0
left-touch down ["100 %","100",1,true,true,[],false,["mouse1.pointerdown"]]
left-touch touch-held ["125 %","125",1,true,true,[],true,["touch2.pointerdown"]]
left-touch mouse-up ["100 %","100",1,true,true,[],true,["mouse1.pointerup","mouse1.lostpointercapture"]]
left-touch cancel ["100 %","100",1,true,true,[],false,["touch2.pointercancel","touch2.lostpointercapture"]]
right-touch down ["100 %","100",1,true,true,[],false,["mouse1.pointerdown"]]
right-touch touch-held ["125 %","125",1,true,true,[],true,["touch2.pointerdown"]]
right-touch mouse-up ["100 %","100",1,true,true,[],true,["mouse1.pointerup"]]
right-touch cancel ["100 %","100",1,true,true,[],false,["touch2.pointercancel","touch2.lostpointercapture"]]
touch-left down ["100 %","100",1,true,true,[],true,["touch2.pointerdown","mouse1.pointerdown"]]
touch-left touch-held ["125 %","125",1,true,true,[],true,[]]
touch-left mouse-up ["100 %","100",1,true,true,[],true,["mouse1.pointerup","mouse1.lostpointercapture"]]
touch-left cancel ["100 %","100",1,true,true,[],false,["touch2.pointercancel","touch2.lostpointercapture"]]
touch-right down ["100 %","100",1,true,true,[],true,["touch2.pointerdown","mouse1.pointerdown"]]
touch-right touch-held ["125 %","125",1,true,true,[],true,[]]
touch-right mouse-up ["100 %","100",1,true,true,[],true,["mouse1.pointerup"]]
touch-right cancel ["100 %","100",1,true,true,[],false,["touch2.pointercancel","touch2.lostpointercapture"]]
```
