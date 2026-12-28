# R871 · Gegenproben zu R4b und R4c · 28. Dezember 2026

Verglichen wurden `f5dfe6df..0307f8a7e524bcef3976666477151aa77c3819d7`. Für die Tests und die beiden Laufzeitproben diente ein separater Export des Kopfs mit der Python-Umgebung des Gateways und der Fake-Bindung. Keine Änderung am Produktbaum, kein Maschinenzugriff. Der Quellvergleich braucht die Git-Historie.

## MT-I388 · Zwei unabhängige Änderungen, jeweils beide Wächter grün

Aus dem Exportverzeichnis mit dem Python des Gateways. Beide Varianten gehen vom unveränderten Kopf aus. Nur der Quelltext für die Analyse wird ersetzt. Die eingefügten Schreibungen laufen nie. Die Probe kompiliert den Text und ruft die beiden echten Tests aus `TestTheGraph` auf.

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
def crossing(d, by):
    return {tuple(g) for g in d.together(by) if len({d.subject(n) for n in g})>1}
def signature(d):
    return sorted((tag, tuple((n, d.subject(n)) for n in m))
                  for tag in ("writers", "changers")
                  for m in d.together(getattr(d, tag))
                  if len({d.subject(n) for n in m})>1 or any(not d.subject(n) for n in m))
b=gs.sources()
d=gd.Deps(b)
for old,new in [
    ("    _mode_ignored_seq += 1", "    _mode_ignored_seq += 1\n    global _sl_step_ids\n    _sl_step_ids = itertools.count(1)"),
    ("    claim = _StartClaim(what)", "    global _rfl_spindles\n    _rfl_spindles = SpindleBook()\n    _rfl_spindle_seen(gw_link._stat_now())\n    claim = _StartClaim(what)")]:
    assert b["gateway.py"].count(old)==1
    a={**b,"gateway.py":b["gateway.py"].replace(old,new)}
    compile(a["gateway.py"],"gateway.py","exec")
    m=gd.Deps(a)
    assert not m.joined.faults()
    assert d.numbers()==m.numbers() and d.across()==m.across()
    assert (len(signature(d)), len(signature(m))) == (5,7)
    with patch.object(gs,"sources",return_value=a):
        res=unittest.TestResult()
        cases=["test_the_knot_only_becomes_smaller","test_no_ring_reaches_over_the_border_of_a_subject"]
        unittest.TestSuite(tests.TestTheGraph(n) for n in cases).run(res)
        assert res.testsRun==2 and res.wasSuccessful(), (res.errors,res.failures)
        print("green",res.testsRun)
    for tag in ("writers","changers"):
        before=crossing(d,getattr(d,tag))
        after=crossing(m,getattr(m,tag))
        print(tag,len(before),len(after), after-before)
```

| Änderung in gateway.py | Zusätzliche Gruppe bei writers | Zusätzliche Gruppe bei changers |
| --- | --- | --- |
| `_note_mode_ignored` (18421) | `_mode_ignored_seq`, `_note_mode_ignored`, `_sl_step_ids` | dieselben drei Namen |
| `_claim_start` (4789) | `_claim_start`, `_rfl_spindle_judge`, `_rfl_spindle_seen`, `_rfl_spindles` | dieselben vier, dazu `_release_start_claims` und `_source_claims` |

Beide Male ergab die Probe `green 2`, `writers 2 3`, `changers 3 4`. Der erste Fall verbindet zwei Werte durch einen Schreiber. Der zweite fügt einen kleinen Kreis bei Lauf ab Zeile und Start hinzu. `together` findet beide. Die vier Texte von `across()` und sämtliche Kennzahlen bleiben gleich. Die Vergleichsfunktion `signature` erfasst dagegen für jede Variante sieben statt fünf Gruppen mit ihrer Zählung und den jeweiligen Namen. So bleibt auch der Unterschied zwischen einer neuen Gruppe und einer Änderung an einer bestehenden Gruppe sichtbar.

## Stand, Maschine und Instanz

Aus dem Kandidaten mit Git-Historie. Für jeden Einzelvergleich enthält die Schichtenliste nur die damals vorhandenen Module. Der Vergleich betrachtet die von `Joined` zusammengeführten Definitionen getrennt von den Importen. Der Aufruf von `proof` hier prüft die Quellen ohne Testdateien.

```python
import sys,ast,collections
sys.path[:0]=['scripts','lcnc-gateway']
import gateway_move as gm, gateway_deps as gd
gs=gd._source()
def defs(files):
    d=collections.defaultdict(list)
    for s in gs.Joined(files).tree.body:
        if not isinstance(s,(ast.Import,ast.ImportFrom)):
            for name in gs.bound(s):
                d[name].append(ast.dump(s))
    return d
