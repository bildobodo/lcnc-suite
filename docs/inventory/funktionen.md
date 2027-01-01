# Funktionsinventar

Erzeugt von `scripts/inventory/functions.py` aus `functions.json` und den Atomen der Quellen — nicht von Hand ändern.

## Vollständigkeit der Quellen

- **Quellen vollständig erfasst:** ja (1383 Atome in 17 Quellen)
- **Ungelöste Stellen:** 0
- **Ausgeschlossen (außerhalb der Grenze, mit Grund):** 1
- **Familien mit offenen Varianten:** 53 — das Atom steht, seine Varianten sind nicht einzeln abgeleitet
- **Anzeigen** (was die Oberfläche zusagt, etwa „Kompensation bestätigt aktiv“) haben keine Quelle mit Atomen; ihr Katalog sichtbarer Zusagen folgt als eigener Schritt.
- **Belegt** heißt hier: ein benannter Test existiert mit diesem Titel. Ob er lief und bestand, zeigt die Abdeckung eines Laufs: der Schritt `coverage` des Merge-Gates (scripts/inventory/coverage.py, `coverage.md` in seinen Logs).

## Offene Aussagen

0 Aussagen ohne Beleg — die Lücken, mit der Schicht, die den Bruch sehen würde.

| Funktion | Aussage | Art | gilt für | Lücke |
|---|---|---|---|---|

**Ohne formulierte Aussagen:** 15 Funktionen ohne eigene Maschinenwirkung — Programm herunterladen `F-PROGDOWNLOAD`, G-Code ansehen, aktive Codes, Codewort-Referenz, Statistik `F-GCODEVIEW`, Vorschau des Werkzeugwegs `F-PREVIEW`, Werkzeugtabelle herunterladen `F-TOOLDOWNLOAD`, Makro-Leiste einrichten `F-MACROBAR`, 3D-Ansicht einstellen: Ebenen, Farben, Projektion, Verfolgung, HUD `F-VIEWSET`, Kamerabild (Bild im Bild) und Überlagerung `F-CAMERA`, Darstellung: Farbschema, Vollbild, Bildschirm wach halten `F-DISPLAY`, Meldungen: Nachrichtenzentrale, Filter, Kopieren, Löschen `F-MESSAGES`, Navigation: Tabs und Seitenleiste `F-TABS`, Diagnose: HAL-Anzeige, Timing, Telemetrie `F-DIAG`, Eingabehilfen: Zahlen- und Text-Tastatur am Bildschirm `F-INPUTHELP`, Bedienelemente: Katalog, Freigaben, Erklärung am Element, Dialoge, Hilfe `SYS-CONTROLS`, Statusübertragung (Rahmen und gemeinsame Felder) `SYS-STATUS`, Maschinenkonfiguration lesen: Achsen, Gelenke, Grenzen, Kinematik, Remaps, Profile `SYS-CONFIG`

## Sicherheit und Maschinenzustand

| Funktion | Bedienort | Atome | Aussagen | Belegt | Offen |
|---|---|---|---|---|---|
| **Freigeben (Arm) und Sperren** `F-ARM` | Einstellungen, Leiste › Sicherheit | 6 | 5 | 5 | 0 |
| **Not-Halt auslösen und zurücksetzen** `F-ESTOP` | Leiste › Sicherheit | 12 | 9 | 9 | 0 |
| **Sicherheits-Auslösung quittieren, Sicherheitskette** `F-TRIP` | Banner | 8 | 5 | 5 | 0 |
| **Maschine ein und aus** `F-POWER` | Leiste › Sicherheit | 6 | 2 | 2 | 0 |
| **Abbrechen (Abort)** `F-ABORT` | Banner, Kompensationsfrage (Werkzeugwechsel, Programmende, Abbruch), Makro-Leiste, Tab „Macros“, Tab „Probing“, Tab „Program“, Tab-Kopf (Abort) | 10 | 1 | 1 | 0 |
| **Betriebsart: Manuell, MDI, Automatik** `F-MODE` | Leiste › Jog | 5 | 2 | 2 | 0 |
| **Herunterfahren** `F-SHUTDOWN` | Dialog, Kopfzeile | 4 | 1 | 1 | 0 |
| **Antast-Auslösung simulieren (nur Sim)** `F-SIMTRIP` | Tab „Probing“ | 3 | 3 | 3 | 0 |

### Freigeben (Arm) und Sperren

- **S1 (Ablehnung):** Ohne Arm lehnt das Gateway eine arm-pflichtige Aktion ab, mit dem Grund „Not armed“ (geprüft an Cycle Start). Stopps und die Anzeige-Settings sind eigene Regeln ohne Arm. — gilt für: alle
  - Beleg: gateway: `test_command_dispatch.py` — test_not_armed_denied
- **S2 (Ablehnung):** Arm geht erst, wenn eine Sicherheits-Auslösung quittiert ist; der Grund steht am Knopf. — gilt für: alle
  - Beleg: gateway: `test_button_gates_d.py` — test_arming_waits_for_the_acknowledgement; browser: `setup-gates.spec.ts` — the recovery order: E-Stop Reset and arming wait for the trip's acknowledgement — the reason at the button (BG-11)
- **S3 (Wirkung):** Ein Client, der länger als sein Herzschlag-Budget schweigt, verliert seine Freigabe (geprüft mit verkürztem Budget). — gilt für: alle
  - Beleg: gateway: `test_ws_command_worker.py` — test_hb_stall_disarms_silent_client
- **S3b (Daten):** Das Herzschlag-Budget eines Clients ist 3 s auf monotoner Zeit; erst darüber, beim zweiten Blick der Wacht, wird er entwaffnet. — gilt für: alle
  - Beleg: gateway: `test_hb_budget.py` — test_the_budget_is_three_seconds; gateway: `test_hb_budget.py` — test_its_boundary_on_monotonic_time; gateway: `test_hb_budget.py` — test_a_silent_armed_client_is_disarmed_by_the_loop; gateway: `test_hb_budget.py` — test_a_beating_client_stays_armed
- **S3c (Wirkung):** Die Frist eines schweigenden Clients läuft für sich: steht die Statusabfrage oder ein Versand, ist der Tab verborgen oder schaut ein anderer Bildschirm zu, verliert er seine Freigabe trotzdem; ein nicht freigegebener wird geschlossen. — gilt für: alle
  - Beleg: gateway: `test_client_watch.py` — test_a_silent_unarmed_one_is_closed_and_gone; gateway: `test_client_watch.py` — test_the_fault_of_one_leaves_the_others_their_deadline; gateway: `test_client_watch.py` — test_the_watch_that_died_runs_again_for_who_is_there

### Not-Halt auslösen und zurücksetzen

- **S1 (Bedienbarkeit):** Escape löst genau einen Not-Halt aus, auch bei offener Zahlentastatur, und nie ein Zurücksetzen. — gilt für: alle
  - Beleg: browser: `keyboard-guards.spec.ts` — number keypad open: Space/Backspace send nothing, Escape sends exactly estop; browser: `keyboard-guards.spec.ts` — repeated Escape in E-Stop never sends estop_reset
- **S2 (Daten):** Eine offene Sicherheitskette in HAL gilt als Not-Halt, auch wenn LinuxCNC selbst keinen meldet. — gilt für: alle
  - Beleg: gateway: `test_command_dispatch.py` — test_safety_chain_open_forces_estop_and_disables
- **S3 (Ablehnung):** Zurücksetzen braucht Arm und die quittierte Auslösung. — gilt für: alle
  - Beleg: gateway: `test_button_gates_d.py` — test_reset_needs_arm_and_the_acknowledgement
- **S4 (Wirkung):** Bleibt der Herzschlag des Gateways aus (SIGSTOP), verriegelt HAL den Not-Halt und hält ihn, bis die Wiederherstellung (Quittieren, Arm, Zurücksetzen) ihn löst. — gilt für: alle
  - Beleg: script: `perf_matrix.py` — sigstop_trip (live, nicht im Gate); native: `native_run.py` — latch-sticky; native: `native_run.py` — latch-recovered
- **S4b (Wirkung):** Läuft das Budget des Oneshots (0,5 s) ohne Herzschlag ab, verriegelt der Latch im selben Servotakt: im Servo-Strom ist fault-out im Sample TRUE, in dem oneshot.0.out fällt (die Gegenprobe mit dem Latch vor oneshot.0 zeigt genau einen Takt Verzug). — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — latch-same-cycle; native: `native_run.py` — latch-same-cycle.delayed-order
- **S4c (Wirkung):** Gibt kein Bildschirm mehr ein Lebenszeichen — geschlossen oder still —, endet der Herzschlag 3 s nach dem letzten; die Kette verriegelt, auch wenn gleich danach wieder einer da ist. Ein Neuladen innerhalb der 3 s löst nichts aus. — gilt für: 3axis_xyz
  - Beleg: gateway: `test_last_screen.py` — test_the_operators_three_seconds; gateway: `test_last_screen.py` — test_a_silent_one_ends_it_though_its_connection_still_counts; gateway: `test_last_screen.py` — test_back_late_in_the_oneshots_width; gateway: `test_last_screen.py` — test_a_reload_goes_unnoticed; native: `native_run.py` — last-screen-silent; native: `native_run.py` — last-screen-closed; native: `native_run.py` — last-screen-back; native: `native_run.py` — last-screen-kept
- **S5 (Bedienbarkeit):** Der E-Stop-Knopf löst beim Drücken aus, auch beim langen Druck am Touchpanel; derselbe Druck wird nie zum Zurücksetzen, auch wenn der Not-Halt vor dem Loslassen bestätigt ist. — gilt für: alle
  - Beleg: browser: `press-release.spec.ts` — the E-Stop stops at the press — and the same press never resets it; browser: `press-release.spec.ts` — the panel's long press on the E-Stop stops at the press and does nothing at the release; browser: `press-release.spec.ts` — the keyboard: Enter on the E-Stop stops once; the held key's repeats never reset
- **S6 (Bedienbarkeit):** Zeigt die Seite einen alten Status, ist die Taste immer der Not-Halt, nie das Zurücksetzen. — gilt für: alle
  - Beleg: browser: `status-truth.spec.ts` — an old E-Stop picture: the key stops, never resets; Power never switches on; browser: `status-truth.spec.ts` — a key press over the gap: neither Reset nor Power on
- **S7 (Wirkung):** Der E-Stop nimmt der Maschine die HAL-Freigabe beim Eingang, auch wenn ein Befehl in LinuxCNC hängt; ein davor empfangenes Zurücksetzen nimmt sie nicht wieder auf. — gilt für: alle
  - Beleg: gateway: `test_estop_receipt.py` — test_down_at_once_while_a_hanging_command_has_the_lock; gateway: `test_estop_receipt.py` — test_one_received_before_the_estop_ends; gateway: `test_estop_receipt.py` — test_before_the_estops_turn_it_is_refused

### Sicherheits-Auslösung quittieren, Sicherheitskette

- **S1 (Daten):** Die Entscheidung über eine Auslösung: nach sauberem Start wird sie genau einmal gemeldet; ein schon beim Start gesetzter Latch gilt als beim Start gesetzt, nicht als neue Auslösung. — gilt für: alle
  - Beleg: gateway: `test_gateway_util.py` — test_sustained_latch_banners_only_once; gateway: `test_gateway_util.py` — test_boot_faulted_does_not_banner
- **S1b (Bedienbarkeit):** Eine gemeldete Auslösung erscheint im Banner mit Quittieren; der Klick sendet die Quittung, und die Auslösung bleibt sichtbar, bis ein Status ohne sie kommt. — gilt für: alle
  - Beleg: browser: `feedback-channels.spec.ts` — a safety trip: the banner with Acknowledge; the click sends the ack, the trip stays until a status without it (F-TRIP.S1b)
- **S1c (Daten):** Das Gateway protokolliert Auslösung und Quittung im Trace (safety.tripped einmal mit dem Forensik-Bündel, safety.trip_acknowledged mit Client und Trip-Id); jede Auslösung trägt ihre Id, nach der Quittung trägt jeder Status safety_trip_acked mit dieser Id und keine Auslösung mehr, der noch gesetzte Latch löst keine zweite aus. — gilt für: alle
  - Beleg: gateway: `test_trip_trace.py` — test_trip_and_ack_along_the_poller_and_the_reader
- **S1d (Bedienbarkeit):** Das Meldungszentrum verzeichnet eine Auslösung und ihre bestätigte Quittung je einmal, nach ihrer Id: wiederholte Frames, der Klick, das bloße Fehlen der Auslösung und ein Neuladen fügen nichts hinzu (Betreiber Q323-1). — gilt für: alle
  - Beleg: browser: `feedback-channels.spec.ts` — a safety trip and its confirmed acknowledgement each stand ONCE in the message center (operator Q323-1); unit: `ws/statusStore.test.ts` — one entry per trip and one per confirmed acknowledgement, whatever the frames repeat; unit: `ws/statusStore.test.ts` — an acknowledgement of a trip this tab did not record is not recorded; unit: `ws/statusStore.test.ts` — a cleared history in this page records the same trip no second time; unit: `ws/statusStore.test.ts` — a reload finds the events in the history and records none twice; gateway: `test_ws_fanout.py` — test_safety_trip_acked_attached_only_when_present
- **S1e (Daten):** Jeder Status trägt die Herkunft der ausgewerteten Latch-Ablesung (trip_basis: Tick, Epoche, Wert, Reader-Nummer, eingeklammerte Ablesung, Ankunft, veraltet, Veröffentlichung); die Eingabe der Entscheidung bleibt die des Readers, auch ein veralteter Wert löst aus; ein Frame stammt immer aus einem Tick. — gilt für: alle
  - Beleg: gateway: `test_trip_basis.py` — test_a_stale_true_still_trips_and_is_marked_stale; gateway: `test_trip_basis.py` — test_msgpack_delta_frames; gateway: `test_trip_basis.py` — test_a_tick_published_mid_build_msgpack_shared; gateway: `test_trip_basis.py` — test_seq_rises_and_the_read_is_bracketed_on_this_host_s_clock

### Maschine ein und aus

- **S1 (Ablehnung):** Maschine ein wird im Not-Halt abgelehnt. — gilt für: alle
  - Beleg: gateway: `test_command_dispatch.py` — test_machine_on_denied_in_estop
- **S2 (Bedienbarkeit):** Ist der gezeigte Status alt, schaltet die Taste nur aus, nie ein; ein Druck über eine Lücke im Status schaltet nicht ein. — gilt für: alle
  - Beleg: browser: `status-truth.spec.ts` — an old E-Stop picture: the key stops, never resets; Power never switches on; browser: `status-truth.spec.ts` — a key press over the gap: neither Reset nor Power on; browser: `status-truth.spec.ts` — silence: the page says so, closes what acts, and every new status opens it again

### Abbrechen (Abort)

- **S1 (Abbruch):** Abort ist in jedem Zustand offen: ohne Arm, im Not-Halt, bei unbekanntem Zustand und im Lauf; ohne Arm erreicht er die Steuerung. — gilt für: alle
  - Beleg: gateway: `test_button_gates.py` — test_abort_in_any_state; gateway: `test_button_gates.py` — test_abort_disarmed_reaches_the_controller

### Betriebsart: Manuell, MDI, Automatik

- **S1 (Ablehnung):** MANUAL ist in E-Stop und unreferenziert wählbar; MDI und AUTO brauchen die Referenz (oder die deklarierte Ausnahme ohne Referenzierpflicht) und sind referenziert auch in E-Stop und ausgeschaltet wählbar; gesperrt mit Grund; die gewählte Betriebsart sendet nichts. — gilt für: alle
  - Beleg: browser: `setup-gates.spec.ts` — the task mode per target: MANUAL in E-Stop and unhomed, MDI / AUTO dimmed with the reason; the checked mode sends nothing (BG-04); gateway: `test_button_gates_d.py` — test_coord_needs_homing_unless_declared; gateway: `test_button_gates_d.py` — test_coord_homed_in_estop_and_off
- **S2 (Wirkung):** Nach einem Controller-Fehler ist die ganze Manual-Taste gelb, bis er gelöscht ist; auch wenn MANUAL schon gewählt ist, sendet ein erneuter Druck — bestätigt erst durch die Antwort und den gelöschten Fehler. Hat die Betriebsart inzwischen gewechselt, geht nichts hinaus. — gilt für: alle
  - Beleg: browser: `choices.spec.ts` — Manual at a controller error: amber in every mode, chosen again in Manual, confirmed by its ok AND the cleared status; browser: `choices.spec.ts` — Manual chosen again: the mode changed meanwhile is no confirmation; gateway: `test_rest_gateway.py` — test_in_manual_with_an_error_the_switch_goes_out; gateway: `test_rest_gateway.py` — test_the_plain_choice_ends_an_error_from_mdi

### Herunterfahren

- **S1 (Ablehnung):** Herunterfahren braucht Arm; ein freigegebener Client fährt die Suite herunter. — gilt für: alle
  - Beleg: gateway: `test_button_gates_c.py` — test_the_policy_names_arm; gateway: `test_button_gates_c.py` — test_a_disarmed_client_cannot_shut_down; gateway: `test_button_gates_c.py` — test_an_armed_client_shuts_down

### Antast-Auslösung simulieren (nur Sim)

- **S1 (Ablehnung):** Sim-Trip braucht nur Arm. — gilt für: alle
  - Beleg: gateway: `test_command_policy.py` — test_simulate_probe_trip_requires_armed_only
- **S2 (Wirkung):** Sim-Trip pulst probe-in in einer Folge in einem Thread: das Rücksetzen folgt jedem versuchten Setzen (höchstens zwei Versuche), das Ergebnis wird getrennt gemeldet, ein Abbruch wartet bis zum Ende. — gilt für: alle
  - Beleg: gateway: `test_sim_trip.py` — test_a_pulse_sets_then_resets; gateway: `test_sim_trip.py` — test_a_timeout_after_the_effect_is_still_reset; gateway: `test_sim_trip.py` — test_a_failed_set_is_reset_anyway; gateway: `test_sim_trip.py` — test_a_first_reset_that_fails_and_a_second_that_takes; gateway: `test_sim_trip.py` — test_two_failed_resets_say_the_pin_may_still_be_true; gateway: `test_sim_trip.py` — test_a_cancel_while_the_set_runs_waits_for_the_reset; gateway: `test_sim_trip.py` — test_a_cancel_while_the_reset_runs_lets_it_end; gateway: `test_sim_trip.py` — test_the_handler_answers_the_outcome
- **S2b (Wirkung):** In der Sim kommt der Puls am HAL-Pin probe-in an. — gilt für: alle
  - Beleg: native: `native_run.py` — sim-trip

## Referenzieren und Bewegen

| Funktion | Bedienort | Atome | Aussagen | Belegt | Offen |
|---|---|---|---|---|---|
| **Referenzieren und Referenz aufheben** `F-HOME` | Banner, Leiste › Setup | 12 | 5 | 5 | 0 |
| **Tippbetrieb (Jog): Taste, Schritt, Geschwindigkeit, vor dem Referenzieren** `F-JOG` | Leiste › Jog, Leiste › Speeds | 43 | 11 | 11 | 0 |
| **Anfahren: G30, Maschinennull, Werkstücknull** `F-GOTO` | Leiste › Setup | 8 | 5 | 5 | 0 |

### Referenzieren und Referenz aufheben

- **S1 (Bedienbarkeit):** Unhome All ist eine Haltegeste: ein kurzes Tippen sendet nichts und sagt warum, ein vollständiges Halten genau einen Befehl. — gilt für: alle
  - Beleg: browser: `touch-hold.spec.ts` — a short tap sends nothing and says why; a complete hold sends exactly one command
- **S2 (Daten):** Home All sendet home_all auf ein Halten; ein Tippen sendet nichts. — gilt für: alle
  - Beleg: browser: `strip-actions.spec.ts` — Home All sends home_all on a hold — a tap sends nothing
- **S2b (Daten):** Home je Achse sendet die Achse; das Gateway nennt den deklarierten Joint und sperrt eine unklare Zuordnung und — für Home — eine Home-Gruppe (negative HOME_SEQUENCE), mit Grund am Knopf; der Zustand wird am Joint gelesen. — gilt für: alle
  - Beleg: gateway: `test_home_axis.py` — test_the_target_sets; gateway: `test_home_axis.py` — test_a_swapped_joint_order_sends_the_declared_joint; gateway: `test_home_axis.py` — test_a_group_appearing_during_the_wait_sends_no_home; browser: `strip-actions.spec.ts` — Home per axis sends the axis and reads its homed state at the joint the gateway names; browser: `strip-actions.spec.ts` — a home group closes Home per axis with its reason; Unhome and Home All stay open
- **S2c (Wirkung):** Auf echtem LinuxCNC (3 Achsen, Modus Machine) referenziert Home All alle drei Joints; Home je Achse referenziert nach Unhome All genau seinen Joint (0, 1, 2), erst nach bestätigtem Abschluss. — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — home-all; native: `native_run.py` — home-joint-0; native: `native_run.py` — home-joint-1; native: `native_run.py` — home-joint-2
- **S2d (Abbruch):** Vor Home und Home All werden die noch gebuchten Jogs gestoppt, damit kein später Stopp eines alten Schritts das Referenzieren eines Gelenks abbricht; geht ein Stopp nicht hinaus, wird nicht referenziert und der Ausweg genannt (Abort beendet jede Buchung). — gilt für: alle
  - Beleg: gateway: `test_button_gates_e.py` — test_every_booked_jog_is_stopped_first; gateway: `test_button_gates_e.py` — test_a_stop_that_cannot_go_out_holds_the_homing_back

### Tippbetrieb (Jog): Taste, Schritt, Geschwindigkeit, vor dem Referenzieren

- **S1 (Abbruch):** Die Geste merkt sich beim Drücken ihren Stopp: das Loslassen liefert genau den Stopp, den das Drücken gestartet hat, auch wenn Schritt oder Belegung sich inzwischen ändern (Entscheidung, ohne Browser). — gilt für: alle
  - Beleg: unit: `jogGesture.test.ts` — ends a gesture with the stop recorded at its start, whatever changed since
