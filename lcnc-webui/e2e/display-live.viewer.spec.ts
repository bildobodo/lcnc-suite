// The display never stops while the page looks alive (24.12.2026: on the
// milling machine the strip kept a state from minutes ago — the E-Stop key
// read "Reset" and sent a reset). A throw inside one part's update used to end
// the page's whole update: every part after it kept its last state.
//
// 1. the defect itself: a contact view let go was still read by the timeline
//    before the next one was published — only where the publication does not
//    fit the task it starts in (a slow PC), so the page's clock runs fast here;
// 2. any throw inside the timeline's or the viewer's update stays there;
// 3. a page whose own update did stop says so, and the safety keys act on the
//    machine's state all the same — also between a status's receipt and the
//    frame that shows it.
import { encode } from "@msgpack/msgpack";
import { readFileSync } from "node:fs";
import type { BrowserContext, Page } from "./test";
import { test, expect } from "./test";
import { ctl } from "./ctl";
import { openLayout, PROFILES, VIEWPORTS } from "./layout-fixtures";
import { fulfillPreview, newLoad, publish, routeText } from "./programFixture";

const MODEL = new URL("../../examples/sim_config/machine-5axis-xyzac/", import.meta.url);
const machine = JSON.parse(readFileSync(new URL("machine.json", MODEL), "utf8"));
const TEXT = ["G1 X0 F100", "T1 M6", ...Array.from({ length: 8 }, (_, i) => `G1 X${i} F100`)].join("\n");
const payload = (feed: number[][], lines: number[]) => ({ preview_schema: 11, feed, feed_lines: lines, feed_seq: lines.map((_, i) => i + 1),
  feed_outside: new Uint8Array(feed.length), rapid: [], violations: [], violations_total: 0 });
// the head meets the table on the way down; and a program without a path
const CLASHING = payload([[0, 0, -100], [0, 0, -380], [240, 0, -380], [240, 0, -100]], [1, 6, 7, 8]);
const PATHLESS = payload([], []);

const ESTOP = { is_estop: true, estop: true, is_enabled: false, enabled: false };
const ON = { is_estop: false, estop: false, is_enabled: true, enabled: true };

async function open(page: Page, context: BrowserContext) {
  let shown = { ...CLASHING, file: "/a.ngc" };
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: Buffer.from(encode(shown)) }));
  await routeText(context, TEXT);
  await context.route("**/xyzac-model/*.stl", r => r.fulfill({ contentType: "application/octet-stream",
    body: readFileSync(new URL(new URL(r.request().url()).pathname.split("/").pop()!, MODEL)) }));
  // a clock that runs fast on demand: every step of the page's work then
  // "takes" 2 ms, as on a slow PC — a publication gets a task of its own
  await page.addInitScript(() => {
    const now = performance.now.bind(performance), w = window as unknown as { __slowPc?: boolean };
    let ahead = 0;
    performance.now = () => now() + (w.__slowPc ? (ahead += 2) : ahead);
  });
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "setViewerInit", data: { units: "mm", stl_base_url: "/xyzac-model/", axes: ["X", "Y", "Z", "A", "C"], parts: machine.parts,
    groups: machine.groups, kinematics: machine.kinematics, workGroup: machine.workGroup, toolGroup: machine.toolGroup } });
  await ctl({ op: "status_delta", data: { joint_pos: [-100, 0, 0, 0, 0], actual_position: [-100, 0, 0, 0, 0], g5x_offset: Array(9).fill(0),
    g92_offset: Array(9).fill(0), tool_offset: Array(9).fill(0), rotation_xy: 0, ...ESTOP } });
  let version = 5000;
  return async (what: typeof CLASHING, file: string) => { shown = { ...what, file }; await publish(newLoad(file, TEXT), ++version); };
}

const estopKey = (page: Page) => page.locator('.strip [data-control="estop"]');
const alarm = (page: Page) => page.locator("#display-stopped");

