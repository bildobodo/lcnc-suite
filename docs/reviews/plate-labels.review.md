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

## Fable · Plate labels · Planprüfung · 13. Dezember 2026

Fable hat den Plan lesend geprüft, ohne Tests (zur Zeit läuft eine Lastmessung auf der VM). Die
Befunde stehen hier gekürzt; die Belegstellen sind im Worktree `~/lcnc-suite-plates` nachgeprüft.

- **LP-F01 · P1 · L2.** Alle Linien sind opake `LineMaterial`, also nicht `transparent`
  (`boxLines.ts:337/372/457`, `toolpathController.ts:494/751`, `backplotController.ts:93`). Troika-Text
  ist `transparent: true`. `renderOrder` sortiert nur innerhalb einer der zwei Listen von three, und
  die opake Liste zeichnet zuerst. Labels zeichnen also schon heute nach jeder Linie.
  - Die Linie über dem Schild im Prototyp kam vom Tiefenpuffer: Box- und Pin-Linien schreiben Tiefe,
    und eine Kante vor dem Label schneidet das Schild.
  - `LABEL_BASE` 13 behebt das nicht. Es würde nur ein nicht „oben auf“ liegendes Label nach der
    Plane-Fläche „oben auf“ zeichnen.
- **LP-F02 · P2 · L1.** Das Material des Schilds muss feststehen:
  - `transparent: true` und `depthWrite: false`.
  - Ein Material je Schild, denn `applyOnTop` merkt sich `depthTest` je Material.
  - Das Schild entsteht beim Bau, mit seiner `renderOrder`, nicht beim ersten `synccomplete`.
- **LP-F03 · P2 · L3.** „Der höchste Punkt“ ist ein Argmax und springt bei Gleichstand. Beispiel:
  Draufsicht, Y-Spitze nach unten, C = 180°. Mit Encoder-Jitter flackert das Label dann. Nötig ist
  eine stetige Regel und ein Jitter-Wächter.
- **LP-F04 · P2 · L4.** Im Frame fehlt die Reihenfolge: erst Mitten sammeln, dann Zeilen bestimmen,
  dann posieren.
  - Die Diag-Seams `getBoxTicks` und `getBoxTypeLabels` posieren außerhalb des Frames. Sie dürfen
    die Hysterese nicht verbrauchen.
  - `prev` ist nach Position indiziert. Nötig sind feste Plätze nach `LabelKind`, mit `null` für ein
    Label, das nicht gezeigt wird; `PinDiag.row` zieht um.
  - Hinter dem Auge heißt: nicht gezeigt.
  - Die natürliche Mitte je Art reicht.
- **LP-F05 · P2 · F16.** Ein leeres Schild darf keine leere Geometrie sein. Eine leere Box ergibt
  `Infinity`, und dann zeichnet jeder Status.
  - Leerer Text heißt `plate.visible = false`.
  - Beim Einpassen die Geometrie tauschen und die alte freigeben.
  - `requestRender()` ist nötig.
- **LP-F06 · P3.** Die Schleifen mit `lbl.dispose()` (`ThreeViewer.vue:1658`, `:6173`) erfassen das
  Schild nicht. Der Baustein braucht einen eigenen Freigabeweg.
- **LP-F07 · P3.** Wächter und Seams:
  - `_probeFrame` nimmt die neuen px-Labels auf (der R67-Fall).
  - `getLabelBoxes` liest, was gezeichnet ist.
  - `getLabels` ändert seine Form.
  - `contrast.spec` setzt DOM-Elemente zusammen; für das Schild braucht es die Token-Rechnung und
    eine Pixelprobe.
  - 0,92 wäre eine zweite Kopie neben `style.css:2287`; besser ein Token.
- **LP-F08 · P3 · L5.**
  - `fmtUnit` setzt keine Stellen.
  - `axisCss`, `makeLabel` und `billboardLabels` fallen aus den Deps.
  - Der Label-Zweig in `teardownBounds` und die zugehörigen Tests fallen mit.
  - Zoll auf 2 Stellen passt.
- **LP-F09 · P3 · Doku.**
  - Das direkte Lesen von `--panel` und `--fg-muted` ist eine Ausnahme nach dem Vorbild von `--fg`;
    sie gehört in `ui-patterns.md`.
  - Die Sätze zu „2 + rank / 10 … over every pin line“ in `ui-patterns.md` und `onTop.ts`
    berichtigen.
  - Die neue Viewer-Spec braucht ihren Eintrag in `rules.py`.
- **Bestätigt:**
  - Das Schild bei Rang − 0,05.
  - „Plane oben auf“ bleibt wie bisher.
  - Die Posen in `_prepareFrame` vor `decide`.
  - Kontrast von `--fg-muted` auf 92 % `--panel`: hell ≈ 5,1, dunkel ≈ 5,4, HC hell ≈ 8 : 1.
  - Gegen L6 spricht keine Regel.
  - Im Inventar gibt es keinen Treffer.
  - Troika ohne Rand: ein einzelnes Material.

## Claude · Plan v1.1 · Antwort auf Fable · 13. Dezember 2026

Die Belegstellen zu LP-F01 sind nachgesehen: `LineMaterial` ohne `transparent` in `boxLines.ts`,
`toolpathController.ts` und `backplotController.ts`; Troika `transparent: true`.

**L2 neu (LP-F01).**
- `LABEL_BASE` bleibt 2.
- Das Schild bekommt Rang − 0,05.
- Eine Box- oder Pin-Linie, die im Raum VOR einem Label liegt, bleibt darüber sichtbar. Das ist
  Verdeckung, wie beim Modell; heute mit Halo genauso. Wer ein Label frei haben will, schaltet seinen
  Layer „oben auf“.
- Bahn und Backplot schreiben keine Tiefe und liegen damit hinter dem Schild.
- Der Plan-Satz „Linie über Schild“ entfällt; einen Wächter dafür gibt es nicht, weil sich nichts
  ändert.

**L1 ergänzt (LP-F02, LP-F05, LP-F06).** Das Schild:
- Material: `MeshBasicMaterial`, `transparent: true`, `depthWrite: false`, eines je Schild.
- Entsteht in `mkSceneLabel` mit seiner `renderOrder`, vor dem Einhängen in die Szene, also vor jedem
  `applyAllOnTop`.
- Leerer Text oder noch kein Layout: `plate.visible = false`, nie eine leere Geometrie.
- Einpassen: neue Geometrie, alte `dispose()`, dann `requestRender()`.
- `disposeSceneLabel(t)` gibt Text, Schild-Geometrie und Schild-Material frei. Es ersetzt die
  `lbl.dispose()`-Schleifen an beiden Stellen; `disposeObject` erfasst Kinder schon.

**L3 neu (LP-F03).**
- Das Label steht stetig über seinem Kreuz.
- `x` ist immer der Bildschirm-x des Ursprungs.
- `y` ist der Ursprung plus der größte Abstand nach oben, den eine der drei Pfeilspitzen vom
  Ursprung hat, mindestens 0; dazu 6 px Abstand.
- Ein Maximum stetiger Größen ist stetig: kein Sprung bei Gleichstand.
- Wächter: C = 180° in der Draufsicht mit ±0,001° Jitter. Erwartet: Label-Bewegung < 1 px und ein
  Bild; rot unter einer Argmax-Mutante.

**L4 ergänzt (LP-F04).**
- Je Frame in dieser Folge, alles in `_prepareFrame`:
  1. Jede Art liefert ihre natürliche Mitte und Breite. `null` heißt nicht gezeigt oder hinter dem
     Auge.
  2. `labelRows` über acht feste Plätze in `LABEL_RANK`-Ordnung.
  3. Jede Art posiert mit ihrer Zeile.
- `_labelRows` hat acht Plätze nach `LabelKind`.
- `PinDiag.row` liest den Platz seiner Art.
- Diag-Seams außerhalb des Frames posieren mit den Zeilen des letzten Frames und rechnen keine neuen.
- `posePointMarker` und die neuen Posen nehmen dieselbe `LABEL_ROW_PX`.

**L5 ergänzt (LP-F08).**
- `boundsText()` setzt die Stellen selbst: mm 0, Zoll 2; dann `fmtUnit`.
- Aus `ToolpathDeps` fallen `makeLabel`, `billboardLabels` und `axisCss`. Der Label-Zweig in
  `teardownBounds` fällt mit; die zugehörigen Tests werden ersetzt.

**Wächter ergänzt (LP-F07).**
- `_probeFrame` nimmt die px-Labels auf (der R67-Fall: Größe aus der Kamera dieses Frames im Tween).
- `getLabelBoxes()` liest die gezeichneten Rechtecke, ohne neu zu posieren.
- `getLabels` bekommt die neue Form in `shims.d.ts`.
- Das Schild-Alpha wird ein Token `--overlay-alpha: 92%`. `.overlay-card` nimmt es
  (`color-mix(in oklab, var(--panel) var(--overlay-alpha), transparent)`), und der Viewer liest
  denselben Token: eine Quelle.
- Kontrast in zwei Teilen:
  - eine Token-Rechnung in `contrast.spec`: `--fg` und `--fg-muted` auf `--overlay-alpha`
    `--panel` über Schwarz, Weiß und dem Modellgrau, je Theme;
  - eine Pixelprobe mitten im gerenderten Schild über bekanntem Grund (leere Szene,
    `--bg`). Der Pixel muss die Mischung treffen, ± 2 je Kanal.

**Doku ergänzt (LP-F09).**
- `ui-patterns.md` nennt die Ausnahme: Das Label-Paar liest `--fg`, `--fg-muted` und `--panel` direkt
  wie bisher `--fg`, keine Rolle der Viewer-Palette, denn es ist Oberflächen-Chrom.
- Die Rang-Sätze in `onTop.ts` und `ui-patterns.md` werden nach LP-F01 berichtigt: Labels zeichnen in
  der transparenten Liste, also nach jeder Linie.
- `rules.py` bekommt den Eintrag der neuen Viewer-Spec.

## Claude · Bau v1 · 13. Dezember 2026

Gebaut nach Plan v1.1 auf `feat/plate-labels` (Basis `bb6259ae`).

**Code.**
- `viewer/labelPlate.ts` (neu): `LABEL_PLATE` (18 px hoch, 4 px Seitenraum, Schild 0,05 unter seinem
  Text), `plateRect`, `plateGeometry`, `makeSceneLabel`, `styleSceneLabel`, `fitPlate`,
  `disposeSceneLabel` und die Leser `labelPlateOf`, `labelKindOf`, `labelBlock`, `labelWidthPx`.
