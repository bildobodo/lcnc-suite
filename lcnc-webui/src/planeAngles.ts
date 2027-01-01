// Intrinsic X, then rotated Y, then rotated Z. The UI previews this matrix;
// the gateway owns the P0 Q313 conversion and validates its machine read-back.
export type PlaneVector = [number, number, number];
export function rotatedPlaneAngles(angles: readonly number[]): number[][] {
  const [i, j, k] = angles.map(v => v * Math.PI / 180);
  if (i === undefined || j === undefined || k === undefined || angles.length !== 3 || !angles.every(Number.isFinite)) return [];
  const ci = Math.cos(i), si = Math.sin(i), cj = Math.cos(j), sj = Math.sin(j), ck = Math.cos(k), sk = Math.sin(k);
  return [[cj * ck, -cj * sk, sj], [ci * sk + si * sj * ck, ci * ck - si * sj * sk, -si * cj],
    [si * sk - ci * sj * ck, si * ck + ci * sj * sk, ci * cj]];
}
