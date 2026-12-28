<script setup lang="ts">
// The Speeds section (speeds plan v5 S2, operator variant C 2026-12-19): ONE
// rate row per speed — the jog speed(s), then Feed / Spindle / Rapid. The jog
// rows are preselections (gate always, BG-05: nothing is sent); the three
// override rows sit in ONE inner Gate (override) and each closes on its own
// availability too. The section takes the rest of the strip's row between
// --strip-speeds-w and --strip-speeds-max-w (landscape); portrait keeps the
// column's width. Five rows (a rotary jog speed) take the one-line form in
// landscape — two-line rows do not fit the section's height (plan v5).
import { computed } from "vue";
import Gate from "./Gate.vue";
import RateRow from "./RateRow.vue";
import { fmtPct } from "./format";
import { STEP_OVERRIDE, STEP_RAPID_OVERRIDE } from "./defaults";
import { useAxes } from "./useAxes";

/** One − / + press of a jog speed: this share of its maximum (300 mm/min at 6000). */
const JOG_STEP_FRACTION = 0.05;
/** The rapid override's lowest value (today's bar). */
const RAPID_MIN = 25;

const props = defineProps<{
  axes: string[];
  /** Jog speeds in units / s; the readout shows units / min. */
  jogVel: number;
  angularJogVel: number;
  /** The speeds a reset returns to (units / s) — shown on the button (N90). */
  defaultJogVel: number;
  defaultAngularJogVel: number;
  linearUnit: string;
  /** The LinuxCNC run the jog speeds belong to; null while unknown. */
  run: string | null;
  minJogVel: number;
  maxJogVel: number;
  minAngularJogVel: number;
  maxAngularJogVel: number;
  /** The overrides in whole percent (`pending ?? status`); null: not reported. */
  feed: number | null;
  spindle: number | null;
  rapid: number | null;
  feedPending: boolean;
  spindlePending: boolean;
  rapidPending: boolean;
  feedOvrEnabled: boolean;
  spindleOvrEnabled: boolean;
  rapidOvrAvailable: boolean;
  /** Why a locked row is locked — said at its −, + and reset; App forms it
   *  from the RAW value and the flag (Codex R730 MT-I189). */
  feedOvrReason: string;
  spindleOvrReason: string;
  rapidOvrReason: string;
  maxFeedOverride: number;
  minSpindleOverride: number;
  maxSpindleOverride: number;
}>();

const emit = defineEmits<{
  (e: "update:jogVel", v: number): void;
  (e: "update:angularJogVel", v: number): void;
  /** A held slider's value: a jog started now runs at what is shown. */
  (e: "jogDraft", which: "linear" | "rotary", v: number | null): void;
  (e: "override", which: "feed" | "spindle" | "rapid", percent: number): void;
}>();

const { abc: abcAxes } = useAxes(computed(() => props.axes));
const hasRotary = computed(() => abcAxes.value.length > 0);

/** A jog speed held through a change of either is no speed any more (RateRow). */
const basis = computed(() => `${props.run} ${props.linearUnit}`);

const perMin = (v: number) => Math.round(v * 60);
const linearText = (v: number) => `${perMin(v)} ${props.linearUnit}/min`;
const rotaryText = (v: number) => `${perMin(v)} °/min`;
const pct = (v: number) => fmtPct(v / 100);

const linearName = computed(() => (hasRotary.value ? "linear jog speed" : "jog speed"));
const linearReset = computed(() =>
  `Reset ${linearName.value} to ${perMin(props.defaultJogVel)} ${props.linearUnit}/min`);
const rotaryReset = computed(() => `Reset rotary jog speed to ${perMin(props.defaultAngularJogVel)} °/min`);
</script>