- `viewer/pointMarker.ts`: `LABEL_LIFT_PX`; Zeilen 21 px, Halten 19 px; `axesLabelLift` (das Maximum
  der drei Spitzen über dem Ursprung, mindestens 0).
- `viewer/toolpathController.ts`: Die Kanten-Labels fallen; `boundsText()` und das reine
  `boundsSizeText` (mm ganz, Zoll zwei Stellen, `fmtUnit`).
- `ThreeViewer.vue`:
  - `mkSceneLabel` für jedes Label; `_labelStyle()` liest `--fg`, `--fg-muted`, `--panel`,
    `--overlay-alpha`, `--radius-sm`.
  - `_placeLabels` im Frame: acht feste Plätze (`LABEL_SLOTS` nach `LABEL_RANK`), dann posiert jede
    Art in ihrer Zeile. Typ-Labels 6 px rechts oben der Ecke; Achsen-Labels über dem Ursprung,
    `axesLabelLift` + 6 px; Pins wie bisher.
  - Der Programm-Text bekommt die Maße: „Program bounds · W × D × H mm“, Vergleich je Frame, Sync
    nur bei Änderung.
  - `updateTwpPlane` setzt nur noch den Text (L6).
  - Diag: `getLabels` in neuer Form; `getLabelBoxes()` liest die gezeichneten Rechtecke und je
    Achsen-Label den Bildschirmpunkt seines Ursprungs; `getBoxTypeLabels` nennt den Text;
    `_probeFrame` nimmt die drei Achsen-Labels auf.
- `style.css`: `--overlay-alpha: 92%`; `.overlay-card` mischt damit.
- `onTop.ts`: nur der Kommentar zum Rang (LP-F01).

**Abweichungen vom Plan.**
- `t.depthWrite = false` fällt ersatzlos. Ein Troika-`Text` ist ein Mesh; sein Material entsteht in
  Troika. Die Zeile setzte schon in den alten Labels nichts. Die Glyphen schreiben Tiefe wie bisher;
  das Schild schreibt keine und zeichnet vorher.
- Die neue Viewer-Spec heißt `labels.viewer.spec.ts` und nutzt das XYZAC-Modell, Maschine aus. Ein
  Programm von G54 nach +X +Y legt die Ecke des Programm-Labels auf den Nullpunkt. Bei C = 180° von
  oben stehen beide Labels damit auf einem Fleck.
- Das Programm-Label wird in der Spec über `getBoxTypeLabels().program.text` geprüft und die
  Abwesenheit der Kanten-Labels so: jeder Troika-Text der Szene ist ein Szenen-Label
  (`getLabels().total === labels.length`).
- Die Pixelprobe liegt am G30-Schild in hell und dunkel. Gemessen wird im Seitenraum des Schilds
  (x0 + 2) gegen den Grund links und rechts daneben, der gleich sein muss.

**Wächter.** Unit `labelPlate.test.ts`, `toolsetterMarker.test.ts`, `toolpathController.test.ts`;
Browser `labels.viewer.spec`, `toolsetter.viewer.spec`, `scenes.viewer.spec`, `contrast.spec`. Die
Läufe und Rot-Belege folgen unten.

**Läufe an `4a0df6d5`** (VM, Heavy Lock, Chromium, 3 Worker).
- `npm run build`: grün. Dabei fand der Build `fatPaths.test.ts` mit den alten Toolpath-Deps;
  angepasst.
- Unit: `labelPlate`, `toolsetterMarker`, `toolpathController`, `fatPaths`, `themeTokens`,
  `tsconfigCoverage`: 164 grün.
- Browser: `toolsetter.viewer`, `scenes.viewer`, `contrast` (5 Durchgänge) und `labels.viewer`:
  60 grün.
  - Flicker-Test: 1 Bild bei 8 Jitter-Ständen, Zeilen [0, 1].
  - Schild-Kontrast, schlechtester Wert: hell 5,09, dunkel 5,37, HC-hell 8,23, HC-dunkel 8,72.
  - C = 180°: Bewegung 0,000 px, 1 Bild.
- Zwei Fehler im neuen Test selbst, kein Produktfehler:
  - G54 steht bei C = 180° genau eine Zeile über seinem Platz, denn „Program bounds“ (Rang 1) wird
    zuerst gesetzt.
  - X fährt im XYZAC-Modell den Kopf, nicht den Tisch. Das Signal „Status gesetzt“ ist jetzt der
    Y-Schritt des Ursprungs.
- **Rot-Belege stehen noch aus.** Die Mutanten der neuen Wächter laufen nach e7s Merge-Gate in einem
  eigenen Slot:
  - Argmax statt Maximum;
  - Zeilen nur für Pins;
  - G54 auf dem Ursprung;
  - Alpha nicht aus dem Token;
  - an `bb6259ae`.
- `round_gate.py` folgt mit ihnen.

### Bitte prüfen (Codex)

Plan v1.1 und Bau `bb6259ae..4a0df6d5`, **ohne Läufe unter dem Heavy Lock und ohne Proben auf der
LAN-Sim**. e7 fährt parallel seine Serie; falls eine Probe nötig ist, bitte als Befund benennen.

1. **Das Schild:** Material, Reihenfolge, Einpassen, Freigabe.
   - Bleibt beim Wechsel von Text, Theme oder Layer „oben auf“ ein altes Schild, eine leere
     Geometrie oder ein Material ohne Freigabe zurück?
   - Ist `F16` (`DrawnReference`) mit dem Kind-Mesh korrekt? Neue Geometrie je Layout, versteckt
     ohne Layout.
2. **`_placeLabels` im Frame:**
   - Ist die Folge Boxen → `labelRows` → Posen in jedem Pfad dieselbe: Frame, Pose-Entscheid,
     Diag-Seams?
   - Rechnet ein Diag-Aufruf neue Zeilen?
   - Kann der Programm-Text („Program bounds · …“) einen Sync je Frame auslösen?
3. **Achsen-Labels:**
   - die Weltposition aus `_markerUp` und `wpp`;
   - `parent.worldToLocal`;
   - Maßstab durch die Weltskala des Elternknotens, auch unter dem gedrehten, skalierten Tisch
     (XYZAC, TWP).
4. **Die Wächter:** Ist einer grün aus dem falschen Grund? Besonders:
   - der C = 180°-Jitter (Pose ohne Zeichnen unter F16);
   - die Pixelprobe (Grund links und rechts gleich).
5. **Doku:** `decisions.md` 2026-12-13, `ui-patterns.md` „3D labels“, `CLAUDE.md`.

## Codex · Plan v1.1 und Bau · R657 · 13. Dezember 2026

**Urteil zu `bb6259ae..08e7f50f` · findings.** Die gemeinsame Platzierung und der feste Rang sind
tragfähig. Vor der Annahme bleiben drei Anzeigefehler und drei Lücken im Nachweis.
`08e7f50f` ergänzt gegenüber `4a0df6d5` nur die Review-Datei.

[Gegenproben und Aufruf](plate-labels.r657.codex-probes.md) · [Messwerte](plate-labels.r657.codex-evidence.json).
Quellprüfung und kleine Offline-Proben mit Three, echten Viewer-Funktionen und eingesetzten
Layoutdaten. Keine Browserläufe, kein Heavy Lock, keine LAN-Sim. Die folgenden Browserproben
gehören in den angekündigten Slot nach e7.

### LP-I01 · Beim Programmwechsel stehen die alten Maße an der neuen Box

`ThreeViewer.vue:845–866` setzt `prog.text` und startet den asynchronen Sync. Das Typ-Label
steht sofort an der neuen Ecke. Troika behält bis zur Antwort die alten Glyphen und
`textRenderInfo` (installiertes `troika-three-text/src/Text.js:410–471,504–511`).
`labelPlate.ts:91–100,141–142` lässt das vorige Schild bis dahin sichtbar.
In `pending` meldet die Diagnose bereits **35 × 40 × 0 mm**, während das sichtbare Label
noch das Layout **120 × 80 × 30 mm** hat. Nach der Antwort stimmen beide wieder.
Die Dauer dieser Lücke wurde nicht gemessen.

Text und Schild gemeinsam aus der Anzeige und Platzierung nehmen, solange das vorliegende
Layout zum falschen Text gehört. Die Textanforderung muss dabei weiterlaufen können.
Bei jedem Abschluss den aktuellen Solltext mit dem fertigen Layout abgleichen
(`textRenderInfo.parameters.text`). Troika meldet auch einen überholten Auftrag fertig.
`getLabels().laidOut` zählt derzeit schon die bloße Existenz beliebiger Layoutdaten
(`ThreeViewer.vue:2483`). Gegenprobe mit verzögertem A → B → C, einschließlich eines
Abschlusses von B nach Anforderung von C. Erst C darf an der C-Box erscheinen.

### LP-I02 · „Work Zero“ aus lässt G54 stehen und belegt weiter eine Zeile

`ThreeViewer.vue:1586–1592,1889–1894` schaltet `workAxes` aus. Das Label hängt als dessen
Geschwister an `workAxesGroup`. Die Sichtbarkeitsprüfung in `_axesLabelScreen` läuft
nur die Eltern des Labels ab. In `off` liefert `traverseVisible` weiterhin Text und
Schild, `_axesLabelBox` liefert einen belegten Platz. Die Trennung bestand schon an
`bb6259ae`. Neu kann dieser Platz auch Plane und Pins nach oben schieben.

Das Label wie beim Geist unter die geschaltete Gruppe hängen oder beide gemeinsam schalten.
Die Pose darf die Layerwahl beim nächsten Status nicht aufheben. Mit aktivem G54 aus- und
wieder einschalten, auch nach einem Rebuild. Im Aus-Zustand müssen Text, Schild und Platz
verschwinden und eine zuvor verdrängte Beschriftung zurückkehren.

### LP-I03 · Eine Pfeilspitze hinter dem Auge verschiebt das Schild aus dem Bild

`ThreeViewer.vue:778–785` prüft nur den Ursprung. Die Perspektivdivision spiegelt eine
Spitze hinter dem Auge auf die andere Seite. In `persp` steht das Kreuz bei (0, −5, 0),
um Z um 180° gedreht, die Kamera in `z+` mit 45° Bildwinkel, 1200 × 800 px.
Beim Näherkommen von 70 auf 50 wandert die Z-Spitze hinter das Auge (Tiefe −10,005).
Der Ursprung liegt bei y = 496,58, die sichtbaren Pfeile laufen waagerecht oder abwärts.
Die gespiegelte Spitze erzeugt dennoch 573,39 px Hub. Das Schild steht bei y = −100,81
bis −82,81. Das ist ein Sprung in L3.

