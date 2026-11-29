import { test, expect } from "./test";
import { onPageClock } from "./holdClock";
import { ctl, MOCK } from "./ctl";
import { ASK, HOLD_MS, dialog, hold, pointAt, ready, sent, startBtn, starts } from "./startAskFixture";

// The start question (start message, plans v2 + v3, Codex R502–R505). A start
// from idle — Start, Step, Run from line; the button, Space and the gamepad —
// is ONE attempt from its send: the gateway answers ok, an error, or `ask`.
//
//   - The question opens only once the press that caused it has ended
//     (heldThroughPress): the hold fires with the finger still down.
//   - A press while a start is on its way sends nothing; Cancel sends
//     nothing; the next press is a new attempt and asks again.
//   - The dialog's action is a HOLD that sends the consent once.
//   - An Abort voids the open question (R505 S1/S3): the dialog closes, a
//     hold it was running sends nothing.
//   - No reply: the outcome is unknown, said, never retried.
//   - Run from line: an entry ask naming the frozen job is answered with
//     `unchecked` at once; the sequence's own status ends the attempt — also
//     when it comes BEFORE the `accepted` reply (R504 point 6).
//
// The mock answers a start like the gateway (mock-gateway.mjs `startPolicy`).
//
// The main thread's cost of the gesture is measured in real time apart
// (start-cost.spec.ts).

test.afterEach(async () => { await ctl({ op: "reset" }); });

/** Another start's program run as the gateway records it (run_basis, sent). */
const FOREIGN_RUN = { run_id: 31, state: "sent", file: "/B.ngc", source: "b", version: 3, program_id: "B.1",
                      ctx_digest: "d", tool_basis_rev: 1, start: null, start_line: 0, verified: true, why: null };

test("the question opens only after the press ends; Cancel sends nothing; the next press asks again", async ({ page }) => {
  await ready(page);
  await ctl({ op: "startPolicy", policy: { ask: ASK } });
  await pointAt(page, startBtn(page));
  await onPageClock(page, async () => {
    await page.mouse.down();
    await page.clock.runFor(HOLD_MS);
    // the hold fired with the finger down: the ask is back, the dialog waits
    await expect.poll(async () => (await starts()).length).toBe(1);
    await page.clock.runFor(300);
    await expect(dialog(page)).toHaveCount(0);
    await page.mouse.up();
  });
  await expect(dialog(page)).toBeVisible();
  const first = (await starts())[0]!;
  expect(first.attempt).toBe(1);
  expect(first.check?.calc, "the page's claim of its own check rides every start").toBeTruthy();
  expect(first.consent, "the first send carries no consent").toBeUndefined();

  await dialog(page).getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(dialog(page)).toHaveCount(0);
  await page.waitForTimeout(300);
  expect((await starts()).length, "Cancel sends nothing").toBe(1);

  await hold(page, startBtn(page));
  await expect(dialog(page)).toBeVisible();
  const two = await starts();
  expect(two.map(c => [c.attempt, c.consent ?? null])).toEqual([[1, null], [2, null]]);
});

test("the dialog's action is a hold that sends the consent of exactly this ask once", async ({ page }) => {
  await ready(page);
  await ctl({ op: "startPolicy", policy: { ask: ASK } });
  await hold(page, startBtn(page));
  await expect(dialog(page)).toBeVisible();
  const action = dialog(page).locator("[data-start-action]");
  await pointAt(page, action);
  await onPageClock(page, async () => {
    await page.mouse.down();
    await page.clock.runFor(120);
    await page.mouse.up();
  });
  await page.waitForTimeout(300);
  expect((await starts()).length, "a tap on the action sends nothing").toBe(1);
  await hold(page, action);
  await expect(dialog(page)).toHaveCount(0);
  const all = await starts();
  expect(all.length).toBe(2);
  expect(all[1]!.attempt, "the same attempt confirms").toBe(1);
  expect(all[1]!.consent).toEqual({ ask_id: expect.any(Number), kind: "continue" });
});

test("an E-Stop (Escape) or another client's Abort voids the open question: the dialog closes, nothing is sent after it", async ({ page }) => {
  // the dialog is a modal flow: the panel's Abort lies behind it — the
  // operator's way is E-Stop (Escape, the strip), and another client's
  // Abort reaches every connection's ask at the gateway (R505 S1/S3)
  await ready(page);
  await ctl({ op: "startPolicy", policy: { ask: ASK } });
  await hold(page, startBtn(page));
  await expect(dialog(page)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog(page)).toHaveCount(0);
  await page.waitForTimeout(300);
  expect((await starts()).length, "nothing after the void").toBe(1);
  expect((await sent()).some(c => c.cmd === "estop"), "Escape is E-Stop").toBe(true);
  // the next press is a new attempt; another client's Abort voids it too
  await hold(page, startBtn(page));
  await expect(dialog(page)).toBeVisible();
  // another device presses Abort (a second app page on the same gateway)
  const other = await page.context().newPage();
  await other.goto(MOCK);
  await expect(other.locator("input.setupInput").first()).toBeVisible();
  await other.getByRole("button", { name: "Abort", exact: true }).first().click();
  await expect(dialog(page)).toHaveCount(0);
  await page.waitForTimeout(300);
  expect((await starts()).map(c => c.attempt)).toEqual([1, 2]);
  // the second page goes with its context: closed on its own it sends its
  // page-hide telemetry without the HTTP record's id (browser-replay)
});

