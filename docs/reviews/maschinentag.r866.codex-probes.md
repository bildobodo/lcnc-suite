# R866 · Umzüge, Typangaben und Wechsel der Verbindung

Geprüft an `9b2e76cfa107f3999827d9e7b92f9fb674f28fe1` ab `f153754d`. Die Python-Blöcke zu `gateway_move` jeweils einzeln im Wurzelverzeichnis des Kandidaten ausführen. Alle Varianten leben nur im Speicher.

## MT-I385 · Werte innerhalb von Typangaben

Wie in `TestASmallMove` ist hier nur `gw_core.py` als ausgelagerter Teil angemeldet. Die erste Spalte ist die ursprüngliche Annotation, die zweite das Ergebnis von `move`. `get_type_hints` wertet die beiden Fassungen aus.

```python
import sys,types,typing
sys.path.insert(0,"scripts")
import gateway_move as gm
gs=gm.gd._source()
gs.LAYERS=("gw_core.py",)
def load(files):
    core=types.ModuleType("gw_core")
    sys.modules["gw_core"]=core
    exec(files.get("gw_core.py",""),vars(core))
    m={}
    exec(files["gateway.py"],m)
    return typing.get_type_hints(m["ask"],include_extras=True)["x"]
for expr in ('Literal["Link"]','Annotated[int, "Link"]','Optional["Link"]','"Optional[Link]"'):
    before={"gateway.py": f'from typing import Literal, Annotated, Optional\nclass Link:\n    pass\n\ndef ask(x: {expr}):\n    pass\n'}
    after=gm.move(before,["Link"],"gw_core.py")
    print(expr,after["gateway.py"].split("def ask")[1].splitlines()[0], gm.proof(before,after,{}), load(before), load(after))
```

| Eingabe | Ausgabe | Befund von `proof` |
|---|---|---|
| `Literal["Link"]` | `Literal[gw_core.Link]` | `[]` trotz Wechsel von Text zu Klassenobjekt |
| `Annotated[int, "Link"]` | `Annotated[int, gw_core.Link]` | `[]` trotz geänderter Metadaten |
| `Optional["Link"]` | `Optional[gw_core.Link]` | `[]` wie erwartet |
| `"Optional[Link]"` | `Optional[gw_core.Link]` | `[]` wie erwartet |

### Kontrolle an den echten Umzügen

```python
import sys
sys.path[:0]=["scripts","lcnc-gateway"]
import gateway_move as gm, gateway_deps as gd
gs=gd._source()
for old,new in (("9d207fb8","af3ec753"),("42496036","0d8a0e14")):
    b,a=gm.at_commit(old),gm.at_commit(new)
    gs.LAYERS=tuple(n for n in ("gw_halview.py","gw_link.py","gw_facts.py") if n in a)
    p=gm.proof(b,a,{})
    print(old,new,len(p),{s.split(":")[0] for s in p})
    if new=="0d8a0e14":
        for t in ('"-1"', '-2'):
            other={**a,"gateway.py":a["gateway.py"].replace('Dict[str, Literal[-1, 1]]',f'Dict[str, Literal[{t}, 1]]')}
            assert other!=a
            print(t, [f for f in gm.proof(b,other,{}) if f not in p])
d=gd.Deps()
print(d.numbers())
for g in (d.writers,d.changers):
    print(d.writers_ring(by_what=g))
for n,targets in d.edges().items():
    for k,v in targets.items(): print(n,"->",k,len(v))
```

Für R3 erscheinen 13 Hinweise zu Importreihenfolge und Namen in Zeichenketten, für R4a acht zur Importreihenfolge. Die Änderung von `-1` auf `"-1"` in `gateway.py:12183` fügt keinen Befund hinzu. Für `-2` kommt wie erwartet `changed: _SPINDLE_DIRECTIONS` hinzu. Beide Zählungen liefern denselben Flächenscan mit 22 Namen und 139 Zeilen. Die statischen Kanten führen von `gateway` zu `gw_facts` (38), `gw_halview` (3) und `gw_link` (25) sowie von `gw_facts` zu `gw_link` (11).

## MT-I386 · Die Funktion zieht mit einer zitierten Typangabe um