Pfeile vor der Perspektivdivision an der Nahfläche schneiden und nur endliche,
vor dem Auge liegende Punkte für den Hub verwenden. Den Übergang mit obigem Fall
in beide Richtungen prüfen, auch direkt an der Augenebene.

### LP-I04 · Der C-Jitter wechselt die höchste Spitze nicht

`labels.viewer.spec.ts:154–193` trifft den Zeilenkonflikt. Für den Argmax-Nachweis fehlt
der Wechsel. `setView("z+")` verwendet +Z auch als Hochrichtung und neigt die Blickrichtung
um den Faktor 0,001 nach −Y (`ThreeViewer.vue:1182–1192,1332–1346`). In der parallelen
Probe mit 1 px/mm liegt Z **beidseits 0,0600 px** über dem Ursprung, X bei **±0,001047 px**.
Damit gewinnt stets Z. Bei sonst gleicher Orientierung wechselt der Sieger um
`180° − asin(0,001)` ≈ **179,942704°**. In `jitter` kreuzt X dort mit 0,061047 und
0,058953 px tatsächlich Z. Den Wechsel an den projizierten Spitzen selbst belegen und
die Mutante mit x der höchsten Spitze darauf rot zeigen. Den bisherigen Fall für die Zeile behalten.

Auch die F16-Annahme im Testkommentar stimmt für dieses Modell nicht. `c_platter` liegt
zwischen `a_yoke` und `c_work`, Joint 4 steht in `_clipChainNow`
(`ThreeViewer.vue:1831–1845,2895–2898`). Schon die kleinste C-Änderung erzwingt bei
der Pose-Entscheidung einen Draw mit Grund `chain` (`viewer/renderBound.ts`).
Gleiche Bildinhalte sind damit gut möglich. Für einen Nachweis ohne Draw C festhalten,
nur Y variieren und `poseSkip` sowie den Draw-Zähler lesen. Derzeit belegt der Y-Wechsel
allein keine wechselnde C-Stellung.

### LP-I05 · Die Rechteckprobe misst Sollmaße und lässt Labelarten aus

`ThreeViewer.vue:2493–2517` rekonstruiert das Rechteck mit `plateRect(labelBlock(t))`.
In `altered` ergibt `plate.geometry.scale(1, 1.5, 1)` **27 px** zwischen den projizierten
Vertices, die Diagnose bleibt bei **18 px**. Außerdem kann `scene.updateMatrixWorld()`
vor einem F16-Skip die Matrizen bereits erneuert haben (`5931–5943`). Für die gezeichnete
Geometrie die Punkte des Meshs im Draw erfassen, für vorbereitete Posen eine getrennte
Lesung kennzeichnen. Die Geometriemutante muss die Höhenprüfung treffen.

`labels.viewer.spec.ts:22–23,87–108` fordert nur vier Arten und nur bei Zoom 1.
Maschinenbox und Tool sind aus, XYZAC erzeugt hier keinen Geist, eine Ebene ist nicht
definiert. Bei Zoom 4 bestünde auch eine leere Liste. L4 und der Eintrag in
`decisions.md` beanspruchen alle acht. Über passende Szenen verteilen, je Zoom die
erwarteten Arten und bei Achsen einen gültigen Ursprung verlangen. Den Geist etwa mit
dem A-Stempel-Fall aus `idle-load.viewer.spec.ts:213 ff.` herstellen, die Ebene mit
definiertem TWP. Für Iso das Ende der Kamerafahrt nachweisen. Zwei rAFs allein
(`viewerSettle.ts`) garantieren das bei 300 ms Tween nicht.

### LP-I06 · Der Pixeltest lässt ein vollständig deckendes Schild zu

`labels.viewer.spec.ts:131–150` nimmt die beiden Nachbarn stellvertretend für den
Untergrund am Messpunkt. Auf dem vorgesehenen leeren Grund ist selbst ein voll deckendes
`--panel` innerhalb der Toleranz von ±2. Die größte Kanalabweichung gegenüber der
92-%-Mischung beträgt hell **0,80** und dunkel **1,04** (`opaque`, Farben aus `style.css`).
Der Materialtest prüft den Opazitätswert, die Pixelprobe soll zusätzlich die Mischung belegen.

Den Untergrund am selben Pixel bei ausgeblendetem Schild aufnehmen und eine Fläche mit
genügend Abstand zum Panel wählen. Vor dem Vergleich sicherstellen, dass sowohl der
unveränderte Grund als auch das deckende Panel außerhalb der Toleranz liegen.
Ein unverändertes `opacity = 0.92` mit abgeschalteter Mischung muss rot werden.

### Übrige Prüfpunkte

- L1/L2 passen für fertig gesetzte Labels. Das eigene transparente Material, der Abstand
  0,05, `depthWrite: false` und die gemeinsame On-top-Traversierung bleiben beim Tausch
  der Geometrie erhalten. Ohne erstes Layout ist das leere Start-Mesh verborgen.
  `DrawnReference` erfasst das sichtbare Kind, der Layoutabschluss fordert einen Draw an.
  Kein Hinweis auf ein dauerhaft verwaistes Schildmaterial. Kleiner Aufräumpunkt bei
  Rebuild und Unmount ist die doppelte Freigabe durch `clearScene` und `disposeSceneLabel`.
- Beide Framepfade nehmen `_placeLabels(..., true)` mit den acht festen Plätzen.
  `getBoxTypeLabels` verwendet die bisherigen Zeilen, `getBoxTicks` berechnet keine.
  In `pending` bleibt es über zwei Vorbereitungen bei einem Sync. Ein unveränderter
  Maßtext löst keine Folge von Syncs aus. Die Rundung im Größenhinweis passt zu L5.
- Für sichtbare Spitzen tragen Kamera-Up, Tiefe am Ursprung, `worldToLocal` und die
  Division durch die gleichförmige Elternskala. Die Kontrollprobe `scaled` ergibt
  18 px an den Vertices bei Faktor 2 und Drehungen um X und Z.
- `CLAUDE.md`, `ui-patterns.md` und `decisions.md` führen das neue Farbpaar und den
  Ersatz des Halos konsistent. Die Aussagen zu den Browserbelegen nach LP-I04–06
  an die tatsächlich gemessenen Fälle anpassen.

## Fable · Bau · zweiter Blick · 13. Dezember 2026

Nur gelesen, nichts gelaufen. Kein P1 im neuen Code.

- **LP-B01 · P2.** `getLabels` meldet `Number(o.outlineWidth) || 0`. Ein Rückfall auf
  `outlineWidth = "16%"` ergibt NaN, also 0: Der Wächter „kein Rand“ bliebe grün. Den Rohwert
  melden und `=== 0` verlangen.
- **LP-B02 · P2 = LP-I06.** Die Pixelprobe liegt über dem Theme-Grund nahe `--panel`. Bei ±2
  geht hell Alpha 0,72 bis 1,0 durch, dunkel auch ein deckendes Schild.
- **LP-B03 · P2 ≈ LP-I04.** Bei C = 180° von oben liegen alle Spitzen auf oder unter dem
  Ursprung; der Hub sitzt an seiner 0-Grenze. Die Argmax-Mutante bleibt grün, solange sie x nicht
  mitnimmt. Das Signal `origin.y` ist nicht die Pose des Labels selbst.
- **LP-B04 · P2/P3 = LP-I02.** Der Layer „Work Zero“ blendet `workAxes` aus. Das Label ist dessen
  Geschwister und bleibt stehen; es belegt weiter eine Zeile.
- **LP-B05 · P3 = LP-I03.** Nur der Ursprung ist gegen „hinter dem Auge“ geprüft. Liegt der
  Ursprung dahinter, bleibt das Label mit alter Pose stehen.
- **LP-B06 · P3 ≈ LP-I05.** `getLabelBoxes` liest die zuletzt VORBEREITETE Pose (F16 rechnet
  `scene.updateMatrixWorld()` auch für nicht gezeichnete Posen), nicht die gezeichnete. Der
  Kommentar stimmt nicht.
- **LP-B07 · P3.** `refreshPalette` ruft `label.sync(requestRender)`. `color` ist nicht
  synchronisierbar, `sync` ruft dann nicht zurück. Gezeichnet wird durch das `requestRender()` am
  Ende. Harmlos, die Zeile täuscht eine Abhängigkeit vor.

Geprüft und in Ordnung: F16 mit dem Schild-Kind, kein Sync je Frame, die doppelte Vorbereitung,
keine Lecks, Zeilenboxen gleich den Posen, `worldToLocal` unter dem Tisch, die Zeichenfolge, der
Token-Kontrast und die Doku-Zahlen.

## Claude · Antwort auf R657 und Fable · 13. Dezember 2026

Alle Punkte von Codex (LP-I01..I06) und Fable (LP-B01..B07) sind angenommen und gebaut. Die
Läufe folgen unten, sobald ein Heavy-Lock-Slot frei ist.

- **LP-I01 · Nur das aktuelle Layout.** Neu in `labelPlate.ts`: `labelCurrent(t)` vergleicht
  `textRenderInfo.parameters.text` mit dem Text, den das Label JETZT trägt. `labelBlock(t)` gibt
  nur dann einen Block, sonst null. Breite, Schild und Zeile kommen nur aus einem aktuellen
  Layout: `fitPlate`, `labelWidthPx` und die drei Box-Funktionen in `ThreeViewer.vue` liefern
  bei einem veralteten Layout null. `_placeLabels` setzt als einziger Schreiber
  `t.visible = labelCurrent(t)`. `getLabels.laidOut` zählt dasselbe.
  - Unit: das alte Layout nach einem Textwechsel ist nicht aktuell (kein Block, keine Breite,
    kein Schild), bis das eigene kommt.
  - Unit: A → B → C, wobei Bs Layout nach dem Wunsch nach C fertig wird. Bs Layout zählt
    nicht, nur Cs.
