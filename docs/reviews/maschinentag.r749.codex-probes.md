# R749 · Schreibentscheidungen und Manual · 21. Dezember 2026

B an `d81fda21..344258dcb0ccb4d2f82cac38f7c778177bc57d5e`.
A ist der Plan `~/claude-work/admission/plan-3b2-v12.md`, Punkte 1–8
und die fortgeltenden Teile. Alle eigenen Läufe waren offline in
temporären Git-Auszügen mit Fake-Bindung. Keine Maschine, LAN-Sim oder
Gate-Übernahme. Die Spalte „geschrieben“ meint den Aufruf der Bindung.
Ob Task den Befehl ausführen würde, misst diese Probe nicht.

## Prüfungen am Kopf

Im Verzeichnis `lcnc-gateway` mit dem Python der Gateway-Umgebung.
Wegen des reproduzierbaren Hängers schon bei `asyncio.to_thread(lambda: 1)`
liefen die isolierten Fake-Tests außerhalb der Sandbox.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q \
  test_admission_fields.py test_macros_gateway.py::RunMacro test_g30.py \
  test_link_ownership.py test_payload_contract.py test_write_right.py \
  test_tool_load_gateway.py test_feature_switches.py::TestTheJobs \
  test_command_dispatch.py::TestHandlerExecution test_coord_gateway.py::TestTouchoff \
  test_button_gates_d.py test_button_gates.py
```

- **747 Tests und 1081 Untertests grün** in 27,54 s.
- In einer separaten Kopie nur die Ersetzungslisten aus
  `~/claude-work/admission/{c,b}_mutants.py` per AST gelesen. Jeweils eine
  Ersetzung am Original, neuer pytest-Prozess, `-x`. Nach Ergänzen der
  anfangs fehlenden Testdaten waren die Grundläufe mit 175 Tests und 172
  Untertests bzw. 67 und 33 grün. **59/59 und 18/18** mit Exit 1 und
  FAILED oder SUBFAILED. Abschließend `gateway.py` bytegleich zum Git-Objekt.
- Die [R748-Proben](maschinentag.r748.codex-probes.md) zeigen jetzt beim
  direkten MDI einen echten Poll im Befehlsfaden, bei Wechsel + MDI
  zwei, beim Touch-off aus MANUAL zwei. Die alten Eingriffe beim
  Folgepoll innerhalb derselben Entscheidung erreichen ihre Stelle
  nicht mehr. Bei offener Basis und Referenzverlust vor der automatischen
  Lesung gingen für Start und Step weiter je ein Wechsel nach MDI und
  vier Lesezeilen hinaus, kein AUTO. Das ist die dokumentierte Grenze
  MT-I207. Beim Löschen aller Zeilen hatte weiterhin nur P1 einen Admit.

## MT-I208 · Ein anderer Client speichert, während der Start die Basis prüft

`_basis_admit` ruft zuerst `_basis_refusal` auf. Schon
`_toolsetter_basis → _current_ini_path → getattr(…,"ini_filename")`
nimmt das Bild im Schreibfaden. Erst dann kommt `load_section`.
Die Einstellungssperre schützt auch `bind` mit seinem Schreiben von
`last_seen` (`gateway.py:4847–4850,4967,10258,12080–12108`,
`settings_store.py:235–243,340–345,435–451`). Die Basis bleibt gleich.
Der Controller wechselt während der Sperre. Der Test ändert nur die
Quelle des Fake-Kanals. `WriteChannel.poll` kopiert die Werte wie bisher
(`link_fixture.py:153–179`).

| In AUTO mit bestätigter Basis | d81fda21 | 344258dc |
|---|---|---|
| Cycle Start, IDLE bleibt | AUTO_RUN, ok | AUTO_RUN, ok |
| Cycle Start, IDLE → READING | busy, kein Aufruf | **AUTO_RUN, ok** |
| Step, IDLE → READING | pause first, kein Aufruf | **AUTO_STEP, ok** |
| Cycle Start, Referenz weg | not homed, kein Aufruf | **AUTO_RUN, ok** |

Gleicher Ablauf ohne Werkzeugsetzer-Abgleich, ohne Flag-Schreibung
und ohne automatische Koordinatenlesung. Die Startfrage bleibt aktiv,
die Testbasis von `_StartCoord` vereinfacht u. a. die Textprüfung.
Bei READING ist die Folge am neuen Kopf
`poll(IDLE) → save under lock → blocked → before save(READING) → basis read → auto`.
Am alten Kopf folgen auf die Basis noch zwei Polls mit READING.
Eine Kontrolländerung allein im Test rief nach erfolgreicher
`_basis_refusal` in `_basis_admit` einmal `_write_image_renew()` vor
`admit()` auf. Damit waren alle vier Fälle grün. Das isoliert die Ursache.
Bei der Umsetzung müssen auch die INI-Zuordnung und alle anderen
Zulassungsterme für das endgültige Bild gelten.

<details>
<summary>Ausführbare Gegenprobe für beide Köpfe als test_r749_basis.py im temporären Gateway-Auszug</summary>

```python
from pathlib import Path
import threading as th
import tempfile
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
import test_start_coord as sc
import gateway as g
import linuxcnc as l
import settings_store as ss