/** The strip follows the machine, its E-Stop key stops, a dialog opens. */
async function expectLive(page: Page) {
  await ctl({ op: "status_delta", data: ESTOP });
  await expect(estopKey(page)).toHaveAccessibleName("Reset E-Stop");
  await expectSafetyLive(page);
  // a part that stays broken raises the alarm after two beats, and that lies
  // over the header: the dialog is asked for by the event, not by the pointer
  await page.getByTitle(/^Messages/).dispatchEvent("click");
  await expect(page.getByRole("dialog", { name: /Messages/ })).toBeVisible();
}
/** The safety keys act on the machine's state, whatever else stands still. */
async function expectSafetyLive(page: Page) {
  await ctl({ op: "status_delta", data: ON });
  await ctl({ op: "clearCmds" });
  await estopKey(page).click();
  const sent = async () => ((await ctl({ op: "lastCmds" })) as { cmds?: Array<{ cmd: string }> }).cmds?.map(c => c.cmd) ?? [];
  await expect.poll(async () => (await sent()).filter(c => c.startsWith("estop"))).toEqual(["estop"]);
  await page.locator('.strip [data-control="machineOn"]').click();
  await expect.poll(async () => (await sent()).filter(c => c.startsWith("machine_"))).toEqual(["machine_off"]);
}

test.afterEach(async () => { await ctl({ op: "reset" }); });

for (const sim of ["on", "left"] as const) test(`a program change after a simulation with contacts (${sim}) on a slow PC leaves the page live`, async ({ page, context }) => {
  test.setTimeout(120_000);
  const load = await open(page, context);
  await load(CLASHING, "/a.ngc");
  await expect(page.locator(".scrubBar .checkSlot")).toHaveText("100 %", { timeout: 60_000 });
  await expect(page.locator(".scrubTick.clash").first(), "the program has contacts").toBeAttached();
  const box = page.locator(".scrubBar").getByRole("checkbox", { name: "Sim" });
  await box.check();
  await expect(page.locator(".scrubBar .checkSlot")).toHaveText("100 %", { timeout: 60_000 });
  if (sim === "left") await box.uncheck();
  await page.evaluate(() => { (window as unknown as { __slowPc?: boolean }).__slowPc = true; });
  await load(PATHLESS, "/b.ngc");
  await expect(page.locator(".scrubBar")).toHaveCount(0);
  await page.evaluate(() => { (window as unknown as { __slowPc?: boolean }).__slowPc = false; });
  await expectLive(page);
  await expect(alarm(page)).toHaveCount(0);
});

/** Makes the next updates of a part throw where its parent runs them — raw,
 *  past every handler of Vue's own (as the defect did). */
async function breakPart(page: Page, name: string, how: "update" | "render" = "update") {
  return await page.evaluate(({ name, how }) => {
    type I = { type: { __name?: string; name?: string }; subTree: V; update: () => void; render: () => unknown };
    type V = { component?: I | null; children?: unknown; dynamicChildren?: V[] | null } | null;
    const root = (document.getElementById("app") as unknown as { _vnode: { component: I } })._vnode.component;
    const find = (v: V, seen = new Set<unknown>()): I | null => {
      if (!v || typeof v !== "object" || seen.has(v)) return null;
      seen.add(v);
      if (v.component) return (v.component.type.__name ?? v.component.type.name) === name ? v.component : find(v.component.subTree, seen);
      for (const c of [...(v.dynamicChildren ?? []), ...(Array.isArray(v.children) ? v.children as V[] : [])]) { const f = find(c, seen); if (f) return f; }
      return null;
    };
    const part = find(root.subTree);
    if (!part) return false;
    part[how] = () => { throw new Error(`broken on purpose: ${name}`); };
    return true;
  }, { name, how });
}

