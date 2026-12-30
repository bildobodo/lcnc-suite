import { expect, it } from "vitest";
import * as THREE from "three";
import { OrientedBox } from "three-mesh-bvh";
import { fixedDistanceToBox } from "./bvhBoxDistance";
import { flatEdgeKernel } from "./boxEdges";

import { referenceDistanceToBox } from "./boxDistanceReference.fixture";
function rng(seed: number) { return () => { seed = Math.imul(seed, 1664525) + 1013904223 | 0; return (seed >>> 0) / 4294967296; }; }
function answer(obb: OrientedBox, box: THREE.Box3, threshold: number, reference: boolean) {
  const a = new THREE.Vector3(91, 92, 93), b = new THREE.Vector3(94, 95, 96);
  const d = (reference ? referenceDistanceToBox : fixedDistanceToBox).call(obb, box, threshold, a, b);
  return [d, ...a.toArray(), ...b.toArray()];
}
it("flat preserves distance and both witnesses, including ties and exact thresholds", () => {
  const rand = rng(141214);
  let compared = 0;
  for (let k = 0; k < 2400; k++) {
    const h = () => new THREE.Vector3(rand() * 80, rand() * 20, k % 7 ? rand() * 5 : 0);
    const h1 = h(), h2 = h();
    const q = k % 4 ? new THREE.Quaternion().setFromEuler(new THREE.Euler(rand() * 6, rand() * 6, rand() * 6)) : new THREE.Quaternion();
    const m = new THREE.Matrix4().compose(new THREE.Vector3(rand() * 300 - 150, rand() * 300 - 150, rand() * 300 - 150), q, new THREE.Vector3(1, 1, 1));
    const obb = new OrientedBox(new THREE.Vector3(), new THREE.Vector3());
    obb.set(h1.clone().negate(), h1, m);
    const box = new THREE.Box3(h2.clone().negate(), h2);
    const distance = answer(obb, box, 0, true)[0]!;
    for (const threshold of [0, 1e-4, 2, 120, distance, distance + 1e-10]) {
      const expected = answer(obb, box, threshold, true);
      {
        const actual = answer(obb, box, threshold, false);
        expect(actual.map((v, i) => Object.is(v, expected[i])), `case ${k}, threshold ${threshold}`).toEqual(new Array(7).fill(true));
        expect(Object.is(fixedDistanceToBox.call(obb, box, threshold, null, null), expected[0]), `case ${k}, no points asked for`).toBe(true);
        compared++;
      }
    }
  }
  expect(compared).toBe(14400);
});

// The vector reference deliberately keeps the old arithmetic and edge order.
function reference(data: Float64Array, best: number, thr2: number) {
  const point = (base: number, i: number) => new THREE.Vector3().fromArray(data, base + i * 3);
  const edges: [number, number][] = [];
  for (let i = 0; i < 8; i++) for (let bit = 0; bit < 3; bit++) if (!(i & (1 << bit))) edges.push([i, i | (1 << bit)]);
  const clamp = (v: number) => Math.min(1, Math.max(0, v));
  data[54] = 0;
  for (const [i, j] of edges) for (const [k, l] of edges) {
    const p = point(0, i), u = point(24, k), d1 = point(0, j).sub(p), d2 = point(24, l).sub(u), r = p.clone().sub(u);
    const aa = d1.dot(d1), e = d2.dot(d2), f = d2.dot(r);
    let s: number, t: number;
    if (aa <= 1e-12 && e <= 1e-12) { s = 0; t = 0; }
    else if (aa <= 1e-12) { s = 0; t = clamp(f / e); }
    else {
      const c = d1.dot(r);
      if (e <= 1e-12) { t = 0; s = clamp(-c / aa); }
      else {
        const bb = d1.dot(d2), den = aa * e - bb * bb;
        s = den !== 0 ? clamp((bb * f - c * e) / den) : 0;
        t = (bb * s + f) / e;
        if (t < 0) { t = 0; s = clamp(-c / aa); }
        else if (t > 1) { t = 1; s = clamp((bb - c) / aa); }
      }
    }
    const a = p.clone().addScaledVector(d1, s), b = u.clone().addScaledVector(d2, t), d = a.distanceToSquared(b);
    if (d >= best) continue;
    best = d; a.toArray(data, 48); b.toArray(data, 51); data[54] = 1;
    if (d < thr2) return best;
  }
  return best;
}
it("the flat arithmetic preserves degenerate, subnormal, signed-zero, overflow and NaN arithmetic", () => {
  const kernels = [flatEdgeKernel()], rand = rng(8765);
  for (let k = 0; k < 1000; k++) {
    const scale = [0, -0, 1e-160, 1e-7, 1, 1e150, 1e160, Infinity, NaN][k % 9]!;
    const input = Float64Array.from({ length: 64 }, (_, j) => j < 48 ? (rand() - 0.5) * scale : 777);
    const expected = input.slice(), d = reference(expected, Infinity, k % 3 ? 0 : 4);
    for (const kernel of kernels) {
      kernel.data.set(input);
      const actual = kernel.run(Infinity, k % 3 ? 0 : 4);
      expect(Object.is(actual, d), `distance ${k}`).toBe(true);
      for (let j = 48; j <= 54; j++) expect(Object.is(kernel.data[j], expected[j]), `witness ${k}/${j}`).toBe(true);
    }
  }
});
