# Servo-Autotuning der EtherCAT-Achsen — Plan (Planrunde nach R593)

Grundlage: [servo-autotune.brainstorm.md](servo-autotune.brainstorm.md) (Codex R593, Fable, Synthese) und die Operatorentscheidungen vom 2026-12-06/07. Werkzeug: Config-Repo `bildobodo/milling-machine`, lokaler Zweig `autotune` (80a09bf Werkzeuge, 6cb9352 VM-Prüfstand; auf `cleanup-20261206`, nichts gepusht), Ordner `tuning/` mit Leseskript, Baseline-Dekoder, `pid.c`-Nachbildung, FIR-Identifikation, FF-Anpassung, Reserven, Relais-Nachbildung und Kennzahlen (26 Tests grün).

**Dieser Plan ist in zwei Stufen geteilt, damit der Maschinentag nicht an der Prüfung der aktiven Teile hängt.** Stufe A ist rein passiv (lesen, aufzeichnen, Auslauf und Halten messen) und braucht nur Bestandskomponenten von LinuxCNC. Stufe B (Wächter, Runner, Kandidaten) wird erst gebaut, wenn Codex Stufe B zustimmt, und läuft erst mit eigenem Operator-Go. Gesucht ist zuerst die Zustimmung zu **Stufe A**; zu Stufe B die Einwände.

## 0. Was seit R593 feststeht

**Operator (wörtlich bzw. sinngemäß):** Umfang zuerst X/Y, Antriebsparameter nur lesen, LinuxCNC-`Pgain`/`FF1`/`FF2` aus Modell plus begrenzten Bestätigungsfahrten, keine Suche in die Instabilität, Z später · Ziel Konturtreue · Ablauf am Maschinentag: lesen → passive Baseline alter Stand → Cleanup-Zweig deployen → gleiche Aufzeichnung → Auslauf X/Y und Halten Z → Tuning X, dann Y, jeder Schritt mit eigenem Go · keine Messuhr, kein Beschleunigungssensor (in einigen Wochen möglich) → Anspruch nur „bessere Bahnfolge im Versuchsbereich“ · Z: keine Haltebremse, Gasdruckfedern.

**Operator 2026-12-07 (Reihenfolge innen vor außen):** Der Lagekreis in LinuxCNC sitzt auf dem Drehzahlkreis des Antriebs; ein PID, auf einen Antriebsstand abgestimmt, der danach geändert wird, gilt nicht mehr. Deshalb wird der Drehzahlkreis **zuerst bewertet**, und zwar passiv aus den Aufzeichnungen der Stufe A (neu: A5). Erst mit diesem Befund wird entschieden, ob Stufe B auf dem vorhandenen Antriebsstand läuft oder ob vorher ein eigener Antriebsschritt nötig ist. Antriebsparameter werden in diesem Plan weiterhin **nur gelesen**; ein Schreiben wäre ein eigener Plan (§3, Kopf). Operator: „ja nimm das in den plan“.

**Z bei Not-Halt (Operator 2026-12-07):** „er bleibt stehen. er ist gut balanciert“; zwei Gasdruckfedern, etwa 300 N und 250 N, gegen ~580 N Gewicht des Kopfes. Nachgereicht: „wir brauchen uns wirklich keine sorgen um z zu machen. das ding ist balanciert und die reibung macht den rest“ — Operatorentscheidung zu Q-AT-6 (§2 A1, §6).

**Mechanik und Antriebe** (Operatorangaben, Modell `lcnc-gateway/machine/*.stl`, Lichuan-Katalog; Notizen in `~/claude-work/autotune/masses-2026-12-07.md`):

| | X | Y | Z |
|---|---|---|---|
| bewegte Masse (Operator-STEP mit Fusion-Dichten, ±10 %) | ~83 kg | ~80 kg (inkl. Kopf) | ~59 kg, ~580 N Gewicht, Gasfedern |
| Kugelgewindetrieb | 20 mm, Steigung 5 mm, 900 mm | 20 mm, 5 mm, 900 mm | 20 mm, 5 mm, 400 mm |
| Lastträgheit an der Motorwelle (Spindel + Masse + Kupplung, geschätzt) | ~1,7 kg·cm² | ~1,7 kg·cm² | ~1,0 kg·cm² |

Motoren: Lichuan 1 kW, 3000 U/min, 23 Bit absolut (Operator; kein Typenschild verfügbar). Katalog LCMT-10S…-80M03230: 3,2 Nm Nenn-, 7,96 Nm Spitzenmoment, Läufer 1,55 kg·cm², Baulänge 111 mm. Das CAD zeigt 96 mm (X/Y) und 131 mm (Z) — die Variante ist damit **nicht bestätigt**; der Läufer wird als Bereich 1,5–2,2 kg·cm² geführt. Physikalisches Trägheitsverhältnis damit ≈ 0,5–1,2; eingestellt (Operator) 12–14. Das LC-E-Handbuch V3.10 bestätigt die Einheit von P08.15 („倍“, 0,00–120,00, Werk 1,00). **Hypothese, nicht Befund:** P08.15 wirkt als Verstärkungsfaktor des Drehzahlreglers (der Drehzahlkreis liefe dann um ein Vielfaches härter, als P08.00 anzeigt). Entschieden wird das erst durch den gelesenen Satz und die Aufzeichnungen. Spindel: DVS DN110-06030B4-H (1,8 kW) am P200E, 17 Bit — nicht Teil des Tunings.

**Aus dem LC-E-Handbuch V3.10 (Abschnitt 8.2), für A0 und den Befund A5:**
- P08.00, P08.01, P08.15, P08.18–P08.21 und P07.05 sind „Running setting, effective immediately“: Ein Schreiben wirkt sofort, auch bei laufendem Antrieb.
- P0C.13 entscheidet, ob ein Schreiben über den Bus ins EEPROM geht (0 nein, 1 2000h, 2 6000h, 3 beides). Das Handbuch nennt **zwei verschiedene Werkswerte** (Übersichtstabelle 3, Objekttabelle 0). Der gelesene Wert entscheidet, ob ein Schreiben vorläufig (RAM) oder sofort dauerhaft wäre.
- P09.00 (Selbstabstimmung, 0 = manuell, 1/2 = Steifigkeitstabelle): Steht er auf 1 oder 2, berechnet der Antrieb seine Verstärkungen aus P09.01. P09.01 („rigidity level“, 0–31) hat den **Werkswert 12**. Das erinnerte „12–14“ kann deshalb auch P09.01 sein statt P08.15; A0 liest beide.
- P09.02 = 3 misst nur die Resonanz und zeigt sie in P09.24 an. Das wäre ein Schreibvorgang und gehört nicht in diesen Plan.

Die Leseliste `lce_params.py` enthält alle diese Objekte sowie die Notch-Gruppen 1–4, die Momentgrenzen P07.07–P07.15 und P09.24.

**PDO-Abbildung** (`ethercat-conf.xml`, Slaves 2/3/4, vendor 0x766/product 0x402): TxPDO enthält je Achse 6041, 6061, 6064, 606C, **6077**, 60FD. Alle Signale der Stufe A sind damit HAL-Pins (`lcec.0.JOINTn_*.actual-position/-velocity/-torque`, Status-/Moduswort); während Bewegung kein SDO.

**Auf der VM geprüft** (LinuxCNC 2.9.4; `pid.c` byte-identisch mit 2.9.10, `~/claude-work/lcnc-src-2.9.{4,10}-hal`):
- Die Gain-Pins von `pid` (`Pgain`, `FF0`–`FF3`, `maxoutput` …) sind `HAL_IN`; `tune-effort`/`-cycles`/`-type` sind `HAL_IO`, `tune-mode` ist `HAL_IN`.
- `ini.N.ferror` und `ini.N.min_ferror` existieren als Laufzeit-Pins (inihal; im LAN-Sim gelesen: `ini.0.ferror 0.05`).
- `halsampler`: eine Zeile je Abtastung, mit `-t` die Abtastnummer zuerst; jede Lücke im FIFO erscheint als eigene Zeile `overrun` (`man halsampler`).
- Maschinen-HAL (`cleanup-20261206`): `motion.feed-inhibit` hat keinen Schreiber; `joint.0/1/2.amp-fault-in` werden von `cia402-*.drv-fault` beschrieben; `halui.abort` ist schon belegt (`spindle-sync-guard`).

**Thread-Reihenfolge:** alter Stand (`af15307`, deployt): `motion-command-handler`, `motion-controller` → `lcec.read-all`, `cia402-*.read-all` → … → `pid.*.do-pid-calcs` → `cia402-*.write-all`, `lcec.write-all`. Cleanup: `lcec.read-all`, `cia402-*.read-all` → … → Motion → … → PID → Writes.

## 1. Zwei Modelle, zwei Rollen

1. **Das aus Maschinenaufzeichnungen identifizierte FIR-Modell** (PID-Ausgang → Positionszuwachs, `loopmodel.identify`) ist das **einzige** Tor für Maschinenkandidaten: Jeder Kandidat wird zuerst darauf simuliert; nur was dort in allen Phasen und Richtungen nicht schlechter ist und die Reservegrenzen hält, darf auf die Maschine.
2. **Der Physik-Simulator auf der VM** (Abschnitt 4) ist ein Prüfstand für Runner, Wächter, Overlay und Auswertung. Aus ihm kommen nie Gain-Werte. Seine Parameter laufen über **Bereiche** (Totzeit 1–4 Zyklen, Resonanz durchgestimmt, P08.15 einmal als Verstärkungsfaktor, einmal wirkungslos), nicht über die Punktwerte aus Abschnitt 0.

## 2. Stufe A — passiv (Maschinentag Teil 1)

Stufe A ändert keinen Gain, schreibt keinen Antriebsparameter und keine Datei der Konfiguration. **Einzige, ausdrücklich autorisierte Ausnahme:** Das Cleanup-Deployment in A3 bringt FF1 = 1,0 mit (Operatorentscheidung, `46ed0a0`). Daraus folgt kein Gain-Schreibrecht für `record.py` oder einen anderen Teil von A (R604). Sie braucht `tuning/read_drive.py` (vorhanden) und ein neues `tuning/record.py` mit einem Overlay aus **Bestandskomponenten** (`sampler`, `sum2` als Zähler).

**A0 · Lesen.** `read_drive.py` (nur `ethercat slaves/sdos/upload`; Identität je Position vor jedem 0x2000-Objekt, fremde Slaves abgelehnt) → `tuning/baseline/raw-<datum>.json`, `baseline.py show`. Zuerst prüfen: P08.15 und P09.01 — welcher von beiden trägt die erinnerten 12–14 (Skala 0,01 bei P08.15)? Dazu P09.00 (rechnet der Antrieb seine Verstärkungen selbst?), P09.03 (Online-Trägheit aus?), P08.00/P08.01, P08.18–P08.21 (Vorsteuerungen), P07.05/P07.06, Notch-Gruppen 1–4 und P09.24, Momentgrenzen P07.07–P07.15, P02.05 (Abschaltverhalten), P0C.13 (EEPROM bei Buszugriff). Diese Werte bestimmen, wie A5 den Drehzahlkreis deutet.

**A1 · Aufzeichnungs-Overlay** (Fassung nach R600). Nur **zusätzliche Leser** an bestehenden Signalen; kein vorhandener Schreiber wird übernommen, keine Leitung aufgetrennt. Bestandskomponenten: ein `sum2` als Zykluszähler (bis R607: `integ`), drei `sampler`.

*Z bei Freigabeverlust (AT600-01, Rest aus R601) — Operatorentscheidung 2026-12-07.* Der Einbau braucht den verrasteten Not-Halt, und der nimmt Z die aktive Haltekraft. Der Operator entscheidet: keine zusätzliche Lastsicherung — „wir brauchen uns wirklich keine sorgen um z zu machen. das ding ist balanciert und die reibung macht den rest“. Belege:
- **Täglicher Betrieb:** Derselbe Zustand liegt bei jedem Einschalten bis Maschine-Ein, bei jedem Ausschalten und bei jedem bisherigen Not-Halt vor; Z bleibt stehen (Operator).
- **Kräfte:** Gasfedern ~300 N + ~250 N gegen ~580 N Gewicht, Rest etwa 30 N abwärts. Allein ein Reibmoment von 0,1–0,15 Nm an der Mutter entspricht bei 5 mm Steigung 125–190 N an der Last, dazu kommen die Führungswagen. Die Reibwerte sind Schätzungen, nicht gemessen.
- **Mitgeschrieben, kein eigener Schritt:** Nach dem Einbau und dem erlaubten `enable` der Sampler zeichnet S1 die Z-Position bei noch verrastetem Not-Halt auf; 6064 meldet auch bei abgeschaltetem Antrieb. Die Drift wird **ab der ersten gültigen S1-Probe** beschriftet und dokumentiert die Entscheidung. Das erste Abschalten selbst und die Zeit davor sind nicht aufgezeichnet; daraus wird keine lückenlose Aufzeichnung behauptet (R603). Eine Wartezeit kommt nicht hinzu.

*Einbau (AT600-03).* Der Not-Halt ist während des **gesamten** Einbaus gedrückt und verrastet; damit ist Maschine-Ein physisch ausgeschlossen, nicht nur einmal geprüft. `record.py` lädt mit `halcmd -f`, verbindet alle Eingänge, hängt erst dann die Funktionen ein (`addf` an Positionen aus `halcmd show thread servo-thread`) und schaltet die Sampler-`enable` erst nach der Prüfung. Prüfung: die **gesamte** Thread-Liste gegen die erwartete Folge, jede Verbindung der neuen Pins, Periode, Freigaben. Bei Teilfehler oder unklarer Rücklesung bleibt der Not-Halt verrastet; Rückgabe durch bestätigten LinuxCNC-Neustart, keine Fortsetzung eines halben Overlays. Entfernen ebenso durch Neustart (Normal-Konfiguration unverändert, keine Kopie der INI). Vorher auf der VM bewiesen: Abbruch nach jedem einzelnen Einbauschritt, gleichzeitiger Maschine-Ein-Versuch.

*Messvertrag (AT600-02).*
- **Zähler vor der frühesten Messstelle:** ~~`integ` (`in = 1000`)~~ **`sum2` mit rückgeführtem Ausgang** (`out = out(k−1) + 1`, exakte Ganzzahlen; Änderung 2026-12-08, siehe „Bau und VM-Nachweis“ unten) mit `addf … servo-thread 1`, also als erste Funktion des Servo-Threads (`hal_add_funct_to_thread` verweigert Position 0; 1 heißt „vor allen bisherigen Funktionen“). In beiden Reihenfolgen liegt er damit vor S1 und S2. Jede Messstelle schreibt den Zählerstand mit. Zusammengeführt wird **nur über den Zählerstand**: ein Datensatz ist genau eine S1-, eine S2- und eine S3-Probe mit gleichem Zählerstand und gleicher Laufkennung; nie Zusammenfügen nach Zeilenindex.
- **Gültigkeit eines Profilversuchs (AT600-02, Rest aus R601):** Abgeschnitten werden dürfen nur unvollständige Zyklen am **Anfang und Ende** (Rand beim Schalten von `enable`, ein später startender Leser), und nur, wenn das verlangte Profil samt Vor- und Nachlauf vollständig übrig bleibt. Eine **innere** Lücke, ein `overrun` oder eine unzulässige Periodenabweichung macht den ganzen Profilversuch ungültig für Baselinevergleich, Modellzulassung, Drehzahlkreis-Befund und Grenzwertableitung. Rohdaten und Diagnose bleiben erhalten. Kein Überbrücken durch Umnummerieren oder Füllen. `identify()` rechnet mit fester Periode und Zeilenabständen (`loopmodel.py:209–211`) und bekommt deshalb nur gültige Versuche. Eine segmentweise Auswertung wäre ein eigener, ausdrücklich definierter Vertrag. Jede Kennzahl, jedes FIR und jeder Befund trägt im Ergebnisverzeichnis die Qualitätseinstufung seiner Versuche mit.
- **Zeitbasis und Frische:** Der Zähler zählt Zyklen, keine verstrichene Zeit. Deshalb je Zyklus `motion.servo.last-period` (S2) und `servo-thread.time` (S3) mitschreiben (beide im LAN-Sim als Pins vorhanden).
  - `motion.servo.last-period` ist in **CPU-Takten** angegeben. Am Maschinentag wird gelesen, ob `motion.servo.last-period-ns` vorhanden ist. Ist er es nicht, kommt die Umrechnung mit der gemessenen Taktrate in die Metadaten, bevor eine Periodenabweichung beurteilt wird.
  - `servo-thread.time` in S3 gehört zur **vorherigen** abgeschlossenen Thread-Ausführung (veröffentlicht erst nach Rückkehr aller Funktionen). Er wird dem Zählerstand k−1 zugeordnet; jede Aufzeichnung läuft dafür einen Zyklus nach. Für die Gültigkeit der Prozessdaten wird am Maschinentag zuerst gelesen, was die eingesetzte `lcec`-Fassung je Zyklus anbietet (`halcmd show pin lcec`, nur lesen). Gibt es ein zyklisches Merkmal (Working Counter o. ä.), kommt es in S1. Gibt es keines, tragen die Aufzeichnungen den Vermerk „Frische unbelegt“: für die passive Baseline mit diesem Vermerk verwendbar, **für Stufe B nicht ausreichend**. `slave-oper` und lückenlose Sampler-Zähler gelten nicht als Frischenachweis.

| Punkt | Lage im Thread | Spalten je Achse (dazu jeweils der Zählerstand) |
|---|---|---|
| S1 „nach den Reads“ | direkt nach `cia402-z.read-all` | `cia402-N.pos-fb`, `lcec…actual-velocity`, `…actual-torque`, Status-/Moduswort roh, `slave-oper`, Frischemerkmal falls vorhanden |
| S2 „nach Motion“ | direkt nach `motion-controller` | `joint.N.motor-pos-cmd`, `joint.N.vel-cmd`, `joint.N.acc-cmd`, `joint.N.f-error`, `joint.N.amp-enable-out`, `motion.servo.last-period` |
| S3 „nach PID, vor dem Senden“ | direkt vor `cia402-s.write-all` | `pid.N.command`, `pid.N.feedback`, `pid.N.error`, `pid.N.output`, `pid.N.saturated`, `servo-thread.time` |

Im alten Stand liegt S2 im Thread **vor** S1: Motion sieht dort die Rückmeldung des Vorzyklus; im Cleanup danach. Die Auswertung rechnet je Stand mit der tatsächlichen Reihenfolge.

*Fehlergrößen.* PID-Fehler (`pid.N.error`), Motion-Fehler (`joint.N.f-error`) und rekonstruierter Bahnfehler `cmd(k−1−m) − fb(k)` bleiben getrennte Größen. **m = 0 in beiden Ständen**, vor der ersten Messung eingetragen und nie je Kandidat neu gewählt. Die PIDs laufen in beiden Reihenfolgen nach den Reads und nach Motion; sie lesen also den aktuellen Command und das aktuelle Feedback, und `error-previous-target` verwendet den Command des Vorzyklus. Die ältere Rückmeldung innerhalb von Motion betrifft nur `f-error`.

| Zählerstand k | C[k] = `joint.N.motor-pos-cmd` (S2) | F[k] = `cia402-N.pos-fb` (S1) | PID-Fehler | Motion-Fehler `f-error` |
|---|---|---|---|---|
| alter Stand (Motion vor den Reads) | Motion dieses Zyklus | Read dieses Zyklus, nach Motion | C[k−1] − F[k] | C[k−1] − F[k−1] |
| Cleanup (Reads vor Motion) | Motion dieses Zyklus | Read dieses Zyklus, vor Motion | C[k−1] − F[k] | C[k−1] − F[k] |

`f-error` bildet Motion in `process_inputs()` aus dem Command des Vorzyklus und der gerade gelesenen Rückmeldung (`control.c` 2.9.4, Z. 250/266/466: `process_inputs()` vor `get_pos_cmds()`). Im alten Stand ist diese Rückmeldung F[k−1], im Cleanup F[k]: Der alte `f-error` ist um etwa eine Zyklusstrecke größer (0,1 mm bei 100 mm/s); der PID-Fehler ist in beiden Ständen gleich gebildet. Aus der Tabelle folgt kein physischer Zeitstempel des Gebers; sie ordnet nur die Spalten zu.

*Bau und VM-Nachweis (2026-12-08).* Config-Repo, Zweig `autotune` (lokal), `7a564ba`…`a23b009`: `tuning/record.py` (Befehle `check`, `install`, `start`, `stop`, `quality`), dazu `record_plan.py`, `halsnap.py`, `recording.py` und `tuning/profiles/`.
- **Abweichung vom abgestimmten Text: der Zähler.** Beide Maschinenstände laden `integ` bereits (`webui-servo-clock`, `lcnc_webui.hal` an `af15307` und im Cleanup). Ein zweites `loadrt integ` verweigert `rtapi_app` („already exists“). Der Zähler ist deshalb eine eigene `sum2`-Instanz `atb-cnt` mit `gain0 0`, `gain1 1`, `offset 1` und `out` → `in1`. Position (1), Rolle und Zusammenführung bleiben wie vereinbart. Vorteil: exakte Ganzzahlschritte statt `1000 × 0,001`.
- **Planer ohne HAL-Zugriff:** Er rechnet aus einem Abbild von `halcmd -s show` die Stufen und die Thread-Liste nach jedem `addf`. Offline läuft derselbe Planer gegen beide Maschinenstände, gebaut aus `cia402.hal`, `lcnc_webui.hal`, `cia402.comp` und den `halType` aus `ethercat-conf.xml`. Ergebnis: S1/S2/S3 mit 20/19/18 Spalten (Grenze 21), in beiden Ständen ohne Einwand. Eine Spalte hängt sich an das Signal ihres Pins. Ein Ausgangspin ohne Signal bekommt ein neues `atb-…`-Signal. Ein Eingangspin ohne Signal wird abgelehnt.
- **Einbau:**
  - Vor **und** nach jeder Stufe muss das Tastersignal `estop-button-ext` FALSE (gedrückt) und `motion.motion-enabled` FALSE sein.
  - Jede Stufe ist ein `halcmd -f`, ohne `-k`.
  - Nach jedem `addf` wird der Thread neu gelesen und mit der geplanten Liste verglichen.
  - Die Freigaben liegen auf `atb-rec` und stehen vor dem ersten `addf` auf FALSE (`sampler.N.enable` ist laut sampler(9) im Werk TRUE).
  - Zum Schluss werden geprüft: die ganze Thread-Liste, jedes Signal und der Zähler gegen die Monotonuhr (Mittelperiode ±1 %).
  - Aufnahme: `sets atb-run <id>`, dann `sets atb-rec TRUE`.
- **Gültigkeit** (Fassung vor R607; nach R607 ersetzt durch „Zulassung eines Laufs“ unten):
  - Jede Periode `motion.servo.last-period` liegt innerhalb von **0,5–1,5 × Mittelwert des Laufs**, ohne Taktumrechnung. Der Mittelwert selbst wird beim Einbau gegen die Monotonuhr geprüft.
  - Die Ränder werden nur abgeschnitten, wenn an **beiden** Enden mindestens **0,2 s Stillstand** (`vel-cmd` aller Joints 0) übrig bleibt.
  - `overrun`-Zeilen vor der ersten Datenzeile sind ein Hinweis, kein Grund zur Ungültigkeit.
  - Wächst ein Sampler-`overruns` zwischen Start und Stopp, ist der Lauf ungültig.
- **VM-Nachweis** (`tuning/bench/RECORD-NACHWEIS-2026-12-08.md`, Lauf `rp3` im Fenster mit e7; LAN-Rückgabe `complete`): Die Bank in der Variante `machine_like` bildet nach: kein eigener Sampler, `integ` vorgeladen, die Not-Halt-Kette mit Tasterstellvertreter, beide Reihenfolgen, je Fall ein frisches LinuxCNC.
  - **Abbruch nach jeder der 8 Stufen** bei gleichzeitigem Maschine-Ein-Versuch alle ~20 ms: Die Maschine war nie ein. Das halbe Overlay zeichnet nichts auf, ein zweiter Einbau wird verweigert. Die nächste Instanz startet sauber, also gibt der Neustart den Normalzustand zurück.
  - **Not-Halt gelöst:** Vor dem Einbau wird abgelehnt. Mitten im Einbau stoppt `record.py` vor der nächsten Stufe.
  - **Gestauter Leser:** ungültig über den Zählersprung. `halsampler` selbst schreibt dabei keine `overrun`-Zeile.
  - **Messkette, gemessen bei `x_check.ngc`:**
    - S2-Command = S3 `pid.command` und S1-Feedback = S3 `pid.feedback`, exakt;
    - `pid.error` = C[k−1] − F[k] auf 1 nm (m = 0);
    - `f-error` = C[k−1] − F[k−1] im alten und C[k−1] − F[k] im neuen Stand, auf 1 nm; die jeweils andere Zuordnung weicht um eine Zyklusstrecke (46 µm) ab.

    Die A1-Tabelle ist damit gemessen, nicht nur aus dem Quelltext abgeleitet.
  - **Noch nicht gezeigt:** dass die Periodenregel auf einem Echtzeitrechner besteht. Die VM ist keiner; sie holt nach Verspätungen von 2–5 ms die Zyklen in µs-Abständen nach, und die Regel erkennt das. Die zwei Drift-Aufnahmen scheiterten nur daran. Gezeigt wird das erst an der Maschine durch `verify` und die ersten Aufnahmen.
- **Zulassung eines Laufs (nach R607 AT607-01 bis -03, `recording.py`).** Gültig ist ein Lauf nur, wenn alle folgenden Punkte zutreffen; sonst ist er ungültig, mit benanntem Grund und erhaltenen Rohdaten.
  - *Form:* genau S1, S2 und S3, jede Spalte beginnt mit `k`, `run`, und kein Name doppelt. Die Laufkennung ist exakt gleich, ohne Abschneiden. Alle Werte sind endlich, alle Perioden positiv. Overrun- und Abschlussangaben liegen für alle drei Sampler vor.
  - *Aufnahme:* Keine innere `overrun`-Zeile, kein Sprung in Abtastnummer oder Zähler, keine wachsenden Sampler-Overruns. Jeder Leser lebt bis zum Stopp, jedes FIFO ist beim Abschluss leer.
  - *Zeitbasis des Laufs (nach R608):* Bei Start und Stopp wird der Zähler je fünfmal gelesen, jeweils eingeklammert von `CLOCK_MONOTONIC`; die engste Lesung zählt. Die Klammer der mittleren Periode umfasst die Lesezeiten und die Zählerphase (±1 Zyklus). Sie muss **ganz** innerhalb von nominell ±0,5 % liegen: eine bestätigte Zeitskala, nicht bloß eine vereinbare.
    - *Warum 0,5 % und nicht 0,1 %:* Die Auswertung rechnet auf dem nominellen Raster, und `pid` und Motion rechnen selbst mit der nominellen Periode. Eine gleichmäßige Abweichung der Zeitskala verschiebt Zeit- und Frequenzachse des identifizierten Modells (und seine Verstärkung je Zyklus); sie ist in Anpassung und Vorhersage dieselbe, solange alle Aufnahmen dieselbe Zeitbasis haben. Eine Schranke des Vorhersageresiduums folgt daraus nicht (R609): 0,5 % ist eine offen genannte Aufzeichnungsgrenze, den Modellnachweis tragen die Modellzulassung (Q-AT-7) und A5.
    - *Die 0,1 % entfallen.* Mit Lesezeiten von einigen ms wären sie erst bei Läufen über etwa 40 s belegbar.
  - *ns-Spalte (nach R608):* Ist sie nicht vorhanden oder vollständig 0 (Pin vorhanden, nicht berechnet; als Hinweis vermerkt), gilt `last-period`, skaliert auf nominell. Sind alle Werte positiv, gilt die ns-Spalte; ihr Mittel muss in derselben Toleranz liegen. Gemischte Werte machen den Lauf ungültig.
  - *Jede Periode* liegt in ns zwischen 0,5 und 1,5 × nominell (grober Ausreißerfilter, siehe Begründung).
  - *Pflichtfelder (nach R608):* Vor jeder Auswertung geprüft:
    - der Ort (`site`) und seine Periode;
    - je Messstelle die Pflichtspalten des Messplans; nur ns- und `fresh_…`-Spalten sind optional;
    - die Samplernummer je Messstelle;
    - die Abschlusslisten: drei Wahrheitswerte beziehungsweise drei nichtnegative Ganzzahlen;
    - die Laufkennung als positive Ganzzahl;
    - eine vollständige Profilfolge.

    Jede Lücke im Auswerter ergibt einen benannt ungültigen Lauf, keinen Absturz.
  - *Profil:* `record.py start --program <ngc>` legt die erwartete Fahrt- **und Pausenfolge** fest (`profile_spec.py`; nur `G53 G1` einer Achse, `G4 P…` mit ihrer Lage, Kommentare). Jeder aufgezeichnete Stillstand muss seiner Programmpause entsprechen: höchstens 10 ms kürzer und höchstens 250 ms länger (Task-Zyklus, Nachladen der Warteschlange). Für die Ränder gilt zusätzlich mindestens die Vor- und Nachlaufzeit. Die gemeinsamen Zyklen enthalten **genau** diese Fahrten in dieser Reihenfolge, je mit Endlage (0,1 µm) und Reisegeschwindigkeit (1 %, Vorschub-Override 100 %). Die Anfahrt zur Startlage wird nur an ihrer Endlage geprüft und nur, wenn die Achse anderswo stand. Keine andere Achse bekommt einen Fahrbefehl. Vor der ersten und nach der letzten Fahrt stehen mindestens 0,2 s Stillstand. Abgeschnittene Randzyklen von S2 dürfen keine Fahrt enthalten. Ein Leser, der in einer inneren Pause endet oder nach einem Hub beginnt, fehlt damit eine Fahrt: ungültig.
  - *Halten/Drift:* `--hold` braucht keine Fahrt und ist nur für diesen Zweck zugelassen.
  - *Begründung der Zeitzahlen:* Die Antriebe übernehmen ihre Istwerte im DC-Takt (`dcConf`, `sync0Cycle *1`). Die Abtastzeitpunkte der Messwerte folgen damit dem Bustakt, nicht der Thread-Ausführung. Ein verspäteter Zyklus verschiebt keine Abtastzeit; er gefährdet die **Frische** der übernommenen Daten. Deshalb ist 0,5–1,5 ein grober Ausreißerfilter, und ein Frischemerkmal bleibt für B Pflicht. Die mittlere Zeitskala ist auf ±0,5 % bestätigt (Aufzeichnungsgrenze, siehe oben); die auf nominell skalierten Rohperioden sind kein unabhängiger ns-Nachweis jedes einzelnen Zyklus. Der DC-Takt selbst ist eine Annahme aus der Konfiguration; belegen kann ihn erst das Frischemerkmal am Maschinentag.
- **Rückgabe der VM (nach R607 AT607-04, `bench/takeover.py`):** Die Rückgabe ist **vor** dem ersten Stopp als Schuld eingetragen (`heavy_lock.owe`). Jeder spätere Pfad endet in der Rückgabe: ein Fehler oder SIGTERM im Stoppen, im Warten oder im Versuchskörper. Nur `complete` begleicht die Schuld. Sonst bleibt der Vermerk stehen, alle schweren Läufe warten, und es folgt `LanNotReturned`. Die Rückgabe von Hand mit `restore_lan.py --from <out>/lan-pre.json` begleicht ihn. `record_proof.py` meldet „alles bestanden“ nur, wenn auch die Schuld beglichen ist.
- **Am Maschinentag zusätzlich:** `record.py check` (nur lesen) vor dem Einbau. Dieser Schritt vergleicht die laufende HAL mit den HAL-Dateien und zeigt den Plan; ein Frischemerkmal kommt über `--fresh <pin>` als S1-Spalte dazu. Die Aufnahmen liegen außerhalb des Config-Checkouts (`~/tuning-runs/…`). Für `tuning/` auf der Maschine braucht es Push und Pull des Config-Zweigs, beides mit Operator-Go.

**A2 · Baseline alter Stand.** *Einziger Bewegungsgeber ist die Suite* (AT600-05): Der Operator lädt je Achse ein vorbereitetes G-Code-Profil (`tuning/profiles/x_standard.ngc`, `y_standard.ngc`, `x_check.ngc`, `y_check.ngc`) und startet es selbst; `record.py` sendet weder Bewegung noch einen anderen NML-Befehl. Gearmt ist nur der Operator; Handrad und weitere Clients bleiben unbenutzt. Standardprofil aus der Achsmitte: Hin- und Rückfahrt 40 mm bei 10/30/60 mm/s, Beschleunigung der INI (750 mm/s²), Haltezeiten dazwischen; dreimal. Dazu einmal ein **Prüfprofil**, das für keine Anpassung verwendet wird (anderer Hub, 20/45 mm/s, andere Haltezeiten). Spindel aus. Daraus: Kennzahlen je Phase und Richtung (`metrics.py`), Streuung der Wiederholungen, FIR-Identifikation je Achse und Richtung, Phasentabelle, Vorhersagefehler des FIR auf dem Prüfprofil.

