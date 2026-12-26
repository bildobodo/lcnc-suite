# R825 · Gegenproben zur Surface Map · 26. Dezember 2026

Geprüft am Stand `ea46c8a3fff17d4e0e53f87321aeb85f58d8f5ad` in einer getrennten Kopie. Die Tests benutzen die vorhandenen Fakes für LinuxCNC, HAL und die Gerätezeit der Komponente. Kein echter Werkzeugwechsel, kein Beleg einer Kollision. Die Zeilen ORDER und PENDING sind zwei getrennte Versuche mit demselben Zwischenzustand. Die Nummern der Schaltaufträge sind bis auf die in den Fixtures festgesetzten Nummern variabel.

## Ergebnisse

| Fall | Beobachtung am Kandidaten |
|---|---|
| ORDER | Im tatsächlichen Python-Zustandsautomaten folgen bei einem EIN die Tupel `(on-done, map-on, enable-out, on-count)` mit `(1,951354850,0,0)` und erst im nächsten Durchlauf `(1,951354850,1,1)`. Das ist eine Beobachtung der Reihenfolge. Allein aus dieser Reihenfolge folgt noch kein Fehler. |
| PENDING | Das Gateway sieht genau diese Phase für Auftrag 23, Karte 3. Nach `_comp_open_step()` ist die offene Nummer weg. `tool_measure` liefert `ok=True, mdi_set=True` und schreibt nach den Parametern `T5 M600`. Die unveränderte Positivkontrolle `test_a_tool_measure_runs` läuft ebenfalls durch. |
| DUP | Auf AUS 20, EIN 23 für Karte 77 folgt bei tiefem Pin und bestätigter Karte ein weiterer EIN-Wunsch. Die zweite Kartenprüfung verweigert wie vorgegeben mit `changed`. AUS 24 ging bereits hinaus. |
| TILT | Derselbe Ablauf mit echter Prüfung der Drehachse im Schreibthread, hier Karte 3. Der veröffentlichte Stand meldet Null, die aktuelle Position 5°. Das zweite EIN wird verweigert. Die einzige neue HAL-Nachricht ist AUS. Die Kartenprüfungen sind in dieser Fixture frei. |
| FROZEN | Nach der EIN-Antwort nur ein einziges Bild samt unveränderter Ankunftszeit. Der echte Frischetest akzeptiert es. Nach 0,307 s im letzten Lauf kam `AUTO_RESUME`. Das Ruhefenster ist das originale von 0,3 s. |
| NOACK | Halt 2, „without“, altes Bild AUS mit Z = 0. Nur die Zustellung wird quittiert. Die gerade Nummer ist beim Resume weiter offen. |
| DROP | Der letzte Blick vor dem Eintritt in `_cmd_blocking` wird durch ein Bild mit Pin tief, Karte 0 und Z = 0 ersetzt. Auf den Wunsch EIN folgen dennoch `AUTO_RESUME` und `ok=True`. |
| SESSION | Nach der Vorab-AUS-Nachricht ändert die Probe die Referenzierung von 1 auf 2 und setzt die unveränderte Karte 7 auf `earlier=True`. EIN 7 und Resume gehen durch. Erzwungener Wechsel zwischen zwei Prüfungen, keine Aussage zur Häufigkeit am Controller. |
| DRAIN | Abbruch nach dem für die Messung gesendeten AUS. 31 Idle-Zyklen mit hohem Pin öffnen `end`. Beim folgenden tiefen Pin ist keine Frage mehr offen. Erwartet wurde `back`. |

Die neun absichtlich strengen Gegenproben schlagen an, die Positivkontrolle besteht. Dabei prüfen ORDER, DUP und TILT Teilbedingungen. Weder muss die Komponente im selben Takt einschalten noch muss jedes weitere EIN immer scheitern. Entscheidend ist, dass die Verbraucher den Übergang beachten und eine verweigerte Anforderung keine wirksame Korrektur abräumt.

## Wiederholung

In einer separaten Kopie des Kandidaten den Python-Block als `lcnc-gateway/test_r825.py` ablegen. Die Umgebung braucht die Backend-Testabhängigkeiten einschließlich SciPy. `CONTROLLER_RESTS` entspricht dem Modul `test_admission_fields`. Die Messprobe braucht dessen Standardwerte für die ruhende Steuerung. In einem Vorlauf ohne diese Einstellung scheiterte schon die unveränderte Positivkontrolle an der Parameterübergabe.

```sh
cd lcnc-gateway
python3 -m pytest -q -s -o addopts= test_r825.py -k 'test_r825_ or test_a_tool_measure_runs'
```

