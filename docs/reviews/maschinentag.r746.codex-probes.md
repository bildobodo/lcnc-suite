# R746 · 3b-2 A · Gegenproben zu Plan v9 · 21. Dezember 2026

Grundlage sind `~/claude-work/admission/plan-3b2-v9.md:5–36,66–97`,
Claudes beide Aufzeichnungen in `mdi-err-20261221/` und ein temporärer
Auszug von `a9c6bae6b279913d2e7f564bf339d4caf9910e8d`. Der neue
ERROR-Zweig existiert erst als Plan. Eigene Läufe nur offline mit
Python und Fake-Bindung. Kein eigener Zugriff auf LAN-Sim oder Maschine.

## Messung und Reichweite

In `mdi_error_probe.json` zeigt Echo 7 nach dem Interpreterfehler
zuletzt ERROR bei exec 2. Noch beim ersten Bild der Folgeprobe steht
dieses ERROR, dann kommt DONE am Echo 8. Ebenso 10 → 11 nach der
Limitprüfung. Bei Echo 18 liegt **vor** dem Ende bereits ein Abschnitt
mit exec 2 zwischen 0,1353 und 0,1404 s, also 5,1 ms zwischen den
beobachteten Wechseln. Die 2–4 ms im Plan sind keine Obergrenze.

In `mdi_error_probe2.json`, Schritt `timeline`, nach IDLE und
`queued_mdi_commands > 0` gefiltert, erscheinen zwölf Zustandszeilen
für vier Echos. Alle zeigen EXEC und eine wartende Zeile.

| Echo | Erstes IDLE mit 1 (s) | Erstes DONE am selben Echo (s) | Abstand (ms) |
|---:|---:|---:|---:|
| 31 | 2,8228 | 3,0924 | 269,6 |
| 33 | 4,4325 | 4,5938 | 161,3 |
| 35 | 6,1464 | 6,2103 | 63,9 |
| 40 | 17,5992 | 17,8150 | 215,8 |

Nur der gezielte Versuch während der Fahrt in Probe 1 scheiterte
schon an „Machine busy“. Offen bleiben ERROR mit wartender Zeile
nach einem später abgewiesenen Befehl und der Nachweis der Ablehnung
im neuen Schreibpfad. Die Zeitwerte sind Beobachtungszeiten.
`sampler()` schläft nach jeder Lesung 2 ms und überspringt Lesefehler.
`window()` speichert nur Änderungen. Damit lässt sich weder der größte
Lesungsabstand noch die Zahl frischer Task-Bilder im Fenster bestimmen.

## MT746-01 · Was der Leser sieht

Am Echo 37 zeigt die zweite Aufnahme bei 13,7646 s
`ERROR, IDLE, 0, 37, MDI, 2`. Es folgen EXEC mit exec 7 bei 13,7667,
5 bei 13,9623 und 2 bei 14,0667, dann DONE bei 14,0698 s.

**Synthetische Gegenprobe.** Nur das erste Bild übernommen. Die nächste
Statusveröffentlichung verzögert sich im Modell über die Fenstergrenze
hinaus. Derselbe Leser sieht es bei 0, 2, …, 20 ms auf Link 9, eigene
letzte Nummer 37. Das ist eine angenommene Pause des Veröffentlichers.
Im gemessenen Verlauf kam das nächste Bild nach 2,1 ms.

Jeweils nur das Bild bei 20 ms variiert. Die mittlere Spalte bildet
v9 Zeilen 19–23 einschließlich des echten `serial_reached(echo, 37)`
nach. Rechts läuft `gateway_util.controller_done` mit fortgeschriebener
Marke für eine bereits gesendete Zeile (`sent_t=-0.01`, Link 9, Nummer
37, Fenster 0,02 s).

| Letztes Bild | Fenster aus v9 erfüllt | Ergebnis für die alte Zeile |
|---|---|---|
| identisch | ja | `error` |
| nur Echo 38 | ja | `None` |
| nur Warteschlange 1 | nein | `None` |
| nur exec 7 | nein | `None` |
| nur Echo 36 | nein | `None` |

Das Ergebnis `error` ordnet einen Fehler zu. Eine Freigabe für die
nächste Zeile fehlt in diesem Vertrag (`gateway_util.py:6966–7022`).
Ein Echo-Wechsel kann den Beginn eines neuen Fehlers markieren.
Die 18 ms davor dürfen diesem Fehler nicht zugerechnet werden.

