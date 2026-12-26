# R827 · Gegenproben zur Surface Map · 26. Dezember 2026

Stand `5bbd8dbfbc278b3a10aadb9362fa1f6678661395`, separate Kopie. Die Proben führen Gateway-Handler, Komponente und das im Repository enthaltene Modell der NGC-Blöcke mit Fake-Bindung aus. Sie zeigen mögliche Reihenfolgen und Befehlsausgaben. Eine physische Bewegung oder die Häufigkeit auf der Maschine ist damit nicht gemessen.

## Beobachtungen

| Probe | Resultat |
|---|---|
| LEGACY | `compensation.py` läuft mit `legacy` und ohne die Watchdog-Pins, wie in `test_a_legacy_on_refused_beside_a_program_does_not_come_when_it_ends`. Zwischen dem positiven STAT-Blick und dem Setzen von `enable-out` werden die Blöcke 550 und 553 ausgeführt. Bei `rising=1` gehen beide durch. Gelesen werden nur zweimal der Achspin und der Offset. Dann steigt der Ausgang auf 1. |
| MISSING und LINE | EIN 23 ist offen, `_comp_owed={23,24}`. Ein aktuelles Bild enthält den tiefen Pin und Z = 0, aber keine Antwortfelder. `_comp_coming()` ist falsch. Die getrennten Aufrufe schreiben `T5 M600` und `G4 P0` an die Fake-Steuerung. Das belegt die durchlässige Startzulassung. Die Routine hat eigene weitere Prüfungen. Der bestehende Test `test_the_readers_answer_is_of_one_number_or_none` belegt, dass diese Felder auch bei einem Nummernwechsel während des Lesens fehlen. |
| UNREAD_INI und NOFILE | Sowohl `_hal_pin_vars() → None` als auch ein Lesefehler in `_ini_open` bei leerem Cache lassen EIN passieren. Im zweiten Versuch meldet der originale Handler `ok=True` und schreibt EIN für Karte 3. |
| OFF_WINDOW | Die echte Komponente durchläuft bei AUS nacheinander die Tupel `(on-done,map-on,enable-out,clear) = (1,951354850,1,0) → (2,951354850,1,0) → (2,0,0,1)`. Die gerade Antwort steht bereits vor Beginn des Abbaus an. |
| OFF_ANSWER | Derselbe Zwischenzustand als Reader-Bild am zweiten Halt, Nummer 24, Karte 7, Pin oben, Z = −0,4. Die Probe hält die Komponente in diesem Zustand, der Reader liefert weiter neue Bilder. Nach 0,3 s kommen nur `('go', True)` und `('auto', 2)`, kein neues EIN. OFF_WINDOW belegt die Reihenfolge, OFF_ANSWER erzwingt die Verzögerung. |
| GAP | Nach der Freigabe vergehen 0,24 s ohne Reader-Fortschritt, dann kommt ein frisches gleiches Bild bei Resume. Das Programm läuft weiter, obwohl `GAP_S=0.15`. Die Probe stellt für EIN die produktiven 0,3 s Ruhe wieder her. |
| DRAIN | Nach 31 Idle-Zyklen mit noch hohem Pin liefert `shown(False)` die Frage `end` mit den erlaubten Antworten `off, keep`. Das widerlegt die Formulierung im Bericht. Der bestehende Test für das spätere `back` auch nach Keep ist grün. |

## Wiederholung

Den folgenden Python-Block in einer separaten Kopie unter `lcnc-gateway/test_r827.py` ablegen. Benötigt werden die Backend-Testumgebung mit SciPy und das Verzeichnis `subroutines` des Kandidaten.

```sh
cd lcnc-gateway
python3 -m pytest -s -q -o addopts= test_r827.py -k 'test_r827_ or test_a_tool_measure_runs'
```

Im letzten Lauf schlugen acht absichtlich strenge Gegenproben an. Vier Kontrollen bestanden, darunter OFF_WINDOW und die drei geerbten positiven Messfälle. DRAIN prüft die Aussage im Bericht. Die Zahl roter Proben ist keine Anzahl unabhängiger Fehler.

