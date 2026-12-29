import type { ViewerGcode } from "../lcncWs";
import { timeSpan } from "../viewerPerf";

interface PartFrameClientDeps {
  viewerGcode: Readonly<{ value: ViewerGcode | null }>;
  isUnmounted(): boolean;
  _pfOnReply(ev: MessageEvent): void;
  _applyProgrammed(g: ViewerGcode): void;
}

// Transport and resident buffers of one mounted viewer. Request identity,
// bake anchor and display policy stay together in the viewer's coordinator.
export function createPartFrameClient(deps: PartFrameClientDeps) {
  const { viewerGcode, isUnmounted, _pfOnReply, _applyProgrammed } = deps;
  let _pfWorker: Worker | null = null;
  // Resident-payload bookkeeping (item 7, 2026-09-05): which ViewerGcode the
  // worker currently holds, and its id on the wire. A transform request
  // carries only the terms; the streams cross once per program.
  let _pfLoadedFor: ViewerGcode | null = null;
  let _pfPayloadId = 0;
  // Test seam (__viewerDiag.holdPartFrameReplies): replies queued until released.
  let _pfHoldReplies = false;
  // Test seam (__viewerDiag.failNextPartFrameReply): the next reply is a failure.
  let _pfFailNext = false;
  const _pfHeldReplies: MessageEvent[] = [];

  function _pfGetWorker(): Worker {
    if (!_pfWorker) {
      if (isUnmounted()) console.error("[partFrame] a worker asked for after the viewer's teardown (VP-I133)");
      _pfWorker = new Worker(new URL("./partFrameWorker.ts", import.meta.url), { type: "module" });
      _pfWorker.onmessage = (ev: MessageEvent) => {
        if (_pfHoldReplies) { _pfHeldReplies.push(ev); return; }
        if (_pfFailNext) {
          _pfFailNext = false;
          _pfOnReply({ data: { id: (ev.data as { id: number }).id, error: "test seam: transform failed" } } as MessageEvent);
          return;
        }
        _pfOnReply(ev);
      };
      _pfWorker.onerror = (ev) => {
        console.error("[partFrame] worker error — programmed preview used:", ev.message);
        if (viewerGcode.value) _applyProgrammed(viewerGcode.value);
      };
    }
    return _pfWorker;
  }
  /** Ship the streams to the worker ONCE per program (or per recreated
   *  worker). Copies: the transfer must not detach viewerGcode's raw buffers —
   *  they are still read by the programmed-mode path and the sweep. */
  function _pfEnsureLoaded(w: Worker, g: ViewerGcode) {
    timeSpan("pf_load", () => _pfEnsureLoadedNow(w, g));
  }
  function _pfEnsureLoadedNow(w: Worker, g: ViewerGcode) {
    if (_pfLoadedFor === g) return;
    const fp = g.feedPos ?? new Float32Array(0);
    const fa = g.feedAbc && g.feedAbc.length === fp.length ? g.feedAbc : new Float32Array(fp.length);
    const fl = g.feed_lines instanceof Uint32Array ? g.feed_lines : undefined;
    const rp = g.rapidPos ?? new Float32Array(0);
    const ra = g.rapidAbc && g.rapidAbc.length === rp.length ? g.rapidAbc : new Float32Array(rp.length);
    const feed = { pos: fp.slice(), abc: fa.slice(), lines: fl?.slice(), breaks: g.feedBreaks?.slice(),
                   mode: g.feedMode?.slice(), frame: g.feedFrame?.slice(), frames: g.kinsFrames,
                   wcs: g.feedWcs?.slice(), src: g.feedSrc?.slice(), tlo: g.feedTlo?.slice(),
                   outside: g.feedOutside?.slice() };
    const rapid = { pos: rp.slice(), abc: ra.slice(), breaks: g.rapidBreaks?.slice(),
                    mode: g.rapidMode?.slice(), frame: g.rapidFrame?.slice(), frames: g.kinsFrames,
                    wcs: g.rapidWcs?.slice(), src: g.rapidSrc?.slice(), tlo: g.rapidTlo?.slice(),
                    outside: g.rapidOutside?.slice() };
    const transfer: ArrayBuffer[] = [
      feed.pos.buffer as ArrayBuffer, feed.abc.buffer as ArrayBuffer,
      rapid.pos.buffer as ArrayBuffer, rapid.abc.buffer as ArrayBuffer,
    ];
    for (const a of [feed.lines, feed.breaks, rapid.breaks, feed.mode, rapid.mode, feed.frame, rapid.frame,
                     feed.wcs, rapid.wcs, feed.src, rapid.src, feed.tlo, rapid.tlo, feed.outside, rapid.outside]) {
      if (a) transfer.push(a.buffer as ArrayBuffer);
    }
    _pfPayloadId++;
    w.postMessage({ op: "load", payloadId: _pfPayloadId, streams: { feed, rapid } }, transfer);
    _pfLoadedFor = g;
  }


  function prepare(g: ViewerGcode): Pick<Worker, "postMessage"> {
    const w = _pfGetWorker();
    _pfEnsureLoaded(w, g);
    return w;
  }

  function releasePartFrameReplies() {
    const q = _pfHeldReplies.splice(0);
    for (const ev of q) _pfOnReply(ev);
    return q.length;
  }

  function clearHeldReplies() { _pfHeldReplies.length = 0; }

  function dispose() {
    _pfWorker?.terminate();
    _pfWorker = null;
    _pfLoadedFor = null;
  }

  return {
    prepare, releasePartFrameReplies, clearHeldReplies, dispose,
    get payloadId() { return _pfPayloadId; },
    invalidatePayload: () => { _pfLoadedFor = null; },
    holdPartFrameReplies: (on: boolean) => { _pfHoldReplies = on; },
    failNextPartFrameReply: () => { _pfFailNext = true; },
    heldPartFrameReplies: () => _pfHeldReplies.length,
  };
}
