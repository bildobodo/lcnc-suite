# R763 · Spindelhinweis und Meldungsdialog · 22. Dezember 2026

Geprüft an `a670cb0592ae460ed1896c005c950c4ffa0348fe`, Delta ab
`e7c0d79d`, Basis `49dd6f0f`. Der Diff enthält sechs Dateien, sämtliche
Änderungen liegen in `lcnc-webui` und `docs`. `git diff --check` ist
sauber. Der vorhandene Bericht `~/gate-tmp/bk-c763a/report.json` nennt
diesen Kopf, PASS und keine ausgelassene Prüfung im Offline-Lauf.
Das Backend-Protokoll nennt 4518 Tests und 7217 Untertests.

## Browser

Temporärer Git-Auszug mit den installierten Abhängigkeiten des
Produkt-Worktrees. Der Vite-Build ist nach `diff -qr` identisch mit
`/home/cnc/lcnc-suite-3b2c/lcnc-webui/dist`. In `lcnc-webui` liefen
unter der Projektsperre mit dem lokalen Mock-Gateway **28 von 28**
Tests der beiden geänderten Dateien. Kein eigener Lauf an LinuxCNC.
Die nachgestellten Statuskombinationen prüfen die Darstellung. Sie
liefern keine Aussage zu ihrer Häufigkeit an einer Maschine.

```sh
python3 -I ../scripts/test_support/heavy_lock.py --who R763-build -- node_modules/.bin/vite build
python3 -I ../scripts/test_support/heavy_lock.py --who R763-suite -- \
  npm run test:e2e -- --project=e2e --workers=1 --reporter=list \
  e2e/banner-abort.spec.ts e2e/feedback-channels.spec.ts
```

Eine zusätzliche Zustandsfolge bei 595, 900 und 1280 CSS-Pixeln
bestand in allen drei Fenstern. Ausgehend von `all-actions` in
`banner-abort.spec.ts` wurde das Feld `program_unconfirmed` entfernt
und die Kettenmeldung einmal allein und einmal mit offenem Eintrag
gesendet. Der Hinweis war an allen 13 Prüfpunkten der Funktion
`whole` erreichbar. Bei offenem Dialog wechselte die Richtung von 1
auf 0. Die zweite Meldung verlor dabei auch im Detail die Aufforderung
zum Stoppen. Bei einzeln zurückgenommenen Feldern blieb jeweils eine
Meldung übrig. Mit Trip und beiden Feldern zeigten sich die Trip-Zeile
mit Acknowledge und im Dialog Trip und Spindel. Nach dem Status ohne
Trip erschienen die Kettenmeldung und der Spindelhinweis. Ein
`server_shutdown` bei offener Spindel ergab ebenfalls beide Hinweise.

## MT-I233 · Hauptzeile mit voller Knopfreihe

595 × 795 CSS-Pixel bei Desktop-Dichte wie `portrait-150-css` aus
`banner-abort.spec.ts`. Fenstergröße im Headless-Browser, kein neuer
Profilzoom. Dieselbe Sicherheitsmeldung mit Home All, 12 messages,
Refresh und Abort. Die Aufnahmen zeigen den kurzen Kettengrund aus
der Probe unten.

| Zustand | Hauptzeile | Aufnahme |
| --- | ---: | --- |
| Nur Kettenmeldung | 174 px | ![Kettenmeldung ohne Spindelhinweis](maschinentag.r763.row-false.png) |
| Zusätzlich offene Spindel | 15 px | ![Kettenmeldung mit Spindelhinweis](maschinentag.r763.row-true.png) |

Der Hinweis belegt 151 px plus 8 px Abstand. Nach dem Öffnen des
Dialogs entfällt der Zähler, dann sind es wieder 128 px für die
Hauptzeile. Die Messung vor dem Öffnen ist entscheidend.

## MT-I234 · Zwei Meldungen verdrängen die Liste

Zwölf Einträge stehen im DOM. Die Höhen sind in CSS-Pixeln angegeben.
Die letzte Spalte prüft nach `scrollIntoView`, ob wenigstens ein
Punkt in der Mitte der ersten Zeile über deren gesamte Höhe auf die
Zeile oder einen ihrer Nachfahren trifft.

| Fenster | Nur Kette lang | Nur Spindel | Beide, kurz oder lang | Tabellenkopf | Treffer bei beiden |
| --- | ---: | ---: | ---: | ---: | --- |
| [595 × 795 Desktop](maschinentag.r763.dialog-595.png) | 137,09 | 191,09 | 0 | 24,5 | nein |
| 1000 × 800 Desktop | 119 | 119 | 29 | 24,5 | ja, nur ein schmaler Streifen |
| [1280 × 800 Touch](maschinentag.r763.dialog-1280.png) | 135 | 135 | 45 | 52 | nein |