for (const part of ["ScrubBar", "ThreeViewer"]) test(`a throw inside ${part}'s update stops neither the strip nor the dialogs`, async ({ page, context }) => {
  const load = await open(page, context);
  await load(CLASHING, "/a.ngc");
  await expect(page.locator(".scrubBar")).toBeVisible();
  expect(await breakPart(page, part)).toBe(true);
  await load(PATHLESS, "/b.ngc");
  await page.waitForTimeout(300);
  await expectLive(page);
  // the timeline stands in the viewer's own update: said, and the strip lives on
  if (part === "ScrubBar") {
    await expect(alarm(page)).toContainText("Display stopped");
    await expectSafetyLive(page);
  }
});

test("a page whose own update stopped says so, and its safety keys act on the machine's state", async ({ page, context }) => {
  await open(page, context);
  await expect(estopKey(page)).toHaveAccessibleName("Reset E-Stop");
  await expect(alarm(page)).toHaveCount(0);
  // the wrapper itself runs in the page's own update; another fixture reaches it
  expect(await breakPart(page, "ContainedThreeViewer")).toBe(true);
  await ctl({ op: "status_delta", data: { ...ESTOP, g5x_index: 3 } });
  await expect(alarm(page)).toContainText("Display stopped");
  await expect(alarm(page).getByRole("button", { name: "Reload" })).toBeVisible();
  await expectSafetyLive(page);
});

for (const part of ["SafetyStrip", "SetupStrip"]) test(`${part} failing alone, in its own update, is said too`, async ({ page, context }) => {
  await open(page, context);
  await page.waitForTimeout(2500);
  await expect(alarm(page), "a live page says nothing").toHaveCount(0);
  expect(await breakPart(page, part, "render")).toBe(true);
  await expect(alarm(page)).toContainText("Display stopped");
});

test("a mark takes no place: the last block of every strip section still fills it", async ({ page, context }) => {
  await open(page, context);
  await expect(page.locator(".stripSection > [data-display-part]")).toHaveCount(2);
  const grow = await page.locator(".stripSection").evaluateAll(all => all.map(s =>
    getComputedStyle([...s.children].filter(c => !(c as HTMLElement).hidden).at(-1)!).flexGrow));
  expect(grow.length).toBeGreaterThan(3);
  expect(new Set(grow)).toEqual(new Set(["1"]));
});

const safetyCmds = async () => ((await ctl({ op: "lastCmds" })) as { cmds: Array<{ cmd: string }> }).cmds.map(c => c.cmd).filter(c => /^(estop|machine_)/.test(c));
/** The page receives a status and draws nothing until the returned call. Its
 *  clock stands with it: the picture is OLDER than what was received, never old
 *  by age — past 2 s the page shows "values not current" and the key reads
 *  E-Stop again (another rule, status-truth.spec), however slow the test runs.
 *  A frame already asked for when it stops is drawn first: a status of the
 *  idle cadence may have asked for it, and it draws the newest one received. */
async function receivedNotShown(page: Page, what: { armed: boolean; data: Record<string, unknown> }) {
  await page.evaluate(async () => {
    const w = window as unknown as { __draw: () => void }, raf = window.requestAnimationFrame.bind(window), held: FrameRequestCallback[] = [];
    const now = performance.now, at = performance.now();
    window.requestAnimationFrame = cb => -held.push(cb);
    performance.now = () => at;
    w.__draw = () => { performance.now = now; window.requestAnimationFrame = raf; held.forEach(cb => raf(cb)); };
    await new Promise(drawn => raf(drawn));
  });
  await ctl({ op: "raw", frame: { type: "status_delta", ...what, errors: [[6, "received, not shown"]] } });
  await expect.poll(() => page.evaluate(() => Object.values(localStorage).some(x => x.includes("received, not shown")))).toBe(true);
  return () => page.evaluate(() => (window as unknown as { __draw: () => void }).__draw());
}

