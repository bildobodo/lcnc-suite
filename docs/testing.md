# Test suite and acceptance gates

Run from the repository root. `scripts/test_suite.py list` lists the checks.
Use the prepared gateway venv with its runtime dependencies, then install
`lcnc-gateway/requirements-test.txt` into that venv (the same pytest pin CI
uses). Install frontend dependencies with `cd lcnc-webui && npm ci`, and
Playwright Chromium with `npx playwright install --with-deps chromium` there.

| Command | What it checks | LinuxCNC motion |
| --- | --- | --- |
| `python3 scripts/test_suite.py offline` | Backend discovery; frontend lint, production build, units and browser tests | None |
| `python3 scripts/test_suite.py offline --component backend` | Backend discovery plus 5-axis mesh/kinematics acceptance | None; fake controller |
| `python3 scripts/test_suite.py offline --component frontend` | Frontend checks, including recorded parity replay | None |
| `lcnc-gateway/.venv/bin/python scripts/test_suite.py live-twp --ini /path/lcnc_suite_sim_6axis_twp_xyzabc.ini --allow-sim-motion` | Fresh preview goldens, cached-payload parity and plane invariants, mode/button, capture, reorient, touch-off and adverse-path checks | Yes, simulator only |
| `lcnc-gateway/.venv/bin/python scripts/home_step_live_check.py /path/lcnc_suite_sim_<profile>.ini [--group]` | Home / Unhome per axis, the step jog, the MDI line's and the program path's byte limits (package 3a); `--group` the home-group fixture (`<profile>_group.ini`: the installed copy with every HOME_SEQUENCE -1). The target is proven before anything acts (`test_support/live_target.py`, Codex R367 VM-I13): the running INI, a shipped simulator's copy or exactly its group fixture, WEBUI_PORT named (no default), EVERY listener row on it identified (an unnamed one refuses — Codex R368) as the gateway serving that INI | Yes, simulator only |

## The native stage (Codex R282–R285; build step 1)

Cases on the VM's REAL LinuxCNC, run by hand, never beside a gate:
`scripts/native_run.py` takes the ONE heavy lock (`scripts/test_support/heavy_lock.py`, also held by
`round_gate.py`, `perf_matrix.py`, the install probe and `repro-load.sh` — a shell script through the module's
command line, never a bare `flock`: from the LAN stop the return is OWED and only the run's final restore,
its unit's ExecStopPost, settles it; an unreadable marker keeps everyone out), records and stops the LAN sim, builds a run tree
of the tested commit and a confined copy of the profile, checks it before the start, runs the cases and
gives the LAN sim back (`restore_lan.py`, also the unit's ExecStopPost; the return is proven by each recorded
unit's command, environment — a reason names the key, never its value — and working directory, and by the
gateway's serving mode recorded at the take, `GET /`: dev or production with its bundle; an unreadable view or
mode is no return, a mode unreadable at the record refuses the take — Codex R571 MT571-02). Without a running LAN sim it
refuses by name before touching anything (`native_run: refused — the LAN instance is not running`, a
`report.json` with `verdict: REFUSED`; package 4 — it was a TypeError). It runs only as the user unit
`native-run` — the command is in its docstring. Offline guards: `scripts/test_native_stage.py` (the
backend gate's `native-stage` step). Step 2a adds Z probing, M600 with the override lock and the M6 hold;
every routine runs under the M6 helper `test_support/tool_change.py` (nothing confirmed unless declared).
A native evidence in `functions.json` (layer `native`) is "named"
statically; a PASS comes only from a run report of the same commit, profile, case and variant
(`functions.native_status`).
Step 3 (Codex R313–R316) adds the heartbeat chain and the motion controller's period to the servo
stream (`servo_time.py`: time only on the checked `rtapi_app` hash), a client that goes away
(`disconnect-*`, a helper client in its own process, `proto_client.py`), 4 and 8 clients fetching the
preview (`clients-*`) and the HAL latch as the LAST step (`latch-*`, the gateway stopped through
`trip.py`, every stop continued by `restore_lan.continue_stopped`). The delayed latch order is a run
of its own: `native_run.py … --variant latch-delayed` (its rows carry the variant).
The jog lease (P1b) has a run of its own too: `native_run.py … --variant jog-lease`
(home, then a leased jog renewed for 3 s — never interrupted — and one renewed for
1 s, then not: the gateway's expiry notice, its `jog.lease_expired` record with the
axis stopped and the standstill by the position, each observed; the overrun is
reported, never bounded; a counter runs the expiry judge on the renewed jog). The
client renews as the page's main thread does; the real page on the sim with its
main thread blocked is the browser probe, a separate live check.
Who may write (admission stage 3a): `right-disarm-queued`, `right-hb-queued` (a client disarmed, or
silent for 3.5–4 s, while its own reads and a move wait in its queue: what had not begun is refused, the
axis stands in every servo period) and `right-rfl-disarmed` (disarmed in the measurement before run
from line: the measurement ends, then no phase, spindle or start) — in the main run, and alone as
`native_run.py … --variant right`.
What waits for a controller at rest (admission 3b-2 A) is a run of its own, `native_run.py … --variant rest`:
`rest-typo` (a line the interpreter refuses; the next one is refused and moves nothing until Manual),
`rest-reselect` (Manual chosen again clears an error, and is refused without one), `rest-start` (Cycle Start
and Run from line with the spindle start nothing at an error) and `rest-foreign-queue` (another NML client's
queued lines all run before the gateway's own goes out).
Run from line's spindle (3b-2 C) is a run of its own, `native_run.py … --variant rfl-spindle`: the switch to
AUTO refused right behind the spindle start — `rfl-spindle-back` (it goes off again by itself, nothing moves),
`rfl-spindle-ran-before` (a spindle that ran before is not stopped but warned of) — and
`rfl-spindle-handed-over` (a start that succeeds). The first two win a race against the gateway's own writes
and are tried again until they do (`tries` in the row).
The last screen (operator 2026-12-16) is a run of its own, for no other client may live beside it:
`native_run.py … --variant last-screen` — `last-screen-kept` (a reload: 1.5 s without a screen, no trip,
no heartbeat gap over 250 ms), `last-screen-closed` (the heartbeat's last edge 3.0–3.4 s after the close,
the latch with the oneshot's fall, X moving until then and standing after it), `last-screen-back` (a screen
back inside the oneshot's 0.5 s: latched all the same, an E-Stop Reset asked at once refused) and
`last-screen-silent` (a screen stopped with SIGSTOP: it answers no close, the term runs all the same).
In the browser suite (`e2e/jog-lease.spec.ts`) the renewal CADENCE is held on the page's clock
(jog-lease hardening, Codex R439/R440): the clock stands before the gesture, every renewal is
made by an exact 100 ms step of the test's own (never the product's `RENEW_MS`) and waited for
at the mock, the end is proven by a FIFO marker through the same path (the next start and its
end received) — a real-time gap at the mock measured the loaded runner (the P2a merge gate's
443 ms). That the renewals come from the MAIN thread stays the real-time blocked-thread test.
Red proofs: `docs/reviews/jog-lease-hardening.mutations.py`; the stability record under load:
`docs/reviews/jog-lease-hardening.load.sh` (every run reported, no retry).

The toolsetter re-parses a probe op causes (P2a, machine day F24) are a run of their own too:
`native_run.py … --variant parse-basis` (home, a loaded program that runs the routine, a warm-up
probe op, then three probe-z ops with unchanged values in one trace window: the re-parses by
reason — the toolsetter ones judged, a WCS one reported — and every drift parse's priority).
The window closes only after the LAST op's read-back (or the hold for it) ended — PROVEN by a
readable trace: an unreadable, damaged or empty observation keeps it owed (`nc.TraceSlice`,
`nc.pb_owed`, Codex R431) — and then no parse ran for 4 s; a still-open attempt is incomplete,
and so is a read-back that did not confirm, whether or not its one contractual parse is in the
window (the premise is judged before the avoided parses). A `trace.write_lost` of THIS gateway
overlapping the window (`frame_window`'s `losses`) makes both absence proofs incomplete; the
overlap is decided by FILE ORDER (`nc.window_losses`: a report between the marks always counts,
one before the start mark never, one after the end mark only unless its loss began after the
end) — wall-clock fields never take a report out of the window (Codex R432). The progress
reader keeps file order too and treats its own gateway's loss report as an incomplete
observation: the wait proves the end or refuses at its bound. It walks the generations
oldest first and carries the slice's beginning into every newer file (a wall step at a
rotation never drops the newer file); one file read under two names (a rotation during the
read) leaves the order unproven — incomplete (Codex R433). `parse-basis.nice` reads the
priority each drift parse ASKED for (`gcode.spawn_start` nice) and the one the worker's
os.nice() APPLIED (`gcode.worker_done` nice_applied, by job): EVERY drift start needs its own
answer — one without (a failed worker, a lost line), a job without an id, started or answered
twice is incomplete, never filtered out; an applied priority other than 19 is a FAIL (Codex
R435). `docs/reviews/parse-basis.reeval.py` re-judges a stored run with the current judges.
The lifetime of a calculation (P2b, plan v4) has two runs: `native_run.py … --variant p2b` —
an unload while the load's parse of an 80 000-line program runs (`p2b-unload-during-parse`:
superseded for `unload`, nothing of that job published, no parse started after it) and
`tool_measure` (the panel's job) with a program loaded that runs the routine
(`p2b-tool-measure`: exactly ONE drift parse, after the job's `action.ended` and the read-back's
terminal outcome); and `native_run.py … --variant p2b-builds` — a real page
(`test_support/build_count_probe.mjs`, the simulation switched on for its device) through load →
run with M600 → tool change → load: the model builds by the tap's rule (the same for the before
and the after tree), the page's per-instance words where the tree has them (an instance that built
one model generation twice FAILs), the main-thread windows late past 150 ms. Run it at the base
and at the head for the before/after count. The parse waits read the envelope's `preview_refresh`
(`live_session.preview_refresh` — before P2b `_pb_quiet` read it from `data`, where it never is).
The machine day's P4 has a run of its own: `native_run.py … --variant p4` — the E-Stop Reset's
observed outcome (`estop-reset`: resets with the chain closed, held open at `and2.0.in0`, closed
again; the settle window against the measured transition) and a parse error's line on the real task
(`error-line-*`: a tool the table lacks on line 8 — line 8 or none).
P5's probe calibration has a run of its own: `native_run.py … --variant p5` — without a record a job
that reads `#3032` is refused; Reset; a rect-boss calibration of the 3-axis sim's workpiece (a solid
80 × 80 mm body for the control point: touched at 510 / 590 in X and Y, so the offset is half the probe
tool's table diameter) offers its candidate and moves neither the record nor a planted `#3032`; Apply
(record, interpreter, parameter file); the routine as upstream has it (`git show 6c78780c:…`, under a name
of its own in the copy's program folder) measures the same and is warned about; an error and an abort in
the measurement offer nothing, the next calibration still starts; a G20 refuses before any write. Judges:
`eval_cal_*` (offline in `test_native_stage.py`). What the sim cannot show: a POCKET (the windows are
solid bodies) — owed at the machine. The interpreter goldens (`test_cal_routines.py`) run `rs274` under a
HOME of their own: it recreates `$HOME/.tool.mmap`, which a running LinuxCNC maps (2026-11-24: the first
runs replaced the live sim's tool table).
The `latch-sticky` row's display check follows the measurement contract (package 3b, Codex
R375–R377): every frame from a baseline before the stop to right before the acknowledgement is recorded
with its receipt, `trip_basis` and `safety_trip` (R378 VM-I19: the section's end is a mark taken together
with the acknowledgement's send in ONE region under the record lock the receipt is stamped and recorded
under, `SimulatorClient.request(mark=)` — no frame between the mark and the send — judged only after it; the row is formed ONCE on every way out of the step, VM-I20, and so is the outage's
`latch-same-cycle` row from its recorded HAL section);
SIGCONT is bracketed (`trip.cont`) and the early reset is asked on the first frame received after the
bracket's end (VM-I21: a frame taken while `cont()` still writes the state counts); a frame is valid
only with its epoch, a boolean `latched`, a bracketed read and ordered times (read ≤ arrival ≤ t_pub ≤
receipt), not stale; it is old when its read ENDED before SIGCONT, new when it BEGAN after; every frame
whose evaluated latch is TRUE must show the trip, every new one too; the first new frame within 1.0 s of
SIGCONT as an interval (`t_pub` the lower, the receipt the upper bound); a gap is never PASS; the early
reset must be refused by the trip gate. Offline: the C1–C5 cases and their siblings in
`test_native_stage.py`; the product side in `lcnc-gateway/test_trip_basis.py`.
Package 3b: a run's verdict (and the install probe's, the same `verdict`) is FAIL when its `logs/crash.log`
or a rotation holds an error-level record or a line that is no classifiable record — no JSON object, no
tag the crash filter admits, no known level (Codex R370 VM-I15; each field's type first, R371) — or when
the check itself raised (the report is still written) — (`native_run.run_crashes`, read after
the restore — the processes' last words included): the instance-ended chain's BrokenPipeError sat in the
crash.log of 28 of the 82 kept run folders (2026-11-06 to 3a) while every report said PASS.
Package 3b, probe live (Codex R380–R381): the probe step also runs `probe_z_minus_wco` as the UI starts
it — `probe_run` with the panel's whole job (`scripts/test_fixtures/probe_panel_jobs.json`: held to
`probeJob.ts` by `probePanelJobs.test.ts` and to the job the page sends by `probe-click.spec`; Auto Zero on,
mode 0) on a plant P that an undelivered set would show (`probe-run`, its refusals `.not-a-routine` and
`.feature-off`, `probe-run-miss`) — and the surface scan runs through `surface_scan_run` (`surface-scan.job`,
`surface-scan.feature-off`) and must have become the gateway's map: every point asked for, in machine
coordinates (`surface-scan.map-file`). Each such command is proven from the gateway's OWN trace: the driver brackets
it with two `client_diag` marks, and only a window framed in the started gateway's stream (one start and
one end mark of its pid in the same file, every line between them whole, the rotations searched —
`native_cases.frame_window`) is judged; a driver rebuilt on `mdi` fails for the missing `features.job`.
Every probe start, the old `probe-z` pair too, needs the override confirmed free before its plant and
counts only a lock received after the send (`_probe_job`, VM380-03); `#3116` is never planted or read (a
line naming it makes the gateway's skip flag unknown) — its clear is the window's `probe.set_vars`. The
case restores on every exit after abort and standstill (the switches as first read, G54 Z0, the numbers),
never after a trip or a lost connection.
Package 5b, the variant `p5`: after the calibration, one probe of every procedure the 3-axis sim's workpiece
has a feature for (`proc-*`: a corner, the front edge angle set and only measured, the block outside, a ridge;
it is solid, so none of Inside, no pocket, no valley), each through `probe_run` with the panel's own job out of
ONE stored panel with Auto Zero and Set Rotation on; G54 is planted before each and judged against where the
block is. A calibration under the same stored switches leaves G54 as planted, and the same routine at
#3030 = 0 sets it (`proc-calibrate.with-auto-zero`: the proof can fail).

## Round gate and merge gate (test strategy, Codex R248–R260)

An implementation round runs the **round gate**: only the checks its change
needs, chosen from a named base, with the proof of what ran. A merge runs the
**full** offline gate on the integrated state: `round_gate.py --merge` (every
heavy unit file, the backend and the whole browser run, whatever the change
selects; the record says `kind: "merge"` and keeps the round's selection
beside it) or `test_suite.py offline`. A round whose change happens to select
the full browser run is NO merge gate — its heavy unit files may be left out
(Codex R279 FI-I17). A full run already made on the identical state is
reused. A gate that runs a browser refuses at its start when the temp folder has
less than 1 GB free (`temp-space`): Chromium keeps its shared memory there, and
with 335 MB left every WebGL canvas went blank for a moment — one picture test
red after an hour, nothing wrong with the change (merge gate 2026-12-23: 9 of 93
repeats red, 0 of 45 with room). `TMPDIR` names another folder, e.g. one under
`/dev/shm`. Live checks (`live-twp`, `twp_buttons_check.py`, the macro and
toolsetter read-backs, `perf_matrix.py`, the probe live check) stay owed before
main and stand as `pending` in the record.

**The merge itself** (operator 2026-12-16): `scripts/merge_development.py
<full commit> --gate <the merge gate's record>` says what holds, `--push` does
the fast-forward — only with the gate's PASS for exactly this commit on
exactly the tip of origin/development AND a green GitHub run for exactly this
commit, the newest one deciding (of several of one second, all). The push
carries that tip as its lease: development moved on or deleted meanwhile, it
is refused. GitHub runs on a push to `harden/**`: push
the candidate there while the review runs (about 2 h). The gate on the VM does
not stand in for it: the runner has no LinuxCNC, other packages and fewer
cores, and 31 pushes in a row were red there unread (2026-11-26 to 12-16). The
agreement of the two reviews is not read by the script.

**The install probe** (package I, operator 2026-11-07, Codex R329) is part of
every merge gate (`round_gate.py --merge`, check `install-probe`): a fresh
clone of HEAD in its own run folder, `install.sh --yes --no-root` with a NEW
environment (HOME, caches, logs, pycache, tmp — all in the run; nothing
inherited), the installed result (links, venv, build, the catalog's profiles,
config sync, no tracked file changed, the native stage's target and
confinement checks), then the installed 3-axis profile started through the
installed launcher in production: the process proof, the safety chain proven
POSITIVELY (the probe's own unarmed client past the gateway's 15 s grace — no
banner, reader fresh, no trip — the trace's `hal.admitted` and
`reader.connected` admitted for this gateway, `webui-hb-latch.fault-out`
FALSE and `oneshot.0.out` TRUE by halcmd) and a browser starting the built UI
against that gateway (`scripts/install_probe_browser.mjs`: mounted, its own
WebSocket took the instance's state, every script and worker served as
JavaScript). It takes the VM's LinuxCNC like the native stage and returns it
with the restore's proof; the isolation also records the operator's home
links BY TARGET. It runs AFTER the gate's heavy section, in its own run
folder with its own id and the gate's commit, and holds the heavy lock
itself (Codex R330–R331), taken with a BOUNDED wait (`PROBE_LOCK_WAIT_S`,
1800 s, inside the gate's 3000 s probe budget; the record's `lock_wait_s`):
the gate releases its heavy section before it starts the probe, and a taker
already waiting CAN win that gap (a flock gives no one precedence) — with no
wait that lost a whole merge gate (mg-fu1, 2026-11-30); past the bound
nothing is taken, the refusal's report (holder, wait) is saved in a new
folder of its own; only the lock's acquisition is refused — a run or
restore failure after it stays that failure (Codex R560); from the LAN stop to the confirmed return the
return is OWED (`heavy_lock.owe` — a marker beside the lock that only the
run's own restore may pass, so a gate already waiting never comes between a
killed probe and its ExecStopPost restore; the native stage shares it). The
gate's wait is bounded (every systemctl call, an unread state, the
deadline) and an interrupt stops the probe and awaits its end. Not shown: the realtime components' installation (compiled
only), a new machine's apt/nodesource path, the bootstrap from GitHub.
Standalone (an evidence run): the command in `scripts/install_probe.py`'s
docstring; `--abort-at installer|start` are its two abort probes.

```
lcnc-gateway/.venv/bin/python3 scripts/test_select/round_gate.py \
    --base <the package's last accepted commit> --out docs/reviews/<topic>.gate-round.json
lcnc-gateway/.venv/bin/python3 scripts/test_select/round_gate.py --merge \
    --base <the development commit merged into> --out <a NEW path per run>
```

What a green browser test excused — a round held again, a retry after a page
stall, images not compared — stands in the record as `excused` and is printed at
the end (`round_gate.EXCUSES`): a second and a third time are seen, with their
numbers.

`--out` names a fresh record per run: the backend's evidence folder is never
replaced (`test_suite.py` refuses an existing one — a second run on the same
path failed its backend for that alone, 2026-11-05). A merge gate's `--out` also places the install probe's run folder
(`<out>.logs/install-probe-<12 hex>`), whose `home/.rtapi_fifo` is LinuxCNC's
realtime socket: 107 bytes at most (`sun_path`), or `rtapi_app` never starts. The
gate refuses a too-long `--out` at its start (`install_cases.run_dir_problem`;
2026-11-11 one inside a worktree reached 108 and the probe failed after the
heavy hour) — keep it short and outside the worktree, e.g.
`~/claude-work/<topic>/merge-gate.json`, and copy the record into `docs/reviews/`.

**The gateway's tests run on several cores** (`scripts/backend_pool.py`, the
backend gate's `backend` step, 2026-12-27): whole test FILES go to N pytest
processes, the longest first, each with a `TMPDIR` of its own. N is the machine's
cores less one, at most six; `LCNC_BACKEND_WORKERS` sets it. One more process only
collects, and its list is what has to run: the step passes when every part ended
with 0 and every test of that list ran to its end in exactly one part. A part
killed, hung or short of a test is red. The parts' JUnit files become the one
`backend.junit.xml` under the gate's run id; their logs and records lie in
`backend-parts/`. The step before it, `backend-pool`, proves the runner itself. By
hand, plain `python3 -m pytest` in `lcnc-gateway/` runs the same tests in one
process. A test file must therefore pass ALONE and in any company: what the
gateway remembers per connection is put back after each test (`conftest.py`
`KEPT_PER_LINK`; a new memory of that kind belongs in the list).

**The Python lint** (issue #36, Codex R349/R350) is the backend gate's FIRST
step, `ruff`: `python -m ruff check --no-cache` at the root, its files, rules and
target in `ruff.toml` (the same as a local `ruff check` there). ruff comes pinned
from `lcnc-gateway/requirements-test.txt` into the venv — never fetched at gate
time; a missing ruff fails the step. Rules: pyflakes (`F`) and bugbear (`B`)
minus five measured as noise here (B905, B023, B904, B008, B007 — not covered);
the TWP remap fork and its TOPLEVEL entry carry named per-file exceptions. A
rule that would need many `noqa` lines is deselected, not suppressed.

**The Python type check** (package 2, plan vor-maschine R352/R353) is the
backend gate's SECOND step, `pyright`: `scripts/run_pyright.py` runs the pyright
pinned in `lcnc-webui/package.json` (npm, lockfile — never fetched; missing =
FAIL with its reason) with the root `pyrightconfig.json`, mode `standard` and
`strict` for the pure modules (command_policy, settings_store, session_bind,
lcnc_paths, lcnc_trace), and the running Python's import paths. What it checks
and what it does not — the gateway's product modules (`gateway.py` included since 2b),
`writer_fixture.py`, compensation.py, the LinuxCNC stubs `typings/*.pyi`, the
interface `lcnc_iface.py` that the stub and the tests' fake are each held
against (`typings/conformance/`, the call forms in `check_forms.py`), and the
named exclusions — is `typings/BOUNDARY.md`. The REAL modules are checked
against every stub claim — names, members, constant values
(`lcnc_iface_check.py`): on surrogates in every job, on the VM in
`test_lcnc_iface.py`, in the install probe (row `install-binding`); only a job
that declares `LCNC_NO_BINDING=1` (the CI backend job) skips the native run,
by name.

The tree must be clean. In order, never two at once: the selector's own
guards (`scripts/test_select/test_selector.py` — red guards end the gate before
anything is left out), the selection, lint, build, the light unit set (every
unit file but the eight heavy collision files, `--allowOnly=false`), the heavy
files the change reaches, the backend offline gate when a backend path changed,
the browser run. The browser run needs port 4173 and the mock slots
`4500 … 4500 + N − 1` free, starts its own servers (`playwright.gate.config.ts`
for FULL, `playwright.select.config.ts` for a selection: the one project
narrowed to the selected files) and forbids `.only`. Every listed test must
have run exactly once (`proof.check_executed`; units `check_unit_executed`, a
test passed only after a retry fails), each on one worker against that
worker's own mock (`proof.check_workers`, from the fixture's event log of
THIS run — the gate gives the run its own id, which every event and the
report's `config.metadata.run` carry, and starts a fresh log: every mock bound
once on its slot's port and endpoint and stopped by the same worker; every
result of the report exactly one start/end pair with its retry, on the worker
and slot the report names, on the mock that worker bound, inside its life; no
pair without a result; a worker's tests one after another; on a slot the
mocks follow each other; order by the log's lines, never its clock — Codex
R263 PM263-02). The record names every check run and left out with its
reason, and the unit's CPU time and peak memory.

**The browser run in parallel** (per-worker mock, Codex R261–R263): ONE
project `e2e` on N workers (`LCNC_E2E_WORKERS`, default 3), `fullyParallel:
false` (a file's tests in order on one worker). Every worker starts its OWN
mock gateway on its slot (`TEST_PARALLEL_INDEX`, port 4500 + slot;
`e2e/mockSlot.mjs`, `e2e/mockFixture.ts`): ready only at its own child's
`MOCK-BOUND` line, an owner registry per run and slot, a busy port waited for
only while the run's own predecessor on that slot leaves (5 s), a foreign
process never used or stopped. Before every test the fixture `mockBaseline`
(`e2e/test.ts`) confirms the baseline — no app socket of the test before,
`reset`, the WHOLE snapshot equal to the mock's first and a fresh app
client's connect frames, read off the wire, equal to its first (a key a test
added at the status' top level once survived the reset unseen, R263
PM263-01) — and closes every context
the test left open. A spec imports `test` from `./test`, never from
`@playwright/test`; file hooks (`beforeAll`/`afterAll`) and
`describe.parallel`/`configure` are refused. `scripts/test_select/
proof_harness.py` proves the isolation (two workers at once, a shared mock
seen as the counter-proof, file after file, a crashed worker's replacement,
the delayed handoff in and past its bound, a foreign server).

**A test reads after a signal, never after a fixed wait.** Parallel workers
load the machine: the first parallel full runs (2026-11-03) found seven load
races in six tests, every one a read whose precondition a fixed wait or a
stale match only assumed — a list's "complete" mark matched the list BEFORE
the new one (`filled` in `sim-panel.viewer.spec.ts` waits for the new list's
last frame), a view read 400 ms into its 300 ms turn (`viewerSettle.ts`:
`topViewStands`, `framesDrawn`), the run's position sent once after a poll
that waits up to 500 ms between reads, against a 400 ms timer (now at the
gateway's cadence). A HOLD test runs on the test's clock (`page.clock`):
installed before the page loads, paused a second ahead while the cancelling
event lands, `runFor(HOLD_MS)` with the finger still down (a release before
the hold time is a tap and ends any hold — a test that releases first proves
nothing), then the release and a 300 ms window for what a fired hold sent.
To reproduce a load race: the tests `--repeat-each` on three workers beside
CPU burners (one `while 1: pass` per spare core) — red before the fix, green
after it under the same load.

**The selector** (`scripts/test_select/selector.py`, `rules.py`): every
changed path gets a decision. A rule owns a path (a spec group, FULL, backend,
live checks, or "no product code"); a path no rule owns selects the full
frontend and backend runs. Every module under `src` carries the UI sweep
(layout, contrast, visual, dialogs) and must hold the selection of every
component it renders through (`graph.py`, three named cuts: App.vue, defaults,
workers). A changed spec or unit file runs itself; an e2e helper selects the
specs that reach it (transitively, `E2EGraph`); a data file selects the files
whose declared reads cover it (`READ_SITES`: every read call in the heavy files,
the e2e files and node-side src modules, found by the TypeScript parser in
`readscan.mjs`). `vitest list --changed` adds the heavy files a change reaches.

**When a guard is red after a change:** a new source file needs its rule in
`rules.py`; a new disk read in a heavy test or an e2e file needs its
`READ_SITES` entry (or the read is refused); a module newly imported by
another area's component needs that area in its rule (the graph guard names
it). `scripts/test_select/mutations.py` proves the guards red first (run it
alone, never beside another run in the tree).

Measured: a scripts-only round ≈ 3 min, one spec ≈ 5 min, a component round
≈ 25 min (the UI sweep alone is ≈ 20 min), a FULL round ≈ 60 min.

The live parity loads every corpus program through the gateway's own
`load_file`, as the operator loads (since review R15 B2 a bare
`program_open` is a `STAT.file` flip the gateway ignores — the payload
never settled). `load_file` takes only files inside the INI's
`[DISPLAY] PROGRAM_PREFIX`, so the runner copies the corpus to
`<PROGRAM_PREFIX>/.lcnc-live-gate/` (replaced per run; the file browser
hides dot folders), and `sim_parity.py gate` needs `LCNC_WS_TOKEN` (the
runner sets it) for its short armed loader, which disarms before it
closes.

The existing `lcnc-gateway/run-tests.sh` also uses pytest discovery, including
new test files automatically. The offline suite excludes `test_viewer_init.py`,
which starts a separate gateway. NumPy is required for vectorized checks;
real-rs274 oracle tests explicitly skip when LinuxCNC Python modules are absent.
GitHub CI runs this same offline entry point separately for backend/frontend.
Backend gates also run `scripts/test_5axis_xyzac.py`: closed meshes, guide
coverage, 8,000 poses against the compiled LinuxCNC C oracle and demo limits.
A C compiler and Git LFS assets are required. Installer tests cover fresh
installs, upgrades, state preservation and retirement outside the chooser.

## The Firefox core (step 6; Codex R248 TS248-05, R385)

A compact set of browser tests in a **pinned Mozilla Firefox** — never
Playwright's bundled Firefox (150 did not show the probing glyph collapse the
operator saw in 159; the pin shows it natively).

