// A hold in a browser spec runs on the PAGE's clock (e2e/holdClock.ts, hold
// after a stall — Codex R397 / R399 / R401): MachineBtn ends a hold whose
// watch saw a gap past HOLD_STALL_MS, and the loaded gate stalls pages — a
// hold pressed in real time then fails by the runner's load, not the
// control's (the round gate at 893356e1: `safety-during-edit` Home X and the
// mouse guard's abort case). This scan finds every real-time wait of at
// least HOLD_STALL_MS (or a named length) while a pointer is down in a spec,
// outside the stall guards that are real time on purpose; the sites that
// press no hold button are listed with what they press, per file.
import { describe, it, expect } from "vitest";
import { readdirSync, readFileSync } from "node:fs";
import ts from "typescript";
import { HOLD_STALL_MS } from "./holdGesture";

const DIR = new URL("../e2e/", import.meta.url);

/** Real time on purpose: the stall itself is their subject. */
const STALL_GUARDS = new Set(["hold-stall.spec.ts", "hold-stall-mouse.spec.ts",
  // the start question's cost: the main thread's longest task through a real
  // hold (a stalled hold named and taken again)
  "start-cost.spec.ts"]);

/** Real-time presses on controls that are NOT holds — file → their count. */
const NOT_A_HOLD: Record<string, { count: number; what: string }> = {
  "choices.spec.ts": { count: 1, what: "the jog step (a ChoiceGroup option) held while the increments change" },
  "safety-during-edit.spec.ts": { count: 4, what: "G55 (a ChoiceGroup radio) held three times, Setup's help held once" },
  "surface-guide.spec.ts": { count: 1, what: "the scan grid's side held at the picture's edge while the picture opens up — a drag, no hold button" },
  "banner-abort.spec.ts": { count: 1, what: "the banner Abort touched by CDP 900 ms — a tap, no hold: the browser still clicks, it acts once on the release" },
  "press-release.spec.ts": { count: 4, what: "taps, no holds, touched by CDP: Abort 900 ms (the browser still clicks — acts once), the spindle's + 900 ms while it turns (the same: one step — F4), a disabled Flood 700 ms (no click), the pad's Stop 300 ms (acts at the release)" },
};

