# R747 · Klassenprüfung und Wiederanlauf · 21. Dezember 2026

Geprüft wurde B in `a9c6bae6..3818a1a2b75570676a2ad2a6ac8ef48801204396`.
Bei A ist `~/claude-work/admission/plan-3b2-v10.md` der Prüfgegenstand.
Alle eigenen Läufe erfolgten offline in einem temporären Auszug. Die vier
LAN-Aufnahmen wurden aus den vorhandenen JSONs ausgewertet.

## Bestehende Prüfungen

- 318 Tests und 742 Untertests grün mit der Fake-Bindung, `-p conftest`,
  `test_admission_fields.py::TestClassAtTheFirstWrite`,
  `test_macros_gateway.py::RunMacro`, `test_g30.py`, `test_link_ownership.py`,
  `test_payload_contract.py` und `test_write_right.py`.
- Die 23 Ersetzungen aus `~/claude-work/admission/b_mutants.py` als Daten
  gelesen und einzeln auf die Kopie angewandt. Jede Ausgangsstelle war
  eindeutig. Grundlauf mit den ersten beiden Klassen und `TestG30Write`
  42 Tests und 20 Untertests grün. Alle 23 Einzeländerungen ergaben
  Exit 1 mit FAILED oder SUBFAILED in den Tests. Die Kopie stimmt danach
  wieder byteweise mit `3818a1a2` überein.
- Der erste Testlauf in der Sandbox hing schon bei der Kommunikation
  zwischen Thread und Eventloop, separat mit einem einzelnen
  `asyncio.to_thread` reproduziert. Obige Läufe erfolgten außerhalb der
  Sandbox im selben temporären Auszug mit isolierter Fake-Bindung.

## Zusätzliche Proben an B

Maßgeblich ist die Aufrufliste der Bindung. Eine spätere Ablehnung kann
eine bereits geschriebene Zeile verdecken. Basis, soweit nicht anders
angegeben, ist `TestClassAtTheFirstWrite`. Änderungen am n-ten Klassenaufruf
laufen über `closing_at_thread_read(n, change)` unmittelbar vor dem echten
`_controller_read` im Schreibfaden. Dieser Zähler sieht weder jeden
`stat.poll()` noch jeden Aufruf von `_cmd_blocking`.

### MT-I202 · Touch-off

| Ablauf | Beobachtung |
|---|---|
| MANUAL, Erwartung Machine/G54, X 1,5. Erster Poll im Schreibfaden setzt G55 und wirft `linuxcnc.error`, ab dem zweiten gelingt er. | `mode(MDI)` geht hinaus. Erst danach „Touch-off target changed“, kein G10. |
| MANUAL, veröffentlicht referenziert, am Controller `homed=(0,)*16`. | „Not homed“, keine Schreibung. Bereits eine Klassenlesung im Schreibfaden. Der frühe Test für diesen Fall läuft bisher nur in MDI. |
| MDI, DETECTOR/interim, Erwartung Machine/G54, X 1,5. Beim ersten Klassenaufruf im Schreibfaden wechselt `g5x_index` auf 2. | `ok: True`, `G10 L20 P1 X1.500000`. P1 bleibt fest, obwohl das erwartete Ziel inzwischen abweicht. |
| MDI, DETECTOR/interim, umschaltbar, identity first, A steht auf 0. Erwartung Machine/G54, Eingabe A 1,5. Beim ersten Klassenaufruf im Schreibfaden `_tcp_now()`. | `ok: True`, `G10 L20 P1 A1.500000`. Auf diesem Zustand lässt die Klasse zu, `touchoff_route(state, ["A"])` meldet „Rotary touch-off: Machine frame only“. |
| `test_coord_gateway.TestTouchoff`, aktiver Python-Pfad. Nach erfolgreichem originalem `_coord_stat_matches` wechselt der Fake auf G55, vor der Klassenlesung. | Ebenfalls `ok: True` und `G10 L20 P1 X1.500000`. |

