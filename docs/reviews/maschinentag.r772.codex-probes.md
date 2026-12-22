# R772 · Wiederanlauf nach Aus und erneutem Ein

Stand `4ce5f909` im isolierten Git-Auszug. Eigene Tests mit Fake-LinuxCNC.
Für die nativen Fälle habe ich die vorhandenen Berichte und den Unterschied
der beiden getesteten Commits geprüft.

## Eigene Läufe

Die [Proben aus R771](maschinentag.r771.codex-probes.md) laufen direkt am
Produktstand. `test_review771.py` und `test_mode771.py` ergeben **12/12 grün**.
Der damalige Mock von `_stop_marks` ist hier entfallen. Alle sechs alten
Aufträge melden „Machine Off came first — press again“. Die neuen
Aufträge nach Ein gelangen zur Bindung. Auch mit zusätzlichem Spindel-
oder Achsenstopp bleibt die alte Schreibung aus. Die separate Probe
`Mode` zeigt weiterhin den vorbereitenden Wechsel nach MDI.

**7/7 zusätzliche Proben grün.** Für die sechs WebSocket-Fälle gilt
dieselbe Anordnung wie in R771. Seite A wartet hinter fünf Overrides.
Seite B schaltet aus und wieder ein. Die späte Kontrolle empfängt den
Prüfauftrag erst nach beiden Antworten. Die Tabelle nennt die beobachteten
Aufrufe nach `state(3)`, `state(4)`, ohne die Overrides.

| Auftrag | Vor Aus empfangen | Nach erneutem Ein empfangen |
|---|---|---|
| Z-Kompensation einschalten | `OFF_CAME_FIRST`, keine HAL-Nachricht | `ok`, einmal `{"compensation_enable": True}` |
| `jog_cont_multi`, Lease 3, X und Y | `OFF_CAME_FIRST`, kein Jog | `ok`, Jog X mit 5 und Y mit 6 |
| Spindel rückwärts | `OFF_CAME_FIRST`, kein Spindelaufruf | `ok`, `spindle(-1, 200.0)` |

Für die Kompensation zeichnet der Test an der Grenze `_hal_write` auf.
Damit sind die Zulassung und die Übergabe geprüft. Der Zustand eines
HAL-Pins oder eine Z-Bewegung war kein Messwert.

`Places` prüft im Kleinen zwei in umgekehrter Reihenfolge verbuchte Aus.
Die höhere Empfangsnummer bleibt maßgeblich. Ein dazwischen empfangener
Programmstart bleibt gesperrt. Spätere Rechte bleiben frei. Dies gilt
auch dann, wenn die MDI-Zeile formal einem Lesejob gehört. Die Probe prüft
die Markenauswahl und die Reihenfolge, keine Ausführung eines Programms.

## Wiederholung

In einer Testkopie von `lcnc-gateway/` die zwei genannten R771-Dateien
und den folgenden Block als `test_review772.py` ablegen. Die explizite
Auswahl vermeidet die doppelte Ausführung der geerbten Tests.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s \
  test_review771.py test_mode771.py
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s \
  test_review772.py::Extra::test_comp_old \
  test_review772.py::Extra::test_comp_new \
  test_review772.py::Extra::test_two_axes_old \
  test_review772.py::Extra::test_two_axes_new \
  test_review772.py::Extra::test_reverse_old \
  test_review772.py::Extra::test_reverse_new \
  test_review772.py::Places
```

```python
import test_review771 as base

s, g = base.s, base.g
CONTROLLER_RESTS = True


class Extra(base.Power):
    def compensation(self, late):
        def hal(payload):
            self.cmd.calls.append(("hal", (payload,), {}))
            return True

        self.enterContext(s.mock.patch.object(g, "_hal_write", hal))
        self.cycle({"cmd": "set_compensation", "enable": True}, "hal", late=late)
        self.assertEqual([a[0] for n, a, _ in self.cmd.calls if n == "hal"],
                         [{"compensation_enable": True}] if late else [])

    def test_comp_old(self):
        self.compensation(False)

    def test_comp_new(self):
        self.compensation(True)

    def test_two_axes_old(self):
        self.cycle(s.BOTH, "jog")

    def test_two_axes_new(self):
        self.cycle(s.BOTH, "jog", late=True)

    def test_reverse_old(self):
        self.cycle({"cmd": "spindle_reverse", "speed": 200}, "spindle")

    def test_reverse_new(self):
        self.cycle({"cmd": "spindle_reverse", "speed": 200}, "spindle", late=True)


class Places(s._Arrived):
    def test_interleaved(self):
        old = g._receipt_right(self.writer, "auto_run")
        first = g._receipt_right(self.writer, "machine_off")
        middle = g._receipt_right(self.writer, "cycle_start")
        second = g._receipt_right(self.writer, "machine_off")
        new = g._receipt_right(self.writer, "auto_step")
        resume = g._receipt_right(self.writer, "cycle_resume")
        own = s.types.SimpleNamespace(owns=lambda name, args: True)
        for off in (second, first):
            g._arrivals.stopped(s.arming.POWER, off.off_place)
            for right in (old, middle, new, resume):
                for call in (("require_armed",), ("mdi", "(own)"), ("mode", base.lc.MODE_AUTO),
                             ("spindle", 1, 200.), ("auto", base.lc.AUTO_RUN, 0)):
                    self.assertEqual(g._stopped_since(right, call, own),
                                     g.OFF_CAME_FIRST if right in (old, middle) else None)
        self.assertIsNone(g._stopped_since(first, ("state", base.lc.STATE_OFF), None))
```

**Bestehende Tests** · 481 Tests mit 723 Untertests grün. Aus dem
Repository-Stamm zusätzlich ein grüner Test der nativen Fallliste und
der zugehörigen Gateway-Texte.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short \
  test_stop_order.py test_rfl_spindle_gateway.py test_write_right.py \
  test_admission_fields.py test_jog_admission.py test_jog_lease_gateway.py
cd ..
python3 -B -m pytest -p no:cacheprovider -o addopts='' -q --tb=short \
  scripts/test_native_stage.py::test_the_rest_cases_are_a_variant_and_say_the_gateways_words
```

## Vorliegende LinuxCNC-Berichte

Geprüft wurden die `rows` der jeweiligen `report.json` unter
`~/claude-work/live-tier/`.

- `a757-rest-20261223T001442`, `4ce5f909` · Beide Zeilen warteten.
  Beide Antworten hatten `ok=false`. Beim Spindel-Stopp kam „A stop
  came first — press again“, bei Aus und Ein „Machine Off came first —
  press again“. In beiden Fällen blieb die Spindel laut Bericht stehen.
- `a757-rest-20261223T003847`, `c5bbcc77` · Der Spindel-Stopp blieb grün.
  Bei `rest-line-before-an-off` wartete die Zeile ebenfalls bis nach Ein,
  erhielt dann `ok=true` und die Spindel drehte. `git diff 4ce5f909..c5bbcc77`
  ändert ausschließlich `_PROGRAM_MARKS` in `gateway.py`. Es fehlt
  `power` in der gemeinsamen Menge für MDI und Programmstarts.
