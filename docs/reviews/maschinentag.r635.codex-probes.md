# R635 · Proben am F13-Haltebalken

Im isolierten Export von 8f6dff18 in lcnc-webui mit npm run build gebaut.
Playwright verwendete den lokalen Mock der Suite, jeweils einen Worker, keine Wiederholungen und die gemeinsame Testsperre. Die eigenen Browserproben sammeln Messwerte. Ein erfolgreicher Lauf einer solchen Probe bedeutet, dass die Messung abgeschlossen ist. Das Urteil über die Beobachtungen steht im [Review](maschinentag.review.md). [Messwerte und Testprotokoll](maschinentag.r635.codex-evidence.json).

## Erster Lauf

Die folgenden Dateien in lcnc-webui ergänzen. Gemeinsame Auswahl mit hold-stall-mouse.spec.ts und telemetry-metrics.spec.ts über den Ausdruck „R635|F13“. Beide Bestandstests blieben unverändert. Beim ersten Lauf kamen in den drei eigenen Firefox-Proben über die Route keine auswertbaren Zeilen an. Dort gilt der zweite Messweg unten.

### playwright.codex.config.ts

```ts
import {defineConfig} from '@playwright/test';
import base from './playwright.config';
process.env.LCNC_FIREFOX_VERSION = "160.0";
const env=Object.fromEntries(Object.entries(process.env).filter(([k])=>!['DISPLAY','WAYLAND_DISPLAY'].includes(k)));
export default defineConfig({...base,workers:1,retries:0,webServer:undefined,reporter:[['list'],['json',{outputFile:'r635-browser.json'}]],
projects:[{name:'e2e',use:{browserName:'chromium'}},
{name:'firefox-core',use:{browserName:'firefox',channel:'moz-firefox',launchOptions:{executablePath:'/home/cnc/.cache/lcnc-suite/firefox/160.0-linux-aarch64/firefox/firefox',env}},testIgnore:/telemetry-metrics|touch-r635/}]});
```

### e2e/probe-r635-common.ts

```ts
import { test, expect, type Page } from "./test";
import { ctl, MOCK } from "./ctl";



const PERMS_ALL = {
  idle: true, jog: true, override: true, ready: true, run: true, pause: false, resume: false, step: true, abort: true,
  spindleStop: true, probe: true, zero: true, machineFrame: true, goZero: true, planeFrame: true, touchoff: true,
  touchoffRotary: true, twpCapture: true, surfaceComp: true, safety: true, setup: true, sourceWrite: true,
  toolTableWrite: true, armed: true, always: true, programLoad: true, modeManual: true, modeCoord: true,
  parameterRead: true, g30Write: true, spindleManual: true, armEnable: true, estopReset: true,
};

type Ev = Record<string, any>;

/** Every telemetry event the page posts from now on; `fail` answers the
 *  first n POSTs with a 500 (the transport's loss). */
async function capture(page: Page, fail = 0): Promise<{ events: Ev[]; failed: Ev[][] }> {
  const events: Ev[] = [];
  const failed: Ev[][] = [];
  await page.route("**/telemetry", async (route) => {
    const batch: Ev[] = [];
    for (const line of (route.request().postData() ?? "").split("\n")) {
      if (!line) continue;
      try { batch.push(JSON.parse(line)); } catch { /* not ours */ }
    }
    if (failed.length < fail) {
      failed.push(batch);
      await route.fulfill({ status: 500, body: "" });
      return;
    }
    events.push(...batch);
    await route.fulfill({ status: 204, body: "" });
  });
  return { events, failed };
}


export async function setup(page:Page){
 const {events}=await capture(page);
 await ctl({op:'reset'});
 await page.goto(MOCK);
 await expect(page.locator("input.setupInput").first()).toBeVisible();
 await ctl({ op: "quiet", on: true });
 await ctl({op:'status_delta',data:{active_file:'/A.ngc',homed:[1,1,1],permissions:PERMS_ALL}});
 const btn=page.getByRole('button',{name:'Unhome All',exact:true});
 await expect(btn).toBeEnabled();
 const box=(await btn.boundingBox())!;
 await page.mouse.move(box.x+box.width/2,box.y+box.height/2);
 await ctl({op:'clearCmds'});
 return {btn,box,events};
}
export async function watchFill(page:Page){
 await page.evaluate(()=>{
  const w=window as any;w.fits=[];w.downs=[];
  window.addEventListener('pointerdown',e=>w.downs.push({ms:performance.now(),pointer:e.pointerId,trusted:e.isTrusted}),true);
  const d=Object.getOwnPropertyDescriptor(Animation.prototype,'playbackRate')!;
  Object.defineProperty(Animation.prototype,'playbackRate',{...d,set(v){
   if(!this.animationName?.startsWith('hold-fill'))return d.set!.call(this,v);
   const sample=()=>({startVsPress:this.startTime-w.downs.at(-1).ms,nowVsPress:Number(document.timeline.currentTime)-w.downs.at(-1).ms,current:this.currentTime,progress:this.effect.getComputedTiming().progress,rate:this.playbackRate});
   const before=sample();d.set!.call(this,v);
   w.fits.push({before,after:sample()});
  }});
 });
}
```

