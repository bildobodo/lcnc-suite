// Every 3D label stands on a PLATE (operator 2026-12-13): the viewer's text
// colour on a small card of the overlay chrome (`--panel` at
// `--overlay-alpha`, the HUD card's pair), no outline. A rim or halo had to
// carry the whole text wherever the background had the text's own polarity —
// in the light themes dark letters on the dark-grey model read as an outline
// font at 1 px, 1.5 px and the soft 16 % halo alike; the plate reads the same
// on the model, the path and the empty background (renders 12.–13.12.,
// docs/decisions.md 2026-12-13).
//
// The plate is a CHILD of its troika Text: it shares the label's billboard,
// its CSS-px scale, its visibility and the layer's on-top traversal
// (viewer/onTop.ts applyOnTop — built with the label, before any layer
// applies). It is fitted to the laid-out text after EVERY sync (a label's
// text changes: the program's size), a new geometry each time (the pose
// decision's drawn reference computes a box once per geometry); until the
// text is laid out, and for an empty text, the plate is HIDDEN — never an
// empty geometry (an empty box has no motion bound and would draw every
// status, viewer/renderBound.ts).
import * as THREE from "three";
import { Text } from "troika-three-text";
import { LABEL_FONT_URL } from "./labelFont";
import { labelOrder, type LabelKind } from "./onTop";

/** The plate in CSS px (the label's local units): a FIXED height — the row
 *  rule (pointMarker.ts labelRows) is pure in it — centred on the text's
 *  line, and side room past the laid-out text. */
export const LABEL_PLATE = {
  heightPx: 18,
  padXPx: 4,
  /** Drawn just under its own text, above the lower rank's text
   *  (LABEL_RANK steps are 0.1 apart). */
  behind: 0.05,
} as const;

/** The plate's rectangle [x0, y0, x1, y1] in the label's local px from
 *  troika's `blockBounds`; null for nothing laid out or an empty text. Pure. */
export function plateRect(bb: readonly number[] | null | undefined): [number, number, number, number] | null {
  if (!bb || bb.length < 4) return null;
  const x0 = bb[0]!, y0 = bb[1]!, x1 = bb[2]!, y1 = bb[3]!;
  if (![x0, y0, x1, y1].every(Number.isFinite) || !(x1 > x0)) return null;
  const mid = (y0 + y1) / 2, h = LABEL_PLATE.heightPx / 2;
  return [x0 - LABEL_PLATE.padXPx, mid - h, x1 + LABEL_PLATE.padXPx, mid + h];
}

/** A plate's rounded rectangle as a mesh geometry (`radius` CSS px). */
export function plateGeometry(r: readonly number[], radius: number): THREE.ShapeGeometry {
  const [x0, y0, x1, y1] = r as [number, number, number, number];
  const k = Math.max(0, Math.min(radius, (y1 - y0) / 2, (x1 - x0) / 2));
  const s = new THREE.Shape();
  s.moveTo(x0 + k, y0);
  s.lineTo(x1 - k, y0); s.quadraticCurveTo(x1, y0, x1, y0 + k);
  s.lineTo(x1, y1 - k); s.quadraticCurveTo(x1, y1, x1 - k, y1);
  s.lineTo(x0 + k, y1); s.quadraticCurveTo(x0, y1, x0, y1 - k);
  s.lineTo(x0, y0 + k); s.quadraticCurveTo(x0, y0, x0 + k, y0);
  return new THREE.ShapeGeometry(s, 4);
}

/** The label pair, read from the theme by the host. */
export interface LabelStyle {
  /** `--fg` */ text: string;
  /** `--fg-muted` (the program-zero ghost) */ muted: string;
  /** `--panel` */ plate: string;
  /** `--overlay-alpha` as a fraction */ alpha: number;
  /** `--radius-sm` in CSS px */ radius: number;
}

interface SceneLabelData { kind: LabelKind; muted: boolean; plate: THREE.Mesh; radius: number;
  /** The layout the plate was last fitted to while it was current (ensurePlate). */
  fitFor?: unknown }

const _data = (t: Text) => t.userData.sceneLabel as SceneLabelData | undefined;

/** The label's plate (null for a text that is not a scene label). */
export function labelPlateOf(t: THREE.Object3D): THREE.Mesh | null {
  return (t.userData.sceneLabel as SceneLabelData | undefined)?.plate ?? null;
}
export function labelKindOf(t: THREE.Object3D): LabelKind | null {
  return (t.userData.sceneLabel as SceneLabelData | undefined)?.kind ?? null;
}

type RenderInfo = { blockBounds?: number[]; parameters?: { text?: unknown } } | null | undefined;
const _info = (t: Text): RenderInfo => (t as unknown as { textRenderInfo?: RenderInfo }).textRenderInfo;

/** The layout troika holds is the one of the text the label carries NOW
 *  (Codex R657 LP-I01): troika keeps the previous glyphs and block until
 *  a new layout arrives — a program's size changed to "35 × 40 × 0 mm"
 *  while the drawn label still read "120 × 80 × 30 mm" at the new box —
 *  and reports a superseded layout complete too (A → B → C: B's layout
 *  lands after C was asked for). Until it is current a label is hidden and
 *  has no plate and no width of its own; its row is held at its last width
 *  (labelSlotWidthPx). */