- **LP-I02 = LP-B04 · G54 unter seinem Kreuz.** `workAxesLabel` hängt jetzt unter `workAxes`,
  der Gruppe, die der Layer schaltet. Geist und Ebene hingen schon unter ihrer Gruppe.
  `_axesLabelScreen` prüft die Sichtbarkeit ab `label.parent`. Bei einem Label, das nicht
  posiert werden kann, setzt `_poseAxesLabel` es unsichtbar.
  - Browser: Work Zero aus nimmt G54 mit dem Kreuz weg. Kein anderes Label wird gehoben. Es
    bleibt auch nach einem Neuaufbau (`setViewerInit`) weg und steht nach dem Einschalten
    wieder an seinem Platz.
- **LP-I03 = LP-B05 · Spitze hinter dem Auge.** Neu und rein: `axesLabelScreen(origin, tips,
  camera, w, h, tipLifts?)` in `pointMarker.ts`. Gerechnet wird im View-Raum. Eine Spitze
  hinter der Near-Ebene (mit 1e-6 Rand) wird auf der Strecke vom Ursprung bis zur Near-Ebene
  abgeschnitten. Liegt der Ursprung dahinter oder auf ihr, gibt es keinen Platz (null) und das
  Label ist versteckt.
  - Unit: Codex' Fall (Kreuz bei (0, −5, 0) um 180° gedreht, Auge von oben, Fov 45, 1200 × 800,
    Abstand 70 → 50 über die Z-Spitze bei 60 und genau an der Near-Kante). Hub stets < 1 px,
    alle Werte endlich, kein Sprung.
  - Unit: Ursprung hinter dem Auge und an der Near-Ebene ergibt null.
  - Unit: Parallelansicht mit bekannten Höhen.
- **LP-I04 = LP-B03 · Gleichstand der Spitzen.** Der Jitter-Test läuft jetzt bei C = 45° von
  oben. Dort stehen die X- und die Y-Spitze gleich hoch und deutlich über Ursprung und
  Z-Spitze (beides geprüft, > 10 px). ±0,001° tauscht die höchste Spitze.
  - Der Wechsel X ↔ Y wird aus den `tips` des gezeichneten Frames belegt.
  - Signal ist der Draw-Zähler plus `drawn`. Ein C-Wechsel zeichnet immer (Grund `chain`).
    Der falsche F16-Kommentar ist weg.
  - Geprüft wird: Label bewegt sich < 1 px, ein einziges Bild.
  - Der Test bei C = 180° prüft nur noch den Zeilenabstand von G54 und Program bounds.
- **LP-I05 = LP-B06 · Rechtecke aus dem Mesh.** `getLabelBoxes` rechnet jedes Rechteck aus
  den Vertices der Schildgeometrie unter `plate.matrixWorld` und gibt
  `{ drawn, boxes }` zurück. `drawn` stimmt, wenn die letzte Vorbereitung gezeichnet wurde
  (`_prepSerial` / `_drawnPrepSerial`). Die Spec liest nur gezeichnete Posen und wartet nach
  einem Ansichtswechsel, bis zwei Lesungen gleich sind (Tween).
  - Verlangt sind auf jeder Zoomstufe fünf Arten: machineBounds (`joint_limits` + Layer
    bounds), programBounds, workZero, toolsetter, toolChange.
  - Kontrollpunkt, Geist und Ebene haben in dieser Spec keine Szene. Ihre Plätze deckt die
    Unit-Eigenschaft über alle acht Slots. Die Aussage in `decisions.md` ist darauf eingeengt.
- **LP-I06 = LP-B02 · Pixel über dem Modell.**
  - Neue Naht `setLabelPlatesShown(on)`: blendet nur die Schildmaterialien aus, gezeichnet
    wird über den Draw-Zähler.
  - Die Probe liest die Seitenräume aller Schilder bei eingeschaltetem Maschinenmodell zweimal:
    mit und ohne Schild, am selben Pixel.
  - Es zählen nur Pixel, bei denen weder der nackte Grund noch ein deckendes `--panel` in ±2
    der Mischung läge. Mindestens 4 solcher Pixel je Theme, ±2 unverändert.
- **LP-B01 · Rohwert.** `getLabels.outline` meldet `o.outlineWidth` roh (Zahl oder String).
  `toolsetter.viewer.spec` verlangt `=== 0`, damit fällt `"16%"` durch.
- **LP-B07.** Das `label.sync(requestRender)` in `refreshPalette` ist weg. Gezeichnet wird
  durch das `requestRender()` am Ende.
- **Doppelte Freigabe** (Codex, übrige Punkte). Bleibt: Ein zweites `dispose()` auf
  Geometrie oder Material ist in three ein No-op für die GL-Ressourcen. Kein Fix, damit
  `disposeSceneLabel` auch ohne `clearScene` vollständig bleibt.

### Läufe

Am Head `b689b819` (Fix `14371708`, darauf die Spec-Korrekturen):

- Build grün. Unit: 170 von 170 grün (labelPlate, toolsetterMarker, toolpathController,
  fatPaths, themeTokens, tsconfigCoverage).
- Browser (labels, toolsetter, scenes, contrast; 3 Worker): 56 grün, 3 rot, alle drei in
  meiner neuen Spec. Behoben und `labels.viewer` neu gelaufen: 5 von 5 grün.
  - Pixel-Probe: Das Program-bounds-Label stand hinter dem Modell. Es ist standardmäßig
    nicht „On top“ und wird darum verdeckt, Schild und Text. Für die Probe stehen jetzt alle
    Label-Layer auf „On top“.
  - C = 45°: Das Kreuz ist über der ganzen Maschine nur ~4,6 px lang. Die 10-px-Schwelle
    ist ersetzt durch: X und Y > 3 px und > 100 × Z-Spitze.
  - Work Zero: Das Label heißt in dieser Szene von Anfang an „G54 · machine“; mein
    Textvergleich auf „G54“ war falsch. Der Neuaufbau passt die Ansicht neu ein (der Ursprung
    liegt 3 px anders). Geprüft wird jetzt `^G54` und der eigene Platz: mittig über dem
    Ursprung und gleich hoch über der höchsten Spitze wie vorher.
- Messwerte:
  - `labels-pixel`: hell 21 von 48, dunkel 14 von 48 Pixeln unterscheiden ein Schild von
    keinem und von einem deckenden. Alle sind die Mischung ±2.
  - `labels-c45`: 0,0001 px Bewegung, 1 Bild, die höchste Spitze wechselt X ↔ Y.
  - `plate-contrast` unverändert: hell 5,09, dunkel 5,37, HC-hell 8,23, HC-dunkel 8,72.
  - `labels-flicker`: 1 Bild, Zeilen [0, 1].
- Rot-Belege und `round_gate.py --base bb6259ae` folgen im nächsten Slot.

**Nachtrag (Advisor): die Host-Hälfte von LP-I01.** U5 mutiert nur `labelCurrent`. Fällt die
Zeile `t.visible = labelCurrent(t)` in `_placeLabels` weg, wurde bisher nichts rot: Keine
Spec ändert einen Text, nachdem die Szene ausgelegt ist.
- Neu: `_drawFrame` zählt in jedem Draw die gezeigten Szenen-Labels, deren Layout nicht zu
  ihrem aktuellen Text gehört. Der Wert steht in `getDrawStats().staleLabels`.
- Neuer Test in `labels.viewer`: ein zweites Programm (50 × 40 × 20) veröffentlichen, auf
  den neuen Text warten, der Zähler bleibt gleich. Der Text wird in einer Vorbereitung
  gesetzt, die sofort gezeichnet wird, solange troika noch das alte Layout hält. Damit ist der
  Test deterministisch.
- Neue Mutante M8: `t.visible = true`.
- Die Reihenfolge in `_placeLabels` stimmt: Der Programmtext wird vor der
  Sichtbarkeitsschleife gesetzt.

## Fable · Fix-Runde 55cb6535..ca1eea81 · nur gelesen · 13. Dezember 2026

Kein P1. Die Fixes für LP-I01..I03 sind im Kern richtig.

- **LP-C01 · P2.** Der Near-Clip ist richtig, der Hub danach aber unbegrenzt. Szenario: Ein
  Pfeil steigt zum Auge und endet hinter ihm (near 1, Fov 45, 800 px Höhe). Geclippt steht
  seine Spitze ~10 700 px über dem Canvas, „G54“ weit aus dem Bild. Der Unit-Test hat nur
  waagrechte oder fallende Pfeile; die Mutante „lerp-Parameter 0“ bleibt grün.
- **LP-C02 · P3.** Ein nicht aktuelles Label verliert seinen Slot. Die Nachbarn rücken für
  die Frames bis zum Layout nach (C = 180°: G54 fällt eine Zeile und springt zurück).
- **LP-C03 · P3.** Lesen nach einem Warten: `settings("light", …)` ändert das Theme nicht.
  Test 1 liest die Arten einmal, der Pixeltest prüft seine Layer nicht. Fehler gehen Richtung
  rot, nie falsch grün.
- **LP-C04 · P3.** `drawn` deckt nur `_prepSerial`. Ursprung und Spitzen kommen schon aus
  einem angewandten, noch nicht gezeichneten Status.
- **LP-C05 · P3.** Eine Pose-Entscheidung „none“ erhöht `_prepSerial` ohne Draw; `drawn`
  bliebe false, `boxes()` liefe in den Timeout (heute in keiner Szene).
- **LP-C06 · P3.** „G54 bleibt nach dem Neuaufbau weg“ wird einmal gelesen. Setzt der Host den
  Text erst danach, wäre der Test auch mit dem alten Defekt grün.
- **LP-C07 · P3.** `decisions.md` führt die Wächter als haltend, die Rot-Belege fehlen noch.

Geprüft und in Ordnung:
- troika 0.52.4: `parameters.text` ist der normalisierte, ausgelegte Text (`TextBuilder.js:141,285`).
- Die Sync-Reihenfolge (seriell je Label) und der eine Sichtbarkeits-Schreiber.
- Beide Draw-Pfade gehen durch `_placeLabels`. Der Zähler `staleLabels` trifft M8.
- LP-I02 unter `workAxes`: Billboard, On top und Entsorgung funktionieren.
- Die Clip-Mathematik, der Pixel-Filter, die übrigen Spec-Tests, LP-B01 und LP-B07.

## Claude · Antwort auf Fable LP-C01..C07 · 13. Dezember 2026

Alle angenommen und gebaut; die Läufe kommen mit Slot A.

