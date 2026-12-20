<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { usePermissions } from './permissions';
import { INPUT_DEFS, type InputType } from './machineControls';
import { GATE_SCOPE_KEY, useGateExplain } from './gateExplain';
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
   *  through the model (Codex R728 MT-I183–I185, the rate rows): the draft
   *  ends with the interaction even when the browser sends no `change` (a
   *  mouse drag back to its start); a gate loss ends it for good, so a
   *  `change` the browser fires at the input it disables, or at the release
   *  after the gate re-opened, hands nothing over; `cancel()` (the row's ±
   *  and reset) ends it the same way. */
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
  // Held: the draft follows the native input of the LEADING press only. A
  // dead press (a gate loss, a cancel, a focus loss), a second pointer or a
  // touch gesture takes nothing — the thumb goes back to what is shown.
  if (gestureBlocked.value) { resync(); return; }
  if (nat || strays.size || g) {
    if (nativeLeads()) { nat!.v = v; setDraft(v); }
    else resync();
    return;
  }
  setDraft(v);   // no pointer: a step from assistive technology
}

// ── A held slider's native interaction (mouse, pen) ─────────────────────
// A POINTER press runs from its press to its observed release ANYWHERE (the
// window's `pointerup` of the same pointer) and hands over THERE — its draft,
// one task after the release (a value the browser sets in the release's task
// is still taken) — never at a browser `change`: Tab or a window change
// during the drag fires `change` BEFORE the focus leaves (Codex R731
// MT-I190: Chromium handed 1.30 over at Tab and 1.10 at the release, Firefox
// 1.25 at Tab). A focus loss (the input's or the window's `blur`) or a
// `pointercancel` ends the press dead: nothing it does afterwards is handed
// over, until its release, a new press or the unmount — a key never ends it
// (Codex R732 MT-I190 rest: a key that ended a dead press let the still
// pressed drag hand over 1.10 at its release). A drag back to the value the
// thumb stood at when pressed (`start`) hands nothing over: the row follows
// the status again, also one that changed during the drag (MT-I191).
// ONE pointer leads (Codex R733 MT-I192: a mouse held still on the thumb and
// a finger dragging on the same slider — the mouse's release handed the
// finger's 1.25 over): the FIRST press on the slider leads and finishes its
// interaction; a later one is a STRAY until its release — a touch is ignored
// while a native press leads, a native press while any pointer leads is
// refused, and since native events name no pointer, a second native press
// ends a native leader dead too. A native press hands over its OWN value
// (`v`, written only by its accepted `input`), never the shared draft. A
// press released (or cancelled) ends one task later, a stray too — the
// release's `change` comes in that task.
// A RANGE KEY never takes the native path on a held slider: the slider steps
// itself (`rangeKeyValue`, the native key's own step) and hands over at once
// — so every native `input` / `change` under a press is the pointer's.
interface Native { id: number; dead: boolean; start: number; v: number | null }
let nat: Native | null = null;
let natEnd: ReturnType<typeof setTimeout> | null = null;
/** Non-touch pointers pressed on the slider that do not lead, each with the
 *  timer that ends it one task after its release. */
const strays = new Map<number, ReturnType<typeof setTimeout> | null>();

/** The native input belongs to the leading native press: it is alive, no
 *  other pointer holds the slider and no touch gesture runs. */
function nativeLeads(): boolean {
  return nat != null && !nat.dead && strays.size === 0 && g == null;
}

function setDraft(v: number | null) {
  if (draft.value === v) return;
  draft.value = v;
  emit('draft', v);
}

/** The element back to what the slider shows (a draft just dropped with no
 *  re-render to follow, a dead interaction's native move). */
function resync() {
  const e = el.value;
  const v = shown.value;
  if (e && v != null) e.value = String(v);
}

