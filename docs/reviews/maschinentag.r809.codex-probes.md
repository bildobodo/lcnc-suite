# R809 · Statuswahrheit · Gegenproben am 25. Dezember 2026

Kopf `a8e7826b38be7bfddbaf670a3fcb57409307851c`. Quellen aus `git archive`, vorhandenes `dist` des sauberen Kandidatenbaums in temporärer Kopie. Chromium unter der Projektsperre mit lokalem Mock. Gateway mit `fake_linuxcnc`, Spy für Befehle und HAL. Kein Zugriff auf Maschine oder LAN-Simulation. Die Messpunkte sind DOM, Nachrichten am Mock und Aufrufe am Spy. Sie sagen nichts über Schaltzeiten am Ausgang.

## A · Stufe 1 am Kandidaten

227/227 Fälle mit Vitest auf einem Worker in den elf Dateien aus [R808](maschinentag.r808.codex-probes.md) und `viewer/entrySettle.test.ts`. Die folgende Tabelle verwendet die Versuchsaufbauten B1–B5 von dort.

| Probe | Ergebnis |
|---|---|
| B1 · Bildcallbacks gesammelt, Worker und Timer laufen, ESTOP → ON, X von 12.345 auf 91 | Nach 3,1 und 4,4 s „Status 3 s old“ bzw. „Status 4 s old — values not current“, Opazität 1, X noch 12.345. Klicks vor Freigabe ergaben `estop`, `machine_off`. Nach Wiederkehr von Bildern und Status IDLE und 91.000. |
| B2 · Space auf E-Stop, Loslassen auf Reset, auch Druck während `status_error` | Jeweils nur `estop`. Auf Reset begonnen, über einen Fehler gehalten, mit und ohne Shift, kein Befehl. |
| B2 · Power aus → ein, Space mit und ohne Shift, Enter mit Wiederholung, alter Stand → OFF mit Shift | Jeweils nur einmal `machine_off`. |
| B2 · Space auf Reset, `cadence:false`, Delta mit `visEpoch:"stale"`, X = 22.000, Erholung, Loslassen | „Status not confirmed — values not current“ gesehen. Kein Reset nach Erholung. |
| B3 · Stick im Dialog | Im gezielten Lauf sind die neuen Gamepad-Fälle grün. Der frühe Zweig verbraucht jetzt beide Auslenkungen. |
| B4 · Ohne Karte bei 1600 × 1000, vierfacher Zoom | Vor dem Zoom drei Verlängerungen. Zahl blieb bei drei, `jog_lease_end` schon vor dem Loslassen. Neuer Druck im Ausschnitt 400 × 250 blieb ohne Start. Bei Maßstab 1 Start und Ende. |
| B4 · Nur Karte, X+ | Unverändert Start und Ende. Mit Y als sichtbarem X-Namen oder abgeschnittenem Wert (12 von 70 px) kein Start. |
| B5 · In der ausgelieferten JS-Kopie nur beim Ack die Trip-Referenz lokal gelöscht | Mit und ohne Takt war die Taste sofort weg. Nach 550 ms mit Takt standen Taste und Trip wieder da, ohne Takt fehlten beide. Der korrigierte Test nimmt den zweiten Weg. |

Zusätzliche Kontrollen mit freier Tastatur und normalem Statusstrom. ArrowRight startete und endete bei X = 12.345 und −1234.567 in 1600 × 1000, 1024 × 768, 800 × 600 und 600 × 800. Im letzten Fall lag Setup unter dem Fenster, der lange Wert belegte auf der Karte 110 px bei 104 px Spaltenbreite. Bei 390 × 844 lag auch das rechte Ende des Kartenwerts außerhalb (x ≈ 398), beide Versuche blieben folgerichtig ohne Start. Bei 1600 × 1000 mit `setAxes` auf XZ, XYZBC und XYZABCUVW starteten ArrowRight und PageUp auf den Indizes 0/1, 0/2 und 0/2.

## B · Gegenmodell für G5

Nur für diese Proben in einer temporären Kopie den vorgeschlagenen Erfolgsweg nachgebildet. Bei E-Stop am Anfang von `_stop_arrival` die Epoche erhöht und `_estop_holds_hal()` aufgerufen. Den Stempel beim Empfang des Reset im Test gesetzt, vor `trip_reset`, in `admit` und vor `_estop_hold = False` verglichen. Die zweite Sicherung in `_handle_locked` blieb unverändert. Das ist ein Test des Plans, kein vorliegender Bau von Stufe 2.

