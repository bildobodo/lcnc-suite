# R797 · Q795-1 · Gehaltener Pad-Knopf beim Profilwechsel

Plan v1, geprüft an `6404b5b41a5be5e7771a0b6589f7fe4a1817dee6`.
Lokale Vitest-Probe in einer temporären Kopie. Die beiden vorhandenen
Dateien `actionAdmission.test.ts` und `useGamepad.test.ts` waren mit
33/33 Tests grün. Für die Gegenprobe lief das unveränderte
`useGamepad` mit dem Standardpad und dem einzelnen steuerbaren
Animationsbild aus `actionAdmission.test.ts:7–29`.

## Grenze der Probe

Die geplante Prüfung gibt es noch nicht. Im Test ersetzte ein
`vi.spyOn` auf `actionAdmission.startAdmitted` deren Entscheidung
gemäß v1. Bei geschlossenem `run` oder einem Grund aus dem echten
`startRefusal(ctx)` lehnt sie still ab. Sonst protokolliert sie bei
`ctx.runLine != null` einmal „blocked L3“ und lehnt ab. Ohne Auswahl
lässt sie den Aufruf durch. `requestStart` protokolliert „start“.

Die Probe benutzt `invalidateServerSettings`, `updateServerCache`,
`settingsVersion`, `loadMachineDefaults` und `loadGamepadDefaults`
aus dem Produkt. Vue-Refs und Watcher bilden das erneute Lesen aus
`App.vue:2276–2280`, die Abwahl bei ausgeschalteter Funktion
(`GcodePanel.vue:901–906`) und die synchrone Meldung der Zeile aus
v1 nach. Der Test endet am Aufruf von `requestStart`. Kein montierter
Browser, kein WebSocket-Versand, kein Maschinenlauf.

## Ablauf

1. `run=true`, `resume=false`, `/nc/part.ngc` geladen, kein Editieren
   oder Nachladen. Run from line an, Hauptzeile 3 gewählt. Gamepad
   und Befehlstasten an, kein Settings-Dialog. Standardprofil,
   `btn_a=start`, `btn_rb=none`. Ein freies Bild nach `start()`.
2. `invalidateServerSettings()`, `nextTick()`, ein freies Bild.
   Bei `serverSettingsReady=false` die physische Taste 0 drücken und
   zwei Bilder abfragen. Genau eine Ablehnung für L3. **Taste 0 bleibt
   durchgängig gedrückt.** Alle anderen Tasten und Achsen bleiben in Ruhe.
3. Mit `updateServerCache(data, undefined, undefined, true)` das neue
   Bild einspielen, `nextTick()` und zwei Pad-Bilder. Beim Profilwechsel
   enthält `profiles[pad.id]` die Standardbelegung aller 16 Tasten mit
   vertauschten Indizes 0 und 5. Die neue Belegung ist `btn_a=none`,
   `btn_rb=start`. Genau eine Startbelegung je Stand, physisch stets
   Taste 0. Die Vergleichsfälle behalten das Standardprofil.
4. Bis hierhin muss es bei genau einer Ablehnung bleiben. Anschließend
   Taste 0 loslassen, ein Bild, ggf. L3 abwählen, Taste 0 erneut drücken.
   Der neue Druck erreicht in allen vier Fällen den Startweg einmal.

| Neues Bild bei gehaltener Taste 0 | Zeile danach | Aufzeichnungen bis vor das Loslassen | Ergebnis |
|---|---|---|---|
| Run from line aus, Pad unverändert | keine | blocked L3 | grün |
| Run from line aus, nur `btn_x` auf `none` | keine | blocked L3 | grün |
| Run from line aus, Profilwechsel | keine | blocked L3, **start** | rot |
| Run from line an, Profilwechsel | 3 | blocked L3, **blocked L3** | rot |

Ein zweiter Durchgang mit unveränderter Aktionstabelle und Start auf
A und RB lieferte dieselben Beobachtungen. Entscheidend ist die
Zuordnung der gehaltenen Taste zu einem anderen logischen Knopf.

## Ursache

`useGamepad.ts:370–374,478–489` vergleicht die aktuellen logischen
Tasten mit den vorherigen. Bei demselben Rohzustand ergibt
`resolveLogical` (`gamepadProfile.ts:168–186`) vorher A und danach RB.
RB war im alten Bild frei. Die so erkannte Flanke durchläuft die
Zulassung mit der inzwischen gültigen Zeilenauswahl. Das Warten auf
Ruhe in `useGamepad.ts:382–389,519–537` greift beim Einschalten des
Pads. Hier bleibt das Pad die ganze Zeit eingeschaltet.
