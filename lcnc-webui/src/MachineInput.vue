<script setup lang="ts">
import { computed, onUnmounted, ref, useAttrs, watch, type InputHTMLAttributes } from 'vue';
import { usePermissions, useOwnerPermissions } from './permissions';
import { INPUT_DEFS, type InputType, type InputDef } from './machineControls';
import { openKeypad, keypadState, closeKeypadIf, newKeypadOwnerId, refocusKeypad } from './useNumberKeypad';
import { openTextSession, closeTextSessionIf, returnFocusTo, inputSession, dropDraft, showInputGlyph, hideInputGlyph, placeInputGlyph, type TextTarget } from './inputSession';
import { touchInput } from './touchDetect';
import { useGateExplain } from './gateExplain';
import { connected } from './lcncWs';
import { topDialog } from './modalRegistry';
import type { EntryConstraints } from './mathEval';

defineOptions({ inheritAttrs: false });

const props = defineProps<{
  gate: InputType;
  disabled?: boolean;
  /** Field name shown in the keypad header (e.g. "Diameter"). */
  label?: string;
  /** Full target context for the keypad readout ("T12 · Diameter · mm"). */
  context?: string;
  /** Whole numbers only — tool number, pocket, flutes (UI-11). `step` is
   *  NOT read as a precision hint; this is the one explicit integer flag. */
  integer?: boolean;
  /** Text fields: the owner id and opener when the PARENT runs the session
   *  (the MDI line is a code target with Send semantics); absent → this
   *  component opens a plain text session for the field. */
  sessionOwner?: string;
  sessionOpen?: () => void;
  /** Text fields: no on-screen keyboard at all. */
  noSession?: boolean;
}>();

const attrs = useAttrs();
const model = defineModel<string | number | null>();
const can = usePermissions();
const ownerCan = useOwnerPermissions();
const def = computed((): InputDef => INPUT_DEFS[props.gate]);
const isDisabled = computed(() => !can.value[def.value.gate] || props.disabled);
const isNumber = computed(() => attrs.type === 'number');
// Why it is dimmed (UX-09): input-rooted, so the reason rides the title and
// a pointerdown (gateExplain.ts) — a disabled input cannot be focused.
const { active: explainActive, reason: explainReason, explain } =
  useGateExplain({ gate: () => def.value.gate, disabled: () => isDisabled.value });
const fieldTitle = computed(() => (explainActive.value ? explainReason.value : (attrs.title as string | undefined)));

const catalogStyle = computed(() => {
  const d = def.value;
  const s: Record<string, string> = {};
  if (d.align) s.textAlign = d.align;
  if (d.width) s.width = d.width;
  if (d.mono) s.fontVariantNumeric = 'tabular-nums';
  return Object.keys(s).length ? s : undefined;
});

const keypadDisplayValue = computed(() =>
  attrs.value !== undefined ? (attrs.value as string | number | undefined) : model.value
);
// Text branch: ONE writer of the element's value, attrs-first like the
// number branch — the caller's `value` when it passes one, else the model.
// A `v-model="model"` next to `v-bind="attrs"` was a second writer:
// `useModel` ran local-mode for a `:value` caller (its emit reached nobody),
// vModelText's mounted hook blanked the field and every patch re-asserted
// the caller's stale `value` — the MDI line lost each typed character
// (implementation review round 4, UI-I11). The native input event writes
// the model (→ `update:modelValue` for v-model callers); a `:value` caller's
// own `onInput` is bound through the attrs beside it.
const textValue = computed(() =>
  attrs.value !== undefined ? (attrs.value as string | number) : (model.value ?? '')
);
function onNativeInput(e: Event) { typed = true; model.value = (e.target as HTMLInputElement).value; }
// The caller's `onChange` of a TEXT field, called ONCE per entry whatever
// typed it (settings package 5c): the browser fires `change` for the
// physical keyboard alone — a text set by the on-screen keys never fired it,
// so a HAL pin typed on a touchscreen was shown and never saved. Handed over
// by the browser's own change, Apply, the keyboard's close or leaving the
// field; never by a closing gate, a field that goes away or a dialog that
// opens over it (a tool change request takes the focus from half a text):
// the entry stays open there, and the next leaving hands it over.
let typed = false;
function covered(): boolean {
  const top = topDialog.value?.el(), el = textEl.value;
  return !!top && !!el && !top.contains(el);
}
function handOver() {
  if (!typed || covered()) return;
  typed = false;
  const el = textEl.value;
  const onChange = attrs.onChange as ((e: Event) => void) | undefined;
  if (el && typeof onChange === 'function') onChange({ target: el } as unknown as Event);
}
const textAttrs = computed(() => { const { onChange: _own, ...rest } = attrs; return rest; });

