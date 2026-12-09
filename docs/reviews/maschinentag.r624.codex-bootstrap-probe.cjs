// R624: execute only the exact bootstrap body with isolated storage/API/UI
// stand-ins. No browser, real HTTP, gateway, filesystem settings or machine.
// Feed maschinentag.r624.codex-code-map.json on stdin;
// optional argv[2] = typescript.js path. No subprocesses.
const { readFileSync } = require('node:fs');
const { createHash } = require('node:crypto');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const ts = require(process.argv[2] || '/home/cnc/lcnc-suite-cam2/lcnc-webui/node_modules/typescript/lib/typescript.js');
const input = JSON.parse(readFileSync(0, 'utf8'));
const commit = input.product_commit;
const file = 'lcnc-webui/src/main.ts';
const entry = input.sources.find(s => s.path === file);
const source = entry.content;
assert.equal(createHash('sha1').update(`blob ${Buffer.byteLength(source)}\0`).update(source).digest('hex'), entry.blob);
const code = ts.transpileModule(
  source.replace(/^import .*$/gm, '').replace(/bootstrap\(\);\s*$/, 'globalThis.finished = bootstrap();'),
  { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } },
).outputText;
const clone = value => JSON.parse(JSON.stringify(value));
async function probe(name, settings, legacy) {
  const local = new Map(legacy ? [['lcnc-defaults', JSON.stringify(legacy)]] : []);
  const writes = [], warnings = [];
  let init;
  const noop = () => {};
  const context = vm.createContext({
    console: { warn: (...args) => warnings.push(String(args[0])), error: (...args) => { throw Error(args.join(' ')); } },
    localStorage: {
      getItem: key => local.get(key) ?? null,
      setItem: (key, value) => local.set(key, value),
      removeItem: key => local.delete(key),
    },
    deviceToken: () => '1'.repeat(32), initDeviceToken: noop,
    fetchSettings: async () => ({ settings: clone(settings), revs: {}, device: { id: null, name: '' } }),
    saveSettingsSection: async (section, data, baseRev) => {
      writes.push({ section, data: clone(data), baseRev });
      throw Error('403 DEVICE_UNKNOWN: not saved');
    },
    initServerDefaults: (data, fetchOk, revs, device) => { init = clone({ data, fetchOk, revs, device }); },
    createApp: () => ({ mount: noop }), App: {},
    initTouchDetect: noop, initFocusModality: noop, installReleaseClick: noop,
    initFlashClock: noop, initDragScroll: noop, initScrollFade: noop, startClientDiag: noop,
  });
  vm.runInContext(code, context, { filename: `${commit}:${file}` });
  await context.finished;
  return { name, writes, init, warnings, remainingLegacy: local.has('lcnc-defaults') ? JSON.parse(local.get('lcnc-defaults')) : null };
}
(async () => {
  const results = [];
  results.push(await probe('unknown token; legacy display; template omits display',
    { simulation: { enabled: false } }, { display: { theme: 'dark' } }));
  assert.equal(results[0].writes.length, 1);
  assert.equal(results[0].writes[0].section, 'display');
  assert.equal(results[0].init.fetchOk, true);
  assert.equal(results[0].init.data.display.theme, 'dark');
  assert.equal(results[0].remainingLegacy.display.theme, 'dark');
  results.push(await probe('control: template has display',
    { simulation: { enabled: false }, display: { theme: 'light' } }, { display: { theme: 'dark' } }));
  assert.equal(results[1].writes.length, 0);
  assert.equal(results[1].init.data.display.theme, 'light');
  results.push(await probe('control: fresh browser without legacy values',
    { simulation: { enabled: false } }, null));
  assert.equal(results[2].writes.length, 0);
  assert.equal(results[2].init.data.display, undefined);
  process.stdout.write(JSON.stringify({ review: 'R624', commit, blob: entry.blob,
    kind: 'isolated exact bootstrap body; API calls refused by a stub; no product integration run',
    result: 'All three probe assertions passed; counterexample confirmed', cases: results }, null, 2) + '\n');
})().catch(error => { console.error(error); process.exitCode = 1; });
