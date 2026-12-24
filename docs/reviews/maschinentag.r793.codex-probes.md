# R793 · Einstellungen 5c · Gegenproben am 24. Dezember 2026

Basis `9a9f3b23ee1854050c0bd62cf63a061db56e7ee6`. Offline unter Node
mit Vue, esbuild und `testGlobals` in `lcnc-webui/src`. Die Speicherlogik
stammt aus 5b. Zeitpunkte der Übergabe, Eingaben und Antworten sind
vorgegeben. Die Ergebnisse prüfen Annahmen des Plans vor dem Bau.

## A · HAL-Pin zwischen Eingabe und Übergabe

Je Fall frische Einstellungen, `noteArmed(true)`, `machine` r4 mit Pin
`old`. Verwendet wurden die Refs sowie `saveMachine` und
`readMachineDraft` aus `SettingsPanel.vue:308–332` und die Maschinenlesung
des Watchers von Zeile 335. Bei der ersten Eingabe `begun = shownNow()`
nehmen, `spindleLoadPin.value = "old.new"` setzen, noch keine Übergabe.
`updateServerCache` liefert ein vollständiges Bild. Nach `nextTick()`
die geplante Übergabe mit `saveMachine("spindleLoadPin")` nachstellen.
Sendekandidat aus `sectionSave("machine").payload()`.

| Bild während der Eingabe | Übergabe | Ref nach Watcher | Kandidat mit Basis | Form danach |
|---|---|---|---|---|
| Nur Features geändert | aktueller Ref | old | old auf r4 | old |
| Pin inzwischen foreign auf r5 | aktueller Ref | foreign | foreign auf r5 | foreign |
| wie vor | old.new aus lokaler Kopie | foreign | old.new auf r5 | old.new |
| wie vor | old.new aus lokaler Kopie unter `onShown(begun, …)` | foreign | keiner | foreign |

Die lokale Kopie wurde direkt vor der Übergabe in den Ref zurückgelegt.
Nur im letzten Fall war der Grund `the setting changed meanwhile`.
Die Probe prüft die Bindung der Übergabe. Sie simuliert keine nativen
DOM-Ereignisse.

Zusatzfall mit abgelehntem Pin `bad`, sichtbarer Folgeeingabe `better`
und `noteArmed(false)` vor deren Übergabe. Der Speicherweg hat keinen
Sendekandidaten und kennt weiter `bad`. Wird nur die Unterdrückung
während des Tippens beendet, ergibt `fieldStates("machine",
{spindleLoadPin:"better"}, loadMachineDefaults())` für den Pin
`refused`. Die Ablehnung gehörte zu `bad`.

## B · Keine Antwort, erste Folgeliste fehlt

Wie [R792, Probe C](maschinentag.r792.codex-probes.md), mit einer
Instanz der Funktionen aus `DevicesSettings.vue`. Liste und Schalter
beginnen bei B auf aus, r4. `setOtherSim` verlangt an. Der Server der
Probe übernimmt an auf r5, die Antwort bleibt aus. Das Promise liefert
`null`. Der erste nachfolgende Abruf scheitert. Dann gelingt Retry.

| Zeitpunkt | Server | angezeigter Wert | gesperrt |
|---|---|---|---|
| Nach Ende der Wartezeit und Lesefehler | an r5 | aus r4 | ja |
| Nach Retry | an r5 | an r5 | nein |

Das ist eine gültige Reihenfolge für `request` laut `lcncWs.ts:504–529`.
Die Sperre wirkt. Die alte Zeile beweist den aktuellen Zustand nicht.

## C · Safe Z als gehaltene Vorgabe

`machine` r4 mit Run from Line aktiviert, Safe Z an, vorwärts, 8000.
Für die Öffnung `loadMachineDefaults()` und `shownNow()` nehmen.
Wie in `GcodePanel.vue:935–938` nur bei Änderung über `onShown`
speichern. Antworten per `noteSaveAnswer`, Bilder per `updateServerCache`.
Es wurde kein Startbefehl gesendet.

| Schritt | Safe Z gehalten / Entwurf | Kopf aus saveStatusText() |
|---|---|---|
| aus gewählt, Antwort ok=false mit write failed | an / aus | Save failed — machine: write failed |
| wieder geöffnet, an beibehalten | an / aus | Save failed — machine: write failed |
| Drehzahl 7000 bestätigt, Bild r5 mit 7000 | an / aus | Save failed — machine: write failed |
| nochmals aus gewählt | an / aus | Saving… |

Im letzten Schritt war der neue Kandidat tatsächlich `rflSafeZ=false`.
Die erfolgreiche Drehzahländerung hatte den früheren Ablehnungsgrund
nicht beseitigt. Nach `dropPendingSaves` und `invalidateServerSettings`
war `serverSettingsReady` false, `loadMachineDefaults()` lieferte weiter
an, vorwärts, 7000. Das prüft die Lesefunktion, keine Erreichbarkeit
des Starts bei Verbindungsverlust.
