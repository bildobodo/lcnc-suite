// When a viewer picture may be read (the parallel measurement, 2026-11-03):
// a fixed wait after a view preset or a scene change was read mid-turn or
// before the frame under load. These wait for what the reading needs.
import { expect, type Page } from "./test";

/** The top view (z+) stands: X to the right, Y up on the page, the map the
 *  same in two reads a frame apart — the preset turns over 300 ms of frames,
 *  and a map read 400 ms after it began was taken mid-turn under load: the
 *  soup laid off screen, "measured 0" (the parallel measurement, 2026-11-03). */
export async function topViewStands(page: Page) {
  let last = "";
  await expect.poll(async () => {
    const [o, ex, ey] = (await page.evaluate(() => window.__viewerDiag!.projectPoints!([[0, 0, 0], [100, 0, 0], [0, 100, 0]])))!;
    await framesDrawn(page, 1);
    const now = JSON.stringify([o, ex, ey]);
    const top = Math.abs(ex!.y - o!.y) < 0.5 && Math.abs(ey!.x - o!.x) < 0.5 && ex!.x > o!.x && ey!.y < o!.y;
    const still = top && now === last;
    last = now;
    return still;
  }, { message: "the top view stands", intervals: [50] }).toBe(true);
}
/** The eye stands in direction `dir` from its target (at `dist`, where the
 *  view sets one): the same pose in two reads a frame apart, and that pose
 *  drawn. A screenshot 500 ms after a preset met a frame of the turn under
 *  load, the segments projected from the pose after it (merge gate 2026-12-17). */
export async function cameraStands(page: Page, dir: readonly number[], dist?: number) {
  let last = "";
  await expect.poll(async () => {
    const cam = (await page.evaluate(() => window.__viewerDiag!.getCamera!()))!;
    await framesDrawn(page, 1);
    const eye = cam.position.map((v, i) => v - cam.target[i]!), r = Math.hypot(...eye);
    const off = Math.hypot(...eye.map((v, i) => v / r - dir[i]! / Math.hypot(...dir)));
    const there = off < 0.005 && (dist === undefined || Math.abs(r / dist - 1) < 0.001);
    const now = JSON.stringify(cam.position), still = there && now === last;
    last = now;
    return still;
  }, { message: "the view stands", intervals: [50] }).toBe(true);
  await framesDrawn(page, 2);
}
/** `n` frames drawn after this point (the viewer draws in its own frame). */
export const framesDrawn = (page: Page, n = 2) => page.evaluate(n => new Promise<void>(done => {
  const step = (k: number) => (k ? requestAnimationFrame(() => step(k - 1)) : done());
  step(n);
}), n);
