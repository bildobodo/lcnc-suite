#!/usr/bin/env node
// Offline/native evidence only. Compile the checked-out pure TypeScript
// modules with the repository's existing compiler; do not copy their rules.
const fs = require('node:fs');
const path = require('node:path');
const Module = require('node:module');
const web = path.resolve(__dirname, '../lcnc-webui');
const ts = Module.createRequire(path.join(web, 'package.json'))('typescript');
const old = Module._extensions['.ts'];
Module._extensions['.ts'] = (mod, filename) => {
  if (!filename.startsWith(web + path.sep + 'src' + path.sep)) throw new Error('Only product source may be compiled');
  const compiled = ts.transpileModule(fs.readFileSync(filename, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }, fileName: filename,
  });
  mod._compile(compiled.outputText, filename);
};
let guide, adapter;
try {
  guide = require(path.join(web, 'src/planeGuide.ts'));
  adapter = require(path.join(web, 'src/planeGuideStatus.ts'));
} finally {
  if (old) Module._extensions['.ts'] = old;
  else delete Module._extensions['.ts'];
}

function replay(trace) {
  let memory = guide.newPlaneGuide(trace.way);
  const records = [];
  for (const row of trace.records) {
    const data = row.wire?.data, probe = row.settings?.probe?.probeTool;
    const facts = adapter.planeStatusOf(row.wire, { publication: row.publication, session: trace.session,
      fresh: row.fresh === true, probeTool: Number.isInteger(probe) && probe > 0 ? probe : null,
      motionWhy: data?.permissions?.probe === true ? null : data?.permission_reasons?.probe });
    memory = row.event ? guide.updatePlaneGuide(memory, facts, row.event) : guide.observePlaneGuide(memory, facts);
    records.push({ name: row.name, publication: row.publication, facts, memory, view: guide.planeGuideView(memory, facts) });
  }
  return { records, ready: records.at(-1)?.view.marks.ready === 'done' };
}
module.exports = { replay };
if (require.main === module) {
  if (process.argv.length !== 4) throw new Error('Usage: plane_guide_readback.cjs TRACE.json RESULT.json');
  const result = replay(JSON.parse(fs.readFileSync(process.argv[2], 'utf8')));
  fs.writeFileSync(process.argv[3], JSON.stringify(result, null, 2) + '\n');
  process.exitCode = result.ready ? 0 : 1;
}
