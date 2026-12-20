# R734 · Gegenproben an `53d49ea2` · Codex · 20. Dezember 2026

Lokale Chromium- und Firefox-Proben in `~/lcnc-suite-f729/lcnc-webui`
unter der Projektsperre. Es gelten die Grenzen der
[R733-Probe](maschinentag.r733.codex-probes.md). Die Spindelzeile hat
eine offene Override-Berechtigung. Die Liste zählt die an den lokalen
Empfänger übergebenen Faktoren. Kein Gateway und keine Maschine.

## MT-I192

Wiederholung des R733-Skripts am neuen Kopf. Chromium 148 übergibt
in allen vier Fällen mit unbewegter Maus weder beim Loslassen der
Maus noch beim nachfolgenden Touch-Abbruch einen Wert. Beim bewegten
Mauszeiger mit Vorrang geht einmal 1,15 hinaus. Mit Vorrang des Fingers
bleibt dessen Anzeige bei 125 % bis zum Abbruch, die Liste bleibt leer.
Nach dem Abbruch funktionieren beide Eingabearten wieder. Die
Zusatzprobe unten erhält bei beiden Druckreihenfolgen genau
`[1.25, 0.85]` für den nächsten Touch-Zug und den nächsten Mauszug.

In Chromium und Firefox 160 ergibt die Rückkehr zum gerundeten
Startwert über neuem Status 65 % keine Übergabe. Die Taste im
`change` beim Loslassen macht aus 115 % genau eine Übergabe von 1,20.

## MT-I193 · Gerätewechsel nach verlorenem Loslassen

Die Zusatzprobe verwendet zwei lokale Seiten in Chromium mit
abgeschalteter Fokusemulation. Maus über Playwright, Stift und
Finger über CDP. Pro Fall ein neuer Browserkontext. Auf Seite A
drücken, auf Seite B loslassen, zu A zurückkehren. Auf A sind der
Fokusverlust und die Rückkehr zu sehen. Das `pointerup` des ersten
Geräts fehlt dort. Der Pfeil rechts auf A übergibt 1,05 und die
Probe übernimmt 1,05 als Status. Dann zweimal mit dem jeweils anderen
Gerät ziehen. Die Spalten zeigen nur diese beiden neuen Züge.

| Fall | `53d49ea2` | Regler aus `4e992dab` |
|---|---|---|
| `pen-tab` Stift auf B loslassen, dann Maus auf A | keine Übergabe | 1,15 und 0,85 |
| `mouse-tab` Maus auf B loslassen, dann Stift auf A | keine Übergabe | 1,15 und 0,85 |
| `pen-touch-tab` Finger zuerst, Stift dazu, Touch abbrechen, Stift auf B loslassen, dann Maus auf A | keine Übergabe | 1,15 und 0,85 |

Bei allen drei Folgen bleibt die Anzeige während der zwei Züge am
Kopf auf 105 %. Das Eingabefeld erhält jeweils `pointerdown`, native
`input` und `pointerup`. Danach wieder mit der ursprünglichen ID
drücken und loslassen. Sie übergibt 1,10, das andere Gerät im
Anschluss 0,80. Derselbe Effekt auch ohne den Pfeil und dessen
Statusbestätigung im ersten Durchgang.

Bei `pen-blur` und `mouse-blur` wird das Fenster-`blur` synthetisch
ausgelöst, das Loslassen kommt auf A an. Beide Folgezüge kommen durch.
Bei `two-native` überschneiden sich Stift und Maus tatsächlich auf A.
Beide Loslassereignisse kommen dort an. Während der Überschneidung
geht nichts hinaus und die anschließenden Züge funktionieren.

## Wiederholung

106/106 Vitest. Ohne Argument läuft die Browserprobe am Kopf, mit
`pre` ersetzt der Compiler nur `MachineSlider.vue` durch den Vorgänger.

