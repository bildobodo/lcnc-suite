"""The guided acceptance's mutations (product telemetry and evaluators), each
IN PLACE, its guard run, the file restored. Run from the worktree root:
    lcnc-gateway/.venv/bin/python3 /home/cnc/claude-work/checks/guided/mutations_guided.py [name-filter…]
Every line must read RED."""
import subprocess
import sys
from pathlib import Path

GM = Path("lcnc-webui/src/guidedMarks.ts"); AT = Path("lcnc-webui/src/actionTelemetry.ts")
CW = Path("lcnc-webui/src/viewer/collisionWorker.ts"); CP = Path("lcnc-webui/src/viewer/collisionProgress.ts")
VP = Path("lcnc-webui/src/viewerPerf.ts"); WS = Path("lcnc-webui/src/lcncWs.ts"); TV = Path("lcnc-webui/src/ThreeViewer.vue")
G = Path("/home/cnc/claude-work/checks/guided")
GC = G / "guided_clock.py"; GR = G / "guided_report.py"; CG = G / "checks_guided.py"
VT = lambda *f: (["npx", "vitest", "run", *f], "lcnc-webui")
PYT = lambda *k: (["/home/cnc/lcnc-suite-checks/lcnc-gateway/.venv/bin/python3", "-m", "pytest", "-q", "-x",
                   "-p", "no:cacheprovider", str(G / "test_guided.py"), *(["-k", k[0]] if k else [])], str(G))
DRV = lambda *k: (["/home/cnc/lcnc-suite-checks/lcnc-gateway/.venv/bin/python3", "-m", "pytest", "-q", "-x",
                   "-p", "no:cacheprovider", str(G / "test_checks_guided.py"), *(["-k", k[0]] if k else [])], str(G))