**Quellenabgleich mit LinuxCNC v2.9.4.** Lokaler Auszug
`~/claude-work/bg/upstream-2.9.4`, ohne Abgleich von Debian-Patches.

- [stat.poll()](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/usr_intf/axis/extensions/emcmodule.cc#L306-L312)
  gibt auch ohne neue Kopie `None` zurück. `gateway.py:639–666`
  markiert einen erfolgreichen Aufruf als gelesen. Der
  [Task-Zähler](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctask.cc#L738)
  ist in dieser Python-Bindung nicht als Statusfeld exponiert.
  `cycle_time` gehört zu `motion.traj`. Die drei mitgelieferten
  Sim-INIs (3axis_xyz, 5axis_xyzac, 6axis_twp_xyzabc) setzen
  [TASK CYCLE_TIME](https://linuxcnc.org/docs/2.9/html/config/ini-config.html#_task_section)
  auf 0,010 s. Das ist ein Sollwert. Die JSONs belegen keinen festen
  Task-Takt von 1 ms für die verwendete Sim.
- **Auch bei fortschreitendem Task** kann der
  [Fehlerpfad von Motion oder I/O](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L3473-L3565)
  in jedem betroffenen Umlauf die
  [MDI-Warteschlange leeren](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L645-L652),
  IDLE und EXEC_DONE setzen und unmittelbar danach wieder eine Synch
  einreihen. Der Status wird ERROR, bevor die DONE-Bedingungen für
  Motion, I/O, beide Listen und den offenen Task-Befehl zum Zug kommen.
  Ein anhaltender Fehler in diesem Zweig ist ein Gegenfall aus dem
  Kontrollfluss. Die Aufnahme von G38.2 zeigt nur den kurzen Fall.
  Auch der [Fehler in der Ausführung](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L2586-L2602)
  kann IDLE und EXEC_DONE mit einer eingereihten Synch veröffentlichen.

## MT746-02 · Stopp zwischen Lesung und BEGIN

Vier lokale Tests mit `test_stop_lane._Lane`, je ein eigener Loop.
Zwei echte `ClientState` der Fixture (9 und 8) auf demselben Fake-Link,
beide mit `armed_link`. Dem Spy für `mdi` über `_stop("mdi", line)`
denselben Mitschrieb samt Nummer wie für `abort` und `state` gegeben.

1. Für Client 9 `cmd_inflight="mdi"`, `cmd_abort_sign=threading.Event()`
   und den laufenden Task setzen. Dessen Kontext trägt
   `_receipt_right(c, "mdi")` und das gleiche Abort-Signal.
   Unter `_get_cmd_lock()` läuft `_cmd_blocking` mit `op(linuxcnc.command.mdi, "G90")`,
   `wait=None` und einem durch zwei Events angehaltenen `admit`.
   Die Barriere modelliert die geplante Wartezeit vor BEGIN.
2. Nach Eintritt in `admit` für Client 8 mit dessen Empfangsrecht
   `_stop_arrival(by, 8, sender, {"cmd": by})` aufrufen. Signal gesetzt,
   Auftrag im Zustand `taken`, Spy noch leer. Dann die Barriere öffnen.
3. Einmal gibt `admit` frei, einmal verweigert es beim gesetzten
   `_cmd_abort_sign.get().is_set()`. Jeweils bis zum Abschluss warten.

| Eingang | Letzte Prüfung des Signals | Aufrufe in Reihenfolge |
|---|---|---|
| Abort | ohne | `mdi("G90")`, `abort()` |
| Abort | mit | `abort()` |
| E-Stop | ohne | `mdi("G90")`, `state(1)` |
| E-Stop | mit | `state(1)` |

Der MDI-Task endet **in allen vier Fällen** als abgebrochen und der
Stopp als `written`. Die Antwort des Handlers allein würde den Unterschied
verdecken. Die Probe setzt direkt am Schreibpfad an, ohne WebSocket oder
NML. Sie misst keine reale Stopplatenz. Die bestehende letzte
Rechteprüfung bleibt in beiden Varianten aktiv.

Mit `pytest -p conftest -p no:cacheprovider` in einem temporären
Gateway-Auszug liefen die vier Ablaufproben zusammen mit
`test_command_lock.py` und `test_serial_compare.py` grün
(26 Tests und 11 Untertests). Die beiden Fälle ohne letzte Prüfung
erwarten ausdrücklich die unerwünschte Reihenfolge als Reproduktion.