```sh
node_modules/.bin/vitest run --configLoader runner --no-cache --maxWorkers 1 src/sliderGesture.test.ts src/pendingRate.test.ts src/overrideRate.test.ts src/viewer/toolOffsetState.test.ts src/inputSession.test.ts src/controlInventory.test.ts src/inventory/webAtoms.test.ts

probe=$(mktemp --suffix=.cjs)
cat > "$probe" <<'JS'
const req=require('node:module').createRequire(process.cwd()+'/package.json')
const fs=require('node:fs'),{parse,compileScript}=req('@vue/compiler-sfc'),esbuild=req('esbuild')
async function main(){
const pre=process.argv.includes('pre')
const ref='4e992dab'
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
for(const name of ["chromium"]){
const browser=await req("playwright")[name].launch(name==="firefox"?
 {headless:true,channel:"moz-firefox",executablePath:require("node:child_process").execFileSync("python3",["-B","../scripts/fetch_firefox.py","path"],{encoding:"utf8"}).trim(),
 env:Object.fromEntries(Object.entries(process.env).filter(([k])=>!["DISPLAY","WAYLAND_DISPLAY"].includes(k)))}:{headless:false})
try{
console.log(name,browser.version())
for (const mode of ["touch-first","mouse-first","pen-tab","mouse-tab","pen-touch-tab","pen-blur","mouse-blur","two-native"]){
const ctx=await browser.newContext({hasTouch:true})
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
 for(const t of ['blur','focus','visibilitychange','pointerdown','pointerup','mousedown','mouseup','pointercancel','lostpointercapture','change','keydown','input']){
   window.addEventListener(t,e=>{if((e.type==='blur'||e.type==='focus')&&![window,input].includes(e.target))return
   events.push((e.type==='pointerdown'&&e.target!==input?'other:':'')+(e.pointerType?e.pointerType+e.pointerId+'.':'')+(e.target===window?'window.':'')+t+(e.defaultPrevented?'!':'')+(e.type==="change"?"="+input.value+" focus="+document.hasFocus():""))})
 }
 window.getStatus=()=>[input.closest(".rateRow").querySelector(".rateValue").textContent,input.value,st.value.spindle_override,document.hasFocus(),document.activeElement===input,calls,window.fingerId!=null&&input.hasPointerCapture(window.fingerId),events.splice(0)]
})
const see=async s=>console.log(mode,s,JSON.stringify(await page.evaluate(()=>getStatus())))
const task=()=>page.evaluate(()=>new Promise(r=>setTimeout(r,0)))
const cdp=await ctx.newCDPSession(page)
const cdp2=await ctx.newCDPSession(other)
const pointer=async(p,type,dx=0,target=cdp)=>{
 if(p==='mouse'){
   const m=(target===cdp?page:other).mouse
   if(type==='mousePressed'){await m.move(x+dx,y);await m.down()}
   else if(type==='mouseMoved')await m.move(x+dx,y,{steps:3})
   else await m.up()
   return
 }
 const pen=(kind,button,buttons)=>target.send('Input.dispatchMouseEvent',{type:kind,pointerType:'pen',x:x+dx,y,button,buttons,clickCount:kind==='mouseMoved'?0:1})
 if(type==='mousePressed')await pen('mouseMoved','none',0)
 await pen(type,'left',type==='mouseReleased'?0:1)
}
const touch=async(type,dx)=>cdp.send('Input.dispatchTouchEvent',{type,touchPoints:dx==null?[]:[{x:x+dx,y,id:1}]})
const first=mode.startsWith("mouse")?"mouse":"pen"
const second=first==="mouse"?"pen":"mouse"
if(mode.endsWith("-first")){
 const move=async(dx)=>{
  await pointer('mouse','mousePressed');await pointer('mouse','mouseMoved',dx)
  await pointer('mouse','mouseReleased',dx);await task()
 }
 if(mode==='touch-first')await touch('touchStart',0)
 await pointer('mouse','mousePressed')
 if(mode==='mouse-first')await touch('touchStart',0)
 await touch('touchMove',60)
 await pointer('mouse','mouseReleased')
 await task();await see('mouse-up')
 await touch('touchCancel');await task();await see('cancel')
 await touch('touchStart',0);await touch('touchMove',60);await touch('touchEnd')
 await task();await see('fresh-touch')
 await move(-35);await see('fresh-mouse')
 continue
}
if(mode.includes("touch"))await touch("touchStart",0)
await pointer(first,"mousePressed",20);await pointer(first,"mouseMoved",45);await see("held")
if(mode.includes("touch"))await touch("touchCancel")
if(mode.endsWith("-tab")){
 await other.bringToFront()
 await other.waitForFunction(()=>document.hasFocus())
 await pointer(first,"mouseReleased",45,cdp2)
 await page.bringToFront()
 await page.waitForFunction(()=>document.hasFocus())
}else if(mode.endsWith("-blur")){
 await page.evaluate(()=>window.dispatchEvent(new Event("blur")))
 await pointer(first,"mouseReleased",45)
}else if(mode==="two-native"){
 await pointer(second,"mousePressed")
 await pointer(second,"mouseMoved",-30)
 await pointer(second,"mouseReleased",-30)
 await pointer(first,"mouseReleased",45)
}else await pointer(first,"mouseReleased",45)
await task();await see("back")
if(mode.endsWith("-tab")){
 await input.focus();await page.keyboard.press("ArrowRight");await see("key")
 await page.evaluate(()=>{st.value.spindle_override=1.05;adopt(performance.timeOrigin+performance.now())})
 await task()
}
for(const [type,dx] of [[second,35],[second,-30],[first,25],[second,-40]]){
 await pointer(type,"mousePressed",dx*.75);await pointer(type,"mouseMoved",dx);await see(type+"-held")
 await pointer(type,"mouseReleased",dx);await task();await see(type+"-up")
}
}finally{await ctx.close()}
}
}finally{await browser.close()}
}
}
main().catch(e=>{console.error(e);process.exitCode=1})
JS
python3 -I ../scripts/test_support/heavy_lock.py --who Codex-R734 --wait 2 -- xvfb-run -a node "$probe"
python3 -I ../scripts/test_support/heavy_lock.py --who Codex-R734 --wait 2 -- xvfb-run -a node "$probe" pre
```

