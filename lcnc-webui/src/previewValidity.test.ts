import "./testGlobals";
import { describe, expect, it } from "vitest";
import { shownInvalidNow, stepMemory, type Memory, type Shown, type ValidityInputs } from "./previewValidity";

const v = (version: number, programId = "e.1"): Shown => ({ programId, version });
const none: ValidityInputs = { active: "e.1", shown: null, failed: null, invalid: null, revalidated: null };
const failedOn = (version: number | null, programId = "e.1") => ({ programId, version });

/** Run a sequence of inputs; return [memory, invalid?] after each step. */
function run(steps: ValidityInputs[]): Array<[Memory | null, boolean]> {
  let m: Memory | null = null;
  return steps.map(i => { m = stepMemory(m, i); return [m, shownInvalidNow(m, i)]; });
}
const verdicts = (steps: ValidityInputs[]) => run(steps).map(([, bad]) => bad);

describe("the shown publication's validity (M1, Codex R585–R590): a bound per load", () => {
  it("a failure covers its version and every older one, never a newer one", () => {
    expect(verdicts([
      { ...none, shown: v(586), failed: failedOn(586), invalid: v(586) },    // the very version
      { ...none, shown: v(586) },                                            // markers gone, nothing replaced
      { ...none, shown: v(587) },                                            // a replacement adopted
    ])).toEqual([true, true, false]);
  });
  it("R588: a replacement adopted before the status that still names the old failure is current", () => {
    expect(verdicts([
      { ...none, shown: v(586), failed: failedOn(586), invalid: v(586) },
      { ...none, shown: v(587), failed: failedOn(586), invalid: v(586) },
      { ...none, shown: v(587) },
    ])).toEqual([true, false, false]);
  });
  it("R589: a page behind the server stays invalid after the markers and a failed download", () => {
    expect(verdicts([
      { ...none, shown: v(586) },
      { ...none, shown: v(586), failed: failedOn(587), invalid: v(587) },
      { ...none, shown: v(586) },
    ])).toEqual([false, true, true]);
  });
  it("R590: the bound is kept with nothing shown and across a change of the shown version", () => {
    for (const first of [v(586), null]) {
      expect(verdicts([
        { ...none, shown: first, failed: failedOn(587), invalid: v(587) },   // the failure, 587 not adopted yet
        { ...none, shown: first },                                           // 588 published: markers gone
        { ...none, shown: v(587) },                                          // 587 arrives late
        { ...none, shown: v(588) },                                          // 588 adopted
      ]), `initial ${first?.version ?? "none"}`).toEqual([true, first !== null, true, false]);
    }
  });
  it("a load's first failed parse sets no bound: nothing shown is no current preview, its first success is current", () => {
    expect(verdicts([
      { ...none, failed: failedOn(null) },
      { ...none, shown: v(1), failed: failedOn(null) },
      { ...none, shown: v(1) },
    ])).toEqual([true, false, false]);
  });
  it("a verify-same names exactly the version at the bound current again — until a later report covers it", () => {
    expect(verdicts([
      { ...none, shown: v(600), failed: failedOn(600), invalid: v(600) },
      { ...none, shown: v(600), revalidated: v(599) },                       // another version: no
      { ...none, shown: v(600), revalidated: v(600) },                       // exactly: yes
      { ...none, shown: v(600) },                                            // the signal gone: still held
      { ...none, shown: v(600), failed: failedOn(600), invalid: v(600) },    // reported again
      { ...none, shown: v(600) },
    ])).toEqual([true, true, false, false, true, true]);
  });
  it("another load starts afresh", () => {
    expect(verdicts([
      { ...none, shown: v(586), failed: failedOn(586), invalid: v(586) },
      { ...none, active: "e.2", shown: v(1, "e.2") },
    ])).toEqual([true, false]);
  });
});