// a press DELIVERED: Playwright's mouse, a CDP touch, a dispatched pointer
// event — never a listener that names the event
const DOWN = /mouse\.down\(|["']touchStart["']\s*[,}\]]|(?:dispatchEvent|new PointerEvent)\(\s*["']pointerdown["']/;
const UP = /mouse\.up\(|["']touch(?:End|Cancel)["']\s*[,}\]]|(?:dispatchEvent|new PointerEvent)\(\s*["']pointer(?:up|cancel)["']/;
/** A press never outlives its test (a dispatched press may have no release). */
const TEST_START = /^\s*test(?:\.describe)?\(/;
const WAIT = /\b(?:waitForTimeout|sleep)\(\s*([^),]+)/g;
/** A press held by Playwright itself: `click` / `dblclick` / `tap` with a `delay`. */
const DELAYED = /\.(?:click|dblclick|tap)\(\s*\{[^}]*\bdelay:\s*([^,}\s]+)/g;

/** Every real-time wait >= the stall limit (or of a named length) between a
 *  press and its release, in source order: "file:line". */
function realTimeHolds(file: string, text: string): string[] {
  const out: string[] = [];
  let down = false;
  text.split("\n").forEach((line, i) => {
    if (UP.test(line) || TEST_START.test(line)) down = false;
    if (DOWN.test(line) && !UP.test(line)) down = true;
    for (const m of line.matchAll(DELAYED)) {
      const ms = Number(m[1]!.trim());
      if (!Number.isFinite(ms) || ms >= HOLD_STALL_MS) out.push(`${file}:${i + 1}`);
    }
    if (!down) return;
    for (const m of line.matchAll(WAIT)) {
      const ms = Number(m[1]!.trim());
      if (!Number.isFinite(ms) || ms >= HOLD_STALL_MS) out.push(`${file}:${i + 1}`);
    }
  });
  return out;
}

/** A call whose result is waited for: awaited, returned, or an arrow's
 *  concise body (a helper hands it to an awaiting caller). */
function awaited(n: ts.Node): boolean {
  const p = n.parent;
  return ts.isAwaitExpression(p) || ts.isReturnStatement(p) || (ts.isArrowFunction(p) && p.body === n);
}

const calleeName = (c: ts.CallExpression | ts.NewExpression) =>
  ts.isIdentifier(c.expression) ? c.expression.text
    : ts.isPropertyAccessExpression(c.expression) ? c.expression.name.text : "";

/** A delivered press at this node (the scan's DOWN, on the syntax tree):
 *  Playwright's `….mouse.down(`, a "touchStart" as a VALUE — anywhere but a
 *  type or a comparison (a constant or a ternary too, Fable 13.12.: towards
 *  red) — a dispatched "pointerdown" (`dispatchEvent(` / `new PointerEvent(`). */
function isPress(n: ts.Node): boolean {
  if (ts.isCallExpression(n) && ts.isPropertyAccessExpression(n.expression) && n.expression.name.text === "down"
      && /\bmouse$/.test(n.expression.expression.getText())) return true;
  if (ts.isStringLiteralLike(n) && n.text === "touchStart") {
    const p = n.parent;
    const compared = ts.isBinaryExpression(p) && [ts.SyntaxKind.EqualsEqualsEqualsToken, ts.SyntaxKind.ExclamationEqualsEqualsToken,
      ts.SyntaxKind.EqualsEqualsToken, ts.SyntaxKind.ExclamationEqualsToken].includes(p.operatorToken.kind);
    return !ts.isLiteralTypeNode(p) && !compared && !ts.isCaseClause(p);
  }
  if (ts.isStringLiteralLike(n) && n.text === "pointerdown" && (ts.isCallExpression(n.parent) || ts.isNewExpression(n.parent))
      && n.parent.arguments?.[0] === n)
    return ts.isCallExpression(n.parent) ? calleeName(n.parent) === "dispatchEvent" : calleeName(n.parent) === "PointerEvent";
  return false;
}

/** The lines of each test's first press that comes before the test WAITS
 *  for the page at rest — read from the syntax tree, in source order, so a
 *  comment of any form is no call and two statements on one line keep their
 *  order (Codex R645). A wait is a waited-for `pageAtRest(page` (a `void`
 *  call waits for nothing); a call of a top-level helper counts as what the
 *  helper does FIRST: a press before any wait of its own is a press, a wait
 *  first is a wait — for the caller only when the call is waited for
 *  (`gesture` pressing and then waiting is a press, R645 MT-I113 rest A;
 *  `open` waiting is a wait; `smoothHold` through `gesture`). */
function pressesBeforeRest(text: string): number[] {
  const sf = ts.createSourceFile("spec.ts", text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
  const helpers = new Map<string, ts.Node>();
  for (const st of sf.statements) {
    if (ts.isFunctionDeclaration(st) && st.name && st.body) helpers.set(st.name.text, st.body);
    if (ts.isVariableStatement(st))
      for (const d of st.declarationList.declarations)
        if (ts.isIdentifier(d.name) && d.initializer && (ts.isArrowFunction(d.initializer) || ts.isFunctionExpression(d.initializer)))
          helpers.set(d.name.text, d.initializer.body);
  }
  type First = "press" | "wait" | null;
  const memo = new Map<string, First>();
  /** The first press or wait in a body, in source order. Inside a function
   *  nested in it (a callback, a local arrow) a press still counts where it
   *  is written, a wait never: defining a function waits for nothing
   *  (Fable 13.12.). */
  const firstOf = (body: ts.Node): { kind: First; pos: number } => {
    let found: { kind: First; pos: number } = { kind: null, pos: -1 };
    const visit = (n: ts.Node, nested: boolean): void => {
      if (found.kind) return;
      if (isPress(n)) { found = { kind: "press", pos: n.getStart(sf) }; return; }
      if (ts.isCallExpression(n) && ts.isIdentifier(n.expression)) {
        const name = n.expression.text;
        const arg = n.arguments[0];
        if (name === "pageAtRest" && arg && ts.isIdentifier(arg) && arg.text === "page") {
          if (awaited(n) && !nested) { found = { kind: "wait", pos: n.getStart(sf) }; return; }
        } else if (helpers.has(name)) {
          const h = summary(name);
          if (h === "press" || (h === "wait" && awaited(n) && !nested)) { found = { kind: h, pos: n.getStart(sf) }; return; }
        }
      }
      const inner = nested || ts.isFunctionLike(n);
      ts.forEachChild(n, c => visit(c, inner));
    };
    visit(body, false);
    return found;
  };
  const summary = (name: string): First => {
    if (memo.has(name)) return memo.get(name)!;
    memo.set(name, null);   // a cycle adds nothing
    const k = firstOf(helpers.get(name)!).kind;
    memo.set(name, k);
    return k;
  };
  const out: number[] = [];
  const visit = (n: ts.Node): void => {
    if (ts.isCallExpression(n) && ts.isIdentifier(n.expression) && n.expression.text === "test") {
      const fn = n.arguments[n.arguments.length - 1];
      if (fn && (ts.isArrowFunction(fn) || ts.isFunctionExpression(fn))) {
        const f = firstOf(fn.body);
        if (f.kind === "press") out.push(sf.getLineAndCharacterOfPosition(f.pos).line + 1);
        return;
      }
    }
    ts.forEachChild(n, visit);
  };
  visit(sf);
  return out;
}

/** Whether the file makes a waited-for `pageAtRest(page` call at all (a
 *  comment of any form makes none). */
function waitsAtAll(text: string): boolean {
  const sf = ts.createSourceFile("spec.ts", text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
  let yes = false;
  const visit = (n: ts.Node): void => {
    if (ts.isCallExpression(n) && ts.isIdentifier(n.expression) && n.expression.text === "pageAtRest" && awaited(n)) yes = true;
    if (!yes) ts.forEachChild(n, visit);
  };
  visit(sf);
  return yes;
}

describe("a hold in a browser spec runs on the page's clock", () => {
  it("the scan sees a real-time hold in each of its forms, and none on the page's clock", () => {
    expect(realTimeHolds("a", "await page.mouse.down();\nawait page.waitForTimeout(700);\nawait page.mouse.up();")).toEqual(["a:2"]);
    expect(realTimeHolds("a", 'await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [p] });\nawait sleep(LONG);'))
      .toEqual(["a:2"]);
    expect(realTimeHolds("a", 'await touch(cdp, "touchStart", [p]);\nawait page.waitForTimeout(150);')).toEqual(["a:2"]);
    expect(realTimeHolds("a", 'el.dispatchEvent(new PointerEvent("pointerdown"));\nawait page.waitForTimeout(600);')).toEqual(["a:2"]);
    expect(realTimeHolds("a", 'await btn.dispatchEvent("pointerdown", { button: 0 });\nawait page.waitForTimeout(600);')).toEqual(["a:2"]);
    expect(realTimeHolds("a", "await btn.click({ delay: 700 });")).toEqual(["a:1"]);
    expect(realTimeHolds("a", "await btn.click({ force: true, delay: HOLD });")).toEqual(["a:1"]);
    expect(realTimeHolds("a", "await btn.click({ delay: 50 });\nawait btn.click({ force: true });")).toEqual([]);
    // a tap's short wait, a wait after the release, a press on the page's clock
    expect(realTimeHolds("a", "await page.mouse.down();\nawait page.waitForTimeout(100);\nawait page.mouse.up();\nawait page.waitForTimeout(900);"))
      .toEqual([]);
    expect(realTimeHolds("a", "await page.mouse.down();\nawait page.clock.runFor(700);\nawait page.mouse.up();")).toEqual([]);
    // a listener or a type that names the event is no press; a press ends with its test
    expect(realTimeHolds("a", 'removeEventListener("pointerdown", on, true);\nawait page.waitForTimeout(700);')).toEqual([]);
    expect(realTimeHolds("a", 'await b.dispatchEvent("pointerdown");\n});\n\ntest("next", async () => {\nawait page.waitForTimeout(700);')).toEqual([]);
    expect(realTimeHolds("a", 'type T = "touchStart" | "touchEnd";\nawait page.waitForTimeout(700);')).toEqual([]);
  });

  it("no spec holds in real time but the stall guards; the presses on non-holds are the listed ones", () => {
    const found: Record<string, string[]> = {};
    for (const f of readdirSync(DIR).filter(f => f.endsWith(".ts")).sort()) {
      if (STALL_GUARDS.has(f)) continue;
      const sites = realTimeHolds(f, readFileSync(new URL(f, DIR), "utf8"));
      if (sites.length) found[f] = sites;
    }
    const counts = Object.fromEntries(Object.entries(found).map(([f, s]) => [f, s.length]));
    expect(counts, `real-time presses: ${JSON.stringify(found)} — a hold goes on the page's clock (holdMouse / onPageClock)`)
      .toEqual(Object.fromEntries(Object.entries(NOT_A_HOLD).map(([f, v]) => [f, v.count])));
  });

  // a real-clock hold pressed into the page's load work is ended as stalled
  // (mg-f13-1 / mg-f13-2): every spec that holds on the real clock waits for
  // the page at rest first (e2e/pageRest.ts) — the stall guards and the
  // telemetry spec's holds, whose waits are polls the scan does not see
  // (start-cost was missed once, Codex R643 MT-I111)
  it("the rest scan finds a test's press before its wait, directly or through a local function", () => {
    const t = (name: string, body: string) => `test("${name}", async () => {\n${body}\n});\n`;
    expect(pressesBeforeRest(t("a", "await pageAtRest(page);\nawait page.mouse.down();"))).toEqual([]);
    expect(pressesBeforeRest(t("a", "await page.mouse.down();\nawait pageAtRest(page);"))).toEqual([2]);
    const open = "async function open(page) {\n  return pageAtRest(page);\n}\n";
    expect(pressesBeforeRest(open + t("a", "const r = await open(page);\nawait page.mouse.down();"))).toEqual([]);
    // each test waits for itself: the wait of the test before is not this one's
    expect(pressesBeforeRest(t("a", "await pageAtRest(page);") + t("b", 'await touch(cdp, "touchStart", [p]);'))).toEqual([5]);
    // a shared press helper (directly and through another), only one test waiting (R644 MT-I113)
    const helper = "async function press(page, ms) {\n  await page.mouse.down();\n}\nconst twice = async (page) => {\n  await press(page, 1);\n};\n";
    expect(pressesBeforeRest(helper + t("a", "await pageAtRest(page);\nawait press(page, 700);") + t("b", "await twice(page);"))).toEqual([12]);
    // a wait that waits for nothing: commented (either form), not awaited, a helper not awaited
    expect(pressesBeforeRest(t("a", "// await pageAtRest(page);\nawait page.mouse.down();"))).toEqual([3]);
    expect(pressesBeforeRest(t("a", "/* await pageAtRest(page); */\nawait page.mouse.down();"))).toEqual([3]);
    expect(pressesBeforeRest(t("a", "void pageAtRest(page);\nawait page.mouse.down();"))).toEqual([3]);
    expect(pressesBeforeRest(open + t("a", "void open(page);\nawait page.mouse.down();"))).toEqual([6]);
    // the order inside a helper and on one line (R645 MT-I113 rest A)
    const after = "async function gesture(page) {\n  await page.mouse.down();\n  await page.mouse.up();\n  await pageAtRest(page);\n}\n";
    const before = "async function gesture(page) {\n  await pageAtRest(page);\n  await page.mouse.down();\n}\n";
    expect(pressesBeforeRest(after + t("a", "await gesture(page);"))).toEqual([7]);
    expect(pressesBeforeRest(before + t("a", "await gesture(page);"))).toEqual([]);
    expect(pressesBeforeRest(t("a", "await page.mouse.down(); await pageAtRest(page);"))).toEqual([2]);
    // a wait inside a function that is only defined waits for nothing; a press there counts (Fable 13.12.)
    expect(pressesBeforeRest(t("a", "const w = async () => { await pageAtRest(page); };\nawait page.mouse.down();"))).toEqual([3]);
    expect(pressesBeforeRest(t("a", "const w = async () => { await page.mouse.down(); };\nawait pageAtRest(page);"))).toEqual([2]);
    // "touchStart" as a constant or in a ternary is a press; compared, it is none
    expect(pressesBeforeRest(t("a", 'const START = "touchStart";\nawait pageAtRest(page);'))).toEqual([2]);
    expect(pressesBeforeRest(t("a", 'await touch(cdp, on ? "touchStart" : "touchEnd", [p]);'))).toEqual([2]);
    expect(pressesBeforeRest(t("a", 'if (e.type === "touchStart") n++;\nawait pageAtRest(page);'))).toEqual([]);
    // a type or a listener that names the event is no press
    expect(pressesBeforeRest(t("a", 'type T = "touchStart" | "touchEnd";\nwindow.addEventListener("pointerdown", f);'))).toEqual([]);
    expect(waitsAtAll("/* await pageAtRest(page); */")).toBe(false);
    expect(waitsAtAll("void pageAtRest(page);")).toBe(false);
    expect(waitsAtAll("async function open(page) {\n  return pageAtRest(page);\n}")).toBe(true);
  });

  it("every real-clock hold spec waits for the page at rest before each test's first press", () => {
    const found: Record<string, number[]> = {};
    for (const f of [...STALL_GUARDS, "telemetry-metrics.spec.ts"]) {
      const text = readFileSync(new URL(f, DIR), "utf8");
      expect(waitsAtAll(text), `${f} waits for the page at rest`).toBe(true);
      const lines = pressesBeforeRest(text);
      if (lines.length) found[f] = lines;
    }
    expect(found, "a press before the test's wait for the page at rest (e2e/pageRest.ts)").toEqual({});
  });
});
