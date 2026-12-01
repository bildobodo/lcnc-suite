// The installed OrbitControls, with an inert DOM; synthetic event timing.
import { PerspectiveCamera } from '/home/cnc/lcnc-suite-cam/lcnc-webui/node_modules/three/build/three.module.js';
import { OrbitControls } from '/home/cnc/lcnc-suite-cam/lcnc-webui/node_modules/three/examples/jsm/controls/OrbitControls.js';
import { writeFileSync } from 'node:fs';
function check(actions) {
 const doc={addEventListener(){},removeEventListener(){}};
 const dom={style:{},clientWidth:800,clientHeight:600,ownerDocument:doc,
   getRootNode(){return doc;},addEventListener(){},removeEventListener(){},setPointerCapture(){},releasePointerCapture(){}};
 const camera=new PerspectiveCamera(45,4/3,0.1,1000);camera.position.set(0,0,10);
 const c=new OrbitControls(camera,dom);let now=0;const marks=[];let changes=0;
 const snapshot=()=>[...camera.position.toArray(),...camera.quaternion.toArray(),...c.target.toArray()];
 const before=snapshot();
 c.addEventListener('start',()=>marks.push({type:'start',t:now}));
 c.addEventListener('end',()=>marks.push({type:'end',t:now}));
 c.addEventListener('change',()=>changes++);
 const e=(x=0)=>({pointerId:1,pointerType:'mouse',button:0,clientX:x,clientY:0,pageX:x,pageY:0,ctrlKey:false,metaKey:false,shiftKey:false});
 for(const a of actions){now=a.t;c[a.op](e(a.x));}
 const after=snapshot();c.dispose();
 return {marks,changes,before,after,camera_changed:before.some((x,i)=>x!==after[i]),first_start_to_last_end_ms:marks.at(-1).t-marks[0].t};
}
const result={kind:'real OrbitControls, inert DOM, synthetic event timestamps; no browser',
 held_without_movement:check([{t:0,op:'_onPointerDown'},{t:20000,op:'_onPointerUp'}]),
 two_short_drags_with_gap:check([{t:0,op:'_onPointerDown'},{t:100,op:'_onPointerMove',x:10},{t:500,op:'_onPointerUp'},
 {t:19500,op:'_onPointerDown'},{t:19600,op:'_onPointerMove',x:10},{t:20000,op:'_onPointerUp'}])};
if(result.held_without_movement.camera_changed||result.held_without_movement.marks.length!==2)throw new Error('counterexample failed');
writeFileSync('/tmp/codex-r563-review/camera-probe.json',JSON.stringify(result,null,2)+'\n');
console.log(JSON.stringify(Object.fromEntries(Object.entries(result).filter(([,v])=>v?.marks).map(([k,v])=>[k,{marks:v.marks,changes:v.changes,camera_changed:v.camera_changed,span:v.first_start_to_last_end_ms}]))));
