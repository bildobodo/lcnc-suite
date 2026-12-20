# R731 · Gegenproben an `6650a50b` · Codex · 20. Dezember 2026

Im Verzeichnis `~/lcnc-suite-f729/lcnc-webui`. Isolierte Browser unter
der Projektsperre. Die Seite lädt keine Netzressourcen. Die Versuche
erfassen die Übergaben an einen lokalen Empfänger bei offener
Override-Berechtigung. Kein Gateway und keine Maschine beteiligt.

## MT-I189 und die Taste vor dem Timer

Die fünf Vitest-Dateien aus [R729](maschinentag.r729.codex-probes.md)
bestehen mit 66/66. Die Browserprobe aus [R730](maschinentag.r730.codex-probes.md)
liest zusätzlich die drei Gründe aus App.vue und reicht sie wie im
Template an SpeedsStrip. Die Spindel zeigt folgende Zustände.

| Rohwert | Schalter | Anzeige | Ergebnis an −, + und Reset |
|---|---|---|---|
| 0,65 | null | 65 % | gesperrt, „not read yet“ |
| 0,65 | false | 65 % | gesperrt, „off“ |
| 0,65 | true | 65 % | frei |
| null | true | 100 % ausstehend | gesperrt, „not read yet“ |
| null | null | 100 % ausstehend | gesperrt, „not read yet“ |
| null | null | — nach Ablauf | gesperrt, „not read yet“ |

Eine einzige Übergabe, der Reset bei offener Zeile. Zusätzlich je
Feed, Spindel und Rapid fünf Rohwerte (`null`, `undefined`, `NaN`, 0,
0,65) gegen sieben Schalterwerte (`true`, `false`, `null`, `undefined`,
0, 1, String „false“). Alle 105 Kombinationen stimmen bei der Sperre
aller vier Elemente und den Gründen an den drei Knöpfen. Rapid hängt
nur vom Wert ab. Für Feed und Rapid waren die Anzeigewerte fest,
die Rohwerte wechselten unabhängig.

Für die Taste am Regler habe ich wie im neuen Mausfall einen
abbrechbaren `keydown` im `change` des Loslassens zugestellt.
Der Vergleich ersetzt allein MachineSlider im SFC-Compiler mit
`git show 001f3c6d:lcnc-webui/src/MachineSlider.vue`.

| Regler | defaultPrevented der synthetischen Taste | Übergaben nach dem Loslassen und einem weiteren echten Pfeil rechts |
|---|---|---|
| `001f3c6d` | true | 1,30 im Vergleichslauf |
| `6650a50b` | false | 1,30 und 1,35 |

Das erste Kriterium prüft die Reihenfolge vor dem Timer. Ob auch
die echte Taste vor dem Timer eintrifft, hängt vom Lauf ab.

## MT-I190 · Fokuswechsel im nativen Mauszug

Alle vier Versuche starten frisch mit offener Spindelzeile bei
100 %. Der Regler hat Fokus. Nur im Kontrollfall lässt die Probe
gleich nach dem Ziehen los. Im Tab-Fall bewegt sie die noch gedrückte
Maus nach dem Fokuswechsel weiter. Für den Fensterfokus bringt sie
eine zweite Seite nach vorn und liest die Übergaben bereits **vor**
dem Loslassen dort. Die Rückkehr zum Startwert vor dem Wechsel
isoliert zusätzlich den Fall ohne `change`.

| Folge | Chromium 148.0.7778.0 | Firefox 160.0 |
|---|---|---|
| Ziehen, loslassen | nach `pointerup` einmal 1,30 | nach `pointerup` einmal 1,25 |
| Ziehen, Tab, weiterziehen, loslassen | schon bei Tab 1,30, am Ende zusätzlich 1,10 | schon bei Tab 1,25 |
| Ziehen, andere Seite nach vorn | vor dem Loslassen 1,30 | vor dem Loslassen 1,25 |
| Vor dem Wechsel zurück auf 100, danach Status 65 | ohne Übergabe weiterhin Anzeige 100, Pfeil verweigert, nach Fremdklick 65 | ebenso |

In beiden Browsern geht das native `change` dem ersten erfassten
`blur` des Eingabefelds voraus. Bei Tab hat das Dokument zu dieser
Zeit noch Fokus. Weder ein späterer Blur-Handler noch ein alleiniger
Test von `document.hasFocus()` erkennt beide Fälle rechtzeitig.

### Wiederholung

Das Skript nutzt die Statusberechnungen aus App.vue, SpeedsStrip,
RateRow, MachineSlider und useOverrideRate. Die allgemeine Freigabe
ist gesetzt, Telemetrie und die Anzeige des Hinweises sind ersetzt.
Chromium läuft in einem privaten Xvfb ohne die Fokusemulation von
Playwright. Firefox ist die lokale Projektversion ohne Display.
Der Wechsel über `bringToFront` prüft den Fokusverlust im Browser.
Ein Loslassen außerhalb des Betriebssystemfensters war für die
frühe Übergabe nicht nötig.