<template>
  <div class="stripSection speedsStrip" :class="{ fiveRows: hasRotary }">
    <div class="sub">Speeds</div>
    <div class="rateRows stack-tight" :class="{ compact: hasRotary }">
      <RateRow :label="hasRotary ? 'Jog linear' : 'Jog'" :name="linearName" kind="jog" gate="jogSpeed"
               :modelValue="jogVel" :basis="basis" :format="linearText"
               :resetValue="defaultJogVel" :resetText="String(perMin(defaultJogVel))" :resetLabel="linearReset"
               :min="minJogVel" :max="maxJogVel" :step="0.1" :pressStep="maxJogVel * JOG_STEP_FRACTION"
               @draft="emit('jogDraft', 'linear', $event)" @commit="emit('update:jogVel', $event)" @reset="emit('update:jogVel', defaultJogVel)" />
      <RateRow v-if="hasRotary" label="Jog rotary" name="rotary jog speed" kind="jog" gate="jogSpeed"
               :modelValue="angularJogVel" :basis="basis" :format="rotaryText"
               :resetValue="defaultAngularJogVel" :resetText="String(perMin(defaultAngularJogVel))" :resetLabel="rotaryReset"
               :min="minAngularJogVel" :max="maxAngularJogVel" :step="0.1" :pressStep="maxAngularJogVel * JOG_STEP_FRACTION"
               @draft="emit('jogDraft', 'rotary', $event)" @commit="emit('update:angularJogVel', $event)" @reset="emit('update:angularJogVel', defaultAngularJogVel)" />
      <Gate gate="override" class="stack-tight">
        <RateRow label="Feed" name="feed override" kind="override" gate="feedOverride"
                 :modelValue="feed" :pending="feedPending" :format="pct"
                 :resetValue="100" resetText="100 %" resetLabel="Reset feed override to 100 %"
                 :min="0" :max="maxFeedOverride" :step="STEP_OVERRIDE" :pressStep="STEP_OVERRIDE"
                 :disabled="!feedOvrEnabled" :reason="feedOvrReason"
                 @commit="emit('override', 'feed', $event)" @reset="emit('override', 'feed', 100)" />
        <RateRow label="Spindle" name="spindle override" kind="override" gate="spindleOverride"
                 :modelValue="spindle" :pending="spindlePending" :format="pct"
                 :resetValue="100" resetText="100 %" resetLabel="Reset spindle override to 100 %"
                 :min="minSpindleOverride" :max="maxSpindleOverride" :step="STEP_OVERRIDE" :pressStep="STEP_OVERRIDE"
                 :disabled="!spindleOvrEnabled" :reason="spindleOvrReason"
                 @commit="emit('override', 'spindle', $event)" @reset="emit('override', 'spindle', 100)" />
        <RateRow label="Rapid" name="rapid override" kind="override" gate="rapidOverride"
                 :modelValue="rapid" :pending="rapidPending" :format="pct"
                 :resetValue="100" resetText="100 %" resetLabel="Reset rapid override to 100 %"
                 :min="RAPID_MIN" :max="100" :step="STEP_RAPID_OVERRIDE" :pressStep="STEP_RAPID_OVERRIDE"
                 :disabled="!rapidOvrAvailable" :reason="rapidOvrReason"
                 @commit="emit('override', 'rapid', $event)" @reset="emit('override', 'rapid', 100)" />
      </Gate>
    </div>
  </div>
</template>

<style scoped>
/* Landscape: at least --strip-speeds-w, then the rest of the row up to
   --strip-speeds-max-w (as Tool did, operator 2026-11-19 / 2026-12-05): the
   strip ends at the same distance from its right edge as Safety starts from
   its left; past the maximum it ends before the row does. Portrait: the
   strip column's width, like every section there. */
@media (orientation: landscape) {
  .speedsStrip {
    flex: 1 0 var(--strip-speeds-w);
    max-width: var(--strip-speeds-max-w);
  }
  /* The one-line rows' name column (style.css .rateRows.compact) comes on
     top: the same travel as four rows. */
  .speedsStrip.fiveRows {
    flex-basis: calc(var(--strip-speeds-w) + 12ch + var(--gap-tight));
    max-width: calc(var(--strip-speeds-max-w) + 12ch + var(--gap-tight));
  }
}
</style>
