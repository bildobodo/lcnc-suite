<script setup lang="ts">
import { computed } from 'vue';
import { usePermissions } from './permissions';
import { INPUT_DEFS, type InputType } from './machineControls';
import { useGateExplain } from './gateExplain';

defineOptions({ inheritAttrs: false });

const props = defineProps<{
  gate: InputType;
  disabled?: boolean;
}>();

const model = defineModel<string>();
const can = usePermissions();
const def = computed(() => INPUT_DEFS[props.gate]);
const isDisabled = computed(() => !can.value[def.value.gate] || props.disabled);
// Input-rooted like MachineRadio: the reason on hover and on pointerdown — a
// disabled input takes no click, but the browser still gives it the pointer
// events (a greyed colour in a closed Gate said nothing: Fable after Codex
// R629, the M8 sweep of every greyed control).
const { active: explainActive, reason: explainReason, explain } =
  useGateExplain({ gate: () => def.value.gate, disabled: () => isDisabled.value });
</script>

<template>
  <input v-bind="$attrs" :data-control="gate" type="color" v-model="model" :disabled="isDisabled"
         :title="explainActive ? explainReason : ($attrs.title as string | undefined)" @pointerdown="explain">
</template>