- **S2 (Abbruch):** Ein Jog-Stopp wird von der Zulassung nie abgelehnt, auch ohne Arm und im Not-Halt (die Zustellung ist eine eigene Aussage). — gilt für: alle
  - Beleg: gateway: `test_command_policy.py` — test_jog_stop_always_allowed; gateway: `test_command_dispatch.py` — test_jog_stop_never_policy_denied
- **S2b (Abbruch):** Ein vor einem Jog-Stopp empfangener Jog derselben Achse startet danach nicht mehr, auch aus der Warteschlange eines anderen Geräts; ein Mehrfach-Jog startet dann keine seiner Achsen; ein später empfangener Jog, andere Achsen, Spindel und Programm laufen weiter. — gilt für: alle
  - Beleg: gateway: `test_stop_order.py` — test_no_jog_received_before_the_stop_starts_after_it; gateway: `test_stop_order.py` — test_what_goes_out_all_the_same; gateway: `test_stop_order.py` — test_so_is_one_behind_the_shut_door
- **S3 (Daten):** Eine negative Jog-Geschwindigkeit bleibt erhalten: das Vorzeichen ist die Richtung. — gilt für: alle
  - Beleg: gateway: `test_command_policy.py` — test_jog_velocity_is_SIGNED_and_must_survive_the_clamp
- **S4 (Ablehnung):** Vor dem Referenzieren joggt jede Achse ihr deklariertes Gelenk; eine Gantry-Achse und die Diagonalen sind gesperrt, mit Grund (Entscheidung und Anzeige). — gilt für: alle
  - Beleg: gateway: `test_button_gates_e.py` — test_a_gantry_letter_is_closed; browser: `joint-jog.spec.ts` — before homing every open axis jogs in amber, the diagonals are closed with their reason; homed both are back (package F); gateway: `test_button_gates_e.py` — test_the_declared_joint_not_the_index; gateway: `test_button_gates_e.py` — test_a_diagonal_is_refused_before_homing
- **S5 (Wirkung):** Auf echtem LinuxCNC bewegen die Jog-Befehle des Gateways (jog_cont / jog_stop) jede Achse in ihrem Vorzeichen (mindestens 5 mm) und halten sie an: Weg ab der Antwort auf jog_stop höchstens v²/2a + 2·v·4T (X/Y 2,1 mm, Z 2,5 mm bei 50 mm/s), Stillstand nachweislich binnen 0,5 s, danach keine Bewegung — aus der Servo-Abtastung. — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — jog-x+.servo; native: `native_run.py` — jog-x-.servo; native: `native_run.py` — jog-y+.servo; native: `native_run.py` — jog-y-.servo; native: `native_run.py` — jog-z+.servo; native: `native_run.py` — jog-z-.servo
- **S5b (Daten):** Jeder Jog-Knopf sendet jog_cont seiner Achse und Richtung mit der Freigabe seiner Geste, sein Loslassen beendet genau diese Freigabe (jog_lease_end; die Diagonalen als Mehrfach-Jog sind eine eigene Aussage). — gilt für: alle
  - Beleg: browser: `jog-buttons.spec.ts` — every jog button on ${name}: its press starts exactly its axis and direction, its release stops exactly it (F-JOG.S5b) (je: XYZABCUVW, XYZAC)
- **S6 (Abbruch):** Ein Dauer-Jog lebt nur, solange die Seite seine Freigabe aus dem Hauptthread erneuert (jog_renew alle 100 ms, nie aus dem Worker): die Frist (500 ms) gilt ab dem Empfang, an jeder Schreibung geprüft, eine tote Freigabe lebt nie wieder auf; bei Ablauf stoppt das Gateway genau die Achsen, die noch unter dieser Freigabe gebucht sind — fremde nie. — gilt für: alle
  - Beleg: gateway: `test_jog_lease_gateway.py` — test_renewals_keep_a_jog_and_their_absence_ends_it; gateway: `test_jog_lease_gateway.py` — test_a_start_that_waits_past_its_deadline_is_never_written; gateway: `test_jog_lease_gateway.py` — test_an_expired_lease_leaves_an_axis_another_gesture_took; unit: `jogLease.test.ts` — one jog_renew every RENEW_MS names every live lease, none once they ended; browser: `jog-lease.spec.ts` — a blocked main thread renews nothing while the worker's heartbeat goes on
- **S7 (Abbruch):** Eine Änderung in einer Geste (Umkehr, eine Achse verlässt oder betritt die Stick-Geste) ist EIN Auftrag (jog_change: erst die eigenen Stopps, dann die neuen Jogs, zugelassen wie jog_cont); eine von außen beendete Freigabe (abgelaufen, abgelehnt, Verbindung, ausdrücklicher Stopp) lässt ihre Geste verbraucht, bis die Quelle selbst endet (Loslassen, Keyup, Ruhelage). — gilt für: alle
  - Beleg: gateway: `test_jog_lease_gateway.py` — test_a_reversal_under_a_live_lease; gateway: `test_jog_lease_gateway.py` — test_a_change_stops_only_what_its_lease_owns; unit: `useGamepad.test.ts` — A expired and still deflected, B valid: B's release ends B at once; A starts again only after its own rest; browser: `jog-lease.spec.ts` — an expiry ends that jog: the reason at the button, no restart while held, a new press is a new lease
- **S8 (Wirkung):** Steht eine Achse jenseits ihres Softlimits (Joint- oder Achsfenster, referenziert, nachgewiesene Identitäts-Zuordnung), öffnet nur ihre Richtung weg vom Limit: EIN begrenzter Joint-Schritt bis knapp ins gemeinsame Fenster beider Limits, an die Geste gebunden; jede andere Leistentaste, Tastaturtaste und Stick-Auslenkung ist mit Grund gesperrt, bis die Bewegung nachgewiesen beendet und die Geste losgelassen ist. Nachgewiesen nur über das exakte DONE des eigenen Stopps plus HAL-Werte hinter der Servo-Uhr (webui-servo-clock); ohne Uhr bleibt das Wegfahren mit Grund geschlossen. — gilt für: Machine
  - Beleg: gateway: `test_sl_gateway.py` — test_one_bounded_joint_step_into_the_common_interval; gateway: `test_sl_gateway.py` — test_follow_ups_of_the_gesture_add_no_travel; gateway: `test_sl_gateway.py` — test_a_fresh_echo_with_frozen_motion_never_releases; gateway: `test_sl_gateway.py` — test_without_the_servo_clock_the_move_off_is_closed; unit: `jointJog.test.ts` — opens only the flagged axis's away direction; browser: `soft-limit.spec.ts` — an axis past its soft limit: only its away direction is open, every other start says why; the banner names it
- **S9 (Daten):** Plus und Minus der Jog-Geschwindigkeit (Speeds) ändern die Vorwahl um je 5 % ihres Maximums und senden nichts an die Maschine. — gilt für: alle
  - Beleg: browser: `slider-touch.spec.ts` — jog speed + is one step of 5 % of its maximum and sends nothing

### Anfahren: G30, Maschinennull, Werkstücknull

- **S1 (Wirkung):** Von über Z0: → Home senkt Z nie (das kleinste gesehene Z ist der Start); → Zero endet mit demselben Z und X/Y am Werkstücknullpunkt. — gilt für: Machine
  - Beleg: script: `twp_buttons_check.py` — → Zero from ABOVE Z0 (G53 Z+50): Z unchanged (never lowered), X/Y at work zero (live, nicht im Gate); script: `twp_buttons_check.py` — → Home from ABOVE Z0: min Z seen >= +50 (never lowered), X/Y to machine zero (live, nicht im Gate)
- **S1b (Wirkung):** Von unter Z0 fahren → Zero und → Home Z auf die Maschinen-Oberkante. — gilt für: Machine
  - Beleg: script: `twp_buttons_check.py` — → Zero from BELOW Z0 (G53 Z-60): Z at machine top exactly, X/Y at work zero, A back to the stamp (0) (live, nicht im Gate); script: `twp_buttons_check.py` — → Home from BELOW Z0: Z to machine top, X/Y to machine zero, A 0 (live, nicht im Gate)
- **S1c (Wirkung):** Z ist oben, bevor X/Y fahren (→ Zero, → Home, → G30). — gilt für: Machine
  - Beleg: native: `native_run.py` — goto-zero; native: `native_run.py` — goto-home; native: `native_run.py` — goto-g30; native: `native_run.py` — goto-zero.counter-xy-first — Lücke: → G30 ohne Abstieg: #5183 = 0 in der Kopie, der Abstieg auf #5183 nach X/Y nicht ausgeübt
- **S1d (Wirkung):** → G30 von unter Z0 erreicht unterwegs ungefähr Z0 und endet auf #5181–#5183 (die Reihenfolge: S1c). — gilt für: Machine
  - Beleg: script: `twp_buttons_check.py` — → G30 from BELOW Z0: retracts to the top first (max Z seen ~ 0), then lands on #5181..#5183 (live, nicht im Gate)
- **S2 (Wirkung):** → Zero nach einem Jog der Drehachse bringt den Tisch auf den Stempelwinkel zurück, X/Y lesen null. — gilt für: Machine
  - Beleg: script: `twp_buttons_check.py` — → Zero after jogging A away: table returns to A 20 and X/Y read zero (tip on the datum) (live, nicht im Gate)

## Spindel, Kühlmittel, Overrides

| Funktion | Bedienort | Atome | Aussagen | Belegt | Offen |
|---|---|---|---|---|---|
| **Overrides (Speeds): Vorschub, Eilgang, Spindel** `F-OVERRIDE` | Leiste › Speeds | 17 | 6 | 6 | 0 |
| **Spindel von Hand: Rechts, Links, Stopp, Drehzahl** `F-SPINDLE` | Einstellungen, Leiste › Spindel | 25 | 5 | 5 | 0 |
| **Kühlmittel: Flood und Mist** `F-COOLANT` | Leiste › Spindel | 8 | 2 | 2 | 0 |

### Overrides (Speeds): Vorschub, Eilgang, Spindel

- **S1 (Daten):** Ein Schieber sendet seinen Faktor für genau seinen Override (50 % → 0,5); sein 100-%-Knopf sendet 1,0. — gilt für: alle
  - Beleg: browser: `strip-actions.spec.ts` — each override slider sends its own factor; its 100 % button sends 1.0
- **S1b (Daten):** Plus und Minus ändern einen Override um genau einen Schritt pro Druck, vom angezeigten Wert aus: drei Drücke vor dem Echo sind drei Schritte; der übergebene Wert steht gedämpft, bis der Status ihn meldet (ein älteres Echo dazwischen ändert nichts, ohne Echo nach 1 s wieder der Status); ein gehaltenes Enter wiederholt nichts. — gilt für: alle
  - Beleg: browser: `slider-touch.spec.ts` — + three times inside one status interval sends three steps; the value reads muted until its echo; browser: `slider-touch.spec.ts` — a value never echoed shows the status again after the hold; browser: `slider-touch.spec.ts` — a held Enter on + is one step: a key repeat is no new press; unit: `overrideRate.test.ts` — an old echo before the new one changes nothing; the equal echo ends it
- **S1c (Daten):** Ein Schritt bewegt einen Wert außerhalb des Schieberbereichs nie in die falsche Richtung: Eilgang 10 % — Minus ändert nichts, Plus gibt 25 %. — gilt für: alle
  - Beleg: browser: `slider-touch.spec.ts` — from 10 % rapid (under the bar) − changes nothing and + goes to 25 %; unit: `sliderGesture.test.ts` — never moves a value the wrong way (the sign rule over a sweep)
- **S2 (Wirkung):** Auf echtem LinuxCNC ändert der Feed-Override die Bahngeschwindigkeit (G1 F6000: Plateau 100 mm/s, mit 0,5 dann 50 mm/s, je ± 5 %). — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — override-plateau-100; native: `native_run.py` — override-plateau-50; native: `native_run.py` — override-plateau.counter-75
- **S2b (Wirkung):** Während der Messphase von M600 meldet der Status den Feed-Override gesperrt; nach dem Ende der Routine ist er wieder freigegeben (frisch empfangen, binnen 2 s). — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — m600-t1-override-lock
- **S2c (Wirkung):** Während des Surface-Scans einschließlich seiner Rückfahrt meldet der Status den Feed-Override gesperrt; nach dem Ende ist er wieder freigegeben. — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — surface-override-lock

### Spindel von Hand: Rechts, Links, Stopp, Drehzahl

- **S1 (Abbruch):** Spindel-Stopp ist im Leerlauf ohne Arm und ohne Referenz offen; im Lauf gehört die Spindel dem Programm, der Grund nennt die wirksamen Stopps. — gilt für: alle
  - Beleg: gateway: `test_button_gates.py` — test_spindle_stop_at_idle_without_arm_or_homing; gateway: `test_button_gates.py` — test_spindle_stop_closed_while_the_program_owns_the_spindle
- **S2 (Ablehnung):** Die Spindel von Hand vor dem Referenzieren nur, wo die Maschine es deklariert (WEBUI_SPINDLE_BEFORE_HOMING = 1), und nur in MANUAL. — gilt für: alle
  - Beleg: browser: `setup-gates.spec.ts` — the manual spindle unhomed where the machine declares it, MANUAL only (Q1); gateway: `test_button_gates_d.py` — test_the_switch_opens_manual_only; gateway: `test_button_gates_d.py` — test_unhomed_without_the_switch_keeps_the_homing_rule; gateway: `test_button_gates_d.py` — test_spindle_switch
- **S3 (Daten):** Rechts und Links senden auf ein Halten die Drehzahl der Vorwahl, ein Tippen nichts; ± ändern im Stand die Vorwahl und senden nichts, bei drehender Spindel senden sie Erhöhen und Verringern. — gilt für: alle
  - Beleg: browser: `strip-actions.spec.ts` — Fwd and Rev send the preselected speed on a hold — a tap sends nothing; browser: `strip-actions.spec.ts` — ± move the preselection while the spindle stands, and send increase / decrease while it turns
- **S4 (Wirkung):** Vor dem Referenzieren mit dem Schalter läuft die Spindel in MANUAL; ohne den Schalter wird sie abgelehnt. — gilt für: alle
  - Beleg: gateway: `test_button_gates_d.py` — test_unhomed_with_the_switch_in_manual_runs; gateway: `test_button_gates_d.py` — test_unhomed_without_the_switch_is_refused