Die Dialogaufnahmen zeigen den langen Kettengrund. Bei 595 px endet
die Suchzeile dann 76,91 px unterhalb des Inhaltsbereichs. Der äußere
Dialog schneidet bei `overflow: clip` ab. Schon mit dem kurzen Grund
allein zusammen mit der offenen Spindel ist die Tabelle 0 px hoch.
Sobald nur noch eine der zwei Meldungen steht, gelingt der Treffer
an allen drei Breiten.

## Reproduktion und CSS-Gegenprobe

In einem temporären Auszug als `lcnc-webui/e2e/reach763.spec.ts`
speichern. Die Aufnahmen oben stammen aus dem Messlauf vor Ergänzung
der roten Assertions. Die folgende Probe wiederholt den Aufbau ohne
Screenshots. Das erste Kommando ergibt **zwei rote Fälle** (595, 1280)
und einen grünen (1000). Das zweite ergibt **drei grüne Fälle**.
Die bedingte CSS-Regel dient allein der Eingrenzung. Die Werte sind
keine Designvorgabe. In der Kontrolle blieb das Rechteck von Abort
gleich, bei 595 px standen der Hauptzeile wieder 174 px zur Verfügung
und die erste Meldung war in allen Fenstern erreichbar.

```sh
python3 -I ../scripts/test_support/heavy_lock.py --who R763-red -- \
  npm run test:e2e -- --project=e2e --workers=1 --reporter=list e2e/reach763.spec.ts
LAYOUT_CONTROL=1 python3 -I ../scripts/test_support/heavy_lock.py --who R763-control -- \
  npm run test:e2e -- --project=e2e --workers=1 --reporter=list e2e/reach763.spec.ts
```

```ts
import { test, expect } from "./test";
import { ctl } from "./ctl";
import { openLayout, PROFILES, setLayoutState, settleLayout } from "./layout-fixtures";

const short = "watchdog (webui-safety) not connected — heartbeat safety inactive";
const long = short + "; trip latch (webui-hb-latch) not in HAL — stall would not trip ESTOP";
for (const width of [595, 1000, 1280]) test("R763 " + width, async ({page}) => {
  test.setTimeout(60000);
  const p = PROFILES[0];
  await openLayout(page,p,{name:"probe",width,height:width===595?795:800,touch:width===1280});
  if(process.env.LAYOUT_CONTROL) await page.addStyleTag({content:`
    @media(max-width:700px){
      .bannerContent:has(.bannerBehind) {
        flex-direction:column; align-items:flex-start; justify-content:center;
        font-size:var(--fs-base); line-height:1.15;
      }
      .bannerContent:has(.bannerBehind) > span { max-width:100%;margin:0; }
    }
    .msgContent:has(.statusNote + .statusNote) { overflow:auto; }
    .msgContent:has(.statusNote + .statusNote) > .msgTable { flex:1 0 140px; }
    .msgContent:has(.statusNote + .statusNote) > .statusNote { flex:none; }
  `});
  await setLayoutState(page,p,"unhomed");
  await ctl({op:"raw",frame:{type:"status_error",error:"probe: LinuxCNC gone"}});
  const update = (reason:string|null,on:boolean) => ctl({op:"status_delta",
    envelope:{safety_chain_incomplete:reason,rfl_spindle_open:on?{direction:1,speed:1000}:null},
    data:{spindle_direction:0}});
  const b=page.locator(".statusBanner"), line=b.locator(".bannerContent > .bannerError");
  const mark=b.locator(".bannerBehind");
  await update(short,false);
  for(let i=0;i<12;i++) await ctl({op:"raw",frame:{type:"reply",cmd:"banner-probe",ok:false,error:"probe "+i}});
  for(const name of ["Home All","Refresh","12 messages","Abort"])
    await expect(b.getByRole("button",{name,exact:true})).toBeVisible();
  await expect(line).toContainText("SAFETY CHAIN INCOMPLETE");
  const abort=b.locator("[data-banner-abort]");
  const prev=await abort.boundingBox();
  for(const on of [false,true]) {
    await update(short,on);
    await expect(mark).toHaveCount(on?1:0);
    await settleLayout(page);
    await page.evaluate(async()=>{await Promise.allSettled(document.querySelector(".bannerContent")!.getAnimations({subtree:true}).filter(a=>a.playState==="running").map(a=>a.finished));});
    console.log("ROW",width,on,await line.evaluate(el=>el.getBoundingClientRect().width));
    expect.soft((await line.boundingBox())!.width,"primary line").toBeGreaterThan(120);
    expect.soft(await abort.boundingBox()).toEqual(prev);
    if(on) expect.soft(await mark.evaluate(m=>m.scrollWidth-m.clientWidth)).toBe(0);
  }
  await mark.click();
  const notes=page.locator(".msgContent .statusNote.error");
  await expect(notes).toHaveCount(2);
  await expect(notes.last()).toContainText("Spindle state unconfirmed");
  await expect(page.locator(".msgTable tbody tr")).toHaveCount(12);
  for(const [label,reason,on] of [
    ["both-short",short,true],["both-long",long,true],["chain",long,false],["spindle",null,true]
  ] as const) {
    await update(reason,on);
    await expect(notes).toHaveCount(on && reason?2:1);
    if(reason) await expect(notes.first()).toContainText(reason);
    if(on) await expect(notes.last()).toContainText("Spindle state unconfirmed");
    await settleLayout(page);
    console.log("BOX",width,label,await page.evaluate(()=>{
      const rect=(s:string)=>document.querySelector(s)!.getBoundingClientRect();
      const bottom=rect(".msgContent").bottom;
      return JSON.stringify({noteOver:Array.from(document.querySelectorAll(".msgContent > .statusNote")).at(-1)!.getBoundingClientRect().bottom-bottom,
        searchOver:rect(".msgSearchRow").bottom-bottom, table:rect(".msgTable").height,
        head:rect(".msgTable thead").height,clip:getComputedStyle(document.querySelector(".msgContent")!.parentElement!).overflow});
    }));
    const row=page.locator(".msgTable tbody tr").first();
    await row.evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
    await settleLayout(page);
    const hit=await row.evaluate(el=>{
      const r=el.getBoundingClientRect();
      for(let y=Math.ceil(r.top)+1;y<r.bottom-1;y++)
        if(el.contains(document.elementFromPoint(r.x+r.width/2,y))) return true;
      return false;
    });
    console.log("REACH",width,label,hit);
    expect.soft(hit,"row after scroll "+label).toBe(true);
  }
});
```

