# The trace, the trip bundle and the browser's measuring instrument

Package P3 of the machine-day plan (2026-11-21; plan and reviews in
`docs/reviews/maschinentag.review.md`, Codex R425 MT425-02..04, R426). The
short form is in CLAUDE.md "Log Locations"; the decision in
`docs/decisions.md` (2026-11-21, P3).

## Why

On the machine day the trace lay in three files: from about 12:21 the
gateway wrote `trace.ndjson.1`, hal_reader `trace.ndjson.2`, the watchdog, the
launcher and the parse worker `trace.ndjson` (F23). Every process had its own
`RotatingFileHandler`: the one that crossed 50 MB renamed the chain, the others
kept their descriptor and wrote on into the renamed file — and a later
rotation could delete a file a process still wrote. The module called this
"rare"; it is deterministic at every rollover. The trip bundles stayed empty
(F2): the bundler ran from a fixed `/home/cnc/lcnc-suite` path, read
`trace.ndjson` alone, and its rc 2 was traced as "done". And the browser's
hold refusals ("Page delayed — hold again", F18) were console-only; the new
browser profile sent no `browser.viewer.perf` rows at all (F20).

## One coordinated section per line

`lcnc_trace.CoordinatedFileHandler` (stdlib + `fcntl`: the HAL siblings run
under the system python) replaces the rotating handlers for both logs. Every
line is written in ONE short exclusive section under the log's STABLE lock —
`trace.lock` / `crash.lock`, never rotated, named so that no `trace.ndjson*` /
`crash.log*` glob of any reader matches it:

1. **Identity** — `os.stat(path)` against the descriptor's `(dev, ino)`: a
   rotation by another writer (or a missing file) reopens the path. Nothing
   is ever appended to a renamed generation.
2. **Size** — past `max_bytes` (50 MB trace, 5 MB crash) the chain
   `.N-1 → .N … path → .1` is renamed HERE, under the lock; a gap in the chain
   (a rotator that died between two renames) is skipped. A failed rotation is
   reported (`rotate_failed`) and the line goes into the file it has.
3. **The open end** — checked BEFORE the size step, in the file that holds
   it, so a rotation never carries an open end into a generation (Codex R428
   MT-I13) — a last byte that is no newline is a FRAGMENT some writer
   left (a partial write under `EFBIG` / `ENOSPC`, a process killed mid-line):
   it is ended with a newline first, so the damage stays ONE damaged line and
   this record stays readable (Codex R426's cross-process case: A writes 64
   bytes and dies at its file-size limit, B's next record would otherwise be
   glued to the fragment and lost with it). The look at the last byte is
   skipped when the file still ends where this handler's last complete line
   ended (`_end`).
4. **The report** — a pending loss report (below) goes in first.
5. **The line** — written whole with `os.write` in a loop. A partial write
   ends its own fragment (best effort — else the next section does).

