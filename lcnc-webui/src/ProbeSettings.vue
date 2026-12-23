<script setup lang="ts">
// Settings › Probing (operator 2026-12-20, package 5b): the ten values every
// probing procedure shares — the probe tool, its feeds and its travel. They
// are settings of the machine: a probe runs with them as the SERVER holds
// them (probeJob.ts), so an entry here acts once it is saved, and one the
// server refused never reaches the machine.
import { computed, ref, watch } from "vue";
import FormField from "./FormField.vue";
import MachineInput from "./MachineInput.vue";
import { PROBE_COMMON_FIELDS, unitText } from "./probeFields";
import { confirmedSection, loadProbeDefaults, loadProbeDraft, saveProbeDefaults, settingsVersion, type ProbeDefaults } from "./defaults";
import { savesVersion } from "./confirmedSaves";
import { fieldStates, sectionRefusal } from "./fieldState";
import { features } from "./features";
import { usePermissions, useFire } from "./permissions";
import { status } from "./lcncWs";
import { PROBE_SETTING_KEYS, probeJobVars } from "./probeJob";
import { probeMachineState, probeSectionLine, valuesSource } from "./probeMachine";
import { PROBE_VAR_FIELDS, SCAN_VAR_FIELDS, varsOf } from "./probeVars";

defineProps<{
  /** The machine's linear unit — the unit of every length and feed field. */
  linearUnit: string;
}>();

const can = usePermissions();
const fire = useFire();

const params = ref<ProbeDefaults>({ ...loadProbeDraft() });
watch([settingsVersion, savesVersion], () => { params.value = { ...loadProbeDraft() }; });

const held = computed(() => { void settingsVersion.value; return loadProbeDefaults(); });
const states = computed(() => fieldStates("probe", params.value, held.value));

/** The settings' numbers in the jobs of the functions switched on. */
function sets(p: ProbeDefaults) {
  const out: Partial<Record<"probe" | "surface", Record<string, number>>> = {};
  if (features.value.probing) out.probe = varsOf(probeJobVars({ view: "outside" }, p, p), PROBE_VAR_FIELDS, PROBE_SETTING_KEYS);
  if (features.value.surfaceMap) out.surface = varsOf(probeJobVars({ view: "surface" }, p, p), SCAN_VAR_FIELDS, PROBE_SETTING_KEYS);
  return out;
}

function save(field: keyof ProbeDefaults) {
  saveProbeDefaults({ [field]: params.value[field] }, push);
}
/** The convenience after a saved entry (package 5a): the machine's numbers
 *  follow once, as ONE command — the next probe writes its values anyway. */
function push() {
  const s = sets(loadProbeDefaults());
  if (can.value.ready && Object.keys(s).length) fire({ cmd: "set_params", sets: s }, "ready");
}

/** The section's one line: why an entry is not saved, else what the machine
 *  holds of the SAVED values — an open entry shows at its field. */
const line = computed(() => {
  const s = sets(held.value);
  return probeSectionLine(sectionRefusal("probe"), probeMachineState({ ...s.probe, ...s.surface },
    valuesSource(confirmedSection("probe") !== undefined, []), status.value?.probe_booking));
});
</script>

<template>
  <div class="formGrid">
    <div class="sub">Probe Settings</div>
    <div class="sectionLine" :class="{ refused: line.refused }" :title="line.text" role="status"
         data-section-line="probe-settings">{{ line.text }}</div>
    <FormField v-for="f in PROBE_COMMON_FIELDS" :key="f.key" :label="f.label" :unit="unitText(f.unit, linearUnit)" :state="states[f.key]">
      <template #default="{ input }">
        <MachineInput v-bind="input" gate="probeParam" type="number" v-model.number="params[f.key]"
                      :min="f.min" :max="f.max" :integer="f.integer" @change="save(f.key)" />
      </template>
      <template #help>{{ f.help }}</template>
    </FormField>
  </div>
</template>
