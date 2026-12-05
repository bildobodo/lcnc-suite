import { describe, expect, it } from "vitest";
import { modalityAfter, NAV_KEYS } from "./focusModality";

describe("the focus ring follows the input that moved focus (M3)", () => {
  it("a real press takes the ring away, a navigation key brings it back, other keys change nothing", () => {
    expect(modalityAfter({ type: "pointerdown", isTrusted: true })).toBe(true);
    for (const key of NAV_KEYS) expect(modalityAfter({ type: "keydown", isTrusted: true, key }), key).toBe(false);
    for (const key of [" ", "Enter", "Escape", "p", "F5", "Shift"])
      expect(modalityAfter({ type: "keydown", isTrusted: true, key }), key).toBeNull();
  });
  it("a script's synthetic event decides nothing", () => {
    expect(modalityAfter({ type: "pointerdown", isTrusted: false })).toBeNull();
    expect(modalityAfter({ type: "keydown", isTrusted: false, key: "Tab" })).toBeNull();
  });
});
