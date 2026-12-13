# 3D-Labels auf einem Schild — Plan und Prüfung

Branch `feat/plate-labels` aus `origin/development` (`bb6259ae`), Worktree `~/lcnc-suite-plates`.
Merge nur nach `development`, nach Codex, Fable, Advisor und dem Merge-Gate. Ob dafür eine stehende
Merge-Freigabe gilt, klärt Claude mit dem Operator.

## Anfrage Claude · Plan v1 · 13. Dezember 2026

### Anlass und Entscheidungen des Operators

Operator-Notiz 20.11., Punkt 3, „Beschriftungen“. Daraus ergab sich am 06.12. der weiche Halo
(`docs/decisions.md` 2026-12-06). Am 12. und 13.12. hat der Operator gerenderte Vergleiche
angesehen (Seite „3D-Labels vorher nachher“). Er hat entschieden:

1. **Eine Größe.** Jede Beschriftung im 3D-Viewer ist 13 CSS-px hoch und steht in jedem Zoom gleich
   groß auf dem Bildschirm. Bisher galt das nur für die Pins und die Typ-Labels. „G54“, „program zero
   (machine)“, „Plane“ und die drei Maße waren in Weltgröße: in der Gesamtansicht ein Fleck, nah
   riesig.
2. **Maße im Typ-Label (Variante b).** Die drei Kanten-Labels „X: 120 mm“, „Y: …“, „Z: …“ fallen
   weg. Das Typ-Label heißt jetzt „Program bounds · 120 × 80 × 30 mm“. Grund: In der Gesamtansicht
   verknäuelten sich „G54“, „Program bounds“ und die Kanten-Labels.
3. **Schild statt Rand.** Am 13.12. hat der Operator verglichen: Rand 1 px, Rand 1,5 px und Schild.
   Sein Urteil: „die neue Schrift schwieriger lesbar, gerade mit dem grauen Maschinenmodell im
   Hintergrund“. Gewählt hat er das Schild. Im hellen Theme steht dunkle Schrift auf dem
   dunkelgrauen Modell, und der Rand trägt dann alles. Das gilt auch für den weichen 16-%-Halo von
   development.
4. **G54 oberhalb.** In der Draufsicht darf das Label nicht auf seinem Nullpunkt liegen.

Ehrlicher Vermerk zu den Bildern: Die Vergleichsbilder vom 12. und 13.12. kamen aus einem Prototyp
auf dem veralteten Stand `24f3bd3a`. Dort gab es weder den weichen Halo noch `labelRows` noch
`LABEL_RANK`. Mit diesen Mitteln gibt es auf development keine Überdeckung von G30 und Toolsetter.
Vor dem Bau rendere ich den echten development-Stand neben das Schild. Ändert der Operator danach
seine Wahl, ändert sich dieser Plan.

### Ausgangslage auf `bb6259ae`

- **Marker-Labels.** Das sind die Pins „tool setter“, „tool change (G30)“, „control point · G49“
  und die Typ-Labels „Machine bounds“, „Program bounds“. Sie bestehen aus `mkMarkerLabel` und
  `styleMarkerLabel`: `--fg` auf weichem `--bg`-Halo (16 % / 12 %), 13 px.
  - Reihenfolge: `LABEL_RANK`, gebaut bei 2 + Rang/10.
  - Pins: `labelRows`, nur die drei Pins.
  - Typ-Labels: 6 px rechts oben von ihrer Ecke.
- **Welt-Labels.** Sie entstehen in `mkTextLabel` mit einem 4-%-Rand in `#000000` (hartkodiert):
  - „G54“: Z-Blau, 0,28 × 60 mm, über der Z-Pfeilspitze.
  - Geist: Z-Blau, `fillOpacity` 0,6.
  - „Plane“: Farbe aus `planeView`; der Text nennt den Zustand („Plane · head moved“).
  - Die drei Maße: Achsfarben, 5 % der Box, aus `toolpathController` über `deps.makeLabel`.

### Bauplan

**L1 · Ein Label-Baustein.**
- `mkSceneLabel(text, kind)` ersetzt `mkTextLabel` und `mkMarkerLabel`.
- Text: Troika, `LABEL_FONT_URL`, `fontSize` = `POINT_MARKER.labelPx` (13), kein Rand
  (`outlineWidth` 0), Farbe `--fg`. Der Geist bekommt `--fg-muted`; `fillOpacity` fällt weg, denn
  gedämpfter Text ist eine Farbe.
- Das Schild ist ein Kind des Texts: ein `Mesh` aus einem abgerundeten Rechteck. So teilt es
  Billboard, px-Skalierung, Sichtbarkeit und `applyOnTop`-Traversal.
  - Farbe und Deckkraft wie `.overlay-card`: `--panel` zu 92 %. Das ist dasselbe Paar wie bei der
    HUD-Karte, deren `--fg` `contrast.spec` schon über dunkler Geometrie misst.
  - Ohne Rahmen, denn lesbar sein muss die Schrift, nicht die Kante.