- **S5 (Daten):** Der HAL-Pin der Spindellast wird mit einer Eingabe genau einmal gespeichert, ob auf der Bildschirmtastatur oder einer Tastatur getippt; ein Disarm während der Eingabe verwirft sie. — gilt für: alle
  - Beleg: browser: `field-states.spec.ts` — typed on the on-screen keyboard and left by ${name}: saved, once (je: the confirm key, the keyboard's X, another section, closing Settings); browser: `field-states.spec.ts` — a disarm while it is typed: nothing is saved, then or after the next arm; browser: `field-states.spec.ts` — the HAL pin from a physical keyboard: one save an entry, none for a text typed back, none over a newer one

### Kühlmittel: Flood und Mist

- **S1 (Daten):** Flood und Mist senden Ein gegen das gemeldete Aus und Aus gegen das gemeldete Ein; der Schalter zeigt den gemeldeten Zustand, nie den Klick. — gilt für: alle
  - Beleg: browser: `strip-actions.spec.ts` — Flood and Mist send on against the reported off, off against the reported on — the switch shows the status
- **S2 (Wirkung):** Auf echtem LinuxCNC schalten Flood und Mist ihre HAL-Ausgänge. — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — coolant-flood; native: `native_run.py` — coolant-mist

## Werkstück-Koordinaten und Ebenen

| Funktion | Bedienort | Atome | Aussagen | Belegt | Offen |
|---|---|---|---|---|---|
| **Antippen (Touch-off) und Nullen je Achse** `F-TOUCHOFF` | Leiste › Setup | 9 | 4 | 4 | 0 |
| **Nullpunkte: aktives System wählen (G54 …), Tabelle bearbeiten und löschen** `F-WCS` | Leiste › Setup, Tab „Offsets“ | 14 | 3 | 3 | 0 |
| **Koordinatenbasis: was LinuxCNC tatsächlich anwendet (F-G5X Schritt 1) — Lesen, Antast-Schutz, Startprüfung, Anzeige** `F-COORD` | — | 2 | 6 | 6 | 0 |
| **Kinematik-Modus umschalten: Machine, TCP, Plane** `F-KINS` | Leiste › Jog | 3 | 1 | 1 | 0 |
| **Geschwenkte Ebene (TWP): erfassen, aufheben, neu ausrichten** `F-TWP` | Leiste › Setup | 31 | 3 | 3 | 0 |
| **Geführte Ebene: definieren, ausrichten, Fläche und Nullpunkt messen** `F-PLANE-SETUP` | Leiste › Setup, Leiste › Setup › Plane Setup, Leiste › Setup › Plane Setup › Face / Zero, Leiste › Setup › Plane Setup › Face / Zero › Bild | 48 | 10 | 10 | 0 |

### Antippen (Touch-off) und Nullen je Achse

- **S1 (Daten):** Machine: lineare Achsen schreiben in G54–G58, Drehachsen nur in G54. Auf einer TWP-fähigen Maschine sind G59–G59.3 Hilfszeilen und gesperrt; ohne TWP sind sie gewöhnliche Nullpunkte. — gilt für: Machine
  - Beleg: gateway: `test_command_policy.py` — test_identity_linear_into_operator_fixtures; gateway: `test_command_policy.py` — test_rotary_identity_g54_only; gateway: `test_command_policy.py` — test_identity_reserved_rows_refused; gateway: `test_command_policy.py` — test_non_switchable_g59_to_g59_3_linear_touchoff_is_mdi; gateway: `test_command_policy.py` — test_switchable_non_twp_machine_admits_reserved_fixtures
- **S2 (Ablehnung):** TCP: Antippen nur bei Tisch in Nulllage (A = 0), geneigt abgelehnt; auf einer TWP-fähigen Maschine sind die Hilfszeilen gesperrt. — gilt für: TCP
  - Beleg: gateway: `test_command_policy.py` — test_tcp_linear_at_datum_allowed; gateway: `test_command_policy.py` — test_tcp_tilted_table_refused; gateway: `test_command_policy.py` — test_tcp_reserved_rows_refused
- **S3 (Daten):** Plane: lineare Achsen gehen über G59 an das Remap, nur mit aktiver Ebene; Drehachsen gesperrt (Route und Anzeige). — gilt für: Plane
  - Beleg: gateway: `test_command_policy.py` — test_plane_mode_linear_routes_to_remap; gateway: `test_command_policy.py` — test_plane_mode_needs_active_plane_and_g59; gateway: `test_command_policy.py` — test_plane_mode_rotary_touchoff_refused; browser: `touchoff.spec.ts` — Plane mode: rotary touch-off closed, reserved fixtures disabled, Zero XYZ stays open
- **S3b (Wirkung):** Plane: das Remap schreibt den angetippten Wert in G54. — gilt für: Plane
  - Beleg: script: `twp_touchoff_plane_check.py` — {label}: G54 moved by the touch-off amount (je: A=0, A=35) (live, nicht im Gate); script: `twp_touchoff_plane_check.py` — {label}: G54 moved ALONG the plane normal (table frame) (je: A=0, A=35) (live, nicht im Gate)

### Nullpunkte: aktives System wählen (G54 …), Tabelle bearbeiten und löschen

- **S1 (Unbekannt):** Unbekannt ist nie null: die Zusammenfassung nennt, was unbekannt ist, und sagt „none“ nur, wenn alles bekannt ist. — gilt für: alle
  - Beleg: browser: `offsets.spec.ts` — unknown is never zero: the summary names what is unknown, and says 'none' only when all is known
- **S2 (Ablehnung):** Ein Nullpunkt wird bei aktiver Flächenkompensation nicht geschrieben. — gilt für: alle
  - Beleg: gateway: `test_command_policy.py` — test_touchoff_blocked_with_eoffset
- **S3 (Bedienbarkeit):** Die aktive Zeile ist benannt, nicht nur gefärbt; ein Klick auf eine Zeile wählt sie für Löschen und wechselt nie das System. — gilt für: alle
  - Beleg: browser: `offsets.spec.ts` — the active fixture is named, not only tinted; a row click selects for Clear and never switches the WCS

### Koordinatenbasis: was LinuxCNC tatsächlich anwendet (F-G5X Schritt 1) — Lesen, Antast-Schutz, Startprüfung, Anzeige

- **S1 (Daten):** Jede eigene Schreibung bucht ihre mögliche Wirkung vor der Wirkung, im Schreib-Thread, nach NML-Operation; die Zeilen des eigenen Lese-Auftrags buchen nichts — am Objekt, nie am Text. — gilt für: alle
  - Beleg: gateway: `test_coord_gateway.py` — test_mdi_books_its_scan_before_the_effect; gateway: `test_coord_gateway.py` — test_the_jobs_lines_book_nothing_but_a_twin_mdi_does
- **S2 (Ablehnung):** Ohne [PYTHON] (kein vollständiger Read) wird Antasten/Nullen unter active in jedem Zustand verweigert; interim antastet wie bisher. — gilt für: alle
  - Beleg: gateway: `test_coord_gateway.py` — test_detector_path_refuses_in_every_state; gateway: `test_coord_gateway.py` — test_interim_on_the_detector_path_writes_as_before
- **S3 (Ablehnung):** Antasten auf PYTHON: Read zuerst; L20-ROW, L20-G92 (angetastete Achsen), L20-R; Widerspruch verweigert; Prüfung im Schreib-Thread; Read nach dem Schreiben. — gilt für: alle
  - Beleg: gateway: `test_coord_gateway.py` — test_reads_then_writes_then_reads_again; gateway: `test_coord_gateway.py` — test_g37a_z_only_with_stored_x_differing_is_refused; gateway: `test_coord_gateway.py` — test_g37d_g92_z_refuses_a_z_touchoff; gateway: `test_coord_gateway.py` — test_g37e_rotation_not_in_effect; gateway: `test_coord_gateway.py` — test_inconsistent_is_refused
- **S4 (Daten):** Ein Start ist nur verifiziert, wenn die gezeigte Veröffentlichung aus den gelesenen Werten gebaut ist — auch die später gewählten gespeicherten Zeilen. — gilt für: alle
  - Beleg: gateway: `test_coord_gateway.py` — test_read_then_auto_then_the_term_is_none; gateway: `test_coord_gateway.py` — test_stored_row_selected_later_differs
- **S5 (Unbekannt):** Unbestätigt ist nie Clear: eine Prüfung auf unbestätigter Basis zeigt kein Urteilswort; eine Marke nur bei einem echten Widerspruch, laut und kurz — keine ständige Meldung (Operator 2026-11-26). — gilt für: alle
  - Beleg: unit: `coordBasisView.test.ts` — a check on an unconfirmed basis never reads Clear — and says nothing in its place; unit: `coordBasisView.test.ts` — no mark for a basis merely not confirmed, on any path or capability (Q509-1); unit: `coordBasisView.test.ts` — a finding is loud and short; none while running
- **S6 (Daten):** Ein Start aus ON + AUTO im Leerlauf liest über MDI und kehrt nach AUTO zurück; „Lauf bis M2, dann Start“ fragt nicht (Operator Q508-1b). — gilt für: alle
  - Beleg: gateway: `test_coord_gateway.py` — test_the_detour_from_on_auto

### Kinematik-Modus umschalten: Machine, TCP, Plane

- **S1 (Bedienbarkeit):** Die Kinematik-Auswahl zeigt den Rahmen, den der gemeldete Typ bedeutet, und sendet Rahmen. — gilt für: Machine, TCP, Plane
  - Beleg: browser: `touchoff.spec.ts` — kinematics selector shows the FRAME the raw type means, and emits frames

### Geschwenkte Ebene (TWP): erfassen, aufheben, neu ausrichten

- **S1 (Ablehnung):** Das Erfassen einer Ebene startet aus Machine oder TCP auf einer TWP-fähigen Maschine; abgelehnt, solange schon eine Ebene definiert ist; ohne TWP-Fähigkeit gibt es kein Erfassen. — gilt für: Machine, TCP
  - Beleg: gateway: `test_command_policy.py` — test_refuses_plane_already_defined; gateway: `test_command_policy.py` — test_switchable_non_twp_machine_cannot_capture
- **S2 (Ablehnung):** Plane läuft nur mit seiner Ebene und G59. — gilt für: Plane
  - Beleg: gateway: `test_command_policy.py` — test_plane_kins_with_its_plane_and_g59_runs; gateway: `test_command_policy.py` — test_plane_kins_without_a_plane_refuses; gateway: `test_command_policy.py` — test_plane_kins_with_g54_selected_refuses_the_post_m2_state; gateway: `test_button_gates.py` — test_unknown_current_fixture_cannot_reuse_old_g59
- **S3 (Wirkung):** Erfassen, Ausrichten und Aufheben ändern Ebene und Nullpunkt, wie die Anzeige es sagt. — gilt für: Machine, Plane
  - Beleg: script: `twp_capture_check.py` — {label}: gateway capture ok (je: A=35) (live, nicht im Gate); script: `twp_capture_check.py` — {label}: plane normal == tool axis (je: A=35) (live, nicht im Gate); script: `twp_capture_check.py` — {label}: DRO ~0 at the tip (je: A=35) (live, nicht im Gate); script: `twp_reorient_check.py` — tool normal to plane again (live, nicht im Gate); script: `twp_reorient_check.py` — stored plane unchanged by the re-orient (live, nicht im Gate); script: `twp_capture_check.py` — G: G69 recovers — undefined, G54, identity kins, machine ON (live, nicht im Gate)

### Geführte Ebene: definieren, ausrichten, Fläche und Nullpunkt messen

- **S1 (Ablehnung):** Winkel verlangen convention=rotated und vollständige endliche Werte; eine bestehende Ebene verlangt eine ausdrückliche, passende Ersetzungsbestätigung. — gilt für: 6axis_twp_xyzabc
  - Beleg: gateway: `test_plane_gateway.py` — test_define_requires_convention_and_finite_complete_fields; gateway: `test_plane_gateway.py` — test_existing_plane_needs_exact_explicit_replacement
- **S2 (Daten):** Define bestätigt erst die vollständig zurückgelesene neue Matrix nach abgeschlossener Zeile. Es bewegt keine Achse und vergleicht G54 vor und nach dem Befehl. — gilt für: 6axis_twp_xyzabc
  - Beleg: gateway: `test_plane_gateway.py` — test_define_waits_for_whole_new_matrix_no_motion_g54_untouched
- **S3 (Wirkung):** Orient prüft Erreichbarkeit vor dem Schreiben, bestätigt Z auch ohne Hub, bewegt nur B/C und aktiviert erst danach die Ebene. — gilt für: 6axis_twp_xyzabc
  - Beleg: gateway: `test_plane_gateway.py` — test_orient_orders_retract_bc_then_activation_and_keeps_xya; gateway: `test_plane_gateway.py` — test_z_already_high_skips_move_but_confirms_height_twice; gateway: `test_plane_gateway.py` — test_unreachable_or_unknown_geometry_never_writes
- **S4 (Abbruch):** Abbruch während B/C lässt die definierte Ebene im Identitätsrahmen und sperrt planeFrame. Eine spätere Aktivierung wird nicht gesendet. — gilt für: 6axis_twp_xyzabc
  - Beleg: gateway: `test_plane_gateway.py` — test_abort_during_bc_leaves_identity_defined_and_plane_frame_closed
- **S5 (Ablehnung):** Aktuelle Controller-Lesungen entscheiden vor der Warteschlange und erneut im Schreib-Thread; eine inzwischen geänderte Ebene wird nicht ersetzt. — gilt für: 6axis_twp_xyzabc
  - Beleg: gateway: `test_plane_gateway.py` — test_current_gate_before_queue; gateway: `test_plane_gateway.py` — test_current_plane_checked_again_in_write_thread
- **S6 (Daten):** Die Seite bestätigt Schritte erst mit einer späteren passenden Maschinenlesung; ein später alter Zielbescheid öffnet Align nicht. Halten sendet genau die geprüfte Ebene und das angezeigte Ziel. — gilt für: 6axis_twp_xyzabc
  - Beleg: browser: `plane-known-angles.spec.ts` — Known Angles: navigation is free; definition waits for complete later read-back; browser: `plane-known-angles.spec.ts` — Align: a tap does nothing; a hold sends exactly the read target and plane; browser: `plane-known-angles.spec.ts` — a preview closes through motion; a late old answer cannot reopen it
- **S7 (Zeichnung):** Die Winkelansicht zeigt das laut Status eingesetzte Werkzeug; leer oder unbekannt zeichnet kein Werkzeug. Eine verkleinerte Seitenfläche schaltet die Wegwahl um, ohne eine andere Fenstergrösse vorauszusetzen. — gilt für: 6axis_twp_xyzabc
  - Beleg: browser: `plane-known-angles.spec.ts` — Known Angles draws the actual spindle tool; unknown or empty means no glyph; browser: `plane-guide-layout.spec.ts` — 1600 by 1000: both labelled rows fit; a smaller pane changes method navigation without resizing the window
- **S8 (Bedienbarkeit):** Jeder Flächenpunkt und lokale Kontakt verlangt eigenes Halten; nur eine passende veröffentlichte Revision bestätigt ihn. Ein Readerwechsel bricht Halten ab, fehlende bestätigte Fahrwerte werden nicht durch Vorgaben ersetzt. — gilt für: 6axis_twp_xyzabc
  - Beleg: browser: `plane-probe.spec.ts` — 25C: each face point needs its own hold, a matching published revision, and no automatic next move; browser: `plane-probe.spec.ts` — 25C: a Reader change cancels a point hold even at the same pose; browser: `plane-probe.spec.ts` — 25C: a missing confirmed lift cannot become a default probing move
- **S9 (Daten):** KEEP ist eine ausdrückliche Wahl, kein gemessener Nullpunkt. Eine gemischte Übernahme wartet auch nach der Antwort auf den endgültigen Ebenenrahmen; offene Wiederherstellung bleibt nach Neuladen sichtbar und sperrt Reset. — gilt für: 6axis_twp_xyzabc
  - Beleg: browser: `plane-probe.spec.ts` — 25C: explicit KEEP is a local choice, never a measured zero or a command; browser: `plane-probe.spec.ts` — 25C: measured Z with kept XY sends explicit choices and waits through the identity frame; browser: `plane-probe.spec.ts` — 25C: a fresh page sees the gateway recovery without its failed command and cannot reset it
- **S10 (Wirkung):** Tool richtet mit eigenem Halt auf, behält die definierte inaktive Ebene und wählt die nächste zulässige volle B/C-Umdrehung. Der bestehende Werkzeugauftrag bestätigt erst das gewählte Werkzeug mit angewendeter Länge im späteren Stillstand; Align bleibt ein eigener Halt. — gilt für: 6axis_twp_xyzabc
  - Beleg: gateway: `test_plane_gateway.py` — test_k274_upright_stops_in_identity_with_the_same_inactive_plane; gateway: `test_plane_gateway.py` — test_k274_upright_uses_legal_turns_in_plan_and_move; browser: `plane-tool.spec.ts` — 25D: Upright is a separate hold with the displayed target, never a page MDI chain; browser: `plane-tool.spec.ts` — 25D: tool start ACK cannot finish the step; later selected tool and length precede a separate Align hold

## Programm

| Funktion | Bedienort | Atome | Aussagen | Belegt | Offen |
|---|---|---|---|---|---|
| **Programm laden, neu laden, entladen** `F-LOAD` | Banner, Tab „Program“, Tab „Program“ › Dateien | 19 | 3 | 3 | 0 |
| **Programm hochladen (mit Umbenennen oder Ersetzen)** `F-UPLOAD` | Tab „Program“ | 8 | 2 | 2 | 0 |
| **Programm bearbeiten und speichern** `F-EDIT` | Editor, Tab „Program“ | 10 | 2 | 2 | 0 |
| **Programm herunterladen** `F-PROGDOWNLOAD` | Tab „Program“ | 2 | 0 | 0 | Aussagen noch nicht formuliert |
| **Programm starten, pausieren, fortsetzen, Einzelschritt** `F-RUN` | Tab „Program“ | 15 | 4 | 4 | 0 |
| **Start ab Zeile (mit Vormessung, sicherem Z, Spindel)** `F-RFL` | Einstellungen, Tab „Program“ | 22 | 6 | 6 | 0 |
| **Startfrage: Start vor fertiger Kollisionsprüfung bestätigen (Start, Einzelschritt, Start ab Zeile)** `F-STARTASK` | Startfrage (Start, Einzelschritt, Start ab Zeile) | 2 | 5 | 5 | 0 |
| **Satz ausblenden und optionaler Halt** `F-OPTSTOP` | Tab „Program“ | 6 | 1 | 1 | 0 |
| **G-Code ansehen, aktive Codes, Codewort-Referenz, Statistik** `F-GCODEVIEW` | G-Code-Referenz, Kopfzeile, Leiste › Sicherheit, Tab „Program“ | 13 | 0 | 0 | Aussagen noch nicht formuliert |
| **Vorschau des Werkzeugwegs** `F-PREVIEW` | Einstellungen | 13 | 0 | 0 | Aussagen noch nicht formuliert |

### Programm laden, neu laden, entladen

- **S1 (Bedienbarkeit):** Ein Programm lädt in E-Stop, ausgeschaltet und unreferenziert: nur Arm und Leerlauf zählen. — gilt für: alle
  - Beleg: browser: `setup-gates.spec.ts` — a program loads in E-Stop, off and unhomed: programLoad, no power or homing (BG-03); gateway: `test_button_gates_d.py` — test_open_in_estop_off_and_unhomed; gateway: `test_button_gates_d.py` — test_closed_disarmed_running_or_unread
- **S2 (Ablehnung):** Laden und Entladen werden abgelehnt, solange ein Start in Arbeit ist. — gilt für: alle
  - Beleg: gateway: `test_button_gates_d.py` — test_a_start_in_progress_refuses_load_and_unload
- **S3 (Wirkung):** Neu laden übernimmt die neue Revision; Entladen leert Programm und Vorschau. — gilt für: alle
  - Beleg: browser: `editor-guards.spec.ts` — Reload sends load_file with the loaded program's own path (F-LOAD.S3); gateway: `test_program_reload_unload.py` — test_a_reload_after_an_in_place_edit_is_published_by_the_poller; gateway: `test_program_reload_unload.py` — test_an_in_place_edit_of_the_same_path_is_an_edge; gateway: `test_program_reload_unload.py` — test_the_poller_decides_its_edge_with_it; gateway: `test_program_reload_unload.py` — test_an_edited_file_reloaded_publishes_its_new_source; gateway: `test_program_reload_unload.py` — test_unload_through_the_websocket_path

### Programm hochladen (mit Umbenennen oder Ersetzen)

- **S1 (Ablehnung):** Ein Upload ersetzt ein vorhandenes Programm nie ohne ausdrückliches Ersetzen (409); das Original bleibt unberührt; mit Ersetzen wird es ersetzt. — gilt für: alle
  - Beleg: gateway: `test_upload_conflict.py` — test_same_name_without_flag_is_409_and_original_untouched; gateway: `test_upload_conflict.py` — test_same_name_with_flag_replaces
- **S2 (Ablehnung):** Ein nicht freigegebener Schreiber lädt nichts hoch; geprüft im Moment des Veröffentlichens. — gilt für: alle
  - Beleg: gateway: `test_button_gates_b.py` — test_a_disarmed_writer_uploads_nothing; gateway: `test_button_gates_b.py` — test_a_disarm_while_the_body_arrives_refuses_at_the_publish

### Programm bearbeiten und speichern

- **S1 (Daten):** Der Editor bleibt an die Datei gebunden, auf der er geöffnet wurde: eine Änderung von außen zeigt den Konflikt, Speichern schreibt nur diese Datei. — gilt für: alle
  - Beleg: browser: `editor-guards.spec.ts` — external program change keeps buffer A, shows the conflict, saves A only
- **S2 (Ablehnung):** Verwerfen schließt einen sauberen Editor sofort, einen geänderten erst nach Rückfrage; „Weiter bearbeiten“ behält die Änderung. — gilt für: alle
  - Beleg: browser: `editor-guards.spec.ts` — discard: clean closes at once, dirty asks and Keep editing keeps the edit

### Programm starten, pausieren, fortsetzen, Einzelschritt

- **S1 (Bedienbarkeit):** Pause wirkt ohne Arm auf ein laufendes Programm; Fortsetzen braucht Arm. — gilt für: alle
  - Beleg: gateway: `test_button_gates.py` — test_pause_of_a_running_sequence_without_arm; gateway: `test_button_gates.py` — test_resume_still_needs_arm; gateway: `test_button_gates.py` — test_pause_disarmed_pauses_a_running_program; gateway: `test_button_gates.py` — test_resume_disarmed_is_refused
- **S2 (Bedienbarkeit):** Start über die Tastatur wartet auf den Programmtext wie der Knopf: eine Zulassung, nur die Geste unterscheidet sich. — gilt für: alle
  - Beleg: browser: `setup-gates.spec.ts` — Start by the shortcut waits for the program text like the button (one admission, BG-10)
- **S3 (Bedienbarkeit):** Die Knöpfe Start, Einzelschritt und Fortsetzen lösen nur nach vollständigem Halten aus, ein Tippen sagt warum; Pause bleibt ein Tippen. Die Leertaste bleibt sofort (S2). — gilt für: alle
  - Beleg: browser: `run-hold.spec.ts` — Start, Step and Resume fire on a complete hold only — a tap says why; Pause stays a tap
- **S4 (Abbruch):** Eine neue Revision desselben Programms bricht ein laufendes Halten ab; solange ihr Text lädt, startet ein Halten nichts. — gilt für: alle
  - Beleg: browser: `run-hold.spec.ts` — a new revision of the same program cancels a Start, Step or Resume hold — at its arrival, the text still loading; browser: `run-hold.spec.ts` — while a revision's text is still loading, Start and Step wait — a hold there runs nothing

### Start ab Zeile (mit Vormessung, sicherem Z, Spindel)

- **S1 (Daten):** Start ab Zeile ist EIN auto_run, gebunden an das gezeigte Programm, seine Version und die Zeile; die Aktion im Dialog ist ein Halten. — gilt für: alle
  - Beleg: browser: `run-hold.spec.ts` — Run from line: Start only opens the dialog on a tap; the dialog's action is a hold bound to the program and the line; browser: `run-hold.spec.ts` — Run from line with a pre-measurement is ONE auto_run carrying the toolsetter's values and its program — nothing waits in the browser (Codex R16 XZ-07)
- **S2 (Wirkung):** Der sichere Z-Schritt vor dem Start hebt Z von unten auf Maschinen-Oberkante und senkt es nie; liegt Z schon oben, entfällt er (die gesendete Befehlsfolge gegen ein simuliertes STAT). — gilt für: Machine
  - Beleg: gateway: `test_rfl_guard.py` — test_safe_z_reached_from_below_starts; gateway: `test_rfl_guard.py` — test_safe_z_above_zero_skips_mdi
- **S3 (Wirkung):** Auf echtem LinuxCNC startet Start ab Zeile mit Vormessung das Programm an der gewählten Zeile: seine erste Bewegung ist diese Zeile, mit dem gemessenen Werkzeug, seiner Länge und dem Spindel-Sollwert; die Zeile und das Programm laufen bis zu ihrem Ende; keine frühere Zeile bewegt sich; der Einstieg beginnt in Ruhe am Einfahrpunkt auf sicherer Höhe, ohne Absenken davor — aus dem Servo-Strom, je Abtastung über die Zeilen der Texte zugeordnet (G61.1 im Testprogramm; Sätze ohne Bewegung sieht dieser Kanal nicht). — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — rfl-line; native: `native_run.py` — rfl-line.counter-line+1; native: `native_run.py` — rfl-no-earlier-line; native: `native_run.py` — rfl-start-point; native: `native_run.py` — rfl-start-point.counter-entry-x+1
- **S4 (Abbruch):** Endet Start ab Zeile zwischen Spindel und Programm (Ablehnung, Abbruch, Sperren), wird die Spindel genau einmal ausgeschaltet — nur, wenn sie nachweislich von diesem Start läuft und seither niemand sie übernommen haben kann. — gilt für: alle
  - Beleg: gateway: `test_rfl_spindle_gateway.py` — test_a_refusal_behind_the_spindle_stops_it_once; gateway: `test_rfl_spindle_gateway.py` — test_a_disarm_at_the_auto_write; gateway: `test_rfl_spindle_gateway.py` — test_a_cancel_while_the_spindle_starts; gateway: `test_rfl_spindle_gateway.py` — test_another_screens_mdi_line
- **S5 (Unbekannt):** Ist nicht belegt, dass die Spindel dieses Starts steht oder dem Programm gehört, sagt es jeder Bildschirm: „Spindle may still be running — stop it“, solange Spindle Stop wirken würde, sonst „Spindle state unconfirmed — check the spindle“ — bis es gesehen wurde. — gilt für: alle
  - Beleg: gateway: `test_rfl_spindle_gateway.py` — test_never_seen_running; gateway: `test_rfl_spindle_gateway.py` — test_the_program_takes_it; browser: `feedback-channels.spec.ts` — the banner has two tiers, its why opens with a tap, and every way out of the message center marks it read
- **S6 (Daten):** Die Wahl im Dialog gilt für diesen einen Lauf und speichert nichts; er öffnet mit den Vorgaben, die der Server hält. Sind die Einstellungen der Verbindung noch nicht gelesen, sagt Start das, und nichts startet statt dessen. — gilt für: alle
  - Beleg: browser: `run-hold.spec.ts` — Run from line: new presets from elsewhere change nothing in the open dialog, and it saves none back; browser: `run-hold.spec.ts` — Run from line: Start waits for the connection's settings; nothing opens or starts by itself

### Startfrage: Start vor fertiger Kollisionsprüfung bestätigen (Start, Einzelschritt, Start ab Zeile)

- **S1 (Wirkung):** Eine Regel an drei Stellen (Eingang, Laufprotokoll, AUTO-Schreiben): fragt der Start, wird nichts geschrieben; die Zustimmung desselben Versuchs startet genau einmal. — gilt für: alle
  - Beleg: gateway: `test_start_ask_gateway.py` — test_the_positive_chain_entry_record_write_exactly_once; gateway: `test_start_ask_gateway.py` — test_v10_verified_at_the_entry_v11_at_the_record_asks_at_the_record; gateway: `test_start_ask_gateway.py` — test_a_change_just_before_the_write_thread_asks_at_the_write
- **S2 (Ablehnung):** Ein alter Client (ohne Prüfungsangabe) bekommt bei nötiger Zustimmung „Reload the page to confirm this start“; es wird nichts geschrieben. — gilt für: alle
  - Beleg: gateway: `test_command_dispatch.py` — test_a_raw_start_gets_the_reload_words_and_writes_nothing; gateway: `test_start_ask_gateway.py` — test_an_old_client_gets_the_reload_words_and_a_changed_program_is_refused
- **S3 (Abbruch):** Abbruch oder Not-Halt beendet jede offene Startfrage aller Verbindungen; ihr Dialog schließt, eine spätere Zustimmung startet nichts. — gilt für: alle
  - Beleg: gateway: `test_start_ask_gateway.py` — test_abort_voids_every_connection_s_ask_in_the_arrival_and_a_later_consent_starts_nothing; gateway: `test_start_ask_gateway.py` — test_every_owner_hears_of_it_through_its_outbox_by_attempt_and_ask; browser: `start-ask.spec.ts` — an E-Stop (Escape) or another client's Abort voids the open question: the dialog closes, nothing is sent after it
- **S4 (Bedienbarkeit):** Die Frage öffnet erst nach dem Loslassen des Drucks, der sie auslöste; Abbrechen sendet nichts; die Aktion im Dialog ist ein Halten. — gilt für: alle
  - Beleg: browser: `start-ask.spec.ts` — the question opens only after the press ends; Cancel sends nothing; the next press asks again; browser: `start-ask.spec.ts` — the dialog's action is a hold that sends the consent of exactly this ask once
- **S5 (Unbekannt):** Eine Controller-Aufnahme, die sich über den Koordinatenzustand widerspricht (G5x-Code ≠ Vorrichtung, G49 mit Versatz im vollen Vektor), ist an jeder Stelle nie geprüft; die Zustimmung „ungeprüft“ macht sie nicht geprüft. — gilt für: alle
  - Beleg: gateway: `test_bulk_pipeline.py` — test_a_a_status_out_of_step_with_the_interpreter_is_never_verified; gateway: `test_gateway_util.py` — test_a_the_p2_state_is_a_contradiction

### Satz ausblenden und optionaler Halt

- **S1 (Daten):** Satz ausblenden und optionaler Halt senden das Gegenteil des gemeldeten Schalters; die Anzeige folgt dem gemeldeten Zustand, nie dem Klick. — gilt für: alle
  - Beleg: browser: `strip-actions.spec.ts` — M01 and /BD send the opposite of the reported switch; the switch shows the status

## MDI

| Funktion | Bedienort | Atome | Aussagen | Belegt | Offen |
|---|---|---|---|---|---|
| **MDI-Befehl senden, Verlauf** `F-MDI` | Tab „MDI“ | 6 | 2 | 2 | 0 |

### MDI-Befehl senden, Verlauf

- **S1 (Ablehnung):** MDI wird abgelehnt, solange ein Programm läuft; ein zu langer Befehl wird abgelehnt, nicht abgeschnitten. — gilt für: alle
  - Beleg: gateway: `test_command_dispatch.py` — test_mdi_denied_while_running; gateway: `test_command_policy.py` — test_mdi_length_rejected_not_truncated
- **S2 (Bedienbarkeit):** Senden ist ein Halten, gebunden an die angezeigte Zeile: ein Tippen sendet nichts, eine Änderung der Zeile während des Haltens sendet nichts; Enter in der Zeile sendet sofort (Operator 2026-11-27); „Apply“ der Bildschirmtastatur behält die Zeile und sendet nichts. — gilt für: alle
  - Beleg: browser: `mdi-send-hold.spec.ts` — a tap on Send sends nothing and says so; the line stays; browser: `mdi-send-hold.spec.ts` — a complete hold sends the line shown, once — and its own send's cleared line says nothing at the button; browser: `mdi-send-hold.spec.ts` — typed on the on-screen keyboard, Send held by touch with the keyboard open: one send; browser: `mdi-send-hold.spec.ts` — a change of the line during the hold sends nothing; browser: `mdi-send-hold.spec.ts` — Enter in the line stays instant; browser: `mdi-send-hold.spec.ts` — the on-screen keyboard's Apply keeps the line and sends nothing; the hold sends it

## Werkzeuge

| Funktion | Bedienort | Atome | Aussagen | Belegt | Offen |
|---|---|---|---|---|---|
| **Werkzeugtabelle ansehen, suchen, sortieren** `F-TOOLTABLE` | 3D-Ansicht › Werkzeugdetails, Tab „Tools“ | 16 | 5 | 5 | 0 |
| **Werkzeug anlegen, bearbeiten, löschen, umnummerieren** `F-TOOLEDIT` | Tab „Tools“ | 32 | 12 | 12 | 0 |
| **Werkzeugdatei in LinuxCNC laden lassen (Vergleich, Bestätigung, ein Auftrag)** `F-TOOLLOAD` | Tab „Tools“, Tab „Tools“ › Tabelle laden | 11 | 7 | 7 | 0 |
| **Werkzeugbibliothek importieren (Fusion 360, FreeCAD)** `F-TOOLIMPORT` | Tab „Tools“ | 17 | 6 | 6 | 0 |
| **Werkzeugtabelle herunterladen** `F-TOOLDOWNLOAD` | Tab „Tools“ | 2 | 0 | 0 | Aussagen noch nicht formuliert |
| **Werkzeugwechsel (M6) mit Bestätigung** `F-TOOLCHANGE` | Dialog, Einstellungen, Tab „Tools“ | 14 | 2 | 2 | 0 |
| **Werkzeuglänge messen (M600) und Werkzeug entladen** `F-TOOLMEASURE` | Tab „Probing“ › Surface, Tab „Tools“ | 12 | 9 | 9 | 0 |
| **Toolsetter einrichten (Werkzeuglängen-Messung)** `F-TOOLSETTER` | Einstellungen › Toolsetter | 36 | 5 | 5 | 0 |
| **Werkzeugwechselposition G30 lesen, übernehmen, speichern** `F-G30` | Einstellungen › Toolsetter | 9 | 4 | 4 | 0 |

### Werkzeugtabelle ansehen, suchen, sortieren

- **S1 (Daten):** Eine Tabellenlesung gilt nur als vollständig, wenn LinuxCNCs eigene Tabelle sie belegt (Regel R): jede Zeile innerhalb der Toleranz gleich, dieselben Werkzeuge, ein Zeilenende am Schluss, keine ungelesene Zeile; jeder Schnitt einer io-Schreibung ist nicht vollständig. — gilt für: alle
  - Beleg: gateway: `test_tool_proof.py` — test_every_cut_of_150_tools; gateway: `test_tool_proof.py` — test_the_cut_last_digit_is_a_proven_row_of_a_partial_read; gateway: `test_tool_proof.py` — test_every_checkpoint_is_complete; gateway: `test_tool_proof_gateway.py` — test_partial_after_the_attempts_with_the_tools_named
- **S2 (Unbekannt):** Ein zufälliger Werkzeugwechsler, eine Werkzeugdatenbank oder eine nicht gelesene Steuerungstabelle machen die Lesung „nicht geprüft“ mit Grund — nie „keine Werkzeuge“; eine fehlgeschlagene Lesung zeigt keine Zeilen. — gilt für: alle
  - Beleg: gateway: `test_tool_proof.py` — test_an_unread_or_empty_controller_table_is_not_read_never_no_tools; gateway: `test_tool_proof_gateway.py` — test_a_random_changer_reads_unchecked_with_its_rows; gateway: `test_tool_proof_gateway.py` — test_a_corrupt_library_is_no_read_never_cached_rows; browser: `tool-table-read.spec.ts` — the read's proof: partial and unchecked name it, a failed read is not empty, 'No tools' only complete
- **S3 (Abbruch):** Eine Lesung gehört zu der Verbindung, der Instanz und der Konfiguration, unter der sie begann: wechselt eine davon bis zur Antwort, wird sie verworfen („Connection to LinuxCNC changed — try again“) — nie der alte Nachweis unter dem Namen einer anderen Instanz. Die strenge Bibliothekslesung hängt nicht davon ab, was der Statuspfad vorher las. — gilt für: alle
  - Beleg: gateway: `test_tool_proof_gateway.py` — test_after_the_stat_read; gateway: `test_tool_proof_gateway.py` — test_during_the_library_read; gateway: `test_tool_proof_gateway.py` — test_another_configurations_library_is_none_of_this_read; gateway: `test_tool_store.py` — test_a_warm_cache_is_no_proof_of_the_form
- **S4 (Daten):** Tab und HUD lesen die Werkzeugtabelle EINMAL je Änderung. Nennt die Seite die Bibliotheksrevision, deren Formen sie hält, lässt das Gateway bei Gleichstand genau die Formdaten weg; die Zeilen kommen immer ganz. Ein „gleich“, das die Seite nicht ergänzen kann, wird verworfen und durch EINE volle Lesung ersetzt. — gilt für: alle
  - Beleg: gateway: `test_tool_have_library.py` — test_same_leaves_out_exactly_the_payload; gateway: `test_tool_have_library.py` — test_another_revision_is_full; unit: `toolTableStore.test.ts` — same gives exactly what full gives: rows and records, the refused and the none included; browser: `tool-forms.spec.ts` — one read a ping for the tab and the strip; the next one names the library, and a same keeps its shapes; browser: `tool-forms.spec.ts` — a same the page cannot complete is replaced by one full read; nothing of it shows
- **S5 (Ablehnung):** Eine Werkzeugform über der Punkt- oder Eckenzahl wird nicht gebaut: die Zeile und der Editor sagen es, gezeichnet wird die Tabellen-Zylinderform, die Felder bleiben; ein Halter wird für sich abgelehnt. — gilt für: alle
  - Beleg: browser: `tool-forms.spec.ts` — a shape above the bounds says so in the row and the editor, its fields stay; a holder is refused on its own

### Werkzeug anlegen, bearbeiten, löschen, umnummerieren

- **S1 (Ablehnung):** Werkzeug bearbeiten wird abgelehnt, solange ein Programm läuft. — gilt für: alle
  - Beleg: gateway: `test_command_dispatch.py` — test_tool_edit_denied_while_running
- **S2 (Daten):** Anlegen lehnt eine unsinnige oder negative Werkzeugnummer ab. — gilt für: alle
  - Beleg: gateway: `test_command_dispatch.py` — test_add_tool_garbage_number_rejected; gateway: `test_command_dispatch.py` — test_add_tool_negative_number_rejected
- **S3 (Daten):** Umnummerieren begrenzt beide Nummern, die die Oberfläche sendet. — gilt für: alle
  - Beleg: gateway: `test_command_policy.py` — test_renumber_bounds_both_numbers_the_ui_sends
- **S4 (Wirkung):** Anlegen, Ändern, Löschen und Umnummerieren ändern genau ihren Datensatz, erhalten die übrigen Werte (alle Felder in jeder Spaltenfolge, Kommentar, Metadaten) und lassen LinuxCNC die geschriebene Tabelle einmal neu laden; eine nicht verstandene Zeile stoppt die Bearbeitung, nichts wird geschrieben. — gilt für: alle
  - Beleg: gateway: `test_tool_edit_contract.py` — test_the_fixture_reads_as_written; gateway: `test_tool_edit_contract.py` — test_save_changes_only_the_sent_fields_of_its_tool; gateway: `test_tool_edit_contract.py` — test_add_adds_one_record_and_keeps_every_other; gateway: `test_tool_edit_contract.py` — test_delete_removes_one_record_and_keeps_every_other; gateway: `test_tool_edit_contract.py` — test_renumber_moves_the_number_and_keeps_an_unsent_pocket; gateway: `test_tool_edit_contract.py` — test_renumber_takes_a_sent_pocket; gateway: `test_tool_edit_contract.py` — test_each_order_survives_save_delete_and_renumber_of_another_tool; gateway: `test_tool_edit_contract.py` — test_every_edit_refuses_and_writes_nothing; gateway: `test_tool_edit_contract.py` — test_comment_and_blank_lines_are_no_tool_and_stop_nothing; gateway: `test_tool_edit_contract.py` — test_shown_whole_edited_and_normalized; gateway: `test_tool_table.py` — test_every_field_of_a_linuxcnc_line_survives_a_rewrite; gateway: `test_tool_table.py` — test_a_value_with_more_decimals_is_not_rounded_by_a_rewrite; gateway: `test_tool_table.py` — test_any_order_either_case_and_crlf_read_alike; gateway: `test_tool_table.py` — test_a_whole_decimal_in_an_integer_field_reads_as_the_number; gateway: `test_tool_table.py` — test_orientation_is_written_as_the_integer_linuxcnc_reads; gateway: `test_tool_table.py` — test_a_line_not_read_exactly_is_skipped_or_refused_by_its_number
- **S4b (Wirkung):** LinuxCNC übernimmt die geschriebene Tabelle. — gilt für: alle
  - Beleg: native: `native_run.py` — tool-reload
- **S5 (Ablehnung):** Eine Bearbeitung schreibt die Tabelle nur auf einer Grundlage, die LinuxCNCs Tabelle vollständig belegt — beim Lesen der Grundlage UND im Schreib-Thread; sonst nichts geschrieben, kein Neuladen, und die Ablehnung nennt Ursache und Ausweg („T5 twice in the file — remove one, restart LinuxCNC“, „Last line has no line end — add it in an editor“ …; dieselben Worte in der Notiz des Tools-Tabs). Zufälliger Wechsler und Werkzeugdatenbank: gesperrt mit Grund (Q465-1, Schalter UNCHECKED_EDITS_BLOCKED). — gilt für: alle
  - Beleg: gateway: `test_tool_proof_gateway.py` — test_a_clean_prefix_is_refused_at_the_basis_read; gateway: `test_tool_proof_gateway.py` — test_the_basis_changed_in_the_write_thread_is_refused_there; gateway: `test_tool_proof_gateway.py` — test_the_refusal_and_the_read_name_the_same_cause; gateway: `test_tool_proof_gateway.py` — test_blocked_by_default_reading_stays
- **S5b (Ablehnung):** Die Schreibzulassung einer Bearbeitung wird nach ihren Prüfungen nochmals gefragt, unmittelbar vor dem Ersetzen der Datei: Entzug der Freigabe, verlorene Verbindung, ein Start oder eine andere LinuxCNC-Verbindung während der Prüfung — Tabelle und Bibliothek unverändert, kein Neuladen. Eine begonnene Schreibung läuft zu Ende. — gilt für: alle
  - Beleg: gateway: `test_tool_proof_gateway.py` — test_a_disarm_by_the_event_loop_while_the_check_thread_waits; gateway: `test_tool_proof_gateway.py` — test_a_connection_lost_while_the_check_reads; gateway: `test_tool_proof_gateway.py` — test_after_the_write_threads_compare; gateway: `test_tool_proof_gateway.py` — test_a_write_begun_is_not_taken_back; gateway: `test_tool_commit_gateway.py` — test_an_edit_whose_writer_is_lost_at_the_final_poll_writes_nothing
- **S5c (Wirkung):** Ist die Datei ersetzt, ist die Antwort die der Schreibung (ok): das Neuladen geht nur an die Verbindung des Auftrags — an keine andere, auch nach einem Wechsel nie —, die Metadaten folgen unabhängig von seinem Ausgang, und beide Ausgänge werden benannt; die Seite sagt, was offen bleibt, und behält keinen Entwurf. Ein Abbruch währenddessen beendet nur das Warten. — gilt für: alle
  - Beleg: gateway: `test_tool_commit_gateway.py` — test_a_reload_that_did_not_happen_drops_no_metadata_and_is_said; gateway: `test_tool_commit_gateway.py` — test_metadata_that_are_not_saved_are_said; gateway: `test_tool_commit_gateway.py` — test_an_edit_whose_link_changed_after_its_file_commit; gateway: `test_tool_commit_gateway.py` — test_a_change_while_it_is_confirmed_proves_nothing; gateway: `test_tool_commit_gateway.py` — test_an_abort_of_another_client_and_a_second_cancel; browser: `tool-table-read.spec.ts` — a written table that LinuxCNC did not load, or without its metadata, is said once — no draft kept
- **S5d (Ablehnung):** Ist ein Werkzeug ohne M6 vorbereitet, wird eine Bearbeitung nur geschrieben, wenn nach dem Laden an LinuxCNCs Index dasselbe Werkzeug in derselben vorbereiteten Tasche steht (Taschenwert frisch von HAL, nie aus der Datei); sonst nichts geschrieben („A tool is prepared — change to another tool or send T0“). Reine Längen-, Durchmesser- und Textänderungen bleiben erlaubt; nicht gelesen heißt abgelehnt. — gilt für: alle
  - Beleg: gateway: `test_tool_guard_gateway.py` — test_refused_while_prepared; gateway: `test_tool_guard_gateway.py` — test_admitted_when_nothing_is_prepared; gateway: `test_tool_guard_gateway.py` — test_renumber_onto_its_own_number; gateway: `test_tool_guard_gateway.py` — test_add_and_delete_write_the_pocket_the_file_got_meanwhile; gateway: `test_tool_guard_gateway.py` — test_a_length_a_diameter_a_text_of_any_tool; gateway: `test_tool_guard_gateway.py` — test_a_hash_line_takes_an_index_the_rewrite_drops; gateway: `test_tool_guard_gateway.py` — test_the_index_not_read; gateway: `test_tool_guard_gateway.py` — test_the_pins_absent_from_the_snapshot; gateway: `test_tool_guard_gateway.py` — test_the_pins_cleared_by_an_e_stop; gateway: `test_tool_guard_gateway.py` — test_a_preparation_under_way; gateway: `test_tool_guard.py` — test_every_case_as_linuxcnc_reads_it; gateway: `test_tool_guard.py` — test_the_preparation_on_the_snapshot_and_absent_when_unread
- **S5e (Ablehnung):** Eine Bearbeitung, die LinuxCNC neu laden lässt, wird nur im Stillstand geschrieben (auch im Not-Halt und bei Maschine aus); während eines Jogs und bei nicht gelesener Bewegung nichts geschrieben; der Schreiber ist auch nach diesen Lesungen das letzte Wort. — gilt für: alle
  - Beleg: gateway: `test_tool_guard_gateway.py` — test_moving; gateway: `test_tool_guard_gateway.py` — test_unread; gateway: `test_tool_guard_gateway.py` — test_a_jog_begun_while_the_write_reads; gateway: `test_tool_guard_gateway.py` — test_e_stop_and_machine_off_stand; gateway: `test_tool_guard_gateway.py` — test_disarmed; gateway: `test_tool_guard_gateway.py` — test_unregistered
- **S5f (Ablehnung):** Jede geschriebene Zeile ist für LinuxCNC eine Zeile (255 Bytes mit Zeilenende, kein Umbruch) und jede Ganzzahl eine seiner Zahlen; sonst vor dem Ersetzen mit dem Werkzeug genannt abgelehnt, nichts gekürzt. — gilt für: alle
  - Beleg: gateway: `test_tool_guard_gateway.py` — test_the_ghost_line_of_every_write; gateway: `test_tool_guard_gateway.py` — test_the_bytes_count_not_the_characters; gateway: `test_tool_guard_gateway.py` — test_a_long_line_in_the_file_names_its_tool_and_its_way_out; gateway: `test_tool_guard_gateway.py` — test_a_line_break_or_nul_in_the_text; gateway: `test_tool_guard_gateway.py` — test_a_pocket_in_the_file_linuxcnc_reads_as_another; gateway: `test_tool_guard.py` — test_the_ghost_the_writer_made; gateway: `test_tool_guard.py` — test_the_integers; browser: `tool-edit.spec.ts` — a refused write keeps the dialog and its draft: ${why} (je: A tool is prepared — change to another tool or send T0, Machine moving — wait until it stands, Prepared tool unclear since the E-Stop — send T0 first, T5: line too long for LinuxCNC — shorten its description)
- **S6 (Abbruch):** Das Warten auf LinuxCNCs Neuladen nach einer Bearbeitung oder einem Import hält _cmd_lock nicht: ein Abbruch oder Not-Halt eines anderen Clients kommt sofort an (WS und REST), der Schreibauftrag bleibt ganz; ein neuerer Auftrag beendet ein altes Warten, das nichts zurückschreibt. — gilt für: alle
  - Beleg: gateway: `test_tool_proof_gateway.py` — test_a_ws_edit_abort_from_another_client; gateway: `test_tool_proof_gateway.py` — test_a_rest_import_e_stop_from_another_client; gateway: `test_tool_proof_gateway.py` — test_a_newer_write_supersedes_an_old_wait_which_writes_nothing_back

### Werkzeugdatei in LinuxCNC laden lassen (Vergleich, Bestätigung, ein Auftrag)

- **S1 (Ablehnung):** Angeboten wird das Laden der Werkzeugdatei nur, wenn LinuxCNCs eigener Leser aus ihr dasselbe macht wie die Suite, die Datei das Werkzeug in der Spindel enthält und nichts unbekannt ist — EINE Regel für Vorschau, Lesung und Auslösen, ihre Reihenfolge ist der Vorrang der Ursachen; sonst der Grund mit Ausweg (≤ 60 Zeichen), an Knopf, Bearbeitung und Notiz dieselben Worte. — gilt für: alle
  - Beleg: gateway: `test_tool_load.py` — test_each_row_has_its_words; gateway: `test_tool_load.py` — test_the_loadable_file; gateway: `test_tool_load.py` — test_by_pairs; gateway: `test_tool_load.py` — test_the_second_cause_alone; gateway: `test_tool_load.py` — test_the_nine_files; gateway: `test_tool_load.py` — test_every_admitted_file_reads_the_same; gateway: `test_tool_load.py` — test_what_is_wrong_with_the_file_comes_first; gateway: `test_tool_load_gateway.py` — test_the_words_are_the_previews; browser: `tool-load.spec.ts` — offered where the file may be loaded: the partial read's note, the write note, More — closed with the reason
- **S2 (Daten):** Der Vergleich nennt entfernte, geänderte und neue Werkzeuge aus EINER Lesung (Datei, dann LinuxCNCs Tabelle der eigenen Verbindung), bindet beide Seiten (Datei und Tabelle samt Spindelwerkzeug) und sendet nichts; Taschen und Bemerkungen sind nicht vergleichbar und werden so benannt. — gilt für: alle
  - Beleg: gateway: `test_tool_load_gateway.py` — test_it_names_both_directions_and_binds_both_sides; gateway: `test_tool_load_gateway.py` — test_it_is_a_free_read_of_one_attempt_that_sends_nothing; gateway: `test_tool_load_gateway.py` — test_its_owner_is_judged_last; gateway: `test_tool_load_gateway.py` — test_the_file_then_the_owners_table_then_its_spindle; gateway: `test_tool_load.py` — test_the_memory_rev_changes_with_every_field_a_tool_and_the_spindle; gateway: `test_tool_load.py` — test_the_differences_both_directions; browser: `tool-load.spec.ts` — the dialog: counts, what is not compared, the list removed → changed → added, one request with exactly base and removed; browser: `tool-load.spec.ts` — 1000 removed and 1000 added: the counts name all, the rows come in portions; browser: `tool-load.spec.ts` — a press compares once, the button says so and nothing moves; a refused comparison opens no dialog
- **S3 (Ablehnung):** Ausgelöst wird nur, was bestätigt wurde: im Schreib-Thread steht der Vergleich noch einmal an (andere Datei, andere Tabelle, anderer Besitzer, andere entfernte Werkzeuge — abgelehnt), davor und danach die gemeinsame Zulassung mit Stillstand und vorbereitetem Werkzeug, der Schreiber zuletzt; nichts gesendet. Ein Stopp vor dem Beginn sendet nichts. — gilt für: alle
  - Beleg: gateway: `test_tool_load_gateway.py` — test_another_owner_of_the_comparison; gateway: `test_tool_load_gateway.py` — test_between_the_preview_and_the_commit; gateway: `test_tool_load_gateway.py` — test_at_each_read; gateway: `test_tool_load_gateway.py` — test_the_last_word_is_the_writer_from_memory; gateway: `test_tool_load_gateway.py` — test_the_prepared_tool_is_judged_on_the_files_bytes; gateway: `test_tool_load_gateway.py` — test_the_shared_admission; gateway: `test_tool_load_gateway.py` — test_a_link_replaced_before_the_write_is_never_asked; gateway: `test_tool_load_gateway.py` — test_before_the_write_nothing_is_requested; browser: `tool-load.spec.ts` — stale by a ping: the confirm closes, the acknowledgement is gone, the list stays until Check again; browser: `tool-load.spec.ts` — stale by a lost connection; a refused new comparison keeps it closed; browser: `tool-load.spec.ts` — a refused request stays in the dialog with its reason; nothing is sent again by itself; browser: `tool-load.spec.ts` — disarmed: the comparison is a read, Cancel works, the request is closed and says why
- **S4 (Wirkung):** Das Auslösen ist genau EIN Ladeauftrag an LinuxCNC auf der verglichenen Verbindung; keine Datei, keine Bibliothek wird geschrieben, nichts wird wiederholt (kein Versuch nach Frist oder Wiederverbindung). Entfernte Werkzeuge nur mit Bestätigung, nie das in der Spindel (Schalter REMOVAL_ALLOWED, Q-TF2-1). — gilt für: alle
  - Beleg: gateway: `test_tool_load_gateway.py` — test_one_nml_call_on_the_owners_link; gateway: `test_tool_load_gateway.py` — test_the_load_runs; gateway: `test_tool_load_gateway.py` — test_neither_at_the_bound_nor_after_a_reconnect; gateway: `test_tool_load_gateway.py` — test_the_acknowledged_tools_go; gateway: `test_tool_load_gateway.py` — test_too_few_too_many_or_other_numbers; gateway: `test_tool_load_gateway.py` — test_never_the_tool_in_the_spindle; gateway: `test_tool_load_gateway.py` — test_the_switch_off_refuses_and_says_so; gateway: `test_tool_load_gateway.py` — test_the_request_is_an_input_write; gateway: `test_tool_load_gateway.py` — test_in_the_write_the_request_stands
- **S5 (Unbekannt):** Danach wird nur gesagt, was beobachtet ist: angefordert, und ob LinuxCNCs Tabelle die Werte der Datei zeigt (Werte, nie Tasche oder Bemerkung) — nie, dass LinuxCNC geladen hat: ein verworfener Auftrag mit fremdem Werte-Schreiben und verweigertem Speichern sieht gleich aus. — gilt für: alle
  - Beleg: gateway: `test_tool_load_gateway.py` — test_dropped_a_foreign_put_of_exactly_these_values_and_a_refused_save; gateway: `test_tool_load_gateway.py` — test_the_load_is_dropped; gateway: `test_tool_load_gateway.py` — test_a_foreign_put_with_a_successful_save; gateway: `test_tool_load_gateway.py` — test_shown_needs_v_and_then_s; gateway: `test_tool_load_gateway.py` — test_the_load_failed_and_left_the_table_empty; gateway: `test_tool_load_gateway.py` — test_the_nml_write_that_raised_once_begun; gateway: `test_tool_load_gateway.py` — test_the_gateways_words; gateway: `test_tool_load_gateway.py` — test_the_replys_values; browser: `tool-load.spec.ts` — not shown, not awaited, changed since: each said, and a late load turns the note
- **S6 (Unbekannt):** Die Notiz gehört der Lesung auf dem Schirm (Pfad, Instanz, INI, Verbindung, Stand, vollständig): ein anderer Besitzer oder eine Lesung, die es nicht mehr zeigt, beendet sie endgültig; die offene Schreibnotiz bleibt und wird nur umformuliert (Kopf × Ausweg), „angefordert“ steht einmal, eine verlorene Antwort heißt „nicht bestätigt“. — gilt für: alle
  - Beleg: browser: `tool-load.spec.ts` — the note is the read's: shown, kept over a socket loss, gone under another LinuxCNC of the same file; browser: `tool-load.spec.ts` — once shown, a read that does not show it ends it — for good; the X ends it too; browser: `tool-load.spec.ts` — the write note stands after shown values, reworded, never ended by them; 'requested' stands once; browser: `tool-load.spec.ts` — a lost reply: the outcome is unknown, no note, the confirm closed until Check again; gateway: `test_tool_load_gateway.py` — test_load_refusal_and_owner; gateway: `test_tool_load_gateway.py` — test_the_own_commit_repeated
- **S7 (Abbruch):** Das Beobachten hält _cmd_lock nicht: ein Abbruch oder Not-Halt eines anderen Clients kommt an, der anfordernde wird beantwortet, der Auftrag läuft zur Frist; auf vollständiger Grundlage geht die Antwort sofort hinaus. — gilt für: alle
  - Beleg: gateway: `test_tool_load_gateway.py` — test_in_the_wait_the_client_is_answered_and_the_job_goes_on; gateway: `test_tool_load_gateway.py` — test_the_load_ran; gateway: `test_tool_load_gateway.py` — test_a_newer_write_or_load; gateway: `test_tool_load_gateway.py` — test_another_controller

### Werkzeugbibliothek importieren (Fusion 360, FreeCAD)

- **S1 (Daten):** Vorhandene Werkzeuge werden standardmäßig nur in den Metadaten aufgefrischt; die gemessene Länge bleibt. — gilt für: alle
  - Beleg: browser: `tool-import.spec.ts` — existing tools default to reviewed metadata refresh, not full replacement; gateway: `test_tool_refresh.py` — test_real_preview_and_refresh_preserve_exact_table_bytes
- **S2 (Ablehnung):** Vollständiges Ersetzen erfordert die ausdrückliche Wahl dieser Art und zeigt die Längen, die ersetzt werden; eine veraltete Prüfung fällt nie auf Ersetzen zurück. — gilt für: alle
  - Beleg: browser: `tool-import.spec.ts` — full replacement requires selecting that mode and shows length replacement; browser: `tool-import.spec.ts` — stale review stays visible as an error and never falls back to replacement
- **S3 (Daten):** Die FreeCAD-Vorschau behält gemessene Offsets, zeigt eine eigene Form und erklärt neue Längen. — gilt für: alle
  - Beleg: browser: `freecad-import.spec.ts` — FreeCAD preview retains measured offsets, renders a custom shape, and explains new lengths
- **S4 (Ablehnung):** Ein Import schreibt die Tabelle nicht, solange ein Werkzeugwechsel angefordert ist (409), und nicht für einen nicht freigegebenen Schreiber. — gilt für: alle
  - Beleg: gateway: `test_button_gates_b.py` — test_a_pending_tool_change_replaces_nothing; gateway: `test_button_gates_b.py` — test_a_disarmed_writer_replaces_nothing; gateway: `test_tool_commit_gateway.py` — test_the_import_whose_writer_is_lost_at_its_poll_replaces_nothing
- **S5 (Wirkung):** Ein Import lädt nur über die Verbindung, unter der er begann: wechselt sie nach dem Ersetzen der Datei, wird keine andere beauftragt und nichts wiederholt; die Antwort nennt den Ausgang des Neuladens und nicht gespeicherte Metadaten. — gilt für: alle
  - Beleg: gateway: `test_tool_commit_gateway.py` — test_an_import_whose_link_changed_after_its_file_commit; gateway: `test_tool_commit_gateway.py` — test_an_import_whose_link_changed_before_the_nml_write; gateway: `test_tool_commit_gateway.py` — test_unchanged_it_is_confirmed_and_the_import_says_so; browser: `tool-import.spec.ts` — an import whose load or metadata did not happen says so beside its result
- **S6 (Ablehnung):** Ein Import ersetzt nichts, solange er ein ohne M6 vorbereitetes Werkzeug verschöbe, etwas sich bewegt oder eine Zeile für LinuxCNC keine Zeile wäre; der Grund steht im Importdialog. — gilt für: alle
  - Beleg: gateway: `test_tool_guard_gateway.py` — test_import; gateway: `test_tool_guard_gateway.py` — test_an_import_that_keeps_it; gateway: `test_tool_guard_gateway.py` — test_a_random_changer_and_a_tool_database; gateway: `test_tool_guard_gateway.py` — test_moving; gateway: `test_tool_guard_gateway.py` — test_the_ghost_line_of_every_write; browser: `tool-import.spec.ts` — an import the tool guard refuses (${status}) stays in its dialog (je: 409, 400)

### Werkzeugwechsel (M6) mit Bestätigung

- **S1 (Ablehnung):** Bestätigen ist nur offen für einen freigegebenen Client mit einer offenen Anforderung; ohne Anforderung mit dem Grund „No tool change pending“. — gilt für: alle
  - Beleg: gateway: `test_button_gates.py` — test_open_for_an_armed_client_with_a_pending_request; gateway: `test_button_gates.py` — test_closed_without_a_request; gateway: `test_button_gates.py` — test_closed_disarmed
- **S2 (Wirkung):** Auf echtem LinuxCNC wartet M6 bis zur ausdrücklichen Bestätigung (5 s gehalten: Anforderung offen, Interpreter nicht idle, Werkzeug unverändert, mit 20 Hz geprüft) und läuft dann mit dem neuen Werkzeug und seiner Länge weiter. — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — m6-hold

### Werkzeuglänge messen (M600) und Werkzeug entladen

- **S1 (Daten):** Direkte Messung: Messen sendet EINEN Auftrag tool_measure mit der Werkzeugnummer und ohne Werte der Seite — die Toolsetter-Werte nimmt das Gateway aus der bestätigten Sektion, die es hält (der Sendevertrag). — gilt für: alle
  - Beleg: browser: `toolsetter-setup.spec.ts` — Measure Current is ONE command: the tool_measure job
- **S2 (Daten):** Vormessung beim Start ab Zeile: EIN auto_run mit pre_tool und probe_vars (der Sendevertrag; Werte exemplarisch geprüft). — gilt für: alle
  - Beleg: browser: `run-hold.spec.ts` — Run from line with a pre-measurement is ONE auto_run carrying the toolsetter's values
- **S3 (Ablehnung):** Ohne eingerichteten Toolsetter (Sektion vom Server bestätigt) bleiben Messen und Entladen aus — mit Grund. — gilt für: alle
  - Beleg: browser: `toolsetter-setup.spec.ts` — without the server's settings, and without a saved section, Measure Current and Unload (M600) stay off
- **S4 (Daten):** Die Abbildung nennt genau 23 Var-Nummern: #3004–#3007, #3009, #3010, #3013, #3100–#3115. — gilt für: alle
  - Beleg: unit: `toolsetterSetup.test.ts` — writes the var numbers tool_touch_off.ngc reads
- **S4b (Daten):** Jede Nummer der Abbildung ist die, die tool_touch_off.ngc für ihren Wert liest; jede andere Verwendung der Bereiche im Code der Routine, gelesen wie LinuxCNC liest (Leerraum ignoriert), ist benannt oder abgelehnt. — gilt für: alle
  - Beleg: gateway: `test_toolsetter_routine_map.py` — test_every_mapped_number_is_read_into_the_keys_own_variable; gateway: `test_toolsetter_routine_map.py` — test_every_use_of_the_ranges_is_its_own_read_or_the_known_write; gateway: `test_toolsetter_routine_map.py` — test_the_probe_number_is_not_a_toolsetter_field; gateway: `test_toolsetter_routine_map.py` — test_a_read_spelled_with_spaces_or_split_digits_is_seen; gateway: `test_toolsetter_routine_map.py` — test_an_unknown_parameter_form_fails; gateway: `test_toolsetter_routine_map.py` — test_comments_and_the_routines_own_spellings_pass
- **S5 (Wirkung):** Auf echtem LinuxCNC landet die gemessene Länge in der Werkzeugtabelle (die Länge vor der Messung ± 0,002 mm) und als derselbe Wert im G43-Offset; ein um 1 mm versetztes #3102 fällt durch. — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — m600-t1; native: `native_run.py` — m600-t1.counter-3102
- **S6 (Daten):** Entladen sendet im M600-Modus EINEN Auftrag tool_unload_measure, im Standardmodus tool_change 0. — gilt für: alle
  - Beleg: browser: `toolsetter-setup.spec.ts` — Unload is ONE command on a HOLD: the tool_unload_measure job in M600 mode, tool_change 0 in the standard mode
- **S6b (Wirkung):** Auf echtem LinuxCNC entlädt T0 M600 das Werkzeug: die Spindel leer, keine Länge mehr aktiv. — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — m600-unload
- **S7 (Wirkung):** Mit Rückfahrt (#3106 = 1) endet M600 oben an X/Y des Aufrufs, auch von der obersten Lage auf ein längeres Werkzeug: kein Endlagenfehler, kein eigener Abstieg. — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — m600-t1-return; native: `native_run.py` — m600-t1-return.counter-x+1; gateway: `test_m600_preview_worker.py` — test_the_return_from_the_top_with_a_longer_tool_stays_inside_the_travel

### Toolsetter einrichten (Werkzeuglängen-Messung)

- **S1 (Daten):** Die Einrichtung zählt erst, wenn der Server die Sektion bestätigt hat; eine Teil-Sektion nennt, was fehlt, und eine Änderung speichert nur dieses Feld. — gilt für: alle
  - Beleg: browser: `toolsetter-setup.spec.ts` — a save the server never confirmed is no setup; its confirmation is; browser: `toolsetter-setup.spec.ts` — a partial section: the form names what is missing, shows unset fields empty, and a change saves only that field
- **S2 (Wirkung):** Jeder Programmstart aus Idle (Cycle Start, der erste Schritt, auto_run und Start ab Zeile) übernimmt zuerst die vom Server bestätigte Sektion in den Interpreter, gebunden an Sektion und INI; ohne vollständige Übernahme kein Start; sind alle Zahlen schon als übernommen oder rückgelesen gebucht, wird nichts geschrieben; MDI, Werkzeugwechsel, pausierter Schritt und Resume gleichen nicht ab. — gilt für: alle
  - Beleg: gateway: `test_toolsetter_sync.py` — test_cycle_start_applies_the_saved_section_first; gateway: `test_toolsetter_sync.py` — test_the_first_step_from_idle_syncs; gateway: `test_toolsetter_sync.py` — test_a_direct_run_from_line_syncs; gateway: `test_toolsetter_sync.py` — test_a_chunk_not_taken_refuses_the_start; gateway: `test_toolsetter_sync.py` — test_a_section_changed_between_choice_and_write_refuses; gateway: `test_toolsetter_sync.py` — test_a_booked_basis_writes_nothing_and_a_change_between_starts_writes_again; gateway: `test_toolsetter_sync.py` — test_a_confirmed_read_back_with_the_sections_numbers_writes_nothing; gateway: `test_toolsetter_sync.py` — test_a_paused_step_and_a_resume_never_sync; gateway: `test_toolsetter_sync.py` — test_mdi_and_a_tool_change_never_sync
- **S2b (Ablehnung):** Start ab Zeile mit Dialogwerten, die nicht die bestätigte Sektion sind, wird vor jeder Wirkung abgelehnt — nicht einmal das Skip-Flag wird geschrieben. — gilt für: alle
  - Beleg: gateway: `test_toolsetter_sync.py` — test_run_from_line_with_other_client_values_is_refused_before_any_effect
- **S2c (Wirkung):** Auf echtem LinuxCNC erreicht eine bei ausgeschalteter Maschine gespeicherte Sektion den Interpreter beim Programmstart: das M600 des Programms misst mit dem neuen #3102 (Länge = Tabelle vorher + Delta ± 0,002; die alte Basis fällt durch), die Buchung zeigt danach jede Zahl der Sektion als übernommen, ein zweiter Start schreibt nichts. — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — ts-sync-program-m600; native: `native_run.py` — ts-sync-program-m600.counter-old-basis; native: `native_run.py` — ts-sync-booking; native: `native_run.py` — ts-sync-stable
- **S3 (Daten):** Das Formular zeigt, was die Maschine hält — aus der Buchung des Gateways je Verbindung: im Interpreter bestätigt, gespeichert und noch nicht übernommen, nicht bestätigt (n von 23), noch nicht bekannt; ohne Einrichtung kein Abgleich; ein Speichern, das die Rücklesung schon bestätigt, sendet nichts. — gilt für: alle
  - Beleg: browser: `toolsetter-setup.spec.ts` — the machine line follows the gateway's booking: not known, confirmed, pending, not confirmed; browser: `toolsetter-setup.spec.ts` — not set up: no machine line beyond the setup note, which says nothing is written; browser: `toolsetter-setup.spec.ts` — a save while the machine is not ready sends nothing; the line says it is not yet in the machine; browser: `toolsetter-setup.spec.ts` — a save the read-back already confirms pushes nothing; one it does not gets the convenience push (Codex R309); unit: `toolsetterState.test.ts` — equal numbers only assumed: not confirmed — the file's numbers are no proof; unit: `toolsetterState.test.ts` — one key unknown beside taken ones: not confirmed, the part named; unit: `ws/statusStore.test.ts` — belongs to its connection — a new one shows none until its own arrives

### Werkzeugwechselposition G30 lesen, übernehmen, speichern

- **S1 (Ablehnung):** Speichern prüft das Fenster, bevor sich etwas bewegt, und verlangt die Basis, auf der der Entwurf beruht. — gilt für: alle
  - Beleg: gateway: `test_g30.py` — test_out_of_the_window_is_refused_before_anything_moves; gateway: `test_g30.py` — test_a_write_without_its_basis_is_refused
- **S2 (Ablehnung):** Hat der Interpreter G30 inzwischen geändert, ist das ein Konflikt („G30 changed meanwhile — reload“); ein anders zurückgelesener Wert ist nicht bestätigt. — gilt für: alle
  - Beleg: gateway: `test_g30.py` — test_a_value_the_interpreter_changed_meanwhile_is_a_conflict; gateway: `test_g30.py` — test_a_value_read_back_differently_is_not_confirmed
- **S3 (Daten):** Der Entwurf gilt je Achse: Speichern schreibt nur getippte Achsen, eine unberührte folgt dem gelesenen Stand — die Änderung einer anderen Station wird nicht zurückgesetzt. Eine übernommene Position gilt als Ganzes und schickt alle Achsen. — gilt für: alle
  - Beleg: unit: `g30Form.test.ts` — only a typed axis is written, on the value it was entered on; browser: `g30.spec.ts` — another station's Y stays: an entry in X follows it, sends X alone and is saved; browser: `g30.spec.ts` — a captured position is one: every axis goes out, the unchanged ones too, and a foreign Y ends all of it
- **S4 (Daten):** Eine Eingabe, deren gespeicherter Wert, Verbindung oder Einheit eine andere ist, endet und wird mit ihrem Wert genannt; Einstellungen schließen fragt über einem Entwurf und wartet auf ein laufendes Speichern. — gilt für: alle
  - Beleg: unit: `g30Form.test.ts` — another connection or unit ends every entry, at equal numbers too; the kinematics mode only a captured one; browser: `g30.spec.ts` — a reconnect ends a typed entry, equal numbers or not; the section stays readable through it; browser: `g30.spec.ts` — closing over a draft asks: Keep editing keeps it, Discard closes and writes nothing; browser: `g30.spec.ts` — a save on its way: no way closes Settings, each says why where it was pressed; the answer opens them

## Antasten und Flächenkompensation

| Funktion | Bedienort | Atome | Aussagen | Belegt | Offen |
|---|---|---|---|---|---|
| **Geführte Ebene: Flächenpunkte messen und definieren (Backend)** `F-PLANE-FACE` | — | 5 | 4 | 4 | 0 |
| **Geführte Ebene: lokal messen und Ergebnis übernehmen (Backend)** `F-PLANE-LOCAL` | — | 6 | 4 | 4 | 0 |
| **Antasten: Kanten, Ecken, Bohrung, Zapfen, Winkel, Steg und Nut** `F-PROBE` | Einstellungen › Probing, Tab „Probing“, Tab „Probing“ › Surface | 88 | 9 | 9 | 0 |
| **Taster kalibrieren** `F-PROBECAL` | Tab „Probing“ | 19 | 10 | 10 | 0 |
| **Fläche abtasten (Surface-Scan)** `F-SURFACE` | Tab „Probing“, Tab „Probing“ › Surface | 23 | 5 | 5 | 0 |
| **Flächenkompensation ein/aus und Interpolation umschalten** `F-COMP` | Dialog, Tab „Probing“, Tab „Probing“ › Surface | 19 | 5 | 5 | 0 |
| **Frage der Flächenkompensation: vor und nach dem Vermessen eines Werkzeugs, am Programmende und nach einem Abbruch** `F-COMPASK` | Kompensationsfrage (Werkzeugwechsel, Programmende, Abbruch) | 8 | 6 | 6 | 0 |

### Geführte Ebene: Flächenpunkte messen und definieren (Backend)

- **S1 (Wirkung):** Ein Punkt besteht aus vier getrennt zugelassenen Z-Fahrten, mit Rückkehr zur Starthöhe und ohne XY-/Drehachsenbewegung. — gilt für: 6axis_twp_xyzabc
  - Beleg: gateway: `test_face_gateway.py` — test_fast_lift_slow_return_then_complete
- **S2 (Daten):** Der Radius wird im Raum entlang der Werkzeugachse addiert, danach folgt der Tischtransform. Drei Mittelpunkte bestimmen die radiuskorrigierte Fläche mit orthogonaler G54-Projektion als Ursprung. — gilt für: 6axis_twp_xyzabc
  - Beleg: gateway: `test_plane_points.py` — test_radius_is_added_in_room_before_table_rotation; gateway: `test_plane_points.py` — test_common_normal_radius_and_orthogonal_origin
- **S3 (Abbruch):** Abbruch oder geänderte Grundlage erlaubt keine Folgefahrt; alte oder unbewiesene Kontaktmeldungen vervollständigen keinen Punkt. — gilt für: 6axis_twp_xyzabc
  - Beleg: gateway: `test_face_gateway.py` — test_abort_at_each_boundary_sends_no_following_motion; gateway: `test_face_gateway.py` — test_geometry_change_between_strokes_refuses_before_return; gateway: `test_face_gateway.py` — test_missing_stale_duplicate_and_unsettled_results_refuse_next_motion
- **S4 (Daten):** Define nutzt den gemeinsamen Matrix-Rücklesekern. Der vierte Punkt meldet seinen Abstand, ohne eine gut bestimmte Ebene zu sperren. — gilt für: 6axis_twp_xyzabc
  - Beleg: gateway: `test_face_gateway.py` — test_three_points_define_through_shared_readback_kernel_no_motion; gateway: `test_face_gateway.py` — test_fourth_point_difference_is_information_not_a_define_block

### Geführte Ebene: lokal messen und Ergebnis übernehmen (Backend)

- **S1 (Wirkung):** Lokale Z-, Eck- und Bohrkontakte halten ABC fest; aus der Bohrung geht es zuerst zur gemessenen Mitte und dann entlang der Werkzeugachse heraus. — gilt für: 6axis_twp_xyzabc
  - Beleg: gateway: `test_local_gateway.py` — test_local_z_holds_abc_keeps_g54_and_writes_no_offset; gateway: `test_local_gateway.py` — test_each_corner_uses_its_two_material_directions; gateway: `test_local_gateway.py` — test_hole_centres_before_tool_axis_exit_and_fits_off_center
- **S2 (Daten):** Die Übernahme verlangt measured oder KEEP für jeden Anteil, schreibt G69, genau eine P0/Q313-Definition und M530 P0 Q2, ohne G54 oder Gelenke zu ändern. — gilt für: 6axis_twp_xyzabc
  - Beleg: gateway: `test_local_gateway.py` — test_commit_is_g69_one_definition_q2_and_no_joint_move; gateway: `test_local_gateway.py` — test_commit_missing_choice_or_unmeasured_component_never_clears
- **S3 (Abbruch):** Abbruch nach G69 meldet keine Ebene, hält die vollständige alte Definition und verlangt ausdrückliches Wiederherstellen. Unklare Kontaktfolgen fahren nicht weiter. — gilt für: 6axis_twp_xyzabc
  - Beleg: gateway: `test_local_gateway.py` — test_abort_after_confirmed_g69_reports_none_and_keeps_frame_closed; gateway: `test_local_gateway.py` — test_missing_old_or_duplicate_word_cannot_start_retreat
- **S4 (Ablehnung):** Istwertzittern bei unveränderter Soll-Lage hält Ergebnisse gültig; echte Drehung oder eine fremde Querfahrt verwirft sie. — gilt für: 6axis_twp_xyzabc
  - Beleg: gateway: `test_local_gateway.py` — test_encoder_steps_keep_run_collection_and_commit_valid; gateway: `test_local_gateway.py` — test_real_rotary_change_invalidates_results_stickily; gateway: `test_local_gateway.py` — test_cross_axis_jog_during_stroke_never_sends_retreat

### Antasten: Kanten, Ecken, Bohrung, Zapfen, Winkel, Steg und Nut

- **S1 (Daten):** Ein Antast-Button sendet genau einen Auftrag probe_run mit seiner probe_…-Routine und genau den Var-Nummern der Zuordnung (Zweck probe); jeder Wert endlich; kein mdi. — gilt für: alle
  - Beleg: browser: `probe-click.spec.ts` — ${form.sub}: a held probe button sends its routine with the panel's numbers (je: Outside, Boss/Pocket, Ridge/Valley, Angle, Calibrate)
- **S2 (Daten):** Jede Var-Nummer, die das Panel und der Toolsetter schreiben, ist in der Var-Datei jedes Beispielprofils deklariert. — gilt für: alle
  - Beleg: unit: `probeVarFiles.test.ts` — ${rel} declares every number the probe panel and the toolsetter write (je: xyz3/sim.var, xyzabc6/sim.var, xyzac5/sim.var)
- **S2b (Daten):** Mindestens drei Var-Dateien der Beispielprofile werden gefunden (die Bedingung des Deklarationstests). — gilt für: alle
  - Beleg: unit: `probeVarFiles.test.ts` — are found: one per example profile
- **S3 (Wirkung):** Auf echtem LinuxCNC setzt Z-Antasten (probe_z_minus_wco, #3030 = 0) G54 Z auf die Platte aus der HAL der Kopie (−180 ± 0,003 mm, Kontakt #5070 = 1); eine um 1 mm versetzte Erwartung fällt durch; ohne Kontakt in der Suchtiefe meldet es keinen Kontakt, setzt nichts, und LinuxCNC meldet den Fehler. — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — probe-z; native: `native_run.py` — probe-z.counter-plate-1; native: `native_run.py` — probe-z-miss
- **S4 (Wirkung):** Auf echtem LinuxCNC startet der Z-Flächenknopf seinen ganzen Auftrag (Auto Zero an: Modus 0) über den Handler probe_run: der Handler liefert die Panelwerte samt #3116 = 0 einmal (aus dem Trace des Gateways), G54 Z wird die Platte (± 0,003 mm); eine unbekannte Routine und der ausgeschaltete Schalter werden abgelehnt und ändern nichts; ohne Kontakt kommt der Fehler über diesen Weg an. Ein auf mdi zurückgebauter Treiber fällt durch. — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — probe-run; native: `native_run.py` — probe-run.counter-plate-1; native: `native_run.py` — probe-run.not-a-routine; native: `native_run.py` — probe-run.feature-off; native: `native_run.py` — probe-run-miss; browser: `probe-click.spec.ts` — ${key}: the job the button sends is the native stage's whole job (je: z_surface)
- **S5 (Daten):** Ein geändertes, noch nicht vom Server gehaltenes Feld trägt einen amberfarbenen Balken, eine abgelehnte Änderung einen roten; gespeichert ist neutral. Die Zustände gehören der Änderung, nicht dem Wert, und ändern keine Feldhöhe. — gilt für: alle
  - Beleg: unit: `fieldState.test.ts` — a refusal marks the refused change; the next edit is a draft — the same value too; browser: `probe-calibration.spec.ts` — the settings at ${vp.name}: draft, refused and saved keep every cell's height; the section line is one line (je: desktop, touch-fullhd, narrow-150)
- **S6 (Unbekannt):** Die Zeile unter „Probe Values“ nennt die Quelle der Werte (gespeichert, Vorgaben, noch nicht gespeichert) und nur, was eine gültige Buchung belegt: auf der Maschine, der nächste Probe schreibt, teils, oder Maschinenwert unbekannt. Ein Linkwechsel oder ein Text, der die Parameter schreiben kann, macht sie unbekannt. Verglichen werden genau die Werte, die der nächste Auftrag dieser Prozedur sendet; eine offene Bearbeitung („Not saved yet“) nimmt keinen unbekannten Maschinenwert aus der Aussage. — gilt für: alle
  - Beleg: unit: `probeMachine.test.ts` — one unknown value makes the line unknown — whatever the others are; unit: `probeMachine.test.ts` — an open edit takes no unknown value out of the line; gateway: `test_probe_book.py` — test_a_link_change_makes_every_entry_unknown; gateway: `test_cal_gateway.py` — test_what_the_text_does_not_settle_is_all; browser: `probe-calibration.spec.ts` — the machine line follows the booking, value by value, and says no more than it proves; browser: `probe-calibration.spec.ts` — an open edit keeps the machine's evidence in the line, in one row, at ${vp.name} (je: desktop, touch-fullhd, narrow-150)
- **S7 (Daten):** Die zehn gemeinsamen Antastwerte stehen in den Einstellungen und gelten im Auftrag so, wie der Server sie hält: ein offener oder abgelehnter Wert erreicht die Maschine nie, und die Zeile sagt es. Die eigenen Eingaben der Prozedur gelten wie angezeigt. — gilt für: alle
  - Beleg: unit: `probeJob.test.ts` — the shared settings count as the server holds them, the procedure's inputs as shown — in every procedure; browser: `settings-save.spec.ts` — a refused probe value: a probe, a calibration and a scan later no save, no parameter write and no job holds it
- **S8 (Daten):** Auto Zero und Set Rotation wirken nur, wo eine Routine sie liest: #3031 ist außer bei den acht Winkelroutinen immer 0. Die Tabelle steht gegen die Routinendateien. — gilt für: alle
  - Beleg: unit: `probeRoutines.test.ts` — every probe routine reads the mode, the eight angle routines the rotation; unit: `probeJob.test.ts` — Auto Zero and Set Rotation go out only where they act

### Taster kalibrieren

- **S1 (Daten):** Kalibrieren sendet seine Routine mit der Achswahl #3036 und den Zahlen der Kalibrier-Zuordnung. — gilt für: alle
  - Beleg: browser: `probe-click.spec.ts` — ${form.sub}: a held probe button sends its routine with the panel's numbers (je: Calibrate)
- **S2 (Wirkung):** Eine Kalibrierung liefert nur einen Kandidaten: der aktive Offset und #3032 bleiben unverändert, bis Apply ihn übernimmt. Angeboten wird er erst mit dem Ergebnis desselben Laufs und einem sauberen Ende. — gilt für: alle
  - Beleg: gateway: `test_cal_runs.py` — test_a_complete_run_offers_its_value; gateway: `test_cal_gateway.py` — test_calibrate_then_abort_leaves_controller_and_record; gateway: `test_cal_routines.py` — test_each_routine_computes_what_upstream_did_and_leaves_3032
- **S2b (Wirkung):** Auf echtem LinuxCNC bietet die Kalibrierung am Werkstück der 3-Achs-Sim den erwarteten Wert an (± 0,01 mm), lässt Datensatz und #3032 unverändert, misst wie die Upstream-Routine, und Apply schreibt ihn in Interpreter und Parameterdatei; Abbruch, Fehler und fremde Programmeinheit ändern nichts. — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — cal-candidate; native: `native_run.py` — cal-apply; native: `native_run.py` — cal-old-routine; native: `native_run.py` — cal-abort; native: `native_run.py` — cal-error; native: `native_run.py` — cal-units
- **S3 (Ablehnung):** Ein Lauf, der abgebrochen wird, mit einem Fehler endet, nicht startet, kein Ergebnis meldet oder dessen Verbindung wechselt, liefert keinen Kandidaten; eine späte oder doppelte Meldung wird nie zu einem. — gilt für: alle
  - Beleg: gateway: `test_cal_gateway.py` — test_abort_in_the_retract_gives_no_candidate; gateway: `test_cal_runs.py` — test_run_a_s_late_message_never_becomes_run_b_s; gateway: `test_cal_runs.py` — test_a_link_change_in_the_run_is_not_offered; browser: `probe-calibration.spec.ts` — an aborted run offers nothing: its reason, no buttons
- **S4 (Ablehnung):** Apply, Discard und Reset brauchen Arm; ohne Arm sind sie inaktiv und nennen den Grund beim Antippen. Die Schreibung prüft Arm, Verbindung, Schalter, Revision und Link am Commit. — gilt für: alle
  - Beleg: browser: `probe-calibration.spec.ts` — disarmed: Apply, Discard, Reset and the fields are closed and say why on a press — no bar, nothing sent; gateway: `test_cal_gateway.py` — test_the_commit_admits_arm_switch_revision_and_link_at_the_write
- **S5 (Wirkung):** Apply speichert den Wert und schreibt ihn danach in den Controller; jeder Ausgang der zweiten Stufe ist benannt, nie wird ein unbewiesen unveränderter Maschinenwert gezeigt. Zwei Clients treffen genau eine Entscheidung. — gilt für: alle
  - Beleg: gateway: `test_cal_gateway.py` — test_apply_stores_then_writes; gateway: `test_cal_gateway.py` — test_stored_then_the_write_times_out_is_unknown; gateway: `test_cal_gateway.py` — test_a_cancel_waits_for_the_write_and_claims_nothing; gateway: `test_cal_gateway.py` — test_two_clients_exactly_one_decision; browser: `probe-calibration.spec.ts` — a second client's decision shows here, and this page's late press answers with it
- **S6 (Daten):** #3032 hat einen Schreiber, das Gateway: kein Auftrag der Seite trägt ihn, ein Antastauftrag bekommt den aktiven Wert aus dem Datensatz, ohne gültigen Wert wird er benannt abgelehnt. — gilt für: alle
  - Beleg: gateway: `test_cal_gateway.py` — test_a_probing_job_gets_the_active_value_from_the_gateway; gateway: `test_cal_gateway.py` — test_no_offset_is_refused_by_name; gateway: `test_feature_switches.py` — test_an_offset_from_the_page_is_refused_for_every_purpose; browser: `probe-calibration.spec.ts` — the page never sends or keeps the offset: a parameter save and a probe carry no 3032
- **S7 (Ablehnung):** Antast-, Kalibrier- und Scan-Aufträge verlangen die Programmeinheit des Formulars; sonst werden sie vor jeder Wirkung benannt abgelehnt, nie umgerechnet. — gilt für: alle
  - Beleg: gateway: `test_cal_gateway.py` — test_g20_under_a_metric_form_is_refused_before_any_write; gateway: `test_cal_gateway.py` — test_a_switch_to_g20_between_the_admission_and_the_call_is_seen
- **S8 (Daten):** Der aktive Offset gehört zur INI seiner Verbindung: Apply, Reset und die einmalige Übernahme des alten Formularwerts speichern genau unter ihr und nur, solange die Verbindung steht, sonst gar nicht. Bis zur Übernahme lässt keine Speicherung der Probe-Werte den gespeicherten Altwert fallen, und der eines Clients wird nie zur Quelle. — gilt für: alle
  - Beleg: gateway: `test_cal_gateway.py` — test_reset_whose_link_went_before_the_commit_stores_nothing; gateway: `test_cal_gateway.py` — test_apply_keeps_its_link_check_and_its_key; gateway: `test_cal_gateway.py` — test_a_migration_whose_link_went_migrates_no_ini_and_is_tried_again; gateway: `test_cal_gateway.py` — test_the_stored_value_survives_the_save_on_every_way; gateway: `test_cal_gateway.py` — test_a_failed_migration_s_waiting_time_is_open_to_saves
- **S9 (Daten):** Kalibrieren misst nur: der Auftrag trägt immer #3030 = 1 und #3031 = 0, auch mit gespeichertem Auto Zero. — gilt für: alle
  - Beleg: unit: `probeJob.test.ts` — Auto Zero and Set Rotation go out only where they act

### Fläche abtasten (Surface-Scan)

- **S1 (Daten):** Der Surface-Scan sendet auf ein Halten EINEN Auftrag surface_scan_run mit genau den Werten seines Zwecks aus dem Panel (ein vom Server gehaltener Wert kommt an). — gilt für: alle
  - Beleg: browser: `probe-click.spec.ts` — Surface: a held Start Scan sends the surface_scan_run job with the panel's numbers
- **S1b (Daten):** Die geführte Ansicht tastet die Ecke mit Outsides Routine und Auto Zero nur für diesen Auftrag (#3030 = 0, #3031 = 0); der gespeicherte Schalter bleibt, wie er ist, und ohne Taster in der Spindel sind die Knöpfe zu. — gilt für: alle
  - Beleg: browser: `surface-guide.spec.ts` — Zero: the corner is probed with Auto Zero for this job alone — and only with the probe in the spindle
- **S1c (Daten):** Der gezogene Rahmen speichert einmal beim Loslassen und schickt seine Werte in einem set_params; ein abgebrochener Druck ändert nichts. — gilt für: alle
  - Beleg: browser: `surface-guide.spec.ts` — Grid: a dragged corner is saved once at the release; a cancelled press changes nothing
- **S2 (Wirkung):** Auf echtem LinuxCNC tastet der Scan das Raster ab und liefert die Punkte für die Kompensation: 5 × 5 Punkte auf dem gewölbten Werkstück der 3-Achs-Sim in der Schlangenfolge, jeder auf der Fläche ± 0,005 mm; danach lädt die Kompensation die neue Karte. — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — surface-scan; native: `native_run.py` — surface-scan.counter-node+1; native: `native_run.py` — surface-scan.counter-xy-swapped; native: `native_run.py` — surface-scan.map
- **S2b (Wirkung):** Auf echtem LinuxCNC startet der Scan seinen ganzen Auftrag aus dem Panel über den Handler surface_scan_run: der Handler liefert die Werte samt #3116 = 0 einmal (aus dem Trace des Gateways), die Werte stehen danach im Interpreter; der ausgeschaltete Schalter lehnt den Auftrag ab und ändert nichts. — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — surface-scan.job; native: `native_run.py` — surface-scan.feature-off; browser: `probe-click.spec.ts` — ${key}: the job the button sends is the native stage's whole job (je: surface_scan)

### Flächenkompensation ein/aus und Interpolation umschalten

- **S1 (Unbekannt):** „AN“ erscheint nur aus einem gelesenen Pin; ein unbekannter Wert erscheint als unbekannt, nie als AUS. — gilt für: alle
  - Beleg: browser: `compensation.spec.ts` — unread pins are never OFF or Cubic: the state reads —, no method is checked, the switch is not on; browser: `compensation.spec.ts` — the reported state: ON with its method checked, OFF once the status says so
- **S2 (Unbekannt):** Die angezeigte Interpolation ist die, die der Status meldet; eine unbekannte erscheint nie als Cubic. — gilt für: alle
  - Beleg: browser: `compensation.spec.ts` — unread pins are never OFF or Cubic: the state reads —, no method is checked, the switch is not on; browser: `compensation.spec.ts` — a chosen method is sent once and pending; the reported one stays checked, 'Not confirmed' after 5 s
- **S3 (Ablehnung):** Ein Umschalten, das HAL nicht zustellt, antwortet nicht ok; ein fehlender Wert schickt nichts (kein stilles AUS, kein stilles Cubic). — gilt für: alle
  - Beleg: gateway: `test_compensation.py` — test_nothing_written_is_not_sent; gateway: `test_compensation.py` — test_an_unclear_send_is_never_ok; gateway: `test_compensation.py` — test_a_missing_value_sends_nothing
- **S3b (Ablehnung):** Solange ein EIN unterwegs ist, startet weder Programm noch Vermessen noch Nullpunkt; antwortet die Kompensation nicht, bietet die Oberfläche das Ausschalten an, und das geht immer. — gilt für: alle
  - Beleg: gateway: `test_comp_ask.py` — test_the_gates_while_an_on_is_on_its_way; gateway: `test_admission_fields.py` — test_no_measurement_while_an_on_is_on_its_way; gateway: `test_compensation.py` — test_no_on_goes_out_on_top_of_one_on_its_way; browser: `compensation.spec.ts` — a switch that is not answered: the note offers Off, whatever the pin says
- **S4 (Wirkung):** Auf echtem LinuxCNC wirkt AN/AUS, und die drei Methoden unterscheiden sich an bekannten Punkten einer nicht ebenen Fläche: am Prüfpunkt trägt jede ihren Referenzwert aus den aufgezeichneten Punkten (± 0,002 mm), AN hält die Spitze 12 mm über dem Werkstück, AUS lässt den Offset ablaufen; nach einer XY-Verfahrt erreicht die eingeschwungene Kompensation den neuen Kartenwert. — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — comp-nearest; native: `native_run.py` — comp-nearest.counter-linear; native: `native_run.py` — comp-linear; native: `native_run.py` — comp-linear.counter-cubic; native: `native_run.py` — comp-cubic; native: `native_run.py` — comp-cubic.counter-nearest; native: `native_run.py` — comp-on-off; native: `native_run.py` — comp-on-off.counter-gap+0.05; native: `native_run.py` — comp-after-xy; native: `native_run.py` — comp-after-xy.counter-frozen

### Frage der Flächenkompensation: vor und nach dem Vermessen eines Werkzeugs, am Programmende und nach einem Abbruch

- **S1 (Wirkung):** Vor dem Vermessen hält das Programm und fragt; die Antwort schaltet aus, wartet, bis die Maschine es zeigt, und fährt erst dann weiter. Zeigt sie es nicht, bleibt das Programm stehen. — gilt für: alle
  - Beleg: browser: `compensation.spec.ts` — a tool to measure: the question names the tool and Z's way, one press answers once; gateway: `test_comp_ask.py` — test_each_answer_switches_first_and_goes_on_after; gateway: `test_comp_ask.py` — test_not_seen_on_the_machine_is_not_gone_on_with; gateway: `test_comp_ask.py` — test_a_pin_down_with_an_offset_left_is_not_off
- **S2 (Ablehnung):** Solange die Frage offen ist, fahren Resume und Einzelschritt nicht an ihr vorbei; eine Antwort gilt nur der offenen Frage. — gilt für: alle
  - Beleg: gateway: `test_comp_ask.py` — test_a_plain_resume_and_a_step_wait_for_the_answer; gateway: `test_comp_ask.py` — test_only_the_open_question_and_only_its_answers; gateway: `test_comp_ask.py` — test_a_question_that_ends_while_the_switch_is_awaited_resumes_nothing
- **S3 (Wirkung):** Nach dem Vermessen: wieder ein oder ohne weiter; eine Ablehnung steht im Fenster. — gilt für: alle
  - Beleg: browser: `compensation.spec.ts` — measured: on again or go on without; a refusal stands in the window; gateway: `test_comp_ask.py` — test_an_offset_still_moving_is_not_on; gateway: `test_comp_ask.py` — test_another_map_comes_not_back_on
- **S3b (Ablehnung):** Am zweiten Halt geht es nur mit der Antwort auf genau diesen Halt weiter: ein fremdes Resume oder ein neu gestartetes Gateway bricht das Programm dort ab, statt ohne Korrektur zu fräsen. — gilt für: alle
  - Beleg: gateway: `test_tool_touch_off_paths.py` — test_past_the_second_stop_only_with_its_own_answer; gateway: `test_comp_ask.py` — test_no_word_for_the_routine_is_no_going_on
- **S4 (Abbruch):** Endet oder bricht ein Programm mit eingeschalteter Kompensation ab, fragt ein Fenster einmal: ausschalten oder eingeschaltet lassen; ohne Arm erscheint es nicht. — gilt für: alle
  - Beleg: browser: `compensation.spec.ts` — after the program: off or keep, only where armed; the window goes with the question; gateway: `test_comp_ask.py` — test_the_end_asks_once_after_a_program_with_the_compensation_on; gateway: `test_comp_ask.py` — test_an_abort_at_the_first_halt_ends_in_the_question_at_the_end; gateway: `test_comp_ask.py` — test_the_end_switches_off_or_keeps
- **S5 (Abbruch):** Bricht es zwischen dem Ausschalten und dem Ende der Messung ab, fragt ein Fenster einmal, ob die Kompensation wieder an soll; still ausgeschaltet bleibt sie nicht. — gilt für: alle
  - Beleg: browser: `compensation.spec.ts` — stopped during a measurement: on again or left off, by a tap; gateway: `test_comp_ask.py` — test_stopped_during_the_measurement_it_is_asked_back; gateway: `test_comp_ask.py` — test_asked_back_it_comes_on_like_by_the_switch_or_stays_off

## Makros

| Funktion | Bedienort | Atome | Aussagen | Belegt | Offen |
|---|---|---|---|---|---|
| **Makros verwalten: anlegen, bearbeiten, umbenennen, löschen, importieren, herunterladen** `F-MACROFILES` | Tab „Macros“ | 33 | 3 | 3 | 0 |
| **Makro starten (Tab, Leiste, Parameter-Dialog)** `F-MACRORUN` | Dialog, Makro-Leiste, Tab „Macros“ | 6 | 2 | 2 | 0 |
| **Makro-Leiste einrichten** `F-MACROBAR` | Tab „Macros“ | 7 | 0 | 0 | Aussagen noch nicht formuliert |

### Makros verwalten: anlegen, bearbeiten, umbenennen, löschen, importieren, herunterladen

- **S1 (Ablehnung):** Speichern ist an die gelesene Revision gebunden; ein Konflikt oder eine Ablehnung zeigt ihren Grund, der Entwurf bleibt. — gilt für: alle
  - Beleg: browser: `macros.spec.ts` — Save's refusal: a conflict rebases Keep editing on the gateway's revision
- **S2 (Wirkung):** Nach einer gelungenen Umbenennung zieht die Oberfläche den Platz auf der Leiste nach (gegen den Ordner-Mock). — gilt für: alle
  - Beleg: browser: `macros.spec.ts` — a rename moves the file and its place on the bar
- **S3 (Wirkung):** Im Gateway ist eine Umbenennung ein Schritt: neue Datei und alte weg, oder nichts. — gilt für: alle
  - Beleg: gateway: `test_macros_gateway.py` — test_a_rename_is_one_step_bound_to_the_old_revision; gateway: `test_macros_gateway.py` — test_a_rename_whose_old_name_cannot_leave_renames_nothing; gateway: `test_macros_gateway.py` — test_a_cancelled_rename_keeps_a_second_writer_out_until_it_ended

### Makro starten (Tab, Leiste, Parameter-Dialog)

- **S1 (Bedienbarkeit):** Ein Makro auf der Leiste läuft auf ein Halten, gebunden an seine Revision; ein ungespeicherter Entwurf sperrt genau dieses Makro. — gilt für: alle
  - Beleg: browser: `macros.spec.ts` — the Macros tab lists the folder; a file put on the bar runs on a hold bound to its revision; browser: `macros.spec.ts` — an unsaved draft blocks the run of THAT macro on the bar and in the tab; Save restores it at the new revision
- **S2 (Daten):** Ein Makro mit Parametern öffnet seinen Dialog mit den Feldern des Kopfs; Ausführen ist ein Halten und sendet Zahlen. — gilt für: alle
  - Beleg: browser: `macros.spec.ts` — a macro file with parameters opens its dialog with the header's fields; Execute holds and sends numbers

## 3D-Ansicht, Simulation, Kamera

| Funktion | Bedienort | Atome | Aussagen | Belegt | Offen |
|---|---|---|---|---|---|
| **Simulation: Zeitleiste, Abspielen, Kollisions- und Grenzprüfung, Sim-Tab** `F-SIM` | 3D-Ansicht › Zeitleiste, Tab „Sim“ | 15 | 2 | 2 | 0 |
| **3D-Ansicht bedienen: Ansichten, Würfel, Spur löschen, Hinweise** `F-VIEW` | 3D-Ansicht, 3D-Ansicht › Würfel | 7 | 1 | 1 | 0 |
| **3D-Ansicht einstellen: Ebenen, Farben, Projektion, Verfolgung, HUD** `F-VIEWSET` | Einstellungen | 31 | 0 | 0 | Aussagen noch nicht formuliert |
| **Kamerabild (Bild im Bild) und Überlagerung** `F-CAMERA` | 3D-Ansicht, 3D-Ansicht › Kamerabild, Einstellungen | 31 | 0 | 0 | Aussagen noch nicht formuliert |

### Simulation: Zeitleiste, Abspielen, Kollisions- und Grenzprüfung, Sim-Tab

- **S1 (Daten):** Ein in dieser Sitzung nie geladenes Werkzeug zeigt die Simulation als Zylinder der Tabelle, und genau diesen Körper prüft die Kollisionsprüfung — keine Bibliotheksform wird gezeigt, bevor sie geprüft wird. — gilt für: alle
  - Beleg: browser: `tool-shape-sim.viewer.spec.ts` — a tool never loaded: today's cylinder is drawn and is what the check poses
- **S2 (Unbekannt):** Meldet sich ein Helfer der Kollisionsprüfung nach dem Start nicht, gilt er nach 30 s als ausgefallen und die Prüfung rechnet ohne Helfer weiter; sie bleibt nicht stehen. — gilt für: alle
  - Beleg: unit: `viewer/collisionWorkerTransport.test.ts` — a shard that never says a word fails once its time is up — one that came alive never does

### 3D-Ansicht bedienen: Ansichten, Würfel, Spur löschen, Hinweise

- **S1 (Wirkung):** Ist die eigene Länge des Werkzeugs in der Spindel nicht wirksam, steht eine Warnung im HUD, ihr Wortlaut nach Zustand: G49 nennt die Spindelnase, keine Korrektur nennt die fehlende Korrektur, eine andere Korrektur nennt beide Werte; unbekannt, wirksam oder ohne Werkzeug keine Zeile (Plan Speeds S3). — gilt für: alle
  - Beleg: unit: `viewer/toolOffsetState.test.ts` — G49 with T8 in the spindle names G49 and the spindle nose; unit: `viewer/toolOffsetState.test.ts` — no offset in effect without a reported G49 names the missing offset, never G49; unit: `viewer/toolOffsetState.test.ts` — another offset in effect names both numbers and never the spindle nose; unit: `viewer/toolOffsetState.test.ts` — applied, unknown and no tool: no line

## Oberfläche, Einstellungen, Meldungen

| Funktion | Bedienort | Atome | Aussagen | Belegt | Offen |
|---|---|---|---|---|---|
| **Einstellungen öffnen, speichern, verwerfen, zurücksetzen** `F-SETTINGS` | Dialog, Einstellungen, Kopfzeile | 30 | 5 | 5 | 0 |
| **Geräteliste: dieses Gerät speichern und benennen, Simulation schalten, andere Geräte verwalten** `F-DEVICES` | Einstellungen › Geräte | 20 | 4 | 4 | 0 |
| **Funktionen abschalten (Antasten, Toolsetter, Surface-Map, Kamera, Makros, Gamepad)** `F-FEATURES` | Einstellungen | 8 | 4 | 4 | 0 |
| **Darstellung: Farbschema, Vollbild, Bildschirm wach halten** `F-DISPLAY` | Einstellungen, Kopfzeile | 13 | 0 | 0 | Aussagen noch nicht formuliert |
| **Meldungen: Nachrichtenzentrale, Filter, Kopieren, Löschen** `F-MESSAGES` | Banner, Dialog, Kopfzeile, Meldungen | 15 | 0 | 0 | Aussagen noch nicht formuliert |
| **Navigation: Tabs und Seitenleiste** `F-TABS` | Tabs | 4 | 0 | 0 | Aussagen noch nicht formuliert |
| **Diagnose: HAL-Anzeige, Timing, Telemetrie** `F-DIAG` | Banner, Einstellungen › Debug, Einstellungen › HAL | 26 | 0 | 0 | Aussagen noch nicht formuliert |

### Einstellungen öffnen, speichern, verwerfen, zurücksetzen

- **S1 (Ablehnung):** Eine Maschinen-Sektion speichert nur ein freigegebener Schreiber (403 sonst); die Sektionen des eigenen Geräts brauchen kein Arm. — gilt für: alle
  - Beleg: gateway: `test_button_gates_b.py` — test_a_protected_section_needs_an_armed_writer; gateway: `test_button_gates_b.py` — test_a_device_section_goes_to_the_tokens_device_without_arm
- **S2 (Daten):** Eine Einstellung, die erst gespeichert wirkt, wird Feld für Feld gespeichert, auf genau dem aktuellen Stand der Sektion: hat ein anderer Client dasselbe Feld inzwischen geändert, gilt seines und die Anzeige sagt es; die Änderung eines anderen Feldes bleibt. — gilt für: alle
  - Beleg: gateway: `test_store_rule.py` — test_every_sequence; browser: `settings-save.spec.ts` — two pages: a change made meanwhile elsewhere is never overwritten, another field's stays
- **S3 (Ablehnung):** Von selbst wird keine Änderung wiederholt: abgelehnt, überholt, durch Disarm gesperrt oder ohne Antwort geblieben, geht sie erst mit einer neuen Eingabe hinaus. — gilt für: alle
  - Beleg: browser: `settings-save.spec.ts` — disarmed and armed again while a change waits: it does not go out by itself; browser: `settings-save.spec.ts` — the hidden page's save without an answer: asked after, said, never repeated; a refusal says its reason
- **S4 (Wirkung):** Eine Änderung, die beim Verlassen der Seite noch wartet, wird gespeichert und steht nach dem nächsten Öffnen da. — gilt für: alle
  - Beleg: browser: `settings-save.spec.ts` — a page left with a change in its 300 ms: the change is there when the page is opened again
- **S5 (Bedienbarkeit):** Jedes Bedienelement einer Maschinen-Sektion sagt mit einem Balken, ob der Server den gezeigten Wert hält: noch nicht (gelb) oder abgelehnt (rot); nichts verschiebt sich dafür. — gilt für: alle
  - Beleg: browser: `field-states.spec.ts` — ${name}: every control's bar — changed, refused, held — moves nothing and is whole (je: desktop, touch landscape, touch portrait at 150 %)

### Geräteliste: dieses Gerät speichern und benennen, Simulation schalten, andere Geräte verwalten

- **S1 (Ablehnung):** Ein verbundenes Gerät wird nie gelöscht; ein anderes Gerät ändert nur ein freigegebener Schreiber, das eigene braucht kein Arm. — gilt für: alle
  - Beleg: gateway: `test_button_gates_b.py` — test_a_connected_device_is_never_deleted; gateway: `test_button_gates_b.py` — test_another_device_needs_an_armed_writer; gateway: `test_device_profiles.py` — test_a_connected_device_is_never_deleted_and_an_offline_one_only_armed; browser: `devices.spec.ts` — another device: its simulation, rename and reset need arm — a connected one's too; a connected one is never deleted
- **S2 (Wirkung):** Eine Verbindung wird mit ihrem ersten hello an ihr Gerät gebunden; ihre ersten Einstellungen sind die ihres Geräts, eine Geräteänderung erreicht nur dieses Gerät. — gilt für: alle
  - Beleg: gateway: `test_device_profiles.py` — test_no_settings_before_the_hello_then_the_own_devices; gateway: `test_device_profiles.py` — test_a_devices_change_reaches_only_its_own_connections; gateway: `test_device_profiles.py` — test_a_later_hello_never_swaps_the_binding
- **S3 (Wirkung):** Kein Profil von selbst (M8): ein Browser, den das Gateway nicht kennt, ist ungespeichert, läuft auf den Vorgaben und speichert keine Geräte-Einstellung; erst „Gerät speichern“ legt sein Profil an (Vorgaben, jede Geräte-Sektion vorhanden, Simulation aus) und bindet alle Tabs dieses Browsers; ein gespeichertes Gerät behält seine bestätigten Einstellungen. — gilt für: alle
  - Beleg: gateway: `test_settings_store.py` — test_an_unknown_token_makes_no_profile_and_writes_nothing; gateway: `test_settings_store.py` — test_a_saved_device_starts_from_the_template_simulation_off_named; gateway: `test_settings_store.py` — test_the_save_materialises_every_missing_device_section_as_empty; gateway: `test_settings_store.py` — test_a_saved_device_keeps_its_profile_and_values; gateway: `test_device_profiles.py` — test_an_unknown_token_is_an_unsaved_device_and_saves_no_device_section; gateway: `test_device_profiles.py` — test_save_device_binds_this_tab_and_every_tab_of_the_browser; unit: `deviceState.test.ts` — unbound before any answer, unsaved when the gateway says so, saved when bound; browser: `devices.spec.ts` — unsaved: every device setting is greyed with its reason; Save device opens them; browser: `devices.spec.ts` — a second tab of the browser is bound by the save — without a reload
- **S4 (Daten):** Die einmalige Übernahme alter Browser-Einstellungen beim Laden übernimmt eine Sektion erst, wenn der Server sie angenommen hat; ein Gerät ohne Profil überträgt keine Geräte-Sektion und behält sie lokal. — gilt für: alle
  - Beleg: unit: `settingsMigration.test.ts` — a device without a profile uploads no device section and keeps it locally; unit: `settingsMigration.test.ts` — a refused upload adopts nothing and keeps the value for the next load; unit: `settingsMigration.test.ts` — a saved device whose profile holds the section (`{}` too) uploads nothing and drops the stale copy; browser: `devices.spec.ts` — bootstrap: an unsaved device uploads no device section and keeps it; after Save device and a reload nothing is uploaded; browser: `devices.spec.ts` — bootstrap: a refused PUT adopts nothing and keeps the value

### Funktionen abschalten (Antasten, Toolsetter, Surface-Map, Kamera, Makros, Gamepad)

- **S1 (Ablehnung):** Ein ausgeschalteter Schalter lehnt die Aufträge und Routen seiner Funktion ab, beim Dispatch und bei jedem Schreiben; der benachbarte Weg bleibt erlaubt (Probing aus: Toolsetter und Surface laufen; Toolsetter aus: normaler Werkzeugwechsel; Makros aus: MDI; Gamepad aus: Bildschirm-Jog und die Stopps des Pads). — gilt für: alle
  - Beleg: gateway: `test_feature_switches.py` — test_probing_off_refuses_its_routines_and_parameters_only; gateway: `test_feature_switches.py` — test_surface_off_refuses_the_scan_and_switching_compensation_on; gateway: `test_feature_switches.py` — test_toolsetter_off_refuses_m600_jobs_the_normal_tool_change_stays; gateway: `test_feature_switches.py` — test_macros_off_refuses_the_run_and_the_writes_mdi_stays; gateway: `test_feature_switches.py` — test_gamepad_off_refuses_what_the_gamepad_starts_never_its_stops; gateway: `test_feature_switches.py` — test_a_switch_turned_off_meanwhile_stops_the_job_at_its_write; gateway: `test_feature_switches.py` — test_an_open_stream_ends_when_the_camera_goes_off
- **S2 (Ablehnung):** Umschalten nur armed, bei bekannt ruhendem Interpreter, ohne laufenden Befehl oder Jog und bei stehender Maschine; Surface-Map aus nur mit bekannt ausgeschalteter Kompensation; Toolsetter aus und Werkzeugwechsel M600 ist in keiner Reihenfolge speicherbar; kein Schalter sendet einen Maschinenbefehl. — gilt für: alle
  - Beleg: gateway: `test_feature_switches.py` — test_an_armed_writer_on_a_standing_idle_machine_switches; gateway: `test_feature_switches.py` — test_not_armed_refused; gateway: `test_feature_switches.py` — test_a_moving_machine_refused; gateway: `test_feature_switches.py` — test_a_command_in_flight_refused; gateway: `test_feature_switches.py` — test_surface_off_needs_the_compensation_known_off; gateway: `test_feature_switches.py` — test_toolsetter_off_with_m600_is_no_state_either_way
- **S3 (Daten):** Ein Satz außerhalb seines Zwecks (probe, surface, toolsetter) wird ganz abgelehnt, bevor etwas geschrieben ist; die Werkzeugmessung nimmt die Werte der Sektion, die der Server hält. — gilt für: alle
  - Beleg: gateway: `test_feature_switches.py` — test_a_set_outside_its_purpose_is_refused_whole; gateway: `test_feature_switches.py` — test_measuring_takes_the_servers_toolsetter_section
- **S4 (Bedienbarkeit):** Eine ausgeschaltete Funktion verschwindet aus der Oberfläche, schon ab dem ersten Bild; der Tab in Benutzung bleibt mit Hinweis, bis man ihn verlässt; das Gamepad wird aus nicht gelesen und wirkt nach dem Einschalten erst nach einer Ruhelage. — gilt für: alle
  - Beleg: browser: `feature-switches.spec.ts` — a first start with functions off never shows them: no Probing, no Macros, no macro bar, no Measure; browser: `feature-switches.spec.ts` — the tab in use stays with a note until it is left; browser: `feature-switches.spec.ts` — gamepad: its commands say so; off, the pad is not read; on again, a held button acts only after a release

## Tastatur, Gamepad, Eingabehilfen

| Funktion | Bedienort | Atome | Aussagen | Belegt | Offen |
|---|---|---|---|---|---|
| **Tastatur-Bedienung und Tastenbelegung** `F-KEYBOARD` | Einstellungen, Einstellungen › Tastatur | 37 | 3 | 3 | 0 |
| **Gamepad-Bedienung, Belegung und Einrichtungs-Assistent** `F-GAMEPAD` | Einstellungen, Einstellungen › Gamepad | 48 | 3 | 3 | 0 |
| **Eingabehilfen: Zahlen- und Text-Tastatur am Bildschirm** `F-INPUTHELP` | Tastatur-Symbol am Feld, Texttastatur, Zahlentastatur | 52 | 0 | 0 | Aussagen noch nicht formuliert |

### Tastatur-Bedienung und Tastenbelegung

- **S1 (Bedienbarkeit):** Die Leertaste startet auf der freien Seite das Programm (Cycle Start); aus einem fokussierten Bedienelement, einem offenen Editor oder durch die Fokus-Rückgabe der Zahlentastatur nie. — gilt für: alle
  - Beleg: browser: `keyboard-guards.spec.ts` — positive control: Space on the bare page sends cycle_start; browser: `touchoff.spec.ts` — Space on a focused control never reaches the Cycle Start shortcut; browser: `keyboard-guards.spec.ts` — editor open: Space never starts the program; browser: `keyboard-guards.spec.ts` — keypad OK: Space through the whole focus return never starts the program; Escape still E-Stops
- **S2 (Ablehnung):** Hinter einem Dialog geht nur Escape (E-Stop) durch; Space, Enter und Backspace erreichen die Maschine nicht. — gilt für: alle
  - Beleg: browser: `keyboard-guards.spec.ts` — settings dialog and key capture: only Escape passes, and it cancels the capture; browser: `keyboard-guards.spec.ts` — tool dialog, messages and reference dialogs block Space/Enter/Backspace
- **S3 (Daten):** Eine belegte Jog-Taste sendet jog_cont für ihre Achse (ihre Stelle in der Achsliste) in ihre Richtung und beim Loslassen jog_stop derselben Achse; die Taste einer fehlenden Achse sendet nichts (die Wirkung am Task: F-JOG S5). — gilt für: alle
  - Beleg: browser: `keyboard-guards.spec.ts` — every bound jog key jogs its own axis in its direction and stops it on release; a key of an absent axis sends nothing

### Gamepad-Bedienung, Belegung und Einrichtungs-Assistent

- **S1 (Abbruch):** Ein Gamepad-Jog stoppt beim Loslassen mit seinem eigenen Stopp — auch wenn Schritt oder Z-Umschalter sich während des Haltens ändern; ein Schritt-Jog sendet keinen Stopp. — gilt für: alle
  - Beleg: unit: `useGamepad.test.ts` — a continuous D-pad jog stops on release, the stick at rest does not stop it; unit: `useGamepad.test.ts` — a step changed mid-hold still stops the continuous jog on release; unit: `useGamepad.test.ts` — a Z jog whose modifier is let go first stops Z, not Y; unit: `useGamepad.test.ts` — a step jog sends no stop at its release
- **S2 (Ablehnung):** Vor dem Referenzieren startet eine gesperrte Achse weder vom D-Pad noch vom Stick etwas; eine offene joggt. — gilt für: alle
  - Beleg: unit: `useGamepad.test.ts` — an axis closed before homing starts nothing from the D-pad or the stick; an open one jogs
- **S3 (Daten):** Eine belegte Gamepad-Taste löst genau ihre Aktion aus (Start, Pause, Fortsetzen, Abort, E-Stop, Spindel-Stopp, Kühlmittel, Home All) über dieselbe Zulassung wie der Knopf. — gilt für: alle
  - Beleg: unit: `useGamepad.test.ts` — $action ($want.cmd): exactly its command under its control's gate; closed, nothing (je: start, pause, resume, abort, spindle_stop, flood_toggle, mist_toggle, home_all); unit: `useGamepad.test.ts` — E-Stop goes out with every gate closed, and with the buttons switched off

## Systemverträge (gemeinsame Mechanismen)

| Funktion | Bedienort | Atome | Aussagen | Belegt | Offen |
|---|---|---|---|---|---|
| **Bedienelemente: Katalog, Freigaben, Erklärung am Element, Dialoge, Hilfe** `SYS-CONTROLS` | Auswahlgruppen, Detailkarte, Menü „More“, jeder Dialog, jedes Bedienelement, „?“-Hilfe | 226 | 0 | 0 | Aussagen noch nicht formuliert |
| **Verbindung: Anmeldung, Herzschlag, Wiederverbindung, Auslieferung** `SYS-CONN` | — | 26 | 5 | 5 | 0 |
| **Statusübertragung (Rahmen und gemeinsame Felder)** `SYS-STATUS` | — | 9 | 0 | 0 | Aussagen noch nicht formuliert |
| **Maschinenkonfiguration lesen: Achsen, Gelenke, Grenzen, Kinematik, Remaps, Profile** `SYS-CONFIG` | — | 32 | 0 | 0 | Aussagen noch nicht formuliert |

### Verbindung: Anmeldung, Herzschlag, Wiederverbindung, Auslieferung

- **S1 (Wirkung):** Mehrere Clients gleichzeitig: Während 4 bzw. 8 ungearmte Clients nach dem Laden eines großen Programms gleichzeitig die Vorschau holen, bleibt jeder Abstand der HAL-Herzschlagflanken nachweislich ≤ 250 ms (die Hälfte des 0,5-s-Budgets, aus den Perioden des Servo-Threads), ohne Trip. — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — clients-4; native: `native_run.py` — clients-8
- **S2 (Abbruch):** Trennt sich ein Client, bricht das Gateway die Bearbeitung seines laufenden Befehls ab (ein angefangenes Schreiben endet zuerst; einen schon zugestellten CNC-Befehl nimmt das nicht zurück) und verwirft die wartenden. — gilt für: alle
  - Beleg: gateway: `test_ws_command_worker.py` — test_disconnect_cancels_inflight_and_traces_drops
- **S3 (Abbruch):** Beim Disarm durch Trennen oder Herzschlag-Ablauf stoppt der Helfer die gebuchten Jogs, ohne Moduswechsel; nichts sendet er nur für einen Jog, den LinuxCNC als beendet zeigt (Maschine aus, Programm in einem bekannten aktiven Zustand, das Gelenk referenziert) — ungelesen oder unbekannt geht der Stopp hinaus. — gilt für: alle
  - Beleg: gateway: `test_button_gates_e.py` — test_the_disarm_stop; gateway: `test_button_gates_e.py` — test_only_what_the_controller_shows_holds_a_stop_back; gateway: `test_button_gates_e.py` — test_a_controller_that_cannot_be_read_holds_no_stop_back
- **S4 (Abbruch):** Trennt sich ein gearmter Client oder läuft sein Herzschlag ab, läuft ein AUTO-Programm weiter, und ein zweiter Client bleibt verbunden — ab dem Ereignis des Gateways für genau diesen Client mindestens 2 s, ohne Trip. Fehlt der letzte Client oder der Gateway-Herzschlag, greift die HAL-Kette (F-ESTOP.S4). — gilt für: 3axis_xyz
  - Beleg: native: `native_run.py` — disconnect-close; native: `native_run.py` — disconnect-heartbeat
- **S5 (Ablehnung):** Ein Befehl, dessen Wert die Handlung bestimmt, wird ohne diesen Wert abgelehnt — fehlend, null, falscher Typ oder außerhalb des Bereichs —, vor jedem Schreiben und jeder Buchung; ein Stopp wird nie wegen seiner Nutzlast abgelehnt, sondern erweitert; ein Rahmen, den der Reader nicht lesen kann, wird beantwortet und der Socket liest weiter. — gilt für: alle
  - Beleg: gateway: `test_payload_contract.py` — test_every_required_field_fault_writes_nothing_and_books_nothing; gateway: `test_payload_contract.py` — test_the_old_defaults_act_no_more; gateway: `test_payload_contract.py` — test_a_malformed_jog_stop_stops_every_booked_jog_gatewayweit; gateway: `test_payload_contract.py` — test_each_malformed_frame_keeps_the_socket; gateway: `test_payload_scan.py` — test_the_gateway_holds_the_contract

## Abschaltbare Funktionen

Je Schalter (Einstellungen › Features) die Funktionen und was mit ihren Atomen geschieht: geschaltet = verschwindet aus der Oberfläche oder das Gateway lehnt ab; nach Inhalt = der Auftrag entscheidet (Zweck, nur Einschalten, Vormessung); bleibt lesbar / bleibt = Daten, Einstellungen, allgemeine NC-Wege; gemeinsam = mit einer anderen Funktion geteilt.

| Schalter | Funktion | Rollen | Hinweis |
|---|---|---|---|
| camera | Kamerabild (Bild im Bild) und Überlagerung `F-CAMERA` | geschaltet 16, bleibt lesbar 15 | — |
| gamepad | Gamepad-Bedienung, Belegung und Einrichtungs-Assistent `F-GAMEPAD` | geschaltet 40, bleibt lesbar 8 | — |
| macros | Makro-Leiste einrichten `F-MACROBAR` | geschaltet 5, bleibt lesbar 2 | — |
| macros | Makros verwalten: anlegen, bearbeiten, umbenennen, löschen, importieren, herunterladen `F-MACROFILES` | geschaltet 30, bleibt lesbar 3 | — |
| macros | Makro starten (Tab, Leiste, Parameter-Dialog) `F-MACRORUN` | geschaltet 6 | — |
| keiner (Ausnahme) | Antast-Auslösung simulieren (nur Sim) `F-SIMTRIP` | bleibt 3 | Diagnose des Taster-Eingangs, nur in Dev-Builds sichtbar, serverseitig nur Arm — benannte Ausnahme (R336), kein Schalter |
| probing | Geführte Ebene: Flächenpunkte messen und definieren (Backend) `F-PLANE-FACE` | geschaltet 4, bleibt lesbar 1 | — |
| probing | Geführte Ebene: lokal messen und Ergebnis übernehmen (Backend) `F-PLANE-LOCAL` | geschaltet 5, bleibt lesbar 1 | — |
| probing | Antasten: Kanten, Ecken, Bohrung, Zapfen, Winkel, Steg und Nut `F-PROBE` | geschaltet 39, nach Inhalt 1, bleibt lesbar 39, gemeinsam 9 | — |
| probing | Taster kalibrieren `F-PROBECAL` | geschaltet 19 | — |
| surfaceMap | Flächenkompensation ein/aus und Interpolation umschalten `F-COMP` | geschaltet 2, nach Inhalt 5, bleibt lesbar 9, bleibt 3 | Kompensation AUS ist immer zugelassen; EIN und die Methode gehören zum Schalter |
| surfaceMap | Frage der Flächenkompensation: vor und nach dem Vermessen eines Werkzeugs, am Programmende und nach einem Abbruch `F-COMPASK` | nach Inhalt 5, bleibt 3 | nur die Antwort EIN gehört zum Schalter; jede andere ist immer zugelassen |
| surfaceMap | Fläche abtasten (Surface-Scan) `F-SURFACE` | geschaltet 21, bleibt lesbar 2 | — |
| toolsetter | Werkzeuglänge messen (M600) und Werkzeug entladen `F-TOOLMEASURE` | geschaltet 6, bleibt lesbar 3, bleibt 3 | Unload bleibt: mit Toolsetter aus ist der Werkzeugwechsel M6 G43 (ein gespeichertes M600 verweigert das Ausschalten) |
| toolsetter | Toolsetter einrichten (Werkzeuglängen-Messung) `F-TOOLSETTER` | geschaltet 13, bleibt lesbar 23 | — |

## Nach Bedienort

Dieselben Funktionen, geordnet nach dem Ort, an dem man sie bedient.

| Bedienort | Funktionen |
|---|---|
| 3D-Ansicht | 3D-Ansicht bedienen: Ansichten, Würfel, Spur löschen, Hinweise `F-VIEW`<br>Kamerabild (Bild im Bild) und Überlagerung `F-CAMERA` |
| 3D-Ansicht › Kamerabild | Kamerabild (Bild im Bild) und Überlagerung `F-CAMERA` |
| 3D-Ansicht › Werkzeugdetails | Werkzeugtabelle ansehen, suchen, sortieren `F-TOOLTABLE` |
| 3D-Ansicht › Würfel | 3D-Ansicht bedienen: Ansichten, Würfel, Spur löschen, Hinweise `F-VIEW` |
| 3D-Ansicht › Zeitleiste | Simulation: Zeitleiste, Abspielen, Kollisions- und Grenzprüfung, Sim-Tab `F-SIM` |
| Auswahlgruppen | Bedienelemente: Katalog, Freigaben, Erklärung am Element, Dialoge, Hilfe `SYS-CONTROLS` |
| Banner | Sicherheits-Auslösung quittieren, Sicherheitskette `F-TRIP`<br>Abbrechen (Abort) `F-ABORT`<br>Referenzieren und Referenz aufheben `F-HOME`<br>Programm laden, neu laden, entladen `F-LOAD`<br>Meldungen: Nachrichtenzentrale, Filter, Kopieren, Löschen `F-MESSAGES`<br>Diagnose: HAL-Anzeige, Timing, Telemetrie `F-DIAG` |
| Detailkarte | Bedienelemente: Katalog, Freigaben, Erklärung am Element, Dialoge, Hilfe `SYS-CONTROLS` |
| Dialog | Herunterfahren `F-SHUTDOWN`<br>Werkzeugwechsel (M6) mit Bestätigung `F-TOOLCHANGE`<br>Flächenkompensation ein/aus und Interpolation umschalten `F-COMP`<br>Makro starten (Tab, Leiste, Parameter-Dialog) `F-MACRORUN`<br>Einstellungen öffnen, speichern, verwerfen, zurücksetzen `F-SETTINGS`<br>Meldungen: Nachrichtenzentrale, Filter, Kopieren, Löschen `F-MESSAGES` |
| Editor | Programm bearbeiten und speichern `F-EDIT` |
| Einstellungen | Freigeben (Arm) und Sperren `F-ARM`<br>Spindel von Hand: Rechts, Links, Stopp, Drehzahl `F-SPINDLE`<br>Start ab Zeile (mit Vormessung, sicherem Z, Spindel) `F-RFL`<br>Vorschau des Werkzeugwegs `F-PREVIEW`<br>Werkzeugwechsel (M6) mit Bestätigung `F-TOOLCHANGE`<br>3D-Ansicht einstellen: Ebenen, Farben, Projektion, Verfolgung, HUD `F-VIEWSET`<br>Kamerabild (Bild im Bild) und Überlagerung `F-CAMERA`<br>Einstellungen öffnen, speichern, verwerfen, zurücksetzen `F-SETTINGS`<br>Funktionen abschalten (Antasten, Toolsetter, Surface-Map, Kamera, Makros, Gamepad) `F-FEATURES`<br>Darstellung: Farbschema, Vollbild, Bildschirm wach halten `F-DISPLAY`<br>Tastatur-Bedienung und Tastenbelegung `F-KEYBOARD`<br>Gamepad-Bedienung, Belegung und Einrichtungs-Assistent `F-GAMEPAD` |
| Einstellungen › Debug | Diagnose: HAL-Anzeige, Timing, Telemetrie `F-DIAG` |
| Einstellungen › Gamepad | Gamepad-Bedienung, Belegung und Einrichtungs-Assistent `F-GAMEPAD` |
| Einstellungen › Geräte | Geräteliste: dieses Gerät speichern und benennen, Simulation schalten, andere Geräte verwalten `F-DEVICES` |
| Einstellungen › HAL | Diagnose: HAL-Anzeige, Timing, Telemetrie `F-DIAG` |
| Einstellungen › Probing | Antasten: Kanten, Ecken, Bohrung, Zapfen, Winkel, Steg und Nut `F-PROBE` |
| Einstellungen › Tastatur | Tastatur-Bedienung und Tastenbelegung `F-KEYBOARD` |
| Einstellungen › Toolsetter | Toolsetter einrichten (Werkzeuglängen-Messung) `F-TOOLSETTER`<br>Werkzeugwechselposition G30 lesen, übernehmen, speichern `F-G30` |
| G-Code-Referenz | G-Code ansehen, aktive Codes, Codewort-Referenz, Statistik `F-GCODEVIEW` |
| Kompensationsfrage (Werkzeugwechsel, Programmende, Abbruch) | Abbrechen (Abort) `F-ABORT`<br>Frage der Flächenkompensation: vor und nach dem Vermessen eines Werkzeugs, am Programmende und nach einem Abbruch `F-COMPASK` |
| Kopfzeile | Herunterfahren `F-SHUTDOWN`<br>G-Code ansehen, aktive Codes, Codewort-Referenz, Statistik `F-GCODEVIEW`<br>Einstellungen öffnen, speichern, verwerfen, zurücksetzen `F-SETTINGS`<br>Darstellung: Farbschema, Vollbild, Bildschirm wach halten `F-DISPLAY`<br>Meldungen: Nachrichtenzentrale, Filter, Kopieren, Löschen `F-MESSAGES` |
| Leiste › Jog | Betriebsart: Manuell, MDI, Automatik `F-MODE`<br>Tippbetrieb (Jog): Taste, Schritt, Geschwindigkeit, vor dem Referenzieren `F-JOG`<br>Kinematik-Modus umschalten: Machine, TCP, Plane `F-KINS` |
| Leiste › Setup | Referenzieren und Referenz aufheben `F-HOME`<br>Anfahren: G30, Maschinennull, Werkstücknull `F-GOTO`<br>Antippen (Touch-off) und Nullen je Achse `F-TOUCHOFF`<br>Nullpunkte: aktives System wählen (G54 …), Tabelle bearbeiten und löschen `F-WCS`<br>Geschwenkte Ebene (TWP): erfassen, aufheben, neu ausrichten `F-TWP`<br>Geführte Ebene: definieren, ausrichten, Fläche und Nullpunkt messen `F-PLANE-SETUP` |
| Leiste › Setup › Plane Setup | Geführte Ebene: definieren, ausrichten, Fläche und Nullpunkt messen `F-PLANE-SETUP` |
| Leiste › Setup › Plane Setup › Face / Zero | Geführte Ebene: definieren, ausrichten, Fläche und Nullpunkt messen `F-PLANE-SETUP` |
| Leiste › Setup › Plane Setup › Face / Zero › Bild | Geführte Ebene: definieren, ausrichten, Fläche und Nullpunkt messen `F-PLANE-SETUP` |
| Leiste › Sicherheit | Freigeben (Arm) und Sperren `F-ARM`<br>Not-Halt auslösen und zurücksetzen `F-ESTOP`<br>Maschine ein und aus `F-POWER`<br>G-Code ansehen, aktive Codes, Codewort-Referenz, Statistik `F-GCODEVIEW` |
| Leiste › Speeds | Tippbetrieb (Jog): Taste, Schritt, Geschwindigkeit, vor dem Referenzieren `F-JOG`<br>Overrides (Speeds): Vorschub, Eilgang, Spindel `F-OVERRIDE` |
| Leiste › Spindel | Spindel von Hand: Rechts, Links, Stopp, Drehzahl `F-SPINDLE`<br>Kühlmittel: Flood und Mist `F-COOLANT` |
| Makro-Leiste | Abbrechen (Abort) `F-ABORT`<br>Makro starten (Tab, Leiste, Parameter-Dialog) `F-MACRORUN` |
| Meldungen | Meldungen: Nachrichtenzentrale, Filter, Kopieren, Löschen `F-MESSAGES` |
| Menü „More“ | Bedienelemente: Katalog, Freigaben, Erklärung am Element, Dialoge, Hilfe `SYS-CONTROLS` |
| Startfrage (Start, Einzelschritt, Start ab Zeile) | Startfrage: Start vor fertiger Kollisionsprüfung bestätigen (Start, Einzelschritt, Start ab Zeile) `F-STARTASK` |
| Tab „MDI“ | MDI-Befehl senden, Verlauf `F-MDI` |
| Tab „Macros“ | Abbrechen (Abort) `F-ABORT`<br>Makros verwalten: anlegen, bearbeiten, umbenennen, löschen, importieren, herunterladen `F-MACROFILES`<br>Makro starten (Tab, Leiste, Parameter-Dialog) `F-MACRORUN`<br>Makro-Leiste einrichten `F-MACROBAR` |
| Tab „Offsets“ | Nullpunkte: aktives System wählen (G54 …), Tabelle bearbeiten und löschen `F-WCS` |
| Tab „Probing“ | Abbrechen (Abort) `F-ABORT`<br>Antast-Auslösung simulieren (nur Sim) `F-SIMTRIP`<br>Antasten: Kanten, Ecken, Bohrung, Zapfen, Winkel, Steg und Nut `F-PROBE`<br>Taster kalibrieren `F-PROBECAL`<br>Fläche abtasten (Surface-Scan) `F-SURFACE`<br>Flächenkompensation ein/aus und Interpolation umschalten `F-COMP` |
| Tab „Probing“ › Surface | Werkzeuglänge messen (M600) und Werkzeug entladen `F-TOOLMEASURE`<br>Antasten: Kanten, Ecken, Bohrung, Zapfen, Winkel, Steg und Nut `F-PROBE`<br>Fläche abtasten (Surface-Scan) `F-SURFACE`<br>Flächenkompensation ein/aus und Interpolation umschalten `F-COMP` |
| Tab „Program“ | Abbrechen (Abort) `F-ABORT`<br>Programm laden, neu laden, entladen `F-LOAD`<br>Programm hochladen (mit Umbenennen oder Ersetzen) `F-UPLOAD`<br>Programm bearbeiten und speichern `F-EDIT`<br>Programm herunterladen `F-PROGDOWNLOAD`<br>Programm starten, pausieren, fortsetzen, Einzelschritt `F-RUN`<br>Start ab Zeile (mit Vormessung, sicherem Z, Spindel) `F-RFL`<br>Satz ausblenden und optionaler Halt `F-OPTSTOP`<br>G-Code ansehen, aktive Codes, Codewort-Referenz, Statistik `F-GCODEVIEW` |
| Tab „Program“ › Dateien | Programm laden, neu laden, entladen `F-LOAD` |
| Tab „Sim“ | Simulation: Zeitleiste, Abspielen, Kollisions- und Grenzprüfung, Sim-Tab `F-SIM` |
| Tab „Tools“ | Werkzeugtabelle ansehen, suchen, sortieren `F-TOOLTABLE`<br>Werkzeug anlegen, bearbeiten, löschen, umnummerieren `F-TOOLEDIT`<br>Werkzeugdatei in LinuxCNC laden lassen (Vergleich, Bestätigung, ein Auftrag) `F-TOOLLOAD`<br>Werkzeugbibliothek importieren (Fusion 360, FreeCAD) `F-TOOLIMPORT`<br>Werkzeugtabelle herunterladen `F-TOOLDOWNLOAD`<br>Werkzeugwechsel (M6) mit Bestätigung `F-TOOLCHANGE`<br>Werkzeuglänge messen (M600) und Werkzeug entladen `F-TOOLMEASURE` |
| Tab „Tools“ › Tabelle laden | Werkzeugdatei in LinuxCNC laden lassen (Vergleich, Bestätigung, ein Auftrag) `F-TOOLLOAD` |
| Tab-Kopf (Abort) | Abbrechen (Abort) `F-ABORT` |
| Tabs | Navigation: Tabs und Seitenleiste `F-TABS` |
| Tastatur-Symbol am Feld | Eingabehilfen: Zahlen- und Text-Tastatur am Bildschirm `F-INPUTHELP` |
| Texttastatur | Eingabehilfen: Zahlen- und Text-Tastatur am Bildschirm `F-INPUTHELP` |
| Zahlentastatur | Eingabehilfen: Zahlen- und Text-Tastatur am Bildschirm `F-INPUTHELP` |
| jeder Dialog | Bedienelemente: Katalog, Freigaben, Erklärung am Element, Dialoge, Hilfe `SYS-CONTROLS` |
| jedes Bedienelement | Bedienelemente: Katalog, Freigaben, Erklärung am Element, Dialoge, Hilfe `SYS-CONTROLS` |
| „?“-Hilfe | Bedienelemente: Katalog, Freigaben, Erklärung am Element, Dialoge, Hilfe `SYS-CONTROLS` |

**Ohne eigenes Bedienelement** (über Befehle, Tasten, Einstellungen oder das Gateway): Koordinatenbasis: was LinuxCNC tatsächlich anwendet (F-G5X Schritt 1) — Lesen, Antast-Schutz, Startprüfung, Anzeige `F-COORD`, Geführte Ebene: Flächenpunkte messen und definieren (Backend) `F-PLANE-FACE`, Geführte Ebene: lokal messen und Ergebnis übernehmen (Backend) `F-PLANE-LOCAL`, Verbindung: Anmeldung, Herzschlag, Wiederverbindung, Auslieferung `SYS-CONN`, Statusübertragung (Rahmen und gemeinsame Felder) `SYS-STATUS`, Maschinenkonfiguration lesen: Achsen, Gelenke, Grenzen, Kinematik, Remaps, Profile `SYS-CONFIG`