## Auszüge aus den Mitschrieben

Je Fall und Schritt folgen Zeilentext, Daumenwert, Rohfaktor,
Dokumentfokus, Fokus am Regler, bisherige Übergaben, aktive Erfassung
des Touch-Zeigers und Ereignisse seit der letzten Ablesung.

### Kopf `53d49ea2`

```text
chromium 148.0.7778.0
touch-first mouse-up ["125 %","125",1,true,true,[],true,["touch2.pointerdown","mouse1.pointerdown","mousedown","mouse1.pointerup","mouseup","mouse1.lostpointercapture"]]
touch-first cancel ["100 %","100",1,true,true,[],false,["touch2.pointercancel","touch2.lostpointercapture"]]
touch-first fresh-touch ["125 %","125",1,true,true,[1.25],false,["touch3.pointerdown","touch3.pointerup","touch3.lostpointercapture"]]
touch-first fresh-mouse ["85 %","85",1,true,true,[1.25,0.85],false,["mouse1.pointerdown","mousedown","input","input","input","input","mouse1.pointerup","mouseup","change=85 focus=true","mouse1.lostpointercapture"]]
mouse-first mouse-up ["100 %","100",1,true,true,[],false,["mouse1.pointerdown","mousedown","touch2.pointerdown","mouse1.pointerup","mouseup","mouse1.lostpointercapture"]]
mouse-first cancel ["100 %","100",1,true,true,[],false,["touch2.pointercancel","touch2.lostpointercapture"]]
mouse-first fresh-touch ["125 %","125",1,true,true,[1.25],false,["touch3.pointerdown","touch3.pointerup","touch3.lostpointercapture"]]
mouse-first fresh-mouse ["85 %","85",1,true,true,[1.25,0.85],false,["mouse1.pointerdown","mousedown","input","input","input","input","mouse1.pointerup","mouseup","change=85 focus=true","mouse1.lostpointercapture"]]
pen-tab held ["110 %","110",1,true,true,[],false,["pen2.pointerdown","mousedown","input"]]
pen-tab back ["100 %","100",1,true,true,[],false,["change=110 focus=false","capture blur input","capture blur window","window.blur","window.focus"]]
pen-tab key ["105 %","105",1,true,true,[1.05],false,["keydown!"]]
pen-tab mouse-held ["105 %","105",1.05,true,true,[1.05],false,["mouse1.pointerdown","mousedown","input","input","input","input"]]
pen-tab mouse-up ["105 %","105",1.05,true,true,[1.05],false,["mouse1.pointerup","mouseup","mouse1.lostpointercapture"]]
pen-tab mouse-held ["105 %","105",1.05,true,true,[1.05],false,["mouse1.pointerdown","mousedown","input","input","input","input"]]
pen-tab mouse-up ["105 %","105",1.05,true,true,[1.05],false,["mouse1.pointerup","mouseup","mouse1.lostpointercapture"]]
pen-tab pen-held ["110 %","110",1.05,true,true,[1.05],false,["pen2.pointerdown","mousedown","input"]]
pen-tab pen-up ["110 %","110",1.05,true,true,[1.05,1.1],false,["pen2.pointerup","mouseup","change=110 focus=true"]]
pen-tab mouse-held ["80 %","80",1.05,true,true,[1.05,1.1],false,["mouse1.pointerdown","mousedown","input","input"]]
pen-tab mouse-up ["80 %","80",1.05,true,true,[1.05,1.1,0.8],false,["mouse1.pointerup","mouseup","change=80 focus=true","mouse1.lostpointercapture"]]
mouse-tab held ["120 %","120",1,true,true,[],false,["mouse1.pointerdown","mousedown","input","input","input"]]
mouse-tab back ["100 %","100",1,true,true,[],false,["change=120 focus=false","capture blur input","capture blur window","window.blur","mouse1.lostpointercapture","window.focus"]]
mouse-tab key ["105 %","105",1,true,true,[1.05],false,["keydown!"]]
mouse-tab pen-held ["105 %","105",1.05,true,true,[1.05],false,["pen2.pointerdown","mousedown","input"]]
mouse-tab pen-up ["105 %","105",1.05,true,true,[1.05],false,["pen2.pointerup","mouseup"]]
mouse-tab pen-held ["105 %","105",1.05,true,true,[1.05],false,["pen2.pointerdown","mousedown","input","input"]]
mouse-tab pen-up ["105 %","105",1.05,true,true,[1.05],false,["pen2.pointerup","mouseup","mouse1.lostpointercapture"]]
mouse-tab mouse-held ["110 %","110",1.05,true,true,[1.05],false,["mouse1.pointerdown","mousedown","input"]]
mouse-tab mouse-up ["110 %","110",1.05,true,true,[1.05,1.1],false,["mouse1.pointerup","mouseup","change=110 focus=true","mouse1.lostpointercapture"]]
mouse-tab pen-held ["80 %","80",1.05,true,true,[1.05,1.1],false,["pen2.pointerdown","mousedown","input","input"]]
mouse-tab pen-up ["80 %","80",1.05,true,true,[1.05,1.1,0.8],false,["pen2.pointerup","mouseup","change=80 focus=true"]]
pen-touch-tab held ["100 %","100",1,true,true,[],true,["touch2.pointerdown","pen3.pointerdown","mousedown","input"]]
pen-touch-tab back ["100 %","100",1,true,true,[],false,["touch2.pointercancel","touch2.lostpointercapture","capture blur input","capture blur window","window.blur","window.focus"]]
pen-touch-tab key ["105 %","105",1,true,true,[1.05],false,["keydown!"]]
pen-touch-tab mouse-held ["105 %","105",1.05,true,true,[1.05],false,["mouse1.pointerdown","mousedown","input","input","input","input"]]
pen-touch-tab mouse-up ["105 %","105",1.05,true,true,[1.05],false,["mouse1.pointerup","mouseup","mouse1.lostpointercapture"]]
pen-touch-tab mouse-held ["105 %","105",1.05,true,true,[1.05],false,["mouse1.pointerdown","mousedown","input","input","input","input"]]
pen-touch-tab mouse-up ["105 %","105",1.05,true,true,[1.05],false,["mouse1.pointerup","mouseup","mouse1.lostpointercapture"]]
pen-touch-tab pen-held ["110 %","110",1.05,true,true,[1.05],false,["pen3.pointerdown","mousedown","input"]]
pen-touch-tab pen-up ["110 %","110",1.05,true,true,[1.05,1.1],false,["pen3.pointerup","mouseup","change=110 focus=true"]]
pen-touch-tab mouse-held ["80 %","80",1.05,true,true,[1.05,1.1],false,["mouse1.pointerdown","mousedown","input","input"]]
pen-touch-tab mouse-up ["80 %","80",1.05,true,true,[1.05,1.1,0.8],false,["mouse1.pointerup","mouseup","change=80 focus=true","mouse1.lostpointercapture"]]
pen-blur back ["100 %","100",1,true,true,[],false,["capture blur window","window.blur","pen2.pointerup","mouseup"]]
pen-blur mouse-up ["115 %","115",1,true,true,[1.15],false,["mouse1.pointerup","mouseup","change=115 focus=true","mouse1.lostpointercapture"]]
pen-blur mouse-up ["85 %","85",1,true,true,[1.15,0.85],false,["mouse1.pointerup","mouseup","change=85 focus=true","mouse1.lostpointercapture"]]
pen-blur pen-up ["110 %","110",1,true,true,[1.15,0.85,1.1],false,["pen2.pointerup","mouseup","change=110 focus=true"]]
pen-blur mouse-up ["80 %","80",1,true,true,[1.15,0.85,1.1,0.8],false,["mouse1.pointerup","mouseup","change=80 focus=true","mouse1.lostpointercapture"]]
mouse-blur back ["100 %","100",1,true,true,[],false,["capture blur window","window.blur","mouse1.pointerup","mouseup","mouse1.lostpointercapture"]]
mouse-blur pen-up ["115 %","115",1,true,true,[1.15],false,["pen2.pointerup","mouseup","change=115 focus=true"]]
mouse-blur pen-up ["85 %","85",1,true,true,[1.15,0.85],false,["pen2.pointerup","mouseup","change=85 focus=true"]]
mouse-blur mouse-up ["110 %","110",1,true,true,[1.15,0.85,1.1],false,["mouse1.pointerup","mouseup","change=110 focus=true","mouse1.lostpointercapture"]]
mouse-blur pen-up ["80 %","80",1,true,true,[1.15,0.85,1.1,0.8],false,["pen2.pointerup","mouseup","change=80 focus=true"]]
two-native back ["100 %","100",1,true,true,[],false,["mouse1.pointerdown","mousedown","input","input","input","mouse1.pointerup","mouseup","mouse1.lostpointercapture","pen2.pointerup","mouseup"]]
two-native mouse-up ["115 %","115",1,true,true,[1.15],false,["mouse1.pointerup","mouseup","change=115 focus=true","mouse1.lostpointercapture"]]
two-native mouse-up ["85 %","85",1,true,true,[1.15,0.85],false,["mouse1.pointerup","mouseup","change=85 focus=true","mouse1.lostpointercapture"]]
two-native mouse-up ["80 %","80",1,true,true,[1.15,0.85,1.1,0.8],false,["mouse1.pointerup","mouseup","change=80 focus=true","mouse1.lostpointercapture"]]
```

