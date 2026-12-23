<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { usePermissions } from './permissions';
import { INPUT_DEFS, type InputType } from './machineControls';
import { GATE_SCOPE_KEY, useGateExplain } from './gateExplain';
import { onShown, shownNow, type ShownForms } from './confirmedSaves';
import { absoluteValue, axisOf, gridFrom, RANGE_KEYS, rangeKeyValue, relativeSteps, type SliderAxis } from './sliderGesture';

defineOptions({ inheritAttrs: false });

const props = defineProps<{
  gate: InputType;
  disabled?: boolean;
  min?: number;
  max?: number;
  step?: number;
  /** The touch gesture (speeds plan v5 S1): `absolute` (default) sets the value
   *  at the finger and follows it from the first pixel; `relative` (the rate
   *  rows) counts whole steps from the shown value — a tap never jumps. */
  drag?: 'absolute' | 'relative';
  /** The model follows a touch drag WHILE it moves (the scrub timeline: its
   *  manual move pauses playback and poses the model). Every other slider holds
   *  the draft until the release — a cancelled gesture commits nothing. */
  live?: boolean;
  /** The value is HELD for the whole interaction — touch, mouse, pen and
   *  keyboard alike — and handed over ONCE at its end (`commit`), never
   *  through the model (Codex R728 MT-I183–I185, the rate rows). Every
   *  pointer runs the slider's own gesture (R735: the browser's slider sees
   *  no press); a gate loss, a focus loss or `cancel()` (the row's ± and
   *  reset) ends it for good — nothing it does afterwards is handed over. */
  held?: boolean;
}>();
/** `draft`: the value while an interaction runs, null at its end — an owner
 *  that shows the value elsewhere (a rate row's head) follows the draft.
 *  `commit`: a held slider's one hand-over at the end of an interaction. */
const emit = defineEmits<{ draft: [value: number | null]; commit: [value: number] }>();

const model = defineModel<number>();
const can = usePermissions();
const def = computed(() => INPUT_DEFS[props.gate]);
const isDisabled = computed(() => !can.value[def.value.gate] || props.disabled);
// The touch gesture's own gate: the control's, and a closed enclosing <Gate>
// (its fieldset disables the input; a gesture already under way must end
// there too — the overrides sit in <Gate gate="override">).
const gateScope = inject(GATE_SCOPE_KEY, null);
const gestureBlocked = computed(() => isDisabled.value || gateScope?.value != null);
// Input-rooted: the reason on hover and on pointerdown (UX-09, gateExplain.ts).
const { active: explainActive, reason: explainReason, explain } =
  useGateExplain({ gate: () => def.value.gate, disabled: () => isDisabled.value });
// The value is a BOUND prop, never v-model: v-model writes the element's
// value before the render patches min/max/step, and a range input clamps it
// to the OLD range — a value past the old max that arrives with a longer
// range (the scrub bar's first finding jump builds the entry move) showed
// its thumb at the old end. Vue patches `value` after every other prop.
function onInput(e: Event) {
  const v = Number((e.target as HTMLInputElement).value);
  if (!props.held) { model.value = v; return; }
  // Held: every POINTER runs the slider's own gesture, so a native `input` is
  // a step from assistive technology. One under a lock or during a gesture
  // takes nothing — the thumb goes back to what is shown.
  if (gestureBlocked.value || g) { resync(); return; }
  setDraft(v);
}

// ── A held slider (the rate rows, Codex R728–R734) ──────────────────────
// Every pointer — touch, mouse and pen — runs the slider's OWN gesture
// (below): the browser's slider never sees a press (a mouse's or a pen's
// `pointerdown` is default-prevented: no `mousedown`, no native drag, no
// native `input` / `change` — spike 2026-12-20, Chromium 148 and Firefox
// 160). The native path for the mouse cost four rounds (R731–R734): the
// browser's `input` / `change` name no pointer, fire at a focus change
// mid-drag (MT-I190), and a release lost on another page left a record that
// blocked the other device (MT-I193). The own gesture knows its pointer:
// ONE pointer leads — the first press — and hands over its own value at its
// own release; a later pointer is ignored until it lets go; a focus loss
// (the input's or the window's `blur`), a cancel, a lost capture or a lock
// ends it as a cancel; a press of the same pointer again, or a move of the
// leading mouse or pen with its button up (its release was lost), ends the
// old one first. A RANGE KEY steps the slider itself
// (`rangeKeyValue`, the native key's own step) and hands over at once — not
// while a pointer holds the slider.
function setDraft(v: number | null) {
  if (draft.value === v) return;
  draft.value = v;
  emit('draft', v);
}

/** The element back to what the slider shows (a draft just dropped with no
 *  re-render to follow, a refused native move). */
function resync() {
  const e = el.value;
  const v = shown.value;
  if (e && v != null) e.value = String(v);
}

/** Ends the interaction under way for good, as a cancel: nothing it does
 *  afterwards is handed over; the draft is dropped. */
function kill() {
  finish(false);
  setDraft(null);
  resync();
}

