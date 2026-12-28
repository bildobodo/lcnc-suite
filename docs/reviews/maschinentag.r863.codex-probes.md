# R863 · Nachprüfung des Umzugsnachweises und der Verbindungsdaten

Kandidat `1ee7842ef4652f7cd9192642765c0eb30dc944b0`, Basis `0c344ca4`. Die Nachprüfung beginnt am Stand von R862, `dfce703d`. Die Korrekturen reichen bis `376c224e`. Die nachfolgenden Änderungen bilden R2d.

## Unveränderter Kopf

Im temporären Export mit der Gateway-Virtualenv, Fake-LinuxCNC und dem Test-WebSocket bestanden 442 Tests und 396 Untertests in 63,08 s. Drei Deprecation-Warnungen von websockets und uvicorn. Kein Zugriff auf Maschine oder LAN-Sim. Aus `lcnc-gateway/` ausgeführt.

```sh
python -B -m pytest -p no:cacheprovider -q -o addopts= --tb=short \
  test_session_caches.py \
  test_gateway_source.py \
  test_gateway_move.py \
  test_console_guard.py::NothingUnderTheLinkLockWrites \
  test_link_ownership.py \
  test_trip_basis.py \
  test_tool_load_gateway.py::TestTheVocabulary \
  test_status_cycle.py \
  test_halshow_topology.py \
  test_admission_fields.py \
  test_wcs_records_gateway.py \
  test_write_right.py::TestTheSourceKeepsTheLists
```

### Wiederholung der [R862-Gegenproben](maschinentag.r862.codex-probes.md)

| Befund | Ergebnis mit den neuen Werkzeugen |
|---|---|
| MT-I378 | HAL- und Jog-Umzug ohne Beanstandung. Beim Jog-Umzug steht der Import in Zeile 382 vor dem ersten Zugriff in 514. Import des erzeugten Gateways mit Fake-Bindung und bereitgestelltem Verzeichnis `machine` erfolgreich. Zurücksetzen des Imports unmittelbar vor `import gw_halview` erzeugt genau eine Meldung zu `_JOG_LEASED_STARTS` in Zeile 513. |
| MT-I379 | Die frühere Abfrage nur in `_loop_tick` wieder eingesetzt und den Fanout wie in R862 verlegt. Der Ausdruck liefert wieder 0 statt 2 und diesmal meldet der Nachweis genau diese Stelle. Der Kandidat selbst liest direkt `len(_clients)`. |
| MT-I380 | Beide expliziten Wartepunkte und beide zusätzlichen Zugriffe auf die Generation rot. Die Auslagerung des Zählers allein grün. Zu den zwei zusätzlichen Mutanten siehe MT-I384. |
| MT-I381 | Sowohl die einfache als auch die typisierte Zuweisung von „File loaded“ rot. |
| MT-I382 | `writers[x] = {replace}`, `changers[x] = {replace, edit}`. Getrennte Mengen. Die zweite Zählung ergibt für `376c224e` 514 Namen und 13068 Zeilen, für `1ee7842e` 315 und 10130. Die erste ergibt für beide 50 und 2472. Die aus `global` separat ermittelten Schreiber stimmen überein. |

## MT-I383 · Auswahl bei einer Einzeländerung

Die Probe nutzt im Worktree des Kandidaten die echte Auswahl mit jeweils einem vorgegebenen geänderten Pfad. Die Kontrollrechnung am gemeinsamen Diff liest die Dateiliste aus Git. Für die Pfadfrage ist die Vitest-Liste leer. Das Feld `live` wird von `scripts/test_select/round_gate.py:586–587` als vor main ausstehend vermerkt.

| Eingabe | Backend | Ohne Regel | Live |
|---|---|---|---|
| `gateway.py` allein | ja | nein | perf-matrix, twp-buttons |
| `gw_halview.py` allein | ja | nein | perf-matrix, twp-buttons |
| `session_caches.py` allein | ja | nein | leer |
| Gemeinsamer Diff | ja | nein | perf-matrix und twp-buttons über gateway.py und gw_halview.py, live-twp über bulk_pipeline.py |
| `session_caches.py` allein mit den zwei ergänzten Regeln im Speicher | ja | nein | perf-matrix, twp-buttons |

```python
from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,'scripts')
from test_select import selector
for name in ["gateway.py", "gw_halview.py", "session_caches.py"]:
    with patch.object(selector, "changed_paths", return_value=[("M", "lcnc-gateway/"+name)]):
        row = selector.select(Path.cwd(), "0c344ca4", "1ee7842e", [])
    print(name, row["backend"]["run"], row["unmatched"], sorted(row["live"]))
r = selector.select(Path.cwd(), "0c344ca4","1ee7842e",[])
print("joint",r["live"])
from dataclasses import replace
from test_select.rules import RULES, decide
path = "lcnc-gateway/session_caches.py"
rules = tuple(replace(r, globs=(*r.globs, path)) if "lcnc-gateway/gw_*.py" in r.globs else r for r in RULES)
with patch.object(selector, "changed_paths", return_value=[("M",path)]), patch.object(selector,"decide",lambda p:decide(p,rules)):
    print("corrected",selector.select(Path.cwd(), "0c344ca4", "1ee7842e", [])["live"])
```

## MT-I384 · Fehler im Testaufbau oder Treffer des Wächters

Der Test `TestTheGuardsAfterAMove.test_a_wait_among_the_publications_arguments_is_found` zählt beides als Erfolg. Der folgende Kontrolllauf unterscheidet die Ergebnisse von `unittest`. Aus dem Wurzelverzeichnis des Exports mit der Gateway-Virtualenv ausführen.

