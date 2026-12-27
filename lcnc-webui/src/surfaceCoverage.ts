// The loaded program against the surface map, for everyone on the page who
// says it: the guide, the dialog that switches the compensation on, and the
// one notice while it IS on (Codex R830: the guide may be closed, and that
// dialog does not come a second time).
import { computed, watch, type ComputedRef } from "vue";
import { activeProgramId, previewJob, previewOrigin, previewRefresh, pushMessage, status, surfaceMap, viewerGcode } from "./lcncWs";
import { OPERATOR_DISPLAY } from "./lcnc";
import { shownPreviewInvalid } from "./previewValidity";
import { coverageOf, liveZero, programCuts, type Coverage, type ProgramState } from "./surfaceProgram";
import type { SurfaceMap } from "./surfaceMap";
import type { WcsTableRow } from "./viewer/wcsEpochs";

const INTERP_IDLE = 1;

/** What the page holds of the loaded program (the same object while it says the same). */
export const programState = computed<ProgramState>(before => {
  const id = activeProgramId.value, file = status.value?.data?.active_file, r = previewRefresh.value;
  // Which publication the page should hold, from both that name one — the
  // announcement and the status, whichever came first: the path here is it
  // only when it carries the same load AND version (Codex R831 MT-I334).
  const g = viewerGcode.value;
  const own = <T extends { programId: string | null; version: number }>(p: T | null) => (p && id && p.programId === id ? p : null);
  const here = (p: { version: number }) => !!g && g.programId === id && g.publishedVersion === p.version;
  const job = own(previewJob.value), origin = own(previewOrigin.value);
  const now = {
    loaded: !!(id || file),
    failed: shownPreviewInvalid.value || (!!job?.failed && !here(job) && (!origin || origin.version === job.version)),
    // (a zero or a tool read again leaves the path what it is: surfaceProgram asks the zeros itself)
    changed: (r?.reason === "file" && !r.first && r.programId === id) || [job, origin].some(p => p && !here(p)),
  };
  return before && before.loaded === now.loaded && before.failed === now.failed && before.changed === now.changed ? before : now;
});

/** Everything the answer hangs on but the path: the map and the zeros, by value. */
function ground(map: SurfaceMap | null): string | null {
  const d = status.value?.data;
  return map && d ? JSON.stringify([map.id, map.corners, d.g5x_index, liveZero(d), d.wcs_table]) : null;
}
function cover(at: string | null): Coverage {
  if (at === null) return "none";
  const [, corners, , live, table] = JSON.parse(at);
  return coverageOf(programCuts(viewerGcode.value, live, (table ?? undefined) as WcsTableRow[] | undefined, corners, programState.value));
}

/** Asked again only when the zeros, the program or the map change. */
export function useCoverage(map: () => SurfaceMap | null): ComputedRef<Coverage> {
  const at = computed(() => ground(map()));
  return computed(() => cover(at.value));
}

/** The program, the map, and where the program lies at the machine: heights
 *  are no part of it, and a run that ends in another fixture comes back to a
 *  key it had. */
function noticeKey(map: SurfaceMap | null): string | null {
  const d = status.value?.data, id = activeProgramId.value ?? d?.active_file;
  if (!map || !d || !id) return null;
  const flat = (v: number[] | undefined) => v?.slice(0, 2);
  const rows = (d.wcs_table as WcsTableRow[] | undefined)?.map(r => [r.x, r.y, r.r]);
  return JSON.stringify([id, map.id, d.g5x_index, flat(d.g5x_offset), flat(d.g92_offset), d.rotation_xy, rows]);
}
/** What was said, and of what. */
const said = new Set<string>();
const toSay = (c: Coverage): boolean => c === "beside" || c === "unknown";
/** The dialog said it: no message on top. */
export function coverageSaid(map: SurfaceMap | null, c: Coverage): void {
  const key = noticeKey(map);
  if (key && toSay(c)) said.add(`${c} ${key}`);
}

export const NOTICE: Partial<Record<Coverage, string>> = {
  beside: "Compensation on: the program cuts beside the scanned area",
  unknown: "Compensation on: not known whether the program stays in the scanned area",
};
/** Once per program, map and zero, at rest: a program that sets zeros while it
 *  runs is judged when it is over. Nothing is switched, no start is closed. */
export function useCoverageNotice(): void {
  const on = computed(() => status.value?.data?.eoffset_enabled === true && status.value.data.interp_state === INTERP_IDLE);
  const at = computed(() => on.value ? ground(surfaceMap.value) : null);
  watch([at, viewerGcode, programState], () => {
    const c = cover(at.value), key = noticeKey(surfaceMap.value);
    if (at.value === null || !key || !toSay(c) || said.has(`${c} ${key}`)) return;
    said.add(`${c} ${key}`);
    pushMessage(OPERATOR_DISPLAY, NOTICE[c]!);
  }, { immediate: true });
}
