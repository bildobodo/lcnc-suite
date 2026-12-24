# R808 · Statuswahrheit, Stufe 1 · Gegenproben am 24. Dezember 2026

`39b5dbf7..083ee07a0754461049a5bcace29f2388a96e1d9c`. Sauberer Kandidatenbaum, Quellen aus `git archive`, vorhandenes `dist` des Kandidaten in einer temporären Kopie. Node 22.24.0. Ein lokaler Mock und ein Chromium unter der Projektsperre. Keine Maschine, keine LAN-Simulation. Befehle sind am Mock empfangene Nachrichten. Über die Ausführung auf LinuxCNC sagen sie nichts aus.

208/208 bestehende Fälle in elf Dateien mit Vitest auf einem Worker bestanden. Geprüft wurden `pressGesture`, `commandDirection`, `jogEvidence`, `jogLease`, `useGamepad`, `machineState`, `permissions`, `ws/statusValid`, `ws/statusStore`, `lcncWs.action` und `lcncWs.clock`. Die folgenden Gegenproben kamen hinzu.

## B1 · Keine Bildcallbacks bei weiterlaufendem Statusstrom

Im 1600 × 1000 großen Fenster wie in `e2e/status-truth.spec.ts` die Seite öffnen, auf das erste Setup-Feld warten, `quiet` einschalten, normalen 200-ms-Takt behalten. E-Stop aktiv, Power aus, Text und Überblendung abwarten. Dann auf der Seite `window.requestAnimationFrame` durch einen Sammler ersetzen. Worker, Timer, DOM und Netzwerk laufen weiter. Mit `status_delta` ON und X = 91 senden.

| Beobachtung | Banner | Funktion der Tasten und Anzeige |
|---|---|---|
| Vor dem Aussetzen | E-STOP | RESET, POWER ON, X = 12.345 |
| Nach 3,1 s und nach 4,4 s | E-STOP, Opazität 1 | E-STOP, POWER OFF, Fwd gesperrt, Stop und Pause offen, HUD gedimmt, X = 12.345 |
| Nach Klick auf E-Stop und Power | E-STOP | `estop`, `machine_off` am Mock |
| Danach auch Status zurückhalten, weitere 2,25 s | E-STOP | Altes Wort weiterhin sichtbar |
| Nur Bildcallbacks freigeben, wartende Callbacks nachholen | Status 2 s old — values not current | X = 91.000, Freigaben noch zu |
| Status freigeben | IDLE | Fwd wieder offen |

Während der Sperre trug der sichtbare Text durchgehend `banner-fade-leave-from banner-fade-leave-active`. In einem weiteren Lauf mit IDLE am Anfang blieb IDLE stehen. Vue wartet in `@vue/runtime-dom/dist/runtime-dom.esm-bundler.js:212–234,280–284` beim Verlassen auf zwei Bildcallbacks. Die Warnung kommt auf der Seite an, sobald genau diese Abhängigkeit wieder läuft.

## B2 · Echte Tastaturaktivierung der fokussierten Knöpfe

Vor dem Druck die Befehlsliste leeren. `Space` mit Playwright getrennt drücken und loslassen. Shift bedeutet einmal `keyboard.press("Shift")` bei gehaltener Leertaste, anschließend einen Timerdurchlauf zulassen. Fehler über `raw` mit `type: "status_error"`, Erholung über ein normales Statusdelta. Die Änderung der Reset-Beschriftung vor dem Loslassen abwarten.

| Druck und Verlauf bis zum Loslassen | Am Mock |
|---|---|
| E-Stop bei ON drücken, dann ESTOP anzeigen | `estop_reset` |
| E-Stop während des Fehlers drücken, Erholung mit ESTOP | `estop_reset` |
| Reset drücken, Fehler, Erholung mit ESTOP | kein Befehl |
| Derselbe Ablauf mit Shift vor dem Fehler | `estop_reset` |
| Power bei ON drücken, OFF trifft ein | `machine_off` |
| Derselbe Ablauf mit Shift | `machine_on` |
| Status zurückhalten bis „values not current“, POWER OFF drücken, Shift, Erholung mit OFF | `machine_on` |
| Power bei ON mit Enter drücken, OFF trifft ein, erneutes Enter-Keydown derselben gehaltenen Taste, dann Keyup | `machine_off`, `machine_on` |

