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
 *  in a row — by their stamps AND by when each callback actually ran (a
 *  callback held up inside a frame keeps the frame's stamp: a 310 ms block
 *  in the last frame read as 16 ms, Codex R643 MT-I112) — and decides only
 *  within `timeout`: the deadline is checked before every release, the timer
 *  for a page with no frames lies on it. Fails with the gaps seen.
 *  → the ms waited (diagnostics). */
export async function pageAtRest(page: Page, { windowMs = 1000, gapMs = 120, timeout = 20_000 } = {}): Promise<number> {
  const r = await page.evaluate(({ windowMs, gapMs, timeout }) => new Promise<{ ok: boolean; waited: number; gaps: number[][] }>(done => {
    const t0 = performance.now();
    const gaps: number[][] = [];
    let last: number | undefined, lastRan = t0, calmSince = 0, calmRan = t0, frame = 0;
    const finish = (ok: boolean, now: number) => {
      clearTimeout(timer);
      cancelAnimationFrame(frame);
      done({ ok, waited: Math.round(now - t0), gaps });
    };
    const tick = (t: number) => {
      const now = performance.now();
      const gap = last === undefined ? 0 : Math.max(t - last, now - lastRan);
      if (last === undefined || gap > gapMs) {
        if (last !== undefined) gaps.push([Math.round(lastRan - t0), Math.round(gap)]);
        calmSince = t;
        calmRan = now;
      }
      last = t;
      lastRan = now;
      if (now - t0 >= timeout) return finish(false, now);
      if (Math.min(t - calmSince, now - calmRan) >= windowMs) return finish(true, now);
      frame = requestAnimationFrame(tick);
    };
    // no frame at all (a hidden page): the deadline still answers
    const timer = setTimeout(() => finish(false, performance.now()), timeout);
    frame = requestAnimationFrame(tick);
  }), { windowMs, gapMs, timeout });
  expect(r.ok, `the page at rest (frames ≤ ${gapMs} ms apart for ${windowMs} ms) within ${timeout} ms: ${JSON.stringify(r)}`).toBe(true);
  return r.waited;
}