let listening = false;
/** The window's listeners while a native press or a stray is recorded. */
function natSync() {
  const want = nat != null || strays.size > 0;
  if (want === listening) return;
  listening = want;
  const f = want ? window.addEventListener : window.removeEventListener;
  f('pointerup', onNatRelease, true);
  f('pointercancel', onNatCancel, true);
  f('blur', onNatBlur);
}

/** A stray ends one task after its release or cancel (the release's `change`
 *  is still refused). */
function endStrayLater(id: number) {
  if (strays.get(id) != null) return;
  strays.set(id, setTimeout(() => { strays.delete(id); natSync(); }, 0));
}

function onNatRelease(e: PointerEvent) {
  if (strays.has(e.pointerId)) endStrayLater(e.pointerId);
  if (!nat || e.pointerId !== nat.id || natEnd != null) return;
  const ending = nat;
  natEnd = setTimeout(() => endPress(ending), 0);
}

/** A cancelled press is no release: it ends dead, one task later. */
function onNatCancel(e: PointerEvent) {
  if (strays.has(e.pointerId)) endStrayLater(e.pointerId);
  if (!nat || e.pointerId !== nat.id || natEnd != null) return;
  if (!nat.dead) kill();
  const ending = nat;
  natEnd = setTimeout(() => endPress(ending), 0);
}

/** The focus leaves during a press (the input's or the window's `blur`):
 *  the press is dead until its release — the `change` the browser fired
 *  before the blur was not taken, nothing later is. A press already
 *  released (its end waits one task) is over: its hand-over stands. */
function onNatBlur() {
  if (!nat || nat.dead || natEnd != null) return;
  kill();
}

/** Ends a pointer press and returns what it hands over: its OWN value, if it
 *  is alive, led alone, is open, and differs from where the thumb stood at
 *  the press AND from the row's value — else null (the row follows its value
 *  again). A touch gesture under way keeps its draft. */
function closePress(ending: Native): number | null {
  if (natEnd != null) { clearTimeout(natEnd); natEnd = null; }
  if (nat !== ending) return null;
  nat = null;
  natSync();
  const v = ending.v;
  if (g == null) setDraft(null);
  return !ending.dead && strays.size === 0 && g == null && !gestureBlocked.value
    && v != null && v !== ending.start && v !== model.value ? v : null;
}

function endPress(ending: Native) {
  const v = closePress(ending);
  if (v != null) emit('commit', v);
  else resync();
}

/** Ends the interaction under way for good: a touch gesture as a cancel, a
 *  native press dead until its release; the draft is dropped. */
function kill() {
  finish(false);
  if (nat) nat.dead = true;
  setDraft(null);
  resync();
}

function onNativeChange() {
  if (!props.held) return;
  const e = el.value;
  if (!e) return;
  // A pointer press hands over at its release, never at a `change` (a focus
  // change fires one mid-drag, MT-I190); a dead one's, a stray's or one
  // under a touch gesture's thumb goes back.
  if (nat || strays.size || g) { if (!nativeLeads()) resync(); return; }
  // No press: a step from outside the keyboard and the pointer (assistive
  // technology) — the keys step the slider themselves.
  const v = Number(e.value);
  setDraft(null);
  if (gestureBlocked.value) { resync(); return; }
  if (v !== model.value) emit('commit', v);
  else resync();
}

