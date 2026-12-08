// Camera per tab (operator 2026-12-08) against the REAL gateway (LAN sim,
// loopback): two tabs of ONE browser (one device profile). Each tab's card is
// its own: a change in one tab reaches the other on the wire (recorded) and
// does NOT move, open or close its card; a reload takes the stored card.
// Frames are msgpack (decoded); only revision + layout fields are recorded.
import { createRequire } from "module";
const require = createRequire("/home/cnc/lcnc-suite-cam2/lcnc-webui/package.json");
const { chromium } = require("@playwright/test");
const { decode: mpDecode } = require("@msgpack/msgpack");
const parse = payload => (typeof payload === "string" ? JSON.parse(payload) : mpDecode(new Uint8Array(payload)));
const URL = "http://127.0.0.1:5173/";
const PROFILE = "/home/cnc/claude-work/cam-live/profile";
const t0 = Date.now();
const log = (...a) => console.log(`[${((Date.now() - t0) / 1000).toFixed(2)}s]`, ...a);

const ctx = await chromium.launchPersistentContext(PROFILE, { headless: true, viewport: { width: 1600, height: 1000 } });
const wire = { A: [], B: [] };
function watch(page, name) {
  page.on("websocket", ws => {
    if (!ws.url().includes(":8000/ws")) return;
    ws.on("framereceived", ({ payload }) => {
      let f; try { f = parse(payload); } catch { return; }
      if ((f.type === "settings_changed" || f.type === "settings_init") && f.settings?.camera) {
        const c = f.settings.camera;
        wire[name].push({ t: Date.now() - t0, type: f.type, revCamera: f.revs ? f.revs.camera : "NO REVS",
          camera: { pipWidth: c.pipWidth, pipHeight: c.pipHeight, pipX: c.pipX, pipY: c.pipY, pipVisible: c.pipVisible } });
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
async function open(page, name) {
  watch(page, name);
  await page.goto(URL);
  await page.getByText(/ws connected/i).first().waitFor({ timeout: 60000 });
}
const show = p => p.getByRole("button", { name: "Show camera", exact: true });
const hide = p => p.getByRole("button", { name: "Hide camera", exact: true });
const isOpen = async p => (await p.locator(".cameraPip").isVisible());
const state = async p => (await isOpen(p)) ? await p.locator(".cameraPip").evaluate(el => {
  const r = el.getBoundingClientRect(), c = el.querySelector(".pipContent").getBoundingClientRect();
  return { open: true, x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(c.height) };
}) : { open: false };
async function resize(p, dy) {
  const g = await p.locator(".cameraPip .pipResize").boundingBox();
  await p.mouse.move(g.x + g.width / 2, g.y + g.height / 2); await p.mouse.down();
  await p.mouse.move(g.x + g.width / 2, g.y + g.height / 2 + dy, { steps: 6 }); await p.mouse.up();
}
async function drag(p, dx, dy) {
  const g = await p.locator(".cameraPip .pipDragHandle").boundingBox();
  await p.mouse.move(g.x + 20, g.y + g.height / 2); await p.mouse.down();
  await p.mouse.move(g.x + 20 + dx, g.y + g.height / 2 + dy, { steps: 8 }); await p.mouse.up();
}
/** A tab received a camera frame after mark `n` that satisfies `pred`, then 1 s more. */
const mark = name => wire[name].length;
async function received(name, n, pred, label) {
  const until = Date.now() + 8000;
  while (Date.now() < until) {
    if (wire[name].slice(n).some(e => e.type === "settings_changed" && pred(e.camera))) { await new Promise(r => setTimeout(r, 1000)); return true; }
    await new Promise(r => setTimeout(r, 50));
  }
  log(`${label}: the frame never came`);
  return false;
}
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const results = [];
function check(label, ok, detail) { results.push(ok); log(`${label}: ${ok ? "OK" : "FAIL"} ${detail ?? ""}`); }

const A = ctx.pages()[0] ?? await ctx.newPage();
await open(A, "A");
const B = await ctx.newPage();
await open(B, "B");
await A.waitForTimeout(2000);
log("start A", JSON.stringify(await state(A)), "B", JSON.stringify(await state(B)));

// 1. A closes or opens its card — B keeps its own open state
const bOpen0 = await isOpen(B);
const aWasOpen = await isOpen(A);
let n = mark("B");
await (aWasOpen ? hide(A) : show(A)).click();
const aNow = !aWasOpen;
check("1 A " + (aNow ? "opens" : "closes") + ", B stays " + (bOpen0 ? "open" : "closed"),
  (await received("B", n, c => c.pipVisible === aNow, "1")) && (await isOpen(B)) === bOpen0, JSON.stringify(await state(B)));
// both open from here on (each tab's own Show)
if (!(await isOpen(A))) await show(A).click();
if (!(await isOpen(B))) await show(B).click();
await A.waitForTimeout(1500);
const aStart = await state(A);
// 2. A resizes — B receives it and does not change
let b0 = await state(B);
n = mark("B");
await resize(A, 80);
const aH = (await state(A)).h;
check("2 A resize +80, B unchanged", (await received("B", n, c => Math.round(c.pipHeight) === aH, "2")) && same(await state(B), b0),
  `A ${JSON.stringify(await state(A))} B ${JSON.stringify(await state(B))}`);
// 3. B drags — A receives it and does not change
const a0 = await state(A);
n = mark("A");
await drag(B, -250, -120);
const bNow = await state(B);
check("3 B drag, A unchanged", (await received("A", n, () => true, "3")) && same(await state(A), a0),
  `A ${JSON.stringify(await state(A))} B ${JSON.stringify(bNow)}`);
// 4. A makes the last change; a reload of B takes it
n = mark("B");
await resize(A, -40);
const aLast = await state(A);
await received("B", n, c => Math.round(c.pipHeight) === aLast.h, "4");
await B.reload();
await B.getByText(/ws connected/i).first().waitFor({ timeout: 60000 });
await B.waitForTimeout(1500);
const bReload = await state(B);
check("4 reload of B takes the stored card (A's last)", bReload.open && bReload.h === aLast.h && bReload.x === aLast.x && bReload.y === aLast.y,
  `A ${JSON.stringify(aLast)} B ${JSON.stringify(bReload)}`);
// 5. back to the start layout from A (stored for the next load)
const s5 = await state(A);
await drag(A, aStart.x - s5.x, aStart.y - s5.y);
await resize(A, aStart.h - (await state(A)).h);
await A.waitForTimeout(1500);
check("5 A back to its start layout", same(await state(A), aStart), JSON.stringify(await state(A)));

console.log("\nWIRE A (camera frames received/sent):");
for (const e of wire.A) console.log("  ", JSON.stringify(e));
console.log("\nWIRE B:");
for (const e of wire.B) console.log("  ", JSON.stringify(e));
const noRevs = [...wire.A, ...wire.B].filter(e => e.revCamera === "NO REVS").length;
console.log(`\nframes without revs: ${noRevs}`);
console.log(`VERDICT: ${results.every(Boolean) && noRevs === 0 ? "PASS" : "FAIL"} (${results.map(r => (r ? "ok" : "X")).join(" ")})`);
await ctx.close();