Die letzte Prüfung der Klasse verwendet über `_R_TOUCHOFF_LINEAR` immer
`("X",)` (`command_policy.py:591–596,703`). Sie kann weder die wirklichen
Achsen noch den Vergleich mit der ursprünglichen Erwartung ersetzen.
Auf dem Python-Pfad muss auch der Vergleich mit der bestätigten Basis
dieselbe STAT-Kopie verwenden (`gateway.py:7632–7660,7743–7748,14728–14732`).
Die Prüfung auf Link und Revision bleibt erforderlich.

### MT-I203 · Erste Schreibung bei unbekanntem Skip-Flag

`_skip_flag_unknown` ist im Produkt anfangs wahr (`gateway.py:10932`).
Beide neuen Testklassen setzen ihn auf falsch. Für diese Proben auf wahr
gesetzt und `_resolve_var_file_path` auf `None` begrenzt. Kein Parameterfile
wurde geändert.

- `test_macros_gateway.RunMacro`, Controller MANUAL, `self.comp=True`,
  veröffentlichte Kompensation aus. `send()` schreibt `mode(3)` und
  `mdi("#3116=0.000000")`, dann „Surface compensation on“. Kein CALL.
- `tool_change`, T3, umschaltbar, identity first. Beim ersten Poll im
  Schreibfaden auf TCP wechseln. Dasselbe Ergebnis mit „Machine frame
  only“ und ohne M6. Identische Aufrufe auch bei einem Wechsel unmittelbar
  nach der erfolgreichen Moduswahl, vor dem Löschen des Flags.

Der erste Weg läuft vor der Makroprüfung durch `_start_guard`. Auf dem
zweiten Weg hat die frühe Prüfung noch zugelassen. Die Umschaltung in
`gateway.py:10991` und die Vorbereitungszeile in `11894–11906` prüfen hier
nur den Interpreter. Eine zusätzliche frühe Prüfung allein schließt den
zweiten Fall nicht.

### MT-I204 und MT-I205 · Schon vor B vorhandene Randfälle

Die folgenden Proben prüfen die tatsächlichen Sendeversuche. Der Fake
liefert absichtlich beim ersten G10 bzw. G68.3 ERROR, damit keine spätere
Rücklesung oder Orientierung das Ergebnis beeinflusst.

- **Reservierte Zeilen.** TWP-fähig, MDI. Bei bereits aktiv gemeldeter
  Ebene verweigert `clear_wcs(target="reserved")` vor dem Schreiben.
  Erscheinen `twp_active=True`, `twp_defined=True` und `kins_type=2`
  beim ersten Klassenaufruf im Schreibfaden, geht
  `G10 L2 P6 X0 Y0 Z0 A0 C0 R0` hinaus. Bei bereits aktiver Ebene im
  Reader erreichen auch `clear_wcs(target="G59")` und
  `set_wcs(target="G59", x=1.5)` die Bindung mit P6. Für die beiden
  Namensfälle blieb der veröffentlichte Zustand auf Machine/G54.
  Die Sonderprüfung steht nur am Ziel `reserved` auf dem Loop
  (`gateway.py:14537–14560,15006–15041`).
- **G54-Rotation.** TWP-fähig, MDI, `CAPTURE_SNAPSHOT`, Werkzeugoffset
  null. `rotation_xy=10` vor dem Aufruf führt erwartungsgemäß zu
  „G54 carries a G10 R rotation“ ohne MDI. Wechselt der Wert von 0 auf
  10 beim Klassenaufruf vor G69 und bleibt dort, gehen G69 und
  `G68.3 X0.000000 Y0.000000 Z0.000000` hinaus. Der Test belegt das
  Überspringen der Sperre, keine reale Lageabweichung. G69 wählt im
  mitgelieferten `twp/remap_subs/g69remap.ngc` erneut G54. Die Lesung
  nach G69 prüft G54 und G92, ohne die Rotation erneut zu prüfen
  (`gateway.py:14887–14893,14922–14938`).

