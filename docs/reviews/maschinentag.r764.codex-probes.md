# R764 · Nachprüfung von MT-I233 und MT-I234 · 22. Dezember 2026

Kopf `0a6a251734699a225c0e9f5169b9569bcdcced03`, Delta ab
`a670cb05`, Basis `49dd6f0f`. Temporärer Git-Auszug, lokales
Mock-Gateway, Chromium headless und Projektsperre. Der Vite-Build
stimmt nach `diff -qr` mit dem Inhalt von
`/home/cnc/lcnc-suite-3b2c/lcnc-webui/dist` überein. Der Diff seit
R763 enthält Oberfläche, Tests und Dokumentation. `git diff --check`
über das Gesamtpaket war sauber.

## Wiederholung ohne Kontroll-CSS

Die 13 ausgewählten Projektfälle und die drei unveränderten Fälle
`reach763.spec.ts` aus [R763](maschinentag.r763.codex-probes.md)
bestanden in 53,5 s. Der Test stellt die Kettenmeldung neben Home All,
12 messages, Refresh und Abort. Die Maße sind CSS-Pixel. Die
Dialogaufnahmen zeigen die zum Listenanfang gescrollte Ansicht der
ergänzenden Mausradprobe.

| Fenster | Hauptzeile allein | Mit Spindelhinweis | Tabelle mit zwei Hinweisen in R763 | Jetzt | Tabellenkopf |
| --- | ---: | ---: | ---: | ---: | ---: |
| [595 × 795 Desktop](maschinentag.r764.dialog-595.png) | 174 | 174 | 0 | 112 | 24,5 |
| 1000 × 800 Desktop | 579 | 579 | 29 | 112 | 24,5 |
| [1280 × 800 Touch](maschinentag.r764.dialog-1280.png) | 859 | 699,98 | 45 | 144 | 52 |

![Beide Warnungen neben der vollen Knopfreihe bei 595 CSS-Pixeln](maschinentag.r764.banner.png)

Die neuen Fälle in `banner-abort.spec.ts:145–201` prüfen außerdem
900 und 1024 px. Für die erste und letzte Zeile, die Suche und jeden
vorhandenen Hinweis treffen nach dem Scrollen jeweils über 90 Prozent
der vertikalen Mittellinie das Element oder einen Nachfahren.

## Zusätzliche Proben

- Bei 999 und 1000 px stehen beide Texte untereinander, bei 1001 und
  1002 px nebeneinander. Auf beiden Seiten der Grenze blieb der Hinweis
  ungekürzt und per Zeiger erreichbar. Bei 1001 px blieben in beiden
  Dichten 420,98 px für die Hauptzeile. Das Rechteck von Abort blieb
  bei jeder Breite vor und nach dem Zuschalten des Hinweises gleich.
- Der erste Mausradversuch in der Touch-Ansicht scrollte die Liste
  versehentlich wieder ans Ende. Beim unteren Stand des äußeren
  Bereichs traf dessen Mitte (y = 324,5) die schon bei y = 315
  beginnende Tabelle. Die korrigierte Probe prüft das Ziel vor jedem
  Radereignis. Beide Wiederholungen in beiden Dichten bestanden
  (4/4 in 17,7 s). Auch bei offenem Dialog wechselten Trip, Kette und
  die bedingte Spindelmeldung wie vorgesehen.
- Eine separate Probe mit emulierten Touch-Ereignissen in Chromium
  öffnete den Dialog bei 1280 × 800 per Tap, scrollte erst den äußeren
  Inhalt und dann die Tabelle bis zur letzten der zwölf Meldungen und
  schloss den Dialog per Tap (1/1 in 5,2 s).

Die Läufe belegen das Verhalten am Mock. Kein eigener LinuxCNC-,
Hardware- oder Merge-Gate-Lauf. Der vorhandene Offline-Bericht
`~/gate-tmp/bk-c764a/report.json` nennt den geprüften Kopf und PASS.
Im Backend-Protokoll stehen 4518 Tests und 7217 Untertests, in
`pyright.log` null Fehler und null Warnungen.

## Wiederholen im temporären Auszug

Die beiden folgenden Testdateien und `reach763.spec.ts` unter
`lcnc-webui/e2e/` ablegen. In `lcnc-webui` mit installierten
Abhängigkeiten ausführen.

