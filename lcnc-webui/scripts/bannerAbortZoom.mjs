/* global process, setTimeout, clearTimeout, console, document, devicePixelRatio, innerWidth, innerHeight, outerWidth, screen, requestAnimationFrame */
// The banner Abort under REAL browser zoom (Codex R505 Q-C8 / R506 §10 /
// R514 Part 2 / R525: "tatsächlicher Browserzoom an den Engstellen"), in a
// HEADED browser on a display that renders (`xvfb-run`, operator 2026-11-29
// — the VM's own display renders no animation frames for a headed window):
//
// - Chromium: its own default zoom level (the profile preference the zoom
//   menu writes, `partition.default_zoom_level`, 150 % = log(1.5)/log(1.2)).
//   Headless Chromium ignores it (measured: devicePixelRatio 1, innerWidth
//   unchanged). It is NOT the viewport ÷ 1.5 + deviceScaleFactor emulation
//   R505 refused as zoom: the window keeps its device size, the page reports
//   the zoomed CSS width and devicePixelRatio 1.5 because the browser zoomed.
// - Firefox (the PINNED Mozilla Firefox, BiDi — LCNC_FIREFOX): the browser's
//   own scaling, `layout.css.devPixelsPerPx` = 1.5 (its default-zoom content
//   preference had no drivable path, 2026-11-28). Without a window manager
//   its kiosk does nothing and a new window takes 90 % of the screen, so it
//   runs one window per screen of window ÷ 0.9 (measured on Xvfb 2026-11-29:
//   1000×1334 → 900 × 1200, 1423×889 → 1281 × 799.5, 1112×889 → 999 × 799.5);
//   the zoom check below proves the CSS width it got.
//
// Every layout read is trusted only after the page PROVED it renders: two
// animation frames within 2 s and a visible document, checked before each
// read (2026-11-28: a headed window that rendered no frames left Vue's
// out-in transitions on their load-time text while every read was live).
//
// At the choke points — 1280 × 800 (853 CSS px), 1000 × 800 (667 CSS px, the
// narrowest banner), portrait 900 × 1200 (600 CSS px) — for every banner
// state (no status yet, rest, running, paused, E-Stop, trip, all actions),
// and the three helper cases, each on its own by the first operator route
// that works in the window (a dialog + its number keypad: header › Settings,
// else the side pane's Tools; the text keyboard: header › Settings, else the
// MDI line; the number keypad: a Setup field in the strip): the Abort
// present, enabled, whole (13 hit points), at one rect; one press over the
// dialog reaches the mock gateway exactly once. A case no route reaches is
// "not reachable at that zoom" (`unreachable`, with pictures) — a short
// landscape window leaves the side pane and the dialogs' content area a few
// dozen px high. Writes a JSON report (and a picture per case beside it);
// exit 0 only when nothing failed, every read had frames and the zoom was real.
//
//   xvfb-run -a -s "-screen 0 1920x1400x24" node scripts/bannerAbortZoom.mjs [--window 900x1200]… <out.json>
//   LCNC_FIREFOX=$(python3 ../scripts/fetch_firefox.py path) \
//     xvfb-run -a -s "-screen 0 1000x1334x24" node scripts/bannerAbortZoom.mjs --browser firefox --window 900x1200 <out.json>
//
// Not part of the suite (a display is required): run under the heavy lock
// once per package, its report filed with the build.
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, mkdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import WebSocket from "ws";
import { chromium, firefox } from "@playwright/test";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ZOOM = 1.5;
const ALL_WINDOWS = ["1280x800", "1000x800", "900x1200"];

const argv = process.argv.slice(2);
let BROWSER = "chromium";
const wanted = [];
let OUT = null;
for (let i = 0; i < argv.length; i++) {
  if (argv[i] === "--browser") BROWSER = argv[++i];
  else if (argv[i] === "--window") wanted.push(argv[++i]);
  else OUT = argv[i];
}
if (!OUT || !["chromium", "firefox"].includes(BROWSER))
  throw new Error("usage: node scripts/bannerAbortZoom.mjs [--browser chromium|firefox] [--window WxH]… <out.json>");
if (!process.env.DISPLAY) throw new Error("a display is required (xvfb-run -a …): headless ignores the zoom");
const WINDOWS = (wanted.length ? wanted : ALL_WINDOWS).map(s => {
  const [w, h] = s.split("x").map(Number);
  if (!(w > 0 && h > 0)) throw new Error(`a window is WxH: ${s}`);
  return { name: s, w, h };
});
if (BROWSER === "firefox" && WINDOWS.length !== 1)
  throw new Error("Firefox: one --window per run, on a screen of window ÷ 0.9 (its new window takes 90 %)");
const FIREFOX = process.env.LCNC_FIREFOX;
if (BROWSER === "firefox" && !FIREFOX) throw new Error("LCNC_FIREFOX names no Firefox binary (scripts/fetch_firefox.py path)");
const PICS = OUT.replace(/\.json$/, "") + "-pics";
mkdirSync(PICS, { recursive: true });