| Eingesetzter Ausdruck | failures | errors | Grund |
|---|---:|---:|---|
| await im Argument | 1 | 0 | Wächter |
| asynchrone Comprehension | 1 | 0 | Wächter |
| async with, wie eingecheckt | 0 | 1 | IndentationError nach with |
| async for, wie eingecheckt | 0 | 1 | IndentationError nach for |
| async with, Einrückung berichtigt | 1 | 0 | Wächter |
| async for, Einrückung berichtigt | 1 | 0 | Wächter |

```python
import sys, unittest
from unittest.mock import patch
sys.path.insert(0, "lcnc-gateway")
import test_gateway_move as m
C = m.TestTheGuardsAfterAMove
C.setUpClass()
inst = C("test_a_wait_among_the_publications_arguments_is_found")
inst.setUp()
try:
    def run(case, name, source):
        with patch.object(m.gs, "sources", lambda:source):
            r = unittest.TestResult()
            unittest.TestSuite([case(name)]).run(r)
        print(len(r.failures),len(r.errors),(r.errors+r.failures)[0][1].splitlines()[-1] if (r.errors+r.failures) else "green")
        return r.errors+r.failures
    inst.run_guard=run
    inst.test_a_wait_among_the_publications_arguments_is_found()
    for head in ("async with st:", "async for _x in st:"):
        old = "_t_pub = time.monotonic()"
        change = inst.changed(old,head+"\n                pass\n            "+old)
        compile(change["gateway.py"],"gateway.py","exec")
        run(*inst.GUARDS[9],change)
finally:
    inst.doCleanups()
```

In einer temporären Kopie mit 16 Leerzeichen vor `pass`, 12 vor `_t_pub`, `self.assertFalse(result.errors, result.errors)` und nur `result.failures` als Rückgabe bestanden alle 8 Tests und 30 Untertests von `TestTheGuardsAfterAMove` in 14,58 s.

## R2d · Dieselbe INI, verspätete Übernahme und Instanzende

Zusätzlich zum unveränderten Testsatz bestand die folgende Probe im temporären Export als `lcnc-gateway/test_r863.py`. Sie erzwingt die Reihenfolge über zwei Ereignisse. Weder der Test noch die Verbindungen benutzen eine echte Maschine. Die Achszuordnung wird vorgegeben. Für das simulierte Instanzende sind Abschalttimer, HAL-Trennung und Prozessende ersetzt.

```python
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()
import link_fixture
import gateway as g

def test_same_ini_two_owners():
    def stat():
        s = linuxcnc.stat()
        s.ini_filename, s.axis_mask, s.joints = "/same/m.ini", 15, 4
        return s
    c = g._session
    maps = [{"name": "A"}, {"name": "B"}]
    refused = []
    def note(event, **kw):
        if event == "lcnc.cache_store_refused":
            refused.append((kw["cache"], kw["seq"]))
    held = (c.prov, c.viewer_init, c.prov_rows_ensured)
    vals = {str(i):0.0 for i in g.wcs_prov_params(1).values()}
    with patch.object(g,"_read_joint_map",side_effect=maps), patch.object(g._trace,"emit",note):
        a = link_fixture.publish(stat())
        assert g._wcs_records_adopt(a,[1],vals) == {1:{}}
        assert g._owned_store("viewer_init", a, lambda:c.keep_viewer_init(("key",), {"A":1}))
        assert g._owned_store("wcs_record_rows", a, lambda:c.rows_are_there("/same/m.var"))
        assert g._wcs_angle_shown(1)
        with g._pinned_link():
            b = link_fixture.publish(stat())
            assert b is not None and b.status.ini_filename == a.status.ini_filename
            assert g.current_link() is None and g._axis_joint_kept(a) is None
            assert not g._wcs_angle_shown(1) and held == ({},{},set())
            assert all(x is y for x,y in zip(held,(c.prov,c.viewer_init,c.prov_rows_ensured)))
            assert g._wcs_records_adopt(a,[1],vals) is None
            for k in sorted(c.ONE):
                assert not g._keep(k, a, "late")
            assert c.prov == {} and g._axis_joint_kept(b) is maps[1]
        assert refused == [(k,a.seq) for k in ["wcs_provenance", *sorted(c.ONE)]]
        assert g.current_link() is b and g._wcs_records_adopt(b,[1],vals) == {1:{}}
        assert g._wcs_records_adopt(a,[1],{}) is None and c.prov == {1:{}}

    started, release = Event(), Event()
    def delayed(*args):
        assert not g._link_lock.locked()
        started.set()
        assert release.wait(3)
        return {"name":"C"}
    calls = []
    with patch.object(g,"_read_joint_map",delayed), patch.object(g,"_arm_shutdown_deadline",lambda:calls.append((g._link_lock.locked(),g._link is b))), \
         patch.object(g,"_hal_disconnect"), patch.object(g,"_request_process_shutdown"), patch.object(g,"_instance_ended",False), \
         ThreadPoolExecutor(1) as pool:
        pending = pool.submit(link_fixture.publish,stat())
        try:
            assert started.wait(3)
            g._on_instance_ended("R863 fake")
        finally:
            release.set()
        assert pending.result(timeout=3) is None
        assert calls == [(True,True)] and g.current_link() is None
        assert all(getattr(c,k) is None for k in c.ONE) and held == ({},{},set())
        assert not g._keep("ini_config",b,{"late":1})
```
