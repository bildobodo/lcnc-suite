# R636 · Zweiter Druck mit spätem ersten Bild

Die [Messwerte](maschinentag.r636.codex-evidence.json) stammen aus einem isolierten Export von a29819c6. Arbeitsverzeichnis lcnc-webui, npm run build, ein Playwright-Worker unter der gemeinsamen Testsperre am lokalen Mock. Die unveränderten R635-Kontrollen stehen in [den vorigen Proben](maschinentag.r635.codex-probes.md), Abschnitt „Erster Lauf“. Für die neuen Messungen wird der Telemetrie-Body am weitergeleiteten fetch-Aufruf erfasst.

## Gegenfall

In Chromium mit zwei echten Touch-Kontakten auf „Unhome All“ liegt der 100-ms-Block nur auf dem zweiten Druck. Der erste Halt muss bereits über 140 ms Animationszeit erreicht haben. Die Messung erfasst den Druck in der Bubble-Phase und blockiert in der Mikroaufgabe vor der nächsten Darstellung. Die Messpunkte enthalten den rAF-Stempel, die tatsächliche Lesezeit und die aus dem berechneten CSS-Transform abgelesene Breite relativ zum vollen Balken. Eine Messung des angezeigten Bildschirminhalts steht aus.

Die letzte Assertion übernimmt die 20 ms Toleranz aus dem neuen F13-Wächter für die Startzeit der zweiten Animation. Die Ausgabe vor dieser Assertion behält auch Messungen fehlgeschlagener Fälle. Für den gezielten Lauf die Datei second-r636b.spec.ts im Projekt e2e mit --grep delayed --repeat-each 2 auswählen. Die Datei other-r636.spec.ts prüft dieselbe Hypothese mit einem synthetischen zweiten Druck in beiden Browsern. Ein Vorversuch mit zwei verzögerten Touch-Kontakten endete vor dem zweiten Kontakt durch die Stall-Erkennung und geht nicht ins Urteil ein.

### playwright.codex.config.ts

```ts
import {defineConfig} from '@playwright/test';
import base from './playwright.config';
process.env.LCNC_FIREFOX_VERSION = "160.0";
const env=Object.fromEntries(Object.entries(process.env).filter(([k])=>!['DISPLAY','WAYLAND_DISPLAY'].includes(k)));
export default defineConfig({...base,workers:1,retries:0,webServer:undefined,reporter:[['list'],['json',{outputFile:'r636-browser.json'}]],
projects:[{name:'e2e',use:{browserName:'chromium'}},
{name:'firefox-core',use:{browserName:'firefox',channel:'moz-firefox',launchOptions:{executablePath:'/home/cnc/.cache/lcnc-suite/firefox/160.0-linux-aarch64/firefox/firefox',env}},testIgnore:/telemetry-metrics|touch-r635|second-r636/}]});
```

### e2e/probe-r636-common.ts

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