export function labelCurrent(t: Text): boolean {
  const info = _info(t);
  return !!info && info.parameters?.text === String(t.text ?? "");
}

/** The CURRENT laid-out text's block in local px; null before the layout
 *  of the text the label carries now. */
export function labelBlock(t: Text): number[] | null {
  return labelCurrent(t) ? _info(t)?.blockBounds ?? null : null;
}

/** The plate's width on screen (CSS px), 0 before the layout. */
export function labelWidthPx(t: Text | null | undefined): number {
  const r = t ? plateRect(labelBlock(t)) : null;
  return r ? r[2] - r[0] : 0;
}

/** The width a label holds its ROW with (CSS px): its current layout's,
 *  else the last current one it had — a label waiting for the layout of a
 *  new text is hidden but keeps its slot, so its neighbours never step down
 *  and back for the frames until it lands (Fable LP-C02). 0: never laid out,
 *  or the text empty. */
export function labelSlotWidthPx(t: Text): number {
  const u = t.userData as { slotWidthPx?: number };
  if (String(t.text ?? "") === "") return (u.slotWidthPx = 0);   // an empty label shows nothing: no row
  if (labelCurrent(t)) u.slotWidthPx = labelWidthPx(t);
  return u.slotWidthPx ?? 0;
}

/** Refit the plate to the laid-out text: a new geometry (the old one freed),
 *  hidden while the layout is not the current text's or the text is empty.
 *  The text's own visibility is the host's (one writer: the frame's label
 *  placement sets it from `labelCurrent`). */
export function fitPlate(t: Text): void {
  const d = _data(t);
  if (!d) return;
  d.fitFor = labelCurrent(t) ? _info(t) : undefined;
  const r = String(t.text ?? "") === "" ? null : plateRect(labelBlock(t));
  if (!r) { d.plate.visible = false; return; }
  const old = d.plate.geometry;
  d.plate.geometry = plateGeometry(r, d.radius);
  old.dispose();
  d.plate.visible = true;
}

/** The plate fitted to the CURRENT layout: a layout that completed while it
 *  was superseded (A → B → C, B landing late) was refused by fitPlate — when
 *  the label returns to B before C lands, B is current again and the plate
 *  must follow it (Codex R658 LP-I07: the text showed without its plate).
 *  The host calls it for every label before it sets the label's visibility. */
export function ensurePlate(t: Text): void {
  const d = _data(t);
  if (d && labelCurrent(t) && d.fitFor !== _info(t)) fitPlate(t);
}

/** Colour a label and its plate from the theme's pair. */
export function styleSceneLabel(t: Text, s: LabelStyle): void {
  const d = _data(t);
  if (!d) return;
  t.color = d.muted ? s.muted : s.text;
  const m = d.plate.material as THREE.MeshBasicMaterial;
  m.color.set(s.plate);
  m.opacity = s.alpha;
  if (d.radius !== s.radius) { d.radius = s.radius; fitPlate(t); }
}

/** One 3D label: the text (13 CSS px — the caller scales it per frame), no
 *  outline, its FIXED draw rank (viewer/onTop.ts), and its plate. `onLaidOut`
 *  runs after every layout (the viewer draws on demand: a request). */
export function makeSceneLabel(o: {
  text: string; kind: LabelKind; fontSize: number; style: LabelStyle;
  muted?: boolean; onLaidOut: () => void;
}): Text {
  const t = new Text();
  // the bundled face, never an argument: a Text without it fetches its font
  // from a CDN (labelFont.ts; the guard reads THIS assignment — Codex R660 LP-I10)
  t.font = LABEL_FONT_URL;
  t.text = o.text;
  t.fontSize = o.fontSize;
  t.anchorX = "center";
  t.anchorY = "middle";
  t.outlineWidth = 0;
  // (no `depthWrite` here: a troika Text is a Mesh, its material is derived
  // inside troika — the old labels' `t.depthWrite = false` set nothing. Its
  // glyphs write depth as before; the plate draws first and writes none.)
  t.renderOrder = labelOrder(o.kind);   // a fixed place, never by depth
  // one material per plate: applyOnTop keeps each material's built depthTest
  const plate = new THREE.Mesh(new THREE.BufferGeometry(), new THREE.MeshBasicMaterial({
    color: o.style.plate, transparent: true, opacity: o.style.alpha, depthWrite: false,
  }));
  plate.name = "labelPlate";
  plate.renderOrder = t.renderOrder - LABEL_PLATE.behind;
  plate.visible = false;   // until the text is laid out
  t.add(plate);
  t.userData.sceneLabel = { kind: o.kind, muted: !!o.muted, plate, radius: o.style.radius } satisfies SceneLabelData;
  styleSceneLabel(t, o.style);
  (t as unknown as { addEventListener(type: string, fn: () => void): void })
    .addEventListener("synccomplete", () => { fitPlate(t); o.onLaidOut(); });
  return t;
}

/** Free a label: its plate's geometry and material, then the text. */
export function disposeSceneLabel(t: Text): void {
  const plate = labelPlateOf(t);
  if (plate) {
    plate.geometry.dispose();
    (plate.material as THREE.Material).dispose();
  }
  t.dispose();
}
