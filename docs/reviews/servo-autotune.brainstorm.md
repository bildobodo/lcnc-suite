# Servo-Autotuning für die EtherCAT-Achsen — Brainstorm (Fragen an Fable und Codex)

Stand 2026-12-06 abends. **Nur Brainstorm**: kein Bau, kein Zugriff auf die Maschine (kein SSH, kein `ethercat`-Befehl), keine Änderung an Produktcode oder Maschinen-Config. Gilt für die drei Achsen X/Y/Z, nicht für die Spindel.

## Ziel (Operator, wörtlich sinngemäß)

> PID-Autotuning für die EtherCAT-Servos. Voraussetzung: LinuxCNC muss laufen, damit Limits usw. eingehalten werden und der Notaus funktioniert. Achsen werden zuerst in eine sichere Startposition gefahren. PID-Parameter idealerweise automatisch iterieren, bis der Regler optimal eingestellt ist. Schnelle Reaktion, minimaler Schleppfehler.

Nachgereicht: „Die Servos verfügen über kein Autotuning.“ — „Es kann sein, dass wir auch Servoparameter schreiben müssen wie Load Ratio usw.“

## Fakten

Quelle jeweils angegeben. „Repo“ = `~/claude-work/machine-config/milling-machine` (Klon von GitHub `bildobodo/milling-machine`), Branch `main` (af15307) = was auf der Maschine läuft; Branch `cleanup-20261206` = lokal, **nicht** deployt. Die INI dort enthält statt des Tokens einen Platzhalter; trotzdem keine `WEBUI_TOKEN`-Zeile ausgeben.

**Maschine.** 3 Achsen XYZ, LinuxCNC 2.9.10 auf Intel N100 (2 Nicht-RT-Kerne), `SERVO_PERIOD = 1000000` (1 ms), EtherCAT über `lcec` + `cia402.comp` (Repo `cia402.comp`), DC sync0 1 ms (`ethercat-conf.xml`: `appTimePeriod=1000000`, `refClockSyncCycles=-1`). Slaves: 0 CATIO (IO), 1 Spindel (DVS), 2–4 = X/Y/Z, Lichuan LC-E-Serie (vid 0x766, pid 0x402).

**Regelstruktur (Repo `main:cia402.hal`).** Achsen im **CSV-Modus** (`setp cia402-x.csp-mode 0`): `joint.N.motor-pos-cmd → pid.x.command`, `pid.x.output → cia402-x.velocity-cmd` (mm/s), `cia402-x.pos-fb → pid.x.feedback + joint.N.motor-pos-fb`. LinuxCNC schließt also nur den **Lageregelkreis**; Drehzahl- und Stromregler sitzen im Antrieb. Skalierung `pos-scale = velo-scale = ±1677721.6` Counts/mm (= 2^23 / 5 → 23-Bit-Geber, vermutlich 5 mm/U direkt; Y mit negativem Vorzeichen). `pid.x.error-previous-target true`.

**PID-Werte (Repo `main:milling_machine.ini`).** X/Y: P 50, I 0, D 0, FF0 0, FF1 1.05, FF2 0.0035, DEADBAND 0, MAX_OUTPUT 250. Z: P 50, FF1 1.05, FF2 0. `FERROR = MIN_FERROR = 1` (mm) auf allen Achsen. MAX_VELOCITY X/Y 100, Z 80 mm/s; MAX_ACCELERATION 750 mm/s². Verfahrwege: X −0.1…685, Y −0.1…705, Z −190…0.1 (Z0 = oben).

**Thread-Reihenfolge — wichtig für jede Messung.** Deployt (`main`): `motion-command-handler`, `motion-controller` laufen **vor** `lcec.read-all` / `cia402-*.read-all`; `pid.*` danach. Motion sieht also Rückmeldung, die einen Zyklus alt ist. Notiz vom 2026-12-06: FF1 = 1.05 bei P = 50 entspricht genau 1 ms Vorlauf — vermutlich so eingestellt, dass der *angezeigte* Schleppfehler null wird. Der Branch `cleanup-20261206` (lokal) zieht die Reads vor Motion; noch nicht auf der Maschine. Ein Tuner, der den angezeigten `f-error` minimiert, würde dieses Artefakt optimieren.

**Was schon im Prozessabbild liegt (Repo `main:ethercat-conf.xml`, X/Y/Z gleich).** RxPDO 0x1600: 6040, 6060, 607A, 60FF. TxPDO 0x1A00: 6041, 6061, 6064 (Position), **606C (Ist-Drehzahl)**, **6077 (Ist-Moment, 0,1 %)**, 60FD. Die Pins `lcec.0.JOINTn_?.actual-torque` existieren, sind aber nicht verdrahtet. Beobachtet (Spindel-Notizen 2026-12-06): die Achsantriebe quantisieren die Drehzahl in 0,1 U/min (Rückmeldung springt in 13981 Counts/s ≈ 0,0083 mm/s).

**Notaus.** Nur Signal: Taster → IO-Modul → LinuxCNC → Antriebsfreigabe aus. **Kein STO, kein Schütz.** Ein Notaus wirkt also nur, solange LinuxCNC, der Servo-Thread und der EtherCAT-Bus laufen. Was der Achsantrieb bei weggenommener Freigabe tut, ist auf der Maschine nicht gelesen (Handbuch: P02.05 Vorgabe 0 = austrudeln). Ob Z eine Haltebremse hat: unbekannt.

**LinuxCNC-PID.** Die Gains von `pid` sind HAL-Pins (`pid.x.Pgain` …) und lassen sich mit `halcmd setp` im Betrieb ändern (vor einer Umsetzung mit `halcmd show pin pid.x` bestätigen). Auf dem VM-Sim liegen `pid.so` und `sampler.so`; kein `at_pid.so`. Der Launcher kennt einen optionalen `halsampler -t`-Lauf (`hal_sample.csv`).

## Was das LC-E-Handbuch hergibt

Quelle: „LC-E Series AC Servo Drive EtherCAT Bus Servo User Manual“ V3.10 (vom Operator am 2026-12-06 geteilt, nicht auf der Platte). Objektindex = 0x2000 + Gruppe, Subindex = Nummer + 1 (P08.15 → 2008-10h). Welche Einstellungen auf den Antrieben tatsächlich stehen, ist **nicht** gelesen.

