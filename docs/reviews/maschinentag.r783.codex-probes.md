# R783 · Gegenproben zu Einstellungen 5a

Am 23. Dezember 2026 im Worktree `/home/cnc/lcnc-suite-3b2a` an
`e466994516df9ada2872ebefb24e26466741c80e` (auch `origin/harden/settings-save`).
Alle Versuche laufen lokal. Die Node-Proben bündeln die TypeScript-Module im Speicher.
Für die beiden Komponentenproben werden Funktionskörper direkt aus den Vue-Dateien
gelesen. Kein gerenderter Browser, kein Serverprozess, kein Maschinenzugriff.

## A · Zahlenblock und Herkunft (MT-I262)

`ProbePanel` lädt bei jeder neuen `settingsVersion` die Parameter.
Die Probe verbindet das Feld über ein Vue-Ref mit `MachineInput`, ruft für den
Zahlenblock die echten Lade-, Eingabe- und Bestätigungsfunktionen auf und
protokolliert den Auftrag nach Ablauf der 300 ms. Das sichtbare, freigegebene
Eingabefeld, Fokus, Ablage, Folgebefehl und Transport sind nachgebildet.
Die Spalten vor OK zeigen Formularwert, Ausdruck und Freigabe. Die Ausgabe
`write` nennt Sektion, Basis, Fast Feed und Slow Feed.

```sh
cd /home/cnc/lcnc-suite-3b2a/lcnc-webui/src || exit 1
node <<'JS'
const part=(name,start,end)=>{const s=require("fs").readFileSync(name+".vue","utf8"),i=s.indexOf(start),j=s.indexOf(end,i+1);if(i<0||j<i)throw Error(name);return s.slice(i,j)}
const src = `
import "./testGlobals";
import {ref,computed,watch,nextTick,toRef} from "vue";
import {keypadState,openKeypad,closeKeypad} from "./useNumberKeypad";
import {validateEntry} from "./mathEval";
import {saveProbeDefaults,loadProbeDraft,settingsVersion,updateServerCache,resetSettingsForTests} from "./defaults";
import {registerSaveHost,noteArmed,ENTRY_DELAY_MS} from "./confirmedSaves";
registerSaveHost({send(key,data,base) {console.log("write",key,base,data.fastFr,data.slowFr);return "req"},ask(){}});
const pic=(rev,fastFr,slowFr=50)=>updateServerCache({probe:{fastFr,slowFr}},{probe:rev},{id:"dev-a",name:"A"});
const pushParams=()=>{},dropDraft=()=>{},takeDraft=()=>null,saveDraft=()=>{},returnFocusTo=()=>{};
const params=ref({fastFr:0}),autoZero=ref(false);
const formNow=computed(()=>({...params.value,autoZero:autoZero.value}));
${part("ProbePanel","function loadParams()", "/** The convenience after")}
watch(settingsVersion,loadParams);
const model=toRef(params.value,"fastFr"),keypadDisplayValue=model;
const ownerId="input1",props={label:"Fast Feed"},attrs={onChange:()=>saveParams("fastFr")};
const isDisabled=ref(false),isKeypadActive=ref(false),constraints=ref({min:1});
const inputEl=ref({isConnected:true,offsetParent:{},matches:()=>false});
${part("MachineInput","function openKeypadFromInput","// ── Text fields")}
${part("NumberKeypadStrip","const expr =","onMounted(loadFromState)")}
${part("NumberKeypadStrip","function append(","function del(")}
${part("NumberKeypadStrip","function confirm()","// Discard:")}
(async()=>{
  for(const other of [false,true]) {
  pic(1,200); noteArmed(true); await nextTick();
  openKeypadFromInput({currentTarget:null});loadFromState();
  console.log("start",expr.value);
  for(const k of "250") append(k);
  console.log("entered",expr.value);
  if(other) pic(2,200,70); else pic(2,300);
  await nextTick();
  console.log("before OK",model.value,expr.value,keypadState.canConfirm());
  confirm();
  await new Promise(r=>setTimeout(r,ENTRY_DELAY_MS+20));
  resetSettingsForTests();
  }
})();
`
const code=require("esbuild").buildSync({stdin:{contents:src,loader:"ts",resolveDir:process.cwd()},format:"cjs",platform:"node",bundle:true,packages:"external",write:false,define:{"import.meta":"{}"}}).outputFiles[0].text
new Function("require",code)(require)
JS
```

```text
start 200
entered 250
before OK 300 250 true
write probe 2 250 50
start 200
entered 250
before OK 200 250 true
write probe 2 250 70
```

Im ersten Fall stellt A mit Basis 2 einen Schreibauftrag für 250 aus,
obwohl die 250 bereits vor Bs Änderung von 200 auf 300 eingegeben war.
Im zweiten Fall änderte B allein Slow Feed. Hier ist die Sendung auf
Basis 2 mit 250 und 70 richtig.

