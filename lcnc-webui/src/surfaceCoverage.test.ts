import "./testGlobals";
import { beforeEach, expect, it, vi } from "vitest";
import { effectScope, nextTick, ref, type EffectScope } from "vue";
import { messages, previewJob, previewOrigin, previewRefresh, status, surfaceMap, viewerGcode, type PreviewRefresh, type WsStatus, type ViewerGcode } from "./lcncWs";
import { handleViewerGcode, handleViewerGcodeReady } from "./ws/bulkData";
import { parseSurfaceMap } from "./surfaceMap";
import { NOTICE, coverageSaid, programState, useCoverage, useCoverageNotice } from "./surfaceCoverage";

// The one message while the compensation is on (Codex R830 Q830-1), and what the
// page holds of a program. Each test loads a program of its own: a thing said
// stays said for the life of the page.
let n = 0, scope: EffectScope;
const map = (over: Record<string, unknown> = {}) => parseSurfaceMap({ id: 77, at: 1, points: 25, fixture: 1, zero_z: 0, z: [0, 1], corners: [[0, 0], [20, 0], [20, 20], [0, 20]], earlier: false, ...over })!;
const show = (data: Record<string, unknown>) => {
  const was = status.value?.data ?? {};
  status.value = { data: { ...was, ...data } } as unknown as WsStatus;
  return nextTick();
};
const path = (x: number, over: Partial<ViewerGcode> = {}) => ({ programId: `p${n}`, feedPos: new Float32Array([1, 1, 0, x, 5, 0]), ...over }) as ViewerGcode;
const said = () => messages.value.map(m => m.text);

beforeEach(async () => {
  scope?.stop();
  n++;
  messages.value = []; previewRefresh.value = null; previewOrigin.value = null; previewJob.value = null; viewerGcode.value = null; surfaceMap.value = map();
  status.value = null;
  await show({ program_id: `p${n}`, active_file: `/p${n}.ngc`, interp_state: 1, eoffset_enabled: true, g5x_index: 1, g5x_offset: [0, 0, 0], g92_offset: [0, 0, 0], rotation_xy: 0 });
  scope = effectScope();
  scope.run(() => useCoverageNotice());
});

it("a program loaded past the map while the compensation is on is said once", async () => {
  await nextTick();
  expect(said(), "its path is not here yet: nothing to say").toEqual([]);
  viewerGcode.value = path(40);
  await nextTick();
  expect(said()).toEqual([NOTICE.beside]);
  viewerGcode.value = path(41);                          // parsed again
  await show({ g5x_offset: [0, 0, -5] });                 // a height is no place
  expect(said()).toHaveLength(1);
  await show({ g5x_offset: [1, 0, -5] });
  expect(said(), "another zero").toHaveLength(2);
  surfaceMap.value = map({ id: 78 });
  await nextTick();
  expect(said(), "another map").toHaveLength(3);
});

it("within the map, without a program, off, or while it runs: nothing", async () => {
  viewerGcode.value = path(10);
  await nextTick();
  await show({ eoffset_enabled: false });
  viewerGcode.value = path(40);
  await nextTick();
  await show({ eoffset_enabled: null });
  await show({ eoffset_enabled: true, interp_state: 2 });
  expect(said()).toEqual([]);
  await show({ interp_state: 1 });
  expect(said()).toEqual([NOTICE.beside]);
  viewerGcode.value = null;
  await show({ program_id: null, active_file: "" });
  expect(said()).toHaveLength(1);
});

it.each<[string, Partial<ViewerGcode>]>([
  ["refused", { feedPos: new Float32Array(), parse_refused: { message: "no", line: 3 } }],
  ["stopped after a cut within", { parse_error: "bad", error_line: 5 }],
])("a preview %s: that it is not known is said", async (_n, over) => {
  viewerGcode.value = path(10, over);
  await nextTick();
  expect(said()).toEqual([NOTICE.unknown]);
});

it("what the dialog said is not said again — but another answer is", async () => {
  coverageSaid(surfaceMap.value, "unknown");
  viewerGcode.value = path(10, { parse_error: "bad" });
  await nextTick();
  expect(said()).toEqual([]);
  viewerGcode.value = path(40, { parse_error: "bad" });
  await nextTick();
  expect(said()).toEqual([NOTICE.beside]);
});

