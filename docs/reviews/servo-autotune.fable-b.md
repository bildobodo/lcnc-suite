# Servo-Autotuning Stufe B — unabhängige Prüfung (Fable, 2026-12-08)

**Stand.** Geprüft ist der Zweig `autotune` des Config-Repos am Kopf `dc850c8` (Arbeitsbaum sauber). Während der Prüfung kamen `drive_write.py`, `ident.py` und die R612-Korrekturen dazu; Zeilennummern gelten für `dc850c8`. Die Unit-Tests laufen: 89 Tests, OK.

**Kennzeichnung.**
- **[Q]** an Quelle oder Handbuch nachgelesen (Datei:Zeile).
- **[T]** selbst ausgeführt (Repro auf dem Test-Rig `tests/test_tune.py`, nichts im Repo geändert).
- **[A]** Annahme oder Schluss, nicht belegt.

Handbuchzeilen beziehen sich auf `lce-manual-v2024.txt`, LinuxCNC-Zeilen auf `lcnc-src-2.9.10/emctaskmain.cc` und `bg/upstream-2.9.4/`.

## Kurzfassung

1. **Wichtigster Befund (M0):** Die „Verbesserung" 24,2 → 1,3 µm aus dem VM-Nachweis ist auf der Bank eine Verschiebung um genau einen Servozyklus, kein Gewinn an Genauigkeit. Das heutige FF1 = 1,05 ist 1 + P·T (50 × 0,001). Übernimmt der Operator die Empfehlung nur für X und Y, läuft Z den beiden um 1 ms voraus.
2. Der Ablauf von `tune.py` ist solide: Ich fand keinen Weg, auf dem ein Wert außerhalb des Bandes aktiv wird. Ein Fehlschlag im Skript schreibt die Ausgangswerte zurück, außer das Skript stirbt hart (SIGKILL, Absturz in numpy) oder `halcmd` versagt beim Zurückschreiben; dann gilt F2.
3. Ein Sackgassen-Fehler bleibt: `tune.py restore` stürzt nach dem Zurückschreiben ab, wenn die Sitzung mit halbem Modell offen blieb. Die Marke bleibt dann für immer stehen (F1, [T]).
4. Nach einem Abbruch in der Fahrt bleibt der Kandidat aktiv, bis jemand `restore` tippt. Die Suite zeigt dabei nur einen kahlen Programmstopp (F2, F3).
5. Die Bewertung hat keinen Schutz gegen eine gleichmäßige Drift: etwa 1 % je Durchgang ergibt „bestätigt" ohne echte Wirkung (M1). Ein Abschlusslauf mit den Ausgangswerten behebt das.
6. Ein Autotune mit Antrieb ist machbar, ohne die Selbstfunktionen des LC-E zu benutzen. Trägheit und Reibung kommen aus den Aufnahmen (6077 und 606C sind im PDO).
7. Der erste Antriebsschritt sollte verstärkungsneutral sein: P08.15 ehrlich machen, P08.00 gegenläufig. Er prüft zugleich die angenommene Struktur.
8. Anheben der Drehzahlkreis-Verstärkung ist mit Trapezprofilen nicht absicherbar. Ohne breitbandige Anregung bleibt nur der heutige Stand als bewiesen stabil.
9. `drive_write.py` hält die EEPROM-Regel richtig ein, ist aber nur ein Schreibprimitiv: keine Schrittgrenze, keine Reihenfolge für das Paar P08.00/P08.15, kein Stillstandstest (W1–W4).
10. „Nie dauerhaft" hat eine Folge, die der Operator entscheiden muss: Nach jedem Aus- und Einschalten des Antriebs gelten wieder die alten Antriebswerte, die INI aber ist auf die neuen abgestimmt (R1).

## 1. Fehler im Gebauten

### F1 · `tune.py restore` stürzt ab und lässt die Marke stehen [T]

