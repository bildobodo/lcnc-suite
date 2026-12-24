# R794 · Plan 5c v3 · Gegenproben am 24. Dezember 2026

Basis `9a9f3b23ee1854050c0bd62cf63a061db56e7ee6`, `lcnc-webui/src`.
Offline mit Node, Vue, esbuild und `testGlobals`. Der Ablauf stellt
die Planregeln nach. Es gibt noch keinen 5c-Produktcode.

## A · Zeitpunkt der Vorbelegung

Echte Speicherfunktionen aus `defaults.ts`, die Übernahme des Schalters
aus `App.vue:1846,2276–2278` und `startRefusal` aus `actionAdmission.ts`.
Für die Probe ist das Programm geladen und unverändert. Die letzte
Spalte modelliert die Prüfung beim Bestätigen eines beim Öffnen
eingefrorenen Dialogs. Sie verlangt Bereitschaft und dieselbe Bindung.
Die Probe macht keine Aussage über einen wirklichen Tastendruck, Arm
oder weitere Startbedingungen.

1. Mit `updateServerCache` Run from Line an, Safe Z aus, Rev, 4000
   bei Maschinenrevision 5 vorgeben.
2. Wie in `lcncWs.ts:204–205` die ausstehenden Speicherungen verwerfen
   und `invalidateServerSettings()` aufrufen. Nach `nextTick()` vor dem
   ersten Bild der neuen Verbindung `bindingGeneration()` und die drei
   Werte aus `loadMachineDefaults()` als Dialogzustand festhalten.
3. Mit `updateServerCache` Run from Line an, Safe Z an, Fwd, 8000
   wieder bei Revision 5 liefern. Nach `nextTick()` erneut lesen.

| Zeitpunkt | Bindung | serverSettingsReady | Run from Line | loadMachineDefaults | früher Dialog | bereit und gleiche Bindung |
|---|---|---|---|---|---|---|
| nach 2 | 1 | false | an | aus, Rev, 4000 | aus, Rev, 4000 | false |
| nach 3 | 1 | true | an | an, Fwd, 8000 | aus, Rev, 4000 | true |

`startRefusal({activeFile:"A.ngc",editing:false,loading:false})` ergab
im Zwischenraum `null`. Wer erst nach Schritt 3 vorbelegt, bekommt
alle drei neuen Werte. Ein Vergleich der Bindungsnummer allein erkennt
die zu früh gelesenen Werte nicht.

**Kontrolle der neuen Aufteilung.** Nach Schritt 3 mit `noteArmed(true)`
und `saveMachineDefaults({rflSafeZ:false})` die Änderung als Settings-
Eingabe auslösen. In `sectionSave("machine")` die Nutzdaten als gesendet
buchen und mit `noteSaveAnswer` negativ beantworten. Der Entwurf zeigt
aus, `fieldStates` ergibt `refused`, die Vorbelegung aus dem gehaltenen
Stand bleibt an, Fwd, 8000. Kein weiterer Sendekandidat.

## B · Eingabe des HAL-Pins

[R793, Probe A](maschinentag.r793.codex-probes.md) mit den Regeln von
v3 wiederholt. Im extrahierten `readMachineDraft` bleibt die eine
Zuweisung an den Pin während der Eingabe aus. Bei der ersten Änderung
`shownNow()` aufnehmen, bei der Übergabe `onShown` damit aufrufen. Bei
Disarm stattdessen den lokalen Text verwerfen und erneut lesen.

| Fall | vor Abschluss | Kandidat | danach sichtbar |
|---|---|---|---|
| anderes Feature geändert | old.new | old.new auf r4 | old.new |
| Pin fremd auf r5 geändert | old.new | keiner | foreign |
| Disarm, wieder Arm | old.new | keiner | old |

Die zweite Zeile lieferte den Grund `the setting changed meanwhile`.
Die einmalige Übergabe bei gemischten Tastaturen bleibt im Browser
am Bau zu prüfen.