- **Pin:** `lcnc-webui/e2e/firefox.json` — the version, the archive and its
  SHA256 per arch (`linux-aarch64`, `linux-x86_64`) from Mozilla's
  `SHA256SUMS`, the release key's fingerprint.
  `scripts/fetch_firefox.py fetch` loads this arch's archive into
  `~/.cache/lcnc-suite/firefox/<version>-<arch>/`, checks the SHA256 BEFORE
  unpacking and marks it; `path` names the binary only with that marker;
  `check-newer` REPORTS a newer release (`current` / `newer` / `unknown` —
  a failed look-up is never `current`); `pin <version>` is a deliberate re-pin
  (the signature checked with gpg against Mozilla's key, then new references
  in the same commit).
- **Config:** `playwright.firefox.config.ts` on the gate config — the
  per-worker mocks, channel `moz-firefox` (BiDi), the binary from
  `LCNC_FIREFOX` or it throws; its own references under
  `e2e/__screenshots__/firefox-<version>-<arch>/`.
- **Set:** `e2e/firefox-core.json`, exact files and titles. `required`
  (TS248-05): `probe-visual.spec` (one image per procedure, all seven, and
  each grid's cells counted and measured), the grid guard of `layout.spec`
  (four variants), `smoke`, five `dialogs.spec` rows on the desktop and at
  150 % portrait. `buildup` in the agreed order while the gate stays under
  5 min: `probe-click`, `tabs`, the other dialog rows on the desktop, then
  in portrait, the desktop strip rows of `visual.spec` (its tool dialog left
  out: the core runs without WebGL, below — the case waits for its preview
  canvas), then `camera.spec` (step 6, CAM plan v2 §5.4 / v3 §3: the camera
  request's end and the four-pictures-then-end reopen in both browsers;
  12 tests, about 55 s on one worker, 2026-12-01). Measured 2026-11-16: 86 tests in 95–140 s on
  the VM's three workers; CI (x86_64, one worker): the required 26 in 42–63 s.
- **Without a display (R387):** headless Firefox renders WebGL in software
  through an X display when the environment names one, and refuses WebGL
  without one (measured on the VM: a user unit inherits `DISPLAY=:0` from
  the X session and every load had WebGL; the tool shell and CI have none
  and none had). The same tests ran on two graphics paths under one name.
  `playwright.firefox.config.ts` therefore starts the browser with the
  caller's environment minus `DISPLAY` and `WAYLAND_DISPLAY`; each worker
  records its started browser's own WebGL answer (`e2e/test.ts`
  `browserPin`, a context of its own) and `firefox-graphics` requires
  "none" for the core run and the guard — no record is no proof.
