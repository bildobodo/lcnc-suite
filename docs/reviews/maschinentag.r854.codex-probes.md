# R854 · Gegenproben zur Tischausnahme

Stand `44beb233db6f31843d58053069d53cb03b6312a8`, Nachprüfung ab `6d1b29af`. Ausgeführt in einem temporären Export in `lcnc-gateway/` mit Fake-Bindung. Keine Maschine, keine VM. Die Vergleiche nutzen den Quelltext des Viewers unter Node.

## Wiederholung

Den Python-Block aus [R853](maschinentag.r853.codex-probes.md) unverändert als `q853.py` übernehmen. Die sieben Proben bestanden. Die getrennte Backend-Auswahl bestand mit 1225 Tests und 2487 Untertests. Auch `git diff --check aa05002d..44beb233` war sauber.

```sh
python3 -m pytest -qs -o addopts= q853.py -k test_q
python3 -m pytest -q -o addopts= test_rotary_sides.py \
  test_table_axes_gateway.py \
  test_cal_gateway.py \
  test_command_policy.py \
  test_status_runtime.py \
  test_tool_touch_off_paths.py \
  test_rfl_spindle_gateway.py::TestTheMachineAtEachStep::test_a_rotary_off_zero_stops_the_measuring_line_alone \
  test_admission_fields.py \
  test_command_dispatch.py \
  test_gateway_util.py
```

* Bei zwei ausdrücklich verschiedenen Gelenkreihenfolgen war die Tischmenge leer. Bei übereinstimmendem XYZCA blieb C. Beide Fälle lehnten A = 10° vor den Parametern ab.
* Ohne Richtung an Gelenk 3 blieb nur C. Bei Übernahme des engeren Modells vor oder während des letzten Polls wurde jeweils nur der Parameterblock gesendet.
* A = 10° ergab mit C = 0° und mit C = NaN jeweils `table_turned=True`. Der Antastaufruf ging in beiden Tischfällen durch.

## MT-I374 · Ein zweiter Eintrag hebt die Drehung auf

Ausgangspunkt ist das ausgelieferte Modell `machine-5axis-xyzac`. Im zweiten geladenen Modell bekommt Gelenk 3 auf derselben Gruppe zusätzlich den entgegengesetzten Drehsinn. INI und Winkel sind in allen drei Fällen gleich. Die Probe verwendet `probe_run` mit A = 10°.

| Variante | Tisch am Kopf | MDI am Kopf | Tisch in Kontrollkopie | MDI in Kontrollkopie |
|---|---|---|---|---|
| Original | A, C | Parameter und CALL | A, C | Parameter und CALL |
| Kopie des Eintrags mit `sign=-1` | A, C | Parameter und CALL | C | keiner |
| Kopie des Eintrags mit `sign=0` | C | keiner | C | keiner |

Der rote Fall lieferte `ok=True` und diese beiden Zeilen.

```text
#3014=99.000000 #3015=20.000000 #3116=0.000000
O<probe_z_minus_wco> CALL
```

Bei den übrigen beiden neuen Prüfungen stimmen alle 216 Kombinationen aus drei Reihenfolgen der Achsen ABC sowie alle 1000 Kombinationen aus Tischmengen und Winkeln mit dem Erwartungswert überein.

### q854.py

