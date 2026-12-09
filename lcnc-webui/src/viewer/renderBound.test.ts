import { describe, expect, it } from "vitest";
import * as THREE from "three";
import { DrawnReference, projectedMotionBound, RENDER_BUDGET_PX, type ViewProjection } from "./renderBound";

const W = 1920, H = 1080;
const vec = (x: number, y: number, z: number) => new THREE.Vector3(x, y, z);

function cam(perspective: boolean): THREE.PerspectiveCamera | THREE.OrthographicCamera {
  const c = perspective ? new THREE.PerspectiveCamera(45, W / H, 0.1, 1000)
    : new THREE.OrthographicCamera(-10 * W / H, 10 * W / H, 10, -10, 0.1, 1000);
  c.updateMatrixWorld(true);
  return c;
}
function vpOf(c: THREE.PerspectiveCamera | THREE.OrthographicCamera): ViewProjection {
  c.updateMatrixWorld(true);
  return { view: c.matrixWorldInverse, projection: c.projectionMatrix,
           perspective: (c as THREE.PerspectiveCamera).isPerspectiveCamera === true, near: c.near, width: W, height: H };
}
/** The screen distance (drawing-buffer px) of one point between two poses,
 *  by direct projection — the oracle the bound is held against. */
function projected(c: THREE.Camera, p: THREE.Vector3, m1: THREE.Matrix4, m2: THREE.Matrix4) {
  const a = p.clone().applyMatrix4(m1).project(c), b = p.clone().applyMatrix4(m2).project(c);
  const inView = (q: THREE.Vector3) => Math.max(Math.abs(q.x), Math.abs(q.y), Math.abs(q.z)) <= 1;
  return { visible: inView(a) || inView(b), px: Math.hypot((b.x - a.x) * W / 2, (b.y - a.y) * H / 2) };
}

describe("projectedMotionBound — the counter-cases of Codex R631 (MT631-01)", () => {
  // from/to and the measured distances of maschinentag.r631.codex-projection.json
  const cases = [
    { name: "perspective, scene centre beside the view axis", persp: true,
      from: [7, 0, -10], to: [7, 0.004212101089865522, -10], actualPx: 0.5491212251709514 },
    { name: "perspective, motion along the view direction too", persp: true,
      from: [7, 0, -10], to: [7.003048377133668, 0, -9.997866136006433], actualPx: 0.592266394512464 },
    { name: "rotary lever arm (rotation about Z through the origin)", persp: false,
      from: [10, 0, -10], theta: 0.009074074074074073, actualPx: 4.899983189174824 },
    { name: "two accumulated linear joints on one body", persp: false,
      from: [0, 0, -10], to: [0.01111111111111111, 0, -10], actualPx: 0.5999999999999999 },
  ];
  for (const k of cases) {
    it(k.name, () => {
      const c = cam(k.persp), a = vec(...(k.from as [number, number, number]));
      const box = new THREE.Box3(a.clone().addScalar(-0.1), a.clone().addScalar(0.1));
      const m1 = new THREE.Matrix4();
      const m2 = k.theta !== undefined ? new THREE.Matrix4().makeRotationZ(k.theta)
        : new THREE.Matrix4().makeTranslation(...vec(...(k.to as [number, number, number])).sub(a).toArray());
      // the oracle agrees with the recorded distance
      expect(projected(c, a, m1, m2).px).toBeCloseTo(k.actualPx, 6);
      expect(projectedMotionBound(box, m1, m2, vpOf(c))).toBeGreaterThanOrEqual(k.actualPx);
    });
  }
  it("composed joints: the bound reads the chain's world matrices, not each joint alone", () => {
    const c = cam(false), box = new THREE.Box3(vec(-0.1, -0.1, -10.1), vec(0.1, 0.1, -9.9));
    const half = new THREE.Matrix4().makeTranslation(0.0055555, 0, 0);
    const m2 = new THREE.Matrix4().multiplyMatrices(half, half);   // two joints, each ~0.3 px
    expect(projectedMotionBound(box, new THREE.Matrix4(), half, vpOf(c))).toBeLessThan(0.5);
    expect(projectedMotionBound(box, new THREE.Matrix4(), m2, vpOf(c))).toBeGreaterThanOrEqual(0.5);
  });
});

