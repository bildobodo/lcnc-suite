# R855 · Einträge und Vorzeichen je Tischgelenk

Geprüft im Export von `69f538ba108c89e05c970ab99f40198732d24807` unter `lcnc-gateway/`, mit der Fake-Bindung des Projekts. `git diff --check aa05002d..69f538ba` war sauber. Kein eigener Browser-, VM- oder Maschinenlauf.

## Nachprüfung am Kopf

Die Python-Blöcke aus [R853](maschinentag.r853.codex-probes.md) und [R854](maschinentag.r854.codex-probes.md) unverändert als `q853.py` und `q854.py` ablegen. Den folgenden neuen Block als `q855.py` speichern.

```sh
python3 -m pytest -qs -o addopts= test_rotary_sides.py test_table_axes_gateway.py test_cal_gateway.py::TestTheHeadAtAProbe \
  q854.py q853.py \
  -k 'r854 or (test_q and not Proof854) or test_rotary_sides or test_table_axes_gateway or TestTheHeadAtAProbe'
python3 -m pytest -q -o addopts= q855.py -k r855
```

Die erste Auswahl bestand mit 108 Tests und 17 Untertests, die zweite mit vier Tests und neun Untertests. Der Filter im ersten Lauf vermeidet die doppelte Ausführung geerbter Fälle.

* Die R854-Probe mit gegenläufigen Drehungen gab bei A = 10° nur C als Tischachse zurück. Der Fake erhielt keinen MDI-Befehl. Beim Original kamen der Parameterblock und `O<probe_z_minus_wco> CALL` an.
* Die neue Probe prüft die Übernahme in beiden Richtungen. Die Rückkehr zum Original erweitert die einmal eingeschränkte Menge nicht. Mit A = 0° und C = 20° blieb der Aufruf erlaubt. Drei Einträge für A gaben A ebenfalls nicht frei.
* Zwei verschiedene Gelenke auf derselben Tischgruppe blieben zulässig. Für fehlendes `sign` und JSON `null` verwendet der Viewer den Faktor +1 (`src/viewer/kinematics.ts:62`). Der boolesche Wert `true`, die Zeichenkette `"-1"`, abweichende Faktoren und die geprüften Nachbarwerte von ±1 gaben A nicht frei.

## Rückvergleich der Modelltests

Die Datei `test_rotary_sides.py` des neuen Kopfs lief gegen drei Stände von `rotary_sides.py`. Für die älteren Stände lagen beide Dateien jeweils in einem eigenen Verzeichnis neben `lcnc-gateway/` im Export, sodass die Tests dieselben Modellpfade verwendeten. Aufruf je Verzeichnis mit `python3 -m pytest -q -o addopts= test_rotary_sides.py`. Die 82 Fälle sind in der ersten Auswahl bereits enthalten.

| Implementierung | Bestanden | Rot |
|---|---:|---|
| `44beb233` | 77 | gegenläufiger Eintrag, gleichsinniges Duplikat, Faktoren 1e-9, 0.5 und 2 |
| `cb307aa0` | 79 | Faktoren 1e-9, 0.5 und 2 |
| `69f538ba` | 82 | keine |

## q855.py

```python
from math import nextafter
import q853
import gateway as g

CONTROLLER_RESTS = True

class Probe855(q853.Proof):
    def check855(self, change, axes, a, c, allow):
        self.setup_map("XYZAC")
        original = self.model_for("AC")
        g._take_table_joints(original)
        changed = self.model_for("AC")
        change(changed["kinematics"])
        g._take_table_joints(changed)
        self.assertEqual(g._table_axes(), set(axes))
        g._take_table_joints(original)
        self.assertEqual(g._table_axes(), set(axes))
        self.at(a=a, c=c)
        result, sent = self.run_one("probe")
        self.assertEqual(result["ok"], allow, result)
        if allow:
            self.assertEqual(sent[-1], q853.CALL)
        else:
            self.assertEqual(sent, [])
            self.assertEqual(result["error"], q853.m.command_policy.HEAD_NOT_UPRIGHT)

    def test_r855_shared_group(self):
        self.check855(lambda ks: ks[0].pop("sign"), "AC", 10, 20, True)

    def test_r855_inverse_preserves_c(self):
        self.check855(lambda ks: ks.insert(0, dict(ks[0], sign=-1)), "C", 0, 20, True)

    def test_r855_triplicate(self):
        self.check855(lambda ks: ks.extend([dict(ks[0]), dict(ks[0], sign=-1)]), "C", 10, 0, False)

    def test_r855_signs(self):
        for value, allowed in [(1, True), (-1.0, True), (None, True), (True, False),
                               ("-1", False), (1e-9, False), (-2, False),
                               (nextafter(1.0, 0.0), False), (nextafter(-1.0, -2.0), False)]:
            with self.subTest(value=value):
                self.check855(lambda ks: ks[0].update(sign=value), "AC" if allowed else "C",
                              10, 0, allowed)
```
