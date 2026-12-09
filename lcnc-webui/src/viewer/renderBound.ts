// The viewer draws a pose only when it moved VISIBLY (F16, plan R631–R633).
//
// On a real machine `joint_pos` is the encoder feedback: it moves by a few
// micrometres on every status while the axes stand, and the exact compare
// in `applyState` made every status a full render (machine trace 21.11.:
// renders == status frames in every window, 1.6 M triangles each, the GPU
// 4–5 frames behind). The decision here is a BOUND, never a guess:
//
// For an object drawn from a local box B under the world matrices M₁ (the
// last drawn frame) and M₂ (now), the camera-space position V·M·p is affine
// in p — so the displacement Δ(p) = V·M₂·p − V·M₁·p is affine too, and the
// largest |Δ| per camera axis over B is taken at a corner (DX, DY, DZ), as
// is the smallest depth over both boxes (dmin). For a point visible in
// either pose (NDC within ±1, so |x/d| ≤ Tx = (1 + |P8|)/P0):
//     x₂/d₂ − x₁/d₁ = Δx/d₂ − (x₁/d₁)·Δd/d₂
// hence |Δu| ≤ fx·(DX + Tx·DZ)/dmin with fx = P0·W/2 (drawing-buffer px),
// and the same for v. Orthographic: |Δu| ≤ fx·DX. A point visible in
// neither pose changes no pixel. Composed joints and lever arms are inside
// M₁ / M₂ themselves (the whole chain's world matrices).
//
// The matrices compared are the ones a draw WOULD use: the caller runs the
// frame's preparation (billboards turned to the camera, pins sized to the
// screen, type labels posed, LOD and overlay gates, clip planes) before it
// asks — so an object oriented or sized at draw time needs no rule of its
// own (it replaces the plan's billboard origin rule, R631 answer).
//
// What the bound covers: projected geometric points and centre lines. It
// does NOT bound the orientation / width of strokes drawn with a width in
// screen space (LineMaterial, sized points) — the named exception of R632.
// A discrete change — an object shown, hidden (itself or through a parent),
// added or removed — always draws (MT632-01), checked before any bound.

import * as THREE from "three";

/** Half a drawing-buffer pixel: the budget agreed in R631. */
export const RENDER_BUDGET_PX = 0.5;

export interface ViewProjection {
  /** camera.matrixWorldInverse of the decision (equal to the drawn one —
   *  DrawnReference checks that before it bounds anything). */
  view: THREE.Matrix4;
  /** camera.projectionMatrix (zoom and view offset included). */
  projection: THREE.Matrix4;
  perspective: boolean;
  near: number;
  /** Drawing buffer in device pixels. */
  width: number;
  height: number;
}

const _v1 = new THREE.Matrix4(), _v2 = new THREE.Matrix4(), _p = new THREE.Vector3(), _a = new THREE.Vector3();

/** Upper bound (drawing-buffer px) of how far any point of `box` (local
 *  coordinates) moves on screen between the world matrices `m1` and `m2`;
 *  `Infinity` when no bound holds (a corner at or before the near plane, a
 *  box that is empty or not finite) — the caller then draws. */
export function projectedMotionBound(box: THREE.Box3, m1: THREE.Matrix4, m2: THREE.Matrix4,
                                     vp: ViewProjection): number {
  if (box.isEmpty()) return Infinity;
  const { min, max } = box;
  if (![min.x, min.y, min.z, max.x, max.y, max.z].every(Number.isFinite)) return Infinity;
  _v1.multiplyMatrices(vp.view, m1);
  _v2.multiplyMatrices(vp.view, m2);
  let dx = 0, dy = 0, dz = 0, dmin = Infinity;
  for (let i = 0; i < 8; i++) {
    _p.set(i & 1 ? max.x : min.x, i & 2 ? max.y : min.y, i & 4 ? max.z : min.z);
    _a.copy(_p).applyMatrix4(_v1);
    _p.applyMatrix4(_v2);
    dx = Math.max(dx, Math.abs(_p.x - _a.x));
    dy = Math.max(dy, Math.abs(_p.y - _a.y));
    dz = Math.max(dz, Math.abs(_p.z - _a.z));
    dmin = Math.min(dmin, -_a.z, -_p.z);   // the camera looks down −z: depth = −z
  }
  const e = vp.projection.elements;
  const fx = e[0]! * vp.width / 2, fy = e[5]! * vp.height / 2;
  if (!vp.perspective) return Math.hypot(fx * dx, fy * dy);
  if (!(dmin > vp.near)) return Infinity;
  const tx = (1 + Math.abs(e[8]!)) / e[0]!, ty = (1 + Math.abs(e[9]!)) / e[5]!;
  return Math.hypot(fx * (dx + tx * dz) / dmin, fy * (dy + ty * dz) / dmin);
}

/** Why a pose-only change draws (or "none": it does not). Counted per
 *  window in the viewer's perf record — the machine proof reads it. */
export type PoseDrawReason = "none" | "no-reference" | "camera" | "chain" | "set" | "box" | "bound";

export interface PoseDecision { draw: boolean; reason: PoseDrawReason; px: number }

/** Something drawn: a mesh (troika text and fat lines are meshes), a line,
 *  points or a sprite. */
export function isDrawable(o: THREE.Object3D): boolean {
  const x = o as unknown as Record<string, unknown>;
  return x.isMesh === true || x.isLine === true || x.isPoints === true || x.isSprite === true;
}

