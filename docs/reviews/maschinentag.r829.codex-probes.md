# R829 · Gegenproben zur Surface Map · 26. Dezember 2026

Die Prüfungen liefen in zwei getrennten Archiven der angegebenen Commits mit den lokalen Python- und Node-Abhängigkeiten. Alle Befehlsziele sind Testdoubles. Keine Maschinenverbindung, kein Browser- oder VM-Lauf. Die Reihenfolgen sind erzwungen. Daraus folgt keine Aussage über ihre Häufigkeit.

## Teil 1 · `dc249399`

Aus `lcnc-gateway/` mit der Projektumgebung ausgeführt.

```sh
python3 -m pytest -q -o addopts= test_surface_map.py test_surface_gateway.py test_compensation.py test_compensation_component.py test_comp_ask.py test_watchdog_compensation.py test_tool_touch_off_paths.py test_command_policy.py test_admission_fields.py
```

519 Tests und 83 Untertests bestanden. Eine Warnung von `loadtxt` im Leerdatenfall. Für die Wiederholung den vollständigen Testblock aus [R828](maschinentag.r828.codex-probes.md) als `test_previous.py` und den folgenden Block als `test_r829a.py` daneben ablegen.

```sh
python3 -m pytest -q -s -o addopts= test_previous.py test_r829a.py -k 'test_r828 or test_829'
```

| Fall | Beobachtung |
| --- | --- |
| BURST | Z −0,45 oder unbekannt vor −0,40 verhindert Resume. Zweimal −0,40 erlaubt es. Nach dem letzten Doppelbild sendet diese Probe keine weiteren Bilder, daher bleibt bei der Verweigerung auch die Rücknahme unbestätigt. |
| MIXED | Ein Zugriff des Schreibthreads, Z −0,40 mit Wort, Resume. |
| WORD | Bei geänderter Höhe verweigert, Wort 0, Routinenmodell `halt, halt, abort`. |
| RETURN lesbar | Rücknahmemeldung vollständig in den Socket geschrieben, Wort bleibt am Pin. Nach 1,031 s „Answer not taken back — abort the program“. |
| RETURN ungelesen | Gleicher Zustand. Nur das Feld fehlt ab der Rücknahme. Nach 0,125 s „Compensation not steady just now — try again“. Rot. |

Die Unterscheidung zwischen vollständigem Schreiben und der Änderung am Pin steht in `hal_bridge.py:_watchdog_send_locked`. `hal_reader.py:246–265` lässt bei einem Lesefehler genau das einzelne Feld weg. Im Test bleibt die Nummer ungerade und es gibt kein AUTO_RESUME.

```python
import time
from unittest.mock import patch
import test_comp_ask as a
import gateway as g

CONTROLLER_RESTS = True

class TestReturn(a.TestTheAnswer):
    def check_back(self, unread):
        self.halt(a.HALT2)
        send, resume = g._hal_send, g._cmd_blocking
        back = []
        def hal(m):
            if m.get("compensation_go") == 0:
                back.append(time.monotonic())
                return True  # full socket write, pin unchanged
            return send(m)
        def now():
            snap = dict(self.hal)
            if back and unread:
                snap.pop("comp_go")
            return snap, time.monotonic()
        async def changed(*args, **kw):
            self.hal["z_eoffset"] = -.45
            return await resume(*args, **kw)
        with patch.object(g, "_hal_send", hal), patch.object(g, "_reader_current_now", now), \
             patch.object(g, "_cmd_blocking", changed), patch.object(g, "_COMP_PINS_S", .1), \
             patch.object(g, "_COMP_WORD_BACK_S", 1.):
            result = self.say("on")
        assert back and self.hal["comp_go"] % 2 == 1 and self.RESUME not in self.out
        print("RETURN", unread, round(time.monotonic()-back[0], 3), result)
        assert result.get("error") == g._COMP_WORD_LEFT

    def test_829_read(self):
        self.check_back(False)

    def test_829_unread(self):
        self.check_back(True)
```

**Gegenkontrolle nur in der Wegwerfkopie.** In `gateway.py:19100` den einen Vergleich `f.snap.get("comp_go") != word` durch `f.snap.get("comp_go") == 0` ersetzt. Danach 58 Tests und 24 Untertests bestanden.

