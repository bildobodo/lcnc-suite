// "On top" per layer (operator 2026-09-30: Settings → Layers' "on top"
// column). A layer drawn over the machine needs TWO things: no depth test,
// AND a draw after the machine — three sorts by renderOrder first, so a line
// at renderOrder 0 with its depth test off is still overwritten by a machine
// mesh drawn later. The order ladder (on top): boxes and reach under the path
// (10 / 11 / 12 — toolpathController), markers over it.
import type * as THREE from "three";

/** renderOrder bases while on top — each object keeps its own offset from
 *  its built order (a two-tone line's dashes stay over its solid line). */
export const ON_TOP_ORDER = {
  reach: 6,
  workplane: 7,
  box: 8,
  marker: 20,
} as const;

interface Base { renderOrder: number }
interface MatBase { depthTest: boolean }

/** Every drawn descendant of `root`: depth test off and drawn at
 *  `order` + its own built order while `on`; exactly as built when not
 *  (the built values are kept the first time the object is seen). */
export function applyOnTop(root: THREE.Object3D | null | undefined, on: boolean, order: number): void {
  root?.traverse(o => {
    const mats = (o as THREE.Mesh).material as THREE.Material | THREE.Material[] | undefined;
    if (!mats) return;
    const base = (o.userData._onTopBase ??= { renderOrder: o.renderOrder }) as Base;
    o.renderOrder = on ? order + base.renderOrder : base.renderOrder;
    for (const m of Array.isArray(mats) ? mats : [mats]) {
      const mb = (m.userData._onTopBase ??= { depthTest: m.depthTest }) as MatBase;
      m.depthTest = on ? false : mb.depthTest;
    }
  });
}

/** Every 3D label's FIXED place in the draw order (operator 2026-12-06: two
 *  labels over each other at the tool-change position flickered). Every
 *  label was built at renderOrder 0, so three sorted overlapping labels by
 *  their depth to the camera, and a label riding the live position (the
 *  control point) flipped that order with every status. Built at
 *  LABEL_BASE + rank / 10: among themselves by rank, never by depth; the
 *  higher rank is drawn last, so it is the one on top. A label and its
 *  plate (viewer/labelPlate.ts, rank − 0.05) are TRANSPARENT and every line
 *  is opaque: three draws the opaque list first, so a label always comes
 *  after every line — renderOrder sorts only within one list (Fable LP-F01,
 *  2026-12-13). A line in FRONT of a label in depth still shows over it,
 *  like the model; the layer's "on top" frees it. The rank is also the
 *  labels' row priority (pointMarker.ts `labelRows`): the active fixture's
 *  label comes BEFORE the program-zero ghost — a label that comes and goes
 *  yields, so "G54" never jumps a row when the ghost appears or goes beside
 *  it (MT632-01, 2026-12-13). */
export const LABEL_BASE = 2;
export const LABEL_RANK = {
  machineBounds: 0, programBounds: 1, workZero: 2, programZeroGhost: 3, workPlane: 4,
  toolsetter: 5, toolChange: 6, controlPoint: 7, planeDraft: 8,
} as const;
export type LabelKind = keyof typeof LABEL_RANK;
export const labelOrder = (k: LabelKind): number => LABEL_BASE + LABEL_RANK[k] / 10;