// Field contract handed to the keypad: min/max from the attrs (never
// clamped there — an out-of-range value is refused), integer from the prop.
function numAttr(name: string): number | undefined {
  const raw = attrs[name];
  if (raw === undefined || raw === null || raw === '') return undefined;
  const n = Number(raw);
  return Number.isFinite(n) ? n : undefined;
}
const constraints = computed<EntryConstraints | null>(() => {
  const c: EntryConstraints = {};
  const min = numAttr('min'), max = numAttr('max');
  if (min !== undefined) c.min = min;
  if (max !== undefined) c.max = max;
  if (props.integer) c.integer = true;
  return Object.keys(c).length ? c : null;
});

const inputEl = ref<HTMLInputElement | null>(null);
// A press on a number field takes no focus and starts no selection
// (operator 2026-09-29): the value is entered on the keypad, which holds the
// focus for the physical keyboard — a mouse press on the field (a second
// click, a drag to select the value by habit) moved the focus into the
// read-only field, and every digit typed after it went nowhere. The click
// still opens the keypad; Tab still reaches the field, Enter/Space open it.
function onNumberPointerDown(e: PointerEvent) {
  explain(e);
  if (e.button === 0) e.preventDefault();
}
// Owner identity for the helper session (UI-13/UI-15): closing is scoped to
// THIS field — a helper opened for another field is never touched from here.
const ownerId = props.sessionOwner ?? newKeypadOwnerId(isNumber.value ? 'input' : 'text');
const isKeypadActive = computed(() => keypadState.open && keypadState.ownerId === ownerId);

function openKeypadFromInput(e: Event) {
  if (isDisabled.value) return;
  // Already this field's session (a second tap on the same field): keep
  // the expression the operator is typing — re-opening would reset it —
  // and give the keypad its focus back if the field took it (a label tap).
  if (isKeypadActive.value && !keypadState.locked) { refocusKeypad(); return; }
  openKeypad({
    value: keypadDisplayValue.value ?? null,
    label: props.label,
    context: props.context,
    ownerId,
    constraints: constraints.value,
    // `:disabled` also sees a closed enclosing <Gate> (the fieldset), which
    // isDisabled cannot: such a field never receives a value (R213 BG-28).
    canConfirm: () => !isDisabled.value && !!inputEl.value?.isConnected && inputEl.value.offsetParent !== null
      && !inputEl.value.matches(':disabled'),
    trigger: e.currentTarget as HTMLElement,
    onConfirm: (v) => {
      model.value = v;
      // Native input/change events don't fire for keypad confirms — synthesize them
      // so both :value+@input parents and v-model+@change parents react.
      const evt = { target: { value: String(v) } } as unknown as Event;
      const onInput = attrs.onInput as ((e: Event) => void) | undefined;
      if (typeof onInput === 'function') onInput(evt);
      const onChange = attrs.onChange as ((e: Event) => void) | undefined;
      if (typeof onChange === 'function') onChange(evt);
    },
  });
}

// ── Text fields: the on-screen keyboard session (WP8) ──
const textEl = ref<HTMLInputElement | null>(null);
const sessionEnabled = computed(() => !isNumber.value && !props.noSession);
const isTextActive = computed(() => sessionEnabled.value && inputSession.kind !== null && inputSession.ownerId === ownerId);
// Touch: the OS keyboard is suppressed wherever the strip keyboard serves
// the field; otherwise the caller's inputmode (if any) passes through.
const textInputMode = computed<InputHTMLAttributes['inputmode']>(() =>
  touchInput.value && !props.noSession ? 'none' : (attrs.inputmode as InputHTMLAttributes['inputmode']));

