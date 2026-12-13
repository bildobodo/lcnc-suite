# R658 · Offline-Gegenproben für die 3D-Schilder

Gemessen an `ee86160b` mit Node 22.23.2 in `lcnc-webui`. [Messwerte](plate-labels.r658.codex-evidence.json).
Die Zeilenbereiche sind an diesen Stand gebunden. Die Probe lädt die TypeScript-Funktionen
und Ausschnitte des Hosts direkt aus dem Arbeitsbaum. Kein Browser, GPU-Lauf oder Gateway.

- `off`, `jitter`, `altered`, `scaled`, `persp` wiederholen die R657-Fälle mit der neuen
  Diagnose. Kamera am Ende des Presets, 1200 × 800 CSS-px, die Drehung liegt an der Gruppe.
- `changes` führt Troikas installierte Methode `Text.prototype.sync` mit kontrolliertem
  `getTextRenderInfo` aus. Der Ersatz liefert Blockmaße und eine synthetische Glyphe je Layout.
  Troika selbst reiht Anfragen ein, übernimmt die Geometrie und löst die Ereignisse aus.
  Gemessen werden die Sichtbarkeit über `scene.traverseVisible`, der Layoutvergleich,
  der Zähler aus dem Draw und die Diagnose. Das belegt den möglichen Zwischenzustand.
  Dauer und Häufigkeit im Browser sind offen.
- `edges` verschiebt Kreuz und Programmecke zusammen nach oben und wieder etwas zurück.
  `fresh` löscht nur die vorigen Zeilen. `tipY` ist die echte Projektion der Y-Spitze vor dem
  Mindestabstand. Alle Koordinaten in CSS-px ab der linken oberen Canvas-Ecke.
- `f16` nimmt eine Referenz mit `DrawnReference.record`, verschiebt die Gruppe um 0,3 px
  bei konstanter Kamera und leerer Clip-Kette und führt die Entscheidung und den Skip-Zweig aus.
  Ein Render wird dafür nicht benötigt.
- `every` setzt alle acht Arten an denselben Anker, auch Geist, Ebene und Kontrollpunkt.
  Die Schalter sind von Hand gesetzt. Die Linien der Pins sind leere Gruppen, von der
  Maschinenbox kommen nur die Eckdaten. Gemessen werden die projizierten Schildgeometrien
  mit der Platzierung des Hosts. Dies prüft weder die fachliche Aktivierung der Marker
  noch Modellverdeckung.
- `rebuild` wertet die drei Poll-Prädikate und die Abwesenheitsprüfung der Spec nach dem
  zweiten `init` an derselben, unveränderten Szene aus. Der Kontrollkanal entfällt, die
  Teilezahl bleibt gleich. Die kleinen Ersatzfunktionen für `page`, `expect` und
  `settledBoxes` prüfen nur die Bedingungen an einer ruhenden Szene.

Im Stamm von `feat/plate-labels` ausführen. Das zweite Kommando mit Node zeigt die Gegenprobe
zu LP-I07. Es ändert nur den Quelltext im Speicher und lässt die Dateien unberührt.

```sh
cd lcnc-webui
plate_probe_source() {
  sed -n '/^```js$/,/^```$/p' ../docs/reviews/plate-labels.r658.codex-probes.md | sed '1d;$d'
}
plate_probe_source | node -
plate_probe_source | node - --refit
```

