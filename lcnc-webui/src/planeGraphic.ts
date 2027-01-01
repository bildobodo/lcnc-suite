// The approved above-table orthographic view (19/21b), in page pixels.
// Labels are not scaled with the model. The picture is explanatory stock,
// never collision geometry or a clearance promise.
export type V3 = readonly [number, number, number];
export type V2 = readonly [number, number];
export const dot3 = (a: V3, b: V3) => a.reduce((sum, v, i) => sum + v * b[i]!, 0);
export const cross3 = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const right: V3 = [Math.sqrt(3) / 2, .5, 0], up: V3 = [-Math.sqrt(1 / 8), Math.sqrt(3 / 8), Math.SQRT1_2];
export const camera = cross3(right, up);
export const projectPlane = (v: V3): V2 => [dot3(right, v), -dot3(up, v)];
export const add3 = (a: V3, b: V3): V3 => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
export const sub3 = (a: V3, b: V3): V3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
export const scale3 = (a: V3, s: number): V3 => [a[0] * s, a[1] * s, a[2] * s];
export function tableTurn(v: V3, a: number): V3 {
  const t = a * Math.PI / 180, c = Math.cos(t), s = Math.sin(t);
  return [v[0], c * v[1] + s * v[2], -s * v[1] + c * v[2]];
}
export function headDirection(b: number, c: number, nutation: number): V3 {
  const br = b * Math.PI / 180, cr = c * Math.PI / 180, nu = nutation * Math.PI / 180;
  const s = Math.sin(nu), k = Math.cos(nu), x = s * Math.sin(br), y = s * k * (1 - Math.cos(br));
  return [Math.cos(cr) * x - Math.sin(cr) * y, Math.sin(cr) * x + Math.cos(cr) * y, k * k + s * s * Math.cos(br)];
}
export const glyphAngle = (v: V3) => { const [x, y] = projectPlane(v); return Math.atan2(x, -y) * 180 / Math.PI; };
export function guideArrow(a: V2, b: V2, head = 11): string {
  const l = Math.hypot(b[0] - a[0], b[1] - a[1]);
  if (l < 1e-6) return '';
  const x = (b[0] - a[0]) / l, y = (b[1] - a[1]) / l, h = head, w = head * 8 / 11;
  return `M${a}L${b}M${b[0] - x * h - y * w},${b[1] - y * h + x * w}L${b}L${b[0] - x * h + y * w},${b[1] - y * h - x * w}`;
}
export interface Rect { left: number; right: number; top: number; bottom: number }
/** Projected drawing points, with fixed-size pixel footprints (stroke or glyph). */
export interface PlotAnchor { at: V2; box?: Rect }
export function fitPlanePicture(anchors: readonly PlotAnchor[], width: number, height: number, padding: number) {
  const zero: Rect = { left: 0, right: 0, top: 0, bottom: 0 };
  let gain = Infinity;
  for (const a of anchors) for (const b of anchors) {
    const ab = a.box ?? zero, bb = b.box ?? zero;
    const dx = a.at[0] - b.at[0], dy = a.at[1] - b.at[1];
    if (dx > 1e-9) gain = Math.min(gain, (width - 2 * padding - ab.right + bb.left) / dx);
    if (dy > 1e-9) gain = Math.min(gain, (height - 2 * padding - ab.bottom + bb.top) / dy);
  }
  gain = Number.isFinite(gain) ? Math.max(0, gain) : 1;
  const xs = anchors.flatMap(a => [a.at[0] * gain + (a.box ?? zero).left, a.at[0] * gain + (a.box ?? zero).right]);
  const ys = anchors.flatMap(a => [a.at[1] * gain + (a.box ?? zero).top, a.at[1] * gain + (a.box ?? zero).bottom]);
  return { gain, x: (width - Math.min(...xs) - Math.max(...xs)) / 2,
    y: (height - Math.min(...ys) - Math.max(...ys)) / 2 };
}
const overlap = (a: Rect, b: Rect) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
function crosses([a, b]: readonly V2[], r: Rect): boolean {
  if (!a || !b) return false;
  const dx = b[0] - a[0], dy = b[1] - a[1]; let lo = 0, hi = 1;
  for (const [p, q] of [[-dx, a[0] - r.left], [dx, r.right - a[0]], [-dy, a[1] - r.top], [dy, r.bottom - a[1]]]) {
    if (p === 0) { if (q! < 0) return false; continue; }
    const t = q! / p!; if (p! < 0) lo = Math.max(lo, t); else hi = Math.min(hi, t); if (lo > hi) return false;
  }
  return true;
}
const candidates: V2[] = [];
for (let x = -112; x <= 112; x += 8) for (let y = -112; y <= 112; y += 8) candidates.push([x, y]);
candidates.sort((a, b) => a[0] ** 2 + a[1] ** 2 - b[0] ** 2 - b[1] ** 2);
export function planeLabel(preferred: V2, segments: readonly (readonly V2[])[], occupied: Rect[], width: number, height: number,
                           font: number, local?: { at: V2; radius: number; padding: number; top: number; halfWidth?: number; closestTo?: V2 }): V2 | null {
  let nearest: { at: V2; rect: Rect; gap: number } | null = null;
  for (const [dx, dy] of candidates) {
    const x = preferred[0] + dx, y = preferred[1] + dy;
    if (local && Math.hypot(x - local.at[0], y - font * .35 - local.at[1]) > local.radius) continue;
    const half = local?.halfWidth ?? font * .65;
    const r = { left: x - half, right: x + half, top: y - font, bottom: y + font * .3 };
    const padding = local?.padding ?? 8;
    if (r.left < padding || r.right > width - padding || r.top < (local?.top ?? 55) || r.bottom > height - padding) continue;
    if (occupied.some(o => overlap(r, o)) || segments.some(s => crosses(s, r))) continue;
    if (!local?.closestTo) { occupied.push(r); return [x, y]; }
    // For a wide annotation the near EDGE, not its centre, belongs beside
    // the feature. A label above the whole probe can have a closer centre.
    const [px, py] = local.closestTo;
    const gap = Math.hypot(Math.max(r.left - px, 0, px - r.right), Math.max(r.top - py, 0, py - r.bottom));
    if (!nearest || gap < nearest.gap) nearest = { at: [x, y], rect: r, gap };
  }
  if (nearest) { occupied.push(nearest.rect); return nearest.at; }
  return null; // no line-free position in the requested region
}
