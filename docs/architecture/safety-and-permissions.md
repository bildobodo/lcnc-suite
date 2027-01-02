# Safety and permission details

> Moved verbatim from `CLAUDE.md` on 2026-10-25 (the guide keeps a short form and points here).
> The entries record each rule with the reason and the review round that set it.

**Session binding (2026-09-13, `session_bind.py`).** A logout once left the previous session's `setsid`'d gateway alive; on the next `linuxcnc` run it re-attached to the NEW session's helpers and fed the watchdog heartbeat with a dead LinuxCNC behind it. Now: a LinuxCNC instance is `(linuxcncsvr pid, /proc start ticks)` (zombies excluded); the gateway binds to it on its first NML connect (`_bound_instance`) and NEVER re-binds — a client-independent `_instance_watch_loop` (1 s; the status poller skips instance checks with zero clients, exactly an orphan's state) detects the instance ending and calls `_request_process_shutdown` (launcher SIGTERM else self-SIGTERM, 5 s `os._exit` deadline). `bind_to_launcher()` arms `PR_SET_PDEATHSIG` against `LCNC_LAUNCHER_PID` so a launcher-managed gateway dies with its launcher on the paths bash cannot trap. Receiver side: the first line on either helper socket must be `{"type":"hello","proto":1,"gateway_pid","instance"}`; `AdmissionGate` checks `SO_PEERCRED` (fail closed), uid, pid, the helper's cache-once `InstanceResolver` identity, and never replaces a connected gateway (kernel EOF is the liveness signal — heartbeats only flow while browsers are connected, so a heartbeat window would let an idle gateway be superseded). Verdict `welcome` / `rejected{reason}`; reasons `no_hello` (pre-binding code), `no_peercred`, `uid_mismatch`, `pid_mismatch`, `bad_hello`, `unbound_gateway`, `no_current_instance`, `instance_ended`, `stale_instance`, `duplicate_gateway`. A rejected connect never touches pins (previously ANY accept forced them LOW — a 30 Hz reconnecting orphan would have tripped the live session); rejection logs are throttled per (reason, pid). Bridge side (`hal_bridge.py`): never dials while unbound, drains the verdict without blocking (zero-timeout `select` — a bare `recv` on the 50 ms-timeout socket costs 50 ms per heartbeat), backs off 5 s after a rejection, classifies a silent helper as legacy (banner), and drains a pending verdict on EPIPE so a rejection racing the helper's close is not lost. `stale_instance` → the gateway shuts down; other reasons ride the safety-chain banner (`helper_status_reason`). Launcher: port pre-flight terminates a stale holder only if its cmdline is our gateway/Vite (loud), aborts on any other holder; `trap _term INT TERM HUP`. `WEBUI_ALLOW_REBIND=1` = legacy reconnect for dev harnesses only (`test_viewer_init.py`). Tests: `test_session_bind.py` (incl. a real PDEATHSIG kill), `test_helpers_admission.py` (both helpers as subprocesses under `fake_hal.py`), `test_session_policy.py`, `test_hal_bridge.py`.

Why this split: the previous in-process approach had `webui-monitor` mirror-pin shadowing for sub-µs reads, but a SIGKILL orphan left stale shadow values readable by `hal.get_value` while the real pin was disconnected — silent-fallback failure mode that masked a safety-trip read. See GitHub issue #9 for full history. Driving rule: [feedback_no_silent_fallbacks.md](.claude/projects/-home-cnc-lcnc-suite/memory/feedback_no_silent_fallbacks.md).

**Touch-off under kinematics modes (2026-08-30):** a touch-off is the gateway
command `touchoff {axes}`, never a client-built `G10 L20` (`useTouchoffMath.ts`
→ `command_policy.touchoff_route`, pure): identity → G54–G58 (rotary letters
G54 only); TCP → G54–G58 with the table at A=0 (`to_storage_frame`'s own
admission rule); Plane (kins 2) → G59 with the plane active, routed to the
remap (`o<twp_touchoff>` → `M535`) which writes the WORKPIECE datum G54
THROUGH the plane (`G59' = G59 + current − v`, `M' = R_tool⁻¹·G59'`, table
frame at the LIVE A, minus the plane's origin vector) and stamps G54's W1
provenance table-frame; the gateway then seeds its G54 row from the
helper's datum pins once `twp-helper-comp.twp-datum-seq` (a datum-WRITE
epoch M535 bumps AFTER publishing; the helper copies it last, the reader
samples it first) has advanced — never a dwell, never the value alone
(`twp.datum_settled`; a same-datum touch-off replies in ~85 ms). G59–G59.3 are the TWP remap's scratch rows — never a
touch-off target, disabled in the WCS selector on TWP configs, rewritten
COMPLETELY (`A0 B0 C0 R0`) by every orient; the orient move is `G53 G0 B C`.
The fixture rides the kins mode (M428/M429 → G54 when leaving a reserved row,
M430 → G59); a reserved fixture active on identity kins at boot is bannered
and healed with one `G54` at `ready` — on a TWP-capable machine only (the
ONE predicate `_twp_capable`, TWP-08a: on a TCP trunnion G59–G59.3 are
ordinary fixtures; the heal decided by "switchable" until package 2b),
decided on ONE read of the kins declaration whose Link is still published
(an unread one, or a read whose Link was lost, decides nothing — retried
every 5 s; a second look would read "unknown" as "not TWP"). The queued
heal reads the TWP capability in three states (`_twp_capability`): unknown
— no Link, an unreadable INI — defers and keeps the job and its banner,
only a READ "no TWP" supersedes it (Codex R361 VM-I10), and its clear is
admitted on the heal's own Link like "healed". The tick decides on the
POLLED Link's snapshot (`_reserved_fixture_heal_tick(st, polled_link)`):
the one-shot and every supersede take effect only while that Link is
published. The viewer draws ONE work-system
marker, the active fixture, where the PART's zero physically is in every
kins mode (`viewer/programZero.ts`: identity = the chain at the fixture's
W1 stamp A, riding the table; TCP = the numbers; Plane = the plane compose
via `viewer/activeFixtureFrame.ts`), never moves `workOrigin` (the toolpath
anchor), and shows no inactive fixture — the survey found no UI that does.
Under identity kins with the table away from the touch-off angle, a muted
`program zero (machine)` ghost marks the room-fixed spot identity kins will
send the tool to, and the chip/HUD says `MACHINE · off datum`
(`fixtureOffDatum`, the Machine-mode mirror of head-stale). The datum lives
in ONE place: G54, table frame; `twp_datum` (the remap's snapshot) feeds
only the plane overlay and the datum-moved chip.

**A fixture's record is unknown until it is proven (3b-2 D, Codex R683
MT683-06, R714 MT714-06, R715, R765, R766).** On a machine with an A axis every
line of the gateway that changes a fixture's X/Y/Z (touch-off, `set_wcs`,
`clear_wcs`) carries "angle unknown" in the SAME block:
`G10 L20 P1 Z5.000000 #5231=1.000000 #5232=-1.000000` (`wcs_unknown_words`:
stamped, kinematics −1). The interpreter takes the block's parameters before
its G10 and saves both together, so no save holds the new offset beside the old
angle. The stamp follows in a block of its own once the G10 answered DONE — never
in the G10's block: a G10 that fails while EXECUTING leaves the parameters set
and the offset old (unknown is the strict side of that, a finished stamp would
be a lie). M535 keeps the same order in the remap (`twp_prov.write_unknown`
before the row, `write_record` after it, the kinematics last).
- What the gateway last heard of a row (`_session.prov`): nothing — unknown; `{}` —
  proven never recorded, the A=0 rule; `WCS_REFUTED` — a stamp the X/Y/Z saved
  beside it refute; or its stamp. It serves the display and
  the decision that has just read it, no later one: a program or a typed line
  writes these rows too, and the gateway does not see it (`M535`, a G10 with a
  record of its own). The START of a write drops it (`_wcs_row_began`); a write
  refused before it began leaves it.
- Every decision reads it ANEW from the interpreter (`_wcs_records_ready` →
  `_wcs_records_read`): → Zero, a partial touch-off or `set_wcs` BEFORE it
  writes (through the plane AFTER it), Capture. A synch that answered DONE and a NEW inode — the file as it
  lies may be from before the last change and agree with itself. The answer
  replaces the entry, a row the file calls unknown loses it
  (`_wcs_records_adopt`), and so does a read that failed or was cancelled; until
  then the page keeps what it showed. Not read: → Zero and Capture refuse with "Work offset
  record not read — try again", never with the advice to clear a good offset.
- The record and its X/Y/Z come from the SAME saved file (`wcs_record_of`), and
  the decision takes what the read handed back (R767 MT-I242): neither STAT nor
  the gateway's copy of the offsets (`_wcs_cache`, behind for a fixture that is
  not active) can lift what the file refutes. → Zero compares the live offset
  besides, at the write.
- → Zero holds the frame and the fixture it was pressed for through the switch,
  the read and the write (`zero_moved`, R767 MT-I241): only that fixture's record
  was read.
- One rule for "the same offset": the remap takes 1e-6 on the interpreter's full
  numbers (`twp_prov.PROV_XYZ_EPS`). The gateway has the stamp from the file, which
  holds six decimals, so for it only numbers the file writes alike count, everywhere
  (`wcs_record_fits`, R767 MT-I244, R769) — the gateway never confirms where the remap
  left the row unknown, in between it says unknown.
  (On an inch machine or under G20 the controller shows an offset converted twice;
  one whose seventh decimal is a five can then read a step apart: unknown again,
  never confirmed wrongly.)
- The display: no synch of its own; before the first read the page says unknown.
  Where the toolsetter's read-back runs (a loaded program that calls its
  routine, not ON in AUTO: `_ts_read_back_due`) it brings the nine records with
  it; else the first → Zero, partial touch-off or Capture does.
- → Zero refuses an unknown row ("Work offset record unknown — Clear it, then
  touch off") and a stamp whose X/Y/Z are not the row's ("Work offset changed
  since its touch-off — touch off again": a program or a probing routine wrote
  the row). G68.2 / G68.3 refuse an unknown row, asked before the X/Y/Z are
  compared.
