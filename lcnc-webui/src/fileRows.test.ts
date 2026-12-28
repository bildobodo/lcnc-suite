import { describe, expect, it } from "vitest";
import { FILE_SORT, fileSortOf, matchingFiles, pressedSort, sortedFiles } from "./fileRows";
import type { FileEntry } from "./lcncApi";

const file = (name: string, modified?: number, size?: number, folder?: string): FileEntry =>
  ({ name, type: "file", path: `/nc/${name}`, modified, size, folder });
const dir = (name: string): FileEntry => ({ name, type: "directory", path: name });
const ALL = [file("part10.ngc", 30, 5), dir("old"), file("Part2.ngc", 10, 900), file("b.ngc", 20, 5), dir("Alt")];
const named = (f: FileEntry[]) => f.map(e => e.name);

describe("the order", () => {
  it("newest first to begin with, the folders over them", () => {
    expect(named(sortedFiles(ALL, FILE_SORT))).toEqual(["Alt", "old", "part10.ngc", "b.ngc", "Part2.ngc"]);
  });
  it("names count their numbers, both ways", () => {
    expect(named(sortedFiles(ALL, { by: "name", up: true }))).toEqual(["Alt", "old", "b.ngc", "Part2.ngc", "part10.ngc"]);
    expect(named(sortedFiles(ALL, { by: "name", up: false }))).toEqual(["old", "Alt", "part10.ngc", "Part2.ngc", "b.ngc"]);
  });
  it("the same size goes by name; what has no date is the oldest", () => {
    expect(named(sortedFiles(ALL, { by: "size", up: false })).slice(2)).toEqual(["Part2.ngc", "b.ngc", "part10.ngc"]);
    expect(named(sortedFiles([file("x"), file("y", 1)], FILE_SORT))).toEqual(["y", "x"]);
  });
  it("a head turns its own order round and begins the usual way", () => {
    expect(pressedSort(FILE_SORT, "date")).toEqual({ by: "date", up: true });
    expect(pressedSort(FILE_SORT, "name")).toEqual({ by: "name", up: true });
    expect(pressedSort({ by: "name", up: true }, "size")).toEqual({ by: "size", up: false });
  });
  it.each([null, undefined, {}, { by: "colour", up: true }, { by: "name" }, "name"])("a stored %j is the default", v => {
    expect(fileSortOf(v)).toEqual(FILE_SORT);
  });
  it("a stored choice is kept", () => { expect(fileSortOf({ by: "size", up: true, x: 1 })).toEqual({ by: "size", up: true }); });
});

it("a search takes every word, in the name or the folder", () => {
  const found = [file("Plate.ngc", 1, 1, "jobs/old"), file("plate.ngc", 1, 1, "jobs"), file("ring.ngc", 1, 1, "")];
  expect(matchingFiles(found, "PLATE")).toHaveLength(2);
  expect(matchingFiles(found, " old plate ")).toEqual([found[0]]);
  expect(matchingFiles(found, "ring jobs")).toEqual([]);
  expect(matchingFiles(found, " ")).toHaveLength(3);
});
