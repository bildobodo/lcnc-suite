// The focus ring only after a keyboard NAVIGATION (machine day 2026-12-05,
// M3). Chromium starts matching :focus-visible on a control focused by a
// tap as soon as ANY key is pressed — the operator tapped a tab, pressed a
// key for a shortcut, and a blue ring appeared on the tab. The ring now
// follows the input that last moved focus: a real pointer press sets
// `html.pointer-focus` (style.css takes the ring off buttons, tabs, choices,
// selects and the "?"), a navigation key — the keys that MOVE focus — clears
// it. Any other key (Space, Enter, a shortcut letter) leaves it as it is.
// Fields keep their ring in every case: it shows where typing goes.
// Only trusted input decides (a script's synthetic press changes nothing).

export const NAV_KEYS: ReadonlySet<string> = new Set([
  "Tab", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End", "PageUp", "PageDown",
]);
export const POINTER_FOCUS_CLASS = "pointer-focus";

/** What the class should be after this event: true = set, false = cleared,
 *  null = unchanged. Pure, for the unit test. */
export function modalityAfter(ev: { type: string; isTrusted: boolean; key?: string }): boolean | null {
  if (!ev.isTrusted) return null;
  if (ev.type === "pointerdown") return true;
  if (ev.type === "keydown" && ev.key !== undefined && NAV_KEYS.has(ev.key)) return false;
  return null;
}

let installed = false;
export function initFocusModality(doc: Document = document): void {
  if (installed) return;
  installed = true;
  const apply = (e: Event) => {
    const v = modalityAfter(e as Event & { key?: string });
    if (v !== null) doc.documentElement.classList.toggle(POINTER_FOCUS_CLASS, v);
  };
  doc.addEventListener("pointerdown", apply, true);
  doc.addEventListener("keydown", apply, true);
}
