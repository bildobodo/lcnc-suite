# R637 · Haltebalken bei zwei schnellen Kontakten

[Messwerte](maschinentag.r637.codex-evidence.json). Isolierter Export von c5404ddd, lcnc-webui, npm run build. Alle Browserläufe mit einem Worker, ohne Retries, unter der gemeinsamen Testsperre am Mock der Suite. Die unveränderten Proben aus [R636](maschinentag.r636.codex-probes.md) liefern die Konfiguration (hier Berichtsname r637-browser.json), probe-r636-common.ts, second-r636b.spec.ts, other-r636.spec.ts und codex-r636.test.ts. Die Basismessung umfasst die vorhandenen F13-Tests in den dafür vorgesehenen Browsern und die vier Vergleichsfälle aus R636.

## Früher zweiter Kontakt in Chromium

Die erste Datei mit --project e2e --grep "quick delayed" --repeat-each 3 verwenden. Der zweite CDP-Aufruf folgt direkt auf den ersten. Das Setzen der ersten Animation ist noch ausstehend, wenn obs.pre.pending gleich true ist. Die Zeile der alten Geste hat dann fit gleich none. Zwei weitere Läufe der Variante ohne Vorablesung prüfen denselben Ablauf. Eine zusätzliche Kontrolle wartete vor dem zweiten CDP-Aufruf auf den ersten rAF. Diese Kontrolle erreichte in sechs Fällen bereits die laufende Animation.

### e2e/early-r637.spec.ts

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
   window.addEventListener('pointerdown',()=>{
     const a=document.querySelector('button.holding')?.getAnimations({subtree:true}).find(a=>(a as CSSAnimation).animationName?.startsWith('hold-fill'));
     if(a){w.oldAnim=a;w.pre={pending:a.pending, current:a.currentTime, start:a.startTime, at:performance.now()};}
   },true);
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
 if(cdp)await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:pts});
 else await btn.evaluate(b=>{const rect=b.getBoundingClientRect();b.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,button:0,pointerId:42,pointerType:'touch',clientX:rect.x+rect.width/2,clientY:rect.y+rect.height/2}));});
 await page.waitForFunction(()=> (window as any).reads.some((r:any)=>r.i===1 && r.raf===3));
 if(cdp) await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
 else await page.mouse.up();
 await expect.poll(async()=>(await events()).filter((e:any)=>e.kind==='hold.fill').length).toBe(2);
 const obs=await page.evaluate(()=>({pre:(window as any).pre,reads:(window as any).reads,downs:(window as any).downs}));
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
 test('R637 quick delayed',async({page})=>scenario(page,true,100));
});
```

### Variante ohne Vorablesung aus der ersten Datei erzeugen

```python
from pathlib import Path
s=Path('e2e/early-r637.spec.ts').read_text()
s=s[:s.index("   window.addEventListener('pointerdown',()=>{")]+s[s.index("   window.addEventListener('pointerdown',e=>"):]
s=s.replace("if(count<3)requestAnimationFrame(sample);","if(count<3)requestAnimationFrame(sample);").replace("     requestAnimationFrame(sample);","     if(i===1)requestAnimationFrame(sample);")
Path('e2e/withoutpeek-r637.spec.ts').write_text(s)
```

### Zusätzlicher Wartepunkt in quick-r637.spec.ts unmittelbar vor dem zweiten Kontakt

```ts
 await page.waitForFunction(()=> (window as any).reads.some((r:any)=>r.i===0&&r.raf===1));
