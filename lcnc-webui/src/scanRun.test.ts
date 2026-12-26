import { describe, expect, it } from "vitest";
import { heightShare, nextPoint, parseScanRun, sameGrid, scanLabelWidth, timeLeft } from "./scanRun";

const RAW = { n: "a.1", v: 3, state: "running", grid: [10, 50, 10, 40, 3, 2], done: 2, missed: 1, left_s: 95, why: null };
const GRID = { x0: 10, x1: 50, y0: 10, y1: 40, nx: 3, ny: 2 };

describe("the frame's surface_scan", () => {
  it("is read whole", () => {
    expect(parseScanRun(RAW)).toEqual({ n: "a.1", v: 3, state: "running", grid: GRID, done: 2, missed: 1, leftS: 95, why: null });
    expect(parseScanRun({ ...RAW, state: "stopped", left_s: null, why: "Scan incomplete" })).toMatchObject({ leftS: null, why: "Scan incomplete" });
  });
  it.each([null, undefined, "x", {}, { ...RAW, n: 1 }, { ...RAW, state: "new" }, { ...RAW, grid: [1, 2] }, { ...RAW, grid: [10, 50, 10, 40, 3, null] },
           { ...RAW, done: "2" }, { ...RAW, v: undefined }])("or not at all (%j)", raw => expect(parseScanRun(raw)).toBeNull());
});

it("another grid is another scan's; the last digits of the file are not", () => {
  expect(sameGrid(GRID, { ...GRID, x1: 50.000001 })).toBe(true);
  for (const o of [{ x0: 11 }, { x1: 51 }, { y0: 11 }, { y1: 41 }, { nx: 4 }, { ny: 3 }]) expect(sameGrid(GRID, { ...GRID, ...o }), JSON.stringify(o)).toBe(false);
});

it("the time left is said in minutes, or not at all", () => {
  expect([null, 0, 59, 60, 95, 600].map(timeLeft)).toEqual([null, "less than 1 min left", "less than 1 min left", "about 1 min left", "about 2 min left", "about 10 min left"]);
});

it("the next point follows the scan's way there and back; a missed one is behind it", () => {
  const p = (hits: [number, number, number][], missed: [number, number][] = []) => nextPoint(GRID, { hits, missed });
  expect(p([])).toEqual([0, 0]);
  expect(p([[0, 0, 1], [1, 0, 1]])).toEqual([2, 0]);
  expect(p([[0, 0, 1], [1, 0, 1]], [[2, 0]])).toEqual([2, 1]);
  expect(p([[0, 0, 1], [1, 0, 1], [2, 0, 1], [2, 1, 1]])).toEqual([1, 1]);
  expect(p([[0, 0, 1], [1, 0, 1], [2, 0, 1], [2, 1, 1], [1, 1, 1], [0, 1, 1]])).toBeNull();
});

it("a height's share of the colour; one alone stands in the middle", () => {
  expect([heightShare(1, 1, 3), heightShare(2, 1, 3), heightShare(3, 1, 3), heightShare(5, 5, 5)]).toEqual([0, 0.5, 1, 0.5]);
});

it("a height's width: the figures count, the point and the sign less", () => {
  expect(["5.01", "-0.30", "12.345"].map(scanLabelWidth)).toEqual([25, 30, 39]);
});
