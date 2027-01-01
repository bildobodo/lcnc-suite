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
export function guideArrow(a: V2, b: V2): string {
  const l = Math.hypot(b[0] - a[0], b[1] - a[1]);
  if (l < 1e-6) return '';
  const x = (b[0] - a[0]) / l, y = (b[1] - a[1]) / l, h = 11, w = 8;
  return `M${a}L${b}M${b[0] - x * h - y * w},${b[1] - y * h + x * w}L${b}L${b[0] - x * h + y * w},${b[1] - y * h - x * w}`;
}
export interface Rect { left: number; right: number; top: number; bottom: number }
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
                           font: number): V2 | null {
  for (const [dx, dy] of candidates) {
    const x = preferred[0] + dx, y = preferred[1] + dy;
    const r = { left: x - font * .65, right: x + font * .65, top: y - font, bottom: y + font * .3 };
    if (r.left < 8 || r.right > width - 8 || r.top < 55 || r.bottom > height - 8) continue;
    if (occupied.some(o => overlap(r, o)) || segments.some(s => crosses(s, r))) continue;
    occupied.push(r); return [x, y];
  }
  return null; // caller's reserved, line-free legend row
}