# (name, file, [(old, new), …], guard)
MUTS = [
    ("P1 a mark on Date.now", GM, [("  return performance.timeOrigin + now;", "  return Date.now() + 0 * now;")],
     VT("src/guidedMarks.test.ts")),
    ("P2 a held press is a change", GM, [('  _g = newGesture("pointer", t);\n', '  _g = newGesture("pointer", t);\n  recordChange(_g, t);\n')],
     VT("src/guidedMarks.test.ts")),
    ("P3 disjoint gestures merged into one", GM, [("    if (_wheel && _wheel.end !== null && g.start - _wheel.end <= WHEEL_SERIES_MS) {",
                                                    "    if (_wheel && _wheel.end !== null) {"),
                                                   ("  if (_sync) {", "  if (true) {")],
     VT("src/guidedMarks.test.ts")),
    ("P4 a change outside a gesture counted", GM, [("  if (!g) { _stray++; return; }", "  if (!g) { noteCameraStart(t); noteCameraChange(t); return; }")],
     VT("src/guidedMarks.test.ts")),
    ("P5 a status without the effect taken as t_status", AT,
     [("      if (rec.t_status !== null || !showsEffect(rec.action, st)) continue;", "      if (rec.t_status !== null) continue;")],
     VT("src/actionTelemetry.test.ts")),
    ("P6 t_down from the handler, not the event", AT, [("t_down: pageClock(e.timeStamp)", "t_down: pageClock()")],
     VT("src/actionTelemetry.test.ts")),
    ("P7 the prev publication not the one before", AT, [("if (p.gen < gen && (!prev || p.gen > prev.gen)) prev = p;", "if (p.gen <= gen && (!prev || p.gen > prev.gen)) prev = p;")],
     VT("src/actionTelemetry.test.ts")),
    ("P8 an unguarded action sink", AT, [("  try { emitTelemetry(\"action\", {", "  { emitTelemetry(\"action\", {"),
                                         ("  }); } catch { /* telemetry only */ }\n}", "  }); }\n}")],
     VT("src/lcncWs.action.test.ts")),
    ("P9 an action's sent not asked for", WS, [("                             action ? req_id : undefined, action);", "                             undefined, false);")],
     VT("src/lcncWs.action.test.ts")),
    ("P10 the coordinator posts a shard's word only on a new minimum", CW,
     [("  if (m.word) { self.postMessage({ id: m.id, word: { ...m.word, shard: k } }); return; }",
       "  if (m.word) { const r = _poolRun; if (!r || m.word.progress < Math.min(...r.progress)) self.postMessage({ id: m.id, word: { ...m.word, shard: k } }); return; }")],
     VT("src/viewer/collisionWorker.test.ts")),
    ("P11 a clock exchange counts as a word", CW, [("    const reply: ClkReply = { n: d.clk, instance: _instance, w: _clockNow(), shard: null };",
                                                     "    _wseq++;\n    const reply: ClkReply = { n: d.clk, instance: _instance, w: _clockNow(), shard: null };")],
     VT("src/viewer/collisionWorker.test.ts")),
    ("P12 a cancelled slice says computing", CW, [("      if (slice.cancelled) { _contactRuns.delete(id); postWord(run, \"cancelled\");",
                                                    "      if (slice.cancelled) { _contactRuns.delete(id); postWord(run, \"computing\");")],
     VT("src/viewer/collisionWorker.test.ts")),
    ("P13 a row repeats old words", CP, [("      r.pending.words = [];\n      r.expectNew = false;", "      r.expectNew = false;")],
     VT("src/viewer/collisionProgress.test.ts")),
    ("P14 an answer of an unknown exchange binds", CP, [("    if (p0 === undefined || typeof reply.instance !== \"string\") { this.clkUnmatched++; return; }",
                                                          "    if (typeof reply.instance !== \"string\") { this.clkUnmatched++; return; }")],
     VT("src/viewer/collisionProgress.test.ts")),
    ("P15 a contradiction narrows instead of restarting", CP, [("    if (lo > r.u || hi < r.l) { r.conflicts++; r.gen++; r.l = lo; r.u = hi; return; }", "")],
     VT("src/viewer/collisionProgress.test.ts")),
    ("P16 the relation's generation not moved by a new worker", VP, [("  _clkL = -Infinity; _clkU = Infinity; _clkValid = false;\n  _clkGen++;",
                                                                       "  _clkL = -Infinity; _clkU = Infinity; _clkValid = false;")],
     VT("src/viewerPerf.test.ts")),
    ("P17 a word goes through the publisher", TV, [("      if (m.word) { _colProgress.noteWord(m.id, m.word); return; }\n", "")],
     VT("src/viewer/checkWiring.test.ts")),
    # ── the evaluators ──
    ("E1 later pairs narrow the relation (R564)", GC, [("        if not rel.overlaps(*p[\"_theta\"]):",
                                                        "        rel = Relation(max(rel.lo, p[\"_theta\"][0]), min(rel.hi, p[\"_theta\"][1]), rel.n + 1)\n        if rel.lo > rel.hi:")],
     PYT("r564")),
    ("E2 a step at its receipt, not its source time (R564 backlog)", GR, [("        entry_step = next((w for w in steps if entry <= w[\"src\"][0] and w[\"src\"][1] <= entry + gap_ms), None)",
                                                                           "        entry_step = next((w for w in steps if entry <= w[\"rx\"] <= entry + gap_ms), None)")],
     PYT("backlog")),
    ("E3 any later word is the follow-up (no X + 1 s)", GR, [("        follow = next((w for w in steps if exit_ < w[\"src\"][0] and w[\"src\"][1] <= exit_ + gap_ms), None)",
                                                               "        follow = next((w for w in steps if exit_ < w[\"src\"][0]), None)")],
     PYT("follow_up_only")),
    ("E4 a stall in a camera gap filtered out (R564)", GR, [("    vp = visible_page({\"wall_entry\": entry, \"wall_exit\": exit_}, perf, rows.get(\"stall\", []), [])",
                                                              "    _g = w.get(\"gaps_ms\", [])\n    vp = visible_page({\"wall_entry\": entry, \"wall_exit\": exit_}, perf, [s for s in rows.get(\"stall\", []) if not any(g[\"from\"] <= s[\"win_start\"] and s[\"win_end\"] <= g[\"to\"] for g in _g)], [])")],
     PYT("stall_in_the_gap")),
    ("E5 the delivery age's lower bound alone (R565)", GC, [("    if age[1] <= bound:\n        return \"within\"\n    return \"unclear\"",
                                                             "    return \"within\"")],
     PYT("three_classes")),
    ("E6 the idle reference blind to the mark counter", GR, [("        return (ma.get(\"seq\") == mb.get(\"seq\") and ", "        return (True and ")],
     PYT("anything_in_the_middle")),
    ("E7 the effect's own publication as the recording bound", GR, [("            lo_page = gc.gateway_to_page(st[\"prev_t_pub_ms\"], b.relation)",
                                                                      "            lo_page = gc.gateway_to_page(st[\"t_pub_ms\"], b.relation)")],
     PYT("TestActions")),
    ("E8 a foreign page's rows taken", GR, [("        if tag.startswith(\"browser.\") and r.get(\"page\") == page:", "        if tag.startswith(\"browser.\"):")],
     PYT("foreign")),
    ("E9 a gateway restart unseen", GC, [("    if len(pids) > 1:\n", "    if False:\n")], PYT("restart")),
    ("E10 a relation from exchanges after the entry", GC, [("                 and e[\"p1\"] <= entry), key=lambda e: e[\"p1\"])",
                                                           "                 ), key=lambda e: e[\"p1\"])")],
     PYT("later_exchange_admits_nothing")),
    ("E11 the camera window from its change intervals", GR, [("    window = (min(g[\"start\"] for g in gs), max(g[\"end\"] for g in gs))",
                                                              "    window = (ivs[0][0], ivs[-1][1]) if ivs else (min(g[\"start\"] for g in gs), max(g[\"end\"] for g in gs))")],
     PYT("whole_attempt")),
    ("E12 a baseline with the simulation on taken as a baseline", GR, [("    if not rows or states != {want}:", "    if not rows:")],
     PYT("TestSimState")),
    ("E13 a superseded check's end word counts as a second request", GR,
     [("    reqs = sorted({w[\"id\"] for w in inside if w[\"state\"] == \"computing\"})", "    reqs = sorted({w[\"id\"] for w in inside})")],
     PYT("cancelled_idle_check")),
    ("E14 the watchdog bound without its own records", GR,
     [("    if not inside or inside[0] > pe[0] + 3000 or inside[-1] < pe[1] - 3000 or (holes and max(holes) > 3000):", "    if False:")],
     PYT("without_the_watchdog")),
    ("E15 a watchdog gap placed at its read alone", GR,
     [("        cls, page = gc.place(l[\"t_prev\"] - gap, l[\"t_read\"], rel, entry, exit_)", "        cls, page = gc.place(l[\"t_read\"], l[\"t_read\"], rel, entry, exit_)")],
     PYT("TestWatchdog")),
    # ── the driver ──
    ("D1 the driver stays armed after its start", CG, [("                if not self.gw.error:\n                    self.gw.request(\"arm\", armed=False)        # a disarm is always sent (also on a trip)",
                                                         "                pass")],
     DRV("willing")),
    ("D2 a step confirmed by its prompt's send", CG, [("            ok = run(rec)\n", "            ok = run(rec) or True\n")], DRV("refused_prompt")),
    ("D3 no backstop abort", CG, [("                self.backstop_abort(\"the run did not end by the operator's Abort\")", "                pass")],
     DRV("backstop")),
    ("D4 the guard blind to another armed client", CG, [("            if others > 0:", "            if False:")], DRV("another_client")),
    ("D5 a trip admits sends", CG, [("        if self.gw.safety_trip is not None:\n            return \"a safety trip waits\"\n", "")], DRV("trip")),
    ("D7 the backstop arms first (on a trip: more than abort and disarm)", CG,
     [("        try:\n            self.gw.request(\"abort\")", "        try:\n            self.gw.request(\"arm\", armed=True)\n            self.gw.request(\"abort\")")],
     DRV("trip")),
    ("D8 no grace after the driver's own disarm", CG,
     [("            own = 1 if self.armed or self.clock() - self.disarmed_at < OWN_GRACE_S else 0", "            own = 1 if self.armed else 0")],
     DRV("own_disarm")),
    ("D9 a trackpad scroll never starts a camera attempt", CG,
     [("            started = self.wait_for(lambda: first_start() or first_wheel(), self.t[\"camera_start\"])",
       "            started = self.wait_for(first_start, self.t[\"camera_start\"])")],
     DRV("trackpad")),
    ("E16 the driver's notes evaluated as phases", GR,
     [("        if step.get(\"kind\") not in PHASE_KINDS + (\"action\",):", "        if step.get(\"kind\") is None:")],
     DRV("goes_through_the_report")),
    ("D6 two live pages: the first taken", Path("/home/cnc/claude-work/checks/guided/guided_report.py"),
     [("    if len(live) > 1:\n        return {\"ok\": False", "    if False:\n        return {\"ok\": False")], DRV("two_pages")),
]


def main():
    only = sys.argv[1:]
    root = Path.cwd()
    for name, path, edits, (cmd, cwd) in MUTS:
        if only and not any(o in name for o in only):
            continue
        p = path if path.is_absolute() else root / path
        src = p.read_text()
        bad = [o for o, _ in edits if src.count(o) != 1]
        if bad:
            print(f"{'NOT APPLIED':12} {name} ({[src.count(o) for o, _ in edits]} matches)", flush=True)
            continue
        mut = src
        for o, n in edits:
            mut = mut.replace(o, n)
        p.write_text(mut)
        try:
            r = subprocess.run(cmd, cwd=cwd if Path(cwd).is_absolute() else root / cwd, capture_output=True, text=True, timeout=900)
            print(f"{'RED' if r.returncode else 'GREEN (!)':12} {name}", flush=True)
        finally:
            p.write_text(src)


if __name__ == "__main__":
    main()
