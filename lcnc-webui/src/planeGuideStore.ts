// Page-local choices outlive the panel. Observe EVERY adopted status, even
// when another tab is open. The saved recovery is never kept here.
import { computed, reactive, ref, shallowRef, watch } from "vue";
import { armed, awaitReply, connected, lastSendRefusal, status, statusAdoptionOf, statusFresh, viewerInit } from "./lcncWs";
import { loadProbeDefaults, serverSettingsReady, settingsVersion } from "./defaults";
import { newPlaneGuide, observePlaneGuide, planeGuideView, sameBasis, samePlane, selectPlaneWay, updatePlaneGuide,
  type PlaneDefinition, type PlaneGuideEvent, type PlaneStatus, type PlaneStep, type PlaneWay } from "./planeGuide";
import { object, planeStatusOf, readPlane } from "./planeGuideStatus";
import { facePoints, localMeasurements, type PlaneCorner } from "./planeProbe";
import type { WsCommand } from "./lcnc";
import type { FireFn, Permissions } from "./permissions";
import type { ToolsetterJob } from "./toolsetterVars";

export const planeMemory = shallowRef(newPlaneGuide('angles'));
export const planeMethodChosen = ref(false);
export const planeBusy = ref(false);
function newProbeDraft() {
  return { mode: 'corner' as 'corner' | 'holes', corner: 'front_left' as PlaneCorner, check: false,
    drawing: [[null, null], [null, null]] as (number | string | null)[][],
    lower: null as number | string | null, upper: null as number | string | null, exit: null as number | string | null,
    keepZ: false, keepXY: false };
}
// A page-local input draft, never a measurement or a permission. The same
// object survives panel unmounts; a source/plane change discards its values.
export const planeProbeDraft = reactive(newProbeDraft());
let probeDraftOpened = false;
// Missing/unread pictures suspend the controls; they do not replace the
// last readable plane whose inputs the operator was editing.
let lastProbePlane: PlaneStatus['plane'];
function resetProbeDraft() { Object.assign(planeProbeDraft, newProbeDraft()); probeDraftOpened = false; }
export function openPlaneProbeDraft() {
  if (probeDraftOpened) return;
  const book = localMeasurements(object(status.value)?.plane_results);
  if (book === undefined) return;
  probeDraftOpened = true;
  if (!book || !(book.valid || book.applied) || book.reason) return;
  const xy = Object.values(book.measurements).filter(row => row?.mark === 'complete' && (row.corner || row.drawing))
    .sort((a, b) => (b?.run ?? 0) - (a?.run ?? 0));
  const last = xy[0];
  if (last?.corner) { planeProbeDraft.mode = 'corner'; planeProbeDraft.corner = last.corner; }
  else if (last?.drawing) {
    planeProbeDraft.mode = 'holes';
    planeProbeDraft.drawing = [book.measurements.hole_1?.drawing, book.measurements.hole_2?.drawing]
      .map(row => row ? [...row] : [null, null]);
  }
}
const publication = ref(0);
const capable = computed(() => viewerInit.value?.kins?.type === 'xyzacb-trsrn');
// No per-status parsing, probe settings or observation on other machines.
const unavailable: PlaneStatus = { publication: 0, fresh: false, settled: null, connection: null,
  g54: null, datumWhy: 'Coordinate basis not confirmed', plane: undefined, datumMatches: null, active: null, frame: null, fixture: null,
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
export const planeReadError = ref<string | null>(null);
// Only the presentation of a failed read, including the full proof after
// an applied plane. It proves no datum or step, and survives that read's
// own next ledger publication until the datum is confirmed or replaced.
const readProblem = ref<'unknown' | 'file' | 'completion' | null>(null);
export const planeReadNeedsReset = computed(() => readProblem.value === 'unknown');
let waiting: Extract<PlaneGuideEvent, { type: 'definition' | 'restored' | 'zero' }> | null = null;
// A completed effect with only its final G54 proof missing. This does not
// lock Read G54 and has no five-second expiry: a later explicit read may
// confirm it. Source/known-plane loss or a new plane action revokes it.
let completion: Extract<PlaneGuideEvent, { type: 'restored' | 'zero' }> | null = null;
let waitingBook: { key: 'plane_points' | 'plane_results'; id: string | null; revision: number;
  after: number; connection: NonNullable<PlaneStatus['connection']>; step: PlaneStep } | null = null;
let readingDatum: { after: number; connection: NonNullable<PlaneStatus['connection']>; keep: boolean } | null = null;
let waitingTool: { event: Extract<PlaneGuideEvent, { type: 'toolMeasured' }>;
  accepted: boolean; busySeen: boolean; previousTool: number | null } | null = null;
let expiry: ReturnType<typeof setTimeout> | undefined;

function stopWaiting() { clearTimeout(expiry); waiting = null; waitingBook = null; readingDatum = null; waitingTool = null; planeReadbackPending.value = false; }
watch(capable, yes => {
  if (!yes) { stopWaiting(); completion = null; lastProbePlane = undefined; resetProbeDraft(); planeMemory.value = newPlaneGuide(planeMemory.value.way); }
}, { flush: 'sync' });
watch(() => planeFacts.value, (s, previous) => {
  if (!capable.value) return;
  const sourceChanged = s.connection?.session !== previous?.connection?.session
    || s.connection?.planeSession !== previous?.connection?.planeSession;
  if (sourceChanged) { resetProbeDraft(); lastProbePlane = undefined; }
  if (s.fresh && s.plane !== undefined) {
    if (lastProbePlane !== undefined && s.plane !== lastProbePlane && !samePlane(s.plane, lastProbePlane)) resetProbeDraft();
    lastProbePlane = s.plane;
  }
  const datumChanged = readProblem.value && s.g54 && s.connection && previous?.g54 && previous.connection
    && !sameBasis({ g54: s.g54, connection: s.connection }, { g54: previous.g54, connection: previous.connection });
  if (sourceChanged || s.fresh && (s.datumWhy === null || datumChanged || !readProblem.value && s.datumWhy !== previous?.datumWhy)) {
    planeReadError.value = null; readProblem.value = null;
  }
  if (sourceChanged) { stopWaiting(); completion = null; }
  planeMemory.value = observePlaneGuide(planeMemory.value, s);
  if (completion && s.publication > completion.after && s.fresh) {
    if (s.plane !== undefined && !samePlane(s.plane, completion.expected)) completion = null;
    else if (s.results?.applied === true && s.datumWhy === null) {
      const n = updatePlaneGuide(planeMemory.value, s, completion);
      const bound = completion.type === 'zero' ? n.zero : n.definition;
      const prior = completion.type === 'zero' ? planeMemory.value.zero : planeMemory.value.definition;
      if (bound && bound !== prior && samePlane(bound.definition, completion.expected)) { planeMemory.value = n; completion = null; }
    }
  }
  if (waitingTool) {
    if (!planeMemory.value.tool) stopWaiting();
    else {
      if (s.fresh && s.settled === false) { waitingTool.busySeen = true; clearTimeout(expiry); }
      if (waitingTool.accepted && s.fresh && s.settled === true && s.publication > waitingTool.event.after) {
        // A repeated measurement of the SAME cutter must have been seen
        // running. An unchanged idle picture after a start ACK is not a new
        // measurement. Changing tools also proves progress by the new number.
        const progressed = waitingTool.busySeen || s.tool !== waitingTool.previousTool;
        const n = progressed ? updatePlaneGuide(planeMemory.value, s, waitingTool.event) : planeMemory.value;
        if (n.tool?.confirmed) { planeMemory.value = n; stopWaiting(); }
        else if (waitingTool.busySeen) {
          stopWaiting(); planeFailure('tool', 'Tool measurement not confirmed — check the tool and applied length');
        }
      }
    }
  }
  if (readingDatum && s.fresh && s.settled === true && s.g54 && s.datumWhy === null
      && s.publication > readingDatum.after && s.connection?.session === readingDatum.connection.session
      && s.connection?.planeSession === readingDatum.connection.planeSession) {
    planeMemory.value = updatePlaneGuide(planeMemory.value, s, { type: 'readDatum', ...readingDatum });
    planeReadError.value = null;
    stopWaiting();
  }
  if (waitingBook && s.fresh && s.settled === true && s.publication > waitingBook.after
      && sameSource(waitingBook.connection)) {
    const raw = object(status.value)?.[waitingBook.key];
    const book = waitingBook.key === 'plane_points' ? facePoints(raw) : localMeasurements(raw);
    if (waitingBook.id === null ? book === null : book && book.id === waitingBook.id
        && book.revision >= waitingBook.revision && book.running === false) {
      if ((!book || book.valid) && planeMemory.value.failure?.step === waitingBook.step)
        planeMemory.value = { ...planeMemory.value, failure: null };
      stopWaiting();
    }
  }
  if (!waiting) return;
  const n = updatePlaneGuide(planeMemory.value, s, waiting);
  const binding = waiting.type === 'zero' ? n.zero : n.definition;
  const prior = waiting.type === 'zero' ? planeMemory.value.zero : planeMemory.value.definition;
  if (binding && samePlane(binding.definition, waiting.expected) && binding !== prior) {
    planeMemory.value = n; stopWaiting();
  }
}, { flush: 'sync' });

function sameSource(connection: NonNullable<PlaneStatus['connection']>) {
  const current = planeFacts.value.connection;
  return current?.session === connection.session && current?.planeSession === connection.planeSession;
}

export function choosePlaneMethod(way: PlaneWay) {
  planeMethodChosen.value = true;
  planeMemory.value = selectPlaneWay(planeMemory.value, way);
}
export function planeChoice(event: Extract<PlaneGuideEvent, { type: 'keepDatum' | 'useExisting' | 'keepPlaneZero' | 'toolStart' | 'useTool' }>) {
  planeMemory.value = updatePlaneGuide(planeMemory.value, planeFacts.value, event);
}
export function planeFailure(step: PlaneStep, error: string) {
  const s = planeFacts.value;
  planeMemory.value = updatePlaneGuide(planeMemory.value, s, { type: 'failed', step, error,
    invalidReason: s.results?.invalid_reason ?? s.points?.invalid_reason });
}

/** The existing job owns tool_measure and the manual-change dialog. Its
 * boolean acknowledges START only; a later publication must prove the
 * selected spindle tool, applied length and rest on this same basis. */
export async function runPlaneToolJob(job: ToolsetterJob, tool: number): Promise<boolean> {
  if (planeBusy.value || planeReadbackPending.value) return false;
  const s = planeFacts.value, expected = s.plane, connection = s.connection;
  if (!expected || !connection) return false;
  const next = updatePlaneGuide(planeMemory.value, s, { type: 'toolStart', tool, expected });
  if (!next.tool || next.tool === planeMemory.value.tool) return false;
  stopWaiting(); planeMemory.value = next; planeBusy.value = true;
  const pending: NonNullable<typeof waitingTool> = { event: { type: 'toolMeasured', tool, expected,
    after: s.publication, connection: { ...connection } }, accepted: false, busySeen: false, previousTool: s.tool };
  waitingTool = pending;
  try {
    const started = await job(`Change and Measure T${tool}`, tool);
    if (waitingTool !== pending || !sameSource(connection)) return false;
    if (!started) { stopWaiting(); planeFailure('tool', 'Tool measurement not confirmed — check the machine'); return false; }
    pending.accepted = true; pending.event.after = publication.value;
    planeReadbackPending.value = true;
    // Only a missing start/read-back expires. A manual tool change may wait
    // as long as the operator needs; never release its next action on a timer.
    if (planeFacts.value.settled !== false) expiry = setTimeout(() => {
      if (waitingTool === pending) { stopWaiting(); planeFailure('tool', 'Tool measurement not confirmed — check the tool and applied length'); }
    }, 5000);
    return true;
  } finally { planeBusy.value = false; }
}

/** Explicit parameterRead only. An acknowledgement cannot keep the zero;
 * the proof must arrive in a later publication from the same connection. */
export async function readPlaneDatum(fire: FireFn, keep: boolean): Promise<boolean> {
  if (planeBusy.value || planeReadbackPending.value) return false;
  const connection = planeFacts.value.connection;
  if (!connection) return false;
  planeBusy.value = true; planeReadError.value = null; readProblem.value = null;
  try {
    const command = { cmd: 'coord_read' } as const, id = fire(command, 'parameterRead');
    if (id === null) { planeReadError.value = lastSendRefusal(command) ?? 'Read not sent — check the controls'; return false; }
    const answer = await awaitReply(id, 120_000);
    const current = planeFacts.value.connection;
    if (current?.session !== connection.session || current?.planeSession !== connection.planeSession) return false;
    if (answer?.ok !== true || answer.confirmed !== true) {
      planeReadError.value = typeof answer?.reason === 'string' ? answer.reason : answer?.error ?? 'G54 not read — read again';
      return false;
    }
    if (typeof answer.record === 'string' && answer.record) {
      const rows = Array.isArray(answer.record_rows) && answer.record_rows.every((v: unknown) => typeof v === 'number' && Number.isSafeInteger(v) && v >= 1 && v <= 9)
        ? answer.record_rows : null;
      if (rows === null || rows.includes(1)) {
        readProblem.value = rows === null ? 'file' : 'unknown';
        planeReadError.value = rows === null ? answer.record : 'G54 pose unknown — set it again with table at 0';
        return false;
      }
    }
    readingDatum = { connection: { ...connection }, after: publication.value, keep };
    planeReadbackPending.value = true;
    expiry = setTimeout(() => { stopWaiting(); planeReadError.value = planeFacts.value.datumWhy ?? 'G54 read-back not confirmed — check machine state'; }, 5000);
    return true;
  } finally { planeBusy.value = false; }
}

/** Called only by an admitted MachineBtn. A reply never finishes a step:
 * one later settled publication must match the expected complete matrix. */
export async function runPlaneAction(fire: FireFn,
                                     command: Extract<WsCommand, { cmd: 'twp_define_angles' | 'twp_define_points' | 'twp_result_commit' | 'twp_capture' | 'twp_orient' | 'twp_upright' | 'twp_restore_plane' }>,
                                     gate: keyof Permissions, step: PlaneStep,
                                     expected?: PlaneDefinition): Promise<boolean> {
  if (planeBusy.value || planeReadbackPending.value) return false;
  const connection = planeFacts.value.connection;
  if (!connection) { planeFailure(step, 'Machine state not read — wait for a fresh status'); return false; }
  stopWaiting(); completion = null; planeBusy.value = true;
  try {
    const id = fire(command, gate);
    if (id === null) { planeFailure(step, lastSendRefusal(command) ?? 'Command not sent — check the controls'); return false; }
    const reply = await awaitReply(id, 120_000);
    if (!sameSource(connection)) return false;
    if (reply?.ok !== true) {
      planeFailure(step, reply?.error ?? 'No reply — check machine state');
      if (reply && (command.cmd === 'twp_result_commit' || command.cmd === 'twp_restore_plane')
          && object(reply.results)?.applied === true
          && reply.frame === 'plane' && reply.g54_unchanged === true && readPlane(reply.plane)
          && object(reply.coord_read)?.confirmed === false && reply.restore_id === null) {
        const got = readPlane(reply.plane)!, wanted = expected ?? got;
        if (samePlane(got, wanted)) {
          const readback = { expected: wanted, after: publication.value, connection: { ...connection } };
          completion = command.cmd === 'twp_result_commit'
            ? { type: 'zero', ...readback, kind: committedZeroKind(command) } : { type: 'restored', ...readback };
          readProblem.value = 'completion'; planeReadError.value = 'Plane set — G54 not confirmed';
        }
      }
      return false;
    }
    const kind = command.cmd === 'twp_restore_plane' ? 'restored'
      : command.cmd === 'twp_result_commit' ? 'zero'
        : command.cmd === 'twp_define_angles' || command.cmd === 'twp_define_points' || command.cmd === 'twp_capture' ? 'definition' : null;
    if (kind) {
      const got = readPlane(reply.plane), wanted = expected ?? got;
      if (!got || !wanted || !samePlane(got, wanted)) { planeFailure(step, 'Plane read-back not confirmed — check it again'); return false; }
      const readback = { expected: wanted, after: publication.value, connection: { ...connection } };
      waiting = kind === 'zero' && command.cmd === 'twp_result_commit'
        ? { type: 'zero', ...readback, kind: committedZeroKind(command) }
        : { type: kind as 'definition' | 'restored', ...readback };
      planeReadbackPending.value = true;
      expiry = setTimeout(() => { stopWaiting(); planeFailure(step, 'Plane read-back not confirmed — check it again'); }, 5000);
    }
    return true;
  } finally { planeBusy.value = false; }
}

function committedZeroKind(command: Extract<WsCommand, { cmd: 'twp_result_commit' }>): 'measured' | 'kept' | 'mixed' {
  return Object.values(command.choices).every(v => v === 'measured') ? 'measured'
    : Object.values(command.choices).every(v => v === 'KEEP') ? 'kept' : 'mixed';
}

/** One explicit point, hole or reset. Records are always read from status;
 * the reply only binds the later publication that releases the next action. */
export async function runPlaneProbeAction(fire: FireFn,
  command: Extract<WsCommand, { cmd: 'twp_face_point' | 'twp_plane_measure' | 'twp_points_reset' | 'twp_results_reset' }>): Promise<boolean> {
  if (planeBusy.value || planeReadbackPending.value) return false;
  const face = command.cmd === 'twp_face_point' || command.cmd === 'twp_points_reset';
  const reset = command.cmd === 'twp_points_reset' || command.cmd === 'twp_results_reset';
  const step = face ? 'face' : 'zero', connection = planeFacts.value.connection;
  if (!connection) { planeFailure(step, 'Machine state not read — wait for a fresh status'); return false; }
  planeBusy.value = true;
  try {
    const id = fire(command, reset ? 'armed' : face ? 'probeCycle' : 'planeProbeCycle');
    if (id === null) { planeFailure(step, lastSendRefusal(command) ?? 'Command not sent — check the controls'); return false; }
    const reply = await awaitReply(id, 120_000);
    if (!sameSource(connection)) return false;
    if (reply?.ok !== true) { planeFailure(step, reply?.error ?? 'No reply — check machine state'); return false; }
    const raw = reply[face ? 'collection' : 'results'];
    const book = face ? facePoints(raw) : localMeasurements(raw);
    if (reset ? book !== null : !book) { planeFailure(step, 'Measurement read-back not confirmed — check it again'); return false; }
    waitingBook = { key: face ? 'plane_points' : 'plane_results', id: book?.id ?? null, revision: book?.revision ?? 0,
      after: publication.value, connection: { ...connection }, step };
    planeReadbackPending.value = true;
    expiry = setTimeout(() => { stopWaiting(); planeFailure(step, 'Measurement read-back not confirmed — check it again'); }, 5000);
    return true;
  } finally { planeBusy.value = false; }
}
