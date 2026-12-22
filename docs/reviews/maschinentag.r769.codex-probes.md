# R769 · Übernommene Achsen und Zeitpunkt der Plane-Lesung

Stand `b86581a8ad071ee481054853b845bd534f042b2a` vom 22. Dezember 2026.
Offline mit Fake-Bindung. Die Tests protokollieren ausgegebene
MDI-Zeilen. Sie messen weder eine Bewegung noch die Häufigkeit der
gezielt eingeschobenen Änderung. Der unabhängige Schreiber greift
wie in `test_an_axis_left_standing_changes_after_the_read` vor dem
G10 ein. Kein zweiter Webauftrag kann sich in die Befehlssperre schieben.

## Ergebnis am unveränderten Kopf

**Drei rot, acht grün.** In den drei roten Fällen wird nur Z gesetzt.
Der Test fragt vor der Übernahme des G10 die ausgelieferte Funktion
`twp_prov.record_holds` auf den ungerundeten Parametern. Sie verneint
alle drei. Der Gateway schreibt trotzdem einen neuen Stempel mit
X = 0,000001 und Kinematik 0. Er antwortet ohne `record`. Der nächste
Aufruf von → Zero gibt jeweils `O<go_to_zero> CALL [0.0000]` aus.

| Fall | X im alten Stempel | X vor G10 | vom Gateway verglichene Werte | Abstand im Interpreter |
|---|---:|---:|---|---:|
| `set_wcs`, G54 aktiv | 0 | 1,4e−6 | 0 und 1e−6 | 1,4e−6 |
| `set_wcs`, G55 inaktiv | 0 | 1,4e−6 | 0 und 1e−6 | 1,4e−6 |
| Touch-off, G54 | −4e−7 | 8e−7 | 0 und 8e−7 | 1,2e−6 |

Beim Touch-off entspricht die Ausgangslage dem Schreiben durch M535
(`examples/sim_config/twp/python/remap.py:1578–1586`). G10 verwendet
`%f`, `write_record` erhält den ursprünglichen Wert. Vor dem fremden
Schreiben liegen X0 und der Stempel −4e−7 innerhalb der Toleranz.
Beim getippten G55 bleibt G54 bis nach dem Z-Auftrag aktiv.
Erst für → Zero wechselt die Probe auf G55.

**Kontrollen.** Ohne Änderung werden alle drei Zeilen korrekt bestätigt.
Ein Sprung von 0 auf 2e−6 bei G54 endet offen mit Kinematik −1 und
ohne Aufruf. Die weiteren vier Fälle trennen die Zeitpunkte der
[alten Plane-Probe](maschinentag.r768.codex-probes.md).

| X0 → X7 | #5232 | Hinweis beim Touch-off | Anzeige vor → Zero | → Zero |
|---|---:|---|---|---|
| vor M535 | −1 | G54: record not confirmed | unbekannt | verweigert |
| nach M535 | 0 | G54: record not confirmed | unbekannt | verweigert |
| direkt vor dem Speichern | 0 | G54: record not confirmed | unbekannt | verweigert |
| nach dem Speichern | 0 | keiner | A0 | verweigert |

In allen vier Fällen kam die einzige Synch nach M535. Die unveränderte
Probe `Plane::test_after` verlangt −1 im letzten Fall. Unter der neuen
Reihenfolge kann M535 den späteren Zugriff nicht sehen.

## Wiederholung

Den Python-Block als `test_review769.py` neben `test_wcs_records_gateway.py`
in einen Auszug des Kopfes legen. Im Backend-venv aus `lcnc-gateway/`
ausführen. Die Einzelauswahl vermeidet die von `TestPlane` geerbten Tests.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s \
  test_review769.py::Kept test_review769.py::Timed::test_before_remap \
  test_review769.py::Timed::test_after_remap test_review769.py::Timed::test_before_save \
  test_review769.py::Timed::test_after_save
```

```python
from unittest.mock import patch
import test_wcs_records_gateway as h

CONTROLLER_RESTS = True