Für den Epochenwechsel ohne Verbindungsfehler zusätzlich `cadence` ausschalten. Reset mit Space drücken, `{op:"status_delta", visEpoch:"stale", data:{work_pos:[22,0,0]}}` senden. Auf 22.000 und die Warnung „Status not confirmed — values not current“ warten. Nach Rückkehr des gültigen ESTOP ergibt das Loslassen `estop_reset`. In einer Kopie von `ws/statusValid.test.ts` ergab `shown(); const r = statusRun(); shown({vis_epoch:undefined}); shown()` die Gültigkeitsfolge wahr, falsch, wahr und am Ende weiter `statusRun() === r` (3).

## B3 · Stick während der Einstellungen

In der bestehenden Fixture `src/useGamepad.test.ts` den festen Parameter `gated: ref(false)` durch `gated: overlay` mit `const overlay = ref(false)` ersetzen. Die Fixture bildet ein Pad ohne Totmanntaste ab. Der erste neutrale Tick ist in `setup` enthalten.

```ts
const { sent, tick } = setup(0)
overlay.value = true
jogOpen.value = false
stick[0] = 1
tick()
tick()
jogOpen.value = true
tick()
overlay.value = false
tick()
expect(sent).toEqual([])
```

Rot mit `[{cmd:"jog_cont", axis:0, vel:10, lease:1}]`. Die Prüfung verwendet den echten Poll und die Lease der Fixture. Der Sender ist ein Mitschrieb, der Positionsbeleg beim Schließen positiv. Die vorhandene Probe ohne Dialog bleibt grün.

## B4 · Zoom und Lesbarkeit der Position

`settings_init` mit `keyboard.jogEnabled=true` und `viewer.layers.hud=false`. Fokus vom Bedienelement nehmen, X+ über ArrowRight. Chromium, `Emulation.setPageScaleFactor` über CDP. Am Layout und an den Positionselementen wurde für diesen Versuch nichts verändert.

| Faktor | Sichtbarer Ausschnitt ab (0, 0) | Rechteck des einzigen X-Felds | Beim Drücken und Loslassen |
|---|---|---|---|
| 1 | 1600 × 1000 | (781,5 / 743,5), 80 × 34 | `jog_cont`, `jog_lease_end` |
| 4 | 400 × 250 | unverändert, vollständig außerhalb | `jog_cont`, `jog_lease_end` |

In einem weiteren Lauf während des Haltens von 1 auf 4 wechseln. Beim Wechsel verzeichnete `renewals` drei Verlängerungen, 130 ms später vier, weitere 680 ms später elf. Bis zum Loslassen kam kein Ende.

Zwei isolierte DOM-Fehlerproben mit sichtbarer Karte und verborgenem Setup. Bei korrektem X-Wert nur den Text von `.hudAxis[data-pos-name="card:0"]` durch Y ersetzen, Attribute unverändert lassen. Separat den Namen wieder X setzen, den Wert der Karte auf 12 px Breite mit `overflow:hidden` und `min-width:1px` beschneiden. Gemessen wurden 70 px Inhalt. Beide Male sendete X+ wie die gesunde Kontrolle `jog_cont` und beim Loslassen `jog_lease_end`. Das sind eingespritzte Fehler. Der Zoomfall oben benötigt sie nicht.

## B5 · Kann der 200-ms-Takt eine lokale Löschung heilen?

Nur in dieser Gegenprobe beim Laden des temporären Builds über Playwright die Wirkung von `safetyTrip.value = null` unmittelbar vor dem Senden in `acknowledgeSafetyTrip` einfügen. Das simuliert genau den Fehler, den `e2e/feedback-channels.spec.ts:310–343` ausschließen will. Analog zum Test bei `quiet:true` einen Trip per `raw` mit ID `e2e0001-1` setzen, Acknowledge klicken. Keine weitere Statusnachricht vom Test aus senden. Derselbe Mutant, derselbe Browser, nur `cadence` variiert.

| Takt | Taste direkt nach Klick | Taste nach 550 ms | Banner nach 550 ms | Befehl |
|---|---|---|---|---|
| ein | fehlt | zurück | SAFETY TRIPPED | `safety_trip_ack` |
| aus | fehlt | fehlt | kein SAFETY TRIPPED | `safety_trip_ack` |

Der spätere Ablesezeitpunkt simuliert einen verzögerten Testprozess. Das belegt, dass die Prüfung mit laufendem Takt den Fehler verpassen **kann**. Es ist kein behaupteter grüner Lauf der vollständigen mutierten Spec. Im unveränderten Produkt blieb die Quittungsfunktion unangetastet.