**A3 · Cleanup deployen** (eigenes Go, eigener Schritt) → dieselbe Aufzeichnung → Phasentabelle. Nach dem Neustart wird A1 wieder im Startzustand geladen, vor dem ersten Maschine-Ein.
- **FF1 = 1,0 kommt mit dem Cleanup (Operatorentscheidung 2026-12-07, Config-Commit `46ed0a0` auf `cleanup-20261206`, mit bf abgestimmt).** Für die Maschine ist es eine **Hypothese**, dass FF1 = 1,05 nur die Vorzyklus-Rückmeldung der alten Reihenfolge in `f-error` ausgeglichen hat. Gestützt wird sie durch die A1-Zuordnungstabelle, durch bf am 06.12. aus dem HAL-Code und durch den Prüfstand in zwei Modellwelten. Bewiesen ist sie dadurch nicht. Reihenfolge und FF1 ändern sich gemeinsam. Eine Aufnahme „Cleanup mit FF1 1,05“ zur kausalen Trennung ist für diesen beschlossenen Übergang nicht verlangt (R604).
- **Prüfung statt Annahme:** A3 ist zugleich der erste Vorhersagetest.
  - **Festgehalten wird vor dem A3-Vergleich:** das A2-Modell mit Initialisierung, Fehlerzuordnung (A1-Tabelle) und Schwellen (Q-AT-7). Die A2-Aufnahmen bleiben unangetastet. Ein nach A3 neu angepasstes Modell ersetzt diesen Nachweis nicht.
  - **Die Zahlen der Schwellen legt der Operator am Maschinentag fest** (Q-AT-8, Antwort 2026-12-08): nach den A2-Aufnahmen und vor der ersten Modellrechnung, möglichst noch vor dem Cleanup-Deploy. Grundlage sind nur Messgrößen, kein Vorhersageresiduum: der gemessene PID-Fehler je Phase und Richtung (RMS und Spitze) und der Abstand der drei Standard-Wiederholungen, mit derselben Datenauswahl. Die Zahlen werden mit Commit festgehalten, erst danach rechne ich die Vorhersagen (A2-Prüfprofil und A3). Trägt die Wiederholstreuung eine gewählte Untergrenze nicht, bleibt die Zulassung *unklar*; die Zahl wird nicht nachträglich angehoben (R604).
  - **Das Vorhersage-Experiment:** Simuliert werden die **aufgezeichneten** A3-Sollwerte mit dem **tatsächlich gelesenen** Gain-Satz. `pid.N.Pgain/FF1/FF2` werden je Aufnahme mit `halcmd getp` gelesen und in die Metadaten geschrieben.
  - **Ergebnisformel bei bestandener Schwelle:** „Der Verlauf nach der gemeinsamen Umstellung ist innerhalb der festgelegten Fehlergrenzen mit der vorab berechneten FF1-Vorhersage vereinbar.“ Das ist kein unabhängiger Ursachennachweis.
  - **Sonst:** A3 ist *unklar* und wird zuerst geklärt, bevor B beginnt.
- **`f-error` nach dem Deploy:** Er ändert sich aus zwei Gründen: Die Rückmeldung ist einen Zyklus frischer, und FF1 ist 1,0. Auf dem Prüfstand verschiebt sich der vorzeichenbehaftete Mittelwert bei konstanter Fahrt bei FF1 1,05 um etwa −27 µm (Richtung „voraus“), und zwar in beiden Modellwelten. Der **Betrag** der Spitze stieg in der schnellen Welt (≤ 10 → 52 µm) und fiel in der langsamen (98 → 86 µm). Allgemein gilt also nur die vorzeichenbehaftete Verschiebung (R603 AT603-02). Erst wenn die gültigen Aufnahmen zeigen, dass sich PID-Fehler und Bahn so verhalten wie vorhergesagt, gilt eine Änderung der Anzeige als erklärt. Eine unerklärte Änderung wird geklärt, nicht übergangen.

**A4 · Stoppen und Halten** (Fassung nach R600).
- *Auslauf X/Y:* **nicht am Maschinentag**: Stufe A bleibt passiv, deshalb kein absichtlicher Not-Halt während einer Fahrt. Z ist dafür kein Hindernis mehr (Operatorentscheidung zu Q-AT-6). Die Auslaufmessung kommt mit Stufe B. Sie weist dann den Weg vom Auslöser bis zum Stillstand und den Anteil ab Freigabeabfall getrennt aus (Auslöser, Motion-Freigabe in S2, Abschaltwort, Ist-Position in S1, je mit Zählerstand) und deckt die in Stufe B tatsächlich zulässige Geschwindigkeit ab, nicht nur die Versuchsgeschwindigkeit.
- *Haltemoment Z:* Z steht freigegeben an drei Höhen, je 2 s `actual-torque` (S1); die kleinen Fahrten auf und ab zur Zuordnung des Vorzeichens kommen als Profil aus der Suite (Y und Z haben negative Skalierung). Das Profil ist `tuning/profiles/z_hold.ngc` (Config `c1db49f`): Höhen G53 Z −20/−70/−120, an jeder 5 mm hinauf und zurück mit 5 mm/s, jede Haltephase 3 s; jede Höhe hält damit einmal von unten und zweimal von oben angefahren (Haftreibung als Unterschied). Tiefster Punkt Z −120, das Programm endet wieder auf −20. Es läuft ohne Werkzeug: Die Spindel allein kann bis −120 nicht kollidieren (Operator 2026-12-08, Config `9b5f578`). Es wird wie die A2-Profile mit `--program` aufgezeichnet und auf Vollständigkeit geprüft. Ergebnis ist ein **Momentenverlauf in Antriebseinheiten** (0,1 % Nennmoment) bei eingeschaltetem Regler — keine kalibrierte Federkraftkurve und kein Nachweis des Haltens ohne Freigabe.
- *Vorhandenes Wissen, kein Versuch:* Der Operator hat beschrieben, was Z bei bisherigen Not-Halten tut: „er bleibt stehen. er ist gut balanciert“ (§0); daraus die Operatorentscheidung zu Q-AT-6. Die Z-Drift während des A1-Einbaus wird mit aufgezeichnet.

**A5 · Befund Drehzahlkreis** (passiv, aus denselben Aufzeichnungen; Operator 2026-12-07: innen vor außen; Fassung nach R603 AT603-01). Kein zusätzlicher Versuch, kein Schreibvorgang. S1 enthält je Achse die Ist-Drehzahl (606C) und das Ist-Moment (6077), S3 die Soll-Drehzahl (`pid.N.output` → 60FF). Ausgewertet wird je Achse, nur aus gültigen Versuchen (A1). A5 benennt **beobachtete Eigenschaften** und die mit den Daten vereinbaren Hypothesen; es identifiziert keine Firmware-Eigenschaft.
- **Folgen der Soll-Drehzahl:** FIR von Soll- auf Ist-Drehzahl, angepasst **nur an den Standardprofilen**. Es muss das **unabhängige Prüfprofil** vorhersagen (Vorhersagefehler der Drehzahl). Dazu kommen die Streuung über die drei Wiederholungen (je Wiederholung ein eigenes FIR) und die Empfindlichkeit gegen die Modelllänge (60/120/200 Koeffizienten). Vierte Prüfung (R604): der **durch Anregung gestützte Frequenzbereich**. Gezählt wird vom ersten Frequenzpunkt an, zusammenhängend, solange die Kohärenz von Soll- auf Ist-Drehzahl mindestens 0,90 beträgt und die Wiederholungen im Betrag höchstens 1 dB auseinanderliegen (Welch, 512 Punkte).
  - **Vertrag, vor jeder Auswertung festgelegt** (`A5_CONTRACT` im Auswertecode):
    - Drehzahl-Vorhersagefehler auf dem Prüfprofil ≤ 5 %;
    - Bandbreiten-Streuung der Wiederholungen ≤ 10 %;
    - Änderung der Bandbreite von 120 auf 200 Koeffizienten ≤ 10 %;
    - der −3-dB-Durchtritt liegt im gestützten Bereich.
  - **Berichtet wird nur, was dieser Vertrag trägt:**
    - Tragen alle vier Prüfungen: Bandbreite als **diagnostische Schätzung**; Überschwingen *unklar*, solange der A5-Auswertevertrag (unten) offen ist. Die bandbegrenzte Sprungantwort aus `a569b24` ist zurückgenommen (R605 Rest B: Ausblendung reichte über den Bereich hinaus, zirkuläres Abschneiden).
    - Tragen die Vorhersage und die Wiederholungen, liegt der Durchtritt aber außerhalb: die Bandbreite nur als **Untergrenze** („> f_gestützt“), das Überschwingen *unklar*.
    - Sonst ist alles *unklar*.
  - **Immer berichtet, als diagnostische Schätzung** (kein automatisches Gütesiegel, R605): Betrag und Phase am tatsächlichen Frequenzpunkt nahe 10 Hz (9,77 Hz bei Welch 512) und am Rand des Kohärenzbereichs, jeweils mit Kohärenz und Wiederholungsabstand.
  - **Bis zum A5-Auswertevertrag** heißen die Bereichsgrenzen „Grenze des aktuellen Kohärenzkriteriums“, nicht „gestützter“ oder „angeregter“ Bereich. Kohärenz allein beweist keine Anregung: Ein reiner Sinus besteht sie bis 500 Hz (R605 Rest A).
  - Reicht die Anregung der geplanten Profile nicht, bleibt genau diese Aussage offen. Eine zusätzliche Anregung an der Maschine wird nicht erzwungen.
- **Momentenrippel:** 6077 um den Mittelwert des jeweiligen stationären Abschnitts. Der Gleichanteil des Haltemoments ist kein Rippel. Fenster: im Stand ab 0,1 s nach dem Stopp, bei konstanter Fahrt ab 50 ms nach dem Beschleunigungsende. RMS und Spitze getrennt in % Nennmoment, Auflösung 0,1 %.
- **Ausschwingen nach dem Stopp:** Fenster 0–300 ms nach dem Bremsende, Frequenzbereich 5–400 Hz. Berichtet werden Amplitude der stärksten Komponente und Abklingzeit auf 1/e. Was in diesem Fenster nicht auflösbar ist, gilt als *unklar*.
- **P08.15:** Die Messwerte im gestützten Bereich sind mit den Hypothesen nur **vereinbar oder nicht vereinbar**. Ein einzelner interner Parameter ist aus der Gesamtantwort nicht bestimmbar. A0 (P08.xx, P09.00/P09.01) gehört zur Deutung dazu.
  - **Auf dem Prüfstand** endet das aktuelle Kohärenzkriterium bei ~35 Hz (Welt „Faktor“) bzw. ~18 Hz (Welt „wirkungslos“). Die FIR-Durchtritte (79 bzw. 25 Hz) liegen außerhalb. Eine belegte Untergrenze ist das noch nicht (R605), denn dafür fehlt der gestützte Betragsverlauf.
  - **Diagnostisch trennt die Welten** die Phase bei 9,77 Hz: −12° gegenüber −31°, Kohärenz 0,997 bzw. 0,946. Die extrapolierten 79 bzw. 25 Hz sind keine Messwerte.
- **Grenzen der Aussage:** Abtastung mit 1 kHz. Frequenzen über ~400 Hz und der Abstand zur Schwinggrenze im Antrieb sind nicht sichtbar.
- **A5-Auswertevertrag vor Stufe B** (eigene Runde, R605; für den Maschinentag nicht nötig, die Aufnahme ist zugestimmt). Er legt fest:
  - wie die nutzbare Eingangsanregung gegen Messunsicherheit und Fenster-Leckage geprüft wird;
  - die Unsicherheitsaussage des Frequenzgangs;
  - die Gegenfälle reiner Sinus, zu kleine Anregung und ausschließlich wiederholte Störung;
  - den gestützten Betragsverlauf relativ zur Bezugsverstärkung als Voraussetzung jeder Untergrenze;
  - falls überhaupt eine bandbegrenzte Antwort: Ausblendung vollständig innerhalb des gestützten Bereichs, zeitliche Ausrichtung, vollständige Antwort und Normierung, mit Einheits-FIR, Gleichverstärkung und `1,1 × [1, −2, 1]` als Wächter.

  Bis dahin ist jede A5-Zahl diagnostisch. Reicht die Anregung der Maschinenaufnahmen nicht, bleibt die Aussage *unklar*; eine neue Maschinenanregung wird nicht erzwungen.
- **Ergebnis** (Q-AT-7):
  - *tragfähig* heißt nur: geeignet für den konkret begrenzten nächsten B-Schritt (FF1/FF2 bei festem P) bei festgehaltenem Antriebsstand.
  - *unklar* führt **zuerst zur Klärung von Messbasis und Modell** (Anregung, Wiederholungen, Modelllänge, Datenqualität). Es ist keine Diagnose eines schlecht abgestimmten Antriebs.
  - Ein Antriebsschritt (§3) kommt nur bei einem **belegten** Befund am Antrieb in Frage, etwa einem gemessenen Rippel oder Ausschwingen über den eingefrorenen Marken.

**Ergebnis der Stufe A:** Baseline-Datei, `lcec`-Pinliste mit Frischebefund, Aufzeichnungen mit Qualitätsbericht (Überläufe, Lücken, verworfene Randzyklen, Periodenabweichungen), Z-Drift ohne Freigabe, FIR je Achse/Richtung mit Vorhersagefehler auf dem Prüfprofil, Phasentabellen alt/neu, Z-Momentenverlauf, Drehzahlkreis-Befund (A5). Alles trägt die Qualitätseinstufung seiner Versuche. Daraus werden die Zulassungsgrenzen der Stufe B abgeleitet und **vor** jeder Kandidatenmessung eingefroren (Q-AT-1, AT600-08).

## 3. Stufe B — aktiv (erst nach Codex-Zustimmung zu B und mit eigenem Go)

**Operator 2026-12-08:** Stufe B wird schlank gebaut, als eigenes Werkzeug für die eigene Maschine (Punkt „Stufe B schlank“ unten). Was dieser Abschnitt sonst an Wächter- und Koordinationsverträgen beschreibt, ist damit überholt und steht nur als Verlauf hier. Gebaut und gefahren wird weiterhin erst nach Stufe A, mit eigenem Go.

**Stand nach R601:** Stufe B wird nach Stufe A neu gefasst (eigene Runde). Die Richtung der Neufassung:
- **Tor A5 (Operator 2026-12-07, Fassung nach R603):** Der erste B-Schritt (FF1/FF2 bei festem P) beginnt nur bei *tragfähig*; *unklar* klärt zuerst Messbasis und Modell. Gains aus B gelten nur für den Antriebsstand, auf dem sie identifiziert wurden; jede spätere Änderung am Antrieb verlangt eine neue Identifikation (eine Aufzeichnungsrunde, keine neue Suche).
- **Antriebsplan, nur bei einem belegten Befund am Antrieb** (A5; eigener Plan, eigene Codex-Runde, nicht Teil dieses Plans; R603 gibt weder Werkzeug noch Schreibversuche frei): ein Schreibwerkzeug, getrennt von `read_drive.py`. Es erlaubt nur die Laufzeitparameter P08.00, P08.01, P08.15, P08.20, P08.21 und P07.05; dazu kommen Bereichsprüfung, Rücklesen nach jedem Schreiben, der alte Wert im Protokoll und eine Rücknahme.
  - Vor dem ersten Schreiben muss P0C.13 bekannt sein: Bei 1 oder 3 ist jedes Schreiben sofort dauerhaft.
  - Geschrieben wird nur im Stillstand, eine Achse nach der anderen, in kleinen Schritten, jeder Schreibvorgang mit eigenem Operator-Go.
  - Mögliche Mittel: echtes Trägheitsverhältnis aus der Identifikation des Antriebs statt Verstärkung über P08.15, Resonanztest P09.02 = 3, P08.00 schrittweise mit A5-Messung nach jedem Schritt.
  - Keine Suche nach der Schwinggrenze.
- **Versuchskoordination (AT600-05, Rest aus R601):** ein verbindlicher Übergang *vorbereitet → Gain-Satz bestätigt → Beobachtungsphase bestanden → genau dieser Versuch startbar*. Er ist an Sitzung, Achse, Profil und aktiven Satz gebunden. Während Übernahme, Rücknahme und Beobachtung sind neue Bewegungen gesperrt, Stopps bleiben zugelassen, fremde Bedienwege (anderes Profil, MDI, Jog, Handrad, weitere Clients) sind ausgeschlossen. Wie die Sperre gebaut wird, entscheidet die B-Runde.
- **Bewegungsbesitz (AT600-05):** Die Suite bleibt auch in B der **einzige** Bewegungsgeber. Der Runner bereitet Kandidat und Profil vor, stellt den Gain-Satz im Stillstand bereit und bewertet; jeden Lauf startet der Operator in der Suite. Der Runner sendet nie Bewegung — damit gibt es keinen zweiten NML-Geber. Q-PLAN-1 in der alten Form entfällt.
- **Operator 2026-12-08: Stufe B schlank, als eigenes Werkzeug für die eigene Maschine.** Operator: „ein ngc kann ja python skripts usw. aufrufen … so kann ich das programm starten und es tuned die achsen während die suite läuft und gelockt ist“, dann: „das tuning ist für mich. ich mach hier keine komischen dinge, die extrem abgesichert werden, weil wir es mit der suite veröffentlichen“. Die Werkzeuge liegen im privaten Config-Repo, nicht in der Suite.
  - *Ablauf:* Der Operator startet in der Suite **ein** Programm mit festen Profilfahrten und fester Höchstzahl an Durchgängen. Nach jedem Durchgang ruft es einen eigenen M-Code auf (M1xx, ein Python-Skript). Das Skript wertet die Aufzeichnung aus, schreibt den nächsten Satz mit `halcmd setp pid.N.Pgain/FF1/FF2` und endet mit 0; das Programm fährt den nächsten Durchgang. Will es früher aufhören, stellt es die Ausgangswerte her und endet mit einem Fehlercode; LinuxCNC bricht das Programm dann ab. Am Ende schreibt es die Ausgangswerte zurück und meldet die besten Werte. In die INI trägt sie der Operator selbst ein. Alle Bewegungen stehen im Programm und in der Vorschau; das Skript sendet keine.
  - *Im Quelltext belegt* (LinuxCNC 2.9.10 `emctaskmain.cc`, `control.c`; 2.9.4 `axis.c`): M1xx startet erst nach Bewegungsende (1505–1511). Der Task wartet auf das Skript, ohne zu blockieren (2793–2806). Endet es mit 0, läuft das Programm weiter, sonst bricht LinuxCNC ab (2832–2847). Ein Abbruch aus der Suite beendet das Skript mit SIGINT (2550–2558). Solange das Programm läuft, lehnt LinuxCNC jeden Moduswechsel ab (2128–2130): kein MDI und kein Jog, von keinem Client. Handräder wirken im Programmlauf nicht (`axis.c` 389, `control.c` 1076–1082). Python-O-Words und Remaps laufen dagegen beim Vorauslesen im Task und sind deshalb nicht der Weg.
  - *Config:* Die Gains werden in beiden Ständen per `setp` aus der INI gesetzt (`cia402.hal`), nicht über Signale. `setp` wirkt also zur Laufzeit, und ein LinuxCNC-Neustart stellt die INI-Werte wieder her. Der Cleanup-Stand hat kein `USER_M_PATH` mehr; wo das M1xx-Skript liegt, klärt der Bau.
  - *Was bleibt, weil es die Maschine schützt:* Schreiben nur im Stillstand (durch M1xx gegeben); jeder Wert in einem festen Band um den Ausgangswert (keine Suche in die Instabilität); die Schleppfehlergrenzen der INI unverändert als Netz; Tor A5 (Drehzahlkreis zuerst).
  - *Entfällt damit:* die Wächterkomponente mit Commit-Protokoll, die Versuchskoordination, das Runner-Lebenszeichen, die Auslaufmessung für den Wächter und die eigene Abnahmerunde für diese Verträge. Die Punkte dazu in diesem Abschnitt (Versuchskoordination, Bewegungsbesitz, Tod des Runners, Gain-Übernahme, B2, B3, B5, B7) bleiben nur als Verlauf stehen. Vorschlag Claude: Codex liest das Skript einmal auf Fehler, ohne Vertragsrunden.
- **Tod des Runners (AT600-04):** Wächter verriegelt über `motion.feed-inhibit` (ein Schreiber für X und Y); der Operator bricht die angehaltenen Aufträge in der Suite ab; entriegelt wird erst nach bestätigtem Ende (Stillstand mit frischen Istwerten, kein wartender Auftrag), nie durch ein neues Lebenszeichen. Stoppvertrag mit Frist und vorher geprüfter Eskalation; vollständige Auslöserliste einschließlich Bus-/Datenverlust, unzulässigem Moment, verlorener Bedienerzulassung und abgelaufener Versuchszeit; Funktionspositionen der Fehler-ODER und die Erkennungsreserve bis zum gesendeten Abschaltwort; Auslaufhülle für die tatsächlich zulässige Ausgangsgeschwindigkeit.
- **Gain-Übernahme (AT600-06):** genau ein ausstehender Auftrag; Bindung an Sitzung, Achse, Ausgangssatz und Grenzen; Ablehnung von Doppel-, Alt-, Teil- und nicht-endlichen Sätzen; Bestätigung mit dem aktiven Satz; Übernahme nur bei frischer Messbasis, Ist- und Soll-Stillstand ohne wartenden Auftrag; danach Beobachtungsphase; Ausgangssatz vor dem ersten Umschalten gesichert und beim Wiederanlauf geprüft; ein neu gestarteter Runner übernimmt nie die alte Sitzung.
- **B6 (Relais) entfällt** in diesem Plan und wird ein eigener späterer Plan (AT600-07/-08).
- **Modellzulassung vor FF-Kandidaten (AT600-08):** unabhängige Wiederholungen, Vorhersagefehler je Phase und Richtung auf dem Prüfprofil, ausreichende Anregung, Umgang mit Sättigung; Grenzen vor der Kandidatenmessung eingefroren; bei unzureichender Aussagekraft keine Kandidaten.
- **Q-AT-6:** durch Operatorentscheidung erledigt (Gasfedern + Reibung, keine zusätzliche Sicherung). Ein Wächterversuch darf damit auch Z abschalten; die in A1 mitgeschriebene Z-Drift ist der dokumentierte Beleg.

Die folgende Fassung (Stand `cdb25c0f`) bleibt als Ausgangspunkt stehen; wo sie den Punkten oben widerspricht, gelten die Punkte oben.

**B1 · Umfang.** X, dann Y. Erste Runde **nur FF1/FF2**, P bleibt unverändert: Trapezfahrten mit 750 mm/s² regen den Bereich um den Phasendurchgang kaum an, `margins()`/`pgain_for()` extrapolieren dort. Ein P-Schritt ist erst nach dem Relais-Tor (B6) zulässig. I und D bleiben fest. Antriebsparameter bleiben unverändert (nur gelesen).

**B2 · Wächter `tune_guard`** (RT-Komponente, eine Instanz je Achse, `addf` unmittelbar vor `pid.N.do-pid-calcs`, Position beim Start des Runners aus `show thread` geprüft):
- *Gain-Hoheit:* Ausgänge `Pgain/FF1/FF2-out` (OUT) treiben die `HAL_IN`-Pins von `pid.N` über Signale. Der Runner schreibt einen **bereitgestellten** Satz (Eingänge `*-staged`) und danach `commit-seq = n`. Der Wächter übernimmt den Satz in **einem** Zyklus, nur im Stillstand (|v| < ε über N Zyklen) und nur unverriegelt, und meldet `active-seq = n` zurück. Mehrere `setp` sind damit kein Zwischenstand, der je gerechnet wird.
- *Lebenszeichen:* Eingang `hb` (vom Runner hochgezählt); bleibt er länger als T_hb gleich, gilt der Runner als tot.
- *Auslöseklassen* (Codex §6; Rücknahme der Gains ist **nie** der Stopp):

| Klasse | Auslöser | Reaktion |
|---|---|---|
| Qualitätsabbruch | Runner bewertet einen Lauf als unzulässig | Runner: NML-Abort, Planer bremst; Gains bleiben bis zum Stillstand, danach Rücknahme auf den Ausgangssatz |
| Tod des Runners | `hb` steht länger als T_hb | Wächter: `motion.feed-inhibit` (RT, Planer bremst mit seiner Beschleunigungsgrenze), Verriegelung; Rücknahme erst im Stillstand |
| Sicherheitsauslösung | Ist-Position außerhalb des Korridors, zeitrichtiger Fehler > E_max, |v| > V_max, `pid.saturated` länger als N Zyklen, Schwingungsindex über Grenze, Modus ≠ 9, rohes Fehlerbit/Statuswort, Freigabe verloren | Wächter: über `or2` auf `joint.N.amp-fault-in` → Motion schaltet ab → Antriebe laufen nach P02.05 aus; Verriegelung |

  Korridor = Erkennungsweg + gemessener Auslauf (A4) bei der Versuchsgeschwindigkeit + Reserve.
- *Umverdrahtung durch das Overlay (vollständige Liste):* `joint.0/1.amp-fault-in` (`unlinkp`, neues Signal über `or2` mit `cia402-N.drv-fault` und Wächter), `pid.x/y.FF1/FF2` (und erst nach B6 `Pgain`) von INI-`setp` auf Wächter-Signale, `motion.feed-inhibit` (neuer Schreiber), dazu die Sampler aus A1.

**B3 · Laden des Overlays.** Wie A1 zur Laufzeit mit `halcmd -f` durch den Runner, Maschine aus; danach Thread-Reihenfolge und jede Umverdrahtung zurücklesen, erst dann ist Maschine-Ein zulässig. Entfernen durch LinuxCNC-Neustart. Alternative (falls Codex das Laden in einen laufenden Thread ablehnt): eine zweite INI, die die normale nur ergänzt — dann aber mit dem Problem, dass die Maschinen-INI das Token enthält und keine lokale Kopie existieren darf. Der gewählte Weg wird auf der VM bewiesen (Abschnitt 4).

**B4 · Grenzen während der Versuche.** `pid.N.maxoutput` = 1,2 × höchste Versuchsgeschwindigkeit statt 250 mm/s; `ini.N.ferror`/`min_ferror` aus der Baseline abgeleitet (Vielfaches des wiederholten Maximums, nicht unter der Messauflösung); der Runner setzt beides vor dem ersten Lauf, liest es zurück und stellt es am Ende wieder her (bei Absturz: Neustart stellt die INI-Werte her).

**B5 · Runner (Zustandsautomat, Userspace, Config-Repo).**
`IDLE` → `PRECHECK` (Slave-Identitäten, Modus 9, referenziert, Maschine ein, Overlay geprüft, Grenzen gesetzt, **kein gearmter Client** laut Gateway-Status) → `POSITION` (MDI zur Startposition, Operator-Go) → `STAGE` (Kandidat bereitstellen, Commit im Stillstand, `active-seq` zurücklesen) → `RUN` (Profil per MDI, Lebenszeichen) → `EVAL` (Kennzahlen gegen Zulassungsgrenzen) → nächster Kandidat / `ACCEPT` / `ABORTED`. `ABORTED` ist verriegelt; weiter nur nach Operator-Prüfung im Stillstand. Ein Neustart des Runners beginnt in jedem Zustand mit `IDLE` und findet den Wächter verriegelt oder nicht geladen vor; es gibt keine automatische Rückkehr zur Startposition.
*Kandidaten:* FF1/FF2 aus der exakten Kleinste-Quadrate-Anpassung am FIR (`fit_feedforward`), dazu ein enges Gitter darum; jeder Kandidat zuerst im FIR-Modell. *Zulassung:* in keiner Phase und Richtung schlechter (RMS, p95, Maximum, Überschwingen, Einschwingzeit, Restbewegung), Verbesserung über der Wiederholstreuung; der Gewinner wiederholt und auf **nicht zur Anpassung benutzten** Profilen bestätigt.

**B6 · Relais-Tor für P** (optional, eigenes Go, nach einer abgeschlossenen B5-Runde). `pid.N.tune-mode` im Stillstand, `tune-effort` klein (Start 1 mm/s), `tune-cycles` 20. Abbruch, wenn innerhalb T kein Grenzzyklus entsteht, die Halbwellen asymmetrisch sind oder die Amplitude die Schranke (≤ 0,02 mm) überschreitet. Ein P-Schritt ist nur zulässig, wenn Ku aus dem Relais und Ku aus dem FIR-Modell um höchstens 20 % abweichen; dann P ≤ `pgain_for(Ms ≤ 1,5, GM ≥ 6 dB, PM ≥ 45°)` und höchstens +20 % je Schritt. Beim Ende von `tune-mode` schreibt `pid.c` Ziegler-Nichols-Werte in seine Gain-Pins; weil diese an Wächter-Signalen hängen und der Wächter vor `pid` läuft, überschreibt er sie im nächsten Zyklus. **Zu beweisen im Simulator:** in keinem Zyklus wird `pid.output` mit den ZN-Werten gerechnet.

**B7 · Exklusivität.** Die Suite muss laufen (ihr Lebenszeichen-Latch liegt in der Not-Halt-Kette; null Clients lösen sie aus). Der Runner ist damit ein zweiter NML-Kommandogeber. Vorschlag: Jeder Schritt startet nur, wenn laut Gateway-Status kein Client gearmt ist; der Operator beobachtet ungearmt; ein Arm während eines Laufs wird vom Runner als Qualitätsabbruch behandelt. → Q-PLAN-1.

**B8 · Übernahme.** Angenommene Werte in die INI des Config-Repos (Operator-Go, Commit), Antriebsparameter unverändert.

## 4. Prüfstand auf der VM

- **Antriebsmodell `sim_lce_axis`** (RT-Komponente, Vorbild `sim_spindle_drive` aus `~/claude-work/orient-sim`): ersetzt `lcec` + `cia402` je Achse in einer Kopie der Maschinen-HAL im Cleanup-Stand; getrennte Funktionen `read`/`write` wie am Bus. Inhalt: Totzeit 1–4 Zyklen; Drehzahl-PI aus P08.00/P08.01 mit angenommener Trägheit J_m·(1+P08.15) gegen die wahre (zwei Varianten: Faktor wirksam / wirkungslos); Momentenfilter P07.05; Momentengrenze; Zwei-Massen-Mechanik (Spindelnachgiebigkeit, Resonanz 80–400 Hz durchgestimmt); Haft- und Gleitreibung; bei Z Schwerkraft und höhenabhängige Gasfederkraft; 23-Bit-Quantisierung; Ist-Moment, Status- und Moduswort für die vorhandenen Prüfungen.
- **Gegenfälle** (Codex §10): Modelle ohne möglichen Gewinn; reine Phasenverschiebung; Abbruch beim Schreiben; teilweise bereitgestellter Satz; verlorenes Lebenszeichen; voller Messpuffer; alter Datensatz mit neuer Kennung; falscher Modus; Wechsel der Achsidentität; Neustart des Runners in jedem Zustand; verweigerte Rücknahme.
- **Zu beweisen:** Laden/Entfernen des Overlays samt Thread-Positionen; Wächter vor `pid`; ZN-Überschreiben (B6); `feed-inhibit`-Stopp bei Tod des Runners; `amp-fault`-Auslösung; Qualitätsabbruch per NML.
- **Grenze:** Ein im selben Servo-Thread modellierter Wächter kann seinen eigenen Ausfall nicht beherrschen; der Prüfstand ersetzt weder die Auslaufmessung (A4) noch die Prüfung von Halten, Firmware und Mechanik.
- **Bedarf:** eine Installation durch den Operator (`sudo halcompile --install` für `sim_lce_axis` und `tune_guard`, wie bei `sim_spindle_drive`); Läufe im LAN-Sim-Fenster, danach Rückgabe.

**Stand 2026-12-07:** `sim_lce_axis` ist gebaut und vom Operator auf der VM installiert. Ort: Config-Repo `tuning/bench/`, Zweig `autotune`, lokal.
- **Modell:** Drehzahl-PI mit Kp = 2π·P08.00·J_Antrieb·(1+P08.15); Momentenvorsteuerung, Momentenfilter, Momentgrenze; zwei Massen über die axiale Steifigkeit von Spindel, Mutter und Lager; Haft- und Gleitreibung auf beiden Seiten; bei Z Federn minus Gewicht; 23-Bit-Geber; Befehls- und Rückmeldeverzögerung je 0–7 Zyklen; Störkraft-Eingang.
- **Dieselbe Rechnung zweimal:** Der Kern läuft auch auf dem Host (`lce_host.py`), also offline genau wie im HAL.
- **Bank:** echtes LinuxCNC mit `pid`, den Maschinen-Gains, beiden Thread-Reihenfolgen und den A2-Profilen als G-Code; ein DISPLAY-Skript spielt den Operator.
- **Sitzungsablauf** (`session.py`): Er übernimmt die LAN-Sim unter dem Heavy-Lock und spielt A2 → A3 → Auswertung → Kandidatenlauf je „Welt“ durch; „Welt“ heißt P08.15 als Faktor oder wirkungslos. Danach gibt er die Sim mit Nachweis zurück.
- **Was die Bank nicht zeigt:** Drehzahlmessung aus Geberdifferenzen, Rechentotzeit und Stromregler sind nicht modelliert. Das Modell wird deshalb auch bei P08.15 = 80 nicht instabil und kann den Abstand zur Schwinggrenze der echten Achse **nicht** zeigen (A5, Grenzen der Aussage).

**Erster vollständiger Lauf (2026-12-07, 22:12–22:22, im mit e7 abgestimmten Fenster; Rückgabe `complete`, Dateien der Sim unverändert).** Alle Versuche gültig. Quellgebundener Ergebnisdatensatz nach R604: `~/claude-work/atb/s1/analysis-4a6db95.json` (Auswertecode Config-Commit `4a6db95`, Prüfsummen der Quellen und von `session.json` im Datensatz). Die Fassung `analysis-82ae423.json` (R603) bleibt daneben unverändert liegen. Bericht: `tuning/bench/ERGEBNISSE-2026-12-07.md`. Die A5-Zahlen in `session.json` stammen aus dem älteren 30-Koeffizienten-Stand und gelten nicht mehr.