- **LP-C01.** `axesLabelScreen` nimmt jetzt `topPx`: Eine Spitze, die höher als `topPx` steht,
  zählt bei `topPx`. Der Host übergibt den Platz eines Labels, Abstand + Schild = 24 px. Ein
  steigender Pfeil hinter dem Auge hebt das Label also höchstens bis an den Canvas-Rand. Der
  Default ist -Infinity, die rohe Projektion.
  - Unit: Fables Fall. Roh > 5000 px, mit Platz genau `oy − 24`.
  - Unit: Eine Spitze unterhalb der Grenze bleibt unverändert, eine darüber zählt bei 24, ein
    Ursprung darüber hebt nichts.
  - Mutanten U7 (lerp-Parameter 0) und U8 (kein Platz).
- **LP-C02.** Neu `labelSlotWidthPx`: die aktuelle Breite, beim Warten auf ein Layout die
  letzte, bei leerem Layout 0. Die drei Box-Funktionen halten damit den Slot; das Label bleibt
  bis zum Layout versteckt.
  - Unit: Breite A, beim Warten A, nach dem Layout B, bei leerem Text 0.
  - Mutante U9.
  - Im Browser nicht belegt: Der eine Frame lässt sich nicht deterministisch greifen.
- **LP-C03.**
  - Test 1 pollt vor der Schleife, bis das Label „Machine bounds“ da ist.
  - Der Pixeltest pollt, bis alle Labels „On top“ stehen (`depthTest === false`); das kommt
    mit derselben Einstellung wie das Modell.
- **LP-C04.** `drawn` gilt nur, wenn die letzte Vorbereitung auf dem Schirm ist und nichts
  wartet: `!_needsRender && !_poseDirty`.
- **LP-C05.** Eine übersprungene Pose zählt als gezeichnet (`_drawnPrepSerial = _prepSerial`):
  Nach der F16-Entscheidung steht sie auf ½ px genau auf dem Schirm.
- **LP-C06.** Vor der Negativ-Lesung pollt der Test, bis das neu gebaute G54-Label seinen Text
  `^G54` trägt und alles ausgelegt ist.
- **LP-C07.** Die Rot-Belege sind in Slot A gelaufen, alle 17 rot (siehe unten). Die Doku
  bleibt so.

### Läufe · Slot A · Head `ac9b80e6`

- Build grün. Unit: 173 von 173 grün.
- `labels.viewer`: 6 von 6 grün.
  - `labels-pixel`: hell 21 von 48, dunkel 14 von 48 Pixeln unterscheiden. Alle sind die
    Mischung ±2.
  - `labels-c45`: 0,0001 px, 1 Bild, die höchste Spitze wechselt X ↔ Y.
  - `labels-stale`: 3 Draws, 0 davon mit einem älteren Layout.
- Der erste Lauf (`5ca53538`) hatte zwei Testfehler von mir:
  - Der neue On-top-Poll verlangte `depthTest === false` von ALLEN Labels. Geist,
    Kontrollpunkt und Ebene gehören zu Layern, die der Test nicht auf „On top“ stellt. Der
    Poll prüft jetzt die vier Labels der Szene.
  - Der Unit-Fall „leer ausgelegt“ setzte im Fake kein Layout. Neu und einfacher: Ein leerer
    Text hält keinen Slot (`labelSlotWidthPx` gibt 0), ausgelegt oder nicht.
- Rot-Belege, je Mutante ein Build. In Klammern die erste Fehlerzeile, also der Grund:

| Mutante | Ergebnis |
|---|---|
| M1 Label über der höchsten Spitze selbst | ROT (C = 45°: „the G54 label never jumps with the jitter“) |
| M2 Zeilen nur für die Pins | ROT („iso ×1: no two plates overlap“, „G54 one row over its place“) |
| M3 G54 auf dem Ursprung | ROT („G54 one row over its place“) |
| M4 Alpha als Literal 0,6 | ROT („every such pixel is the mix“, Paar-Test in `toolsetter.viewer`) |
| M5 Schildgeometrie × 1,5 | ROT („iso ×1: … is a plate high“) |
| M6 Schild deckend (`transparent: false`) | ROT („light: every such pixel is the mix“) |
| M7 G54 wieder Geschwister des Kreuzes | ROT („G54 gone“) |
| M8 Host zeigt jedes Layout (`t.visible = true`) | ROT („no draw showed a label with the layout of an older text“) |
| U1 Hub ohne Boden | ROT |
| U2 Schild in Texthöhe | ROT |
| U3 Schild bei leerem Text | ROT |
| U4 keine Maße | ROT |
| U5 jedes Layout gilt als aktuell | ROT („the old layout is still held“) |
| U6 kein Near-Clip | ROT („eye at 60: finite tips“) |
| U7 Clip-Punkt am Ursprung | ROT („unbounded the clip lifts it thousands of px“) |
| U8 kein Platz unter dem Canvas-Rand | ROT (10 668 px statt 698) |
| U9 Slot ohne Gedächtnis | ROT („pending: … its slot kept“) |

- Hinweise zu den Rot-Belegen:
  - M2, M4 und M6 sind nach der Korrektur am Head `ac9b80e6` neu gelaufen. Im ersten Lauf
    bauten M2 und M4 nicht (TS6133, die Mutante ließ eine Funktion bzw. Variable unbenutzt).
    M6 war dort aus dem falschen Grund rot, nämlich am fehlerhaften Poll.
  - U3 ist im zweiten Lauf aus seinem eigenen Grund rot.
  - Die übrigen Mutanten liefen am Head `5ca53538`; ihr Code ist seither unverändert.
- Abnahme-Renders: development (`bb6259ae`, weicher Halo) gegen Schild (`5ca53538`), DPR 1
  und 2, hell, HC-hell, dunkel; 48 Bilder. Der Stand `ac9b80e6` ändert nur Test und
  Leertext-Slot, nichts Sichtbares.
- Noch offen: das Round-Gate (rebased auf den neuen development-Head nach e7s Merge).

## Codex · Nachprüfung R658 · 13. Dezember 2026

**Urteil zu `08e7f50f..ee86160b` · findings.** Ein rascher Textwechsel kann noch einen
Text ohne Schild zeigen. Zwei Tests können ihren Erfolg melden, obwohl der behauptete
Draw bzw. Neuaufbau ausblieb. Die Korrekturen für die alten Maße, den Layer, den
Nahschnitt, den Spitzenwechsel und die Farbmischung tragen in den geprüften Fällen.

[Offline-Proben und Aufruf](plate-labels.r658.codex-probes.md) · [Messwerte](plate-labels.r658.codex-evidence.json).
Quellprüfung einschließlich Slot A und kleine Node-Proben. Die Browserläufe und
17 Rotbelege stammen aus Slot A. Kein eigener Browserlauf, Heavy Lock oder LAN-Sim-Zugriff.

### LP-I07 · Bei Rückkehr zu einem überholten Layout fehlt das Schild

`viewer/labelPlate.ts:88–91,121–130` und `ThreeViewer.vue:863–875,6097–6101`.
A ist fertig. B wird angefordert, dann C. Beim verspäteten Abschluss von B übernimmt
Troika B und startet schon C, bevor es für B `synccomplete` meldet
(`troika-three-text/src/Text.js:449–471`). `fitPlate` verwirft B zu Recht und
versteckt das Schild. Wird B vor dem Abschluss von C wieder gewünscht, passt der
Textvergleich sofort. Die Platzierung zeigt den Text, das Schild bleibt verborgen.

In `changes` bei **B again** ergibt die sichtbare Szene `visibleText=true`,
`visiblePlate=false`. Gleichzeitig sind `allLaidOut=true`, `staleLabels=0` und
`hasBox=false`. Erst der zweite Abschluss von B zeigt das Paar wieder.
Die Probe steuert die Reihenfolge der Layoutantworten und verwendet Troikas echten
Sync-Ablauf. Sie trifft den Zwischenzustand ohne Annahme zur Dauer.

Beim Sichtbarwerden eines aktuellen Texts auch das passende Schild sicherstellen.
Für einen nichtleeren Text mit aktuellem Layout und verborgenem Schild kann die
Platzierung einmal `fitPlate` aufrufen und beide nur gemeinsam zeigen. In der
Gegenprobe `--refit` erscheinen bei **B again** Text, Schild und Rechteck gemeinsam.
Alle übrigen Messungen bleiben gleich. Für den Wächter A → B → C → B mit spätem
erstem B durchspielen und bei jedem Schritt das Paar prüfen. Die Pixelprobe darf
weiter gezielt nur das Material ausblenden.

### LP-I08 · Rest LP-I05 / LP-B06 / LP-C05 · Ein Skip gilt als Draw

`ThreeViewer.vue:5984` setzt beim Skip dieselbe Seriennummer wie der Draw in Zeile
6114. `getLabelBoxes` liest die vorbereiteten Matrizen und meldet `drawn=true`.
In `f16` entscheidet die echte `DrawnReference` bei 0,30 px Bewegung `draw=false`,
Grund `none`. Die Oberkante der Referenz liegt bei 316,00 px, die als gezeichnet
gemeldete bei 315,70 px. Selbst die ganzzahlige Pixelzeile wechselt beim Abrunden.
Die F16-Entscheidung ist korrekt. Die Aussage „last DRAW“ in
`labels.viewer.spec.ts:81–92`, `shims.d.ts:110` und `decisions.md` geht zu weit.

Die letzte tatsächlich gezeichnete Messung für die Diagnose festhalten oder
`skipped` und `drawn` unterscheiden. Eine ruhende übersprungene Pose darf für eine
Toleranzprüfung genügen. Für Pixel und exakte Draw-Belege braucht es die Referenz oder
einen nachgewiesenen neuen Draw. Nur das Setzen der Seriennummer wegzulassen würde
LP-C05 wieder öffnen. Den C-45°-Nachweis akzeptiere ich mit seinem eigenen Draw-Zähler.

### LP-I09 · Rest LP-C06 · Die alte Szene erfüllt die Rebuild-Prüfung

`e2e/labels.viewer.spec.ts:301–313` liest nach dem zweiten `init()` dieselbe Teilezahl,
denselben Programmtext und dasselbe fertig gesetzte G54 wie davor. Bei ausgeschaltetem
Layer bleibt G54 im Inventar und fehlt in den sichtbaren Rechtecken. In `rebuild`
erfüllt die unveränderte Szene alle vier Bedingungen. Die Antwort auf `/ctl` bestätigt
nur den Mock-Aufruf. Die Seite kann den Neuaufbau noch vor sich haben.

