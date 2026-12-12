# R638 · Nachprüfung des Animationsstarts und der Breitenmessung

[Messwerte und Ergebnisse](maschinentag.r638.codex-evidence.json). Arbeitsverzeichnis lcnc-webui im getrennten Export von d11c9945. Browser mit einem Worker, ohne Playwright-Retries, am lokalen Mock unter der gemeinsamen Testsperre. Der Zusatzversuch mit direktem zweitem Kontakt wurde mit und ohne Vorablesung durchgeführt. Der Messwert sameAsFirst ist nur mit Vorablesung aussagekräftig.

## Unveränderter Build

Die Kontrollfälle second-r636b, other-r636 und den gemeinsamen Helfer probe-r636-common aus [R636](maschinentag.r636.codex-probes.md) sowie early-r637 und withoutpeek-r637 aus [R637](maschinentag.r637.codex-probes.md) übernehmen. Die vorhandenen F13-Specs bleiben im Original. Die Touch-Proben laufen nur in Chromium.

### playwright.codex.config.ts

```ts
import {defineConfig} from '@playwright/test';
import base from './playwright.config';
process.env.LCNC_FIREFOX_VERSION = "160.0";
const env=Object.fromEntries(Object.entries(process.env).filter(([k])=>!['DISPLAY','WAYLAND_DISPLAY'].includes(k)));
export default defineConfig({...base,workers:1,retries:0,webServer:undefined,reporter:[['list'],['json',{outputFile:'r638-browser.json'}]],
projects:[{name:'e2e',use:{browserName:'chromium'}},
{name:'firefox-core',use:{browserName:'firefox',channel:'moz-firefox',launchOptions:{executablePath:'/home/cnc/.cache/lcnc-suite/firefox/160.0-linux-aarch64/firefox/firefox',env}},testIgnore:/telemetry-metrics|touch-r635|second-r636|early-r637|withoutpeek-r637/}]});
```

### Browserauswahl nach npm run build

```sh
node node_modules/@playwright/test/cli.js test --config playwright.codex.config.ts e2e/hold-stall-mouse.spec.ts e2e/telemetry-metrics.spec.ts e2e/early-r637.spec.ts e2e/withoutpeek-r637.spec.ts e2e/second-r636b.spec.ts e2e/other-r636.spec.ts --workers=1 --retries=0 --grep 'F13|quick delayed|R636' --timeout 20000
```


## Klassenproben

Zusätzlich zu holdFill.test.ts und holdGesture.test.ts unter Vitest. Die 15 Proben aus R636 geben am Fake jetzt pending explizit an. Zwei neue Fälle prüfen die Reihenfolge beim Austausch sowie die Wirkung einer verspäteten Startbestätigung.

### src/codex-r638.test.ts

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
    pending: true, animationName: 'hold-fill-scope', startTime: 1100, currentTime: 0, finish: vi.fn(),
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