```sh
python3 -m pytest -q -o addopts= test_comp_ask.py test_r829a.py::TestReturn::test_829_read test_r829a.py::TestReturn::test_829_unread
```

## Teil 2 · `494130fc`

Die vorhandenen Tests `test_scan_run.py test_surface_gateway.py` ergaben 42 grüne Fälle. Als `lcnc-gateway/test_r829b.py` daneben legen und aus diesem Verzeichnis ausführen.

```sh
python3 -m pytest -q -s -o addopts= test_r829b.py -k test_829
```

| Probe | Beobachtung am Kandidaten |
| --- | --- |
| FIRST | Vor dem ersten Blick liegt bereits ein ganzer Scan da. Der neue CALL schreibt keine Datei. Der Seitenleser ist beim Abschluss noch nicht so weit. `Taken(found=True, made=6)` erzeugt `state=done, v=0, done=0`. Beim nächsten Blick ist `before == result.scan_id`, der Erfolg bleibt. |
| GRID | Angefragt wurde X 0…20. Die fertige Datei enthält X 0…30 bei gleicher Punktzahl. `state=done, v=0, done=0, open=True` auch nach drei Takten. |
| CUBIC | Aus dem gültigen 3×3-Scan erzeugt die echte Komponente bei X 6, Y 0 im Fake-HAL `enable-out=1` und `counts * scale = −0,028000284…`. Alle Messwerte liegen zwischen +0,020 und +0,520. Der Wert ist eine Anforderung der Komponente, keine gemessene Achsbewegung. |
| G92 | `check_command` liefert `None` für `surface_scan_run` mit `g92_xyz_clean=False`. Der Test zeigt die heutige Zulassung. Die Koordinatendifferenz folgt aus der UI-Probe unten und `surface_scan.ngc:62,159–175`. |

```python
from unittest.mock import patch
import types
import test_scan_run as t
import test_compensation_component as c
import test_command_policy as cp
import command_policy as policy
import gateway as g
import surface_map as sm

class TestOwnFile(t.TestInTheGateway):
    async def test_829_other_grid(self):
        await self.cycle(True)
        run = self.call()
        self.ctl["echo_serial_number"] = 8
        await self.cycle(False)
        self.write(t.scan(grid=(0, 30, 0, 10)))
        for _ in range(3):
            await self.cycle(True)
        print("GRID", run.shown(), run.open)
        assert run.state != "done" and not run.open

    async def test_829_older(self):
        self.write(t.scan())
        run = self.call()
        self.ctl["echo_serial_number"] = 8
        with patch.object(g, "_look", lambda *_: types.SimpleNamespace(ready=False)):
            await self.cycle(True)
        await self.cycle(True)
        print("FIRST", run.shown(), run.before, run.result)
        assert run.state != "done"

def test_829_height(tmp_path, monkeypatch):
    m = c.Component(tmp_path, monkeypatch)
    scan = sm.read_scan(t.scan(ny=3, grid=(0,20,0,20), zero=(0,0,0),
                               z=lambda x,y: .52 if x==20 else .02), 1)
    m.write(sm.map_text(scan, at=1, session="s", scan_id="s"))
    m.stat.actual_position = (6., 0.) + (0.,)*7
    def cubic():
        m.hal["method"] = 2
    seen = []
    def at():
        seen.append((m.hal["enable-out"], m.hal["counts"]*m.hal["scale"]))
    m.run(cubic, c.on(m), at)
    print("CUBIC",seen)
    assert seen[0][0] and .02 <= seen[0][1] <= .52

def test_829_g92():
    print("G92",policy.check_command("surface_scan_run",cp.state(g92_xyz_clean=False)))
    assert policy.check_command("surface_scan_run",cp.state(g92_xyz_clean=False)) is not None
```

## Teil 2 · Seite

Aus `lcnc-webui/` liefen acht vorhandene Dateien mit 122 grünen Tests.

```sh
node_modules/.bin/vitest run src/compAsk.test.ts src/surfaceGrid.test.ts src/surfaceGuide.test.ts src/surfaceMap.test.ts src/surfaceProgram.test.ts src/scanRun.test.ts src/confirmedCallers.test.ts src/holdGuard.test.ts --maxWorkers=1
```

