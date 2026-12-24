# R805 · Protokoll der Ausfallproben

[Architektururteil](architektur-20261224.codex.md) · 24. Dezember 2026 · `39b5dbf74cf914ea3687f2bdaa19120155bc9077`

Reine Entwicklungsproben mit temporären Kopien aus `git archive`.
Die Originaldateien des Kandidaten blieben unverändert. Keine Maschine, LAN-Sim oder
Verbindung zu einem HAL-Helfer. Der Web-Mock protokolliert **gesendete**
Aufträge. Das Fake-Gateway protokolliert **interne Zustände** und den
Aufruf des ersetzten HAL-Senders. Diese Versuche messen weder die Bewegung
noch die Verzögerung bis zum Antrieb. Die Zahlen sind Einzelbeobachtungen.

## Ergebnisse

| Probe | Eingriff und Kontrolle | Beobachtung |
| --- | --- | --- |
| P1 | Sichtbare Seite, ESTOP übernommen, ON mit Empfangsmarker, nur Bildcallbacks zurückgehalten | Nach 4.227 ms alle vier Marken von 3 auf 7, vier Heartbeats, kein Alarm. Banner E-STOP, Taste Reset. Escape sendet genau `estop`. Nach Freigabe verschwindet die Reset-Beschriftung. |
| P2 | Nach ON bleibt der WebSocket offen. Der Mock antwortet mit Pong, sendet keine weiteren Statusbilder | 5.411 ms, fünf Heartbeats. IDLE bleibt, Marke 3 → 8, Power bedienbar, kein Anzeigealarm. Die unveränderte Makroordnerwarnung ist davon unabhängig. |
| P3 | Nur den Hauptthread am Debugger angehalten | Im offenen Intervall von 4.109 ms empfing der Mock vier Heartbeats. Ein weiterer vor dem Intervall wurde abgezogen. |
| P4 | Bestätigter Jog X−, 42 neue X-Werte im Abstand von rund 100 ms, Bildcallbacks gesperrt | Feld X bleibt bei `1.000`, Marke Safety 1 → 6, kein Alarm. 53 Verlängerungen in 5.285 ms, größte innere Lücke 107 ms. Erst beim Loslassen `jog_lease_end`. Nach Freigabe X `-41.000`. |
| P5 | Wie P4 mit laufendem Bildtakt und absichtlichem Fehler beim Rendern von SetupStrip | Feld weg, Alarm sichtbar. 53 Verlängerungen in 5.276 ms, größte innere Lücke 108 ms. Acht Verlängerungen in den 820 ms **nach** festgestelltem Alarm. Ende beim Loslassen. |
| P6 | Wie P2 mit letztem Status ESTOP und erlaubtem Reset | Nach 5.208 ms mit fünf Heartbeats kein Alarm, Reset bedienbar. Escape ohne Befehl, Klick sendet `estop_reset`. Ein fremder Zustandswechsel war für diesen Test weder erforderlich noch simuliert. |
| P7 | Zwei freigegebene Testverbindungen verstummen. Eine bleibt sichtbar, eine meldet verborgen. Ein Zuschauer ohne Bedienfreigabe sendet weiter Lebenszeichen. | Nach 115 Publikationen war die sichtbare Verbindung entschärft. Bei 4,50 s Alter blieb die verborgene scharf, `ending=None`, `_writer_refusal=None`. Nach einem Lebenszeichen vor dem Sichtbarwerden blieb die Freigabe ohne erneutes Arm bestehen. |
| P8 | Dieselbe wieder sichtbare Verbindung verstummt. `_poll_and_serialize` wartet auf ein Ereignis. Zuschauer wie P7. | 0 neue Generationen. Bei 4,60 s Alter noch scharf, Link vorhanden, `_writer_refusal=None`, Herzschlag aktiv. 700 ms nach Freigabe 21 neue Generationen, Client entschärft. |
| P9 | `estop` auf dem regulären WS-Pfad. Die Fake-Methode `state(STATE_ESTOP)` wartet vor der Ausführung mit freiem GIL. | 861 ms im Aufruf, 25 Aufrufe des HAL-Senders mit `heartbeat`, kein `connected:false`, `_estop_hold=False`. Nach Freigabe erstes `connected:false` bei 862 ms. |
| P10 | CPython 3.13.5, ein 650-ms-Schlaf im Executor mit und ohne Freigabe des GIL | Maximale Abstände des 30-Hz-Timers in zwei Durchläufen mit CDLL 42,4 und 41,7 ms, mit PyDLL 680,2 und 652,7 ms. Modell ohne LinuxCNC. |

