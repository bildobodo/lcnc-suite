# R811 · Statuswahrheit · Gegenproben am 25. Dezember 2026

Kopf `4d0072eca6c7c94538cbadc63e6509c3179c62d9` aus Git in einem temporären Verzeichnis. Vorhandene Python-Umgebung, `fake_linuxcnc`, lokale Test-Sockets und temporäre Dateien. Die Proben B und C untersuchen die heutigen Funktionen und die Reihenfolge, die eine asynchrone Erstübernahme ermöglichen würde. Stufe 3 ist noch ein Plan.

## A · Stufe 2

[R810 B](maschinentag.r810.codex-probes.md) mit demselben Aufbau am neuen Kopf wiederholt. Die Protokollierung fragt jetzt `silent_since == last_hb_mono`. Der Test ändert den Merker nicht. Takt der Herzschläge 100 ms, Frist 3 s, Pausen jeweils 3,15 s in der Schleife des Testservers.

| Anfang und Störung | Beobachtung |
|---|---|
| Scharf, eine Pause | Erster überfälliger Blick bei 3,18 s. Bei 3,69 s Alter 0,04 s. Weiter scharf. |
| Scharf, zwei Pausen | Um 3,18 s erst überfällig, dann Herzschlag gebucht und alter Merker ungleich. Um 6,37 s der erste überfällige Blick auf das neue Lebenszeichen. Um 6,87 s Alter 0,02 s. Weiter scharf. |
| Unscharf, zwei Pausen | Dasselbe Muster bei 3,18 und 6,36 s. Bei 6,87 s Alter 0,09 s. Weiter verbunden. |
| Scharf, dann wirklich still | Ab dem letzten verbuchten Zeichen nach 3,82 s entschärft, nach 4,82 s `ending`, nach 4,83 s aus `_clients` entfernt. |
| Unscharf, dann wirklich still | Nach 3,82 s `ending`, nach 3,83 s entfernt. |

Die beiden Stillen liefen separat mit `TestASilentScreen`, `LIMIT=3`, anfangs 0,2 s über `alive` versorgt. Danach keine weiteren Zeichen. Die Messwerte für das Entfernen gelten für diese Läufe.

119 Tests und 64 Unterfälle bestanden in 146,15 s. Die Reihenfolge enthält insbesondere das vormals rote Paar aus R810 D.

```sh
python3 -m pytest -o addopts= -q test_hb_budget.py test_write_right.py::TestHalOutputs \
  test_client_watch.py test_last_screen.py test_estop_receipt.py test_stop_lane.py \
  test_estop_reset_outcome.py test_install_guide.py
```

## B · Alter Ladebeleg vor dem ersten übernommenen Stand

Die Probe trennt bei der zweiten Variante das Lesen des Belegs von der ersten Verwertung des Rohpfads, wie es bei zwei unterschiedlich schnellen Aufgaben möglich ist. Sie benutzt den Belegschreiber des heutigen `StatusRuntime`. Das Zurückziehen vor dem Laden gelingt in beiden Varianten. Ausführung aus `lcnc-gateway/`.

```python
import fake_linuxcnc
fake_linuxcnc.install()
from gateway_util import read_load_record, write_load_record
from test_status_runtime import TestLoadRecord
from tempfile import TemporaryDirectory

for first in (True, False):
    with TemporaryDirectory() as tmp:
        file = tmp + "/loaded_program.json"
        old, new = tmp + "/old.ngc", tmp + "/new.ngc"
        inst = (10, 20)
        write_load_record(file, inst, old)
        rt = TestLoadRecord().runtime(file, inst)
        p = rt.program
        p.gen_now = lambda: 1
        if first:
            rt.program_tick(old, True, .01)
        else:
            rt._record_read = True
            p.restore(read_load_record(file, inst)[0])
        rt.begin_program_change()
        assert rt.withdraw_load_proof()
        p.gen_now = lambda: 2
        p.request_load(new, 1, before=old, gen=2)
        p.open_answered(2, False, 1.1)
        rt.end_program_change()
        for raw, t in ((old, 1.2), (None, 1.3), (None, 1.4)):
            rt.program_tick(raw, True, t)
            print(first, raw, p.program_id("E"), read_load_record(file, inst))
```

| Stand nach Ablehnung | Erstübernahme abgeschlossen, ID und Datei | Nur Beleg gelesen, ID und Datei |
|---|---|---|
| `old.ngc` | keine, `unsettled` | keine, `unsettled` |
| leer und idle | keine, `(None,)` | **`E.2`, `(old.ngc,)`** |
| wieder leer und idle | keine, `(None,)` | keine, `(None,)` |

In der zweiten Variante erzeugt das erste `update` nach der Ablehnung `status.program_restored`. Der nächste Zyklus entfernt den Vorbehalt, während der alte Pfad noch gesetzt ist. Ein asynchroner Schreiber kann genau in diesem Fenster auch bei Prüfung der aktuellen Nummer einen Auftrag annehmen.

**Gleicher Name, anderes Ziel.** Im temporären Ordner zwei verschiedene Dateien mit gleicher Änderungszeit angelegt. Nach leerem ersten Stand `job.ngc` als Symlink auf A erfolgreich mit Generation 1 geladen. Symlink durch einen auf B ersetzt und nach 2,1 s denselben Rohpfad erneut über `LoadedProgram.update` gegeben. `canonical_path` lieferte B, `_loaded_canon` blieb A, keine Ereignisse, `program_id` blieb `E.1`, `preview_file_changed` war falsch. Diese Probe betrifft die beiden genannten Entscheidungen.

## C · Dateizugriffe in der Schleife

- **Softlimit.** In einer Unterklasse von `test_sl_gateway.TheHeldMoveOff` zuerst `test_one_bounded_joint_step_into_the_common_interval()` gegen den Recorder ausgeführt. Danach Servo-Periode im Cache, `_joint_acc_cache is None`. Erst hier `gateway._ini_file` mit 80 ms Verzögerung umhüllt und an die Test-INI weitergereicht. Im laufenden Eventloop unmittelbar vor `self.tick()` einen 5-ms-Timer gesetzt. Erster Tick öffnete die INI im selben Eventloop, Timer nach 80,3 ms. Zweiter Tick ohne weitere Öffnung, Timer nach 5,1 ms. Cache danach `{0: 1000.0}`.
- **Werkzeugsetzer.** Aktives veröffentlichtes Programm, passender Dateiname, `published_toolsetter.routine` wahr, angenommene Basis und bereits versuchtes Rücklesen. Der Spy für `realpath` sah `_ts_poll → _ts_read_back_due → _ts_attempt_key → _ts_program_identity → canonical_path` auch ohne neues Rücklesen.
- **Fehlgeschlagene Vorschau.** Passendes `failed_attempt` ohne Pin, gleiche Programmkennung, Datei und Änderungszeit. Planung eines weiteren Jobs im Test unterdrückt. `_drift_edge` erreichte `getmtime` und danach über `failed_holds → live_ctx → get_machine_units → _ini_open` den INI-Spy. Das ist ein zusätzlicher Weg zur Datei neben der direkten Zeitabfrage im Poller.
