// ONE explanation path for a dimmed control (UX-09). MachineBtn had it
// (U-06 / R-05: a disabled <button> swallows pointer events, so the reason
// lived in a denial the button could not send — a wrapper carried the title,
// a tap and Enter/Space put it in the message center); the input, select,
// slider, toggle and radio controls only set `disabled` and stayed mute.
// The rule is the same for every control: the reason is the caller's own
// (while IT disables the control), the gate's from the reason map, or —
// for a control a closed inner <Gate> disables although its own gate is
// open — that Gate's (GATE_SCOPE_KEY). It is offered to every client, the
// disarmed one too: since button gates package C there is no outer armed
// fieldset that dims everything — a dimmed control is a real lock, and
// "Not armed — press Arm" is its reason (BG-16). `explain()` tells it AT the control — the transient hint
// (btnHint.ts), placed inside the window, closed by the next touch — and
// nowhere else: the message log is reserved for machine information (design
// wave D1, UI-K18: what a touch triggers answers where the finger is;
// operator decisions 2026-09-23 and 2026-09-24). `onKeydown` makes Enter/Space say it and stops Space from reaching the
// shortcut map (Cycle Start), `label` names the affordance for a screen
// reader. Label-rooted controls carry the affordance on their root; an
// input-rooted control cannot wrap (its class selectors would move off the
// input) and cannot be focused while disabled — it explains on pointerdown,
// which Chromium ≥ 116 and Firefox ≥ 105 deliver to disabled controls.
import { computed, inject, type ComputedRef, type InjectionKey } from "vue";
import { showBtnHint } from "./btnHint";
import { usePermissionReasons, explainKeydown, type Permissions } from "./permissions";

/** The REASON of the nearest enclosing <Gate> that is CLOSED, or null —
 *  provided by Gate.vue, which resolves it for both of its forms (a
 *  permission class, a client condition with its own reason — M8): a
 *  fieldset disables its form controls without telling them, so a control
 *  inside one asks here for the reason. A closed Gate always provides one
 *  (GATE_CLOSED_REASON when it has none of its own): null means open. */
export const GATE_SCOPE_KEY = Symbol("gateScope") as InjectionKey<ComputedRef<string | null>>;

/** What a closed Gate says when neither its class nor its condition names a
 *  reason — closed stays closed (Codex R622 Q-M8-4: never `null`). */
export const GATE_CLOSED_REASON = "Not available now";

/** The scope a Gate provides (Gate.vue, BOTH forms — a class or a client
 *  condition with its reason): the OUTER closed scope wins; an open Gate
 *  provides none (null); a closed one its own reason, or GATE_CLOSED_REASON
 *  when it has none — never null, so a closed Gate never reads as open. */
export function gateScope(parent: string | null, allow: boolean, reason: string | null | undefined): string | null {
  if (parent != null) return parent;
  if (allow) return null;
  return reason || GATE_CLOSED_REASON;
}

/** A control's reason: its own (the caller's, else its gate's), else the
 *  enclosing closed Gate's scope — ONE rule for both Gate forms. */
export function controlReason(own: string | undefined, scope: string | null): string | undefined {
  return own || (scope ?? undefined);
}

export interface GateExplain {
  /** The text, whenever there is one (caller's reason, else the gate's). */
  reason: ComputedRef<string | undefined>;
  /** Disabled (by itself or a closed enclosing Gate) + a reason: the
   *  affordance is offered. */
  active: ComputedRef<boolean>;
  /** "Why is this unavailable? …" — the accessible name of the affordance. */
  label: ComputedRef<string | undefined>;
  /** Tell the reason at `at` (the event's control, or an element). */
  explain(at?: Event | HTMLElement | null): void;
  onKeydown(e: KeyboardEvent): void;
}

function anchorOf(at?: Event | HTMLElement | null): HTMLElement | null {
  if (at instanceof HTMLElement) return at;
  const t = at?.currentTarget ?? at?.target ?? null;
  return t instanceof HTMLElement ? t : null;
}

/** The one way a reason is told (also for controls a composable cannot
 *  reach, e.g. a v-for of radios): only AT the control — never in the
 *  message log, which is reserved for machine information (operator, D1
 *  live look 2026-09-24). Disarmed too (BG-16). */
export function explainAt(at: Event | HTMLElement | null | undefined, reason: string | undefined): void {
  if (!reason) return;
  showBtnHint(anchorOf(at), reason);
}

export function useGateExplain(opts: {
  gate: () => keyof Permissions;
  disabled: () => boolean;
  /** The caller's own reason while IT disables the control. */
  reason?: () => string | undefined;
}): GateExplain {
  const reasons = usePermissionReasons();
  const scope = inject(GATE_SCOPE_KEY, null);
  const scopeReason = () => scope?.value ?? null;
  const reason = computed(() => controlReason(opts.reason?.() ?? reasons.value[opts.gate()], scopeReason()));
  const active = computed(() => (opts.disabled() || scopeReason() != null) && !!reason.value);
  const label = computed(() => (reason.value ? `Why is this unavailable? ${reason.value}` : undefined));
  function explain(at?: Event | HTMLElement | null) { if (active.value) explainAt(at, reason.value); }
  function onKeydown(e: KeyboardEvent) { if (active.value) explainKeydown(e, () => explain(e)); }
  return { reason, active, label, explain, onKeydown };
}
