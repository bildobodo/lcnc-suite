// Page-local choices outlive the panel. Observe EVERY adopted status, even
// when another tab is open. The saved recovery is never kept here.
import { computed, ref, shallowRef, watch } from "vue";
import { armed, awaitReply, connected, lastSendRefusal, status, statusAdoptionOf, statusFresh, viewerInit } from "./lcncWs";
import { loadProbeDefaults, serverSettingsReady, settingsVersion } from "./defaults";
import { newPlaneGuide, observePlaneGuide, planeGuideView, samePlane, selectPlaneWay, updatePlaneGuide,
  type PlaneDefinition, type PlaneGuideEvent, type PlaneStatus, type PlaneStep, type PlaneWay } from "./planeGuide";
import { planeStatusOf, readPlane } from "./planeGuideStatus";
import type { WsCommand } from "./lcnc";
import type { FireFn, Permissions } from "./permissions";

export const planeMemory = shallowRef(newPlaneGuide('angles'));
export const planeMethodChosen = ref(false);
export const planeBusy = ref(false);
const publication = ref(0);
const capable = computed(() => viewerInit.value?.kins?.type === 'xyzacb-trsrn');
// No per-status parsing, probe settings or observation on other machines.
const unavailable: PlaneStatus = { publication: 0, fresh: false, settled: null, connection: null,
  g54: null, plane: undefined, datumMatches: null, active: null, frame: null, fixture: null,
  abc: null, orientedAt: null, tool: null, probeTool: null, toolLengthKnown: null,
  points: undefined, results: undefined, recovery: undefined, motionWhy: undefined };
watch(status, () => { if (capable.value) publication.value++; }, { flush: 'sync' });
export const planeFacts = computed(() => {
  if (!capable.value) return unavailable;
  void settingsVersion.value;
  const msg = status.value, adopted = statusAdoptionOf(msg), d = msg?.data;
  const general = d?.permissions?.probe;
  return planeStatusOf(msg, { publication: publication.value, fresh: connected.value && statusFresh.value,
    session: adopted ? String(adopted.conn) : null,
    probeTool: serverSettingsReady.value ? loadProbeDefaults().probeTool : null,
    motionWhy: !connected.value ? 'Machine not connected' : !armed.value ? 'Arm control first'
      : general === true ? null : general === false ? d?.permission_reasons?.probe ?? 'Machine not ready' : undefined });
});
export const planeView = computed(() => planeGuideView(planeMemory.value, planeFacts.value));
export const planeReadbackPending = ref(false);
let waiting: Extract<PlaneGuideEvent, { type: 'definition' | 'restored' }> | null = null;
let expiry: ReturnType<typeof setTimeout> | undefined;

function stopWaiting() { clearTimeout(expiry); waiting = null; planeReadbackPending.value = false; }
watch(capable, yes => {
  if (!yes) { stopWaiting(); planeMemory.value = newPlaneGuide(planeMemory.value.way); }
}, { flush: 'sync' });
watch(() => planeFacts.value, s => {
  if (!capable.value) return;
  planeMemory.value = observePlaneGuide(planeMemory.value, s);
  if (!waiting) return;
  const n = updatePlaneGuide(planeMemory.value, s, waiting);
  if (n.definition && samePlane(n.definition.definition, waiting.expected) && n.definition !== planeMemory.value.definition) {
    planeMemory.value = n; stopWaiting();
  }
}, { flush: 'sync' });

export function choosePlaneMethod(way: PlaneWay) {
  planeMethodChosen.value = true;
  planeMemory.value = selectPlaneWay(planeMemory.value, way);
}
export function planeChoice(event: Extract<PlaneGuideEvent, { type: 'keepDatum' | 'useExisting' | 'keepPlaneZero' }>) {
  planeMemory.value = updatePlaneGuide(planeMemory.value, planeFacts.value, event);
}
export function planeFailure(step: PlaneStep, error: string) {
  const s = planeFacts.value;
  planeMemory.value = updatePlaneGuide(planeMemory.value, s, { type: 'failed', step, error,
    invalidReason: s.results?.invalid_reason ?? s.points?.invalid_reason });
}

/** Called only by an admitted MachineBtn. A reply never finishes a step:
 * one later settled publication must match the expected complete matrix. */
export async function runPlaneAction(fire: FireFn,
                                     command: Extract<WsCommand, { cmd: 'twp_define_angles' | 'twp_capture' | 'twp_orient' | 'twp_restore_plane' }>,
                                     gate: keyof Permissions, step: PlaneStep,
                                     expected?: PlaneDefinition): Promise<boolean> {
  if (planeBusy.value) return false;
  const connection = planeFacts.value.connection;
  if (!connection) { planeFailure(step, 'Machine state not read — wait for a fresh status'); return false; }
  stopWaiting(); planeBusy.value = true;
  try {
    const id = fire(command, gate);
    if (id === null) { planeFailure(step, lastSendRefusal(command) ?? 'Command not sent — check the controls'); return false; }
    const reply = await awaitReply(id, 120_000);
    if (reply?.ok !== true) { planeFailure(step, reply?.error ?? 'No reply — check machine state'); return false; }
    const kind = command.cmd === 'twp_restore_plane' ? 'restored'
      : command.cmd === 'twp_define_angles' || command.cmd === 'twp_capture' ? 'definition' : null;
    if (kind) {
      const got = readPlane(reply.plane), wanted = expected ?? got;
      if (!got || !wanted || !samePlane(got, wanted)) { planeFailure(step, 'Plane read-back not confirmed — check it again'); return false; }
      waiting = { type: kind, expected: wanted, after: publication.value, connection: { ...connection } };
      planeReadbackPending.value = true;
      expiry = setTimeout(() => { stopWaiting(); planeFailure(step, 'Plane read-back not confirmed — check it again'); }, 5000);
    }
    return true;
  } finally { planeBusy.value = false; }
}
