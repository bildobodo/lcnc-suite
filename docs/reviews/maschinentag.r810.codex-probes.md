# R810 · Statuswahrheit · Gegenproben am 25. Dezember 2026

Kandidat `87c079e6a7b43d2ccf386d40126428130549ee14`, für den Testvergleich Basis `a8e7826b`. Temporäre Kopien aus Git, vorhandene Gateway-Umgebung, `fake_linuxcnc`. Nur lokale Test-Sockets, keine Maschine oder LAN-Simulation. Zeiten in B sind Zeiten der Ereignisschleife. HAL in A ist ein Aufrufprotokoll.

## A · Zwei Verbindungen und die Stopp-Spur

Aufbau wie [R809](maschinentag.r809.codex-probes.md), jetzt mit der eingebauten Empfangsordnung. `test_stop_lane._Lane`, Client 1 scharf für Reset, Client 2 unscharf für die Stopps. Jeder Eingang trägt das eigene `_receipt_right`. E-Stop im Status, Freigabe über den Herzschlag prinzipiell möglich. Im ersten Block die Befehlssperre halten, bei Abort bis `taken` warten, dann E-Stop und gegebenenfalls einen zweiten in denselben Auftrag geben. Sobald der Reset ebenfalls an der Sperre steht, freigeben.

| Reihenfolge | Befehle am Spy | HAL und Antwort |
|---|---|---|
| E-Stop, Reset | ESTOP, RESET | `connected=False` beim Eingang und nach ESTOP. Puls und `True` erst danach. Ohne Status-Echo erwartungsgemäß Ausgang unbekannt. |
| Abort, E-Stop, Reset | Abort, ESTOP | Zweimal `False`, kein Puls, kein `True`. „E-Stop pressed — reset again“. |
| Abort, E-Stop, weiterer E-Stop, Reset | Abort, ESTOP | Dreimal `False`, gleiche Ablehnung. |
| Reset bis zum Halt in `_probe_turn_tick` im Schreibthread, E-Stop, Thread weiter | ESTOP | Der Puls war schon draußen. Abbruchsignal gesetzt, zweimal `False`, `_estop_hold=True`. |

## B · Zwei getrennte Lücken mit gelesenen Herzschlägen dazwischen

`test_client_watch.TestASilentScreen`, vor `setUp` das Testlimit auf die 3 s des Produkts gesetzt. Echter lokaler uvicorn-WebSocket. Sender im Testthread über `alive` alle 100 ms. Die reguläre Wacht läuft alle 500 ms. Nach dem ersten verbuchten Herzschlag über `loop.call_later(0.03, ...)` im Gateway-Testserver einmal 3,15 s schlafen. Im Doppelfall nach dem ersten **gelesenen** Herzschlag hinter der ersten Pause denselben Ablauf noch einmal auslösen. Wacht und Verbuchung nur zum Mitschreiben umhüllt. Keine Manipulation der Frist oder der Reihenfolge im Reader.

| Fall | Erster überfälliger Blick | Dazwischen | Nächster Blick |
|---|---|---|---|
| Scharf, eine Pause | 3,18 s, Zähler 1 | Herzschläge | 3,68 s, Alter 0,05 s, Zähler 0, scharf |
| Scharf, zwei Pausen | 3,18 s, Zähler 1 | Bei 3,18 s gelesen, Alter 0, Zähler **1** | 6,37 s, Alter 3,18 s, **entschärft** |
| Unscharf, zwei Pausen | 3,18 s, Zähler 1 | Bei 3,18 s gelesen, Alter 0, Zähler **1** | 6,36 s, Alter 3,18 s, **heartbeat timeout** |
| Scharf, zwei Pausen, nur im Test nach `_book_heartbeat` den Zähler genullt | 3,18 s, Zähler 1 | Bei 3,18 s gelesen, Zähler 0 | 6,36 s, Zähler 1, scharf. Bei 6,86 s Alter 0,05 s, Zähler 0. |

Deterministisch ohne Schlaf mit `TestOneLook` reproduzierbar. Dessen Spy zeichnet die Entschärfung in `self.ended` auf. Beide Varianten ergeben am Kopf `[1]` statt `[]`. Je Variante eine neue Fixture verwenden.

