const fs = require('node:fs');
const esbuild = require(process.env.R566_ESBUILD);
const root = process.env.R566_SRC;
let now = 10000;
global.performance = { timeOrigin: 0, now: () => now };
global.__r566 = { rows: [], status: {value:null}, run: {value:{runId:'run-A',state:'running'}} };
(async () => {
  await esbuild.build({ entryPoints:[root+'/actionTelemetry.ts'],bundle:true,platform:'node',format:'cjs',
    outfile:process.env.R566_OUT+'/action-bundle.cjs',logLevel:'silent',plugins:[{
      name:'passive-test-boundaries',setup(build) {
        build.onResolve({filter:/ws\/statusStore$/},()=>({path:'status',namespace:'r566'}));
        build.onResolve({filter:/ws\/telemetry$/},()=>({path:'telemetry',namespace:'r566'}));
        build.onLoad({filter:/.*/,namespace:'r566'},args=>({contents:args.path==='status'
          ? 'export const status=globalThis.__r566.status; export const runBasis=globalThis.__r566.run; export function connectionEpoch(){return 2} export function onStatusAdopted(){return ()=>{}}'
          : 'export function emitTelemetry(kind,fields){globalThis.__r566.rows.push({kind,fields})}',loader:'js'}));
      }}]});
  const a=require(process.env.R566_OUT+'/action-bundle.cjs');
  const env=global.__r566;
  const st=(interp,gen,tp)=>({data:{interp_state:interp,paused:false,task_mode:2},trip_basis:{gen,t_pub:tp}});
  function pointer(type,t,disabled=false,control='abort'){return {type,timeStamp:t,pointerId:1,target:{closest:()=>({disabled,getAttribute:k=>k==='data-control'?control:null})}}}
  function reset(){a.resetActionTelemetry();env.rows.length=0;env.status.value=st(2,10,9.9);env.run.value={runId:'run-A',state:'running'};now=10000;}
  const result={};
  reset();
  a.onPointerDown(pointer('pointerdown',10000));a.onPointerUp(pointer('pointerup',10020));
  now=10030;a.noteActionFire('abort','own-abort');a.noteActionTransport('own-abort','sent');
  now=10040;a.noteActionReply('own-abort',{ok:true});
  // A later unrelated run / natural completion still supplies the effect.
  a.noteStatusReceived(st(2,11,10.3));a.noteStatusReceived(st(1,12,10.4));
  env.run.value={runId:'run-B',state:'ended'};
  now=10500;a.noteStatusAdopted(st(1,12,10.4));
  result.different_run_supplies_effect=env.rows.slice();
  reset();
  a.onPointerDown(pointer('pointerdown',10000));a.onPointerUp(pointer('pointerup',10340));
  now=10350;a.noteActionFire('abort','effect-before-fire');a.noteActionTransport('effect-before-fire','sent');
  a.noteActionReply('effect-before-fire',{ok:true});
  a.noteStatusReceived(st(2,11,10.15));a.noteStatusReceived(st(1,12,10.25));
  now=10500;a.noteStatusAdopted(st(1,12,10.25));
  result.effect_published_before_fire=env.rows.slice();
  reset(); env.status.value=st(1,10,9.9);
  a.onPointerDown(pointer('pointerdown',10000,false,'start'));
  now=10800;a.noteActionFire('cycle_start','held-start');a.noteActionReply('held-start',{ok:true});
  now=10830;a.noteStatusAdopted(st(2,12,10.82));
  a.onPointerUp(pointer('pointerup',11500,false,'start'));
  result.reply_and_effect_before_release=env.rows.slice();
  reset();
  a.onPointerDown(pointer('pointerdown',10000,true));a.onPointerUp(pointer('pointercancel',10020,true));
  now=10040;a.noteActionFire('abort','keyboard-after-cancelled-pointer');
  a.noteActionReply('keyboard-after-cancelled-pointer',{ok:true});a.noteStatusAdopted(st(1,12,10.04));
  result.keyboard_after_cancelled_disabled_press=env.rows.slice();
  a.resetActionTelemetry();
  fs.writeFileSync(process.env.R566_OUT+'/action-probe.json',JSON.stringify(result,null,2)+'\n');
  await esbuild.build({entryPoints:[root+'/guidedMarks.ts'],bundle:true,platform:'node',format:'cjs',
    outfile:process.env.R566_OUT+'/marks-bundle.cjs',logLevel:'silent',plugins:[{name:'sink',setup(build){
      build.onResolve({filter:/ws\/telemetry$/},()=>({path:'sink',namespace:'sink'}));
      build.onLoad({filter:/.*/,namespace:'sink'},()=>({contents:'export function emitTelemetry(kind,fields){globalThis.__r566.rows.push({kind,fields})}',loader:'js'}));
    }}]});
  env.rows.length=0;
  const marks=require(process.env.R566_OUT+'/marks-bundle.cjs');
  marks.noteCameraStart(0);await Promise.resolve();
  for(const t of [...Array.from({length:11},(_,i)=>i*100),...Array.from({length:56},(_,i)=>9000+i*200)]) {
    marks.noteCameraChange(t);marks.noteCameraFrame();
  }
  marks.noteCameraEnd(20050);
  fs.writeFileSync(process.env.R566_OUT+'/camera-rows.json',JSON.stringify(env.rows,null,2)+'\n');
})();
