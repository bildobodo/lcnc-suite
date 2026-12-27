# R853 · Drehachsen beim Antasten und Zeitmessung im Layouttest

Geprüft am Export von `6d1b29af8f57546206c5a753180a215a0637c7e9` gegen `aa05002d`. Arbeitsverzeichnis für alle Proben war `lcnc-gateway/` im Export. Python nutzte die vorhandene Gateway-Umgebung und die Fake-Bindung aus `test_cal_gateway.py`. Kein Zugriff auf Maschine oder VM.

## Backend

`git diff --check aa05002d..6d1b29af` war sauber. Die folgende Auswahl bestand mit 738 Tests und 502 Untertests.

```sh
python3 -m pytest -q -o addopts= test_rotary_sides.py \
  test_table_axes_gateway.py \
  test_cal_gateway.py \
  test_command_policy.py \
  test_status_runtime.py \
  test_tool_touch_off_paths.py \
  test_rfl_spindle_gateway.py::TestTheMachineAtEachStep::test_a_rotary_off_zero_stops_the_measuring_line_alone \
  test_admission_fields.py \
  test_command_dispatch.py
```

## Eigene Gegenproben

Den Python-Block im Export als `q853.py` ablegen und mit `python3 -m pytest -qs -o addopts= q853.py -k test_q` ausführen. Vier rote Prüfungen, drei grüne Kontrollen, vier geerbte Tests abgewählt. Die roten Prüfungen erwarten jeweils die Korrektur.

| Fall | Tisch laut Gateway | Beobachtung bei A = 10° |
|---|---|---|
| MT-I370 · KINS XYZCA, DISPLAY XYZAC | A | Parameter und CALL, ok |
| Kontrolle · beide XYZCA | C | Ablehnung vor den Parametern |
| MT-I371 · XYZAC, Richtung von Gelenk 3 entfernt | A, C | Parameter und CALL, ok |
| MT-I372 · Übernahme im letzten Poll | C nach der Übernahme | Parameter und CALL, ok |
| Kontrolle · Übernahme schon am Parameterblock | C | Parameter, danach Ablehnung ohne CALL |
| MT-I373 · C = NaN | A, C | `table_turned=False`, CALL |
| Kontrolle · C = 0° | A, C | `table_turned=True`, CALL |

Die ersten beiden Fälle verwenden dasselbe Modell, dieselbe explizite `trivkins`-Reihenfolge und `WEBUI_TABLE_AXES = A C`. Nur die Reihenfolge in `WEBUI_JOINT_AXES` ändert sich. Das Modell ordnet Gelenk 3 dem Tisch und Gelenk 4 dem Kopf zu. Die INI-Lesung ist nachgebildet, die Zuordnung kommt aus dem echten `_read_joint_map`. Die MDI-Aufrufe gehen über `handle_command` an den Fake. Der Parameterblock lautet `#3014=99.000000 #3015=20.000000 #3116=0.000000`, der Aufruf `O<probe_z_minus_wco> CALL`. Beide Ablehnungen nennen `Probing needs the head upright — rotary to 0`.

Für MT-I372 erfolgt die Übernahme deterministisch beim Poll des Schreibfensters. `link_fixture.OwnChannel.poll` kopiert die Felder nach dem Aufruf der Fake-Funktion. A steht zuerst auf 0°. Die Übernahme ist abgeschlossen, bevor die Probe A auf 10° setzt. Diese Reihenfolge vermeidet jede Annahme über eine Wartezeit. Die beiden Ereignisfolgen waren

```text
im Poll     param, facts=AC, facts=AC, poll, take=C, A=10, CALL, facts=C
vorher      param, take=C, A=10, facts=C, facts=C, poll, facts=C
```

Für MT-I373 stammt der Wert aus dem von `poll_and_serialize()` gebauten Status. Die Probe misst den Status und den Aufruf, keine Bildschirmdarstellung.

