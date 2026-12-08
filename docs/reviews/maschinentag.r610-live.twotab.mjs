// Two-tab camera check against the REAL gateway (LAN sim, loopback).
// Two tabs of ONE browser context (one device profile — camera is a device
// section). Each step: one tab changes the card, the other must follow; the
// settings_changed frames each tab receives are recorded (revision + layout
// fields only — never the hello or any token). Ends with a deliberate return
// to the layout the run started with.
import { createRequire } from "module";
const require = createRequire("/home/cnc/lcnc-suite-cam2/lcnc-webui/package.json");
const { chromium } = require("@playwright/test");
const { decode: mpDecode } = require("@msgpack/msgpack");
const parse = payload => (typeof payload === "string" ? JSON.parse(payload) : mpDecode(new Uint8Array(payload)));
const counts = { A: { recv: 0, decoded: 0 }, B: { recv: 0, decoded: 0 } };
const URL = "http://127.0.0.1:5173/";
const PROFILE = "/home/cnc/claude-work/cam-live/profile";
const t0 = Date.now();
const log = (...a) => console.log(`[${((Date.now() - t0) / 1000).toFixed(2)}s]`, ...a);

const ctx = await chromium.launchPersistentContext(PROFILE, { headless: true, viewport: { width: 1600, height: 1000 } });
const wire = { A: [], B: [] };
function watch(page, name) {
  page.on("websocket", ws => {
    if (!ws.url().includes(":8000/ws")) return;          // the gateway socket only (not Vite's)
    ws.on("framereceived", ({ payload }) => {
      counts[name].recv++;
      let f; try { f = parse(payload); } catch { return; }
      counts[name].decoded++;
      if (f.type === "settings_changed" || f.type === "settings_init") {
        const c = f.settings?.camera;
        wire[name].push({ t: Date.now() - t0, type: f.type, revCamera: f.revs ? f.revs.camera : "NO REVS",
          camera: c ? { pipWidth: c.pipWidth, pipHeight: c.pipHeight, pipX: c.pipX, pipY: c.pipY, pipVisible: c.pipVisible } : null });
      } else if (f.type === "reply" && f.cmd === "save_settings" && f.section === "camera") {
        wire[name].push({ t: Date.now() - t0, type: "reply save_settings", ok: f.ok, rev: f.rev, stale: f.stale === true });
      }
    });
    ws.on("framesent", ({ payload }) => {
      let f; try { f = parse(payload); } catch { return; }
      if (f.cmd === "save_settings" && f.section === "camera") {
        const d = f.data || {};
        wire[name].push({ t: Date.now() - t0, type: "sent save_settings", base_rev: f.base_rev,
          data: { pipWidth: d.pipWidth, pipHeight: d.pipHeight, pipX: d.pipX, pipY: d.pipY, pipVisible: d.pipVisible } });
      }
    });
  });
}
const A = ctx.pages()[0] ?? await ctx.newPage();
watch(A, "A");
await A.goto(URL);
await A.getByText(/ws connected/i).first().waitFor({ timeout: 60000 });
const B = await ctx.newPage();
watch(B, "B");
await B.goto(URL);
await B.getByText(/ws connected/i).first().waitFor({ timeout: 60000 });
log("both tabs connected");
await A.waitForTimeout(3000);

const show = p => p.getByRole("button", { name: "Show camera", exact: true });
const hide = p => p.getByRole("button", { name: "Hide camera", exact: true });
await show(A).or(hide(A)).first().waitFor({ timeout: 30000 });
if (await show(A).isVisible()) { await show(A).click(); log("A: Show camera"); }
await hide(B).waitFor({ timeout: 10000 });
log("B shows the card too");
await A.waitForTimeout(1500);