```sh
probe=$(mktemp --suffix=.cjs)
cat > "$probe" <<'JS'
const req=require('node:module').createRequire(process.cwd()+'/package.json')
const fs=require('node:fs'),{parse,compileScript}=req('@vue/compiler-sfc'),esbuild=req('esbuild')
async function main(){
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
api.onLoad({filter:/\.vue$/},({path})=>({contents:compileScript(parse(fs.readFileSync(path,'utf8'),{filename:path}).descriptor,{inlineTemplate:true,id:'probe'}).content,loader:'ts'}))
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
for(const mode of ["up","tab-key","blur","blur-return"]){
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
 window.events=[];window.addEventListener("blur",e=>events.push("capture blur "+(e.target===window?"window":e.target===input?"input":"other")),true)
 for(const t of ['blur','focus','visibilitychange','pointerdown','pointerup','pointercancel','lostpointercapture','change','keydown','input']){
   window.addEventListener(t,e=>{if((e.type==='blur'||e.type==='focus')&&![window,input].includes(e.target))return
   events.push((e.target===window?'window.':'')+t+(e.defaultPrevented?'!':'')+(e.type==="change"?"="+input.value+" focus="+document.hasFocus():""))})
 }
 window.getStatus=()=>[input.closest(".rateRow").querySelector(".rateValue").textContent,input.value,st.value.spindle_override,document.hasFocus(),document.activeElement===input,calls,events.splice(0)]
})
const see=async s=>console.log(mode,s,JSON.stringify(await page.evaluate(()=>getStatus())))
await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(x+34,y,{steps:4})
if(mode==='blur-return')await page.mouse.move(x,y,{steps:4})
await see("held")
if(mode==='up'){
 await page.mouse.up();await see("release");continue
}
if(mode==='tab-key'){
 await page.keyboard.press("Tab");await see("tab");await page.mouse.move(x+10,y,{steps:3});await see("moved");await page.mouse.up();await see("release");continue
}
await other.bringToFront();await other.waitForTimeout(100);await see("away")
await other.mouse.move(15,15);await other.mouse.up()
await page.evaluate(()=>st.value.spindle_override=.65)
await page.bringToFront();await page.waitForTimeout(1100);await see("back")
await input.focus();await page.keyboard.press("ArrowRight");await see("key")
await page.mouse.click(x+120,y+150);await page.waitForTimeout(60);await see("elsewhere")
}finally{await ctx.close()}
}
}finally{await browser.close()}
}
}
main().catch(e=>{console.error(e);process.exitCode=1})
JS
python3 -I ../scripts/test_support/heavy_lock.py --who Codex-R731 --wait 2 -- xvfb-run -a node "$probe"
```

### Mitschrieb

Die Spalten sind Zeilentext, Eingabewert, Statusfaktor, Dokumentfokus,
Input als aktives Element, bisherige Übergaben und neue Ereignisse.
Ein Ausrufezeichen kennzeichnet `defaultPrevented`.

```text
chromium 148.0.7778.0
up held ["130 %","130",1,true,true,[],["pointerdown","input","input","input","input"]]
up release ["130 %","130",1,true,true,[1.3],["pointerup","change=130 focus=true","lostpointercapture"]]
tab-key held ["130 %","130",1,true,true,[],["pointerdown","input","input","input","input"]]
tab-key tab ["130 %","130",1,true,false,[1.3],["keydown","change=130 focus=true","capture blur input"]]
tab-key moved ["110 %","110",1,true,false,[1.3],["input","input","input"]]
tab-key release ["110 %","110",1,true,false,[1.3,1.1],["pointerup","change=110 focus=true","lostpointercapture"]]
blur held ["130 %","130",1,true,true,[],["pointerdown","input","input","input","input"]]
blur away ["130 %","130",1,false,true,[1.3],["change=130 focus=false","capture blur input","capture blur window","window.blur","lostpointercapture"]]
blur back ["65 %","65",0.65,true,true,[1.3],["window.focus"]]
blur key ["65 %","65",0.65,true,true,[1.3],["keydown!"]]
blur elsewhere ["65 %","65",0.65,true,false,[1.3],["pointerdown","capture blur input","pointerup"]]
blur-return held ["100 %","100",1,true,true,[],["pointerdown","input","input","input","input","input","input","input","input"]]
blur-return away ["100 %","100",1,false,true,[],["capture blur input","capture blur window","window.blur","lostpointercapture"]]
blur-return back ["100 %","100",0.65,true,true,[],["window.focus"]]
blur-return key ["100 %","100",0.65,true,true,[],["keydown!"]]
blur-return elsewhere ["65 %","65",0.65,true,false,[],["pointerdown","capture blur input","pointerup"]]
firefox 160.0
up held ["125 %","125",1,true,true,[],["pointerdown","input","input","input","input"]]
up release ["125 %","125",1,true,true,[1.25],["pointerup","change=125 focus=true"]]
tab-key held ["125 %","125",1,true,true,[],["pointerdown","input","input","input","input"]]
tab-key tab ["125 %","125",1,true,false,[1.25],["keydown","change=125 focus=true","capture blur input"]]
tab-key moved ["125 %","125",1,true,false,[1.25],[]]
tab-key release ["125 %","125",1,true,false,[1.25],["pointerup"]]
blur held ["125 %","125",1,true,true,[],["pointerdown","input","input","input","input"]]
blur away ["125 %","125",1,false,true,[1.25],["change=125 focus=false","capture blur input","capture blur other","capture blur window","window.blur"]]
blur back ["65 %","65",0.65,true,true,[1.25],["window.focus"]]
blur key ["65 %","65",0.65,true,true,[1.25],["keydown!"]]
blur elsewhere ["65 %","65",0.65,true,true,[1.25],["pointerup"]]
blur-return held ["100 %","100",1,true,true,[],["pointerdown","input","input","input","input","input","input","input","input"]]
blur-return away ["100 %","100",1,false,true,[],["capture blur input","capture blur other","capture blur window","window.blur"]]
blur-return back ["100 %","100",0.65,true,true,[],["window.focus"]]
blur-return key ["100 %","100",0.65,true,true,[],["keydown!"]]
blur-return elsewhere ["65 %","65",0.65,true,true,[],["pointerup"]]
```
