// The 12 x 12 edge pairs of two boxes in plain numbers: the hottest loop of the
// collision sweep. It was the same arithmetic on Vector3 objects; the order of
// the edges, of every operation and of the comparisons is kept, so distance and
// both points are bit-equal (boxEdges.test.ts against the old form).
// `data`: 0-23 the first box's corners, 24-47 the second's (x | y << 1 | z << 2),
// 48-53 the closest points, 54 whether an edge pair was nearer than `best`.
// One scratch per worker: synchronous, never re-entered.
export interface EdgeKernel {
  data: Float64Array;
  run: (best: number, thresholdSquared: number) => number;
}
const EDGES = [0, 1, 0, 2, 0, 4, 1, 3, 1, 5, 2, 3, 2, 6, 3, 7, 4, 5, 4, 6, 5, 7, 6, 7];
const clamp = (v: number) => Math.min(1, Math.max(0, v));

export function flatEdgeKernel(): EdgeKernel {
  const data = new Float64Array(64);
  return { data, run(best, thr2) {
    data[54] = 0;
    for (let i = 0; i < 24; i += 2) {
      const p = EDGES[i]! * 3, q = EDGES[i + 1]! * 3;
      const px = data[p]!, py = data[p + 1]!, pz = data[p + 2]!;
      const dx = data[q]! - px, dy = data[q + 1]! - py, dz = data[q + 2]! - pz;
      const aa = dx * dx + dy * dy + dz * dz;
      for (let j = 0; j < 24; j += 2) {
        const u = 24 + EDGES[j]! * 3, v = 24 + EDGES[j + 1]! * 3;
        const ux = data[u]!, uy = data[u + 1]!, uz = data[u + 2]!;
        const ex = data[v]! - ux, ey = data[v + 1]! - uy, ez = data[v + 2]! - uz;
        const rx = px - ux, ry = py - uy, rz = pz - uz;
        const e = ex * ex + ey * ey + ez * ez, f = ex * rx + ey * ry + ez * rz;
        let s: number, t: number;
        if (aa <= 1e-12 && e <= 1e-12) { s = 0; t = 0; }
        else if (aa <= 1e-12) { s = 0; t = clamp(f / e); }
        else {
          const c = dx * rx + dy * ry + dz * rz;
          if (e <= 1e-12) { t = 0; s = clamp(-c / aa); }
          else {
            const bb = dx * ex + dy * ey + dz * ez, den = aa * e - bb * bb;
            s = den !== 0 ? clamp((bb * f - c * e) / den) : 0;
            t = (bb * s + f) / e;
            if (t < 0) { t = 0; s = clamp(-c / aa); }
            else if (t > 1) { t = 1; s = clamp((bb - c) / aa); }
          }
        }
        const ax = px + dx * s, ay = py + dy * s, az = pz + dz * s;
        const bx = ux + ex * t, by = uy + ey * t, bz = uz + ez * t;
        const x = ax - bx, y = ay - by, z = az - bz;
        const d = x * x + y * y + z * z;
        if (d >= best) continue;
        best = d;
        data[48] = ax; data[49] = ay; data[50] = az;
        data[51] = bx; data[52] = by; data[53] = bz; data[54] = 1;
        if (d < thr2) return best;
      }
    }
    return best;
  } };
}
