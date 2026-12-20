# R730 · Nachprüfung an `815692a5` · Codex · 20. Dezember 2026

Im Verzeichnis `~/lcnc-suite-f729/lcnc-webui`, mit lokalen Eingaben.
Browserproben unter der Projektsperre, ohne Netzwerkzugriff der Seite.
Keine Befehle an eine Maschine. Die fünf Vitest-Dateien aus
[R729](maschinentag.r729.codex-probes.md) ergaben 66/66.
`git diff --check 41bf4c97..815692a5` blieb leer.

## Wiederholung von R729

Dieselbe Geometrie, derselbe lokale Empfänger wie in R729. Für die
geschlossene Karte auch den neuen Abschnitt von `const hudDetailsKey`
bis einschließlich `watch(hudDetailsKey, …)` aus ThreeViewer geladen.
`vst` und `hudTool` liefern T7, P1 und die jeweilige Beschreibung.
Ein Öffnungsversuch setzt `toolDetailsOpen` nur bei `detailsRoom`.

| Gegenprobe | Ergebnis in Chromium |
|---|---|
| Feed 100, Touch bis 160, vier Pfeile, End, Home, PageUp, PageDown | Während des Zugs 160, keine Übergabe. Bei Abbruch 100 und keine Übergabe, bei Ende einmal 1,60 |
| Maus bis 160, Pfeil rechts bzw. Home, weiter bis 140 | Beide Male erst am Ende einmal 1,40 |
| Maus bis 160, loslassen, Pfeil rechts | 1,60 und 1,65 |
| Zeilensperre, dann wieder offen | Alle vier Bedienelemente disabled. Der gesperrte Reset übergibt nichts, der offene einmal 1,0 |
| Gleiche Karte, kurz → lang → kurz | `detailsRoom` true → false → true bei durchgehend 120 px Höhe. Öffnen danach erfolgreich, Höhe 193 px |
| Rückkehr zum Anfang bzw. Sperre mit Wiederöffnen | Wie in R729 kein Versand aus dem Zug. Nach Status 65 ergibt + wieder 70 |

Für den Unterschied zwischen `001f3c6d` und `815692a5` setze ich eine
zusätzliche Taste synchron in den Klick nach dem Loslassen. Damit
ist die Entscheidung **vor** dem Timer messbar. Die synthetische Taste
prüft nur `defaultPrevented`. Den Wertschritt belegt die getrennte
Playwright-Probe oben. Ausgetauscht wurde ausschließlich der SFC-Inhalt
von `MachineSlider.vue` im Compiler über `git show`.

```js
await mount();await input.focus()
await page.evaluate(()=>{window.keyProbe=[];document.addEventListener('keydown',e=>keyProbe.push([e.key,e.defaultPrevented]));document.addEventListener('click',()=>document.querySelector('input').dispatchEvent(new KeyboardEvent("keydown",{key:"ArrowRight",cancelable:true,bubbles:true})),{once:true})})
await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(x+40,y)
await page.keyboard.press('ArrowRight');await page.keyboard.press('Escape')
await page.mouse.up();console.log('prevented',await page.evaluate(()=>keyProbe))
```

| MachineSlider | Pfeil unter Druck | Escape unter Druck | Pfeil im Klick |
|---|---|---|---|
| `001f3c6d` | verhindert | frei | verhindert |
| `815692a5` | verhindert | frei | frei |

## MT-I189 · Fehlende Daten und Sperrgrund

Die folgenden Fälle benutzen die Testbindung und `poll_status()`.
Der normale vollständige Spindeleintrag enthält beide Felder
(`lcnc_iface.py:54–67`). Getrennt fehlende Werte sind gezielte
Fehlereingaben. Die erste Zeile prüft zusätzlich den älteren
Abruf des Faktors und die letzte eine ganz fehlende Spindelzeile.
Die beiden bestehenden Tests für den Schalter sind grün.

