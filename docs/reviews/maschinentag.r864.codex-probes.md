# R864 · Nachprüfung der Wächter und der neuen Schreiboperationen

Basis `0c344ca4`, vorangegangenes Review an `1ee7842e`, R2e an `cf821e82`, gemeinsamer Kandidat `9ee8c5721c1c622793f0aef7a9cc76e3bcb136da`. Die Python-Blöcke laufen in separaten Prozessen mit der Gateway-Virtualenv ab Wurzel des Kandidaten. Für die Git-Vergleiche müssen die genannten Objekte lokal vorliegen.

## MT-I383 und Q864-1

Die Einzelprobe ersetzt nur die Pfadliste. Die Vergleichsprobe für das Paket nimmt den echten Diff. Alle Einzelpfade wählen den Backend-Schritt und haben eine Regel. Die Live-Prüfungen verteilen sich wie folgt.

| Pfade, jeweils einzeln | Ergebnis |
|---|---|
| `gateway.py`, `gw_halview.py`, `session_caches.py`, `jog_book.py`, `err_notes.py` | perf-matrix, twp-buttons |
| `cycle_parts.py`, `side_read.py`, `start_ask.py`, `coord_basis.py` | leer |
| `ws_fanout.py`, `status_runtime.py` | perf-matrix |
| `bulk_pipeline.py` | live-twp |
| Paket ab `0c344ca4` | live-twp, perf-matrix, twp-buttons |

```python
from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,"scripts")
from test_select import selector
def row():
    r=selector.select(Path.cwd(), "0c344ca4", "9ee8c572", [])
    return r["backend"]["run"],r["unmatched"],sorted(r["live"])
for name in ("gateway", "gw_halview", "session_caches", "jog_book", "err_notes",
             "cycle_parts", "side_read", "start_ask", "coord_basis", "ws_fanout", "status_runtime", "bulk_pipeline"):
    with patch.object(selector, "changed_paths", return_value=[("M", "lcnc-gateway/"+name+".py")]):
        print(name, row())
print("joint", row())
```

## MT-I384

Die Ausgangsversion besteht. Die vier eingesetzten Wartepunkte lassen sich kompilieren und scheitern jeweils genau einmal an der vorgesehenen Zusicherung. Die alten Einrückungen brechen die Gegenprobe mit `IndentationError` ab. Die Methode `run_guard` zählt diese Fehler nicht mehr als Treffer.

```python
import sys
sys.path.insert(0,"lcnc-gateway")
import test_gateway_move as m
C = m.TestTheGuardsAfterAMove
C.setUpClass()
inst=C("test_a_wait_among_the_publications_arguments_is_found")
inst.setUp()
try:
    guard=inst.GUARDS[9]
    assert not inst.run_guard(*guard, inst.after)
    print("baseline green")
    def checked(case, name, src):
        compile(src["gateway.py"], "gateway.py", "exec")
        found=C.run_guard(inst, case, name, src)
        assert len(found)==1 and "an await here lets" in found[0],found
        print(found[0].splitlines()[-1])
        return found
    inst.run_guard=checked
    inst.test_a_wait_among_the_publications_arguments_is_found()
    old="_t_pub = time.monotonic()"
    for s in ("async with st:", "async for _x in st:"):
        try:
            C.run_guard(inst,*guard,inst.changed(old,s+"\n            pass\n        "+old))
        except AssertionError as exc:
            assert "IndentationError" in str(exc)
            print("bad input rejected",s)
        else:
            raise AssertionError("broken mutant counted")
finally:
    inst.doCleanups()
```

## Grösste Kreise und Wartepunkte

| Stand | Mit Änderungen in Objekten, Namen / Zeilen | Mit global, Namen / Zeilen |
|---|---:|---:|
| `1ee7842e` | 315 / 10'130 | 50 / 2'472 |
| `cf821e82` | 242 / 7'968 | 24 / 389 |
| `9ee8c572` | 26 / 1'590 | 24 / 389 |

Der letzte Aufruf von `writers_ring` je Zählweise zeigt die tatsächlich enthaltenen Namen. Mit Objektänderungen sind darunter `_status_poller`, `_rfl_sequence` und `_skip_flag_unknown`. In der anderen Zählung sind es unter anderem `_link`, `_publish_link` und `_bound_instance`. Der zusätzliche Syntaxvergleich in `gateway.py` liefert für die 200 Bereiche mit Warte- oder Abgabestellen jeweils dieselben 651 Einträge in derselben Reihenfolge pro Bereich. Bei `await` vergleicht er die aufgerufene Funktion, bei den übrigen die Art der Stelle. Er trifft keine Aussage über die Dauer oder das Innere eines Aufrufs.

