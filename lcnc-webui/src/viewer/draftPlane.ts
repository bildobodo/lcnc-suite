import { readPlane } from '../planeGuideStatus';

/** Display pins in the table frame, like assemble_twp_plane. The setup
 * commands support native millimetres only; modal G20 does not change that.
 * No table rotation or tool offset: the viewer's work group supplies A. */
export function draftPlaneFrame(value: unknown, nativeUnit: unknown): number[] | null {
  const p = nativeUnit === 'mm' ? readPlane(value) : null;
  return p ? [...p.datum.map((v, i) => v + p.origin[i]!),
    ...p.rotation.map(row => row[2]!), ...p.rotation.map(row => row[0]!)] : null;
}