```js
const THREE = require("three");
const { OrbitControls } = require("three/examples/jsm/controls/OrbitControls.js");
const { Text } = require("troika-three-text");
const ts = require("typescript");
const read = path => require("node:fs").readFileSync("src/"+path,"utf8");
const vue = read("ThreeViewer.vue").split("\n");
const lines = (a,b) => vue.slice(a-1,b).join("\n");
const placement=lines(722,889);
const refit=process.argv.includes("--refit");
const src = [
  read("viewer/renderBound.ts"), read("viewer/onTop.ts"), read("viewer/labelPlate.ts"), read("viewer/pointMarker.ts"),
  read("viewer/boxLines.ts").split("\n").slice(310,324).join("\n"),
  refit ? placement.replace("t.visible = labelCurrent(t);",
    "{ if (labelCurrent(t) && !labelPlateOf(t)?.visible && t.text) fitPlate(t); t.visible = labelCurrent(t) && !!labelPlateOf(t)?.visible; }")
    : placement,
  lines(1545,1625),
  lines(1201,1218)+"}", lines(1341,1366).replace("applyViewDirection(dir, up);","applyViewDirection(dir, up, false);"),
  `
  const _pos = new THREE.Vector3(), _unitScale=1, AXIS_HEX={x:1,y:2,z:3};
  const pendingLayers=null, requestRender=()=>{};
  let ghostAxes, ghostGroup, ghostLabel, twpPlaneLabel, twpNormalArrow, _controlPointLabel;
  const twpPlaneGroup=new THREE.Group();
  const scene=new THREE.Scene(), _workGrp=new THREE.Group();
  scene.add(_workGrp);
  let workAxes,workAxesLabel,workAxesGroup;
  function mkSceneLabel(text,kind) {
    const t=makeSceneLabel({text,kind,font:"font",fontSize:13,onLaidOut:requestRender,
      style:{text:"#ffffff",muted:"#333333",plate:"#111111",alpha:.92,radius:3}});
    _billboardLabels.push(t);
    return t;
  }
  const el={clientWidth:1200,clientHeight:800,getBoundingClientRect:()=>({left:0,top:0,width:1200,height:800})};
  const _needsRender=false,_poseDirty=false,_drawStats={poseSkip:0,staleLabels:0};
  let _prepSerial=0,_drawnPrepSerial=0;
  const renderer={domElement:el};
  let machineBoundsMesh=null,toolsetterMarker=null,toolChangeMarker=null,controlPointMarker=null;
  let dims="120 × 80 × 30 mm";
  const toolpath={boxLabelAnchor:()=>_workGrp.position.clone(),boundsText:()=>dims};
  let camera,controls;
  function top(cam,d) {
    camera=cam;
    camera.position.set(0,0,d);
    camera.up.set(0,0,1);
    controls=new OrbitControls(camera);
    setView("z+");
    camera.updateMatrixWorld();
  }
  `,
  lines(1899,1915), "const diag={"+lines(2498,2551)+"};",
  `
  const t=workAxesLabel, plate=labelPlateOf(t);
  const layout=(parameters,w)=>({parameters,blockBounds:[-w,-7,w,7],glyphBounds:new Float32Array([-w,-7,w,7]),glyphAtlasIndices:new Float32Array([0])});
  const finish=(label,w)=> {
    const info=label._textRenderInfo=layout({text:label.text},w);
    label.geometry.updateGlyphs(info.glyphBounds,info.glyphAtlasIndices,info.blockBounds);
    label.dispatchEvent({type:"synccomplete"});
  };
  t.text="G54"; finish(t,15);
  function sample(c) {
    _workGrp.rotation.z=c*Math.PI/180;
    t.quaternion.copy(t.parent.getWorldQuaternion(_bbQ).invert().multiply(camera.quaternion));
    _placeLabels(el,true);
    scene.updateMatrixWorld();
    const shown=new Set();
    scene.traverseVisible(n=>shown.add(n));
    const slot=_axesLabelBox(_workZeroAxes,el);
    const b=diag.getLabelBoxes().boxes.find(x=>x.kind==="workZero");
    const pos=plate.geometry.getAttribute("position");
    const ys=Array.from({length:pos.count},(_,i)=>{
      const vertex=new THREE.Vector3().fromBufferAttribute(pos,i).applyMatrix4(plate.matrixWorld);
      return (1-vertex.project(camera).y)*400;
    });
    return {c, layer:workAxes.visible, text:shown.has(t), plate:shown.has(plate), slot:!!slot,
      y:b?.origin?.y, top:b?.y0, bottom:b?.y1, diagHeight:b && b.y1-b.y0,
      meshHeight:Math.max(...ys)-Math.min(...ys), lifts:b?.tips};
  }
  top(new THREE.OrthographicCamera(-600,600,400,-400,.1,20000),2500);
  setLayerVisible("workzero",false); const off=sample(180); setLayerVisible("workzero",true);
  const jitter=[44.999,45.001,179.999,180.001].map(sample);
  plate.geometry.scale(1,1.5,1); const altered=sample(180); fitPlate(t);
  _workGrp.scale.setScalar(2); _workGrp.rotation.x=.5;
  const scaled=sample(35);
  _workGrp.scale.setScalar(1); _workGrp.rotation.x=0; _workGrp.position.y=-5;
  const persp=[70,60,50].map(d=>{
    top(new THREE.PerspectiveCamera(45,1.5,.1,20000),d);
    const s=sample(180);
    const tip=new THREE.Vector3(0,0,60).applyMatrix4(workAxes.matrixWorld);
    return {...s,d,tipDepth:-tip.applyMatrix4(camera.matrixWorldInverse).z};
  });
  top(new THREE.OrthographicCamera(-600,600,400,-400,.1,20000),2500);
  _workGrp.position.y=0;
  _programTypeLabel=_mkTypeLabel("Program bounds · "+dims,"programTypeLabel","programBounds");
  scene.add(_programTypeLabel);
  const p=_programTypeLabel.children[0];
  // Troika serializes actual sync() requests. Feed it controlled layout completions.
  const pending=[];
  p.sync=new Function("getTextRenderInfo","syncStartEvent","syncCompleteEvent",
    "return function "+Text.prototype.sync.toString())(
      (parameters,cb)=>pending.push(w=>cb(layout(parameters,w))),
      {type:"syncstart"},{type:"synccomplete"});
  p.sync(requestRender);
  `, "function countStale(){"+lines(6097,6101)+"}", `
  const probe=(tag, next, width)=>{
    if (next) dims=next;
    if (width) pending.shift()(width);
    p.quaternion.copy(camera.quaternion);
    _placeLabels(el,true);
    scene.updateMatrixWorld();
    const shown=new Set();
    scene.traverseVisible(n=>shown.add(n));
    countStale();
    const labels=diag.getLabels();
    return {tag, want:p.text, layout:p.textRenderInfo.parameters.text,
      visibleText:shown.has(p), visiblePlate:shown.has(labelPlateOf(p)),
      current:labelCurrent(p), staleLabels:_drawStats.staleLabels, allLaidOut:labels.laidOut===labels.total,
      hasBox:diag.getLabelBoxes().boxes.some(b=>b.kind==="programBounds"),
      slot:labelSlotWidthPx(p), pending:pending.length};
  };
  const B="35 × 40 × 0 mm", C="50 × 40 × 20 mm";
  const changes=[probe("A",null,100),probe("want B",B),probe("want C",C),probe("B ready",null,95),
    probe("B again",B),probe("C ready",null,98),probe("B ready again",null,95)];
  function edge(y,fresh=false) {
    if (fresh) _labelRows.fill(0);
    _workGrp.position.y=400-y;
    const b=sample(0);
    const prog=diag.getLabelBoxes().boxes.find(b=>b.kind==="programBounds");
    const tip=new THREE.Vector3(0,60,0).applyMatrix4(workAxes.matrixWorld).project(camera);
    const zero=diag.getLabelBoxes().boxes.find(b=>b.kind==="workZero");
    return {fresh,left:zero.x0,right:zero.x1,tipX:(1+tip.x)*600,y:b.y,tipY:(1-tip.y)*400,top:b.top,bottom:b.bottom,progTop:prog.y0,progBottom:prog.y1,row:_labelRow("workZero")};
  }
  const edges=[edge(70,true),edge(40),edge(48),edge(48,true),edge(52)];
  `, "function skip(reason){"+lines(5984,5984)+"}", `
  _workGrp.position.set(0,0,0);
  const ref=new DrawnReference();
  const before=sample(0);
  ref.record(scene,camera,1200,800,[]);
  _workGrp.position.y=0.3;
  _prepSerial++;
  const prepared=sample(0);
  const decision=ref.decide(scene,camera,1200,800,[]);
  skip(decision.reason);
  const f16={decision,drawn:diag.getLabelBoxes().drawn,poseSkip:_drawStats.poseSkip,
    previousTop:before.top,reportedTop:prepared.top,afterSkipTop:diag.getLabelBoxes().boxes.find(b=>b.kind==="workZero").y0};
  // Exercise all eight slots together with coincident anchors.
  _workGrp.position.set(0,0,0);
  const makeTwoToneSegments=()=>new THREE.Group(), palette={bounds:1,pin:2};
  const machineFrameGrp=scene,_toolGrp=null;
  machineBoundsMesh=new THREE.Group();
  machineBoundsMesh.geo={positions:[-10,-10,-10,0,0,0]};
  scene.add(machineBoundsMesh);
  `, lines(1919,1936), lines(1978,1991), lines(2025,2027), lines(2029,2031), lines(2035,2041), `
  scene.add(_machineTypeLabel);
  ghostGroup.visible=true;
  controlPointMarker.visible=true;
  for (const l of _billboardLabels) if(!l.textRenderInfo) finish(l,Math.max(15,l.text.length*3.8));
  const every=[];
  for (const view of ["iso","z+"]) for (const zoom of [1,4]) {
    setView(view); camera.zoom=zoom; camera.updateProjectionMatrix(); camera.updateMatrixWorld();
    for (const l of _billboardLabels) l.quaternion.copy(l.parent.getWorldQuaternion(_bbQ).invert().multiply(camera.quaternion));
    _placeLabels(el,true);
    scene.updateMatrixWorld();
    const boxes=diag.getLabelBoxes().boxes;
    const kinds=boxes.map(b=>b.kind), overlaps=[];
    for (let i=0;i<boxes.length;i++) for(const b of boxes.slice(i+1)) {
      const a=boxes[i];
      if(Math.min(a.x1,b.x1)>Math.max(a.x0,b.x0) && Math.min(a.y1,b.y1)>Math.max(a.y0,b.y0)) overlaps.push([a.kind,b.kind]);
    }
    every.push({view,zoom,heights:Object.fromEntries(boxes.map(b=>[b.kind,b.y1-b.y0])),
      missing:LABEL_SLOTS.filter(k=>!kinds.includes(k)),overlaps,
      axes:boxes.filter(b=>b.origin && b.y1<b.origin.y).map(b=>b.kind)});
  }
  // Keep the very same scene and test the three post-init predicates.
  async function unchangedScene() {
    setLayerVisible("workzero",false);
    _placeLabels(el,true);
    scene.updateMatrixWorld();
    const machine={parts:[{}]}, window={__viewerDiag:{...diag, ready:true,timestamp:1,getAppearance:()=>machine}};
    const page={evaluate:async fn=>fn()}, values=[];
    const settledBoxes=async()=>diag.getLabelBoxes().boxes;
    const expect=actual=>({not:{toContain:key=>values.push(!actual.includes(key))}});
    expect.poll=fn=>({toBe:async expected=>values.push((await fn())===expected)});
    `, require("node:fs").readFileSync("e2e/labels.viewer.spec.ts","utf8").split("\n").slice(301,313).join("\n"), `
    return {timestamp:window.__viewerDiag.timestamp,parts:values[0],program:values[1],g54LaidOut:values[2],g54Absent:values[3]};
  }
  unchangedScene().then(rebuild=>console.log(JSON.stringify({off,jitter,altered,scaled,persp,changes,edges,f16,every,rebuild},
    (_,v)=>typeof v==="number"?+v.toFixed(7):v,2)));
  `
].join("\n").replace(/^import .*;$/gm,"").replace(/^export /gm,"");
const out=ts.transpileModule(src,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}});
new Function("THREE","Text","OrbitControls",out.outputText)(THREE,Text,OrbitControls);
```