function fireInput() {
  const el = textEl.value;
  if (!el) return;
  typed = true;
  model.value = el.value;
  const evt = { target: el } as unknown as Event;
  const onInput = attrs.onInput as ((e: Event) => void) | undefined;
  if (typeof onInput === 'function') onInput(evt);
}
function textTarget(): TextTarget {
  const el = () => textEl.value;
  return {
    insert(text) { const e = el(); if (!e) return; e.setRangeText(text, e.selectionStart ?? e.value.length, e.selectionEnd ?? e.value.length, 'end'); fireInput(); },
    backspace() { const e = el(); if (!e) return; let s = e.selectionStart ?? e.value.length; const n = e.selectionEnd ?? s; if (s === n && s > 0) s -= 1; if (s === n) return; e.setRangeText('', s, n, 'end'); fireInput(); },
    // Plain text: Enter is "done" — the value is already in the field, the
    // helper closes; never a machine action (search fields, descriptions).
    // The focus goes back through the guarded transition (UI-I10): the Done
    // key may hold focus when Enter/Space activated it.
    enter() { const el = textEl.value; if (closeTextSessionIf(ownerId, 'done')) returnFocusTo(el); },
    clear() { const e = el(); if (!e) return; e.value = ''; fireInput(); },
    moveCursor(d) { const e = el(); if (!e) return; const p = Math.max(0, Math.min(e.value.length, (e.selectionStart ?? 0) + d)); e.setSelectionRange(p, p); },
    canConfirm: () => !isDisabled.value && !!textEl.value?.isConnected && textEl.value.offsetParent !== null
      && !textEl.value.matches(':disabled'),
    // Hidden-but-mounted (tab switch) → the session locks (inputSession poll).
    isVisible: () => !!textEl.value && textEl.value.offsetParent !== null,
    focusEl: () => textEl.value,
    onClose: handOver,
  };
}
function openText() {
  if (isDisabled.value) return;
  if (props.sessionOpen) { props.sessionOpen(); return; }
  if (!sessionEnabled.value) return;
  const context = props.context ?? props.label ?? (typeof attrs.placeholder === 'string' ? attrs.placeholder : 'Text');
  openTextSession({ ownerId, kind: 'text', context, target: textTarget(), enterLabel: 'Apply' });
}
// Opening is a deliberate act: a click/tap on the field (touch or mouse) or
// the keyboard glyph — never focus (UI-15a).
function onTextClick() { if (!isTextActive.value) openText(); }

// Keyboard glyph (non-touch): shown while the field is focused, rendered
// once by FloatingOverlays.vue at the field's right edge (inputSession
// inputGlyph); it belongs to this field's focus area.
function placeGlyph() { if (textEl.value) placeInputGlyph(ownerId, textEl.value); }
function onTextFocus() {
  if (touchInput.value || isDisabled.value || props.noSession) return;
  if (!props.sessionOpen && !sessionEnabled.value) return;
  if (!textEl.value) return;
  showInputGlyph(ownerId, textEl.value, openText);
  document.addEventListener('scroll', placeGlyph, true);
  window.addEventListener('resize', placeGlyph);
}
function hideGlyph() {
  hideInputGlyph(ownerId);
  document.removeEventListener('scroll', placeGlyph, true);
  window.removeEventListener('resize', placeGlyph);
}
// The session's own leave rule (focus out of the area) lives in
// inputSession.ts for field, glyph and keys alike; the glyph just follows
// the field's focus.
function onTextFocusOut(e: FocusEvent) {
  const rel = e.relatedTarget as Element | null;
  if (!rel || !rel.closest?.(`[data-input-area="${CSS.escape(ownerId)}"]`)) {
    hideGlyph();
    if (!isTextActive.value) handOver();
  }
}

