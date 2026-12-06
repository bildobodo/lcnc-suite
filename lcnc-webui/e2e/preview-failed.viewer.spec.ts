// M1 (Codex R585 MT-I95): after the active load's re-parse FAILED, the path
// on screen is an older publication — it stays drawn but muted (stale), its
// check is not current, and no simulation of it starts until a parse
// publishes or the program is reloaded. Codex's counter-probe of R585 as the
// regression case.
import { test, expect } from "./test";
import { encode } from "@msgpack/msgpack";
import { ctl } from "./ctl";
import { openLayout, PROFILES, VIEWPORTS } from "./layout-fixtures";
import { fulfillPreview, publishFile, routeText, loadOf, loadStatus } from "./programFixture";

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
    file: "r585.ngc", why: "cap", detail: "path over 2000 segments", job: 7, version: 585 } } });
  await expect(page.locator(".statusBanner .bannerContent")).toContainText("Preview stopped");
  await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
  expect((await basis())?.stale, "the failed refresh does not restore the old path as current").toBe(true);
  const sim = page.locator(".viewerPane .scrubBar").getByRole("checkbox", { name: "Sim", exact: true });
  await expect(sim, "no simulation of the old publication").toBeDisabled();
  // a new attempt is allowed (a Reparse, a changed input): the lock goes, but
  // the shown publication stays the one the attempt failed to replace (R586)
  await ctl({ op: "status_delta", data: {}, envelope: { preview_failed: null,
    preview_invalid: { program_id, version: 585 } } });
  await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
  expect((await basis())?.stale, "a new attempt is no publication").toBe(true);
  await expect(sim).toBeDisabled();
  // a new publication replaces it: current again
  await publishFile(file, 586);
  await ctl({ op: "status_delta", data: {}, envelope: { preview_invalid: null } });
  await expect.poll(async () => (await basis())?.stale).toBe(false);
  await expect(sim).toBeEnabled();
});

test("a failure ends a running simulation of the old publication (R586 MT-I95 A)", async ({ page, context }) => {
  const file = "/r586.ngc";
  const body = Buffer.from(encode({ file, preview_schema: 11,
    feed: [[0, 0, -1], [30, 0, -1], [30, 30, -1]], feed_lines: [1, 2, 3], feed_seq: [1, 2, 3],
    feed_tcum: new Uint8Array(new Float32Array([0, 20, 40]).buffer),
    rapid: [], violations: [], violations_total: 0 }));
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body }));
  await routeText(context, "G1 X0 Y0 Z-1 F10\nG1 X30\nG1 Y30\nM2\n");
  await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "status_delta", data: { active_file: file, is_enabled: false, enabled: false,
    g5x_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], g92_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], tool_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0],
    rotation_xy: 0, joint_pos: [0, 0, 0], actual_position: [0, 0, 0] } });
  await publishFile(file, 600);
  const basis = () => page.evaluate(() => window.__viewerDiag?.getPathBasis?.());
  await expect.poll(async () => !!(await basis())?.drawn).toBe(true);   // drawn first: "not stale" holds with nothing drawn too
  await expect.poll(async () => (await basis())?.stale).toBe(false);
  const bar = page.locator(".viewerPane .scrubBar");
  const sim = bar.getByRole("checkbox", { name: "Sim", exact: true });
  await sim.check();
  await expect(sim).toBeChecked();
  await bar.getByRole("button", { name: /Play the program/ }).click();
  await expect(bar.getByRole("button", { name: "Pause playback" })).toBeVisible();
  const program_id = loadOf(file).id;
  await ctl({ op: "status_delta", data: {}, envelope: { preview_failed: { program_id,
    file: "r586.ngc", why: "stalled", detail: "no progress for 61 s (decimate)", job: 9, version: 600 } } });
  await expect(sim, "the simulation of the old publication ended").not.toBeChecked();
  await expect(bar.getByRole("button", { name: "Pause playback" })).toHaveCount(0);
});