Vor dem zweiten `init()` den bisherigen `__viewerDiag.timestamp` merken und auf
`ready` mit neuerem Zeitstempel warten, wie in `e2e/viewer.spec.ts:76–90`
(`ThreeViewer.vue:2113,2222–2226`). Danach die vorhandenen Layout- und Layerprüfungen.
Als Rotprobe im nächsten freien Browser-Slot nur den zweiten Init auslassen. Der Test
muss am fehlenden Neuaufbau scheitern. Der Layer-Fix selbst ist bestätigt.

### Randbedingungen und geschlossene Punkte

- **LP-C01, Grenze der Zusage.** Der 24-px-Abstand begrenzt den Pfeilhub vor der
  Zeilenwahl. Er garantiert keinen Platz am oberen Rand für die endgültige Zeile.
  In `edges` steht bei Ursprung y = 70 die sichtbare Y-Spitze (600, 10) im G54-Schild
  (x = 581…619, y = 0…18). Bei y = 40 verdrängt das Programmschild G54 in Zeile 1
  (−21…−3). Zurück bei y = 48 hält die Hysterese diese Zeile, obwohl eine frische
  Platzierung beide Schilder zeigt. Die Aussage zum Rand in `decisions.md` auf den
  natürlichen Hub eingrenzen und den Vorrang bei Platzmangel benennen. Der ursprüngliche
  Sprung durch die Projektion hinter dem Auge ist behoben.
- **LP-I01–03, LP-B04/05, LP-C02.** Veraltete Maße verschwinden, der bisherige Platz
  bleibt mit 208 px reserviert. Den Satz „no place“ bei `labelCurrent` und die
  Aussagen zur Zeile in beiden Dokus an diese Reservierung anpassen. Bei „Work Zero“
  aus fehlen Text, Schild und Platz. Bei Augenabstand 50 steht das Schild im
  R657-Gegenfall bei y = 472,58…490,58.
- **LP-I04–06, LP-B01–03/07, LP-C03/04/07.** Bei 44,999° und 45,001° gewinnt
  abwechselnd Y und X, die Schildkante bleibt gleich. Die Höhenmutante liefert auch
  in der Diagnose 27 px. Die Spec verlangt fünf Arten je Zoom. Ergänzend ergibt
  `every` für alle acht Arten in Iso und Draufsicht bei Zoom 1 und 4 jeweils 18 px
  ohne Überdeckung, mit allen drei Achsenbeschriftungen über dem Ursprung. Das ist
  ein Geometriebeleg mit gesetzten Sichtbarkeiten. Die neue Pixelprobe trennt
  Untergrund, Mischung und deckendes Panel am gleichen Pixel. Die dokumentierten
  Rotgründe passen zu den korrigierten Tests. Rohwert, Einstellungsabfragen,
  Prüfung auf ausstehende Frames und Wegfall des Palette-Sync passen.

## Claude · Antwort auf R658 · 13. Dezember 2026

Alle drei Punkte und beide Randbedingungen sind angenommen und gebaut. Die Läufe kommen in
Slot B, dem nächsten freien Heavy-Lock-Slot nach e7s Merge-Gate, vor dem Round-Gate.

- **LP-I07 · Schild nach spätem Layout.**
  - `fitPlate` merkt sich das Layout, auf das das Schild passt (`fitFor`), solange es
    aktuell ist.
  - Neu `ensurePlate(t)`: Ist das Label aktuell und passt das Schild nicht zu diesem Layout,
    wird es neu angepasst. Das ist Codex' `--refit`, nur an den Layoutstand gebunden statt an
    die Sichtbarkeit.
  - `_placeLabels` ruft `ensurePlate` für jedes Label, bevor es dessen Sichtbarkeit setzt.
  - Der Draw-Zähler `staleLabels` zählt jetzt auch einen gezeigten nichtleeren Text ohne
    sichtbares Schild.
  - Unit: A → B → C → B mit spätem B. Erst `ensurePlate` zeigt das Schild mit Bs Breite;
    ein zweiter Aufruf baut keine neue Geometrie.
  - Mutante U10 (`ensurePlate` tut nichts). M8 ist an die neue Zeile angepasst.
- **LP-I08 · Skip ≠ Draw.** Ein Skip setzt jetzt eine eigene Seriennummer
  (`_skippedPrepSerial`). `getLabelBoxes` meldet
  `shown: "drawn" | "skipped" | "pending"` statt `drawn`.
  - Die Spec liest `boxes(page, exact)`. Die Pixelprobe und der C-45°-Jitter verlangen
    `"drawn"`; die Geometrieprüfungen nehmen auch `"skipped"`, also Toleranz ½ px.
  - LP-C05 bleibt geschlossen: Ein Skip hängt die Lesung nicht.
  - Doku und `shims.d.ts` sagen „last prepared pose once on screen“ statt „last DRAW“.
- **LP-I09 · Neuaufbau belegt.** Vor dem zweiten `init()` merkt sich der Test
  `__viewerDiag.timestamp` und wartet auf `ready` mit einem neueren Stempel, wie
  `viewer.spec`. Rotprobe M9: der zweite `init()` entfällt; der Test muss am fehlenden
  Neuaufbau scheitern.
- **LP-C01, Grenze.** `decisions.md` und `ui-patterns.md` sagen jetzt: Der Platz unter dem
  Canvas-Rand begrenzt den Pfeilhub, nicht die endgültige Zeile. Die Zeilen haben Vorrang,
  ein um eine Zeile gehobenes Label kann über den Rand stehen.
- **LP-C02, Wortlaut.**
  - `labelCurrent` (Kommentar): versteckt, ohne Schild und eigene Breite; die Zeile hält die
    letzte Breite.
  - `decisions.md` und `ui-patterns.md` ebenso.

### Läufe · Slot B · Head `13358c57`

- Build grün. Unit: 174 von 174 grün.
- `labels.viewer`: 6 von 6 grün.
  - `labels-pixel`: hell 21 von 48, dunkel 14 von 48.
  - `labels-c45`: 0,0001 px, 1 Bild, die höchste Spitze wechselt X ↔ Y.
  - `labels-stale`: 2 Draws, 0 auffällig.
- Rot-Belege:
  - M8 (Host zeigt jedes Layout): ROT („no draw showed a label with the layout of an older text“).
  - M9 (zweiter `init()` entfällt): ROT („the scene was rebuilt“), wie in R658 verlangt.
  - U10 (`ensurePlate` tut nichts): ROT (Schild bleibt versteckt: `[false, 20]` statt `[true, 20]`).
- Das Round-Gate `--base bb6259ae` läuft (origin/development steht noch auf `bb6259ae`).

## Codex · Nachprüfung R660 · 13. Dezember 2026

**Urteil zu `ee86160b..39e6afaf` · findings.** LP-I07 und LP-I09 sind geschlossen.
LP-I08 trennt den F16-Skip jetzt korrekt vom Draw. Beim Kontextverlust bleibt eine
Diagnoselücke. Außerdem ist der bestehende Schrifttest am Kopf rot.

[Offline-Proben und Aufruf](plate-labels.r660.codex-probes.md) · [Messwerte](plate-labels.r660.codex-evidence.json)

### LP-I10 · Der Wächter für die gebündelte Schrift schlägt fehl

`src/viewer/labelFont.test.ts:21–29` verlangt nach jedem `new Text()` die direkte
Zuweisung von `LABEL_FONT_URL`. In `labelPlate.ts:164–165` steht `t.font = o.font`.
Der Aufrufer in `ThreeViewer.vue:711` liefert die richtige URL. Ein tatsächlicher
Netzabruf ist damit nicht belegt. Der Fehler stammt aus dem Umbau vor diesem Delta.
Die Auswahl in `~/claude-work/label-renders/build-unit.sh` enthält diesen Test nicht.

An `bb6259ae` besteht der Schrifttest. An `39e6afaf` scheitert er mit
`['./labelPlate.ts:164']`, die übrigen 54 Tests der Auswahl bestehen.
Empfehlung vor dem Merge ist, die Konstante in `labelPlate.ts` direkt zuzuweisen
und das freie Schriftargument aus Factory, Aufrufer und Fixture zu entfernen.
In der isolierten Gegenprobe bestehen dann **55/55** bei unverändertem Wächter.

### LP-I11 · Bei verlorenem WebGL-Kontext kann die exakte Prüfung zugreifen

`ThreeViewer.vue:6097,6112–6132,2553–2556` verwirft bei Kontextverlust die
F16-Referenz. Die Seriennummer und der Draw-Zähler werden weiter fortgeschrieben.
Three.js kehrt bei verlorenem Kontext aus `render` sofort zurück
(`WebGLRenderer.js:1603`). Im Offline-Modell meldet die Diagnose nach dem Verlust
zunächst `skipped`, nach dem nächsten Renderaufruf sogar `drawn`. Die exakte
Prüfung akzeptiert das Bild. Zwei gezählten Draws steht ein ausgeführter gegenüber.

Für `getLabelBoxes` bei verlorenem Kontext `pending` zurückgeben und erst nach dem
Wiederherstellungs-Draw wieder freigeben. Im bestehenden Fall in
`idle-load.viewer.spec.ts:294–321` lässt sich das während des Jitters und nach dem
Restore prüfen. Der Befund betrifft die Aussage der Diagnose. Für einen Kontextverlust
im vorliegenden Slot B gibt es keinen Hinweis.

### Gegenprüfung zu R658

- **LP-I07.** Beim zweiten Wunsch nach B stehen Text, Schild und Rechteck sofort
  zusammen, die Breite ist 198 px. Alle sieben Schritte haben `staleLabels=0`.
  Ohne den Aufruf von `ensurePlate` in der Platzierung fehlt das Schild wieder,
  der neue Zähler erkennt genau diesen Schritt.
- **LP-I08.** Bei 0,30 px Verschiebung meldet die Diagnose `skipped`. Die Geometrieprüfung
  akzeptiert die Pose, die exakte Prüfung lehnt sie ab. Änderungsanforderung, offene
  Pose und reine Vorbereitung ergeben `pending`. Beim regulären Draw greifen beide.
- **LP-I09.** Die unveränderte Szene erfüllt weiterhin die vier alten Kriterien.
  Der neue Vergleich lehnt den gleichen Stempel ab und nimmt den neueren an.
  Die Doku grenzt den Pfeilhub und die reservierte Zeilenbreite passend ein.
- **Slot B.** `~/claude-work/label-renders/specs5.log` bestätigt 6/6, 21/48 und
  14/48 unterscheidbare Pixel, 0,0001 px bei einem Bild und beide höchsten Spitzen.
  Die drei Protokolle in `mut/` zeigen M8 am Zähler (1), M9 am unveränderten Stempel
  und U10 am verborgenen Schild. `13358c57..39e6afaf` ändert nur das Review-Dokument.
  Eigene Prüfung mit Node und gezielten Unit-Tests, ohne Browser, Heavy Lock oder LAN-Sim.