// The gate closing mid-entry (disarm, machine state change) ends the
// field's context through the same owner path as unmount: the open session
// — the value can no longer be delivered to this field, so the helper must
// not stay up promising it — AND the field's filed draft. NOT an end: the
// busy latch after any fire() (DEFAULT_COOLDOWN_MS) closes every busy gate
// for 200 ms and re-opens it — the draft parked on this field while a
// sibling's value was confirmed survives that (review round 2, UI-I05 B).
// Read from the OWNER permissions (the gates without the latch term), not
// from the displayed reason: "settling" outranks a backend reason, so a
// real revocation inside the latch was invisible there (round 3).
const ownerEnded = computed(() => !!props.disabled || !ownerCan.value[def.value.gate]);
watch(ownerEnded, (ended) => {
  if (!ended) return;
  typed = false;
  closeKeypadIf(ownerId, 'field disabled while the keypad was open');
  closeTextSessionIf(ownerId, 'field disabled while the keyboard was open');
});
watch(connected, (c) => { if (!c) { typed = false; closeKeypadIf(ownerId, 'connection lost'); closeTextSessionIf(ownerId, 'connection lost'); dropDraft(ownerId); } });
onUnmounted(() => {
  typed = false;
  closeKeypadIf(ownerId);
  closeTextSessionIf(ownerId);
  dropDraft(ownerId);
  hideGlyph();
});

// ── Field contract (UX-13) ──
// Every catalog input is a TECHNICAL field (G-code, HAL pins, file and tool
// names, search terms): no autofill, no autocorrect/autocapitalize, no
// spellcheck, a stable `name` (the catalog key) and an accessible name from
// the `label` prop — which used to reach only the helper's heading, never
// the DOM. The defaults sit BEFORE `v-bind="attrs"` in the templates, so a
// caller's own attribute wins. A password manager reading the MDI line as
// a login field was the operator's report; `autocomplete="off"` is no
// guarantee against every manager — the acceptance is in the browser.

// Both branches render a single <input> root (a parent's `$el` and its
// scoped CSS reach it); the accessor is the explicit API for parents that
// drive a session on the field (App's MDI line).
defineExpose({ inputElement: () => textEl.value ?? inputEl.value });
</script>

<template>
  <!-- Number inputs: read-only display field that opens the keypad on click/Enter/Space. -->
  <input
    v-if="isNumber"
    ref="inputEl"
    autocomplete="off"
    :name="gate"
    :aria-label="label"
    v-bind="attrs"
    :data-control="gate"
    type="text"
    :style="catalogStyle"
    :value="keypadDisplayValue"
    :disabled="isDisabled"
    readonly
    inputmode="none"
    lang="en"
    class="inputField"
    :class="{ 'keypad-active': isKeypadActive, compact: def.density === 'compact' }"
    :data-input-area="ownerId"
    :title="fieldTitle"
    @pointerdown="onNumberPointerDown"
    @click="openKeypadFromInput"
    @keydown.enter.prevent="openKeypadFromInput"
    @keydown.space.prevent="openKeypadFromInput"
  >
  <!-- Text-like inputs: standard editable field + the on-screen keyboard
       session (tap / glyph opens it; the physical keyboard keeps working). -->
  <input
    v-else
    ref="textEl"
    autocomplete="off"
    autocorrect="off"
    autocapitalize="off"
    spellcheck="false"
    :name="gate"
    :aria-label="label"
    v-bind="textAttrs"
    :data-control="gate"
    :style="catalogStyle"
    :value="textValue"
    :disabled="isDisabled"
    :inputmode="textInputMode"
    lang="en"
    class="inputField"
    :class="{ 'keypad-active': isTextActive, compact: def.density === 'compact' }"
    :data-input-area="ownerId"
    :title="fieldTitle"
    @pointerdown="explain"
    @input="onNativeInput"
    @change="handOver"
    @click="onTextClick"
    @focus="onTextFocus"
    @focusout="onTextFocusOut"
  >
</template>