class Kept(h._Machine):
    def test_typed(self):
        self.case(True, 1, 0., 1.4e-6)

    def test_inactive(self):
        self.case(True, 2, 0., 1.4e-6)

    def test_touch(self):
        self.case(False, 1, -4e-7, 8e-7)

    def test_control_no_change(self):
        self.case(True, 1, 0., 0.)

    def test_control_inactive(self):
        self.case(True, 2, 0., 0.)

    def test_control_large(self):
        self.case(True, 1, 0., 2e-6)

    def test_control_touch(self):
        self.case(False, 1, -4e-7, 0.)

    def case(self, typed, p, old, new):
        base = 5221 + (p - 1) * 20
        # G10 X%f as in M535, write_record with the original number
        self.params[base] = float("%f" % old)
        h.twp_prov["write_unknown"](self.params, p)
        h.twp_prov["write_record"](self.params, p, [old, 0., 0.])
        self._show()
        seen = []
        real = self.cmd.mdi

        def mdi(line):
            if line.startswith("G10"):
                self.params[base] = new
                self._show()
                xyz = [self.params[base+i] for i in range(3)]
                seen.append(h.twp_prov["record_holds"](self.params, p, xyz))
            return real(line)

        msg = {"cmd": "set_wcs", "target": "G54" if p == 1 else "G55", "z": 1.} if typed else h.Z_ALONE
        with patch.object(self.cmd, "mdi", mdi):
            r = self._send(msg)
        h.current().stat.g5x_index = p
        self._show()
        z, sent = self.zero()
        print("KEPT", typed, p, old, new, seen, r.get("record"), self.params[base+11],
              self.params[base+13], z["ok"], sent)
        self.assertTrue(r["ok"], r)
        self.assertEqual(seen, [abs(new - old) <= 1e-6])
        if not seen[0]:
            self.assertEqual((self.params[base+11], "record" in r, sent), (-1., True, []))
        elif not new:
            self.assertEqual(sent, ["O<go_to_zero> CALL [0.0000]"])


class Timed(h.TestPlane):
    def test_before_remap(self):
        self.case("enter")

    def test_after_remap(self):
        self.case("exit")

    def test_before_save(self):
        self.case("before")

    def test_after_save(self):
        self.case("after")

    def case(self, point):
        order = []
        remap, save = self.m535, self.cmd.task_plan_synch

        def at(step):
            order.append(step)
            if point == step:
                self.params[5221] = 7.
                self._show()

        def run(mask):
            at("enter")
            remap(mask)
            at("exit")

        def sync():
            at("before")
            r = save()
            at("after")
            return r

        with patch.object(self.cmd, "task_plan_synch", sync), patch.object(self, "m535", run):
            r = self._touch_off(Z=0.)
        shown = self.shown()
        z, sent = self.zero()
        print("PLANE", point, order, r.get("record"), self.params[5232], shown, z.get("error"), sent)
        self.assertEqual(order, ["enter", "exit", "before", "after"])
        self.assertTrue(r["ok"])
        self.assertEqual(self.params[5232], -1. if point == "enter" else 0.)
        if point != "after":
            self.assertEqual((r.get("record"), shown), ("G54: record not confirmed", (None, True)))
        self.assertFalse(z["ok"])
        self.assertEqual(sent, [])
```

## Vergleich im temporären Auszug

Nur den Vergleich in `gateway_util.py:1859` versuchsweise geändert.
Die Grenze bezieht sich auf den vorher aus der Datei gelesenen Stempel.
Für zwei Dateizahlen erlaubt dieses Intervall nur gleiche sechs Stellen.
Bei voller Genauigkeit des Rücklesewerts bleibt eine halbe Stelle als
Reserve für die Rundung des früheren Stempels. Die Schreibweise als
Intervall berücksichtigt den bestehenden Test mit 1,0000005 gegen 1.

```diff
-    if any(not abs(float(prior[k]) - float(v)) <= PROV_XYZ_EPS for k, v in kept.items()):
+    if any(not (float(prior[k]) - PROV_XYZ_EPS_FILE <= float(v) <= float(prior[k]) + PROV_XYZ_EPS_FILE) for k, v in kept.items()):
```

Dieselbe Auswahl samt `test_wcs_records_gateway.py`, `test_gateway_util.py`
und `test_twp_prov.py` ergab 550 bestanden einschließlich der elf neuen
Fälle, dazu 2077 Untertests. Der Versuch blieb im temporären Auszug.

## Weitere Prüfungen am unveränderten Kopf

- [R767](maschinentag.r767.codex-probes.md) und [R768](maschinentag.r768.codex-probes.md) unverändert zusammen 22 grün. Nur `Plane::test_after` rot wie oben beschrieben.
- Die zwölf Backend-Dateien aus R768 ergaben 1129 bestandene Tests und 2420 bestandene Untertests.
- `git diff --check a5be9e8a..b86581a8` sauber. Kein neuer nativer Lauf.
