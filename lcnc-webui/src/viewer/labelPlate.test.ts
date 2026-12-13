// The 3D labels' plate (operator 2026-12-13): the rectangle from the laid-out
// text, one fixed height, the plate hidden until there is text to stand on,
// each label's draw rank, the theme's pair, and the disposal.
import { describe, it, expect, vi } from "vitest";
import * as THREE from "three";
import type { Text } from "troika-three-text";
import { disposeSceneLabel, ensurePlate, fitPlate, LABEL_PLATE, labelBlock, labelCurrent, labelKindOf, labelPlateOf, labelSlotWidthPx, labelWidthPx,
  makeSceneLabel, plateGeometry, plateRect, styleSceneLabel, type LabelStyle } from "./labelPlate";
import { labelOrder } from "./onTop";

const STYLE: LabelStyle = { text: "#213547", muted: "#525e6a", plate: "#f5f5f5", alpha: 0.92, radius: 3 };

/** troika lays out in its worker; here the layout is set as troika sets it —
 *  the block and the text it was made for — then its event. */
function layOut(t: Text, bb: number[] | null, text = String(t.text)) {
  (t as unknown as { _textRenderInfo: unknown })._textRenderInfo = bb ? { blockBounds: bb, parameters: { text } } : null;
  t.dispatchEvent({ type: "synccomplete" } as never);
}
const make = (text = "tool setter", o: { muted?: boolean; onLaidOut?: () => void } = {}) =>
  makeSceneLabel({ text, kind: "toolsetter", font: "/font.woff", fontSize: 13, style: STYLE, onLaidOut: o.onLaidOut ?? (() => {}), muted: o.muted });

describe("plateRect", () => {
  it("the laid-out block with side room, ONE height centred on the line — whatever the glyphs' own height", () => {
    expect(plateRect([-30, -7, 30, 6])).toEqual([-34, -9.5, 34, 8.5]);
    const tall = plateRect([-10, -20, 10, 20])!, flat = plateRect([-10, -2, 10, 2])!;
    expect(tall[3] - tall[1]).toBe(LABEL_PLATE.heightPx);
    expect(flat[3] - flat[1]).toBe(LABEL_PLATE.heightPx);
  });
  it("nothing laid out, an empty or a broken block: no plate", () => {
    expect(plateRect(null)).toBeNull();
    expect(plateRect(undefined)).toBeNull();
    expect(plateRect([0, 0, 0, 0]), "no width").toBeNull();
    expect(plateRect([0, 0, NaN, 5])).toBeNull();
    expect(plateRect([1, 2, 3])).toBeNull();
  });
});

describe("plateGeometry", () => {
  it("a rounded rectangle inside its rectangle, the radius capped by the plate", () => {
    const g = plateGeometry([-20, -9, 20, 9], 3);
    g.computeBoundingBox();
    const b = g.boundingBox!;
    expect([b.min.x, b.min.y, b.max.x, b.max.y].map(v => Math.round(v * 1e6) / 1e6)).toEqual([-20, -9, 20, 9]);
    expect(g.getAttribute("position").count).toBeGreaterThan(4);
    // a radius past half the height is the half height (a pill), never a bow outside
    const pill = plateGeometry([-20, -9, 20, 9], 50);
    pill.computeBoundingBox();
    expect(pill.boundingBox!.max.y).toBeCloseTo(9, 6);
  });
});

