import type { ViewerInit } from "../lcncWs";
import type { PartFrameMachine } from "./partFrame";
import type { ReachInfo } from "./reachEnvelope";

interface ReachControllerDeps {
  viewerInit: Readonly<{ value: ViewerInit | null }>;
  _pv: Readonly<{ toolOffset: number[] | null }>;
  _pfMachine(init: ViewerInit): PartFrameMachine;
  _jointLimitsPlain(): (number[] | null)[] | null;
  isOn(): boolean;
  _reachBuildMeshes(): void;
  requestRender(): void;
}

// One mounted viewer's reach requests, cached reply and debounce. Scene
// objects remain with the viewer that creates and disposes their geometry.
export function createReachController(deps: ReachControllerDeps) {
  const { viewerInit, _pv, _pfMachine, _jointLimitsPlain, isOn, _reachBuildMeshes, requestRender } = deps;
  let _reachWorker: Worker | null = null;
  let _reachReqId = 0;
  let _reachInjected = false;               // __viewerDiag.setReachSoup took over (tests only)
  let _reachKey = "";                       // inputs the cached data was computed from
  let _reachPendingKey = "";
  let _reachData: { roomLines: Float32Array; partLines: Float32Array | null; info: ReachInfo } | null = null;
  let _reachTimer: ReturnType<typeof setTimeout> | undefined;

  function _reachInputsKey(): string | null {
    const init = viewerInit.value;
    const lim = _jointLimitsPlain();
    if (!init || !lim) return null;
    return JSON.stringify({ l: lim, t: _pv.toolOffset ?? [], m: _pfMachine(init) });
  }

  function _reachGetWorker(): Worker {
    if (!_reachWorker) {
      _reachWorker = new Worker(new URL("./reachWorker.ts", import.meta.url), { type: "module" });
      _reachWorker.onmessage = (ev: MessageEvent) => {
        const m = ev.data as { id: number; error?: string; roomLines?: Float32Array; partLines?: Float32Array | null; info?: ReachInfo };
        if (m.id !== _reachReqId || _reachInjected) return;   // superseded
        // The inputs went on while it was computed (the change waits out its
        // 500 ms): drawn, it would be the outline of a machine that is gone.
        if (_reachPendingKey !== _reachInputsKey()) { _reachDrop(); _reachSchedule(); return; }
        if (m.error || !m.roomLines || !m.info) {
          console.error("[reach] envelope not computed:", m.error ?? "empty reply");
          _reachData = null; _reachKey = "";
          _reachBuildMeshes();
          return;
        }
        _reachData = { roomLines: m.roomLines, partLines: m.partLines ?? null, info: m.info };
        _reachKey = _reachPendingKey;
        console.info(`[reach] envelope: ${m.info.samples} tilt samples × ${m.info.corners} corners, ${m.info.hullFaces} hull faces, part sweep ${m.partLines ? "yes" : "no"}, ${m.info.ms} ms`
          + (m.info.notes.length ? ` — notes: ${m.info.notes.join("; ")}` : ""));
        _reachBuildMeshes();
        requestRender();
      };
      _reachWorker.onerror = (ev) => { console.error("[reach] worker error:", ev.message); };
    }
    return _reachWorker;
  }

  /** What is under way is not wanted any more: its reply is not taken, and the
   *  same inputs may be asked for again. */
  function _reachDrop() { _reachReqId++; _reachPendingKey = ""; }

  function _reachSchedule() {
    if (!isOn()) return;
    clearTimeout(_reachTimer);
    _reachTimer = setTimeout(_reachRequest, 500);
  }

  /** Compute (or re-hang the cached) envelope for the current inputs. */
  function _reachRequest() {
    if (!isOn()) return;
    if (_reachInjected) { _reachBuildMeshes(); return; }
    const key = _reachInputsKey();
    if (!key) {
      // No limits yet (or no model): nothing honest to draw. Says so once per
      // distinct situation through the empty scene, not a stale shape.
      _reachDrop();
      if (_reachData) { _reachData = null; _reachKey = ""; _reachBuildMeshes(); }
      return;
    }
    if (key === _reachKey && _reachData) { _reachDrop(); _reachBuildMeshes(); return; }
    if (key === _reachPendingKey && _reachReqId > 0 && !_reachData) return;   // already in flight
    const init = viewerInit.value!;
    const id = ++_reachReqId;
    _reachPendingKey = key;
    try {
      _reachGetWorker().postMessage({ id, machine: _pfMachine(init), jointLimits: _jointLimitsPlain(), tlo: [...(_pv.toolOffset ?? [])] });
    } catch (err) {
      console.error("[reach] request failed:", err);
    }
  }

  function setReachSoup(room: number[]) {
    // The injected soup OWNS the reach outline from now on: neither a
    // worker reply in flight nor a later request (a limits or tool
    // change, a rebuild) replaces it — one did, under gate load
    // (2026-10-05). Never set outside this seam.
    _reachInjected = true;
    _reachReqId++;
    _reachData = { roomLines: Float32Array.from(room), partLines: null,
      info: { samples: 0, corners: 0, hullFaces: 0, notes: ["test seam"], ms: 0 } };
    _reachKey = _reachInputsKey() ?? "";
    _reachBuildMeshes();
  }

  function dispose() {
    clearTimeout(_reachTimer);
    _reachWorker?.terminate();
    _reachWorker = null;
  }

  return {
    _reachRequest, _reachSchedule, setReachSoup, dispose,
    get _reachData() { return _reachData; },
  };
}
