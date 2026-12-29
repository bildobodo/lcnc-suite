// Per-page bulk-read versions, data, pending request identities and load
// states. Command dispatch and navigation remain with their existing owners.
import { reactive, ref, watch } from "vue";
import { status, send, awaitReply, connected } from "./lcncWs";

export function usePageBulkReads() {
  /** ---------- Probe results from DEBUG EVAL messages ---------- */
  const probeResults = ref<Record<string, number> | null>(null);

  watch(status, (st) => {
    if (st?.probe_results && typeof st.probe_results === "object") {
      probeResults.value = st.probe_results;
    }
    // Surface map / comp grid are HTTP-fetched bulk channels carried across
    // every status frame (statusStore.noteBulkData). React on the VERSION EDGE,
    // not on presence: the values are now on every frame, so the old
    // presence-triggered `compGrid = null` would blank the grid mesh ~30×/s.
    //
    // Reacting to the edge also means an EMPTY result can clear the display.
    // The old `&& .length` guard existed because the value was wiped between
    // frames, which left an emptied probe-results.txt showing a stale surface.
    const bv = st?.bulk_versions;
    if (bv && bv.surface_points !== _lastSurfaceVersion) {
      _lastSurfaceVersion = bv.surface_points;
      surfacePoints.value = Array.isArray(st.surface_points) && st.surface_points.length
        ? st.surface_points : null;
      compGrid.value = null;   // grid belongs to the PREVIOUS points; new one lands in ~150 ms
      _lastGridVersion = bv.comp_grid;   // …so don't immediately re-apply the old one
    }
    if (bv && bv.comp_grid !== _lastGridVersion) {
      _lastGridVersion = bv.comp_grid;
      compGrid.value = (st.comp_grid && typeof st.comp_grid === "object") ? st.comp_grid : null;
    }
  });

  // Last bulk versions applied to the local refs — see the watcher above.
  let _lastSurfaceVersion: number | undefined;
  let _lastGridVersion: number | undefined;

  /** ---------- Surface map probe results ---------- */
  const surfacePoints = ref<[number, number, number][] | null>(null);
  /** ---------- Compensation grid (from compensation.py) ---------- */
  const compGrid = ref<{ x: number[]; y: number[]; zi: number[][]; method: number } | null>(null);

  // One state per channel (UI-10): the owner knows whether a request is in
  // flight, whether the answer was "nothing recorded yet" (a state, shown as
  // an empty state — never a toast) or a real failure (shown with the reason
  // and a Retry). Each request waits for ITS reply by req_id (#28): a newer
  // request supersedes an older one, whose late answer is dropped.
  type SurfaceLoad = "unknown" | "loading" | "empty" | "ready" | "error";
  const surfaceState = reactive({
    points: "unknown" as SurfaceLoad, pointsError: null as string | null,
    grid: "unknown" as SurfaceLoad, gridError: null as string | null,
  });
  let _probeReq: string | null = null;
  let _gridReq: string | null = null;
  /** How long a bulk read waits for its reply before it says so (a file read). */
  const BULK_REPLY_MS = 15_000;

  /** Why a bulk read ended without data: its refusal, the closed connection,
   *  or no reply in time — never a guessed "empty". */
  function bulkFailure(r: any): string {
    if (r) return r.error ?? "unknown error";
    return connected.value ? "no reply — Retry" : "connection lost";
  }

  function requestProbeResults() {
    const id = send({ cmd: "get_probe_results" });
    if (!id) return;
    _probeReq = id;
    surfaceState.points = "loading";
    void awaitReply(id, BULK_REPLY_MS).then((r) => {
      if (_probeReq !== id) return;             // superseded by a newer request
      _probeReq = null;
      if (r?.ok) {
        surfacePoints.value = Array.isArray(r.points) ? r.points : [];
        surfaceState.points = surfacePoints.value!.length ? "ready" : "empty";
        surfaceState.pointsError = null;
      } else {
        surfaceState.points = "error";
        surfaceState.pointsError = bulkFailure(r);
      }
    });
  }

  // Independent of the grid: a missing grid never blocks the points.
  function requestCompGrid() {
    const id = send({ cmd: "get_comp_grid" });
    if (!id) return;
    _gridReq = id;
    surfaceState.grid = "loading";
    void awaitReply(id, BULK_REPLY_MS).then((r) => {
      if (_gridReq !== id) return;              // superseded by a newer request
      _gridReq = null;
      if (r?.ok) {
        compGrid.value = r.comp_grid ?? null;
        surfaceState.grid = r.comp_grid ? "ready" : "empty";
        surfaceState.gridError = null;
      } else {
        surfaceState.grid = "error";
        surfaceState.gridError = bulkFailure(r);
      }
    });
  }

  return { probeResults, surfacePoints, compGrid, surfaceState, requestProbeResults, requestCompGrid };
}