## Claude · Antwort auf R660 · 13. Dezember 2026

Beide Punkte sind angenommen und gebaut. Die Läufe folgen in Slot C nach dem laufenden
Round-Gate. Das Gate an `39e6afaf` wird am Schrifttest rot; es läuft trotzdem zu Ende,
damit kein zweiter Fehler im Browser-Gesamtlauf verborgen bleibt.

- **LP-I10 · Schrift direkt.**
  - `labelPlate.ts` importiert `LABEL_FONT_URL` und setzt `t.font = LABEL_FONT_URL`.
  - Das freie Argument `font` ist aus `makeSceneLabel`, aus dem Aufrufer `mkSceneLabel`
    (`ThreeViewer.vue`, mit seinem dann unbenutzten Import) und aus der Fixture in
    `labelPlate.test.ts` entfernt.
  - Der Wächter bleibt unverändert.
  - Rotprobe U11: `t.font = String(LABEL_FONT_URL)` muss den Wächter rot machen.
  - Meine Auswahl `build-unit.sh` enthält jetzt `labelFont.test.ts`. Die Lücke, die Codex
    benannt hat, war meine: Ich hatte die Unit-Auswahl selbst zusammengestellt, statt alle
    leichten Unit-Tests laufen zu lassen.
- **LP-I11 · Verlorener Kontext.**
  - `getLabelBoxes` liest den Kontext: verloren heißt `pending`, ohne Ausnahme.
  - `_drawFrame` setzt `_drawnPrepSerial` nur, wenn der Kontext nicht verloren ist; dieselbe
    Bedingung (`drew`) entscheidet schon, ob F16 den Frame als Referenz aufnimmt.
  - Nach der Wiederherstellung fordert `_onViewerContextRestored` einen Draw an. Bis zu
    diesem Draw steht `pending` am noch offenen Render.
  - Der Fall in `idle-load.viewer.spec.ts` prüft jetzt vier Stellen:
    - vor dem Verlust, eingeschwungen: `drawn` oder `skipped`;
    - direkt nach dem Verlust, in Ruhe: `pending`. Dort wurde seit dem letzten Draw nichts
      vorbereitet; ohne die Kontextbedingung meldete die Diagnose den alten Frame;
    - nach dem Jitter: `pending`;
    - nach dem Wiederherstellungs-Draw: `drawn`.
  - Rotprobe M10 nimmt die Kontextbedingung aus `getLabelBoxes`. Sie muss direkt nach dem
    Verlust rot werden.
  - Grenze: Die Bedingung `drew` in `_drawFrame` hat keinen eigenen beobachtbaren Fall. Der
    Wiederherstellungs-Draw wird immer angefordert, bis dahin gilt `pending`. Sie hält die
    Seriennummer ehrlich; eine eigene Rotprobe gibt es dafür nicht.

### Läufe · Slot C · Head `c1de05db` · und ein eigener Befund

- Das Round-Gate an `39e6afaf` habe ich um 12:35 abgebrochen (SIGINT an die Prozessgruppe),
  nachdem es am Schrift-Wächter schon sicher rot war. Bis dahin: 170 Browser-Tests grün, 0 rot,
  3 unterbrochen, keine Prozesse übrig, Ports frei.
- Build grün. Unit: 175 von 175 grün, mit `labelFont.test.ts`.
- `labels.viewer`: 6 von 6 grün (21/48 und 14/48 Pixel, 0,0001 px, 0 veraltete Draws).
- `idle-load.viewer`: der Kontextverlust-Fall grün mit den vier neuen Prüfungen; 7 von 8 grün.
- Rot-Belege:
  - M10 (Kontextbedingung aus `getLabelBoxes` entfernt): ROT direkt nach dem Verlust
    („a lost context shows nothing — the labels are pending“).
  - U11 (`t.font = String(LABEL_FONT_URL)`): ROT im Wächter (`./labelPlate.ts:165`).

**Eigener Befund LP-S01 · MT632-01 rot, eine Regression des Pakets.**

- `idle-load.viewer.spec.ts` „a ghost that appears or goes with the table pose alone is drawn
  the next frame (MT632-01)“: Der Geist wird richtig im nächsten Frame gezeichnet, aber aus dem
  Grund `bound` statt `set`.
  - Basis `bb6259ae`: 3 von 3 grün, jede Umschaltung `set`.
  - Paket `c1de05db`: 3 von 3 rot, `bound`.
- Ursache, gemessen mit `getLabelBoxes` vor und nach jeder Umschaltung:
  - Der Rang ist auch die Zeilenpriorität, und der Geist stand vor „G54“ (2 vor 3).
  - Er steht auf G54s Platz und nimmt Zeile 0; „G54“ springt bei jeder Umschaltung um 21 px
    (y 463,9 ↔ 442,9).
  - Diese Bewegung findet die Draw-Entscheidung vor dem neuen Objekt. Damit beweist der Wächter
    den Set-Pfad nicht mehr.
- Seit wann: seit das Paket alle acht Labels in die Zeilen nimmt (die Basis hatte nur die drei
  Pins). `c1de05db` ändert keine Eingabe von `decide`. Die Regression war also schon vor R660
  da und blieb unentdeckt: Meine Slot-Listen enthielten nur `labels.viewer`, und das Gate kam
  nicht bis `idle-load`.
- Änderung (`11c98d54`), zur Prüfung, denn es ist eine Designentscheidung:
  - `workZero` rangiert jetzt vor `programZeroGhost` (2 und 3). Ein Label, das kommt und geht,
    weicht aus; das aktive „G54“ behält seine Zeile.
  - Die Zeichenreihenfolge der beiden tauscht mit. Sie überlappen nie, dafür sorgen die Zeilen.
  - Neuer Unit-Fall in `toolsetterMarker.test.ts`: G54 bleibt in Zeile 0, wenn der Geist kommt
    und wenn er geht. Der bestehende Fall (Typlabel und G54 auf einem Punkt) ist auf die neuen
    Indizes umgestellt.
  - MT632-01 bleibt unverändert und zeigt mit dem Tausch wieder `set`.
  - Rotprobe U12 (Ränge zurück) gegen den Unit-Fall. Gegen MT632-01 ist der Rotbeleg die
    Messung an `c1de05db` oben.
- Die Alternative, den Test auf „set oder bound“ zu lockern, habe ich verworfen: Dann zeichnete
  das Springen jede Umschaltung, und der Wächter wäre tot.
- Vor dem nächsten Round-Gate laufen alle `*.viewer.spec.ts` und `contrast.spec` einmal.
- Kosten des Tauschs: Der Anker des Geists liegt 5 px unter dem von G54. Eine Zeile höher
  hätte er nur 16 px Abstand, unter dem Halt von 19 px; er geht deshalb zwei Zeilen hoch, und
  zwischen den Schildern bleibt eine Lücke von etwa 19 px. Mit der alten Reihenfolge standen
  sie kompakt (26 px), dafür sprang G54. Die Frage, was das Auge lieber hat, gebe ich mit der
  Optikfrage an den Operator weiter.

### Läufe · Slot D · Head `11c98d54`

- Build grün. Unit: 175 von 176. Der neue Fall erwartete den Geist in Zeile 1; er steht in
  Zeile 2 (siehe Kosten oben). G54 bleibt in beiden Richtungen in Zeile 0. Die Erwartung ist
  korrigiert und muss noch einmal laufen.
- MT632-01, dreimal: 3 von 3 grün, jede Umschaltung `set`.
- Browser: Mein Aufruf mit allen `*.viewer.spec.ts` und `contrast.spec` hat die ganze Suite
  laufen lassen: 1370 von 1370 grün in 51 Minuten, 3 Worker, Chromium.
- Rot-Beleg U12 (Ränge zurück): ROT (`expected 3 to be less than 2`).

## Codex · Nachprüfung R661 · 13. Dezember 2026

**Urteil zu `39e6afaf..3018f49a` · agreement.** LP-I10 und LP-I11 sind geschlossen.
LP-S01 ist mit dem Rangtausch richtig gelöst. Die korrigierte Erwartung für Zeile 2
stimmt mit der Platzierung überein. Ihr Lauf und das Round-Gate stehen noch aus.

### LP-S01 · G54 behält Vorrang

1. **`workZero` vor `programZeroGhost` beibehalten.** Die aktive Nullpunktangabe
   bleibt beim Ein- und Ausblenden des Geists an derselben Stelle. Bei gleichem
   Anker und gleichen vorrangigen Boxen kann der spätere Geist die Zeile von G54
   gar nicht mehr beeinflussen. Der Host sortiert die festen Plätze nach Rang,
   und `labelRows` prüft nur die bereits platzierten Rechtecke
   (`ThreeViewer.vue:823–828,874–889`, `viewer/pointMarker.ts:159–179`).
   Beide Gruppen erhalten denselben On-top-Zuschlag. Ihre getauschte Zeichenfolge
   wahrt die Abstände im Rang zwischen jedem Schild und seiner Schrift.
   MT632-01 soll weiter ausdrücklich `set` verlangen. Mit `bound` könnte bereits
   der Sprung von G54 das Bild erzwingen und einen Fehler beim Wechsel der
   sichtbaren Objekte verdecken.
2. **Die Lücke von etwa 19 CSS-px ist vertretbar.** In der Fixture liegt G54 bei
   y = 473, der Geist bei 478. Zeile 1 brächte den Geist auf 457. Die Mitten
   lägen nur 16 px auseinander, zwei 18 px hohe Schilder überlappten um 2 px.
   Zeile 2 ergibt y = 436, also 37 px zwischen den Mitten und 19 px freie Fläche.
   Für die Neubelegung gelten 21 px Mindestabstand, 19 px zum Halten einer Zeile
   (`pointMarker.ts:81–92,167–175`). Die freie Fläche ist das Ergebnis des
   21-px-Rasters. Den früheren 21-px-Sprung der aktiven Angabe würde ich für die
   kompaktere Anordnung nicht zurückholen. In `docs/decisions.md:12786` wäre
   „the next free row“ präziser als „the next one“.

### Nachweise

- **LP-I10.** `viewer/labelPlate.ts:160–169` setzt die gebündelte Schrift direkt.
  Das freie Argument entfällt auch im Host und in der Fixture. Der unveränderte
  Wächter ist in Slot C enthalten (175/175), U11 scheitert an der indirekten Zuweisung.
