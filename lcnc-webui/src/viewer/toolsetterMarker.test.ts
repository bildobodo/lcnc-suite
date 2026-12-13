// The tool setter and the tool-change position (operator 2026-09-29/30):
// placed only where the position is known — a SET-UP tool setter, a G30 row
// read for X, Y and Z. Drawn as a pin with a label (pointMarker.ts).
import { describe, it, expect } from "vitest";
import * as THREE from "three";
import { toolChangePlacement, toolsetterPlacement } from "./toolsetterMarker";
import { axesLabelLift, axesLabelScreen, buildPointMarker, labelRows, LABEL_GAP_X_PX, LABEL_HOLD_PX, LABEL_LIFT_PX, LABEL_ROW_PX, LABEL_UNSTACK_PX, pointMarkerSegments, posePointMarker, POINT_MARKER } from "./pointMarker";
import { LABEL_PLATE } from "./labelPlate";
import { LABEL_RANK, labelOrder } from "./onTop";
import { toolsetterSetup, TOOLSETTER_FALLBACK } from "../toolsetterSetup";

const SET_UP = { ...TOOLSETTER_FALLBACK, touchX: 150, touchY: 0, touchZ: -300, fastFeed: 2000, slowFeed: 200,
  traverseFeed: 6000, maxZTravel: 180, retractDist: 2, spindleZeroHeight: 180 };

describe("toolsetterPlacement", () => {
  it("the XYZAC sim's tool setter: the contact point at G53 X150 Y0 Z−300", () => {
    const setup = toolsetterSetup(SET_UP);
    expect(setup.ok, JSON.stringify(setup)).toBe(true);
    expect(toolsetterPlacement(setup)).toEqual({ x: 150, y: 0, topZ: -300 });
  });

  it("not set up: no position — the fallback zeros are none", () => {
    expect(toolsetterPlacement(toolsetterSetup({}))).toBeNull();
    expect(toolsetterPlacement({ ok: false, reason: "x", missing: ["touchX"], invalid: [] })).toBeNull();
  });
});

describe("toolChangePlacement", () => {
  it("the stored G30's X, Y, Z", () => {
    expect(toolChangePlacement({ ok: true, values: { X: 150, Y: -20, Z: -10, A: 0, C: 90 } })).toEqual({ x: 150, y: -20, z: -10 });
  });
  it("a failed read, a missing row or a non-number: no position (never 0)", () => {
    expect(toolChangePlacement(null)).toBeNull();
    expect(toolChangePlacement({ ok: false, error: "No parameter file" })).toBeNull();
    expect(toolChangePlacement({ ok: true, values: { X: 150, Y: null, Z: 0 } })).toBeNull();
    expect(toolChangePlacement({ ok: true, values: { X: 150, Y: 0 } })).toBeNull();
  });
});

describe("buildPointMarker", () => {
  it("a cross at the point and a stem up, the label over the stem — no axis triad", () => {
    const label = new THREE.Object3D();
    const m = buildPointMarker({ color: "#15181c", alt: "#f0f2f4", label, name: "toolsetter" });
    const seg = pointMarkerSegments();
    expect(seg.length / 6, "three segments: two cross arms, one stem").toBe(3);
    expect(Math.max(...Array.from(seg).filter((_, i) => i % 3 === 2)), "the stem's top").toBe(POINT_MARKER.stemPx);
    expect(label.position.z).toBeGreaterThan(POINT_MARKER.stemPx);
    const roles = new Set<string>();
    m.traverse(o => { const r = ((o as THREE.Mesh).material as THREE.Material | undefined)?.userData?.role; if (r) roles.add(r); });
    expect([...roles].sort(), "its own role, never a box's (a box probe picks the longest box segment)").toEqual(["marker", "markerAlt"]);
  });
  it("the same size on screen at every zoom, the label up on SCREEN from the point", () => {
    const label = new THREE.Object3D();
    const m = buildPointMarker({ color: "#15181c", alt: "#f0f2f4", label, name: "toolChange" });
    posePointMarker(m, 0.5, new THREE.Vector3(0, 0, 1));   // 0.5 mm per px, a side view (screen up = +Z)
    m.updateMatrixWorld(true);
    const top = new THREE.Vector3(0, 0, POINT_MARKER.stemPx).applyMatrix4(m.matrixWorld);
    expect(top.z).toBeCloseTo(POINT_MARKER.stemPx * 0.5, 9);
    expect(label.position.z).toBeGreaterThan(POINT_MARKER.stemPx);
    // seen from above (screen up = +Y): the label beside the point on screen, never on the cross
    posePointMarker(m, 0.5, new THREE.Vector3(0, 1, 0));
    expect([label.position.x, label.position.z]).toEqual([0, 0]);
    expect(label.position.y).toBeGreaterThan(POINT_MARKER.stemPx);
    posePointMarker(m, 0, new THREE.Vector3(0, 1, 0));   // a degenerate read keeps the last size
    expect(m.scale.x).toBe(0.5);
  });
});