```sh
unset LAYOUT_CONTROL
python3 -I ../scripts/test_support/heavy_lock.py --who R764-build -- node_modules/.bin/vite build
python3 -I ../scripts/test_support/heavy_lock.py --who R764-suite -- \
  npm run test:e2e -- --project=e2e --workers=1 --reporter=list \
  e2e/reach763.spec.ts e2e/banner-abort.spec.ts e2e/feedback-channels.spec.ts \
  -g 'R763 |the chain line|banner has two tiers|always there, live|a safety trip'
python3 -I ../scripts/test_support/heavy_lock.py --who R764-edge -- \
  npm run test:e2e -- --project=e2e --workers=1 --reporter=list e2e/edge764.spec.ts --repeat-each=2
python3 -I ../scripts/test_support/heavy_lock.py --who R764-touch -- \
  npm run test:e2e -- --project=e2e --workers=1 --reporter=list e2e/touch764.spec.ts
```

### `edge764.spec.ts`

```ts
import { test, expect } from "./test";
import { ctl } from "./ctl";
import { PROFILES, openLayout, setLayoutState, settleLayout } from "./layout-fixtures";

const chain = "watchdog (webui-safety) not connected — heartbeat safety inactive; trip latch (webui-hb-latch) not in HAL — stall would not trip ESTOP";
const spindle = {direction:1,speed:1000};
for(const touch of [false,true]) test("R764 "+(touch?"touch":"desktop"), async ({page})=>{
  test.setTimeout(60000);
  const p=PROFILES[0], width=touch?1280:595, height=touch?800:795;
  await openLayout(page,p,{name:"R764",width,height,touch});
  await setLayoutState(page,p,"unhomed");
  await ctl({op:"raw",frame:{type:"status_error",error:"probe"}});
  const state=(open=true,dir=1,trip=false)=>ctl({op:"status_delta",
    envelope:{safety_chain_incomplete:chain,rfl_spindle_open:open?spindle:null,
      safety_trip:trip?{reason:"hal_heartbeat_timeout",id:"codex764"}:null},
    data:{spindle_direction:dir}});
  await state(false);
  for(let i=0;i<12;i++) await ctl({op:"raw",frame:{type:"reply",cmd:"banner-probe",ok:false,error:"probe "+i}});
  const banner=page.locator(".statusBanner"), mark=banner.locator(".bannerBehind");
  const line=banner.locator(".bannerContent > .bannerError");
  for(const name of ["Home All","Refresh","12 messages","Abort"])
    await expect(banner.getByRole("button",{name,exact:true})).toBeVisible();
  await expect(line).toContainText("SAFETY CHAIN INCOMPLETE");
  const abort=banner.locator("[data-banner-abort]");
  for(const w of [1000,1001,999,1002,width]){
    await page.setViewportSize({width:w,height});
    await state(false);
    await expect(mark).toHaveCount(0);
    await settleLayout(page);
    const before=await abort.boundingBox();
    await state();
    await expect(mark).toHaveText("Check spindle");
    await settleLayout(page);
    const m=await mark.evaluate(el=>{
      const r=el.getBoundingClientRect();
      const b=el.parentElement!.querySelector(".bannerError")!.getBoundingClientRect();
      return {main:b.width,stacked:r.top>=b.bottom-0.5,
        cut:el.scrollWidth-el.clientWidth,hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
    });
    console.log("WIDTH",JSON.stringify({w,touch,...m}));
    expect(m.stacked).toBe(w<=1000);
    expect(m.main).toBeGreaterThan(150);
    expect(m.cut).toBe(0);
    expect(m.hit).toBe(true);
    expect(await abort.boundingBox()).toEqual(before);
  }
  if(!touch) await banner.screenshot({path:"../r764-banner.png"});
  await mark.click();
  const dialog=page.locator(".msgContent"), notes=dialog.locator(".statusNote.error");
  const table=dialog.locator(".msgTable"), rows=table.locator("tbody tr");
  await expect(notes).toHaveCount(2);
  await expect(notes.last()).toContainText("and press Spindle Stop");
  await expect(rows).toHaveCount(12);
  const wheel=async (loc:any,down:boolean)=>{
    const box=(await loc.boundingBox())!;
    const x=box.x+box.width/2, y=box.y+(loc===dialog ? 20 : box.height/2);
    const overTable=await table.evaluate((el,pos)=>el.contains(document.elementFromPoint(...pos)),[x,y] as const);
    expect(overTable).toBe(loc===table);
    if(loc===dialog) console.log("OUTER",JSON.stringify(await table.evaluate((el,p)=>{
      const t=el.getBoundingClientRect();
      return {top:t.top,oldY:p[1],oldHitsTable:el.contains(document.elementFromPoint(...p)),innerTop:el.scrollTop};
    },[x,box.y+box.height/2] as const)));
    await page.mouse.move(x,y);
    await page.mouse.wheel(0,down?2400:-2400);
    await expect.poll(()=>loc.evaluate((el:HTMLElement,d:boolean)=>
        d?el.scrollHeight-el.scrollTop-el.clientHeight:el.scrollTop,down)).toBeLessThan(2);
  };
  await wheel(dialog,true);
  await wheel(table,true);
  const hit=(row:any)=>row.locator(".msgText").evaluate((el:HTMLElement)=>{
    const r=el.getBoundingClientRect();
    return el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  });
  await expect.poll(()=>hit(rows.last())).toBe(true);
  await wheel(table,false);
  await wheel(dialog,true);
  expect(await table.evaluate(el=>el.scrollTop)).toBe(0);
  await expect.poll(()=>hit(rows.first())).toBe(true);
  await expect(dialog.locator("input.msgSearch")).toBeInViewport();
  console.log("LIST",touch,await table.evaluate(el=>el.clientHeight));
  await page.screenshot({path:"../r764-dialog-"+width+".png"});
  await wheel(dialog,false);
  await expect(notes.first()).toBeInViewport();
  await state(true,0,true);
  await expect(line).toContainText("SAFETY TRIPPED");
  await expect(mark).toHaveCount(0);
  await expect(notes.first()).toContainText("SAFETY TRIPPED");
  await expect(notes.last()).toContainText("Spindle state unconfirmed");
  await expect(notes.last()).not.toContainText("press Spindle Stop");
  await state(true,0);
  await expect(mark).toBeVisible();
  await expect(notes.first()).toContainText(chain);
  await expect(notes).toHaveCount(2);
  await page.getByRole("button",{name:"Close messages",exact:true}).click();
});
```

