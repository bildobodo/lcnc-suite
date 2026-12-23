# R779 · Welche Werte bleiben nach einem Speichern übrig?

Planprüfung am unveränderten `b81d67a5887b8572d4cd250b3dc6a6dee6169b76`.
Der erste Versuch lädt die vorhandenen Module mit Node und esbuild. Ein
lokaler Empfänger protokolliert die Aufrufe des Settings-Speicherwegs.
Die Zeitgeber werden von Hand ausgelöst. Die Aufrufe entsprechen
`ProbePanel.vue:204–215,244–249` und die Reihenfolge der Antworten
`lcncWs.ts:409–411`. Der zweite Versuch benutzt den SettingsStore in
einem temporären Verzeichnis. Beide Versuche prüfen den Ausgangsstand.
Sie simulieren weder einen fertigen Umbau noch eine Maschinenfahrt.

## A · Formular, Einstellungen und Maschinenzeile

In `lcnc-webui/src` mit installierten Projektabhängigkeiten ausführen.
Die Arrays enthalten Sektion, Basisrevision, Fast Feed und Diameter.
Die beiden Variablennummern zeigen die aus dem Formular berechneten Werte
für `set_params`. Ob die Maschine den Befehl annimmt, ist davon unabhängig.

```sh
node <<'JS'
const {buildSync} = require("esbuild")
const src = `
import "./testGlobals"
import {computed} from "vue"
import * as d from "./defaults"
import * as ledger from "./settingsSaveStatus"
import * as field from "./fieldState"
import {probeVarMap,surfaceVarMap,calibrationVarMap,PROBE_FALLBACK as p} from "./probeVars"
import {probeMachineState,probeMachineText} from "./probeMachine"
const sent=[]
let cb
globalThis.setTimeout=fn=>{cb=fn;return 1}
globalThis.clearTimeout=()=>{cb=undefined}
d.registerSettingsSaver((section,data,base)=>{
  sent.push([section,base,data.fastFr,data.diameterHint])
  return "req"+sent.length
})
function init(){
  sent.length=0
  d.resetSettingsForTests()
  ledger.resetSaveStatusForTests()
  field.resetFieldStatesForTests()
  d.initServerDefaults({probe:p},true,{probe:4})
}
function refuse(){
  cb()
  d.noteOwnSaveReply("req1",{ok:false,error:"not saved"})
  ledger.noteSaveReply("req1",false,"not saved")
}
for (const mode of ["start","size","broadcast"]){
  init()
  const foreign=mode==="broadcast"
  const form=foreign?{...p,diameterHint:12}:{...p,fastFr:800}
  d.saveProbeDefaults(form,[foreign?"diameterHint":"fastFr"])
  if (mode==="broadcast")
    d.updateServerCache({probe:{...p,fastFr:250}},{probe:5})
  else refuse()
  const next=d.loadProbeDraft()
  if(mode!=="start") next.diameterHint=16
  const active=d.loadProbeDefaults()
  console.log(mode,"held",active.fastFr,"draft",next.fastFr,
    "#3016",probeVarMap(next,1)[3016],"#3056",surfaceVarMap(next)[3056])
  d.saveProbeDefaults(next,mode==="start"?[]:["diameterHint"])
  cb()
  console.log(JSON.stringify(sent))
}
init()
const form={...p,fastFr:800}
d.saveProbeDefaults(form,["fastFr"])
cb()
d.noteOwnSaveReply("req1",{ok:true,rev:5})
ledger.noteSaveReply("req1",true)
console.log("ack",ledger.sectionSaveState("probe"),d.loadProbeDefaults().fastFr)
d.updateServerCache({probe:form},{probe:5})
console.log("echo",d.loadProbeDefaults().fastFr)
init()
const tool=computed(()=>d.loadProbeDefaults().probeTool)
console.log("tool before",tool.value)
d.updateServerCache({probe:{...p,probeTool:77}},{probe:5})
console.log("tool after",tool.value,d.loadProbeDefaults().probeTool)
d.dropPendingSaves("closed")
d.invalidateServerSettings()
console.log("no binding",d.serverSettingsReady.value,d.confirmedSection("probe"),d.loadProbeDefaults().probeTool)
const keys=Object.fromEntries(Object.entries(probeVarMap(p,1)).map(([k,value])=>[k,{outcome:"applied",value,t:0}]))
keys[3036]={outcome:"applied",value:0,t:0}
const m=probeMachineState(p,true,{}, {version:1,keys},false)
console.log("cal",m.kind,keys[3036].value,calibrationVarMap(p,1,2)[3036])
console.log("default",probeMachineText(probeMachineState(p,false,{}, {version:1,keys},false)))
`
const code=buildSync({stdin:{contents:src,loader:"ts",resolveDir:process.cwd()},format:"cjs",platform:"node",bundle:true,packages:"external",write:false,define:{"import.meta":"{}"}}).outputFiles[0].text
new Function("require", code)(require)
JS
```

