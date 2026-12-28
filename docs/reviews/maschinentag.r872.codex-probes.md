# R872 · Fachgrenzen und Abhängigkeiten des Schreibwegs · 28. Dezember 2026

Kopf `b56fa14dac18e5b2a22727725924e7c625909ff3`, Basis `f5dfe6df`. Der Nachtrag seit `0307f8a7` umfasst drei Commits in fünf Testdateien, `scripts/gateway_deps.py` und `docs/testing.md`. `git diff --check f5dfe6df..b56fa14d` war sauber. Die Proben liefen in einem separaten Export des Kopfs, die Python-Blöcke jeweils vom Wurzelverzeichnis aus. Die Änderungen für die Gegenproben existierten nur als Zeichenketten im Speicher.

## MT-I388

Dieselben beiden Eingriffe wie [in R871](maschinentag.r871.codex-probes.md). Die Probe vergleicht die Ausgabe von `across` zusätzlich mit den aus `together` einzeln gebildeten Gruppen. Die manipulierten Texte werden kompiliert und statisch gelesen. Die eingefügten Schreibungen werden nie ausgeführt.

| Fall | writers | changers | Kennzahlentest | Fachgrenzentest |
| --- | ---: | ---: | --- | --- |
| Kopf | 2 | 3 | grün | grün |
| `_note_mode_ignored` setzt zusätzlich `_sl_step_ids` | 3 | 4 | grün | rot |
| `_claim_start` ersetzt `_rfl_spindles` und ruft `_rfl_spindle_seen` | 3 | 4 | grün | rot |

Beide Male scheitert genau `test_no_ring_reaches_over_the_border_of_a_subject`. Beim zweiten Eingriff enthält die zusätzliche Gruppe bei `changers` auch `_source_claims` und `_release_start_claims`. Diese beiden fehlen zu Recht bei `writers`. Der neue Test am Kopf deckt zusätzlich den Mitgliedertausch bei gleicher Anzahl und die reine Inhaltsänderung ab.

```python
import sys
sys.path[:0]=["scripts","lcnc-gateway"]
import fake_linuxcnc
fake_linuxcnc.install()
import unittest
from unittest.mock import patch
import test_gateway_move as tests
gd=tests.gd
gs=gd._source()
def decoded(d):
    return sorted((tag, tuple(sorted((n, "" if s=="no subject" else s)
                          for s, names in group.items() for n in names.split())))
                  for tag,group in d.across())
def signature(d):
    return sorted((tag, tuple((n, d.subject(n)) for n in m))
                  for tag in ("writers", "changers")
                  for m in d.together(getattr(d, tag))
                  if len({d.subject(n) for n in m})>1 or any(not d.subject(n) for n in m))
b=gs.sources()
d=gd.Deps(b)
assert decoded(d)==signature(d)
for old,new in [
    ("    _mode_ignored_seq += 1", "    _mode_ignored_seq += 1\n    global _sl_step_ids\n    _sl_step_ids = itertools.count(1)"),
    ("    claim = _StartClaim(what)", "    global _rfl_spindles\n    _rfl_spindles = SpindleBook()\n    _rfl_spindle_seen(gw_link._stat_now())\n    claim = _StartClaim(what)")]:
    assert b["gateway.py"].count(old)==1
    a={**b,"gateway.py":b["gateway.py"].replace(old,new)}
    compile(a["gateway.py"],"gateway.py","exec")
    m=gd.Deps(a)
    assert not m.joined.faults()
    assert d.numbers()==m.numbers() and d.across()!=m.across() and decoded(m)==signature(m)
    assert (len(signature(d)), len(signature(m))) == (5,7)
    with patch.object(gs,"sources",return_value=a):
        res=unittest.TestResult()
        cases=["test_the_knot_only_becomes_smaller","test_no_ring_reaches_over_the_border_of_a_subject"]
        unittest.TestSuite(tests.TestTheGraph(n) for n in cases).run(res)
        assert res.testsRun==2 and not res.errors and len(res.failures)==1
        assert res.failures[0][0]._testMethodName==cases[1]
        print("only red:",cases[1], "extra:", [r for r in m.across() if r not in d.across()])
```

## Nächstes Paket · Welche Namen müssen mitziehen?

Die normale Suche in `Deps.uses` liefert für `_cmd_blocking` allein 109 Namen und 1289 Zeilen, zusammen mit `set_mode` und `_send_jog_stop` 125 und 1542. Beide Teilgraphen sind kreisfrei. Bei allen drei Einstiegspunkten zusammen stimmen die sechs Werte und ihre von aussen ändernden Funktionen mit der Tabelle der Anfrage überein.

Für den mechanischen Umzug ist zusätzlich relevant, was beim Anlegen der Werte in deren Ausdrücken steht. Der erste Versuch mit allen 125 Namen ergibt schon vor der Prüfung der fremden `global`-Anweisungen diese Ablehnung von `gateway_move.move` (`scripts/gateway_move.py:184–202`).

```text
needs what stays in gateway.py: _build_wcs_rotation_patches, _fb_scale, _home_axes, _live_kins_for_parse, _parameter_file_of, _records_an_angle, _sl_status_now, _wcs_angle_shown, get_tool_tbl_path, load_tool_library
```