```python
import sys, typing
sys.path[:0] = ["scripts","lcnc-gateway"]
import gateway_move as gm
gs = gm.gd._source()
b = gm.at_commit("9b2e76cf")
gs.LAYERS = (*gs.LAYERS, "gw_core.py")
a = gm.move(b, ["_handler_end"], "gw_core.py")
print(a["gw_core.py"])
print(gm.proof(b,a,{}))
v = {}
exec(a["gw_core.py"],v)
try:
    print(typing.get_type_hints(v["_handler_end"]))
except NameError as e:
    print(type(e).__name__,e)
```

Der erzeugte Teil beginnt direkt mit `def _handler_end(task: "asyncio.Task[Any]") -> str:`. Es fehlen die Importe von `asyncio` und `Any`. `proof` meldet `[]`, die Typauflösung endet mit `NameError: name 'asyncio' is not defined`. Dieselbe Probe mit der Fassung von `scripts/gateway_move.py` aus `f153754d` auf diesem Quelltext erzeugt ebenfalls die Funktion ohne Importe und meldet `[]`. Der Fehler ist somit älter als die neue Normalisierung.

Der kleine Fall `def ask(x: "list[Link]")` mit `class Link` im Ausgangsmodul zeigt das Gegenstück für lokale Abhängigkeiten. Beim Verschieben allein von `ask` meldet `proof` ebenfalls `[]` und die Auflösung scheitert an `Link`. Ohne Anführungszeichen verweigert `move` den Umzug mit `needs what stays in gateway.py: Link`.

## Abgrenzung am tatsächlich vorliegenden Code

Vergleich nach Zusammenführen der Teile, ohne `_plain`. Die 17 Unterschiede in R3 betreffen ausschliesslich die Anführungszeichen um `Link` und `_WriteIni`. In R4a sind es null. Dieser Vergleich umfasst die benannten Definitionen, der oben stehende Nachweis zusätzlich die Importreihenfolge.

```python
import sys, ast, collections, difflib
sys.path[:0]=['scripts','lcnc-gateway']
import gateway_move as gm
gs=gm.gd._source()
def defs(version):
    d = collections.defaultdict(list)
    for s in gs.Joined(gm.at_commit(version)).tree.body:
        if not isinstance(s,(ast.Import,ast.ImportFrom)):
            for name in gs.bound(s):
                d[name].append(ast.unparse(s))
    return dict(d)
for x,y in [("9d207fb8","af3ec753"),("42496036","0d8a0e14")]:
    b,a=defs(x),defs(y)
    assert a.keys()==b.keys()
    delta={n for n in a if a[n]!=b[n]}
    print(y,len(delta),sorted(delta))
    for n in sorted(delta):
        for t in difflib.ndiff(b[n][0].splitlines(),a[n][0].splitlines()):
            if t.startswith('- ') or t.startswith('+ '):print(t[:115])
```

In einem eigenen Python-Prozess aus `lcnc-gateway/` mit Fake-Bindung ergab die folgende Stichprobe der auswertbaren Typangaben keine Ausnahme. Gezählt sind 40 Objekte in `gw_link`, 50 in `gw_facts` und 743 in `gateway`.

```python
import fake_linuxcnc
fake_linuxcnc.install()
import gateway, gw_link, gw_facts
import typing, inspect
for m in (gw_link, gw_facts, gateway):
    n = 0
    def check(item, name):
        global n
        if not getattr(item, '__annotations__', None):
            return
        n += 1
        try:
            typing.get_type_hints(item,include_extras=True)
        except Exception as e:
            print(m.__name__, name, type(e).__name__, str(e)[:80])
    check(m,m.__name__)
    for name,v in list(vars(m).items()):
        if not (inspect.isfunction(v) or inspect.isclass(v)) or v.__module__ != m.__name__:
            continue
        check(v,name)
        if inspect.isclass(v):
            for k,child in vars(v).items():
                if isinstance(child,property):
                    child=child.fget
                if inspect.isfunction(child):
                    check(child,name+'.'+k)
    print(m.__name__,n)
```

## A und B mit gleicher INI, Instanzende während des Aufbaus von C

Im temporären Export mit der Gateway-Virtualenv unter `lcnc-gateway/` bestanden. A und B benutzen dieselbe Datei. Die neun späten Einträge sowie die WCS-Übernahme von A werden abgewiesen. C hält vor der Veröffentlichung beim Lesen der Achszuordnung an. Die Abschaltfrist wird unter der Sperre noch mit B gesetzt, danach kommt C nicht mehr zum Zug. Die Abschaltung und HAL sind in der Probe ersetzt.

