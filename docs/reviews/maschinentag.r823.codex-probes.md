# R823 · Einzelprüfungen und Gegenproben · 26. Dezember 2026

Ich habe Git-Archive der vier Stände in temporären Verzeichnissen verwendet.
Die Kontrolländerungen betreffen nur diese Kopien. Kein Zugriff auf die Maschine,
kein eigener Browser-, VM-, CI- oder Gate-Lauf. `git diff --check 135b0508 6e991115`
war sauber.

## A und B

- `d5c6febd` unter `lcnc-gateway` mit der [unveränderten R822-Probe](maschinentag.r822.codex-probes.md)
  als `test_r822.py`. Mit `python3 -m pytest -q -o addopts= test_r822.py test_ws_command_worker.py::TestCmdBlockingSlicedWait test_jog_lease.py::TestTheSentStatuses`
  bestanden 10 Tests und 12 Unterfälle. Beide Abbruchwege blieben bei einem
  Warteaufruf, die ausgeschöpfte Frist ohne zusätzliche Pause und der Befehl
  jeweils bei einer Schreibbestätigung.
- `8d85819c` unter `lcnc-webui` mit `node_modules/.bin/vitest run src/useGamepad.test.ts src/actionAdmission.test.ts src/jogLease.test.ts src/ws/statusStore.test.ts --maxWorkers=1`
  bestanden 167 Tests. Gegen `55efa058` habe ich auch die Änderungen an den
  Aufrufstellen für Pad und Tastatur verglichen.
- Am Gesamtstand `6e991115` dieselben vier Frontend-Dateien plus
  `src/displayPart.test.ts` und `src/surfaceMap.test.ts` mit 186 bestandenen Tests.
  Die A-Auswahl plus `test_surface_map.py test_surface_gateway.py test_compensation_component.py test_compensation.py`
  ergab 73 bestandene Tests und 22 Unterfälle. Zwei NumPy-Warnungen kamen von
  absichtlich leeren Eingaben. Die Zahlen verschiedener Stände überlappen.

## C · MT-I308 und MT-I309 · Zwei getrennte Läufe an e20d74da

Der Test nutzt das kompilierte `DisplayPart.vue`, Vue, den echten Fehlerhandler
und die Uhr des Guards mit simulierten Sekunden. Ein minimaler Vue-Renderer
liefert die Marken anstelle eines Browsers. Die drei dauerhaften äußeren
Marken sind vorgegeben. Der Reiterrahmen und der dynamische Import sind
gezielt fehlerhafte Stellvertreter. Der Test misst die Entscheidung, den
Alarm anzuhängen, keine Pixel und keine Tastendrücke.

| Fall | Nach drei Takten | Nach sechs Takten |
| --- | --- | --- |
| Renderfehler im Rahmen ab Takt 3 | Program, Side panel und Jog vorhanden | Program fehlt, Side panel und Jog bei 6, nur `stoppedParts=["Side panel"]`, kein Alarm |
| Abgewiesener erster Viewer-Import | Vue meldet `async component loader`, äußere Marke 3D view bei 3 | 3D view bei 6, keine innere viewer-Marke, keine Meldung im Banner, kein Alarm |

In der getrennten Kontrolle habe ich in `displayGuard.ts` nur `"Side panel"`
zu `ALARM_PARTS` sowie `async component loader` und die Produktionsnummer 13
zu `ENDS_UPDATE` ergänzt. Beide Varianten bestanden dann einzeln mit
`src/displayPart.test.ts` jeweils 12/12. Die Produktionsnummer steht auch in
`@vue/runtime-core/dist/runtime-core.cjs.prod.js` unter `ASYNC_COMPONENT_LOADER`.
Eine noch ausstehende Auflösung ist kein Fehler.

In der Kopie von `lcnc-webui` als `c-probe.cjs` ablegen und mit
`node c-probe.cjs` die Komponente für den Test kompilieren.