class Real(sc._StartCoord):
    def setUp(self):
        self.gates = {
            k: getattr(g, k)
            for k in (
                "_start_guard",
                "_start_admit",
                "_program_start_refusal",
                "_toolsetter_sync",
                "_toolsetter_basis",
                "_basis_admit",
            )
        }
        super().setUp()

    def probe(self, cut, action, loss=False):
        self.confirm()
        self.order.clear()
        self.ctl.calls.clear()
        st = self.conn.stat
        st.task_mode = l.MODE_AUTO
        st.joint = tuple({"homing": 0} for _ in range(9))
        log = []
        with tempfile.TemporaryDirectory() as d, ThreadPoolExecutor(1) as ex:
            store = ss.SettingsStore(Path(d) / "settings.json", g._current_ini_path)
            store.save_section("toolsetter", {}, base_rev=0)
            token = "a" * 32
            store.save_device(ss.token_hash(token), "test", "local")
            real_lock = store._lock
            save = store._save_all
            read = store.load_section
            poll = st.poll
            entered = th.Event()
            writing = th.Event()

            def worker():
                return th.current_thread().name.startswith("command")

            def poll_stat():
                if worker():
                    log.append(("poll", st.interp_state))
                return poll()

            def save_all(data):
                log.append("save under lock")
                writing.set()
                assert entered.wait(2)
                if cut and loss:
                    st.homed = (0, 0, 0)
                elif cut:
                    st.interp_state = l.INTERP_READING
                log.append(("before save", st.interp_state))
                save(data)

            class ObserveLock:
                def __enter__(self):
                    if worker() and writing.is_set() and real_lock.locked():
                        log.append("blocked")
                        entered.set()
                    real_lock.acquire()

                def __exit__(self, *args):
                    real_lock.release()

            def section(name):
                if name != "toolsetter" or not worker() or writing.is_set():
                    return read(name)
                writer = ex.submit(store.bind, token, "local")
                assert writing.wait(2)
                value = read(name)
                assert writer.result()
                log.append("basis read")
                return value

            with (
                patch.multiple(g, **self.gates),
                patch.object(g, "_settings_store", store),
                patch.object(st, "poll", poll_stat),
                patch.object(store, "load_section", section),
                patch.object(store, "_lock", ObserveLock()),
                patch.object(store, "_save_all", save_all),
                patch.object(g, "_resolve_var_file_path", return_value=None),
            ):
                reply = self.send(self.start(action))
            writes = self.writes()
            print(action, cut, loss, log, writes, reply.get("error"), reply.get("ok"))
            assert "blocked" in log
            if cut:
                self.assertEqual(writes, [])
            else:
                self.assertTrue(writes)

    def test_real_auto(self):
        self.probe(True, "start")

    def test_real_step(self):
        self.probe(True, "step")

    def test_real_home(self):
        self.probe(True, "start", True)

    def test_real_auto_control(self):
        self.probe(False, "start")
