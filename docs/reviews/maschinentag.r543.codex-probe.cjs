// R543: execute the actual pure TS modules, transpiled without altering them.
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require('/home/cnc/lcnc-suite-fu/lcnc-webui/node_modules/typescript');
const root = process.argv[2];
function moduleAt(name) {
  const source = fs.readFileSync(path.join(root, 'lcnc-webui/src', name), 'utf8');
  const code = ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022}}).outputText;
  const ctx = {exports: {}};
  vm.runInNewContext(code, ctx);
  return ctx.exports;
}
const view = moduleAt('coordBasisView.ts');
const start = moduleAt('startCheck.ts');
const matrix = [];
for (const p of ['python', 'detector', 'unknown']) {
  for (const c of ['untried', 'ok', 'failed', 'error', 'unavailable']) {
    const shown = view.offerRead(view.parseCoordBasis({state:'unconfirmed', path:p, capability:c}));
    assert.equal(shown, p === 'python' && c === 'error');
    matrix.push({path:p, capability:c, offerRead:shown});
  }
}
const texts = ['Full coordinate read unavailable — restart LinuxCNC',
               'Full coordinate read failed — read again in Offsets'];
for (const text of texts) {
  assert.equal(start.startWhyWords(text), text);
  assert(text.length <= 60);
}
console.log(JSON.stringify({matrix, texts:texts.map(text=>({text,length:text.length,verbatim:true})), scope:'Pure original TypeScript modules; no browser, no network.'},null,2));
