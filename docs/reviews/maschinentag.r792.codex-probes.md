# R792 · Feldzustände 5c · Gegenproben am 24. Dezember 2026

Basis `9a9f3b23ee1854050c0bd62cf63a061db56e7ee6`, Verzeichnis
`lcnc-webui/src`. Offline mit Node 22.24.0. Für A und C sind die lokalen
TypeScript-Module mit esbuild und `testGlobals` geladen. Die Reihenfolge von
Antworten und Listen ist vorgegeben. Es gibt noch keinen 5c-Produktcode.

## A · Eingabe, Bestätigung und Ablehnung

`updateServerCache` mit `machine.runFromLine=true`, Gamepad-Jog und
Buttons an, Keyboard-Buttons an, je Revision 3. `noteArmed(true)`.
Neben direkten Lesungen wird ein `computed` ausgewertet, das nur
`settingsVersion.value` berührt und `loadGamepadDraft()` zurückgibt.
Nach den Eingaben über `saveGamepadDefaults` jeweils die Sendung direkt
mit `sectionSave("gamepad").sent(id, save.payload())` buchen, über
`noteSaveAnswer` ablehnen. Alle Schritte vor dem Ablauf des Timers.

| Schritt | settingsVersion / savesVersion | Dead Zone direkt / im computed | Differenzen zur gehaltenen Map | refused("mapping") |
|---|---|---|---|---|
| Start | 1 / 9 | 0,15 / 0,15 | keine | null |
| Dead Zone 0,30 und A auf None | 1 / 10 | 0,30 / 0,15 | A | null |
| Erste Sendung, dann B ebenfalls auf None, erste Ablehnung | 1 / 12 | 0,30 / 0,15 | A, B | null |
| Neue Map gesendet und abgelehnt | 1 / 13 | 0,30 / 0,15 | A, B | refused B |
| A auf Start zurückgestellt | 1 / 14 | 0,30 / 0,15 | B | null |

Der gehaltene Reglerwert blieb 0,15. Sein Zustand aus `fieldStates`
war erst neutral, dann Entwurf, ab der ersten Ablehnung durchgehend
abgelehnt. Die spätere Map mit B und X abweichend und Antwort
`Not armed — press Arm` gab `refused("mapping") === null`.
Bei der Tastatur war nach dem Lösen der Cycle-Taste und einer Ablehnung
die gehaltene Taste ein Leerzeichen, der Entwurf der leere String
und der Ablehnungsgrund derjenige von `mapping`.

Für Machine gemeinsam `rflSafeZ=false` und `spindleLoadPin="bad"`
eingetragen, gesendet und abgelehnt. `loadMachineDefaults().rflSafeZ`
blieb true, `loadMachineDraft().rflSafeZ` war false. Für das Textfeld die
nächste sichtbare Eingabe wie zwischen `input` und `change` vorgegeben.

```text
gespeicherter Entwurf "bad", sichtbarer Text "better"
fieldStates("machine", {spindleLoadPin:"better"}, held).spindleLoadPin   refused
nach saveMachineDefaults({spindleLoadPin:"better"})                     draft
```

## B · Unveränderte Optionen beim Zustandswechsel

Aus der Gamepad-Zeile und dem Select-Template eine Zeile mit zwölf
Aktionen kompiliert. Am Elementersatz zählt der echte Vue-DOM-Patcher
über `setAttribute("value", …)` die Schreibzugriffe. Die Auswahl bleibt
`none`. Nur der Zustand wechselt von Entwurf zu abgelehnt. `base` ist
der bisherige Stand, `state` ergänzt den Zustand am td und im Memo,
`child` zieht zusätzlich die festen Optionen in ein eigenes Kind.
Die Spalten rechts zählen Aufbau und Zustandswechsel. Das Verhalten eines
geöffneten nativen Menüs wurde in dieser Probe nicht beobachtet.

```text
3.5.27 base 12 0
3.5.27 state 12 12
3.5.27 child 12 0
```

<details>
<summary>Reproduktion mit Node in lcnc-webui/src</summary>