### Gegenkontrolle am SettingsStore

Gleiche Abfolge für Fast Feed mit reduzierter Sektion im echten Store.
Der erste Versuch von 250 auf der alten Basis ist die Negativkontrolle.
Der zweite hat die Basis aus dem ersten Node-Lauf.

```sh
cd /home/cnc/lcnc-suite-3b2a/lcnc-gateway || exit 1
python3 -B - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from settings_store import SettingsStore, Stale
with TemporaryDirectory() as tmp:
    store = SettingsStore(Path(tmp) / "settings.json", lambda: "ini")
    def write(writer, base, feed):
        value = {"fastFr": feed}
        try:
            rev = store.save_section("probe", value, device=None, base_rev=base, writer=writer)
            print(writer, "base", base, "r", rev, "stored", store.view_for(None)["settings"]["probe"]["fastFr"])
        except Stale as exc:
            print(writer, "base", base, "stale", exc.rev, exc.data["fastFr"])
    write("A", 0, 200)
    write("B", 1, 300)
    write("A", 1, 250)
    write("A", 2, 250)
PY
```

```text
A base 0 r 1 stored 200
B base 1 r 2 stored 300
A base 1 stale 2 300
A base 2 r 3 stored 250
```

## B · Bestätigter Stand, Reset und späte Antwort (MT-I263 bis MT-I265)

Bei `before`, `stale` und `picture` stehen jeweils der direkte Leser und der
Vue-Wert für Gamepad, dann beide für Simulation, zuletzt `settingsVersion`.
`stale` liefert schon zweimal `false`, beide Computeds liefern noch `true`.
Der anschließende Push gleichen Inhalts macht die Werte wieder gleich.

Bei `reset` schaltet B Probing ein, bei `reset-back` zusätzlich vor der Sendung
wieder aus. In beiden Fällen ist die Liste der ausgehenden Schreibaufträge
entgegen §6 gefüllt. Bei `late-*` werden beide Zeitgrenzen direkt über die
Methoden der Zustandsmaschine ausgelöst. Ausgegeben werden bestätigte Daten,
offene Sendung, verbliebene Änderungen und Status. Nur die Reihenfolge von
Antwort und bestätigendem Bild wechselt.

```sh
cd /home/cnc/lcnc-suite-3b2a/lcnc-webui/src || exit 1
node <<'JS'
global.window={addEventListener(){},removeEventListener(){}};
const src = `
import "./testGlobals";
import * as d from "./defaults";
import * as c from "./confirmedSaves";
import {features} from "./features";
import {SectionSave, asEntered} from "./sectionSave";
const device = {id:"dev-a",name:"A"};
const log = (name, value) => console.log(name, JSON.stringify(value));
const sent = [];
c.registerSaveHost({send(key,data,base) {sent.push({key,data,base}); return key},ask(){}});
const wait = () => new Promise(r=>setTimeout(r, c.ENTRY_DELAY_MS+20));
(async () => {
const before = {...d.loadFeaturesDefaults(),gamepad:true};
d.updateServerCache({features:before,simulation:{enabled:true}},{features:1,simulation:1},device,true);
c.noteArmed(true);
const effects=()=>[d.loadFeaturesDefaults().gamepad,features.value.gamepad,
  d.loadSimulationDefaults().enabled,d.simulationOn.value,d.settingsVersion.value];
log("before",effects());
d.saveFeaturesDefaults({gamepad:false});
d.saveSimulationDefaults({enabled:false});
await wait();
log("writes",sent.splice(0));
for(const [k,data] of [["features",{...before,gamepad:false}],["simulation",{enabled:false}]])
  d.noteOwnSaveReply(k,{ok:false,stale:true,rev:2,data});
log("stale",effects());
d.updateServerCache({features:{...before,gamepad:false},simulation:{enabled:false}},
  {features:2,simulation:2},device);
log("picture",effects());
const initial={...before,probing:false,gamepad:false};
for (const back of [false,true]) {
  d.resetSettingsForTests();
  const pic=(rev,probing)=>d.updateServerCache({features:{...initial,probing}},{features:rev},device);
  pic(1,false);
  c.noteArmed(true);
  d.resetFeaturesDefaults();
  pic(2,true);
  if(back) pic(3,false);
  await wait();
  log("reset"+(back?"-back":""),[sent.splice(0),c.sectionSave("features").status()]);
}
d.resetSettingsForTests();
for (const first of ["ok","picture"]) {
  const s=new SectionSave(asEntered);
  s.picture({rev:1,raw:{fastFr:200}});
  s.edit({fastFr:300}); s.sent("a",s.payload());
  s.noAnswer("a"); s.unanswered();
  const ok=()=>s.answer("a",{kind:"ok",rev:2});
  const pic=()=>s.picture({rev:2,raw:{fastFr:300}},true);
  for(const f of first==="ok"?[ok,pic]:[pic,ok]) f();
  log("late-"+first,[s.confirmedRaw,s.busy,s.touched,s.status()]);
}
})();
`
const code=require("esbuild").buildSync({stdin:{contents:src,loader:"ts",resolveDir:process.cwd()},format:"cjs",platform:"node",bundle:true,packages:"external",write:false,define:{"import.meta":"{}"}}).outputFiles[0].text
new Function("require",code)(require)
JS
```