```python
import time
from unittest.mock import patch
import test_admission_fields as fields
import test_comp_ask as a
import test_compensation as c
import test_compensation_component as cc
import gateway as g
import comp_proof as pr

CONTROLLER_RESTS = True

class TestStart(fields.TestFeatureJobGate):
    def test_r827_missing(self):
        with patch.object(g, "_comp_open", 23), patch.object(g, "_comp_owed", frozenset([23, 24])):
            self.reader.snapshot(z_eoffset_enable=False, z_eoffset=0.)
            g._comp_open_step()
            r = self._measure()
            print("MISSING", g._comp_owed, g._comp_coming(), r, self._mdi_lines()[-1:])
            assert "T5 M600" not in self._mdi_lines()

class TestAnswer(a.TestTheAnswer):
    def test_r827_off_answer(self):
        self.halt(a.HALT2)
        self.hal.update(comp_on_done=24, comp_map_on=7, z_eoffset_enable=True, z_eoffset=-.4)
        with patch.object(g, "_comp_open", 24), patch.object(pr, "QUIET_S", .3), patch.object(g, "_COMP_PROOF_S", .65):
            r = self.say("on")
        print("OFF_ANSWER", self.hal, r, self.out)
        assert self.RESUME not in self.out

    def test_r827_gap(self):
        self.halt(a.HALT2)
        orig = g._cmd_blocking
        last = [None]
        def frame():
            last[0] = time.monotonic()
            return dict(self.hal), last[0]
        async def delay(*args, **kw):
            import asyncio
            await asyncio.sleep(.24)
            print("GAP_SECONDS", round(time.monotonic()-last[0],3))
            return await orig(*args, **kw)
        with patch.object(g, "_cmd_blocking", delay), patch.object(g, "_reader_current_now", frame), patch.object(pr, "QUIET_S", .3), patch.object(g, "_COMP_PROOF_S", .65):
            r = self.say("on")
        print("GAP", r, self.out)
        assert self.RESUME not in self.out

class TestSwitch(c.TestCompensationDelivery):
    def test_r827_ini(self):
        self.pin_vars = None
        r, sent = self._set(c.ON_CMD, True)
        print("UNREAD_INI", r, sent)
        assert not sent

def test_r827_off_window(tmp_path, monkeypatch):
    comp = cc.Component(tmp_path, monkeypatch)
    comp.write(cc.MACHINE + cc.PLANE)
    log = []
    def record():
        log.append(tuple(comp.hal[k] for k in ("on-done", "map-on", "enable-out", "clear")))
    comp.run(cc.on(comp), *([record]*4), cc.off(comp), *([record]*5), each=1)
    print("OFF_WINDOW", log)
    assert any(n == 2 and m and up for n, m, up, _ in log)

def test_r827_end():
    asks = a.CompAsks()
    asks.message(a.HALT1, (7,1))
    asks.step(idle=False, paused=True, program=True, comp_on=True)
    asks.switched(asks.now)
    for _ in range(31):
        asks.step(idle=True, paused=False, program=True, comp_on=True)
    print("DRAIN", asks.shown(False), g._comp_ask.CHOICES[asks.now.kind])
    assert "keep" not in g._comp_ask.CHOICES[asks.now.kind]

import test_tool_touch_off_paths as routes

def test_r827_legacy(tmp_path, monkeypatch):
    machine = cc.Component(tmp_path, monkeypatch, "legacy")
    machine.pins = {}
    machine.write(cc.PLANE)
    seen = []
    class AtRise(type(machine.hal)):
        def __setitem__(self, k, v):
            if k == "enable-out" and v and not self[k]:
                # After STAT idle, just before the already decided rising edge.
                # M600 from elsewhere runs while this component is descheduled.
                pins = {routes.RISING: self["rising"], routes.DONE: self["on-done"],
                        routes.MAP: self["map-on"], routes.EN: self[k], routes.Z: 0.}
                r = routes._Routine(pins)
                seen.append((self["rising"], r.block("550"), r.block("553"), r.said, r.order))
            super().__setitem__(k, v)
    machine.hal = AtRise()
    machine.run(lambda: machine.hal.__setitem__("enable-in", 1),
                lambda: seen.append(machine.hal["enable-out"]))
    print("LEGACY", seen)
    assert seen[0][3]

class TestLine(fields.TestFeatureJobGate):
    def test_r827_line(self):
        with patch.object(g, "_comp_open", 23), patch.object(g, "_comp_owed", frozenset([23,24])):
            self.reader.snapshot(z_eoffset_enable=False, z_eoffset=0.)
            r = self._send({"cmd": "mdi", "text": "G4 P0"})
            print("LINE", r, self._mdi_lines())
            assert not self._mdi_lines()

class TestIni(fields.TestFeatureJobGate):
    def test_r827_nofile(self):
        with patch.object(g, "_comp_open", None), patch.object(g, "_comp_owed", None), patch.object(g, "_ini_config", None), patch.object(g, "_ini_open", side_effect=OSError("INI unreadable")), patch.object(fields.current().stat, "ini_filename", "/missing/this.ini", create=True):
            calls = self._hal_calls()
            self.reader.snapshot(z_eoffset_enable=False, z_eoffset=0., comp_map_on=0, comp_on_done=4)
            value = g._hal_pin_vars()
            r = self._send(fields.TestCompensation.ON)
            print("NOFILE", value, r, calls)
            assert not calls
```

## Nachbartests am selben Stand

- `pytest -q -o addopts=` mit `test_surface_map.py test_surface_gateway.py test_compensation.py test_compensation_component.py test_comp_ask.py test_watchdog_compensation.py test_tool_touch_off_paths.py test_command_policy.py test_admission_fields.py` ergab 503 bestandene Tests, 77 bestandene Untertests und eine Warnung.
- Vitest mit einem Worker über `src/compAsk.test.ts src/displayPart.test.ts src/surfaceMap.test.ts src/permissions.test.ts src/commandPath.test.ts src/ws/statusStore.test.ts` ergab 128 bestandene Tests in sechs Dateien.
- `git diff --check 6025623f 5bbd8dbf` meldet Leerraum am Zeilenende in `subroutines/surfacemap/compensation.py` an 294, 303 und 306.
