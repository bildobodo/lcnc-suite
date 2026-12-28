# R865 · Vergleich mit R864 und Gegenproben

Kopf `f153754d181bd42f3d92cfdfd16337e6a0ba09c0`, geprüftes Delta `9ee8c572..f153754d`. In einer temporären Kopie mit der Gateway-Virtualenv, Fake-LinuxCNC und TestClient bestanden 88 Tests und 23 Untertests in 7,84 s. Aus `lcnc-gateway/` ausgeführt.

```sh
python -B -m pytest -p no:cacheprovider -q -o addopts= --tb=short \
  test_ws_fanout.py \
  test_gateway_move.py::TestTheGuardsAfterAMove::test_a_part_owes_the_live_checks_the_gateway_owes \
  test_gateway_move.py::TestTheGraph \
  test_button_gates_b_commit.py::TestWsToolEditsReadTheCurrentWriter \
  test_command_dispatch.py::TestGoToZeroAndJogStopDispatch \
  test_err_gateway.py::TestLossConsequences \
  test_link_ownership.py::SetModeReadsItsOwnLink \
  test_status_cycle.py::TestThePollItself
```

## Isolierte Änderungen

Pro Zeile eine eigene, vor dem Lauf kompilierte Kopie des Kandidaten. Jeweils den genannten Test einzeln mit denselben Optionen ausgeführt. Sämtliche roten Fälle scheiterten an der erwarteten Zusicherung.

| Änderung | Test | Ergebnis |
|---|---|---|
| `gateway.py:8323` ohne `_jogs.none_runs()` | `test_a_mode_there_already_ends_the_jogs_task_cannot_have` | MDI und AUTO rot mit verbliebener Buchung, MANUAL grün |
| `:2701` ohne Weitergabe von `take_words()` | `test_an_episode_notice_reaches_the_message_center` | Rot, nur die LinuxCNC-Meldung erscheint |
| `:17462` Index 0 statt `ci` | `test_the_offsets_read_back_are_the_touched_rows` | Rot, G56 bleibt bei 0/0/0 statt 11/12/13 |
| `:11795` ohne `_tool_library_changed()` | `test_an_edit_tells_the_pages_the_library_changed` | Rot, Version 0 statt 1 |
| `:3908` und `:4136` beide ohne `new_cycle()` | `test_an_abandoned_cycle_leaves_the_next_one_nothing` | Rot, der Folgezyklus behält „coordinates“ |
| Nur `:3908` ausgelassen | derselbe Test | Grün |
| Nur `:4136` ausgelassen | derselbe Test | Grün |
| `ws_fanout.py` vor der Zeitnahme zählen | `test_the_ticks_time_starts_before_its_clients_are_counted` | Rot, 102 statt 100 bei zwei Clients |

## Das Fenster zwischen den beiden Schreibschritten

Der folgende Python-Block läuft aus `lcnc-gateway/`. Ein Test-Dict liest den Zustand am Eintritt in `failed.pop`. Die neue Buchung ist schon vorhanden, der Fehler der vorigen Buchung noch sichtbar. Das prüft die Auswertung an dieser Stelle ohne Annahme über das Scheduling. Es zeigt nicht, wie häufig zwei Threads diese Reihenfolge erreichen.

Bei derselben Lease mit neuer Generation und bei einer anderen Verbindung mit derselben Lease-Nummer liefert das Original jeweils `([2], [])`, der Vergleich nur nach Achse jeweils `([2], [2])`. Nach der Rückkehr aus `book` stimmen beide Fassungen wieder überein.