P7 und P8 fragen das Schreibrecht am Client ab. Sie schicken keinen geschützten
Maschinenbefehl. Dessen weitere fachliche Prüfungen bleiben wirksam.
P9 erzwingt einen wartenden Schreiber mit freiem GIL, während die echte
2.9-Bindung beim Warten auf das Echo den GIL halten kann. Damit lässt
sich die Abhängigkeit vor einer Auslagerung des Schreibers prüfen.

## Browseraufbau und Mitschnitte

Vorhandener Build des sauberen Worktrees, Chromium 148.0.7778.0, ein Worker,
Projektsperre, je Worker eigener Mock. Vite-Preview in der Kopie auf Port
4815, keine Wiederverwendung eines Servers. Pro Lauf die betreffende Spec
mit `--project=e2e --workers 1 --grep R805` ausgewählt, P6 separat mit
`--grep 'R805 stale reset'`. Der jeweilige Replay mit
`scripts/test_select/replay.py` über Ereignisse, HTTP und Frames war
unauffällig. Er prüft die Zuordnung des Verkehrs, keine Anzeigeeigenschaft.

| Fälle | Lauf | Replay-Frames |
| --- | --- | ---: |
| P1–P3 | `1504877-1798127867320` | 32 |
| P4–P5 | `1505905-1798128070295` | 136 |
| P6 | `1506746-1798128226488` | 12 |

Die folgenden Ausschnitte dokumentieren die Eingriffe. Die Messungen sind
Beobachtungsproben. Für dauerhafte Regressionstests müssen die **gewünschten**
Reaktionen als Assertions ergänzt werden.

<details>
<summary>P1–P3 und P6 in einer Kopie von lcnc-webui/e2e/display-live.viewer.spec.ts</summary>