test("a status received but not yet shown decides the safety keys (Codex R801 MT-I284)", async ({ page, context }) => {
  await open(page, context);
  await expect(estopKey(page)).toHaveAccessibleName("Reset E-Stop");
  await expect(estopKey(page)).toBeEnabled();
  await ctl({ op: "quiet", on: true });
  const draw = await receivedNotShown(page, { armed: true, data: ON });
  await expect(estopKey(page), "the old picture").toHaveAccessibleName("Reset E-Stop");
  const press = async () => {
    await ctl({ op: "clearCmds" });
    await page.keyboard.press("Escape");
    for (const key of [estopKey(page), page.locator('.strip [data-control="machineOn"]')]) {
      const b = (await key.boundingBox())!;
      await page.mouse.click(b.x + b.width / 2, b.y + b.height / 2);
    }
    await expect.poll(safetyCmds).toEqual(["estop", "estop", "machine_off"]);
  };
  await press();
  await draw();
  await expect(estopKey(page)).not.toHaveAccessibleName("Reset E-Stop");
  await press();
});

// The lock is the Reset's: not armed from the start, disarmed with the newer
// status, a trip's acknowledgement outstanding.
for (const [why, armed, armedThen, permissions] of [
  ["never armed", false, false, undefined], ["disarmed with it", true, false, undefined],
  ["a trip to acknowledge", true, true, { always: true, estopReset: false, safety: true }],
] as const) test(`a locked Reset never holds the E-Stop back (${why}; Codex R802 MT-I286)`, async ({ page, context }) => {
  await open(page, context);
  await ctl({ op: "quiet", on: true });
  const locks = permissions ? { permissions, permission_reasons: { estopReset: "Acknowledge the trip first" } } : {};
  await ctl({ op: "status_delta", armed, data: { ...ESTOP, ...locks } });
  const key = estopKey(page), hint = page.locator(".btnHint");
  const press = async () => {
    await ctl({ op: "clearCmds" });
    const b = (await key.boundingBox())!;
    await page.mouse.click(b.x + b.width / 2, b.y + b.height / 2);
    await page.waitForTimeout(150);
    return safetyCmds();
  };
  if (why === "disarmed with it") await expect(key).toBeEnabled();
  else {
    await expect(key).toBeDisabled();
    expect(await press(), "the E-Stop is confirmed: nothing goes out").toEqual([]);
    await expect(hint, "and the button says why").toBeVisible();
    await page.mouse.move(5, 5);
    await expect(hint).toHaveCount(0, { timeout: 8000 });
  }
  const draw = await receivedNotShown(page, { armed: armedThen, data: { ...ON, ...locks } });
  await expect(key, "the old picture").toHaveAccessibleName("Reset E-Stop");
  await expect(key).toBeDisabled();
  expect(await press(), "one press, one E-Stop, no reset after it").toEqual(["estop"]);
  await expect(hint, "it stopped: nothing to explain").toHaveCount(0);
  await ctl({ op: "clearCmds" });
  await page.locator('.strip .btnTip:has([data-control="estop"])').press("Enter");
  await expect.poll(safetyCmds, "from the keyboard too").toEqual(["estop"]);
  await draw();
  await expect(key).not.toHaveAccessibleName("Reset E-Stop");
  expect(await press()).toEqual(["estop"]);
});

test("a viewer that falls away after it was there is said (Codex R801 MT-I285)", async ({ page, context }) => {
  await open(page, context);
  const mark = page.locator('[data-display-part="viewer"][data-display-beat]');
  await expect(mark).toHaveCount(1);
  const at = Number(await mark.getAttribute("data-display-beat"));
  await expect.poll(async () => Number(await mark.getAttribute("data-display-beat")), "one checked beat with it").toBeGreaterThan(at + 1);
  expect(await breakPart(page, "ThreeViewer", "render")).toBe(true);
  await expect(mark).toHaveCount(0);
  await expect(alarm(page)).toContainText("Display stopped");
  await expectSafetyLive(page);
});
