# R785 · Einstellungen 5a · Nachprüfung vom 23. Dezember 2026

Kandidat `0db91e7fed0a288bd792737f3602637d37417414` im Worktree
`/home/cnc/lcnc-suite-3b2a`, identisch mit `origin/harden/settings-save`.
Alle Ausführungen lokal, mit aufgezeichneten Schreibaufträgen. Kein eigener
Browser-, Maschinen- oder Gate-Lauf.

## Wiederholung der bisherigen Proben

- [R783 A bis C](maschinentag.r783.codex-probes.md) mit dem zusätzlichen
  Import `onShown` in A. Bei Fast Feed kein Auftrag gegen die fremde 300,
  bei Änderung von Slow Feed allein ein Auftrag mit 250 und 70 auf r2.
  Beide Resets fallen vollständig. Die bestätigten Schalter stehen schon
  bei `stale` auf aus. Nach beiden Wartefristen enden beide Reihenfolgen
  mit `saved`. Die alte Gerätezeile bleibt nach dem Lesefehler gesperrt.
- [R784 A und B](maschinentag.r784.codex-probes.md) mit dem neuen Lesezugriff
  `keypadState.shown.toolsetter.touchX.value` in A. Das erste OK übermittelt
  nichts. Das zweite OK ohne neue Ziffer sendet die angezeigte 300.
  In B stimmen die drei Antwortpaare überein.
- Testauswahl wie R783 plus `src/useNumberKeypad.test.ts`. 195 Vitest-Fälle
  in acht Dateien, 68 Gateway-Tests mit 16 Subtests und 12 Skripttests grün.

```text
before OK 300 300 null
after OK 300 300 the setting changed meanwhile
same picture 300 300 the setting changed meanwhile
reopen 300 300
save toolsetter 2 300
ok Apply first [[1,300,50],[2,400,50]] null
ok reply first [[1,300,50],[2,400,50]] null
same Apply first [[1,300,50]] the setting changed meanwhile
same reply first [[1,300,50]] the setting changed meanwhile
other Apply first [[1,300,50],[2,400,70]] null
other reply first [[1,300,50],[2,400,70]] null
```

## A · Abgelegter Entwurf und Folgeauftrag

Die Probe legt die 400 als Entwurf ab, während die 300 auf Basis 1 noch
unterwegs ist. Sie nutzt den echten Speicherweg, den Zustand des Zahlenblocks
und seine Entwurfsablage. Öffnen, Bestätigen, Transport und Serverbild sind
lokal angesteuert. `writes` zählt die erste Sendung mit. Bei `same` hat
die andere Seite selbst 300 gespeichert, bei `other` nur Slow Feed geändert.
Bei zulässiger zweiter Sendung wechselt auch die Reihenfolge von Antwort
und Bild. Ein weiteres identisches Bild darf keinen zweiten Auftrag auslösen.

