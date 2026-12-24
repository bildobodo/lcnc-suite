// What a press began as, its click does (status truth S3, Codex R807 MT807-02).
import "./testGlobals";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
let run = 1, valid = true;
vi.mock("./ws/statusStore", () => ({ statusRun: () => run, statusValidNow: () => valid }));
import { pressAnchor, pressGap, usePressGestures } from "./pressGesture";

let says: "off" | "on" = "off";
let ups: ((e: KeyboardEvent) => void)[] = [];   // the window's keyup listeners
const press = () => usePressGestures(() => says);
const down = (id: number, type = "touch") => ({ pointerId: id, pointerType: type, button: 0 }) as PointerEvent;
const click = (id: number) => ({ pointerId: id, detail: 1 }) as unknown as Event;
const key = (k = " ", repeat = false, preventDefault = () => {}) => ({ key: k, code: k === " " ? "Space" : k, repeat, preventDefault }) as KeyboardEvent;
const keyClick = { pointerId: -1, detail: 0 } as unknown as Event;
beforeEach(() => { vi.useFakeTimers(); run = 1; valid = true; says = "off"; ups = [];
  vi.stubGlobal("window", { addEventListener: (t: string, f: (e: KeyboardEvent) => void) => { if (t === "keyup") ups.push(f); }, removeEventListener: (_t: string, f: unknown) => { ups = ups.filter(u => u !== f); } }); });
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
  const g = press(); g.onKeydown(key()); says = "on"; g.onKeydown(key(" ", true)); g.onKeyup(key());
  expect(g.take(keyClick).action).toBe("off");
  g.onKeydown(key("Enter")); run++;
  expect(g.take(keyClick)).toEqual({ action: "on", whole: false });
});
it("a key let go without its click, and an assistive click: decided when it comes", () => {
  const g = press(); g.onKeydown(key()); g.onKeyup(key()); vi.advanceTimersByTime(1); says = "on";
  expect(g.take(keyClick)).toEqual({ action: "on", whole: true });
});
// Codex R808 MT-I288
it("only its own keyup ends a key's press; two keys keep two", () => {
  const g = press(); g.onKeydown(key()); says = "on";
  g.onKeydown(key("Shift")); g.onKeyup(key("Shift")); vi.advanceTimersByTime(1);
  g.onKeydown(key("Enter"));
  expect(g.take(keyClick).action, "the Enter's own").toBe("on");
  g.onKeyup(key("Enter")); vi.advanceTimersByTime(1);
  g.onKeyup(key());
  expect(g.take(keyClick).action, "the Space's own").toBe("off");
});
it("a held Enter repeats nothing", () => {
  const g = press(), no = vi.fn();
  g.onKeydown(key("Enter", false, no)); g.onKeydown(key("Enter", true, no)); g.onKeydown(key(" ", true, no));
  expect(no).toHaveBeenCalledTimes(1);
});
it("a Space that went down elsewhere may stop, never act", () => {
  const g = press(); says = "on"; g.onKeydown(key(" ", true)); g.onKeyup(key());
  expect(g.take(keyClick).whole).toBe(false);
});
it("an assistive click under a held Space is its own", () => {
  const g = press(); g.onKeydown(key()); says = "on";
  expect(g.take(keyClick)).toEqual({ action: "on", whole: true });
});
it("the reason: a gap since the press, or one that goes on", () => {
  expect(pressGap(true)).toBeNull();
  expect(pressGap(false)).toBe("Status interrupted — press again");
  valid = false;
  expect(pressGap(true)).toBe("Status not current — wait");
});
it("the hint stands at the button, not at the icon the press hit", () => {
  const button = {}, icon = { closest: (s: string) => (s === "button" ? button : null) };
  expect(pressAnchor({ currentTarget: null, target: icon } as unknown as Event)).toBe(button);
});
it("let go after the focus left: that press is over, a foreign Space finds nothing of it (Fable L1)", () => {
  const g = press(); says = "on"; g.onKeydown(key());
  for (const up of [...ups]) up(key("Shift"));
  expect(ups).toHaveLength(1);
  for (const up of [...ups]) up(key());
  vi.advanceTimersByTime(1);
  expect(ups).toHaveLength(0);
  g.onKeyup(key());
  expect(g.take(keyClick).whole).toBe(false);
});
