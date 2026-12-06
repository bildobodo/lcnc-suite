import "./testGlobals";
import { describe, expect, it } from "vitest";
import { shownInvalidNow, stepKnownInvalid, type Shown, type ValidityInputs } from "./previewValidity";

const v = (version: number, programId = "e.1"): Shown => ({ programId, version });
const base: ValidityInputs = { active: "e.1", shown: v(586), failed: null, invalid: null, revalidated: null };
const failedOn = (version: number | null) => ({ programId: "e.1", version });

describe("the shown publication's validity (M1, Codex R585–R589)", () => {
  it("a failure naming the shown version, or the invalid record, marks it", () => {
    expect(stepKnownInvalid(null, { ...base, failed: failedOn(586) })).toEqual(v(586));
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
  it("a replacement adopted while the status still names the old failure is not that failure's (R588)", () => {
    // 587 adopted, the status still says: failed replacing 586, invalid 586
    const i = { ...base, shown: v(587), failed: failedOn(586), invalid: v(586) };
    const k = stepKnownInvalid(v(586), i);
    expect(k).toBeNull();
    expect(shownInvalidNow(k, i)).toBe(false);
    // then the clean status: still current
    expect(shownInvalidNow(stepKnownInvalid(k, { ...base, shown: v(587) }), { ...base, shown: v(587) })).toBe(false);
  });
  it("a load's first failed parse marks nothing shown; its later first success is current", () => {
    expect(shownInvalidNow(null, { ...base, shown: null, failed: failedOn(null) }), "nothing current").toBe(true);
    const i = { ...base, shown: v(1), failed: failedOn(null) };
    expect(stepKnownInvalid(null, i)).toBeNull();
    expect(shownInvalidNow(null, i)).toBe(false);
  });
  it("a failure covers the version it names AND older ones of the load, never a newer one (R589)", () => {
    // the server published 587; this page still shows 586; the next refresh fails replacing 587
    const behind = { ...base, shown: v(586), failed: failedOn(587), invalid: v(587) };
    const k = stepKnownInvalid(null, behind);
    expect(k, "586 is not current either").toEqual(v(586));
    expect(shownInvalidNow(k, behind)).toBe(true);
    // the lock gone, no replacement yet: still invalid on the page
    expect(shownInvalidNow(stepKnownInvalid(k, base), base)).toBe(true);
    // a successful 588 adopted while the status still names 587's failure: current
    const ahead = { ...base, shown: v(588), failed: failedOn(587), invalid: v(587) };
    const k2 = stepKnownInvalid(k, ahead);
    expect(k2).toBeNull();
    expect(shownInvalidNow(k2, ahead)).toBe(false);
    // another load's record covers nothing here
    expect(stepKnownInvalid(null, { ...base, invalid: v(900, "e.2") })).toBeNull();
  });
});