```python
import json
from pathlib import Path
from unittest.mock import patch
import test_cal_gateway as m
import gateway as g
import rotary_sides

CONTROLLER_RESTS = True
CALL = "O<probe_z_minus_wco> CALL"

class Proof(m.TestTheHeadAtAProbe):
    def install(self, name, value):
        p = patch.object(g, name, value)
        p.start()
        self.addCleanup(p.stop)

    def model_for(self, table, order="XYZAC"):
        model = self.model("")
        for k in model["kinematics"]:
            axis = order[k["joint"]]
            k.update(group="table" if axis in table else "head",
                     direction={"C": "z", "A": "x"}[axis], sign=1)
        return model

    def setup_map(self, display, kins="XYZAC"):
        class Ini:
            def find(_, section, key):
                return {("DISPLAY", "WEBUI_JOINT_AXES"): display,
                        ("DISPLAY", "WEBUI_TABLE_AXES"): "A C",
                        ("KINS", "KINEMATICS"): "trivkins coordinates=" + kins}.get((section, key))
            def findall(_, section, key):
                return []
        with patch.object(g, "_ini_open", lambda _: Ini()):
            amap = g._read_joint_map("demo.ini", 5, self.stat.axis_mask)
        self.install("_axis_joint_map", lambda *_: amap)
        self.install("_table_joints", rotary_sides.TableJoints())

    def report(self, name, result, sent, log=()):
        print("Q853", name, "table", sorted(g._table_axes()), "ok", result["ok"],
              "error", result.get("error"), "mdi", sent, "events", log)
        self.assertNotIn(CALL, sent)
        self.assertEqual(result.get("error"), m.command_policy.HEAD_NOT_UPRIGHT)

    def order(self, display):
        self.setup_map(display, "XYZCA")
        g._take_table_joints(self.model_for("C", "XYZCA"))
        self.at(a=10)
        self.report("order-" + display, *self.run_one("probe"))

    def test_q_control_order(self):
        self.order("XYZCA")

    def test_q_order(self):
        self.order("XYZAC")

    def test_q_invalid_model(self):
        self.setup_map("XYZAC")
        model = json.loads(Path("../examples/sim_config/machine-5axis-xyzac/machine.json").read_text())
        g._take_table_joints(model)
        self.assertEqual(g._table_axes(), {"A", "C"})
        next(k for k in model["kinematics"] if k["joint"] == 3).pop("direction")
        g._take_table_joints(model)
        self.at(a=10)
        self.report("no-direction", *self.run_one("probe"))

    def change(self, during):
        self.setup_map("XYZAC")
        g._take_table_joints(self.model_for("AC"))
        other = self.model_for("C")
        log = []
        poll, axes = self.stat.poll, g._table_axes
        def remove():
            g._take_table_joints(other)
            log.append("take=" + "".join(sorted(axes())))
            self.at(a=10)
            log.append("A=10")
        def written(text):
            log.append("param" if text.startswith("#") else "CALL")
            if not during and text.startswith("#"):
                remove()
        def table():
            a = axes()
            if "param" in log:
                log.append("facts=" + "".join(sorted(a)))
            return a
        def sample():
            mine = getattr(g._writing, "mine", None)
            if "param" in log and mine and mine[1]._held:
                log.append("poll")
                if during and "A=10" not in log:
                    remove()
            return poll()
        self.install("_table_axes", table)
        with patch.object(self.cmd, "on_mdi", written), patch.object(self.stat, "poll", sample):
            r, sent = self.run_one("probe")
        self.assertIn("A=10", log)
        self.report("during" if during else "before", r, sent, log)

    def test_q_control_change(self):
        self.change(False)

    def test_q_change(self):
        self.change(True)

    def warning(self, c):
        self.setup_map("XYZAC")
        g._take_table_joints(self.model_for("AC"))
        self.at(a=10, c=c)
        st, data = g._status_runtime.poll_and_serialize()
        r, sent = self.run_one("probe")
        print("Q853", "abc", st.rotary_abc, "turned", data["table_turned"], "ok", r["ok"], "call", CALL in sent)
        self.assertTrue(data["table_turned"])

    def test_q_control_warning(self):
        self.warning(0.0)

    def test_q_warning(self):
        self.warning(float("nan"))
```

## Modell im Viewer

Für beide Node-Proben verweist `NODE_PATH` auf die bereits installierten Module aus `lcnc-webui/node_modules`. Der Quelltext stammt aus dem Export. Im ersten Fall nutzt die Probe die tatsächliche Normalisierung des Viewers. Vor dem Entfernen der Richtung ergab sie `[3, 4]`, danach `[4]` mit der Meldung `[kinematics] entry for group "a_yoke" has no axis/direction — ignored`.

```js
const fs = require("fs");
const ts = require("typescript");
const src = fs.readFileSync("../lcnc-webui/src/viewer/kinematics.ts","utf8");
const kin = {};
new Function("exports","require",ts.transpileModule(src,{compilerOptions:{
    target:ts.ScriptTarget.ES2020, module:ts.ModuleKind.CommonJS}}).outputText)(kin,require);
const model = JSON.parse(fs.readFileSync("../examples/sim_config/machine-5axis-xyzac/machine.json","utf8"));
function turns() {
  console.log(kin.normalizeKinematics(model.kinematics).filter(k => k.rotate).map(k => k.joint));
}
turns();
delete model.kinematics.find(k => k.joint === 3).direction;
turns();
```

## Layout

Die zweite Node-Probe führt die beiden Zeitrechnungen aus `layout.spec.ts` mit synthetischen Bildfolgen und den Konstanten aus `codeGlide.ts` aus. Sie prüft nur die Grenzen. DOM-Erfassung und Browserlast wurden hier nicht nachgestellt. Für 3 und 8 Zeilen pro Paket ergaben sich dieselben Werte. Alle Zeiten sind in Millisekunden.

| Verzögerung der Markierung | Verzögerung der Seitenzeile | Einmalige zusätzliche Lücke | Maximum / Grenze | Median / Grenze |
|---|---|---|---|---|
| 85 | 0 | 0 | 68 / 194 | 68 / 211 |
| 85 | 0 | 600 | 68 / 194 | 67 / 225,52 |
| 240 | 0 | 0 | 238 / 194 | 223 / 211 |
| 85 | 250 | 0 | 68 / 194 | 318 / 211 |

```js
const fs = require("fs"), ts = require("typescript");
const read = name => fs.readFileSync("../lcnc-webui/" + name, "utf8");
const js = code => ts.transpileModule(code,{compilerOptions:{
    target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText;
const glide = {};
new Function("exports",js(read("src/codeGlide.ts")))(glide);
const src = read("e2e/layout.spec.ts").split("\n");
const check = new Function("frames","sent","GLIDE",
  js(src[2355] + "\nconst running=frames;\n" + src.slice(2419,2441).join("\n")) +
  "\nreturn {worst,bound,usual,usualBound};");
for (const pace of [3,8]) {
  const sent = Array.from({length:90}, (_,i) => ({line:60+(i+1)*pace,t:33*i}));
  const line = t => sent.filter(x => x.t<=t).at(-1)?.line ?? 60;
  for (const [lag,delay,stall] of [[85,0,0],[85,0,600],[240,0,0],[85,250,0]]) {
    const frames = Array.from({length:125},(_,i) => {
      const t = 425+i*17+(i>=50 ? stall : 0);
      return {t, run:line(t-delay), covered:line(t-delay-lag)};
    });
    console.log(pace,lag,delay,stall,check(frames,sent,glide.GLIDE));
  }
}
```