const PORT = 4590 + Math.floor(Math.random() * 9);
const MOCK = `http://127.0.0.1:${PORT}/`;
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
/** The page renders: two animation frames within 2 s, the document visible. */
function framed(page) {
  return page.evaluate(() => new Promise(res => {
    const t = setTimeout(() => res({ frames: false, visibility: document.visibilityState }), 2000);
    requestAnimationFrame(() => requestAnimationFrame(() => {
      clearTimeout(t);
      res({ frames: document.visibilityState === "visible", visibility: document.visibilityState });
    }));
  }));
}
/** The side pane's tab: its tab button, or — a narrow pane — its select. */
async function sideTab(page, id, name) {
  const select = page.getByRole("combobox", { name: "Side panel", exact: true });
  if (await select.isVisible()) await select.selectOption(id);
  else await page.getByRole("tab", { name, exact: true }).click({ timeout: 10_000 });
}
/** The Abort read — only after the page proved it renders. */
async function whole(page) {
  const f = await framed(page);
  if (!f.frames) return { ok: false, why: `no frames (${f.visibility}) — the read is not trusted`, rect: null, disabled: true, frames: false };
  const r = await page.evaluate(() => {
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
    return { ok: bad.length === 0, why: bad.slice(0, 3).join(" "), rect, disabled: e.disabled,
      banner: document.querySelector(".statusBanner .bannerContent")?.textContent?.trim().slice(0, 60) };
  });
  return { ...r, frames: true };
}
async function load(page, { withhold = false } = {}) {
  await ctl({ op: "reset" });
  if (withhold) await ctl({ op: "withholdStatus", on: true });
  await page.goto(MOCK);
  await page.waitForSelector(withhold ? ".statusBanner [data-banner-abort]" : "input.setupInput", { timeout: 30_000 });
}

/** One window: the zoom proven, every banner state, the three helpers. */
async function measure(page, win, report) {
  const fail = (s) => report.fail.push(`${BROWSER} ${win.name}: ${s}`);
  const rows = [];
  // no status of this connection yet: WAITING FOR MACHINE STATUS
  await load(page, { withhold: true });
  const metrics = await page.evaluate(() => ({ dpr: devicePixelRatio, innerWidth, innerHeight, outerWidth,
    screen: [screen.width, screen.height], visibility: document.visibilityState }));
  Object.assign(metrics, await framed(page));
  if (!metrics.frames) fail(`the window renders no frames (${metrics.visibility}) — nothing below is trusted`);
  // the zoom is the browser's: devicePixelRatio 1.5 and the CSS width the
  // device window ÷ 1.5 (± 2 px for a scrollbar or a border)
  const real = Math.abs(metrics.dpr - ZOOM) < 0.01 && Math.abs(metrics.innerWidth * ZOOM - win.w) <= 2 * ZOOM + 24;
  if (!real) fail(`not zoomed as asked ${JSON.stringify(metrics)}`);
  await page.waitForFunction(() => document.querySelector(".statusBanner .bannerContent")?.textContent?.includes("WAITING FOR MACHINE STATUS"),
    null, { timeout: 10_000 }).catch(() => fail("the no-status banner never showed"));
  rows.push({ state: "nostatus", ...(await whole(page)) });
  await ctl({ op: "withholdStatus", on: false });
  for (const s of ["rest", "running", "paused", "estop", "trip", "all-actions"]) {
    await state(page, s);
    rows.push({ state: s, ...(await whole(page)) });
  }
  const pic = async (name) => page.screenshot({ path: path.join(PICS, `${BROWSER}-${win.name}-${name}.png`) }).catch(() => {});
  // The helper cases, EACH ON ITS OWN (a fresh load at rest), each reached by
  // the first route an operator has that works in this window: a short
  // landscape window at 150 % leaves the side pane (and the content area the
  // dialogs live in) a few dozen px high. No route = "not reachable at that
  // zoom" (named, with a picture) — never forced, never a fail of the Abort.
  const click = (loc) => loc.click({ timeout: 5_000 });
  const settings = async (tab) => {
    await click(page.getByRole("button", { name: "Settings", exact: true }));
    const dlg = page.getByRole("dialog", { name: /Settings/ });
    await dlg.waitFor({ timeout: 5_000 });
    await click(dlg.getByRole("tab", { name: tab, exact: true }));
    return dlg;
  };
  const CASES = [
    { name: "dialog+keypad", helper: ".nkStrip", press: true, routes: [
      ["header › Settings › Machine › Default Spindle Speed (run from line on)", async () => {
        await ctl({ op: "raw", frame: { type: "settings_init", settings: { machine: { runFromLine: true } } } });
        const dlg = await settings("Machine");
        await click(dlg.getByLabel(/Default Spindle Speed/));
      }],
      ["side pane › Tools › More › New › Tool #", async () => {
        await sideTab(page, "tools", "Tools");
        const more = page.locator(".toolsHead").getByRole("button", { name: /^More\b/ });
        await click(more);
        await click(page.locator(`[id="${await more.getAttribute("aria-controls")}"]`).getByRole("button", { name: "New", exact: true }));
        await click(page.locator(".editDialog input.inputField").first());
      }],
    ] },
    { name: "text-keyboard", helper: ".tkStrip", routes: [
      ["header › Settings › Machine › Spindle Load HAL Pin", async () => {
        const dlg = await settings("Machine");
        await click(dlg.getByPlaceholder("e.g. spindle-load-conv.load-percentage"));
      }],
      ["side pane › MDI › the MDI line", async () => {
        await sideTab(page, "mdi", "MDI");
        await click(page.locator(".mdiInput"));
      }],
    ] },
    { name: "number-keypad", helper: ".nkStrip", routes: [
      ["strip › Setup › the first axis field", async () => { await click(page.locator("input.setupInput").first()); }],
    ] },
  ];
  for (const c of CASES) {
    const tried = [];
    let reached = null;
    for (const [route, go] of c.routes) {
      await load(page);
      await state(page, "rest");
      try {
        await go();
        await page.locator(c.helper).waitFor({ timeout: 5_000 });
        reached = route;
        break;
      } catch (e) {
        const pname = `${c.name}-unreachable-${tried.length + 1}`;
        await pic(pname);
        tried.push(`${route}: ${String(e).split("\n")[0].slice(0, 120)} (${pname}.png)`);
      }
    }
    if (!reached) {
      report.unreachable.push({ window: win.name, browser: BROWSER, cssHeight: metrics.innerHeight, case: c.name, tried });
      continue;
    }
    rows.push({ state: c.name, route: reached, ...(await whole(page)) });
    await pic(c.name);
    if (c.press) {
      await ctl({ op: "clearCmds" });
      try {
        await page.locator(".statusBanner [data-banner-abort]").click({ timeout: 10_000 });
        await page.waitForTimeout(400);
        const sent = ((await ctl({ op: "lastCmds" })).cmds ?? []).filter(x => x.cmd === "abort").length;
        if (sent !== 1) fail(`a press over the ${c.name} sent ${sent} aborts`);
      } catch (e) {
        fail(`the Abort could not be pressed over the ${c.name} — ${String(e).split("\n")[0]}`);
      }
    }
  }
  const ref = rows.find(r => r.state === "rest")?.rect;
  for (const r of rows) {
    if (!r.frames) { fail(`${r.state}: ${r.why}`); continue; }
    if (!r.ok) fail(`${r.state}: not whole (${r.why})`);
    if (r.disabled) fail(`${r.state}: disabled`);
    if (JSON.stringify(r.rect) !== JSON.stringify(ref)) fail(`${r.state}: moved ${JSON.stringify(ref)} -> ${JSON.stringify(r.rect)}`);
  }
  report.windows.push({ ...win, metrics, real, rows });
}

