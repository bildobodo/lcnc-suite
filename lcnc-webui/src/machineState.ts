// What the machine's own status says, read from the store — ONE source for App
// and the safety keys. The keys never take it through App's props: a display
// that stopped updating kept them on a state of minutes ago (24.12.2026, the
// E-Stop key sent a reset, the power key "on" to a machine that was on).
import { computed } from "vue";
import { connected } from "./lcncWs";
import { lcncError, newestStatusData, status, statusCurrent, statusValidNow } from "./ws/statusStore";

/** The status data; none while LinuxCNC is not connected. */
export const machineStatus = computed<Record<string, any>>(() => (lcncError.value ? {} : status.value?.data ?? {}));
export const isEstop = computed(() => !!machineStatus.value.is_estop);
export const isEnabled = computed(() => !!machineStatus.value.is_enabled);
/** The E-Stop key READS Reset only while THIS connection's status says the
 *  E-Stop is active; in every doubt it is the E-Stop. */
export const estopResets = computed(() => connected.value && statusCurrent.value && isEstop.value);

// What a press DOES is decided at the press, on what is shown AND on what was
// received since: a status waits for the next frame before it is shown, a page
// that draws nothing never shows it (Codex R801 MT-I284).
// An OLD status decides nothing (Codex R806 MT806-01): `statusValidNow` is
// asked at the press itself, not at the display's last look.
/** The press is a Reset: the shown status is the machine's now, and it and
 *  the newest one both say E-Stop. */
export const pressResets = (): boolean => estopResets.value && statusValidNow() && newestStatusData()?.is_estop === true;
/** The press is Power off: either of them says the machine is on, or the
 *  shown status is not the machine's now — then the key never switches on. */
export const pressPowersOff = (): boolean => !statusValidNow() || isEnabled.value || newestStatusData()?.is_enabled === true;