- **Mouse and keyboard only:** touch under BiDi is a SILENT no-op (`tap()`
  resolves, the page receives nothing). No core spec calls a touch API (the
  runner's static scan), and `e2e/test.ts` makes every touch call throw in
  Firefox — a tap through a shared helper is red. The touch-sized layout is
  set the app's own way (`enterTouch`), which proves the layout only.
- **Images:** compared on linux/arm64 only (where they are reviewed, the
  `visual.spec` rule); another platform runs every size check and names each
  image not compared (R385 F1 b).
- **The runner** `scripts/test_select/firefox.py` — checks `firefox-fetch`
  (its seconds apart), `firefox-static`, `firefox-set` (the listing IS the
  set, test for test), `firefox-core`, `firefox-executed` (every listed test
  ran once AND passed — a skip has the right count too), `firefox-workers`,
  `firefox-unload`, `firefox-unload-guard`, `firefox-browser` (each worker's
  STARTED browser, `browser.version()`, is the pin), `firefox-graphics`
  (every worker's browser answered "no WebGL") and `firefox-replay` (its
  own replay). The browser and graphics proofs cover the core run AND the
  guard, each bound to ITS known run id (the one the runner started it
  with, never read off the records) and to the workers ITS report names —
  replacement workers included: exactly one browser record per worker, none
  missing, none of a worker the report does not name, none of another run —
  beside the right ones too (Codex R387 VM-I27).
- **The unload (Codex R386 VM-I25):** Firefox sends a page's unload beacons
  without the context's cookie when the context closes under the page. The
  page fixture (`e2e/test.ts`) therefore unloads the app inside its context:
  every `sendBeacon` call from the teardown on carries a mark
  `e2e_beacon=<nonce>.<n>` (the nonce this unload's own), the handed-off
  marks are listed in the tab's sessionStorage, the app unloads into a
  neutral document of the same origin, and the context closes only once
  EACH mark reached the mock once with this attempt's cookie
  (`e2e/unloadReceipts.ts`, its table `src/unloadReceipts.test.ts`). A count
  of POSTs proved nothing: an unrelated POST (the telemetry's own `fetch`)
  filled it for a beacon that never arrived, and the replay sees nothing
  ownerless in a request that never arrives. Every unload and every skip
  (with its reason) is an event; `firefox-unload` fails an attempt whose app
  loaded from its mock without a complete unload (today the three `smoke`
  pages are skipped: they are the preview's, not the mock's).
  A page of a context the TEST opened (`browser.newContext()`) is unloaded
  the same way before the test closes that context (`unloadOwnPage`,
  `e2e/test.ts`; camera.spec's second client — closing it under a loaded
  app sent an ownerless `POST /telemetry`, CAM round 2).
  `firefox-unload-guard` runs `e2e/firefox-unload.guard.ts` on its own (its
  own output, events, replay and run id): a held second beacon beside an
  unrelated POST must fail the unload at exactly that mark while the POSTs
  were enough for a count; the control must pass. It is judged on the
  fixture's event, not only on Playwright's expected failure.
- **Artefacts:** each Playwright run writes its failure artefacts into its
  own folder under the logs (`--output`), so a later run never overwrites
  them (Codex R386: a lost `error-context.md` is lost evidence).
- **The record** names the pin, the arch, the archive SHA256, Playwright's
  version, the look-up, the worker count, each unload (beacons, received,
  POSTs meanwhile), each skipped one with its reason and the caller's
  display (dropped either way).
- **Where it runs:** the merge gate always (a binary that cannot be fetched
  FAILS); a round when a path selects it — the `firefox` rules, a Firefox
  reference, a core spec in the browser selection by ANY path (the spec, a
  helper, the data a helper reads, a src import, a rule) or the full browser
  run on a head with a core (an unknown source, an unresolved import; Codex
  R386 VM-I26 — decided once from the final sets, each reason named); the
  step is pending, with its reason, when the binary cannot be fetched, never
  a green skip. CI (x86_64) runs the required part through `test_suite.py`
  (`frontend-firefox-core`), without images and without the replay's
  judgment; the unload receipts, the guard and the graphics check run there
  too.

## The replay (step 5a; Codex R251 TS248-04, FI265-02, VM349-01, R373)

Every browser run of the gates ends with `browser-replay`
(`scripts/test_select/replay.py`): each mock writes a replay log (one JSONL
file per mock instance, `MOCK_REPLAY`: a head, every connection's `open` with
its origin, every frame AS RECEIVED, every HTTP request without its query,
the `/ctl` ops, an end), and the checker judges every frame OFFLINE by the
gateway's own rules. Run it by hand on a gate's logs:

    python3 -I scripts/test_select/replay.py --dir <logs>/replay \
        --events <logs>/mock-events.jsonl --run <run id> --out replay.json

- **Origin:** the fixture's `e2e_origin` cookie (`storageState` in
  `e2e/test.ts`, so a context a test makes itself carries it too) names the
  run, the test id, the retry and the project. A connection or request
  belongs to an attempt only when the WHOLE origin is that attempt's and
  it reached the mock that attempt ran on. Every frame and close line goes
  back to an `open` read before it; a second `open` of one connection is a
  finding. Named exceptions, each once: the baseline client's
  `infra:baseline` (sends nothing), the worker's `GET /ready` probe
  (`credentials: "omit"`), and `replay-origin.spec.ts`'s cookie-less socket,
  which waives the origin only and must send exactly its one hello.
- **Form:** the fields of every command and worker frame come from
  `atoms.web.json` (one source). The reader's own frames follow the reader's
  rules, mirrored: required and optional fields as the reader takes them,
  presence before value. Every other command goes through
  `command_policy.validate_payload` (a stop: `widen_stop`) against each
  example var file. Expected refusals live in `replay_refusals.json`.
- **Probe:** no `mdi` calls a probe routine; a passed `probe-click` attempt
  sent its `probe_run` / `surface_scan_run`.
- **Result:** the frames by connection class, the commands, EVERY attempt
  (`attempt_list`: id, project, retry, mock, status, page loaded at a mock,
  frames) with its commands (`per_attempt`), the named cookie-less
  connection with its frames, the HTTP paths (`http_paths`, step 5b
  below), and what lies outside (`outside`: the profile's axis bounds, gates
  and handlers, HTTP payload VALUES, coverage against the inventory (5c)).
- **Guards:** `scripts/test_select/test_replay.py` (synthetic logs, each case
  red for its own reason).

## The replay's HTTP paths (step 5b; Codex FI265-02 Rest A/B, R268/R269, R389–R392)

Every browser request of a test, with what happened to it. The fixture keeps a
record per worker (`e2e/httpRecord.ts`, `LCNC_E2E_HTTP_DIR`); the replay joins
it with the mocks' lines (`scripts/test_select/http_paths.py`, `replay.py
--http <dir>`; the round and merge gates and the Firefox core pass theirs).

- **Three identities:** the browser request (an id at its `request` event),
  its redirect chain (`redirectedFrom`), a spec's `route.fetch` (an id of its
  own). A catch-all route registered FIRST on every context continues each
  request no spec handler took with `x-e2e-req: req:<id>`; the wrapped
  `continue` and `fetch` set it too (`fetch:<op>`). The mock logs that header
  — a server contact is assigned by it ONLY, never by URL or order.
- **Wrapped routes:** `page.route` / `context.route` / `unroute` on every
  context and its pages (the fixture's, `browser.newContext()`'s, a
  `newPage()`) hand each spec handler a Route whose `fulfill`, `continue`,
  `fallback`, `fetch` and `abort` are recorded against the request's id.
- **The mock** logs how it answered (`served`: its handler, a static file,
  the SPA **fallback** — `index.html` for any path, never a served route —,
  403, 404), the query's key NAMES, an unanswered request (`closed`), and the
  id on a WS `open`. Test-only paths `/__e2e/redirect` and `/__e2e/target`
  stage a real redirect for the counter-cases.
- **Closing mark:** each context writes its mark right before it closes (the
  fixture's close and a spec's `context.close()`) with its service workers —
  `serviceWorkers: "block"` in the config; any at the close is a finding.
- **Bound before judged** (R393/R394 VM-I30): every record file is a worker
  of the run; every context an attempt of the run with its project, in the
  worker that attempt ran in; EVERY line in its context's or request's worker;
  ids unique; no action, end or fetch without its request, a `fetched` only of
  a fetch its request opened, one end per request; a redirect predecessor
  recorded, in the same context, no cycle; every context closed by its mark;
  an assigned contact carries its request's attempt. A rewrite (`continue` /
  `fallback` / `fetch` with another url — the query alone too — or method) is
  decided where both URLs are at hand and recorded with its target's safe
  projection; the same url passed on is no rewrite. A spec's own `headers`
  replace the request's, as in Playwright (only the id is added).
- **Classes** (the order they are decided): aborted, rewritten (no evidence of
  the original route, R393 VM-I29), replaced, fetched (one contact the mock
  answered itself), fetch-fallback (a fetch over the SPA fallback stays a
  fallback), fetch-unknown, ws-handshake (Firefox reports the upgrade),
  other-server (the preview server of `smoke`), redirect-chain (any member of
  a chain that got a route call, however many contacts — R393 VM-I28), served,
  fallback,
  contact-closed (the mock reached, no answer), several, redirect-hop, closing (its request line comes
  AFTER its context's mark in the worker's record — the record's order, never
  the clock: two lines in one millisecond are ordered by the record alone),
  held (a spec handler never acted), aborted-early (no contact, the transport
  failed — forwarded, or before any route call), unknown. Only served and
  fetched are a server's answer to a route.
- **Findings** (R389 D4, R393): a binding problem of the record; a contact at
  another method or path than its request with no recorded rewrite; an id
  first given at the route; a service worker; a
  `fulfill` and a contact under the same id without a fetch; a contact under
  an id the browser never recorded; an id-less contact of a test attempt —
  unless a SYNTHETIC redirect hop of the same attempt covers it (its
  predecessor fulfilled with a 3xx, no contact under the chain's first id,
  same method, path and query key names, one contact per hop; covered, both
  stay unassigned — R390 VM389-01), a GET its closing context sent past the
  routes (the closing read, one contact per request) or — an unload beacon —
  its own mark (below); a beacon mark that reached the mock more than once,
  under an id or without; a loaded page without its context in the
  record; a query in a recorded path; an `unknown`; an expectation of
  `replay_http_expect.json` that ran and was not seen.
- **Projection** (`e2e/routeProjection.ts`): the route template from the
  inventory's `http:` atoms and the agreed variant — `PUT /macro` save or
  rename with its bases, `DELETE /macro`, `POST /macro-upload` create or
  replace, `POST /upload` overwrite, the settings section from the
  inventory's `section:` atoms — never a value; a route without one shows
  its variant as not derived. A route's path parameter is recorded as its
  template unless its value is enumerated (`/settings/{section}` for any
  section the inventory does not name — the record and the mock alike; the
  mock decides the parameter's boundary on the RAW path, so an encoded slash
  stays inside the value, R393 VM-I32). Each route registration keeps its own
  wrapper, so `unroute(url, handler)` removes what it removed without the
  record (R393 VM-I31).
- **What the catch-all changes, measured (R389):** no test result; a request
  a page issues while its context closes no longer reaches the mock, or it
  goes past the routes and reaches it without its id (in the record, class
  closing; a GET covers one such GET — a font 13 ms after the closing mark,
  merge gate 2026-12-17, the one measured case; a POST is never covered this
  way); Firefox no longer asks for `/favicon.ico`.
- **Unload beacons of a closing page (gate g-r714, Codex R716):** Chromium
  sends them after the page's interception is gone — no request line, no
  id. Right before a page or a context closes, the record marks every later
  `sendBeacon` of its app pages `e2e_beacon=<nonce>.<n>` (`markUnloadBeacons`,
  a canonical `randomUUID()` per page) and writes the nonces into its
  `closing` / `pageclosing` line. An ID-LESS contact carrying the key or the
  mark is decided by the mark ALONE: a POST of a nonce its own attempt's
  closing wrote, the mark seen ONCE over every contact (under an id or
  without), is covered; anything else is a finding, never covered another
  way. The count over every contact holds for all: a mark twice is a finding
  even when both contacts carry ids. A contact assigned by its id needs no
  closing nonce (Firefox's own unload marks).
- **Counter-cases:** `e2e/http-paths.spec.ts` in the real browser (two
  `GET /devices` assigned by id with the replaced one ending last, fetch then
  fulfill, a mock 403, the fallback on an API path, the three redirect cases
  of R268, abort and a held request, a save and a rename of a macro in one
  test as two variants, a fetch over the fallback, a rewritten URL, a
  handler unrouted from one of its two urls, a spec's own headers on
  continue / fallback / fetch, an invented token in a query and a
  header and a path parameter — plain and with an encoded slash — found in
  no record) with
  `replay_http_expect.json`;
  `test_http_paths.py` synthetic (every class, every finding, the four red
  counter-cases of the synthetic-redirect bound); `src/routeProjection.test.ts`.

## The coverage of a run (step 5c; Codex FI265-03, R389, R390–R392, R396)

The merge gate ends with `coverage` (`scripts/inventory/coverage.py`): the
function inventory × the cases THIS run ran, written to `coverage.json` and
`coverage.md` in its logs; a round lists it as omitted (it needs every set).
By hand on a merge gate's record:

    python3 -I scripts/inventory/coverage.py --gate <gate-merge.json> \
        [--native-report <report.json> ...] [--live-report <perf_matrix.json> ...] --out c.json --md c.md

- **One run, by its ids** (R396 VM-I33): the merge gate hands the coverage
  the run ids its own checks made (`browser-workers`, `firefox-workers`,
  `backend` — `gate_runs`; `--gate` reads them from the record). Every
  listing, report and replay carries its run's id, the backend's JUnit it as
  its suite name (`test_suite.py --run-id` → `-o junit_suite_name`). The
  LISTINGS are the collected sets: a result outside them, another run's
  record, the same test id twice or with another title is an evaluation
  error. A replay counts only green and of this run, each attempt bound to a
  listed test of its project whose report result at that retry is "passed".
  Without the gate's ids (`coverage_of(…)` after the fact) each listing's own
  id is the reference and the JUnit is not compared — the report says so.
- **The reporter's own forms** (R396 VM-I34): a Playwright test is passed only
  when it was expected to pass and its last result passed; `test.fail()`
  failing as expected is "expected to fail", never passed; every instance is
  its own id (a repeat too) and every bound one must pass; two results for
  one retry, or one attempt identity (run, test id, project, retry) under two
  names, are evaluation errors (R398). Vitest's JSON report writes `it.fails`
  as passed with no mark (measured), so the gate's unit steps also run
  `scripts/test_select/vitest_options_reporter.mjs`: each test's RESOLVED
  options (`<name>.options.json`) — a bound unit test that declares an
  expected failure, in any spelling, reads "expected to fail"; pytest
  writes `xfail` as `<skipped type="pytest.xfail">` (read as skipped) and a
  non-strict XPASS as a pass. A native case and a live scenario are their
  WORST over every report of this commit; an expected refusal is
  counter-evidence only of an attempt that counts; a native report whose
  rows are no list of objects, of an unknown profile, or with rows of another
  variant than its own is an evaluation error (R398 VM-I35). Every unit found
  invalid is REPORTED AND WITHHELD (R400): another run's record or JUnit, an id
  twice or renamed, a retry with two results, an options record without a
  boolean `fails` or outside its group's listing (one per listed test, a
  later group never lowers a state), a rejected native report (named "invalid
  report of this commit") — none of them feeds a positive statement.
- **Five kinds, kept apart, never a percentage** (FI265-03): inventoried (the
  claimed atoms and the claims of role variant; the source inventory's
  unresolved, excluded and open-variant sites with their origin under
  `inventory` — assigned to no function, never counted as gaps, R396 VM-I37),
  triggered (each command and route atom seen in a PASSED
  attempt — a command by its valid frames, a route by its 5b path; "served by
  the mock" is never gateway evidence), checked (each statement's evidence
  bound to LISTED test ids and their results), counter (the payload
  checker's expected refusals — `per_attempt_expected` in the replay — and
  native counter rows), native (a report of THIS commit). Every gap by name.
- **Binding** (the R393 dry run, all 347 entries): browser and unit evidence
  by the exact title or title path, a fragment, or a template whose captures
  equal each declared instance (or vitest's quoted form) — never a substring;
  every bound test must pass; Chromium and Firefox apart. Gateway evidence by
  its node in the backend step's JUnit (`backend.junit.xml`, written by
  `test_suite.py`). Native evidence: a DECLARED case of its variant
  (`native_cases.REPORT_CASES`, from the full reports of 39a73679 and cad9ac77
  — a string somewhere in the source is no case, R396 VM-I35) and a profile of
  `native_run.PROFILES`; its status only from a report of the same commit,
  profile and variant, and every native report of this commit is held
  against the declared set (a row of another case, a complete run without
  one of its cases: an evaluation error). Script evidence (`live: true`): `live_drivers.py` resolves it
  by `ast`; a perf_matrix scenario counts only from a report with this full
  commit and a clean tree, its status ordered by result kind (R392); a
  scenario present without a record (`null`) is an error, never a missing run
  (R396 VM-I36); the TWP drivers write no report — "not proven".
- **Red** (an evaluation error, never a gap): an artefact of the run missing,
  evidence that binds no listed test, a report given as run evidence missing
  or malformed, a script binding that does not resolve.
- **Guards:** `scripts/inventory/test_coverage.py` (with Codex's real
  Playwright status report, `scripts/test_fixtures/coverage/`),
  `test_replay.py` (`per_attempt_expected`), `test_suite_runner.py` (the
  JUnit's suite name).

## Function inventory (Codex R265–R269)

Every operator function, complete with respect to the named sources: the
atoms the sources declare, each claimed by ONE function, with its statements
and their evidence. The operator's table is `docs/inventory/funktionen.md`
(rendered, never edited by hand).

- **Web atoms** — `lcnc-webui/src/inventory/webAtoms.ts` (pure; templates via
  `controlScan` with `all` and the acting components — a `ChoiceGroup` instance is
  the control at its place —, the catalogs, `KeyboardAction` / `GamepadAction` /
  `WsCommand` / the settings types through the TypeScript checker, the worker's
  frames, global listeners, the routines the UI names) →
  `scripts/inventory/atoms.web.json`; `webAtoms.test.ts` (light unit, every
  round) holds the file and a counter-case per adapter.
  Regenerate: `INVENTORY_WRITE=1 npx vitest run src/inventory/webAtoms.test.ts`.
- **Gateway atoms** — `scripts/inventory/py_atoms.py` (`ast` only, no gateway
  import: HTTP routes, the INI read registry, the launcher, the settings
  sections, the status message, the routines it starts, the example remaps
  and profiles) → `scripts/inventory/atoms.py.json`.
  Regenerate: `python3 -I scripts/inventory/py_atoms.py --write`.
- **Functions** — `scripts/inventory/functions.json` by hand: an exact atom id
  or a pattern with its pinned count (`control:NumberKeypadStrip.vue|*=24`); a
  new atom inside a pattern changes the count and fails. Re-render the table:
  `python3 -I scripts/inventory/functions.py --write`.
- **The guard** — `scripts/inventory/test_inventory.py` (backend, offline
  suite): the gateway atoms current, every atom owned once, every component
  with controls placed, the table current, no source site `unresolved`. Three
  classes stay apart: `unresolved` (incomplete, with a reason or without),
  `excluded` (outside the declared boundary, bound to file, form and
  expression), `variantsOpen` (a family whose members are not derived).
  The table has a view by place; every statement names its scope (`applies`:
  Machine / TCP / Plane, a profile id, `alle` or `offen`); a parametric test
  title lists its `instances`; every routine and remap is bound to its shipped
  file in the example profiles (`functions.routine_problems`).
- **Test-only modules** — `controlScan.ts`, `controlInventory.ts` and the
  inventory's adapters have a unit-only rule; `test_selector.py` walks the
  runtime imports from `main.ts`, `App.vue` and every worker a reached module
  starts, with no cut (`graph.reached_from`), and fails if a file of the
  rule's own globs (`rules.TEST_ONLY_GLOBS`) is reached. The graph's edge
  pattern is proven against TypeScript's parser per file
  (`scripts/test_select/importscan.mjs`, `graph.pattern_disagreements`): a
  missed edge or a refused form (`require()`, a computed `import()`) fails.
  The graph reads every source type the build compiles (`graph.SOURCE_EXT` =
  `tsconfig.app.json` include), a guard holds the two lists equal.

Evidence is bound statically in this step (the named file holds the title);
whether it ran and passed is the coverage of a run (step 5c, "The coverage of a
run": the merge gate's `coverage` step).

## Taking the gateway apart (refactoring R0; Codex R857 / R858)

A part of the gateway is a file `lcnc-gateway/gw_*.py`, listed bottom-up in
`gateway_source.LAYERS`; `gateway.py` stays the edge on top (the app, its
routes, the lifespan). A part is used as `gw_part.name`, never `from gw_part
import name`: such a copy is what a test's replacement does not reach.

- **`lcnc-gateway/gateway_source.py`** — ONE view of the source: every part
  joined into one text, each where its first import runs it, `gw_part.name`
  written as `name`. A guard that reads the gateway's source reads it here
  (`text()`, `tree()`), never `gateway.py` by its path: a moved function would
  leave its sight without a word. `faults()` is empty or says why the view or
  the hierarchy does not hold (an import from above, a name in two parts —
  private helpers too —, a part not in LAYERS, a value set from outside its
  part, a local beside a part's own name, a route in a part).
- **`scripts/gateway_deps.py`** — the names as a graph, and the knot: the
  names that hang together once every value lives with the functions that
  rebind it — and, the whole of it, with those that change what is in it
  (`x[k] = …`, `x.field = …`, `x.clear()`). `test_gateway_move.py` pins the numbers; they only become
  smaller, and a smaller one is written down there. `across()` says which of
  these groups reach over the border of a subject (`SUBJECTS`, or a part of
  its own), each with its count and all its names; the goal is none, today's
  are pinned as `ACROSS` (Codex R866, R871).
- **`scripts/gateway_move.py`** — `move <part.py> <name…>` moves, `proof
  <base>` compares before and after: no statement changed, the order at the
  import kept, no default taken from a value that changes later, and every
  test that still replaces a name at its old place.
- **The tests' side** — `conftest._Held`: a name SET on a gateway part that
  does not have it raises; what the parts import (`_trace`, `asyncio`) is
  replaced in all of them at once, as in one file. `test_gateway_move.py` runs the real guards on the
  real source with the command lock moved out, then with something wrong put
  beside it in either file.

What the tools do not see: a container changed in place, a function handed
over as a value, a name inside a string.

## Scoped-CSS / design-token linter

`npm run lint:css` (= `python3 scripts/audit-scoped-css.py`) scans every
`.vue` under `lcnc-webui/src` for scoped-class leaks and token drift:
TOKEN (gap/opacity/font-size/radius/hex literals), HOVER (off-tier
color-mix percentages), DEEP (visual `:deep()` overrides), STACK
(re-implemented stack utilities), HLPCT (a `--hl-*` COLOUR token in the
percent slot of `color-mix()` — parsed per argument), ZINDEX (literal
`z-index`), IMPORTANT, INLINE (static `style=` in the template) and
TOFIXED (`.toFixed(` in the template — formatting belongs in `format.ts`).
The template range is nesting-aware (a nested `<template v-if>` no longer
ends the scan). `audit-ok: <reason>` on or above the line suppresses one
finding, visibly.

Template categories: `INLINE` (static `style=`), `TOFIXED` (`.toFixed(` in a
template) and `CLOSE` (a `<MachineBtn type="close"` without an `aria-label` —
every close is named for its context, UX-05; the tag is read across lines).

The linter's own pins live in `scripts/test_audit_scoped_css.py` over the
fixtures in `scripts/test_fixtures/audit_css/` (a hit and a non-hit per
category, the real KeyboardTab rules that started HLPCT, a `.toFixed` after
a nested `</template>`), plus "the production sources scan clean".
`scripts/test_suite.py offline` runs them as the explicit `audit-css`
entry — the backend pytest starts in `lcnc-gateway/` with
`testpaths = ["."]` and would never discover `scripts/`. A deliberately
wrong fixture expectation turns that entry red; `python3
scripts/audit-scoped-css.py --paths <files…>` scans just the given files.

## Plane guide (25A/B)

`npm test -- src/planeGuide.test.ts` in `lcnc-webui/` runs the pure step tables
for Known Angles, Current Head and Probe Face, and the shared disturbance,
read-back and recovery cases. Missing values never complete a step; an old
publication is not a command's read-back; a lost basis stays lost. The tests
also hold G55–G58 admission, the upright/change/align-again tool sequence,
retained recovery across method changes, and the separation of an explicit
KEEP choice from a measurement. This is the state kernel's test, not a claim
that the subsequently built Vue panel or a native machine was exercised.
`planeGuideStatus.test.ts`, `planeGuideStore.test.ts` and `planePlan.test.ts`
exercise the publication adapter, later read-back, source changes, and late
preview answers. `planeGraphic.test.ts` holds intrinsic XYZ against elementary
rotation products and the above-table projection. `plane-known-angles.spec.ts`
and `plane-current-head.spec.ts` exercise the real Vue view against the mock,
including a held Align and recovery on a second page/reload. No native motion
is claimed by those browser tests.

Backend: `test_plane_publication.py` binds the opaque session to ONE reader
snapshot and Link; `test_status_runtime.py` rejects mixed pictures and checks
that non-TWP machines do not read commanded joints. `test_plane_gateway.py`
checks the free preview with no writing NML and rejects a changed target
before the first effect. `test_wcs_records_gateway.py` holds Capture's returned
definition alongside its existing touch-off contract. The ordinary round gate
and whole unit suite still apply. The adapter's positive evidence requirements
are in [plane-guide.md](plane-guide.md).

## Guard specs

The guard specs ran one file at a time in their own serial project while the
mock gateway was shared; since the per-worker mock they run in the one
project like every spec, each worker against its own mock.

| Spec | Pins |
| --- | --- |
| `keyboard-guards.spec.ts` | Escape sends exactly `estop` (never `estop_reset`) from the keypad, the editor, every dialog and during a key capture; Space/Enter/Backspace send nothing behind a dialog, the keypad or the editor; pause/resume via Space unchanged; a jog key released after a field opened mid-jog still sends `jog_stop`; the modal registry matches the DOM's `.dialogOverlay` count (self-test); the KeyboardTab edits a copy. Keypad OK: Space is hammered from the confirm until the field holds focus again (busy latch, focus drop, re-enable) — exactly one `touchoff`, never `cycle_start`; Escape in that window sends `estop`; positive control afterwards (the guard is a transition, not a latch). A focused key acts as itself (UI-I10): real Tab to Cancel + Enter cancels without a touch-off, Space on a focused digit appends once, Enter on a focused OK confirms once, Enter on the root still confirms; text keys act on Enter/Space, a focused Close closes. An explicit close by keyboard (round 4, UI-I10 rest): Enter/Space on the keyboard's X, Enter on a search field's Done and the editor's X leave the OWNER focused (MDI line, search field, `.cm-content`), the modal guard released once focus landed, and the next Space TYPES — never `cycle_start`, never `mdi` (the MDI line sends on keydown). Tool editor (UX-02): the header X closes an unchanged form at once, asks "Discard changes?" on an edited one, Keep editing keeps the values, Discard closes; registry self-test covers the ask. Settings save status (UX-08): a keyboard-binding change shows "Saving…", the mock's correlated ok reply (by `req_id` from `lastCmds`) "Saved", an ok:false reply "Save failed — <section>: <reason>", a foreign reply moves nothing; the ledger cases (round 5, UI-I12): a refused keyboard save stays in the header behind the display's ok until the keyboard's own retry succeeds, and the ok for an older revision never reads "Saved" while a newer change of the section is still in the debounce (the status is sampled until the second request is out). The page-hide path (round 6): with a change in the debounce, a simulated hidden/visible cycle sends ONE `sendBeacon` to `/settings/keyboard` (routed), the status reads "Sent on page hide — not yet confirmed", a `settings_changed` blob with a DIFFERENT keyboard state reads "not on the server", the blob carrying the beaconed data reads "Saved", and no WS save follows the cleared debounce. Round 7: a first beacon that never arrived + a complete blob WITHOUT the section, and a refused (409) beacon + the blob with the STORED value, both read "Save failed — keyboard: page-hide save not on the server …" (no WS save; the header keeps the hint readable). Settings close guard (UI-K16): a changed macro draft asks "Discard changes?" on X, backdrop and a header switch (a registered modal of its own); Keep editing keeps it, Discard performs the navigation; an untouched new macro closes at once. Dimmed controls explain themselves (UX-09): the disabled MDI line carries the reason as its title and a real tap (`click({ force: true })` = pointerdown on a disabled control) puts it in the message center; a toggle whose OWN gate closed with a reason is a focusable `role=button` label — Enter and Space explain, Space never reaches Cycle Start. Help (UX-11): the Setup `Help: Go to positions` popover opens by click and by Space/Enter on the focused button, no machine command. Its geometry (round 5, UI-I13; touch): at 1280 × 900, 900 × 1200 and 900 × 1200 at 150 % CSS zoom the popover lies wholly inside the viewport on its first opening, its text fits without an inner scroll and reads in body typography (no uppercase, weight < 600). The taps are dispatched at MEASURED coordinates once the icon has held still for 300 ms (`tapSteady`): Playwright's own scroll-into-view under CSS zoom re-scrolled the strip between the two taps of one case in a loaded gate run (712 → 1171 px), the UA's light dismiss closed the popover on the first touch beside the trigger and the retried tap re-opened it. The open popover stays inside the viewport through 900 × 700 → 1280 × 700 → 900 × 1200 and re-opens inside it. |
| `feature-switches.spec.ts` | The switchable suite functions (settings split package 3): a first start with probing, surface map, toolsetter and macros off never paints their tabs or the macro bar (a MutationObserver from the first render — red on a stale "all on" and on an unread compensation); switched at run time the tab and the bar go and come back; the tab in use stays with its note until left; Probing shows the procedures of the functions on and goes with the last; surface map off with an observed compensation keeps its state and its OFF, nothing of the scan; toolsetter off takes its settings section, Measure Current and the M600 mode, Unload stays; camera off takes the toggle, the picture and the overlay settings; Settings › Features saves the section, Gamepad leaves the settings; the pad's commands carry `via`, off it is not read, on again a held button acts only after a release. |
| `display-live.viewer.spec.ts` | The display never stops while the page looks alive (2026-12-24): a program change after a simulation with contacts on a slow PC (the page's clock runs 2 ms a step, so a publication gets a task of its own — red before the fix with `estop_reset` for `estop`); every part of the page is broken one after the other and the rest goes on, named in the banner or said by the red bar; no part is patched by its parent (asked of Vue itself); a page whose own update stopped shows "Display stopped" and its E-Stop and power keys send `estop` and `machine_off`; the red bar covers neither Abort nor the safety keys. |
| `simulation-off.viewer.spec.ts` | The simulation per device (settings split package 2): a device whose simulation is off (the mock's first settings say so) runs no check — `getSimulationWork` all false after the path and the tool mark are in, after a new parse and an offset change —, has no timeline and no Sim tab, keeps the code panel's tool-change mark and shows the run's line from the program's track (motion_line names 7, the projection says 6); switched off during a check the worker ends, the timeline, the Sim tab, the collision marks and the tint go, the tool mark stays; on again a fresh check finds the collision; a shown Sim tab gives way to Program. "Off" reaches a hidden tab (plan checks v3 §1): S1 a visible and a hidden tab of the device, both computing, both workers end, a late publication starts nothing; S5 / S6 a hidden tab computing under `status_error` / a quiet poller ends its worker on the settings message alone (the gateway's half: `test_settings_reconcile.py`). |
| `checks-through.viewer.spec.ts` | The collision check runs THROUGH (operator 2026-11-26, plans checks v1–v3): G1 a camera drag, G2 a hidden tab (synthetic `document.hidden` + `visibilityState`), G3 an open Settings dialog — each judged by `e2e/phaseProof.ts` over the witness log (driver ticks every 200 ms, the shards' words and compute ends, a shard proven computing after the exit); G6 a `Worker.prototype.postMessage` tap sees no pause or resume through a drag, a dialog, a hidden tab, a re-parse, a publication and a rotary park, and the seam's own hold as its positive control; the start admission (S4c a refused re-check starts ONCE at the first fresh status after the show, never on the show; S4a a run begun while hidden — a due re-check, a payload and a settings adoption start nothing until the fresh status, which shows the run; S4d hidden again and an older epoch's frame open nothing); S7 the owned check's needBodies repair passes the closed admission and finishes hidden; S8 a late needBodies after a cancel or the simulation off re-posts nothing. |
| `scrub-start.viewer.spec.ts` | The simulation's beginning and Back to start (P6-b F11/F10, Codex R456): on a track with an entry move, middle → 0 and end → 0 by the timeline and by Back to start, a line near the top → 0, and Back to start again at 0 after a scroll by hand — every animation frame after the action at scroll 0, line 1 first, nothing marked, no band (a snap), the readouts at the start; with the Sim tab open the Program tab comes back at the top, a height change of the shown view keeps a scroll by hand; counter-controls: a null line mid-program (no line trust) and leaving the simulation keep the view, a re-entry starts at the top, a track without an entry move marks its first line (302, past the first view) in view; Codex R458's probe cases (desktop and touch Full HD): without an entry move, Back to start at 0 after a scroll by hand brings line 302 back into view, marked, on every press (MT-I32); the lines untrusted as a whole with the text and the preview one publication: timeline → 0 and Back to start (again at 0) show the top, a null in the middle keeps the view (MT-I33); with an entry move, Back to start during playback stops it at the top; counter-controls: no entry move with the lines untrusted keeps the view on a press (no line 1), a text that is not the preview's publication (the next one's text held back) gets no scroll from the start; Back to start dimmed like Play in a run and with the machine on, a refused entry (machine off, interpreter busy) starts nothing; portrait 100 / 150 %: two rows with Back to start in the link's room, the Sim tab through the side pane; a real touch tap (CDP) on Back to start at touch Full HD: the start at once, nothing sent to the machine; every bar form (8 viewport/zoom forms, live and dimmed): rows inside the bar, Back to start directly left of Play, the link only in one row, a press moves nothing. Red proofs `docs/reviews/p6b.mutations.txt`. |
| `program-header.viewer.spec.ts` | The program header's tool diameter on the Check basis card (P6-e, machine-day F6; Codex R461 MT461-01/-02): every guard reads the CARD's DOM — a header Ø that differs from the table's at the tool's row in warn, once on the card (desktop and touch Full HD; the card's screenshot in the test's output); a matching header adds nothing beside a second tool's difference at its own row; an unproven unit (a sub definition's G20) names the header "not compared", no warn; the text held until the check ended, then delivered: the hint joins that check's card with no sweep started, no re-check timer fired or pending; V → V+1 with V+1's payload held and its text proven: V's card takes nothing, then V+1's own check names its header; a text whose bytes are not its announcement's compares nothing; Codex R463 MT-I34 (case A Codex's own probe, adopted): `M70 / G20 / M72` and `G21 / M98 P100` calling a G20 sub — the header named, "units not proven — not compared", no warn; Codex R466 (its browser probe, adopted): `G21` then `;py,… this.execute("G20")` — the same plain "not compared". Unit guards `viewer/programToolHeader.test.ts` (the grammar, units, tolerance boundaries, duplicates) and `viewer/checkContext.test.ts` (the binding). Red proofs `docs/reviews/p6e.mutations.txt`. |
| `field-states.spec.ts` | Settings package 5c: every kind of control in its three states against the server — changed, refused, held — on desktop, touch landscape and portrait at 150 %: the bar whole in every scroller, over nothing, described in words, no box in the section moved; 3 : 1 from painted pixels in light and dark, drawn in forced colours; the HAL pin typed on the on-screen keyboard saved once by Apply, X, another section and closing Settings, never by a disarm; from a physical keyboard once, never over a newer value; the tool editor's marks. |
| `status-truth.spec.ts` | An old status decides nothing (status truth stage 1, Codex R805–R807): with the status withheld the banner says its age, every acting key closes, the stops go out from the real buttons (Spindle Stop, Pause), Power only switches off, the E-Stop key is never the Reset, a press held over a gap acts on no side of it, a key's press keeps its direction (Shift, Enter's repeats), the banner says it with no animation frame running, a finger zoom past the figures ends a jog; a jog ends when its axis' figure leaves the screen or stands still. The mock sends an EMPTY `status_delta` every 200 ms to each page that said hello, as the gateway does at a standstill — a spec that wants silence uses `withholdStatus` (`quiet` only stops the full echoes), one that sends every status itself `{op: "cadence", on: false}`; the extra fields of a `raw` status (a trip, a re-parse, a stale reader) are levels and ride every tick until the next ordinary status, `errors` and `timing` go once; no tick after a `status_error`. |
| `surface-guide.spec.ts` | Probing › Surface, the guided surface map: opens where the work stands, a press on Next sends nothing, the corner probed with Auto Zero for that job alone, a dragged corner saved once at the release, Fit to Program, a program beside the scanned area, one whose preview is not complete, the one message for a program loaded with the compensation on, no scan prepared under G92, a Load held through another number or way, a grid that makes no scan, a search that ends too high; every step in the six viewports with the next action on screen before anything is scrolled, on the machine's Full HD panel the whole step |
| `devices.spec.ts` | Settings › Devices (settings split, R335–R337; M8 device list, Codex R622–R626): ONE list, THIS device its first row in each of its three states — saved (name, address, tabs, rename, reset, no delete), unsaved (the mock's `{op: "deviceMode", mode: "unsaved"}`: the name field and Save device, the hello's address, "Not saved", the switch greyed), unbound (the reason, no field, no button, never "Save device"); this device's simulation switch saves without arm into its own profile on the section's revision (`base_rev`) and shows checked once the mock echoes; the switch's bar follows the server; two other devices' changes each say their own line, and Settings closed meanwhile keeps the row closed; another device's switch, rename and reset are closed disarmed and open armed — a CONNECTED one's too (MT622-03) — its delete stays closed while it is connected, an offline one's delete sends `device_delete` naming it; unsaved and unbound tabs grey every device setting with the reason AT the control (`[data-btn-hint]`), nothing sent; Save device sends ONE `device_save {name}` and nothing else, opens the settings, moves no side-pane tab (real navigation), binds a second tab of the browser without a reload; a Macros cell kept mounted across the connection's end says "Device not bound — reload the page", then "Not connected yet" (Codex R628 MT-I103); a press on the centre of a greyed switch with no label (the macro cell, this device's own switch) shows its reason, by mouse and by CDP touch; a mouse press on EVERY greyed control in Display and 3D Viewer (unsaved) shows "Save this device to adjust it"; Show Surface and the macro bar's cells (On bar, the order, Remove from bar) greyed until saved, the row's Edit and selection outside; the camera card works unsaved, stays as the tab has it through the save and stores on its next change; the own rename without arm; the bootstrap with a seeded `lcnc-defaults` (PUTs recorded at the route, `settingsOnHello` off to show what the bootstrap itself adopted): unsaved uploads no device section and keeps both values, after Save device and a reload nothing is uploaded either (and after Reset this device), an OLD profile missing the section migrates it, a refused PUT adopts nothing. The mock's default stays ONE saved device with the simulation ON (`withDevice` in mock-gateway.mjs) — camera.spec and the others rely on their device saves landing. |
| `dialogs.spec.ts` | The dialog contract (design wave D2, plan Anhang B), one table row per dialog (23): `role="dialog"` named by its title, the tier, the action order (the cancel side left), the initial focus Anhang B names, Tab AND Shift+Tab only inside the topmost dialog, its own helper, the safety strip and the banner's Abort / Acknowledge (backwards first — the initial focus sits early, so the walk wraps to the safety strip within a few stops even in Settings), Escape = exactly `estop` with the dialog still open, the backdrop by kind (info/confirm close, forms and flows stay), the focus back on the control that opened it, nothing sent by closing, and the registry self-test before and after. UI-D01: from Settings, from a stacked "Discard changes?" and with the text keyboard open on a Settings field, Tab reaches the banner's Abort and Enter sends exactly `abort`; after the run ends Tab stays in scope and Space sends nothing. UI-D06: a tool-change dialog opening over the tool editor's keypad pauses it — an unapplied expression and the empty entry come back exact after > 600 ms (two visibility polls), the field is unreachable by Tab and by pointer meanwhile, a draft filed by an outside tap stays as it is, only Discard ends it, nothing is applied. Review round 1/2: a HIT TEST on every row and every Tab stop (a pointer at the focused element lands in the focused dialog); UI-DI01 (a flow stays the operating position with Settings / Messages opened in either order), UI-DI02 (a lower dialog closing leaves focus in the top), UI-DI04 (after a disarm the fallback lands on the dialog container, never body), and Run from line's initial focus at two heights. |
| `tabs.spec.ts` | The one tab navigation (design wave D3): tablist/tab/tabpanel, one Tab stop per list, arrows move focus without selecting, Enter/Space select, Left/Right wrap, Home/End, Up/Down a row in Probing's grid of four columns; with keyboard jog on and the navigation keys bound to jog, a focused tab sends nothing (control: the same key on an unfocused page jogs; mutation-checked — without the list's preventDefault 16 jog commands); a tab switch sends nothing, a running jog stops; a modified navigation key (Ctrl / Alt / Meta / Shift × the six keys) on a main tab, a Probing tab or a Settings section sends nothing and moves no focus (round 4, UI-DI06 — Ctrl+ArrowRight used to jog; control: the bare key on an unfocused page jogs); a Probing procedure switch (grid and narrow select) stops a running jog before the keyup and sends nothing without one (UI-DI11); a hidden panel refuses focus; the Run-from-line spindle preset is one radio group Rev · Stop · Fwd; the narrow side pane (150 % portrait) shows two selects on one row and returns to the lists with the same selection. |
| `forms.spec.ts` | Controls and forms (design wave D4), at the DR viewports: on the strip, every side-pane tab, every Probing procedure, the G-code Reference, the tool editor, the import preview, the macro parameters and every Settings section, every visible field has an accessible name and every visible `<label>` labels a control; fields and md buttons are `--control-h` tall in the side pane and dialogs (32 px desktop, 44 px touch), at least compact in the strip and in tables; a probe field's unit is its description and its keypad readout and follows the machine's linear unit (mm → in); a label tap opens the field; a count refuses 2.5; a reset sits at the end of its section and its confirm keeps its button's gate (setup / probe, not the looser safety / ready); the tool table's row actions look alike and name their target, both binding tables read Action | binding, the gamepad inverts only the machine's stick axes. |
| `touch-surface.spec.ts` | The touch surface (operator, real machine 2026-09-26): a touch `contextmenu` (Chromium's end of a long press) is refused on a hold button, a dimmed control's wrapper, a plain button, a slider, the view cube and a label, allowed in a text field; a mouse right click on a desktop session is left alone; no tap highlight on any surface; icon-only header pills are centred and as tall as the text pills; a help icon's invisible target is 24 px (a press 11 px from its centre hits it) and its glyph never makes a form label row taller than its text. |
| `idle-load.viewer.spec.ts` | F16 (Codex R631–R633): a table chain carrying a dense, clipped program with its overflow — ±2 µm noise on every joint and the table pose draws nothing (3-axis; 5-axis linear), the same ±2 µm zoomed in to pixels draws by the bound (−2 / +2 / 0 µm in turn from 0, each status sent once the page has handled the one before — `streamDecided`, 2026-12-14: none skipped, at least 90 % decided and drawn by the bound), a real move skips nothing and draws (paced the same way), a 1 µm creep draws when visible with no real vertex lagging ½ px (vertex oracle `getPoseLag`), any rotary move between the clip planes and the work draws (`chain`; paced the same way: none skipped, at least 90 % by the chain), the ghost marker at the stamp's 0.01° appears / goes in the next frame (`set`, the TRSRN fixture model), the ViewCube draws nothing at rest and draws on a camera move, a hover, a theme and its held-back font, a pulsing (not-homed) banner paints < 20 main frames in 3 s (the old background pulse ≈ 360) and so does the rest — homed idle with an unread message (2026-12-12), a lost and restored WebGL context shows the scene again at rest (a screenshot's share of pixels, decoded in the page) and the jitter after it draws nothing. Each prints its numbers (`[F16]`), the noise case also the decision's cost per pose-only status on that scene, the bound's share alone and the page timer's measured step (a record, no limit); mutants in `docs/reviews/maschinentag.f16-build.mutants.txt`. |
| `appearance.spec.ts` | Design wave D8: the state banner keeps opacity 1 through a pulse (the not-homed pulse; the background moves, the words never fade; measured as the layer over the fill since F16; the poles: strong at 0, faint at half the period); at rest (idle, an unread message) nothing animates — the banner one static fill, the message button a static tint, no running endless animation on the page (2026-12-12); under prefers-reduced-motion the banner (not homed and E-Stop), the E-Stop button and the probing dot have no animation and the fill still carries the state; under forced colours the focus ring is ≥ 2 px, the selected tab differs from the others and the banner is outlined. |
| `contrast.spec.ts` | Design wave D8a: every visible text meets 4.5 : 1 against what is RENDERED behind it — its colour through the ancestors' opacity over the translucent layers down to the first opaque one (the pulsing banner: its own fill AND its `::before` layer over it — both poles, F16; the run requires such texts); a floating card (HUD, hint, help) over the page AND over `--fg`; disabled controls exempt; measured once no transition runs. Five passes (light, dark, hc-light, hc-dark, auto under a dark system) over the page at rest, Program with a selected line, Run from line, the editor, the file list, every tab (Tools with the loaded tool), an open help card, every Settings section, the G-code reference, the hint, the status notes, running, a preview re-parse, a safety trip and E-Stop. Per pass the focus ring: ≥ 2 px, `--focus-ring`, ≥ 3 : 1 on bg, panel and button. |
| `start-ask.spec.ts` | The start question (start message, R502–R505): the question opens only after the press that caused it ends (the hold fired with the finger down), Cancel sends nothing, the next press is a new attempt; the dialog's action is a hold sending the consent of exactly this ask once; an E-Stop (Escape) and another client's Abort void the open question (`start_ask_voided`; the panel's Abort lies behind the modal) and nothing is sent after it; a press while a start is on its way sends nothing; a question that comes back after another client's PROGRAM run began opens nothing (Codex R517 MT-I55: a new attempt goes out); after the start's own MDI preparation the question at its record opens (R522 MT-I64); a foreign run first seen SENT at idle, or `sending` → `sent` at idle, ends a late ask for Start, Step and run from line (R524); no reply: said once, never retried; Space held through the question (key repeats) starts once; run from line: the entry ask for the frozen job answered `unchecked`, the sequence's status ends the attempt even before the reply. The mock answers a start like the gateway — unscripted the ordinary verified start (ok, `attempt` echoed; `auto_run` `auto: "written"`), `{op: "startPolicy"}` scripts the ask, a delay, no reply and the sequence. |
| `start-cost.spec.ts` | The start question's cost on the main thread, MEASURED in real time — a stall guard of `realTimeHolds.test.ts` (the page clock fakes `performance.now`): a MessageChannel loop's longest gap at idle, through the hold, the send and the ask, and over the dialog's opening (2026-11-26 on the VM: 15–26 / 16–24 / 13–16 ms — no long task; each below 200 ms). A hold the loaded runner ended by a stall ("Page delayed — hold again", nothing sent) is named and taken again, at most three times. Shares `startAskFixture.ts` with `start-ask.spec.ts`. |
| `run-hold.spec.ts` | Starting motion is a hold (design wave D6): Start, Step and Resume fire on a complete hold only (a tap sends nothing and says "Hold to activate"), Pause stays a tap; Start with a selected line opens the Run-from-line dialog on a tap and its action is a hold (the line in `auto_run`); a macro without parameters runs on a hold, a command saved by another client during the hold cancels it and the next hold runs the new command once; a macro with parameters opens on a tap, Enter moves field → field → Execute and never executes, a value changed during the Execute hold cancels it; the macro bar dims with `probe`. Round 4: a new revision of the SAME program (`viewer_gcode_ready`, the text served late per `v=`) cancels a Start, Step or Resume hold at its arrival — hint, no command — and after the text lands a complete hold sends once; while the text loads Start waits (UI-DI05); Run from line: a revision mid-hold runs nothing, a changed text closes the dialog and clears the selection, the next run carries the NEW entry (`entry_x` 20); another program clears a line selection. The Run-from-line preset and Settings' default preset never uncheck each other — both opening orders, Settings on another section, all three values: checked = model = sent `spindle_dir` (UI-DI07). The parameter dialog follows its macro: a new command and name, a new parameter (entered value kept, the new default shown) and the macro's removal, each saved by `settings_changed` during the Execute hold, cancel it; the next hold runs exactly the visible command once; removed, Execute is disabled and says so (UI-DI08; the local-setter path is `useMacros.test.ts`). |
| `editor-guards.spec.ts` | The edit session is bound to its file: external program changes keep buffer A and raise the conflict banner, Save writes A only, a delayed save never reloads B from A, the CodeMirror import is bound to the session, an older save reply never touches a newer session, dirty Discard asks; upload name conflict → Cancel / Rename / Replace. |
| `touch-hold.spec.ts` | Hold-to-fire under real touch events (CDP `Input.dispatchTouchEvent`, `hasTouch`): tap → nothing + "Hold to activate", complete hold → exactly one command, slide-off / touchCancel / hidden page → cancelled, a new hold starts from zero; the teleported tool dialog is usable by touch (scroll, keypad, confirm, footer). The tool dialog's Cancel after an edit meets the discard ask, answered by touch. Every cancel says so at the control (UX-12): the slide-off hint "Hold to activate — stay on the button", a gate closed under the finger "Unavailable — <reason>" (no command), and the hold button's default title. |
| `input-session.spec.ts` | The unified input session (WP8): one layout per target, drafts per owner (also across number → text → number), outside tap / Tab out of the field or out of a key hides both helpers without confirming, focus returns to the field after OK/Cancel, text entry with REAL touch taps (`hasTouch`), page switches within the strip budget. Keys are pressed with real pointer input (`click`/`tap`), never `dispatchEvent`, so a covered key fails. Portrait 900 × 1200: the whole keyboard within the viewport at 100 % AND at 150 % (CSS `zoom` on the root = 600 × 800 CSS px) — what makes 150 % fit is the sticky Safety section folding its status detail while a helper is open — only there: at 100 % it stays (operator 2026-10-29) (a four-row compact form was measured too: it misses by 11 px whenever the header wraps one line more, which its pill texts decide at 600 px) — plus the MDI line (the readout), the banner and the safety buttons `toBeInViewport()` at both zooms (the portrait viewer floor is column-relative, `min(500px, 45%)`). A failure names the space budget (header, banner, safety, strip top). Also: `''` is a draft ("= 0 draft"), a neighbour's OK (busy latch) is not an owner end, a gate end drops the owner's drafts (fields and offset cells), and a real backend revocation INSIDE the latch ends them too (two status frames 50 ms apart — the status store applies frames per animation frame, so a close and re-open inside one frame is no state). Editor and search as owners (round 3): the first code line, Save/Discard and the search field are judged by `elementFromPoint` at their centre (a viewport rectangle misses clipping by an ancestor), ≥ 3 editor lines visible at 150 % (measured 7.2), and portrait edit mode folds the idle program controls (Start/Upload/progress gone while editing, back after Discard). Physical typing into the MDI line (round 4, UI-I11): `page.keyboard.type` with the helper open and after closing it, Enter sends exactly one `mdi` with the whole line, focus returns to the line through the busy latch, ArrowDown recalls the history entry, on-screen keys append. Field contract (UX-13): every visible non-readonly `input.inputField` in the MDI tab, the Tools tab, the reference dialog and Settings › Machine carries `autocomplete=off`, `autocorrect=off`, `autocapitalize=off`, `spellcheck=false`, a `name` and an accessible name (≥ 4 fields, or the scan is vacuous). Number keypad X (UX-01): by tap and by Tab + Enter it hides and keeps the draft (comes back marked), focus lands on the field and the next Space is the field's own opener; Discard drops the draft. UX-13 result: the MDI placeholder is "MDI command (↑↓ history)" and no scanned text field has the word "code" in its placeholder (Apple Passwords reads it as a verification-code field). Design wave D7 (touch, after a neutral first tap — the first touch re-lays the strip out under the finger): the close X is the top-right key, 44 × 44, of the number keypad and the text keyboard (Code and ABC) in landscape 1280 × 800 and portrait 900 × 1200 — no control above or right of it; the Code page's digit block 7 8 9 / 4 5 6 / 1 2 3 / 0 . - in both orientations, the letters in one reading order, ABC a–z row by row; the number keypad at 100 % and 150 % portrait with a strip owner and a side-pane owner: keys ≥ 43 × zoom, the keypad in the viewport, the owner field in view and hit at its centre, plus the first and last field on six axes. |
| `safety-during-edit.spec.ts` | The safety buttons while an input helper is open (operator 2026-10-28/29). Landscape 1280 × 800, 1920 × 1080 and 2560 × 1440: Safety at the strip's start and its section and buttons unmoved with the text keyboard, the keypad of a strip field and the keypad of a side-pane field; the keyboard and the side-pane keypad start where Jog starts, the strip field's owner section takes that place and its keypad follows it. A REAL press (mouse in landscape, touch tap in landscape and portrait) on Disarm, E-Stop and Power with each helper open sends `arm {armed: false}`, `estop`, `machine_on`/`off`; a 700 ms mouse hold on Setup's Home / Unhome X with the keypad on a Setup field sends it (landscape and portrait — the owner section must not move under the press). Portrait (touch) 900 × 1200: the machine info stays (8 status rows + the codes) with each helper at 100 %, the helper whole in the viewport without a strip scroll, the safety buttons unmoved; at 150 % it folds for the keyboard and the strip keypad and stays for the side-pane keypad (it fits), the helper still whole; back at 100 % it returns. 26 of the 35 cases were red at 729a7f4a (`docs/reviews/safety-during-edit.browser-red.txt`; the portrait safety taps passed there — portrait never moved Safety). Codex R224: a 3 s press on G55 and on Setup's help lands unmoved; two fingers (CDP touch) in both orders — one finger's release leaves the other's press and target in place; a cancelled touch and a right-button release end the press (controls); a 100 ms press at 150 % with the strip scrolled sideways keeps scrollLeft and the target (6 red at 3c24fbea, `docs/reviews/safety-during-edit.r224.browser-red.txt`). Codex R225: a touch opens MDI while the mouse holds G55 — G55 unmoved until the release, the release on G55 and nothing else hit, then the keyboard (red at 5cdf20e0). Codex R226: the queued keyboard kept or closed again under the held mouse at 150 % with the strip scrolled — G55 and the scroll unchanged until the release, then the wanted helper or the normal strip, no place left (closed again red at 61a9253f). Leftovers: a first touch that holds Home X stays on it and fires, the touch sizes apply after its release (red at 1d987b25). |

| `program-identity.spec.ts` | P2b-F1 (Codex R449–R451): the page never shows another program's preview or text as the active program's. A frame recorder watches every frame from the active program's change to the adoption of its own data (no frame names C while it shows A2's code or A2's published version): a new program at idle (the words, Start and Step open, Edit closed with its reason), a run started before its preview with the simulation on and off ("Preview after the run" in the HUD, the code panel and the banner; after the run "Text and preview loading"), the same path loaded again and A→B→A (an old publication never shows again), late text and decode answers of the old load, a reconnect (unchanged: the view stays and nothing is fetched again; another load meanwhile: hidden from the first status), the editor's load session (another client's reload of the same path is a conflict, the buffer kept). Every spec that shows a program makes its load through `e2e/programFixture.ts` (the identity fixed when the load is created, texts served with their fingerprint — R450 C3). The real LinuxCNC cases (a)/(b)/(c) with a real page: `~/claude-work/p2bf/native/p2bf_native.py` (local, the P2b check's page driver; evidence `docs/reviews/p2bf.native-*.json`). |
| `telemetry-metrics.spec.ts` | The P3 measuring instrument in the real page, real time (`docs/architecture/trace-and-forensics.md`): a 280 ms block becomes a `stall` row (n ≥ 1, the histogram past the 150 ms limit, the Long Tasks count apart); a tapped hold reports `hold.refused` `released` without `gap_ms`, a hold stalled by a 300 ms block `stalled` with its own `gap_ms` and sends nothing; a tap and a whole hold each report one `hold.fill` (`released` / `fire` with `fit: rate` — F13); a second trusted touch contact (Chromium, CDP) on a running fill and at once — the first fill's start proven pending at the second press (capture listener, the first hold's `fit: none`; tried again up to 4 times) — starts the fill again from empty (R635–R637: the new start after the block, in three frames no more width than the time since at the fit's rate, every width read from the held button with a finite scale); a batch answered 500 is reported in front of the next one as `telemetry.dropped`. |

Every case sets its own preconditions (its status envelope; the fixture has
reset the worker's mock and confirmed the baseline before it); a spec must pass
alone AND inside the full `npm run test:e2e`.

The trace and the trip bundle (P3) are held by two backend files the backend
gate discovers: `lcnc-gateway/test_trace_rotation.py` (real processes; the
launcher's `_trace_append` block extracted from `lcnc-suite` and run in bash;
`python3 test_trace_rotation.py --red <dir>` runs the two-writer and the
fragment scenario against another `lcnc_trace.py`) and
`lcnc-gateway/test_trace_bundle.py`.

## Frame / strip states (layout gate)

`layout.spec.ts` also guards the side pane's patterns in the four DR states
(desktop, touch landscape, touch portrait, 150 % portrait): the navigation
budget (tabs or the narrow selects, no clipped name, the probing content
holds its form rows — measured on the real FormField), and the tab pattern
(design wave D5, N80): every tab with Abort has exactly one, at its action
group's right edge with nothing interactive to its right, and a tab's head
rows keep the order object line → machine actions → management. And the
viewer's overlays (design wave D9): with 5 and 6 axes, every HUD warning
line up and a preview re-parse, in the four viewports at 100 % and portrait
at 150 %, the DRO card, the findings card, the ViewCube and its quick grid
lie inside the viewer and apart, and the DRO card reports `data-hud-fit=
"fits"` (landscape from 150 % is the named WP-DR limit, not swept). Since
review round 6 with a PROGRAM loaded (a preview with sequence data: the
scrub bar is up and swept too), at HUD scales md and xl, every axis row
shown, a folded findings card naming its warnings, and the chosen form
holding still for 2 s (20 samples — the fit once swung between two sizes).
Since review rounds 7 and 8 also the scrub bar's INSIDES, the simulation
banner and the OPENED detail views: a program without findings, one with a
limit violation, and one with the limit plus two collisions
(`__viewerDiag.setCollisionHits` — the layout mock's model has no moving
pairs), portrait at 100 % and 150 %, idle and simulating, folded and then
in BOTH opening orders (More then the warnings, the warnings then More),
every close by a real click: the timeline >= 120 px, no row wider than the
bar, every rendered control, readout and "?" scrolled into view and
hit-tested at its centre, every button's words whole, the folded toggle
counting the findings, one detail view at a time, an opened view leaving
the DRO's form; after every step the bottom column and the warnings card
inside the VIEWER, both toggles' centres inside it, the simulation banner
geometrically apart from both cards (it ignores the pointer — a hit test
passes through it) and every line of an opened warnings card in view once
scrolled to; simulating, the banner whole, the DRO still `fits` with every
axis row. At 150 % the test requires both toggles to be offered (the case
under test exists). Since round 9 the same geometry with the DRO card OFF
(Settings → Layers → HUD): switched off at the desktop and then resized to
portrait 150 %, and off from the first settings after connecting — the
narrow flag as the pane says, the short banner's "?" reachable, the cap =
the viewer below the banner, the column check, through simulation on/off,
More opened and a zoom change with More open; the HUD back on as the
counter-check.
Every viewer scroller (the warnings body, the findings row) scrolls only
past a CUT line — sideways never — and an uncut warnings body the operator
has not opened lets the pointer through; a "?" in the warnings card (the
off-datum chip, alone and first of several; desktop, portrait 100/150 %)
answers over its whole `--help-hit` area. A "?"'s invisible hit area once
made the body scroll 6 px sideways and take the pointer (operator's live
look 2026-09-27) — beyond the audit's 4 px sliver window.

`setup-layout.spec.ts` pins the Setup arrangement by axis count (operator
2026-10-29/30, Codex R233/R234) on the visible layer: 14 configs (1, 2, 3,
4 XYZA / XYZC, 5 XYZBC / TCP, 6, 6 TWP, 7, 8, 9, synthetic 7 / 9 TWP) × 1280
landscape, touch, touch at 150 %, portrait, touch portrait and touch portrait at 150 % ×
ready, dimmed and mixed homing: no control outside, clipped or overlapping
(`measureLayout`), no landscape label on two lines, every action exactly
once, the axis columns and each action group's buttons per row as LITERAL
expected values (Codex's matrix), the actions under the last column /
beside / under every axis per form, the WCS title on the SETUP line with G54
level with the first axis row (landscape) or above two rows G54–G58 /
G59–G59.3 (portrait). Tab walks the axis rows, the actions in order, then
the WCS; every control can be brought out from under the pinned Safety
section and takes the hit at 150 %; a long frame chip ("MACHINE · off datum",
TWP "… · datum moved", from real status) changes neither the section's size
nor a fixture's place, the chip whole and on one line; a finger held on G55 (CDP touch) while the chip turns long and short again — G55 unmoved, still under the finger, chosen once on release (Codex R235 SL-01: touch portrait at 100 %; it found Jog's plane note shifting Setup in landscape too); every strip title's "?" centred on its line within 0.5 px (desktop, touch, portrait); a new axis set re-lays the section out. 82 of 90 red
at 5fb6c761 (`docs/reviews/setup-layout.browser-red.txt`; the 8 reach cases
hold there too); the R235 additions 4 of 15 red at 9303cf6e (`docs/reviews/setup-layout.r236.browser-red.txt`). The rule itself: `setupLayout.test.ts` (literal results
for 0–9 axes, TWP, portrait, the six-row budget).

`layout.spec.ts` measures the FRAME — the strip, the viewer
pane and the content area, bounding box AND `clientWidth`/`clientHeight` —
and enters every state the bottom strip can show: the number keypad from a
setup field and from a panel field, the G-code keyboard, a macro bar, the
E-Stop / unhomed / message banners and the kins chip. The frame and the
always-visible reference controls (Safety, plus the keypad's owner section)
must not move; a macro bar may only take its own row in landscape
(`viewer.height`, `content.height`, `strip.y`) or its own column in
portrait (`viewer.x`, `viewer.width`, `content.x`, `content.width`, and
their client sizes). Two negative controls prove the gate sees the original
defect, using the keypad from a PANEL field (Safety + keypad only, so the
strip's overflow — and with it an auto band — is gone): injecting
`overflow-x: auto` on the landscape strip (strip/viewer height change) and
`overflow-y: auto` on the portrait strip (inner width and pinned controls
change; the portrait fix is `overflow-y: scroll` — the strip is a
`<fieldset>` whose inner scroll box ignores `scrollbar-gutter: stable` in
Chromium). Both assert their overflow precondition and skip on macOS overlay
scrollbars. The test browser SHOWS scrollbar bands (`launchOptions:
ignoreDefaultArgs ["--hide-scrollbars"]` in `playwright.config.ts`):
headless Chromium hides them by default, and with no band the whole gate
passes on nothing.

## Camera gate (default framing only)

`src/viewer/cameraFraming.ts` is the one rule for the default camera pose:
target = the travel box's centre, eye distance = max(2.345 × maxDim,
1.05 × model radius + near), where the model radius is the bounding sphere
of every non-stock part about the target at the scene's pose. `viewer.spec.ts`
drives a bed/column fixture far larger than its travel box
through `window.__viewerDiag` (getCamera / getPartBounds / setView /
setViewDirection / switchProjection) and asserts the eye is outside every
part at the default frame, in all 26 ViewCube directions, after every
preset, in both projections and at Reset's endpoint — plus a negative
control (the old travel-box distance from diagonally below lands inside the
bed). Unit tests: `cameraFraming.test.ts`.

## Viewer palette (design wave D8c)

The viewer's colours are roles per theme (`--viewer-*`, style.css) resolved
by ONE function (`viewer/viewerPalette.ts`): Automatic = the theme's tokens,
Custom = the operator's seven colours over them (limit, selection and
collision stay the theme's). `themeTokens.test.ts` checks the palette
directly: every line role ≥ 3 : 1 on the theme's background (≥ 4.5 in HC)
AND on the lit machine (a table top renders ≈ #e0e0e0 in every theme), the
six path roles ≥ 0.12 apart in OKLab. `viewerSection.test.ts` pins the
migration (UI-D05: no stored section → Automatic, any stored palette →
Custom unchanged, custom colours survive Automatic ↔ Custom, the merge is a
fixed point for save / reload and a second client). `viewer.spec.ts`
reads the colours off the DRAWN materials (each tagged with
its role, `__viewerDiag.getPalette`): Automatic follows a theme switch — the
collision tint on screen included (`__viewerDiag.tintPart`) — a legacy
palette from another client is Custom and stays through a switch, Settings
switches Automatic ↔ Custom and keeps the custom colours stored, the legend
shows the drawn colours with the rapid dashed. `scenes.viewer.spec.ts`
renders a model with a dense and a thin path, limit
overflow, the driven path and the selected line in the four themes and
asserts the structure: the drawn roles and the WIDE selection (a
LineSegments2 >= 3 px carrying the line's segments, visible); it attaches
the eight images to the report (and to `SCENE_OUT=<dir>`) for the review by
eye. WebGL scenes are NOT
screenshot references (they differ between the VM and CI; the tool dialog
masks its canvas for the same reason) — a palette change is reviewed on
rendered scenes by eye and guarded by the material colours.

The scrub bar (operator 2026-10-29, `sim-panel.viewer.spec.ts`): the speed select right after Play (Back to start on Play's other side — P6-b) holds the Sim tab's value; no progress band over the track and no coverage once the check is done; the link shows the Sim tab; the timeline bar holds 3 : 1 against the 92 % card composed over the page and over geometry, and against its thumb, in light, dark, hc-light and hc-dark, in and out of the simulation, never dimmed; a 2 min, 6 h and 30 h program at 150 % portrait keeps the timeline ≥ 120 px with the elapsed time whole; a portrait viewer (touch 900 × 1200) takes two rows: Sim, Back to start, Play and the speed above (Back to start in the link's room, P6-b), the timeline, the coverage and the time below. `collisions.viewer.spec.ts` reads a stopped provisional check's coverage as "75 %" in the bar with the title "provisional from L7, stopped at 75 %", and the C2 states: "30 %" running, "40 %" with a glyph in the warn role when paused, empty at the end.

Viewer contrast (plan `docs/reviews/viewer-kontrast.plan.md`): `themeTokens.test.ts` checks the pair table (`viewer/palettePairs.ts`) in every theme block — colour-separated pairs under normal, protan, deutan and tritan simulation, every pair under normal vision, a cue for each pair without colour separation — and the selection's core-or-halo rule. `scenes.viewer.spec.ts` "the width ladder" measures the IMAGE: a top view onto a lit table with a program line, a line flagged outside the limits and the backplot, four themes at DPR 1 and 2; the drawn width across each line is the sum of each device pixel's coverage by the role colour against the local background (feed and limit ≈ 1, backplot 2 × DPR; a missing line reads 0), every role line opaque, then the selection's profile over the table: core in the middle, halo 2.5 CSS px either side — also after a resize. The HUD layer is off there (the scene is measured, not the DRO card). Red: a backplot in world units (0 px), a halo as narrow as the core (the sides read the table).

The code panel's findings (`layout.spec`, V3): a program with violations and collision hits — a glyph and a name per line (▲ "Limit violation", × "Collision", × "Limit violation, collision"), none on a clean line, the code at one x. The tilted work plane (`layout.spec`, V4, TWP profile): five live states and a simulated plane beside a live machine claiming staleness, with the HUD visible (four themes, a scene per state attached for the eye), folded (portrait 150 %) and off — the label on the object, role, dashed edge, arrow and HUD word from one decision, the edge opaque, the mode line saying each part once; red with the old HUD word ("plane stale" beside "head moved") and with the old mode line ("TWP · G54 · G54"). The non-text pass (`contrast.spec`, V5, five themes): card edges on the scene, switch edges/knobs, button glyphs and slider thumbs from rendered pixels; red on the pre-V5 styles (card edges 1.37, switch off 1.3–1.4, knob on the dark blue 2.4–2.5). The palette's origin (`viewerSection.test.ts` and `viewer.spec`, V6): stored without a mode → "legacy", kept through a save and reload and a layer toggle, the Settings note and its one-tap switch to Automatic (colours kept, the choice marked "operator"); a mode without an origin → the offer only; an operator's choice → quiet; red without V6 (no note).

The promise is exactly that: the DEFAULT frame starts outside the model.
Dolly, pan, later machine motion and the linear Reset tween between two
poses are not covered — this is not a camera-collision system, and
`polygonOffset` was left as it is.

## Browser layout regression checks

Layout checks run automatically in `npm run test:e2e` and therefore in the
offline frontend suite and pull-request CI. They use each worker's own mock
gateway (port 4500 + its slot), not a running LinuxCNC session or the
development server on 5173. Build first: these tests serve `dist/`, not the
working Vue sources. With ONE shared mock, `viewer.spec.ts` beside
`scenes.viewer.spec.ts` (review round 6) failed the clean-rebuild spec in every
full `playwright test` — the other spec's program and axes reached its renderer
— so the serial projects ran their files on one worker; with a mock per worker
that broadcast is gone, and the leak probe was repeated beside the heavy viewer
specs before the switch (per-worker mock R263). `src/playwrightProjects.test.ts`
pins the projects. The offline gate's single `playwright test` is the
arbiter — a per-file loop is no substitute.

**The serial tail project `e2e-alone` (G1, Codex R586/R596).** Every spec runs
in `e2e` on the workers except `checks-through.viewer.spec.ts`, the collision
check's phase proofs: its project depends on `e2e` and has `workers: 1`, so
the file runs AFTER every other spec, alone, on one worker with its own mock.
G1 (the check computes through a camera drag) was red three times in full
runs (issue gaps 1005 / 1278 / 1516 ms against the unchanged 1000 ms bound):
each drag step re-renders the machine on the runner's software GL, measured
~90 ms serial and up to 392 ms beside two more G1s
(`docs/reviews/maschinentag.r596.g1-probe*`); beside the other viewer specs
the driver could not issue its ticks — plausibly those renders under load.
Serial the gap stays ~350 ms. The criteria are unchanged (1000 ms, 800 × 600,
every tick); the tail proves the check computes through a drag, not that it
does under any load (that is the Mac / VM measurement's). Two mutants are red
in the tail: a silent pause on the camera's start/end, and the hold seam
during the drag. A selection (`playwright.select.config.ts`) narrows both
projects to the selected files and chains them; a red `e2e` test skips the
tail, which the gate's `judge` fails as skipped.

**Real-clock holds wait for the page at rest** (`e2e/pageRest.ts`,
mg-f13-1 / mg-f13-2): every hold test on the real clock
(`hold-stall-mouse`, `hold-stall`, `start-cost`, the hold tests in
`telemetry-metrics`) calls `pageAtRest` before its first press — the
page's frames at most 120 ms apart for 1 s in a row, by their stamps AND
by when each callback ran (a block inside the last frame keeps its stamp,
Codex R643), decided only within 20 s; a timeout names the gaps.
`src/realTimeHolds.test.ts` requires, in every real-clock hold spec, each
test's first press after an AWAITED wait — read from the TypeScript syntax
tree in source order (no comment is a call); a top-level helper counts as
what it does first (`gesture` pressing before its own wait is a press,
`open` waiting is a wait); `e2e/pageRest.spec.ts`
holds the helper against a block in the middle and in the last frame of
its window and against its deadline alone (Codex R643 / R644).
After a load the page still works (module start, the first renders on the
software GL); under the gate's load that work reached past the press and a
hold there is rightly ended as stalled. A stall later in the test is the
test's own proven-stall retry. Page-clock hold tests need no wait.

**Running the tail file by hand: add `--no-deps`** — a CLI file filter does
NOT narrow a dependency project: `npx playwright test
e2e/checks-through.viewer.spec.ts` runs all of `e2e` first (found the hard
way: 1282 specs and a full /tmp). Use
`npx playwright test e2e/checks-through.viewer.spec.ts --project=e2e-alone --no-deps`.
(`npm run test:layout` / `test:visual` below still name the old serial
projects, gone since R263 — they fail with "project not found"; run the spec
files directly.)

```sh
cd lcnc-webui
npm run build
npm run test:layout
npm run test:visual
npx playwright show-report
```

The two checks complement each other:

| Check | Coverage | Failure conditions |
| --- | --- | --- |
| Geometry (`e2e/layout.spec.ts`) | 3 Axis XYZ, 5 Axis TCP XYZAC, 6 Axis TWP XYZABC; 1600×1000 desktop, 1024×768 compact, 1280×800 touch landscape, 900×1200 touch portrait; Safety, Jog, Setup, Overrides, Spindle and Tool panels | Overlapping or collapsed controls, controls outside their panel, clipped button content, clipping inside a panel, controls moving/resizing/disappearing across permission changes |
| Reference images (`e2e/visual.spec.ts`) | Jog and Setup for all three profiles, desktop and touch portrait, homed and unhomed; additionally stale TWP on the six-axis profile | Appearance differs from a committed reference beyond the configured pixel tolerance, or a reference is missing |

The narrow side pane's CONTENT budget (implementation review round 4,
UI-DI09 / DI10) is its own case, at 900×1200 touch, 150 % and 100 % CSS
zoom: Program with a 40-line program shows at least three whole code
lines and Abort hit-testable inside the pane; at 150 % the management and
the run options are hidden behind "More program actions"
(`aria-expanded`), unfolded every one of them is hit-testable (scrolled
into view inside the pane) and the code keeps its three lines; at 100 %
there is no toggle. Tools with three real tools: the table header is no
taller than a tool row, the description keeps 7 em and is not covered at
its centre, a whole row shows at first sight, the pinned row actions
touch (nothing between them) and their header cells are opaque, the tab
never scrolls sideways or as a whole, the row actions and the head's
actions are reachable. Proven red at 150 % on the round-3 build (0 code
lines).

The geometry matrix transitions through homed, unhomed, machine off, E-stop,
disarmed, running, paused and back to homed. It also checks TCP on the five-
and six-axis machines, and both oriented and stale Plane states on the
six-axis machine. State assertions wait for the browser to render each mock
envelope before measuring. These envelopes exercise UI rendering; backend
policy tests remain authoritative for actual machine permissions.

Permission changes must preserve each native control's position and size to
within 1 CSS pixel, relative to its panel. Mode changes can add status text,
so those states get clipping/overlap checks without the same geometry
constraint. Disabled controls count; their explanation wrappers do not count
twice. Scrolling outside a panel is intentional and is not flagged as
clipping. The suite also deliberately injects the original disabled-button
shrinkage and several synthetic defects to prove the detector catches them.

Visual references live in `lcnc-webui/e2e/__screenshots__/visual.spec.ts/`.
They use Linux, the Chromium version from the committed Playwright lockfile,
scale factor 1, light colour scheme, fixed locale/timezone and reduced motion.
The UI font is the one the product ships (Inter, `src/assets/fonts/`, SIL
OFL): references, geometry tests and every operator's browser render the same
face, so a layout reserve measured here holds on the operator's machine.
Until 2026-09-25 the references injected a test-only DejaVu Sans while the
product used each machine's system font. The code surfaces ship
JetBrains Mono the same way (`--font-mono`).
The sticky Safety panel and scroll-edge shadows are hidden only during
Jog/Setup capture so they cannot obscure the panel being compared. Geometry
tests still inspect the normal application, including Safety.

[Playwright notes that screenshot rendering depends on the environment](https://playwright.dev/docs/test-snapshots).
Visual checks therefore skip explicitly on macOS/Windows; the geometry
checks still run. Keep reference updates on Linux with `npm ci` and the
matching installed Chromium. The image tolerance is 0.2% differing pixels,
with a per-pixel colour threshold of 0.2; geometric movement is checked
separately. A Linux CI run is still needed to validate a new baseline on the
CI runner, especially after upgrading Chromium or fonts.

On failure the HTML report contains the failing screenshot and browser
trace. Geometry failures also attach measured boxes/issues as JSON and an
image with affected controls outlined in magenta. Screenshot failures show
expected, actual and diff images. CI retains `playwright-report/` and
`test-results/` in the `frontend-test-evidence` artifact alongside the suite
logs. Each local Playwright invocation replaces its previous report.

For an intentional visual change, inspect the failure and then run:

```sh
npm run test:visual:update
npm run test:visual
```

Review the changed PNGs together with the CSS/component change before
committing them. Never update references simply to make a failure green.
Normal runs cannot create missing references; CI refuses the update flag.

To extend coverage, add panel selectors, viewports or state envelopes in
`e2e/layout-fixtures.ts`. Reuse `measureLayout`, `layoutChanges` and
`assertLayout` from `e2e/layout-audit.ts` for other bounded panels or dialogs.
Mock-state projects are chained and use one worker; do not run several of
them together with `--no-deps`, which would bypass that ordering.

This is a regression detector with explicit coverage, not an automatic
usability judgement. It does not certify every viewport, browser, dialog,
translation, occluding overlay or real touchscreen. Operator guidance and
whether a workflow is understandable still need human review.

## Collision sweep tests on real payloads

A test that sweeps a native payload (`toolChangePayloads.test.ts`) must hand
the sweep the track the way the page does (`ThreeViewer.vue`'s `trackCopy`):
the scrub track keeps its per-point WCS epochs as `wcsEpoch`, the sweep reads
them as `wcs`. A `ScrubTrack` passed straight to `sweepCollisions` has no
`wcs`, and every segment is posed in the first epoch's frame — a move under a
later `G10 L2 R45` is swept unrotated (found 2026-10-08; Codex R94's probe had
the same blind spot). Pass `{ ...track, wcs: track.wcsEpoch }` with the
`epochTerms` from `epochTermsFor`, and keep an obstacle on the rotated path
as the control that goes red without them.

## The believed start under fixtures that are not zero (P6-a)

`lcnc-gateway/native_start_probe.py` runs ONE case per process against the
real worker and LinuxCNC's offline interpreter (synthetic STAT). `--list`
prints every case's name; `START_PROBE_SHIFT=dx,dy,dz` moves every fixture
row G54…G59.3 by the same D (the metamorphic run,
`test_start_dep_worker.TestAFixtureTranslationMovesNoBelievedStart`, every
case twice, ~15 s on 4 threads). The cases from `plain` on carry fixtures
that are not zero (Codex's G54 100 200 −30 / G55 300 400 −60, the machine
day's G54, an inch machine, a turned G54 with a stored G92) and rotary twins
(`_rot`). `scripts/gen_start_dep_payloads.py` writes their payloads for
`startDepPayloads.test.ts` (the first endpoint in machine joints at the
believed start AND away from it) and `e2e/start-believed.viewer.spec.ts` (the
scene's tool tip at the entry move's end);
`test_start_dep_worker.TestTheBelievedStartPayloadsAreFresh` writes P6-a's 13
of them again through the generator's own `write_payload` and compares the
bytes with the committed files (~1 s; Codex R459) — a change of what the parse
writes fails there until the payloads are regenerated and the diff reviewed.
The older `e_m600_return.msgpack` is a known stale remnant, outside that
guard. The parity corpora offline, before
and after a change: `docs/reviews/p6a.parity.py run <tree> <out>` /
`compare` (the profile's own INI, synthetic STAT — no live gate).

## The changes between feed and rapid (path kinds)

`lcnc-gateway/test_path_kinds_worker.py` runs the REAL parse worker
(`native_start_probe.py`, the `pk_*` cases and 24 random programs per `@file`)
twice — as shipped and with nothing thinned (`START_PROBE_UNTHINNED=1`) — and
holds the merged path to the property: the same runs of one kind, their end
vertices bit-equal in every per-point channel, no dropped vertex further than
0.005 mm from the segment driven in its place, the limit flags and the time's
END the same — which says nothing about the order inside a run. The course
there (Codex R487 H1) is held apart: the dropped vertices run along their
segment one way (on the wire's values, with rationals and no tolerance — the
worker's arithmetic is not asked), each was at its own time where the segment is then, their
line, subroutine and call line are the segment's; programs to and fro by rapid
and by feeds of one line, rotary, inch, random (24), on a machine with a time
axis and — `START_PROBE_NO_TIME`, where the order rule stands alone — without.
`lcnc-webui/src/viewer/pathKinds.test.ts` takes the committed
payloads (`scripts/test_fixtures/path_kinds_payloads/`, written by
`scripts/gen_path_kinds_payloads.py`, kept fresh by the Python test) through
the merged track, slices, the entry track, the check's copy and sweep, the
drawn sections, the display levels, the part-frame bake and the packed lines,
and compares the place at every time of the un-thinned path, the line in the
middle of every move and the contacts of the sweep (a part, a part on a turning
table, the line of a contact on a straight run of rapids). Red proofs: `python3 -I docs/reviews/pathkinds.mutations.py`
(38; single files, no lock; `PATHKINDS_VITEST_CONFIG` names another vitest
config); at f0a437be, e99b3df3 and fd1878e0: `docs/reviews/pathkinds.h1.red.txt`. On the VM's
LinuxCNC: `docs/reviews/pathkinds.native.py` (four programs, the base worker as
the control) and `pathkinds.corpora.native.py` (the TWP corpus through
`live-twp`, the XYZAC corpus through `sim_parity gate`), each as the user unit
`native-run`. A G33 / G33.1 / G76 in a case of `native_start_probe.py` names its
spindle (`$0`): LinuxCNC 2.9.4 never initialises the interpreter's
`active_spindle` (only a `$` word, a G93/94/95 or a G96/97 sets it —
interp_execute.cc:247/257, interp_convert.cc G_33 / G_33_1 / G_76), so one
without refused ("Spindle not turning"), crashed or parsed by what the memory
held — `tap_first_g55`, `tap_first_g55_rot`, `r94_g76_returns_x` until
2026-11-25.

## The tool table read (P6 tool files read)

Rule R pure: `lcnc-gateway/test_tool_proof.py` — every cut position of an
io-format content (50 and 150 tools, io's own `T%-3d P%-3d` / `%+f` / zero
fields left out / ` ;%s\n`) is not complete, the full content is; Codex
R465's cut last digit (a proven ROW of a partial read) and R461's paused
writer; old file / new memory; TOL; unread lines and their T; the scope
(index 0, duplicates, T0, a random changer, a tool database, an unread or
EMPTY controller table); the REAL STAT dumps of native run 2
(`scripts/test_fixtures/tool_proof/run2-checkpoints.json`: the examples'
format, io's `%+f` with T1 loaded, the gateway's format after a reload, in
E-Stop); the Q465-1 switch. In the gateway:
`lcnc-gateway/test_tool_proof_gateway.py` — the reply (attempts, partial,
unchecked, a corrupt library, rev), GW-1 (the read sees a writer's
after-state, also through two cancels), the post-write job (the reply after
LinuxCNC shows the write with `_cmd_lock` free, the bound, superseded by a
newer write — nothing written back —, another controller, both judged after the
comparison too, a wait that fails, no reload sent),
`_preempt_inflight` with an abort and an E-Stop from ANOTHER client against
the WS edit and the REAL REST import route, MT-TF1 at the basis read and in
the write thread (all four edits), the switch; Codex R468: the admission
again after the write thread's check (a disarm, a lost connection, a start
during its reads — in the thread and by the event loop while the thread is
held —, the early admission kept, a begun write not taken back), a read and
an edit under ONE owner (revoked, replaced, rebound before and after its Link
is published — before and after the STAT read, during the library read, while
the reply is built, at the admission's own poll), the refusal's words and the
read's `edit_refusal` the same. `test_tool_proof.py` holds the words (each
cause, its way out taken, ≤ 60 characters), `test_tool_store.py` the strict
library read warm and cold (MT-I36). A test that edits on purpose
gives its fake status LinuxCNC's table: `tool_io_fixture.py` (`load_into`,
`loaded_table`, `LoadingCommand`, `nonrandom`; `settled_job`: the write job of
a test that stands in for the reload). `test_tool_commit_gateway.py` (Codex
R471): the writer lost during the admission's own STAT poll — the four edits,
the REST import, a program, a macro, a delete, a rename — and during the files
their commit reads; a Link, instance or configuration changed after the file
commit, before the NML write, while the reload is confirmed (the same INI on
the new Link); every way a reload can fail × the edits and the import, with
the metadata saved or not; the ping after the metadata; an abort of another
client and a second cancel during the failing reload. Client:
`lcnc-webui/src/toolTableRead.test.ts` (the epoch after a sequence restart,
each state with and without rows, unread lines, a written table's note per
outcome, head, tail and read) and `e2e/tool-table-read.spec.ts` (each state in the Tools
tab; what a written table left open) and `e2e/tool-import.spec.ts`. The red proofs:
`docs/reviews/p6tf.mutations.py` (pytest / vitest / page guards; under the
heavy lock).

Tool guard (Codex R476): `test_tool_guard.py` — LinuxCNC's own index assignment
against the compiled upstream reader's golden (regenerated and fuzzed by
`docs/reviews/tg.golden.py`; no test needs the compiled reader), the writer's
line, `prepared_refusal`, the shipped tables, the two pins of a real
`hal_reader.py` under the stub hal — and `test_tool_guard_gateway.py`: every
write class on the real WS and REST paths (the same index in another pocket,
shifted, only Z, unread, stale, cleared, under way, moving, the writer lost at
the new reads, the ghost line). A test that writes the table on purpose gives
its fake status a machine at rest (`tool_io_fixture.at_rest`,
`READER_AT_REST`; `controller_reads` and `armed_writer` do). Red at 24f3bd3a:
`docs/reviews/tg.red.txt`; mutations `docs/reviews/tg.mutations.py`; native
`docs/reviews/tg.native.py`.

LinuxCNC asked to load the table file (TF-2): `test_tool_load.py` (pure — every
row of `load_refusal` with its words, the ORDER by pairs, the `#` line through
`home_tools` with Codex's nine R479 files, T / P / Q at their edges, forms and
fuzzed files against the compiled reader's golden
`scripts/test_fixtures/tool_load/golden.json`, regenerated and fuzzed by
`docs/reviews/tf2.golden.py`; both sides' revision, the named differences, the
edit's words) and `test_tool_load_gateway.py` (the real WS path: the preview
and its owner; the four sequences after the same request against
`tool_io_fixture.SplitIo`, an io whose load, put and save are separate steps;
the `complete` basis run to its bound — the bound is the test's to let pass —;
each admission and the comparison held at ITS read with a disarm, unregister,
Link, INI, instance change; removal and its switch; a stop of another client
before the write, in it, in the wait, twice; the vocabulary). Client:
`src/toolLoad.test.ts` (§2.5 row by row), `src/toolTableRead.test.ts` (§3 as
the product of heads and tails), `src/toolLoadWords.test.ts`,
`e2e/tool-load.spec.ts`, the `dialogs.spec` row. Red proof
`docs/reviews/tf2.red.txt`, mutations `docs/reviews/tf2.mutations.py`, native
`docs/reviews/tf2.native.py` (12 cases, not in the stage's catalog).

## Tool shapes (P6-c bell 1)

`lcnc-webui/src/toolTableStore.test.ts` (one composed reply, two outputs;
`have_library`, a `same` completed or replaced by one full read; the forms'
jobs, hand-driven; a walk from the store's roots finds no decoded geometry),
`toolForm.test.ts` (every bound at its edge, a refusal is content, predicted ≥
made), `toolDrawing.test.ts` (three's lathe value for value, the budget of a
step read off the arrays), `toolShapeRecord.test.ts` (what pairs, keys,
decisions), `toolShapeCache.test.ts` (owners, the private entry, real buffers;
with `--expose-gc`: what an end lets go of). Gateway:
`test_tool_have_library.py`, `test_tool_store.py` (the revision once per file
state). Browser: `e2e/tool-forms.spec.ts`; `e2e/tool-shape-sim.viewer.spec.ts`
holds bell 1's contract — a tool never loaded is today's cylinder in the scene
AND in the collision request — and is turned over by bell 2. The mock answers
`have_library` like the gateway for a scripted reply that names a `library.rev`
(`withLibrary`). Red proofs: `docs/reviews/p6c1.mutations.py`.

## The coordinate basis (F-G5X step 1)

- Pure: `lcnc-gateway/test_coord_basis.py` (the scan, the op table, the
  ledger and its covers, PATH/CAPABILITY/DELIVERY, the tolerance, the
  mirrors, L20's after-effect, the publication binding, the jobs, the
  collector, the read's evaluation), `test_ini_start_record.py` (the
  launcher's start record, the persisted latch).
- Gateway: `test_coord_gateway.py` with `coord_fixture.py` — a fake
  controller that answers a read job like the interpreter (serials, echo,
  the `;py,` / DEBUG reply on the error channel) and a fake status poller
  that serves `_coord_status_cycle`, the ONE reader. The booking, the
  poller's observations, the read (capability, latch, re-check), the
  DETECTOR, the start slot (the REAL Cycle Start), the touch-off (G37a–f,
  interim, the write-thread admit), Offsets → Read. The dbd14cab touch-off
  guards elsewhere run under `coord_fixture.interim` (DETECTOR + interim).
- Installer: `test_example_install.py` `PythonReadMigrationTest` (G39–G43d)
  and the sync check.
- Page: `coordBasisView.test.ts`.
- Mutations (local): `~/claude-work/fg5x/mutate.py <worktree>` — each
  mutation applied, its guard run, reverted (16/16 red at 2ccf09c8).
- Native smoke (local driver, through `native_run`'s steps in the
  `native-run` unit): `~/claude-work/fg5x/drive.sh <commit>` — the
  deliberate read, a Z touch-off, NR11′ under the protection, a start from
  MDI after a run. NR12–NR20 and the plugin question are owed.

## The message reader (F-FLOOD)

- The reader: `lcnc-gateway/test_err_reader.py` — the frames (partial writes at every offset, corruption), the drain's bounds, loss (drop newest, the enclosing interval, the version after a payload or a proof, a raising poll its own lost seq), barriers (armed only by a poll begun after them, needing an empty poll, dying with their connection, bounded), CUT, STREAM_START (the epoch's first connection from seq 1, a reconnect at its cut), observers (never slowing the drain), the ownership flock, the hand-off, the C sink's budget (dropped and counted, an old sink moved aside); AST: the loop and the core print, emit or open nothing, and the main thread neither (main / _serve / _serve_ready; the end os._exit after a bounded join). Every reader and fake instance a test starts dies with the test process (`spawn_reaped`, PR_SET_PDEATHSIG). `TestReaderProcess` runs the REAL `err_reader.main()` with a fake HAL and NML (`write_boot`: the boot script and a fake `hal.py` beside it that, like LinuxCNC's, puts SIGTERM back to `default_int_handler` at its import): the hello, pings, a barrier; a second reader never reads; the R530 logging guard (the trace FIFO and the C pipe filled to the last byte while the drain goes on; then SIGTERM with both still full ends the reader in < 3 s); HAL's unload signal a regular end (exit 0, `errreader.ending reason=signal`, no crash record — Codex R536 MT-I70).
- The gateway's side: `test_err_client.py` (ErrSource driven by `err_core` over the real wire: the hand-over, freshness on the source time, the stall's CUT hand-over, the notices per loss episode (≤ 2, the bookings per version; a version that GREW ends with its total, MT-I69), the owed loss consequences (`TestOwedConsequences`: CUT after a loss, STREAM_START with an unknown loss, a later complete run, a failing notice owes nothing — MT-I68), Codex's v5 guard, the slow consumer, two losses, the late CUT, P2/P3/P4, protocol errors as death), `test_err_link.py` (ReaderSource + ErrLink against the real reader process: SIGSTOP / SIGCONT / SIGKILL, no reader, a wrong instance, backpressure, a NEW gateway connection while the reader lives — the literal cut in the same epoch, the unknown loss once, ready and a clean drain after it: v3 §4's named harness; the observer's drains), `test_err_gateway.py` (the admission at the write's entry and start, the stop class, the loss consequences — every step on its own, a failing ALL booking keeps the writes shut until caught up (MT-I68), a calibration start's LOST booked only once delivered (R537) —, every consumer must complete (`TestEveryConsumerMustComplete`, on the real source: the calibration, the observation, the cache check, the Collector, the error booking, a failure then a clean recovery — MT-I67), the cycle order by AST, the banner, no `error_channel()` at connect, the link started at the lifespan).
- One reader: `scripts/test_one_reader.py` (every form of `linuxcnc.error_channel` under any name; only `err_reader.py`; the drivers on the observer).
- Tests take a READY test source: `conftest.py` makes `link_fixture.source()` the gateway's `_message_source` per test; every fixture Link carries `link_fixture.PollSource` over its fake channel.
- Mutations (local): `~/claude-work/flood/mutants_reader.py <worktree> [ids]` (reader) and `~/claude-work/flood/mutants_gateway.py <worktree> [ids]` (gateway side) — each anchor asserted, `__pycache__` cleared, all red.
- The native drivers' own guards (no machine): `~/claude-work/flood/test_flood_summary.py` (the shared preconditions: the 28090a8d crash reports red, an injected crash red, a regular signal end passes; the F2 overlap, P5 mixed and restart judges), `test_flood_native.py` (the P5 routine's copy, the restart's holding display), `dry_flood.py` (all six variants with fakes).
- Natives (owed before shipping, under the heavy lock; `~/claude-work/flood/flood-natives.sh <commit>`: six runs — flood, small-cap, no-line, witness, p5-mixed, restart): a 150-message flood without a trip and the MDI echo under 0.5 s; C output dropped WHILE a paced burst is delivered (F2's overlap: `cd` rising inside the burst); the calibration's start behind a flood ending in an error and its run with result and error lines inside floods (v2 §6.2, `p5-mixed`); the small cap (`WEBUI_ERRREADER_MAX_ENTRIES=16`, a test knob): the loss exact and named, reads and drains inside it refused; SIGSTOP → writes refused at both checks, SIGCONT + fresh pings still refused until the hand-over, then ready; SIGKILL → degraded until restart; a gateway restart with the reader alive (`restart`: LinuxCNC held by a `sleep` display, the run tree's launcher run twice by the driver — one reader, the same epoch, the literal cut, the unknown loss once, the first write after the hand-over); an old config without the HAL line (locked, stops reachable) and a migrated copy; the logging guard live; the largest gap between good polls (`mg`) reported; the overlap witnesses (plan v4 §2, v5 §2).

## The process that sends to LinuxCNC (command process)

- `lcnc-gateway/test_command_writer.py` — two real processes and a real pipe, `fake_command_child.py` in LinuxCNC's place: every end of an order, the grant taken back at any moment, what the child says held against its order, silence, a start that fails, 600 stops raced against orders. A test process never starts the real `command_child.py` on the real binding (it opens nothing on another file than the gateway's).
- `test_writer_contract.py` — the stand-in every other backend test writes through (`link_fixture.InProcess`) against the real writer, the same cases, step by step. A test reaches the fake's own channel with `link_fixture.raw_command()`.
- `test_writer_lane.py` (what the lane makes of each end), `test_regain.py` (loss and way back with real child processes), `test_hal_chain.py` (what the watchdog hears meanwhile), `test_hb_open_orders.py` (the real heartbeat loop beside orders in step with it).
- `conftest.py` replaces `gw_instance._start_writer` for every test; `test_regain.py` takes the real one with `_WRITER_PROGRAM` = the fake child.

## The central Abort (banner Abort, stop lane, outbox)

- Gateway: `lcnc-gateway/test_stop_lane.py` (the arrival transaction, Q505-1's one predicate, the lane, the outbox — one loop per test, no TestClient) and `test_ws_command_worker.py` (two connections, the five disconnect points × Abort/E-Stop, the orphan hand-off, arm at the close, the sender's socket blocked; `TestTheArrivalIsTheReadersStep` — a `WebSocket.receive` hook acts IN the step that takes A's Abort: B's woken worker, B's woken handler, B's stalled socket — R1/M10/M11, Codex R525).
- Who may write (admission stage 3a): `lcnc-gateway/test_write_right.py` — the pure rules, the SOURCE held against its lists (a new write, HAL output or follow-up fails until it is named with the right it carries), every sequence cut between two writes, the receipt through a real WebSocket. A test that calls `handle_command` or `_cmd_blocking` directly gets its right from `conftest.py` (`_DirectCall`); one that tests the right sets `gateway._write_right` itself.
- Page: `lcncWs.stop.test.ts`, `ws/statusStore.test.ts` (`statusFresh`), `stopOutcome.test.ts`, `wsWorker.test.ts`; browser: `e2e/banner-abort.spec.ts` (the mock's `withholdStatus` op withholds every status frame; `replyFor abort` scripts a refusal, `joined` or `"silent"`; "lands between presses" wraps the page's `Worker` to count each relayed `viewer_init` and, with `e2eHoldInit` in the session, to hold the first one until `__releaseInit()`), `e2e/contrast.spec.ts` "the banner's Abort keeps a 3 : 1 edge" (forced state colours and pulse/flash phases on the real banner, five themes; the ring proven painted by a screenshot pixel).
- Real browser zoom (R505 Q-C8, R525): `lcnc-webui/scripts/bannerAbortZoom.mjs` on an Xvfb display (operator 2026-11-29 — the VM's own display renders no animation frames for a headed window): Chromium HEADED with the profile's default zoom level 150 % (headless ignores it) — `xvfb-run -a -s "-screen 0 1920x1400x24" node scripts/bannerAbortZoom.mjs <out.json>` (the three windows); the pinned Firefox (BiDi, `LCNC_FIREFOX`) with `layout.css.devPixelsPerPx` 1.5, one window per run: without a window manager its kiosk does nothing and a new window takes 90 % of the screen, so the screen is the window ÷ 0.9 — `xvfb-run -a -s "-screen 0 1000x1334x24" node scripts/bannerAbortZoom.mjs --browser firefox --window 900x1200 <out.json>` (1280×800: 1423x889, 1000×800: 1112x889; a persistent BiDi profile does not come up, so no xulstore size). Every layout read waits for proof that the page renders (two animation frames within 2 s, the document visible); the zoom is proven (devicePixelRatio 1.5, the CSS width the window ÷ 1.5). Cases: no status yet, rest, running, paused, E-Stop, trip, all actions; the three helper cases each on its own, by the first operator route that works in the window — a dialog + its number keypad (header › Settings › Machine, else the side pane's Tools › New; one press = one abort), the text keyboard (header › Settings, else the MDI line), the number keypad (a Setup field in the strip); a case no route reaches is reported "not reachable at that zoom" (`unreachable`), never forced — the Abort whole, enabled, at one rect; pictures beside the report. Its own mock on a free port 4590–4598; run under the heavy lock, never in the suite (`~/claude-work/abort/zoom-xvfb.sh <tree> <head>` runs all four, refusing a dirty tree or another head).
- Mutations: `~/claude-work/abort/mutations.py <tree> <out> [--kind py|unit|e2e]` — each must be red at its guard (e2e ones rebuild dist: heavy lock).
- Natives: `scripts/native_run.py --variant abort` (N8: another screen's queued MDI dropped at the Abort's arrival — its superseded reply, the gateway's trace, joint X servo-sampled never moving toward the target; a later MDI runs; N9: an Abort over a pending M6 and over a probe move — no continuation). Owed with the start package: N9 after a confirmed M6/RFL start and during its next step (`seq_id`).

## Live TWP setup

Use **6 Axis TWP XYZABC**, the 45-degree gantry installed by the suite.
The active corpus is `scripts/parity_corpus/twp_gantry.json`: its programs use
G54 `X-100 Y140 Z-725` and tool T1 with a 200 mm Z length. Keep that tool fixture
in the simulator's table. `--prepare-sim` does not rewrite tool geometry or
clear saved work offsets. The old 55-degree corpus and recordings remain
unchanged for offline regression tests; they are not the new live baseline.

Start a single LinuxCNC session using `lcnc_suite_sim_6axis_twp_xyzabc.ini`. Its `DISPLAY`,
`WEBUI_MACHINE_DIR`, remap/subroutine paths, `PATH_APPEND`, `TOPLEVEL` and
TWP helper command must reference the checkout under test. Restart after
changing these paths: editing an INI does not update an already running
gateway. The runner refuses a different running INI, wrong simulator geometry,
an old gateway checkout, or a busy interpreter. It never starts or stops
LinuxCNC itself. Never launch a second LinuxCNC session over an existing one.

The simulator must be ON and homed. Add `--prepare-sim` to the live command to
reset E-stop, enable and home it explicitly. The runner supplies an armed
WebSocket client, heartbeats and simulated tool-change confirmations for the
duration of the run. Its token comes from the INI and is not written to the
report. There is no automatic reconnect or safety-trip acknowledgement.
At completion it aborts any remaining test motion and disarms its client.
These tests exercise motion, homing, offsets and abort paths; use a dedicated
simulator setup, not a workpiece setup you need to retain.

Tests execute sequentially and stop at the first failed gate. Skips inside
the existing button matrix remain visible in the gate log and report. Actual
M600 tool measurement stays manual, and the standard fixture cannot exercise
the three above-Z-zero moves; a passed gate does not certify those rows.
For a focused rerun, repeat `--gate NAME` with names such as `live-parity` or
`twp_touchoff_check`. These reports say `scope: partial` and list omitted gates;
they are not a substitute for the full acceptance record.

## The tilted plane's commands (guided setup)

The `test_recovery_*` cases in `test_local_gateway.py` cover the recovery
status for a second page/reload, reader restart, Link replacement, a 1 mm
jog, changed/unread G54, reset, and the common status/write judgment. A test
makes any new file, settings, tool-table, controller-poll or reader-RPC read
from this status path fail. Another prevents the first plane-changing write
before the command's fresh G54 save was read. This is an offline dispatcher
proof; it does not operate a native controller.

Without a machine: `test_plane_setup.py`, `test_plane_head.py`, `test_plane_gateway.py`, `test_plane_points.py`, `test_face_gateway.py`, `test_plane_results.py`, `test_local_gateway.py`, and `test_sim_twp_contact.py`, which compares the contact body's C arithmetic with a second one in Python (`scripts/test_support/twp_contact_oracle.py`).

R911's seven counterexamples are permanent `test_r911_*` cases in the three gateway modules. Further cases block a stroke until the actual Abort releases it (both measurement kinds, pending write without serial, idle proof, repeated cancellation, Link replacement), change the frame and all six commanded joints at the last writer, invalidate G54 at the end, and retire a real partial commit's restore token on reset. `test_plane_results.py` holds the interpreter start guards before every motion; `test_long_stroke_call_preserves_arguments_inside_mdi_limit` checks 22 arguments, large signed coordinates and the exact file tolerance within 254 bytes. Run the gateway modules again with `TWP_FINE_FIXTURE=1`.

The face/local native drivers add `FACE_BASIS_LOSS` / `LOCAL_BASIS_LOSS`: after physical motion starts, change the unconnected `xyzacb_trsrn_kins.y-rot-axis` by 1 mm at A=0 in the disposable copy. No operator Abort ends the positive proof. They record time to IDLE/inpos plus 50 ms of quiet actual joints, and demand less than 1 s; a 2 s miss fails and invokes explicit test cleanup. The pin is restored only at standstill. `FACE_START_CHANGED` / `LOCAL_START_CHANGED` directly call the routine with an incorrect transverse start and an otherwise safe upward target: an error and zero physical movement are required. This checks the interpreter boundary; the between-admission-and-write race itself is covered by the dispatcher tests, without native gateway hooks. These new native cases require operator execution; preparing or compiling a driver is not a native pass.

Repeat the three gateway modules with `TWP_FINE_FIXTURE=1`: live G54/G59 retain more than six fractional places, the parameter-file fixture saves only six. The same matrix covers define/orient, Face/Local, commit/restore and their failures. The added contracts cover two armed clients sharing one measurement claim, reset refusal during measurement, stroke/command ownership of delayed Abort, feedback failure after a confirmed end, Link replacement, unknown plane after an unconfirmed change, and preservation of measurements on a prewrite commit refusal. `test_plane_results.py` also holds the shared tolerance's passage to the local routine.

On the simulated six-axis LinuxCNC, against a slanted body with two holes that a realtime component (`sim_twp_contact.comp`) puts under the probe: `scripts/twp_setup_native.py` (define, replace, orient, abort while turning), `scripts/twp_face_native.py` (three points and the plane from them with the table at 0 and at 17 degrees, no contact, wrong tool, an abort in each of the four strokes), `scripts/twp_local_native.py` (runs the face cases first, then Z, four corners, two holes, the results taken over, two aborts). They need the native stage's restore unit and give the LAN sim back.

Each driver uses the same fixed, unrounded G54 input `(-100.12345678, 140.23456789, -725.0123456)` in that disposable copy (Local runs Face first). Checks compare the six-place file to this input within half a file quantum plus arithmetic allowance; with G54 selected they also compare live STAT tightly to the original input. The geometry oracle uses the original full-precision datum, never the rounded file as its expected origin.

## No stop waits for a file (3b-3)

`lcnc-gateway/test_no_stop_waits.py` runs each way that has file work — an MDI
line with and without values, a start, a run from line, a load, a macro, a
probing cycle, a calibration and its result, a tool edit, G30, a table load —
once to count its doors, then once per door with another page's Abort coming in
right there: nothing goes out afterwards that had not before, and the reply says
the stop's reason. The edit is told apart by its file: held back up to the new
table, whole from there on. A source guard names every thread of the gateway
that opens no door with who waits for it; a run with the parameter file's, the
sources' and the calibration's locks held shows that no stop asks for one.
`test_command_lock.py` holds the lock's own rules. A class with
`COLD_FACTS = True` starts without the installation's facts in memory
(`conftest.py` gives every other test a Link whose facts were read).

## Evidence and scope

Each invocation creates a new `runlogs/test-suite/<timestamp>-<mode>/` directory
(or a new `--out-dir`). `report.json` records the commit, tracked changes,
hashes of modified/untracked files, runner hash, INI hash, commands, exit codes,
timings and log locations. A live run copies its corpus programs into that
directory and saves fresh payload,
truth and replay files under `parity/`. Existing output directories are refused.
Reports are local artifacts; retain or attach them when accepting a change.

The committed reference corpus in `scripts/parity_corpus/runs/` is never
overwritten by this runner. Its 11 recorded runs drive
`lcnc-webui/src/viewer/simReplay.corpus.test.ts`, which replays the actual client
code against recorded controller trajectories in CI. That covers the client
chain; fresh live parity additionally exercises parser output, the running
gateway's cache freshness and new controller trajectories. Plane invariants
independently compare the observed plane with programmed intent.

Thresholds are in `scripts/parity_corpus/twp_gantry.json`. In particular, the
G68.3 path comparison retains its existing 1.5 tolerance for the known initial
rotary-seed excursion; other path cases use 0.5. Passing that gate does not
close the existing seed-freshness follow-up. The gantry uses separate preview goldens because its geometry, datum and tool
length differ. Historical recordings and goldens remain unchanged.

Do not regenerate preview goldens merely to turn a failed comparison green.
The live runner only checks them. Performance measurements (`perf_matrix.py` — it reads the trace with its
rotated backups, `trace.ndjson.1` … `.5`, so a rotation during a run keeps the window's marks; package 4 —
and browser worker/camera latency), operator walkthroughs, real hardware and
actual touchscreen acceptance remain separate gates with their own evidence.

A fanout run that should load each browser with a heavy model starts the sim on
`scripts/test_fixtures/machine-3axis-heavy/` (absolute `WEBUI_MACHINE_DIR`, README
there): every browser downloads its 56 MB X body. A browser builds the collision
model from its 1.1 M triangles only with its simulation on (Settings › Devices,
saved device) and a program with motion loaded, not started; each build is a
`browser.collision.model_built` line in the trace, grouped by `page` (`model_reused`:
none built; a cold cache: clear `lcnc-geometry`, not all site data — that drops the
device token).
Reload every page after switching models; the heavy X body has its own file name
so the STL cache cannot hand one model's body to the other (Codex R672). The
shipped default has the light X body since 2026-12-14.
`perf_matrix.py`'s `fanout` scenario loads no model; its eight viewers only
receive status.

## Current example acceptance

The three installed profiles are listed in
[`examples/sim_config/profiles.json`](../examples/sim_config/profiles.json).
The 2026-09-19 gantry run passed all nine live gates, including 11 trajectory
comparisons and 10 independent plane checks. Its report is
`runlogs/example-migration-20260919/acceptance/live-gantry/report.json`.
Three-axis homing/motion and the complete new five-axis identity/TCP demo
also passed; offsets and tool tables were restored and all sessions stopped.
See the 2026-09-19 entry in [decisions.md](decisions.md) for evidence paths
and remaining limitations. The new five-axis example currently supports TCP,
not TWP; the live TWP gates target the six-axis gantry.