### e2e/probe-r635.spec.ts

```ts
import {test,expect,type Page} from './test';
import {ctl,MOCK} from './ctl';
import {setup, watchFill} from './probe-r635-common';
test.use({ viewport: { width: 1280, height: 800 } });
test('R635 control at 100 ms blockade',async({page})=>{
 const {btn,events}=await setup(page);
 await watchFill(page);
 await page.evaluate(()=>window.addEventListener('pointerdown',()=>{const start=performance.now();queueMicrotask(()=>{while(performance.now()-start<100){}})},{once:true}));
 await page.mouse.down();
 await page.waitForFunction(()=>!!(window as any).fits.length);
 await expect.poll(async()=>((await ctl({op:'lastCmds'})) as any).cmds.filter((c:any)=>c.cmd==='unhome_all').length).toBe(1);
 await page.mouse.up();
 await expect.poll(()=>events.filter(e=>e.kind==='hold.fill').length).toBe(1);
 console.log('R635 control '+JSON.stringify({events:events.filter(e=>e.kind.startsWith('hold.')),samples:await page.evaluate(()=>(window as any).fits)}));
});
test('R635 reduced motion',async({page})=>{
 await page.emulateMedia({reducedMotion:'reduce'});
 const {btn,events}=await setup(page);
 await page.mouse.down();
 const obs=await btn.evaluate(async b=>{
  const a=b.getAnimations({subtree:true}).find(a=>(a as CSSAnimation).animationName?.startsWith('hold-fill'));
  if(a)await a.ready;
  await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
  return {reduce:matchMedia('(prefers-reduced-motion: reduce)').matches,css:getComputedStyle(b,'::after').animationName,progress:a?.effect?.getComputedTiming().progress};
 });
 await page.mouse.up();
 await expect.poll(()=>events.filter(e=>e.kind==='hold.refused').length).toBe(1);
 console.log('R635 reduced '+JSON.stringify({obs,events:events.filter(e=>e.kind.startsWith('hold.'))}));
});
test('R635 replacement press on same control',async({page})=>{
 const {btn,events}=await setup(page);
 await watchFill(page);
 await page.mouse.down();
 await page.waitForFunction(()=>Number(document.querySelector('button.holding')?.getAnimations({subtree:true}).find(a=>(a as CSSAnimation).animationName?.startsWith('hold-fill'))?.currentTime)>140);
 const obs=await btn.evaluate(async b=>{
  const fill=()=>b.getAnimations({subtree:true}).find(a=>(a as CSSAnimation).animationName?.startsWith('hold-fill'));
  const first=fill()!, before=first.currentTime, box=b.getBoundingClientRect();
  b.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,button:0,pointerId:42,pointerType:'touch',clientX:box.x+box.width/2,clientY:box.y+box.height/2}));
  await new Promise(r=>requestAnimationFrame(r));
  const second=fill();
  return {same:second===first,before,after:second?.currentTime,progress:second?.effect?.getComputedTiming().progress};
 });
 await page.mouse.up();
 await expect.poll(()=>events.filter(e=>e.kind==='hold.refused').length).toBe(2);
 console.log('R635 replacement '+JSON.stringify({obs,events:events.filter(e=>e.kind.startsWith('hold.')),samples:await page.evaluate(()=>(window as any).fits)}));
});
```

