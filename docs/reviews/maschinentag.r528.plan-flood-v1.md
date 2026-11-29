# F-FLOOD: an operator-message burst freezes the gateway and latches E-Stop. Fix plan v1

A package of its own, ahead of soft-limit and camera, because it is a deployed safety-relevant stop. Plan round for Codex; nothing is built yet.

## 1. What is measured

- **Deployed.** The scripts and the product at development `dbd14cab` (a worktree at that head) ran on the 3-axis profile. One MDI `o<nr_flood_N> call` emits N `(DEBUG,…)` lines, with no queue buster.
- **Results**, from runs `~/claude-work/fg5x/nr-natives/runs/20261129T1526..T1530-flood-<N>-dbd14cab`; the restore was complete every time:

  | N | MDI send took | Messages delivered | Outcome |
  |---|---|---|---|
  | 150 | 5.006 s | 25 | `safety.tripped` (E-Stop latched) |
  | 60 | 5.006 s | 25 | `safety.tripped` |
  | 30 | 5.009 s | 25 | `safety.tripped` |
  | 15 | 0.021 s | 15 | no trip |

  - In every tripped run the gateway's loop lag (`lag.window`) was about 5000 ms and the watchdog's heartbeat edge fell.
  - The joint head (2b1f61c6, 5-axis, 150 lines) behaved the same way.
  - The error channel holds about 25 operator messages, so the threshold is about 25.
  - The bisection between 16 and 29 was not run.
- **The chain, from source** (2.9.4 `emcmodule.cc` from the v2.9.4 tag; the machine runs `linuxcnc-uspace 1:2.9.4-2+deb13u1`):
  1. Our write is `getattr(conn.cmd, command.name)(*args)` in `_cmd_blocking`'s worker thread: gateway.py:5375 at dbd14cab, :5848 at the joint head.
  2. `mdi()` (`emcmodule.cc:980–993`) calls `emcSendCommand` (`:233–248`). That loops up to `EMC_COMMAND_TIMEOUT` = 5.0 s (`:209`) until `echo_serial_number ≥ serial`, with `esleep(0.01)` between checks.
  3. It never releases the GIL. The file's only `Py_BEGIN_ALLOW_THREADS` is in the logger (`:2125`).
  4. Task, executing that command, issues the burst. Once the channel is full it waits in `emcErrorBufferOKtoWrite` (`emctaskmain.cc:170–195`, up to `DEFAULT_EMC_UI_TIMEOUT`). The status that carries the echo is written only at the end of task's cycle.
  5. The only drainer is our poller (`status_runtime.read_errors`), a Python thread. It cannot run while the GIL is held.
  6. Both sides wait about 5 s. The asyncio loop stops, so `_heartbeat_loop` stops too (gateway.py:1095, an asyncio task). The HAL watchdog's 0.5 s oneshot drops, and the servo-thread latch trips.
- `wait_complete` (`emcWaitCommandComplete`, `:211–230`) also keeps the GIL. Our 50 ms slices (`_CMD_WAIT_SLICE`) bound it, so it is not this stall.

## 2. Exposure: who can trigger it

The trigger is any NML command send while task issues more than about 25 operator messages before it writes the status that echoes that send. Every gateway write goes through `_cmd_blocking`, so every command is exposed: MDI, auto run/step/resume, mode, abort, the stops.

1. **An MDI that calls a routine** with more than about 25 `MSG`/`DEBUG`/`ABORT` lines before its first queue buster: the operator's MDI line, a macro (`run_macro`), any `o<…> call`.
   - Queue busters in 2.9.4 (`interp_execute.cc:319–326`): G38.2–G38.5 (`probe_flag`, `interp_convert.cc:3905`), M66 (`input_flag`, `:3331` / `:3342`), M6 (`:5615`), M61 (`:3398`), G10 L0 (`:3706`).
