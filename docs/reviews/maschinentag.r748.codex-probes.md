# R748 · Schreibpunkte und Wiederanlauf · 21. Dezember 2026

Prüfstand für B ist `3818a1a2..d81fda2109439b9d5ae9a834b80c3378f16385ca`.
Für A gilt `~/claude-work/admission/plan-3b2-v11.md` mit den dort
beibehaltenen Abschnitten. Eigene Läufe nur offline. Keine Übernahme der
LAN-Sim, kein Zugriff auf die Maschine und kein eigener Gate-Lauf.

## B · Bestehende Prüfungen

Temporärer Git-Auszug, Fake-Bindung über `-p conftest`, Python der
Gateway-Umgebung mit `-B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q`.
Wegen des Hängers von `asyncio.to_thread` in der Sandbox liefen die
Fake-Tests außerhalb der Sandbox im Auszug.

- 506 Tests und 912 Untertests grün. Auswahl in `lcnc-gateway/` war
  `test_admission_fields.py::TestClassAtTheFirstWrite`,
  `test_admission_fields.py::TestNoNewRefusalOnThreeAxes`,
  `test_macros_gateway.py::RunMacro`, `test_g30.py`, `test_link_ownership.py`,
  `test_payload_contract.py`, `test_write_right.py`,
  `test_feature_switches.py::TestTheJobs`,
  `test_command_dispatch.py::TestHandlerExecution`,
  `test_coord_gateway.py::TestTouchoff` und `test_button_gates_d.py`.
- Aus `~/claude-work/admission/{c,b}_mutants.py` jeweils nur die Liste
  `MUTANTS` per AST gelesen. Jede Ersetzung einzeln auf die unveränderte
  Kopie angewandt. Grundläufe 137 Tests mit 107 Untertests bzw. 66 mit 29.
  45/45 und 18/18 Änderungen führten zu Exit 1 mit FAILED oder SUBFAILED.
  Abschließend `gateway.py` bytegleich mit dem Git-Objekt.

### Gegenproben aus R747

Mit den gleichen Fake-Klassen wie in [R747](maschinentag.r747.codex-probes.md).
Entscheidend sind die tatsächlich aufgezeichneten Aufrufe.

| Änderung | Ergebnis an d81fda21 |
|---|---|
| Touch-off in MANUAL, erster Thread-Poll scheitert und G54 wechselt auf G55 | Zielwechsel abgelehnt, keine Umschaltung |
| Touch-off in MANUAL, Referenz schon vor der Warteschlange weg | Keine Klassenlesung im Schreibfaden, keine Schreibung |
| MDI, G55 statt G54 bzw. A-Touch-off bei Wechsel Machine → TCP | Beide ohne G10 abgelehnt. Auch die aktuelle Probe des vollständigen Koordinatenpfads in `TestTouchoff` ist grün. |
| Flag unbekannt, Makro bei Kompensation bzw. Werkzeugwechsel mit TCP ab dem ersten Poll | Keine Schreibung. Bei TCP erst nach der Umschaltung blieb nur die Umschaltung. |
| Ebene aktiv vor dem Aufruf bzw. vor P6 | `clear_wcs(reserved)` gesperrt. Für den späten Wechsel den Pin anfangs ausdrücklich auf falsch gesetzt. Auch Löschen und Setzen über den Namen G59 gesperrt. |
| G54-Rotation 10° vor dem Aufruf oder ab dem Klassenaufruf vor G69 | Kein G69 und kein G68.3. Die Tests prüfen auch die Spitzenlesung nach G69. |

### MT-I206 · Ein weiterer Poll sieht die Gegenanzeige

`closing_at_thread_read` zählt nur `_controller_read`. Für diese Probe
stattdessen den echten `stat.poll` des Fakes umhüllt und im Schreibfaden
vor dem Kopieren die Referenz entzogen. Die Aufrufer bei schon gewähltem
MDI waren `__getattr__ → _controller_read → _interp_idle_refusal`.
Die erste Lesung ist die implizite Lesung des Schreibkanals
(`gateway.py:658–665`). Die letzten beiden sind zwei explizite Polls.
Der Interpreter bleibt IDLE. Die Gegenprobe am Klassenpoll verweigert die
Zeile. Am unmittelbar folgenden Poll sieht die STAT-Kopie bereits
`homed=0`. Die Zulassung liest aus dieser Kopie nur noch den Interpreter.