describe("makeSceneLabel", () => {
  it("no outline, centred, its kind's fixed rank; the plate a child drawn just before it, hidden until laid out", () => {
    const t = make();
    expect(t.outlineWidth).toBe(0);
    expect([t.anchorX, t.anchorY]).toEqual(["center", "middle"]);
    expect(t.renderOrder).toBe(labelOrder("toolsetter"));
    const plate = labelPlateOf(t)!;
    expect(plate.parent).toBe(t);
    expect(plate.renderOrder).toBeCloseTo(t.renderOrder - LABEL_PLATE.behind, 9);
    expect(plate.renderOrder, "above the rank below").toBeGreaterThan(labelOrder("toolsetter") - 0.1);
    expect(plate.visible, "never an empty geometry on show").toBe(false);
    const m = plate.material as THREE.MeshBasicMaterial;
    expect([m.transparent, m.depthWrite, m.opacity]).toEqual([true, false, STYLE.alpha]);
    expect("#" + m.color.getHexString()).toBe(STYLE.plate);
    expect(t.color).toBe(STYLE.text);
    expect(labelKindOf(t)).toBe("toolsetter");
  });
  it("each layout fits the plate anew (a new geometry, the old freed) and asks for a render", () => {
    const onLaidOut = vi.fn();
    const t = make("Program bounds", { onLaidOut });
    layOut(t, [-40, -7, 40, 6]);
    const plate = labelPlateOf(t)!;
    expect(plate.visible).toBe(true);
    expect(onLaidOut).toHaveBeenCalledTimes(1);
    expect(labelWidthPx(t)).toBe(80 + 2 * LABEL_PLATE.padXPx);
    const first = plate.geometry, spy = vi.spyOn(first, "dispose");
    t.text = "Program bounds · 120 × 80 × 30 mm";
    layOut(t, [-110, -7, 110, 6]);
    expect(plate.geometry).not.toBe(first);
    expect(spy).toHaveBeenCalled();
    expect(labelWidthPx(t)).toBe(220 + 2 * LABEL_PLATE.padXPx);
    expect(onLaidOut).toHaveBeenCalledTimes(2);
  });
  it("an empty text or no layout: the plate hides", () => {
    const t = make();
    layOut(t, [-30, -7, 30, 6]);
    expect(labelPlateOf(t)!.visible).toBe(true);
    t.text = "";
    layOut(t, [-30, -7, 30, 6]);
    expect(labelPlateOf(t)!.visible).toBe(false);
    t.text = "G54";
    layOut(t, null);
    expect(labelPlateOf(t)!.visible).toBe(false);
    expect(labelWidthPx(t)).toBe(0);
  });
  it("the theme's pair: --fg (the ghost --fg-muted) on --panel at the overlay's alpha; a new radius refits", () => {
    const t = make(), ghost = make("program zero (machine)", { muted: true });
    expect(ghost.color).toBe(STYLE.muted);
    const dark: LabelStyle = { text: "#e6edf3", muted: "#999fa5", plate: "#121821", alpha: 0.92, radius: 3 };
    styleSceneLabel(t, dark);
    styleSceneLabel(ghost, dark);
    expect([t.color, ghost.color]).toEqual(["#e6edf3", "#999fa5"]);
    const m = labelPlateOf(t)!.material as THREE.MeshBasicMaterial;
    expect("#" + m.color.getHexString()).toBe("#121821");
    layOut(t, [-30, -7, 30, 6]);
    const g = labelPlateOf(t)!.geometry;
    styleSceneLabel(t, { ...dark, radius: 6 });
    const g2 = labelPlateOf(t)!.geometry;
    expect(g2, "refitted with the new radius").not.toBe(g);
    styleSceneLabel(t, { ...dark, radius: 6 });
    expect(labelPlateOf(t)!.geometry, "the same radius: no refit").toBe(g2);
  });
  it("a text that is no scene label is left alone", () => {
    const o = new THREE.Object3D();
    expect(labelPlateOf(o)).toBeNull();
    expect(labelKindOf(o)).toBeNull();
    expect(labelWidthPx(null)).toBe(0);
  });
});

