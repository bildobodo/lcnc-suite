# R830 · Gegenproben zur Surface Map · 27. Dezember 2026

Geprüft im Archiv von `9c0d25f68a89b122f3f83c999cef9e791b5dbbf8` mit lokalen Projektabhängigkeiten, Fake-Bindung, temporären Scandateien und Vue unter Node. Die Proben erzwingen konkrete Reihenfolgen und messen keine Häufigkeiten. Die Korrekturversuche liefen in einer separaten Kopie. Der Produktbaum blieb unverändert.

## Bestand und Gegenproben aus R829

Aus dem jeweiligen Projektverzeichnis mit der Projektumgebung ausgeführt.

```sh
# lcnc-gateway
python3 -m pytest -q -o addopts= test_scan_run.py test_surface_map.py test_feature_switches.py test_cal_gateway.py test_command_dispatch.py test_surface_gateway.py test_compensation.py test_compensation_component.py test_comp_ask.py test_watchdog_compensation.py test_tool_touch_off_paths.py test_command_policy.py test_admission_fields.py
# lcnc-webui, Bash
node_modules/.bin/vitest run src/{compAsk,surface*,scanRun,confirmedCallers,holdGuard,permissions,probeJob,fieldState,confirmedSaves}.test.ts --maxWorkers=1
```

849 Tests und 277 Untertests im Gateway bestanden, eine Warnung von `loadtxt` zu leeren Daten. In der UI bestanden 234 Tests in 12 Dateien. `git diff --check 6025623f 9c0d25f6` war sauber.

Mit [den Proben aus R829](maschinentag.r829.codex-probes.md) bestanden zusätzlich beide RETURN-Fälle, FIRST mit ausstehender Punktlesung, GRID und G92. Beide RETURN-Fälle meldeten nach rund 1 s „Answer not taken back — abort the program“. Für die Halteprobe habe ich aus der dortigen Vue-Probe nur die drei Load-Fälle übernommen, `stepOff:3, maxZ:10` ergänzt, `settingsVersion` als Vue-Ref bereitgestellt und beim Wegwechsel hochgezählt. Unverändert kam ein `tool_change` für T99, beim Nummern- und beim Wegwechsel nach 100 ms jeweils kein Auftrag.

## MT-I333 und MT-I330 · Gateway

Den Block als `lcnc-gateway/test_r830.py` ablegen. Die sechs eigenen Fälle laufen mit dem folgenden Befehl.

```sh
python3 -m pytest -q -s -o addopts= test_r830.py -k test_830
```

| Punktlesung | Datei nach dem fünften Treffer | Status am Ende | Fehlstellen in den Punkten |
| --- | --- | --- | --- |
| direkt | vollständig | done, 6 Treffer | keine |
| Statuszyklus | vollständig | done, 5 Treffer | keine |
| direkt | letzter Punkt verfehlt | stopped, 5 Treffer, 1 verfehlt | [[0, 1]] |
| Statuszyklus | letzter Punkt verfehlt | stopped, 5 Treffer, 0 verfehlt | keine |

In beiden asynchronen Fällen gilt schon `gone=True, open=False`. Zehn weitere Zyklen mit je 0,5 s auf der Uhr des Lesers ändern daran nichts. Die Fehlermeldung aus der Abschlusslesung sagt zutreffend „1 of 6 points touched nothing — map unchanged“. Der Zähler der Führung und die Einzelpunkte widersprechen ihr. Die Probe stellt den Zeitabstand der beiden Lesungen ein. Ein solcher Zwischenstand kann auch aus einer spät abgeschlossenen Nebenlesung stammen.

Beide ORDER-Fälle beginnen mit unbekanntem Vorgänger. Die Punktlesung sieht die vorhandene fertige Datei vor der Auswertung. Es kommt genau eine Kartenübernahme und `('stopped', 0, 0, None)`. Der umgekehrte Ablauf in FIRST aus R829 liefert für dieselbe Lage `WHOSE`.