describe("projectedMotionBound — never below the projected distance", () => {
  it("1000 deterministic cameras, boxes and small composed motions (perspective, orthographic, zoom, view offset)", () => {
    let seed = 633;
    const rnd = () => { seed = (Math.imul(1664525, seed) + 1013904223) >>> 0; return seed / 2 ** 32; };
    let compared = 0, unbounded = 0;
    for (let i = 0; i < 1000; i++) {
      const c = cam(i % 2 === 0);
      c.zoom = 0.5 + 3 * rnd();
      if (i % 3 === 0) c.setViewOffset(W * 2, H * 2, Math.floor(rnd() * W), Math.floor(rnd() * H), W, H);
      c.updateProjectionMatrix();
      const half = vec(0.1 + 2 * rnd(), 0.1 + 2 * rnd(), 0.1 + 2 * rnd());
      const box = new THREE.Box3(half.clone().negate(), half);
      const m1 = new THREE.Matrix4().compose(vec((rnd() - 0.5) * 30, (rnd() - 0.5) * 20, -2 - rnd() * 30),
        new THREE.Quaternion().setFromEuler(new THREE.Euler(rnd(), rnd(), rnd())), vec(1, 1, 1));
      // a lever arm: rotate about an axis away from the box
      const pivot = vec((rnd() - 0.5) * 20, (rnd() - 0.5) * 20, (rnd() - 0.5) * 20);
      const rot = new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler((rnd() - 0.5) * 0.01, (rnd() - 0.5) * 0.01, (rnd() - 0.5) * 0.01));
      const lever = new THREE.Matrix4().makeTranslation(pivot.x, pivot.y, pivot.z).multiply(rot)
        .multiply(new THREE.Matrix4().makeTranslation(-pivot.x, -pivot.y, -pivot.z));
      const shift = new THREE.Matrix4().makeTranslation((rnd() - 0.5) * 0.1, (rnd() - 0.5) * 0.1, (rnd() - 0.5) * 0.1);
      const m2 = new THREE.Matrix4().multiplyMatrices(shift, lever).multiply(m1);
      const bound = projectedMotionBound(box, m1, m2, vpOf(c));
      if (!Number.isFinite(bound)) { unbounded++; continue; }
      for (let j = 0; j < 32; j++) {
        const p = vec((2 * rnd() - 1) * half.x, (2 * rnd() - 1) * half.y, (2 * rnd() - 1) * half.z);
        const r = projected(c, p, m1, m2);
        if (!r.visible) continue;
        expect(r.px).toBeLessThanOrEqual(bound + 1e-9);
        compared++;
      }
    }
    expect(compared).toBeGreaterThan(5000);     // the property was exercised, not skipped
    expect(unbounded).toBeLessThan(100);        // and the near-plane fallback stays the exception
  });
});

describe("projectedMotionBound — where no bound holds, it says so", () => {
  const c = cam(true), vp = vpOf(c);
  it("a corner at or before the near plane", () => {
    const box = new THREE.Box3(vec(-1, -1, -0.05), vec(1, 1, 0.5));
    expect(projectedMotionBound(box, new THREE.Matrix4(), new THREE.Matrix4().makeTranslation(1e-6, 0, 0), vp)).toBe(Infinity);
  });
  it("an empty or non-finite box", () => {
    expect(projectedMotionBound(new THREE.Box3(), new THREE.Matrix4(), new THREE.Matrix4(), vp)).toBe(Infinity);
    const inf = new THREE.Box3(vec(-Infinity, 0, -10), vec(1, 1, -9));
    expect(projectedMotionBound(inf, new THREE.Matrix4(), new THREE.Matrix4(), vp)).toBe(Infinity);
  });
  it("an unchanged matrix moves nothing", () => {
    const box = new THREE.Box3(vec(-1, -1, -11), vec(1, 1, -9));
    const m = new THREE.Matrix4().makeTranslation(3, 2, 0);
    expect(projectedMotionBound(box, m, m.clone(), vp)).toBe(0);
  });
});

