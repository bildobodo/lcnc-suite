// M1 (Codex R585 MT-I95): after the active load's re-parse FAILED, the path
// on screen is an older publication — it stays drawn but muted (stale), its
// check is not current, and no simulation of it starts until a parse
// publishes or the program is reloaded. Codex's counter-probe of R585 as the
// regression case.
import { test, expect } from "./test";
import { encode } from "@msgpack/msgpack";
import { ctl } from "./ctl";
import { openLayout, PROFILES, VIEWPORTS } from "./layout-fixtures";
import { fulfillPreview, publishFile, routeText, loadOf } from "./programFixture";

test("a failed re-parse keeps the old path stale and the simulation closed", async ({ page, context }) => {
  const file = "/r585.ngc";
  const body = Buffer.from(encode({ file, preview_schema: 11,
    feed: [[0, 0, -1], [30, 0, -1], [30, 30, -1]], feed_lines: [1, 2, 3], feed_seq: [1, 2, 3],
    feed_tcum: new Uint8Array(new Float32Array([0, 2, 4]).buffer),
    rapid: [], violations: [], violations_total: 0 }));
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body }));
  await routeText(context, "G1 X0 Y0 Z-1 F1000\nG1 X30\nG1 Y30\nM2\n");
  await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "status_delta", data: { active_file: file, is_enabled: false, enabled: false,
    g5x_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], g92_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], tool_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0],
    rotation_xy: 0, joint_pos: [0, 0, 0], actual_position: [0, 0, 0] } });
  await publishFile(file, 585);
  const basis = () => page.evaluate(() => window.__viewerDiag?.getPathBasis?.());
  await expect.poll(async () => !!(await basis())?.drawn).toBe(true);
  await expect.poll(async () => (await basis())?.stale).toBe(false);
  const program_id = loadOf(file).id;
  await ctl({ op: "status_delta", data: {}, envelope: { preview_refresh: { reason: "reparse", file: "r585.ngc",
    program_id, phase: "running", first: false, expected_ms: 1000, started_ms: Date.now(), job: 7, queued: false, superseded: 0 } } });
  await expect.poll(async () => (await basis())?.stale).toBe(true);
  await ctl({ op: "status_delta", data: {}, envelope: { preview_refresh: null, preview_failed: { program_id,
    file: "r585.ngc", why: "cap", detail: "path over 2000 segments", job: 7 } } });
  await expect(page.locator(".statusBanner .bannerContent")).toContainText("Preview stopped");
  await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
  expect((await basis())?.stale, "the failed refresh does not restore the old path as current").toBe(true);
  const sim = page.locator(".viewerPane .scrubBar").getByRole("checkbox", { name: "Sim", exact: true });
  await expect(sim, "no simulation of the old publication").toBeDisabled();
  // the failure gone (an input changed, the parse published): current again
  await ctl({ op: "status_delta", data: {}, envelope: { preview_failed: null } });
  await expect.poll(async () => (await basis())?.stale).toBe(false);
  await expect(sim).toBeEnabled();
});