function onNativeChange() {
  if (!props.held) return;
  const e = el.value;
  if (!e) return;
  if (g) { resync(); return; }
  // No pointer: a step from assistive technology — the keys step the slider
  // themselves.
  const v = Number(e.value);
  setDraft(null);
  if (gestureBlocked.value) { resync(); return; }
  if (v !== model.value) emit('commit', v);
  else resync();
}

function onKeyDown(e: KeyboardEvent) {
  if (!props.held) return;
  if (g && !el.value?.hasPointerCapture(g.id)) finish(false);   // a stale gesture (Fable R728 F2)
  // While a POINTER holds the slider a range key steps nothing (Codex R729
  // MT-I185 rest): the pointer owns the interaction until its release. Tab
  // and Escape (E-Stop) pass.
  if (g) {
    if (RANGE_KEYS.has(e.key)) e.preventDefault();
    return;
  }
  if (e.altKey || e.ctrlKey || e.metaKey) return;   // the browser's, not a step
  const from = model.value;
  if (from == null) return;
  const v = rangeKeyValue(e.key, from, lo(), hi(), st(), axis);
  if (v == null) return;
  e.preventDefault();
  if (gestureBlocked.value) return;
  if (v !== model.value) emit('commit', v);
  else resync();
}

defineExpose({
  /** End the interaction under way for good (a rate row's ± and reset —
   *  Codex R728 MT-I185): nothing it does afterwards is handed over. */
  cancel: kill,
});

// ── The touch gesture (speeds plan v5 S1) ────────────────────────────────
// A native range freezes a touch drag for ~15 px (headless Chromium 148;
// ~32 px on the machine's touchscreen), then jumps several steps at once
// (S1.0 spike). For a TOUCH pointer the slider runs the gesture itself: a
// non-passive touchstart cancel keeps the UA's slider out of it (candidate 2
// of the spike: no UA value change, no UA input/change). On a HELD slider a
// mouse and a pen run it too (their `pointerdown` default-prevented, the
// focus set by hand — the press no longer focuses); every other slider keeps
// the native input for them — no dead zone there.
const el = ref<HTMLInputElement | null>(null);
const draft = ref<number | null>(null);
const shown = computed(() => draft.value ?? model.value);
const lo = () => props.min ?? 0;
const hi = () => props.max ?? 100;
const st = () => props.step ?? 1;

// Measured from the ResizeObserver, after the layout — never read in a
// pointer handler (CLAUDE.md, the layout-read lesson). `travel` is the thumb
// centre's run in CLIENT pixels (the inline size less one thumb, times the
// CSS zoom: pointer coordinates are zoomed, the observer's box is not).
let travel = 0;
let axis: SliderAxis = { axis: 'x', sign: 1 };
let thumb = 16;
let zoom = 1;
let padStart = 0;   // the padding before the min end, along the axis (CSS px)
let ro: ResizeObserver | null = null;

function measure(inline: number) {
  const e = el.value;
  if (!e) return;
  const cs = getComputedStyle(e);
  axis = axisOf(cs.writingMode, cs.direction);
  thumb = parseFloat(cs.getPropertyValue('--range-thumb')) || 16;
  zoom = (e as HTMLElement & { currentCSSZoom?: number }).currentCSSZoom ?? 1;
  const pad = (side: string) => parseFloat(cs.getPropertyValue(`padding-${side}`)) || 0;
  padStart = axis.axis === 'x' ? (axis.sign > 0 ? pad('left') : pad('right'))
                               : (axis.sign > 0 ? pad('top') : pad('bottom'));
  travel = Math.max(0, (inline - thumb) * zoom);
}

/** `shown`: what the settings forms showed at the press — a value handed over
 *  at the release was dragged from it (Codex R783 MT-I262). */
interface Gesture { id: number; at: number; v0: number; v: number; shown: ShownForms | null }
let g: Gesture | null = null;

function coord(e: PointerEvent): number {
  return axis.axis === 'x' ? e.clientX : e.clientY;
}

/** The value at the finger for `absolute`: the position along the axis from
 *  the min end's thumb centre. The element's place is read at the press — the
 *  press changed nothing in the DOM yet, so this read forces no layout. */
function valueAt(e: PointerEvent): number {
  const r = el.value!.getBoundingClientRect();
  const half = (thumb / 2 + padStart) * zoom;
  const p = coord(e);
  const start = axis.axis === 'x' ? (axis.sign > 0 ? r.left + half : r.right - half)
                                  : (axis.sign > 0 ? r.top + half : r.bottom - half);
  const frac = travel > 0 ? ((p - start) * axis.sign) / travel : 0;
  return absoluteValue(frac, lo(), hi(), st());
}

function apply(v: number) {
  if (!g || v === g.v) return;
  g.v = v;
  if (props.live) {
    const e = el.value!;
    e.value = String(v);
    // The owner's `@input` (the scrub bar's pause) and our model write.
    e.dispatchEvent(new Event('input', { bubbles: true }));
  } else {
    draft.value = v;
    emit('draft', v);
  }
}

/** The window's `blur` while a gesture runs: the release may come on
 *  another page — never seen here (Codex R734 MT-I193). */
