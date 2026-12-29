# R886 · Gegenproben zu Gateway und 3D-Ansicht

Verglichen wurden `718e22f74ac885299967354d32221820503d3fd1` und `0a855ed51ef0b0c48c165ddd99610ec68897a165`. Die Tests liefen in einer temporären Kopie aus Git. Die Gateway-Tests nutzten die Fake-Bindung. Für das lokale Socketpaar von asyncio liefen sie außerhalb der Sandbox. Kein Browser-, Maschinen- oder Gate-Lauf.

## MT-I409 · ESLint

Die 16 geänderten TS- und Vue-Dateien ergeben mit der Konfiguration des Kopfs fünfmal `no-regex-spaces`. Der Aufruf unter `lcnc-webui` prüft alle betroffenen Dateien.

```sh
git diff --relative --name-only 718e22f7 0a855ed5 -- '*.ts' '*.vue' | xargs node node_modules/eslint/bin/eslint.js
```

| Datei | Zeile und Spalte |
|---|---|
| `src/viewerTeardown.test.ts` | 23:34, 28:42, 35:44, 36:48 |
| `src/viewer/sweepHoldSeam.test.ts` | 131:16 |

In der Kopie behebt `eslint --fix` auf genau diesen beiden Dateien alle fünf Fehler. Nur in den regulären Ausdrücken steht jetzt ` {2}`. Die wörtliche Suche mit `indexOf` in `viewerTeardown.test.ts:14` braucht beide Leerzeichen unverändert. ESLint über die 16 Dateien danach grün, beide Testdateien mit 9/9 grün. Die korrigierten Git-Blobs `2e790a99` und `43b61133` stimmen mit den beiden während des Reviews vorgefundenen Arbeitskopien überein. Andere Änderungen des Arbeitsbaums gehören nicht zu dieser Prüfung.

## Gateway

Die Operationen in `1da0c391` und die Ersetzung des Alias in `988f0bee` wurden einzeln geprüft. Für die verbleibenden Umzüge wurde der Stand nach dem ersten Eingriff nur um den Alias und die zwei Stellen im Docstring bereinigt. `proof` meldet 67 Einträge zur Importreihenfolge, zehn zu Namen in Zeichenketten und keine weitere Differenz. Aus dem Repository mit den Skripten des Kopfs ausführen.

```python
import sys, re, collections
sys.path.insert(0, 'scripts')
import gateway_move as gm
before=gm.at_commit("1da0c391")
src,n=re.subn(r"(?m)^_wcs_cache = .*\n", "",before["gateway.py"])
assert n==1
src=src.replace("that _wcs_cache therefore", "that the runtime's wcs_cache therefore")
src=src.replace("So _wcs_cache is uniform", "So the runtime's wcs_cache is uniform")
before['gateway.py']=re.sub(r"\b_wcs_cache\b","gw_state._status_runtime.wcs_cache",src)
found=gm.proof(before,gm.at_commit("0a855ed5"),gm.tests_of())
print(collections.Counter(s.partition(':')[0] for s in found))
print([s for s in found if not s.startswith(('import order:', 'named in a string:'))])
```

Die zehn Dateien `test_rfl_guard.py`, `test_wcs_records_gateway.py`, `test_second_checks.py`, `test_gateway_source.py`, `test_write_right.py`, `test_g30.py`, `test_button_gates_b.py`, `test_tool_proof_gateway.py`, `test_start_coord.py` und `test_tool_load_gateway.py` ergaben 512 bestandene Tests und 685 bestandene Untertests. Weitere 23 Tests bestanden mit `test_link_ownership.py::TheSkipFlagClearOnAReplacedLink`, `test_coord_gateway.py::TestRead` und den folgenden neun Fällen.

### Q886-2 · Letzter Blick auf die Koordinaten

Die Probe ändert den Status unmittelbar nach dem erfolgreichen Leeren des Kanals. Die Gegenprobe schaltet jeweils nur die genannte Bedingung in einer Kopie der Funktion im Speicher aus. Die Spalte rechts zeigt den dann beobachteten Zustand.

| Eingriff | Am Kopf | Ohne die einzelne Prüfung in `gw_zeros.py` |
|---|---|---|
| Keiner | CONFIRMED | entfällt |
| Bewegung beginnt | UNCONFIRMED | Zeile 265 → CONFIRMED |
| Fremdes Echo | UNCONFIRMED | Zeile 269 → CONFIRMED |
| X ändert sich um den kleinsten nächsten darstellbaren Schritt | UNCONFIRMED | Zeile 272 → CONFIRMED |
| X ändert sich um 1 | UNCONFIRMED | Zeile 272 → weiterhin UNCONFIRMED, die spätere Plausibilitätsprüfung meldet eine unlesbare Antwort |

In einer temporären Kopie unter `lcnc-gateway/test_r886.py` mit `python -B -m pytest -p no:cacheprovider -s -q -o addopts= test_r886.py` ausführbar. Für einen dauerhaften Regressionstest nur die Fälle am unveränderten Produkt übernehmen.