test("a press while a start is on its way sends nothing; the late ok ends it", async ({ page }) => {
  await ready(page);
  // the reply 6 s late (real time): the second press lands while the first
  // start is surely on its way, however loaded the runner is
  await ctl({ op: "startPolicy", policy: { delayMs: 6000 } });
  await hold(page, startBtn(page));
  await expect.poll(async () => (await starts()).length).toBe(1);
  await hold(page, startBtn(page));
  await page.waitForTimeout(300);
  expect((await starts()).length, "the second press found a start on its way").toBe(1);
  // the late ok ends the attempt: the next press is a new one
  await ctl({ op: "startPolicy", policy: {} });
  await expect.poll(async () => {
    await hold(page, startBtn(page));
    return (await starts()).map(c => c.attempt);
  }, { timeout: 15_000, intervals: [1000] }).toEqual([1, 2]);
  await expect(dialog(page)).toHaveCount(0);
});

test("a question that comes back after another client's run began opens nothing (Codex R517 MT-I55)", async ({ page }) => {
  await ready(page);
  // the ask 3 s late (real time): another client's run begins and ends while
  // this start is on its way — the question is about the old ground
  await ctl({ op: "startPolicy", policy: { ask: ASK, delayMs: 3000 } });
  await hold(page, startBtn(page));
  await expect.poll(async () => (await starts()).length).toBe(1);
  // a PROGRAM run — its own run record, sent (a busy interpreter alone is no
  // run: Codex R522 MT-I64)
  await ctl({ op: "status_delta", envelope: { run_basis: FOREIGN_RUN }, data: { task_mode: 2, interp_state: 2 } });
  await expect(page.locator(".statusBanner"), "the foreign run is on screen").toContainText(/RUNNING/i);
  await ctl({ op: "status_delta", data: { task_mode: 1, interp_state: 1 } });
  await expect(page.locator(".statusBanner")).not.toContainText(/RUNNING/i);
  // an open question would hold every press ("asking"): a NEW attempt goes
  // out only once the late ask came back and opened nothing
  await expect.poll(async () => {
    await hold(page, startBtn(page));
    return (await starts()).map(c => c.attempt);
  }, { timeout: 20_000, intervals: [1000] }).toEqual([1, 2]);
});

test("after the start's own MDI preparation the question at its record opens (Codex R522 MT-I64)", async ({ page }) => {
  await ready(page);
  // the ask at the RECORD 3 s late: before it the gateway's own preparation of
  // this start wrote MDI (the skip flag) — MODE_MDI, the interpreter busy, idle again
  await ctl({ op: "startPolicy", policy: { ask: { ...ASK, at: "record", reason: "publication_changed", version: 11,
    offers: ["unchecked"] }, delayMs: 3000 } });
  await hold(page, startBtn(page));
  await expect.poll(async () => (await starts()).length).toBe(1);
  await ctl({ op: "status_delta", data: { task_mode: 3, interp_state: 2 } });
  await expect(page.locator(".statusBanner"), "its own MDI is on screen").toContainText(/RUNNING/i);
  await ctl({ op: "status_delta", data: { task_mode: 2, interp_state: 1 } });
  await expect(page.locator(".statusBanner")).not.toContainText(/RUNNING/i);
  await expect(dialog(page), "the question this start owes is asked").toBeVisible({ timeout: 10_000 });
});