- A partial touch-off ends recorded only over a row whose record holds at the
  same angle and kinematics, or one never recorded at A=0
  (`wcs_stamp_decision`). The axes it did NOT name must still have the stamp's
  values AFTER the write: somebody may have written one between the read and the
  G10 (R768 MT-I246). Through the plane the remap decides (`record_holds`, on the
  interpreter's own numbers of that moment), and the gateway reads what it decided
  afterwards (`_wcs_record_after_remap`), never concluding it from an earlier read
  (R768 MT-I247); not read: "record not confirmed". A Clear stamps the zeros it
  wrote, not what it reads back. Axis by axis works after a Clear, which every
  later single letter at that angle keeps.
  A rotation or a rotary letter alone leaves X/Y/Z and their record.
- The parameter file must HOLD the six rows of each fixture before any of this
  is written: LinuxCNC saves only rows it finds, and a gap reads 0 after the next
  start — an old angle again (`_ensure_prov_var_rows`). All six missing: never
  recorded, appended as zeros. Some missing: a damaged file — the first command
  that needs it makes the row unknown in the INTERPRETER, then in the file.
  Without the rows no offset goes out. That the rows are there is known per Link
  (`_session.prov_rows_ensured`, R767 MT-I243): another controller read the file anew.
- G68.2 / G68.3 still take A=0 for a refuted stamp and log it (the flow "touch off
  at A0 with a probing routine, then define the plane"); that is not proven, and
  neither → Zero nor a partial touch-off takes it over.
- Status `wcs_prov_open` (nine flags; null: no A axis): unread, unknown, or a
  stamp the row's own X/Y/Z refute (`_wcs_angle_shown`) — never the old angle of
  a row → Zero would refuse. The page has ONE value
  for it, `StampA = "unknown"` (`twpPose.ts`): the chip says
  `MACHINE · datum unknown`, the marker stands at the room point and is called
  "G54 · record unknown", no off-datum or datum-moved claim is made.
- Not covered: another program's G10 to the same X/Y/Z at another angle WITHOUT
  a record of its own (one that writes the record is found); a row
  taken out of the file under a running gateway, and what G68.2 reads of a
  damaged file before the first command healed it; an installed copy of the
  remap from before this: it takes A=0 for most unknown rows and stamps a partial
  plane touch-off as whole — re-sync the config. A G10 that fails while executing makes a still true
  angle unknown.

Record: docs/decisions.md
2026-08-30 and 2026-09-02 (program zero rides the part).

**Motion-button certification**: `scripts/twp_buttons_check.py` drives every
motion button (→ Zero, → Home/G30, Zero All, tool measure/load, probe op, Cycle
Start) through the WebSocket in Machine / TCP / Plane and asserts reply +
machine outcome as one PASS/FAIL/SKIP table — the acceptance gate for any
change touching a motion button, next to the corpus gate. The gateway tracks the
jogs IT started (`_jogs`, jog_book.py): a `jog_stop` for an axis with no active jog is a
traced no-op — it used to force MANUAL, which aborted an MDI issued a beat
earlier (the operator's finger leaving the A jog after pressing → Zero); a
verified switch to MDI/AUTO clears the set (task refuses those while jogging);
every new jog emits `jog.cmd`. `set_mode` raises on refusal AND when task
ignored the switch — the reply says what was asked and what stayed and names
only the states it SEES (a jog the gateway started → "release it", the
machine off, joints unhomed for MDI/AUTO; `gateway_util.mode_switch_ignored_message`,
Codex R62: it said "a jog is still active" for an unhomed machine too); LinuxCNC operator errors
ride the trace as `nml.error`. A retract NEVER lowers Z: the `G53 G0 Z0` in go_to_zero/home/g30
is guarded by `#<_abs_z> LT 0` (the same four offset terms a G53 Z word
subtracts — interp_namedparams NP_ABS_Z / interp_find G_53) and the RFL safe-Z
step skips when already at/above; the matrix certifies the frame premise
(`#<_abs_z>` == machine-frame Z with a TLO active) and both branches from
above/below machine zero (the above rows SKIP with the reason on a Z0-at-top
config).

**Button gates, package A (2026-10-25, review `docs/reviews/button-gates.review.md`, Codex R202–R204).**
An enabled control means the action is admissible in the last CONFIRMED state;
the server re-checks before the effect. Package A closed what made that false:
- *A started jog owns its stop* (BG-06, reproduced by Codex in R202): keyboard,
  pointer and D-pad record at the press what they started (`jogGesture.ts`:
  axes, continuous or a step) and the release sends that gesture's stop. A
  keyboard gesture is keyed by the PHYSICAL key (`code`, R205): a key map
  saved on another client while the key is held, or Shift turning "q" into
  "Q", no longer loses the stop. They
  used to re-read the step selector (a Cont jog whose step became 1 mm mid-hold
  sent no `jog_stop` — the machine kept moving), the D-pad re-read the Z
  modifier (Z jog, modifier let go first → `jog_stop` for Y), and the pad's
  analog channel stopped a D-pad jog it had not started one frame after the
  press. App's focus-loss stop sends every gesture's own stop and no longer
  waits for the `jog` gate; the gateway's disarm jog-stop stops an unhomed
  machine's jog too (BG-07 part).
- *Step from idle is a start* (BG-09): `step` = paused OR the `run` rule (idle,
  homed, kins runnable). A program start's kinematics are read from the
  CONTROLLER (`_program_start_refusal`: the fixture from a STAT poll, kins and
  plane from the reader now — the broadcast's `reader_fresh` was the freshness
  when it was built, R205), early in `_start_guard(program=True)` and again at
  the write itself (`_cmd_blocking(..., admit=)`, inside the write's own thread
  right before `cmd_fn` — after the mode switch, the run basis, the start claim
  and the executor queue, R206/R207; `_StartRefused`, nothing written), for
  Cycle Start, Step from idle and both run-from-line paths (the sequence's
  AUTO_RUN minutes after its handler). Never for an MDI line, the way out of a
  stranded frame. Plane kins needs G59 KNOWN: an unread fixture refuses
  (R206). Run from line's confirm runs under `run`.
- *Unknown is closed* (BG-12): `interp_state` None is no longer INTERP_IDLE
  (`interp_known`, `STATE_UNKNOWN` before every idle/running/paused rule); the
  reader-derived policy inputs (kins type, plane, head pose, eoffset, the
  tool-change request) count only while the reader is fresh
  (`StatusPayload.reader_fresh`, `policy_state_from_payload`) — the payload
  keeps the last reading for the display, the reader_stale banner says it is
  old. An unread eoffset pin is unknown on a machine with Z and off on one
  without (`eoffset_state`: a declaration, not a guess). Before the first
  status only `STATELESS_GATES` pass the dispatcher (it used to skip the check).
  Handlers read the reader through `_reader_fresh_get`.
- *The M6 confirmation* (BG-17) has its own gate `toolChangeConfirm`: armed and
  a FRESH pending request (where the tool can tilt also nothing in Z), closed in simulation (it continues the real
  interpreter). It names the request it answers (R205): `tool_change_seq`, a
  new number per observed rising edge of `iocontrol.0.tool-change` and per
  tool change while raised (`StatusRuntime.track_tool_change`); the gateway
  refuses an earlier number, a tool that changed since, a confirmation without
  one, and a second confirmation of a request. The dialog's Confirm is rebuilt
  per request (`:key`) — a press begun on T7 confirms nothing after T9 replaced
  it. A request is booked as confirmed only when `watchdog_send` reports the
  message DELIVERED (R206: True / False = nothing written / None = unclear; a
  frame cut by a timeout is ended invalid with `#\n` before the next one, so the
  watchdog drops it and never applies it late or joins it to the next — R207;
  one writer owns the stream, `HalBridge._wd_lock` over send, connect and
  disconnect: a send waits at most `_WD_SEND_WAIT` 60 ms for another in flight,
  else returns False, nothing written — R208; every socket operation, connect
  included, is bounded by `_WD_IO_TIMEOUT` 50 ms set BEFORE connect, so the
  lock holder is bounded and Disconnect waits for it without losing its
  effect — R209); a
  refused or unclear confirmation shows in the dialog and a deliberate press
  tries again, bound to the same request. A confirmation with NO reply within
  30 s (`CONFIRM_REPLY_MS`) shows "No reply — outcome unknown" and keeps its
  lock — a timeout proves no refusal, so neither a repeat nor a second press;
  the status ending the request ends it, and a late timeout of an earlier
  request labels nothing (Codex R366 VM-I12). Boundary: two requests for the SAME
  tool whose low phase falls between two polls stay one observed request.
- *Stops need no arm* (BG-08 / BG-18): `abort` has no requirement, `pause` is
  running-and-not-paused (AUTO or MDI), `spindleStop` is on + idle without arm
  or homing and sends the direct NML stop without a MANUAL switch (task takes it
  in MANUAL, MDI and AUTO at idle; a run that started since the snapshot is
  refused — the program owns the spindle). Both are judged on the controller's
  own state, by the dispatcher and again in the write's thread
  (`_STOPS_JUDGED_NOW`, `_controller_read(stop=True)`), never on the published
  status: that one may stand, or be of before the start they are to stop
  (Codex R817). A failed read sends neither; Abort and E-Stop ask nothing. The
  client overlay never closes a
  stop (`STOP_GATES`), `cycle_pause` / `spindle_stop` are never debounced and
  are stop-class in the gateway queue. Resume, Step and the M6 confirmation are
  no stops. **Deviation until package C:** the Abort and Pause buttons inside the
  outer `armed` fieldset (G-code panel, Probing, Macros, the macro bar) and the
  strip's spindle stop are still disabled by that fieldset while disarmed; the
  banner's Abort, every dialog's Abort, the keyboard and the gamepad reach the
  stops now. The unused `dialogBase` catalog type (the `abort` gate as a
  "machine on" proxy) was removed.

### Package B — writers and settings (button gates BG-14, BG-15, BG-19)

- *A write names its connection* (BG-14, Codex R203/R204): the gateway mints
  `conn_key` (`secrets.token_urlsafe(16)`) per WebSocket CONNECTION
  (`ClientState`), sends it with every hello reply on it (the same key — a
  second hello leaves no second one), and removes it with the registry entry as
  the disconnect cleanup's first step. A protected HTTP write sends it as
  `X-Conn-Key` (the page-hide beacon in its JSON body, beside `data`);
  `_writer_refusal` finds an open, ARMED connection by it
  (`hmac.compare_digest`), else "Connection unknown — reconnect" or "Not armed
  — press Arm". No grace after the close, the resume id never stands in for it
  (Codex R204: a protected save the server can no longer admit stays
  unconfirmed in the page's ledger).
- *Admitted at the commit:* the receive, the decode, the temp file and the
  import preview run outside every lock; the last check —
  `_write_admission_refusal`: the writer's connection registered and armed
  NOW, no open start claim, no run from line starting, no program change, a
  controller status (STAT None is no known idle: "Machine state unknown —
  wait for status", Codex R211 BG-26), the interpreter KNOWN idle on a fresh
  STAT poll, and for the table a fresh reader with no M6 request — runs in
  the write's own thread right before the publish. What the event loop
  changes (the writer, the claims, the write's owner) is asked first AND
  again after the function's own STAT and HAL reads, as its last word —
  memory only, no read between it and the file (Codex R471 MT-I35: a disarm
  during the poll still wrote). The program publish inside
  `_atomic_stream_write`'s `_commit()` under `_source_lock` (where starts take
  their claim; `_program_write_refusal`: the whole rule again after the
  macro-name read), the macro writers in `_macro_write_gate` (the same rule,
  then the name / revision / folder rules, then the rule again — before
  `taken`, which a delete and a rename's old name ignore; BG-25: a load or a
  run from line refuses a macro write as it refuses a program write) — both
  with the effect's paths (`_file_publish_effect`) resolved before the
  admission —, the tool table in
  `_write_tool_table_admitted` (the WS edits — TWICE, before and after the
  edit's base checks: those read the file, STAT and the library in the
  write's thread, and a disarm, a lost connection or a start during them
  writes nothing, Codex R468 MT-I35; a write once begun is not taken back)
  and `_persist_imported_tools` /
  `_save_refreshed_metadata` (import, refresh) — refusal = PermissionError →
  403/409 or the WS reply, nothing replaced. A WS command carries its
  connection's key to the commit (`handle_command(msg, armed, conn_key)`,
  BG-23): the arm the dispatcher saw is no commit permission. E-Stop is
  allowed: maintenance.
- *An edit's basis is proven by LinuxCNC's table* (MT-TF1, P6 tool files
  read, Codex R465): every tool edit (save / add / delete / renumber) that
  rewrites the table needs its basis `complete` under rule R
  (`tool_proof.py`: the file's bytes equal STAT.tool_table — LinuxCNC's io
  writes tool.tbl IN PLACE, so a clean prefix of a paused save passes the
  strict parse and its rewrite would lose the rest) — at the basis read
  (`_tool_edit_basis` via `_tool_table_for_edit`) AND in the write thread
  (`_tool_edit_check`: ONE byte read — rule R, strict parse, the row check,
  the base compare, add / delete too) between the two
  `_write_admission_refusal`s; an early check replaces neither. The refusal
  (a PermissionError: the bounded reply) names the cause and the way out
  (`tool_proof.partial_reason`, ≤ 60 characters, Codex R468 TF-1a/b — the
  rule is unchanged): "Last line has no line end — add it in an editor",
  "T5 twice in the file — remove one, restart LinuxCNC" (tooldata_load kept
  both rows), "Line 12 not readable — fix it in an editor", "More than 1000
  tools — remove some in an editor", "LinuxCNC holds T5 twice — restart it",
  "T5 not in the file — restore it, or load the file", "T5 differs from
  LinuxCNC — load the file or restart" (TF-2: only for a file LinuxCNC may be
  asked to load — else `load_refusal`'s own words); "again" only where a read may come
  out differently ("File changed while read …", "File incomplete — read
  again; if it stays, fix the file" — it ends inside a line and lacks
  something —, "LinuxCNC still loads the last change — try again", and in
  the write thread, whose basis WAS complete, "Tool table changed meanwhile
  — nothing written; read again"). A cause in a file that ends inside a line
  is never named: it may be a save under way. The read's reply carries the
  same words (`edit_refusal`), the Tools tab's note shows them. Never a
  repair by `load_tool_table` (that would replace LinuxCNC's whole table
  with the cut file). A random changer, a tool
  database and an unread controller are `unchecked`: refused with the reason
  ("Table not checked (…) — nothing written") — for the first two ONE switch
  decides, `tool_proof.UNCHECKED_EDITS_BLOCKED` (Q465-1, the operator's,
  default True; False lets them edit as before, the other checks stay).
  R does not exclude a foreign NML writer (`command.tool_offset`) between
  the check and the write — no atomic exclusion is claimed. What the basis
  was read under — the Link, the bound instance, the library's configuration
  (`_ToolOwner`) — is asked again in both admissions, the second time after
  the poll: another one refuses ("Connection to LinuxCNC changed — try
  again"), nothing written. The Tools tab's read (`_read_tool_files`) is one
  owner's too: judged last, right before its reply, a change discards it
  (Codex R468 MT-I37: a rebind sets `_bound_instance` before its Link is
  published — the old proof went out under the new instance's name). A full
  import REPLACES the table and needs no basis. A table that never reads complete
  (LinuxCNC loaded it without its final newline, a tool number twice, a line
  LinuxCNC skips, more tools than io holds) keeps EVERY edit refused — the
  delete or renumber that would repair it too — until the file is rewritten
  (by hand and reloaded, a full import; a G10 L1 adds the missing line end) —
  a named limit, new with MT-TF1 for the duplicate.
- *A tool-table write that sends a reload* (tool guard, 2026-11-25, Codex R476
  answers 2 and 6, MT476-02 / MT476-03): the four edits and the import build
  the file they are about to write FIRST (`tool_table_bytes` — its line rules
  below) and hand its bytes to their LAST `_write_admission_refusal` as
  `load`; after that function's poll, the interpreter and the M6 request
  (`_tool_load_refusal`, on the polled status object and the ONE fresh reader
  snapshot the admission took — `_reader_fresh_snapshot`: the M6 request, the
  preparation, its number and pocket are one HAL state, with its own arrival;
  single `_reader_fresh_get` reads could straddle a new snapshot and admit what
  neither of the two did, Codex R481 MT-I45)
  and before its last word (`standing()`: writer, owner, claims — memory
  only). An earlier admission replaces nothing; a write without a reload (the
  metadata refresh) is not asked.
  - *Standstill:* `motion_still_of` (STAT.inpos and |current_vel| ≤ 0.001) —
    "Machine moving — wait until it stands"; unread "Motion state unknown —
    wait for status". The gate `toolTableWrite` has no such term (no new
    permission class): a manual jog keeps the interpreter idle, task queues
    the load behind the motion (emctaskmain.cc 2.9.4:1556) and it ran later —
    until then the page said "load not confirmed". E-Stop and off stand
    (read on the sim in E-Stop: inpos, 0.0).
  - *A prepared tool:* LinuxCNC keeps `T5` without `M6` as a table INDEX
    (STAT.pocket_prepped: -1 at its start and after every finished change, 0 =
    T0) and its number and POCKET on HAL; a load gives the indices anew in
    file order and prepares nothing again (ioControl.cc 629–655, 880–920,
    974–985). `tool_proof.prepared_refusal(data, scope, index, preparing,
    number, pocket)` — pure, the ONE function for every path that loads a
    table — admits when the tool at that index after the load is the same
    number in the same pocket AS THE PINS SAY (`tool-prep-number`,
    `tool-prep-pocket`, hal_reader's snapshot), never as a file says: a Z, D
    or description of any tool, an add / delete / renumber behind it pass;
    a shift, its own pocket or its row gone refuse ("A tool is prepared — change
    to another tool or send T0"). A `T` + `M6` of the tool already in the
    spindle changes nothing and LEAVES it prepared (951) — a resting state
    after every such program, hence no blunt lock and no "finish its change".
    A preparation under way (`tool-prepare` TRUE: another client left MDI
    meanwhile) refuses; at a positive index its END must be known — a new `T`
    keeps the old index until its tool-prepared comes, so a snapshot without
    the pin refuses as unknown (Codex R481 MT-I44); pins the WebUI's E-Stop cleared (hal_init_pins; the
    index stays) refuse as unclear ("send T0 first") — a named limit: every
    edit waits for T0 there. Unread refuses by name; an older reader (no
    `tool-prepare`) admits where number 0 proves nothing is asked for.
    A random changer (its index is the pocket), a tool database (no file) and
    an unread changer type are not judged: refused while a tool is prepared
    (only the import reaches them, `UNCHECKED_EDITS_BLOCKED`).
  - *LinuxCNC's own indices* (`tool_table.home_tools`, the mirror of
    tooldata_load / tooldata_read_entry, golden and 30 000 fuzzed files from
    the compiled upstream reader): every `P` word it reads takes the next
    index, also in a line it then skips — "#T3 P3 …" is no tool and takes one,
    ";T3 P3 …" takes none. The rewrite keeps NO comment line (neither kind —
    as before): a Z edit of such a file shifts the indices behind it and is
    refused while a tool behind it is prepared. What the mirror does not know
    (a NUL, a hexadecimal / inf / nan number) is refused by its line.
  - *The line:* LinuxCNC reads 255 bytes (its newline included); the rest is a
    line of its own — a description the command admits made a 267-byte line
    and a tool T9 no one wrote. Refused before anything is replaced, in the
    file effect's stead: longer than 255 bytes UTF-8 ("shorten its
    description" / "check its numbers"), a line break or NUL in the
    description, text that is no UTF-8, T / P / Q past int32 (`%d`), a number
    that is not finite — naming the tool, nothing shortened. A file that
    already holds such a row: T or Q past int32 reads as different from
    LinuxCNC (rule R refuses the basis); P past int32 (STAT carries no pocket)
    and a long line prove complete — the rewrite of ANOTHER tool is refused
    naming the row, its own edit or its delete is the way out (a description
    over 255 characters only its delete or an editor: the edit's `expected`
    carries at most 255).
  - Limits: a foreign NML writer (halui, a second GUI) between the admission
    and io's load; a jog whose write STAT does not show yet; the snapshot is
    up to 2 s old (33 ms as a rule).
- *An admitted tool-table persist ends* (BG-22, Codex R211): the table write,
  the reload into LinuxCNC and the metadata are ONE section
  (`_persist_tool_edit` for the WS edits, the import's own) awaited through
  `_thread_to_end` under `_cmd_lock` — a cancel (an abort preempts WS
  handlers), a second one too, waits for the whole section before it
  propagates, so the next writer never runs inside it and an admitted table
  never goes without its reload and metadata. The library is read AND changed
  BEFORE the write, strictly and under the configuration the edit began under
  (`_ToolOwner.ini_key`; the import's too), and saved under that key: a Link
  that goes after the table write never redirects the metadata to "default",
  and an unreadable library refuses before the table is replaced. Once the
  file IS replaced, nothing raises (`_finish_tool_write`, Codex R471 MT-I42):
  the reload goes on the OWNER's Link only (`_ToolOwner`: Link, instance,
  configuration, table path, changer scope — judged in the write's thread,
  MT-I41), never on one published meanwhile, never again after a reconnect;
  the metadata follow whatever came of it; the job starts last, so the
  version ping never precedes them. The reply is the write's — `ok: true` =
  the table is written — and names the rest: `reload` ("confirmed",
  "unconfirmed", "not checked", "controller changed", "reload not sent" —
  nothing reached a controller —, "reload failed" — the NML write raised, its
  effect unknown —, "failed", "not awaited" …) and, only when they were not
  saved, `metadata: "not saved"` — the WS edits' and the import's alike. The
  abort waiting for the lock pays one library read, one table write, one
  `load_tool_table` (no wait_complete) and one library write; an edit
  preempted INSIDE its section answers the write too once its table IS
  replaced (`reload` as known or "not awaited"; it used to say "Preempted by
  abort" for a table that holds the edit), and is preempted as before while
  nothing is written. The Tools tab closes the dialog and says what stays
  open once: the read's own note ("T5 differs from LinuxCNC — load the file or
  restart"), or — where no table read can (a pocket, a random changer, the
  metadata) — the write's note (`toolWriteNote`).
- *The wait for LinuxCNC to show a write is outside `_cmd_lock`* (MT465-01,
  P6 tool files read, Codex R465): the section books a write JOB (`seq`, the
  bytes written, the owner) whose task polls STAT.tool_table every 10 ms
  until rule R finds the written bytes complete against it (measured lag
  22–81 ms with the machine on, 301 ms off, 518 ms in E-Stop), bound
  `TOOL_RELOAD_WAIT_S` 2 s — COOPERATIVE, checked between STAT reads: one
  read can wait on the mmap's entry mutex with the GIL held (10 s per entry
  in tooldata_mmap.cc), so no hard 2 s and no instant-cancel guarantee. It
  holds NO lock and writes nothing; its binding is judged after each
  comparison (a thread): a newer job ends it without publishing, another
  controller ends it unproven; it never raises (a wait that fails answers no
  error for a committed write); only the NEWEST job's end bumps the table
  version, however it ended — the clients' re-read, which claims no state. The WS edit's reply and the REST import's response
  await the job after the lock is released. What that means for the stops,
  exactly: an abort / E-Stop of ANY client enters `_cmd_lock` at once (the
  wait never holds it — the REST import is no WS command and
  `_preempt_inflight` never reaches it, which it need not); `_preempt_inflight`
  cancels the editing client's handler in its wait (only `abort` and `estop`
  preempt, `_WS_PREEMPT_CMDS`), and the handler answers its committed write
  `ok` with `reload: "not awaited"` while the job goes on; the editing
  client's OTHER commands, non-preempting stops included (`spindle_stop`,
  `jog_stop`, `cycle_pause`), wait FIFO behind its reply — at most the bound;
  other clients' commands do not wait for it.
- *LinuxCNC asked to load the table FILE* (TF-2, plan v3, Codex R476–R479):
  after a hand edit, or a committed write that was not loaded, rule R keeps
  every edit refused until the values agree again. `tool_table_preview` (a
  free read, `READ_ONLY_COMMANDS`, ONE attempt: the bytes, then the OWNER's
  STAT.tool_table and its polled tool_in_spindle) names what a load would
  remove, change and add, and binds both sides (`base`: path, instance, INI,
  `link` = `<_TRIP_EPOCH>.<Link.seq>`, `rev` = sha256 of the bytes, `memory` =
  sha256 of the home entries, floats exact, and the spindle tool).
  `tool_table_load {base, removed}` (gate `toolTableWrite`, effect
  `input_action`) sends exactly ONE `load_tool_table` on `owner.link`; it
  writes no file, no library, no watch baseline, and nothing is ever sent
  again (no retry, no second request at the bound or after a reconnect).
  - *May LinuxCNC be asked at all:* `tool_proof.load_refusal`, ONE function for
    the preview, the read (`get_tool_table`'s `load_refusal`, beside `owner`
    {ini, link}) and the commit; its words are also an edit's on a partial
    read (`partial_reason`, §2.4 — only a loadable file gets "… load the file
    or restart"). First match wins, the order IS the priority of causes:
    changed under the read; a cut file; its FORM (a CR; a line past 255 bytes;
    NUL, or a tab / control / non-ASCII byte in a tool line's data; a `#` line
    with a P word that moves a tool; an unread line; T / P / Q past int32; a
    real not finite; anything else `home_tools` reads otherwise than the rows
    at index 1, 2, 3 …); the scope (random changer, tool database, changer
    type not read); the content (0 bytes — "File read empty — read again; if it
    stays empty, restore it", an io save truncates first —, no tool, T or P
    outside 0–99999, D below 0, T
    twice, more than 1000); unknown (STAT not read, spindle tool not read, the
    newest job awaited); against LinuxCNC (it holds a T twice; the spindle
    tool is not in the file — io clears index 0 with the rest and finds it
    again by its number). A load is a PATH job io runs later: the bytes are
    never "what LinuxCNC loaded" — the form rule only keeps out a file io
    reads otherwise (golden from its compiled reader, `tf2.golden.py`).
  - *Admission* (`_send_tool_load`): the dispatcher's gate, schema and arm;
    the base's owner = the gateway's ("Another LinuxCNC or table file — check
    again"); then everything inside the write's own thread as
    `_cmd_blocking`'s `admit`, no await before the NML write: the shared
    admission (no reads for a writer already refused), ONE read of the file's
    bytes (their `rev`), the shared admission once more with `load=` those
    bytes — standstill and the prepared tool — and, on THAT admission's own
    poll, the comparison again (`controller=`: `memory` from the table read
    right after that poll and the spindle tool OF it, `load_refusal`, the
    removed tools exactly the confirmed ones — Codex R491 MT-I47: one
    controller state decides all of it, a newer spindle tool or table at the
    last poll refuses), whose last word is memory (MT-I35), `_cmd_blocking`'s
    second Link check. An abort before the write began sends nothing; from
    its begin on the request is a JOB (the next `seq`) whatever cancels the
    client. Removal: acknowledged in the dialog, never the spindle tool;
    `tool_proof.REMOVAL_ALLOWED` (Q-TF2-1) is the ONE switch — off, such a
    load is refused, the preview's `removal_refusal` says so and no text
    offers it.
  - *What is said afterwards* (`_observe_tool_load`, outside `_cmd_lock`, the
    same 2 s cooperative bound): `load: "requested"` and apart from it
    `values` — "shown" when V (rule R complete for the bound bytes) and then S
    (one whole attempt of the owner, complete, the same rev) hold under the
    same owner and newest job; "not shown" + `why` (in time / file changed —
    a round that sees another rev ends at once / controller changed /
    superseded / unknown: the write raised once begun, the wait failed, the
    gateway ended); "not awaited" (a `complete` basis: the values matched
    before LinuxCNC took anything, so the reply goes at once and the job looks
    ONCE, at its bound — a failed open that left the table empty is read; or
    this client's wait was cut). NEVER that LinuxCNC loaded the file:
    ioControl.cc 2.9.4 puts before it saves, so a dropped request beside a
    foreign write of exactly these values whose save was refused shows them
    too, with the old pocket. The job's end bumps the version once while it
    is the newest. Traces `tools.load_refused`, `tools.load_requested`,
    `tools.load_values_shown` / `_not_shown`. An ordinary edit's `reload` is
    untouched (its own word "confirmed" is V alone — its own step, R479).
  - *Limits:* pockets and remarks are never compared or claimed; STAT reads
    are no atomic snapshot; a request can run after the bound; a foreign NML
    writer is not excluded (before the send caught by rev / memory but for the
    last microseconds); a failed open (F2) empties LinuxCNC's table, aborts
    and stops the spindle — the way back is a request for the restored file;
    the offset in effect stays until the next G43 (index 0 and #5401–#5413
    take the new row); BEFORE the request a G10 L1 rewrites the file from
    LinuxCNC's old table (the hand edit is lost, `rev` differs, refused); a
    random changer, a tool database and a tool LinuxCNC holds twice are not
    served; `iov2` read from source only.
- The client gates are the
  same rules: `sourceWrite`, `toolTableWrite` (catalog `fileSave`, `sourceOp`,
  `sourceDanger`, `toolOp`, `toolSave`, `toolDanger`, `listActionTool`,
  `listActionSource`, `toolEdit*`, `uploadName`); both stay open in simulation
  (a write moves nothing — what `setup` allowed there). Discard (`fileDiscard`)
  is never gated: it writes nothing, and the Save beside it is now open in
  E-Stop.
- *No permissive fallback* (BG-15): a status that carries permissions but not
  a class closes that class with "Gateway lacks this permission — restart it";
  `run` / `machineFrame` / `goZero` are no longer read from `ready`.
- *Settings* (BG-19, operator Q2): `settings_store.FREE_SECTIONS` (`display`,
  `viewer`, `panels`, `camera`) save for any connected client; every other
  section needs the writer's arm — no idle, power or homing term (the MDI
  history saves during a long MDI). WS `save_settings`, `PUT /settings/<s>`,
  the beacon and `DELETE /settings` (a protected global reset) ask
  `section_needs_arm` through ONE admission (`_settings_admission`), called by
  `SettingsStore.save_section` / `reset` INSIDE the store's lock right before
  the write (BG-24, Codex R211: a check before the lock is stale once a
  preceding writer lets go); a refusal writes and bumps nothing.
- *Draft ≠ active* (BG-19): in the client a protected section acts only once
  the SERVER holds it. `defaults.loadSection` is what acts — the server's
  confirmed blob for a protected section, this tab's latest for a display
  section; `loadSectionDraft` is what a form shows and saves onto. The key map
  (`keyboardConfig` vs `keyboardDraft`), the pad (`gamepadConfig` vs
  `gamepadDraft`), the macro bar (`macroBarNames` vs `macroBarDraft`), the
  tool-change mode, run from line and the auto-disarm time follow the server's
  blob; Settings and Probing's parameters are forms. The run-from-line dialog
  decides ONE run: it opens with the defaults the server HOLDS, sends what it
  shows under its own gate and saves nothing (package 5c); before the
  connection's first settings are read Start says so and opens nothing. A draft ends when the server holds it (an equal section, or the
  reply for its revision), when it failed and the server's section changed
  since (another writer's state shows; the failure stays in the save status),
  or with the next change; on its way it rides along with other writers'
  changes. Nothing resends it — a later Arm or a reconnect applies nothing. The
  e2e mock answers `save_settings` and sends the blob like the gateway
  (`settingsEcho`; the save-status specs turn it off and answer themselves).

### Package C — navigation, preselections, the file browser, explanations (button gates BG-01, BG-02, BG-05, BG-16)

**The principles** (Codex R202, agreed R204). Enabled means *admissible by the
last confirmed state and meaningful for the concrete action* — no promise of
success: the server checks again right before the effect. Unknown is never
idle, homed or "compensation off".

1. View, draft, commit and motion are different things. Tabs, search, help,
   reading, copying, the viewer and local drafts need no arm. A draft is
   never executed by arming, a reconnect or a focus change.
2. Arm authorizes new machine effects, not navigation. Stops stay reachable;
   resume, the M6 confirmation and the E-Stop reset are no stops.
3. A gate belongs to the action with its target and parameters (MANUAL is
   not AUTO; a step from idle is a start, from a pause a resume).
4. One contract, several callers: the backend decides and explains; screen,
   keyboard and gamepad use the same action map (package D completes it).
5. A begun gesture owns its end: a jog keeps its target, frame, mode and
   speed from its start (BG-06, BG-05).
6. No hidden mode switch to unlock a view; a refused command never looks
   successful.

**The matrix** (`✓` = under the action's own conditions; columns other than
"Observer" assume arm):

| Action | Disconnected | Observer | E-Stop | Off | Unhomed | Idle | Running | Paused |
|---|---|---|---|---|---|---|---|---|
| Navigation, drafts, help, preselections | cached | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Reading / download from the gateway | – | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Display settings (display, viewer, panels, camera) | local | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Protected settings (read: free) | – | – | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| File / tool-table commit (sourceWrite / toolTableWrite) | – | – | ✓ idle | ✓ idle | ✓ idle | ✓ | – | – |
| Abort, E-Stop, the needed jog stop | – | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Pause (AUTO or MDI) | – | ✓ running | – | – | – | – | ✓ | – |
| Spindle stop (at idle) | – | ✓ | – | – | ✓ | ✓ | – | – |
| Start, step from idle, MDI, macro, WCS, touch-off, world jog | – | – | – | – | – | ✓ | – | – |

Loading, the mode choice, G30, the recovery order and Q1 follow in package D,
joint jog before homing in E.

**What package C changed.**

- *No outer armed fieldset* (BG-01): the content (`.content#content-dialog-area`,
  the dialogs' Teleport target), the strip and the macro bar are plain
  elements. Before, a disarmed client could not change a tab, close a dialog,
  browse the program folder or reach the Abort and Pause inside the content
  (package A's "every dialog's Abort is outside the fieldset" was wrong: every
  dialog teleports into the content — corrected in the C answer). Every
  control a disarmed client can operate is in `controlInventory.ts` — what it
  does and why that needs no arm; `controlScan.ts` finds them in the templates
  (a control is live when its own gate and every `<Gate>` around it in its file
  open without arm: `always` and the stops) and `controlInventory.test.ts`
  fails on an unclassified one or a stale entry. The scan reads an event by
  its name (`@click.self` = `@click`) and a bound gate or entry by every value
  it can take: only literal values that all close count as closed, anything
  dynamic is listed (Codex R213 BG-30). It guards the LIST of controls and
  their gates, not what a handler does. A protected effect is never a
  category: such a control takes an armed gate. The DEV "UNGATED" outline
  (`main.ts`) leaned on the outer fieldset and is gone.
- *Protected settings dimmed* (operator decision 2026-10-26, Q2 "the rest
  armed"): the keyboard and gamepad configuration (`inputConfig`), the probe
  and toolsetter parameters (`probeParam`, `scanParam`, `toolsetterParam`), the
  machine section (`protectedSetting(Num)`), the macro bar's membership and
  order, a key binding's removal and capture (the capture cell refuses and
  says why), a gamepad profile (`profileRemove`, `dialogSettingConfirm` /
  `dialogSettingDanger`), the MDI history's Clear (`settingInlineMd`) — `armed`,
  dimmed with "Not armed — press Arm". Not the plan's "drafts free": a
  disarmed draft could never be saved (the gateway refuses it, arming resends
  nothing), and the probe form would carry it into the next probe. Resets:
  `resetDisplay` (free) / `resetProtected` (armed); the confirm's Gate follows
  `isProtectedSection(target)`.
- *Preselections* (BG-05): the jog step, the jog speed and its reset, the RPM
  and the MDI line are free in every state. The RPM field is the preselection
  for the next Fwd / Rev — running and turning too (R213 BG-27): it mirrors the
  commanded speed while the spindle turns unless it holds a value not yet sent
  (`rpmPending`, ended only by the commanded speed reaching it — sent is not
  taken; the commanded speed entered again is no draft); a late INI default
  fills only a preselection nobody has written (`preselections.ts`, R214 — the
  RPM and both jog speeds). Like the overrides, the jog speeds, the step and
  the RPM outlive a reload of the page and start anew with LinuxCNC (operator
  2026-12-28): kept per tab with the run's name, `viewer_init.lcnc_run`;
  the head shows the commanded speed while turning. A number keypad ends with
  its OWNER's gate, never with the arm as such (R213 BG-28): a free field keeps
  its entry through a disarm, a protected one closes and applies nothing. The MDI line's send stays `ready`
  (`useMdiHistory` `canSend`): a refused Enter keeps the text, writes no
  history and says why at the line; its keyboard opens for every client. The
  analog stick keeps the speed it started with (`gestureMaxVel`, taken when
  the axis leaves the dead zone, held through a reversal that starts the other
  way in the same change, dropped in the dead zone or on a stop — a refused
  reversal is a stop, the next jog reads the speed shown then). The jog pad's centre Stop is a stop (`jogStop`, always)
  by pointer and by Enter / Space (keydown, repeats ignored; R213 BG-29).
- *The file browser* (BG-02): no `setup` Gate around it; folders, `..` and
  Retry are reading; a FILE row carries the parent's `fileGate` (Program
  `setup` — loading moves to `programLoad` in D; Tools: the library preview, a
  read). A closed file row is disabled with its reason (title + a tap). The
  library Upload and Preview again are `fileBrowse` (always): the preview
  reads, applying is `toolTableWrite`. **Package F (operator 2026-10-28):**
  the Program tab's Files toggle takes the load's class (`fileOp` =
  `programLoad`, like Reload / Unload) — the browser there exists to load,
  and disarmed it showed nothing but closed rows; it closes when that class
  closes (a disarm, a program start), since its closed toggle could not.
  Download stays free (the one real read); the Tools tab's Files is
  unchanged.
- *Explanations* (BG-16): `gateExplain` offers the reason to every client,
  the disarmed one too; a control a closed inner `<Gate>` disables explains
  with that Gate's reason (Gate.vue provides `GATE_SCOPE_KEY`, the outermost
  closed one). `MachineChoice` takes `title` as a prop — as a fallthrough
  attribute an undefined title overrode the reason (every dimmed mode / WCS
  option was mute). Catalog controls carry `data-control="<entry>"`.
- *Backend:* `shutdown` is `armed` (policy + `require_armed`): the client's
  catalog gate was its only check. `simTrip` is `armed` (dev builds).
  `timing_log` stays free: a diagnostic file, no machine, file or settings
  effect.
- *Guards:* `controlInventory.test.ts`, `e2e/disarmed.spec.ts` (disarmed at
  idle / unhomed / E-Stop / running: every tab and sub-tab, every visible
  catalog control gated → closed WITH its reason, nothing forbidden sent; the
  preselections; Pause, Abort, the jog Stop and the spindle stop act; the
  browser browses; a dialog opened armed closes after the disarm),
  `useGamepad.test.ts` (the stick's speed), `test_button_gates_c.py`
  (shutdown).

### Package D — loading, the task mode, one action map, the recovery, G30, the spindle before homing (button gates BG-03, BG-04, BG-10, BG-11, BG-13, Q1)

- *Loading* (BG-03): `programLoad` = armed + the interpreter KNOWN idle — no
  E-Stop, power or homing term. The load no longer switches to AUTO first:
  PLAN_OPEN needs no mode (LinuxCNC takes it in E-Stop, off and MANUAL,
  emctaskmain.cc v2.9.4), and the switch failed off / unhomed, refusing a load
  the gate had allowed. A start switches to AUTO itself; that switch closes the
  plan (emcTaskAbort → emcTaskPlanClose) and PLAN_RUN re-opens `task.file`
  (emctaskmain.cc:2302), from line 1 — STAT.file and the load record stay. The
  load and the unload are admitted at the commit like a write
  (`_write_admission_refusal`: this connection armed now, no start claim, no
  run from line, no program change, the interpreter idle by a current poll).
  A load changes the program, which ends a viewer simulation (ScrubBar).
- *The task mode per target* (BG-04): `modeManual` = armed + idle + the
  machine stands (`motion_still`) + no joint homing (`homing_active`); no
  power term — MANUAL in E-Stop and unhomed. `modeCoord` adds "COORD
  reachable": every joint homed, or motion's kinType is KINEMATICS_IDENTITY
  (`STAT.kinematics_type`, never the switchkins frame) AND `[TRAJ]
  NO_FORCE_HOMING = 1` (`_coord_without_homing`; EMCMOT_COORD refuses an
  unhomed switch on any other kins type, command.c v2.9.4:581). The command
  gate is `modeManual`; the handler judges the TARGET's class (`modeManual` /
  `modeCoord`) again on a current controller read before the switch (see
  "At the write" below). The checked option sends nothing
  (ChoiceGroup).
- *One action map* (BG-10): `actionAdmission.ts` — the button, the shortcut
  and the gamepad admit Start (`run` + program context), Home All (`zero`)
  and the coolant (`override`) by the same rule. The shortcut and the pad
  stay silent on a refusal (they have no control to explain at) — a named
  boundary with ONE exception: a direct Cycle Start while the button reads
  "Start L3" (Codex R795 Q795-1). It would run the program from its top, so
  `requestDirectStart` starts nothing and says once per press "Line 3 selected
  — press Start L3 or deselect it" (mode `status`: the status line, the list,
  never unread). The line comes from the panel that names the button
  (`runLineChange` → `StartContext.runLine`). Resume and Pause are decided
  first; Step is its own action and is not touched.
- *The pad starts nothing by itself* (Codex R797 MT797-01, R798 MT798-01 to
  -03; `useGamepad.ts`). A BUTTON acts on a physical press: the raw frame before
  is read under the CURRENT profile, so a held button that a saved profile gives
  another name is no press, and a button pressed as a new name's owner is one.
  The stops (E-Stop, Abort, Pause, Spindle Stop) also pass on the logical edge.
  A STICK starts from its own rest: whatever decides whether the same
  deflection drives, and where — profile, inversions, dead zone, the jog switch,
  the dead man's buttons, compared by content — ends every pad jog when it
  changes and leaves a deflected stick spent; so does a jog gate or a Settings
  dialog that was closed while it was held. Its rest frees it wherever it is
  seen. Pressing the dead man with the stick already deflected still jogs: that
  press is the operator's. Limit: an axis refused at its start (a soft limit,
  before homing) joins when the refusal ends while the stick is still held.
- *The recovery order* (BG-11): the trip is a policy input (`trip_unacked`,
  the gateway's `_unacked_trip`). `armEnable` (to ARM; judged by the backend
  alone — a disarmed client arms) and `estopReset` (armed + acknowledged)
  replace the client's own booleans; `estop_reset` is no longer `always`, so
  it is refused before the first status like every non-stop command (BG-12).
  Both stay open in viewer simulation (the Reset had no sim term before).
- *G30* (BG-13): `parameterRead` = armed + idle + not (machine ON in AUTO) —
  the confirming synch is refused there (`_synch_interp_params`, R118
  unchanged); off, E-Stop and unhomed read. Its reason there is "Not
  readable in AUTO — switch to MDI first" (it serves the coordinate Read
  too, F-G5X R520). `g30Capture` and the new
  `g30Write` (Save) carry the same condition; the capture's take-over re-check
  reads the task mode from its current poll. `g30Capture` also needs the
  surface compensation off and nothing of it left in Z, on every machine
  (2027-01-02): STAT.position carries the external offset, `G53 Z` does not —
  G30 would be stored off by it. Its pins are read at the take-over.
- *The spindle before homing* (operator Q1): `[DISPLAY]
  WEBUI_SPINDLE_BEFORE_HOMING = 1` — exactly "1" (anything else is off, an
  invalid value traced). `spindleManual` = base + idle and not paused (Codex
  R841: what is started here must be stopped here, and Spindle Stop leaves a
  paused program its spindle) + (homed OR the switch in MANUAL); Fwd / Rev / ±
  use it. Off by default: nothing changes on a
  machine that does not set it. The exception FINDS MANUAL, never makes it:
  the handlers' own switch to MANUAL is admitted at its write.
- *At the write* (Codex R216 / R217, BG-04 rest / BG-31 / BG-32): the
  dispatcher judges a command on the PUBLISHED snapshot, up to a poll old,
  and a write then waits in the executor queue. The handlers that switch the
  task mode themselves — the mode choice, the manual spindle (Fwd / Rev /
  ±), and, the same class found beside BG-31, Home / Unhome and Cycle Start
  / Step from idle — judge their class on a CURRENT controller read before
  the queue (the early reason) AND inside EVERY write's own thread, after
  every wait of their own (`_cmd_blocking`'s `admit`, a STAT poll in the
  thread): the switch and each command after it, for Unhome its teleop step
  and the unhome (`set_mode(…, admit=)`, `_manual_command`, `_gate_admit`).
  A start's admit is the kinematics (BG-09) AND the start's class
  (`_start_admit`), at the switch to AUTO and at the start itself. A switch
  to MANUAL from an MDI that started since the snapshot would abort it
  (emcTaskSetMode → emcTaskAbort), and a homing or a move since then must
  meet no switch. The start guard's skip-flag clear is part of the start
  (BG-32): a running interpreter by a current read refuses before its switch
  to MDI, and its switch and its `#3116=0` MDI line are admitted at their
  writes (`_interp_idle_refusal`, also on `_apply_probe_vars`' MDI half); a
  refusal leaves the flag unknown. One gap named: the var-file half of the
  clear precedes the switch — a start inside that wait leaves the file
  written and the flag unknown (the file is read only at LinuxCNC's start).
  The resume from a real pause is no start from idle and takes none of this.
  **Boundary at D's agreement (R218), closed in package E:** the other
  handlers with their own switch refused a running AUTO / MDI only on a
  fresh poll before the queue; since E every `set_mode` write is admitted in
  its thread only onto an interpreter KNOWN idle, and the jog stops send no
  switch at all (see package E). The display may
  still lag a poll (a moment too strict or too open); the commands above
  never act on it. A write refused at its admit raises `_WriteRefused` (a
  PermissionError: the dispatcher's reply says why). Two controller reads,
  two strictnesses:

  | Helper | Used by | A field the poll lacks | Why |
  |---|---|---|---|
  | `_controller_gate_refusal` | `set_mode`, the manual spindle, Home / Unhome, Cycle Start / Step from idle, and since the admission package stage 1 → Zero, the frame choice, the compensation, Resume, Step in a pause, the feature jobs — before the queue and at each write | unknown → the gate refuses; never the snapshot's (the reader fields: unknown without a fresh snapshot of the LIVE connection) | the gateway's own switch must not act on an old favourable value (R216 / R217); the deciding fields neither (R647, R682–R686) |
  | `_controller_capture_state` | G30 Capture's take-over | interp: the snapshot's; frame and motion: unknown | agreed R25–R27 (OP-I02): the frame and the standstill decide what the numbers mean |

  The touch-off decides on `_controller_read` too (3b-2, Codex R747
  MT-I202): before the switch's queue, in the switch's write thread and at
  the last write (G10 L20 or the plane remap), ONE read judges the keypad's
  expectation, the route of the REAL axes, the held route and fixture, the
  coordinate admission's comparison on the same STAT copy (at the last
  write) and the class — no fallback on the published value (until then
  `_controller_touchoff_state` kept the snapshot's fixture after a failed
  poll, and the target and the class were two reads).

  A start's class goes with its FIRST write (3b-2, Codex R747 MT-I203 and
  the same gap found after it): with `#3116` unknown that is the start
  guard's switch and clear, else the toolsetter sync, the run-from-line
  values or the line itself — `_start_guard(admit=)` and
  `_toolsetter_sync(…, admit)` take the start's class (`ready` for the MDI
  line, `_start_admit("run")`, the step's) before their own idle and basis
  terms; refused there, the flag stays unknown and the reply names the
  refusal. The MDI line checks `ready` on the loop, at its switch and at the
  line. A macro binds its class and FRAME to the checked revision before the
  guard and compares under the source lock.
  The automatic coordinate read before a Cycle Start or Step on an open
  basis, and the touch-off's pre-read, carry their caller's class to the
  forced switch and to EVERY `;py,` line (`_coord_read_attempt(admit=)`,
  Codex R748 MT-I207): a machine unhomed between two lines sends no further
  one. A read that FOLLOWS a write of its own (`touchoff_after`,
  `_wcs_read_back`) has no class: its right is the follow-up's, and it waits
  for the rest below.

  ONE image per write decision (3b-2 B, Codex R748 MT-I206): from a non-stop
  write's admission to its booking the write thread's status is HELD
  (`_WriteStatus.hold`, in `_cmd_blocking`) — the first poll of the window
  is the decision's image, every later poll reads it (a failed one stays
  unread), and the window has ONE reader snapshot (`_reader_fresh_snapshot`
  → `hal_snapshot`). The class, the target, the idle term, the write's right
  and the booking (`_coord_op_context`) judge the same image; it is released
  after the booking: `began` records the write's begin as late as it can (a
  load's file before its open, R701 MT-I150), the call and its proof read
  anew. The class read
  one poll and the idle term another: a write went out with `ok: true` after
  a poll had shown the machine unhomed. A stop keeps its own path; a change
  after the last read stays the limit. The tool load (`_send_tool_load`)
  reads the file's bytes BESIDE the lock (3b-3) and only then decides the
  whole admission and the comparison in its window, on a poll after that
  read (Codex R491 MT-I47).
  NOTHING WAITS between the image and the write (Codex R749 MT-I208/209).
  The claim made here at 344258dc — an instrumented run "found no other
  decision that needs a newer read, with no controller I/O between" — was
  wrong: that run recorded only the status reads a window answered, not the
  waits between them. Two kinds aged the image: the store's lock (a start's
  toolsetter basis read the INI's NAME through the write's own channel —
  which took the image — and then waited while another client saved;
  Cycle Start and Step went out `ok: true` after the interpreter had left
  IDLE or homing was lost; since Codex R819 only the switches' read may wait
  there) and an INI read (the declared unit read last; a
  declaration that cannot be read, read again inside `_controller_read`
  after its poll — a mode switch or an MDI line went out on the older
  image). The rule now:
  - the instance's constants (INI path, joints, axis mask, kinematics type)
    come from the Link's SHARED status (`_link_const`) — a config read
    never takes the image;
  - the Link's config facts (the policy's declaration facts, the
    axis→joint mapping, the servo period, the coordinate booking's INI
    facts) are read in the write's thread BEFORE its window
    (`_write_prework`) and kept per Link (an INI without a declaration too:
    `_NO_KINS_DECL`) — and before the write compares its Link: they may
    wait, and a write without an admission (Machine Off, a coolant off)
    compares it only once;
  - `_controller_read` takes the declaration facts ONCE, ABOVE its poll,
    and its refusal path reuses them (`_ControllerRead.facts`) — the second
    read after the poll was an older hole (since admission stage 1);
  - a decision's own reads that may wait come FIRST — the basis, the
    switches, the calibration record (the store), the declared unit (the
    INI) — each reason reported in its old place (the job admission, the
    calibration's machine step, `set_params`, the toolsetter sync's chunks,
    run from line's values). The calibration step no longer reads the
    switch again at its end: a save refuses to change it while a command
    runs (`_features_change_refusal`).
  - an INI answers ONCE per write and question (`_ini_open` → `_WriteIni`,
    kept on the write's `_WriteStatus`), its exception too: what the
    prework could not read stays unread for this write's whole decision —
    closed or conservative as before, no new permission — and the next
    write asks the file anew. At b2e05580 an INI that did not open was
    opened again behind the image, five times per start or step
    (`_program_start_refusal` polls before `_controller_read`), twice per
    jog (Codex R750 MT-I209);
  - the trace's output is HELD in the writing thread (`lcnc_trace.
    hold_output`) from before the admission until the call is out and booked
    — a stop's too, and a HAL message's: each record keeps the time it was
    emitted and all are written, in their order, on every way out. The
    booking's `coord.booked` waited up to 20 ms for the log's file lock
    between the last check and the call (Codex R750 MT-I211). In the file a
    held record can stand behind a later one of another thread (sort by
    `t_wall_ns`; the processes already interleave so); a process that dies
    inside the call loses the records of that one write.
  Held by the suite's tripwire (`link_fixture.AGED_WAITS`, failed in
  conftest): a store method, a file open of the ONE INI opener
  (`_ini_file`, its find/findall), `open()` or the log's lock in a write's
  thread after its image fails the test — in an NML write to the call
  itself, past the window's release. Not counted: the tool load's table
  read before its renew, a test's own code in the window. A detector run
  with every fact cold and the INI unreadable in each write listed the
  sites (none left). Limits: a wait the tripwire does not see (a lock of another
  module, a store or file read through a test's double — a class that
  replaces `load_section` with a plain function hid run from line's
  values from it until R750) is outside it: such a path gets a test with
  a REAL store (`test_toolsetter_sync.change_at_the_read`).
  The move-off's HAL witness reads the LIVE reader (`_reader_current_now`),
  never the window's snapshot — it stays the later read that must agree
  with the image.
  A STOP reads no file on its way (Codex R750 MT-I210): with nothing of the
  INI read yet, `get_machine_limits` read it before every command, and one
  that does not open raises `linuxcnc.error` — a RuntimeError, past the
  OSError caught there: Abort, E-Stop and Machine Off ended before their
  write (since issue #27). `_declared_var_numbers` takes every exception as
  unread. A stop's payload is read against the cached limits, else against
  the axis count in the Link's shared status (`_stop_limits`); its gate gets
  the declaration facts unread (`_NO_DECL_FACTS` — no stop's gate asks one,
  pinned over every combination); its booking takes the kept coordinate
  facts, else the conservative ones (`_coord_config_kept`). A `jog_change`
  that STARTS axes needs the INI's speed bound: with the limits not in
  memory its fault ends the gesture — the lease's axes stop first, nothing
  starts, the reply is `SPEED_LIMIT_UNREAD`, the next press reads the INI
  (Codex R751 MT-I213). A stop of a joint jog booked on a FORMER Link finds
  the joint in the new Link's own mapping, which `_publish_link` reads before
  it publishes (`_axis_joint_kept`; read inside the stop it lay behind the
  image, and a joint whose homing began meanwhile was not seen — MT-I212);
  one that could not be read is asked again by the status tick's
  `_joint_jog_facts`, and until then the stop says it did not go out and the
  jog stays booked.
  A START needs the bound known (MT-I214): `MachineLimits.unread` names the
  speeds the INI did not answer with a usable number — not the same as an INI
  that declares none — and a jog, a spindle start or run from line's spindle
  speed is refused on one. Usable is a finite number above zero
  (`_ini_ceiling`, traced `ini.ceiling_unusable`; Codex R752 MT-I215: "-7"
  turned a jog of +50 into −7, "bad" / "NaN" / "inf" let it out unbounded).
  That includes a value with a comment behind it ("100 # mm/s"): LinuxCNC
  hands the whole line out, an INI comment stands on its own line. A bound is
  kept as soon as it is answered — a later read that fails takes none of it
  back (MT-I216) — and bounds that contradict each other (`lo > hi`) refuse
  instead of clamping. The overrides and the maximum velocity are not refused
  on an unread bound: they start nothing, and lowering one must stay
  possible; an unusable override ceiling falls back to the documented one.
  Machine Off is no stop of the queue; it may read, and goes out
  whatever the answer (`test_stop_order.test_none_of_them_asks_a_file`).
  A HAL message admitted in its thread (`_admitted_hal_call`: the
  compensation, its method, the M6 confirmation) holds the same window from
  its admission to its right; the message reads anew.

  THE CONTROLLER AT REST (3b-2 A, Codex R715–R750). An MDI line, a parameter
  synch and a mode switch go out only to a controller at REST, judged in the
  write's thread on the decision's one image (`_rest_refusal` in
  `_cmd_blocking`, pure rule `gateway_util.controller_rest_refusal`), in
  ADDITION to the command's class and whatever the caller:
  - `STAT.state` is DONE, the interpreter IDLE, no MDI line waits
    (`queued_mdi_commands` 0) and the echo has reached the last command
    written on this Link — all in the same image. IDLE alone proves nothing:
    a queued line waits at IDLE, and one handed on is counted 0 a cycle
    before it runs (`emctaskmain.cc`). A switch and a synch also need the
    machine standing and no joint homing.
  - An ERROR refuses whatever the rest shows — "Controller error — choose
    Manual, then retry". The mark stays until task reads a new command, and
    a line held behind it can still run; a switch the gateway sent by itself
    cleared the mark and dropped or released that line unseen (R748
    MT748-01, measured). While a homed joint is commanded outside its soft limit
    motion raises the error anew every cycle (`control.c`), and no choice of
    Manual clears it: "Outside a soft limit — jog back inside, then retry"
    (`_held_by_a_limit`). Work under way or waiting: "Controller busy — try
    again"; a field not read: "Controller state unknown — try again".
  - ONE thing is waited for, BEFORE the command begins and without a lock
    (`_begins`: `_settings_first`, then `_rest_first`; `controller_settling`): the
    command written just before is not through — interpreter IDLE, no line
    waiting, no error, but task still at it or the echo not reached. At most
    `REST_SETTLE_S` 1 s; a stop — or what switches off — that comes meanwhile,
    of any connection, ends it and the command does not begin: the older
    places go out of `_settling` at its RECEIPT and round its own wait for the
    lock (`_settling_ends`; with a third command holding the lock the older
    one stood in line behind the stop and ran after it, Codex R757 MT-I218).
    What the same page sent behind the waiting command before that stop begins
    no more either, whether it needs the rest or not (`ClientState.passed_by`):
    held up by the waiting one alone, it went out after the stop. Behind a
    command that no longer waits here but stands in the lock's line, the line's
    order holds as before (`Arrivals`): the stop stops what stood before it. A stop of the
    page itself, queued behind the command, is not held up by a wait either,
    and takes away nothing that finds the controller at rest. Measured on the VM: 3–96 ms behind a tool-table
    load, a few behind an Abort, 305 behind a probe move that touched
    nothing (task's own clean-up); without it the second of two quick commands
    was refused as busy. It decides nothing — the write asks everything
    again. Which commands: `command_policy.needs_rest` (Manual never waits).
  - A jog the gateway started is named when it is what still moves: "Jog
    still moving — release it first" (`_still_refusal`), not "busy".
  - Refused at the write means at once: nothing sent, nothing waited for. What a command
    wrote BEFORE the refusal stands and is said (a clear of all rows:
    "(N cleared)").
  - Exempt: the stops; the operator's own choice of Manual (`chosen` — the
    declared way out of an error, judged by its class `modeManual` alone: it
    ends MDI and drops lines still waiting; spindle and coolant keep
    running); and the ONE line behind the gateway's own M6 (`G43 H…` /
    `G49`, `follows`): it goes out while the change runs, but only behind
    exactly that M6 — the last command written, exactly its echo, no line
    waiting (MT717-01: a later echo is a foreign command).
  - Run from line's spindle start asks for the rest too (`at_rest`, both
    paths): with the task in MANUAL it is the start's first effect and
    cleared the error its switch to AUTO was to find (R749 MT749-01).
    AUTO_RUN itself is not in the rule: its proof is the start's own.
    Its sequence waits for the same rest between its steps
    (`_rfl_wait_interp_idle`): the interpreter reads IDLE a cycle before task
    is through, and an error there ends the sequence — seen once is enough,
    though DONE follows; a field not read proves no completion either, and
    the skip flag stays unknown (R757 MT-I219).
  - A calibration at an error is refused before its drain proof and its run
    number (Q748-1; it used to clear the error by a forced switch).
  Nobody clears an error automatically, not even that of the gateway's own
  line (Q749-4: a controller seen at ERROR, IDLE, queue 0 went back to
  waiting).

  RUN FROM LINE'S SPINDLE DOES NOT RUN ON ALONE (3b-2 C, plan v13 C.1–C.7,
  `rfl_spindle.py`, pure). Run from line starts the spindle itself and hands
  it over with its AUTO start; whatever ended it between the two left a
  spindle nobody owned.
  - One last step for both paths (`_rfl_start_run`): the spindle and AUTO
    under ONE hold of `_cmd_lock`, the switch to MANUAL, the spindle, the
    switch to AUTO and the start each admitted on the start's class; the
    start question is asked again BEFORE the spindle (`_start_before_spindle`).
    No program without LinuxCNC's DONE for the spindle start (Codex R757
    MT-I220): an ERROR ("Spindle start failed — program not started") is not
    taken back by a DONE seen later, no answer within 2 s is none ("Spindle
    start not confirmed — program not started"). A stop that comes meanwhile
    — in line for this very lock, or, on the direct path, sent by the starting
    page itself after the start and so in its queue behind it (`_stop_behind`)
    — leaves the spindle standing, or ends the wait at its next slice,
    and no program starts past it ("Not done — a stop came after it"). It is
    asked first and last in the thread of EVERY write up to AUTO_RUN's: one that came at the
    switch to AUTO or at the run record found the program owning the spindle
    and was refused (R758 MT-I223). The program file of the early start
    question is read with the lock's door open (`CommandLock.lent`): a stop
    goes out meanwhile, and a guest already gone again still ends the start
    (`Arrivals.passed`; R758 MT-I227).
  - The RECORD opens before the spindle's write, in the write's thread (Link,
    direction, speed, whether the spindle stood on the admission's image) and
    does not belong to the handler: a cancel, a disarm, a lost connection end
    the handler, not the record. Proven not sent (a refusal before the call,
    `_NotSent`) withdraws it; a call that did not come back is "unclear".
  - It ENDS only by what was SEEN on its own Link — never by a write, an echo
    or a second poll, since task echoes a command over an old spindle field
    too (MT716-03): the own direction running and a later image showing it
    off; or `motion.traj.enabled` seen falling with `enabled` 0 and
    `direction` 0 in the SAME image; or the own AUTO start confirmed: the
    program running with exactly its serial echoed, or a later one while
    nothing that may start a program went out since (R758 MT-I225: a later
    program confirmed an older start). The number is read again behind the
    program's fields: one that changed proves nothing (R759). An image is taken in the poller's
    thread behind each status poll (`StatusRuntime.on_poll`), on a channel
    only that thread polls (`Link.watch_status`, polled only while a record is
    open): from the shared one the power of one poll stood beside the spindle
    of the next and ended a record (R760 MT-I230). It is bracketed by the time
    before its poll and after its last field; one begun before the newest judged image ended
    proves no order and is skipped. An ERROR to the start ends nothing: it
    proves neither that nothing came nor that the next image is fresh (R758
    MT-I224) — such a record stays, and is said, like any other.
  - LEFT without an owner, it is switched off by ONE job of the stop lane
    (`rfl_spindle_off`): bound to its record, never joined, no origin, no
    arrival's effects on other commands: a stop's place at the lock
    (`stop(errand=True)`), not a stop's turn — nobody asked for it, so it ends
    no waiting command and no start of any page (R758 MT-I228). Its thread reads one image and
    writes only when the spindle stood before, the start went out, the own
    direction is seen running, no write that may take the spindle went out
    since (a counter per Link over every spindle command, MDI line and
    program start / step / resume, whoever sent it — not the `#3116=0` clear
    and the read job's lines), the Link is the same and `spindleStop` is open.
    No arm: it is a stop. The job is handed over once the direction was seen,
    so the lane never waits; with no page connected the status poller, idle
    otherwise, takes this one look until then (`_watch_without_a_page`; the
    last page closed during the start and the job lapsed, R761 MT-I231); past
    `GRACE_S` (1.5 s) it is given up, seen meanwhile or not (R758 MT-I226: a gateway that stood still sent it late).
    The skip flag's clear waits for it — its MDI line would close the class.
  - What stays open is SAID on every screen after the same 1.5 s:
    `rfl_spindle_open` on the status envelope, in the page ONE plain message
    per rise ("Run from line: the spindle may still be running — check it";
    no banner — operator 2026-12-22, an edge case). A spindle never seen
    running keeps the flag through a Spindle Stop until the machine is
    switched off (R718, by intent). A foreign writer beside the gateway (halui) is caught by the
    job's own image only.

  MANUAL CHOSEN AGAIN. In MANUAL the plain choice writes nothing (same
  mode), so an error there had no way out. `{cmd: "set_mode", mode: 1,
  reselect: true}` is a job of its own (`_reselect_manual`): before the
  queue and at the write the controller must show MANUAL with an ERROR, else
  "Mode changed meanwhile — choose again" and nothing is written — from MDI
  the same switch would drop a waiting line. From joint mode with every
  joint homed task goes back to teleop: `_teleop_return_refusal` decides on
  the same image; joint mode with the homing NOT READ refuses (R757 MT-I221).
  The status carries `controller_error` (true / false /
  null = not read); the client sends `reselect` only while it is true.

  WHAT NOBODY ASKED FOR JUST NOW — the toolsetter read-back, the
  reserved-fixture heal, the read-backs behind a write — does not begin
  without that rest and a standing machine (`_due_refusal`, on the tick's
  status, before any lock); it stays due. The run-from-line flag's clear
  (`#3116=0`) is a single job instead: it waits for the rest at most 10 s,
  the deadline holds to the write's begin, and past it the flag stays
  unknown — the next start clears it first.

  Power is the stricter of the poll and the snapshot (which carries the HAL
  safety chain); a failed poll refuses ("Machine status not read — try
  again"). The interpreter, homed and homing derivations are ONE pure rule
  for the snapshot and the current read (`status_runtime.interp_terms`,
  `homed_of`, `homing_active_of`).

### Package E — jogging before homing, the jog-stop contract, every mode write onto an idle interpreter (button gates BG-07; Codex R218; operator E1–E3)

- *The stop contract* (Codex R218): `jog_stop`, `jog_stop_multi` and the
  disarm stop (`_jog_stop_for_client`) send `JOG_STOP` in whatever mode task
  is in — no switch to MANUAL. Task 2.9.4 issues a jog stop in MANUAL, in
  MDI whatever the interpreter does, and in AUTO idle (emctaskmain.cc,
  `allow_while_idle_type`); in joint mode it stops only that joint's free
  planner, never a coordinated move (motion command.c `EMCMOT_JOG_ABORT`; it
  does cancel that joint's homing, as before). The old switch could abort a
  fresh MDI, and refused it would have suppressed the stop. Each jog is
  booked with the (joint flag, CMD.jog index) it was STARTED with
  (`_jogs`, jog_book.py), the stop addresses exactly that (`_send_jog_stop`), and
  the jog counts as stopped only once its stop was written — a failed write
  keeps it booked and the reply says so; the others are still stopped. A
  written stop says that LinuxCNC was told, not that the axis stands.
- *Nothing left to stop* (admission package stage 3b, Codex R711 MT711-03):
  one place decides it for every jog stop — the operator's, a disarm's, a
  lease's, a cut start's, the move-off's fence —, in the write's own thread on
  a poll taken there (`_jog_over`): the machine off; AUTO with the interpreter
  READING, PAUSED or WAITING; for a joint jog its own joint homing. Then
  nothing is sent (`jog.stop_not_needed`) and the booking goes. Everything
  else is stopped: AUTO with an interpreter state that is unread or unknown
  (it used to answer ok with nothing sent), and a controller that cannot be
  read at all (the stop used to fail there before it was written). The image decides as it is read: one that task no longer
  renews cannot be told from a current one.
- *Homing starts with no jog booked* (R711 MT711-02): a step stays booked once
  it has run, and its late stop cancelled the homing of that joint. So Home
  and Home All first stop every jog still booked — its booking goes with that
  — and then write the homing; a stop that cannot go out holds the homing back
  ("Jog stop not sent — press Abort, then Home"). An Abort that was written
  ends every booking: task stops each joint's jog and motion the planners of
  the mode it is in. The lease of a stick another screen still holds lives on,
  as after any stop: its next speed asks the jog's gate, which is closed once
  the homing shows. What is left: a homing begun by ANOTHER program over a joint whose step is still
  booked here is seen by the joint's homing flag; with the controller unread
  at that moment the stop goes out and may cancel it.
- *Every mode write onto an idle interpreter* (closes D's boundary):
  `set_mode` admits each switch in its write thread after the caller's own
  admit (whose reason is the more specific one) only onto an interpreter
  KNOWN idle (`_interp_idle_refusal`) — a switch aborts a running MDI or
  program, and every caller switches from idle. A refusal raises
  `_WriteRefused`; the background fixture heal and the RFL sequence catch it
  as a failure, the handlers reply with the reason.
- *Jogging before homing* (BG-07; operator E1/E2, 2026-10-28):
  `[DISPLAY] WEBUI_JOINT_JOG_BEFORE_HOMING = 1` (exactly "1", default off,
  an invalid value traced) opens `jog` before homing:
  `jog = base + idle + (homed OR joint_jog_before_homing)`. Which joint an
  axis moves comes from a DECLARED joint order — `[DISPLAY]
  WEBUI_JOINT_AXES` (each joint's letter in joint order), else trivkins'
  `coordinates=`; never the axis-list index guessed as a joint number
  (`gateway_util.joint_jog_map`, pure). A letter two joints carry (a gantry)
  is closed, as is an axis without a joint or a `[JOINT_n] MAX_VELOCITY`; a
  count or letter mismatch closes the whole map. Unhomed jog limits are
  `pos ± full travel` (motion `refresh_jog_limits`): only the limit switches
  protect — so the speed is capped at `WEBUI_JOINT_JOG_MAX_FRACTION`
  (default 0.1; 0 < f ≤ 1, an invalid value switches the jog OFF) × the
  joint's MAX_VELOCITY, sign kept, traced `jog.capped`. Partially homed is
  before homing (joint mode; the cap on every joint — over-strict for the
  homed ones, which their soft limits protect). The four jog commands share
  `_start_jogs`: the `jog` class on a current read before the queue and
  inside every write's thread (the switch and each jog); a closed axis
  refuses the whole command, nothing sent. Each write also holds the homing
  state the command was PREPARED under — its target, gantry closure and cap
  belong to it (Codex R219 BG-33): homed or not changed since (an unread
  state counts as not homed), the write refuses "Homing state changed — jog
  again", for every axis of a multi-jog too. A jog is booked in the write's
  own thread right after `CMD.jog` returned (`_cmd_blocking`'s `written`),
  so a cancel during the write — a disconnect — never loses it and the
  disconnect stop reaches it (BG-34); a refused or failed write books
  nothing. `_cmd_blocking` waits for its write's END through every cancel,
  a second one too (the abort preemption, then the disconnect — Codex
  R220): the command lock, and with it the disconnect stop, comes only after
  the write and its booking (`_thread_to_end(on_cancel=)`). No NEW jog while homing runs: `jog` requires the homing state
  known and no joint homing (BG-35; motion rejects a jog then, command.c
  v2.9.4:785/853, and a booked jog's stop would cancel the homing); the
  stops stay open. `_jog_axis_arg` uses the
  declared order for any joint jog (also the homed beyond-limit one);
  without a declaration index = joint stays — true on every shipped
  profile.
- *The client* (operator E3 as revised 2026-10-28): `jointJog.ts` reads
  `viewer_init.ini_config.joint_jog`; the strip dims a closed axis and every
  diagonal that moves it with the gateway's reason, and its head says
  "Joint jog — no soft limits · max 10 %" in its own line (cut with an
  ellipsis in the narrow portrait strip, the whole in the title). The
  buttons keep their axis letters — the operator dropped joint names on the
  buttons ("J2·Z+" widened the Z and rotary buttons; no other UI names them
  there). The keyboard and the gamepad refuse a closed axis by the same
  rule (`jogAxisRefusal`); a stop is never refused. **Package F (operator
  2026-10-28):** each jog button marks the joint it moves in its corner
  ("J0", the global `.cornerLabel`, `jogAxisJoint`; aria-hidden — the name
  stays the axis, the button's description says "Joint 0" for assistive
  technology, Codex R222 BG-37), never changing its size; AXIS and gmoccapy name the
  joints by number before homing too. Before homing every direction button
  jogs in amber (the `warn` variant; red stays the stops'), and the
  diagonals are closed: a multi-jog starts two joints at once — no single
  joint, like a coordinated move — so the gateway refuses it there
  ("Diagonal jog after Home All", after each axis' own closure) and the
  strip dims the four diagonals with that reason (`jogDiagonalRefusal`).
  Two keys or a slanted stick still start two separate jogs, each capped —
  as in AXIS and gmoccapy (neither has diagonals in joint mode, neither
  blocks simultaneous jogs; Probe Basic sends axis jogs only).
- *Named limits*: no gantry sim config exists — the gantry closure is
  proven by the pure map's tests only.

### The jog lease (plan P1b, machine day 2026-11-21; Codex R418–R426; operator Q423-1)

- *Why*: a continuous jog ended only by its `jog_stop`, which the page's MAIN
  thread sends at the release; main-thread stalls of 0.5–1.6 s were measured on
  the operator's panel. The heartbeat comes from the worker and keeps beating
  through a stall — it proves the connection, not the input (Codex R399).
- *The lease* (`lcnc-gateway/jog_lease.py`, pure; `lcnc-webui/src/jogLease.ts`):
  one per input GESTURE — a pointer on a jog button, a held key, a stick or a
  D-pad direction from leaving rest to returning; speed changes and reversals
  inside it keep its id. Ids only grow in a page's life; on a connection an id
  at or below the highest begun that is not alive is dead (never revived).
  `jog_cont` / `jog_cont_multi` carry `lease` (optional: a script without one
  keeps the jog-until-stop contract, traced `jog.cont_without_lease`).
- *Deadline*: anchored at the READER's receipt of the start / change frame
  (`_receive_jog_lease`, before the queue) to `t + JOG_LEASE_TTL_S` (500 ms,
  Q423-1); `jog_renew {ids}` is a reader frame (no handler, queue or lock;
  answered only for a dead id, `jog_lease_expired {late_renewal}`) that the
  page sends every `RENEW_MS` (100 ms) from its main thread only — never the
  worker. A renewal or a frame of a lease past its deadline revives nothing.
  At 3000 mm/min 500 ms are 25 mm of travel; the real overrun after a page
  stops renewing is larger (transport, the stop's processing, deceleration)
  and is the sim probe's to measure, never a promise.
- *Bound to the picture the operator sees* (status truth S4b, 2026-12-25;
  Codex R807, R810–R812): every start, change and renewal of a lease names
  `shown` — `trip_basis.gen` of the status the page has ADOPTED. The gateway
  keeps, per connection, the last 64 numbers it sent with their poll time,
  the visibility epoch and the Link (`ShownStatuses`, noted before the send's
  await), and looks the number up at the frame's RECEIPT. Only a number newer
  than the lease's last moves the deadline, to `min(receipt + TTL, that
  status' poll + SHOWN_LIMIT_S)`; the same one again moves nothing and ends
  nothing; a missing, unknown or foreign one starts nothing ("Position display
  not current — press again", `jog.not_shown`), and a `jog_change` without a
  valid one writes its stops and starts nothing. Why the page cannot judge
  this alone: frames that wait in the network reach it fresh, one after the
  other; only the gateway's clock knows when they were polled. A script's
  leased jog names the number too (`trip_basis.gen` of its newest frame); one
  without a lease keeps jog-until-stop. What is promised is the end of the
  right to write, never the standstill: the stop's processing and the
  deceleration come after it. `jog.lease_end` and `jog.lease_expired` carry
  what was left (`least_left_ms`, `oldest_shown_ms`, `renewals`, `repeats`).
  With the adaptive poll the status is read five times a second at rest: a
  jog's first frame ends that rest (`_end_idle_rest`), and while a lease is
  listed the poll and the sends keep the full rate — else up to 0.2 s of the
  500 ms pass before a newer picture can exist.
- *Every write*: `_lease_write_refusal` at the handler start and inside each
  write's thread (`_start_jogs`' admit — the switch to MANUAL, each jog):
  the deadline ahead NOW (the deadline decides, never whether the timer ran),
  nothing ended it, and its controller Link still the published one
  (`JOG_LEASE_FOREIGN_LINK`). A multi-jog whose lease dies between its writes
  stops everything the lease owns at once and answers `expired`.
- *A refused start ends its gesture in the gateway* (admission package stage
  2 B, Codex R682 MT682-01, R693 MT693-03): whatever refused a `jog_cont`,
  `jog_cont_multi` or `jog_change` that names a lease — the gate, the arm, the
  switch, the payload, the class or the choice at its write, the channel, an
  exception nobody expected (a cancel is no refusal) —,
  `handle_command` ends that lease under the SAME `_cmd_lock`
  (`_end_refused_start`) and stops every axis it still owns: a change already
  queued behind it starts nothing (it started the opposite way after the first
  way had been refused). Its failed stops and the command's own are ONE answer
  (`stop_failed`), each tried and said once. A start the full queue dropped
  (or the reader could not queue) never reaches the handler: the reader ends
  the lease, its timer stops what it owns — as it does when the controller
  cannot even be asked in the handler: the reply keeps its reason and the
  stop stays owed. A step and a start without a lease end nothing; a cancelled start
  is no refusal. A start under `jog_change` is an ordinary write: the stop
  class covers its stop half alone (2 A, MT683-04 — the start half went past
  the message reader's admission and the soft-limit fence).
- *Ownership* (Codex R425 MT425-01, R427 MT-I09): `_jogs.rows[axis]` is
  (joint flag, CMD.jog index, owner, generation, the controller Link the jog
  was WRITTEN through) — owner (conn_key, lease id), None for a jog without a
  lease or a step. A lease's stop — its expiry (`_expire_jog_lease`), its end
  (`jog_lease_end`), a change's stop half, the partial-failure cleanup —
  goes through `_stop_owned_axes`: only an axis whose row still carries that
  lease AND that Link, read after `_cmd_lock` and checked again in the
  write's thread (`_send_jog_stop(owner=…)`, `JOG_STOP_NOT_OWNED`,
  `JOG_STOP_LINK_CHANGED` — through a replacement Link, even of the same
  instance, nothing is written, the booking stays and the stop is said to
  have failed); a named axis another
  gesture took, or nobody owns, is traced `jog.lease_stop_not_owned` and left.
  The operator's own stops (`jog_stop`, `jog_stop_multi`) and the disarm stop
  stop an axis whoever wrote it. A failed lease stop keeps the
  booking and says so (`stop_failed`, "Jog stop failed — press E-Stop if it
  still moves") ONCE per lease and axis (Codex R428): the reply that met it
  says it — a multi-jog's cleanup too, never hidden behind "page delayed"
  (MT-I11; the page shows it first, in the message center). The failure is
  remembered on exactly that BOOKING (`_jogs.failed`: axis → owner and
  generation) for as long as it stands — no lease-bound stop (end, expiry,
  a change's stop half, even after the lease was forgotten) tries it again
  (`reported`); a new write of the axis is a new generation and owes its
  own stop; an operator's stop reaches it and ends the memory (Codex R429
  MT-I08 rest, MT-I14). A reported failure also ENDS its lease
  (`ended_by: stop_failed`): nothing more starts or renews under it, its
  other owed stops stay on its timer. An expiry already waiting for the lock
  when the lease was settled writes and says nothing (R428). Without a Link nothing can be written:
  the owned axes are `failed` (the HAL chain owns the motion).
- *Expiry*: one `call_later` timer per lease at its deadline, re-armed for
  what a renewal added; past the deadline the lease is dead and
  `_expire_jog_lease` stops its owned axes under `_cmd_lock` (behind a write
  in progress), traces `jog.lease_expired` (late_ms, renewals, age) and sends
  the owning connection `jog_lease_expired {id, axes, stop_failed}`. A fault
  of the expiry itself ends the debt too: what the lease still owes
  (`_lease_axes`: owned, its failure not yet said) is `failed`, marked and
  said this once (`jog.lease_stop_not_tried` — no write was tried), so the
  gesture's late end neither tries nor says it again (Codex R695 MT-I146). Skipped while the gateway shuts down.
- *A change* is ONE command (`jog_change {lease, stop, axes}`): the owned
  stops first, then the new jogs under the same lease — each admitted like
  `jog_cont` (arm, AUTO / MDI running, the gamepad switch for `via`, the jog
  class, the lease at every write). Dead lease: the stops only, `expired`.
  `jog_change` and `jog_lease_end` are stop-class (`STOP_COMMANDS`, gate
  `always`, the 4× queue headroom, never debounced, never superseded): a
  payload fault WIDENS — a faulted change becomes its lease's end, a faulted
  end ends every lease of the connection.
- *Endings in the gateway*: `jog_lease_end` (marked ended at receipt — a start
  of it still queued is refused at its write); abort / E-Stop end EVERY
  connection's leases at receipt (a change queued keeps its stop half,
  starts nothing); a disarm (explicit, hb-stall, link loss) ends them; the
  connection's end ends them in the step that DECIDES it
  (`_connection_ends`, before its close is awaited; Codex R689 MT-I143): a
  change queued, in flight or read during the close writes its stop half
  only, no renewal keeps a jog alive through it, and the reader begins no
  new lease (`client.ending`). The lease is the LAST term of every write of a
  leased start (`_write_lease`, read by `_cmd_blocking` in the write's thread
  after the whole admission and before anything is reserved; Codex R690): the
  switch to MANUAL, the teleop switch, each jog, the move-off — an end
  decided while that admission reads writes nothing more. A stop stands under
  no lease. ENDED IS NOT SETTLED (Codex R427 MT-I08): an end stops
  new starts at once, but the lease stays listed WITH its timer (`ended_by`
  names the path) until the stop of the path that ended it ran — the end
  handler's own stop, an abort / E-Stop written, a client jog stop that left
  no booking naming it (`_settle_lease`, `_settle_leases_ended_by`). An end
  refused by a full queue, dropped with a closed connection or still waiting
  settles nothing: at the deadline the timer stops what the lease still owns
  (the page is told with the end's `reason`). A reported write failure
  settles (no silent retry); the disconnect keeps the leases listed and drops
  only the connection's id floor.
- *The page*: a lease that ended from outside (expired, refused or
  unanswered start — `watchLeaseReply`, `REPLY_MS` 3 s —, the connection)
  leaves its gesture SPENT until its source's own end: the pointer until its
  pointerup (the reason as the button's hint), a key until its keyup (the
  reason in the message center), a stick until rest, a D-pad direction until
  released (a start needs a new press). An explicit stop (the pad's Stop,
  Escape / E-Stop, App's stop of every jog, the dead man, a closed gate) ends
  every lease (`endAllLeases`). The gamepad keeps ONE owner per stick (left:
  X/Y, right: Z); per poll the releases, the rests and the dead man go
  before any start.
- *Guards*: `test_jog_lease.py` (the table), `test_jog_lease_gateway.py`
  (handlers on a recording CMD; the WebSocket level on real time with the
  real 500 ms), `jogLease.test.ts`, `useGamepad.test.ts` (the owners),
  `jog-lease.spec.ts` (the page: renewals from the main thread — none while
  it is blocked, the worker's heartbeat goes on —, the ends, the feedback;
  the mock's expiry notice is an IMITATION and proves no stop). Owed: the sim
  probe (a real page, the main thread blocked while a jog is held: deadline,
  JOG_STOP and standstill observed separately) and twp-buttons.

### An old status decides nothing (status truth stage 1, plan v5, Codex R805–R807)

The page's rule, beside the gateway's own gates (which judge every command on their own state whatever the page says):

| Shown status is old | What happens |
|---|---|
| Abort, E-Stop, Pause, Spindle Stop, a jog's end | go out; open at the control too (`applyClientOverlay`'s `stale` opens `STOP_GATES`), the gateway judges |
| Power | reads "Power off", its Gate is `armed` — `safety` would open Power on; a press never switches on |
| E-Stop key | the E-Stop, never the Reset |
| a jog | no start; a held one ends at its next renewal (`jog_lease_end`) |
| everything that acts | not sent: "Status not current — wait" |

"Old" is asked, not remembered: `statusValidNow()` at the press and in `send()`. A key held over a gap acts on no side of it (`statusRun`). The jog's own rule — the figures of every axis of the lease — is in frontend-modules, `jogEvidence.ts` and `jogLease.ts`.

### Switchable suite functions (settings split package 3, plan R335–R337)

A machine section `features` (`lcnc-gateway/features.py`, the client's
`features.ts`): probing, toolsetter, surfaceMap, camera, macros, gamepad —
each ON unless the server holds it OFF. Off is the suite's OPERATING
function (operator OP2): its controls leave the UI, and the gateway refuses
what it would start. Free MDI, programs, the remaps and other LinuxCNC
clients are general NC paths, never searched for an M600 or an O-call — the
named exception, an older page's `mdi` with `vars` included (R336).

- **What a switch refuses** (`_command_feature_refusal`, at the dispatch,
  under `_cmd_lock`): the recognisable jobs (`features.COMMAND_FEATURES` —
  `probe_run`, `surface_scan_run`, `set_compensation_method`, `tool_measure`,
  `tool_unload_measure`, `run_macro`), a parameter write by its purposes
  (`set_params {sets: {purpose: vars}}`: probe / surface / toolsetter — each
  set its purpose's own, a number two sets share one value, every purpose's
  switch on — else refused whole before the first write; several purposes are
  ONE command, so an abort preempts all of it — Codex R344 SS-I10), the compensation
  switched ON (OFF is always admitted), run from line's pre-measurement
  (`auto_run` with `pre_tool`), and every command the gamepad sends
  (`via: "gamepad"` — the key is not R336's `source`: `auto_run.source` is the
  program text's fingerprint) but its stops (`_WS_STOP_CMDS`). The routes
  (`features.ROUTE_FEATURES`): the macro writes at their commit
  (`_macro_write_gate`), the camera's stream and status — every open stream
  ends when the switch goes off, with a next frame or without one: the
  broker's epoch ends after the features commit (`_camera_switched_off` →
  `CameraBroker.end_epoch`: waiting streams wake and end — a blocked send
  too —, the producer stops and the reader is SIGNALLED, never awaited (CAM:
  one daemon reader per slot, `camera_source.py`); the route reads the epoch
  BEFORE the switch, so a subscription in between is refused — Codex R343
  SS-I11; each stream books and releases its OWN `Subscription` token, bound
  to its epoch, so an old one ending late never counts out a newer viewer,
  and a save cancelled after its commit still runs the hook — R344, CAM v3
  §2). A program start's toolsetter sync is skipped with
  the toolsetter off (its note says `off`).
- **Checked at the write too**: a job's `admit` (each vars chunk, the mode
  switch, the line) re-reads its switch, its toolsetter basis and the idle
  interpreter — a switch that went off between the dispatch and the write
  stops the line (`test_feature_switches.TestTheJobs`).
- **The jobs**: `probe_run {routine, vars}` — the routine one of the
  subroutine path's `probe_*` files, always with its values
  (`probe_cal_reset` is not run: Reset is the gateway's own `cal_reset`, P5);
  `surface_scan_run {vars}`;
  `tool_measure {tool}` / `tool_unload_measure` — the values the SERVER's
  confirmed toolsetter section (`_toolsetter_basis`, P2), never the page's;
  not set up, nothing starts. Each carries the `#3116` clear like every
  routine the WebUI starts. The normal tool change (`tool_change`, M6 G43)
  is tool handling and stays with the toolsetter off.
- **A refused or stopped probe** (Codex R786 MT-I270): every bundled routine
  checks the probe tool BEFORE it changes anything (`probeRoutines.test.ts`
  holds the order; `probe_routines.py` the checksums). The eight angle
  routines clear the fixture's rotation while they measure and set it in
  their last line. A `probe_run` stopped in between is said once ("Probe
  stopped: rotation now 0.000°, was 17.000° — check it and the work zero",
  `_probe_turn_decide`, OPERATOR_DISPLAY). Judged by what the routine LEFT,
  never by how it ended (Codex R787 MT-I272…274): the rotation at 0 where it
  was not. So a stop needs no hook — ours, another UI's, an open safety
  chain, a search that met nothing (its error is gone a cycle later) — and
  the action's outcome plays no part. With Auto Zero and Set Rotation on, 0
  may be the measured angle: the same line then wrote X and Y. Changed, they
  prove it, nothing is said; unchanged they prove nothing (that zero may have
  stood there already), and only the change is said ("After the probe:
  rotation now …", R788 MT-I277). The record begins with the CALL's own
  write. The first status begun after it that shows the controller idle and
  through with it decides — or, before that, our next write, on the image
  that admits it (`_cmd_blocking`): its effect is never taken for the
  probe's (R788 MT-I275). In another work system than it began in nothing is
  said. The decision holds its lock without any output (MT-I276). Nothing is
  written back.
- **A change of the switches** (`_machine_state_admission`, the store's
  `admit_state(before, after)` inside its lock, the save under `_source_lock`
  — never in the WS reader, a program upload may hold that lock): the whole
  `sourceWrite` rule (an armed writer, no start claim, no run from line, no
  load, a KNOWN idle interpreter), no command holding `_cmd_lock` (a command
  reads its switch under it — one taking the lock after this read waits for
  the store and reads the new value), no jog booked, the machine standing
  (`motion_still_of`; unknown refuses); switching the surface map OFF needs
  the compensation known off on a fresh reader. The one cross-section rule
  (`features.conflict`, every machine save): the toolsetter off with tool
  change M600 is no state — a `features` save names "choose another tool
  change mode first", a `machine` save "turn the toolsetter on first".
  Nothing here sends a machine command; switching ON switches nothing on.
- **Named limits**: a command from a page older than the `via` key is not
  recognisable as the gamepad's; free MDI can start every routine a switch
  hides. The inventory's `feature` dimension holds the tables: every claim
  of a switched function has a role (switched / variant / readable / stays /
  helper), a command or route marked switched is the gateway's under that
  switch, and every one the gateway switches is claimed so
  (`functions.feature_problems`).

### The probe calibration and the probing parameters (P5, plan v6, Codex R439–R444)

- **What it replaced.** The bundled calibrations zeroed `#3032` at their start
  and wrote the new offset at their end; every page took any `cal_offset`
  message and saved its whole form. An aborted calibration left a machine
  probing with 0, a late message of run A became run B's, and a page with an
  old draft brought an old offset back.
- **The record.** The active offset is the machine section
  `probeCalibration` `{value, unit, state, rev, at, source}` — written by the
  gateway alone (`settings_store.GATEWAY_SECTIONS`, every client save refused
  "Set by Apply or Reset"). One migration per INI, one write under the
  store's lock: `probe.calOffset` with the DECLARED legacy unit (`[TRAJ]
  LINEAR_UNITS`; unreadable = unit unknown, the value goes nowhere), no finite
  old value = `state: "none"`. A client's `calOffset` is dropped on every save
  (`settings.probe_cal_offset_dropped`); the STORED one is carried over by
  every probe save (WS, HTTP, beacon: the one `save_section`, under its lock)
  while its INI has no record, and leaves the section in the migration's own
  write (Codex R470 MT-I39: a save that replaced the section before the first
  status cycle, or in a failed migration's five seconds, destroyed the
  migration's only source). It is in no client's view of the section (a beacon
  save is confirmed by an equal one).
- **A storage job belongs to its INI** (Codex R470 MT-I38). Apply, Reset and
  the migration read the Link and that Link's INI ONCE (`_CalOrigin`); the
  unit is the one THAT INI declares, the store writes exactly that key
  (`write_calibration` / `migrate_calibration(ini=)` never resolve it again and
  refuse an empty or `default` one), and the commit admits only while the Link
  is the connection and names the same INI (`_cal_origin_refusal`, after
  Apply's own run and Link check): "Connection to LinuxCNC changed — try
  again", nothing written. The migration marks only the INI it migrated; one
  whose origin went stores and marks nothing and is open again at that INI's
  next cycle (`cal.migration_refused`), a failed write after 5 s. The record is
  read for the INI it is cached under, a status frame speaks of one machine
  (record, unit and booking of one Link's INI), and a calibration run's record,
  unit, counter file and counter entry are its pinned Link's INI. No lock over
  NML: a Link lost after the admission leaves a record under the right INI.
- **`#3032` has one writer.** No page's set may carry it
  (`command_policy.GATEWAY_VARS`, every mapping; no purpose holds it). A
  probing job whose routine reads `#3032` (`probe_book.routine_reads_offset`;
  a file that is not the bundled one reads it) gets the active value from the
  record; none, no unit or another unit refuses by name. A hand-typed MDI line
  is the named exception: the booking turns unknown, the next probe writes the
  record's value again.
- **The unit.** A probing, calibration or scan job and a `set_params` of their
  purposes need the interpreter's program unit (`STAT.program_units`) to be the
  form's (the machine's): `_probe_unit_refusal`, at the mode switch, every
  chunk and the call — never converted.
- **The run** (`cal_runs.py`). A token per run, reserved on the disk BEFORE
  anything is sent (`lcnc-suite-cal-runs.json` in the INI's folder, one entry
  per INI name — the shipped example keeps three profiles in one folder; a
  strict read: an integer 1 … 9 999 999 + 1, "used up" and "unreadable" are
  named refusals; fsync of file and folder). It travels `CALL [n]` → `#1` →
  `#1014` and comes back in ONE line `(DEBUG, LCNC_CAL_CANDIDATE run= value=
  axis=)`, which the poller consumes and takes only as an exact integer of its
  range (the interpreter prints `%lf`; at `#5599 = 0` it prints nothing:
  "no result was reported"). Before the reservation the DRAIN PROOF: a status
  cycle that BEGAN after the question shows the controller at rest (RCS DONE,
  idle, no queued MDI, execution done, no open start claim) and then reads the
  same Link's error channel to an actually empty poll (≤ 20 × 50 messages /
  500 ms, `status_runtime.read_errors(drain=)` — its own result field: no
  channel and a failed read give an empty list too). An interpreter error
  stays in the status until the next command (`taskPlanError`), so a
  calibration after one first sends the job's own switch to MDI — else the
  strict rest would never come. No proof: "Earlier run not settled — wait and
  calibrate again".
- **The candidate** needs, for the SAME token on the SAME Link: the written
  call, the proven start, the result, and the clean end — `controller_done`
  and then the drained channel without an error, no abort, E-Stop or power off
  booked (`note_end_of_machine`, right before those writes). Any other end
  offers nothing and says why (`stale`); the record changed since the start →
  not offered either. A new call supersedes an open candidate at its BEGIN.
- **Apply / Discard / Reset** (`cal_apply {run, value}`, `cal_discard {run}`,
  `cal_reset`): one decision under `_cal_lock` (inside `_cmd_lock`). Apply: the
  record first — admitted inside the store's lock by the connection armed NOW,
  the probing switch, the candidate, its Link and the record's revision
  (`_cal_commit_admit`; it must not call back into the store) —, then `#3032`
  through `_apply_probe_vars_detail` with its own admission. Stored = applied,
  whatever follows ("Already applied" from then on); a refusal of the store
  leaves the result open. A cancel waits for the write under way
  (`_thread_to_end`) and books what it did.
- **Chunk states.** `_apply_probe_vars_detail` returns per parameter chunk
  `not_written` (refused before its begin hook, or never tried),
  `written_unknown` (the hook ran, no proven end) or `taken`; the mode switch
  books none. The machine's outcome of the active offset is DERIVED from the
  booking of `#3032` (`probe_book.machine_outcome`) and lives with the process:
  a stored "taken" would claim another LinuxCNC's value after a restart.
- **The probe booking** (`probe_book.py`, status `probe_booking`): per key of
  #3014–#3036 and #3050–#3059 the last `applied` / `read` / `unknown` with its
  Link, plus the value of a write refused before its begin. Every text the
  gateway sends is classified in `_cmd_blocking` and takes effect in the
  write's own thread at its BEGIN, never at a refusal: the keys it provenly
  writes (`param_assigned_keys`, the toolsetter's reader over a key range, the
  remapped bodies included), none, or ALL — a computed target, a call into
  another file, a program start, a re-initialised interpreter. A routine the
  gateway calls itself has a PROVEN set only where the interpreter's own lookup
  finds exactly the bundled file and its callees (sha256,
  `probe_routines.py`, generated — a changed assignment fails
  `test_probe_book`). Restored only by the next own write or a confirmed
  synch-read (the toolsetter's read-back feeds both books). Another Link =
  unknown. Named limits: writes the gateway does not see (another NML client,
  halcmd, a custom `ON_ABORT_COMMAND`).
- **Delivery.** `probe_calibration`, `cal_candidate` and `probe_booking` ride a
  connection's first frame and every change; a candidate does not outlive the
  gateway process.

### The connection: one Link (package 2b, plan vor-maschine R352/R353 VM352-02)

- **What it replaced.** The gateway held its connection in three nullable
  globals `STAT` / `CMD` / `ERR` plus a separate `lcnc_connected` flag. They
  drifted apart (an ended instance cleared only the flag; the WS endpoint
  "restored" the flag by polling channels the poller had given up), and a
  write read them at each step: Codex R352's probe saw a replacement between
  the queue and the thread make the admission poll the NEW status, the write
  go to the OLD channel and the start claim book the NEW channel's serial.
- **The Link.** `Link(stat, cmd, err, pid, seq)`, frozen, identity is the
  object. `try_connect_lcnc` prepares the channel set in locals, polls,
  identifies the instance, decides the binding and only then publishes it
  (`_publish_link`) — one step; a failure on the way publishes nothing and
  revokes the old Link. Every loss (5 failed status cycles, the instance check,
  the instance end, a refused rebind) is ONE `_revoke_link(reason)`, traced
  (`lcnc.link_published` / `lcnc.link_revoked`). "Connected" = a Link is
  published; `lcnc_connected` is gone.
- **A write belongs to its Link.** `_cmd_blocking(conn, op(...), wait=,
  claim=, admit=, written=)`: in the write's own thread the Link must be the
  published one BEFORE the admission and AFTER it (a Link is published once,
  so an admission that read the controller through the published Link read
  THIS one); the write, the serial the start claim books and every wait slice
  go to `conn`. A write whose Link changed is refused with `LINK_CHANGED`
  ("Connection to LinuxCNC changed — try again") before it reaches either
  channel — the claim and the run basis `unsent`, also when the admission
  itself raises — and is never redirected. A wait already running stays on
  its Link: the new channel never answers for the old write.
- **One Link per command** (Fable, R359). `handle_command` pins the
  published Link for the command's whole run (`_command_link`, a ContextVar —
  the tasks a command starts, the run-from-line sequence among them, inherit
  it): `link()` inside answers that Link, or `NotConnected(LINK_CHANGED)`
  once it is no longer the published one; `current_link()` / `_stat_now()`
  answer None then. A command never continues on a new Link with what it read
  from the old one. A command that began WITHOUT a connection is pinned to
  none (`_Pin(None)`): a Link the poller publishes meanwhile is not its own
  either. The same pin (`_pinned_link()`) holds the two background sequences
  of several steps: the reserved-fixture heal (MDI, then `G54` — under
  `_cmd_lock` too, which `set_mode` requires and it did not hold; an abort
  or E-Stop cancels it like a client's handler, `_preempt_inflight`, and goes
  out after the current wait slice; once it holds the lock it applies the
  tick's rules again on a current read — a plane oriented or a fixture
  selected meanwhile supersedes it, a machine no longer ready defers it —
  and at each of its writes) and the toolsetter read-back (the parameter
  file's path, the synch's mode check, the synch, the file). Both keep their
  Link to the END (Codex R360): the read-back books and the heal declares
  its row healed only after `link()` admitted the owner again, with no
  await between — a completion whose wait or last read outlived its Link
  books nothing. Inside a command the same class (Fable's check of
  7c16f5e9): a booking after a wait is either a record of what was SENT
  (jogs, claims, the E-Stop hold, the tool table's version, the RFL phases,
  the WCS mirror of written values — kept) or a CONFIRMATION through the
  wait; a confirmation counts only while the pinned Link is still the
  published one (`_own_link_current`): the toolsetter values done by an
  MDI chunk are booked "applied" — else "unknown" (the next start writes
  them again) —, a #3116=0 vouches the skip flag only so (else it stays
  unknown and the next start clears it first), the G30 reads confirm only so
  (`_g30_synch_read` — read_g30, set_g30's second read, capture_g30), and a
  program open's own status settles the load only so (else the window and
  the observation decide). The table is in the review (R361). The session
  caches read through a Link (INI config, payload bounds, kins declaration,
  kins-mode commands, the homing / jog switches, the viewer init, the
  parameter file's path) belong to it (Codex R360 VM-I08): every publish,
  revoke and the instance end clears them in the same step, under
  `_link_lock` (`gw_link._link_changed`: who keeps something of a connection
  registers what forgets it, once and before the first connect,
  `_link_tells`), and a filler stores only through
  `_owned_store` — while the Link it read through is the published one,
  compared under the same lock. An old reader keeps its value for itself;
  it never publishes into the new Link's caches. The
  REST tool import's reload is one write after the file write and goes to
  the Link the import began under, or nowhere (Codex R471 MT-I41; it used to
  go to the Link published then): "reload not sent" — a LinuxCNC that started
  meanwhile loaded the file at its start, the same one on a new Link keeps
  the old table and the Tools tab's read names the difference.
- **A stop on a changed Link** is refused like any write (it used to go out on
  the stale channel through the bound method); the next press goes out on
  the new Link. The HAL chain stays the safety stop.
- **A start claim keeps its Link** (`link_seq`): its serial is that
  channel's. A claim of an earlier Link is never compared with this Link's
  echo — the controller QUIET (idle, done or error, nothing queued, the exec
  done), held for the error proof's window, releases it (`proof=relinked`).
  The window starts only with a poll of THE CURRENT Link that began after
  the write (the poller passes the Link it polled; a poll of a replaced Link
  proves nothing) and runs in full from there: `err_since` is bound to its
  proof and Link (`err_proof`), a mark of another proof never shortens it
  (Codex R360 VM-I09). The evaluation belongs to the polled Link to its end
  (R361): every field is read from THAT Link's status, the outcome is
  computed in locals and takes effect only while that Link is still
  published, decided under `_link_lock` with every publish / revoke. How libnml numbers a fresh channel's serials is
  outside the binding and is not relied on.
- **One connect at a time.** `try_connect_lcnc` runs under `_connect_lock`
  (the WS endpoint and the poller may both connect, each in a thread); a
  failing attempt revokes only the Link it found when it began.
- **The connect's ends** (Codex R359 VM-I07): a failed NML pre-check revokes
  the Link the attempt found (LinuxCNC is not reachable); the bound
  instance's end and every publish decide under `_link_lock` — `_on_instance_ended`
  sets `_instance_ended` and revokes in one step, `_publish_link` refuses
  (`lcnc.link_publish_refused`) once it is set: a connect that began before
  the end never publishes after it.
- **The mode switch reads its own Link** (VM-I05): `set_mode` polls and reads
  `task_mode` (and the diagnosis) on the Link it writes to; before the early
  return ("already there", which clears the jog booking) and before it
  confirms a switch, a Link replaced meanwhile is `LINK_CHANGED` — a new
  Link's status never confirms the old Link's switch.
- **Multi-step commands** (VM-I06): the pin per command (above) makes every
  later step of a command — the MDI after its mode switch, `G43` after `M6` —
  `LINK_CHANGED` once the Link changed; what went out stays booked. The
  dispatch answers `NotConnected` in its own words.
- **`op()`.** `op(linuxcnc.command.jog, linuxcnc.JOG_STOP, jf, axis)` — the
  binding CLASS's method (its run-time `__name__` is the command; the
  Protocol's overloads have none) and its positional arguments; a name
  outside `lcnc_iface.COMMAND_METHODS` or a keyword is refused. The type check
  holds each call to the binding's overloads (ParamSpec): the call forms of
  package 2a reach every gateway call site. `_start_kind(name, args)` reads
  the op — the start claim, the run basis and the toolsetter booking hang on
  it (Codex R353 build note 1).
- **`_link_lock`.** A `threading.Lock` held only for a reference compare or
  swap — never across a poll, an NML call or an await, so neither the event
  loop nor a write thread waits on it for longer than an assignment (a test
  asserts it is free during the write and the wait). Order: `_cmd_lock`
  (asyncio, a whole command) → `_link_lock` (a moment). Codex R353 build
  note 2.
- **Reads.** `link()` (raises `NotConnected`) where the connection is needed;
  `current_link()` / `_stat_now()` / `_cmd_now()` / `_err_now()` where none is
  tolerated (a status read answers "unknown") — the old globals' exact
  semantics, chosen per site by the type check (an Optional member access was
  an AttributeError without a connection).
- **`NotConnected` per entry path** (not a RuntimeError — the WS reader takes
  those as a client disconnect): a WS command answers "LinuxCNC not
  connected" (dispatched without a Link, or the Link revoked while it ran —
  `ws.command_not_connected`); an HTTP route answers 503
  (`rest.not_connected`, registered with `app.add_exception_handler`); the
  disconnect and hb-stall jog stops trace it by name
  (`safety.*_jog_stop_failed exc=NotConnected`); the poller reconnects.
- **Tests.** One seam, `lcnc-gateway/link_fixture.py`: `connect_fake`,
  `use` / `using`, `disconnect` / `without_connection`, `swap_connection`,
  `restore_after`, `current()`, `is_connected()` — every test restores the
  whole connection state; `conftest.py` FAILS a test that leaves the
  published Link changed, and in the test session the host's `/proc` never
  yields a LinuxCNC instance and the host's NML never answers
  (`_nml_connectable`, a subprocess with the real binding) — a live sim on
  the dev box made the gateway connect at import: eight tests passed on it
  there and failed on CI. A test that needs a connection installs its own
  (`armed_writer` refuses without one). `test_link_ownership.py` holds the R352 probe as
  acceptance (a replacement before the thread refuses the write; during the
  wait every slice stays on the old Link) and the contracts above.

### The payload contract (package 3a, SYS-CONN.S5 + issue #27, Codex R363–R365)

- **What it replaced.** `validate_payload` skipped a missing and a null field
  (`if field not in msg or msg[field] is None: continue`) and the handlers
  filled in their own defaults: `home` without `joint` homed ALL joints
  (−1), `clear_wcs` without `target` zeroed the ACTIVE offset, an override
  without `scale` went to 100 %, `bool("false")` switched block delete and
  optional stop ON, a null tool length wrote 0 into the table, a null
  parameter value wrote `#n=0`. Numbers came through `to_float` / `to_int` /
  `finite_*`, which took `true` as 1 and truncated `2.9` to 2 (= AUTO). A
  wrong `via` refused E-Stop, Abort and the jog stops. The reader ended on a
  non-object frame, an unhashable `cmd`, a list as `hello.session` or
  `save_settings.section`, a `client_id` key in `client_diag`.
- **One check** (`command_policy.validate_payload`, N1): every gated command
  has a `COMMAND_SCHEMA` entry (an empty one = no fields); each field spec
  says whether it is `required`. Missing, null and the wrong type are three
  cases: a required field missing is refused; null is NEVER "missing" (the
  page's NaN arrives as null) and is refused for every field — the one
  exception is `touchoff.expect`'s two leaves, where null is "no claim for
  this dimension" (VM363-02); the wrong type is refused. An optional field
  left out keeps its handler's NAMED rule (auto_run's modifiers, mdi.vars,
  run_macro.args, save/renumber "unchanged", add "unmeasured").
  Unknown extra fields are not judged (N8); a `Forbidden` field is refused.
- **Forms** (N3, N3b): a number is a JSON number — a boolean and a string
  never; an integer field takes a JSON integer only, compared without a
  float detour (an id past 2^53 is not rounded); a switch is a JSON boolean;
  a word is one of its set. Ranges are named per field: `auto_run.line`
  0…INT_MAX (LinuxCNC's C `int`, emcmodule.cc 2.9.4 `emcauto`), versions and
  request ids 0…2^53−1, tool and pocket numbers as before (0…99999),
  `pre_tool` the tool-number rule. Nested values are judged too: the
  entries of the jog-multi lists (`Entry`), run_macro's args, every value of
  a `vars` / `sets` / `probe_vars` / axis map.
- **Before any write** (N6): the check runs in the dispatch before the
  handler; the handlers read a required field with `msg[k]` (no default to
  come back). Four writes used to come first: run_macro's `_start_guard`
  (MDI switch, `#3116`) before its values were built — now
  `_macro_call_precheck`; the jog-multi MANUAL switch before an
  out-of-range axis or an empty list — now the schema; a Plane touch-off's
  MDI switch before U/V/W were refused — now `touchoff_route`; auto_run's
  invalid `spindle_dir` — now a `Choice` before `_start_guard`.
- **The stops** (N5, Q363-3): `_WS_STOP_CMDS` IS `command_policy.
  STOP_COMMANDS`; their payload goes through `widen_stop`, never
  `validate_payload`: an invalid `via` is dropped (the stop runs as one from
  the strip), a jog stop whose target fails (missing, null, wrong type, out of
  range, a bad entry) stops every jog the gateway booked — gateway-wide, as
  any client may press E-Stop; a valid empty `jog_stop_multi` names nothing.
  `arm` (the worker's) arms only on the literal `true`; anything else
  disarms. Traced `ws.payload_stop_widened`.
  A stop's payload is read against the limits in memory (`_stop_limits`),
  never a file; Machine Off may ask the INI and goes out whatever it answers
  (Codex R750 MT-I210; "A STOP reads no file on its way" above).
- **The step jog** (Q363-1 operator: bound; Codex R364 VM364-01, R365): a
  step is bounded by the travel of the target it ADDRESSES — the mode is
  fixed before any preparatory write (not homed, or a known non-identity mode
  with a joint outside its window on the current read → joint mode, else
  teleop; "The jog's choice at every write"): joint mode
  takes the mapped joint's `[JOINT_n] MAX_LIMIT − MIN_LIMIT` from the PURE
  mapping (`_axis_joint_map`, independent of the jog-before-homing switch),
  teleop the axis' `[AXIS_L]` span (`gateway_util.step_span_refusal`). An
  unknown target or travel closes the step jog ("Step jog closed — travel
  unknown"); continuous jogs and the stops are not bounded. The mode the
  span was judged under is confirmed AT THE CONTROLLER (`stat.motion_mode`)
  in the last admission inside each jog's write thread — a mode not reached
  or changed since refuses with no jog written ("Jog mode changed — jog
  again"; since the admission package stage 2 for every jog, continuous ones
  too). The shipped steps (≤ 100 mm, TWP) are below every shipped span
  (≥ 190).
- **The reader** (VM363-03): a frame that is no object or whose `cmd` is no
  string is answered ("Malformed frame — reload the page") and the socket
  reads on; each reader field has its rule (`hello.session` a non-empty
  string or the hello refused — a hold is looked up only with one;
  `resume_armed` only `true`; `save_settings.section` a string before the
  set lookup; `device_rename.name` a string; `device_save.name` a string of
  1–40 characters after trimming — the ONE field read, anything else sent
  along does nothing (M8; the replay guard fails a recorded run that sends
  another); `timing_log.enable`,
  `halshow_live.on`, `tab_visibility.hidden` JSON booleans; `client_diag`'s
  reserved keys dropped; a malformed device token leaves the connection
  unbound; a valid token the store does not know leaves it UNSAVED — no
  profile is made, M8 —, the template's view, its device-section saves
  refused "Save this device to adjust it" until its own `device_save`). `safety_trip_ack` names the trip it acknowledges (Q363-2): only
  the CURRENT trip's id clears it; a missing, other or repeated id changes
  neither the trip nor the booking. A catch around every reader frame keeps
  a missed form from ending the connection (`ws.reader_frame_failed`) —
  beside the field checks, not instead of them.
- **The MDI line** (Codex R366 VM-I11, R367). LinuxCNC takes ONE MDI
  command of at most 254 BYTES: 2.9.4 `emcmodule.cc` `mdi()` takes the UTF-8
  line (`s#`) and refuses `len > sizeof(m.command) - 1`
  (`EMC_TASK_PLAN_EXECUTE::command[LINELEN]`, LINELEN 255) — AFTER the
  gateway's mode switch — and copies it with `strcpy`, so a NUL would run a
  shorter command than the one checked. `command_policy.mdi_line_refusal`
  (no NUL, valid UTF-8, ≤ `MDI_MAX_BYTES` 254; never cut, never cleaned, no
  ASCII rule) judges, before the first write (the mode switch, a synch, the
  skip-flag clear): `mdi.text` (spec `MdiText`), every parameter word
  `#n=<v>` of a `vars` / `probe_vars` / `sets` map — a key is the number's
  ONE decimal spelling (digits, no leading zero: `int()` took "000…3054",
  "+3054", "3_054" and other scripts' digits, so the check judged a word the
  writer did not write, R367 rest A) — and every FINAL chunk of them, before
  the mode switch and any booking (one chunk refused refuses all), the `G10
  L2` of `set_wcs`, a touch-off's line by its route WITH the Z eoffset known
  then (an undelivered one refuses there; R367 rest B), the call of
  `run_macro` (`macro_files.MAX_LINE`, the same number) and of `probe_run`,
  `auto_run`'s entry rapid, `set_g30`'s `#518x=` line. `_cmd_blocking`
  refuses such a line itself, nothing written — the last guard behind every
  line the gateway builds; an eoffset that changes between the check and the
  touch-off's write is caught only there (the named boundary). The other MDI
  writes are constant forms or gateway-derived numbers (the start guard's
  `#3116=0`, `T<n> M6` / `G43 H<n>` with n ≤ 99999, `G69`, `M530 P0 Q2`,
  `G54`, the stamp rows, the → Zero plan, the INI's kins M-code). The
  rounding of a parameter value (`toolsetter_rules.canonical`) holds every
  finite double — the default 28 digits raised from about 1e22. The one other
  string the binding copies is a program path: `program_open()` refuses
  `len > sizeof(m.file) - 1` (254 bytes) AFTER it has sent
  `EMC_TASK_PLAN_CLOSE`, so a longer path closed the loaded program and
  opened nothing — `load_file` refuses it (`program_path_refusal`) before the
  load record and the open, `_cmd_blocking` behind it.
- **Guards.** `test_payload_contract.py`: per required field the missing,
  null and wrong forms through the REAL `handle_command` (refused with zero
  recorded controller calls, mode included, and nothing booked), the valid
  and 0/false twins, both limits and one past for the native integers,
  present optional and nested values, the expect exception, the stops
  through the dispatch, the reader's malformed frames on ONE socket (a pong
  after each), the trip id, arm. `test_payload_scan.py`: every field a
  command branch, a closure or a helper it hands `msg` to reads is in that
  command's schema, a required field is never read with a default, the
  reader's and the worker's fields are in their tables; every use of `msg`
  the scan cannot read fails it (another name, `**msg`, iteration, an
  unresolved callee) — with counter-cases for each form.

### Home and Unhome per axis (package 3a F-HOME.S2b; operator Q349-1, Q363-4; Codex R363–R365)

- **What it replaced.** The strip sent `home {joint: a.index}` — the axis'
  POSITION in the axis list as the joint — and read `homed_joints[a.index]`:
  right where the joint order is the axis order (every shipped profile),
  wrong on a swapped order, a gantry, an own kinematics. `home` without a
  joint homed every joint.
- **The wire form.** `home {axis}` / `unhome {axis}` (the strip's index);
  `joint` is refused even beside a valid axis (`Forbidden`), a missing axis is
  never "all" (home_all / unhome_all are). The gateway names the joint from
  the PURE mapping (`_axis_joint_map`: `[DISPLAY] WEBUI_JOINT_AXES`, else
  trivkins' `coordinates=`; independent of the jog-before-homing switch, its
  cap and speed); an axis without one declared joint (undeclared, a gantry,
  an incomplete declaration) is refused with its reason.
- **The home group** (Q363-4: lock). LinuxCNC's `home(j)` with a NEGATIVE
  sequence homes every joint whose sequence has the same magnitude
  (homing.c 2.9.4 `do_home_one_joint`; positive ones too: `[-1, 0, 1]` →
  home(0) starts 0 and 2). Home per axis is open only where the target set is
  the joint itself (`gateway_util.home_targets` / `home_admission`); a group
  closes its axes' buttons naming them ("Homes X Y Z together
  (HOME_SEQUENCE -1) — Home All"). The sequences are the EFFECTIVE ones —
  `ini.N.home_sequence` as reader extra pins (`home_seq_N`), changeable at
  run time; unread or a stale reader closes Home per axis
  ("Home sequence not read — Home All"). The admission is `_manual_command`'s
  `extra`: checked before the queue AND inside the mode switch's and the home
  write's threads on the current read — a group or an unread pin appearing
  during the wait sends no home; no atomicity against a HAL change after the
  home write.
- **Unhome** has no sequence rule (`base_set_unhomed` unhomes one joint) —
  only the mapping closes it.
- **The strip.** Status `home_axes`: per wire axis `{letter, joint, home,
  unhome}`; SetupStrip reads the homed state at the axis' JOINT and shows a
  closed button with the gateway's reason (`MachineBtn` disabled + reason).
- **Profiles.** The 3-axis profile declares its order through trivkins
  (`coordinates=XYZ`, sequences 1/1/0); the 5-axis (`xyzac-trt-kins`) and the
  6-axis TWP (`xyzacb_trsrn`) now declare `WEBUI_JOINT_AXES` (X Y Z A C /
  X Y Z A B C — from `machine.json`'s joint indices and the component's
  identity branch); `install_examples` adds it to an installed copy that
  lacks it (DISPLAY_SUITE_KEYS), never replacing one. The operator's machine
  (repository, 2026-11-13: `trivkins coordinates=xyz`, all three
  HOME_SEQUENCE −1) keeps Home All; its per-axis Home buttons are closed with
  the group's name (each already homed all three).
- **Guards.** `test_home_axis.py`: the 15 target sets of R365, the mapping
  (swapped, gantry, undeclared, incomplete, the shipped profiles unchanged),
  the dispatch (single sequence homes, a group refused before any write,
  Unhome open, the retired joint refused), a group or an unread pin appearing
  during the mode switch → no home write; `strip-actions.spec.ts`: the axis
  on the wire, the state at the joint, a group closing the button with its
  reason. Live: `twp_buttons_check.py`.

### The trip's provenance in every frame (package 3b, the latch-sticky contract, Codex R370, R375–R377)

**Why.** The native latch case asks whether the operator sees the waiting trip after the gateway resumes.
Without a provenance a frame received after SIGCONT can carry a reading from before it — a send begun before
the stop (R370's run 1), a tick published with an old snapshot, or the ~27 snapshots the reader queued while
the gateway stood (the reader keeps reading at 30 Hz; the gateway reads them line by line on resume, each
stamped NOW). Neither "from the first TRUE" nor "skip the first frame" is a measurement.

**What the product carries (no change of behaviour):**
- The reader numbers each snapshot (`seq`) and brackets the ONE `hal.get_value` of the latch on
  CLOCK_MONOTONIC (`latch_read` = [before, after]); a source guard holds the bracket around that read alone.
- The poller reads the reader's state ONCE, at the evaluation (`gateway_util.trip_latch_input`): the
  automaton's input is exactly what `reader_get("trip_latched")` gave before — a stale TRUE still trips; the
  provenance (`reader_seq`, `read`, `arrival`, `stale`) never changes the input. No await lies between that
  read and the publication.
- The tick is published as ONE `ws_fanout.StatusPublication` (status, its dict, the msgpack bytes, the
  errors, the client list, the probe updates, `trip_basis`) with ONE rebind, `t_pub` stamped right before it;
  a client loop reads it ONCE per frame and builds the whole frame from it — a tick published while a frame is
  built (an await in the build) never reaches it.
- `trip_basis = {gen, epoch, latched, reader_seq, read, arrival, stale, t_pub}` rides every full and delta
  frame, JSON and msgpack, beside `safety_trip` (`null` where the snapshot or its field is absent).

**How the driver judges it** (docs/testing.md, `servo_cases.eval_latch_sticky`): validity first (the run's
epoch, a boolean `latched`, ordered times, not stale — else a measurement gap), the baseline (latched FALSE,
received before the stop, receipt − read0 ≤ 0.5 s), old / border / new by the read against the SIGCONT
bracket, then the verdict: an evaluated TRUE without the trip or a new frame without it is FAIL, a gap is never
PASS, the first new frame within 1.0 s as an interval (`t_pub − t_cont_after` the lower bound, valid only with
no gap before it; receipt − `t_cont_before` the upper), the early reset refused by the trip gate. The
section runs from a frame received before the stop to a mark taken with the acknowledgement's send in one
region under the lock the receiver stamps and records each frame under — no frame between the mark and the
send (Codex R378 VM-I19); the row is judged after that
mark and formed once on every way out of the step, and the outage's `latch-same-cycle` row from its recorded
HAL section too (VM-I20); the early reset is asked on the first frame
received after the SIGCONT bracket's end (VM-I21).

### The start question (start message: machine day F14 + P2b-F2; plans v2 + v3, Codex R502–R505; operator 2026-11-25 Q1)

A start from idle — Cycle Start, Step from idle, Run from line; the button,
Space and the gamepad alike — before the page's collision check of the start
is done asks the operator ONCE and starts at once on the answer; nothing
waits, nothing starts by itself (Q-S3).

**ONE rule, three points** (`start_ask.py`, pure; `decide`). The handler's
ENTRY before anything is written (`_start_entry`: the connection's ask
redeemed, a fresh poll, the handler's own text hash, the verdict
`run_start_check` and the toolsetter prediction), the run RECORD
(`_start_at_record` in `_cmd_blocking`, on the record's own verdict — a
start that must ask leaves the record `unsent`, refused "ask") and the AUTO
write's LAST admission term (`_start_write_term`: the publication fence,
below). Consent is needed for a run from line (never checked, P6-d0), an
unverified start, and — from the page's claim `check {calc, result,
version}` — a check still running, not possible, or of another publication
(`consent_reason`); `limited` (a check that ended restricted) is its own kind
and DORMANT behind the one switch `start_ask.ASK_RESTRICTED` (Q-S6, default
off — carried to the page in each ask). An old page (no `check`) cannot
answer: "Reload the page to confirm this start".

**A failed entry poll verifies nothing** (Codex R517 MT-I54). A failed
`stat.poll()` leaves the last good poll's values in the status object; the
entry compared them as fresh, so a fixture switched meanwhile surfaced only at
the record — after the mode switch. Now one bounded re-read before any
preparation (`_START_ENTRY_POLL_TRIES` = 2, inline in `_start_entry`); both
failing hand the ONE rule `verified: false`, why `START_ENTRY_UNREAD`
("controller status not read" → "Start state not read"): the question at the
ENTRY with no mode, MDI or AUTO write — Start, Step from idle and run from
line alike; an `unchecked` consent still starts (the record and the write
decide again on their own reads). Guards: `test_start_ask_gateway.py`
`TestTheEntryPoll` (red with the stale verdict put back), Codex's executable
probe `maschinentag.r517.codex-entry-probe.py`.

**Consent is a proof, redeemed once.** The ask is the connection's ONE open
ask (`AskBook`): a new attempt of the connection, its end and the redemption
end it. The confirming command of the same attempt carries `consent
{ask_id, kind}`; `redeem` turns it into an immutable `StartProof` bound to
the attempt, connection, program, action, start line and job digest
(`job_digest`: the frozen run-from-line job), its kind among the ask's offers;
`continue` is bound to its publication version and a running claim. A proof
covers exactly its situation at each point (`proof_matches`); `unchecked`
covers any publication but promises no coverage.

**The publication fence.** From the write's admission to the end of the
write's call the publication does not change under it:
`calc_lifetime.Generation.fence_if(token, same)` / `fence_release(token)`
(owner only; in ONE try/finally from the admission through the call), and
`publish_if` refuses while fenced (the discarded parse restarts named
`discarded:start`). A change seen at the last term decides again: an
`unchecked` proof covers it and DOWNGRADES the record (verified false, "why"
"publication changed after the record", no `verified_against`, the consent
stays visible); anything else asks at the write ("publication changed"). No
I/O and no NML write under the Generation lock.

**Run from line.** The dialog's hold authorised exactly its frozen job: an
entry ask naming that job (version, line, offers `unchecked`) is answered by
the page with `unchecked` at once. The sequence answers `rfl: "accepted",
seq_id`; `rfl_status` carries `seq_id` and `attempt`, and the page's
attempt ends on ITS sequence's status — also one that arrived before the
reply. The direct path (no pre-measurement) answers `auto: "written"`: a bare
ok never hangs in the sequence wait.

**Abort voids the question** (R505 S1/S3, at the central Abort's arrival).
An `abort` or `estop` arrival voids EVERY connection's open ask in
`_stop_arrival`'s one synchronous step — its step 3
(`_void_start_asks_at_stop` → `_void_start_asks`), after the drains and
before the preemption and the stop lane, at EVERY arrival (a join too) —
and tells each owner `start_ask_voided {ask_id, attempt, by}` THROUGH ITS
OUTBOX (`_tell_start_asks_voided_at_stop` → `_client_reply`: synchronous,
nothing awaits a socket; an undelivered word is traced, the void stands);
the page closes only the MATCHING attempt and ask. Guards:
`test_start_ask_gateway` `TestTheVoid` (through the real arrival; red with
the seam's stubs), `test_coord_basis_one_rule` `TestOneStartAskSeam` (one
definition each; S1 returns the start package's void, S3 the outbox, no
await; the start package's old async S3 gone). **The disposition boundary (R505 S2):** a start job not yet
dispatched to its write thread writes no AUTO; a job already dispatched may
perform at most its one write, and the abort then ends it — the fence stays
owned until that write's job ends. Nothing here promises that a start
cancelled before its admission writes nothing.

**What the entry does not predict** (deviation #7, coordinator 2026-11-26):
the toolsetter values a program's text may write. The AUTO write books them
from the parameter file read after its own mode switch's synch; at the entry
the file is only as fresh as the last synch — the entry reads no file and
asks ("toolsetter values the program writes"). The entry runs under the
dispatcher's `_cmd_lock` and takes no `_var_file_lock`.

**The coordinate term** (Codex R507). After an abort that drops the queued
offset messages, the status names a fixture or tool offset the interpreter no
longer has (VM, 2026-11-26: an M2 read ahead put the interpreter in G54 while
the status kept G55; a G55 preview was VERIFIED and the machine ran G54).
`coordinate_state_contradiction` (gateway_util) reads ONE controller
snapshot: the fixture index's code, mapped explicitly (`G5X_CODE_BY_INDEX`:
540 … 590, 591, 592, 593), against the ONE coordinate-system code in
`STAT.gcodes` — the interpreter's own state at idle, the motion's tag in AUTO
while running, so it is a start-from-idle term, never a running gate — and
G49 against the FULL tool offset vector (`TLO_ZERO_TOL`, every component), a
G43 code against an all-zero one. A contradiction: "controller coordinate
state is inconsistent" (not its direction); a missing, ambiguous or
unreadable value never matches: "controller coordinate state not read". It
runs in `run_start_check` (entry, record, run from line) and again in the AUTO
write's last term on the admission's own poll (`_coord_start_reason`): a
contradiction arising between two points is caught at the later one; an
`unchecked` consent starts the run with the record NOT verified. No
contradiction is no confirmation — an equal code confirms no row's values,
rotation, G92 or tool length. ONE more source joins the same verdict:
F-G5X's START term `_coord_basis_unconfirmed()` (a reason or None; "The
coordinate basis" below) — the ONE definition: the start branch's stub that
returned None was deleted at the integration (git kept both without a conflict
and Python took the later one), and `test_coord_basis_one_rule.py` fails on a
second definition of any module-level name in a gateway module. It is read at
the entry and the record (`run_start_check`) and at the AUTO write's last term
(`_coord_start_reason`).

**The entry predicts the start's own read slot** (F-G5X v5 §1.1, the
integration). The entry decides before any write; F-G5X's read slot runs after
the preparation, before `set_mode(AUTO)`. On a PYTHON path whose capability
allows the automatic read (`untried` / `ok` / `failed`, `may_attempt_full`),
with the START need UNCONFIRMED (not INCONSISTENT), no redeemed `unchecked`
consent, for Cycle Start and Step from idle (`_coord_start_pending`), the entry
does not ask for the basis — like the toolsetter prediction —
(`run_start_check(coord_pending=True)` skips the basis term, never R507's
contradiction). The slot's full read decides at the RECORD: CONFIRMED →
verified, no question ("run to M2, then start" never asks, operator Q508-1b —
and the first start after an update); INCONSISTENT → the record asks with the
finding; a read failure → capability `failed`, the record asks "Full coordinate
read failed — …" (MT-I64 keeps that ask reachable: the slot's MDI is no run).
PATH UNKNOWN, DETECTOR (no `[PYTHON]`), `error` / `unavailable` or a known
INCONSISTENT: the entry asks, nothing written, the reason in the question; a
consent runs unverified. A redeemed `unchecked` consent makes NO read
(`_coord_start_read(unchecked=True)`): the run stays unverified (v5 §1.1 last
row, §3). Run from line: unchanged — asks at the entry, no read (§1.3). The
page shows F-G5X's coordinate reasons VERBATIM (`startCheck.isCoordReason`;
`startCheck.test.ts` reads `coord_basis.py`'s and the START term's literals).
Guards: `test_start_coord.py` (the three points × both bases, after a run,
the first start, the record's finding and failed read, a known finding at the
entry, no read under `unchecked`), F-G5X's `TestStart` with the REAL hooks,
`test_bulk_pipeline` (`coord_pending` never skips the contradiction).

**Guards.** `test_start_ask.py` (the pure rule), `test_start_ask_gateway.py`
(the chain once, the record and the write, the fence, the void, the
disposition boundary, run from line, the reply echo, the toolsetter
prediction), `test_command_dispatch.py`
`TestAnOldClientsStartWithTheQuestionInPlace` (the hooks put back: the reload
words, nothing written — four modules neutralise the hooks,
`start_ask_fixture.neutral()`, their subject is not the question),
`startAttempt.test.ts`, `startCheck.test.ts`, `e2e/start-ask.spec.ts`,
`e2e/start-cost.spec.ts` (the main thread's cost, measured in real time).

**A question that comes back about the old ground opens nothing** (Codex R517
MT-I55, the page's half of v3 §D.1). A program change or a run that began
while a send is on its way (`awaiting` / `submitting`) is RECORDED on the
attempt (`overtaken`); that send's own `ok` / `accepted` still decides (the
run that began may be its own sequence — R504 point 6 — so no watcher breaks
the result), but an `ask` it brings back — and above all the run from line's
automatic `unchecked` — is checked first against the recorded change and the
program active NOW: superseded, no dialog, no second send. An ask means that
start's AUTO was not written, so a PROGRAM run that began meanwhile is not its
own. What counts as a run (Codex R522 MT-I64, R524): a PROGRAM run — a run
record that turned SENT, by its identity (App `programRunId`, `runSent`), even
when the page first sees it with the interpreter idle again (a short foreign
run; `sending` → `sent` both at idle). `sending` alone and `unsent` prove no
run; the run record known when the attempt was sent (`knownRunId`) is no new
event; another connection's view counts for nothing. A busy interpreter alone — MDI included — closes an OPEN
question only (`machineBusy`) and is never recorded on a sent start: the
start's own preparation writes MDI before its record and AUTO write (the skip
flag `#3116=0`, the toolsetter values), and the question at its record or
write stays its own. Guards: `startAttempt.test.ts` (a late ask after a program change —
reported or not yet — and after a foreign run, for Start and run from line;
its own sequence's run before `accepted` stays its outcome; Start / Step ×
their own preparation × an ask at the record / the write opens; RFL `accepted`
before / after its status; a run record seen only at idle, the run known at the
send, another connection), `startRunWatch.test.ts` (App's watchers VERBATIM with
Vue scheduling: busy then idle, first seen sent at idle, sending → sent at idle,
sending alone, unsent, the known run, the own MDI, the own ok — Start, Step,
run from line), `start-ask.spec` (a late ask after another client's program run,
the ask at the record after the start's own MDI preparation, and the two idle
sequences for Start, Step and run from line, through the App watchers), Codex's
`maschinentag.r522.codex-preparation-page-probe.cjs` and
`maschinentag.r524.codex-short-run-probe.cjs`.

### The coordinate basis (F-G5X step 1; plans v1–v6, Codex R508–R513)

LinuxCNC 2.9.4 queues the four coordinate messages (SET_G5X, the XY
rotation, G92/G52, the tool length offset) on `interp_list` and copies them
into the STATUS only when it executes them (emccanon.cc:436–503,
2018–2040; emctaskmain.cc:1887–1907). An abort, E-Stop, machine off, an
error or a mode switch clears that list (emctask.cc:225–262): the status
then shows other offsets than the interpreter applies. Measured at
dbd14cab (run `20261126T143949-fgx-eq`): a start recorded VERIFIED while
the machine went to X14.0904 Y10.8335 against a preview at X10 Y10.

**Three quantities, kept apart (MT511-01).**
- The **PATH** of the read this LinuxCNC INSTANCE offers — PYTHON (the
  INI the instance runs had `[PYTHON] TOPLEVEL`), DETECTOR (none), UNKNOWN
  (no start record, another instance's, or the INI changed since). It comes
  from the launcher's **start record** (`ini_start_record.py`,
  `$LOG_DIR/ini_start.json`): the EFFECTIVE INI (its `#INCLUDE`s expanded,
  /usr/bin/linuxcnc), its SHA-256, TOPLEVEL and metadata from ONE read,
  the instance and its start; valid only with the INI's mtime ≤ the
  instance's start (the named limit: a replacement with an OLD mtime during
  LinuxCNC's own start is not detected). A record of the same instance is
  never rewritten. The gateway checks the INI's hash again in the SAME step
  as every read; a difference LATCHES UNKNOWN until a new instance, across
  a gateway restart too (persisted beside the capability, R513).
- The **CAPABILITY** of the instance's full read: `untried` → `ok`;
  `failed` (a transport failure — no reply, a part missing, unreadable, a
  Link change; the next read tries again); `error` (the job's own
  completion ERROR — it ran the MDI error path and the abort hook: only a
  deliberate Offsets → Read tries again); `unavailable` (ERROR + "Python
  plugin not initialized": no attempt at all until a new session). Kept in
  `coord_capability.json` per instance.
- The **BASIS** per need — CONFIRMED / UNCONFIRMED / INCONSISTENT — and,
  apart from all three, the static **DELIVERY** mode `[DISPLAY]
  WEBUI_COORD_PROTECTION` = `active` (default) | `interim` (Q511-1; any
  other value is `active`, the invalid one traced). No read failure ever
  switches behaviour.

**The ledger** (`coord_basis.Ledger`, ONE per gateway). Every own write
books its possible effect at its BEGIN in `_cmd_blocking`'s write thread
(after the admission and the second Link check, right before the NML call),
classified by NML operation (`coord_basis.op_effect`, never by the web
command): MDI by its scan (active comments first — PY/PYRUN/ABORT and
DEBUG/PRINT/LOG with a named parameter are ALL; a parameter assignment, an
expression, an O-word, a remapped or unknown code: ALL); AUTO RUN / a Step
from idle: ALL; abort and every state change but ON: ALL (the hook, the
state restore); a switch to MDI/AUTO books nothing ONLY with the queue
proven empty in that thread's own poll (echo == the last own serial, DONE,
IDLE, nothing booked since the last read — NR7, native); MANUAL from
MDI/AUTO: ALL until NR17; `tool_offset` / `load_tool_table`: the table,
never the applied TLO. Without an own write: leaving ON, an own ERROR
completion, an error-kind message on the channel and a foreign echo or
serial gap book ALL. The read job's own lines book nothing — by the job
OBJECT (`coord_basis.ReadJob`, identity), never by its text.

**Only a FULL read confirms.** On a PYTHON path the job is generated
`;py,import emccanon;emccanon.MESSAGE('F5X<nonce> p/n %r … END'%(this.<field>,…))`
lines (fixed fields of the interpreter object, no client text, no named
built-in — a `namedparams` module can shadow any `#<_…>`, native 999):
the applied index, origin, rotation, G92, TLO and program point, the length
units, the stored index, G92 and the rows the need names. Its replies come
through the ONE error-channel reader, the status poller
(`_coord_status_cycle`, registered before the first write, reception after
the DONE poll up to `COORD_READ_REPLY_S`). A completed read is re-checked
(the echo the last line's, idle, DONE, the same Link, standing, the position
unchanged since its forced switch to MDI) and adopted in ONE step under the
ledger lock only if no booking came since `rev0` (taken after the switch).
Each applied component is compared with its STAT field; the machine point
rebuilt from the applied components must equal STAT's position minus the
eoffset (the self-check, a CONDITION). Outside |R| ≤ 360° the XY part is
UNPROVEN: no XY confirmation, no finding ("Rotation outside the checked
range"). On a DETECTOR path only Offsets → Read runs the DEBUG job: the
applied index, the point compare (canon's unoffset mirrored on STAT, X/Y
jointly) and the `tlo_on` flag — FINDINGS only; an agreement is a point
statement bound to that position, rev and Link (a jog ends it), never a
confirmation. Tolerance: q (print quantum; 0 for `%r`) + operand-scaled
float terms (component 4·u·(|a|+|b|), point 32·u·Σ|operands|, the angle
term where canon's and the interpreter's degree→radian paths meet).

**Who needs what.**
- **Touch-off / Zero** (a hard write condition): DETECTOR or UNKNOWN under
  `active` refused ("Touch-off needs a full coordinate read" / "Full
  coordinate read unavailable — restart LinuxCNC"); `interim` = the dbd14cab admission, refused
  only on a KNOWN finding. On PYTHON: INCONSISTENT refused; UNCONFIRMED read
  first; everything re-judged on the read (the keypad's target against the
  applied fixture); the L20 terms — L20-R (the stored rotation in effect),
  L20-G92 (applied = effective stored G92 on the REQUESTED axes), L20-ROW
  (no unrequested coordinate moves: `coord_basis.l20_after`, the closed form
  of v6 §1.1, never a healing); the drain (a status cycle that began after
  it read the channel to EMPTY, its error effects booked); the write
  thread's admit (rev, Link, the whole need CONFIRMED, a fresh poll equal to
  what the read compared); the post-write full read as the effect proof.
  The Plane route: its own need (G59, G54, G59–G59.3), no L20 terms.
- **A start** (a VERIFICATION term, never a refusal): the read slot after
  the preparation (start guard, toolsetter sync), before the switch to AUTO
  — PYTHON only, only when the START need is open, never from ON+AUTO
  (from ON+AUTO idle it detours AUTO → MDI → read → AUTO: operator Q508-1b
  yes, 2026-11-26 — "run to M2, then start" never asks). `run_start_check` asks `_coord_basis_unconfirmed()` (the
  start branch's seam, same name and place): the shown publication's
  fixture, every row its program selects LATER (the parse records every
  switch, `g5x_selects`) and G92/TLO confirmed, and the publication built
  from those values (`coord_basis.publication_refusal`: its applied start
  against the read's applied values, the later rows against the read's
  STORED rows). Run from line stays unverified (P6-d0).
- **Offsets → Read** (`coord_read`, gate `parameterRead`): the deliberate
  read — shown only in capability `error`; closed with the machine ON in
  AUTO (no automatic switch, Q508-1a).

**On screen** (`coordBasisView.ts`, the frame's `coord_basis`) — the
operator's principle (2026-11-26): "Reduce messages … only when truly
necessary; otherwise take the safe decision ourselves." A mark ONLY for a
real FINDING (the interpreter and the status disagree), loud and short: the
viewer card's warning line, the Setup strip's frame title `G54?`, the
Offsets panel's line; none while a program or MDI runs. Nothing for a
basis merely not confirmed (the start and the touch-off read by
themselves) — no calm line, no row mutes, no tool-length notice. A
finished check without findings on a publication whose basis is not
confirmed shows NO verdict word (never Clear, no notice in its place).
Offsets → Read is offered only where no read runs by itself: the last full
read ended in an error (capability `error`). A refused touch-off says why
at the control.

**The cache writers only invalidate** (v3 §2.5): each status cycle
compares the STATUS's applied side (index, active row, rotation, G92, TLO)
with the values a full read confirmed; a confirmed input that moved without
an own booking is booked open (`coord.changed_outside_read`) — the next
start or touch-off reads again, silently. The stored rows against the
var-file seed are NOT compared: the read's own switch rewrites the file and
the seed follows a poll later, so the compare would un-verify the start
that read. **So v3 §2.5 is only half built (R518):** the owed half is
the stored rows, compared against a copy of the parameter file the READ
itself binds (the file its own synch wrote — inode and mtime taken in the
read's step), never a poll's seed; no general file reader in the poller.

**R518 (the code review of 43ba83b2), closed:** set_wcs / clear_wcs check
their completion (ERROR or unknown: no cache, no stamp, never ok; a partial
clear names what was cleared) and take the table back from the
controller's own synch, never the request; a read confirms only after a
drain of the same Link that began after it reached EMPTY; configured F/S
remaps book ALL like T; an UNKNOWN latch and a failed current read book ALL
(PATH, capability, page, start term and touch-off see one state); a new
Link starts UNCONFIRMED (an old finding stays history); the page shows
Clear only for an entry that explicitly confirms the shown publication
(the field present and null) — missing or malformed is unknown.

**R519, the rests closed:** the named-row write's table and its stamp come
from ONE bound, complete result — the full read's stored rows on a PYTHON
path, else the parameter file the synch wrote, proven fresh (a new inode)
and complete (every configured axis + R), read under the var-file lock;
never the request, never older cache fields. A timeout or other unknown
completion is said as "not confirmed", an ERROR as "failed" — never "not
written". The read attempt's lifetime covers every exit (an exception, a
cancel before the drain or the adoption): a begun attempt without adoption
books ALL on its own Link. The page holds the publication verdict to the
identity it judged (`publication_id`: version + program, captured with the
verdict) against the SHOWN result's — a verdict about another publication
is no Clear.

**R520, closed:** the named-row read-back belongs to the Link its write
went through (`owner`): the adoption into the table is re-admitted under
`_link_lock` after every await of the read (`_owned_store("wcs_read_back")`,
both result sources), and the answer judges the Link again before and
after the stamp (`_wcs_link_lost` — the stamp catches its own errors, as
`_g30_synch_read` does). A revoked or replaced Link: nothing adopted, no
stamp, no success — "Work offset written — connection changed, not read
back" (the G10 may have taken effect; a partial clear appends "connection
changed" to its own text). The `parameterRead` class serves the G30 Refresh
AND the coordinate Read, so its AUTO reason names no G30 operation: "Not
readable in AUTO — switch to MDI first" (`g30Capture` / `g30Write` keep
the G30 text). The browser guard holds B's preview at its HTTP fetch over
many confirming B frames (`sim-panel.viewer.spec`): A shows no Clear, B
adopted does, an old A verdict under B does not, a new C inherits nothing.

**R521 (MT-I63), closed:** the provenance stamp (machines with an A axis)
carries the same owner: every stamp MDI goes to the write's Link, and what
its completion publishes into `_session.prov` — the stamp, or the
mixed-angle clear's removal — is admitted under `_link_lock` after the
MDI's wait (`_owned_store("wcs_provenance")`; the entry is built before,
the put only assigns or deletes, the lock is never held across the NML
wait). A completion whose Link went away publishes nothing and emits no
success trace (`wcs.provenance_link_changed`; the helper's result
"unconfirmed": the MDI may have taken effect on the old Link, nothing
claims it undone). The entry its write replaced is dropped — the
documented unstamped state — only while it is still that very entry
(`_prov_drop_stale`): it may no longer describe the controller, and
`go_to_zero` plans the rotary from it; a newer entry (a stamp on the new
Link, a reseed) is neither overwritten nor removed. The
answer keeps "Work offset written — connection changed, not read back".

**The NR natives at the joint head (2026-11-29), two product fixes:**
- *F-NR12, the eoffset mirrors canon.* Canon subtracts the external
  offset from the interpreter's position only while motion APPLIES it
  (`GET_EXTERNAL_POSITION`, `emccanon.cc:2667`; applied = any axis's
  |eoffset| > `TINY_DP` = max_acc·period²·0.001, `axis.c:493–496`). The
  compensation's drain stops under 1e-4 and leaves a residual below that
  (−3.4e−08 natively): the read subtracted it, the `#<_abs_…>` self-check
  missed by it, and every later full read failed "reply unreadable" until
  Machine Off. The read now takes LinuxCNC's own truth — the reader's new
  pin `motion.eoffset-active` (`eoffset_applied`), the same flag canon reads
  (`control.c:2133`) — and subtracts the Z eoffset only while it is set;
  an unknown or stale applied state reads nothing (`COORD_TXT_EOFFSET`).
  Not chosen: recomputing `TINY_DP` from the ext-offset acceleration and the
  servo period (a second copy of motion's rule, its inputs read from the
  INI). Named, not changed: the touch-off still adds the reader's Z eoffset
  to its value (closed while compensation is on; the residual is < 1e-4).
- *A cut init failure is `unavailable` (v5:93).* LinuxCNC keeps 254
  characters of an operator text; `py_execute(<the job's line>): Python
  plugin not initialized` arrives cut behind the job's long line ("Python
  plugin not i"). `coord_basis.plugin_uninit` knows it by the echo of one
  of the job's OWN lines followed by a prefix of the reason (at least
  ": P", the text at the cap); a traceback (":\n…") stays `error`.

**After R523 (F1 of the joint natives):** the gateway's OWN parameter
writes whose targets all lie outside the coordinate state book NONE: the
provenance stamp rows and the var-file numbers (#3000–#3999), by the
write's origin (`_OwnParamWrite`) and its parsed targets
(`coord_basis.own_param_write_effect`, an exact list; one target outside —
ALL). A user's MDI with any `#` stays ALL (v2 §7). So a set/clear on an A
machine ends CONFIRMED: the post-write read is no longer withdrawn by the
stamp that follows it.

**The three moments** (v3 §5.4): the read the start's verdict rests on; the
run record's `coord` (rev, the read's id and time, the term's reason) —
immutable with the record, kept in the gateway and the trace
(`run_basis.start`), off the wire (no notice, operator 2026-11-26); from the
AUTO write's own booking (ALL) the ledger is open for the FUTURE start. The
C6 calm notes (stored ≠ applied) are not built: by the operator's principle
they are standing notices without a finding.

**Run natively** at the joint head `2dfa48db` before the merge (Codex
R533/R534): NR11′, NR12 (the eoffset), NR13 (multi-line budgets), NR14/NR15,
NR17, NR18 (the full read in the routine rows), NR19 and NR20 — 0 FAIL
(one DEVIATION, NR18 R9, judged in R533).
**Answered:** `reset_interpreter` does NOT re-configure a failed plugin (it
does not restore its `this`, measured); the recovery from `unavailable` is a
new LinuxCNC session. So the reasons name their recovery: `unavailable` (the
plugin did not start) "Full coordinate read unavailable — restart
LinuxCNC"; `error` (the job raised, Offsets → Read is the agreed retry)
"Full coordinate read failed — read again in Offsets". **Owed before main**
(R533 (b)): NR18 R10, NR16, the active Plane touch-off, the v3 §2.5 stored
rows (an implementation rest), the live stages.

### The central Abort: the banner Abort, the stop lane, the reply outbox (plan R505 v1 + R506 v2, Codex R505/R506/R514 Part 2; operator 2026-11-25/26)

**Scope.** The operator kept the strip as it is (everything scrolls, Jog included; only Safety sticky) and had ONE Abort built: in the status banner, always there, always live, the size of the other banner buttons (no 44 px floor — the banner keeps its height). It stops program/MDI, every jog, homing and the spindle (LinuxCNC's `EMC_TASK_ABORT`), also when those controls are scrolled away; a written Abort replaces the targeted jog Stop when Jog is out of view (R514 Part 2). Dropped with the strip rebuild: fixed Safety/Jog columns, the window from Setup, G0/G1, H2, the Stop column, one Jog instance with several surfaces. F-XZ (an XZ machine has no X jogs) stays a follow-up of its own.

**The banner slot (App.vue).** `.bannerAbortSlot` is the banner's last child, rendered in EVERY state (no `v-if`), `flex: 0 0 auto`, `z-index: var(--z-raised)`; `.bannerActions` is `flex: 0 1 auto; min-width: 0` — the text shrinks first, then the transient actions, and whatever they need past their box lies UNDER the slot. Catalog `bannerAbort` (danger, md), `data-banner-abort`, `data-dialog-reachable` (the dialog focus scope reaches it). It fires on RELEASE: the click — `releaseClick.ts` gives a long touch press its click (the operator's tap and 2 s hold on the panel, P1a, verified on the machine 2026-11-27); Enter / Space natively, a held key's repeats default-prevented (`onStopKeyRepeat`). ONE `abort` per press, through `sendStop` (never `fire()`: the gate is always open, a stop is never debounced). No HelpIcon in the slot (Q-O6 has no operator answer). `permissions.ts`: `abort` open in every client state (before the first status, against a gateway without the class, disarmed, busy, sim), never explained. **The edge on every banner background** (plan v1 §3.1, Codex R505/R525): the slot draws a 1 px ring outside the button (`box-shadow: 0 0 0 1px var(--fg)`, `--radius-xl` like the button — no geometry). Measured in `contrast.spec` "the banner's Abort keeps a 3 : 1 edge" over every banner background the inputs can make — the four state colours as the static tint, the pulse at 0 / ¼ / ½ / ¾, the flash in both phases — in five themes: the danger button's own edge (its border over its body) reached 1.2–2.6 and `--control-edge`, the plan's named remedy, 1.47–2.78 (no theme passed); `--fg` — the slider thumbs' identifier role — ≥ 6.16 (`--danger-text` would hold 3.25–4.25, `--danger` 2.2–2.67). A deviation from plan v1 §3.1's token — the operator's choice (2026-11-29: the ring stays in `--fg`). The guard also proves the ring PAINTED: the slot is the button's box, the shadow outset with a spread ≥ 1 px, and a rendered pixel just outside the button's edge holds 3 : 1 on the banner beside it. **The configuration's name lands between presses** (Codex R525 MT-I65): the first `viewer_init` (and a reconnect to another configuration) arrives at any time, the Abort is operable before it, and a longer name wraps the narrow header — 16 px under a held mouse at 556 px. The pill's words follow `heldThroughPress` (until every press has had its click); its colour may change at once. Guard: `banner-abort.spec` "lands between presses" — a 548–700 px sweep (precondition: unpressed, the name moves the Abort at some width; pressed, the Abort keeps its rect and the old words), the REAL first receipt held in the worker and let go under a held mouse, a reconnect with another name. Guards: `banner-abort.spec` (whole — 13 hit points — and at one rect in every banner state at four windows, the other buttons' height, a constructed action overflow, held press, dialog / keypad / keyboard, Tab reach, the answers), `permissions.test.ts`.

**The answer at the button (plan v2 §4, R506).** `sendStop` (lcncWs) follows ITS request: the worker posts `sent` (tracked sends only, after `ws.send` returned), `dropped` or `send_failed` with the `req_id`; no worker answers at once. The button (`stopOutcome.ts`) says what is NOT proven: "Not sent — no connection to the gateway" (dropped / no worker), "No reply from the gateway — press E-Stop if it moves" (a failed send, or sent and no reply in 3 s — never "not sent" from a timeout; a connection closing first waits for the worker's word), "Abort not taken — press E-Stop if it still moves" (the reply refused), "Abort queued — outcome not reported" (`joined`, read BEFORE the generic `ok:false`); nothing for a written abort (a reply proves the NML write, never standstill — the banner shows what the controller reports). Only the LATEST press owns the answer (`latestPress`). A tracked drop goes to the message center as protocol only (`log`): ONE channel per trigger. **The button owns its request past the promise** (Codex R525 MT-I66): the 3 s timeout ends the WAIT, not the ownership — a late `dropped` / `send_failed` or a late refusal of a stop this page sent is a protocol entry (`log`: quiet, uncounted; "Late reply to an earlier Abort: …"), never an ordinary unowned error; the button keeps its "No reply" (no retry, no "not sent" from the timeout). The registry (`_stopOwned`) is bounded (64, the oldest first) and connection-scoped: an entry ends with its word (a drop or failed send — no reply can follow; the reply), with the close of the connection it was SENT on (endStopsSentOn — a request the worker has not sent yet stays: its drop may still come), with its worker (a new worker clears it). An untracked command's error is still notified. Guards: `lcncWs.stop.test.ts`, `stopOutcome.test.ts`, `wsWorker.test.ts`.

**`nostatus` (plan v2 §5, R506).** `statusFresh` turns true only when the rAF ADOPTS a status of the current connection — together with it (`statusStore` connection generation; `resetOnClose` drops a pending status of the closed connection; a delta without this connection's full base is not adopted). Until then `machineState` is `nostatus`: "WAITING FOR MACHINE STATUS", `--state-neutral`, no flash; both permission views read no machine classes (all closed but `always`, arming and the Abort); the Safety strip's words read "—". A `status_error`, a clients patch or a bulk value never makes a status fresh. A NEW WORKER ends the old status too (Codex R525-H1): `connectWs` replaces the worker at the start and on HMR without a close event, so the transport's `spawned` (every spawn, before any open) runs `resetOnClose` — the kept bulk data stays. Guards: `statusStore.test.ts`, `lcncWs.stop.test.ts` (worker replacement), `banner-abort.spec` (first connect, reconnect).

**The arrival transaction (gateway, `_stop_arrival`).** An Abort or E-Stop never enters its connection's queue. At its reader, in ONE synchronous loop step and at EVERY arrival (a join and one past the origin bound too — R506: what began between two Aborts must not survive the second): (1) drain every connection's queue by ONE predicate, `_dropped_at_stop` — Q505-1 (operator 2026-11-26): every queued non-stop drops, a queued re-arm drops, the stops stay, in order (a disarm is in no queue since stage 3a: it acts at its receipt); the sender's own queue by the same rule (its queued re-arm drops too); (2) release the dropped items' action holds before any reply exists; (3) the start message's S1 seam (`_void_start_asks_at_stop`, see below); (4) `_preempt_inflight` (the stops alone are never cancelled; an `arm: true` taken and not yet begun is — begun, it is done in one step; stage 3a); (5) end every connection's live jog leases with `ended_by` = the stop's kind (its written stop settles them — never a second stop at the deadline); (6) create or join the lane job — in a `finally`, a failure above is traced and never skips it; (7) the replies into the outboxes: "Superseded by abort" (own), "Superseded by abort from another client" (others, each with its `req_id`), the lease notices (`reason` = the kind; the page ends the gesture without words — no new notice on other screens, operator's messages principle). A command READ after the arrival is a new operation (no barrier, R505 Q-C1).

**The stop lane.** ONE gateway-owned task (`_stop_lane_run`, started at lifespan start, restarted by an arrival that finds none — a pending job without a task would be a lost stop; per loop, for the in-process tests) writes each job through `handle_command` (its own `_cmd_lock` — no second lock around it, R506). Coalescing: ≤ one PENDING job per kind; a join appends its origin (≤ 64, `_STOP_ORIGINS_MAX`; beyond: joined, answered at once `{ok:false, joined, error:"Abort queued — outcome not reported"}` — E-Stop under its own name, traced `ws.stop_join_unreplied`); an E-Stop never folds into an Abort; a taken job takes no joins (a later arrival is a new job and a second write); jobs run in the order of their FIRST origin (A1–E1–A2 pending = one Abort job, then E1 — "once per job, not per gesture", R506). Abort/E-Stop overtake their sender's queued stops and `arm` (Q2-C1), never a write lock already held. A failed job — an exception, or a RETURNED `ok:false` (R506) — answers every origin "Abort not taken — press E-Stop if it still moves" (E-Stop: "E-Stop not taken — press the machine's E-Stop"), with `why`, never retried; the lane runs on. An origin whose connection is gone is traced `ws.stop_reply_undelivered`, never rerouted. Only the lifespan's end cancels the lane (`stop_lane.cancelled_at_shutdown`).

**The reply outbox (MT505-03, Q2-C3).** Every frame that ANSWERS a connection goes into `ClientState.outbox` (`_client_reply`, synchronous) and ONE sender task per connection sends them in order with the 200 ms bound; no reader, worker, handler, lane or lease timer awaits a socket. Migrated: the reader's direct answers (frame errors, `pong`, `jog_renew`, hello + settings_init, trip ack, settings, device commands, timing / halshow, a full queue, a refused frame), the supersede and preempt replies, every handler reply (incl. the arm handshake), the lease notices, the lane outcomes, the status loop's heartbeat-timeout reply. The status fan-out keeps its own path. Overflow at 256 closes the connection ONCE, synchronously (no further frames, one bounded close task). A frame that does not go out ends the sender; the rest, and a frame cancelled mid-send, are traced as undelivered (a stop's outcome by name).

**The disconnect hand-off (MT505-01).** The handler in flight at the close, when it is a stop, is taken over before the worker's cleanup (a disarm's owed jog stop is a task of the gateway since stage 3a, no connection's end reaches it): not cancelled; ONE orphan task (`_orphan_stops`) awaits it to its end, then runs the stops still queued, each once, in order, replies discarded; a `jog_change` among them writes its stop half only (its lease ended at the close). `arm` is never handed off: a queued one is dropped (`ws.arm_dropped_on_disconnect`), a re-arm in flight cancelled. Guards: `test_stop_lane.py` (the transaction, Q505-1, the lane, the outbox), `test_ws_command_worker.py` (two clients; the five disconnect points × Abort/E-Stop — pending, taken before its handler, waiting for the lock, during the write, written before its reply: exactly one write, the lost reply named once; orphans; arm at the close; the sender's socket blocked at the preempt reply, a kept stop's reply, the arm reply and a pong), `test_jog_lease_gateway.py` (a queued `jog_change` at the close).

**Start message S1/S3 — integration seam.** `feat/start-ask` voids open start asks at the old abort entry (`_void_start_asks`, `_tell_start_asks_voided`). Here `_void_start_asks_at_stop(by)` is step 3 of every arrival (no-op until that package lands: then `return _void_start_asks(by)`), and `_tell_start_asks_voided_at_stop(voided, by)` sends `start_ask_voided` through the owners' OUTBOXES — the start package's awaited send moves there. Guard: `test_stop_lane.py` TestStartAskSeam + the every-arrival test (M29).

### The message reader (F-FLOOD; plans v1–v5, Codex R528–R532; operator Q528-1)

**Why.** The binding's command send (`emcSendCommand`, emcmodule.cc 2.9.4:233–248, EMC_COMMAND_TIMEOUT 5 s :209) waits for task's echo HOLDING the GIL; task, issuing a burst of operator messages, waits for room in the error channel (`emcErrorBufferOKtoWrite`, emctaskmain.cc:170–195). A gateway that read the channel in its own process could not make that room: measured at dbd14cab, a burst of 30, 60 or 150 DEBUG messages before an MDI's echo froze the gateway 5 s, its heartbeat stopped and the HAL watchdog latched the E-Stop (15 did not; each trip delivered exactly 25). The fix moves the ONLY reader into a process of its own that drains whatever the gateway does; the gateway never reads NML errors again — no fallback (Q-F1: a fallback brings the freeze back exactly in the failure case).

**The reader (`lcnc-gateway/err_reader.py`, `err_core.py`, `err_proto.py`).** HAL starts it (`loadusr -Wn webui-errreader err_reader.py` in `lcnc_webui.hal`, ready at once — a reader that cannot serve never stops LinuxCNC from starting); no automatic restart; LinuxCNC's cleanup ends it.
- Ownership (R529/R530): an flock on `/tmp/webui-err-reader.<pid>-<start>.lock` (the instance's stable inode) taken BEFORE `error_channel()` opens and held over all NML access, the fd O_CLOEXEC, no children, never unlinked; a second reader exits without reading; a replaced lock path ends the reader (checked twice a second, with the instance's end).
- The drain never waits (MT528-01): a step polls ≤ 64 times, reads ≤ 8 control requests, hands ≤ 64 KiB per socket non-blocking (a partial write continues at its offset), refreshes the ping slot every 100 ms, selects ≤ 10 ms (2 ms after messages). Per stream a bounded ring (gateway 20 000 entries / 8 MiB, observer 4 000 / 1 MiB): a message that does not fit is DROPPED (the newest) with its seq kept, and the stream's loss is the ENCLOSING interval [first, last] with the count and a version. A new version — a NEW loss event — is a drop after a payload got through OR after the loss state was published in a barrier answer or a cut (build reading of v3 §2, decided on milestone 1: a drop behind a proof that named version n never hides under n). A poll that RAISED may have consumed an entry — 2.9.4 `Error_poll` reads the NML entry (emcmodule.cc:1567) before it builds the text (`PyUnicode_FromString`, :1580; non-UTF-8 text raises with the entry gone): its own seq, recorded as lost.
- Logging never on the drain path, nor anywhere on the MAIN thread: a bounded hand-off (deque, dropped and counted — `ld` in the pings) to the `Writer` thread, which does ALL file I/O — it even initialises the trace, so the main thread never writes a trace line; the signal handlers (installed first, before the trace exists) only set a flag — and the end signals stay BLOCKED from `main`'s start until `_serve` re-arms that handler after `import hal` and the component: LinuxCNC's HAL binding puts SIGTERM back to Python's `default_int_handler` at its import (its module init: `(lambda s=__import__('signal'):s.signal(s.SIGTERM, s.default_int_handler))()`), and HAL's unload then ended the reader in a KeyboardInterrupt — `crash.err_reader` in the native small-cap and witness runs at 28090a8d (Codex R536 MT-I70); the writer thread, started while they are blocked, keeps them blocked; the tests' fake `hal` does the same at import; the end is `os._exit` after a bounded join of the writer (1 s), never the interpreter's shutdown (logging.shutdown waits for a handler lock a blocked writer holds). fd 1/2 are an O_NONBLOCK pipe the writer reads into its OWN sink (`err_reader.c.log`), BOUNDED: at most 4 MiB per process (`SINK_BUDGET`); past it the pipe is still read — C writers never block — and the bytes are dropped and counted (`cd` in the pings); a sink larger than the budget from an earlier session is moved to `.1` at the start (at most two budgets on disk). The trace itself is bounded by its rotation (50 MB × 5, crash 5 MB × 5). Coordinator 2026-11-30 (the native course): an unbounded sink filled the disk at ~3 MB/s, and a reader blocked in a pipe write on its main thread outlived SIGTERM.
- Frames (≤ 512 bytes, length + CRC32): `S` STREAM_START first on every connection, `P` a message, `G` ping (`m` its time, `p` the begin of the last GOOD poll, `ok` / `er` the poll counts, `h` the highest seq, `L` the loss, `ld`, `mg` the largest gap between good polls, `z` the begin of the last EMPTY poll), `X` the loss state, `B` a barrier answer (in-band behind message k, answered by an empty poll BEGUN after the request), `C` a cut (in-band; no frame ≤ b after it). Loss and ping travel in the priority slot, only between whole frames.
- Streams: the admitted gateway's (hello naming the instance, SO_PEERCRED) and observers' copies (`/tmp/webui-errreader-obs.sock`, the native drivers, `scripts/test_support/err_observer.py`) with their own bounds — an observer never slows the drain. **The epoch's FIRST connection** receives everything buffered since the reader started, from seq 1 (`c = 0`; overflow a named loss) — a deliberate deviation from v4's STREAM_START wording, coordinator 2026-11-29: startup messages (tool table, startup code) reach the message center instead of an unknown loss at every regular start; the stream stays complete. A RECONNECT keeps the literal cut (c = the highest seq assigned; nothing ≤ c delivered; the gateway books the unknown loss once).

**The gateway's side (`err_client.py`, `ReaderSource` = every Link's `err`).** `ErrSource` is the stream as the gateway sees it; `ErrLink` its ONE connection, started at the gateway's lifespan (it says hello once the instance is bound; a page connect's start is a no-op — never first at a page, where the first writes would meet `starting`), no second in this process: a stream that ended is a dead reader.
- States: `starting` (no stream), `recovering` (a boundary or the epoch's hand-over barrier not passed), `ready`, `degraded` = a STALL (no fresh good poll within T_live 300 ms on the reader's source time, with the good-poll count rising — old buffered pings never count) or DEAD (closed, a protocol error, another epoch). A stall ends only with fresh progress AND a CUT hand-over over everything delivered since; a dead reader is degraded until LinuxCNC restarts.
- **The write admission** (Q528-1 yes): an ordinary NML write only in `ready` with fresh progress — checked at `_cmd_blocking`'s entry and again in the write thread right before the call (`_err_admission`, the reason "Message reader not running — writes paused"). A STOP passes by the CALLER's class, never by the binding op (`state()` is E-Stop and Machine On): `_stop_write` is set by `handle_command` for `_WS_STOP_CMDS` (the stop lane's jobs included) and by `_send_jog_stop` (every jog stop: the stop commands, the lease stops, the disarm / heartbeat-stall stop). No new promise that a stop's NML delivery cannot block while the reader is down.
- **The status cycle** reads the source (`_err_read`; a drain sends its BARRIER after the cycle's status poll and awaits the answer ≤ 0.5 s; ≤ 50 messages per cycle, ≤ 1 000 in a drain), the consumers take the messages in order — the calibration (`_cal_consume`), the Collector and the error booking (`_coord_consume`), the message center (the loop into `errs`) — and only THEN the proof is settled (`_err_settle`: the processed watermark moves, the barrier's verdict) and the decisions run on it (`_cal_decide`: the open run, the candidate, the calibration drains; `_coord_serve_drains`). A cycle that fails between taking and settling abandons its batch: a named loss (`_err_abandon`). **A consumer must COMPLETE** (Codex R536 MT-I67): each one catches its own fault (the status loop runs on), but its failure is recorded (`_err_notes`, err_notes.py; cleared at the cycle's read) and the cycle's settle then abandons the batch instead of processing it — a loss act, every proof in flight fails, a new boundary — and returns "Messages not processed — calibration / coordinates failed", never EMPTY. The class: the calibration's consume, the coordinate observation and its cache check, the Collector, the error booking; the message center's loop has no catch of its own — its fault is the cycle's (abandoned).
- **A verdict is EMPTY** only for a barrier answered in the current epoch, sent inside a released boundary of the current generation, with every delivered message ≤ k processed by every consumer. Loss, an unknown loss at a stream start, a dead reader or an abandoned batch act AT ONCE, once per loss version (`_err_on_loss`): the coordinate ledger books ALL, every calibration and coordinate drain is answered "Messages lost — not proven", every coordinate read in flight fails (`COORD_TXT_LOST`), the calibration's open run ends unconfirmed (`WHY_LOST`). Each of these steps runs whatever another did, each operation on its own; a step that failed makes `_err_on_loss` raise at the end and the loss is **OWED** (`ErrSource.owed`, Codex R536 MT-I68): no release (a CUT that arrives is held), no hand-over (a STREAM_START's unknown loss included), no proof (a barrier sent while owed never proves, `OWED`), no write — state `degraded`, refusal "Message loss not booked — writes paused", banner "Message loss not booked — writes locked"; the consequences are run again from the event loop's own paths (`processed`, `frame`, `abandon` — never the write threads' admission: the steps set asyncio futures) at most every `OWED_RETRY_S` (0.5 s), every step idempotent (ALL booked again, what is in flight NOW failed); one complete run — a retry's or a new act's — covers every act owed before it, and what waited (the release, the hand-over) goes on. A waiting calibration start's LOST counts as given only once its delivery RETURNED (`DrainRequest.answer`, also the cycle's own `serve`; Codex R537): a delivery that raised keeps the loss owed and is delivered again at the catch-up — until it went through, or its waiter ended (the request leaves `_cal_drains` with it): never a lock forever, never a LOST booked but not delivered. A failing message-center notice owes nothing. The message center's words are coalesced per loss EPISODE (`ErrSource._notice`, `_err_on_notice`; operator principle "fewer messages", coordinator 2026-11-30): the episode's first act is said at once, in the episode's own count and range ("Message reader: Messages lost (9 in 17–25)"), its later acts only counted, and its end — `EPISODE_QUIET_S` (2 s) after its last release of b with no new loss (one burst is one episode, however often b is released inside it: the native E = 16 burst released b three times within 80 ms), or at once when the reader is gone / another epoch — says ONE summary when it had more than one act OR its total is not what its first entry said — one loss version that grew after it was said ("1 in 2–2", then 8 in 2–9) ends with "Messages lost (8 in 2–9) in all" (Codex R536 MT-I69; nothing booked for the words); a stall after the release holds the end back no longer ("Messages lost (45 in 17–137) in all", "… — and an unknown number", "… — the reader is gone (…)"): at most two entries per episode; the bookings and the failed operations stay per version. A new boundary b is released only as a COMPLETE prefix (v5 §1): the reader's CUT(b) processed, every delivered message ≤ b through every consumer, and no loss version newer than the CUT's (a late CUT never releases).
- **The banner** "Message reader missing — writes locked" (`evaluate_safety_chain`'s `message_reader`, after the 15 s grace, for `starting` and `degraded`; `recovering` is brief and named in the message center): the banner only — the write lock holds from the first moment; no launcher abort.
- Tests give every Link a READY test source (`link_fixture.PollSource` over the fake channel; conftest makes it the gateway's `_message_source` for the test) — never a default-ready in the product.

**One reader** (MT528-05): `scripts/test_one_reader.py` scans every Python file for `error_channel` of the `linuxcnc` module under any name (aliases, rebindings, `getattr`, `__import__`, a star import; annotations open nothing): only `err_reader.py`. The seven TWP drivers read from the observer socket; the harnesses refuse a second reader before they run (`native_run.one_reader_preflight`, `test_suite.py` live). A second GUI on the same instance (AXIS) or a foreign diagnostic reader also consumes the channel: outside the supported configuration.

**Delivery.** `install.sh` links `err_reader.py`; `native_run.HELPERS`, `live_target.SUITE_HELPERS` (provenance), the install probe's links, `lcnc-stop.sh`. A config WITHOUT the HAL line stays visibly locked (banner, writes refused, stops reachable). The operator machine's loaded HAL copy changes only with the operator's go at an update.

### The safe move-off from a soft limit (SL; plans v1–v5, Codex R539–R545; operator 2026-11-29)

**Why.** An axis parked at a soft limit drifts past it (absolute encoders, motors off: motion copies feedback into command, control.c:1459; the joint check uses eps 1e-12, control.c:1499/1503). LinuxCNC then refuses every world-mode move, and an axis past its AXIS limit but inside its JOINT window freezes in teleop in both directions without a word (axis.c:621). The operator decided: no tolerance — a safe move-off (2026-11-29).

**The state** (`soft_limit.py`, pure; `limit_state` in the status): per wire axis of a PROVEN identity mapping (`_sl_mapping`: every axis exactly one joint, WEBUI_JOINT_AXES or trivkins' coordinates) on a homed machine, the commanded joint position past its joint window by more than 1e-12 or STRICTLY past its axis window (exactly on it is no state: teleop moves off it). `joints_beyond_limit` is DERIVED from it on such a machine (one decision). `null` = unknown (limits unread): every homed jog closes.

**The move-off.** While a state stands the ONLY start admitted is that axis's away jog — ONE bounded joint step to the common interval of both windows, L = max(J_min, A_min), U = min(J_max, A_max), target L + m (or U − m), m = min(1 mm in machine units | 1°, (U − L)/2). It CREEPS (machine day 2026-12-05 M6, operator 2026-12-06): at most 2 mm/s for a linear joint, 2°/s for an angular one — `soft_limit.creep_speed`, in machine units through STAT's `linear_units` / `angular_units` (an inch machine 2/25.4 in/s), never above the slider's speed; unread units refuse ("X units unread — wait for status"). The slider's own 50 mm/s made the 1.5 mm step a jerk on the machine. Everything else is refused with a reason: the toward direction, another axis, a diagonal, a lease-less `jog_cont` (a script's), a step that stays in the overshoot or ends past the opposite bound, a synchronized home group (the reader's `home_seq_<j>`, one fresh snapshot; unread closes), contradictory windows. The final admission in the write's thread refuses ANY change of the four bounds (exact) and checks the fixed end against the ACTUAL bounds by strict comparisons — and takes the FULL preconditions again on its own reads (Codex R545 MT-I71): STAT standing (`inpos`, |`current_vel`| ≤ 0.001) and a CURRENT witness at rest equal to STAT's `joint_position` exactly. Current means the reader's newest snapshot on the LIVE connection (`HalBridge.reader_current`, Codex R547: the connection's generation is bumped when it is admitted and the moment a loss is detected — EOF, an error — before the cleanup awaits anything; a re-registered reader has no "now" until its first snapshot; the cached `reader_state` is history only) carries the bracket, arrived within 0.25 s, and is the history's newest read: a lost reader or a newer snapshot without the bracket is unknown NOW — the history never stands in for it; a new Link starts a new history. The status loop and the write's thread take the reads under ONE lock (`_servo_lock`); an older snapshot taken late regresses neither "now" nor the history's order. Joint mode is confirmed before, and so is a standstill on such a witnessed read.

**The record** (`_move_off`, `move_off` in the status) has two halves. The MOTION half is reserved in `_cmd_blocking`'s `began` (the open send reservation) and booked in `written` only with a NEW int serial (`emcSendCommand` sets it only after a successful channel write); a raise after the reservation, or an unchanged serial, leaves it `unclear` — the axis is booked as jogging all the same, so its release, a disarm and an operator's stop write their stop (R704 MT-I160); only an Abort's proof ends an unclear record, a failed stop leaves it unclear. It ends ONLY by a proof: `done` (a HAL read after the booking at T within TINY_DP, at rest), or `stopped` / `not run` / `aborted` (that stop's or Abort's own serial seen EXACTLY as DONE, then a witnessed HAL read — clock ≥ base + 1.5 periods, base read after the DONE — at rest; a time-valid read that still MOVES does not end the search, the next one is judged as it comes, Codex R545 MT-I73), or `machine_off` (task OFF / E-Stop: motion COMMANDS disabled — no claim of a mechanical standstill). A passed echo, a failed stop (`stop_failed`, the danger line) or a link change (`unclear`, the old owner invalid, no position proof on the new link) never ends it. An unmoved joint after its step's DONE gets ONE fence stop (a trigger after 100 ms, never a proof). The GESTURE half dies at the release, the lease's end or expiry, a reversal, an Abort's arrival; a step's when its record is MADE, whatever its write's outcome (Codex R545 MT-I74: an unclear step kept a gesture no packet would end). The record ends when both are finished; in between (`spent`) the held gesture's updates are absorbed and every start is closed.

**The witness** (plan v5 §1.3): `webui-servo-clock` (integ, in = 1, addf'd after motion-controller in `lcnc_webui.hal`) and the reader's `servo_read` bracket — monotonic r0, the clock, every joint's `pos-cmd` / `vel-cmd` / `in-position`, the clock, monotonic r1 — read INSIDE one snapshot. The bracket proves a freshness LOWER BOUND per pin read, not an atomic set. STAT's motion part never carries a proof: `emcMotionUpdate` can fail and task still publishes echo and DONE (taskintf.cc:1998–2010). Without a fresh, advancing clock the move-off is closed (D-SL-5, "Move-off needs the servo clock — see HAL setup"); the clock reaches a machine only with the operator's go at an update. The witness is asked BEFORE any write of the move-off (no switch to MANUAL or FREE first): a machine without the clock answers the away jog with that reason and writes nothing. Proven natively on a copy without the three lines (`sl-noclock`, R549): the gateway ready, the reader fresh, no safety-chain banner, the reader logs the missing clock once (then its 30 s reminder); with no limit state the ordinary jog runs in teleop; with a state the away jog (held and step) says NO_CLOCK — never "wait for the HAL reader" — and nothing moves.

**The latch.** From a record stop's `began` to its exact DONE (bound 0.5 s, a link change, an Abort, the record's end) the gateway's own non-stop NML writes are refused ("Stop being confirmed — try again", `fence.write_held`); stops and Abort never wait; `_cmd_lock` is not held for the observation. STAT reports DONE only once motion is DONE — every joint in position (emctaskmain.cc:3551–3560; taskintf.cc:980–984, 1610–1613, 2073–2090) — so a stop's exact DONE comes only at the rest: braking longer than 0.5 s outlives the latch (native `sl-slow-stop`), and an own non-stop write after that passes the stop's echo — the record goes `unclear` and only an Abort ends it (closed, never open). Codex R547: the 0.5 s bound STAYS — no extension from a computed braking time (no proof motion processed the stop); the timeout neither ends the record nor claims a result; this is a named operating rest, and a change of the latch brings its guard.

**The exceptions.** A KNOWN non-identity mode (TCP / TOOL / Plane) keeps today's joint-window recovery (twp_buttons_check.py's soft-limit case certifies it); its axis-window state is closed with a reason. An identity machine without a proven mapping closes with a reason — never a guessed joint-mode fallback. UNKNOWN kinematics (a switchable machine, a stale reader) jog in teleop only while EVERY mode's own calculation finds nothing on one read, else every axis closes with "Kinematics unread — wait for status"; an UNSUPPORTED mode closes the `jog` class itself (both: "The jog's choice at every write"). Teleop returns only with no record and a confirmed standstill — on the proven identity machine also no limit state — admitted before the queue AND inside the switch's own write on the current controller read, in both TELEOP-return branches (`_teleop_return_admit`, Codex R547: standstill lost after the preparation wrote the switch and the jog); the switch into FREE carries the jog's class admission too. On the proven identity machine with no state on the CURRENT read the ordinary jog runs in TELEOP only — an older published `joints_beyond_limit` never opens a FREE jog there; the mode a jog was chosen under is re-admitted at its write (Codex R545 MT-I72; every jog since the admission package stage 2). The move-off's own REASON is asked again at each of its writes, the switches to MANUAL and to joint mode included (`finding_admit`, Codex R694 MT694-03): the axis still maps to this joint and still stands past that limit, the same way off it — gone, reversed or unread, nothing is switched for it.

**The WebUI** (`jointJog.ts`): ONE rule per button, its direction included — package E's axis rule before homing, the soft-limit rule homed — for the strip, the keyboard and the gamepad. The gamepad evaluates a gesture's leaving axis and its reversal STOP before the start block (Codex R542 (c)): a stop never waits on an admission. A HELD strip button stays live for its whole press (Codex R545 MT-I75): a refusal published during the press (its own move-off record) would disable it — a disabled button swallows the captured pointermove, the slide-off stop — so it shows from the release on. The banner names the axis, the amount and the open direction; the one admitted direction's button jogs in amber (`isMoveOffDirection`, the `warn` variant — M6, operator 2026-12-05), every other keeps its look and says why it is closed.

Tests: `test_soft_limit.py`, `test_sl_gateway.py`, `test_sl_reader.py`, `jointJog.test.ts`, `soft-limit.spec.ts`; the feasibility probes `~/claude-work/softlimit/r20261129T123048` (14/14), `r20261130T092523` (W1–W5).

### The watchdog's receipt-gap telemetry (Codex R567 Q567-C1)

**Why.** The guided acceptance needs a POSITIVE bound for the watchdog's heartbeat receipt in a phase (every True-to-True receipt gap < 201 ms). The watchdog's own log channel (`hal_watchdog.log`) is silent when all is well and swallows its own write errors (`_hb_recv_print`), so the absence of an `[HB-RISING]` line proves nothing (R567 MT-I87). Codex R567 agreed a small telemetry package with review: the value with a verifiable period, a gap across a summary boundary kept, a lost summary or a restart no bound, conservative rounding, bounded memory in the existing receipt path, emitted through the existing `wd.tick_summary`, no new output per heartbeat, no new wait, no decision on it.

**What the watchdog carries (`hal_hb_gap.py`, `HbGapTracker`; no change of behaviour).** `_consume_buf` stamps every True heartbeat right AFTER `comp["heartbeat"]` is written (a False, a repeated frame without `heartbeat`, a cut frame stamp nothing); `_wd_extras` merges one snapshot into each `wd.tick_summary` after the existing fields. Every record of a process:
- `seq` 1, 2, … — a missing number is a lost summary; `boot` = `"<pid>:<start_ns>"` — a new value is a restart (seq restarts at 1, nothing carries over, its first True is measured from its own start);
- `t0_ns`, `t1_ns` — the window on CLOCK_MONOTONIC (`time.monotonic_ns()`, exact integers; the same clock an evaluator rebuilds as `boot.t0_mono * 1000 + t_mono_ms` in ms); t0 is exactly the previous record's t1, the first record's t0 the tracker's start;
- `true_n` — the True receipts in the window; `last_true_ns` — the last one so far (`null` before the first);
- `gap_max_ms` — the longest True-to-True gap that ENDED in the window, rounded UP to the whole ms; the window's first gap counts from the last True before it, whichever record that was (a gap across a boundary keeps its full length); `null` when no gap ended there — never 0;
- `open_gap_ms` — t1 minus the last True (before the first: minus the start), rounded UP: the gap still open at the window's end;
- `gap_err` — only after a failure inside the tracker, in every later record: no bound from this process. A snapshot that fails itself is `{gap_err}` alone and commits nothing.
Rounding: instants are exact ns; durations are ceil'd to the ms, so `gap_max_ms ≤ 200` proves every such gap ≤ 200 ms (< 201 ms). The tracker is never reset by a gateway's admission or EOF (unlike `_last_hb_recv_true`, which the `[HB-RISING]` line uses): a gap across a reconnect stays one gap.

**The evaluator's rule** (the reference reader `phase_bound` in `test_hal_hb_gap.py`). For a phase [A, B] on CLOCK_MONOTONIC: the chain starts at the LAST record that ended at or before A and had seen a True (`last_true_ns` set — a gap open at A then began at a True of this boot and is measured in full), and follows `seq + 1` of the same `boot`, each `t0_ns` equal to the previous `t1_ns`, until a record ends at or after B. No such head, a missing `seq`, a broken chain, a `gap_err`, or another boot's record touching [A, B]: NO bound. Otherwise the bound is the largest `gap_max_ms` and `open_gap_ms` of the chain after its head: every gap that ended in (head.t1, last.t1] in full, and the part up to last.t1 of a gap still open there; an evaluator that needs the FULL length of a gap open at B follows the chain to the first record after B with `true_n > 0`. A record whose emission was dropped (`trace.write_lost`) shows as a missing `seq`.

**What it is not.** The quantity is the True RECEIPT as the watchdog applied it — the `[HB-RISING]` quantity — not the HAL oneshot's retrigger gap: `lcnc_webui.hal` retriggers `oneshot.0` on both edges, and a repeated True is a receipt but no edge. Telemetry only: the tracker is referenced in exactly three places in `hal_watchdog.py` (its creation, the stamp alone in `if _new_val:` right after the pin write, the merge in `_wd_extras`) — an AST guard holds that; nothing branches on it or writes a pin from it; its methods never raise (a failing clock becomes `gap_err`); it holds nine scalars (`__slots__`), does no I/O and adds one vDSO clock read per True receipt.

Tests: `test_hal_hb_gap.py` (the tracker against an injected clock — a fresh control, a gap across one and across several boundaries, missing True receipts, a lost summary, a restart under the same pid, the rounding, a failure inside, bounded state, a pure module; the watchdog's own `_consume_buf` and `_wd_extras` executed from its source — stamps from True heartbeats only, after the pin write; the pin journal, the diagnostics and the reset pulse identical with the real tracker, a no-op one, one whose clock raises, and the parser with the stamp stripped; the three-references guard), `test_helpers_admission.py` `TestWatchdogGapTelemetry` (the real watchdog under `fake_hal`: consecutive seq under one boot, the chained windows on the trace's own clock, `true_n` summed = the True heartbeat pin writes, the last stamp after the last True write, a gap across a gateway's reconnect counted whole; a restarted watchdog a new boot with seq 1 and no True). A harness that executes `_consume_buf` from the source (test_button_gates' `receiver()`, which r208 shares) gives it the real tracker as `_hb_gap` — a True heartbeat stamps it.

### The deciding fields at the write (admission package stage 1; plans v1–v3.3, Codex R682–R686)

**Why.** The dispatcher judges a command on the PUBLISHED snapshot — up to a poll old (33 ms in MDI / AUTO, 200 ms in MANUAL at `_IDLE_POLL_HZ`) — and several handlers built their order from it and wrote without judging again: → Zero planned from the snapshot's fixture (a G55 since then still got G54's return angle; an unread fixture planned 0°), the frame choice sent M430 on a plane cleared since, Compensation ON reached HAL tilted, a method change reached it with the compensation switched on since. Five reproductions were red at c6ecb81d (`test_admission_fields.py`, the R647 class).

**The current read** (`_controller_read`): ONE STAT poll and ONE fresh reader snapshot of the LIVE connection, built into a `MachineState` by the snapshot's own rule (`_policy_state_from_payload` over a payload-shaped read; `status_runtime.policy_reader_fields` makes the reader half — `test_admission_fields` holds it equal to the status build). Each field unknown on its own: a missing reader closes only the gates that need a reader field (the kinematics on a switchable machine, the compensation, the plane, the tool-change request) — a jog, the mode choice, the manual spindle, `set_kins_mode` 0 / 1 and → Zero on a fixed machine stay open. Power is the stricter of the poll and the snapshot (the HAL safety chain is the snapshot's). `_gate_on(gate, read)` judges a gate on it and traces `policy.controller_refused` when the snapshot would have admitted.

**The write's own status channel** (Codex R695 MT-I145): "ONE STAT poll" holds only if no other thread polls the same object while its fields are read one by one — the status poller did, and a jog took the world position of one poll and the joints of the next: started, though each poll alone refuses it. A `Link` therefore carries four `linuxcnc.stat()` instances (`watch_status` is the poller thread's for run from line's open spindle records, R760 MT-I230; `file_status` belongs to the thread that writes or reads a file for a command while a stop may write beside it, 3b-3; each has its own NML channel and its own copy of the status, emcmodule.cc `Stat_init` / `poll`): `status`, shared by the poller and the event loop, and `write_status`, which only the thread that writes reads. `Link.stat` is the right one for the thread that asks (`_writing`, a `threading.local` — not a context variable: a callback the writer hands to the loop would take it along), so every reader below an admission, a booking or a `written` hook needs no parameter and no change. `_in_write_status(conn, fn)` runs `fn` in such a thread and waits for its end: `_cmd_blocking`, `_admitted_hal_call`, both tool-table writes, the tool metadata's, the coordinate read's three proofs — all under `_cmd_lock`, so one at a time. A program, macro or settings write (HTTP) holds its own lock, not that one, and reads the shared status: one controller field (`interp_state`) after its own poll, so nothing can mix; the feature switches read the standstill's two besides and send nothing. A field is what a poll of THIS write gave: the first read polls when nothing did; after a failed poll every field is unread, never an earlier write's value. A second writer at once is a defect: traced (`lcnc.write_status_in_use`), its status unread — an admission refuses, a stop still goes out. `tool_table` alone is no copy (the binding reads the mmap). Tests: `link_fixture` gives every test's Link both channels over its one fake, the writer's a copy made at the poll, and `conftest` fails any test in which a writing thread read the shared one — also a worker that works under `_cmd_lock` and never asked for its own channel (`link_fixture._MAY_READ_SHARED` names the ones that may). Not covered: a decision made on the LOOP from several fields may still join two polls. The jogs', the program starts', the HAL writes' and the tool table's are asked again at their write; those inside a sequence (run from line, the position a G30 capture takes) belong to stage 3.

**The reader for an admission is bound to the connection** (Codex R682 MT682-04, R683 MT683-01): `_reader_fresh_snapshot` / `_reader_fresh_get` read `HalBridge.reader_current` (the newest snapshot only while the connection it came on is the live one) and its age against `stale_sec` (2 s: normally one reader period, on a connected but stalling source up to 2 s). From a detected loss, and after a re-registration until the new connection's first snapshot, there is no "now" — though the cached history (`_reader_get`, the published `reader_fresh`, the banner) may still read young for up to 2 s. Every policy reader reads this view: the start predicate, the tool table's M6 term, the feature switches, `require_no_eoffset` (the pin AND whether the reader answered from ONE read, MT684-03 — on XY a missing snapshot and a fresh one without a Z pin differ), the tool-change request, the reserved-fixture heal, `_sl_start`, `_home_sequences` (Home per axis closes at a loss — the display included, intended, R684 note), the macro's jog check, the capture's kinematics. The poller and `_coord_stat_side` keep their own contracts.

**Three classes of write** (plan v2, agreed R683):

| Class | When | Checked in the write's thread |
|---|---|---|
| E — first write | the first write of an order, or a write after every earlier one was awaited to DONE | the full gate and the basis the order was built on, on a current read |
| F — continuation | the order's own accepted sequence after a `wait=None` write (stage 3: M6 → G43) | the Link and this step's expected state, no idle term |
| N — bookkeeping | a stamp, a read-back, a second synch, `#3116=0` after an abort | never gated; a failure gives partial / `confirmed: false`, never `ok: true` |

**Stage 1 — the single writes** (this package; stages 2 jog and 3 sequences have their own rounds):
- **→ Zero** (E): the plan is made from the current read — the class `goZero`, then the frame and the active fixture's stamp; an unread fixture refuses ("Active work offset not read — try again", MT682-04; a known fixture without a stamp keeps the agreed 0° rule). The switch to MDI and the call are admitted on a read in their threads that must plan the SAME lines for the SAME active fixture (two fixtures of one angle plan one line for another X0 Y0, Codex R687 MT-I141), else "Frame or work offset changed — press again".
- **The frame choice** (`set_kins_mode`, E): `ready`, for Plane also `plane_frame_check` on the current read with the plane's orient stamps (`twp_pose_a/b/c`) as the basis — a new orient between the check and the write: "Plane changed — select again".
- **The compensation's HAL writes** (E, `_admitted_hal_write`): the compensation ON — `ready` and the rotaries parked from the same poll (`_COMP_TILT_REFUSAL`); OFF asks no machine state (the safe direction), only the command's right (stage 3a); the method — `probe` (the compensation from the current reader). The message runs in `asyncio.to_thread` with the Link the command started on, compared before and after the admission (`_cmd_blocking`'s rule).
- **The tool-change confirmation**: the request pin and the prepared tool from ONE fresh snapshot, the same request number, not yet confirmed — before the queue and again in the thread (MT683-02); withdrawn or replaced: nothing sent, nothing booked. The message and its booking run as ONE inner task awaited to its END under `_cmd_lock` (`_thread_to_end`, MT684-02): a delivered confirmation is booked before an abort propagates — a second client's confirm of the same request is refused.
- **The abort sign** (R685): each client command carries a `threading.Event` (`_cmd_abort_sign`, `ClientState.cmd_abort_sign`); `_admitted_hal_call` checks it first and after the admission — a write that had not begun when the abort was asked for is never sent late. A cancel reaches a command only at the loop's next steps while its thread runs on, so the sign is set in the step that DECIDES, never in the one that cancels: the preemption sets it directly; every end of a connection goes through ONE step, `_connection_ends(client, why)`, called before anything is awaited — a terminal send outcome (before the close 1011), an evicted silent client (1000), the server's cancel of the endpoint (before the goodbye and 1001), the lifespan's teardown (before its broadcast) and the endpoint's cleanup (R687 MT-I139, R688 MT-I142). From then on (`client.ending`) the worker begins nothing more of the queue and names each dropped command once (`_drop_at_end`); a stop still runs (`_kept_at_disconnect`); the connection's jog leases are ended in the same step — `jog_change` is a stop AND a start (R689 MT-I143). The sign guards HAL writes only: an NML write of the command in flight ends with that command's cancel, at the cleanup.
- **Step and Resume** (MT683-03, MT684-01, MT685-01, MT686-01): a pause is `interp_terms`' `is_paused` everywhere (the flag OR `INTERP_PAUSED`). A Step in a pause is admitted by the resume class (`_BASE + interpreter known + paused`: no homing, no new start); a Step from idle by the step class AND idle without a pause (`_step_start_refusal`) to the AUTO write; Resume by the resume class. The branch's intent ("continue" / "start") reaches the run record (`_begin_run_basis(intent=)`): a continuation keeps `_run_basis` exactly as it is, None included, and returns no record (a later refusal must not mark a running run unsent); a start whose record poll shows another branch is refused before AUTO ("Machine state changed — press again"), one whose record poll fails too, with its own reason ("Machine status not read — try again", R687 MT-I140: no change is proven). A program start (no intent) keeps the old rule.
- **The status build's soft-limit callback** gets the policy it has just built (`get_soft_limit(pstate)`, MT648-04): the first poll after a frame switch judges the limits in the new frame.
- **The feature jobs and the calibration job** add their command's gate on a current read to their admission; the calibration's machine write (`_cal_write_machine(gate=)`) judges its OWN command's class there — Apply `ready`, Reset `probe` (R687 MT-I138); the record is stored before, so a refusal is `saved_not_written` with the reason.

**Cost:** one STAT poll and one reader snapshot per `_controller_read`, in the write's thread. An admission may read more than once: a Step from idle also reads the kinematics (`_program_start_refusal`), a feature job also polls the interpreter (`_interp_idle_refusal`). The poller is unchanged.

Tests: `test_admission_fields.py` (the reproductions, a change between the build and the write per site, the preemption cases with the held work released at once, the record's intent, the soft-limit callback, no new refusal on the 3-axis non-switchable profile); `reader_fixture.ReaderStandIn` scripts the bridge's two views (`lose()` / `reconnect()`), `tool_io_fixture.publish_reader` serves the live view too. Native: → Zero and the frame choice on the TWP profile, the compensation ON / OFF and the method on the 3-axis profile.

### The jog's choice at every write (admission package stage 2; Codex R682, R683, R693, R694)

**Why.** A homed jog chose its mode (teleop or joint), its target and its step's travel from the PUBLISHED `joints_beyond_limit` and asked nothing of it again: an old list opened joint mode inside the window, and what changed between the choice and the write — a new joint or axis past its window, TCP to TOOL, motion fallen back to joint mode — went out with it. A value that was not read counted as inside.

**The basis** (`_JogBasis`, from ONE `_controller_read`): the semantic kinematics in full (0 identity, 1 TCP, 2 TOOL; None unknown), the limit states (`_sl_states`), the joints outside their own window with the side (`joint_window_sides`; the proven identity machine's follow the COMMANDED positions like its states, G1; every other's the feedback). None anywhere is "not read" — missing, not finite — and refuses ("limits unread"). Chosen once per command: no finding → teleop; 1 or 2 with a joint outside → joint mode; a proven identity finding → the move-off.

**At every write** — the switch to MANUAL, the teleop / joint switch, every axis' start — `_jog_basis_refusal` judges it again on that write's own read (`jog.basis_changed` names both):
- the kinematics are the prepared ones ("Jog mode changed — jog again");
- teleop needs every window free, at every axis;
- joint mode needs no axis window violated and the same joints outside on the same side; only a joint this command already STARTED may have come back inside;
- each start needs motion in the chosen mode; a switch that did not take refuses (it used to send the other kind of jog). The joint jog before homing holds its motion mode too.

**Kinematics unknown** (MT694-01): free only when the identity machine's calculation (it needs the proven mapping), the world window and the joints' feedback are all read and empty on one read (`_sl_unknown_kins_states`) — the world window alone hid an identity machine's joint less than the feedback's tolerance past its window, or ahead of its feedback. Any finding closes EVERY axis, in the published `limit_state` as at the write, and nothing is switched for it. A machine that declares no switchable kinematics is identity without a reader.

**Kinematics unsupported** (semantic 3, MT694-02): several raw modes share the 3 (raw 2 and 3 on a TRT machine), so it proves neither identity nor its opposite and a change between them compares equal. The `jog` class itself is closed once homed (`_R_JOG_KINS`, "Kinematics mode N unsupported — select Machine"), inside every window too; the stops and the joint jog before homing stay open. A joint left past its window there comes back after Machine is selected.

Tests: `test_jog_admission.py` (Codex's probes as behaviours, at the first and the second write), `test_command_policy.py`, `test_gateway_util.py` `TestJointWindowSides`.

### Who may write, asked at the write (admission package stage 3a; plan v5, Codex R696–R700)

**Why.** `armed` was asked when a command was dispatched and never again. A disarm went through the command queue: behind a measuring routine it took effect when that routine had ended, and what stood before it still wrote. A disarm, a lost heartbeat or a closed page between two writes of ONE command (T5 M6, then G43; the measurement, then the program start) stopped nothing. An `arm: true` that had waited through a disarm armed again. And an automatic jog stop went to whatever LinuxCNC connection was published at that moment.

**Every write carries exactly ONE right** (`lcnc-gateway/arming.py`, pure; the gateway's context variable `_write_right`), and it is the LAST question in the write's own thread (`_write_refusal`, beside the jog lease; a HAL message in `_admitted_hal_call`). No right at all is a defect: refused ("Not sent — no permission for this write") and traced `write.no_right`.

| Right | Set by | Holds while |
|---|---|---|
| `CommandRight` — a client's command | the reader, when the frame is RECEIVED | the connection is armed and not ending, its revocation number is the receipt's, and three Links are one: the receipt's, the arming's (`armed_link`), the published one |
| a stop (`_stop_write`) | the stop commands' dispatch, every jog stop | always |
| `FollowUp` — a write owed after something the machine already took | the closed list below | its own Link is published, and only for the calls it names |

`require_armed` asks the same right in full, so a command still in the queue answers "Not armed — press Arm" and nothing has to be dropped — and a handler with no right, or with one that stands for something else, does nothing at all: the latch reset's pulse and the shutdown leave in the handler's own step, where no write thread asks after them (Codex R701 MT-I148).

**Disarming acts at its receipt.** `_revoke(client, why)` is the ONE place that disarms, synchronous in one step of the loop: the revocation number rises (armed or not — a queued `arm: true` loses its right too), `armed` and `armed_link` go, the jog leases end, the session's resume entry is made or dropped. A disarm frame (anything but the literal `armed: true`) never enters the queue: no full queue, no Abort and no closing connection can lose it. The ways and what they leave:

| `why` | Jog stop owed | Resume entry |
|---|---|---|
| `disarm` (the button, inactivity) | yes | yes |
| `disconnect` (`_connection_ends`) | yes | only with a heartbeat ≤ 2 s old at that moment |
| `hb_stall` | yes | dropped |
| `not_connected`, `link_changed` (the status loop: the arming's Link is gone) | no — the old joints' numbers are not the new Link's | dropped |
| `shutdown` | no — the HAL chain owns the motion | none |

**The owed stop** is a task of the GATEWAY (`_settle_disarm`), created in the same step, its first await `_cmd_lock`. The lock hands over in order, so a jog received after the disarm stands behind the old stop and an `arm: true` need not wait for it. The disarm is answered when its stop has ended (`armed` = the state then; `stop_failed` names the axes whose stop did not go out — their booking stays, `ok` stays true). Unchanged limit: the stop covers every jog booked on that Link, also one of another armed connection (a connection's end noticed late).

**Arming** (`_arm`, the ONE place) stays in the queue and is one step without an await: no trip waiting, not ending, the receipt's revocation number and Link still good — else "Disarmed meanwhile — arm again". It arms on the Link that was CHECKED — the receipt's, for a resume the entry's —, compared and armed under `_link_lock`: a connect publishes in a thread, also between the question and the arming (R701 MT-I147: the resume checked one connection and armed on the next). A waiting `arm: true` drops at an Abort (Q505-1); taken by the worker and not yet begun, the Abort cancels it; begun, it is done in that step. `_WS_NO_PREEMPT` is the stops alone.

**Resume after a reload** (`ResumeHolds`): one entry per session, by its OBJECT, locked until the stop it owes has ended, then 10 s. A newer disarm replaces it, any arming drops it, a stop that ends late finds another object and opens nothing. Only a connection's FIRST `hello` resumes; what arrived before it stays closed. Denials are traced by reason (`session.resume_denied_…`: `not_first`, `unacked_trip`, `no_match`, `stop_pending`, `expired`, `link_changed`).

**A call that came back need not have sent anything** (Codex R712 MT-I170). LinuxCNC's binding writes a command into the channel and, where that fails, returns all the same: `emcSendCommand` ends before it takes the new serial, and every method drops its result (emcmodule.cc; `CMS::write_raw` numbers each written message anew). So the write thread compares the serial before and after the call: the same one means nothing went out, and the call counts as one that raised (`_NotSent`, "Not sent to LinuxCNC — try again", `lcnc.write_not_sent`) — for every command, in the one place they all pass. An Abort that was not sent keeps the jogs booked and leaves their leases owed; a jog stop keeps its axis booked and the other axes are still stopped; Home is held back; an MDI no longer reads the end of an older command as its own. A program that was not opened is no load: a file of that name open later is another's, and the program before it is not loaded either, as after LinuxCNC's own refusal (R713 MT-I172; recorded in the write's thread, so a cancel loses nothing of it). A tool table's load that was not sent is refused, its reload after an edit "not sent". An E-Stop lets the HAL chain down at the end of its turn whatever became of its command, also without a connection to LinuxCNC (`_estop_holds_hal`, R713 MT-I173); the answer names what failed, and no jog lease counts as stopped by it. A serial that is no number concludes nothing. What a new serial does not say: that LinuxCNC has acted on it. Opening a program writes two messages; where only the first went out the serial is new, and the interpreter's own record decides about the load, as always.

**Automatic stops write on THEIR Link.** `_send_jog_stop(conn=)`: a disarm's on the Link the client was armed on, a lease's on its booking's, the move-off's fence stop on its record's — the channel itself, never `link()`. The write refuses once that Link is no longer published, the booking stays, the failure is said once. What the new connection shows says nothing about the old one's jog: whether there is still something to stop is asked only on the booking's own Link. The operator's own `jog_stop` / `jog_stop_multi` acts through the connection there is — on a jog of a former one only where its address is found again (`_jog_found_again`: the new connection read, motion in the mode the address belongs to, and the declared mapping, read anew, giving exactly the booked number). Else the reply names the axis and the jog stays booked; an Abort ends it whatever its address (R711 MT711-03; it used to write the old number through the new connection).

**Beside the queue** (a protected settings section, another device's change): the frame's own right, taken in the reader, AND armed at the receipt (`_beside_refusal`) — an `arm` still queued then opens nothing there. Own-device sections need neither arm nor Link. HTTP and the page-exit beacon are unchanged: armed now, at the commit (`_writer_refusal`).

**Follow-ups** (the closed list; each begins only at its proof and covers one read job or line):

| Name | Begins at | Exactly allowed |
|---|---|---|
| `wcs_read_back` | the confirmed rows of a set or clear | the synch; on the Python path the read job for those rows with its forced MDI |
| `touchoff_read_back` | RCS_DONE of the write | the read job: the target and the active row, the plane way's rows |
| `wcs_stamp` | the confirmed target rows | the stamps of those rows |
| `g30_confirm` | RCS_DONE of the write | one `task_plan_synch` |
| `skip_flag_clear` | the own set line has BEGUN | `#3116=0` with its MDI switch |
| `tool_table_reload` | the file replaced | one `load_tool_table`, its admission comparing the file again ("Tool table file changed again — load it in LinuxCNC") |
| `reserved_fixture_heal`, `toolsetter_read_back` | planned by a task of the gateway, the Link held from then | MDI and `G54`; one `task_plan_synch` |
| `comp_reload` | a scan's end, the Link held before the file is read | the reload pin |

The first synch and the write of `set_g30`, the reads the operator asks for, every parameter line before a routine and the precautionary flag clear of `_start_guard` stay with the command.

**HAL outputs.** The compensation ON, OFF and its method and the tool-change confirmation go through `_admitted_hal_write`. E-Stop reset asks before the pulse and before the NML reset (between them: "Disarmed — NML reset not sent"); shutdown right before its request; the sim trip before `unlinkp` and before the set, and the reset follows every set that began. Heartbeats, `connected`, the E-Stop and the withdrawn confirmation ask nothing; the reader's three set-up calls only arrange what is read.

**A right lost in the middle of a sequence**: the next write does not go out and the reply names what did — "T5 sent, length offset not set — disarmed"; "Only G54, G55 cleared — disarmed"; "Capture stopped after G69 — disarmed". Run from line: the measurement ends (a program already running runs on), then no spindle, no AUTO; the skip flag is cleared and the phase names the reason. A jog of several axes starts no further one and the started stop, under a lease or without one (a script's jog-until-stop, `_stop_cut_start`, R702 MT-I157); a stop that could not go out — its connection is gone — is the answer: "Jog stop failed — press E-Stop if it still moves" with `stop_failed`, the axis stays booked, the new connection gets nothing. A STEP of several axes has nothing that ends it and says which ones went ("X step sent, Y not — connection changed": asked again unknowing, X goes twice as far; an axis named twice is counted, "1 of 2 steps sent (X) — disarmed"); a step whose write itself raised is neither: "X step sent, Y unclear, Z not — no channel" (R703 MT-I157), and such an axis — a step, a continuous jog or a soft-limit move-off — is booked as jogging, so every stop reaches it (`jog.write_failed`). Booked in the write's own thread (`_cmd_blocking(raised=…)`, R704 MT-I160): a connection that ends while the call runs takes the exception with the handler, not the booking. A step whose write raised leaves a jog already booked on that axis to its owner only where one stop ends both — the same joint or axis number on the same LinuxCNC connection; an older row with another target gives way, or the stop went to the joint the machine no longer jogs by (R704 MT-I161; motion lets no jog of the former mode run on: joint → world is taken only in position, world → joint ends every axis jog, control.c `set_operating_mode`, command.c `EMCMOT_FREE`). The move-off does not jog after its mode switch. A LinuxCNC connection that changed or went between two steps is the SAME cut, wherever the sequence notices it — at the refused write, where `link()` is asked again, at a read in between ("… — connection changed"): `_NOT_WRITTEN` = the refused write and the lost connection, and no handler of the gateway catches the first alone (R701 MT-I149, guard in `test_write_right.py`). What follows a write that DID go in names it as written: a touch-off "Work offset written — connection changed, not read back" — asked AFTER the read too, before every success: what a read through a replaced connection showed is not taken over, the row and its stamp together (`_owned_store`, R702 MT-I156), and a plane capture says "Plane captured — connection changed, offset not read back" —, G30 "G30 sent, not confirmed — connection changed", the E-Stop reset "Connection changed — NML reset not sent" (its connection is taken before the pulse). → Zero is ONE routine in both frames: once sent it runs to its end like a program.

**A program load is a load from its open's BEGIN** (R701 MT-I150; `gateway_util.LoadedProgram`): the durable proof of the old program is withdrawn before anything goes out, but the window in which an open file counts as THIS load opens in the write's thread, after its last admission, with the load's own generation — and only a status whose read began after that counts. Refused before it, nothing was sent: the program loaded before stays the loaded one and its proof is written again; a file the interpreter opens for its own reasons meanwhile is ignored as ever. Once begun, LinuxCNC's ANSWER decides (R702 MT-I153): while the handler waits for it no name takes the load over, a refusal holds whatever was open in between, and only a load without an answer is left to the observation — against the file read right before the open, on the write's own channel. The answer is kept where it is read, in the write's thread (`_cmd_blocking(answered=…)`): an abort that ends the handler right after it loses the reply, not the refusal (R703 MT-I153). An unload refused before its first write leaves the program loaded the same way. Begun and unclear, the old proof never comes back by itself (R18 XZ-08).

**No stop waits for the load record's disk** (R703 MT-I158 / MT-I159; `handle_command`): a load and an unload pass `_cmd_lock` twice. The first pass admits and begins the change, the lock is released, the old proof is withdrawn (2 s at most), and the second pass asks everything again — the writer's arm, the starts, the interpreter — before the write; `program_changing` holds across both, so no other load, unload or program write comes between ("A program is loading — wait"). Under the lock a jog lease's stop came 1.5 s late behind a disk that did not answer. The withdrawal runs on a thread of its own, one at a time: a load while the last withdrawal still waits is refused at once — in the threads the commands are written from, refused loads filled them all and an abort found none. The client's own later commands stay in order behind its load, as behind any command of its own; an abort and an E-Stop end it, and a jog let go meanwhile stops with its lease (measured: 0.5 s after the release).

**The command lock lends the channel to the stops** (R704 MT-I162; `command_lock.py`). What a command has begun must stay one step for every other command — the tool table replaced, its reload still to come —, yet for the length of a file access LinuxCNC's channel is idle. The holder opens the door around such work, and whoever takes the lock by `.stop()` comes in at once, one at a time: the stop commands, a disarm's owed stop, a lease's expiry, the move-off's fence stop. Everything else waits for the holder's end; the holder goes on only once the stop that came in has left, however often it is cancelled, and asks its right and its owner again at its next write. With the door shut there is ONE line in the order of arrival, stops included.

**No stop waits for a file** (3b-3, Codex R827; `test_no_stop_waits.py`). Every file a command reads or writes is read or written with that door open: the tool table and its library, the parameter file, the settings and the calibration's record, a program's source, the macros, the routines, the INI. `_beside(fn)` is the one way in — a thread, to its end, the door open —, with `_var_file_thread` and `_in_write_status(files=True)` built the same; a step that must run to its end whatever cancels it is `_section(…)`. The door belongs to the TASK that has the turn (`CommandLock.mine`), not to its context: every child inherits a context, and a job left over from one command must not open the next one's door. The holder hands its turn to the step it waits for and takes it back (`by`); any other task that works on a file opens nothing.
- *What was in the write's window is read before it.* The names of a program to load, the subroutines an MDI line calls, the bytes of a table to load: beside the lock, then judged in the window on a poll taken after the read.
- *What the installation says is read once per Link* (`_command_facts`: the INI's facts, the numbers the parameter file declares, the start record, the switches, the unit, the tool table's place, the macro folder), beside the lock and before the policy gate, which asks for some of it, at the first command that is no stop; afterwards a decision finds it in memory. A stop asks for none of it. An INI that cannot be read there stays unread for that command, its gate and its writes included (`_command_inis`); the next command asks anew.
- *Behind each file the command asks whether it still goes on* (`_held_back`) where it books something before its next write: a start books no run and keeps no claim, a redeemed consent stays used; a calibration's number may lapse. Every machine write asks for itself anyway.
- *What the file already holds is finished.* A tool edit is held back up to the moment its table is replaced. From there on its reload and its library follow, stop or not: the file and LinuxCNC would part otherwise, and neither moves anything. A calibration's result that is stored stays stored; the machine does not get it, and the reply says "saved, not written" and why.
- *A file's own lock is waited for with the door open* (`_file_turn(lock)`: the sources', the parameter file's). Who has it may be a task without the command lock, at a disk that does not answer: an upload's publish, or the parameter file's record rows at a connect.
- *No stop takes a lock a holder may keep while it works on a file* (the parameter file's, the sources', the calibration's), so no stop can wait for one through a back door.

So the reload of a replaced table may follow an Abort or an E-Stop that came in during a read. Where it may not go out — another file there meanwhile, another Link, a move-off's stop still being confirmed (half a second at most) — the writer is told "reload not sent".

Not held back by a stop is what comes in over HTTP and holds no turn while it reads (the import of a tool library): it carries no command's number. Its reload of the table goes in line and moves nothing.

**What a stop has passed starts nothing more** (R705 MT-I163, R706; `arming.Arrivals`). At the lock a stop stands behind who came there before it and stops what that started; let in early it finds nothing to stop, and the older start went out after the stop had answered. So every frame is numbered at its receipt (`_receipt_right`, with its right into the queue and through every task of it), a stop the gateway owes by itself when it takes its place in the line (`_stop_turn`), and a stop that comes in early moves the one boundary to its own number: at each write `_write_refusal` refuses what was received up to there ("A stop came first — press again"; a jog: "… release, then start again"). It holds wherever the older command waits by then — at the lock, in its connection's queue behind a read, between two steps of Run from line —, for the lock's holder itself, and does not end with the turn; what was received after the stop runs as ever. An Abort and an E-Stop carry the number of their last arrival through the stop lane. By arrival alone: no target is compared, so a spindle stop that comes in early also refuses a waiting jog — the window is one file access long, and a table of which stop answers which start would be one more thing to keep right. Exempt are the stops, a follow-up (the reload of a replaced table) and what switches off — `machine_off`, `flood_off`, `mist_off` (`_SWITCHES_OFF`: in order it would have gone out, and nothing starts by it; its arm, its connection and an Abort still count). A `jog_change` is ONE turn, at its place in the line or through the door: let in, its stops go out, its start is refused like any other the stop has passed, and its gesture ends with every axis it still owns — a change was two turns for a while (R704's answer), and a hand stop that fell between them was followed by the start (MT-I164). With the door shut the line at the lock is the order, as ever: `test_stop_order.py` plays the same arrivals both ways.

**… nor does what waits behind it in another queue** (R711 MT711-01, stage 3b). The line at the lock knows only who is there: a jog received BEFORE a stop, waiting in its connection's queue behind a read, came to the lock after it and started once the stop had answered. So an operator's jog stop marks its axes with its own number when it has its turn (`Arrivals.jogs_stopped`; a widened stop marks all), and a jog asks for ALL its axes at once (`jog_held_back`) at its start and at each of its writes — the ordinary one, the one before homing and the move-off with its switches. One stopped axis holds the whole command back: no diagonal goes out as half of itself. Per axis and for jogs alone: a program, the spindle and a jog of another axis go on; a start received after the stop runs — also the next speed of a stick that is still held. A lease's end and a disarm stop what they own and mark nothing. Where the number of axes is not read the bound is nine (`command_policy.MAX_AXES`), so no index makes a table grow.

**… nor what would undo another stop** (R758, R766, R767, R771; `Arrivals.stopped`, `_stop_marks`). `G0` from one page, `M3` behind it in that page's queue, a Spindle Stop from another page: the stop had its turn at a standing spindle, then the M3 went out. So a Spindle Stop marks `spindle` and a Pause `program` with its own number as soon as it has the lock — BEFORE its class is judged: a refused stop counts, who pressed it meant to stop. A Machine Off marks `power` at its write's begin, so only one that was admitted counts; it has a number for that alone (`CommandRight.off_place`), its `received` stays None and no stop holds it back. The newest number of a mark counts, in whatever order the stops are worked off. A write asks for the marks of its COMMAND and of its CALL together (`_write_refusal`): a program start (`_PROGRAM_STARTS`) asks for all three at EVERY write of its sequence, so a run from line's spindle does not start behind a Pause; any other spindle command asks for `spindle` and `power`, an MDI line for all three, `STATE_ON` for `power`. A Machine Off also holds back every jog start and the homing (`_HELD_BY_OFF`), from their preparation on, and the compensation switched on (`_CALL_COMP_ON`: Z takes the map's value; off always goes out): the mark stays when the machine is switched on again, by whomever, and nothing pressed before the Off moves it then (R771 MT-I248: Off and On from one page, and the other page's waiting M3, jog step or Home All went out). A jog's axes keep their own rule above; a `jog_change` sends its stops and starts nothing. The coordinate read job's own lines drop the marks of the call, never the command's. A follow-up (the skip flag's clear among them) and a stop are not asked; `#3116=0` sent by hand is an MDI line like any other. Answers: "A stop came first — press again", "Machine Off came first — press again". Flood and mist have no mark; an Abort and an E-Stop drop what waits anyway.

**LinuxCNC's channel has a thread of its own** (R705; `_command_pool`, one thread — the lock lets one command at a time use it). Files are read and written from the event loop's common threads; a disk that hangs may take them all, and a stop then had its turn and no thread. `_in_write_status` runs there what talks to LinuxCNC, in a copy of the caller's context (its right), and the three writers of the tool table and its library in the common threads (`files=True`).

**Not covered:** LinuxCNC opens the tool table itself after the comparison — it can change once more in between. A start that waited behind another command of its OWN connection reaches the lock after a stop of ANOTHER connection that was received later: held back wherever that stop leaves a mark (a jog stop its axes; a Spindle Stop, a Pause and a Machine Off since the order package, below; an Abort and an E-Stop drop every connection's queue at their arrival) — a disarm or a lease's end stops what it owns and holds nothing of another connection back. A program that runs goes on (armed is authorization, not a dead-man). Another COMMAND still waits for the holder's file: only stops come in.

Tests: `test_write_right.py` — the rules; the source held against three lists (every `_cmd_blocking`, every HAL output, every follow-up, with a writer handed over by name; one place that arms, one that disarms); each sequence cut between two writes; the stops and their Link; the receipt through a real WebSocket (a wait, a full queue, heartbeat loss, a changed Link, an Abort against `arm`, resume). `conftest.py` gives a test that calls a handler directly its right (`_DirectCall`).

### The E-Stop at its receipt, and each connection's own deadline (status truth stage 2; Codex R807, R809, R810)

**The HAL enable falls when the E-Stop is RECEIVED** (`_stop_arrival` step 0, `_estop_holds_hal("receipt")`). Until then `connected: false` went out at the end of the E-Stop's turn at the command lock: behind a command that hung in LinuxCNC's binding the turn did not come, and the way past LinuxCNC waited for LinuxCNC (reproduced by the architecture review, 2026-12-24). Every receipt does it, one that joins a waiting E-Stop too; an Abort, a jog stop, a disarm never. A frame that did not leave stops nothing and is traced (`safety.estop_hal_not_delivered`, `safety.estop_hal_failed`): the heartbeat carries `connected: false` with every further beat. The call at the turn's end stays as the second one. The heartbeat goes on, so nothing latches and no trip is reported; NML stays serialised, and the E-Stop goes its way to LinuxCNC as before.

**No older reset takes the enable up again.** `Arrivals` keeps the newest E-Stop RECEIVED (`estop_came`), beside the marks of the stops that had their turn. An `estop_reset` received before it ends with "E-Stop pressed — reset again": asked before the latch's pulse, last of all in the write's own thread (`stopped=`), and in the step that would end the hold (`HalChain.release`). A reset without a place in the order is refused. A reset received AFTER the E-Stop may have the lock while that E-Stop still waits in its lane, behind an Abort: it is refused too (`_stop_lane_owes`), or the E-Stop would be written after the reset that answered it.

**Every connection has its deadline in a task of its own** (`_client_watch_loop`): a look every 0.5 s, silent when two looks in a row find the SAME last heartbeat or arm overdue — 3.5–4 s after it. A sign booked between two looks begins anew though no look saw it: two pauses are not one silence (Codex R810 MT-I293). It used to sit at the end of the connection's status pass, so a status poll that stood, a send that waited or a hidden tab kept a silent client armed. Armed: `_revoke(client, "hb_stall")` with the forensics and the reply. Not armed: `_connection_ends`, and `_end_ws_connection` in its own task — a bounded close, then the reader's end: a hidden page is sent nothing whose failure would end it, and the library's close waits up to 20 s for an answer. A connection still being set up is not judged (`reader_live`: what it sent lies unread), nor one that ends. A fault at one connection ends no other's look; a watch that died is traced (`client_watch.ended`) and runs again, except while the server ends.

**A stop counts from its ARRIVAL** (`write_gate.py`, `gw_link._gate`; plan v6 A, Codex R893–R897). Above, a stop holds back what was received before it once it has its TURN; until then an older write could still go out — a jog, a program start — while the stop waited for the lock that write had. Now a command notes the newest stop at its receipt (`CommandRight.came`), every write of it carries that number (`gw_state._order`) — so a stop that came during a command's first write holds back its second: the other axis of a diagonal, the start behind its mode switch — and asks twice whether one that would hold it back in its turn has arrived since: before its begin, and last of all, right before the call (`_last_word`: its connection, its right, its lease, asked once more in one step with the stops). Whatever ends a write's permission — another LinuxCNC connection, a disarm, a lease's end, a stop — becomes visible under the same small lock (`ending`, `arriving`; `test_write_gate.py` holds every such assignment in the source to it): wholly before that question or wholly after it. A write held back behind its begin takes the error path of one that failed: it is booked, so its stop still finds it. Not held back: stops, what switches off, what the gateway owes after something the machine already took — the length of a tool just changed. The lock is a leaf: under it nothing waits, is traced or sent.

**A stick that leaves one axis and goes on with another** sends a `jog_change` whose stop is its own gesture's. An older start of that axis under the same lease, received before the change, is OVERTAKEN: that axis alone does not start, the others do, the lease lives, and the answer is `ok` with `overtaken` (Codex R897 MT897-01; it used to start and be stopped one turn later, and as a refusal it would have ended the whole gesture). A real reason is said first. A change that does NOT read — a wrong axis, no lease — is no such change: it ends its gesture where it arrives, as `jog_lease_end` does, before it could renew the lease or find the queue full; a lease it does not name is every one of the page (`_change_fault`, `CommandRight.faulted`; Codex R898 MT-I416 — X started for as long as the faulty change waited).

**What takes a write back that was already handed over** (stage 5 hands it to the process that sends): a changed connection to LinuxCNC every one; a disarm, a lease's end or a stop never a stop or Machine Off (`Order.final`). A write that asks for itself whether a stop waits names whose (`write_gate.Asker`): the run from line the lock's line, and its own page's stops while it holds that page's worker — an E-Stop Reset asks for E-Stops alone, so a jog stop takes no reset back (Codex R898 MT-I417).

**What the chain hears is decided when the frame leaves** (`hal_chain.py`, `gateway._chain`; plan v6 C, Codex R895 / R896). The heartbeat's level, `connected`, the latch's pulse and the E-Stop's hold have ONE owner with one small lock. A caller hands the bridge a `Frame`, not a message: `HalBridge.watchdog_send` asks it with the stream in hand, after the connection, the hello and the helper's answer, right before `sendall`. So no frame made before an E-Stop can leave behind it and raise `connected` again, and a frame that never left turns no level. The hold itself ends as a STATE, in one step with "no E-Stop since", not with a frame: a frame that finds the stream busy is lost, and the next beat says what is true. While an order to LinuxCNC is open (`opens` / `closes`) no edge leaves, the falling one included: HAL's oneshot counts from the last. The heartbeat is then not sent at all, `connected` alone: the level sent again would be an edge at the pin wherever the frame before it was lost (Codex R897 MT-I415). So is an E-Stop's `connected: false` whose first frame was lost, until one arrived. The level itself goes by what ARRIVED (`Frame.over`): a frame cut off by a full buffer leaves it as it was, a broken stream leaves it unknown and the next beat is up (the watchdog lets both pins down with a stream that ends). A beat held back that way is OWED: as the last open order closes, `closes` wakes the heartbeat's own loop (`tells`), which makes the edge up at once (`made_up`, `gateway._until_next_beat`). Left to the next beat it was lost for a whole period, and orders in step with the heartbeat held back one after the other: thirteen lines of a coordinate read, each open 28 of 34 ms, let no edge out for 516 ms, and a LinuxCNC that answered every one of them was stopped as one that hangs (native, 2027-01-01). The loop sends it, not the thread the order closed in: an edge says that the loop runs as well. That ONE task sends every edge, and its period begins anew with one made up for: two edges within a servo cycle are none to HAL, and with two senders they met there again and again (Codex R916 MT-I445). Whether the edge is still owed is decided as it leaves, under the small lock: a beat in between has paid it, an order open again leaves it owed, and an E-Stop heard since gets none (MT-I446). An order that gets no answer still lets none out. An edge already on its way is waited for, except by a stop. Lock order: the bridge's stream → the small one; under the small one nothing is sent or taken.

**The process that sends** (`command_child.py`, `command_writer.py`, `command_wire.py`; plan v2–v6, Codex R892–R896). LinuxCNC's binding holds the GIL from a command's write to its echo: at least 10 ms, 5 s where LinuxCNC does not answer. A process of its own does that call and nothing else. It gets an ORDER (method, arguments, number) and says `ready`; the gateway admits and books; then the GRANT goes into a pipe both ends can read. Whoever reads it has it, by the kernel: the child, which then calls — while the grant is good (100 ms, or the lease's end where that comes first) and its parent is still the one that started it —, or the gateway, whenever the permission ends meanwhile: then LinuxCNC provably never saw it. What the child says is held against the order before anything is booked: the word that is due, the number the last call ended with, an answer to its newest command alone, `ready` only behind the word on the order dropped before. One that does not fit loses the writer. So does silence: the word on a dropped order is due within half a second, watched whether or not another order comes (and looked at once more 50 ms later: the gateway itself may have stood, with the word unread). So every order ends in exactly one of: called, raised by the binding (which may have sent — `program_open` closes first; the numbers before and after say so), PROVEN not sent, or unknown. A stop's grant has no end. **The writer is LOST for good** when nothing is proven (no answer, the child gone, LinuxCNC's echo not there at a second look) and when a stop that was admitted did not provably go out — refused by the binding, its number unchanged, its grant given and taken back (a connection that ended: Machine Off too, Codex R899) count too: a machine whose stops do not arrive must not run on. The gateway hears it before the order ends for anybody, so no heartbeat stands between. Closing waits for the order in hand and is no loss. The child also looks for LinuxCNC's answer, between two orders: one thread, one channel, so each answer names the command it is for. A look is the binding's own `wait_complete(0)`: it takes only an image its channel has not seen, and the send has just seen the newest (a rule of our own on a second channel said "done" on the image the send had ended with; Codex R897 MT-I414). SIGINT and SIGTERM do not end it (a Ctrl-C reaches the whole group, and the last stops go out through it); the end of the gateway does. It opens its channels only on the very binding file the gateway names (`linuxcnc.__file__`), so a gateway on a test's stand-in never reaches a LinuxCNC that runs on the same PC; the tests start `fake_command_child.py`.

**What the lane makes of it** (`gw_lane._cmd_blocking`, the only caller but one). `Link.cmd` is the writer, never LinuxCNC's channel. Before the begin a writer that is not ready is a refusal like any other. Behind it: proven not sent → `_NotSent`, the error path, no start; taken back → the same, in the words of what took it; what the binding raised → that exception, made anew here; unknown → `_Unproven`, which is NOT a write that did not go out: its start stays claimed as `unknown` (no status proves such a one done) and its run record proves no run. Each booking hears its command's own number (`written(serial)`, `Called.after`): a stop may follow in the writer before the write's thread books, and `cmd.serial` is that one's then. While an order is open the number of the last command is still the one before it: who looks beside it (`_due_refusal`, `_rest_first`, the compensation's ON) asks `cmd.busy` first.

**The writer is lost** (`gw_regain.py`; plan v3 D). From that moment `HalChain.lose`: the frame with `connected: false` goes out now, not with the next beat, no edge follows, and neither a screen nor a reset lifts it — HAL stops the machine. The banner says "No commands reach LinuxCNC — reconnecting". The way back is one task under the command lock, in this order: the latch READ as tripped, in a reading begun a second or more after the loss; the old child reaped; a new one, whose first command is an E-Stop of its own — LinuxCNC's command buffer is a queue, so task has read before it whatever the old one still had in it; ONE status image with exactly that number, E-Stop, done, idle, nothing queued (a number beyond it: somebody else sent, a new E-Stop); then the new connection, the starts held as `unknown` released, and the books an E-Stop of a screen closes. After that the machine is in an ordinary E-Stop: acknowledge, Reset, Power. A second loss on the way begins it anew. That the buffer is a queue is proven as a writer CONNECTS (`gw_instance._command_buffer`, `no_command_queue`), not after the loss: every process reads the NML file for itself, so it must be the one `[EMC]NML_FILE` names and the binding knows, it AND the INI older than LinuxCNC and reached over no link (an INI changed since may have named another), the same before and behind the child's start. LinuxCNC's reader is not rebuilt: only a file every reader takes alike is proof — no long or continued line, plain characters, ONE line that names `emcCommand`, as LinuxCNC ships it, `queue` as a word of its own (Codex R900–R902 MT-I423). **Taken for granted:** nobody swaps the configuration's FOLDER, or the NML file's, for another one while LinuxCNC runs — a rename shows in no file's date. Who does, starts LinuxCNC anew. The new writer must have read the very text the lost one did. Not proven, or which LinuxCNC runs not known: connected all the same, but after a loss there is no way back except LinuxCNC's restart, and the banner says that. **Nothing else connects or sends meanwhile**: a connection is published only while no writer was lost since its attempt began (`chain_well`, in one step with the loss), and the lane refuses every write, a stop too, until the chain is an E-Stop's again (Codex R900 MT-I424). The files and the connect are waited for with the command lock's door open, so a stop hears its refusal at once (MT-I427). A write whose end nobody knows is over only by its OWN number, where the child still said it: an older echo ends neither a scan's run nor the watch on a turned work system (`_number_behind`, MT-I426). On a new connection a rotation that such a probe may have left — cleared, or another than it had to put back; never one it was to measure — is said once, at rest, with a number or without. The poll takes only what it proved out of the starts there are NOW (MT-I425). A latch reading counts only with two finite times in order, over by its arrival (`latch_read_began`, MT-I428). It says the same 30 s after the first loss of a row that is not over (the latch not read as tripped, LinuxCNC that proves no rest, each new writer lost over its own E-Stop because nothing is read). It is looked for on and on: a file that was not read once, or a task that comes back, still ends it. The banner does not wait for the 15 s the other parts of the chain get at the start. A first connection sends no E-Stop.

**One thing a lost writer costs:** a jog stop that fails takes the stops of the other axes with it. They are not tried one by one any more — the chain that falls stops them all.

Tests: `test_hal_chain.py`, `test_command_writer.py` (two real processes), `test_writer_contract.py` (the process and the stand-in every other test writes through, the same cases), `test_writer_lane.py`, `test_regain.py`, `test_estop_receipt.py`, `test_client_watch.py` (hidden or not × poll, send or nothing stands × another screen there or not).

### The status cycle: what fails, and how old it is (status truth stage 3; Codex R810, R811)

**A side part ends alone.** The status cycle (`_status_poller`) polls LinuxCNC and publishes; around that it does work that is no status: the macro folder, the spindle record, the message center's sorting, the surface and compensation data, the calibration's and the start's records, the idle edge, the preview's decision, the fixture restore, the quiet send's decision, a console line, the poll rate. A fault in any of them used to end the whole cycle before its publication, silently, in every cycle: every screen stood. Each now stands in its own bound (`cycle_parts.PARTS.part(name)`): the fault is traced with its stack (`poller.part_failed`, per part and kind every 10 s with the count in between), the part's result is unknown, the status goes out.

- *Nothing reads as done before it is.* The points and their bytes, the grid and its bytes are set together after the encoding; `surface_initialized`, `grid_initialized` and `last_comp_hal_ver` after that.
- *Messages no one could sort prove nothing*: the batch is given up at the settle (a loss act), like any other consumer's failure.
- *A decision that failed takes the careful side*: the quiet send stays off, the poll rate is the full one.
- *The core has no bound*: the poll and what is booked from it (the move-off record), the calibration's and the coordinates' proofs, the settle, the trip, the publication. A fault there is no status.

**Only LinuxCNC speaks against the connection.** Five failed cycles used to revoke the Link, whatever had failed — with it went every stop. Now `PollFailed` alone counts: `stat.poll()` that raised, or no channel. Any other fault of the cycle is the gateway's (`poller.cycle_failed`): the Link stays, stops go through.

**A cycle that stands is said from outside** (`_watch_status`, a task of its own, every 0.5 s): no publication of the current Link for 5 s, seen by two looks at the same last one, with a page there. Each page gets one `status_stopped {at, part, why}` per standstill, one that connects during it too. The page says "Status stopped — restart the suite", in place of the line on the status' age, and also when it never had a status (Codex R817 MT-I296); the part is in the details. Only a status published after `at` (the gateway's clock, `trip_basis.t_pub`), or the connection's end, clears it: a frame buffered in the page, or held up in a send, is from before the standstill whenever it is adopted (MT-I297). A poller task that ended is started again (`poller.ended`). While the message stands no status decides anything or is shown as current, however lately it was received (`statusValidNow`, `statusShownCurrent`; MT-I302): one held up on its way was published before the standstill, and its receipt is young. Only stops and switching off go out. It ends with the adoption of a status whose `trip_basis.t_pub` is after `at`, or with the connection.

**A command is judged on a status of now.** The publication carries when its poll was asked for (`t_poll`) and which Link it read; `_shared_status` and `_published` change in one step. Older than 2 s — the page's own bound — or of another Link, `_age_refusal` refuses every command with a state requirement: "Status not current — wait". Open: `STATELESS_GATES`, the stop class, `machine_off`. A `jog_change` keeps its stop half. The question at the write stays as it was.

**A picture is ONE connection's** (3b-4, Codex R827 Q4). A cycle takes its Link at the start and reads field by field; a connect replaces the Link from a thread of its own, at any moment. So the cycle asks twice whether it still is that one: behind the poll, before anything is booked from it, and last of all before the publication. If not, the cycle is dropped (`poller.cycle_dropped`, with where) and the next one reads the new connection whole. What the message center had said is no field of a connection: it goes out with the next picture, once (`_kept_messages`), and counts there (`_err_notes.total`). When LinuxCNC itself ends in that cycle there is no next picture: its last words are lost, and the gateway ends with it.

Tests: `test_status_one_link.py` (the connection replaced at every field a poll reads, while the messages are read, and in the later parts, there also lost); `test_status_cycle.py` (each part thrown in every cycle, over the app; the core; the watch), `test_status_age.py` (the table over `COMMAND_GATES`).

### The status cycle waits for no file (status truth stage 3, G2; Codex R811)

A read in the status cycle is as slow as its disk: a program on a share that is gone held up the status, and with it every stop's effect on the screen, until the kernel gave up. So **the cycle asks for a file, and reads none**. `side_read.SideRead(name, read, refresh_s)`: `ask(key)` answers at once — the value read for exactly that key, "under way", or why there is none — and the read runs in a daemon thread of its own. One that never comes back holds up no other, not even the next key of its own; four at most are out per kind; one of 5 s is named once (`side_read.stands`), a failed one is tried again after 2 s (`side_read.failed`). Everywhere else the same fact is read here and now (`now(key)`): `_look(side, key)` tells the two apart by `_in_status_cycle()` — the poll's own thread, or the poller's own task.

- *What a value depends on is in its key*: the Link's number, the latest parse job, the publication's version, the scan's number. An answer for another key is none.
- *Unread is unread.* Until the Link's INI facts have come (`_link_facts`), what they would open is closed, as with an INI that cannot be read. A comparison without its file time decides nothing in that cycle.
- *Nothing is booked before it is read*: the surface and grid versions, the calibration's migration, the start record's instance.
- *The page's opening waits for no file either*: its `viewer_init` is built in a thread (`_viewer_init_for`), for at most 0.3 s before the first frame; after that the status goes out without it and a later frame brings it. The unit the calibration is judged by comes from the Link's facts.
- *A tool's geometry is waited for 50 ms, once per selection*; after that the frame goes without it, books nothing, and the frame after the read brings it — for the tool then in the spindle (Codex R817 MT-I299).
- *No pool that file reads share is waited in* (MT-I298): a look at LinuxCNC's process has its own thread and changes nothing; the poller takes each answer over once, on the loop, and only for the same instance and connection. Connects and the settings store have pools of their own (`_connect_pool`, `_in_page_pool`, `_in_settings_write`, MT-I303): the page's first fetch and both views; the binding of its device and each save. An open page's status loop looks at the settings' version before every frame, so a wait there stops its picture while the poller publishes on, and `_watch_status` sees nothing. *No read of the settings waits for a save* (MT-I304): a write is prepared on a copy and REPLACES the stored state once it is on the disk, so a read takes the state from before it or after it and no lock; the writes have a thread of their own (`_in_settings_write`), and the file is read once before the poller starts. It had stopped everything: the cycle's calibration record waited, on the event loop, for the lock a save held through its `fsync` — the poller, every page and the heartbeat. The one read that waits is the SWITCHES' (`features`), and only for a save of the switches: its admission asks whether a command runs, so a command that began after it must read what it stores. A command waits for that save in `_handle_locked`, beside the loop and with the command lock lent (MT-I306): it keeps its turn, so no further save of the switches begins, and a stop goes out meanwhile — the start it passed goes out no more. The same for a START that waits for `_source_lock` (`_source_turn`): an upload's publish, a macro's delete or a save of the switches holds it through its write, and Pause, a jog stop or a spindle stop behind the start waited for that disk. The limits: a write waits for the write before it (a new page's device binding, and with it the page's right to save, for a save on a disk that hangs), and so does a command after a save of the switches.
- *A row taken over from the interpreter is protected without a file time too* (`adopt_wcs_row(…, None)`, MT-I300): the first time read after it stands for the missing one, only a later one lifts it.
- *An INI not read is not an INI without a unit* (`_read_linear_unit` raises, MT-I301): the facts are asked again, the calibration says `machine_unit_unread` meanwhile and is corrected on the same page, and the one-time migration waits.

| Read | Asked for by | Key |
|---|---|---|
| the Link's INI facts | the poll, the frames | the Link |
| the loaded program's path, its load record | the poll | the path as LinuxCNC names it; the LinuxCNC instance |
| the macro folder's signature | the macro part | the macro version |
| the parameter file | the poll | the INI, the gateway's own writes, the time last taken |
| the program's time, the tool table's time | the idle edge, the mid-run edge | the latest parse job; the published version |
| the tool of a pending change | the poll | the tool, the request's number |
| surface points, compensation grid | their parts | the INI, the Link, the scan's number; the grid version of the HAL pin |
| the start record | its part | the LinuxCNC instance |
| LinuxCNC's process | the poll, the instance watch | the bound instance, the pid, the Link |
| the geometry of the tool in the spindle | each page's frames | the tool, the library's and the table's version, the page's try |

**Not covered.** A command's handler still reads where it stands, some of it on the event loop: a dead share under a load holds up that load, and what it reads on the loop holds up the status too. The HAL and the poll itself read what the kernel holds in memory. The settings store's lock is held through its file write.

Tests: `test_side_read.py`; `test_cycle_reads.py` — a tripwire on every open, stat, INI and process start in the cycle and on the loop at a page's opening, with a program, a published preview, a failed one, a run, a pending tool change; and every file of the machine standing still while the status goes on.

### The surface map: only a complete scan, fixed at the machine (surface map stage 1; plan v3)

- **The scan writes a file of its own** (`probe-scan.txt`): the grid asked for, the zero, rotation and unit it
  was taken under, one line per contact, one `# miss` per point that touched nothing, `# end`. `surface_map.take_scan`
  reads it at the edge "a program or MDI ran → idle" and once per connection, and makes the map
  (`probe-results.txt`, atomic) ONLY of a complete one: every point asked for, once, within 0.05 mm of its place,
  the end mark behind the last. Anything else leaves the map as it was, byte for byte, and says why ("Scan incomplete
  — 14 of 25 points, map unchanged"). The routine's end message decides nothing any more.
- **The file proves that Z was not compensated** (Codex R823 MT-I310, R824 MT824-01), whoever looks at it and when.
  The routine notes `compensation.on-count` at its start, then stops if Z is compensated; the component raises the
  count right AFTER each time it lets Z be moved, and before that can end. Behind each contact it reads again, the
  count last (so no switch falls between two reads): off, no offset left AND the same count
  = nothing moved Z at the contact or before it → the line's fourth number is 0, else 1. One 1, or no fourth number,
  and the scan is no map ("Compensation was on — scan not used, map unchanged"). An offset switched off and drained
  between the contact and the reading shows in the count. (It rests on `axis.z.eoffset-enable` being driven by
  `compensation.enable-out` alone, as in `lcnc_webui.hal`: a config that switches it elsewhere switches Z uncounted.) It holds for a call typed as MDI too. Without
  `compensation.py` (or with an older one) the pin is missing and LinuxCNC refuses the routine before its first move.
- **Where the map lies.** Its X/Y are MACHINE coordinates of the tool tip; `compensation.py` reads the tip's place
  itself (`actual_position − tool_offset`), so no zero, G92, G52, rotation or fixture — from the panel, a program
  or MDI, the compensation ON or not — moves it. Its heights stand over the Z zero and FOLLOW it: a deliberately
  lower Z works as it reads. The HAL file needs no change (`compensation.x-pos` / `y-pos` are read for a
  head-less file only).
- **What may be switched on.** `set_compensation` ON names the map its dialog showed (`map`, the frame's
  `surface_map.id`: the CRC32 of the whole file, never 0) and whether the dialog asked for the part (`earlier`).
  Judged at the write (`_surface_map_refusal`): a map there ("No complete surface map — scan first"), the same one
  ("Surface map changed — look at it again"), the question asked if it is due ("Homed since the scan — confirm the map
  again"), no scan being read. No file is read under the command lock. `compensation.py` holds itself OFF for a file
  without the head `# map 1 machine`, a broken one or none, and lives on; the word `legacy` as its third argument
  applies a head-less file over the work position, and an ON that names nothing, as before.
- **Only where nothing can tilt** (operator 2026-12-27, Codex R828): `status_runtime.can_tilt` — a rotary axis
  configured, kinematics that switch, or one of the two not read — closes scan and ON (`surfaceComp`, `surfaceScan`,
  `_comp_on_refusal`; the status names it, `can_tilt`, and Probing › Surface says so instead of the steps).
  `compensation.py` keeps the same rule for itself (`threeAxis`, its pin `compensation.three-axis`): whoever asks, by HAL
  or `legacy` too, it raises nothing there; `surface_scan.ngc` asks the pin before it changes anything. An ON that is
  there all the same (the pin set by hand) closes on such a machine what starts the interpreter or lets it go on
  (`_FLAT_OR_OFF`: known to be off, none on its way, and nothing left in Z — `eoffset_flat`, for motion keeps the
  offset when its enable goes and drops it at the next Machine on; Codex R842), the M6 confirmation too
  (`toolChangeConfirm`, judged on one image before the queue and in the write's thread), the rotary axes' jog
  (`_turn_refusal`; the page takes the status' `tilt_refusal`, `turnRefusal` in jointJog.ts) and every jog outside the
  machine's own frame, which counts only as READ (`frame_read`); X, Y and Z jog there, the stops and OFF stay open.
  At a program's question there is only the way without it, and `CompAskDialog` offers no other.
- **An ON is ONE message** (Codex R824 MT824-02): `{compensation_enable, compensation_number, compensation_map}` to
  `hal_watchdog.py`, which writes map, number, enable — an OFF: enable, number — to its own pins; `compensation.py`
  reads them by name (no net, no HAL file changes). Numbers are odd for an ON, even for an OFF. The component reads the
  file once and applies exactly the map the number came with, or none, however late it gets to it; it answers with
  `on-done` (the number) and `map-on` (what moves Z, 0 = nothing), the number away while it writes; the reader takes
  the two only between two equal numbers. Nothing is prepared beforehand, so nothing prepared can switch on.
  An ON goes out only from an OFF beyond doubt (`_comp_off_refusal`, Codex R825 MT-I314): read, answered, no number
  open, no map in Z, no offset left — else "Compensation still switching — try again". No OFF is sent before it, so a
  refused ON takes nobody's compensation away. Nor does it go beside a start (its claim, or a last command LinuxCNC
  has not reached yet: a start just written still reads idle; it waits for the command before it like an MDI line,
  `needs_rest`; an OFF waits for nothing). `_comp_open` = the last number not answered; it ends
  with an answer alone, never by a clock, a delivery or another connection.
- **Up first, then answered** (MT-I315). `compensation.py` raises the enable in the same pass as its answer and before
  it, behind the load of the map: a fresh STAT poll, only at idle — or, for the ON of a program standing at the
  question for it (`compensation-halted`), only paused. A program that started meanwhile: not switched on, and that ON
  is over. `compensation.rising` is up around the look and the step, so a program that starts between the two finds it
  up, however long the process is held there. The word `legacy` rises at idle only as well.
  Before the answer it also writes the first correction (`correct`: the scale, then the counts — motion takes a change
  of the counts once, with the scale it finds beside it): the proof waits for a Z that stands still, and between an
  answer and a correction still to be written Z stands still too. A drain's clear pulse the ON interrupted is taken
  down first; under it no count moves Z.
- **While an ON is on its way nothing starts** (`_comp_coming`, policy `_R_COMP_SETTLED`: "Compensation switching on —
  wait, or switch it off"): a start would run without the correction asked for or measure a tool under it, and a zero
  taken then would be off by it. It is part of `ready`, `run`, `machineFrame`, `goZero`, Step from idle and of every
  class that asks for "no compensation". `_comp_owed` holds the numbers whose answer ends it: the ON's own and every
  one sent after it, also when an OFF overtook the ON (`compensation.py` may be held in the middle of it). A picture
  of the reader without the answer (torn between two numbers, a failed read) is no answer: it stays closed. Only the
  reader's own word that the component is not loaded (`comp_loaded`, `hal.component_exists`) opens it (Codex R827 MT-I321).
- **The way out is OFF** (`set_compensation` has the gate `idle`, not `ready`, which this very state closes; what an ON
  needs is asked at its write). An answer missing for over 3 s: the frame says `comp_unanswered`, the Probing tab
  "Compensation does not answer" with a Disable. A gateway that goes leaves no number behind: `hal_watchdog.py`
  overtakes its ON with an OFF of the next even number.
- **"No offset" is 0.001 mm** on an inch machine too: gateway (`_comp_none`, STAT.linear_units), routines
  (`#<_metric_machine>`) and the component's drain (0.0001 mm).
- **No map changes under an ON.** A whole new scan waits until Z is read as off and no number is open
  (`_comp_is_off`), and no ON goes out while a scan's file is being read.
  Another method while on makes the grid anew from the points Z is moved by, never from the file.
- **What the page says.** `surface_map` = `{id, at, points, fixture, zero_z, z, corners, earlier}` or null — `z` the lowest and highest height MEASURED
  (not what Z will do: the cubic method may pass them, and Z moves from where it stands), `corners` the scanned area at the machine (Codex R829 MT-I329 / I331). The switch-on dialog
  speaks of the map it was opened for, its ON names that one, and it says only what changed since the scan (`surfaceMapView.mapNotes`): the Z zero moved, another fixture is active,
  or `earlier` — the map is older than the last homing or this gateway (`_map_session`): machine coordinates hold
  for the homing they were taken under. A homing counts when a status cycle saw it AND when Home went out from here
  (a machine that homes in place is unhomed for less than a cycle); a map made of a scan found at the connection is
  `earlier` from the start. None of them refuses. It also says when the loaded program cuts beside the scanned area, or that this is not known (no complete preview of it: Codex R830); while the compensation is on, a program loaded then is judged the same way and said in one message. The 3D view hangs the surface in the work group at
  machine X/Y, its height at the live Z zero (`surfaceController.place`).
- **Whose scan it is.** The session is the gateway's life, the connection and the homings, taken at the run's END,
  not at the look. The file there when a run BEGINS is not that run's; a homing seen or sent while a run seems to go on
  means an end was missed; both, a look that failed and the first look of a connection make the map `earlier`.
- **Limits.** Nothing knows whether the part was moved in the vice, nor of a homing in place started past the
  WebUI (a pendant on halui) between two status cycles. A HAL file of its own that moves Z by something else than
  `compensation.enable-out` is seen only while it does. The map is a 3-axis feature as before.

### The compensation's question: no tool is measured with it in Z (surface map stage 2; plan v5)

- **Why.** The compensation moves the tool on top of what is commanded. With it on, the measured length was right as
  long as the correction at the plate stayed above #3104 (`tool_min_dis`); a lower one brings the tool onto the plate
  while it is still POSITIONING at rapid speed (measured on the 3-axis example, 2026-12-26).
- **The routine protects itself** (`tool_touch_off.ngc`, task only). On at the start: it stops at the top before the
  change and says so (`(DEBUG, WEBUI_COMP_HALT=1 T…)`, then M0; #5599 set for the message and given back, so a program
  that silenced its messages is no way around). Gone on with the compensation still on or an offset over 0.001 mm left,
  it aborts there, before the change ("Compensation is on - switch it off before measuring a tool"). The same test
  stands right after the M6, for one switched on meanwhile. So no way leads past it: MDI, a macro, run from line, a
  resume button at the machine, a gateway restart. "On" is at all three looks also an ON still on its way:
  `compensation.rising`, or a number `compensation.py` has not answered — asked before the enable, which an answer
  read afterwards already shows. `rising` is asked for itself: the head-less `legacy` way has it without a number
  (Codex R827 MT-I320).
  After the measurement it stops once more (`=2`), in place of the #3105 pause, and goes on only with the gateway's
  word for THIS stop: `webui-safety.compensation-go`, another number than before it, odd = on again (the enable up,
  the map of the first stop), even = without (down, no offset). Else it aborts at the top ("Compensation was on before
  the tool change - stopped, start again", Codex R825 MT-I318): a foreign resume or a gateway started anew would cut
  on without the correction. Every ON or OFF and every lost gateway takes the word away.
  Every read has an `M66 E0 L0` before it: M0 alone does not stop the reading ahead. A HAL pin that is not there is
  EXISTS 0 and no error (measured on LinuxCNC 2.9.4, 2026-12-26); read bare it is one.
- **The gateway keeps the ONE open question** (`comp_ask.py`, pure; the frame's `comp_ask` = `{id, kind, tool}` or
  null): `measure` (off), `again` (on / without), `end` (off / keep: the program is over, or was aborted, with the
  compensation on), `back` (on / without: it stopped between the OFF and the measurement's end — a failed probe, an
  abort at the M6 —, and a restart would cut without the compensation unseen). The last two are asked once, at rest,
  and end with the switch or the next start; a sent OFF has 30 idle cycles to reach the pin first (`DRAIN_LOOKS`), and
  one that comes later still opens `back` (MT-I319): it is forgotten only once seen, or for a newer switch. The
  two messages are taken out of the protocol.
- **An answer is `comp_answer {ask, choice}`** (`compAnswer`: armed and a question open): switch, see it on the machine
  (off: the pin down and the offset gone; on: the pin up and the offset still for 0.3 s; 3 s at most), then resume. Each write
  is admitted again while the same question stands in the same pause. Not seen: the program keeps standing and the
  window says so. Every switch is the one numbered
  message of stage 1. What it is seen by (`comp_proof.py`, pure; MT-I316): the answer to exactly this number, over two
  frames of the reader or more, none older than 0.15 s behind the last, on one connection; a hole, another number or
  another map starts it anew. The number's direction counts too: an OFF is answered while its map is still in Z. It is
  watched on until the resume (`_comp_watch`), so a write that waits for its turn is no hole and a hole before the
  write is one (Codex R827 MT-I324). It looks at EVERY frame as it comes in (`HalBridge.every_snapshot`), not at the
  last one now and then: two may come at once, and what the first showed counts; one missing in the reader's numbering
  (`seq`) is a hole. The proof and the routine's word are read from ONE frame (Codex R828 MT-I324). Then the word `compensation-go` (after the measurement) and the resume, each of which
  asks again at its write whether what was proven is so NOW ("Compensation not steady just now — try again"). An answer
  that ends without its resume takes the word back (`_comp_word_back`: refused, not delivered for certain, cancelled) and
  waits until the machine shows it gone, 1 s at most (a cancelled one does not wait), else "Answer not taken back — abort the program": left there it
  would let ANYBODY's resume past the second stop on a proof that is broken (Codex R828 MT-I325). Taken back, that resume
  ends in the routine's abort at the top. Z is not touched by it. An ON of
  an earlier try OF THE SAME QUESTION that is up already is taken, not sent twice — by its own number, never by a
  picture that merely looks like it (`_comp_halt_on`, MT-I323). ON comes back only for the map that moved Z at the
  first stop, named by its id (`comp_map_on`), and not after a homing since, asked at every write ("Homed since the scan — confirm the map again", MT-I317); asked back at rest (`back`) it is the Probing
  tab's switch, with that switch's own checks. While a halt's question is open, `resume` and
  `step` are closed ("Answer the compensation question first"); Abort stays open and ends the wait.
- **Limits.** An answer that is cancelled (its page went) while the frame that takes its word back does not leave
  either: the word stays, and only the trace says so (`compensation.word_taken_back`, `delivered`). A foreign resume then
  passes the second stop on what the routine itself sees: the enable and the map, or neither and no offset.
  `[RS274NGC] FEATURES` with HAL_PIN_VARS switched off (LinuxCNC's default is on): the routine sees no pin,
  asks nothing and guards nothing; so no ON goes out there ("Needs HAL_PIN_VARS = 1 in the INI's [RS274NGC]"), nor with an INI
  that could not be read ("Machine INI not read — try again": the default is one of an INI that says nothing, MT-I322). T0 (unload) measures nothing and is not asked about: the tool goes to the change
  position with the correction in Z. After a gateway restart in the second pause nobody asks, and a resume ends in the
  routine's abort at the top. Sent past the question by ANOTHER client (a button at the machine) in MDI, the routine's
  abort leaves the gateway's start claim open — an error after a foreign command proves nothing (`controller_done`):
  starts and saves say "starting or running — wait" until its next own command, Abort or Manual, is through.

### The last screen: the HAL heartbeat ends 3 s after the last sign of life (operator 2026-12-16; Codex R708)

The gateway toggles `webui-safety.heartbeat` only while a screen lives. A sign of life is a connection accepted, a `heartbeat` that arrived, and the close of a page that left while it lived. No arm, no status send, no other command is one, and whether a connection still exists plays no part.

**One term for both ways out.** Closed or silent: 3 s (`_LAST_SIGN_SEC`). Until then the term began with the connection's END, and a silent screen's connection ended late: the stall check found it after 3 s, the WebSocket library waited up to 20 s for its close, and only then the 3 s began — about 26 s in all, with the program running on. Now `HeartbeatLife` (`gateway_util.py`, a pure class) asks at every tick how old the newest sign is.

**What a close is worth.** A page that left says so: reload, navigation, a closed tab and a closed browser arrive as 1001 from Chromium 148 and Firefox 150 (measured 2026-12-17), its script's own close as 1000 or 1005 (`_LEFT_CODES`). Its close counts as a sign, so a reload has the whole term to come back. 1006 — it broke off — counts nothing, nor does a close of a screen already silent for 3 s (a library's late close 20 s on gave the term a second time). A screen that stood still for just under 3 s and is then closed gets its term from the close: at most 6 s from its last heartbeat, once. Chromium killed outright still says 1001 (its network process closes the socket): the term runs from the kill. The close counts whoever meets it first: in about one of thirty it was the status send, before the reader had it, and the gateway then ended the connection itself (`ClientState.left_code`). A connection the GATEWAY ends or closes (a send timeout, a reply outbox that overflowed: `close_from_here`) gives no sign, though its page answers with the same 1001: its page has what is left of the term to come back, about 2 s.

**Two overdue looks.** After a stall of the event loop the clock has moved and the heartbeats received meanwhile lie unread; the receivers run between two ticks. So the end needs two overdue ticks in a row (33 ms), and the per-connection deadline two looks (0.5 s apart, below): a living screen was thrown out after a loop stall of 3 s.

**An end is secured before anything starts again.** The sticky latch hears `oneshot.0.out` only, and every edge restarts that 0.5 s pulse. A screen that came back 0.1–0.4 s after the end kept the oneshot up, while `connected` had already stopped the machine through its own gate: motion stopped, no latch, no banner, no acknowledgement. Once ended, heartbeat and `connected` are sent as FALSE at every tick until a latch reading that BEGAN more than 1 s after the end says "tripped". A configuration whose latch was never read has nothing to secure: any reading releases it. Without a reading — `hal_reader` gone, or the pin not read this once — it stays down, and the Reset names it ("Safety latch unknown — HAL reader stale"). E-Stop Reset is refused meanwhile with "Safety latch not confirmed yet — try again": a reset before the latch's fall would clear nothing and answer ok. Traces: `hal.heartbeat_ended` (with `silent_ms`), `hal.heartbeat_released`.

**`connected` has one source** (`_hal_connected`: the heartbeat beats and no E-Stop of the UI holds). The E-Stop hold ends with the Reset alone; it used to end also when the last client left, and the next client's first tick took the pin up again.

**The receipt is never late, and nothing hides behind a slow disk** (Codex R708 MT708-01, R712 MT-I167..I169). The reader awaits `ws.receive()` alone and finishes every frame in the step that received it: the heartbeat, the frame's right and its number, a disarm, an Abort, the begin, the renewal and the end of a jog's lease, the place in the ONE command queue. It used to await its settings work — the hello's device binding, a settings save, a device command —, so on a slow disk a living screen read as silent. A first repair kept the frames behind that work in a second queue and booked each when it was taken out again; no stop knew that place: after a confirmed Abort a kept `jog_change` started its jog, another screen's stop of X missed the older jog of X, a lease had its 500 ms after 700 ms of waiting, an Abort threw a disarm away, and a closed screen's queue ran on until the disk answered.

- *Settings work runs beside the reader* (`_beside_reader`): one job after the other per connection, each a task of its own with the right of ITS receipt. Received disarmed and armed before its turn, or disarmed and armed again before it: a protected section is refused. More than 32 (`_WS_SETTINGS_MAX`): the frame is refused ("Settings busy (32 pending) — not done") and the reader reads on.
- *A command waits for the settings sent before it* (`_settings_first`): a start takes the toolsetter section its page saved just before. It waits in its own task, as the command in flight, where an Abort, a disarm and a close find it like any other. A stop, what switches off and an `arm` wait for none of them.
- *Nor does a stop wait behind a command that does* (Codex R713 MT-I171). A stick thrown over while a speed update waited ran on the old way as long as the disk took: its renewals kept the lease alive. So a stop, or what switches off, that comes into the queue ends that wait: the waiting command is refused ("Not done — a stop came after it"), every older one that would wait in its place too, and a start among them ends its gesture. The settings work goes on, what comes after the stop waits for it as ever. A page that loses the focus sends a jog stop for every axis (`stopAllJog`: the jog gate open, no program running or paused, jog or no jog); a command still waiting then is not done and says so, rather than begun once nobody looks. Behind a command whose handler runs, a stop waits for that handler's end as before.
- *A close waits for nothing.* The connection ends in the step that read it. Its settings jobs run on by themselves: a section that needs no arm is still written, a protected one refused, its connection being gone (`ws.settings_refused_after_disconnect`).

**Not covered.** A page whose worker still sends heartbeats while its main thread is stuck counts as alive: the worker's heartbeat says the browser and the network live, not that someone can press a button. Two screens: one that lives is enough, whether it is armed or not (armed is authorization, not a dead-man).

Tests: `test_last_screen.py` (the rule alone; whole connections on a real socket; a HAL model with the oneshot and the latch), `test_ws_backpressure_end.py`.

### The chain's second end: `motion.enable` (VM fault test, Codex R578/R579, 2026-12-05)

The final signal `webui-estop-final` drives `iocontrol.0.emc-enable-in` AND `motion.enable`. The first makes task E-Stop the machine — only while task's main loop runs (emctaskmain.cc handles the aux E-Stop there). The second is read by the motion controller in the servo thread (control.c:786, "motion stopped by enable input": motion stops, the amplifiers are disabled, the machine goes off) and needs no task. Found because a command send to a task that does not echo holds the GIL for up to 5 s (emcmodule.cc `emcSendCommand`, EMC_COMMAND_TIMEOUT; M9): with milltask stopped by SIGSTOP during a 10 mm/s move, the latch dropped 1 s after the UI E-Stop, yet `motion-enabled` and `amp-enable-out` stayed TRUE and the axis ran on 11 s until task resumed; with the second end netted, the axis stopped in the same sample as the latch, task still stopped, and nothing restarted after SIGCONT. Guard: `test_estop_chain_hal.py` (the final signal reaches both ends; nothing else in the shipped hallib drives `motion.enable`). A machine HAL with its own chain nets ITS final signal (the operator's machine: `estop-ext`, 2026-12-05).

## Setting a tilted plane up: the gateway's commands (operator 2026-12-31)

The base of the guided setup; the page has no screen for it yet. Every step is ONE gateway command, never a line the page builds, so LinuxCNC's own tilted plane can take the fork's place later without the page noticing. Parts: `gw_plane.py` (define, orient), `gw_points.py` (points of the face), `gw_local.py` (measuring in the plane, taking a result over); the arithmetic without any machine access in `plane_setup.py`, `plane_head.py`, `plane_points.py`, `plane_results.py`, `plane_motion.py`.

| Command | Class | Effect |
|---|---|---|
| `twp_define_angles`, `twp_define_points` | `twpDefine` | sets the plane; nothing moves, G54 stays |
| `twp_orient` | `twpOrient` | Z to the top if it is below, proven twice, then B/C, then the plane active |
| `twp_face_point` | `probeCycle` | one point of the slanted face with the head upright: Z only, back to the start height |
| `twp_plane_measure` | `planeProbeCycle` | Z, one contact of an outside corner, or one hole, in the active plane |
| `twp_result_commit`, `twp_restore_plane` | `planeResultCommit` | the measured zero into the plane; the earlier plane back |
| `twp_points_reset`, `twp_results_reset` | `armed` | discards exactly the named collection |

- **Each move is admitted by itself.** A probing cycle is several calls of a routine that makes ONE stroke; between them the whole admission runs again in the write's own thread. After an abort, a lost basis or an end that was not confirmed nothing more is sent: no return, no way out of a hole. A known "no contact" may go back to where it started.
- **What was measured belongs to what it was measured under**: tool, applied length, ball radius, calibration, all ten G54 values, table and head pose, geometry pins, reference, connection. A change makes the collection invalid for good, also when the value comes back.
- **One measurement owns Face and Local together**, before its first effect until its outstanding stop has finished. Only that run releases the claim or clears its running record. Another client's measurement or reset is refused immediately, including while the first command holds the ordinary command lock. A discarded collection never accompanies a `valid:true` contact.
- **A stop belongs to one stroke and its last command number**, not just a reusable connection. A confirmed planner end needs no Abort if feedback settling subsequently fails. An unconfirmed end joins the stroke's stop before releasing the measurement claim; another command number or a revoked Link forbids that delayed Abort. `motion_stop` distinguishes `not_needed`, `written`, `superseded`, `unavailable` and `unconfirmed`; `written` means sent, not a proven physical stop. On Link replacement the old write right ends and no Abort is redirected to the new connection; the physical stop remains unconfirmed.
- **Parameter-file precision is not live precision.** LinuxCNC 2.9.4 saves `%f`, six fractional places. `PARAMETER_FILE_TOL` in `plane_motion.py` is half that quantum plus 1e-9 arithmetic allowance (0.000000501), used for G54 file versus STAT and passed as argument 19 to `plane_local_stroke` for file versus interpreter. The existing 2e-6 plane-datum readbacks and file-versus-file checks keep their bounds. Face contact arithmetic uses the full live G54 datum; local positions use full live G59. The saved G54 is a basis check, not an offset substituted into either calculation.
- **Standstill is the COMMANDED position**; feedback may differ from it by `LINEAR_FOLLOW_TOL_MM` (0.01 mm) and `TWP_POSE_EPS_DEG`. `inpos` says the planner is done, not that the axis rests (2.9.4 `control.c`), so after an own move the feedback gets up to 0.5 s to settle; a new move is admitted without that patience.
- **A contact is `#5061`–`#5063`**, copied right after the `G38.3`, plus the ball's radius along the tool; never `STAT.probed_position` (world coordinates before the offsets).
- **A result is taken over by choice**: for X, Y, Z and the rotation the command says `measured` or `KEEP`; nothing unmeasured becomes zero. The way is G69, one `G68.2 P0`, `M530 P0 Q2`, each read back as one picture of status and matrix. It moves nothing. An admission refusal before any plane-changing write preserves measured values and revision if their basis still holds. After such a write, only its accepted readback confirms the remaining plane; a newer timestamp with old helper bits is not enough and the answer says `unknown`. `twp_restore_plane` can bring the old plane back after a new confirmation.
- **Not proven:** how truly a real probe answers on a slanted face. The simulation's ball is ideal.

Regression entry points: `test_plane_gateway.py`, `test_face_gateway.py`, `test_local_gateway.py` also run with `TWP_FINE_FIXTURE=1` (full-precision G54/G59, six-place file). The three `scripts/twp_*_native.py` setup/face/local drivers set a fixed fractional G54 in the disposable copy; their oracle compares against that unrounded input, including live STAT when G54 is selected.

**R911: a lost basis ends the holder's wait.** The status observer requests a stop; the measurement itself leaves its `wait_complete` slice (50 ms, with a 5 ms breath) or its 10 ms idle loop. Its command thread must end before the holder lends the command lock to the stop. An NML write already begun is not interrupted: its booking and command number must survive. The measurement claim survives until the stop finishes, including repeated cancellation of its FIRST requester. A replaced Link is never targeted. Disk work already lends the lock; feedback settling and result draining follow a proven ended stroke and cannot justify an Abort of a later command. These are cooperative software bounds, not a real-time guarantee or proof of physical standstill.

**R911: the last writer binds exact state.** Every new plane sequence holds the kinematics mode and full active fixture, the tool number/offset and modal basis. Define/commit hold all six commanded joints. Orient holds them through each write, advances only the intended Z or B/C after its own completed move, and requires identity through the activation write. Probe strokes hold all six joints AND commanded XYZ from the preceding confirmed end; they never adopt a foreign jog as a new start. The two NGC routines check all three expected work coordinates before any motion as well (`GT 0.000002`, not an approximately equal RS274 comparison). Local calls have 22 arguments; six-place start/target values add at most 0.5e-6 mm, within the 2e-6 start and 2e-5 end checks; the file tolerance keeps nine places. The universal 254-byte admission remains mandatory.

**R911: measured results own their recovery.** Through the first G69, commit requires the ORIGINAL active Plane/G59, fixture and pose stamp as well as the measured geometry. Only the begun own plane change permits intermediate frames; restore starts from a separately admitted current partial state. A fresh saved G54 mismatch irreversibly invalidates the affected collection and advances its revision, including at a measurement's end; a wrong caller expectation alone does not. Recovery is published only when a plane-changing write actually begins, belongs to that exact results object, and is retired on reset/replacement. A late restore cannot apply a new collection.

**R912: the basis is watched until the own change BEGINS.** The status cycle goes on judging the measured basis through a commit's and a define's preparation; only the `began` hook of the first own plane line suspends it (`plane_began`), never the start of the command. Every write of these sequences also asks whether the bound set still has the revision it was accepted with: a change the cycle saw and that was gone again before the write refuses with the set's own reason, and no plane line goes out. Asking for that revision a last time and suspending the watch are ONE step at the write's begin, under the lock that booking a status picture and replacing the set take too (R913): a loss booked first refuses there, unwritten and without a way back to publish; a picture still being computed when the own line begins lapses.

**Recovery in status (25B, K173):** `plane_results` carries `recovery: null`
or `{restore_id, possible, reason}`, and `old_definition` beside it. A newly
opened or second page sees the same saved definition and judgment without
having received the failed command's reply. The gateway's `_restore_refusal`
judges the exact results object, reader/link/reference and measurement basis,
commanded joints, and G54 for both status and restore. It grants no admission:
arm, controller rest, the expected remaining plane, the fresh parameter save
and each last writer keep their existing checks. `possible` can become false
between display and command; the command must still be refused.

The status path uses only the already polled tool row, the current reader
frame, the versioned calibration cache and G54 from active STAT or a confirmed
coordinate-ledger row. It never reads a file, polls STAT, asks the reader or
loads settings. Missing proof closes the display; it never substitutes the
old measurement's G54 for a current read. A command's preparation can obtain
its fresh parameter save, but cannot begin its first plane-changing line
without that completed read. Changing/resetting the results retires the
right; a successful restore/commit removes it. No current connection epochs
are added to the status and the page does not reproduce this comparison.

## Rotary axes off zero: probing and measuring (operator 2026-12-27)

- **A tool is measured** (`toolMeasure`) with every configured rotary axis at 0 alone; `tool_touch_off.ngc` asks the
  same for itself, for a program's M600 passes no gate.
- **A probing cycle** (`probe_run`, class `probeCycle`) needs the HEAD upright: every rotary axis at 0 that is not a
  proven table axis (`status_runtime.head_upright`; whole turns count as 0, unread is no 0). The table may stand at
  an angle. The status says so (`table_turned`), and Probing with Auto Zero on has the line "Zero holds for this
  table angle only".
- **The four calibration cycles** (`cal_runs.CAL_ROUTINES`) go by `CALIBRATION_GATE` = `toolMeasure`: a ring on a
  tilted table gives a wrong radius. The handler picks the class before it builds the admission and carries it to
  the call.
- **What proves a table axis** (`rotary_sides.py`): the INI names it (`[DISPLAY] WEBUI_TABLE_AXES`, a line that is
  partly wrong is not believed) AND every machine model loaded since the start turns the work with that joint and
  nothing of the tool. A turn the viewer leaves out (no direction, an axis of no length) or draws by another factor than ±1 proves nothing, nor does a joint of two entries (one may undo the other). A gantry letter has no single joint and is none;
  nor is an axis whose joint `WEBUI_JOINT_AXES` and the kinematics line's own `coordinates=` name differently (both
  traced `policy.table_axes_joint_unsure`; the jog and Home keep the display's order). The set of joints only shrinks
  (`TableJoints`, taken under its lock: models are read in viewer threads); it is empty before the first model and,
  after one that could not be read, until the gateway starts again. Each change is traced (`policy.table_joints`).
  `_table_axes()` puts INI and model together at every question, so a model that takes an axis away reaches the next
  write of a job under way. No question reads a file. A decision on a status image narrows the axes once more AFTER the
  poll (`_controller_read`): a model taken during it is known before the axis it takes away can have moved.
- **Limit.** The routines ask nothing themselves: the interpreter does not know which axis carries the head. Called
  over MDI or from a program they run as before.
- **Limit.** Only an order the INI states is compared: a bare `trivkins` (its own order is X Y Z A B C U V W) or
  a `coordinates=` that stands in a HAL file is not seen, and `WEBUI_JOINT_AXES` counts as declared.