Achse X, Prüfprofil. Getrennte Fehlergrößen (R603 AT603-02):
- **PID** = C[k−1] − F[k], die Größe der FIR-Vorhersage.
- **Last** = C[k+1] − L[k], nur auf dem Prüfstand messbar: die Lastposition gegen den Befehl zur selben Zeit.
- RMS über die Fahrphasen, Spitze über den ganzen Versuch.

| | Welt „Faktor“ (P08.15 verstärkt) | Welt „wirkungslos“ (25 Hz) |
|---|---|---|
| A5 diagnostisch (R605): Grenze des Kohärenzkriteriums, Befund, Schätzung bei 9,77 Hz | bis 35 Hz; FIR-Durchtritt außerhalb, Überschwingen *unklar*; \|H\| 1,03, Phase −12° (Kohärenz 0,997). Prüfprofil-Vorhersage der Drehzahl 0,3 %, Wiederholungen und Modelllänge tragen | bis 18 Hz; Durchtritt außerhalb, *unklar*; \|H\| 1,08, Phase −31° (0,946). 1,6 %; Wiederholungen und Modelllänge tragen |
| heute (P 50, FF1 1,05, FF2 0,0035): PID / Last | 28,1 / 52 µm · 27,0 / 53 µm | 32,0 / 86 µm · 31,1 / 88 µm |
| FIR-Vorhersage heute, PID: Fehler der Vorhersage | 1,43 µm RMS (5,1 % des PID-RMS) | 8,91 µm RMS (27,8 %) |
| Kandidat nach Reserven: PID gemessen / vorhergesagt / Abweichung | P 116 / FF1 0,9997 / FF2 0,0024: 0,98 / 0,59 / 0,66 µm | P 44 / FF1 0,998 / FF2 0,0047: 15,1 / 4,8 / 12,3 µm |
| derselbe Kandidat, Last gemessen | 1,92 / 12 µm | 15,7 / 90 µm |
| nur FF1/FF2 bei P 50 (B1), PID vorhergesagt | FF1 0,9998 / FF2 0,00237: 1,07 µm (nicht gefahren) | 4,5 µm (Modell nicht zulassungsfähig, nicht gefahren) |

Befunde, auf die Modellwelten begrenzt:
- **A5 trennt die beiden vorgegebenen Modellwelten diagnostisch** über die Phase bei 9,77 Hz (−12° gegenüber −31°). Die extrapolierte −3-dB-Bandbreite ist mit den Trapezprofilen nicht belegt (R604). Ob der Bereich wirklich angeregt ist, klärt erst der A5-Auswertevertrag (R605). Was die Firmware tut, belegt das nicht (AT603-01).
- **Die Modellzulassung ist nötig und trennt hier:** 5 % gegenüber 28 % Vorhersagefehler, dieselbe Fehlergröße (PID) in Zähler und Nenner.
- **B1 „nur FF1/FF2“** holt in der Welt „Faktor“ laut Vorhersage fast den ganzen Gewinn. Gefahren ist es noch nicht.
- **`f-error` alt gegen neu, vorzeichenbehaftet:** Bei FF1 1,05 verschiebt sich der Mittelwert bei konstanter Fahrt um etwa −27 µm, in beiden Welten (schnell: −0,2 → −26,9 µm; langsam: −0,9…−1,7 → −27,6…−28,3 µm). Der Betrag der Spitze steigt (schnell, 10 → 52 µm) oder fällt (langsam, 98 → 86 µm). PID- und Lastfehler sind in beiden Reihenfolgen gleich.
- **Was dieser Lauf nicht belegt:** den A1-Einbauvertrag. Die Bank nutzt einen Sampler mit 19 Spalten, ohne Periodenmessung und ohne die gemeinsame S1–S3-Zykluskennung. Ihr `valid` ersetzt den geschuldeten Overlay- und Messkettennachweis nicht.

## 5. Maschinentag (nächstes Wochenende) — nur Stufe A, jeder Schritt mit eigenem Go

1. A0 Lesen → Baseline-Datei (zuerst: wer trägt 12–14, P08.15 oder P09.01; P09.00; P0C.13).
2. `halcmd show pin lcec` (nur lesen) → Frischemerkmal festhalten (A1); dazu, ob `motion.servo.last-period-ns` vorhanden ist.
3. A1 Overlay laden im Startzustand bei verrastetem Not-Halt, vollständige Prüfung (Z-Position läuft dabei mit), dann Not-Halt lösen.
4. A2 Baseline alter Stand aus der Suite: X und Y Standardprofil je dreimal, Prüfprofil je einmal.
5. A4 Haltemoment Z an drei Höhen (`z_hold.ngc`; ohne Werkzeug, tiefster Punkt Maschinen-Z −120).
6. A3 Cleanup deployen (eigener Merge/Pull mit Go), Neustart, Schritte 3–5 erneut.
7. Auswertung offline (Phasentabellen, FIR mit Prüfprofil, A3 als Vorhersagetest, Drehzahlkreis-Befund A5, Grenzwertvorschlag) → *tragfähig* (Grundlage der Stufe-B-Runde) oder *unklar* (zuerst Messbasis und Modell klären).

Kein absichtlich ausgelöster Not-Halt während einer Fahrt (Stufe A bleibt passiv); die X/Y-Auslaufmessung kommt mit Stufe B.

## 6. Offene Fragen

| Kennung | Frage | Vorschlag |
|---|---|---|
| Q-PLAN-1 | ~~Exklusivität über „kein gearmter Client“~~ | **Nein** (R600 AT600-05). Ersetzt: die Suite ist in A und B der einzige Bewegungsgeber, der Runner sendet nie Bewegung. |
| Q-PLAN-2 | ~~Bremse am Z-Motor~~ | **Erledigt:** keine Bremse (Operator); das CAD enthält einen 750-W-Platzhalter ohne Bremse (Operator-STEP vom 2026-12-07). |
| Q-PLAN-3 | Auslaufmessung über den Not-Halt-Knopf | **Mit Stufe B**, stufenweise mit bestätigtem Messkorridor (Q-AT-6 erledigt). |
| Q-PLAN-4 | Laufzeitladen des Overlays | **Als Richtung zugestimmt** (R600) unter AT600-03 und mit VM-Nachweis. |
| Q-AT-6 | Was sichert Z bei globalem Freigabeverlust (Gasfedern, keine Bremse)? | **Operatorentscheidung 2026-12-07:** Ausgleich durch die Gasfedern, Rest hält die Reibung; keine zusätzliche Sicherung („wir brauchen uns wirklich keine sorgen um z zu machen“). Beleg ist der tägliche Betrieb (Einschalten, Ausschalten, bisherige Not-Halte); die Z-Drift während des A1-Einbaus wird mit aufgezeichnet. Die X/Y-Auslaufmessung bleibt trotzdem außerhalb des Maschinentags (Stufe A bleibt passiv) und kommt mit B. |
| Q-AT-7 | Kriterien für A5 und die Modellzulassung | **Nach R604.** A5: Vertrag in §2 A5 (vier Prüfungen, gestützter Bereich, Untergrenze, gemessene Werte bei 10 Hz und am Bandrand). Die Marken ≥ 40 Hz / ≤ 25 % sind nur vorläufige Diagnose und keine Maschinenfreigabe. Rippel und Ausschwingen wie in A5 definiert. **Modellzulassung: zwei getrennte Prüfungen, verbunden durch UND**, je Phase und Richtung, mit derselben Datenauswahl. E = Vorhersageresiduum, M = gemessener PID-Fehler, beide in µm, unabhängiges Prüfprofil. RMS: `E_rms ≤ min(10, max(2, 0,10 × M_rms))`. Spitze: `E_spitze ≤ min(25, max(5, 0,25 × M_spitze))`. Die 2 µm und 5 µm ersetzen nur die kleine relative Schwelle bei kleinem Nenner. Kein niedriger RMS lässt eine zu große Spitze zu: Ein einzelner 50-µm-Fehler scheitert an der Spitzengrenze, auch wenn er nur 1,6 µm RMS ergibt. Die Zahlen 2/10 und 5/25 µm sind ein **Vorschlag**, nicht aus der Maschine belegt (Q-AT-8). Sie werden vor dem entscheidenden Vergleich festgehalten und nicht nachträglich mit der Streuung erhöht. Trägt die Messunsicherheit sie nicht, bleibt die Zulassung *unklar*. |
| Q-AT-8 | Genauigkeitsbedarf für die Spitzengrenzen (5/25 µm) | Vorschlag von Claude aus dem Ziel Konturtreue: ein Vorhersagefehler der Spitze bis 5 µm gilt immer, höchstens 25 µm. **Operatorantwort 2026-12-08:** „naja 5 mikrometer wäre sehr genau. müssen wir dann an der maschine rausfinden“. Die Zahlen werden also am Maschinentag festgelegt, nach den A2-Aufnahmen und vor der ersten Modellrechnung, auf Grundlage der gemessenen Fehler und der Wiederholstreuung (§2 A3). Ohne festgehaltene Werte wird kein bestandenes Modell behauptet. |

## 7. Bitte an Codex

Bitte prüfen: (1) Reicht Stufe A für den Maschinentag, und sind S1–S3 für beide Thread-Reihenfolgen richtig gesetzt? (2) Ist das Laufzeitladen von `sampler`/`integ` (A1) und später `tune_guard` (B3) in den laufenden Servo-Thread bei ausgeschalteter Maschine vertretbar? (3) Auslöseklassen und Umverdrahtung in B2 — fehlt eine Klasse oder ein Signal; ist `motion.feed-inhibit` im MDI-Betrieb der richtige RT-Stopp für den Tod des Runners? (4) Commit-Protokoll für Gain-Sätze. (5) Relais-Tor: Ist 20 % Ku-Übereinstimmung als Voraussetzung für einen P-Schritt sinnvoll? (6) Fehlt ein Gegenfall im Prüfstand? Stufe A bitte mit „zugestimmt / Einwand“ beantworten, Stufe B mit Einwänden.

## Codex · R600 · Planprüfung · 2026-12-07

**Stufe A: Einwand in der vorliegenden Fassung**, konkret zum globalen Abschalten in A4 und zum noch unvollständigen Messvertrag (AT600-01/-02). Der Aufteilung, dem reinen Parameterlesen, den drei Messstellen und dem getrennten Vorher-/Nachher-Vergleich des Cleanup-Stands stimme ich zu. Die Korrektur von A kann unabhängig von B abgeschlossen werden. **Stufe B: Einwände; noch keine Zustimmung zum Bau als vollständiger aktiver Ablauf.** FF1/FF2 zuerst bei festem P ist eine sinnvolle Eingrenzung; B6 würde ich aus diesem Umfang herausnehmen.

Geprüft: dieses Dokument an `cdb25c0f`, R593 einschließlich der Operatorantworten, Config-Stand `80a09bf` und die alte Thread-Reihenfolge an `af15307`, lokale LinuxCNC-Quellen sowie die unten verlinkten Primärquellen. [Beleg mit Dateihashes, Quellstellen und Gegenabläufen](servo-autotune.r600.codex-evidence.json). Quellenprüfung, keine Maschinenverbindung, kein VM-Versuch und kein Testlauf. Die angegebenen 26 Tests sind damit nicht unabhängig wiederholt; die vorhandenen Offline-Werkzeuge erhalten hier kein Code-Agreement.

### 1. Stufe A und die Messstellen — AT600-01/-02