```sh
(
cd ../lcnc-gateway
py=~/lcnc-suite-abort/lcnc-gateway/.venv/bin/python3
"$py" -B - <<'PY'
import conftest
from test_typecheck_findings import SpindleOverrideEnabled
for stat in [dict(spindle_override=.65,spindle=()),dict(spindle=({"speed":0,"direction":0,"override":.65},)),dict(spindle=({"speed":0,"direction":0,"override":.65,"override_enabled":False},)),dict(spindle=({"speed":0,"direction":0,"override_enabled":True},)),dict(spindle=())]:
 s=SpindleOverrideEnabled().payload(**stat)
 print(stat,'=>',s.spindle_override,s.spindle_override_enabled)
PY
"$py" -B -m pytest -p conftest -q -p no:cacheprovider test_typecheck_findings.py::SpindleOverrideEnabled
)
```

Die resultierenden Paare aus Faktor und Freigabe sind
`(0.65, None)`, `(0.65, None)`, `(0.65, False)`, `(None, True)`
und `(None, None)`. Die Browserprobe setzt diese Feldkombinationen
direkt. Sie übernimmt die Berechnungen aus App.vue, die echte
SpeedsStrip mit RateRow, Gate, MachineBtn und gateExplain sowie
`useOverrideRate`. Die allgemeine Berechtigung ist offen. Der
Empfänger ist lokal. Gelesen wird der Titel des Erklärers am Reset.

| Faktor | Freigabe | Anzeige | Reset | Erklärung |
|---|---|---|---|---|
| 0,65 | null | 65 % | gesperrt | Spindle override off … |
| 0,65 | false | 65 % | gesperrt | Spindle override off … |
| 0,65 | true | 65 % | frei | keine |
| null | true | 100 % ausstehend | gesperrt | Spindle override off … |
| null | null | 100 % ausstehend | gesperrt | Spindle override off … |
| null | null | — nach Ablauf | gesperrt | Spindle override not reported |

Einzige Übergabe war der bewusst gedrückte Reset in der offenen Zeile.
In allen gesperrten Fällen haben die drei Knöpfe einen Erklärer.
Der unzutreffende Text im vierten Fall lässt sich also auch mit
einem ausdrücklich eingeschalteten Schalter erzeugen.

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
const browser=await req("playwright").chromium.launch({headless:true})
try{
const page=await browser.newPage({hasTouch:true})
page.setDefaultTimeout(2400)
page.on('pageerror',e=>console.error(e.message))
await page.route('**/*',route=>route.abort())
await page.setContent('<div id="app"></div>')
await page.addScriptTag({content:b.outputFiles[0].text})
const live=async name=>console.log(name,await page.evaluate(()=>{
 const row=document.querySelector('input[aria-label="Spindle override"]').closest('.rateRow')
 const reset=row.querySelector('button[data-control="overrideReset"]')
 return [st.value.spindle_override,st.value.spindle_override_enabled,sr.pending.value,row.querySelector('.rateValue').textContent,
  reset.disabled,row.querySelectorAll('.btnTip').length,reset.closest('.btnTip')?.title,calls]
}))
await live("unknown switch")
await page.evaluate(()=>st.value.spindle_override_enabled=false)
await live("off")
await page.evaluate(()=>st.value.spindle_override_enabled=true)
await live("on")
await page.locator('button[aria-label="Reset spindle override to 100 %"]').click()
await page.evaluate(()=>{st.value.spindle_override=null;adopt(performance.timeOrigin+performance.now())})
await live("missing scale, on, pending")
await page.evaluate(()=>{st.value.spindle_override_enabled=null;adopt(performance.timeOrigin+performance.now())})
await live("empty spindle while pending")
await page.waitForTimeout(1050)
await live("empty spindle after timeout")
}finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
JS
python3 -I ../scripts/test_support/heavy_lock.py --who Codex-R730 --wait 2 -- node "$probe"
```