test("old bytes still on screen stay invalid while the replacement fetches, and when its download fails (Codex R587)", async ({ page, context }) => {
  const file = "/r587.ngc";
  const body = Buffer.from(encode({ file, preview_schema: 11, feed: [[0, 0, -1], [30, 0, -1], [30, 30, -1]],
    feed_lines: [1, 2, 3], feed_seq: [1, 2, 3], feed_tcum: new Uint8Array(new Float32Array([0, 200, 400]).buffer),
    rapid: [], violations: [], violations_total: 0 }));
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body }));
  await routeText(context, "G1 X0 Y0 Z-1 F1000\nG1 X30\nG1 Y30\nM2\n");
  await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "status_delta", data: { active_file: file, is_enabled: false, enabled: false,
    g5x_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], g92_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], tool_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0],
    rotation_xy: 0, joint_pos: [0, 0, 0], actual_position: [0, 0, 0] } });
  await publishFile(file, 586);
  const basis = () => page.evaluate(() => window.__viewerDiag?.getPathBasis?.());
  await expect.poll(async () => !!(await basis())?.drawn).toBe(true);   // drawn first: "not stale" holds with nothing drawn too
  await expect.poll(async () => (await basis())?.stale).toBe(false);
  const program_id = loadOf(file).id;
  const sim = page.locator(".viewerPane .scrubBar").getByRole("checkbox", { name: "Sim", exact: true });
  await ctl({ op: "status_delta", data: {}, envelope: { preview_refresh: null, preview_failed: { program_id,
    file: "r587.ngc", why: "cap", detail: "path over 2000 segments", job: 7, version: 586 }, preview_invalid: { program_id, version: 586 } } });
  await expect.poll(async () => (await basis())?.stale).toBe(true);
  await expect(sim).toBeDisabled();
  let release!: () => void;
  let gotRequest!: () => void;
  const arrived = new Promise<void>(r => { gotRequest = r; });
  const held = new Promise<void>(r => { release = r; });
  await context.route(/\/preview\?v=587&/, async r => {
    gotRequest();
    await held;
    await r.fulfill({ status: 503, contentType: "text/plain", body: "replacement unavailable" });
  });
  try {
    // the server published 587 and dropped its markers; this page still shows 586
    await ctl({ op: "status_delta", data: {}, envelope: { preview_failed: null, preview_invalid: null } });
    await publishFile(file, 587);
    await arrived;
    await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
    expect((await basis())?.stale, "586 stays invalid while 587 is fetched").toBe(true);
    await expect(sim).toBeDisabled();
    const error = page.waitForEvent("console", m => m.type() === "error" && m.text().includes("preview load failed"));
    release();
    await error;
    await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
    expect((await basis())?.stale, "a failed download validates nothing").toBe(true);
    await expect(sim).toBeDisabled();
  } finally { release(); }
});

test("a verify-same bound to the shown version makes it current again (Codex R587)", async ({ page, context }) => {
  const file = "/r588.ngc";
  const body = Buffer.from(encode({ file, preview_schema: 11, feed: [[0, 0, -1], [30, 0, -1]], feed_lines: [1, 2],
    feed_seq: [1, 2], feed_tcum: new Uint8Array(new Float32Array([0, 2]).buffer), rapid: [], violations: [], violations_total: 0 }));
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body }));
  await routeText(context, "G1 X0 Y0 Z-1 F1000\nG1 X30\nM2\n");
  await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "status_delta", data: { active_file: file, is_enabled: false, enabled: false,
    g5x_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], g92_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], tool_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0],
    rotation_xy: 0, joint_pos: [0, 0, 0], actual_position: [0, 0, 0] } });
  await publishFile(file, 600);
  const basis = () => page.evaluate(() => window.__viewerDiag?.getPathBasis?.());
  await expect.poll(async () => !!(await basis())?.drawn).toBe(true);   // drawn first: "not stale" holds with nothing drawn too
  await expect.poll(async () => (await basis())?.stale).toBe(false);
  const program_id = loadOf(file).id;
  await ctl({ op: "status_delta", data: {}, envelope: { preview_failed: { program_id, file: "r588.ngc", why: "failed",
    detail: "the parse worker ended with 3", job: 3, version: 600 }, preview_invalid: { program_id, version: 600 } } });
  await expect.poll(async () => (await basis())?.stale).toBe(true);
  // a verify-same for ANOTHER version releases nothing
  await ctl({ op: "status_delta", data: {}, envelope: { preview_failed: null, preview_invalid: null,
    preview_revalidated: { program_id, version: 599 } } });
  await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
  expect((await basis())?.stale).toBe(true);
  await ctl({ op: "status_delta", data: {}, envelope: { preview_revalidated: { program_id, version: 600 } } });
  await expect.poll(async () => (await basis())?.stale).toBe(false);
});