const box = p => p.locator(".cameraPip").evaluate(el => { const r = el.getBoundingClientRect(); return { x: Math.round(r.x), y: Math.round(r.y) }; });
const h = p => p.locator(".cameraPip .pipContent").evaluate(el => Math.round(el.getBoundingClientRect().height));
const w = p => p.locator(".cameraPip .pipContent").evaluate(el => Math.round(el.getBoundingClientRect().width));
const state = async p => ({ ...(await box(p)), w: await w(p), h: await h(p) });
async function resize(p, dy) {
  const g = (await p.locator(".cameraPip .pipResize").boundingBox());
  await p.mouse.move(g.x + g.width / 2, g.y + g.height / 2);
  await p.mouse.down();
  await p.mouse.move(g.x + g.width / 2, g.y + g.height / 2 + dy, { steps: 6 });
  await p.mouse.up();
}
async function drag(p, dx, dy) {
  const g = (await p.locator(".cameraPip .pipDragHandle").boundingBox());
  await p.mouse.move(g.x + 20, g.y + g.height / 2);
  await p.mouse.down();
  await p.mouse.move(g.x + 20 + dx, g.y + g.height / 2 + dy, { steps: 8 });
  await p.mouse.up();
}
const same = (a, b) => a.x === b.x && a.y === b.y && a.w === b.w && a.h === b.h;
async function follows(from, to, label) {
  const want = await state(from);
  const until = Date.now() + 5000;
  let got = await state(to);
  while (!same(want, got) && Date.now() < until) { await to.waitForTimeout(50); got = await state(to); }
  const ok = same(want, got);
  log(`${label}: ${ok ? "FOLLOWS" : "DOES NOT FOLLOW"} — changed tab ${JSON.stringify(want)}, other tab ${JSON.stringify(got)}`);
  return ok;
}

const start = { A: await state(A), B: await state(B) };
log("start", JSON.stringify(start));
const results = [];
// 1. A resizes taller → B follows
await resize(A, 80); results.push(await follows(A, B, "1 A resize +80"));
// 2. B resizes back shorter → A follows (other direction)
await resize(B, -40); results.push(await follows(B, A, "2 B resize -40"));
// 3. B drags the card → A follows
await drag(B, -300, -150); results.push(await follows(B, A, "3 B drag -300/-150"));
// 4. A drags it again → B follows
await drag(A, 120, 60); results.push(await follows(A, B, "4 A drag +120/+60"));
// 5. deliberate return to the start layout, from A: drag to the start place, resize to the start height
{
  const s = await state(A);
  await drag(A, start.A.x - s.x, start.A.y - s.y);
  const s2 = await state(A);
  await resize(A, start.A.h - s2.h);
  results.push(await follows(A, B, "5 A back to the start layout"));
  const end = { A: await state(A), B: await state(B) };
  log("end", JSON.stringify(end), "start", JSON.stringify(start.A));
  results.push(same(end.A, start.A) && same(end.B, start.A));
  log(`5b both tabs at the start layout: ${results[results.length - 1] ? "YES" : "NO"}`);
}
await A.waitForTimeout(1500);
console.log("\nWIRE A (frames the tab received/sent, camera only):");
for (const e of wire.A) console.log("  ", JSON.stringify(e));
console.log("\nWIRE B:");
for (const e of wire.B) console.log("  ", JSON.stringify(e));
console.log(`\ngateway frames: A received ${counts.A.recv} (decoded ${counts.A.decoded}), B received ${counts.B.recv} (decoded ${counts.B.decoded})`);
const changed = { A: wire.A.filter(e => e.type === "settings_changed").length, B: wire.B.filter(e => e.type === "settings_changed").length };
console.log(`settings_changed with camera: A ${changed.A}, B ${changed.B}`);
const noRevs = [...wire.A, ...wire.B].filter(e => e.revCamera === "NO REVS").length;
console.log(`\nframes without revs: ${noRevs}`);
console.log(`VERDICT: ${results.every(Boolean) && noRevs === 0 && changed.A > 0 && changed.B > 0 ? "PASS" : "FAIL"} (${results.map(r => (r ? "ok" : "X")).join(" ")})`);
await ctx.close();
