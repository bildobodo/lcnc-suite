// Actual Vue refs/computed/watch, actual startAttempt and runBasis modules,
// and the verbatim App watchers. No browser/server/native controller.
const fs=require('node:fs'), path=require('node:path'), vm=require('node:vm');
const tree=path.resolve(process.argv[2]);
const deps='/home/cnc/lcnc-suite-start/lcnc-webui/node_modules';
const ts=require(deps+'/typescript'), vue=require(deps+'/vue');
const src=tree+'/lcnc-webui/src';
function load(name){
 const m={exports:{}};
 const js=ts.transpileModule(fs.readFileSync(src+'/'+name,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
 new Function('require','module','exports',js)(n=>n==='vue'?vue:require(deps+'/'+n),m,m.exports);
 return m.exports;
}
const {createStartAttempts}=load('startAttempt.ts');
const {runInProgress,parseRunBasis}=load('runBasis.ts');
const app=fs.readFileSync(src+'/App.vue','utf8');
const script=app.slice(app.indexOf('>',app.indexOf('<script'))+1,app.indexOf('</script>'));
const ast=ts.createSourceFile('App.ts',script,ts.ScriptTarget.Latest,true);
const selected=ast.statements.filter(n=>
 ts.isVariableStatement(n)&&n.declarationList.declarations.some(d=>d.name.getText(ast)==='programRunId') ||
 ts.isExpressionStatement(n)&&ts.isCallExpression(n.expression)&&n.expression.expression.getText(ast)==='watch'&&
 ['() => status.value?.data?.interp_state','programRunId'].includes(n.expression.arguments[0].getText(ast)));
if(selected.length!==3)throw new Error('expected two App watches and programRunId computed');
let selectedSource=selected.map(n=>n.getText(ast)).join('\n');
// A local counter-control, not an implementation change or proposed full fix:
// retain the received sent run id even if this frame is already idle.
if(process.argv.includes('--sent-only-control')){
 const term='runInProgress(rb, d?.task_mode, d?.interp_state, TASK_MODE_AUTO, INTERP_IDLE)';
 if(selectedSource.split(term).length!==2)throw new Error('counter-control anchor changed');
 selectedSource=selectedSource.replace(term,'rb.state === "sent"');
}
const code=ts.transpileModule(selectedSource,{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText;
const raw=(id,state='sent')=>({run_id:id,state,file:'/same.ngc',source:'s',version:10,program_id:'E.1',
 ctx_digest:'d',tool_basis_rev:1,start_line:0,start:null,verified:true,why:null});
const ask=action=>({ok:false,ask:{ask_id:8,attempt:1,program_id:'E.1',version:10,verified:true,why:null,
 reason:action==='rfl'?'run_from_line':'check_running',action,start_line:action==='rfl'?7:0,
 offers:['continue','unchecked'],at:'entry'}});
async function one(action,events,outcome='ask'){
 const sent=[],reports=[];let answer;
 const s=createStartAttempts({send:x=>{sent.push(x);return String(sent.length)},
  awaitReply:()=>new Promise(r=>answer=r),connKey:()=> 'k1',activeProgramId:()=> 'E.1',
  claim:()=>({calc:'running',version:10}),report:a=>reports.push({state:a.state,error:a.error})});
 const status=vue.ref({data:{task_mode:2,interp_state:1}}),runBasis=vue.ref(parseRunBasis(raw(30)));
 const scope=vue.effectScope();
 scope.run(()=>vm.runInNewContext(code,{watch:vue.watch,computed:vue.computed,status,runBasis,startAttempts:s,
  runInProgress,TASK_MODE_AUTO:2,INTERP_IDLE:1}));
 s.request(action,action==='rfl'?{cmd:'auto_run',file:'/same.ngc',version:10,line:7,source:'s',program_id:'E.1'}:{cmd:action==='step'?'auto_step':'cycle_start'});
 for(const e of events){
  if(e.id!=null)runBasis.value=parseRunBasis(raw(e.id,e.state||'sent'));
  status.value={data:{task_mode:e.mode,interp_state:e.interp}};
  await vue.nextTick();
 }
 const reply=answer;
 reply(outcome==='ok'?{ok:true,attempt:1}:ask(action));
 await Promise.resolve();await vue.nextTick();await Promise.resolve();
 const result={action,events,outcome,state:s.current.value.state,overtaken:s.current.value.overtaken,
  sends:sent.length,reports};
 scope.stop();return result;
}
(async()=>{
 const results=[];
 for(const action of ['start','step','rfl']){
  for(const [name,events] of [
   ['foreign-busy-seen',[{id:31,mode:2,interp:2},{id:31,mode:2,interp:1}]],
   ['foreign-first-seen-idle',[{id:31,mode:2,interp:1}]],
   ['foreign-sending-then-sent-idle',[{id:31,state:'sending',mode:2,interp:1},{id:31,mode:2,interp:1}]],
  ]){
   const r=await one(action,events);r.case=name;r.expected='superseded';r.passes=r.state==='superseded'&&r.sends===1;results.push(r);
  }
  const mdi=await one(action,[{mode:3,interp:2},{mode:2,interp:1}]);
  mdi.case='own-mdi-control';mdi.expected=action==='rfl'?'submitting':'asking';mdi.passes=mdi.state===mdi.expected&&mdi.sends===(action==='rfl'?2:1);results.push(mdi);
  const ok=await one(action,[{id:31,mode:2,interp:1}],'ok');
  ok.case='own-ok-control';ok.expected='started';ok.passes=ok.state==='started'&&ok.sends===1;results.push(ok);
 }
 console.log(JSON.stringify({source:tree,counterControl:process.argv.includes('--sent-only-control'),scope:'actual App watches with Vue scheduling; status input sequences',results},null,2));
 if(results.some(r=>!r.passes))process.exitCode=1;
})();