async function capture(page: Page) {
 await page.addInitScript(()=>{
  const w=window as any;w.rows=[];
  const send=window.fetch.bind(window);
  window.fetch=(url,init)=>{
   if(url==='/telemetry' && typeof init?.body==='string'){
    for(const line of init.body.split('\n'))if(line)w.rows.push(JSON.parse(line));
   }
   return send(url,init);
  };
 });
 return {events:()=>page.evaluate(()=>(window as any).rows as Ev[])};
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

### e2e/second-r636b.spec.ts

```ts
import {enterTouch} from './touchMode';
import {test,expect} from './test';
import {ctl} from './ctl';
import {setup} from './probe-r636-common';
test.use({viewport:{width:1280,height:800}});
async function scenario(page:any, touch:boolean, blockMs:number){
 const {btn,events}=await setup(page);
 if(touch)await enterTouch(page);
 const box=(await btn.boundingBox())!;
 const pts=[{x:box.x+box.width*.3,y:box.y+box.height*.5,id:1},{x:box.x+box.width*.7,y:box.y+box.height*.5,id:2}];
 const cdp=touch?await page.context().newCDPSession(page):null;
 await page.evaluate((delay:number)=>{
   const w=window as any;
   w.reads=[];w.downs=[];
   window.addEventListener('pointerdown',e=>{
     const at=performance.now();
     const b=e.target as HTMLElement;
     const button=b.closest('button')!;
     const fill=()=>button.getAnimations({subtree:true}).find(a=>(a as CSSAnimation).animationName?.startsWith('hold-fill'));
     const i=w.downs.length;
     w.downs.push({at,id:e.pointerId,trusted:e.isTrusted});
     queueMicrotask(()=>{
       if(i===1)while(performance.now()-at<delay){}
       w.downs[i].blockEnd=performance.now()-at;
     });
     let count=0;
     const sample=(t:number)=>{
       const a=fill(),css=getComputedStyle(button,'::after').transform;
       w.reads.push({i,raf:++count,stampFromDown:t-at,readFromDown:performance.now()-at,active:button.classList.contains('holding'),
        sameAsFirst:!!a&&a===w.oldAnim,startFromDown:a?.startTime==null?null:Number(a.startTime)-at,
        current:a?.currentTime,progress:a?.effect?.getComputedTiming().progress,scaleX:new DOMMatrix(css).a,pending:a?.pending,rate:a?.playbackRate});
       if(count<3)requestAnimationFrame(sample);
     };
     requestAnimationFrame(sample);
   });
 },blockMs);
 if(cdp) await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:pts.slice(0,1)});
 else await page.mouse.down();
 await page.waitForFunction(()=>{
   const a=document.querySelector('button.holding')?.getAnimations({subtree:true}).find(a=>(a as CSSAnimation).animationName?.startsWith('hold-fill'));
   if(!a||Number(a.currentTime)<140)return false;
   (window as any).oldAnim=a;return true;
 });
 if(cdp)await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:pts});
 else await btn.evaluate(b=>{const rect=b.getBoundingClientRect();b.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,button:0,pointerId:42,pointerType:'touch',clientX:rect.x+rect.width/2,clientY:rect.y+rect.height/2}));});
 await page.waitForFunction(()=> (window as any).reads.some((r:any)=>r.i===1 && r.raf===3));
 if(cdp) await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
 else await page.mouse.up();
 await expect.poll(async()=>(await events()).filter((e:any)=>e.kind==='hold.fill').length).toBe(2);
 const obs=await page.evaluate(()=>({reads:(window as any).reads,downs:(window as any).downs}));
 const rows=(await events()).filter((e:any)=>e.kind.startsWith('hold.'));
 const fires=((await ctl({op:'lastCmds'})) as any).cmds.filter((c:any)=>c.cmd==='unhome_all').length;
 console.log('R636 sample '+JSON.stringify({blockMs,touch,obs,rows,fires}));
 expect(fires).toBe(0);
 const fills=rows.filter((e:any)=>e.kind==='hold.fill');
 expect(fills.map((r:any)=>r.end)).toEqual(['cancelled','released']);
 expect(obs.downs.length).toBe(2);
 if(touch) expect(obs.downs.every((d:any)=>d.trusted)).toBe(true);
 expect(fills[1].first_ms).toBeGreaterThanOrEqual(obs.downs[1].blockEnd-20);
}
test.describe('chromium two touches',()=>{
 test.use({hasTouch:true});
 test('R636 two touches clean',async({page})=>scenario(page,true,0));
 test('R636 two touches delayed',async({page})=>scenario(page,true,100));
});
```

### e2e/other-r636.spec.ts

```ts
import {test,expect} from './test';
import {ctl} from './ctl';
import {setup} from './probe-r636-common';
test.use({viewport:{width:1280,height:800}});
async function scenario(page:any, touch:boolean, blockMs:number){
 const {btn,box,events}=await setup(page);
 const pts=[{x:box.x+box.width*.3,y:box.y+box.height*.5,id:1},{x:box.x+box.width*.7,y:box.y+box.height*.5,id:2}];
 const cdp=touch?await page.context().newCDPSession(page):null;
 await page.evaluate((delay:number)=>{
   const w=window as any;
   w.reads=[];w.downs=[];
   window.addEventListener('pointerdown',e=>{
     const at=performance.now();
     const b=e.target as HTMLElement;
     const button=b.closest('button')!;
     const fill=()=>button.getAnimations({subtree:true}).find(a=>(a as CSSAnimation).animationName?.startsWith('hold-fill'));
     const i=w.downs.length;
     w.downs.push({at,id:e.pointerId,trusted:e.isTrusted});
     queueMicrotask(()=>{
       while(performance.now()-at<delay){}
       w.downs[i].blockEnd=performance.now()-at;
     });
     let count=0;
     const sample=(t:number)=>{
       const a=fill(),css=getComputedStyle(button,'::after').transform;
       w.reads.push({i,raf:++count,stampFromDown:t-at,readFromDown:performance.now()-at,active:button.classList.contains('holding'),
        sameAsFirst:!!a&&a===w.oldAnim,startFromDown:a?.startTime==null?null:Number(a.startTime)-at,
        current:a?.currentTime,progress:a?.effect?.getComputedTiming().progress,scaleX:new DOMMatrix(css).a,pending:a?.pending,rate:a?.playbackRate});
       if(count<3)requestAnimationFrame(sample);
     };
     requestAnimationFrame(sample);
   });
 },blockMs);
 if(cdp) await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:pts.slice(0,1)});
 else await page.mouse.down();
 await page.waitForFunction(()=>{
   const a=document.querySelector('button.holding')?.getAnimations({subtree:true}).find(a=>(a as CSSAnimation).animationName?.startsWith('hold-fill'));
   if(!a||Number(a.currentTime)<140)return false;
   (window as any).oldAnim=a;return true;
 });
 if(cdp)await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:pts});
 else await btn.evaluate(b=>{const rect=b.getBoundingClientRect();b.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,button:0,pointerId:42,pointerType:'touch',clientX:rect.x+rect.width/2,clientY:rect.y+rect.height/2}));});
 await page.waitForFunction(()=> (window as any).reads.some((r:any)=>r.i===1 && r.raf===3));
 if(cdp) await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
 else await page.mouse.up();
 await expect.poll(async()=>(await events()).filter((e:any)=>e.kind==='hold.fill').length).toBe(2);
 const obs=await page.evaluate(()=>({reads:(window as any).reads,downs:(window as any).downs}));
 const rows=(await events()).filter((e:any)=>e.kind.startsWith('hold.'));
 const fires=((await ctl({op:'lastCmds'})) as any).cmds.filter((c:any)=>c.cmd==='unhome_all').length;
 console.log('R636 sample '+JSON.stringify({blockMs,touch,obs,rows,fires}));
 expect(fires).toBe(0);
 const fills=rows.filter((e:any)=>e.kind==='hold.fill');
 expect(fills.map((r:any)=>r.end)).toEqual(['cancelled','released']);
 expect(obs.downs.length).toBe(2);
 if(touch) expect(obs.downs.every((d:any)=>d.trusted)).toBe(true);
 expect(fills[1].first_ms).toBeGreaterThanOrEqual(obs.downs[1].blockEnd-20);
}
test('R636 simulated second delayed',async({page})=>scenario(page,false,100));
```

## Getrennte Versuche im temporären Build

Beide Änderungen gehen separat vom Originalbundle aus. Für die Sprungprobe nur den unveränderten F13-Fall aus hold-stall-mouse.spec.ts in beiden Browsern aufrufen. Für die Neustartprobe die zwei Dateien oben und den neuen Touch-Fall aus telemetry-metrics.spec.ts auswählen. Am Ende wurde das Originalbundle anhand der Prüfsumme verifiziert.

### Mutation am Eintritt in fit

```python
from pathlib import Path
import hashlib
js=Path('dist/static/index-BLkp2yGk.js')
orig=js.read_bytes()
key=b'if(!this.live||this.anim!==t)return;const n=Number(document.timeline.currentTime)'
assert orig.count(key)==1
Path('../r636-original.js').write_bytes(orig)
js.write_bytes(orig.replace(key,key.replace(b'return;',b'return;t.currentTime=Number(t.currentTime)+40;')))
for b in [orig, js.read_bytes()]:print(hashlib.sha256(b).hexdigest())
```

### Prototyp für einen erneuten Browserstart

```python
from pathlib import Path
import hashlib
src=Path('../r636-original.js').read_bytes()
key=b'n.playbackRate=1,n.currentTime=0'
assert src.count(key)==1
p=Path('dist/static/index-BLkp2yGk.js')
p.write_bytes(src.replace(key,b'n.cancel(),n.playbackRate=1,n.play()'))
print(hashlib.sha256(p.read_bytes()).hexdigest())
```

## Klassenproben

Mit Vitest zusammen mit den unveränderten holdFill.test.ts und holdGesture.test.ts am Quellstand ausgeführt.

### src/codex-r636.test.ts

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
  vi.stubGlobal('performance', { now: () => now, timeOrigin: 0 });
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
      end, fit: 'none', first_ms: null, rate: null, frames: 0, max_gap_ms: end === 'stalled' ? 210 : 0,
    }));
  });
}

