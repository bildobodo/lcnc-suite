# R639 · Telemetrie bei der zweiten Haltegeste

[Ergebnisse und Messwerte](maschinentag.r639.codex-evidence.json) für `5ffcccc7`. Der Test bündelt `src/holdFill.ts` mit dem echten Transport aus `src/ws/telemetry.ts`. Auf einer leeren Seite liest er die Animation des Pseudoelements unabhängig von der Meldung. Er fängt nur die ausgehenden Batches im Browser ab. Eine Maschine oder ein Gateway ist dafür nicht erforderlich.

Die zweite Geste trifft die erste einmal vor und einmal nach deren Start. Die CSS-Regel `.keep` überlebt den Klassenwechsel, bei `.gone` entfällt die Füllung genau beim Wiederherstellen der Klasse. Die Varianten `-fast` beenden sofort, `keep-full` erzwingt mit null Restzeit den Zweig `full`. Die zweite Geste erhält auch einen doppelten Abschlussaufruf. Ein Knopf ohne anfängliche Animation liefert keine Zeile. Für fehlende Füllung sind nach einem Frame `none` und `unread` zugelassen. Der erste Entwurf der Sonde erwartete hier nur `unread` und war für Chromiums noch ausstehenden Start zu eng.

## Ausführung

Im separaten Export von `5ffcccc7` unter `lcnc-webui` mit installierten Abhängigkeiten. Den folgenden Block als `codex-r639.mjs` speichern und unter der gemeinsamen Testsperre mit `FIREFOX_BIN` auf die gepinnte Firefox-Binärdatei ausführen. Die JSON-Datei liegt anschließend im übergeordneten Verzeichnis.

```js
import { chromium, firefox } from 'playwright';
import { build } from 'esbuild';
import assert from 'node:assert/strict';
import fs from 'node:fs';
const source = (await build({entryPoints:['src/holdFill.ts'], format:'iife', globalName:'Code', bundle:true,
  define:{'import.meta.hot':'false'}, write:false})).outputFiles[0].text;
const env = {...process.env};
delete env.DISPLAY;
delete env.WAYLAND_DISPLAY;
const result = [];
for (const driver of [chromium, firefox]) {
  const browser = await driver.launch(driver === chromium ? {} : {channel:'moz-firefox', env,
    executablePath: process.env.FIREFOX_BIN});
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(String(e)));
    await page.setContent('<style>button.holding:not(.gone)::after,button.keep::after { content:"";display:block;width:20px;height:10px;animation:hold-fill-test 500ms linear forwards } @keyframes hold-fill-test{from{transform:scaleX(0)}to{transform:scaleX(1)}}</style>');
    await page.addScriptTag({content:source});
    const runs = await page.evaluate(async () => {
      const rows = [], cases = [];
      const parse = text => rows.push(...text.split('\n').map(x=>JSON.parse(x)));
      const flushes = [];
      window.fetch = async (_,req) => { parse(req.body); return new Response(''); };
      Object.defineProperty(navigator,'sendBeacon',{value:(_,blob)=>{flushes.push(blob.text().then(parse));return true;}});
      const frame = () => new Promise(resolve=>requestAnimationFrame(resolve));
      for(const pending of [true,false]) for(const variant of ['renew','keep','gone','keep-fast','gone-fast','keep-full']){
        const b = document.createElement('button');
        document.body.appendChild(b);
        b.className = variant.startsWith('keep') ? 'keep' : 'holding';
        const a = new Code.HoldFill(performance.now(),500);
        a.attach(b);
        const animation = () => b.getAnimations({subtree:true})[0];
        const old = animation();
        if (!pending) { await old.ready; await frame(); }
        const pre = old.pending;
        a.end(variant,'cancelled');
        if (variant.startsWith('gone')) {
          const add = b.classList.add.bind(b.classList);
          b.classList.add = (...args) => add(...args,'gone');
        }
        const c = new Code.HoldFill(performance.now(),variant==='keep-full' ? 0 : 500);
        c.attach(b);
        const now = animation();
        const observed = now == null ? 'gone' : now === old ? 'keep' : 'renew';
        if (!variant.endsWith('-fast')) { if(now) await now.ready; await frame(); }
        c.end(variant,'released');
        c.end(variant,'duplicate');
        await frame();
        cases.push({variant,pending,pre,observed});
        b.remove();
      }
      const noFill = new Code.HoldFill(performance.now(),500);
      noFill.attach(document.body);
      noFill.end('empty','released');
      window.dispatchEvent(new Event('pagehide'));
      await Promise.all(flushes);
      return {cases,rows:rows.filter(x=>x.kind==='hold.fill'),rejections:rows.filter(x=>x.kind.startsWith('error.'))};
    });
    result.push({browser:driver.name(),version:browser.version(),...runs,errors});
    fs.writeFileSync('../probes.json',JSON.stringify(result,null,2)+'\n');
    assert.deepEqual(errors,[]);
    assert.deepEqual(runs.rejections,[]);
    assert.equal(runs.rows.length,2*runs.cases.length);
    runs.cases.forEach(({variant,pending,pre,observed},i)=>{
      const [a,c] = runs.rows.slice(2*i,2*i+2);
      console.log(driver.name(),variant,pending,pre,observed,a.fit,a.reused,c.fit,c.reused);
      assert.equal(pre,pending);
      assert.equal(observed,variant.split('-')[0]);
      assert.deepEqual([a.type,a.end,a.reused,c.type,c.end,c.reused],
        [variant,'cancelled',false,variant,'released',observed!=='renew']);
      const allowed = variant.endsWith('-fast') ? ['none'] : observed==='gone' ? ['none','unread'] : variant==='keep-full' ? ['full'] : ['rate'];
      const fit = c.fit;
      assert.ok(allowed.includes(fit));
      if (['none','unread'].includes(fit)) assert.deepEqual([c.first_ms,c.rate],[null,null]);
    });
  } finally { await browser.close(); }
}
```

## Gegenproben in Chromium

Jeweils eine Änderung in einer eigenen Kopie von `src/holdFill.ts` vornehmen und den Einstiegspunkt für esbuild auf diese Kopie setzen. Den Ausgabeort für jede Variante getrennt wählen.

- `this.reused = fill === old;` durch `this.reused = false;` ersetzen. Bereits `keep` mit ausstehendem Start scheitert am gemeldeten Wahrheitswert.
- `fill = findFill(el) ?? old;` durch `fill = findFill(el); if (!fill) return;` ersetzen. Die vier zweiten Gesten ohne neue Füllung fehlen im Bericht.