### e2e/touch-r635.spec.ts

```ts
import {test,expect} from './test';
import {setup,watchFill} from './probe-r635-common';
test.use({ viewport:{width:1280,height:800},hasTouch:true });
test('R635 two trusted contacts on same control',async({page})=>{
 const {btn,box,events}=await setup(page);
 await watchFill(page);
 const c=await page.context().newCDPSession(page);
 const points=[{x:box.x+box.width*.3,y:box.y+box.height*.5,id:1},{x:box.x+box.width*.7,y:box.y+box.height*.5,id:2}];
 await c.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:points.slice(0,1)});
 await page.waitForFunction(()=>{
  const a=document.querySelector('button.holding')?.getAnimations({subtree:true}).find(a=>(a as CSSAnimation).animationName?.startsWith('hold-fill'));
  if(!a||Number(a.currentTime)<145)return false;
  (window as any).anim=a;return true;
 });
 await c.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:points});
 const obs=await btn.evaluate(async b=>{
  await new Promise(r=>requestAnimationFrame(r));const w=window as any;
  const a=b.getAnimations({subtree:true}).find(a=>(a as CSSAnimation).animationName?.startsWith('hold-fill'));
  return {downs:w.downs,fits:w.fits,same:a===w.anim,progress:a?.effect?.getComputedTiming().progress};
 });
 await c.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
 await expect.poll(()=>events.some(e=>e.kind==='hold.refused')).toBe(true);
 console.log('R635 touch '+JSON.stringify({obs,events:events.filter(e=>e.kind.startsWith('hold.'))}));
});
```

## Zweiter Messweg

Für Firefox die Zeilen am fetch-Aufruf beobachten und den Aufruf weiterreichen. Nur probe-r635.spec.ts ausführen. Im ersten Durchgang meldete matchMedia trotz emulateMedia false. Für den Befund zur reduzierten Bewegung zählt ausschließlich die separate Probe mit gesetzter Firefox-Präferenz und matchMedia gleich true.

### Beobachter

```diff
--- ../probe-r635-common.ts
+++ e2e/probe-r635-common.ts
@@ -13,28 +13,19 @@

 type Ev = Record<string, any>;

-/** Every telemetry event the page posts from now on; `fail` answers the
- *  first n POSTs with a 500 (the transport's loss). */
-async function capture(page: Page, fail = 0): Promise<{ events: Ev[]; failed: Ev[][] }> {
-  const events: Ev[] = [];
-  const failed: Ev[][] = [];
-  await page.route("**/telemetry", async (route) => {
-    const batch: Ev[] = [];
-    for (const line of (route.request().postData() ?? "").split("\n")) {
-      if (!line) continue;
-      try { batch.push(JSON.parse(line)); } catch { /* not ours */ }
-    }
-    if (failed.length < fail) {
-      failed.push(batch);
-      await route.fulfill({ status: 500, body: "" });
-      return;
-    }
-    events.push(...batch);
-    await route.fulfill({ status: 204, body: "" });
-  });
-  return { events, failed };
+async function capture(page: Page) {
+ await page.addInitScript(()=>{
+  const w=window as any;w.rows=[];
+  const send=window.fetch.bind(window);
+  window.fetch=(url,init)=>{
+   if(url==='/telemetry' && typeof init?.body==='string'){
+    for(const line of init.body.split('\n'))if(line)w.rows.push(JSON.parse(line));
+   }
+   return send(url,init);
+  };
+ });
+ return {events:()=>page.evaluate(()=>(window as any).rows as Ev[])};
 }
-

 export async function setup(page:Page){
  const {events}=await capture(page);
```

### Aufruf