```python
c = self.client(1, age=3.2, armed=not via_arm)
gateway._watch_client(1, c)
if via_arm:
    self.assertTrue(gateway._arm(c, gateway.link()))
else:
    gateway._book_heartbeat(c, {"cmd": "heartbeat"})
c.last_hb_mono -= 3.2
gateway._watch_client(1, c)
self.assertEqual(self.ended, [])
```

## C · Zu ergänzende Proben für den Bauplan

- `test_status_runtime._runtime(_Stat())`, Testinstanz `(10, 20)`, gesetzter Ladebelegpfad. Zwei `poll_and_serialize` in einen Pool mit einem Arbeiter geben. Jeweils im ersten Aufruf einen der beiden Zugriffe `status_runtime.read_load_record` und `write_load_record` an einem Event halten. Bei beiden Proben nach Eintritt genau ein `stat.poll()`, beide Futures offen. Nach Freigabe zwei Polls und beide Aufrufe fertig. Der Schreibfall greift schon für den ersten festgestellten Leerstand.
- Dasselbe ohne Ladebeleg mit `_Stat(file="/mock/path.ngc")`. Einen Poll fertig laufen lassen, dann nur `os.path.realpath` für diesen Namen halten. Zweiter Poll erreicht die Sperre, dritter wartet davor. Zähler 2, nach Freigabe 3. `LoadedProgram.update` löst auch den unveränderten Namen auf.
- Kalter Link mit `ini_filename="fake.ini"` über `link_fixture.using`. Parameterdatei, Ladebeleg und Werkzeugtabellenpfad aus der Probe genommen. In `gateway._ini_file` Aufrufer protokolliert und `OSError` ausgelöst. Ein `_poll_and_serialize()` erreicht sieben Öffnungsversuche. Drei über `_parse_kins_decl`, einen über `_spindle_before_homing`, drei über `_read_joint_map` aus Joint-Jog, Home und Softlimit. Das ist der Fehlerfall bei kaltem Cache.
- Standardpool mit einem belegten Arbeiter, Fake-Link, `_clients` leer, `_rfl_spindles.stopping()` wahr. Im echten `_status_poller` die Einreichung von `_rfl_spindle_seen` beobachtet, dann einen Client eingetragen. Nach 280 ms noch kein Aufruf von `_rfl_spindle_tick` und kein neuer Poll. Nach Freigabe ein Aufruf des Tick-Spys. Das Warten liegt vor der Rückkehr zur Client-Abfrage.

## D · Testauswahl und Reihenfolge

Gezielt 49 Tests und 28 Unterfälle grün in 57,19 s. In dieser Reihenfolge liefen `test_estop_receipt.py`, `test_install_guide.py`, `test_client_watch.py`, `test_admission_fields.py::TestKinsMode`, `test_write_right.py::TestHalOutputs`, `test_hb_budget.py`.

Im ersten, breiteren Lauf über elf Dateien fehlten meiner temporären Kopie die ausgelieferten TWP-Remaps. Mit `examples/sim_config` aus demselben Commit bestand `TestKinsMode`. Daneben scheiterten die Reset-Prüfungen in `TestHalOutputs` am vorzeitig erreichten „Safety latch not confirmed yet“. Dieses Paar isoliert die Reihenfolge sowohl an `a8e7826b` als auch an `87c079e6` mit einem grünen und einem roten Test.

```sh
python3 -m pytest -q \
  test_hb_budget.py::TestTheLoopDisarmsThroughIt::test_a_silent_armed_client_is_disarmed_by_the_loop \
  test_write_right.py::TestHalOutputs::test_a_reset_cut_after_its_pulse_says_so
```

Der erste Test hinterlässt `gateway._hb_life.held=True`. Mit eigener `HeartbeatLife(_LAST_SIGN_SEC)` allein für diesen Test und Wiederherstellung danach sind am Kandidaten beide grün. Das ist eine ältere Abhängigkeit der Testumgebung. Kein eigener vollständiger Gate-Lauf.