Ausgabe vor Ort. Die Uhrzeit der letzten Zeile ist ortsabhängig.

```text
start held 200 draft 800 #3016 800 #3056 800
[["probe",4,800,0],["probe",4,800,0]]
size held 200 draft 800 #3016 800 #3056 800
[["probe",4,800,0],["probe",4,800,16]]
broadcast held 250 draft 200 #3016 200 #3056 200
[["probe",5,200,16]]
ack saved 200
echo 800
tool before 99
tool after 99 77
no binding false undefined 77
cal machine 0 2
default On the machine · 01:00
```

- **start und size.** Eine Ablehnung lässt den Entwurf stehen. Sowohl
  der nächste Start als auch die Änderung eines anderen Feldes reichen
  erneut die 800 ein. Bei einer reinen Änderung des Durchmessers enthält
  auch die bisherige Parameterabbildung für beide Zwecke die 800.
- **broadcast.** A ändert nur den Durchmesser auf 12. Vor Ablauf der
  300 ms kommt B mit Vorschub 250 auf Revision 5. A ändert den
  Durchmesser weiter auf 16. Die neue Sendung ersetzt die wartende
  und enthält den alten Vorschub 200 auf der neuen Basis 5.
- **ack und echo.** Die erfolgreiche Antwort allein setzt den
  Speicherstatus auf `saved`. Der bestätigte Wert folgt im Serverbild.
- **tool und no binding.** Das unveränderte Computed aus
  `ToolsetterSettings.vue:39` bleibt bei 99. Die bestätigte Nummer ist
  bereits 77. Nach dem Verbindungsende liefert der einfache Leser noch 77,
  während `confirmedSection` keinen Stand mehr ausweist.
- **cal und default.** Die heutige Zeile vergleicht nur die normalen
  Probe- oder Scanparameter. Die Achswahl 2 statt 0 ändert die Aussage
  nicht. Bei vollständiger Buchung der Vorgaben fehlt „Defaults“.

## B · Was die Revisionsprüfung erkennt

In `lcnc-gateway` ausführen. Für den isolierten Speichertest reichen
die beiden Felder aus A. Der erste Versuch ist die Konfliktkontrolle,
der zweite übernimmt die vom Formular verwendete Basisrevision.
Die Prüfung setzt einen zugelassenen Schreiber voraus.

```sh
python3 -B - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from settings_store import SettingsStore, Stale

with TemporaryDirectory() as tmp:
    store = SettingsStore(Path(tmp) / 'settings.json', lambda: 'review.ini')
    def save(who, base, feed, size):
        return store.save_section('probe', {'fastFr': feed, 'diameterHint': size},
                                  writer=who, base_rev=base)
    for rev in range(4):
        assert save('A', rev, 200, 0) == rev + 1
    assert save('B', 4, 250, 0) == 5
    try:
        save('A', 4, 200, 16)
    except Stale:
        print('base 4 -> stale')
    else:
        raise AssertionError('missing conflict')
    rev = save('A', 5, 200, 16)
    print('base 5 ->', rev, store._current()['probe'])
PY
```

```text
base 4 -> stale
base 5 -> 6 {'fastFr': 200, 'diameterHint': 16}
```

`settings_store.py:496–505,565–589` vergleicht die Revision und ersetzt
die ganze Sektion. Die 250 gehen bei Basis 5 verloren. Die lokale
Zuordnung von geänderten Feldern und ihrer Basis entscheidet hier,
ob der Konflikt für den Server überhaupt erkennbar ist.