// Codex R524 (MT-I55 rest): a run record that turned SENT is a program run
// that began — even when the page first sees it with the interpreter already
// idle again (a short foreign run; `sending` → `sent` both at idle). The late
// ask of a start on its way opens nothing; run from line sends no automatic
// consent. An open question would hold every press and an attempt still
// submitting holds it too: a NEW attempt (Start, attempt 2) goes out only once
// the late ask came back and ended the first.
const runRecord = (run_id: number, state: string) => ({ ...FOREIGN_RUN, run_id, state });
for (const action of ["start", "step", "rfl"] as const) {
  for (const [seq, frames] of [
    ["first seen sent at idle", [runRecord(31, "sent")]],
    ["seen sending, then sent, both at idle", [runRecord(31, "sending"), runRecord(31, "sent")]],
  ] as const) {
    test(`${action}: a foreign run ${seq} — the late ask opens nothing (Codex R524)`, async ({ page }) => {
      await ready(page, action === "rfl" ? { machine: { runFromLine: true, rflSpindleDir: "off" } } : {});
      // an earlier run, sent and idle: the run known when the start goes out
      await ctl({ op: "status_delta", envelope: { run_basis: runRecord(30, "sent") }, data: { task_mode: 2, interp_state: 1 } });
      const first = action === "rfl" ? "auto_run" : action === "step" ? "auto_step" : "cycle_start";
      await ctl({ op: "startPolicy", policy: { delayMs: 3000, ask: action === "rfl"
        ? { reason: "run_from_line", verified: true, why: null, offers: ["unchecked"] } : ASK } });
      if (action === "rfl") {
        await page.locator(".codeLine").nth(2).click();
        await page.getByRole("button", { name: "Start L3", exact: true }).click();
        const rfl = page.locator(".dialog").filter({ hasText: /Run from line/i }).first();
        await expect(rfl).toBeVisible();
        await hold(page, rfl.getByRole("button", { name: /^Run from Line/ }).first());
      } else {
        await hold(page, action === "step" ? page.getByRole("button", { name: "Step", exact: true }) : startBtn(page));
      }
      await expect.poll(async () => (await starts(first)).length).toBe(1);
      // the foreign run: its record, the interpreter never seen busy
      for (const rb of frames) await ctl({ op: "status_delta", envelope: { run_basis: rb }, data: { task_mode: 2, interp_state: 1 } });
      await expect.poll(async () => {
        await hold(page, startBtn(page));
        return (await starts("cycle_start")).map(c => c.attempt);
      }, { timeout: 20_000, intervals: [1000] }).toEqual(action === "start" ? [1, 2] : [2]);
      expect((await starts(first)).length, "no automatic consent, no second send").toBe(action === "start" ? 2 : 1);
    });
  }
}

test("no reply: the outcome is unknown, said once, never retried", async ({ page }) => {
  await ready(page);
  await ctl({ op: "startPolicy", policy: { silent: true } });
  await hold(page, startBtn(page));
  await expect.poll(async () => (await starts()).length).toBe(1);
  await onPageClock(page, async () => { await page.clock.runFor(10_500); });
  await page.getByRole("button", { name: /messages/i }).first().click().catch(() => { /* the count names it */ });
  await expect(page.getByText("Start sent — no reply; see the machine state").first()).toBeVisible();
  await page.waitForTimeout(300);
  expect((await starts()).length, "never retried").toBe(1);
});

test("Space held through the question: one start, the dialog after the key's release", async ({ page }) => {
  await ready(page);
  await ctl({ op: "startPolicy", policy: { ask: ASK } });
  await page.locator("body").click({ position: { x: 5, y: 5 } }).catch(() => { /* focus the document */ });
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.keyboard.down("Space");
  // auto-repeat: the held key repeats its keydown — never a second start
  for (let i = 0; i < 3; i++) await page.evaluate(() => document.dispatchEvent(
    new KeyboardEvent("keydown", { key: " ", code: "Space", repeat: true, bubbles: true })));
  await expect.poll(async () => (await starts()).length).toBe(1);
  await page.waitForTimeout(300);
  expect((await starts()).length).toBe(1);
  await page.keyboard.up("Space");
  await expect(dialog(page)).toBeVisible();
});

test("Run from line: the entry ask for the frozen job is answered with `unchecked`; its sequence's status ends the attempt even before the reply", async ({ page }) => {
  await ready(page, { machine: { runFromLine: true, rflSpindleDir: "off" } });
  await ctl({ op: "startPolicy", policy: { ask: { reason: "run_from_line", verified: true, why: null, offers: ["unchecked"] },
                                           sequence: true, sequenceStatus: "before" } });
  await page.locator(".codeLine").nth(2).click();
  await page.getByRole("button", { name: "Start L3", exact: true }).click();
  const rfl = page.locator(".dialog").filter({ hasText: /Run from line/i }).first();
  await expect(rfl).toBeVisible();
  const go = rfl.getByRole("button", { name: /^Run from Line/ }).first();
  await hold(page, go);
  await expect.poll(async () => (await starts("auto_run")).length).toBe(2);
  const [ask, consent] = await starts("auto_run");
  expect(ask!.consent).toBeUndefined();
  expect(consent!.consent?.kind).toBe("unchecked");
  expect(consent!.attempt).toBe(ask!.attempt);
  expect(consent!.line).toBe(ask!.line);
  await expect(dialog(page), "no second question for the run from line").toHaveCount(0);
});