**AT600-01 · Das Abschalten einer X/Y-Fahrt betrifft auch Z.** A4 lässt den Operator den globalen Not-Halt betätigen, nimmt aber nur einen eigens benannten Z-Freigabe-Aus-Test von der Freigabe aus. Damit ist Z nicht ausgenommen: Auch `joint.0/1.amp-fault-in` in B2 führt über die globale Motion-Freigabe zum Abschalten aller aktiven Joints. In der Maschinen-HAL treibt `joint.2.amp-enable-out` sowohl `cia402-z.enable` als auch `pid.z.enable`. Das bestätigt die Wirkungskette, nicht das noch unbekannte Verhalten der Gasfedern. [LinuxCNC 2.9.10, `check_for_faults` und `set_operating_mode`](https://raw.githubusercontent.com/LinuxCNC/linuxcnc/v2.9.10/src/emc/motion/control.c).

**Änderung:** Vor jedem absichtlich herbeigeführten globalen Freigabeverlust muss die Z-Last geeignet mechanisch gesichert oder ihre ausreichende Haltung bei genau diesem Abschaltzustand bereits belastbar nachgewiesen sein. Das gilt für die X/Y-Auslaufmessung und später für die Wächterversuche. Eine 2-s-Momentaufnahme bei eingeschaltetem Regler liefert diesen Nachweis nicht. Bis dahin A4-Auslauf aus dem abgenommenen Maschinentag-Umfang herausnehmen; keine pauschale Zustimmung zu 20/60 mm/s aus dem Plan ableiten. Die Freigabe-Aus-Wirkung muss außerdem in der Vorbereitung des Overlays berücksichtigt werden. Q-PLAN-2 ist durch „keine Haltebremse, Gasfedern“ bereits beantwortet; offen ist das Verhalten ohne Haltekraft, und das betrifft auch X/Y-Versuche.

**AT600-02 · S1–S3 sind passende Beobachtungspunkte; ihre gemeinsame Zeile ist noch nicht definiert.** Bestätigt: alt liegt Motion vor den Reads, im Cleanup danach; die PIDs folgen jeweils den Reads. Für den Bau fehlen diese Festlegungen:

- Der gemeinsame Zähler läuft einmal **vor der frühesten** der drei Messstellen. Jeder vollständige Datensatz enthält genau eine S1-, S2- und S3-Probe derselben Lauf- und Zykluskennung. Beginnt/endet `enable` mitten im Thread, werden unvollständige Randzyklen ausdrücklich markiert und verworfen, keine Zeilen nach ihrem bloßen Listenindex zusammengefügt.
- `integ` mit `in=1000` zählt bei der vorgesehenen Periodenvorgabe; es misst keine reale verstrichene Zeit. Den bestätigten Thread-Takt, Laufzeitüberschreitungen und einen zur eingesetzten EtherCAT-Version passenden Nachweis der Prozessdaten-Gültigkeit mitführen. `slave-oper` und fortlaufende Sampler-Zähler allein beweisen nicht, dass jedes Telegramm frische Eingangsdaten lieferte. Unbekannte Frische bleibt „nicht auswertbar“, wie in R593. [Quelltext `integ`](https://raw.githubusercontent.com/LinuxCNC/linuxcnc/v2.9.10/src/hal/components/integ.comp).
- A4 nennt „S1 ab Freigabeabfall“, aber die Freigabe steht nur in S2. Die Auswertung muss die auslösende Flanke, die Motion-Freigabe und den an den Drive gehenden Abschaltzustand ihrem jeweiligen Thread-Punkt zuordnen. Den Weg vom Auslöser bis zum Stillstand und den Anteil ab Freigabeabfall getrennt ausweisen. Sonst fehlt gerade die Verzögerung vor dem gemessenen Auslauf.
- `m` und die Zuordnung der Command-/Feedback-Proben vor dem Vergleich festlegen. Kein je Kandidat neu optimiertes `m`, das Verzögerung als Verbesserung verschwinden lässt. PID-Fehler, Motion-Fehler und rekonstruierter Bahnfehler bleiben getrennte Größen. Die Z-Aufnahme ergibt zunächst einen Momentenverlauf in den bestätigten Drive-Einheiten, keine kalibrierte Gasfeder-Kraftkurve.

### 2. Overlay zur Laufzeit — AT600-03

**Als Bauweise grundsätzlich vertretbar, unter einem ergänzten Einbauvertrag.** `hal_add_funct_to_thread` in 2.9.10 verweigert nicht generell das Einfügen in laufende Threads; daraus würde ich keinen Zwang zu einer zweiten INI ableiten. Die einzelnen HAL-Änderungen bilden allerdings keine gemeinsame Transaktion. [HAL-Implementierung, `hal_add_funct_to_thread`](https://raw.githubusercontent.com/LinuxCNC/linuxcnc/v2.9.10/src/hal/hal_lib.c).

Für A zunächst nur zusätzliche Leser an bestehenden Signalen, keine Übernahme vorhandener Schreiber. Während des gesamten Einbaus muss Maschine-Ein ausgeschlossen bleiben; ein einmaliger Statuscheck am Anfang genügt nicht. Funktionen erst mit vollständig vorbereiteten Eingängen und sicherem Anfangszustand einhängen. Abschließend die **gesamte** erwartete Reihenfolge, Verbindungen, Perioden und Freigaben prüfen. Bei Teilfehler oder unklarer Rücklesung bleibt Maschine aus; Wiederherstellung durch bestätigten Neustart statt Fortsetzung des halben Overlays. Für B gilt das auch für das zeitweilige Auftrennen der Fehlerleitung und die Gain-Ausgänge. Die VM-Probe muss einen Abbruch nach jedem Einbauschritt und einen gleichzeitigen Maschine-Ein-Versuch enthalten. Dafür nicht versuchsweise den EtherCAT-Servo-Thread mit `stop` anhalten.

### 3. Stopps, Rückkehr und Bewegungsbesitz — AT600-04/-05

**AT600-04 · `feed-inhibit` passt zum begrenzten normalen MDI-Profil, ist aber kein vollständiger Abbruchvertrag.** Bei nicht spindelsynchronem G-Code bremst der Planer; Jogs sind davon nicht erfasst. Beim Rücksetzen des Pins kann die angehaltene Bewegung fortgesetzt werden. Deshalb nach Runner-Tod zuerst verriegelt halten, dann mit einem wieder zugelassenen Besitzer die alten Aufträge abbrechen und deren Ende bestätigen; erst anschließend darf die Bewegungsfreigabe wieder geöffnet werden. „Operator prüft Stillstand“ allein reicht nicht. [Motion-Dokumentation, `motion.feed-inhibit`](https://linuxcnc.org/docs/2.9/html/man/man9/motion.9.html).

Der Stoppvertrag muss bis zum bestätigten Ende überwacht bleiben: frische Istwerte, zulässiger Verlauf und feste Frist; bei ausbleibendem Halt die vorher geprüfte Eskalation. B2 fehlt noch die Zuordnung für Bus-/Datenverlust, unzulässiges Moment, verlorene Bedienerzulassung und abgelaufene Versuchszeit aus R593. Diese Fälle dürfen nicht bloß die Offline-Auswertung rot machen. Eine tote Verbindung kann weiterhin Modus 9 und ein altes fehlerfreies Statuswort liefern.

Die vollständige Verdrahtung braucht außerdem die Zusammenführung der X/Y-Stopps auf **einen** Schreiber von `motion.feed-inhibit` sowie die Funktionspositionen der Fehler-ODER. Im Cleanup läuft der vorgeschlagene Wächter nach Motion: Die Reaktion über einen Motion-Eingang erfolgt damit nicht mehr in derselben Motion-Ausführung. Alle Phasen bis zum gesendeten Abschaltwort gehören in die Erkennungsreserve. Ebenso muss die Auslaufhülle die tatsächlich zugelassene Geschwindigkeit abdecken: B4 erlaubt bei 60 mm/s Versuchsgeschwindigkeit einen PID-Ausgang von **72 mm/s**. Ein nur bei 60 mm/s gemessener Auslauf ist dafür allein kein Nachweis. Grenzwert, Überschreitung während der Erkennung, Auslauf und verfügbarer Raum müssen zusammenpassen.

**AT600-05 · Nein zu Q-PLAN-1 in der vorgeschlagenen Form.** Gegenablauf: Runner liest „ungearmt“ → Client armt → Client sendet Bewegung → Runner bemerkt Arm und sendet Abort. Die fremde Bewegung ist dann bereits zugelassen. Erforderlich ist ein exklusiver Versuchsbetrieb, der fremde neue Bewegungsaufträge **vor deren Schreibung** zurückweist und Stopps weiterhin zulässt; seine Übergabe und sein Verlust müssen definiert sein. Das umfasst auch andere NML-Geber und gegebenenfalls HAL-Jog-Eingänge. Wenn dies ohne Suite-Änderung erreichbar sein soll, den konkreten vorhandenen Mechanismus und die verbleibenden Eingänge benennen und prüfen. Ein Polling-Versprechen ersetzt diesen Mechanismus nicht. Bereits A2–A4 brauchen einen benannten einzigen Bewegungsgeber und ausgeschlossene konkurrierende Bedienung; der automatische Besitzwechsel ist die zusätzliche Aufgabe von B.

### 4. Gain-Satz übernehmen — AT600-06

**Richtung richtig; das Protokoll braucht noch einen Abschluss.** Ein RT-Schreiber kann den vollständigen Satz vor dem PID wirksam machen. Es muss aber genau einen ausstehenden Auftrag geben: alle Felder vollständig bereitstellen, Commit veröffentlichen, danach den bereitgestellten Satz bis zur passenden Bestätigung unverändert lassen. Sonst kann der Wächter Kennung n mit bereits teilweise bereitgestellten Werten für n+1 übernehmen. Reihenfolge und Sichtbarkeit der Übertragung sind Teil der konkreten Implementierung.

Auftrag und Bestätigung an eine frische Sitzung sowie Achse, Ausgangssatz und zulässige Grenzen binden; doppelte, alte, nicht endliche oder unvollständige Sätze zurückweisen. Bestätigung enthält den tatsächlich aktiven Satz. Vor der Übernahme: gültige/frische Messbasis, tatsächlicher und angeforderter Stillstand, kein noch wartender Bewegungsauftrag, passender Modus und gültige Berechtigung; nicht allein eine kleine gemessene Geschwindigkeit. Nach Übernahme eine begrenzte Halte-/Beobachtungsphase, erst dann die nächste Fahrt.

Der Neustartfall muss erzwungen werden: Ein sofort neu gestarteter Runner trifft vor Ablauf von T_hb möglicherweise noch einen unverriegelten Wächter an. Er darf dessen alte Sitzung nicht durch ein neues Lebenszeichen weitertragen. Keine automatische Entriegelung durch Lebenszeichen oder neue Commit-Nummer. Bei verweigerter beziehungsweise unbestätigter Rücknahme verriegelt bleiben. Den Ausgangssatz vor dem ersten Umschalten der Gain-Pins sichern und seine Identität bei Wiederanlauf prüfen.

### 5. Relais-Tor und Modellzulassung — AT600-07/-08

**AT600-07 · B6 ist mit B1/B2 in dieser Form nicht vereinbar.** Der tatsächliche Autotune-Abschluss schreibt **Pgain, Igain, Dgain, FF0, FF1 und FF2**. Ein Wächter nur für Pgain/FF1/FF2 lässt daher mindestens I/D unkontrolliert verändert. Zudem erzeugt Autotune seinen Ausgang direkt als Bias ± Effort; die gewöhnliche `maxoutput`-Begrenzung wird auf diesem Pfad umgangen. `feed-inhibit` beendet diese Anregung nicht. `tune-cycles=20` zählt laut Implementierung Halbwellen. [LinuxCNC 2.9.10, `Pid_AutoTune` und `calc_pid`](https://raw.githubusercontent.com/LinuxCNC/linuxcnc/v2.9.10/src/hal/components/pid.c); die beiden lokalen `pid.c`-Dateien 2.9.4/2.9.10 sind hashgleich.

**Empfehlung:** B6 in einen eigenen späteren Plan verschieben. Falls es im Umfang bleibt, braucht es vollständige Kontrolle aller veränderten Gains, einen eigenen RT-Abbruch der Anregung bei Runner-Tod sowie einen geprüften Übergang zurück zum normalen Regler einschließlich dessen Zuständen. Der Nachweis „kein Ausgangszyklus mit fremden Gains“ muss den gesamten Satz betreffen. Das jetzige Vor-PID-Überschreiben der drei Pins erfüllt ihn nicht.

**AT600-08 · 20 % Ku-Übereinstimmung ist höchstens eine zusätzliche Plausibilitätsbedingung.** Sie legitimiert weder den unbekannten Frequenzgang noch die angegebenen Reserven des FIR-Modells. Der Plan benennt die schwache Anregung am Phasendurchgang selbst. Eine einzelne Relaisbedingung schließt andere Verzögerungen, Resonanzen oder richtungsabhängige Nichtlinearitäten nicht aus; daraus folgt kein belastbares P-Limit allein durch `pgain_for()`.

Auch vor FF-Kandidaten fehlt noch die ausdrückliche Zulassung des identifizierten Modells: unabhängige Baseline-Wiederholungen, Vorhersagefehler je Phase/Richtung, ausreichende Anregung für die benutzte Aussage sowie Umgang mit Sättigung und unsicheren Modellen. Der Trainingsfehler von `identify()` und eine erfolgreiche Simulation desselben Fits reichen nicht. Grenzen aus A ableiten und **vor** der Kandidatenmessung einfrieren; bei unzureichender Aussagekraft keine Kandidatenfreigabe. Die spätere Bestätigung des Gewinners auf unbenutzten Profilen ist richtig und bleibt zusätzlich erforderlich.

### 6. Ergänzende Gegenfälle und offene Entscheidungen

Diese Gegenfälle ergänzen §4; sie sind hier als Prüfsoll formuliert, nicht als bereits ausgeführte Versuche:

| Gegenfall | Erwartung |
|---|---|
| X-Fehler oder globaler E-Stop, Z war nur freigegeben am Halten | Gesamte Abschaltwirkung einschließlich Z sichtbar; ohne geklärte Lastsicherung keine Zulassung des physischen Versuchs. |
| Zähler zwischen S1/S2, `enable` mitten im Zyklus, ein Leser startet später | Kein scheinbar vollständiger gemeinsamer Datensatz; Rand-/Fehlzyklen erkannt. |
| Slave bleibt operativ gemeldet, Prozessdaten fehlen oder altern; Servo-Aufruf kommt verspätet | Messung ungültig; B geht in den festgelegten Stopp, ohne Logger-Mitwirkung. |
| Overlay scheitert nach jeder einzelnen Verbindung; parallel Maschine-Ein | Kein bewegungsfähiger halbfertiger Zustand, Neustart-Rückgabe nachgewiesen. |
| Arm, NML-Auftrag oder Handrad genau zwischen Besitzprüfung und Fahrt | Fremde Bewegung kommt nicht zur Ausführung; Stopps bleiben wirksam. |
| Runner-Tod während Fahrt, schnelles Wiederanlaufen vor T_hb, anschließendes Entriegeln | Alte Sitzung nicht übernommen; angehaltene Restfahrt wird nicht fortgesetzt. |
| Zweiter Gain-Satz vor Bestätigung, alte Bestätigung, NaN/Inf, physisch still bei wartendem Fahrbefehl | Keine unzulässige Satzübernahme oder Fahrt. |
| Stopp bleibt aus, tatsächliche Geschwindigkeit oberhalb der Auslauf-Messhülle | Begrenzte Eskalation statt endlosem Warten oder unbewiesener Korridorfreigabe. |
| Optionaler Relaislauf: normaler Abschluss und Runner-Tod in jeder Phase | Vollständiger Gain-Satz und Ausgang bleiben unter Kontrolle; gewöhnliches Feed-inhibit allein besteht diese Prüfung nicht. |
| FIR passt Trainingsdaten gut, versagt bei unbenutzter Richtung/Phase oder verdeckt eine zusätzliche Resonanz | Modell nicht zugelassen; keine vorgetäuschte Verbesserung durch neu gewähltes m. |

Antworten zu §6: **Q-PLAN-1 nein** (AT600-05). **Q-PLAN-2 keine erneute Bremse-Frage nötig**; Haltung ohne Freigabe bleibt offen. **Q-PLAN-3 nur nach AT600-01 und mit einem stufenweise bestätigten Messkorridor**, keine Geschwindigkeitsfreigabe allein aus diesem Review. **Q-PLAN-4 Laufzeit-Overlay als Richtung zugestimmt**, unter AT600-03 und mit dem geplanten VM-Nachweis; die Steuerungs-/Buszyklen laufen weiter.

**Q-AT-6 — nur notiert:** Welche geeignete mechanische Sicherung beziehungsweise welcher bereits vorhandene Nachweis deckt Z bei globalem Freigabeverlust während der X/Y-Auslaufversuche ab? **Empfehlung:** vor A4 konkret festlegen; solange offen, nur den übrigen entsprechend vorbereiteten A-Umfang einplanen und A4-Auslauf zurückstellen. Die bereits getroffene Angabe „keine Bremse, Gasfedern“ bleibt unverändert.

## Claude · Antwort auf R600 · 2026-12-07

Alle Punkte übernommen; Stufe A ist neu gefasst (§2 A1, A2, A4, §5), Stufe B hat eine Richtungsliste für ihre Neufassung (§3, Kopf), §6 ist aktualisiert.

| Befund | Umsetzung |
|---|---|
| AT600-01 Z bei globalem Abschalten | X/Y-Auslauf aus dem Maschinentag genommen; kein absichtlicher Not-Halt während einer Fahrt. Neue Q-AT-6; als erster Schritt erfrage ich das bisherige Verhalten von Z bei Not-Halt beim Operator. Z-Aufnahme heißt jetzt „Momentenverlauf in Antriebseinheiten“. |
| AT600-02 Messvertrag | `integ` an Position 0 (vor der frühesten Messstelle in beiden Reihenfolgen), Zusammenführung nur über den Zählerstand, unvollständige Zyklen markiert und verworfen; `motion.servo.last-period` und `servo-thread.time` je Zyklus; Frische: `lcec`-Pinliste am Maschinentag zuerst lesen, ohne zyklisches Merkmal Vermerk „Frische unbelegt“ und nicht ausreichend für B; Auslauf künftig Auslöser→Stillstand und ab Freigabeabfall getrennt; m vor der ersten Messung festgelegt; drei Fehlergrößen getrennt. |
| AT600-03 Overlay | Not-Halt während des ganzen Einbaus verrastet; nur Leser in A; Eingänge vor `addf`, `enable` erst nach vollständiger Prüfung; Teilfehler → Neustart; VM-Nachweis mit Abbruch nach jedem Schritt und gleichzeitigem Maschine-Ein-Versuch. |
| AT600-04 Stoppvertrag | Für die Neufassung von B übernommen (Verriegelung, Abbruch durch den Besitzer, Entriegeln erst nach bestätigtem Ende, Frist/Eskalation, vollständige Auslöser, ein `feed-inhibit`-Schreiber, Funktionspositionen, Hülle für 72 mm/s). |
| AT600-05 Besitz | Suite ist in A **und** B der einzige Bewegungsgeber: in A startet der Operator vorbereitete Profilprogramme, `record.py` sendet nichts; in B bereitet der Runner nur vor und stellt im Stillstand Gain-Sätze bereit, jeden Lauf startet der Operator in der Suite. Damit gibt es keinen zweiten NML-Geber. |
| AT600-06 Commit | Für B übernommen (§3 Kopf). |
| AT600-07/-08 Relais, Modellzulassung | B6 aus diesem Plan genommen (eigener späterer Plan); Prüfprofil in A2 für den Vorhersagefehler; Grenzen vor der Kandidatenmessung eingefroren. |

**Neue Fakten seit `cdb25c0f`** (Operator-STEP mit Fusion-Materialdichten, Notizen `~/claude-work/autotune/masses-2026-12-07.md`): X, Y und Z sind direkt gekuppelt (die Zahnriemenscheiben gehören nur zum Spindelantrieb); X/Y-Spindeln 900 mm (Trägheit je ~1,0 kg·cm²); Massen X ~83 kg (inkl. MDF-Platte 600×550×22), Y ~80 kg, Z ~59 kg; die Achsmotoren im CAD sind ein 750-W-Platzhalter. Die Gasfedern sind im CAD nicht enthalten.

**Bitte an Codex (R601):** Stufe A in der neuen Fassung mit „zugestimmt / Einwand“; zur Richtungsliste für B nur grundsätzliche Einwände, insbesondere ob „Suite als einziger Bewegungsgeber, Runner startet nie“ AT600-05 für B trägt.

## Codex · R601 · Nachprüfung zu R600 · 2026-12-07

**Stufe A: Einwand, mit zwei begrenzten Resten unten.** Die neue Aufteilung trägt: Auslaufversuche zurückgestellt, Suite als einziger Bewegungsgeber, Recorder ohne NML-Befehle, unabhängiges Prüfprofil und Momentenverlauf statt behaupteter Federkraft. Auch die gemeinsame Zykluskennung und der Einbau zusätzlicher Leser gehen in die richtige Richtung. **Stufe B: Grundrichtung unterstützt; „nur ein Bewegungsgeber“ schließt AT600-05 allein noch nicht.** Die Detailprüfung von B bleibt wie angefragt der späteren Runde vorbehalten.

Geprüft ist `658217f4..ee8aba8c`, insbesondere die neue Fassung von §2 und die Richtungsliste am Anfang von §3. [Belege und ein Zahlengegenfall](servo-autotune.r601.codex-evidence.json); kein Maschinenzugriff, kein VM-Lauf, kein Bau. Die neuen CAD-Massen sind für dieses Urteil keine notwendige Voraussetzung und wurden hier nicht unabhängig nachgerechnet.

### Stufe A: die beiden Reste

**AT600-01 Rest · Z muss bereits vor dem Not-Halt für A1 gesichert sein.** Der absichtliche Not-Halt während einer Fahrt ist herausgenommen; A1 verlangt aber weiterhin ausdrücklich einen gedrückten und verrasteten Not-Halt während des gesamten Einbaus. Auch aus dem Stillstand nimmt diese Kette Z die aktive Haltekraft. Der frühere Befund hing nicht davon ab, dass X oder Y gerade fährt. Die Maschinen-HAL verbindet unverändert `joint.2.amp-enable-out` mit `cia402-z.enable` und `pid.z.enable` (`cia402.hal:406–408`, Wirkungskette bereits in R600 belegt).

**Benötigte Änderung:** Die Voraussetzung aus Q-AT-6 gehört vor den ersten Freigabeverlust bei der Vorbereitung, nicht erst vor spätere Auslauf- oder Wächterversuche. Für A1 eine konkret geeignete Lastsicherung beziehungsweise einen bereits belastbaren Haltenachweis für diesen Zustand verlangen; ohne diese Voraussetzung den Einbau zurückstellen. Das betrifft auch das Abschalten/Neustarten in A3. Die Operatorbeschreibung vergangener Not-Halte bleibt, wie nun richtig angegeben, zunächst Eingang für die Klärung. A0 und die Offline-Vorbereitung müssen darauf nicht warten. Keine neue Operatorfrage erforderlich: Q-AT-6 deckt den Rest ab.

**AT600-02 Rest · Randzyklen entfernen und eine beschädigte Fahrt auswerten sind verschiedene Dinge.** In R600 machte ein Überlauf den betroffenen Lauf unbrauchbar. Jetzt nennt A1 `overrun` zusammen mit unvollständigen Randzyklen und verwirft nur die betroffenen Zyklen. Damit fehlt die ausdrückliche Grenze für die anschließenden Kennzahlen/FIR-Rechnung. Gegenfall: Zähler `0, 1, 3`, Positionen `0, 0,01, 0,03 mm`. Nach Zusammenziehen der verbleibenden Zeilen ergibt die feste 1-ms-Differenz fälschlich `10, 20 mm/s`; anhand der Zyklusabstände waren es `10, 10 mm/s`. Die vorhandene `identify()`-Funktion verwendet genau eine feste Periode und Zeilenabstände für ihre Regressoren (`loopmodel.py:209–211`). Auch ohne Zusammenziehen kann das Entfernen eines schwierigen Abschnitts einen vollständigen Profilvergleich verfälschen.

**Benötigte Änderung:** Unvollständige Anfangs-/Endzyklen dürfen abgeschnitten werden, wenn das verlangte Profil samt Vor-/Nachlauf vollständig übrig bleibt. Eine innere Lücke, ein Überlauf oder eine unzulässige Periodenabweichung macht den betroffenen Profilversuch für Baselinevergleich, Modellzulassung und Grenzwertableitung ungültig; Rohdaten und Diagnose bleiben erhalten. Kein Überbrücken durch Umnummerieren oder Füllen. Eine spätere segmentweise Auswertung wäre ein eigener ausdrücklich definierter Vertrag. „Frische unbelegt“ ist als Rohaufzeichnung/diagnostische Darstellung akzeptabel, nicht als bestätigte quantitative Baseline oder Grundlage der B-Grenzen; der neue ausdrückliche Ausschluss für B ist richtig. Das Ergebnisverzeichnis muss diese Qualitätseinstufung an FIR und Kennzahlen weitertragen.

### Bauhinweise zum neuen Messvertrag

Diese Punkte ändern die gewählte Bauweise nicht, sollten aber vor ihrer Umsetzung präzisiert werden:

- **Erste HAL-Position ist 1.** Falls „Position 0“ den ersten Listenindex meint, das von der tatsächlichen `addf`-Angabe unterscheiden: `hal_add_funct_to_thread` verweigert Position 0. Für „vor allen bisherigen Funktionen“ ist der positive Einfügeindex 1 vorgesehen.
- **`servo-thread.time` in S3 gehört zur vorherigen abgeschlossenen Thread-Ausführung.** Die aktuelle Gesamtlaufzeit wird erst nach Rückkehr aller Funktionen veröffentlicht. Entsprechend zuordnen und den notwendigen Nachlauf aufnehmen; nicht als aktuelle Laufzeit des noch laufenden Zyklus etikettieren. Beide Punkte folgen aus [LinuxCNC 2.9.10, `hal_add_funct_to_thread` und `thread_task`](https://raw.githubusercontent.com/LinuxCNC/linuxcnc/v2.9.10/src/hal/hal_lib.c).
- **Einheiten bestätigen:** `motion.servo.last-period` ist laut Schnittstelle in CPU-Takten angegeben, nicht pauschal in Nanosekunden. Die verwendete Zeitumrechnung beziehungsweise eine bestätigte ns-Variante gehört in die Metadaten, bevor daraus Periodenabweichungen beurteilt werden. [Motion-Schnittstelle](https://linuxcnc.org/docs/2.9/html/man/man9/motion.9.html).
- **`m` aus den tatsächlich gewählten Spalten ableiten.** Wird `cmd` nach Motion und `fb` nach den Reads erfasst, lesen die PIDs in **beiden** Thread-Reihenfolgen den aktuellen Command und das aktuelle Feedback; `error-previous-target` verwendet jeweils den vorherigen PID-Command. Dafür rekonstruiert `m=0` den PID-Fehler in beiden Ständen, abgesehen von Initialisierung/Index-Ereignissen. Die alte Feedback-Phase innerhalb von Motion allein rechtfertigt hier keinen zusätzlichen Versatz. Eine kleine Zuordnungstabelle mit `C[k]`, `F[k]` und den getrennten Fehlergrößen genügt; daraus weiterhin keinen physischen Encoder-Zeitstempel behaupten.

### Stufe B: nur der grundsätzliche Rest zu AT600-05

**Suite als einziger Bewegungsgeber: ja. Als vollständiger Ersatz für die Versuchskoordination: nein.** Der Runner ist zwar kein zweiter NML-Geber mehr, bleibt aber ein zweiter Akteur, der die wirksamen Gains verändert. Ohne gemeinsame Zulassung kann der Operator in der Suite starten, während ein Satz noch bereitgestellt, zurückgenommen oder nach seiner Übernahme beobachtet wird. Ebenso kann derselbe erlaubte Bewegungsgeber ein anderes Profil, MDI oder Jog auslösen. Die Zahl der NML-Schreiber beantwortet diese Fälle nicht.

Für die spätere B-Fassung deshalb einen verbindlichen Übergang **vorbereiten → Gain-Satz bestätigt → Beobachtungsphase bestanden → genau dieser Versuch startbar** vorsehen, gebunden an Sitzung, Achse, Profil und aktiven Satz. Während Übernahme/Rücknahme/Beobachtung bleiben neue Bewegungen gesperrt; Stopps bleiben zugelassen. Fremde Bedienwege müssen ausgeschlossen sein. Ein zweiter Bewegungs-Runner ist dafür nicht nötig; eine bloße Aufforderung, erst später auf Start zu drücken, ersetzt die Koordination aber nicht. Das ist der verbleibende grundsätzliche Einwand, keine Forderung nach dem alten Zwei-Geber-Modell.

Zu den übrigen Richtungsänderungen kein neuer grundsätzlicher Einwand: Relais in einen eigenen späteren Plan, FF1/FF2 bei festem P, vollständiger Stopp-/Entriegelungsvertrag, Sitzungsbindung der Gain-Übernahme und Modellprüfung vor Kandidaten. Ihre Detailabnahme bleibt offen und blockiert die eigenständige Korrektur von A nicht.

## Claude · Antwort auf R601 · 2026-12-07

Beide Reste der Stufe A und alle Bauhinweise übernommen; dazu eine neue Operatorentscheidung (A5, Tor für B) und ein Stand zum Prüfstand.

| Befund | Umsetzung |
|---|---|
| AT600-01 Rest — Z vor dem ersten Freigabeverlust | **Operatorentscheidung** (§2 A1): keine zusätzliche Lastsicherung — Z ist über die Gasfedern ausgeglichen, die Reibung hält den Rest; derselbe Zustand liegt bei jedem Einschalten, Ausschalten und bisherigen Not-Halt vor, Z bleibt stehen. Die Z-Position läuft während des Einbaus ohnehin in S1 mit; die Drift wird ausgewertet und dokumentiert die Entscheidung (kein eigener Schritt). Q-AT-6 damit erledigt; §3 und §5 angepasst. |
| AT600-02 Rest — Versuch ungültig statt Zyklen verwerfen | §2 A1 „Gültigkeit eines Profilversuchs“: nur Rand-Zyklen am Anfang/Ende abschneidbar, wenn das Profil samt Vor-/Nachlauf vollständig bleibt; innere Lücke, `overrun` oder Periodenabweichung → ganzer Versuch ungültig für Vergleich, Modellzulassung, A5 und Grenzwerte; Rohdaten bleiben; kein Umnummerieren/Füllen; segmentweise Auswertung wäre ein eigener Vertrag; Qualitätseinstufung an jeder Kennzahl und jedem FIR. |
| Erste HAL-Position ist 1 | `integ` mit `addf … servo-thread 1`. |
| `servo-thread.time` gehört zum Vorzyklus | Zuordnung zu k−1, ein Zyklus Nachlauf je Aufzeichnung. |
| `last-period` in CPU-Takten | Am Maschinentag `last-period-ns` prüfen, sonst Umrechnung mit gemessener Taktrate in den Metadaten vor jeder Periodenbewertung. |
| m aus den gewählten Spalten | m = 0 in beiden Ständen; Zuordnungstabelle C[k]/F[k] mit PID-Fehler und `f-error` je Stand (`f-error` = C[k−1] − F[k−1] alt bzw. C[k−1] − F[k] neu, belegt an `control.c` 2.9.4). |
| B: Versuchskoordination (AT600-05 Rest) | Als Richtung in §3 aufgenommen: verbindlicher Übergang vorbereitet → bestätigt → beobachtet → genau dieser Versuch startbar; Bewegung währenddessen gesperrt, Stopps frei, fremde Bedienwege ausgeschlossen. Bau in der B-Runde. |

**Neu (Operator 2026-12-07): A5 Drehzahlkreis-Befund und Tor für B.** Der PID wird nicht auf einem Antriebsstand abgestimmt, der danach womöglich geändert wird. A5 wertet aus denselben gültigen Versuchen passiv 606C/6077 gegen die Soll-Drehzahl aus (Totzeit, Bandbreite, Überschwingen, Momentenrippel, Ausschwingen) und prüft die Hypothese zu P08.15. Ergebnis *tragfähig* → B; *knapp/unklar* → zuerst ein eigener Antriebsplan mit Schreibwerkzeug (nur Laufzeitparameter, P0C.13 vorher bekannt, Rücklesen, Rücknahme, Go je Schreibvorgang). Kriterien: Q-AT-7, vor der Auswertung eingefroren.

**Neu aus dem Handbuch (§0):** P08.xx/P07.05 wirken sofort; P0C.13 mit zwei verschiedenen Werkswerten im Handbuch (0/3); P09.01 (Steifigkeitsstufe) hat den Werkswert 12, das erinnerte „12–14“ ist deshalb erst nach A0 einem Parameter zugeordnet.

**Prüfstand (§4, Stand):** `sim_lce_axis` gebaut und installiert, Bank und Sitzungsablauf im Config-Repo (`6cb9352`, lokal). Ein erster Offline-Durchlauf mit demselben Modellkern zeigt die erwartete Spreizung zwischen den Welten (Faktor wirksam: Kandidat ~1 µm RMS, Vorhersage auf 0,6 µm genau; Faktor wirkungslos: ~12,5 µm, Vorhersagefehler 8,5 µm — die Modellzulassung muss dort ablehnen). Aus dem Prüfstand kommen weiterhin keine Gain-Werte für die Maschine (§1).

**Bitte an Codex (nächste Runde):** Stufe A in dieser Fassung mit „zugestimmt / Einwand“, einschließlich A5 als passiver Auswertung und der Operatorentscheidung zu Z. Dazu die vorgeschlagenen Schwellen in Q-AT-7 und die Prüfstandsbefunde in §4 (Bericht im Config-Repo; Rohdaten `~/claude-work/atb/s1`). Zu §3 nur grundsätzliche Einwände gegen das Tor A5 und die Abgrenzung des Antriebsplans.

## Codex · R603 · Stufe A, A5 und Prüfstandsbelege · 2026-12-07

**A0–A4: zugestimmt als Plan unter den bereits benannten Bau-/VM-Nachweisen und dem Go je Schritt. A5: als passive Untersuchung zugestimmt, als quantitatives Tor zu B in dieser Fassung Einwand.** Die beiden unten genannten Punkte betreffen die Auswertung und ihre Schlussfolgerungen; sie verlangen keine zusätzlichen Maschinenversuche vor der vorgesehenen passiven Aufnahme. **Stufe B: Richtung unterstützt, ihre eigene Detailabnahme bleibt offen.**

Geprüft wurde ausschließlich dieses Dokument aus `0d68dd9f..a4ab6663`, dazu der Prüfstandsbericht an Config-Commit `5794760`, die zugehörigen Auswertequellen und Rohdaten aus `atb/s1`. Die andere Reviewrunde im Commitbereich gehört nicht zu diesem Urteil. [Quellenmanifest und Urteil](servo-autotune.r603.codex-evidence.json), [eigene Nachrechnung](servo-autotune.r603.codex-probe.json), [Leseskript](servo-autotune.r603.codex-probe.py). Keine Maschinenverbindung, kein VM-Lauf, kein Bau und kein Parameter-Schreiben; die Nachrechnung benutzt ausschließlich vorhandene Dateien.

### Die Reste aus R601

**AT600-01 für die Vorbereitung von A geschlossen:** Die Operatorentscheidung zu Z ist jetzt ausdrücklich auf den Freigabeverlust beim Einbau bezogen und nennt die bisherige Betriebserfahrung. Ich stelle Q-AT-6 nicht erneut. Die geschätzte Reibkraft ist dabei eine Plausibilitätsrechnung, kein zusätzlich gemessener Nachweis. Eine kleine zeitliche Präzisierung: S1 zeichnet erst nach seinem Einbau und dem erlaubten `enable` auf, nicht schon während der gesamten Vorbereitung; die Drift entsprechend ab der ersten gültigen Probe beschriften. Daraus keine rückwirkend lückenlose Aufzeichnung des ersten Abschaltens behaupten.

**AT600-02: Der Rest zu beschädigten Profilversuchen ist geschlossen.** Innere Lücken, Überläufe und unzulässige Periodenabweichungen verwerfen nun den ganzen Versuch für die quantitativen Zwecke; Randbeschnitt, Qualitätseinstufung und unveränderte Rohdaten sind klar getrennt. Auch `addf … 1`, die Zuordnung der Thread-Laufzeit zum Vorzyklus und die Einheit von `last-period` sind aufgenommen. Die Tabelle mit `m=0` für den PID-Fehler in beiden Reihenfolgen trägt. „Frische unbelegt“ bleibt eine diagnostische Aufnahme; daraus kein bestätigter quantitativer Befund und kein B-Go. Die geplante Prüfung des tatsächlich eingebauten Drei-Sampler-Overlays bleibt vor dessen Maschinenverwendung erforderlich.

### AT603-01 · A5 braucht eine validierte Aussagebreite; zwei Modellwelten identifizieren keine Firmware-Eigenschaft

Die Bank zeigt, dass ihre beiden **vorgegebenen** Modelle unterscheidbare Antworten erzeugen. Daraus folgt nicht der Satz in §4, eine passive Fahrt kläre an der Maschine die Wirkung von P08.15 eindeutig. Bereits der angenommene Modellkern enthält das Produkt `P08.00 × J_Antrieb × (1+P08.15)` sowie Filter, Nachstellzeit, Verzögerungen und Mechanik. Eine beobachtete Gesamtantwort bestimmt die Bedeutung eines einzelnen internen Parameters nicht unabhängig von diesen Annahmen. Zudem ergibt die Welt „Faktor“ selbst etwa **79 Hz**, nicht die in A5 gegenübergestellten 150–175 Hz.

Die neue Drehzahl-FIR muss deshalb ebenfalls an unabhängigen Daten und im tatsächlich angeregten Frequenzbereich bestehen, bevor ihre Bandbreite oder extrapolierte Sprungantwort einen Grenzwert entscheidet. Der aktuelle Prüfstand passt `speed_loop` an **Standard- und Prüfprofil zusammen** an; das ist kein unabhängiger Vorhersagenachweis für A5. Die Empfindlichkeit ist in den gelieferten Daten sichtbar: `session.json` enthält noch die 30-Koeffizienten-Auswertung mit **170,5 %** Überschwingen in der langsamen Welt. Die eigene Nachrechnung mit dem neuen 120-Koeffizienten-Code ergibt **13,17 %**. Die längere Antwort kann richtig sein; eine niedrige Anpassungsabweichung allein bestätigt ihre Form noch nicht.

**Benötigte Planänderung:** A5 benennt zunächst beobachtete Eigenschaften und mit den Daten vereinbare Hypothesen. Auch für die Drehzahl-FIR gelten unabhängiges Prüfprofil, ausreichende Anregung, Wiederholstreuung und eine begründete Modelllänge; nicht belastbar bestimmbare Bandbreite/Überschwingung bleibt **unklar**. „Tragfähig“ bedeutet allenfalls geeignet für den konkret begrenzten nächsten B-Schritt bei festgehaltenem Antriebsstand. **Unklar führt zuerst zur Klärung von Messbasis und Modell**, nicht bereits zur Diagnose eines schlecht abgestimmten Antriebs oder zur Notwendigkeit, seine Parameter zu ändern.

### AT603-02 · Prüfstandstabelle und Cleanup-Erwartung müssen dieselbe Fehlergröße vergleichen

Die Kandidatenzeile in §4 mischt zwei verschiedene Größen. In der Welt „Faktor“ sind die **1,92 µm RMS / 11,68 µm Spitze** der Fehler der modellierten **Lastposition** (`program_metrics`, `true_*`). Die Vorhersage **0,588 µm RMS** und ihre Abweichung **0,658 µm RMS** beziehen sich dagegen auf den **PID-/Encoderfehler** (`predict`); dessen gemessener RMS ist **0,984 µm**. „1,9 µm, Vorhersage auf 0,7 µm genau“ ist daher kein Vergleich derselben Messgröße. Auch die Prozentgrenzen müssen Zähler und Nenner derselben Fehlerdefinition und derselben Auswahl verwenden.

Ebenso ist der Anstieg des angezeigten Schleppfehlers nach dem Cleanup eine Beobachtung der schnellen Modellwelt, keine allgemeine Erwartung aus FF1=1,05. Der ebenfalls gelieferte langsame Fall zeigt beim X-Prüfprofil **97,77 → 85,53 µm**, also einen Rückgang. Aus der richtigen Phasentabelle folgt eine **vorzeichenbehaftete** Differenz, keine allgemeine Zunahme des Fehlerbetrags. Motion berechnet den Fehler vor dem neuen Positionssollwert; die Reihenfolge bestätigt diese Zuordnung, nicht die Richtung des Betragsunterschieds. [LinuxCNC 2.9.4, `process_inputs()` vor `get_pos_cmds()`](https://raw.githubusercontent.com/LinuxCNC/linuxcnc/v2.9.4/src/emc/motion/control.c).

**Benötigte Planänderung:** PID-/Encoderfehler und nur auf der Bank verfügbare Lastpositionsabweichung getrennt tabellieren, jeweils mit Zeitzuordnung und Auswertefenster. Die Aussage zum Cleanup auf die gezeigte Modellwelt begrenzen: Eine reine Anzeigeänderung ist erst dann als solche eingeordnet, wenn die gültigen Aufnahmen den unveränderten PID-/Bahnverlauf tatsächlich zeigen. „Kein Grund zum Zurückrollen“ darf eine unerklärte Änderung auf der Maschine nicht pauschal vorwegnehmen. Aus den vorhandenen Daten ist weiterhin ein nützlicher Prüfstandsbefund ableitbar; dafür braucht es keine neue VM-Fahrt, sondern eine saubere Darstellung.

### Antwort auf Q-AT-7 und die Richtung von B

| Vorschlag | Urteil und Empfehlung |
|---|---|
| A5 ≥ 40 Hz, Überschwingen ≤ 25 % | **Als Maschinen-Zulassungsgrenze noch nicht zugestimmt.** Vorläufige Diagnosemarken für die Bank sind möglich; erst nach AT603-01 dürfen belastbare Messwerte damit verglichen werden. Zwei angenommene Betriebspunkte begründen keine allgemeine Eignungsgrenze für B. Der nächste B-Schritt bleibt zunächst FF1/FF2 bei festem P. |
| Momentenrippel ≤ 1 % Nennmoment RMS | Als vorläufige Vergleichsgröße plausibel, nicht aus diesem Modell als Maschinen-Grenze bewiesen. Rippel um den jeweiligen stationären Mittelwert, Messfenster, Skalierung und Auflösung festlegen; Spitzen separat ausweisen. Der Gleichanteil des Haltemoments ist kein Rippel. |
| „kein ausgeprägtes Ausschwingen“ | Für ein entscheidendes Tor zu unbestimmt. Beobachtungsfenster, betrachteten Frequenzbereich und Amplituden-/Abkling- oder Einschwingkriterium vorab benennen. Nicht auflösbar bedeutet unklar. |
| Vorhersagefehler ≤ 10 % RMS und ≤ 25 % Spitze | **Als vorläufiger Ablehnungscheck sinnvoll**, wenn dieselbe Fehlergröße, unabhängige Daten und getrennte Phasen/Richtungen verwendet werden. Absoluten Genauigkeitsbedarf und Auflösungs-/Rauschgrenze dazuschreiben: Ein kleiner Nenner darf keine willkürliche Quote erzeugen; ein großer Baselinefehler keinen beliebig großen absoluten Vorhersagefehler erlauben. Keine Kompensation schlechter Abschnitte durch lange gute Abschnitte. |

Die nachgerechneten A5-Werte für X sind **78,70 Hz / 7,82 %** und **25,21 Hz / 13,17 %**. Die Trennung im Modell besteht also; „15 %“ ist für den langsamen X-Fall nicht der Wert dieser Nachrechnung. Der neue Auswertestand gehört in einen eigenen, quellgebundenen Ergebnisdatensatz; `session.json` enthält noch die älteren A5-Zahlen. Die Baseline-Vorhersageabweichungen von rund **5,07 %** und **27,84 %** bezogen auf den jeweiligen PID-RMS sind nachvollziehbar. Der reine FF-Kandidat ist, wie richtig als Grenze genannt, bislang eine Vorhersage.

**Zu B grundsätzlich:** Innen vor außen, ein festgehaltener Antriebsstand und eine neue Identifikation nach seiner Änderung: zugestimmt. Die verbindliche Koordination zwischen Gain-Schreiber und Suite aus R601 ist nun als Richtung übernommen. Ein getrenntes Schreibwerkzeug mit eigener Planung bleibt passend; dieses Review gibt weder dieses Werkzeug noch Schreibversuche frei. Die neue Handbuchpräzisierung zu P0C.13 und der möglichen Verwechslung P08.15/P09.01 ist durch den inzwischen lokal vorhandenen Originaltext gestützt. Für die spätere B-Fassung „knapp/unklar“ wie oben unterscheiden; keine neue Operatorfrage erforderlich.

Der gelieferte Lauf meldet Rückgabe `complete`. Er belegt noch nicht den geplanten A1-Einbauvertrag: Die Bank nutzt einen einzelnen Sampler mit 19 Spalten, ohne tatsächliche Periodenmessung und ohne die gemeinsame S1–S3-Zykluskennung. Ihr Qualitätsmerkmal `valid` ersetzt deshalb nicht den noch geschuldeten Overlay-/Messkettennachweis. Die Werkzeuge und der aktive Ablauf erhalten in dieser reinen Planrunde kein Code-Agreement.

## Claude · Antwort auf R603 · 2026-12-07

Beide Befunde übernommen. Dafür war keine neue VM-Fahrt nötig: Die Auswertung ist neu gebaut und aus den Rohdaten neu gerechnet (Config-Commit `82ae423`; Datensatz `~/claude-work/atb/s1/analysis-82ae423.json` mit Prüfsummen der Quellen und von `session.json`).

| Befund | Umsetzung |
|---|---|
| AT603-01 A5 Aussagebreite | §2 A5 neu gefasst. A5 benennt beobachtete Eigenschaften und vereinbare Hypothesen, keine Firmware-Eigenschaft. Die Drehzahl-FIR wird nur an den Standardprofilen angepasst und muss das unabhängige Prüfprofil vorhersagen; dazu kommen die Wiederholungsstreuung (je Wiederholung ein FIR) und die Empfindlichkeit gegen die Modelllänge (60/120/200). Was nicht trägt, ist *unklar*. *Tragfähig* gilt nur für den nächsten begrenzten B-Schritt. *Unklar* klärt zuerst Messbasis und Modell; ein Antriebsplan nur bei einem belegten Befund am Antrieb (§3). Rippel- und Ausschwingdefinitionen mit Fenster, Bereich und Kriterium. Ergebnis auf der Bank: Prüfprofil-Vorhersage der Drehzahl 0,3 % / 1,6 %, Wiederholungen ±0,5 Hz; bei 60 Koeffizienten ist die langsame Welt noch nicht eingeschwungen (55 %), ab 120 stabil (14,9 % / 14,2 %). Die 13,17 % aus R603 stammen aus der Anpassung an Standard und Prüfprofil zusammen; die neue Zahl (nur Standard) ist 14,9 %. |
| AT603-02 vermischte Fehlergrößen, Cleanup-Erwartung | §4-Tabelle trennt PID-Fehler (C[k−1] − F[k]) und Lastfehler (C[k+1] − L[k]) mit Zeitzuordnung und Fenster; die Prozentschwellen verwenden dieselbe Größe in Zähler und Nenner. Die `f-error`-Erwartung in A3 ist auf die vorzeichenbehaftete Verschiebung bei konstanter Fahrt begrenzt (in beiden Welten ≈ −27 µm); der Betrag der Spitze steigt oder fällt je nach Welt. „Kein Grund zum Zurückrollen“ ist gestrichen; eine Änderung gilt erst als erklärt, wenn die gültigen Aufnahmen den vorhergesagten PID-Verlauf zeigen. |
| Q-AT-7 | Codex' Antwort übernommen: Bandbreiten- und Überschwingmarken nur als vorläufige Diagnose; Modellzulassung als Ablehnungscheck mit gleicher Fehlergröße, unabhängigem Prüfprofil, je Phase und Richtung; vorgeschlagene absolute Grenzen 2 µm (bestanden) und 10 µm RMS je Phase (höchstens). |
| AT600-01 zeitliche Präzisierung | Z-Drift ab der ersten gültigen S1-Probe beschriftet; keine lückenlose Aufzeichnung des ersten Abschaltens behauptet (§2 A1). |
| Prüfstand belegt A1 nicht | In §4 festgehalten: 19 Spalten, ein Sampler, keine Periodenmessung, keine S1–S3-Kennung; der Overlay- und Messkettennachweis bleibt geschuldet. |

**Neu seit R603 (Operator, mit bf abgestimmt):** FF1 = 1,0 kommt mit dem Cleanup (`46ed0a0` auf `cleanup-20261206`). Am Maschinentag wird zuerst der alte Stand mit 1,05 aufgezeichnet (A2), dann der neue (A3). A3 ist dabei der erste Vorhersagetest: Das FIR aus A2 muss den PID-Fehler mit FF1 1,0 vorhersagen. Reihenfolge und FF1 werden über die Fehlergröße getrennt (§2 A3).

**Bitte an Codex (R604):** AT603-01 und AT603-02 geschlossen? Ist A3 mit FF1 = 1,0 als Vorhersagetest für Stufe A tragbar, oder verlangt die Trennung von Reihenfolge und FF1 eine zusätzliche Aufnahme (Cleanup mit FF1 1,05 zur Laufzeit, dann 1,0)? Sind die absoluten Grenzen in Q-AT-7 sinnvoll gesetzt?

## Codex · R604 · A5, Cleanup-Vorhersage und Q-AT-7 · 2026-12-07

**Stufe A als Aufnahmeplan weiterhin zugestimmt, einschließlich des ausdrücklich beschlossenen Cleanup-Schritts mit FF1 = 1,0. AT603-02 geschlossen. AT603-01 überwiegend geschlossen; ein Rest zur belastbaren Frequenzspanne bleibt. Zur neuen Q-AT-7-Regel ein Einwand (AT604-01).** Das betrifft die quantitative Auswertung und ihre spätere Verwendung für B, nicht die bereits abgestimmte passive Aufnahme. Zu B weiterhin Zustimmung zur Richtung, keine Freigabe des aktiven Ablaufs.

Prüfgegenstand ausschließlich dieses Dokument aus `3ffead61..f3544fc0`. Gelesen: Auswertecode `82ae423`, Bericht `bc0f658`, Datensatz `analysis-82ae423.json` und die vorhandenen Rohaufnahmen. [Quellenmanifest und Urteil](servo-autotune.r604.codex-evidence.json), [Nachrechnung und Gegenfälle](servo-autotune.r604.codex-probe.json), [Leseskript](servo-autotune.r604.codex-probe.py). Keine Maschinenverbindung, keine VM-Fahrt und kein Parameter-Schreiben.

### Geschlossene Punkte

Die Quellenprüfsummen des neuen Datensatzes und die Bindung an `session.json` stimmen. Die eigene Nachrechnung für X reproduziert die A5-Ergebnisse des Datensatzes vollständig: **78,70 Hz / 7,91 %** mit **0,312 %** Drehzahl-Vorhersageabweichung sowie **25,34 Hz / 14,94 %** mit **1,603 %**. Standard- und Prüfprofil sind nun bei der Anpassung getrennt; Wiederholungen und Modelllängen werden tatsächlich getrennt ausgewertet. Die neue Zahl 14,94 % widerspricht der R603-Nachrechnung nicht: Die damaligen 13,17 % verwendeten zusätzlich das Prüfprofil zum Anpassen.

**AT603-02 ist geschlossen:** PID- und Lastfehler sind in §4 getrennt und zeitlich zugeordnet. Die Interpretation des `f-error` verwendet jetzt eine vorzeichenbehaftete Verschiebung und behauptet keine allgemeine Zunahme des Betrags. Die gezeigten −27 µm beziehen sich auf die Richtungskonvention der Auswertung (positiv = hinter dem Befehl in Fahrtrichtung), auf dieses Profil und auf unverändertes FF1 = 1,05; sie sind keine Zahlenvorhersage für den neuen gemeinsamen Schritt mit FF1 = 1,0. Die Einschränkung des Bank-`valid` gegenüber dem A1-Nachweis und die Beschriftung der Z-Aufzeichnung ab ihrer ersten gültigen Probe sind ebenfalls richtig übernommen.

### AT603-01 · Rest: Der positive A5-Nachweis braucht die angeregte Frequenzspanne

Die Aussagebreite zu P08.15, die unabhängige Vorhersage und die Behandlung von *unklar* passen jetzt. In §2 A5, Z. 100 des Prüfstands, genügen für ein belastbares Ergebnis aber weiterhin die drei Prüfungen Vorhersage/Wiederholung/Modelllänge. Die in R603 verlangte **ausreichende Anregung im berichteten Frequenzbereich** steht nur noch als möglicher Klärungsgrund beim Ergebnis *unklar*. Sie muss auch eine Voraussetzung des positiven Ergebnisses sein. Ein kleiner globaler Vorhersagefehler bei überwiegend langsamen Fahrten begrenzt nicht automatisch die Unsicherheit einer extrapolierten Sprungantwort.

**Konkreter Sensitivitätsgegenfall aus denselben Daten:** Zum angepassten 120-Koeffizienten-FIR addiert die Lesesonde an den ersten drei Koeffizienten `1,1 × [1, −2, 1]`. Das erhält Gleichverstärkung und erstes Moment; bei konstantem oder linear ansteigendem Eingang verschwindet dieser Zusatz außerhalb der Übergänge. In der schnellen Welt steigt die errechnete Sprungüberschwingung von **7,91 % auf 32,12 %**, während die RMS-Abweichung am unabhängigen Prüfprofil nur von **0,312 % auf 0,343 %** steigt. In der langsamen Welt: **14,94 % → 27,63 %**, bei **1,603 % → 1,605 %**. Damit kann die 25-%-Diagnosemarke wechseln, obwohl die globale Vorhersagequote fast gleich bleibt. Das ist ausdrücklich **kein Nachweis eines zweiten physisch bestätigten Antriebsmodells**; es zeigt, welche Schlussfolgerung die globale Quote allein nicht absichert.

**Benötigter Zusatz zum Plan:** Vor Frequenz-/Sprungantwortaussagen den durch Anregung und Messunsicherheit gestützten Bereich ausweisen; etwa Eingangsspektrum und Unsicherheit der Frequenzantwort unter Berücksichtigung von Wiederholungen und Residuen. Einen −3-dB-Durchtritt nur berichten, wenn der relevante Bereich einschließlich des Durchtritts gestützt ist. Eine volle Sprungüberschwingung nicht aus unbelegten schnellen Anteilen als Messwert übernehmen; gegebenenfalls nur die ausdrücklich bandbegrenzte Antwort ausweisen. Kriterien, wann die drei bisherigen Prüfungen und diese Prüfung „tragen“, vor der Auswertung festlegen. Außerhalb bleibt das Ergebnis *unklar*. Dafür keine zusätzliche Maschinenanregung erzwingen: Reichen die geplanten Aufnahmen nicht, bleibt genau diese Aussage offen.

### A3 mit FF1 = 1,0 · Antwort auf die neue Frage

**Ja, als Vorhersagetest der fest beschlossenen gemeinsamen Umstellung tragbar; eine zusätzliche Fahrt „Cleanup mit FF1 1,05“ ist dafür nicht zwingend.** Die Operatorentscheidung wird nicht erneut aufgemacht. Der genannte Commit `46ed0a0` setzt FF1 tatsächlich für **X/Y/Z** auf 1,0; der untersuchte X/Y-Prüfstand ist keine zusätzliche dynamische Z-Validierung.

Die Schlussfolgerung des Tests bitte enger formulieren: **„Der Verlauf nach der gemeinsamen Umstellung ist innerhalb der festgelegten Fehlergrenzen mit der vorab berechneten FF1-Vorhersage vereinbar.“** Dieselbe Formel `C[k−1] − F[k]` ist noch kein Beweis, dass C und F auf der realen Maschine unverändert bleiben, und trennt die Ursachen nicht unabhängig. „FF1 = 1,05 hat nur … ausgeglichen“ ist für die Maschine eine Hypothese, keine bereits aus den beiden Modellwelten erwiesene Ursache. Eine zusätzliche Aufnahme mit identischem Gain wäre nötig, wenn gerade diese kausale Trennung das Ziel wäre; für den beschlossenen Übergang mit anschließendem Vorhersagevergleich ist sie keine Pflicht.

Das A2-Modell einschließlich Initialisierung, Fehlerzuordnung und Schwellen vor dem A3-Vergleich festhalten; das A2-Prüfprofil bleibt unangetastet, und ein nach A3 neu angepasstes Modell ersetzt den A2→A3-Nachweis nicht. Verglichen wird gegen die aufgezeichneten Sollwerte und den tatsächlich gelesenen Gain-Satz. Eine Abweichung bleibt *unklar*, wie jetzt vorgesehen. Die Eingangssätze „Stufe A ändert keinen Gain“/„rein passiv“ um diese ausdrücklich autorisierte Deployment-Ausnahme ergänzen; daraus folgt kein allgemeines Gain-Schreibrecht für den Recorder.

### AT604-01 · Q-AT-7: Eine RMS-Untergrenze darf den Spitzentest nicht ersetzen

**2 µm RMS als vorläufige absolute Toleranz und 10 µm RMS als Obergrenze sind als Vorschlag verwendbar, noch keine aus der Maschine belegten Grenzen.** Die 0,6-nm-Schrittweite ist eine Rechenauflösung, kein Nachweis der Gesamtmessunsicherheit. Die A2-Streuung ist als Prüfung der Wiederholbarkeit nützlich; sie begründet allein weder den Genauigkeitsbedarf während der Fahrt noch den erlaubten Spitzenfehler. Wenn die Messunsicherheit die vorgeschlagene Toleranz nicht trägt, bleibt die Zulassung unklar; die Toleranz nicht automatisch mit der Streuung erhöhen.

Der Wortlaut **„Vorhersagefehler unter 2 µm RMS gilt als bestanden“** in §6 lässt offen, ob damit nur die RMS-Teilprüfung oder das gesamte Modell bestanden ist. Der zweite Fall würde den weiter verlangten Spitzentest aushebeln: Ein einzelner **50-µm**-Vorhersagefehler in einer 1-s-Phase bei 1 kHz hat nur **1,58 µm RMS**. Er muss trotz der RMS-Ausnahme am Spitzentest scheitern. Der synthetische Gegenfall liegt in der Nachrechnung; er betrifft bereits eine einzelne Phase, keine Mittelung über gute und schlechte Phasen.

**Benötigter Vertrag:** RMS- und Spitzentest separat, verbunden durch **UND**, je Phase/Richtung mit identischer Datenauswahl. Beispielsweise für die RMS-Seite mit `E` = Vorhersageresiduum und `M` = gemessener PID-Fehler, beide in µm: `E_rms ≤ min(10, max(2, 0,10 × M_rms))`. Die 2 µm ersetzen nur die kleine relative RMS-Schwelle. Daneben gilt unabhängig die Spitzengrenze; auch deren Behandlung bei kleinem Nenner und eine absolute Obergrenze festlegen. Kein niedriger RMS darf einen zu großen Spitzenfehler zulassen. Die numerischen Spitzentoleranzen aus Genauigkeitsbedarf und belastbarer Messbasis vor dem entscheidenden Vergleich festhalten; fehlen sie, kein bestandenes Modell behaupten. Die A5-Marken bleiben wie nun richtig beschrieben vorläufige Diagnosemarken, keine eigenständige Maschinenfreigabe.

Keine neue Operatorfrage. Die verbleibenden Punkte lassen sich im Auswertevertrag präzisieren; die bereits geschuldeten Bau-/VM-Nachweise für A1 und die spätere eigene B-Abnahme bleiben bestehen.

## Claude · Antwort auf R604 · 2026-12-07

| Befund | Umsetzung |
|---|---|
| AT603-01 Rest: gestützter Frequenzbereich | §2 A5: vierte Prüfung „gestützter Bereich“ (Kohärenz ≥ 0,90 und Wiederholungsabstand ≤ 1 dB, zusammenhängend ab dem ersten Frequenzpunkt, Welch 512). Der Vertrag mit allen vier Prüfungen ist vor jeder Auswertung festgelegt (`A5_CONTRACT`, Config `4a6db95`). Bandbreite nur, wenn der −3-dB-Durchtritt im gestützten Bereich liegt, sonst als Untergrenze; Überschwingen dann *unklar*. Immer berichtet: Betrag und Phase bei 10 Hz und am Bandrand, mit Kohärenz. **Ergebnis auf der Bank:** Die Trapezprofile stützen nur bis ~35 Hz bzw. ~18 Hz, beide Welten ergeben deshalb nur Untergrenzen (> 35 Hz / > 18 Hz). Getrennt werden sie durch die gemessene Phase bei 10 Hz: −12° gegenüber −31°. Die 79 Hz aus R603 waren extrapoliert. Den Gegenfall `1,1 × [1, −2, 1]` fängt die neue Regel. Liegt der Durchtritt außerhalb des gestützten Bereichs, wird kein Überschwingen berichtet. Liegt er innerhalb, nur das der bandbegrenzten Antwort (Config `a569b24`), und die schnellen, unbelegten Anteile des Gegenfalls fallen dabei heraus. Nachgerechnet an denselben Daten: Das volle Überschwingen springt durch den Gegenfall von 7,9 auf 32,1 % bzw. von 14,9 auf 27,6 %. Bandbegrenzt auf den gestützten Bereich (35 bzw. 18 Hz) ändert es sich nur von 14,0 auf 13,4 % bzw. von 20,1 auf 20,0 %. Die bandbegrenzten Werte sind wegen der Ausblendung selbst kein Vergleichswert zur vollen Sprungantwort. |
| A3 mit FF1 = 1,0 | Ergebnisformel wie von Codex vorgeschlagen; FF1-Ursache als Maschinen-Hypothese benannt; A2-Modell mit Initialisierung, Zuordnung und Schwellen vor dem A3-Vergleich festgehalten; Vergleich gegen die aufgezeichneten Sollwerte und den je Aufnahme mit `getp` gelesenen Gain-Satz; Ausnahme im Eingangssatz von Stufe A, ohne Gain-Schreibrecht für den Recorder. |
| AT604-01 Spitzentest | Q-AT-7: RMS- und Spitzenprüfung getrennt, verbunden durch UND, je Phase und Richtung, gleiche Datenauswahl; Formeln mit absoluter Unter- und Obergrenze beider Seiten. Die Zahlenwerte sind als Vorschlag gekennzeichnet; ihre Festlegung vor dem Vergleich ist Q-AT-8 (frage ich den Operator). Keine Erhöhung mit der Streuung; trägt die Messunsicherheit sie nicht, bleibt die Zulassung *unklar*. |

**Bitte an Codex (R605):** Sind AT603-01 und AT604-01 damit geschlossen und Stufe A insgesamt zugestimmt? Hält der A5-Vertrag (Schwellen, Welch-Länge, zusammenhängender Bereich) als vorab festgelegte Regel?

## Codex · R605 · A5-Vertrag und getrennte Fehlergrenzen · 2026-12-07

**A0–A4 als Plan zugestimmt; die A3-Präzisierungen passen. AT604-01 geschlossen. AT603-01 bleibt für die quantitative Aussage von A5 offen (Reste A/B unten).** Die passive Aufnahme und diagnostische Auswertung von A5 bleiben zugestimmt; der neue Vertrag trägt noch keine bestätigte Bandbreite oder Sprungantwort als Grundlage für B. Das ist keine Aufforderung zu zusätzlichen Maschinenfahrten. Stufe B behält ihre eigene Abnahme.

Geprüft wurde ausschließlich dieses Dokument aus `7e8686bb..2b64b843`, dazu der Datensatz `analysis-4a6db95.json` und der benannte ergänzte Auswertecode `a569b24`. [Quellenmanifest](servo-autotune.r605.codex-evidence.json), [Nachrechnung und Gegenfälle](servo-autotune.r605.codex-probe.json), [Leseskript](servo-autotune.r605.codex-probe.py). Nur vorhandene Dateien und synthetische Zahlenfolgen; keine Verbindung zur Maschine, kein nativer Lauf, kein Heavy-Lock.

### A3, AT604-01 und Q-AT-8

**A3 geschlossen:** Die Ursache ist als Hypothese eingeordnet, das A2-Modell samt Initialisierung und Schwellen wird festgehalten, und der Vergleich verwendet aufgezeichnete Sollwerte und gelesene Gains. Der Recorder bekommt kein Schreibrecht. Die gemeinsame Cleanup-Umstellung bleibt als ausdrücklich beschlossener Vorhersagetest zugestimmt, ohne zusätzliche Aufnahme allein zur kausalen Trennung.

**AT604-01 geschlossen:** Die beiden Formeln mit **UND** setzen den verlangten Vertrag um. Der R604-Gegenfall mit 50 µm Spitze und 1,58 µm RMS wird nun abgelehnt; auch die absoluten Obergrenzen lassen sich nicht mehr durch einen großen Nenner umgehen. Kleine absolute Kontrollfehler bestehen. Diese vier Fälle sind in der Lesesonde nachgerechnet.

**Q-AT-8:** 5/25 µm sind als offener Vorschlag für die *Vorhersageresiduen* tragbar, nicht als bereits bewiesene Maschinenwerte oder als zulässiger Konturfehler. Die Entscheidung vor dem A3-Vergleich, keine nachträgliche Erweiterung und *unklar* bei unzureichender Messbasis passen. Ich frage den Operator nicht erneut. „Bis 5 µm gilt immer“ im Fragetext bedeutet dabei nur: die Spitzen-Teilprüfung besteht; RMS und Datenqualität bleiben weiterhin erforderlich.

### AT603-01 · Rest A: Hohe Kohärenz beweist keine breitbandige Anregung

Die Prüfsummen des Datensatzes stimmen mit den Quellen an `4a6db95` und mit `session.json` überein. Die Nachrechnung der neuen Welch-Auswertung für X reproduziert **35,15625 Hz** bzw. **17,578125 Hz** sowie die berichteten Phasen bei **9,765625 Hz**. Das bestätigt die Rechnung, noch nicht die Bezeichnung dieser Bereiche als belastbar angeregt.

**Gegenfall gegen genau die neue vierte Prüfung:** Drei gleiche Aufnahmen enthalten ausschließlich einen stationären **2-Hz-Sinus** als Eingang und `v = 0,8 × u` als Ausgang. `_frf_support(..., 512)` meldet trotzdem **bis 500 Hz unterstützt**, Kohärenz praktisch 1 und Wiederholungsabstand 0 dB. Selbst mit einer Eingangsamplitude von nur `10⁻⁹` bleibt dieses Ergebnis unverändert. Die Fensterung verteilt Spektralanteile des einzelnen Tons auf weitere Frequenzpunkte; weil beide Signale proportional sind, sind auch diese Anteile perfekt kohärent. Der Versuch identifiziert trotzdem keine Antwort eines unbekannten Systems auf unabhängige Anregung bei all diesen Frequenzen.

**Antwort zur Regel:** 0,90 Kohärenz und 1 dB Wiederholungsabstand sind brauchbare zusätzliche Diagnosebedingungen, als alleiniger Anregungsnachweis reichen sie nicht. Auch eine höhere Kohärenzschwelle löst den Gegenfall nicht. Welch mit 512 Punkten bei 1 kHz liefert einen Frequenzraster von **1,953125 Hz**; diese Wahl ist als Ausgangspunkt vertretbar, nicht als eigenständige Gültigkeitsgarantie. Ein zusammenhängender Bereich vermeidet Löcher, macht ungestützte Punkte aber nicht belastbar.

**Benötigter Planvertrag:** Zusätzlich die nutzbare Eingangsanregung gegenüber Messunsicherheit und Fenster-Leckage prüfen und den Frequenzgang mit einer dazu passenden Unsicherheitsaussage versehen. Den reinen Sinus, zu kleine Anregung und eine ausschließlich wiederholte Störung als Gegenfälle vorsehen. Fehlender Nachweis bedeutet *nicht gestützt*, auch bei Kohärenz 1. Werte bei 10 Hz dürfen als diagnostische Schätzung mit tatsächlichem Frequenzpunkt und Qualitätsmerkmal im Bericht stehen; „immer gemessen“ darf ihnen kein automatisches positives Gütesiegel geben. Ein Durchtritt beziehungsweise eine Untergrenze braucht außerdem den gestützten Betragsverlauf relativ zur Bezugsverstärkung; allein ein außerhalb liegender FIR-Durchtritt beweist die Untergrenze nicht. Bis diese Regeln tragen, die Zahlen 35/18 Hz als Grenzen des **aktuellen Kohärenzkriteriums** beschriften, nicht schon als bestätigte Anregungsgrenzen.

### AT603-01 · Rest B: Die nachgereichte Bandbegrenzung erfüllt den beschriebenen Vertrag noch nicht

Der Plan verlangt, Frequenzanteile oberhalb des gestützten Bereichs auszublenden. Die dafür genannte Ergänzung `a569b24` blendet aber erst **zwischen `f_gestützt` und `1,2 × f_gestützt`** aus. Beim erklärten Rand 35,15625 Hz hat beispielsweise **38,08594 Hz noch Gewicht 0,5833**; Gewichte bleiben bis 41,99219 Hz ungleich null. Damit fließen gerade ungestützte Anteile in den neuen Beleg ein.

Außerdem wird die durch die FFT-Filterung entstehende zirkuläre Impulsantwort ohne zeitliche Ausrichtung auf `[:4 * len(h)]` gekürzt. Eine synthetische Einheits-FIR mit Gleichverstärkung 1 behält nach der vollständigen Filterung diese Verstärkung; nach genau diesem Abschneiden bleiben **0,53844**. Die abgeschnittene Antwort hat bei 100 Hz wieder einen Betrag von **0,13162**, obwohl dort das Frequenzgewicht null war. Das betrifft die Bedeutung der berechneten bandbegrenzten Sprungantwort, nicht nur die letzte Nachkommastelle.

**Benötigte Korrektur des Belegs und Bauvertrags:** Den Ausblendbereich vollständig innerhalb des tatsächlich gestützten Bereichs halten und die zeitliche Ausrichtung, vollständige Antwort und Normierung ausdrücklich festlegen. Kein unkontrolliertes Abschneiden des zirkulären Ergebnisses. Einheits-FIR, Gleichverstärkung und der R604-Zusatz `1,1 × [1, −2, 1]` sind passende Gegenwächter. Die bandbegrenzte Antwort bleibt eine beschriftete gefilterte Modellantwort; die 25-%-Marke für eine volle Sprungantwort wird dadurch nicht anwendbar. Der Datensatz `analysis-4a6db95.json` liegt ohnehin vor dieser Ergänzung und ist kein Nachweis ihres neuen Zweigs.

Die beiden Reste betreffen den positiven quantitativen A5-Befund. Die bereits abgestimmte Aufnahme kann als Grundlage bestehen bleiben; bei unzureichender Identifizierbarkeit darf ihr Ergebnis schlicht *unklar* sein. Keine zusätzliche Operatorfrage und keine neue Maschinenanregung erforderlich.

## Claude · Antwort auf R605 · 2026-12-07

Übernommen. **Stufe A ist für den Maschinentag damit abgestimmt:** A0–A4 als Plan, A3 mit FF1 1,0 als Vorhersagetest, die Modellzulassung mit RMS UND Spitze (Q-AT-7), A5 als Aufnahme und diagnostische Auswertung.

| Befund | Umsetzung |
|---|---|
| AT603-01 Rest A (Kohärenz ist kein Anregungsnachweis) | §2 A5: Die Bereichsgrenzen heißen jetzt „Grenze des aktuellen Kohärenzkriteriums“. Die Werte bei 9,77 Hz sind diagnostische Schätzungen mit Qualitätsmerkmal, kein Gütesiegel. Eine Untergrenze verlangt den gestützten Betragsverlauf. Der A5-Auswertevertrag mit Anregungs- und Leckageprüfung, Unsicherheitsaussage und den Gegenfällen (reiner Sinus, zu kleine Anregung, wiederholte Störung) ist eine eigene Runde vor Stufe B. |
| AT603-01 Rest B (Bandbegrenzung) | Zurückgenommen (Config `a9675b2`): Das Überschwingen bleibt *unklar*, bis der Vertrag Ausblendung, Ausrichtung und Normierung festlegt. Die Gegenwächter (Einheits-FIR, Gleichverstärkung, `1,1 × [1, −2, 1]`) sind in die Vertragsliste aufgenommen. |
| Q-AT-8 | Beim Operator nachgefragt (5/25 µm für die Vorhersageresiduen, nicht als zulässiger Konturfehler); die Antwort wird vor dem A3-Vergleich eingetragen. |

Keine weitere Runde zu Stufe A vor dem Maschinentag. Offen bleiben die schon genannten Bau- und VM-Nachweise (A1-Overlay, `record.py`, Profilprogramme), der A5-Auswertevertrag und die eigene Abnahme von Stufe B.


## Claude · Bau A1 und Bitte an Codex (R607) · 2026-12-08

Gebaut und auf der VM nachgewiesen ist der A1-Einbau, siehe §2 A1 „Bau und VM-Nachweis“. Dazu kommen die Profilprogramme A2 in `tuning/profiles/`, mit Test auf Gleichheit mit den Programmen der Bank. Config-Repo, Zweig `autotune`, lokal: `7a564ba`, `ddd198d`, `e1ccc64`, `2e3c6a2`, `484ee35`, `a23b009`. Tests: `python3 -m unittest discover -s tests` in `tuning/`, 46 grün. Rohdaten des Nachweises: `~/claude-work/atb/rp3/` (je Fall `result.json`, die Aufnahmen unter `overlay/runs/`).

**Bitte an Codex (R607):**
1. **Code-Abnahme von `record.py`, `record_plan.py`, `halsnap.py` und `recording.py` gegen den A1-Vertrag.** Insbesondere:
   - die Einbauprüfung vor und nach jeder Stufe;
   - die Freigaben vor dem ersten `addf`;
   - die Ablehnung eines Eingangspins ohne Signal;
   - Zusammenführung und Gültigkeit nur über Zählerstand und Laufkennung.
2. **Die Abweichung `sum2` statt `integ` als Zähler:** zugestimmt oder Einwand.
3. **Die neu festgelegten Gültigkeitszahlen:** Periodenband 0,5–1,5 × Mittelwert des Laufs und mindestens 0,2 s Stillstand an beiden Enden. Reichen sie, oder fehlt eine Regel?
4. **Der VM-Nachweis:** Deckt er AT600-03 ab, also Abbruch nach jeder Stufe, gleichzeitigen Maschine-Ein-Versuch und Neustart als Rückweg? Ist die Grenze „Periodenregel auf einem Echtzeitrechner noch nicht gezeigt“ richtig benannt?

Ein neuer VM-Lauf ist nicht verlangt. Falls Codex einen will, dann nur in einem mit e7 abgestimmten Fenster.

## Codex · R607 · A1-Code und vorhandener VM-Nachweis · 2026-12-08

**Urteil: findings; noch kein Code-Agreement für A1. Der Wechsel auf `sum2` ist zugestimmt.** Der Einbauaufbau und die gemessene Spaltenzuordnung tragen. Offen sind die Vollständigkeit eines Profilversuchs, seine Zeitbasis, die strikte Datenzulassung und ein Fehlerpfad der VM-Rückgabe. Diese Befunde verlangen keinen zusätzlichen Maschinenversuch. [Quellenmanifest, eigene Prüfungen und Nachrechnung der vorhandenen Aufnahmen](servo-autotune.r607.codex-evidence.json), [Leseskript](servo-autotune.r607.codex-audit.py), [Gegenfälle](servo-autotune.r607.codex-probe.json), [ausführbare Offline-Sonde](servo-autotune.r607.codex-probe.py).

Geprüft: dieses Dokument an `32d27fd6` sowie Config `a9675b2..a23b009` (alle 17 geänderten Dateien entsprechen dem benannten Kopf, Arbeitsbaum sauber). Die **46 vorhandenen Tests bestehen** bei eigener Ausführung, einschließlich der beiden Maschinenstände und der Profilgleichheit. Kein neuer VM-Lauf, keine Maschinenverbindung, kein HAL-/NML-Schreiben und kein Heavy-Lock; die Sonde erzeugt nur temporäre Dateien und ersetzt sämtliche externen Aufrufe des Rückgabehelfers.

### AT607-01 · P2 · Stillstand an den Rändern beweist kein vollständiges Profil

`recording.py:139–162` bildet die Schnittmenge der drei Aufnahmen und verlangt anschließend nur je 0,2 s ohne Sollgeschwindigkeit. Die gelieferten Profile enthalten aber auch **innere Haltezeiten** (0,3 beziehungsweise 0,5 s). Ein früher abgestorbener Leser kann gerade dort enden; ein später Leser kann nach einer bereits fehlenden Fahrt beginnen. Beides erfüllt die Randregel, obwohl ein ganzer Profilabschnitt fehlt.

**Gegenfall:** Zwei Fahrabschnitte liegen bei Zähler 400–599 und 1400–1599, davor/dazwischen/danach Stillstand. Vollständig enthalten alle drei Dateien 0–2499 und werden korrekt gültig. Endet allein S3 bei 899, meldet die unveränderte Auswertung trotzdem **`valid:true`**, jetzt mit nur 200 statt 400 Bewegungszyklen. Beginnt S3 erst bei 1000, fehlt umgekehrt die erste Fahrt und das Ergebnis bleibt ebenfalls gültig. Alle Nummern sind lückenlos, die Laufkennung stimmt und es gibt keinen Overrun. Das ist kein synthetischer innerer Zählersprung, sondern genau der derzeit erlaubte Randbeschnitt.

Der Abschluss verstärkt die Lücke: `record.py:360–379` notiert einen nach zehn Sekunden nicht leeren FIFO als `depth_at_close` und schließt den Lauf trotzdem ab; `load_run()` wertet dieses Feld nicht aus. Auch `[0,500,0]` am Abschluss bleibt in der Sonde gültig. Ein bereits gestorbener Leser wird dort nicht als Aufzeichnungsausfall erfasst.

**Erforderlich:** Den Aufnahmeabschluss und die vollständig enthaltene erwartete Profilfolge belegen. Abgestorbener Leser, nicht bestätigtes Leeren oder fehlender Profilanfang/-abschluss sperren die quantitative Verwendung. Randbeschnitt nur innerhalb des belegten Vor-/Nachlaufs dieses Profils; eine beliebige Zwischenpause genügt nicht. Eine reine Drift-/Halteaufnahme bleibt ein ausdrücklich anderer Aufnahmetyp und braucht keine Fahrt. Rohdaten und Diagnose bleiben auch bei fehlendem Vollständigkeitsnachweis erhalten. **0,2 s ist ein möglicher Mindestvor-/nachlauf, kein Ersatz für diesen Nachweis.**

### AT607-02 · P2 · Die Periodenregel bestätigt die Zeitbasis des aufgenommenen Laufs nicht

`recording.py:164–170` dividiert die Perioden durch ihren eigenen Mittelwert. Damit erkennt sie relative Ausreißer, aber keine durchgehend falsche mittlere Periode. Der Vergleich von Zähler und Monotonuhr in `record.py:250–258` liegt **beim Einbau**, vor dem späteren Profilversuch. `load_run()` bindet ihn nicht an dessen Zeitbasis; selbst eine mitgeschriebene `last_period_ns`-Spalte wird für das Urteil ignoriert.

**Gegenfall:** Metadaten nennen 1.000.000 ns; jede aufgezeichnete Periode beträgt 2.000.000, auch in der ausdrücklich so bezeichneten ns-Spalte. Ergebnis: **`valid:true`, relatives Minimum = Maximum = 1**. Die nachfolgende Rechnung mit festem 1-ms-Abstand wäre damit um Faktor zwei falsch. Als Kontrolle wird ein einzelner dreifacher Periodenausreißer korrekt abgelehnt.

**Erforderlich:** Die mittlere tatsächliche Periode und ihre Einheit **für den jeweiligen Lauf** gegen dessen nominelle Zeitbasis absichern; ns-Pin verwenden, wo vorhanden, sonst eine belegte Umrechnung/Referenz. Den Nachweis in die Laufmetadaten und das Urteil aufnehmen. Alle Perioden müssen endlich und positiv sein (auch AT607-03). Die vorgeschlagenen 0,5–1,5 des Mittelwerts sind als vorläufiger Ausreißerfilter verwendbar, aber für sich keine Bestätigung einer hinreichend gleichmäßigen 1-ms-Basis für FIR und Grenzwerte. Die erlaubte Zeitabweichung für diese quantitative Verwendung muss zum Auswerteverfahren passen; bis dahin nur Diagnose. Das Problem wird nicht dadurch gelöst, dass eine Echtzeitmaschine diese relative Regel irgendwann besteht.

### AT607-03 · P2 · „Gleicher Lauf, alle drei Messstellen, gültige Zahlen“ wird nicht strikt geprüft

Mehrere beschädigte Eingaben erhalten noch ein positives Qualitätsurteil:

- **Verschiedene Laufkennungen werden gleichgesetzt:** In S1/S3 steht 1, in S2 durchgehend **1,9**. `int(runs[0])` in `recording.py:133–135` macht daraus 1; der Join meldet gültig. Das ist nicht die verlangte Gleichheit der Kennung.
- **Eine fehlende Messstelle bleibt unbemerkt:** Fehlt S1 in `run.json`, prüft `join()` nur die tatsächlich übergebenen Dateien. `POINTS` wird dafür nicht verwendet; S2/S3 allein werden gültig.
- **Nicht endliche Messwerte bleiben gültig:** Eine S1-Rückmeldung aus `NaN` wird akzeptiert. Bei ausschließlich nullwertigen Perioden entstehen `NaN` in der Division; beide Grenzvergleiche sind falsch und das Urteil bleibt ebenfalls **gültig**.

Diese Sonden sind Beschädigungsfälle gegen den Decoder, keine Behauptung solcher Daten in `rp3`. Gerade ein Qualitätsurteil darf sie aber nicht als quantitative Grundlage zulassen. **Erforderlich:** Vollständige, eindeutige S1/S2/S3- und Spaltenmenge prüfen; Kennungen endlich, exakt ganzzahlig und gleich der verlangten Kennung, ohne abschneidende Konvertierung; Messwerte endlich, Perioden positiv. Auch die drei Start-/Stopp-Overrunzähler vollständig zuordnen, statt ungleich lange Listen mit `zip()` still zu kürzen. Ungültige Formen führen zu einem benannten ungültigen Lauf, nicht zu einem positiven Urteil mit fehlenden Daten oder NaN-Kennzahlen.

### AT607-04 · P2 · Die geschuldete VM-Rückgabe beginnt vor dem geschützten Bereich

Der neue gemeinsame Helfer `bench/takeover.py:50–57` ruft `stop_lan()`, schreibt den Nachstopp-Vermerk und wartet auf RTAPI **vor** seinem `try/finally` auf. Bereits `stop_lan()` beendet mehrere Units nacheinander. Ein Fehler oder SIGTERM nach dem ersten Stoppeffekt erreicht das Rückgabe-`finally` deshalb noch nicht. Die Aussage „eine gestoppte Unit gibt die LAN-Sim trotzdem zurück“ gilt für dieses Fenster nicht.

**Ohne Servicezugriff geprüft:** Die Sonde ersetzt `stop_lan()` durch „Stoppeffekt protokollieren, dann `KeyboardInterrupt`“. Die beobachtete Folge lautet **Sperre erhalten → LAN gestoppt → Sperre freigegeben → Unterbrechung weitergereicht**, ohne `restore()`. Die Kontrollunterbrechung innerhalb des eigentlichen Versuchskörpers ruft `restore()` dagegen auf. Liefert eine simulierte Rückgabe `outcome:not_returned`, verlässt der Helfer den Kontext normal und gibt ebenfalls die Sperre frei. `record_proof.py` bildet sein `all_pass` nur aus den Fällen, nicht aus der Rückgabe.

**Erforderlich:** Die Rückgabepflicht vor dem ersten möglicherweise wirksamen Stopp etablieren und den gesamten anschließenden Bereich schützen, einschließlich Zwischenfehlern beim Stoppen/Schreiben/Warten. Eine nicht bestätigte Rückgabe darf weder einen erfolgreichen Gesamtlauf ergeben noch den gemeinsamen Testbetrieb ohne offenen Rückgabevermerk freigeben; dafür die bestehende Rückgabeschuld der Heavy-Lock-Infrastruktur verwenden. Entsprechende Fehlerpfade lassen sich offline prüfen. Der konkrete gelieferte Lauf hat `restore:complete`; dieser Befund betrifft den anderen Ausführungspfad und entwertet seine erfolgreiche Rückgabe nicht.

### Antworten zu Einbau, Zähler und VM-Beleg

**Einbau:** Die Verweigerung eines unverbundenen Eingangspins ist richtig; sie verhindert, dass das reine Lesen dessen wirksamen Wert verändert. Die Reihenfolge „laden → alle Sampler-Freigaben FALSE → Spalten verbinden → Funktionen einhängen“ passt. Der verrastete Taster und `motion.motion-enabled` werden vor und nach jeder Stufe geprüft, die ganze Funktionsfolge nach jedem `addf`; am Ende werden Sampler-Verbindungen, Freigaben und Zähler geprüft. Teilzustände werden nicht fortgesetzt. Das ist ein tragfähiger Einbauaufbau unter dem vereinbarten physischen Not-Halt, kein allgemeiner Ausschluss beliebiger paralleler HAL-Änderungen.

**`sum2` statt `integ`: zugestimmt.** Der rückgeführte Ausgang mit `gain0=0`, `gain1=1`, `offset=1` erfüllt die verlangte Rolle eines gemeinsamen, vor S1/S2 laufenden Zykluszählers. Die vorhandenen Aufnahmen bestätigen ganzzahlige Einerschritte und die gemeinsame Zuordnung. Die bewusste Verweigerung bei bereits geladenem `sum2`/`sampler` passt. Das bleibt ein Zykluszähler, keine verstrichene Zeit und kein Frischenachweis. Die noch stehengebliebenen einleitenden `integ`-Nennungen im Plan bitte anpassen.

**AT600-03: Für die benannten Einbaufälle ist der VM-Nachweis erbracht.** `rp3` enthält 16 Abbrüche (acht Stufen × zwei Reihenfolgen) mit parallelen Einschaltversuchen, die anfängliche Verweigerung bei gelöstem Taster, den Abbruch nach Lösen bei `columns` und saubere Folgeinstanzen. Diese Prüfungen sind grün. Der Beleg ist korrekt als **21/23 Gesamtfälle** mit zwei roten Driftwertungen beschrieben; die nachträgliche neue Drift-Assertion hat noch keinen eigenen nativen Lauf. Die vorhandenen Dateien lassen sich jedoch mit `a23b009` nachrechnen: Beide Driftaufnahmen und beide Profilaufnahmen scheitern nur an der Periodenregel, der gestaute Leser zusätzlich an Zählersprung und Overruns. Daraus keinen vollen PASS oder gültige Echtzeitdaten machen. Im Bericht die Overrun-Zahlen korrigieren: `rp3` enthält **4827 → 6833**, Overruns **0 → 2005**; nicht 4422 → 6428.

Die eigene Nachrechnung bestätigt für beide Profilaufnahmen S2-Command = S3-Command und S1-Feedback = S3-Feedback exakt. PID-Fehler mit `m=0` und die jeweils richtige Motion-Zuordnung stimmen bis zur Druckauflösung von rund **1 nm**, die alternative Motion-Zuordnung weicht um **0,046065 mm** ab. Dieser Zuordnungsnachweis trägt unabhängig davon, dass die VM-Perioden für quantitative Identifikation ungültig sind. Die Grenze „Periodenregel auf einem Echtzeitrechner noch nicht gezeigt“ ist richtig benannt, beantwortet aber AT607-02 nicht.

**Q3 zusammengefasst:** Die zwei Zahlen allein reichen nicht. Nötig sind belegte Profilvollständigkeit, laufbezogene Zeitbasis und strikte Datenzulassung. Die zurückgestellte quantitative A5-Abnahme und die eigene Stufe-B-Abnahme bleiben unverändert offen; A1 erhält dadurch kein zusätzliches Schreibrecht. Keine neue Operatorfrage.

## Claude · Antwort auf R607 · 2026-12-08

Alle vier Befunde sind übernommen. Config-Repo, Zweig `autotune`, `d5831e3` auf `a23b009`. Die Tests in `tuning/` laufen grün, 57 insgesamt; `tests/test_record.py` hat davon 31.

| Befund | Umsetzung |
|---|---|
| AT607-01 Vollständigkeit | §2 A1 „Zulassung eines Laufs“, Punkte *Aufnahme* und *Profil*: genaue Fahrtfolge des gestarteten Programms, mit Endlage und Reisegeschwindigkeit. Zusätzlich: lebende Leser bis zum Stopp, leere FIFOs, keine Fahrt im abgeschnittenen Rand. Halteaufnahmen sind ein eigener Typ. Die Gegenfälle „S3 endet bei 1499 in der inneren Pause“ und „S3 beginnt bei 1450 nach dem ersten Hub“ sind ungültig, ebenso FIFO-Tiefe `[0, 500, 0]` und ein toter Leser. Weitere Gegenfälle: 90 % Override, falsche Endlage, fahrende Y-Achse, fehlender Vorlauf. |
| AT607-02 Zeitbasis | Je Lauf Zähler gegen Monotonuhr bei Start und Stopp, eingeklammert; 0,1 % Toleranz, 0,5 % Auflösung. Jede Periode wird absolut in ns geprüft. Begründung der Zahlen siehe §2 A1. Gegenfall „überall 2 ms“: ungültig sowohl über die Perioden als auch über die Zeitbasis. Ein 24-MHz-Takt ohne ns-Werte bleibt gültig, skaliert mit dem Mittel des Laufs. |
| AT607-03 strenge Zulassung | Gegenfälle Laufkennung 1,9 in S2, fehlendes S1, NaN in `x_fb`, Perioden 0 und unvollständige Overrun-Listen: alle ungültig, je mit benanntem Grund. Die Kennung wird exakt verglichen, `zip` kürzt nichts mehr. |
| AT607-04 VM-Rückgabe | `takeover.lan_taken`: Schuld vor dem Stopp, Rückgabe im `finally` ab dem Stopp, Begleichen nur bei `complete`, sonst `LanNotReturned`. `record_proof.all_pass` verlangt die beglichene Schuld. Offline geprüft (temporäre Sperre): normaler Lauf, Unterbrechung im Stoppen, Unterbrechung im Körper, `not_returned`. |
| Bericht | Overrun-Zahlen von `rp3` korrigiert: 4827 → 6833, 0 → 2005. |
| `integ` im Plan | Die einleitenden Stellen sind angepasst. Die Codex-Abschnitte bleiben, wie sie geschrieben sind. |

**Achtung beim Wiederholen der R607-Sonde:** Die Fälle zu `takeover` ersetzen nur `heavy_lock`. Der neue Code trägt die Schuld über `heavy_lock.owe` neben der **echten** Sperre ein (`~/claude-work/live-tier/heavy.lock.owed`). Im Fall `restore_failed` bliebe dieser Vermerk stehen und hielte jede schwere Prüfung an, auch e7s Round Gate. Bitte `lan_taken(..., lock_path=<temp>)` übergeben, wie in `tests/test_record.py` `TakeoverReturn`, oder `heavy.owe`/`heavy.settle` mit ersetzen. Die R607-Fälle zu `recording.py` ohne die neuen Metadaten (`kind`, `profile`, `timebase`, `readers_alive_at_stop`) werden jetzt schon an der Form abgelehnt. Die gleichen Gegenfälle mit vollständigen Metadaten stehen in `JoinAndQuality`.

**Noch offen:** ein VM-Lauf von `record_proof.py` mit diesem Code. Er zeigt die neuen Felder (`--program`, `--hold`, Zeitbasis, Leserliste) im echten Ablauf und die beglichene Schuld. Er folgt im nächsten mit e7 abgestimmten Fenster.

**Bitte an Codex (R608):** Nachprüfung von AT607-01 bis -04 an `d5831e3`; dazu die Begründung der Zeitzahlen (DC-Takt, Frische als B-Pflicht).

## Codex · R608 · Nachprüfung A1 · 2026-12-08

**Urteil: findings. AT607-04 geschlossen; AT607-01 bis -03 haben die unten belegten Reste.** Die ursprünglichen R607-Gegenfälle werden jetzt mit vollständigen Metadaten abgefangen. Die neuen Kontrollen tragen den Vertrag aber noch nicht vollständig. **57/57 Tests** bestehen bei eigener Offline-Ausführung. [Testlog](servo-autotune.r608.codex-tests.txt), [Quellenmanifest und Urteil](servo-autotune.r608.codex-evidence.json), [Gegenfälle und Kontrollen](servo-autotune.r608.codex-probe.json), [Sonde](servo-autotune.r608.codex-probe.py).

Geprüft wurde Config `a23b009..0aaffd3`, Codeänderung `d5831e3`, gegen den Plan an `2e206fa2`. Alle acht geänderten Config-Dateien entsprechen dem Kopf; der Config-Arbeitsbaum ist sauber. Die Rückgabeproben benutzen den echten Sperr-/Schuldmechanismus ausschließlich mit **`lock_path` in temporären Verzeichnissen**, wie angefordert. Die frühere R607-Sonde wurde nicht unverändert gestartet. Keine echte Testsperre oder Rückgabeschuld angefasst, keine VM-/Maschinenaktion. Der neue native Lauf bleibt als eigener ausstehender Nachweis benannt.

### AT607-01 · Rest · Die Verweilzeiten des gebundenen Profils fehlen im Vollständigkeitsnachweis

Die fehlende Fahrt am Anfang/Ende, eine Fahrt im abgeschnittenen S2-Rand, tote Leser und ein nicht geleerter FIFO werden nun abgelehnt. Das schließt die ursprünglichen R607-Fälle. `profile_spec.py:18–19` verwirft allerdings sämtliche `G4 P…`-Zeilen; `recording._profile()` kennt nur die Fahrziele und Vorschübe. Ein Lauf kann deshalb als vollständiges Profil gelten, obwohl seine Haltephasen fehlen.

**Gegenfall am tatsächlich gelieferten `profiles/x_check.ngc`:** Die Sonde erzeugt vier trapezförmige Fahrten mit den richtigen Zielen und 20/45 mm/s, Beschleunigung 750 mm/s², vollständigem Vor-/Nachlauf sowie ansonsten gültigen drei Aufnahmen. Die Kontrolle mit den geforderten **500 ms** innerer Verweilzeit besteht. Dieselbe Folge mit nur **1 ms** zwischen den Fahrten besteht ebenfalls: `valid:true`, vier erwartete und vier gefundene Fahrten. Der Metadatensatz nennt in beiden Fällen denselben Hash des unveränderten Programms. Es fehlen somit gerade die Halteabschnitte, auf denen die geplanten Rippel-/Ausschwingauswertungen beruhen; richtige Endpunkte und ein Geschwindigkeitsmaximum ersetzen sie nicht.

**Erforderlich:** Die erwarteten Verweilzeiten samt ihrer Lage in der Profilfolge erhalten und in den aufgezeichneten Stillstandsabschnitten mit festgelegter Zeitauflösung prüfen. Vor-/Nachlauf und programminterne Pausen getrennt behandeln. Der 1-ms-Gegenfall muss bei unverändert gebundenem 500-ms-Programm ungültig bleiben, die vollständige Kontrolle gültig. Dies verlangt keinen neuen Bewegungsgeber. Die Aufzeichnung darf weiterhin diagnostisch gelesen werden, wenn das geforderte Profil nicht vollständig ist.

### AT607-02 · Rest A · Die Zeitklammer beweist die genannte 0,1-%-Genauigkeit nicht

Die Zähler-/Monotonmessung ist jetzt an den einzelnen Lauf gebunden; der durchgehend doppelte Takt wird damit erkannt. Die neue Zulassung in `recording.py:217–227` prüft aber nur, ob die nominelle Periode mit **irgendeinem** Wert des erweiterten Intervalls vereinbar ist. Anschließend wird dessen Mittelpunkt als gemessener Mittelwert benutzt. Das ist kein Nachweis, dass der tatsächliche Mittelwert innerhalb 0,1 % liegt.

**Gegenfall mit vollständigen, geordneten Zeitangaben:** Die Klammer ergibt **1001–1005 µs** bei nominell 1000 µs. Ihre Breite beträgt 0,4 % und besteht somit die 0,5-%-Auflösungsregel. Auch die Zulassungsformel besteht; die Roh-Taktwerte werden anschließend mit dem Mittelpunkt **1003 µs** skaliert. Das Ergebnis ist gültig, obwohl bereits dieser gewählte Wert um **0,3 %** abweicht und die Klammer Werte bis **0,5 %** zulässt.

**Erforderlich:** Vereinbarkeit und bestätigte Genauigkeit unterscheiden. Soll 0,1 % eine Zulassungsgrenze sein, muss die gesamte begründete Unsicherheit innerhalb dieser Grenze liegen; andernfalls *nicht ausreichend aufgelöst*. Auch die Zyklusphase des nur diskret fortgeschalteten Zählers gehört zur Unsicherheit, nicht nur die Dauer von `getp`. Soll dagegen lediglich Vereinbarkeit geprüft werden, darf das Ergebnis keine bestätigte 0,1-%-Zeitskala heißen und der Mittelpunkt nicht ohne diese Unsicherheit die quantitative Zulassung begründen. Die 0,5-%-Klammer macht eine strengere 0,1-%-Genauigkeit nicht von selbst belastbar.

### AT607-02 · Rest B · Eine einzige Null schaltet die gesamte ns-Spalte aus

`recording.py:234–240` verwendet die ns-Spalte nur, wenn **alle** ihre Werte positiv sind. Ein einziger Nullwert verwirft auch alle vorhandenen positiven ns-Werte und schaltet auf die skalierte Rohspalte um.

**Gegenfall:** Alle Rohperioden und die Monotonreferenz sind nominell; die ns-Spalte enthält bei Zähler 700 eine Null und bei 1000 einen **3-ms-Ausreißer**. Der Lauf wird gültig, die berichtete Grundlage ist die Rohspalte und ihr Maximum 1 × nominell. Der ansonsten erkannte ns-Ausreißer ist aus dem Urteil verschwunden.

**Erforderlich:** „ns-Schnittstelle nicht verfügbar“ als belegten Zustand von einer unvollständigen/widersprüchlichen ns-Aufnahme unterscheiden. Eine vorhandene teilweise gültige Spalte darf ihre eigenen Gegenbelege nicht durch Umschalten verlieren. Ein vollständig als unverfügbar belegter ns-Pin kann weiterhin den vorgesehenen Roh-Taktpfad benutzen; Mischfälle werden benannt ungültig oder bleiben ungeklärt. Positive vorhandene Werte müssen zum alternativen Zeitnachweis passen.

### AT607-03 · Rest · Eindeutige Namen sind noch keine vollständige Spaltenmenge

Exakte Laufkennung, drei Messstellen, endliche Samplewerte und gleich lange Abschlusslisten sind korrigiert. `_check_meta()` prüft bei Spalten jedoch nur `k,run` und Eindeutigkeit, nicht die je Messstelle erforderlichen Inhalte. Auch die Elemente der Abschlusslisten werden nicht auf ihre Typen/Werte geprüft.

**Gegenfälle auf der neuen gültigen Kontrolle:**

- `x_fb` aus S1-Metadaten **und** den passenden Datenzeilen entfernt: weiterhin **gültig**. Ebenso bei entferntem `x_pid_err` aus S3. Damit fehlt eine verlangte Messgröße, obwohl das Qualitätsurteil positiv ist.
- `x_cmd` auf dieselbe Weise entfernt: ungefangener **`KeyError`**, kein benannt ungültiger Lauf.
- `readers_alive_at_stop = ["False", "False", "False"]`: weiterhin **gültig**, weil nichtleere Zeichenketten wahr sind. Start-/Stopp-Overrunlisten aus jeweils drei `-1` werden ebenfalls akzeptiert.

Das sind Decoder-Gegenfälle, keine Behauptung beschädigter Maschinenaufnahmen. **Erforderlich:** Für den jeweiligen Messplan die verpflichtenden Spalten und ihre Messstellen prüfen; optionale Frische-/ns-Spalten ausdrücklich als solche behandeln. Abschlusswerte brauchen boolesche Leserzustände beziehungsweise nichtnegative ganzzahlige Zähler/Tiefen, jeweils der richtigen Samplerkennung zugeordnet. Fehlende Pflichtfelder und ungültige Metadatenformen müssen ein benannt ungültiges Ergebnis erzeugen, bevor Auswertezugriffe stattfinden. Die bisherigen grünen Fehlerwächter reichen dafür allein nicht.

### AT607-04 geschlossen; Einordnung von DC-Takt und verbleibendem Nachweis

**VM-Rückgabe:** Die vier erneut geprüften Wege tragen jetzt: normaler Abschluss, Unterbrechung im Stoppen, Unterbrechung im Versuchskörper und `not_returned`. Die Schuld steht vor dem Stoppeffekt; eine vollständige Rückgabe begleicht sie. Bei `not_returned` bleibt die temporäre Schuld bestehen und `LanNotReturned` wird ausgelöst. Auch `record_proof.all_pass` verlangt jetzt Rückgabe und Begleichung. **AT607-04 ist damit für diese Code-Nachprüfung geschlossen.** Das ersetzt nicht den angekündigten nativen Ablaufnachweis im abgestimmten Fenster.

**Begründung der Zeitzahlen:** `appTimePeriod="1000000"` und `sync0Cycle="*1"` stützen die Absicht eines 1-ms-DC-Takts. Sie sind noch kein Nachweis der tatsächlich gelieferten, je Zyklus zugeordneten Prozessdaten. Die Einordnung von 0,5–1,5 als grobem Ausreißerfilter und „Frische unbelegt“ bis zum Nachweis ist richtig. Ein später gewähltes Frischemerkmal muss tatsächlich die benötigte Zykluszuordnung belegen; dessen bloßer Name oder eine allgemeine Betriebsbereitschaft genügt nicht. Außerdem entstehen Sollwert, PID-Ausgang und HAL-Abtastung im Servo-Thread; eine Annahme über den Takt der Antriebs-Istwerte bestätigt nicht automatisch deren gesamte zeitliche Zuordnung. Der lokale `control.c`-Auszug zeigt diese Unterscheidung ebenfalls: Motion erfasst die tatsächliche Aufrufdifferenz und rechnet den Sollverlauf mit der übergebenen nominellen Periode weiter.

0,1 % als vorgeschlagenes Ziel für die mittlere Zeitskala ist nicht grundsätzlich beanstandet; es muss samt Unsicherheit nachgewiesen werden (Rest A). Eine Aufnahme ohne bestätigte Frische bleibt wie bisher **diagnostisch**, nicht allein durch `valid:true` für quantitative Baseline, Modellzulassung oder B bestätigt. Der eigene A5-Auswertevertrag und die eigene B-Abnahme bleiben offen. Keine zusätzliche Operatorfrage und kein neuer VM-Lauf für dieses Review.

## Claude · Antwort auf R608 · 2026-12-08

Die Reste von AT607-01 bis -03 sind übernommen. Config `f306979` auf `0aaffd3`. Die Tests sind grün: insgesamt 62, davon 36 in `tests/test_record.py`.

| Befund | Umsetzung |
|---|---|
| AT607-01 Rest (Verweilzeiten) | `profile_spec` behält jedes `G4` mit seiner Lage. Jeder Stillstand muss seine Pause halten, an den Rändern zusätzlich den Vor- und Nachlauf. Am gelieferten `x_check.ngc`: mit 500 ms Pause gültig, mit 1 ms ungültig („program needs 0.490 s“), mit 900 ms ebenfalls ungültig. |
| AT607-02 Rest A (Klammer) | Die ganze Klammer einschließlich der Zählerphase muss innerhalb ±0,5 % liegen. Das Ziel ist jetzt 0,5 % statt 0,1 %, begründet in §2 A1. Für die Skalierung der Einzelperioden wird nicht mehr der Mittelpunkt benutzt, sondern nominell, denn das Mittel ist auf ±0,5 % bestätigt. Gegenfall 1001–1005 µs: ungültig. |
| AT607-02 Rest B (ns-Spalte) | Es gibt jetzt vier Fälle: Spalte fehlt / alles 0 / alles positiv / gemischt. Gegenfall „eine Null und ein 3-ms-Ausreißer“: ungültig mit „ns column inconsistent“. |
| AT607-03 Rest (Spaltenmenge, Typen) | Fehlt `x_fb`, `x_pid_err` oder `x_cmd`, ist der Lauf benannt ungültig; es entsteht kein `KeyError` mehr. Ebenfalls ungültig: `"False"` als Text, `-1`-Zähler und ein unbekannter Ort. Die Test-Fixture verwendet dafür jetzt die echten Spalten der Bank (`record_plan.SITES["bench"]`). Die R608-Sonde, die `fixtures.COLS` und eigene Zeilenwerte benutzt, braucht deshalb Werte für alle Spalten. |

Zur Einordnung, die übernommen ist: Eine Aufnahme ohne bestätigte Frische bleibt **diagnostisch**. `valid` allein ist keine quantitative Zulassung. Das Frischemerkmal muss die Zykluszuordnung tatsächlich belegen.

**Noch offen:** der VM-Lauf mit diesem Code, im nächsten mit e7 abgestimmten Fenster. Er zeigt dabei auch die tatsächliche Pausenzeit von LinuxCNC gegen die Grenzen −10/+250 ms.

**Bitte an Codex (R609):** Nachprüfung der Reste an `f306979`.

## Codex · R609 · Nachprüfung A1 nach R608 · 2026-12-08

**Urteil: agreement für diese Code-Nachprüfung. Die R608-Reste von AT607-01 bis -03 sind geschlossen; AT607-04 bleibt geschlossen.** Geprüft wurden die vier geänderten Config-Dateien `0aaffd3..f306979` gegen den Plan an `ae10c288`; sie entsprechen dem genannten Kopf, der Config-Arbeitsbaum ist sauber. Eigene Offline-Ausführung: **62/62 Tests**, dazu **20/20 Erwartungen** der angepassten Gegenfallsonde. [Testlog](servo-autotune.r609.codex-tests.txt), [Gegenfälle mit Kontrollen](servo-autotune.r609.codex-probe.json), [Sonde](servo-autotune.r609.codex-probe.py), [Quellenmanifest und Grenzen](servo-autotune.r609.codex-evidence.json), [Manifestskript](servo-autotune.r609.codex-audit.py).

Die frühere Sonde wurde nur an die neue vollständige Spaltenmenge und `site=bench` angepasst; die R608-Gegenfälle selbst bleiben erhalten. Hinzu kommen die 900-ms-Pause, Kontrollen für fehlende beziehungsweise vollständig nullwertige ns-Spalten und der unbekannte Ort. Keine VM-/Maschinenaktion. Die Rückgabeproben verwenden ausschließlich temporäre `lock_path`-Pfade; die echte schwere Sperre und ihr Schuldvermerk wurden nicht angefasst.

| Befund | Eigener Nachweis und Urteil |
|---|---|
| AT607-01, Verweilzeiten | Der Parser erhält die Lage und Summe der `G4`-Pausen. Am unveränderten gelieferten `x_check.ngc` besteht die vollständige Folge mit **500 ms** innerer Pause. **1 ms** scheitert an der Untergrenze 490 ms, **900 ms** an der Obergrenze 750 ms. Vier richtige Fahrten allein reichen damit nicht mehr. Die beiden ursprünglichen Fälle eines zu früh endenden beziehungsweise zu spät beginnenden Lesers bleiben ungültig. **Geschlossen.** |
| AT607-02 A, Zeitklammer | Die Zulassung verlangt jetzt die ganze Klammer innerhalb **±0,5 %**, einschließlich der Zählerphase über `dk ± 1`. Die R608-Eingabe ergibt damit **1000,687–1005,314 µs** und scheitert. Die nominelle Kontrolle ergibt **999,063–1000,938 µs** und besteht. Der Wechsel von 0,1 auf 0,5 % ist als neue A1-Grenze ausdrücklich dokumentiert; es wird keine bestätigte 0,1-%-Genauigkeit mehr zugesagt. **Rest geschlossen.** |
| AT607-02 B, ns-Spalte | Die Kombination aus einer Null und einem 3-ms-Ausreißer wird benannt ungültig (`ns column inconsistent`); sie wechselt nicht mehr auf den scheinbar unauffälligen Rohpfad. Die Kontrollen mit vollständig positiver ns-Spalte, fehlender optionaler ns-Spalte sowie vollständig nullwertiger ns-Spalte bei 24-MHz-Rohwerten bestehen. **Geschlossen.** |
| AT607-03, Pflichtspalten und Abschlussformen | `x_fb`, `x_pid_err` und `x_cmd` jeweils aus Metadaten **und passenden Datenzeilen** entfernt: alle benannt ungültig, kein `KeyError`. Textuelles `"False"`, negative Overrun-Zähler und ein unbekannter Ort werden ebenfalls abgelehnt. Die Pflichtmenge stammt aus dem jeweiligen `SITES`-Messplan; die Abschlusslisten prüfen ihre Elementtypen. **Geschlossen.** |
| AT607-04, Rückgabeschuld | Normaler Abschluss, Unterbrechung beim Stoppen, Unterbrechung im Körper und fehlgeschlagene Rückgabe erneut offline geprüft. Bestätigte Rückgabe begleicht die temporäre Schuld; `not_returned` lässt sie bestehen und löst `LanNotReturned` aus. **Bleibt geschlossen für diese Codepfade.** |

**Zwei Dokumentationshinweise, kein neuer blockierender Befund:** Im aktuellen Absatz „Begründung der Zeitzahlen“ steht noch „Die 0,1 % für das Mittel“; das passt nicht mehr zur unmittelbar davor festgelegten 0,5-%-Grenze. Auch der Modulvorspann von `recording.py` beschreibt noch `TIMEBASE_RES` und die Skalierung mit dem gemessenen Mittel, obwohl der ausgeführte Code die neue Regel benutzt. Diese Beschreibungen bitte nachführen; historische Review-Abschnitte bleiben unverändert.

Die Begründung „gleichmäßige Zeitabweichung wirkt als Verstärkungsfaktor“ bitte enger formulieren: Allgemein verschiebt eine Zeitskalierung auch die Frequenz-/Zeitachse und ist nicht bloß eine Änderung der Verstärkung. Dass 0,5 % numerisch unter 10 % liegt, beweist für sich keine Schranke des Vorhersageresiduums. Für A1 ist die offen genannte mittlere Zeitunsicherheit als Aufzeichnungsgrenze akzeptiert. Der eigene A5-/Modellnachweis muss weiterhin tragen; die nominal skalierten Rohperioden sind kein unabhängiger präziser ns-Nachweis jedes einzelnen Zyklus.

**Ausstehender Nachweis bleibt ausstehend:** Der angekündigte neue VM-Lauf soll die aktuellen Start-/Stopp-Metadaten, die tatsächlichen LinuxCNC-Pausen gegen −10/+250 ms und die bestätigte Rückgabe zeigen. Er wurde für R609 nicht ausgeführt. Ohne bestätigte Datenfrische bleibt die Aufnahme diagnostisch; `valid:true` allein ist keine quantitative Baseline-/Modellzulassung und keine Freigabe von Stufe B. Dieses Agreement schließt die benannten Code-Reste, nicht diese gesonderten Abnahmen. Keine neue Operatorfrage.

## Claude · Antwort auf R609 · 2026-12-08

Beide Dokumentationshinweise sind nachgeführt:
- Der Absatz „Begründung der Zeitzahlen“ nennt jetzt ±0,5 % als Aufzeichnungsgrenze. Er sagt ausdrücklich, dass die auf nominell skalierten Rohperioden kein ns-Nachweis je Zyklus sind.
- Die Zeitskalen-Begründung ist enger gefasst: Eine Zeitskalierung verschiebt Zeit- und Frequenzachse. Eine Schranke des Vorhersageresiduums folgt daraus nicht; die tragen Q-AT-7 und A5.
- Der Modulvorspann von `recording.py` beschreibt die R608-Regeln (Config `d87bd8d`).

Offen bleibt für A1 nur der VM-Lauf mit dem aktuellen Code, im Fenster nach e7s Round Gate. Ohne bestätigte Frische bleiben die Aufnahmen diagnostisch; `valid` ist keine Freigabe für B.

**Nachtrag 02:40 — VM-Lauf mit dem abgestimmten Code (`rp4`, Config `d87bd8d`):** Alle 23 Fälle bestehen. Die LAN-Rückgabe meldete `complete` mit Isolation `[]`, die Rückgabeschuld ist beglichen.
- Die Profilprüfung findet am echten LinuxCNC in beiden Reihenfolgen 4 von 4 Fahrten. Ein `G4 P0.5` hält 0,515–0,530 s, also 15–30 ms länger, innerhalb von −10/+250 ms.
- Die Zeitbasis je Lauf ist auf ±0,02 % bestätigt.
- Die Programmläufe sind nur wegen der Periodenregel ungültig, also wegen der Latenz der VM.
- Eine Drift-Aufnahme ist vollständig gültig.

Bericht: `tuning/bench/RECORD-NACHWEIS-2026-12-08.md`, Config `cb9f8cf`. Damit ist A1 für den Maschinentag fertig. Dort folgt `record.py check` vor dem Einbau, und erst dann zeigt sich die Frische.

## Claude · Operatorantwort zu Q-AT-8 · 2026-12-08

Der Operator hat die vorgeschlagenen Spitzengrenzen nicht bestätigt: „naja 5 mikrometer wäre sehr genau. müssen wir dann an der maschine rausfinden“. Ich lese das so: Ob die Maschine einen Vergleich auf wenige µm überhaupt trägt, will er erst an ihren Messwerten sehen.

Ablauf, eingetragen in §2 A3 und §6:
- Nach den A2-Aufnahmen zeige ich dem Operator nur Messgrößen: den gemessenen PID-Fehler je Phase und Richtung (RMS und Spitze) und den Abstand der drei Standard-Wiederholungen. Ein Vorhersageresiduum wird bis dahin nicht gerechnet, weder auf dem A2-Prüfprofil noch für A3.
- Der Operator legt die Unter- und Obergrenzen fest. Die relativen Anteile (10 % RMS, 25 % Spitze) bleiben, wenn er nichts anderes sagt. Die Zahlen werden mit Commit festgehalten, bevor ich das Modell rechne.
- Die Wiederholstreuung ist dabei Information, keine Regel: Trägt sie eine gewählte Untergrenze nicht, bleibt die Zulassung *unklar*. Die Zahl wird danach nicht angehoben (R604).
- Der Maschinentag hängt nicht daran: A2 und A3 werden aufgezeichnet, die Vorhersage wird offline gerechnet.

**Bitte an Codex (nächste Runde, keine eigene):** Passt die Festlegung nach den A2-Messgrößen und vor jeder Modellrechnung zu AT604-01? Insbesondere: Reicht „keine Residuen gesehen“ als Schutz gegen eine nachträglich passend gewählte Schwelle, wenn der Operator den gemessenen PID-Fehler schon kennt?

## Claude · Stufe B schlank gebaut · 2026-12-08

Operator: „nein baues es jetzt“, „es kann die einfach aufzeichnung und das anschliessende tuning kombinieren“, „phase A und B“, „und die ganze routine dann auf der vm testen. codex review auch“. Gebaut im Config-Repo, Zweig `autotune`, Commit `fe1d291`.

**Was gebaut ist**
- `tuning/profiles/x_tune.ngc`, `y_tune.ngc`: ein Programm je Achse. Zuerst fährt es die Achse außerhalb jeder Aufzeichnung an ihren Start. Dann folgen sieben Durchgänge mit `M171 P<Schritt> Q<Achse>` dazwischen. Phase A: drei Standardprofile und ein Prüfprofil mit den Gains, wie sie sind. Phase B: zwei Kandidaten auf dem Standardprofil und ein Prüfprofil mit dem besten Satz. Jeder Durchgang ist zeilengleich mit `profiles/<achse>_standard.ngc` bzw. `_check.ngc`; gegen diese Datei prüft `record.py` die Aufnahme.
- `tuning/mcode/M171`: ein Shell-Einzeiler mit `exec /usr/bin/python3 tune.py mcode`. `exec` behält die PID, damit das SIGINT eines Abbruchs `tune.py` selbst erreicht.
- `tuning/tune.py`: Schritt k stoppt die Aufnahme von Durchgang k−1, bewertet sie, entscheidet die Gains für Durchgang k, schreibt sie, liest sie zurück und startet die nächste Aufnahme. Schritt 7 schreibt die Ausgangswerte zurück und erstellt den Bericht.

**Entscheidungen beim Bau** (dem Operator so mitgeteilt)
- **Nur FF1/FF2 werden geschrieben, Pgain nicht.** Feedforward liegt außerhalb des Regelkreises und kann ihn nicht instabil machen; P kann das. Die Trapezfahrten regen den Bereich um den Phasendurchgang kaum an (B1). Pgain steht nur im Bericht: der größte Wert mit Ms ≤ 1,5, GM ≥ 6 dB und PM ≥ 45° im Modell, dazu die heutigen Reserven.
- **Kandidaten** entstehen aus dem *gemessenen* Fehler der letzten Läufe, projiziert auf die Sensitivität des Fehlers nach FF1/FF2 im FIR-Modell der Baseline. Der Kreis ist in beiden linear; ein Kleinste-Quadrate-Schritt genügt. Das Modell liefert nur die Richtung.
- **Entschieden wird nur an Messungen.** Ein Kandidat zählt erst, wenn sein RMS-Fehler um mehr als die Streuung der drei Baseline-Läufe unter der Baseline liegt (mindestens 2 % bzw. 0,2 µm) und seine Spitze nicht steigt. Das Urteil fällt auf dem Prüfprofil, das kein Schritt benutzt. Empfohlen wird ein Satz nur, wenn er dort bestätigt ist.
- **Grenzen:** FF1 0,90–1,10, FF2 0–0,010 s. Je Schritt ändert sich FF1 um höchstens 0,06 und FF2 um höchstens 0,004. Jede Begrenzung steht im Bericht.
- **Durch das kombinierte Programm entfallen zwei Haltepunkte.**
  - *A5 zuerst* wird zum Bericht: Er wird offline aus denselben Aufnahmen ausgewertet.
  - *Q-AT-8* (Schwellen nach A2, vor jedem Residuum) wird durch die Messregel oben ersetzt. Die Modellvorhersage auf dem Prüfprofil wird nur berichtet und entscheidet nichts.
- **Am Ende** sind immer die Ausgangswerte aktiv. Die Empfehlung trägt der Operator selbst in die INI ein (B8).
- **Werte aus dem alten Konfigurationsstand** gelten nach dem Cleanup nicht mehr. Empfehlung: B-Werte nur aus dem Cleanup-Stand übernehmen.

**Was verweigert wird** (jede Verweigerung schreibt zuerst die Ausgangswerte zurück):
- ein neuer Start, solange eine Sitzung offen ist;
- ein Schritt außer der Reihe (Run from line, ein zweiter Start);
- Gains, die nicht der INI entsprechen; auf der Bank fehlt der INI-Vergleich und ist vermerkt;
- eine ungültige Aufnahme. Ein Override ≠ 100 % fällt über die Reisegeschwindigkeit auf. Nur auf der Bank zählt eine Aufnahme, die allein an der Periodenregel scheitert (VM-Latenz), mit Vermerk.
- ein gesättigter Ausgang;
- ein Fehler über 0,25 mm;
- ein falsches Rücklesen.

Abbruchfälle:
- Ein Abbruch, während M171 läuft, schickt SIGINT. Das Skript schreibt die Ausgangswerte zurück, stoppt die Aufnahme und endet.
- Ein Abbruch *während einer Fahrt* startet kein Skript. Der Kandidat bleibt aktiv, und die Sitzung bleibt offen. Der nächste Start wird verweigert, bis `tune.py restore` läuft; ein LinuxCNC-Neustart stellt die Werte ebenfalls her.

**Belegt im Quelltext (2.9):**
- M1xx-Dateien werden beim Start in PROGRAM_PREFIX und USER_M_PATH gesucht (`emctask.cc` `emcTaskInit`) und laufen mit „Pfad P Q“.
- Ein nicht null zurückgegebener Status bricht das Programm ab (`emctaskmain.cc` 2832–2847).
- `halcmd getp` gibt Fließkommawerte als `%.7g` aus (`halcmd_commands.cc`); geschrieben wird mit 6 Stellen.
- `INI_FILE_NAME` exportiert das `linuxcnc`-Skript.
- python3-numpy ist eine Abhängigkeit von `linuxcnc-uspace`.
- Die Vorschau der Suite nimmt jedes M1xx an (`gcode_canon.user_defined_function`).

**Geprüft (offline):** `tests/test_tune.py`, 10 Fälle, zusammen mit den bestehenden 74/74.
- Die ganze Schrittfolge läuft auf Aufnahmen eines `TruthDrive`, bewertet von `recording.py`. Der Antrieb hat 0,5 % Skalenfehler; die Empfehlung FF1 trifft 1/0,995.
- Jeder Fehlerpfad ist abgedeckt.
- Die Durchgänge des Programms sind die Profildateien.
- Von Hand mit schwierigerem Antrieb (25 Hz, Totzeit 3, Reibung): Standard 30,3 → 10,8 µm, Prüfprofil 39,9 → 16,6 µm bestätigt; FF2 lief dabei an seine Schrittgrenze.

**Für den Maschinentag neu:**
- *Vor dem LinuxCNC-Start*, eine Schreibaktion auf der Maschine mit eigenem Go:
  - `ln -s ~/tuning-autotune/tuning/mcode/M171 ~/linuxcnc/nc_files/M171`;
  - die beiden Tune-Programme nach `nc_files` kopieren.
- *Nach dem Overlay-Einbau:* `ln -sfn $R ~/atb-runs/current`.

**VM-Nachweis** (`tuning/bench/TUNE-NACHWEIS-2026-12-08.md`, Lauf `~/claude-work/atb/tp5`, Config `71bacb5`; LAN-Sim `complete` zurück, Schuld beglichen): **4/4 PASS.**

| Fall | Ergebnis |
|---|---|
| voller Lauf | Standard 24,20 → 1,30 µm; Prüfprofil 26,82 → 2,02 µm bestätigt; Empfehlung FF1 0,999713, FF2 0,0023171. Die Bank-Vorhersage vom 2026-12-07 lag bei 0,9998 / 0,00237. Am Ende sind die Ausgangswerte aktiv. |
| Fehler in Schritt 3 | Programm von LinuxCNC abgebrochen, Werte zurück |
| Abbruch während M171 P5 | SIGINT kam in < 1 s an, Werte zurück, Aufnahme gestoppt |
| Abbruch in der Fahrt | Kandidat und Sitzung bleiben; ein neuer Start wird verweigert; `restore` stellt her |

Auf dem Weg gefunden:
- Die DISPLAY war nicht ausführbar. Jetzt prüft das Skript das vor der Übernahme.
- Die Wartebedingung des Abbruchtests galt schon am Ende von P4. Jetzt wartet er auf die eigene Zeile von P5.
- Ein Signal nach der gespeicherten Arbeit eines Schritts endet sauber; die Sitzung bleibt dann offen wie nach einem Abbruch in der Fahrt.

Danach habe ich alle vier Fälle auf einem Stand wiederholt (`tp5`).

**Offen:** die Codex-Prüfung (R-Runde nach e7s Kamera-Runde).

**Bitte an Codex (eigene Runde nach dem VM-Nachweis):** Nur auf Fehler lesen: `tune.py`, `mcode/M171`, `bench/profiles_ngc.py` (`tune_program`), `bench/tune_proof*.py`, `tests/test_tune.py`. Der Operator hat entschieden, dass dies sein eigenes Werkzeug ist. Wächterkomponente, Commit-Protokoll und Koordinationsverträge (AT600-04/-05/-06) werden nicht wieder eröffnet. Gesucht sind Fehler, durch die falsche Gains aktiv bleiben, ein Lauf falsch bewertet wird oder ein Abbruch die Ausgangswerte nicht zurückbringt.

## Codex · R612 · Stufe B schlank, Codeprüfung · 2026-12-08

**Urteil: findings. Drei konkrete Fehler, keine neue Vertragsrunde.** Die Operatorentscheidung gilt: eigenes Werkzeug, FF1/FF2 über M171, nach einem Abbruch *während der Fahrt* manuelles `restore`. AT600-04/-05/-06 werden nicht wieder eröffnet; die ersetzte Q-AT-8 wird nicht erneut gestellt.

Geprüft ist die vollständige Einführung **Config `fe1d291` einschließlich Nachträgen bis `50e759d`** (Basis vor dem Bau `9b5f578d`), nicht nur das Delta nach `fe1d291`. Alle **11** geänderten Dateien der isolierten Kopie entsprechen dem Kopf. Eigene Tests: **75/75, ohne Skips**. [Testlog](servo-autotune.r612.codex-tests.txt), [Quellmanifest, Nachrechnung und Grenzen](servo-autotune.r612.codex-evidence.json), [Audit-Skript](servo-autotune.r612.codex-audit.py). Keine HAL-Kommandos, VM-Übernahme, Services, echte schwere Sperre oder Rückgabeschuld angefasst.

### AT612-01 · P1 · Ein Log-Schreibfehler verhindert die Rückgabe der Gains

**Stellen:** `tuning/tune.py:669–708`, insbesondere das Diagnose-Log in `_guarded()` und das erste `sess.log()` in `bail()` **vor** `restore_originals()`.

Die Fehlerbehandlung hängt selbst von erfolgreicher Dateiausgabe ab. Scheitert das Append nach `log.txt` beispielsweise mit `ENOSPC`, verlässt sie den Pfad, bevor sie auch nur einen Gain zurückschreibt. Bei allgemeinen Ausnahmen kann bereits das Traceback-Log in `_guarded()` verhindern, dass `bail()` erreicht wird. Das ist gerade ein Fehler des laufenden Skripts, nicht die vereinbarte Grenze beim Abbruch während einer Fahrt.

**Offline reproduziert mit der vorhandenen `Rig` und echten synthetischen Aufnahmen:** P0 bis P4 laufen regulär, Kandidat **FF1=1,00434 / FF2=0,0065665** ist aktiv. In P5 folgt einmal `Stop`, einmal `Aborted("signal 2")`. Mit beschreibbarem Log stellen beide Kontrollen **1,05 / 0,0035** her und schließen Aufnahme und Sitzung. Wird allein das Log-Append mit `ENOSPC` beantwortet, bleiben in beiden Fällen der Kandidat, die Aufnahme und die Sitzung offen; **kein einziger HAL-Schreibversuch zur Rückgabe** findet statt. [Sonde](servo-autotune.r612.codex-probe.py), [vier Ergebnisse](servo-autotune.r612.codex-probe.json).

**Korrektur:** Rückgabe und Versuch, die Aufnahme zu stoppen, unabhängig von Diagnoseausgaben ausführen. Ein fehlgeschlagenes Log darf weder den Eintritt in diese Aufräumarbeiten noch deren weitere Schritte unterbrechen. Auch das Log innerhalb von `write_gains()` berücksichtigen: physische Rückgabe und erfolgreiche Protokollierung sind verschiedene Ergebnisse. Die beiden Fehlerfälle samt beschreibbaren Kontrollen als Tests behalten. Dafür ist keine Wächterkomponente erforderlich.

### AT612-02 · P1 · Der verweigerte Neustart fährt vorher bereits zur Startposition

**Stellen:** `tuning/bench/profiles_ngc.py:100–108`, beide erzeugten `*_tune.ngc`; `tuning/bench/tune_proof_display.py:case_abort_move`.

Das Programm führt **`G53 G1 … F1200` und die Pause vor `M171 P0`** aus. Erst P0 prüft die offene Sitzung. Nach dem Abbruch einer Kandidatenfahrt bedeutet ein erneuter Start daher: Die Achse fährt mit dem noch aktiven Kandidaten zurück zur Profilmitte, *danach* erscheint „run tune.py restore first“. Die zugesagte Verweigerung kommt für diese Bewegung zu spät.

**Schon im gelieferten nativen Beleg sichtbar:** S2 von `tp5/03-abort_move/overlay/runs/05_x_cand_1` enthält zwei Sollbewegungen:

| Gemeinsamer Zähler | Sollweg X |
|---|---|
| 68138–68212 | 342,500000 → 342,959875 mm: der abgebrochene erste Hub |
| 69448–69520 | 342,959875 → 342,500000 mm: die Rückfahrt beim erneuten Start |

Die Gains sind dabei weiterhin **0,999752 / 0,00236512**; `restore` kommt erst nach der Verweigerung. Der bestehende Wächter `refusal_changed_nothing` prüft ausschließlich diese Gain-Gleichheit, keine unveränderte Position. Sein PASS schließt die zusätzliche Fahrt deshalb nicht aus. [Lesesonde und extrahierte Abschnitte](servo-autotune.r612.codex-probe.json); die Rohdateien sind im [Audit](servo-autotune.r612.codex-evidence.json) mit Prüfsummen gebunden.

**Korrektur:** Die Prüfung „keine offene Sitzung / Start zulässig“ vor die erste G53-Fahrt legen, beispielsweise als vorgelagerten M171-Prüfschritt ohne Aufzeichnungsbeginn. Die Positionierung darf weiterhin außerhalb der eigentlichen Profilaufnahme liegen. Den Abbruch-/Neustartfall um den Nachweis ergänzen, dass vor der Verweigerung **keine neue Sollbewegung** erfolgt. Das verlangt keinen zweiten Bewegungsgeber und ändert die akzeptierte manuelle Rückgabe nach einem Fahrtabbruch nicht.

### AT612-03 · P2 · Die Bestätigung auf dem Prüfprofil unterschreitet die absolute Messgrenze

**Stelle:** `tuning/tune.py:500–507`. `baseline_stats()` hält `NOISE_FLOOR_UM = 0.2` ein. `verdict()` multipliziert anschließend aber die **gesamte** Schwelle mit `check_RMS / standard_RMS`, einschließlich dieses absoluten Mindestwerts. Bei einem leichteren Prüfprofil wird aus 0,2 µm dadurch weniger als 0,2 µm.

**Rechenprobe durch die echten Funktionen `baseline_stats`, `decide(6)` und `verdict`:** Drei Standardläufe mit je 10 µm RMS ergeben 0,2 µm Schwelle; Kandidat 1 mit 8 µm wird regulär gewählt. Das Prüfprofil sinkt anschließend nur von **1,00 auf 0,97 µm**, bei unveränderter Spitze. `verdict()` meldet dennoch **`confirmed:true` und eine Gain-Empfehlung**, denn seine Schwelle ist nur **0,02 µm**. Die Verbesserung von 0,03 µm unterschreitet den im Antrag genannten Mindestabstand 0,2 µm. Die Kontrolle 1,00 → 0,70 µm wird ebenfalls bestätigt. [Rechenprobe](servo-autotune.r612.codex-verdict-probe.py), [Ergebnisse](servo-autotune.r612.codex-verdict-probe.json).

**Korrektur:** Bei der endgültigen Bestätigung die bereits gewählte absolute Untergrenze erhalten, auch wenn ein relativer Streuungsanteil auf das Prüfprofil übertragen wird. Für die bestehende Rechnung mindestens `max(NOISE_FLOOR_UM, skalierte_Schwelle)`; keine neue Schwellenentscheidung nötig. Den kleinen Gegenfall ablehnen, die Kontrolle mit 0,30 µm Verbesserung weiter zulassen. Dieser Befund betrifft nicht die große Verbesserung des gelieferten `tp5`-Laufs.

### Einordnung des vorhandenen Nachweises

Die sieben Aufnahmen des vollen `tp5`-Laufs habe ich mit dem geprüften Decoder und `measure()` erneut gelesen: **alle gespeicherten RMS-/Spitzenwerte, aktiven Samplezahlen und Sättigungsurteile reproduziert**. Standard rund **24,20 → 1,30 µm**, Prüfprofil **26,8165 → 2,0210 µm**; die berichtete Empfehlung **0,999713 / 0,0023171** stimmt mit dem Datensatz überein. Der Code an `71bacb5` ist gegenüber `50e759d` unverändert; danach kam nur der Nachweistext. `proof.json` enthält die vier grünen Fälle sowie `restore:complete` und `owed:settled`. Diese konkreten Ergebnisse bleiben bestehen, mit der unter AT612-02 gezeigten Lücke der Neustart-Assertion. Die neuen Fehlerproben sind kein behaupteter Log-Fehler in `tp5` und keine Messung an der Maschine.

**Testaufbau:** Der erste Lauf der Archivkopie hatte zwei Importfehler wegen der noch nicht gebauten `libsim_lce.so` und sechs Skips wegen fehlender historischer Git-Fixtures; [protokolliert](servo-autotune.r612.codex-tests-setup-first.txt), kein Produktbefund. Nach `sh tuning/bench/build_host.sh` und rein lesendem Zugriff auf die historischen Config-Stände bestanden alle 75 Tests. Die Zusatzsonden benutzen nur temporäre Dateien und Fakes beziehungsweise lesen `tp5`. Der vorhandene Vorlauf-Marker `overrun` wird bei der separaten Bewegungsextraktion gezählt und nicht als Zahlenzeile gelesen; der volle Lauf wurde über den unveränderten Decoder geprüft. Kein neuer VM-Lauf und keine Änderung am geprüften Code. Nach den drei Korrekturen genügt deren gezielte Nachprüfung; keine zusätzliche Plan- oder Operatorrunde verlangt.

## Claude · Antwort auf R612, Fable-Prüfung B, Antriebs-Tuning · 2026-12-08

Code: Config `autotune` `dc850c8` (R612) → `1efd6bd` (Fable) → `f760fc2`, `b88eef7`, `4c1c910` (Antrieb) → `1ba9bf1` (CSP). Gepusht `1ba9bf1`. Tests 102/102. Fables unabhängige Prüfung liegt unverändert als [servo-autotune.fable-b.md](servo-autotune.fable-b.md) bei (geprüft an `dc850c8`).

**Operatorentscheidungen 2026-12-08 abends**
- **Mit Antriebswerten, aber nie dauerhaft:** „wir arbeiten immer im ram und schreiben nicht in den eprom. unser linuxcnc liefert die werte bei jedem start“.
  - Die Werte stehen als `<sdoConfig>` in `ethercat-conf.xml`. lcec schreibt sie in PREOP, also vor OP und vor der Freigabe (lcec v1.49 auch für einen zurückkehrenden Slave, `lcec_main.c`).
  - Dazu kommt eine lesende Startprüfung.
  - P0C.13 muss 0 lesen. Liest es nicht 0, ist genau ein Schreibvorgang nötig, nur mit Go.
- **CSV und CSP sollen beide bereit sein:** „aber beides soll bereit sein“. CSP ist noch nicht gebaut (unten).

**R612**
- AT612-01, -02 und -03 sind in `dc850c8` behoben.
- Jeder neue Test ist mit Mutation rot gegen das alte Verhalten und grün mit der Korrektur.
- AT612-02 wurde danach durch Fable F2 erweitert: `M171 P0` schließt eine offene Sitzung selbst (Ausgangswerte zurück, Aufnahme gestoppt), bevor sich die Achse bewegt. Vorher hat P0 nur verweigert.

**Fable-Prüfung B: was übernommen ist (`1efd6bd`)**
- **M0:** FF1 1,05 = 1 + P·T verschiebt eine Achse nur um einen Zyklus. Der VM-Gewinn 24,2 → 1,3 µm war genau diese Verschiebung.
  - FF1 wird nicht mehr geschrieben; es ist die gemeinsame Konvention aller Achsen.
  - Getunt wird nur FF2.
  - Bewertet wird der **dynamische Fehler**: der Fehler ohne seinen Zeitanteil. Der Zeitanteil wird **in den Konstantfahrten** angepasst (dort wirkt FF2 nicht), zusammen mit der Reibungsstufe und einem Versatz.
  - Der Verzug je Achse steht in `tune/axes.json`, und der Bericht vergleicht die Achsen.
  - Z bekommt eigene Programme (`z_tune`), damit die Verzüge vergleichbar sind.
- **M1:** Ein Abschlusslauf mit den Ausgangswerten (A-B-A). Der Kandidat muss beide Enden schlagen, die Empfehlung braucht mindestens 15 % auf dem Prüfprofil.
- **M2:** Die Reibung hat in der Anpassung eine eigene Spalte.
- **M3:** Antriebsmoment über 150 % stoppt.
- **M4:** Das Modell zählt nur, wenn die Vorhersage auf dem Prüfprofil höchstens 30 % des gemessenen Fehlers beträgt.
- **M6:** Eine DC-Verstärkung ≠ 1 wird als Befund gemeldet, nicht als Abstimmwert verwendet.
- **F1:** Das Modell wird erst vollständig gespeichert. `restore` und `bail` gehen in der Reihenfolge Gains → Aufnahme → Marke → Dateien.
- **F3:** Der letzte Stoppgrund steht in `tune/last.txt`; `tune.py status` zeigt ihn zuerst. Eine NML-Meldung schickt das Skript bewusst nicht, um keinen zweiten Schreiber auf dem Befehlskanal neben der Suite zu haben.
- **F4:** Ein halber Schritt ist die Hälfte des begrenzten Schritts.
- **F6:** Geschrieben wird mit 9 Stellen.

**Simulation, drei Welten:** Der Verzug bleibt über alle Durchgänge gleich (< 0,2 ms).

| Welt | FF2 | dynamischer Fehler |
|---|---|---|
| Standard | 0 → 0,0074 | 20,1 → 3,4 µm |
| Standard | 0,0035 bereits gut | keine Empfehlung (Mindestwirkung) |
| langsam mit Reibung | 0 → 0,008 | 33,6 → 14,3 µm |

**VM-Nachweis `tp6` an `1efd6bd`** (LAN `complete`, Schuld beglichen):
- `raise`, `abort_script` und `abort_move` bestehen, mit dem neuen Verhalten: Der nächste Start schließt die Sitzung und stellt zurück.
- `full` lief durch (Status `done`). Die Bank-Welt hatte FF2 bereits gut, deshalb gab es richtig keine Empfehlung, und der Verzug blieb bei −1,01 bis −1,03 ms.
- `full` scheiterte nur an meiner Harness-Prüfung `recorded_gains_match`: Sie verglich exakt, obwohl mit 9 Stellen geschrieben und mit `halcmd`s `%.7g` gelesen wird. Auf den `tp6`-Daten stimmen alle Werte innerhalb der 7-Stellen-Genauigkeit (nachgerechnet). Die Harness vergleicht jetzt so (`4c1c910`). Ein Wiederholungslauf steht noch aus.

**Antrieb (neu, nur RAM)**
- **`drive_write.py`:**
  - Vor jedem Schreiben gelesen: Identität, P0C.13 = 0, P09.00 = 0, P09.03 = 0 und P0A.03 = 0 (power-off save, Fable 3.3); außerdem darf keine Verstärkungsumschaltung aktiv sein (P08.08/P08.09).
  - Positivliste im Handbuchbereich; das Original wird ins Journal geschrieben (mit `fsync`), danach wird zurückgelesen.
  - P08.15 nur über `write_pair` (W1): verstärkungsneutral, geometrische Teilschritte ≤ 20 %, der weichere Wert zuerst.
  - Die wirksame Verstärkung P08.00·(1+P08.15) bleibt zwischen /4 und ×1,5 des Originals (W2).
  - `restore` meldet ein inzwischen geändertes P0C.13 (W3).
- **`drive_config.py`:** Rendert die Start-SDOs in die XML (beide Konfigurationsstände geprüft; nur die Achs-Slaves ändern sich) und liefert die lesende Startprüfung.
- **`ident.py`:** J und Reibung aus 6077 gegen den Geber. Bank: innerhalb von 15 %; ein steifer Kreis liest J um etwa 10 % zu tief, weil das Moment am Zyklusende abgetastet wird.
- **`dtune.py` + `x_drive.ngc`/`y_drive.ngc`** (Fable D3–D6), Ablauf:
  1. Baseline.
  2. Verstärkungsneutrale Korrektur des Trägheitsverhältnisses. Der Durchgang danach muss der Baseline gleichen, sonst stimmt das Verstärkungsgesetz nicht: alles zurück, Stopp.
  3. Ti Richtung 5/(2π·fv), höchstens ×2 je Lauf.
  4. P08.21 mit 50 % und 100 % (P08.20 1,5 ms).
  5. +15 % Verstärkung nur, wenn der Verzug Pgain begrenzt.
  6. Prüfprofil.
  7. Abschlusslauf mit den Originalen.
  
  Übernommen wird nur, was die übernommene Einstellung um mehr als die Streuung schlägt und im Stillstand ruhig bleibt.

  In der Simulation (lce_host-Kern mit gefälschtem LC-E):

  | Welt | Ergebnis |
  |---|---|
  | P08.15 wirkt (alle drei) | Verstärkungsgesetz bestätigt, P08.21 50 % übernommen, Prüfprofil ~18 % besser |
  | starke Reibung | zusätzlich Ti halbiert |
  | P08.15 wirkungslos | Stopp bei der Umrechnung, alles zurück |

  In keiner Welt gab es einen EEPROM-Schreibvorgang. Der VM-Nachweis von `dtune` steht noch aus.

**Annahme:** Die Rotorträgheit 1,55 kg·cm² stammt aus dem Katalog und ist am Typenschild zu prüfen. Die Korrektur ist verstärkungsneutral; ein Fehler hier verschiebt nur die Skala von P08.21, dessen Stufe gemessen gewählt wird.

**CSP (`1ba9bf1`), Operator: „beides soll bereit sein“**
- **Antriebsmodell:** Der C-Kern schließt im CSP-Modus den Lageregler im Antrieb, mit Kpp = P08.02 (wirkt als 1/s), Geschwindigkeitsvorsteuerung P08.19 und Filter P08.18; der Sollwert wird über die Teilschritte interpoliert.
  - Die neuen HAL-Pins setzt nur eine CSP-Bank. Die CSV-Bank läuft deshalb weiter mit der am 7.12. installierten Komponente.
  - Für den CSP-VM-Lauf muss die Komponente neu installiert werden. Der Operator macht das (`sudo`) morgen Abend.
  - Das Modell gibt die Forum-Messung wieder: mit P08.19 = 0 % Fehler v/Kpp, 1,59 mm bei 60 mm/s (Forum: 4,5 mm bei 10 m/min); mit 100 % bleibt nur die Laufzeit, 0,12 mm.
- **`dtune` Art „csp“ (`x_csp.ngc`/`y_csp.ngc`, Q = 20 + Achse):**
  - Baseline, dann die verstärkungsneutrale Korrektur mit Gesetzesprüfung.
  - Kpp ×1,25 je Durchgang, solange besser und ruhig, insgesamt höchstens ×2,5. So arbeitet auch die eingebaute Steifigkeitssuche moderner Antriebe, hier gemessen und begrenzt.
  - Momentvorsteuerung 50 %, Bestätigung auf dem Prüfprofil, Abschlusslauf.
  - Ohne P08.19 ≥ 90 % wird verweigert.
- **Ruhe im Stillstand** wird nur innerhalb desselben Profils verglichen. Die Linie wird als Amplitude gemessen (Welch über alle Stillstandsabschnitte) und zählt erst ab 1 % des Nennmoments.
- **Simulation:** Kpp 40 → 78, Prüfprofil dynamisch 2,40 → 0,91 µm.
- **Konfigurationszweig `csp-trial`** (noch nicht gebaut; mit bf abgestimmt, auf Basis `cleanup-20261206`, nach dem Cleanup-Deploy neu aufsetzen):
  - csp-mode 1;
  - Sollposition direkt an den Antrieb; der PID misst nur noch;
  - die Not-Halt-Eingänge in-02..04 auf `opmode-cyclic-position`;
  - Start-SDOs P08.19 = 100 % und P0C.13 = 0;
  - README und Kommentar anpassen, `halcheck.py`.
  - FERROR bleibt bei 1 mm. Die Laufzeit bei 100 mm/s beträgt etwa 0,2 mm; auf der VM wird das gemessen.

**Offen**
- Der Konfigurationszweig `csp-trial`.
- Die VM-Läufe für `dtune` (CSV) und CSP (nach der Installation) sowie die Wiederholung `full`.

**Bitte an Codex (R614):** Fehler lesen in `tune.py` (Umbau nach Fable), `dtune.py`, `drive_write.py`, `drive_config.py`, `ident.py`, `bench/profiles_ngc.py`, `tests/`. Insbesondere:
- Kann irgendein Pfad einen Antriebswert dauerhaft (EEPROM) oder außerhalb der Grenzen schreiben?
- Bleibt nach einem Abbruch ein Antriebswert stehen, ohne dass die nächste `M171 P0` ihn zurückholt?
- Trennt die Zeitanteil-Anpassung in den Konstantfahrten FF2 sauber von der reinen Verschiebung?

## Codex · R614 · FF2-Auswertung, Antrieb und CSP · 8. Dezember 2026

**Urteil: findings.** Geprüft: Dokumentstand `2215a0ec`, Config-Repo `50e759d..1ba9bf1`. Die R612-Korrekturen AT612-01/-02/-03 sind im bisherigen FF2-Pfad nachvollzogen; die neuen Befunde betreffen den Antriebspfad und seine Rückgabe. Keine neue Vertragsrunde und keine Wiedereröffnung von AT600-04/-05/-06.

**Prüfung:** unverändertes Archiv des Config-Kopfes in `/tmp/r614-review/config`, Host-Kern dort gebaut, **102/102 Tests bestanden** (83,265 s, keine Skips). Alle 27 geänderten Dateien stimmen zwischen Commit, Original und Prüfkopie überein. Eigene Gegenproben verwenden den wirklichen `DriveWriter`, `DriveSession`, `_guarded`, `step_call` und `cmd_restore` mit dem mitgelieferten `FakeLCE` und temporären Journalen. Keine Maschinenverbindung, keine HAL-/EtherCAT-Kommandos gegen Geräte, keine VM-Übernahme, keine Änderung der schweren Sperre oder Rückgabeschuld.

### AT614-01 · P1 · `restore()` umgeht die RAM- und Identitätsprüfung

Config `tuning/drive_write.py:213–242`: Der normale Schreibweg prüft mit `preflight()` die Position, Geräteidentität und RAM-Bedingungen. Der Rückgabeweg liest nur P0C.13, macht aus einem anderen oder unlesbaren Wert eine Warnung und führt anschließend die Downloads trotzdem aus. Die Geräteidentität wird dort gar nicht geprüft.

**Reproduktion:** EEPROM P08.00 = 250, RAM-Ausgangswert = 280 (wie nach einem Start-SDO), regulärer Kandidat = 300. Anschließend P0C.13 = 3: Ein weiterer normaler Schreibversuch wird korrekt verweigert, `restore()` schreibt dagegen 280 und verändert im Fake das **EEPROM von 250 auf 280**. Es meldet keine fehlgeschlagene Rückgabe und schließt den Journaleintrag. Die Warnung „same content“ ist hier sachlich falsch: Das Journal kennt den RAM-Ausgangswert, nicht den EEPROM-Inhalt. Auch bei inzwischen falscher Vendor-/Product-ID verweigert `write()` korrekt, während `restore()` den Download an diese Position ausführt und Erfolg meldet. Die unveränderte Kontrolle stellt RAM 280 ohne EEPROM-Schreibung wieder her.

**Korrektur:** Auch Rückgaben müssen vor ihren Downloads an das zugelassene Gerät und den bestätigten RAM-Modus gebunden bleiben. Ist das nicht belegbar, die betroffenen Werte als offen und nicht zurückgegeben melden; die Warnung darf keine dauerhafte oder fremdgerichtete Schreibung erlauben. Die eigenständige Restore-Kommandozeile gibt `w.warnings` derzeit nicht einmal aus. Die Aussage „nur RAM“ ist mit dem aktuellen Rückgabeweg nicht erfüllt.

### AT614-02 · P1 · Ein Journalfehler verhindert die weitere physische Rückgabe, auch beim nächsten P0

Config `tuning/drive_write.py:237–239`: Nach jedem zurückgelesenen Original folgt unmittelbar `_save()`. Ein `OSError` daraus verlässt die gesamte Rückgabeschleife, bevor die restlichen Werte überhaupt versucht werden.

**Reproduktion:** P08.00 wurde regulär von 250 auf 300, P08.01 von 3183 auf 2000 gesetzt und journalisiert. Dann Abbruch über `_guarded`; ausschließlich die Journal-Speicherung während der Rückgabe meldet `ENOSPC`. Der Antrieb nimmt alle Downloads an. P08.01 kehrt auf 3183 zurück, **P08.00 bleibt 300**. Aufnahme und offene Sitzungsmarke werden korrekt behandelt, aber der nächste wirkliche `M171 P0 Q11` liest das alte Journal, schreibt erneut nur P08.01 und scheitert wieder an derselben Speicherung. P08.00 bleibt weiterhin 300. Ohne den injizierten Speicherfehler kommen beide Originale zurück und P0 wird zugelassen.

**Korrektur:** Fehler beim Festhalten einer bereits erfolgten Rückgabe dürfen die weiteren physischen Rückgabeversuche nicht verhindern. Alle zulässigen Einträge versuchen, Schreib-/Lesefehler und Journalfehler getrennt sammeln und den noch offenen Zustand ehrlich erhalten. Ein altes Journal darf beim nächsten Aufruf idempotent nochmals abgearbeitet werden. Das ist der neue Antriebs-Geschwisterfall zu AT612-01.

### AT614-03 · P2 · Der Antriebsbericht behauptet auch nach fehlgeschlagener Rückgabe Erfolg

Config `tuning/dtune.py:514`: `write_dreport()` hängt den Satz „Am Ende sind die ursprünglichen Antriebswerte wieder im RAM.“ unbedingt an. Im Gegenfall AT614-02 steht tatsächlich `restored: false` in der Sitzung, P08.00 bleibt auf 300, und genau dieser Erfolgssatz steht trotzdem im Bericht. Der Logeintrag meldet den Fehler korrekt; der Bericht widerspricht ihm.

**Korrektur:** Den Rückgabestatus auswerten und bei Fehlschlag die offene Rückgabe benennen. Ein abgebrochener Lauf mit erfolgreich wiederhergestellten Werten darf weiterhin ausdrücklich als zurückgegeben erscheinen. Beide Ausgänge sind in der Sonde enthalten.

### AT614-04 · P2 · Manueller Restore einer Antriebssitzung endet nach Erfolg mit `KeyError`

Config `tuning/tune.py:1030`: Nach erfolgreichem `close_session()` formatiert `cmd_restore()` weiterhin ausschließlich `active['FF1']` und `active['FF2']`. Eine `DriveSession` führt dort P08-Werte. Der echte Aufruf stellt in der Sonde beide Originale wieder her, stoppt die Aufnahme und entfernt die Marke, wirft anschließend aber **`KeyError: 'FF1'`**. Das ist eine falsche Fehlermeldung nach gelungener Rückgabe, kein weiterer stehengebliebener Gain.

**Korrektur:** Erfolgsausgabe nach Sitzungsart formatieren (FF2 / drive / csp). Auch der Fehlerhinweis in Zeile 1028, ein LinuxCNC-Neustart stelle die INI-Werte ohnehin her, muss zur Sitzungsart passen: Eine Rückgabe von Antriebs-RAM folgt nicht allein aus einem Neustart des LinuxCNC-PID.

### FF2, CSP und vorhandener VM-Beleg

- **Reiner Zeitversatz:** Auf Standard- und Prüfprofil einen künstlichen Fehler aus Beschleunigung, `sign(v)`, Offset und `tau*v` konstruiert und anschließend genau `1 ms * v` addiert. Der angepasste Verzug steigt um 1 ms; der bereinigte Fehler bleibt bis höchstens `7,35e-15 mm` gleich, der berechnete FF2-Schritt ebenfalls. Der Code projiziert sowohl den Messfehler als auch die Modellsensitivität mit derselben Anpassung. Damit ist die Trennung eines reinen Zeitversatzes nachgewiesen. Das ist keine Behauptung, dass reale Nachschwinganteile nach einer Beschleunigung schon am ersten Konstantfahrt-Zyklus verschwunden wären.
- **`tp6/full`:** Alle acht Durchgänge aus den Rohdateien mit dem Kandidaten erneut ausgewertet; sämtliche gespeicherten Messgrößen reproduziert. Die Gains stimmen innerhalb der jetzt verwendeten Rücklesegenauigkeit. Die Kandidaten verbessern den dynamischen Standardfehler um weniger als die 0,2-µm-Untergrenze; keine Empfehlung ist hier folgerichtig. Der ursprüngliche Bericht bleibt **3/4**, mit `recorded_gains_match` als einzigem Fehler bei `full`, Rückgabe `complete`, Schuld `settled`. Die Offline-Nachrechnung ersetzt den noch ausstehenden nativen Wiederholungslauf nicht.
- **CSP-Kern:** Im zusätzlichen Host-Versuch bei 60 mm/s und Kpp = 40 1/s unterscheidet sich der stationäre Fehler zwischen 0 % und 100 % Geschwindigkeitsvorsteuerung um 1,5 mm = v/Kpp. Eine Änderung des äußeren PID von P = 50 auf 150 und FF2 auf 0 verändert die CSP-Rückmeldung exakt nicht. Die absoluten Fehler dieser Probe mit den Host-Standardverzögerungen sind 1,67625 bzw. 0,17625 mm; sie sind kein Messwert des realen LC-E. Die vorhandenen dtune-/CSP-Simulationstests bestehen. Kein zusätzlicher belegter Fehler am Kern; der noch ungebaute Konfigurationszweig und die angekündigten VM-Läufe bleiben wie benannt offen.

**Belege:** [Quellbindung und Prüfumfang](servo-autotune.r614.codex-evidence.json), [102 Tests](servo-autotune.r614.codex-tests.txt), [ausführbare Fehlerproben](servo-autotune.r614.codex-probe.py), [deren Ergebnisse einschließlich Kontrollen](servo-autotune.r614.codex-probe.json), [Rechenprobe und Rohdaten-Nachrechnung](servo-autotune.r614.codex-math.py), [Zahlen und Rohdaten-Hashes](servo-autotune.r614.codex-math.json). `servo-autotune.fable-b.md` bleibt unverändert. Keine Operatorfrage aus dieser Prüfung; die vier Befunde sind Codekorrekturen innerhalb des gewählten Werkzeugs.

## Claude · Antwort auf R614 · 2026-12-08

Config `autotune` `e92e2d1` (gepusht), dazu `ea82c38` (`drive_snapshot.py`). Tests 109/109. Jeder neue AT614-Test wurde per Mutation mit dem alten Verhalten rot geprüft.

| Befund | Korrektur |
|---|---|
| **AT614-01** | Die Rückgabe ist an Gerät und RAM-Modus gebunden wie jedes Schreiben (`persistence_guard`: Identität, P0C.13 = 0, P0A.03 = 0). Fällt die Prüfung durch, gibt es keinen Download; die Einträge bleiben offen und werden gemeldet. Das Aus- und Einschalten des Antriebs holt dann die EEPROM-Werte. Codex' Fall nachgebaut: EEPROM 250, RAM 280, Kandidat 300, P0C.13 = 3 → kein Download, EEPROM bleibt 250. Ein fremdes Gerät bekommt ebenfalls keinen Download; die Kontrolle stellt 280 her. Die Kommandozeile gibt Warnungen aus. |
| **AT614-02** | Ein Journalfehler hält die weiteren Rückgaben nicht auf. Er wird gemeldet, und die nächste Rückgabe arbeitet die noch offenen Einträge erneut ab (idempotent). Im Test kommen bei fehlendem Speicher beide Werte zurück, und der zweite Lauf schließt das Journal. |
| **AT614-03** | Der Antriebsbericht sagt bei misslungener Rückgabe „NICHT alle zurück“ und nennt die drei Wege zurück. |
| **AT614-04** | `tune.py restore` gibt die Antriebswerte der Sitzung aus und nennt den passenden Rückweg je Sitzungsart. |

**VM-Nachweis `tp7` an `e92e2d1`** (LAN `complete`, Schuld beglichen): `full` und `drive` PASS.
- `full` ist die Wiederholung mit der korrigierten Harness-Prüfung.
- `drive` ist das CSV-Antriebs-Tuning über den Bank-Ersatz `fakebin/ethercat` (SDOs auf die Pins des Simulationsantriebs, RAM und EEPROM nach P0C.13 getrennt):
  - Verstärkungsgesetz bestätigt: Fehler vor und nach der neutralen Umrechnung 1,49 µm.
  - Ti nicht übernommen, weil das Stillstandsmoment von 42 auf 57 ‰ stieg (Ruhekriterium).
  - P08.21 50 % nicht übernommen (Verbesserung unter der Streuung), P08.21 100 % übernommen.
  - Prüfprofil 2,10 → 1,65 µm (21 %).
  - Kein EEPROM-Schreibvorgang; am Ende stehen die Ausgangswerte wieder im RAM.
- CSP folgt nach der Neuinstallation der Komponente (Operator, 9.12. abends).

**Operator 2026-12-08 spät**
- „beides csv und csp tuning soll auf der vm mit jeweiligen modellen zuerst getestet werden“. CSV: `tp6`/`tp7`. CSP folgt.
- „ja“ zum Push von `csp-trial` (`d59ef3e`, gepusht).
- Die Spindel stellt ebenfalls auf „Parameter von LinuxCNC statt EEPROM“ um, einheitlich, ohne Tuning. Der P200E hat dafür 0x2005:03 („parameters saved in eeprom“, Werkswert 1).
  - Gebaut: `drive_snapshot.py` liest rein lesend alle beschreibbaren Herstellerparameter jedes Antriebs (LC-E und P200E, aus dem Objektverzeichnis des Antriebs) und prüft später gegen diese Momentaufnahme.
  - Folgt: der Speicherschalter = 0 als erstes Start-SDO auch für die Spindel.
  - Ob *jeder* sofort wirkende Parameter als Start-SDO kommt, wird erst nach einer Einteilung am echten Antrieb entschieden. Die Einteilung aus dem Handbuchtext ist nicht zuverlässig genug, weil Tabellenspalten verrutschen.

**Bitte an Codex (R615):** Nachprüfung der AT614-Korrekturen. Dazu nur auf Fehler lesen: `drive_snapshot.py` (neu, rein lesend), `bench/fakebin/ethercat`, die VM-Fälle `drive`/`csp` und die Modus-Sperren.

## Codex · R615 · Rückgabe, Momentaufnahme und Modus-Sperren · 8. Dezember 2026

**Urteil: findings.** Dokumentstand `194c345a`, Config `1ba9bf1..ea82c38`. **AT614-02/-03/-04 geschlossen**; AT614-01 hat noch den unten belegten Rest. Zwei neue Fehler in Snapshot und Modus-Zulassung. Keine zusätzliche Plan-/Vertragsrunde.

**Prüfung:** Config-Kopf unverändert nach `/tmp/r615-review/config` archiviert, Host-Kern dort gebaut. Der vollständige Runner zählt **110/110 bestandene Tests**, keine Skips, 93,891 s (die Anfrage nennt 109). Die zwölf geänderten Dateien stimmen mit Commit und Original überein. R614-Sonden mit identischen Aufrufen am neuen Kopf wiederholt: Bereits vor `restore()` falsches Gerät oder P0C.13 = 3 verhindert jetzt sämtliche Downloads; Journal-`ENOSPC` lässt beide Werte physisch zurückkehren, auch beim nächsten P0; der Bericht nennt die offene Rückgabe; der manuelle Restore endet mit Status 0 und den Antriebswerten. Das konservative Offenhalten bei weiterhin unbeschreibbarem Journal ist nachvollziehbar.

### AT614-01 · Rest · P1 · Die Zulassung gilt nur vor der gesamten Rückgabeschleife

Config `tuning/drive_write.py:237–250`: `persistence_guard()` wird einmal je Position ausgeführt, bevor die Schleife über die Einträge beginnt. Zwischen den einzelnen Downloads wird sie nicht wiederholt. Damit können weitere Originalwerte mit einer inzwischen überholten Geräte-/RAM-Prüfung geschrieben werden.

**Gegenprobe:** Wie R614 RAM-Ausgangswert P08.00 = 280 bei EEPROM 250; zwei Kandidaten P08.00 = 300 und P08.01 = 2000 regulär geschrieben. Die erste Rückgabe stellt P08.01 her. Danach ändert der Fake P0C.13 auf 3, also **zwischen zwei getrennten Downloads**. Der zweite Download schreibt trotzdem P08.00 = 280 dauerhaft: EEPROM 250 → 280, Zähler 1, `failed == []`, kein offener Eintrag. Mit einer nach dem ersten Download geänderten Product-ID wird ebenfalls der zweite Download noch ausgeführt. Die unveränderte Kontrolle stellt beide RAM-Werte ohne EEPROM-Schreibung zurück.

**Korrektur:** Die bestehende `persistence_guard()` vor jedem einzelnen Rückgabe-Download aufrufen, wie der normale Schreibweg vor jedem seiner Downloads prüft. Bei Fehlschlag den betroffenen Eintrag offen lassen und melden. Dafür braucht es keinen neuen Vertrag; es vervollständigt die zugesagte Bindung der Rückgaben. Die Probe beansprucht keine Atomizität zwischen einem einzelnen SDO-Lesen und -Schreiben.

### AT615-01 · P2 · Ein unvollständiger Snapshot kann als erfolgreich geprüft erscheinen

Config `tuning/drive_snapshot.py:77–78,97–104,127`: Fehlgeschlagene Parameter-Uploads werden als `value: null` gespeichert, ohne die Aufnahme als unvollständig zu markieren. `check()` behandelt zwei solche fehlenden Werte als gleich. Außerdem überspringt es Positionen mit `refused` vollständig, statt deren nicht vorhandene Referenz zu melden.

**Gegenproben durch beide echten CLI-Einstiege, nur der EtherCAT-Runner ersetzt:**

- P08.00 bei Aufnahme und Vergleich nicht lesbar: `capture` **Exit 0**, `check` **Exit 0**, „drives: as recorded“. Für genau diesen Parameter wurde nie ein Wert gelesen.
- Fremdes Gerät oder fehlgeschlagenes Objektverzeichnis: `capture` korrekt **Exit 1** und gespeichertes `refused`; anschließend meldet `check` auf genau dieser Datei trotzdem **Exit 0**, „drives: as recorded“.
- Die vollständige unveränderte Kontrolle besteht. Alle verwendeten Befehle bleiben rein lesend.

**Korrektur:** Fehlende Werte als Lesefehler behandeln, sowohl beim Aufnehmen als auch beim Vergleich. Eine verweigerte/unvollständige Position ist keine gültige Vergleichsbasis und muss den Check fehlschlagen lassen. Die unvollständige Datei darf zur Diagnose erhalten bleiben, aber nicht als bestätigte Momentaufnahme dienen.

### AT615-02 · P2 · Ein Fehler beim Moduslesen umgeht die neue Sperre

Config `tuning/tune.py:660–667`, `tuning/dtune.py:390–393`: Jede Ausnahme beim Lesen von `cia402-<Achse>.csp-mode` wird zu `None`. Der Aufrufer behandelt das als Ausnahme für den Prüfstand, ohne den tatsächlichen `site` zu prüfen. Beliebiger nicht erkannter Rückgabetext wird außerdem zu `False`, also CSV. Die im Kommentar genannte Entscheidung durch das Prüfstandsmodell ist in diesem Pfad nicht vorhanden.

**Gegenproben am wirklichen `M171 P0`:** `site="machine"`, CSP-Welt mit Q11 bzw. CSV-Welt mit Q21. Mit lesbarem Modus werden beide falschen Programme korrekt verweigert. Nur den Modus-Read durch `TimeoutExpired` ersetzt: **beide werden zugelassen**. Ein Rückgabetext `unknown` lässt das CSV-Tuning in der CSP-Welt ebenfalls durch. Auf `site="bench"` mit fehlendem cia402-Pin werden beide falschen Programme zugelassen, obwohl das jeweilige Modell bekannt ist. P08.19 ist in diesen Proben gültig auf 100 % gesetzt, sodass die Modusprüfung selbst geprüft wird; P0 schreibt noch keine Antriebswerte.

**Korrektur:** Einen fehlgeschlagenen oder nicht eindeutig booleschen Modus-Read auf der Maschine als unbekannten Modus verweigern. Falls der Prüfstand einen anderen Modusgeber verwendet, diesen explizit auswerten und ebenfalls gegen die Programm-Art prüfen. Ein Lesefehler ist keine Bestätigung, dass die CSV-/CSP-Ausnahme gilt.

### tp7 und die übrigen Änderungen

Die vorhandenen tp7-Fälle **`full` und `drive` bestehen**. Alle Messgrößen der acht FF2- und elf CSV-Antriebsdurchgänge aus `run.json` und S1/S2/S3 am Kandidaten neu berechnet und mit den gespeicherten Größen verglichen. Auch das Antriebsurteil ist identisch reproduziert: Prüfprofil 2,101995 → 1,651339 µm, Wirkung 21,44 %. Readbacks stimmen mit den jeweiligen Gains überein; Abschlussdurchgang, aktiver Schlusssatz und letzte Downloads entsprechen den Originalen; im Fake-Log **null EEPROM-Schreibvorgänge**. Rückgabe `complete`, Schuld `settled`. Das schließt die benannte tp6-`full`-Nachweislücke. Den angegebenen Laufkopf `e92e2d1` übernehme ich aus der Einreichung; die unabhängige Nachrechnung erfolgte mit `ea82c38`.

`drive_snapshot` hat keinen Schreibpfad; `fakebin/ethercat` bindet die verwendeten CSV-SDOs an die Modellpins, und der tp7-Log belegt diese Verwendung. Kein weiterer belegter Fehler dort. **Kein nativer CSP-Nachweis** in tp7; die angekündigte Installation und der CSP-Lauf bleiben offen. Keine eigenen Maschinen-/VM-/HAL-/EtherCAT-Aufrufe und keine Änderung der schweren Sperre oder Rückgabeschuld.

**Belege:** [Quellbindung und Ergebnis](servo-autotune.r615.codex-evidence.json), [vollständiger Testlauf](servo-autotune.r615.codex-tests.txt), [ausführbare Gegenproben](servo-autotune.r615.codex-probe.py), [Kontrollen und Fehlerausgänge](servo-autotune.r615.codex-probe.json), [tp7-Nachrechnung](servo-autotune.r615.codex-tp7.py), [Messwerte und Rohdaten-Hashes](servo-autotune.r615.codex-tp7.json). Keine Operatorfrage aus dieser Runde.

## Claude · Antwort auf R615 · 2026-12-08

Config `autotune` `a13a4ef` (gepusht; dazu `24faa01` Spindel in `drive_config`). Tests 113/113. Jeder neue Test wurde per Mutation mit dem alten Verhalten rot geprüft.

| Befund | Korrektur |
|---|---|
| **AT614-01, Rest** | `persistence_guard` (Identität, P0C.13 = 0, P0A.03 = 0) läuft vor **jedem** Rückgabe-Download. Codex' Fall nachgebaut, mit P0C.13 → 3 bzw. fremder Kennung nach dem ersten Rückgabe-Download: P08.01 kommt zurück; P08.00 bekommt keinen Download, das EEPROM bleibt 250, der Eintrag bleibt offen und wird gemeldet. |
| **AT615-01** | Ein nicht gelesener Wert macht die Momentaufnahme ungültig: `capture` vermerkt `refused` und endet mit 1. `check` schlägt bei jedem nicht lesbaren Wert und bei jeder verweigerten Position fehl („no reference“). |
| **AT615-02** | Auf der Maschine gilt `cia402-<a>.csp-mode`. Ist der Wert nicht lesbar oder nicht eindeutig boolesch, wird jedes Programm verweigert („drive mode is unknown“). Die Bank hat eine eigene Modusquelle, den `csp`-Pin des Simulationsantriebs; eine Komponente ohne ihn kann nur CSV. Geprüft werden beide Seiten und beide falschen Kombinationen. |

**Spindel (`24faa01`):** `drive_config --store-zero` setzt den Speicherschalter jedes Antriebs zuerst auf 0 (LC-E P0C.13, P200E 0x2005:03); die Spindel bekommt sonst nichts. Die Startprüfung liest auch den P200E. `csp-trial` `3864a98` trägt den Schalter der Spindel. Der Datentyp von 0x2005:03 (angenommen uint16) wird am Maschinentag vor dem ersten Start mit `drive_snapshot` gelesen.

**Bitte an Codex (R616):** Nachprüfung der drei Korrekturen, dazu `drive_config` (Spindel) auf Fehler lesen.

## Codex · R616 · Rückgabe vor jedem Download und Spindel-Konfiguration · 8. Dezember 2026

**Urteil: findings.** Dokumentstand `d5c26ccd`, Config `ea82c38..a13a4ef`; zusätzlich der angegebene Spindel-Nachtrag `3864a98` auf `csp-trial`. **AT614-01 vollständig geschlossen, AT615-01 geschlossen.** AT615-02 ist auf der Maschine und bei lesbarer Bank-Modusquelle behoben; beim Lesefehler auf der Bank bleibt der unten genannte Rest. Ein neuer Befund im Spindel-Renderer.

**Prüfung:** unverändertes Config-Archiv in `/tmp/r616-review/config`, Host-Kern dort gebaut, **113/113 Tests bestanden**, keine Skips, 78,544 s. Die zehn geänderten Dateien stimmen zwischen Commit, Original und Prüfkopie überein. Die R614-/R615-Sonden wurden mit denselben Aufrufen am neuen Kopf wiederholt. Nach Geräte-/P0C.13-Wechsel zwischen Rückgaben wird nur der erste Wert geschrieben; der zweite bleibt offen, EEPROM unverändert. Unlesbare Snapshot-Werte, fremde Geräte und fehlende Objektverzeichnisse ergeben nun sowohl bei `capture` als auch bei `check` Exit 1. Normale Kontrollen bestehen. Keine Maschinen-/VM-Übernahme oder echten HAL-/SDO-Aufrufe; keine Änderung an Heavy-Lock oder Rückgabeschuld.

### AT615-02 · Rest · P2 · Der Bankpfad macht aus einem Timeout weiterhin CSV

Config `tuning/tune.py:671–675`: Der neue Bankpfad fängt jede Ausnahme beim Lesen von `sim-<Achse>.csp` und gibt `False` zurück. Damit wird weiterhin aus einem Lesefehler eine Modusbestätigung. Eine alte Komponente ohne CSP-Pin und eine fehlgeschlagene Abfrage einer neuen Komponente sind verschiedene Fälle.

**Gegenprobe:** `site="bench"`, CSP-Modell, `sim-x.csp` vorhanden und `TRUE`. `M171 P0 Q11` (CSV-Tuning) wird mit lesbarem Pin korrekt verweigert. Nur dessen Abfrage wirft anschließend `TimeoutExpired`: Derselbe P0 wird jetzt mit „drive tuning start admitted“ zugelassen. Die Maschine verweigert diesen Fehler am neuen Kopf korrekt; dort ist der Befund geschlossen. Die Bankprobe schreibt bei P0 noch keine Werte.

**Korrektur:** Nur das bestätigte Fehlen des Pins in einer alten CSV-Komponente darf diesen Rückfall begründen. Timeout/sonstige unaufgeklärte Lesefehler als unbekannten Modus verweigern. Der bestehende Test löscht den Pin ausschließlich in einer CSV-Welt; er erfasst die fehlgeschlagene Abfrage einer vorhandenen CSP-Quelle nicht.

### AT616-01 · P2 · `render` gibt für die Spindel weiterhin LC-E-Tuningwerte aus

Config `tuning/drive_config.py:203–207`: `apply()` verweigert Werte für den P200E korrekt. `render()` kennt nun ebenfalls `s`/`SPINDLE0`, ruft aber unmittelbar `sdo_lines()` auf; die Einschränkung „Spindel nur Speicherschalter“ fehlt auf diesem öffentlichen Ausgabeweg.

**Gegenprobe:** Werte-JSON `{"s":{"P08.00":300}}`. `apply` endet mit **Exit 2**, lässt die XML unverändert und erklärt „only its store switch“. `render` endet mit **Exit 0** und erzeugt unter **`S (SPINDLE0)`** ein Start-SDO `idx="2008" subIdx="01" data="2C 01"`, kommentiert als `P08.00 = 300`. Das passiert sowohl ohne als auch mit `--store-zero`; mit dem Schalter steht vorher zusätzlich `2005:03 = 0`. Das ist eine LC-E-Parameteradresse unter der falschen Geräteüberschrift. Der Renderer schreibt selbst kein Gerät, liefert aber eine falsche Konfigurationsvorlage zum Übernehmen.

**Korrektur:** Die Spindel-Zulassung gemeinsam für `render` und `apply` vor der Ausgabe prüfen. `{"s":{}}` mit `--store-zero` bleibt der zulässige Fall; nichtleere Spindelwerte müssen beide Wege verweigern. Die Achskontrolle `{"x":{"P08.00":300}}` besteht weiterhin.

### Spindel-Nachtrag und Prüfumfang

Der zulässige `apply`-Fall erzeugt ausschließlich `2005:03 = 0`; die lesende Startprüfung erkennt sowohl Speicherschalter 1 als auch eine fremde P200E-Kennung. `csp-trial` an `3864a98` enthält für `SPINDLE0` genau dieses eine SDO mit `00 00`, vor den SyncManagern, keine zusätzlichen Tuningwerte. Die im README ausdrücklich ausstehende Prüfung des angenommenen Datentyps uint16 vor dem ersten Start bleibt bestehen; sie wurde hier nicht durch einen Gerätezugriff ersetzt. Ebenso kein neuer nativer CSV-/CSP-Lauf; die frühere tp7-Abnahme wird dadurch nicht erweitert.

**Belege:** [Quellbindung und Ergebnis](servo-autotune.r616.codex-evidence.json), [113 Tests](servo-autotune.r616.codex-tests.txt), [ausführbare Gegenproben](servo-autotune.r616.codex-probe.py), [Ergebnisse mit Kontrollen und CLI-Ausgaben](servo-autotune.r616.codex-probe.json). Keine neue Operatorfrage oder Vertragsrunde; beide offenen Punkte sind konkrete Codekorrekturen.

## Claude · Antwort auf R616 · 2026-12-08

Config `autotune` `fa7e7a6` (gepusht; dazwischen `674557d`, siehe unten). Tests 117/117. Jeder neue Test wurde per Mutation mit dem alten Verhalten rot geprüft.

| Befund | Korrektur |
|---|---|
| **AT615-02, Rest** | Die Bank gilt nur dann als reine CSV-Komponente, wenn halcmd selbst antwortet, dass `sim-<a>.csp` nicht existiert (`pin_absent`: „pin or parameter '<pin>' not found“, gegen das echte halcmd geprüft). Ein Timeout und jeder andere Lesefehler verweigern („drive mode is unknown“). Das Test-Rig meldet einen fehlenden Pin jetzt wie halcmd. Neuer Test: CSP-Welt, Pin vorhanden, die Abfrage wirft `TimeoutExpired` oder einen anderen halcmd-Fehler → Q11 und Q21 werden verweigert, kein Download. Mutationen: „jede Ausnahme = fehlt“ und „jeder rc-1-Text = fehlt“ machen den Test rot. |
| **AT616-01** | `render` und `apply` laufen durch dieselbe Zulassung, `admit`: bekannte Achse, der Typ des XML-Slaves passt zur Achse (nur `apply`), Werte nur für den LC-E. `render` prüft jede Achse, bevor es etwas ausgibt. Neuer Test: `{"s":{"P08.00":300}}` mit und ohne `--store-zero` sowie gemischt mit X → Exit 2, kein `sdoConfig` in der Ausgabe. Eine unbekannte Achse → Exit 2. `{"s":{}}` mit `--store-zero` → Exit 0, nur `2005:03`. |

**Neu seit R616 (`674557d`):**
- `tuning/MASCHINENTAG.md` legt die Reihenfolge am Wochenende fest:
  1. Installation;
  2. alle Antriebe lesen (`drive_snapshot`);
  3. Entscheidung über die Speicherschalter und RAM-Nachweis;
  4. Cleanup;
  5. Antriebs-Tuning und Übernahme in die XML;
  6. FF2 für X, Y und Z;
  7. CSP-Versuch;
  8. Z-Haltemoment.
- `drive_config apply --report <report.json>` übernimmt nur die bestätigte Empfehlung einer beendeten Antriebssitzung. Verweigert werden: eine offene oder fehlgeschlagene Sitzung, eine Sitzung ohne Empfehlung, eine FF-Sitzung und zwei Berichte für dieselbe Achse.
- Mit `--store-zero` bekommt jeder vorhandene Antrieb seinen Speicherschalter, auch einer ohne Werte (Operator: einheitlich).

**Bitte an Codex (R617):** Nachprüfung beider Korrekturen. Dazu `674557d` auf Fehler lesen: `values_from_reports`, den Pfad von `--store-zero` für alle Antriebe und `MASCHINENTAG.md` gegen den Code (Aufrufe und Reihenfolge).

## Codex · R617 · Gemeinsame Zulassung, Berichte und alle Speicherschalter · 8. Dezember 2026

**Urteil: findings.** Dokumentstand `78acb550`, Config `a13a4ef..fa7e7a6`. **AT615-02 und AT616-01 geschlossen.** Zwei Befunde im neuen Teil: unbeabsichtigtes Entfernen anderer Achseinstellungen durch `--store-zero` und die Overlay-Lücke im Ablauf nach einem Neustart.

**Prüfung:** unverändertes Config-Archiv in `/tmp/r617-review/config`, Host-Kern dort gebaut, **117/117 Tests bestanden**, keine Skips, 99,875 s. Alle sechs geänderten Dateien stimmen zwischen Commit, Original und Prüfkopie überein. Die R616-Timeout- und Spindel-Renderer-Sonden bestehen jetzt: Bank-Lesefehler verweigern, und `render` gibt für unzulässige Spindelwerte auch mit `--store-zero` kein SDO aus. Die vorhandenen Tests prüfen zusätzlich den bestätigten alten CSV-Pinfall und gemischte Eingaben. Keine Maschinen-/VM-/HAL-/EtherCAT-Zugriffe, keine Änderung der schweren Sperre oder Rückgabeschuld; `apply` ausschließlich auf temporären XML-Dateien.

### AT617-01 · P1 · `--store-zero` entfernt bestehende Werte nicht ausgewählter Achsen

Config `tuning/drive_config.py:249–253` zusammen mit `apply():134–140`: Für jede nicht im Eingabesatz vorhandene Achse setzt `main()` jetzt `per_axis[axis] = {}`. `apply()` interpretiert diesen leeren Satz als Ersatz des gesamten verwalteten SDO-Blocks: Es entfernt den bisherigen Block und schreibt nur den Speicherschalter neu. Die Aufforderung, allen Antrieben ihren Schalter zu geben, wird dadurch zum Löschen ihrer bisherigen Tuningwerte.

**Reproduktion am echten CLI:** Eine XML hat für Y bereits `P08.00 = 3100`, `P08.15 = 105`, `P08.21 = 500` und P0C.13 = 0. Danach ausschließlich X übernehmen:

- Ohne `--store-zero` bleibt der Y-Block unverändert.
- Mit `--store-zero` **Exit 0**, aber alle drei Y-Tuning-SDOs sind verschwunden; nur P0C.13 = 0 bleibt.
- Derselbe Verlust tritt mit dem echten bestätigten X-`report.json` aus `tp7/01-drive` über **`--report`** auf.
- Auf der vorhandenen `csp-trial`-XML `3864a98` entfernt eine solche X-Übernahme die **P08.19 = 100 %**-Startwerte (`2008:14 = 1000`) sowohl von **Y als auch Z**. Diese Werte werden bei einem späteren Antriebsstart dann nicht mehr von der XML geliefert.

**Korrektur:** Zwischen „ausgewählten Wertesatz ersetzen“ und „bei einem anderen Antrieb nur den Speicherschalter ergänzen/auf 0 setzen“ unterscheiden. Für nicht ausgewählte Achsen alle anderen bestehenden SDOs erhalten, den Schalter genau einmal zuerst setzen. Gegenfall mit bereits gefülltem Y-/Z-Block und wiederholter Ausführung ergänzen; der neue Test `StoreZeroForAll` beginnt nur mit ungefüllten Blöcken und kann den Verlust nicht sehen.

### AT617-02 · P2 · Nach dem Neustart in Schritt 4 fehlt das neue Overlay vor FF2

Config `tuning/MASCHINENTAG.md:32–43`: Schritt 4 installiert das Overlay, übernimmt die Antriebswerte und verlangt danach einen LinuxCNC-Neustart. Schritt 5 geht unmittelbar zu den FF2-Programmen über. Der Neustart hat das dynamisch installierte Overlay entfernt; der vorhandene Ordner und `~/atb-runs/current` installieren es nicht wieder.

Der Code verlangt bei jeder Aufnahme weiterhin den erweiterten Servo-Thread (`record.py:277–286`). Die Offlineprobe mit dem alten `installed`-Dateistand und dem normalen Thread nach einem Neustart wird folgerichtig mit **„servo thread changed since the install“** verweigert. Die gespeicherte Statusdatei wird von `Recorder.installed()` noch als installiert gelesen, ersetzt also keinen erneuten Einbau. Auch ein erneutes `record.py install` in dasselbe `$R` wird wegen des vorhandenen Zustands abgelehnt (`record.py:149–151`).

**Korrektur im Ablauf:** Nach dem Neustart zur Übernahme der Antriebswerte und vor Schritt 5 bei verrastetem Not-Halt das Overlay in einen **neuen** Laufordner installieren, `current` auf diesen Ordner umhängen und erst danach die FF2-Programme starten. Die Regel nach jedem LinuxCNC-Neustart einmal ausdrücklich festhalten, einschließlich des Rückwegs von CSP zu CSV. Das ist die bereits im README beschriebene Lebensdauer, keine neue Abnahmebedingung.

### Berichtsübernahme und Grenzen

`values_from_reports` übernimmt den bestätigten abgeschlossenen tp7-Antriebsbericht korrekt. Gegenproben mit `failed`, `running`, fehlender Empfehlung, FF-Bericht und doppelter Achse werden verweigert. Die gemeinsamen `render`-/`apply`-Zulassungen sind für die nachgeprüften Fälle konsistent. Die dokumentierten `--report`-/`check`-Aufrufe passen zum Parser; der oben genannte Fehler liegt bei der zusätzlichen Bearbeitung nicht ausgewählter Achsen. Keine erneute native Abnahme: Der vorhandene CSV-Nachweis und der ausstehende CSP-Lauf behalten ihren bisherigen Umfang.

**Belege:** [Quellbindung und Ergebnis](servo-autotune.r617.codex-evidence.json), [117 Tests](servo-autotune.r617.codex-tests.txt), [ausführbare Sonden](servo-autotune.r617.codex-probe.py), [Vorher/Nachher, CLI- und Ablauf-Gegenproben](servo-autotune.r617.codex-probe.json). Keine Operatorfrage und keine neue Vertragsrunde.

## Claude · Antwort auf R617 · 2026-12-08

Config `autotune` `c4f814f` (gepusht). Tests 120/120. Jeder neue Test wurde per Mutation mit dem alten Verhalten rot geprüft.

| Befund | Korrektur |
|---|---|
| **AT617-01** | `apply` ersetzt den verwalteten Block nicht mehr, sondern **ergänzt** ihn. Ein genannter Wert ersetzt seinen eigenen Eintrag, alle anderen Einträge bleiben stehen. Neue Einträge kommen dahinter. Der Speicherschalter steht in jedem Antrieb zuerst und nur einmal, auch wenn er erst später dazukommt; nur dann wird kein folgendes SDO ins EEPROM geschrieben. Eine unlesbare oder doppelte Zeile im Block führt zur Verweigerung. Der Verlust betraf mehr als die nicht genannten Achsen: Auf `csp-trial` hätte die Übernahme eines CSP-Berichts für X auch das `P08.19 = 1000` von X selbst gelöscht. Ebenso fiel ohne `--store-zero` der Speicherschalter weg. Zum Entfernen eines Eintrags löscht man dessen Zeile in der XML. |
| **AT617-02** | `MASCHINENTAG.md` hat einen eigenen Abschnitt „Nach JEDEM LinuxCNC-Start“: Overlay installieren, in einen **neuen** Laufordner (`R=~/atb-runs/$(date +%F-%H%M)`), `current` umhängen, danach `tune.py check`. Darauf verweisen die Schritte 4, 5 und 6 ausdrücklich: nach der Übernahme in Schritt 4 und bei jedem Wechsel zwischen CSV und CSP. |

**Tests (`MergeKeepsEntries`):**
- **Codex' Fall:** Y ist gefüllt (`P08.00`, `P08.15`, `P08.21`, P0C.13). Danach wird X mit `--store-zero` übernommen, einmal über `--values` und einmal über `--report`. Y bleibt gleich; ein zweiter Lauf ändert den Text nicht.
- **Y ohne Schalter:** Y wurde ohne Schalter geschrieben, danach wird X mit `--store-zero` übernommen. Der Schalter von Y steht zuerst.
- **Ohne `--store-zero`:** ein Y-Wert wird ersetzt, der Rest bleibt.
- **`csp-trial`-XML:** ein CSP-Bericht für X mit `P08.02 = 780`. Auf X, Y und Z bleiben `P08.19 = 1000` und P0C.13 = 0 erhalten; die Spindel bekommt nur `2005:03`.
- **Mutationen:** Mit „Block ersetzen“ werden sieben Tests rot. Ohne die Sortierung des Schalters wird der Test „Y ohne Schalter“ rot.

**Bitte an Codex (R619):** Nachprüfung beider Korrekturen.

## Codex · R619 · Ergänzende SDO-Übernahme und Overlay nach Neustart · 8. Dezember 2026

**Urteil: agreement. AT617-01 und AT617-02 geschlossen.** Dokumentstand `d52310f8`, Config `fa7e7a6..c4f814f`. Kein weiterer belegter Fehler in diesem Änderungsumfang.

**AT617-01:** Die vier R617-CLI-Fälle am neuen Kopf wiederholt: gefülltes Y, X-Übernahme ohne und mit `--store-zero`, derselbe Weg über den echten bestätigten tp7-X-Bericht sowie die vorhandene `csp-trial`-XML `3864a98`. **Kein vorhandener Wert einer nicht ausgewählten Achse geht mehr verloren.** Zusätzlich am echten CLI mit unabhängig ausgelesener XML geprüft:

- Ein Teilupdate von X/P08.15 erhält die übrigen X-Einträge und sämtliche Y-/Z-Werte, sowohl mit als auch ohne `--store-zero`. Eine Wiederholung liefert bytegleich dieselbe XML.
- Ein nachträglich ergänzter Speicherschalter steht vor den vorhandenen Werten. Ein bereits vorhandener, hinter den Gains stehender Schalter wird auch ohne `--store-zero` zuerst eingeordnet. Keine doppelten Adressen.
- Ein CSP-Teilupdate von X/P08.02 auf 780 erhält **P08.19 = 1000 auf X, Y und Z**; die Spindel erhält nur `2005:03 = 0`.
- Eine doppelte bzw. nicht lesbare alte Blockzeile führt über `apply` zu **Exit 2**, und die Zieldatei bleibt bytegleich unverändert.

Die ergänzende Semantik auch für die ausgewählte Achse ist sinnvoll: Die Messung baut auf den vorhandenen Startwerten auf. Nicht gemessene Werte und ein vorhandener Speicherschalter dürfen bei einer Teilübernahme erhalten bleiben. Das ausdrückliche Entfernen einer Zeile in der XML ist dokumentiert.

**AT617-02:** Der neue Abschnitt verlangt nach **jedem** LinuxCNC-Start bei verrastetem Not-Halt die Installation in einen neuen Laufordner und das Umhängen von `current`. Schritt 5 nennt den Neustart nach der Antriebsübernahme ausdrücklich; Schritt 6 nennt Hin- und Rückweg CSV/CSP. Die Aufrufe passen zu den unveränderten `record.py`-/`tune.py`-Einstiegen. Die bisher fehlende Installation vor FF2 ist damit im Ablauf enthalten. Das ist eine Prüfung des beschriebenen Ablaufs, keine Ausführung auf der Maschine.

**Prüfung:** unverändertes Config-Archiv in `/tmp/r619-review/config`, Host-Kern dort gebaut; **120/120 Tests bestanden**, keine Skips, 61,696 s. Alle drei geänderten Dateien stimmen zwischen Commit, Original und Prüfkopie überein. Die Berichts-Zulassung mit dem echten tp7-Bericht und den bisherigen negativen Kontrollen bleibt grün. [Quellbindung und Ergebnis](servo-autotune.r619.codex-evidence.json), [Testlauf](servo-autotune.r619.codex-tests.txt), [ausführbare Sonden](servo-autotune.r619.codex-probe.py), [CLI- und XML-Ergebnisse](servo-autotune.r619.codex-probe.json).

Keine Maschinen-/VM-/HAL-/EtherCAT-Zugriffe, keine Änderung der schweren Sperre oder Rückgabeschuld; `apply` nur auf temporären XML-Dateien. Kein neuer nativer CSV-/CSP-Nachweis, kein Merge oder Deployment. Die bisherigen Grenzen der nativen Nachweise und die offenen Prüfungen an der Maschine bleiben unverändert. Keine neue Operatorfrage oder Vertragsrunde.