| Parameter | Objekt | Bereich / Vorgabe | Bemerkung |
|---|---|---|---|
| P08.00 Drehzahlregler-Verstärkung | 2008-01 | 0,1–2000 Hz / 25,0 | wirkt in CSV |
| P08.01 Drehzahlregler-Nachstellzeit | 2008-02 | 0,15–512 ms / 31,83 | wirkt in CSV |
| P08.02 Lageregler-Verstärkung | 2008-03 | 0–2000 Hz / 40,0 | nur CSP/PP/HM |
| P08.15 **Lastträgheitsverhältnis** | 2008-10 | 0–120 / 1,00 | „Load ratio“ |
| P08.18/19 Drehzahl-Vorsteuerung Filter/Gain | 2008-13/14 | | nur CSP/PP/HM |
| P08.20/21 Momenten-Vorsteuerung Filter/Gain | 2008-15/16 | 0–64 ms / 0–200 % | laut Blockbild auch in CSV |
| P08.23 Drehzahl-Rückführfilter | 2008-18 | 100–4000 Hz / 4000 | |
| P08.24 Pseudo-Differential-Koeffizient | 2008-19 | 0–100 / 100 (= PI) | |
| P07.05 Momentensollwert-Filter | 2007-06 | 0–30 ms / 0,79 | |
| P09.00 Selbsteinstellmodus | 2009-01 | 0 manuell / 1 Steifigkeitstabelle / 2 Positioniermodus / 3, 4 mit Reibkompensation | |
| P09.01 Steifigkeitsstufe | 2009-02 | 0–31 / 12 | ein Knopf statt vieler Gains |
| P09.02 adaptive Kerbfilter | 2009-03 | 3 = nur Resonanz messen → P09.24 (2009-19) | |
| P09.03 **Online-Trägheitsschätzung** | 2009-04 | 0 aus / 1–3 langsam…schnell | läuft während LinuxCNC fährt |
| P09.05 / P0D.02 Offline-Trägheitsschätzung | 2009-06 | Dreieck / JOG | **Antrieb fährt selbst**, Freigabe aus — außerhalb von LinuxCNC |
| P09.12–P09.23 Kerbfilter 1–4 | 2009-0D…18 | 50–4000 Hz | |
| P09.30/31 Störgrößenbeobachter | 2009-1F/20 | | |
| P0C.13 Kommunikations-Schreibzugriffe ins EEPROM | 200C-0E | 0 nicht / 1 2000h / 2 6000h / 3 beide | Handbuch widerspricht sich bei der Vorgabe (0 vs. 3); Warnung Er.942 bei > 200 gespeicherten Schreibzugriffen |
| P0A.08 Überdrehzahl-Schwelle | 200A-09 | | |
| 60E0/60E1, 6072 Momentengrenzen | | 0,1 % | Quelle P07.07 Vorgabe 2 = EtherCAT |
| P02.05 Stopp bei Freigabe aus | 2002-06 | 0 austrudeln / 1 Nulldrehzahl | |

Alle P08/P09-Gains: „Running setting, effective immediately“ — im Betrieb änderbar. Er.B00 (Lageabweichung zu groß) gibt es nur in Lagemodi: **in CSV hat der Antrieb keine eigene Schleppfehler-Überwachung**, nur LinuxCNCs FERROR. CSV erlaubt 500 µs Zyklus, CSP erst ab 1 ms; der interne Lageregler läuft mit 250 µs.

Zur Aussage „kein Autotuning“: Ein vollständiges Autotuning beschreibt das Handbuch nicht. Es gibt aber die Steifigkeitstabelle (P09.00/01), die Online-Trägheitsschätzung (P09.03) und eine reine Resonanzmessung (P09.02 = 3). Die Offline-Schätzung bewegt den Motor ohne LinuxCNC und verstößt damit gegen die Voraussetzung.

## Fragen

Jede Frage bitte mit einer Empfehlung beantworten. Wo du widersprichst oder etwas fehlt, sag es. Eine offene Operator-Frage als `Q-AT-n` mit Empfehlung notieren, nicht selbst stellen.

1. **Was heißt „optimal“** als messbares Ziel, und wann hört die Iteration auf? (Fehlerkennzahlen, Nebenbedingungen wie Überschwingen, Stabilitätsreserve, Geräusch/Momentenwelligkeit, Abbruchkriterium)
2. **Zwei Ebenen.** Antrieb (Trägheitsverhältnis, Drehzahlregler, Filter, Kerbfilter, evtl. Momenten-Vorsteuerung) und LinuxCNC (P, FF1, FF2, evtl. D). In welcher Reihenfolge, wie gekoppelt? Steifigkeitstabelle als eindimensionale Suche oder freie Gains?
3. **FF1/FF2** aus einer Regression des zeitrichtigen Fehlers auf Soll-Geschwindigkeit und -Beschleunigung (ohne Stabilitätsgrenze anzufahren) — und P separat bis zu einem Schwingungsmaß steigern und zurücknehmen? Oder alles gemeinsam suchen?
4. **Anregung.** Nur über MDI-/Programmbewegungen (dann gelten Soft-Limits, Vmax, Amax) oder auch HAL-Injektion (Sprung, Chirp, PRBS auf `pid.command`)? Was begrenzt eine Injektion?
5. **Messung mit 1 kHz.** `sampler`/`halsampler` oder eine eigene Komponente? Wie wird jedes Signal dem richtigen Zyklus zugeordnet (Reihenfolge-Thema oben, Buslaufzeit)? Nie `halcmd`-Polling.
6. **Was bricht einen Lauf ab?** Soft-Limits begrenzen nur die Sollposition. Was schützt bei einem instabilen Regelkreis: FERROR (heute 1 mm), Antrieb (Überdrehzahl, Momentengrenze), ein Echtzeit-Wächter im Servo-Thread (Schwingungserkennung, Rücksprung auf den letzten guten Satz im selben Zyklus)? Was passiert, wenn der Tuner-Prozess mitten in einer Iteration stirbt?
7. **Parameter schreiben und zurückrollen.** `halcmd setp` im Stillstand; SDOs per `ethercat download` während `lcec` läuft — Konflikte? Nur RAM (P0C.13 = 0) während der Suche, EEPROM erst nach Bestätigung? Wie stellt man „letzter guter Satz“ sicher wieder her?
8. **CSP statt CSV?** Dann schließt der Antrieb den Lageregler (250 µs) mit eigener Vorsteuerung, und LinuxCNCs PID entfällt praktisch. Lohnt der Umbau gegenüber dem Tuning in CSV?
9. **Wo lebt das Werkzeug?** Eigenständiges Skript/Komponente im Config-Repo, oder eine Funktion der Suite (WebUI-Seite mit Plots, Übernehmen/Verwerfen, Totmann während der Anregung)?
10. **Simulation.** Wie beim Spindel-Orient (`~/claude-work/orient-sim`): ein modellierter Antrieb (Drehzahlregelkreis, Totzeit, Quantisierung, Trägheit, Reibung) auf dem VM-Sim, um Ablauf und Abbrüche zu beweisen — nie die Gains selbst. Reicht das, was fehlt?
11. **Z.** Schwerkraft, unbekannte Bremse, Austrudeln bei Freigabe aus, Richtungsasymmetrie: was ändert sich für Z?
12. **Mechanische Resonanzen** oberhalb 500 Hz sieht eine 1-kHz-Messung nicht. Reichen P09.02 = 3 und die Momentenwelligkeit aus 6077?
13. **Last.** In der Luft getunt vs. beim Fräsen: wie bewertet man Störsteifigkeit, ohne zu schneiden?

