// The one closed-gate presentation for both Gate forms (M8, Codex R622
// Q-M8-4): a permission class or a client condition with its own reason.
// Gate.vue provides gateScope(); every control explains with
// controlReason() — no second logic for the device's local Gate.
import "./testGlobals";
import { describe, expect, it } from "vitest";
import { controlReason, gateScope, GATE_CLOSED_REASON } from "./gateExplain";

const SAVE = "Save this device to adjust it";

describe("a Gate's scope (both forms)", () => {
  it("open provides nothing; closed provides its reason", () => {
    expect(gateScope(null, true, SAVE)).toBeNull();
    expect(gateScope(null, false, SAVE)).toBe(SAVE);
  });

  it("closed without a reason stays closed with the generic one — never null", () => {
    for (const r of [undefined, null, ""]) expect(gateScope(null, false, r)).toBe(GATE_CLOSED_REASON);
  });

  it("the outer closed scope wins, in both nesting directions", () => {
    const notArmed = "Not armed — press Arm";
    // a class Gate (closed) around a local one (closed): the class's reason
    const outerClass = gateScope(null, false, notArmed);
    expect(gateScope(outerClass, false, SAVE)).toBe(notArmed);
    // a local Gate (closed) around a class Gate (closed or open): the local reason
    const outerLocal = gateScope(null, false, SAVE);
    expect(gateScope(outerLocal, false, notArmed)).toBe(SAVE);
    expect(gateScope(outerLocal, true, notArmed)).toBe(SAVE);
    // an open outer Gate leaves the inner one its own state
    expect(gateScope(gateScope(null, true, notArmed), false, SAVE)).toBe(SAVE);
    expect(gateScope(gateScope(null, true, SAVE), true, notArmed)).toBeNull();
  });

  it("the device's states change the reason the scope provides", () => {
    const states: [boolean, string | null][] = [
      [false, "Not connected yet"], [false, SAVE], [true, null]];   // unbound → unsaved → saved
    expect(states.map(([open, why]) => gateScope(null, open, why))).toEqual(["Not connected yet", SAVE, null]);
  });
});

describe("a control's reason", () => {
  it("its own reason first, else the closed Gate's", () => {
    expect(controlReason("Not armed — press Arm", SAVE)).toBe("Not armed — press Arm");
    expect(controlReason(undefined, SAVE)).toBe(SAVE);
    expect(controlReason(undefined, null)).toBeUndefined();
  });
});