```python
from pathlib import Path
def observed(Book, second):
    lease, link = ("page", 7), object()
    b = Book()
    first = b.book(2, 0, 2, lease, link)
    b.stop_failed(2)
    assert b.of_lease(lease) == ([2], [2])
    seen = []
    class BeforePop(dict):
        def pop(self, axis, default=None):
            assert self[axis] == first[2:4] != b.rows[axis][2:4]
            seen.append(b.of_lease(second))
            return super().pop(axis, default)
    b.failed = BeforePop(b.failed)
    b.book(2, 0, 2, second, link)
    assert not b.failed and b.of_lease(second) == ([2], [])
    return seen

source = Path("jog_book.py").read_text()
old = "self.failed.get(ax) == row_owner(self.rows.get(ax))"
assert source.count(old) == 1
for second in (("page", 7), ("other", 7)):
    for src in (source, source.replace(old, "ax in self.failed")):
        scope = {}
        exec(compile(src, "jog_book.py", "exec"), scope)
        result = observed(scope["JogBook"], second)
        print(second, "original" if src == source else "mutant", result)
        assert result == [([2], [] if src == source else [2])]
```

## Diagnose und Testauswahl

Die [R864-Probe](maschinentag.r864.codex-probes.md) liest hier je Stand auch die zugehörige Fassung von `ws_fanout.py`. Ein sichtbarer Client kostet beim Zählen 2 ms, ein weiterer sichtbarer Client sendet noch, ein dritter ist verborgen. Beide erwarteten Clients sind bei der Auswertung fertig. Bei 401 ms erscheint die Diagnose an `1ee7842e` und `f153754d`, an `9ee8c572` bleibt sie aus. Diese Zeiten sind vorgegeben.

```python
import ast, subprocess, sys
from unittest.mock import patch
sys.path.insert(0,"lcnc-gateway")
from types import ModuleType, SimpleNamespace
class Clock:
    now = 0.
    def monotonic(self):
        return self.now
class Peer:
    @property
    def hidden(self):
        clock.now += .002
        return False
for rev in ("1ee7842e","9ee8c572","f153754d"):
    w=ModuleType("ws_fanout")
    sys.modules[w.__name__]=w
    exec(subprocess.check_output(["git","show",rev+":lcnc-gateway/ws_fanout.py"],text=True),vars(w))
    src=subprocess.check_output(["git","show",rev+":lcnc-gateway/gateway.py"],text=True)
    tree=ast.parse(src)
    [report]=[f for f in tree.body if getattr(f,"name","")=="_tick_outlier_print"]
    [start]=[n for n in ast.walk(tree) if isinstance(n,ast.Expr) and isinstance(n.value,ast.Call)
             and ast.unparse(n.value.func) in ("_status_tick_stats.update","_ws_fanout.tick_begins")]
    clock=Clock()
    fan=w.WsFanout(set_phase=lambda _:None)
    fan.clients[4]=Peer()
    fan.clients[5]=SimpleNamespace(hidden=True,send_pending=False)
    fan.clients[6]=SimpleNamespace(hidden=False,send_pending=True)
    out=[]
    env=dict(_status_gen=10, _ws_fanout=fan,_status_tick_stats=fan.tick_stats,_clients=fan.clients,
             time=clock,print=lambda text,**kw:out.append(text))
    with patch.object(w,"time",clock):
        exec(compile(ast.Module(body=[report,start],type_ignores=[]),rev,"exec"),env)
        assert fan.tick_stats['expected']==2
        fan.tick_stats['done']=2
        clock.now=.401
        env["_tick_outlier_print"](0,0,0,0,0)
        print(rev,fan.tick_stats["tick_start"],out)
        assert bool(out)==(rev!="9ee8c572")
```

Die Einzelpfade aus R864 ergeben durchgehend `(True, [], ['perf-matrix', 'twp-buttons'])`, das gesamte Paket ab `0c344ca4` enthält zusätzlich `live-twp`. Beide Git-Proben laufen im Wurzelverzeichnis des Kandidaten.

```python
from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,"scripts")
from test_select import selector
def row():
    r=selector.select(Path.cwd(), "0c344ca4", "f153754d", [])
    return r["backend"]["run"],r["unmatched"],sorted(r["live"])
for name in ("gateway", "gw_halview", "session_caches", "jog_book", "err_notes",
             "cycle_parts", "side_read", "start_ask", "coord_basis"):
    with patch.object(selector, "changed_paths", return_value=[("M", "lcnc-gateway/"+name+".py")]):
        print(name, row())
print("joint", row())
```