```python
import sys,subprocess,ast,collections
sys.path[:0]=['scripts','lcnc-gateway']
import gateway_deps as gd,gateway_source as gs
def source(rev):
    return {n:subprocess.check_output(["git","show",f"{rev}:lcnc-gateway/{n}"],text=True) for n in gs.sources()}
def suspension(text):
    class Walk(ast.NodeVisitor):
        def __init__(self):
            self.names=[]
            self.events=collections.defaultdict(list)
        def nested(self,n):
            self.names.append(n.name)
            self.generic_visit(n)
            self.names.pop()
        visit_AsyncFunctionDef=visit_FunctionDef=visit_ClassDef=nested
        def visit(self,n):
            if isinstance(n,(ast.Await,ast.Yield,ast.YieldFrom,ast.AsyncFor,ast.AsyncWith)) or (isinstance(n,ast.comprehension) and n.is_async):
                if isinstance(n,ast.Await):
                    what=ast.unparse(n.value.func if isinstance(n.value,ast.Call) else n.value)
                else:
                    what=type(n).__name__
                self.events['.'.join(self.names)].append(what)
            super().visit(n)
    v=Walk()
    v.visit(ast.parse(text))
    return v.events
for rev in ("1ee7842e","cf821e82","9ee8c572"):
    files=source(rev)
    d=gd.Deps(files)
    print(rev,d.numbers(),d.joined.faults())
    e=suspension(files["gateway.py"])
    if rev=="1ee7842e":
        e0=e
    print(len(e),sum(map(len,e.values())),[(k,e0.get(k),e.get(k)) for k in e.keys()|e0.keys() if e0.get(k)!=e.get(k)])
print("global",d.writers_ring())
print("whole",d.writers_ring(by_what=d.changers))
```

## Jog-Buch und Meldungen

10'000 Schritte mit zwei Verbindungen, drei Leases, sechs Achsen, Erneuerung, Stoppfehler, Ende und vollständigem Leeren. Parallel laufen die zwei Meldungsarten und die fehlgeschlagenen Verbraucher durch dieselbe Folge. Nach jedem Schritt stimmt der Zustand mit der direkten Fortschreibung überein. Die Probe läuft sequenziell.

```python
import sys
sys.path.insert(0,"lcnc-gateway")
from random import Random
from itertools import count
from jog_book import JogBook, row_link, row_owner
from err_notes import MessageNotes
from collections import deque

rnd=Random(864)
book, notes = JogBook(), MessageNotes()
leases=[("A",7),("B",7),("A",8)]
links=[object(),object()]
rows, failed, versions={}, {}, count(1)
words, faults=deque(maxlen=50), []
for n in range(10000):
    ax=rnd.randrange(6)
    op=rnd.randrange(20)
    if op<9:
        jf,arg,key,link=rnd.randrange(2),rnd.randrange(6),rnd.choice(leases+[None]),rnd.choice(links)
        rows[ax]=(jf,arg,key,next(versions),link)
        failed.pop(ax,None)
        row=book.book(ax,jf,arg,key,link)
        assert row is book.rows[ax] and row_link(row) is link
        assert row_owner(row)==((key,rows[ax][3]) if key else None)
    elif op<14:
        if ax in rows and rows[ax][2] is not None:
            failed[ax]=rows[ax][2:4]
        book.stop_failed(ax)
    elif op<19:
        rows.pop(ax,None)
        failed.pop(ax,None)
        book.ended(ax)
    else:
        rows.clear()
        failed.clear()
        book.none_runs()
    assert (book.rows,book.failed)==(rows,failed)
    assert book.leases()=={v[2] for v in rows.values() if v[2]}
    for key in leases:
        owned=sorted(i for i,v in rows.items() if v[2]==key)
        assert book.of_lease(key)==(owned,[i for i in owned if failed.get(i)==rows[i][2:4]])
    if op<17:
        words.append((11 if ax%2 else 13, str(n)))
        (notes.error if ax%2 else notes.message)(str(n))
        faults.append(str(ax))
        notes.consumer_failed(str(ax))
    elif op==17:
        assert notes.take_words()==list(words)
        words.clear()
    elif op==18:
        assert notes.failures()==sorted(set(faults))
        faults.clear()
    else:
        notes.new_cycle()
        faults.clear()
    assert words==notes.words and faults==notes.failed
print("10000 OK")
```

