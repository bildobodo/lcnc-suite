import { expect, it } from 'vitest';
import { camera, projectPlane, tableTurn, headDirection, planeLabel, fitPlanePicture, type Rect } from './planeGraphic';
import { rotatedPlaneAngles } from './planeAngles';
it('looks from above the right-handed XYZ triad, with Z up on screen', () => {
  expect(camera[2]).toBeGreaterThan(0);
  const [x, y, z] = [[1, 0, 0], [0, 1, 0], [0, 0, 1]].map(p => projectPlane(p as [number, number, number]));
  expect(z![1]).toBeLessThan(0); expect(x![0] * y![1] - x![1] * y![0]).toBeLessThan(0);
  expect(tableTurn([0, 1, 0], 90)[2]).toBeCloseTo(-1, 12);
});
it('fills the available card in one direction while keeping fixed-size footprints inside the token margin', () => {
  const anchors = [{ at: [-20, -35] as const, box: { left: -6, right: 6, top: -4, bottom: 4 } },
    { at: [80, 40] as const, box: { left: -10, right: 10, top: -8, bottom: 8 } }];
  for (const [width, height] of [[300, 130], [130, 300]]) {
    const f = fitPlanePicture(anchors, width!, height!, 12);
    const left = Math.min(...anchors.map(a => a.at[0] * f.gain + f.x + a.box.left));
    const right = Math.max(...anchors.map(a => a.at[0] * f.gain + f.x + a.box.right));
    const top = Math.min(...anchors.map(a => a.at[1] * f.gain + f.y + a.box.top));
    const bottom = Math.max(...anchors.map(a => a.at[1] * f.gain + f.y + a.box.bottom));
    expect(left).toBeGreaterThanOrEqual(12); expect(right).toBeLessThanOrEqual(width! - 12);
    expect(top).toBeGreaterThanOrEqual(12); expect(bottom).toBeLessThanOrEqual(height! - 12);
    expect(Math.min(left, top)).toBeCloseTo(12, 10);
  }
});
it('keeps a local label next to its arrow or point, never moving it to a distant free area', () => {
  const local = { at: [200, 100] as const, radius: 30, padding: 12, top: 12 };
  const p = planeLabel([220, 110], [], [], 400, 250, 14, local)!;
  expect(Math.hypot(p[0] - 200, p[1] - 14 * .35 - 100)).toBeLessThanOrEqual(30);
  expect(planeLabel([220, 110], [], [{ left: 160, right: 240, top: 60, bottom: 140 }], 400, 250, 14, local)).toBeNull();
});
it('uses intrinsic XYZ, independently multiplying three elementary rotations', () => {
  const mul = (a: number[][], b: number[][]) => a.map(row => b[0]!.map((_, j) => row.reduce((s, v, k) => s + v * b[k]![j]!, 0)));
  for (const angles of [[20, -15, 30], [90, 90, 90], [-179, 89, 179], [0, 0, 0]]) {
    const [x, y, z] = angles.map(v => v * Math.PI / 180), c = Math.cos, s = Math.sin;
    const a = [[1, 0, 0], [0, c(x!), -s(x!)], [0, s(x!), c(x!)]],
      b = [[c(y!), 0, s(y!)], [0, 1, 0], [-s(y!), 0, c(y!)]],
      d = [[c(z!), -s(z!), 0], [s(z!), c(z!), 0], [0, 0, 1]];
    const expected = mul(mul(a, b), d), got = rotatedPlaneAngles(angles);
    got.forEach((row, i) => row.forEach((v, j) => expect(v).toBeCloseTo(expected[i]![j]!, 12)));
    if (angles[0] === 20) expect(got).not.toEqual(mul(mul(d, b), a));
  }
});
it('a 90 degree nutating head gives sin(B), 0, cos(B); C turns that normal', () => {
  const n = headDirection(30, 90, 90);
  expect(n[0]).toBeCloseTo(0, 12); expect(n[1]).toBeCloseTo(.5, 12); expect(n[2]).toBeCloseTo(Math.sqrt(3) / 2, 12);
  expect(headDirection(0, 73, 30)).toEqual([0, 0, 1]);
});
it('moves labels off crossing lines and each other, or asks for the reserved row', () => {
  const used: Rect[] = [], line = [[[0, 100], [400, 100]]] as const;
  const p = planeLabel([200, 100], line, used, 400, 250, 20)!;
  expect(p).not.toEqual([200, 100]); expect(used[0]!.top > 100 || used[0]!.bottom < 100).toBe(true);
  const q = planeLabel([200, 100], line, used, 400, 250, 20)!;
  expect(q).not.toEqual(p);
  expect(planeLabel([200, 100], [], [{ left: 0, right: 400, top: 0, bottom: 250 }], 400, 250, 20)).toBeNull();
});
