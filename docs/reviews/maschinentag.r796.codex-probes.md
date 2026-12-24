# R796 · 5c · Gegenproben vom 24. Dezember 2026

Basis `9a9f3b23`, Stand `6404b5b41a5be5e7771a0b6589f7fe4a1817dee6`.
Nachprüfung des Commits auf `098f6ff8` anhand der
[Gegenproben zu R795](maschinentag.r795.codex-probes.md).
Quellen aus Git und vorhandener Web-Build aus dem sauberen Worktree
`/home/cnc/lcnc-suite-3b2a` in einer temporären Kopie. Die zusätzlichen
Browserfälle standen nur in dieser Kopie.

## A · Startauftrag

Chromium mit dem Mock aus `e2e/test.ts`. Die Aufträge aus
`run-hold.spec.ts:305–369` im Replay nachgelesen.

| Verbindung | Fall | Beobachtung |
|---|---|---|
| 36 | Safe Z aus, L2 `G90`, Start auf L3 `G0 X20 Y10` | Kein „Start Position“ im Dialog. Im `auto_run` für L3 fehlen `safe_z`, `entry_x` und `entry_y`. |
| 36 | Gleiches Programm, Start auf L4 `G1 X30 F100` | „Start Position“ vorhanden. Im `auto_run` für L4 stehen `entry_x:20` und `entry_y:10`. `safe_z` fehlt auch hier. |
| 34 | Wiederverbunden, Fwd/8000/aus wechselt auf Rev/6000/an | Bis zur erneuten Bestätigung kein Start. Danach ein `auto_run` mit `line:3`, `spindle_dir:"reverse"`, `spindle_speed:6000`, `safe_z:true` und `entry_x:0`. Null `save_settings`. |

Der Scanner endet vor der gewählten Zeile (`gcodeRfl.ts:119–133`).
Der Dialog zeigt die Startposition genau für die verwendbare Einfahrt
(`GcodePanel.vue:815–818,932–939,1424–1438`). Das Gateway setzt bei
mindestens einer Einstiegskoordinate den Rückzug selbst
(`gateway.py:14932–14943`). Eine etwaige Vorvermessung läuft zuerst.
Bei gelesenem Z ≥ 0 überspringt die Sequenz den Z-Befehl
(`gateway.py:12355–12360,12391–12408`).

Der einzelne pytest-Fall
`test_command_dispatch.py::TestHandlerExecution::test_an_entry_position_always_takes_the_safe_z_retract`
hing in der Sandbox beim Schließen der asyncio-Schleife. Der Wiederholungslauf
in der temporären Kopie außerhalb der Sandbox mit Fake-Bindung war grün.
Er prüft die Auswahl der Sequenz für aus mit Einfahrt, aus ohne Einfahrt
und an ohne Einfahrt. Keine Maschinenbewegung gemessen.

## B · Kontrast der Tastenzelle

Die Pixelprobe B aus R795 erneut ausgeführt, zusätzlich mit beiden
Hochkontrast-Themen. In der Zeile „Abort“ F9 zuweisen, anschließend
die Speicherung über die passende `req_id` ablehnen. Jeweils nach
Ende der Übergänge in einem 9 × 1 Pixel breiten Ausschnitt den Balken
(Pixel 3) mit Zelle (7) und Zeile (0) vergleichen. Verhältnisse zu 1,
auf zwei Stellen gerundet. Die letzte Spalte enthält je Zustand das
Minimum gegen die Zeile über alle drei Ansichten.

| Thema | Zustand | Zelle in Ruhe | Unter Maus | Erfassung | Zeile min. |
|---|---|---:|---:|---:|---:|
| hell | Entwurf | 4,22 | 3,19 | 3,38 | 3,65 |
| hell | abgelehnt | 4,71 | 3,56 | 3,78 | 4,07 |
| dunkel | Entwurf | 8,72 | 5,74 | 6,13 | 7,19 |
| dunkel | abgelehnt | 5,13 | 3,38 | 3,60 | 4,23 |
| HC hell | Entwurf | 4,42 | 3,14 | 3,20 | 3,71 |
| HC hell | abgelehnt | 5,92 | 4,20 | 4,28 | 4,97 |
| HC dunkel | Entwurf | 13,09 | 8,73 | 9,32 | 11,03 |
| HC dunkel | abgelehnt | 5,44 | 3,63 | 3,87 | 4,58 |

Der zweite Hover nach Verlassen der Erfassung ergab jeweils denselben
Wert wie der erste. Die fünf neuen Fälle in `field-states.spec.ts:182–254`
prüfen zusätzlich die automatische Dunkeldarstellung und den Balken im
Textfeld „Spindle Load HAL Pin“. Alle fünf grün.

## Läufe

- Vitest mit `themeTokens`, `fieldState`, `textEntry`, `otherDevices`,
  `confirmedCallers`, `confirmedSaves` und `sectionSave` grün, 249/249.
- Chromium unter der gemeinsamen Testsperre mit einem Worker grün,
  18/18. Sieben Fälle aus `field-states`, sieben aus `run-hold` und
  vier eigene Pixelproben. Replay einschließlich HTTP mit
  `scripts/test_select/replay.py` für `989703-1798091427736` grün,
  165 Frames und null Befunde.
- `git diff --check 9a9f3b23..6404b5b4` sauber. Kein eigenes Vollgate,
  keine Wiederholung der Mutanten, der CI oder der separaten Startwege.
