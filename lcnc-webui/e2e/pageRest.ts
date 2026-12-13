// The page at rest before a real-clock hold (mg-f13-1 / mg-f13-2): after a
// load the page still works — the module start, the first renders on the
// runner's software GL — and under the gate's load its frames stood up to
// 950 ms apart until ~2.7 s after the navigation (measured beside a CPU cap,
// 2026-12-13: rAF gaps 600–950 ms at 0.5–2.7 s, most with no long animation
// frame — the GPU side, not a script). A hold pressed there is ended as
// stalled ("Page delayed — hold again", HOLD_STALL_MS 150) — correctly — and
// a test that reloads for each attempt presses into the same window again:
// the mouse F13 case was stalled three times in a row (mg-f13-2), once at
// each of its reloads. A real-clock hold test waits here before its first
// press: the page's frames must have come at most `gapMs` apart for
// `windowMs` in a row. A stall that comes later is the test's own business
// (its proven-stall retry); this only keeps the load's own work out of it.
// A PROXY: this reads the page's frame gaps, the gesture ends a hold on a
// gap between its own observations (holdGesture.ts) — on the runner's
// software GL the two went together in every measured stall (Fable 13.12.).
import { expect, type Page } from "./test";

/** Waits until the page's frames came at most `gapMs` apart for `windowMs`
 *  in a row; fails with the gaps seen when that takes past `timeout`.
 *  → the ms waited (diagnostics). */
export async function pageAtRest(page: Page, { windowMs = 1000, gapMs = 120, timeout = 20_000 } = {}): Promise<number> {
  const r = await page.evaluate(({ windowMs, gapMs, timeout }) => new Promise<{ ok: boolean; waited: number; gaps: number[][] }>(done => {
    const t0 = performance.now();
    const gaps: number[][] = [];
    let last = 0, calmSince = 0;
    const tick = (t: number) => {
      if (last === 0) calmSince = t;
      else if (t - last > gapMs) { gaps.push([Math.round(last - t0), Math.round(t - last)]); calmSince = t; }
      last = t;
      if (t - calmSince >= windowMs) return done({ ok: true, waited: Math.round(performance.now() - t0), gaps });
      if (performance.now() - t0 > timeout) return done({ ok: false, waited: Math.round(performance.now() - t0), gaps });
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
    // no frame at all (a hidden page): the timeout still answers
    setTimeout(() => done({ ok: false, waited: Math.round(performance.now() - t0), gaps }), timeout + 100);
  }), { windowMs, gapMs, timeout });
  expect(r.ok, `the page at rest (frames ≤ ${gapMs} ms apart for ${windowMs} ms) within ${timeout} ms: ${JSON.stringify(r)}`).toBe(true);
  return r.waited;
}
