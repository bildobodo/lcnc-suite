// The scan grid as a picture (guided surface map, stage 3): work coordinates
// on a drawing seen from above, the frame to drag, and why a grid
// makes no scan. Pure — the picture (GridPicture.vue) only draws and listens.

export interface GridRect { x0: number; x1: number; y0: number; y1: number }
export interface GridJob extends GridRect { nx: number; ny: number }
/** What a finger takes: the sides that go with it — two at a corner, one at a
 *  side's own handle, none inside the frame: there all four go (operator 2026-12-28). */
export interface GridGrip { x?: "x0" | "x1"; y?: "y0" | "y1" }
export const GRID_CORNERS: readonly Required<GridGrip>[] = [
  { x: "x0", y: "y0" }, { x: "x1", y: "y0" }, { x: "x0", y: "y1" }, { x: "x1", y: "y1" }];
export const GRID_SIDES: readonly GridGrip[] = [{ x: "x0" }, { x: "x1" }, { y: "y0" }, { y: "y1" }];
/** The whole frame. */
export const GRID_BODY: GridGrip = {};

/** The drawing's window: `scale` px per unit, Y up. */
export interface GridView { scale: number; left: number; bottom: number; height: number }

/** More points than this are one dark field: the picture draws none of them. */
export const DRAWN = 2000;
/** The points of a grid that can be told apart; none past DRAWN — asked before
 *  the first is made (a typed 5000 × 5000 froze the page, Codex R829 MT-I332). */
export const drawnPoints = (g: GridJob): [number, number][] => g.nx * g.ny <= DRAWN ? gridPoints(g) : [];

/** Where the scan's points `missed` (column, row) lie — of more than can be told
 *  apart the newest: bounded before the first is placed (Codex R830 MT-I332).
 *  How many there were is the status's to say. */
export const missedPlaces = (g: GridJob, missed: readonly (readonly [number, number])[]): [number, number][] =>
  missed.slice(-DRAWN).map(([c, r]) => [g.x0 + c * (g.x1 - g.x0) / (g.nx - 1), g.y0 + r * (g.y1 - g.y0) / (g.ny - 1)]);

const finite = (...v: number[]) => v.every(Number.isFinite);

/** Why the routine would refuse this grid (surface_scan.ngc o100–o105), in the
 *  fields' words; null = it scans. */
export function gridRefusal(g: GridJob): string | null {
  if (!finite(g.x0, g.x1, g.y0, g.y1, g.nx, g.ny)) return "Fill in every field of the grid";
  if (g.x1 <= g.x0) return "X Max must be above X Min";
  if (g.y1 <= g.y0) return "Y Max must be above Y Min";
  if (!Number.isInteger(g.nx) || !Number.isInteger(g.ny) || g.nx < 2 || g.ny < 2) return "At least 2 points each way";
  return null;
}

/** Everything of `rects` in the window, the same scale both ways, centred.
 *  `pad`: px kept free for the corners' handles and the labels. */
export function gridView(rects: readonly GridRect[], width: number, height: number, pad: { left: number; right: number; top: number; bottom: number }): GridView {
  const all = rects.filter(r => finite(r.x0, r.x1, r.y0, r.y1));
  const x0 = Math.min(...all.map(r => Math.min(r.x0, r.x1))), x1 = Math.max(...all.map(r => Math.max(r.x0, r.x1)));
  const y0 = Math.min(...all.map(r => Math.min(r.y0, r.y1))), y1 = Math.max(...all.map(r => Math.max(r.y0, r.y1)));
  const w = Math.max(width - pad.left - pad.right, 1), h = Math.max(height - pad.top - pad.bottom, 1);
  const sx = x1 - x0, sy = y1 - y0;
  const scale = !all.length || (sx <= 0 && sy <= 0) ? 1 : Math.min(sx > 0 ? w / sx : Infinity, sy > 0 ? h / sy : Infinity);
  const cx = all.length ? (x0 + x1) / 2 : 0, cy = all.length ? (y0 + y1) / 2 : 0;
  return { scale, left: cx - (pad.left + w / 2) / scale, bottom: cy - (pad.bottom + h / 2) / scale, height };
}
export const toPx = (v: GridView, x: number, y: number): [number, number] =>
  [(x - v.left) * v.scale, v.height - (y - v.bottom) * v.scale];
export const fromPx = (v: GridView, px: number, py: number): [number, number] =>
  [px / v.scale + v.left, (v.height - py) / v.scale + v.bottom];

/** The step a dragged corner lands on: a whole mm, a twentieth of an inch. */
export const dragStep = (inch: boolean): number => (inch ? 0.05 : 1);
const onStep = (v: number, step: number) => Number((Math.round(v / step) * step).toFixed(3));

