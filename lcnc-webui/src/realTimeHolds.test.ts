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

/** A line without its `//` comment (a URL's `://` stays). */
const code = (l: string) => l.replace(/(^|\s)\/\/.*$/, "$1");

/** The lines of each test's first press that comes before the test WAITS
 *  for the page at rest. A press is a delivered press (DOWN) or a call of a
 *  top-level helper that makes one (`press(page, …)`, `gesture(…)`, and
 *  `smoothHold` through `gesture` — Codex R644 MT-I113); a wait is an
 *  AWAITED `pageAtRest(page` or an awaited call of a helper that awaits or
 *  returns it (`await open(page)`) — `void pageAtRest(page)` or a commented
 *  call waits for nothing. A test runs from its `test(` line to the next. */
function pressesBeforeRest(text: string): number[] {
  const lines = text.split("\n").map(code);
  // top-level helpers: from the definition to the next top-level statement
  const DEF = /^(?:export\s+)?(?:(?:async\s+)?function\s+(\w+)\s*\(|const\s+(\w+)\s*=\s*(?:async\s*)?\()/;
  const helpers: { name: string; from: number; to: number }[] = [];
  lines.forEach((l, i) => {
    const m = DEF.exec(l);
    if (!m) return;
    let j = i + 1;
    while (j < lines.length && !/^[^\s})\]]/.test(lines[j]!)) j++;
    helpers.push({ name: (m[1] ?? m[2])!, from: i, to: j });
  });
  const isDef = (i: number) => helpers.some(h => h.from === i);
  const calls = (names: Set<string>, l: string, awaited: boolean) =>
    [...names].some(n => new RegExp(awaited ? `\\b(?:await|return)\\s+${n}\\(page\\b` : `\\b${n}\\(`).test(l));
  // the closure over the helpers: which press, which wait
  const pressing = new Set<string>(), waiting = new Set<string>();
  for (let grew = true; grew; ) {
    grew = false;
    for (const h of helpers) {
      const body = lines.slice(h.from + 1, h.to);
      if (!pressing.has(h.name) && body.some(l => DOWN.test(l) || calls(pressing, l, false))) { pressing.add(h.name); grew = true; }
      if (!waiting.has(h.name) && body.some(l => /\b(?:await|return)\s+pageAtRest\(page\b/.test(l) || calls(waiting, l, true))) {
        waiting.add(h.name); grew = true;
      }
    }
  }
  const out: number[] = [];
  let inTest = false, rested = false;
  lines.forEach((l, i) => {
    if (TEST_START.test(l)) { inTest = true; rested = false; }
    if (!inTest || isDef(i)) return;
    if (/\bawait\s+pageAtRest\(page\b/.test(l) || calls(waiting, l, true)) rested = true;
    if ((DOWN.test(l) || calls(pressing, l, false)) && !rested) { out.push(i + 1); rested = true; }
  });
  return out;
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
    expect(pressesBeforeRest('test("a", async () => {\nawait pageAtRest(page);\nawait page.mouse.down();')).toEqual([]);
    expect(pressesBeforeRest('test("a", async () => {\nawait page.mouse.down();\nawait pageAtRest(page);')).toEqual([2]);
    expect(pressesBeforeRest('async function open(page) {\n  return pageAtRest(page);\n}\ntest("a", async () => {\nconst r = await open(page);\nawait page.mouse.down();'))
      .toEqual([]);
    // each test waits for itself: the wait of the test before is not this one's
    expect(pressesBeforeRest('test("a", async () => {\nawait pageAtRest(page);\n});\ntest("b", async () => {\nawait touch(cdp, "touchStart", [p]);'))
      .toEqual([5]);
    // a shared press helper (directly and through another), only one test waiting (R644 MT-I113)
    const helper = 'async function press(page, ms) {\n  await page.mouse.down();\n}\nconst twice = async (page) => {\n  await press(page, 1);\n};\n';
    expect(pressesBeforeRest(helper + 'test("a", async () => {\nawait pageAtRest(page);\nawait press(page, 700);\n});\ntest("b", async () => {\nawait twice(page);'))
      .toEqual([12]);
    // a wait that waits for nothing: commented, not awaited, a helper not awaited
    expect(pressesBeforeRest('test("a", async () => {\n// await pageAtRest(page);\nawait page.mouse.down();')).toEqual([3]);
    expect(pressesBeforeRest('test("a", async () => {\nvoid pageAtRest(page);\nawait page.mouse.down();')).toEqual([3]);
    expect(pressesBeforeRest('async function open(page) {\n  return pageAtRest(page);\n}\ntest("a", async () => {\nvoid open(page);\nawait page.mouse.down();'))
      .toEqual([6]);
  });

  it("every real-clock hold spec waits for the page at rest before each test's first press", () => {
    const found: Record<string, number[]> = {};
    for (const f of [...STALL_GUARDS, "telemetry-metrics.spec.ts"]) {
      const text = readFileSync(new URL(f, DIR), "utf8");
      expect(text.split("\n").map(code).join("\n"), f).toMatch(/\b(?:await|return)\s+pageAtRest\(page\b/);
      const lines = pressesBeforeRest(text);
      if (lines.length) found[f] = lines;
    }
    expect(found, "a press before the test's wait for the page at rest (e2e/pageRest.ts)").toEqual({});
  });
});
