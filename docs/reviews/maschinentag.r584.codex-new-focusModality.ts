// The focus ring only when the keyboard MOVED focus (machine day 2026-12-05,
// M3). Chromium starts matching :focus-visible on a control focused by a
// tap as soon as ANY key is pressed — the operator tapped a tab, pressed a
// key for a shortcut, and a blue ring appeared on the tab. The ring now
// follows the input that last moved focus: a real pointer press sets
// `html.pointer-focus` (style.css takes the ring off buttons, tabs, choices,
// selects and the "?"); it is cleared only by a FOCUS MOVE that a navigation
// key caused — the key marks itself pending, the `focusin` it causes clears
// the class, its keyup or a press drops the mark. A navigation key that
// moves no focus — the arrows and Page keys are also the jog keys — keeps
// the ring off (Fable on R583: tap a strip button, jog with ArrowRight).
// Fields keep their ring in every case: it shows where typing goes.
// Only trusted input decides (a script's synthetic press changes nothing).

export const NAV_KEYS: ReadonlySet<string> = new Set([
  "Tab", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End", "PageUp", "PageDown",
]);
export const POINTER_FOCUS_CLASS = "pointer-focus";

export interface Modality { pointer: boolean; pending: boolean }
export interface ModalityEvent { type: string; isTrusted: boolean; key?: string }

/** The state after one event. Pure, for the unit test. `pointer`: the class
 *  is set; `pending`: a navigation key is down and has not moved focus yet. */
export function modalityStep(s: Modality, ev: ModalityEvent): Modality {
  if (ev.type === "focusin") return s.pending ? { pointer: false, pending: s.pending } : s;
  if (!ev.isTrusted) return s;
  if (ev.type === "pointerdown") return { pointer: true, pending: false };
  if (ev.type === "keydown" && ev.key !== undefined && NAV_KEYS.has(ev.key)) return { ...s, pending: true };
  if (ev.type === "keyup") return { ...s, pending: false };
  return s;
}

let installed = false;
export function initFocusModality(doc: Document = document): void {
  if (installed) return;
  installed = true;
  let s: Modality = { pointer: false, pending: false };
  const apply = (e: Event) => {
    const next = modalityStep(s, e as Event & { key?: string });
    if (next.pointer !== s.pointer) doc.documentElement.classList.toggle(POINTER_FOCUS_CLASS, next.pointer);
    s = next;
  };
  for (const t of ["pointerdown", "keydown", "keyup", "focusin"]) doc.addEventListener(t, apply, true);
}