```diff
--- ../probe-r635.spec.ts
+++ ../probe-r635-ff.spec.ts
@@ -10,8 +10,8 @@
  await page.waitForFunction(()=>!!(window as any).fits.length);
  await expect.poll(async()=>((await ctl({op:'lastCmds'})) as any).cmds.filter((c:any)=>c.cmd==='unhome_all').length).toBe(1);
  await page.mouse.up();
- await expect.poll(()=>events.filter(e=>e.kind==='hold.fill').length).toBe(1);
- console.log('R635 control '+JSON.stringify({events:events.filter(e=>e.kind.startsWith('hold.')),samples:await page.evaluate(()=>(window as any).fits)}));
+ await expect.poll(async()=>(await events()).filter(e=>e.kind==='hold.fill').length).toBe(1);
+ console.log('R635 control '+JSON.stringify({events:(await events()).filter(e=>e.kind.startsWith('hold.')),samples:await page.evaluate(()=>(window as any).fits)}));
 });
 test('R635 reduced motion',async({page})=>{
  await page.emulateMedia({reducedMotion:'reduce'});
@@ -24,8 +24,8 @@
   return {reduce:matchMedia('(prefers-reduced-motion: reduce)').matches,css:getComputedStyle(b,'::after').animationName,progress:a?.effect?.getComputedTiming().progress};
  });
  await page.mouse.up();
- await expect.poll(()=>events.filter(e=>e.kind==='hold.refused').length).toBe(1);
- console.log('R635 reduced '+JSON.stringify({obs,events:events.filter(e=>e.kind.startsWith('hold.'))}));
+ await expect.poll(async()=>(await events()).filter(e=>e.kind==='hold.refused').length).toBe(1);
+ console.log('R635 reduced '+JSON.stringify({obs,events:(await events()).filter(e=>e.kind.startsWith('hold.'))}));
 });
 test('R635 replacement press on same control',async({page})=>{
  const {btn,events}=await setup(page);
@@ -41,6 +41,6 @@
   return {same:second===first,before,after:second?.currentTime,progress:second?.effect?.getComputedTiming().progress};
  });
  await page.mouse.up();
- await expect.poll(()=>events.filter(e=>e.kind==='hold.refused').length).toBe(2);
- console.log('R635 replacement '+JSON.stringify({obs,events:events.filter(e=>e.kind.startsWith('hold.')),samples:await page.evaluate(()=>(window as any).fits)}));
+ await expect.poll(async()=>(await events()).filter(e=>e.kind==='hold.refused').length).toBe(2);
+ console.log('R635 replacement '+JSON.stringify({obs,events:(await events()).filter(e=>e.kind.startsWith('hold.')),samples:await page.evaluate(()=>(window as any).fits)}));
 });
```

### Nur für die Wiederholung mit Firefox-Präferenz

```diff
--- ../playwright.codex.config.ts
+++ playwright.codex.config.ts
@@ -4,4 +4,4 @@
 const env=Object.fromEntries(Object.entries(process.env).filter(([k])=>!['DISPLAY','WAYLAND_DISPLAY'].includes(k)));
 export default defineConfig({...base,workers:1,retries:0,webServer:undefined,reporter:[['list'],['json',{outputFile:'r635-browser.json'}]],
 projects:[{name:'e2e',use:{browserName:'chromium'}},
-{name:'firefox-core',use:{browserName:'firefox',channel:'moz-firefox',launchOptions:{executablePath:'/home/cnc/.cache/lcnc-suite/firefox/160.0-linux-aarch64/firefox/firefox',env}},testIgnore:/telemetry-metrics|touch-r635/}]});
+{name:'firefox-core',use:{browserName:'firefox',channel:'moz-firefox',launchOptions:{firefoxUserPrefs:{'ui.prefersReducedMotion':1},executablePath:'/home/cnc/.cache/lcnc-suite/firefox/160.0-linux-aarch64/firefox/firefox',env}},testIgnore:/telemetry-metrics|touch-r635/}]});
```

### In diesem Durchgang die Emulation weglassen

