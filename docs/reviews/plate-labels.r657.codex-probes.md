# R657 · Gegenproben zur Platzierung der Schilder

Grundlage ist der unveränderte Quellstand `08e7f50f` im Worktree `feat/plate-labels`.
[Ausgabe](plate-labels.r657.codex-evidence.json) mit Node 22.23.2, Three r182 und TypeScript 5.9.3.

Die Probe liest die angegebenen Zeilen der Vue-Datei und die lokalen TS-Module direkt.
Sie setzt die Kamera auf den Endstand des Presets, ohne die Animation abzuspielen.
Die Szene enthält das gedrehte Kreuz unter einer Arbeitsgruppe und beim Textwechsel zusätzlich das Programmschild.
Die Z-Rotation ist die Drehung des Kreuzes in der Szene. Die Probe führt keine Kinematik aus.
Sie setzt wie der Unit-Test die Layoutdaten von Hand und simuliert eine noch ausstehende Worker-Antwort.
Sie misst den Zustand der Szene und die Projektion der echten Geometriepunkte. Die Farbrechnung ist ein
Gegenbeispiel zur Toleranz. Browser, GPU, Gateway und Maschinenverbindung bleiben unbenutzt.

Im Projektverzeichnis an diesem Stand ausführen. Die Zeilennummern sind an diesen Quellstand gebunden.

```sh
cd lcnc-webui
sed -n '/^```js$/,/^```$/p' ../docs/reviews/plate-labels.r657.codex-probes.md | sed '1d;$d' | node
```

```js
const THREE = require("three");
const { OrbitControls } = require("three/examples/jsm/controls/OrbitControls.js");
const { Text } = require("troika-three-text");
const ts = require("typescript");
const read = path => require("node:fs").readFileSync("src/"+path,"utf8");
const vue = read("ThreeViewer.vue").split("\n");
const lines = (a,b) => vue.slice(a-1,b).join("\n");
const src = [
  read("viewer/onTop.ts"), read("viewer/labelPlate.ts"), read("viewer/pointMarker.ts"),
  read("viewer/boxLines.ts").split("\n").slice(310,324).join("\n"),
  lines(717,870), lines(1526,1606),
  lines(1182,1199)+"}", lines(1322,1347).replace("applyViewDirection(dir, up);","applyViewDirection(dir, up, false);"),
  `
  const _pos = new THREE.Vector3(), _unitScale=1, AXIS_HEX={x:1,y:2,z:3};
  const pendingLayers=null, ghostAxes=null, requestRender=()=>{};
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
  const renderer={domElement:el};
  const machineBoundsMesh=null,toolsetterMarker=null,toolChangeMarker=null,controlPointMarker=null;
  let dims="120 × 80 × 30 mm";
  const toolpath={boxLabelAnchor:()=>new THREE.Vector3(),boundsText:()=>dims};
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
  lines(1880,1894), "const diag={"+lines(2496,2518)+"};",
  `
  const t=workAxesLabel, plate=labelPlateOf(t);
  const finish=(label,w)=> {
    label._textRenderInfo={blockBounds:[-w,-7,w,7],parameters:{text:label.text}};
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
    const b=diag.getLabelBoxes().find(x=>x.kind==="workZero");
    const pos=plate.geometry.getAttribute("position");
    const ys=Array.from({length:pos.count},(_,i)=>{
      const vertex=new THREE.Vector3().fromBufferAttribute(pos,i).applyMatrix4(plate.matrixWorld);
      return (1-vertex.project(camera).y)*400;
    });
    return {c, layer:workAxes.visible, text:shown.has(t), plate:shown.has(plate), slot:!!slot,
      y:b?.origin?.y, top:b?.y0, bottom:b?.y1, diagHeight:b && b.y1-b.y0,
      meshHeight:Math.max(...ys)-Math.min(...ys), lifts:_axTips.map(y=>b?.origin?.y-y)};
  }
  top(new THREE.OrthographicCamera(-600,600,400,-400,.1,20000),2500);
  setLayerVisible("workzero",false); const off=sample(180); setLayerVisible("workzero",true);
  const cross=180-Math.asin(.001)*180/Math.PI;
  const jitter=[179.999,180.001,cross-.001,cross+.001].map(sample);
  plate.geometry.scale(1,1.5,1); const altered=sample(180); fitPlate(t);
  _workGrp.scale.setScalar(2); _workGrp.rotation.x=.5;
  const scaled=sample(35);
  _workGrp.scale.setScalar(1); _workGrp.rotation.x=0; _workGrp.position.y=-5;
  const persp=[70,50].map(d=>{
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
  let syncs=0;
  p.sync=()=>{syncs++};
  const program=()=>{
    _placeLabels(el,true);
    scene.updateMatrixWorld();
    return {layout:p.textRenderInfo.parameters.text,
      diag:diag.getLabelBoxes().find(b=>b.kind==="programBounds")?.text,syncs};
  };
  finish(p,100); const before=program();
  dims="35 × 40 × 0 mm"; const pending=[program(),program()];
  finish(p,95); const after=program();
  const opaque=[[[245,245,245],[255,255,255]],[[18,24,33],[11,15,20]]].map(([panel,bg])=>{
    const mix=panel.map((p,i)=>.92*p+.08*bg[i]);
    return {panel,bg,mix,largestError:Math.max(...mix.map((x,i)=>Math.abs(x-panel[i])))};
  });
  console.log(JSON.stringify({off,jitter,altered,scaled,persp,before,pending,after,opaque},
    (_,v)=>typeof v==="number"?+v.toFixed(7):v,2));
  `
].join("\n").replace(/^import .*;$/gm,"").replace(/^export /gm,"");
const out=ts.transpileModule(src,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}});
new Function("THREE","Text","OrbitControls",out.outputText)(THREE,Text,OrbitControls);
```
