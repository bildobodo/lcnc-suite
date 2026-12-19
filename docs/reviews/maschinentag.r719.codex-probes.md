# R719 · Gegenproben vom 19. Dezember 2026

## A · Lesestellen und Replay an `483b732e`

Aus `/home/cnc/lcnc-suite-abort` im unveränderten Worktree, ohne Gate.

```bash
py=/home/cnc/lcnc-suite/lcnc-gateway/.venv/bin/python3
"$py" -I -B -m pytest -p no:cacheprovider -o addopts= -q --tb=short \
  scripts/test_select/test_{http_paths,replay,firefox}.py
"$py" -I -B -m pytest -p no:cacheprovider -o addopts= -q --tb=short \
  scripts/test_select/test_selector.py::test_every_read_site_is_declared_exactly
```

205 bestanden. Der einzelne Selektortest scheitert an genau einer Meldung.

```text
lcnc-webui/e2e/http-paths.spec.ts: 'readFileSync(replay, "utf8")' found 4 times, the table says 3
```

Kontrolle mit der Zahl 4 nur im Prozess. Ergebnis `[]`.

```bash
python3 -B - <<'PY'
import sys,dataclasses
from pathlib import Path
sys.path.insert(0,'scripts')
from test_select import reads
p='lcnc-webui/e2e/http-paths.spec.ts'
reads.READ_SITES[p]=tuple(dataclasses.replace(r,count=4) if r.text=='readFileSync(replay, "utf8")' else r for r in reads.READ_SITES[p])
print("reads.problems with 4:",reads.problems(Path.cwd()))
PY
```

## A und C · Wrapper, Weg über die volle Warteschlange, Zeitfenster, Werkzeugzustände

Aus `/home/cnc/lcnc-suite-abort/lcnc-webui`. Node lädt die echte
Markierung, das Telemetriemodul ohne HMR und die Zustandsfunktion.
`evaluate`, Browser und Transport sind Attrappen. Der periodische
Timer ist stummgeschaltet. Die Zeitprobe verwendet zwei echte
Playwright-Polls mit den Fristen und Bedingungen des Tests und
simuliert die Zustellung und das verspätete Sichtbarwerden.

```bash
node <<'JS'
const fs = require("node:fs"), vm = require("node:vm"), ts = require("typescript");
const { expect } = require("@playwright/test");
const read = p => fs.readFileSync(p, "utf8");
const run = (source, env) => vm.runInNewContext(ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS }
}).outputText, env);
(async () => {
  const ev = {}, sent = [], env = {
    exports: {}, location: {href: "http://mock/"}, URL, Blob, Request, performance,
    setTimeout: () => 1, addEventListener: (e,f) => ev[e] = f,
    navigator: {sendBeacon: u => {sent.push(["beacon",u]); return true;}},
    fetch: async (u,init) => {sent.push(["fetch",u]); return {ok:true,headers:new Headers()};}
  };
  env.window = env;
  let counter=0;
  const harness = { exports:{}, randomUUID: () => "00000000-0000-4000-8000-00000000001"+(++counter), setTimeout,clearTimeout };
  const src = read("e2e/httpRecord.ts");
  run(src.slice(src.indexOf("const MARK_MS"),src.indexOf("const marksOf")),harness);
  const page = {isClosed:()=>false,url:()=>env.location.href,
    evaluate: async (f,n)=>vm.runInNewContext("("+f+")(name)",Object.assign(env,{name:n}))};
  run(read("src/ws/telemetry.ts").split("if (import.meta.hot)")[0],env);
  await harness.exports.markUnloadBeacons(page);
  for(let n=0;n<31;n++) env.exports.emitTelemetry("event");
  ev.beforeunload(); ev.pagehide();
  env.fetch("/plain",{method:"POST"});
  console.log("31 + beforeunload + pagehide",sent);
  sent.length=0;
  await harness.exports.markUnloadBeacons(page);
  env.navigator.sendBeacon("/telemetry","one");
  await env.fetch("/telemetry?key=t",{method:"post",keepalive:true});
  console.log("re-mark",sent);
  const offset = {exports:{}};
  run(read("src/viewer/toolOffsetState.ts"),offset);
  for (const [z,gcodes] of [[0,[490]],[0,[431]],[0,null],[42,[430]]])
    console.log(z,gcodes,offset.exports.toolOffsetState({tool_number:8,tool_table_z:65,tool_offset:[0,0,z],gcodes}));
  const t = performance.now(), ms = () => Math.round(performance.now()-t);
  let delivered, visible;
  setTimeout(() => {delivered=ms(); setTimeout(()=>visible=ms(),500);},430);
  await expect.poll(async()=>JSON.stringify(delivered?[{type:"pointercancel"}]:[]),{timeout:2000})
    .toContain('"type":"pointercancel"');
  const noticed=ms();
  await expect.poll(async()=>!!visible,{timeout:400}).toBe(true);
  console.log("green",{delivered,noticed,visible,delta:visible-delivered});
})().catch(e=>{console.error(e);process.exitCode=1})
JS
```