**CORNER** verwendet den echten Speicherweg und den echten Auftragsbau. Nach verweigerter Speicherung liefern die Quellen der Zeichnung 12 und 20, der Auftrag für dieselben Einstellungen 3 und 10. `#3030` und `#3031` sind beide 0. Die Probe bildet die heutige Wahl der Quelle in `ProbePanel.vue:198–203` und `SurfaceGuide.vue:234–235` nach. Für einen dauerhaften Test die gezeichneten Werte gegen den Auftrag vergleichen.

`src/r829-fields.test.ts` mit `node_modules/.bin/vitest run src/r829-fields.test.ts --reporter=verbose`.

```ts
import "./testGlobals";
import {expect,it,vi} from "vitest";
import {initServerDefaults,resetSettingsForTests,loadProbeDefaults,loadProbeDraft,
        saveProbeDefaults,registerSettingsSaver,noteOwnSaveReply} from "./defaults";
import {noteArmed} from "./confirmedSaves";
import {PROBE_FALLBACK} from "./probeVars";
import {probeJobVars} from "./probeJob";

it("corner dimensions after refusal",()=>{
 vi.useFakeTimers();
 resetSettingsForTests();
 registerSettingsSaver(()=>"r1");
 initServerDefaults({probe:{...PROBE_FALLBACK,stepOffWidth:3,maxZDistance:10}},true,{probe:1},{id:"d",name:""});
 noteArmed(true);
 saveProbeDefaults({stepOffWidth:12,maxZDistance:20});
 vi.advanceTimersByTime(300);
 noteOwnSaveReply("r1",{ok:false,error:"settings.json not written"});
 const form=loadProbeDraft();
 const job=probeJobVars({view:"outside",routine:"probe_front_left_top_corner"},loadProbeDefaults(),{...form,autoZero:true});
 vi.useRealTimers();
 console.log("CORNER",form.stepOffWidth,form.maxZDistance,job["3023"],job["3020"],job["3030"],job["3031"]);
 expect([form.stepOffWidth,form.maxZDistance]).toEqual([job["3023"],job["3020"]]);
});
```

**Halten und Anzeige.** Der Vue-Test rendert die Client-Templates von `SurfaceGuide`, `MachineBtn` und `Btn` mit einem kleinen Renderer ohne DOM. Die echte Haltegeste läuft auf einer Testuhr. Grafik, Statusquelle und Befehlsausgänge sind ersetzt. Nach 100 ms wechselt jeweils nur ein Teil des Ziels. Die unveränderte Kontrolle sendet einmal `tool_change(99)`. Die beiden anderen Fälle senden `tool_change(88)` und den M600-Auftrag für 99. Beide sollten abbrechen.

Die zusätzliche Ausgabe BOUNDS zeigt die Punktextrema und die Haken nach Anpassen des Formulars an das Programm. Die Kartenkennung bleibt 78. DOTS erzeugt bereits für 501×501 alle 251001 Paare. G92 liefert ein zulässiges Rechteck X 0…40 trotz Verschiebung X +20 und Z +5. Diese Ausgaben und die Prüfungen zur Interpolation und zur Zulassung zeigen die Herkunft der Werte. Bei einer Korrektur allein an der Darstellung dürfen die zugrunde liegenden Messwerte und die Interpolation unverändert bleiben.

`r829.config.ts` und `src/r829.test.ts` mit `node_modules/.bin/vitest run --config r829.config.ts src/r829.test.ts --reporter=verbose --silent=false`.

```ts
import vue from "@vitejs/plugin-vue";
const plugin=vue(), original=plugin.transform.handler || plugin.transform;
plugin.transform=function(code,id,opts){return original.call(this,code,id,{...opts,ssr:false})};
export default {plugins:[plugin]};
```