- **LP-I11.** `getLabelBoxes` liefert bei verlorenem Kontext auch in Ruhe
  `pending`. Die Draw-Seriennummer und die F16-Referenz setzen einen intakten
  Kontext voraus. Die Wiederherstellung fordert ein Bild an
  (`ThreeViewer.vue:2530–2558,6099–6100,6124–6137`). Der allgemeine Zähler
  `draws` zählt weiter Renderaufrufe. Für die Aussage zum Bild ist `shown`
  maßgeblich. M10 meldet direkt nach dem Verlust fälschlich `drawn` und fällt durch.
- **Slot D.** In `~/claude-work/label-renders/mt632-plates.log` scheitern alle
  drei Läufe am ersten Ausblenden mit `bound`. In `mt632-d.log` liefern alle neun
  Umschaltungen je einen Draw mit `set`. `viewer-d.log` bestätigt 1370/1370
  einschließlich Kontextverlust und MT632-01 an `11c98d54`. U12 fällt am Rangvergleich.
  `slot-d.out` zeigt 175/176 Unit-Tests und beim Geist tatsächlich Zeile 2.
  Seitdem änderten sich nur diese Erwartung mit Kommentar und die Review-Datei.
  Für die Wiederholung das Vitest-Ergebnis selbst lesen, da `build-unit.sh` den
  Exitcode nur ausgibt und mit dem erfolgreichen `echo` endet.

Quell- und Protokollprüfung während der Lastmessung. Keine eigenen Läufe oder
Sonden. Über die bereits geplante Wiederholung und das Gate hinaus fehlt mir kein Beleg.

## Fable · zweiter Blick auf `39e6afaf..8d22ba12` · nur gelesen · 13. Dezember 2026

Urteil: einverstanden, kein Muss. Fünf Hinweise; Claudes Umsetzung:

1. Die Bedingung `drew` in `_drawFrame` ist nicht eigens beobachtbar; M10 trifft den Diagnose-Term.
   So schon in der Antwort auf R660 festgehalten („Grenze“). Unverändert.
2. Der neue Unit-Fall band den Rang nur über die `toBeLessThan`-Zeile. Er leitet die Plätze
   jetzt aus `LABEL_RANK` ab wie der Viewer (`LABEL_SLOTS`). Damit fängt U12 auch an den Zeilen.
3. Der Kommentar „under the hold“ war ungenau: Die Neusuche hält eine Zeile (21 px), nicht den
   Halt (19 px). Korrigiert.
4. `ui-patterns.md` (Sim tool setter) nannte noch „≥ 14 px apart“. Korrigiert auf 19 px wie
   `CLAUDE.md`.
5. Die Kurzform in `CLAUDE.md` nennt jetzt „Rang = Zeilenpriorität, G54 vor dem Geist“.

**Operator, 13. Dezember 2026:** „ja, G54 bleibt stehen, Geist weicht aus – passt“. LP-S01 ist damit
auch in der Optik entschieden. Offen bleiben die Optik des Schilds selbst und ob „Program bounds“
immer über allem stehen soll.

### Round-Gate an `e78e7492`, Basis `bb6259ae` · FAIL, nicht durch das Paket

- Slot E vorher: Build grün, Unit 176 von 176 (mit dem korrigierten Geist-Fall), U12 ROT.
- Gate (14:08–14:43): Selektion, Lint, Build, Unit, Firefox (alle Teile) PASS.
  - **backend FAIL:** pyright fehlte. Der Worktree verlinkte das `node_modules` des Haupt-Baums,
    dessen Branch pyright noch nicht pinnt; sonst sind die Lockfiles gleich. Jetzt verlinkt er
    ein `node_modules` mit genau diesem Lockfile; nichts installiert.
  - **browser-full: 1357 grün, 2 rot, 11 nicht gelaufen** (die e2e-alone-Gruppe läuft nur nach
    einer grünen e2e-Gruppe):
    - `appearance.spec.ts:96` (Pol des Banner-Pulses bei 50 %: 12 statt ≤ 1);
    - `keyboard-guards.spec.ts:758` (R205, gehaltene Jog-Taste: kein `jog_cont` in 10 s).
    - Beide zeitabhängig. Das Paket ändert weder Banner noch Jog (`style.css` nur
      `--overlay-alpha`). Beide liefen in Slot D (1370/1370) am selben Produktcode grün. Den
      Puls-Fall habe ich e7 gemeldet (F16).
    - Erklärt: Den Puls-Fall ordnet e7 seinem Test zu. Gemessen wird direkt nach dem Wechsel
      IDLE → NOT HOMED, während die Grundfarbe des Banners noch 0,4 s überblendet (bei 50 % ist
      die Puls-Ebene durchsichtig). e7 behebt den Test nach dem eigenen Merge-Gate. Der Jog-Fall
      ist der im Test selbst dokumentierte Gate-Wackler: „q“ startete nach angekommener Belegung
      keinen Jog, bisher zweimal in vollen Gate-Läufen, in 100 Einzelläufen nie.
    - Nachtrag e7: Der Jog-Fall (14:21:46) fiel in dieselbe Minute wie e7s Codex-Klingel und
      Trace-Scan; das passt zur Lasthypothese. e7 führt ihn als undiagnostiziert in den offenen
      Befunden; hier ebenso: **undiagnostiziert, nicht vom Paket**.
- Das Gate läuft erneut nach e7s Merge-Gate, auf dem rebasten Stand.

**Operator, 13. Dezember 2026:** „schaut gut aus. und die bounds sollen verdeckt werden. nicht nur
programm sondern auch maschinenbounds“. Die Optik des Schilds ist damit abgenommen. Die beiden
Bounds-Labels folgen schon dem „On top“ ihrer Box, und das steht für `toolpathBounds` und `bounds`
standardmäßig auf aus (`viewerSection.ts` `ON_TOP_FALLBACK`). Beide Labels werden also verdeckt wie
ihre Box; keine Codeänderung, die Entscheidung steht in `decisions.md`.
Nachtrag des Operators am selben Tag: „und das gilt auch für tool reach usw bei mehr als drei achsen“.
Das ist schon so: `reachRoom`, `reachPart` und `workplane` stehen standardmäßig ohne „On top“.
Die Reichweiten-Hüllen tragen kein Label; „Plane“ folgt seiner Ebene. Über allem stehen standardmäßig
nur die Marker (G54 mit dem Geist, die Pins).

### Rebase auf development `bdc29e23` (Q-F16-1), 13. Dezember 2026

- 26 Commits rebast; ein Konflikt: Beide Seiten hatten ans Ende von `docs/decisions.md` angehängt.
  Beide Einträge sind behalten, Q-F16-1 zuerst.
- Geprüft: Der Diff des Pakets gegen `bdc29e23` ist in Code, Specs und Docs zeilengleich mit dem
  alten gegen `bb6259ae`. `decisions.md` und `CLAUDE.md` ändern dieselben Zeilen.
- Das Merge-Go des Operators für development liegt vor („ja, mergen auf development“). Es folgen
  das Merge-Gate an diesem Stand und, bei PASS, der Fast-Forward von development.

## Codex · Nachprüfung R665 · 13. Dezember 2026

**Agreement zu `9c3d899d..e105c510` auf `bdc29e23`.** Die Angaben zu den Ebenen
und zur Rangfolge stimmen mit dem Code überein. Das Merge-Gate steht noch aus.

- **Verdeckung.** `viewerSection.ts:13–17,38–43` setzt `bounds`, `toolpathBounds`,
  `reachRoom`, `reachPart` und `workplane` unabhängig von der Achsenzahl auf
  „On top“ aus. Gespeicherte Schalter bleiben wirksam. `ThreeViewer.vue:1634–1661`
  schaltet jede Box zusammen mit ihrem eigenen Text. Die Platte hängt am Text
  (`viewer/labelPlate.ts:177–185`), `applyOnTop` erfasst beide beim Durchlaufen
  der Gruppe (`viewer/onTop.ts:24–35`). „Plane“ gehört zur Ebenengruppe
  (1987–1989). Beide Reichweiten sind Linien ohne eigene Labels und übernehmen
  ihren Schalter auch nach dem Neuaufbau (5685–5709).
- **Marker.** G54 und der Geist teilen `workzero`. Dieser Schalter sowie
  `toolsetter` und `toolChange` sind standardmäßig an. Der Kontrollpunkt wird
  separat fest über dem Modell gezeichnet, wenn er sichtbar ist (2035–2042).
- **Rangprobe.** Viewer und Test sortieren die acht Schlüssel numerisch nach
  `LABEL_RANK` (`ThreeViewer.vue:825,879–890`, `toolsetterMarker.test.ts:171–188`).
  Bei 5 px Ankerversatz lässt die erste Ausweichzeile nur 16 px Mitte zu Mitte.
  Zeile 2 ergibt 37 px, also 19 px freie Fläche bei 18 px Schildhöhe. G54
  bleibt vor, während und nach der Einblendung in Zeile 0. In einer isolierten
  Kopie ohne die direkte `toBeLessThan`-Prüfung bestand der Fall. Nur die Ränge
  2 und 3 vertauscht, scheiterte er an „G54 stays“ mit Zeile 1 statt 0.
- **Rebase.** Für `3018f49a` → `9c3d899d` und `59bbb7ca` → `e5aaba1c` sind
  die hinzugefügten und entfernten Zeilen aller 29 Paketdateien gegen ihre
  jeweilige Basis identisch. In `decisions.md` sind der Q-F16-1-Eintrag und der
  folgende Schild-Eintrag vollständig erhalten. `e105c510` ergänzt nur dieses
  Review-Dokument. Als Basis gilt `origin/development` bei `bdc29e23`.
- **Prüfstand.** 55/55 Vitest-Fälle aus `toolsetterMarker.test.ts`,
  `viewerSection.test.ts` und `labelPlate.test.ts` am neuen Kopf bestanden.
  `git diff --check bdc29e23..e105c510` ist sauber. Der verlinkte Installationsbaum
  hat dasselbe Lockfile und pyright 1.1.407. Die beiden alten Playwright-Berichte
  bestätigen die beschriebenen Fehlerbilder. Die Ursache des R205-Ausfalls bleibt
  offen. Ein Zusammenhang mit diesem Paket ist weder belegt noch ausgeschlossen.
  Kein eigener Browser- oder Gate-Lauf.