```python
from pathlib import Path
import json
import q853
import gateway as g
import gateway_util as U
import status_runtime as runtime
from itertools import permutations, product

CONTROLLER_RESTS = True

class Proof854(q853.Proof):
    def duplicate(self, extra):
        self.setup_map("XYZAC")
        model = json.loads(Path("../examples/sim_config/machine-5axis-xyzac/machine.json").read_text())
        g._take_table_joints(model)
        assert g._table_axes() == {"A", "C"}
        k = next(x for x in model["kinematics"] if x["joint"] == 3)
        if extra:
            model["kinematics"].append(dict(k, **extra))
        g._take_table_joints(model)
        self.at(a=10)
        r, sent = self.run_one("probe")
        print("Q854", extra, sorted(g._table_axes()), r["ok"], sent)
        if extra:
            assert q853.CALL not in sent
            assert r.get("error") == q853.m.command_policy.HEAD_NOT_UPRIGHT
        else:
            assert r["ok"] and q853.CALL in sent

    def test_r854_inverse(self):
        self.duplicate({"sign":-1})

    def test_r854_original(self):
        self.duplicate(None)

    def test_r854_zero(self):
        self.duplicate({"sign":0})

def test_r854_orders():
    axes = "XYZABC"
    orders = ["XYZ"+"".join(p) for p in permutations("ABC")]
    for display,first,last in product(orders, repeat=3):
        rows, why = U.axis_joint_rows(display,6,axes)
        assert not why
        declared = U.kins_joint_orders(f"other coordinates={first.lower()} kinstype=BOTH coordinates={last}")
        expect = {l for j,l in enumerate(display) if l == first[j] == last[j]}
        assert U.joint_agreed(rows,declared,6,axes) == expect

def test_r854_turns():
    for tables in range(8):
        letters = {l for i,l in enumerate("ABC") if tables & (1 << i)}
        for pos in product((0,360,-360,10,float("nan")), repeat=3):
            assert runtime.table_turned(list(pos),63,letters) == any(
                val == 10 for val,l in zip(pos,"ABC") if l in letters)
```

### Vergleich

In einer separaten temporären Kopie wurde nur das Auswahlkriterium in `rotary_sides.table_joints` geändert. Der geprüfte Zweig blieb unverändert.

```diff
-        return frozenset(j for j, all_of in moves.items() if all(all_of))
+        return frozenset(j for j, all_of in moves.items() if len(all_of) == 1 and all(all_of))
```

```sh
python3 -m pytest -qs -o addopts= test_rotary_sides.py test_table_axes_gateway.py test_cal_gateway.py::TestTheHeadAtAProbe \
  q854.py q853.py \
  -k 'r854 or (test_q and not Proof854) or test_rotary_sides or test_table_axes_gateway or TestTheHeadAtAProbe'
```

Am Kopf bestanden 102 Tests, nur `test_r854_inverse` wurde rot. In der Kontrollkopie bestanden alle 103 Tests. Beide Läufe hatten 17 bestandene Untertests. Der Filter vermeidet die Doppelzählung der sieben geerbten R853-Fälle, die der erste Kontrolllauf mit 110 Ausführungen enthielt.

### Wirkung im Viewer

Node mit `NODE_PATH` auf das vorhandene `lcnc-webui/node_modules` richten. Die Probe verwendet `buildChain` und `evalChainTip` aus dem Export. Sie misst den größten absoluten Unterschied eines Elements der Weltmatrix von `workGroup` gegenüber A = 0°. Die Live-Ansicht multipliziert die Drehungen ebenso in Modellreihenfolge (`ThreeViewer.vue:2943–2953`).

```js
const fs = require("fs"), ts = require("typescript"), THREE = require("three");
require.extensions[".ts"] = (mod, file) => mod._compile(ts.transpileModule(
  fs.readFileSync(file,"utf8"), {compilerOptions:{
    target:ts.ScriptTarget.ES2020, module:ts.ModuleKind.CommonJS}}).outputText,file);
const {buildChain,evalChainTip} = require("../lcnc-webui/src/viewer/partFrame.ts");
const m = JSON.parse(fs.readFileSync("../examples/sim_config/machine-5axis-xyzac/machine.json","utf8"));
const first = m.kinematics.find(k => k.joint === 3);
function check(name) {
  const chain = buildChain({...m,unitScale:1});
  function pose(a) {
    evalChainTip(chain,[0,0,0,a,0],[],new THREE.Vector3());
    return chain.nodes[chain.workIdx].world.elements.slice();
  }
  const base = pose(0);
  console.log(name,[10,30,90].map(a=>Math.max(...pose(a).map((v,i)=>Math.abs(v-base[i])))));
}
check("original");
m.kinematics.push({...first,sign:-1});
check("inverse");
```

```text
original [ 86.82408883346517, 249.99999999999997, 500 ]
inverse [ 0, 0, 0 ]
```

Die beiden um dieselbe lokale Achse ausgeführten Drehungen sind invers. Ihr Produkt ist die Identität. Die Aussage betrifft die Modellwirkung und die Zulassung des Gateway-Befehls. Daraus lässt sich die tatsächliche Mechanik einer Maschine nicht bestimmen.