```diff
--- ../probe-r635-ff.spec.ts
+++ e2e/probe-r635.spec.ts
@@ -14,7 +14,6 @@
  console.log('R635 control '+JSON.stringify({events:(await events()).filter(e=>e.kind.startsWith('hold.')),samples:await page.evaluate(()=>(window as any).fits)}));
 });
 test('R635 reduced motion',async({page})=>{
- await page.emulateMedia({reducedMotion:'reduce'});
  const {btn,events}=await setup(page);
  await page.mouse.down();
  const obs=await btn.evaluate(async b=>{
```

## Beschleunigte Animation in Chromium

Mit dem zweiten Messweg und dem unveränderten Build die folgende Datei im Projekt e2e ausführen. Der Vergleich der Backend-Knoten ordnet die Ebene dem Pseudoelement zu.

### e2e/layer-r635.spec.ts

```ts
import {test,expect} from './test';
import {setup,watchFill} from './probe-r635-common';
import {ctl} from './ctl';
test.use({ viewport:{width:1280,height:800} });
test('R635 Chromium layer', async ({page})=>{
 const {events,box}=await setup(page);
 const cd=await page.context().newCDPSession(page);
 let layers:any[]=[];
 cd.on('LayerTree.layerTreeDidChange',e=>{layers=e.layers??[]});
 await cd.send('LayerTree.enable');
 const {root}=await cd.send('DOM.getDocument');
 await watchFill(page);
 await page.evaluate(()=>window.addEventListener('pointerdown',()=>{
   const stamp=performance.now();
   queueMicrotask(()=>{while(performance.now()-stamp<100){}});
 },{once:true}));
 await page.mouse.down();
 await page.waitForFunction(()=>!!(window as any).fits.length);
 const {nodeId}=await cd.send('DOM.querySelector',{nodeId:root.nodeId,selector:'button.holding'});
 const {node}=await cd.send('DOM.describeNode',{nodeId});
 const after=node.pseudoElements?.find(p=>p.pseudoType==='after')?.backendNodeId;
 const candidates=await Promise.all(layers.filter(l=>l.backendNodeId===after || (Math.abs(l.width-box.width)<6 && Math.abs(l.height-box.height)<6)).map(async l=>({
    backendNodeId:l.backendNodeId,width:l.width,height:l.height,
    ...await cd.send('LayerTree.compositingReasons',{layerId:l.layerId}).catch(()=>({}))
 })));
 await expect.poll(async()=>((await ctl({op:'lastCmds'})) as any).cmds.filter((c:any)=>c.cmd==='unhome_all').length).toBe(1);
 await page.mouse.up();
 await expect.poll(async()=>(await events()).filter(e=>e.kind==='hold.fill').length).toBe(1);
 console.log('R635 layer '+JSON.stringify({after,candidates,button:node.backendNodeId,box,events:(await events()).filter(e=>e.kind.startsWith('hold.')),samples:await page.evaluate(()=>(window as any).fits)}));
});
```

## Sprung im temporären Build

Ausschließlich im entbehrlichen Build die Position beim Eintritt in fit um 40 ms vorsetzen und anschließend den unveränderten F13-Fall in hold-stall-mouse.spec.ts in beiden Browsern ausführen. Nach diesem Versuch wurde der Ausgangsstand der Datei wiederhergestellt.

### Einmalige Änderung des lokalen Bundles

```python
from pathlib import Path
import hashlib
js=Path('dist/static/index-gff5qAHe.js')
orig=js.read_bytes()
key=b'if(!this.live||this.anim!==t)return;const n=Number(document.timeline.currentTime)'
assert orig.count(key)==1
Path('../r635-original.js').write_bytes(orig)
js.write_bytes(orig.replace(key,key.replace(b'return;',b'return;t.currentTime=Number(t.currentTime)+40;')))
for b in [orig, js.read_bytes()]:print(hashlib.sha256(b).hexdigest())
```

## Klassenprüfung

Mit Vitest zusammen mit holdFill.test.ts und holdGesture.test.ts ausgeführt. Die Fortsetzungen und Zeitstempel sind hier absichtlich vorgegeben.

### src/codex-r635.test.ts