it("the dialog's answer follows the program: not here, changed on disk, whole", async () => {
  const of = ref(surfaceMap.value), c = scope.run(() => useCoverage(() => of.value))!;
  expect(c.value).toBe("waits");
  viewerGcode.value = path(10);
  expect(c.value).toBe("within");
  const same = programState.value;
  await show({ interp_state: 2 });
  expect(programState.value, "no new answer per status").toBe(same);
  const again = (reason: string) => { previewRefresh.value = { reason, first: false, programId: `p${n}` } as PreviewRefresh; };
  again("table_mtime");
  expect(c.value, "a tool measured leaves the path").toBe("within");
  again("file");
  expect(c.value).toBe("waits");
  previewRefresh.value = null;
  viewerGcode.value = null;
  await show({ program_id: null, active_file: "" });
  expect(c.value).toBe("none");
  of.value = null;
  expect(c.value).toBe("none");
});

// The path on the page is judged only as the publication that is named now:
// the same load AND the same version (Codex R831 MT-I334). Through the real
// announcement and the real reply of the decoding worker.
type Job = { version: number; programId: string | null; basisKey: string };
let worker: { q: Job; onmessage(e: { data: unknown }): void; onerror(e: { message: string }): void };
function decoding() {
  vi.stubGlobal("Worker", class { q!: Job; constructor() { worker = this as unknown as typeof worker; } postMessage(q: Job) { this.q = q; } });
  vi.stubGlobal("fetch", async () => new Response("G1", { headers: { "X-Program-Source": "s" } }));
}
const announce = (version: number, id = `p${n}`) => { handleViewerGcodeReady({ version, program_id: id, file: "/same.ngc", origin: { source: "s" } }); return nextTick(); };
const inStatus = (version: number | null, id = `p${n}`) => { previewOrigin.value = version === null ? null : { programId: id, version } as unknown as typeof previewOrigin.value; return nextTick(); };
const arrives = (x: number) => { worker.onmessage({ data: { ...worker.q, gcode: { file: "/same.ngc", feedPos: new Float32Array([1, 1, 0, x, 5, 0]) } } }); return nextTick(); };
const breaks = () => { worker.onmessage({ data: { ...worker.q, error: "test" } }); return nextTick(); };
const dies = () => { worker.onerror({ message: "test" }); return nextTick(); };

it.each<["announcement" | "status", "answers with an error" | "dies"]>([
  ["announcement", "answers with an error"], ["status", "answers with an error"], ["announcement", "dies"],
])("a newer version of the loaded file (%s first), the worker %s: the old path says nothing", async (first, end) => {
  decoding();
  const c = scope.run(() => useCoverage(() => surfaceMap.value))!, v = 100 * n;
  await announce(v); await inStatus(v); await arrives(10);
  expect(c.value).toBe("within");
  const steps = [() => announce(v + 1), () => inStatus(v + 1)];
  if (first === "status") steps.reverse();
  await steps[0]!();
  expect(c.value, "one of the two names it").toBe("waits");
  await steps[1]!();
  expect(c.value).toBe("waits");
  expect(said()).toEqual([]);
  await (end === "dies" ? dies() : breaks());
  expect(c.value).toBe("unknown");
  expect(said()).toEqual([NOTICE.unknown]);
  await inStatus(null);
  expect(c.value, "a status without a preview takes nothing back").toBe("unknown");
  await inStatus(v + 1); await announce(v + 1);
  expect(c.value, "asked for again").toBe("waits");
  await arrives(40);
  expect(c.value).toBe("beside");
  expect(said()).toEqual([NOTICE.unknown, NOTICE.beside]);
  // the failure is over: neither the next version nor the next load has it
  await announce(v + 2); await inStatus(v + 2);
  expect(c.value).toBe("waits");
  await breaks();
  messages.value = [];
  await inStatus(null); await show({ program_id: `q${n}`, active_file: "/same.ngc" });
  expect(c.value, "the same file loaded anew").toBe("waits");
  await announce(1, `q${n}`); await inStatus(1, `q${n}`);
  expect(c.value).toBe("waits");
  expect(said()).toEqual([]);
  await arrives(10);
  expect(c.value).toBe("within");
  handleViewerGcode({ data: null });
  await show({ program_id: null, active_file: "" });
  expect(c.value).toBe("none");
  vi.unstubAllGlobals();
});

it("a failure older than what the status names waits; the shown path decoded again and failing stays the path", async () => {
  viewerGcode.value = path(10, { publishedVersion: 4 });
  const c = scope.run(() => useCoverage(() => surfaceMap.value))!;
  previewJob.value = { programId: `p${n}`, version: 5, failed: true };
  await inStatus(6);
  expect(c.value).toBe("waits");
  previewJob.value = { programId: `p${n}`, version: 4, failed: true };
  await inStatus(4);
  expect(c.value).toBe("within");
});
