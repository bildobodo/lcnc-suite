# R799 · Startpaket Q795-1 · Gegenproben

24. Dezember 2026. `6404b5b4..6c82d4e007b009c1b43fd97de26bf0e40deb5f18`.
Geprüft in einer temporären Kopie mit Vitest, Chromium am Mock und
nachgebildetem HAL. Die Pad-Proben enden am Aufruf von `send`.
Keine Maschine, kein vollständiger Gate-Lauf.

## A · Stickruhe und verfügbare Achsen

In `lcnc-webui/src/useGamepad.test.ts` im Block „the pad's reading
changes under the hand“ für `rig` eine veränderliche Achsenliste
`const axes = ref(["X", "Y", "Z"])` anlegen, als
`axes: computed(() => axes.value)` übergeben und `axes` mit zurückgeben.
Die Einstellungen und der Totmann bleiben unverändert. Die Funktion
`jogAxisRefusal` gibt wie im Original immer `null` zurück.

| Eingabe nach Freigabe | Erwartung | Versand an `6c82d4e0` |
| --- | --- | --- |
| Y weiter gehalten, Liste von leer auf XYZ | still | `jog_cont`, Achse 1, −10 |
| XZ, zu gehaltenem Y kommt X dazu | still bis zur Ruhe des linken Sticks | `jog_cont`, Achse 0, +10 |
| XZ, erst Y loslassen, dann X | ein Jog | `jog_cont`, Achse 0, +10 |

Im ersten Fall ändert sich nach Öffnen von Jog nur die Achsenliste.
Das ist eine gezielte Reihenfolge am Composable. Wie oft sie im
Betrieb vorkommt, wurde nicht gemessen. Im zweiten Fall bleibt die
Maschine durchgehend auf XZ. Der Ausschlag auf Y gehört zur
Ruheprüfung des linken Sticks in `noteRest`.

```ts
  it.each(["XZ", "late axes", "rest first"] as const)("R799: %s", variant => {
    const r = rig({});
    r.axes.value = variant === "late axes" ? [] : ["X","Z"];
    r.can.value = { ...r.can.value, jog: false };
    stick[1] = 1; r.tick(2);
    r.can.value = { ...r.can.value, jog: true }; r.tick(2);
    if (variant === "late axes") r.axes.value = ["X","Y","Z"];
    else {
      if (variant === "rest first") { stick[1] = 0; r.tick(); }
      stick[0] = 1;
    }
    r.tick(2);
    const got = r.cmds(); r.end();
    expect(got).toEqual(variant === "rest first" ? ["jog_cont"] : []);
  });
```

## B · Inhaltlich gleiche Profile aus den Servereinstellungen

Im gleichen Block `updateServerCache` und `loadGamepadDefaults` aus
`./defaults` importieren. Der Vergleich `toEqual` bestätigt beide
Umordnungen. Beim Lesen über `mergeProfiles` bleibt die Reihenfolge
erhalten. Ausgewertet wird jeweils das Protokoll vor dem Testabbau.

| Zweite Lesung | Befehle am Kopf |
| --- | --- |
| Identische Kopie | `jog_cont` |
| Nur Reihenfolge unter `buttons` umgekehrt | `jog_cont`, `jog_lease_end` derselben Lease |
| Nur `lx` von `{index, sign}` auf `{sign, index}` | `jog_cont`, `jog_lease_end` derselben Lease |
| Tatsächliche Richtungsänderung | `jog_cont`, `jog_lease_end` derselben Lease |

```ts
  it.each(["same", "buttons", "binding", "changed"] as const)("R799: %s after load", variant => {
    const r = rig({});
    const load = (pr: GamepadDefaults["profiles"][string]) => {
      updateServerCache({ gamepad: { ...GAMEPAD_FALLBACK, jogEnabled: true, buttonsEnabled: true,
        mapping: { ...NONE }, profiles: { "test pad": pr } } });
      r.set(loadGamepadDefaults());
    };
    load(profile()); r.tick();
    stick[0] = 1; r.tick(2);
    const pr = profile();
    if (variant === "buttons") pr.buttons = Object.fromEntries(Object.entries(pr.buttons).reverse());
    if (variant === "binding") pr.sticks.lx = { sign: 1, index: 0 };
    if (variant === "changed") pr.sticks.lx = { index: 0, sign: -1 };
    if (variant !== "changed") expect(pr).toEqual(profile());
    load(pr); r.tick(3);
    const got = r.cmds(); r.end();
    expect(got).toEqual(variant === "changed" ? ["jog_cont", "jog_lease_end"] : ["jog_cont"]);
  });
```

## C · Kontrollen

- 82/82 vorhandene Fälle in `actionAdmission`, `useGamepad` und
  `gamepadProfile`. Darin sind die vier Wechsel aus R797 enthalten.
  Weitere 10/10 aus [R798 B–D](maschinentag.r798.codex-probes.md)
  mit `runLine: null` und Ersatz der Konfiguration wie in
  `App.vue:2279–2283`. Ein Vorversuch mit direkter Mutation
  `config.value.jogEnabled = false` im Aufbau blieb beim Wiedereinschalten
  rot. Die Identitätsprüfung in `useGamepad.ts:120` setzt den Austausch
  des Objekts voraus. Die App tauscht es aus.
- Mit A und B insgesamt **95/99** am Kopf. Nur in der Wegwerfkopie
  `owner.spent = false` in `driveStick` entfernt, die Freigabe in
  `noteRest` belassen und in `noteJogReading` die Vergleichszeichenkette
  über `stableJson` aus `./settingsSaveStatus` gebildet. Gleiche Tests
  **99/99**. Keine Änderung im Produktbaum.
- `run-hold.spec.ts` unter der gemeinsamen Sperre mit einem Worker,
  **5/5** in Chromium. Zwei neue Fälle, zwei bestehende zur Zeilenauswahl
  und eine Zusatzprobe. L3 wählen, Fokus lösen, Space zweimal herunter
  und einmal hoch, L4 wählen, auf MDI wechseln, Fokus lösen und Pad A
  drücken. Kein Start. In `td.msgText` genau je ein passender Hinweis
  zu L3 und L4, `Messages (0)`. Replay `1084602-1798102113818` mit
  **64 Frames, 0 Befunden**.
- **7/7** in `test_trip_basis.py::TheReaderBracketsItsLatchRead`,
  `test_sl_reader.py::TheReaderBracketsTheServoWitness` und
  `test_tool_guard.py::TestTheReadersPins`. Die drei Leser verwenden
  die atomar ersetzte Wertedatei der HAL-Nachbildung.