for (const pending of [true, false]) {
  it('replacement renews even when pending = ' + pending, async () => {
    const x = setup();
    x.animation.pending = pending;
    if (!pending) {
      x.ready(); await Promise.resolve();
      expect(x.writes).toHaveBeenCalledTimes(1);
      x.writes.mockClear();
    }
    x.hold.end("cancelled");
    let start!: () => void;
    const freshWrites = vi.fn();
    const fresh = {
      pending: true, animationName: 'hold-fill-scope', startTime: 1200, currentTime: 0,
      set playbackRate(rate: number) { freshWrites(rate); },
      ready: new Promise<void>(resolve => { start = resolve; }),
      effect: { getComputedTiming: () => ({duration: 500}) }
    };
    let held = true, cleared = false;
    const steps: string[] = [];
    const el = {
      classList: {
        remove(c: string) { held = false; steps.push('-' + c); },
        add(c: string) { held = true; steps.push('+' + c); },
      },
      getAnimations() {
        if (!held) { cleared = true; steps.push('clear'); return []; }
        steps.push(cleared ? 'new' : 'old');
        return [cleared ? fresh : x.animation];
      },
    } as unknown as Element;
    const next = new HoldFill(1100, 500);
    next.attach(el);
    expect(steps).toEqual(['old','-holding','clear','+holding','new']);
    x.ready(); await Promise.resolve();
    expect(x.writes).not.toHaveBeenCalled();
    expect(x.animation.finish).not.toHaveBeenCalled();
    expect(freshWrites).not.toHaveBeenCalled();
    x.timeline.currentTime = 1200;
    start(); await Promise.resolve();
    expect(freshWrites).toHaveBeenCalledExactlyOnceWith(1.25);
    next.end('probe','released');
    expect(emit).toHaveBeenCalledTimes(2);
    expect(emit.mock.calls[0]![1]).toMatchObject({end: 'cancelled', fit: pending ? 'none' : 'rate'});
    expect(emit.mock.calls[1]![1]).toMatchObject({end: 'released', fit:'rate', first_ms:100, rate:1.25});
    expect(x.frames.size).toBe(0);
  });
}
```


## Gegenproben

Nur im entbehrlichen Export. Die zwei Originaldateien vorab als ../original.js und ../base.css sichern. Der erste Versuch entfernt allein die Abfrage der zuvor verwendeten Animation. Die beiden CSS-Varianten entsprechen R637. Für die fehlende Transformation reicht der pünktliche Fall, der gezielt auf die Transformation prüft. Die beiden verspäteten Fälle können bei dieser Variante schon an der Startzeit oder der Vorbedingung scheitern.

### run-mutants-r638.py

```python
from pathlib import Path
from hashlib import sha256
import os,subprocess,json
js=Path("dist/static/index-CJzzQSsy.js")
css=Path("dist/static/index-LXCPxJik.css")
sources={js:Path("../original.js").read_bytes(),css:Path("../base.css").read_bytes()}
assert all(p.read_bytes()==data for p,data in sources.items())
def run(name,pattern):
    log=Path("../"+name+".log")
    with log.open('w') as output:
        res=subprocess.run(['node','node_modules/@playwright/test/cli.js','test','--config','playwright.codex.config.ts','e2e/telemetry-metrics.spec.ts','--project','e2e','--workers=1','--retries=0','--timeout','18000','--grep',pattern],stdout=output,stderr=subprocess.STDOUT)
    report=Path('r638-browser.json')
    target=Path("../"+name+".json")
    report.rename(target)
    print(name,res.returncode,json.loads(target.read_text())['stats'],flush=True)
def restore():
    for path,data in sources.items():path.write_bytes(data)
def js_change():
    from pathlib import Path
    from hashlib import sha256
    p=Path('dist/static/index-CJzzQSsy.js')
    b=Path('../original.js').read_bytes()
    assert b.count(b'B0.has(n)||!n.pending')==1
    p.write_bytes(b.replace(b'B0.has(n)||!n.pending',b'!n.pending'))
    print(sha256(p.read_bytes()).hexdigest())
def css3d_change():
    from pathlib import Path
    import hashlib
    p=Path('dist/static/index-LXCPxJik.css')
    s=Path('../base.css').read_bytes()
    a=b'transform:scaleX(0);animation:hold-fill-'
    b=b'@keyframes hold-fill-660a323e{to{transform:scaleX(1)}}'
    assert s.count(a)==s.count(b)==1
    p.write_bytes(s.replace(a,b'transform:translateZ(1px) scaleX(.5);animation:hold-fill-').replace(b,b'@keyframes hold-fill-660a323e{to{transform:translateZ(1px) scaleX(1)}}'))
    print(hashlib.sha256(p.read_bytes()).hexdigest())
def css_none():
    from pathlib import Path
    from hashlib import sha256
    css=Path("dist/static/index-LXCPxJik.css")
    data=Path('../base.css').read_bytes()
    assert data.count(b'transform:scaleX(0);animation:hold-fill-')==1
    css.write_bytes(data.replace(b'transform:scaleX(0);animation:hold-fill-',b'transform:none!important;animation:hold-fill-'))
    print(sha256(data).hexdigest(),sha256(css.read_bytes()).hexdigest())
try:
    for name,mutate,selector in [('no-weak',js_change,'second contact'),('css3d',css3d_change,'second contact'),('cssnone',css_none,'on a running hold starts the fill again from empty;')]:
        restore()
        mutate()
        run(name,selector)
finally:
    restore()
    assert all(p.read_bytes()==data for p,data in sources.items())
    print('restored',flush=True)
```