## Auswahl der Meldungen

Als `lcnc-webui/codex763.cjs` mit `node codex763.cjs` ausführen.
Die Ausschnitte sind auf diesen Kopf bezogen. Die Probe wertet die
Vue-Berechnungen und das Berechtigungsmodell ohne DOM aus.
**480 Kombinationen** bestanden. In den 240 Zuständen mit offenem
Eintrag erschienen die Spindelworte genau einmal. In 16 davon stand
in Text und Detail die Aufforderung zum Stoppen.

```js
const fs=require("node:fs"), ts=require("typescript"), assert=require("node:assert/strict");
function load(source) {
  const exports={};
  const js=ts.transpileModule(source,{compilerOptions:{
    module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
  new Function("require","exports","assert",js)(require,exports,assert);
  return exports;
}
const src=(name,a,b)=>fs.readFileSync("src/"+name,"utf8").split("\n").slice(a-1,b).join("\n");
const app=(a,b)=>src("App.vue",a,b);
const view=load([
  'import {computed,ref} from "vue";',src("lcnc.ts",18,19),
  'export function probe(applyClientOverlay){',
  'const safetyTrip=ref(null),safetyTripReasonLabel=ref("trip"),serverShuttingDown=ref(false);',
  'const safetyChainIncomplete=ref(null),rflSpindleOpen=ref(false),readerStale=ref(true);',
  'const st=ref({}),statusFresh=ref(true),armed=ref(false),busy=ref(false),simMode=ref(false);',
  app(237,257),'return null; });',app(302,303),app(1060,1075),app(1454,1461),
  'return (msg,fresh,trip,shutdown)=>{',
  'st.value=msg.data; statusFresh.value=fresh;safetyTrip.value=trip?{}:null;serverShuttingDown.value=shutdown;',
  src("ws/statusStore.ts",870,874),
  'return bannerNotes.value;};}'
].join("\n")).probe(load(fs.readFileSync("src/permissions.ts","utf8")).applyClientOverlay);
let total=0,stop=0;
for(const dir of [1,0,-1,null,undefined]) for(const gate of [true,false,undefined])
for(const fresh of [true,false]) for(const trip of [true,false]) for (const chain of [true,false])
for(const shutdown of [true,false]) for(const open of [true,false]){
  const msg={data:{spindle_direction:dir,permissions:{spindleStop:gate}},
    safety_chain_incomplete:chain?"watchdog down":null,rfl_spindle_open:open?{direction:1,speed:1000}:null};
  const out=view(msg,fresh,trip,shutdown);
  const higher=trip?"safety":chain?"safety-chain":shutdown?"shutdown":null;
  const keys=higher?[higher]:[];
  if(open) keys.push("spindle-open");
  if(!keys.length) keys.push("reader-stale");
  assert.deepEqual(out.map(b=>b.key),keys);
  if(open){
    const b=out.at(-1),action=fresh && gate===true && (dir===1||dir===-1);
    assert.equal(b.text,action?"Spindle may still be running — stop it":"Spindle state unconfirmed — check the spindle");
    assert.equal(b.detail.includes("press Spindle Stop"),action);
    if(action)stop++;
  }
  total++;
}
console.log({total,stop});
```