- 31 Ereignisse und `beforeunload` lösen schon beim 32. Ereignis
  den Fetch mit der ersten Marke aus. `pagehide` schickt das Beacon
  mit der zweiten. `/plain` bleibt unverändert. Nach erneutem Markieren
  bekommt das Beacon die neue Nonce mit `.1`, der Fetch `.2` und
  `key=t` bleibt erhalten.
- Bei Tabellen-Z 65 und aktivem Z 0 liefert nur `[490]` den Zustand
  `off, g49: true`. Bei `[431]` und fehlenden G-Codes steht `g49: false`.
  Bei aktivem Z 42 und `[430]` kommt `other, z: 42`.
- Der gemessene Lauf ergab in ms `green { delivered: 431, noticed: 857, visible: 936, delta: 505 }`.
  Der zweite Poll sieht nach 79 ms Erfolg, die 505 ms ab Zustellung
  bleiben unentdeckt. Die exakten Zeiten schwanken. Das ist ein
  Gegenbeispiel für die Testbedingung. Eine Verzögerung im Produkt
  wurde damit nicht gemessen.

**Abgrenzung der Ursache.** In `~/gate-tmp/mg-beacon2.logs/http/`
steht für `1.c115` die zweite Dokumentanfrage bei 1797695850598
und `pageclosing` bei 1797695851862. Im zugehörigen Mock-Log
(`replay/*63b17b46*.jsonl`) stehen beide POSTs bei 1797695851888.
Das sind 1290 ms seit der zweiten Dokumentanfrage. Das Log verzeichnet
keinen Typ für den unmarkierten id-losen Kontakt. Der 2000-ms-Timer
dieses zweiten Dokuments erklärt das Zeitfenster allein nicht.

## B · Halteknöpfe an `c1305174`

Aus `/home/cnc/lcnc-suite-hold/lcnc-webui`. Statische Kontrolle der
Definitionen und der direkt angegebenen Props in den Vue-Vorlagen.

```bash
node <<'JS'
const fs=require("node:fs"), {parse}=require("@vue/compiler-sfc");
const defs=fs.readFileSync("src/machineControls.ts","utf8").split("\n").filter(l=>l.includes("hold: true"));
console.log("hold definitions",defs.length,"other root",defs.filter(l=>/\b(icon|inline|area|value): true/.test(l)));
let flags=[],corners=[];
for(const file of fs.readdirSync("src").filter(f=>f.endsWith(".vue"))){
 const walk=n=>{
   if(n.tag==="MachineBtn"){
     const props=n.props.map(p=>p.arg?.content??p.name);
     if(props.some(k=>["inline","icon","area","value"].includes(k)))
       flags.push([file,n.loc.source.split(">")[0].slice(0,60)]);
     if(n.loc.source.includes("cornerLabel")) corners.push(file);
   }
   for(const c of n.children??[]) walk(c);
 };
 const tpl=parse(fs.readFileSync("src/"+file,"utf8")).descriptor.template;
 if(tpl) walk(tpl.ast);
}
console.log("forms",flags,"corners",corners)
JS
```

28 Halte-Definitionen, davon keine mit anderer Wurzelform.
Keine direkte Umstellung auf eine solche Form in den untersuchten
Vorlagen. Alle sieben `cornerLabel`-Treffer liegen in `JogStrip.vue`.
Der vorhandene Bericht `~/gate-tmp/rg-hold1.json` nennt bei
`c1305174` 1376 von 1376 bestandene Browserfälle und einen Fehler
im nachfolgenden Replay bei `lifecycle.spec.ts`. Kein eigener Browserlauf.
