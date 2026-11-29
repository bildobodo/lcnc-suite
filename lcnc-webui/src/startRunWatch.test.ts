// The App's run watchers WITH Vue scheduling (Codex R524, MT-I55 rest): the
// `programRunId` computed and its two watches are taken VERBATIM from App.vue
// and run against the real startAttempt and runBasis modules on status
// sequences. A PROGRAM run that began is a run record turned SENT — even when
// the page first sees it with the interpreter idle again (a short foreign run;
// `sending` → `sent` both at idle). `sending` alone and `unsent` prove no run;
// the run known at the send is none; the start's own MDI is none (MT-I64);
// its own ok / accepted decides.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import vm from "node:vm";
import ts from "typescript";
import * as vue from "vue";
import { describe, expect, it } from "vitest";
import { createStartAttempts } from "./startAttempt";
import { parseRunBasis, runInProgress } from "./runBasis";

const APP = readFileSync(fileURLToPath(new URL("./App.vue", import.meta.url)), "utf8");
const script = APP.slice(APP.indexOf(">", APP.indexOf("<script")) + 1, APP.indexOf("</script>"));
const ast = ts.createSourceFile("App.ts", script, ts.ScriptTarget.Latest, true);
const picked = ast.statements.filter(n =>
  (ts.isVariableStatement(n) && n.declarationList.declarations.some(d => d.name.getText(ast) === "programRunId"))
  || (ts.isExpressionStatement(n) && ts.isCallExpression(n.expression) && n.expression.expression.getText(ast) === "watch"
      && ["() => status.value?.data?.interp_state", "programRunId"].includes(n.expression.arguments[0]!.getText(ast))));
const CODE = ts.transpileModule(picked.map(n => n.getText(ast)).join("\n"),
  { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText;
// App's own `knownRunId` dependency of the attempts (read from its source)
const KNOWN = 'knownRunId: () => (runBasis.value?.state === "sent" ? runBasis.value.runId : null)';

type Action = "start" | "step" | "rfl";
type Ev = { id?: number; state?: string; mode: number; interp: number };
const raw = (id: number, state = "sent") => ({ run_id: id, state, file: "/same.ngc", source: "s", version: 10,
  program_id: "E.1", ctx_digest: "d", tool_basis_rev: 1, start_line: 0, start: null, verified: true, why: null });
const ask = (action: Action) => ({ ok: false, ask: { ask_id: 8, attempt: 1, program_id: "E.1", version: 10, verified: true,
  why: null, reason: action === "rfl" ? "run_from_line" : "check_running", action, start_line: action === "rfl" ? 7 : 0,
  offers: ["continue", "unchecked"], at: "entry" } });

async function run(action: Action, events: Ev[], outcome: "ask" | "ok" = "ask") {
  const sent: unknown[] = [];
  let answer: (r: Record<string, unknown> | null) => void = () => {};
  const status = vue.ref<{ data: Record<string, number> }>({ data: { task_mode: 2, interp_state: 1 } });
  const runBasis = vue.ref(parseRunBasis(raw(30)));       // an earlier run, sent, idle
  const s = createStartAttempts({
    send: (x) => { sent.push(x); return String(sent.length); },
    awaitReply: () => new Promise(r => { answer = r; }), connKey: () => "k1", activeProgramId: () => "E.1",
    claim: () => ({ calc: "running", version: 10 }),
    knownRunId: () => (runBasis.value?.state === "sent" ? runBasis.value.runId : null),
  });
  const scope = vue.effectScope();
  scope.run(() => vm.runInNewContext(CODE, { watch: vue.watch, computed: vue.computed, status, runBasis,
    startAttempts: s, runInProgress, TASK_MODE_AUTO: 2, INTERP_IDLE: 1 }));
  s.request(action, action === "rfl"
    ? { cmd: "auto_run", file: "/same.ngc", version: 10, line: 7, source: "s", program_id: "E.1" }
    : { cmd: action === "step" ? "auto_step" : "cycle_start" });
  for (const e of events) {
    if (e.id != null) runBasis.value = parseRunBasis(raw(e.id, e.state ?? "sent"));
    status.value = { data: { task_mode: e.mode, interp_state: e.interp } };
    await vue.nextTick();
  }
  answer(outcome === "ok" ? { ok: true, attempt: 1 } : ask(action));
  await Promise.resolve(); await vue.nextTick(); await Promise.resolve();
  const out = { state: s.current.value!.state, sends: sent.length };
  scope.stop();
  return out;
}

describe("the App's run watchers (Codex R524, real Vue scheduling)", () => {
  it("takes the App's programRunId and its two watches verbatim, and its knownRunId", () => {
    expect(picked).toHaveLength(3);
    expect(APP).toContain(KNOWN);
  });
  const opened = (a: Action) => (a === "rfl" ? { state: "submitting", sends: 2 } : { state: "asking", sends: 1 });
  for (const action of ["start", "step", "rfl"] as const) {
    describe(action, () => {
      it("a new run seen busy, then idle: the late ask opens nothing", async () => {
        expect(await run(action, [{ id: 31, mode: 2, interp: 2 }, { id: 31, mode: 2, interp: 1 }]))
          .toEqual({ state: "superseded", sends: 1 });
      });
      it("a new run first seen SENT at idle: the late ask opens nothing, no automatic consent", async () => {
        expect(await run(action, [{ id: 31, mode: 2, interp: 1 }])).toEqual({ state: "superseded", sends: 1 });
      });
      it("a new run seen sending, then sent, both at idle: the same", async () => {
        expect(await run(action, [{ id: 31, state: "sending", mode: 2, interp: 1 }, { id: 31, mode: 2, interp: 1 }]))
          .toEqual({ state: "superseded", sends: 1 });
      });
      it("sending alone, or unsent, proves no run: the late ask opens", async () => {
        expect(await run(action, [{ id: 31, state: "sending", mode: 2, interp: 1 }])).toEqual(opened(action));
        expect(await run(action, [{ id: 31, state: "unsent", mode: 2, interp: 1 }])).toEqual(opened(action));
      });
      it("the run known at the send, seen again: no new event", async () => {
        expect(await run(action, [{ id: 30, mode: 2, interp: 1 }])).toEqual(opened(action));
      });
      it("its own MDI preparation (MT-I64): the late ask opens", async () => {
        expect(await run(action, [{ mode: 3, interp: 2 }, { mode: 2, interp: 1 }])).toEqual(opened(action));
      });
      it("a new run at idle, then its own ok: started", async () => {
        expect(await run(action, [{ id: 31, mode: 2, interp: 1 }], "ok")).toEqual({ state: "started", sends: 1 });
      });
    });
  }
});