let blurListening = false;
function blurSync() {
  const want = g != null;
  if (want === blurListening) return;
  blurListening = want;
  if (want) window.addEventListener('blur', onBlur);
  else window.removeEventListener('blur', onBlur);
}

/** The focus leaves during a gesture (the input's or the window's `blur`):
 *  it ends as a cancel — a Tab mid-drag hands nothing over (Codex R731
 *  MT-I190), nor a release on another page. */
function onBlur() {
  if (g) finish(false);
}

/** The gesture's end. `commit`: its own pointer's release — ONE change if the
 *  value differs from the start. Otherwise (a cancel, a lost capture, a gate
 *  loss, a focus loss): a held draft is discarded, nothing is sent, the row
 *  shows the owner's value again; a live slider ends where it is. */
function finish(commit: boolean) {
  const gg = g;
  if (!gg) return;
  g = null;
  blurSync();
  const changed = gg.v !== gg.v0 && !gestureBlocked.value;
  if (props.held) {
    setDraft(null);
    if (commit && changed) emit('commit', gg.v);
    resync();
    return;
  }
  if (!props.live) {
    if (commit && changed) onShown(gg.shown, () => { model.value = gg.v; });
    draft.value = null;
    emit('draft', null);
  }
  if (commit && changed) el.value?.dispatchEvent(new Event('change', { bubbles: true }));
}

function onPointerDown(e: PointerEvent) {
  explain(e);
  const touch = e.pointerType === 'touch';
  if (!touch && !props.held) return;   // the native input keeps the mouse and the pen
  if (gestureBlocked.value) return;    // a disabled input: the browser's slider takes nothing
  // Held: the browser's slider never sees a mouse or a pen press (no
  // `mousedown`, no native drag) — also one that does not lead.
  if (!touch) e.preventDefault();
  // The same pointer pressed again: its release was lost. A gesture whose
  // capture is gone (Fable R728 F2) does not block the next one either.
  if (g && (g.id === e.pointerId || !el.value?.hasPointerCapture(g.id))) finish(false);
  if (g) return;   // another pointer leads: this one is ignored until it lets go
  if (!touch) {
    if (e.button !== 0) return;   // the main button (a pen: its tip) only
    el.value?.focus({ preventScroll: true });
  }
  const v0 = model.value ?? lo();
  g = { id: e.pointerId, at: coord(e), v0, v: v0, shown: props.live || props.held ? null : shownNow() };
  blurSync();
  el.value?.setPointerCapture(e.pointerId);
  if ((props.drag ?? 'absolute') === 'absolute') apply(valueAt(e));
}

function onPointerMove(e: PointerEvent) {
  if (!g || e.pointerId !== g.id) return;
  // The leading mouse or pen moves with its main button up: its release was
  // lost (on another page, another window) — the gesture ends as a cancel.
  // Chromium releases the capture at such a move itself (2026-12-20, a pen
  // hovering back); this holds where a browser does not.
  if (e.pointerType !== 'touch' && (e.buttons & 1) === 0) { finish(false); return; }
  if ((props.drag ?? 'absolute') === 'absolute') { apply(valueAt(e)); return; }
  const k = relativeSteps((coord(e) - g.at) * axis.sign, travel, lo(), hi(), st());
  apply(gridFrom(g.v0, k, lo(), hi(), st()));
}

function onPointerEnd(e: PointerEvent) {
  if (!g || e.pointerId !== g.id) return;
  finish(e.type === 'pointerup');
}

function onTouchStart(e: TouchEvent) {
  // Candidate 2 (S1.0): the UA's slider never sees a touch — no jump at the
  // press, no dead zone, no UA input/change. Pointer events still arrive.
  if (!gestureBlocked.value) e.preventDefault();
}

// A gate that closes during the gesture (E-Stop, disarm, a run's end) ends it
// for good: discarded like a cancel; a gate that re-opens before the release
// does not revive it (the next press starts a new one).
watch(gestureBlocked, (d) => { if (d) kill(); });

onMounted(() => {
  const e = el.value!;
  e.addEventListener('touchstart', onTouchStart, { passive: false });
  ro = new ResizeObserver((entries) => {
    const box = entries[entries.length - 1]?.contentBoxSize?.[0];
    if (box) measure(box.inlineSize);
  });
  ro.observe(e);
});
onBeforeUnmount(() => {
  el.value?.removeEventListener('touchstart', onTouchStart);
  ro?.disconnect();
  ro = null;
  g = null;
  blurSync();
});
</script>

<template>
  <input ref="el" @input="onInput" v-bind="$attrs" :data-control="gate" type="range" :disabled="isDisabled" :min="min" :max="max" :step="step" :value="shown" @contextmenu.prevent
         :title="explainActive ? explainReason : ($attrs.title as string | undefined)" @pointerdown="onPointerDown"
         @pointermove="onPointerMove" @pointerup="onPointerEnd" @pointercancel="onPointerEnd" @lostpointercapture="onPointerEnd"
         @change="onNativeChange" @keydown="onKeyDown" @blur="onBlur">
</template>
