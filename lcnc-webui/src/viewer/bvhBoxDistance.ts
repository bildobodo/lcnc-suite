// three-mesh-bvh's OrientedBox.distanceToBox (0.9.14, still in 0.9.15) builds
// the axis-aligned box's edges with `max[f2]` where `max[f3]` belongs, so its
// edge-to-edge distances run against the wrong edges and the box-to-box
// distance can come out too LARGE. closestPointToGeometry prunes every bound
// at or past its threshold by exactly that distance: a bounded query then
// skips the bounds that hold the closest triangles and answers "nothing
// nearer" — 120 mm apart, asked below 121, it said none (the TWP gantry's
// saddle plates and side walls, the estimator hunt 2026-10-07). The sweep's
// pairDistance reads such an answer as "beyond the horizon" and its
// certificate jumps — the class of the 2026-10-06 horizon bug.
//
// The correction is the library's own algorithm with the right edges and a
// textbook segment distance (Ericson, Real-Time Collision Detection 5.1.9):
// boxes the library's separating-axis test cannot separate are 0 apart
// (it tests 6 of the 15 axes — it may call separated boxes intersecting,
// which only prunes less); separated ones are closest at a corner against
// the other box or at an edge pair. bvhBoxDistance.test.ts holds it to an
// exact reference and checks that the library's original is still wrong —
// when an update fixes it, that test says this file can go.
import * as THREE from "three";
import { OrientedBox } from "three-mesh-bvh";
import { flatEdgeKernel } from "./boxEdges";

// Resident synchronous scratch, like the vector scratch below.
const edgeKernel = flatEdgeKernel();

const _c = new THREE.Vector3(), _q = new THREE.Vector3();
const _corners = Array.from({ length: 8 }, () => new THREE.Vector3());

function distanceToBox(this: any, box: THREE.Box3, threshold = 0, target1: THREE.Vector3 | null = null, target2: THREE.Vector3 | null = null): number {
  if (this.needsUpdate) this.update();
  if (this.intersectsBox(box)) {
    if (target1 || target2) {
      box.getCenter(_q);
      this.closestPointToPoint(_q, _c);
      box.clampPoint(_c, _q);
      if (target1) target1.copy(_c);
      if (target2) target2.copy(_q);
    }
    return 0;
  }
  const thr2 = threshold * threshold;
  const pts: THREE.Vector3[] = this.points;
  const { min, max } = box;
  let best = Infinity;
  const take = (d: number, p: THREE.Vector3, q: THREE.Vector3) => {
    if (d >= best) return false;
    best = d;
    if (target1) target1.copy(p);
    if (target2) target2.copy(q);
    return d < thr2;
  };
  for (const p of pts) {
    _q.copy(p).clamp(min, max);
    if (take(p.distanceToSquared(_q), p, _q)) return Math.sqrt(best);
  }
  for (let i = 0; i < 8; i++) {
    const c = _corners[i]!.set(i & 1 ? max.x : min.x, i & 2 ? max.y : min.y, i & 4 ? max.z : min.z);
    this.closestPointToPoint(c, _q);
    if (take(c.distanceToSquared(_q), _q, c)) return Math.sqrt(best);
  }
  const data = edgeKernel.data;
  for (let i = 0; i < 8; i++) {
    const p = pts[i]!, c = _corners[i]!, k = i * 3;
    data[k] = p.x; data[k + 1] = p.y; data[k + 2] = p.z;
    data[24 + k] = c.x; data[25 + k] = c.y; data[26 + k] = c.z;
  }
  best = edgeKernel.run(best, thr2);
  if (data[54]) {
    if (target1) target1.set(data[48]!, data[49]!, data[50]!);
    if (target2) target2.set(data[51]!, data[52]!, data[53]!);
  }
  return Math.sqrt(best);
}

/** The library's own distanceToBox, kept for the test that shows it is still wrong. */
export const libraryDistanceToBox: (...args: any[]) => number = (OrientedBox.prototype as any).distanceToBox;

/** Puts the corrected distanceToBox on OrientedBox — every closest-point
 *  query of the library uses it. Idempotent. */
export function installBoxDistanceFix(): void {
  (OrientedBox.prototype as any).distanceToBox = distanceToBox;
}
export const fixedDistanceToBox = distanceToBox;
