// checks-through: the VM measurement's page probe (plans checks v2 §3.3, v3 §3).
// A real page — headful Chromium on the VM's display when there is one —
// on the run tree's gateway. The steps come from the driver; every record has
// the wall clock (`t`, shared with the gateway's trace on the same host) and,
// for the phase proof, the PAGE clock (performance.now) of the phase's edges.
// The witness log is read through CDP (page.evaluate works on a background tab).
//
//   node checks_page_probe.mjs <tree> <url> <steps.json> <out.json>
import { createRequire } from "node:module";
import { readFileSync, writeFileSync, existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

const [tree, url, stepsFile, outFile] = process.argv.slice(2);
const steps = JSON.parse(readFileSync(stepsFile, "utf8"));
const require = createRequire(path.join(tree, "lcnc-webui", "package.json"));
const { chromium } = require("@playwright/test");

const out = { records: [], errors: [], console: [], phases: [], logs: {}, headful: !!process.env.DISPLAY };
const rec = (kind, data = {}) => out.records.push({ t: Date.now(), kind, ...data });
const save = () => writeFileSync(outFile, JSON.stringify(out));
// A PERSISTENT context: its new pages open as TABS of the one window, so a
// tab in front hides the page for real (the plan's "background tab"); a
// plain context opened each page as its own window and a minimized window
// stayed "visible" on the VM's display (runs of 2026-11-29)
const userDir = mkdtempSync(path.join(tmpdir(), "checks-probe-"));
// The display mode (the driver's --display): "xvfb" — headful on a private
// Xvfb display (xvfb-run -a); "screen" — headful on the VM's own display
// (:0: a headed window there got ONE frame per 16.7 s, run 2, 2026-11-29);
// "headless" — no window (a background tab is never hidden there).
const MODE = process.env.CHECKS_DISPLAY_MODE ?? (process.env.DISPLAY ? "screen" : "headless");
// the page must render: below this many frames per second the run stops (the
// status flush and every rAF-paced step starve — nothing measured would hold)
const MIN_RAF = Number(process.env.CHECKS_MIN_RAF ?? 20);
out.display = { mode: MODE, display: process.env.DISPLAY ?? null, min_raf: MIN_RAF };
const context = await chromium.launchPersistentContext(userDir, { headless: !process.env.DISPLAY,
  viewport: { width: 1600, height: 1000 },
  // on Xvfb there is no GPU and no EGL display of its own: ANGLE on SwiftShader
  args: MODE === "xvfb" ? ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"]
                        : ["--use-angle=gl-egl", "--ignore-gpu-blocklist"],
  env: { ...process.env, LP_NUM_THREADS: "2" } });
try {
  const page = context.pages()[0] ?? await context.newPage();
  // as the browser specs run (openLayout): no motion — a pulsing banner or a
  // dialog's transition kept the Close button "not stable" for Playwright
  // (VM run 2026-11-29: the Settings dialog never closed, the simulation was
  // never switched on)
  await page.emulateMedia({ reducedMotion: "reduce" });
  page.on("console", (m) => { if (m.type() === "error") out.console.push(m.text().slice(0, 300)); });
  await page.goto(url);
  await page.locator("input.setupInput").first().waitFor({ timeout: 60_000 });
  // The pre-check: frames per second over 3 s (a starved loop answers when the
  // timer does, with what it counted) and the WebGL renderer the page gets.
  const rafRate = (ms) => page.evaluate((ms) => new Promise((res) => {
    let n = 0, on = true; const t0 = performance.now();
    const f = () => { if (!on) return; n++; requestAnimationFrame(f); };
    requestAnimationFrame(f);
    setTimeout(() => { on = false; const dt = performance.now() - t0; res({ n, ms: Math.round(dt), per_s: +(n * 1000 / dt).toFixed(1) }); }, ms);
  }), ms);
  const pre = await rafRate(3000);
  const gl = await page.evaluate(() => {
    const g = document.createElement("canvas").getContext("webgl2");
    if (!g) return null;
    const e = g.getExtension("WEBGL_debug_renderer_info");   // the real renderer (SwiftShader, llvmpipe), not "WebKit WebGL"
    return String(e ? g.getParameter(e.UNMASKED_RENDERER_WEBGL) : g.getParameter(g.RENDERER));
  });
  const vis0 = await page.evaluate(() => document.visibilityState);
  rec("raf_check", { at: "start", ...pre, gl, vis: vis0 });
  out.raf_check = { ...pre, gl, vis: vis0 };
  if (!(pre.per_s >= MIN_RAF) || !gl) {
    out.errors.push(`pre-check failed (${MODE}): ${pre.per_s} frames/s (needs ${MIN_RAF}), WebGL ${gl ?? "none"} — nothing run`);
    save();
    throw new Error(out.errors.at(-1));
  }
  const diag = (fn, arg) => page.evaluate(fn, arg);
  const pageNow = () => page.evaluate(() => performance.now());
  const tick = () => page.evaluate(() => window.__viewerDiag?.collisionTick?.() ?? null);
  // a click that waits for actionability, then once more without it (never
  // Escape: it is the E-Stop key)
  const click = async (loc) => {
    try { await loc.click({ timeout: 10_000 }); }
    catch (e) { rec("click_forced", { why: String(e?.message ?? e).slice(0, 160) }); await loc.click({ force: true, timeout: 10_000 }); }
  };
  const closeSettings = async () => {
    await click(page.getByRole("button", { name: "Close settings" }));
    await page.getByRole("dialog", { name: "Settings" }).waitFor({ state: "detached", timeout: 10_000 });
  };
  const activity = () => page.evaluate(() => window.__viewerDiag?.getCollisionActivity?.() ?? null);
  let other = null;   // the tab in front during a REAL hidden phase
  // The witness log is bounded (4000 per list): drained — read AND cleared in
  // ONE evaluate — into the phase's own record; model words kept for all.
  out.models = [];
  const drain = async (acc) => {
    const l = await page.evaluate(() => {
      const d = window.__viewerDiag; const v = d?.getWitnessLog?.() ?? null; d?.clearWitnessLog?.(); return v;
    });
    if (!l) return;
    out.models.push(...l.models);
    if (acc) for (const k of ["ticks", "words", "ends", "results"]) acc[k].push(...l[k]);
  };
  const progressRate = async (ms = 6000) => {
    const a0 = await activity(); const t0 = Date.now();
    await page.waitForTimeout(ms);
    const a1 = await activity();
    if (!a0 || !a1 || !a1.busy || a1.progress <= a0.progress) return { remaining_s: 0, a0, a1 };
    const rate = (a1.progress - a0.progress) / ((Date.now() - t0) / 1000);
    return { remaining_s: (1 - a1.progress) / rate, rate, a0, a1 };
  };
  const kinds = {
    camera: {
      // the press lands where the CANVAS itself takes it (never an overlay),
      // and the camera before and after is recorded: a drag that moved no
      // camera is no camera phase (G1 at 3d5891b8 passed with the camera pause
      // restored — why is still open)
      async enter(st) {
        const p = await page.evaluate(() => {
          const c = document.querySelector(".viewerHost canvas");
          if (!c) return null;
          const r = c.getBoundingClientRect();
          for (const fy of [0.5, 0.45, 0.55, 0.4, 0.6, 0.35, 0.65])
            for (const fx of [0.35, 0.45, 0.25, 0.55, 0.65]) {
              const x = r.left + r.width * fx, y = r.top + r.height * fy;
              if (document.elementFromPoint(x, y) === c) return { x, y };
            }
          return null;
        });
        if (!p) throw new Error("camera: no point on the canvas that no overlay covers");
        st.x = p.x; st.y = p.y;
        st.cam0 = await page.evaluate(() => window.__viewerDiag?.getCamera?.()?.position ?? null);
        await page.mouse.move(st.x, st.y); await page.mouse.down();
      },
      async during(st) { st.x += 3; await page.mouse.move(st.x, st.y, { steps: 2 }); },
      async exit(st) {
        await page.mouse.up();
        const cam1 = await page.evaluate(() => window.__viewerDiag?.getCamera?.()?.position ?? null);
        const moved = !!(st.cam0 && cam1 && cam1.some((v, i) => Math.abs(v - st.cam0[i]) > 1e-6));
        rec("camera_moved", { moved, cam0: st.cam0, cam1 });
        if (!moved) out.errors.push("camera phase: the drag moved no camera — the phase proves nothing");
      },
    },
    dialog: {
      async enter() { await click(page.getByTitle("Settings", { exact: true }));
                      await page.getByRole("dialog", { name: "Settings" }).waitFor({ timeout: 10_000 }); },
      async exit() { await closeSettings(); },
    },
    hidden_synthetic: {
      async enter() { await page.evaluate(() => {
        Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
        Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
        document.dispatchEvent(new Event("visibilitychange")); }); },
      async exit() { await page.evaluate(() => {
        Reflect.deleteProperty(document, "hidden"); Reflect.deleteProperty(document, "visibilityState");
        document.dispatchEvent(new Event("visibilitychange")); }); },
    },
    hidden_real: {
      // the BROWSER hides the page itself: another page in front first; on the
      // VM's display that left it "visible" (first run, 2026-11-29: Playwright
      // opens it as its own window) — then the page's window is minimized
      // through CDP (Browser.setWindowBounds), Chromium's own visibility
      // logic; the report counts the phase only when the page read "hidden"
      async enter(st) {
        other = await context.newPage(); await other.goto("about:blank"); await other.bringToFront();
        let vis = await page.evaluate(() => document.visibilityState), how = "other page in front";
        if (vis !== "hidden") {
          st.cdp = await context.newCDPSession(page);
          const { windowId } = await st.cdp.send("Browser.getWindowForTarget");
          st.windowId = windowId;
          await st.cdp.send("Browser.setWindowBounds", { windowId, bounds: { windowState: "minimized" } });
          await page.waitForTimeout(500);
          vis = await page.evaluate(() => document.visibilityState); how = "window minimized";
        }
        rec("vis_after_enter", { vis, how });
      },
      async exit(st) {
        if (st.cdp) { await st.cdp.send("Browser.setWindowBounds", { windowId: st.windowId, bounds: { windowState: "normal" } });
                      await st.cdp.detach().catch(() => {}); }
        await page.bringToFront(); await other.close(); other = null;
        await page.waitForTimeout(300);
        // and it renders again (1 s of frames, recorded — the follow-up's ticks wait that long)
        rec("vis_after_exit", { vis: await page.evaluate(() => document.visibilityState), raf: await rafRate(1000) });
      },
    },
    run: {
      async enter(st, s) { writeFileSync(s.ready, String(Date.now()));
        const end = Date.now() + 120_000;
        while (!existsSync(s.go) && Date.now() < end) await page.waitForTimeout(50); },
      async exit(st, s) { if (s.done) writeFileSync(s.done, String(Date.now())); },
    },
  };
  for (const s of steps) {
    try {
      if (s.do === "witness_on") {
        await diag(() => window.__viewerDiag?.setCollisionWitness?.(true)); rec("witness_on");
      } else if (s.do === "limits") {
        // the measurement's diag seams (decisions checks-through deviation 15):
        // the lifted runaway backstop and the shard count, read back and
        // recorded — the run report names them; absent = the product's own
        const back = await page.evaluate((s) => {
          const d = window.__viewerDiag;
          if (s.maxSamples != null) d?.setCollisionMaxSamples?.(s.maxSamples);
          if (s.shards != null) d?.setCollisionShards?.(s.shards);
          return { maxSamples: d?.getCollisionMaxSamples?.() ?? null, seam: !!d?.setCollisionMaxSamples };
        }, s);
        rec("limits", { asked: { maxSamples: s.maxSamples ?? null, shards: s.shards ?? null }, ...back });
        out.limits = { asked: { maxSamples: s.maxSamples ?? null, shards: s.shards ?? null }, ...back };
        if (s.maxSamples != null && back.maxSamples !== s.maxSamples) {
          out.errors.push(`limits: maxSamples ${s.maxSamples} asked, the page holds ${back.maxSamples} — nothing run`);
          save();
          throw new Error(out.errors.at(-1));
        }
      } else if (s.do === "sim") {
        await click(page.getByTitle("Settings", { exact: true }));
        const settings = page.getByRole("dialog", { name: "Settings", exact: true });
        await settings.waitFor({ timeout: 10_000 });
        await click(settings.getByRole("tab", { name: "Devices", exact: true }));
        const sim = settings.locator("[data-devices=this]").getByRole("checkbox");
        await sim.waitFor({ timeout: 10_000 });
        if ((await sim.isChecked()) !== s.on) await (s.on ? sim.check({ force: true }) : sim.uncheck({ force: true }));
        await page.waitForTimeout(1000);
        rec("sim", { on: await sim.isChecked() });
        if ((await sim.isChecked()) !== s.on) throw new Error(`the simulation switch stays ${!s.on ? "on" : "off"}`);
        await closeSettings();
      } else if (s.do === "ensure") {
        // a check computing before a ticked phase: a finished one is renewed by
        // the driver (an offset change — a new check), named in the record
        let a = await activity();
        const pr = a?.busy ? await progressRate() : { remaining_s: 0 };
        if (!(a?.busy && pr.remaining_s * 1000 > (s.need_ms ?? 30_000))) {
          writeFileSync(s.ready, "restart");
          const end = Date.now() + 120_000;
          while (!existsSync(s.go) && Date.now() < end) await page.waitForTimeout(50);
          const e2 = Date.now() + (s.timeout ?? 300_000);
          while (Date.now() < e2) { a = await activity(); if (a?.busy && a.progress > 0) break; await page.waitForTimeout(500); }
          const pr2 = await progressRate();
          rec("ensure", { renewed: true, activity: a, remaining_s: pr2.remaining_s, need_ms: s.need_ms });
          if (pr2.remaining_s * 1000 < (s.need_ms ?? 30_000)) out.errors.push(`ensure: a fresh check lasts ${Math.round(pr2.remaining_s)} s, the phase needs ${Math.round((s.need_ms ?? 0) / 1000)} s — more --lines`);
        } else rec("ensure", { renewed: false, activity: a, remaining_s: pr.remaining_s });
      } else if (s.do === "computing") {
        const end = Date.now() + (s.timeout ?? 600_000);
        let a = null;
        while (Date.now() < end) { a = await activity(); if (a?.busy && a.progress > 0) break; await page.waitForTimeout(500); }
        const pr = a?.busy ? await progressRate(15_000) : { remaining_s: 0 };
        rec("computing", { activity: a, remaining_s: pr.remaining_s });
        if (!a?.busy) throw new Error("no check computing — the check phases would prove nothing");
      } else if (s.do === "phase") {
        // ticks every 200 ms before (the shards known), during and after it
        const k = kinds[s.kind], st = {}, ticking = !!s.ticks;
        const acc = { ticks: [], words: [], ends: [], results: [] };
        if (ticking) await drain(null);   // what came before this phase is not its own (models kept)
        for (let i = 0; ticking && i < 5; i++) { await tick(); await page.waitForTimeout(200); }
        // `before`: the highest request the page had posted before the run
        // began (read BEFORE the driver starts it: the run's own check may be
        // posted the moment its status arrives)
        let before = -1;
        if (s.kind === "run" && ticking) {
          await drain(acc);
          before = Math.max(-1, ...acc.words.map((w) => w.request), ...out.models.map((m) => m.request));
        }
        const a0 = await activity();
        const w0 = Date.now();
        await k.enter(st, s);
        if (s.kind === "run" && ticking) {
          // the run's own check: the phase begins at its first word (its
          // provisional and full requests are judged each in its own window)
          const end = Date.now() + 60_000;
          let seen = false;
          while (!seen && Date.now() < end) {
            await tick(); await page.waitForTimeout(200); await drain(acc);
            const rl = await page.evaluate(() => window.__viewerDiag?.getRunCheckLog?.() ?? []);
            seen = rl.some((l) => l.startsWith("start")) && acc.words.some((w) => w.request > before);
          }
          rec("run_check_seen", { seen });
        }
        const entry = await pageNow();
        const t0 = Date.now();
        let n = 0;
        while (Date.now() - t0 < s.ms) {
          if (ticking) await tick();
          if (k.during) await k.during(st, s);
          await page.waitForTimeout(200);
          if (ticking && ++n % 10 === 0) await drain(acc);
        }
        const exit = await pageNow();
        const w1 = Date.now();
        await k.exit(st, s);
        // the follow-up after the exit (R516 B), apart from the phase
        let follow = null;
        const fa = Date.now();
        while (ticking && Date.now() - fa < 6_000) {
          await tick(); await page.waitForTimeout(200);
          await drain(acc);
          const issued = new Map(acc.ticks.map((t) => [t.tick, t.at]));
          const w = acc.words.find((w) => (issued.get(w.tick) ?? -1) > exit);
          follow = w ? { tick: w.tick, recv: w.recv, request: w.request, shard: w.shard } : null;
          if (follow) break;
        }
        if (ticking) await drain(acc);
        out.phases.push({ name: s.name, kind: s.kind, ticks: ticking, entry, exit, wall_entry: w0, wall_exit: w1, before,
                          activity_before: a0, activity_after: await activity(), follow, witness: ticking ? acc : null,
                          vis: s.kind === "hidden_real" ? out.records.filter((r) => r.kind === "vis_after_enter").at(-1)?.vis ?? null : null });
        rec("phase", { name: s.name });
        save();
      } else if (s.do === "log") {
        out.logs[s.name] = await page.evaluate(() => ({ witness: window.__viewerDiag?.getWitnessLog?.() ?? null,
          activity: window.__viewerDiag?.getCollisionActivity?.() ?? null, gate: window.__viewerDiag?.getStartGate?.() ?? null,
          holds: window.__viewerDiag?.getCollisionHoldLog?.() ?? null, runlog: window.__viewerDiag?.getRunCheckLog?.() ?? null }));
        if (s.clear) await page.evaluate(() => window.__viewerDiag?.clearWitnessLog?.());
      } else if (s.do === "wait") {
        await page.waitForTimeout(s.ms);
      }
    } catch (e) {
      out.errors.push(`${s.do}${s.name ? ":" + s.name : ""}: ${String(e?.message ?? e).slice(0, 400)}`);
      // without the simulation on or a check computing, every later phase proves nothing: stop
      if (s.do === "sim" || s.do === "computing") { out.errors.push("stopped: the measurement cannot go on"); save(); break; }
    }
    save();
  }
} finally {
  save();
  await context.close();
  rmSync(userDir, { recursive: true, force: true });
}
console.log(JSON.stringify({ done: true, errors: out.errors.length, phases: out.phases.length }));