| Fall | Beobachtung an der Bindung | Antwort |
|---|---|---|
| `mdi G0 X1`, Referenzverlust beim Klassenpoll | leer | Not homed |
| Dieselbe Zeile, Verlust beim nachfolgenden Idle-Poll | `mdi("G0 X1")` | **ok true** |
| Dasselbe mit unbekanntem Flag | `mdi("#3116=0.000000")` | Not homed, Flag danach bekannt |
| Dasselbe mit `vars={"3100":150}` | `mdi("#3100=150.000000 #3116=0.000000")` | Not homed, `mdi_set=true` |
| MANUAL, Verlust beim Idle-Poll der Umschaltung | `mode(3)` | Not homed |
| MANUAL, Touch-off X 1,5 unter Machine/G54, G55 beim Idle-Poll der Umschaltung | `mode(3)` | Zielwechsel abgelehnt |
| Derselbe Touch-off, erst beim Poll in `_coord_op_context` wird der Interpreter READING | `mode(3)` | Machine busy |

Minimaler Nachbau für die ersten beiden Fälle als Test in
`TestHandlerExecution`, je Fall in einer frischen Fixture. Dieser Nachbau
bindet den Eingriff an den Namen des Poll-Aufrufers statt an dessen Nummer.
Der Sollwert ist in beiden Fällen eine leere Aufrufliste. Mit diesem
Ausschnitt separat geprüft. Die Kontrolle ist grün, die Prüfung am
Idle-Poll wird mit `[('mdi', ('G0 X1',))]` und `{'ok': True}` rot.

```python
import sys
import threading
from unittest.mock import patch

cmd = self._rcs()
st = current().stat
st.task_mode = linuxcnc.MODE_MDI
gateway._skip_flag_unknown = False
poll = st.poll
cut = "_interp_idle_refusal"  # Kontrolle mit "_controller_read"
seen = []

def change():
    if threading.current_thread().name.startswith("command"):
        seen.append(sys._getframe(3).f_code.co_name)
        if seen[-1] == cut:
            st.homed = (0,) * len(st.homed)
    return poll()

with patch.object(st, "poll", change):
    reply = self._send({"cmd": "mdi", "text": "G0 X1"})
self.assertEqual(self._writes(cmd), [], (seen, reply))
```

Separat in `TestClassAtTheFirstWrite` mit `_switchable(twp=False,
identity_first=True)`, MDI und Flag unbekannt. Unmittelbar vor dem
ersten echten `_interp_idle_refusal` im Schreibfaden `_tcp_now()` oder
`homed=(0,)*9` gesetzt. Beide Male ging `#3116=0.000000` hinaus, erst
M6 wurde abgelehnt. Unverändert kamen Flag, `T3 M6`, `G43 H3` in dieser
Reihenfolge. Für alle Proben mit Werten war `_resolve_var_file_path`
auf `None` gesetzt.

Die Ursache liegt in `gateway.py:10994–10996,12051–12053,13170–13183,13833–13835`
und zusätzlich in `set_mode:6689–6692`. Bei `mode` und `auto` pollt auch
die Buchung nach der Zulassung (`6571–6577,6932–6959,6982`). Den
Idle-Term auf demselben aktuellen Bild auswerten wie die Klasse. Für
die Buchung das geprüfte Bild mitgeben. Ein fehlender Stand darf keine
leere Warteschlange belegen. Die bisherige gesonderte Zulassung der
Stopps erhalten. Ein späterer Wechsel **nach** der letzten Lesung bleibt
die Grenze des Verfahrens.

### MT-I207 · Wenn die automatische Koordinatenlesung zuerst schreibt

Basis `test_start_coord._StartCoord`. Vor `super().setUp()` die echten
Funktionen `_start_guard`, `_start_admit`, `_program_start_refusal`,
`_toolsetter_sync` und `_basis_admit` sichern und für den Versuch wieder
einsetzen. `_toolsetter_basis` konstant mit `ok=False`, Digest und Grund,
Flag bekannt, `self.unconfirm()`, Task AUTO, drei referenzierte Gelenke
ohne Homing. Die Startfrage und die Publikation stammen aus der Fixture.
Im ersten `_interp_idle_refusal` des Schreibfadens, vor dessen Poll, alle
drei Referenzen entziehen. `self.send(self.start(action))` aufrufen.

| action | mode | Lesezeilen mit `;py,` | AUTO-Aufrufe | Ergebnis |
|---|---|---:|---:|---|
| start, unverändert | MDI, AUTO | 4 | 1 | ok |
| start, Referenz weg | MDI | 4 | 0 | Not homed |
| step, Referenz weg | MDI | 4 | 0 | Not homed |

`gateway.py:13703,14069 → 7549 → 7339,7343`. Die Umschaltung selbst
bekommt hier überhaupt keine Auftragsklasse. Das bleibt auch nach
Zusammenlegung der Polls aus MT-I206 ein eigener Fall. Die beiden
automatischen Startpfade und den Touch-off vor dem G10 (`7702`) bei A
ausdrücklich den aufrufenden Aufträgen zuordnen. Der Fall am Touch-off
ist aus dem Quelltext abgeleitet.

### Tabelle 2b