```

</details>

Eine zweite Probe mit `test_toolsetter_sync.TestProgramStartSync` und
dessen neutraler Startfrage setzte `SECTION` in denselben temporären
Store und sperrte beim ersten Abgleich im Befehlsfaden. Bei READING
schrieb der alte Kopf weder aus MANUAL noch aus MDI etwas. Der neue
schrieb aus MANUAL `mode(3)`, aus MDI den ersten Parameterblock
`#3004=2000.000000 …`. Die spätere Ablehnung kommt zu spät.
Ohne Zustandsänderung erreichten beide Köpfe die beiden Parameterblöcke.
Bei `_toolsetter_sync` und den RFL-Werten steht die Klasse schon **vor**
der Basis (`gateway.py:12140–12142,13922–13924`). Dort reicht ein frischer
Idle-Term allein nicht.

## MT-I209 · Lesen der INI innerhalb der Entscheidung

Zwei weitere Versuche. Jeweils änderte sich die Quelle in
`linuxcnc.ini.find` des Befehlsfadens. Alle Aufrufe im Event-Loop
blieben unverändert. Keine Manipulation von `hold`, `poll` oder Gates.

1. `test_feature_switches.TestTheJobs`, die originale Funktion
   `_declared_linear_unit` vor dem Fixture sichern und wieder einsetzen.
   MANUAL, `program_units=2`, INI-Pfad gesetzt. Das INI-Double liefert
   für TRAJ/LINEAR_UNITS „mm“ und setzt dort `interp_state=INTERP_READING`.
   Die beiden Nachrichten waren `probe_run` mit Routine
   `probe_z_minus_wco` und `vars=self.PROBE` sowie `set_params` mit
   `sets={"probe":self.PROBE}`. Auf beiden Wegen ruft
   `_admit_switch` nach der Einheitenprüfung nochmals
   `_interp_idle_refusal` auf. Alt verweigert das den Wechsel. Neu
   geht **in beiden Fällen mode(3)** hinaus. Erst die Parameter
   bleiben stehen. Ohne Wechsel auf READING kamen bei der Probe an
   beiden Köpfen der Modus, die Werte und der Aufruf der Routine an.
   Siehe `gateway.py:6777–6782,12229–12234,12312–12339,14501–14503`.
2. `test_command_dispatch.TestHandlerExecution`, `cmd=self._rcs()`,
   INI-Pfad gesetzt, `_kins_decl_cache=None`. Das Double wirft beim
   Lesen von KINS/KINEMATICS `OSError`, damit die Erklärung ungelesen
   bleibt. Beim ersten solchen Aufruf im Befehlsfaden zusätzlich
   `st.homed=(0,)*len(st.homed)`. Sende `{"cmd":"mdi","text":"G0 X1"}`.
   Alt „Not homed“, kein Aufruf. Neu **mdi("G0 X1"), ok**. Ohne
   Referenzverlust schrieben beide. Der INI-Pfad hat das Bild bereits
   angelegt, bevor `_controller_read` explizit pollt
   (`gateway.py:3639–3654,16642–16652,16977–16983`). Die Probe prüft
   die Referenz bei fehlender Deklaration, ohne eine neue Kinematikregel
   vorauszusetzen.

## A · Zwei Fälle für den Bau

- **Einfacher Run from line.** Wie
  `test_a_plain_run_from_line_with_its_spindle_writes_in_order` mit
  `_with_program()`, `_rcs()`, bekanntem Flag, keinem eingerichteten
  Werkzeugsetzer, MANUAL und `state=3`. Das Double zeichnet beim
  Spindelaufruf den Status auf und modelliert danach einen erfolgten
  Befehl mit `state=1`. Bei `spindle_dir="forward", spindle_speed=1000`
  ergab sich **spindle(1,1000) bei ERROR → mode(2) bei DONE → auto(0,4)**.
  Die Reihenfolge ist gemessen, der Zustandswechsel ist modelliert.
  [Task löscht die Fehlermarker beim Einlesen eines neuen Befehls](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L3394-L3407).
  Auch wenn der Status danach EXEC bleibt, wäre die Spindel schon angefordert.
- **Wiederwahl.** `TestHandlerExecution._rcs()`, veröffentlichter
  `_payload(inpos=True,current_vel=0.0,task_mode=MODE_MANUAL)`,
  Controller inzwischen MDI, IDLE, stehend, ERROR und
  `queued_mdi_commands=1`. Das heutige `handle_command` mit
  `{"cmd":"set_mode","mode":1}` und dem registrierten Schreiber
  schreibt `mode(1)` und antwortet ok. Das ist der gewöhnliche Wechsel.
  Für die neue Wiederwahl muss die Absicht schon in der Nachricht erkennbar
  sein, wenn die erste Gateway-Lesung bereits MDI sieht.

