// What a press began as, its click does (status truth S3, Codex R807 MT807-02).
import "./testGlobals";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
let run = 1;
vi.mock("./ws/statusStore", () => ({ statusRun: () => run }));
import { usePressGestures } from "./pressGesture";

let says: "off" | "on" = "off";
const press = () => usePressGestures(() => says);
const down = (id: number, type = "touch") => ({ pointerId: id, pointerType: type, button: 0 }) as PointerEvent;
const click = (id: number) => ({ pointerId: id, detail: 1 }) as unknown as Event;
const key = (k = " ", repeat = false) => ({ key: k, repeat }) as KeyboardEvent;
const keyClick = { pointerId: -1, detail: 0 } as unknown as Event;
beforeEach(() => { vi.useFakeTimers(); run = 1; says = "off"; vi.stubGlobal("window", { addEventListener: () => {}, removeEventListener: () => {} }); });
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

it("an off press stays off, whatever the state says at the click", () => {
  const g = press();
  g.onPointerdown(down(4)); says = "on";
  expect(g.take(click(4))).toEqual({ action: "off", whole: true });
});
it("a gap in the status between press and click is known", () => {
  const g = press(); says = "on";
  g.onPointerdown(down(4)); run++;
  expect(g.take(click(4))).toEqual({ action: "on", whole: false });
});
it("each pointer its own; a click naming none ends the only open press", () => {
  const g = press();
  g.onPointerdown(down(1)); says = "on"; g.onPointerdown(down(2));
  expect(g.take(click(2)).action).toBe("on");
  says = "on";
  expect(g.take({ detail: 1 } as unknown as Event).action).toBe("off");
});
it("a hold fires with its own pointerdown (detail 0): still that press", () => {
  const g = press(); g.onPointerdown(down(3)); says = "on";
  expect(g.take({ pointerId: 3, detail: 0 } as unknown as Event).action).toBe("off");
});
it("a key press is one too; its repeats are none", () => {
  const g = press(); g.onKeydown(key()); says = "on"; g.onKeydown(key(" ", true)); g.onKeyup();
  expect(g.take(keyClick).action).toBe("off");
  g.onKeydown(key("Enter")); run++;
  expect(g.take(keyClick)).toEqual({ action: "on", whole: false });
});
it("a key let go without its click, and an assistive click: decided when it comes", () => {
  const g = press(); g.onKeydown(key()); g.onKeyup(); vi.advanceTimersByTime(1); says = "on";
  expect(g.take(keyClick)).toEqual({ action: "on", whole: true });
});
