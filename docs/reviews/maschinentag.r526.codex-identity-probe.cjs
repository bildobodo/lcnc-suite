// R526: actual attempt and run parser, App watches AND knownRunId callback
// extracted from the App AST, real Vue scheduling; no browser or controller.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const tree=path.resolve(process.argv[2]);
const deps='/home/cnc/lcnc-suite-start/lcnc-webui/node_modules';
const ts=require(deps+'/typescript'),vue=require(deps+'/vue');
function load(name){const m={exports:{}};const code=ts.transpileModule(fs.readFileSync(tree+'/lcnc-webui/src/'+name,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;new Function('require','module','exports',code)(n=>n==='vue'?vue:require(deps+'/'+n),m,m.exports);return m.exports;}
const {createStartAttempts}=load('startAttempt.ts'),{parseRunBasis}=load('runBasis.ts');
const app=fs.readFileSync(tree+'/lcnc-webui/src/App.vue','utf8');
const script=app.slice(app.indexOf('>',app.indexOf('<script'))+1,app.indexOf('</script>'));
const ast=ts.createSourceFile('App.ts',script,ts.ScriptTarget.Latest,true);
const statements=ast.statements.filter(n=>ts.isVariableStatement(n)&&n.declarationList.declarations.some(d=>d.name.getText(ast)==='programRunId')||ts.isExpressionStatement(n)&&ts.isCallExpression(n.expression)&&n.expression.expression.getText(ast)==='watch'&&['() => status.value?.data?.interp_state','programRunId'].includes(n.expression.arguments[0].getText(ast)));
if(statements.length!==3)throw Error('App watcher extraction changed');
const init=ast.statements.flatMap(n=>ts.isVariableStatement(n)?[...n.declarationList.declarations]:[]).find(d=>d.name.getText(ast)==='startAttempts').initializer;
const known=init.arguments[0].properties.find(p=>p.name?.getText(ast)==='knownRunId');
if(!known||!ts.isPropertyAssignment(known))throw Error('App knownRunId property not found');
const js=s=>ts.transpileModule(s,{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText;
const code=js(statements.map(n=>n.getText(ast)).join('\n'));
const raw=(id,state='sent')=>parseRunBasis({run_id:id,state,file:'/same.ngc',program_id:'E.1',version:10,start_line:0});
const ask=(action,at='entry')=>({ok:false,ask:{ask_id:9,attempt:1,program_id:'E.1',version:10,verified:true,why:null,reason:action==='rfl'?'run_from_line':'check_running',action,start_line:action==='rfl'?7:0,offers:['continue','unchecked'],at}});
const tick=async()=>{await Promise.resolve();await vue.nextTick();await Promise.resolve();};
function harness(action){
 const runBasis=vue.ref(raw(30)),status=vue.ref({data:{task_mode:2,interp_state:1}}),sent=[],answers=new Map();let conn='k1';
 const knownRunId=vm.runInNewContext(js('('+known.initializer.getText(ast)+')'),{runBasis});
 const s=createStartAttempts({send:x=>{sent.push(x);return 'r'+sent.length},awaitReply:id=>new Promise(r=>answers.set(id,r)),activeProgramId:()=> 'E.1',connKey:()=>conn,claim:()=>({version:10,calc:'running'}),knownRunId});
 const scope=vue.effectScope();scope.run(()=>vm.runInNewContext(code,{watch:vue.watch,computed:vue.computed,status,runBasis,startAttempts:s,INTERP_IDLE:1}));
 return {s,runBasis,status,sent,scope,setConn:k=>conn=k,request:()=>s.request(action,action==='rfl'?{cmd:'auto_run',line:7,version:10,file:'/same.ngc',program_id:'E.1'}:{cmd:action==='step'?'auto_step':'cycle_start'}),reply:r=>answers.get('r1')(r)};
}
const rows=[];
async function one(action,name,fn,expected,sends){const h=harness(action);try{await fn(h);await tick();rows.push({action,name,state:h.s.current.value.state,overtaken:h.s.current.value.overtaken,known:h.s.current.value.knownRunId,sends:h.sent.length,expected,pass:h.s.current.value.state===expected&&h.sent.length===sends});}finally{h.scope.stop()}}
(async()=>{
 for(const a of ['start','step','rfl']){
  const open=a==='rfl'?'submitting':'asking',n=a==='rfl'?2:1;
  await one(a,'watch queued BEFORE request observes its known record',async h=>{h.runBasis.value=raw(31);h.request();await tick();h.reply(ask(a));},open,n);
  await one(a,'known record disappears and returns: no new run',async h=>{h.request();h.runBasis.value=null;await tick();h.runBasis.value=raw(30);await tick();h.reply(ask(a));},open,n);
  await one(a,'sending known before request, sent after request: new write',async h=>{h.runBasis.value=raw(31,'sending');await tick();h.request();h.runBasis.value=raw(31);await tick();h.reply(ask(a));},'superseded',1);
  await one(a,'new sent status and ask settled in SAME task',async h=>{h.request();h.runBasis.value=raw(31);h.reply(ask(a));},'superseded',1);
  await one(a,'already open question closes on a new idle run',async h=>{h.request();h.reply(ask(a,'record'));await tick();h.runBasis.value=raw(31);},'superseded',1);
  await one(a,'connection changed: no old question or automatic RFL consent',async h=>{h.request();h.setConn('k2');h.runBasis.value=raw(31);await tick();h.reply(ask(a));},'superseded',1);
 }
 for(const early of [false,true])await one('rfl','own accepted with status '+(early?'before':'after')+' reply',async h=>{h.request();h.runBasis.value=raw(31);await tick();const status={seq_id:7,attempt:1,phase:'running',ok:true};if(early)h.s.onRflStatus(status);h.reply({ok:true,rfl:'accepted',seq_id:7,attempt:1});await tick();if(!early)h.s.onRflStatus(status);},'started',1);
 console.log(JSON.stringify({head:'007f74fb',scope:'actual App knownRunId and watches, real Vue scheduling',rows},null,2));if(rows.some(x=>!x.pass))process.exitCode=1;
})().catch(e=>{console.error(e);process.exitCode=2});