const report = { browser: BROWSER, zoom: ZOOM, windows: [], fail: [], unreachable: [],
  method: BROWSER === "chromium" ? "Chromium headed, profile default_zoom_level = 150 %"
    : "the pinned Firefox headed (BiDi), layout.css.devPixelsPerPx = 1.5, its window 90 % of a screen of window ÷ 0.9",
  display: process.env.DISPLAY };
const udd = mkdtempSync(path.join(tmpdir(), "abort-zoom-"));
try {
  if (BROWSER === "chromium") {
    for (const win of WINDOWS) {
      rmSync(udd, { recursive: true, force: true });
      mkdirSync(path.join(udd, "Default"), { recursive: true });
      writeFileSync(path.join(udd, "Default/Preferences"),
        JSON.stringify({ partition: { default_zoom_level: { x: Math.log(ZOOM) / Math.log(1.2) } } }));
      const ctx = await chromium.launchPersistentContext(udd, { headless: false, viewport: null,
        args: [`--window-size=${win.w},${win.h}`, "--window-position=0,0", "--disable-backgrounding-occluded-windows",
               "--disable-renderer-backgrounding", "--disable-background-timer-throttling"] });
      const page = ctx.pages()[0] ?? await ctx.newPage();
      try { await measure(page, win, report); } finally { await ctx.close(); }
    }
  } else {
    const win = WINDOWS[0];
    const browser = await firefox.launch({ channel: "moz-firefox", executablePath: FIREFOX, headless: false,
      args: ["--kiosk"], firefoxUserPrefs: { "layout.css.devPixelsPerPx": String(ZOOM) } });
    try {
      const ctx = await browser.newContext({ viewport: null });
      const page = await ctx.newPage();
      await measure(page, win, report);
    } finally { await browser.close(); }
  }
} catch (e) {
  report.fail.push(`${BROWSER}: the run ended early — ${String(e).split("\n")[0]}`);
} finally {
  rmSync(udd, { recursive: true, force: true });
  mock.stdin.end();
}
writeFileSync(OUT, JSON.stringify(report, null, 1));
console.log(JSON.stringify({ fail: report.fail, unreachable: report.unreachable.map(u => `${u.window} ${u.case}`),
  windows: report.windows.map(w => ({ name: w.name, metrics: w.metrics, real: w.real })) }));
process.exit(report.fail.length ? 1 : 0);
