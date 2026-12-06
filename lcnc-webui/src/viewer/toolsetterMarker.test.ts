// The tool setter and the tool-change position (operator 2026-09-29/30):
// placed only where the position is known — a SET-UP tool setter, a G30 row
// read for X, Y and Z. Drawn as a pin with a label (pointMarker.ts).
import { describe, it, expect } from "vitest";
import * as THREE from "three";
import { toolChangePlacement, toolsetterPlacement } from "./toolsetterMarker";
import { buildPointMarker, labelRows, LABEL_GAP_X_PX, LABEL_HOLD_PX, LABEL_ROW_PX, pointMarkerSegments, posePointMarker, POINT_MARKER } from "./pointMarker";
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
  it("Codex R594 MT-I97: the PLACED labels keep a row apart — a pin a little below or above, a held pair, a third beside a lifted one", () => {
    for (const dy of [-15, -9, 0, 9, 15]) {
      const boxes = [null, box(100, 100), box(100, 100 + dy)];
      apart(boxes, labelRows(boxes, []));
      apart(boxes, labelRows(boxes, [0, 0, 1]));            // with the history of a coincidence
    }
    const held = [null, box(100, 100), box(100, 119)];       // a held pair at 19 px
    apart(held, labelRows(held, [0, 0, 1]));
    const third = [box(100, 100), box(100, 100), box(100, 83)];   // the third beside the lifted second
    apart(third, labelRows(third, [0, 1, 0]));
    apart(third, labelRows(third, []));
  });
  it("any placement keeps every pair apart, and small jitter never changes a row (seeded)", () => {
    let seed = 7;
    const rnd = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
    for (let n = 0; n < 400; n++) {
      const boxes: B[] = [0, 1, 2].map(() => rnd() < 0.15 ? null : box(100 + rnd() * 120, 100 + rnd() * 60, 60 + rnd() * 80));
      const prev = [0, 1, 2].map(() => Math.floor(rnd() * 3));
      let rows = labelRows(boxes, prev);
      apart(boxes, rows);
      // ±0.5 px about the place: a row may change ONCE (crossing a band), never back and forth
      const changes = [0, 0, 0];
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
    // lifted while together; the pin 20 px ABOVE: row 0 is clear (20 px) but not by the margin (22) —
    // the held row 1 stands 36 px away: kept; 23 px above: back down
    expect(labelRows([null, box(100, 100), box(100, 80)], [0, 0, 1])).toEqual([0, 0, 1]);
    expect(labelRows([null, box(100, 100), box(100, 77)], [0, 0, 1])).toEqual([0, 0, 0]);
    // the pin 20 px BELOW: lifted it stands 4 px from the other — not kept; row 0 keeps 20 px: taken
    expect(labelRows([null, box(100, 100), box(100, 120)], [0, 0, 1])).toEqual([0, 0, 0]);
    // the pin 2 px below: held at row 1 (14 px apart) — never back to row 0 (2 px)
    expect(labelRows([null, box(100, 100), box(100, 102)], [0, 0, 1])).toEqual([0, 0, 1]);
    // a row 0 at 15 px is kept (≥ 14); at 13 px BELOW it goes up — one row would stand 3 px off, two rows 19 px
    expect(labelRows([null, box(100, 100), box(100, 115)], [0, 0, 0])).toEqual([0, 0, 0]);
    expect(labelRows([null, box(100, 100), box(100, 113)], [0, 0, 0])).toEqual([0, 0, 2]);
    // a held row that became an overlap is left at once
    const third = [box(100, 100), box(100, 84), box(100, 100)];
    apart(third, labelRows(third, [0, 0, 1]));
  });
  it("a row puts the label one row higher up on screen", () => {
    const label = new THREE.Object3D();
    const m = buildPointMarker({ color: "#15181c", alt: "#f0f2f4", label, name: "controlPoint" });
    posePointMarker(m, 1, new THREE.Vector3(0, 0, 1));
    const z0 = label.position.z;
    posePointMarker(m, 1, new THREE.Vector3(0, 0, 1), 1);
    expect(label.position.z - z0).toBeCloseTo(LABEL_ROW_PX, 9);
  });
});