```sh
cd /home/cnc/lcnc-suite-3b2a/lcnc-webui/src || exit 1
node <<'JS'
const src = `
import "./testGlobals";
import * as d from "./defaults";
import * as c from "./confirmedSaves";
import * as k from "./useNumberKeypad";
import assert from "node:assert/strict";
const device={id:"dev-a",name:"A"};
const log=[];
c.registerSaveHost({send(key,data,base){log.push({data,base});return "req"+log.length},ask(){}});
const wait=()=>new Promise(r=>setTimeout(r,c.ENTRY_DELAY_MS+20));
(async()=>{
  for(const reply of ["ok","same","other"]) for(const applyFirst of [true,false]){
    d.resetSettingsForTests();log.length=0;
    const runs=[];
    d.updateServerCache({probe:{fastFr:200,slowFr:50}},{probe:1},device,true);
    c.noteArmed(true);
    d.saveProbeDefaults({fastFr:300});
    await wait();
    k.openKeypad({ownerId:"f",value:300,onConfirm(){}});
    k.saveDraft("f","400",k.keypadState.shown);
    k.closeKeypad(true);
    const confirm=()=>{
      k.openKeypad({ownerId:"f",value:d.loadProbeDraft().fastFr,onConfirm(){}});
      const seen=k.draftShown("f"),n=Number(k.takeDraft("f"));
      k.dropDraft("f"); k.closeKeypad();
      c.onShown(seen,()=>d.saveProbeDefaults({fastFr:n},()=>runs.push(d.loadProbeDefaults().fastFr)));
    };
    if(applyFirst)confirm();
    const data={fastFr:reply==="other"?200:300,slowFr:reply==="other"?70:50};
    d.noteOwnSaveReply("req1",reply==="ok"?{ok:true,rev:2}:{ok:false,stale:true,rev:2,data});
    d.updateServerCache({probe:data},{probe:2},device);
    if(!applyFirst)confirm();
    await wait();
    assert.equal(log.length,reply==="same"?1:2);
    assert.deepEqual(runs,[]);
    if(log.length===2){
      assert.deepEqual([log[1].base,log[1].data.fastFr,log[1].data.slowFr],[2,400,data.slowFr]);
      const pic=()=>d.updateServerCache({probe:log[1].data},{probe:3},device);
      const ok=()=>d.noteOwnSaveReply("req2",{ok:true,rev:3});
      (applyFirst?pic:ok)();assert.deepEqual(runs,[]);
      (applyFirst?ok:pic)();pic();assert.deepEqual(runs,[400]);
    }
    console.log(reply,applyFirst?"Apply first":"reply first","writes",log.length,"follow",JSON.stringify(runs),c.sectionSave("probe").reason());
  }
  d.resetSettingsForTests();
})();
`
const code=require("esbuild").buildSync({stdin:{contents:src,loader:"ts",resolveDir:process.cwd()},format:"cjs",platform:"node",bundle:true,packages:"external",write:false,define:{"import.meta":"{}"}}).outputFiles[0].text
new Function("require",code)(require)
JS
```

```text
ok Apply first writes 2 follow [400] null
ok reply first writes 2 follow [400] null
same Apply first writes 1 follow [] the setting changed meanwhile
same reply first writes 1 follow [] the setting changed meanwhile
other Apply first writes 2 follow [400] null
other reply first writes 2 follow [400] null
```

## B · Welchen Zweig erreicht der Zufallstest?

Die erste Zahl zählt Eingaben mit früherem Beginn, die zweite den Teil
davon mit einer weiteren eigenen Änderung desselben Felds dazwischen
(`since`). Die erste Serie instrumentiert nur. Die zweite hält bei jedem
geraden Schritt mit einer solchen Gelegenheit den Anfang einer Eingabe
zurück und lässt eine weitere Eingabe desselben Tabs zu. Das Feld wird wie
bisher zufällig gewählt. Die dritte Serie erweitert diese Variante auf die
Startwerte 4001 bis 24000 mit jeweils 600 Schritten. Alle Prüfsätze und
der Produktcode bleiben unverändert. Die Anpassung erfolgt nur im Speicher.

```sh
cd /home/cnc/lcnc-suite-3b2a/lcnc-webui/src || exit 1
node <<'JS'
const file=require("fs").readFileSync("sectionSave.random.test.ts","utf8")
const body=file.slice(file.indexOf("import { asEntered"),file.indexOf('describe("the save path at random"'))
const counted=body.replace('t.begun = null;', 'if(b)opened++; if(since)over++; t.begun = null;')
const extra=counted.replace('else if (x < 0.22) type(t);',`
    else if (x < 0.22) {
      if(t.begun && t.up && i%2===0) {
        const keep=t.begun;
        t.begun=null;
        type(t);
        t.begun=keep;
      } else type(t);
    }`)
const src = `
let opened=0,over=0;
${counted}
for(let seed=1;seed<=4000;seed++) play(seed,300);
console.log("original",opened,over);
{
  let opened=0,over=0;
  ${extra.replace(/^import .*$/gm,"")}
  for(let seed=1;seed<=4000;seed++) play(seed,300);
  console.log("variant",opened,over);
  opened=0; over=0;
  for(let seed=4001;seed<=24000;seed++) play(seed,600);
  console.log("extended",opened,over);
}
`
const code=require("esbuild").buildSync({stdin:{contents:src,loader:"ts",resolveDir:process.cwd()},format:"cjs",platform:"node",bundle:true,packages:"external",write:false,define:{"import.meta":"{}"}}).outputFiles[0].text
new Function("require",code)(require)
JS
```

```text
original 29223 0
variant 23024 6941
extended 224164 70498
```