```js
const {parse,compileScript} = require('vue/compiler-sfc');
const fs = require('fs');
const filename = 'src/DisplayPart.vue';
const {descriptor} = parse(fs.readFileSync(filename,'utf8'),{filename});
fs.writeFileSync('src/display-probe.ts', compileScript(descriptor,{id:'r823',inlineTemplate:true}).content);
```

Die Datei `src/r823.test.ts` getrennt mit
`FAIL_IMPORT=0 node_modules/.bin/vitest run src/r823.test.ts` und
`FAIL_IMPORT=1 node_modules/.bin/vitest run src/r823.test.ts` aufrufen.

```ts
import {it, vi, expect} from "vitest";
import {displayBeat, reportVueErrors, stoppedParts, startDisplayGuard, stopDisplayGuard} from "./displayGuard";
import {createRenderer,defineAsyncComponent,h,ref} from "vue";
import Part from "./display-probe";
vi.mock("./ws/telemetry",()=>({emitTelemetry:vi.fn()}));
it("a failed first load and a broken tab frame",async()=>{
  vi.useFakeTimers();
  const box=()=>({children:[] as any[],dataset:{} as any,parent:null as any});
  const root=box();
  function all(node:any):any[]{return [node,...node.children.flatMap(all)]}
  const marks=()=>[...["app","safety","setup"].map(displayPart=>({dataset:{displayPart,displayBeat:String(displayBeat.value)}})), ...all(root).filter(n=>n.dataset.displayPart)];
  let alarm=false;
  vi.stubGlobal("document",{
    hidden:false,querySelectorAll:marks,getElementById:()=>null,
    createElement:()=>({setAttribute(){},addEventListener(){},append(){}}),
    querySelector:()=>({append(){alarm=true}})
  });
  function remove(n:any){if(n.parent){const a=n.parent.children;a.splice(a.indexOf(n),1);n.parent=null}}
  const renderer=createRenderer<any,any>({
    insert(n,p,a){remove(n);n.parent=p;p.children.splice(a?p.children.indexOf(a):p.children.length,0,n)},
    remove,patchProp(n,k,_,v){if(k.startsWith("data-display-"))n.dataset[k.endsWith("beat")?"displayBeat":"displayPart"]=String(v)},
    createElement:box,createText:box,createComment:box,setText(){},setElementText(){},
    parentNode:n=>n.parent,nextSibling:n=>n.parent?.children[n.parent.children.indexOf(n)+1]??null
  });
  const down=ref(false);
  const panel={name:"TabPanel",render(){if(down.value)throw Error("tab render failed");return h(Part,{name:"Program"},()=>h("div"))}};
  const failImport=process.env.FAIL_IMPORT==="1";
  const viewer=failImport ? defineAsyncComponent(()=>Promise.reject(Error("chunk failed"))):{render:()=>h("div")};
  const app=renderer.createApp({render:()=>[
    h(Part,{name:"3D view"},()=>h(viewer)),h(Part,{name:"Side panel"},()=>h(panel)),
    h(Part,{name:"Jog"},()=>h("div"))
  ]});
  reportVueErrors(app);
  const original=app.config.errorHandler!;
  app.config.errorHandler=(e,i,info)=>{console.log("vue",info);original(e,i,info)};
  app.mount(root);
  startDisplayGuard();
  const show=(what:string)=>console.log(what,alarm,JSON.stringify(stoppedParts.value),marks().map(n=>n.dataset.displayPart+"="+n.dataset.displayBeat).join(" "));
  await vi.advanceTimersByTimeAsync(3000);
  show("loader");
  const first=alarm;alarm=false;
  down.value=!failImport;
  await vi.advanceTimersByTimeAsync(3000);
  show("tabs");
  stopDisplayGuard();vi.useRealTimers();vi.unstubAllGlobals();
  expect.soft(first,"after first three beats").toBe(failImport);
  expect.soft(alarm,"after six beats").toBe(true);
})
```

## D · MT-I310 bis MT-I313 · 6e991115

Alle neun gezielten Erwartungen schlugen am Kandidaten fehl. Die Proben nutzen
temporäre Dateien, die Gateway-Fixture und die Komponentenschleife mit Fake-HAL.
Die Fälle simulieren gezielt die zeitliche Reihenfolge. Sie liefern keine
Häufigkeiten und keine Messwerte von einer realen Maschine.