2. **A program start (Cycle Start, run from line, step)** whose read-ahead issues more than about 25 messages before its first buster. MSG/DEBUG are queued as `EMC_OPERATOR_DISPLAY` in `interp_list` and issued by task in the same cycle. Owed native case: a program with 30 `(MSG,…)` lines before its first motion.
3. **Any send while a running program's burst keeps the channel full.** The abort send is included: a stop can be held 5 s and then latch the E-Stop. During a run the poller normally drains 50 messages per 33 ms. The window opens when a burst coincides with a gateway send. Owed native case: a program with a 300-line DEBUG loop, plus a feed-override send and an abort during it.
4. **The suite's own senders.** There are 23 MDI call sites in gateway.py; the ones that run routines:
   - `_rfl_mdi_step` :8725, `_feature_job` :9664, `_calibration_job` :10086, `mdi` / `run_macro` :10548–10725;
   - the toolsetter M600, the probe `o<probe_*> call`s, `surface_scan`, `go_to_*`, `set_g30_position`;
   - the TWP remaps :12063–12174.
   - Plain-word sites are not exposed: `G10 L2/L20`, `T… M6`, `G43`, the `#…=` writes, and the F-G5X read lines (one message each, at most 11 lines).

**The bundled routines, measured statically** (`~/claude-work/flood/msgs_before_buster.py`, conservative: worst `if` branch, loops multiplied, `call`s and the M600/M601 remaps followed):