// Codex R657 LP-I01: troika keeps the previous layout until the next one
// arrives, and reports a superseded layout complete too.
describe("labelCurrent: only the layout of the text the label carries now", () => {
  it("a text change: the old layout is no longer current — no block, no width, no plate — until its own arrives", () => {
    const t = make("Program bounds · 120 × 80 × 30 mm");
    layOut(t, [-110, -7, 110, 6]);
    expect(labelCurrent(t)).toBe(true);
    t.text = "Program bounds · 35 × 40 × 0 mm";           // the host set the text and asked for a sync
    expect(labelCurrent(t), "the old layout is still held").toBe(false);
    expect(labelBlock(t)).toBeNull();
    expect(labelWidthPx(t)).toBe(0);
    fitPlate(t);
    expect(labelPlateOf(t)!.visible).toBe(false);
    layOut(t, [-80, -7, 80, 6]);
    expect([labelCurrent(t), labelPlateOf(t)!.visible, labelWidthPx(t)]).toEqual([true, true, 160 + 2 * LABEL_PLATE.padXPx]);
  });
  it("A → B → C: B's layout completing after C was asked for is not current; only C's is", () => {
    const t = make("A");
    layOut(t, [-5, -7, 5, 6]);
    t.text = "B";
    t.text = "C";
    layOut(t, [-6, -7, 6, 6], "B");                         // B's sync completes late
    expect([labelCurrent(t), labelPlateOf(t)!.visible, labelWidthPx(t)]).toEqual([false, false, 0]);
    layOut(t, [-7, -7, 7, 6], "C");
    expect([labelCurrent(t), labelPlateOf(t)!.visible]).toEqual([true, true]);
  });
  // Codex R658 LP-I07: B lands late (C asked for) and is refused; the label
  // returns to B before C lands — B is current again, its plate must follow
  it("A → B → C → B, B landing late: ensurePlate fits the plate to B once B is current again", () => {
    const t = make("A");
    layOut(t, [-5, -7, 5, 6]);
    t.text = "B";
    t.text = "C";
    layOut(t, [-6, -7, 6, 6], "B");                         // refused: C is asked for
    expect(labelPlateOf(t)!.visible).toBe(false);
    t.text = "B";                                           // back to B before C lands
    expect(labelCurrent(t)).toBe(true);
    expect(labelPlateOf(t)!.visible, "no layout event: the plate still hidden").toBe(false);
    ensurePlate(t);
    expect([labelPlateOf(t)!.visible, labelWidthPx(t)]).toEqual([true, 12 + 2 * LABEL_PLATE.padXPx]);
    const g = labelPlateOf(t)!.geometry;
    ensurePlate(t);
    expect(labelPlateOf(t)!.geometry, "fitted once per layout").toBe(g);
  });
  it("nothing laid out: not current", () => {
    expect(labelCurrent(make())).toBe(false);
  });
  // Fable LP-C02: hidden while its new layout is pending, a label keeps its
  // row at its last width — its neighbours never step down and back
  it("labelSlotWidthPx: the current width, the last one while a new layout is pending, 0 for an empty text", () => {
    const t = make("Program bounds · 120 × 80 × 30 mm");
    expect(labelSlotWidthPx(t), "never laid out").toBe(0);
    layOut(t, [-110, -7, 110, 6]);
    const wA = 220 + 2 * LABEL_PLATE.padXPx;
    expect(labelSlotWidthPx(t)).toBe(wA);
    t.text = "Program bounds · 35 × 40 × 0 mm";
    expect([labelWidthPx(t), labelSlotWidthPx(t)], "pending: no width of its own, its slot kept").toEqual([0, wA]);
    layOut(t, [-80, -7, 80, 6]);
    expect(labelSlotWidthPx(t)).toBe(160 + 2 * LABEL_PLATE.padXPx);
    t.text = "";
    expect(labelSlotWidthPx(t), "an empty text: no slot, laid out or not").toBe(0);
    t.text = "Program bounds";
    expect(labelSlotWidthPx(t), "the next text pending: the empty one's slot, none").toBe(0);
  });
});

describe("disposeSceneLabel", () => {
  it("frees the plate's geometry and material and the text", () => {
    const t = make();
    layOut(t, [-30, -7, 30, 6]);
    const plate = labelPlateOf(t)!;
    const g = vi.spyOn(plate.geometry, "dispose"), m = vi.spyOn(plate.material as THREE.Material, "dispose"), d = vi.spyOn(t, "dispose");
    disposeSceneLabel(t);
    expect([g.mock.calls.length, m.mock.calls.length, d.mock.calls.length]).toEqual([1, 1, 1]);
  });
  it("fitPlate on a plain text does nothing", () => {
    const o = new THREE.Mesh() as unknown as Text;
    expect(() => fitPlate(o)).not.toThrow();
  });
});
