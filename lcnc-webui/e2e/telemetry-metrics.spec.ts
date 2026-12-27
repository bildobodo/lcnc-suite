// The P3 measuring instrument in the real page (machine day 2026-11-21,
// F18/F20; Codex R425 MT425-04): every page sends its stall rows
// (`browser.stall`: gaps in the timer observation past the hold guard's
// 150 ms), a refused hold reaches the trace with its OWN gap
// (`browser.hold.refused`), and a batch the transport lost is counted and
// reported in front of the next one (`browser.telemetry.dropped`).
//
// Real time on purpose: the block is a real busy loop on the page's main
// thread. Every expectation reads what the page POSTed to /telemetry.
import { test, expect, type Page } from "./test";
import { ctl, MOCK } from "./ctl";
import { enterTouch } from "./touchMode";
import { HOLD_FIRE_MS } from "../src/machineControls";
import { HOLD_STALL_MS } from "../src/holdGesture";
import { pageAtRest } from "./pageRest";

test.use({ viewport: { width: 1280, height: 800 } });

const PERMS_ALL = {
  idle: true, jog: true, override: true, ready: true, run: true, pause: false, resume: false, step: true, abort: true,
  spindleStop: true, probe: true, zero: true, machineFrame: true, probeCycle: true, toolMeasure: true, goZero: true, planeFrame: true, touchoff: true,
  touchoffRotary: true, twpCapture: true, surfaceComp: true, surfaceScan: true, safety: true, setup: true, sourceWrite: true,
  toolTableWrite: true, armed: true, always: true, programLoad: true, modeManual: true, modeCoord: true,
  parameterRead: true, g30Write: true, spindleManual: true, armEnable: true, estopReset: true,
};

type Ev = Record<string, any>;

/** Every telemetry event the page posts from now on; `fail` answers the
 *  first n POSTs with a 500 (the transport's loss). */
async function capture(page: Page, fail = 0): Promise<{ events: Ev[]; failed: Ev[][] }> {
  const events: Ev[] = [];
  const failed: Ev[][] = [];
  await page.route("**/telemetry", async (route) => {
    const batch: Ev[] = [];
    for (const line of (route.request().postData() ?? "").split("\n")) {
      if (!line) continue;
      try { batch.push(JSON.parse(line)); } catch { /* not ours */ }
    }
    if (failed.length < fail) {
      failed.push(batch);
      await route.fulfill({ status: 500, body: "" });
      return;
    }
    events.push(...batch);
    await route.fulfill({ status: 204, body: "" });
  });
  return { events, failed };
}

async function open(page: Page) {
  await ctl({ op: "reset" });
  await page.goto(MOCK);
  await expect(page.locator("input.setupInput").first()).toBeVisible();
  await ctl({ op: "quiet", on: true });
}

/** The main thread blocked by a task of the page's OWN (a timer): the
 *  browser's long-task list does not hold every block run inside
 *  `page.evaluate` itself — CI 2026-12-16: the timer gap counted 291 ms, the
 *  longest task listed was the page's load with 242 ms. */
const block = (page: Page, ms: number) => page.evaluate((ms) => new Promise<void>((done) => {
  setTimeout(() => {
    const t = performance.now();
    while (performance.now() - t < ms) { /* the main thread blocked */ }
    done();
  }, 0);
}), ms);

test("a block on the page reaches the trace as a stall row — whatever the viewer did", async ({ page }) => {
  const { events } = await capture(page);
  await open(page);
  await block(page, 280);
  await expect.poll(() => events.filter(e => e.kind === "stall" && e.n >= 1).length, { timeout: 15000 }).toBeGreaterThan(0);
  const row = events.find(e => e.kind === "stall" && e.n >= 1)!;
  expect(row.limit_ms).toBe(150);
  expect(row.max_ms).toBeGreaterThanOrEqual(270);
  // the histogram holds the stall in its bin (250–500 for a ~280 ms gap, or
  // a higher one under a loaded runner) — never below the limit
  expect(Object.keys(row.h).every(k => Number(k) >= 150)).toBe(true);
  expect(Object.values(row.h).reduce((a: number, b) => a + (b as number), 0)).toBe(row.n);
  // Chromium has the Long Tasks API: its count rides apart, the block among it
  expect(typeof row.lt_n).toBe("number");
  expect(row.lt_max_ms).toBeGreaterThanOrEqual(270);
  expect(row.seq).toBeGreaterThanOrEqual(1);
});

