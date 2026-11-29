// R522: actual startAttempt + App.vue's verbatim interpreter watcher.
// Inputs are the fake gateway's real replies and its own preparation's
// controller observations, not a browser/native run or a foreign command.
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const root = path.resolve(process.argv[2] || '/tmp/codex-r522-review');
const deps = '/home/cnc/lcnc-suite-start/lcnc-webui/node_modules';
const ts = require(deps + '/typescript'), vue = require(deps + '/vue');
const source = path.join(root, 'lcnc-webui/src');
const m = { exports: {} };
new Function('require', 'module', 'exports', ts.transpileModule(
  fs.readFileSync(source + '/startAttempt.ts', 'utf8'),
  { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }
).outputText)(n => n === 'vue' ? vue : require(deps + '/' + n), m, m.exports);
const app = fs.readFileSync(source + '/App.vue', 'utf8');
const script = app.slice(app.indexOf('>', app.indexOf('<script')) + 1, app.indexOf('</script>'));
const ast = ts.createSourceFile('App.ts', script, ts.ScriptTarget.Latest, true);
const watcher = ast.statements.find(n => ts.isExpressionStatement(n) && ts.isCallExpression(n.expression)
  && n.expression.expression.getText(ast) === 'watch'
  && n.expression.arguments[0].getText(ast) === '() => status.value?.data?.interp_state');
if (!watcher) throw new Error('actual App watcher not found');
const code = ts.transpileModule(watcher.getText(ast), { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText;
(async () => {
  const inputs = JSON.parse(fs.readFileSync(process.argv[3] || '/tmp/codex-r522-review/preparation-results.json', 'utf8'));
  const results = [];
  for (const c of inputs.cases) {
    const sent = [], reports = []; let answer, watcherCallback;
    const s = m.exports.createStartAttempts({ send: x => { sent.push(x); return 'r1'; },
      awaitReply: () => new Promise(r => answer = r), connKey: () => 'same-connection',
      activeProgramId: () => c.program_id,
      claim: () => ({ calc: 'ended', result: 'full-clear', version: 10 }),
      report: a => reports.push({ state: a.state, error: a.error }) });
    vm.runInNewContext(code, { watch: (_get, cb) => watcherCallback = cb,
      startAttempts: s, INTERP_IDLE: 1 });
    s.request(c.action, { cmd: c.action === 'start' ? 'cycle_start' : 'auto_step' });
    for (const obs of c.observations) watcherCallback(obs.interp_state);
    answer(c.reply); await Promise.resolve(); await Promise.resolve();
    const expected = c.change ? 'asking' : 'started';
    results.push({ action: c.action, ownPreparation: c.prepare, publicationChanged: c.change,
      state: s.current.value.state, overtaken: s.current.value.overtaken, reports,
      expected, passes: s.current.value.state === expected, sends: sent.length });
  }
  console.log(JSON.stringify({ source: root, scope: 'actual module and extracted App watcher; fake-controller inputs', results }, null, 2));
  if (results.some(r => !r.passes)) process.exitCode = 1;
})();