**The lock budget**: `LOCK_EX | LOCK_NB`, retried every 1 ms for at most
`_LOCK_BUDGET_S` (20 ms). It bounds the WAIT for the lock, not the file I/O;
no hard heartbeat promise follows from it. Without the lock nothing is
written unlocked: the record is DROPPED and COUNTED per process and log
(`why`: `lock_busy`, `lock_open:<errno>`, the write's errno …), said once per
reason on the console (ConsoleGuard), and the next section that gets through
writes `trace.write_lost {log, count, since_ns, why}` — settling exactly
the counts that report carried: a loss counted while it is written (the
reentrant path) stays pending for the next one (Codex R428 MT-I12) — (crash log:
`crash.write_lost`, level error — a lost crash record is a finding for
`native_run`) directly, never through `emit()`: a failing report cannot
recurse. A report that fails keeps its counts (the line it preceded is
counted too). Nothing is printed inside the section — a new reason's
console note is said after the unlock — and a record that reaches the
handler again while its own section runs (a console failure traced through
`emit()`) is counted as `reentrant`, never written and never unlocks: the
lock belongs to the open file description, a nested unlock would release
the outer section. A fragment closed without an own loss is
`trace.fragment_closed`. `close()` (logging's shutdown) tries the pending
report once more; a process that ends first cannot report its loss — the
named limit.

A forked child (none today) closes its inherited descriptors unlocked and
opens its own: an unlock through a shared open file description would release
the parent's lock. `doRollover()` keeps the stdlib's name (tests and tools
rotate through it) and rotates inside a coordinated section.

### The launcher

The launcher's one trace line (`_preflight_trace`; `proc.status` is the stall
observer's since M9) takes the same section through `_trace_append` (the block between `# >>>
trace-append` and `# <<< trace-append`, which `test_trace_rotation.py`
extracts): `flock -w 0.02` on `trace.lock`, the open end (`tail -c1`), a
pending report, the line. The launcher never rotates — a Python writer does,
under the same lock; the file may run a few launcher lines past its size until
then. The loss counter lives in the LONG-LIVED caller's shell (the main shell),
never only in the short `( flock …; printf … )` section; the section's exit
code says what happened (20 lock open, 21 lock busy, 22 the fragment not
ended, 23 the report, 24 the line, 30 written after ending a fragment, 153
SIGXFSZ — `EFBIG`, the report's fate unknown: counted again). The first loss
of each reason is a line in `launcher.log`; without `flock(1)` every line is
`no_flock`.

## The trip bundle

`_snapshot_trip` runs `scripts/trace-bundle.py` from beside the gateway's own
module (`_TRACE_BUNDLER`, `sys.executable`) with `--log-dir` = the directory
the gateway writes; rc ≠ 0 is `safety.trip_snapshot_failed {rc, stderr_tail}`.

The bundler reads each log as ONE SNAPSHOT: under the writers' lock it opens
every generation (`<log>` and `<log>.<n>` only — no lock file) and records
`(dev, ino, size)`, releases the lock, then reads only those descriptors up to
those sizes. A slow reader holds up no writer, and a rotation after the
snapshot renames files the snapshot already holds — reading by name one after
another could read a file twice (A, A, B) or miss one. A lock it cannot get in
2 s is named in the bundle (`lock: "not_acquired: …"`), never silent.

For a trip it first waits until the wall clock passes trip + 1 s + 0.2 s —
at most `TAIL_WAIT_MAX_S` (1.2 s) on the MONOTONIC clock, so a trip stamped
ahead of a stepped wall clock never stretches the wait (it runs in the
bundler's own process, outside every command and heartbeat path).

Of the trace it holds on to the trip's window and each process's `boot` only
(`trip_keeps`); every other record is counted and let go, one file at a time. A
whole rotation (6 × 50 MB) held in memory took 2.3 GB and 7.6 s on the VM, now
0.25 GB and 3.2 s; on the mill it had run past the gateway's 10 s, and the
trip's bundle was lost (2027-01-02). The limit is `_TRACE_BUNDLE_MAX_S`, 60 s.

The bundle (`trips/<trip_ts_ns>/`): `trace-merged.ndjson` / `.log` (the
window, wall-time order — display order, not causality), `crash-snapshot.log`
(crash.log's generations from its OWN snapshot under `crash.lock` — a
generation that ends open keeps its boundary (a newline after it) and is
named in `open_ends`, damaged lines per source in `damaged`, Codex R428
MT-I13 — never
merged into the timeline: the trace already carries every `crash.*` event, so
nothing is counted twice and nothing deduplicated by content) and
`bundle.json`: the requested window, `capture_bound_ns`, the sources (name,
dev, ino, size, records, damaged, `cut_last_line`), the generation gaps, the
damaged lines, `truncated_before` (the window starts before the oldest record
kept — a RETENTION bound, no proof of lost events) and `tail_missing` (the
capture came before the window's end).

## The stall observer (M9 part 1, plan v7, Codex R712–R717, R773–R777)

**Why.** "Nothing works any more" on the machine left nothing behind: the
gateway's own lines stop with the gateway, and the binding's calls hold the GIL
for as long as they wait. So the watcher is a process of its own, and what the
gateway knows leaves it without a Python thread.

**The gateway's notes** (`native/stallnote.c`, `stallnote.py`). Two producers,
each with its own ring of 256 × 64 bytes: the event loop at every heartbeat tick
(beating / wanted silent, the linuxcncsvr it is bound to) and the ONE command
thread around the ONE place a command goes to LinuxCNC (`_cmd_blocking`): begin
(the method's name, never the text; `state` with which one it sets), end (returned / not sent / raised, the
duration). A note makes no system call, no allocation, no page fault (rings
mlocked, `MADV_DONTFORK`; the clock through the vDSO) and never waits: a full
ring loses the record and counts it. The first thread that notes owns its ring;
another one's note is refused and counted (`stall.foreign_note`). A native
thread that never takes the GIL carries the rings into the named pipe every 5 ms
(at most 64 records a write = `PIPE_BUF`) and every 50 ms a STAND: what each
producer did last, kept beside the ring under a sequence lock — an open begin is
known even when its record was lost and while the binding holds the GIL. A due
stand goes before any further record. Every snapshot access is `seq_cst`: with
`relaxed` fields the check mixes generations on aarch64 (2.9 million of 1.0
billion, measured 2026-12-23), as built none of 432 million.

**The observer** (`stall_observer.py`, what it concludes in `stall_logic.py`:
no clock, no /proc). Started by the launcher, it ends with it and with the
gateway. Every 50 ms: `milltask`'s context switches (none for 0.5 s = it
stands), the last beat (0.3 s), the open command. Its lines: `stall.begin` /
`stall.cause_added` / `stall.end` (one incident at a time, over when every
source that can be judged ran for 1 s; nothing left to judge is `unresolved`,
never "recovered"; its `causes` is a LIST, one entry per standstill —
`{source, ident, ended, ms}`, the first 16, the rest counted in `causes_more`. A
standstill is over once its source was seen running for a whole second, `ms` up
to its return (a shorter run belongs to the standstill); that entry stays as it is, and a
source that stops again in the same incident gets another. A `milltask` that
ended while it stood stays beside its successor. `ms` is given only when every
movement up to there was known within 150 ms: `null` when the source was out of
sight in between, when the observer slept at its return or before that second
was over, or when a movement was read late from the pipe; the begin says
`last_move_wall_ns: null` when `milltask` last moved while the observer slept or
before it was first seen — `stood_ms` is then the least), `write.slow` (every write over 40 ms), `write.unseen`,
`stall.notes_lost`, `stall.observer_gap` (it slept itself: proves nothing,
triggers nothing; what stood goes on standing until it is seen to move). It can
lose the processor inside a look as well as between two (R776), so a look reads
everything first, asks what time it is THEN, and judges last: a movement counts
as of the end of the reading, a standstill and the confirming second only up to
its start, and more than 150 ms from one reading's end to the next one's is the
gap, before anything is concluded. Both clocks are read as one pair, so a wall
time in a record never holds a pause. "Off" (wanted silent) holds while it was
said within 300 ms, an older word is `unknown`. `milltask` is the one process of that name whose argument
after `-ini` is exactly this INI path, compared as bytes. A
stand older than 150 ms says nothing about now: the command thread is then
unknown (`open: null`), never "nothing open"; `last` beside it is the last
command known, so read `open` first. The record of an incident is
written with its first sample — what follows may never come. Every time in it
is that of its own reading (R777): an event's `wall_ns` (in the trace too,
beside the time the line was written) is until when its
statement holds, `write_wall_ns` the end of the reading, which the command's
state and ages (`write`) count from — up to 150 ms later; a sample's `wall_ns`
is taken after the process search, `write` counts from it, and reading the
threads took `took_ms` from there. `lead` counts from the begin, so the look
that began it stands at a few ms above 0.

**What went missing is counted, never estimated** (Codex R773). An end the
gateway produced is seen, or refused by the full ring, or lost in the pipe. The
producer asks ONCE for room, before its snapshot, so the snapshot itself says
whether the last end is in the ring and how many the ring refused; the sender
counts the ends it took. Between two stands: unseen = ends taken − end records
seen + ends refused. `complete` is that being 0, `null` = not known (the first
stand, a writer part that was not cleared up, another thread that wrote too). A slow end that only a stand
names is a line at once when the ring refused it; one still in the ring waits
for its record until the sender has passed it. A begin and an end belong
together by the call number alone; an end whose begin was lost has `op: null`.
A slow end that was lost and is not the last one of a stand has no line of its
own, only its place in `unseen`: "every write over 40 ms" holds where
`complete` is true.

**The build.** The launcher compiles the library when its source changed (the
name carries the source's hash; a pull and a restart are enough). Without a
compiler or a pipe everything runs, the notes are "not available": a line in
`gateway.log`, `stall.notes` at level warn. The launcher hands over an EMPTY
`LCNC_STALL_PIPE` when it could not make the pipe (`unavailable`); no variable
at all is a gateway without a launcher (`off`). It removes only the pipe it
made itself, never one named by its environment.

**Limits.** An open command is the SEND alone: the wait for its completion
(`wait_complete`, in slices of 50 ms) comes after the end note. A record names
the library's own call number, not LinuxCNC's serial. The claim "no system call, no page fault" is for the C path once it
ran, not for the Python call site. No screen = the heartbeat is wanted silent:
then only `milltask` is watched. After a jam of the pipe (about 6 s of stands)
the oldest notes come first and the newest are counted as lost.

## The browser's measuring instrument (P2's)

- **`browser.stall`** (`stallWindow.ts`, fed and flushed by `viewerPerf.ts`):
  gaps in the TIMER OBSERVATION past `HOLD_STALL_MS` (150 ms) — the quantity
  and the limit the hold guard decides on. The observations are viewerPerf's
  main-thread probe (an 8 ms timer chain — one chain for both, no second timer
  on the weak panel PC; the hold's own chain is 20 ms: another phase, so this
  histogram is never the evidence of one refusal). Per row: `observed`, `n`,
  `max_ms`, `h` (150–250, 250–500, 500–1000, > 1000), `hidden_ms` and
  `anchor_resets` (a hidden page's clamped timers are no stall: hiding stops
  the count, showing re-anchors), `limit_ms`. Long tasks are a separate
  quantity: `lt_n` / `lt_max_ms` only where the Long Tasks API exists (absent
  in Firefox — never a 0), and each task past 500 ms its own
  `browser.longtask` record as before (the observer moved here from
  `ws/telemetry.ts`). A row per 3 s window with a stall, else one per 30 s, on
  EVERY page — viewer or not — chained by `seq` and its window edges, so a
  missing row is a gap, never "no stall".
- **`browser.hold.refused {type, why, held_ms, gap_ms?}`** (MachineBtn): every
  refused hold. `HoldCallbacks.ended` carries the deciding gap for `stalled`
  only (`holdGesture.ts`); every other end has no `gap_ms` (never derived
  from `held_ms`). One end per gesture: a release or cancel after it reports
  nothing.
- **`browser.hold.fill {type, end, fit, reused, first_ms, rate, frames, max_gap_ms, t}`**
  (`holdFill.ts`, F13 2026-12-12): every hold whose button has a fill
  animation, once at its end, after the action — `end` the gesture's end
  (`fire`: the hold's time ran out — the action follows unless the gate
  closed meanwhile; else the refusal's `why`); `fit` what the fit did: `rate` (set),
  `full` (no time left: shown full), `unread` (the start or the duration not
  readable at `ready`), `none` (the hold ended before the fill's start was
  known); `reused` true when a press found an earlier hold's fill and its renewal gave no new animation (the class renamed in `Btn.vue`?) — with `fit: rate` or `full` the old one ran on from the old start, with `unread` there was none (`false` otherwise); `first_ms` the fill's start after the press as the browser set it
  (its first frame; `null` unless fitted); `rate` the speed that makes it full
  at the fire (only with `fit: rate`); `frames` / `max_gap_ms` the page's
  requestAnimationFrame callbacks during the hold and their longest interval,
  the press to the first and the last to the end included — main-thread
  frames: a raster or compositor delay need not show there, `first_ms` does.
  `first_ms` and `rate` are the animation's start and speed on its timeline —
  what the display showed of it is seen at the machine, not in this row.
- **`browser.telemetry.dropped {events, batches, why, since_ms}`**
  (`ws/telemetry.ts`): the transport stays best effort, but a loss is
  counted — a queue overflow, a refused POST (network, the keepalive quota),
  a non-2xx answer, the gateway's `ok: false` or rejected lines, a refused
  beacon — and reported in front of the next batch. A report IN FLIGHT is
  taken out of the pending count (the next batch never says it again) and
  comes back only when its own batch is lost (non-2xx, a refusal, a network
  error), with that batch's events added: a loss is said once. A record is
  there exactly once only when its batch was delivered.

- **The guided acceptance's passive rows** (plans guided v1–v4, Codex
  R562–R565; the full entry in `docs/decisions.md`, 2026-12-01): always on,
  the same in a baseline and a check, nothing computes or waits on them and
  no stop passes through them. Stamped on the perf rows' clock
  (`performance.timeOrigin + performance.now()`, never `Date.now`):
  `browser.mark` (`guidedMarks.ts` — `camera` per held gesture from REAL
  `change` events inside it, coalesced per frame, its gaps over 100 ms with
  their edges; `camera_start`; `dialog` open/closed from the modal registry;
  `sim` as adopted; `env` once), `browser.action` (`actionTelemetry.ts` —
  Start / Pause / Resume / Abort: the press of the CONTROL that dispatched it
  (MachineBtn's `dispatchFromControl` — never one guessed by time), its
  release, fire, the page's RECEIPT of the worker's `sent`, the reply, the
  first adopted status after the fire of the same connection and run that
  shows the effect and the next one, with their publication `gen`/`t_pub` and
  the publication received before each — the recording's lower bound), `browser.collision.progress`
  (`viewer/collisionProgress.ts` — each worker instance's OWN words, every
  word once with its counter, source time and receipt; the expected shard
  set) and `browser.collision.clock` (one exchange per instance every 5 s:
  θ = worker − page ∈ [w − p1, w − p0]). Marks and action rows share ONE
  sequence number, carried in every perf row (`marks`) with `build`,
  `device`, `conn`, `clk_gen` and `viewport`; `hold.refused` and
  `tab.visibility` carry the page-clock stamp `t`.

**F20 is a diagnosis, not a proven cause.** The three layers are separated:
capture (the probe and the observers run on every page), the window close
(`flushViewerPerf` still skips windows without status, render, input or span —
the timer windows now ride `browser.stall` instead) and the transport (now
counted). Which one lost the new profile's rows shows at the next machine
visit.

## The watchdog's receipt gap (Codex R567 Q567-C1)

`wd.tick_summary` (hal_watchdog, every 10 turns of its select loop: 0.3–1 s) carries the heartbeat
receipt gap beside its existing fields: `seq`, `boot`, the window `t0_ns` /
`t1_ns` on CLOCK_MONOTONIC, `true_n`, `gap_max_ms` (the longest True-to-True
gap that ended in the window, rounded up), `last_true_ns`, `open_gap_ms` and,
after a failure, `gap_err`. A missing `seq` — a record this file lost
(`trace.write_lost`) included — or a new `boot` gives no bound. The fields and
the evaluator's rule: docs/architecture/safety-and-permissions.md "The
watchdog's receipt-gap telemetry".

## Tests

The stall observer: `test_stallnote.py` (the C core's own checks —
`native/stallnote_check.c` plain, under ThreadSanitizer and AddressSanitizer;
a million notes under a seccomp filter that kills on any system call, with its
counter-check), `test_stall_logic.py`, `test_stall_truth.py` (random runs through a
real pipe, what `stall.end` says against what happened; `STALL_TRUTH_RUNS=6000`
for a long one by hand), `test_stall_observer.py` (real
processes: a stand-in `milltask`, a gateway that only notes).


- `lcnc-gateway/test_trace_rotation.py` — real processes: two writers across
  ~25 rotations (every record exactly once), a foreign rotation followed at
  the next line, a held lock (dropped, counted, reported), a rotator killed
  holding the lock, a half-done chain, an injected `ENOSPC` mid-line, a failed
  report, `close()`, the crash log's error-level report, Codex's cross-process
  fragment (a writer dead at its `RLIMIT_FSIZE`), the same writer resuming
  after `EFBIG`, and the launcher block (its sites, a held lock, a fragment,
  SIGXFSZ, the loop's own count). `--red <dir>` runs the two-writer and the
  fragment scenario against another `lcnc_trace.py` (the pre-P3 one: records
  missing, B's first record swallowed).
- `lcnc-gateway/test_trace_bundle.py` — a rotation during the read, the lock
  held only while opening, a busy lock named, damage / gaps / lock files, the
  bounded tail wait, the window across a rotation, a capture before the tail,
  crash.log in both channels, rc 2, and the gateway's call.
- `src/stallWindow.test.ts`, `src/holdGesture.test.ts` ("the refusal's
  evidence"), `src/ws/telemetry.test.ts` ("the transport's losses") — the
  definitions; `e2e/telemetry-metrics.spec.ts` — the real page: a block
  becomes a stall row, the two hold refusals, a lost batch reported.