- Maße in einem reinen Modul `viewer/labelPlate.ts`:
  - Feste Höhe `LABEL_PLATE_H` = 18 px, mittig zur Zeile. Die Höhe hängt also nicht vom
    Schriftmaß ab, und die Zeilenregel ist rein.
  - Seiten 4 px über die `blockBounds` hinaus.
  - Radius aus `--radius-sm`.
- Das Schild wird bei JEDEM `synccomplete` neu eingepasst. Das Programm-Label wechselt seinen Text,
  wenn ein Programm kommt. Das Einpassen ruft `requestRender()` auf, das zeichnet erzwungen.
- Neu gefärbt wird es in `refreshPalette` bei jedem Theme- und Paletten-Wechsel. Die Farben kommen
  aus `sceneForegroundFromTheme` bzw. einem `--panel`-Leser, nie aus einem eigenen.

**L2 · Reihenfolge.**
- Das Schild liegt `0,05` unter seinem Text, innerhalb des Rangschritts 0,1. Es zeichnet also nach
  dem Text des niedrigeren Rangs und vor dem eigenen.
- `LABEL_BASE` steigt von 2 auf 13, über jede Linie: Box 0/1, Pin-Linien 0/1, Bahn 10, Backplot 11,
  Grenzen-Overlay 12. Grund: Im Prototyp lief eine gestrichelte Box-Linie über ein Schild. Der
  Tiefentest bleibt, was das Modell verdeckt, bleibt verdeckt.
- Oben auf (`ON_TOP_ORDER.marker` + 20) bleibt alles wie bisher.
- Codex bitte prüfen: Ist 13 über allem, was in derselben Transparenzliste liegt?

**L3 · Bildschirmfeste Größe für G54, Geist und Plane.**
- Diese Labels werden je Frame wie die Typ-Labels skaliert: `worldPerPixel` geteilt durch die
  Weltskala des Elternteils.
- Sie stehen über dem auf dem Bildschirm HÖCHSTEN Punkt ihres Achsenkreuzes (Ursprung und drei
  Pfeilspitzen, projiziert), 6 px darüber, Anker unten.
  - In Iso und vorn ist das die Z-Spitze, wie heute.
  - In der Draufsicht ist es die Y-Spitze: nie auf dem Nullpunkt, nie auf einem Pfeil.
- Die Pose läuft in derselben Frame-Vorbereitung wie die Pins. So sieht die F16-Entscheidung
  (`renderBound.ts`) die Matrizen, die ein Zeichnen nutzt, und ein Status ohne sichtbare Bewegung
  zeichnet weiter nicht.

**L4 · Eine Platzierung für alle Labels.**
- `labelRows` nimmt alle Labels in `LABEL_RANK`-Ordnung: Typ-Labels, Geist, G54, Plane, die drei
  Pins. Jedes kommt mit seiner natürlichen Mitte auf dem Bildschirm und der Breite seines Schilds.
- Die Mitte ergibt sich je Art:
  - Pins: der Punkt plus Stiel, Abstand und halbe Höhe.
  - Typ-Labels: Ecke plus 6 px rechts oben plus halbe Größe.
  - Kreuze: wie in L3.
- Zeilen gehen auf dem Bildschirm nach oben. Die Höhen kommen vom Schild statt vom Text:
  - `LABEL_ROW_PX` = `LABEL_PLATE_H` + 3, statt 13 + 3; bei 16 hätten sich Schilde mit 18 px
    überdeckt.
  - `LABEL_HOLD_PX` = `LABEL_PLATE_H` + 1.
  - `LABEL_GAP_X_PX` = 4, zwischen den Schilden.
- Die Hysterese bleibt, wie R594 sie festgelegt hat.
- Grund: Im Prototyp lag das G54-Schild auf „Program bounds“. Bisher wurden nur die Pins platziert.

**L5 · Maße gefaltet.**
- `toolpathController` baut keine Kanten-Labels mehr. Weg fallen `makeLabel`, die Label-Gruppe und
  ihre Billboard-Einträge; `axisCss` bleibt, falls es sonst gebraucht wird.
- Neu ist `boundsText()`: `"120 × 80 × 30 mm"` aus derselben Box wie bisher, über `fmtUnit`
  (`format.ts`), mm auf 0 Stellen.
  - Zoll auf 2 Stellen, eine bewusste Änderung: bisher hieß es `toFixed(0)` auch in Zoll („5 in“).
- Die Endmarken der Box bleiben.
- Das Programm-Typ-Label setzt seinen Text, wenn sich die Maße ändern, nicht in jedem Frame.

**L6 · Plane-Label.**
- Text `--fg` auf dem Schild. Der Zustand steht im Text („Plane · head moved“, `planeView`) und in
  Fläche, Kante und Pfeil der Ebene, wie bisher.