```python
import asyncio
from unittest.mock import patch
import gateway as g
import test_scan_run as t


class TestReview(t.TestInTheGateway):
    async def points(self, cached, miss):
        now = [100.]
        side = g.SideRead("scan points", lambda k: t.sr.read_file(k[0]),
                          refresh_s=.4, clock=lambda: now[0])
        with patch.object(g, "_in_status_cycle", lambda: cached), patch.object(g, "_scan_side", side):
            await self.cycle(True)
            run = self.call()
            self.ctl["echo_serial_number"] = 8
            self.write(t.part(5))
            for _ in range(100):
                await self.cycle(False)
                if self.shown()[1] == 5:
                    break
                await asyncio.sleep(.002)
            assert self.shown()[1] == 5
            now[0] += .1
            self.write(t.scan(body=lambda rows: rows[:-1] + ["# miss 0.000000 10.000000"]) if miss else t.scan())
            await self.cycle(True)
            await self.cycle(True)
            for _ in range(10):
                now[0] += .5
                await asyncio.sleep(.005)
                await self.cycle(True)
            print("CACHE", cached, miss, self.shown(), run.gone, run.open, run.points()["missed"])
            assert self.shown()[1:3] == ((5, 1) if miss else (6, 0))

    async def test_830_cache_complete(self):
        await self.points(True, False)

    async def test_830_cache_last_miss(self):
        await self.points(True, True)

    async def test_830_direct_complete(self):
        await self.points(False, False)

    async def test_830_direct_last_miss(self):
        await self.points(False, True)

    async def test_830_order(self):
        self.write(t.scan())
        r = self.call()
        self.ctl["echo_serial_number"] = 8
        await self.cycle(True)
        await self.cycle(True)
        print("ORDER", self.shown(), self.reloads, r.before, r.result)
        assert self.shown()[3] == t.sr.WHOSE

    async def test_830_order_in_cycle(self):
        side = g.SideRead("scan points", lambda k: t.sr.read_file(k[0]), refresh_s=.4)
        with patch.object(g, "_in_status_cycle", lambda: True), patch.object(g, "_scan_side", side):
            self.write(t.scan())
            r = self.call()
            assert r.before == t.sr.UNKNOWN
            self.ctl["echo_serial_number"] = 8
            for _ in range(100):
                await self.cycle(False)
                if r.before != t.sr.UNKNOWN:
                    break
                await asyncio.sleep(.002)
            await self.cycle(True)
            await self.cycle(True)
            print("ORDER ACTIVE", self.shown(), self.reloads, r.before, r.result)
            assert self.reloads == [1]
            assert self.shown()[3] == t.sr.WHOSE
```

**Kontrolle im zweiten Archiv.** Den Schlüssel der Punktlesung um die feststehende Abschluss-ID erweitert und die Herkunft des angenommenen Vorgängers bis zur Auswertung erhalten. Der folgende Versuch lief aus `lcnc-gateway`. Mit `python3 -m pytest -q -s -o addopts= test_scan_run.py test_surface_gateway.py test_r830.py` bestanden 66 Fälle einschließlich geerbter Tests. Beide Lesepfade ergaben dieselben sechs Punkte, beide ORDER-Fälle meldeten `WHOSE`. Der Test für eine tatsächlich später überschriebene Datei blieb grün.

```python
from pathlib import Path
p = Path("gateway.py")
s = p.read_text().replace("_look(_scan_side, (os.path.dirname(ini), run.n))", "_look(_scan_side, (os.path.dirname(ini), run.n, run.result.scan_id if run.result else None))")
p.write_text(s)
p = Path("scan_run.py")
s = p.read_text().replace("    def look(self,", "    assumed: bool = False\n\n    def look(self,")
s = s.replace("self.before = got.file", "self.before, self.assumed = got.file, True")
s = s.replace("got = surface_map.Taken(got.scan_id, why=whose)", "got = surface_map.Taken(got.scan_id, why=WHOSE if self.assumed and got.made else whose)")
p.write_text(s)
```

## MT-I331 und MT-I332 · Einschalten und Fehlstellen

In `lcnc-webui/src/r830.test.ts` ablegen. Die Probe wertet die drei unveränderten Berechnungen aus `App.vue` am geprüften Stand mit den echten Hilfsfunktionen aus. Sie rendert `GridPicture.vue` mit den Eingaben des Grid-Schritts über Vue SSR. Die Dateiausschnitte sind an den geprüften Quelltext gebunden.

```sh
node_modules/.bin/vitest run --config vite.config.ts src/r830.test.ts --reporter=verbose --silent=false
```

| Fall | Deckung | Hinweise im Einschaltdialog |
| --- | --- | --- |
| Ohne Programm | undefined | keine |
| Vorschau vollständig, X bis 10 | true | keine |
| Aktives Programm, Vorschau fehlt | undefined | keine |
| Aktives Programm, parse_refused | undefined | keine |
| Aktives Programm, parse_error nach einem Schnitt bis X 10 | true | keine |

