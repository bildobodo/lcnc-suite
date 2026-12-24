// The direction of a two-way key over its press (status truth S3, Codex R807
// MT807-02). Power, and Pause / Resume, are ONE key that says its next action;
// the state may change between the press and its click. What the press BEGAN as
// is what its click may do: a press that began as "off" or "pause" never
// becomes "on" or "resume", and "on" / "resume" acts only when the status had
// no gap since the press (`statusRun`) and still says so.
//
// Kept per pointer (Codex R420 MT-I01) and per KEY (Codex R808 MT-I288): only
// a key's own keyup ends its press — a Shift let go meanwhile does not — and a
// held Enter's repeats click nothing. A click without a press of its own (an
// assistive activation) is decided when it comes.
import { PRESS_OVER_GAP, STATUS_NOT_CURRENT } from "./statusText";
import { statusRun, statusValidNow } from "./ws/statusStore";

interface Gesture<A> { action: A; run: number }
export interface PressGestures<A> {
  onPointerdown: (e: PointerEvent) => void;
  onKeydown: (e: KeyboardEvent) => void;
  onKeyup: (e: KeyboardEvent) => void;
  /** The action this click's press began as; `whole`: no status gap since. */
  take: (e: Event) => { action: A; whole: boolean };
}
const KEEP_MS = 2000;   // a press whose click never came is forgotten
const keyId = (e: KeyboardEvent) => e.code || e.key;
const activates = (e: KeyboardEvent) => e.key === "Enter" || e.key === " ";

/** Why a press that began as the ACTING side ("reset", "on", "resume") may not
 *  act at its click: a gap in the status since the press, or one that goes on;
 *  null: the status is whole. */
export function pressGap(whole: boolean): string | null {
  return !whole ? PRESS_OVER_GAP : statusValidNow() ? null : STATUS_NOT_CURRENT;
}
/** The button of a press, for its hint: a hold fires with its pointerdown,
 *  whose target may be the icon inside (Fable N1). */
export function pressAnchor(e: Event): unknown {
  const t = (e.currentTarget ?? e.target) as Element | null;
  return t?.closest?.("button") ?? t;
}

export function usePressGestures<A>(decide: () => A): PressGestures<A> {
  const pointers = new Map<number, Gesture<A>>();
  const keys = new Map<string, Gesture<A>>();
  // the key whose click comes now: an Enter clicks at its keydown, a Space at
  // its keyup — any other click of no pointer is nobody's
  let clicking: string | null = null;
  const now = (): Gesture<A> => ({ action: decide(), run: statusRun() });
  return {
    onPointerdown(e) {
      if (e.pointerType === "mouse" && e.button !== 0) return;
      const g = now(), pid = e.pointerId;
      pointers.set(pid, g);
      const end = (u: PointerEvent) => {
        if (u.pointerId !== pid) return;
        window.removeEventListener("pointerup", end, true);
        window.removeEventListener("pointercancel", end, true);
        setTimeout(() => { if (pointers.get(pid) === g) pointers.delete(pid); }, KEEP_MS);
      };
      window.addEventListener("pointerup", end, true);
      window.addEventListener("pointercancel", end, true);
    },
    onKeydown(e) {
      if (!activates(e)) return;
      if (e.repeat) { if (e.key === "Enter") e.preventDefault(); return; }
      const id = keyId(e), g = now();
      keys.set(id, g);
      if (e.key === "Enter") clicking = id;
      // let go anywhere: the focus may have left the button meanwhile (Fable L1)
      const up = (u: KeyboardEvent) => {
        if (keyId(u) !== id) return;
        window.removeEventListener("keyup", up, true);
        setTimeout(() => { if (keys.get(id) === g) keys.delete(id); }, 0);   // after the click a Space gives
      };
      window.addEventListener("keyup", up, true);
    },
    onKeyup(e) {
      if (!activates(e)) return;
      const id = keyId(e);
      // a Space that went down somewhere else began nothing here: it may stop,
      // never act
      const g = keys.get(id) ?? { action: decide(), run: NaN };
      keys.set(id, g);
      if (e.key === " ") clicking = id;
      setTimeout(() => {                        // after the click a Space gives
        if (keys.get(id) === g) keys.delete(id);
        if (clicking === id) clicking = null;
      }, 0);
    },
    take(e) {
      const pid = (e as PointerEvent).pointerId;
      let g: Gesture<A> | null | undefined;
      if ((e as MouseEvent).detail === 0 && !(typeof pid === "number" && pointers.has(pid))) {
        if (clicking !== null) { g = keys.get(clicking); keys.delete(clicking); }
      }
      else {
        // a click that names no pointer: only one open press can be its
        const id = typeof pid === "number" && pid >= 0 ? pid : pointers.size === 1 ? [...pointers.keys()][0]! : undefined;
        if (id !== undefined) { g = pointers.get(id); pointers.delete(id); }
      }
      return g ? { action: g.action, whole: g.run === statusRun() } : { action: decide(), whole: true };
    },
  };
}