```python
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()
import link_fixture
import gateway as g
import gw_link as l
import gw_facts as f

def test_same_ini_two_owners():
    def stat():
        s = linuxcnc.stat()
        s.ini_filename, s.axis_mask, s.joints = "/same/m.ini", 15, 4
        return s
    c = f._session
    assert l._on_link_change == (c.clear, g._forget_the_program_folder, g._status_runtime.invalidate_var_file_path)
    maps = [{"name": "A"}, {"name": "B"}]
    refused = []
    def note(event, **kw):
        if event == "lcnc.cache_store_refused":
            refused.append((kw["cache"], kw["seq"]))
    held = (c.prov, c.viewer_init, c.prov_rows_ensured)
    vals = {str(i):0.0 for i in g.wcs_prov_params(1).values()}
    with patch.object(f,"_read_joint_map",side_effect=maps), patch.object(g._trace,"emit",note):
        a = link_fixture.publish(stat())
        assert g._wcs_records_adopt(a,[1],vals) == {1:{}}
        assert l._owned_store("viewer_init", a, lambda:c.keep_viewer_init(("key",), {"A":1}))
        assert l._owned_store("wcs_record_rows", a, lambda:c.rows_are_there("/same/m.var"))
        assert g._wcs_angle_shown(1)
        with l._pinned_link():
            b = link_fixture.publish(stat())
            assert b is not None and b.seq == a.seq + 1 and b.status.ini_filename == a.status.ini_filename
            assert l.current_link() is None and f._axis_joint_kept(a) is None
            assert not g._wcs_angle_shown(1) and held == ({},{},set())
            assert all(x is y for x,y in zip(held,(c.prov,c.viewer_init,c.prov_rows_ensured)))
            assert g._wcs_records_adopt(a,[1],vals) is None
            for k in sorted(c.ONE):
                assert not f._keep(k, a, "late")
            assert c.prov == {} and f._axis_joint_kept(b) is maps[1]
        assert refused == [(k,a.seq) for k in ["wcs_provenance", *sorted(c.ONE)]]
        assert l.current_link() is b and g._wcs_records_adopt(b,[1],vals) == {1:{}}
        assert g._wcs_records_adopt(a,[1],{}) is None and c.prov == {1:{}}

    started, release = Event(), Event()
    def delayed(*args):
        assert not l._link_lock.locked()
        started.set()
        assert release.wait(3)
        return {"name":"C"}
    calls = []
    with patch.object(f,"_read_joint_map",delayed), patch.object(g,"_arm_shutdown_deadline",lambda:calls.append((l._link_lock.locked(),l._link is b))), \
         patch.object(g,"_hal_disconnect"), patch.object(g,"_request_process_shutdown"), patch.object(l,"_instance_ended",False), \
         ThreadPoolExecutor(1) as pool:
        pending = pool.submit(link_fixture.publish,stat())
        try:
            assert started.wait(3)
            g._on_instance_ended("R866 fake")
        finally:
            release.set()
        assert pending.result(timeout=3) is None
        assert calls == [(True,True)] and l.current_link() is None
        assert all(getattr(c,k) is None for k in c.ONE) and held == ({},{},set())
        assert not f._keep("ini_config",b,{"late":1})


test_same_ini_two_owners()
```

## Testauswahl

417 Tests und 901 Untertests in 95,20 s bestanden. In der temporären Kopie des Kandidaten unter `lcnc-gateway/` mit der Gateway-Virtualenv ausgeführt.

```sh
timeout 245s python -B -m pytest -p no:cacheprovider -q -o addopts= --tb=short \
  test_link_facts.py \
  test_link_ownership.py \
  test_session_caches.py \
  test_gateway_source.py \
  test_gateway_move.py \
  test_console_guard.py::NothingUnderTheLinkLockWrites \
  test_console_guard.py::EveryEndArmsTheDeadlineBeforeItsFirstRecord \
  test_status_one_link.py \
  test_status_cycle.py \
  test_jog_book.py \
  test_no_stop_waits.py \
  test_stop_order.py \
  test_stop_lane.py \
  test_err_notes.py \
  test_rfl_guard.py \
  test_write_right.py::TestTheSourceKeepsTheLists
```

`git diff --check f153754d..9b2e76cf` war sauber. Keine eigene Vollsuite, kein Gate, kein Maschinen-, Nativ- oder Lastlauf. CI nicht geprüft.