- Die Textfarbe war eine Linienfarbe (`planeStale` usw.) und hielt auf dem Schild keine 4,5 : 1
  sicher. Das ist eine bewusste Änderung; sie wird in `decisions.md` genannt.

**L7 · Entfernt.**
- `MARKER_LABEL_HALO`, `MARKER_LABEL_HALO_BLUR`, `styleMarkerLabel`.
- Der 4-%-Rand in `#000000`.
- Die Achsfarben der Welt-Labels (`AXIS_HEX.z` als Textfarbe).
- Die Prototyp-Schalter `setLabelStyle` und `setDimsFolded` kommen nicht mit.

### Wächter

- **Unit `labelPlate.test.ts`:** das Rechteck aus `blockBounds`, die feste Höhe und die Seiten. Ein
  leerer Text ergibt kein Schild.
- **Unit `toolsetterMarker.test.ts`:**
  - Die neuen Zeilenkonstanten.
  - Die seeded Jitter-Eigenschaft mit gemischten Arten. Je Paar gilt: nebeneinander mindestens
    `LABEL_HOLD_PX`.
  - Typ-Labels und Kreuze in der Platzierung, mit einem Fall, der heute rot ist: G54 auf „Program
    bounds“.
- **Unit `toolpathController.test.ts`:**
  - Keine `makeLabel`-Aufrufe mehr.
  - `boundsText()` in mm und Zoll.
  - Nach dem Neuaufbau bleibt die Billboard-Liste so lang wie vorher.
- **`toolsetter.viewer.spec`:**
  - Statt „16 % / 12 %“ prüft er das gezeichnete Paar: Text `--fg`, Schild `--panel`, 0,92, kein
    Rand.
  - In vier Themes und unter einer Custom-Weiß-Grenze.
  - Der ±0,001-mm-Jitter bleibt ein Bild.
- **`scenes.viewer.spec`:**
  - Die Typ-Labels „oben auf“: Das Schild folgt dem Layer.
  - Der Programm-Text trägt die Maße.
  - Keine Kanten-Labels mehr.
- **Neu, Viewer-Spec:**
  - Jedes Label ist in Zoom 1 und 4 `LABEL_PLATE_H` ± 1 px hoch, G54, Geist und Plane eingeschlossen.
  - In der Draufsicht enthält kein Label den Bildschirmpunkt seines Nullpunkts.
  - In der Gesamtansicht und der Draufsicht überdecken sich keine zwei Schilde. Diag:
    `getLabelBoxes()` gibt je Label sein Bildschirmrechteck zurück.
- **`contrast.spec`:**
  - `--fg` und `--fg-muted` auf 92 % `--panel` über Schwarz, Weiß und dem Modellgrau, in jedem
    Theme. Die HUD-Karte deckt `--fg` ab; das Schild nimmt dieselbe Rechnung für beide.
- **Rot belegt:** Jeder neue Wächter ist an `bb6259ae` rot oder an einer genannten Mutante rot.
- **Bilder für den Operator:**
  - Licht, HC-Licht und Dunkel, bei Gerätepixelverhältnis 1 und 2.
  - Development (weicher Halo) gegen das Schild.
  - Der 06.12.-Entscheid hing an Verhältnis 2. Der Operator nimmt mit seinem Blick auf dem Mac und
    der Maschine ab.

### Doku

- **`docs/decisions.md`:** Ein neuer Eintrag 2026-12-13. Der Halo-Teil von 2026-12-06 wird als
  ersetzt markiert; Reihenfolge und Zeilen bleiben, erweitert.
- **`docs/architecture/ui-patterns.md`:** „3D labels“.
- **`CLAUDE.md`:** Die Kurzform „3D labels“.
- **`scripts/test_select/rules.py`:** eine Regel für `viewer/labelPlate.ts`.

### Nicht im Paket

- Die Farbe der Bounds-Boxen und der Pins.
- Die Schrift selbst (Inter).
- Die Kamera.
- Labels im HUD.
- Die Ebene der Maschine: ihre Fläche und ihr Raster.

### Bitte prüfen

1. **L2:** Hebt `LABEL_BASE` 13 etwas Ungewolltes über die Labels oder unter sie?
2. **L4:** Platzierung mit gemischten Arten. Reicht die natürliche Mitte je Art, oder braucht ein
   Typ-Label mit Anker links unten eine eigene Regel?
3. **L3 mit F16:** Ein neues je Frame posiertes Objekt und ein Schild-Mesh als Kind. Sieht
   `DrawnReference` beides richtig: Geometrietausch, Sichtbarkeit?
4. **L5:** Zoll auf 2 Stellen, mm auf 0, über `fmtUnit`. Passt das zur Genauigkeit der übrigen
   Längenanzeigen?
5. **Wächter und Doku:** Fehlt einer?
