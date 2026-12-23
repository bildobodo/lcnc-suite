# R784 · Einstellungen 5a · Gegenproben vom 23. Dezember 2026

Geprüft im Worktree `/home/cnc/lcnc-suite-3b2a` an
`166abd0e87ac0f3b37e899c799ab0864fe7f84a1` = `origin/harden/settings-save`.
Lokale Aufrufe mit Vue und den Modulen des Kandidaten. Der Transport zeichnet
die Aufträge auf. Die Proben schreiben keine Maschineneinstellungen.

## A · Touch X nach einem Konflikt (MT-I267)

Die Probe übernimmt die Funktionen für den Zahlenblock und den tatsächlichen
Watcher aus den Komponenten. Das sichtbare, freigegebene Feld wird mit
`toRef` an `tsParams.touchX` gebunden. Montage, Fokus und Folgeauftrag
sind nachgebildet. Kein Browser-DOM. Der erste Druck auf OK liegt nach
dem Renderzyklus für Bs 300. Es folgt ein weiteres Bild mit demselben Inhalt.
Die ersten drei Zeilen zeigen Eingabefeld, zentralen Formularwert und
Konfliktgrund, die vierte den Ausdruck und die Basis beim erneuten Öffnen.
Beim zweiten OK wurde keine weitere Zahl getippt.

```sh
cd /home/cnc/lcnc-suite-3b2a/lcnc-webui/src || exit 1
node <<'JS'
const part=(name,start,end)=>{const s=require("fs").readFileSync(name+".vue","utf8"),i=s.indexOf(start),j=s.indexOf(end,i+1);if(i<0||j<i)throw Error(name);return s.slice(i,j)}
const src = `
import "./testGlobals";
import {ref,computed,watch,nextTick,toRef} from "vue";
import {keypadState,openKeypad,closeKeypad,saveDraft,takeDraft,dropDraft,draftShown} from "./useNumberKeypad";
import {validateEntry} from "./mathEval";
import {saveToolsetterDefaults,savedSection,updateServerCache,resetSettingsForTests,settingsVersion} from "./defaults";
import {TOOLSETTER_FALLBACK,TOOLSETTER_REQUIRED} from "./toolsetterSetup";
import {registerSaveHost,noteArmed,ENTRY_DELAY_MS,onShown,sectionSave} from "./confirmedSaves";
registerSaveHost({send(key,data,base) {console.log("save",key,base,data.touchX);return "req"},ask(){}});
const pic=(rev,touchX)=>updateServerCache({toolsetter:{touchX}},{toolsetter:rev},{id:"dev-a",name:"A"});
const pushSaved=()=>console.log("follow"),returnFocusTo=()=>{};
${part("ToolsetterSettings","const TS_KEYS =","// What the interpreter")}
${part("ToolsetterSettings","// The form follows the saved section","</script>")}
const model=toRef(tsParams.value,"touchX"),keypadDisplayValue=model;
const ownerId="input1",props={label:"Touch X"},attrs={onChange:()=>saveTsParams("touchX")};
const isDisabled=ref(false),isKeypadActive=ref(false),constraints=ref(null);
const inputEl=ref({isConnected:true,offsetParent:{},matches:()=>false});
${part("MachineInput","function openKeypadFromInput","// ── Text fields")}
${part("NumberKeypadStrip","const expr =","onMounted(loadFromState)")}
${part("NumberKeypadStrip","function append(","function del(")}
${part("NumberKeypadStrip","function confirm()","// Discard:")}
const wait=()=>new Promise(r=>setTimeout(r,ENTRY_DELAY_MS+20));
const open=()=>{openKeypadFromInput({currentTarget:null});loadFromState()};
const show=label=>console.log(label,model.value,savedSection("toolsetter").touchX,sectionSave("toolsetter").reason());
(async()=>{
  pic(1,200);noteArmed(true);await nextTick();loadTsParams();
  open();for(const k of "250") append(k);
  pic(2,300);await nextTick();
  show("before OK");
  confirm();await wait();show("after OK");
  pic(2,300);await nextTick();show("same picture");
  open();console.log("reopen",expr.value,keypadState.shown.toolsetter.touchX);
  confirm();await wait();
  resetSettingsForTests();
})();
`
const code=require("esbuild").buildSync({stdin:{contents:src,loader:"ts",resolveDir:process.cwd()},format:"cjs",platform:"node",bundle:true,packages:"external",write:false,define:{"import.meta":"{}"}}).outputFiles[0].text
new Function("require",code)(require)
JS
```

```text
before OK 300 300 null
after OK 250 300 the setting changed meanwhile
same picture 250 300 the setting changed meanwhile
reopen 250 300
save toolsetter 2 250
```

Vor dem ersten OK hat das Feld die 300 schon übernommen. Nach OK bleibt
250 im Feld, obwohl der Speicherweg die Änderung verworfen hat. Der erste
Versuch löst weder Sendung noch Folgeauftrag aus. Erst der zweite erzeugt
eine Sendung auf der nun aktuellen Basis.