Die 32 benannten Stellen lassen sich als syntaktische Auswahl erklären.
Zusätzlich kann die Fabrik an `14622–14623,16663–16690` tatsächlich
`None` liefern. In der TWP-Fixture bei `clear_wcs(all)` den Parameter
`admit` am echten `_cmd_blocking` mitgezählt, Rücklesung und Stempel
isoliert. P1 hatte einen Admit, P2 bis P5 keinen. Diese Folgezeilen
gehören bei A unter die Einzelprüfung. P6 bis P9 mit TWP haben ihren
eigenen Ebenenschutz. Für → Zero liefert `command_policy.py:524–554`
auf jedem erlaubten Weg genau eine Zeile. Der Zweig `i > 0` ist leer.

`command_policy.py:1854–1855` und `gateway.py:472,10205–10216,12926–12937`
trennen die Stoppklasse von `_SWITCHES_OFF`. Die sechs Werte und Merker
stehen in allen sieben Falllisten von Task. Die Kühlung steht nur in den
sechs ON-Listen ([Task 2.9.4](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L788-L1468)).
Das belegt die Annahme der Befehlsart durch Task. Ein höherer Override
kann den laufenden Vorschub verändern.

## A · MT748-01 · Der offene Task-Befehl bei ERROR

Lokaler Auszug `~/claude-work/bg/upstream-2.9.4`, SHA-256 der beiden
Task-Dateien stimmt mit `sources.json` überein. Debian-Änderungen wurden
nicht verglichen. Die [Python-Schnittstelle](https://linuxcnc.org/docs/2.9/html/config/python-interface.html)
liefert dem Gateway Statusfelder. Was zwischen den Listen passiert,
entscheidet der Task-Code.

Kleiner C++-Versuch mit den relevanten Zweigen aus
`emctaskmain.cc:1361–1365,1397,1419–1440,1452–1466,670–680,2604–2642,2680–2693,3397–3407,3546–3565`
und der Löschung in `emctask.cc:229–240`. Listen und Kanäle waren
Stand-ins. Motion und I/O DONE, Interpreter IDLE, kein Jog, Homing oder
Warten, ausreichend Platz. Für SYNCH und PLAN_EXECUTE die jeweiligen
Vor- und Nachbedingungen aus `1577–1579,2485–2488` verwendet. Für den
Wechsel nach MDI nur die Abbruchwirkung und die eingereihte Synch
modelliert. Die Markerzeile zählt beim Aufruf, ohne Interpreter oder
Maschineneffekt. Ein Schritt entspricht einem Task-Umlauf. Die Nummer
der letzten eigenen Schreibung ist bereits erreicht. Die weiteren
Eingaben können von einem zweiten Kanal kommen.

| Umlauf | Eingang | state | queued | exec | offener Task-Befehl am Ende |
|---|---|---|---:|---|---|
| 1 | Modus MDI, Synch eingereiht | EXEC | 0 | wartet | Synch |
| 2 | MDI-Marker | EXEC | 1 | DONE | Synch |
| 3 | In MDI abgewiesenes PLAN_RUN | ERROR | 1 | DONE | keiner |
| 4 | keiner | ERROR | 0 | wartet | Marker |
| 5 | keiner | ERROR | 0 | DONE | **Marker** |
| 6a | keiner | ERROR | 0 | DONE | Marker aufgerufen, Zähler 1 |
| 6b | stattdessen erzwungenes MDI | EXEC | 0 | wartet | Synch, Zähler 0 |
| 8b | nach zwei weiteren Umläufen | DONE | 0 | DONE | keiner, Zähler 0 |

[Die Bindung](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/usr_intf/axis/extensions/emcmodule.cc#L1221-L1233)
kann PLAN_RUN senden. [Task in MDI](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L1360-L1466)
weist ihn ab und ruft den Hook trotzdem auf. Der
[Hook](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L670-L679)
reduziert die sichtbare Queue beim Umhängen. Die [Ausführung](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L2604-L2693)
setzt exec DONE vor dem Aufruf. Der
[Fehlermerker](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L3396-L3407)
verdeckt den [offenen Befehl](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L3546-L3565).
[MDI → MDI](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctask.cc#L225-L300)
löscht ihn vor dem Aufruf. Alle fremden Eingaben liegen **vor** der
Entscheidung in Umlauf 5. Die Probe belegt die Reihenfolge im Modell.
Sie misst weder die Breite des Zeitfensters noch seine Häufigkeit auf
der Sim.

Unabhängig davon bestätigt die vorhandene Aufnahme
`~/claude-work/admission/mdi-clear5-20261221/mdi_clear_probe5.json`
bei drei referenzierten Gelenken und `inpos=true` die Folge FREE/DONE
(173), FREE/ERROR (174), TELEOP/DONE (175), durchgehend MANUAL.
Die [Wahl des Bahnmodus](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctask.cc#L273-L282)
hängt an `all_homed()`.
