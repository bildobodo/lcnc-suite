// What the machine's own status says, read from the store — ONE source for App
// and the safety keys. The keys never take it through App's props: a display
// that stopped updating kept them on a state of minutes ago (24.12.2026, the
// E-Stop key sent a reset, the power key "on" to a machine that was on).
import { computed } from "vue";
import { connected } from "./lcncWs";
import { lcncError, status, statusFresh } from "./ws/statusStore";

/** The status data; none while LinuxCNC is not connected. */
export const machineStatus = computed<Record<string, any>>(() => (lcncError.value ? {} : status.value?.data ?? {}));
export const isEstop = computed(() => !!machineStatus.value.is_estop);
export const isEnabled = computed(() => !!machineStatus.value.is_enabled);
/** The E-Stop key is a Reset only while THIS connection's status says the
 *  E-Stop is active; in every doubt it is the E-Stop. */
export const estopResets = computed(() => connected.value && statusFresh.value && isEstop.value);
