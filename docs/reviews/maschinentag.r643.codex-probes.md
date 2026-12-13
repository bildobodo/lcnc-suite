# R643 · Gegenproben zu den Echtzeithalten · 13. Dezember 2026

Geprüft wurde `4d7a9599..6b1bd468`. Die [Messwerte](maschinentag.r643.codex-evidence.json) enthalten die F13-Versuche aus den vorhandenen Gate-Berichten und die eigenen Läufe. Die Kontrollfassung ist nur im temporären Archiv entstanden.

## Messung

Die Hilfsprobe läuft auf einer leeren Browserseite mit echten Uhren. Für jeden Aufruf von `requestAnimationFrame` meldet sie zuerst einen eigenen und dann den Rückruf des Helfers an. Beide bekommen den Zeitstempel desselben Browserframes. Der erste Rückruf kann den zweiten verzögern. Der Test ändert weder Zeitstempel noch `performance.now()`.

| Fall | Anordnung und Erwartung |
| --- | --- |
| `plain` | Normale Folge führt zum Erfolg. |
| `middle` | Einmal 310 ms Arbeit ab etwa 550 ms. Danach braucht es wieder ein ruhiges Fenster. |
| `last` | Wie zuvor, im ersten Frame ab 1 s. Die letzte Beobachtung muss die Lücke noch erfassen. |
| `no-frames` | Ohne Frame muss der Timer einen Fehler melden. |
| `not-calm` | Bei wiederholten Lücken muss der Fehler Lücken nennen. |
| `deadline` | Wie `last` mit 1.100 ms Frist. Die nächste mögliche Entscheidung fällt nach Ablauf. |
| `default-limit` | Erste Frame-Anmeldung um 18.550 ms verzögert, dann 670 ms Arbeit im entscheidenden Frame. Bei der unveränderten Frist von 20 s muss der Helfer scheitern. Nur in Chromium ausgeführt. |

In `probe` und `control` stehen bei `lastTwo` je Zeile der Frame-Zeitstempel seit dem ersten Frame und die Beobachtungszeit seit der ersten Anmeldung. `lastGap` gibt ihre Differenzen in derselben Reihenfolge an. `blocks` enthält je Block den relativen Frame-Zeitstempel, Beginn und Ende der Arbeit. Alle Zeiten sind in ms. `sinceBlockEnd` verwendet den vom Helfer gerundet gemeldeten Wert. Die Anforderung von ≥ 975 ms für das neue Fenster lässt der Messung 25 ms Spielraum. `fail` ist die erste Fehlerzeile des Helfers, bei erwarteter Zeitüberschreitung also ein erfolgreicher Test. Der eine Skip je Lauf ist die zweite Browserbelegung von `default-limit`.

## Nachstellen in einer temporären Kopie

Unter der Testsperre im Verzeichnis `lcnc-webui` eines Archivs von `6b1bd468` mit `scripts`, `test-fixtures` und den installierten Abhängigkeiten des Worktrees. Für die Originalfälle läuft der Mock der Test-Fixture. Für die isolierte Helferprobe genügt Playwright. Der Pfad zur lokalen Firefox-Version steht in der Konfiguration. In der Kopie erst den unveränderten Stand bauen und prüfen, anschließend die Zusatzdateien anlegen.

### playwright.codex.config.ts

```ts
import {defineConfig} from '@playwright/test';
import base from './playwright.config';
process.env.LCNC_FIREFOX_VERSION = "160.0";
const env=Object.fromEntries(Object.entries(process.env).filter(([k])=>!['DISPLAY','WAYLAND_DISPLAY'].includes(k)));
export default defineConfig({...base,workers:3,retries:0,webServer:undefined,reporter:[['list'],['json',{outputFile:process.env.REPORT}]],
projects:[{name:'e2e',use:{browserName:'chromium'}},
{name:'firefox-core',use:{browserName:'firefox',channel:'moz-firefox',launchOptions:{executablePath:'/home/cnc/.cache/lcnc-suite/firefox/160.0-linux-aarch64/firefox/firefox',env}},testIgnore:/telemetry-metrics|hold-stall\.spec/}]});
```

### Originalstand

```sh
set -eu
npm run build > ../build.log 2>&1 || { tail -10 ../build.log; exit 1; }
tail -2 ../build.log
npm test -- src/realTimeHolds.test.ts src/holdGesture.test.ts src/holdFill.test.ts >../units.log 2>&1 || { tail -20 ../units.log; exit 1; }
tail -6 ../units.log
REPORT=../baseline.json node node_modules/@playwright/test/cli.js test -c playwright.codex.config.ts --workers=3 --retries=0 e2e/telemetry-metrics.spec.ts e2e/hold-stall-mouse.spec.ts e2e/hold-stall.spec.ts >../baseline.log 2>&1 || { tail -18 ../baseline.log; exit 1; }
tail -5 ../baseline.log
```

### Zusatzprobe in e2e/rest-r643.spec.ts

