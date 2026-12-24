# R795 · 5c · Gegenproben vom 24. Dezember 2026

Basis `9a9f3b23ee1854050c0bd62cf63a061db56e7ee6`, geprüft an
`098f6ff826e926fb3a4e1c4120927d52d3f72606`. Produktbaum
`/home/cnc/lcnc-suite-3b2a` unverändert. Die Browserproben liefen in
einer temporären Kopie mit dem vorhandenen Build aus diesem Baum, der
Playwright-Fixture aus `e2e/test.ts`, einem Chromium-Worker und dessen
Mock unter der gemeinsamen Sperre. Kein Zugriff auf eine Maschine.
Ein grüner Messlauf bedeutet, dass die Beobachtung gelungen ist.
Die Auswertung der Pixel steht unter B.

## A · Startauftrag und Vorpositionierung

`e2e/run-hold.spec.ts`, wie im Test ab Zeile 305 mit `ready`, Programm
`/A.ngc` Version 700, Zeile 3. Die erste Vorgabe ist aus, Rev, 4000.
Dialog öffnen, `settingsOnHello` abschalten, `shutdownClose`, auf das
neue Hello warten. Der Dialog verschwindet, der Druck auf den gesperrten
Knopf erklärt „Settings not read yet“. Nach dem ersten `settings_init`
und 1000 ms Seitenzeit kein Dialog, kein `cycle_start`, kein `auto_run`.
Neu drücken, alle drei Werte im Dialog prüfen, 700 ms bestätigen.
In beiden Fällen genau ein `auto_run`, nach weiteren 1000 ms null
`save_settings`.

| Programm vor und auf L3 | Neue Werte im Dialog | Auftrag an den Mock, Auszug |
|---|---|---|
| `(program A)` · `G0 X0` · `G1 X10 F100` | an, Fwd, 8000 | `{"line":3,"spindle_dir":"forward","spindle_speed":8000,"safe_z":true,"entry_x":0}` |
| `(program A)` · `G90` · `G0 X20 Y10` | aus, Fwd, 8000 | `{"line":3,"spindle_dir":"forward","spindle_speed":8000}` |

Im zweiten Fall fehlen `safe_z`, `entry_x` und `entry_y` auch im
vollständigen Auftrag. Für genau diesen Fall prüft die Probe alle drei
Schlüssel auf Abwesenheit. Die erste XY-Bewegung steht **auf** L3.
`gcodeRfl.ts:119–133` stoppt die Suche davor. In einer zusätzlichen
Node-Probe mit denselben Zeilen ergibt die Wahl von L4 dagegen
`entry_x:20, entry_y:10`. Der Schalter bleibt dabei aus.

Das Gateway setzt bei vorhandener Einstiegskoordinate `safe_z=True`
(`gateway.py:14932–14943`). Ohne `pre_tool`, Rückzug und
Vorpositionierung läuft der direkte Startweg ab Zeile 15016.
Die Sequenz misst gegebenenfalls zuerst und überspringt den Z-Befehl
bei gelesenem Z ≥ 0 (12355–12360, 12391–12408). Der neue Test
`test_command_dispatch.py::TestHandlerExecution::test_an_entry_position_always_takes_the_safe_z_retract`
war mit pytest und der Fake-Bindung grün. Er beobachtet die angeforderte
Sequenz. Für die tatsächliche Bewegung liefert er keinen Messwert.

Zusätzlich die Methoden zum Öffnen und Bestätigen aus `GcodePanel.vue`
und die Auftragsbildung aus `App.vue` mit Vue-Refs und aufgezeichnetem
`requestStart` in Node geprüft. Bei einer abgelehnten Änderung auf
„aus“ öffnete der Dialog mit dem bestätigten „an“. Die nächste
Fremdänderung auf aus, Rev, 6000 ließ den offenen Auftrag an, Fwd,
8000. Erst das erneute Öffnen übernahm die Fremdänderung.

## B · Balken an der Tastenbelegung

In `e2e/field-states.spec.ts` mit `open(page, VIEWPORTS[0]!)` und
`openSettings(page, "Keyboard")` je einmal hell und dunkel.
In der Zeile „Abort“ die `.kbKeyCell` anklicken, F9 drücken, auf
`fs-draft` warten. Den Zeiger aus der Tabelle bewegen, über die
Zelle bewegen, dann zur erneuten Eingabe in die Zelle klicken.
Die Erfassung per Klick außerhalb verlassen, nochmals über die Zelle
fahren. Anschließend die eine `save_settings` zu `keyboard` über
ihre `req_id` mit `ok:false, error:"Refused"` beantworten und dieselben
Zustände mit `fs-refused` messen.