test("a replacement adopted before the status that still names the old failure is current (Codex R588)", async ({ page, context }) => {
  const file = "/r589.ngc";
  const body = Buffer.from(encode({ file, preview_schema: 11, feed: [[0, 0, -1], [30, 0, -1], [30, 30, -1]],
    feed_lines: [1, 2, 3], feed_seq: [1, 2, 3], feed_tcum: new Uint8Array(new Float32Array([0, 200, 400]).buffer),
    rapid: [], violations: [], violations_total: 0 }));
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body }));
  await routeText(context, "G1 X0 Y0 Z-1 F1000\nG1 X30\nG1 Y30\nM2\n");
  await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "status_delta", data: { active_file: file, is_enabled: false, enabled: false,
    g5x_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], g92_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], tool_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0],
    rotation_xy: 0, joint_pos: [0, 0, 0], actual_position: [0, 0, 0] } });
  await publishFile(file, 586);
  const basis = () => page.evaluate(() => window.__viewerDiag?.getPathBasis?.());
  await expect.poll(async () => !!(await basis())?.drawn).toBe(true);   // drawn first: "not stale" holds with nothing drawn too
  await expect.poll(async () => (await basis())?.stale).toBe(false);
  const program_id = loadOf(file).id;
  const sim = page.locator(".viewerPane .scrubBar").getByRole("checkbox", { name: "Sim", exact: true });
  await ctl({ op: "status_delta", data: {}, envelope: { preview_refresh: null, preview_failed: { program_id,
    file: "r589.ngc", why: "cap", detail: "path over 2000 segments", job: 7, version: 586 }, preview_invalid: { program_id, version: 586 } } });
  await expect.poll(async () => (await basis())?.stale).toBe(true);
  // the replacement overtakes the status that still names the old failure
  await publishFile(file, 587);
  await expect.poll(async () => JSON.parse((await basis())?.drawn ?? "[]")[1]).toBe(587);
  await expect.poll(async () => (await basis())?.stale, "587 is not 586's failure").toBe(false);
  await ctl({ op: "status_delta", data: {}, envelope: { preview_failed: null, preview_invalid: null } });
  await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
  expect((await basis())?.stale, "and stays current after the clean status").toBe(false);
  await expect(sim).toBeEnabled();
});

test("a load's first failed parse marks nothing; its later first success is current (Codex R588)", async ({ page, context }) => {
  const file = "/r590.ngc";
  const body = Buffer.from(encode({ file, preview_schema: 11, feed: [[0, 0, -1], [30, 0, -1]], feed_lines: [1, 2],
    feed_seq: [1, 2], feed_tcum: new Uint8Array(new Float32Array([0, 2]).buffer), rapid: [], violations: [], violations_total: 0 }));
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body }));
  await routeText(context, "G1 X0 Y0 Z-1 F1000\nG1 X30\nM2\n");
  await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "status_delta", data: { active_file: file, is_enabled: false, enabled: false,
    g5x_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], g92_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], tool_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0],
    rotation_xy: 0, joint_pos: [0, 0, 0], actual_position: [0, 0, 0] } });
  const program_id = loadOf(file).id;
  // the first parse failed: nothing published, no version named
  await ctl({ op: "status_delta", data: {}, envelope: { preview_failed: { program_id, file: "r590.ngc", why: "stalled",
    detail: "no progress for 61 s (read)", job: 1, version: null } } });
  await expect(page.locator(".statusBanner .bannerContent")).toContainText("Preview stopped");
  // a later attempt publishes before the status drops the old failure
  await publishFile(file, 700);
  const basis = () => page.evaluate(() => window.__viewerDiag?.getPathBasis?.());
  await expect.poll(async () => !!(await basis())?.drawn).toBe(true);
  await expect.poll(async () => (await basis())?.stale, "the first success is current").toBe(false);
  await ctl({ op: "status_delta", data: {}, envelope: { preview_failed: null } });
  await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
  expect((await basis())?.stale).toBe(false);
});

