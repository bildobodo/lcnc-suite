"""checks-through: the unit / pytest mutations, each IN PLACE, its guard run,
the file restored. Run from the worktree root:
    lcnc-gateway/.venv/bin/python3 /home/cnc/claude-work/checks/mutations_unit.py
Every line must read RED."""
import subprocess, sys
from pathlib import Path
W = Path("lcnc-webui/src/viewer/collisionWorker.ts"); TV = Path("lcnc-webui/src/ThreeViewer.vue")
VP = Path("lcnc-webui/src/viewerPerf.ts"); SS = Path("lcnc-webui/src/ws/statusStore.ts")
PP = Path("lcnc-webui/e2e/phaseProof.ts"); RC = Path("lcnc-gateway/settings_reconcile.py"); GW = Path("lcnc-gateway/gateway.py")
VT = lambda *f: ["npx", "vitest", "run", *f]
PY = lambda f, k=None: ["../lcnc-gateway/.venv/bin/python3", "-m", "pytest", f"../lcnc-gateway/{f}", "-q", "-x", "-p", "no:cacheprovider", *(["-k", k] if k else [])]
MUTS = [
 ("M8 setHold's default branch holds", W, 'if (why === "diag") h.pausedDiag = on;', 'if (why === "diag") h.pausedDiag = on; else if (on) h.pausedDiag = true;', VT("src/viewer/collisionWorker.test.ts")),
 ("M7 a product path posts diag (camera start)", TV, '  controls.addEventListener("change", requestRender);\n', '  controls.addEventListener("change", requestRender);\n  controls.addEventListener("start", () => { _colWorker?.postMessage({ pause: _colReqId, why: "diag" }); });\n', VT("src/viewer/sweepHoldSeam.test.ts")),
 ("M10 the re-parse pause restored (a product call of the seam's sender)", TV, '  const before = _hold.n;\n  const r = holdStep(_hold, e);', '  const before = _hold.n;\n  _colSetPaused(true);\n  const r = holdStep(_hold, e);', VT("src/viewer/sweepHoldSeam.test.ts")),
 ("M28 the model word without its shard", W, 'if (m.model) { self.postMessage({ id: m.id, model: m.model, shard: k }); return; }', 'if (m.model) { self.postMessage({ id: m.id, model: m.model }); return; }', VT("src/viewer/collisionWorker.test.ts")),
 ("compute end at a cancel", W, "if (slice.cancelled) { _contactRuns.delete(id); self.postMessage({ id, cancelled: true }); return; }", "if (slice.cancelled) { _contactRuns.delete(id); if (run.witness) self.postMessage({ id, computeEnd: { shard: run.witness.shard, gen: run.witness.gen, tick, instance: _instance } }); self.postMessage({ id, cancelled: true }); return; }", VT("src/viewer/collisionWorker.test.ts")),
 ("compute end at a park", W, "      run.lastSliceEnd = 0;   // parked time is no gap between slices\n", "      run.lastSliceEnd = 0;   // parked time is no gap between slices\n      if (run.witness) self.postMessage({ id, computeEnd: { shard: run.witness.shard, gen: run.witness.gen, tick: _tick, instance: _instance } });\n", VT("src/viewer/collisionWorker.test.ts")),
 ("J2 the driver's ticks on a counter of their own", VP, "  const tick = ++_tick, at = performance.now();", "  const g = globalThis as { __jTick?: number }; const tick = (g.__jTick = (g.__jTick ?? 0) + 1), at = performance.now();", VT("src/viewerPerf.test.ts")),
 ("M25 receipt gaps instead of recv - issue", PP, "const d = conf[k + 1]!.recv - issue.get(conf[k]!.tick)!;", "const d = conf[k + 1]!.recv - conf[k]!.recv;", VT("src/phaseProof.test.ts")),
 ("M26 the phase's edges unchecked", PP, ".filter(w => issue.has(w.tick) && issue.get(w.tick)! >= E && w.recv <= X)", ".filter(w => issue.has(w.tick))", VT("src/phaseProof.test.ts")),
 ("M27 no end received by X counts as computing", PP, "v.computingAtExit = mine.some(w => (issue.get(w.tick) ?? -Infinity) > X);", "v.computingAtExit = !(end && end.recv <= X);", VT("src/phaseProof.test.ts")),
 ("R516 C-A a tick before E in the end word ends the duty", PP, "if (end && end.recv < E) { v.finishedBefore = true; continue; }", "if (end && (end.recv < E || (issue.get(end.tick) ?? Infinity) < E)) { v.finishedBefore = true; continue; }", VT("src/phaseProof.test.ts")),
 ("the job's shards optional again", PP, "  for (const s of [...input.shards, ...words, ...ends]) {", "  for (const s of [...words, ...ends]) {", VT("src/phaseProof.test.ts")),
 ("R555 MT-I81 a replaced worker leaves the admission open", SS, "  // old connection's adopted status until the new one's open\n  noteConnectionEdge();\n", "  // old connection's adopted status until the new one's open\n", VT("src/lcncWs.admission.test.ts")),
 ("M15 the admission opens on a visible page alone", SS, "const qualifies = _pendingConn === _conn && typeof st.vis_epoch === \"number\" && st.vis_epoch === _visEpoch && !_pageHidden;", "const qualifies = !_pageHidden;", VT("src/ws/statusStore.test.ts")),
 ("M16 any adopted status opens it", SS, "const qualifies = _pendingConn === _conn && typeof st.vis_epoch === \"number\" && st.vis_epoch === _visEpoch && !_pageHidden;", "const qualifies = !!st;", VT("src/ws/statusStore.test.ts")),
 ("M17 the epoch not compared", SS, "const qualifies = _pendingConn === _conn && typeof st.vis_epoch === \"number\" && st.vis_epoch === _visEpoch && !_pageHidden;", "const qualifies = _pendingConn === _conn && typeof st.vis_epoch === \"number\" && !_pageHidden;", VT("src/ws/statusStore.test.ts")),
 ("the frame's connection not compared", SS, "const qualifies = _pendingConn === _conn && typeof st.vis_epoch === \"number\" && st.vis_epoch === _visEpoch && !_pageHidden;", "const qualifies = typeof st.vis_epoch === \"number\" && st.vis_epoch === _visEpoch && !_pageHidden;", VT("src/ws/statusStore.test.ts")),
 ("M22 the reconcile books at the enqueue (R555 MT-I80)", RC, "        if enqueue(msg, on_sent):\n", "        client.settings_sent = vj\n        client.settings_ver = v\n        if enqueue(msg, on_sent):\n", PY("test_settings_reconcile.py", "Helper")),
 ("M23 the store's version booked when it went out", RC, "            client.settings_sent = vj\n            client.settings_ver = v\n", "            client.settings_sent = vj\n            client.settings_ver = version()\n", PY("test_settings_reconcile.py", "Helper")),
 ("M24 a message every iteration", RC, "        if vj == client.settings_sent:\n            client.settings_ver = v\n            return \"none\"\n", "", PY("test_settings_reconcile.py", "Helper")),
 ("the reconcile before the connection's settings_init", RC, "    if (not client.device_bound or not client.settings_ready or client.settings_queued", "    if (not client.device_bound or client.settings_queued", PY("test_settings_reconcile.py", "Helper")),
 ("a failed read booked", RC, "            return \"retry\"\n", "            client.settings_ver = v\n            return \"retry\"\n", PY("test_settings_reconcile.py", "Helper")),
 ("R555 the init booked at the enqueue (gateway)", GW, "        _queue_settings(client, {\"type\": kind,", "        client.settings_sent = vj\n        client.settings_ver = v\n        client.settings_ready = True\n        _queue_settings(client, {\"type\": kind,", PY("test_settings_reconcile.py", "OneOrder")),
 ("R555 the init's view read outside the settings lock", GW, "    async with client.settings_lock:\n        v = _settings_store.version          # BEFORE the view", "    if True:\n        v = _settings_store.version          # BEFORE the view", PY("test_settings_reconcile.py", "reading_its_view")),
 ("R555 the outbox hook runs before the send", GW, "        on_sent = frame.pop(_OUTBOX_ON_SENT, None)\n", "        on_sent = frame.pop(_OUTBOX_ON_SENT, None)\n        if on_sent is not None:\n            on_sent()\n            on_sent = None\n", PY("test_settings_reconcile.py", "OneOrder")),
 ("R516 A / R555: a failed outbox send does not end the connection", GW, "        if end is not None and client.reader_live:\n            await end(why)\n", "", PY("test_settings_reconcile.py", "Terminal")),
 ("R555 a status send that gives up leaves the loop retrying (real uvicorn)", GW, "                        await _end_ws_connection(ws, client, client_id, _reader_task,\n                                                 _send_why or \"status send delivered nothing\")\n                        return\n", "                        pass\n", PY("test_ws_backpressure_end.py", "visible")),
 ("R555 the outbox sender's end removed (real uvicorn, hidden)", GW, "        if end is not None and client.reader_live:\n            await end(why)\n", "", PY("test_ws_backpressure_end.py", "hidden")),
 ("R516 A: the loop's break alone (no reader end)", GW, "        client.end_cancelled = True\n        reader_task.cancel(_END_CANCEL_MSG)", "        pass", PY("test_settings_reconcile.py", "Terminal")),
 ("R516 A: a closed outbox books and goes on", RC, "    await end_connection(\"settings could not be queued: the reply outbox is closed\")\n    return \"closed\"", "    return \"none\"", PY("test_settings_reconcile.py", "Helper")),
 ("M21 the reconcile behind the early continues", GW, "                    if await settings_reconcile(", "                    if current_link() is not None and _published is not None and await settings_reconcile(", PY("test_settings_reconcile.py", "r1 or r2")),
 ("R516 B: the epoch read at envelope time", GW, "vis_epoch=(_vis_epoch_sel if _vis_fresh and client.vis_epoch == _vis_epoch_sel else None),", "vis_epoch=client.vis_epoch,", PY("test_vis_epoch.py", "selected_before")),
 ("R516 B: the show boundary ignored", GW, "_vis_fresh = pub.poll_cycle > client.show_cycle", "_vis_fresh = True", PY("test_vis_epoch.py", "in_flight")),
 ("R516 B: a bool taken as an epoch", GW, "if epoch is not None and not (type(epoch) is int and epoch >= 0):", "if epoch is not None and not (isinstance(epoch, int) and epoch >= 0):", PY("test_vis_epoch.py", "reader_takes")),
]
def main():
    only = sys.argv[1:]
    for name, path, old, new, cmd in MUTS:
        if only and not any(o in name for o in only):
            continue
        src = path.read_text()
        if src.count(old) != 1:
            print(f"{'NOT APPLIED':12} {name} ({src.count(old)} matches)", flush=True); continue
        path.write_text(src.replace(old, new))
        try:
            r = subprocess.run(cmd, cwd="lcnc-webui", capture_output=True, text=True, timeout=900)
            print(f"{'RED' if r.returncode else 'GREEN (!)':12} {name}", flush=True)
        finally:
            path.write_text(src)
main()
