# R856 · Aufzeichnungsende im Test der Programmidentität

Verglichen wurden `69f538ba` und `fb3b0406001d3848b363ceca77c27ef972e82a4b`. Der einzige geänderte Pfad ist `lcnc-webui/e2e/program-identity.spec.ts`. `git diff --check aa05002d..fb3b0406` war sauber.

## Methode

Die Node-Probe liest `record`, `frames` und `noA2UnderC` direkt aus beiden Git-Ständen und verwendet Playwrights `expect`. Eine geordnete Warteschlange simuliert die Bildrückrufe. Bei jedem Bild laufen die bereits eingetragenen Rückrufe in Reihenfolge. Ein im Rückruf geplanter nächster Durchgang bleibt bis zum nächsten Bild in der Warteschlange. Das prüft den Ablauf der Testfunktionen unter dieser Annahme. Browserlast und tatsächliches Zeichnen sind hier nicht simuliert.

Das erste Bild zeigt A2. Im zweiten Bild heißt die Datei C. Im Fall `gap` erscheinen C und sein Pfad zwischen dieser Aufnahme und dem Ende der Aufzeichnung. Bei `already` hat die Aufzeichnung C bereits gesehen. Die anderen vier Fälle prüfen, ob der Test die vorgesehene Fehlermeldung noch liefert. In allen zwölf Abläufen war nach dem Ende der Aufzeichnung kein Rückruf mehr vorgemerkt. Ein weiteres Bild änderte die Aufzeichnung nicht.

| Fall | `69f538ba` | `fb3b0406` |
|---|---|---|
| C unmittelbar vor dem Ende sichtbar | 2 Bilder, C fehlt | 3 Bilder, bestanden |
| C bereits aufgenommen | 3 Bilder, bestanden | 4 Bilder, bestanden |
| C nie gezeichnet | C fehlt | C fehlt |
| A2-Text unter C | A2 unter C erkannt | A2 unter C erkannt |
| A2-Version unter C | A2 unter C erkannt | A2 unter C erkannt |
| Gezeichneter Pfad ohne Vorschau | erkannt | erkannt |

## Wiederholung ab Repository-Wurzel

```sh
NODE_PATH=$PWD/lcnc-webui/node_modules node <<'JS'
const {execFileSync} = require("node:child_process");
const assert = require("node:assert/strict");
const ts = require("typescript"), {expect} = require("@playwright/test");
const spec = "lcnc-webui/e2e/program-identity.spec.ts";
async function check(head, mode) {
  const src = execFileSync("git", ["show", head+":"+spec], {encoding:"utf8"});
  const block = src.slice(src.indexOf("type Frame ="), src.indexOf("/** What the viewer draws"));
  const js = ts.transpileModule(block, {compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText;
  const queue = new Map();
  let file="a2.ngc", code="(A2)", shown=400, path=true, id=0;
  const win = {__viewerDiag:{getShownVersion:()=>shown, getPathBox:()=>path ? {} : null}};
  const doc = {querySelector:s=>({textContent:s===".fileName"?file:code})};
  const raf = cb=>{queue.set(++id,cb);return id;};
  const frame = ()=>{for (const [key,cb] of [...queue]) if (queue.delete(key)) cb(17);};
  const page = {evaluate:async f=>f()};
  const {record,frames,noA2UnderC} = new Function("window","document","requestAnimationFrame",
    "cancelAnimationFrame","expect", js+"\nreturn {record,frames,noA2UnderC}")(
      win,doc,raf,key=>queue.delete(key),expect);
  await record(page);
  file="c.ngc"; code=mode==="oldText"?"(A2)":"";
  shown=mode==="oldVersion"?400:null; path=mode==="orphan";
  frame();
  code="(C)"; shown=401; path=mode!=="never";
  if (mode==="already") frame();
  const result = frames(page);
  frame();
  const rec = await result;
  assert.equal(queue.size,0);
  const n=rec.length;
  frame();
  assert.equal(rec.length,n);
  assert.equal(n,2 + Number(mode==="already") + Number(head==="fb3b0406"));
  const reason = mode==="oldText" || mode==="oldVersion" ? /showed A2 under C/ :
    mode==="orphan" ? /drew a path while no preview was shown/ :
    mode==="never" || (mode==="gap" && head==="69f538ba") ? /C's own path drawn once shown/ : null;
  const judge = ()=>noA2UnderC(rec,400,401);
  if (reason) assert.throws(judge,reason); else judge();
  console.log(head,mode,n,reason?.source ?? "OK");
}
(async()=>{
  for(const head of ["69f538ba","fb3b0406"])
    for(const mode of ["gap","already","never","oldText","oldVersion","orphan"])
      await check(head,mode);
})().catch(e=>{console.error(e);process.exitCode=1;});
JS
```
