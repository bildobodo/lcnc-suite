// A jog hangs on the position the operator SEES (status truth, plan v5 S4a;
// Codex R805 P4/P5, R806 MT806-02, R807 MT807-05): before every start, every
// change and every renewal the moved axes' DRAWN digits are compared with the
// adopted status — a frozen display ends the jog, whatever the page's other
// parts do.
//
// The places that draw it name themselves: `data-pos-axis` = the axis' index
// in the joint-ordered status arrays (`useAxes`, the jog commands' `axis`),
// `data-pos-place` = how it writes the number; `data-pos-name` = the element
// that says which axis it is, in the same place. One place readable as a whole
// (value and name inside every scroller, the window, and not under the pinned
// Safety section) is enough — and no place on screen may contradict: two
// numbers of which one is wrong are no position, and a name that says another
// axis than the index is now makes its number wrong. "On screen" is what the
// operator sees: a finger zoom leaves a part of the page (`visualViewport`),
// and content wider than its box is cut (Codex R808 MT-I291).
//
// Equal digits are evidence as long as statuses come: an axis that stands. A
// display that froze at a standstill is noticed at the renewal after the first
// adopted change of the DIGITS (which may be many frames of a slow axis); a
// jog STEP is checked at its start only — it runs its distance.
// Known limit: joint jogging before homing under non-identity kinematics — the
// shown work position does not follow the joints, so its digits prove nothing
// there; the age of the status and the lease still hold.
import { fmtAxisValue, fmtCoord } from "./format";
import { viewerInit } from "./ws/bulkData";
import { status, statusValidNow } from "./ws/statusStore";

/** How old the adopted status may be under a jog (ms) — provisional: to be
 *  measured on the machine PC and with a tablet (plan v5, the measuring basis). */
export const JOG_MAX_AGE_MS = 1000;
export const JOG_NOT_CURRENT = "Position display not current — press again";
export const JOG_NOT_SHOWN = "Position not shown — show the DRO, press again";

const WRITES: Record<string, (v: number, letter: string) => string> = { field: fmtAxisValue, card: fmtCoord };

interface Box { left: number; top: number; right: number; bottom: number }
const EDGE = 1;   // px: rounding of a scrolled layout
const inside = (r: Box, b: Box) => r.left >= b.left - EDGE && r.right <= b.right + EDGE && r.top >= b.top - EDGE && r.bottom <= b.bottom + EDGE;
const meets = (r: Box, b: Box) => r.left < b.right - EDGE && r.right > b.left + EDGE && r.top < b.bottom - EDGE && r.bottom > b.top + EDGE;

/** The element with what it draws past its own box: words wider than their
 *  column still stand on the page, unless something cuts them. */
function drawnBox(el: HTMLElement): Box {
  const e = el.getBoundingClientRect();
  if (el instanceof HTMLInputElement) return e;
  const range = document.createRange();
  range.selectNodeContents(el);
  const c = range.getBoundingClientRect();
  return { left: Math.min(e.left, c.left), top: e.top, right: Math.max(e.right, c.right), bottom: e.bottom };
}

/** What of this element is on screen: all of it, a part, nothing. */
function onScreen(el: HTMLElement): "whole" | "part" | "none" {
  if (el.getClientRects().length === 0) return "none";   // it or a parent is not rendered
  if (el.checkVisibility && !el.checkVisibility({ visibilityProperty: true, opacityProperty: true })) return "none";
  const r = drawnBox(el);
  let whole = !(el instanceof HTMLInputElement) || el.scrollWidth <= el.clientWidth + EDGE;
  const within = (b: Box) => { if (!inside(r, b)) whole = false; return meets(r, b); };
  if (!within({ left: 0, top: 0, right: window.innerWidth, bottom: window.innerHeight })) return "none";
  const v = window.visualViewport;
  if (v && !within({ left: v.offsetLeft, top: v.offsetTop, right: v.offsetLeft + v.width, bottom: v.offsetTop + v.height })) return "none";
  for (let p: HTMLElement | null = el; p; p = p.parentElement) {
    const s = getComputedStyle(p);
    if ((s.overflowX !== "visible" || s.overflowY !== "visible") && !within(p.getBoundingClientRect())) return "none";
    if (s.position === "fixed") break;                    // no scroller above it moves or cuts it
  }
  const pinned = document.querySelector<HTMLElement>(".safetyStrip");
  if (pinned && !pinned.contains(el)) {
    const b = pinned.getBoundingClientRect();
    if (inside(r, b)) return "none";
    if (meets(r, b)) whole = false;
  }
  return whole ? "whole" : "part";
}

function drawn(axis: number, value: unknown): "right" | "wrong" | "unreadable" {
  let readable = false;
  const letter = viewerInit.value?.axes?.[axis];
  for (const el of document.querySelectorAll<HTMLElement>(`[data-pos-axis="${axis}"]`)) {
    const seen = onScreen(el);
    if (seen === "none") continue;
    const place = el.dataset.posPlace ?? "";
    const write = WRITES[place];
    const text = (el instanceof HTMLInputElement ? el.value : el.textContent ?? "").trim();
    if (!write || typeof value !== "number" || !Number.isFinite(value) || text !== write(value, el.dataset.posLetter ?? "")) return "wrong";
    for (const n of document.querySelectorAll<HTMLElement>(`[data-pos-name="${place}:${axis}"]`)) {
      const named = onScreen(n);
      if (named === "none") continue;
      if (!letter || (n.textContent ?? "").trim() !== letter) return "wrong";
      if (named === "whole" && seen === "whole") readable = true;
    }
  }
  return readable ? "right" : "unreadable";
}

/** Why these axes may not move by a jog now; null: the position of every one
 *  is on screen and current. */
export function jogEvidence(axes: readonly number[]): string | null {
  if (!statusValidNow(JOG_MAX_AGE_MS)) return JOG_NOT_CURRENT;
  const pos: unknown = status.value?.data?.work_pos;
  for (const a of axes) {
    const at = drawn(a, Array.isArray(pos) ? pos[a] : undefined);
    if (at !== "right") return at === "unreadable" ? JOG_NOT_SHOWN : JOG_NOT_CURRENT;
  }
  return null;
}
