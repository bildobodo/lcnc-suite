# R873 · Schreibweg, Umzugswerkzeug und F13 · 28. Dezember 2026

Geprüft wurde `b56fa14d..9c5f0b52c40537f10d5ea63dd79ee5af6e53d8fc`. Vorgesehene gemeinsame Basis ist `f5dfe6df`. Quellvergleiche im Git-Baum des Kandidaten, Tests und Laufzeitproben in einem separaten Export mit Fake-LinuxCNC. Keine Änderungen an Produktdateien.

## MT-I389 und MT-I390 · Einzug in ein vorhandenes Modul

Aus dem Wurzelverzeichnis des jeweiligen Exports, je ein eigener Python-Prozess. `gw_core` und die aufgerufenen Funktionen entstehen ausschliesslich im Speicher. Die Ausnahme für den letzten Kontrollfall ist erwartet. Die ersten beiden Fälle nutzen Python ab 3.10.

```python
import sys, types
sys.path[:0]=["scripts","lcnc-gateway"]
import gateway_move as gm
gs=gm.gd._source()
gs.LAYERS=("gw_core.py",)
def call(files):
    mod=types.ModuleType("gw_core")
    sys.modules["gw_core"]=mod
    exec(files["gw_core.py"], vars(mod))
    env={}
    exec(files["gateway.py"], env)
    return env.get("f",vars(mod).get("f"))({"x":types.SimpleNamespace(step=2)})
for body in [
    "match data:\n        case {'x': gw_core}: return gw_core.step",
    "match data:\n        case {'x': step}: return gw_core.step",
    "return f'{gw_core.step=}'",
    "return f'{gw_core.step}'",
    "return gw_core.step",
    "step=3\n    return gw_core.step"
]:
    b={"gateway.py":"import gw_core\ndef f(data):\n    "+body+"\n","gw_core.py":"step=7\n"}
    print(body,gs.Joined(b).faults())
    try:
        a=gm.move(b,["f"],"gw_core.py")
    except gm.Refused as e:
        print("refused", e)
        continue
    print("proof",gm.proof(b,a,{}),"result",repr(call(b)),repr(call(a)))
b={"gateway.py":"step = 7\ndef f(): return f'{step=}'\n","gw_core.py":""}
a=gm.move(b,["step"],"gw_core.py")
print("other way",a,gm.proof(b,a,{}))
```

| Fall mit `gw_core.step = 7` | Ergebnis vor dem Umzug | Ergebnis danach an `9c5f0b52` | `proof` |
| --- | --- | --- | --- |
| Das Muster bindet `gw_core` | `2` | `7` | `[]` |
| Das Muster bindet `step` | `7` | `namespace(step=2)` | `[]` |
| F-String mit `=` | `gw_core.step=7` | `step=7` | `[]` |
| F-String ohne `=` | `7` als Text | `7` als Text | `[]` |
| Einfacher Zugriff | `7` | `7` | `[]` |
| Gewöhnliche lokale Zuweisung an `step` | `7` | Umzug verweigert | entfällt |

An `b56fa14d` bleiben bei diesen Umzügen die Ergebnisse gleich und `proof` meldet den Selbstimport von `gw_core`. An beiden Köpfen geht der letzte Versuch in Gegenrichtung unbemerkt durch. Wenn nur `step` umzieht, erhält der in `gateway.py` verbleibende F-String den zusätzlichen Text `gw_core.`.

**Ursachen und Kontrollen.** `scripts/gateway_move.py:66–85` entscheidet über den Modulnamen und die neu entstehenden freien Namen anhand von `of_the_module`. `gateway_source.py:_binds` und `_Part._look` übersehen Bindungen, die als Text in `MatchAs.name`, `MatchStar.name` oder `MatchMapping.rest` stehen. Beim F-String ändert das Kürzen des Quelltexts auch die vom Parser erzeugte Textkonstante. `_without` kürzt schon vor dem Vergleich den Ausgangstext, wodurch `proof` diese Differenz verliert.