```ts
import { afterEach, expect, it, vi } from 'vitest';
import { HoldFill } from './holdFill';
import { HoldGesture, type HoldEnd } from './holdGesture';

const emit = vi.hoisted(() => vi.fn());
vi.mock('./ws/telemetry', () => ({ emitTelemetry: emit }));
afterEach(() => { vi.unstubAllGlobals(); emit.mockClear(); });

function setup(withAnimation = true) {
  const frames = new Map<number, FrameRequestCallback>();
  let seq = 0;
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => { frames.set(++seq, cb); return seq; });
  vi.stubGlobal('cancelAnimationFrame', (n: number) => { frames.delete(n); });
  const timeline = { currentTime: 1100 };
  vi.stubGlobal('document', { timeline });
  let now = 1000;
  const timers: (() => void)[] = [];
  const scheduler = { now: () => now, setTimeout: (fn: () => void) => timers.push(fn), clearTimeout: () => {} };
  let ready!: () => void;
  const writes = vi.fn();
  const animation = {
    animationName: 'hold-fill-scope', startTime: 1100, currentTime: 0, finish: vi.fn(),
    set playbackRate(rate: number) { writes(rate); },
    ready: new Promise<void>(r => { ready = r; }),
    effect: { getComputedTiming: () => ({ duration: 500 }) },
  };
  const el = { getAnimations: () => withAnimation ? [animation] : [] } as unknown as Element;
  const hold = new HoldGesture(scheduler, 500, {
    fire: () => fill.end('probe', 'fire'),
    ended: why => fill.end('probe', why),
  });
  const fill = new HoldFill(hold.startedAt, 500);
  fill.attach(el);
  return { timeline, frames, timers, ready, writes, animation, hold, fill,
    time: (t: number) => { now = t; },
    frame: (t: number) => { const cb = frames.get(seq)!; frames.delete(seq); cb(t); } };
}

for (const end of ['released', 'left', 'cancelled', 'moved', 'target', 'gate', 'unmount', 'hidden', 'blur', 'stalled'] as const satisfies ReadonlyArray<HoldEnd>) {
  it('late ready and continuations after ' + end, async () => {
    const x = setup();
    const lateTick = x.frames.get(1)!;
    if (end === 'stalled') { x.time(1210); x.timers[1]!(); }
    else x.hold.end(end);
    x.hold.end('cancelled');
    x.fill.end('probe','fire');
    x.timers[0]!();
    lateTick(1200);
    x.ready();
    await Promise.resolve();
    expect(x.frames.size).toBe(0);
    expect(x.writes).not.toHaveBeenCalled();
    expect(x.animation.finish).not.toHaveBeenCalled();
    expect(emit).toHaveBeenCalledTimes(1);
    expect(emit).toHaveBeenCalledWith('hold.fill', expect.objectContaining({
      end, first_ms: null, rate: null, frames: 0, max_gap_ms: 0,
    }));
  });
}

it('a rAF stamp just before the press and one after it', async () => {
  const x = setup();
  x.frame(995); x.frame(1012);
  x.ready(); await Promise.resolve();
  x.hold.end('released');
  expect(emit).toHaveBeenCalledWith('hold.fill', expect.objectContaining({
    frames: 2, max_gap_ms: 12, first_ms: 100, rate: 1.25,
  }));
});

it('16 ms left at fit, then fire, then release', async () => {
  const x = setup();
  x.timeline.currentTime = x.animation.startTime = 1484;
  x.ready(); await Promise.resolve();
  expect(x.animation.finish).toHaveBeenCalledTimes(1);
  expect(x.writes).not.toHaveBeenCalled();
  for (let i = 1; i < 5; i++) { x.time(1000 + i * 100); x.timers[i]!(); }
  x.time(1500); x.timers[0]!();
  x.hold.end('released');
  expect(emit).toHaveBeenCalledTimes(1);
  expect(emit).toHaveBeenCalledWith('hold.fill', expect.objectContaining({
    end: 'fire', first_ms: 484, rate: null, frames: 0, max_gap_ms: 0,
  }));
});

it('no animation, no fill row', () => {
  const x = setup(false);
  x.hold.end('gate');
  expect(x.frames.size).toBe(0);
  expect(emit).not.toHaveBeenCalled();
});
```