`_bulk` braucht `_build_wcs_rotation_patches` und `_live_kins_for_parse` in den Lambdas für Rotationskorrekturen und Kinematik (`gateway.py:1142–1160`). Die acht anderen Namen betreffen `_status_runtime` (3304–3343). Beide Objekte erreicht die Bahn bereits über `_begin_run_basis` (5567–5575). Der Befund bleibt auch dann relevant, wenn die sechs in der Anfrage genannten Werte eigene Operationen bekommen.

Zählt man die Namensverweise in den Wertdefinitionen rekursiv mit, erhält man 153 Namen und 1820 Zeilen nach `Deps.lines`. Hinzu kommen die Schreiber `ws_endpoint` für `_fb_scale` und `_forget_the_tool_table` für `_tool_tbl_ini` und `_tool_tbl_path`. Die zwei Kreise in dieser erweiterten Zählung enthalten spät ausgewertete Lambdas. Sie belegen Abhängigkeiten für die Aufteilung, keine Rekursion beim Schreiben. Separat zu prüfen sind die späteren Zuweisungen an die Objekte in Zeilen 3345, 4803–4810 und 5233–5234.

```python
import sys
sys.path[:0]=["scripts","lcnc-gateway"]
import gateway_deps as gd
d=gd.Deps()
lane={"_cmd_blocking","set_mode","_send_jog_stop"}
def reach(roots):
    seen=set()
    todo=list(roots)
    while todo:
        f=todo.pop()
        if f in seen or d.part[f]!="gateway.py": continue
        seen.add(f)
        todo.extend(d.uses[f])
    return seen
def borders(inside):
    return {v:sorted(fns-inside) for v,fns in d.changers.items() if v in inside and fns-inside}
import gateway_move as gm
ins = reach(lane)
for group in [reach({"_cmd_blocking"}),ins]:
    print(len(group), d.lines(group), gd.rings({n:d.uses[n]&group for n in group}))
print("outside changers",borders(ins))
for n in sorted(ins-d.functions):
    other = sorted(a for a in d._uses(d.at[n])-ins if d.part[a]=="gateway.py")
    if other: print(n,other)
gs=gd._source()
b=gs.sources()
try:
    gm.move(b,sorted(ins),"gw_lane.py")
except gm.Refused as e:
    print("move:",e)
def follow(n):
    return {a for a in d._uses(d.at[n]) if d.part[a]=="gateway.py"}
z=ins.copy()
while True:
    more=set().union(*(follow(n) for n in z))-z
    if not more:break
    z.update(more)
print('including value definitions:',len(z),d.lines(z))
print('cycles among references (includes deferred lambdas):',gd.rings({n:follow(n) for n in z}))
print('writers outside',borders(z))
for f in ["_probe_turn_begins","_probe_turn_written","_take_coord_instance","_release_start_claims",
          "_sl_tick","_coord_read_attempt","_sl_write","_sl_start"]:
    print(f,sorted(reach({f})&lane))
```

| Funktionen | Im Aufrufgraphen erreichbare Teile der Bahn |
| --- | --- |
| `_probe_turn_begins`, `_probe_turn_written`, `_take_coord_instance`, `_release_start_claims` | keine |
| `_sl_tick` | `_send_jog_stop`, `_cmd_blocking` |
| `_sl_start`, `_sl_write`, `_coord_read_attempt` | `set_mode`, `_cmd_blocking` |

Der Graph erfasst bei `_coord_inst` die Neuzuweisung. Über die von `_coord_instance()` zurückgegebene Referenz setzen `_coord_path_now` und `_coord_set_capability` zusätzlich `latched` bzw. `cap` (6847–6870). Der erste Weg enthält ein `await` nach dem Holen von `st`. Eine neue Operation muss den gelesenen Datensatz behalten, damit sie nach einem Instanzwechsel keinen späteren Datensatz trifft. Ebenso setzt `_probe_turn_written` über `p` Seriennummer und Zeitpunkt des Antastens (5296–5299).

## Gezielte Tests

Mit dem Python der Gateway-Umgebung und Fake-Bindung im exportierten `lcnc-gateway` bestanden 165 Tests und 174 Untertests in 51,44 s. Der Test mit gefülltem Rohr nutzte seine eigenen Ersatzprozesse.

```sh
python -B -m pytest -p no:cacheprovider -q -o addopts= --tb=short test_gateway_move.py test_gateway_source.py test_stall_logic.py test_stall_observer.py::test_the_observer_stopped_until_the_pipe_is_full test_run_start_wire.py test_session_policy.py
```

Zusätzlich standen vor drei einzeln ausgeführten Tests die Warnung auf `prior` und die Änderungszeit auf `99.5`. Nach jedem Test waren beide Werte wiederhergestellt. Geprüft wurden `TheDeclaredUnit.test_what_is_wrong_with_the_model_reaches_the_banner`, `TestBindOnce.test_another_pid_has_the_work_zeros_read_anew` und `TestBindOnce.test_a_pid_that_is_gone_ends_the_connection`. Kein eigener Gate-, CI- oder Maschinenlauf.