/** `rect` as the press found it, the finger (dx, dy) further. A side lands on
 *  the step and never passes the opposite one — a frame is not turned inside
 *  out by a finger. The whole frame goes by whole steps: its size stays what
 *  it was, to the last digit typed. A side the finger did not move stays. */
export function dragGrip(rect: GridRect, g: GridGrip, dx: number, dy: number, step: number): GridRect {
  if (!g.x && !g.y) {
    const sx = onStep(dx, step), sy = onStep(dy, step), to = (v: number, d: number) => Number((v + d).toFixed(6));
    return { x0: to(rect.x0, sx), x1: to(rect.x1, sx), y0: to(rect.y0, sy), y1: to(rect.y1, sy) };
  }
  // the opposite side in steps; one that lies ON a step counts as it, whatever
  // its last bit says (0.15 / 0.05 = 2.9999…, Codex R878 MT-I398)
  const side = (v: number, low: boolean, other: number) => {
    const n = Math.round(v / step), at = other / step;
    return onStep((low ? Math.min(n, Math.ceil(at - 1e-6) - 1) : Math.max(n, Math.floor(at + 1e-6) + 1)) * step, step);
  };
  const out = { ...rect };
  if (g.x && dx) out[g.x] = side(rect[g.x] + dx, g.x === "x0", g.x === "x0" ? rect.x1 : rect.x0);
  if (g.y && dy) out[g.y] = side(rect[g.y] + dy, g.y === "y0", g.y === "y0" ? rect.y1 : rect.y0);
  return out;
}

// ── The finger at the picture's edge (operator 2026-12-28: "man kann immer nur
// bis zum rand der vorschau ziehen") ──
/** This near to the edge the picture opens up, px. */
export const EDGE = 18;
/** A finger that went down near the edge has to go this much further out first, px. */
const OUTWARD = 6;
/** No picture shows more than this, per 1 mm of step: what a machine can have. */
const WIDEST = 20000;
/** How far past the edge's band the finger is: < 0 left / up, > 0 right / down, 0 inside. */
export function pastEdge(at: number, pressed: number, size: number): number {
  const low = Math.min(EDGE, pressed - OUTWARD), high = Math.max(size - EDGE, pressed + OUTWARD);
  return at < low ? at - low : at > high ? at - high : 0;
}
/** The window after `ms` with the finger (ex, ey) past the edge: everything
 *  smaller toward the side opposite the finger, so what was seen stays seen
 *  and the finger reaches further. The further out, the faster. */
export function openView(v: GridView, ex: number, ey: number, ms: number, width: number, step: number): GridView {
  const past = Math.max(Math.abs(ex), Math.abs(ey));
  if (!past || ms <= 0) return v;
  const least = width / (WIDEST * step);
  const scale = Math.max(v.scale * Math.exp(-(0.4 + 0.8 * Math.min(past / 40, 1)) * Math.min(ms, 100) / 1000), Math.min(least, v.scale));
  const px = ex > 0 ? 0 : ex < 0 ? width : width / 2, py = ey > 0 ? 0 : ey < 0 ? v.height : v.height / 2;
  const [x, y] = fromPx(v, px, py);
  return { ...v, scale, left: x - px / scale, bottom: y - (v.height - py) / scale };
}

/** How far a handle reaches INTO the frame, px: at most half a finger, and
 *  never more than a quarter of the side — the middle is the frame's own. */
export const inward = (side: number): number => Math.min(22, Math.max(side, 0) / 4);

/** The frame around the program's cuts: outward to the step, so no cut lies
 *  beside it. */
export function fitRect(cuts: GridRect, step: number): GridRect {
  const down = (v: number) => onStep(Math.floor(v / step + 1e-6) * step, step), up = (v: number) => onStep(Math.ceil(v / step - 1e-6) * step, step);
  const r = { x0: down(cuts.x0), x1: up(cuts.x1), y0: down(cuts.y0), y1: up(cuts.y1) };
  if (r.x1 <= r.x0) { r.x0 = onStep(r.x0 - step, step); r.x1 = onStep(r.x1 + step, step); }
  if (r.y1 <= r.y0) { r.y0 = onStep(r.y0 - step, step); r.y1 = onStep(r.y1 + step, step); }
  return r;
}

/** The scan's points in the routine's order: rows along X, there and back. */
export function gridPoints(g: GridJob): [number, number][] {
  if (gridRefusal(g) !== null) return [];
  const out: [number, number][] = [];
  for (let r = 0; r < g.ny; r++) for (let i = 0; i < g.nx; i++) {
    const c = r % 2 ? g.nx - 1 - i : i;
    out.push([g.x0 + c * (g.x1 - g.x0) / (g.nx - 1), g.y0 + r * (g.y1 - g.y0) / (g.ny - 1)]);
  }
  return out;
}