```ts
test("R805 frames",async({page,context})=>{
  await open(page,context);
  const marks=()=>page.evaluate(()=>({t:Math.round(performance.now()),hidden:document.hidden,marks:Object.fromEntries(Array.from(document.querySelectorAll<HTMLElement>("[data-display-beat]"), x=>[x.dataset.displayPart,x.dataset.displayBeat])),alarm:!!document.getElementById("display-stopped"),banner:document.querySelector(".statusBanner")?.textContent?.trim().slice(0,90),key:document.querySelector('.strip [data-control="estop"]')?.getAttribute("aria-label")}));
  await expect(estopKey(page)).toHaveAccessibleName('Reset E-Stop');
  await ctl({op:'quiet',on:true}); await page.waitForTimeout(1500);
  await ctl({op:'clearRenewals'});await ctl({op:'clearCmds'});
  const before=await marks();
  const draw=await receivedNotShown(page,{armed:true,data:ON});
  await page.waitForTimeout(4200);
  const held=await marks(),beats=await ctl({op:'renewals'});
  await page.keyboard.press('Escape');
  await expect.poll(safetyCmds).toEqual(['estop']);
  await draw();await expect(estopKey(page)).not.toHaveAccessibleName('Reset E-Stop');
  console.log('R805',JSON.stringify({before,held,beats,after:await marks()}));
});
test("R805 quiet socket",async({page,context})=>{
  await open(page,context); await ctl({op:"quiet",on:true});
  await ctl({op:"status_delta",armed:true,data:ON});
  await expect(estopKey(page)).not.toHaveAccessibleName("Reset E-Stop");
  await page.waitForTimeout(1400);
  await ctl({op:'clearRenewals'});
  const state=()=>page.evaluate(()=>({t:Math.round(performance.now()),hidden:document.hidden,beat:document.querySelector<HTMLElement>('[data-display-part=safety]')?.dataset.displayBeat,alarm:!!document.getElementById("display-stopped"),banner:document.querySelector(".statusBanner")?.textContent?.trim().slice(0,90),alerts:Array.from(document.querySelectorAll('[role=alert]'),n=>n.textContent?.slice(0,80)),powerDisabled:document.querySelector('.strip [data-control="machineOn"]')?.matches(':disabled')}));
  const before=await state();
  await page.waitForTimeout(5400);
  console.log("R805", JSON.stringify({before,after:await state(),beats:await ctl({op:"renewals"})}));
});
test("R805 blocked main",async({page,context})=>{
  await open(page,context);
  await expect(estopKey(page)).toHaveAccessibleName("Reset E-Stop");
  await ctl({op:"clearRenewals"});
  const cdp=await context.newCDPSession(page); await cdp.send('Debugger.enable');
  const stopped=new Promise<void>(resolve=>cdp.once('Debugger.paused',()=>resolve()));
  const later=page.evaluate(()=>{debugger;return true});
  await stopped;
  const t0=(await ctl({op:'renewals'})).now;
  await page.waitForTimeout(4100);
  const beats=await ctl({op:'renewals'});
  console.log("R805",JSON.stringify({t0,beats}));
  await cdp.send('Debugger.resume');await later;await cdp.detach();
});
test("R805 stale reset",async({page,context})=>{
 await open(page,context);
 const key=estopKey(page); await expect(key).toHaveAccessibleName("Reset E-Stop"); await expect(key).toBeEnabled();
 await ctl({op:"quiet",on:true}); await page.waitForTimeout(450);
 await ctl({op:"clearRenewals"});await ctl({op:"clearCmds"});
 const t0=(await ctl({op:"renewals"})).now;
 await page.waitForTimeout(5200);
 const now=await ctl({op:"renewals"});
 console.log("R805",JSON.stringify({t0,now,caption:await key.getAttribute('aria-label'),enabled:await key.isEnabled(),alarm:await alarm(page).count()}));
 await page.keyboard.press("Escape");await page.waitForTimeout(240);
 console.log("R805 afterEscape",await safetyCmds());
 await key.click();await page.waitForTimeout(500);
 console.log("R805 afterClick",await safetyCmds());
});
```

</details>

<details>
<summary>P4 und P5 in einer Kopie von lcnc-webui/e2e/jog-lease.spec.ts</summary>

Dazu die unveränderte Funktion `breakPart` aus
`display-live.viewer.spec.ts:99–118` übernommen. `open` in der Jog-Spec
aktiviert absichtlich die benötigten Berechtigungen und stellt automatische
Statusmeldungen ab. Die X-Werte kommen über `status_delta`.
Die Zeitmessung findet am Mock statt.

```ts
for(const why of ["rAF","alert"]) test("R805 jog "+why,async({page})=>{
 await open(page);
 await ctl({op:'status_delta',armed:true,data:{work_pos:[1,0,0]}});
 const x=page.locator('input.setupInput').first();
 await expect.poll(async()=>Number(await x.inputValue())).toBe(1);
 await hold(page,"X-"); const id=(await startOf()).lease!;
 await expect.poll(async()=>(await timeline()).renewals.length).toBeGreaterThan(1);
 const old=await x.inputValue();
 if (why==="rAF") await page.evaluate(()=>{
   const next=requestAnimationFrame.bind(window),q:FrameRequestCallback[]=[];
   window.requestAnimationFrame=f=>-q.push(f);
   (window as any).draw805=()=>{window.requestAnimationFrame=next;for(const f of q)next(f)};
 });
 else expect(await breakPart(page,"SetupStrip","render")).toBe(true);
 const mark=()=>page.evaluate(()=>({s:document.querySelector<HTMLElement>('[data-display-part=safety]')?.dataset.displayBeat, alarm:!!document.querySelector("#display-stopped")}));
 const before=await mark();
 const t0=(await timeline()).now;
 for(let i=1;i<=42;i++){
   await ctl({op:'status_delta',armed:true,data:{work_pos:[1-i,0,0]}}); await page.waitForTimeout(100);
 }
 const held=await mark();
 const start=(await timeline()).now;
 await page.waitForTimeout(820);
 const log=await timeline(),times=log.renewals.filter(r=>r.ids.includes(id)&&r.t>t0).map(r=>r.t);
 console.log("R805",JSON.stringify({why,old,before,held,after:await mark(),x:await x.count()?await x.inputValue():null,sent:(await sent()).map(c=>c.cmd),total:times.length,last:times.filter(t=>t>start).length,ms:Math.round(log.now-t0),gap:Math.round(Math.max(...times.slice(1).map((t,i)=>t-times[i]))),age:Math.round(log.now-times.at(-1)!)}));
 await page.mouse.up();
 if(why==="rAF")await page.evaluate(()=>(window as any).draw805());
 await page.waitForTimeout(260);
 console.log("R805 release",why,(await sent()).map(c=>c.cmd),await x.count()?await x.inputValue():null);
});
```

