// The start question's cost on the main thread (start message, plan v3 §D.4):
// the start gesture through its send and the gateway's ask, and the
// question's dialog opening on the release — the longest task in each,
// measured. REAL time on purpose: the stall itself is the subject (the page
// clock fakes performance.now), so it is one of realTimeHolds' stall guards.
// A MessageChannel loop records the longest gap between two of its turns —
// the longest task that ran in between. A hold the loaded runner ended by a
// stall (MachineBtn: "Page delayed — hold again", nothing sent) is named and
// taken again, at most three times: three stalled holds fail — the gesture's
// own code would stall every one.
import { test, expect, type Page } from "./test";
import { ctl } from "./ctl";
import { STALL_HINT } from "./holdJudge";
import { readHints, resetHints } from "./hintRecorder";
import { pageAtRest } from "./pageRest";
import { ASK, HOLD_MS, dialog, pointAt, ready, startBtn, starts } from "./startAskFixture";

test.afterEach(async () => { await ctl({ op: "reset" }); });

const arm = (page: Page) => page.evaluate(() => {
  const w = window as unknown as { __gap: { max: number; last: number; on: boolean } };
  w.__gap = { max: 0, last: performance.now(), on: true };
  const ch = new MessageChannel();
  ch.port1.onmessage = () => {
    const now = performance.now();
    w.__gap.max = Math.max(w.__gap.max, now - w.__gap.last);
    w.__gap.last = now;
    if (w.__gap.on) ch.port2.postMessage(0);
  };
  ch.port2.postMessage(0);
});
const read = (page: Page) => page.evaluate(() => {
  const w = window as unknown as { __gap: { max: number; on: boolean } };
  w.__gap.on = false;
  return Math.round(w.__gap.max * 10) / 10;
});

test("the cost on the main thread: the start gesture and the dialog opening (the longest task, measured)", async ({ page }, info) => {
  await ready(page, {}, true);
  await ctl({ op: "startPolicy", policy: { ask: ASK } });
  // the load's own work out of all three measurements (pageRest.ts, Codex R643 MT-I111)
  await pageAtRest(page);
  await arm(page);
  await page.waitForTimeout(1500);
  const idle = await read(page);
  const stalled: number[] = [];
  let gesture: number | null = null;
  for (let attempt = 1; attempt <= 3 && gesture === null; attempt++) {
    await pointAt(page, startBtn(page));
    // the hints of THIS press (its own pointerdown arms the recorder): the
    // stall's hint lives 1.5 s, long gone once the start is known missing
    await resetHints(page);
    await arm(page);
    await page.mouse.down();
    await page.waitForTimeout(HOLD_MS);
    const sentOne = await expect.poll(async () => (await starts()).length, { timeout: 3000 }).toBe(1)
      .then(() => true, () => false);
    if (sentOne) { gesture = await read(page); break; }
    const hints = await readHints(page);
    await read(page);
    await page.mouse.up();
    expect(hints, `attempt ${attempt}: a hold that sent nothing says why`).toContain(STALL_HINT);
    expect((await starts()).length, "a stalled hold sends nothing").toBe(0);
    stalled.push(attempt);
    console.log(`[start-cost] attempt ${attempt}: the hold ended by a stall (the runner's load) — taken again`);
    await page.waitForTimeout(500);
  }
  expect(gesture, `three holds ended by a stall (attempts ${stalled.join(", ")})`).not.toBeNull();
  await arm(page);
  await page.mouse.up();
  await expect(dialog(page)).toBeVisible();
  await page.waitForTimeout(300);
  const opening = await read(page);
  info.annotations.push({ type: "longest task ms", description: JSON.stringify({ idle, gesture, opening, stalled }) });
  console.log(`[start-cost] longest task ms: idle ${idle}, hold+send+reply ${gesture}, dialog opening ${opening}`);
  expect(gesture!, "the gesture computes nothing heavy").toBeLessThan(200);
  expect(opening, "the dialog opens without a long task").toBeLessThan(200);
});
