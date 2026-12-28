<script setup lang="ts">
// One rate of the Speeds block (speeds plan v5 S2, operator variant C
// 2026-12-19): row 1 the name and the value, row 2 − | slider | + | reset —
// one template in both orientations. The slider drags RELATIVELY on touch
// (MachineSlider, S1); − / + step once per PRESS (`rateStepFrom`: never the
// wrong way from a value outside the range); the reset returns to its value.
// The row decides nothing about sending: it emits `commit` with the new
// value and `reset`; the owner sends (overrides) or stores (jog speeds).
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { Minus, Plus } from "lucide-vue-next";
import MachineBtn from "./MachineBtn.vue";
import MachineSlider from "./MachineSlider.vue";
import type { InputType } from "./machineControls";
import { rateStepFrom } from "./sliderGesture";
import { NO_VALUE } from "./format";

const props = defineProps<{
  /** The row's visible name ("Feed", "Jog"). */
  label: string;
  /** What − / + and the slider are named for ("feed override", "jog speed"). */
  name: string;
  /** Jog rows are preselections (gate always, BG-05); override rows act. */
  kind: "jog" | "override";
  /** The slider's catalog input (its gate). */
  gate: InputType;
  /** The value the row stands at (the owner's pending ?? status); null: not
   *  reported — the text reads "—" and the bar stands at the reset value. */
  modelValue: number | null;
  /** The value's text ("100 %", "3000 mm/min"). */
  format: (v: number) => string;
  /** The value the reset returns to — the value text warns away from it. */
  resetValue: number;
  /** The reset button's text and its name. */
  resetText: string;
  resetLabel: string;
  min: number;
  max: number;
  /** The slider's resolution. */
  step: number;
  /** One − / + press. */
  pressStep: number;
  disabled?: boolean;
  /** Why the row is locked — said at its −, + and reset (Codex R729
   *  MT-I187: the reset of a locked row used to look open and send
   *  nothing). */
  reason?: string;
  /** A value handed over and not yet echoed: the value text reads muted. */
  pending?: boolean;
  /** A jog row: what its numbers belong to (the LinuxCNC run and its unit). */
  basis?: string;
}>();

const emit = defineEmits<{
  (e: "commit", v: number): void;
  /** What the row shows while the slider is held, null again at its end. */
  (e: "draft", v: number | null): void;
  (e: "reset"): void;
}>();

// The slider's draft while an interaction runs (MachineSlider `held`: touch,
// mouse, pen and keyboard): what the row shows until the slider hands the
// value over once (`commit`) or drops it — the slider owns its end (Codex
// R728 MT-I183/I184), the row holds no value of its own.
const draft = ref<number | null>(null);
const slider = ref<{ cancel(): void } | null>(null);
const shown = computed(() => draft.value ?? props.modelValue);
const text = computed(() => (shown.value == null ? NO_VALUE : props.format(shown.value)));
// An override away from 100 % warns; a jog speed is a preselection — any
// value is normal.
const warn = computed(() => props.kind === "override" && !props.pending
  && shown.value != null && shown.value !== props.resetValue);

function onDraft(v: number | null) {
  draft.value = v;
  emit("draft", v);
}
onBeforeUnmount(() => { if (draft.value != null) emit("draft", null); });

// A jog speed changed by something else than this row while the slider is held
// (the page learnt the LinuxCNC run and took back what was chosen before the
// reload): the interaction ends, the row shows the speed that acts now (Codex
// R878 MT-I395). So it does where the number is the same but belongs to a new
// run or another unit: 96 mm/min was let go as 96 in/min (R883 MT-I408). An
// override keeps its draft: the status goes on under it.
watch([() => props.modelValue, () => props.basis], () => { if (props.kind === "jog") slider.value?.cancel(); });

function onCommit(v: number) {
  if (v !== props.modelValue) emit("commit", v);
}

/** A second action on the row (± or the reset) ends the slider's interaction
 *  for good first — a draft is never what a press steps from or what a
 *  later release hands over (Codex R728 MT-I185). */
function press(dir: 1 | -1) {
  slider.value?.cancel();
  // From the row's value — the status or the value handed over, never the
  // draft. Unknown: nothing to step from (the controls are closed then).
  const from = props.modelValue;
  if (from == null) return;
  const v = rateStepFrom(from, dir, props.min, props.max, props.pressStep);
  if (v !== from) emit("commit", v);
}

function onReset() {
  slider.value?.cancel();
  emit("reset");
}

/** − / + step once per PRESS: a held key repeats the activation of a focused
 *  button — a repeat is no new press (as Spindle ±, F4). */
function noRepeat(e: KeyboardEvent) {
  if (e.repeat && (e.key === "Enter" || e.key === " ")) e.preventDefault();
}

const lowerName = computed(() => `Lower ${props.name}`);
const raiseName = computed(() => `Raise ${props.name}`);
const sliderName = computed(() => props.name.charAt(0).toUpperCase() + props.name.slice(1));
</script>

<template>
  <div class="rateRow">
    <span class="label-muted rateLabel">{{ label }}</span>
    <span class="val-mono rateValue" :class="{ warn, 'text-muted': pending }">{{ text }}</span>
    <!-- a glyph names nothing: the name says the action -->
    <MachineBtn v-if="kind === 'jog'" type="jogSpeedStep" :aria-label="lowerName" :title="lowerName" @keydown="noRepeat" @click="press(-1)"><Minus :size="14" /></MachineBtn>
    <MachineBtn v-else type="rateStep" :disabled="disabled" :reason="reason" :aria-label="lowerName" :title="lowerName" @keydown="noRepeat" @click="press(-1)"><Minus :size="14" /></MachineBtn>
    <MachineSlider ref="slider" drag="relative" held :gate="gate" :aria-label="sliderName" :aria-valuetext="text"
                   :modelValue="modelValue ?? resetValue" :min="min" :max="max" :step="step" :disabled="disabled"
                   class="rateSlider"
                   @draft="onDraft"
                   @commit="onCommit" />
    <MachineBtn v-if="kind === 'jog'" type="jogSpeedStep" :aria-label="raiseName" :title="raiseName" @keydown="noRepeat" @click="press(1)"><Plus :size="14" /></MachineBtn>
    <MachineBtn v-else type="rateStep" :disabled="disabled" :reason="reason" :aria-label="raiseName" :title="raiseName" @keydown="noRepeat" @click="press(1)"><Plus :size="14" /></MachineBtn>
    <!-- A reset shows the value it returns to and names it (N90) -->
    <MachineBtn v-if="kind === 'jog'" type="jogSpeedReset" class="rateReset" :aria-label="resetLabel" :title="resetLabel" @click="onReset">{{ resetText }}</MachineBtn>
    <MachineBtn v-else type="overrideReset" class="rateReset" :disabled="disabled" :reason="reason" :aria-label="resetLabel" :title="resetLabel" @click="onReset">{{ resetText }}</MachineBtn>
  </div>
</template>