// Labels over each other (operator 2026-12-06: at the tool-change position
// two labels lay over each other and flickered).
describe("the labels' order and rows", () => {
  it("every label has its own fixed draw order, the pins' labels over every pin line (0 solid, 1 dashes)", () => {
    const orders = (Object.keys(LABEL_RANK) as (keyof typeof LABEL_RANK)[]).map(labelOrder);
    expect(new Set(orders).size, "no two labels share an order").toBe(orders.length);
    for (const o of orders) expect(o).toBeGreaterThan(1);
    expect(labelOrder("controlPoint")).toBeGreaterThan(labelOrder("toolChange"));
    expect(labelOrder("toolChange")).toBeGreaterThan(labelOrder("toolsetter"));
  });
  const box = (x: number, y: number, w = 100) => ({ x, y, w });
  type B = { x: number; y: number; w: number } | null;
  /** Every pair of labels that overlaps sideways keeps the text's height and a pixel. */
  const apart = (boxes: B[], rows: number[]) => {
    const placed = boxes.map((b, k) => b && { x: b.x, y: b.y - rows[k]! * LABEL_ROW_PX, w: b.w });
    for (let i = 0; i < placed.length; i++) for (let j = i + 1; j < placed.length; j++) {
      const a = placed[i], b = placed[j];
      if (!a || !b) continue;
      if (Math.abs(a.x - b.x) < (a.w + b.w) / 2 + LABEL_GAP_X_PX) {
        expect(Math.abs(a.y - b.y), `labels ${i} and ${j}: ${JSON.stringify({ boxes, rows })}`).toBeGreaterThanOrEqual(LABEL_HOLD_PX - 1e-9);
      }
    }
  };
  it("pins on one point stack their labels one row each, in draw rank; apart, none moves", () => {
    expect(labelRows([box(100, 100), box(100, 100), box(100.3, 99.8)], [])).toEqual([0, 1, 2]);
    expect(labelRows([box(100, 100), box(300, 100), box(100, 200)], [])).toEqual([0, 0, 0]);
    expect(labelRows([null, box(100, 100), box(100, 100)], []), "a hidden pin moves nothing").toEqual([0, 0, 1]);
  });
  it("the rows step by a plate: its height and a gap; held while a plate and a pixel apart", () => {
    expect(LABEL_ROW_PX).toBe(LABEL_PLATE.heightPx + 3);
    expect(LABEL_HOLD_PX).toBe(LABEL_PLATE.heightPx + 1);
    expect(LABEL_LIFT_PX).toBe(POINT_MARKER.stemPx + POINT_MARKER.labelGapPx + LABEL_PLATE.heightPx / 2);
  });
  it("Codex R594 MT-I97: the PLACED labels keep a row apart — a pin a little below or above, a held pair, a third beside a lifted one", () => {
    for (const dy of [-25, -20, -15, -9, 0, 9, 15, 20, 25]) {
      const boxes = [null, box(100, 100), box(100, 100 + dy)];
      apart(boxes, labelRows(boxes, []));
      apart(boxes, labelRows(boxes, [0, 0, 1]));            // with the history of a coincidence
    }
    const held = [null, box(100, 100), box(100, 100 + LABEL_ROW_PX + 3)];   // a held pair
    apart(held, labelRows(held, [0, 0, 1]));
    const third = [box(100, 100), box(100, 100), box(100, 100 - LABEL_ROW_PX)];   // the third beside the lifted second
    apart(third, labelRows(third, [0, 1, 0]));
    apart(third, labelRows(third, []));
  });
  it("any placement keeps every pair apart, and small jitter never changes a row (seeded; 3 pins and all 8 slots)", () => {
    let seed = 7;
    const rnd = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
    for (let n = 0; n < 800; n++) {
      const slots = n < 400 ? [0, 1, 2] : [0, 1, 2, 3, 4, 5, 6, 7];
      const boxes: B[] = slots.map(() => rnd() < 0.15 ? null : box(100 + rnd() * 160, 100 + rnd() * 80, 40 + rnd() * 140));
      const prev = slots.map(() => Math.floor(rnd() * 3));
      let rows = labelRows(boxes, prev);
      apart(boxes, rows);
      // ±0.5 px about the place: a row may change ONCE (crossing a band), never back and forth
      const changes = slots.map(() => 0);
      for (let k = 0; k < 20; k++) {
        const jit = boxes.map(b => b && { ...b, x: b.x + (rnd() - 0.5), y: b.y + (rnd() - 0.5) });
        const next = labelRows(jit, rows);
        apart(jit, next);
        next.forEach((r, q) => { if (r !== rows[q]) changes[q]!++; });
        rows = next;
      }
      expect(Math.max(...changes), `a row flipped with jitter: ${JSON.stringify({ boxes, prev, changes })}`).toBeLessThanOrEqual(1);
    }
  });
  it("a label goes down only with room to spare: the hysteresis keeps a free place, never an overlap", () => {
    const R = LABEL_ROW_PX, H = LABEL_HOLD_PX, U = LABEL_UNSTACK_PX;   // 21, 19, 6
    // lifted while together; the pin R+U−1 px ABOVE: row 0 is clear by a row but not by the
    // margin — the held row 1 stands far off: kept; R+U+1 px above: back down
    expect(labelRows([null, box(100, 100), box(100, 100 - (R + U - 1))], [0, 0, 1])).toEqual([0, 0, 1]);
    expect(labelRows([null, box(100, 100), box(100, 100 - (R + U + 1))], [0, 0, 1])).toEqual([0, 0, 0]);
    // the pin R+4 px BELOW: lifted it stands 4 px from the other — not kept; row 0 keeps R+4: taken
    expect(labelRows([null, box(100, 100), box(100, 100 + R + 4)], [0, 0, 1])).toEqual([0, 0, 0]);
    // the pin 2 px below: held at row 1 (R−2 = H px apart) — never back to row 0 (2 px)
    expect(R - 2).toBe(H);
    expect(labelRows([null, box(100, 100), box(100, 102)], [0, 0, 1])).toEqual([0, 0, 1]);
    // a row 0 at H+1 px is kept; at H−1 px BELOW it goes up — one row would stand R−H+1 px off, two rows 2R−H+1
    expect(labelRows([null, box(100, 100), box(100, 100 + H + 1)], [0, 0, 0])).toEqual([0, 0, 0]);
    expect(labelRows([null, box(100, 100), box(100, 100 + H - 1)], [0, 0, 0])).toEqual([0, 0, 2]);
    // a held row that became an overlap is left at once
    const third = [box(100, 100), box(100, 100 - R), box(100, 100)];
    apart(third, labelRows(third, [0, 0, 1]));
  });
  // Since 2026-12-13 EVERY label takes part (8 fixed slots in LABEL_RANK
  // order): the top view put "G54" on "Program bounds" — the type label at
  // the box's corner and the work zero's label over its origin, both at the
  // part's corner on screen (renders 13.12.).
  it("a type label and an axes label on one spot: one row apart; a slot that empties lets the other back down", () => {
    // slots: machineBounds, programBounds, workZero, programZeroGhost, workPlane, toolsetter, toolChange, controlPoint
    const s: B[] = [null, box(400, 300, 150), box(410, 300, 40), null, null, null, null, null];
    const rows = labelRows(s, []);
    expect(rows[1]).toBe(0);
    expect(rows[2]).toBe(1);
    apart(s, rows);
    const gone = [...s]; gone[1] = null;   // the program unloaded
    expect(labelRows(gone, rows)[2]).toBe(0);
  });
  // The ghost ("program zero (machine)") comes and goes with the table's
  // angle beside "G54": the active fixture keeps its row, the ghost yields —
  // "G54" jumped 21 px with every toggle while the ghost ranked first
  // (idle-load MT632-01 drew for "bound", 2026-12-13).
  it("the ghost beside G54 yields: G54 keeps row 0 when the ghost appears and when it goes", () => {
    expect(LABEL_RANK.workZero).toBeLessThan(LABEL_RANK.programZeroGhost);
    // the slots as the viewer orders them (ThreeViewer's LABEL_SLOTS): by rank
    const slots = (Object.keys(LABEL_RANK) as (keyof typeof LABEL_RANK)[]).sort((a, b) => LABEL_RANK[a] - LABEL_RANK[b]);
    const g54 = slots.indexOf("workZero"), ghost = slots.indexOf("programZeroGhost");
    const alone: B[] = slots.map(() => null);
    alone[g54] = box(535, 473, 40);
    const r0 = labelRows(alone, []);
    expect(r0[g54]).toBe(0);
    const both = [...alone]; both[ghost] = box(531, 478, 160);   // the ghost on G54's place (5 px apart)
    const r1 = labelRows(both, r0);
    expect(r1[g54], "G54 stays").toBe(0);
    // the ghost's anchor lies 5 px under G54's (as in the TWP scene): one row
    // up would leave 16 px — less than the row the search keeps (21 px) — so it
    // goes up two; it moves, G54 never
    expect(r1[ghost], "the ghost goes up, clear of G54").toBe(2);
    apart(both, r1);
    expect(labelRows(alone, r1)[g54], "the ghost gone: G54 still there").toBe(0);
  });
  // Codex R657 LP-I03: a tip behind a perspective eye projected mirrored —
  // the cross at (0, −5, 0) turned 180° about Z, seen from above at 45°,
  // the eye coming down from 70 to 50 past the Z tip (60): 573 px of lift.
  it("a perspective eye past an arrow's tip: the arrow is clipped at the near plane — no jump, never off the canvas", () => {
    const cam = new THREE.PerspectiveCamera(45, 1200 / 800, 0.1, 5000);
    const o = new THREE.Vector3(0, -5, 0);
    const tips = [new THREE.Vector3(-60, -5, 0), new THREE.Vector3(0, -65, 0), new THREE.Vector3(0, -5, 60)];   // X, Y turned 180°; Z
    let last: number | null = null;
    const ds = [70, 65, 61, 60.2, 60.1 + 1e-9, 60.1, 60.1 - 1e-9, 60, 59.9, 55, 50];
    for (const d of ds) {
      cam.position.set(0, 0, d); cam.up.set(0, 1, 0); cam.lookAt(0, 0, 0); cam.updateMatrixWorld(); cam.updateProjectionMatrix();
      const lifts: number[] = [];
      const s = axesLabelScreen(o, tips, cam, 1200, 800, lifts);
      expect(s, `eye at ${d}: the origin is in front`).not.toBeNull();
      expect(lifts.every(Number.isFinite), `eye at ${d}: finite tips ${JSON.stringify(lifts)}`).toBe(true);
      // every arrow runs level or down on screen: the label stands at the origin
      expect(s!.lift, `eye at ${d}: lift ${s!.lift} (tips ${JSON.stringify(lifts)})`).toBeLessThan(1);
      if (last !== null) expect(Math.abs(s!.lift - last)).toBeLessThan(1);
      last = s!.lift;
    }
  });
  // Fable LP-C01: an arrow RISING past the eye — clipped at the near plane,
  // its end stands far above the canvas (near 1, fov 45, 800 px: ~10 700 px)
  it("an arrow rising past the eye: the label keeps its room under the canvas top, never leaves the canvas", () => {
    const cam = new THREE.PerspectiveCamera(45, 1.5, 1, 5000);
    cam.position.set(0, 0, 0); cam.up.set(0, 1, 0); cam.lookAt(0, 0, -1); cam.updateMatrixWorld(); cam.updateProjectionMatrix();
    const o = new THREE.Vector3(0, -10, -30);
    const tips = [new THREE.Vector3(30, -10, -30), new THREE.Vector3(0, 20, 12)];   // level; up and behind the eye
    const oy = (1 + 10 / 30 / Math.tan(Math.PI / 8)) / 2 * 800;
    const raw = axesLabelScreen(o, tips, cam, 1200, 800)!;
    expect(raw.y).toBeCloseTo(oy, 6);
    expect(raw.lift, "unbounded the clip lifts it thousands of px").toBeGreaterThan(5000);
    const lifts: number[] = [];
    const s = axesLabelScreen(o, tips, cam, 1200, 800, lifts, 24)!;
    expect(s.lift).toBeCloseTo(oy - 24, 6);
    expect(lifts.length).toBe(2);
    expect(lifts[0]).toBeCloseTo(0, 6);
    expect(lifts[1]).toBeCloseTo(oy - 24, 6);
  });
  it("the room under the top: a tip lower than it is untouched; an origin above it lifts nothing", () => {
    const cam = new THREE.OrthographicCamera(-600, 600, 400, -400, 0.1, 5000);
    cam.position.set(0, 0, 1000); cam.up.set(0, 1, 0); cam.lookAt(0, 0, 0); cam.updateMatrixWorld(); cam.updateProjectionMatrix();
    const up = (oy: number, tipUp: number) => axesLabelScreen(new THREE.Vector3(0, 400 - oy, 0), [new THREE.Vector3(0, 400 - oy + tipUp, 0)],
      cam, 1200, 800, undefined, 24)!.lift;
    expect(up(400, 60)).toBeCloseTo(60, 9);
    expect(up(70, 60)).toBeCloseTo(46, 9);      // the tip would stand at 10 px: counts at 24
    expect(up(10, 5)).toBe(0);
  });
  it("the origin behind the eye or at the near plane: no place", () => {
    const cam = new THREE.PerspectiveCamera(45, 1.5, 0.1, 5000);
    cam.position.set(0, 0, 10); cam.lookAt(0, 0, 0); cam.updateMatrixWorld(); cam.updateProjectionMatrix();
    const tips = [new THREE.Vector3(1, 0, 20), new THREE.Vector3(0, 1, 20), new THREE.Vector3(0, 0, 21)];
    expect(axesLabelScreen(new THREE.Vector3(0, 0, 20), tips, cam, 1200, 800)).toBeNull();
    expect(axesLabelScreen(new THREE.Vector3(0, 0, 9.95), tips, cam, 1200, 800)).toBeNull();
    expect(axesLabelScreen(new THREE.Vector3(0, 0, 9.8), tips, cam, 1200, 800)).not.toBeNull();
  });
  it("a parallel view: the tips' heights over the origin as drawn, the label over the highest", () => {
    const cam = new THREE.OrthographicCamera(-600, 600, 400, -400, 0.1, 5000);
    cam.position.set(0, 0, 1000); cam.up.set(0, 1, 0); cam.lookAt(0, 0, 0); cam.updateMatrixWorld(); cam.updateProjectionMatrix();
    const lifts: number[] = [];
    const s = axesLabelScreen(new THREE.Vector3(0, 0, 0), [new THREE.Vector3(60, 0, 0), new THREE.Vector3(0, 60, 0), new THREE.Vector3(0, 0, 60)],
      cam, 1200, 800, lifts);
    expect(s!.x).toBeCloseTo(600, 9);
    expect(s!.y).toBeCloseTo(400, 9);
    expect(lifts.map(v => Math.round(v * 1e6) / 1e6 + 0)).toEqual([0, 60, 0]);
    expect(s!.lift).toBeCloseTo(60, 9);
  });
  it("an axes label stands over its HIGHEST arrow tip, never under the origin; continuous where two tips tie", () => {
    expect(axesLabelLift(200, [150, 180, 210])).toBe(50);
    expect(axesLabelLift(200, [210, 220, 205]), "every tip below the origin: at the origin").toBe(0);
    // two tips swapping order by a hair move the lift by that hair, never by a jump
    const a = axesLabelLift(200, [160, 160.2, 230]), b = axesLabelLift(200, [160.2, 160, 230]);
    expect(Math.abs(a - b)).toBeLessThan(1e-9);
    expect(Math.abs(axesLabelLift(200, [160, 160.3, 230]) - axesLabelLift(200, [160.1, 160, 230]))).toBeLessThanOrEqual(0.1 + 1e-9);
  });
  it("a row puts the label one row higher up on screen; row 0 centres the plate over the stem", () => {
    const label = new THREE.Object3D();
    const m = buildPointMarker({ color: "#15181c", alt: "#f0f2f4", label, name: "controlPoint" });
    posePointMarker(m, 1, new THREE.Vector3(0, 0, 1));
    const z0 = label.position.z;
    expect(z0).toBeCloseTo(LABEL_LIFT_PX, 9);
    expect(z0 - LABEL_PLATE.heightPx / 2, "the plate's foot keeps the gap over the stem").toBeCloseTo(POINT_MARKER.stemPx + POINT_MARKER.labelGapPx, 9);
    posePointMarker(m, 1, new THREE.Vector3(0, 0, 1), 1);
    expect(label.position.z - z0).toBeCloseTo(LABEL_ROW_PX, 9);
  });
});