/** A page's holds from event `from` on, in its order: each hold's fill row
 *  and its refusal, when it has one — emitted directly before the fill row
 *  (MachineBtn's `ended`; the batcher keeps the page's order), so the row
 *  before a fill is its own refusal or the previous hold's fill. */
type Hold = { fill: Ev; refused?: Ev };
function holdsSince(events: Ev[], from: number): Hold[] {
  const rows = events.slice(from).filter(e => e.kind === "hold.refused" || e.kind === "hold.fill");
  return rows.flatMap((e, i) => e.kind !== "hold.fill" ? []
    : [{ fill: e, refused: rows[i - 1]?.kind === "hold.refused" ? rows[i - 1] : undefined }]);
}

/** A hold the page stalled past the stall limit — the product's answer, not a
 *  sample of a test's case — proven by its OWN pair: both rows of its type and
 *  page, both stalled, the refusal with a finite gap ≥ HOLD_STALL_MS (Codex
 *  R640 MT-I108, R641 MT-I110). */
function stallProven(h: Hold, type: string): boolean {
  const q = h.refused;
  return h.fill.end === "stalled" && h.fill.type === type && q !== undefined
    && q.why === "stalled" && q.type === type && q.page === h.fill.page
    && typeof q.gap_ms === "number" && Number.isFinite(q.gap_ms) && q.gap_ms >= HOLD_STALL_MS;
}