```js
const fs = require("fs"), vue = require("vue")
const read = name => fs.readFileSync(name, "utf8")
const compile = s => new Function("Vue", require("@vue/compiler-dom").compile(s,
  { prefixIdentifiers: true, hoistStatic: true }).code)(vue)
const row = read("GamepadTab.vue")
  .match(/<tr v-for="\(label, key\) in GP_BTN_LABELS"[\s\S]*?<\/tr>/)[0]
const options = row.match(/<option [\s\S]*?<\/option>/)[0]
const select = read("MachineSelect.vue").split("<template>")[1].split("</template>")[0]
  .replace(" as string | undefined", "")
const actions = [...read("defaults.ts").split("export const GAMEPAD_ACTIONS:")[1]
  .split("];")[0].matchAll(/\{ value: "([a-z_]+)", label/g)]
  .map(([, value]) => ({ value, label: value }))
let writes = 0
const element = t => ({
  t, tagName: t.toUpperCase(), value: "", children: [],
  get options() { return this.children },
  getAttribute(k) { return this[k] },
  setAttribute(k, v) { if (t === "option" && k === "value") writes++; this[k] = v },
  addEventListener() {}
})
const renderer = vue.createRenderer({
  createElement: element, createText: element, createComment: element,
  setText() {}, setElementText() {}, parentNode: o => o.parent, nextSibling() {},
  insert(o, p) { p.children.push(o); o.parent = p }, remove() {},
  patchProp(o, k, old, v) {
    if (o.t === "option" && k === "value") vue.patchProp(o, k, old, v)
    else o[k] = v
  }
})
const MachineSelect = {
  props: ["modelValue", "gate"], inheritAttrs: false, render: compile(select),
  setup(p) { return { choice: vue.computed(() => p.modelValue), def: {},
    isDisabled: false, explainActive: false, begin() {}, explain() {} } }
}
async function run(mode) {
  const state = vue.ref("draft"), gpMapping = vue.reactive({ btn_a: "none" })
  let template = mode === "base" ? row : row
    .replace("gpMapping[key], label]", "gpMapping[key], label, state]")
    .replace("<td>", '<td :class="state">')
  if (mode === "child") template = template.replace(options, "<FixedActions />")
  const FixedActions = { render: compile(options), setup: () => ({ GAMEPAD_ACTIONS: actions }) }
  const app = renderer.createApp({
    components: { MachineSelect, FixedActions },
    render: compile("<table><tbody>" + template + "</tbody></table>"),
    setup: () => ({ state, gpMapping, GP_BTN_LABELS: { btn_a: "A" },
      GAMEPAD_ACTIONS: actions, onGpMappingChanged() {} })
  })
  writes = 0
  app.mount(element("host"))
  const initial = writes
  writes = 0
  state.value = "refused"
  await vue.nextTick()
  console.log(vue.version, mode, initial, writes)
}
run("base").then(() => run("state")).then(() => run("child"))
```

</details>

## C · Fremde Simulation und erneutes Öffnen

Aus `DevicesSettings.vue` den Block von `const devices = ref` bis vor
`// ── The asks` zweimal in getrennten Funktionsaufrufen ausgeführt.
Vue-Refs und Computeds sind echt. Die Bindung bleibt 1. Mount und Watch
sind durch explizite Aufrufe von `loadDevices()` ersetzt, `request` ist
ein offenes Promise. Die zweite Instanz liest vor der Antwort dieselbe
Kopie von B. Bei der Antwort ist die nächste Liste nicht erreichbar.
Kein zusätzlicher Listen-Push in diesem Ablauf.

| Zeitpunkt | Instanz | angezeigter Wert | Revision | otherSaves.has("B") |
|---|---|---|---|---|
| B einschalten, Antwort offen | alt | aus | 4 | true |
| Settings wieder geöffnet, erste Liste gelesen | neu | aus | 4 | false |
| Erfolg r5, Listenabruf fehlgeschlagen | alt | aus | 4 | true |
| gleichzeitig | neu | aus | 4 | false |
| erfolgreicher Abruf nach der Antwort | neu | an | 5 | false |

Die alte Instanz meldete `Device list not read — offline`, die neue
hatte weder den Fehler noch den offenen Vorgang. Bereits die zweite
Zeile verletzt die geplante Sperre, unabhängig vom späteren Ausgang.
