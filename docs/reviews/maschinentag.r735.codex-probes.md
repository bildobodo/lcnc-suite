# R735 · Gegenproben an `9eb951fb` · Codex · 20. Dezember 2026

Produktzweig `feat/speeds-c-f729`, unverändert. `3e7f6fe6..9eb951fb`
ändert nur drei Dokumente. Die Prüfergebnisse beziehen sich auf
den angefragten Endstand einschließlich der Bewegungsregel.

## MT-I194 · Funktionsinventar

In `~/lcnc-suite-f729` liefert `python3 -I -B scripts/inventory/functions.py`
Exit 1. Die Web-Tests bestätigen die Übereinstimmung des generierten
Atoms mit dem Code. Die Zuordnung und die Tabelle prüfen zwei
weitere Tests.

```text
listener:MachineSlider.vue:window.blur: no function claims it (found by listeners)
FAILED scripts/inventory/test_inventory.py::test_every_atom_has_its_function
FAILED scripts/inventory/test_inventory.py::test_the_operator_table_is_current
2 failed, 110 passed in 20.80s
```

Die folgende Gegenprobe arbeitet nur in einem temporären Auszug des
Commits. Sie ergänzt eine ID bei `SYS-CONTROLS` und erzeugt die Tabelle
mit dem vorhandenen Generator. Die Unterschiede in
`docs/inventory/funktionen.md` betreffen nur Zeile 7 (1242 → 1243)
und Zeile 667 (204 → 205). **112 passed in 20.46s**.

```sh
set -eu
tmp=$(mktemp -d /tmp/r735-inventory.XXXXXXXX)
printf '%s\n' "$tmp"
git archive 9eb951fb scripts lcnc-suite lcnc-webui/src lcnc-webui/e2e lcnc-gateway examples/sim_config subroutines docs/inventory | tar -x -C "$tmp"
cd "$tmp"
cp docs/inventory/funktionen.md original.md
python3 -B - <<'PY'
from pathlib import Path
p=Path('scripts/inventory/functions.json')
s=p.read_text()
key='"listener:MachineBtn.vue:*=2",'
assert s.count(key)==1
p.write_text(s.replace(key,key+' "listener:MachineSlider.vue:window.blur",'))
PY
python3 -I -B scripts/inventory/functions.py --write
diff -U0 original.md docs/inventory/funktionen.md || test $? -eq 1
~/lcnc-suite/lcnc-gateway/.venv/bin/python3 -B -m pytest -p no:cacheprovider -q scripts/inventory/test_inventory.py scripts/inventory/test_coverage.py
```

## MT-I193 · Gerätewechsel und Überlappung

Chromium 148 unter Xvfb mit abgeschalteter Fokusemulation, zwei
wirklich wechselnde lokale Seiten. Dieselben Komponenten und
derselbe lokale Übergabeempfänger wie in [R734](maschinentag.r734.codex-probes.md).
Die neuen Züge beginnen in der Mitte der Leiste. Die Endpunkte
liegen 45 bzw. 65 CSS-Pixel davon entfernt. Die kurzen Bewegungen
der ursprünglichen R734-Probe blieben beim relativen Regler teils
unter einem Schritt. Beide Köpfe liefen daher mit denselben längeren
Zügen. Der Vergleich ersetzt nur `MachineSlider.vue` im Compiler.

Nach dem Loslassen auf der zweiten Seite fehlt auf der ersten das
`pointerup`, der Entwurf ist weg. Pfeil rechts → 1,05, dann Status
1,05. Die Tabelle zählt die **beiden frischen Züge des anderen
Geräts** nach diesem Schritt.

| Auf der anderen Seite losgelassen | Folgegerät | `53d49ea2` | `9eb951fb` |
|---|---|---|---|
| Stift | Maus | keine Übergabe | 1,25 und 0,95 |
| Maus | Stift | keine Übergabe | 1,25 und 0,95 |
| Stift als zweiter Zeiger nach Touch-Abbruch | Maus | keine Übergabe | 1,25 und 0,95 |

