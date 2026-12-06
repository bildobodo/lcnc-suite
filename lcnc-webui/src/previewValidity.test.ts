import "./testGlobals";
import { describe, expect, it } from "vitest";
import { shownInvalidNow, stepKnownInvalid, type Shown, type ValidityInputs } from "./previewValidity";

const v = (version: number, programId = "e.1"): Shown => ({ programId, version });
const base: ValidityInputs = { active: "e.1", shown: v(586), failedFor: null, invalid: null, revalidated: null };

describe("the shown publication's validity (M1, Codex R585–R587)", () => {
  it("a failure or the invalid record marks the version on screen", () => {
    expect(stepKnownInvalid(null, { ...base, failedFor: "e.1" })).toEqual(v(586));
    expect(stepKnownInvalid(null, { ...base, invalid: v(586) })).toEqual(v(586));
    expect(stepKnownInvalid(null, { ...base, invalid: v(585) }), "another version's record").toBeNull();
  });
  it("the gateway's marker gone is no release while the old bytes are on screen (fetching, or the download failed)", () => {
    const k = v(586);
    expect(stepKnownInvalid(k, base)).toEqual(k);
    expect(shownInvalidNow(k, base)).toBe(true);
  });
  it("released when another version is shown, or a verify-same names exactly it", () => {
    expect(stepKnownInvalid(v(586), { ...base, shown: v(587) })).toBeNull();
    expect(stepKnownInvalid(v(586), { ...base, shown: v(3, "e.2"), active: "e.2" })).toBeNull();
    expect(stepKnownInvalid(v(586), { ...base, revalidated: v(586) })).toBeNull();
    expect(stepKnownInvalid(v(586), { ...base, revalidated: v(585) })).toEqual(v(586));
    expect(stepKnownInvalid(v(586), { ...base, revalidated: v(586), invalid: v(586) }), "still named invalid").toEqual(v(586));
  });
  it("a failure of the active load is invalid even with nothing shown", () => {
    expect(shownInvalidNow(null, { ...base, shown: null, failedFor: "e.1" })).toBe(true);
    expect(shownInvalidNow(null, base)).toBe(false);
  });
});