function onKeyDown(e: KeyboardEvent) {
  if (!props.held) return;
  if (g && !el.value?.hasPointerCapture(g.id)) finish(false);   // a stale gesture (Fable R728 F2)
  const live = nat != null && !nat.dead && natEnd == null;
  // While a POINTER holds the slider (a touch gesture, a native press not
  // yet released) a range key steps nothing (Codex R729 MT-I185 rest): the
  // pointer owns the interaction until its release. Tab and Escape (E-Stop)
  // pass.
  if (g || live) {
    if (RANGE_KEYS.has(e.key)) e.preventDefault();
    return;
  }
  if (e.altKey || e.ctrlKey || e.metaKey) return;   // the browser's, not a step
  // The step from the row's value; a press already RELEASED (its end waits
  // one task — Chromium runs a key before that timer) ends here and the key
  // steps from what it would hand over: ONE hand-over of the result.
  let from = model.value;
  if (from == null) return;
  if (nat && natEnd != null && RANGE_KEYS.has(e.key)) from = closePress(nat) ?? from;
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
// of the spike: no UA value change, no UA input/change). A mouse and a pen
// keep the native input — no dead zone there.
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

interface Gesture { id: number; at: number; v0: number; v: number }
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

/** The gesture's end. `commit`: its own pointer's release — ONE change if the
 *  value differs from the start. Otherwise (a cancel, a lost capture, a gate
 *  loss): a held draft is discarded, nothing is sent, the row shows the
 *  owner's value again; a live slider ends where it is. */
function finish(commit: boolean) {
  const gg = g;
  if (!gg) return;
  g = null;
  const changed = gg.v !== gg.v0 && !gestureBlocked.value;
  if (props.held) {
    setDraft(null);
    if (commit && changed) emit('commit', gg.v);
    resync();
    return;
  }
  if (!props.live) {
    if (commit && changed) model.value = gg.v;
    draft.value = null;
    emit('draft', null);
  }
  if (commit && changed) el.value?.dispatchEvent(new Event('change', { bubbles: true }));
}

function onPointerDown(e: PointerEvent) {
  explain(e);
  // A held slider's press released before its end ran hands over first —
  // before any new press, touch or not (Codex R733).
  let handed: number | null = null;
  if (props.held && nat && natEnd != null) {
    handed = closePress(nat);
    if (handed != null) emit('commit', handed);
    else resync();
  }
  if (e.pointerType !== 'touch') {
    if (!props.held || gestureBlocked.value) return;
    const id = e.pointerId;
    // The same pointer pressed again: its release was lost — its old record
    // goes.
    const t = strays.get(id);
    if (t !== undefined) { if (t != null) clearTimeout(t); strays.delete(id); }
    if (nat && nat.id === id) nat = null;
    if (nat || strays.size || g) {
      // Another pointer holds the slider: this press is a stray; a live
      // native leader dies too (native events name no pointer).
      if (nat && !nat.dead) kill();
      strays.set(id, null);
      natSync();
      return;
    }
    // `start`: where the native thumb stands now — the browser moves it at
    // the mousedown, after this pointerdown (MT-I191).
    nat = { id, dead: false, start: Number(el.value!.value), v: null };
    natSync();
    return;
  }
  // A touch gesture whose release never came (its capture is gone, Fable
  // R728 F2) does not block the next one.
  if (g && !el.value?.hasPointerCapture(g.id)) finish(false);
  if (gestureBlocked.value || g) return;
  // A live native press leads: the finger is ignored (its touchstart is
  // still kept from the browser's slider).
  if (nat && !nat.dead) return;
  const v0 = handed ?? model.value ?? lo();
  g = { id: e.pointerId, at: coord(e), v0, v: v0 };
  el.value?.setPointerCapture(e.pointerId);
  if ((props.drag ?? 'absolute') === 'absolute') apply(valueAt(e));
}

function onPointerMove(e: PointerEvent) {
  if (!g || e.pointerId !== g.id) return;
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
  if (natEnd != null) clearTimeout(natEnd);
  nat = null;
  for (const t of strays.values()) if (t != null) clearTimeout(t);
  strays.clear();
  natSync();
});
</script>

<template>
  <input ref="el" @input="onInput" v-bind="$attrs" :data-control="gate" type="range" :disabled="isDisabled" :min="min" :max="max" :step="step" :value="shown" @contextmenu.prevent
         :title="explainActive ? explainReason : ($attrs.title as string | undefined)" @pointerdown="onPointerDown"
         @pointermove="onPointerMove" @pointerup="onPointerEnd" @pointercancel="onPointerEnd" @lostpointercapture="onPointerEnd"
         @change="onNativeChange" @keydown="onKeyDown" @blur="onNatBlur">
</template>