- `tune.py:433` trägt `s["model"]` ein, bevor seine Schlüssel vollständig sind (`check_prediction_rms_um` kommt erst in Zeile 439, `usable` in 447).
- Bricht Schritt 4 (M171 P5) dazwischen ab, etwa durch einen Abbruch des Bedieners während der Modellrechnung, speichert `bail` diesen halben Stand.
- `bail` selbst ist seit R612 geschützt (Zeile 738–742): Die Marke wird entfernt, nur `report.md` fehlt. Das habe ich nachgestellt.
- Bleibt die Sitzung aber offen, weil das Zurückschreiben in `bail` einmal scheitert (zum Beispiel ein `halcmd`-Timeout), dann läuft später `cmd_restore`. Es schreibt die Gains zurück und ruft in Zeile 874 ungeschützt `write_report`. Der wirft `KeyError: 'check_prediction_rms_um'`, und Zeile 875 (`os.remove`) wird nie erreicht.
- Folge: Die Gains sind zurück, aber jeder Start wird mit „an earlier session is still open" verweigert, und `restore` stürzt jedes Mal wieder ab. Heraus kommt man nur durch Löschen von `open.json` von Hand.
- Behebung: in `cmd_restore` dieselbe Ordnung wie in `bail` (Marke entfernen, Bericht geschützt danach) und `s["model"]` erst eintragen, wenn es vollständig ist.

### F2 · Nach einem Abbruch in der Fahrt bleibt der Kandidat aktiv [T]

- Ablauf: Abbruch, Not-Halt oder Schleppfehler während eines Kandidaten-Durchgangs. Es läuft kein Skript, die Sitzung bleibt offen, FF1/FF2 bleiben auf dem Kandidaten. Das ist so dokumentiert.
- Ein neuer Start wird von `M171 P0` verweigert (`tune.py:559`) und ändert nichts. Im Rig blieb FF2 dabei auf 0,0065665 statt 0,0035.
- Tippt der Operator `restore` nicht, fährt die Maschine mit dem Kandidaten weiter, bis LinuxCNC neu startet. Die Werte liegen im Band (FF1 0,90–1,10, FF2 0–0,010), der Schaden ist also begrenzt: bei 60 mm/s höchstens rund 120 µm Schleppfehler [A, aus e = (FF1 − 1)·v/P].
- Vorschlag: `M171 P0` stellt bei offener Sitzung selbst wieder her. Die Achse steht (P0 läuft vor der ersten Bewegung, die Warteschlange ist leer), es ist derselbe Code wie `restore`. Danach verweigern oder neu beginnen.

### F3 · Der Operator sieht in der Suite keinen Grund [Q]

- Ein M1xx mit Rückgabe ≠ 0 setzt nur `execState = EMC_TASK_EXEC_ERROR` (`emctaskmain.cc:2836–2847`). Eine Meldung gibt es nur als `rcs_print` unter Debug.
- Der Fehlerzweig (`emctaskmain.cc:2562–2592`) bricht ab und räumt auf. Zwischen Zeile 2540 und 2900 gibt es `emcOperatorError` nur für das Warten auf die Spindelorientierung und einen unbekannten Wartemodus (2717, 2728, 2788), nicht für ein Systemkommando.
- Der Grund steht also nur in `tune/refusals.log`, im Sitzungsprotokoll und auf der Konsole von LinuxCNC. Für F2 heißt das: Der Operator erfährt in der Suite nicht, dass er `restore` ausführen muss.
- Schlanke Abhilfe: Das Skript legt den Grund in eine Datei, die `tune.py status` als Erstes zeigt, und der Programmkopf nennt diesen Befehl. Ein `(MSG, …)` hilft nicht, weil das Programm vorher endet.

### F4 · Der halbe Schritt ist nach einer Begrenzung derselbe Kandidat [T]

- `clamp` begrenzt nach dem Skalieren (`tune.py:402`). War der erste Schritt begrenzt, ist auch der halbe begrenzt: `delta FF1 = −0,15` ergibt für Kandidat 1 und für „half the first step" (Zeile 494) beide Male FF1 = 0,99.
- Folge: ein verschenkter Durchgang. Schlimmer ist, dass derselbe Satz eine zweite Chance gegen die Rauschschwelle bekommt.
- Für die heutigen Werte (1,05 → etwa 1,00) tritt es nicht ein. Niedrig.

### F5 · Neustart überlappt das Zurückschreiben [Q, A]

