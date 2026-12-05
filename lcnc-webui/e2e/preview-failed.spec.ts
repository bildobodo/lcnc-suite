// M1 (machine day 2026-12-05): a preview parse that failed — no progress
// for the stall time, a work bound reached, the worker failed — is not tried
// again until an input changes or the program is reloaded. The page names it
// in the banner with the bound or the phase the gateway reported (never "an
// endless loop"), says the way out, and logs each failed attempt ONCE.
import { test, expect } from "./test";
import { ctl, MOCK, expectArmed } from "./ctl";

const FAILED = { program_id: "e.5", file: "big.ngc", why: "cap", detail: "path over 20000000 segments", job: 7 };

test("a failed preview: the banner names the bound and the way out, the protocol has it once", async ({ page }) => {
  await page.goto(MOCK);
  await expectArmed(page);
  const banner = page.locator(".statusBanner .bannerContent");
  await ctl({ op: "status_delta", envelope: { preview_failed: FAILED }, data: {} });
  await expect(banner).toContainText("Preview stopped — path over 20000000 segments — reload to retry");
  await expect(banner.locator(".bannerWarn")).toHaveAttribute("title", /not tried again until the program, the tool table, the offsets or the limits change/);
  // the standing failure rides every frame: still one protocol entry
  await ctl({ op: "status_delta", data: {} });
  await ctl({ op: "status_delta", data: {} });
  await page.locator(".statusBanner .bannerContent").click();
  const dialog = page.getByRole("dialog", { name: /Messages/ });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText("Preview stopped — big.ngc: path over 20000000 segments", { exact: false })).toHaveCount(1);
  await dialog.getByRole("button", { name: /Close/ }).first().click();
  // an input changed, the gateway tried again and the key is gone: no banner
  await ctl({ op: "status_delta", envelope: { preview_failed: null }, data: {} });
  await expect(banner).not.toContainText("Preview stopped");
});

test("a running re-parse outranks the standing failure line", async ({ page }) => {
  await page.goto(MOCK);
  await expectArmed(page);
  await ctl({ op: "status_delta", envelope: { preview_failed: { ...FAILED, why: "stalled", detail: "no progress for 61 s (decimate)" } }, data: {} });
  await expect(page.locator(".statusBanner .bannerContent")).toContainText("no progress for 61 s (decimate)");
  // both ride EVERY frame (the envelope), as the gateway sends them while the re-parse runs
  await ctl({ op: "status_delta", data: {}, envelope: {
    preview_failed: { ...FAILED, detail: "no progress for 61 s (decimate)" },
    preview_refresh: { reason: "file", file: "big.ngc", program_id: "e.5", phase: "running", first: false,
                       expected_ms: 1000, started_ms: Date.now(), job: 8, queued: false, superseded: 0 } } });
  await expect(page.locator(".bannerProgress")).toContainText("Re-parsing");
  await ctl({ op: "status_delta", data: {}, envelope: { preview_failed: null, preview_refresh: null } });
});
