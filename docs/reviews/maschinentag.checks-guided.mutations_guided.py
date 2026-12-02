"""The guided acceptance's mutations (product telemetry and evaluators), each
IN PLACE, its guard run, the file restored. Run from the worktree root:
    lcnc-gateway/.venv/bin/python3 /home/cnc/claude-work/checks/guided/mutations_guided.py [name-filter…]
Every line must read RED."""
import os
import shutil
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
DRV_GR = lambda *k: (["/home/cnc/lcnc-suite-checks/lcnc-gateway/.venv/bin/python3", "-m", "pytest", "-q", "-x",
                      "-p", "no:cacheprovider", str(G / "test_guided.py"), *(["-k", k[0]] if k else [])], str(G))
DRV = lambda *k: (["/home/cnc/lcnc-suite-checks/lcnc-gateway/.venv/bin/python3", "-m", "pytest", "-q", "-x",
                   "-p", "no:cacheprovider", str(G / "test_checks_guided.py"), *(["-k", k[0]] if k else [])], str(G))

# a Playwright guard: the build first (the e2e serves dist); run ONLY under the heavy lock
PWB = lambda grep: (["bash", "-c", "npm run build >/dev/null 2>&1 && npx playwright test e2e/collisions.viewer.spec.ts "
                     f"-g '{grep}' --workers=1 --retries=0 --reporter=line"], "lcnc-webui")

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
     [("      if (!showsEffect(rec.action, st) || !runMatches(rec.action, rec.run, run)) continue;",
       "      if (!runMatches(rec.action, rec.run, run)) continue;")],
     VT("src/actionTelemetry.test.ts")),
    ("P6 t_down from the handler, not the event", AT, [("t_down: pageClock(e.timeStamp)", "t_down: pageClock()")],
     VT("src/actionTelemetry.test.ts")),
    ("P7 the prev publication not the one before", AT, [("if (p.gen < gen && (!prev || p.gen > prev.gen)) prev = p;", "if (p.gen <= gen && (!prev || p.gen > prev.gen)) prev = p;")],
     VT("src/actionTelemetry.test.ts")),
    ("P8 an unguarded action sink", AT, [("  try { emitTelemetry(\"action\", {", "  { emitTelemetry(\"action\", {"),
                                         ("  }); } catch { /* telemetry only */ }\n}", "  }); }\n}")],
     VT("src/lcncWs.action.test.ts")),
    ("P18 MT-I84 the press guessed by time, not the dispatching gesture", AT,
     [("    const press = d ? pressOf(d, action) : null;",
       "    const press = [..._presses].reverse().find(p => p.action === action && !p.bound) ?? null;")],
     VT("src/actionTelemetry.test.ts")),
    ("P19 MT-I84 a decided row emitted before the hold's release", AT,
     [("  if (rec.press && rec.press.t_up === null) {\n    rec.timer = setTimeout(() => emitRec(rec, outcome, \"missing\"), RELEASE_WAIT_MS);\n    return;\n  }",
       "")],
     VT("src/actionTelemetry.test.ts")),
    ("P20 MT-I84 another run's status taken as the effect", AT,
     [("export function runMatches(action: ActionName, atFire: RunLike | null, now: RunLike | null): boolean {",
       "export function runMatches(action: ActionName, atFire: RunLike | null, now: RunLike | null): boolean {\n  if (action !== \"start\") return true;")],
     VT("src/actionTelemetry.test.ts")),
    ("P21 MT-I84 a publication received before the fire taken", AT,
     [("      if (rec.gen_received_at_fire !== null && gen <= rec.gen_received_at_fire) continue;   // published before the fire\n", "")],
     VT("src/actionTelemetry.test.ts")),
    ("P22 MT-I84 the connection not compared", AT,
     [("      if (rec.decided !== null || gen === null || conn !== rec.conn) continue;", "      if (rec.decided !== null || gen === null) continue;")],
     VT("src/actionTelemetry.test.ts")),
    ("P23 MT-I84 MachineBtn's click without its gesture", Path("lcnc-webui/src/MachineBtn.vue"),
     [("      dispatchFromControl(e, () => {\n        if (Array.isArray(orig))", "      ((_e: unknown, f: () => void) => f())(e, () => {\n        if (Array.isArray(orig))")],
     VT("src/MachineBtn.dispatch.test.ts")),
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
    ("E7 the effect bound to the tap, not the fire (R566 MT-I84)", GR,
     [("                classes.append(\"yes\" if lo[0] > tf else \"OPEN\" if lo[1] > tf else \"no\")",
       "                classes.append(\"yes\" if lo[0] > a[\"t_down\"] else \"OPEN\" if lo[1] > a[\"t_down\"] else \"no\")")],
     PYT("published_before_the_fire")),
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
    ("E15 a watchdog gap placed at its read alone", GR,
     [("            cls, page = gc.place(prev[\"t_before\"] - gap, r[\"t_after\"], rel, entry, exit_)",
       "            cls, page = gc.place(r[\"t_after\"], r[\"t_after\"], rel, entry, exit_)")],
     PYT("reaches_into_the_phase")),
    ("E17 MT-I85 a worker exchange straddling the entry skipped", GC,
     [("        if not (e[\"p1\"] > entry and e[\"p0\"] <= until):", "        if not (e[\"p0\"] > entry and e[\"p0\"] <= until):")],
     PYT("straddles_the_entry")),
    ("E18 MT-I85 a gateway pair straddling the entry skipped", GC,
     [("    later = [p for p in pairs if id(p) not in used and p[\"_page\"][1] >= lo_w and p[\"_page\"][0] <= hi_w]",
       "    later = [p for p in pairs if p[\"_page\"][0] > entry and p[\"_page\"][0] <= hi_w]")],
     PYT("pair_straddling")),
    ("E19 MT-I86 gesture parts taken without their completeness", GR,
     [("    bad = [f\"gesture {g['gesture']}: {'; '.join(g['incomplete'])}\" for g in gs if g[\"incomplete\"]]", "    bad = []")],
     PYT("real_split_gesture")),
    ("E20 MT-I86 the expected set not enforced (all([]))", GR,
     [("    whole = len(verdicts) == k and len(proven) == k                    # never all([]) on an empty set",
       "    whole = all(v == \"OK\" for v in verdicts)"),
      ("    if want is None or len(slots) != k or sorted(idx, key=lambda x: -1 if x is None else x) != want or len(set(insts)) != len(insts):",
       "    if False:")],
     PYT("k2_with")),
    ("E21 MT-I86 a lost mark row unseen", GR,
     [("    return [n for n in range(s0 + 1, s1 + 1) if n not in got]", "    return []")],
     PYT("lost_mark_row")),
    ("E22 MT-I84 an action row's mandatory fields not required", GR,
     [("    if missing:\n        reasons.append(f\"missing {missing}\")", "    if False:\n        reasons.append(f\"missing {missing}\")")],
     PYT("effect_stamp")),
    ("E23 MT-I84 the report falls back to every action of the page", GR,
     [("    mine = [a for a in rows.get(\"action\", []) if step.get(\"req_id\") is not None and a.get(\"req_id\") == step[\"req_id\"]]",
       "    mine = [a for a in rows.get(\"action\", []) if a.get(\"action\") == step.get(\"action\")][:1]")],
     PYT("exactly_the_steps_request")),
    ("E24 R567 a gap line of the log no longer reported", GR,
     [("    if gaps:\n        return {\"status\": \"GAPS\", \"gaps\": gaps}", "    if False:\n        return {\"status\": \"GAPS\", \"gaps\": gaps}")],
     PYT("TestWatchdog or swallowed_gap_write")),
    ("E27 MT-I89 a run phase without a RUN check of the started run", GR,
     [("                                 run={\"run_gen_run\": run_checks_of(rows), \"run_id\": step.get(\"run_id\")} if run_phase else None)",
       "                                 run=None)")],
     PYT("idle_check_is_no_run_load or another_runs_check")),
    ("E28 MT-I89 the run's running through the window unchecked", GR,
     [("        if why:\n            problems.append(f\"the run through the window: {why}\")", "        pass")],
     PYT("not_proven_running_through or no_run_identity")),
    ("E29 R567 the valid action's latency from the first raw adoption", GR,
     [("                out[\"ms\"][\"fire_to_status_adopted\"] = d(o.get(\"t\"), tf)",
       "                out[\"ms\"][\"fire_to_status_adopted\"] = d(a.get(\"t_status\"), tf)")],
     PYT("selected_observations")),
    ("E30 R567 a positive bound after an earlier written line", GR,
     [("    # no gap line: never a bound — the reason names what else is missing too\n",
       "    if any(r.get(\"lines\") for r in reads):\n        return {\"status\": \"bound\", \"statement\": \"every gap < 201 ms\"}\n")],
     PYT("swallowed_gap_write or earlier_written_line")),
    ("E31 R567 an unread gateway log taken as no events", GR,
     [("    events = gateway_events(trace, hb_lines) if hb_lines is not None else None",
       "    events = gateway_events(trace, hb_lines or [])")],
     PYT("agree_on_identical_sources")),
    # ── the driver ──
    ("D1 the driver stays armed after its start", CG, [("                if not self.gw.error:\n                    self.gw.request(\"arm\", armed=False)        # a disarm is always sent (also on a trip)",
                                                         "                pass")],
     DRV("willing")),
    ("D2 a step admitted by its marks alone (no on-the-spot judgement)", CG,
     [("                rec[\"run_ended_g\"] = self.run_ended_g\n            admitted = self.judge(rec)",
       "                rec[\"run_ended_g\"] = self.run_ended_g\n            admitted = True")],
     DRV("missing_evidence_on_the_spot or real_on_the_spot")),
    ("D10 MT-I88 the start helper's consent not admitted at its send", CG,
     [("        self._wrap_send()\n", "\n")], DRV("start_question or lost_link")),
    ("D11 MT-I89 a new connection of the same page unseen", CG,
     [("        if conn != self.conn:\n", "        if False:\n")], DRV("connection_change")),
    ("D12 MT-I89 the run not watched through the run camera", CG,
     [("            self.run_required, self.run_ended_g = True, None\n            try:", "            self.run_required, self.run_ended_g = False, None\n            try:")],
     DRV("any_stage")),
    ("D13 MT-I88 a trip admits a resume through the wrapper", CG,
     [("    return command.get(\"cmd\") in ALWAYS_ADMITTED or (command.get(\"cmd\") == \"arm\" and command.get(\"armed\") is False)",
       "    return command.get(\"cmd\") in ALWAYS_ADMITTED + (\"cycle_resume\",) or (command.get(\"cmd\") == \"arm\" and command.get(\"armed\") is False)")],
     DRV("start_question")),
    ("D3 no backstop after an Abort tap not admitted", CG,
     [("                    self.backstop_abort(\"the Abort tap did not end the run\")", "                    pass")],
     DRV("backstop")),
    ("D3b no backstop when the run phase ends by an exception", CG,
     [("                self.backstop_abort(\"the run did not end by the operator's Abort\")", "                pass")],
     DRV("breach_during_the_run")),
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
    ("D14 R567 the spot judgement without the gateway log", CG,
     [("        hb = self.gwlog.source() if self.gwlog else None", "        hb = []")],
     DRV_GR("agree_on_identical_sources")),
    ("D15 R567 a run end thrown out of the step again", CG,
     [("        if self.run_required and self.run_ended_g is None and not self.running():\n            self.run_ended_g = self.g()",
       "        if self.run_required and not self.running():\n            raise RuntimeError(\"the program stopped during the step\")")],
     DRV("any_stage or during_the_judgement")),
    ("D16 R567 the judgement blind to the run's end", CG,
     [("            if self.run_required:\n                rec[\"run_ended_g\"] = self.run_ended_g\n            admitted = self.judge(rec)",
       "            admitted = self.judge(rec)")],
     DRV("10-gesture")),
    ("D17 R567 main() without its catch-all (no report after a driver error)", CG,
     [("        except Exception as e:  # noqa: BLE001 — named in the session; the report and the cleanup still come",
       "        except ArithmeticError as e:  # narrowed")],
     DRV("final_report_is_reached")),
    ("D18 R568 an existing run folder taken", CG,
     [("        out.mkdir(exist_ok=False)", "        out.mkdir(exist_ok=True)")], DRV("refused_before_the_session")),
    ("D19 R568 main() without the exclusive run folder", CG,
     [("    out = claim_out(Path(a.out))      # before the lock and anything else: a new folder or nothing",
       "    out = Path(a.out)")], DRV("refused_before_the_session")),
    ("D20 R568 an earlier run's log copy kept beside the current marker", CG,
     [("            log.unlink(missing_ok=True)\n", "")], DRV("after_a_good_run")),
    ("D21 R568 an earlier run's marker kept beside the current log", CG,
     [("            unread.unlink(missing_ok=True)\n", "")], DRV("after_a_failed_run")),
    ("E32 R568 a log file wins over the unread marker", GR,
     [("    if (run / \"logs\" / \"gateway.log.unread\").exists() or not gwlog.exists():", "    if not gwlog.exists():")],
     DRV("hand_written_folder")),
    ("D6 two live pages: the first taken", Path("/home/cnc/claude-work/checks/guided/guided_report.py"),
     [("    if len(live) > 1:\n        return {\"ok\": False", "    if False:\n        return {\"ok\": False")], DRV("two_pages")),
    ("P40 the first request's kind noted before the post (the post that creates the worker resets it)", TV,
     [('    // the request\'s kind is noted AFTER the post: a worker created by this\n'
       '    // post resets the telemetry (its instances start afresh), which would\n'
       '    // drop a note made before it; no word can arrive before this task ends\n'
       '    _colProgress.noteRequest(id, run?.gen != null ? "run" : "idle", run?.gen ?? null);\n', ''),
      ('  _colReqRunGen = run?.gen ?? null;\n',
       '  _colReqRunGen = run?.gen ?? null;\n  _colProgress.noteRequest(id, run?.gen != null ? "run" : "idle", run?.gen ?? null);\n')],
     PWB("a tool change re-checks on the resident model")),
    # the watchdog's own receipt record in the report (R570 open item: the reader wired in)
    ("W1 a gap_err in the chain ignored", GR, [('    if any("gap_err" in r for r in chain):', '    if False:')], PYT("Watchdog")),
    ("W2 another boot touching the phase ignored", GR, [('    if any(r["boot"] != head["boot"] and r["t1_ns"] >= a_ns', '    if any(False and r["t1_ns"] >= a_ns')], PYT("Watchdog")),
    ("W3 a head without a True before the phase", GR, [('    heads = [r for r in rows if r["t1_ns"] <= a_ns and r.get("last_true_ns") is not None]', '    heads = [r for r in rows if r["t1_ns"] <= a_ns]')], PYT("Watchdog or reference")),
    ("W4 the summaries' clock unchecked", GR, [("    if lo < WD_CLOCK_TOL_MS[0] or hi > WD_CLOCK_TOL_MS[1]:", "    if False:")], PYT("Watchdog")),
    ("W5 the narrow side of the relation", GR, [("    a_ns, b_ns = (entry + rel.lo) * 1e6, (exit_ + rel.hi) * 1e6", "    a_ns, b_ns = (entry + rel.hi) * 1e6, (exit_ + rel.lo) * 1e6")], PYT("superset")),
    ("W6 the log's IN gap never raises the bound", GR, [('    if ws.get("status") == "bound" and log_in and max(log_in) > ws["bound_ms"]:', '    if False:')], PYT("InThePhase")),
    ("W7 an unbound phase read as met", GR, [('"watchdog_receipt_lt_201": ws["target_lt_201"] if ws.get("status") == "bound" else None}', '"watchdog_receipt_lt_201": ws.get("target_lt_201", True)}')], PYT("InThePhase")),
    ("W8 a gap open at the window's end dropped", GR, [('    vals = [r["open_gap_ms"] for r in chain[1:]]', '    vals = [0]')], PYT("Watchdog or superset")),
    ("W10 an unbound watchdog no problem", GR, [('    if b.ok and trace is not None and out["watchdog_summary"]["status"] != "bound":', '    if False:')], PYT("repeated")),
    ("W9 the chain from the first summary, not the last before the phase", GR, [("    head = max(heads, key=lambda r: r[\"t1_ns\"])\n    by_key = {(r[\"boot\"], r[\"seq\"]): r for r in rows}\n    chain = [head]\n    while chain[-1][\"t1_ns\"] < b_ns:\n        prev = chain[-1]\n        nxt = by_key.get((prev[\"boot\"], prev[\"seq\"] + 1))\n        if nxt is None:\n            return None, f", "    head = min(heads, key=lambda r: r[\"t1_ns\"])\n    by_key = {(r[\"boot\"], r[\"seq\"]): r for r in rows}\n    chain = [head]\n    while chain[-1][\"t1_ns\"] < b_ns:\n        prev = chain[-1]\n        nxt = by_key.get((prev[\"boot\"], prev[\"seq\"] + 1))\n        if nxt is None:\n            return None, f")], PYT("reference")),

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
            # never a cached bytecode of an earlier (mutated or restored) source:
            # a same-size mutation restored within one second kept a stale .pyc
            shutil.rmtree(G / "__pycache__", ignore_errors=True)
            env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
            r = subprocess.run(cmd, cwd=cwd if Path(cwd).is_absolute() else root / cwd, capture_output=True, text=True,
                               timeout=900, env=env)
            print(f"{'RED' if r.returncode else 'GREEN (!)':12} {name}", flush=True)
        finally:
            p.write_text(src)
            shutil.rmtree(G / "__pycache__", ignore_errors=True)


if __name__ == "__main__":
    main()
