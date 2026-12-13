// A POINT the operator wants to find in the 3D view — the tool setter's
// contact point, the tool-change position (operator 2026-09-30: "eine
// Markierung mit Beschriftung, die man gut sieht — anstelle eines Modells").
// A neutral pin: a cross lying at the point and a stem rising from it, in the
// boxes' two tones (a dark line with light dashes over it: one of them reads
// on any background and on every grey of the model), and a label above the
// stem. No axis triad — it must not read as a work coordinate system. Drawn
// over the machine by default (Settings → Layers' "on top" column), and the
// same size ON SCREEN at every zoom: the pin is built in CSS px and the
// viewer scales it by the world size of a pixel at its point every frame
// (scalePointMarker) — in millimetres a 30 mm cross was a few pixels in the
// whole-machine view.
import * as THREE from "three";
import { makeTwoToneSegments, type TwoToneLines } from "./boxLines";
import { LABEL_PLATE } from "./labelPlate";

/** Every size in CSS px (the group is scaled to world units per frame). */
export const POINT_MARKER = {
  /** Stem height above the point; the label sits over its top. */
  stemPx: 40,
  /** Half the cross's arm length. */
  crossPx: 12,
  /** The label's text height and its plate's gap over the stem. */
  labelPx: 13,
  labelGapPx: 12,
  /** Line width and dash — the path's width: a marker is looked for. */
  px: 2,
  dashPx: 4,
} as const;

/** The pin as segment pairs (six floats each) about the point at the origin,
 *  in CSS px: the cross in the XY plane, then the stem up +Z. Pure. */
export function pointMarkerSegments(): Float32Array {
  const c = POINT_MARKER.crossPx, h = POINT_MARKER.stemPx;
  return new Float32Array([
    -c, 0, 0, c, 0, 0,
    0, -c, 0, 0, c, 0,
    0, 0, 0, 0, 0, h,
  ]);
}

export interface PointMarker extends THREE.Group {
  setColors(color: string, alt: string): void;
}

/** The pin with its label (the caller's text object, POINT_MARKER.labelPx
 *  high — the viewer builds its labels with the bundled font), origin at the
 *  point, in CSS px until scalePointMarker sizes it. */
export function buildPointMarker(o: { color: string; alt: string; label: THREE.Object3D; name: string }): PointMarker {
  const group = new THREE.Group() as PointMarker;
  group.name = o.name;
  const lines: TwoToneLines = makeTwoToneSegments(pointMarkerSegments(), {
    color: o.color, alt: o.alt, width: POINT_MARKER.px, dashPx: POINT_MARKER.dashPx, role: "marker",
  });
  group.add(lines);
  o.label.position.set(0, 0, LABEL_LIFT_PX);
  group.add(o.label);
  group.setColors = (color, alt) => lines.setColors(color, alt);
  return group;
}

const _q = new THREE.Quaternion();
const _up = new THREE.Vector3();

/** Pose the pin for this frame: one of its units = one CSS px at its point
 *  (`worldPerPx` = world units per CSS px there — boxLines.worldPerPixel),
 *  and its label UP ON SCREEN from the point (`cameraUp` = the camera's up
 *  in world coordinates) — seen from above the stem points at the eye, and a
 *  label up the stem covered the cross. */
export function posePointMarker(m: THREE.Object3D, worldPerPx: number, cameraUp: THREE.Vector3, row = 0): void {
  if (Number.isFinite(worldPerPx) && worldPerPx > 0) m.scale.setScalar(worldPerPx);
  const label = m.children.find(c => !(c as THREE.Group).isGroup);
  if (!label) return;
  m.getWorldQuaternion(_q).invert();
  _up.copy(cameraUp).applyQuaternion(_q).normalize();
  label.position.copy(_up).multiplyScalar(LABEL_LIFT_PX + row * LABEL_ROW_PX);
}

/** A pin's label centre over its point (CSS px): the stem, the gap, half a plate. */
export const LABEL_LIFT_PX = POINT_MARKER.stemPx + POINT_MARKER.labelGapPx + LABEL_PLATE.heightPx / 2;
/** One label row: a plate's height and a small gap (CSS px) — every 3D
 *  label stands on a plate (viewer/labelPlate.ts), so rows step by it. */
export const LABEL_ROW_PX = LABEL_PLATE.heightPx + 3;
/** A label may move DOWN to a lower row only when that row is clear by this
 *  much more than a row (CSS px, also sideways) — no row flips with jitter. */
export const LABEL_UNSTACK_PX = 6;
/** A label keeps its row while it stays this far from every placed label
 *  (CSS px): a plate's height and a pixel — no plate ever overlaps, and the
 *  jitter around a row's edge never moves it. */
export const LABEL_HOLD_PX = LABEL_PLATE.heightPx + 1;
/** Room kept between two plates side by side (CSS px). */
export const LABEL_GAP_X_PX = 4;
/** A label as its placement needs it: the centre of its plate on screen
 *  where row 0 puts it, and the plate's width (CSS px; y grows down). */
export interface LabelBox { x: number; y: number; w: number }

/** How far up on screen an axes label stands over its triad's origin (CSS
 *  px, y down): the highest of the three arrow tips above the origin, never
 *  below it — a MAXIMUM of continuous values, so the label never jumps where
 *  two tips tie (Fable LP-F03: an argmax flipped with the rotary's jitter).
 *  Pure. */