## Q749-4 · Was bei passender Seriennummer noch ausstehen kann

Geprüft mit dem lokalen Quellauszug `~/claude-work/bg/upstream-2.9.4`.
Die SHA-256-Werte der beiden Task-Dateien stimmen mit `sources.json`
überein. Debian-Patches habe ich nicht abgeglichen.

- In [R748](maschinentag.r748.codex-probes.md) ist der Marker der
  vorher eingereihte MDI-Befehl aus Umlauf 2. Der später abgewiesene
  PLAN_RUN aus Umlauf 3 liefert das spätere Echo. Das belegt
  `serial_reached`. Es belegt **keine** zurückgebliebene fremde MDI
  bei exakt passendem Echo der im Interpreter gescheiterten Zeile.
- Für den tatsächlichen [INTERP_ERROR in MDI](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L2268-L2278)
  räumt [emcTaskAbort](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctask.cc#L225-L254)
  den offenen Befehl und die Interpreterliste und stellt selbst wieder
  eine Synch ein. [mdi_execute_abort](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L634-L653)
  leert die separate MDI-Warteschlange. Dann folgt
  [emcAbortCleanup](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctask.cc#L743-L749).
  Der [Interpreter ruft die konfigurierte Abbruchroutine auf](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/rs274ngc/rs274ngc_pre.cc#L2626-L2649).
  Am geprüften Kopf bindet etwa `examples/sim_config/lcnc_suite_sim_3axis_xyz.ini:173`
  die Routine `subroutines/probe_basic/on_abort.ngc:5–9` ein.
  Darin stehen unter anderem M5 und M9. Die kanonischen Aufrufe für
  [Spindel aus](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emccanon.cc#L1945-L1953)
  und [Flut aus](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emccanon.cc#L2344-L2351)
  stellen wiederum Befehle in die Interpreterliste. Dafür braucht es
  keinen nächsten Schreiber auf dem Befehlskanal.
- Schon die Synch genügt als Gegenbeispiel. Bei freier Bewegungsqueue
  [entnimmt Task einen Befehl](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L2604-L2641).
  Die [Synch wartet auf Motion und I/O](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L1575-L1580).
  Sind beide fertig, [wird exec DONE](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L2680-L2693).
  Erst im nächsten Ausführungsschritt kommt der Aufruf. Der Fehlermerker
  hat in der [Gesamtentscheidung](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L3540-L3565)
  Vorrang. Das exakte Echo kann stehen bleiben. Die
  [Python-Schnittstelle](https://linuxcnc.org/docs/2.9/html/config/python-interface.html)
  meldet bei `wait_complete` auch ERROR als Ergebnis. [Die Bindung](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/usr_intf/axis/extensions/emcmodule.cc#L212-L249)
  verlangt bei gleicher Nummer und ERROR keinen weiteren Leerbeweis.
  Ein späteres Echo kann den Warteaufruf sogar mit DONE beenden.
- Bestehende Aufnahme `~/claude-work/admission/mdi-err-20261221/mdi_error_probe.json`,
  Schritt „interp error: G1 X1 F0“, Echo 7, durchgehend ERROR, IDLE, Queue 0
  und MDI. Bei **0,1356 s** war exec 2, danach bei **0,1398 s** wieder 7,
  bei **0,2366 s** dann 5 und erst bei **0,3402 s** wieder 2.
  In `mdi_error_probe2.json` geht bei G38.2 ohne Kontakt Echo 37
  von ERROR bei 2,0714 s über EXEC nach DONE bei 2,3766 s.
  Die Samples zeigen weitere Zustandswechsel unter gleichbleibendem
  Echo. Sie verraten weder den Inhalt des offenen Befehls noch
  protokollieren sie einen eigenen Aufruf von `wait_complete`.
- [Manual aus MDI oder AUTO](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L2125-L2170)
  kann einen ausstehenden Befehl verwerfen. Bei bereits aktivem MANUAL
  entfällt dieser Abbruchzweig. [Die Wahl des Bahnmodus](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctask.cc#L264-L282)
  bleibt relevant.
