# R798 · Startpaket Q795-1 · Gegenproben zu Plan v2

24. Dezember 2026. Stand `6404b5b41a5be5e7771a0b6589f7fe4a1817dee6`
aus `git archive` in einer temporären Kopie. Vitest mit einzeln
ausgelösten Pad-Abrufen. Die vorhandenen Dateien `actionAdmission`,
`gamepadProfile` und `useGamepad` waren mit 49/49 Tests grün.
Die zusätzlichen Proben enden an den Callbacks des Composables.
Kein Browser, Gateway oder Maschinenlauf.

## A · Wiederholung von MT797-01

Die [vier Varianten von R797](maschinentag.r797.codex-probes.md)
mit genau einer Startbelegung je Stand. Nur für diesen Vergleich
bildet der Test die geplante Sperre nach. Vor dem Abruf vergleicht er
Profil des aktiven Pads und Achsumkehrungen, ruft bei Änderung
`stopAllJog()` und sperrt den Start bis zur Ruhe gemäß
`resolveLogical` mit der aktuellen Totzone. Diese Sperre liegt im
Test vor der nachgebildeten Zeilenprüfung.

**4/4 grün.** Jeweils genau ein „blocked L3“ und kein Start bis zum
Loslassen, auch beim Wechsel von A zu RB mit und ohne Abwahl durch
das neue Einstellungsbild. Anschließend nach Abwahl und erneutem
Druck genau ein `requestStart`.

## B bis D · Was die übrigen Pfade am Basisstand tun

Hier läuft `useGamepad.ts` unverändert. Ausgangspunkt ist
`useGamepad.test.ts:1–67` mit Zugriff auf die Konfigurations- und
Settings-Refs sowie einem Protokoll für `send` und `fire`. Erstes
Bild in Ruhe. Gleicher Pad-Index und gleiche ID über alle Bilder.
Geprüft sind die vom Plan ausgenommenen Änderungen in B und die
bisherige Verarbeitung nach dem vorgesehenen `stopAllJog()` in C/D.
Die neun roten Erwartungen beschreiben Lücken bei Übernahme dieser
Pfade in v2. Es gibt noch keine Implementierung von v2 zu testen.

### B · Konstante Eingabe, allein das neue Einstellungsbild wechselt

`jog` offen, maximale Geschwindigkeit 10, linker Stick X, alle
anderen Achsen in Ruhe. Einstellungen von außen bei geschlossenem
Settings-Dialog. In jeder Zeile eigener Test. Vor dem Wechsel null
Aufträge, danach zwei Bilder ohne Änderung der Eingabe. Erwartet
jeweils null neue Fahrten.

| Eingabe | Einzige Änderung | Beobachtung |
|---|---|---|
| X = 0,12, kein Totmann belegt | Totzone 0,15 → 0,10 | `jog_cont` X, 0,2222 |
| X = 0,60, RT frei | Totmann RT → keiner | `jog_cont` X, 5,2941 |
| X = 0,60, RT frei, RB bereits gedrückt | Totmann RT → RB | `jog_cont` X, 5,2941 |
| X = 0,60, kein Totmann belegt | `jogEnabled` aus → an | `jog_cont` X, 5,2941 |
| X = 0,12, Totzone 0,15 | `btn_x` von Pause auf keine Aktion | kein Auftrag |

Keine Änderung am Profil oder den Achsumkehrungen. Die vier Startfälle
erfüllen daher den Auslöser für `startsWait` aus v2 nicht.

### C · Neuer physischer Stoppdruck trotz gleichem logischen Namen

Standardprofil, Befehle an, A ohne Aktion, Taste 0 gedrückt, Taste 5
frei. Ein Bild. `stopAllJog()` wie beim Wechsel in v2. Das neue Profil
tauscht die Indizes 0 und 5, A erhält die jeweilige Stoppaktion.
Taste 0 loslassen und Taste 5 neu drücken, beides vor dem nächsten
Abruf. Zwei Bilder. Je Fall ist die betreffende Aktion zugelassen.

| Aktion | Beim Wechsel erwartet | Beim Wechsel erhalten | Nach Loslassen und erneutem Druck |
|---|---|---|---|
| E-Stop | `estop` | nichts | `estop` |
| Abort | `abort` | nichts | `abort` |
| Pause | `cycle_pause` | nichts | `cycle_pause` |
| Spindle Stop | `spindle_stop` | nichts | `spindle_stop` |

In beiden Bildern ist das logische A gedrückt. Erst wenn auch das
vorherige Rohbild nach dem neuen Profil gelesen wird, ist zu sehen,
dass die jetzt zuständige Taste 5 vorher frei war.

### D · Ruhe bei offenen Settings

X = 0,60 startet einen kontinuierlichen Jog. `stopAllJog()`, X-Umkehr
einschalten, Settings offen, zwei Bilder mit allen Eingaben in Ruhe.
Im ersten Bild mit geschlossenen Settings X erneut auf 0,60 auslenken.
Bis dahin nur `jog_cont` und ein passendes `jog_lease_end`. Der erwartete
neue Jog fehlt. Nach einem weiteren neutralen Bild bei geschlossenen
Settings und einem neuen Ausschlag kommt `jog_cont` mit −5,2941 und
neuer Lease. Das alte `spent` hat die bereits beobachtete Ruhe verpasst.