Bei Finger und unbewegter Maus in beiden Reihenfolgen bleiben die
Listen nach dem Loslassen der Maus und nach Touch-Abbruch leer.
Die nächsten Züge mit Finger und Maus ergeben genau 1,25 und 1,10.
Bei gleichzeitigem Stift und Maus sind die Ereignisse entscheidend.
Die Listen rechts sind die zu diesem Zeitpunkt übergebenen Faktoren.

```text
two-native held ["120 %","120",1,true,true,[],false,["pen2.pointerdown!"]]
two-native other-held ["120 %","120",1,true,true,[],false,["mouse1.pointerdown!"]]
two-native other-up ["120 %","120",1,true,true,[],false,["mouse1.pointerup"]]
two-native back ["120 %","120",1,true,true,[1.2],false,["pen2.pointerup","pen2.lostpointercapture"]]
mouse-two held ["120 %","120",1,true,true,[],false,["mouse1.pointerdown!"]]
mouse-two other-held ["75 %","75",1,true,true,[],false,["mouse1.lostpointercapture","pen2.pointerdown!"]]
mouse-two other-up ["75 %","75",1,true,true,[0.75],false,["pen2.pointerup","pen2.lostpointercapture"]]
mouse-two back ["75 %","75",1,true,true,[0.75],false,["mouse1.pointerup"]]
```

Bei `two-native` bleibt der Stift erfasst. Bei `mouse-two` verliert
die Maus ihre Erfassung und der Stift übernimmt neu. Keine Übergabe
des verworfenen Mauswerts.

## Abbruch ohne Fokuswechsel

Beim Zustellen des Loslassens an die andere Seite ohne Fokuswechsel
bleibt der Entwurf zunächst auf 120 %. Beim Schweben des alten Zeigers
auf der ersten Seite meldet Chromium `lostpointercapture`. Die Zeile
zeigt wieder 100 %, der folgende Zug mit dem anderen Gerät funktioniert.

Um die Regel `(e.buttons & 1) === 0` auch bei **fortbestehender**
Erfassung zu prüfen, stellt `edges.cjs` im echten Mauszug ein
synthetisches `pointermove` derselben ID mit `buttons: 0` zu.
Danach folgen eine echte Mausbewegung und das Loslassen. Im zweiten
Lauf entfernt der Compiler nur diese Regel im Speicher. In beiden
Browsern wird dann irrtümlich 0,80 übergeben. Die zusätzliche Probe
mit zwei echten Maustasten lässt zuerst die Haupttaste los und bewegt
weiter. Mit der Regel geht nichts hinaus.

```text
chromium 148.0.7778.0
buttons held ["120 %","120",1,true,true,[],true,["pointerdown!"]]
buttons no-buttons ["100 %","100",1,true,true,[],true,[]]
buttons late ["100 %","100",1,true,true,[],true,[]]
buttons release ["100 %","100",1,true,true,[],false,["pointerup","lostpointercapture"]]
two-buttons held ["120 %","120",1,true,true,[],true,["pointerdown!"]]
two-buttons other-button ["100 %","100",1,true,true,[],false,["lostpointercapture"]]
two-buttons release ["100 %","100",1,true,true,[],false,["pointerup"]]
firefox 160.0
buttons held ["120 %","120",1,true,true,[],true,["pointerdown!"]]
buttons no-buttons ["100 %","100",1,true,true,[],true,[]]
buttons late ["100 %","100",1,true,true,[],true,[]]
buttons release ["100 %","100",1,true,true,[],false,["pointerup","lostpointercapture"]]
two-buttons held ["120 %","120",1,true,true,[],true,["pointerdown!"]]
two-buttons other-button ["100 %","100",1,true,true,[],true,[]]
two-buttons release ["100 %","100",1,true,true,[],false,["pointerup","lostpointercapture"]]
```

Ohne die Regel im Compilerlauf ergibt sich folgender Mitschrieb.