test("a failed refresh also invalidates a page still behind the affected publication (Codex R589)", async ({ page, context }) => {
  const file = "/r591.ngc";
  const body = Buffer.from(encode({ file, preview_schema: 11, feed: [[0, 0, -1], [30, 0, -1], [30, 30, -1]],
    feed_lines: [1, 2, 3], feed_seq: [1, 2, 3], feed_tcum: new Uint8Array(new Float32Array([0, 200, 400]).buffer),
    rapid: [], violations: [], violations_total: 0 }));
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body }));
  await routeText(context, "G1 X0 Y0 Z-1 F1000\nG1 X30\nG1 Y30\nM2\n");
  await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "status_delta", data: { active_file: file, is_enabled: false, enabled: false,
    g5x_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], g92_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], tool_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0],
    rotation_xy: 0, joint_pos: [0, 0, 0], actual_position: [0, 0, 0] } });
  await publishFile(file, 586);
  const basis = () => page.evaluate(() => window.__viewerDiag?.getPathBasis?.());
  await expect.poll(async () => !!(await basis())?.drawn).toBe(true);   // drawn first: "not stale" holds with nothing drawn too
  await expect.poll(async () => (await basis())?.stale).toBe(false);
  const program_id = loadOf(file).id;
  const sim = page.locator(".viewerPane .scrubBar").getByRole("checkbox", { name: "Sim", exact: true });
  let release!: () => void;
  let gotRequest!: () => void;
  const arrived = new Promise<void>(r => { gotRequest = r; });
  const held = new Promise<void>(r => { release = r; });
  await context.route(/\/preview\?v=587&/, async r => {
    gotRequest(); await held;
    await r.fulfill({ status: 503, contentType: "text/plain", body: "replacement unavailable" });
  });
  try {
    // 587 published on the server; this page's download of it is held: 586 drawn
    await publishFile(file, 587);
    await arrived;
    await expect.poll(async () => JSON.parse((await basis())?.drawn ?? "[]")[1]).toBe(586);
    // the next refresh fails replacing SERVER publication 587
    await ctl({ op: "status_delta", data: {}, envelope: { preview_refresh: null, preview_failed: { program_id,
      file: "r591.ngc", why: "stalled", detail: "no progress for 61 s (read)", job: 8, version: 587 },
      preview_invalid: { program_id, version: 587 } } });
    await expect(page.locator(".statusBanner .bannerContent")).toContainText("Preview stopped");
    await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
    expect((await basis())?.stale, "an even older publication is not current").toBe(true);
    await expect(sim).toBeDisabled();
    const error = page.waitForEvent("console", m => m.type() === "error" && m.text().includes("preview load failed"));
    release(); await error;
    // the lock gone too: no replacement on this page, 586 stays invalid
    await ctl({ op: "status_delta", data: {}, envelope: { preview_failed: null, preview_invalid: null } });
    await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
    expect((await basis())?.stale, "obsolete bytes stay invalid").toBe(true);
    await expect(sim).toBeDisabled();
  } finally { release(); }
});