Die vollständige Überschreitung bis X 40 ergibt bei einer Karte bis X 20 erwartungsgemäß `false`. Bei 45 × 45 Fehlstellen entstanden 2025 SVG-Pfade der Klasse `missedPoint`. Bei 400 × 400 brach die Berechnung des Bildausschnitts in `surfaceGrid.ts:37` über `GridPicture.vue:54` mit `RangeError: Maximum call stack size exceeded` ab. Das sind synthetische Punktlisten. Eine große Rastereingabe allein löst diesen Fehler seit R830 nicht mehr aus.

```ts
import {it, expect} from "vitest";
import {computed, ref, h} from "vue";
import {renderToString} from "vue/server-renderer";
import {readFileSync} from "node:fs";
import {liveZero, programCuts} from "./surfaceProgram";
import {mapNotes} from "./surfaceMapView";
import {DRAWN} from "./surfaceGrid";
import Picture from "./GridPicture.vue";

const app = readFileSync("src/App.vue","utf8");
const body = app.slice(app.indexOf("const compZero ="),app.indexOf("// Override values (raw"));
function check(g:any, loaded=true) {
  const deps = {computed, liveZero, programCuts, mapNotes,
    linearUnit:ref("mm"), activeProgramId:ref(loaded?"a":null),
    st:ref({program_id:loaded?"a":null,active_file:loaded?"a.ngc":"",g5x_index:1,
      g5x_offset:[0,0,0],g92_offset:[0,0,0],rotation_xy:0}),
    viewerGcode:ref(g),
    compMap:ref({id:77,fixture:1,zeroZ:0,earlier:false,corners:[[0,0],[20,0],[20,10],[0,10]]})};
  return new Function(...Object.keys(deps),body+"\nreturn [compOnMap.value,compMapNotes.value]")(...Object.values(deps));
}
const preview = (x=10) => ({programId:"a", feedPos:new Float32Array([1,1,0,x,5,0])});
it("controls",()=>{
  expect(check(null,false)).toEqual([undefined,[]]);
  expect(check(preview())).toEqual([true,[]]);
  expect(check(preview(40))[0]).toBe(false);
});
it.each([
 ["pending",null],
 ["refused",{programId:"a",feedPos:new Float32Array(),parse_refused:{message:"refused"}}],
 ["partial",{...preview(),parse_error:"interpreter aborted",error_line:5}]
])("%s",(label,g)=>{
  const [answer, notes]=check(g);
  console.log(label,answer,notes);
  expect([answer,notes]).toEqual([null,[expect.stringContaining("Not known")]]);
});
it.each([45,400])("missed %i",async n=>{
  const grid = {x0:0,x1:n-1,y0:0,y1:n-1,nx:n,ny:n};
  const missedAt = Array.from({length:n*n},(_,i)=>[i%n, Math.floor(i/n)]);
  const html = await renderToString(h(Picture,{grid,cuts:null,inch:false,zero:"G54",editable:true,missedAt}));
  const count = html.split('class="missedPoint"').length-1;
  console.log("crosses",count);
  expect(count).toBeLessThanOrEqual(DRAWN);
});
```

**Kontrolle im zweiten Archiv.** Im Dialog das geladene Programm und den Zustand der Vorschau unterschieden, im Raster beide Verwendungen von `missedAt` begrenzt. Alle sechs Fälle bestanden. Die drei unvollständigen Antworten ergaben `null` mit Hinweis, beide Bilder je 2000 Kreuze. Dieser isolierte Versuch deckt nur Dialog und Bild ab. Für die Führung sollte die Prüfung der Vorschau gemeinsam mit dem Dialog erfolgen und die Liste vor der ersten Transformation in `SurfaceGuide.vue` begrenzt werden.

```python
from pathlib import Path
p = Path("src/App.vue")
s = p.read_text().replace("  if (!compMap.value || !compZero.value || !viewerGcode.value?.feedPos?.length) return undefined;", """  if (!compMap.value || !compZero.value) return undefined;
  if (!viewerGcode.value) return activeProgramId.value || st.value.active_file ? null : undefined;
  if (viewerGcode.value.parse_error || viewerGcode.value.parse_refused) return null;
  if (!viewerGcode.value.feedPos?.length) return undefined;""")
p.write_text(s)
p = Path("src/GridPicture.vue")
p.write_text(p.read_text().replace("(props.missedAt ?? []).map", "(props.missedAt ?? []).slice(-DRAWN).map"))
```
