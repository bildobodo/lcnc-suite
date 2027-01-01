import { describe, expect, it } from 'vitest';
import { draftPlaneFrame } from './draftPlane';

const plane = { datum: [10, 20, -30], origin: [3, -5, 7],
  // Right-handed quarter turn about X. These are matrix rows, not columns.
  rotation: [[1, 0, 0], [0, 0, -1], [0, 1, 0]] };
describe('the guide draft uses the published table-frame convention', () => {
  it('adds the datum once and reads the X/Z columns without applying A or a tool offset', () => {
    const before = JSON.stringify(plane);
    expect(draftPlaneFrame(plane, 'mm')).toEqual([13, 15, -23, 0, -1, 0, 1, 0, 0]);
    expect(JSON.stringify(plane)).toBe(before);
  });
  it('does not reinterpret native inch or unread machine numbers as the mm setup fields', () => {
    for (const unit of ['in', 'inch', undefined, null, 1, '']) expect(draftPlaneFrame(plane, unit)).toBeNull();
  });
  it('uses a second right-handed non-diagonal matrix without an Euler round-trip', () => {
    expect(draftPlaneFrame({ ...plane, rotation: [[0, 0, 1], [1, 0, 0], [0, 1, 0]] }, 'mm'))
      .toEqual([13, 15, -23, 1, 0, 0, 0, 1, 0]);
  });
  it('keeps absent or malformed candidates absent', () => {
    for (const bad of [null, {}, { ...plane, origin: [0, 0, NaN] }, { ...plane, datum: [0, 0] },
      { ...plane, rotation: [[1, 0, 0], [0, 1, 0], [0, 0, -1]] }, { ...plane, rotation: [[1, 0, 0], [1, 0, 0], [0, 0, 1]] }])
      expect(draftPlaneFrame(bad, 'mm')).toBeNull();
  });
});