```text
chromium 148.0.7778.0
buttons held ["120 %","120",1,true,true,[],true,["pointerdown!"]]
buttons no-buttons ["150 %","150",1,true,true,[],true,[]]
buttons late ["80 %","80",1,true,true,[],true,[]]
buttons release ["80 %","80",1,true,true,[0.8],false,["pointerup","lostpointercapture"]]
firefox 160.0
buttons held ["120 %","120",1,true,true,[],true,["pointerdown!"]]
buttons no-buttons ["150 %","150",1,true,true,[],true,[]]
buttons late ["80 %","80",1,true,true,[],true,[]]
buttons release ["80 %","80",1,true,true,[0.8],false,["pointerup","lostpointercapture"]]
```

In beiden Browsern bestehen auch die Folgen aus R731/R732 mit Tab,
Rückkehr, Umschalt und Pfeil, Rückkehr zum Startwert bei geändertem
Status, geänderter Endwert, Sperren und Wiederöffnen sowie Pfeil vor
und nach dem Loslassen. 106/106 gezielte Vitest-Fälle einschließlich
`controlInventory` und `webAtoms`. Kein Gateway und keine Maschine.

## Wiederholung der Browserproben

Im Review-Arbeitsbaum werden die eingebetteten Skripte aus R734 und
[R732](maschinentag.r732.codex-probes.md) in einen temporären Ordner
extrahiert und angepasst. Das Ergebnis wurde mit `cmp` gegen die
ausgeführten Dateien geprüft. Die Läufe selbst starten im Web-Ordner
des Produktzweigs unter der Projektsperre.