export function axesLabelLift(originY: number, tipYs: readonly number[]): number {
  let up = 0;
  for (const y of tipYs) if (originY - y > up) up = originY - y;
  return up;
}

const _vo = new THREE.Vector3(), _po = new THREE.Vector3(), _vt = new THREE.Vector3(), _pt = new THREE.Vector3();
const _tipYs: number[] = [];
/** An axes triad on the canvas (CSS px, y down): its origin and its label's
 *  lift over it (`axesLabelLift`), from the origin and the three arrow tips
 *  in WORLD and a camera whose matrices are current. A perspective camera
 *  clips each arrow at its near plane in VIEW space before the divide
 *  (Codex R657 LP-I03: a tip behind the eye projected mirrored — 573 px of
 *  lift, the plate off the canvas); null when the origin itself is not in
 *  front of the near plane or past the far one. A tip higher on the canvas
 *  than `topPx` (the room a label needs over a tip) counts at `topPx`: an
 *  arrow running off the canvas top — or rising past a perspective eye,
 *  which the clip ends far above it (Fable LP-C01: 10 700 px) — never lifts
 *  the label out of the canvas (default: no room — the raw projection).
 *  `tipLifts` receives each tip's height over
 *  the origin (px, up positive — after the clip and the room). Pure apart
 *  from scratch vectors. */
export function axesLabelScreen(origin: THREE.Vector3, tips: readonly THREE.Vector3[], camera: THREE.Camera,
                                w: number, h: number, tipLifts?: number[], topPx = -Infinity): { x: number; y: number; lift: number } | null {
  const persp = (camera as THREE.PerspectiveCamera).isPerspectiveCamera === true;
  const lim = persp ? -(camera as THREE.PerspectiveCamera).near * (1 + 1e-6) : Infinity;
  _vo.copy(origin).applyMatrix4(camera.matrixWorldInverse);
  if (_vo.z > lim) return null;
  _po.copy(_vo).applyMatrix4(camera.projectionMatrix);
  if (_po.z > 1) return null;
  const oy = (1 - _po.y) / 2 * h;
  _tipYs.length = 0;
  for (const tip of tips) {
    _vt.copy(tip).applyMatrix4(camera.matrixWorldInverse);
    // the arrow from the origin (in front) to where it crosses the near plane
    if (_vt.z > lim) _vt.lerpVectors(_vo, _vt, (lim - _vo.z) / (_vt.z - _vo.z));
    _pt.copy(_vt).applyMatrix4(camera.projectionMatrix);
    _tipYs.push(Math.max(topPx, (1 - _pt.y) / 2 * h));
  }
  if (tipLifts) { tipLifts.length = 0; for (const y of _tipYs) tipLifts.push(oy - y); }
  return { x: (_po.x + 1) / 2 * w, y: oy, lift: axesLabelLift(oy, _tipYs) };
}

/** Rows for the 3D labels (operator 2026-12-06: two labels over each
 *  other at the tool-change position — the control point under G49 parked
 *  on the stored G30 — were unreadable and flickered; since 2026-12-13
 *  every label, not only the pins'). `boxes` in draw rank (null = not
 *  shown) — the slots are FIXED per label kind, so `prev` stays each
 *  label's own while others appear and vanish. Each label is PLACED in turn against EVERY label
 *  placed before it — the placed rectangles, never the pins' first positions
 *  (Codex R594 MT-I97: a pin 15 px below another, lifted one row, stood 1 px
 *  from it; a third label beside an already lifted one was not checked).
 *  `prev` = the rows of the last frame. In order: a row below the previous
 *  one that is clear by LABEL_UNSTACK_PX more than a row; else the previous
 *  row while it keeps LABEL_HOLD_PX; else the lowest row clear by a row.
 *  So every two labels side by side stay ≥ LABEL_HOLD_PX apart, and a row
 *  changes only across a band of several px — never with jitter. Pure. */
export function labelRows(boxes: readonly (LabelBox | null)[], prev: readonly number[]): number[] {
  const rows = boxes.map(() => 0);
  const placed: LabelBox[] = [];
  const cap = 3 * boxes.length + 1;   // each placed label blocks at most three rows
  for (let j = 0; j < boxes.length; j++) {
    const b = boxes[j];
    if (!b) continue;
    const was = prev[j] ?? 0;
    const clear = (r: number, needY: number, padX: number) => placed.every(p =>
      Math.abs(p.x - b.x) >= (p.w + b.w) / 2 + LABEL_GAP_X_PX + padX
      || Math.abs(p.y - (b.y - r * LABEL_ROW_PX)) >= needY);
    let row = -1;
    for (let r = 0; r < was && row < 0; r++)
      if (clear(r, LABEL_ROW_PX + LABEL_UNSTACK_PX, LABEL_UNSTACK_PX)) row = r;
    if (row < 0 && clear(was, LABEL_HOLD_PX, 0)) row = was;
    if (row < 0) { row = 0; while (row < cap && !clear(row, LABEL_ROW_PX, 0)) row++; }
    rows[j] = row;
    placed.push({ x: b.x, y: b.y - row * LABEL_ROW_PX, w: b.w });
  }
  return rows;
}
