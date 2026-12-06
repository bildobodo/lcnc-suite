# Servo-Autotuning — unabhängige Sicht (Fable, 2026-12-06)

Fable (frischer Agent, nur Brief + Quellen, ohne Codex' Antwort) — bis zum Abschluss von R593 zurückgehalten, damit Codex unabhängig blieb.
Von Claude geprüft (2026-12-06): `main:cia402.hal` hat `setp opmode-x/y-near.in1 9` in der Notaus-Kette und `halui.machine.is-on → flip-is-on → halui.home-all` (Auto-Homing bei Machine-On) — beide Aussagen stimmen.

Gelesen (Fable): Brief, `main:cia402.hal`, `main:ethercat-conf.xml`, `main:milling_machine.ini`, `main:cia402.comp`, `control.c` (2.9.4), `man pid`. Nichts geschrieben, nichts ausgeführt. Alle Aussagen zum Antriebsverhalten sind Annahmen, bis die Antriebe gelesen sind.

## 1. Empfehlung

Kein Optimierer, der alles gemeinsam sucht, sondern ein gestuftes, modellgestütztes Verfahren:
**Stufe 0** Reihenfolge fixieren (Reads vor Motion deployen) und alle P02/P07/P08/P09/P0C-Werte per SDO-Upload sichern.
**Stufe 1 (Antrieb)** Trägheitsverhältnis per Online-Schätzung (P09.03), dann Steifigkeitsstufe als 1-D-Suche.
**Stufe 2 (LinuxCNC)** FF1/FF2 per Regression aus normalen MDI-Fahrten.
**Stufe 3 (LinuxCNC)** P stufenweise bis Schwingungsansatz, dann halbieren; gleiches P für alle Achsen.
Zwingend ein Echtzeit-Wächter im Servo-Thread, dem die Gain-Pins gehören (Kandidat/Baseline, Rückfall im selben Zyklus). Werkzeug lebt im Config-Repo, nicht in der Suite. Reihenfolge X, Y, Z zuletzt. CSP ist ein späterer, getrennter Versuch.

## 2. Antworten

**1. Optimal.** Maß ist der zeitrichtige Fehler aus gesampeltem Soll/Ist, nie `f-error`. Ziel: RMS bei Konstantfahrt ≤ 2 µm, Spitze an Beschleunigungskanten ≤ 15 µm (Trapez = unendlicher Ruck), Überschwingen beim Halt ≤ 2 µm / innerhalb ±1 µm nach 30 ms, Stillstands-Momenten-RMS ≤ 1,3 × Baseline. End-P = 0,5 × P am Schwingungsansatz (6 dB Reserve). Abbruch: < 5 % Gewinn in zwei Iterationen oder 8 Iterationen je Stufe.

**2. Zwei Ebenen.** Erst Antrieb, dann LinuxCNC — die Drehzahlregler-Bandbreite begrenzt das mögliche P. P09.03 = 1–2 während 20 Reversierfahrten, Wert übernehmen, Schätzung ausschalten. Steifigkeitstabelle (P09.00 = 1) als 1-D-Suche, +1 je Schritt im Stillstand, bis Stillstands-Momenten-RMS 1,5 × oder hörbar, dann −2. Freie Gains nur, wenn die Tabelle nicht reicht.

**3. FF/P getrennt.** Ja. Regression von (`pid.output − P·e`) bzw. Fehler auf v, a, sign(v) (+ Konstante für Z). Erwartung nach Reihenfolge-Fix: FF1 ≈ 1,00; FF2 ≈ Nachlaufzeit des Drehzahlkreises. P danach in +15-%-Schritten, 50 → höchstens 200. Annahme: Grenze bei 2–3 Zyklen Bus-Totzeit etwa 80–150 1/s.

**4. Anregung.** Stufen 1–3 nur MDI: 40 mm Hub, ≥ 50 mm von jedem Limit, v = 10/30/60 mm/s, a = 750. Injektion optional und nur hinter dem PID (`sum2` vor `velocity-cmd`, Multisinus 5–200 Hz, ≤ 2 mm/s ≙ 0,06 mm bei 5 Hz) — Lagekreis und FERROR bleiben wirksam. Nie auf `pid.command` (umgeht Soft-Limits und Ferror-Logik).

**5. Messung.** `sampler` als letzte Funktion im Servo-Thread + `halsampler -t`. Kanäle: Soll, Ist, `pid.output`, `velocity-fb`, `actual-torque`, Wächterzustand; `overruns` prüfen. Totzeit je Achse per Kreuzkorrelation `pid.output` → `velocity-fb`, als fester Versatz d. Eigene Komponente nur für den Wächter.

**6. Abbruch.** RT-Komponente `tune_guard`: fällt im selben Zyklus auf die Baseline zurück und verriegelt bei |e| > 0,15 mm, Stillstandsschwingung (Vorzeichenwechsel mit Amplitude > 5 µm länger als 50 ms), |6077| > 80 % länger als 20 ms, `pid.saturated`, Tuner-Herzschlag > 300 ms aus (deckt den Tod des Tuners ab). Während des Tunings `maxoutput` = 1,2 × Test-v (statt 250), FERROR/MIN_FERROR 0,3 mm über `ini.N.ferror`/`ini.N.min_ferror` (Pins auf der Maschine bestätigen). Antriebsseitig Überdrehzahl und Momentengrenze lesen, erst dann vertrauen.

**7. Schreiben/Rollback.** PID-Gains nur über den Wächter, nie `setp` direkt auf `pid.*`. SDOs per `ethercat download` bei laufendem `lcec` nach Kenntnis unkritisch (IgH bedient die Mailbox neben PDO), aber langsam → nur im Stillstand, einzeln, mit Rücklesen. P0C.13 vorher lesen und auf 0. „Letzter guter Satz" = Baseline-Datei + vorher geprüftes Restore-Skript. Persistenz bevorzugt als `sdoConfig` in `ethercat-conf.xml` (versioniert) statt EEPROM — ob `lcec` das für generische Slaves kann, bestätigen; die Achs-Slaves haben heute kein `sdoConfig`.

**8. CSP.** Jetzt nicht. Dafür: Antriebs-Schleppfehler (Er.B00) — ohne STO viel wert — und 250-µs-Lagekreis ohne Bus-Totzeit. Dagegen: `cia402.comp` schaltet den Modus nur beim Start, und die Notaus-Kette verlangt opmode = 9 (`opmode-*-near.in1 9`). Entscheidung nach Stufe 3: stabiles P < 80 oder Spitze > 20 µm → CSP-Versuch; Stufe 1 bleibt gültig.

**9. Ort.** Config-Repo: `tune_guard.comp` + Python-Skript + HAL-Zusatz, nur im Tuning-Modus geladen. Die Suite bekommt keinen Pfad, der Gains schreibt; später höchstens ein lesender Plot. Totmann = Herzschlag + Operator am Notaus.

**10. Sim.** Ja, für Ablauf und Abbrüche, nie für Gains. Modell: PT2-Drehzahlkreis, 2–3 Zyklen Totzeit, 0,0083 mm/s Quantisierung, Coulomb-Reibung, Schwerkraft für Z, Austrudeln bei Freigabe aus. Fehlt: Fehlerfälle — Strecke mit 3-facher Verstärkung, +2 Zyklen Totzeit, Tuner per SIGKILL, fehlgeschlagener SDO, Momentensättigung.

**11. Z.** Zuletzt, erst nach Klärung von P02.05 und Bremse. Jede Abschaltung (Ferror!) kann die Achse fallen lassen → Wächter-Schwellen deutlich unter FERROR, nur zurückfallen, nie abschalten. Unterlage unter die Spindel, v ≤ 30 mm/s, nur oberes Drittel. Steifigkeit nie unter den Ist-Wert senken. Regression getrennt auf/ab. FF2 = 0 auf Z ist heute eine Abweichung von X/Y.

**12. Resonanzen.** P09.02 = 3 plus Momenten-RMS (6077) reichen als Indikator für diese Klasse. 6077 bei 1 kHz ist gealiast — taugt nicht zur Frequenzbestimmung. Kerbfilter nur, wenn P09.24 eine Frequenz meldet und die Steifigkeitssuche dort endet.

**13. Last.** Ersatzmaße: Umkehrspitze im Kreis (G2, R20, F3000 — Reibungsumkehr ist eine echte Störung); Antwort auf einen Geschwindigkeits-Störsprung hinter dem PID (1 mm/s) — Spitze und Erholzeit; Verifikation mit Probeschnitt und Aufzeichnung, kein Tuning unter Schnitt.

## 3. Was der Brief falsch sieht oder auslässt

- **FF1 = 1,05 nachgerechnet:** `control.c` bildet `ferror` aus dem Soll des Vorzyklus (Zeile 466, vor der neuen Sollwertbildung); PID mit `error-previous-target` rechnet Soll(k−1) − Ist(k). Beharrung: e = (1 − FF1)·v/P = −1 ms·v → in der deployten Reihenfolge sieht Motion genau null. Brief stimmt; nach dem Fix ist FF1 ≈ 1,00 richtig — Reihenfolge vor jedem FF-Fit einfrieren und deployen.
- **Gleicher Zeitversatz ist kein Konturfehler:** wichtiger als minimaler Schleppfehler je Achse ist gleiche Dynamik auf X/Y/Z (gleiches P, passendes FF2).
- **`MAX_OUTPUT` 250 bei Vmax 100:** ein instabiler Kreis darf heute 250 mm/s (3000 U/min bei vermuteter Steigung) kommandieren, bevor FERROR 1 mm greift; danach trudelt die Achse aus (Annahme P02.05 = 0).
- **FF2 = 0,0035 s** deutet auf ~3,5 ms Nachlauf (~45 Hz, Annahme) — passt nicht zur 25-Hz-Vorgabe; die Antriebe stehen vermutlich nicht auf Werkseinstellung. Erst lesen.
- Nur der Motorgeber wird geregelt: Spindelsteigungsfehler, Umkehrspiel und Nachgiebigkeit sieht kein Tuner.
- Warm tunen (Reibung ändert sich mit der Temperatur).
- Ob 60FF ebenfalls auf 0,1 U/min quantisiert wird, ist offen (bei P = 50 ≈ 0,17 µm Grenzzyklus — harmlos, begrenzt aber die FF2-Auflösung).
- **Auto-Homing bei Machine-On** (`flip-is-on`): der Tuner muss „alle referenziert" abwarten.

Zuerst auf der Maschine lesen (nur lesend): alle Gruppen aus der Brief-Tabelle, P0C.13, P02.05, Momentengrenzen, P0A.08; `halcmd show pin pid.x` und `ini.*`; ob Z eine Bremse hat; die Totzeit aus einer Aufzeichnung.

## 4. Offene Fragen an den Operator

- **Q-AT-F1** Thread-Reihenfolge (`cleanup-20261206`) vor dem Tuning deployen? → ja, zwingend.
- **Q-AT-F2** Erste Sitzung nur lesend (SDO-Upload, Aufzeichnung der Ist-Dynamik)? → ja.
- **Q-AT-F3** P02.05 auf X/Y auf „Nulldrehzahl"? → ja, nach dem Lesen; Z erst, wenn die Bremse geklärt ist.
- **Q-AT-F4** Hat Z eine Haltebremse, wer schaltet sie? → klären; bis dahin kein Z-Tuning.
- **Q-AT-F5** Ziel Konturtreue (gleiches P) oder maximale Steifigkeit je Achse? → Konturtreue.
- **Q-AT-F6** Persistenz über `sdoConfig` im Repo statt EEPROM? → `sdoConfig`, EEPROM-Schreiben aus (P0C.13 = 0).
- **Q-AT-F7** Injektion hinter dem PID (≤ 2 mm/s) erlaubt? → erst nach Stufe 1–3, Operator am Notaus.
- **Q-AT-F8** Werkzeug im Config-Repo statt in der Suite? → ja.
- **Q-AT-F9** CSP-Versuch? → nur, wenn das stabile P in CSV < 80 bleibt.
- **Q-AT-F10** `MAX_OUTPUT` dauerhaft ~120 und FERROR dauerhaft ~0,3 / 0,1? → ja, nach dem Tuning.