```


## Versuche im temporären JavaScript-Bundle

In beiden Varianten erkennt ein WeakSet eine schon zuvor an eine Geste gebundene Animation. Für den Versuch am selben Objekt die bestehende cancel/play-Folge auch dann ausführen, wenn die alte Animation noch auf den Browserstart wartet. Für die zweite Variante wird der Stil zwischen Entfernen und Wiederanbringen von holding am selben Knopf neu ausgewertet. Beide Versuche verwenden die Original-CSS. Die Folge der Änderungen zeigt die technische Gegenprobe, die Wahl der Produktlösung bleibt offen.

### Neustart desselben Objekts

```python
from pathlib import Path
from hashlib import sha256
js=Path("dist/static/index-BWNaeL8j.js")
s=js.read_bytes()
assert sha256(s).hexdigest()=='76c2bac920e1743172e623a4401c04d5dd33d31d427144bb17a09b59076d15e9'
Path("../original.js").write_bytes(s)
a=b"class KO{pressAt;"
b=b"n&&(!n.pending&&Number(n.currentTime??0)>0&&(n.cancel(),n.playbackRate=1,n.play()),this.anim=n,"
assert s.count(a)==s.count(b)==1
js.write_bytes(s.replace(a,b"const codexFills=new WeakSet();"+a).replace(b,b"n&&(codexFills.has(n)&&(n.cancel(),n.playbackRate=1,n.play()),codexFills.add(n),this.anim=n,"))
print(sha256(js.read_bytes()).hexdigest())
```

### Neues Animationsobjekt

```python
from pathlib import Path
from hashlib import sha256
js=Path("dist/static/index-BWNaeL8j.js")
s=Path("../original.js").read_bytes()
a=b"class KO{pressAt;"
b=b'const n=t.getAnimations?.({subtree:!0}).find(o=>o.animationName?.startsWith("hold-fill"));n&&(!n.pending&&Number(n.currentTime??0)>0&&(n.cancel(),n.playbackRate=1,n.play()),this.anim=n,'
repl=b'const getFill=()=>t.getAnimations?.({subtree:!0}).find(o=>o.animationName?.startsWith("hold-fill"));let n=getFill();if(n&&codexFills.has(n)){t.classList.remove("holding");getFill();t.classList.add("holding");n=getFill()}n&&(codexFills.add(n),this.anim=n,'
assert s.count(a)==s.count(b)==1
js.write_bytes(s.replace(a,b"const codexFills=new WeakSet();"+a).replace(b,repl))
print(sha256(js.read_bytes()).hexdigest())
```


## Gegenproben zur Breite

Mit Original-JavaScript jeweils ein CSS-Mutant im temporären Export. Im ersten Versuch setzt die Regel den Transform außer Kraft. Im zweiten startet die Animation bei 50 % und der berechnete Transform ist eine 3D-Matrix. Beide unveränderten Touch-Fälle in telemetry-metrics.spec.ts und die unabhängige Breitenmessung in measure-r637.spec.ts vergleichen. Die Variante witness-r637.spec.ts fordert beim vorhandenen Messverfahren in jedem Bild einen gelesenen Wert. Die unabhängige Probe verwendet für die Skala den Matrixeintrag a und wertet none als unskaliert. Mit unverändertem Bundle und Original-CSS sind alle vier Zusatzprüfungen grün.

### Transform außer Kraft setzen

```python
from pathlib import Path
from hashlib import sha256
css=Path("dist/static/index-LXCPxJik.css")
data=css.read_bytes()
assert data.count(b'transform:scaleX(0);animation:hold-fill-')==1
Path('../base.css').write_bytes(data)
css.write_bytes(data.replace(b'transform:scaleX(0);animation:hold-fill-',b'transform:none!important;animation:hold-fill-'))
print(sha256(data).hexdigest(),sha256(css.read_bytes()).hexdigest())
```

### Halbe Füllung mit matrix3d

```python
from pathlib import Path
import hashlib
p=Path('dist/static/index-LXCPxJik.css')
s=Path('../base.css').read_bytes()
a=b'transform:scaleX(0);animation:hold-fill-'
b=b'@keyframes hold-fill-660a323e{to{transform:scaleX(1)}}'
assert s.count(a)==s.count(b)==1
p.write_bytes(s.replace(a,b'transform:translateZ(1px) scaleX(.5);animation:hold-fill-').replace(b,b'@keyframes hold-fill-660a323e{to{transform:translateZ(1px) scaleX(1)}}'))
print(hashlib.sha256(p.read_bytes()).hexdigest())
```

### Unabhängige Messung aus R636 ableiten

```python
from pathlib import Path
s=Path('e2e/second-r636b.spec.ts').read_text()
s=s.replace("scaleX:new DOMMatrix(css).a","css,scaleX:css==='none'?1:new DOMMatrix(css).a,box:[getComputedStyle(button,'::after').width,getComputedStyle(button,'::after').height],background:getComputedStyle(button,'::after').backgroundColor")
s=s.replace("expect(fills[1].first_ms)", """const r=obs.reads.find((r:any)=>r.i===1 && r.raf===1);
 expect(r.active).toBe(true);
 expect(r.scaleX*500).toBeLessThanOrEqual(Math.max(0,r.stampFromDown-(obs.downs[1].blockEnd-20))*fills[1].rate+2);
 expect(fills[1].first_ms)""")
Path("e2e/measure-r637.spec.ts").write_text(s)
```

### Zusätzliche Leseprüfung in einer Kopie der vorhandenen Spec

```python
from pathlib import Path
s=Path("e2e/telemetry-metrics.spec.ts").read_text()
old='const shown = (x.scale ?? 0) * HOLD_FIRE_MS;'
assert s.count(old)==1
Path("e2e/witness-r637.spec.ts").write_text(s.replace(old,'''expect(x.scale, `a readable scale in every sample: ${ctx}`).not.toBeNull();
        const shown = x.scale! * HOLD_FIRE_MS;'''))
```
