const fs = require('node:fs');
const esbuild = require(process.env.R567_ESBUILD);
let now=10000;global.performance={timeOrigin:0,now:()=>now};
global.__r567={rows:[],status:{value:null},run:{value:{runId:7,state:'sent'}}};
(async()=>{
 await esbuild.build({entryPoints:[process.env.R567_SRC+'/actionTelemetry.ts'],bundle:true,platform:'node',format:'cjs',outfile:process.env.R567_OUT+'/action-bundle.cjs',logLevel:'silent',plugins:[{name:'sinks',setup(b){
  b.onResolve({filter:/ws\/statusStore$/},()=>({path:'status',namespace:'r567'}));
  b.onResolve({filter:/ws\/telemetry$/},()=>({path:'sink',namespace:'r567'}));
  b.onLoad({filter:/.*/,namespace:'r567'},a=>({contents:a.path==='status'?'export const status=globalThis.__r567.status; export const runBasis=globalThis.__r567.run; export function connectionEpoch(){return 2} export function onStatusAdopted(){return ()=>{}}':'export function emitTelemetry(kind,fields){globalThis.__r567.rows.push({kind,fields})}',loader:'js'}));
 }}]});
 const a=require(process.env.R567_OUT+'/action-bundle.cjs'),env=global.__r567;
 const st=(interp,gen,tpub)=>({data:{interp_state:interp,paused:false,task_mode:2},trip_basis:{gen,t_pub:tpub}});
 const ctl=name=>{const el={disabled:false,getAttribute:k=>k==='data-control'?name:null};return (type,t)=>({type,timeStamp:t,pointerId:1,detail:1,target:{closest:()=>el}})};
 function reset(){a.resetActionTelemetry();env.rows.length=0;env.status.value=st(2,10,9.9);env.run.value={runId:7,state:'sent'};now=10000;a.noteStatusReceived(env.status.value);}
 function fire(ev,cmd,id,tf){now=tf;a.dispatchFromControl(ev,()=>a.noteActionFire(cmd,id));a.noteActionTransport(id,'sent');now+=1;a.noteActionReply(id,{ok:true});}
 function adopt(s,t){a.noteStatusReceived(s);now=t;a.noteStatusAdopted(s);}
 const out={};
 reset();let c=ctl('abort');a.onPointerDown(c('pointerdown',10000));a.onPointerUp(c('pointerup',10340));fire(c('click',10340),'abort','delayed-second-observation',10350);
 a.noteStatusReceived(st(2,11,10.15));adopt(st(1,12,10.25),10500);
 a.noteStatusReceived(st(1,13,20.0));adopt(st(1,14,20.033),20100);
 out.next_observation=env.rows.slice();
 reset();c=ctl('start');env.status.value=st(1,10,9.9);const down=c('pointerdown',10000);a.onPointerDown(down);fire(down,'cycle_start','held-start',10800);env.run.value={runId:8,state:'sent'};adopt(st(2,11,10.85),10900);adopt(st(2,12,10.9),10950);out.before_release=env.rows.slice();a.onPointerUp(c('pointerup',11500));out.after_release=env.rows.slice();
 reset();c=ctl('abort');a.onPointerDown(c('pointerdown',10000));a.onPointerUp(c('pointerup',10020));fire(c('click',10020),'abort','different-run',10030);env.run.value={runId:8,state:'sent'};adopt(st(1,11,10.3),10400);adopt(st(1,12,10.4),10500);a.noteActionConnectionLost();out.different_run=env.rows.slice();
 a.resetActionTelemetry();fs.writeFileSync(process.env.R567_OUT+'/action-probe.json',JSON.stringify(out,null,2)+'\n');
})();