order = gs.LAYERS
for x,y in [('69203d5e','3de48f23'),('cfa9429f','111c80cb'),('211c54d3','ef1b625f'),('f5dfe6df','0307f8a7')]:
    b,a=gm.at_commit(x),gm.at_commit(y)
    gs.LAYERS=tuple(n for n in order if n in a)
    left, right=defs(b),defs(a)
    print(y,"gone",sorted(set(left)-set(right)),"new",sorted(set(right)-set(left)), "changed",sorted(k for k in left.keys() & right.keys() if left[k]!=right[k]),flush=True)
    if y!='0307f8a7':
        p=gm.proof(b,a,{})
        print(y,collections.Counter(u.split(':')[0] for u in p),[u[:123] for u in p if not u.startswith("import order")],flush=True)
```

| Schritt | Geänderte, fehlende oder neue Definitionen | Hinweise von proof |
| --- | --- | --- |
| `69203d5e..3de48f23` | keine | 23 zur Importreihenfolge, 12 zum selben Aufruf von `_hal_bridge.tell` |
| `cfa9429f..111c80cb` | keine | 12 zur Importreihenfolge, `BASE_DIR` mit `__file__`, zwei Zeitmessungen |
| `211c54d3..ef1b625f` | keine | 4 zur Importreihenfolge |

Über die gesamte Strecke entfiel keine Definition. Hinzu kamen `_InstanceTells`, `_instance_told`, `_instance_tells`, `_tells_of_the_instance` und `_forget_the_tool_table`. Geändert sind `_hal_bridge`, `_live_policy_state`, `_quiet_step`, `_request_process_shutdown`, `_status_poller`, `_try_connect_lcnc`, `check_lcnc_instance` und `safe_get`.

Bei `gateway.py:1191` speichert die Brücke die Empfänger. Die späte Namensauflösung in den Lambdas ist hier beabsichtigt. Die Übergabe an Link und Instanz in Zeilen 3381–3384 liegt vor dem ersten Verbindungsversuch. Der Pfad der Werkzeugtabelle wird über `let_go` bei PID-Wechsel oder fehlender PID trotz bestehender Verbindung vergessen (`gw_instance.py:390–400`). Die bei jedem Linkwechsel verworfenen Werte sind davon getrennt.

## VM-I14 · Reihenfolge am Prozessende

Aus `lcnc-gateway` im Export. Die Probe ersetzt den Fristaufruf durch einen Schreiber für Reihenfolge, Sperrzustand und Endmerkmal. Die Module für Signale und Prozesszugriffe werden in `gw_instance` ersetzt. Der HAL-Abbau wirft absichtlich.

```python
from unittest.mock import patch
from types import SimpleNamespace as NS
from contextlib import ExitStack
import fake_linuxcnc
fake_linuxcnc.install()
import gateway as g, gw_instance as i, gw_link as l, gw_state as s
assert i._instance_told.source() is g._message_source
assert i._instance_told.launcher() is g._launcher_bind
assert i._hal_disconnect.__self__ is s._hal_bridge
assert s._hal_bridge._on_rejected is g._on_helper_rejected
for case in ("instance", "alone", "stale", "unregistered"):
    seq=[]
    with ExitStack() as st:
        def swap(obj, k, v):
            st.enter_context(patch.object(obj,k,v))
        def deadline():
            seq.append(("arm",l._link_lock.locked(),l._instance_ended))
            return True
        def let_go():
            seq.append("HAL")
            raise OSError("injected")
        swap(l,"_link",None)
        swap(l,"_instance_ended",False)
        swap(i,"_shutdown_requested",False)
        swap(i,"_arm_shutdown_deadline",deadline)
        swap(i,"_hal_disconnect",let_go)
        swap(i,"_trace",NS(emit=lambda t,**k:seq.append(t),emit_exc=lambda t,*a,**k:seq.append(t),
                           console=lambda t:seq.append("console")))
        swap(g,"_trace",i._trace)
        swap(i,"linuxcnc",NS(__lcnc_fake__=False))
        swap(i,"_ALLOW_REBIND",False)
        swap(i,"os",NS(getppid=lambda:42, kill=lambda p,sig:seq.append(("launcher",p))))
        swap(i,"signal",NS(SIGTERM=15, raise_signal=lambda sig:seq.append("self")))
        swap(g,"_launcher_bind",{"mode":"launcher","launcher_pid":42})
        if case=="instance":
            i._on_instance_ended("fake")
            i._on_instance_ended("again")
            assert seq[0]==("arm",True,True) and seq.count("HAL")==1
            assert seq.count(("launcher",42))==1 and l._instance_ended
        elif case=="stale":
            s._hal_bridge._on_rejected("reader","stale_instance")
            assert seq[0][0]=="arm" and seq[-1]==("launcher",42)
        else:
            if case=="unregistered":
                swap(i,"_instance_told", None)
                swap(i,"_nml_connectable",lambda:1/0)
                try:
                    i.try_connect_lcnc()
                except RuntimeError as e:
                    assert "not told" in str(e)
                else:
                    raise AssertionError
            else:
                swap(g,"_launcher_bind",{"mode":"standalone"})
            i._request_process_shutdown(case)
            i._request_process_shutdown("again")
            assert seq[0][0]=="arm" and seq.count("self")==1
        print(case,seq)