## A · Was die Varianten belegen

Aus `~/claude-work/admission/mdi-clear*-20261221*/` stammen folgende
Aufnahmen. Für Probe 1 wurde wie angegeben der Lauf mit Suffix `c` benutzt.

| Probe | Beobachtung |
|---|---|
| 1 | Echo 111 → 112 schaltet Spindel und Flut bereits am Fehler aus. Bei 113 MANUAL und 115 MDI bleiben G54 Z −175, G92 X/Y 299/298, Länge 50 und `blank.ngc` erhalten. |
| 2 | AUTO mit ERROR an 135 → MANUAL mit DONE an 136, Spindel und Flut bleiben an. |
| 3 | ERROR bei 148 bleibt nach der Gateway-Anfrage bei 148. Der zweite Kanal erreicht DONE bei 149. Alle drei Bilder stehen auf TELEOP. |
| 4 | 161 → 162 ERROR → 163 DONE → 164 DONE. Spindel und Flut an, G54, G92 und Länge wie angegeben. Alle vier Bilder haben Warteschlange 0. |

**Oberfläche für (a).** `JogStrip.vue:710` verwendet `ChoiceGroup`.
Die originale Funktion `choose` aus `ChoiceGroup.vue:80–101` mit
TypeScript einzeln übersetzt und in Node mit protokolliertem `act`
aufgerufen. Bei Ziel 1 aus Modus 3 kommt `[1]`, aus Modus 1 `[]`.
In der zweiten Probe erreicht kein Auftrag `App.vue:1161`. Das bisherige
Pending endet bei einem Wechsel von `modelValue` oder per Timeout.
Ein wiederholtes Manual braucht daher auch eine eigene Rückmeldung.

**Zulassung für (b).** Modellprobe mit `test_g30._G30Case` und den
vorhandenen Funktionen, ohne Änderung des Handlers. MDI, IDLE, ERROR,
`queued_mdi_commands=1`, `inpos=False`, `current_vel=1`.
`parameterRead` lässt zu, `modeCoord` meldet „Machine moving“.
`set_mode(MODE_MDI, force=True, admit=_gate_admit("parameterRead", True))`
schreibt `mode(3)`. Das ist die Kombination aus v10 §5. Der heutige
G30-Lesepfad vermeidet den Moduswechsel ausdrücklich
(`gateway.py:18987–19008`, `test_g30.py:433–488`, VP-I71).

**Task-Quellen.** Die lokalen Dateien in
`~/claude-work/bg/upstream-2.9.4/src/emc/task/` stimmen mit den
SHA-256-Werten aus `sources.json` für v2.9.4 überein. Debian-Patches
wurden nicht verglichen.

- [Wechsel nach MANUAL](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L2125-L2170)
  aus MDI/AUTO ruft auch `mdi_execute_abort()` auf. Dort steht das
  [Leeren der MDI-Warteschlange](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L634-L678).
- [MDI → MDI](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctask.cc#L225-L300)
  räumt mit `emcTaskAbort()` das aktuelle Kommando und `interp_list`
  und reiht eine Synch ein. `mdi_execute_queue` bleibt separat.
  [Im MDI-Zweig](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L1397-L1467)
  kann der Hook eine wartende Zeile später in die frei gewordene Liste
  übernehmen. Ein folgender DONE-Status unterscheidet nicht, ob sie
  zwischendurch ausgeführt wurde. Das ist ein Quellbefund, kein
  Messergebnis an einer gefüllten Warteschlange.
- Auch MANUAL → MANUAL setzt den Bahnmodus je nach Referenzierung auf
  TELEOP oder FREE. Probe 3 deckt den bereits in TELEOP stehenden Fall ab.
