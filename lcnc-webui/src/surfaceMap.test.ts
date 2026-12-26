import { describe, it, expect } from "vitest";
import * as THREE from "three";
import { parseSurfaceMap, type SurfaceMap } from "./surfaceMap";
import { mapHeights, mapNotes, signedZ } from "./surfaceMapView";
import { createSurfaceController } from "./viewer/surfaceController";
import type { ViewerCtx } from "./viewer/viewerContext";

const RAW = { id: 77, at: new Date(2026, 11, 25, 17, 5).getTime() / 1000, points: 25, fixture: 1, zero_z: -30, earlier: false };
const map = (o: Partial<typeof RAW> = {}): SurfaceMap => parseSurfaceMap({ ...RAW, ...o })!;

describe("the frame's surface_map", () => {
  it("is taken whole or not at all", () => {
    expect(map()).toEqual({ id: 77, at: RAW.at, points: 25, fixture: 1, zeroZ: -30, earlier: false });
    for (const bad of [null, undefined, 1, {}, { ...RAW, zero_z: null }, { ...RAW, at: NaN }, { ...RAW, id: undefined }, { ...RAW, earlier: undefined }])
      expect(parseSurfaceMap(bad)).toBeNull();
  });
});

describe("the heights a map adds to Z", () => {
  const three = map({ points: 3 });
  it("the lowest and the highest of its own points; other points are not its own", () => {
    expect(mapHeights(three, [[0, 0, -0.12], [1, 0, 0.38], [2, 0, 0]])).toEqual([-0.12, 0.38]);
    for (const bad of [null, [], [[0, 0, 1], [1, 0, 1]], [[0, 0, NaN], [1, 0, NaN], [2, 0, NaN]]] as ([number, number, number][] | null)[])
      expect(mapHeights(three, bad)).toBeNull();
    expect(mapHeights(null, [[0, 0, 1]])).toBeNull();
    expect([signedZ(-0.12, false), signedZ(0.38, true)]).toEqual(["−0.120", "+0.3800"]);
  });
});

describe("what the switch-on dialog says of the map", () => {
  it("nothing when it was scanned just now and the zero stands", () => {
    expect(mapNotes(map(), { fixture: 1, zeroZ: -30 }, "mm")).toEqual([]);
    expect(mapNotes(map(), { fixture: 1, zeroZ: -30.0004 }, "mm")).toEqual([]);
  });
  it("the Z zero moved since: by how much, and that the height follows", () => {
    expect(mapNotes(map(), { fixture: 1, zeroZ: -30.2 }, "mm")).toEqual(["Z zero moved −0.200 mm since the scan — the height follows it."]);
    expect(mapNotes(map(), { fixture: 1, zeroZ: -29.999 }, "mm")).toEqual(["Z zero moved +0.001 mm since the scan — the height follows it."]);
  });
  it("another fixture: which one the height follows, not a distance between two zeros", () => {
    expect(mapNotes(map(), { fixture: 2, zeroZ: -50 }, "mm")).toEqual(["Scanned in G54 — the height follows G55's Z zero."]);
  });
  it("an unread zero is said, never taken as unmoved", () => {
    for (const now of [{ fixture: null, zeroZ: -30 }, { fixture: 1, zeroZ: null }])
      expect(mapNotes(map(), now, "mm")).toEqual(["Z zero not read — the height follows it."]);
  });
  it("a map from before the last homing or restart asks for the part", () => {
    expect(mapNotes(map({ earlier: true }), { fixture: 1, zeroZ: -30 }, "mm"))
      .toEqual(["Map from 25.12. 17:05, before the last homing or restart — is the part still in place?"]);
  });
});

describe("where the surface lies in the 3D view", () => {
  // machine frame > work group > workOrigin (live zero) > workRotGroup (its rotation)
  const scene = new THREE.Scene(), work = new THREE.Group(), origin = new THREE.Group(), rot = new THREE.Group();
  scene.add(work); work.add(origin); origin.add(rot);
  origin.position.set(100, 50, -30); rot.rotation.z = Math.PI / 2;
  const ctx = { scene, workOrigin: origin, workRotGroup: rot, requestRender: () => {} } as unknown as ViewerCtx;
  const pts: [number, number, number][] = [[10, 20, 1], [30, 20, 1], [10, 40, 1], [30, 40, 1]];
  const grid = { x: [10, 30], y: [20, 40], zi: [[1, 1], [1, 1]], method: 1 };
  const corner = () => {
    let mesh: THREE.Mesh | null = null;
    scene.traverse(o => { if ((o as THREE.Mesh).isMesh && !(o as THREE.InstancedMesh).isInstancedMesh) mesh = o as THREE.Mesh; });
    scene.updateMatrixWorld(true);
    const p = mesh!.geometry.attributes.position!;
    return new THREE.Vector3(p.getX(0), p.getY(0), p.getZ(0)).applyMatrix4(mesh!.matrixWorld).toArray().map(v => Math.round(v * 1e3) / 1e3);
  };
  it("a machine map stays in X/Y whatever the zero and its rotation do; its height follows the Z zero", () => {
    const s = createSurfaceController();
    s.place(true, -30); s.build(ctx, pts, grid);
    expect(corner()).toEqual([10, 20, -29]);
    origin.position.set(300, 0, -30.5); s.place(true, -30.5);
    expect(corner()).toEqual([10, 20, -29.5]);
    origin.position.set(100, 50, -30);
    s.dispose();
  });
  it("a file no scan of ours made lies at the live zero, as it is applied", () => {
    const s = createSurfaceController();
    s.place(false, -30); s.build(ctx, pts, grid);
    expect(corner()).toEqual([80, 60, -29]);
    s.dispose();
  });
});