- Bei einem Abbruch schickt Task dem Kind SIGINT und vergisst die Prozessnummer sofort (`emctaskmain.cc:2550–2558`); er wartet nicht.
- Das Zurückschreiben dauert etwa 1 s. Startet der Operator in dieser Zeit neu, schützt die Dateisperre `M171 P0`, aber jede andere Bewegung (MDI, Jog) läuft während des `setp`.
- Der Sprung im Reglerausgang ist dann (ΔFF1·v + ΔFF2·a), also klein und begrenzt. „Nur im Stillstand" gilt hier nicht streng. Niedrig.

### F6 · Rundung beim Zurückschreiben gegen den INI-Vergleich [Q]

- Geschrieben wird mit `%.6g` (`tune.py:221`), der INI-Vergleich verlangt 1e-6 relativ (Zeile 593).
- Ein INI-Wert mit sieben geltenden Ziffern wird nach einem Zurückschreiben von der nächsten Sitzung abgelehnt („restore or restart"), und `restore` kann es nicht heilen.
- Die Empfehlung des Werkzeugs selbst hat sechs Ziffern und ist nicht betroffen. Niedrig; `%.9g` behebt es.

### Geprüft und in Ordnung

- **M1xx wartet auf den Stillstand.** `EMC_SYSTEM_CMD` wartet auf Bewegung und IO (`emctaskmain.cc:1505–1511`), davor steht `FINISH()` (`emctask.cc:105`). [Q]
- **Die Tilde im `PROGRAM_PREFIX` wird aufgelöst** (`emctask.cc:173`, `TildeExpansion`). M171 wird also auch mit `~/linuxcnc/nc_files` gefunden. [Q]
- **P und Q kommen als `%f`** (`emctask.cc:107`). `cmd_mcode` rechnet damit. [Q]
- **Lauf ab Zeile und zweiter Start.** Ohne Sitzung verweigert jeder Schritt; mit Sitzung verlangt `_step` genau den nächsten Schritt. Trifft ein Lauf ab Zeile nach einem Abbruch zufällig den passenden Schritt, enthält die Aufnahme zusätzliche Bewegungen, und `recording.py` verwirft sie (`moves_found != moves_expected`, `recording.py:348`). [Q, T über `test_step_out_of_order…`]
- **Vorschub-Override, Pause, fremde Achse** machen die Aufnahme ungültig (Spitzengeschwindigkeit, Verweilzeiten, `_vcmd` anderer Gelenke). [Q]
- **Die Vorschau der Suite führt M171 nicht aus**: `gcodemodule.cc:568` ruft nur einen Rückruf, und der des Gateways ist leer (`lcnc-gateway/gcode_canon.py:817`, `pass`). [Q]
- **Heute schreibt nichts in die Antriebsparameter.** `ethercat-conf.xml` hat weder `sdoConfig` noch `initCmds`; die HAL-Dateien und die INI rufen `ethercat` nicht auf; `shutdown-drives.sh` setzt nur den Buszustand (`ethercat states PREOP`, Zeile 111). [Q, grep über das Config-Repo ohne `tuning/`]

## 2. Ist die FF1/FF2-Methode tragfähig?

Die Rechnung ist tragfähig: Der Regelkreis ist in FF1 und FF2 linear, die Empfindlichkeit ist deshalb exakt, und jede Entscheidung fällt auf gemessenen Läufen. Die Zielgröße aber braucht vor dem Maschinentag eine Entscheidung (M0). Eine falsche Empfehlung kann auf der echten Maschine aus diesen Gründen entstehen:

**M0 · Das Werkzeug misst gegen den Sollwert des vorigen Zyklus; die heutigen Werte sind auf denselben Zyklus abgestimmt.** [Q, T]
- `pid` rechnet mit `error-previous-target true` (`cia402.hal:296`): Fehler = Sollwert des vorigen Aufrufs − Istwert (`man 9 pid`). Der Schleppfehler von Motion ist dieselbe Größe (`control.c:466`, vor dem neuen Sollwert berechnet). In den tp5-Daten sind `x_ferr` und `x_pid_err` gleich.
- Bei konstanter Geschwindigkeit v gilt im eingeschwungenen Zustand: Sollwert(k) − Istwert(k) = v·T − (FF1 − 1)·v/P. Mit FF1 = 1 + P·T ist das null. P = 50 und T = 1 ms geben genau 1,05, den heutigen Wert aller drei Achsen. [A: Der Operator hat damals Soll und Ist desselben Zyklus verglichen.]
- Nachgerechnet auf den Rohdaten des VM-Nachweises (`tp5/00-full`, aktive Phasen wie in `tune.py`):

| Durchgang | FF1 / FF2 | Fehler gegen vorigen Sollwert (RMS / Spitze, µm) | Fehler im selben Zyklus (RMS / Spitze, µm) |
|---|---|---|---|
| std_1 | 1,05 / 0,0035 | 24,20 / 68,0 | 1,48 / 9,7 |
| check_0 | 1,05 / 0,0035 | 26,82 / 52,3 | 2,18 / 9,7 |
| cand_1 | 0,99975 / 0,002365 | 1,31 / 9,9 | 24,00 / 60,3 |
| confirm | 0,99971 / 0,002317 | 2,02 / 10,2 | 26,65 / 45,3 |

- Auf der Bank sind die beiden Sätze also gleich gut. Sie unterscheiden sich um einen Zyklus Zeitversatz: FF1 um P·T = 0,05, FF2 um etwa T. Das „bestätigt, 26,8 → 2,0 µm" ist die Wahl der Paarung, kein Gewinn.
- Welche Paarung der wahren Lage näher ist, hängt von der Laufzeit der Rückführung über den Bus ab. Aus diesen Signalen lässt es sich nicht entscheiden. [A] Für die Kontur ist es gleichgültig, solange **alle Achsen dieselbe Paarung** haben.
- Das Risiko: X und Y gehen auf 1,00, Z bleibt auf 1,05 (Z hat kein Tune-Programm). Dann läuft Z um 1 ms voraus; bei 60 mm/s in Z sind das 60 µm Bahnfehler in XZ und YZ, die es heute nicht gibt.
- Der Bankwert sagt nichts über die Maschine. Die Struktur des Arguments gilt aber dort genauso.
- Was zu tun ist:
  - Der Operator entscheidet die Paarung einmal. Für „voriger Sollwert" spricht, dass der Schleppfehler von LinuxCNC dann nahe null liest und FERROR enger werden kann.
  - Die Entscheidung gilt für alle drei Achsen zugleich. Bis Z dieselbe Abstimmung hat, wird keine Empfehlung für X und Y eingetragen.
  - Der Bericht nennt beide Fehler und dazu einen versatzfreien Rest (Fehler nach Abzug des Anteils proportional zur Geschwindigkeit). Nur der Rest ist ein Gewinn an Dynamik; als „bestätigt" sollte nur er zählen.

**M1 · Drift wird als Verbesserung gelesen.** [Q, gerechnet]
- Die Schwelle ist `J0 − max(Spanne, 2 % · J0, 0,2 µm)` (`tune.py:418`, `466`).
- Beispiel: Der Fehler sinkt durch Erwärmung um 1 % je Durchgang. Baseline 20,0 / 19,8 / 19,6 µm ergibt J0 = 19,8 und die Schwelle 19,4. Kandidat 1 läuft zwei Durchgänge später und liegt allein durch den Trend bei 19,2: „besser".
- Das Prüfprofil liegt drei Durchgänge auseinander (3 % Trend gegen etwa 2 % Toleranz, Zeile 513–515): „bestätigt".
- Abhilfe: ein Abschlusslauf des Standardprofils mit den Ausgangswerten (A-B-A). Der Kandidat muss besser sein als beide Enden. Dazu eine Mindestwirkung für eine Empfehlung, etwa 15 %, denn eine Änderung um 3 % lohnt keinen INI-Eintrag.

**M2 · Reibung wird auf FF1/FF2 projiziert.** [A]
- `ls_step` (`tune.py:375`) hat nur zwei Spalten. Ein Fehleranteil mit dem Vorzeichen der Geschwindigkeit (Umkehrspitzen, Coulomb-Rest) hat keine eigene Spalte und verschiebt FF1.
- Abhilfe: Störspalten `sign(v)` und Konstante mitschätzen und verwerfen; geschrieben werden weiter nur FF1/FF2.

**M3 · Was die Bewertung nicht sieht.** [Q]
- `saturated` (Zeile 313) meint nur den `pid`-Ausgang. Das Antriebsmoment (6077) ist aufgezeichnet, wird aber nicht geprüft.
- P06.15 (Handbuch 2559–2561): Unter 10 rpm Solldrehzahl geht der Antrieb in „Zero position locked". 10 rpm sind 0,83 mm/s; bei P = 50 entspricht das 16 µm Lagefehler. Ob das im CSV-Betrieb ohne zugewiesenen Eingang wirkt, steht nicht im Handbuch. Wenn ja, ist der Kreis im Stillstand nichtlinear, und das Ausschwingen nach jeder Bewegung (0,1 s zählen mit) folgt nicht dem Modell.

**M4 · Die Modellzulassung ist schwach.** [Q]
- `usable` verlangt nur r² ≥ 0,9 auf der Geschwindigkeit und die DC-Verstärkung (Zeile 446). In den Konstantfahrten ist u ≈ v, r² ist dort fast immer hoch.
- Die aussagekräftige Zahl, die Vorhersage auf dem Prüfprofil (Zeile 439), wird nur berichtet. Sie sollte zulassen: Vorhersagefehler höchstens ein fester Bruchteil des gemessenen Fehlers.

**M5 · Gemessener Fehler ist nicht wahrer Fehler.** [A]
- Minimiert wird der Fehler, den `pid` sieht. Die Rückführung ist um ein bis zwei Zyklen alt; FF2 nimmt diese Laufzeit mit auf.
- Für die Kontur zählt, dass X und Y dieselbe Dynamik haben, nicht der kleinste Einzelfehler. Nach beiden Achsen prüfen: Die Restverzüge (Fehler geteilt durch Geschwindigkeit beziehungsweise Beschleunigung) sollen gleich sein. Z hat heute FF2 = 0.

**M6 · Ein FF1, das weder 1,00 noch 1 + P·T ist, ist ein Befund, kein Abstimmwert.** [A]
- Mit integrierendem Drehzahlkreis und richtiger Skalierung von 0x60FF ist die DC-Verstärkung genau 1. Das Optimum ist dann FF1 = 1,00 (voriger Sollwert) oder 1,05 (derselbe Zyklus), siehe M0.
- Liegt die Empfehlung auf der Maschine um mehr als 0,01 daneben, zuerst die Ursache suchen (Skalierung, 6091, M2), nicht eintragen.

**M7 · Das Prüfprofil ist nicht unabhängig genug.** [Q]
- Gleiche Stelle der Achse, gleiche Beschleunigung, gleiche Profilfamilie (`profiles_ngc.py`: 25 mm statt 40 mm, 20/45 statt 10/30/60 mm/s). Es prüft die Übertragung auf andere Geschwindigkeiten, nicht auf andere Orte oder Lasten.

**M8 · Die Empfehlung gilt nur für den Antriebsstand der Messung.** FF2 ist im Wesentlichen der Verzug des Drehzahlkreises. Jede Änderung am Antrieb (Abschnitt 3) macht sie ungültig. Der FF-Schritt gehört deshalb ans Ende.

## 3. Ein Autotune mit Antrieb für diese Kaskade

### 3.1 Wie die Teile zusammenhängen [A, Regelungstechnik]

- Geschlossener Drehzahlkreis, von LinuxCNC aus gesehen: etwa `exp(−s·Td) / (1 + s·τv)`, mit τv ≈ 1/(2π·fv) und Td = Bus- und Abtastlaufzeit.
- **FF1** = 1 / DC-Verstärkung, bei richtiger Skalierung also 1. Das gilt für den Fehler gegen den vorigen Sollwert; für denselben Zyklus kommt P·T dazu (M0).
- **FF2** ≈ τv + Td, für denselben Zyklus etwa einen Zyklus mehr. Die heutigen 3,5 ms hießen zum Beispiel 100 Hz Drehzahlkreis plus 1–2 ms Laufzeit. Ein steiferer Antrieb braucht weniger FF2.
- **Pgain** (in 1/s) ist die Durchtrittsfrequenz des Lagekreises. Phasenreserve ≈ 90° − atan(P·τv) − P·Td. Bei P = 50, τv = 1,6 ms, Td = 2,5 ms sind das etwa 78°; bei P = 150 etwa 55°. Faustregel: P ≤ 2π·fv / 5 und P ≤ 1 / (4·Td).
- **Igain: bleibt 0.** Der Integrator des Drehzahlkreises hält eine konstante Last schon ohne bleibenden Lagefehler (Drehzahl = Soll, also P·e = 0). Ein Lage-I bringt nur Phasenverlust und mit Haftreibung Pendeln.
- **Dgain: bleibt 0.** D auf den Lagefehler ist ein P auf den Drehzahlfehler. Den hat der Antrieb schon, schneller und mit weniger Laufzeit. FF0 und Totband bleiben 0.

### 3.2 Was identifizieren und womit

Aus den Aufnahmen, ohne Antriebsfunktion:
- **Trägheit und Reibung** aus 6077 gegen die Bewegung (`ident.py`: T = J·α + B·ω + Tc·sign + T0). Die PDOs sind vorhanden (`ethercat-conf.xml:89–90` und folgende Achsen). [Q]
- **Wahres Trägheitsverhältnis** = J / J_Rotor − 1. Dazu fehlen zwei Eingaben vom Typenschild: Rotorträgheit und Nennmoment (6077 zählt in 0,1 % davon). [A]
- **Drehzahlkreis von außen**: DC, τv und Td aus u → 606C (das FIR gibt es schon). Im Stillstand: Effektivwert und Spektrum von Moment und Drehzahl als Maß für Brummen.

Grenzen dieser Daten:
- Trapezprofile regen oberhalb von etwa 50 Hz kaum an. Reserve und Überhöhung des Drehzahlkreises lassen sich daraus nicht belegen (der Plan sagt das in A5 selbst).
- LinuxCNC tastet mit 1 kHz ab. Resonanzen über 500 Hz erscheinen gefaltet oder gar nicht.

Vom Antrieb selbst, lesend: P09.02 = 3 („Only test the resonance point", Ergebnis in P09.24; Handbuch 2722–2730, 2796). Ob der Antrieb dabei selbst anregt, steht nicht da. [A: passiv]

### 3.3 LC-E-Funktionen unter der EEPROM-Regel

**Die Regel.** [Q]
- P0C.13 entscheidet, ob Busschreiben gespeichert wird: 0 nein, 1 die 2000h-Objekte, 2 die 6000h-Objekte, 3 beide (2893–2900).
- Der Hersteller rät für häufiges Schreiben selbst zu 0 (Er.942, Zeile 3497).
- Die beiden Tabellen widersprechen sich beim Auslieferwert: 3 in Zeile 1257, 0 in Zeile 2897. Nur das Lesen am Antrieb entscheidet.
- P0C.13 liegt selbst in 200Ch. Es auf 0 zu setzen ist ein gespeicherter Schreibvorgang, wenn es 1 oder 3 liest. `drive_write.py` schreibt es richtigerweise nie.

**Benutzbar, wenn P0C.13 = 0 gelesen ist** (alle „Running setting, effective immediately"): [Q]
- P08.00, P08.01 (2630–2635), P08.15 (2680);
- P07.05 (2568), P08.20, P08.21 (2688–2693);
- Notch 1 und 2, P09.12–P09.17 (2760–2777), nur mit gemessener Frequenz;
- P09.02 = 3 als Messung.

**Nicht benutzen, weil sie den Motor selbst bewegen** (LinuxCNC hält dabei die Lage, es käme zum Schleppfehler oder zum Gegeneinander):
- P0D.02 Offline-Trägheitsidentifikation (2955–2957) mit P09.05–P09.09: Dreieck- oder JOG-Betrieb, 100–1000 rpm, bis 2 Umdrehungen (2741–2759). [Q für die Parameter, A für den Ablauf: das Handbuch beschreibt ihn nicht]
- P0D.11 JOG-Probelauf (2962). [Q]
- P0D.03 Anfangswinkelerkennung (2958). [Q, Bewegung A]

**Nicht benutzen, weil sie Werte selbst ändern** (Speicherverhalten nicht dokumentiert):
- P09.00 ≠ 0: Verstärkungen aus der Steifigkeitstabelle (2709–2718).
- P09.02 = 1 oder 2: adaptive Notchfilter 3 und 4; P09.02 = 4 setzt sie zurück (2722–2730).
- P09.03 ≠ 0: Online-Trägheit ändert P08.15 laufend (2731–2737).
- P09.04 = 1: sucht die Schwingfrequenz selbst (2738–2740).

**Nie:**
- P02.31 Werkseinstellung (2339), P0D.00 Software-Reset (2950), P0D.20 Encoder-Reset (2977).
- P0A.03 = 1 „Execute power-off save" (2820–2822): Was gespeichert wird, steht nicht da. Der Parameter fehlt in `lce_params.py` und in den Wächtern von `drive_write.py`.
- Jede Änderung am Bedienfeld des Antriebs. [A: wird immer gespeichert]

### 3.4 Reihenfolge und Regeln

**D0 · Lesen.** Alles aus Abschnitt 4. Kein Schreiben.

**D1 · Nachweis „nur RAM".** Einen unwirksamen Parameter schreiben (zum Beispiel P08.20, solange P08.21 = 0 ist), zurücklesen, Antrieb aus- und einschalten: Er muss den alten Wert zeigen. Erst danach irgendein wirksamer Wert.

**D2 · Identifikation** aus den Baseline-Aufnahmen (3.2).

**D3 · Ehrlich machen, verstärkungsneutral.**
- Annahme: Die wirksame Verstärkung ist proportional zu P08.00 · (1 + P08.15). Das Handbuch sagt es nur qualitativ (1075–1078). [A]
- Mit P08.15 = 13 statt wahr etwa 1 wäre der Drehzahlkreis rund 7-mal steifer, als P08.00 angibt: (1 + 13) / (1 + 1). [A]
- Schritt: P08.15 auf den gemessenen Wert, P08.00 so, dass das Produkt gleich bleibt.
- Die beiden Schreibvorgänge sind nicht gleichzeitig. Zuerst immer der Wert, der den Zwischenzustand **weicher** macht (P08.15 senken, dann P08.00 heben). In Teilschritten von höchstens 20 %, sonst liegt der Zwischenzustand um den Faktor 7 daneben.
- Abnahme: Ein Standarddurchgang davor und danach muss innerhalb der Streuung gleich sein (Fehler, Moment, τv). Ist er es nicht, stimmt die Annahme nicht: zurückschreiben, Schluss.
- Nutzen: P08.00 zeigt danach echte Hertz, und die Momentvorsteuerung (D6) rechnet mit der richtigen Trägheit.

**D4 · Integralzeit.** Regel Ti = 5 / (2π·fv). Die Werkswerte folgen ihr: 25 Hz und 31,83 ms (2630–2635). [Q für die Zahlen, A als Regel] Nur prüfen und angleichen, nicht suchen.

**D5 · Verstärkung anheben: nur bei Bedarf und nur begrenzt.**
- Bedarf besteht, wenn τv aus D2 den Lagekreis begrenzt (τv > 1 / (5·P)). Bei P = 50 hieße das fv unter 40 Hz. Ist das nicht so, bleibt die Verstärkung, wie sie ist.
- „Keine Suche in die Instabilität" heißt hier: ein vorher festgelegtes Ziel, Schritte von höchstens 15–20 %, insgesamt höchstens Faktor 1,5 über dem heutigen Stand. Abbruch an gemessenen Zeichen: Moment-Effektivwert im Stillstand, neue Spektrallinie, wachsende Fehlerspitzen. Nie bis zum ersten Schwingen.
- Mehr als das braucht eine Reservemessung mit breitbandiger, kleiner Anregung auf dem Drehzahlsollwert (ein HAL-Eingriff in den Sollwertpfad). Das wäre eine eigene Entscheidung des Operators.

**D6 · Momentvorsteuerung im Antrieb (optional).** P08.21 mit P08.20 als Filter; sie ist im CSV-Bild eingezeichnet (1687–1705). [Q] Sie verkürzt τv, braucht aber ein richtiges P08.15 und leitet einen 1-kHz-Treppensollwert ab, in dem auch P·e steckt. Nur mit Filter von 1–2 ms und gemessenem Nutzen. [A]

**D7 · LinuxCNC zuletzt.** Pgain aus dem Modell (die Reservegrenzen gibt es in `loopmodel.py`), dann FF1/FF2 mit `tune.py`.

### 3.5 Anmerkungen zu `drive_write.py` [Q]

Richtig gemacht: Identität vor jedem Zugriff, P0C.13, P09.00 und P09.03 vor **jedem** Schreiben gelesen, Original vor dem Schreiben im Journal (mit `fsync`), Rücklesen, P0C.13 wird nie geschrieben.

- **W1 · Kein Paar-Schreiben.** Für P08.00/P08.15 fehlen Reihenfolge und Teilschritte (siehe 3.4, Schritt D3). Als Primitiv einbauen, nicht dem Aufrufer überlassen.
- **W2 · Grenzen sind der ganze Handbuchbereich** (`WRITABLE`: P08.00 bis 2000 Hz). Es fehlen ein Band und ein Höchstschritt relativ zum Journal-Original, wie `BAND` und `STEP_MAX` in `tune.py`.
- **W3 · `restore()` prüft nichts vorher.** Liest P0C.13 inzwischen ≠ 0, wird das Original ins EEPROM geschrieben. Der Inhalt ist derselbe, aber es ist ein Schreibzyklus. Mindestens melden.
- **W4 · Fehlende Wächter.** Kein Stillstandstest vor dem Schreiben. Nicht gelesen werden P08.08/P08.09 (ist die Umschaltung auf den zweiten Satz aktiv, wirken P08.03/P08.04), P08.24, P09.30 und P0A.03.

## 4. Risiken und offene Fragen vor dem ersten Antriebsschreiben

**R1 · „Nie dauerhaft" und die INI passen nicht von selbst zusammen.** Entscheidung des Operators.
- RAM-Werte verschwinden bei jedem Aus- und Einschalten des Antriebs. Die INI (FF2, später vielleicht P) ist dann auf einen Antriebsstand abgestimmt, den es nicht mehr gibt.
- RAM-Werte überleben umgekehrt einen LinuxCNC-Neustart, solange der Antrieb Spannung hat. „Neustart stellt alles her" gilt für `pid`-Pins, nicht für den Antrieb.
- Wege: (a) Die Werte bei jedem Start neu ins RAM schreiben und vor der Freigabe zurücklesen. (b) Am Ende ein einziges bewusstes Speichern durch den Operator; ein Zyklus ist kein Verschleiß. (c) Die INI bleibt bei Werten, die mit **beiden** Antriebsständen stabil sind.
- Bis das entschieden ist: Pgain nie über das heben, was mit dem EEPROM-Stand stabil ist.

**R2 · P0C.13 am Antrieb.** Welcher Wert steht drin? Liest es 1 oder 3: Wer setzt es auf 0, und wird dieser eine Schreibvorgang akzeptiert?

**R3 · Nachweis D1** (nur RAM) an einem Antrieb, bevor irgendetwas Wirksames geschrieben wird.

**R4 · Zuerst lesen**, je Achse: P08.00, P08.01, P08.15, P08.08, P08.09, P08.22–P08.24, P07.05, P09.00–P09.04, P09.12–P09.24, P09.30, P06.11, P06.15, P0A.03, P0C.13. Passen die Skalen aus `lce_params.py` zu einem Wert, den der Operator kennt?

**R5 · Rotorträgheit und Nennmoment** der Motoren. Ohne sie gibt es kein Trägheitsverhältnis. Und: Ist 6077 gemessener Strom oder Sollmoment, wie stark gefiltert? [A]

**R6 · `ethercat download` bei laufendem lcec-Master.** Geht ein SDO-Schreiben im Betrieb durch, und stört es den Zyklus? Zuerst mit einem Lesen und dem unwirksamen Parameter aus D1 zeigen. [A]

**R7 · Schreiben bei freigegebener Achse.** Ein Sprung der Verstärkung im Stillstand gibt einen kleinen Momentstoß. Z trägt Last: Dort nur weicher werdende Zwischenzustände, oder Z ganz auslassen, bis X und Y gezeigt sind.

**R8 · P06.15 im CSV-Betrieb** (siehe M3). In den Stillstandsaufnahmen prüfen: Folgt die Ist-Drehzahl einem Sollwert unter 0,83 mm/s?

**R9 · Ein offenes Antriebsjournal muss jeden Start sperren**, so wie die offene Sitzung in `tune.py`, mit F1 und F2 als Lehre: Wiederherstellen darf an keiner Berichtsdatei hängen, und der Start stellt selbst her, statt nur zu verweigern.

**R10 · Resonanzen über 500 Hz** sieht LinuxCNC nicht. Vor D5 P09.24 lesen und beim ersten Schritt zuhören; der Operator steht an der Maschine.
