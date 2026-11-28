/* global process, setTimeout, clearTimeout, console, document, devicePixelRatio, innerWidth, outerWidth, requestAnimationFrame */
// The banner Abort under REAL browser zoom (Codex R505 Q-C8 / R506 §10 /
// R514 Part 2: "tatsächlicher Browserzoom an den Engstellen"): Chromium's own
// default zoom level (the profile preference the zoom menu writes,
// `partition.default_zoom_level`, 150 % = log(1.5)/log(1.2)) in a HEADED
// browser — headless Chromium ignores it (measured: devicePixelRatio 1,
// innerWidth unchanged), so this needs a display (DISPLAY). It is NOT the
// viewport ÷ 1.5 + deviceScaleFactor emulation R505 refused as zoom: the
// window keeps its device size, the page reports the zoomed CSS width and
// devicePixelRatio 1.5 because the browser zoomed it.
//
// At the choke points — 1280 × 800 (853 CSS px), 1000 × 800 (667 CSS px, the
// narrowest banner), portrait 900 × 1200 (600 CSS px) — for every banner
// state, with a dialog + its keypad, the text keyboard and the number
// keypad: the Abort present, enabled, whole (13 hit points), at one rect;
// one press reaches the mock gateway. Writes a JSON report; exit 0 only when
// every case passed and the zoom was real.
//
//   DISPLAY=:0 node scripts/bannerAbortZoom.mjs <out.json>
//
// Not part of the suite (a display is required): run once per package, its
// report filed with the build. Firefox: no default-zoom path was found that
// a test can drive (see the report's `firefox` field).
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, mkdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import WebSocket from "ws";
import { chromium } from "@playwright/test";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = process.argv[2];
if (!OUT) throw new Error("usage: node scripts/bannerAbortZoom.mjs <out.json>");
if (!process.env.DISPLAY) throw new Error("a display is required: headless Chromium ignores its zoom preference");
const PORT = 4590 + Math.floor(Math.random() * 9);
const MOCK = `http://127.0.0.1:${PORT}/`;
const ZOOM = 1.5;

function ctl(op) {
  return new Promise((resolve, reject) => {
    const c = new WebSocket(`ws://127.0.0.1:${PORT}/ctl`);
    c.once("open", () => c.send(JSON.stringify(op)));
    c.once("message", (d) => { c.close(); resolve(JSON.parse(String(d))); });
    c.once("error", reject);
  });
}

const mock = spawn(process.execPath, [path.join(HERE, "../e2e/mock-gateway.mjs")], {
  env: { ...process.env, MOCK_PORT: String(PORT), MOCK_INSTANCE: "zoom", MOCK_EXIT_ON_STDIN_EOF: "1" },
  stdio: ["pipe", "pipe", "inherit"],
});
await new Promise((resolve, reject) => {
  let out = "";
  const t = setTimeout(() => reject(new Error("mock did not bind")), 10_000);
  mock.stdout.on("data", (d) => { out += d; if (out.includes(`MOCK-BOUND ${PORT}`)) { clearTimeout(t); resolve(); } });
});

const PERMS = Object.fromEntries(["always", "armed", "armEnable", "estopReset", "safety", "setup", "programLoad", "modeManual",
  "modeCoord", "parameterRead", "sourceWrite", "toolTableWrite", "override", "idle", "jog", "zero", "ready", "run",
  "machineFrame", "goZero", "probe", "touchoff", "touchoffRotary", "spindleManual", "spindleStop", "abort", "g30Write",
  "g30Capture"].map(g => [g, true]));