```sh
set -eu
probes=$(mktemp -d /tmp/r735-replay.XXXXXXXX)
python3 - "$probes" <<'PY'
from pathlib import Path
import sys
for n, target in [(734, "devices.cjs"), (732, "edges.cjs")]:
    src = Path(f"docs/reviews/maschinentag.r{n}.codex-probes.md").read_text()
    code = src.split("<<'JS'\n", 1)[1].split("\nJS\n", 1)[0]
    (Path(sys.argv[1]) / target).write_text(code+"\n")
PY
patch -d "$probes" -p0 <<'DIFF'
--- devices.cjs
+++ devices.cjs
@@ -5 +5 @@
-const ref='4e992dab'
+const ref='53d49ea2'
@@ -40 +40 @@
-for (const mode of ["touch-first","mouse-first","pen-tab","mouse-tab","pen-touch-tab","pen-blur","mouse-blur","two-native"]){
+for (const mode of ["touch-first","mouse-first","pen-tab","mouse-tab","pen-touch-tab","pen-blur","mouse-blur","two-native","mouse-two","pen-no-focus","mouse-no-focus"]){
@@ -106 +106 @@
-await pointer(first,"mousePressed",20);await pointer(first,"mouseMoved",45);await see("held")
+await pointer(first,"mousePressed",0);await pointer(first,"mouseMoved",45);await see("held")
@@ -117 +117,6 @@
-}else if(mode==="two-native"){
+}else if(mode.endsWith("-no-focus")){
+ await pointer(first,"mouseReleased",45,cdp2)
+ await task();await see('still-here')
+ await cdp.send('Input.dispatchMouseEvent',{type:'mouseMoved',pointerType:first,x:x-40,y,button:'none',buttons:0})
+ await task();await see('hover')
+}else if(mode==="two-native"||mode==="mouse-two"){
@@ -119,2 +124,2 @@
- await pointer(second,"mouseMoved",-30)
- await pointer(second,"mouseReleased",-30)
+ await pointer(second,"mouseMoved",-60);await see("other-held")
+ await pointer(second,"mouseReleased",-60);await see("other-up")
@@ -129,2 +134,2 @@
-for(const [type,dx] of [[second,35],[second,-30],[first,25],[second,-40]]){
- await pointer(type,"mousePressed",dx*.75);await pointer(type,"mouseMoved",dx);await see(type+"-held")
+for(const [type,dx] of [[second,45],[second,-65],[first,45],[second,-45]]){
+ await pointer(type,"mousePressed",0);await pointer(type,"mouseMoved",dx);await see(type+"-held")
--- edges.cjs
+++ edges.cjs
@@ -4,0 +5 @@
+const noMove=process.argv.includes('mutant')
@@ -26 +27 @@
-api.onLoad({filter:/\.vue$/},({path})=>({contents:compileScript(parse(pre&&path.endsWith('/MachineSlider.vue')?require('node:child_process').execFileSync('git',['show','6650a50b:lcnc-webui/src/MachineSlider.vue'],{encoding:'utf8'}):fs.readFileSync(path,'utf8'),{filename:path}).descriptor,{inlineTemplate:true,id:'probe'}).content,loader:'ts'}))
+api.onLoad({filter:/\.vue$/},({path})=>({contents:compileScript(parse(pre&&path.endsWith('/MachineSlider.vue')?require('node:child_process').execFileSync('git',['show','53d49ea2:lcnc-webui/src/MachineSlider.vue'],{encoding:'utf8'}):((src)=>noMove&&path.endsWith('/MachineSlider.vue')?src.replace("if (e.pointerType !== 'touch' && (e.buttons & 1) === 0) { finish(false); return; }",""):src)(fs.readFileSync(path,'utf8')),{filename:path}).descriptor,{inlineTemplate:true,id:'probe'}).content,loader:'ts'}))
@@ -39 +40 @@
-for(const mode of (pre?["start-new-status","changed","return"]:["up","tab-key","tab-back","tab-shift","start-new-status","changed","return"])){
+for(const mode of (noMove?["buttons"]:["up","tab-key","tab-back","tab-shift","start-new-status","changed","return","buttons","unlock","late-key","two-buttons"])){
@@ -46,0 +48 @@
+await page.addStyleTag({content:fs.readFileSync('src/style.css','utf8')+'\n.speedsStrip{width:390px} '})
@@ -56,0 +59 @@
+await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))))
@@ -68 +71 @@
-await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(x+34,y,{steps:4})
+await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(x+45,y,{steps:4})
@@ -69,0 +73,18 @@
+if(mode==='buttons'){
+ await input.evaluate(i=>i.dispatchEvent(new PointerEvent('pointermove',{bubbles:true,pointerId:window.lastId,pointerType:'mouse',buttons:0,clientX:i.getBoundingClientRect().right-4})))
+ await see("no-buttons")
+ await page.mouse.move(x-45,y,{steps:3});await see("late")
+}
+if(mode==='two-buttons'){
+ await page.mouse.down({button:'right'});await page.mouse.up({button:'left'})
+ await page.mouse.move(x-45,y,{steps:3});await see("other-button")
+ await page.mouse.up({button:'right'});await see("release");continue
+}
+if(mode==='unlock'){
+ await page.evaluate(()=>st.value.spindle_override_enabled=false)
+ await page.evaluate(()=>st.value.spindle_override_enabled=true)
+ await page.mouse.move(x-45,y,{steps:3});await see("reopen")
+}
+if(mode==='late-key'){
+ await page.keyboard.press("ArrowLeft");await see("held-key")
+}
@@ -78 +99 @@
- await page.mouse.move(x+10,y,{steps:3});await see("moved")
+ await page.mouse.move(x+26,y,{steps:3});await see("moved")
@@ -92 +113 @@
-if(mode==='start-new-status'){
+if(mode==='start-new-status'||mode==='late-key'){
DIFF
cd ~/lcnc-suite-f729/lcnc-webui
node_modules/.bin/vitest run --configLoader runner --no-cache --maxWorkers 1 src/sliderGesture.test.ts src/pendingRate.test.ts src/overrideRate.test.ts src/viewer/toolOffsetState.test.ts src/inputSession.test.ts src/controlInventory.test.ts src/inventory/webAtoms.test.ts
python3 -I ../scripts/test_support/heavy_lock.py --who Codex-R735 --wait 2 -- xvfb-run -a node "$probes/devices.cjs"
python3 -I ../scripts/test_support/heavy_lock.py --who Codex-R735 --wait 2 -- xvfb-run -a node "$probes/devices.cjs" pre
python3 -I ../scripts/test_support/heavy_lock.py --who Codex-R735 --wait 2 -- xvfb-run -a node "$probes/edges.cjs"
python3 -I ../scripts/test_support/heavy_lock.py --who Codex-R735 --wait 2 -- xvfb-run -a node "$probes/edges.cjs" mutant
```