describe("DrawnReference — the decision for a change of the pose alone", () => {
  function setup() {
    const scene = new THREE.Scene(), work = new THREE.Group(), c = cam(true);
    c.position.set(0, 0, 0); c.updateMatrixWorld(true);
    const part = new THREE.Mesh(new THREE.BoxGeometry(2, 2, 2)); part.position.set(0, 0, -20);
    work.add(part); scene.add(work); scene.updateMatrixWorld(true);
    const ref = new DrawnReference();
    ref.record(scene, c, W, H, []);
    const decide = (chain: number[] = []) => { scene.updateMatrixWorld(true); c.updateMatrixWorld(true); return ref.decide(scene, c, W, H, chain); };
    return { scene, work, part, c, ref, decide };
  }
  it("nothing moved: no draw", () => {
    expect(setup().decide()).toMatchObject({ draw: false, reason: "none" });
  });
  it("a sub-pixel move does not draw; past the budget it draws, against the DRAWN pose (a creep adds up)", () => {
    const { work, decide } = setup();
    work.position.x += 1e-4;                      // encoder noise
    const d1 = decide();
    expect(d1.draw).toBe(false);
    expect(d1.px).toBeLessThan(RENDER_BUDGET_PX);
    for (let i = 0; i < 400 && !decide().draw; i++) work.position.x += 1e-4;   // creeping, never drawn
    expect(decide()).toMatchObject({ draw: true, reason: "bound" });
  });
  it("a hidden parent draws (MT632-01): its child left the visible set", () => {
    const { work, decide } = setup();
    work.visible = false;
    expect(decide()).toMatchObject({ draw: true, reason: "set" });
  });
  it("one object hidden and another shown in the same change: the count stands, the set does not — it draws", () => {
    const { scene, work, part, c, ref } = setup();
    const other = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1));
    other.position.set(3, 0, -25); other.visible = false; work.add(other);
    scene.updateMatrixWorld(true); ref.record(scene, c, W, H, []);
    part.visible = false; other.visible = true;
    scene.updateMatrixWorld(true);
    expect(ref.decide(scene, c, W, H, [])).toMatchObject({ draw: true, reason: "set" });
  });
  it("a newly shown or added object draws, a removed one too", () => {
    const a = setup(), extra = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1));
    extra.position.set(5, 0, -30); a.scene.add(extra);
    expect(a.decide()).toMatchObject({ draw: true, reason: "set" });
    const b = setup();
    b.work.remove(b.part);
    expect(b.decide()).toMatchObject({ draw: true, reason: "set" });
  });
  it("a camera, a buffer or a projection that differs from the drawn one draws", () => {
    const a = setup();
    a.c.position.x = 1e-9;
    expect(a.decide()).toMatchObject({ draw: true, reason: "camera" });
    const b = setup();
    b.scene.updateMatrixWorld(true);
    expect(b.ref.decide(b.scene, b.c, W, H + 1, [])).toMatchObject({ draw: true, reason: "camera" });
    const c = setup();
    (c.c as THREE.PerspectiveCamera).zoom = 1.0001; (c.c as THREE.PerspectiveCamera).updateProjectionMatrix();
    expect(c.decide()).toMatchObject({ draw: true, reason: "camera" });
  });
  it("a joint between the clip planes' frame and the work draws on ANY change (exact, no tolerance)", () => {
    const { scene, c, ref } = setup();
    ref.record(scene, c, W, H, [10]);
    expect(ref.decide(scene, c, W, H, [10])).toMatchObject({ draw: false });
    expect(ref.decide(scene, c, W, H, [10 + 1e-12])).toMatchObject({ draw: true, reason: "chain" });
  });
  it("no reference yet, or invalidated: it draws", () => {
    const { ref, decide } = setup();
    ref.invalidate();
    expect(decide()).toMatchObject({ draw: true, reason: "no-reference" });
    expect(new DrawnReference().decide(new THREE.Scene(), cam(true), W, H, [])).toMatchObject({ draw: true, reason: "no-reference" });
  });
  it("an object at the near plane has no bound: it draws", () => {
    const { part, decide } = setup();
    part.position.set(0, 0, -1.05); part.scale.setScalar(1);  // a corner at z = -0.05 > -near
    expect(decide()).toMatchObject({ draw: true });
  });
  it("an empty box draws, unless its owner says an empty box draws nothing (the backplot)", () => {
    const { scene, c, ref, work } = setup();
    const trail = new THREE.Line(new THREE.BufferGeometry()); work.add(trail);
    trail.geometry.boundingBox = new THREE.Box3();          // empty, kept by its owner
    scene.updateMatrixWorld(true); ref.record(scene, c, W, H, []);
    work.position.x += 1e-4; scene.updateMatrixWorld(true);
    expect(ref.decide(scene, c, W, H, [])).toMatchObject({ draw: true, reason: "box" });
    trail.userData.emptyBoxDrawsNothing = true;
    expect(ref.decide(scene, c, W, H, [])).toMatchObject({ draw: false });
  });
});