Verwendet wurden `test_stop_lane._Lane`, dessen `hold_lock` und `_SpyCmd`, eine freigegebene Verbindung, `_payload(is_estop=True, is_enabled=False)`, ein laufendes `HeartbeatLife` und ein aufzeichnendes `_hal_send` mit Rückgabe True. Je Nachricht `_receipt_right` gesetzt, Stopps über `_stop_arrival`, Reset über `_execute_client_command`. Kein Poll-Echo nach dem Reset, daher „Reset outcome unknown“ bei gesendetem Reset. Für die Probe war die Echo-Frist auf 120 ms verkürzt. Bereits vor dieser Wartezeit ging `connected=True` an den Spy.

### B1 · Zwei Warteschlangen

1. Befehlssperre halten. Im Fehlerfall Abort empfangen und warten, bis die Stoppspur ihn genommen hat.
2. E-Stop empfangen, in einer Variante noch einen zweiten mit Beitritt zum selben Job. Erst dann Reset empfangen. Bis zu zwei Einträgen in `_cmd_lock._line` warten. Im Fehlerfall steht der E-Stop noch in `_stop_lane.jobs`.
3. Sperre freigeben. Der Spy merkt bei jedem HAL-Aufruf die bisherige Liste der NML-Aufrufe.

| Eingänge | Epochenvergleich an allen drei Stellen | Reihenfolge am Spy ab dem ersten E-Stop-Eingang |
|---|---|---|
| E-Stop, Reset | 1 = 1 | HAL aus, NML E-Stop, HAL aus, Puls, NML Reset, HAL ein |
| Abort, E-Stop, Reset | 1 = 1 | HAL aus, NML Abort, Puls, NML Reset, **HAL ein**, NML E-Stop, HAL aus |
| Abort, E-Stop, E-Stop, Reset | 2 = 2 | HAL aus, HAL aus, NML Abort, Puls, NML Reset, **HAL ein**, NML E-Stop, HAL aus |

Gegenkontrolle unter der Sperre vor dem Puls. Bei einem E-Stop in `jobs` oder `taken` Reset abgelehnt. Beide Abort-Fälle ergaben nur Abort und E-Stop, ohne Puls und ohne HAL ein. Der erste Fall blieb unverändert.

### B2 · Der Schreibthread läuft schon, die Bindung noch nicht

Reset in Epoche 0 als `cmd_inflight_task` samt `cmd_abort_sign` führen. Im Schreibthread `_probe_turn_tick` mit zwei Thread-Events anhalten und freigeben. Beim Halt ist `admit` bestanden, der Spy noch leer. Nun E-Stop empfangen und dem Loop 50 ms geben. Epoche 1, Abbruchzeichen gesetzt, `task.cancelling() == 1`. Dann den Thread freigeben.

| Prüfung | NML-Aufrufe | Rückkehr |
|---|---|---|
| Nur die drei Planstellen | Reset, E-Stop | Task abgebrochen, HAL bleibt aus |
| Zusätzlich `stopped=lambda: epoch != _estop_epoch` | E-Stop | Task abgebrochen, HAL bleibt aus |

## C · Frist und Verbindungsanfang auf unverändertem Gateway

`ws_endpoint` mit Fake-WebSocket und ohne Link. Hintergrundstarter für den Versuch stillgelegt, am Await von `try_connect_lcnc` mit einem Event gewartet. Alle 500 ms einen Heartbeat in die Empfangsqueue gelegt und `_hb_stalled` ausgewertet. Der Beobachter zählte nur und schloss die Verbindung nicht.

| Sekunden seit Aufnahme | Überfällige Blicke | `reader_live` | Ungelesene Heartbeats |
|---|---|---|---|
| 2,56 | 0 | False | 5 |
| 3,06 | 1 | False | 6 |
| 3,56 | 2 | False | 7 |
| 4,06 | 3 | False | 8 |

Nach Freigabe standen alle acht im `hb_ring`. Separat mit gestellter monotoner Uhr und verborgenem Client `arm:true` über den echten Befehlspfad bei 0, 2, 4 und 6 s wiederholt. Alle vier angenommen. Nach 7 s ohne Heartbeat betrug das Alter aus `last_hb_mono` 1 s und aus `sign_mono` 7 s.