Eine isolierte Vorprüfung auf kollidierende Musterbindungen und geänderte Textkonstanten wies die beiden Musterfälle, `case [*gw_core]`, `case {**gw_core}` und den F-String mit `=` ab. Der normale Zugriff und der F-String ohne `=` blieben zulässig. Für das Werkzeug sollten auch Handeingriffe in `proof` über die ursprünglichen Einzelbäume geprüft werden.

## Die neun echten Umzüge

Jeweils gegen den direkten Vorgänger verglichen. Bei `gateway_move.proof` war die Testdateiliste für diesen Quellvergleich leer. Separat habe ich die ursprünglichen Dateien vor der Zusammenführung auf Muster und die Zeichenketten der benannten Definitionen auf Änderungen geprüft.

| Kopf | Verschobene Namen | Hinweise aus dem Quellvergleich |
| --- | ---: | --- |
| `abae8f37` | 4 | 47 frühe Verweise in den beiden Konstruktoraufrufen und den Zuweisungen an `on_poll` und `on_job_end` |
| `091be1fb` | 3 | 1 zur Importreihenfolge |
| `0f10bc94` | 4 | 3 zur Importreihenfolge, Name in `ParamSpec('_CmdP')` |
| `6c701fcc` | 41 | 4 zur Importreihenfolge |
| `24994495` | 1 | keine |
| `09d719c9` | 28 | 1 zur Importreihenfolge |
| `5de7e319` | 1 | keine |
| `c7236a22` | 41 | 6 zur Importreihenfolge |
| `2b49f13a` | 62 | 15 zur Importreihenfolge |

Kein geänderter Funktionskörper durch die neun mechanischen Schritte. Bei den geänderten Zeichenketten entfielen ausschliesslich Anführungszeichen in Typangaben zu `CmdOp` (viermal), `_OwnParamWrite`, `_StartCtx` (zweimal) und `_StartClaim`. Keine Musterbindung. Die zwei direkten Zugriffe auf das jeweilige Zielmodul betrafen `_hal_bridge.reader_get` und `_status_runtime.resolve_var_file_path`. Der separate Schritt `60a17275` löst die Methode erst beim Aufruf auf.

## Buchungen und Aufrufer

Die folgende Probe läuft aus `lcnc-gateway` mit der Testumgebung. Sie nutzt den Testkontext für direkte Aufrufe und die echten Buchungsfunktionen. Nur der Kanal ist eine Attrappe. Ein Fehler in `began` trifft einmal die erste Buchung, einmal die Erwartung auf Serie 24.

```python
import fake_linuxcnc
fake_linuxcnc.install()
import asyncio, conftest
import gateway as g, gw_state as s, gw_link as lk, gw_start as st, gw_lane as lane, gw_coords as coords
import test_calc_lifetime_gateway as t
assert s._status_runtime.wcs_cache is g._wcs_cache
assert s._bulk.generation is st._calc_gen
assert s._bulk.get_active_program is st._active_program_id
print("runtime+bulk OK")
s._write_right.set(conftest._DirectCall())
for last in (None, 23):
    c=t._Base()
    try:
        c.setUp()
        rec=coords._coord_own_rec(lk.link().seq)
        rec["last"]=last
        def fail():
            assert (rec["any"],rec["pending"])==((True,None) if last is None else (False,24))
            raise RuntimeError("begin failed")
        async def check():
            try:
                await asyncio.wait_for(c.mdi(began=fail,wait=None), 2)
            except RuntimeError as exc:
                assert str(exc)=="begin failed"
            else:
                raise AssertionError()
        t._run(check())
        claim,=st._source_claims
        assert claim.state=="unsent" and c.cmd.calls==[]
        assert (rec["any"],rec["pending"])==(False,None)
        st._release_start_claims()
        assert not st._source_claims
        print(last,rec["any"],rec["pending"],claim.state,len(c.cmd.calls),len(st._source_claims))
    finally:
        c.doCleanups()
```

```text
runtime+bulk OK
None False None unsent 0 0
23 False None unsent 0 0
```