```python
import ast, inspect, math
from unittest.mock import patch
import test_coord_gateway as tc
import gw_zeros as zeros
import gw_coords as coords
from coord_basis import CONFIRMED, need_start

CONTROLLER_RESTS = True

class TestLastLook(tc._Base):
    def check(self, field, mute):
        real = zeros._coord_drain
        hits = []
        async def finish(conn):
            result = await real(conn)
            assert not result
            hits.append(1)
            s = self.ctl.conn.stat
            if field == 'echo':
                self.ctl.foreign()
            if field == 'small':
                s.position = (math.nextafter(s.position[0], math.inf),) + tuple(s.position[1:])
            if field == 'position':
                s.position = (s.position[0] + 1,) + tuple(s.position[1:])
            if field == 'moving':
                s.inpos, s.current_vel = False, 2.0
            return result
        fn = zeros._coord_read_attempt
        if mute:
            tree = ast.parse(inspect.getsource(fn))
            last = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == '_recheck')
            gates = [n for n in last.body if isinstance(n,ast.If)]
            assert len(gates)==4
            gates[{'moving':0,'echo':2,'position':3,'small':3}[field]].test=ast.Constant(False)
            loc = {}
            exec(compile(ast.fix_missing_locations(tree),'<one guard muted>','exec'),vars(zeros),loc)
            fn = loc[fn.__name__]
        with patch.object(zeros,'_coord_drain',finish), patch.object(zeros,'_coord_read_attempt',fn):
            ok, why = self.read()
        assert hits == [1]
        state=self.cls(need_start([1]))
        print("R886",field,mute,ok,why,state)
        if field=='ok':
            assert ok and state == CONFIRMED
        elif not mute:
            assert (ok,why)==(False,coords.COORD_TXT_CHANGED) and state != CONFIRMED
        elif field=='position':
            assert not ok and why==zeros.COORD_TXT_FULL_UNREADABLE
        else:
            assert ok and state==CONFIRMED
def case(f,m):
    return lambda self: self.check(f,m)
for field in ('ok','echo','position','moving','small'):
    for mute in ([False] if field=='ok' else [False, True]):
        setattr(TestLastLook, 'test_'+field+str(mute), case(field,mute))
```

## Viewer

309 Tests in elf Dateien mit `VITE_ORDERS=6` und einem Vitest-Worker am angefragten Kopf bestanden. Geprüft wurden `viewerTeardown`, `wcsImportOrder`, `checkWiring`, `sweepHoldSeam`, `startDepPayloads`, `partFrame`, `reachEnvelope`, `contactPublisher`, `twpPose`, `toolForm` und `collisionWorker`.

### MT-I410 · Späte Reichweite

Die Probe führt die bisherige und die ausgelagerte Anfragelogik mit einem steuerbaren Worker aus. Der erste Wert der Linien markiert die Herkunft des Ergebnisses. A hat 1, B hat 2, C hat 3. Der Strich bedeutet keine Daten. Jede Folge übernimmt zunächst A und hält die Antwort für B zurück.

| Dritter Aufruf | Anfragen | Vor B | Nach B an beiden Ständen |
|---|---|---|---|
| C wird neu angefragt und beantwortet | ABC | 3 | 3 |
| A kommt aus dem Cache | AB | 1 | 2 |
| Keine Limits mehr | AB | – | 2 |

Der Test beobachtet die an den Netzaufbau übergebenen Daten. Er simuliert weder WebGL noch die Rechenzeit. Für Node 22.24 den JavaScript-Block als `reach.cjs` im temporären Verzeichnis ablegen und dort ausführen. Die beiden Quelldateien lassen sich vom Repository aus mit den folgenden Befehlen bereitstellen.

```sh
git show 718e22f7:lcnc-webui/src/ThreeViewer.vue > "$D/ThreeOld.vue"
git archive 0a855ed5 lcnc-webui/src/viewer/reachController.ts | tar -x -C "$D"
```

```js
const fs = require('node:fs');
const strip = require('node:module').stripTypeScriptTypes;
const read = p => fs.readFileSync(p, 'utf8');
const v = read('ThreeOld.vue');
const start = v.indexOf('let _reachWorker:');
const end = v.indexOf('function _reachDispose(', start);
if (start < 0 || end < start) throw Error('old controller not found');
const old = 'function createReachController({viewerInit, _jointLimitsPlain, _pfMachine, _pv, _reachBuildMeshes, requestRender}) {\n'
  + v.slice(start,end).replace('let _reachRoomOn = false','let _reachRoomOn = true')
  + 'return {_reachRequest, get _reachData(){return _reachData}}; }';
const head = read('lcnc-webui/src/viewer/reachController.ts').replace('export function','function');
for (const [rev,src] of [['718e22f7',old],['0a855ed5',head]]) {
  for (const dst of ['C','A','none']) {
    let worker, live='A', shown=[], pending=[];
    class Worker {
      constructor(){worker=this}
      postMessage(m){pending.push(m)}
    }
    const create = Function('Worker','console',strip(src.replaceAll('import.meta.url','"file:///viewer/"'))
      + '\nreturn createReachController;')(Worker,{info(){}});
    const r = create({
      viewerInit:{get value(){return {model:live}}}, _pv:{toolOffset:[0,0,65]},
      _pfMachine:x=>x, _jointLimitsPlain:()=>live==='none'?null:[[0,250]],
      isOn:()=>true, requestRender(){},
      _reachBuildMeshes:()=>shown.push(r._reachData?.roomLines[0] ?? '-')
    });
    function deliver(i){
      const {id,machine}=pending[i];
      worker.onmessage({data:{id,roomLines:Float32Array.of(machine.model.charCodeAt(0)-64),
        info:{samples:1,corners:1,hullFaces:1,ms:1,notes:[]}}});
    }
    r._reachRequest();deliver(0);live='B';r._reachRequest();
    live=dst;r._reachRequest();if(dst==='C')deliver(2);
    const before=shown.at(-1);
    deliver(1);
    console.log(rev,dst,'posts',pending.map(m=>m.machine.model).join(''),'before',before,'late',shown.at(-1));
  }
}
```