### `touch764.spec.ts`

```ts
import { test, expect } from "./test";
import { ctl } from "./ctl";
import { PROFILES, openLayout, setLayoutState } from "./layout-fixtures";
test.use({hasTouch:true});
test("R764 touch scroll",async({page})=>{
  const p=PROFILES[0];
  await openLayout(page,p,{name:"touch",width:1280,height:800,touch:true});
  await setLayoutState(page,p,"unhomed");
  await ctl({op:"raw",frame:{type:"status_error",error:"probe"}});
  await ctl({op:"status_delta",data:{spindle_direction:1},envelope:{
    safety_chain_incomplete:"watchdog (webui-safety) not connected — heartbeat safety inactive; trip latch (webui-hb-latch) not in HAL — stall would not trip ESTOP",
    rfl_spindle_open:{direction:1,speed:1000}}});
  for(let i=0;i<12;i++) await ctl({op:"raw",frame:{type:"reply",cmd:"banner-probe",ok:false,error:"probe "+i}});
  await page.locator(".bannerBehind").tap();
  const dialog=page.locator(".msgContent"), table=dialog.locator(".msgTable");
  await expect(dialog.locator(".statusNote")).toHaveCount(2);
  await expect(table.locator("tbody tr")).toHaveCount(12);
  const cdp=await page.context().newCDPSession(page);
  const swipe=async(x:number,y:number,dy:number)=>{
    const point=(f:number)=>[{id:1,x,y:y+dy*f}];
    await cdp.send("Input.dispatchTouchEvent",{type:"touchStart",touchPoints:point(0)});
    for(let i=1;i<=8;i++) await cdp.send("Input.dispatchTouchEvent",{type:"touchMove",touchPoints:point(i/8)});
    await cdp.send("Input.dispatchTouchEvent",{type:"touchEnd",touchPoints:[]});
  };
  const out=(await dialog.boundingBox())!, x=out.x+out.width/2;
  await swipe(x,out.y+175,-160);
  await expect.poll(()=>dialog.evaluate(el=>el.scrollHeight-el.scrollTop-el.clientHeight)).toBeLessThan(2);
  const box=(await table.boundingBox())!;
  const hit=(first:boolean)=>table.locator("tbody tr:"+(first?"first":"last")+"-child .msgText").evaluate(el=>{
    const r=el.getBoundingClientRect();
    return el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  });
  await expect.poll(()=>hit(true)).toBe(true);
  for(let i=0;i<10 && !await hit(false);i++) {
    await swipe(x,box.y+box.height-10,25-box.height);
    await page.waitForTimeout(150);
  }
  await expect.poll(()=>hit(false)).toBe(true);
  await page.getByRole("button",{name:"Close messages",exact:true}).tap();
  await expect(dialog).toHaveCount(0);
});
```