## Antworten

(Codex: unten als eigener Abschnitt. Fable: eigene Datei `servo-autotune.fable.md`.)

## Codex · R593 · 2026-12-06

**Meine Empfehlung ist ein geführtes, begrenztes Abstimmverfahren in CSV: erst Messbasis und Versuchsende nachweisen, dann einzelne Parameterfamilien vergleichen.** Eine Suche bis zur Instabilität mit anschließendem automatischem Zurückdrehen würde ich für diese Maschine nicht vorsehen. „LinuxCNC läuft“ und eine freie Startposition reichen dafür nicht: Die beschriebene Abschaltkette hängt selbst am laufenden Rechner und Bus, und das Verhalten von Z beim Abschalten ist unbekannt. Ein automatisch bewerteter Versuch ist durchaus denkbar; eine unbeaufsichtigte Suche nach dem „optimalen PID“ folgt daraus nicht.

Das ist eine unabhängige Brainstorm-Antwort, keine Bau- oder Bewegungsfreigabe. Ich habe weder die Maschine angesprochen noch Fables Antwort gelesen. Die Quellenprüfung steht in [servo-autotune.r593.codex-evidence.json](servo-autotune.r593.codex-evidence.json). Die folgenden Vorschläge sind technische Empfehlungen; sie sind keine bereits gemessenen Eigenschaften dieser Maschine.