Jeweils vor der Aufnahme drei Bildwechsel abwarten, dabei nach jedem
Wechsel auf die `finished`-Promises der Animationen der Zelle per
`Promise.allSettled` warten. Kontrollieren, dass keine mehr läuft.
Am linken Rand der Zelle auf halber Höhe 9 × 1 Pixel ab zwei Pixeln
vor dem Rand aufnehmen. Pixel 2 bis 4 bilden den Balken. Pixel 3 mit
Pixel 7 auf der Zellfläche vergleichen, nach der Luminanzformel aus
der Spec. Der Mauszeiger liegt in der Zelle, auch in der Erfassung.

| Thema und Zustand | Balken RGB | Hintergrund ohne Maus | Verhältnis | Hintergrund unter Maus | Verhältnis | Erfassung unter Maus |
|---|---|---|---:|---|---:|---:|
| hell, Entwurf | 196,120,0 | 245,245,245 | 3,19 | 213,215,219 | **2,42** | **2,56** |
| hell, abgelehnt | 204,51,51 | 245,245,245 | 4,71 | 213,215,219 | 3,56 | 3,78 |
| dunkel, Entwurf | 255,160,0 | 18,24,33 | 8,72 | 49,57,64 | 5,74 | 6,13 |
| dunkel, abgelehnt | 204,51,51 | 18,24,33 | 3,47 | 49,57,64 | **2,28** | **2,44** |

Beim zweiten Hover dieselben Entwurfswerte. Auch links, gegen die
bloße Zeilentönung, liegen hell/Entwurf mit 2,76 und dunkel/abgelehnt
mit 2,86 unter 3. Gegen die gemessene Zellfläche ergäben die vorhandenen
Farben `--warn-text` in hell und `--danger-text` in dunkel rechnerisch
4,88 und 4,81. Das ist ein Vorschlag, kein Lauf mit geändertem CSS.

## C · Q795-1

Je Fall eine neue Seite mit dem Standardprogramm aus
`run-hold.spec.ts`, Run from Line an, Tastatur- und Pad-Befehle an.
Standardpad aus `field-states.spec.ts` über `navigator.getGamepads`.
L3 auswählen. Im zweiten Durchgang wie in A neu verbinden und vor
`settings_init` den Sperrgrund am Knopf belegen. Den Fokus vom Knopf
nehmen, 120 ms Seitenzeit bei ruhendem Pad, Befehlsliste leeren.
Einmal Space oder am Pad Taste 0 von frei auf gedrückt setzen und
250 ms Seitenzeit weiterlaufen lassen.

| Knopf | Leertaste | Pad A |
|---|---|---|
| Start L3 bedienbar | 1 × `cycle_start` | 1 × `cycle_start`, `via:"gamepad"` |
| Start L3 wartet auf Einstellungen | 1 × `cycle_start` | 1 × `cycle_start`, `via:"gamepad"` |

Alle vier Aufträge nennen `program_id:"mock.1"`, keiner nennt eine
Zeile. Das belegt den Sendeweg der Oberfläche. Ob das Gateway einen
Start ausführt oder vorher fragt, ist davon getrennt.

## Laufbelege

- Sechs Vitest-Dateien aus dem Kandidaten, 195/195 grün.
  `fieldState`, `textEntry`, `otherDevices`, `confirmedCallers`,
  `confirmedSaves`, `sectionSave`.
- Replay einschließlich HTTP mit `scripts/test_select/replay.py` pro
  Lauf grün, jeweils null Befunde. Erste Kontrolle
  `963407-1798087899695` (19 Frames), A mit beiden Programmen und
  ersten Farbmessungen `963892-1798088005853` (42), B nach Ende der
  Übergänge `964246-1798088048213` (14), C `964623-1798088100728` (30).
- Fremdbeleg `/home/cnc/gate-tmp/rg-795.json` geprüft. Rundenlauf
  PASS für den angegebenen Kopf und die Basis. Kein eigenes volles
  Gate, keine Wiederholung der Mutanten oder der CI.
