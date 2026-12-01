// MachineBtn runs every handler of a press WITH ITS GESTURE known (Codex R566
// MT-I84): the click handlers (the non-hold onClick wrapper) and the hold's
// fire both call the caller's handler only inside `dispatchFromControl(e,
// …)` — so a Start / Pause / Resume / Abort sent there is bound to the
// concrete press (actionTelemetry.ts), never to one guessed by time. Read
// from the component's own script (no DOM in this runner).
import * as fs from "node:fs";
import * as path from "node:path";
import ts from "typescript";
import { describe, expect, it } from "vitest";

const file = fs.readFileSync(path.resolve(__dirname, "MachineBtn.vue"), "utf8");
const script = file.slice(file.indexOf('<script setup lang="ts">') + 24, file.indexOf("</script>"));
const ast = ts.createSourceFile("MachineBtn.ts", script, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);

function calls(pred: (c: ts.CallExpression) => boolean): ts.CallExpression[] {
  const out: ts.CallExpression[] = [];
  const walk = (n: ts.Node) => { if (ts.isCallExpression(n) && pred(n)) out.push(n); ts.forEachChild(n, walk); };
  walk(ast);
  return out;
}
const insideDispatch = (n: ts.Node) => {
  for (let p: ts.Node | undefined = n.parent; p; p = p.parent) {
    if (ts.isCallExpression(p) && p.expression.getText(ast) === "dispatchFromControl") return true;
  }
  return false;
};
const insideFn = (n: ts.Node, name: string) => {
  for (let p: ts.Node | undefined = n.parent; p; p = p.parent) {
    if ((ts.isFunctionDeclaration(p) && p.name?.text === name)
        || (ts.isVariableDeclaration(p) && p.name.getText(ast) === name)) return true;
  }
  return false;
};

describe("MachineBtn binds a handler to its gesture", () => {
  it("the hold's fire calls the handler only inside dispatchFromControl", () => {
    const cc = calls(c => c.expression.getText(ast) === "callClickHandler");
    expect(cc.length).toBeGreaterThan(0);
    for (const c of cc) expect(insideDispatch(c), c.getText(ast)).toBe(true);
  });

  it("the click wrapper calls the caller's handlers only inside dispatchFromControl", () => {
    const orig = calls(c => insideFn(c, "passAttrs") && c.expression.getText(ast).startsWith("(orig"));
    const viaForEach = calls(c => insideFn(c, "passAttrs") && c.expression.getText(ast) === "f");
    expect(orig.length + viaForEach.length).toBeGreaterThanOrEqual(2);
    for (const c of [...orig, ...viaForEach]) expect(insideDispatch(c), c.getText(ast)).toBe(true);
  });

  it("the gesture passed is the event of the press (the click's, the hold's pointerdown)", () => {
    const d = calls(c => c.expression.getText(ast) === "dispatchFromControl");
    expect(d.length).toBe(2);
    for (const c of d) expect(c.arguments[0]!.getText(ast)).toBe("e");
  });
});