```python
from unittest.mock import patch
import time
import test_admission_fields as fields
CONTROLLER_RESTS = True
import gateway as g
import test_comp_ask as a
import test_compensation as c
import test_compensation_component as cc

class TestProof(a.TestTheAnswer):
    def test_r825_frozen(self):
        self.halt(a.HALT2)
        original = g._hal_send
        sample = [(dict(self.hal), time.monotonic())]
        def sent(m):
            r = original(m)
            sample[0] = (dict(self.hal), time.monotonic())
            return r
        with patch.object(g, "_hal_send", sent), patch.object(g, "_COMP_QUIET_S", .3), patch.object(g, "_COMP_PROOF_S", .65), patch.object(g, "_reader_fresh_snapshot", g._reader_fresh_snapshot_now), patch.object(g, "_reader_current_now", lambda: sample[0]):
            r = self.say("on")
        print("FROZEN", r, self.out, round(time.monotonic()-sample[0][1], 3))
        assert self.RESUME not in self.out

    def test_r825_without(self):
        self.halt(a.HALT2)
        with patch.object(g, "_hal_send", lambda m: self.out.append(m) or True):
            r = self.say("without")
        print("NOACK", r, self.out, g._comp_open)
        assert self.RESUME not in self.out

    def test_r825_drop(self):
        self.halt(a.HALT2)
        orig = g._cmd_blocking
        async def before(*args, **kw):
            self.hal.update(z_eoffset_enable=False, z_eoffset=0., comp_map_on=0)
            return await orig(*args, **kw)
        with patch.object(g, "_cmd_blocking", before):
            r = self.say("on")
        print("DROP", r, self.out, self.hal)
        assert self.RESUME not in self.out

    def test_r825_homing(self):
        self.halt(a.HALT2)
        orig = g._hal_send
        def send(m):
            result = orig(m)
            if not m["compensation_enable"]:
                self.homing += 1
                self.map["earlier"] = True
            return result
        with patch.object(g, "_hal_send", send):
            r = self.say("on")
        print("SESSION", r, self.out, self.map)
        assert a.ON not in self.out

class TestSwitch(c.TestCompensationDelivery):
    def test_r825_duplicate(self):
        first = self._set(c.ON_CMD, True)
        before = (g._comp_open, self.snap)
        self.refusals = [None, "changed"]
        second = self._set(c.ON_CMD, True)
        print("DUP", first, before, second)
        assert second[1] == []

def test_r825_order(tmp_path, monkeypatch):
    machine = cc.Component(tmp_path, monkeypatch)
    machine.write(cc.MACHINE + cc.PLANE)
    log = []
    def record():
        log.append(tuple(machine.hal.get(k) for k in ("on-done", "map-on", "enable-out", "on-count")))
    machine.run(cc.on(machine), *([record]*7), each=1)
    print("ORDER", log)
    assert not any(m and not e for _, m, e, _ in log)


class TestPending(fields.TestFeatureJobGate):
    def test_r825_measure(self):
        with patch.object(g, "_comp_open", None):
            g._comp_open = 23
            self.reader.snapshot(z_eoffset_enable=False, z_eoffset=0., comp_map_on=3, comp_on_done=23)
            g._comp_open_step()
            snap = self.reader.current()[0]
            measure = self._measure()
            print('PENDING', snap, g._comp_open, measure, self._mdi_lines())
            assert "T5 M600" not in self._mdi_lines()

    def test_r825_before_off(self):
        with patch.object(g, "_comp_open", None):
            calls = self._hal_calls()
            self.reader.snapshot(z_eoffset_enable=False, z_eoffset=0., comp_map_on=0)
            one = self._send(fields.TestCompensation.ON)
            g._comp_open_step()
            snap = self.reader.current()[0]
            calls.clear()
            fields.current().stat.actual_position = (0., 0., 0., 5., 0., 0., 0., 0., 0.)
            two = self._send(fields.TestCompensation.ON, rotary_at_zero=True)
            print("TILT", one, snap, two, calls)
            assert one["ok"]
            assert not calls

def test_r825_drain():
    asks = a.CompAsks()
    asks.message(a.HALT1, (7,1))
    asks.step(idle=False, paused=True, program=True, comp_on=True)
    asks.switched_off(asks.now)
    for _ in range(31):
        asks.step(idle=True, paused=False, program=True, comp_on=True)
    then = asks.now
    asks.step(idle=True, paused=False, program=True, comp_on=False)
    print('DRAIN', then, asks.now)
    assert asks.now and asks.now.kind == a.BACK
```

## Unveränderte Nachbartests

- Backend mit `pytest -q -o addopts=` über `test_surface_map.py test_surface_gateway.py test_compensation.py test_compensation_component.py test_comp_ask.py test_watchdog_compensation.py test_tool_touch_off_paths.py` ergab 160 bestanden, acht bestandene Untertests und eine Warnung.
- Frontend mit Vitest und einem Worker über `src/compAsk.test.ts src/displayPart.test.ts src/surfaceMap.test.ts src/permissions.test.ts src/commandPath.test.ts src/ws/statusStore.test.ts` ergab 128 bestanden in sechs Dateien.
- `git diff --check 6025623f ea46c8a3` war sauber. Kein eigenes Browser-, VM-, Maschinen- oder Merge-Gate.