Die beiden letzten Zahlen sind Kanalaufrufe und verbleibende Startansprüche nach der Auswertung. Die Identität von Liste, Generation und Programmabfrage stimmt vor dem Anlegen der Testverbindung.

Im Syntaxbaum der Produktmodule gibt es 59 direkte Aufrufe von `_cmd_blocking`, alle mit höchstens zwei Positionsargumenten. 24 haben mindestens einen der vier Empfänger oder übergeben ein Wörterbuch. Die beiden Aufrufe mit `**` sind der Automatikstart mit Spindel und die Antast- bzw. Scanroutine. Beim Laden hält `open_answers` den Rückgabecode fest und `open_failed` erkennt `_NotSent`. Die Spindel schaut auf ihren eigenen Kanal und ihren eigenen Datensatz. Jog, Antasten, Scan und Kalibrierung buchen ihre eigene Bewegung oder Serie. Kein Empfänger benötigt einen noch offenen Startanspruch oder das Koordinatenbuch vor der Fehlerbuchung.

## F13 und nächster Schnitt

In `hold-stall-mouse.spec.ts:311–386` gilt `since = frame − press`. Mit `h = press − before` liegt das zulässige Ende relativ zu `press` im offenen Intervall `(500 − h − 5, 505)` ms. Für die Meldung beim erneuten Versuch ergibt `(send − press) + h` genau `send − before`. Aus den angegebenen Gate-Werten folgt `2656 + (500 − 16,634) / 1,31314 ≈ 3024,1` ms. Die Klammer lässt Verschiebungen innerhalb der Handlerdauer in beiden Richtungen zu. Die Prüfung der ersten Position und ihrer Stetigkeit bleibt bestehen.

Bei rekursivem Verfolgen von `Deps.uses` und `Deps.changers` innerhalb von `gateway.py` erreicht `_write_admission_refusal` am geprüften Kopf 244 Namen. Lässt man allein die Kante zu `_rfl_busy_reason` weg, bleiben `_write_admission_refusal`, `_ToolOwner` und `_tool_load_refusal`. Das ist eine Sensitivitätsprobe am jetzigen Stand. Der spätere Zweig und seine Angabe von 15 Namen waren nicht Gegenstand der Prüfung.

## Testauswahl

Zwei abgeschlossene Läufe mit der Python-Umgebung des Gateways im exportierten `lcnc-gateway`. Die Sandbox verweigert `socketpair.send` mit `EPERM`. Die asynchronen Tests und die Buchungsprobe liefen deshalb ausserhalb der Sandbox mit Fake-Bindung.

```sh
python -B -m pytest -p no:cacheprovider -q -o addopts= --tb=short test_calc_lifetime_gateway.py test_coord_gateway.py test_toolsetter_basis.py test_write_right.py test_estop_receipt.py test_stop_order.py test_stop_lane.py test_ws_command_worker.py test_run_start_wire.py test_var_file_cache.py test_link_ownership.py test_gateway_move.py test_gateway_source.py test_console_guard.py::NothingUnderTheLinkLockWrites test_payload_contract.py
python -B -m pytest -p no:cacheprovider -q -o addopts= --tb=short test_rfl_guard.py test_rfl_spindle_gateway.py test_scan_run.py test_soft_limit.py test_jog_lease_gateway.py test_start_coord.py --deselect=test_rfl_spindle_gateway.py::TestTheMachineAtEachStep
```

- Hauptauswahl mit 715 Tests und 1333 Untertests in 135,06 s bestanden.
- Ergänzung mit 265 Tests und 267 Untertests in 71,56 s bestanden. Der erste Ergänzungslauf erreichte nach mehr als 66 % das von mir gesetzte Zeitlimit von 155 s. Die zuvor schon durchlaufenen 24 Fälle von `TestTheMachineAtEachStep` sind im abgeschlossenen Wiederholungslauf abgewählt und in den Summen nicht enthalten.

`git diff --check f5dfe6df..9c5f0b52` sauber. Kein eigener Browser-, Gate-, Last- oder LinuxCNC-Lauf.
