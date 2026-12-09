// R632 plan probes, no browser or LinuxCNC. Run with the product worktree:
// node this-file.mjs /home/cnc/lcnc-suite-abort source-manifest.json
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
const root = process.argv[2];
const deps = `${root}/lcnc-webui/node_modules`;
const manifest=JSON.parse(readFileSync(process.argv[3]));
function pinnedRead(rel) {
  const data=readFileSync(`${root}/${rel}`);
  const blob=createHash('sha1').update(`blob ${data.length}\0`).update(data).digest('hex');
  assert.equal(blob,manifest.blobs[rel]);return data;
}
const THREE = await import(pathToFileURL(`${deps}/three/build/three.module.js`));
const esbuild = await import(pathToFileURL(`${deps}/esbuild/lib/main.js`));
const W = 1920, H = 1080;
const vec = (x,y,z) => new THREE.Vector3(x,y,z);
function bound(camera, box, m1, m2) {
  const v1 = new THREE.Matrix4().multiplyMatrices(camera.matrixWorldInverse, m1);
  const v2 = new THREE.Matrix4().multiplyMatrices(camera.matrixWorldInverse, m2);
  let dx=0,dy=0,dz=0,dmin=Infinity;
  for(let i=0;i<8;i++) {
    const p=vec(i&1?box.max.x:box.min.x,i&2?box.max.y:box.min.y,i&4?box.max.z:box.min.z);
    const a=p.clone().applyMatrix4(v1), b=p.applyMatrix4(v2);
    dx=Math.max(dx,Math.abs(b.x-a.x)); dy=Math.max(dy,Math.abs(b.y-a.y)); dz=Math.max(dz,Math.abs(b.z-a.z));
    dmin=Math.min(dmin,-a.z,-b.z);
  }
  if(dmin<=camera.near)return Infinity;
  const p=camera.projectionMatrix.elements, fx=p[0]*W/2, fy=p[5]*H/2;
  if(camera.isOrthographicCamera)return Math.hypot(fx*dx,fy*dy);
  const tx=(1+Math.abs(p[8]))/p[0],ty=(1+Math.abs(p[9]))/p[5];
  return Math.hypot(fx*(dx+tx*dz)/dmin,fy*(dy+ty*dz)/dmin);
}
function camera(perspective) {
  const c=perspective?new THREE.PerspectiveCamera(45,W/H,.1,1000):new THREE.OrthographicCamera(-10*W/H,10*W/H,10,-10,.1,1000);
  c.updateMatrixWorld(true);return c;
}
const old=JSON.parse(readFileSync(new URL('./maschinentag.r631.codex-projection.json',import.meta.url)));
const controls=old.cases.map((c,i)=> {
  const cam=camera(i<2),a=vec(...c.from),b=vec(...c.to);
  const box=new THREE.Box3(a.clone().addScalar(-.1),a.clone().addScalar(.1));
  const m1=new THREE.Matrix4(),m2=i===2?new THREE.Matrix4().makeRotationZ(c.inputs.thetaRadians):new THREE.Matrix4().makeTranslation(...b.clone().sub(a).toArray());
  const upper=bound(cam,box,m1,m2);
  assert.ok(upper>=c.actualPx);
  return {name:c.name,actualPx:c.actualPx,newBoundPx:upper};
});
let seed=632,compared=0,fallbacks=0,maxRatio=0;
function rnd(){seed=(Math.imul(1664525,seed)+1013904223)>>>0;return seed/2**32;}
for(let i=0;i<1000;i++) {
  const cam=camera(i%2===0);cam.zoom=.5+3*rnd();
  if(i%3===0)cam.setViewOffset(W*2,H*2,Math.floor(rnd()*W),Math.floor(rnd()*H),W,H);
  cam.updateProjectionMatrix();
  const half=vec(.1+2*rnd(),.1+2*rnd(),.1+2*rnd());
  const box=new THREE.Box3(half.clone().negate(),half);
  const m1=new THREE.Matrix4().compose(vec((rnd()-.5)*30,(rnd()-.5)*20,-2-rnd()*30),new THREE.Quaternion().setFromEuler(new THREE.Euler(rnd(),rnd(),rnd())),vec(1,1,1));
  const relative=new THREE.Matrix4().compose(vec((rnd()-.5)*.1,(rnd()-.5)*.1,(rnd()-.5)*.1),new THREE.Quaternion().setFromEuler(new THREE.Euler((rnd()-.5)*.01,(rnd()-.5)*.01,(rnd()-.5)*.01)),vec(1,1,1));
  const m2=m1.clone().multiply(relative),upper=bound(cam,box,m1,m2);
  if(!Number.isFinite(upper)){fallbacks++;continue;}
  for(let j=0;j<32;j++) {
    const p=vec((2*rnd()-1)*half.x,(2*rnd()-1)*half.y,(2*rnd()-1)*half.z);
    const a=p.clone().applyMatrix4(m1).project(cam),b=p.applyMatrix4(m2).project(cam);
    const visible=p=>Math.max(Math.abs(p.x),Math.abs(p.y),Math.abs(p.z))<=1;
    if(!visible(a)&&!visible(b))continue;
    const actual=Math.hypot((b.x-a.x)*W/2,(b.y-a.y)*H/2);
    assert.ok(actual<=upper+1e-9);compared++;maxRatio=Math.max(maxRatio,actual/upper);
  }
}
// Execute unchanged product marker selection: only rotaryAbc crosses its threshold.
const built=await esbuild.build({stdin:{contents:'export {workMarkers} from "./viewer/programZero"; export {specFromWire} from "./viewer/kins"; export {TWP_PROV_A_EPS} from "./twpPose";',resolveDir:`${root}/lcnc-webui/src`},bundle:true,write:false,format:'esm',platform:'node',metafile:true});
const sourceInputs=Object.keys(built.metafile.inputs).filter(p=>!p.includes('node_modules')&&p!=='<stdin>');
const checkedSources=[];
for(const p of sourceInputs) {
  const abs=new URL(p,pathToFileURL(`${process.cwd()}/`)).pathname;
  const rel=abs.slice(root.length+1);
  pinnedRead(rel);checkedSources.push(rel);
}
const product=await import(`data:text/javascript;base64,${Buffer.from(built.outputFiles[0].text).toString('base64')}`);
const mj=JSON.parse(pinnedRead('scripts/test_fixtures/legacy_sim/machine-xyzacb-trsrn/machine.json'));
const machine={...mj,unitScale:1,axes:['X','Y','Z','A','B','C'],kins:product.specFromWire({type:'xyzacb-trsrn',params:{y_pivot:50,z_pivot:120,x_offset:0,y_offset:0,y_rot_axis:-1000,z_rot_axis:-2000,nut_angle:55}})};
const base={machine,wcs:{g5x:[100,-50,-420],g92:[0,0,0],rotationDeg:0},frame:null,scrub:false,kinsType:0,g5xIndex:1,provA:[0]};
const eps=product.TWP_PROV_A_EPS,at=[eps+1e-7,eps-1e-7];
const ghosts=at.map(a=>product.workMarkers({...base,rotaryAbc:[a,0,0]}).ghost);
assert.ok(ghosts[0]);assert.equal(ghosts[1],null);
// A current-only traverseVisible no longer visits a hidden object's unchanged matrix.
const scene=new THREE.Scene(),group=new THREE.Group(),mesh=new THREE.Mesh(new THREE.BoxGeometry(1,1,1));scene.add(group);group.add(mesh);scene.updateMatrixWorld(true);
const previous=new Map();scene.traverseVisible(o=>{if(o.isMesh)previous.set(o.uuid,o.matrixWorld.clone());});
group.visible=false;const visited=[];scene.traverseVisible(o=>{if(o.isMesh)visited.push(o.uuid);});
assert.equal(previous.size,1);assert.equal(visited.length,0);
console.log(JSON.stringify({review:'R632',plan:'098bce25',product:'eee16342',threeRevision:THREE.REVISION,
  core:{controls,cases:1000,visiblePointPairs:compared,nearFallbacks:fallbacks,maxActualToBoundRatio:maxRatio,result:'PASS'},
  visibility:{productSourceInputs:checkedSources,rotaryAnglesDegrees:at,ghostPresent:ghosts.map(Boolean),previousDrawables:previous.size,currentDrawables:visited.length,result:'Confirmed: a pose-only transition can remove a previously drawn object from traverseVisible'}},null,2));