</details>

## Gateway und Zeitmodell

FastAPI TestClient im Prozess mit `fake_linuxcnc` aus
`test_hb_budget.py`. Aus dem temporären Gateway-Verzeichnis, HOME in der
Kopie, eigener Python-Prozess je Versuch. Der Audit-Hook verweigert ausgehende
Socket-Verbindungen, die HAL-Sends sind ersetzt. Die Testklasse installiert
den Fake-Link und verwendet die echten drei Sekunden. Die sichtbare Kontrolle
und der ausgeblendete Fall laufen gleichzeitig. Keine echten Schaltvorgänge.

<details>
<summary>P7 und P8 mit dem TestClient</summary>

```python
import sys, time, socket, contextlib, json
def isolate(kind,args):
    if kind=='socket.connect':
        raise OSError('disabled in R805')
sys.addaudithook(isolate)
from test_hb_budget import TestTheLoopDisarmsThroughIt, TestClient, gateway as g
from gateway_util import HeartbeatLife
def wait(pred):
    end=time.monotonic()+5
    while not pred():
        if time.monotonic()>end: raise AssertionError(pred)
        time.sleep(0.02)
t=TestTheLoopDisarmsThroughIt()
t.setUp()
assert g.linuxcnc.__lcnc_fake__
g._hb_life=HeartbeatLife(3)
g._hal_send=lambda msg: True
g._hal_bridge._watchdog_path = g._hal_bridge._reader_path = '/tmp/r805.nonexistent'
try:
 with TestClient(g.app) as client, contextlib.ExitStack() as stack:
    def connect(name):
        old=set(g._clients)
        ws=stack.enter_context(client.websocket_connect('/ws'))
        ws.send_json({'cmd':'hello','session':name,'resume_armed':False})
        ws.send_json({'cmd':'heartbeat'})
        wait(lambda:len(set(g._clients)-old)==1)
        return ws,g._clients[next(iter(set(g._clients)-old))]
    view,b=connect("viewer")
    vis,c=connect("visible")
    hid,a=connect("hidden")
    for ws,x in [(vis,c),(hid,a)]:
        ws.send_json({'cmd':'arm','armed':True})
        wait(lambda:x.armed)
    hid.send_json({'cmd':'tab_visibility','hidden':True,'epoch':1})
    wait(lambda:a.hidden)
    wait(lambda:g._published is not None)
    g0=g._published.gen
    for i in range(8):
        view.send_json({'cmd':'heartbeat'})
        time.sleep(0.5)
    print('R805',dict(generations=g._published.gen-g0,visibleArmed=c.armed,hiddenArmed=a.armed,hiddenAge=round(time.monotonic()-a.last_hb_mono,2),hiddenEnded=a.ending,writerRefusal=g._writer_refusal(a.conn_key),heartbeat=g._hb_life.beating,viewerArmed=b.armed))
    hid.send_json({'cmd':'heartbeat'})
    wait(lambda:time.monotonic()-a.last_hb_mono<0.5)
    hid.send_json({'cmd':'tab_visibility','hidden':False,'epoch':2})
    wait(lambda:not a.hidden)
    time.sleep(0.55)
    print('R805',dict(backArmed=a.armed,hidden=a.hidden,writerRefusal=g._writer_refusal(a.conn_key)))
    import threading
    hold=threading.Event()
    stuck=threading.Event()
    poll=g._poll_and_serialize
    def delay(*args,**kw):
        stuck.set()
        hold.wait(6)
        return poll(*args,**kw)
    g._poll_and_serialize=delay
    try:
        wait(stuck.is_set)
        g1=g._published.gen
        for i in range(8):
            view.send_json({'cmd':'heartbeat'})
            time.sleep(0.5)
        print("R805",dict(heldPoll=True,generations=g._published.gen-g1,visibleArmed=a.armed,age=round(time.monotonic()-a.last_hb_mono,2),writerRefusal=g._writer_refusal(a.conn_key),link=g.current_link() is not None,heartbeat=g._hb_life.beating))
    finally:
        g._poll_and_serialize=poll
        hold.set()
    time.sleep(.7)
    print("R805",dict(afterPoll=a.armed,generations=g._published.gen-g1))
finally:
 t.doCleanups()
```