it('a rAF stamp just before the press and one after it', async () => {
  const x = setup();
  x.frame(995); x.frame(1012); x.frame(1100); x.time(1200);
  x.ready(); await Promise.resolve();
  x.hold.end('released');
  expect(emit).toHaveBeenCalledWith('hold.fill', expect.objectContaining({
    frames: 3, max_gap_ms: 100, first_ms: 100, rate: 1.25, fit: 'rate',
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
    end: 'fire', fit: 'full', first_ms: 484, rate: null, frames: 0, max_gap_ms: 500,
  }));
});

it('no animation, no fill row', () => {
  const x = setup(false);
  x.hold.end('gate');
  expect(x.frames.size).toBe(0);
  expect(emit).not.toHaveBeenCalled();
});

it('unread when start is missing', async () => {
  const x = setup();
  Object.assign(x.animation, { startTime: null });
  x.time(1100);
  x.ready(); await Promise.resolve();
  x.hold.end('released');
  expect(x.writes).not.toHaveBeenCalled();
  expect(x.animation.finish).not.toHaveBeenCalled();
  expect(emit).toHaveBeenCalledWith('hold.fill', expect.objectContaining({
    fit: 'unread', first_ms: null, rate: null, frames: 0, max_gap_ms: 100,
  }));
});
it('a pre-press frame cannot extend the next gap', () => {
  const x = setup();
  x.frame(995); x.frame(1012); x.time(1019);
  x.hold.end('released');
  expect(emit).toHaveBeenCalledWith('hold.fill', expect.objectContaining({
    fit: 'none', frames: 2, max_gap_ms: 12,
  }));
});
```