### Vergleich mit `MachineSlider.vue` aus `4e992dab`

```text
chromium 148.0.7778.0
pen-tab back ["100 %","100",1,true,true,[],false,["change=110 focus=false","capture blur input","capture blur window","window.blur","window.focus"]]
pen-tab key ["105 %","105",1,true,true,[1.05],false,["keydown!"]]
pen-tab mouse-up ["115 %","115",1.05,true,true,[1.05,1.15],false,["mouse1.pointerup","mouseup","change=115 focus=true","mouse1.lostpointercapture"]]
pen-tab mouse-up ["85 %","85",1.05,true,true,[1.05,1.15,0.85],false,["mouse1.pointerup","mouseup","change=85 focus=true","mouse1.lostpointercapture"]]
pen-tab pen-up ["110 %","110",1.05,true,true,[1.05,1.15,0.85,1.1],false,["pen2.pointerup","mouseup","change=110 focus=true"]]
pen-tab mouse-up ["80 %","80",1.05,true,true,[1.05,1.15,0.85,1.1,0.8],false,["mouse1.pointerup","mouseup","change=80 focus=true","mouse1.lostpointercapture"]]
mouse-tab back ["100 %","100",1,true,true,[],false,["change=120 focus=false","capture blur input","capture blur window","window.blur","mouse1.lostpointercapture","window.focus"]]
mouse-tab key ["105 %","105",1,true,true,[1.05],false,["keydown!"]]
mouse-tab pen-up ["115 %","115",1.05,true,true,[1.05,1.15],false,["pen2.pointerup","mouseup","change=115 focus=true"]]
mouse-tab pen-up ["85 %","85",1.05,true,true,[1.05,1.15,0.85],false,["pen2.pointerup","mouseup","change=85 focus=true"]]
mouse-tab mouse-up ["110 %","110",1.05,true,true,[1.05,1.15,0.85,1.1],false,["mouse1.pointerup","mouseup","change=110 focus=true","mouse1.lostpointercapture"]]
mouse-tab pen-up ["80 %","80",1.05,true,true,[1.05,1.15,0.85,1.1,0.8],false,["pen2.pointerup","mouseup","change=80 focus=true"]]
pen-touch-tab back ["100 %","100",1,true,true,[],false,["touch2.pointercancel","touch2.lostpointercapture","capture blur input","capture blur window","window.blur","window.focus"]]
pen-touch-tab key ["105 %","105",1,true,true,[1.05],false,["keydown!"]]
pen-touch-tab mouse-up ["115 %","115",1.05,true,true,[1.05,1.15],false,["mouse1.pointerup","mouseup","change=115 focus=true","mouse1.lostpointercapture"]]
pen-touch-tab mouse-up ["85 %","85",1.05,true,true,[1.05,1.15,0.85],false,["mouse1.pointerup","mouseup","change=85 focus=true","mouse1.lostpointercapture"]]
pen-touch-tab pen-up ["110 %","110",1.05,true,true,[1.05,1.15,0.85,1.1],false,["pen3.pointerup","mouseup","change=110 focus=true"]]
pen-touch-tab mouse-up ["80 %","80",1.05,true,true,[1.05,1.15,0.85,1.1,0.8],false,["mouse1.pointerup","mouseup","change=80 focus=true","mouse1.lostpointercapture"]]
```