for (const showInitial of [true, false]) {
  test(`an affected version arriving late stays invalid after the clean status; its replacement is current (Codex R590, initial ${showInitial ? "586" : "none"})`, async ({ page, context }) => {
    const file = `/r592${showInitial ? "a" : "b"}.ngc`;
    const body = Buffer.from(encode({ file, preview_schema: 11, feed: [[0, 0, -1], [30, 0, -1], [30, 30, -1]],
      feed_lines: [1, 2, 3], feed_seq: [1, 2, 3], feed_tcum: new Uint8Array(new Float32Array([0, 200, 400]).buffer),
      rapid: [], violations: [], violations_total: 0 }));
    await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body }));
    await routeText(context, "G1 X0 Y0 Z-1 F1000\nG1 X30\nG1 Y30\nM2\n");
    await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === "desktop")!);
    await ctl({ op: "status_delta", data: { active_file: file, is_enabled: false, enabled: false,
      g5x_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], g92_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], tool_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0],
      rotation_xy: 0, joint_pos: [0, 0, 0], actual_position: [0, 0, 0] } });
    const basis = () => page.evaluate(() => window.__viewerDiag?.getPathBasis?.());
    const drawnVersion = async () => JSON.parse((await basis())?.drawn ?? "[]")[1];
    if (showInitial) {
      await publishFile(file, 586);
      await expect.poll(async () => !!(await basis())?.drawn).toBe(true);
      await expect.poll(async () => (await basis())?.stale).toBe(false);
    }
    const program_id = loadOf(file).id;
    const sim = page.locator(".viewerPane .scrubBar").getByRole("checkbox", { name: "Sim", exact: true });
    let release!: () => void;
    let gotRequest!: () => void;
    const arrived = new Promise<void>(r => { gotRequest = r; });
    const held = new Promise<void>(r => { release = r; });
    await context.route(/\/preview\?v=587&/, async r => {
      gotRequest(); await held;
      await fulfillPreview(r, { contentType: "application/octet-stream", body });   // correct 587 bytes, late
    });
    try {
      await publishFile(file, 587);
      await arrived;
      // a refresh fails replacing 587 while this page's 587 is still pending
      await ctl({ op: "status_delta", data: {}, envelope: { preview_refresh: null, preview_failed: { program_id,
        file: "r592.ngc", why: "failed", detail: "the parse worker ended with 3", job: 8, version: 587 },
        preview_invalid: { program_id, version: 587 } } });
      await expect(page.locator(".statusBanner .bannerContent")).toContainText("Preview stopped");
      if (showInitial) await expect.poll(async () => (await basis())?.stale).toBe(true);
      // 588 published on the server: its markers gone, its announcement not here yet
      await ctl({ op: "status_delta", data: {}, envelope: { preview_failed: null, preview_invalid: null } });
      release();
      await expect.poll(drawnVersion).toBe(587);
      await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
      expect((await basis())?.stale, "587 was reported invalid; arriving late revalidates nothing").toBe(true);
      await expect(sim).toBeDisabled();
      // the replacement adopted: current
      await publishFile(file, 588);
      await expect.poll(drawnVersion).toBe(588);
      await expect.poll(async () => (await basis())?.stale).toBe(false);
      await expect(sim).toBeEnabled();
    } finally { release(); }
  });
}

test("another program's path while the new load's first parse fails is not current (the machine day's case)", async ({ page, context }) => {
  const fileA = "/r593a.ngc", fileB = "/r593b.ngc";
  const body = Buffer.from(encode({ file: fileA, preview_schema: 11, feed: [[0, 0, -1], [30, 0, -1]], feed_lines: [1, 2],
    feed_seq: [1, 2], feed_tcum: new Uint8Array(new Float32Array([0, 2]).buffer), rapid: [], violations: [], violations_total: 0 }));
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body }));
  await routeText(context, "G1 X0 Y0 Z-1 F1000\nG1 X30\nM2\n");
  await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "status_delta", data: { active_file: fileA, is_enabled: false, enabled: false,
    g5x_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], g92_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], tool_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0],
    rotation_xy: 0, joint_pos: [0, 0, 0], actual_position: [0, 0, 0] } });
  await publishFile(fileA, 800);
  const basis = () => page.evaluate(() => window.__viewerDiag?.getPathBasis?.());
  await expect.poll(async () => !!(await basis())?.drawn).toBe(true);
  await expect.poll(async () => (await basis())?.stale).toBe(false);
  const sim = page.locator(".viewerPane .scrubBar").getByRole("checkbox", { name: "Sim", exact: true });
  // B is loaded; its first parse fails — nothing of B was ever published
  const b = loadOf(fileB);
  await ctl({ op: "status_delta", data: loadStatus(b), envelope: { preview_failed: { program_id: b.id,
    file: "r593b.ngc", why: "stalled", detail: "no progress for 61 s (read)", job: 1, version: null } } });
  await expect(page.locator(".statusBanner .bannerContent")).toContainText("Preview stopped");
  await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
  if ((await basis())?.drawn) expect((await basis())?.stale, "A's path is not B's preview").toBe(true);
  // no simulation of A: the bar is gone with B, or its switch closed
  expect(await sim.count() === 0 || await sim.isDisabled(), "no simulation of another program's path").toBe(true);
});