const MESSAGE = "Zoom probe message — a long operator message the banner must hold without moving its Abort";
async function state(page, s) {
  await ctl({ op: "status_delta", envelope: { safety_trip: null }, data: { program_unconfirmed: null } });
  const base = { estop: false, is_estop: false, enabled: true, is_enabled: true, homed: [1, 1, 1], interp_state: 1,
    task_mode: 1, paused: false, permissions: PERMS };
  const run = { ...base, interp_state: 2, task_mode: 2, active_file: "/z.ngc",
    permissions: { ...PERMS, idle: false, ready: false, run: false, pause: true } };
  if (s === "rest") await ctl({ op: "status_delta", armed: true, data: base });
  if (s === "running") await ctl({ op: "status_delta", armed: true, data: run });
  if (s === "paused") await ctl({ op: "status_delta", armed: true, data: { ...run, interp_state: 3, paused: true } });
  if (s === "estop") await ctl({ op: "status_delta", armed: true, data: { ...base, estop: true, is_estop: true, enabled: false, is_enabled: false } });
  if (s === "trip") {
    await ctl({ op: "status_delta", armed: true, envelope: { safety_trip: { reason: "hal_heartbeat_timeout", id: "z-1" } },
      data: { ...base, estop: true, is_estop: true, enabled: false, is_enabled: false } });
    for (let i = 0; i < 3; i++) await ctl({ op: "raw", frame: { type: "reply", cmd: "zoom-probe", ok: false, error: MESSAGE } });
  }
  if (s === "all-actions") {
    await ctl({ op: "status_delta", armed: true, data: { ...base, homed: [0, 0, 0],
      program_unconfirmed: "/home/cnc/linuxcnc/nc_files/a-very-long-program-name-for-the-banner.ngc" } });
    await ctl({ op: "raw", frame: { type: "status_error", error: "probe: LinuxCNC gone" } });
    for (let i = 0; i < 12; i++) await ctl({ op: "raw", frame: { type: "reply", cmd: "zoom-probe", ok: false, error: MESSAGE } });
  }
  await page.waitForTimeout(400);
}
/** The side pane's tab: its tab button, or — a narrow pane — its select. */
async function sideTab(page, id, name) {
  const select = page.getByRole("combobox", { name: "Side panel", exact: true });
  if (await select.isVisible()) await select.selectOption(id);
  else await page.getByRole("tab", { name, exact: true }).click({ timeout: 10_000 });
}
async function whole(page) {
  return page.evaluate(() => {
    const e = document.querySelector(".statusBanner [data-banner-abort]");
    if (!e) return { ok: false, why: "missing", rect: null, disabled: true };
    const r = e.getBoundingClientRect();
    const rect = [r.left, r.top, r.width, r.height].map(v => Math.round(v * 10) / 10);
    const mx = (r.left + r.right) / 2, my = (r.top + r.bottom) / 2, qw = r.width / 4, qh = r.height / 4;
    const pts = [[r.left + 2, my], [r.right - 2, my], [mx, r.top + 2], [mx, r.bottom - 2]];
    for (const x of [mx - qw, mx, mx + qw]) for (const y of [my - qh, my, my + qh]) pts.push([x, y]);
    const bad = [];
    for (const [x, y] of pts) {
      const h = document.elementFromPoint(x, y);
      if (!h || !(h === e || e.contains(h))) bad.push(`${h ? String(h.className || h.tagName).slice(0, 30) : "none"}@${Math.round(x)},${Math.round(y)}`);
    }
    return { ok: bad.length === 0, why: bad.slice(0, 3).join(" "), rect, disabled: e.disabled };
  });
}

const WINDOWS = [{ name: "1280x800", w: 1280, h: 800 }, { name: "1000x800", w: 1000, h: 800 }, { name: "900x1200", w: 900, h: 1200 }];
const report = { method: "Chromium headed, profile default_zoom_level = 150 %", zoom: ZOOM, windows: [], fail: [],
  firefox: "owed: the pinned Firefox's global default zoom is a content preference (content-prefs.sqlite, browser.content.full-zoom); a persistent BiDi profile with it did not come up within 90 s here (2 tries) — not measured" };