| Fall | Beobachtung |
| --- | --- |
| delayed | Während der laufenden Prüfung war bei einem Scan EIN gesehen worden. Nach einem weiteren Lauf ohne neue Datei kam trotzdem `Surface scan complete — 6 points`. |
| refusal_failed | Bei erzwungenem Fehler des Umbenennens zuerst `Surface scan not read — map unchanged`, beim nächsten Lauf dieselbe Datei als vollständige Karte übernommen. |
| gap | `None, None, False` im Lauf ergibt an der Aufrufstelle drei falsche Wahrheitswerte und die Freigabe von sechs Punkten. Damit ist eine Lücke im Nachweis gezeigt. Der tatsächliche Pinzustand während der Lücke ist unbekannt. |
| overlap | Zwei Übernahmen. Die zweite erfolgt zwischen bestandener EIN-Prüfung und Buchung der Zustellung. Die Zulassung des Links und das Schreibrecht sind in der Probe positiv vorgegeben. Die Dateigrößen unterscheiden sich absichtlich. |
| late_on | Simuliert mehr als 3 s ohne Verarbeitung des EIN. Neue Karte mit sechs Punkten trotz ausstehendem EIN. Die Komponente liefert dann `enable-out=1` und 2000 Counts aus der neuen Karte statt 1000 aus der alten. |
| tail | Letztes Z-Wort von `1.987654` auf `1.` gekürzt. Alle sechs Punkte übernommen, einer mit Z=1,000000. |
| truncated | Nach der Lektüre der vollständigen Karte eine von sechs Zeilen entfernt. Frische Prüfung mit `facts_in` verwirft sie. Mit den bereits veröffentlichten Fakten lässt das Gateway EIN zu, die Komponente liefert `enable-out=1` und 1050 Counts. |
| found_after_busy | Alte Datei beim Start, zunächst ein anderer Lauf aktiv. Am ersten Leerlauf ist `earlier=False`. |
| reconnect | Gleicher Gateway-Prozess, neue Linknummer, homed jeweils wahr. Trotz Beobachtungslücke bleibt `earlier=False`. Ein tatsächliches Homing während der Lücke ist damit weder bewiesen noch ausgeschlossen. |

Als `lcnc-gateway/test_r823.py` in der Kopie ablegen und dort mit
`python3 -m pytest -q -s -o addopts= test_r823.py -k 'test_r823_'` aufrufen.
Die zehn geerbten Standardfälle sind dabei abgewählt.

