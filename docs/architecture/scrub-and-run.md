# Program scrub, run display, re-parses, M600 preview, start state

> Moved verbatim from `CLAUDE.md` on 2026-10-25 (the guide keeps a short form and points here).
> The entries record each rule with the reason and the review round that set it.

**Program scrub (offline dry run, stage 2 + unified-timeline phase 1)**: a
timeline bar overlaid on the 3D viewer (`ScrubBar.vue`, hosted in
ThreeViewer's overlay next to CameraPip) poses the articulated machine
model at any point of the loaded program without running it — drag or
play at a speed chosen beside Play (the one speed control since 2026-10-31) in 1-2-5 steps (×0.1–×100). The timeline
axis is PROGRAM TIME (seconds; ×1 = real time; the readout in the program's ONE form, mm:ss or h:mm:ss — the bar's `timeForm`, the longest time the publication has shown, entry move included, shared with the Sim tab and the Program tab's clock): the parse
worker ships per-stream cumulative seconds (`feed_tcum`/`rapid_tcum` —
feeds from F with max(linear, rotary°) governing, rapids from
TRAJ/AXIS MAX_VELOCITY; also `rapid_rate`/`rot_rapid_rate` for the
client-built entry move) and the track merge diffs them per stream.
`timeBased: false` (no INI velocity / legacy payload) falls back to the
distance axis (1° ≙ 1 mm), honest not guessed. Tool-change events ride
the wire as `tool_change_lines` (canon M6 on a line of this file; the M600
routine's own M6 at its call line when that is the program's only one,
else none — `main_file_tool_changes`; see "M600 in the preview") and the
client unions them with a TEXT scan for
M6 / M600 / M601 lines (`viewer/toolChangeScan.ts`, tool from the T word
on or before the line; "T13 M600" had no mark; outside comments AND names —
`#<m6>`, `o<m600_x>` are identifiers, Codex R247 FH-06 —, a word may follow
a number without a space, `T13M600`; the line read as LinuxCNC reads it,
spaces out — `T1 3` is T13; every new T word drops the T before it and only
a plain number names the tool — `T+7`, `T7.0`; a sign, a function or an
expression, `T-3`, `TABS[-7]`, `T#<n>`, is unknown, Codex R249 FH-07) — a change line has no
motion, so its mark sits at the next line with one; info-blue ● marks +
the "T13 in 2:41" countdown.
**The beginning and Back to start (P6-b F11/F10, machine day 2026-11-21,
plan maschinentag.r456.p6-plan-v2, agreed by Codex R456)**: position 0 of a
track WITH an entry move is the program's beginning — the machine where it
stands, nothing run (operator Q3: "the top, nothing marked"). The entry
point's line is 0, its display line null, and a null alone meant "keep the
view": the scrub fully left left the code on the line the drag passed last
("~line 5000"). The start is now its own state: `applyPos` sends a start
NUMBER with the pose (index 0 of the entry track, never the end) — a new
one per arrival and per Back to start, the same one for a re-pose there (an
offset edge, a rebuilt entry move) — through ThreeViewer's `scrub-start`
and App to GcodePanel, which snaps to the program's top with nothing marked
and no band. App passes it under the text/preview identity ALONE
(`gcodeLinesBound`, Codex R458 MT-I33): the start maps no motion to a line
— it is the top of the text on screen — so a distrust of the motion's lines
as a whole (`lines_untrusted`: a sub's or a remap's numbers among them)
does not hold it back (it did: the model and the timeline returned, the code
stayed mid-program); the scrub LINE keeps the trust gate
(`linesUntrusted || !gcodeLinesBound`), and a text that is not the
preview's publication gets no start. Never a sentinel line number: a null
line keeps its meanings (an untrusted point, a sub's, the end without M2,
leaving the simulation — the view stays). A track without an entry move
(the machine on the first point) keeps index 0 = the first point and its
line, marked — no start state, never the top. Back to start there sends its
own press number (`back` with the pose, ThreeViewer `scrub-back`, passed by
App as it is; Codex R458 MT-I32: neither the position nor the line changes
at a press at 0, so nothing reached the code view and a scroll by hand
stayed): a new number per press, held while the position stays on that
point. GcodePanel decides the line and the press in ONE watcher (both
change in one flush when the press comes from another line): a press snaps
the scrub line's row back into view, marked; a new line alone is followed
in steps. A first point whose line the trust gate holds back shows nothing
on a press — the view stays: no jump to line 1, no mark without trust (the
case the agreed rules leave; named to Codex). Back to start (⏮, its own fixed slot directly left of Play — the
speed stays directly beside Play) enters by
Play's rules (`enterSim`: the device's switch, the machine off, no run — a
refused entry does nothing, dimmed with Play in a run), stops playback,
clears the finding selection, emits `manual-scrub` and takes a new start
number even at 0 — on a track without an entry move a new press number —
(the code scrolled away by hand comes back). In the
two-row form it takes the Sim tab link's room (measured: beside the link it
needs 292 px of a 255 px row at 150 % portrait). Guards:
`scrub-start.viewer.spec` (every frame after the action at the top — a
snap; Codex R458's probe cases: the no-entry press at 0, the start under
global line distrust, the counter-controls), mutations
`docs/reviews/p6b.mutations.txt`.
**Phase 2 (run-time display)**: the bar stays visible during a REAL run
as a read-only surface — every control is dead via the existing gating,
a RUNNING chip marks the mode, the playhead follows `motion_line` on the
estimate axis (line granularity via lineCum; subroutine loops move it
backward legitimately), and the findings/tool marks become look-ahead
("next clash → L11", "T3 in 2:41" — the next-tool countdown, shown in
sim too). No motion verb lives on the timeline — cycle
start/pause/abort stay in their constant home (see
unified-timeline-design memory: unify display, not actuation).
**Since the settings split (package 2, operator 2026-11-07, plan Codex R335
SS334-03/04)** the timeline exists only on a device whose simulation is on
(`simulationOn`: the server's confirmed `simulation` section; every new
device starts without it). What the program's track shows that is NOT the
simulation is `viewer/runDisplay.ts`, run by ThreeViewer on every device:
the run's projection onto the program's own track (`useRunDisplay` —
runLineState / subExecState for the code panel, runPlayhead for the run
check, `runCum` the bar's playhead follows) and the code panel's tool-change
and soft-limit marks (`useProgramMarks` — toolMarks / limitMarks, found on
the program's track). The bar reads them; it never makes them, so a device
without the bar keeps its run line and its marks. Off, ThreeViewer's
`_simulationOff` closes every collision start (the choke points read the
switch), ends the timers, terminates the collision worker with its shards
and resident model and clears every result, mark and tint — "0 collisions"
is never left standing; on, a fresh check runs.
Execution order is reconstructed by merging the
feed/rapid streams on per-point `feed_seq`/`rapid_seq` (global counter in
`gcode_canon.py` — line numbers can't order subroutine loops);
`previewWorker` builds the merged `scrubTrack` off-thread
(`viewer/scrubTrack.ts`, pure, unit-tested). The pose is derived per frame:
lerp adjacent program-space samples, program→joint-space via the same
`wcsTerms`/`programToMachine` as the part-frame preview (exported from
`viewer/partFrame.ts`), letters→joints via `viewer_init.axes`, then through
the SAME `applyState` compose path as live motion (null joint entries — UVW
— keep the live value). The transform is **RS274-exact and pinned by golden
tests** (`viewer/rs274.test.ts` — fixtures generated from LinuxCNC's own
`rs274.interpret.Translated.rotate_and_translate` by
`scripts/gen_rs274_wcs_fixtures.py`; Python twin
`TestRs274EffectiveOffset`): effective XY origin is `g5x + Rz(θ)·g92` (g92
applies BEFORE the G10 R rotation — a plain sum deviates when both are
active), and `wcs.tool` (live `stat.tool_offset`) makes the derived joints
TRUE joint-space (G43-inclusive) so `applyState` phase 3's marker shift
lands the tip on the path — pose, part-frame tip peel, and the collision
worker's tool-cylinder shift all subtract the same TLO back. `tool_offset`
is therefore a watched transform input everywhere WCS is (ScrubBar
`_wcsKey`, ThreeViewer preview refresh + sweep re-run). Scrubbing is an explicit **SIMULATION mode**
(`simMode.ts`, client-local like `busy`): the posed model is an
intentionally wrong display, so while active every machine-action gate is
closed (`permissions.ts` SIM_GATES — only `always`/`armed`/`setup` stay
open; `safety` is closed too, so Machine On requires a purposeful Exit
first). Entry requires armed (outer Gate) + machine OFF + interpreter
idle, via the bar's Simulate button (play and clash-jump also enter when
eligible); a warn `.simBanner` heads the viewer's top-left column
(`.viewerTop`, above the DRO card) the whole time.
Auto-exits: run start, program change, machine powered on by another
client, real joint motion (0.05-unit backstop — above servo dither).
While simulating: backplot recording is suspended (never fabricate motion
history), GcodePanel follows the scrub line, and
touch-off re-poses immediately (WCS watcher). A stale pre-seq cached
payload yields `scrubTrack: null` — the bar simply doesn't offer itself
(unchecked ≠ broken). Text-panel line: `displayLineForPoint` is the ONE
gating rule for scrub AND run playhead — the point's own line only when
per-point trust allows (motion in called subs/remaps carries THAT file's
colliding linenos, W2 P6), else the sub span's CALL/trigger line (W4,
schema 7: `(WEBUI_SUB=name CALLER=g53.3)` markers; the interp never fires
next_line for o-call/remap trigger lines, but its own state names them —
since Codex R107 the span takes the main-file line the interpreter ran at
its start marker, per occurrence (`gcode_canon.main_line`, below), the
unique-site scan in `attribute_sub_callers` its cross-check and its
fallback), else null + the "(name)" chip. Above it sits `resolveCurrentLine` (W5, the display
spec in docs/decisions.md wave 5): live `motion_line` — a bare
motion-queue id with NO file identity — may display only when the
track's per-line trust set vouches for it (the off-path approach
rescue) and NEVER at idle (post-run it holds the last executed id: the
stale blank-line-8 class); the track's terminal vertex displays the
text-scanned unique M2/M30 line ("end" readout). While a marked o-call
span executes, GcodePanel renders the called file's lines INDENTED
under the call line (`subRows.ts` row model, `GET /subfile` source,
expansion only when the call line's text IS `o<name> call` — remap
wrappers and nested spans never expand).

**Run-time state freshness + the sim-parity gate (W6)**: the preview
depends on four run-time state inputs, each freshness-guarded — WCS
table (per-epoch terms), tool length (TLO-drift auto-reparse), XYZ
start (entry move), and rotary pose: the worker emits its schema-5
rotary seed as an `__ABCSEED__` stderr line and the gateway's idle
drift edge (`evaluate_rotary_drift`, 0.01°) auto-reparses when the live
pose leaves it (a run parking the table tilted made the cached preview
orient from a pose the next run never visits — the arc-vs-plunge
class). A parse IN FLIGHT whose rotary seed the live pose has left is
cancelled at once, every tick, no settle (`inflight_doomed_reason` — it
used to run through the whole jog); the RESTART waits until the rotary
pose has held still 1 s (`rotary_hold_update`/`rotary_hold_settled`, the
schedule gate in the poller), and linear motion never defers or dooms a
parse — the payload does not depend on where X/Y/Z sit. Acceptance standard: `scripts/sim_parity.py gate --corpus
scripts/parity_corpus/<config>.json` (run by `test_suite.py live-twp`, which
copies the corpus into the program folder: each program is loaded through
the gateway's `load_file`, never a bare `program_open` — docs/testing.md) — per run it saves the RUNNING
gateway's cached payload, captures the real run (twp_parity
sample_run; truth file opens with a context header), replays the
payload through the ACTUAL client chain (`lcnc-webui/scripts/
simDump.ts` via vite-node — decodePreviewStreams/buildEntryTrack are
single pure implementations shared with the browser), and gates on
bidirectional 6D joint-space path deviation (deg ≙ mm; wall-clock never
compared; per-program tolerance absorbs G64 blending).