**Drei Präzisierungen der Grundlage:** Im Maschinen-Repo haben **Y und Z** negative Positions- und Geschwindigkeitsskalierung. `error-previous-target` beeinflusst in der geprüften PID-Implementierung auch die Regelrechnung, nicht nur die Anzeige. Und `cia402.comp` unterstützt in dieser Fassung keinen Quick Stop; ein Freigabeentzug ist deshalb nicht schon der Nachweis eines definierten Bremswegs. Belege: `af15307:cia402.hal`, Zeilen 319–321/370–372; `af15307:cia402.comp`, Zeile 266; [LinuxCNC PID v2.9.4](https://raw.githubusercontent.com/LinuxCNC/linuxcnc/v2.9.4/src/hal/components/pid.c), Zeilen 474–541/601–624.

Die LC-E-Tabelle behandle ich als **übermittelten Handbuchauszug**, nicht als geprüfte Originaldokumentation oder Ist-Konfiguration. Auch die Gleichsetzung des Repo-Stands mit dem Maschinenstand ist hier eine Angabe der Anfrage. Die gelesenen LinuxCNC-Quellen sind 2.9.4, die Maschine wird mit 2.9.10 angegeben. Vor einem Bau müssen die verwendeten Schnittstellen und Schutzreaktionen an der tatsächlich eingesetzten Fassung bestätigt werden.

### 1. „Optimal“ und Ende der Iteration

**Empfehlung: zuerst feste Zulassungsgrenzen, danach eine Rangfolge der zulässigen Kandidaten.** Ein kleinerer mittlerer Fehler darf weder stärkere Spitzen noch anhaltendes Nachschwingen oder mehr Sättigung erkaufen. Vor der Suche werden Fahrprofil, Lastzustand, Parametergrenzen und Auswertung festgelegt.

Ich würde je Richtung und Bewegungsphase den zeitrichtig definierten Positionsfehler als RMS, 95-%-Quantil und Maximum auswerten; zusätzlich Überschwingen, Einschwingzeit in ein festgelegtes Band, Restbewegung im Halt sowie Spitzen/RMS der Geschwindigkeit und des Momentensignals. Motorposition ist dabei noch kein Nachweis der Werkzeugposition unter Last. Sättigung, ungültige Messdaten und Schutzverletzungen schließen einen Kandidaten aus. Geräusch kann ein zusätzlicher Ablehnungsgrund sein; ein fehlendes Geräusch beweist keine Stabilitätsreserve.

Der Gewinner muss wiederholt und an **nicht für die Anpassung verwendeten** Profilen bestehen. Ende bei erreichtem Ziel, ausgeschöpfter Kandidaten-/Zeit-/Bewegungsgrenze oder fehlender Verbesserung oberhalb der gemessenen Streuung. Eine Schutzverletzung beendet die automatische Folge und verlangt eine Ursachenprüfung. „Kein Schwingen gesehen“ würde ich nicht als gemessene Phasen- oder Verstärkungsreserve beschriften. Die konkreten Qualitätsgrenzen sind Q-AT-1.

### 2. Innere und äußere Regelung

**Empfehlung: zuerst einen bekannten, festgehaltenen inneren Regler herstellen; anschließend den äußeren Lageregler abstimmen.** Das bedeutet nicht, als ersten Schritt unbekannte Drive-Gains zu verändern. Zunächst Bestand und Baseline aufnehmen. Wenn der Drehzahlkreis bereits ausreichend arbeitet, bleibt er für die erste LinuxCNC-Abstimmung unverändert.

Muss der innere Kreis geändert werden, würde ich Trägheitsschätzung und Reglervergleich als getrennte Versuche behandeln. Eine eventuell verwendete Online-Schätzung erhält einen eigenen Lauf; danach Ergebnis und adaptive Zustände festhalten beziehungsweise gezielt einfrieren. Sonst vergleicht der äußere Optimierer eine bewegliche Strecke. Filter, Kerbfilter und Beobachter gehören ebenfalls zum gespeicherten Parametersatz.

Die Steifigkeitstabelle wäre meine bevorzugte **begrenzte Kandidatenfamilie**, falls das konkrete Modell sie in CSV unterstützt und ihre Änderungen vollständig nachvollziehbar sind. Sie ist keine bewiesene monotone eindimensionale Strecke: Ein Stufenschritt kann mehrere interne Parameter ändern. Ohne diesen Nachweis zunächst keine automatische Drive-Suche. Freie Suche über alle P08/P09-Werte plus LinuxCNC-Gains ist für einen ersten Entwurf zu wenig identifizierbar. Jede innere Änderung entwertet die bisherige äußere Abnahme; nach größeren äußeren Änderungen folgt ein erneuter gemeinsamer Vergleich.

### 3. FF1/FF2 und P

**Empfehlung: getrennte, kleine Anpassungen mit unabhängiger Validierung; kein absichtliches Erreichen der Schwingungsgrenze.** Eine Regression kann Kandidaten für FF1/FF2 liefern, aber nicht allein deren Richtigkeit beweisen. Im geschlossenen Kreis enthalten die Daten auch Rückkopplung, Reibung, Quantisierung und Verzögerung. Beschleunigung und Geschwindigkeit müssen im Versuch ausreichend unterscheidbar sein; gesättigte Abschnitte eignen sich nicht zur linearen Anpassung.

Zuerst bei festem, bereits brauchbarem P mehrere konstante Geschwindigkeiten in beiden Richtungen, danach unterschiedliche begrenzte Beschleunigungsphasen. FF1-Kandidaten daraus ableiten, FF2 anschließend prüfen; Richtung und Last getrennt betrachten. Eine Verbesserung nur in den Regressionsdaten zählt nicht. P danach in kleinen, vorher begrenzten Schritten vergleichen und bei wachsendem Nachschwingen oder Momentenaufwand früh abbrechen. I und D bleiben im ersten Durchgang fest; ihre Aufnahme braucht einen benannten Restfehler als Anlass.

Die Rechnung `(1,05 − 1) / 50 = 0,001 s` ist eine **idealisierte äquivalente Zeit bei konstanter Geschwindigkeit**, keine Messung von Bus- oder Reglerverzug. Aus ihr folgt weder „FF1 muss 1 werden“ noch die Ursache der bisherigen Einstellung. Erst eine Phasentabelle für Sollwert, Messwert und Ausgang macht diese Deutung prüfbar. Das Umordnen der HAL-Funktionen ist deshalb eine eigene Baseline-Änderung und darf nicht zugleich mit einer Gain-Optimierung verschwinden.

### 4. Anregung

**Empfehlung: im ersten Umfang ausschließlich endliche, vom normalen Bahnplaner ausgeführte Programme/MDI-Bewegungen.** Voraussetzung sind referenzierte Achsen, bestätigte Koordinaten-/Skalierungsbasis und unveränderte Betriebsarten während des Versuchs. Eine Achse, kleiner freier Bereich, geringe Anfangsgeschwindigkeit, begrenzte Beschleunigung, Haltephasen und beide Richtungen. Die Spindel bleibt außerhalb des Versuchs. Vor- und Rückfahrt sind jeweils eigene zugelassene Bewegungen; nach einem Fehler gibt es keine automatische Rückkehr allein aufgrund der alten Startposition.

Eine direkte Einspeisung in `pid.command` trennt den vom Regler verfolgten Sollwert von Motion. Dessen Weg-, Geschwindigkeits- und Beschleunigungsgrenzen begrenzen diese Einspeisung dann nicht. Auch sein Schleppfehler bezieht sich auf den anderen Sollwert. Ein Positionssprung erzeugt zudem starke Vorsteuerungsanteile. Eine Injektion würde eine eigenständige Begrenzung von Position, Geschwindigkeit, Beschleunigung, Ausgang und Zeit samt konsistenter Überwachung benötigen; das wäre ein separates Vorhaben.

Ein späterer Chirp kann als begrenzte, plannergeführte Bahn untersucht werden, soweit der tatsächlich ausgeführte Verlauf aufgezeichnet wird. Das ist nicht gleichbedeutend mit einem frei eingespeisten idealen Chirp oder PRBS. Die im Auszug beschriebene selbstfahrende Offline-Trägheitsschätzung scheidet unter der Voraussetzung des Operators aus.

### 5. Messung und Zykluszuordnung

**Empfehlung: vorhandenen RT-Sampler zur Datenerfassung verwenden, ergänzt um ausdrücklich definierte Phasen und einen unabhängigen Zykluszähler.** Der User-Prozess leert nur den Puffer und wertet aus. Kein Polling von `halcmd`, keine Dateiausgabe oder Regression im Servo-Thread. Eine eigene kleine RT-Komponente wäre für Wächter, Zeitmarken und phasenbezogenes Festhalten von Signalen begründbar; einen neuen Datenlogger würde ich erst bei einer konkreten Grenze des vorhandenen Samplers bauen.

Ein Datensatz braucht mindestens: Lauf-/Kandidatenkennung, Zyklus und Messphase, Sollposition/-geschwindigkeit/-beschleunigung, Rohposition und skalierte Rückmeldung, Ist-Geschwindigkeit, Rohmoment, PID-Ausgang, Motion-Fehler, Freigabe, rohe Status-/Moduswörter und verfügbare Busgültigkeit. Alle für die Skalierung nötigen Metadaten gehören zum Lauf.

Für den geprüften Aufbau würde ich drei Zeitpunkte beschreiben: **nach den Eingangsreads**, **nach Motion**, **nach PID vor dem Senden**. Werte aus verschiedenen Zeitpunkten werden mit derselben Zykluskennung festgehalten oder über getrennte Sampler zusammengeführt. Eine einzelne Zeile am Thread-Ende macht die enthaltenen Werte nicht automatisch gleich alt. Der aktuelle Motion-Fehler hat eine andere Eingangsphase als die aktuelle PID-Rückmeldung. Auch ein 1-ms-DC-Takt beweist nicht den physischen Aufnahmezeitpunkt des Encoders oder die Wirksamkeit des gesendeten Sollwerts.

Überlauf, Lücke, Zeitbasiswechsel oder unbekannte Busfrische machen den betroffenen Versuch unbrauchbar. Der Wächter muss unabhängig vom Logger weiterarbeiten. `sampler` meldet FIFO-Überläufe; daraus oder aus `halsampler -t` allein würde ich keinen physischen Messzeitstempel ableiten. [Sampler v2.9.4](https://raw.githubusercontent.com/LinuxCNC/linuxcnc/v2.9.4/src/hal/components/sampler.c), Zeilen 138–190. Identische Positionswerte können im Stillstand korrekt sein; Frische braucht ein eigenes Transport-/Zyklusmerkmal.

### 6. Laufabbruch und Tod des Tuners

**Empfehlung: ein gelatchter RT-Versuchswächter plus ein separat nachgewiesener physischer Stoppweg; Parameter-Rollback ist kein Stoppweg.** Im beschriebenen Zustand würde ich keine automatisch destabilisierende Suche durchführen. Ein Softwarewächter kann einen Fehler des User-Prozesses behandeln, aber nicht seinen eigenen stillstehenden Servo-Thread oder einen ausgefallenen Bus überbrücken.

Die Abbruchbedingungen umfassen: Ist-Position außerhalb des engeren Versuchskorridors, zu großer zeitrichtig bestimmter Fehler, Übergeschwindigkeit, unzulässiges Moment, anhaltende Sättigung/Schwingung, falscher Modus, Drive-Fehler, Busverlust, fehlende Freigabe/Bedienerzulassung, abgelaufene Versuchszeit und fehlendes Lebenszeichen des Tuners. Der Korridor braucht Reserve für Erkennung **und den nachgewiesenen Brems-/Auslaufweg**. Ein fester Millimeterbetrag ohne diese Rechnung reicht nicht.

Es gibt bereits eine konkrete Begrenzungslücke für die Versuchsplanung: `MAX_OUTPUT = 250` begrenzt hier den PID-Geschwindigkeitsausgang auf 250 mm/s, während der Bahnplaner 100/80 mm/s zulässt. Das sind das 2,5-/3,125-Fache. Vmax des Bahnplaners ist daher kein ausreichender Deckel für eine Reglerkorrektur. `FERROR = MIN_FERROR = 1 mm` bleibt innerhalb des vorgesehenen Geschwindigkeitsbereichs bei 1 mm; es wird im langsamen Versuch nicht automatisch enger. Belege: Maschinen-INI und `control.c`, Zeilen 445–486. Engere Versuchsgrenzen müssen aus Baseline, Messfehler und verfügbarem Raum abgeleitet werden.

Bei einem normalen Qualitätsabbruch ist ein kontrollierter Halt denkbar; bei instabilem Regler muss der dafür geeignete antriebsseitige/physische Stopp gesondert feststehen. „Noch im selben Zyklus“ kann höchstens die lokale Entscheidung bezeichnen, nicht den mechanischen Stillstand. Die jetzige Komponente maskiert `drv_fault` unter anderem bei fehlender Freigabe und während des Auto-Reset-Fensters; deshalb rohe Drive-Zustände mitführen und einen Versuch nicht durch automatische Fehlerquittierung fortsetzen (`cia402.comp`, Zeilen 244–274).

Der Tuner erhält eine zeitlich begrenzte Berechtigung mit fortschreitendem Lebenszeichen. Bei Prozessende, Hänger oder Kommunikationsverlust läuft sie ab: Bewegung stoppen, Zustand verriegeln, kein automatischer Neustart. Wiederherstellung erst nach gesichertem Stillstand beziehungsweise gesicherter Last, Prüfung des tatsächlichen Zustands und neuer Zulassung. „Letzter guter Satz“ allein stellt die vorherige Position, Integrator-/Filterzustände und ausstehende Bewegung nicht wieder her. Siehe Q-AT-2 und Q-AT-3.

### 7. Schreiben, RAM/EEPROM und Rücknahme

**Empfehlung: ein einziger Parameterschreiber mit einer kleinen, versionsgebundenen Positivliste und einem Journal.** Vor jedem Versuch gehören Achse/Slave-Identität, Gerät/Firmware, Datentyp, Skalierung, bisheriger Wert und erlaubter Bereich in den Auftrag. Joint 0 ist hier EtherCAT-Slave 2; eine bloße Nummer ohne Zuordnung genügt nicht. Ein SDO-Timeout bedeutet „Ausgang unbekannt“, nicht „Wert unverändert“ und auch keinen Anlass für blindes Wiederholen.

Mehrere `setp`-Aufrufe bilden keinen atomaren Satz. Ein späterer Bau braucht entweder eine kohärente Übernahme vorbereiteter Werte an einer definierten RT-Grenze oder ausdrücklich nur einzelne Änderungen unter dafür zulässigen Bedingungen. Mechanischer Stillstand bedeutet insbesondere bei Z nicht „ohne Reglerwirkung“. Nach einer Änderung: Rücklesen, wirksamen Satz kennzeichnen, Einschwingen beobachten, dann erst eine Bewegung zulassen. Online-Adaption darf den geprüften Satz nicht unbemerkt weiter verändern.

Ob `ethercat download` neben der konkreten `lcec`-/Master-Version konfliktfrei und mit genügend Zeitreserve arbeitet, ist aus den vorliegenden Quellen **nicht belegt**. Das würde ich weder pauschal verbieten noch zusichern. Vorzuziehen ist ein einziger koordinierter Mailbox-Pfad außerhalb des RT-Threads; parallele Schreiber und konkurrierende PDO/SDO-Zuständigkeit für dasselbe Objekt sind ausgeschlossen. Seine Lastwirkung ist separat zu messen.

**Ja zu RAM während der Suche und einmaligem bewussten Persistieren nach Annahme — aber P0C.13 = 0 ist vorerst nur eine zu prüfende Voraussetzung.** Die widersprüchliche Vorgabe, das Verhalten des P0C.13-Schreibens selbst und die wirksame Speicherung aller betroffenen Objekte müssen geklärt werden, bevor die erste Parameteriteration schreibt. Rücklesen beweist nicht automatisch Nicht-Persistenz oder bereits abgeschlossene interne Übernahme. Bei Teilfehlern erst stoppen, dann den gespeicherten Ausgangssatz vollständig wiederherstellen und prüfen; bei nicht bestätigter Rücknahme verriegelt bleiben. Dateiänderungen, Drive-RAM und EEPROM sind drei getrennte Zustände. Siehe Q-AT-4.

### 8. CSP statt CSV

**Empfehlung: zunächst CSV behalten; CSP als gesonderten Vergleich behandeln, falls CSV trotz sauberer Messbasis ein relevantes Problem übrig lässt.** Die laut Auszug schnellere interne Lageregelung ist ein plausibler Vorteil, aber 250 µs intern statt 1 ms extern beweist weder vierfache nutzbare Bandbreite noch bessere Konturtreue der Maschine. Mechanik, Filter, Sollwertaufbereitung und innere Regler bleiben entscheidend.

Der Umbau ist hier kein einzelner Live-Schalter: `cia402.comp` übernimmt `csp_mode` bei seiner Initialisierung; außerdem enthält die HAL Modusprüfungen für CSV. Sollwertpfad, Skalierung, Homing, Fehlerüberwachung, Stopps und Wiederanlauf müssten neu geprüft werden. Auch in CSP bleiben LinuxCNCs Bahnbegrenzung und eine bewusst abgestimmte Schleppfehlerüberwachung erforderlich. Erst danach wäre ein A/B-Vergleich mit denselben Fahrprofilen und Qualitätsgrenzen aussagekräftig.

### 9. Ort des Werkzeugs

**Empfehlung: ein maschinenspezifischer Runner samt HAL-Einbindung im Config-Umfeld; die Suite zunächst nur als mögliche spätere Bedienoberfläche.** Der Runner verwaltet Zustandsautomat, erlaubte Aufträge, Parameterjournal und Auswertung. Der RT-Wächter bleibt davon unabhängig. Läufe sollen anhand versionierter Daten ohne Browser reproduzierbar auswertbar sein.

Eine WebUI mit Plots und „Übernehmen/Verwerfen“ ist nützlich, sobald der Ablauf trägt. Sie erhält aber keine zeitkritische Aufgabe. Ein Browser-Totmann kann eine Bedienerzulassung ausdrücken; er ersetzt weder den RT-Ablaufwächter noch einen unabhängigen Stopp. Browserverlust muss zum vorgesehenen Versuchsende führen. Umgekehrt darf der Runner nicht stillschweigend neben dem Gateway zum zweiten Bewegungsbesitzer werden: exklusiver Versuchsbetrieb, fremde Bewegungsaufträge gesperrt, Stopps weiterhin zugelassen. Die Integration dieser Besitzregel ist Teil eines späteren Entwurfs.

### 10. Simulation

**Empfehlung: unbedingt, aber als Gegenfallprüfung des Ablaufs und als Test der Auswertung, nicht als Freigabe echter Gains.** Das vorhandene Orient-Modell ist ein guter Ausgangspunkt für Bewegung und Auslaufen; ein vollständiges Modell der verschachtelten Achsregelung ist es nicht.

Zusätzlich würde ich innere Reglerzustände, Ausgangs-/Momentensättigung, variable Totzeit, Busalter/Lücken, Quantisierung, mehrere Trägheiten mit elastischer Kopplung, Haft-/Gleitreibung, Umkehrspiel sowie bei Z Schwerkraft und Bremse variieren. Es sollen auch Modelle vorkommen, auf denen der Optimierer keine Verbesserung finden darf. Künstliche Daten mit bekannter Phasenverschiebung prüfen, ob die Auswertung echte Verbesserung von bloß verschobenen Fehlerkurven unterscheidet.

Wichtige Gegenfälle sind Prozessabbruch beim Schreiben, teilweise angewandter Satz, verlorene Antwort trotz erfolgreichem SDO, verspätetes Lebenszeichen, voller Messpuffer, alter Datensatz mit neuer Kennung, unerwarteter Modus und Wechsel der Achsidentität. Außerdem Neustart in jedem Zustand und verweigerte Rücknahme. Ein simulierter RT-Ausfall kann die Folgen zeigen; ein im selben ausgefallenen Thread modellierter Wächter kann dessen Beherrschung nicht beweisen. Simulation ersetzt weder die reale Abschaltmessung noch die Prüfung von Bremse, Firmware und Mechanik.

### 11. Z

**Empfehlung: Z erhält ein eigenes Zulassungsprofil und kommt erst nach geklärter Halte-/Bremsfunktion.** Bis dahin keine automatische Parameteränderung an Z. Eine stillstehende vertikale Achse kann dauerhaft Haltemoment benötigen. Weniger Drehmoment, PID aus oder Drive-Enable aus kann deshalb gerade die falsche Reaktion sein. Auch ein Rücksetzen auf ältere Gains während des Haltens braucht eine begründete Übernahmefolge.

Zu klären sind Bremse/Gegengewicht, Verhalten bei Bus- und Versorgungsausfall, Bremsansteuerung, Haltefähigkeit mit zulässiger Last sowie Weg bis zum gesicherten Stillstand. Falls die Last nicht zuverlässig gehalten wird, ist zuerst eine geeignete physische Lösung nötig. P02.05 allein beantwortet das nicht.

Spätere Z-Versuche getrennt aufwärts/abwärts, mit Haltephasen und repräsentativen Lasten bewerten. Haltemoment als Baseline von zusätzlicher Welligkeit unterscheiden; positive und negative Momentengrenzen nicht blind symmetrisch verkleinern. Die negative Z-Skalierung muss in der Zuordnung von Richtung, Moment und Schutzgrenze ausdrücklich vorkommen. Ein Lastträgheitsverhältnis beschreibt die Schwerkraftlast nicht vollständig.

### 12. Resonanzen oberhalb der Messbandbreite

**Empfehlung: nein, P09.02 = 3 plus 6077 reichen nicht als Nachweis, dass keine gefährliche Resonanz angeregt wird.** Bei 1 kHz liegt die Nyquist-Grenze bei 500 Hz. Höhere Anteile können nach unten aliasen; Filter können sie auch verbergen. Damit sind weder „oberhalb 500 Hz nichts gesehen“ noch ein kleiner 6077-RMS-Wert ein Entwarnungsbeleg. Schon unterhalb 500 Hz hängt die nutzbare Bandbreite von Aufnahme, Filterung und Phasenlage ab.

Der laut Auszug vom Drive gemeldete Resonanzwert wäre ein Diagnosehinweis. Vor Nutzung müssten Messmodus, Aktualität und mögliche Nebenwirkungen auf adaptive Filter am konkreten Gerät belegt sein. 6077 braucht zudem bestätigte Vorzeichen-/Einheiteninterpretation und bekannte Aktualisierung/Filterung; seine PDO-Zuordnung beweist das nicht.

Für einen Anspruch auf höhere mechanische Bandbreite würde ich eine passende interne Drive-Aufzeichnung, **falls tatsächlich verfügbar**, oder eine ausreichend schnelle externe mechanische Messung vorsehen. Auch ein einzelner Resonanzwert belegt nicht alle Moden. Ohne solche Messmöglichkeiten den Anspruch und die Suchbandbreite begrenzen, keine automatische Notch-Suche aus dem 1-kHz-Spektrum ableiten. Siehe Q-AT-5.

### 13. Last und Störsteifigkeit ohne Schnitt

**Empfehlung: Leerlauf-Bahnfolge und Störsteifigkeit als getrennte Ergebnisse ausweisen.** Gute Vorsteuerung kann den programmierten Verlauf im Leerlauf verbessern, ohne entsprechend mehr Widerstand gegen eine Schnittkraft zu liefern. Leerfahrten allein nehmen das Fräsen deshalb nicht ab.

Ohne Schnitt wäre eine reproduzierbare, begrenzte äußere Belastung mit gemessener Kraft und **unabhängig gemessener Relativbewegung zwischen Werkzeug und Werkstückseite** aussagekräftig. Statisch ließe sich eine richtungsabhängige Nachgiebigkeit, dynamisch eine Antwort auf eine definierte Störung vergleichen. Der Aufbau muss für die Maschine geeignet sein; keine von Hand gehaltene Kraftprobe an der fahrenden Achse. Repräsentative Massen, Auskragungen, Positionen und warme/kalte Zustände ergänzen den Vergleich.

Drive-Moment und Motorgeber allein können eine nützliche Ersatzkennzahl ergeben, aber keine kalibrierte Werkzeugsteifigkeit: Dafür fehlen hier unter anderem bestätigte Kraftumrechnung, Reibungsanteil und Nachgiebigkeit hinter dem Geber. Ein auferlegter Sollwertverlauf ist außerdem keine unabhängige Laststörung. Ohne geeigneten Kraft-/Wegaufbau würde ich nur die Bahnfolge abnehmen und eine spätere repräsentative Schnittabnahme als offen benennen; daraus keine Zusicherung gegen Rattern ableiten. Siehe Q-AT-5.

### Offene Operatorentscheidungen — nur notiert

| Kennung | Zu entscheiden | Empfehlung |
|---|---|---|
| Q-AT-1 | Welche Genauigkeit, Einschwingzeit und Bewegungs-/Lastfälle rechtfertigen den Aufwand; was darf sich keinesfalls verschlechtern? | Erst wiederholte Baseline, dann absolute Grenzwerte und minimale relevante Verbesserung festlegen; getrennt je Achse und Richtung. „Minimaler Fehler“ allein ist kein Abnahmekriterium. |
| Q-AT-2 | Soll der erste Umfang CSV mit festem Drive-Satz, X/Y und geführten Einzelversuchen sein; ist ein unabhängiger Stopp für spätere automatische Versuche vorgesehen? | Diesen kleinen Umfang wählen; keine Suche bis zur Schwingung und keine unbeaufsichtigte Gain-Suche mit der heute beschriebenen alleinigen Software-Abschaltkette. Den Stoppweg vor Bewegungsversuchen klären. |
| Q-AT-3 | Welche Haltebremse/Gewichtsentlastung hat Z tatsächlich, und wie wird die Last bei Drive-/Bus-/Versorgungsausfall gehalten? | Z bis zu bestätigter Halte- und Stoppfunktion aus der automatischen Abstimmung ausschließen. |
| Q-AT-4 | Darf ein späterer eigener Auftrag zunächst ausschließlich Drive-Identität und Parameterbestand lesen und das vollständige passende Handbuch sichern; welche Parameter dürfen anschließend verändert/persistiert werden? | Lesen, RAM-Versuch und Persistieren getrennt beauftragen; kleine Positivliste, vollständige Rücknahmebasis, kein EEPROM-Schreiben in der Suche. Diese Runde autorisiert keinen Maschinenzugriff. |
| Q-AT-5 | Welcher Nachweis ist für Resonanzen und Verhalten unter Last gewünscht; stehen interne Aufzeichnung oder geeignete externe Kraft-/Weg-/Schwingungsmessung zur Verfügung? | Zunächst Anspruch „bessere Bahnfolge im dokumentierten Versuchsbereich“. Mechanische Bandbreite und Frässteifigkeit nur mit zusätzlichen passenden Belegen abnehmen. |

Für die nächste Planfassung würde ich zuerst **Messphasen, Zustandsautomat, begrenzte Kandidatenmenge und die je Achse nachgewiesene Stopp-/Haltefolge** verlangen. Konkrete Gain-Werte oder Schreibbefehle lassen sich aus diesem Brainstorm nicht belastbar festlegen.

## Claude · Synthese nach R593 und Fable · 2026-12-06

Fables Sicht: [servo-autotune.fable.md](servo-autotune.fable.md) (unabhängig, ohne Codex' Antwort).

**Operator-Antworten (2026-12-06, wörtlich):** „keine haltebremse. z hat gasfedern“ · „du darfst parameter lesen“ · „beim trägheitsverhältnis habe ich mal versucht zu optimieren. ist glaube ich etwa bei 12 bis 14 je nach achse“ · „in der maschinenconfig. ich brauche das nur für mich.“ · Maschine erst am nächsten Wochenende online: „wir können alles mal vorbereiten, damit wir nur noch aktualisieren müssen, wenn wir dann die parameter lesen“. Damit beantwortet: Ort (Config-Repo, kein Suite-Feature), Lesen erlaubt, Z: keine Bremse, Gewichtsentlastung über Gasfedern (Verhalten bei Freigabe aus unbekannt). Korrektur des Briefs: **Y und Z** haben negative Skalierung (Codex).

**Einig (alle drei):** CSV bleibt, CSP später gesondert · Reihenfolge-Fix zuerst, als eigene Baseline-Änderung, nie zusammen mit einer Gain-Änderung · Anregung nur über Planer-Bewegungen (MDI), keine Injektion auf `pid.command` · Erfassung mit RT-`sampler`, Auswertung im Userspace · RT-Wächter mit Lebenszeichen des Runners (Tod des Runners → Ablauf, Verriegelung, kein Auto-Neustart) · `MAX_OUTPUT = 250` ist eine Lücke · Online-Trägheitsschätzung nur als eigener Lauf, danach eingefroren; Offline-Schätzung scheidet aus · Antriebswerte während der Suche nur im RAM, Persistieren erst nach Annahme; vor jedem Schreiben Slave-Identität (vendor 0x766 / product 0x402 an der Position) prüfen — Position 1 ist die DVS-Spindel mit anderer 0x2000-Bedeutung.

**Unterschiede und mein Vorschlag:**
1. *Suche bis zum Schwingungsansatz (Fable) vs. keine absichtliche Instabilität (Codex).* → Codex' Linie, konkretisiert als **modellgestütztes** Verfahren: Aus normalen MDI-Fahrten wird die Strecke identifiziert (PID-Ausgang → Positionszuwachs, kurze Impulsantwort). Daraus werden FF1/FF2 berechnet und die P-Reserve offline am Modell bestimmt (Nachbildung von `pid.c` inkl. `error-previous-target`). Auf der Maschine laufen nur Bestätigungsfahrten mit kleinen, vorher begrenzten Schritten; die Stabilitätsgrenze wird nie angefahren.
2. *Neu gefunden:* LinuxCNCs `pid` hat eine eingebaute Relais-Autotune nach Åström–Hägglund (`tune-mode`, `tune-effort`, `ultimate-gain`, `ultimate-period`; in `pid.so` 2.9.4 auf der VM, `man pid`). Sie schaltet den Regelkreis ab und erzeugt absichtlich einen Grenzzyklus — widerspricht dem ersten Umfang; höchstens später als Identifikationsversuch mit kleinem `tune-effort`, nie mit den Ziegler-Nichols-Werten direkt (für CNC zu aggressiv). Auf 2.9.10 bestätigen.
3. *Z:* Gasfedern, keine Bremse. → Z bleibt aus dem ersten Umfang. Am Maschinentag ein eigener Haltetest (Z in sicherer Höhe, Unterlage, Freigabe weg: Richtung und Geschwindigkeit der Drift messen); erst danach ein Z-Profil.
4. *Stoppweg (Codex):* `cia402.comp` kennt keinen Quick Stop; Freigabe weg wirkt nach P02.05 (lesen). Für X/Y den Auslaufweg bei Freigabe weg mit Versuchsgeschwindigkeit messen; Versuchskorridor = Erkennung + gemessener Auslauf + Reserve.
5. *Schwellen:* Fables Zahlen sind Startwerte; die Grenzen kommen aus einer wiederholten Baseline (Streuung), wie Codex verlangt.
6. *Resonanz und Last (Codex):* ohne externe Messung kein Beleg → der Anspruch heißt „bessere Bahnfolge im Versuchsbereich, nichts schlechter“.
7. *Zweiter Bewegungsbesitzer (Codex):* Während eines Versuchs darf die WebUI keine Bewegung auslösen. Vorschlag für den Plan: Versuch nur, wenn kein Client gearmt ist (Lesen über die Gateway-Status-Schnittstelle) — im Plan festzulegen.

**Maschinentag (Entwurf, jeder Schritt mit eigenem Go):** (0) Lesen: Identität, `ethercat sdos`, Parameterliste → Baseline-Datei. (1) Passive Aufzeichnung auf dem alten Stand (Standardprofil, 3×). (2) Cleanup-Branch deployen → dieselbe Aufzeichnung → Phasentabelle (prüft die FF1-Deutung). (3) Auslauf X/Y, Haltetest Z. (4) Identifikation → Vorschlag FF1/FF2/P → geführte Bestätigung X, dann Y (Operator am Notaus, jeder Versuch einzeln bestätigt). (5) Annahme → INI. Antriebsparameter im ersten Umfang nur gelesen.

**Vorbereitung bis dahin (lokal, Config-Repo Branch `autotune` auf `cleanup-20261206`, nichts gepusht):** Leseskript + Baseline-Dekoder · Auswertung (Phasen/Zeitachse, Identifikation, `pid.c`-Nachbildung, FF-Rechnung, Modellreserven, Kennzahlen) mit Tests gegen künstliche Daten bekannter Lösung, auch Fälle ohne möglichen Gewinn und reine Phasenverschiebungen · danach Plan (Messphasen, Zustandsautomat, Kandidatenmenge, Stopp/Halt je Achse) als Codex-Planrunde · erst dann Wächter, Runner, HAL-Overlay · VM-Sim mit Antriebsmodell zuletzt (eine Installationsbitte an den Operator).