```python
import asyncio
from pathlib import Path
import types
from unittest.mock import patch
import gateway as g
import surface_map as sm
import test_surface_gateway as sg
from test_surface_map import scan
from test_compensation_component import Component, on

class TestScan(sg.TestTheScanIsLookedAt):
    async def test_r823_delayed(self):
        await self.cycle(True)
        g._scan_looks = True  # previous look still in progress
        await self.cycle(False, comp_on=True)
        self.write(scan())
        await self.cycle(True, comp_on=False)
        assert g._scan_owed and g._scan_under_comp
        g._scan_looks = False
        await self.cycle(False)  # another MDI, no new file
        await self.cycle(True)
        print("delayed", self.reloads, self.said())
        assert not self.reloads

    async def test_r823_gap(self):
        await self.cycle(True)
        for reading in (None, None, False):
            await self.cycle(False, comp_on=reading is True) # gateway.py:3467
        self.write(scan())
        await self.cycle(True)
        print("missing", self.reloads, self.said())
        assert not self.reloads

    async def test_r823_reconnect(self):
        await self.cycle(True)
        await self.cycle(False)
        self.write(scan())
        await self.cycle(True)
        assert g._surface_map_status()["earlier"] is False
        self.link = types.SimpleNamespace(seq=2)
        await self.cycle(True, homed=True)
        print("new link", g._surface_map_status())
        assert g._surface_map_status()["earlier"]

    async def test_r823_found_after_busy(self):
        self.write(scan())  # old file already there when gateway starts
        await self.cycle(False)  # e.g. a different MDI is running
        await self.cycle(True)
        print("first busy", g._surface_map_status())
        assert g._surface_map_status()["earlier"]

    async def test_r823_overlap(self):
        await self.cycle(True)
        await self.cycle(False)
        self.write(scan())
        await self.cycle(True)
        with patch.dict(g._surface_map_now, v=g._surface_map_status()):
            await self.cycle(False)
            self.write(scan(z=lambda x,y: -2))
            started, finish = asyncio.Event(), asyncio.Event()
            loop = asyncio.get_running_loop()
            def hal_write(payload):
                loop.call_soon_threadsafe(started.set)
                asyncio.run_coroutine_threadsafe(finish.wait(), loop).result(3)
                return True
            with patch.object(g, "_link_is_current", return_value=True), \
                 patch.object(g, "_write_refusal", return_value=None), \
                 patch.object(g, "_hal_write", hal_write):
                # STAT already idle, no idle poll yet. A write has passed admission.
                pending = asyncio.create_task(asyncio.to_thread(
                    g._admitted_hal_call, self.link, {"compensation_enable": True},
                    g._surface_map_refusal, None))
                await asyncio.wait_for(started.wait(), 2)
                try:
                    await self.cycle(True)
                finally:
                    finish.set()
                g._book_comp_on(await pending)
            print("overlap", self.reloads, self.said())
            assert self.reloads == [1]

    async def test_r823_refusal_failed(self):
        await self.cycle(True)
        await self.cycle(False, comp_on=True)
        self.write(scan())
        with patch.object(sm.os, 'replace', side_effect=OSError("refusal rename failed")):
            await self.cycle(True)
        await self.cycle(False)
        await self.cycle(True)
        print("rename", self.reloads, self.said())
        assert not self.reloads

def test_r823_tail(tmp_path):
    text = scan(z=lambda x,y: 1.987654)
    (tmp_path / sm.SCAN_FILE).write_text(text[:-7])  # last Z ends in '1.'
    got = sm.take_scan(str(tmp_path), 1, "s", None, 100)
    print("cut", got, (tmp_path/sm.MAP_FILE).read_text().splitlines()[-3:])
    assert not got.made

def test_r823_truncated(tmp_path, monkeypatch):
    c = Component(tmp_path, monkeypatch)
    data = sm.map_text(sm.read_scan(scan(), 1), at=999, session="s", scan_id="x")
    c.write(data)
    with patch.dict(g._surface_map_now, v=sm.facts_in(str(tmp_path))):
        c.write("".join(data.splitlines(True)[:-1]))
        assert sm.facts_in(str(tmp_path)) is None
        assert g._surface_map_refusal() is None # previously read facts
        c.stat.actual_position = (110.,205.)+(0.,)*7
        applied = []
        c.run(on(c),lambda:None,lambda:applied.append((c.hal["enable-out"],c.hal["counts"])))
        print("truncated",applied)
        assert applied[0][0] == 0

def test_r823_late_on(tmp_path, monkeypatch):
    c = Component(tmp_path, monkeypatch)
    old = sm.map_text(sm.read_scan(scan(z=lambda x,y: 1), 1), at=999, session="s", scan_id="x")
    c.write(old)
    got = []
    def late():
        # no turn of the component between receipt of ON and this check
        assert c.hal['enable-in'] and not c.hal['enable-out']
        monkeypatch.setattr(g, "_comp_on_sent", g.time.monotonic()-3.1)
        (tmp_path/sm.SCAN_FILE).write_text(scan(z=lambda x,y: 2))
        ok = sm.take_scan(str(tmp_path),1,"s",None,1001,
            comp_on=bool(c.hal["enable-out"]) or g._comp_on_age() < g._COMP_LOADS_S)
        got.append(ok.made)
    def enable():
        on(c)()
        late()
    c.run(lambda:None,enable,lambda:got.append((c.hal['enable-out'],c.hal['counts'])))
    print("late",got)
    assert got[0] == 0
```