```ts
import {vi, it, expect} from "vitest";
import {ref, nextTick, createRenderer, h} from "vue";
import Guide from "./SurfaceGuide.vue";
import { TOOLSETTER_JOB_KEY } from "./toolsetterVars";
import { mapHeights } from "./surfaceMapView";
import { guideStates, covers } from "./surfaceGuide";
import { gridPoints, gridRefusal } from "./surfaceGrid";
import { programCuts } from "./surfaceProgram";

const f=vi.hoisted(()=>({route:"m6g43", out:[] as any[]}));
vi.mock("./defaults",()=>({loadMachineDefaults:()=>({toolChangeMode:f.route}), serverSettingsReady:{value:true},confirmedSection:()=>({})}));
vi.mock("./permissions",()=>({usePermissions:()=>({value:{machineFrame:true,always:true}}),useFire:()=>m=>f.out.push(m)}));
vi.mock("./gateExplain",()=>({useGateExplain:()=>({active:false,reason:null})}));
vi.mock("./features",()=>({featureShown:{toolsetter:{value:true}}}));
vi.mock("./lcncWs",async()=>{const {ref}=await import("vue");return {status:ref({data:{tool_number:5}}),scanRun:ref(null),viewerGcode:ref(null)}});
vi.mock("./lcncApi",()=>({fetchScanPoints:vi.fn()}));
vi.mock("./actionTelemetry",()=>({dispatchFromControl:(_,fn)=>fn()}));
vi.mock("./ws/telemetry",()=>({emitTelemetry:vi.fn()}));
vi.mock("./btnHint",()=>({showBtnHint:vi.fn()}));
vi.mock("./holdFill",()=>({HoldFill:class {attach(){} end(){}}}));
vi.mock("./MachineInput.vue",()=>({default:{render:()=>null}}));
vi.mock("./FormField.vue",()=>({default:{render:()=>null}}));
vi.mock("./TabNav.vue",()=>({default:{render:()=>null}}));
vi.mock("./GuideScene.vue",()=>({default:{render:()=>null}}));
const node=(tag="")=>({tag,p:{},children:[],contains:()=>false});
it.each(["unchanged","number","route"])("load %s",async change=>{
  f.route="m6g43"; f.out=[];
  vi.useFakeTimers();
  vi.stubGlobal("window", Object.assign(new EventTarget(),{setTimeout,clearTimeout}));
  vi.stubGlobal("document",new EventTarget());
  const buttons=[];
  const {createApp}=createRenderer({
    createElement(t){const x=node(t); if(t==="button")buttons.push(x); return x},
    createText:node,createComment:node,insert(c,p){p.children.push(c);c.parent=p},
    patchProp(e,k,_,v){e.p[k]=v},setText(){},setElementText(){},remove(){},
    parentNode:e=>e.parent,nextSibling:()=>null,setScopeId(){},
  });
  const probe=ref(99);
  const app=createApp({render:()=>h(Guide,{probeTool:probe.value,params:{},status:{},map:null,on:false,
   linearUnit:"mm",eoffsetZ:0,rotaryTilted:false,surfacePoints:null,states:{},sectionLine:{},canProbe:true,probeInput:false,probing:false})});
  app.provide(TOOLSETTER_JOB_KEY,(label,n)=>f.out.push({m600:n}));
  app.mount(node());
  buttons[0].p.onPointerdown({button:0,clientX:0,clientY:0});
  await nextTick(); await vi.advanceTimersByTimeAsync(100);
  if(change==="number")probe.value=88;
  if(change==="route")f.route="m600";
  await nextTick(); await vi.advanceTimersByTimeAsync(700);
  console.log(change,JSON.stringify(f.out));
  app.unmount();vi.unstubAllGlobals();vi.useRealTimers();
  expect(f.out).toHaveLength(change==="unchanged"?1:0);
});
it("bounds",()=>{
 const map={id:78,points:9,fixture:1,earlier:false,at:0,zeroZ:0};
 const heights=mapHeights(map,Array.from({length:9},(_,i)=>[i%3,Math.floor(i/3),i%3===2?.52:.02]));
 const grid={x0:0,x1:40,y0:0,y1:20,nx:3,ny:3};
 const facts={map,scan:null,missed:0,gridWhy:gridRefusal(grid),covered:covers(grid,grid),on:false,tool:5,probeTool:99,unmeasured:false,zeroKept:true};
 console.log("BOUNDS",heights,guideStates(facts));
 console.log("DOTS",gridPoints({...grid,nx:501,ny:501}).length);
 const live={g5x:[100,0,-50],g92:[20,0,5],rotationDeg:0};
 const g={feedPos:new Float32Array([0,0,0,40,20,0]),wcs_basis:{...live,rotation:0}};
 console.log("G92",programCuts(g,live,undefined));
});
```