```ts
import {test,expect} from "@playwright/test";
import {pageAtRest} from "./pageRest";
for(const mode of ["plain","middle","last","no-frames","not-calm","deadline","default-limit"]) {
  test("R643 "+mode,async({page,browserName})=>{
    test.skip(mode==="default-limit" && browserName!=="chromium");
    const options=mode==="deadline" ? {timeout:1100} : mode==="no-frames" ? {timeout:250}
      : mode==="not-calm" ? {timeout:1550} : {};
    await page.evaluate(mode=>{
      const w = window as any;
      const raf = window.requestAnimationFrame.bind(window);
      const obs = w.obs = {calls: [] as number[][], blocks: [] as number[][]};
      const ms = () => performance.now();
      let start=0, first=0, once=false;
      window.requestAnimationFrame=(f:FrameRequestCallback)=>{
        const initial = !start;
        if(initial) start=ms();
        if(mode==="no-frames")return 0;
        const queue=()=>{
          // Both callbacks receive the browser's own timestamp. Only the
          // earlier callback does extra work. The helper runs second.
          raf(t=>{
            if(!first)first=t;
            const delay=mode==="not-calm" && t-first>250 ? 185
              :mode==="middle" && t-first>=550&&!once ? 310
              :mode==="last" && t-first>=1000&&!once ? 310
              :mode==="deadline" && t-first>=1000&&!once ? 310
              :mode==="default-limit" && t-first>=1000&&!once ? 670 : 0;
            if(delay) {
              once=true;
              const at=ms();
              while(ms()-at < delay) {}
              obs.blocks.push([t-first,at-start,ms()-start]);
            }
          });
          return raf(t=>{obs.calls.push([t-first,ms()-start]);f(t);});
        };
        if(mode==="default-limit" && initial)return window.setTimeout(queue,18550);
        return queue();
      };
    },mode);
    let waited:number|null=null,fail:string|null=null;
    try { waited = await pageAtRest(page,options); }
    catch(err){fail=String(err).replace(/\x1b\[[0-9;]*m/g,"").split("\n")[0]??"";}
    const data=await page.evaluate(()=>(window as any).obs);
    console.log("RESULT",JSON.stringify({mode,browserName,waited,fail,options,...data}));
    if(["no-frames","not-calm","deadline","default-limit"].includes(mode)){
      expect(fail).toContain("the page at rest");
      if(mode==="not-calm")expect(fail).toContain('"gaps":[[');
    } else {
      expect(fail).toBeNull();
      if(["middle","last"].includes(mode)) {
        expect(data.blocks).toHaveLength(1);
        expect(waited!-data.blocks[0][2]).toBeGreaterThanOrEqual(975);
      }
    }
  });
}
```

### Lauf gegen den unveränderten Helfer

Der Aufruf endet mit fünf roten Gegenproben.

```sh
set -eu
REPORT=../probe.json node node_modules/@playwright/test/cli.js test -c playwright.codex.config.ts --workers=1 --retries=0 e2e/rest-r643.spec.ts >../probe.log 2>&1 || { grep -E '[✓✘]|failed|passed' ../probe.log | cut -c1-146; exit 1; }
```

### Kontrollfassung erzeugen

Das Skript legt drei neue Dateien in der Kopie an. In der Kopie von `start-cost` liegt die Wartezeit vor der ersten Messung. Der Vergleich erprobt die Einbindung, er liefert keine Laststatistik.

```python
from pathlib import Path
read=lambda filename:Path('e2e/'+filename+'.ts').read_text()
write=lambda filename,body:Path('e2e/'+filename+'.ts').write_text(body)
src=read('pageRest')
src=src[:src.index('    let last')] + '''    let last: number | undefined, lastNow = t0, calmSince = 0, calmObserved = t0;
    let frame = 0;
    const finish = (ok: boolean, now: number) => {
      clearTimeout(timer);
      cancelAnimationFrame(frame);
      done({ ok, waited: Math.round(now - t0), gaps });
    };
    const tick = (t: number) => {
      const now = performance.now();
      const gap = last === undefined ? 0 : Math.max(t - last, now - lastNow);
      if (last === undefined || gap > gapMs) {
        if (last !== undefined) gaps.push([Math.round(lastNow - t0), Math.round(gap)]);
        calmSince = t;
        calmObserved = now;
      }
      last = t;
      lastNow = now;
      if (now - t0 >= timeout) return finish(false, now);
      if (Math.min(t - calmSince, now - calmObserved) >= windowMs) return finish(true, now);
      frame = requestAnimationFrame(tick);
    };
    const timer = setTimeout(() => finish(false, performance.now()), timeout);
    frame = requestAnimationFrame(tick);
''' + src[src.index('  }), { windowMs'):]
write('pageRest-fixed',src)
write('control-r643.spec',read('rest-r643.spec').replace('./pageRest','./pageRest-fixed'))
write('start-r643.spec','import { pageAtRest } from "./pageRest-fixed";\n'+read('start-cost.spec').replace('  await arm(page);','  console.log("rest before idle", await pageAtRest(page));\n  await arm(page);',1))
```

### Vergleich und identische Gegenproben

```sh
set -eu
REPORT=../start.json node node_modules/@playwright/test/cli.js test -c playwright.codex.config.ts --project=e2e --workers=1 --retries=0 e2e/start-cost.spec.ts e2e/start-r643.spec.ts >../start.log 2>&1 || { head -30 ../start.log; exit 1; }
REPORT=../control.json node node_modules/@playwright/test/cli.js test -c playwright.codex.config.ts --workers=1 --retries=0 e2e/control-r643.spec.ts >../control.log 2>&1 || { grep -E 'failed|passed|[✓✘]' ../control.log | cut -c1-135; exit 1; }
```