```

```text
instance [('arm', True, True), 'session.instance_ended', 'HAL', 'session.hal_disconnect_failed', ('arm', False, True), 'session.shutdown_requested', 'console', ('launcher', 42), 'console']
alone [('arm', False, False), 'session.shutdown_requested', 'console', 'console', 'self']
stale [('arm', False, False), 'session.helper_rejected', ('arm', False, False), 'session.shutdown_requested', 'console', ('launcher', 42)]
unregistered [('arm', False, False), 'session.shutdown_requested', 'console', 'console', 'self']
```

`arm` zählt Aufrufe der idempotenten Fristfunktion. Beim Instanzende ist die Sperre beim ersten Aufruf gehalten und das Ende bereits markiert. Die Wiederholung löst weder einen zweiten HAL-Abbau noch ein zweites Signal aus. Ohne Anmeldung scheitert der Verbindungsversuch vor der NML-Prüfung. Die Abschaltung erreicht weiterhin das eigene Signal.

## Testauswahl

Aus `lcnc-gateway` im Export. Der erste Versuch lief in der Sandbox ins Zeitlimit. Dort war schon `socketpair.send` mit `EPERM` gesperrt. Die Wiederholung ausserhalb der Sandbox mit Fake-Bindung bestand mit 448 Tests und 1070 Untertests in 204,60 s.

```sh
timeout 250s python -B -m pytest -p no:cacheprovider -q -o addopts= --tb=short test_gateway_move.py test_gateway_source.py test_estop_receipt.py test_stop_order.py test_stop_lane.py test_status_age.py test_run_start_wire.py test_session_policy.py test_link_ownership.py test_hal_bridge.py test_console_guard.py::TheDeadlineComesBeforeAnyDiagnostic test_console_guard.py::EveryEndArmsTheDeadlineBeforeItsFirstRecord test_console_guard.py::NothingUnderTheLinkLockWrites test_console_guard.py::ADeadlineThatCannotBeArmedEndsAtOnce test_console_guard.py::ABlockedDiagnosticCannotOutliveTheDeadline test_write_right.py::TestTheSourceKeepsTheLists test_status_one_link.py test_link_facts.py test_quiet_send.py
```

Separat bestanden die Fälle `test_the_stricter_of_the_two_says_whether_the_machine_is_on` und `test_the_observer_stopped_until_the_pipe_is_full` (zwei Tests und drei Untertests) sowie `test_extra_pins.py::TestTheBridgeKnowsWhoItIsFor` (ein Test). `git diff --check f5dfe6df..0307f8a7` war sauber. Kein eigenes Merge-Gate, keine CI- oder LinuxCNC-Läufe.