Gegenkontrolle nur im Speicher der Probe mit einer zusätzlichen Zeile
`watch(settingsVersion, loadTsParams)` vor `const model`. Beide Zeilen nach
OK zeigen dann 300 und 300. Beim Wiederöffnen steht `reopen 300 300`.
Zweites OK kann den gleichen Wert erneut senden, wie für bewusste
Wiederholungen vorgesehen.

## B · Noch nicht entschiedener Vorgänger beim Öffnen (MT-I268)

A hat auf r1 mit Fast Feed 200 und Slow Feed 50 eine 300 abgeschickt.
A beginnt währenddessen die Eingabe 400 auf der angezeigten 300.
`shownNow` und `onShown` entsprechen Öffnen und Apply im Zahlenblock.
Nur der Zeitpunkt von Apply wechselt. In jeder Zeile steht die Folge
aller gesendeten Tripel [Basis, Fast Feed, Slow Feed] und der letzte Hinweis.

- `ok` ist die Bestätigung von As erster Sendung.
- `same` ist die Ablehnung als veraltet, weil B selbst 300 gespeichert hat.
- `other` ist dieselbe Ablehnung, weil B nur Slow Feed auf 70 gesetzt hat.

```sh
cd /home/cnc/lcnc-suite-3b2a/lcnc-webui/src || exit 1
node <<'JS'
const src = `
import "./testGlobals";
import * as d from "./defaults";
import * as c from "./confirmedSaves";
const device={id:"dev-a",name:"A"};
const wait=()=>new Promise(r=>setTimeout(r,c.ENTRY_DELAY_MS+20));
const log=[];
c.registerSaveHost({send(key,data,base){log.push([base,data.fastFr,data.slowFr]);return "req"+log.length},ask(){}});
(async()=>{
  for(const reply of ["ok","same","other"]) for(const applyFirst of [true,false]){
    d.resetSettingsForTests();log.length=0;
    d.updateServerCache({probe:{fastFr:200,slowFr:50}},{probe:1},device,true);
    c.noteArmed(true);
    d.saveProbeDefaults({fastFr:300});
    await wait();
    const opened=c.shownNow(), typed=400;
    const confirm=()=>c.onShown(opened,()=>d.saveProbeDefaults({fastFr:typed}));
    if(applyFirst)confirm();
    const data={fastFr:reply==="other"?200:300,slowFr:reply==="other"?70:50};
    d.noteOwnSaveReply("req1",reply==="ok"?{ok:true,rev:2}:{ok:false,stale:true,rev:2,data});
    d.updateServerCache({probe:data},{probe:2},device);
    if(!applyFirst)confirm();
    await wait();
    console.log(reply,applyFirst?"Apply first":"reply first",JSON.stringify(log),c.sectionSave("probe").reason());
  }
  d.resetSettingsForTests();
})();
`
const code=require("esbuild").buildSync({stdin:{contents:src,loader:"ts",resolveDir:process.cwd()},format:"cjs",platform:"node",bundle:true,packages:"external",write:false,define:{"import.meta":"{}"}}).outputFiles[0].text
new Function("require",code)(require)
JS
```

```text
ok Apply first [[1,300,50],[2,400,50]] null
ok reply first [[1,300,50],[2,400,50]] null
same Apply first [[1,300,50]] the setting changed meanwhile
same reply first [[1,300,50],[2,400,50]] null
other Apply first [[1,300,50],[2,400,70]] the setting changed meanwhile
other reply first [[1,300,50]] the setting changed meanwhile
```

Nach Plan v5 §§3–4 sind die beiden Reihenfolgen je Fall gleich zu
beurteilen. Nur bei `ok` wird 300 zur Herkunft der 400. Bei `same`
muss Bs 300 bleiben. Bei `other` steht Fast Feed weiterhin auf der
ursprünglichen 200, also darf 400 zusammen mit der 70 hinaus. Die
Zeilen `same reply first` und `other reply first` zeigen die Abweichungen.

## Nachprüfung von R783

[Die früheren Gegenproben](maschinentag.r783.codex-probes.md) am neuen
Kopf erneut ausgeführt. In Probe A wurde der Import aus `confirmedSaves`
um `onShown` ergänzt. In der Testauswahl kam `src/useNumberKeypad.test.ts`
hinzu.

- A erzeugt beim selben Feld keinen Auftrag. Die andere Änderung führt zu
  `write probe 2 250 70`. Der temporäre SettingsStore lehnt Basis 1 nach
  r2 ab und nimmt erwartungsgemäß Basis 2 an.
- B liefert bei `stale` sofort viermal `false`. Beide Resetfolgen erzeugen
  keine Sendung und melden den Konflikt. Beide späten Bestätigungen enden
  auf `saved`.
- C zeigt nach gescheitertem Listenabruf `row false 4 locked true`.
  Die Freigabe nach Retry wurde am Code und am neuen Browserfall geprüft.
- 178 Vitest-Fälle in acht Dateien, 68 Gateway-Tests mit 16 Subtests
  und 12 Offline-Tests der Skripte bestanden. Kein eigener Browserlauf.