</details>

<details>
<summary>P9 mit dem TestClient</summary>

```python
import sys, time, socket, contextlib, json
def isolate(kind,args):
    if kind=='socket.connect':
        raise OSError('disabled in R805')
sys.addaudithook(isolate)
from test_hb_budget import TestTheLoopDisarmsThroughIt, TestClient, gateway as g
from gateway_util import HeartbeatLife
def wait(pred):
    end=time.monotonic()+5
    while not pred():
        if time.monotonic()>end: raise AssertionError(pred)
        time.sleep(0.02)
t=TestTheLoopDisarmsThroughIt()
t.setUp()
assert g.linuxcnc.__lcnc_fake__
g._hb_life=HeartbeatLife(3)
g._hal_send=lambda msg: True
g._hal_bridge._watchdog_path = g._hal_bridge._reader_path = '/tmp/r805.nonexistent'
try:
 with TestClient(g.app) as client, contextlib.ExitStack() as stack:
    def connect(name):
        old=set(g._clients)
        ws=stack.enter_context(client.websocket_connect('/ws'))
        ws.send_json({'cmd':'hello','session':name,'resume_armed':False})
        ws.send_json({'cmd':'heartbeat'})
        wait(lambda:len(set(g._clients)-old)==1)
        return ws,g._clients[next(iter(set(g._clients)-old))]
    view,b=connect("viewer")
    import threading
    wait(lambda:g._published is not None and g._hb_life.beating)
    g._estop_hold=False
    hal=[]
    g._hal_send=lambda msg: hal.append((time.monotonic(),msg)) or True
    typ=type(g.current_link().cmd)
    orig=typ.state
    release,inside=threading.Event(),threading.Event()
    def state(self,value):
        if value==g.linuxcnc.STATE_ESTOP:
            inside.set()
            release.wait(3)
        return orig(self,value)
    typ.state=state
    try:
        view.send_json({'cmd':'estop'})
        wait(inside.is_set)
        t0=time.monotonic()
        time.sleep(.86)
        rows=[(at,m) for at,m in hal if at>=t0]
        print("R805",dict(ms=round((time.monotonic()-t0)*1000),heartbeats=sum('heartbeat' in m for at,m in rows),drop=sum(m.get('connected') is False for at,m in rows),hold=g._estop_hold))
        release.set()
        wait(lambda:g._estop_hold)
        print("R805",dict(hold=g._estop_hold,dropMs=round(1000*(next(at for at,m in hal if m.get('connected') is False)-t0))))
    finally:
        release.set()
        typ.state=orig
finally:
 t.doCleanups()
```

</details>

<details>
<summary>P10 mit dem 30-Hz-Timer</summary>

```python
import asyncio,ctypes,time,sys
async def run(lib):
    us=lib(None).usleep
    gaps=[];stop=False
    async def beat():
        t=time.monotonic()
        while not stop:
            await asyncio.sleep(1/30)
            now=time.monotonic()
            gaps.append(now-t)
            t=now
    task=asyncio.create_task(beat())
    await asyncio.sleep(.07)
    await asyncio.to_thread(us,650000)
    await asyncio.sleep(.06)
    stop=True
    await task
    print(lib.__name__,len(gaps),round(max(gaps)*1000,1))
async def main():
    print(sys.version)
    for lib in [ctypes.CDLL,ctypes.PyDLL]*2:await run(lib)
asyncio.run(main())
```

</details>