| Routine | Messages before its first buster |
|---|---|
| `reset_all_data` (probe_basic's own UI; the suite never calls it) | 12 |
| `x_data_reset`, `y_data_reset` | 4 |
| `surface_scan` (the DEBUG grid line; an error path MSG + ABORT), `set_g30_position` | 3 |
| `tool_touch_off`, `m600`, `m601`, the probe routines, TWP `428`–`430` | ≤ 2 |
| `go_to_zero`, `go_to_home`, `go_to_g30`, `on_abort` | 0 |

- No loop in any bundled routine emits before a buster; `surface_scan`'s loops probe first.
- So the shipped routines stay well under 25. The exposure is the operator's own macros, programs and MDI lines, and item 3.
- The coordinator's "12 message lines in surface_scan": they exist, but 10 of them are error-path MSG + ABORT pairs, each ending the routine. On any one path at most 3 messages come before a buster.

## 3. The heartbeat

- It is not independent of the GIL: `_heartbeat_loop` is an asyncio task in the gateway process.
- That is by design: the heartbeat attests that the gateway is alive, and a gateway frozen for 5 s is not.
- So the fix removes the freeze. It does not decouple the heartbeat, and a decoupled heartbeat would hide a real freeze.

## 4. Options

### (a) A sibling process owns the only error-channel reader (recommended)

`err_reader.py`, built on the `hal_reader` / `hal_watchdog` pattern.

- **What it does**
  - It owns the ONLY `linuxcnc.error_channel()` and polls it continuously: its own loop at about 100 Hz, emptying the channel on each pass.
  - It stamps each message `(seq, kind, text, t_mono)` and pushes it over a Unix socket.
  - It buffers in its own memory when the gateway does not read: capped, for example 100 000 messages; past the cap it drops and reports "N messages lost", never silently.
  - It is session-bound like the others: bound to one LinuxCNC instance, admitted by a `hello` naming it, `SO_PEERCRED`, fail closed, and ending when the instance ends.
- **Why it removes the deadlock by construction**
  - The sibling has its own interpreter and GIL. While the gateway's worker spins in `emcSendCommand`, the sibling keeps making room, so task issues its messages, writes its status, and the echo arrives.
  - The gateway's own socket buffer fills meanwhile; the sibling holds the rest.
  - The second-reader rule ("a second reader steals messages", v3 §1.3 T-b) is kept: there is exactly one reader, and it is the sibling.
- **Gateway changes**
  1. `status_runtime.read_errors` reads the socket instead of `err.poll()`.
  2. Every consumer keeps its contract: the message center, the F-G5X `Collector` (in seq order), the start / calibration / run-end drains.
  3. The drain's EMPTY proof (P5, `_coord_drain`, `read_errors(drain=True)`) becomes the sibling's statement: "the channel was empty at my poll at t ≥ T, and every message up to seq k has been sent".
  4. That statement needs a request/reply RPC, like `hal_reader`'s `set_p`, with a bounded wait. No proof means the drain is not proven, as today.
  5. A gap in seq is named, never filled.
  6. `safety_chain_incomplete`-style completeness: a dead or absent sibling raises a danger-tier banner.
- **Decision for Codex (Q-F1): what happens when the sibling is dead.**
  - Fallback: the gateway reads NML itself again. This is safe only once the sibling's pid is proven gone, and the banner names it.
  - Or refuse: every NML send is refused until the sibling is back, except the stops. But the stops are exactly the sends that can deadlock.
  - Proposal: the fallback, with the banner. It is the current behaviour, made visible.
- **Cost**
  - One new process: launcher, PDEATHSIG, session bind, crash hooks, trace, restart.
  - A socket protocol, plus one RPC for the drain proof.
  - The drain semantics of P5 and F-G5X rewritten on top of it.
  - The e2e mock gateway and the backend fakes taught the new source.
  - A perf-matrix run, because the loop path changes.
  - Roughly the size of the `hal_reader` split, issue #9.

### (b) All NML command sends in a sibling process

- The gateway never holds the GIL in a binding call, and its poller keeps draining.
- Cost: the largest. These live in the write thread today, each set by a review round:
  - the admission in the write thread;
  - the F-G5X booking at the begin;
  - serial / echo bookkeeping, claims;
  - `LINK_CHANGED`, `_thread_to_end` through cancels;
  - the write-thread admit of the touch-off.
- Moving the call across a process boundary means re-deriving every one of those guarantees, and adds IPC latency per command.
- Not proposed for this stop.

### (c) Smaller options considered

- **A shorter send timeout.** Not a fix: it only shortens the stall, and a timed-out send is an unknown completion.
- **A larger error buffer** (the NML file's `emcError` size). It raises the threshold, for example from 8 KB to about 64 KB, roughly 200 messages, but does not remove the deadlock. The operator's machine uses whatever NML file its INI names. Defense in depth at most; not a fix.
- **Drain from the write thread around the send.** Impossible: the spin is inside the binding's `mdi()`.
- **A C extension that sends without the spin, or releases the GIL** (cffi/ctypes into libnml, or a patched binding). It removes the deadlock at its root, but it means a binary we build and keep per platform and LinuxCNC version, and our own NML message layout. Not proposed.
- **Refuse sends while messages are pending.** Not decidable: the burst comes from the command being sent.

## 5. Guards (natives under the real lock with the restore proven, plus units)

1. **The baseline reversed:** an MDI flood of 150 must not trip.
   - All 150 delivered, in order (seq contiguous, texts `NRFLOOD 0..149`).
   - The MDI send returns in under 0.5 s.
   - The watchdog's heartbeat edge never falls.
   - Repeat at 30 and 1000.
2. **Flood during a run, plus an abort:** a program with a 300-line DEBUG loop. During it, a feed-override send and an abort; the abort lands in under 0.5 s and nothing trips.
3. **Flood at a program start:** Cycle Start of a program with 150 `(MSG,…)` lines before its first motion. No trip; all delivered.
4. **The F-G5X read during a flood:** the `Collector` gets its replies in order and the drain proves EMPTY. NR13's "packet cap with drain" becomes a passing case.
5. **The sibling killed (SIGKILL):** the banner appears, the named fallback applies (Q-F1), no message is lost silently. A gateway restart re-binds and has no duplicate reader.
6. **Units:** the socket protocol, seq gaps, the cap message, the drain-proof RPC (fresh / stale / absent), the one-reader rule (the gateway never opens `error_channel` while the sibling lives).
7. **perf-matrix:** the loop path changed.

## 6. Order

1. This plan to Codex (plan round).
2. Build behind `round_gate`.
3. The natives above, at the joint head.
4. Merge before the soft-limit and camera packages.
5. The operator's machine gets it with the next update, with his go.