const udd = mkdtempSync(path.join(tmpdir(), "abort-zoom-"));
try {
  for (const win of WINDOWS) {
    rmSync(udd, { recursive: true, force: true });
    mkdirSync(path.join(udd, "Default"), { recursive: true });
    writeFileSync(path.join(udd, "Default/Preferences"),
      JSON.stringify({ partition: { default_zoom_level: { x: Math.log(ZOOM) / Math.log(1.2) } } }));
    const ctx = await chromium.launchPersistentContext(udd, { headless: false, viewport: null,
      // a headed window the VM's display does not show is OCCLUDED: Chromium
      // then runs no animation frames — Playwright's stability check (two
      // equal frames) never ends and Vue's out-in transitions stay on their
      // first text (the 2026-11-28 run: clicks timed out, the banner stood
      // at its load-time "DISCONNECTED" while every evaluate read live data)
      args: [`--window-size=${win.w},${win.h}`, "--window-position=0,0", "--disable-backgrounding-occluded-windows",
             "--disable-renderer-backgrounding", "--disable-background-timer-throttling"] });
    const page = ctx.pages()[0] ?? await ctx.newPage();
    await ctl({ op: "reset" });
    await page.goto(MOCK);
    await page.waitForSelector("input.setupInput", { timeout: 20_000 });
    const metrics = await page.evaluate(() => ({ dpr: devicePixelRatio, innerWidth, outerWidth,
      visibility: document.visibilityState }));
    // frames are rendered: two rAFs within 2 s (else every click waits for ever)
    metrics.frames = await page.evaluate(() => new Promise(res => {
      const t = setTimeout(() => res(false), 2000);
      requestAnimationFrame(() => requestAnimationFrame(() => { clearTimeout(t); res(true); }));
    }));
    if (!metrics.frames) report.fail.push(`${win.name}: the window renders no frames (occluded?) — ${metrics.visibility}`);
    const real = Math.abs(metrics.dpr - ZOOM) < 0.01 && metrics.innerWidth < metrics.outerWidth / 1.3;
    if (!real) report.fail.push(`${win.name}: not zoomed ${JSON.stringify(metrics)}`);
    const rows = [];
    for (const s of ["rest", "running", "paused", "estop", "trip", "all-actions"]) {
      await state(page, s);
      rows.push({ state: s, ...(await whole(page)) });
    }
    // a dialog with its number keypad (Tools › New), then the text keyboard (MDI)
    let step = "rest";
    const seen = () => page.evaluate(() => ({ visibility: document.visibilityState,
      banner: document.querySelector(".statusBanner .bannerContent")?.textContent?.trim().slice(0, 80),
      ws: [...document.querySelectorAll("header .pill")].map(p => p.textContent?.trim()).filter(Boolean).slice(0, 4) }));
    report.seen = report.seen ?? {};
    report.seen[`${win.name}/after-states`] = await seen();
    try {
    await state(page, "rest");
    step = "the Tools tab";
    await sideTab(page, "tools", "Tools");
    step = "Tools › More";
    const more = page.locator(".toolsHead").getByRole("button", { name: /^More\b/ });
    await more.click({ timeout: 10_000 });
    step = "More › New";
    await page.locator(`[id="${await more.getAttribute("aria-controls")}"]`).getByRole("button", { name: "New", exact: true }).click({ timeout: 10_000 });
    step = "the dialog's number field";
    await page.locator(".editDialog input.inputField").first().click({ timeout: 10_000 });
    await page.locator(".nkStrip").waitFor({ timeout: 10_000 });
    rows.push({ state: "dialog+keypad", ...(await whole(page)) });
    await ctl({ op: "clearCmds" });
    await page.locator(".statusBanner [data-banner-abort]").click();
    await page.waitForTimeout(400);
    const sent = ((await ctl({ op: "lastCmds" })).cmds ?? []).filter(c => c.cmd === "abort").length;
    if (sent !== 1) report.fail.push(`${win.name}: a press over the dialog sent ${sent} aborts`);
    await page.keyboard.press("Escape");   // E-Stop: leave through a fresh load
    await ctl({ op: "reset" });
    await page.goto(MOCK);
    await page.waitForSelector("input.setupInput", { timeout: 20_000 });
    await state(page, "rest");
    step = "the MDI tab";
    await sideTab(page, "mdi", "MDI");
    step = "the MDI line";
    await page.locator(".mdiInput").click({ timeout: 10_000 });
    await page.locator(".tkStrip").waitFor({ timeout: 10_000 });
    rows.push({ state: "text-keyboard", ...(await whole(page)) });
    await ctl({ op: "reset" });
    await page.goto(MOCK);
    await page.waitForSelector("input.setupInput", { timeout: 20_000 });
    await state(page, "rest");
    step = "a Setup field";
    await page.locator("input.setupInput").first().click({ timeout: 10_000 });
    await page.locator(".nkStrip").waitFor({ timeout: 10_000 });
    rows.push({ state: "number-keypad", ...(await whole(page)) });
    } catch (e) {
      const shot = OUT.replace(/\.json$/, `-${win.name}.png`);
      await page.screenshot({ path: shot }).catch(() => {});
      report.seen[`${win.name}/at-failure`] = await seen().catch(() => null);
      report.fail.push(`${win.name}: the helper cases did not complete at ${step} — ${String(e).split("\n")[0]} (${shot})`);
    }
    const ref = rows[0].rect;
    for (const r of rows) {
      if (!r.ok) report.fail.push(`${win.name}/${r.state}: not whole (${r.why})`);
      if (r.disabled) report.fail.push(`${win.name}/${r.state}: disabled`);
      if (JSON.stringify(r.rect) !== JSON.stringify(ref))
        report.fail.push(`${win.name}/${r.state}: moved ${JSON.stringify(ref)} -> ${JSON.stringify(r.rect)}`);
    }
    report.windows.push({ ...win, metrics, real, rows });
    await ctx.close();
  }
} finally {
  rmSync(udd, { recursive: true, force: true });
  mock.stdin.end();
}
writeFileSync(OUT, JSON.stringify(report, null, 1));
console.log(JSON.stringify({ fail: report.fail, windows: report.windows.map(w => ({ name: w.name, metrics: w.metrics, real: w.real })) }));
process.exit(report.fail.length ? 1 : 0);
