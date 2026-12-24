// The direction of a two-way key over its press (status truth S3, Codex R807
// MT807-02). Power, and Pause / Resume, are ONE key that says its next action;
// the state may change between the press and its click. What the press BEGAN as
// is what its click may do: a press that began as "off" or "pause" never
// becomes "on" or "resume", and "on" / "resume" acts only when the status had
// no gap since the press (`statusRun`) and still says so.
//
// Kept per pointer (Codex R420 MT-I01) and for the keyboard; a click without a
// press of its own (an assistive activation) is decided when it comes.
import { statusRun } from "./ws/statusStore";

interface Gesture<A> { action: A; run: number }
export interface PressGestures<A> {
  onPointerdown: (e: PointerEvent) => void;
  onKeydown: (e: KeyboardEvent) => void;
  onKeyup: () => void;
  /** The action this click's press began as; `whole`: no status gap since. */
  take: (e: Event) => { action: A; whole: boolean };
}
const KEEP_MS = 2000;   // a press whose click never came is forgotten

export function usePressGestures<A>(decide: () => A): PressGestures<A> {
  const pointers = new Map<number, Gesture<A>>();
  let key: Gesture<A> | null = null;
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
    onKeydown(e) { if (!e.repeat && (e.key === "Enter" || e.key === " ")) key = now(); },
    onKeyup() { const g = key; setTimeout(() => { if (key === g) key = null; }, 0); },   // after the click a Space gives
    take(e) {
      const pid = (e as PointerEvent).pointerId;
      let g: Gesture<A> | null | undefined;
      if ((e as MouseEvent).detail === 0 && !(typeof pid === "number" && pointers.has(pid))) { g = key; key = null; }
      else {
        // a click that names no pointer: only one open press can be its
        const id = typeof pid === "number" && pid >= 0 ? pid : pointers.size === 1 ? [...pointers.keys()][0]! : undefined;
        if (id !== undefined) { g = pointers.get(id); pointers.delete(id); }
      }
      return g ? { action: g.action, whole: g.run === statusRun() } : { action: decide(), whole: true };
    },
  };
}