**Mid-run tool-table re-parse (operator 2026-09-29, Codex R40)**: every
drift edge above is idle-gated because the worker seeds its start state
from the LIVE machine (fixture, WCS patches, parameter file, kins, rotary
pose, applied offset, spindle tool) — mid-run that is the running
program's state, and a parse from it describes the program wrongly. But a
program that measures its own tool (`T13 M600` → G10 L1) cuts right after,
the interpreter is not idle again before M2, and the preview stayed muted
on the old length for the whole run. ONE edge re-parses DURING a run:
`midrun_table_gate_open` (AUTO mode, interpreter busy, a published ctx for
the loaded file, not `pin_unsupported`, 2 s debounce) with
`evaluate_tlo_drift(table_only=True)` — only `table_mtime` / `table_row`;
the run's own G43 / M6 are no drift. The parse is PINNED
(`BulkPipeline.pinned_ctx`): the published parse's ctx verbatim (fixture
index, WCS var patches, kins type/frame) + its PARAMETER BASIS (the var
file's raw text and G92 the worker reported in `__PARAMS__` → `param_text`
/ `g92_offset`: G92, G28/G30 and every numbered parameter the program reads
— MR-I02) + its rotary seed (`rotary_pose`) + its tool seed (`seed_tool`):
the worker puts the START tool's row, from the table NOW, into the
interpreter's spindle pocket (`seeded_spindle_row` — a `G43` without H read
the live pocket, MR-I01) and reports it back in `__TLO__`
(`seeded_tool_meta`). A random toolchanger cannot be pinned faithfully: the
worker exits `PIN_UNSUPPORTED_EXIT`, the pipeline latches `pin_unsupported`
and the preview stays stale-marked until idle. Read live on purpose: the
tool TABLE (the reason for the parse), the operator's run option block
delete, and the configuration (units, axis mask, joint limits, INI, program
and sub files). So the preview shows the program as the machine executes
it: from the same start, with the table it now holds. Niced
(`PINNED_NICE` 19, the worker's first act — a priority, no guarantee for
real-time, memory or I/O latency; SCHED_IDLE is weaker still), 3× the
timeout, its duration never enters the idle estimate, a pinned in-flight
parse is never doomed by the (program's) rotary motion; a second
measurement during it is picked up by one follow-up parse (the worker reads
the table's file time BEFORE its STAT read). A pinned parse still running
when its run ENDS — the interpreter idle again: a limit refusal right after
the measurement, an abort, M2 — is cancelled at once (`pinned_parse_outlived`,
`gcode.reparse_superseded` reason `run_ended`; operator 2026-10-20: it ran
14 s for a run stopped 1.7 s after it began, then the idle edge parsed
again), and the idle edges decide — one parse. The published ctx never
carries a verify parse's temp file (`verify_against`): a pinned parse copies
it and compared against a file already removed. After the run the idle edge
re-parses for the table and the spindle tool (the program's M6:
`tool_loaded`), and VERIFIES a changed start tool state (below). The browser: a publish during a run clears the collision findings (the earlier verdict stays named); a pinned parse made for the run is checked during it ("Check during a run" below), anything else is held while the interpreter runs and starts once it is idle again (`_colHeldByRun`, MR-I03). Traces `gcode.reparse_table_midrun`,
`pinned: true` on `spawn_start` / `publish`, `gcode.pinned_unsupported`;
banner reason "tool measured (program running)". Tests: `native_pinned_probe.py`
(the real worker + native interpreter, synthetic STAT) behind
`test_pinned_worker.py`.

**Check during a run (collision plan step 3, last part; plan
`docs/reviews/restpruefung-lauf.plan.md` Fassung 4, Codex R112–R115)**: a
mid-run tool-table re-parse is CHECKED during the run — first provisionally
from the machine's line, then in full — instead of waiting for idle. Gateway:
`_cmd_blocking` takes a `run_basis` for AUTO_RUN / a first AUTO_STEP from idle
BEFORE the write (a fresh poll; a paused step and a resume continue the run):
`run_id`, state sending → sent / unsent (a failed or cancelled write is no
run; a start whose poll or capture fails takes an UNVERIFIED basis without
context or start — never the last run's record, Codex R116 VP-I67 — and still
goes out), file, source, version, `start` (the status's own fields:
`status_runtime.spindle_tool_dims`, the fixture table copied), the published
start context copied whole (server-side only) with its `ctx_digest`,
`tool_basis_rev` and `verified` — `BulkPipeline.run_start_check` compares the
controller now with the published start (fixture and table, G92, kins, rotary
seed, tool start) and evaluates every drift edge without debounce (tool table,
WCS snapshot, soft-limit window, the toolsetter book `_ts_open_drift`); what
cannot be compared is not verified. A pinned parse during a verified, sent run
of the program is built from the run's context (`_run_for_pin`), never from a
publication made since (R114), and names the run (`for_run`) only when the
built context has the run's digest, checked again at the publish with the
run's text and the pipeline's basis revision. `tool_basis_rev` counts every
change of the tool basis (a verify without a new version too). Every
publication says where it comes from (`published_origin`: version, file,
source, reason, pinned, for_run, the table read, basis revision) on
`viewer_gcode_ready` and as `preview_origin` in every status envelope, the run
basis (without its context) as `run_basis`; both keys are pinned on both sides
by `scripts/test_fixtures/run_check_wire.json`. Client: statusStore mirrors
both (`runBasis.ts` parses them); every sweep is built from ONE `CheckBasis`
(`viewer/checkBasis.ts` — idle the live state at the check's start, in a run
`run_basis.start`, never the first run frame seen); while a run is in progress
(run_basis sent, AUTO, the interpreter busy — judged on the same status frame
as the change) the program's own G92 / G43.1 / M6 keep the findings, and at
the run's end a kept result whose basis is not the state now is re-checked. A
preview published in a run that is not admitted names the earlier verdict
only ("Earlier preview: 2 collisions"). `admitRunCheck` (pure) admits a check
during the run only for the pinned parse made for exactly this run (version on
screen, file and text the run's, for_run = the run's id / digest / basis
revision, the basis not moved since, the start verified, the run going on) —
and only for a run PROVEN to start at line 0 (`start_line`, P6-d0 below). It
runs the RANGE sweep (`CollisionOptions.range`, see "Collision sweep") from
the run watcher's attached segment start (`viewer/runPlayhead.ts`, read once
when planning), shows it ("Run check · tool table updated", "… from L7
(provisional)", the band from the start, the boundary contacts in the "?"),
then the full sweep from 0 on the same basis replaces it ("· checked in full";
never "measured"). While the full one runs, the band, the star and the words
are the SHOWN provisional result's own — where it stopped (", stopped at
60 %"), whether certified (Codex R116 VP-I68); every boundary contact is named
in the "?" with the lines it stays on provisionally, and its boundary episodes
reach the code panel as provisional marks (`contactView.lineMark`: a line's
contact over a provisional one; VP-I69). A
worker that asks for the bodies (`needBodies`) gets the SAME request again —
basis, range, run and whether the result on screen stays (`_colPendingRun`,
VP-I70). A new publication, another basis revision, another run, a
lost connection and idle discard it; idle starts the full check. Load: the
check RUNS THROUGH (operator 2026-11-26, plan checks v1–v3, Codex R514–R516):
during a run the general shard rule (the 2-shard run cap is gone — a no-op
on the N100's two reported cores anyway) and 20 ms slices (`sliceMs`, a
latency choice: a cancel, stop or witness tick lands sooner — Q-C2); a
decoding payload holds nothing (the worker hold "decode" is gone; a NEW
check still waits for the adoption, `_colAdopted`); the run's own rotary
motion parks nothing. The browser-PC measurement (status frame age
p95 < 50 ms, heartbeat gap p99 < 300 ms) on the operator's Mac — which hosts
the VM, no separate PC — is done (2026-10-23, two full runs, Codex R188/R189;
`~/claude-work/bpc`, `drive2.py` / `bpc2.py report`): the run check's overlap
with a pinned parse proven, the parse supersede met, age (an upper bound) p95
36 ms in every phase but eight G54 offset changes in 30 s on the 600 000-line
program (p95 58 / 68 ms — each change restarts the page's check of the whole
track and re-bakes the path: OPEN as its own product item, VP188-02, the target
not relaxed), key input p95 ≤ 16 ms, the HAL watchdog's receipt < 201 ms in
every phase, one parse worker at a time. A change of the ACTIVE fixture alone
raises no re-parse (no drift edge reads the index; the WCS edge compares the
table) — the run's S phase toggles G54 Z by `G10 L2`. Owed: the acceptance on
the machine PC and the live M600 run. The instruments: the page's 3 s `browser.viewer.perf` rows
carry fixed-bin histograms that POOL into a phase's quantiles (`viewerPerf.binOf`
— a window's p95 never pools): `apply_h` (applyState's own time), `gap_h` (the
cadence), `age_h` (a status frame's socket receipt in the WS worker — stamped
`rx` on the global clock, timeOrigin + now — until the applyState that shows
it or a newer one; the receipt TRAVELS with the buffered status: the store
keeps the oldest of a flush (`statusReceiptOf`), the viewer the oldest of the
flushes it folds into one apply (`notePendingReceipt`) — an apply of an older
frame never takes the receipt of one still in the store's batch, Codex R182
VP182-01; the viewer's first apply is not aged; gateway → socket only bounded
by `rt_net_h`, the heartbeat round trip timed IN THE WORKER — its send stamp,
the answering frame's receipt — less the gateway's hold, paired by the
heartbeat's own number (`{"cmd":"heartbeat","seq":N}`, echoed by the gateway
as `timing.hb_seq`); an answer naming no heartbeat sent here is `rt_invalid`,
VP182-02),
`in_delay_h` (a key / pointer press to its
first listener; with Event Timing `ev_*`, the presses ≥ 16 ms to the next
paint), and the page's own memory (`mem_path_cpu/gpu`, `mem_contacts`,
`mem_contact_views` — Firefox has no heap number), `vis_changes` (the
window's visibility changes); the collision sweep events carry their request
`id` and `run_gen`, and the status store reports the gateway's parse in flight
as the page saw it (`preview.parse_seen` on / off, by its `job`, with the
frame's socket receipt — information only); every parse's trace events name
its `job` and spawn and publish the start `basis` (the context digest with the
drift inputs), so a supersede is proven by id. The overlap of a check during
a run with a pinned parse is proven from the ORDER of events (Codex R185,
R186) — no clock of the VM against the page's, none of one browser context
against another: the worker stamps `time.monotonic_ns()` right around
`parse(ctx)` (`__PARSE_T0__` / `__PARSE_T1__` → `gcode.parse_span`, by job, a
parse cut short without an end); the gateway's heartbeat answer carries
`g_mono_ms` (its CLOCK_MONOTONIC after the heartbeat's receipt, before the
answer's send) and `g_pid`; the page issues a witness TICK after each answer
it handled (`viewerPerf.issueWitnessTick` — ONE counter, the driver's
`__viewerDiag.collisionTick` too, plan checks v3 §3.1 — the viewer posts it to
a check computing with the witness: a run check always, an idle one under
`setCollisionWitness(true)`, `_colWitnessReqs`; the pool hands it to every
shard), a real slice that BEGAN after a tick says it after it ENDED (`{id,
witness: {shard, gen, tick, progress, instance}}`, the page's
`collision.sweep_witness` numbered `n` with its request's kind `req_kind` — a
field named `kind` would replace the event's own name — and its receipt `rx_ms`); a
shard's iterator that ends REGULARLY says `{computeEnd: {shard, gen, tick,
instance}}` before any wait for its last acknowledgement (never at a cancel,
a park, an error or a generation swap; `collision.sweep_compute_end`); its
result carries its costs on ITS OWN clock (`shard_costs` in `sweep_done`:
compute, inter-slice gaps, compute end → final post); a model word names its
shard. The phase proof of a check running through (camera, dialog, hidden,
run) is ONE pure evaluator, `e2e/phaseProof.ts`, over the page-clock log
(`__viewerDiag.getWitnessLog`): per shard duty-bound at the entry — every
shard but one whose compute end was RECEIVED before it — its confirmed ticks
inside the phase with the first word within 1 s of the entry, receipt minus
the previous tick's ISSUE within 1 s, the exit (or its compute end) within 1 s
of the last issue; the phase counts only with a shard PROVEN computing at the
exit (a word for a tick issued after it); the page hands the word to the WS
worker, and every heartbeat it sends after carries the highest (`dt`, `dn`);
`hb_pairs` holds `{seq, hs, hr, g, pid, ta, dt, dn}`. Two heartbeats whose g
lie inside a parse, B carrying a word for a tick after A's answer: that slice
ran inside the parse. The status AGE puts the WS worker's receipt on the
page's clock through a two-way exchange a heartbeat (`{type: "clock"}`: θ =
worker − page ∈ [w − p1, w − p0] ± 4 ms, intersected per worker instance, a
contradiction starts anew — `clk_*`), at its earliest time (an upper bound);
without a relation a receipt is not aged (`age_unbound`). Main-thread SPANS
(VP188-02 step 0, plan `docs/reviews/basiswechsel-last.plan.md`): `viewerPerf.timeSpan`
times a fixed list of synchronous work an offset change sets off —
`col_copy` / `col_post` (a check's request and its post), `col_cancel`,
`path_reply` (the part-frame reply with `toolpath.apply`), `path_programmed`,
`pf_load`, `entry_track` — per window `span_<name>: {n, sum, max}`, a span
inside another one as `nested_*` (never in the outer sum); the report pools
them per phase (`main_thread`). A window with spans is a row even without
status frames or renders (a check started on a quiet viewer — before
2026-10-31 its span waited for the next activity and was booked under that
window, or never). The check's request transfers every track
column it copies, none cloned twice (`viewer/colTrackCopy.ts`, N1;
`getCollisionRequestMeta` says copies / transferred / detached). The S run
after it still missed the age target (p95 60 ms): the dominant cost was the
path RE-BAKE per offset change (`path_reply` 8 × mean 73 / max 113 ms), the
check ~5 ms. E2 (operator's choice, plan Fassung 4, Codex R193/R194): while the
gateway re-parses the loaded program the re-bake is HELD (`viewer/bakeHold.ts`,
pure: free → parsing ↔ after_parse 6 s → loading 20 s → free at the adoption,
whose own bake uses the LIVE offsets; ending without an adoption — a window,
THIS decode's failure `previewDecodeFailure` (never the mixed
`previewLoadError`), the connection, a run, the simulation — bakes ONCE when a
change was held; another program ends it without). Admitted at every
`preview_refresh` and whenever the admission's reason changes (`_holdAdmission`:
connected, the interpreter KNOWN idle from the status — an AUTO run without a
run basis, an MDI, an unknown state hold nothing and end a hold at once, Codex
R195 VP-I132 —, no simulation, the displayed program); only a path that
follows the offsets (`_pfScheduleWcsRefresh`'s own criterion,
`pathBasis.bakeFollowsOffsets`) ever ASKS to bake. The viewer's teardown drops
the hold, its window's timer and held replies without a catch-up (VP-I133).
E1 (plan Fassung 5 3e, Codex R197): two S runs after E2 still missed the target
(p95 80 / 62 ms) with frames missing at low timer lateness; a separating run
(`drive2.py --touch`: a new file time — the gateway's parse churn, no restart
on the page) met it (p95 36), so the COLLISION CHECK waits at the SAME hold:
its re-check (`_colScheduleAuto`, asked at the 400 ms timer's expiry) is NOTED
in a hold (`checkHeld`, apart from the bake's `held`) and asked again ONCE on
an end without an adoption (an adoption schedules the new version's own
check). A check already RUNNING computes on through the parse (operator
2026-11-26, plan checks v2 §1, Codex R514 MT514-01: its pause, the worker hold
`reparse`, was a load measure and unbounded in a hidden tab — gone; the
adoption still cancels it and starts ONE check of the new version). Its
admission has no path scope since E1: the check follows the offsets for every
program.
The DRAWN path has its own state (`viewer/pathBasis.ts`, VP193-01): every bake
request carries the key of what it bakes with (revision, display mode,
`_pfWcs()`, the used table rows) — request, anchor and key from one snapshot —,
`drawnKey` is set only when a path is APPLIED (`toolpath.apply` now says
whether it did; a scene clear drops it), `wantKey` is the adopted preview at the
live values, renewed once per status frame; `pathStaleNow` adds
`pathBehind(drawn, want)` beside the parse-basis reasons: an adoption whose
part-frame reply is still out, or a change back to the preview's basis while
the drawn path stands elsewhere, stays muted until the matching path is drawn.
Any `applyGcode` consumes a pending 300 ms re-bake. The WANTED display is decided at every `applyGcode` (`_wantMode`: the part frame where the preview mode and payload ask for it) and never changed by a fallback: a programmed path drawn because the part-frame transform failed (the reply's error, a missing anchor, the worker's onerror, the post's own catch) is drawn and named in `drawnKey` (mode programmed) and stays MUTED until the part frame is drawn again. `__viewerDiag.getPathBasis`
({drawn, want, behind, stale, hold, held, checkHeld, mode, admission}),
`getCollisionActivity` ({starts, busy, resumable, result, progress}),
`holdPartFrameReplies` / `releasePartFrameReplies`, `setBakeDebounceMs`, `failNextPartFrameReply` (seams);
`bakeHold.test.ts`, `pathBasis.test.ts`, `e2e/bake-hold.viewer.spec.ts` (A→B→A
with the gap and the loading, a reply out after the adoption, a pre-hold reply
after a held change, the windows, THIS decode's failure, the run before and
during a hold, the connection, the consumed timer, the programmed scope, a failed part bake, a scene rebuild,
the teardown, the controller's idle; E1: the owned check progressing through the parse, no start in the hold, ONE at
the adoption at the live offsets, no hold through the gaps, the catch-up after a parse without publication, a run in
the hold, a check parked by a rotary jog under the hold, the help line), `collisionWorker.test.ts` (the test seam's
`diag` hold through every owner — the former `reparse` lifetime; a retired word holds nothing).
Tests:
`test_bulk_pipeline.TestRunBinding`, `test_command_dispatch` (run basis),
`checkBasis.test.ts`, `collisionRange.test.ts`, `collisionRangeOracle.test.ts`,
`contactView.test.ts`, `collisions.viewer.spec` (plan 1c–4; R116: a tap on
the page's collision worker answers a request with `needBodies`, lays fields
over the provisional result and holds the full one's).

**A run from line is NOT CHECKED (P6-d0, request and agreement Codex R464;
the run-from-line check of the rest is its own package, MT462-01 open)**: the
check sweeps the program from its beginning; for a run from line N nothing
proves the path the machine takes — natively (VM, `6c78780c`) the axes N does
not name stay where the start stood, Z included, and a queue buster in a
routine called before N lets the moves queued before it run during the skim —
so the run is named "not checked", never checked from 0 and never "Clear".
*Gateway (G7):* `_cmd_blocking` takes the line from THIS AUTO write's own
arguments (`_auto_start_line`: AUTO_RUN's line argument as a non-negative
int, an AUTO_STEP 0, anything else None — never a guessed 0) into the record
it creates, `run_basis.start_line`, beside the state the write sets to sent;
a step or resume in a paused run takes no new record (`_begin_run_basis`
returns None), so the run from line N keeps N; an unverified record names
the write's known line too (admitted to nothing by it), a step whose poll
failed names None (it may continue a paused run). The wire fixture
`run_check_wire.json` carries `start_line: 0`; every test run states it.
*Page:* `parseRunBasis` takes `start_line` only as a finite, non-negative
integer (null, a boolean, a string, a negative or fractional value is
unknown — and the otherwise valid run record stays); `admitRunCheck` admits
only a proven 0 ("a run from line N is not checked", "start line not
proven" — before the other reasons). `checkBasis.uncheckedRun` (pure) is the
STATE: a run in progress (`runInProgress`, the same status frame) whose line
is not a proven 0; ThreeViewer keys it by run id and line
(`_runNotCheckedKey`), so it belongs to the run's identity — never to
`_startRunCheck` having been called or a track existing. On the key's change
`_colEnterNotChecked` lets every owner of an earlier check go: the run check
and its bound beginning, the side job and the entry overlay, the main job
running, parked or resumable (cancelled — `_colReqId` moves on, so its late
replies and a settled rotary's continue are no one's), a finished result
with its context (the card's basis and the program header bound to it,
P6-e: a text that arrives in the run adds no header) and the earlier
preview's verdict; the code marks and the tint go, the hold
(`_colHeldByRun`) is set. While it stands every start path refuses it
(`runCollisionCheck`, `_colPostSide`, `continueCollisionCheck`,
`runEntryCheck`, `_colScheduleAuto` — nothing is scheduled —,
`_startRunCheck`) and `contactViewFor` gives no view: a late pinned parse, a
reconnect (the record and the frame come back the same) or the simulation
switched on mid-run lift nothing. ScrubBar's `collisionRunNotChecked` prop
overrides every result branch (the result, the contact view, the summary,
the card, the earlier verdict — a lagging busy flag and "No moving pairs"
included): the coverage slot says "not checked" in warn, its two words under
each other inside the slot's own width — no box of the bar moves — and is
named "Collision check: not checked · run from line 7"; the two-row form (a
bar under 620 px, its second row as low as the timeline) shows the ⊘ glyph
(`Ban`) instead. The Sim tab's check row "Not checked" (warn), its summary
"Not checked · run from line 7" / "· start line not proven" (the short forms
keep "Not checked"), the "?" "Run from line 7: not checked for collisions —
the check covers a run from the program's beginning only.", the card "This
run is not checked (…)."; without a track (no preview, or the active
program's still loading) the tab has no summary and the bar is not there:
the tab says "This run is not checked (…)." under its empty state. Words
never say the lines before N "were not run" (the skim may move). The lock-out
is the run's COLLISION check only: the program text, the running line, the
tool-change and limit marks and rows stay. With the simulation off this
device shows no check at all (no timeline, no Sim tab) — nothing to name and
nothing re-shown. The run's end (the interpreter idle) starts the idle check
under its existing contract; it proves nothing of the run. Tests:
`checkBasis.test.ts` (the reader's types, `uncheckedRun`, the admission),
`test_command_dispatch` (the AUTO write's arguments against the record, a
paused step keeps N, an unverified record names the line),
`collisions.viewer.spec` "P6-d0" (a pinned parse for a run from line 7 /
an unproven line / the control from 0; a finished Clear through pause, the
simulation off and on and a reconnect; a running check's late replies; a
parked check's settled rotary; the marks that stay; the slot's words with
every box of the bar unmoved at desktop, touch Full HD and portrait; a run
without a preview and the publication that arrives in it),
`program-header.viewer.spec` (the card and a late text in the run); mutations
`docs/reviews/p6d0.mutations.txt`.

**M600 in the preview (collision plan step 3, Codex R102–R104, plan
`docs/reviews/m600-preview.plan.md` Fassung 3)**: the bundled
`tool_touch_off.ngc` runs in the preview (`#<_task> EQ 0`) — it used to be
skipped whole (`o<400> if [#<_task> EQ 1]`): no M6, no positioning moves, the
old tool on. The positioning is the same code in both; preview-only blocks
`o<500>`–`o<540>` guard what a preview cannot reproduce (the log file, M50,
M00/M01, and the two probes). The preview's G38 never trips (full travel,
`#5070 = 0`, measured), so o<520>/o<530> move to the point the tool's TABLE
length trips at (`#3102 + L`, + `#3115` for the edge finder) with the probe
feeds and set `#5061`–`#5069` from `#5420`–`#5428` there, before the retract,
`#5070 = 1` — the routine's own length formula gives L, G10 L1 / G43 H apply
it; `(WEBUI_TOOLLEN_TABLE)` before them pairs with that G43 only (canon
`toollen_events`, wire `toollen_table`: "65.040 mm from the table (assumed)",
never "measured"). Only where the machine's probe would trip there too
(o<510>): a known length, `#3102 ≤ 0`, the trip strictly inside the clamped
fast travel, positive probe feed and retract, a slow probe ending inside the
Z limit (motion refuses a probe END outside, command.c). Else the routine
stops at the probe's start with `(WEBUI_PROBE_UNPREDICTED=<reason>)` — canon
`probe_events`, wire `probe_unpredicted` [seq, tool, reason, line]: from there
EVERY axis is unknown to the program's end (`_frame_unknown`, so every later
motion is a zero-length unknown-start endpoint: no path, time, collision or
limit check — the worker skips them in every limit check; the sweep's note,
the Sim tab's summary "*" and "?", the bar's time "+", the stats rows and the
tool-change row say why, `viewer/probeStop.ts`). Each measurement event
carries the verified MAIN-file call line it belongs to (the rows' 4th
element, `main_file_event_lines` — the same walk as the tool changes; 0 when
not verified; the interpreter's own word since Codex R107, so two call
sites each get theirs): the Sim tab notes a length or a stop on THAT call's
row of THAT tool only (`m600ToolNotes`); one without a verified line, or a
line whose runs differ (a loop), is named in general — Program Stats' "Tool
Lengths" lists every measurement, the summary's "?" counts them (Codex R105
VP-I63: a per-tool note put a later stop on an earlier success and on an
ordinary M6 of the number). A first drawn point after a stop gets no entry
move (`prependEntry`; VP-I62). The task path is pinned to
the routine before the change as a control structure
(`test_tool_touch_off_paths.py`, `scripts/test_fixtures/tool_touch_off.before_preview.ngc`).
`(WEBUI_SUB_END)` precedes every `return` (a return skips the endsub's
marker: the program after it was taken for the call). The routine's M6 is a
canon tool change on the SUB's line: `main_file_tool_changes` ships it at
the verified call line (`CALLER=m600` / `m601` on the wrappers' markers),
else none; an M6 outside every marked span — an unmarked remap body's, a
called file's — at the main-file line the interpreter ran.

WHERE A CALLBACK COMES FROM (Codex R107, measured natively on 2.9.4):
gcode.parse runs LinuxCNC's interpreter in the worker, and its Python face
`interpreter` (built into gcode.so, importable while a parse runs) is that
interpreter's state at every canon callback — `call_level`, `remap_level`,
`filename`, `sequence_number`, the remapped codes running
(`blocks[1..remap_level].executing_remap.name`, "M200", "M600") and each
calling frame's file and the BYTE after the line it called from
(`sub_context[k].position`). next_line fires only when the sequence number
changes — a body line numbered like the main line before it reports
nothing (Codex R107 VP-I61) — so the canon asks the interpreter instead
(`gcode_canon.main_line`: its current line where the main file runs, an
inline or M98 sub's own line too, else the line the deepest main-file frame
called from — a remap trigger, an o-call or M98 line; per occurrence, a
loop's line each time; `%`, CRLF and UTF-8 pinned): the sub spans' call
lines (above), the tool changes, the position-write walk and the
callback-caught writes (below: a remap body's G92 on ITS line 2 was taken
for the main file's line 2, and a body's high numbers ran the walk ahead
of the main file — Codex R107) and a foreign remap's start. Without the
module (`__INTERP__ unavailable`, trace `gcode.interp_state_unavailable`)
every one falls back to the text and a foreign remap stops the preview from
the program's start. Tests: `TestCallLines` (native: another remap's body,
a called file, a loop, an inline and an M98 sub, a `%` CRLF file),
`TestCallerAttribution` (an interpreter double). A program tool without a length (or a row) has an unknown BODY
(`tloEvents.unknownProgramTools`): while it is in the spindle the sweep skips
the tool's own pairs (the machine's are checked), a contact of the tool
restarts after such a stretch, no refinement walks into it — it used to
wear a 60 mm stub. The TOOLSETTER BASIS (plan section 2): the values the
routine reads are the INTERPRETER's; the gateway books them per key
(`_ts_basis`: applied per `_apply_probe_vars` chunk that ended RCS_DONE,
unknown for one that failed / timed out / was cut short, read by a confirmed
read — a synch RCS_DONE (`_synch_interp_params`, see G30) + a new inode, save_parameters writes every
line from the interpreter — assumed from the file at the process's start and
BEFORE any MDI line or AUTO run / step / resume that may write it —
`_cmd_blocking`, the one place every start passes, so neither a cancel nor a
timeout after the write skips it; Codex R105 VP-I60). The parse
ctx carries `toolsetter_ctx` (confirmed values patched into the worker's
parameter copy, #3116 = 0); unknown or never-stored values set
`#<_webui_toolsetter_stop>` by initcode — the routine returns at once,
named from its start. An unconfirmed basis is read back once per version
while a program that runs the routine is loaded (idle, nothing in flight; an
abort cancels it); a change re-parses it (reason `toolsetter`) — since P2a
(machine day F24, plan v2 agreed by Codex R427/R428) only a change of the
EVIDENCED input: `toolsetter_inputs_equal` holds two inputs equal only when
both are fully confirmed (applied or read, nothing assumed, unknown or
missing) with equal patches — an assumed key is read from the worker's own
copy, which the booking does not evidence, so it is equal to nothing; a
preview parsed from the CURRENT revision needs nothing (its view stays
named as it is); across revisions the content decides; the attempt stays
booked per (revision, program identity = path + published source). The
edge is HELD while the basis is assumed and the one read-back of that
attempt has not ended (also in a tick where it is not due only for a
passing reason — a write, a jog, motion, RFL): the read-back books its
outcome (confirmed / failed / aborted / not_admitted); failed or aborted end
the hold (one parse), not_admitted retries until `TS_HOLD_MAX_S` (30 s)
after the booking that left the basis assumed (Codex R430: the attempt and
its identity are taken when the read-back TASK is created, and its
done-callback gives exactly that attempt a terminal outcome — a cancel
before its first step is `aborted`, a binding or unexpected error `failed`;
the first terminal outcome stands, a late completion books only its own
attempt; the read-back, its outcome and the hold use the parse attempt's
identity (revision, path + published source), every outcome traced
`toolsetter.read_back_outcome`); AUTO-ON (no synch) and an
unknown basis are not held (`gcode.reparse_toolsetter_held` /
`_hold_ended`). Another edge that takes the parse while the toolsetter input
differs says so (`gcode.reparse_toolsetter_masked`) and books the attempt.
A probe op (`#3014=` assumed → applied, the routine's call: every key
assumed, the read-back: read) parses nothing when the values are unchanged
— the machine day parsed the 344k-line program once per op. Every DRIFT
re-parse runs at nice 19 (`BulkPipeline.DRIFT_NICE`; a load, connect, schema
or explicit re-parse keeps its priority) — but ONLY when it refreshes a
preview already published for the same file at the same mtime
(`refreshes_published`): a load parse superseded by a drift edge restarts
under the drift's reason, and a pending drift reason can mask a file
change; the operator waits for those, they keep their priority (Fable's
merge check) — on the pinned parse's longer leash and outside the duration
history (both keyed on the priority). The worker's os.nice() answer rides
`gcode.worker_done` as `nice_applied`. "Machine ON in AUTO" (no read-back,
no hold) is the status payload's `enabled` + `task_mode`
(`_machine_on_in_auto`) — its `state` is STAT.state, the RCS execution
status, never STATE_ON. The hold covers ONLY the toolsetter edge: another
edge in the same idle tick (tool_loaded, table_mtime after an M600) parses
with the assumed input — the native measure proves "0 toolsetter parses"
for probe ops with unchanged values, not for a tool measure (P2b).
Native measure: `native_run.py --variant parse-basis`. An M600 /
M601 remap that is not the suite's (`foreign_m600_codes`) is unknown from
the first callback it runs in — the interpreter's remap stack names it,
before anything its body records (Codex R107 VP-I61: its first move was
swept) — and the text adds what the run may do where the preview does not
(a body's branch on a run's input): in text order from the first main-file
line that may call it, its own or another remap's (that remap's body's
moves before the call too), else from the program's start — and from the
start whenever the program calls another file (M98, an o-word of no sub
defined in it), which may run it. What a text MAY write or call is read the
interpreter's way by ONE word reader (`gateway_util.nc_block_norm`: comments
out, whitespace nowhere, a value a number with a sign, `[…]`, a parameter
or a function): `toolsetter_assigned_keys` (`#3 0 0 9=`, `#+3009=`,
`#3009.0=`; a target it does not settle — `##1=`, `#[…]=` — or a line it
cannot read is "any"), `m_code_lines` (`T2M600`, `M+600`; `M[600]`, `M#1`
are candidates), the M98 / M99 flow test (`M[98]` is a call) and the call
sites of `attribute_sub_callers` (`T2M600`, `N5 o <x> c a l l`; a line that
MAY call it leaves a single site unclaimed — the regex missed `T2M600` and
put two calls on the other line, found with VP-I61; so does a line whose
remapped word's body may run the span's marker, `RemapEnv.marks` — a body
with `o<m600> call` makes an m600 span no M600 wrote, Codex R107). A sign
before a value that is no number is unary, recursively (`G-[-10]` and
`G--10` are G10, `M-#1` with #1 = −600 is M600, natively — Codex R107
VP-I64): the reader reads it exactly through signs, and the prefilters let
any run of signs through. Which spellings the
interpreter takes is pinned natively (`scripts/test_fixtures/nc_spellings.json`,
`TestNcSpellings`): a literal reads as a code within 1e-4 (`M599.99999` is
M600, `G91.99999` is G92, `L1.99999` is L2), so every text PREFILTER that
skips a line by its digits accepts the code's integer part or the one below
(`_near_int_parts`, `_POSWRITE_CANDIDATE_RE`, `_G10_CANDIDATE_RE` — proven over
the near forms by `TestNearLiterals`), and `position_write_lines` /
`wcs_rewrite_targets` decide on the reader's words (`GABS[92]` is G92, `G10
L+20 P1` writes G54). A remapped code runs a body the line does not show
(Codex R106): `RemapEnv` (the configured REMAPs, read per MDI by the gateway
and per parse by the worker) answers per code what its body may write and
which remaps it may invoke — every file of the body's name on the path (INI
folder, PROGRAM_PREFIX, SUBROUTINE_PATH), followed through its o-calls and
remapped words; `python=` / `prolog=` / `epilog=`, a missing or unreadable
body, an M98, an unsettled target are "any"; an M whose value the text does
not settle reaches every remapped M (without a P word it is no M98 — the
interpreter refuses that, natively). `toolsetter_assigned_keys` adds the body
writes; the worker's foreign-M600 candidates add every line that may reach
it through another remap (`remap_reach_lines`); an INI the gateway cannot read
makes every line a writer. The shipped configs: M600 writes no basis key on
the 3-axis and XYZAC profiles; on the TWP profile `M#<spindle_stop_m>` may be
one of its python remaps, so every M600 start books the basis assumed until
the read-back (`TestShippedRemapsWriteNoBasisKey`). Named limits:
`#5064`–`#5066` are copied without the wrapped-rotary fold; another writer of
the interpreter (a second GUI, halui) is not seen; a mid-run measurement's
rest check is its own later plan.
THE PROBE'S BRAKING RANGE (plan `docs/reviews/parity-ef.plan.md` F,
Codex R122–R125): LinuxCNC stores the feedback position at the trip
(`control.c` `process_probe_inputs`: `probedPos = carte_pos_fb`, then
`tpAbort`) and brakes along the probe line, so the machine stops BELOW the
trip point P (2.13 mm at F2000 on the XYZAC sim). The preview branch goes
on past P by the MODELED distance h = v·t + v²/a — v the probe feed capped by
(1 − `OFFSET_AV_RATIO`) · `[AXIS_Z] MAX_VELOCITY` and `[TRAJ]
MAX_LINEAR_VELOCITY`, a the same share of `MAX_ACCELERATION` (v²/a is
v²/(2·a/2): a parabolic blend halves the acceleration, `tc.c`
`tcGetOverallMaxAccel`; the probes follow a collinear move or a reversal, so
no kink reduction — text-guarded), t four servo periods (an ideal probe input:
up to two until motion reads it and stores P, two more until the trajectory
brakes — measured on the XYZAC sim, `viewer-palette-fest.r127.f5.txt` and `viewer-palette-fest.r128.f5.txt`; with two
the model fell short by the read delay in every G64 case) — never past the
move's commanded end; the routine's own retract starts
there and a preview leg climbs to P + retract: the hull H = [P − h, P + r]
every stop and retract lies in (only Z moves between the probes and the
drive-free G53 Z0 — text-guarded). `#5061…#5070` and the length stay at P.
On the wire `probe_bands` [seq_start, seq_end, tool, line] (the segments
inside, every vertex a decimation anchor) and `probe_notes` [seq, tool,
reason, line] (`retract` inside the range, a possible `slow_limit`,
`brake_unknown` without the INI values). The client: track `band` (the range
changes NO contact state — no onset, no separation: a possible feed contact
must not make a later rapid a benign retract, nor a later certain hit its
continuation; its touches are `possible` records — a certain contact begun
before continues on them, a certain sample upgrades a record, a possible one
never feeds the re-entry rule; the range's end pose, the first sample of the
segment after it, does not count as that line's sample — Codex R126 VP-I74;
the move after the range rises to machine Z0, text-guarded, so the poses
past its end vertex are real) and `cond` (every point after a trip point): the check's notes say the range is modeled, not
certified, and "After the measurement at L7, this path assumes the table
length and the modeled successful probe sequence. Probe timing and the
resulting tool offset are not verified" — NO delay number (a program may
compute or branch on the measured value, Codex R124) — so every program with
a predicted measurement reads "Clear*", on the sim too; the Sim tab's rows
after a trip point carry "conditional — after the measurement at L7"; the
measurement's warnings stand in Program Stats too, per run in execution order
(VP-I75); an external Z offset at the check's basis — enabled, a value left,
or not read (never an "off" nobody read) — is named for the range and the path
after it (`CheckBasis.eoffsetZ/eoffsetEnabled`, `run_basis.start.eoffset_*`,
VP-I76). The
parity gate checks COVERAGE there: truth→sim over the whole path, sim→truth
without the range's samples (simDump `band`), the hull's reach past the
truth reported apart (`scripts/test_parity_compare.py`). Named: no probe
chain is admitted (a real input's latency shortens the measured length and
deepens the stop — a machine/probe contract is a later step); the range's
time is estimated; G38 outside the routine is unchanged. Tests: `test_m600_preview_worker.py`
(native, `native_start_probe.py` with the shipped routine and a tool data
mmap — libtooldata needs 1001 comment pointers — and a check that the
preview never writes it), `test_toolsetter_basis.py`,
`toolChangePayloads.test.ts` (the native payloads through decode, track and
sweep), `probeStop.test.ts`, `sim-panel.viewer.spec`; the braking range:
`TestBrakingRange`, `test_tool_touch_off_paths.py` (only Z inside it, collinear
approach / reversal), `collision.test.ts` ("a probe's braking range"),
`simRows.test.ts`, `previewDecode.test.ts`, `scripts/test_parity_compare.py`.