```text
before [true,true,true,true,1]
writes [{"key":"features","data":{"probing":true,"toolsetter":true,"surfaceMap":true,"camera":true,"macros":true,"gamepad":false},"base":1},{"key":"simulation","data":{"enabled":false},"base":1}]
stale [false,true,false,true,1]
picture [false,false,false,false,2]
reset [[{"key":"features","data":{"probing":true,"toolsetter":true,"surfaceMap":true,"camera":true,"macros":true,"gamepad":true},"base":2}],{"state":"saving","detail":""}]
reset-back [[{"key":"features","data":{"probing":false,"toolsetter":true,"surfaceMap":true,"camera":true,"macros":true,"gamepad":true},"base":3}],{"state":"saving","detail":""}]
late-ok [{"fastFr":300},false,false,{"state":"error","detail":"no answer from the gateway"}]
late-picture [{"fastFr":300},false,false,{"state":"saved","detail":""}]
```

## C · Fehlende neue Geräteliste (MT-I266)

Das Speichern für B meldet Erfolg mit Revision 5, der folgende Listenabruf
schlägt fehl. `locked` ist der im Template verwendete Ausdruck für die Sperre.
Die Zeile zeigt wieder bedienbar den alten Wert und die alte Revision.

```sh
cd /home/cnc/lcnc-suite-3b2a/lcnc-webui/src || exit 1
node <<'JS'
const file=require("fs").readFileSync("DevicesSettings.vue","utf8");
const src = `
import {ref} from "vue";
const devices = ref([{id:"dev-b",name:"B",simulation:false,simulation_rev:4}]);
const note=ref(null), listError=ref(null);
const bindingGeneration=()=>1;
const request=async(arg)=>{console.log("write",arg.base_rev,arg.data.enabled);return {ok:true,rev:5}};
const fetchDevices=async()=>{throw new Error("offline")};
${file.slice(file.indexOf("let listSeq ="),file.indexOf("onMounted(loadDevices)"))}
${file.slice(file.indexOf("function label("),file.indexOf("const ownLabel"))}
${file.slice(file.indexOf("const otherSaves ="),file.indexOf("// ── The asks"))}
(async()=>{
  const b=devices.value[0];
  await setOtherSim(b,true);
  console.log("after",note.value.text,listError.value);
  console.log("row",b.simulation,b.simulation_rev,"locked",otherSaves.value.has(b.id));
})();
`
const code=require("esbuild").buildSync({stdin:{contents:src,loader:"ts",resolveDir:process.cwd()},format:"cjs",platform:"node",bundle:true,packages:"external",write:false,define:{"import.meta":"{}"}}).outputFiles[0].text
new Function("require",code)(require)
JS
```

```text
write 4 true
after B: simulation on Device list not read — offline
row false 4 locked false
```

## Bestehende Tests am selben Kopf

Alle folgenden Auswahlen waren grün. Vitest meldete 146 Tests in sieben Dateien,
pytest im Gateway 68 Tests und 16 Subtests, die Auswahl für Skripte 12 Tests.

```sh
cd /home/cnc/lcnc-suite-3b2a/lcnc-webui || exit 1
node_modules/.bin/vitest run --configLoader runner --no-cache --maxWorkers 2 \
  src/sectionSave.test.ts src/sectionSave.random.test.ts src/confirmedSaves.test.ts \
  src/confirmedCallers.test.ts src/settingsDraft.test.ts src/storeRule.test.ts src/fieldState.test.ts
cd ../lcnc-gateway || exit 1
/home/cnc/lcnc-suite/lcnc-gateway/.venv/bin/python -B -m pytest -o addopts= -q -p no:cacheprovider test_settings_store.py test_store_rule.py
cd .. || exit 1
/home/cnc/lcnc-suite/lcnc-gateway/.venv/bin/python -B -m pytest -p no:cacheprovider -o addopts= -q \
  scripts/test_native_stage.py scripts/test_install_probe.py \
  -k 'full_temp_folder or unloads_its_sampler or leaves_no_sampler or second_save_names or toolsetter_save_names or session_keeps_the_revisions'
```
