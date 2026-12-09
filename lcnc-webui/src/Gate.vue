<script setup lang="ts">
// The fieldset gate (default-deny for a SECTION). Two forms, one closed-gate
// presentation (M8, Codex R622 Q-M8-4):
//   <Gate gate="probe">                       a permission class (permissions.ts)
//   <Gate :open="saved" :reason="why">        a CLIENT condition with its own
//                                             reason (this device saved) — never
//                                             a new permission class: GATE_NAMES
//                                             stays the gateway's set (BG-15)
// The reason is resolved HERE, so a control inside explains with it through
// the one path (gateExplain.ts) — no second logic there. A closed gate
// without a reason stays closed and names a generic one, never "open". The
// outer closed scope wins (its reason is the one told).
import { computed, inject, provide } from "vue";
import { usePermissions, usePermissionReasons, type Permissions } from "./permissions";
import { GATE_SCOPE_KEY, gateScope } from "./gateExplain";

const props = defineProps<
  | { gate: keyof Permissions; open?: undefined; reason?: undefined }
  | { gate?: undefined; open: boolean; reason?: string | null }
>();
const permissions = usePermissions();
const reasons = usePermissionReasons();
const allow = computed(() => (props.gate !== undefined ? permissions.value[props.gate] : props.open === true));
const ownReason = computed(() => (props.gate !== undefined ? reasons.value[props.gate] : props.reason));
// The fieldset disables its controls without telling them why: a control
// inside asks for the nearest closed Gate — the outer one first — and
// explains with its reason (button gates BG-16, gateExplain.ts).
const parentScope = inject(GATE_SCOPE_KEY, null);
provide(GATE_SCOPE_KEY, computed(() => gateScope(parentScope?.value ?? null, allow.value, ownReason.value)));
</script>

<template>
  <fieldset :disabled="!allow" :data-gate="gate" :data-gate-local="gate === undefined ? '' : undefined" class="fs-reset">
    <slot />
  </fieldset>
</template>
