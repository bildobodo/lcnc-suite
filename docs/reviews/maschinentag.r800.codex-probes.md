# R800 · Startpaket Q795-1 · Nachprüfung zu R799

24. Dezember 2026. Basis `6404b5b4`, geprüft an
`55efa058e3a2f21c76a47f4160b14f46e5d304a2`. Ein Commit seit
`6c82d4e0`. Vitest in einer temporären Kopie aus `git archive`.
Chromium am Mock unter der gemeinsamen Sperre mit einem Worker
und dem vorhandenen Build aus dem Kandidaten-Worktree.

## 1 · Wiederholung und Gegenkontrollen

Die drei Dateien `useGamepad`, `actionAdmission` und `gamepadProfile`
bestehen mit 89/89 Tests, dazu 10/10 aus [R798 B–D](maschinentag.r798.codex-probes.md)
mit Konfigurationswechsel wie in der App. Auch die sieben ursprünglichen
[Proben A und B aus R799](maschinentag.r799.codex-probes.md) bestehen
separat. Sie überschneiden sich mit den sieben neuen Fällen im Paket.

Diese sieben neuen Fälle habe ich gegen zwei einzelne Rückänderungen
in der Kopie geprüft. Alle anderen Zeilen blieben jeweils am Kopf.

| Variante in `useGamepad.ts` | Ergebnis der sieben Paketfälle |
| --- | --- |
| `owner.spent = false` wieder im Nullzielzweig von `driveStick` | 2 rot, 5 grün. Verspätetes XYZ und X bei gehaltenem Y auf XZ senden ungewollt `jog_cont`. |
| `JSON.stringify` wieder anstelle von `stableJson` in `noteJogReading` | 2 rot, 5 grün. Umordnung von `buttons` oder der Felder in `sticks.lx` sendet zusätzlich `jog_lease_end`. |
| Unverändertes `55efa058` | 7 grün. Der neue Ausschlag nach Ruhe fährt, die reale Richtungsänderung beendet die Fahrt. |

## 2 · Zwei zusätzliche Fälle am Kopf

Mit `rig({})` aus `useGamepad.test.ts`, jeweils **grün**.

1. Leere Achsenliste, Settings offen, Rohachsen 1 und 3 auf +1.
   Settings schließen, erst zwei Bilder später XYZ setzen. Kein Befehl.
   Nur Achse 3 loslassen und erneut auslenken. Genau ein `jog_cont`
   für Z. Erst nach eigener Ruhe und neuem Ausschlag von Rohachse 1
   kommt Y hinzu. Beide loslassen ergibt zwei Lease-Enden.
2. Steuerkreuz rechts auf Knopf 15 halten. Die Reihenfolge der Einträge
   in `profile().buttons` umkehren. Weiter nur der erste `jog_cont`.
   Dann `btn_x` und `dpad_right` vertauschen. Genau ein
   `jog_lease_end` mit der ursprünglichen Lease, kein Neustart.

## 3 · Startwege im Browser

`run-hold.spec.ts` an den Zeilen 305, 371, 621 und 655 sowie die
Zusatzprobe aus R799, **5/5 grün**. Vier direkte Versuche auf L3
mit und ohne ausstehende Einstellungen hinterlassen vier passende
`td.msgText` und null ungelesene Einträge. Kein Dialog und kein
nachträglicher Start. Auch die Gegenfälle für Pause, Resume, Abwahl,
L1 und ausgeschaltete Funktion bestehen. Beim Wechsel L3 → L4 mit
wiederholtem Space-Keydown und anschließendem Pad-Druck im MDI-Tab
genau ein Eintrag je Zeile und kein Start.

Replay `1117485-1798104156669` mit **69 Frames, 0 Befunden**.
Kein Maschinenlauf und kein vollständiges Merge-Gate in dieser Prüfung.
