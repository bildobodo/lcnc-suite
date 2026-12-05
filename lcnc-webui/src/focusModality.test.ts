import { describe, expect, it } from "vitest";
import { modalityStep, NAV_KEYS, type Modality, type ModalityEvent } from "./focusModality";

const run = (events: ModalityEvent[], s: Modality = { pointer: false, pending: false }) =>
  events.reduce(modalityStep, s);
const press: ModalityEvent = { type: "pointerdown", isTrusted: true };
const down = (key: string): ModalityEvent => ({ type: "keydown", isTrusted: true, key });
const up = (key: string): ModalityEvent => ({ type: "keyup", isTrusted: true, key });
const focusin: ModalityEvent = { type: "focusin", isTrusted: true };

describe("the focus ring follows a focus MOVE by the keyboard (M3)", () => {
  it("a press takes the ring away; a navigation key that moves focus brings it back", () => {
    expect(run([press]).pointer).toBe(true);
    for (const key of NAV_KEYS) expect(run([press, down(key), focusin, up(key)]).pointer, key).toBe(false);
  });
  it("a navigation key that moves NO focus keeps it away — the arrows and Page keys also jog", () => {
    expect(run([press, down("ArrowRight"), up("ArrowRight")]).pointer).toBe(true);
    expect(run([press, down("PageDown"), up("PageDown"), focusin]).pointer, "a later focus move is not the key's").toBe(true);
  });
  it("other keys change nothing, even when focus moves", () => {
    for (const key of [" ", "Enter", "Escape", "p", "F2"])
      expect(run([press, down(key), focusin, up(key)]).pointer, key).toBe(true);
  });
  it("a press during a held navigation key drops its mark", () => {
    expect(run([press, down("ArrowDown"), press, focusin]).pointer).toBe(true);
  });
  it("a script's synthetic event decides nothing", () => {
    expect(run([{ type: "pointerdown", isTrusted: false }]).pointer).toBe(false);
    expect(run([press, { type: "keydown", isTrusted: false, key: "Tab" }, focusin]).pointer).toBe(true);
  });
});