**Start tool state + verify at the actual offset (VP-I20, Codex R51–R57,
2026-10-01)**: the machine runs every move before a program's own G43/G49
under its INHERITED modal G43 (live-confirmed: `G0 Z-100` lands at −100 +
G54 + the applied offset for G43.1 Z12.345 / G49 / G43 H13), but the parse's
interpreter used to start at offset 0 — Z45 under a start offset of 10 ran
at Z55 and was not reported. The worker reads the start ONCE
(`start_tlo_seed`: the gates' `applied_tlo` override, else a pinned parse's
seed, else STAT — 490 → G49 start, a G43-family code → `G43.1` with the
applied vector), seeds it as an init line after the rotary sync, and ships
it as `tlo_start` / `start_known` (+ `start_mode` on `__TLO__`). An unknown
start (no mode, not finite, an A–W component, a pinned seed without a mode)
seeds nothing and gives NO limit verdict (`violations: null`,
`violations_reason: "start_unknown"`, stats "Not validated (start tool
offset unknown)"). A `%`-delimited file has an INIT PHASE
(`PreviewCanon.percent_delimited` from `percent_delimiter_line`): LinuxCNC
reports the `%` line as sequence 1 (whatever blank lines precede it) and runs
the initcode block right after it, so its callbacks arrive numbered 1 — it
used to record the rotary sync as a phantom zero-length point at program
0,0,0 and the seed as a TLO row. The phase is the observed ORDER (from that
next_line to the next one, then never again — a subroutine's line 1 is
program), never a line number (Codex R58 VP-I22). The idle edge
(`evaluate_start_drift`) fires on ANY actual change of the start (> 1e-9,
mode included; no tolerance — two samples prove nothing, Codex R54): reason
`tool_offset` → a VERIFY parse at the live offset: the gateway hands the
worker the published bytes (`verify_against`, temp file), the worker
compares its encoded payload (`compare_preview_payloads`): the published
one NORMALISED to the new start — points before the first TLO row p +
tlo_start_old − tlo_start_new within float32 precision, every later point
bit-equal, the rows byte-equal (they are the offset of every later point —
the client uses an offset TWICE, axis position and tip/body, Codex VP55-01),
bounds recomputed, every other field byte-equal. Same → `__SAME__`, no
stdout, no version bump: only the TOOL BASIS moves (`BulkPipeline.tool_basis`,
status `preview_tool_basis` {file, version, xyz} while it differs from
`tlo_start`), and previewWorker re-decodes the SAME bytes it kept
(`normalizeToToolBasis` — every basis from the original data) so the prefix
re-tips — only for exactly that FILE and version (a basis naming another
file is never applied; the payload falls back to its own start, Codex R58
VP-I24), and until that decode is on screen the preview counts as being
refreshed (`previewBasisPending` → the same "checking" line, muted path,
sweep findings dropped and not restarted; only the matching reply ends it,
never an older one or a worker error — VP-I23). A reply is checked against
the decode WANTED now (`_previewWantKey`), not the one sent last: a return
to the basis already on screen ends the wait at once and drops the reply
still out for the other basis (Codex R59); ThreeViewer `_programTool()` / ScrubBar resolve the pre-first-row
offset to the payload's `toolBasis` (a payload without a known start keeps
the live offset). The RUN playhead never does: it inverts the live joints
with the LIVE applied offset (`runDisplay.liveWcsOf` → `machineFromJoints`
and the watcher) — the joints are physical under the machine's actual G43
state, the basis is the parse's. With the basis (975442b8 to 2026-12-20) a
program parsed under G49 that then applied its own G43 put the pose a tool
length off in Z, and the playhead attached to every vertical move at the
same XY: the operator's progress bar jumped to 8 % / 99 % at each pass
change (plan run-playhead v3, `runDisplay.test.ts`). A missing or partial
live offset is unknown, never a zero, and so are missing joints — alone or
together: that frame claims nothing (no playhead, no cum, no line state, no
sub state, not off path) and the next valid one re-localises (Codex R721
MT721-02, R723 MT-I182). The run's START (run playhead B, `viewer/runStartGuard.ts`): the
machine stands where the last run ended for the first frames of a re-run, which
projected onto this program's END (the 99 % flash). At a FRESH observed start
(the NEWEST explicit idle adopted qualifying on the same connection and
visibility epoch, its supplying frame received ≤ 1000 ms before the edge's —
both receipts on the WS worker's clock, the page's lag to the adoption not
counted (Codex R742 Q742-1: a slow page adopting in batches aged fresh frames
past the bound); an idle that cannot be the reference leaves none; AUTO, a
valid pose; `statusAdoptionOf`; every observed AUTO edge emits
`run.start_guard` with its decision, the receipt gap, each side's lag and the
old age, Q742-2) a guard holds every
claim while the configured joints stand at the idle pose (`viewer_init`
`joints` / `joint_linear` / `linear_unit`: 0.01 mm in the declared unit,
0.01°), the line SUPPRESS on every path; the first move ends it for the run.
The last run's `motion_line` stays locked until a new positive line, and the
timeline shows no position from the last run until this run's first own
(`runStartPos`: the start the run record proves — a NEW run id against the
last adopted idle; a gateway start whose last idle already carries its id
stays unproven, never an older start line from coalesced frames (Codex R739
MT739-03) — else none: no thumb, no time, no percent). Until that first own
position after a guarded start, ONLY the run's own line places it (rule 8,
Fable R738 F1, Codex R739 MT739-01/02): its `motion_line` as ONE contiguous,
trusted main-program span (`mainLineSpan`, the start line's check), projected
over exactly that span's segments (`ownLineSegments` → `projectOntoTrack(…,
segs)`) — no cum window (it reached the neighbour lines), no full scan, no
latch: a miss keeps the proven start (or nothing) and the next frame tries
again. A program ending at a park point on its own last section otherwise came
back at its old end with the first move. A frame whose line is no such span —
a subroutine's or a remap's line (a program opening with an M600 or a call),
a recurring or untrusted line, none — claims NOTHING (SUPPRESS, like the
standing guard): no position, no sub hint, no Program-tab row; never off path,
whose rescue lit the main row of the sub's line number (round gate rg-fixb3).
Every gap during that wait keeps SUPPRESS too — no offset, no joints, no track,
a replaced track (Codex R740 MT-I198: null let the code panel and the bar take
the raw `motion_line`); the own-line check holds no track past its unload
(MT-I199). A line whose segments are all `brk` (a frame relabel, an unknown
start's connector — on the operator's program the X/Y rapid right after the
opening M600) has nothing to project and claims nothing either (Q740-4).
A MISS of that first projection (the machine away from the line's segments)
claims nothing either — no off path, no rescue (Codex R741 Q741-1 (a)): the
line NUMBER is the only evidence, and a subroutine's motion the preview does
not contain (the toolsetter's real G38 probes, lines 453 and 520 of
`tool_touch_off.ngc`; the preview takes the other branch) carries the number of
a main line in a program that long — the rescue lit that main row for the whole
probe (Fable R740 F2). The rescue applies again after the first own position.
So every guarded start shows no position and no row until its first move ON its
own main-program line — through an opening M600 or subroutine, and for good
when all motion is in a subroutine or in a main-program line that recurs (a
loop body) (accepted, R739–R741). The limit that stays: such a foreign motion
within the tolerance of the same-numbered main line's segments takes a place
there (named, R741). A run's state belongs to its connection, visibility epoch
and run id: a change seen only while running discards the pose, the idle
reference, the start and the projection (Codex R738 MT-I195), and the run then
WAITS for its own main line like a guarded start (Codex R741 MT-I200, Fable
F3: A here brought the old end back when a tab change or a socket gap fell in
an opening M600) — a still locked line stays locked, else the last positive
line before the gap is locked, shown end or not (the park's own line would
place the new run at the old end; Codex R742: no B run's last frame reached
the end exactly, 399.98 before the gap gave 549.9); the first positive line
seen behind the change is locked too when it differs (Fable R743 F1: the gap
may hide the old run's tail — line 30 before it, the old 229 after it gave
550); a positive line that is neither releases it. A second change before
the release keeps every line locked so far and adds its own first one (Codex
R744 MT-I201: replacing it let the old 229 back at 549.9 — 30, then 229 in a
frame without the visibility epoch, then 248 with the new one). The price: a
run that goes on behind the change waits one more line, the common case; a
run that repeats only locked lines (two ordinary main lines too) shows no
position until its end, and a run whose motion is all in a subroutine or a
recurring loop line shows none after a change of owner for good (the same
limit as a guarded start). At a guarded start rule 6 locks the idle's line
only: a run that ends and starts again inside one adoption (an idle with
motion_line 0 at X 399.9, then hidden in the buffer the run ending at 400 on
229 and the next starting there on 229 — the watcher sees the first idle and
the last run) can show the end (550, `armed` at 700 ms; with 229 already in
the first idle the place stays empty; left, Codex R744 Q744-2, R745 — locking the start's first line as well swallowed a
real first line 19 at 55 and 60; a run change the buffer saw but hid would
tell them apart). A first view in the middle of a run (no owner before) is A
until the first change of owner — the first frame with the confirmed
visibility epoch after frames without one counts (a page load or a tab shown
takes the epoch null → N: the position goes and comes back at the next own
line; one connection proves no unbroken visibility, Codex R744 Q744-3). A
bar rebuilt during a run takes its place at the mount (MT-I196). Anything
unproven: no guard. Different → the verify parse is the re-parse, published.
Banner reason "tool offset changed — checking" (in the HUD's "?"). A pinned parse seeds the tool
basis. Tests: `native_start_probe.py` behind `test_start_tlo_worker.py`
(one fresh process per case; Codex's R54/R53 counterexamples differ, his R55
pair and heavy_test's shape compare same), `viewer/toolBasis.test.ts` (real
payloads `scripts/test_fixtures/tool_basis_pairs.json`, regenerated by
`scripts/gen_tool_basis_fixture.py`, through decode, track, part frame,
scrub pose and sweep both ways), `collisions.viewer.spec`. The goldens are
pinned to a G49 start (`preview_gate.GOLDEN_APPLIED_TLO`). Schema 10 (the
start state + the `%` init phase) shipped at the suite stop of 2026-10-01:
the four goldens (`3axis` haus / kontur / 1001 against a headless boot,
`twp_gantry` against the gantry sim) moved in the schema field alone — none
of them is a `%` program on a rotary config. Schema 11 (the suite stop of
2026-10-11: the keys of the unknown positions after a tool change, M600 in the
preview, the braking range and the start-dependent beginning — see
`gateway_util.PREVIEW_SCHEMA`): the same four goldens moved in the schema
field, haus and kontur also by +4 feed points — the braking range's legs
inside their M600's band (untrusted routine lines; plan parity-ef F) — and
the 73 native payload fixtures in the stamp alone.

**The lifetime of a calculation (P2b-3 / P2b-2, 2026-11-23, plan v4 agreed
Codex R439–R442, `lcnc-gateway/calc_lifetime.py`)**: a parse used to be dropped
only by `cancel_inflight` from the event loop, and its publication checked
nothing — a parse ending between a write's admission and its return, or after
an unload, published inputs the controller no longer held. Now:
- *The generation.* `Generation` (program, inputs) lives under ONE
  `threading.Lock`. Every input write BEGINS by bumping it — in its own write
  thread, after its last admission and the second Link check, immediately
  before the effect (`_cmd_blocking`, decided by the write's EFFECT:
  `input_write_class` — every MDI line, a switch to MDI/AUTO (task synchs the
  parameters), the synch, the table reload; never MANUAL, never a no-op
  switch; a program start is the AUTO exception). The file writers own their
  effect from right before the file changes to their ACTUAL end
  (`_file_effect`: an observer of the running action, else of an action of
  its own — an HTTP writer has no queue hold; `done` when the writer
  returned, `unknown` when it raised; Codex R446 MT-I25; a running writer
  is ended neither by a controller abort nor by its 300 s limit — past it it
  is named, `action.file_overdue`, and holds on, R447): tool table,
  parameter file, a program the published or running parse reads, every
  macro publish/delete/rename — a publish, its after_publish and a rollback
  are ONE held commit (R447); the HTTP tool import (table, reload,
  metadata) is ONE action `tool_import`. A load or unload is a new program
  generation (`_program_began`). A parse snapshots the generation before its
  first input read; its publication (and the verify path's basis) runs under
  the same lock in one step — check, fields, `preview_version` last, no await,
  no I/O — or is discarded (`gcode.parse_discarded {why, gen_at_spawn,
  gen_now}`; under the same program `reparse_pending` "discarded:<why>"). A
  running parse of an older generation is cancelled by the poll loop
  (`inflight_outdated`, reason `generation`).
- *The action.* An admitted `input_action` command (`command_policy.
  COMMAND_EFFECTS`, every command of COMMAND_GATES classified) HOLDS a new
  idle parse from its enqueue to its handler task's end — released on the
  supersede by a stop, the disconnect drop and the task's end, however it
  ends. Each input write gets an observer: PENDING before the write, the NML
  buffer's serial booked after it, ended only by the start claims' completion
  decision (`gateway_util.controller_done`) or a named outcome (aborted at
  abort / E-Stop, link_lost, unknown past its class limit: routine 900 s, MDI
  300 s, mode / synch / table 30 s; a mode switch ends on its echo and the
  target mode). The handler's return is no end (a CALL with wait=None answers
  ok long before the routine ends). The idle parse restarts only with no
  action held or observed and 2 s since the OBSERVED end (`_actions_quiet`,
  `_restart_wait`), then for the interpreter idle and the machine still: a
  RESTART is any schedule of a program generation whose parse was already
  spawned (`spawned_program_gen`), whatever reason cancelled it — a first
  load cancelled unpublished by the switch to AUTO or by a rotary edge stays
  `file_changed` (compared with the last PUBLISHED file) and still waits
  (R446/R447 MT-I28); only a real load — a new program generation not yet
  spawned — never waits; while an unload settles no parse of the program
  starts (`_bulk.unloading`).
- *The decision (P2b-2).* The gateway names its first drift decision after an
  idle transition or an action's end (`drift_decision`: pending / none /
  parse {job, published | why}, each a ROUND with its own number — an idle
  edge opens one without any input write, R446 MT-I26); the decision keeps
  its named job's end itself (the bounded job store may drop it, MT-I27).
  The page's idle check waits for its round at most 3 s (one named
  fallback per round) and for a named parse until its publication is
  adopted (`viewer/driftWait.ts`); repeated frames of a round change
  nothing, an older round's late decision closes nothing. Every idle edge waits for the one open
  toolsetter confirmation (30 s from its anchor, `_drift_edge`).
- Limits named: a load parse still running at Cycle Start is cancelled by the
  switch's begin; the preview then waits, named, for the run's end, idle and
  the quiet window (before P2b the same parse ran on and published under the
  run); measured decision times: an action's end →
  decision 2.0 s, a probe op → its WCS edge 4.05 s (the read-back's own end in
  between opens a newer decision, so the page's wait runs from there).

**The program identity (P2b-F1, plan v3, Codex R449–R451)**: the machine-day check
found a run started before its program's first preview showing the PREVIOUS
program's path, code and timeline under the new name (case c: RUNNING ·
PW_BIG_C.NGC with A2's). Now:
- *The identity.* `program_id = "<epoch>.<gen>"`: the gateway process's epoch
  (never stored) and the program generation THIS load began under
  (`LoadedProgram.request_load(gen=…)` in the write thread, adopted with the load).
  A reload of the same path and A→B→A are new loads; a restored record takes
  the generation at its first sight and is no own load. The status carries it
  beside `active_file` — null while no program is proven (the load window, a
  refused load, an unconfirmed file). Every publication names the identity it
  was SPAWNED under (`published_program`, `preview_origin`, `preview_refresh`,
  the announcements, `run_basis`); "the same program" is that identity at
  every site that compared paths (run_start_check, pinned_ctx,
  refreshes_published, the mid-run table edge, the drift and schema edges,
  `_run_for_pin`, the toolsetter edges, Run from line's `auto_run`).
- *Every load parses.* The load edge is the identity (`preview_file_changed`):
  each load gets its own parse (a reload of the 40 MB program re-parses it —
  ~18.6 s on the VM, accepted, R450 C1); no edge while no program is proven.
  A connect never schedules a parse (a reconnect during a run started an
  unpinned one under it); it announces only the active program's own
  publication.
- *A job is bound at its schedule (R452 MT-I29).* `schedule_refresh` binds
  the path, the job number and the program generation together — the caller
  passes the status's identity of the path (`program_id=st.program_id`), and
  a generation that names another load already schedules nothing
  (`gcode.refresh_schedule_stale`) — and the job carries that identity
  unchanged to its end (`inflight`, `published_program`, its job end). A load
  between the schedule and the job's first step, or during its source hash,
  discards it before its admission and its worker (`gcode.parse_discarded`
  `why: program`, end `discarded`): it never takes the new load's identity,
  asks no restart and does not book the new load's first parse as spawned;
  a load during the worker is the publication's generation check. Before,
  the job re-read the generation at its first step and published file A as
  load B (Codex's probe: `published_program = E.2` for A.ngc).
- *Never a live basis under a run (R450 MT450-01).* The own load's exception
  in `_restart_wait` skips the actions' quiet window only — never `running` or
  `moving`. Every unpinned job checks a FRESH controller read at its begin,
  after the source hash and before its first live-basis read: idle and
  standing, else it ends unpublished (`refused:running` / `moving` /
  `unread`, no worker) and the restart waits, named. A parse begun before the
  start (case b) keeps its rules; F2 (a first PINNED parse at such a start)
  is deferred with its own capture contract.
- *`/preview` serves ONE tuple* (version, identity, gz, raw), read once; a
  request for another (`v`, `p`) pair is 409 `superseded`, `no-store`; the
  worker checks `X-Preview-Version` / `X-Preview-Program` before its cache —
  a missing or other name is a named protocol error; a 409 ends the load job.
- *The page's gate (`ws/bulkData.ts`).* What arrived is HELD with its
  binding; `viewerGcode` / `gcodeContent` are exposed only while they belong
  to the status's identity — so the path, the timeline, the check, the
  marks, the code lines, the line mapping and the run projection
  (`runDisplay.ts`, simulation off too) show nothing of another program.
  The 3D view DRAWS nothing of it either (the pre-update check 2026-11-24:
  case (c) kept A2's path green through C's run while every word said
  "Preview after the run" — the null the gate hands only re-read the wanted
  key): when the shown preview becomes null, ThreeViewer's
  `_clearShownPreview` draws the unload's own empty payload — the path, its
  box and its limit overlay go, the controller keeps the empty payload for a
  rebuild (a line-mode or LOD change), a part-frame reply or a bake still out
  draws nothing, `drawnKey` is null, the frame is rendered again; the
  collision result goes with the viewerGcode watcher, the run's playhead
  with its track (runDisplay), the simulation mode exits with its base track
  (ScrubBar). Only the program's own publication draws again. The guards
  read the SCENE, never the gate: the path box per frame, the path ledger,
  the rendered path colour's pixels (program-identity.spec), the controller's
  empty state through a rebuild (toolpathController.test), and the native
  cases' canvas. The way back is guarded too (Fable on R455): the same load
  shown again after a blink of its identity is DRAWN again from its held
  payload (box, key, ledger and pixels as before, nothing fetched), and the
  hidden viewer canvas equals the canvas a real unload leaves of a drawn
  program pixel for pixel (program-identity.spec; the part frame's held
  replies in bake-hold.viewer.spec from Codex R455's probes, the run's
  playhead in runDisplay.test).
  Per kind of data (R450 MT450-02): the text needs its identity AND its proof
  (`X-Program-Source` = the announcement's `origin.source`), else it is
  named ("differs" / "failed") and gives no line mapping or text-bound
  control; the line marks need text and payload of ONE publication
  (`gcodeLinesBound`). A preview job's load error is held with its job's
  identity (the worker answer's `programId`, never the active one at
  arrival) and `previewLoadError` shows it only while that load is active —
  an error of the old load, already set or arriving late between the new
  load's status and its announcement, never says "3D preview load failed"
  under the new one (R452 MT-I31); its console log stays; the worker's own
  failure (`onerror`, no job's answer) and the surface / grid channels
  belong to no load. Hidden is no load in flight: both revisions equal, no
  start lock; a failed or unproven text ends `loading`. Edit, Run from line
  (`auto_run.program_id`) and the editor's conflict and save completion bind
  to the identity (the own reload's reply names its load; the status decides
  what shows). The session takes its own reload's load once the status shows
  exactly the load the reply named, checked on a change of EITHER identity —
  reply first or status first (R452 MT-I30: a status that came first was
  never adopted and "Program changed …" stood over the own reload); only the
  concrete session that asked, still open, takes it — a foreign load shown
  meanwhile stays a conflict, a session opened after the reply takes nothing.
  A reconnect keeps the view only with unchanged identity, version and decode
  basis (R450 MT450-03).
- *The wait, named (`preview_wait`, every frame).* While the active program
  has no publication of its own and no parse of it is scheduled or running:
  EVERY reason (`running` / `moving`, every `held:` / `observed:` / `overdue:`
  action, `debounce`, `settle:rotary`, `unloading`) and the last unpublished
  job's end; no deadline; replaced by a new load, ended by its job's schedule
  (`preview_refresh` names that job from the schedule on: `phase` starting /
  running, `first`). It decides nothing. `previewWait.ts` is the ONE state
  decider for the HUD line, the code panel, the Sim tab and the run banner's
  "PREVIEW AFTER THE RUN" (only while running from an unverified start; an
  open writer named; no promise from a deadline).

**Re-parse cancel-and-restart + visibility (2026-09-05)**: every drift
edge above used to be gated on "no parse running", so an edge raised
DURING a parse (a touch-off while the rotary-drift parse from → Zero
still ran — every zeroing sequence, live) was not evaluated until that
parse published and then queued a second full parse behind it: 41–167 s
to a correct preview on a 1.18 M-line program. Now `BulkPipeline.inflight`
holds the running parse's input snapshot (rotary seed, kins seed, flat
WCS offsets, file + mtime) and the poll loop evaluates the same edges
against it under the same idle gate, settle guards and 2 s debounce
(`inflight_stale_reason`, pure); a hit CANCELS the worker
(`cancel_inflight`: SIGTERM — inside `gcode.parse` the handler's
SystemExit becomes `interp_error` → exit 3 within ~100 ms, temp dir
removed; SIGKILL fallback after 2 s; `gcode.reparse_superseded` /
`gcode.parse_cancelled`) and `reparse_pending` restarts it under the
specific edge (`wcsoff:G54:x`, `rotary:A`, `kins:type`, …) — the
scheduled reason is that edge, never a bare "drift". A running parse for
the CURRENT file+mtime is never superseded by its own file edge
(`preview_file_edge_action` — `file_changed` holds until the publish;
the first acceptance run killed every load parse 33 ms after spawn).
The worker has NO total time limit (machine day 2026-12-05, M1: a 21 MB
program on the N100 ran past its `max(60 s, 3× expected)` timeout,
published nothing, and the file edge — true until a publication —
scheduled the same parse with the same timeout, forever). The worker
witnesses its progress on its own pipe (`LCNC_PREVIEW_WITNESS_FD`, never
stderr — a reporter-thread line could land inside a long stderr line): the
native read loop's `check_abort` (LinuxCNC 2.9.x calls it after a returned
read, once a new second began) writes `TICK`, every later phase its start
once (`PHASE`), its long loops a moved count (`PROGRESS`, from a reporter
thread only when the count moved — a stuck loop falls silent). The gateway
(`run_witnessed`, `WitnessTracker`) reads stdin/stdout/stderr on their own
threads and kills — and reaps — the worker only after `PARSE_STALL_S`
(60 s; ×3 niced) without a witness, from the spawn; a repeated line is no
witness; the witness pipe's EOF is no end of the worker (its deadline stays
until the process ends), reaping and the pipe threads are bounded, and a
failed spawn closes every descriptor (Codex R585 MT-I94). The long limit
checks witness through `gateway_util.PROGRESS_HOOK` (the worker installs
its count): a witness per segment in the world / TRSRN Python loops, per
piece of `_TRSRN_CHUNK` segments of the vectorized TRSRN extremes (R585
MT-I93: a finite TCP program of 160 000 segments computed 61 s in
`outside-flags` without a witness; now it publishes, and a check step that
really stands still ends as `stalled`). Two work bounds in the worker (`WORK_BOUNDS`, passed in
`LCNC_PREVIEW_WORK_BOUNDS`, never the context — the parse's identity):
`seg_cap` stored segments (checked before the segment is stored, arc pieces
count; half this machine's memory at the measured 1.6 KB per segment —
never above that budget, memory unknown: 500 000, named — R585 MT-I96) and `quiet_ticks` read checks in a row without a new stored segment
(a feed word, an offset or any other callback resets nothing — Codex R584's
endless F100/F101). The words name the bound (`__CAP__` → "path over N
segments", "no new path in N read checks (S s)"), never an endless loop.
ONE failure is ONE attempt (`failed_attempt`, MT583-02/R584): keyed by the
program identity, the file time, the source and `attempt_key` — the
context without the verify temp file and the priority, the rotary seed, the
WCS offsets, the start tool state, the live joint window and the tool table
— checked at every job's start (any edge) and, through the poller's
observer `failed_holds` (the same `live_ctx` / `live_seeds` the job reads,
no publication needed), before the file edge; a changed input clears it,
the operator's Reparse or a reload starts a new attempt, a supersede is no
failure. A worker that did not start is the attempt's failure too. The envelope
carries `preview_failed` {program_id, file, why, detail, job}; the banner
says "Preview stopped — <detail> — reload to retry" (below a running
re-parse) and the protocol logs each failed attempt once. The gateway also keeps
`preview_invalid` {program_id, version}: the publication a failed attempt
could not replace — APART from the attempt lock: a Reparse or a changed
input allows a new attempt, but only a publication, a verify-same or an
unload make the shown publication current again (Codex R586 MT-I95 B).
The PAGE keeps, PER LOAD and independent of what it shows, the BOUND of
what it was told is invalid (`previewValidity.ts`, `stepMemory`): the
highest version a failed attempt could not replace (`preview_failed.version`)
or the gateway named invalid (`preview_invalid.version`). A load's versions
only grow, so a shown version AT OR BELOW the bound is invalid — a page
behind the server (Codex R589), the very version arriving late after the
markers are gone (R590), the old bytes while the replacement fetches or
fails (R587) — and one ABOVE it is current: a replacement adopted, even
before the status that still names the old failure (R588). The gateway
dropping its markers proves nothing on the page; the one other release is
`preview_revalidated` {program_id, version} — a verify-same naming exactly a
version at the bound — current again until a later report covers it anew.
A load's first failed parse (version null) sets no bound: nothing shown is
no current preview, its later first success is current; another load starts
afresh — only another NON-null one (a frame without an active load keeps
the memory); another load's path still on screen while the active load's
attempt failed is not current either (the viewer clears it at the load
change anyway). The gateway's level edges — the idle drift edges and the
mid-run table edge — ask the failure marker BEFORE they schedule (the
job-start check came after the schedule and the source hash: the file was
hashed and `preview_refresh` flipped every debounce period); a pinned
marker compares its own run context and seeds with the live table and
window, so a new table change is a new attempt. `shownPreviewInvalid` is the ONE rule: nothing shown while the active
load's attempt failed, or the shown version at or below its bound — the
drawn path is stale, its check not current, a running simulation ends
(playback with it) and none starts ("Preview stopped — reload to retry"),
the start's page check is "not checked" (R585/R586 MT-I95). The runner
gives every exit after the spawn ONE bounded finish in the worker's own
process group (`start_new_session`): an error in the watch loop still kills
and reaps, a reader's error or a pipe held past the worker's end (a
descendant: the group is killed) is a `WorkerTransportError` — a failure,
never a short payload published (R586 MT-I94). `expected_ms` (the last measured publish, else 1.2 ms/byte) is the
progress display only. While a parse runs the status envelope
carries `preview_refresh` {reason, file, expected_ms, started_ms,
queued, superseded}: App.vue shows a warn banner with the reason in
operator wording (`previewRefreshLabel`), a locally ticked elapsed clock
and a progress track that never reaches 100 % on its own, the viewer HUD
shows ONE line "Preview re-parsing" with the same bar — the reason only in
its "?" ("Why: …", operator 2026-10-01: the reason took width) — and the
drawn toolpath is MUTED
(`toolpathController.setStale`: an OPAQUE colour mix toward the scene
background at the `--opacity-disabled` ratio — never alpha; a million
blended segments held the Mac's GPU 3 frames behind during every re-parse,
measured with the viewerPerf probe 2026-09-09) while a parse runs
or the payload's offsets / tool length are known stale. The stale-offsets
LINE ("Preview uses older offsets — re-parses when idle") shows at once
only during a run; in standstill the gateway re-parses within its
debounce, so it waits 5 s for that re-parse and shows only if none began
(live look 2026-10-01: it flashed before every "Preview re-parsing"). Parse speed on
the same program (identity, this VM): ~23 s → ~15 s quiet / ~23 s while
a VM-local tab decodes the previous publish — the comment-strip fast
path, the canon's WCS snapshot only on a setter call, and the vectorized
limit checks (below).

**The program's start-dependent beginning (plan `docs/reviews/parity-ef.plan.md`
E, Fassung 7, Codex R122–R133)**: X, Y, Z stand where the machine stands when
the program starts — a value no parse knows. The canon books per callback the
axes whose value still DEPENDS on it (`dep`, bit 0 X, 1 Y, 2 Z): every axis at
the program's first callback (`_begin_program`, before the walk of the
call-less lines up to it — R132 VP-I78), leaving `dep` only when a block
commands it absolutely — the interpreter's own words (`blocks[0].x_flag…`,
`g_modes[0]` 530 / 280 / 300, `distance_mode`), never a changed value (`G0 X0`
at a believed X0 commands X); G28/G30 legs free the stored position only as
the two traverses. Out of scope — an arc whose plane holds a dependent axis, a
cycle, a probe, a turned XY frame, a labeling that is not identity (an unread
live kins type is identity only where the declared kinematics cannot switch,
VP-I81), the interpreter's own M6 moves (line −1), a feed leg of G28/G30 — the
axes become `stale` (`_to_stale`: unknown is never dependent too, VP-I79);
without the interpreter's words X/Y/Z are unknown from the start and the wire
says so (`start_dep_unavailable`, VP-I80). A write FROM a dependent axis
(G92, L20, G28.1 …) is unknown to the end; an explicit main-file line is no
cause in `foreign` text either when the interpreter places the callback in
the main file (the TWP corpus's `g10 l2 p0 …`). A write the canon cannot see
— an inline sub's G30.1, a called file's, a remap body's — is decided by
EXISTENCE (R133 VP-I88): `RemapEnv.pos_writes` follows the text (its own
lines out of text order), its o-call files and remap bodies; a bound suite
Python hook writes nothing from the position by itself (its executed G-code
is test-pinned), the content-pinned routine neither (its reads come first);
any such write sets `start_writes_untracked`, a note and the "*" on the base
and every bound track, wherever it runs (named limit: a write after X, Y, Z
are known counts too). X, Y or Z unknown at the program's FIRST point (a tool
change at a position no parse sees, a turned or world frame, a write before
it) ships `start_unbound` (VP-I84): no entry move, no binding, the beginning
named "not checked" whatever K is — at K = 0 the first move alone, its XYZ end
commanded whole (`startDependent` on its line; one point = the whole program,
"Not checked"); the bar reads "Clear · start not checked" idle and in a run,
never "Clear" alone (Codex R134). A position READ (`#5420`–`#5428`,
`#<_x>`, `#<_abs_x>` …) of a dependent or unknown axis makes every axis
unknown to the end (reason `position_read`, `position_read_lines`): in text
order by the walk and the line's first callback (before its motion), in remap
bodies on the interpreter's stack (`RemapEnv.reads`: ngc bodies followed;
`python=` / `prolog=` / `epilog=` each, bound only for the suite's TWP Python
entries — `SUITE_PY_READS`, every link of the call graph matched to the code
object the worker compiles from the sha256-pinned sources, natively
`sys.modules["remap"].<name>`, R129–R131), out of order from the start. The
bundled routine marks its reads (`WEBUI_POS_SAVE` / `_RETURN` / `_READ=<axes>`,
content-pinned `MARKED_POS_ROUTINES`): the return takes the saved state. The
worker ships per stream a PREFIX of masks, time bases (1 rapid, 2 G94 at F, 3
a feed it cannot time) and F (`*_dep`, `*_dep_basis`, `*_dep_f`), anchors RDP
at every change, gives dependent axes no limit verdict (NaN), and ships
`start_believed` (the first point's epoch, shifted with the tool basis like a
point before the first TLO row — verify and `normalizeToToolBasis`).
**The believed start** (P6-a, machine-day F9, plan
`docs/reviews/maschinentag.r457.p6a-plan-v3.md`, Codex R456/R457, rule 1) is
the interpreter's position `current_*` READ IN THE CALLBACK THAT RECORDS THE
PROGRAM'S FIRST POINT (`gcode_canon._start_read`): at a motion callback every
converter of the blocks before has returned (frame, unit, offset — the
interpreter's re-expression AND the canon's applied offsets) and the
interpreter has not yet written the move's end (interp_convert.cc
convert_straight 4835 → 4838), so it is what the point's unaddressed axes are
made of — also after the offline resync an M6 / M61 / G10 L0 / probe makes
(`refresh_actual_position`: gcodemodule's last endpoint, zero before any).
Divided into the canon's inch as gcodemodule divides a coordinate (mm only,
`USE_LENGTH_UNITS`), through the canon's own `rotate_and_translate` (the
point's epoch), re-based from the tool offset in effect to the one at the
program's begin (`_start_tlo`, `startTlo` in `buildEntryTrack`). Read at the
top of each motion entry gcodemodule calls (`straight_traverse`,
`straight_feed` = `straight_probe`, `rigid_tap` after `_enter`; `arc_feed`
after `_ensure_reads` + `_phase`, before its segment count reads `lo`) while
no point is recorded; the read lives only while its callback runs
(`_start_proof`, cleared in `finally`) and only `_next_seq` at the first point
turns it into `start_lo` — no read there (the cutter-compensation queue:
`cutter_comp_side` and radius > 0, the callback runs inside a later block; no
interpreter words; a unit gcodemodule does not convert, CM; a non-finite
value; a recorder no handler covers) is no `start_believed` and
`start_unbound` X, Y, Z — never a guess, never the canon's `lo`. Never the
canon's initial `lo` (machine zero, not program zero: the whole active fixture
off on every config without the rotary sync initcode — the machine day's
`G53 G0 Z0` entry ran to 2 × G54 diagonally, 13.555 s instead of 5.4515 s) and
never a read at the program's begin (there the interpreter may already be in a
frame the canon has not been told, R456 MT456-01, or its position still be
reset before the first motion). `lo` itself is not seeded. OPEN (own
package, with a visible-layer proof): F9-L — the canon's `lo` before point 0
is still machine zero, so an UNKNOWN first point (a tool change at a
TOOL_CHANGE_POSITION, a turned frame) starts its block at machine 0 and an
axis that block never commands counts as known at its end; F9-R — a resync
AFTER the first point (a frame, offset or unit change since the last motion,
then M6 / M61 / G10 L0 / probe; `T1 M6 G43 H1` in one block) moves the
interpreter where the canon's `lo` is not; the comp queue beyond point 0
(`_dep_step` reads the later block's words). Guards: `test_start_dep_worker.py`
(`TestTheReadBelongsToTheFirstPoint`, `TestTheBelievedStartUnderFixtures`,
the metamorphic `TestAFixtureTranslationMovesNoBelievedStart`), the native
payloads under non-zero fixtures in `startDepPayloads.test.ts` (live at the
believed start AND away from it), `e2e/start-believed.viewer.spec.ts` (the
scene's tool tip at the entry's end), `docs/reviews/p6a.mutations.py`. A first
G1 is a zero-length endpoint with its feed basis like a first G0 — kept by the
track with no mask after it too (VP-I85). Client: the
BASE track breaks the segments into points 1..K (K = after the last mask; no
time, not drawn, not checked; the sweep's baseline is point K; the result
names it, `startDependent` — a whole dependent track never reads "Clear").
`viewer/startDep.ts bindBeginning` binds it to a start: Δ = start −
`start_believed` on every dependent axis — the start converted in
`start_believed`'s basis, the tool offset BEFORE the first TLO row (a G43
before the first move shifted Z twice, VP-I83) — the parse's relabels back, each
move timed by its basis (G93/G95: the INI's shortest duration, a lower bound
"+", none without a limit — `axis_vmax` / `traj_vmax`; `depTime` keeps the
earliest cause in execution order, the entry move's own first, and the "?"
names it — VP-I89). The simulation's
entry track binds to the live joints (the first move keeps its kind: a G1
feeds there), its side sweep covers the entry move and the beginning to K
(only the entry move's findings read "entry"); a run check binds to
`run_basis.start.joints` (gateway: copied from the start's poll before any
await — standing, in position, finite; else `joints_why`) beside the base
sweep, merged onto the base axis (`mergeBeginningOntoBase`: the beginning's
findings at cum 0, a named display limit; its range and boundary contacts
are the base's — VP-I87). The bar names the beginning per run check
(`runBeginOf` / `runBeginView`: none, checked once its side result is merged,
still checking only while ITS side sweep runs, no joints, unbound, failed —
a side sweep that ended without a result: an error, the bodies asked twice, a
cancel, a request not built or not sent, joints that bind no start; the "?"
says why, the base result stays, Codex R134 VP-I90) and never says "checked
in full" while it is not checked (VP-I86). `startDepPayloads.test.ts` runs the
viewer's own coordinator functions out of ThreeViewer.vue for it. The parity harness binds to its record's start
joints. Tests: `test_start_dep_worker.py` (native, E10 + R132–R134, `TestPosWrites`),
`suite_py_bind_probe.py`, `startDepPayloads.test.ts`
(`scripts/gen_start_dep_payloads.py`).

## The run check at a confirmed start (start message, plans v2 + v3, Codex R502–R504)

**Path 2 — a start verified against its publication.** `admitRunCheck`
admits an UNPINNED origin for a run only through the record's
`verified_against` (`admitVerifiedStart`, `checkBasis.ts`): the record is
verified, sent, from line 0, its program, version, source, context digest and
tool basis revision are the shown publication's (R462's nine conditions) —
`path: "verified_start"`; a pinned parse made for the run stays
`path: "pinned"`. The gateway projects `verified_against` from the record
only when it is verified (`_begin_run_basis`; its own comparison basis
`_against` never leaves the gateway); `runBasis.ts` reads it null when
inconsistent. The record and `preview_origin` are dropped on disconnect
(`ws/statusStore.ts resetOnClose`): a reconnect admits nothing from an old
frame. The bar names such a check "Run check".

**The job key and the reuse at run entry.** A finished IDLE main result is
taken over by the run only when its job is the run's job: `jobKey(msg, track)`
(`viewer/colJobKey.ts`, FNV-1a in two lanes over a canonical serialisation;
typed arrays by their bytes with type and length) over the worker message
`_colMsgContent` builds — with an EXPLICIT exclusion list
(`JOB_KEY_EXCLUDED`: the message id, the witness, maxShards, sliceMs, the run
generation, the bodies — keyed by the model key — and the track, keyed once by
its publication object's identity, `trackIdentity`). Everything else — the
machine, the live tool, the model key, the WCS, the options, the range — stays
in, so a new field changes the key by itself (Codex R504 point 3). The key is
taken BEFORE the transfer (a transferred buffer reads empty) and never in the
gesture (the hold computes nothing). A running or parked main is not adopted:
`_startRunCheck` posts the run's own job — as a run check (its 20 ms slices;
the general shard rule — the run's 2-shard cap is gone, plan checks v2,
operator 2026-11-26). The program's
start-dependent beginning is always bound to `run_basis.start.joints` as the
run's side job. Guards: `colJobKey.test.ts` (a positive control for the id and
budget fields; negative controls for the eoffset, the tool, the model and a
new option field).

The take-over sets a context of ITS OWN (Codex R517 MT-I56): the card names
the run — its start ("The run's start (run N)"), the rotary axes at its start
joints, the publication the result was swept on — and says "Taken over from the
check finished before the start — the same inputs as this run's."
(`CheckContext.reused`); it never stays on the idle check's basis. The browser
proofs (`collisions.viewer.spec`, real worker on the 5-axis model, the final
notes and the card): unchanged → no new main job, the idle result's notes, the
card naming the run, released by its end, an abort and a connection change;
the external Z offset enabled at 0, another value, unread, another tool
dimension on the same model and a model change → the run's own check with the
notes of its inputs; a taken-over check gets the run's own beginning from its
start joints beside it.

**"Started before the check".** `uncheckedRun` also names a run from line 0
whose record is proven unverified and SENT (`started: true`): the operator
consented to an unchecked start (the start question, safety-and-permissions
"The start question"), so the run is not checked — "Not checked · started
before the check" — never a check of a preview the start was not verified
against.