## Zeitgrenze der Diagnose

Die Probe verwendet die jeweilige Originalanweisung zum Beginn eines Takts und die zugehörige Funktion `_tick_outlier_print`. Die Zeit bis zum Abschluss der Clientzählung ist absichtlich auf 2 ms gesetzt. Das ist eine Grenzprobe mit vorgegebener Zeit, keine Lastmessung. Bei einer vollständigen Sendung, 1 ms Sendedauer und Auswertung bei 401 ms ergibt sich Folgendes.

| Stand | Beginn | Differenz | Ausgabe |
|---|---:|---:|---|
| `1ee7842e` | 0 ms | 401 ms | [STATUS] … wall_ms=401 |
| `9ee8c572` | 2 ms | 399 ms | keine |

```python
import ast, subprocess, sys
from unittest.mock import patch
sys.path.insert(0,"lcnc-gateway")
import ws_fanout as w
class Clock:
    now = 0.
    def monotonic(self):
        return self.now
class Peer:
    @property
    def hidden(self):
        clock.now += .002
        return False
for rev in ("1ee7842e","9ee8c572"):
    src=subprocess.check_output(["git","show",rev+":lcnc-gateway/gateway.py"],text=True)
    tree=ast.parse(src)
    [report]=[f for f in tree.body if getattr(f,"name","")=="_tick_outlier_print"]
    [start]=[n for n in ast.walk(tree) if isinstance(n,ast.Expr) and isinstance(n.value,ast.Call)
             and ast.unparse(n.value.func) in ("_status_tick_stats.update","_ws_fanout.tick_begins")]
    clock=Clock()
    fan=w.WsFanout(set_phase=lambda _:None)
    fan.join(4,Peer())
    out=[]
    env=dict(_status_gen=10, _ws_fanout=fan,_status_tick_stats=fan.tick_stats,_clients=fan.clients,
             time=clock,print=lambda text,**kw:out.append(text))
    with patch.object(w,"time",clock):
        exec(compile(ast.Module(body=[report,start],type_ignores=[]),rev,"exec"),env)
        fan.tick_sent(10, 1., 1., 256, False)
        clock.now=.401
        env["_tick_outlier_print"](0,0,0,0,0)
        print(rev,fan.tick_stats["tick_start"],out)
```

## Gezielte Tests

Im temporären Export von `9ee8c572` mit Fake-LinuxCNC und TestClient liefen 1'138 Tests und 1'262 Untertests in 234,49 s erfolgreich. Die Sandbox blockierte beim ersten Versuch `send` auf dem lokalen Socketpaar von asyncio (EPERM). Der ausgewertete Lauf fand deshalb ausserhalb der Sandbox statt. Kein Maschinenzugriff. Aus `lcnc-gateway/` mit Python 3.13.5 und pytest 9.0.3 ausgeführt.

```sh
python -B -m pytest -p no:cacheprovider -q -o addopts= -o faulthandler_timeout=25 --tb=short \
  test_gateway_move.py \
  test_session_caches.py \
  test_console_guard.py::NothingUnderTheLinkLockWrites \
  test_bulk_pipeline.py \
  test_err_notes.py \
  test_err_gateway.py \
  test_jog_book.py \
  test_jog_lease_gateway.py \
  test_jog_admission.py \
  test_stop_lane.py \
  test_stop_order.py \
  test_cal_gateway.py \
  test_status_cycle.py \
  test_status_runtime.py \
  test_ws_fanout.py \
  test_quiet_send.py \
  test_trip_basis.py \
  test_link_ownership.py \
  test_wcs_records_gateway.py \
  test_calc_lifetime_gateway.py \
  test_tool_refresh.py \
  test_tool_table_watch.py \
  test_tool_load_gateway.py \
  test_button_gates_e.py \
  test_sl_gateway.py \
  test_write_right.py::TestTheSourceKeepsTheLists
```

Im Trace der Testserie erschienen Warnungen `status.loop_exception` mit `is bound to a different event loop`. Die Vergleichsprobe in zwei separaten Exporten mit `test_jog_lease_gateway.py::TestTheClientsLeasesEnd` ergibt vier bestandene Tests je Stand. In `runlogs/trace.ndjson` trat die Meldung bei diesem Lauf dreimal an `0c344ca4` und zweimal an `9ee8c572` auf. Das Phänomen ist also schon an der Basis zu sehen. Die Anzahl hängt vom Ablauf ab. Eine Aussage über mehrere reale Serverprozesse folgt daraus nicht.