test("a refused hold reports its own gap for a stall, none for an early release", async ({ page }) => {
  const { events } = await capture(page);
  await open(page);
  await ctl({ op: "status_delta", data: { active_file: "/A.ngc", homed: [1, 1, 1], permissions: PERMS_ALL } });
  const btn = page.getByRole("button", { name: "Unhome All", exact: true });
  await expect(btn).toBeEnabled();
  const box = (await btn.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  // early release: a tap. A page stalled past the stall limit between its
  // press and its release ends it as stalled — the product's answer, not a
  // tap (1 in 80 under three workers at 029f2d8e, 1 in 48 at the R640 fix):
  // tried again, only on the tap's own pair; a stalled tap without it fails
  await pageAtRest(page);
  let from: number;
  const refused = () => events.slice(from).filter(e => e.kind === "hold.refused");
  for (let attempt = 1; ; attempt++) {
    from = events.length;
    await page.mouse.down();
    await page.mouse.up();
    await expect.poll(() => holdsSince(events, from).length, { timeout: 10000 }).toBe(1);
    const [tap] = holdsSince(events, from);
    if (tap!.fill.end !== "stalled") break;
    const ctx = JSON.stringify({ attempt, tap });
    expect(stallProven(tap!, "unhome"), `a stalled tap's own pair names its gap: ${ctx}`).toBe(true);
    test.info().annotations.push({ type: "retry", description: "page stall: the tap" });
    expect(attempt, `within 4 tries: a tap without a page stall: ${ctx}`).toBeLessThan(4);
  }
  // a stall during the hold: the watch sees the gap and ends it. The release
  // is sent only once the refusal was reported — sent right after the block
  // it may run BEFORE the overdue watch (the browser's own order, hold-stall
  // spec; gate round 1 measured it) and end the hold as released
  await page.mouse.down();
  await block(page, 300);
  await expect.poll(() => refused().length, { timeout: 10000 }).toBe(2);
  await page.mouse.up();
  // one end per gesture: the later release reports nothing. The signal: a
  // stall row EMITTED after the release (its window end past it; a later
  // block makes one due) has arrived — the batcher keeps the page's order,
  // so a report of the release would stand in front of it
  const releasedAt = await page.evaluate(() => performance.timeOrigin + performance.now());
  await block(page, 200);
  await expect.poll(() => events.filter(e => e.kind === "stall" && e.win_end > releasedAt).length, { timeout: 15000 })
    .toBeGreaterThan(0);
  expect(refused()).toHaveLength(2);
  const [tap, stalled] = refused();
  expect(tap).toMatchObject({ type: "unhome", why: "released" });
  expect("gap_ms" in tap!).toBe(false);
  expect(stalled).toMatchObject({ type: "unhome", why: "stalled" });
  expect(stalled!.gap_ms).toBeGreaterThanOrEqual(250);
  expect(((await ctl({ op: "lastCmds" })) as { cmds?: { cmd?: string }[] }).cmds?.filter(c => c.cmd === "unhome_all")).toHaveLength(0);
});

// F13: every hold with a fill reports once at its end (`browser.hold.fill`):
// the fill's start after the press, the rate it ran at and the page's frames
// during the hold — the machine's proof that the fill starts with its first
// frame and is full at the fire (holdFill.ts).
test("a hold reports its fill once: its start, its rate and the page's frames (F13)", async ({ page }) => {
  const { events } = await capture(page);
  await open(page);
  await ctl({ op: "status_delta", data: { active_file: "/A.ngc", homed: [1, 1, 1], permissions: PERMS_ALL } });
  const btn = page.getByRole("button", { name: "Unhome All", exact: true });
  await expect(btn).toBeEnabled();
  const box = (await btn.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  const unhomes = async () => ((await ctl({ op: "lastCmds" })) as { cmds?: { cmd?: string }[] }).cmds
    ?.filter(c => c.cmd === "unhome_all").length ?? 0;
  await pageAtRest(page);
  // a tap: the fill ends with the release
  await page.mouse.down();
  await page.mouse.up();
  await expect.poll(() => events.filter(e => e.kind === "hold.fill").length, { timeout: 10000 }).toBe(1);
  // a whole hold: the fill ends at the fire
  await page.mouse.down();
  await expect.poll(unhomes, { timeout: 10000 }).toBe(1);
  await page.mouse.up();
  await expect.poll(() => events.filter(e => e.kind === "hold.fill").length, { timeout: 10000 }).toBe(2);
  const [tap, held] = events.filter(e => e.kind === "hold.fill");
  expect(tap).toMatchObject({ type: "unhome", end: "released" });
  expect(["none", "rate", "full"]).toContain(tap!.fit);
  // the whole hold: fitted to the fire — its start after the press (a frame's
  // time may be its vsync, before the press was handled) and before the fire,
  // a rate that makes it full there; bounds a loaded runner keeps (the fit's
  // arithmetic is holdFill.test.ts, the late start hold-stall-mouse.spec)
  expect(held).toMatchObject({ type: "unhome", end: "fire", fit: "rate", reused: false });
  expect(held!.first_ms).toBeGreaterThan(-20);
  expect(held!.first_ms).toBeLessThan(450);
  expect(held!.rate).toBeGreaterThan(0.8);
  expect(held!.frames).toBeGreaterThanOrEqual(1);
  expect(held!.max_gap_ms).toBeGreaterThan(0);
  expect(typeof held!.t).toBe("number");
});

// F13, Codex R635–R637 MT-I104: a second contact on a button whose hold still
// runs ends that hold and starts a new one — the class stays, so the browser
// keeps the old hold's CSS animation: run on, it showed 33 % at the new press;
// a reset of its time on the running timeline counted a late first frame as
// fill time (19.9 % at the first frame after a 100 ms delay); a second contact
// while the first fill's start was still PENDING took that start (Chromium:
// committed to the compositor, reported back later — 3.3 % → 20 %). The new
// hold's fill is a NEW animation of the browser's: empty until its first
// frame, then fitted to the fire. Two trusted touch contacts (Chromium, CDP):
// the second once the first fill runs, or at once (the first fill's start
// proven pending at the second press — its state in a capture listener and
// the first hold's report `fit: none`; tried again when a frame came between).
// A hold the page stalled is the product's answer, not a sample: tried again
// only on that hold's own refusal naming the gap (Codex R640), its fill
// judged first.
// The second's first frame delayed by a block or not. Judged by the fill's
// computed width in the frames after the block — every read from the held
// button, a finite scale — against the time since the block's end at the
// fit's rate (frame-rate independent), and by the hold's own report.
test.describe("touch", () => {
  test.use({ hasTouch: true });
  type Probe = {
    pre: { pending: boolean; current: number | null } | null;
    press: number; blockEnd: number | null;
    reads: { t: number; held: boolean; tf: string; scale: number }[];
  };
  const cases = [{ early: false, delay: 0 }, { early: false, delay: 100 }, { early: true, delay: 100 }];
  for (const { early, delay } of cases) {
    const when = early ? "before the first hold's fill has started" : "on a running hold";
    test(`a second contact ${when} starts the fill again from empty${delay ? `, its first frame ${delay} ms late` : ""}; each hold reports once (F13, R635–R640)`, async ({ page }) => {
      const { events } = await capture(page);
      await open(page);
      await enterTouch(page);
      await ctl({ op: "status_delta", data: { active_file: "/A.ngc", homed: [1, 1, 1], permissions: PERMS_ALL } });
      const btn = page.getByRole("button", { name: "Unhome All", exact: true });
      await expect(btn).toBeEnabled();
      const box = (await btn.boundingBox())!;
      const cdp = await page.context().newCDPSession(page);
      const pts = [{ x: box.x + box.width * 0.3, y: box.y + box.height / 2, id: 1 },
                   { x: box.x + box.width * 0.7, y: box.y + box.height / 2, id: 2 }];
      await pageAtRest(page);
      let r!: Probe;
      let first!: Ev, second!: Ev;
      // the new fill's evidence: a new animation, its start the first frame
      // after the block — never the old hold's start nor the press (a frame's
      // time may be its vsync, up to a frame early) — and in every frame
      // read, from the held button with a finite scale, no more fill than the
      // time since the first possible frame at the fit's rate (the old hold's
      // 33 %, a reset counting the block as fill time, the old pending start
      // — all far past it). Time-based: it holds through a page stall too;
      // there the stall may end the hold between two reads, and a read after
      // it finds the button released — only the reads while held count (Fable R641)
      const judgeFill = (ctx: string, stalled = false) => {
        expect(second.fit, `the new hold's fill was fitted: ${ctx}`).toBe("rate");
        expect(second.reused, `the new hold's fill is a new animation: ${ctx}`).toBe(false);
        expect(second.first_ms, `the new fill starts with its first frame: ${ctx}`).toBeGreaterThanOrEqual(r.blockEnd! - 20);
        for (const x of stalled ? r.reads.filter(y => y.held) : r.reads) {
          const at = `read at ${x.t.toFixed(1)} ms: ${ctx}`;
          expect(x.held, `the read is the held button's: ${at}`).toBe(true);
          expect(x.tf, `the held button's fill has a transform: ${at}`).not.toBe("none");
          expect(Number.isFinite(x.scale) && x.scale >= 0, `a finite fill scale: ${at}`).toBe(true);
          const shown = x.scale * HOLD_FIRE_MS;
          const allowed = Math.max(0, x.t - (r.blockEnd! - 20)) * second.rate + 2;
          expect(shown, `the new fill from empty at its first frame (${at})`).toBeLessThanOrEqual(allowed);
        }
      };
      // a page delayed past the stall limit ends a hold as stalled — the
      // product's answer, not a sample of these cases (mg-f13-1: 476 ms under
      // the full gate's load): such an attempt is tried again. EVERY stalled
      // end needs its OWN pair (`stallProven`) — else the attempt fails,
      // whatever else it missed
      const pageStalled = (holds: Hold[], ctx: string): boolean => {
        for (const h of holds.filter(x => x.fill.end === "stalled"))
          expect(stallProven(h, "unhome"), `a stalled hold's own pair names its gap: ${ctx}`).toBe(true);
        return holds.some(x => x.fill.end === "stalled");
      };
      for (let attempt = 1; ; attempt++) {
        const from = events.length;
        // the second press: its fill's state before the button's handler
        // (capture); after the handler and its render, block `delay` ms before
        // its first frame, then read the held button's fill in three frames.
        // An attempt's listeners end with it (a retry's first press is not
        // an earlier attempt's second)
        await page.evaluate((delay) => {
          const w = window as unknown as { __f13: Probe | null; __f13n: number; __f13off?: AbortController };
          w.__f13off?.abort();
          const off = new AbortController();
          w.__f13off = off;
          w.__f13 = null;
          w.__f13n = 0;
          let n = 0;
          let held: Element | null = null;
          const fillOf = (b: Element | null) => b?.getAnimations({ subtree: true })
            .find(x => (x as CSSAnimation).animationName?.startsWith("hold-fill"));
          window.addEventListener("pointerdown", e => {
            w.__f13n = ++n;
            if (n !== 2) return;
            held = (e.target as Element).closest("button");
            const a = fillOf(held);
            w.__f13 = {
              pre: a ? { pending: a.pending, current: a.currentTime === null ? null : Number(a.currentTime) } : null,
              press: NaN, blockEnd: null, reads: [],
            };
          }, { capture: true, signal: off.signal });
          window.addEventListener("pointerdown", () => {
            const r = w.__f13;
            const b = held;
            if (n !== 2 || !r || !b || !Number.isNaN(r.press)) return;
            const press = performance.now();
            r.press = press;
            queueMicrotask(() => {
              while (performance.now() - press < delay) { /* the first frame delayed */ }
              r.blockEnd = performance.now() - press;
            });
            const read = (k: number) => requestAnimationFrame(t => {
              const tf = getComputedStyle(b, "::after").transform;
              r.reads.push({ t: t - press, held: b.isConnected && b.classList.contains("holding"), tf,
                             scale: tf === "none" ? NaN : new DOMMatrixReadOnly(tf).a });
              if (k > 1) read(k - 1);
            });
            read(3);
          }, { signal: off.signal });
        }, delay);
        await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: pts.slice(0, 1) });
        if (!early) {
          // the first hold's fill well under way (its hold alive: before the
          // fire) — or that hold already ended alone (Codex R640 MT-I109: a
          // stall at the first contact, the class gone)
          const state = await (await page.waitForFunction(() => {
            if ((window as unknown as { __f13n: number }).__f13n < 1) return false;
            const b = document.querySelector("button.holding");
            if (!b) return "ended";
            const a = b.getAnimations({ subtree: true })
              .find(x => (x as CSSAnimation).animationName?.startsWith("hold-fill"));
            return a !== undefined && Number(a.currentTime) >= 120 ? "running" : false;
          })).jsonValue();
          if (state === "ended") {
            await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
            await expect.poll(() => holdsSince(events, from).length, { timeout: 10000 }).toBe(1);
            const holds = holdsSince(events, from);
            const ctx = JSON.stringify({ attempt, holds });
            expect(pageStalled(holds, ctx), `the first hold ended alone (${holds[0]?.fill.end}) only by a page stall: ${ctx}`).toBe(true);
            await expect(btn).not.toHaveClass(/holding/);
            test.info().annotations.push({ type: "retry", description: "page stall: the first hold alone" });
            expect(attempt, `within 4 tries: no page stall: ${ctx}`).toBeLessThan(4);
            continue;
          }
        }
        await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: pts });
        // released well before the fire: polled every 10 ms
        await expect.poll(() => page.evaluate(() =>
          (window as unknown as { __f13: Probe | null }).__f13?.reads.length ?? 0), { intervals: [10] }).toBe(3);
        r = await page.evaluate(() => (window as unknown as { __f13: Probe }).__f13);
        await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
        await expect.poll(() => holdsSince(events, from).length, { timeout: 10000 }).toBe(2);
        const holds = holdsSince(events, from);
        [first, second] = [holds[0]!.fill, holds[1]!.fill];
        await expect(btn).not.toHaveClass(/holding/);
        const ctx = JSON.stringify({ attempt, r, holds });
        const stalled = pageStalled(holds, ctx);
        // a fill the stall left fitted is judged before the retry (Fable R640)
        if (stalled && second.fit === "rate" && r.blockEnd !== null) judgeFill(ctx, true);
        // the early case needs the first fill's start still pending at the
        // second press (a frame between the contacts may have started it)
        const proven = !stalled && (!early || (r.pre?.pending === true && first.fit === "none"));
        if (proven) {
          test.info().annotations.push({ type: "tries", description: String(attempt) });
          break;
        }
        test.info().annotations.push({ type: "retry", description: stalled ? "page stall" : "the first fill not pending" });
        expect(attempt, `within 4 tries: the first fill pending at the second press, no page stall: ${ctx}`).toBeLessThan(4);
      }
      const ctx = JSON.stringify({ r, first, second });
      expect(r.pre, `the second press found the first hold's fill: ${ctx}`).not.toBeNull();
      if (!early) expect(r.pre!.pending, `the first fill ran at the second press: ${ctx}`).toBe(false);
      expect(first, `the first hold ended by the new press: ${ctx}`).toMatchObject({ type: "unhome", end: "cancelled" });
      expect(second.end, `the new hold ended by the release: ${ctx}`).toBe("released");
      judgeFill(ctx);
    });
  }
});

test("a batch the transport lost is counted and reported in front of the next one", async ({ page }) => {
  const { events, failed } = await capture(page, 1);
  await open(page);
  await expect.poll(() => failed.length, { timeout: 15000 }).toBe(1);
  const lost = failed[0]!.filter(e => e.kind !== "telemetry.dropped").length;
  await block(page, 200);   // a stall row makes the next batch
  await expect.poll(() => events.filter(e => e.kind === "telemetry.dropped").length, { timeout: 15000 }).toBe(1);
  const rep = events.find(e => e.kind === "telemetry.dropped")!;
  expect(rep).toMatchObject({ events: lost, batches: 1, why: { status_500: lost } });
});
