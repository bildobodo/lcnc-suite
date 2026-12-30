# R904 · Gegenprobe zu MT-I429 · 30. Dezember 2026

Geprüft an `4d936475602f4b808e91a8fb153695a0037d2477` in `lcnc-webui`. Die Probe übernimmt `workPos` und `homedJoints` aus `App.vue`, `axisHomed` aus `SetupStrip.vue` und die Playwright-Assertion aus `e2e/strip-render.spec.ts:65`. Ein Vue-`watchEffect` zählt in diesem Modell ausschließlich Änderungen der gelesenen Werte. Die Anzeige folgt der Zuordnung in `SetupStrip.vue:250–254` mit X auf Gelenk 0 wie bei `PROFILES[0]`. Der Seitentakt und das Öffnen und Schließen der Eingabehilfe entfallen. Schon die Änderung von X genügt. Die Zahlen sind Effektaufrufe im Modell. Es gab keinen Browserlauf.

| Vergleich der Listen | Ruhe | Nach X = 77 | Nach Referenzverlust | X-Aktion bei Referenzverlust | Zeile 65 |
| --- | ---: | ---: | ---: | --- | --- |
| Original | 1 | 2 | 3 | Home X | grün |
| Index 0 im Vergleich übersprungen | 1 | 2 | 2 | Unhome X | grün |

Die Mutation besteht darin, bei gleicher Länge Index 0 immer als gleich zu behandeln. Der Test soll an der falschen X-Aktion scheitern. Im Browser vor dem Wechsel auf `Unhome X`, nach dem Verlust auf `Home X` und nach Wiederherstellung auf `Unhome X` warten, jeweils als sichtbarer Button mit exaktem Namen im Setup-Bereich. Damit sieht die Seite auch die Zwischenstufe vor dem Rückwechsel.

```sh
node <<'JS'
const fs = require("node:fs"), ts = require("typescript")
const {computed, shallowRef, watchEffect, nextTick} = require("vue")
const {expect} = require("@playwright/test")
const read = name => fs.readFileSync(name, "utf8")
const app = read("src/App.vue"), setup = read("src/SetupStrip.vue")
const spec = read("e2e/strip-render.spec.ts").split("\n")
const js = source => ts.transpileModule(source, {
  compilerOptions: {target: ts.ScriptTarget.ES2022}
}).outputText
const test65 = new Function("expect","page","rest",
  js("return (async () => {" + spec[64] + "})()"))
const code = app.slice(app.indexOf("const workPos ="), app.indexOf("const activeFile =")) +
  app.slice(app.indexOf("const homedJoints ="), app.indexOf("// Per AXIS")) +
  setup.slice(setup.indexOf("function axisHomed("), setup.indexOf("const { entries }")) +
  "return { workPos, homedJoints, axisHomed }"
async function run(skipX) {
  const st = shallowRef({work_pos:[30,0,0], homed_joints:[true,true,true]})
  const props = {homeAxes:[{joint:0}], get homedJoints(){ return model.homedJoints.value }}
  const source = skipX ? code.replace("v === old[i]", "i === 0 || v === old[i]") : code
  const model = new Function("computed","st","props",js(source))(computed,st,props)
  const page = {evaluate: fn => fn()}
  const count = global.window = {__stripRenders:{SetupStrip:0}}
  const runs = () => count.__stripRenders.SetupStrip
  let label
  const stop = watchEffect(() => {
    void model.workPos.value[0]
    label = model.axisHomed(0) ? "Unhome X" : "Home X"
    count.__stripRenders.SetupStrip++
  })
  async function send(data) {
    st.value = {...st.value, ...data}
    await nextTick()
  }
  const rest = runs()
  for (let i=0; i<20; i++) await send({})
  expect(runs()).toBe(rest)
  await send({work_pos:[77,0,0]})
  const before = runs()
  await send({homed_joints:[false,true,true]})
  await test65(expect,page,rest)
  console.log({skipX,rest,before,after:runs(),label,test65:"pass"})
  expect(label).toBe(skipX ? "Unhome X" : "Home X")
  await send({homed_joints:[true,true,true]})
  expect(label).toBe("Unhome X")
  stop()
}
run(false).then(() => run(true)).catch(e => { console.error(e); process.exitCode=1 })
JS
```

## Weitere Prüfungen

```sh
node_modules/.bin/vitest run --no-cache --maxWorkers=1 --configLoader runner src/{permissions,jointJog,calibrationView,probeMachine,toolsetterSetup,toolsetterState,setupLayout,probePanelJobs,statusAge,ws/bulkData,ws/statusStore,ws/statusValid,viewer/reachController,safetyFold,displayPart}.test.ts
```

15 Dateien, 278 Tests bestanden. Die ausgelagerten Funktionskörper habe ich zeilenweise nach Entfernen von Randabständen und Leerzeilen mit `d525a9ae:lcnc-webui/src/App.vue` verglichen. Alle 91 Zeilen der Sammelabfragen sowie die 20 und 93 Zeilen der beiden Layoutfunktionen stimmen überein. Die beiden DOM-Refs `sidePaneEl` und `stripEl` stehen weiterhin in `App.vue` und werden übergeben.