/** The local box an object is drawn from: an instanced / batched mesh's own
 *  (it covers its instances), else its geometry's — computed once when
 *  absent (static geometry). An object whose geometry changes in place keeps
 *  its box itself (the backplot) and may mark an empty box as drawing
 *  nothing (`userData.emptyBoxDrawsNothing`). */
export function drawnBox(o: THREE.Object3D): THREE.Box3 | null {
  const x = o as THREE.Mesh & { isInstancedMesh?: boolean; isBatchedMesh?: boolean;
    boundingBox?: THREE.Box3 | null; computeBoundingBox?: () => void };
  if (x.isInstancedMesh || x.isBatchedMesh) {
    if (!x.boundingBox) x.computeBoundingBox?.();
    return x.boundingBox ?? null;
  }
  const g = x.geometry as THREE.BufferGeometry | undefined;
  if (!g) return null;
  if (!g.boundingBox) g.computeBoundingBox();
  return g.boundingBox;
}

interface Entry { m: Float64Array; gen: number; obj: THREE.Object3D }

/** What the last draw showed: every visible drawable's world matrix (and the
 *  set itself), the camera's view / projection and the buffer size, and the
 *  values of the joints between the clip planes' frame and the clipped work
 *  (the bounds planes ride `machineFrameGrp`; a grazing cut can slide far on
 *  a tiny relative move — such a move always draws, by an EXACT compare, no
 *  tolerance). */
export class DrawnReference {
  private gen = 0;
  private readonly entries = new Map<number, Entry>();
  private readonly cam = new Float64Array(32);
  private camId = -1;
  private w = 0;
  private h = 0;
  private chain: number[] = [];
  private valid = false;

  /** After an actual draw of `scene` through `camera` (its matrices current). */
  record(scene: THREE.Object3D, camera: THREE.Camera, w: number, h: number, chain: readonly number[]): void {
    const gen = ++this.gen;
    scene.traverseVisible(o => {
      if (!isDrawable(o)) return;
      let e = this.entries.get(o.id);
      if (!e || e.obj !== o) { e = { m: new Float64Array(16), gen, obj: o }; this.entries.set(o.id, e); }
      e.m.set(o.matrixWorld.elements);
      e.gen = gen;
    });
    for (const [id, e] of this.entries) if (e.gen !== gen) this.entries.delete(id);
    this.cam.set(camera.matrixWorldInverse.elements, 0);
    this.cam.set(camera.projectionMatrix.elements, 16);
    this.camId = camera.id;
    this.w = w;
    this.h = h;
    this.chain = [...chain];
    this.valid = true;
  }

  /** A rebuild, a lost context, anything that leaves no comparable frame. */
  invalidate(): void { this.valid = false; }

  /** Was `o` drawn in the last frame (diagnostics, the ghost guard)? */
  drew(o: THREE.Object3D): boolean { return this.valid && this.entries.get(o.id)?.obj === o; }

  /** Each object of the last frame with the world matrix it was drawn with
   *  (diagnostics: an oracle independent of the bound reads it). */
  forEachDrawn(cb: (o: THREE.Object3D, drawn: ArrayLike<number>) => void): void {
    if (!this.valid) return;
    for (const e of this.entries.values()) cb(e.obj, e.m);
  }

  /** For a change of the POSE alone, the frame prepared: must it draw? */
  decide(scene: THREE.Object3D, camera: THREE.Camera & { near: number; isPerspectiveCamera?: boolean },
         w: number, h: number, chain: readonly number[]): PoseDecision {
    if (!this.valid) return { draw: true, reason: "no-reference", px: Infinity };
    if (camera.id !== this.camId || w !== this.w || h !== this.h
        || !sameElements(this.cam, 0, camera.matrixWorldInverse.elements)
        || !sameElements(this.cam, 16, camera.projectionMatrix.elements)) {
      return { draw: true, reason: "camera", px: Infinity };
    }
    if (chain.length !== this.chain.length || chain.some((v, i) => v !== this.chain[i])) {
      return { draw: true, reason: "chain", px: Infinity };
    }
    const vp: ViewProjection = { view: camera.matrixWorldInverse, projection: camera.projectionMatrix,
      perspective: camera.isPerspectiveCamera === true, near: camera.near, width: w, height: h };
    const r = { seen: 0, reason: "none" as PoseDrawReason, worst: 0 };
    scene.traverseVisible(o => {
      if (r.reason !== "none" || !isDrawable(o)) return;
      r.seen++;
      const e = this.entries.get(o.id);
      if (!e || e.obj !== o) { r.reason = "set"; return; }              // new or newly shown
      if (sameElements(e.m, 0, o.matrixWorld.elements)) return;         // did not move
      const box = drawnBox(o);
      if (!box) { r.reason = "box"; return; }
      if (box.isEmpty() && o.userData.emptyBoxDrawsNothing === true) return;
      _m1.fromArray(e.m);
      const px = projectedMotionBound(box, _m1, o.matrixWorld, vp);
      if (!Number.isFinite(px)) { r.reason = "box"; return; }
      if (px > r.worst) r.worst = px;
      if (px >= RENDER_BUDGET_PX) r.reason = "bound";
    });
    if (r.reason === "none" && r.seen !== this.entries.size) r.reason = "set";   // something left the set
    const finite = r.reason === "none" || r.reason === "bound";
    return { draw: r.reason !== "none", reason: r.reason, px: finite ? r.worst : Infinity };
  }
}

const _m1 = new THREE.Matrix4();

function sameElements(a: Float64Array, at: number, b: ArrayLike<number>): boolean {
  for (let i = 0; i < 16; i++) if (a[at + i] !== b[i]) return false;
  return true;
}
