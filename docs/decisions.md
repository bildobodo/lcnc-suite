# Decision record

Why things are the way they are — specifically, why some things are **not** built.

This file exists because "we decided not to do that" is worthless if it lives in a
chat log. Every item below is closed on the record, with the reason and the condition
that would reopen it. If you are about to build something in the "Closed" table, read
its row first: either the condition has been met (build it, and move the row), or it
has not (don't).

## The completeness rule

> **Complete = every claim the UI makes is true, every reachable unsafe action is
> gated, and every gap is either closed or visibly labeled. NOT: every capability
> exists.**

Three tests decide whether an item must be built:

| Test | Question | Verdict |
|---|---|---|
| **TRUTH** | Does the current behavior tell the operator something false? | Must fix |
| **REACH** | Can a machine we support actually reach this unsafe state? | Must gate |
| **DEMAND** | Does this need a machine or a user we do not have? | Close and record |

This is the project's existing "no silent fallbacks" ethos (see the HAL reader and
preview-limit design notes) applied as a stopping rule rather than a coding rule.

---

## Closed

### Per-segment WCS in the preview transform
**Test:** — · **Closed:** 2026-08-20 · **FALSIFIED and BUILT:** 2026-08-22 (review P2)

The preview subtracts one work-offset basis for the whole program. Making it
per-segment was scoped at ~180 lines across 8 files and blocked on two structural
facts: the drawn preview is a single `THREE.Group` (`workOrigin` → `workRotGroup`), so
per-segment offsets would need vertex-baking or N line objects; and `wcs_table`'s
per-index offsets are not reliable enough to key off.

~~Closed on merit, not obstacle: fixing the *reference basis* (parse against the
program-start WCS, with the live table patched into the parse var file) makes
multi-fixture programs render exactly, so per-segment state buys nothing.~~
**The "buys nothing" claim was measured wrong** by the TWP preview defect (see
the Fixed row below): `G53.x` writes the plane origin into G59 and every TWP
program cuts in two fixtures *sequentially*, so single-basis rendering was
wrong by the whole fixture delta on the NORMAL path, not a pallet-changer
corner case. Per-segment WCS is now implemented — canon `wcs_events` epochs,
per-epoch subtraction at extraction, `wcs_frames` on the wire, per-epoch
re-add client-side (`viewer/wcsEpochs.ts`) with vertex-baked display rebase —
and the two structural blockers dissolved: the rebase bakes the epoch delta
so the single `THREE.Group` survives, and `wcs_table` reliability is handled
by the `rewritten` flag (program-written fixtures pin the parse snapshot
instead of the live row).

### Websocket request IDs (issue #28)
**Test:** DEMAND · **Closed:** 2026-08-20 (deferred by agreement 2026-06)

Command→reply correlation. The single-client UI has never observed a mis-routed
reply, and every command's effect is visible in the next status frame.

**Reopens if:** a second concurrent controlling client ships (pendant, second
operator station), or a reply-routing bug is actually observed.

### Gantry dual-joint axes
**Test:** DEMAND · **Closed:** 2026-08-20

Two motors on one axis letter breaks the one-joint-per-letter assumption behind the
joint-ordered status arrays, `viewer_init.axes`, and the homing grid. Needs a
joints→letter map from STAT/INI, per-joint homing UI, and a decision on which joint
drives the viewer group. No such machine exists here to validate against.

**Reopens if:** a gantry machine is proposed — quote it as an architecture task, not
a machine.json job.

### Lathe UI semantics
**Test:** DEMAND · **Closed:** 2026-08-20

Axis math has been correct for XZ since the canonical↔joint fix, but there is no
lathe UI: G7/G8 diameter mode in the DRO, tool orientation display, CSS/G96 readout,
back-tool layouts. Building it blind would produce a lathe UI nobody has used.

**Reopens if:** a lathe is brought up on this stack.

### UVW in the preview/scrub transforms
**Test:** DEMAND · **Closed:** 2026-08-20

UVW axes are displayed and joggable, but evaluate as 0 in the part-frame and scrub
transforms. They are virtually never in a work/tool kinematic chain, the live model
still articulates them from `joint_pos`, and the limitation is documented in
CLAUDE.md's preview-limits section.

**Reopens if:** a machine with UVW in its work or tool chain appears.

### Rotary work-offset zero tick
**Test:** DEMAND · **Closed:** 2026-08-20

Zeroing a work-side rotary correctly changes only the DRO (RS274: offsets never
reorient the frame). A cosmetic tick on the platter rim showing where the angle
scale's zero points would be nice; nothing is wrong without it. Tool-side rotaries
have nothing to visualize by nature.

**Reopens if:** an operator reports being unable to find rotary zero.

### HAL-pin-driven auxiliary DOFs in machine.json
**Test:** DEMAND · **Closed:** 2026-08-20

Vises, tailstocks and ATC arms driven by HAL pins rather than joints (a vtk-vismach
capability). `hal_reader` could sample the pins, but collision semantics for
non-joint DOFs need real design — is a closing vise a crash or a clamp?

**Reopens if:** a machine here has a modeled auxiliary axis that matters for
collision.

### User-placed stock box / material removal
**Test:** DEMAND · **Closed:** 2026-08-20 (material sim rejected earlier by design)

CAM already covers material simulation; the control-side gap is motion safety, which
the collision sweep addresses. A user-placed stock body would give arbitrary machines
the cutting semantics that currently require a `stock: true` body in machine.json.

**Reopens if:** operators routinely run programs whose cutting contact is
indistinguishable from a crash on machines without a stock body.

### Timeline motion verbs (unified-timeline phase 3)
**Test:** — (design position) · **Closed:** 2026-08-20

Agreed design: the timeline unifies **display**, not actuation. Cycle start, pause
and abort stay in their constant home so a control never means two things. The
timeline never starts motion.

**Reopens if:** never, without revisiting the unified-timeline design position
explicitly.

### Stronger token mode
**Test:** DEMAND · **Closed:** 2026-08-20

Today's token is generated by the operator, set in the INI, and injected into the
served `index.html`, so browsers the gateway serves get it automatically.

**Threat model this accepts.** The gateway is a machine-control surface on a trusted
LAN. The token defends against: cross-origin WebSocket hijack from a page the
operator visits, and unauthenticated REST mutation by another device on the LAN. It
does **not** defend against an attacker already executing code on the LAN or on the
operator's browser host — such an attacker can read the token from the served page.
That is accepted: a machine tool on a network with a hostile host has larger problems
than the web UI, and physical E-stop remains the backstop. The launcher refuses to
bind a non-loopback interface without a token at all.

An operator-entered token (never served by the gateway) would close the read-from-page
vector at the cost of typing a secret into every browser on every reconnect.

**Reopens if:** the gateway is deployed on an untrusted network, or a multi-tenant /
remote-access story appears.

### Dedicated `run_surface_scan` websocket command
**Test:** — (superseded) · **Closed:** 2026-08-20

The surface scan reaches the backend as a generic `mdi` "O<surface_scan> CALL", which
the command policy cannot distinguish from any other MDI line. A dedicated gated
command was considered and rejected: the in-macro guard in `surface_scan.ngc` covers
strictly more — it also stops an operator typing the MDI call by hand, which a command
gate cannot — and it aborts before any probe motion, so the safety is equivalent.
Adding the command would have been a middle layer that dominates nothing.

**Reopens if:** the scan needs to be refused with a UI-level error *before* the
interpreter runs, e.g. because the G-code abort proves too coarse for operators.

### Gamepad stick → arbitrary machine axis
**Test:** DEMAND · **Closed:** 2026-08-20

Per-controller mapping profiles and the capture wizard shipped (5f1e2a4) and are
hardware-validated. Profiles map physical sticks to logical XY/Z; machine axes are
still resolved by letter. Assigning a stick to any axis letter is a want with no
reported need.

**Reopens if:** an operator needs to jog a rotary or UVW axis from a stick.

### Per-group machine-model visibility toggles
**Test:** DEMAND · **Closed:** 2026-08-20

Cheap and genuinely useful for looking inside a machine model, but it is a want, not
completeness. Nothing is wrong or unsafe without it.

**Reopens if:** it blocks diagnosing a model problem.

---

## Bounded — built to a stated line

### Websocket command coverage contract
**Line:** every command reachable on **any** dispatch path is gated, read-only, or
listed in `INLINE_EXEMPT` with a written reason.

Not bounded to the dispatched ladder, which is how four commands hid. Not extended to
proving handlers *behave* — that is each command's own tests. `test_command_policy`
parses both ladders out of `gateway.py` source, so a new handler on either path fails
the build unless someone classifies it.

### Payload validation (`COMMAND_SCHEMA`)
**Line:** bounds, arity and enum membership — nothing else.

Type (is it a finite number at all?) stays with `finite_int`/`finite_float` in the
handlers. Two non-overlapping claims cannot drift; merging them would mean either a
duplicated claim or rewriting 41 call sites. MDI is length-capped and nothing more —
parsing G-code server-side to decide policy is an open-ended project, deliberately
not started.

**Out-of-range posture.** Continuous operator inputs (override sliders, jog velocity,
spindle speed) **clamp** to the machine's ceiling and report the corrected value, so
the UI snaps back visibly; erroring on a slider drag is noise. Discrete and structural
values (axis index, joint, tool number, G10 axis words) **reject** — a clamped index
would silently act on the *wrong* axis or tool, which is worse than refusing.

**Bounds source.** Whatever the machine declares (INI, STAT), never a literal in a
handler. Where the INI declares nothing, `_OVERRIDE_FALLBACKS` substitutes exactly the
literal the handler used before, so a silent INI keeps today's behavior — but the
substitution is traced (`limits.ini_fallback`) instead of being invisible.

### WCS var-file units — settled by experiment, not inference
**Finding (2026-08-20):** the LinuxCNC var file stores G5x offsets in **machine
units**, independent of program units (G20/G21).

This overturns a comment in `gateway.py` that claimed the var file held
"interpreter-internal units" and that `_wcs_cache` therefore mixed units — a claim
that was never verified, and that was blocking the parse from being given the live
axis offsets. It also retires a suspected display bug: the Offsets panel renders all
nine rows in one table, so mixed units would have been an operator-facing lie. There
is no mixture; the seed and STAT agree.

**Experiment** (stock `sim/axis/minimal_xyz.ini`, `LINEAR_UNITS=inch`):

| Command | Program units | Persisted | Meaning |
|---|---|---|---|
| `G10 L2 P1 X2.5` | inch (default) | `#5221 = 2.500000` | matches `STAT.g5x_offset[0] = 2.5` |
| `G21 G10 L2 P2 X63.5` | **mm** | `#5241 = 2.500000` | 63.5 mm → 2.5 in — machine units, not program units |

The second row is the one that matters: it rules out "the file follows G20/G21", which
the first row alone could not.

**What IS true** from that old comment: LinuxCNC writes the var file only on shutdown,
so inactive rows on disk go stale within a session. That is a staleness problem, not a
units problem, and it has a different fix.

### Machine-asset cache: what the generation token covers
**Line:** a superseded load publishes nothing — not `failedParts`, not
`machineReady`, not the dedup slot. Its GEOMETRY is still cached, because that work
is paid for and valid for its own part ids.

The in-memory geometry cache stays keyed by part id, which assumes an id always means
the same geometry. True for every supported case: the model directory is fixed per
config. It would break only if one page session swapped to a different machine model
that reused an id for different geometry — recorded at the declaration with its reopen
condition rather than solved speculatively (IndexedDB is already URL-keyed, so only
the in-memory layer is exposed).

### Code-quality tooling (issue #36)
**Test:** — (answered) · **Not closed on GitHub**

An external contributor offered a PR for typechecking, linting, testing and dedup. The
project has since grown all of it: `vue-tsc -b` in the build, eslint plus a scoped-CSS
audit in `npm run lint`, vitest, pytest, Playwright e2e, and CI green since 2026-08-18.
So there is no work item left here.

Replying to or closing someone else's issue is the maintainer's call, not something to
do on their behalf — it is a conversation with a person, not a task. Left open
deliberately.

### HTTP-fetched bulk channels in the status object
**Line:** surface points and comp grid are carried across every status frame, keyed by
the version the gateway pinged, and consumers react on the version EDGE. The carry
survives a reconnect. It is not extended to anything the server already re-sends.

These arrive out of band — the gateway pings a version over the socket, the client
fetches the payload over HTTP — so the value is not part of any status envelope.
Writing it into `status.value` alone survived at most one animation frame, because the
next frame replaced the whole object; `status.value.surface_points` was therefore
`undefined` for any consumer not already latching it in a watcher.

Three things that made the obvious fix wrong, all now handled:

- **Fold in at FLUSH, not on arrival.** Stamping the carry onto a message when it
  arrives freezes whatever was carried at that moment, so a fetch resolving while the
  frame sat in the rAF buffer would be overwritten by the older value.
- **React on the version edge.** With the value on every frame, the old
  presence-triggered `compGrid = null` would blank the grid mesh ~30×/s. The edge also
  lets an EMPTY result clear the display — the previous `&& .length` guard existed
  only because the value kept vanishing.
- **Carry the same array reference.** Consumers watch these by identity; a fresh copy
  per tick rebuilds the surface `InstancedMesh` about thirty times a second.

The version sentinels in `bulkData` are now cleared on socket close, because the
gateway tracks "last sent to THIS connection" and re-pings the same version after a
reconnect — which the dedupe swallowed, so nothing refetched. Note the abort branch
there is defensive only: the sole abort today is the supersede, where releasing the
sentinel is correctly a no-op. Claiming it fixes a teardown dead-end would have been
wrong — nothing cancels those fetches on close.

`clearBulkCarry()` exists for test isolation only; production never clears the carry.

### Which fixture the program cuts in — and whether the preview is stale
**Line:** the preview names the fixtures a program actually cuts in when they differ
from the active one, says when it was parsed against offsets that are no longer live,
and offers one action that fixes it. It does not try to re-parse automatically.

The fixture list comes from the parse — the canon samples the work system at every
emitted segment — not from a regex over the source, which read the first 8 KB and took
the first WCS word, so a program that started in G54 and switched to G55 produced no
hint at all. Sampling at MOTION also means `M2`'s reset to G54 never counts as a
fixture used.

Staleness is detected by shipping the offsets the parse actually used, in machine
units, and comparing them against live status — not inferred from "did anything
change since load". `reparse_preview` is the one action: re-loading the same path at
the same mtime is a no-op (the poller's edge is `file != last or mtime != last`), so
the "reload the file to re-validate" promise in CLAUDE.md was not keepable in one step
before this. The same action refreshes the render, the soft-limit annotations and the
collision/scrub basis, because they all derive from the same parse.

Auto-re-parsing on every touch-off was rejected: it spawns a multi-second parse of a
possibly multi-MB program while the operator is mid-setup, repeatedly.

### Client command path (`fire()` vs `send()`)
**Line:** no command may travel BOTH paths, and no stop command may be droppable.
Commands that are raw everywhere stay raw, listed and justified.

"Route everything through `fire()`" would be wrong: 28 call sites are hold-to-move jog
pairs where a busy latch swallows the paired `jog_stop` and the machine keeps moving,
and the remaining raw state-changing commands are already disabled by their catalog
control inside the outer `<Gate>` fieldset *and* refused by the backend — a third
imperative re-check guards no reachable failure. What mattered was the **asymmetry**:
one command with two policies, where which one applied depended on which button the
operator pressed.

`COMMAND_COOLDOWN_MS` in `lcnc.ts` carries **transport policy only** — cooldown and
queue-safety, never gates. A gate table on the client would re-derive the backend's
`COMMAND_GATES` and drift, which `permissions.ts` forbids; a test asserts the table
contains no `gate:` key. Per-command cooldown is also what let the flag toggles stop
routing around `fire()` — a flat 200 ms latch was the reason they went raw.

`commandPath.test.ts` parses call sites and enforces this, mirroring the gateway's
coverage-contract discipline; `DOM_GATED_ONLY` is a ratchet, so a new raw-only command
fails the suite until someone classifies it.

### Surface-map rotary gate (`surfaceComp`)
**Line:** refuse to **start** surface-map work — probe a new map, or switch
compensation ON — while any configured rotary is off zero. Do **not** refuse to turn
compensation OFF, and do **not** auto-disable it mid-cut.

Turning compensation off while tilted is the safe direction and must never be blocked,
so the requirement cannot live on the toggle's own gate; the ENABLE direction is
guarded handler-side (`require_no_rotary_tilt`) and the UI picks which backend class
applies to which direction. Auto-disabling a live Z shim during a cut would move the
tool, so the "already enabled, now tilted" case gets a **label**, not an action.

Reads the canonical 9-slot position, never joint-ordered `machine_pos` — those index
differently on a non-trivkins machine, i.e. on exactly the machines that have
rotaries. The tolerance (`ROTARY_ZERO_TOL_DEG`) is sized to reject servo dither, not
to tolerate a deliberate tilt, and lives on the backend: `permissions.ts` forbids the
frontend deriving policy.

### `set_probe_vars` writable set
**Line:** a parameter is writable if this machine's **var file declares it** and it
is outside the reserved system ranges (`#1–#30` locals, `#5000+` system).

Not an exact allowlist of the documented `#3100–#3116` block (brittle — it would break
a custom probe macro), and not a numeric band like `#3000–#3999` (a proxy for the
hazard rather than the hazard: it would permit undeclared vars that cannot persist and
reject a legitimate var declared outside the band). The var file is the machine's own
statement of what is configurable, which is the same rule every other bound follows.
The system-range deny is unconditional *because* the var file legitimately declares
G28/G30, G92, WCS and tool parameters — poking those behind the interpreter's back
desynchronises the state that G10 L2, G92 and the tool table manage.

### Collision-sweep clearance bounds: certified per kins family
**Line:** each kins model bounds its OWN per-joint mid-chunk excursion, and a
property test certifies that bound against the model's real inverse. The sweep
knows no family's parameter names. A segment whose declared kins this client
cannot evaluate is reported as `uncertified`, not posed silently as identity.

The old bound read `machine.kins.params` — the trt-only `KinsParams` struct.
`specFromWire` puts trsrn geometry in `spec.trsrn`, a different field, so on the
TWP machine that read returned nothing at all: the rotary pivot collapsed to the
machine origin and the radius to the tool-length offset, against a real A lever
of about 2 m. Not loose — unrelated. Fixing it for trsrn alone would have left
the identical trap armed for the next family, because the break was structural:
a shared component reaching into one family's data by name.

**Residual, stated rather than glossed:** `MIN_ADV = 0.25` floors every
advancement step regardless of the bound, and the sweep's distance parameter
counts 1° as 1 mm. On a metre-scale machine a forced 0.25° step is ~8.7 mm of
surface travel at a 2 m lever — larger than the 2 mm margin. So a correct bound
does not by itself certify a machine of this size against arbitrarily thin
crossings; it removes the systematic blind spot, not the sampling floor. The
guarantee remains "no crossing wider than MIN_ADV of path parameter".

**Also bounded:** the bound is phase-independent — it charges φ²·amplitude
whether or not the chunk sits on a curvature peak — so a B or C sweep centred on
zero reads up to ~50× loose. Harmless in the sweep (for any pair a rotary
swings, the lever term dominates by two orders of magnitude; for a pair it does
not swing, the excursion is a few units against a certificate measured in
hundreds) and pinned in `kinsBulge.test.ts` so a regression is visible. The
A-lever term, which IS the budget for the miss class, stays within 3.5×.

**Reopens if:** a machine needs crossings thinner than MIN_ADV resolved — then
MIN_ADV has to scale with the model's largest lever rather than being a
constant.

### `halcompile` for the TWP kins stays out of `install.sh`
**Line:** documented as a one-time precondition in the sim README and in the
INI header; not automated.

`install.sh` has never built a realtime component. Making it do so would put a
compiler invocation that can fail on the install path of every user, including
everyone who does not want TWP, in exchange for saving one documented command
for those who do.

**Reopens if:** a second config needs a vendored component, making the
one-off a pattern.

### Switchkins transition vertices in the offline track
**FIXED 2026-08-22 (review P1, f689a5d + f568865).** The fix went further than
the "zero-length handling at the flip" sketched below: the flip segment
bundles the frame relabel WITH the real G53.x entry move (remap.py:1029 is a
real `G0 X Y Z B C` — the offline interp never resyncs its position at the
switch, so the segment start is wrong by the relabel jump). A zero-length
break would have swallowed the entry swing — the under-report direction a
collision sweep cannot afford. Instead `insert_flip_relabels` computes the
machine's true post-flip position through the family twins (joint-invariance
across the flip) and inserts it as a zero-length rapid vertex flagged `brk`
on the wire: the relabel connector is never drawn/swept/timed/lerped, and the
entry move sweeps from its true start. Measured on the probe below: both
flips get relabel vertices, and the 0→2 phantom was hiding 157 units of real
entry travel. A flip the twins cannot evaluate keeps the raw segment and
ships as `kins_flips_unresolved` — unhandled is said, never disguised.

**Line (historical):** the live behaviour is settled and the offline consequence is
identified, but the preview side is unverified until the TWP config runs.

Measured from the G53.6 capture (`~/twp-spike/capture-g536.ndjson`): at both
transitions the joints hold still (max |Δjoint| 0.0003 and 0.0041 — servo
dither) while world coordinates jump 645 mm at the 1→2 switch. So switchkins
swaps at a stationary pose and relabels the frame; it is not a move.

The offline stack interpolates within a segment using that segment's model. If
the wire ever carries the pre-switch and post-switch positions as consecutive
vertices, the sweep would interpolate a ~645 mm phantom move across one segment.
That direction is the safe one — it invents motion rather than missing it, so it
would show up as a spurious clash at the G53.x line rather than as a silent miss
— but it is still wrong.

**The check was RUN on 2026-08-21 and found the jump. This is now a
confirmed open defect, not a hypothetical.**

Probe program: identity-mode rapids, then `G68.2` + `G53.3`, plane-frame
rapids, then `G69` and more rapids. The preview wire came back with the
pre- and post-switch positions as CONSECUTIVE vertices:

```
[0] type=0  L6     (  50.000,    0.000,  100.000)
[1] type=2  L1029  ( 309.597, -654.904,  708.901)   flip 0->2, gap 931.16
[3] type=2  L10    ( 279.597, -684.904,  708.901)
[4] type=0  L12    (   0.000,    0.000,  100.000)   flip 2->0, gap 958.14
```

`track.mode[i]` governs the segment from vertex i-1 to vertex i, so the
segment carrying each gap is typed with the NEW mode: the sweep interpolates
~931 units of travel under the plane model across what the machine performs
partly as a frame relabelling at a stationary pose (measured live: joints
hold to servo dither while world coords jump 645 mm).

Consequences, all in the OVER-report direction — it invents motion rather
than missing it, so it cannot hide a crash: spurious collision hits along a
path never taken, phantom travel in the scrub timeline, and a long false
segment in the part-frame preview. Confined to programs that switch kins,
i.e. TWP programs on the newly shipped machine.

Note the flip vertex also carries a REMAP-file line number (L1029), the
line-attribution quirk already recorded in the TWP spike notes.

**Not fixed here** — the fix is a wire/track change (zero-length handling at
the flip, or splitting the frame change out of the motion segment) and wants
its own design pass rather than being bolted onto W8's acceptance run.

---

## Fixed

- **The run line-highlight parked on wrong lines for any program calling a
  sub or remap — and the first fix draft just turned it off.** (Review P1/P3,
  2026-08-22.) `motion_line` is reported per-executing-FILE, so a called
  file's numbering collides with the main program's; unfixable at the source
  (a queued motion carries no file identity, `call_level` tracks read-ahead).
  The detection (`check_line_attribution`) landed hardened — bare G28/G30 are
  motion (the draft's false positive disabled the highlight on clean
  single-file programs with a false "came from a subroutine" banner), G80 is
  a cancel, G10/G92/G52 axis words are settings — and the ACTUATING surfaces
  went positional instead of dark: the run playhead projects the live machine
  pose onto the track (`projectOntoTrack` — windowed, epoch-aware, brk-
  skipping; `motion_line` demoted to a residual-competing hint), and the 3D
  highlight is track-index addressed (`feedSrc` + `lineRunAround`, where
  contiguity disambiguates colliding numbers). Only the TEXT panel keeps the
  honest suppression + banner: a per-point main-file call-site channel is
  provably unavailable from the offline interp surface (`gcode.linecode`
  exposes no call level or filename), and a heuristic that can silently
  mislabel is the defect class being fixed.

- **Four commands were authorized by `armed` alone and were structurally invisible to
  the coverage test** (`set_compensation`, `set_compensation_method`,
  `simulate_probe_trip`, `confirm_tool_change`). A direct websocket client could enable
  machine-Z compensation on an unhomed or running machine. Moved behind the dispatch
  boundary; gates now match the frontend catalog. The *test boundary* was fixed first —
  gating the four without it would have guaranteed a fifth.
- **`confirm_tool_change` had no meaningful precondition.** Machine state cannot express
  "iocontrol is asking for a tool change", so the guard is the request pin itself
  (`require_tool_change_pending`), following the `require_no_eoffset` None/stale
  convention.
- **Payload values laundered through a local escaped the no-bare-cast guard.** Its regex
  matched only the literal names `msg`/`entry`, so `val = msg.get(axis)` followed by
  `float(val)` slipped through and put `G10 L2 P1 Xinf` on the MDI and arbitrary
  `#N=inf` into the parameter file. Three sites fixed; the guard now also catches the
  laundered shape inside the dispatch, with an allowlist that must name any legitimate
  non-payload cast.
- **Override ceilings were enforced only on the client.** The gateway hardcoded 2.0 while
  `MAX_FEED_OVERRIDE` / `MIN|MAX_SPINDLE_OVERRIDE` were parsed from the INI and shipped
  to the UI — so a builder who declared 150% had a backend that accepted 200%. That is
  policy enforced on the client, which `permissions.ts` forbids.
- **The preview subtracted the wrong work offset — for nearly every program, not
  just multi-fixture ones.** The extraction used the END-OF-PARSE offsets, and `M2`
  resets the interpreter to G54. So any program run in another WCS shipped points
  displaced by the whole fixture delta: the path shape was right, the entire thing sat
  at the wrong fixture, and on a rotary machine the error stopped being rigid because
  those coordinates then go through the kinematic chain. The basis is now captured at
  PROGRAM START — after the initcodes force the active WCS, before line 1 — which is
  the only basis for which `live offset + shipped point` is the true machine position.
  "First motion" was rejected on evidence, not taste: with a preamble that selects a
  different WCS it pins the path to the wrong fixture.
- **RETRACTED — "`wcs_table` mixes units in one rendered table".** Planning flagged this
  as an operator-facing lie on the strength of a source comment. The experiment above
  shows both sources are machine units, so the panel was always correct. The comment
  was wrong, not the code; it is corrected in place. Recorded here because a retraction
  that only lives in a chat log is how a phantom bug gets "fixed" twice.
- **A superseded machine-model load published over the newer one.** Nothing cancels an
  in-flight load when a different model arrives, so on a slow link the older load's
  `failedParts` replaced the winner's and its `machineReady` declared a still-loading
  scene ready.
- **The e2e mock's `reset` restored one field.** Specs mutate arbitrary status fields
  via `delta` and rewrite four more via `setAxes`, so anything beyond `work_pos` bled
  into the next spec — a passing test that silently depended on the previous one. It
  now restores a pristine snapshot taken at startup, and clears the recorded hellos.
- **The surface map could vanish and never come back.** Its value survived at most one
  animation frame in `status.value`, and after a reconnect the gateway re-pinged a
  version the client's module-level sentinel already held, so nothing refetched.
  Together that left the map gone for the life of the page.
- **`fire()` could silently swallow an abort.** It opens with `if (busy.value) return`
  — no feedback, no trace — and abort was routed through it from the keyboard and the
  gamepad, so an abort pressed within another action's 200 ms cooldown was discarded.
  Stop commands now bypass the latch entirely (`isNeverDebounced`), abort is on one
  path at all six call sites, and every drop is logged.
- **Two call sites hand-inlined `fire()`'s body** to get two sends under one latch,
  because the batch primitive did not exist. `fireBatch` replaces the copies.
- **Surface-map compensation could be probed and applied on a tilted machine.** The map
  is a machine-Z shim applied after kinematics, valid only with the tool normal to the
  mapped surface and the grid aligned to the work — and TWP support made tilted work a
  first-class thing this machine can do, so the gap became reachable. Gated in three
  places: the `surfaceComp` permission class (UI), `require_no_rotary_tilt` (direct
  websocket clients), and inside `surface_scan.ngc` (hand-typed MDI).
- **Unbounded list and string payloads.** `jog_cont_multi`'s `axes` was iterated with no
  length cap, issuing one `CMD.jog` per entry while holding the command lock; `mdi` text
  was passed at any length to a 256-char buffer that truncates mid-word and executes a
  different move. Both now refuse.
- **The collision sweep's clearance bound could not be computed for the TWP
  machine at all.** It read the trt-family parameter struct, which a trsrn
  declaration does not carry, so the rotary radius silently became the distance
  from the machine origin instead of the ~2 m distance from the faceplate axis.
  The bound now lives behind `KinsModel` and is certified per family by a
  property test that samples each model's real inverse; the adversarial case was
  verified to fail with the bound stubbed to zero. The old `console.warn` that
  admitted the gap is gone, replaced by a `CollisionResult.uncertified` reason
  shown on both the "clear" and the "N clashes" branches — a sweep that found
  hits is no more certified than one that did not.
- **Chunking capped the largest rotary sweep, not the total.** The ×2
  lever-drift inflation is justified by `1/(1 − rotRad) ≤ 1.65` at `rotRad ≤ 0.4`
  rad; with three rotaries turning at once the per-chunk total reached 67.5° and
  `1 − rotRad` went negative. The justification stopped holding on exactly the
  machines that sweep three rotaries.
- **One misspelled kins pin silently zeroed the kinematics.**
  `parse_kins_config` skips pin names it does not recognise and
  `kins_pivot_warning` fired only when *nothing* parsed, so six correct `setp`
  lines plus one typo left the viewer substituting 0 with no warning anywhere.
  On the nutating machine a mistyped `nut-angle` collapses the entire solution.
  The warning now names the missing pins.
- **The sim pose paired a live switchkins mode with a parse-time plane.** The
  TWP frame reached the client only as marker comments, so a machine parked in
  TWP — the state the upstream demo actually leaves it in — entering sim took
  its mode from the machine and its plane from whatever program was loaded.
  The three kins frame pins are now sampled live, all three or none.
- **A segment model wrote fewer joints than the machine has.** `poseAt` filled
  only the joints the segment's model drives (trsrn hardcodes six), leaving any
  tail from a preceding segment's model in place — a stale pose on a machine
  with more than six joints.

---

## W8 live acceptance (2026-08-21, LinuxCNC 2.9.4)

The TWP config was booted and the gateway gate run on it. Three defects only a
live boot could have found, all fixed before this record:

- **The documented `halcompile` precondition could not work.** It pointed at
  `scripts/kins_oracle/xyzacb_trsrn.comp`, which is the fixture ORACLE and
  tracks current LinuxCNC master; 2.9's halcompile cannot parse its
  handle-style pin API. The installable `@493926b56c` revision now ships at
  `examples/sim_config/twp/xyzacb_trsrn.comp`, with `test_kins_oracle_parity`
  comparing the two copies' kinematics statements so they cannot drift.
- **`twp-helper-comp.py` busy-spins.** Upstream's loop is a bare `while 1:`
  with no sleep, polling NML as fast as the CPU allows: 13m29s of CPU in
  13m33s of wall time, one core of four gone permanently. It starved the
  publish scenario outright. Forked to 20 Hz; 99.6% → 0.0%.
  **AMENDED (review P4):** the uniform 20 Hz fork was itself a defect — this
  record's "everything it publishes is display state" claim was wrong.
  `twp-is-defined`/`twp-is-active` are CONTROL-FLOW GUARDS remap.py reads
  (G68.2 aborts if TWP is already defined; G53.x aborts "No TWP defined" if
  not); upstream's spin made them synchronous, and at 20 Hz the
  `g69 / g68.2 / g53.3` sequence became a race the program lost roughly half
  the time — mid-run abort, machine in limbo. The loop is now SPLIT-RATE:
  guard pins at ~1 kHz edge-triggered (steady state = one pin read + compare),
  NML poll + vismach passthrough at 20 Hz. Measured on a live session: ~0.9%
  of one core. The full perf-matrix gate has not re-run since the split (the
  recorded W8 matrix covered the 20 Hz build; a matrix run needs a suite
  restart) — run it at the next restart; the sub-percent CPU and a full live
  TWP acceptance run (twp_parity truth/compare) both ran clean beside it.
- **`OPEN_FILE` pointed outside `PROGRAM_PREFIX`**, so the config booted with
  no program and `load_file` refused the path.

**Gate result.** Full matrix on the clean boot: zero lag windows in all nine
scenarios; `sigstop_trip` `sticky_ok` + `recovered_ok`. `preview_publish`
re-run to a real delivery (`delivered: true`, publish wait 8.5 s, RSS
130.8 → 172.0 MB — both inside the historical 7.4–14.2 s and 169–207 MB
bands). Reader cost with the three new TWP frame pins: pin-read avg 0.05 ms,
max 0.20 ms against a 5 ms threshold, zero `reader.tick_slow`.

**A precondition worth writing down, because it cost two vacuous runs.**
`preview_publish` needs an armed client, and `arm` is refused while a safety
trip is unacknowledged. With no armed client holding heartbeats the HAL chain
trips within seconds — so acknowledging the trip and then *disconnecting*
before starting the matrix re-trips it, and every later `arm` fails with
"Safety trip not acknowledged", surfacing as `reply_error: 'Not armed'`. The
delivery assertion (d0b43d8) caught both runs and refused to report their
numbers, which is exactly its job. The fix is to hold an armed, heartbeating
client for the duration of the run.

**Live behaviour confirmed on the shipped config:** `viewer_init.kins` reports
`xyzacb-trsrn` with all seven pins and no config warning; a preview of the
upstream demo emits `kins_frames = [-1.781761556, 130.245476621,
-40.855497803]`, matching the phase-3 live task run to six decimals, with every
segment typed TOOL/plane, `wcs_used = [6]` and
`violations_world_unchecked: None` — the trsrn twin checked every segment.
**CAVEAT (review P4):** this paragraph was a clean bill for the marker/twin/
limit plumbing only. On the same program, at the time it was written, the
rendered preview sat ~1 m from the machine path (the per-segment-WCS defect
below, then open) and the flip segments carried the phantom jump — an
acceptance record must say which layer it certifies.
- **Every negative jog was silently clamped to zero velocity.** W3's payload
  schema declared jog `vel` as `Num(lo=0, …, clamp=True)` — reading it as an
  unsigned slider. It is signed: the UI sends `vel = v * dir`, and for
  `jog_cont` the sign IS the direction. So `lo=0` turned every negative jog
  into `vel 0`, and because continuous inputs clamp *silently* by that same
  W3 policy, the button moved nothing and said nothing. Both jog modes, every
  axis, every machine. The bound was always meant to cap the SPEED, so it must
  be symmetric (`lo = -max`). **A magnitude cap on a signed field cannot be
  written as `lo=0`** — and the spindle-speed entry immediately above it in
  the schema, where `lo=0` is genuinely correct because a negative there is a
  direction *error*, is very likely what made the wrong shape look natural.
  Operator-reported; reproduced and verified live.

---

## Open — found by operating the TWP machine (2026-08-22)

### The preview does not match the machine on a TWP program
**FIXED 2026-08-22 (review P2, 3003dcf + 24137b5 + 8869513), verified against
the LIVE machine.** Per-segment WCS epochs: the canon snapshots the effective
basis at every motion (`wcs_events` — sampled in the same `_next_seq` call
that stamps the segment, so per-epoch subtraction is per-segment exact by
construction), the extraction subtracts each endpoint's OWN epoch basis, and
`wcs_frames` rows ship what to re-add — the live table row of the epoch's
fixture, or the parse snapshot for program-REWRITTEN epochs (the `rewritten`
flag; a G10 L2-written fixture's live row is not authoritative). Acceptance
(`scripts/twp_parity.py` on the live TWP sim, `simple_example.ngc`, TLO 22):
derived-vs-truth JOINTS max |Δ| 0.2651 mm (tol 0.5); the machine's traced
square passed the independent invariants (sides 99.66–99.96 of 100, planar,
normal exactly the G68.2 plane). The false "outside travel" tint is retired
by recomputing the bounds boxes from the re-based display geometry.

**Status (historical):** root-caused with measurements, NOT fixed.

Operator report: the sim and the real run both disagree with the preview, and
the path draws in the warn-tinted "outside bounds" style.

Measured on `simple_example.ngc`: the parse basis is G54
(`wcs_basis_index: 1`, `g5x = [1300, -200, -1400]`) while `wcs_used = [6]` —
the program's motion happens in **G59**, because that is where `G53.x` writes
the tilted-plane origin (`G10 L2 P6..9`). The wire therefore carries plane
coords offset by `G59 - G54`, and the client adds back the *live* g5x, which
is G54. Numerically: G59 = (1609.597, -854.904, -791.098), G54 = (1300, -200,
-1400), difference (309.597, -654.904, 608.902) — and the first plane-section
vertex on the wire is exactly (309.597, -654.904, 708.901). The plane section
renders about a metre from where the machine goes, which also pushes it
outside the travel box and triggers the overflow tint.

This is the recorded parse-time-WCS limitation, but on a TWP program it is not
a corner case — `G53.x` *always* relocates the origin into G59, so it is the
normal path. Compounding it, this demo also rewrites its own G54 at runtime
(`g10 l2 p0 …` on line 2), the separately-recorded program-rewrites-WCS gap.

**Not fixed here.** The preview basis is one offset for the whole program; the
fix is per-section WCS handling on the wire, which is the item closed earlier
in this file as "Per-segment WCS (Tier 2)" — and its reopen condition ("a
program needs two fixtures visible simultaneously") turns out to understate
it: a TWP program needs two fixtures *sequentially* and is wrong without them.
That closure should be revisited with this evidence.

---

## Wave 2 (2026-08-23) — operator reports after wave 1, P0–P8 complete

Plan: `~/.claude/plans/can-you-review-opus-shimmering-rain.md`. Commits
924a0e0 (P7 landed out of order), defca43 (P1), 82ed8c8 (P2), 1e559da
(P3), a30e69b (P4), 449c788 (P5), be08bdd (P6), plus the P8 tooling
commit. All root causes were confirmed live before fixing; every phase
carries unit + e2e evidence in its commit message.

- **P1 preview_schema stamp** — the gateway cache keyed on file+mtime only,
  so a gateway outliving a code upgrade served pre-upgrade payloads to
  hot-reloaded clients forever. Every payload now carries a wire-format
  generation; the poller auto-reparses on mismatch (latched, never a storm);
  the client banners absent/different stamps with a Reparse action.
- **P2 relabel seed** — flip relabels seeded from the previous tuple's end;
  canon-suppressed moves (G43 shifts, deduped first moves) made that a pose
  the bookkeeping had left. Seed is now the next tuple's canon start,
  un-peeled with its OWN tlo.
- **P3 abc ships on pose-dependence** (reports 1+2, the flat TWP preview /
  untilted sim head) — `should_ship_abc`: markers present OR raw abc ≠ 0
  (the per-epoch peel zeroes exactly the fixture-offset-tilt case) OR
  peeled-stream variation. Verified against the real stack: the constant
  tilt now rides the wire; a 1.18M-point 3-axis program still ships none.
- **P4 stale-TLO flags** (report 5, 11,532 false Z-max flags live) —
  worker ships a parse-time TLO snapshot (payload + __TLO__ stderr);
  poller drift edge (tool-table mtime / applied-offset, idle-gated,
  debounced, G49-safe) auto-reparses; client hint covers the in-run
  window; the overflow box gains the applied TLO so both bounds surfaces
  finally agree.
- **P5 off-path playhead latch** (report 6, gap_p50 33→319 ms through the
  toolchange) — `viewer/runWatcher.ts` state machine: windowed when
  attached, exactly ONE full scan on escape, OFF-PATH frozen with a chip
  and a ≤1 Hz strided re-probe. Plus the two never-closing gates:
  fixture-table change keys now cover only USED non-rewritten rows
  (usedWcsRowsKey), and `_pfScheduleWcsRefresh` early-outs unless the
  rebase can differ from identity. Op-budget vitest on a 200k track pins
  the regression class.
- **P6 per-point line trust** (report 3) — trust is per point (line
  exists + can move + stream-compatible + not in a `(WEBUI_SUB=…)` span);
  `lines_untrusted` now means NO point trusts. The positional playhead
  publishes {line, trusted, subName}; GcodePanel shows "in subroutine
  (name)"; off-path SUPPRESSES rather than falling back to colliding
  motion_line numbers. **Decision: NO monotonicity gate** on the
  playhead/highlight — legal o-loops and run-from-line legitimately move
  backward; a monotonic filter would break them to paper over a class the
  positional matching already handles.
- **P7 config drift checker** (report 4's class) — the deployed config is
  a one-time copy; `scripts/config_sync_check.py` prints exact drifted
  lines (whitelist: runtime artifacts whole, per-install settings lines);
  warn-only from install.sh. Its first run caught the deployed copies
  missing the P6 markers (harmless — all deployed SUBROUTINE_PATHs point
  at the repo, verified) and that P6's marking pass missed the TCP
  config's top-level remap_subs.
- **P8 tooling** (question 7) — twp_parity: 6-joint compare (±180°-wrapped
  rotaries), swept-axes-set completeness, path-overlay metric, trt
  dispatch, real wire abc through the derivation; `scripts/preview_gate.py`
  golden summaries per config (checked in: twp + 3axis, generated against
  headless DISPLAY=dummy sims); `viewer/displayPipeline.ts` extracts the
  display DECISION pure, and its test is the L1 display oracle — decision
  + transform composed, asserting a held-tilt program DRAWS tilted.

### Found by the hardened parity gate (P8, 2026-08-23) — FIXED same day
### (acc1f50) after the operator hit it live

**The offline interpreter poses uncommanded axes at program-zero of the
active fixture.** Measured on the TWP config (wave-1 truth capture,
hardened compare): derived joint A = 19.05° — exactly G54's A rotary
offset — while the machine held A = 0 throughout; B and C only matched
because their fixture offsets happen to equal the parked pose.
Operator-visible: the work-side A faceplate posed 19° off in the scrub
sim ("sim ≠ run, sim == preview" — sim and preview share the
derivation). Initially recorded as open ("no non-guessing fix at the
worker layer") — that judgment was WRONG by one move: the fix is not to
correct the OUTPUT but to correct the interpreter's INPUT. The worker
now appends one `G53 G0 A… B… C…` initcode built from live stat — the
same position sync task performs at run start — and the canon re-arms
its first-move suppression at the first real program line so the sync
seeds position without recording motion. Nothing is guessed; commanded
axes then behave exactly as the run will (the command records a real
change from the live pose). PREVIEW_SCHEMA → 5.

**Design decision recorded — output-rebase heuristic REJECTED:** a
"rebase provably-uncommanded rotaries" pass (constant machine value +
axis word absent from source) was built and then thrown away: a REMAP
commanding an axis to exactly the fixture offset — this very config's
B/C, whose G54 offsets equal the orient targets — is indistinguishable
from an uncommanded axis in the canon output, and rebasing it would
UNTILT a correct preview whenever the machine parks elsewhere. Fixing
the interpreter's initial state has no such ambiguity.

**Parity gate now 3/3 MATCH** (joints x6 max 0.2651 mm, rotary
residuals 0.0; swept axes; per-line overlay max 0.0044 mm over 221
main-level samples). Overlay calibration recorded: remap-internal
motion (call_level > 0 — the g53.x approach/orient) is transit the
preview omits by design (first-move suppression; the client prepends
the real entry at sim entry) — its ENDPOINTS are validated by the
joints gate, its PATH is not claimed; scoring it read 100+ mm of false
error. Known residual: the synced rotary pose is parse-time state — a
jogged rotary after load needs a reparse (same class as WCS drift; the
P4-style drift edge could later watch rotary drift too).

> **Correction (2026-08-23, W3 P6):** the "transit the preview omits by
> design" wording above is wrong about the PREVIEW side: the canon
> records and the worker SHIPS call_level>0 segments (the golden's
> `sub_names` carrying the remap wrappers proves it — nothing filters
> by call level). Only the parity OVERLAY skips those TRUTH samples;
> what the preview genuinely omitted pre-schema-6 was the SUPPRESSED
> first-move class, which W3 P1 now ships as unknown-start endpoints.
> Also: the 0.2651 mm joints number was a HARNESS artifact — endpoint =
> last 50 Hz sample with the line ⇒ up to ½·a·t² ≈ 0.22–0.27 mm of
> decel tail; with W3 P6's transition-sample endpoints the same capture
> measures 0.0316 mm.

**wcsEpochs `rewritten` referee — bounded residual (W3 P6, experiment
run 2026-08-23).** `wcs_event_rewritten` decides "did the PROGRAM write
this fixture" by comparing the epoch basis against the temp var-file
rows — the stalest copy (LinuxCNC writes the var only at shutdown, plus
gateway patches). A post-shutdown touch-off can therefore spuriously
flag operator state as program-rewritten, degrading that epoch to
parse-snapshot pinning (honest but touch-off-inert; eps 1e-3, never a
geometric lie). The candidate perfect referee — diff the temp var file
before/after `gcode.parse`, changed rows = program-written — was
EXPERIMENTALLY DISPROVEN: a sentinel planted in G54 X (5221) survives a
parse whose program executes `G10 L2 P0 X1300`; the offline interp
rewrites the file at M2 but with the LOADED values, not the program's
G10 writes. No better referee exists without interp changes; recorded
as a bounded residual.

### The bounds HUD contradicted the validator and the machine (operator
### report, 2026-08-23 — FIXED, acc1f50)

On the 3-axis config, Haus_Brunnen showed "Toolpath exceeds bounds" in
the HUD while the per-line validator was clean and the real run proved
in-bounds. Root cause, measured: the HUD's geometric box applied ONE
live TLO uniformly to an envelope built from mixed-TLO segments — the
program's `G53 G0 Z0` retract is a program-space vertex at exactly
−G54.z (153.088), so machine Z computed 153.088 − 153.088 + 56.63 =
56.63 > the 0.10 limit: wrong by exactly the applied tool length. Two
implementations of one check will disagree; the weaker one is deleted.
The HUD flag now derives from the SAME per-line validator as the marked
lines and scrub findings (current via the P4 TLO-drift auto-reparse;
the wcs-stale hint covers the drift window; unchecked payloads claim
nothing). This retires the P4 change that added live TLO to the box —
patching the weaker check was the wrong layer.

### Deferred with designs recorded (P8)

- **L2 display probe**: `window.__lcncDisplayProbe()` — the running page
  returns drawn-vertex checksums + FPS stats for a playwright e2e; budget
  asserted per frame. Needs the e2e harness to boot a headless sim (the
  DISPLAY=dummy pattern above works).
- **L3 live probe**: the same probe surfaced through browser telemetry so
  a live session can be interrogated post-hoc (`browser.viewer.perf`
  already carries the timing half).
- **Full scene assembly in displayPipeline**: compose decision + rebase +
  transform + split into one pure "what would the scene hold" function;
  today the L1 oracle composes the two layers the defect crossed.
- **config_smoke**: boot each shipped INI headless (DISPLAY=dummy +
  stdin-open trick, see scripts/preview_gate.py docstring), assert the
  gateway's viewer_init builds and the safety chain reports complete.

### Owed at the next suite restart (accumulated live-verification bucket)

The gateway/suite session that these fixes were developed against ended
mid-wave; the following claims are code-complete with offline evidence
and need one live pass: P0 TCP config boots bannerless; P3 tilted
preview overlays the backplot + sim head at B≈−40.9/C≈130.2; P4 the
11,532-flag payload auto-reparses to 0 once idle; P5 gap_p50 ≈33 ms
through tool_touch_off (browser.viewer.perf); P6 main-file lines
highlight through a toolchange run with the off-path chip showing; and
the wave-1 perf-matrix re-run.

## Wave 3 (2026-08-23) — operator retest: residual offset, approach, highlight

Operator reports after wave 2: (1) "still a small offset between preview
and actual run/sim", (2) "the sim does not do the same moves while
approaching the square", (3) "line highlight stops at line 7, blank
lines light, never reaches M2" — plus two architecture questions
answered below. All root causes were confirmed read-only before any fix
(commits 2b17426..this).

**P0 — the small offset was D1: TLO subtracted in WORLD axes**
(`partFrame.ts`) while applyState phase 3 and the collision worker
subtract along the TILTED tool axis — a constant 12.58 mm rigid offset
of the drawn plane at the held tilt (C=130.2455, B=−40.8555, TLO z=22).
Run and sim agreed with each other; the drawn polyline was the odd one
out — exactly the report. Rule now: **the TLO subtracts in the tool
node's world rotation — three consumers, one rule.** Gate gap closed:
partFrame gains a tool-side-rotary+TLO fixture (the trunnion's tool
group hangs untilted under root, so the frame of subtraction was
invisible to every prior test) and the L1 oracle asserts drawn
POSITIONS against quaternion-derived truth, not just tilt.

**P1 — approach part 1 (D2): suppressed first moves ship as zero-length
unknown-start endpoints** (`rapid_ustart`, PREVIEW_SCHEMA 5→6). The
canon used to drop the whole segment — erasing the program's own first
rapid, so the sim entry lerped straight to remap-internal motion. The
endpoint is a commanded pose the run will visit: it ships zero-length
(0 s / 0 dist by construction), RDP-anchored (collinear points would
drop), limit-checked as moved-to via a start=None convention in all
three checkers (the parked-axis attribution would have skipped it), and
unioned into the client brk channel so every consumer inherits
never-cross-the-connector. prependEntry supersedes the unknown approach
with the real live-pose→endpoint rapid. The rotary-sync initcode stays
fully suppressed (its endpoint IS the live pose).

**P2 — approach part 2 (D3): the k=0 relabel seed.** All kins/frame
markers firing BEFORE the first recorded segment produced no flip in
`insert_flip_relabels` (loop from k=1) — the first tuple's start stayed
the startup-labeled initcode pose: a ~962 mm phantom worth ~4.8 s on
the first scrub segment, polluting stats and the joint-side limit
subdivision. The k=0 correction re-expresses merged[0]'s START through
the same twin math and patches in place (endpoint-only wire — no
geometry change); ustart-first tuples are skipped, no-twin cases join
the unresolved count.

**P3 — approach part 3 (D4, latent): the entry conversion mixed
frames** — LIVE kins pin + live plane pins with epoch-0 (plane-frame)
terms; parked in identity after g69, the entry start landed ~(G59−G54)
≈ 900 mm off. Design position: **joints are the physical invariant,
kins maps are labelings** — naming the live pose in the track's
coordinates uses the TRACK's first-segment labeling (mode/frame/epoch-0
as ONE triple), making jointsForSample(entry) round-trip to the live
joints by construction. The live pin stays authoritative only for the
run playhead's forward kins (actual machine state) and as the legacy
fallback for mode-less tracks.

**P4 — highlight (D5a+d): one gating rule, honest end.** The scrub path
forwarded RAW sample lines to GcodePanel (blank line 5 lit from
square.ngc's L5; scrollToLine(1029) fired for the remap point) while
the run path gated per-point. `displayLineForPoint` is now the single
shared rule; the pose emit carries raw (clash tint + 3D path highlight
— their data shares the sub-relative numbering, self-consistent) and
gated (text panel) lines separately. `atTrackEnd` presents an explicit
"end" state mirroring "entry" — trailing non-motion lines (M2) are
unknowable, never guessed, and the highlight no longer freezes on the
last attributable line.

**P5 — highlight (D5b+c): markers + advisory.** square.ngc gains
WEBUI_SUB markers (its line numbers collided with the main file's and
three points false-positively trusted — main 4/6/7 lit from the sub's
own numbering); deployed copy byte-synced. Point-level heuristics for
the unmarked-sub class REJECTED (no file identity in the canon; W2 P6
no-monotonicity precedent); instead a FILE-level advisory ships
(`unmarked_subs`): external o-calls resolved through SUBROUTINE_PATH
whose files lack markers → one info-tier "Line tracking" stats row.
Unresolvable names claim nothing.

**P6 — harness corner-exactness + correspondence** (see the dated
corrections in the wave-2 section): endpoints := transition samples
(0.2651 → 0.0316 mm on the same capture); joints gate pairs per line by
LAST-in-execution-order derived vertex; overlay excludes ustart
vertices from span claiming and judges only a line's LAST truth run
(collided lines). Validated 3/3 MATCH against the wave-2 capture via a
SUBROUTINE_PATH shim serving the capture-time square.ngc — the P5
markers shifted the sub's line numbers, so the old capture corresponds
only to the pre-marker file. (Found the hard way: the un-shimmed
compare read exactly 100.0 mm = the square's side, the signature of
off-by-one line correspondence. Note: the interp chokes on an
over-long SUBROUTINE_PATH with "Bad character 'g'" — keep shim paths
short.)

**P7 — goldens regenerated (twp) at schema 6**, every delta matching
prediction: rapid 7→9 (ustart + relabel vertices), brk_count 0→1,
sub_names +square, trusted 3/7 → 1/9 (the three false positives gone;
exactly the L4 ustart vertex remains trusted — 0/N would have been the
red flag), wcs_epochs 1→2 (motion now exists under the pre-plane G54
epoch; `rewritten` stays 0 because the disk rows coincide — the A4
inertness). 3axis goldens: restart-window bucket (their config must be
the running one; also carry schema 6 + the two new summary fields).

**Architecture verdicts (operator questions).** "Let LinuxCNC do the
sim" (full task/motion shadow instance): REJECTED for preview — HAL's
shm keys are compile-time constants (`hal_priv.h HAL_KEY`, no env
override; upstream #2716 unimplemented; the launcher's
/tmp/linuxcnc.lock auto-kills a second instance headless), and
task/motion has NO faster-than-realtime knob (uspace_rtapi_app
nanosleeps real servo periods), so a shadow sim costs 1:1 wall-clock —
a verification tool, not a preview. The only unpatched path if ever
wanted as a "verify run" feature: IPC-namespace (unshare --ipc) shadow
+ NML-over-TCP client.nml, with `linuxcnc.nmlfile` per-channel on the
gateway side (~3 lines client-side). Industry pattern (Heidenhain
PLANE SPATIAL sim, Siemens CYCLE800, Okuma 3DVM): share the kinematic
model between motion and graphics — our architecture. "How do other
UIs handle TWP": they don't — gremlin/AXIS/QtDragon draw program
coordinates with at most a rigid [DISPLAY]GEOMETRY rotary transform
(upstream's own TRT demos name only the tilt axis); Sigma1912 shows
tilt only via vismach, disjoint from the backplot.

**Owed at the next suite restart (wave-3 additions to the bucket):**
fresh twp_parity truth capture against the marker-shifted square.ngc
(the wave-2 capture only corresponds to the pre-marker file) —
expect joints ≤ ~0.05 mm with the P6 endpoints; 3axis golden regen at
schema 6; live D1 check (preview overlays run/sim with zero rigid
offset at the held tilt); sim shows the two-stage approach with a
realistic first-segment time and stats −962 mm (D2/D3);
identity-parked sim entry lands on the live model (D4); scrub/run
highlight: L4 → "(square)" chip → "end", no blank-line lights, no
scrollToLine into remap linenos (D5); plus everything already listed
in the wave-2 bucket that has not yet had its live pass.

## Wave 4 (2026-08-23) — operator retest: highlight the call line, not a chip

**Report.** After wave 3 the sim and run agree, but the highlight
regressed to "nothing": per-point trust on the TWP demo is 1/9 (only
the L4 endpoint — every other point is remap/sub motion, correctly
untrusted → gated to null), so the operator saw only the "(square)"
chip and asked the right question: why not highlight the `o<square>
call` line while inside the sub, and the correct lines before/after?
Also asked: is the sub name hardcoded (no — the `(WEBUI_SUB=square)`
marker ships it), and are the blank lines 5/8/10 an overlay artifact
(no — the file itself has blank lines there; GcodePanel renders the
main file verbatim).

**Design: call-site attribution, text-verified (SCHEMA 7).** A sub
span's points may display the MAIN-file line that invoked the sub —
the o-call line or the remap trigger line — when that line can be
verified from the main file's own text:

- **Marker syntax** gains an optional trigger declaration:
  `(WEBUI_SUB=g533remap CALLER=g53.3)`. o-word subs need no token
  (`o<name> call` is verifiable from the name); remap wrappers declare
  their trigger code. All twp + 5axis-tcp remap_subs templates carry
  tokens now (on_abort_* wrappers have no main-file trigger — none).
- **Unique-site rule** (`attribute_sub_callers`, pure, unit-tested): a
  depth-0 span attributes iff EXACTLY ONE comment-stripped main-file
  line matches `o<name> call` or the CALLER token (numeric word guards:
  `g53.3` never matches `g53.36`, `g69` never matches `g69.1`). Zero
  or several sites → no claim (chip-only + one stderr note). Nested
  spans never attribute — their caller line lives in the outer sub's
  FILE, the very collision this machinery exists to avoid.
- **Positional attribution was implemented, probed, and DISPROVEN**:
  the interpreter fires canon `next_line` only for plainly-executed
  blocks — never for o-call lines, remap trigger lines, blanks, or
  comment-only lines (empirical next_line capture on the live demo:
  the backward-jump "caller candidate" landed on the PREVIOUS sub
  file's last line, e.g. 17/27 instead of 7/9). So no canon-side
  signal can disambiguate multiple call sites of the same sub; those
  programs keep the chip-only display, recorded as the known limit.
  (A possible future refinement — bracketing a span between its
  surrounding trusted main-line points — is sound only for main files
  with no o-word control flow; not built, no demand yet.)
- **Wire**: `feed_cline`/`rapid_cline` u16 per point (0 = none),
  resolved post-RDP with the outermost-attributed-span rule; PREVIEW_
  SCHEMA 6→7 auto-reparses warm caches. Client merges into
  `scrubTrack.cline` (mislengthed drops the channel, never guesses);
  entry vertices carry none.
- **Display**: `displayLineForPoint` prefers the point's own trusted
  line, then the attributed call line (`viaCall`) — ONE rule, so the
  sim scrub emit and the run playhead both light L4 → L7 (orient) →
  L9 (square) → end on the demo, with scroll following. ScrubBar
  readout: "L9 (square)". GcodePanel's sub chip drops warn→muted with
  a truthful tooltip when the call line is lit (invariant: a trusted
  own-line point is never inside a marked span, so subName +
  currentLine ⇒ attribution). Clash tint / 3D highlight keep RAW
  lines (self-consistent sub-relative numbering) — unchanged.

**Verification.** Live demo parse: `rapid_cline = [0, 7, 7, 9, 9, 9,
9, 9, 9]`, all spans attributed. preview_gate summarize gains
`cline_lines`; twp goldens regenerated at schema 7 with exactly the
predicted drift (simple_example: `cline_lines [7, 9]`; square
standalone: `[]` — its sub is in-file, no call site, honest none).
Suites: pytest 479 + new attribution class, vitest 455, build clean.

**Owed at the next suite restart (wave-4 additions to the bucket):**
operator visual pass — scrub/run the demo, expect continuous
L4 → L7 → L9 → end highlight with scroll, "L9 (square)" readout,
muted chip tooltip naming the call line; 3axis goldens regen now needs
schema 7 (supersedes the wave-3 "at schema 6" entry).

## Wave 5 (2026-08-23) — run-highlight spec + inline subroutine view

**Report (screenshot).** Real run of the TWP demo: L7→L9 highlighted
correctly (wave 4 works live), but blank line 8 stayed highlighted
after the run ("8 / 13 (62%)"), the first lines never highlighted, and
M2 never did. Operator (rightly): "are we just fixing this as things
pop up? … let's think this over properly."

**Where motion_line comes from (read from the 2.9.4 source).** The
interpreter stamps each canon motion with its sequence_number
(`emccanon.cc interp_list.set_line_number`); the number rides the
motion queue as the segment's trajectory id; task publishes the id of
the segment the realtime controller is executing
(`emctask.cc:705 stat->motionLine = emcStatus->motion.traj.id`). It is
a bare integer with NO file identity — inside square.ngc it is
square's own lineno — and after a program ends it holds the LAST
executed id until a state transition resets it to 0 (both observed:
the stale 8 = square.ngc's `g0 x0y0z120`, later 0). `call_level`
cannot qualify it: interp read-ahead is back at level 0 while queued
sub motion executes (W2 finding).

**Other UIs (read from installed sources).** AXIS:
`set_current_line(stat.motion_id or stat.motion_line)` (axis:816).
gladevcp/gmoccapy: `highlight_line(stat.motion_line)`
(hal_sourceview.py:152). QtVCP: same field raw. All of them highlight
the colliding wrong line during subroutines, with no end-of-program or
approach handling. Nothing to adopt — our parse-time marker spans are
strictly more information than the live channel any UI reads.

**The display spec** (implemented as ONE pure function,
`trackHighlight.resolveCurrentLine`, every branch vitest-pinned):

| State (run or sim) | Panel shows | Verified by |
|---|---|---|
| idle | nothing; panel editable | stale motion-queue ids NEVER display |
| approach / off-path, motion_line text-trusted | that main line | `mainLinesTrusted` per-line set |
| off-path otherwise | nothing | no honest signal |
| on-path trusted point | its line | per-point lineOk (W2 P6) |
| on-path marked o-call span | call line + the sub's lines INDENTED under it, its own executing line highlighted | markers + W4 cline + the call line's text IS `o<name> call` |
| on-path remap span | trigger line + chip (no expansion — system plumbing) | W4 CALLER rules |
| unattributed / nested span | chip only | W4 rules |
| terminal vertex | the program's M2/M30 line + "end" readout | `programEndLine` unique-statement scan |
| non-motion lines | never hold a highlight | execute in ms between motions — motion-anchored playhead limit |

Known bounded residual: during OFF-PATH motion of a marked sub
(toolchange park), motion_line carries that file's linenos and displays
iff one collides with a text-trusted main line — strictly smaller than
the pre-W2 raw fallback, self-correcting on re-attach.

**Inline sub view (operator's design: indent, not a swap).** Row model
`subRows.ts` (pure): virtual-scroll rows walk main → indented sub →
main; sub rows carry the SUB file's linenos (muted) and take no
main-line marks/selection/run-from-line clicks. Expansion only while
the span executes, only when the call line's comment-stripped text IS
`o<name> call` of exactly the span's name (remap wrappers and nested
spans never expand by construction), ≤500 lines, never in edit mode.
Source served by `GET /subfile?name=` — bare-token name gate,
SUBROUTINE_PATH first-hit resolution with realpath containment (an
escaping symlink yields 404, never a later-dir fallback the
interpreter would not have used). Client cache per name, cleared on
every new payload.

**Verification.** vitest 468 (resolveCurrentLine + subRows + end-line
tables), pytest 482 (subfile resolver), builds clean. No wire/schema
change.

**Owed at the next suite restart (wave-5 additions to the bucket):**
the /subfile route needs the gateway restart before the indent view
can fetch; operator visual pass — run the demo, expect L4 (whole
approach) → L7 (orient) → L9 with square.ngc indented and its lines
walking → L12/M2 → cleared + editable panel at idle; same scrubbed in
sim.

## Wave 6 (2026-08-23) — sim-vs-actual trajectory gate + rotary-state freshness

**Report.** Sim showed line 7 as "an arc leading into the plane"; the
real run "plunges straight" and "does not go to the start of this arc".
Operator: "is it even achievable to get parity?" — then the
requirement: dump the sim trajectory and the real trajectory to files,
a harness must show both match, over a corpus of test programs,
"before that it's not proven correct."

**Root cause (live data).** The rotaries were parked tilted
(B −40.855 / C 130.245 — the previous run; `;g69` restores nothing,
M2 moves nothing). A fresh parse at that pose yields abc CONSTANT —
line 7 IS a straight plunge. The gateway's cached payload was parsed
untilted — its orient sweeps B 0→−40.86 / C 0→130.25, an arc whose
start pose the run never visits. Sim and run each answered a different
question ("from the pose at parse time" vs "from the pose now"). This
also explains the earlier missing-L7-highlight report: the real orient
was off the stale track → off-path → suppressed.

**Parity IS achievable — the preview has exactly four run-time state
inputs, all now freshness-guarded:** WCS table (per-epoch terms +
rewrite snapshots), tool length (TLO-drift auto-reparse, W2 P4), XYZ
start (entry move, W3), and — closed this wave — ROTARY pose: the
worker emits its schema-5 seed as an `__ABCSEED__` stderr line, the
status snapshot carries canonical `rotary_abc`, and the poller's
existing idle-gated debounced drift block also runs
`evaluate_rotary_drift` (0.01°) → reparse, re-seeding from the current
pose. What parity can never include: wall-clock (the sim runs the
estimate axis) and corner rounding within the program's G64 budget —
the gate below compares paths with a per-program tolerance, not clocks.

**The gate (operator's design, sharpened).** The existing twp_parity
harness parses FRESH at capture time — parse-state == run-state by
construction, so cache staleness was invisible to it. sim_parity.py
closes that: per corpus run it (1) saves the RUNNING GATEWAY'S cached
payload after an idle settle window (the drift edges are part of what's
under test), (2) captures the real run via sample_run (sim-config +
on/homed guards; truth file now opens with a context header: axes/kins
wire shapes, PartFrameWcs, wcs_table rows, start joints), (3) replays
the payload through the ACTUAL client code — decodePreviewStreams →
buildScrubTrack → buildEntryTrack → sampleTrack + jointsForSample, all
extracted as single pure implementations (W6 P1) so the harness and the
browser share one math — via `npx vite-node lcnc-webui/scripts/
simDump.ts`, and (4) gates on BIDIRECTIONAL 6D joint-space path
deviation (deg ≙ mm; a synthetic 40-unit detour reads 0.0 from the
straight side — one direction is blind to exactly the arc class). Null
sim joints are counted UNCHECKED; >5% refuses to certify.

**Offline adversarial validation:** the gateway's actual stale cached
payload vs a fresh-state replay diverges 136 joint-units against tol
0.5 — the reported bug fails the gate by 270×. Corpus
(scripts/parity_corpus/twp.json): the TWP demo ×2 BACK-TO-BACK (run 2
starts tilted — green only through the drift reparse) + a linear/arc
program with uncommanded rotaries.

**Owed at the next suite restart + machine-on session (P4):**
`scripts/sim_parity.py gate --corpus scripts/parity_corpus/twp.json` —
expect GREEN including the back-to-back case; record the numbers here
and tighten per-program tolerances from the first live data. 3-axis
corpus at the next 3-axis session.

### W6 P4 — first live gate run (2026-08-24, LinuxCNC 2.9.4 sim, suite restarted)

**GREEN**, tol 0.5 (6D joint units, deg ≙ mm):

| run | truth→sim max | sim→truth max |
|---|---|---|
| twp_simple_example run 1 (from homed, untilted) | 0.000 | 0.040 |
| twp_simple_example run 2 (BACK-TO-BACK, tilted start) | 0.001 | 0.027 |
| parity_linear run 1 | 0.007 | 0.009 |

Run 2 is the arc-vs-plunge adversarial case passing THROUGH the live
rotary-drift reparse (`gcode.reparse_rotary_drift` fired between runs;
the gate fetched the re-seeded payload). Sim-vs-actual trajectory
parity on this corpus: ≤ 0.04 units everywhere.

**Live finds, all fixed in-session:** (1) gateway SUBROUTINE_PATH
parsing never expanduser'd `~/…` entries — ALL five dirs silently
dropped (probe-macro listing and /subfile dead on this config);
(2) sample_run hung forever on M6 — tool change blocks on the UI's
confirm_tool_change; the gate session's WS keeper (browser stand-in:
hello + heartbeat + arm + trip-ack + estop_reset + machine_on +
confirm_tool_change) is the reusable recipe, and sample_run now aborts
stale runs and refuses on timeout instead of writing garbage; (3) THE
GATE'S FIRST REAL CATCH: a plain-G54 program run after the TWP demo
executes under TOOL kins (M2 restores G54, NOT the switchkins type —
the phase-3 trap, now demonstrated at 855 units truth-vs-sim). Fixed in
the corpus program with a leading g69 (well-formed switchkins practice);
the live kins TYPE at run start is the identified FIFTH run-time state
input — seeding the preview's startup kins from the live pin (via the
worker ctx, which the gateway can populate from hal_reader) is the
designed follow-up, on the ledger.

## 2026-08-24 — step-back review: the three "is it broken?" reports, the jog-settle fix, and the TWP branch split

Operator-triggered review ("either the UI does not show what's really
happening underneath, or the underneath is already broken"). Verdict:
the math is sound — the sim-parity gate had certified sim-vs-real to
0.04 units two days earlier — but the suite had NO mode visibility, so
three correct-but-unexplained behaviors read as deep breakage:

1. **Preview chased rotary jogs in ~2 s snaps.** The W6 rotary-drift
   edge is armed exactly when jogging is permitted (interp stays IDLE
   through a manual jog) and had no motion suppression; a program that
   never commands a rotary ships that rotary as a CONSTANT at the
   parse-time seed, so each reparse re-posed the whole path through the
   new head pose. Between reparses the drawn path rotates smoothly with
   the A table (vertices baked at A_seed under the live-rotating
   workRotGroup: rendered pose = R_A(A_live − A_seed)·p_tool — the peel
   and re-apply cancel only when live == seed; NOT a double-apply bug).
   **FIXED (5128d3c): `rotary_drift_settled`** — the drift edge fires
   only when the live pose is unchanged across two consecutive 2 s
   samples AND the trajectory reports no motion. One honest re-anchor
   after the jog stops — that snap is BY DESIGN (the preview answers
   "this program from the machine's CURRENT pose"), now with a settle
   boundary instead of a chase.
2. **"Tool not normal to the toolpath plane."** The loaded program was
   parity_linear.ngc (never orients the head) with the head jogged to
   B 110.3°/C 292.3° — the preview honestly drew the path where THAT
   tilted head would trace it. TWP-demo normality itself was verified
   numerically: tool axis vs drawn square plane 0.013°.
3. **Silent kins-mode traversal.** The TWP demo parks in TOOL kins
   (upstream ships `;g69` commented out; M2 restores G54, not the kins
   type); the corpus program's leading g69 later restored identity.
   Nothing surfaces the switchkins type or TWP state — the twp-helper's
   twp-is-defined/active pins are not even sampled — and the jog path
   never consults the kins type (a world Z jog under TOOL kins moves
   along the tilted tool axis: coincidentally the Heidenhain 3D-ROT
   semantics, completely unlabeled).

Industry grounding for the follow-up design (feat/twp): Fanuc G68.2
(define, no motion) → G53.1/.6 (orient) → G69 (cancel); Heidenhain
PLANE SPATIAL + 3D-ROT where MANUAL-mode jogging in the tilted frame is
an explicit operator setting and the plane is by definition ⊥ the tool
axis; Siemens CYCLE800 + WCS/MCS jog toggle. The jog frame is always an
EXPLICIT operator choice, prominently indicated — never inferred.

**TWP branch split (operator decision: "all of it on a separate
branch"; depth: configs+product, kins math stays).** `git revert` was
not viable — only 9 of 74 commits since f046fbe are pure-TWP; the
load-bearing ones carry infra trivkins/trt now depend on (kinsForSegment
routing, raw-kinstype wire, bulge/CA certification, the parity/golden
gates). Separation by FILE instead (d629882): the twp/ remap fork, the
machine-xyzacb-trsrn model+generator+gate, the TWP sim config
(ini/var/core_sim_6.hal), corpus entry, goldens, and
test_kins_oracle_parity.py moved to **feat/twp** (restore commit
9519a55, byte-identical to pre-split 5128d3c). The oracle-pinned trsrn
twins + tests stay on development as dormant shared infra. TOPOLOGY:
feat/twp branches AFTER the excision and re-adds the files as its own
commit, so the deletion is in the merge base and future
`git merge development` never re-deletes the TWP product. TWP sim
sessions now run from the `~/twp-checkout` worktree (installed
lcnc_suite_sim_twp.ini re-pointed; .bak-presplit kept). Verified on
development post-split: build + vitest (457) + pytest green, trunnion
sim boots and serves.

## 2026-08-25 — P3 operator surface shipped on feat/twp + live validation; the gate's SECOND real catch

P3 of the step-back plan, all on feat/twp (155ebb0, e08818b, e26da23,
a76858b), live-validated on the worktree-hosted TWP sim:

- **Fifth freshness input LIVE**: parse ctx now carries the live
  switchkins type + plane frame; the worker seeds a synthetic seq -1
  marker event (one resolution path — kins_type_flags/kins_frame_indices
  apply it, the program's own first marker overrides it) and echoes
  `__KINSSEED__`; the idle drift edge reparses on type/frame drift.
  Both edges observed live this session: `gcode.reparse_rotary_drift`
  (rotary:BC after the demo parked the head) and
  `gcode.reparse_kins_drift` (kins:type, seed 2 → live 0 after the
  corpus program's g69). Follow-up fix in the same session: the k=0
  start-labeling correction in insert_flip_relabels converts FROM the
  live labeling (start_type/start_frame), not a hardcoded type 0 —
  a parked-in-TOOL parse's canon start is ALREADY expressed in the live
  labeling (pinned by two new joint-invariance tests).
- **Kins-mode chip** (SetupStrip, by the WCS selector): MACHINE / TCP /
  TWP·TOOL, warn-tinted for TOOL kins — the M2-parks-in-TWP trap is now
  visible. Hidden entirely on non-switchable machines (kins_type null).
- **Explicit jog-frame selector** (JogStrip): Machine/Plane, shown only
  when a TWP plane is defined — the Heidenhain 3D-ROT / Siemens WCS-MCS
  convention (jog frame = explicit, indicated operator choice). Switch
  runs M428/M430 via MDI under the ready gate (stationary relabel).
- **TWP plane visualization** (ThreeViewer): translucent square + grid +
  origin triad posed from the twp-helper comp's plane pins (new status
  fields twp_defined / twp_active / twp_plane, machine frame,
  all-or-nothing); info-blue active, warn-amber defined-but-inactive;
  'Work Plane' layer toggle; signature-gated updates.

**Gate re-run (fresh-boot state)**: twp run2 PASS 0.000/0.031 (through
BOTH live drift edges), parity_linear PASS 0.007/0.031 — but twp run1
**FAIL at exactly 22.000 in every metric**: THE GATE'S SECOND REAL
CATCH. Truth-context tool offset was [0,0,0] (fresh boot) while the
demo applies its own `g43 h3` (TLO 22) before any motion; the sim's
joint transform uses ONE wcs.tool for the whole track (W3 P0), so every
post-G43 joint is off by exactly the TLO in Z. Two days ago the same
run "passed" only because the session start state already carried
TLO 22. Class: **in-program TLO change vs the single-TLO sim transform**
— the SIXTH run-time state item. Operator impact is bounded: the tip-
on-path display stays consistent (jointsForSample and applyState phase 3
use the same live wcs.tool); the JOINT pose (head height) is off by the
TLO delta only between a fresh load and the post-run TLO-drift reparse.
Designed fix (ledger, own wave — this is the W3 P0 multi-consumer
class): per-segment TLO events on the wire (schema 8, emitted only when
TLO changes mid-program) + an audit of every TLO consumer (scrub
jointsForSample, entry move, partFrame emit, collision tool shift,
applyState phase-3 override completeness). Not patched ad hoc here —
a wrong partial fix in this class is exactly how the 12.58 mm TLO bug
hid before.

## 2026-08-28 — TWP goes table-aware (stages 1+2), and a new find

**The operator's discovery.** Working the TWP sim by hand, the operator hit
the same defect from three angles: a plane-frame Z jog running off the face
normal, the traced square sitting at an angle to the plane overlay, and —
the telling one — **re-running `g53.3` fixing nothing**. Root cause: on
xyzacb-trsrn the A rotary is a WORK-side table, but `g68.2` stores the plane
as static world numbers with no record of the table pose. Rotate A and the
face turns out from under its own definition; `g53.x` then dutifully
re-orients to where the face *used to be*. Their instinct ("the program
should be attached to the workpiece — jogging must not change where it
cuts") is not naivety: it is exactly what Heidenhain 3D-ROT, Fanuc
table-type G68.2, and Haas DWO engineer into existence. Our stack simply
lacked the ingredient.

**Stage 1 (d53fd6e) — surface it.** The remap records the machine-frame A
its plane state assumes (`twp_def_a`/`twp_pose_a`, sentinel when undefined,
cleared in both reset paths) on a new `twp-helper-comp.twp-pose-a` pin;
the gateway samples it under the existing trsrn gate and ships it RAW —
sentinel included, so "no plane" and "not sampled" stay distinguishable —
and one pure predicate (`twpPose.ts`) drives both surfaces: kins chip goes
danger-tinted with a re-orient hint, plane overlay paints danger. Display
only, no new gating: `G53.x` IS the remedy, so gating it behind the warning
would be backwards. Machine-frame A = `AA_current` + active work/G92 A
offsets (numbered-param fallback); definition now refuses loudly on a
nonzero rotary offset — the machine frame is where the table pivot lives.

**Stage 2 (6005dd8) — fix it.** `g53x_core` rotates the requested plane
frame, and the origin about the table's axis LINE, by the table's move
since definition. Deliberately narrow: `twp_matrix` is never modified (it
stays the definition-frame record G68.4 composes onto and the helper
publishes for the table-riding overlay), and everything downstream of the
solve — kins pins, `WEBUI_TWPFRAME`, both twins, the wire, the preview —
carries the composed values through the EXISTING three-value frame. No
kins/comp/oracle/wire change was needed at all. Below 1e-4 deg the
composition is skipped, so A-static programs emit byte-identical G59.

**The sign was falsified, not trusted.** Derived `Rx(-dA)` from the comp's
own TCP forward, then live-proved it: `twp_a_tilt.ngc` moves the table 20°
between `g68.2` and `g53.3`; `twp_parity` invariants (tool tip in the
WORKPIECE frame, from sampled joints) report **normal_err 0.000°**.
Adversarially confirmed in the same session by stubbing the composition
off: the identical program then reports **19.31°** — the stale-plane defect
itself, reproduced on demand. A flipped sign would have read ~40°.
Full gate GREEN, 5 runs: twp_simple_example 0.001/0.045 + 0.007/0.033,
twp_a_tilt 0.007/0.033 + 0.004/0.040, parity_linear 0.007/0.028 (tol 0.5).

**NEW FIND — motion after `g69` (OPEN, pre-existing, not this change).**
The first draft of `twp_a_tilt` ended `g69 / g0 a0 / M2` and failed the gate
hard (sim→truth 415). Isolation probe with the table move REMOVED — so the
composition never engages — still fails at **sim→truth 897 with truth→sim
0.001**: the sim covers the real path perfectly but *invents* a ~900 mm
excursion on the post-`g69` move. Identical with the composition stubbed,
so it is not ours. No shipped program had ever exercised it:
`twp_simple_example` ships its final `g69` commented out (the parked-in-TOOL
trap) and `parity_linear`'s `g69` is line 1 with no motion before it.
Operator impact: the preview would MISLEAD about any move following a plane
cancel. Reproducer committed as `scripts/parity_corpus/twp_g69_tail.ngc` +
`_open_g69_tail.json` (deliberately NOT in the acceptance corpus — a
permanently-red gate stops being a signal). The acceptance program was
trimmed to gate what it exists to gate.

**g69-tail defect — first root cause was WRONG; corrected 2026-08-29.**
The 2026-08-28 entry blamed a MIXED LABELING (kins type advancing across
the g69 boundary while the WCS epoch did not). **That attribution is
false and is retracted here.** Both resolvers use the same rule and
AGREE: verified against the failing payload — `wcs_frames` events at seq
0/2/16, rapid seqs [...,16,17,18], and both the Python (`kins_frame_indices`)
and client (`eventIdxFor`) resolutions put seq 17/18 in epoch 2, the G54
restore. The epoch round-trip is also numerically inert: Python ships
`canon_end - basis[E]`, the client re-adds `basis[E]`, so any epoch both
sides agree on cancels exactly. The arithmetic in that entry
(`G59_origin + program(0,0,120) + TLO 22` = the sim point, residual
0.0000) was CORRECT but was only re-deriving the PRE-flip canon endpoint;
it was evidence of where the number came from, not of an epoch error.
Recorded as a retraction rather than an edit: a plausible identity that
reconciles to zero is exactly the kind of finding that feels conclusive
and is not, and the failure mode is worth keeping visible.

**The real cause.** `insert_flip_relabels` patched a flip's post-segment
START (`lst_n[i_n][1]`) and never its END, while the offline interpreter
is never resynced at a flip. The trailing `g0 a0` commands only A, and A
was already 0, so the raw tuple was `start == end` — a zero-length hold.
Relabeling only its start MANUFACTURED 897 mm of travel. The function's
own k=0 branch already guarded this exact hazard ("relabeling it would
turn a zero-length vertex into a phantom segment"); the k-loop did not.
Reconciles both ways: seq 17's end + TLO = the truth joints; seq 18's end
+ TLO = the sim's phantom point.

**Doctrine (supersedes "two independent lookups" for this class):** a
vertex's coordinates and its labeling must come from the SAME AUTHORITY —
consistent resolution is necessary but not sufficient, the NUMBER has to
have been computed under the labeling the vertex carries. **Relabel
invariant: a frame relabel may neither create nor destroy motion.** An
axis whose RAW segment delta is zero has a zero delta afterwards.

**Fixed (7b40dc7, 726145c).** The k=0 correction and the k-loop became one
forward walk carrying a per-axis correction, retired when an axis is
re-commanded, compared against a FIXED anchor (never a running position,
so a later re-command to the same number cannot resurrect it) and
evaluated at both ends against that anchor — which makes the invariant
hold by construction. The inherent residual (canon-endpoint replay cannot
tell "held" from "commanded to exactly the stale value") is REPORTED as
`kins_carry_spans` rather than assumed away. Live: reproducer 897.050 ->
PASS 0.000/0.028; full corpus GREEN 4 programs / 7 runs, worst 0.042 vs
tol 0.5; and the three pre-existing programs' feed/rapid/seq/line arrays
BYTE-IDENTICAL to their baselines — the "carry retires on the first
commanded move" claim measured, not asserted. Falsified adversarially:
with the carry stubbed off, four tests go red including the zero-length
case and the invariant property. The reproducer is now an acceptance
program (`twp_g69_tail.ngc`, runs 2); `_open_g69_tail.json` is deleted.

**Same wave — the one hole by which the two epoch resolutions COULD
diverge, closed.** `wcs_event_rewritten` compares VALUES, so a `G10 L2`
writing the numbers the var row already holds reads as operator-owned —
which is what every corpus program does on each run after the first. The
client then re-adds the LIVE G54 row, so a touch-off between parse and
display would move the preview somewhere the machine never goes.
`wcs_rewrite_targets` scans the source text (comments stripped; `P0` =
active = every epoch, because cannot-tell must degrade to the snapshot)
and unions in.

**Off-machine gates added.** `previewDecode.test.ts` pins the resolution
contract (strict `<`, ties-last, honest fill) so "the resolvers agree"
is a standing assertion instead of a session finding.
`viewer/simReplay.corpus.test.ts` replays every committed corpus payload
against its recorded truth through the real client chain — `sim_parity
compare` in CI, no machine. Its SCOPE is stated in the file and is
narrower than it looks: the payload is an input, so it does not protect
the parse-side fix; it pins the client chain, and catches a bad payload
whenever artifacts are regenerated. Its metric is point-to-SEGMENT, a
twin of `sim_parity.path_deviation` — a first cut using nearest-sample
read ~2.0 where the live gate reads 0.04, i.e. it measured the sampling
grid rather than the paths.

**Also observed (not acted on):** `preview_goldens/twp/simple_example.json`
drifts on a fresh boot (`swept_axes [] → [B,C]`, `wcs_epochs.rewritten
0 → 1`). Identical with the composition stubbed ⇒ environmental: the golden
is START-POSE sensitive (B/C do not sweep if the machine is already parked
at the oriented pose, and a `g10 l2 p0` that writes unchanged values is not
a rewrite). NOT regenerated — that would bake one session's pose in.
Fixing this means making the golden pose-independent, or generating from a
declared start state.

**Two corrections found by operating it afterwards (same session).**
(1) The stage-1 chip first told the operator to "re-run G53.x to re-orient".
**That advice cannot work**: `g53x_core`'s `twp_is_active` guard REFUSES
G53.x while TWP is active — it aborts and resets the plane (live-observed:
kins dropped to 0, `twp-is-defined` went FALSE, pose pin went to the
sentinel). Correct recovery, now in the tooltip, is to RE-RUN THE PROGRAM,
which re-defines and re-orients at the current table pose — precisely what
stage 2 makes correct, and what corpus run 2 already proves (it starts from
the tilted parked pose and passes). Design note for stage 3: an idle-gated
"re-orient" cannot be a bare G53.x; it would have to cancel and re-apply
from the stored `twp_matrix`.
(2) The first `twp_a_tilt` fixture carried a TWO-LINE G-code comment. RS274
comments are single-line, so the gateway preview parse reported
`Unclosed comment found` and returned a PARTIAL payload; the gate passed
only because the truncation fell after all motion — luck, not correctness.
Fixed, all corpus fixtures audited for paren balance, and both gates re-run
clean. Re-measuring the g69-tail defect with the corrected fixture returns
the IDENTICAL sim→truth 897.050, so that finding was never an artifact of
the malformed comment.

**Stage 3 (live 3D-ROT-style tracking) — deferred, blocked by two facts.**
G59 offsets are writable only by the interpreter (`G10 L2`), not from HAL;
and the kins comp reads its frame pins EVERY servo cycle with no
interpolation, so a frame change while TOOL kins is active steps the joints
(remap.py's own warning). Stage 2's "re-orient and it is right", plus the
stage-1 indicator telling the operator WHEN to re-orient, covers the
workflow; stage 3 only additionally fixes manual jogging while parked in a
stale plane. Deferred candidate: an idle-gated one-click re-orient, pending
a live probe of the `G68.2`-via-MDI `INTERP_EXECUTE_FINISH` stall class.

> **RETRACTED 2026-08-29 (both halves), by live MDI probe.** The two facts
> above are true; neither is a blocker, because I applied them to the wrong
> thing. "G59 is interpreter-only" forbids SERVO-RATE tracking — an idle
> re-orient goes out as MDI, which *is* the interpreter, on the same channel
> `set_wcs` and the jog-frame selector already use. "Frame pins step the
> joints" is true of naive pin-writing; the safe ordering (identity → write
> pins inert → move rotaries → enter TOOL) already ships and runs on every
> `G53.x`.
>
> **The `G68.2`-via-MDI stall does not exist.** There is no probe behind it.
> The only prior mention is the line above — I wrote that a probe was owed,
> then later cited my own note as a finding. Probed 2026-08-29 on the live
> sim: `g69`, `g68.2 x50 y50 z-50 q121 i30 j15` and `G53.1` each complete
> from MDI, the last one moving B −21.97 → −43.95 and C −206.59 → −53.18 and
> ending in `kins=2 active=TRUE`. The likely original was the session where
> the machine was silently OFF and every MDI was rejected.
>
> What stage 3 actually needed was one word on `M530`. See "TWP re-orient"
> below.

**PARKED (2026-08-28, operator-found) — the plane overlay is not sim-aware.**
`ThreeViewer._twpRefresh` reads ONLY live status (`twp_plane`,
`twp_defined`, `kins_type`, pose staleness). During a real run that is
correct — the HAL pins genuinely change, so the overlay clears at `g69` and
returns at `g68.2`. During SIMULATION nothing executes, so the overlay
freezes on the machine's current plane while every other viewer surface
(tool marker, toolpath highlight, suspended backplot) shows the PROGRAM.
Worse, it is half sim-aware by accident: the group hangs off the A table,
so its POSITION follows the scrubbed table while its EXISTENCE and TINT
come from the live machine. The stale-red tint is the most misleading part
— staleness is a claim about the live setup, meaningless against a program
that defines its own plane at its own pose.
Fix direction: draw the PROGRAM's plane from the payload's `kins_frames`,
appearing/disappearing along the timeline as the scrub passes its
`g68.2`/`g69` — the same missing piece as "why is there no plane when I
merely LOAD a TWP program?". Fall back to hiding the overlay whenever the
payload carries no plane data, so it never shows live state while the model
shows the program. Parked next to the g69-tail fix (both are offline-chain
work).

## 2026-08-29 — the TWP plane becomes a property of the workpiece

**What the operator was actually asking for.** "The program should be
attached to the workpiece — jogging must not change where it cuts." That
instinct is not naivety: it is what Fanuc's table-type G68.2, Heidenhain's
3D-ROT and Haas's DWO all engineer into existence. Our stack stored the
plane as static WORLD numbers, so the workpiece could rotate out from under
its own definition.

**Rejected first: making mode-2 kinematics table-aware.** It was the obvious
answer and it is wrong. Mode 2 IS the tool frame by design, and motion
applies TLO BEFORE it (`Dt` is deliberately unused in case 2, test-pinned in
both twins). So the change would take effect only when the tool is NOT
normal to the plane — exactly when it breaks tool-length compensation. When
the tool IS normal, plane-Z and tool-Z coincide and it buys nothing. Cost
was severe too: the fixture generator compiles the ORACLE comp, and A=0
appears in ZERO of the 120 mode-2 fixture cases, so none would have stayed
upstream-pinned; and `jointBulge` returns exactly zero for mode 2 under an
`exact: true` pin, which a non-zero bound would replace with new tightness
obligations and a `coarsened` risk on the collision sweep.

**Done instead: change the plane's STORAGE FRAME (5cff267, 5f8fbf5).**
`twp_matrix` is expressed in the TABLE frame — where a table-fixed feature
has constant coordinates, datum'd to coincide with machine coords at A=0.
Verified analytically before writing any code: the kins axis line (machine
y=-1000, z=-2000) is INVARIANT under the viewer's work-chain rotation at
A = 0/20/45/90, and the group applies Rx(-A) about it — the exact inverse of
the orient-time mapping. So the same rotation appears twice, once forward
and once backward, and the EXISTING viewer attach becomes correct at every
table angle with no geometry change. (World-frame pins drawn in that
rotating group double-counted A — wrong by the table angle, cancelling only
at A=0. Upstream's own vismach comment shows the same latent error.)

`twp_def_a` is DELETED: there is no definition pose to remember, because
G53.x maps the stored plane through the LIVE table angle every time. G68.2's
words are read as workpiece intent (no math change — which makes the
behaviour change at A≠0 invisible to review); G68.3 DOES convert, since it
measures the live spindle. Below 1e-4 deg the mapping is skipped, so every
shipped A=0 program emits byte-identical G59 rows.

**Staleness survives, sharpened.** The plane can no longer go stale — it
rides the workpiece. The HEAD SOLVE can: G53.x computes the spindle angles
once, and no coordinate relabelling can swing the head. So the chip now
reads "tool orientation stale", `twp_pose_a` means "the A the head was
oriented at" (set only by G53.x, cleared to the sentinel by G68.2/.3/.4 —
an increment invalidates the previous solve), and the red moves off the
plane onto the +Z arrow, which is the tool-normal claim. Painting the plane
red asserted the plane was wrong when it was not.

**The overlay stops lying during simulation.** It read only live status, so
while scrubbing it froze on the machine's plane while everything else showed
the program — and was half sim-aware by accident, its position riding the
scrubbed table while its existence and tint came from the machine. It now
draws the PROGRAM's plane (`viewer/twpPlaneFrame.ts`, derived from the frame
triple + G59 epoch already on the wire — no new marker) and HIDES when the
program has established none, never falling through to live state.

**Two derivation traps, both found by measuring rather than reasoning.**
(1) Mode 2's inverse returns SLIDE positions, not the tool tip — the head
geometry sits between them. While TWP is active the head sits AT its frame
(B = secondary, C = primary), and seeding zeros lands ~125 mm out.
(2) A TLO error does NOT stay in Z: adding the tool offset to the origin
displaces the plane by exactly 22 mm, but as a ROTATION of (0,0,22) through
the plane frame. The test asserts the LENGTH — asserting a Z shift would be
wrong for the same frame reason that makes the bug subtle.

**Acceptance.** `scripts/parity_corpus/twp_a_define_tilted.ngc` defines the
plane at A20 — the case this wave exists for, and the only thing that can
catch a regression, since g68.2's P-branches change meaning with zero code
change. Live: `normal_err_deg 0.000`, planar, a true 100 mm square; with the
mapping stubbed off, **19.31 deg**. Full gate GREEN, 5 programs / 9 runs,
worst 0.038 vs tol 0.5.

**STANDING PRECONDITION, undetectable and therefore stated.** G54 is read as
a TABLE-frame point, so **touch off with A at 0**. LinuxCNC records no
touch-off pose, so nothing can check this — it is a documented precondition,
not a guard. Also recorded in remap.py beside the G54-only check.

## TWP re-orient — stage 3, at the size it actually was (2026-08-29)

The operator's story: *"the table moved — does the machine know, and can I
get back to a good state in one action?"* The plane rides the workpiece and
never goes stale; the HEAD SOLVE does. Orient at A=0, jog to A=35, and the
tool points 35° off the face with no recovery short of re-running the whole
program.

**One word on `M530`.** `g53x_core` already contains every piece — the
table→machine map at the live A, the reachability solve, the pin writes, the
G59 rows, the rotary move, the staleness stamp. `Q1` marks the call a
RE-ORIENT, which changes exactly one thing: "TWP already active" is the
normal entry state instead of an error. `twp_reorient.ngc` wraps it the way
`g531remap.ngc` wraps a first orient; the UI sends `o<twp_reorient> call` on
the same MDI channel M428/M430 already use, `probe`-tier because this MOVES
the rotaries.

**Why not `M68 E2 Q1` then `G53.x`** — the sequence the live probe used, and
the one the plan proposed. `twp-status` is an INPUT pin that
`twp-helper-comp` polls to derive `twp-is-active`, so the demote reaches the
guard about a millisecond late. Typing two MDI lines seconds apart always
wins that race; a subroutine running them back to back is a coin flip. An
interpreter word has no race to lose.

**The guard no longer destroys the plane.** Upstream's "TWP already active"
branch calls `reset_twp_params`, which wipes `twp_matrix` to identity and
`saved_work_offset` to zeros. So a stray `G53.x` — a re-run orient block, a
fat-fingered MDI line — silently took down a perfectly good plane, on the
path whose entire job is to refuse. Refusing is right; the reset is not. The
abort still stops the program. Fork divergence, deliberate.

`P` defaults to 0 (shortest move from the current joints). A re-orient wants
the small correction, not the program's original branch.

### Three gate defects found on the way, each hiding the next

**The TWP INI's paths dangled, and the gate called it drift.** The
2026-08-24 split moved the TWP product to `feat/twp` (worktree
`~/twp-checkout`), but `lcnc_suite_sim_twp.ini` still pointed at
`~/lcnc-suite/examples/sim_config/twp/`, which does not exist on
development. `[PYTHON]TOPLEVEL` failed to load → no remap table → `g68.2`
came back "Bad character 'g' used" → empty payload. `preview_gate` compared
that empty payload field by field and reported **eleven drifted fields** on
`simple_example.ngc`. Every number in that report was a symptom; none named
the cause, which was one line of stderr nobody had read. Paths are now
relative to the INI's own directory, which is the only thing true in both
trees — and `run_preview` sets `cwd` to the config dir, which is how
LinuxCNC actually runs (verified: the live gateway's cwd is
`~/linuxcnc/configs/lcnc_suite_sim`, and the INI's own `USER_M_PATH = ./`
has always depended on it). The gate now REFUSES a payload carrying
`parse_error` instead of diffing it — same refusal `sim_parity.py` makes.

**`square.json` was a golden recorded over a parse failure.** `square.ngc`
is a subroutine DEFINITION with no `M2`, so it can never parse as a
standalone program. Its golden was all zeros, and it matched the same
failure forever: green, certifying nothing — the g69-tail lesson exactly.
Deleted; it is covered where it belongs, as the sub `simple_example.ngc`
calls. `generate` now refuses to write a golden from a failed parse, so the
class cannot recur.

**Preview goldens were a record of where the table was parked.** The preview
seeds its rotary pose from `stat.actual_position` — correct for the gateway,
fatal for a golden. `simple_example`'s golden held `swept_axes: []` because
the machine happened to sit at the plane's solved B/C when it was generated,
making the orient move zero-length. `preview_gate` now pins the pose
(`GOLDEN_ROTARY_POSE`, the A=0 datum) via a new `rotary_pose` ctx field,
substituted at the shared INPUT so the seeded pose and the recorded seed
cannot disagree. Only the gates set it; the gateway never does. Proof: the
regenerated golden checks CLEAN with the live machine parked at A=35.

The honest reading of the regenerated diff — `swept_axes [] → ['B','C']`,
`wcs_epochs.rewritten 0 → 2` — is that both new values are RIGHT and the
golden was wrong: this program does sweep B and C, and the source scan does
correctly mark both epochs.

### Live acceptance — re-orient, 2026-08-29

Sim, homed, armed. `scripts/twp_reorient_check.py`, 15 checks, all green.

| step | measured |
|---|---|
| tool normal to plane at A=0 | 0.0000147° |
| after jogging the table to A=35 | 33.7709° off-normal (the defect) |
| after Re-orient | **0.0000086° = 0.031 arc-seconds** |
| stored plane across the re-orient | unchanged |
| stored plane across a bare `G53.1` refusal | **unchanged** (was wiped) |
| staleness stamp | 0 → 35, self-cleared |
| joint step on X/Y/Z/A across the kins switch | none |
| wall time | 2.7 s |

`B −40.85550 → −19.31025`, `C 130.24550 → 203.59150`.

**The first version of that check reported two failures that were mine, not
the feature's.** It compared the `twp-z*` pins directly against a
machine-frame tool axis — but those pins are TABLE-relative (that is the
storage that makes the plane ride the workpiece), so they stay constant as
the table turns. The comparison is valid only at A=0. It therefore read
0.0000° where the tool was physically 33.77° off, and 33.77° where it was
normal: the feature looked broken and was not. The fix takes the mapping
from the code under test (`compose_table_a`: `th = -radians(d_a)`, rotate
about X) rather than fitting a sign, and it independently reproduces the
machine-frame normal `[0.258819, 0.084186, 0.962250]` measured in the
separate MDI probe.

**And the off-normal angle is not the table move.** I asserted ≈35° for a
35° table move; it is 33.77°. The normal rides a CONE about the A axis at
φ=75°, so `cos ψ = cos²φ + sin²φ·cos θ`. The check now asserts that
prediction to 0.01°, which tests the geometry instead of tolerating a gap I
could not explain.

### Operational: `scripts/lcnc-stop.sh`

A stale session is invisible in the failure it causes. `restart.sh` only
knows the standalone dev mode (kill whatever holds :8000/:5173), so run
against a LinuxCNC-as-DISPLAY session it decapitates the launcher and
leaves `linuxcnc` and the realtime side half-standing. The next start then
cannot claim HAL and, on its way out, its teardown unloads the realtime
threads out from under the OLD instance — so the surviving gateway reports
`27 pin(s) still missing` and the whole thing reads as a config fault.
Observed live today, caused by a session this assistant had launched
detached with `nohup` and never reaped.

The script matches processes POSITIONALLY on argv, never by substring over
the command line — a `pgrep -f` first cut matched its OWN invoking shell
(which quoted the patterns), walked that shell's children, and announced
"stopping 20 process(es)" on an already-clean system. A real launcher has
its path at `argv[1]`; a shell quoting that path has `-c` there. It also
refuses to touch itself or its ancestors, dedupes overlapping subtrees,
kills children before parents (an orphaned child keeps holding :8000), and
verifies afterwards, naming survivors rather than reporting a silent
partial stop. `--dry-run` lists the tree without touching it.

## W1 — touch-off provenance: the precondition became a fact (2026-08-29)

**Retires the STANDING PRECONDITION recorded above.** "Touch off with A at
0" was stated in remap.py, the TWP README and this file, and checkable in
none of them, because LinuxCNC records nothing about the machine state an
offset was established in. It now does.

**Storage.** LinuxCNC's fixture table is 20 parameters wide but the
interpreter defines only the first ten (G54 X..R = 5221..5230, then G55_X
at 5241). The var file's own gaps — 5230→5241, 5250→5261, … — are exactly
that stride. So every fixture has ten free slots at `5231 + (i-1)*20` that
persist through the var file. Six are used: stamped flag, kins type,
machine-frame A, and the offset X/Y/Z as written.

**Two design points, both learned by getting them wrong first.**

*Presence is a FLAG, not a sentinel in the data.* The first cut wrote
`-1e9` in the kins slot to mean "never recorded". A var-file round-trip
brought it back as `0.000000` — a perfectly valid kins type. A
never-stamped offset would have read as "touched off in identity kins at
A=0", confidently and wrongly. A flag whose absent value is the 0 a fresh
var file is already full of cannot fail that way. It is written LAST, so an
interrupted stamp reads as absent rather than half-true.

*The stamp carries the offset it describes.* Only the gateway's own writes
are stamped; a program's `G10 L2`, another GUI or a typed MDI line moves
the offset out from under the record. A stale record is worse than none
because it reads as authoritative — so it is believed only while the
recorded X/Y/Z still match the live fixture, and `absent` / `valid` /
`stale` are three distinct answers callers must not collapse.

The pose is read from the JOINT, not `actual_position`: joints are the
physical invariant, kinematics are labelings. Unknown kins on a switchable
machine records NOTHING rather than a plausible 0.

**Live acceptance** (`scripts/twp_touchoff_check.py`, all green). Physical,
not algebraic: touch off ONE feature at two table angles and require the
same stored result. The second offset comes from the rigid-body rotation
`machine(A) = Rx(-A)·(table - pivot) + pivot`, written out independently
rather than by calling the transform under test.

| | |
|---|---|
| same feature at A=0 | stored (100, 50, −200) |
| …and at A=20 (machine 100, 602.3135, −667.6744) | stored (100, 50, −200) |
| separation | **0.000000 mm** |
| error removed | 723.719 mm |
| orient at the tilted pose, tool vs face | 0.0000166° |

Fallback is the old rule, deliberately: no record — or a record that no
longer matches — assumes A=0, which is exactly what every pre-existing var
file means.

**Three harness defects, all mine, none the feature's.** Worth recording
because the pattern repeated: each one made working code look broken.
(1) A run executed end to end against an E-STOPPED, unhomed machine — every
MDI silently rejected, plane pins holding a previous session's values —
and reported three failures OF THE FEATURE. (2) `twp-*-world` is not a
readback of the remap's stored offset: `twp-helper-comp` publishes the LIVE
`g5x_offset` while `twp-is-defined` is false and switches to the remap's
value only once it is, behind a 20 Hz display throttle; reading too early
returns the raw fixture offset, which is identical to the stored value at
A=0 and exactly the wrong answer at A=20. (3) Earlier, in the re-orient
check, table-frame pins were compared against a machine-frame tool axis.
All three now carry the reason in the file.

**NOT DONE, and not started:** refusing a plain XYZ program when the table
has moved since touch-off, and reporting a touch-off-mode vs run-mode
mismatch. The record those need now exists; the surfacing does not.

## 2026-08-29 — review fix wave: the span reviewed, and what it turned up

**What was reviewed.** The 08-25..08-29 continuation (table-relative
plane, M530 Q1 re-orient, W1 touch-off provenance, the g69-tail carry,
gate hardening) — four review agents over the remap fork, the gateway
provenance layer, the viewer/UI and the scripts, with the critical
finding re-derived by hand before anything was changed. The core
architecture held; the defects were on the sibling paths the
acceptance choreography never walked. Everything below landed on
feat/twp the same day and was live-verified on the sim.

**CRITICAL — G68.3 stored a VECTOR through the point transform.** g683
converted twp_matrix column 3 with `to_table_frame`, which rotates
about the table axis LINE (subtract pivot, rotate, add back). Column 3
is the work-offset→origin VECTOR (g53x_core sums it with the offset), and
for a vector the pivot must cancel: the stored origin picked up
(I−Rx(A))·pivot — **776.6 mm at A=20** with this pivot — behind a plane
whose normal was right, so every angle-based check read 0. Nothing
covered it: both tilted corpus programs use G68.2, whose words are
workpiece intent and never convert. Fix: `to_table_frame_vector`
(rotation-only) for all three columns; tests pin the defining property
(vector transform == difference of two point transforms, for ANY pivot)
and the bug's magnitude. Live (`twp_g683_check.py`): stored vector ==
Rx(20)·words to **0.0000 mm**; the point path would have been 776.6 off.

**The gate could not have seen it — and now can.** Truth and sim share
the remap, so joint parity certifies a plane that is wrong in the same
way twice, and every frame-independent invariant is blind to a pure
translation. First cut: gate the traced square's CENTROID from the text.
It read a constant 26 mm on every tilted program, the accepted G68.2
ones included — 22 along the normal (mode-1 twin without the TLO) plus a
~14 mm head-geometry term the mode-1 and mode-2 reference points differ
by. The plane was right; the oracle was measuring the head. The clean
oracle is the **G59 row the remap actually wrote** (the TOOL samples'
own per-sample g5x — the header's wcs_table is a capture-START snapshot
and holds the previous program's G59 on run 1) rotated back to the
machine frame through the mode-2 frame R (Jacobian of the mode-2 twin
at the payload's frame triple; exact, the map is affine) against
`plane_origin_expectation` from the text. **origin_err 0.0000 mm on all
ten plane runs**; the vector bug reads 776.58 against it. The sim-parity
gate now runs `truth_plane_invariants` per run; `[----]` for programs
with no plane (a vacuous pass is not a pass).

**MAJOR — error paths destroyed the plane.** A bad P word or an
unreachable orientation called reset_twp_params while twp-status stayed
defined/active → the next G53.x silently oriented against an identity
matrix; on the Q1 path kins was already identity under an ACTIVE status
and a retry "succeeded" against zeros. Now no error exit resets; the
active-refusal branch demotes status to DEFINED (the wrapper already
dropped kins) — `M68 E2 Q1` before CANON_ERROR works on the error path,
live-verified with the pins; twp_reorient.ngc demotes status beside its
kins demote so any failure in the window leaves {identity, DEFINED,
plane intact}. The head-pose stamp moved to AFTER the queued moves
complete (post-yield): an aborted orient publishes no stamp. Live
probes 16/16: unreachable, bad P, aborted mid-move — plane preserved,
status honest, sentinel kept. calc_shortest_distance extracted to
twp_transform with upstream's else-binding fixed (mode-1 results were
clobbered; mode-2's zero-move −360 is pinned as upstream behavior).

**MAJOR — provenance had three holes.** (1) LinuxCNC persists only var
rows present at load; sim.var/sim_tcp.var never had the 523x rows and
neither does any pre-feature install, so a stamp evaporated at exit and
the next G68.2 read "assumed A=0" for an offset the operator was told was
recorded at 20 — the one place the fallback was NOT fail-safe. Templates
seeded; `_ensure_prov_var_rows` (connect + lifespan) appends missing rows
as zeros via the atomic var writer, verifies, and traces rows_ok /
rows_seeded / seed_failed; a failed seed makes every later stamp trace
`provenance_not_persistent`. **Crux experiment settled the design**: on
the 5-axis config (installed sim.var had NO rows) the gateway seeded 54,
a set_wcs at A=15 stamped, a graceful exit wrote the file — rows present
WITH the in-memory values (5231=1, 5233=15, xyz=11/22/−33), every other
row byte-identical. (2) A partial write (the everyday Z-only touch-off)
re-stamped the whole triple at the current pose: X/Y probed at A=0 then
Z at A=20 read "all at A=20" under a VALID stamp. `wcs_stamp_decision`
clears the stamp for a partial write whose prior valid stamp sits at a
different pose/kins (or with no prior stamp away from the datum) — the
one state whose downstream meaning is true — traced and surfaced as
`provenance.cleared_mixed_angle` in the reply; live: full → stamped,
Z-only same pose → stamped, Z-only at A=20 → cleared, full at 20 →
stamped. (3) The remap never read the kins slot it was given "so the
record is falsifiable": TOOL/TCP touch-offs were consumed as
machine-frame numbers. twp_prov.py is the fork twin (pinned by a real
import in test_twp_prov); to_storage_frame refuses kins 2 anywhere and
kins 1 off the A=0 datum (where TCP == identity provably).

**Also:** `wait_complete()` returns RCS_DONE=**1** on success — a
docstring said "1 failed" and the first rc check counted every
successful stamp as a failure (caught live: four stamp_failed rc=1 on
touch-offs the acceptance had just proven); the G10 rewrite scan is a
whitespace-free word scan (the phrase regex missed N10G10L2P1X5, free
word order and every dynamic P/L); the A pose reads the joint by
axis-mask popcount, not a hardcoded 3; evaluate_wcs_provenance returns
"unknown" instead of manufacturing a stale verdict from substituted
zeros.

**UI — the jog question, answered from the code.** Plane-mode Z IS the
tool axis, but only for the frame frozen into the kins pins at the last
G53.x (Aciera, forum #292228: the comp "uses the static angles
calculated by the TWP remap" — a deliberate safety choice); a bare M430
reuses whatever pins the last session left, and a table move since the
orient tilts the face away. "Rotate A and XYZ follows" cannot live in
mode 2 (no A term, by design — table-aware mode 2 breaks TLO, rightly
rejected) but **mode 1 already is it**: TCP world XYZ is the table-riding
work frame. Live: A +10° under M429 moved the XYZ joints 56.8/−165.5 mm
while world XYZ held to 0.0000. M429 had zero UI references; the
jog-frame selector now offers Machine / TCP / Plane, reflects the ACTUAL
kins type (type 1 used to display as Machine and one click dropped it to
identity), states the freshness condition on Plane and shows "(stale)"
from the twpPose predicate, and Re-orient holds to fire. Upstream's demo
GUI switches the same three modes (IDENTITY/TCP/TOOL); the terminology
maps 1:1. Forum find worth carrying: with tight soft limits a rotated
frame can make a plane-mode jog fail silently (planner is cartesian;
G59 can put axis positions outside limits) — upstream answers with
switchable limits via M-codes (millturn sim). Ledger.

**Harness fail-safety.** twp_reorient_check gained the sibling's
require_ready, MDI error checking, atexit teardown and config-read
constants (a "45 deg" comment sat on a 55 value); twp_touchoff_check
restores G54 + provenance on every exit (capture via (LOGOPEN)/(LOG) —
the gateway drains the NML error queue at 30 Hz, so (DEBUG,…) loses the
race and so does message-text refusal detection: the RCS status is the
signal); lcnc-stop rejects unknown args, sees loadusr orphans, re-checks
before SIGKILL; sim_parity refuses joint-width mismatch and isolates a
never-settling payload per run. Deliberately NOT added: a between-runs
pose reset — run n+1 from run n's parked pose is coverage.

**Corpus gate, this session (6 programs / 11 runs):** all G68.2 and
g69-tail runs PASS at ≤0.050; plane invariants PASS on every plane run
(normal ≤0.0054°, origin 0.0000). twp_g683_tilted joint parity 0.61/1.07
(tol now 1.5 with the reason in twp.json — one localized spike, p99 ≤
0.05, on the initial head-posing rapids where the parse-time rotary
seed differs from the run's actual start pose; OPEN: why the rotary
drift edge did not re-seed B/C for a freshly loaded file between
runs). twp_simple_example.run1 RED at exactly 22.000 on this fresh
session = the known sixth-input TLO catch (unchanged, on the schema-8
ledger); its committed artifacts stay the green set.

**Open / deferred:** schema-8 tlo_events + full TLO-consumer audit (also
retires the G43-retires-carry edge in insert_flip_relabels); the g683
rotary-seed spike above; switchable soft limits on M430 entry;
kins==1 tilted touch-off admission (needs a live probe of what a TCP
G10 records); preview_gate orphaned-golden sweep.

## 2026-08-30 — UI hygiene + preview-pipeline fix wave (feat/twp)

Operator testing on the TWP sim reported: a collision check that "hangs
at 0%", reparses that sometimes don't happen, the "Preview uses older
offsets" chip lighting during every TWP run, scrub-bar jitter, a HUD that
balloons on long chips, jog-strip space, a one-off false "toolpath
exceeds soft limits" in sim (twp_g69_tail), and vivid model colors. Every
fix below was grounded in `runlogs/trace.ndjson` or a corpus payload
before it was written; the questions the wave answered are at the end.

**Collision sweep stuck at 0% — root cause.** `browser.error.console
"DataCloneError: Proxy object could not be cloned"` ×8 over two days.
ScrubBar's `entryTrack` was a DEEP `ref`; at sim entry the proxied track
went to `runCollisionCheck`, which set `collisionBusy` and THEN posted
`frames: track.frames` (a Proxy) — postMessage threw synchronously with
no try/catch, the busy flag stayed pinned, the Check chip read 0% and
every later sweep early-returned on `collisionBusy` until a program
change. Fix: `shallowRef` + `markRaw` on the entry track, `toRaw` at the
worker boundary, the post in try/catch, a worker `onerror`, and ONE
unwind (`_colFail`) every failure path reaches. Tests pin that an entry
track in a `shallowRef` survives `structuredClone` and a deep `ref` does
not.

**"Does not reparse."** Not a hang — three defects: (1) `reparse_preview`
worked by clearing `last_file/last_mtime`, which a parse already in
flight REWROTE on completion, so the request evaporated after replying
ok; it is now a `reparse_pending` FLAG the poller honors once nothing is
running (`gcode.reparse_deferred` traced). (2) `refresh_running` had one
clear site and four inline set+create_task sites that were not
exception-safe (a raise between them latched the flag for the process
lifetime and silently killed every preview edge); all four go through
`BulkPipeline.schedule_refresh` (traces `gcode.refresh_scheduled` /
`refresh_schedule_failed`, done-callback reset on cancel-before-start).
(3) The rotary / kins / WCS-offset drift edges were nested under
`published_tlo is not None`, so a payload with an absent or malformed
`__TLO__` line never re-seeded its rotary pose; the gate is flat now.
Plus: the silent no-stat return traces `gcode.refresh_skipped`; the
unload branch uses `clear_preview()` (it was dead code diverged from an
inline copy); the limit chip is clickable like its siblings. Recorded,
not fixed: the connect-time "refresh-already-running" path tells that
client nothing if the in-flight parse then fails; `fire()` can drop a
Reparse on its busy latch with only a console.warn. Diagnostic rule for
the trace: `gcode.spawn_start` == `worker_done` + `parse_timeout` +
`parse_worker_failed`; a `reparse_requested` with no following
`spawn_start` is the swallowed class.

**Reparse noise is real work.** 38 reparses in one session, all idle
drift edges (rotary ×21, kins-type ×16 — each A jog, each Machine/TCP/
Plane click, each G53.x/G69). Kept (user decision): the re-seeds are
correct; the LAYOUT absorbs the flash — see scrub bar below.

**"Preview uses older offsets" during every run.** The chip compared the
parse-time ACTIVE basis with the live ACTIVE offset, so a program
switching G54→G59 (every G53.x) tripped it with nothing the operator
changed — and touch-off is idle-gated, so during a run only the program
can change offsets, and its writes are exactly the `rewritten` epochs.
`previewWcsStaleFor` (wcsEpochs.ts, pure) is per FIXTURE: stale ⇔ a
NON-rewritten epoch's live table row differs from its parse snapshot;
rewritten epochs never count; legacy payloads keep the old comparison;
eps is the gateway's 1e-3 (the client's 1e-4 let a chip outlive the
auto-reparse). The chip is not offered as an action while the interp is
busy (the reparse is idle-gated anyway).

**False "toolpath exceeds soft limits" in sim.** Corpus evidence:
`twp_g69_tail.run2` vertex 0 IS run1's parked end pose (the rotary seed
carry, `rapid_ustart[0]=1`). Unknown-start segments were limit-checked
with a fully-None start — no parked-axis exemption — so the seeded,
UNCOMMANDED rotary was checked unconditionally, and the seed is wherever
the previous run parked. This program advances machine C ~153°/orient
with no unwind against `[AXIS_C] ±320`: a few back-to-back runs walk the
parked C past −320 and the HUD reports an exceedance on a pose the fresh
run never visits. Fix: `ustart_start_tuple` gives the ustart segment a
PARTIAL start — None for axes reached via the unknown path (XYZ and any
rotary the program commanded away from the seed: always checked), the
endpoint value for a rotary still parked at the seed (exempt like any
parked axis); the joint-side checkers apply the same rule per joint
(`_fill_unknown_start` / `_joint_unknown`). Relabel connectors
(`relabel_seqs` → wire `brk`) are skipped by the limit check outright —
they are coordinate re-expressions, not motion (the collision sweep
already excluded them). Note for the ledger: the C accumulation itself is
a property of the program/remap (shortest-move P-mode, no unwind) — the
REAL machine hits ±320 after enough runs too; sits next to the
switchable-soft-limits item.

**Scrub bar jitter — layout doctrine.** Row 1's only flexible item is the
timeline; every content-sized sibling stole its width (a longer
"L14 (g544remap)" chip, RUNNING appearing, h:mm:ss growing) and row 2
came and went with each auto-sweep, pushing the bottom-anchored bar up
and down. Rule now: every content-sized sibling of the timeline gets a
FIXED `.val-slot` (mode 8ch / line 15ch with ellipsis + tooltip / position
14ch / speed 6ch), and row 2 always renders at a stable min-height. The
row-2 also states what the sweep checks WITH ("sweep: T3 Ø6.0" or
"no tool loaded — 6 mm stub") — see the tool answer below.

**HUD width.** `.hud` was shrink-to-fit with no max-width, so a long
single-line chip set the card's width. `.hudWarn { width: 0; min-width:
100%; white-space: normal }` — a flex-column child with width:0
contributes nothing to the card's intrinsic width, then stretches to the
DRO grid's width and wraps; `.hud` gets an outer max-width.

**Jog strip.** The jog-frame selector shares the Mode column (portrait:
`.strip-radio-col` dissolves like `.strip-radio-group`). Plane is ALWAYS
visible on a TWP machine (so the operator learns it exists) and ENABLED
only once a head solve exists — `twpPoseOriented` (pose stamp above the
remap's sentinel) — because a bare M430 before any orient jogs on
whatever the kins pins last held (the stale-pin trap the operator hit:
G68.2 in MDI, click Plane, jog machine-parallel). The Orient button
moved from the Setup strip to sit under the frame radios ("so you
actually find it"); it works from a DEFINED plane (first orient) and
re-orients after a table move. Tooltips say switching the frame re-seeds
the preview (the progress flash is expected).

**Muted machine palette.** `viewer/palette.ts` is the one table (frame,
base, x/y/z hue-matched to the gizmo at low saturation, rotary A bronze /
B teal-grey / C slate, stock tan, marks); the three duplicated default
tables (ThreeViewer MAT init, `setMachinePartColor`, SettingsPanel) import
it. Both sim machine.json files were recolored (linear slides DROP their
color so the axis rule applies; frame/rotary/stock parts carry palette
rgb — `palette.test.ts` pins every JSON color to a palette entry and
every entry to HSV saturation ≤ 0.35), and `vismach_to_stl.py`'s color
table emits the same values so regeneration does not revert. DMU
(local-only) recolored locally, not committed.

**Answers.** (1) Sigma's TOOL mode == our Plane mode: same comp `case 2`,
pins-only (`primary-angle`/`secondary-angle`/`pre-rot`, written once by
g53x_core), `j[3..5]` never enter — Z jogs along the LAST-SOLVED tool
axis, per Aciera's README ("uses rotary joint positions set by the
remap"). No generic LinuxCNC TOOL kins exists (trt's type 2 is the
identity `userkins` template; its M428/M429 numbering is swapped vs the
TWP configs — README fixed). Heidenhain 3D-ROT is ⊥ the CURRENT axis;
TOOL kins ⊥ the last-solved one; Orient fills the gap. (2) Sim tool: path
geometry uses the real tool table at parse time (T3 G43 H3 applies even
with nothing loaded); the joint pose uses ONE live tool_offset (the
sixth-input catch, schema-8 ledger); the marker + collision cylinder use
the LOADED tool's row or a 6×60 stub — the program's T sequence is not
consulted. Deferred by decision to the schema-8 TLO wave (same
multi-consumer class as the 12.58 mm bug); the bar says so.

## 2026-08-30 — Schema 8: per-segment tool-length offset (feat/twp)

**The defect.** The corpus gate's one standing red — `twp_simple_example.run1`
at exactly 22.000 on a fresh boot — was the sixth run-time state input: the
program does `m6 t3 g43 h3` before any motion, and the client's simulation
applied ONE live `wcs.tool` (0 on a fresh boot) to the whole track, so every
post-G43 joint sat 22 mm high. It "passed" only on sessions already carrying
TLO 22, and the committed green artifacts hid it (captured in such a
session). Same class as the 12.58 mm TLO bug: many consumers, one rule; a
partial fix hides the defect — so every consumer switched in ONE commit.

**Wire (schema 8).** The canon side was already per-segment (every tuple
carries tlo3; endpoints are TLO-peeled tip coords; the limit checkers add
tlo back per segment) — only what the CLIENT adds back collapsed to one
value. `tlo_events` rows [seq, xo, yo, zo, tool] (machine units, present
only when the program changes tool or offset; -1 = no M6 yet), recorded in
`tool_offset()` and `change_tool()` on program lines only (an initcode-
driven tool_offset must never become "the program asserted 0": segments
BEFORE the first row run under the machine's LIVE modal G43 state, which
no parse can know — the client resolves 0xff to the live applied offset).
Same seq convention as the other channels; `m6 t3 g43 h3` = two rows at
one seq, last wins; G49-when-zero IS recorded. RDP anchors every event
boundary (a G43 followed by a feed has no vertex of its own).
`parse_tlos` rows gain a diameter column.

**The one-commit switch.** partFrame `liftToJoints` / `jointsToProgram` /
`tipWcs` are the ONE lift and inverse; epoch terms are TIP-space (no tool)
so the offset can never ride twice; `transformToPartFrame` lifts AND peels
each vertex with `tloForIndex` — the old code lifted with the epoch terms'
tool but peeled with the live terms' tool, an asymmetry invisible only
while both were the same value (the next 12.58 mm class, pre-empted);
`jointsForSample` lifts with the sample's event; the entry inverse uses
point 0's offset (round-trips by construction); `projectOntoTrack` strips
the LIVE offset once (physical joints); `machineFromJoints` deliberately
stays live (the run playhead inverts the machine's actual G43 state); the
collision tool body's −TLO tip shift moved from a once-per-sweep vertex
bake into a per-pose tool-local translation, and the per-chunk kins model
carries the segment's offset (clearance bound stays certified);
applyState phase 3 subtracts the SCRUB SAMPLE's offset while a scrub pose
is shown. Kins memo became an LRU (cap 256): N offsets × M frames are all
hot at once.

**Rides along.** The sweep swaps the ONE tool body's geometry/BVH to the
program tool active per segment (never K bodies — K× pairs, misattributed
hits); the model is handed back wearing its base body (the test caught a
reused model inheriting the last tool). While scrubbing the marker wears
the sample's tool (table dims; meta only if ever loaded). ScrubBar row 2
says "sweep: program tools T3 Ø6.0"; the loaded-tool/stub note stays for
programs without the channel (M600 remaps fire no change_tool). The TLO
drift edge compares every program tool's row against the live table (a
re-measure of a NOT-loaded tool stales the pose too).

**G43-retires-carry edge — closed by pin, not code.** `_retire` compares
in WORLD with the tuple's own tlo; the canon's lo-peel keeps raw + tlo
continuous across a G43; `corr[]` is a raw-space displacement. Pinned:
a held axis stays carried across a G43 (zero length preserved), a
commanded one retires; and the lo-peel identity itself on the REAL
interpreter (new canon fixture `tlo_midprogram`: tool_offset fires only on
program lines, M6+G43 share a seq with the G43 row last, the post-G43
traverse is a zero-length ustart vertex, lo_before + tlo_before ==
lo_after + zo on both calls).

**Live.** Fresh boot (tool 0): gate 11/11 GREEN; twp_simple_example.run1
22.000 → 0.000/0.021 with NO tolerance change; every plane origin 0.0000;
g683 1.07/1.09 within its documented 1.5. Artifacts regenerated at schema
8 (run1's header tool is [0,0,0] — the green set no longer hides the
defect); the corpus replay additionally runs every payload with the
header's live tool ZEROED at the same tolerance, and asserts run1 ships
the channel. The twp preview golden regenerated under the program's real
basename, which exposed `simple_example.json` as the ledger's orphaned
golden (a renamed program) — removed.

**Not verified here:** the browser walk-through (scrub across the G43,
marker/head step, row-2 text) — the pose math is pinned by the replay
against the real capture, the visual layer is for the next session.
**Recorded, unchanged:** pre-G43 segments on a machine already carrying
G43 — the client now uses the live offset (correct) while the parse-side
limit flags for those segments still assume 0; `RANDOM_TOOLCHANGER` idx
is a pocket (pre-existing on tool_change_events).

## 2026-08-30 — Touch-off under kinematics modes: one datum, gated, through the plane

**The operator's three reports were one defect chain.** "Orient sometimes
lands the tool parallel, not normal"; "what happens if I zero in Plane
mode?"; "the work origin hangs in space". The live var file said it: `5220 =
6` (G59 active at shutdown) and G59 carrying `A −46.495 B −162.79 C 268.26`.
Every touch-off was a client-built `G10 L20 P0 …` — `P0` is the ACTIVE
fixture, which under the Plane jog frame is G59, the remap's own scratch row
(rewritten by every orient). "Zero All" named every axis, so one press under
Plane wrote A/B/C into G59; the orient move `G0 B C` was issued in PROGRAM
coordinates (and the G53.3 path already ran inside G59), so the head landed at
solution + offset. Nothing gated it, and — unlike `set_wcs` — the DRO path
never stamped W1 provenance. The viewer placed the active fixture's numbers
under the table group whatever frame they were in: TOOL-frame numbers drawn
as table coordinates float. Upstream assumes rotary WCS rows are zero and
never says so.

**Decided (with the user):** the datum lives in ONE place — G54 in the table
frame — with the plane on top (Heidenhain semantics). Rotary touch-off is
identity + G54 only; Zero All never names rotaries on a TWP machine; TCP
touch-off stays OPEN (world = tip in the table-riding frame G54 lives in — the
correct 5-axis datum path) but only at the A=0 datum, the same admission rule
`to_storage_frame` enforces; Plane-mode touch-off is NOT gated away but made
right: it writes G54 THROUGH the plane.

**Shape.** Touch-off is the gateway command `touchoff {axes}`
(command_policy.touchoff_route, pure, per-letter): identity → G54–G58, rotary
letters G54 only; TCP → G54–G58 at A=0; Plane → G59 with the plane active,
routed to `o<twp_touchoff> [mask] [x] [y] [z]` → `M535 P I J K` (an M-code
line cannot carry axis words — IJK, like M530). Two state-only gates
(`touchoff`, `touchoffRotary`) are DEFINED through the route, so gate and
handler cannot disagree; `MachineState` gained kins_switchable / kins_type /
g5x_index / twp_active / a_at_zero, every default CLOSED (a switchable
machine with an unknown kins refuses; a non-switchable one is identity,
certainly). The mdi route adds eoffset_z server-side (undelivered = refuse,
never 0) and stamps provenance from the RESULTING row — the unstamped-DRO gap
closed. The remap's `twp_touchoff`: `G59' = G59 + current − v`;
`M' = R_tool⁻¹·G59'` (g53x_core builds G59 = R_tool·origin, a pure rotation —
`inv = Rp·Rs·Rtc` is `fwd`'s transpose); `T' = to_table_frame(M', LIVE A)`
(exact with a stale head — the mode-2 map is pin-affine, independent of A);
`G54' = T' − twp_offset`. G59..G59.3 follow so the DRO reads v at once; the
G54 provenance rows are stamped kins 0 / A 0 (a table-frame point —
`to_storage_frame`'s identity path). Round-trip property: Re-orient recomputes
`G59 = fwd(from_table_frame(G54' + twp_offset, A)) = G59'`.

**Remap hardening.** The orient move is `G53 G0 B C` (the solution is
machine-frame angles); every orient writes G59..G59.3 COMPLETELY (`A0 B0 C0
R0` — the root cause: foreign rows survived every orient) and tells the
operator via `(MSG,…)` when it had to clear something; a G92 rotary offset
refuses (no fixture write can repair it). `get_current_rotary_positions` and
`get_machine_a` add the ACTIVE fixture + G92 offsets back (the old parameter
fallback read #5224 — the G54 row — under G59, i.e. at every re-orient);
`rotary_offsets_nonzero` covers A/B/C, so a G54 rotary offset still blocks
plane DEFINITION loudly (the identity-mode rotary touch-off the user kept is
for non-TWP workflows). `:1290` (G53.3, simultaneous XYZ + rotaries) stays one
block — it runs inside G59 whose rotary rows are now guaranteed zero;
splitting it would change the G53.3 motion contract and the corpus truth.
`twp_params.py` is the linuxcnc-free fixture/G92 layout twin, pinned to
`gateway_util.WCS_VAR_BASES`; run-tests.sh now runs the three TWP twin tests.

**The fixture rides the kins mode** inside the switch wrappers (one MDI —
two queued `mdi` payloads race `reject_if_auto_running`): M428/M429 leave a
reserved fixture for G54, M430 selects G59. A reserved fixture active on
identity kins at BOOT (`#5220` persisted from a Plane-mode shutdown or the
abort handler's deliberate index resync) is bannered and healed with one
`G54` when `ready` first opens — traced, superseded if an orient or a
fixture select comes first. No shutdown-time MDI: the machine may be off.
Live finding: on THIS config the boot path is dormant — `#5220=6` planted in
the var file booted with G54 active because `RS274NGC_STARTUP_CODE` names
`G54`; the persisted 6 was the last session's save, not a boot state. The
heal stays for configs whose startup code does not select a fixture; the
mid-session paths (abort resync, M428 out of Plane) are what the wrappers
now cover.

**Viewer.** The active-fixture triad has its OWN group under the table and
is posed by `activeFixturePose` (pure): identity/TCP at `g5x + Rz(θ)·g92`;
TOOL kins + reserved fixture through the plane frame — the same
mode-2-inverse → mode-1-forward compose as the overlay, so arrows and plane
coincide by construction; no frame trio → hidden, never guessed. `workOrigin`
(the toolpath anchor) is NOT moved: partFrame peels the live active offset
from every vertex and the group re-adds it, so the path is right by
cancellation and moving the anchor would break it. A muted datum triad at
`twp_datum` (the helper's world pins = the remap's G54) shows the workpiece
origin while the DRO reads a reserved fixture.

**Live (TWP sim, `scripts/twp_touchoff_plane_check.py`, 37/37).** Orient with
`G10 L2 P6 B5 C-7 R3` planted: normal to 0.0000147°, rows read 0 afterwards,
joints on the solved angles; with `G54 B5 C-7`: same. Plane touch-off at A=0:
DRO 9.2668 → 12.5000, |ΔG54| 3.2332 = the entered delta, along the normal to
1e-4, provenance (1, 0, 0, xyz); Re-orient keeps 12.5000 and recomputes the
identical G59 rows. At A=35: 874.5622 → −3.2500, |ΔG54| 877.8122 along the
normal, round trip exact, normal 0.0000086° after re-orient. M428 → G54,
M430 → G59, M429 keeps G55, G69 → G54. Re-orient check 15/15; corpus gate
GREEN (every plane origin 0.0000); preview golden CLEAN (`G53 G0` with zero
rows emits the same canon). e2e: Plane mode → Zero A disabled, G59 radios
disabled, Zero All open.

**Found on the way.** The live G54 carried a provenance stamp "kins 2 at
A=−46.495" — a fixture-table edit made under Plane kinematics (`set_wcs`
stamps the CURRENT kins/A for typed numbers). The gates stop the touch-off
half; the honest stamp for a TYPED value is a follow-up (typed numbers are
fixture-frame numbers — kins 0 / A 0 — not a pose). Both live checks now
start from an absent G54 stamp and restore the original.

**Not verified here:** the browser walk-through (arrows on the plane triad,
datum triad moving along the normal, the boot banner) — the pose math is
pinned by `activeFixtureFrame.test.ts` against the overlay's compose and the
gates by e2e.

## 2026-08-31 — Capture plane: one-button workflow 2, plane-DRO honesty, viewer coordinate clarity

**Ask (operator, 2026-08-31):** manual 5-axis setup ("workflow 2") had no
buttons — orient the head normal to a face, then "press one button to touch
off the plane, at the tool tip". Plus: the G59 DRO did not read 0 with the
tip at the plane triad; three unlabeled look-alike triads; the reserved-WCS
radio text rendered smaller; a Clear-plane button.

**Shipped (commits 3488aec..this):**

- **`twp_capture` typed command + `twpCapture` gate.** The gateway drives
  `G69 → G68.3 X<tip> Y<tip> Z<tip> → M530 P0 Q2 → o<twp_touchoff> [7][0][0][0]`
  as separate blocking MDIs, each rc-checked, with bounded reader-snapshot
  settles (twp_defined after G68.3, kins==2 after the orient). Policy:
  `_TWP_CAPTURE_RULES` — ONE ordered rule list feeding three consumers
  (handler refusal, gate denial via check_command — so the WS denial names
  the exact reason — and the button dimming). Refuse-when-plane-defined was
  the user's decision (AskUserQuestion 2026-08-31): never silently discard.
- **Remapped G-CODES never execute inside an o-sub called from MDI**
  (found the hard way). The first implementation was a pure-NGC
  `o<twp_capture>` wrapper; empirically on 2.9.4 the remapped G68.3/G69/
  G53.1 inside it complete rc-clean with ZERO effect and no error, while
  M-code remaps (M530/M535) in the same position work — upstream only ever
  calls G68.x/G53.x at program top level. The sub was deleted; the gateway
  sequence is the vehicle. Recorded as a harness fact.
- **`M530 Q2` = adopt current pose (fork extension).** A plain `G53.1 P0`
  after G68.3 is NOT a no-move: live, capture at B20 C-15 solved to
  B-20 C-183.45 — a 168° C-swing with the tip touching the part
  (calc_optimal_joint_move's "shortest primary move" picked the other
  branch; observation recorded, solver untouched). Q2 verifies the current
  head pose is normal to the stored plane (same 1e-4 element tolerance as
  kins_calc_jnt_angles, loud refusal otherwise) and uses the current
  rotaries verbatim — the orient is zero-length by construction
  (live: max joint delta 0.000000).
- **Capture ends with the plane touch-off (M535, XYZ→0).** G68.3's origin
  words alone do not pin the plane-frame READING to 0 — the kins-2 world
  carries pivot terms (live residual ~36 mm at B20 C-15 with no TLO). The
  datum-through-the-plane touch-off makes the DRO read exactly 0,0,0 at
  the tip and puts the ONE datum (G54, table frame) there, provenance
  stamped by the remap (kins 0 / A 0) — the operator's ask verbatim, and
  the one-datum invariant holds.
- **Plane-mode DRO honesty (operator-caught).** `work_pos` was
  `joint_actual_position − offsets` — a trivkins-only formula; under kins
  1/2 joints ≠ world, so the DRO at the plane origin read garbage. Fixed:
  non-zero live kins type sources the math from canonical
  `actual_position` (forward-kins world output); identity keeps the
  encoder-live joint path; missing world under kins≠0 → DRO blank + trace,
  never joint numbers posing as plane coordinates.
- **Active-fixture triad frame tag (operator-caught "moves but not to the
  tooltip").** Identity-kins fixture numbers are MACHINE coordinates and do
  not ride the table; the triad hung under the A-rotating work group and
  missed the tip by the table rotation at A≠0. `activeFixturePose` now
  returns `frame: "machine" | "table"` (identity → machine, TCP → table,
  plane compose → table); applyState counter-transforms machine-frame poses
  through `_workGrp.matrixWorld`.
- **Marker labels + size hierarchy + datum layer.** Billboard labels on all
  three markers (existing troika infra): active triad = live fixture name
  (dynamic), datum = "G54" (muted), plane = "Plane". Plane triad shrunk
  80→48 mm (the active triad is the DRO's truth and must dominate; the
  quad is the plane's cue). `datumAxes` joined the `workzero` layer.
- **Stale-datum truth.** The remap freezes `saved_work_offset` at
  definition; an identity G54 re-touch-off afterwards is silently ignored
  by the plane and the NEXT ORIENT. Client-only surface (remap semantics
  deliberate, untouched): `twpDatumStale` (live G54 row vs the frozen
  `twp_datum` echo, unknown-is-not-stale) tints the plane quad+grid
  stale-red — a DIFFERENT claim from the head-stale normal arrow — and a
  JogStrip "datum moved" chip says what to do.
- **Clear plane button** — plain `G69` under `ready` + hold (twpReorient
  precedent; idempotent, guardless, also the TOOL-kins-limbo recovery).
- **Typed `set_wcs` provenance** — `pose_override=(0,0)` threaded through a
  shared `_stamp_wcs_rows` loop (both pose sources, one mixed-angle
  decision); closes the 2026-08-30 follow-up.
- **Reserved-WCS radio font** — `.label-muted` is a section-label class
  (fs-2xs); new opacity-only `.muted` utility; text stays `--fs-base`.

**Live acceptance (2026-08-31, TWP sim):** `twp_capture_check.py` ALL PASS —
capture at A=0 and A=35: gateway ok, TWP active + TOOL kins, no-move orient
(max dJ 0.000000), plane normal == tool axis (≤4.1e-6 deg), DRO exactly 0
at the tip, G59 rotary/R rows zero, datum provenance stamped table-frame,
helper world pins follow (bounded settle; 5e-3 tolerance = halcmd's ~7
significant digits at datum magnitude ~1000), re-orient recomputes the
SAME G59 rows; four refusals each with their specific reason, state
intact; clear path green. Regressions: `twp_touchoff_plane_check.py`
ALL PASS (37), `twp_reorient_check.py` ALL PASS, `twp_g683_check.py`
ALL PASS. Corpus gate: the first run hung at a tool change (see harness
fact below) and its early programs carried incident noise; the clean rerun
with the confirmer standing: **GREEN, 21/21 PASS** (plane invariants:
normal_err ≤ 0.0031°, origin_err 0.0000 mm across the corpus).

**Harness facts (hard-won):**
- The corpus gate needs an ARMED WS client that CONFIRMS TOOL CHANGES; the
  `tool_change_requested` flag rides INSIDE the status envelope's nested
  `data` payload — a watcher reading only top-level fields sees nothing
  and the gate hangs at M6. Confirm on the RISING EDGE only. A client
  joining while a program runs must NOT send the ready-up (`home_all`
  errors and aborts the run); after a safety trip the recovery order is
  Ack → Arm → Reset (Arm and Reset are rejected while a trip is unacked).
  Killing an ARMED client aborts motion (by design) — never `pkill` a
  keeper mid-run; also `pkill -f` self-matches any literal occurrence of
  the pattern in the calling command line (log filenames included).
- WS replies must be matched by `cmd` — hello/arm acks also carry `ok`,
  and reading "the next ok-bearing frame" shifted every reply by two
  (an entire check run mis-attributed its replies before this was found).

**Open after this wave:** browser walk-through (Capture from TCP jog at a
tilted face; labels; stale tint; radio font) — listed for the operator.

## 2026-09-01 — Walk-through fix wave: triad W0 + lag, stale-datum truth, Setup-strip TWP buttons, HUD mode line, collision continuation

**Ask (operator browser walk-through of the 2026-08-31 capture wave):** Zero All
in G54 did not put the G54 triad at the tip; the datum looked "jumpy" when
jogging A in the Machine frame (and: should G54 ride A?); define → clear →
move → redefine sometimes left the plane red with "datum moved"; the TWP
buttons rendered at different sizes ("not tokenized") and the datum chip sat
off-position; the HUD showed no mode; the collision sweep reported many
clashes while the Y beam sat continuously inside the portal.

**Root causes and fixes:**

- **Triad through W0.** The 2026-08-31 counter-transform took the
  machine-frame fixture pose as scene-WORLD coordinates. `_workGrp`'s LOCAL
  frame is machine coordinates (every machine-frame object attaches there),
  and its world matrix at zero joints, W0, is `T(-1000,1000,2000)` on
  machine-xyzacb-trsrn (`a_table` [-1700,0,0] → `a_work` [700,1000,2000]) —
  only the 3-axis dev model has W0 = I, which is how it shipped. The triad
  drew (+1000,-1000,-2000) mm off. Rule (viewer/fixtureLocal.ts, pinned by
  a synthetic-chain test): `local = W(A)⁻¹ · W0 · pose`; W0 captured once in
  ensureCoreGroups with the ancestor walk.
- **One-frame lag.** `updateMatrixWorld()` on the CHILD composes with the
  parent's LAST-frame matrix — `a_table`'s rotation set in the same
  applyState was one frame old, so the triad followed A then snapped back.
  `updateWorldMatrix(true, false)` at the triad, the backplot `worldToLocal`
  and the bounds clip planes (same latent bug, three sites).
- **Does G54 ride A?** Not in identity kins: the fixture is a MACHINE-frame
  offset — rotating the table moves the workpiece away from the origin;
  staying put is the honest picture of what the control does. It rides in
  TCP (the world frame rides the table; the Heidenhain 3D-ROT convention),
  and TOOL kins draws the plane frame. `workOrigin` keeps the raw numbers
  (the toolpath is right there by cancellation).
- **Stale datum — the real "sometimes".** The gateway's `_wcs_cache` refreshes
  the ACTIVE row from STAT and all rows from the var file on mtime change —
  but LinuxCNC writes that file ONLY at shutdown (recorded 2026-08-20; the
  comment in status_runtime claiming MDI-completion saves was wrong and is
  fixed). M535 writes `G10 L2 P1` while G59 is active → row 0 froze at the
  pre-touch-off value while `twp_datum` (the helper's world pins) moved →
  `twpDatumStale` fired for a datum that did not move, self-healing only when
  G54 became active again. `_reseed_prov_cache_row` read the same stale file.
  Fix: after M535 (plane-route touch-off and capture) the gateway waits for
  the helper datum to CHANGE (bounded, value-keyed, warn-traced timeout) and
  seeds row 0 + the G54 provenance from it — exact by M535's contract (G54 ==
  saved_work_offset literally, stamp kins 0 / A 0). The gateway's own var-file
  writes (provenance rows, probe vars) now `mark_var_file_written` so they
  cannot reseed axis rows from the shutdown-stale disk copy. Remaining escape
  (operator-caused, documented): a hand-typed `G10 L2 P1` while a reserved
  fixture is active.
- **Second false positive:** `twp_datum` is TABLE frame, the row is machine
  frame — equal only when G54's W1 stamp A == 0. The payload now carries
  `wcs_prov_a` (9 raw stamps) and `twpDatumStale` makes NO claim on a tilted
  stamp (no stamp = pre-W1 = compared as A0).
- **Buttons.** Tokens were identical; in portrait `.strip-radio-col
  { display: contents }` dissolved the JogStrip column so the three buttons
  alternated `max-content`/`1fr` grid tracks, and the `.val-status` chip
  (a status-row class, right-aligned) auto-placed beside Clear plane. All
  three (Capture plane / Orient / Clear plane) moved to SetupStrip as ONE
  `.actionRow` — three equal `1fr` cells spanning the grid, size `md` — the
  same structure now applied to `→ G30 / → Home / → Zero` (which had `→ G30`
  in the 80px column). Placement reversal recorded: 2026-08-30 moved Orient to
  the Jog strip "so you actually find it"; the operator asked for the grid
  ("3 side by side … not some weird different size").
- **Chip + HUD.** `kinsModeChip` (twpPose.ts, pure, priority-tested) is the
  ONE derivation for SetupStrip's chip and the new HUD mode line
  (`MACHINE|TCP|TWP|TOOL · G5x · plane defined|active|stale`); "datum moved"
  rides in its text; colour priority head-stale (bad) > datum-moved (warn),
  text lists both.
- **Collision continuation.** Hits are keyed per (line, pair); the per-pair
  `inContact` latch already persisted across lines for the cutting semantics
  but the non-cutting branch called `recordHit` on every sample, so one
  penetration begun on the entry move minted a record per following line
  (each refined to span its line) — flooding the count and the MAX_HITS cap
  (which could evict genuinely distinct later clashes). Now `onsetLine[pi]`
  is latched at onset and cleared on the verified 2×-margin separation;
  records minted on later lines carry `continuation: <onset line>`, the
  onset carries `spanEndLine`; the count and navigation see onsets only
  ("… through L{n}"), while the per-line records stay so the clash tint and
  the G-code marks show the full extent ("still in contact (began L{n})").
  Re-entry after a verified separation is its own onset; the cap slices
  onsets first. Answer to "what is detected": nothing new — the same contact,
  re-labelled per line.

**Verification:** vitest 567 (fixtureLocal 5, kinsModeChip/stamp rule 22,
collision continuation 32), build, lint, playwright 16, gateway pytest all
green. Live (TWP sim): `twp_capture_check.py` ALL PASS incl. the new
gateway-row phases — broadcast `wcs_table[0]` == interp G54 == `twp_datum`
to 1e-4 at A=0 and after the A=35 plane touch-off, stamp A published 0, and
the (previously SKIP-broken, nested-`data`) work_pos probe reads exactly 0
at the tip; `twp_touchoff_plane_check.py`, `twp_reorient_check.py`,
`twp_g683_check.py` ALL PASS; preview goldens CLEAN; sim-parity corpus
GREEN 21/21 (the keeper auto-confirmed the tool change from the nested
`data` payload — the fix from the 2026-08-31 hang, now the permanent
`armkeeper` shape). Browser walk-through of the visual layer (triad at the
tip, steady datum under A jog, equal button rows, HUD line, onset-only
clash count) is the operator's remaining pass.

## 2026-09-02 — "Switching Machine → Plane moves G54": one mode-invariant datum triad, off-datum chip

**Ask (operator):** "why does switching between machine and plane always
move G54 around? when I switch to plane, G54 appears in a completely
different spot."

**Root cause — a display rule, not a datum move.** Live state at the report:
A = −5.149°, G54 row (machine frame) = twp_datum (table frame) =
(65.455, −599.345, 453.362). Nothing moved. The viewer draws two triads:
the ACTIVE fixture where the current kins puts program zero (identity →
machine frame, counter-transformed through W0, fixed in the room) and the
muted datum triad at `twp_datum` under the work group (table frame, rides
A). Both read the same three numbers, and at A ≠ 0 those numbers in the
two frames are different places in the room — separated by the table
rotation about the A pivot (tens of millimetres per degree at this lever).
The datum triad's visibility was keyed on the FIXTURE INDEX ("shown while a
reserved fixture is active; same spot as the active triad otherwise, so it
hides") — a premise true only at A = 0. So it hid exactly while it would
have shown the divergence and appeared at the Plane switch, at the
table-frame spot, wearing the same label "G54" as the machine-frame triad
it had been standing in for. One thing named G54 appearing to teleport.

**Fix — each triad gets one mode-invariant meaning:**

- **Datum triad = the part's zero, table frame, labeled "datum"** (never a
  fixture name — the active triad owns "G54"). Drawn in every kins mode once
  a plane is defined; hidden only while it physically sits under the active
  triad (`twpPose.datumTriadVisible`: a 0.1-unit geometric test in the one
  frame both groups share — children of `_workGrp` — no gateway state
  involved, so it cannot go "sporadic"). Its position never depends on the
  mode; the only thing that moves it is jogging A, and it moves WITH the
  part.
- **Active triad = where program zero is under the current kins**, labeled
  with the fixture name. Unchanged.
- **The informational half:** nothing had said, while A was jogged in
  Machine mode, that G54 had left the part. `fixtureOffDatum` (twpPose.ts,
  pure): identity kins + the ACTIVE fixture's W1 stamp A (no stamp = the
  documented A = 0 rule, the same reading `twpDatumStale` takes) +
  |live A − stamp A| > `TWP_PROV_A_EPS` (the stamp's own 0.01° window) →
  `MACHINE · off datum` (warn) in SetupStrip's chip and the HUD line, title
  quoting both angles. It is the exact mirror of head-stale: that one is
  "table moved under an oriented head" in Plane mode, this one "table moved
  under a machine-frame fixture" in Machine mode. Never a claim under TCP
  (the fixture rides the table) or TOOL kins (the plane surfaces cover it).
  `stampAForFixture` indexes the 1-based active fixture into the payload's
  `wcs_prov_a` 9-list — G54 is the datum fixture, but the claim holds for
  whichever fixture is active.

What the operator now sees: define a plane at A = 0 in Machine mode — one
triad. Jog A — the datum peels off G54 and rides away with the part while
G54 stays in the room and the chip says off datum. Switch to Plane — G59
goes to the plane, the datum does not move a micron.

Grounding: on machine-xyzacb-trsrn the work group rides A only (`a_table`
→ `a_work`; C and B are head-side), so one stamped A fully describes the
datum's frame — why the stamp records only A.

**Verification:** vitest twpPose 40 (13 new: fixtureOffDatum window/no-stamp/
mode scope/no-reading, stampAForFixture, datumTriadVisible coincidence
boundary and unknowns, chip off-datum text/title/both-flags), full vitest,
`npm run build`, lint green. No gateway change (the stamp was already on
the wire). Browser walk-through (the triad pair separating under an A jog,
no jump at the mode switch, the chip) is the operator's pass.

## 2026-09-02 — Program zero rides the part: chain-evaluated fixture triad, machine ghost, datum triad removed

Supersedes the record above (the mode-invariant "datum" triad, 8db508a):
that fix was right about the symptom and wrong about the model.

**Ask (operator, same day):** "switching between Machine and Plane/TCP
always moves G54 around; when I switch back to Machine it remains at the
moved position until I jog any axis. Do other UIs even show G54 when it is
not active? What do Fanuc, Siemens, Heidenhain, Fusion, the grbl senders,
gmoccapy do?"

**Survey.** Sources: TNC7 Programming/Testing and Setup manuals
(content.heidenhain.de), the SINUMERIK Operate user guide, the Fanuc TWP
guidance-screen spec (cncmanuals.com) and Manual Guide i page, the Fusion
machine-configuration KB, the Haas NGC operator manual, LinuxCNC's AXIS docs
+ `rs274/glcanon.py`, QtPyVCP `vtk_backplot.py`, CNCjs/gSender/bCNC/UGS
visualizer sources, Sigma1912's `LinuxCNC_Demo_Configs` (vtk-vismach DMU
GUI) and David Mueller's upstream TWP vismach in the spike checkout.
- Every UI draws exactly ONE work-system marker, the active fixture, on the
  workpiece; none shows inactive fixtures. AXIS/glcanon: "Show offsets" =
  a line from machine zero to the SELECTED g5x origin + its triad + a cyan
  machine-origin marker. QtPyVCP: one axes actor moved on
  `update_active_wcs`. Haas Graphics: tool icon, paths, a "Z-axis part zero
  line". grbl senders: the scene IS work coordinates (grid + RGB axes at
  work zero, machine limits as a separate box).
- Commercial controls store the datum ONCE at the end of the kinematic
  chain (TNC7: B-CS "origin is the end of the kinematics description", the
  preset is a transformation inside it), so it rides the table in every
  mode; TCPM/PLANE/CYCLE800/G68.2 are functions layered on that one datum.
  The DRO offers reference-system MODES (I-CS vs M-CS); the graphics draw
  the workpiece with one preset. The "table rotated, no tilt function"
  state exists there too (3D-ROT off, warning icon) — its datum numbers
  never change MEANING, and nothing draws it on a moving machine model.
- LinuxCNC switchkins re-interprets the SAME G54 numbers: joint-space under
  identity, table-frame under TCP. That re-interpretation is the jump, and
  it is LinuxCNC-specific. Upstream's own TWP vismach draws THREE static
  copies of the work-offset triad switched by the kinstype pin — the
  identity and tool copies are siblings of the table (room-fixed), only
  the TCP copy rotates with A — i.e. the same split we shipped, with the
  same jump. Sigma1912 draws no G54 triad at all (machine axes, a kins-
  switched tool triad, a triad fixed at the table centre, the plane frame
  at `twp_o*_world`, an arrow from machine zero).

**Decision (operator, after three rounds of clarification: "is this
inherent to switchkins?", "is the standard to always stay in TCP/TWP?",
"would a program go to G54 anyway?", "is this the 3D-ROT feature?"):**
one G54 triad, always where the part's zero physically is; a muted
"program zero (machine)" marker only under identity kins while live A ≠
the touch-off A; the "datum" triad removed. Answers recorded: yes, the
jump is inherent to switchkins; no, the standard is touch off once at the
reference pose, then TCP or Plane for any tilted work and Machine mode for
indexing/setup; a program goes where the ACTIVE mode sends it (M428/M429/
M430 and G68.x/G53.x/G69 in the program are how a program switches; M2
resets G54 but not the kins type); TCP IS the 3D-ROT-style tracking, and
Machine mode is 3D-ROT off.

**Definition (viewer/programZero.ts):** program zero = where the tool TIP
lands when the control is commanded to program (0,0,0), evaluated through
the machine.json chain (work + tool) at the joint set the mode implies,
expressed in the work group's local frame — `transformToPartFrame`'s
per-vertex rule, now factored into `buildChain` + `tipInWorkFrame` (one
chain, one lift, one TLO-in-tool-node-rotation convention; the markers and
the path-on-part preview agree by construction).
- Identity: evaluate at rotary = the fixture's W1 stamp A (absent = A0, the
  documented rule), tool-chain rotaries 0 (the control point's zero, what
  the DRO reads); drawn under `_workGrp` it rides the table. Ghost: the
  same evaluation at the LIVE A, shown only when `fixtureOffDatum` holds
  and no scrub pose is displayed; it coincides with the triad exactly iff
  live A = stamp A.
- TCP: the numbers (table frame). TOOL + reserved fixture: the plane
  compose (`activeFixturePose`, `frame` tag removed).
- Bound: the stamp records A only, so the part-riding placement requires
  every rotary DOF of the work chain to be A (`fixtureRidesOnA`; trsrn ✓,
  xyzac A+C ✗ → machine placement at the live pose, label "· machine", one
  console warn, no ghost). Follow-up if ever needed: extend the stamp to
  the full work-chain rotary pose.

**Moving-table bug removed on the way.** The 2026-09-01 counter-transform
`fixtureLocalMatrix` = `W(live)⁻¹·W0·P` assumed the work group carried no
LINEAR DOFs. On machine-xyzac (table X → saddle Y → knee Z → A → C) it
evaluates to `Piv·Rx(−A)·Piv⁻¹·(P + live_xyz)`: the triad drifted by the
slide travel. The chain evaluation gives `Piv·Rx(−A)·Piv⁻¹·P`, which drawn
under the live work group sits at `tip + (g − live)` — under the spindle
exactly when the DRO reads 0, at any slide position. Pinned in
`programZero.test.ts` ("moving table"). `fixtureLocal.ts` deleted.

**"Stays until I jog" was a repaint miss.** ThreeViewer renders on demand;
its `_pv` diff never listed `kins_type`, `g5x_index`, the plane pins,
`rotary_abc` or `wcs_prov_a`, so M428 recomputed the pose and never
painted it. `markerInputsChanged` (pure, tested with the M428 case) now
feeds the diff, and the markers are placed after it so `_pfWcs()` reads
fresh terms.

**Verification:** vitest — programZero 28 (identity at the stamp,
stamp-vs-live separation with the room-point check through the trsrn
chain, coincidence window, TCP invariance across an a/b/c grid with TLO
22 to 1e-5, kins-2 vs `twpPlaneForSample` to 1e-3, moving-table drift,
chain letters/bound/rotary selection, the rule table incl. the xyzac
fallback with one warn, scrub, hides, scratch reuse, the repaint diff),
partFrame +1 (`tipInWorkFrame` ≡ the single-vertex transform), twpPose and
activeFixtureFrame adjusted; four files 89 green. The heavy gates
(`npm run build`, full vitest, lint, e2e) were NOT run in this session
because the TWP sim was live on the 4-core VM (the false-trip rule) — they
run at the next stop, before the operator walk-through in the plan.

## 2026-09-03 — Per-client command worker: liveness never queues behind work

**Ask (operator):** "since your changes I get heartbeat timeouts."

**Forensics (runlogs/trace.ndjson):** six `safety.hb_stall_disarmed` events —
Aug 31 ×2, Sep 1, Sep 2 ×2, Sep 3 — every one 0.17–0.21 s after a
`touchoff.plane` / `twp.capture` finished, each preceded by
`twp.datum_settle_timeout`, heartbeat arrival gaps 3.3–4.0 s. The viewer
change of the same day was exonerated on the numbers: `workMarkers` costs
9 µs/call (vite-node bench), the browser's 5 fps regime in
`browser.viewer.perf` predates it by days and its frames are cheap
(apply 0.07 ms, render 0), no `browser.error.*`.

**Root cause:** `ws_endpoint` read frames in ONE sequential loop and awaited
every command handler inline (`reply = await handle_command(...)`).
`handle_command` holds `_cmd_lock`, and the TWP handlers wait inside it:
the plane-route touch-off = `_cmd_blocking(CMD.mdi, wait=30)` +
`_settle_datum_after_m535` (3.0 s, added 2026-09-01 — the "datum unchanged"
case, i.e. touching off where G54 already is, always burns the full 3 s);
Capture = four MDIs (`wait=10/10/30/30`) + three settle loops. While the
handler ran, that client's own heartbeats sat unread in the socket;
`status_loop` saw `last_hb_mono` older than 3 s and disarmed. The event loop
was never blocked (`_cmd_blocking` runs on a thread) — the per-client reader
coroutine was parked. The Aug 31 stalls (Capture's `orient_settle`) show the
class predates the settle; the settle made every same-datum touch-off hit it.

**Fix (by construction):** the reader handles liveness/bookkeeping frames
only (`heartbeat`, `hello`, `safety_trip_ack`, settings, diagnostics,
`tab_visibility`); every other command — `arm` included, its disarm branch
takes `_cmd_lock` — goes to ONE per-client worker task (`cmd_worker`) that
runs the former inline block verbatim (`_execute_client_command`: arm
handshake, dispatch, bounded-error catch, `unload_file` cache reset, reply
send), reading `client.armed` at execution time. Per-client FIFO is kept
(`arm → jog_cont`, `jog_cont → jog_stop`). Bounded queue
(`_WS_CMD_QUEUE_MAX` 32): overflow is replied AND traced
(`ws.command_queue_full`, naming the in-flight command), never silently
dropped; stop-class commands (`jog_stop`, `jog_stop_multi`, `abort`,
`estop`) get 4× headroom and are never the ones rejected. Disconnect: the
worker is cancelled BEFORE the armed jog-stop (which needs `_cmd_lock`),
queued commands are drained loudly (`ws.command_dropped_on_disconnect`),
the in-flight one traced (`ws.command_cancelled_on_disconnect`);
`ws.disconnect` carries `queue_dropped` / `inflight_at_drop`. Slow handlers
name themselves (`ws.command_slow`, > 1 s); the hb-stall event carries
`inflight_cmd` / `inflight_ms`; `_HB_STALL_SEC` is a module constant.

**Required companion — `_cmd_blocking` shield-and-wait.** `async with
_cmd_lock` releases on `CancelledError`, but a thread cannot be cancelled: a
plain `await to_thread()` under cancellation would free the lock while
`CMD.mdi` / `wait_complete` was still running, and the next holder (the
disconnect jog-stop, another client's worker) would call NML concurrently —
the corruption the lock exists to prevent. Nothing cancelled handlers
before; now a disconnect does, so the cancel path keeps the lock until the
NML call returns (bounded by `wait`), then propagates. A cancel inside the
datum settle skips the row seed; `twpDatumStale` surfaces that, loudly.

**Contracts checked, unchanged:** `ws_send_json` → uvicorn's websockets impl
writes frames atomically (three tasks already sent concurrently per socket;
the worker catches `WebSocketDisconnect` around its reply). The frontend
never awaits replies (`fire()`), consumers match by echoed `cmd` or payload
shape, `pong` by type — a pong overtaking a slow reply is fine and the RTT
readout becomes honest. `check_command` is pure over state read at
execution time (more conservative). Harness scripts match replies by `cmd`.
`test_command_policy`'s inline-ladder text contract: 10 inline > 8 after
`arm` / `unload_file` left the reader text.

**Verification:** `test_ws_command_worker.py` (7): the live failure
reproduced — a 4 s handler with heartbeats every 0.5 s: pong gaps < 1.5 s,
armed throughout, no `safety.hb_stall_disarmed`, reply arrives ≥ 3.5 s
later, `ws.command_slow` names it; in-order execution; queue-full rejection
replied + traced while pongs flow, `jog_stop` never rejected, all queued
commands complete after release; disconnect cancels the in-flight handler
and traces the two dropped ones (+ `ws.disconnect` fields); a raising
handler gets a bounded error reply and the socket survives; a silent client
is still disarmed (`_HB_STALL_SEC` 1.0, `inflight_cmd None`);
`_cmd_blocking` keeps `_cmd_lock` held until the thread returns.
`test_ws_lifecycle`, `test_ws_smoke`, `test_command_policy`,
`test_command_dispatch` green.

**Live verification (2026-09-03, suite restarted on ad84fd5, gateway pid
55070):** an armed keeper (0.8 s heartbeats) drove the exact repro — plane
capture, two same-datum Plane touch-offs, then g69 + a same-datum capture.
Both touch-offs burned the 3 s settle (`twp.datum_settle_timeout` ×2,
replies at 3089 / 3082 ms, `ws.command_slow` names `touchoff` for each);
27 pongs, max gap 829 ms, mean 801 ms; armed throughout; ZERO
`safety.hb_stall_disarmed`. Capture replied in ~200 ms both times (its
settle saw the datum move, so the timeout path was the touch-off's).
`twp_capture_check`, `twp_touchoff_plane_check`, `twp_reorient_check`:
ALL PASS. Corpus gate GREEN (`sim_parity.py gate`, 11 runs; worst
sim→truth 1.074 on twp_g683_tilted.run1 at tol 1.5, everything else
≤ 0.040 at tol 0.5; the tracked run records were restored to the committed
versions — regenerate deliberately). Perf matrix
(`runlogs/perf-matrix/20260903T174927Z-ad84fd5.json`, full set with
`--allow-arm --allow-trip`): sigstop_trip sticky_ok + recovered_ok,
preview_publish delivered (version bump), zero loop lag windows in every
loaded scenario. The two 81 / 123 ms `reader_recv.readline` windows
(idle_baseline, fusion_near_limit) are the class the trace already shows
at idle BEFORE any harness ran (19:26–19:29, browser only: 59–91 ms) —
VM scheduling with the Vite dev server + browser on the 4-core box; the
worker adds no loop work and the reader sits idle in `readline` when a
late wakeup lands. RSS 130 → 225 MB across the publish: the payload was
46 MB raw (ship_abc + per-segment kinstype under a kins-2 seed, see (3)),
so the delta scales with it; no growth in rss_gc_watch.

Findings from the run (none are this wave's defects): (1) the first
`twp_touchoff_plane_check` pass aborted at a `read_params` timeout: the
operator's browser hit its 10 min idle auto-disarm at 19:37:16 and the
explicit-disarm path's `_jog_stop_for_client` forces `MODE_MANUAL`, which
broke the harness's LOGOPEN/LOG/LOGCLOSE MDI triple between blocks (the
rerun passed). A disarm from ANY client while another client's MDI
o-sub is between blocks does the same to that MDI — the documented
bluntness of the every-joint jog-stop; follow-up on the ledger: jog-stop
only when a jog is actually in flight, never switch mode while the interp
is not idle. (2) The corpus gate needs an armed client to confirm M6 (by
design); the scratch keeper stands in for the operator's Continue click
on the sim (rising-edge `confirm_tool_change`). (3) The matrix's
perfmatrix-big.ngc parse took 28 s in the worker (off-loop; gcode.parse
itself 6.1 s): the machine was parked in kins 2 by the last corpus
program, so all 1.18 M feed segments went through the Python trsrn twin
(`world-checked`, ~4× the parse). Correct labeling for a machine that
WOULD run it in that mode; a vectorization candidate only if it ever
matters — it never touches the loop.

**Follow-ups recorded:** stop-class preemption (on `abort`/`estop` cancel
the in-flight handler so the stop runs after the current NML call — safe now
thanks to shield-and-wait; today a stop still waits behind a 30 s MDI, as it
always did); a helper sequence pin (`twp-seq`) so the datum settle keys on
"the remap republished" instead of "the value changed" and a same-datum
touch-off stops burning 3 s before replying.


## 2026-09-03 — Operator bug wave: stale-plane tint, clash count, run-time preview jump, the M2 trap

Operator reported four things after the walk-through; one was by design (→ Zero
retracts Z to machine top and rapids X/Y to work zero — the probe_basic
`go_to_zero` contract; only a tooltip was owed). The other three were real, and
the investigation found a fourth gap the operator was standing in.

**Stale plane no longer red.** `d0eed51` (2026-08-31) had narrowed the head-stale
tint from the 300 mm plane quad + grid to the 48 mm +Z arrow ("the plane rides
the workpiece; the head solve is the stale thing"). Semantically right, visually
invisible. Reversed: the tint is an ATTENTION signal and the chip title carries
the claim — quad + grid red on head-stale OR datum-stale, the arrow keeps the
head-stale tint as the pointer (`ThreeViewer.vue updateTwpPlane`). And the state
the operator was actually in had NO indicator: `twp_simple_example.ngc` with its
`;g69` commented out ended with M2 → G54 restored, TOOL kinematics latched, plane
active — the chip read amber "TWP" like a healthy plane. `kinsModeChip` gains
`g5xIndex`: Plane kinematics with any fixture but G59 selected is red
"TWP · G54" (names the real fixture), TOOL kins without a plane is red too.

**One clash, two marks.** `ScrubBar` counted onset RECORDS while marks and
prev/next iterated per-INTERVAL targets (`4cff3e5` moved the marks, `e984288`
the count; nothing pinned the relation). `viewer/clashTargets.ts` is now the one
derivation for count, marks and navigation; a same-line re-entry is labelled
"(re-entry)". Second mechanism, same symptom: refinement could split ONE
continuous contact into windows meeting at a boundary (clusters are seeded from
in-contact samples only) — `mergeContiguousIntervals` merges windows within
twice the bisection tolerance. Both unit-tested.

**Run-time preview jump (lines 4–7, the orient span).** The drawn lines hung
under `workOrigin`, re-posed from the LIVE g5x/g92/rotation on every status
frame, while their vertices were peeled against the WCS snapshot at bake time
and re-baked only 300 ms after the last change (`_pfScheduleWcsRefresh`) plus
the worker round trip. Line 2's `G10 L2 P0` and line 6's `g53.3` fixture switch
moved the anchor at once and the vertices later: the whole path jumped, then
returned. Sim never changes those inputs, hence "not in sim". Fix by
construction: the lines (+ overflow twins, highlight, bounds box) hang under
their OWN `pathAnchor`/`pathRot`, posed ONLY by `toolpath.apply` from
`anchorTerms` of the very WCS the geometry was baked with — one call, both
halves; `applyState` uses the same `anchorTerms` for the live `workOrigin`
(stock, surface map, axes must still follow a touch-off at once). The anchor
rides the part-frame request id, so a superseded reply can never land under a
newer origin. Gateway hardening of the second candidate mechanism: the
TLO/rotary/kins/WCS-offset drift edges share `drift_gate_open`, which also
requires no motion — `interp_state` reads IDLE while a short program's motion
queue drains, so a kins step could have scheduled a reparse mid-run.

**The M2 trap, guarded.** M2 resets interpreter modal state; the kinematics
type is a HAL pin written by M68 inside the M428/M429/M430 remaps, so M2 cannot
touch it; M2/M30 are not remappable and LinuxCNC's only end hook is the abort
handler (which this config deliberately keeps the plane through). Two guards:
(1) `command_policy.kins_runnable` → new permission class `run` (= `ready` +
the rule) for `cycle_start` and `auto_run`: Plane kinematics without its plane,
Plane kinematics with an operator fixture selected, or an unknown kins mode on a
switchable machine refuse to start with the exact reason; `ready` stays open so
the MDI fix (M428 / M430 / G69) is one step away. Frontend `run` class
(busy-subset), Cycle Start and both fire sites on it; a backend that predates
the class is read as `ready` with one console warning (mixed-version window
before the restart). (2) Load-time lint: the parse worker ships
`kins_end_type` — the type the program's LAST switchkins marker leaves in
effect (program markers only, before the live seed; absent when the program
never switches) — shown as a HUD chip and a stats-dialog row naming the fix
(G69 / M428 before M2).

**Verification (frontend live via Vite HMR; gateway parts at the next restart):**
unit — twpPose 42, collision + clashTargets 39, toolpathController + partFrame
37, permissions 11, command_policy 92, gateway_util DriftGate + ProgramEndKins
green. Real-path proof of the lint: a reparse of the operator's program through
the RUNNING gateway logged "kins at end: type 2 — the program does not restore
identity (G69 / M428) before M2" and published the key. Owed: operator browser
walk-through (red "TWP · G54" chip in the current state; plane red on a jogged
A; clash count == ticks; no jump on the next run of the program; the lint chip
on load), `cycle_start` refusal + drift gate after the gateway restart, and the
frontend heavy gates at the next suite stop.

Superseded the same evening (4bd1541 + the Z wave below): → Zero's order is Z →
rotaries (to the fixture's STAMP angle) → X/Y, and its `G53 G0 Z0` retract is
guarded by `#<_abs_z> LT 0` — a retract never lowers Z. Premise correction: machine
Z0 on the TWP sim was never "tip at table"; joints-at-zero is the parked pose 2 m
above the A axis, and the ±5000 Z window (a 10 m cube) was the defect.
`twpDatumStale`'s stamp-A short-circuit makes the datum-red path dead on a
tilted-A machine (documented frame reason, left as is).


## 2026-09-04 — G53 routines need the Machine frame; a mode-aware → Zero; tool change saves and restores the kins

Operator: "If I have defined a plane and I press go zero, what will happen?" —
`go_to_zero.ngc` does `G53 G0 Z0`, `G0 X0 Y0`, then `G0 A0 / B0 / C0`. Under
switched kinematics G53 addresses the kinematics' WORLD frame: in TOOL mode the
tilted plane frame (so "Z0" is a plane through the machine origin, not the top
of travel — direction depends on where you stand), in TCP the table-riding
frame; and a rotary word under TOOL kins swings the head at fixed XYZ joints —
the tip sweeps the pivot lever — and leaves the plane stale. Every routine that
retracts with G53 (go-to Home/G30, the tool-change and toolsetter routines,
probe_basic's cycles) assumed identity kinematics and sat on `ready`.

**Guards (one predicate, three surfaces):** `command_policy.machine_frame_required`
→ permission class `machineFrame` (= ready + identity kins; unknown refuses) on
the go-to Home/G30 buttons, tool load / measure / unload, the probe operations
and their fire sites; backend-enforced for `tool_change`. **→ Zero** is now the
gateway command `go_to_zero` with `goto_zero_plan` (pure): Machine frame runs
the subroutine as before; Plane frame with its plane active and G59 selected
retracts ALONG THE TOOL AXIS to max(live plane Z, 25 mm / 1 in) and rapids
X0 Y0 in the plane, rotaries untouched; TCP refuses with the reason (neither
the machine top nor the tool axis is a world axis there). Class `goZero`.
Tooltip states all three. MDI typed by hand stays the operator's own (the text
is opaque to the policy) — documented limitation.

**Tool change under TCP/Plane inside a PROGRAM** (the gate covers MDI only):
`twp/remap_subs/m600.ngc` shadows the bundle's wrapper (first on
SUBROUTINE_PATH): save the switchkins type, M428, `o<tool_touch_off>`, restore
(M430 re-selects G59, M429 TCP). Under task the HAL pin is the truth; the
preview parse has no HAL, so every switch site (428/429/430 remaps, the G53.x
wrappers, g69, and remap.py after its `M68 E3 Q2`) now also sets the
interpreter mirror `#<_webui_kinstype>` — the preview restores the same type
the machine will, and a type-2 span after the change keeps the frame the last
G53.x pinned. Proven through the RUNNING gateway's parse: a `M429 / T3 M600 /
G0 X10` program ships the post-change rapid as kinstype 1 (5 markers), and a
`G68.2 / G53.1 / T3 M600 / G0 X10 / G69` program ships it as kinstype 2 with
`kins_end_type` 0. Task-side M600 not exercised on this sim (no toolsetter
position configured) — the wrapper only sequences remaps that are live-proven.

**Finding (preview honesty, follow-up):** with a plane DEFINED on the machine,
a program that starts with G68.2 parses EMPTY (g682 refuses "already defined"
inside the preview's seeded state) and the worker reports success with zero
segments — no loud reason reaches the operator. Needs an interp-error channel
on the wire ("parse stopped at line N: …") the way violations ride it.

Verification: command_policy 92 + dispatch green (the dispatch "fully ready"
fixture now says non-switchable, as the gateway's own call sites do — the
builder's default is the CLOSED unknown reading, refused by run/machineFrame
by design), permissions 12. Frontend live via HMR; `go_to_zero` handler needs
the next gateway restart (the suite was restarted 2026-09-04 18:36, before
this commit — until then → Zero answers "unknown command"). Acceptance for the
remap edits, run 2026-09-04 19:40 under an armed keeper: corpus gate GREEN
(11 runs, worst sim→truth 0.210 on twp_g683_tilted.run1 at tol 1.5, everything
else ≤ 0.037 at tol 0.5); `twp_capture_check`, `twp_touchoff_plane_check`,
`twp_reorient_check` ALL PASS — the G53.x / G69 / M428 / M430 wrappers with
the mirror assignments are live-proven under task. Run records restored to the
committed versions.


## 2026-09-04 (evening) — "sometimes it goes to zero, sometimes it doesn't": two mechanisms, one matrix

Operator, after restarting the suite at 20:36: "the machine sometimes goes to zero if I
jog A and sometimes it doesn't, all in Machine mode; 'plane position unknown' in Plane
mode; I feel our system is somewhat inconsistent and we are in over our head."

**What was actually happening (trace + code, not guesses):**
1. *Plane → Zero always refused* — my bug from the morning: the handler read
   `_shared_status` as a dict; it is the `StatusPayload` object. The policy was
   unit-tested with a number; the handler's plumbing was not. Fixed; dispatch tests
   now drive the handler through the real payload shape.
2. *"G54 did not align anymore with the head — it stopped somewhere else"* — a semantic
   gap, not a defect: in identity kinematics a fixture is a fixed point in the ROOM,
   the part's datum only at the table angle it was touched off at (the W1 stamp
   records it). `go_to_zero.ngc` drove A to 0 unconditionally, so after a Zero All at
   a tilted A the tip went to the room point while the part had rotated away — exactly
   where the viewer's muted "program zero (machine)" ghost is drawn. Every surface was
   honest; the button ignored the stamp. Now the gateway passes the stamp angle
   (`O<go_to_zero> CALL [a]`), the subroutine moves the rotaries BEFORE X/Y, and a
   fixture stamped under TCP/Plane is refused with the reason.
3. *Presses that "did nothing"* — the accepted-press gaps of 0.95 s and 1.6 s in the
   trace are shorter than the move: the go-to was being ABORTED. Releasing the A jog
   sends `jog_stop`, which forced `MODE_MANUAL`; LinuxCNC's `emcTaskSetMode(MANUAL)`
   runs `mdi_execute_abort` and the → Zero stopped wherever it was, reply ok, nothing
   traced. `jog_stop`, `jog_stop_multi` and `_jog_stop_for_client` now skip the mode
   switch while an MDI executes (no jog can be in flight in MDI mode) and trace it.
   This is also the disarm-path follow-up recorded on 2026-09-03.
4. *Silent-drop classes found alongside and closed:* `set_mode` discarded its rc
   (raises a bounded ValueError now); the hold-to-fire button was cancelled silently
   when the strip's drag-scroll captured the pointer at 5 px (hold buttons carry
   `no-drag-scroll`; every cancelled hold says why on the console); LinuxCNC's operator
   error channel never reached the trace (`nml.error` now). `_cmd_rc_failed` read
   `linuxcnc.RCS_DONE` bare — the fake binding the dispatch tests run under has no such
   constant, which is why no rc-checking path had ever been exercised there.

**The answer to "inconsistent": one table, executed live.** `scripts/twp_buttons_check.py`
drives every motion button through the WebSocket as the button does — → Zero, → Home/G30,
Zero All, tool measure/load, probe op, Cycle Start — in Machine, TCP and Plane, asserting
the reply AND the machine outcome, including the two reported sequences (Zero All at A=20,
jog A to 0, → Zero lands on the datum; release the A jog mid-move, the move completes)
and the post-M2 stranded state. PASS / FAIL / SKIP per cell, a table at the end. It joins
the corpus gate as the acceptance for anything touching a motion button. Owed: the first
live run (needs the gateway that carries today's handler — restart), pasted here.

Verification so far: command_policy 97, dispatch 153 (incl. the seven new), WS lifecycle /
smoke / command-worker / gateway_util green; Vite hot-reloaded MachineBtn without errors.

## 2026-09-04 (night) — "Why no full Z retraction?": a retract never lowers Z; the 10 m cube, not the datum

Operator, 21:12, after the restart onto 4bd1541: "why does when I press zero
not a full Z retraction happen?" Trace: the Plane-frame presses sent `G0 Z298`
/ `G0 Z506` (the tip was already that high above the plane origin; that branch
never lowers, so Z stayed and only X/Y moved); the Machine-frame presses ran
`O<go_to_zero> CALL [0.0000]`, whose retract is `G53 G0 Z0`, and Z came DOWN
to machine zero from about +500.

**Premise correction (exploration, load-bearing).** Machine Z0 on the TWP sim
was never "tip at table". `a_work` is a frame group origined at machine zero
(tool-vs-work relative pose ≡ machine coords); joints-at-zero is the parked
pose with the nose 2000 above the A axis (platter rim top at machine −1100,
stock top −1400, bed −3100) — exactly the DMU convention's parked-high pose.
What differs from the DMU is the LIMITS: the TWP INI had `Z ±5000` (10 m of
travel through the portal and the bed) where the DMU has `−970..0.01`. The
operator could jog to +500 only because the limit allowed it; the committed
corpus record `twp_simple_example.run1` even starts at joint Z +204. So
"Z0-at-top" here is a limits change, not a datum shift — no model
regeneration, no kins pin, no corpus re-capture (that is the next entry).

**The rule.** The retract idiom `G53 G0 Z0` assumes machine Z0 = top of travel.
True on a mill that homes at the top (the 3-axis sim has `MAX_LIMIT 0.10`);
on any config whose Z0 is not the top — positive-up hobby configs, this sim
before its window was narrowed — it is a plunge dressed as a retract. Wave 1
makes "a retract never lowers Z" hold by construction wherever the suite owns
the retract:

- `go_to_zero.ngc`, `go_to_home.ngc`, `go_to_g30.ngc`: the bare `G53 G0 Z0`
  is now `o100 if [#<_abs_z> LT 0]` … `endif`. `#<_abs_z>` is the interp's
  read-only machine-frame position (`interp_namedparams.cc` NP_ABS_Z:
  `current_z + axis_offset_z + origin_offset_z + tool_offset.tran.z`) and a
  G53 Z word subtracts exactly those four terms (`interp_find.cc` find_ends,
  G_53) — so `#<_abs_z> >= 0` ⇔ "G53 Z0 would not raise the tip". It is fresh
  after a jog (the MANUAL→MDI switch runs `emcTaskPlanSynch` →
  `GET_EXTERNAL_POSITION_Z` from `motion.traj.position`), the guard is the
  sub's first motion, and the sign test is unit-independent. First use of
  `#<_abs_z>` in this repo; the preview interpreter evaluates it from its own
  internal position (a user program calling these subs may preview the other
  branch — cosmetic). → Home and → G30 are raw MDI from App.vue under the
  `machineFrame` gate, so their guard could only live in the G-code.
- The run-from-line safe-Z step (`gateway.py` `_rfl_sequence`) skips its
  `G53 G0 Z0` when the live machine Z is already ≥ 0 (`rfl.safe_z_already_above`)
  and verifies "not BELOW −0.5" instead of "|Z| ≤ 0.5" (`test_rfl_guard.py`:
  from below → retract sent and verified; at zero / above → no MDI; 18 pass).
- Not guarded, bounded at a line: the bundled toolsetter/probe routines
  (`tool_touch_off.ngc:183,210,253,393`, `toolsetter_wco.ngc:37`,
  `probe_spindle_nose.ngc:74`, `surface_scan.ngc:138,205`) carry the same
  idiom; they start at the work, no sim here has a toolsetter, and the next
  entry makes the sim a Z0-at-top machine.
- Text that was wrong: the → Zero tooltip claimed "Z retracts to machine
  top … rotaries to 0 (Z is NOT lowered)" — now states the guard, the stamp
  angle and the Plane branch's never-lower clearance; the `goto_zero_plan`
  docstring, CLAUDE.md and the 2026-09-04 note above likewise.

**The matrix, first live run (`scripts/twp_buttons_check.py`) — three defects
in the SCRIPT, none in the product.** (1) The motion sampler for → Home/→ G30
started sampling after sending a no-wait command and gave up after 1.5 s of
no motion, so a slow start read the pre-move pose as the result; now a
sampler thread runs from BEFORE the blocking command is sent and a motion
that never starts is reported (`ran=False`), never assumed. (2) The WS helper
answered `_status` requests from a BACKLOG — status frames pile up on the
socket between requests and each read consumed one old frame — so the TCP
and Plane gate rows certified the permissions of a mode the machine had left
seconds earlier; the helper now drains the backlog and waits for a fresh
frame, and `settled(field, value)` waits for `kins_type` / `g5x_index` to
report the new mode before permissions are read (a timeout prints the last
value and the row FAILS, never passes vacuously). (3) The "fixture stamped
under TCP" row wrote the provenance rows as var-file parameters, which the
gateway loads once at startup and otherwise writes only through its own
touch-off path — so `_prov_cache` never saw the stamp; the row now stamps
through the real path (Zero All at A=0 under TCP → kins 1) and learned a
fact on the way: a PARTIAL (Z-only) write under a different kins than the
prior stamp CLEARS the stamp (`wcs_stamp_decision`: no single pose describes
the merged triple), only a full X/Y/Z write stamps under the live kins.

New rows, all certified live on the ±5000 window — the only time the
above-machine-zero rows can PASS on this sim (after the next entry they SKIP
with the reason "MAX_LIMIT ≤ 50: above machine zero unreachable"):
`→ Zero / → Home / → G30 from BELOW Z0 (G53 Z−60)` → Z at machine top
exactly (G30: retracts first, then lands on #5181..#5183); `… from ABOVE Z0
(G53 Z+50)` → min Z seen ≥ +50, X/Y where the routine sends them; and the
premise row `#<_abs_z> == machine-frame Z with a 12.5 TLO active; #<_z> ==
abs − G5x − G92 − TLO` (FAIL there would mean the guard is wrong, not the
machine).

**Live run, 2026-09-04 22:5x, TWP sim, ±5000 window (gateway 21:10 build + the wave-1
.ngc edits, live per call): ALL PASS (39 pass, 1 skip)**

```
PASS | Machine | Zero All routes to the mdi touch-off and stamps G54
PASS | Machine | G54 stamp: kins 0, A 0
PASS | Machine | → Home / → G30 gate 'machineFrame' open
PASS | Machine | → Zero gate 'goZero' open
PASS | Machine | Cycle Start gate 'run' open
PASS | Machine | Tool measure / load gate 'machineFrame' open
PASS | Machine | Probe op gate 'machineFrame' open
PASS | Machine | → Zero from BELOW Z0 (G53 Z-60): Z at machine top exactly, X/Y at work zero, A back to the stamp (0)
PASS | Machine | → Zero from ABOVE Z0 (G53 Z+50): Z unchanged (never lowered), X/Y at work zero
PASS | Machine | → Home from BELOW Z0: Z to machine top, X/Y to machine zero, A 0
PASS | Machine | → Home from ABOVE Z0: min Z seen >= +50 (never lowered), X/Y to machine zero
PASS | Machine | → G30 from BELOW Z0: retracts to the top first (max Z seen ~ 0), then lands on #5181..#5183
PASS | Machine | → G30 from ABOVE Z0 (#5183=+50): min Z seen >= +50 (never lowered), lands on #5181 #5182
PASS | Machine | #<_abs_z> == machine-frame Z with a 12.5 TLO active; #<_z> == abs - G5x - G92 - TLO
PASS | Machine | Zero All at A=20 stamps A 20
PASS | Machine | → Zero after jogging A away: table returns to A 20 and X/Y read zero (tip on the datum)
PASS | Machine | → Zero while the A jog is released mid-move still completes (A 20, X/Y zero)
SKIP | Machine | Tool measure (M600) run
PASS | TCP     | → Home / → G30 gate 'machineFrame' closed
PASS | TCP     | → Zero gate 'goZero' closed
PASS | TCP     | Cycle Start gate 'run' open
PASS | TCP     | Tool measure / load gate 'machineFrame' closed
PASS | TCP     | Probe op gate 'machineFrame' closed
PASS | TCP     | → Zero refused with a reason naming TCP
PASS | TCP     | tool_change refused backend-side (Machine frame required)
PASS | TCP     | Zero Z at A=0 routes to the mdi touch-off
PASS | TCP     | Zero All at A=0 under TCP stamps G54 with kins 1
PASS | Machine | → Zero in Machine frame refuses a fixture stamped under TCP (numbers are table-frame)
PASS | Machine | Zero All back in the Machine frame re-stamps G54 (kins 0)
PASS | Plane   | Capture defines the plane at the tip (kins 2, G59)
PASS | Plane   | → Home / → G30 gate 'machineFrame' closed
PASS | Plane   | → Zero gate 'goZero' open
PASS | Plane   | Cycle Start gate 'run' open
PASS | Plane   | Tool measure / load gate 'machineFrame' closed
PASS | Plane   | Probe op gate 'machineFrame' closed
PASS | Plane   | Zero Z routes through the plane; DRO reads the entered value
PASS | Plane   | → Zero: retracts along the tool axis to ≥ 25, then X0 Y0 in the plane; rotaries untouched
PASS | Plane   | Cycle Start (G54 under Plane kins — the M2 strand) gate 'run' closed
PASS | Plane   | → Zero (G54 under Plane kins) gate 'goZero' closed
PASS | Plane   | Cycle Start (G59 again) gate 'run' open
```

Owed: wave 2 (the next entry) at the suite stop — the type-0 Z window, the
kins-mode limit lift, the heavy gates; the RFL gateway change goes live with
that restart.
\n
## 2026-09-05 — Z0 is the top of travel: type-0 window −2000..0.01, lifted under TCP/TOOL; AXIS limits are world limits in every kins mode

Wave 2 of the "no full Z retraction" pair (previous entry). Operator's choice:
both waves back to back.

**The finding that shaped the design (design review, from the 2.9.4 source).**
`command.c:213 → axis.c:540-564`: motion checks every programmed move's WORLD
pose against `[AXIS_*]` in EVERY kinematics mode, and the joints against
`[JOINT_*]`. Under TOOL kins the world Z is the rotated plane frame (+G59 ≈
409 mm on the demo plane), so a naive `[AXIS_Z] −2000..0.01` refuses every
`g53.3 … z100` ("would exceed Z's positive limit") — the corpus would go 0/21.
Narrowing only `[JOINT_2]` is also wrong: identity teleop jogs clamp to the
AXIS window only (`axis.c:267-269`), so a +Z jog crosses the joint limit,
trips the backup check (`control.c:1499-1558`) and kills every teleop jog
until the joint is jogged back in joint mode — which the web UI does not
offer. LinuxCNC's switchkins doc (`switchkins.adoc:212-266`) prescribes the
answer: the INI sections hold the type-0 window and the `ini.z.min_limit /
max_limit` HAL pins lift it in the other modes.

**What changed.** `examples/sim_config/lcnc_suite_sim_twp.ini`: `[AXIS_Z]` and
`[JOINT_2]` `MIN_LIMIT −2000 / MAX_LIMIT 0.01` (HOME 0 strictly inside — the
DMU precedent; −2000 = the nose at the A-axis height, the corpus' deepest
commanded joint Z is −1683), X/Y untouched (X ±5000 carries the joint-side
soft-limit case), plus `hallib/z_limit_window.hal`: `wcomp` window on `:kinstype-select`
→ `mux2` pair → `ini.z.min_limit / max_limit`, run as a `[HAL]POSTGUI_HALFILE`
by the `lcnc-suite` launcher (new: it executes POSTGUI_HALFILE entries after
`halcmd start`, the way axis/gmoccapy do; a failing file aborts the display
loudly). Three boot failures on the way, all mine: (1) `loadrt near` — `near:
already exists`, spindle_sim.hal loads it as `near_speed`, a HAL module loads
once and HALCMD runs after twopass, so no name merging → `wcomp`; (2) as a
`[HAL]HALCMD` block the `net` onto `ini.z.min_limit` HUNG the boot: the fresh
signal is 0, inihal turns the changed limit into a motion command, and at
HALCMD time the servo thread has not started (step 4.3.9 comes after 4.3.8),
so task blocks on usrmot until the script's timeout — the review's "harmless
startup transient" was wrong. With the threads running the mux outputs
already carry the type-0 values when the ini pins are linked; (3) the first
postgui run failed in 22 ms with `Pin 'ini.z.min_limit' does not exist`: the
linuxcnc script spawns milltask in the BACKGROUND (`loadusr -Wn inihal … &`)
and starts the display right after `halcmd start`, and this launcher is up
in milliseconds — AXIS never sees the race because its own startup takes
seconds. The launcher now waits for the `inihal` component to be READY
(bounded 20 s, loud on timeout; 0.1 s on the sim) before the first postgui
file, and records halcmd's output in launcher.log, which is how failure (3)
became readable at all (the display's stdout is not durable before the
tee/FIFO) (in1 = the type-0 window, in0 =
the former ±5000, so world-mode behaviour is byte-identical to the shipped
gate results; every switch site already pairs `M68 E3` with `M66 E0 L0`).
Gateway/preview code: unchanged — identity segments are checked in the
machine frame, world segments joint-side through the trsrn twin, and
`machine_bounds` reads the INI, so the drawn envelope shrinks from a 10 m
cube to the real window. `machineTrsrn.test.ts` reads the INI: AXIS window
== JOINT window, Z0 strictly inside and the top, every envelope station
inside, the sweep reaches the declared floor (a station at [0, 0, −2000]
straight down from the parked pose — NOT over the stock at Y −1000, which is
600 mm through the work piece onto the console; computed from the generator
geometry). The installed INI copy is hand-carried (it is a `cp`, never
re-synced): `config_sync_check.py` must list no LIMIT / z-limit / mux2 /
near drift.

**Reachable trap, certified rather than assumed.** Under TCP/TOOL the world
window is ±5000, so a +Z jog toward the top drives joint Z past 0.01 →
`max_soft_limit` fault. The matrix gained a Plane-section row that jogs into
the fault through the real jog path and then tries to jog back (teleop −Z in
TOOL kins; M428 then −Z). First live run (gateway without a fallback): the +Z jog ran joint Z to
+0.057 past the 0.01 ceiling; `nml.error` in the trace: "Exceeded POSITIVE soft
limit (0.01000) on joint 2" and LinuxCNC's own "Hint: switch to joint mode to
jog off soft limit"; STAT's `max_soft_limit` flag read 0 the whole time; a
teleop −Z jog did nothing, M428 then −Z did nothing, and the teardown's first
MDI was refused ("would exceed joint 2's positive limit") — the sim was stuck
with no way out through the UI. A joint-mode jog by hand (`teleop_enable(0)`,
`jog(JOINT, 2, −5)`) moved it back inside at once. So the fallback SHIPPED in
this wave, exactly as bounded: `gateway_util.joints_beyond_limits` (pure —
joint position vs its own min/max window, eps 1e-6; unknown limits never flag)
→ status `joints_beyond_limit` (joint LETTERS; None when STAT has no joint
limits, traced) → `_jog_mode_flag()` in the four jog handlers: beyond ⇒
`teleop_enable(0)` + joint jog (`jog.joint_mode_beyond_limit`), back inside and
homed ⇒ `teleop_enable(1)` (`jog.teleop_restored`); `jog_stop` never switches
mode. UI: a danger banner "Joint Z beyond its soft limit — every other move is
refused; jog that axis back inside (the jog runs in joint mode until it is)".
Dispatch tests pin both transitions; the matrix rows now drive into the fault
through the real jog, require the status to report `['Z']`, recover through the
real −Z jog, require the report to clear and an MDI to work again. 

**Found by the fallback, fixed in the same wave — → Zero pressed while a jog is
HELD.** With jogs now real, the matrix's "release the A jog mid-move" row
(wave 1) FAILED on this build: A stopped at −6.3, X/Y never moved, the reply
was ok. Trace: `nml.error` "Ignoring task mode change while jogging", then
"Must be in MDI mode to issue MDI command". Source (`emctask.cc`
`emcTaskSetMode`): task IGNORES any mode change while
`emcStatus->motion.jogging_active` — teleop or joint jog — and still answers
DONE. So a → Zero (or any MDI-issuing button) pressed while a jog button is
still held can never run, by LinuxCNC's design; the gateway reported ok for a
move that never happened — the silent-drop class again. `set_mode()` now
verifies after the switch that `task_mode` actually changed and otherwise
raises "LinuxCNC ignored the mode switch to MDI (task stays MANUAL) — a jog
is still active: release the jog, then try again" (`task.mode_switch_ignored`
traced; dispatch test). Honesty about wave 1: that row passed four times
because its jog never became ACTIVE on those builds (the trace of every
earlier run shows the MDI mode switch accepted 0.28 s before
`jog.stop_skipped_mdi_busy`, and no "Ignoring…" ever) — the jog-stop guard it
exercised is real and stays, but the "jog held" premise is now three honest
rows: held ⇒ refused with the reason (A visibly moving), released ⇒ completes,
and a stray jog_stop during the MDI ⇒ skipped, the move completes. This is
also the second mechanism behind the operator's "sometimes it does nothing":
pressing → Zero before the A jog button was fully released.

**Gates.** Down-time (suite stopped): `npm run build` OK (after excluding the
node-based `programZero.test.ts` from the app build — a 2026-09-02 gap, same
class as its five siblings on that list; the file still runs under vitest, 29
tests), lint + scoped-CSS audit OK, full vitest 43 files / 627 passed (incl.
the model sweep with the new floor station and the INI-window assertions),
e2e 16 passed, gateway pytest 660/660 (the project's `-q` plus mine made
`-qq`, which suppresses the summary line — counted from the result dots and
the collection). Restart fingerprint: `wcomp`/`mux2` loaded, `ini.z.*` =
−2000 / 0.01 at type 0, −5000 / 5000 at types 1 and 2, back to −2000 / 0.01
at type 0; startup pose joints-at-zero, homed. Preview goldens: CLEAN
(`violations_total 0` holds under the new window). Corpus gate (`sim_parity.py gate`, 11 runs, joint-space 6D): GREEN, 21/21 PASS,
worst sim→truth deviation 1.079 mm on the g683 tilted run (tol 1.5) — every
TCP/TOOL move accepted under the lifted window, which is the loud proof that the
lift is in effect (a missing lift would refuse `g53.3 … z100` with "would exceed
Z's positive limit"); run records restored with `git checkout --` per the rule.


**`twp_touchoff_check.py` was certifying a removed behaviour.** It failed on
this build by 723.7 mm ("both touch-offs store the SAME table-frame origin"):
its section B asserted W1's automatic conversion of a TYPED offset at a
tilted A into the table frame — the behaviour the 2026-09-01/02 waves
replaced (a typed value is a fixture-frame STATEMENT, stored unchanged and
stamped table frame kins 0 / A 0 by `set_wcs`'s `pose_override`; a real
touch-off stores the live point and stamps that A). The check had not run
since (it needs a one-shot WS sender as its first argument — recreated as a
scratchpad helper with a heartbeat, since an armed client that does not
heartbeat is closed after 3 s). Section B now asserts the current contract:
the typed numbers stored unchanged and the stamp reading (stamped, kins 0,
A 0). `twp_capture_check.py` section F needed a G54-at-machine-zero reset:
its `G0 … Z-10` was G54-relative to the plane touch-off's row and sat ABOVE
machine zero, legal only on ±5000.

**A jog that did nothing, once.** Of three matrix runs on the fallback build,
one had the held-jog row's `jog_cont A` move nothing (A −10 → −10 in 0.5 s,
reply ok, no disarm, no refusal, no `nml.error` — and the same sequence
moved A 3.7° the run before and in a hand probe from both MANUAL and MDI
start modes). Undiagnosable from the trace as it was, so every NEW jog now
emits `jog.cmd` (cmd, axis, joint-flag, resolved arg, task/motion/interp
modes at issue, rc) — a jog that vanishes next time says where. Closed the next morning with the forensics in place: the trace showed
`ws.command_denied jog_cont "Machine not idle"` — the SCRIPT sent the jog
before the gateway's broadcast status had caught up with the end of the
previous MDI, and the row never read that reply (the operator's jog button is
gated on the same broadcast state, so it dims until then). The row now waits
for the broadcast to settle and asserts the jog's reply. Its twin, "a stray
jog_stop during the → Zero MDI", failed the same run by the wave-1 mechanism
racing at poll granularity: the stop arrived in the ~30 ms before STAT showed
the MDI executing, the interp-busy guard read IDLE, and the forced MANUAL
aborted the move. Closed by construction instead of by timing: the gateway
tracks the jogs IT started (`_active_jogs`, filled by the four jog handlers);
a `jog_stop` / `jog_stop_multi` for an axis with no active jog is a traced
no-op (`jog.stop_without_jog`), the disarm path stops only active jogs
(`jog.stop_for_client_noop` otherwise — the 2026-09-03 "disarm forces MANUAL
mid-MDI" follow-up closes with it), a verified switch to MDI/AUTO clears the
set (task refuses those while jogging, so success means none is active), and
the abort guard polls STAT fresh. Jogs started by other UIs are not tracked:
the gateway never stops what it did not start; the HAL chain owns motion
safety. Dispatch tests pin the no-op, the MDI clear and the real stop.

**Final build (active-jog tracking, verified mode switch, joint-jog fallback,
`jog.cmd` forensics), 2026-09-05 morning, one boot.** Fingerprint: `ini.z.*`
−2000 / 0.01 at type 0, ±5000 at types 1 and 2, back at type 0. Corpus gate
GREEN, 21/21, worst sim→truth deviation 1.079 mm (g683 tilted run, tol
1.5); records restored. The five TWP checks ALL PASS: `twp_capture_check`
(section F at a G54-at-machine-zero Z−60 — Z−10 put the JOINT above the
ceiling once the 22 mm tool length was added back), `twp_touchoff_check` (on
the current typed-value contract, with the heartbeating one-shot sender),
`twp_touchoff_plane_check`, `twp_reorient_check`, `twp_g683_check`. **Matrix, final build, Z window −2000..0.01: ALL PASS (40 pass, 4 skip)** — the three above-machine-zero rows
SKIP with their reason (unreachable by construction now), every never-lower row, the
held-jog refusal, the release-then-complete, the stray-stop no-op, the TCP-stamped
refusal, and the two soft-limit recovery rows PASS:

```
PASS | Machine | Zero All routes to the mdi touch-off and stamps G54
PASS | Machine | G54 stamp: kins 0, A 0
PASS | Machine | → Home / → G30 gate 'machineFrame' open
PASS | Machine | → Zero gate 'goZero' open
PASS | Machine | Cycle Start gate 'run' open
PASS | Machine | Tool measure / load gate 'machineFrame' open
PASS | Machine | Probe op gate 'machineFrame' open
PASS | Machine | → Zero from BELOW Z0 (G53 Z-60): Z at machine top exactly, X/Y at work zero, A back to the stamp (0)
SKIP | Machine | → Zero from ABOVE Z0
PASS | Machine | → Home from BELOW Z0: Z to machine top, X/Y to machine zero, A 0
SKIP | Machine | → Home from ABOVE Z0
PASS | Machine | → G30 from BELOW Z0: retracts to the top first (max Z seen ~ 0), then lands on #5181..#5183
SKIP | Machine | → G30 from ABOVE Z0
PASS | Machine | #<_abs_z> == machine-frame Z with a 12.5 TLO active; #<_z> == abs - G5x - G92 - TLO
PASS | Machine | Zero All at A=20 stamps A 20
PASS | Machine | → Zero after jogging A away: table returns to A 20 and X/Y read zero (tip on the datum)
PASS | Machine | → Zero while the A jog is HELD: the jog is real (A moving) and → Zero is REFUSED with the reason (mode change while jogging)
PASS | Machine | → Zero after releasing the A jog completes (A 20, X/Y zero)
PASS | Machine | a stray jog_stop during the → Zero MDI does not abort it (A 20, X/Y zero)
SKIP | Machine | Tool measure (M600) run
PASS | TCP     | → Home / → G30 gate 'machineFrame' closed
PASS | TCP     | → Zero gate 'goZero' closed
PASS | TCP     | Cycle Start gate 'run' open
PASS | TCP     | Tool measure / load gate 'machineFrame' closed
PASS | TCP     | Probe op gate 'machineFrame' closed
PASS | TCP     | → Zero refused with a reason naming TCP
PASS | TCP     | tool_change refused backend-side (Machine frame required)
PASS | TCP     | Zero Z at A=0 routes to the mdi touch-off
PASS | TCP     | Zero All at A=0 under TCP stamps G54 with kins 1
PASS | Machine | → Zero in Machine frame refuses a fixture stamped under TCP (numbers are table-frame)
PASS | Machine | Zero All back in the Machine frame re-stamps G54 (kins 0)
PASS | Plane   | Capture defines the plane at the tip (kins 2, G59)
PASS | Plane   | → Home / → G30 gate 'machineFrame' closed
PASS | Plane   | → Zero gate 'goZero' open
PASS | Plane   | Cycle Start gate 'run' open
PASS | Plane   | Tool measure / load gate 'machineFrame' closed
PASS | Plane   | Probe op gate 'machineFrame' closed
PASS | Plane   | Zero Z routes through the plane; DRO reads the entered value
PASS | Plane   | → Zero: retracts along the tool axis to ≥ 25, then X0 Y0 in the plane; rotaries untouched
PASS | Plane   | Cycle Start (G54 under Plane kins — the M2 strand) gate 'run' closed
PASS | Plane   | → Zero (G54 under Plane kins) gate 'goZero' closed
PASS | Plane   | Cycle Start (G59 again) gate 'run' open
PASS | Plane   | Plane: +Z jog (tool axis) runs joint Z past its ceiling; machine stays ON; status reports joints_beyond_limit == ['Z']
PASS | Plane   | Plane: after the fault a UI −Z jog moves the joint back inside (joint mode), the report clears, and MDI works again
```

Owed: the operator's own walk-through (→ Zero from anywhere is a full retraction to the
top; the machine-bounds box is the real window; the banner and joint-mode jog when a
joint is beyond its limit).

## 2026-09-05 (afternoon) — Ledger close: stop-class preemption, the datum-write epoch, refusal reasons in the preview, every TypeScript file type-checked; perf-matrix on 4b7c7be

**Ask:** after the Z-retraction pair the operator asked "any deferred items left? status of
backlog?" and chose the scope "feat/twp ledger only". Verified against this file, the
ledger held five open items plus a set of bounds that were recorded but never formally
closed. Stopping principle as in the backlog program (2026-08-20): every item ends FIXED,
BOUNDED-AT-A-LINE, or CLOSED-WITH-REASON. Commits d449d34, dfe95a2, 9b33428, 90ec279,
220629b, 4b7c7be + this record. Design review before coding changed three things from the
first draft (recorded so they are not re-proposed): FIFO + supersede instead of a priority
queue (a priority queue inverts `jog_cont → jog_stop` into an unbounded jog); a datum-WRITE
epoch instead of a republish counter (g53x_core republishes twice per M530, the second bump
lands after the wait returns — a counter makes the stale adoption certain); a module
attribute instead of a comment marker for refusals (no proof that a comment executed after
a remap's first yield reaches the preview canon).

### 1. Stop-class preemption (d449d34) — FIXED, plus a finding

Filed 2026-09-03: `abort`/`estop` waited behind an in-flight handler (a plane touch-off
holds `_cmd_lock` up to 30 s + 3 s; Capture ≈ 85 s worst case). Now each queued command
runs as its own sub-task; `abort`/`estop` from ANY client cancel every client's in-flight
non-stop handler (`_preempt_inflight`, `ws.command_preempt`; the victim's worker replies
"Preempted by abort", `ws.command_preempted`) and supersede the requesting client's queued
non-stop commands ("Superseded by abort", `ws.command_superseded`). `jog_stop`/
`jog_stop_multi` stay plain FIFO — never reordered ahead of their `jog_cont`, never a
preempt (a stray jog_stop during an MDI is a certified no-op class). Stops and `arm` are
never cancelled (a disarm jog-stops under the lock and flips `client.armed`).

**Finding, verified in the 2.9.4 source (emcmodule.cc:212-231, :1383-1387):** the
binding's `wait_complete()` is a C poll loop that `esleep()`s WITHOUT releasing the GIL —
the file's only `Py_BEGIN_ALLOW_THREADS` pair is `Logger_start`. So `CMD.wait_complete(30)`
on the `to_thread` worker froze the event loop (heartbeat task, status loop) for as long as
the command ran; the `_cmd_blocking` docstring's premise was false for the wait half. It
never showed live because every awaited command completes in ms (M530 Q2 is a zero-length
orient, G10 writes are ms); any awaited command that MOVED would have eaten the 500 ms
watchdog budget. `_cmd_blocking` now waits in 50 ms slices (repeated `wait_complete(t)`
re-polls the same stored serial — N slices ≡ one wait to 10 ms; returns 1/3/−1; the fake
binding's None terminates the loop as "failed", as before): one slice is the most the loop
can be frozen by an awaited command, and a cancel lands after the current slice. The
command write is never interrupted; the lock is held until the thread returns (the
2026-09-03 shield-and-wait contract, still tested).

Also found: `_shutting_down` was never reset at lifespan start — production has one
lifespan, but the in-process test harness opens many, and the flag set by the previous
teardown silently skipped every later disarm jog-stop (found by
`test_arm_is_never_preempted`). Tests: TestPreemption ×4, TestCmdBlockingSlicedWait ×2;
worker file 13/13; command_policy 97 (inline ladder unchanged), dispatch 61, ws_lifecycle,
rfl_guard green. Live (twp_capture_check G): an abort from a SECOND client mid-Capture
replied ok in 72 ms; the capture reply was "Preempted by abort"; `ws.command_preempt`
named the capture (ran 86 ms); G69 recovered the state.

### 2. `twp-datum-seq` — the datum settle keys on M535's write (dfe95a2) — FIXED

Filed 2026-09-03: `_settle_datum_after_m535` keyed on the helper's datum VALUE changing, so
a touch-off landing on the same datum burned the whole 3 s timeout (3089 / 3082 ms
replies). Now M535 (`twp_touchoff`) bumps `twp-helper-comp.twp-datum-seq-in` AFTER
`gui_update_twp` published the datum; the helper's 20 Hz pass reads the `-in` FIRST and
writes `twp-datum-seq` LAST, and the gateway registers `twp_datum_seq` BEFORE the datum
pins (the reader samples extra pins in insertion order) — so a changed seq in a reader
snapshot proves the datum in that snapshot is current. The settle returns on
`datum_seq_advanced` (`twp.datum_settled` with ms/changed), falls back to the value test
with ONE `twp.datum_seq_unavailable` warn when the pin is absent, keeps the timeout warn.
The helper comp is a `cp` copy in the installed config (hand-carried; remap.py loads from
the worktree). Tests: test_twp_settle ×5 (incl. "a moved value with the OLD seq does not
settle"), status_runtime, extra-pins order pinned. Live (twp_capture_check D2): seq +1 per
M535 both directly and through the gateway; a same-datum gateway touch-off replied in
**85 ms** (was 3089); trace `twp.datum_settled changed=false ms=50`, no timeout;
plane check: seq +1 per M535 at A=0 and A=35. The check's first run read the seq out
pin straight after the MDI returned (3 → 3 for a bump that had happened; the helper copies
it ≤50 ms later) — the rows now wait for the pin to move (`halget_moved`).

### 3. Refusal reasons reach the preview (9b33428) — FIXED

Filed 2026-09-04: with a plane defined, a program opening with G68.2 previewed EMPTY with
no reason. Root cause (gcodemodule.cc + interp_return.hh): the preview module's
`CANON_ERROR` is `void CANON_ERROR(const char*, ...) {}` and every remap refusal
`yield INTERP_EXIT` (=1), which `gcode.parse` reports as ≤ MIN_ERROR (3) — a structurally
clean EMPTY success. The refusal that fires is NOT "already defined" (task-gated) but
g682's WCS guard "Must be in G54 to define TWP.": the gateway seeds the preview's active
WCS from the live `g5x_index` (G59 while a plane is active). The preview is therefore
CORRECT — task refuses the same line — only silent. Now `_canon_error(self, msg)` replaces
the 30 refusal-path `CANON_ERROR` calls (yields untouched, task byte-identical: corpus
GREEN, goldens CLEAN); in preview it records the first refusal on the module
(`webui_preview_refusal`, cleared by `webui_preview_reset`); the worker re-fetches the
module AFTER the parse (a worker's first parse imports it during `gcode.parse`), ships the
conditional key `parse_refused` and the `__REFUSED__` stderr twin (`gcode.parse_refused`
trace); the client's `previewRefusal` feeds a warn banner ("Preview stopped — <msg> (line
N) — the preview runs from the machine's live state…") and a "Parse" stats row;
`preview_gate` refuses to write a golden for a refused payload.

Line attribution, measured: `self.sequence_number` reads **0** inside a remap and
`self.linetext` is **empty** in preview, and the canon never fires `next_line` for a remap
trigger line (W4) — so no deterministic line exists at the refusal. `refusal_payload`
therefore uses the UNIQUE-site rule the sub-caller attribution uses: inside a marked sub
span → the span's verified caller line (a G53.x refusal reports the g533remap.ngc wrapper
line as `sub_line`); outside → the one main-file line matching the trigger text, else the
one line carrying the G-word the message opens with ("G68.2 ERROR: …"); zero or several
candidates → `line: null`, never a guess. Proven through the REAL worker against the
running sim: G59-seeded parse → `parse_refused {line 1, "Must be in G54"}`, zero motion,
no `parse_error`; G54-seeded → motion, no key. Live (twp_capture_check C2/F2): loaded
through the gateway under the active plane the payload carried the refusal and the trace
`gcode.parse_refused`; after G69 the same file parsed with motion. Tests: TestRefusalPayload
×8, `__REFUSED__`/`__PARTIAL__` trace tests (the latter had never been tested), bulkData
`previewRefusal`, the export surface. Bound (recorded): a refusal on a line that appears
more than once in the program is reported without a line — the message still names the
command.

### 4. Every TypeScript file is type-checked (90ec279 + 220629b) — FIXED

Filed 2026-09-05: six `src/**/*.test.ts` files (node:fs) were excluded from `vue-tsc -b`
and type-checked nowhere; one entry was stale (`machineDmu160p.test.ts`, deleted in
5a5a86e); `e2e/*.ts` and `scripts/simDump.ts` were in no project at all, and `eslint`
carries no type-aware rules (it even disables no-unused-vars "because vue-tsc catches
it"). `tsconfig.test.json` (node types + DOM lib + vite/client, the app's strict flags,
noEmit) now carries the five node-side tests, the guard, `scripts/simDump.ts`, `e2e/**`
and the window shims; referenced from `tsconfig.json`, so `npm run build` and CI cover
it. The first `vue-tsc` run over the new project found **9 errors, all declaration-level**
(no `@types/ws` — added as a devDependency; `window.__viewerDiag`/`__viewerLeakProbe`
undeclared outside `src/shims.d.ts`; `import.meta.hot` without vite/client types) and no
code defects. `src/tsconfigCoverage.test.ts` keeps the app-exclude and test-include lists
in step (every node-side test in both, every exclude entry exists and is node-side,
includes resolve, all three references present) — its own first run found its bug: a
block-comment stripper ate the `/**/` inside the `e2e/**/*.ts` glob (whole-line comments
only now). Down-time gates on the result: `npm run build` (three projects) OK, lint +
scoped-CSS audit OK, vitest 44 files / 633, playwright 16, gateway pytest 691 + 11 subtests.

### 5. Perf-matrix on 4b7c7be (gateway pid 164181, fresh boot) — done

Preconditions held: pristine latch (`fault-out FALSE`), identity kins + G54 restored by
hand first (the last corpus program leaves TOOL kins — the 09-03 30 s / 225 MB numbers were
a kins-2-labelled 46 MB payload), armed keeper for the run, `LCNC_INI_FILE` pointed at
the TWP INI (the harness's default is the 3-axis sim and it would read the wrong token
silently — noted in the plan, worth a harness assertion one day).

```
scenario             lag windows (n / max / dominant)          RSS kB              direct
idle_baseline        0                      (was 1 / 81 ms)    79544→79552
fanout               0                                         79552→80616
reconnect_storm      0                                         80616→80756
upload_during_stream 0                                         80756→84184
save_during_stream   0                                         84184→84332
fusion_near_limit    2 / 62.5 ms / ws_send_measured.send_done  84332→128788        (was 1 / 123 ms)
rss_gc_watch         0                                         128788→128796       growth 8 kB
preview_publish      0                                         128796→183872       delivered, wait 23.5 s (was 30.0 s / 225 MB)
sigstop_trip         2 / 875 ms / ws_send_measured.send_done   183872→183876       latch FALSE→TRUE→FALSE, sticky_ok, recovered_ok
```
No `safety.hb_stall_disarmed`; the only safety events are the harness's own
arm/disarm/trip/ack. The sub-100 ms windows are the known VM-scheduling noise; the 875 ms
window IS the SIGSTOP. RSS and publish time are back in band with the parse identity-labelled.

### 6. Bounds closed with a reason

| Bound | Closed as |
|---|---|
| Bundled toolsetter/probe routines keep a bare `G53 G0 Z0` retract (`tool_touch_off.ngc`, `toolsetter_wco.ngc`, `probe_spindle_nose.ngc`, `surface_scan.ngc`) | LABELED: the upstream idiom assumes machine Z0 = top of travel — LinuxCNC's own convention, true on every shipped config (3-axis sim MAX_LIMIT 0.10, TWP sim 0.01). Stated in CLAUDE.md and the README's config notes: "machine Z0 must be the top of travel for the bundled routines". |
| Preview of a user program that calls the guarded subs may take the other `#<_abs_z>` branch | CLOSED: cosmetic — one rapid differs; the retract target is the same. |
| A +Z jog under TCP/TOOL can run joint Z past its ceiling | CLOSED by design: certified by the matrix Plane rows; the joint-mode fallback + banner is the recovery. |
| The program-zero stamp records A only (xyzac draws "· machine") | CLOSED with label: trsrn is the only TWP model; the xyzac case is visibly labelled. |
| Big-file parse 28 s under a kins-2 seed | CLOSED: off-loop, correct labelling; vectorization only on demand. |
| Stage-3 servo-rate plane tracking | CLOSED 2026-08-29 (retracted): TCP mode IS the tracking; mode-2 table-aware kins rejected (breaks TLO). |
| "Frontend heavy gates / gateway restart owed" lines in the 09-02..09-04 entries | Superseded by wave 2's down-time gates + restart (2026-09-05) and by this entry's gates. |

**Live acceptance on the fresh boot (all on 4b7c7be):** postgui lift fingerprint (identity
−2000/0.01, TCP/TOOL ±5000, back to identity); five TWP checks ALL PASS
(capture 55 rows incl. C2/D2/F2/G, touchoff, touchoff_plane with the seq rows, reorient,
g683); buttons matrix ALL PASS (40 pass, 4 skip); preview gate CLEAN; corpus GREEN 11/11
(worst 1.075 within its 1.5 tol); perf-matrix above. Corpus run records restored, not
committed.

**Owed:** the operator's own walk-through (unchanged list: → Zero full retraction, the real
bounds box, the beyond-limit banner + joint-mode jog, plus now the "Preview stopped"
banner on a G68.2 program loaded under an active plane and an abort mid-Capture answering
at once). Nothing else is open on this branch's ledger.

## 2026-09-05 (evening) — Zeroing on a 1.18 M-line program: re-parse cancel-and-restart, parse speed-ups, the wait made visible, viewer hitches removed

**Ask:** "in machine mode now, I press Zero All, the huge perf matrix takes a very long time
to move to G54; in plane mode as well; no indication that the program is not shown at the
correct position; parsing of the sim takes an unreasonable amount of time for such a large
program — any ways to speed both up?", then "in machine mode it does take a very long time
as well", then "also the 3D viewer window sometimes lags a bit when rotating or zooming".
Scope: the seven items below, on feat/twp. Commits 345320c, 94a02e6, 3c37186, 692f5c6
+ this record.

### Findings that set the design (trace + offline measurements, before any code)

- **Every touch-off waited behind a parse that was already running.** All 14 recent
  touch-offs in the trace (machine and plane frame) landed while a parse ran — the
  rotary-drift parse from → Zero, the kins parse from leaving Plane mode, or the
  previous zero — and their offsets reached the preview 41 to 167 s later (machine frame
  41–78 s). The drift edges were gated on `not refresh_running`, so the touch-off's edge
  was not even evaluated until that parse published, then queued a second full parse
  behind it. One zero = one queued parse + one full parse. The scheduler was single-flight
  with no cancel and no queue-jump.
- **Where a parse went** (cProfile on the same program; proportions, cProfile inflates
  Python-call-heavy code ~2×): three per-line text passes re-stripped comments character
  by character (~half of the machine-frame parse); the interpreter phase a quarter, of
  which 60 % was the canon snapshotting the full WCS basis with 19 attribute reads per
  segment; plane mode added 2.36 M pure-Python trsrn inverse solves (~40 % of the 46 s).
  The interpreter's C side (~5 s) is the floor.
- **The flat 60 s worker timeout** sat 14 s above the plane-mode parse: a slightly larger
  program would have silently stopped previewing (`gcode.parse_timeout`, nothing else).
- **No indication:** the gateway only traced `refresh_scheduled`/`spawn_start`; the
  viewer's HUD chip "Preview uses older offsets" lit because the offsets differed, not
  because a refresh ran, and never said how long.
- **The viewer lag.** (Corrected the same evening, see the post-wave note: the
  `frames`/`gap` fields of `browser.viewer.perf` count STATUS frames applied, not
  rendered frames — the "~30 Hz frame loop" first read here was the 30 Hz status
  cadence; the Mac's render loop runs 35–56 fps with the big program loaded.) With
  the big program half of all interactive windows carried a ~100 ms hitch and one in twenty a >1 s freeze (gap_max p50 105 vs
  52 ms, p95 1238 vs 218 ms). Headless on the same payload: four per-line Map/Set
  structures with 1.18 M entries each (~4.7 M heap objects) made a full GC 110–140 ms vs
  8 ms empty; the 1.18 M-entry line map was structured-cloned across the worker boundary
  on every publish (0.9 s); every touch-off copied ~150 MB of typed arrays on the main
  thread. The VM-local Firefox tab (no GPU acceleration) is a separate 12 fps story.
- The client chain itself is not the wait: decode 0.1 s (the wire is already
  binary-flat msgpack), scrub track 0.4 s, part-frame transform 1.1 s on the VM.

### 1. Parse speed-ups (345320c)

`strip_gcode_comments` returns a line without `(`/`;` as-is (nearly every CAM line —
the loop rebuilt it unchanged). `PreviewCanon` snapshots the WCS basis only when one of
the three `Translated` offset setters ran (`_wcs_dirty`); same `wcs_events` by
construction — the interpreter never writes the offset attributes directly.
`check_limit_violations` / `check_limit_violations_trsrn` are numpy over every
rotary-subdivided sample with a vectorized inverse twin (`_trsrn_inverse_np`, same
expression order as the scalar, agrees to the ULP) and `reduceat` extremes; only the
violating segments go through Python in segment order, so the per-(line, axis) worst
record resolves identically. The scalar loops stay as `_*_scalar` oracle twins pinned by
`TestVectorizedLimitChecks` (randomized: both kins types, frames, frameless type-2,
unknown/partial starts, None TLO, one-sided bounds, both unit scales, the report cap).
Preview goldens CLEAN and the corpus green on the new worker = byte-identical output.

| parse of perfmatrix-big.ngc (1.18 M lines) | before | after |
|---|---|---|
| cProfile, identity seed | 56 s | 20 s |
| cProfile, plane seed | 91 s | 26 s |
| interpreter phase (cProfile) | 14 s | 4 s |
| live, identity, quiet VM (worker+gzip) | 23 s | 15.3 s (restart parse) / 20.8–21.5 s while the VM-local Firefox tab decoded the previous publish |
| live, identity, VM tab decoding the previous publish | 33–44 s | 23.5 s |
| live, plane (TOOL kins) | 44–46 s | 30.9 s publish (worker 28.4 s, interpreter 6.4 s, VM tab decoding) |

What remains in a parse (identity, real time ≈ 10 s on a quiet VM): the interpreter's C
side ~3 s, the canon callbacks ~1 s, the two regex passes (`wcs_rewrite_targets`,
`classify_motion_lines`) ~2 s, the per-point extraction loops ~1.5 s, array building
~1 s, the limit check ~1 s. BOUNDED AT A LINE: sharing the stripped lines across the
three passes and vectorizing the extraction would take another ~3 s; on demand.

### 2. Cancel-and-restart, file-scaled timeout, `preview_refresh` (94a02e6, 692f5c6)

`BulkPipeline.inflight` = the running parse's input snapshot (rotary seed, kins seed,
flat WCS offsets, file + mtime, reason, expected). The poll loop evaluates the drift
edges against it while a parse runs (`inflight_stale_reason`, pure: same evaluators,
order and settle guards as the post-publish edges; TLO not in flight); a hit
`cancel_inflight`s the worker — SIGTERM (measured offline: inside `gcode.parse` the
handler's SystemExit becomes `interp_error` → exit 3 in 35–117 ms with the temp dir
removed; in the post-processing exit 143), SIGKILL fallback after 2 s, idempotent per
parse — and `reparse_pending` restarts it under the specific edge. A drift parse is now
scheduled under its edge (`wcsoff:G54:x`, `rotary:A`, `kins:type`) instead of "drift".
Timeout `max(60 s, 3× expected)`, expected = the last measured publish of that path else
1.2 ms/byte. The status envelope carries `preview_refresh` {reason, file, expected_ms,
started_ms, queued, superseded} while a parse runs.

**Live catch on the first acceptance run (692f5c6):** `file_changed` stays true until a
parse PUBLISHES, and the new branch cancelled whenever a parse was running — every load
parse died 33 ms after its spawn, forever, and no preview was delivered. Now
`preview_file_edge_action` (pure, tested) leaves a running parse for the current
file+mtime alone; another file/mtime or an operator Reparse supersedes it.

**Acceptance (fresh boot, gateway pid 435747, `wave3_live_check.py`):** load the big
program; 3 s in, touch off X → the running parse superseded at 6.1 s
(`gcode.reparse_superseded wcsoff:G54:x`, `gcode.parse_cancelled` within 300 ms), ONE restart
scheduled under `wcsoff:G54:x`, `preview_refresh` on the wire named it with
`superseded: 1`, the publish landed 18.5–18.7 s after the touch-off (restart parse 15.3–15.4 s
worker+gzip; three runs), and the field cleared. Then an idle touch-off: one `reparse_wcsoff_drift`,
one parse, nothing superseded, published 25.4–27.2 s after the touch-off (parse 23.1–23.7 s while
the VM-local tab decoded the previous publish; three runs). During the TWP checks the edges
superseded each other exactly as designed (a kins switch every ~2 s → each parse
cancelled by the next). Two of eight cancels exited by signal 2 (rc −2) instead of
code 3: the traced stderr tail shows a `KeyboardInterrupt` raised at the first Python
line AFTER `gcode.parse` returned (a SIGTERM that lands in the interpreter's tail is
re-signalled as SIGINT — the 2.9.4 rs274ngc sources carry `signal(SIGINT, clean)` /
`pthread_kill(id, SIGINT)`); the `finally` still removed the temp dir and the exit came
within 300 ms. BOUNDED: the acceptance accepts exit 3 / 143 / −15 / −2 with a 1.5 s
exit bound; the mechanism is not chased further.

### 3. Client: typed line index, resident part-frame payload, banner + mute (3c37186)

`viewer/lineIndex.ts`: line → first/last point index (+ cum at the first point) as
direct-indexed typed arrays, transferable, zero heap objects; replaces
`ScrubTrack.lineCum/lineSpan`, `ViewerGcode.feedLineMap` and the `mainLinesTrusted`
Set (now a `Uint8Array` mask); same semantics (line 0 indexed like `buildLineMap`, cum
never mapped for 0); unit-tested; every consumer and their tests moved.
`partFrameWorker` keeps the streams RESIDENT (one `load` per program, small `transform`
per WCS/tool/table change, `needPayload` → re-send). `statusStore.previewRefresh` with a
locally ticked elapsed clock and `previewRefreshLabel`; App.vue banner "Preview
re-parsing after touch-off (G54 X) — big.ngc · 0:07 of ~0:33" with a progress track
that never reaches 100 % on its own; the same chip in the viewer HUD; the drawn toolpath
MUTED (`toolpathController.setStale`, `--opacity-disabled`) while a parse runs or the
payload's offsets/tool length are known stale.

### 4. Gates

Heavy gates at the suite stop: `npm run build` (three projects, 0 TS errors), lint,
vitest 642/45 files, playwright 16, pytest 710 passed, 11 subtests passed in 22.07s. Live on the fresh boot: postgui
fingerprint (ini.z −2000/0.01 identity, ±5000 under TCP/TOOL), preview goldens CLEAN,
five TWP checks ALL PASS, buttons matrix ALL PASS (40 pass, 4 skip), corpus GREEN 11/11 (per-program tolerances met, plane invariants 0.0 deg / 0.0000 mm),
perf-matrix on 692f5c6 (gateway pid 435747, artifact
`runlogs/perf-matrix/20260905T165605Z-692f5c6.json`): zero lag windows in idle, fanout,
reconnect storm, upload/save during stream and the RSS watch; `fusion_near_limit` one
128 ms `reader_recv.readline` window (the known VM idle-noise class; 4b7c7be had two
62 ms `send_done` windows); `sigstop_trip` two windows ≤ 890 ms in the scenario that
SIGSTOPs the gateway on purpose (4b7c7be: two ≤ 875 ms), latch pristine, sticky and
recovered, no heartbeat-stall disarms; `preview_publish` delivered in 20.0 s (publish
21.3 s, 30.7 MB identity-labelled; 4b7c7be: 23.5 s / 22.9 s). RSS: this run started at
307 MB after ~10 big-file publishes in the same gateway session (4b7c7be started fresh
at 129 MB); the watch window shows −13.6 MB and the publish 294 → 314 MB — the
comparison baseline differs, no growth inside the run.

### Owed / closed

- Operator walk-through: Zero All on the big program in Machine frame — the banner
  with the countdown, the muted path, the path landing in ~15–25 s; the same in Plane
  frame; rotate/zoom the viewer with the big program loaded (the ~100 ms hitches should
  be gone; what remains is in the post-wave note).
- RETRACTED (same evening): "the viewer's 30 fps ceiling is Firefox on that Mac" — a
  misread metric (status cadence, not render rate); the interaction stutter with the
  big program is OPEN, see the post-wave note. The VM-local Firefox tab's 12 fps —
  software GL — stands.
- BOUNDED: remaining parse budget (item 1); the rc −2 cancel exit (item 2; one more
  occurrence in the operator's session carried its stderr: `KeyboardInterrupt` inside
  `check_limit_violations` — the interpreter's SIGINT re-signal landing in the
  post-processing pass; harmless, 274 ms).

### Post-wave note (same evening) — the operator's two follow-up questions

**"When moving A/B/C it takes about 20 s; X/Y/Z is fast now — what is different?"**
The rotary pose is an INPUT to the parse (the `__ABCSEED__` seed: every segment whose
rotary the program does not command holds the parse-time pose), so a rotary jog, or a
Zero All that writes rotary offsets, can only be honoured by re-running the
interpreter — nothing on the client can re-derive it, and the project rule forbids
re-deriving interp semantics. Trace of the operator's session (gateway pid 435747):
`jog_cont A` at t=2035.9 s → `gcode.reparse_rotary_drift rotary:A` at 2038.95 (the
2 s settle guard + the drift-gate debounce) → `gcode.publish` at 2062.1 (23.1 s
worker+gzip); `rotary:BC`: C jog at 2160.4 → drift 2163.4 → publish 2188.6 (25.2 s).
The payload also grows once the seed is non-zero: 30.7 → 44.8 MB (`feed_abc` ships,
6D decimation), so the Mac's decode + geometry rebuild grows with it (~2–4 s). An
X/Y/Z touch-off is a pure offset change: the client re-poses the cached geometry
through the part-frame worker in ~1 s (per-epoch WCS terms), and the same-length
re-parse (20.6–24.2 s in the trace, `wcsoff:G54:x/y/z`) runs behind it for the
per-line soft-limit marks only. Levers left for the rotary case are small: the settle
guard (2 s → 1 s), the bounded ~3 s parse budget, the client rebuild. NOTED, not
changed: in the plain X/Y/Z case the drawn path is exact from the client re-pose and
only the limit marks are stale, so the wave's path MUTE is over-cautious there (it is
right for rotary-offset and rotary-pose changes, where the re-posed path IS wrong
until the re-parse lands); muting the marks alone in that case is a small rule change
if the operator wants it.

**"The 3D viewer is still laggy with the big program loaded; fluent when unloaded."**
`browser.viewer.perf` re-read with the right semantics: `frames` = status frames
applied (30 Hz active; 5 Hz at the adaptive idle poll after a manual-mode jog — the
"15–20 frames / 200 ms gaps" windows are that, not lag), `renders` = rendered
frames. Mac (Firefox 154, host 192.168.64.4), continuous-interaction windows (≥100
renders / 3 s): loaded 34–56 fps, unloaded 46 fps — the render loop is not slower
with the program loaded, and the CPU-side render call stays ≤2 ms. What differs is
the frame-gap tail: the loaded rotate windows at 30 Hz status (t=2203–2230) show
p95 49–99 ms and max 69–119 ms; the unloaded rotate window right after (t=2236) p95
34, max 50 — a few-percent micro-stutter, not a low frame rate. With the main-thread
cost accounted for (render ≤2 ms, applyState ≤3 ms, no pointer raycast, no per-frame
O(program) work — this payload has one WCS epoch, zero violations, no tool changes),
the stall sits where the telemetry cannot see: the GPU/compositor presenting a
1.18 M-segment MSAA draw at Retina resolution (Firefox's out-of-process WebGL; worse
while the path is drawn TRANSPARENT by the mute — the muted rotate windows ran ~30
fps vs ~50 un-muted), or GC. OPEN. Next: (1) a discriminator in `viewerPerf` — RAF
cadence separate from status cadence, a 0 ms timer probe (late = main thread
blocked) and a WebGL2 fence polled across frames (GPU frames behind); (2) then either
an interaction LOD (a coarse index buffer while OrbitControls is active, the full
path on `end`) plus mute-by-colour instead of alpha, or the GC route — whichever the
probe names.

**Probe SHIPPED (2026-09-09, feat/twp):** `viewerPerf.ts` now emits, per 3 s window
with activity: `raf_ticks` / `raf_gap_p50|p95|max_ms` / `raf_pauses` — the render
loop's own cadence (`frames` / `gap_*` stay the STATUS cadence, documented as such in
the file header); `mt_probes` / `mt_late_p95|max_ms` / `mt_blocks` — an 8 ms
self-rescheduling timer whose lateness is the time the main thread was busy past its
due time (GC, a long task, a synchronous WebGL stall; > 20 ms counts as a block;
hidden-tab samples skipped, both clocks re-anchored on visibility change); and, on a
WebGL2 context only (absent otherwise, not zero), `gpu_fences` / `gpu_behind_p95|max`
(RAF ticks from a frame's submit to the first tick that saw its fence complete — 1 is
the floor, 2+ means the GPU trails the draw) / `gpu_done_p95|max_ms` / `gpu_dropped`
(renders past the 8-pending cap + fences abandoned after 10 s = lost context).
Reading rule for a rotate window: `raf_gap_p95` high + `mt_blocks` ≈ 0 +
`gpu_behind` ≥ 2 → the draw is the cost (interaction LOD + mute-by-colour);
`mt_blocks` > 0 with `mt_late_max` ≈ the RAF gap → the main thread (GC or a task);
neither → the compositor/display. Unit-tested (`viewerPerf.test.ts`, 11 cases with a
fake WebGL2 context: cadences, pause vs stall, probe lateness and hidden re-anchor,
fence ticks-behind, cap, stale drop, teardown); type-checked on a niced subset
(`tsc --noEmit -p` over the two files under the app's strict flags) and served
through Vite's HMR on the running suite — the full `vue-tsc -b` / vitest / playwright
gates are OWED at the next suite stop, and the first Mac reading is OWED (reload the
tab, rotate/zoom with the big program loaded, read `browser.viewer.perf`).

**First Mac reading (2026-09-09, same evening): CLEAN.** Operator rotated and zoomed
perfmatrix-big.ngc (1.18 M segments) for ~60 s, most windows rendering every tick
(180 renders / 180 ticks per 3 s window = 60 fps), and reported "now it was smooth".
The probes agree: RAF gaps p50 17 / p95 18 / max 18–19 ms (one window max 37 ms);
main-thread lateness p95 5–8 ms, max 7–12 ms, 0 blocks (one window: 2 blocks, 35 ms
max — a re-parse publish landing); GPU 1–2 ticks behind, completion p95 17–33 ms, max
33–34 ms (one 44 ms); status cadence 30 Hz, render submit ≤4 ms. With the path drawn
OPAQUE and no parse running, the big program renders at the display rate on this Mac —
the viewer itself is not the lag. The 09-05 "laggy" windows all overlapped a running
re-parse (touch-offs, rotary jogs) with the path drawn TRANSPARENT by the mute; that
phase is the one still unmeasured — OWED: rotate during a touch-off countdown (banner
on, path muted) and read `gpu_behind`/`gpu_done` for that window; if the GPU trails
there, mute by colour (opaque, mixed toward the background) instead of alpha.

**Muted-phase reading (same evening): the mute WAS the cost.** Operator touched off
and rotated through the 27 s re-parse countdown (path drawn at alpha 0.4). Windows
during the parse vs the opaque rotate minutes earlier: RAF gap p95 21–30 ms, max
30–59 ms (opaque: 18 / 18–19); GPU behind p95 2–3 ticks, max 3, completion p95
34–63 ms, max 47–85 ms (opaque: 1–2 ticks, 17–33 / 33–34 ms); main-thread lateness
p95 11–20 ms, max 20–37 ms, up to 7 blocks per window (opaque: 5–8 / 7–12 / 0) —
part of that is the fence poll itself waiting on a busy GPU process
(`getSyncParameter` is a synchronous IPC under Firefox's remote WebGL), so the GPU
rows are the clean signal. The publish landing showed as one 85 ms RAF gap / 102 ms
block / 32 ms render submit — the geometry rebuild, one-shot, expected. FIX (same
commit): the mute is now an OPAQUE colour mix toward the scene background at the
`--opacity-disabled` ratio (`_applyStale` writes `material.color = bg.lerp(base, k)`
with the base colours tracked per stream so `setColors` composes; the theme watch
re-mixes on a background change; `sceneBackground` is a required controller dep —
no fallback branch). No `transparent`, no blending, same visual meaning. Verification
owed: the operator's next rotate during a countdown should read like the opaque rows.

**Sweep-flagged reading (2026-09-10, dd32835 context flags): ROOT CAUSE = the collision
sweep.** The operator's next sample (touch-off, rotate through the countdown and on
after the publish, "still slow after re-parsing"): every slow window carried
`sweep_busy: true`; the windows before the first touch-off, with no sweep running,
were clean (GPU 1 tick behind, 18 ms). The sweep rows say why: on perfmatrix-big
(1.18 M points, 10 bodies) NO sweep has ever completed — it starts on load/publish and
RESTARTS on every touch-off (a WCS change cancels and re-schedules it), and was
cancelled at 4.0 s / 15.8 s / 78.4 s having covered 0.04 % / 0.20 % / 0.98 % of the
track: a full sweep at that rate is ~2 h (the 60 k sample budget only caps the step at
EXPLORE from then on; the hard backstop is 240 k samples; per-sample cost — every
pair's BVH distance query against the trsrn meshes — is the number to profile). While
it runs, the Mac's GPU completion goes 18 → 95–123 ms p95 (max 184), the RAF p95 to
32–65 ms, with the main thread clean (max 6–8 ms, 0 blocks): a busy worker is off the
main thread but not off the machine — Firefox's WebGL host starves. The alpha mute
(6410501) was a real but secondary cost; the part-frame transform shows the same
signature for its ~1 s (`pf_pending`). The 09-05 "laggy when rotating" windows all sat
after touch-offs and rotary jogs — i.e. inside restarted sweeps. OPEN, decision owed
to the operator (a contract change on the sweep): (1) a wall-clock budget with an
honest `truncated` result — covered fraction in the ScrubBar caveat, "never truncates"
becomes "never truncates silently"; (2) no restart storm — a program whose last sweep
was truncated below a threshold is not re-swept automatically on a WCS change, the
chip offers a manual run; (3) a chunked, message-driven worker so a cancel lands
without terminate + BVH rebuild and the collision model stays resident across sweeps;
(4) profile the per-sample cost before touching step sizes.

## 2026-09-10 — Collision sweep: 2 h → 31 s on the big program, bounded, honest, never in the operator's way

**Ask:** "go" on the four-item plan above.

**Profile first (headless, the gateway's cached payload of perfmatrix-big + the real
trsrn STLs, niced VM core):** 1,179,964 points, 109.8 m of path, 11 bodies of only
1,236 triangles, 45 pairs, BVH build 8 ms. The sweep ran 351 samples/s at 2.85 ms per
sample and covered 0.28 % in 20 s (implied 119 min). The cost was not the meshes: the
conservative-advancement certificates were RESET at every chunk boundary ("V changes
per chunk, so certificates never carry"), and this program's segments are 0.09 mm long —
so every 0.09 mm re-queried all 45 pairs. `done` counted one sample per segment; the
two chunk-endpoint poses and 45 BVH queries per segment were the 2.85 ms.

**Fix 1 — carried clearance certificates (collision.ts).** A query leaves a pair with
clearance d − margin; a chunk can consume at most V × Lc of it (V is the per-chunk
relative-speed bound the sweep already computes). The remainder now carries into the
next chunk, re-expressed in that chunk's V (`clear[]`/`sQ[]`; decremented per chunk by
V × (s1 − sQ)); a pair whose clearance outlasts the chunk is never queried in it. Same
guarantee, summed piecewise. Pairs INSIDE the margin keep their absolute EXPLORE
re-probe cadence across chunks, but are still sampled at least once on every LINE they
stay in contact with (`qLine[]`) — the through-contact test caught the version that
skipped a short line's continuation record. Result on the same program: 82,435
samples/s, 0.01 ms/sample, the WHOLE track swept in 31 s (2.56 M samples), certified,
not coarsened. The 60 k sample budget (sized for ~1 ms samples) then truncated it at
9 % in 3 s — raised to 4 M as a pure runaway backstop; the wall-clock budget is the
operative bound now. All 43 collision cases (graze, rotary lever, bulge, cutting
semantics, refinement windows) + kinsBulge unchanged and green.

**Fix 2 — the sweep is a resumable iterator with a wall-clock budget.**
`sweepCollisionsIter` yields progress at checkpoints (before the first segment, every
16 segments, every 512 samples, once at the end); `next(true)` aborts; `sweepCollisions`
drives it to completion for tests and gates. `opts.maxMs` stops the sweep at a
checkpoint with `truncated: {covered, reason: "time"}`; the hard sample backstop, which
used to `break outer` SILENTLY, now says `reason: "samples"`. `opts.clock` lets the
caller supply the budget's clock. ScrubBar: a truncated sweep with no hits reads
"no clash in N % swept" (warn), never "clear"; the caveat `*` names the budget and the
covered fraction. Tests: time budget, sample backstop, completed = null, iterator ≡
sync, abort semantics, caller clock (frozen → never truncates; racing → truncates).

**Fix 3 — message-driven worker, resident model, pause on interaction.**
`sweepPump.runSweepSlice` (pure, 3 tests) drives the iterator for 40 ms slices with a
`setTimeout(0)` between them, so the worker reads `{cancel}`, `{pause}`, `{resume}`
and superseding requests between slices — a cancel no longer terminates the worker
and rebuilds the BVHs. The collision model stays RESIDENT under a `modelKey` (loaded
parts + placement + unit scale + tool dims); ThreeViewer sends the STL copies only when
the key changes, and a worker that lacks the model answers `needBodies` (re-sent once;
twice = loud failure). OrbitControls `start`/`end` pause/resume a running sweep, a sweep
posted mid-drag starts paused, and the budget runs on an ACTIVE-time clock (paused
time stands still); a pause with no resume for 30 s resumes by itself.

**Fix 4 — no restart storm.** Auto sweeps run with `SWEEP_AUTO_BUDGET_MS`. If this
program's auto sweep truncated, WCS/tool changes do NOT re-run it (they would truncate
again and own the machine for another budget): ThreeViewer sets `collisionSkipped`
{covered, budget}, traces `collision.sweep_declined`, and ScrubBar shows "check
declined — N % in 60 s" with a Check button that runs the manual budget
(`SWEEP_MANUAL_BUDGET_MS`). A new program resets it. Telemetry rows
`collision.sweep_start/done/cancelled/declined` carry budget, covered fraction and
reason. Budgets, set from the Mac's first rows: the hot-loaded build's first sweeps
ran 1.26 M / 1.16 M samples in 20 s (~63 k samples/s — slower than the niced VM's
82 k: SpiderMonkey vs V8, or an Intel Mac), i.e. the whole program needs ~40 s there,
and a 20 s auto budget cut it at ~50 %. Since the sweep pauses under camera
interaction and the budget counts active time only, a long auto budget no longer
costs the operator anything while rotating: auto 60 s, manual 300 s.

**2026-09-11 operator reading of the new build:** both full sweeps completed (54 s and
37 s, 2.57 M samples, certified, 0 hits) and the progress froze while the operator
rotated (the pause works). "Still somewhat laggy even after parsing — at every zoom
level, also when rotating." Interaction windows of the last two hours grouped by what
else was running (GPU completion p95, median / p90 over windows):

| VM parsing | browser sweep | n | gpu_done p95 | behind | RAF p95 |
|---|---|---|---|---|---|
| no | no | 9 | 48 / 56 ms | 2 | 18 / 31 ms |
| yes | no | 6 | 72 / 79 ms | 3 | 22 / 39 ms |
| no | yes (pausing) | 28 | 34 / 77 ms | 2 | 18 / 40 ms |
| yes | yes | 7 | 117 / 121 ms | 3 | 46 / 53 ms |

Two findings. (1) The VM's own parse (10–12 s per touch-off, one VM core at 100 %
plus gzip) lags the Mac's frames by itself — the VM shares the Mac's cores, and the
"GPU behind" fence also measures Firefox's out-of-process WebGL host being starved,
not only GPU time. (2) With nothing running, half the windows still sat at 48–80 ms:
the clean floor is ~18 ms per frame for 2 × 1.18 M segments (the base line plus the
outside-bounds overlay drawn over the whole path, both at Retina resolution with
MSAA) — one frame of budget with no headroom, so any transient host load tips it
over, at any zoom. There is NO culling or LOD: Three culls whole objects only, and a
sub-pixel segment still costs its vertices and a fragment. The operator's colour
observation ("yellow from afar, yellow/magenta mixed up close") was the dashed
overlay's 5 mm dash period going sub-pixel at distance — not culling. DONE (same
day, operator's call): the overlay is plain opaque yellow (`LineBasicMaterial`, no
dash-distance array — 1.18 M floats built on the main thread per rebuild — no
blending). OPEN, proposed: a display LOD (a tolerance-decimated draw copy of the
path — the 0.09 mm segments carry no visible detail — with the full data kept for
scrub/highlight/sweep), spatial chunks so frustum culling drops off-screen ranges
when zoomed in, and the overlay as a single pass; the aim is headroom, not a new
floor.

**Gates (suite live — single niced files only):** collision 43 + sweepPump 3 +
kinsBulge 8 = 54 green; `tsc --noEmit -p` over collision.ts / collisionWorker.ts /
sweepPump.ts + tests under the app's strict flags clean; Vite compiles ThreeViewer.vue,
ScrubBar.vue and the worker; hot-loaded on the running suite. OWED at the next suite
stop: `npm run build` (vue-tsc over the .vue changes), full vitest incl. the trsrn
envelope gate (300 s sweeps — deliberately not run niced next to the live HAL chain),
playwright. OWED from the operator: touch off on the big program and rotate through the
countdown and after the publish — the sweep should pause under the pointer, finish in
~15–20 s of active time on the Mac, and the perf rows should read like the opaque
rotate; a second touch-off then either re-sweeps (finished within budget) or shows
"check declined".


## 2026-09-12 — Rotary decoupling + viewer headroom: the rotary boundary on the wire, a room-fixed prefix, chunked draw with a gated overlay, display LOD

**Asks (operator, 2026-09-11, in order).** "Why, all of a sudden in machine mode,
when I rotate A after a touch-off does the toolpath jump back to the touch-off
position in absolute coordinates after parsing?" → "Is it not possible to decouple
it from A in machine mode?" → "Is this a superior way of doing it?" → "Let's plan
this, and also the performance improvements. Is there a way to involve the GPU
more? Also for the BVH collision?" Scope chosen via the plan questions: boundary +
display split (the live-rotary substitution into the track is a follow-on);
headroom = overlay gating + spatial chunks + display LOD (the orbit pixel-ratio
lever and the backplot upload fix declined); the sweep stays on the CPU
(assessment only, shards recorded).

**The jump was correct, and it looked new for a recorded reason.** Under identity
kins G54 is a fixed point in the room: the program goes to `G54 + words`
whatever A is. Every vertex was baked into the TABLE frame at the parse-time
rotary pose (the interpreter is seeded with the live A/B/C; segments the program
never rotates inherit it), so an A jog carried the path along with the table
until the rotary drift edge's reparse re-baked it at the room-fixed position —
20 s on the big program, muted grey meanwhile. Before 2026-09-02 the G54 triad
jumped to the same room-fixed spot, so triad and path moved together; since the
"program zero rides the part" wave the triad stays on the part and a muted ghost
marks the room-fixed spot, so the path now visibly leaves the triad and lands on
the ghost — the honest 3D-ROT-off picture (the chip's own title says it). The
trace showed the session switching Machine ↔ Plane between A moves, so both
pictures were seen back to back.

**Why the client could not fix it alone.** An explicit `G0 A0 C0` at the top of a
5-axis post equals the seed value and MUST ride the part (the run moves A back to
0 before cutting); an XYZ-only program must stay in the room. Identical in the
data once the seed is 0. Only the parser can tell.

**Wire (ffa51fd).** `rotary_cmd = {A,B,C: seq|null, unknown: seq|null, seed}`:
per rotary letter the seq of the segment that first COMMANDS it, by (a) the RAW
machine-frame endpoint moving > 1e-5° from the seed (a mid-program `G10 L2`
rotary write counts — conservative) or (b) the source line carrying the letter as
a word (`rotary_word_lines`: one C-speed regex pass over the whole text as a
prefilter, per-line test only on candidates — comments stripped, `#<name>` →
`#0`, `o<name>` → `O0`, whitespace removed; G10/G92/G52 lines command nothing;
bare G28/G30 home every axis; the existing `_AXIS_WORD` was NOT reusable, it
misses `A#100`, `A[#1+2]`, `A#<ang>`), consulted only where the line number is
provably this file's (sub-span depth 0, motion kind matching the stream, no
unmarked external sub); `unknown` = the first non-relabel seq whose text cannot
be consulted while a letter is still pending — from there on the client treats
everything as commanded. Vectorized (three numpy passes for an XYZ-only 1.18 M-
line program); computed after the flip-relabel pass (seqs already doubled);
BOTH flip vertices anchored at every boundary (`seq_boundary_indices`,
searchsorted + diff) so a collinear run cannot collapse across it. Per axis on
purpose: `G0 A30` then a TCP block still inherits C, and a `G0 B30` head tilt must
not make an A-inherited path ride. `__ROTCMD__` stderr → `published_rotary_cmd`
(the follow-on's hook). Headless worker runs on the TWP INI (seed 0): XYZ-only →
all null; `G0 A0 C0` first → A=1, C=1 (text); `G0 A30` mid → A=3 (value);
`G0 B[#<_ini[joint_4]home>]` → B=3.

**Schema-bump trap (live suite).** The running gateway imports `PREVIEW_SCHEMA`
at start; the worker is a fresh subprocess per parse. Bumping the constant live
makes the worker emit 9 against the gateway's 8 and the schema-mismatch edge
reparses forever (and HMR flips the tab into "schema mismatch"). So the key
ships WITHOUT a bump (old clients ignore it); `PREVIEW_SCHEMA = 9` +
`EXPECTED_PREVIEW_SCHEMA = 9` + golden regeneration land in one commit at the
suite stop.

**Client (bf630a4).** Design review corrections adopted: (1) "room" is NOT the
scene root — it is the work group's frame with every WORK-chain rotary at zero
(machine coordinates by the machine.json convention: trsrn root → a_table →
a_work with the head carrying XYZ, so root offset by the base translates; xyzac
knee → saddle → table → a → c, so the `table` node — it must follow table TRAVEL,
never table rotation); `machineFrameGrp` = a child of the parent of the topmost
work-chain rotary, static offset = the base translates below it; without a
work-chain rotary it IS `_workGrp`. (2) The inherited set is a prefix of the
merged track, not of the drawn arrays in general (identity → TCP → identity
before the first rotary command is legal), so the track carries per-axis
`inheritedEnd` counts and the draw splits PAIRS by the frame of both endpoints.
(3) A flip inside a stream section needs a DUPLICATED vertex: the shared
position attribute holds one position per vertex, so the part-frame bake emits
the previous vertex again in the new frame as a break — no connector between
the two frames' copies of one point; the boundary move draws in its END
vertex's frame (the existing convention); in programmed mode the same program
coordinates under two parents ARE the duplicate. (4) The big XYZ program renders
through the PROGRAMMED path (no abc shipped while the seed is 0 → `displayDecision`
"programmed", main-thread `_applyProgrammed`), so both paths got the split. (5) The
machine-bounds clip planes used to ride `_workGrp` and rotated with A on a rotary
work chain — physically wrong (machine limits are joint limits, fixed in the
room); they now track `machineFrameGrp`. Room parents mirror the table side one-
to-one (roomOrigin/roomRotGroup live, roomAnchor/roomRot posed by apply from the
bake's own terms); `roomEndOf(track, workLetters)` = min over the work chain's
letters and unknown; the part-frame worker bakes `src < roomEnd` identity
segments via `tipInRoomFrame` (world-kins segments always ride — TCP/plane track
the part). A payload without the key (the cached one until the next reparse)
keeps the old picture.

**Headroom (7a04909, 4d65a83).** Facts: `WebGLRenderer({antialias:true})` at
Retina pixel ratio 2, render-on-demand loop, ONE LineSegments per stream with ONE
bounding sphere (culling never fired), the outside-bounds overlay a full second
draw of the same geometry with 6 clip planes drawn even when nothing is outside
= 4 full-path draws per frame; the machine model is ~1.2 k triangles (noise).
Now: `viewer/lineChunks.ts` (pure): real segment pairs split by frame, binned
SPATIALLY into an extent-proportional grid by a counting sort (the index buffer
is permuted, the vertex order — the highlight's address space — is not; program-
order ranges were as big as the part: a pocketing pass sweeps everything every
40 k segments — first live reading 31 chunks, 31 overlays drawn), ≤ 64 cells so
the per-object CPU submit (~5–15 µs each) stays inside the measured ≤ 2 ms;
explicit bounding spheres (a null one makes Three compute the WHOLE shared
attribute's sphere per chunk); `updateCulling` per rendered frame hides each
chunk's overlay whose box — 8 corners transformed into the machine frame at the
parent's CURRENT pose — lies inside the machine bounds, and counts frustum hits.
Display LOD: Douglas–Peucker per run of chained pairs (runs end at breaks and at
the flip duplicates), coarse-from-fine, tolerances `[1e-4, 5e-4] × the joint
envelope diagonal`, cut in the worker that produced the vertices (previewWorker
for the programmed path — it does not know the flips, so a level pair whose
endpoints differ in frame is dropped and counted; partFrameWorker for the bake);
ONE grid for all levels so chunk c is the same cell at every level; a chunk is
one geometry PER LEVEL sharing the position attribute and that level's index
attribute, only the current level visible — a level switch is a visibility flip
and disposing every level's geometry frees every index buffer (Three deletes
only a geometry's CURRENT index on dispose; swapping `setIndex` would leak the
others). Level choice per chunk: the coarsest whose tolerance is under 0.5 device
pixels at the chunk's nearest point (world units per pixel from the camera),
1.25× band before stepping finer. Highlight = one indexed LineSegments per frame
with its own small index buffer, refilled per highlight with the lit range's
pairs that cross neither a break nor a flip (a strip drawRange would draw a
connector across the flip). Perf context gains draw_segs, room_segs, chunks,
chunks_visible, overlay_chunks, frame_mixed, lod_min/max/ms, gl_calls, gl_lines
(main pass, read before the gizmo pass resets info), display_mode.

**Live readings (Firefox 155, Mac host, perfmatrix-big, HMR).** 37 chunks,
gl_calls 115, frame_mixed 0. All 37 overlays still drawn — genuine: the sim's
Z limit is 0.01 with Z0 at the top of travel, so every retract sits above the
box and every cell holds one. LOD: every chunk at level 2 at fit-to-view,
lod_ms 565 in the worker — and only 11 % fewer segments (1.18 M → 1.05 M):
`perfmatrix-big.ngc` is a synthetic random walk (median segment 0.9 mm, median
turn 52°, Z jitter −1..0; even a 0.57 mm radial tolerance keeps 87 %), genuine
sub-millimetre structure no honest decimation can collapse — the levels are for
CAM programs of arcs and rasters, and this benchmark cannot show them. The
headroom this program gets is the overlay gate (where the program is inside the
box) and frustum culling when zoomed in.

**GPU assessment (the operator's question).** Drawing is already on the GPU
(submit ≤ 2 ms, completion 18 ms) — the levers are fewer vertices, fewer
fragments, fewer passes, none needing shaders; a custom ShaderMaterial (per-
vertex frame flag + fragment-classified overlay) was reviewed and rejected
(culling needs single-frame chunks anyway; three material variants to patch;
untestable in the headless controller tests; per-chunk gating captures ~all of
its benefit). Posing (the part-frame bake) runs once per touch-off, not per
frame — not worth a GPU port. The sweep: three-mesh-bvh 0.9.14's GPU distance
functions are point→BVH only (`bvhClosestPointToPoint` WebGL2,
`getClosestPointToPointFn` WebGPU); sampling the tool surface against a body
BVH gives an UPPER bound on the distance and the conservative-advancement
certificates are sound only with a LOWER bound; WebGPU is default-on in Firefox
≥ 147 on Apple Silicon but unverified inside this app's workers, and the GPU is
the resource already at 18 ms/frame — no GPU sweep. Parallel CPU shards are the
right parallelism (design: baseline mask from the program's FIRST pose broadcast
to every shard, shard starts overlapped by the onset window with reporting
suppressed so a continuing contact is not a new onset, merge on (pair, cum),
MAX_HITS after merge, covered = min, N = min(4, hardwareConcurrency − 2), manual
sweep first, pause fan-out kept) — recorded, not built.

**Gates (suite live — single niced files only).** test_gateway_util 327 (+12),
test_bulk_pipeline 29 (+2); vitest lineChunks 30, toolpathController 40,
partFrame 26, scrubTrack, previewDecode, bulkData, programZero, viewerPerf,
displayPipeline — 227+ green over the nine touched files; tsc subset under the
app's strict flags clean; Vite compiles ThreeViewer.vue + both workers; hot-
loaded on the running suite (no browser errors in the trace).

**OWED at the suite stop:** the schema-bump commit (`PREVIEW_SCHEMA`/
`EXPECTED_PREVIEW_SCHEMA` = 9) + regenerate all four goldens (`scripts/
preview_gate.py`; the three `3axis` ones are already stale at schema 5) + `check`;
`npm run build` (vue-tsc over the .vue changes), `npm run lint`, full vitest
(incl. the trsrn envelope gate), playwright (`e2e/viewer.spec.ts` leak probe —
extend for N chunks × levels), full pytest; restart; `sim_parity.py gate` 21/21
then `git checkout -- scripts/parity_corpus/runs`.
**OWED from the operator:** on an XYZ-only program in Machine mode, jog A
twice — the FIRST jog's reparse delivers the boundary (the cached payload
predates it), the SECOND must not move the path at all (`room_segs` > 0 in the
perf rows); a 5-axis post opening `G0 A0 C0` must still ride the table; a mixed
program (`G1 X…`, then `G0 A30`, more lines): prefix room-fixed, rest rides, no
connector at the boundary, `frame_mixed = 0`; highlight/scrub across the
boundary; TCP/Plane programs unchanged; a real CAM program for the LOD reading.
**OPEN (follow-on, hooks in place):** live rotary substituted into the track's
inherited prefix (scrub + sweep without a reparse; gateway drift edge skips the
rotary reparse when the drifted axes are never commanded — `published_rotary_cmd`
is the datum; `sim_parity.py` injects the run's start pose — the `twp_g683_tilted`
spike); parallel sweep shards; the orbit pixel-ratio drop + antialias setting;
the backplot `addUpdateRange` fix.


## 2026-09-12 — Operator walk-through: stale grey, the counted limit chip, HUD grouping, the machine-bounds box (a regression) and live joint limits, the banner bar

**Asks (operator, same morning, after the rotary/headroom wave):** "make it a real
grey if the path is stale"; "what is the clickable 'toolpath exceeds soft limits'
for?"; "the machine/datum chip, then the tool info, then the other warnings — these
should stay together"; "the machine bounds move with the A axis and the toolpath is
sometimes yellow inside them — how are they computed, do they change by mode? they
don't represent the real bounds"; "a grey bar follows the ellipsized re-parse message
in the status bar".

**Machine bounds — a regression I made, and a blind spot.** 7a04909 moved the outside-
bounds CLIP PLANES to `machineFrameGrp` but left the drawn box MESH under `_workGrp`
(`_workGrp!.add(machineBoundsMesh)`): on the TWP machine the two coincide only at
A = 0; at A = 90° the box swung on a 2236 mm arc and tilted while the clipping stayed
room-fixed — "yellow inside the box". FIXED: the mesh hangs under `machineFrameGrp`
(= `_workGrp` on rotary-free work chains, byte-identical there), and the camera's
reframe/reset anchor uses the box in WORLD space through that node (it used
`_workGrp.position`, a LOCAL offset — 1700 mm off in +X on the TWP machine and turning
with A). Provenance: the box was `viewer_init.machine_bounds` = the INI FILE's
`[AXIS_X/Y/Z] MIN/MAX_LIMIT` (`read_machine_limits_from_ini`), read once per
connection, cached on the file's mtime, frozen for the session. (The entry first
claimed the TWP sim's HAL mux made it "5 km too tight under TCP" — CORRECTED the same
day: `hallib/z_limit_window.hal` drives the AXIS-letter `ini.z.*` pins, the WORLD-pose
window LinuxCNC checks programmed moves against in every kins mode, while `[JOINT_2]`
stays −2000..0.01 in every mode. STAT's per-joint limits, which the box now uses, do
NOT change with kins mode, and the "box grows under TCP" expectation was wrong; the
old INI box happened to carry the same numbers. What the live field does follow is
any RUNTIME change of a joint window. Known coarse-check limit, unchanged: the box is
the HEAD's joint window and the drawn path is the TIP — the yellow overlay is off by
the TLO in Z and by the tilt lever under B/C; the validator's joint-side conversion is
the exact check, and the planned reach-envelope layer is the tip-space outline.)
NOW: `status_runtime` publishes `joint_limits`
(STAT's per-joint [min, max], joint order, None inside the list for an unreadable
joint, None when STAT has no joint info) on every frame — the status delta makes it
free until it changes; the viewer derives the box from it (`viewer/machineBounds.ts`
`boundsFromJointLimits`, joint order → letters via `viewer_init.axes`; null unless X,
Y, Z exist with finite min < max) and falls back to the INI box, applying mesh, clip
planes (rebuilt IN PLACE — the toolpath materials hold the arrays by reference),
reframe box and overlay gate together (`applyMachineBounds`) whenever the effective
box changes. The sim's X/Y ±5000 stay: the INI says (`:252-256`) they are a deliberate
fiction for the joint-side soft-limit test case, not the model's travel — the INI is
LinuxCNC's own soft-limit truth and the viewer does not second-guess it. Three
notions of "limit" coexist and are now all live: the banner's per-joint check, the
preview validator's kins-aware world check, and the drawn box. The gateway half lands
at the next restart (status_runtime runs in the gateway process); until then the
viewer draws the INI box, in the right frame.

**Stale = one grey.** The mute mixed each stream's own colour toward the background
at `--opacity-disabled` — a dim cyan/orange, and the yellow overlay was never muted.
Now `grey = bg.lerp(fg, --opacity-disabled)` (theme `--bg`/`--fg`, plain hex per
theme; a new `cssColor(token)` helper serves `--bg`, `--fg`, `--danger`) for every
stream (rapids keep their dashes) and the outside-bounds overlays are hidden while
stale — the bounds verdict is as stale as the path, and the GPU draws less. Still an
opaque colour write (the 2026-09-09 alpha finding stands).

**The limit chip** re-parsed on click (the same handler as the three stale chips) —
unrelated to the violations, and it dropped the count its source carries. Now a
plain, counted chip ("N soft-limit violation(s)") whose title says where the marks
are (program panel) and what navigates them (the scrub bar's ◀ N limits ▶ in
simulation mode); the WCS/TLO-stale chips keep the re-parse where a re-parse is the
remedy, and the wcsoff drift edge re-parses on touch-off anyway.

**HUD order:** readout grid → tool line → load bar → mode/datum chip → warnings (the
chip led the tool block before; the readout and the "what to know" block are now
each contiguous). Template move only.

**Banner bar:** the re-parse message's `.progressTrack` (a fixed 80–220 px slab,
grey on the warn-tinted banner) never showed a fill. First diagnosis (6389bfc) blamed
a null `expected_ms` — WRONG: `expected_parse_ms` always returns a number (last
measured publish, else a size estimate with a 1.5 s floor), so the track was always
drawn. The real cause (operator re-test, same day): the fill was an inline `<span>`,
which ignores `width`/`height`, while GcodePanel's program progress uses `<div>`s —
the fill had a zero box and the track read as an empty grey bar. Track and fill are
DIVs now; the title carries "elapsed of expected"; the ellipsis rule targets the text
span only (a descendant selector also hit the track).

**Gates (suite live — single niced files):** toolpathController 36 (+4: grey on both
streams, colour change stays grey, overlays hidden while stale and back per the gate,
the count rides and clears), machineBounds 4 (new), test_status_runtime 37 (+1);
tsc subset clean; Vite serves ThreeViewer.vue/App.vue; no browser errors after HMR.
OWED: vue-tsc/full vitest/playwright/pytest at the suite stop (unchanged list);
operator: rotate A in Machine mode — the box stays put and yellow appears only
outside it; switching kins mode leaves the box unchanged (joint window — correction above).

## 2026-09-12 (pm) — Outside-limits overlay goes joint-side; reach-envelope layer; model-derived sim travels

**Trigger:** the operator's follow-up questions on the machine-bounds box ("what are
the real machine bounds? a machine with rotaries does not have a cubic box… can this
be shown? does it need to be parsed?") and the yes to "fix this and implement your
suggestions" (commits 35fd5b0, fa1923b, and this one).

**What the box is and is not.** The soft limits ARE the enforced travel, so the box
is the right thing to draw and check against — for the JOINTS. The drawn path is
the TOOL TIP: one tool length lower in Z and off by the tilt lever under B/C. The old
yellow overlay compared tip vertices with the joint box through six clip planes and a
per-chunk box gate, so it could flag a legal move at the bottom of travel and miss an
illegal one near the top by exactly one tool length. FIXED (35fd5b0): the producing
worker emits a joint-side verdict per drawn vertex — `transformToPartFrame` keeps
`outside` per baked sample from the same TLO-inclusive joints it poses with
(subdivided sweeps included, the validator's rule, `outsideJointLimits` with the
gateway's 1e-6 eps), and the programmed display asks the resident worker for the
same flags per programmed vertex (new `flags` op, its own id space). The controller
draws the flagged pairs as per-chunk, per-LOD-level index subsets over the shared
vertices (`buildOverlays`; a decimated level-k chord is flagged when ANY vertex of
its run is — prefix sum). No clip planes on the toolpath, no `boxInsideBounds` gate
(removed with its tests); the planes stay for the toolpath-bounds layer. A joint-
limits change forces a transform re-run (`_pfScheduleWcsRefresh(true)`); no limits
= no overlay (unchecked ≠ clean). The HUD chip stays the validator's per-line count.

**Reach envelope (fa1923b).** The reachable space is a joint-space property — the
limits, the chain, the tool length — so it needs no parse and does not change with
the kins mode. Two outlines, layer `reach` (off by default): the ROOM solid = hull of
the travel box's corners through the chain at every head-rotary sample (on the trsrn
model the nutating B is 55° off the spindle, so the tip orbit reaches 20° above
horizontal: the box grows by the lever sideways and down and by a third of it up);
the PART solid = the room solid swept about each work-chain rotary over its limit
range, evaluated per slice along the axis and per ray from it (span in the input
solid, then a circular min/max over the swept window; a full turn = every
direction; ONE interval per ray — a ray from the axis meets a convex slice in one
span), yielding a radial-table solid in the child frame that a second rotary sweeps
again. Rendered as translucent fills with crease edges in the bounds colour; the
part solid rides `_workGrp`, the room solid hangs with the bounds box. Sizes on the
trsrn model: 1972 tilt samples × 8 corners → ~4.4 k hull faces, 92 k sweep
triangles, ~0.5 s in the worker. FOUND on the way: three's `ConvexHull` returned
faces that are not supporting planes for this input (a face 3.5 m inside the hull;
8 translated copies of one orbit are exactly coplanar by construction) — the
sweep then saw an empty solid. `HullSolid` now deduplicates, jitters by 1e-3,
validates every plane against the hull's own vertices, rebuilds with a fresh seed
up to four times and drops faces that still fail (reply notes carry it). Honest
limitations recorded in the notes: a linear joint under a work rotary is evaluated
at 0; a rotary without finite limits is swept as a full turn. Out of scope, as
agreed: collision subtraction.

**Model-derived travels.** The sim INI's X/Y ±5000 made every envelope a 10 m box.
The template AND the installed copy now carry X ±1500 (the column spans root X
−2900..500, the platter face is at −2400, the console reaches −500), Y −2000..1300
— ASYMMETRIC: the head homes 1 m in front of the trunnion axis, the platter spans
root Y ±900 and the column front is at 2600 — and Z unchanged. Every corpus program
and TWP demo was run through the real parse worker against both windows:
violations unchanged (0, and parity_linear's deliberate 3 on Z), so nothing is
re-posted and the goldens are unaffected. The INI comment's "joint-side soft-limit
case rests on ±5000" had no referent in the repo (the gateway's trsrn limit tests
carry their own limits); rewritten. Takes effect at the next LinuxCNC start.

**Gates (suite live — single niced files):** partFrame 31 (+5), toolpathController
36 (three gate tests rewritten onto flags, +1 LOD-inherits-flag), lineChunks −3,
reachEnvelope 6 (new); tsc probes over every touched .ts clean; Vite serves
ThreeViewer.vue and both workers; no browser errors after HMR; the live tab's perf
rows read `overlay_chunks 0` on the sim program in Machine mode (its joints are
inside the window — the old 37 yellow chunks were the tip-vs-box artefact).
OWED: restart for the INI (operator), heavy gates at the suite stop (unchanged
list), operator: toggle Reach Envelope on the sim, rotate A (the part solid rides
the platter, the room solid stays), switch tools (the solids follow the length).

**Operator: "so it's still a cube — intentional?"** (after the restart; the live
limits were already the new window.) Two reasons. (1) Honest: with no tool loaded
the only thing that leaves the 3 m travel box is the head's 130 mm pivot lever (y 50
/ z 120), so the room solid hugs the box by 130 mm — a tool of length L grows that
to ~130 + L. (2) A rendering defect (c64e603): the part solid is a 3.3 m cylinder
about the trunnion axis, the camera sits inside it, and crease edges show nothing
of a cylinder but its caps. The worker now ships a CAGE of the radial table (rings
every 8 slices, generators every 15°, spokes at coverage boundaries and caps) and
the hull draws its 8° facet creases so the fillets read as a fan of lines.
Then, seeing both ("one is box-like and the other one a cylinder"): separate
toggles and outlines only (3fb74e6) — layers `reachRoom` (Machine Reach) and
`reachPart` (Part Reach), no translucent fills, the worker ships the two line
soups and the main thread draws LineSegments in the bounds colour at 0.6 so the
bounds box stays the crisp one. One computation serves both layers.

## 2026-09-12 (evening) — One source of truth for "outside the soft limits": the gateway validator ships the per-vertex verdict

**Trigger:** the operator, after the morning's overlay rewrite: "so not one source of
truth?" Correct — 35fd5b0 had two implementations of one rule (the gateway validator
in Python from the INI window at parse time; the viewer's overlay in TypeScript from
the live window per drawn vertex), pinned only by the shared kins twins. The project
had already ruled on this once (the HUD flag follows the validator, not a geometric
box). Consolidated on the gateway.

**Gateway.** `check_limit_violations` keeps its per-line records and attribution rule.
Beside it, per canon segment, the RAW verdict — "any joint beyond the window at the
end (identity: joints are affine in the words, endpoints carry the extremes) or at
any 4° sample (trsrn / trt world segments through the same twins)" — no parked
exemption: motion refuses every such move, and the painted path shows what motion
refuses while the records name culprits. `_trsrn_joint_extremes` is the shared batch
(the per-line checker and the flags call it). After RDP the flags reduce onto the
kept vertices: kept k_j is 1 when any canon segment in (k_{j−1}, k_j] was outside, so
a decimated run over an excursion stays flagged. Wire keys `feed_outside` /
`rapid_outside` (uint8 per shipped vertex, unbumped schema — live-suite rule; absent
= unchecked). The window is now the LIVE joint window from STAT
(`live_joint_limits`, what motion enforces) with the INI file as the offline fallback,
and which one was used rides `__LIMITS__` → `published_limits`; a new idle drift edge
(`evaluate_limits_drift`, after the WCS-offset edge in the chain) reparses when the
live window leaves a live-sourced one — an INI-sourced window never drifts, so a
persistent INI-vs-live difference cannot loop. `preview_gate.summarize` carries
`outside_points`.

**Client.** Carries, never computes: previewDecode → track `outside` (merged like
mode, present iff every non-empty stream has it) → `splitTrackStreams`
feedOutside/rapidOutside (segment-ending convention, a section start takes the
opening segment's flag) → `prependEntry` (entry move 0 = unchecked) → the part-frame
transform stamps every sample of segment i with `outside[i]` (a duplicated flip
vertex reads 0) → `buildOverlays` paints pairs whose run (a, b] holds a flag. Removed:
`outsideJointLimits`, `jointLimitFlags`, the worker's `flags` op, `setOutsideFlags`,
the joint-limits transform re-run (the limits watch now only resizes the reach
envelope). The programmed display needs no second request any more.

**Gates:** gateway test_gateway_util 363 (+5: end+TLO no-parked-exemption vs the
records' attribution, RDP reduction, live window keyed by letter in joint order,
drift edge only for a live-sourced window, trsrn flags ride the subdivided sweep),
test_bulk_pipeline 31 (+2); client 180 across partFrame / controller / scrubTrack /
previewDecode / lineChunks / reach (carry through subdivision, flip duplicate 0,
mismatch → unchecked, (a, b] rule, LOD chord); tsc probe over every touched .ts
clean; Vite serves the workers and ThreeViewer; no browser errors. Headless worker on
the corpus: parity_linear ships 66/66 feed + 2/2 rapid outside (it parks at Z 50 above
the 0.01 ceiling — every move refused; the records name 3 lines), twp_g683_tilted
0/11. OWED: gateway restart for `published_limits` + the drift edge (the worker's
flags already reach the tab on the next reparse — the worker is a fresh subprocess
per parse and the keys pass through); heavy gates at the stop (unchanged list).


## 2026-09-12 (late) — One shape for "in progress"; banners say the state and one verb; HUD chips stop being buttons

**Operator walk-through, second pass.** Five observations on the status
surfaces, all traced to code: (1) the banner texts were long by design
("every banner carries its recovery path") and rendered uppercase bold, so a
re-parse line — reason, full file path, elapsed/expected, a twelve-word tail —
ran past any window; (2) the re-parse bar sat wherever the text ended (the text
span did not grow, and the elapsed readout changed width every second); (3)
"the messages button vanished briefly": `.bannerContent` was a flex item with
no `min-width: 0`, so a long single-line banner set its minimum width to the
full text and pushed the actions row (messages, Refresh, Home All, Abort) past
the right edge until the text shortened — a real layout bug, one line; (4)
progress was shown in three units: a bar in the banner, "3 s of ~12 s" in the
HUD, "45 %" inside the scrub bar's cancel button; (5) the collision sweep had no
re-run in any finished state — a cancel left nothing behind (no chip, no
button), and the only manual Check lived in the declined state.

**Decisions.** ONE progress shape: the global `.progressTrack`, fixed width, no
inline numbers (they ride the tooltip) — in the banner (pinned to the right
end of the content; the text takes the slack), in the HUD (a row under the
re-parse chip, like the load bar), and in the scrub bar (next to a separate ×
cancel; the bar is not a button). One fraction for the re-parse
(`previewRefreshPct` in statusStore, exported through the barrel) and one
wording for its times (`fmtProgressTimes`, format.ts: "00:03 of ~00:12").
Banners compact to the state plus its one recovery verb, the explanation in
the `title` (safety-chain, reader-stale, beyond-limit, preview-load, parse
error, refusal, re-parse with the basename only); the safety-trip and
config-fallback banners are unchanged — their text IS the action sequence.
The sweep offers ↻ (manual budget) in every finished state — clear, clashes,
partial coverage, declined, and a new "check cancelled" chip that only an
operator's × sets (parent-driven cancels are each followed by their own
re-run). The three underlined HUD chips (schema "Reparse", older offsets
"Refresh", tool-length "Reparse") lose the click: the gateway now owns every
re-parse decision — schema once per file+mtime, offset and tool-length drift
when idle and settled — and the clicks went through the idle-only `setup`
gate, i.e. they could only fire in the window where an edge was about to do
the same; the one case the edge gives up on (a schema mismatch that survived
its retry = half-upgraded install) is not fixed by clicking again, and the
chip now says "restart the suite". The `reparse` emit and App's listener are
gone; `reparse_preview` stays in the protocol (nothing operator-facing sends
it). Same principle as the evening entry: one source decides, the client
reports.

**Verification.** statusStore 30 (+1: pct 50 % at half, capped 97, 0 without
an expectation, 0 after publish), format.test.ts (new, 2), lcncWs.exports (the
pinned surface gains `previewRefreshPct`); tsc probe over the touched .ts
clean; Vite serves App / ThreeViewer / ScrubBar; no browser errors after the
HMR. Live look owed from the operator: a touch-off (bar at the right end of
the banner, never moving; same bar in the HUD; actions row never pushed out),
a sweep cancel (chip + ↻), and the HUD chips reading as text.

## 2026-09-12 (suite stop) — Schema 9, goldens regenerated, every heavy gate green, the leak probe covers 64 chunks

**Suite stopped by the operator; the accumulated heavy-gate list ran in full.**
Schema bump `PREVIEW_SCHEMA`/`EXPECTED_PREVIEW_SCHEMA` = 9 (the per-vertex
outside flags + `__LIMITS__`; the rotary boundary / `rotary_cmd` / `ustart` keys
shipped unbumped earlier today ride the same bump). Goldens regenerated against
headless `DISPLAY = dummy` boots of the matching configs (temp INI copies in the
config dir, stdin held open on a FIFO; both sims shut down cleanly afterwards and
the copies removed): `twp/twp_simple_example` (8 → 9: `outside_points` feed null
/ rapid 0, `rotary_cmd` B/C commanded, 4 unknown), `3axis/haus|kontur|1001` (5 →
9: `outside_points` 0/0, `rotary_cmd` null, `cline_lines`, `unmarked_subs`,
`ustart_count` — haus gains 2 rapid points, the schema-6 unknown-start records;
every other field identical). `check` CLEAN on all four.

**Gates.** `npm run lint` found three errors the live-session waves never saw
(prefer-const on the hull seed, two no-useless-assignment in the GPU fence
probe) and `npm run build` one vue-tsc error a .ts-only probe cannot catch —
ThreeViewer still initialised the `machineFrame` field the morning wave removed
from `ToolpathCtx`. All four fixed; then lint 0, build 0, full pytest 0 (exit),
full vitest 51 files / 734 tests, playwright 16/16. Lesson kept: the tsc probe
covers .ts only — a `.vue` change is verified only by `vue-tsc -b`, i.e. at the
stop.

**Leak probe extended for the chunked draw** (owed since the morning entry). The
mock gateway's program was a 4-point square = one chunk; it is now a zigzag over
the mock machine's 100 mm box in 12.5 mm segments, every vertex a 1 mm corner.
Three facts shaped it, each found by a red run: the camera frames the machine
box, so a path outside it is frustum-culled and never uploaded (17 geometries);
the framed view draws the coarsest LOD level, and collinear rows decimate to one
chord per row there, so most cells held nothing at the drawn level (30); with
real corners every cell keeps pairs at every level and all 64 level-0 chunks
upload. The spec pins `loaded − empty ≥ 48` so the multi-chunk disposal path is
what the rebuild invariant guards; LOD levels ≥ 1 upload only when drawn at that
zoom, so renderer.info cannot see them — their disposal stays with the
controller unit tests.

**Still owed, all on the running suite:** the operator's restart (also picks up
`published_limits` + the limits drift edge, and the schema-9 gateway the built
client now expects); `sim_parity.py gate` 21/21 then `git checkout --
scripts/parity_corpus/runs`; a perf-matrix run (the limits drift edge is in the
poller); the live looks listed in the two preceding entries.

## 2026-09-12 (restart) — Corpus gate RED: the model-derived X/Y travels closed the world window under TCP; the Z mux becomes an X/Y/Z mux

**Run.** Suite restarted by the operator on 45ec746 (fresh gateway, schema 9,
`joint_limits` on the wire). Fresh-boot recovery via the gateway (ack → arm →
e-stop reset → machine on → home all; the prep script heartbeats while armed and
merges `status_delta` frames — a probe that reads only full `status` frames sees
nothing after the first one). `sim_parity.py gate` refuses without an armed
client (five corpus programs stop at M6 and `confirm_tool_change` is armed-only),
so a headless armed keeper answered tool changes. Result: **16 failures** —
`parity_linear` and both `twp_g683_tilted` runs PASS (0.016 / 1.141 / 0.034 mm),
every other TWP run shows truth→sim 0.000 but sim→truth 255–453 mm: the real run
ended early and the sim went on.

**Root cause (trace, every failing run):** `nml.error "Linear move on line 1465
would exceed X's positive limit"` + "invalid params in linear command". The truth
captures end with world X 1544 under TCP kins — above the X window of ±1500 that
this morning's model-derived travels wrote into `[AXIS_X]`. motion checks every
WORLD pose against `[AXIS_*]` in every kins mode; under TCP/TOOL the world pose
is a rotated frame, not a slide position. Z already had exactly this fix
(`hallib/z_limit_window.hal`, 2026-09-05: ±5000 under TCP/TOOL, the travel under
identity) because Z0-at-top made the Z window tight; X/Y were still the ±5000
fiction then, so they never needed it. The morning's travels made them need it,
and the morning's headless probes could not see it: the validator judges JOINTS
(joint X stayed at 1300), the refusal is task's world-pose check.

**Fix (repo, effective at the next restart — the live wiring and the installed
copy were NOT touched: the permission classifier refused both, and the operator
decides):** `hallib/z_limit_window.hal` → `hallib/limit_window.hal`, muxing
`ini.x/y/z.min_limit/max_limit`: in0 = ±5000 under TCP/TOOL, in1 = the
`[AXIS_*]` travel read through `halcmd -i` INI substitution (the launcher already
runs the POSTGUI file that way), so the identity window lives only in the INI.
`POSTGUI_HALFILE` + the INI comment, CLAUDE.md, status_runtime.py,
machineBounds.ts and the launcher comment follow the rename. To activate: copy
`examples/sim_config/hallib/limit_window.hal` into
`~/linuxcnc/configs/lcnc_suite_sim/hallib/`, apply the two INI hunks (comment +
`POSTGUI_HALFILE = hallib/limit_window.hal`) to the installed INI, remove the old
`z_limit_window.hal`, restart, re-run the gate. Four unconnected `mux-gen.*`
instances from the attempted live patch sit in the running HAL until then
(loaded, never added to a thread — inert).

**Perf matrix:** run WITHOUT `sigstop_trip` (the classifier refused the SIGSTOP of
the running gateway); the headless scenarios + `preview_publish` are what today's
poller change (the limits drift edge) can affect — the trip property (#34) has no
code change behind it today. Result recorded below when it lands.

**Perf matrix result (artifact `runlogs/perf-matrix/20260912T162534Z-45ec746.json`,
gateway pid 817361, `--allow-arm`, no trip):** idle_baseline, fanout,
reconnect_storm, upload_during_stream, save_during_stream, fusion_near_limit,
rss_gc_watch — zero lag windows each. preview_publish: delivered (version bump
asserted), publish 20.8 s total / 1.3 s gzip for 47.2 MB (15.97 MB gz), RSS
129 → 220 MB (in the 169–207 MB band's neighbourhood, same shape as every
publishing run since June); ONE lag window, 51.3 ms, dominant
`load_file.program_open` — the phase gateway.py already annotates (a ~62 ms
program_open completion wait on the 40 MB file, measured when the phase markers
were added); the 2026-09-05 artifact shows 0 windows for the same scenario, so
this is the known program_open wait surfacing above the window threshold on a
busier box (two other windows in this session's trace: a 135 ms `machine_off`
handle on the OLD gateway during the stop, a 65 ms `reader_recv.readline` during
the prep script), not the limits drift edge — no window names `poll_status` or
any drift evaluation. sigstop_trip: skipped (see above).
Correction to the program_open annotation: the fire-and-forget (`wait=None`)
removed the completion poll, but the binding's SEND itself waits for task to echo
the command serial with the GIL held, and task echoes after its cycle handled
the open — the residual 51 ms is that echo wait on a 40 MB file, scaling with
task's open time. Recorded in the code comment; follow-on candidate (subprocess
or GIL-releasing send), not a regression from today's poller change.

**Corpus gate on the restarted suite (limit_window.hal live): GREEN, 21/21.**
Boot: the POSTGUI file ran (`postgui halfile 1: hallib/limit_window.hal`, 24 ms),
`limit-is-identity` TRUE at type 0 with the ini pins at the INI travels
(X ±1500, Y −2000..1300, Z −2000..0.01) and in0 = ±5000 armed for TCP/TOOL.
Prep via the gateway (ack → arm → e-stop reset → machine on → home all), headless
keeper answering M6, zero `nml.error` on the new gateway across all eleven runs:

| run | truth→sim max | sim→truth max | tol | plane normal err |
|---|---|---|---|---|
| twp_simple_example 1 / 2 | 0.000 / 0.000 | 0.026 / 0.017 | 0.5 | 0.005° / 0.000° |
| twp_a_tilt 1 / 2 | 0.001 / 0.000 | 0.029 / 0.020 | 0.5 | 0.0° / 0.002° |
| parity_linear 1 | 0.007 | 0.022 | 0.5 | — |
| twp_g69_tail 1 / 2 | 0.007 / 0.001 | 0.040 / 0.040 | 0.5 | 0.001° / 0.002° |
| twp_a_define_tilted 1 / 2 | 0.003 / 0.004 | 0.031 / 0.037 | 0.5 | 0.000° / 0.000° |
| twp_g683_tilted 1 / 2 | 0.691 / 0.000 | 1.074 / 0.037 | 1.5 | 0.0° / 0.002° |

Same numbers as the 2026-09-05 green run (the world-mode window is byte-identical
by construction). Fixtures restored (`git checkout -- scripts/parity_corpus/runs`),
keeper stopped, only the operator's tab connected. With this the suite-stop and
restart lists are CLOSED except the operator's own live looks and the skipped
trip scenario (no safety-chain code changed today).

## 2026-09-12 (night) — Sweep stop/continue, entry-segment sweep, rotary motion parks the sweep and dooms the parse

**Asks (operator):** "why does the sweep re-run when I enter the sim although
nothing changed?"; "we have a limit, where does it sit, how do I continue from
70 %?"; "can we increase the limits and have continue and stop instead of
cancel?"; "make sure both the re-parse after a rotary move and the sweep get
cancelled as soon as you do another move".

**Engine (collision.ts).** The epilogue (refinement, track-cum conversion,
span back-fill, cap) became `buildResult(records, truncated, final)`, callable
on the ORIGINAL records at the end and on COPIES for a snapshot. `opts.snapshot`
(`SnapshotHandle.take(reason)`) is installed before the first checkpoint and
cleared on return: while the generator is SUSPENDED the driver gets the sweep-
so-far as a `truncated` result without ending it; resuming continues with every
clearance certificate and contact state intact. The loop re-poses every sample
itself, so a snapshot's refinement probes leave it undisturbed. `truncated.reason`
gains "stopped". Test: 90-segment plunge, a snapshot at EVERY checkpoint —
covered and hit counts monotone, every snapshot hit ⊆ the sync hits, the last
snapshot already knows every hit, the final result equals the uninterrupted sync
sweep, the hook is null afterwards (45 collision + pump tests green).

**Worker (collisionWorker.ts).** The budget moved out of the iterator into the
slice driver: `budgetMs` (active time, null = unbounded) rides the request;
running out of it, or `{stop: id}`, PARKS the run at the next slice boundary —
`{stopped: true, result}` to the owner, generator resident; `{continue: id,
budgetMs}` resumes it with a fresh leg; cancel or a superseding request drops a
parked run. The iterator's own `maxMs` stays for the sync API and its tests.

**Viewer + scrub bar.** States RUNNING (bar + ❚❚), PARKED ("stopped at N %" +
▶, clashes so far marked and navigable, `collisionStopped` {covered, reason} +
`collisionResumable`), DONE (clear / N clashes + ↻ unbounded). AUTO budget 60 →
300 s active; continue/↻ unbounded; "check declined" and "check cancelled" are
gone (a budget stop is a park like any other; touch-offs re-run the auto sweep
as before). ROTARY motion (> 0.05° from the leg's start pose, `rotary_abc` on the
status stream, compared by VALUE because full frames re-send an unchanged pose
as a new array) parks a running sweep; 4.5 s after the last rotary change — past
the gateway's 2 s debounce × two settled checks — the sweep continues by itself
unless a re-parse is in flight (its payload drops the parked sweep and starts
fresh). SIM ENTRY: `sliceTrack(entry, 0, 2)` sweeps only the entry segment
(unbounded, milliseconds) and `mergeEntryResult` joins it with the program's
result — base cums shift by the entry length, TWO baselines (the live pose's and
the first point's static contacts) both reported; an identical track (machine at
the first point) runs nothing; a base sweep still running or parked at entry
falls back to the full entry-track sweep (the worker holds one sweep).
`sliceTrack` builds its own line index (vue-tsc-class catch: the .ts probe
flagged the missing required field the runtime tests did not).

**Gateway.** `inflight_doomed_reason` (pure): the rotary pose leaving the RUNNING
parse's seed cancels it at once — every tick, no settle, no debounce (it used to
run a full core plus gzip through the whole jog and be cancelled 2–4 s after
the pose came to rest); `reparse_pending` restarts it. `rotary_hold_update` /
`rotary_hold_settled` (pure): the poller tracks how long the pose has held still
and the "schedule" outcome of the file/reparse edge WAITS until it has held 1 s
(one trace line per deferral, `gcode.parse_waits_for_settle`); a config without
rotary data is always settled, one with rotary data and no sample yet never
(no silent go). Linear motion neither dooms nor defers a parse. 12 pure tests
green. Lands at the next gateway restart (the poller is gateway-process code).

**Verified (suite live, single niced files):** collision + pump 45, scrubTrack +
sweepMerge 81, gateway util 12 (+ the rest of the file's 324 deselected),
tsc probe over collision/worker/pump/merge/track + their tests clean, Vite
serves ThreeViewer / ScrubBar / the worker, no browser errors after the reload,
the reloaded viewer's first auto sweep posted `budget_ms 300000`. OWED: the
operator's live look (❚❚ mid-sweep → "stopped at N %" → ▶ resumes; sim entry
on a finished sweep is instant; an A jog mid-sweep parks and resumes), the
gateway restart for the doomed-parse rule, and the heavy gates at the next stop.

## 2026-09-12 (late) — Scrub bar geometry + the stop that looked ignored

**Operator walk-through (feat/twp):** the timeline still shrank when the line
readout grew; after ❚❚ the ▶ landed somewhere else ("stopped at N %" text sat
between the bar and the button, and the clash nav came before both); and a ❚❚
click showed nothing for seconds — the sweep "continues to the next stopping
point". All three confirmed in code, plus two more shifters: the row-2 "→ L…"
readouts (min-width floors, no cap) sat before clickable things, and the time
readout overflows its slot on an hour-long track.

**Row 1.** The three readouts had `min-width` only, so content past the floor
still grew the slot and the ellipsis never engaged — every extra character
came out of the slider, the row's one flexible item. Now `flex: 0 0 <slot>` +
`overflow: hidden` + ellipsis, full text in the title; the time slot is 16ch
("~1:02:34/1:23:45").

**Row 2 — one sweep slot.** The fixed-width track + ONE button, first in the
row, the same geometry in every state: RUNNING fill = progress + ❚❚; STOPPING
warn fill + ❚❚ disabled (acknowledged at once); PARKED fill = covered fraction,
warn, + ▶; DONE full fill (warn when truncated) + ↻; no result = empty track +
↻ (the manual run is available in every state). The findings follow the slot —
limits nav, clash nav, verdict — and every variable-width readout sits AFTER
the last button of its group. "stopped at N %" is gone as a chip: the slot's
fill and title carry it; the verdict says "no clash in N % swept" (no hits) or
"in N % swept" after the clash readout. Found on the way: the parked-no-hits
branch rendered a "◀ 0 clashes ▶" nav (the v-else fell through) — the verdict
chain is now explicit. `.progressTrack.warn > .progressFill` is a global
modifier (style.css) — the swept part of a program whose rest is unchecked.

**The stop latency had four layers.** (1) The UI changed nothing until the
worker replied → `collisionStopping` flips the slot on the click. (2) The
worker parks at a slice boundary, and a slice ends only at an iterator
checkpoint — every 16 segments or 512 samples; with pairs inside the margin
(certificates cannot stride, a query every 0.25 units) 512 samples were
seconds → the iterator now also yields on TIME: `yieldMs` (8 ms of the active
clock) checked at every segment head (i > 1 — a segment-1 budget check would
report 0 % for a sweep that merely started late) and every 32 samples; the
count-based checkpoints stay as the FLOOR so a frozen test clock still yields
(pinned: 4 checkpoints on a 40-segment plunge frozen, >12 advancing). (3) The
park's snapshot refined every hit record again — walk-back + bisection mesh
probes per contact boundary, continuation records past the MAX_HITS cap
included (a long penetration is a record per line) → refinement is MEMOIZED
per record on (sample count, raw extent): records only gain samples, so an
unchanged record refines to the same intervals; the memo is invisible (a
second take at one checkpoint equals the first; a record's extent never moves
backwards across snapshots; the final result still equals the sync sweep).
(4) A stop during a camera pause waited for the drag to end and one more
slice → the paused pump parks right there (the generator is at a checkpoint).
What remains: a snapshot of many FRESH hits still refines them before the
reply — the stopping state covers that moment honestly.

**Verified (suite live, single niced files):** collision 44 (+2), pump 3,
SFC compile of ScrubBar/ThreeViewer clean, eslint clean, tsc probe over
collision/worker/pump clean. A first HMR push failed on a double-quoted
attribute inside a double-quoted `:title` (the tab logged one
`browser.error.unhandled_rejection` for the module load) — fixed, re-served.
OWED: the operator's look (❚❚ flips at once; ▶ where ❚❚ was; the timeline
does not move while scrubbing through long line labels), heavy gates at the
next stop.

## 2026-09-12 (late, 2) — Sim entry never cancels the program's sweep

**Operator:** "enabling the sim does still restart the sweep — is that
intentional?" and, minutes later, "pausing started to take a very long time".
The trace had both: 21:29:11 a base sweep at 59 % `sweep_cancelled` the
instant sim was entered and a `sweep_start` on the entry track (points + 1)
from zero; every later stop was on that entry-track sweep, which carried 200
capped hits at 3 % — the entry rapid ends in contact, and with the LIVE pose
as the sweep's only baseline every following line is a continuation record —
so each park refined thousands of records (~30 mesh probes each). Cancels paid
the same: a cancelled sweep refined everything in its epilogue before the
worker could start the sweep that superseded it (14 s at 0 % in the trace).

**What was intentional and wrong.** Yesterday's `runEntryCheck` rule: base
running or parked at entry → cancel it, sweep the whole entry track (the
worker holds one sweep). Two defects beyond the thrown-away progress: (1) the
merged result took the ENTRY track's identity (`_colPendingTrack = entry`), so
the next entry found no base result and re-swept everything — every re-entry,
not just the first; (2) the full entry-track sweep has one baseline (the live
pose) where the base sweep has another (the first point) — different verdicts
for the same program, and the flood above.

**Design now.** The MAIN run always sweeps the BASE track and is never
cancelled for a sim entry. The entry segment is a SIDE run in the worker
(`side: true`: its own `Run` slot beside `_run`, never parks/pauses, a newer
side request supersedes it, `cancel` with its negative id addresses it) —
two points, milliseconds, resident model. Its result is the entry OVERLAY
(`collisionEntry` {track, base, result, shift}); `collisionEntryResult` merges
it onto the base result at display time (`mergeEntryResult`, pure — recomputed
when either lands, so a base that continues from parked re-merges by itself).
ScrubBar shows the result swept on exactly the displayed track: base on base,
overlay-merged on the entry track, nothing otherwise; it DROPS the entry track
at sim exit (the base result keeps its identity). `viewer/sweepEntry.ts`
`planEntryCheck` (pure, 10 tests) decides: base unknown → base + side; base
current / running / parked → side only; overlay for this entry track → nothing;
side in flight → nothing; entry === base → base only when unknown. ScrubBar's
sim-time WCS edge emits cancel-check (→ `_colInvalidate`: base, overlay, marks
gone) + check-entry; ↻ sweeps the BASE unbounded and keeps the overlay.
`_colBuildRequest` is the one request builder for both runs.

**Refinement bounded.** `buildResult` selects the REPORTED set first (onsets
first when the cap bites, on raw cums — refinement moves an onset back by
under one sample step, so the order holds but for near-ties) and refines only
it: ≤ MAX_HITS records per park/final instead of every record; spanEndLine
back-fill still walks all records. A driver abort (`next(true)`) skips
refinement — every driver discards that result.

**Verified (suite live, single niced files):** collision 44, sweepEntry 10,
pump 3, merge 2; SFC compile + eslint + tsc probe clean; the worker change
forced two full reloads of the operator's tab, each starting the base sweep
normally, no browser errors. OWED: the operator's look — enter sim while the
base sweep runs (it keeps running; the entry segment's verdict appears when
it lands), exit + re-enter on a finished sweep (nothing re-sweeps), ❚❚ on a
sweep with many hits (bounded now) — and the heavy gates at the next stop.

**Follow-up the same night (operator):** "if I enter the sim I see a collision;
if I exit the sim it states clear" — the clash was in the ENTRY MOVE (operator-
confirmed; the base sweep is right about the program). Tonight's exit rule had
dropped the entry track, so the verdict left with the mode — but the entry move
is the rapid the next cycle start will actually make from where the machine
sits, so it belongs on the bar outside sim too. Now: the entry track stays
after exit (the base result keeps its own identity, so it costs no re-sweep);
a run start or a program change drops it; outside sim, once the machine has
held a NEW pose for 500 ms, ScrubBar rebuilds the entry move from it and emits
check-entry again (a rebuild copies the track — never per status tick) — the
clash count on the bar always includes the approach from where the machine is
NOW. OPEN (recorded, not changed): the base sweep's baseline pass excludes ANY
non-stock pair inside the margin at the program's first pose for the WHOLE
sweep — meant for slides/bearings, it also silences a TOOL pair that starts in
contact (a program whose first point is at the platter: "clear" + a static
contact, and a later rapid through the platter never reports either). A tool
pair is never a mechanical joint; the stock rule (seed in-contact, never
exclude) would fit it — but it flips such programs from "clear" to a clash per
line under the no-stock semantic limit, so it is the operator's call.

## 2026-09-12 (late, 3) — Tool pairs are never baseline-excluded

**Decision (operator, on the recommendation recorded above):** the baseline
pass keeps its whole-sweep exclusion for machine-internal pairs (slides,
bearings, trunnion mounts legitimately separate and re-approach) and never
applies it to a pair that involves the TOOL body. The tool is no one's
mechanical neighbour: tool contact is cutting or a crash, the same ambiguity
at the first point as mid-program, where the sweep already reports it and
lets the operator judge. Quiet seeding (in-contact, no onset) was rejected —
it closes the silent gap but keeps the misleading "clear", and disagrees with
the sim-entry overlay that reports the approach ending in contact.

**Mechanics.** `CollisionBody.tool` (the worker sets it on the parametric
cutter), `pairTool` per pair in the model; the baseline pass seeds a tool pair
inside the margin as in-contact with `onsetLine` = the first segment WITH
length (a schema-6 zero-length unknown-start rapid carries no sample) and
`onsetRapid` from that segment — so the sweep's first sample records the
onset on the first line and later lines' records are continuations of it; a
separation and re-entry is a new onset as anywhere else. Static-contact
reporting is unchanged for machine pairs.

**Effect.** A program whose first point sits on the platter reads "1 clash →
L<first> … through L<n>" instead of "clear" (continuations are not counted;
the G-code panel marks the span); a later rapid into the platter after such a
start reports (it never did); programs with a stock body or a clear start are
unchanged; base sweep and sim-entry overlay agree. Pinned by a collision test
with its control case (the same body without the flag: one static contact,
the L9 rapid plunge reports nothing — the exact gap).

## 2026-09-12 (late, 4) — Sim bar: one overlay offset + chrome, the sweep on the timeline, slimmer slots, marks you can tell apart, scrub pauses

**Operator walk-through, six items; decisions: the bar takes the HUD's chrome, the
timeline band is the only sweep progress display, the mode slot goes.**

- **Offset + chrome.** Every viewer overlay keeps `--gap-section` (12 px) from the
  frame — the HUD's hard-coded 12px, the quick grid, the STL chip, the sim banner
  (was 8) and the bar (was 8) all read the token now. A global `.overlay-card`
  (85 % panel + 6 px backdrop blur + border + radius) is the one chrome for cards
  floating over the 3D view; the HUD card and the bar both use it (the HUD's own
  copy of those declarations is gone). CameraPip stays opaque (video).
- **Sweep progress on the timeline.** The iterator's progress and `covered` are
  fractions of the TRACK'S AXIS now (`distToTrackCum(s) / cum[n-1]` — time on a
  time-based track; only at checkpoints, so free; identical to the path fraction
  on a distance track; pinned by a test on a track whose cum runs at double pace
  over its second half). ScrubBar draws a swept band on the timeline (`sweptFrac`:
  progress while running, the covered part while parked/truncated, 1 when done;
  base-relative values re-based past the entry segment when the entry track is
  displayed), so a scrub shows which section is already checked. The row-2 slot
  is the button alone (❚❚ / ▶ / ↻, one position); the 120 px track, its
  `pct`/`cls` and the `.progressTrack.warn` modifier from earlier tonight are gone.
- **Slots.** Mode slot removed ("RUNNING" was redundant with locked controls, the
  `~` estimate prefix and the run highlight; "off path" now shows in the line
  slot, warn-tinted, with its explanation as the title). Line slot 10ch; time slot
  sized per track (`fmtElapsed(cumMax).length × 2 + 2`, 5ch on the distance
  axis) — ~22ch typical instead of 39.
- **Marks.** The three kinds were 2×3 px specks (the wrap is track-height, marks
  sat at 25–75 % of it) in colours the dark theme cannot separate (it inherits
  the light `--danger`/`--warn`). Now one tick per mark (2 px, full track height)
  plus a lucide glyph under the track in the tick's colour — × clash, ▲ soft
  limit, ● tool change — and extent BANDS: warn over each violating line's cum
  span (`lineCumOf` → `track.cum[lineRange().end]`), danger over every hit
  record's refined intervals (continuations included, merged per kind, red after
  yellow = red wins). Height tiers (rapid, tool) dropped — rapid stays in the
  readout and tooltip. GcodePanel: collision lines get their own `collision`
  class → `.codeLine.collision .lineNumber` is danger (limit lines stay warn; a
  line with both reads danger).
- **Scrub pauses playback.** `@input` on the timeline slider (MachineSlider
  forwards `$attrs`; the native event fires for user changes only) sets
  `playing = false` — Play resumes from the scrubbed position.

**Verified (suite live, single niced files):** collision 46 (+1) + entry 10 + pump
3 + merge 2; SFC compile of ScrubBar / ThreeViewer / GcodePanel, eslint, tsc
probe clean; no browser errors after HMR. Frame-time probe before/after the blur:
see the commit message. OWED: the operator's look (offset + chrome, band, glyphs,
red code lines, slots, scrub-pause), heavy gates at the next stop.

## 2026-09-12 (late, 5) — A crash the program starts in is not a mechanical neighbour

**Operator:** the sim bar showed no red extent while "a collision is ongoing", and
the red tint on the two parts dropped at the program's first line although the
contact (ram vs column, begun during the entry rapid) never ends — "it used to
recognise it before". My first read blamed the stock body (the TWP model's
`work_piece` is `stock: true`) — WRONG: the pair is two MACHINE bodies. The real
cause was the other half of the baseline rule: the pair is inside the margin at
the program's FIRST pose, so the base sweep filed it as a mechanical neighbour
("in contact from the start (excluded)", a tooltip), never queried it again, and
reported 0 hits. It "used to" show because the old full entry-track sweep had the
LIVE pose (clear) as its baseline and saw the onset — as the 200-capped flood.

**Rule now.** Two baselines: a pair inside the margin at the first pose is a
mechanical neighbour only if it is ALSO inside the margin at the model's REST
pose (every joint at zero, raw — `poseRest`; the pose the machine-model tests
require to be self-collision-free but for the designed bearings). Clear at
rest, touching at the first pose = a crash the program starts in → seeded as
an onset on the first line (the tool rule's `seedOnset`) and checked
throughout; touching at both = static, as before. The rest probe runs only when
the first pose has candidates and is not counted as a sample. Pinned with a
control (the same pair raised to the rest height is static again);
machineTrsrn / machineModel envelope tests unchanged.

**Span past the cap.** Such a contact is one record per LINE and the report
keeps 200 (onsets first), so the tint and the red extent used to stop after
~200 lines. Onsets now carry `spanCumEnd` — where the contact finally ends,
over ALL records (dist-space maximum converted to track cum; shifted by the
entry merge). The tint glows for a line with no record of its own while the
cum is inside an onset's span (a line WITH records still decides by its
refined intervals); the timeline paints the span in red. GcodePanel marks
stay per-record (a source-line range would mark lines a sub call skips).

**Verified (suite live, single niced files):** collision 47 (+1), merge 3,
machineTrsrn 12 + machineModel; SFC compile, eslint, tsc probe clean; no
browser errors. The operator's base sweep on the reloaded tab now samples the
contact through the whole program (in-margin cadence, no certificates) — a
minutes-long sweep that parks at the 300 s budget; ▶ continues it.

## 2026-09-12 (late, 6) — Sim bar follow-ups: one clash for one contact, bands to the edge, slots per program, M600 marks

**Operator, second walk-through of the sim bar.** Six answers/fixes:

- **"Two clashes, but it's one contact."** A regression of mine: the rest-pose
  rule made the base sweep report the ram/column contact (onset on L1, span to
  program end) while the entry sweep already reported it (onset in the entry
  rapid); the merge concatenated the hits. `mergeEntryResult` now folds them: an
  entry onset still in contact at the entry's end + a base onset for the same
  pair from the first point = ONE contact — the entry record keeps the onset
  (rapid) and takes the base's `spanCumEnd`/`spanEndLine`, the base's first-line
  record becomes its continuation (line 0 = the entry move; GcodePanel's title
  says so). Pinned, incl. the control (an entry contact that ends before the
  first point stays its own clash).
- **Line slot width.** What it shows is "L<n>", " →" on a rapid, "entry" /
  "end" / "···", or "L9 (sub)" — so it is sized per program: "L" + digits of the
  last line + 2, 5ch floor (6ch for a 300-line file, 10ch only past a million).
- **"Why live and not always the timer?"** No reason left: the timer shows
  always — "00:00/45:00" at idle (the scrub sits at 0), "~…" during a run. The
  slot width (per program, "~" reserved) is what the readout fills.
- **Speed slider back in row 1.** Row 2 shifts with findings; row 1 does not.
- **Red/blue stopping 8px short.** Bands mapped to thumb CENTRES like the
  ticks; now they span the thumb's EDGES (left = (W−16)·a, width =
  (W−16)·(b−a) + 16) — an extent through program end reaches the track's end,
  one from the first line starts at its left edge, each tick 8px inside its
  band. The swept band uses the same mapping.
- **No mark for "T13 M600".** The wire carries canon M6 only (a preview-skipped
  remap contributes none — documented). `viewer/toolChangeScan.ts` scans the
  program text for M6 / M06 / M600 / M601 outside comments, tool from the T
  word on or before the line (0 = "T?"), unioned with the wire by line. A
  tool-change line has no motion, so the mark sits at the next line with one
  (`cumAtOrAfterLine`).

**Verified (suite live, single niced files):** merge 4 (+1), toolChangeScan 2,
collision 47, entry 10; SFC compile of ScrubBar / GcodePanel, eslint, tsc probe
clean. OWED: the operator's look (one clash spanning the program with the red
band to the track's end; the slots; T13 mark + countdown on perfmatrix).

## 2026-09-13 — Sweeps open-ended, no button, findings live on the timeline

**Operator:** "do we actually need the start/stop button anymore? could the
collisions appear live? do we need the 300 s?" Decisions: no button, no budget,
live findings.

- **Button gone.** ↻ re-ran what the auto-runs already re-run; ▶ existed only
  because the budget parked sweeps; ❚❚ guarded against a GPU-starving sweep
  that the carried certificates fixed. `check-manual` / `stop-check` /
  `continue-check` emits, `collisionStopping`, `runCollisionCheckManual` and
  the row-2 slot are removed; `collisionStopped.reason` is "motion" only.
- **Budget gone.** `budgetMs` left the request, the worker and the owner
  (`SWEEP_AUTO_BUDGET_MS`, `_colBudget`, `budget_ms` telemetry). What keeps a
  busy worker off the operator: the CAMERA pause (30 s auto-expiry for a lost
  pointer-up) and a new HIDDEN-TAB pause (`visibilitychange`, no expiry) — two
  independent holds in the worker (`pause`/`resume` carry `why`), a sweep posted
  under either starts paused; a rotary jog parks and a settled pose resumes. The
  iterator's 4 M-sample backstop is the only hard limit. A program in permanent
  contact sweeps for minutes; that is its cost, off the main thread.
- **Live findings.** `SnapshotHandle.peek` builds the sweep-so-far WITHOUT
  refinement (a shallow copy of the records; `truncated.reason = "running"`),
  `records()` counts them; the worker attaches `partial` to a progress post at
  most every 500 ms and only when the count changed. ThreeViewer keeps it as
  `collisionPartial` (+ its track): `_colBaseFor` prefers the refined result and
  falls back to the partial, so the entry overlay, the tint and the code-panel
  marks work from it; ScrubBar's `shownResult` does the same and the verdict
  reads "N clashes so far" / "no clash so far" while busy (the certification
  caveat waits for the final). Hits sit at their discovering samples until the
  refined result lands. Pinned: peek at every checkpoint — hits ⊆ final, record
  count monotonic, the suspended sweep undisturbed, hooks cleared at the end.

**Verified (suite live, single niced files):** collision 48 (+1), merge 4, entry
10, pump 3, scan 2; SFC compile of ScrubBar / ThreeViewer, eslint, tsc probe
clean. OWED: the operator's look (no button; clashes appearing while the band
grows; a hidden tab pausing the sweep — the perf probe's `sweep_busy` stays
true while the worker holds), heavy gates at the next stop.
## 2026-09-13 — a stale gateway attached itself to a fresh session: session binding

**Incident.** A desktop logout (the UTM-freeze recovery) killed the
`lcnc-suite` launcher without its EXIT trap running — no SIGTERM ever
reached the gateway (its recovered stdout has no `Shutting down`, the trace
no `crash.signal`), while a real pty hangup demonstrably runs that trap. Its
`setsid`'d children survived: uvicorn on :8000, Vite on :5173, reparented
to init inside the closing login session's scope. The next `linuxcnc` run
failed to bind (LinuxCNC tore down with "Timeout, trying kill -9" in
Cleanup other), and in the 3 s the new session lived the orphan reconnected
to its hal_reader (`reader.connected after_fails=840`), kept feeding the
watchdog heartbeat, and served the reconnecting browser from cache
(`viewer_init.cache_hit`) with `emcStatusBuffer invalid` behind it. Nothing
on the receiving side could tell it from the legitimate gateway: both
helpers accepted any local connection and REPLACED the current client —
and every accept forced the pins LOW, so a 30 Hz reconnecting orphan would
have tripped the live session on its own.

**Decision (operator).** (1) Bind-once + exit when the bound instance ends,
launcher AND standalone mode; `WEBUI_ALLOW_REBIND=1` is the dev escape
hatch (`test_viewer_init.py` runs one gateway across ten LinuxCNC
restarts), logged at boot. (2) Launcher port pre-flight: terminate a holder
only when its cmdline is our gateway/Vite (any checkout), abort loudly on
anything else. (3) A second gateway bound to the same live instance is
rejected (`duplicate_gateway`, banner); the live one keeps the chain.

**Design (three independent layers, `lcnc-gateway/session_bind.py`).**
Identity = `(linuxcncsvr pid, kernel start ticks)` from `/proc` — pid reuse
cannot forge it, a zombie is not an instance (a zombie linuxcncsvr would
otherwise keep a gateway "bound" until the script reaps it). Layer 1,
receiver-side admission in both helpers: hello-first, `SO_PEERCRED` (fail
closed), uid, pid, cache-once helper identity (`InstanceResolver` — a helper
that outlived its session must never adopt the next one; a dead cached
instance answers `instance_ended`), never replace a connected gateway.
Liveness is the socket being open (kernel EOF), NOT a heartbeat window: the
gateway only heartbeats while browsers are connected, so an idle
legitimate gateway would look supersedable and two idle gateways would
ping-pong. Rejected connects never touch pins; rejection logs are throttled
per (reason, pid). Layer 2, gateway bind-once with a client-independent
1 s watch loop — the status poller skips its instance check with zero
clients, which is exactly an orphan's state (this one served nobody for 14
minutes); `PR_SET_PDEATHSIG` via `LCNC_LAUNCHER_PID`, launcher liveness by
`kill(pid, 0)` not ppid (subreapers); shutdown through the launcher's
`_term` trap with a 5 s `os._exit` deadline. The bridge never dials while
unbound, polls the verdict with a zero-timeout `select` (a bare `recv` on
the 50 ms-timeout socket costs 50 ms per heartbeat), drains a pending
verdict on EPIPE (a rejection racing the helper's close was otherwise lost
and the bridge redialled at heartbeat cadence — found by the tests), and
classifies a helper that never answers as legacy (banner, keeps working —
new gateway vs old helper is the benign direction; old gateway vs new
helper is cut off on its first line). Layer 3, launcher pre-flight + `trap
_term INT TERM HUP`.

**Rejected alternatives.** Helper-side no-replace alone (an orphan that
arrives FIRST still wins); pre-flight alone (only covers our ports, not a
gateway on another port, and only at launch); PDEATHSIG alone (standalone
gateways and pre-fix orphans are untouched, and it says nothing about which
instance a gateway serves). Heartbeat-window liveness (see above).

**Rollout.** feat/twp must `git merge development` before its next LinuxCNC
restart: the installed configs load the helpers from the development
checkout, so a not-yet-merged twp-checkout gateway is refused `no_hello`.

## 2026-09-13 — the wall gantry's sweep took hours: collision proxies + a whole-program reach prescreen

**Observed.** On PR #39's wall-gantry model the operator saw "sim parsing very slow,
barely any progress" for perfmatrix-big.ngc. The gateway parse was unchanged
(13.1 s, same as on the trunnion); the browser's collision sweep was the slow
part: the sim-entry slice took 6.3 s for 600 samples where the trunnion took
28 ms for 94 — ~35× per sample — so the 2.8 M-sample base sweep (199 s on the
trunnion) was heading for ~2 h. Two causes: the model's guide hardware
tessellates the HIWIN rail/block profiles into ~210k of 236k triangles
(trunnion: 1,156), and 32 bodies form 454 moving pairs (trunnion: 46), each
costing a first BVH query and periodic re-certification although a 130 mm
program reaches a tenth of them.

**Decision — two independent fixes, both correct by construction.**
1. *Collision proxies in the model.* machine.json parts may declare
   `collision: "collision/<part>.stl"`, a coarser mesh the sweep checks
   INSTEAD of the display mesh, and `collide: false` for decor the sweep
   never sees. `scripts/stl_collision_proxy.py` writes one axis-aligned box per
   connected component (deterministic, `--check` mode); the nine guide parts
   drop from ~223k to 840 triangles. Soundness: a box CONTAINS its component,
   so every proxied query returns a distance ≤ the true one — the sweep can
   only get more conservative; `machineGantry.test.ts` gates containment of
   every display vertex. The head, housings, faceplate and fixture stay exact
   (a box around a ring or a tilted housing would fill the gaps). The FreeCAD
   generator emits the fields and rebuilds the proxies after export.
2. *Whole-program reach prescreen in the engine.* Before the sweep, every
   joint's range over the track is taken from both endpoints of every segment
   under that segment's own kins labeling (exactly what the sweep lerps
   between), bulge-padded with `KinsModel.jointBulge` on world-kins segments
   (the same bound the advancement uses, over the whole segment ≥ any chunk's).
   Each body's bounding sphere is pushed up its chain to the pair's LCA through
   only the DOFs below it, composed as `poseTree` composes a node: a
   translation widens the sphere by half its range, a rotation by the chord
   its centre can swing over the range, 2ρ·sin(min(Δ/4, π/2)). Joint ranges
   are treated as independent — an over-approximation of the reachable set,
   never an under-approximation. A pair whose spheres stay farther apart than
   the margin is dropped: no baseline probe, no certificate, no query;
   `CollisionResult.pairsPrescreened` reports the count. The tool body covers
   every program-tool variant plus the largest TLO. Pinned by
   `collision.test.ts`: far pairs dropped with the hit intact; a pair met only
   mid-arc (both vertices far) is kept and still found; a linear range counts
   in full.

3. *Query-side fixes, found by the new opt-in per-pair profile
   (`CollisionOptions.profile`): 97 % of the sweep was inside distance
   queries, a third of it in ONE far pair (spindle nose vs side walls, 12.8 ms
   per query).* (a) three-mesh-bvh prunes the OUTER traversal by the INNER
   body's whole bounding box, so a wall-spanning inner box prunes nothing and
   the query walks every outer leaf; the larger body (AABB diagonal) is now
   always the outer traversal — 0.02 ms, same answer (`BuiltBody.extent`).
   (b) Near mechanical neighbours 12 mm apart (end caps vs walls, ram vs end
   caps) re-certify every 10 mm of path and cost a 3 ms tree walk each because
   their single bounding volumes span the machine; each body now carries its
   connected components' local AABBs (`componentBoxes`, capped at 256), and
   a component-box distance — a valid LOWER bound, since the boxes contain the
   components and a rotated box is enclosed by its corners' AABB — answers any
   query above the margin without the BVH. (c) A cutting pair in FEED-begun
   contact mints no record, so it no longer owes the per-line sample; the
   EXPLORE cadence alone watches for separation (the tool×stock pair was a
   fifth of the sweep on a 0.7 mm-line random walk). Pinned by
   `collision.test.ts` (componentBoxes, a rotated body's bound never hides a
   contact, declaration order does not change the hits). Numbers, 20,000-point
   slice of perfmatrix-big on the gantry: fine meshes before any change
   203 s; proxies alone 94 s; proxies + query fixes 5.1 s (0.084 ms/sample —
   the trunnion's rate); fine meshes + query fixes 8.3 s. The gantry model
   gate went from 75 s to 1.7 s.

**Rejected.** Splitting wall-spanning parts into per-component bodies (more
pairs; the component boxes give the same pruning without changing pair
semantics); excluding the
guides with `collide: false` (they are on the head's path — a proxy keeps
them real); a sampled prescreen (a sample is not a bound); lowering the
sweep's sample floor (MIN_ADV is the guarantee's constant).

## 2026-09-14 — Head alignment is a three-angle stamp and a backend admission rule

**Observed.** The pre-merge review (docs/reviews/twp-review-2026-09-14.md,
TWP-04) showed `twpPoseStale` / `twpPoseOriented` comparing only the A stamp:
a B or C jog in Machine or TCP mode after an orient left the predicates
reporting "oriented, not stale" while the tool pointed off the plane normal,
the Plane jog frame stayed selectable, and Plane → Zero's "retract along the
tool axis" retracted along a frozen frame. A-staleness was a chip, never an
admission rule.

**Decision — stamp all three rotaries from READBACK; admit on alignment.**
The remap stamps A/B/C after `yield INTERP_EXECUTE_FINISH` (the interpreter's
position is synced to the completed moves there; an abort never resumes the
generator) and only when the readback agrees with the solve within
`ROTARY_READBACK_TOL_DEG`; three helper-comp pins carry them; one pure
predicate in two languages (`gateway_util.twp_head_aligned`, `twpPose.ts`)
compares the full stamp with the live rotaries wrap-aware, unknown never
reading as aligned. `MachineState.twp_aligned` gates Plane → Zero and a new
typed `set_kins_mode` command (M428/M429/M430 were raw MDI; mode 2 now runs
`plane_frame_check`), mirrored by the `planeFrame` permission the JogStrip
radio dims with. Alongside: TWP-08's `twp_capable` (the TWP stack, not mere
switchability) and the family-resolved semantic mode.

**Rejected.** Comparing the live tool-axis vector against the plane normal
through the work chain (the review's general form): on this kinematics the
head solve is a function of the three rotary joints, so the three-angle stamp
expresses everything the vector compare would, with the existing pin pattern;
revisit only if a case appears the stamp cannot express. Stamping the solved
targets instead of the readback (a request is not a completion). Leaving the
switch as raw MDI (no admission rule without a typed command).

## 2026-09-15 — Review fix waves 2–4: collision lifetime, 32-bit event indices, drift context, operator surface

**Observed.** The 2026-09-14 pre-merge review (docs/reviews/twp-review-2026-09-14.md,
its inline comments and the comments-response) reproduced twelve defects at
1aa0730. Wave 1 (motion: TWP-01/02/03/04, TWP-08) is recorded in the entry above
this one. Waves 2–4 closed the rest offline; every offline gate (build, lint,
788 vitest, the gateway suite, 19 Playwright specs) is green at 14345bb. Live
checks on the TWP simulator (buttons matrix, reorient/capture/touch-off checks,
corpus gate, preview goldens `check`, perf matrix) are owed at the next restart.

**Decision — collision (TWP-06/07/12, 785ffee, 40ef49c).** The tool body's base
variant is owned by the MODEL (`CollisionModel.baseTool`, `restoreBaseTool`);
installation tests geometry identity on the shared body, never a per-run cache
(two iterators on one resident model — a side sweep started mid-run — kept
divergent bookkeeping and the second run restored the first's program tool as
its "base"); the in-segment checkpoint sits BEFORE the pose it precedes; a
tool-number or tool-offset change between segments zeroes every tool pair's
carried clearance (in-contact pairs re-query too; contact/onset state is never
guessed); a dropped parked run and the error path restore the base tool. The
entry/base merge reports a conservative checked PREFIX of the merged axis.
Reference: a sweep started fresh at every tool/TLO boundary agrees with the
optimized sweep on multi-tool tracks (pinned).

**Decision — preview (TWP-05/09/10, 5a02441, d626a66, 52d210f).** The three
per-vertex event channels are Uint32Array with one sentinel (`EVENT_NONE`);
resolution is one forward pointer over the seq-sorted events (per-stream seq is
ascending by construction). The parse worker records the APPLIED tool offset and
the loaded tool in the `__TLO__` meta; the drift edge compares applied-now with
applied-then (a `G43 H` not matching `T`, or `G43.1`, reparsed every debounce
interval forever). Bare G28/G30 reach the rotary-command prefilter.

**Decision — operator surface (TWP-11, D-01/D-02, U-03, U-06; 0bc4245,
6e0320b, 7f7450f, 14345bb).** Initialization checkpoints every 4096 vertices /
256 pairs (100 k-point probe, this VM: first checkpoint was the whole scan,
~50–65 ms; now 25 checkpoints, the first after 3–6 ms warm and ~36 ms on a
cold JIT — the review's probe measures the cold case; an abort there returns
the empty stopped result). Labels: "Kinematics frame", "Go
to G30 / Go to MCS 0 / Go to WCS 0", "Zero XYZ" on a switchable machine. The
keypad names its target ("Touch off Z · Plane · updates G54"), cancels with a
message when the target changes while open, and the request carries the target
the operator saw (`expect`), which the gateway verifies. Every closed gate ships
its reason (`permission_reasons`, the same first-unmet message a denied command
carries); a dimmed control is wrapped in `.btnTip` with the reason as title and
a tap handler (touch → message center) — only while armed: disarmed, the whole
UI is dimmed and Arm is the obvious next step. `fire()` reports a dropped send.

**Rejected.** A per-run pose-state refactor of the collision model (the three
local edits close the defect; the response's restoration counterexample is
pinned). A 16-bit index with an overflow branch (a second silent ceiling).
Comparing applied compensation with the table row (the row is only what a bare
G43 would apply). Wrapping every disabled control while disarmed (noise). A
document-level tap handler for disabled buttons (browsers differ on whether a
disabled control's ancestors see the event; the wrapper + `pointer-events:
none` on the disabled child is deterministic).

## 2026-09-15 — Review fix waves 1–4: live gates GREEN on the TWP simulator

**Prep.** Stopped the gantry session, launched `lcnc_suite_sim_twp.ini`
headless (`LCNC_WEBUI_BROWSER=0`, launcher setsid). A headless keeper
(scratchpad, the browser stand-in — hello + 0.8 s heartbeats + arm +
estop_reset + machine_on + home_all + auto confirm_tool_change) brought the
machine up; it decodes msgpack status (the first cut spammed machine_on
because it never parsed the binary frames and so skipped estop_reset).

**Results (all GREEN, feat/twp 62e8cae).**
- preview_gate check (twp_simple_example): CLEAN — TWP-05/09/10 flip no golden field.
- sim_parity gate (twp.json): GREEN 21/21, numbers within 0.04 mm of the
  2026-09-05 run — the preview/collision changes preserve joint parity.
- twp_buttons_check: 40 pass / 4 skip (the skips are above-Z0 positioning +
  the M600 toolsetter run). TWP-01 Plane→Zero retract, TWP-02 A-returns-to-
  stamp, TWP-08 the whole gate matrix.
- twp_reorient_check: ALL PASS incl. the new B/C pose-stamp assertions
  (TWP-04). The first run flaked 2/N — a snapshot race in the CHECK reading
  the helper's 20 Hz passthrough mid-tick (pose_a read the sentinel while
  b/c were already correct); 62e8cae settles the pins first, then stable.
- twp_capture_check, twp_touchoff_plane_check: ALL PASS.
- TWP-10: a bare G30 sets the A/B/C commanded boundary at its seq on the
  wire (rotary_cmd A=2) — the boundary the old prefilter missed.
- TWP-09: G43.1 with a loaded tool whose table row differs → exactly one
  gcode.reparse_tlo_drift (reason tool_offset) then 16 s silence; the loop
  is gone.
- perf_matrix (headless set): every scenario n=0 lag windows, 0 safety
  events, RSS stable ~81 MB. permission_reasons (U-06) adds 160 B to a
  4190 B status frame — three closed gates only, not every gate.

**Not forced live, covered otherwise.** TWP-03 no-solution orient (B ±185 /
C ±320 make a blind unreachable plane fiddly): the pure solver is grid-
tested incl. the review's exact 150-at-±100 case, and the reorient check's
section 3 exercises the refusal plumbing (a refused orient leaves the plane
intact, kins identity). TWP-01 abort-between-legs: the sub runs end-to-end
in twp_buttons_check and an abort mid o-sub is atomic (the guard precedes
any modal change). Client-only fixes (TWP-05/06/07/11/12) are pinned by the
788-test vitest suite; the operator's browser look rides the M-05 walk-
through. Suite left RUNNING, machine armed/on/homed, keeper connected.


## 2026-09-15 evening — implementation review at 584083b: R-01..R-05 fixed and live-verified

**Observed.** An independent follow-up review of the fix waves held the merge
at `584083b` with five findings, all reproduced here with its own probes
before any code changed: the typed kinematics selector sent the opposite
command on the shipped TCP trunnion; the touch-off target was validated
against the published status snapshot and then written with `P0`; carried
collision clearance survived an unknown-start gap; the collision sweep's
per-vertex initialization blocked the first checkpoint for ~400 ms on a
million-point TWP track; and the disabled-control explanation was reachable
by pointer only.

**Decision — what the fixes are, and what each one refused to assume.**

- **R-01.** Which raw switchkins type is identity depends on the kins family
  and `sparm=identityfirst` (confirmed against 2.9.4 `xyzac-trt-kins.c`
  switchkinsSetup, not from memory), and which M-code selects that type
  depends on the machine's own remaps. Both are now resolved:
  `raw_kins_for_semantic` (the inverse of `semantic_kins`, round-trip
  tested) and `kins_mode_commands`, which scrapes `#<kinstype> = N` from
  each REMAP'd .ngc through SUBROUTINE_PATH. A mode with no mapping is a
  refusal naming the gap. After the MDI the pin is READ BACK and a
  disagreement is reported. Client side, `semanticKinsMode` gives the
  radios, the mode chips, the touch-off label and the end-of-program kins
  warning the FRAME rather than the raw number; the touch-off `expect`
  payload deliberately keeps the raw type, which is what the gateway
  compares against its own pin.
- **R-02.** The expect check moved to the write boundary and re-derives its
  two fields from the controller (STAT poll + the reader pin), re-running
  the route rule as well, so a request carrying no expectation is still
  refused when the route changed. The write names its fixture — `G10 L20
  P<n>`, verified against `interp_convert.cc convert_setup` to be the
  identical write when that row is active — and a readback from a different
  row is no longer adopted. Rejected: an interpreter-side o-sub guard.
  `handle_command` holds `_cmd_lock` for the whole dispatch and no shipped
  config declares a `[HALUI]MDI_COMMAND`, so the only writer left inside the
  window is an external NML client, which the explicit `P` already handles.
- **R-03.** `brk` carries both a stationary relabel and an unknown start
  (`ustart` is ORed in), and the zero-length guard skipped the segment
  before the TWP-06 tool/TLO invalidation could run. Every pair's
  certificate is now invalidated at every break, not just the tool's: after
  unknown motion nothing measured before it is a statement about now.
- **R-04.** The pre-prescreen passes yield every 65536 vertices, and the
  per-vertex kins model is resolved once per (type, frame, TLO) context
  instead of per vertex. First checkpoint 397 ms → 17 ms at a million
  points; whole initialization 608 ms → 256 ms.
- **R-05.** While a control is disabled with a reason its wrapper is a
  focusable help affordance (Enter/Space → the same message center entry),
  through one shared `explainKeydown`. The control stays disabled.

**Live evidence (lcnc_suite_sim_twp, feat/twp @ 84024bf).**
- `twp_adverse_check.py` (NEW — the review's owed adverse paths): 14 pass,
  0 fail. Plane → Zero from a G91 caller and from a G20 caller both land at
  plane X0 Y0 with the clearance read in millimetres and restore the
  caller's modal state; a clearance below the current Z does not lower Z; a
  retract past the Z soft limit refuses and the X/Y leg never runs; an abort
  during the Z leg leaves X/Y untouched with plane, fixture and kinematics
  intact and the next call works; an unreachable plane (`q121 i0 j120`, past
  a 55° nutating head's reach) refuses with "Requested tool orientation not
  reachable", keeps the plane DEFINED, demotes to identity with the plane
  inactive, and never moves a rotary.
- twp_buttons_check 40 pass / 4 skip; twp_reorient_check, twp_capture_check,
  twp_touchoff_plane_check ALL PASS; preview_gate check CLEAN; sim_parity
  GREEN 21/21; perf_matrix two runs — one stochastic 54.3 ms lag window in
  `fusion_near_limit` on the first, zero lag windows anywhere on the second,
  no safety events either time, RSS slightly below the previous artifact.
- Typed `set_kins_mode` on the trsrn stack: mode 1 → M429 → pin 1, mode 0 →
  M428 → pin 0, mode 2 without a plane refused with the TWP-04 reason.

**Live evidence (lcnc_suite_sim_5axis_tcp — R-01's other half).** On the
shipped trunnion the mapping is genuinely reversed, and the operator now
gets the frame they picked: Machine → M429 → switchkins-type 0 (identity),
TCP → M428 → type 1 (trt world), both directions twice, and Plane refused
("Not a TWP machine"). Before the fix, Machine sent M428 and landed in TCP.
The deployed TCP INI's DISPLAY was pointed at the worktree launcher for this
run and restored afterwards.

**Harness lessons.** Two "failures" in the first adverse run were the
harness, not the product: plane-frame moves written with G53 (under TOOL
kins G53 addresses the PLANE, so a `G53 Z-80` was a 105 mm tool-axis
traverse into the Z limit), and plane pins snapshotted before
twp-helper-comp's 20 Hz passthrough had caught up — the same early-snapshot
class as the pose-stamp flake (62e8cae). Both are fixed in the script.
Separately: Escape is the E-Stop shortcut and fires from anywhere by
design, so browser specs must not use it to dismiss anything.

**Still owed.** The M-05 operator walk-through (desktop + simulated touch)
and M-06's browser-side measurement of collision-worker acknowledgement —
both the operator's, both main-promotion criteria. R-02's stale-snapshot
case and R-03/R-04/R-05 are pinned offline (801 vitest, gateway suite, 20
Playwright); forcing a stale published frame live would mean instrumenting
the status poller, which would prove less than the dispatch test does.

## 2026-09-16 — R-06/R-07: the keyboard affordance was reaching the machine

**Observed.** The 16 September review of `926dc6d` found two regressions from
R-05's keyboard access, and both reproduce here with its spec unchanged.
Pressing Space on the refusal-explanation affordance displayed the reason AND
recorded `cycle_start`, because `explainKeydown` prevented the default but the
event still bubbled to the window, where Space is Cycle Start by default. And
the Plane radio, once ENABLED, could no longer be selected from the keyboard:
its label's keydown handler was installed unconditionally, so the same
`preventDefault` swallowed the radio's native activation while `explainPlane`
did nothing (the gate was open).

**Root cause is older than the affordance.** A probe with an ENABLED button
focused recorded `cycle_start` and NO `go_to_zero`: the global shortcut map
claimed Space from every focused control, and its own `preventDefault`
suppressed the native activation. Tabbing to any button and pressing Space ran
the loaded program instead of the button. R-05 added a focusable element,
which is how the review found it.

**Decision.** Fix the rule where it belongs and keep a local guard as well,
because they protect different things:
- `useKeyboardShortcuts`: Space and Enter ACTIVATE the focused control and are
  not shortcuts while a control has focus (`button, [role=button], a[href],
  input, select, textarea, summary, [contenteditable]`), and an event a
  component already handled (`defaultPrevented`) is left alone. E-Stop is
  checked before both and stays deliberately global.
- `explainKeydown` stops propagation: asking for an explanation can never be a
  machine action, whatever the shortcut map says.
- The Plane label installs its handler only while `!can.planeFrame`. The
  reserved-fixture labels already guarded that way.

**Rejected.** Treating a focused `span[role=button]` as an "input" in
`isInputFocused`. It would have fixed the reported case and left the same
hazard on every ordinary button, which is the larger half of the defect.

**Also corrected.** The keyboard test asserted that NO command was recorded
while the mock records read-only requests too — the review saw it fail on a
background `get_tool_table`, which then skipped the dependent viewer test.
Assertions now deny machine actions by name and allow a named read-only set,
so they fail closed when a new command appears. Full browser suite: 26 passed,
`serial-viewer` included.

**Tests.** Four, all failing against the pre-fix build (verified by rebuilding
the dist from the pre-fix source — Playwright serves the BUILD, so swapping
sources alone proves nothing): the loaded-program / paused / running states
with Space and Enter; ordinary activation still working; keyboard selection of
an enabled Plane radio versus explanation of a disabled one; and a unit test
that `explainKeydown` consumes Enter/Space and ignores every other key.

**Known limit, deliberate.** Hold-to-fire motion buttons (→ Zero, → Home,
probe, spindle) have no keyboard activation: the hold is the intent. A
keyboard user cannot start those moves at all.

**Gates.** 803 vitest, gateway suite, build, lint, 26 browser tests. This
round is client keyboard handling only; the live gates at 84024bf/926dc6d
stand. Owed, both the operator's: M-05's walk-through, M-06's browser-side
responsiveness measurement.

## 2026-09-16 — Merge the TWP foundation into development; guided setup follows

**Decision (user approved).** Merge `feat/twp` at `f221763` into
`development` as the technical-foundation milestone. The reviewed code
findings are resolved. Operator workflow completion is a separate milestone;
this merge does not mark M-05/M-06 passed or authorize promotion to `main`.

**Merge boundary.** `development` at `bd660c2` is already an ancestor of
the feature. The product source therefore matches the reviewed feature
without code-conflict resolutions. Exclude the accidentally tracked
`lcnc-gateway/.venv` absolute symlink: it points at the development checkout's
own environment and must remain a local, ignored installation. Preserve that
existing environment and local parity-run artifacts during integration.

**Validation.** Reuse the independent results on the unchanged `f221763`
product tree: 803 frontend unit tests, all 24 committed browser tests,
production build, ESLint and scoped-CSS audit passed. The original R-06/R-07
review probes and remapped-Enter/global-Escape checks passed separately.
Gateway code is unchanged from the 870-test passing run at `926dc6d`;
the recorded live-simulator evidence remains attached to `84024bf`/`926dc6d`.
The integration comparison must differ from `f221763` only by this record and
the removal of the environment symlink. No controller restart or deployment
is part of the merge.

**Next milestone: `feat/twp-guided-setup`.** Keep these acceptance items open:

- M-05: a recorded desktop/simulated-touch workflow, with the active frame,
  edited datum and physical plane alignment visible together. Explain why a
  plane is stale and offer the appropriate recovery without silently moving
  the head or redefining the setup. Distinguish restoring an existing plane
  from capturing or measuring a new one; explain pointer-only hold actions.
- M-06: representative browser worker acknowledgement and control/camera
  responsiveness measurements, with any accepted limits recorded explicitly.
- M-07: assemble the next milestone's final acceptance record, retaining the
  original hashes of evidence carried forward from unchanged components.

Guide manual setup first. Probe-assisted datum setting in a known plane and
measurement of an unknown plane are distinct follow-up capabilities, each
requiring explicit coordinate/offset semantics and motion validation. Their
addition must preserve backend admission and show which datum a result will
change. Physical-machine and actual-touchscreen validation continue to gate
`development → main` under the existing project policy.

## 2026-09-16 — Integrate PRs #39 and #40 into development

**Decision (user approved).** Integrate the separate TWP wall-gantry example
(PR #39, `1a065a6`) and viewer lighting/ground grid (PR #40, `b4ca5c3`) into
`development`, retaining the TWP foundation at `9a52016` and the intervening
remote Fusion/FreeCAD tool-import work at `e8d924f`. Both PR heads are ancestors
of the published `21f5e34`. GitHub marks #40 merged. Close #39 as integrated:
its original base remains `feat/twp`, because GitHub rejects retargeting to
`development` once all its commits are already included there. The gantry
remains an explicitly selected simulation example; the existing default configuration is unchanged.
Its README records the remaining program-offset adaptations and live checks.

**Integration corrections.** Preserve rotary parser seeding with the generic
tool-import worker, TWP dispatch tests, dynamic machine bounds, stale-path
theme updates and collision visibility listeners. Capture the static assembly
for the ground grid independently of live joint limits. Register `groundGrid`
alongside all TWP/reach layers. Preserve separate display/proxy cache entries
through normal migration, covered by an added regression test. The browser
mock retains its active model and axis selection through reconnect/rebuild.

**Test infrastructure.** Include five new Node-based tool geometry/import
tests in the Node TypeScript project and exclude them from the DOM project.
Serialize tool browser specs that broadcast/reset the shared mock; concurrent
fixtures otherwise overwrite each other's tool tables. Give the holder
visual test enough viewport height to show the complete preview and assert
its visibility: the previous short viewport captured dialog chrome over
its scrolled canvas. Keep the exact before/after image comparison.

**Validation.** Production build, TypeScript, ESLint and scoped-CSS audit pass.
Frontend unit run: 1,506 passed, with the sole configuration-coverage failure
corrected; the focused rerun passes all 16 configuration/cache tests,
including the added proxy regression (1,508 tests covered in total).
All 33 Playwright tests pass with the normal two-worker CI configuration.
Gateway: 908 tests and 278 subtests pass under the fake LinuxCNC binding;
`test_viewer_init.py` remains the documented on-machine exclusion. Tests run
in an isolated worktree; no LinuxCNC session is started or restarted. These
checks do not replace M-05/M-06 or physical-machine acceptance recorded above.

**Cloud-CI follow-up.** GitHub's frontend job passes. Its bare backend runner
exposed missing NumPy and eleven newly added tests requiring real `rs274`
modules. Pin NumPy 2.2.4 in CI only (runtime still uses the system install),
and apply the existing explicit `rs274`-availability guard to those canon
tests. With `rs274` unavailable, the local reproduction passes 893 tests and
278 subtests, with 15 canon/oracle tests explicitly skipped. With the real
modules available, those same 15 tests pass separately; none are removed.

## 2026-09-16 — Make parity and TWP gates part of the suite workflow

**Decision.** The existing committed gate scripts and reference trajectories
need one documented entry point, alongside the ordinary tests. Add
`scripts/test_suite.py` (`list`, `offline`, `live-twp`) and [setup/evidence
instructions](testing.md). Backend discovery replaces the seven-module list
in `run-tests.sh`. CI calls the same offline entry point and uploads the
reports and logs, including on failure. Live motion remains an explicit,
separate simulator command; partial `--gate` runs identify omitted checks.

**Close local-only dependencies.** Replay uses the installed Vite runner,
without downloading an undeclared `vite-node` package. The touch-off gate
uses the shared armed WebSocket test client instead of an external
`ws_send.py`. The client handles the gateway's untagged hello/arm replies,
keeps heartbeats flowing and confirms simulated tool changes. Setup waits
for the controller and gateway to observe state transitions; touch-off waits
for the gateway's idle joint pose before requesting a WCS change. Fourteen
backend tests cover discovery, fixture isolation, target refusals, output
preservation and command/reply handling. Product motion code is unchanged.

**Evidence.** Each run has its own report, code/configuration hashes, logs,
copied programs and fresh parity captures under `runlogs/test-suite/`.
The 33 committed parity artifacts and preview goldens stay unchanged.
Failed setup attempts are retained instead of being overwritten by reruns.

**Validation on `2924982` plus these test-infrastructure changes.** Backend:
922 tests and 280 subtests pass. Frontend: lint, production build, 1,508 unit
tests and all 33 Playwright tests pass. The final full live run passes all
nine gate groups: preview goldens; 11 path comparisons and 10 independent
plane checks; 40 button checks with four explicit skips; reorient; capture;
touch-off; plane touch-off; G68.3; and 14 adverse-path checks. No incomplete
teardown is reported. Reports are respectively under
`runlogs/test-suite/20260916T190400Z-offline/`,
`runlogs/test-suite/20260916T184653Z-offline/` and
`runlogs/test-suite/20260916T190535Z-live-twp/`. These are local results; the
updated cloud workflow has not been pushed or run yet.

**Local configuration migration.** Installed TWP and gantry INIs now point
their launcher, assets, remaps, subroutines and TWP helper at the main
`/home/cnc/lcnc-suite` checkout. Previous INIs and runtime data are preserved
under `runlogs/test-suite-config-backups/20260916T184418Z/`, with a manifest.
After testing, `sim_twp.var`, its backup and `tool.tbl` were restored and
hash-verified against that snapshot; the post-test values are retained with
the live report. The gantry was restarted from the main checkout, in E-stop
with no loaded program. This is a startup check, not gantry motion acceptance.
The old TWP/gantry worktrees are retained. An unrelated Git-ignored DMU test
still used the removed `ScrubTrack` fields and blocked this checkout's build;
its exact bytes and original path are preserved under
`runlogs/local-test-backups/20260916-dmu-legacy/`. It needs a separate update
before being reintroduced; it is not certified by the public suite.

**Scope still open.** The 45-degree gantry requires its own live corpus;
the current corpus is specific to the standard 55-degree TWP fixture.
Actual M600 measurement and the three above-Z-zero button cases are not
covered by the automatic button run. The existing G68.3 initial rotary-seed
excursion retains its existing 1.5 path tolerance and remains a follow-up.
M-05/M-06 operator guidance, browser responsiveness, physical-machine and
touchscreen acceptance remain as recorded above.

## 2026-09-19 — Three installed examples and gantry acceptance

**Catalog.** `examples/sim_config/profiles.json` defines the active examples:
`3 Axis XYZ`, `5 Axis XYZAC`, and `6 Axis TWP XYZABC`. The 5-axis model is
PR #41 at `12bd68ed4cf42240ac3dfe2bbcc8e5c4c37ac828` (still the current PR head
when checked on September 19). The six-axis model is the newer 45° wall gantry
from PR #39. Each profile has its own INI, parameter file and tool table.
The old trunnion, 9-axis and 55° TWP profiles/models are historical regression
fixtures under `scripts/test_fixtures/legacy_sim/`, outside the installed
catalog. The local unlicensed DMU is archived under
`runlogs/example-migration-20260917/local-only/`, with original-path hashes.

**Installation.** `install.sh` installs all three examples on fresh installs
and upgrades and builds the TWP runtime component. `scripts/install_examples.py`
handles the same example migration independently of dependency installation.
It carries over the old XYZ/gantry INIs and mutable state, preserves local
settings, manages suite paths, and links shared HAL/remaps/models to the
checkout. The new XYZAC example never inherits the retired trunnion's tool
lengths or offsets. Modified installations are backed up outside the LinuxCNC
chooser under `~/linuxcnc/config-backups/lcnc_suite_sim/`; the local pre-migration
snapshot is `20260917T170958.629703Z/config/`. Both the repository example folder
and the installed folder now contain exactly three active INIs. The final
configuration sync check reports no functional drift.

**Test integration.** Backend discovery includes installer fresh/upgrade,
state-preservation and refusal tests. The shared offline runner also executes
PR #41's 5-axis acceptance: closed meshes, guide engagement, 8,000 model-frame
comparisons against the compiled LinuxCNC oracle and 3,723 demo poses inside
joint limits. Backend CI fetches LFS assets for that gate. Current live TWP
acceptance uses `scripts/parity_corpus/twp_gantry.json`, G54 `X-100 Y140 Z-725`,
T1 `Z200 D14`, and a separate `preview_goldens/twp_gantry/` baseline. The runner
requires the matching gantry profile and rejects the retired 55° fixture.
Program loading now requires a controller acknowledgement and matching active
filename before waiting for cached preview bytes, so a load failure is reported
at its source. All 31 relocated legacy files and 34 historical reference
artifacts were verified byte-for-byte against HEAD (LFS object hashes for STLs).

**Validation.** Full backend: 925 tests plus 280 subtests; the separate 5-axis
model gate also passes. Frontend lint, production build, 1,508 unit tests and
33 browser tests pass. Reports are under
`runlogs/test-suite/20260917T171938Z-offline/` and
`runlogs/test-suite/20260917T171942Z-offline/`. After the final installer/catalog
adjustments, the 17 focused installer/runner tests and the 5-axis model gate
were checked again. The XYZ simulator passed homing and a commanded move to
`[10, 10, -10]`. The new XYZAC simulator completed the full identity/TCP demo
and returned to `[0, 0, 500, 0, 0]`; G64 blends its A reversals to approximately
−109°/+109°, so the startup smoke check records these extrema rather than
expecting exact-stop endpoints. This did not change any parity thresholds.

The gantry passes **all nine live gates**, including all 11 trajectory runs
and 10 independent plane checks, mode/button behavior, reorientation, capture,
Machine/Plane touch-off, G68.3 and adverse paths. Evidence:
`runlogs/example-migration-20260919/acceptance/live-gantry/report.json`;
startup and state-restoration records are linked from
`runlogs/example-migration-20260919/verification.json`. The 40-pass/4-skip button
matrix still excludes actual M600 measurement and three unreachable above-Z0
cases. All simulator sessions were stopped and their saved parameter/tool
files restored after testing. This supersedes the earlier statement that the
gantry lacks its own live corpus; it is not physical-machine certification.

**Still open.** The new 5-axis PR supplies identity/TCP, not G68.2/TWP. No TWP
label or head-specific remap has been added to that trunnion. A real 5-axis TWP
implementation remains a separate capability decision and acceptance task.
The G68.3 initial rotary-seed excursion also remains open: the gantry's first
run measured a maximum 1.081 in the existing joint-path metric, within the
inherited 1.5 tolerance; plane origins/normals passed independently. No
historical goldens or tolerances were relaxed. Operator guidance, plane probing,
M600 measurement and touchscreen/performance acceptance remain separate work.
PR #41's example content is incorporated by this change; the source PR was
still open and draft when checked on 2026-09-19.


## 2026-09-20 — WebUI review wave: keyboard, editor session, keypad contract, strip band, camera, offsets

Branch `feat/ui-review-wave` (from `development`), plan agreed with a
four-round external review (`docs/reviews/ui-optimierungen.review.md`).
Operator decisions of 2026-09-19 recorded here as the rules they became:

- **Escape is reserved for E-Stop** and not re-bindable; E-Stop RESET is a
  button only. The E-Stop key handler is a capture listener registered at
  App setup so no child can swallow it (the Keyboard tab's key capture used
  to). Behind any dialog or the number keypad the global shortcut map lets
  nothing but E-Stop through (`modalRegistry.ts`; every `.dialogOverlay`
  registers, the guard spec compares registry and DOM). Space/Enter belong
  to whatever has focus; Cycle Start needs gate `run` and no open editor;
  jog key-up is never filtered.
- **The editor buffer belongs to its file** (`{id, path, original}`): an
  external program change raises a conflict banner, Save writes only the
  session's file, CodeMirror's view creation is bound to the session,
  Discard asks when dirty. Browse/Unload/Upload are disabled while editing.
- **Keypad field contract**: one number token per literal (`1.2.3` is
  refused, never prefix-parsed), `validateEntry()` is the single
  admissibility check for readout, OK and `confirm()` (min/max/integer,
  never clamped); empty is 0, shown as "= 0". Sessions have an owner
  (`ownerId`), the owner's veto at confirm, focus returns to the owner.
- **Upload never replaces silently**: `POST /upload?overwrite=0|1`, the
  no-replace publish is an `os.link` (409 on a clash, exactly one winner of
  two concurrent uploads), a filesystem that cannot link REFUSES — no copy
  fallback, since it would expose a partial file under the final name.
- **Request correlation**: every command carries a per-tab `req_id`; the
  gateway echoes it on every reply path (ok, invalid, arm, preempted,
  superseded, queue-full). Dialogs close only on THEIR reply; `send()` /
  `fire()` return the id or null (nothing sent → never a pending).
- **Strip band always reserved**: landscape `overflow-x: scroll`, portrait
  `overflow-y: scroll` (not `scrollbar-gutter: stable`: the strip is a
  `<fieldset>` whose inner scroll box ignores the gutter in Chromium — the
  sticky Safety section measured 252 → 262 px when the overflow vanished).
  The layout gate measures the frame's outer and inner sizes across every
  strip state, with two negative controls, in a test browser that SHOWS
  scrollbar bands (`ignoreDefaultArgs: ["--hide-scrollbars"]` — headless
  Chromium hides them, which had made the whole gate vacuous).
- **Default camera framing** = max(travel rule, model sphere + near) about
  the travel box's centre, for both projections and Reset's endpoint; the
  promise is the DEFAULT frame only (no camera-collision system).
  `polygonOffset` untouched.
- **Offsets Clear / Clear All** are hold-to-fire (probe tier) like Zero /
  Home; a hold is bound to its target (`holdKey`) and its gate for its whole
  duration; a short tap says "Hold to activate", a busy-latch drop says
  "Busy — try again" at the control.
- **Gates follow the backend** (home* → zero, set_probe_vars → ready,
  clear_wcs/set_wcs → probe, confirm_tool_change → armed, sent once per
  request); no raw `send()` for a state-changing command remains in the
  panels. A missing compensation grid is a state (`ok, comp_grid: null`),
  not an error toast.
- **Design system**: z-index scale, `.dialog.md.wide`, `.overlay-card.warn`,
  `.btnHint`, `.warnBanner`/`.errorBanner` global, `--viewcube-size`,
  `wcs.ts`, `DEFAULT_AXES`; the CSS linter is nesting-aware, parses
  `color-mix()` arguments and has fixtures pinned in the offline gate.

Implementation review round 1 (Codex, same day, UI-I01–I09) added three
rules:

- **Catalog components are single-root.** A Teleport next to the button in
  `MachineBtn` (the hint) and next to the input in `MachineInput` (the
  glyph) made both fragment roots; Vue then no longer stamps the parent's
  scoped-CSS id on the rendered element, so every `.nkKey`/`.tkKey`/
  `.safetyBtn`/`.mdiInput` rule silently stopped applying. The hint and the
  glyph are ONE app-wide element each (`btnHint.ts`, `inputSession.ts
  inputGlyph`), rendered once by `FloatingOverlays.vue`.
- **Leaving an input session is decided by the pointer first.** A
  pointerdown outside every input area hides the helper (number keypad and
  text keyboard alike); focus ARRIVING outside the owner's area (Tab out of
  the field or out of a key, in either direction) hides it too. A
  pointerdown on another owner's field is a switch, not a leave: hiding on
  the pointerdown re-flowed the strip between finger-down and finger-up
  (the number keypad's owner section moves when the other sections return)
  and the click landed on a different control. Consequently a tab TAP
  closes the helper (draft kept); the hidden-owner LOCK is the backstop for
  non-pointer hiding only. The owner's veto is asked fresh at confirm
  (DOM visibility is not reactive), and an offset cell is its own owner.
- **Portrait text keyboard at 150 % on 900 × 1200 does not fit** without
  scrolling: the sticky SafetyStrip (263 px) and the wrapped header (90 px)
  leave ~370 px under the title, six 44-px content rows alone need 284.
  Measured, not claimed: page/action/navigation rows stay within the
  viewport, 2.5 content rows sit below the fold and are reached by the
  strip's own scroll. Folding the navigation row (−48 px) cannot close a
  ~120 px gap; a smaller key or a wider strip is excluded by the plan, so
  the acceptance rule for 150 % is recorded as this measurement — open
  with the reviewer.

## 2026-09-20 evening — Implementation review round 2: the focus return is a guarded transition, drafts end with their owner, the portrait keyboard fits at 150 %

Codex's second round (docs/reviews/ui-optimierungen.implementation-review.md)
closed six of nine findings and kept three open; all three are fixed here.

- **The focus return after keypad OK/Cancel is a guarded transition**
  (UI-I06, raised to P1). The field's own confirm disables it for the busy
  latch, the DOM `disabled` lands a render later and drops the focus the
  field just took; between the latch's end and the fixed 300 ms re-focus
  timer the document was unfocused — and an unfocused document is where the
  shortcut map reads Space as Cycle Start (`touchoff` followed by
  `cycle_start`, 3 of 3 in the review's probe). `returnFocusTo`
  (inputSession.ts) sets `focusReturn.pending`, which the modal guard
  includes (nothing but E-Stop passes), until focus has LANDED: on the field
  as soon as it can hold it again, on whatever the operator focused
  meanwhile (another owner is never robbed), or on the strip when the field
  is gone or not focusable — decided per animation frame against the live
  DOM, 2 s backstop, no fixed delay. The regular test hammers Space from the
  confirm until the field holds focus.
- **A draft ends with its OWNER's context, and the busy latch is not an
  end** (UI-I05). `''` is a draft (the entry after C is the value 0, shown
  "= 0"); `closeKeypadIf(owner)` drops the owner's draft whether or not it
  holds the keypad and closes only its own session; `dropDrafts(match)`
  ends a panel's cells at once (OffsetPanel gate end / unmount). Making the
  drop owner-scoped exposed a rule the wave had left implicit: the busy
  latch after ANY `fire()` closes every busy gate for 200 ms, so "disabled
  = owner end" would have wiped every filed draft on every neighbour's OK
  (and the UI-15 draft rule would have been void). "Gate end" is now
  `!can[gate] && reason !== CLIENT_REASONS.settling` — the client overlay
  already names the latch. Side effect, intended: the active session no
  longer dies to a sibling's command latch either.
- **The portrait keyboard fits at 150 % on 900 × 1200 — by folding the
  Safety detail, and the readout stays in view** (UI-I08). The plan's
  criterion (`bottom(.tkStrip) ≤ innerHeight` at 100 % and 150 %) is back
  in the test. What fits it: SafetyStrip folds its status detail (172 CSS
  px) while a helper is open in portrait — title and the three safety
  buttons stay, the banner names the machine state. A four-row compact form
  was measured first and rejected: it fits with a three-line header
  (1173/1200) and misses by 17 px with a four-line one (1218/1200), and the
  header's wrap count at 600 CSS px follows its pill texts (the NET latency
  pill flipped it between two runs). The fold leaves ≥ 47 CSS px for that.
  Second finding of the same measurement: the MDI line — the keyboard's
  readout — sat below the fold at 150 %, because the portrait viewer's
  fixed 500 px floor left the side pane 126 px (less than its two-line tab
  row). The floor is `min(500px, 45%)` of the content column now (not
  binding at 100 % on the fixture — references unchanged); a percentage,
  not `vh`, because Chromium does not scale viewport units under CSS `zoom`
  (the tests' 150 % emulation). Not claimed, measured: a NUMBER keypad
  under its strip owner section at 150 % (Setup 343 + keypad 313 CSS px)
  still needs the strip's scroll — the plan never promised it.

## 2026-09-21 — Implementation review round 3 + UI-I10: owner gates without the latch, keys act on click, portrait edit mode folds

Codex's third round (docs/reviews/ui-optimierungen.implementation-review.md)
kept two P2 findings open and its follow-up audit added a P1; all three are
fixed here. The UX proposals it filed alongside (UX-01–UX-12) are decisions
for the operator and were not implemented.

- **An input owner's context follows the OWNER gates, not the displayed
  reason** (UI-I05). Round 2 exempted the busy latch by reading the reason
  map, where "settling" outranks a backend reason — so a real revocation
  INSIDE the 200 ms latch was invisible and a draft outlived its context.
  `OWNER_PERMISSIONS_KEY` / `useOwnerPermissions()` is the backend's
  classes under armed and sim WITHOUT the latch term; `MachineInput`
  (`ownerEnded`) and `OffsetPanel` (`gateEnded`) watch that. The latch
  alone still keeps drafts; a revocation inside it ends session and drafts.
  Harness fact: the status store applies frames per animation frame, so a
  close and re-open within one frame is no state — the regression tests
  space the two frames 50 ms apart.
- **Keys act on click** (UI-I10, P1). Both helpers' keys acted on
  `pointerdown`, and the number keypad's root confirmed on Enter whatever
  key held focus: real Tab to Cancel + Enter sent the touch-off; Enter/Space
  on a Tab-focused text key did nothing. Now every key acts on the CLICK —
  the one event a pointer and the keyboard produce, exactly once — with
  `pointerdown` default-prevented so a press never moves focus off the
  owner field or the keypad root; the root handles Enter/Space only while
  no key holds focus (the entry itself). Escape stays E-Stop, the shortcut
  map keeps handing activation keys to the focused element, the modal
  guard stays up.
- **Portrait edit mode folds the idle program controls** (UI-I08, second
  half). With the editor as the keyboard's owner, the side pane at 150 % on
  900 × 1200 had 13.5 px left for the editor host — the first line was
  clipped by `overflow: hidden` while a viewport-rectangle check passed.
  `compactEdit = isPortrait && editing && !can.pause && !can.resume` folds
  the file ops (all disabled by the session guard), the run controls
  (Start/Step say "Finish or discard the edit first") and the progress row;
  a running or paused program brings Pause/Abort back, and the banner
  carries Abort in any case. Measured: 7.2 editor lines visible at 150 %
  (22.4 at 100 %), first line, Save, Discard and the reference search field
  hit at their centres. Landscape is unchanged. The acceptance judges
  readouts by `elementFromPoint`, never by `toBeInViewport` alone.

## 2026-09-21 evening — Implementation review round 4: an explicit close returns focus, the MDI line has one writer, text fields carry a field contract

Codex's fourth round (docs/reviews/ui-optimierungen.implementation-review.md,
"Codex · Implementierungsrunde 4") confirmed UI-I05 and UI-I08 closed, left
the UI-I10 close path open (P1) and added UI-I11 (P2); the operator's report
that the MDI line is offered as a login field (Firefox on macOS with the
Apple password manager) became UX-13. Plan: Fassung 4 of
docs/reviews/ui-optimierungen.plan.md — this is WP-A of five packages; the
UX packages (X + Discard on the number keypad, action labels on Arm/Power,
save status, reachable disable reasons and help, hold hints) follow as
WP-B … WP-E, one commit each.

- **An explicit close returns focus through the guarded transition.** The
  text keyboard's X activated by Tab + Enter/Space unmounted with focus on
  it: focus fell to `body`, the helper's modal guard fell with the session,
  and the next Space sent `cycle_start` (Codex, 6/6). `TextTarget` gained
  `focusEl()` (the owner's element — the field, the CodeMirror content) and
  `closeTextSessionByOperator` reads it BEFORE the session ends and hands it
  to `returnFocusTo`, the same rAF-polled transition the number keypad uses
  (`focusReturn.pending` keeps the guard up until focus has landed). Only
  the X and a plain text field's Done take this path; the leave paths
  (outside pointerdown, focus arriving outside, a switch) never pull focus
  back — that would rob a target the operator chose. A pointer close
  already holds focus on the field and ends at the first frame.
- **The MDI line sends on keydown and hands focus back after a send.** The
  line sent on `keyup.enter`: after the focus return, the keyup of the very
  Enter that activated the X would have landed in the line and sent the
  draft the operator was only closing the helper on. `onMdiKeydown` sends
  on keydown (`e.repeat` and an IME's committing Enter never send) and the
  keyup meets no handler. The send also disables the line for the busy
  latch and drops the focus it held — an unfocused document is where Space
  is Cycle Start (the UI-I06 class) — so `useMdiHistory`'s `afterSend`
  returns focus through the same guarded transition; the regression test
  turned this up when ArrowDown after a send met no field.
- **One writer per text field.** The MDI line was the only text caller
  bound `:value` + `@input`; `MachineInput`'s text branch carried
  `v-model="model"` beside `v-bind="attrs"` — two writers on one element:
  `useModel` ran local-mode for a `value` caller (its emit reached nobody),
  `vModelText.mounted` blanked the field and `patchProps` re-asserted the
  caller's `value` on every patch. Every physically typed character was
  lost (Codex, 3/3). The MDI line is `v-model` like every other text field
  (one ref for the physical keyboard, the on-screen keys and the history),
  and the text branch is attrs-first with ONE writer like the number
  branch: `:value` = the caller's `value` if it passes one, else the model;
  the native input event writes the model (`update:modelValue` for
  v-model callers), a `:value` caller's own `onInput` stays bound through
  the attrs. IME composition is write-through on purpose: skipping model
  writes while composing would let an unrelated patch clobber the
  composition. The commit names the topology, not a losing interleaving —
  the interleaving could not be pinned statically; the regression test is
  the arbiter.
- **Field contract (UX-13).** Every catalog input is a technical field:
  `autocomplete="off"`, `autocorrect="off"`, `autocapitalize="off"`,
  `spellcheck="false"`, `name` = the catalog key (`mdiText`, `search`,
  `toolEdit`, …) and an accessible name — `aria-label` from the `label`
  prop (which reached only the helper's heading before) or a wired
  `<label for>` (tool editor, macro editor, macro run dialog). 0 of 14 text
  fields had an accessible name; 1 of 14 a wired label. No manager-specific
  attribute (`data-1p-ignore` is 1Password's). NOT claimed: that the
  password manager stops offering the line — `autocomplete="off"` binds no
  manager; the acceptance is the operator's, in Firefox/macOS with the
  iCloud Passwords extension on and off and in a fresh profile.
- Tests: keyboard-guards "an explicit close by keyboard returns focus …"
  (X by Enter and by Space, Done, the editor's X; the next Space types),
  input-session "physical typing into the MDI line …" and "field contract:
  …" (a DOM scan across four surfaces, ≥ 4 fields). No component unit
  test: `@vue/test-utils`/jsdom are not in the tree (Vitest runs in the
  node environment) — a DOM environment is a separate decision.

## 2026-09-21 late — UX action contract (WP-B of Fassung 4): X hides, Discard discards, every close is named

Codex's UX addendum (docs/reviews/ui-optimierungen.review.md, UX-01–UX-06)
with the operator's decisions of 2026-09-21. Plan: Fassung 4, WP-B.

- **Both helpers close the same way.** The number keypad had two leave
  semantics (Cancel discarded, outside/Tab kept) and no close at all; the
  text keyboard's X only hid. Now: the X hides and KEEPS the entry as the
  owner's draft on both helpers (`closeKeypad(true)` + the guarded focus
  return), `Discard` is the number keypad's explicit throw-away (the old
  Cancel), `Apply` confirms (was OK — visible label = the action, UX-04).
  Layout without a new row: landscape column 6 = X · Discard · ═ · Apply
  (Apply one row, was two), portrait row 5 = X · Discard (2 cells) · ═ ·
  Apply; `.nkKey` drops the size's horizontal padding like `.tkKey` (a word
  in a 44 px cell had 16 px). `Clr` (was the red `C`) is neutral — it clears
  the unconfirmed entry, no danger — and every key carries an accessible
  name (UX-03); the text keyboard's Enter for plain text reads `Done`.
- **A close is a named control.** 17 `type="close"` buttons rendered a bare
  `×` (announced "times"); three of them were not closes. Every close
  carries a Lucide `X` at 14 px (16 px grew each dialog header by 2 px —
  the visual references caught it) and a contextual `aria-label`/`title`;
  `scripts/audit-scoped-css.py` gained the `CLOSE` category with a fixture
  in the audit-css gate, so a nameless close fails the offline run. Remove
  binding (KeyboardTab) is a `Trash2`, Reset color (Settings) a `RotateCcw`,
  both named for their target (UX-02/UX-05).
- **The tool editor asks before discarding.** Header X and footer Cancel
  run one check: unchanged → close; edited (snapshot on open) → "Discard
  changes?" with Keep editing / Discard, the G-code editor's dialog,
  registered as a modal (UX-02).
- **Reset/Clear name their target** in the accessible name — Reset view,
  Clear backplot, Reset feed/spindle/rapid override to 100 % (visible
  `100 %`), Clear MDI history (an inline action, no longer the dialogCancel
  type), Reset E-Stop — the visible word stays short where the context is
  unambiguous (UX-06).
- Tests: keypad labels re-pinned (Discard/Apply/Clear entry), the `×` regex
  in the guard specs is `Close .*`, new cases for the keypad X (tap and
  Tab + Enter) and the tool editor's ask (by click and by touch), the
  audit fixture `close.vue`.

## 2026-09-21 late — State and saving (WP-C of Fassung 4): Arm/Power name the next action, a settings save has a visible outcome

Codex UX-08 and UX-10 with the operator's decision of 2026-09-21. Plan:
Fassung 4, WP-C.

- **Arm and Machine Power are labelled with the next action.** `Armed`
  (a state, on a button whose click disarms, tooltip "Disarm") and `On`
  (click turns the machine off, no tooltip) become `Arm`/`Disarm` and
  `Power on`/`Power off` in the same `stable-width` pair, the pattern
  E-Stop/Reset already had; the state stays visible in the ok variant,
  the header pill and the status rows. The unacknowledged-trip case is the
  button's `reason` (tap/keyboard explanation) instead of a title. The
  smoke test pins the button by role and name; the layout gate re-measured
  the strip with the longer words: POWER OFF needed 89 px in an 83 px
  button, so the safety buttons drop the size's 12 px side padding to
  the tight token (78 px in 74 px remained in the 280 px portrait column,
  where the label now wraps onto two lines — the row grows for all three,
  inside the 150 % portrait budget the input-session test measures).
- **A settings save is never silent.** `saveSection` was fire-and-forget:
  a 300 ms debounce into a send whose reply nobody read, a silent return
  before the server's settings arrived, a console line when no saver was
  registered — under a header promising "saved automatically". A pure
  status module (`settingsSaveStatus.ts`) now holds what the last save
  did: pending → saving (the saver returns the `req_id`) → saved / error
  from the correlated reply that lcncWs routes by `req_id`; blocked before
  the server's settings; error on a null send or a lost connection. The
  Settings header shows it (`.saveStatus`, a global pattern: text carries
  the state, --ok/--danger underline it) next to a promise that names its
  exceptions; the macro editor says "Unsaved edit — Save or Cancel" in its
  action row (the gamepad wizard already has Save Profile).
- Tests: vitest `settingsSaveStatus.test.ts` (six transitions incl. two
  sections in flight, a foreign reply, connection loss), e2e in
  keyboard-guards with the mock's correlated replies.

## 2026-09-21 late — Explanations reachable (WP-D of Fassung 4): one explain path for every control, help as a popover

Codex UX-09 and UX-11. Plan: Fassung 4, WP-D.

- **One explanation path.** MachineBtn explained a dimmed button (U-06 /
  R-05: a `.btnTip` wrapper with title, tap and Enter/Space into the message
  center); the five form controls only set `disabled`, and JogStrip and
  SetupStrip hand-rolled the same pattern on two labels. `gateExplain.ts`
  holds the rule once — the caller's reason while it disables the control,
  else the gate's from the reason map, offered only while armed — and every
  control uses it. Label-rooted controls (MachineToggle, the Plane radio's
  label) carry the affordance on their root; input-rooted controls
  (MachineInput, MachineSelect, MachineSlider, MachineRadio) must stay
  single-root (a wrapper would move `.mdiInput` / `input.setupInput` off the
  input) and cannot be focused while disabled — they explain on
  `pointerdown` and carry the reason as their title. Chromium ≥ 116 and
  Firefox ≥ 105 deliver pointer events to disabled form controls (the test
  taps the disabled MDI line with a real pointer); keyboard reach for a
  disabled input and Safari are the documented limits. A control's OWN gate
  is what it explains: the Spindle strip's `ready` fieldset dims the coolant
  toggle, but the toggle's reason is its `override` gate's — the test caught
  the difference.
- **Help is a popover, not a hover title.** `HelpIcon` gains `label`
  (`Help: Kinematics frame`, `Help: Go to positions` — a page with several
  helps no longer reads "Show help" repeatedly). The Kinematics-frame
  explanation moved from a 300-character title on a span into a popover
  with the three frames; the radios keep one-line titles. The three Go-to
  destinations are explained on the Setup section title — the action row is
  a three-cell grid with no room for a fourth element — and the buttons
  keep their titles as hover complements. Escape while a popover is open is
  E-Stop (capture) and closes it; expected, no registration needed.
- **The icon sits out of the flow, and it is 20 px on touch.** A help icon
  in a strip title costs height the 264 px section budget does not have:
  the touchoff geometry probe and the layout gate caught the Setup rows
  pushed out of the section. The icon is absolutely positioned at the
  title's right edge (top-anchored; centred it overhung the section edge)
  — and the probe found the touch icon 20 × 36: the generic touch button
  floor (`min-height: 36px`) overrode the declared 20 px square, so the
  icon reached 11.5 px into the first axis row. The touch rule now resets
  the floor; every HelpIcon on touch is the 20 px it was declared to be.
  The visual references were re-baselined with the icons in place.
- Tests: keyboard-guards "a dimmed control explains itself …" and "help is a
  tap-friendly popover …".

## 2026-09-22 — Confirmation patterns (WP-E of Fassung 4): every cancelled hold speaks, the arm-and-repeat counts down, destructive targets are named

Codex UX-12. Plan: Fassung 4, WP-E — the last package.

- **Every cancelled hold says so at the control.** Only a short tap showed
  "Hold to activate"; a slide-off, a drag-scroll cancel, a gate closing
  under the finger and a selection change cancelled the hold with a console
  line and a half-drawn fill that vanished ("sometimes it doesn't"). Each
  path now shows its own hint through the one app-wide `btnHint`; the
  gate case names the reason the explain path knows (`Unavailable — Machine
  off`). Hidden page and lost window focus stay console-only — nobody is
  looking at the control then. The touch-hold spec asserts the slide-off
  and the gate-closed hints, which it had claimed and not checked.
- **The contract shows before the first press.** A hold button carries
  `title="Hold to activate"` unless the caller names the action, and a
  thin track along its bottom edge (`Btn.vue` `.holdable::before`, beside
  the `.holding::after` fill it runs along; inside the box, no layout
  cost). It lives next to the fill in Btn.vue rather than style.css: only
  Btn renders holds. The visual references were re-baselined with the
  track on the Setup strip's hold buttons.
- **Arm-and-repeat counts down.** The gamepad wizard's Restart armed for
  a second press and silently expired after 3 s; the label now reads
  "Press again to restart (3 s)" and counts down each second
  (`aria-live="polite"`), reverting at 0.
- **Destructive targets are named.** Clear <fixture> / Clear All stay
  hold-to-fire (operator decision 2026-09-19, no dialog); their titles say
  "Hold to clear G54" / "Hold to clear all fixture offsets (G54–G59.3)"
  and Clear All's accessible name spells out the scope. The tool delete
  dialog is titled "Delete T12?" — the target in the title, not only in
  the body. Abort/Stop/E-Stop remain immediate.

## 2026-09-22 evening — Review round 5: a save status per section and revision, a help popover placed from its real layout

Codex implementation round 5 on the closed wave (`ac0f918`): UI-I12 and
UI-I13, plus the UX-09 wording.

- **A save's status is a ledger, not a flag.** `settingsSaveStatus.ts` kept
  one global state and a set of request ids: the first ok reply that
  emptied the set said "Saved" — over a refused keyboard save (another
  section's ok wiped the error) and over a keyboard change still in the
  300 ms debounce (the OLD revision's ok; the new one never sent — a 46 ms
  window, three of three probes). Now every change is a REVISION per
  section; a reply confirms or fails exactly the revision it was sent for;
  a section reads saved only once its latest revision is confirmed; a
  failed or blocked section stays in the header, named
  (`Save failed — keyboard: …`), until its own retry succeeds; the header
  shows the worst section (failure > block > saving > saved). A lost
  connection fails every unconfirmed revision, in flight or in the
  debounce, and leaves confirmed sections alone.
- **The popover is measured after layout, in one coordinate space.**
  `HelpIcon` positioned in `beforetoggle`, when the popover is still
  display:none and reads 0 × 0: the fit check was vacuous and every popover
  opened below its trigger — the Setup help ran 72 px off a 900 px
  landscape and 716 px off a 1200 px portrait at 150 %. Under CSS zoom the
  viewport-px rect was written as the element's own CSS px (×1.5 off), and
  a stale inline `left` narrowed the shrink-to-fit box (309 for 336). Now
  `beforetoggle` schedules the placement for the next animation frame —
  after showPopover() put the element in the top layer, before that frame
  paints — the inline left/top/max-* are reset, the popover's own rect is
  the size, `helpPlacement.ts` (pure, unit-tested) decides below / above /
  the roomier side with a capped height and an inner scroll, and the result
  is divided by the CSS zoom (`currentCSSZoom`, else the rect/offset ratio).
  The popover reads in body typography whatever `.sub` title it sits in:
  the heading's uppercase and semibold inherit through the DOM even into
  the top layer (`--fw-regular` joins the weight tokens).
- **UX-09 is partial, and the plan says so.** Fassung 4 called
  `MachineRadio` label-rooted; it is input-rooted like
  MachineInput/Select/Slider and explains on pointer + title only. A
  focusable explanation directly at a disabled input stays on the
  follow-up list; the buttons and the section gate explain the same reason.
- Tests: vitest `settingsSaveStatus.test.ts` (ten cases incl. the two
  review sequences, superseded failures, two failed sections named),
  `helpPlacement.test.ts`; e2e keyboard-guards: the two save sequences
  against the mock's correlated replies (the pre-flush window sampled
  until the second request is out) and the popover geometry at
  1280 × 900, 900 × 1200 and 900 × 1200 at 150 % (touch, first opening).

## 2026-09-22 night — Review round 6: the page-hide save is confirmed by the server's state; taps at measured coordinates

Codex implementation round 6 on `7f50dd1`: UI-I12 rest, plus the unstable
help-close case in the gate.

- **A beacon is a hand-off, not a confirmation.** A change still in the
  300 ms debounce when the page is hidden leaves through
  `navigator.sendBeacon` (`flushPendingSaves`) and its timer is cleared —
  no WS request and no correlated reply will ever settle that revision, so
  the ledger read "Saving…" forever (Codex, 3/3). Now the flush notes the
  hand-off: the revision is `unconfirmed` ("Sent on page hide — not yet
  confirmed") until the gateway's next FULL settings blob carries the
  section — `settings_changed` after the HTTP save (the status loop
  broadcasts the whole store on every version bump), `settings_init` on a
  reconnect. Equal to what was sent (stable JSON, key order free) → saved;
  different → "page-hide save not on the server — change it again", an
  error a later matching blob corrects (a broadcast raised by another
  client can precede the beacon's own). A refused `sendBeacon()` is a
  failure; a lost connection leaves a beaconed revision unconfirmed — its
  transport was HTTP, the reconnect's blob decides. The store saves a
  section verbatim (`settings_store.save_section`), so the comparison is
  exact.
- **The gate's unstable help close was the harness, not the product.**
  In Codex's loaded full run the 150 % case failed at the CLOSING tap:
  Playwright's own scroll-into-view under CSS zoom re-scrolled the strip
  between the two taps (the icon at 712 → 1171 px), the UA's light dismiss
  closed the popover on the first touch beside the trigger (it runs before
  Playwright's hit-target interception can stop the event), and the
  retried tap re-opened it. The regular cases now dispatch the touch at
  MEASURED coordinates once the icon has held still for 300 ms
  (`tapSteady`); Codex's resize-and-reopen probe is a regular case.
- Tests: vitest `settingsSaveStatus.test.ts` (16 cases; the beacon path
  incl. a differing then matching blob, a refused hand-off, connection
  loss, supersession, `stableJson`), e2e keyboard-guards: the simulated
  hidden/visible cycle with a routed beacon and the two blobs; the three
  geometry cases with steady taps; the resize case.

## 2026-09-23 — Review round 7 and the consistency review's defects (Fassung 5, WP-F1–F4)

Codex round 7 (UI-I12 rests A/B) and the two reproduced defects of the
consistency review (UI-K15, UI-K16); operator decisions of 2026-09-23:
defects now, the design contracts UI-K01–K14/K17 as their own wave after
the merge; UX-13 by a diagnosis switch in the operator's browser.

- **A settings blob shows only written states.** `SettingsStore` mutated
  its cached dict before writing; a failed write (disk full, the
  refuse-to-clobber guard) answered 409 but left the unwritten value in the
  cache, the next `settings_init` carried it, and the page-hide
  confirmation read "Saved". Every change is now prepared on a deep copy
  and becomes the cache only after the write. Old mutation, new meaning:
  the round-6 fix made the blob a confirmation.
- **The blob is complete, so absence is an answer.** A beaconed section
  missing from `settings_init`/`settings_changed` is not on the server
  (error, corrected by a later matching blob) — skipping it left a lost
  first beacon "unconfirmed" for good.
- **A readout that can grow must wrap.** The named failure made the
  nowrap `.saveStatus` take its width from the hint beside it; the Settings
  header grew to one-word lines and buried the tabs (the new e2e case could
  not click the Abort cell). The CLAUDE.md lesson about nowrap flex items,
  again.
- **List what can be opened.** `list_files` checked the opened folder but
  listed every child; `entry.is_dir()` follows symlinks, so the shipped
  `nc_files` links into `/usr/share/linuxcnc/ncfiles` were offered and then
  refused as "Invalid directory" with a Retry that could only fail. The
  listing now applies the open/load rule per child (the tool browser did
  already), and a 400 offers no Retry (`browseFailure.ts`). Offering the
  system examples would be a configured extra read root — never a bypass.
- **Every way out of a form asks the same question.** The Settings macro
  editor and the gamepad wizard live inside the Settings panel; X, the
  backdrop and a header switch to another dialog unmounted them without a
  word. One guard (`guardSettingsClose` in `useDialogState`, asked by
  `openDialog` and `closeSettings`) shows the tool editor's "Discard
  changes?". A running tool-library import keeps its dialog until the reply
  — hiding it had cancelled nothing.
- **UX-13 is diagnosed in the browser that shows it.** The field contract
  (WP-A) did not stop the Apple Passwords extension on the MDI line. No
  documented opt-out exists for it and the extension is not available
  here, so `?mdiField=` offers one-feature variants; the operator's report
  decides WP-F5 (adopt the quiet variant, remove the switch).
- Deferred with reasons: dialog focus management and `role=dialog`
  (UI-K11) belong to the design wave's DialogFrame; FA-01–FA-04 stay their
  own wave.

## 2026-09-23 evening — UX-13 closed by the operator's variant test (WP-F5)

The temporary `?mdiField=` switch (9360439) let the operator vary one
feature of the MDI line at a time in the browser that showed the problem
(Firefox/macOS, Apple Passwords extension). Round 1: of eight variants
only `noplaceholder` stayed quiet. Round 2, placeholder texts: "MDI
command (↑↓ history)" and "↑↓ history" quiet, "G-code (↑↓ history)" popped
up. The trigger is the word "code" in the placeholder — the extension
takes the field for a verification-code field; the tool search ("Search
tools…") and the reference search ("Search codes, names, descriptions…",
plural and a search field) never did. The MDI line reads "MDI command
(↑↓ history)", the switch is removed, and the field-contract scan refuses
the word "code" in any text-field placeholder. The general field contract
(autocomplete=off etc.) stays: right for technical fields, but it was not
what this extension keyed on — a reminder to find the trigger in the
browser that shows the symptom before calling a heuristic fix done.


## 2026-09-23 night — Tabs reconnect through an HTTP gate, not by blind WebSocket retries

Operator report: after a fresh suite start or a LinuxCNC restart tabs sat on
"Disconnected — reconnecting automatically", existing tabs often never came
back, a manual refresh helped only sometimes. The trace (browser telemetry +
gateway, every launcher start since 09-19) showed reconnect attempts hanging
exactly 3001–3017 ms — even against a CLOSED port, which answers with an
immediate reset — and the first Mac Firefox tab connecting 58 s / 41 s after
the boot (09-19 21:59, 09-23 19:46); three manual reloads in a row failed the
same way.

Cause, from Firefox's `nsWSAdmissionManager` (source read, not guessed):
every failed WebSocket connection is remembered per IP:port in the BROWSER
process — 200–400 ms, ×1.5 per failure, capped at 60 s, kept across reloads,
cleared only by a successful connection — and the next attempt is held for
that long; and only ONE WebSocket per IP ADDRESS, across ports, may be
connecting or held at a time. The worker retried the socket every 5 s through
an outage, which ran the hold to 60 s; after the restart its 3 s connect
timeout cancelled every held attempt before it reached the network. In dev,
Vite 7's "Polling for restart" ping — a WebSocket to :5173 with no timeout —
sat in the same per-IP slot and queued the gateway socket (:8000) behind it.
The 3 s timeout itself dated from the Vite-proxied socket, which no longer
exists (the socket goes straight to the gateway).

Decision: after a close the worker (`wsWorker.ts`) asks `GET /ready` over
plain HTTP — an empty 204, no token, its own `Access-Control-Allow-Origin: *`
so no origin allow-list can make it read "down" forever, off the per-request
trace like /telemetry — and opens the socket only once it answers (500 ms
after a dropped connection, 2 s after a failed attempt, then every 1 s).
HTTP never feeds the WebSocket backoff. The first connection of a page stays
a direct socket. The connect backstop is 10 s: a held socket is legitimate,
closing it only restarts the wait. The probe reports transitions only
(`ws.probe` down / still_down ≤ 1/min / up with the outage length). A
dev-only Vite plugin (`viteHttpRestartPing.ts`, operator decision) rewrites
the client's ping to the HTTP ping Vite's server still answers
(`Accept: text/x-vite-ping` → 204); a Vite update that changes the ping fails
the transform and its test against the installed client — never a silent
no-op.

Second defect in the same trace: one page emitted `ws.client_env` and then
made no connection attempt for four minutes — the worker never started and
the Worker had no error handler. `wsTransport.ts` now reports a worker that
fails to load or stays silent 8 s and respawns it (2 s, doubling to 10 s); an
error after the worker has spoken is reported only.

Chrome on the Mac never loaded the page at all (no Chrome/macOS user agent in
any trace since 09-19) while Firefox on the same Mac did: macOS's "Local
Network" privacy permission for Chrome, an operator setting, not the suite.

Measurement: `scripts/ws_reconnect_report.py` — per gateway boot and page,
seconds to the first open, attempts, and attempts the browser held
(`held_to`).

Live result (2026-09-24, suite run from the fix branch, LinuxCNC off 8.5 min
with Mac Firefox, Mac Chrome and VM Firefox tabs open): the old Mac Firefox
tab probed 479 times, reported `up` and opened its socket 0.8 s after the
gateway's boot (12 ms handshake); the tabs Vite then reloaded opened 0.8 /
0.9 / 0.6 s after their load; no attempt was held (`held_to` 0). The same
test on the old code the evening before: the Mac Firefox tab's attempts 45–51
were all held and cancelled, it connected only after Vite's reload, ~31 s
after the boot. Chrome was fast either way (it has no cross-port per-IP
queue). Telemetry events now carry a per-document `page` id: the report had
merged two tabs whose navigation starts, on two machines' clocks, fell within
the same instant.

## 2026-09-24 — Design wave WP-D1: one feedback channel per trigger

The live look of 2026-09-23 (UI-K18) found three answers to one question:
a help "?", a hold hint above the button, and — for a dimmed control — its
reason taking over the status line. The rule now (operator decision
2026-09-23): what a touch triggers answers AT THE CONTROL; the result of an
operation shows INLINE where it began (`.statusNote`); machine and system
state is the BANNER; the message center is the PROTOCOL.

- A dimmed control's reason is the control hint, placed from its rendered
  size inside the window (above, else below, clamped, zoom-aware), at most
  1.5–4 s by length and closed by the next touch or key anywhere. The
  plan's "quiet log entry" was dropped at the live look (operator
  2026-09-24): the message log is reserved for machine information, so a
  tap on a dimmed control writes nothing there. The hint and the "?" help
  popover are one card, which always wraps.
- Reasons are short — "why — what to do" in at most 60 characters, the
  same text a denied command replies (gateway `REASON_MAX_CHARS`, swept
  over random machine states; client `CLIENT_REASONS`; the CSS audit's
  `LONG_REASON`). The old ones ran to 190 characters of explanation.
- A class on a MachineBtn places it and never styles its interior: the
  `.btnTip` wrapper of a dimmed button takes the class, and interior
  styling there shrank and distorted the probe cells under TCP. Equal-share
  rows are grid tracks, not `flex: 1` (a flex basis of 0 floors at the
  button's padding, which the wrapper lacks). The layout sweep now covers
  the side panel's tabs and Probing sub-tabs in every machine state, with
  two new checks: content spilling out of a box that neither grows nor
  scrolls (the probe grid's Edge Width row on the Parameters separator)
  and a control crossing a separator.
- Refinement of N22: machine messages (`(MSG, …)`, NML errors) still take
  over the status line — they are machine state the operator must see; only
  the UI's own quiet entries stay off it.
- The banner has two tiers: red for safety, machine and connection, warn
  for program, preview and configuration. Each line is the state plus one
  recovery verb; the why (formerly a title only) is on top of the message
  center, which a tap on the banner opens. Every way out marks it read.
- A failed read explains itself in place; Retry only where retrying can
  help: the folder browser keeps `browseFailure` (400 = permanent, no
  Retry, the last listing stays); the tool table and the surface-map reads
  have no permanent class — their failures are transient — so they carry
  the one ungated `retry` button, the same in the Tools tab and the Tool
  strip (the strip had none).
- Explanations left the hover titles (invisible on a touchscreen): probe
  operations have a visible description line under the grid, stats rows,
  HUD warnings and the collision verdict carry `HelpIcon`s, and the CSS
  audit's `LONG_TITLE` category refuses a title over 90 characters.

### Live look, second round (2026-09-25)

- The probe-operation description line under the grids is gone again
  (operator: the glyphs are self-explanatory; it also grew the section).
  The grid section is a fixed 360 px (`flex: none`), and `layout.spec`
  checks that the parameters start at one height in every grid sub-tab —
  the Angle tab's Edge Width row had moved them 29 px down.
- One look for the "?". It was muted inside `.paramGrid` labels, `.sub`,
  `.label-muted`, the calibration/inline-param labels and stats labels,
  because those dimmed the whole box with `opacity`, which multiplies into
  every child. Muted TEXT in a box that holds a "?" is now a colour
  (`color-mix(currentColor var(--mix-muted), transparent)`, the same
  ratio). A DISABLED label keeps opacity — it must compose with a colour of
  its own (the stale Plane radio is warn-coloured and dimmed; a colour rule
  lost to `.val-status.warn` in the first attempt, caught by the visual
  references) — so MachineToggle holds its "?" beside the label, not in it.
  The icon brings its own `--gap-tight`; the three spacings seen (0, 4 and
  8 px) were containers spacing it.
- The "?" is a `span role="button"`: a `<button>` inside a disabled Gate is
  disabled, so help went dead and dimmed with its section. Reading help is
  no machine action. A disabled toggle's label was `pointer-events: none`,
  so its tap never explained why it was dimmed; it is tappable now.
- Help texts say what the value is and the one rule, in at most 120
  characters (the CSS audit's `LONG_HELP`, and 140 for the rendered text in
  the popover sweep). All 80 were rewritten; the longest was 704. Touch Z's
  was wrong: #3102 is the G53 Z of the setter surface (usually negative),
  not an approach height.
- Both program findings explain themselves where they are navigated: the
  limit violations' "?" moved from the HUD into the sim bar, next to the
  collision verdict's. The kinematics chip (`kinsModeChip`, Setup strip and
  HUD) carries a short `help` on its warning states, shown as a "?" — "off
  datum" had its explanation only in a 400-character title.
- A mode restriction is phrased positively: "Machine frame and Plane only"
  instead of "Not in TCP — select Machine or Plane", which read as a
  statement about the current mode (operator's example). The same for the
  Machine-frame and rotary touch-off reasons.
- Jog-speed value and unit are centred over their sliders (the number was
  right-aligned in its fixed slot, the unit line left-aligned).
- New guards: the help-icon "one look" sweep (effective opacity, colour,
  enabled, gap after the label, including a disarmed pass that must still
  open help), the jog-readout centring check, the parameters-in-place check,
  the `sliver-scroll` audit kind. Each was red on the defect it guards.
- A text and its "?" are one centred flex row wherever the "?" follows text
  in a box of its own (the kinematics chip, the HUD mode and warning lines,
  stats labels, the inline probe labels, `.textWithHelp` for the toggle text
  and a heading). `vertical-align: middle` centres on the x-height — 1.25 px
  below uppercase chip text in Firefox — and an inline box is a line-break
  opportunity, so a narrow chip could drop the "?" onto a line of its own
  (operator: "not on the same line"). The look sweep now also measures the
  kinematics chip and the HUD line in the "off datum" state, and the "?"
  centre against the text's.
- In portrait the Setup strip's work-offset group is a row; the chip's "?"
  beside "WCS" narrowed the radios to two per row (+32 px, caught by the
  visual references). "WCS" now stacks above the chip in one head cell: the
  section is as tall as before or shorter, three radios per row.
- Not reproduced: a 1 px sideways scroll of the portrait safety section.
  Ten portrait sizes at DPR 1 and 2, in Firefox and Chromium, with mock and
  live data, including fractional overflow the rounded `scrollWidth`
  hides. But the new `sliver-scroll` check found the same class in the
  Offsets tab on its first full run: the 5-axis table (6 value columns)
  was 4 px wider than the reference pane (60 + 6 × 76 = 516 in 512). The
  name column is 56 px now (its widest label, "G59.3", needs 36 + padding).

### Live look, second round — the portrait Safety section (2026-09-25)

The operator saw no sideways scrollbar after a restart, but a large gap on
the left of the portrait Safety section: Jog's buttons sat closer to the edge.

- Root cause: source order. The portrait rules for `.safetyStrip` (padding,
  sticky edge, the near-edge fade) stood in `style.css` BEFORE its base
  rules — same specificity, so the base won and every portrait declaration
  it also set was dead: since `7621cb7` (2026-08-07) the section's content
  started 8 px further in than every other section, since `19f4147`
  (2026-08-08) its scroll fade kept the landscape geometry (off the right
  edge) instead of hanging below the pinned section. The block now follows
  the base rules. No footprint check could see it: a rule that never
  applies leaves no changing control behind.
- The sideways scroll WAS real, and larger than a sliver: the two status
  columns (sized at their widest state words) need 255.8 px in the 13 px
  test font — 0.2 px of reserve in the 256 px landscape box, 10–20 px short
  in portrait (254 px, minus 8 for the dead padding, minus 10 for the touch
  scrollbar band). `scrollWidth − clientWidth` reads 2–12 px because it
  leaves out the end padding. The earlier probe looked only for 1–6 px and
  reported "not reproduced" — wrong; overlay scrollbars (macOS, GTK) hide
  the bar until one scrolls, and a narrower platform font shrinks the
  overflow to the operator's 1 px.
- Fix: the rule between the columns and the label–value gap inside them at
  `--gap-tight`, the status box's side padding `--gap-tight` in portrait:
  240 px of need, 4 px reserve on the touch tablet, 14–16 px elsewhere.
  Stacking the columns in portrait fitted them too and was rejected by
  measurement: the pinned section grew from 25 to 35 % of the strip, at
  150 % from 45 to 60 % (365 of 604 CSS px). The first record of this said
  "540 of 603 px" — a unit mix (the section's zoomed rect over the strip's
  unzoomed clientHeight), caught when the 150 % guard would not go red.
- Guards, each red on its defect first: the CSS audit's `MEDIA_SHADOW` (a
  declaration in an `@media`/`@supports`/`@container` block that a later
  same-selector rule outside one overrides, shorthands included; scans
  `style.css` too) — 8 hits on the old order; the layout audit's
  `sideways-scroll` (any sideways overflow inside the strip) — 12 px on the
  old layout; `layout.spec` portrait: one content column for every section,
  the fade below the pinned section, the status columns side by side with
  ≥ 2 px reserve, the pinned section ≤ 30 % of the strip (35 % stacked) and
  ≤ 55 % at 150 % (60 % stacked), no sideways overflow at 150 %.
- Open: which face `system-ui` resolves to in Firefox on macOS (the operator
  sees a different font than in Chrome). Asked for the rendered font names;
  a web font would be a D8 decision.

### The UI font ships with the app (2026-09-25, operator decision)

The operator could not name the fonts their browsers render and asked
whether we had not already fixed the font to be browser-independent. We
had not: since 0841e59 (2026-09-19) the visual references injected a
test-only DejaVu Sans, while the product used each machine's system font —
San Francisco on macOS, DejaVu Sans on the Linux VM (no semibold: the 36
semibold places rendered bold there), Segoe UI on Windows. The layout tests
measured DejaVu, the operator saw San Francisco; the Safety status columns
had zero reserve in one and scrolled in the other. Decision (offered with
DejaVu, later-in-D8 and keep-system as alternatives): bundle Inter, now.

- Inter 4.1 (SIL OFL 1.1), the variable WOFF2 (352 KB, weights 100–900)
  behind one `@font-face` in `style.css`, first in `--font-sans`,
  `font-display: block` (a local file loads in milliseconds; a swap would
  re-flow every strip once). The full face, not a latin subset: the UI uses
  arrows, triangles, ×, ⏎ and °, and a per-glyph fallback would bring the
  per-OS metrics back. The one UI glyph Inter lacks is the keypad's "═".
- Found on the way: troika-three-text labels had no font. troika then
  resolves its fonts through unicode-font-resolver from cdn.jsdelivr.net at
  run time — on a machine without internet the toolpath-bounds, probe and
  plane labels never laid out (proved: with every foreign request aborted,
  no glyph atlas appeared). Every `new Text()` now sets `LABEL_FONT_URL`, a
  static Inter Regular WOFF (196 KB; troika reads no WOFF2 and no variable
  axes). Guards: the viewer spec aborts and records every request to
  another host and requires the labels' glyph atlas; `labelFont.test.ts`
  scans every `new Text()` for the assignment (the probe surface map has no
  e2e path). The ViewCube's canvas used `sans-serif`; it reads the same
  stack and redraws once the face has loaded.
- The references and the layout tests now render the shipped face; the
  test-only DejaVu files are gone. Inter is narrower than DejaVu, its line
  box a little taller: buttons grew about 1 px, the portrait Step radios fit
  three per row. All 32 references renewed after a side-by-side look at 9
  of them (one per profile and viewport, both plane-stale Setup images, two
  tool dialogs); every image also passes the layout audit.
- Noticed while comparing: the TWP chip's "?" (added in D1) was missing
  from the desktop plane-stale reference and still passed — a 12 px icon
  is under the comparison's 0.2 % pixel tolerance, and the layout audit
  counts `button`/`input`/`select`/`textarea`, not a `span role="button"`.
  Follow-up for D10: count `[role="button"]` in the audit's controls.
- The code surfaces followed on the operator's yes (same day): JetBrains
  Mono 2.304 (SIL OFL 1.1), the static regular and semibold WOFF2 (92 and
  94 KB) — the syntax highlighting uses exactly those two weights, no
  italic — first in `--font-mono`. It covers every character the code
  surfaces show but an em space. `bundledFonts.test.ts` requires both font
  stacks to start with a bundled family and every face's file to exist.
- Operator decision the same evening: Start, Resume, Step and Run from
  line's action become hold-to-fire in D6 (`holdKey` = the program, plus
  the line for Run from line); Pause and Abort stay taps; the Space
  shortcut stays instant (K13 follow-up). Recorded in the plan's D6.

### WP-D2 — one dialog frame (2026-09-26)

Plan Fassung 3, UI-K11, K16(3), UI-D01, UI-D06, Anhang B. Five commits:
infrastructure with the scan red, then App's eight dialogs, then the
rest, then the audit guard.

- `DialogFrame.vue` is every overlay: 22 hand-built overlays had 22 close
  paths, three registration styles and scrims over half the screen. The
  frame owns the role and name, the tier, the registry and the dialog
  stack, the initial focus of Anhang B, the guarded focus return and one
  close policy per kind (info / confirm / form / host / flow, plus `busy`).
- The focus scope (UI-D01): Tab reaches only the topmost dialog, its own
  input helper, the safety strip and the banner's Abort / Acknowledge. No
  `inert` and no native `<dialog>` — either would cut the safety strip off
  or turn Escape into a cancel. A pointer still reaches the strips below
  the content area, as before.
- A dialog opening over another PAUSES the helper of the one below
  (UI-D06): the keypad's entry is filed as the owner's draft (the empty one
  included) and comes back exact after the child closes; `closeKeypadIf`
  stays reserved for a real context end (Codex round 2). The scan waits
  past two visibility polls and checks the field is unreachable meanwhile.
- Rules applied while migrating: the tool change's Abort sits left (N40);
  forms and machine flows ignore the backdrop (N41); a destructive action
  is danger under its old gate (`dialogDangerSetup`, or a Gate in the
  actions slot) and Cancel sits outside that Gate — the upload conflict,
  the probe reset, the run-from-line and the tool delete could not be
  cancelled while their gate was closed (N42); confirmation titles are
  questions with their object, work dialogs nouns (N43); the button repeats
  the verb and irreversible actions say "This cannot be undone." (N44);
  macro parameters, the upload conflict and the mapping wizard are md
  forms (N45); every dialog teleports to the content area (N46); Clear All
  in the message center asks first and a message's dismiss is a named
  Lucide X (N47); nested confirmations in Settings stack as dialogs of
  their own (N48); discard asks offer "Keep editing" (N49).
- Found on the way: the macro list's delete button was named only
  "Delete" — it names its macro now (and Edit too). The scan's own
  assumptions were fixed where they were wrong (the mock preview now
  carries the parse worker's `stats`; the Tab walk goes backwards first,
  since 24 steps forward never left Settings; a selected line names the
  start "Start L3"; number fields are read-only text inputs).
- Guards: `e2e/dialogs.spec.ts` (23 dialog rows + UI-D01 + UI-D06,
  serial-guards), the CSS audit's `DIALOG_FRAME` (22 hits on the old
  sources, 0 after).
- Enter in a macro parameter field still executes; D6 changes that with
  the macro hold.


### WP-D2 — Codex implementation review round 1 (2026-09-26)

Round 1 on DR + D0–D2 found two stack defects (P2) and one D1 remainder
(P3); all three are fixed.

- **UI-DI01: one order for the layer and the operating position.** A
  machine flow painted above every dialog (`--z-modal-top`), but the stack
  took the LAST pushed dialog as the top. Settings opened from the header
  while a tool change was up became the "top" behind the flow: its tabs
  held keyboard focus under the flow's scrim, and the flow's Abort and
  Confirm were outside the Tab scope. Now the stack itself keeps the flows
  above: a dialog opened while a flow is up is inserted below the flows,
  takes no initial focus and pauses nothing, and focus that a header click
  took goes back to the flow. The `.safetyDialog` tier and the stack order
  both derive from `kind="flow"` inside DialogFrame (App no longer passes
  the class by hand), so they cannot drift apart. The alternative — refuse
  a second dialog while a flow is up — would have changed what the header
  does; the chosen rule shows Settings once the flow ends.
- **UI-DI02: only the topmost returns focus.** Every frame returned focus
  to its opener on unmount. When the machine ended a tool change under a
  Shutdown confirm, the tool change sent focus to the Tools search field
  behind the scrim, and typed text changed it. Now a lower dialog closing
  under a surviving top leaves focus alone; the topmost closing with a
  dialog left returns to its opener only inside that dialog's scope, else
  to the new top's initial focus. Each stack entry carries its opener, and
  a lower dialog closing first re-points every opener above that lay
  inside it, so the whole-stack return (Settings → Discard) lands on the
  header button whichever sibling Vue unmounts first.
- **Found by the new hit test:** Run from line focused its first option
  (the safe-Z toggle) under its warning text at 1280 × 720 — scrolled out
  of view, so Space would have flipped it unseen. The initial focus now
  follows the WAI-ARIA APG dialog pattern: a target outside the visible
  part of the dialog's content gives way to the container. At 1600 × 1000
  the first option is in view and still takes focus.
- **Mac opener:** macOS Safari and Firefox leave focus on a dialog
  container when a control is clicked; a press under 1 s old is the opener
  then (`takeOpener`), not the container.
- **UI-DI03:** a restored message history counted every entry as unread;
  the uncounted modes (`status`, `log`) are stored with `uncounted` and
  stay uncounted after a reload.
- Guards: the dialog scan's hit test (every row and every Tab stop in the
  dialog), `UI-DI01` (tool change ↔ Settings, Shutdown ↔ Messages, both
  orders), `UI-DI02` (a flow ending under a flow with typed text, a save
  replying under Settings with Space), the RFL initial-focus test at two
  heights, and the message-restore vitest.

### WP-D2 — Codex implementation review round 2 (2026-09-26)

Round 2 closed UI-DI01–03 and found UI-DI04 (P2): after a disarm the
focus fallback pointed at a disabled control and the return landed on
`body`. Fixed:

- **A focusable initial target.** Round 1 made the new top's initial
  focus the fallback. Settings names `button.selected`; disarmed, the
  content Gate disables that tab and `focus()` does nothing. The initial
  target now has to be enabled (including by its Gate), rendered and in
  view, else the container takes focus — also when a dialog opens
  already disarmed (Settings from the header).
- **Only a verified landing counts.** `fallbackFocus` checks
  `document.activeElement` after `focus()` instead of trusting the call.
- **Focus falling to body under a dialog.** The same disarm disables a
  focused field in an open dialog (the G-code Reference's search):
  Chromium moves focus to body and fires a focusout without a related
  target. The registry puts focus on the topmost dialog's container one
  frame later — not on its initial target, so no field or button lights
  up mid-operation (the tool editor's Add disabling under the busy latch
  is the same event). A focus return in flight owns its landing
  (`focusReturn.pending`), and focus that moved to a control is left
  alone. Firefox and Safari may keep focus on the disabled control; the
  next Tab recovers there. Not covered by the Chromium tests.
- Guard: `UI-DI04` in `dialogs.spec.ts` — Codex's sequence (Settings under
  a tool change, disarm, the flow ends), Settings opened disarmed, the
  G-code Reference under a flow, and a lone dialog whose focused field
  the disarm disables; each holds focus on the container past the
  return's frames, Tab reaches the safety strip, Space/Enter/Backspace
  send nothing, Escape sends exactly `estop`.

### WP-D3 — one tab navigation (2026-09-26)

Plan Fassung 3 WP-D3 (UI-K17, K12, N50, N51) on the WP-DR geometry.

- `TabNav.vue` is every tab list: tablist/tab/tabpanel, one Tab stop,
  manual activation (APG). The six navigation keys are default-prevented
  in the list: the shortcut map listens on window and skips prevented
  events, and the default mapping jogs on the arrows — before D3 a
  Tab-focused tab button jogged X on ArrowRight. Up/Down change a grid row
  (Probing) and do nothing in a single row; Left/Right wrap (APG).
- Selection is shown by shape (the main tab open to its content, the sub
  tab's bar), focus by the one global `:focus-visible` ring — they no
  longer share the grey background. Tabs are `--control-h` tall (32/44),
  the token pulled forward from D4.
- Narrow side pane (< 400 px content width, the DR decision): the area and
  the procedure are two selects on one row. Probing's view moved to App
  (`v-model:view`) so the grid and the select show one state.
- A tab switch stops a running jog only when one runs: `stopAllJog` sends
  a stop per axis whenever jogging is allowed, and "no machine action on a
  tab switch" is a guard of its own.
- Re-measured with the bundled Inter (Codex round 1: DR used DejaVu): main
  tabs fit from 351 px, the 4 × 2 grid from 384 px — the 400 px threshold
  keeps a reserve; probing content 222 px on the 1280 × 800 touch panel
  and 249 px at 150 % portrait (≥ 3 rows of 70 px).
- Guards: `e2e/tabs.spec.ts` (mutation-checked), the four-state
  navigation budget in `layout.spec`.

### No resting mark on hold buttons (2026-09-26, operator)

The operator saw "strange shadows" on every enabled button of the Setup
strip: the UX-12 hold track (`Btn.vue` `.holdable::before`, 2 px along the
bottom edge) inherited the button's corner radius, so it curved up at
both ends and read as a drop shadow rather than as a mark. Shown three
ways (as is, none, a straight inset line), the operator chose none. A hold
button now looks like every other button; its contract shows as the fill
while held, the `Hold to activate` title and the hint a tap gets. This
also covers the buttons D6 moves to hold (Start, Resume, Step, Run from
line, macros). The Setup strip's visual references are re-baselined.

### WP-D4a — control height per density, FormField, Probing and Toolsetter forms (2026-09-26)

Plan Fassung 3 WP-D4 (UI-K03, K04, K10), first part.

- ONE control height per density (K03): `--control-h` 32 px desktop /
  44 px touch for fields (`.inputField`: input and select), TabNav tabs
  and the md TEXT buttons of the side pane and dialogs (`Btn.vue` `.b.md`:
  min-height and no block padding there, so button and field are equally
  tall). Not the icon buttons: a dialog's X at 32 px grew every dialog
  header by 4 px and left Settings 67 px of content at 1280 × 720 (the
  dialog-stack tests could no longer reach its Add Macro).
  `--control-h-compact` 28 / 36 px is an AREA's choice: `.strip` and
  `.dataTable` redefine `--control-h` to it, so fields and buttons inside
  follow without a per-control size. The catalog's size tiers
  (`INPUT_SIZE_STYLES`, inline paddings) are gone; the strip's DRO
  touch-off field is `density: 'compact'` (its look unchanged — the strip
  references are pixel-identical). The strip's own button sizes stay
  until D6.
- 44 px on touch in the side pane is the operator's choice (2026-09-26,
  asked with the cost measured): the Tools tab's file browser shows 4.11
  instead of 4.83 rows at 1280 × 800 (`layout.spec` floor now four rows),
  the probe grid section is 368 px on touch (the Angle hint needs 367).
- `FormField.vue` + `.formGrid` (K04/K10): the label ABOVE the field,
  wired `for`/`id`; the "?" is the label's SIBLING (inside a `<label for>`
  a role=button joins the field's name — the old probe labels held the
  help text itself); the unit sits right-aligned in the head row above
  the right-aligned value and is the field's description, like an error.
  A label tap is a tap on the field (a number field's keypad opens — a
  deliberate tap, the session rule). Slot props `input` (MachineInput:
  name + keypad readout "Slow Feed · mm/min"), `field` (any labelable
  control, `<output>` for read-only values), `group` (a radio group). The
  `inline` variant (label, "?", field, unit in one row) is for a section
  with room for one row: the rough sizes under a probe grid.
- `.formGrid` has two equal columns while each keeps `--form-col-min`,
  else one. Measured with Inter: the widest head is "Spindle Zero Height
  ? mm", 149 px desktop / 156 px touch → 160 px; two columns at the
  522 / 570 px panel, one at 150 % portrait (271 px).
- Probing and Toolsetter fields are DATA (`probeFields.ts`): the common
  parameters were written out twice. Units from the machine's linear
  unit (D0 deferred them here): lengths, feeds per minute, a share in %,
  counts and tool numbers without; tool number, probe counts and retries
  are whole numbers (the keypad refuses 2.5).
- The two header filters (tool type, G-code group) left their table
  headers for the search row — a select styled as a column title had no
  name, 16 px height and `outline: none` (K07's "filter in the search
  row", pulled forward from D5).
- Names (K10): the jog and override sliders (with the value and unit as
  `aria-valuetext`), the spindle speed field.
- Guard: `e2e/forms.spec.ts` (serial-guards) — every visible field named,
  every visible label labels a control, one height per density, desktop
  and touch; the unit in the description and the keypad readout, mm → in.

### WP-D4b — the remaining forms on FormField (2026-09-26)

Plan Fassung 3 WP-D4, second part (K04, N60–N64, N66).

- The tool editor (K04) is ONE `.formGrid` for both sections: the same
  column axes, full names as labels ("Flute Length", "Length Below
  Holder" — the visible label is the accessible name), units permanently
  in the field head instead of placeholders ("mm", "deg"), type,
  description and holder across both columns. The import preview's mode
  select is a FormField (a wrapping label made the selected option part
  of its name).
- Settings: the camera overlay's radius, grid spacing, opacity and colour
  are form fields (a slider's head shows its value where a field shows
  its unit); every colour picker is named by its label (the reset of a
  machine colour stays outside the label — a button inside a label joins
  the picker's name); the run-from-line warning is a `.statusNote.warn`
  (N66), its default preset a named group and its default speed a field
  with RPM; the preset word is Stop, as in the dialog and the strip.
- The macro editor's name and command, the macro parameters dialog, the
  upload rename and the run-from-line speed are FormFields. Enter in a
  macro parameter still executes until D6.
- The gamepad dead zone is a form field; the mapping table's selects are
  named "<button> action".
- Removed: `.paramGrid` (no user left), `.sliderVal`, the scoped
  `.inputLabel` / `.camOverlay*` / `.rfl*` / `.macroParamLabel` rules.
- e2e selectors that found a field as "the input after this label" now
  find it by its name — the wiring K10 asks for.
- Guard: `forms.spec` now scans the tool editor, the import preview, the
  macro parameters and every Settings section (macro editor open, run
  from line on, gamepad buttons on) at the DR viewports; a colour picker
  without its label turns it red.

### WP-D4c — resets and list editors (2026-09-26)

Plan Fassung 3 WP-D4, third part (N65, N67–N71).

- A reset to defaults has ONE place (N65): the end of its section,
  right-aligned (`.resetRow`, now global), one confirm, and the confirm
  keeps its BUTTON'S gate. The toolsetter's confirm sat on `safety` and
  the calibration's on `ready`, looser than their buttons (`setup`,
  `probe`): a Reset stayed available in an open confirm after the machine
  had closed the button's class. Now `setup` and `probe` — the only gate
  change, and it tightens.
- List rows (N67): the tool table's pencil and Trash2 are the listAction
  look with the action's `setup` gate (`listActionSetup`) and name their
  target ("Edit T5", "Delete T5"); the delete keeps its confirm (a tool
  row cannot be undone), a keyboard binding's remove does not (rebinding
  restores it).
- Binding tables (N68) read Action | binding in both; the gamepad's
  columns are swapped to match. No header row: `.dataTable`'s sticky head
  covered the top row inside the scrolling Settings page (the key-capture
  cell under it could no longer be clicked — the save-status guards).
- One list of command names (N69): `INPUT_COMMAND_LABELS` feeds both
  tables, the toggles are "Enable … jogging" / "Enable … commands" in
  both tabs, the sections "Key Bindings" / "Button Bindings". The split
  stays deliberate: the keyboard's one Cycle key toggles start / pause /
  resume, the gamepad has a button for each — changing what a key does is
  not a layout change.
- Gamepad inversion per stick axis the machine has (N70, `useAxes`): an XZ
  machine shows no "Invert Y".
- Add buttons one size (N71: Add Macro md like the tools' Add); Remove
  Profile has its own danger type (`profileRemove`) with the unchanged
  gate `always`, instead of the dialog's `dialogDanger` outside a dialog.
- Not changed, recorded for later: a keyboard binding is captured by
  clicking its key CELL (a `td`), which the keyboard cannot reach. Making
  it a button touches the capture's own Space / Enter handling next to the
  E-Stop key and needs its own guard.
- Guard: two `forms.spec` tests (the reset rule; the list editors),
  mutation-checked three ways.

### WP-D5a — one pattern for the tabs' heads (2026-09-26)

Plan Fassung 3 WP-D5 (UI-K05, N80–N82), first part.

- Every side-pane tab lays out its parts in ONE order, each an optional
  row, no card around any of them (`.panelHead`, `.panelObject`,
  `.actionGroup` in style.css): what the tab acts on and its state, the
  machine actions with Abort LAST at the row's right edge (N80 — the one
  place across Program, MDI, Probing and Tools), then management, then
  search / filter, the content, inline feedback.
- The plan's numbering (object, machine actions, management) over K05's
  wording (object and management before execution): the plan is the
  agreed document. For the operator this moves Program's Edit / Reload /
  Unload / Files / Upload BELOW Start / Step / Pause / Abort, and M01 /
  /BD sit left of Abort (they sat right of it). "File:" is gone; the
  program's name is the object line.
- Tools: "In spindle · T5 · <description>" with the probe's state on the
  object line, Measure / Unload / Abort, then Add / Files / Upload.
- One files toggle (N82): "Browse" / "Hide Files" was one button with two
  names; now "Files", pressed (`aria-pressed`, the selected look) while
  the browser shows, in Program and Tools.
- Found by the new guard: at 150 % portrait (271 px) Program's control
  row needed 489 px — Abort sat off the pane before D5 already. A
  container query re-flows it below 400 px into two columns (the run
  options on top, Start · Step, Pause · Abort).
- Offsets keeps its one head row (title left, the Clear actions right): it
  has no machine action, and the row already is object + management.
- Guard: `layout.spec` — in all four DR states, every tab with Abort has
  exactly one, at its action group's right edge, nothing interactive to
  its right on its line, and the head rows keep the pattern's order.

### WP-D5b — the tool table and one empty state (2026-09-26)

Plan Fassung 3 WP-D5 (K07, N83, N84).

- Tool table (K07): recognition first — T#, Description, then Ø, Z Offset,
  Type; Pocket and Flutes left the table (the editor shows them). The
  description wraps in what the numbers leave: its 200 px floor had made
  the table 595 px in the 522 px pane, and the row actions pinned to the
  right covered the last column. Numeric columns take their content's
  width.
- The loaded tool carries a mark in its T# cell (a CircleDot, named "In
  spindle"), not only the row's tint. The sortable heads announce their
  order (`aria-sort` ascending / descending / none), not only draw it.
- ONE empty-state line (N83): `.emptyState` with `.noMatch`, `.loading`,
  `.error`; the scoped copies (MDI history, messages, reference, HAL,
  Settings loading, the macro list, the file browser) use it and keep only
  their padding. N84: the table says which it is — "Loading tools…", "No
  tools in the table …", "No tools match the search." (a search that finds
  nothing is not an empty table).
- Guard: forms.spec "tool table" — loading → empty → rows after a
  table-changed frame, the column order, aria-sort through two sorts, one
  "In spindle" mark on the loaded row, the no-match line; red without
  aria-sort and with no-match reading as empty.

### Touch surface from the real machine (2026-09-26, operator)

The operator tried the development tree on the machine's touchscreen
(Chromium) and reported three things; fixed on the design-wave branch.

- A long press ended as a right click: the hold's action ran and then the
  browser's context menu opened over the controls. Hold buttons did
  refuse `contextmenu` — but only while enabled: a hold that just fired
  is latched busy for 200 ms and re-renders into its `.btnTip` wrapper,
  so the `contextmenu` Chromium raises at the END of the long press hit
  the wrapper. `touchDetect.ts` now refuses the menu on touch (the
  event's pointerType, or the session's touch mode) everywhere but in
  editable text (copy / paste in a field, the G-code editor); a mouse
  right click on a desktop keeps the browser's menu.
- A grey box flashed over a slider's track and the view cube on touch:
  Chromium's default tap highlight (rgba(0,0,0,0.18)); only buttons were
  exempt. `-webkit-tap-highlight-color: transparent` is now set on the
  body (inherited) — every control has its own :active / focus feedback.
- The keyboard and gamepad header pills set their icon on the text
  baseline (2.5 px above the middle, 1 px taller than the text pills):
  an icon-only pill (`.iconPill`) is a centred flex row with a zero-width
  strut for the text pills' line box. Text pills stay inline — a flex
  row dropped the space in "Net 1 ms".
- Headless Chromium does not turn a synthesized long press into
  `contextmenu` (checked with CDP `Input.synthesizeTapGesture` and raw
  touch events, old and new headless); the guard dispatches the event as
  Chromium delivers it (a PointerEvent, pointerType "touch"). The real
  gesture is the operator's check on the machine.
- Guard: `e2e/touch-surface.spec.ts` (serial-guards), mutation-checked
  three ways.

### WP-D5c — the header (2026-09-26)

Plan Fassung 3 WP-D5 (UI-K06).

- One height and one icon size for every header button; Shutdown keeps
  its caption (an icon alone is not identifiable on touch, K06) but BESIDE
  the icon — stacked it was the header's one tall button (86 × 47 px
  beside 38 × 34; now 106 × 34). The class that stacked it styled a
  MachineBtn's interior (against the slot rule); icon buttons now keep an
  icon and its caption apart themselves (`.b-icon` gap).
- The operating states stay in the row (clock, WS, LinuxCNC, ARMED, the
  input icons); the diagnostics — clients and the two latencies — moved
  behind one labelled button, "Connection details" (`DetailsPopover.vue`:
  a native popover in the shared `.helpPopover` card, placed like
  HelpIcon's, no dialog role — DialogFrame is the one dialog).
- Guard: layout.spec, desktop and touch portrait — one button height and
  icon size, the caption beside the icon, the states in the row and the
  diagnostics only in the card; red with Shutdown stacked again.
  frames.spec reads the latency in the card.

### WP-D6a — starting motion is a hold (2026-09-26)

Plan Fassung 3 WP-D6 (UI-D02, N95) and the operator's D6 decision of
2026-09-25.

- Start, Step and Resume are hold-to-fire (catalog `hold`), bound to the
  program (`holdKey` = the active file). Pause and Abort stop motion and
  stay taps; the Space shortcut stays instant (the K13 follow-up). With
  Run from line on and a line selected, Start only OPENS the dialog — no
  motion, a tap (`:hold="!opensRunDialog"`) — and the dialog's action is
  the hold, bound to the program and the line.
- Macros run MDI motion, so they run on a hold like every motion button:
  a macro without parameters on its bar button, bound to its id AND
  command (another client saving a different command under the same id
  during the hold cancels it — "Selection changed — hold again" — and the
  next hold runs exactly the visible command once); a macro with
  parameters opens its dialog on a tap, and the dialog's Execute
  (`macroExecute`, gate `probe`) is the hold, bound to the values too.
- Enter in a macro parameter moves to the next field and from the last to
  Execute; it never executes (it used to send the macro).
- The macro's send checks the button's own class: `useMacros` fired with
  `ready` while the catalog gates the button `probe` — now `probe` in both
  (N95, the one gate change of the wave: it tightens).
- No resting mark on any of these (operator decision 2026-09-26); the fill
  runs while held, a tap says "Hold to activate".
- Guard: `e2e/run-hold.spec.ts` (serial-guards), mutation-checked five
  ways (Start / Step as taps, the macro key without its command, Enter
  executing, the Run-from-line action as a tap).

### WP-D6b — strips, captions and the help target (2026-09-26)

Plan Fassung 3 WP-D6 (N90–N94, the HelpIcon target; N96 checked).

- A reset shows the value it returns to and names it (N90): the jog
  speed resets read "600" / "3600" and are named "Reset linear jog speed
  to 600 mm/min" (the override resets already read "100 %").
- N91: measured first — no strip title dims with its gate any more
  (effective opacity 1 in homed, E-Stop and disarmed); what was left is
  the 280 px rule copied three times: one token (`--strip-fixed-w`) and
  one class (`.stripFixed`, full width in portrait) for Safety, Tool and
  the portrait strip column.
- N92: a caption is the size of a heading — `.label-muted` 11 px
  (`--fs-sm`, was 9 / 10 px beside 11 px headings); no colon anywhere
  (measured: none left).
- N93: `.sectionHelp` is global (was two scoped copies): the "?" out of
  the flow at the box's top right, the box reserving its square.
- N94: the Plane radio takes colour modifiers only (`.text-warn`,
  `.text-muted`, new global utilities pulled forward from N112) — it
  borrowed `.val-status` and with it a smaller, bold, right-aligned face
  beside its siblings.
- The help icon's target is an INVISIBLE `--help-hit` square (24 px)
  around its glyph; the touch glyph is 16 px (was 20) and sits in its
  label's line box. A form field on touch is 63 px (was 66), rows 70 px
  apart — the DR's assumption; the 1280 × 800 touch panel shows 3.4
  probing rows (layout.spec's per-state floor back to 3).
- N96 (the Safety details clipped in touch portrait) was fixed on
  2026-09-25; measured: nothing clipped in any state.
- Guard: touch-surface.spec — a press 11 px from the glyph's centre is on
  the icon, the target measures 24 px, the label row is its text's line.
  It caught the first version: the target is laid out in the glyph's
  PADDING box (inside its 1 px border), so an inset from the outer size
  made a 22 px square — `inset: calc(50% - var(--help-hit) / 2)` centres
  exactly --help-hit on any glyph.
- Visual references: the Jog and Setup strips re-baselined after review —
  captions 11 px, the reset values, the smaller touch "?"; the desktop jog
  section is up to 21 px wider (the scrolling strip absorbs it), in touch
  portrait the step radios wrap after three instead of four.

### Implementation review round 4 — D3–D6 fixes (2026-09-26)

Codex round 4 (`f0123f5`, handshake R3): seven findings UI-DI05–11, two P1.
Each fix proven red first.

- UI-DI05 (P1): the program holds were bound to the PATH — a re-published
  `/A.ngc` during a Start / Step / Resume / Run-from-line hold ran the
  confirmed action on the new revision, and Run from line sent the old
  text's entry. `ws/bulkData.ts` keeps the published revision
  (`<file>#<version>`, set on the `viewer_gcode_ready` ARRIVAL, before the
  text fetch) and the revision of the displayed text (set when it lands or
  fails); the four hold keys carry path + both. Until the text has landed
  Start, Step and the Run-from-line action wait. A line selection belongs
  to its program and its text. Every re-parse bumps the revision (a drift
  re-parse after a touch-off too) — a hold it lands in is cancelled;
  conservative by design.
- UI-DI06 (P1): TabNav returned before consuming a navigation key with
  Ctrl / Alt / Meta, and the shortcut map matches `e.key` alone — Ctrl+
  ArrowRight on a focused tab jogged. Every navigation key on a tab is now
  default-prevented; only the bare key (or Shift) moves focus. The global
  map still jogs on a modified key elsewhere (bindings are bare keys) —
  not widened here.
- UI-DI07: two option groups shared the native radio name
  `rflSpindleDir`; mounting Settings unchecked the Run-from-line dialog's
  choice while its model kept it. The dialog's group takes a per-instance
  name; a static scan requires a literal radio name to live in one
  component.
- UI-DI08: the macro parameter dialog kept a copy of its macro. It keeps
  the id, the name and the values; the macro is read live (title, fields,
  preview, the Execute key = id + command + parameter set + values, the
  send); a new parameter set keeps entered values and adds defaults; a
  removed macro runs nothing and says so.
- UI-DI09 / DI10: "narrow" is decided once — App's threshold marks the
  pane `.sidePane.narrow` (no container query: ONE threshold, so the
  selects and every narrow rule flip together; checked on the way —
  Chromium 148 does not make a `container-type` element the containing
  block of fixed descendants, so that was not the reason). Program folds
  its run options and management behind one "More" toggle at the end of
  its object line (an option that is on stays named on it), the rows sit
  at `--gap-tight`: three whole code lines and Abort at 150 % portrait
  (the head had taken all 272 px). Tools: the finding is the TABLE — a
  one-line header, a 7 em description floor, the Type column leaves,
  tight cells; its head keeps every control, because its action row needs
  270 of 271 px and a scrolling tab's scrollbar would wrap it (measured:
  the first attempt with a "More" in the Tools object line overflowed it
  and wrapped the actions). The pinned row actions take one exact width
  — the pencil's offset was 2 px wider than the cell at every width.
- UI-DI11: a Probing procedure switch stops a running jog like a main tab
  (`stopJogOnNavigation`).
- Found by the new harness, left for D9: at 150 % portrait the viewer
  HUD's warn text extends below the viewer over the top of the side pane.

### WP-D7 — the input helpers (2026-09-26)

Plan Fassung 3 WP-D7 (UI-K01, K02, operator decision 4).

- The close X is each helper's top-right key, 44 × 44, in landscape and
  portrait. The number keypad's readout heads its grid with the X beside
  it (landscape: Discard · ═ · Apply (two rows) down column 6; portrait:
  Discard (2) · ═ · Apply (2) the bottom row) — both helpers are now five
  key rows high in landscape (264 px measured, desktop and touch). The
  text keyboard's X heads its page rail / ends its page row. DOM order and
  the Tab order unchanged.
- Every keyboard page reads row by row in both orientations (landscape ran
  down the columns). The Code page is laid out in blocks for the grid's
  width: the digit block 7 8 9 / 4 5 6 / 1 2 3 / 0 . - left, the letters
  (commands, axes, fill) beside and — portrait — below it, ; ( ) # after;
  one inner reading order.
- Found by the new guard (pre-existing): at 150 % portrait the number
  keypad for a Setup axis field pushed that field under the sticky Safety
  section — Zero All, Go to and the WCS block sat between the axis rows
  and the keypad. In portrait, while the keypad edits one of its fields,
  Setup keeps only its axis rows (the text keyboard's precedent: it
  replaces every section but Safety). Up to six axes both ends stay in
  view; nine axes at 150 % portrait is a named limit.
- Harness trap: the session's FIRST touch switches the layout to touch
  sizes and moves the strip under the finger — a tap on a portrait DRO
  field landed beside it. Touch specs tap a neutral spot first.

### WP-D8b — motion and forced colours (2026-09-26)

Plan Fassung 3 WP-D8 (UI-K09 / K13 part, UI-D07), first of three commits.

- A pulse moves the BACKGROUND, never the text: the state banner (it
  pulses at idle, unhomed, tool change and during a preview refresh) and
  the warning buttons faded their whole box — the words included — to
  50 % opacity.
- prefers-reduced-motion: no pulse and no flash (banner, E-Stop button,
  warning buttons, the probing dot); the state stays the static fill.
- forced-colors: a selection takes SelectedItem / SelectedItemText (tabs
  showed selection by a background and a shadow, both dropped there), the
  state banner gets an outline; the focus outline survives by itself.
- Removed: the dead `flash-warn` keyframes and ProbePanel's `animation:
  pulse` (no keyframes existed — the cell never pulsed; its static warn
  tint is what the operator knows).

### WP-D8a — text roles, syntax palette, focus ring (2026-09-27)

Plan Fassung 3 WP-D8 (UI-K08 / K09, UI-D07), second of three commits.

- Every text that is not plain `--fg` reads a ROLE defined per theme:
  `--fg-muted`, `--ok-text` / `--warn-text` / `--danger-text` /
  `--info-text` / `--accent-text`, the syntax palette `--syntax-gcode` /
  `-mcode` / `-coord` / `-param` / `-comment`, and `--focus-ring`. The
  state colours `--ok` … `--accent` stay the colours of fills, borders and
  tints — a text on a tint of its own state colour cannot also be that
  colour and read. Values were solved per theme for ≥ 4.6 : 1 on the
  neutral surfaces, the selection / hover tints and the state tints the
  text sits on (status notes 15 %, warn card 20 %, banner 25 %, the danger
  flash 40 %); HC themes ≥ 7 : 1 for muted text and syntax.
- Muted text is a colour, never an opacity (≈ 60 rules; `--mix-muted`
  retired): an opacity multiplies into every child and composites with
  whatever is behind. Unselected tabs and icon buttons now mute their LABEL
  only — border and fill stay (a look change, visible in the tab rows).
- The dark palette lives twice — `[data-theme="dark"]` and the auto block
  under `prefers-color-scheme: dark` for a root without data-theme. The auto
  block used to set only bg/fg/panel/border/button-bg; it now repeats the
  whole dark block, `themeTokens.test.ts` requires them equal, and
  contrast.spec runs a fifth pass with the system in dark and the theme on
  auto.
- The CodeMirror editor took `dark: true` in every theme (CM's dark
  selection and active-line colours on the light themes); its base theme
  now follows App's resolved `isDark` through a Compartment, reconfigured
  live on a switch.
- The viewer's `.overlay-card` is 92 % opaque (was 85 %): contrast.spec
  composites a floating card over the page AND over `--fg` (the DOM does
  not know what the WebGL scene draws behind it); muted HUD text reached
  only 4.4 : 1 over dark geometry at 85 %.
- The keyboard ring is `--focus-ring`, separate from `--info` (2.9 : 1 on
  white in light); ≥ 3 : 1 on bg, panel and button in every theme.
- `.inactive` (keyboard binding rows while keyboard jog is off) is a muted
  colour, not the disabled opacity: the rows stay operable.
- Kept: `.dialogBody`'s 80 % (measured ≥ 4.5 : 1; the remaining opacity
  rules are D10's N111).

### WP-D8c — viewer palette per theme, legend, migration (2026-09-27)

Plan Fassung 3 WP-D8 (UI-K08, UI-D05), third of three commits.

- Every colour the viewer draws in a role comes from ONE resolver
  (`viewer/viewerPalette.ts`): the theme's `--viewer-*` token, the
  operator's Custom colour over the seven user roles. Re-resolved on a
  theme switch and on every settings change and put on every live object —
  the collision tint on screen included (`_dangerHex` was read once and
  kept the first theme's colour). The ten scattered fallback hexes are gone.
- Values were chosen after LOOKING at rendered scenes per theme: a program
  lies on the table / stock, whose top face renders ≈ #e0e0e0 under the
  scene lights in every theme — the dark themes' pastel lines (and the old
  cyan / orange / yellow) vanish there. Every line role holds ≥ 3 : 1 on the
  background AND on that lit face, so the dark themes draw MID-light lines;
  the path roles are staggered in lightness too (colour-vision deficiency
  leans on lightness). In front of shadowed mid-grey metal no colour reaches
  3 : 1 on both — hue, the rapid's dash and the legend carry it there.
- Hues: limits stay the warn family everywhere (overlay, timeline marks,
  line numbers — one finding kind, one family); a 3 : 1 yellow does not
  exist on white, so the limit is ochre on the light themes and the rapid
  left the warm family: green and dashed (grey was out — grey means stale).
  The selected line is near-black on light themes and cyan on dark ones;
  red stays the collision's. K08's teal backplot was not taken: the
  backplot overlays the feed, magenta separates it better (and continues the
  old default).
- Palette mode for the WHOLE palette, stored (`paletteMode`), migration
  without heuristics (`viewerSection.ts`, UI-D05 as agreed): no stored
  section, or one without colours → Automatic; a stored palette → Custom,
  exactly as stored (every old viewer save wrote it, so a deliberate colour
  is indistinguishable from an untouched default); custom colours survive
  Automatic ↔ Custom; the first switch to Custom seeds from what is drawn;
  Reset → Automatic. Not the per-colour override model of the machine part
  colours — that would be a plan change.
- Settings › 3D Viewer › Colors: Automatic / Custom, then the legend (every
  role as a line sample in the drawn colour, rapid dashed); in Custom the
  seven user roles are the pickers.
- Deviation, for review: the plan's committed scene comparison in
  serial-viewer is replaced by material-colour assertions — WebGL renders
  are no stable reference between the VM and CI.
- Not on roles yet (named, D10 / a viewer round): axis triads (RGB
  convention), the TWP plane colours, the surface-map colour scale, the
  Probing 3D view, the Tools tab tool preview (ignores the tool colours).
  A wider selection line needs fat lines (WebGL draws 1 px).

### WP-D9 — viewer overlays: the HUD fits its pane, one findings card (2026-09-27)

Plan Fassung 3 WP-D9 (UI-N100–N102, N15) plus a D4 harness finding.

- Measured over the four viewports and 150 % portrait: the HUD card was
  taller than the viewer at 1024 × 768 (the pane CLIPPED it — a warning line
  vanished) and covered the ViewCube and the side pane at 150 % portrait.
- The DRO card fits its pane (`fitHud`): from the operator's HUD scale (the
  ceiling) down to `sm`, then it folds the Machine column, the F / S rows
  and the tool line — the operator's own toggles, applied by the fit, by
  class so every candidate is measured on the live card. Never clipped,
  never transform-scaled; a pane too small for the smallest form says
  `data-hud-fit="overflow"` (landscape from 150 %, the WP-DR limit).
- The findings (mode chip + warnings, kept together — operator 2026-09-12)
  moved out of the DRO card into ONE findings card at the bottom edge,
  above the scrub bar, in one column (`.viewerBottom`); a failed model part
  is a warning line there (the separate chip is gone) — one warning look in
  the viewer (N102). The DRO card's fit leaves that column's height free.
- A narrow pane (< 440 px) draws the ViewCube and its quick grid at 96 px:
  beside a DRO card the 140 px cube left no width at 150 % portrait.
- CameraPip on `.overlay-card`; minimize / expand are lucide icons on a new
  `windowToggle` type (the X stays the only `close`). Scrub prev / next and
  the HAL group chevrons are lucide with names / aria-expanded; the quick
  grid's icon buttons are named. Glossary: "limit violation".
- Guards: layout.spec (the overlays inside the viewer and apart, 5 / 6 axes,
  all warn lines — red without fitHud); CSS audit GLYPH_BUTTON (a button
  whose content is a glyph needs an aria-label — red on the old ScrubBar).

### WP-D10a — dead code, the open follow-ups, DEAD_CLASS / EMPTY_RULE (2026-09-27)

Plan Fassung 3 WP-D10 (N110 + the named follow-ups), first of three commits.

- Removed: App's four one-line colour classes and `.dialogBody .danger`,
  GcodePanel `.switchBtn`, ProbePanel `.checkRow`, SettingsPanel
  `.wpColumns` / the empty `.macroSettingsList`, ToolTablePanel
  `.importExists` / `.importTag`, the tool table's own header behind
  `hideHeader` (App always passed it — the branch never rendered, dead
  since ec1cccd) with the prop, three `opacity: 1` resets nothing needs since
  D8, two stale comments.
- The program progress reads through `fmtPct` ("42 %"); its slot fits
  "100 %". UNIT_LITERAL now sees a unit glued after a closing tag.
- Audit: EMPTY_RULE (no declaration, no nested rule — open rules on a stack
  so an @media block is not "empty"); DEAD_CLASS (a scoped selector's
  SUBJECT class the component never names — class=, :class keys, script
  literals, `prefix-${…}`, Transition names, another component's template
  class for a child root). Red on the inventory's list, clean afterwards
  with no audit-ok; a word the template uses as a prop (App's `danger`)
  hides a dead rule from it — named, removed by hand.

### WP-D10b — text-role utilities, empty states, one tracking (2026-09-27)

Plan Fassung 3 WP-D10 (N111–N113, EMPTYSTATE_COPY), second of three commits.

- N111 as D8 agreed it (UI-D07 supersedes the plan's "--opacity-muted for
  loading and hint text"): no opacity on text. `.dialogBody` lost its 80 %
  (every confirm's body is darker — named for the live look), the G-code
  tooltip text, the HAL "unlinked" (0.3 on muted: 1.55 : 1) and the offsets
  names are colour roles; the HAL group header no longer dims on hover.
- N112: ONE family `.text-muted/-ok/-warn/-danger`; the global `.muted`
  duplicate is gone; the scoped one-liners use it (a contextual rule stays
  where a utility would lose on specificity — Offsets' aux names). No
  `.text-error`: `--err` is a fill tint only, error text is --danger-text.
  The banner tiers keep their names as hooks, the colour is the utility.
- N113: `--tracking-caps` (0.05em) for all uppercase text; interior padding
  stays literal as the pre-flight checklist has always said.
- Empty states on `.emptyState` (Debug, Probing's compensation, the camera).
- Guards: contrast.spec opens a HAL pin group (red on "unlinked"); audit
  ONE_LINER, EMPTYSTATE_COPY, TOKEN for letter-spacing.

### WP-D10c — tint strengths, the button axes, the width report (2026-09-27)

Plan Fassung 3 WP-D10 (N114, K14, N115), third of three commits.

- N114: six named strengths (--tint-faint 10 / -note 15 / -active 20 / -fill
  25 / -heavy 40 / -edge 50 %) replace nine free percentages at 59 sites
  (8 → 10, 45 → 40, 55 → 50); border 30 % → --border-subtle; the code-box fg
  4 / 5 % → 5 %; `.codeLine:hover`'s 90 % + 5 % (alpha 0.95) → --hl-surface;
  three copies of the track colour → --range-track. Audit TINT (.vue and
  style.css): a state colour at a literal percentage.
- K14: the variant axis is what an action IS (primary = the group's main
  action, warn, danger, estop); the active state is what the machine IS.
  `ok` was a variant used only as machine state (Arm, Power On) — removed,
  both use `:active`; primary keeps its look (recolouring Start is an
  operator decision, not cleanup). Arm / Power On show the active 20 %
  green instead of the 25 % fill — a live-look item.
- N115: a report with a verdict per group (review doc) — icon sizes,
  measured table columns and the DR probe geometry stay literal; px and em
  scale alike under CSS zoom, so a unit swap buys nothing while the font is
  fixed. No audit category: there is no rule a width could break.

### Implementation review round 6 — D7–D10 fixes (2026-09-27)

- UI-DI12: with a program's timeline the bottom column (findings card +
  scrub bar) outgrew the space the fully folded DRO card left — `overflow`
  was an attribute, not a strategy. fitHud now folds the findings card to
  ONE summary line ("MACHINE · G54 · 3 warnings") with an explicit toggle
  (the opened card may cover the DRO by the operator's choice) after the
  DRO's own folds, and last steps to `xs` (0.7) and `xxs` (0.6 — values at the
  UI's 12 px; never offered in Settings) so 6 axes at 150 % portrait keep
  every value even when the sweep verdict wraps the scrub bar; the findings card stays in
  the left zone (never under the ViewCube column); DRO and bottom column
  meet at --gap-tight.
- UI-DI13: every candidate is measured WHOLE (both cards at the candidate's
  scale and folds, the real bottom column) and restored — the pick depends
  on the pane and the content only, so a change the pick makes leads to the
  same pick (it used to measure the bottom at the current scale and swing).
- UI-DI14: the selected line is also a screen-space fat line
  (LineSegments2 / LineMaterial, 3 CSS px, the same segments, colour role)
  — the plan's "selection wider". e2e/scenes.viewer.spec.ts renders a model,
  dense and thin paths in four themes, asserts the drawn roles and the wide
  selection and attaches the images; reviewed by eye, no pixel references.
- The scrub bar's sweep-tool label read the viewer's non-reactive cache
  (NaN start: "sweep: TNaN"); it reads the reactive status.

### Implementation review round 7 — D9 fixes (2026-09-27)

- UI-DI15: the scrub bar fitted as a CARD while its contents ran out of it
  (at 150 % portrait the timeline was 0 px wide, the speed button and the
  position readout lay past the window, the findings' "?" off screen). A
  narrow viewer now gets a COMPACT bar: `fitScrub` measures the bar without
  the compact class (ResizeObserver + a watch on the content that changes
  its width) and compacts once the timeline would drop under 120 px or the
  findings row overflows. Row 1 keeps Sim, play, the timeline and ONE "More
  timeline controls" toggle whose name counts the findings; opened, speed,
  the readouts and the findings rows follow on their own lines, each findings
  group wrapping as a unit so its buttons keep their places. Folded, the
  bar hides speed and readouts: in a 263 px bar they cost the timeline its
  width, and the timeline IS the scrub control — the marks on it still show
  every finding, the toggle's name counts them.
- UI-DI16: the simulation banner, centred and nowrap, ran past both edges of
  a narrow viewer and over the DRO. It now heads the top-left column above
  the DRO card, keeps its words whole (wraps; in a pane < 440 px it reads
  "SIMULATION" with a "?" for the explanation), and its height is part of
  fitHud's budget. The DRO's column head ("Work · G54") is a fourth fold —
  the folded findings line names the fixture too — so 6 axes at 150 %
  portrait keep every value while simulating.
- An OPENED detail view (the warnings card, the scrub bar's More) may cover
  the DRO: the operator asked for it and folds it back with the same
  toggle; nothing folded overlaps. Codex accepted the rule for the warnings
  card in round 7; the scrub bar's More follows it. fitHud measures both
  views FOLDED: opening More used to shrink the DRO a step (sm → xxs) for an
  overlap it could not avoid.

### Implementation review round 8 — D9 fixes (2026-09-27)

- UI-DI16 (still open with More opened) and UI-DI17: the bottom column had
  no height cap, so an opened detail view grew it upward over the
  simulation banner and out of the viewer — the warnings card's close
  toggle ended under the page's status banner. fitHud now caps the column
  (`--viewer-bottom-max` = the viewer minus its margins and the banner) and
  the cards shrink under it: pinned heads (the warnings summary with its
  toggle, the scrub bar's row 1 with the timeline and More — the way
  back), scrolling bodies (`.hudNotesBody`, the findings row) that take the
  pointer while they scroll (opened, or cut by the cap: `.scrolls`). The cap is
  set after the candidate loop (removed during it, so the folded
  measurement sees the natural height).
- ONE detail view at a time: More and the warnings card fold each other
  (ScrubBar prop `notesOpen`, event `more-open`). With the cap alone two
  opened views each kept a sliver; Codex left the choice to the
  implementation and noted it is no fix on its own — the cap is.
- The opened scrub bar is full-width, so it also covers the ViewCube column
  (the cube and the quick grid) while More is open. The top-right stack
  leaves too little height under it for an opened bar at 150 % portrait;
  the operator asked for the view and folds it with the pinned toggle.
  Named in the review answer.

### Implementation review round 9 — D9 fix (2026-09-27)

- UI-DI16 (still open with the HUD layer off): fitHud returned early while
  the DRO card was hidden (Settings → Layers → HUD), so the narrow flag and
  the bottom column's cap stayed at their last values — switched off at the
  desktop and resized to portrait 150 %, the cap stayed 566 px in a 304 px
  viewer, the banner kept its long form and More covered its explanation.
  fitHud now computes the SHARED viewer geometry (narrow flag, cap, the
  `.scrolls` mark) on every call and hands only the DRO's size pick to
  `fitDro`, which needs the card; with the card off the findings card
  never folds (there is no DRO to make room for).
- Operator's live look, same day (a bar under "MACHINE · off datum"): a
  regression of round 8. The warnings body became a scroller
  (`overflow-y: auto`, which turns `overflow-x` to auto too), and a "?"'s
  invisible hit area (`--help-hit`, 24 px around a 12–16 px glyph) is
  scrollable overflow there: 6 px sideways and 3 px down on a desktop,
  both scrollbars, the card 10 px taller, `.scrolls` set on an uncut body
  so it took the pointer (a camera drag died on the card), and the
  scroller clipped the target. The body's padding now holds the reach —
  at the top no more than `--gap-tight`, the gap above it, so the folded
  summary's toggle stays whole — and a negative margin gives the room
  back: the card keeps the size it has without the hit area. The round-8
  answer said the `.scrolls` case arose in no constellation of the
  matrix; it arose on every desktop with a "?" line, a state the matrix
  did not hold. Guard: `viewerColumn` requires every viewer scroller to
  scroll only past a CUT line (sideways never) and an uncut, unopened
  warnings body to let the pointer through; a new test puts the "?" on
  the only line and on the first of several, desktop and portrait
  100/150 %, and hit-tests the "?" at its centre and its hit area's top,
  bottom and right edge. Red before the fix (6 px sideways, 3 px with no
  line cut, the pointer taken).
- Codex accepted the opened More covering the ViewCube column (round 9).

### Offline gate after round 10 — serial-viewer on one worker (2026-09-27)

- The offline gate on `01775ef` failed twice in the same place: `viewer.spec`'s
  clean rebuild never drew the program (78 geometries, expected > 79). Its
  trace fetched `/preview?v=910/911` and `/machine/base.stl` — the scenes
  spec's program and model. `serial-viewer` had `fullyParallel: false` but no
  `workers: 1`; since `scenes.viewer.spec.ts` joined it (review round 6) the
  two files ran side by side on the one mock. The per-project gate loop
  forced `--workers=1` and hid it; 276/276 at `000ceef` predates the second
  file. Fix: `workers: 1` on every serial project (lifecycle, nine-axis and
  touchoff had one file each — the same trap for their next file), pinned by
  `src/playwrightProjects.test.ts` (red first: it named the three).

## 2026-09-27 — The XYZAC example's Z datum: machine Z0 at the top of travel

Operator: loading a program with M600 on the 5-axis XYZAC sim read "M-code
greater than 199: M600". The example (PR #41) had no M600/M601 remap, no
probe/toolsetter subroutine path — and a Z window of 100..500 (the spindle
nose's height above the A/C intersection, home at 500), so machine Z0 lay
BELOW the travel. The bundled toolsetter (`tool_touch_off.ngc`: `G53 G1 Z0`
as its home height, `ABS(#3102)` in the length formula) and three probe_basic
routines assume Z0 = the top (the 2026-09-05 rule: "a config whose Z0 is not
the top must not run them"). Options put to the operator: shift the datum,
patch the upstream routine, or refuse M600 loudly; the operator chose the
datum shift.

- Model: the CAD stays in the physical frame (origin at the A/C
  intersection; the STLs are unchanged — FreeCAD is not on this machine, the
  generator was edited to emit the same structure, not run). machine.json
  hangs every former root part and group under a `frame` group at Z −500,
  lifts the Z head back by +500 and splits the work frame `c_work` (+500 under
  `c_platter`) to the machine origin: tool-vs-work stays machine coordinates
  (the DMU/TWP invariant) while A/C still turn about the real axes.
- Kinematics: `xyzac-trt-kins.z-rot-point = -500`, found against the compiled
  LinuxCNC oracle (−500 matches to 2e-13 mm; 0 was off by 669 mm; `z-offset`
  gives the same numbers here because A and C intersect, the rotation point is
  the semantic pin). `scripts/test_5axis_xyzac.py` reads the pins from
  dimensions.json instead of hard-coded zeros: 8000 frame/oracle comparisons
  and inverse round trips, worst 2.27e-13 mm; the guide-coverage check adds
  the moving group's static translate.
- INI: Z −400..0, HOME 0 (and the TRAJ HOME), position.txt Z 0. The example
  G54 is Z −500 (sim.var and demo.ngc's `G10 L2 P1 … Z-500`): program zero
  stays at the A/C intersection, the demo's program values are unchanged, its
  retracts are `G53 G0 Z0`.
- M600/M601 (same day, the second commit): the RS274NGC block of the other
  examples (OWORD_NARGS, NO_DOWNCASE_OWORD, probe_basic / tool_length_probe /
  surfacemap on the path, `O<on_abort>`), REMAP M600/M601 to kins-aware
  wrappers in `remap_subs` (measure in identity, restore TCP — on the XYZAC
  M429 is identity and M428 TCP, the reverse of the TWP example; the preview
  reads the `#<_webui_kinstype>` mirror the 428/429 remaps now keep), `#3116`
  in the var file, the simulated toolsetter at G53 X150 Y0 Z−300 (the probe
  starts at −120 with `#3010` = 180 and ends at −300; a known 180 mm tool at
  −118 — inside −400..0, beside the 130 mm blank). The suite's preview parse
  of `T1 M6 / M600 / M601`: the old INI reads "M-code greater than 199: M600"
  (line 4, the operator's message), the new one parses clean.
- Installed configs (the third commit): an installed INI keeps its local
  limits by design, so `install_examples.py` migrates an XYZAC install from
  before the move ONCE (`xyzac_before_datum_move`: the Z window up to 500) —
  the Z window, homes and the `z-rot-point` HALCMD from the template, and the
  machine-absolute state shifted by −500 (G5x Z, G28/G30 Z, the saved joint
  Z; G92 is relative and stays); a toolsetter triple (#3100–#3102) that was
  never one becomes the template's — the old example's (10, 10, −180, never
  reachable there) and the WebUI's fallback zeros (the operator's real
  install: no toolsetter section for this config, so Measure Current had
  pushed 0/0/0 — shifted, the plate would have sat at Z −500, under the whole
  window); any other #3102 is the operator's and moves with the datum, also
  below the nose window (the plate is where the TIP touches — a long tool
  reaches it). Generally, missing suite remaps (by code) and RS274NGC entries
  (OWORD_NARGS, NO_DOWNCASE_OWORD, ON_ABORT_COMMAND) are added to any
  installed example; a local value stays. `test_example_install.py`: five new
  cases, red first (the fallback case red at Z −500).
- Live check (same day, the operator's installed sim after the migration and
  a restart): M600 via MDI through the WebUI's WS path (set_probe_vars, then
  `T<n> M600`; tool change confirmed, probe contact simulated per G38) — in
  identity and under TCP: length stored, TCP restored after the TCP run. It
  found, each fixed and re-run live:
  - the bundled routine read `#<_ini[DISPLAY]DEBUG>` unguarded — every M600
    on an INI without the key aborted ("not defined"; the XYZAC INI has DEBUG
    only in [EMC]). Read behind EXISTS now, absent = 0;
  - set_probe_vars replied `mdi_set` False on every success (`ret != 0`
    against RCS_DONE 1; the dispatch spy returns 0 and hid it) —
    `_cmd_rc_failed` now, live `mdi_set` True after the restart;
  - "Return to start position" on (the examples' and upstream's default)
    refused the return after a longer tool measured from the top of travel —
    the common `G53 G0 Z0` + `T<n> M600` ("would exceed Z's positive
    limit"; the length was stored). The XYZAC template has it off; the same
    sequence (42 → 62 mm tool from Z0) completes;
  - an M600 that errors or is aborted under TCP stays in identity (no NGC
    finally; `on_abort` does not touch kins) — bounded at a line: the chip
    shows Machine, Measure Current is identity-only, README says so.
  The config had no WebUI toolsetter section, so the form / Measure Current
  had pushed TOOLSETTER_FALLBACK's zeros into the var file (3004–3106 zero,
  the backup of the installation keeps the evidence); the section was saved
  for the XYZAC INI through the gateway's own save path with the template's
  values (reversible: Reset Toolsetter). Two defects found on the way are
  NOT this branch's and go to review R15 with evidence: the WebUI pushes a
  never-saved section's fallback zeros to the machine, and the
  loaded-program resolver adopts a subroutine file when an MDI call into it
  ends in an error with no program loaded (reproduced: `active_file` =
  `remap_subs/m600.ngc`, previewed as the program). The M600 programs in
  `nc_files` are 3-axis programs (T8 not in the XYZAC table, X to 346 against
  ±250): their preview now reads "Requested tool 8 not found", the honest
  next message, not a remap problem.
- Codex review R15 (same day): five migration findings, each fixed with a
  red-first test and Codex's installer probe re-run green on all eight cases
  (`14b4de7`). The datum is the kins pin `z-rot-point` (0 old, -500 new, any
  other value refused before writing) — not the display name, not the Z max;
  the INI's own absolute Z values shift uniformly, so a restricted window
  stays restricted. State seeded from the NEW template is not shifted again.
  G28/G30 are the controlled point WITHOUT the tool offset (live: G43 H1003 =
  46.953 active, G30 lands on joint Z -26.275 as without) — a stored Z
  outside the old window was never reachable and becomes the top of travel;
  the plate is different (the tip touches it). The WebUI's toolsetter
  section moves with #3102 in the same run and is its provenance (a saved
  touchZ makes the var triple the operator's, whatever it reads); a running
  gateway refuses the settings write. An installed program byte-identical to
  a superseded shipped version (the old XYZAC demo, sha256) follows the
  example — also on an install migrated before the fix; an edited one stays,
  the current one goes beside it.
- R15 B2 (`802888c`): the loaded program changes only from a load context —
  the gateway's own load_file / unload_file (gateway_util.LoadedProgram);
  a subroutine never becomes the program because STAT.file stays on it
  after an MDI error with no program loaded. First sight after a gateway
  restart is the only place a subroutine search path is a hint. Codex
  rejected a path rule: a directory names a search location, not a role.

- Codex review R16 (same day), five findings, none needing the operator:
  - XZ-06/07 (`1f3755b`, `d615f5d`): a command that depends on another's
    outcome is ONE gateway command. The R15 fix left the continuation in
    the browser (`set_probe_vars`, await, then the M600 / `auto_run`): an
    Abort never reached it, a delayed reply started the measurement after
    the abort, and a program arriving meanwhile ran with the first one's
    line, tool and entry XY. Now `mdi` takes `vars` (set first, the line
    only once taken over) and `auto_run` takes the toolsetter values plus
    the program it was confirmed on (`file` + the published preview
    `version` of the text the dialog showed). Abort/estop from any client
    cancel the handler (`_preempt_inflight`) and the run-from-line
    background sequence too (it measured, retracted and started on after an
    abort between steps); the sequence re-checks the loaded path and the
    file's mtime/size before every step that moves; load/unload are refused
    while it runs. Guarding the browser's wait (tokens, epochs) was rejected:
    it could never see another client's abort.
  - XZ-08 (`01b0dd2`): the first sight after a gateway restart has no load
    context either. The directory hint is gone; the proof is the gateway's
    own load record per LinuxCNC instance (`loaded_program.json`, keyed by
    the session-bind identity). Without it the open file is
    `program_unconfirmed` — a warn banner with Load program, never loaded
    or previewed. The connect-time preview read the raw STAT.file (a second
    adoption site) and now reads the loaded program.
  - XZ-09 / XZ-03 rest (`b6fc293`): a state file seeded from the template
    is mapped by meaning onto the INSTALLED INI (joint Z = its home, G28/G30
    Z = its top of travel) — a lowered window kept by the migration starts
    inside it. 0/0/0 without a WebUI toolsetter section is ambiguous (the
    old fallback push, or set directly) and keeps its physical point, with a
    report line; only the old example's unchanged 10/10/-180 is replaced,
    reported. The operator's install was already repaired: a re-run changed
    no state file.

- Codex review R17 (same day): XZ-06, XZ-09 and the XZ-03 rest closed;
  three findings, none needing the operator:
  - XZ-07 (`3cd16ed`): the binding named the file found at ARRIVAL, not
    the text the dialog showed — the version moves only after a re-parse,
    so a file rewritten since the publication still carried it. A text now
    has one identity, the sha256 of its bytes: the publication records the
    text it was parsed from (fingerprinted before the worker, checked after
    it), GET /gcode serves the text and its fingerprint from one read, and
    auto_run is refused unless its fingerprint is the published one AND
    still the file on disk. A stat was rejected as identity: timestamps can
    be preserved, and a write inside one kernel tick keeps mtime and ctime.
    The sequence binds path + fingerprint, never the version (the
    pre-measurement's TLO re-parse moves it on).
  - XZ-08 (`cb142c4`): the record proved the old program until a later
    tick rewrote it. A load/unload is now one transaction: marked unsettled
    before the interpreter changes (else removed, else refused), settled
    only once observed; a failed write stays unsettled and is retried.
  - XZ-10 (`7d66975`): a boolean run-from-line latch stayed set when the
    task was cancelled before its first step or a second abort cut the
    #3116 clear in its finally. The latch is derived from the tasks, the
    end reported by a done callback, the clear its own task.
  - Found in the live check of these fixes (`ae06da7`): after a double
    abort while positioning, the #3116 clear ran before the aborted move
    had stopped and was refused; the flag stayed armed and the next
    pre-measurement of that tool was SKIPPED (2.2 s, no probe trip) — a
    re-inserted tool of the same number would have kept the old length.
    Two layers: the clear waits for an interpreter idle for 300 ms (never
    an MDI with the machine off), and every routine the WebUI starts with
    values carries #3116=0 — a flag no clear could reach (E-Stop, a
    restart) cannot skip a measurement. Only the sequence's own program
    skips, right after it armed the flag, under the latch.

- Codex review R18 (same day): XZ-07 and XZ-10 closed, the merge
  constraint accepted (the fix branch reaches `development` only with
  `feat/viewer-contrast`, where its frontend lives); two findings:
  - XZ-11 (`85b4cab`): a normal start could take over an old skip flag —
    the sequence counted #3116 as armed only after its send had completed
    (an abort in that wait left it set, unreported), and Cycle Start was
    accepted while the clear still waited. The gateway cannot read the
    flag, so it tracks what it sent: `_skip_flag_unknown`, true at boot
    (the var file carries #3116 across a LinuxCNC restart), from the moment
    the sequence may send it (armed before the send), after the sequence's
    own start (the skim consumes it; an abort can cut that short) and after
    an MDI line naming it; false only once a #3116=0 it sent was taken.
    Every start from idle — cycle_start, the first auto_step, auto_run,
    mdi, tool_change (an M6 remap may run the routine) — is refused while
    run from line starts or ends, and clears a flag that may be set first,
    in the same command; nothing starts when that clear fails. A step in a
    paused program clears nothing (the program a start already cleared
    for, or run from line's own).
  - XZ-08 (`f09afbf`): the end of the handler or of the observation window
    resolved a load as if nothing had happened — the next tick wrote the
    OLD program back as settled. Now only the interpreter settles a change:
    a load keeps its window whatever ended the handler (a cancel lands
    after program_open went out); a window that runs out, or an unload cut
    short, leaves the change unresolved — no program loaded, the open file
    named unconfirmed, no settled record — until a load, an unload or an
    empty interpreter resolves it. auto_run waits while a change is under
    way.

- Codex review R19 (same day): XZ-11 closed; XZ-08's rest (`219ecaa`): a
  reload of the same path that task refused left STAT.file on the old name
  — task sets its file only on a successful open — and the requested path
  matched it, so the load counted as observed (the same for loading the
  file named unconfirmed). A name that was there before the request proves
  nothing: a load settles only on the open's own RCS status (read in the
  sliced wait; task has handled the open when the send returns — a refused
  open is `taskPlanError` → RCS_ERROR, emctaskmain.cc) or on STAT.file
  changing TO the path. RCS_ERROR leaves the change unresolved and the
  reply says "LinuxCNC did not open the program"; an unload whose abort or
  reset_interpreter is refused or unanswered leaves it unresolved too.
  Live on the XYZAC sim: the refused reload (chmod 000) answered
  RCS_ERROR, the file stayed named unconfirmed past the window, a reload
  task opened settled it, a normal unload still settled.

- 2026-09-28, operator point P4 (G30), correcting 2026-08-20: LinuxCNC does
  NOT write the parameter file only at shutdown — every Interp::synch()
  saves it (a switch to MDI/AUTO, `task_plan_synch`), as a new file:
  save_parameters writes `.new`, links the old file as `.bak` and renames
  (rs274ngc_pre.cc; live on the XYZAC sim: a new inode per synch,
  `docs/reviews/operator-punkte.k5-synch.live.txt`). The comments that said
  "only at shutdown" are corrected; the WCS cache's mtime reseed therefore
  also takes the interpreter's own state at a synch — fresh data. G30 is
  now a draft saved by ONE gateway command (`set_g30`) that confirms from a
  fresh file: RCS_DONE of the synch AND a new inode AND every value there,
  before (the conflict check against the draft's basis) and after the MDI
  write (the read-back); `read_g30` is the confirming read, `capture_g30`
  takes STAT.position (G30.1's own quantity, WRAPPED_ROTARY normalised) —
  both machine-frame only. The gateway's writers of that file share
  `_var_file_lock` (after `_cmd_lock`), a cancelled writer thread holds it
  to its end; an external editor is outside that lock (Codex R21–R24).

## 2026-10-01 (suite stop) — Schema 10, goldens, and the TWP live gate is stale since R15 B2

**Schema 10** (`PREVIEW_SCHEMA` / `EXPECTED_PREVIEW_SCHEMA`, 76df618): the start
tool state (`tlo_start` / `start_known` / `start_reason`, `violations_reason`)
and the `%` init phase of VP-I20 (Codex R51–R60). It reached the live tree only
with the suite stopped (a fresh worker's 10 against a running gateway's
imported 9 is the mismatch edge's endless re-parse). Goldens: `3axis` haus /
kontur / 1001 against a headless `DISPLAY = dummy` copy of the 3-axis INI
(stdin on a FIFO; the writer is the exec'd `sleep` — killing it shuts the
instance down), `twp_gantry/twp_simple_example` against the running gantry
suite — every one moved in the schema field ALONE (`check` showed only
`preview_schema 9 → 10` before regenerating; none is a `%` program on a
rotary config), then CLEAN. `tool_basis_pairs.json` regenerated the same way
(schema field only). After the XYZAC restart a gateway `load_file` of
heavy_test published schema 10 once and nothing followed for 40 s (no loop).

**The TWP live gate (`test_suite.py live-twp`) is stale.** Its goldens step
passed; `live-parity` failed all eleven runs with "gateway payload never
settled": `sim_parity.py` (and `twp_parity.py`'s run capture) still open
programs with `linuxcnc.command().program_open`, and since R15 B2 the gateway
takes a program only from its own `load_file` (`status.file_flip_ignored`,
"no load context") — so it never parses the corpus program. `load_file` also
admits only files under the program folder, while the runner materialises the
corpus into its output directory. The gate has not run since 2026-09-27; it
needs its own migration (load through the gateway, corpus under the program
folder, the button/capture scripts checked for the same assumption) before
its next acceptance — a harness defect, not a product regression of schema 10.

## 2026-10-02 — Package 4: one geometric pattern for every bound (replaces R44 VP-I10's screen-px dash)

**Why.** The operator (2026-10-01): the box dashes "ändern beim Zoomen die
Länge der Elemente" — lines in one place, dots in another. R44 VP-I10 held the
dash in CSS px along each projected segment, so the dashes crawled along an
edge whenever its projected length changed. Plan
`docs/reviews/viewer-marks.plan.md` Fassungen 2–3.1, agreed by Codex R62–R65.

**Rule (replacing VP-I10 for the bounds; the pins keep their screen dash).**
Every bound — the machine box, the toolpath box with its orange overflow, both
reach outlines — draws GEOMETRY-ANCHORED cells: a unit (a box edge, a reach
chain with a stable identity) is cut into N = 2^k equal cells phased at its
fixed first end; N is per-unit state, re-chosen with hysteresis (×1.25) so the
mean VISIBLE cell (L_visible / (N · Δt), Δt the visible parameter interval)
stays 6 … 12 CSS px nominal, N ≥ 2, N ≤ 2^14. Promise: a visible piece longer
than 15 CSS px below the cap holds an inner cell boundary — no pixel or
legibility guarantee beyond that.

**The second cue.** With one pattern the dash length tells the boxes apart no
more; the pair table's box cues become `["ticks", "label"]`. The toolpath box
carries dimension end marks (a light underlay under a dark core); each box a
type label (variant (ii) — the operator chose it on 2026-10-02 against (i), the
size labels alone, from renders; a label is drawn over the machine exactly
when its box is — the layer's "On top", the operator's rule of the same day —
otherwise a model part hides it like the box).

**Deviation from the agreed plan (named for Codex R66).** The end marks are
2 px core / 4 px underlay, not Fassung 3's 1 / 3. Measured in the e2e guard
at DPR 1 over the model's mid grey (behind `[135,139,145]`): a 1 px core
centred near a pixel boundary rendered as `[76,79,82]` at best — 2.42 : 1 —
and on the boundary itself as two half-covered pixels, (dark + light) / 2, the
model's own grey. A 2 px core covers a whole pixel at any offset; the underlay
keeps the plan's 1 px overhang across and, through LineMaterial's round
screen-space caps (half the width beyond each end), at each end. At DPR 2 (the
operator's Mac) the plan's widths would have held; the change is for DPR 1
surfaces.

**A defect found on the way (older than this branch).** `rebuildOverflowEdges`
refused any zero extent while the toolpath box itself is drawn for a FLAT
program and clipped to the inside — the part of a 2D program beyond the
machine window simply vanished, a limit finding with no mark. It now follows
the box's own rule (nothing drawn only when every extent is zero); red-first
unit test in both line modes.

## 2026-10-02 — Package 5 stage A: the portrait macro row

**Why.** The operator (2026-10-02, from the package-5 renders): in portrait
the macros belong "zwischen 3D viewer und dem unteren panel … horizontales
scrollen … braucht nicht so viel platz". The bar was a vertical middle
column there — at 900 × 1200 it took 106 px of the content column's width
(measured: content x 304 → 410, width 588 → 482).

**Rule.** `MacroBar.vue`, mounted in ONE of two places by orientation:
landscape as before (a row under the content), portrait inside
`.viewerColumn` — viewer and bar are one flex item carrying the viewer
floor, so the side pane and the content keep exactly their place and size
with or without macros and the viewer gives the row (named: the floor
counts the bar). A button never squeezes (`flex: none`) — the row scrolls;
nine macros in the portrait column had cut every name off, a defect the new
guard found (it applied to a crowded landscape bar too). An orientation
change mounts a new bar: a hold in progress runs nothing (the unmounted
button's timer is cleared and Vue drops an unmounted component's emit — two
layers; the guard holds the property), a focused macro keeps the focus by
its id, an open parameter dialog's opener is re-pointed
(`modalRegistry.repointOpeners`), the fades re-attach.

**Guards.** `layout.spec` portrait 100/150 % (one row right under the
viewer, the column's full width, side pane and content unmoved, the viewer
gives exactly the row, every name whole on one line, the last macro
reachable by scrolling, the far fade on); the strip-state frame measures the
side pane too and the portrait exemption shrank to the viewer's height (red
at 3c9cc25: content and side pane moved 106 px); `run-hold.spec`
orientation change mid-hold, focus, dialog return (red without the focus
restore and without the re-point). Codex reviews it in tomorrow's combined
round (no tokens on 2026-10-02).

## 2026-10-02 — Package 5 stage B: macros as files in the gateway

**Why.** The operator chose macros as LinuxCNC subroutine files (plan
`docs/reviews/makros.plan.md`, Fassung 3; Codex R69 VP69-01..05 answered,
the R70 plan round pending — Codex was out of tokens, the operator had the
work continue for one combined review).

**Rule.** See CLAUDE.md "Macro files". The decisions worth keeping:
- ONE parser, in the gateway (`macro_files.py`); the client shows its result.
- `run_macro` builds the call line itself, bound to the sha256 revision the
  operator saw, after a FORCED `SET_MODE(MDI)`: LinuxCNC's subroutine offset
  cache is emptied at the END of a plain MDI o-call but not after an MDI
  remap — a helper's stale byte offset would run the edited file from the
  wrong place. The forced switch is LinuxCNC's own MANUAL→MDI reset path
  (emcTaskSetMode → emcTaskAbort → Interp::reset → offset_map.clear); its
  one ignore case, an active jog, is read at its source (`motion.jog-is-active`).
- ONE admission for writers and starts: a start claim per MDI/AUTO start,
  released only by the status poller on proof; macro writes publish under
  `_source_lock` right after re-checking it.
- The macro folder is the LAST SUBROUTINE_PATH entry (Fassung 3 said first):
  first, a macro named like a suite routine would replace it for every
  caller, the tool-change remap included.
- A finding on the way: LinuxCNC's INI reader cuts a line at 255 bytes —
  the installed TWP SUBROUTINE_PATH silently lost `surfacemap`. The examples
  now use relative entries through links; install and config check refuse /
  report a cut line. The operator's installed INIs change only when they run
  the installer.

**Guards.** `test_macro_files.py` (18 tests incl. every example), `test_macros_gateway.py`
(23; eleven mutations each red), `test_example_install.py` (5 new, red
against the old installer). Not yet: the native acceptance of the cache reset
(the plan's byte-arithmetic red case on a headless sim) and the examples on
a running sim — both owed before the combined review.

## 2026-10-02 — Package 5 stage C: the Macros tab, files on the bar, CodeEditor

**Rule.** See CLAUDE.md `MacrosPanel.vue`, `CodeEditor.vue`, `MacroBar.vue`.
The decisions worth keeping:
- The bar shows the earlier settings macros first, then the macro FILES named
  in the `macros` section's new `bar` key (the merge keeps it; a section from
  before package 5 passes through unchanged). The earlier editor's save used
  to write `{ macros }` alone — it would have dropped `bar`; it saves the
  whole section now.
- One run rule for every place a macro file runs (VP69-05): `macroRunBlock`
  reads the open editor's basis — draft, loading, conflict block THAT file.
- The sixth tab: the narrow threshold is MEASURED (a width scan of the real
  tab list — first unclipped 431 px; a text-width estimate had said 428 and
  the new guard caught 1 px clipped per column), 432 px. A width change that
  flips the navigation while a tab holds the focus hands the focus to the
  select (it used to fall to body, where an arrow jogs).
- A refused tab switch from the narrow select left the select SHOWING the
  refused area (Vue does not touch an element whose bound value did not
  change): TabPanel puts it back.
- Selecting a macro opens its editor without the strip keyboard; a tap into
  the text opens it (the program's Edit stays the deliberate act it was).

**Tests moved with the editor.** Settings' macro draft was the fixture of
four guard tests: dialog case 3 (now the gamepad wizard through a header
navigation), case 20 (now in the Macros tab), UI-D01 (a confirmation that
opens while a program runs — Remove Profile — and the Machine section's text
field), the stack-close test (its Settings half is gone: no Settings draft
exists that no dialog covers; the tool editor half stays, with the Space
check). New dialog cases 23–25 (New macro, Delete macro file, the tab's
discard). Red: no focus hand-over, no select revert, a draft that does not
block — each fails its guard.

## 2026-10-02 — Package 5, operator live look: the earlier macros dropped

The operator's live look of the integrated stack (packages 2–5) asked
"brauchen wir earlier macro? ist das nicht veraltet?" and decided "ich würde
die alten makros fallen lassen". Macros are FILES only now:

- The bar shows only macro files (`macroBarItems(bar, folder)`); the
  parameter dialog reads its file live by name; `useMacros` keeps no
  settings-macro path, no `updateMacros` provide, no preview.
- `EarlierMacros.vue`, `macroConvert.ts` ("Convert to file") and the param
  helpers for `{placeholders}` are gone; the New template moved to
  `macroTemplate.ts`.
- A stored `macros` list stays in the `macros` settings section EXACTLY as
  stored (`mergeMacrosSection` passes it through — no filter, no cap): never
  used, never rewritten by a save of the bar; the console says once that it
  is there. Dropping a feature must not drop someone's data silently. The
  operator had none.
- A file macro's parameters are number fields: Enter opens the field's
  keypad (the number-field contract) and never executes — the D6 rule
  "Enter moves on" was a text-field rule; its handler is gone.
- Tests: the guards that existed only for settings macros were PORTED to
  files, not dropped (run-hold: orientation change mid-hold, the Execute
  hold following its file, Enter never executes; dialogs case 6 and 25,
  forms, keyboard-guards' leave guard, layout's portrait row and strip
  state), on ONE mock: `e2e/macroFolder.ts`. Dialog case 20 (delete a
  settings macro) went with its dialog; case 24 deletes a file.

## 2026-10-02 — Operator live look: one action row per tab, management behind "More"

"vielleicht sollten wir das vereinheitlichen … new, file, upload und wo
notwendig edit … mit einem drop down button … run und abort nebeneinander,
vermutlich eher links, und den drop down ganz rechts". Program, Tools and
Macros now share ONE head shape: the object line, then ONE action row — the
machine actions with Abort beside them on the left, the management (and
Program's run options) behind "More" at the right end.

- `MoreMenu.vue` (see CLAUDE.md): a native-popover disclosure, its items the
  catalog's controls with their gates; arrows prevented inside (keyboard
  jog); close + focus the trigger in the click CAPTURE phase so a dialog an
  item opens returns to More.
- Words unified: Upload (Macros' Import), Download (Macros' Export), New
  (Tools' "+ Add"). Macros has no Files — its list IS the file list; Program
  gets no New (not asked).
- Measure Current is the Tools tab's primary action (green), like Start and
  Run.
- N80 reformulated: Abort ENDS the machine actions; with More, More ends the
  row at its right edge after Abort; without (MDI, Probing), Abort does as
  before. The narrow-only fold (`.panelMore` / `.foldNarrow`, round 4
  UI-DI09) is gone: the management is behind More in every width; Program
  narrow keeps its 2 × 2 run grid with More below Abort and its three code
  lines (layout.spec).
- The macro bar is a dense area (compact control height) with its own Abort
  at the right end, outside its scroller (8142c5b).

## 2026-10-03 — Operator: the Macros tab like the tool table; Download; More keeps its width; thin scrollbars

Rendered first, then decided ("tip auf zeile und dann run oben, kein knopf
in zeile · eigene felder wie im bild · ja · ja vorerst nur so wie linuxcnc
es liest"):

- The Macros tab is laid out like the tool table: a search row with a bar
  filter, one table (Macro sortable · Description · On bar · pencil · trash
  · bar order), one line per macro. A tap on a row selects it for Run; no
  button in the row — the row's name is the keyboard's way (one Tab stop,
  every navigation key prevented). Narrow, the description leaves.
- The editor is a dialog like Edit Tool: File name, Title and Description
  as fields over the code. The fields ARE the header lines
  (`macroHeader.ts`, mirroring the gateway's parser — one shared case file
  read by both tests). A Save under another name renames the file in ONE
  gateway step (new name free + old revision unchanged, publish, remove the
  old — or nothing) and keeps the macro's place on the bar. The inline
  editor of 2026-10-02 is gone.
- No Files in Macros: the list IS the folder; a browser would list the same
  files again.
- Download in every management More: the loaded program (`GET /gcode`), the
  tool table FILE as LinuxCNC reads it (new `GET /tool-table`), the selected
  macro — bytes unchanged. Catalog `fileDownload`, gate `always`.
- More kept jumping when opened: the named options left the label, and an
  open More is selected = semibold. It now reserves its widest label in
  semibold.
- The macro parameter dialog drew a wide black scrollbar: `.dialogContent`
  always scrolls in a low window, and seven dialogs lacked `.scroll-thin`.
  The thin bar is now part of `.dialogContent`; `measureLayout` and
  `dialogs.spec` flag any scroller without it (`thick-scrollbar`, by style —
  headless Chromium hides scrollbars, no screenshot ever showed it).
- Measured on the operator's question: Start, Step, Pause and Abort are one
  height (32 / 44 px, 66 px at 150 %).

## 2026-10-03 — Codex R70: the macro write admission holds through a cancel; a start is released only on proof

Codex reviewed plan package 5 and its implementation in one round (R70,
`docs/reviews/viewer-palette-fest.ideen.md`) and reproduced each finding
with a red counterprobe; every fix carries its own red proof (10 gateway
mutations, 4 for the INI check, 4 frontend mutations, one on the live
controller — `docs/reviews/makros.live-r70.txt` — in the R71 request).

- **A thread cannot be cancelled** (VP-I29, P1): a cancelled PUT left
  `_source_lock` while its `os.replace` still ran — a start got its claim
  in between, and a cancelled rename removed a second client's
  acknowledged save. The publish, a rename's removal and its rollback are
  now ONE commit held to its end under the lock (`_thread_to_end`, the
  `_var_file_thread` shape), DELETE too. Tests hold each file operation on
  an Event and cancel twice.
- **Completion is proven, never inferred** (VP-I30, P1; the plan said
  "not RCS_EXEC"): task reports RCS_ERROR for a LATER refused command while
  the MDI still waits in its queue. A claim is released on RCS_DONE (task's
  DONE needs every queue empty) at an echo ≥ its serial, or on its OWN
  error (echo = its serial, nothing queued, execution done, interpreter
  idle, two polls ≥ 20 ms apart), from a status read after the send; an
  unknown value keeps it.
- **A refusal says what it is** (VP-I31): `{error, kind, reason, …}` per
  `scripts/test_fixtures/macro_refusals.json`; a disk conflict carries the
  revision read under the same lock. The browser mock answers from the same
  file — it used to add a revision the route never sent, and every spec
  passed on a Keep editing the product broke.
- **A late read is checked** (VP-I32): the editor turns clean only on the
  revision the list names now.
- **One admission of the file** (VP-I33): the list skipped a link out of the
  folder, the direct GET (and a start) followed it.
- **INI order** (VP-I34): a moved line is no drift only while LinuxCNC
  reads the same — its key's values keep their order (first-wins `find`,
  ordered `findall`), REMAP excepted (a table keyed by the code; with every
  code once its lines are a set — the installed XYZAC INI has the suite's
  REMAP lines first, and comparing them in order brought back the false
  drift the filter was made for), and a repeated section is compared in
  order (only its first block is read).
- Codex's answer to the open question: a general sideways check for every
  side tab and dialog. `sidewaysOverflow` (layout-audit) found Settings'
  scroller 6 px past `.tab-content`, whose `overflow: hidden` cut its
  scrollbar (fixed), and two tables that scroll sideways on purpose (the
  Offsets table past its axes, the G-code reference's one-line syntax —
  marked `data-scroll-x`).

## 2026-10-03 — Codex R71: a macro file is admitted without waiting; one serial counter per command buffer

Codex closed VP-I29–32 and VP-I34 and left two points (R71,
`docs/reviews/viewer-palette-fest.ideen.md`):

- **The admission must not wait** (VP-I33 rest, P2): `_macro_bytes`
  opened before it checked the type — a named pipe `pipe.ngc` waited in
  `open()` for a writer (the list, a read, the commit gate under
  `_source_lock`), a directory `dir.ngc` raised from `fdopen` (500). It now
  opens with `O_NONBLOCK` (beside `O_NOFOLLOW`) and checks `S_ISREG` on the
  DESCRIPTOR, closing it on every refusal, before anything reads: both are
  refused at once, "leads to no file". A pre-check by path alone would leave
  the type free to change before the open. Red without `O_NONBLOCK` (the
  admission waits) and with the type checked after `fdopen` (the directory
  raises); Codex's own probe is green.
- **The serial is the buffer's** (correction): the plan named a limit —
  "another command channel counts serials of its own". Codex measured the
  installed NML natively: two `RCS_CMD_CHANNEL` objects on one buffer got
  1, 2, 3 in turn — `NML::write` numbers from the CMS buffer. Every writer of
  task's command channel (halui, a second GUI) draws from one counter, so an
  echo names exactly one command. No further guard was asked; the binding to
  this instance's buffer stays the premise.

## 2026-10-03 — Operator: the G-code reference as wide as Settings; the active codes open it on "Active now"; a code jumps to its entry

Two ideas of 2026-10-01, rendered first (acceptance page V10), then chosen
("variante b hört sich gut an"):

- **(j) Size:** the reference takes Settings' tier (`lg` `wide`, 760 px)
  instead of 480 px; Name and Syntax wrap, so nothing scrolls sideways (the
  `data-scroll-x` exemption of R70 is gone and the sideways check now holds
  the reference too). A dialog under 520 px (portrait at 150 %) shows each
  row as a card under the same sticky head. Codes sort naturally.
- **(i) Variant B:** the Safety strip's active codes are one button that
  opens the reference on a new "Active now" filter — every active code with
  its explanation at once. Variant A (each code its own chip) was rendered
  too: on touch every chip needs the 36 px height, the codes took three lines
  and the M-codes scrolled out of the status box.
- **Jump:** a code tapped in the program opens the whole list AT its entry,
  marked (tint, bar, `aria-current`) and scrolled into view; it used to set
  the code as the search text, and "G1" listed G10 to G19 and every
  description containing it. G01 resolves to G1, G10 to all its L forms; a
  word with no entry still searches. Recommended in the renders, built on
  the operator's standing "follow the recommendations".
- Guards: `e2e/gcode-reference.spec.ts` (8 mutations red: the narrow tier,
  one-line syntax, no cards, the block without the filter, no mark, no
  scroll, the old search, G01) and `gcodeRefView.test.ts`.
- The first gate on it failed in `layout.spec` (17 strip tests): a `.sep`
  between the G and M lines INSIDE the button counted as a section rule a
  control lies on — the line is gone, a gap separates them; and in portrait
  with an input helper the status detail (by design, D7) folds the block
  away, which the strip-state invariant read as "4 controls became 3" — it
  now compares the pinned controls there (`refControls`), and the negative
  control still sees the band's re-flow.
- **Firefox, 2026-10-04 (operator: macOS — choosing a group did nothing;
  Linux — the open list flickered back to the current group):** the dialog
  took the active codes as a NEW array from every status packet, re-rendered
  5–30 times a second, and Vue re-assigns a bound `<option value>` on every
  render — Firefox rebuilds an OPEN dropdown on any change inside the select
  (measured: 20–60 writes per 30 packets; Chrome ignores them). The codes now
  come from the two strings (an unchanged packet hands over the same array)
  and the options are `v-memo`'d, so a run changing the codes writes nothing
  into the list either. Guard: `gcode-reference.spec` counts mutations
  inside the select over 20 idle and 20 run packets — red without `v-memo`.
  A sweep found no other select written by status (side panel, probing
  procedure, jog step, tool and macro filters: 0).

## 2026-10-04 — Operator: the tool table hung on "Loading tools…" until a browser refresh

The Tools tab sent `get_tool_table` and waited — with no limit — for any
reply carrying that command name. The gateway answered every read (the
trace's only cancelled reads, at 07:47 and 10:34, had run 0–5 ms: pages
reloading when the Mac woke and when a merge reached the served tree), so
the read was lost on the client side: a request dropped in a reconnect, a
page that reloaded mid-read. Nothing ended the wait and there was no Retry
(it showed only with an error).

- Both readers (Tools tab, Tool strip) go through `request()`: their own
  reply by req_id, the newest read only. A slow read is said after 8 s
  ("No reply from the gateway yet — retry") and its late reply is still
  taken — a long command ahead of it in this client's FIFO is legitimate;
  60 s without a reply or a lost connection end the read with the reason.
  A table not read says so instead of "No tools in the table".
- The strip read the table only by riding on the tab's replies; it now
  reads again on `tool_table_changed` itself.
- Twelve e2e sites pushed an UNSOLICITED `get_tool_table` reply into the
  page — a path the gateway does not have. They now serve the table like
  the gateway (`publishToolTable`: the mock's new `replyFor` answers each
  read with its req_id, then `tool_table_changed`).

## 2026-10-04 — No select is written while the machine talks (a guard for every menu)

After the reference's group list (Firefox, the same day) the operator asked
whether every menu had the fix. `select-writes.spec` now watches every select
of the app in the state that shows it while 20 status packets flow (position,
the motion mode G0 ↔ G1, the spindle tool, the feed) and a gamepad is polled,
and requires no mutation inside any. It found one more: the gamepad mapping
selects in Settings were rewritten 242 times in 20 packets with a pad
connected — every poll re-rendered the tab. Their ROWS are `v-memo`'d by
binding and label (a `v-memo` on the options, nested in the rows' `v-for`,
is not honoured — the lint caught it in the first gate). Red: either memo
removed.

## 2026-10-04 — The hint survives its own press's reveal (choices.spec's flake, root cause)

`choices.spec` "a reserved work offset … explains itself" failed in three
full gates (the hint at the reserved G59 not found) and passed alone. An
event log under CPU load showed the order: pointerdown focuses G59 — half
hidden at the strip's right edge — click shows the hint, and 24 ms later the
browser scrolls the focused control into view; the hint closes on any
scroll, so it closed itself. Whether the scroll came before or after the
hint was timing — hence a flake, and the same for the operator tapping a
half-hidden option. A scroll within 300 ms of the hint is now the asking
press's own and re-places the hint at its control; a later scroll closes it
as before. Guard: `choices.spec` does the click and the scroll in one task
(the scroll event always after the hint) — red with every scroll closing;
the old test passed 30 of 30 under CPU load.

## 2026-10-04 — Operator: the message center like the reference and the Macros tab

The operator asked for the message list rebuilt like the G-code reference and
the macros: categorised, a sortable head, a filter and a search row, the
trash instead of the X. Rendered first (acceptance page V12); the operator
took every recommendation: ONE menu for the type and the origin, LinuxCNC's
three type names (Error / Info / Display), a Source column, the trash
deletes at once (Clear All keeps its question), three rows at a time on the
touchscreen landscape are enough. The renders found the old list broken at
150 % portrait — its text one letter per line — and no guard had looked:
`messages.spec` now requires each card's text across the card, no cell over
another and nothing sideways (red with the table layout there and with the
first render's actions beside the meta line); the header's Copy / Clear All
become symbols there (with their words the header ran 8 px out of a 255 px
dialog). Origins are new: a message stored before them shows "—". The count
moved into the title (a footer line cost the low touchscreen dialog a row).
The filter's options are constant, so its `v-memo` carries nothing today —
the guard (`select-writes`, messages arriving while the center is open) is
proved red with options whose label changes with every message.

## 2026-10-04 — Every dialog scanned narrow too (150 % portrait, touch)

The message center's header ran 8 px out of its dialog at 150 % portrait and
no guard saw it: `dialogs.spec` checked sideways overflow at the desktop size
only. Each of its 25 dialogs is now scanned a second time — opened at the
desktop size (its way in is a desktop tab or button), then 900 × 1200 at
150 % with touch density: nothing sideways, the dialog inside the content
area. It found two more: Program Stats (`min-width: 340px`) and Run from line
(`320px`) ran out of the 296 px content area on both sides — a min-width
beats a max-width. Every dialog min-width is now capped by the room like its
max-width. Red: either floor restored, the message center's header with its
words.

## 2026-10-05 — The ViewCube named by axis; the corner gizmo is gone

The operator reported the corner gizmo under the scrub bar (it was drawn in a
fixed 140 px viewport 8 px above the canvas's bottom-right, and the bottom
column spans the whole width) and then that the cube's labels were wrong on
the 5-axis sim: FRONT/LEFT were fixed to +X / −Y, while a mill's front is
usually −Y — its "LEFT". From renders (acceptance page V14–V18) the operator
chose: the faces named X+ … Z−, lightly tinted by axis; in a straight view the
two in-plane axes as plain arrows (no dark outline, like the old gizmo) on the
DISPLAYED square's border — the whole side long, the letter outside past the
tip — fading in only near a straight view; no corner gizmo. Rejected on the
way: the gizmo lifted above the bottom column (no room on the touchscreen,
there it vanished) and axes out of the cube (the cube shrank 82 → 56 px).
The view presets are renamed by the face they show ("front" was +X). Guards:
`cubeFaces.test.ts`, `viewcube.viewer.spec.ts`; red with the arrows on the
cube's edge, from the wrong corner, in every view, the letter inside, two
names swapped and the arrows grey.

## 2026-10-05 — The narrow Program head is two rows, Step and Pause as symbols

At 150 % portrait the run grid was three rows (Start · Step / Pause · Abort /
More) and the panel scrolled with two code lines in view. Measured for the
operator (acceptance page V14): in the 269 px row, Start · Step · Pause with
their words fit only up to "Start L123" (265 px) — "Start L1234" was 4 px too
wide, the row scrolled and cut Pause and More. With Step and Pause / Resume
as symbols (43 + 39 px) "Start L1234567" needs 223 px. The operator chose the
symbols: two rows, Start · Step · Pause, then Abort … More; the words stay
the buttons' names (aria-label) and show in every wider pane. Guard:
`layout.spec` with a real selection at line 1234 of a 1300-line program —
red with the words kept, the old 2 × 2 grid, Step without its name and More
in one column.

## 2026-10-05 — Codex R74 VP-I35: the cube's letters stay whole inside its canvas

Codex found the X cut at the top of the cube canvas 5° off Z+ (azimuth
150°) while the arrows were whole and fully shown: near Z± the face turns
with the azimuth, a letter past a tip lies towards the square's diagonal and
the tilt adds to it; the canvas frame (±0.85) only held the six straight
views my tests checked. The cube keeps its decided size and the arrows their
border: each shown letter is kept whole inside the canvas per frame
(`keepInCanvas` — its quad plus the outline; it moves in just as far as it
must). Guard: every face tilted 5 / 10 / 15° at 24 azimuths, each shown
letter's quad inside the canvas, and no letter ink on the canvas edge in
Codex's view and in the Y's tightest — red without the keep and with only
the centre kept.


## 2026-10-05 — Operator: every flash runs on one clock

The operator saw the E-Stop button's Reset and the state banner blink
independently. Both flash on `--flash-duration` (0.6 s, step-start), which
fixes the RATE and never the PHASE: a CSS animation starts when its own
element starts flashing. The banner flashes from the safety trip (or a lost
connection) on, the button only from the E-Stop state a status later — in
the mock 315 ms apart, half a period, the two exactly against each other.
Live, the trip flag (the reader's latch) and STAT's estop ride different
polls, and after a reload the first status can land in the frame of the
connect, so the banner keeps its "disconnected" start. `flashClock.ts`
puts every `flash-` animation on the document timeline's phase
(`startTime = 0`, one `animationstart` listener at the document): every
flash of one duration is in step whatever started first and however often
an element re-mounts. Pulses, transitions and the banner's fade are left
alone. Guard (`appearance.spec`): trip first, E-Stop 300 ms later — both
starts at the timeline's, and banner on ⇔ button on at every sample over two
periods; red without the listener and with a wrong prefix, the samples
alone red too (banner on, button off).
Codex R76 confirmed the clock in Chromium and Linux Firefox (startTime 0
holds, CSS still cancels and restarts the animation) and found VP-I36 in the
guard: Firefox serialises the computed colour as `color(srgb …)` on a 0–1
scale, which the sample check read as "off" every time. Each sampled colour
now goes through the page's canvas parser to RGB 0–255 before the tint is
judged; green in Chromium and Firefox, the samples alone red in both
without the clock.

## 2026-10-05 — Operator: the simulation gets a side tab; the bar is one row

Clicking through collisions changed the findings row's text ("→ L42
(rapid) ~2.0 mm … through L45", the sweep's tool list) and the bar folded
into its compact form and back under the operator's finger; opened, the
compact form stacked four rows over the DRO in an order the operator called
"extrem ineffizient". From renders (variant A of two; B — the findings
inside the Program tab — pushed the code out of view on the 1280 × 800
touchscreen): the scrub bar is ONE row (Sim, play, the timeline, the time;
a narrow viewer gives the timeline its own row, by width), and a seventh
side tab "Simulation" holds the collision check with its progress in %,
ONE list of the timeline's marks (× ▲ ●) with the body pair or the limit in
words, a filter and ‹ › named for the shown kind, and the speed in 1-2-5
steps. The tab never takes the focus by itself when the simulation starts;
during a run its list marks the next event. ScrubBar stays the ONE owner of
the simulation and of the finding navigation (Codex R31–R34): it publishes
the rows built from its own targets and the tab calls its jumps
(`simPanelStore.ts`) — a second navigation would drift from the marks.

Same day, the operator: "the dropdown is very tall and its text does not
need the room". `.denseArea` joins `.strip` / `.dataTable` / `.macroBar` as
an area whose controls take the compact height (28 / 36 px): the search and
filter rows (Tools, Macros, messages, reference), the narrow pane's area
select row and the Simulation tab's rows. Forms keep the full height.

## 2026-10-06 — Codex R78: the Sim tab owns its focus; one order; a tool change ends a reveal

VP-I37 (P1): a new collision result replaced the rows while one held the
focus — it fell to body, and with keyboard jog bound to the arrows the next
arrow jogged. The tab now owns the focus it holds: before every change of
what it renders it notes where the focus is, after it a focus that fell out
goes to the same row, the same control, the row now at its place, the list
filter (a select — the shortcut map leaves its keys alone), else the panel
itself, which keeps the navigation keys. VP-I38 (P2): the steps through
mixed kinds sorted by position alone; where a tool change, a limit and a
collision share a moment they went down the list and back up — list and
steps now share `simRowOrder`. VP-I39 (P2): a jump to a tool change kept the
previous finding's reveal; it ends it now (the stored layers untouched).
Guards: a result change under a focused row and an emptied list with the
jog bound (a control jog first), the mixed steps through a three-way tie
both ways with the wrap, the reveal ended by a row and by a step, after a
finding on a hidden feed and on a hidden rapid — each red without its fix. Codex's note on the keys test taken: it waits for the
client's machine state and retries the control jog until the settings
arrived.

## 2026-10-06 — Codex R79: VP-I37–I39 closed; a machine-state wait by the button's name

VP-I40 (P3, test care): the Sim keys test waited for the machine state by the
safety strip's TEXT ("power off" / "power on") — the power button keeps its
width with both words in the DOM, the other one `visibility: hidden`, so the
strip's text held both in either state and the wait passed before the state
arrived (an occasional Chromium timeout after Machine OFF). It waits for the
button by its exact accessible name now, which only the shown word gives.

## 2026-10-06 — The Sim list follows the position; the bar's claim survives a re-mount; table lists keep the scrollbar's room

Operator, live look: (1) ‹ › in the Sim tab did nothing although the
simulation was on. The page had been open across the hot reload that
brought the R78 fixes: Vue builds the re-mounted ScrubBar before the old
one's onUnmounted runs, and that hook cleared the tab's actions
unconditionally — the new bar's registration with them. `claimSimActions`
returns a release that ends only its own claim (actions, rows, availability);
`simPanelStore.test.ts` swaps a keyed bar through a minimal custom renderer
(Vue's own order, no DOM) and is red with an unconditional release. A fresh
page stepped through the operator's program (haus.ngc on XYZAC, 201 rows)
in the mock. (2) The list follows the position like the code panel: the
marked row — shown, else next — stands in the middle of the list's view
while scrubbing, playing or running; it glides (reduced motion snaps), moves
only the list, and a hidden tab catches up on its next resize.
`sim-panel.viewer.spec` scrubs a 50-row list to three places — red without
the follow. (3) The Macros table's columns moved when the first macro went
on the bar: the macro bar came in, the table started scrolling and the
scrollbar took 10 px from every column's place. `.dataTable.scroll-thin`
keeps the scrollbar's room (`scrollbar-gutter: stable`) — Tools, Macros,
messages, reference and the Sim list alike; `macros.spec` holds every
column's place and width across that change (1440 × 800, red without the
rule). Measured first: with the mock's four macros at 1600 × 1000 nothing
moved in Chromium or Firefox — the change needs a table that fits before
the bar and scrolls after it.

## 2026-10-06 — Codex R81: the Sim list glides the code panel's way (VP-I41)

The follow of the morning restarted a browser smooth scroll for every row;
at ×100 playback Chromium's restarted animation never caught up and the
marked row sat up to 690 px below a 211 px list for 1.5 s (Firefox 1.2 s).
The scrub test had not seen it: `openLayout` emulates reduced motion, where
the follow snapped. The list now glides like the code panel (`codeGlide.ts`
— `visibleBand`, `planGlide`, `glideAt`): each new target over the time
since the last one (30–150 ms), started from the current position held in
the row's visible band, so a row that left the view is back at once and
every glide position keeps it in view; far jumps and reduced motion snap.
`sim-panel.viewer.spec` plays the 50-row list at ×100 with NORMAL motion
(1280 × 800, from 15 %) and requires the marked row wholly in view at each
of 40 samples — red with the smooth scroll restored (rows 15–290 px below).
The claim and the stable Macros columns were confirmed in R81.

## 2026-10-06 — The Sim tab's summary line: always there, every kind

Operator, live: the collision count appeared suddenly and the buttons under
it jumped — the verdict line was rendered only while the check had a view,
and every re-check (a new program version, a work offset, a tool, a basis
change) took it away and brought it back. Asked whether there was room for
the limit violations and the tool changes too: on the 522 px pane yes, in
words; narrow (150 % portrait, ~271 px) only glyph and number — the
operator agreed. ONE summary line is always rendered: × the verdict, ▲ the
soft-limit TOTAL (`violations_total` — the gateway lists the first 200
records; haus.ngc on XYZAC has 200 636, the list 200 lines: "… · the first
200 lines listed"), ● the tool changes. It keeps one line (the limit item
ellipsizes); narrow shows the glyph and the number, the words are each
item's name and title. `.checkVerdict` stays the verdict alone, so the
specs that wait for the check still wait for it. Guards in
`sim-panel.viewer.spec`: a per-frame sampler over a re-published program
(the verdict gone for a while — precondition — and the list head at ONE
place in every frame; red with the line rendered only with a result), the
words wide, the numbers narrow and visible, the capped total said (red with
the short form hidden and with the cap unsaid — the first visibility check
read hidden text and passed, tightened).

## 2026-10-06 — Codex R82: VP-I41 closed; the summary's "?" says the cap (VP-I42)

Narrow, the summary shows the glyph and the number; that the gateway's list
is capped ("the first N lines listed") was only an item's name and its
mouse tooltip — out of reach by touch and keyboard. The summary line ends
in its own "?" (always there, so nothing moves): what the three count, and
when capped "200636 limit violations, a line and an axis each. The parse
sends the first 200; the list shows their 100 lines." (≤ 120 characters —
the existing list help with that sentence would have passed the popover
sweep's 140.) Outside the clipped line, so its hit area is whole.
`sim-panel.viewer.spec` opens it narrow by Enter and by a tap and reads the
sentence; red with the cap sentence left out.

## 2026-10-06 — The clash tint decides per pair

Operator, live (haus.ngc on the XYZAC sim, TCP with A at 53.6°: the Y table,
the yoke and the A bearings run into the column): "the whole Y axis partly
collides but is not highlighted", "the highlight disappears although the
overlap is still there". Reproduced offline with the real STLs, payload,
kins, WCS and tool (identical to the live telemetry: 803 922 samples, 384
pairs, 200 hits = MAX_HITS): the persistent contacts (column ↔ Y saddle,
yoke, pedestals — spans to the track end) have records only on their first
lines; past them the tint reads the onset's span — but only on a line with
NO record of ANY pair. The A drive covers re-enter the column again and
again, and on each of their lines every persistent contact went dark. The
decision is per PAIR now (`viewer/clashTint.ts`, pure; ThreeViewer applies
it): a pair with a record on the line → its intervals; without → its span.
`clashTint.test.ts` holds the haus.ngc shape — red with the per-line test.
The record cap, the static exclusion and the cost of persistent contacts
are an idea round with Codex (R84) and Fable.

## 2026-10-06 — The timeline marks: one bright set in every theme

Operator: "forget the contrasts, and the dark/light distinction — these
colours are too dark and hard to tell apart; what counts is that they tell
apart, the background is secondary; the same colours in every theme, the
bright variant" — and "the text for limit violations and tool changes can
take its symbol's colour", "check other situations where this happens".
The ▲ was `--warn-text` (#8d4500 in the light themes) beside the × in
`--danger-text` (#9c0003): 0.095 OKLab apart, both dark — the operator read
the ▲ as red. The legend in Settings drew the same glyphs in the viewer's
colours, the timeline's ticks in the fills: three colours for one kind.
`--mark-clash` #ff3355, `--mark-limit` #ffa000, `--mark-tool` #3d8bff, the
same in all six theme blocks (0.22 / 0.37 / 0.38 apart; the 3D limit orange
#ff7a00 would have left red and orange 0.17 apart), on every mark of the
three kinds: timeline ticks, bands, glyphs; the Sim list and summary (with
the words that count a kind); the code panel's marked lines; the legend; the
HUD's limit count. The text roles of states (CLEAR, warnings, errors, the
message types) keep their reading contrast — named to the operator as the
other places, not changed. `contrast.spec` exempts mark-coloured text by its
colour; `themeTokens.test` pins the set and the distances (red with a
drifted block and with the ▲ moved near the ×).

Codex R83 VP-I43 (P3): with a full summary line its "?" sat at the tab
content's clip edge and the outer 4 px of its hit area were cut off. The row
keeps the reach (`--help-reach` padding, the Settings/HUD pattern);
`sim-panel.viewer.spec` taps the hit area's outer edge on a full line — red
without the padding.

## 2026-10-06 — The sweep's distance horizon; the tint over a partial result

Operator, live on haus.ngc (XYZAC sim, TCP, A 61.3°): "the first collision
is detected; jumping to the next, the A axis is already inside the column —
not detected, no highlight". Reproduced offline with the live payload, WCS,
tool and joints (the entry move's length matched the browser's to 1e-15).
Along the entry move the sweep reported the yoke 230 mm of travel late and
the Y saddle, the A bearing pedestals and the drive covers not at all.

Cause: `pairDistance` asks three-mesh-bvh's `closestPointToGeometry` with
`maxThreshold = HORIZON` (20 mm) and took any non-null answer as the
clearance. The library visits only the bounds nearer than the threshold
and returns the closest of the triangles it visited, which may lie far
beyond the threshold while nearer triangles sat in pruned bounds: 291 mm
returned at a true 82. The certificate `(d − margin)/V` then jumped from
120 mm to 666 mm along a 686 mm move. Now a distance above the horizon is
"beyond the horizon" (the sweep treats it as HORIZON). The guarantee the
sweep claims never held for this query shape; the component-box lower
bound (2026-09-13) made it reachable on the real models, a box overlap with
a far mesh. `collisionHorizon.test.ts`: the operator's entry move over the
shipped XYZAC model, every part's first contact (measured apart from the
sweep: 0.5 mm steps with an unbounded query, bisected) to 0.01 mm — red
without the fix (the yoke at 506 mm instead of 275).

The same reproduction showed no part ever wholly inside the column (a
closed mesh, three-ray parity at 5089 poses): the "swallowed body reads as
clear" class (Codex R84) did not occur here; the alternating contacts of
the A bearings, drive covers and C parts are real.

The tint over a PARTIAL result (while the sweep runs): an unrefined record
knows its first and last contact sample on the line only, so it no longer
suppresses its pair's span — only a refined record (intervals) or a near
miss proves a gap there.

## 2026-10-07 — A touch inside the margin is a contact, not a near miss

Found by the soundness hunt agreed with the operator after the horizon bug.
Inside the 2 mm margin the sweep re-probed a pair every EXPLORE (5 units of
path, 5° on a rotary move) with no certificate, because a record for the
line already existed. A touch between two such samples was never sampled:
the record stayed a near miss ("near miss, 1.5 mm apart", the tint dark —
"a near miss proves the pair stayed clear at its samples"). Reproduced with
a slide passing a wall at 1.5 mm into a 1 mm bump: contact over 2 mm of
travel, reported as a near miss at 1.5 / 1.2 / 0.9 / 0.5 mm depending on
where the samples fell. On a rotary move with a long lever, 5° can pass one
part through another.

Now a pair inside the margin that is not touching advances by d / V — its
distance to a touch over the same conservative speed bound — with the
MIN_ADV floor, so the guarantee is the margin's: no touch wider than 0.25
units of path is missed. A touching pair keeps the EXPLORE cadence (a gap
in its contact only over-reports; its interval is refined). The clearance
of a pair still flagged in contact but not touching (inside the margin, or
back out to 2 × margin) used to be carried into the next chunk as an
absolute position computed with the last chunk's V; it is now re-expressed
in each chunk's V like every carried certificate (a still segment followed
by a fast one on the same line overshot by 5 units). Tests: "a touch inside
the margin" in `collision.test.ts`, each red with its own mutation.

## 2026-10-07 — three-mesh-bvh's box distance overstated; corrected locally

The estimator test (`collisionBounds.test.ts`) held the library's bounded
closest-point query to a brute force over every triangle pair and found it
answering "nothing below 121 mm" for the TWP gantry's saddle plates and side
walls, 120.000 mm apart — the unbounded query, the library's own triangle
distance and the brute force agreed on 120. Cause: `OrientedBox.distanceToBox`,
which the query prunes every bound by, builds the axis-aligned box's edges
with `start[f3] = i2 ? min[f3] : max[f2]` (and the same for `end`) — `max[f2]`
where `max[f3]` belongs — so its edge-to-edge distances run against wrong
edges and the box distance can come out too large; the bound holding the
closest triangles is then pruned. Still so in 0.9.15 (2026-09-09), the
latest. For the sweep it is the horizon bug's class: pairDistance reads the
pruned answer as "beyond" and the certificate jumps.

`viewer/bvhBoxDistance.ts` puts a corrected `distanceToBox` on the library's
`OrientedBox` prototype when collision.ts loads: the library's algorithm
(0 when its separating-axis test cannot separate — it tests 6 of the 15 axes,
which can only say "intersecting" for boxes that are apart, a smaller
distance, never a larger one; else corners against the other box and the
12 × 12 edge pairs) with the right edges and Ericson's segment distance.
`bvhBoxDistance.test.ts` holds it exact against a reference (15-axis
separation, else the closest pair of the boxes' surface triangles) over 600
random boxes — red without the edge pairs — and requires the library's
original to still overstate somewhere: when an update fixes it, that test
fails and the correction can go. Not reported upstream yet (the operator's
call).

The same hunt restructured the estimator test (the unbounded query took
278 s for one pair on the 1.1 M-triangle 3-axis table): the sphere and the
component boxes are checked per body (every vertex in the sphere, every
triangle in one of its boxes — they then hold at every pose), the queries at
the sweep's own scale (≤ HORIZON), small pairs against the brute force. Red
with the horizon fix reverted, with the correction not installed and with
the box bound 1 too large.

## 2026-10-07 — Only the cutter cuts

The sweep-vs-oracle hunt (`collisionOracle.test.ts`) found two crashes the
sweep never reported, both from one rule: a pair was "cutting" — feed contact
is machining, never reported; contact present at the program's start is
"engaged", benign — when ONE body was on the tool side and the other a
stock body. The tool side is the tool group's chain up to the root, and
that chain holds the machine's shared ancestors too: on the TWP gantry the
Z ram rested in the work piece from the first pose over 1 m of path,
unreported; on the XYZAC model the rear column (group `frame`) ran into the
fixture blank on a rapid — reported as a gouge — and stayed in it on the
following feed line with no record at all.

Now only the cutter — the tool body (`CollisionBody.tool`, the worker's
parametric cylinder) × a stock body — is a cutting pair. Every other body
against the stock is a machine part touching the work: a crash, on feed and
rapid alike. Consequence on real programs: a spindle nose, a head or a ram
that dips into the stock on a feed is now a finding; the cutter cylinder
still includes the shank (flute and shank are not split in the sweep), so a
shank in the stock still counts as cutting. `side` keeps one use, the order
of the two bodies in a record. Test: "only the cutter cuts" in
`collision.test.ts` (red with the old rule); the cutting test's cutter now
carries `tool: true`.

## 2026-10-07 — A second contact inside a stride; facets without area (Codex R86)

VP-I45 (P1). After a sample that found a pair touching, the sweep re-probed
it only every EXPLORE (5 units of path), and inside that stride the contact
could end, the pair separate and touch again: Codex's second bump on the
wall-and-slide model (contact 102.75…104, 1.25 wide, 0.5 clear at 102) had
no interval at any of five sample phases, and the refinement of the first
contact never looks past its own exit. Now, when a pair whose last query
touched is found not touching, the stretch since that touch is re-sampled at
MIN_ADV before the sample's state changes (the stretch belongs to the
contact) — every touch there recorded on its own line, the cutting rule
applied as in the main loop — and the pose is restored for the pairs after
it. A pair still touching at its next sample keeps the stretch as contact:
the two contacts may merge into one interval, an unchecked gap never reads
as clear. At most EXPLORE / MIN_ADV (20) extra poses per contact exit. Test:
"a second touch inside a touching pair's stride" (collision.test.ts, the
five phases, red without the re-sampling). The oracle now bisects a missed
run's ends and holds it to MIN_ADV itself (it allowed 0.75 — Codex: its 0.5
grid cannot back the 0.25 promise alone); a hunt samples at 0.25.

VP-I46 (P2). three-mesh-bvh's ExtendedTriangle detects a degenerate
triangle only by coincident vertices; three DISTINCT collinear ones get a
zero normal, a useless separating axis and plane, and the distance from
(0,0,0) (4,0,0) (2,0,0) to a triangle 1.5 mm away came out 0 — through
buildCollisionModel → pairDistance too. `withoutArealessFacets` drops every
facet whose doubled area is at most 1e-10 of its longest edge squared (and
any with a coordinate that is not finite) when the model is built: such a
facet is a line on its neighbours' edges and carries no surface. A body
left with none is left out (`model.unusable`) and named in every sweep's
`uncertified`, the worker's no-pair result included. The three shipped
models lose no facet (1 477 314 checked). Tests: the filter's cases, a body
whose collinear facet no longer reads as contact (10.5, the real facet's
distance), and a body of only such facets left out and named — both red
without the filter.

## 2026-10-07 — The re-sampling follows the contact state; damaged facets are said (Codex R87)

VP-I45 rest (P1). The re-sampling after a touch recorded only touches: a
separation past 2 × margin it measured did not end the old contact, so the
next touch kept the old contact's origin — a cutter's rapid re-contact after
its feed contact and a 10.6 mm separation (Codex: a 1000 mm radius, the
second block at 12.1…13.9°) was taken for the benign retract and never
reported. The main loop's contact-state step is now one function,
`noteQuery` (the onset with the re-entry promotion, the record under the
cutting rule, the verified separation), and the re-sampling runs every
sample through it in time order, queried to HORIZON so a separation can be
seen; the certificates stay the main loop's. Tests: Codex's rotary case at
the default margin and a translated one at 0.2 — both red with the old
re-sampling.

VP-I46 rest (P2). A facet with a coordinate that is not a number was dropped
like a facet without area, but nothing says it was only a line: such a body
is now checked on what is left and named "partly checked" in `uncertified`
(`model.damaged`, `geometryNote` — red without the note). And with no moving
pair left, the Simulation tab returned "No moving pairs" before it read the
note — no marker, no "not certified" in the name, help beginning "nothing to
check": it now reads "Not checked" with the marker and says no part that
could be checked moves (sim-panel spec, Chromium and Firefox, red with the
old early return; `__viewerDiag.setCollisionNote`).

## 2026-10-07 — A cutter's stretch into a rapid is re-sampled even when it touches again (Codex R88)

VP-I45 rest (P1). The re-sampling after a touch ran only when the next main
sample found the pair clear. When that sample already lay in a SECOND
contact, the stretch before it — a separation past 2 × margin and a rapid
re-entry — was never looked at, and for a cutting pair the re-entry
inherited the feed contact's benign origin: Codex moved the R87 rotary
case's second block from 13° to 14.5° and 15° and the gouge was gone. For a
non-cutting pair the merged contact only over-reports (accepted in R87); for
a cutter in a FEED-begun contact it suppresses a report. Such a pair's
stretch is now re-sampled whenever it reaches a rapid segment
(`rapidBetween`), whatever the next sample finds; a feed-only stretch needs
no look (a re-entry on a feed is machining). Cost: at most EXPLORE / MIN_ADV
poses per stride, only while a cutter in stock moves on a rapid — a retract
out of the material. Test: the rotary case at 13°, 14.5°, 15° and 15.5° —
red at 14.5° with the old condition.

## 2026-10-07 — Live snapshots of a sweep are paced by their cost

The browser's collision sweep posts its findings so far while it runs
(`SnapshotHandle.peek`, every PEEK_MS = 500 ms when the record count
changed). A snapshot copies and orders EVERY record so far, and a program
in permanent contact has a record per line and pair: haus.ngc on the XYZAC
sim (A 61°, about ten pairs in contact throughout) reached 500 000 records
by a fifth of the program and 0.5 s per snapshot, growing. Measured from the
snapshot's START, the 500 ms had passed again when it ended — a snapshot
after every 40 ms slice: the browser sweep stood at 42 % after an hour,
where the same sweep in node, without snapshots, takes 22 minutes. The
operator had asked why the check took so long.

Now the next snapshot waits PEEK_DUTY (9) times as long as the last one took
(and at least PEEK_MS): snapshots take at most a tenth of the sweep. Measured
in the browser (headless Chromium, the live haus payload, one worker): done
in 960 s with 85 collisions — the same 85 the pooled run found. On a large
program the live findings come every few seconds instead of every half
second; the result at the end is unchanged.

## 2026-10-07 — The collision sweep runs on several cores, split by pair

Operator: "konnte schon etwas parallelisiert werden? dass mehrere Kerne
daran arbeiten?" — then "du entscheidest": the parallel sweep comes before
the inside check.

The unit of work is the PAIR. Every pair carries its own clearance
certificates, contact state, cutting origin, re-sampling and records, so
shards over disjoint pairs need no stitching: their results merge by
concatenation and the one global cap. Splitting the TRACK would carry
contact state, the cutting onset and the re-sampling after a touch across
every cut — exactly where the horizon bug and VP-I45 lived. What a shard
changes is where a pair is sampled (the sweep steps to the nearest expiry
among the pairs it checks); the guarantee is per pair, and the comparison
holds the merged result to the single sweep under that relation, with the
truth deciding every record or touch only one run has.

The worker the page creates coordinates; its shards are instances of the
same script (`new Worker(self.location.href, {type: "module"})` — the built
worker is a classic IIFE, which loads as a module too; in dev it is a
module). Each shard assigns its own pairs after the baseline from the same
deterministic cost, so the coordinator never builds the model. Cost: inside
the margin at the first pose = 10 + the two meshes' triangles, else 1 — the
permanent contacts are what a long sweep spends its time on, and a query
walks the meshes (on haus.ngc the C faceplate's 5576 triangles: 252 s; the
Y saddle's 44: 78 s). With all such pairs alike the slowest of 3 shards had
514 s of work; by triangles 395 s.

Measured on haus.ngc (the live payload, per-pair `profile`): 96 % of the
time is distance queries; the costliest pair (rear column / C faceplate)
holds 24.5 % — the ceiling of any pair split: ×3.9 with 4 shards, ×4.1
from 6 on. Going further needs that pair's own cost down (an early exit on
a touch made touching queries ×1.3 faster in an interleaved measurement,
identical answers — a later step) or a track split for it alone.

K = min(cores − 1, 8, 4 M triangles / model triangles): every shard holds
the whole BVH model, and the shipped 3-axis table alone is 1.1 M triangles.
One shard, no Worker in the worker's scope, or a sub-worker that fails to
load: the single-core path, unchanged.

Measured in the browser (headless Chromium, the live haus payload, the
4-core VM, snapshots paced, touching queries stopping at the first touch):
one worker 1036 s wall (852 s active), 3 shards 482 s (395 s) — ×2.15, the
same 85 onsets. Onsets lie one line apart — 6 of 85 with equal costs, 8
with the triangle weights (Codex R90 counted them; I had reported six for
both), every one a line LATER in the pool (44857 / 44858): haus.ngc's lines
are about 0.08 mm, shorter than MIN_ADV; the onset's line is the
discovering sample's, and a shard with fewer pairs steps further before it
samples a pair. The refinement walks back no further than the discovering
line's start (lineStartDist — through-contact across lines must not
collapse onto the first line), so the shown start lies up to one such line
late, under MIN_ADV; I had written that the position was the same. Deriving
an onset's line from its refined start is a later step.

## 2026-10-07 — The pool's coordinator keeps the owner's state (Codex R90)

Codex R90 found four P2 defects in the coordinator, none in the split or the
merge of finished results:

- VP-I47: a partial was built from the shards' partials alone — a finished
  shard's findings showed only once the slowest shard ended, and a shard
  not heard from yet was left out of the coverage. A partial now merges
  every shard's LATEST word (its result once it has one), counts an unheard
  shard as swept 0 and names the whole pool (`shards`); a shard's result
  goes out at once, shard partials at most every PEEK_MS (K shards would
  otherwise post K times as often). After a continue a parked shard's
  snapshot stays its word until it says more.
- VP-I48: a failing sub-worker took the entry move's side run on shard 0
  with it — no answer, and the owner refused a new side run for the same
  track. It runs again on this core (or is acknowledged when cancelled).
- VP-I49: the fall back to this core restarted the sweep without the
  owner's state: a hidden-tab pause or a park computed anyway, a cancel ran
  again. The coordinator keeps pause, stop, park and cancel; a running
  sweep restarts with its pauses, a cancelled one is acknowledged, a parked
  one computes nothing (the shards' generators are gone: a continue starts
  it again from the beginning here, the owner keeps the shards' sweep as the
  parked result meanwhile; an unanswered stop gets it as the answer).
- VP-I50: "no side run on a shard" was −1, the owner's first side id; a
  cancel of a local side run −1 went to an absent shard. It is `null`.

Found beside them: a sub-worker's unhandled error went on to the page's
`onerror`, which drops the whole sweep (`_colFail`) — measured in Chromium
and Firefox with a nested worker that throws, both pass it on unless the
parent's handler calls `preventDefault`, which the coordinator now does.
And a run on this core pushed the tool body into the request's own `bodies`
array, which the coordinator keeps for its shards: a pool after a local run
of the same model got two tool bodies. The run copies the array.

K is now the cores but TWO (Codex's recommendation for the page and the
browser's processes; a busy worker once held the Mac's GPU frames behind):
four cores make two shards, the ceiling of ×4.1 is reached at six. The
sample backstop is per shard (coarser past 4 M samples, a stop past 16 M —
I had written 4 M for the stop).

Tests: `collisionWorker.test.ts` drives the coordinator through fake
sub-workers (Codex's probe extended): every case of the four findings, the
fall back from each owner state, the pacing, the kept bodies; each of 12
compiling mutations turns its case red.

Codex R91 closed VP-I48 and VP-I50 and found a rest of each of the other
two: a shard that ended at its sample backstop counted as 1 in the pool's
progress (80 % shown where 20 % was swept) — it now counts with its own
coverage; and a stop still unanswered when a sub-worker failed before any
shard had a word started a run here that waited under a hidden pause, the
stop open — it is now answered at once as an error ("stopped, not
resumable"): nothing computes, the owner shows the check as not run, the next
request sweeps afresh. Codex had named a parked, honestly unchecked state as
the other way; it needs a pair count the coordinator does not have (a result
of 0 pairs reads "No moving pairs"), so the error it called equally clear.

## 2026-10-08 — The move after a G43 is a real move; an M6 only where the controller moves

Operator, live look at haus.ngc on the XYZAC sim: the limit row of L18
(`G43 Z15. H13`) stood in the Sim tab's list after L19's collision, and the
L18 move did not show. The payload: L18 took 0 s — L17's end and L19's start
at one instant, the rows tied, a float rounding put the collision first. The
cause was older than the list: the preview canon kept axis' convention and
set `first_move` at every G43 / G49 and M6, so the move after it was a
zero-length unknown-start endpoint (`rapid_ustart`), which the client folds
into `brk` — and the collision sweep treats every `brk` as a stationary
relabel. Every approach after a tool change or a G43 was checked at its end
only, never along its path: exactly the class of move the check exists for.

A G43 moves nothing. The canon already re-expressed its position in the new
offset's frame (glcanon does the same); it no longer marks the next move
unknown, notes the event (`offset_events`), and `insert_flip_relabels`
inserts a relabel vertex at every such event — the epoch-flip shape: the
pose where the machine stands, in the new frame (`brk`, zero motion), then
the real move from it, timed, limit-checked and swept. Per EVENT, not per
changed value: a value test inserted a vertex at a start of 10.005 and none
at 10, the VP-I20 verify then called two parses of heavy_test's shape
different at every measuring scatter (`test_start_tlo_worker` caught it).
Before, a FEED or an ARC after a G43 ran from the previous point in the old
frame — a phantom of the offset's size along the whole feed; the relabel
ends that too (Codex R91's note on R92).

An M6 moves the machine unseen only where task's CHANGE_TOOL does it —
[EMCIO] TOOL_CHANGE_POSITION; there the next start stays unknown. The
interpreter's own quill-up and G30 moves (TOOL_CHANGE_QUILL_UP,
TOOL_CHANGE_AT_G30) are canon traverses before CHANGE_TOOL and are recorded;
they arrive as line −1, and a −1 in the wire's uint32 line arrays ended every
such parse in an OverflowError — the canon now keeps the block's line. The
shipped sims have neither setting, so their M6 moves nothing. What stays
unknown is said: the sweep's `uncertified` names every unknown start after
the program's own, with its lines — the page used to leave `ustart` out of
the track it hands the worker (a browser test pins it). A preview-skipped
M600's own motion is plan step 3.

The preview goldens change for every program with a G43 — a live gate;
regenerated at the next suite stop.

Codex R92 found the M6 rule a move short (VP-I51): only a traverse turned
`first_move` into an unknown start; a feed, a probe, a tap or an arc cleared
it and ran from the old position — 16.4 s of invented feed after the change,
an arc of 32 points at the old Z, the result "certified". And one move is
not where it ends: the preview interpreter resyncs from its own last
endpoint (gcodemodule answers GET_EXTERNAL_POSITION_* in C, not through the
canon — read from the module's symbol table), so after a tool change at a
position it cannot see, every left-out axis, an arc's centre and a G91 move
are its guess. The canon now keeps the axes the tool change position names
stale until an absolute move commands them, and records every motion meanwhile
as a zero-length unknown-start endpoint; G91 re-establishes nothing — also
inside a G91 block of several motions (a drilling cycle), and a block that
switched to G91 is undone at the next line. The note says "not checked until
the position is known again" — "checked at the end only" was wrong too: the
end itself may carry a stale axis. Emulating the move to the tool change
position is no fix while the preview interpreter keeps its own position: the
moves after it would still be computed from the old one. Codex's payload →
track → sweep probe is now a repository test on payloads the native worker
writes; the browser test reads its diagnostic through optional calls (VP-I52:
a cold model threw before the diagnostic existed).

Codex R93 found the re-establishment decided at the wrong moment and in the
wrong frame. The distance mode `next_line` hands over is the state BEFORE
its block, so a block that switched to G91 itself (`G91 G81 …`, `G91 G28 …`)
re-established its axes at its first motion and recorded its feed and
retract as known paths (3.5 s invented, a hit at Z39 from the stale
position) — and a `G90 G0 X10 Y5 Z15` after a G91 move left the next move
unknown. And comparing translated points read a rotated `X10 Z15` (G10 L2
R45) as a move of machine Y: Y, never commanded, came back. Now a block
notes the stale axes whose PROGRAM coordinate its motions moved
(rotate_and_translate inverted with the offsets in effect) and the next line
re-establishes them if the block ran absolute — never inside a block.

Codex R94 found "moved in the block" no proof of a known end, and a known
coordinate not kept through a turn of the frame. A G98 drilling cycle moves
Z to R and the bottom and retracts to the height before it — the stale one:
Z came back and the next move was swept from Z40 where the machine stands
at Z30 (a false hit on L6). Now the next line compares where the block ENDED
with where it BEGAN, in program coordinates. That alone holds only while the
believed height lies above R: below it the preview retracts to R while the
machine retracts to max(its real height, R) — so a canned cycle under G98
never re-establishes its plane's normal axis (read from the state the next
line hands over: the motion mode, the retract mode, the plane; slot 0 of
that tuple is the line number, which the R93 rule read as a code — line 910
was a G91). The end rule's own guard is G76: it ends with X on its drive
line, the stale start, while Z ends at its depth. And a change of the XY
rotation while X or Y is stale makes both stale (G10 L2 R and a switch to a
rotated fixture both pass `set_xy_rotation`): after `G0 X10`, R45 and
`Y5 Z15` the new program X held the old unknown Y — the next move ran 12.9
mm instead of 1.2. Found on the way: the payload tests (ours and Codex's
probe) handed the scrub track to the sweep as it is, whose WCS epochs the
page passes as `wcs` — without them every rotated segment was swept
unrotated; the tests now hand it over the page's way, with a hit on the
rotated path as the control. Not followed, named: an offset register written
from a stale position (G92, G10 L20 on a stale axis) is wrong in the
preview, and the positions in its frame read as known — the canon sees the
new offset, never whether it came from an L2 or an L20. (Followed since R95:
the main file's text tells them apart — the entry below.)

## 2026-10-08 — The run stops at the first soft limit at the latest

The operator's extreme test (haus.ngc on the XYZAC sim, Y −477 against a
−200 window, over 200 000 limit records) lists collisions in poses no
machine reaches, and the operator agreed to mark them, the check running on.
Where the machine stops was read from LinuxCNC 2.9's `command.c`, not
assumed: the motion module checks a move's END when the move is QUEUED
(`EMCMOT_SET_LINE` / `SET_CIRCLE`: `inRange` → "move on line N would exceed
joint J's limit", `tpAbort` of what is running). With readahead the machine
therefore halts BEFORE the violating move — where, no preview knows — so the
claim is "at the latest": the first limit row of the Sim tab says "the run
stops here at the latest", every row that starts after it says "after the
limit stop at L…". One rule for every kind (a limit row or a tool change past
the stop is as unreached as a collision); strictly after: a row AT the
violating move's start — a contact in the pose the move before reached, a
tool change before it — is not claimed unreached. The rows stay listed and the sweep
runs on. Narrow, "Rapid" / "Feed" now stands before the note, so a long note
never cuts the move off the line. The summary count and the timeline marks
are unchanged — a presentation the operator decides from renders.

## 2026-10-08 — An offset set from an unknown position stays unknown (Codex R95 VP-I53)

After a tool change at a position the preview cannot see, an offset computed
FROM the position — `G92`, `G10 L20` (and L10 / L11 into the tool table),
a stored `G28.1` / `G30.1` — is the preview's guess for good: Codex's G92
case computed Z30 from the guessed Z40 where the machine has Z20, and the
following absolute `G0 X10 Y5 Z15` made the next move "known" — swept 10 mm
too high, a false hit on L6; an L20 on the inactive G55 carried the same
error into the switch three lines later. Those axes now stay stale to the
program's end. The first attempt read the state's non-modal slot (G10 = 100,
G92 = 920) at the next `next_line`; measured natively, a following `G90`
(no canon call) overwrites it before any `next_line` sees it, and a `G28.1`
gets no `next_line` of its own. No canon call tells an L20 from an explicit
L2 either. So the main file's TEXT decides (`position_write_lines`): it sees
the call-less writes, their lines and the L word — Codex's explicit
`G10 L2 P1 Z30` control keeps its known move and its real finding. Where the
text cannot speak (o-words or M98 in the main file: lines out of text order;
a write inside a sub file), the callbacks of the active registers catch
G92 and the active fixture conservatively, named by a main-file line only
when the text lists a write there; the payload says what stays untracked
(an inactive fixture's write, a store inside a sub or loop), and the note
says it. A cause line is named once a move runs after it (M2 resets the
offsets through the same callbacks). Per-axis precision past the first such
write was dropped: one stale axis makes every move unknown already.

## 2026-10-08 — Spellings, branches and arcs (Codex R96 VP-I53 rest, VP-I54, VP-I55)

The text scan matched spellings, not values: `G92.0`, `G10.0`, `G28.10` and
`G[90+2]` passed it, and with ordered text the missing record was then taken
as leave to ignore the callback — exactly the R95 error back. The G / L / P
words are now read as numbers (×10, LinuxCNC's own reading), a G word the
text cannot settle counts as a write, and behind the scan the active
registers' callbacks count any CHANGE on a line the text does not list —
"not found" proves nothing; a re-selection changes nothing. With o-words the
scan of the lines between two observed line numbers claimed a G92 inside an
`if [0]` had run; out of text order the canon now trusts only what the
callbacks report, and the payload says the rest (an inactive fixture's write
inside a branch or a loop) is not tracked. And an arc whose ends lie inside
the window is not refused at queue time — it runs until the commanded joint
crosses the limit (control.c): the Sim tab's boundary is now the first track
point a move ends beyond the window at (the gateway's per-vertex flag), not
the violating line's start; a refused straight move's rows before that point
go unmarked, the claim stays on the safe side. The inside-check plan was
revised in the same round (Fassung 2: three-valued decision, one
non-degenerate ray, an exact local-box point filter, the winding number as
the independent check).

## 2026-10-08 — One reading of an o-word for both questions (Codex R99)

The R98 reader classified o-words conservatively, but an earlier filter
decided first whether the file had any — and it knew only an O before a
digit, `<`, `#` or `[`. `o+100 call` and `oABS[-100] call` (both valid: the
interpreter reads the value with read_integer_value) left the file
`ordered`: the sub file's G92 met the main file's explicit line 2 again, and
an `o+100 if [0]` branch had its skipped G92 scanned as run. Now ONE function
reads a line the interpreter's way (`_flow_of_block`: comments out,
whitespace out, the o-word the statement at the block's start after `/` and
an N word) and answers both questions; a name that is no literal or a word
LinuxCNC does not know is `foreign`, never "no o-word". VP-I56 closed in the
same round.

## 2026-10-08 — A call is a call however it is spelled; a foreign write names no main-file line (Codex R98)

The text mode read `SUB` / `CALL` in the text with its whitespace, so
`o<touch> c a l l` — a call LinuxCNC runs (whitespace counts nowhere outside
a comment) — found no call, and the file was `inline`: the sub file's G92 on
ITS line 2 met the main file's explicit `G10 L2` on line 2 and was dropped,
the move after it counted as known and Codex's box on the preview's Z15 path
read as a hit the machine (at Z5) never makes. The o-words are now read
without whitespace, and anything the reader does not understand — a computed
name (`o[#1]`), a word LinuxCNC does not know — is `foreign`: an empty set of
calls it could read is no proof of none. And in `foreign` mode a
callback's number was named as a main-file line whenever the main file
listed a write under that number; that proves no shared origin, so a
foreign write is named 0 ("an offset set from that position"), as an
unlisted one always was (VP-I56). VP-I55 closed in the same round.

## 2026-10-08 — The controller's report is the evidence; a crossing is no stop (Codex R97)

Two rests of the offset rule. A sign is part of a LinuxCNC number
(`G10 L+20`, `G+28.1`) and the word reader now takes it; an L or P word it
cannot read is no proof of none. And the callbacks judged a write by its
value — a `G92 Z40` inside a branch that runs, at the believed Z40, computes
the old offset again and was ignored, while the machine's offset became −10.
Measured natively: re-selecting the active fixture makes no call at all, a
fixture switch re-applies G92 through the same callback, every G92 calls it
whatever its value. So the reported EVENT is the evidence now; only an
explicit line of this file's text, or a listed line in text order (its own
scan), stays out, and the switch's re-apply is the switch's. The text's
mode splits in three: ordered (the range scan), inline (o-words with every
called sub in the file: the numbers are the file's, so a line that had its
own `next_line` ran — an inactive fixture's L20 in a branch is tracked),
foreign (a call into another file, M98: callbacks only); stored positions
in branches and writes in called files stay untracked, and the note says so.

The limit mark: the first point beyond the window is a crossing, not a
proven stop — the controller decelerates after the abort (tp.c), at least
1.25 mm in Codex's 5 mm/s case — so the Sim tab now says "first predicted
limit crossing — where the run stops is not determined" and "after the first
limit crossing at L…"; the boundary itself is unchanged. The inside-check
plan (Fassung 2) was accepted in the same round.

## 2026-10-08 — A body wholly inside another is a contact (inside check, step 2)

The sweep measured surface distances, so a body wholly inside another read
as clear — the operator saw it live (haus.ngc on XYZAC far outside the
travel: the Y guide's end caps in the column foot, untinted). Plan
`docs/reviews/collision-inside.plan.md` (Fassung 2 accepted by Codex R97,
Fassung 3 below). `insideCheck.ts` answers three-valued — inside, outside,
undecidable — by one non-degenerate ray of six fixed directions per
component vertex, after the exact local-box exclusion; the winding number
is the independent check in the tests and the oracle.

Between two surface contacts the answer cannot change, so the sweep asks
only where it is not known: the baseline (first pose; the rest pose for a
candidate — touching or inside there too is a static neighbour), the first
query after a break or a tool change, every separation decision (the next
query of a touching pair, beyond the horizon too, and every re-sampled
point after a touch), and a pair whose last answer was undecidable. Inside
counts as a touch; the refinement's predicate is touching or inside or
undecidable. Undecidable gives no record, no separation, no clearance
certificate and no static exclusion, and its stretch stays named.

Fassung 3 (a deviation found while wiring it): a container whose surface is
not closed has no inside at any pose, so asking again never decides it —
it would only hold every pair with the 3-axis model's frame at the contact
cadence for good. It is named once per model ("surface not closed — a part
wholly inside it is not found") and its pairs keep the surface's guarantee;
only ray-degenerate undecidability gets the plan's treatment. The result's
statements (`notes`) are united by the shard and the entry merges — shard
0's note alone dropped the other shards' pairs, and the entry move's note
hid the program's.

The oracle now counts a pose wholly inside (by the winding number) as a
touch and sweeps a short track from a recorded inside pose per case; the
gate's random XYZAC track already ran through the operator's end-cap pose.
Cost: the oracle file 51 → 83 s (its winding numbers on the inside tracks);
the sweep's own cost is step 5.

## 2026-10-08 — The bulge is no speed; a crossing under the sampling floor is asked about (Codex R101)

VP-I57: under a world kins the sweep priced a linear joint's motion over a
chunk as |Δj| + bulge, but the bulge is the chord DEVIATION (M/8 of a bound
M on j''), not a speed: x = 1000·cos C over C ±11.25° has equal ends, a
19.3 bulge and a speed of 76.6 per chunk. Clearance and inside certificates
both spend a speed, so both were too long — Codex's analytic case had the
inside answer run to 10° (truth 3.68) and the return into the box never
seen. A function on [0, 1] with |f''| ≤ M moves at most |Δf| + M/2, so the
sweep spends `jointSpeedBound(|Δj|, bulge)` = |Δj| + 4·bulge; the contract
in kins.ts says what the bulge is, and kinsBulge.test.ts certifies the speed
per family against dense difference quotients.

Fixing it found a second hole, on identity kins too: the sampling floor
(MIN_ADV) steps past a touch narrower than itself — allowed by the
guarantee — but through such a touch a part can go wholly inside, and a
pair taken for clear was never asked again: the whole inside stretch went
unseen. The sweep now carries each pair's surface distance like a clearance
and asks the inside answer whenever it may have been used up since the last
query. VP-I58: an undecidable answer the refinement meets is named (per pair
and line), apart from the forward sweep's state. Codex accepted Fassung 3
(open meshes named once per model) in the same round.


## 2026-10-08 — M600 in the preview: the table length predicts the trip, or nothing is claimed (plan Fassung 3, Codex R102–R104)

The bundled tool_touch_off.ngc was skipped whole in the preview: no tool
change, no positioning moves, the old tool on. It now runs there; its
positioning is the same code in both, and the preview-only blocks guard what
a preview cannot reproduce. The preview's G38 runs its whole travel and
never trips, so the routine moves to where the tool's TABLE length would
trip the setter — only where the machine's probe would trip there too — and
sets the probe results there; its own formula then applies the table length.
That is an assumption, said as one ("from the table (assumed)"), never a
measurement. Where the condition fails, the preview stops at the probe's
start and from there claims nothing to the program's end: the machine's
probe may trip anywhere on its travel, and the offset it applies is what it
measures. The machine path is pinned to the routine before the change as a
control structure, so a task run executes what it did.

What the routine reads are the interpreter's values. A value in the
parameter file is not one the interpreter took over (the gateway writes the
file before the MDI that sets them, and the interpreter writes the file only
at its synchs — save_parameters rewrites every line from its own values).
The gateway therefore books each value with where it is known from, per
chunk of the MDI that set it, and reads back confirmed (the G30 contract)
when a program that runs the routine is loaded and the book is not
confirmed. "Not set up" became "never stored": a parameter file without any
of the routine's keys — a measurement with values the machine may not hold
would end the parse with an error, so the routine returns at once instead.

Implementation finds: the preview reads tools through the canon (STAT's
tool table) but the interpreter needs a tool data mmap not to crash
offline (libtooldata wants 1001 comment pointers); a return skipped the
routine's sub-span end marker and the program after an early return was
taken for the call; the routine's M6 carried the sub file's line onto the
timeline; a program tool without a table length was swept as a 60 mm stub.

## 2026-10-09 — What a text may write or call is read the interpreter's way, by one reader (Codex R105, VP-I59 to VP-I63)

R105 found the M600 preview's scanners asking regexes that assumed spaces
between words and a literal number: `##1=4`, `#3 0 0 9=4`, `#+3009=4`,
`#3009.0=4` were "writes nothing" and kept a confirmed toolsetter basis that
the interpreter no longer held (VP-I59); `T2M600`, `M+600`, `M[600]` and an
M600 in a called file left a foreign remap predicted (VP-I61); and the
caller-site scan, the same class, missed `T2M600` and with one other M600
line put BOTH calls on that line. One reader now serves all of them
(`gateway_util.nc_block_norm`, interp_read.cc read_items: comments out,
whitespace nowhere, a value a number with a sign, `[…]`, a parameter or a
function, a setting `#target=value`), and every value the text does not
settle, or a line it cannot read, counts as a possible yes. Which spellings
LinuxCNC takes is measured natively, never recalled
(`scripts/test_fixtures/nc_spellings.json`: it takes all of the above and
`#3009.00001`, `#ABS[-3009]`, `-#1`; it refuses `#3009=#3009+1` and
`#-3009`). A foreign M600 is unknown from the program's start whenever the
program calls another file, which may run it. The shipped remap bodies, and
every file they call, write no basis key — pinned; a foreign remap's body
stays a named limit, like another writer of the interpreter.

The basis is booked in `_cmd_blocking` before the command can go out — every
MDI line and AUTO run / step / resume passes it — so neither a cancel after
the write nor a start path that forgot it (the direct run from a line)
leaves a stale confirmation (VP-I60). A command that never went out costs
only a confirmation.

A first drawn point after an unpredicted measurement gets no entry move: the
run's position, tool and offset there are not known (VP-I62). A measurement's
note belongs to its CALL: the events carry the verified call line, a row
shows the note of its own line and tool only, and the rest — no verified
line, or a line whose runs differ — is named in general (Program Stats'
"Tool Lengths", a count in the Sim summary). A program with several M600
lines therefore shows its lengths in Program Stats, not on the rows, until
the call lines can be verified (VP-I63; the positional rule that would do it
is proposed in R106, not built).

## 2026-10-09 — A remapped code's body is read; a text prefilter accepts every spelling that reads as its code (Codex R106)

R106 closed VP-I60 and VP-I62 and found three rests. A remapped code runs a
body the line does not show: `M200` whose ngc writes #3009 left a confirmed
basis (VP-I59), and an M200 whose body calls a foreign M600 left the program
predicted (VP-I61). The configured remaps are now read (`RemapEnv`): per code,
what its body may write and which remaps it may invoke — every file of its
name on the path, followed through o-calls and remapped words; a python,
prolog or epilog remap, a body that cannot be read, an M98 or an unsettled
target is "any". This replaces the named limit proposed in R106 ("a foreign
remap body is not read"), which Codex refused: the gateway itself sends these
commands in a known configuration. An M whose value the text does not settle
can be any remapped M, but no M98 without a P word — LinuxCNC refuses that,
measured. On the TWP profile the toolsetter routine's own `M#<spindle_stop_m>`
may therefore be a python remap, and an M600 start books every key assumed;
the read-back confirms them again. Accepted, named.

The third rest (VP-I63 / W4): a filter on the digits "600" skipped
`M599.99999`, which the interpreter reads as M600 — and put two calls on one
line again. Measured natively, a literal reads as a code within 1e-4, so the
same was true of the position-write prefilter (`G91.99999` is G92) and of the
G10 scan (`G9.99999`, `L1.99999` is L2, `L+20` was no L at all — a payload
fixture changed with it: `G10 L+20 P1` now marks G54 program-written like
`G10 L20 P1`). Every such prefilter now accepts the code's integer part or the
one below, or a value that is no literal, proven over the near forms by
tests; the decisions behind them read the reader's words. The display
scanners of the same class — the client's M6 text scan, the program-end line,
the line classification — decide marks, not what is known, and stay a named
limit.

## 2026-10-09 — The interpreter's own state names the main-file line a callback comes from (Codex R107)

R107 closed VP-I59 and found two rests and one new defect. All three came
from the same blind spot. The canon learned the line it runs in only through
next_line, which fires when the sequence number CHANGES. Inside a remap body
or a called file the numbers are that file's. A foreign M600's `G53 G0 Z0` on
its line 2, after the main program's line 2, fired nothing and was swept, 10 s
and a collision included (VP-I61). The bundled routine run by another remap's
body (`o<m600> call`) was put on the only M600 line of the text, after M2
(VP-I63).

The signal recorded as missing since W4 exists. gcode.parse runs LinuxCNC's
interpreter in the worker, and its Python face, the module `interpreter`
built into gcode.so, is importable while a parse runs. `interpreter.this`
answers at every canon callback:
- the call and remap levels;
- the remapped codes running;
- each calling frame's file and the byte after the line it called from.

Measured natively (2.9.4) for a remap inside a remap, an external o-call, an
M98 sub, an inline sub, a loop, a G remap, and a `%` file with CRLF and a
UTF-8 comment. The canon now asks it (`main_line`):
- a foreign remap marks everything unknown at the first callback it runs in;
- each sub span takes the line the interpreter ran, per occurrence. Two
  M600 call sites now each get their line, so the sequence-matching rule
  proposed in R106 is no longer needed;
- the tool changes outside marked spans take that line;
- the position-write walk and the callback-caught writes count in
  main-file lines.

The last two were the same defect, unreported. A remap body's high line
numbers ran the walk past a main line before it ran, so its L20 from an
unknown position never counted. A body's G92 on its line 2 was taken for
the main file's explicit line 2.

The text keeps two roles:
- the cross-check: where it claims a unique site that differs from the
  interpreter's line, no line is given, and the disagreement is noted;
- what the run may do where the preview does not, such as a call in a
  body's branch on a run's input. In text order the preview is unknown from
  the first main-file line that may call the foreign remap, including the
  moves of that line's own remap body before its call.

`RemapEnv` now also reads which span markers a body may run, so a remap whose
body runs `o<m600>` makes the one M600 site no claim when the text decides
alone.

Without the module, every rule falls back to the text, and a foreign remap
stops the preview from the program's start. This is said on stderr and in
the trace, never silently. The cost is about 0.4 µs per line, and only where
a tool change position and a position write make the walk read it.

VP-I64: the prefilters of the position-write and G10 scans admitted `+` but
not `-` before a value. LinuxCNC reads a sign before a value that is no
number as unary, recursively: `G-[-10]` and `G--10` are G10, and `G-[-28.1]`
is G28.1. The prefilters now let any run of signs through, and the reader
reads signs exactly. A negative G code is refused natively ("Negative g code
used").

R108 accepted the interpreter's state as the primary source and closed
VP-I61, VP-I63 and VP-I64. It found one more case (VP-I65). The text excused a
callback-caught write when the line it ran in was an explicit write. That
holds for the line's OWN write, never for its remap body's: in
`G10 L2 P1 X0 M200`, M200's G92 from the unknown position was swallowed.
Codex: "a tool mark needs the call line; excusing a write does not". The
canon now asks the interpreter whether the callback comes from the main
file's own text (`_in_main_file`). Only then can the text excuse it, as an
explicit write or one listed for the walk. A body's write is named by the
main line and counts.

R109 found the same rule missing for PYTHON remaps (VP-I65 rest). A Python
remap keeps the main file's name and records no frame of it. Its
`self.execute(…)` passes a line number of its own, or none, which arrives as
line 0. With a number it passed for a main text's own write and was excused
by the main line's text; with 0 it was taken for the initcodes and dropped.
Both lost the body's G92 from the unknown position.

The changes:
- Program phase: a callback counts as the program's once the program has
  begun, whatever its number. The initcodes run before the first program
  line.
- Own text: only a callback at remap level 0 in the main file is the main
  text's own.
- Naming: a Python remap's trigger line comes from its controlling block's
  byte offset (`blocks[1].offset`, measured), never from the number its body
  passed.
- No line named: where the interpreter names no main-file line, there is no
  call line, no tool-change mark, and no text boundary taken as passed.

The walk's guard for that case has no native path. An o-call or an NGC remap
from a Python remap's execute() is refused natively ("call stack underrun").
A side effect, intended: a Python remap's own G43 without a line number now
gives its tool-offset row.

R110 found two more gaps around the program's start.

**VP-I65 rest.** The program counted as begun only at the first callback with
a positive line number. A program whose first command is a Python remap,
whose `execute()` passes no number, therefore stayed in the "initcodes"
phase. In a `%` file the init phase never ended at all. Its M6 marked no
unknown position, its G92 was not counted, and its G43.1 gave no tool-offset
row.

The program now also begins at the first callback the interpreter shows
inside a remap (`remap_level ≥ 1`). The worker's initcodes trigger no remap,
and the file name proves nothing, because the initcodes run with the program
file already open (measured). Every callback passes this check first, so the
program-start basis is still taken before the program's first command. A
Python remap's G92 first gives the same payload as a plain G92 first.

**VP-I66.** A Python remap's `execute("M6")` is numbered 0. The
interpreter's own quill-up and G30 moves at line −1 were kept only behind a
positive line. Behind 0 they put −1 on the wire's uint32 lines, and the
parse ended without a payload. A −1 now never opens a block and never
becomes a line: the moves keep the block's line 0 and are recorded and
timed.

## 2026-10-09 — A tool table changed during a run is checked during it: provisional from the machine's line, then in full (plan „Prüfung im Lauf“ Fassung 4, Codex R112–R115)

The operator asked (2026-10-06) for the rest of the program to be checked
again after a real measurement during the run, from where the machine is.
Until now the mid-run table re-parse muted the path, cleared the findings and
held every check until idle (MR-I03).

**What decides that a result belongs to the run.** A client cannot
reconstruct a run's start from the first frame it sees: an early G92 or
G43.1 may already have run, and a client connecting mid-run saw nothing. So
the gateway takes the run's basis BEFORE it writes the start (`run_basis`),
from a fresh poll, with the published start context copied whole, and says
whether the published preview IS that start (`verified`, a direct comparison
plus every drift edge evaluated now). A pinned parse during the run is built
from that context — a publication made since (R114: an ordinary B of the same
text) would otherwise lend its context to A's label — and carries `for_run`
only when the built context is that one, checked again at the publish. The
client admits a check during the run only for exactly such a payload; every
other case waits for idle, before any sweep.

**No seam.** The run position is a hint, not a bound (R113): a provisional
sweep from it (`CollisionOptions.range`) shows what lies ahead first, and the
full sweep from the program's start replaces it when done — no result is
stitched from two parts. The price is `[h, end]` swept twice. The range
sweep keeps the program's baseline (VP112-04); pairs in contact at its start
are boundary contacts, not collisions — their kind is the full check's (the
cutting cases of R114 are pinned).

**Named, not built.** The boundary contacts and their provisional follow-up
lines are said in the check's "?" with their lines, not as list rows: a
fourth row kind would ripple through the Sim tab's filter, counts and
navigation. The measurement protocol with its targets and the live M600 run
need a running LinuxCNC.


**Codex R116 (implementation review), four findings fixed.** VP-I67: a start
whose fresh poll or whose capture failed kept the LAST run's verified record —
a parse and a sweep could bind to run A during run B. It now takes an
unverified basis of its own (no context, no start; the command still goes out).
VP-I68: while the full check ran behind the provisional result, the band, the
star and the words were the running sweep's ("still checking", no caveat, the
band to the end) — they are the shown result's own now, cut short where it
stopped. VP-I69: the boundary meaning ended in the result: the code panel
marked those lines as collisions, and the "?" named three contacts. The marks
carry `boundary` (`viewer/collisionMarks.ts`, a light module — the code panel
is in the main bundle), a line shows a contact's own record over a
provisional one, and the "?" names every contact with its provisional lines.
Codex agreed that the "?" suffices when it is complete. VP-I70: a worker that
asked for the bodies got a whole-track check of no run, and the run check
stayed "provisional" for good; the retry is the same request now. The browser
guards reach the worker through a tap on `window.Worker` (needBodies on
demand, a held full result, fields over the provisional result).


## 2026-10-09 — A confirmed read synchs the way LinuxCNC takes it in AUTO (first live run of the read-back)

The first live run of the toolsetter read-back (`scripts/toolsetter_readback_check.py`
on the XYZAC sim) failed at its first row: the gateway's confirmed read sends
`task_plan_synch`, and LinuxCNC refuses it with the machine ON in AUTO —
"can't do that (EMC_TASK_PLAN_SYNCH) in auto mode with the interpreter idle"
(emctaskmain.cc, ON / AUTO / IDLE accepts no PLAN_SYNCH), an operator error in
the message center. A loaded program leaves the task exactly there, so the
read-back the M600 preview relies on never confirmed anything, and Probing ›
Toolsetter's G30 Read / Save failed the same way after a program load ("G30 not
confirmed — LinuxCNC did not synch"; the G30 contract was verified in MDI on
2026-09-28). Both reads now synch through `_synch_interp_params`: in ON + AUTO
the switch to AUTO itself — emcTaskSetMode AUTO runs emcTaskAbort and
emcTaskPlanSynch, the mode the operator sees unchanged, the plan closed and
reopened at the next run as after any abort. SET_MODE AUTO is honoured with the
interpreter BUSY and would abort a running program, so it is sent only on a
fresh poll that shows the interpreter idle, and task ignores it during a jog
(which AUTO idle allows), so only with the jog pin read false; otherwise
nothing is sent and the read says it was not confirmed. A MANUAL switch was
the other way out (PLAN_SYNCH is taken in MANUAL), but it changes the mode the
operator sees. The test double now refuses PLAN_SYNCH in ON + AUTO like
LinuxCNC (`test_g30._Task`), 5 mutations red.


## 2026-10-09 — An M6 names its tool by the tool's row; the number is the row's id

Found on the live M600 run (XYZAC sim): the run check's note read "T37 has no
length in the table … T43 has no length …" for a program that loads T1 and T7.
LinuxCNC's interpreter hands the preview canon the tool's ROW in the tool table
(CHANGE_TOOL(slot); `rs274.interpret.StatMixin.change_tool` moves that row to
the spindle pocket), and `gcode_canon.change_tool` booked the row as the tool
number: in `tool_change_events` (the tool-change marks), `tlo_events` (the tool
the sweep wears per segment), `tools_used` (which rows `parse_tlos` ships) and
the M600 events. The two coincide only in a table listing T1, T2 … in order —
every native test table did. The XYZAC sim's table carries the example library
(T1001 …) ahead of T1 since 2026-09-29: from then on every program tool on that
profile was a number the table does not hold — no row, no length, no diameter —
and since the M600 package (2026-10-08) the sweep skipped such a tool's own
pairs (named as uncertified, "*"); before it the client fell back to the live
tool. The number is now the spindle row's id after StatMixin's change.
`native_start_probe` builds the table in any order (`m6_row_not_number`,
`m600_row_not_number`), and the canon unit tests run StatMixin's own
change_tool on a table instead of bypassing it. The preview goldens change
where a golden's table is not in order (regenerated at the next suite stop).

**Codex R118, VP-I71.** The forced AUTO re-entry above is withdrawn. Task honours
SET_MODE AUTO with the interpreter busy and runs emcTaskAbort; the fresh poll that
saw it idle proves nothing about the moment task takes the command — a start written
in between, or one from another GUI, would be aborted and the read then reported
confirmed (Codex reproduced it against the task double). In ON + AUTO nothing is sent
now and the read stays unconfirmed with its reason; G30 says "switch to MDI first",
the toolsetter read-back keeps the basis assumed. The read-back therefore confirms
only outside AUTO (after an MDI line, which books the basis assumed anew and makes it
due again). A switch to MDI before the read would be safe against a running program
(task refuses to leave AUTO with the interpreter busy) but changes the mode the
operator sees — its own contract, offered, not built.

**Codex R118, VP-I72.** A random toolchanger swaps pocket 0 with the selected pocket;
index 0 there keeps the loaded tool. The tool number is the spindle pocket's id after
StatMixin's change in every case, an empty pocket 0.

**Codex R119, VP-I73 rest.** The read-back check compared the names of the HAL files
and the kinematics keys; a local `core_sim_5.hal` that sources a hardware file under
its shipped name, or an extra `HALCMD`, passed. The target check now holds the whole
INI to the shipped template as the installer renders it (`render_ini`; only
config_sync_check's per-install lines may differ — so an extra HALCMD, a Python
remap, another kinematics differ) and every file its HAL runs — HALFILE,
POSTGUI_HALFILE, SHUTDOWN, each file one of them or a HALCMD `source`s, a script a
`loadusr` starts — to the shipped file of that path (a file linked back into the
checkout is the template by construction; the installer writes the TWP helper's
`loadusr` path into the checkout). The helper refuses unknown customizations
instead of classifying a configuration; it runs from the checkout the installation
points to, like the live gate. Tests on a complete installed copy (rendered INI,
hallib copied or linked): Codex's two cases, a changed sourced file under an
unchanged top-level file, a machine HAL in place of a shipped one.

**Codex R120, VP-I73 rest.** `loadusr -Wn sim-toolsetter-feed python3
sim_toolsetter/sim_toolsetter_feed.py`: the scanner took the name after -Wn for the
program, and the script python3 runs was never compared — changed or missing, it
passed. `loadusr` is read by halcmd's forms (`-W`, `-w`, `-i`, `-Wn <name>`; any other
option refused): a program given as a path and an interpreter's script (relative to
the configuration, halcmd's working directory) are compared byte for byte with the
shipped file — no settings line or comment exempt; a program found on PATH must
resolve into the checkout (install.sh links the suite's scripts) or the system.
Found on the way: the R120 tests' edit helper opened the file for writing before
reading it, so every "edit" replaced the file with the appended line alone and the
tests refused for the wrong reason; the helper now reads first and asserts it edits.

## 2026-10-10 — The probe's braking range is a modeled hull; the path after a measurement is conditional (plan parity-ef Fassung 4, Codex R122–R125)

The first M600 parity run (R118) found the machine 2.13 mm below the trip point
where the preview ended at it. LinuxCNC stores the feedback position at the trip
and then aborts the move, which decelerates along the probe line (2.9.4
`control.c` `process_probe_inputs`, `tp.c`/`tc.c`). Four plan rounds fixed what
the preview may claim:

- **P, P_rep and Q are three things.** P is where the TABLE length touches the
  setter (already an assumption), P_rep the feedback position in the cycle the
  input is read (a slower input reports lower — the measured length is shorter,
  the tip runs deeper after G43), Q the stop. The preview keeps the probe
  results and the length at P.
- **The range is a hull, modeled and not certified.** h = v·t + v²/a with the
  planner's share of the Z limits (`OFFSET_AV_RATIO` reserved — Fassung 1 forgot
  it: 2.29 → 2.84 mm; the measured 2.13 lies between full and half
  deceleration, so the earlier match was a coincidence), half the acceleration
  (parabolic blend), t four servo periods, never past the commanded end. The
  measurement series (F5, 2026-10-10, the XYZAC sim, 11 cases) found the model
  with two periods short by exactly P − P_rep in every G64 case: the input is read
  1–1.7 periods after the contact (P_rep, the stored point) and the trajectory
  brakes two periods after that, at half the acceleration (Q − P_rep = v²/a + 2vT
  exactly); four periods cover both (F2000: 2.911 ≥ 2.900 measured). Between
  the probes the routine moves only Z, so the hull [P − h, P + r] is covered by
  a path that reaches both ends; contacts there are `possible`.
- **No probe chain is admitted.** Fassung 2 wanted to certify the sim's chain
  from its HAL topology; Codex showed the topology does not prove the model
  (plate, length supply, enable, the manual input) and that the reported point
  moves with the input's delay. Fassung 3 drops the admission on every machine.
- **No delay number.** Fassung 3 offered "the path holds if the probe reports
  within margin / v"; Codex R124: a program may compute or branch on #5063 —
  0.1 mm changed an X target by 10 and 100 mm natively. The path after a
  measurement carries the assumption in words, the verdict a star, the Sim
  tab's rows "conditional".
- **A failed measurement may run MORE, not less.** Fassung 2's "a failure only
  removes motion" was wrong: the routine's retry repositions and probes again.
  A retract inside the range and a possible slow-probe limit are notes of the
  same condition.
- **Parity checks coverage on the range.** Truth→sim everywhere; sim→truth
  without the range's samples, the hull's reach reported apart; the global
  tolerance stays 0.5. A measurement series on this sim's configuration (feeds,
  accelerations, the reserve, a short approach, G61/G64) must show h ≥ the
  measured overshoot before the parity acceptance; it certifies nothing for
  the product.

## 2026-10-11 (suite stop) — Schema 11 and the goldens, after the parity acceptance of E1–E3

**Before the stop.** `fix/start-dep` (E1–E3, Codex R132–R135 agreement) was
merged into the live tree (57910c62) and the XYZAC sim restarted on it; the
parity gate on the new XYZAC corpus program `m600_live` (tool changes and two
M600 measurements during the run) passed: truth→sim max 0.035, sim→truth max
0.073, tolerance 0.5 — R118 measured 16.8 / 84.9 on the same program before
E/F. The braking range's hull reaches up to 0.706 past the truth, reported
apart (coverage only). The payload carries no untracked-writes flag: the live
tree's routine matches the pinned one. Record:
`docs/reviews/viewer-palette-fest.r135.parity.txt`; the corpus branch
`test/parity-xyzac-m600` is merged.

**Schema 11** (`PREVIEW_SCHEMA` / `EXPECTED_PREVIEW_SCHEMA`): the keys that
shipped as optional keys while the suite ran — the positions a tool change
leaves unknown (`stale_offset_*`), M600 in the preview (`probe_unpredicted`,
`toollen_table`), the braking range (`probe_bands` / `probe_notes`) and the
start-dependent beginning (`feed_dep` / `rapid_dep` with their basis and F,
`start_believed`, `start_unbound`, `start_writes_untracked`,
`position_read_lines`, `start_dep_unavailable`). Bumped with every suite
stopped (XYZAC stopped with a client connected; 3-axis headless boot; gantry
sim with a keeper).

**Goldens.** `3axis` (haus / kontur / 1001, headless `DISPLAY = dummy` copy)
and `twp_gantry` (twp_simple_example, the gantry sim): `check` first, every
drift explained before `generate` — the schema field everywhere; haus and
kontur also +4 feed points and +4 total points with the trusted count
unchanged: their one M600 has a braking range (one band, 8 feed points), the
legs past the trip point the routine's own, untrusted lines (plan parity-ef
F; noted at R127 as owed to this stop). E's beginning is present in all three
and moves no count. Then `check` CLEAN. `twp/` stays at schema 9 (the stale
TWP live gate, 2026-10-01).

**Fixtures.** The 73 native payloads (`start_dep_payloads`,
`tool_change_payloads`) differ in the stamp alone, compared key by key.
`tool_basis_pairs.json` also takes E's beginning (masks, `start_believed`,
the first move's kind) — it was not regenerated with E, and toolBasis.test
passes on it.

**After the stop (the e2e stamps).** The bump left 25 literal
`preview_schema: 10` stamps in nine e2e specs; the viewer refused those
payloads with the version banner. The schema-10 bump had changed them in the
same commit, this one did not — no browser run on the schema branch.
Corrected in `220a01a6` (Playwright 505/505), merged `813f1e36`. A schema
bump runs the full browser suite before its merge.

## 2026-10-11 — Step 4 package 1: the first contact at once; result, coverage and caveat apart; the check's basis in a card (plan kollision-schritt4, Codex R118)

**The record model found under 1b.** A contact's onset is its MARGIN ENTRY;
a touch on a later line is a continuation record. The verdict, the marks and
the list read such an onset (2.00 mm) as a near miss, and with the cap
(200 records, onsets first) the touching continuations could vanish: in the
synthetic measurement the old result held 0 touching records of 200. The
onset now carries `touches` (`confirmedContact`); detection is unchanged
(the oracle and the shard equality pass unchanged).

**1b.** The sweep's first confirmed contact (`SnapshotHandle.first`, the
finding — the onset where the touch continues one) goes once per run before
the snapshot cadence, without `buildResult`; the coordinator forwards a
shard's first once (first in time, not the earliest on the track — the
merged partials place every finding). First message in the synthetic case at
702 ms, before only at the end; haus.ngc case A 9410 → 9395 ms with the same
samples and queries. Side sweeps send none (milliseconds).

**1a / 1d.** One line, three statements: the result by kind
(`findingWords`: collisions, on the entry move, possible contacts, near
misses — the marks stay one list, the count is split), the coverage, the
caveat. "Clear" only for an ended check. A start in contact only where
proven (`atStart`: clear at rest, touching at the first pose — a near miss
at the first pose stays one). The cap: `capped` records, `cappedOnsets`
contact beginnings among them — the first wording claimed "no further
collisions" for every cut, wrong past 200 onsets.

**1c.** The card "Check basis" (`viewer/checkContext.ts`): taken when the
request is built, never re-read; its kinematics are the TRACK's labels (what
the sweep poses), not the live mode; "changed since" only for an idle check
(a run's basis is the run's start). Named: the start tool's origin is "tool
table" only; the tool body rule (+20 mm, 40 mm floor) is not on the card.

**Codex R136 (VP-I91..VP-I94).** The first contact is an onset: it replaces
the record of the same onset a partial shows (it was appended — one contact,
"1 collision · 1 near miss"). The viewer holds it, bound to its request, until
a partial carries it: the pool's merged partial from a shard's older word took
it back; held in the viewer rather than the coordinator because only the
viewer sees the whole sequence — a pool that falls back to this core posts the
local run's partials without the coordinator. Decision 5 ("side sweeps take
milliseconds") was refused: since E1–E3 a side sweep is the entry move plus
the start-dependent beginning, the whole program on a dependent one — side
runs send their first contact too. The summary's form is measured: the
`.sidePane.narrow` threshold alone let a mixed result with the cap's contacts
push the coverage out of a regular pane's line. The stop / cancel reaction,
measured old against new: unchanged (checkpoint gaps p95 0.9 ms on haus case
A; one pre-existing gap of 0.54–0.60 s in the sweep's setup before its first
segment, in both); `take("stopped")` ≤ 1.4 ms.

**Codex R137.** VP-I91 closed. The rests: the code marks took the bare
partial, and a pool falling back to this core after a partial had carried the
first contact lost it again — the viewer feeds every consumer from the folded
partial and holds the first for the whole request. A gap since E5: the bar
took the bare base result, so a run check's bound beginning — its findings
early and final — never reached the list, the marks or the verdict; the
viewer now hands the bar the result and the partial with the beginning in
them, and the early merge keeps the base's `startDependent` (one contact
answers no coverage). The summary gained a fourth form (the coverage in its
fewest words) and its "?" says the whole statement. The worker's answer to
cancel and stop, measured from the page's send, old and new: 9–41 ms for a
cancel and 48–74 ms for a stop while the sweep runs (the slice in progress,
then `take`) — per case faster or slower by up to one 40 ms slice, no change
beyond it; in the sweep's setup before its first segment up to
0.83 s on haus.ngc — the baseline stretch without a checkpoint,
pre-existing, a change of its own.

**Codex R138.** VP-I92 closed. Two rests: a run check's beginning that found
a contact before the main request's first partial waited for that partial —
and a main sweep finding nothing posts none until it ends. The viewer now
lays the beginning onto the main request as it stands (nothing found so far,
its progress, the beginning it names; never another track, never a finished
main request). And the summary's last form lost the only mark of records cut
while every beginning was kept: it says "· cut"; contacts cut keep the
count's "+".

## 2026-10-13 — Step 4 package 2, round A: the contact store beside the records

Plan `docs/reviews/kollision-paket2.plan.md` Fassung 5 (Codex R143 agreement).
The sweep writes episodes, touch intervals and knowledge gaps from the same
samples as its records; round A keeps the app on the records and proves the
store against them sample for sample. What it showed: the records bridged a
proven free sample where the store keeps two contacts, stopped a contact's
entry at its line's start where the store has the crossing (R90), and keyed a
second stay of the same line into one record — a near miss followed by a touch
on one line vanished from the records. All three are the old model's limits the
package removes. A touching pair re-probes every EXPLORE (5 units), so a
separation inside a contact narrower than that may stay unsampled and read as
one contact: today's rule, unchanged and named. The direct speed test catches
a lever without the body's radius, a zero bulge term and a rotary axis taken as
Z; a halved rotary term and the ×2 inflation at ×1 keep V above every measured
speed — they remove the proof's reserve for nested rotaries, which no test of
soundness observes.

The mutations found three of the sink's own rules unguarded or wrong, fixed in
the round: the free radius left unclipped to its chunk passed every test (the
cross-check now holds each free stretch to one chunk of its pair); the shards'
tables had no check against the single sweep (plan 7.3, now `sweepShards.test`);
and the jump rule reached too far — a jump has zero width in the sweep's
parameter and every pair is queried at its first sample, so the re-sampling
after a lost touch lies wholly below it, yet an exit it found there moved to the
jump (past its own free sample) and a re-entry there took the jump as its floor.
Now the jump decides an exit only for a free sample past it, which follows an
undecidable first sample; below it the jump before is the floor.

## 2026-10-13 — Step 4 package 2, round A: the R144 findings

Codex R144 found six places where the store's data was wrong or lost, all in
the implementation, none in the plan. An unknown tool was a gap only for a
pair already in contact, and a feed contact muted before it muted a rapid
crash after it; it is now a gap for every tool pair and the cutting state
starts anew. A cutter's rapid part after a feed was bisected back over the
feed; it begins where the rapid does. The entry join took any interval without
an exit as running (an unknown tool also ends one without an exit) and a
nearness growing with the entry's length; it joins only an open interval, to a
base contact beginning at the base's first point. A failed pool dropped what
its coordinator had acknowledged to the shards but not forwarded, and a result
it held for the owner's acknowledgement; it drains both in their generation.
Acknowledgements name their generation, and a side run started again is the
next one. A spent budget said "incomplete from" the outer sample though a
re-sample before it had lost a contact; it is the earliest refused row, and
the pool's result keeps it. Accepted with the findings: EXPLORE, the
symmetric radius, the open end, the immediate shard acknowledgement, the
decided exit at a jump, and the free point at radius 0 — round B reads the
proven free set as {p} ∪ (p − r, p + r).

R145 left two rests, both fixed: the run started again after a pool failure
published its generation while the drain still owed the older one — two
deltas outstanding and an older one arriving after the switch, which the
plan's receiver drops; it now computes on and waits until the drain is
delivered and acknowledged. And a gap row the closing refinement could not
write left the result complete; `finish`'s refusals now count before the
result goes out.


## 2026-10-25 — The simulation is feature-complete: validation next, the rest deferred or closed (operator)

VP188-02 is closed for the operator's Mac with the VM (Codex R200, R201): the
keyed A/S/R run of 2026-10-25 met status age p95 36 ms in S_supersede with 370
presses, every other phase p95 36 ms, the run check's overlap with a pinned
parse proven. With it the browser-PC measurement is accepted on that setup.

**Feature freeze for the simulation** (operator, same day). Nothing new is
built until real use asks for it. The code grew from about 31 000 lines of
product code on 2026-08-01 to about 89 000 (61 000 frontend, 28 000 gateway),
with about 90 000 lines of tests; since 2026-10-21 the work went into review
rounds and evidence, not features. Part of that size is the domain (RS274
semantics, kinematics labelings, the certified collision check); part has
accumulated (`ThreeViewer.vue` 6 300 lines, `gateway.py` 10 000). No refactor
for its own sake — the guarantees hang on the tests, and a large split puts
them at risk; split only where a change forces it.

**Next — validation, not features:** the acceptance on the machine PC, a live
M600 run, the touchscreen validation that gates `main`. Only `development` is
tested on the real machine.

**Measured, not built:** the collision check's compute budget on shared
hardware (plan basiswechsel-last Fassung 5 §7: K = cores − 2 shards does not
count a gateway on the same computer). On a panel PC where browser, gateway
and LinuxCNC share the cores, the check's workers compete with the heartbeat
path — safety margin, not performance. The machine-PC acceptance looks at the
gateway's `hb_stall` and the watchdog's receipt gaps while a collision check
runs; if it bites, a smaller K is the known lever.

**Deferred, demand-driven:**
- Step 4 package 3, declared allowed contacts (`allowedContacts`, VP84-02,
  plan kollision-schritt4): reopened when a real machine model shows a false
  finding the static rule (rest ∧ first pose) causes, or needs "mechanical
  range left" as a finding. It is no speed-up: designed contacts the static
  rule finds are never queried today, and the measured cost of haus.ngc in
  the operator's 2026-10-07 pose went to real penetrations (95.6 % of the time
  in distance queries, 99.9 % of that on pairs with findings).
- The contact certificate for lasting penetration (plan kollision-schritt4,
  "Nicht in diesem Plan"): it speeds up programs that already collide
  massively; their first finding arrives in under a second regardless.
- The closest-approach refinement stays shelved (operator, earlier).

**Closed with a reason:** step 5, the track split into sections checked in
parallel. The pair shards already give ×2–4, and the section seams reopen
the state question of R114 (a contact, a certificate, a cutting origin
crossing the seam).

**The guide:** `CLAUDE.md` had grown to 367 KB, a history of every feature
loaded in every session. Its long entries moved verbatim to
`docs/architecture/` (frontend modules, UI patterns, safety and permission
details, the machine model, the preview, scrub and run, the collision check;
every former line is in the new set, checked line by line); `CLAUDE.md` keeps
the architecture, the rules in short and the mandatory checklists (80 KB).

## 2026-10-25 — Button gates: arm authorizes effects, not navigation; one action contract (review button-gates, Codex R202–R204, operator)

The operator asked which control may act in which state: disarm blocked
navigation, Load was enabled unhomed and then failed, mode select and the jog
step were locked with the machine off, offsets locked unhomed. Codex reviewed
`b2ded6d1` (LinuxCNC v2.9.4 source, an archive copy, its own mock); the plan
was agreed in three rounds. Record: `docs/reviews/button-gates.review.md`.

**Principles.** An enabled control means the action is admissible in the
last confirmed state, never a promise; the server re-checks right before the
effect. Viewing, reading, drafting and local preselection need no arm; arm
authorizes new machine effects. Stops (Abort, jog stop, pause of a running
sequence, spindle stop at idle) need no arm, no homing, no sim exception, no
busy latch. A gate belongs to the action with its target (MANUAL is not AUTO;
Step from idle is a start). Button, shortcut and gamepad share one action
map. A started gesture owns its end. Unknown is never idle, homed or "no
compensation". No hidden mode switch to unlock a view.

**Operator decisions.** Q1: spindle before homing per INI switch
(`WEBUI_SPINDLE_BEFORE_HOMING`, default off; ON + idle + MANUAL). Q2: display
settings (`display`, `viewer`, `panels`, `camera`) may be changed without arm;
the other sections need the writer's arm (no idle). Joint jog before homing:
yes, as the last separate package.

**Agreed changes (BG-01…BG-19)**, in packages: A — the release stop follows
the started jog (BG-06, reproduced), Step from idle takes the `run` rule
(BG-09), stale/unknown state closes (BG-12), M6 confirm closed in sim and
bound to a fresh request (BG-17), stops without arm (BG-08, BG-18). B — HTTP
writers bound to a per-connection `conn_key` and checked at the commit under
the start-claim lock (`sourceWrite`, `toolTableWrite`, E-Stop allowed), the
permissive version fallback removed (BG-15), `settingsWrite(section)` with
draft ≠ active. C — the outer `armed` fieldset goes (BG-01), folder browsing
is not loading (BG-02), preselections free (BG-05), reasons for observers
(BG-16). D — Load without the AUTO step (BG-03), mode gate per target with
COORD capability from `STAT.kinematics_type` (BG-04), one action map
(BG-10), recovery order in the backend table (BG-11), G30 read gate
(BG-13), Q1. E — joint jog before homing (BG-07).

**Not built:** a grace window for a settings beacon after the connection
ended — a protected save the server can no longer admit stays unconfirmed;
closing the page before the save is confirmed may lose the last change. No
offset write path around MDI (LinuxCNC requires homing for MDI; reading and
drafting offsets is free). No global `NO_FORCE_HOMING`.

**Package B as built (2026-10-26, before its implementation review).** Three
choices the plan left open: (1) a protected draft that FAILED ends when the
server's section changes after it was made — another writer's newer state is
what the form shows then, the save status keeps the failure; a draft still on
its way rides along (else two tabs editing one section would flicker, and a
draft refused hours ago would hide every later change). (2) `sourceWrite` and
`toolTableWrite` stay open in simulation, as `setup` did for these writes: a
write moves nothing, and the simulation is where a program is checked before
it is saved. (3) The editor's Discard is never gated — the Save beside it is
now open in E-Stop, and an edit must never be trapped. The e2e mock answers a
settings save and broadcasts the blob like the gateway (`settingsEcho`): a
mock that never confirmed made every UI-saved protected setting look inactive.
A visible consequence: a protected toggle (keyboard jogging, run from line,
the macro bar) acts after its 300 ms debounce and the gateway's answer, not
on the click.

**Package B after Codex R211 (2026-10-26).** Codex accepted BG-15, the M6 rule, the
draft/active split and the three choices above, and found five commit boundaries still
open (BG-22–26), each fixed with its probe adopted as a guard
(`test_button_gates_b_commit.py`): an admitted tool-table persist ends under `_cmd_lock`
through a cancel — the abort that preempts it waits for one table write, one reload and
one library write, and the preempted reply still says "Preempted" while the edit landed
(the `_cmd_blocking` contract); a WS write reads its connection's arm at the commit; a
settings save and the reset decide inside the store's lock; macros run the program
rule (`_source_write_refusal` is gone); and no controller status refuses every source
and table write — the gateway before its first status cannot vouch for an idle
interpreter (operator-visible only in that window).

**Package C as built (2026-10-26, before its implementation review).** The outer
armed fieldset is gone (BG-01): a disarmed client navigates every tab and dialog,
reads, preselects and stops; every control that acts is closed by its own gate and
says why (BG-16). One operator decision changed the plan: the PROTECTED settings
(keyboard, gamepad, machine, probe and toolsetter parameters, the macro bar, the MDI
history) are dimmed with "Not armed — press Arm" while disarmed instead of the plan's
"drafts free" (operator 2026-10-26, asked when the inventory showed what "free"
meant): a disarmed draft can never be saved — the gateway refuses it and arming
resends nothing — and the probe form would carry a disarmed draft into the next probe.
Reading them stays free, the display sections stay free. Two defects the inventory
and the new browser guard turned up: `shutdown` had no arm check at the gateway
(only the client's catalog gate), and a ChoiceGroup option's undefined `title`
attribute overrode its reason (every dimmed mode / WCS option was mute, armed too).
Package A's record said every dialog's Abort sat outside the fieldset — wrong: every
dialog teleports into the content; corrected in the C answer. Loading, the mode
choice, G30, the action map and the recovery order stay package D.

**Package C after its implementation review (R213, 2026-10-27).** Four corrections.
The RPM field is the PRESELECTION for the next Fwd / Rev, free in every state —
running, turning, disarmed (BG-27; before, it was locked while the spindle turned or a
program ran, without a reason). While the spindle turns the commanded speed is mirrored
into it unless the operator holds a value the controller has not taken (`rpmPending`): no
status overwrites that value; Fwd / Rev sends it. ONE end: the commanded speed reaching the
field's value — a sent Fwd / Rev is not a taken one (the gateway may refuse it), and the
speed the spindle already turns at, entered again, is no draft (both found in my own
correction before the R214 answer). A late INI default fills only an UNTOUCHED preselection (R214):
the one-shot default from `viewer_init` used to overwrite a prepared RPM, the mirrored
commanded speed and a moved jog speed alike — each preselection now records whether the
operator (or, for the RPM, the machine) has written it (`iniDefaultOnce`). The strip's head shows the commanded speed
while the spindle turns ("Spindle · 1500 rpm"), in the heading's own line, so the
field and the spindle can differ visibly. A disarm no longer throws away every open
number keypad (BG-28): the global disarm watch in the keypad strip predated the owner
model; the OWNER ends its session when its own gate closes (the owner permissions carry
the arm), so a free field keeps its entry and a protected one closes without applying;
a field a closed enclosing Gate disables is vetoed at confirm (`:disabled`). The jog
pad's centre Stop answers Enter and Space (BG-29: only the pointer stopped) — on
keydown, default prevented, repeats ignored, never a second stop from the pointer's
click. The inventory scan reads an event by its name (`@click.self`, `v-on:click.stop`)
and a bound gate or entry by every value it can take — a variable branch, a nested
ternary or a literal in the condition no longer counts as closed (BG-30); it found the
dialog backdrop, the code editor's keyboard opener, the macro table's control cells and
the More menu's frame, all classified. Its named limit: it guards the list of controls
and their gates, not what a handler does.

**Package D as built (2026-10-27, before its implementation review).** Loading needs
no AUTO, power or homing (BG-03): `programLoad`, the load and unload admitted at the
commit like a write; a start's own AUTO switch closes and PLAN_RUN re-opens the file
(LinuxCNC source; the live check is in the package's evidence). The task mode is judged per target (BG-04): MANUAL
wherever task takes it (E-Stop, off, unhomed; not while moving or homing), MDI / AUTO
only where COORD is reachable (homed, or identity kinematics with NO_FORCE_HOMING —
the motion kinType, never the switchkins frame). One admission per action for button,
shortcut and gamepad (BG-10, `actionAdmission.ts`). The recovery order is a policy rule
with the trip as its input (BG-11: `armEnable`, `estopReset`). The confirmed G30 read is
its own class, closed only with the machine ON in AUTO (BG-13: `parameterRead`,
`g30Write`). The manual spindle may run before homing in MANUAL where the machine sets
`[DISPLAY] WEBUI_SPINDLE_BEFORE_HOMING = 1` (operator Q1; default off). Backend and
permissions.ts now name the same classes, compared by a test.

**Package D, implementation review R216 (2026-10-27).** Codex confirmed BG-03, BG-10,
BG-11 and BG-13 and found the rest of BG-04 and BG-31: the mode choice and the manual
spindle were judged only on the published snapshot (a poll old) and then switched the
task mode themselves — a homing or a move since then met the switch, and Fwd / Rev / ±
switched a just-started MDI to MANUAL (aborting it) and so created the MANUAL the Q1
exception needs. Now every handler that switches the mode itself judges its class on
a CURRENT controller read before the switch, and the manual ones once more after it
(`_controller_gate_refusal`, `_switch_to_manual`); a field the poll lacks is unknown,
never the snapshot's value; a failed poll refuses. Home / Unhome and Cycle Start / Step
from idle (their switch to AUTO came after a start guard whose current read judged only
the kinematics) had the same shape and were fixed with it (beyond the two named
findings). The display may still lag a poll —
accepted by Codex for the dimming, never for the command. The interpreter, homed and
homing derivations became one pure rule for the snapshot and the current read.

**Package D, re-review R217 (2026-10-27).** Codex: the check sat BEFORE the executor
queue — the write itself still waited in it, as did the commands after a switch and
Unhome after its teleop step; and the start guard's skip-flag clear switched to MDI
before any check (BG-32). Now every write of those paths carries the admission INSIDE
its thread (`_cmd_blocking`'s `admit`, already the program start's last check since
BG-09): `set_mode(…, admit=)`, `_manual_command` (the switch and each command),
`_start_admit` (the kinematics AND the start's class, at the switch to AUTO and the
start). The flag clear refuses a running interpreter before its switch and admits its
switch and MDI line at their writes; a refusal keeps the flag unknown. The other
handlers' switches keep only their pre-queue poll — a named boundary; an idle admit on
every `set_mode` write is proposed for package E beside the native jog-stop check
(raising out of a stop path is a stop-semantics change of its own).

**Package E as built (2026-10-28, before its implementation review).** Codex R218 took my
proposal as E's first scope: a jog stop now needs no mode switch (2.9.4 task issues it in
MANUAL, MDI and AUTO idle; it stops only the joint's free planner) — it addresses the jog
as started and counts as stopped only once written — and every `set_mode` write lands only
on an interpreter KNOWN idle, read in its thread. Jogging before homing (BG-07) where
`[DISPLAY] WEBUI_JOINT_JOG_BEFORE_HOMING = 1` (operator E1, default off): each axis moves
its DECLARED joint (`WEBUI_JOINT_AXES`, else trivkins' `coordinates=`; a gantry letter
closed), capped at `WEBUI_JOINT_JOG_MAX_FRACTION` (operator E2, default 0.1; invalid →
off) of the joint's MAX_VELOCITY — unhomed jog limits are pos ± full travel, only the
limit switches protect. The operator first chose joint names on the buttons (E3, "J0 · X")
and dropped them the same day when "J2·Z+" widened the Z and rotary buttons ("other UIs do
not do it either"); the strip's head states "Joint jog — no soft limits · max 10 %", a
closed axis is dimmed with its reason, keyboard and gamepad refuse by the same rule.

**Package E, implementation review R219 (2026-10-28).** Codex confirmed the R218 scope (stops
without a switch, the idle admit at every mode write) and the regular joint map, and found
three transitions: a jog prepared homed met an unhomed machine at its write and went out
uncapped or as a single gantry joint (BG-33); a jog written during a cancel was never booked,
so the disconnect stop missed it (BG-34); a new jog was admitted while homing ran (BG-35).
Now each jog write holds the homing state it was prepared under (else "Homing state changed —
jog again"), the booking happens in the write's thread (`_cmd_blocking(written=)`), and `jog`
requires no homing under way (known).

**Package E, re-review R220 (2026-10-28).** BG-33 and BG-35 closed; BG-34's rest: a SECOND
cancel (the abort preemption, then the disconnect) broke `_cmd_blocking`'s one wait for its
write, so the command lock — and the disconnect stop — came before the write and its booking.
`_cmd_blocking` now awaits its write through every cancel (`_thread_to_end`, which already did
this for the file and tool-table writers, with `on_cancel` ending the wait slices).

**Package F — the operator's look at the full stand (2026-10-28).** Testing all five
packages on a LAN copy of the gates sim, the operator asked three things. (1) Preselections
(jog speed, step, RPM) free while disarmed: they live only in the browser tab until the next
jog or spindle start — kept free. (2) The Program tab's Files was free and, disarmed, showed
only closed rows: it now takes the load's class (`programLoad`, like Reload / Unload) and
closes the browser when that class closes; Download stays free, the Tools tab's Files is
unchanged. (3) Joint names: AXIS (joint-mode radio buttons 0, 1, 2 …) and gmoccapy (jog
buttons "0+", "0−" …) DO name the joints before homing — R219 repeated the remark "no other
UI does" without my checking it; the joint is now a corner mark ("J0", a new
global `.cornerLabel`) that never changes a button's size. Neither AXIS nor gmoccapy caps the
speed or has a switch: jogging joints before homing is native LinuxCNC (moving off a limit
switch, out of a clamp, to a reference mark; world coordinates and soft limits are undefined
before homing, so only joint jogs, each bounded to ± full travel from where it starts). The operator then asked for
(4) the diagonals: a diagonal starts two joints at once — no single joint, like a coordinated
move — so before homing the four diagonals are closed (the gateway refuses a multi-jog there,
"Diagonal jog after Home All"); simultaneous keys or a slanted stick stay allowed as in AXIS,
gmoccapy and Probe Basic (none of them blocks simultaneous jogs; none has diagonals in joint
mode), each joint capped. (5) A warning colour: the direction buttons jog in amber before
homing — the operator suggested red; red stays the stops' (the pad's Stop, Abort, E-Stop),
or the Stop would look like its neighbours. The corner mark carries no sign: the button's
"+" / "−" is the joint's direction. Codex R222 accepted Files, the diagonal rule and the amber and found the
marks at 4.09 : 1 in dark (muted text on the amber; the contrast guard skipped them as
aria-hidden) and the joint missing for assistive technology: the mark now takes its button's
own text colour, sits at `--gap-micro` in `--fs-2xs` (≥ 1 px clear of icon and label in the
57 px portrait buttons, measured), and each marked button's description says "Joint n". Live on the
gates sim (3-axis, 2026-10-29, `button-gates.f.live-xyz-e.json`): before homing both
multi-jogs were refused with that reason and no joint moved; homed, the multi-jog moved
both axes and `jog_stop_multi` stopped them.

## 2026-10-29 — The safety buttons while an input helper is open: Safety stays at the left, nothing moves under a press, portrait keeps the machine info where it fits (operator)

**Report (operator 2026-10-28, landscape, the button-gates test stand).** With a field's number
keypad or the code keyboard open, Disarm, E-Stop and Power did nothing. **Cause (measured, mock):**
the strip CENTRED what fitted (`.strip::before/::after { flex: 1 }`): opening a helper hides every
other section, so Safety sat at x 571 instead of 17 at 1920 px (at 2560 px even without a helper);
the pointerdown outside the input area closed the helper (the session rule, UI-15a), the sections
came back and Safety jumped left before the click — nothing was sent (without a helper `arm` was).
The same class outside Safety: with the keypad on a touch-off field, a hold on Setup's Home X ended
beside it — Setup moved 560 → 1008 px when Jog came back. Portrait never moved Safety (its taps
passed), but folded the machine info whenever a helper was open (design wave D7, UI-I08).

**Decisions (operator 2026-10-29).** (1) The strip never centres: Safety at the left in every
state and at every width, a helper directly right of it (the number keypad right of its owner
section), free room at the far end. (2) Fixed for every control, not only Safety: nothing moves
under a press. The helper still closes at the pointerdown (the agreed session rule is unchanged);
what the strip SHOWS — `stripVis`, Setup's `entryOpen`, the Safety fold — follows when the press has
ended, after its click (`heldThroughPress` in inputSession.ts; an opening or a switch applies at once). (3) Portrait keeps the machine info while a helper is open wherever the
column holds the helper with it and folds it only where it would not — measured (`safetyFold.ts`,
in the frame after the layout changed and on a resize), not by orientation: 900 × 1200 keeps it
(keyboard bottom 880, keypad 893 of 1200 px); at 150 % (600 × 800 CSS px) the keyboard (76 px) and
the keypad under Setup (89 px) would end below the viewport and it folds; a side-pane field's keypad
alone fits and keeps it. The UI-I08 criterion stands: the whole helper in view at 100 % and 150 %.
Guards: `safety-during-edit.spec` (26 of 35 red at 729a7f4a), `inputSession.test`,
`safetyFold.test`; `input-session.spec`'s portrait budget keeps the info at 100 %.

**Codex R224 (same day): the press ends with ITS pointer.** Three rests, each with a red
counter-probe: SDE-01 a 2 s backstop ended a press still held (a 2.3 s press on G55 moved it
530 px and sent nothing); SDE-02 one boolean stood for every pointer (a second finger lifting
released the first, Home X moved 530 px under it); SDE-03 the keypad left at once and the strip's
scroll range shrank under the press (at 150 % scrolled 100 px, scrollLeft clamped to 0, G55 slid
150 px under a 100 ms click). Now the press is tracked per pointer and ends only with that pointer
— its click, its pointercancel, 500 ms after its release when no click followed, or evidence its
release was lost (a move of it with no button, a new primary pointer of its type, blur, a hidden
page) — never by age and never by another pointer; only trusted input holds (a script's
pointerdown still closes the helper). The closed helper's place stays as an empty box of its
measured size while the press holds (`helperPlace` in App.vue). Guards: seven new browser cases in
`safety-during-edit.spec` (long presses on G55 and Setup's help, two fingers in both orders, the
scroll clamp — 6 red at 3c24fbea; cancel and release-without-click as controls) and the per-pointer
rules in `inputSession.test`.

**Codex R225: an opening waits too.** One rest of SDE-02: `heldThroughPress` held only a CLOSE,
so a touch that opened the MDI keyboard while the mouse still held G55 hid Setup under the mouse
(its release hit Backspace). Now a close waits for every press to END and an opening or a switch
for every press to have had its CLICK — the click that opened it has, a pointer still down has
not — and the helpers render from the held layout (the new one appears when the layout follows,
the closed one keeps its measured place until then). Chrome dispatches no click for that mouse
(the tap's compatibility mouse events reset its click target), so the guard holds what is ours:
G55 visible and unmoved until the release, the release on G55 and nothing else hit, then the
keyboard (red at 5cdf20e0).

**Codex R226: a queued helper owns no place.** The place was measured when a SESSION ended, so
closing a queued keyboard that was never shown (the mouse still on G55, a second tap outside)
measured nothing and dropped the keypad's place — the strip's scroll clamped, G55 slid 150 px under
the held mouse. Now only a helper that was rendered (the held layout's, while its session is open)
leaves a place, and a missing measurement never replaces a held one. Guard: the queued keyboard kept
or closed again under the held mouse at 150 % with the strip scrolled — target and scroll unchanged
until the release (closed again red at 61a9253f).

## 2026-10-29 — The scrub bar: the speed beside Play, the check's coverage as a number, a timeline that is seen, a link to the Sim tab (operator)

**Asked from use, under the feature freeze of 2026-10-25.** The operator, testing the
simulation: the speed belongs next to Play ("otherwise it makes no sense"), the progress band
above the timeline should go and the percentage stand right of the bar again, the empty timeline
is not recognisable (a light grey with too little contrast), and a shortcut to the Sim tab is
missing. This reverses two earlier decisions: the speed only in the Sim tab (one row, 2026-10-05)
and the progress lane of its own over the track (2026-10-20).

**Measured.** The timeline bar was the shared `--range-track` (panel 90 % + text): 1.22 : 1
against the overlay card, 1.08 : 1 dimmed outside the simulation — under the 3 : 1 the suite holds
for what identifies a control. A 1 px edge in `--control-edge` reached 3.94 / 3.30 : 1; a fill of
half panel, half text 3.02 / 4.10 : 1.

**Decided (operator, from renderings of four proposals on the XYZAC model, light and dark,
landscape and portrait).** The fill (`--scrub-track`), never dimmed; the speed select right after
Play (the same `simView.speed` the Sim tab shows); the check's coverage as "N %" in a fixed slot
beside the timeline while the check is checking, paused or stopped short, empty once the route is
covered (the result is the marks and the Sim tab); a link at the bar's end that shows the Sim tab,
the operator's "square with an arrow in its top-right corner" (`SquareArrowOutUpRight`). With the
added controls a portrait viewer left the timeline ~90 px: under 620 px of bar it takes two rows
(Sim, Play, the speed and the link; the timeline, the coverage and the time), never a third — a
portrait viewer at 150 % keeps its DRO card only so (a container query on the bar, whose width
the bottom column sets — never its content; the bar a dense area). Open: whether the Sim tab keeps its own speed select (both show the one value meanwhile).

**Codex R228 (same night): three corrections.** SB-01 — the card is 92 % opaque: over geometry
in --fg the half-and-half fill read 2.63 : 1 in the light theme; the fill is 40 % panel, 60 % text
per theme now — the gate's contrast.spec found that a darker bar leaves the slider's thumb (--fg)
under 3 : 1 on it, and one share of panel holds both rules only in a window per theme (light
42–44 %, dark 44–52 %, hc-light ≥ 49 %): light 43 %, dark 48 %, hc-light 54 %, hc-dark 48 %; still
the operator's fill. SB-02 — the number is where the SHOWN check reaches (a provisional one began at
the run's line): its title is the summary's coverage words, never "N % of the program checked";
paused and stopped short carry a glyph in the warn role — the shown result's state, so a
stopped provisional result keeps it while the full check runs behind it (R229). SB-03 — the time slot grew with the
program's length (6 h, 30 h left the timeline 93 / 78 px at 150 %): the narrow form shows the
elapsed time only, its slot sized for the program; the whole readout is the title and the Sim tab.

## 2026-10-29 — Leftovers of the button-gates and safety reviews

Three items Codex named outside its agreements (R219, R227) and the operator put before the Setup
and scrub-bar work:
- **The diagonal jog buttons** show an arrow only and had no accessible name; they are named for
  their move ("Jog X+ Y+"). The straight ones keep their own text.
- **The jog head line before homing** ("Joint jog — no soft limits · max 10 %") is cut on a narrow
  strip, and a touch has no hover title: a "?" beside it says the whole note.
- **The first touch** switches the session to touch sizes and re-laid the strip out under the very
  finger that showed the touch (the specs tapped neutrally first for that reason, a named limit of
  safety-during-edit). The switch now waits until that press has ended (`pressHolds`): a first
  touch that holds Home X stays on it and fires, then the touch sizes apply.

Guards: `joint-jog.spec` (the names, the "?"), `safety-during-edit.spec` (the first touch) — both
red at 1d987b25 (`docs/reviews/leftovers.browser-red.txt`).

**Codex R231: the input behaviour does not wait.** Deferring the touch flag with the sizes
deferred `inputmode="none"` too: a first touch into the MDI line or the tool search focused the
field without it (the OS keyboard could open). The flags are split by function: `touchInput`
(inputmode, the keyboard glyph, tap instead of hover) at the first touch's pointerdown;
`isTouchDevice` and the class (the sizes, the code panel's line height) after its press. Guard: a
first touch into MDI and into Search tools — focused with `inputmode="none"` (red at a6e201ea).


## 2026-10-30 — The Setup section by axis count; the WCS title on the Setup line (operator, Codex R233/R234)

Since the axis actions became symbols, Zero All, Home All and the Go to row no longer fitted the
section well, and every axis past three opened another group of three beside the first with empty
cells under it (operator 2026-10-29). Landscape has a fixed height of six rows and pays for WIDTH —
the strip runs past the screen at 1280 in every config and at 1920 from three axes — so the rule
fills the height and spends as little width as it can:

- **The axes** fill a column of up to six rows (A/B/C under X/Y/Z — the operator's condition from
  round 2), U/V/W start the next column.
- **The actions** fill the rows left free: under the last axis column (1–4 axes, 7–9 axes), in a
  column of their own where too few rows are free (5–6 axes), in rows under all axis groups on a
  TWP machine up to six axes (its eight actions need the width — "6 TWP wie heute"). Portrait stays
  as it was.
- **Groups, not buttons:** Zero All | Home All, the three Go to and the plane trio never share a row
  and keep their order; each group takes whole rows, as few to a row as the free rows allow; the
  narrowest packing wins, then the one that fills more rows, then the earlier group pairs first.
  The plane trio is always one row (operator 2026-09-01) — a hard constraint.

Decided from renderings in four rounds: 2–3 axes in this compact form ("K") is the operator's choice
— Codex had recommended keeping the old rows for 2–3 (83 px saved, and at 1920 the 3-axis strip
still runs 20 px past the screen) and accepted the choice; 4 axes as rows under the axes ("G", 450
px) beat an action column ("H", 463 px with two empty rows); TWP 7–9 (synthetic — TWP is the 6-axis
`xyzacb-trsrn` today) packs under U/V/W with the trio kept ("Q", 691 px) rather than splitting it
("P"). Codex R234: the capability decides which groups exist and which must stay together, the
count where they stand; the result matrix is pinned as literal values, never the search run again.
Widths at 1280 (today → now): 4 axes 551 → 450, 5–6 axes 551 → 463, 7 axes 765 → 551, 8–9 axes
765/771 → 581, 2–3 axes 450 → 367, one axis 450 → 337.

**The WCS title** (operator, same day): "WCS" and the frame chip stand on the Setup title line and
the fixtures start level with the first axis row; in portrait the title stands above two rows,
G54–G58 and G59–G59.3 — on a TWP machine exactly the reserved row. Each portrait row takes the full
width (twenty tracks, span 4 / span 5): five columns sized by their widest option need 254 px, 2 px
more than the 252 px a classic scrollbar leaves.

**Found on the way — a long chip moved the strip.** "MACHINE · off datum · datum moved" widened the
landscape section by up to 91 px whenever the state changed (a turn of the table): everything right
of Setup moved, Spindle Stop included; in portrait it pushed the fixtures up to 150 px to the right
and out of the column. The WCS title now takes no width of its own and a long chip runs out to the
left over the empty title line (Chromium and Firefox checked).

Guards: `setupLayout.test.ts` (the rule), `setup-layout.spec.ts` (the visible layer — 82 of 90 red
at 5fb6c761, `docs/reviews/setup-layout.browser-red.txt`); `touchoff.spec` no longer pins the old
action rows.

**Codex R235 (SL-01) and two more of the same kind.** In touch portrait at 100 % (252 px with a
classic scrollbar) the long chip with its "?" no longer fitted beside "WCS" and wrapped: the head
grew 16.5 → 37 px and G55 slid 20.5 px from under a held finger — its release chose nothing. On a
switchable machine the chip now has a line of its own under "WCS" in portrait (as the old head had),
so the head never depends on its text. The guard that holds a finger on G55 while the chip turns long
and short again found a second case in landscape: Jog's plane note ("Plane: head not aligned —
Orient") widened its column by 31 px and slid the whole Setup section from under the finger; the
note takes no width of its own now and wraps under the frame choice. And the operator saw the "?"
beside "SETUP" sit slightly high: a title's "?" was anchored at the top of its line (13 px in
16.5 px on the desktop); it is centred on the one-line box now, measured 0–0.25 px off the text in
Chromium and Firefox. Guards red at 9303cf6e (`docs/reviews/setup-layout.r236.browser-red.txt`).

## 2026-10-31 — The scrub bar after real use: one speed, the time slot no wider than its text, one time form per program (operator)

The operator, looking at a two-hour program on the scrub bar (a request from real use, under the
2026-10-25 feature freeze like the 2026-10-29 rework):

- **The speed only beside Play.** The Sim tab's own speed select is gone; the bar's is the one
  speed control (`simView.speed`). The tab's head row keeps where the simulation or the run stands.
- **The room right of the timeline** was 121 px at 1280: half a thumb and a gap (16), the check's
  coverage slot, empty once the route is covered (52 + its gap 8), and 45 px of the time's own slot
  that no text filled. That slot was sized in `ch` — 16 characters of "~h:mm:ss/h:mm:ss" at the
  width of a digit — while ":" and "/" in Inter are far narrower. It is now as wide as the
  program's widest readout, measured by the browser from the text itself (hidden `.alt` cells in
  a `.stable-width` cell: the run's "~", the program's form, the "+" where the time has an unknown
  end — one per figure since R237, below), so the timeline never moves while scrubbing or when a
  run starts. The
  coverage slot stays: it is 2 px over its widest form ("100 %" with its glyph). Letting it
  disappear once the check is done would give the timeline another 60 px but move the timeline's
  end at the check's end — asked of the operator, not done.
- **One time form per program** (operator: "00:00:00, so it is clear where the room goes"): every
  time of a program takes the form of its total (`fmtElapsedAs`) — "0:00:00/1:55:40" in the bar,
  the Sim tab's head and its Time column ("0:59:13" beside "1:39:21" — they used to mix "59:13"
  and "1:39:21"), and the Program tab's run clock. Under an hour, mm:ss as before.
- **Play and the Sim tab link as tall as the speed select**: 26 px beside 28 on the desktop (their
  sm padding); they take the bar's field height, `--control-h` (28 / 36 px) — in Btn.vue, since a
  dimmed button's class lands on its `.btnTip` wrapper. No smaller field class: one field height
  per density.
- **The gap in the × marks** the operator saw is one contact that lasts: × marks where a contact
  begins (a row of the Sim tab, a stop of ‹ ›), the red band how long it lasts. Unchanged.

Guards red at 21c5364c (`docs/reviews/scrub-polish.browser-red.txt`): the Sim tab has no speed;
Play and the link as tall as the select, live and dimmed, desktop and touch (touch already held);
a two-hour program — the time in its form in the bar, the tab and the Program tab.

**Codex R237, two findings, both fixed (R238):**

- **SP-01 — the slot grew 1 px at a run's start.** Its one hidden form was the TOTAL twice
  ("~1:56:00/1:56:00"), and tabular figures are one advance in the font but not on screen: hinting
  rounds them apart at 11 px (Chromium on Linux: "0", "1", "4", "6", "9" 8 px, the others 7), so
  "~0:00:00/1:56:00" was 1 px wider — the Sim tab's sizer row had already met this ("each digit
  in all its places"). Now the program's form once with EVERY figure ("~0:00:00/0:00:00"
  … "~9:99:99/9:99:99", ten hidden cells): advances add up (no kerning between figures — kerning
  and `calt` off change nothing), so the widest of the ten bounds every readout of that form,
  whichever figure a browser rounds widest. The slot no longer follows the total's own figures
  either: the entry move kept after the simulation and dropped at a run's start changed them.
- **SP-02 — Program and Sim in different forms across the hour.** The bar and the list took the
  form from the displayed track (the entry move included), the Program tab's clock from the
  estimate: 59:40 + a 50 s entry move read "0:00:00/1:00:30" in the bar and "00:00" on the clock.
  Now ONE form per publication: the bar's `timeForm`, the longest time the publication has shown —
  its estimate and every displayed track — published as `simView.timeForm` for the list and the
  clock. It only GROWS until the next publication: the entry track stays after the simulation and
  goes at a run's start, and the form flips with neither. It can grow once, when an entry move
  first carries the displayed time over the hour — the readout's total changes there anyway, and
  a mixed "00:00/1:00:30" is what the operator asked to end.

Guards red at 5f1e7c1c (`docs/reviews/scrub-polish.r238.browser-red.txt`): the slot and the
timeline from the simulation through its end to a run's start, unchanged to the pixel — short,
two hours, 30 h with an unknown end, and narrow at 150 % (each 1 px at the run's start, Codex's
numbers); a program near an hour with an entry move — one form in the bar, the Sim tab and the
Program tab, kept through the simulation's end and a run's start; `simRows.test.ts` the list's form.

**Codex R238: SP-01 closed; two rests of SP-02, both fixed (R239).** What counts toward the form is
the publication's OWN: (A) a new publication arrived while the last one's entry move still stood —
the sync time-form watch runs before the base watch drops it — so a 2 h program's entry held a
2 min program at "0:00:00/0:02:00"; an entry move now counts only when it was built from this
publication's track (`_entryBase`). (B) The track's end counted whatever its axis — on the distance
fallback (no `feed_tcum`) 4000 mm put the Program tab's clock in hours; a track's end counts only
when its axis is time, the estimate always. Guards red at 57a7877e
(`docs/reviews/scrub-polish.r239.browser-red.txt`): long → simulation → exit → short, the same file
with a new version and another file; a 4000 mm distance axis with a 120 s estimate.

**Operator, after R239: the coverage stays at 100 %** ("so it looks less empty — the same in the
Sim tab, where the bar should stay too"). The bar's slot no longer empties once the check is done:
it reads 100 %, plain (no glyph, no warn role), its title the summary's coverage words ("Collision
check: checked in full" / "checked to the end" / "start not checked"); the timeline keeps its
length — the slot never changed width. Only where the summary NAMES a coverage: no moving pair, or a
track that depends on the machine's position to its end ("Not checked", "Depends on the machine's
position"), checked nothing, and the bar's number has no words beside it — the slot stays empty
there. The Sim tab already kept its bar and "100 %" once done and is unchanged (its bar stands
beside the verdict's words). Guards red at af1efdd2 (`docs/reviews/scrub-coverage.browser-red.txt`):
the end of a check (the C2 states, the scrub-bar test), the merged result on the entry track (100 %,
never a rounded 99 %), and the states without coverage (`setCollisionStartDependent`, a test hook).

## 2026-10-31 — The machine's panel in the layout tests; the running line's highlight stands still (operator)

**The machine's panel.** The operator's panel is a Full HD touch screen in landscape on the LinuxCNC
PC, no scaling; the launcher opens the default browser in a window (`xdg-open`). Two viewports join
the layout sweeps: `touch-fullhd` 1920 × 1080 (full screen) and `touch-fullhd-window` 1920 × 940 (a
maximised window under a desktop panel and the browser's bars). Every per-viewport sweep in
`layout.spec` (control panels across states, side tabs, the probe grid, navigation, Abort's place,
the browsers, the strip states, the HUD column) passed at both before any change (28/28), the tool
dialog's geometry too; the tool edit dialog's two reference images are new. Seen on the renders,
not a defect of the sweep: the strip is wider than 1920 px — 29 px past it with three axes, 264 px
with XYZAC (the Tool section wholly), 426 px with the TWP gantry; it scrolls sideways by design.
Asked of the operator whether it should fit.

**The highlight stands still.** The operator, live: at dozens of lines a second the highlighted line
went up and down; other UIs keep the highlight in one place and scroll the program through — in
the Sim tab's list too. The cause: since 2026-09-30 the code glides (each packet's step over the
packet gap), but the highlight sat ON the running row, which a packet moves by its whole step at
once — down by up to five lines at three lines a packet, then glided back with the text (the same
wish the operator had said on 2026-09-30: "dass die Zeile stehen bleibt, aber das Programm
scrollt"). The highlight is now a band while the code glides, drawn where the text glides to — the
scroll's own glide in the rows' space — so it keeps its place on screen and the text scrolls
under it. The rule it replaces ("the highlight stays on the line that actually runs, no band
lagging the machine", 6c4d0c8c) becomes: the band is never ahead of the running line, at most one
packet gap (≤ 150 ms) behind [corrected after Codex R241 FH-03, below: no such bound — an interpolated display, never ahead, on the line once the last glide ends], and ON it whenever the packets pause — the running row's own highlight
takes over there with the same look; mid-glide it covers parts of two rows. Near the file's start
or end, where the scroll stops, the band glides from row to row. VP-I21 holds unchanged (the
running row in view in every frame; a step past the visible band moves the text, the band is
re-read from the new scroll). The Sim list does the same with its marked row (a band of the shown
or the next row's look, placed per frame without a render); a new marked row holds the band where
it stood until the list follows in the next frame, and a moved window shifts a glide under way with
the rows. Found on the way, not on any list: a Program tab hidden during a run showed the wrong part
of the code when it came back (the follow had no height there; 20 rows without the running one)
until the next line — a long move kept it so; the view's height is reactive now and the view that
comes back snaps to the followed row. Guards red at c2fa26ba (`docs/reviews/fixed-highlight.browser-red.txt`):
the code panel at 30 packets a second (the highlight's top moved 116 px; now ≤ 1, never ahead, the
running row at rest, the hidden tab), the Sim list at ×50 (33 px).

**Found by the gate, on no list: a quiet window dropped its spans.** The frontend gate at 99096fcf
failed one test outside this change — the run check's `span_col_copy` / `span_col_post` count
(VP188-02 step 0) — and `development` fails it too (5 of 6 single runs on d11c3d68; 791/791 in the
R240 gate the same day: timing). A `viewer.perf` row is sent only for a window with activity, and
activity was status frames, renders and presses — not the timed spans. The idle check after the
run starts in quiet mode (no status) with nothing to draw, so its span stayed in the accumulator:
booked under the window of the next activity, or never (the telemetry log of a failing run: four
`sweep_start`, three rows with one span each, nothing after the last start). The spans count as
activity now — they come only from real work (a check's request and post, a path reply, a load),
so an idle viewer stays silent. Red first: `viewerPerf.test.ts` "a window with spans alone is
reported in its own row" (`docs/reviews/fixed-highlight.perf-red.txt`); the browser test 8 of 8
after it.

**Codex R241: three findings, one more found on the way.** The perf spans and the Full HD
viewports were accepted; the highlight was not, yet:
- FH-01 — in an expanded subroutine the band never showed: `expansion` read the whole `subView`, so
  every sub line was a new expansion object and the reset watcher on it dropped the band. It reads
  the call now (name, call line, the sub's text): a new sub line is the same expansion, and the
  sub's text is split once instead of once per line.
- FH-02 — in a scaled view the band moved up to 5 px (2 M lines): the rows were placed from the
  scroll position the browser ROUNDED, the band from the glide's own, and one scroll px is ~3.8
  content px there. Rows and band are placed from one position now — the one the follow asked for
  while the element holds what it took for it; a scroll by hand is the element's own. Measured:
  0.02 px at scale 1 (Codex 0.97), 0.48 px at 2 M lines (4.78; the rest is the layout's own
  precision at ~6 M px). `offsetY` lost its clamp at 0, which placed the first ~76 lines of a
  scaled file off their mapping. The Sim list places its band by the position the list took too.
- FH-03 — "at most one packet gap behind" was no property: a glide starts where the band stands, so
  a glide not finished when the next packet comes carries its rest (4.02 lines at 3 lines a
  packet, Codex). The contract, as Codex put it: the line number and the row's `active` are the
  running line at once; the band is an interpolated display, never ahead of the running line, on
  it once the last glide ends; 150 ms is the longest a new glide is planned over, no age bound.
- Found while proving FH-01: on a sub's first line the reset watcher ran AFTER the follow (Vue
  orders no two watchers of one change) and stopped its glide at the visible band's edge — the row
  ~180 px off the middle until the next line. The follow and its glide now carry the rows they were
  made in (program + expansion), checked where they are read; the reset watcher is gone.
Guards (`layout.spec`): the stillness test for the file AND a scaled view (2 M lines, forwards and
backwards, centred to the px at rest), and "in an expanded subroutine the highlight stands still
too, and the main program takes it back" through the real path (attributed preview, `/subfile`,
the scrub slider). Red at 0e4deea9: 4.78 px scaled, no band in the sub
(`docs/reviews/fixed-highlight.r242-red.txt`).

**Codex R242: FH-01..FH-03 closed, FH-04.** The local computed for the expansion's name was called
`subName` — the name of GcodePanel's prop for the sub the run is in. A `<script setup>` binding
wins over a prop of the same name in the template, so the "in subroutine" hint read the
expansion's name, null without a known call line: a run in a sub whose call line the preview
could not attribute showed "0 / 4 (0 %)" and no word of the sub. Renamed `subViewName`; the hint
reads the prop again, call line known or not, the sub's source not needed. ESLint's
`vue/no-dupe-keys` is on and silent on that shape (it skips a binding whose initializer reads
`props`, taking it for an alias), so `propShadow.test.ts` scans every component: the props the
compiler resolved against every top-level setup binding; an alias of the prop itself
(`defineProps` / `withDefaults` / `toRefs(props)` destructured, `defineModel`) passes, KeyboardTab's
`kbConfig` draft is listed with its reason. Guards: `layout.spec` "a run in a subroutine names it
in the Program tab" with the call line unknown and known (red at e3f14379 for unknown,
`docs/reviews/fixed-highlight.r243-red.txt`), and the scan (red on the old name).


## 2026-11-01 — The running line snaps into place (operator: the Einrasten)

**Asked.** The operator, live: the highlight stands still now, "aber es scheint nicht mehr ganz
synchron mit den Codezeilen zu sein — wie machen das die anderen?" Read in their sources:
- AXIS (`/usr/bin/axis`, `set_current_line`): the text tag `executing` on the line of
  `stat.motion_line` (or `motion_id`), then `t.see(line + 2); t.see(line)` — Tk scrolls just enough
  to show the line with two lines below it (centred only from far away): the highlight walks down
  to the view's bottom and rides there while the text jumps line by line.
- gmoccapy (`gladevcp/hal_sourceview.py`, `highlight_line`): the source mark `motion` on the line,
  `scroll_to_mark(mark, 0, True, 0, 0.5)` — centred; GTK 3 animates it (`gtk_adjustment_animate_to_value`,
  200 ms ease-out cubic, `gtkscrolledwindow.c` `ANIMATION_DURATION`), the line from `motion_line`
  every 100 ms (`hal_glib` `CYCLE_TIME`): the mark jumps down with its line and glides back to the
  middle — our state before 2026-10-31.
- Probe Basic (QtPyVCP `GcodeTextEdit.setCurrentLine`): the cursor to the line, `centerCursor()`
  with `setCenterOnScroll(True)`, the line's ExtraSelection full width, no animation, `motion_line`
  every 100 ms (status plugin `cycle_time`): the highlight stands in the middle, the text jumps by
  whole lines.
In all three the highlight is the LINE's own, so it is always on the running line; none keeps it
still while the text moves smoothly. Ours did (a band over text gliding on with every packet), and
measured (desktop, `~/claude-work/follow/sync-measure.spec.ts`): on a row (≤ 1 px) in 20 % of the
frames at 1 line / 100 ms, 10 % at 3 lines / 33 ms, 3 % at 8 / 33 ms; behind the running line
0.6 / 2.4 / 5.5 lines (median). Offered: snap per line like Probe Basic, steps that snap into
place ("Einrasten", recommended), or as is; the operator: "versuchen wirs" (the cost asked first:
less than the glide — fewer frames move).

**Decided.** The text goes in STEPS (`codeGlide.ts`): 60 ms slowing into the line (ease-out cubic,
GTK's easing), at most one step per 100 ms — a line that comes sooner waits, the latest waiting
line is taken, at any pace (at speed the text goes on in steps of several lines). A first variant
let a line out of the view step at once, to keep Codex R52 VP-I21 / R81 VP-I41 literal for the
running row; measured, that was every packet at 3–8 lines a packet in the desktop view — the glide
went on as before exactly where the operator saw the lines out of step (at rest 5 %, on a row 21 %
at 80 ms steps). So VP-I21 / VP-I41 are restated to what they were about, the HIGHLIGHT: it is the
band while the text steps or a line waits, at its place on screen while the scroll is free, never
out of the view; the running row, its own look off meanwhile, may be past the view's edge until
the next step (≤ 100 ms). The clamp of a step's start into the running line's visible band went
with it (`visibleBand`). The contract of Codex R241 FH-03 (an interpolated display, no age bound)
is replaced: the band is never ahead of the running line, it covers a row whenever the text
rests, and the line it covers is at most `intervalMs + stepMs` behind the newest status the page
has (a planned display lag — not an age against the machine, and no bound while the page itself
stalls: Codex R244's wording). The line number and `active`
are the running line at once, as before. The same in the Sim tab's list. Measured on the branch
(desktop, three / eight lines a packet at 30 Hz): on a row in 55 % / 49 % of the frames (12 % /
2 % before), the covered line at most 148 / 140 ms old (send time to frame); one line per 100 ms:
65 % (20 %); the Sim list at ×50: 72 % (16 %). Guards: `layout.spec` "the code rests on a line
between steps" for both paces (on a row ≥ 30 %, the covered line ≤ 194 ms old, the highlight in
view in every frame), the glide test's even-pace assertions replaced by "the code rests between
steps" and its in-view phases measuring the highlight, the ×50 Sim test (on a row ≥ 30 %), the
×100 Sim test measuring the highlight (`docs/reviews/snap-highlight.red.txt`).

**Found on the way (the harness).** The touch viewports of the e2e fixtures set the `touch-device`
class by hand and never the touch state the code panel computes its rows from (`isTouchDevice`):
every touch-viewport test laid the code view's 23 px rows out under 32 px ones (the first
measurement of this round read 6 lines behind from it). Every fixture enters touch the app's own
way now — one synthetic first touch (`e2e/touchMode.ts`: the input state at once, the sizes when
the untrusted press has ended); `layout.spec` "the code view lays its rows out at the height it
draws them" (desktop and touch, red before: 6900 px of content for 300 rows of 32 px).

**Codex R244: the step rule and the touch fixtures accepted in principle; FH-05.** A step started
from a highlight that was not in view: the first follow after a stop (the followed row forgotten)
glided the new running row in from below the view — one frame out of it, 8 of 8 restarts in
Codex's probe — and after a scroll away the band began off screen (two frames). The removed
visible-band clamp had covered the first case. Now only a highlight IN VIEW is held or stepped
from; without one the new line snaps, its row the highlight at once — in the code panel and in the
Sim list (`holdHighlight` holds only a row in view). Guards red first: `layout.spec` "a follow with
no highlight in view snaps: after a stop, after a scroll away" (1 frame out per restart, 2 after
the scroll away; 0 after) and `sim-panel.viewer.spec` "the list scrolled away: the next marked row
snaps to the middle" (1 painted frame out; 0 after). The wording of the bound as Codex asked: a
display lag behind the newest status; the running row past the edge for the wait AND the step.

**Codex R245: FH-05 closed in the code view, the wording accepted; the rest in the Sim list.** A
row WAITING for its step held the band on the row before; scrolled away from that band by hand,
the next marked row kept it — `holdHighlight` checked the view only when it built a band, and
`followSoon` returned while the wait's timer ran — so the band stayed off screen until the old
timer (5/5 in Codex's probe). A held band out of view now ends with its wait and its step on the
next row, and the follow snaps. Guard red first: `sim-panel.viewer.spec` "a row waiting for its
step, the list scrolled away: the next row snaps" (3/3 trials one painted frame out; 0 after,
8/8 repeated). The earlier Sim guard is bound to the row the scrub went to (Codex saw one sample
of the row before counted as the new one).

**Codex R246: agreement** at `5f9fd3b9` (FH-01..FH-05 closed, the Einrasten accepted).

**The Sim list takes the running line's yellow (operator, after the look in the LAN sim: "sollen
wir bei der sim nicht das gleiche gelbe highlight nehmen wie beim programmlauf? dann ist es
einheitlich").** The Sim tab marked the position in the selection's look — the neutral selection
tint and an `--info` bar — while the code panel marks the same position (the running line, the
scrubbed one) in `--highlight`; during playback both show the same place in two looks. The marked
row is the position, not a pick: a tap on a row moves the simulation there. So the shown finding
takes the code line's fill and bar, the next one ahead the bar alone (its shape kept: it is ahead
of the position, not at it), the band while the list steps the same. ONE token, `--hl-position`
(`--highlight` at `--tint-active` over `--panel`), read by `.codeLine.active` / `.codeFollowBand`
and the Sim rows. The G-code reference keeps the selection's look for its marked entry: that is a
lookup's target, not the program's position. Guard red first: `contrast.spec` "the Sim tab marks
the position in the code panel's look, its text 4.5 : 1 on it" (five themes; red at `5f9fd3b9`:
the fill differs in every theme) — it also brings the Sim tab and the code panel's position line
into the reading-contrast scan, which never visited either (the full colour instead of the tint
fails it in every theme: 1.35–3.36 : 1).

**The code's mark column gets the tool change's ● (operator, the same look: "im programm werden ja
limit überschreitungen und kollisionen mit den jeweiligen symbolen angezeigt. wie schaut das mit
dem punkt für die werkzeugwechsel aus? … in der spalte im programmcode").** The code panel marked
▲ and × beside the line number, never the third timeline mark. A tool-change line now carries ●
and its number in `--mark-tool` — the lines of the timeline's tool-change targets (the wire's canon
M6 lines and the text's M6 / M600 / M601 lines the track places: ONE source, `toolMarks`,
published by the bar like `limitMarks`), so the code, the timeline and the Sim list name the same
changes. × wins the look over ▲ over ●; the glyph's name says every finding of the line
("Limit violation, collision, tool change"), the line's title adds the Sim list's words ("Tool
change → T3"). Guard red first: `layout.spec` "a code line names its findings with a glyph: ▲
limit, × collision, ● tool change, all named" (red at `2b7aa72f`: the tool line had no mark).

**Codex R247 FH-06: a name is no M word.** The position's yellow accepted; the ● in the code took
the shared text scan's false hits along: `viewer/toolChangeScan.ts` stripped comments only, so an
M6 / M600 / M601 inside a name in angle brackets — `#<m600_count> = 0`, `#<m6> = 1`,
`o<m6_remap> call` — was a tool change (a ● in the code, a row in the Sim list, a mark on the
timeline; the scan unchanged since 2026-09-12, the code panel only the newest reader). The scan now
strips every `<…>` name after the comments: in RS274NGC angle brackets only delimit a named
parameter or an O-word's name (comparisons are words: LT, GT). Two more defects of the same scan,
fixed in the same wave: a word that follows a number without a space was missed (`T13M600`,
`N20M6`, `X1.M601` — the left bound excluded a digit and a dot; a number ends where the next
word's letter starts), and a T word the text cannot evaluate (`T#<next>`, `T[#1 + 1]`) kept the T
before it — now the tool is unknown (0, "T?"), never that guess; the wire's number still wins
where it has one. The fix sits at the source; the code, the timeline and the Sim list keep
reading it. Guards red first: `toolChangeScan.test.ts` (Codex's three lines, an O-word name, a
name beside a real M6; the compact words; the unevaluable T) and `layout.spec` "a code line names
its findings" (line 16 `#<m600_count> = 0` no mark — red: "Tool change → T3" —, line 18 `T7M600`
a ● "Tool change → T7" — red: none; `docs/reviews/snap-highlight.fh06-red.txt`).

**The row ahead in the same look (operator 2026-11-02, after the look: "gut. ich dachte
ursprünglich aber mehr an ein durchgehendes highlight wie beim programmcode").** The Sim list gave
the fill only to a finding the simulation stands at; between findings — nearly all of playback —
the next one ahead carried the bar alone, so the list mostly showed a thin bar where the code
panel shows its full line. The row ahead and the band now take the shown row's fill and bar: one
highlight throughout. What told the two apart (the band's `shown` / `next` class, `bandKind`) is
gone with it. Guard red first: `contrast.spec` "the Sim tab marks the position …" now requires the
row ahead's fill and the band's to be the code line's and its text 4.5 : 1 on it (red in the five
themes: the row ahead transparent; `docs/reviews/snap-highlight.fill-red.txt`). This takes back
the bar-only shape Codex accepted in R247 as "Vorschau auf den nächsten Befund erkennbar" — the
operator chose one look over that distinction.

**Codex R249: FH-06 closed, the uniform highlight accepted; FH-07 — a T word apart from its
value.** The R248 fix reset the scan's tool only for `T#` / `T[`: after `T5`, `T+#<next> M600`,
`T+7 M600` and `TABS[-7] M600` still read "Tool change → T5" (code and Sim list), `T7.0` too, and
`T1 3` read T1 — LinuxCNC drops the spaces outside comments (T13) and reads the value as a real
(`read_t` → `read_integer_value` → `read_real_value`: a sign, a decimal, a function). The scan
now reads the line as LinuxCNC does — comments out, every space out, then the names — and
recognizes a T word apart from its value: a T that ends no name (ATAN, SQRT, EXISTS, GT, LT) and
begins no TAN function; every new one drops the T before it, and only a plain number (a plus
sign, a decimal point with zeros) names the tool — anything else is unknown ("T?"), never the T
before it. No full G-code evaluator: `T[7]` stays unknown. The wire's confirmed number still
wins. Guards red first: `toolChangeScan.test.ts` (Codex's classes, each also with the T on its
own line before M601; T+7, T7.0, T8., T1 3, T 0 9; and TAN / ATAN / SQRT / EXISTS / GT / LT are
no T words — green before, kept as the guard the space removal could break), Codex's scanner
probe unmodified (all eight forms unknown or right after), `layout.spec` "a code line names its
findings" (line 22 `T+9 M600` → T9, line 26 `TABS[-7] M601` → T?).

## 2026-11-02 · Test strategy step 2: what the UI sends against the gateway's schema

Codex R248–R251 agreed a test strategy (`docs/reviews/test-strategy.review.md`: round, merge and
live tiers; four guards). Step 2, the static contract (TS248-04): `commandShapes.test.ts` reads
the `WsCommand` union through the TypeScript checker and the gateway's `COMMAND_SCHEMA` /
`COMMAND_GATES` through Python and requires agreement. Building it found that the union was not
what goes out: `fire` (App's, `FireFn`, the composables' `fire` options) took `any`, so `home`,
`unhome`, `go_to_zero` and `run_macro` were sent without being in the union, and the three tool
commands were open (`[key: string]: any`). Every sender now takes `WsCommand` (the build then
broke at exactly those four sends), the union names them, and `save_tool` / `add_tool` /
`renumber_tool` share the closed `ToolFields`. The schema's drift the strategy was written for:
`renumber_tool` bounded a `new_number` nobody sends while `old_tool_number` had no bound — and a
renumber's `pocket` / `diameter` none (save and add bound them); it now bounds all four
(`test_command_policy.py`, red first). Each field sent without a bound is named with its reason,
each map with its contract, the two opaque values (`save_settings.data`, `client_diag.data`) with
where they are checked, `set_max_velocity` as server-only. Found and left OPEN, named in the
test: the multi-jogs' entries — the schema bounds only their count, and the homed handler passes
each entry's axis and velocity on without the single jog's bounds (LinuxCNC caps the velocity
itself); per-entry bounds need the motion buttons' live check (`twp_buttons_check.py`) and are
raised in the review. Red at development (4ad87515's union and schema): the four unsent-in-union
commands, the three open commands, the renumber drift
(`docs/reviews/test-tiers.shapes-red.txt`).
## 2026-11-02 · Probing: the glyphs in Firefox 159, the probe numbers in the var files

**Operator: "die probing svgs … werden nicht mehr angezeigt. nur 9 punkte" (Firefox 159 on the
Mac; Chrome showed them).** The probe grid (`.gridWrap`: `max-width: 294px; margin: 0 auto`, no
width) is shrink-to-fit — its width is its content's — and its content is each cell's glyph, an
SVG at `width: 100%`. Firefox 159 counts that percentage-sized SVG as zero in the grid's content
width (Firefox 150, Playwright's, and Chromium gave 80 px), so the grid fell to its cells' padding
and border: nine 10 px rounded buttons. Calibrate kept its glyphs — its pair has `width: 196px`.
Reproduced with the operator's version (stock Firefox 159.0 aarch64 under Playwright's
`moz-firefox` channel: every grid's SVG 0 × 0; Firefox 150: 80 × 80). Fix: the grid takes its
width from the pane (`width: 100%`, up to 286 px — what the glyphs gave it before: three 90 px cells and two gaps; the first gate run at the old 294 px cap failed the side-pane footprint sweep 18 times, the Angle tab 2.5–6.5 px past its fixed 360 px section — `probe-fixes.gate-frontend.run1.json`), never from its glyphs; in Firefox 159 every
grid's glyphs are 80 × 80 again (3 and 5 axes, desktop and Full HD touch). The test browsers do
not show the defect, so the guard models it: `layout.spec` "a probe grid's cells keep their size
whatever the glyph contributes" takes the glyphs out of the layout (open and dimmed, desktop and
Full HD touch) — red before the fix in Chromium (the cells 90 → 10 px), green after. No test had
looked at the glyphs at all.

**Operator: "Command: set_probe_vars: #3015 is not in this machine's var file — declare it there
to make it configurable".** Since W3 (2026-08-20) the gateway admits only var numbers the
machine's var file declares (the var file is the machine's statement of what persists). The probe
panel writes #3014–#3035 and #3050–#3059 — on a field change (`set_probe_vars`) and with every
probe (`mdi` `vars`, the same check) — and the three example var files declared nothing past
#3014: every probe on every example was refused (checked offline: `validate_payload("mdi", …)`
against the LAN sim's var file). It went unseen because the mock gateway does not check declared
numbers, the gateway's unit tests use made-up sets, and the live button check judges the probe
gate without running a probe. Fix: the example var files declare the probe numbers (the form's
fallback values, #3030 = 1 measure only, in LinuxCNC's ascending order); `probeVars.ts` is the ONE
map from the form to the numbers (`probeVarMap`, `PROBE_FALLBACK` moved there from `defaults.ts`
and from ProbePanel's copy); `probeVarFiles.test.ts` (node-side) requires every shipped var file to
declare every number the probe panel and the toolsetter write, in ascending order (red: 31 missing
in each of the three); `install_examples.py` adds the WebUI's numbers (#3000–#3999 only — never
LinuxCNC's offsets or G28/G30) an installed var file lacks, at the example's value, keeping its own
(`test_example_install.py`, red first; two upgrade tests that pinned a var file byte for byte now
pin its own lines kept). README names the numbers a machine's var file must declare. Not changed:
the W3 rule itself (a probe's own values could be admitted undeclared — a policy change, not
asked).

**2026-11-03, the calibration's axis (#3036).** The probe-click spec (test strategy step 2: each
send form held once, its `mdi` checked) found Calibrate sending #3036 — the axis choice (0 the
average of X and Y, 1 X, 2 Y) — added beside the map in `runCalProbe`; no var file declared it, so
every calibration was still refused after the fix above (and the R252 review did not see it: the
map was the ONE source only for what it held). Fix: `calibrationVarMap` = the map + #3036, the
panel's only way to build a calibration's numbers; `probeVarFiles.test.ts` takes its numbers (red:
3036 missing in each of the three var files); the examples declare `3036 0`, which
`install_examples.py` carries into an installed copy (#3000–#3999). The routines use other
numbers no var file declares (#3000–#3003 coolant, #3011/#3012, #3037–#3039 — written by
`update_programmable_coolant_params.ngc` and `tool_setter_param_update.ngc`, Codex R254): the
WebUI never SENDS them, so W3 refuses nothing; what counts for W3 is the `vars` the WebUI sends.

**PF-01 (Codex R254): 38 calls passed the number 3017 as the traverse feed.** In ten bundled
probe_basic routines (round and rect pockets, valleys, the two pocket calibrations) a call passed
`[3017]` — the NUMBER — where its neighbours pass `[#3017]`: the helper takes its fourth argument
as the traverse feed, so the retracts between the touches ran at F3017 whatever the setting. The
calibration fix above lets those calibrations reach the call. Fixed `[3017]` → `[#3017]` (exact
bracket match, 38 lines); `test_ngc_fixtures.py` `TestRoutineCallArguments`: no `o<…> call` in the
repository passes a WebUI var number (#3000–#3999) as a literal (red: the 38). ORIGINS.md notes
the change to the upstream files.

## 2026-11-03 — Test tiers: the selective round gate (Codex R248–R260)

**Operator (2026-11-02): "die tests dürfen nicht ewig dauern … ob immer alle tests ablaufen
müssen".** Measured: the full browser run is serial (54 min wall ≈ 54 min of test time, the mock
is shared by the whole chain), the eight collision unit files are 88 % of the unit CPU. Agreed
plan (R251): implementation rounds run a selected round gate, a merge the full run on the
integrated state, live checks before main. Built on feat/test-tiers and reviewed R256–R260:
`scripts/test_select/` (rule table, import-graph guard, transitive e2e graph, every disk read
declared and found by the TypeScript parser, the heavy group only when reached), the select and
gate Playwright configs (the full chain narrowed per project, own servers, no `.only`), the round
gate (the selector's guards first in every round, every listed test run exactly once, the chain
order, no PASS after a retry). The reviews found what the first versions missed: transitive
helpers, a second read hidden behind a known one (line-based, then whitespace, then mixed
imports and namespaces as values), the guards riding the backend run only, a focused test
passing every proof, a full run reusing a foreign server, a unit retry passing, the runner's own
crash leaving no record. Over the last 60 review rounds 38 would still have been full (App.vue
alone in 7); the browser time saved is ≈ 22 %, the heavy unit group most rounds. The next lever
is a mock per worker (the full run parallel; accepted R256 as the next package), then splitting
layout.spec; Replay, the pinned Firefox core and the probe live check stay owed.


## 2026-11-03 — The per-worker mock: the full browser run parallel on three workers (Codex R261–R264)

**Why.** The serial chain of nine Playwright projects existed for ONE reason: one mock gateway shared
by every spec (an axis set swapped, connections closed, a leak probe that needs a quiet renderer).
The full browser run took 54 min, one worker. Plan agreed R262 (PM261-01..04), implementation
reviewed R263, corrections agreed R264.

**What.** Every worker starts its OWN mock on its slot (`TEST_PARALLEL_INDEX`, port 4500 + slot;
`e2e/mockSlot.mjs`, `e2e/mockFixture.ts`): ready only at its own child's `MOCK-BOUND` line, an owner
registry per run and slot, a busy port waited for (5 s) only while the run's own predecessor on the
slot leaves, a foreign process never used or stopped. `ctl.ts` binds every spec's HTTP, `/ws` and
`/ctl` at import; without a slot the address is unbound — never a shared port. Before every test
`mockBaseline` (`e2e/test.ts`) confirms the baseline: no app socket of the test before, `reset`, the
WHOLE snapshot equal to the mock's first and a fresh app client's connect frames, read off the wire,
equal to its first. One project `e2e`, `fullyParallel: false`, `LCNC_E2E_WORKERS` (3). The gate
proves the run from the fixture's event log of THIS run (its own id in every event and in the
report's `config.metadata.run`, a fresh log): every result exactly one start/end pair on the worker
and slot the report names, on the mock that worker bound, inside its life (`proof.check_workers`,
line order, never the clock). `scripts/test_select/proof_harness.py` proves the isolation (two
workers at once, a shared mock as the counter-proof, file after file, a crashed worker's
replacement, the delayed handoff, a foreign server).

**Measured** (FULL, same tree, each its own unit): serial chain 3259 s browser, 2247 MB; 3 workers
1686 s (−48 %), 3547 MB; 2 workers 1978 s, 3042 MB. Three workers: 292 s faster than two for 505 MB
more peak; the leak checker (`viewer.spec`, `renderer.info`) stayed reliable beside the heavy
viewer specs (0/48), no separate serial run needed.

**What the parallel runs found.** Seven load races in six tests, none an isolation fault — reads
whose precondition was a fixed wait or a stale match, never stressed by the serial chain: a list
read mid-fill (its "complete" marker was the previous list's), a run position sent once after a
slow poll (the 400 ms auto-check fired first), a view read mid-turn, two hold tests whose 500 ms ran
on the loaded page's clock. Each reproduced red under CPU burners and fixed to a SIGNAL (the list's
last frame, the gateway's cadence, the top view standing still, `page.clock` with the finger down
through the hold time); the rule is in `docs/testing.md`. Codex R263 found two gaps of the new
structure: the reset kept a top-level key a test added (`tool_meta`) and the snapshot did not name
it; the worker proof accepted another run's event log. Both fixed with red-first guards (R264).

**Open.** The pinned Firefox core (step 6), splitting `layout.spec`, Replay (step 5), the probe live
check. More than three workers was not measured (6 cores, one SwiftShader renderer per worker).


## 2026-11-04 — Function inventory, step 1: the sources, their atoms, every function (Codex R265–R269)

The operator's examples (tool import, macro edit, toolsetter values, surface
compensation and its interpolation, the probe numbers) were random — "zuerst
diese Liste vervollständigen und dann die Lücken schließen, in vernünftigem
Rahmen". Codex R265 brainstormed it; R267–R269 agreed four contracts:

1. **Sources (FI265-01).** Complete with respect to the named sources and the
   recognised forms — one adapter per source family, its forms declared, an
   empty adapter an error. An unresolved site keeps the inventory incomplete
   even with an explanation; an exclusion is its own bound class; a family
   whose members are not derived is named (`variantsOpen`). Counted at
   98beef82 with parsers, not greps: keyboard 21, gamepad 12, 74 commands,
   31 HTTP routes, the INI read in seven forms (my first grep missed
   `find('DISPLAY', 'TOOL_LIBRARY_DIR')`; Codex found the `findall`s, the
   wrappers and the handed-on read function; the build found `_kini` and the
   read on the call `linuxcnc.ini(…).find`).
2. **Measurement (FI265-02)**, step 5: the R251 origin by connection, browser
   HTTP classified per request (a server contact only when single and proven;
   redirect hops unknown), route projections for variants, never a query value.
3. **Statements (FI265-03):** named statements per function, evidence kinds
   inventoried / triggered / checked / counter-probe / native, results from the
   run artifacts, displays as a catalog of visible promises.
4. **Native tier (FI265-04):** one orchestrator, a disposable copy (own tree,
   paths, settings, a real `node_modules` copy, write targets checked by inode),
   the return to the LAN sim its own status; the operator took over the sim for
   manual runs and asked for high feed (2026-11-03) — no timer.

Step 1 (this): 1147 atoms in 17 sources, 55 functions and 4 system contracts,
every atom owned once, the first statements with their evidence; the table
`docs/inventory/funktionen.md` for the operator's review before any gap is
touched. Found while building: the probe calibration routines
(`runCalProbe('…')`) were missed silently by a first routine adapter, and the
launcher pattern skipped a quoted argument instead of reporting it — both now
forms with counter-cases. The first gap package is the compensation
(Codex R265: the send result ignored, unknown shown as OFF / Cubic).

The operator's look (2026-11-04): nothing missing at first sight; added from
it — the kinematics mode as its own function and an "applies to" (Machine /
TCP / Plane or a profile) on every statement, a second view by place (the
tabs, the 3D view, the settings, the strip), and a multi-client statement with
its gap: several clients fetching the preview after a load, measured with
protocol clients (each browser's simulation runs on its own device, not in the
gateway — browsers on the VM would trip the heartbeat by the VM's own load).
The view by place showed the mode and the frame "without a control": the
strip's ChoiceGroups act through `:act`, which no event scan sees —
`controlScan`'s `components` option makes the instance the control, a spelling
the scan does not read (kebab-case) is unresolved.

Codex R270 (findings FI-I01..06, all closed with his counter-cases): the INI
adapter now binds receivers per scope and classifies every factory call and
every use of a bound name (read, load, a registered wrapper or consumer, a
truth test — anything else unresolved); a registered wrapper's body is exempt
only for its own parametric read; `_g30_ini` is a registered factory
function. Every table `macro:` and every `runCalProbe(…)` is resolved or
reported one by one; a worker `send` is a relay only on its two proven paths
(`msg.payload` in `case "send"`, the queue only that clause fills); the
catalog components are read in both spellings with a written-against-found
count. Every routine is bound to its shipped file (an M-code through its
remap; every remap to its ngc file or Python function) — removing
`probe_cal_round_boss.ngc` turns the guard red. F-PROBE.S2 now names the
var-declaration tests of all profiles (a parametric title lists its
instances); every statement names its scope (a mode, a profile, "alle" or
"offen"). `controlScan.ts` / `controlInventory.ts` are test-only: unit-only
rule, and a runtime walk from `main.ts`, `App.vue` and every worker their
creators start, with no cut, must reach neither (`graph.reached_from`).

Codex R271 (rests closed): a registered factory function is checked at the
same boundary as a factory (a direct read resolves; an attribute target, a
return or a callback is unresolved); calibration calls are read by the parser
from the template's expressions (`controlScan.templateExpressions`), every
mention counted; a relay or frame needs the ONE `const` of its name, a queue
push exactly `msg.payload`. FI-I07: the graph's edge pattern now reads every
spelling (`import{x}from"./y"`), and `scripts/test_select/importscan.mjs` proves
it on TypeScript's parser file by file — a missed edge fails, an excess must
be a type position's `import("./x").T`, `require()` and a computed `import()`
are refused; the guard's file set is the rule's own glob list
(`TEST_ONLY_GLOBS`), so a new runtime file under `inventory/` fails too.

Codex R272 (two rests closed): a frame's or relay's binding is the one AT the
send — the nearest enclosing block, case clause or file that declares the
name; a parameter, a loop head, a catch clause or two declarations bind
nothing proven, an inner function's or a left block's `const` is never
reached. The graph reads every source type the build compiles
(`graph.SOURCE_EXT` = `tsconfig.app.json` include: `.ts`, `.tsx`, `.vue`; a
guard holds the two equal and finds no other script type in `src`), so a
`.tsx` file reached from the app is scanned and fails the test-only guard.

Codex R273: the binding at the send is the TypeScript checker's own symbol,
in a program over the worker's text alone (no lib, no import resolution, no
disk) — only its one declaration as a `const` of a plain name with an
initializer is a proven value; a binding pattern, a function-wide `var`, a
`let`, a parameter, a catch or loop binding are unresolved.

## 2026-11-04 — Function inventory: statements for the machine functions (Codex R275)

111 statements over 41 functions, each bound to a test read for what it
checks — Codex read all 79 first ones against their bodies and found the words
wider than the rules (arm "any write", the G59 reservation without the TWP
condition, the buttons' hold for the Space key too), evidence carrying part of
a statement (a mutation that removed the Plane G54 refusal kept both linked
tests green), and machine actions not yet said (shutdown, sim trip, tool
edits, home all, spindle fwd/rev, TWP capture's result, reload/unload,
unload). Each now says its rule; a partial proof is split, the rest an open
statement with the layer that would see the break; the table's short list
names 34 open statements and the 18 functions without machine effect.

The disconnect contract (FI-I11), as it is: a client's leaving cancels the
gateway's handling of its in-flight command (a write begun ends first; a
command LinuxCNC took is not taken back) and drops its queue; an ARMED
client's leaving also attempts the jog stop (`_jog_stop_for_client`: every
joint the gateway booked as jogging — gateway-wide, not that client's own —
machine enabled, nothing while AUTO runs; R276); an armed client's heartbeat
timeout disarms it and attempts the same stop; neither aborts a running
program — armed is authorization, not a dead-man, and the HAL chain owns
motion abort. CLAUDE.md's safety layers said "jog_stop + abort" for both —
corrected, with README's "stops all motion". The integration proof (leaving
and timeout with a running program and a second client) stays open.

## 2026-11-04 — Surface compensation shows and answers what is true (the function inventory's first gap package)

Codex R265 named it the first gap package; the inventory's F-COMP S1–S3 were
open. What the red-first tests found against development f0070ec7:

- **Gateway.** `set_compensation` sent `bool(msg.get("enable", False))`: no
  value switched compensation OFF, `"yes"` switched it ON; `set_compensation_method`
  sent Cubic for a missing method; both answered `ok` whatever `_hal_send`
  said. Now a missing value sends nothing ("Compensation not sent — on or off
  missing", "Method not sent — none given") and `_compensation_reply` answers
  by the delivery: written → ok, nothing written → "Compensation not sent —
  try again", unclear → "Compensation unclear — check the display". Ok is the
  delivery; the pin's state is the status's to show.
- **Display.** An unread `eoffset_enabled` read OFF (`!!`), an unread method
  Cubic (`?? 2`); a clicked method checked itself before the status took it
  (the native radio). Now ON / OFF / "—", and the method is a manual
  `ChoiceGroup` — the strip's pattern for machine choices: checked is the
  reported state, a request pending until the status shows it, "Not
  confirmed" after 5 s.

Owed: the native effect (F-COMP S4: on/off and the three methods on a known
non-flat surface) in the native tier.

## 2026-11-05 — The merge gate of the statements and the compensation (Codex R279)

Three runs on `integ/statements-comp`, two FAIL kept. Each failure was a test
that waited a fixed time instead of reading a signal: `bake-hold` waited 700
and 900 ms for the viewer's re-bake (300 ms) and re-check (400 ms) debounce
timers — under three workers that ran short. The spec now takes each timer's
firing count before the change and waits until that timer fired
(`__viewerDiag.getDebounceFired`, read-only); a change that schedules no
re-check — nothing left to check — waits on its bake and reads
`checkTimerPending` false. Under four CPU burners: 2/2 red at that negative
before, 54/54 after.

The Sim tab's FH-05 test failed once with one frame of 25 out of view. A
first fix dropped samples whose marked row changed after their frame — and
Codex showed it dropped a PAINTED miss (R279 FI-I16): a marked row changed
inside an animation frame (the scrub's play) was followed only in the NEXT
frame, so that frame showed the new row out of view. The list now snaps at
once, before the paint, when the marked row alone changed and no highlight in
view is held (new rows still wait for the frame: their layout, plan 3.6); the
test runs the scrub in a task and inside a frame — the frame variant red 3/3
on the old list. A follow already planned for the next frame is taken over
the same way (Codex R280: the held band scrolled away and a further row came
before that frame — the planned follow kept the snap off; red 3/3 before). The code panel follows synchronously in its watcher: not
affected.

A round whose change selects the full browser run is no merge gate: it left
out the eight heavy unit files (FI-I17). `round_gate.py --merge` runs every
heavy file, the backend and the whole browser run, `kind: "merge"`.

## 2026-11-04 — Function inventory: the browser gaps, what the controls send

Nine open statements bound to tests that press the control the operator
presses: the override sliders and their 100 % buttons, Flood / Mist and
M01 / /BD (the value sent against the REPORTED state; the switch shows the
status, never the click), the spindle's Fwd / Rev on a hold and ± (standing
they move the preselection and send nothing), Home All on a hold, Unload in
both tool-change modes, the surface scan with a value the server holds, every
bound jog key on XYZAC (the axis is its place in the axis list: C is 4) and
every gamepad action under its screen control's gate. A tap on a hold sends
nothing. Each new guard was made red once: a mutation of the key's axis index,
the gamepad's Home All gate; the ± test was red against the product.

Found and fixed: the spindle's ± buttons had no accessible name (a glyph
only) — named "Increase / Decrease spindle speed". A probe over every side
tab in the three profiles found no other visible button without a name.
Found and left open, each an open statement: Home per axis sends the axis
PLACE as the joint and reads `homed_joints` there — right where joint =
place (every shipped config, B = j[4] and C = j[5] on the TWP kinematics too),
wrong on a gantry: it needs an axis → joint map from the gateway (F-HOME
S2b). The gateway runs a command whose value is missing with a default
(24 `finite_*(msg.get(…, default))`, 9 `bool(msg.get(…))`: `home` without
`joint` homes all, `"false"` turns M01 on); the WebUI always sends the field
(`commandShapes.test.ts`), the hardening against other senders is a gateway
package of its own (SYS-CONN S5; F-COMP S3 was the first case).

The evidence binder now treats vitest's own placeholders (`$field`, `%s`) as
a parametric title like `${…}`: such a title needs its instances.

## 2026-11-05 — The native stage, build step 1: the vertical slice (plan Codex R282–R285)

The orchestrator and everything it stands on, built offline; no native run yet
(it waits for the operator's look and development). One heavy lock serializes
the gates, perf_matrix, the load repro and the native stage. The run tree is a
worktree of the tested commit with a REAL node_modules copy (a hard-link copy
shares inodes, and the build writes `node_modules/.tmp`); the copy is
installed with `--nc-files` / `--macro-dir` RELATIVE (the TWP SUBROUTINE_PATH
has 9 bytes left of 255) and `--confine` (every write in the run, links
followed, refused before the first one). The target check moved to
`test_support/live_target.py` (no linuxcnc import); `check_copy` compares the
copy with the template rendered with the same options — no exempted key. The
HAL starts `hal_reader.py`, `hal_watchdog.py`, `compensation.py` by name, and
`~/.local/bin` links them into the MAIN checkout: the run's unit gets
`PATH=<run>/bin` with links to the run tree's, checked before and after the
start. The restore records the LAN instance, hashes the operator's files AFTER
the stop (the instance writes its own state as it stops) and proves units,
`/ready`, a new instance, its INI, the tree's HEAD and a keepalive client on
the new gateway — three outcomes; the isolation is its own verdict, the LAN
comes back either way.

Found while building, for its own package: a PROGRAM_PREFIX naming a missing
folder makes the gateway fall back to `~/linuxcnc/nc_files` and create it
silently (`gateway.py` `_nc_files_dir`) — the run's target check refuses a
missing folder, and the isolation hash shows `~/linuxcnc/nc_files` untouched.

Codex R286 (FI-I18–I23), closed before any run: the installed `linuxcnc`
script puts `~/.local/bin` first when PATH holds no ".local/bin" — the run's
bin is `<run>/.local/bin` and the pre-check uses the PATH the launcher's own
rule builds (`live_target.linuxcnc_path`, read from the script, an unknown
rule refused); the process proof adds the toolsetter feed, the interpreters
and the gateway's open log files. The run's OWN resources (test unit, tree)
are on disk in `state.json` before each exists, and the restore — from
`finally` and from ExecStopPost under the heavy lock — ends them first (the VM
runs one LinuxCNC), proves a NEW instance owned by the restored unit, the
recorded keepalive by its connection, and binds its outcome in `restore.json`:
a later restore recognises that return and keeps its isolation verdict, an
unproven isolation stays unknown and fails the verdict. The installer's
temporary files are created exclusively (a link at a temporary name is never
followed), a mutable file sharing its inode is named, the run folder is new.
A home case needs its completion, a jog its known values and a fresh anchor
(the first status frame after the jog_stop reply, at most 0.1 s later).

Codex R287, the rests: a unit NAME intended is no unit owned — one name per
run (`native-sim-<run>`), and the state records the unit as the run's only
after its start, with the InvocationID that start gave; only that
incarnation is stopped, the wait is for the recorded test instance (pid and
start) alone — the returned LAN instance never satisfied "no LinuxCNC at
all", and a second ending blocked on it —, the tree goes only after that
end. The isolation is compared once, before the LAN runs again, and kept in
the state, so a partial return (the LAN up, the keepalive not) resumes; a
repeat restore proves every current point again. The keepalive's heartbeat
is its pongs (the local keepalive writes a beat file per pong) on a TCP pair
whose server end the returned gateway holds — a connection alone, or another
counted client, is none. The jog's travel from the reply is bracketed by the
status frames before and after it: within the bound PASS, beyond FAIL,
between incomplete; an unreadable interpreter is named.

Codex R288, the rests: a start whose ownership was never written (killed
between systemd-run and the record) is resolved against the unit itself —
this run's folder and INI make it the run's, anything else stays unresolved
and keeps the tree and the LAN back; the restore writes its phases and the
isolation proof to state.json BEFORE the LAN runs again; the local keepalive
decodes the gateway's MessagePack pongs. Status frames carry their RECEIPT
time, not their capture time: a frame received before the jog_stop reply was
captured before it (an upper bound of the travel from the reply), one
received after it may not have been — so the frames decide PASS (upper bound
within the bound) or a proven wrong direction, everything else stays
incomplete. The servo-sampled measurement (Q288-1) comes under its own
contract later; until then an incomplete jog is honest.

Codex R289, the rests: not active is not ended. systemd's `is-active` says no
to activating, deactivating and reloading (measured: a unit in its stop is
`deactivating`, its cgroup still holds its processes), so the ending reads
the unit in ONE query (`unit_status`: load and active state, the
InvocationID — a failed unit keeps it —, command, folder, the pids of its
cgroup tree) and tells existence, the running incarnation, a transition and
a failed query apart: an unread unit is unresolved and releases nothing; a
unit that still runs is stopped only when it is the run's; the instance
found here is written to state.json BEFORE the stop, so a restore after an
abort during the stop waits for exactly it; only the confirmed end — the
unit gone or inactive / failed with an empty cgroup, and the recorded
instance gone — releases the tree and the LAN start. The jog: the whole
collected course decides — frames arrive in capture order, so a step back
anywhere is a reversal, and motion after the standstill is no stop: both
FAIL; the distance from the first frame after the reply is reported as
`first_after_mm`, no bound.

Codex R290, the rests: every KNOWN value is evidence — a frame with one
unknown value is no stop anchor, but its known position or velocity still
contradicts a standstill; and the direction tolerance is fixed against the
FURTHEST point reached, not the previous frame, so small steps back never add
up unseen. One pass names the earliest contradiction; the upper bound runs to
the furthest point (never the net distance); an unknown position before the
standstill leaves the course unshown (incomplete).

Native stage step 2a (built after R291, offline; the run still owed): Z
probing, M600, the M6 hold and the override lock as the plan R283–R285
fixed them. The client confirms nothing: every routine runs under the M6
helper with the changes it declares (allowed, in order, not required); a
routine's end is the interpreter seen busy, then idle, AND its effect seen
on any frame (the probe's own M50 P0 — a late frame from between the vars'
MDIs and the call would otherwise end it); a counter-probe (a planted wrong
plate or #3102) passes only when its evaluation refuses it. Parameters with
no status field (#5070, #5063) come back through a tagged DEBUG line, read
again when a skipped status tick lost it. The case ids are literal tables —
the binder finds a native evidence's title in native_run.py. The statements
F-HOME.S2c, F-JOG.S5/S5b, F-PROBE.S3, F-TOOLCHANGE.S2, F-OVERRIDE.S2/S2b/S2c,
F-TOOLMEASURE.S5/S6b are rewritten as the plan agreed and bound to their
cases. Owed and named: the feed-override plateau (STAT at 50 Hz) and the
retract path (servo sampling, Q288-1) — no build step owns them yet; Run
from line waits for its contract.

Codex R292, step 2a: the hold judges the frames RECEIVED (a cursor over the
client's frames in receipt order, each once — a re-read of the status cache
is no observation; a stretch with no frame leaves the hold unobserved,
incomplete, never contradicted); the end check sees every frame, the busy
ones while M6 waits too, only the return waits for no change pending; the
override's measuring phase is the motion's (locked from the first locked
frame through the last frame with motion before the completion), and the
2 s after the completion are waited for — a window not observed to its end
is incomplete; a counter-probe holds only on its own valid run (the probe
plant re-judges a measurement that passed against the true plate; the
#3102 counter is its own run, clean, applied as measured, deviating by
exactly |planted| − |true|); every evaluator judges a part as soon as its
own values are known, an error of kind 1/11 from the routine is a FAIL.
Run from line (FI292-01): built next as step 2b — the request names the
loaded file, version, source, G54/G21; `running` is a start message, the
witness is a motion of line L itself with its tool, offset and the spindle
SET value; the start point (no lowering in the safe-Z stage) waits for the
servo measurement, step 2c, together with the override plateau and the
retract path.

Native stage step 2b (built after R292, offline; the run owed): run from
line as FI292-01 corrected the contract. The run writes its program into
the copy's nc_files, loads it with load_file and waits for the published
origin whose source is its OWN hash of what it wrote; ONE auto_run as the
UI sends it (file, version, source, line 7, pre_tool T1 with the toolsetter
values, the spindle's set value, entry X100 Y100 in G54/G21, safe Z). The
witness is the first frame of the program itself (AUTO, call_level 0 — a
remap numbers its own file) moving after `running`: its line is 7, with T1,
the applied offset = the table's measured length = L0 ± 0.002, the spindle
forward at its set value; line 7 holds the axis it does not move and ends
where its next line does not move; the program ends where it ends. "No
earlier line" is said of the received frames only. The start point fails
on an observed contradiction (Z lowered in the safe-Z stage, XY below the
safe height, the entry missed) and is otherwise incomplete until step 2c.
The L+1 counter re-judges the same witness. F-RFL.S3 is bound to the four.

Codex R293, the rests: every end of the M6 helper says its cause
(contradiction, refused, unobserved) and the hold step's row follows it — a
gap is incomplete there too, only an observed violation or a refusal is a
FAIL (the run still ends). A release before the completion needs a PROVEN
standstill (its frame and every one after it to the completion known
still); unread motion leaves it incomplete. The release window counts as
seen only with frames through it at most WINDOW_GAP_S = 0.3 s apart (the
idle poll, 5 Hz, plus one late tick); a frame after a gap is no coverage.
The #3102 counter predicts from ITS base — the length the first measurement
left, the sim's physical length — never from L0, which stays for the reset.

Codex R294: the release window is covered only by frames that SAY the lock
(an unread value is a gap). Run from line: an end point needs its own state
proof — the entry where the machine STOOD (the last known standstill before
the program moves, never a moving last frame of the phase), line L's end
only on the frames of L + 1 (the line that holds those axes; a later line
proves nothing), a missed witness of L incomplete (an observed EARLIER line
stays a contradiction); positions per axis (a known wrong axis is never
hidden by an unread one, an axis never read is no proof); the attempt's
errors (kind 1/11) and a failed phase reach the rows — a failed phase ends
the attempt at once, and every path (a failure, a helper's end) keeps its
rows, the history and the errors before the instance goes down.

Codex R295: the entry's proof is the LAST frame received up to the next
phase (the phase times ride the same stream), at a known standstill — a
standstill followed by motion, or a frame of the started program, is none;
already standing at the entry needs no observed move. The program's end is
the completion the step confirmed (idle AND in position), never a first
idle frame. Each path check needs only its own axes (a known Z below the
safe height is seen with X unread). From the auto_run on the attempt has ONE
outcome — the gateway's refusal (known, "auto_run refused:") apart from a
missing reply or a lost transport (unobserved), the M6 helper's cause, an
observed error of kind 1/11 or a failed phase (ending the attempt once
idle, no program witness waited for) — carried into the line's row before
its counter, with the history and the errors on every path.

Codex R296: the gateway sends its LAST run-from-line phase, so a short phase
may never be received — the stages (safe Z, the entry move) run as MDI and
only their MDI frames are theirs: a frame of the started program (AUTO) at
or before a skipped phase's boundary never reaches the height or the entry
check, a frame of unknown mode is no proof. Every negative phase counts
(`ok: false`, named or not — flag_clear_failed was missing). The client
types its ends at its boundary: Refused (the gateway answered ok: false),
NoReply, TransportLost (the library's ConnectionClosed, an OSError, a closed
reader) — a programming error stays itself; only Refused is a refusal, at
the auto_run and at the M6 confirmation alike, which is never repeated.

Codex R297: the entry's proof is the ACTUAL last frame of the positioning
window — chosen first, then judged: an MDI frame at a known standstill is
the proof, the program's frame or one of unknown mode there leaves it
unproven, and no earlier MDI standstill takes its place (filtering before
the choice brought exactly that fallback back). An earlier wrong standstill
followed by the program's boundary frame proves no wrong end point.

Native stage step 2c (built after R301, offline; the run owed): the servo
measurement as the plan R299–R301 agreed. A sampler loaded into the TEST
instance at run time (the copy unchanged, every halcmd change reported)
records the joints' pos-fb and vel-cmd, program-line, in-position and a
mark the run sets; `stdbuf -oL halsampler -t` is read with receipt times.
ONE halcmd gate owns the measurement: no change while a section is open.
Each attempt is a section between its own marks — the start awaited before
the trigger, the end read after the post window; any flaw (no end mark, a
number gap, a non-finite value, enable, overruns, the FIFO at its depth,
the effective period) is incomplete. Time only by receipt. The jog's servo
rows keep the whole contract (≥ 5 mm in its sign, the upper bound from the
last sample received before the reply, the FIRST confirmed standstill as
the fixed reference received within 0.5 s, nothing after it); the override
plateau's two runs are two sections, the speed from adjacent samples; the
retract path's phases and its XY-first counter. F-JOG.S5, F-OVERRIDE.S2 and
F-GOTO.S1c are bound to these rows; the run-from-line attempt's servo stream
is recorded for 2c-b.

Codex R302, step 2c: the retract path is checked to the END of its section
(after X/Y arrived they stay on the target, Z stays up for an up target and
never below a G30 target's Z — a later return mends nothing), each check
with only its own known axes. A dead reader and a foreign mark BETWEEN the
marks are flaws of the section. Each section's audit — case, attempt,
marks, number bounds, integrity incl. the servo thread read at both ends,
the HAL commands — goes into report["servo_sections"], its raw samples into
servo-<case>.jsonl; the setup reads the channels' wiring back from the
sampler's own pins. A section whose END fails keeps the rows measured so far
(the gate closes on every path) and ends the run after them. With the servo
measurement the status-frame jog rows are informational: their missing
proof never holds back the servo proof, a contradiction still counts.

Codex R303: the retract path is judged sample by sample on KNOWN values
only — no phase it is merely assumed to be in (an unknown transition is
unproven, never a failure): X/Y off their start and off the target with Z
known down, Z known down on an up target, after the PROVEN arrival (the one
remembered fact) X/Y off the target or Z under a G30 target's Z. An unread
position on the path leaves it incomplete. A section whose end cannot be
read still comes back — the values it could not read unknown and named,
its audit and samples kept — and the periods READ at both ends are checked
against the INI. Writing the samples may fail: named, the rows kept. Every
step forms its CURRENT case's row from the section before a failing end
ends the run.

Codex R304: after the PROVEN arrival at an up target the known Z alone
decides — a descent there is a FAIL with X or Y unread in that frame, as
the G30 branch already judged it; a merely assumed arrival stays unproven.

## 2026-11-05 — M600's return: the call's X/Y at the top of travel, Z stays up (operator, Codex R306 Q306-1)

With "Return to start position" (`#3106 = 1`, every M600 runs in mode 1 through
`m600.ngc`) the bundled `tool_touch_off.ngc` stored the new length, applied its
G43 and then put the new tool's TIP back at the Z it had taken under the OLD
tool's offset (`#5422` at -20-). From near the top of travel with a longer tool
that needs the spindle nose above Z0 — LinuxCNC refuses the queued move ("Linear
move on line 596 would exceed Z's positive limit"), and because it refuses when
the block is queued, the drive-free `G53 G1 Z0` before it never ran: the
routine ended with the spindle down at the setter. Measured live on a 3-axis
copy (`~/claude-work/m600_top_experiment.py`, 2026-11-05): T3 22 mm at G53 Z0 →
T4 73 mm FAIL, spindle at −103.8; T4 → T3 from the top PASS; unload (ends on
G30 = the top) → T4 FAIL. The same class was met on the XYZAC sim on
2026-09-27 and answered there by switching `#3106` off in that template only;
the 3-axis template kept 1. (The March investigation, 5115b4b0, was another
error: an intermittent NEGATIVE-limit refusal during the probe search, answered
by clamping the travel; its cause was never confirmed.) The operator's machine
has `#3106 = 0` and never ran the return.

**Decision (operator):** the return goes to the X/Y where M600 was called, at
the top of travel; Z stays up. Every descent after the measurement is the
program's — the rule run from line already has ("Z descends from safe height
per the program's own words"). The length offset is not touched by this: the
routine stores and applies it before the return, with `#3106` 0 or 1. Codex's
named halt ("length stored, return not possible") was not taken: a return that
can always be reached needs no halt, and a routine that never descends on its
own with a NEW tool cannot carry a wrong measurement into the work. The
upstream author's return (the full call position) is given up for Z.

**Changes:** `tool_touch_off.ngc` -20- saves X/Y only, -210- keeps the one
`G1 X Y` (after the drive-free `G53 G1 Z0`); the preview canon hands the saved
state to ONE return move (`_pos_return = 1`); `MARKED_POS_ROUTINES` holds the
new sha256 only — an old copy elsewhere now reads as unmarked (conservative),
never modelled with the wrong number of return moves. The Toolsetter form's
help, CLAUDE.md / README's `#3106` rows, the bundled manual's rows and the XYZAC
README say it. Guards: the preview of `T2 M600` from G53 Z0 with no tool (80 mm,
`MAX_LIMIT` 50) had a Z violation at line 596 and now none, ending at the top
(`m600_top_longer`); `m600_known` / `m600_result` / `e_m600_return` end at the
top under the new offset (each value derived in its test). The XYZAC corpus's
M600 runs with `#3106 = 0` — no truth changes. Owed: the live proof on the
fixed routine (the experiment again: A and C must complete at the call's X/Y,
joint Z 0) and a permanent from-the-top case in the native stage.

## 2026-11-05 — Native stage 2c-b: the run-from-line start point from the servo stream (Codex R309–R310)

`motion.program-line` is the executing trajectory segment's line (run 9,
G64): an MDI line shows 0, a routine its own file lines, the program its
lines. It carries no file or phase, and with blending a line number does not
separate the axes (Codex R309, tp.c 2.9.4). So:
- the samples are attributed through the TEXTS' line sets — the bundled
  routine's motion lines and its wrapper's (`servo_cases.motion_lines`, from
  the run tree; 28 lines 211…601, the wrapper none) and the program's 1…N,
  checked disjoint — never by a receipt time;
- the test program carries `G61.1` on line 7 itself (exact stop, modal;
  a skipped line would not set it), so each line's axes are its own;
- `eval_rfl_start_servo`: FAIL on a moving program line before L anywhere in
  the attempt (a later routine line never cuts it, R310), a descent in the
  entry against the highest Z known before it, L starting off the entry X/Y
  or below the safe height, motion after the FIRST confirmed rest at the
  entry (the anchor, 10 samples), L moving Y or Z; incomplete for line sets
  that meet, no L, no anchor, an unattributed motion, a routine line after
  the program began, a section problem, the self-check (L+1 only Y, L+2 only
  Z) — never over a FAIL. A counter re-judges it against the entry planted
  1 mm off in X. The zero region after the routine includes its run-out; it
  is not the routine's exact end.
Run 9's G64 stream: the start checks out (start at 100/100/0, the anchor at
n 345445), the self-check fails at line 8's blend — incomplete, as R309
predicted. F-RFL.S3 binds the start point and its counter; the native run
with G61.1 is owed.

**Run 10 and Codex R311 (2026-11-06).** The native run with G61.1
(20261105T232301, 672ba228): the start point PASS, its counter refused; under
G61.1 the line switch leaves at most 0.000286 mm of the previous axis
(under STILL_POS). R311's corrections: the descent starts at the routine's
LAST known Z — the first step out of it counts, also as small steps that add
up; an unread Z there is no proven step (FI-I40). No routine sample before L
leaves the boundary unproven — only the rules that need none (an earlier
program line, L's start, L's own axes) can fail, else incomplete (FI-I41).
The routine and its wrapper are read only as the CHECKED texts
(`ROUTINE_TEXTS`: path → sha256; the routine's is MARKED_POS_ROUTINES'): a
changed, a missing or an unreadable one maps nothing — a modal axis word the
narrow scan would miss cannot slip in (FI-I42); the row names the sources
and the program's hash. Run 10's stored stream re-judged with the corrected
evaluator: PASS, the counter refused.

## 2026-11-05 — The toolsetter's values reach the interpreter at every program start (P2, Codex R306–R309)

**What was wrong (live, 2026-11-05, a 3-axis copy):** the toolsetter section
saved while the machine was off never reached the interpreter — the form
pushed only at the save's confirmation and only when ready, then forgot it —
and Cycle Start carries no toolsetter values: a program's M600 measured
against the interpreter's old `#3102` (49.995 mm instead of 49.0), the form
showing the new one. Besides: `set_probe_vars` wrote the parameter file
before its MDI, and the mode switch's synch saved the interpreter's older
value over it (a read right after showed −179 for −180); `get_probe_vars`
read that file unconfirmed.

**The contract (Codex R308 FI308-01..03, R309 FI308-04):**
- ONE source: the server's confirmed `toolsetter` section of the current INI,
  judged in the gateway by the form's rule (`toolsetter_rules.py`, held to
  `toolsetterSetup.ts` by one contract file and tests on both sides).
- Every program start from idle (Cycle Start, the first step, `auto_run`
  direct and run from line) applies it first — its own condition, whatever
  the skip flag. Not set up: no sync, said. Every key already booked
  applied/read with the section's number: nothing written (no booking change,
  no re-parse — the booking is the evidence; another writer of the
  interpreter is not seen, a named limit). A chunk not taken: the start is
  refused. MDI, a macro, a tool change, a paused step and a resume never sync.
- One basis per start: chosen once, bound by a digest of the section and the
  INI (never the store's global counter) to every write up to AUTO; run from
  line refuses dialog values that are not that section before anything is
  written, and its background sequence re-binds before its AUTO switch and
  its AUTO write (R311 FI-I38: the switch had no admit).
- `_apply_probe_vars`: the interpreter first (per chunk, booked as before),
  then the file with ONLY the taken keys and their sent numbers (6
  decimals, rounded as the form's toFixed(6) rounds — an exact binary tie
  away from zero; %.6f rounds it to even, and the form showed "not yet in
  the machine" for a value it held, R311 FI-I39); nothing taken, nothing
  written; a file failure after the
  take-over leaves it standing. Replies name `mdi_set`, `applied_keys`,
  `persisted` (no `file_saved`).
- The form's machine line is projected from the section and the gateway's
  booking (`toolsetter_booking`, per connection, first frame and changes):
  applied or read and equal — confirmed; confirmed, some differ — saved, not
  yet in the machine; missing / unknown / only assumed — not confirmed (n of
  23); not set up — no sync; no booking yet — not known. Never from a reply.

**Protocol change:** `get_probe_vars` is removed (handler, policy, the
TypeScript command form, the contract tests, the README, the inventory). An
old caller gets "Unknown cmd". No WebUI caller used it; the native stage reads
the interpreter by a tagged DEBUG line.

**Consequence, named:** a start that changes the booking (a section changed
since the last sync) bumps the toolsetter version — a run of a program that
calls the routine then starts with its toolsetter basis open (the preview
predicted the M600 with the old values; the run check names it). A stable
machine (booking applied or read back with the section's numbers) writes
nothing and stays verified. The preview's M600 prediction still uses the
booking, not the saved section — a follow-up, not built.

## 2026-11-06 — Native stage step 3: the latch, a client that goes away, many clients (Codex R313–R316)

**The servo stream's own time.** The sampler gets, after its mark, the
heartbeat chain (`oneshot.0.out`, `webui-hb-latch.fault-out`,
`oneshot.0.in`) and `motion.servo.last-period` (`servo_time.py`). A sample
number is no time; the controller's periods are: C_k ≤ S_k ≤ C_(k+1) gives
an edge gap's bounds (upper Σ lp_i..j+1, lower Σ lp_i+2..j−1) and a lower
duration (Σ lp_a+2..b). The clock is ns of CLOCK_MONOTONIC only on the
checked binary (`rtapi_app` sha256 1a4bb954…, linuxcnc-uspace
1:2.9.4-2+deb13u1); no u32 wrap is proven from the run's own receipt and
mark times (0 ≤ recv − t0 − Σ lp < 2³²). Three verdicts: upper ≤ limit
PASS, lower > limit FAIL, else incomplete — an upper bound over the limit
is no proof of an overrun (R315).

**The latch** (F-ESTOP S4/S4b), the main run's LAST step: the test
instance's gateway stopped (its identity on disk first, `trip.py`) past the
0.5 s budget; in the outage section fault-out TRUE in the very sample
oneshot.0.out fell, the heartbeat back while it stays latched, the E-Stop
Reset before the acknowledgement refused; only the run's own proven trip is
acknowledged, the recovery judged in its own section. Every recorded stop is
continued as itself only — also by `restore_lan` (ExecStopPost) before the
test instance ends. The delayed order (webui-hb-latch before oneshot.0) is a
run of its own (`--variant latch-delayed`): exactly one cycle late, never a
production PASS.

**A client goes away** (SYS-CONN.S4): a helper client in its own process,
bound to its client id by a resume hello with a fresh session
(`session.resume_denied_no_match`); after the gateway's OWN event for that
id (ws.disconnect / safety.hb_stall_disarmed) is read, the mark W; from W
the program runs on ≥ 2 s (lower bound), X travels, no trip, the remaining
client sees it running. **Many clients** (SYS-CONN.S1): 4 and 8 unarmed
clients fetch /preview at once after a 40 MB load; every heartbeat gap
touching the window is judged against 250 ms.

**Found on the way (live).** Every earlier native run left sampler.0's
stream segment behind (key 0x48534130, nattch 0); the next loadrt attached
it while the size matched and failed — rtapi_app gone — when step 3's wider
stream asked for more. The setup now removes a left-over segment nothing
is attached to (an attached one is another sampler: refused), the run's end
unloads the sampler. The gateway answers `safety_trip_ack` without a cmd
(the client waited 30 s); a write right after an abort meets the start
claim (the helper asks again, like `_when_free`).

## 2026-11-06 — Package G1: guards for eight inventory gaps, four defects found on the way (Codex R321–R322)

**The tool table keeps every field.** `parse_tool_table` read only T P X Y Z
D and the writer dropped X/Y: a save of T1 rewrote T2 without its X/Y. The
parser now reads every field of a LinuxCNC tool line (X Y Z A B C U V W, D,
I J Q), the writer writes back each field the record holds (Z and D always),
and a value keeps its decimals (`_num`: fixed format when it equals the
value, else the shortest exact form). The contract is VALUE equality: format
and order of the file may change; an untouched record keeps every value, its
comment and its metadata in `tool_library.json`; the touched record changes
exactly the sent fields; the table reloads once (`test_tool_edit_contract.py`).
**Renumber changes only the number:** `renumber_tool` used to set an unsent
pocket to the new tool number; it keeps it now (the WebUI always sends one).

**Sim-Trip is one sequence in one thread** (`_sim_trip_sequence`): the reset
follows EVERY attempted set — also a timeout after the pin went TRUE — with
at most two tries of 2 s; the reply names the outcome apart ("reset
delivered" / "probe-in may still be TRUE"); the handler owns the thread to
its end through any number of cancels (`_thread_to_end`), so no late "1"
follows the final "0", and a cancelled run's outcome goes to the trace
(`sim_trip.outcome`). The HAL pulse in the sim stays a native gap (S2b).

**The trip banner waits for the gateway.** `acknowledgeSafetyTrip` cleared
the trip locally before the send; a send that never arrived hid a trip the
gateway still held until its next status. The click now only sends; the
first status without `safety_trip` takes the banner away. Whether the
message center should record a trip is open (F-TRIP.S1c; the gateway traces
`safety.tripped` and `safety.trip_acknowledged`).

**Extracted to be tested where they act:** `_hb_stalled` (the 3 s budget,
`>` on monotonic time — exactly 3 s is not a stall) is what the status loop
disarms through; `gateway_util.preview_file_changed` is the poller's file
edge (an in-place edit of the same path is an edge by its mtime). The
routine map's numbers are checked against `tool_touch_off.ngc`'s own reads
both ways (`test_toolsetter_routine_map.py`). Every guard was shown red on a
mutant of what it guards.

**After Codex R323 (FI-I50–I53).** The tool line is read as LinuxCNC 2.9.4
reads it (`tooldata_read_entry`, libtooldata.so.0, disassembled — the
source is not on the machine): fields separated by spaces in ANY order, the
letter in either case, T/P/Q integers, the rest reals; LinuxCNC skips a
whole line with a field it does not know. `P5 T2 …` used to be skipped and an
edit of T1 wrote the table back without T2 (ok: true). A line the reader does
not read exactly — an unknown or repeated letter, a tab inside, junk after
the number, no T or P — is skipped for the display like LinuxCNC skips it,
and stops every tool edit before anything is written (strict read,
`_tool_table_for_edit`, the reply names the line); Q is written as the
integer LinuxCNC reads. The table guard runs the real reload helper and reads
the file at the controller's `load_tool_table` (once, after the write); its
expectations are literals, not the product parser's reading. The reload is
held through the poller itself (a WebSocket session against the app, the
test never publishes). The routine check reads the code as LinuxCNC does
(comments out, every space and tab out — `# 3107` is #3107) and fails on a
parameter form it does not know. The trip and its acknowledgement are held
on the trace along the poller and the reader (`test_trip_trace.py`); whether
the message center records them is the operator's question (Q323-1).

**After R324.** The operator decided Q323-1: the message center records a
trip and its CONFIRMED acknowledgement once each. Each trip carries an id
(gateway epoch + number); the acknowledgement rides every frame after it as
`safety_trip_acked: {id}` — a trip's mere absence is no acknowledgement (a
restarted gateway drops its trip too) — and the client keys both entries by
the id (kept on the entry across a reload). FI-I54: an integer field also
reads as a whole decimal (`Q+3.000000`, what this branch's earlier writer
wrote) and is written back as `Q3`; a fraction still refuses — LinuxCNC
would cut it. The heartbeat session runs at the real 3 s budget: a 1 s
budget flaked when one loaded status tick took ~0.8 s.

## 2026-11-06 — Package G2: the surface scan and the compensation on a curved sim workpiece (operator Q282-2, Codex R326)

**Decision.** The operator answered Q282-2 "alles jetzt": the scan's points
(F-SURFACE.S2), the override lock during it (F-OVERRIDE.S2c) and the
compensation methods at known points of a non-flat surface (F-COMP.S4) in
one package. The 3-axis sim gets a WORKPIECE: the second instance of
`sim_toolsetter` (`count=2`), its height wired from a chain of stock realtime
components (`sum2` ×5, `mult2` ×2) computing a tilted paraboloid from the
joint X/Y — no change to the component, because the installed module is
system-wide and `sudo` asks for a password (Q326-2: accepted). Order in the
servo thread: the motion controller, the chain, instance 1, instance 0 — the
manual trip passes through both in the same period in every profile.

**Why curved.** On the flat plate every point has the same Z: a swapped X/Y
or a misplaced point would not show, and the three methods agree. On the
paraboloid each point has its own value and at the test point Q (538, 550),
a quarter along the edge (534,550)–(550,550), nearest / linear / cubic give
4.586 / 4.939 / 5.070 mm, the surface 5.054.

**Checks.** The scan file: exactly the 25 nodes in the routine's snake, each
on the literal surface ± 0.005. The map's reload (the grid version advances
after DONE). The override locked through the scan INCLUDING its return
(FI326-01: the routine freed it before its last two moves — `M50 P1` now
after them). Each method at Q equals its reference from the RECORDED points
(compensation.py's path written out: rounding, the 1-mm grid, its node,
scipy griddata, the counts) ± 0.002, and independently: nearest = the nearer
node, linear = 0.75/0.25 of the edge's nodes (an axis-parallel grid edge is in
every Delaunay triangulation), cubic ≥ 0.05 from linear and closer to the
surface than linear (Q326-1: both — an analytic "cubic" passes the
inequalities and misses the reference by 0.0157). ON holds the tip 12 mm
above the workpiece at the centre node, OFF drains to 0; after an XY move
with compensation on the settled offset is the new node's value
(`comp-after-xy` — FI326-02: end points prove no following DURING a move,
so none is claimed). The fixture is read from the running HAL before a
probe moves: every signal's writer and readers, the thread order, the
constants equal to the literal, instance 1 fed L 50 and enabled, no fade.

## 2026-11-07 — The toolsetter form's line names the LinuxCNC parameters (operator, at the look of feat/g2-surface)

At the look the operator asked what "In the machine" means and proposed naming
the parameters ("parameters written to LinuxCNC var or so"). Agreed wording,
with two corrections to the proposal so the text holds in every case:
- not "var": the measurement reads the INTERPRETER's parameters; LinuxCNC
  writes the var file only at its next synch, so right after a write the file
  can still hold the old values;
- not "written" for the confirmed state: a read-back that finds equal values
  confirms too, and nothing was written then.

The texts: "LinuxCNC parameters hold these values — confirmed" · "Saved — not
yet in the LinuxCNC parameters; a program start or measurement writes them"
(the agreed "the next program start" shortened to stay within the line's 90
characters) · "LinuxCNC parameters not confirmed (n of 23) — the next program
start writes them" · "LinuxCNC parameters not known yet"; the setup note
"… nothing is written to the LinuxCNC parameters". A "?" beside the line:
"#3004–#3013 and #3100–#3115 — the values the measurement (M600) reads." The
projection (`toolsetterMachineState`) is unchanged; `role="status"` moved to
the text so the help is not part of what is announced.

## 2026-11-07 — Every "?" looks the same: the glyph a mask over its box, the circle on its text's capitals (operator, at the look)

The operator saw the new toolsetter line's "?" sit differently from Touch X's
and the glyph "sometimes slightly left in its circle" and asked whether that is
held anywhere. It was not: the help-look sweep (`feedback-channels.spec`)
holds colour, gap and a lift of ±1.5 px against the line box — not the glyph
in its circle, not the capitals.

**Measured** (all 127 icons of the sweep, Chromium and Firefox, DPR 1 and 2;
pixels: drawn / glyph transparent / icon hidden):
- the text glyph's offset in its circle spread 0.5–1.5 px with the icon's
  fractional position (Chromium DPR 1: 0 or −1 px horizontally; DPR 2 always
  left by 0.2–0.7): the box snaps to device pixels, the glyph apart from it.
  The font is not the cause (Inter's "?" bearings differ by 0.09 px at 10 px).
- inline icons sat 1.0–1.1 px (Chromium) / 1.7–2.2 px (Firefox) below their
  text's capitals: `vertical-align: middle` centres on the x-height; a flex
  row beside a label centres on the line (= the capitals for Inter).

**Changed:**
- The "?" is Inter Bold's outline (wght 700) as a MASK over the icon's whole
  border box (`::after`, `--help-glyph`: one viewBox per density, so the glyph
  keeps the text glyph's size — 10 px in 13, 11 px in 16 on touch). A child
  SVG still snapped apart (1 px vertically), a centred smaller tile still at
  exact half-pixel positions (8 of 127); the box-sized tile lands with the
  circle: spread 0.02–0.05 px (Chromium 1/2, Firefox 1), 0.25 px in Firefox
  DPR 2 (Firefox draws the mask at the fractional position and snaps the
  border — half a device pixel, the floor without drawing the circle too).
  Forced colours: `ButtonText` (a masked background would be painted Canvas).
- An inline "?" centres on its line's capitals: `display: inline-block`
  (baseline = its bottom in every engine; an inline-flex's synthesized
  baseline differed in Firefox) and `vertical-align: calc(0.5cap − size/2)`,
  the icon inheriting its text's font.
- The toolsetter line follows the existing rule (frontend-modules: a text
  ending in a "?" is a `.textWithHelp` flex row) — inline it could also break
  onto a line of its own.

**Held:** `help-icons.spec` (UI_SWEEP), DPR 1 and 2: the glyph's centroid
offset spreads ≤ 0.1 px over all icons; every circle within 0.5 px of its
text's capitals' middle (the engine's own baseline and cap height: an empty
`1cap` inline-block after the last character; flex rows measured −0.02…+0.36).
Red against the old CSS: glyph spreads 1.02 / 0.53 (x), 1.53 / 0.89 (y), the
table head's "?" 1.0 px low (and the inline toolsetter line 1.08). The
contrast sweep reads each icon's colour like a text (the "?" is no text node
any more). The drawn position against the text keeps the engine's own
rounding (up to one device pixel), which no CSS removes.

## 2026-11-07 — The loaded tool's mark centred on its T button (operator, at the look)

"The green dot does not sit centred in the row — beside the T… button the
heights do not match." Measured: the mark (`.inSpindle`, inline with
`vertical-align: middle` beside the T button) sat 1.5 px below the button's
middle in layout, 1.5–2.0 px drawn — the button sits on the line's baseline,
the mark on the x-height. Now the two are one `.row-tight` (its gap replaces
the mark's margin): 0 px in layout, ±0.01 px drawn, desktop DPR 1 and 2 and
touch, in a one-line and a wrapped row. `tool-marker.spec` (TOOLS) holds it
(red at 5bdfdde3: 1.5 px). No other inline mark is aligned that way (the
toggles sit in flex rows; `.dataTable` cells keep `vertical-align: middle`
for the cell).

## 2026-11-07 — The install probe in the merge gate (package I; operator, plan Codex R329)

The operator: "a test for the installation script: on a merge to development,
it is guaranteed that the installation of LCNC Suite runs through cleanly and
automatically." Scope decided by the operator: before THIS merge; local, in the
merge gate; the two realtime components compiled only (no sudoers line); a
clean-machine container is not in scope.

**install.sh** — no test ran it; the gates installed through
`install_examples.py` only. Now: `--yes` (no question; without it and without
a terminal a finite stop with the reason — an OPEN unanswered input made the
old script wait), `--no-root` (never sudo: missing system packages stop it;
the components `halcompile --compile` in a temp folder, the system's module
must exist, the script says it was NOT installed), `npm ci` + `npm run build`
(an install is ready to start; the README's build step is gone), a failed
gateway import is fatal (was a warning), every profile of the catalog must
exist (config_sync_check passes a missing folder), and a FRESH install's
drift fails (Q329-2; an upgrade keeps warning — local edits are the
operator's; the checker's exit 2 is an error).

**The probe** (`scripts/install_probe.py`, `test_support/install_cases.py`,
`install_restore.py`, `install_probe_browser.mjs`) — the native stage's
take-over and restore, with: a CLONE of the commit removed as a folder of the
run (FI329-04: `git worktree remove` refuses a clone and blocked the return);
a NEW child environment, nothing inherited (FI329-02: an inherited
LCNC_LOG_DIR beat the sandbox HOME); the protection record of the operator's
home (`.local/bin`, `linuxcnc`, `.npm`, `.cache/pip`, git config) by names,
types, LINK TARGETS and contents (the old record skipped links — a bent
launcher link hashed the same); the native target and confinement checks on
the REAL installer's result before LinuxCNC starts; the safety chain proven
POSITIVELY (FI329-01: no banner is no proof — `evaluate_safety_chain`
answers None for an unknown reader): the probe's own unarmed client past the
grace (no banner, reader fresh, no trip, the reader's values shown), the
trace's `hal.admitted` / `reader.connected` admitted for THIS gateway's pid,
the latch FALSE and the heartbeat oneshot TRUE by halcmd; a browser starting
the built UI against that production gateway (FI329-03: the page alone
passes with its entry module missing or answered by the SPA fallback).
Finite deadlines (installer 1800 s, start 180 s, browser 180 s, the gate
3000 s — past it the unit is stopped and its ExecStopPost restores). The gate
holds the heavy lock until the unit ENDED (ActiveState inactive/failed, not
"deactivating"), restore included: the probe runs `--under-gate`, its
restore `--no-lock`.

**Live:** the old install.sh (a61337c3) in the probe: FAIL after 32 s at
`sudo halcompile` ("a terminal is required"), the LAN returned complete,
isolation [], the clone removed. A first attempt refused itself before any
step: the unit was read from /proc/self/cgroup's FIRST `.service`
(user@1000.service) — now the last (`unit_of`, guarded).

**Codex R330–R331 (the same day).** FI-I59: each gate call its own run folder
and id, the gate's commit passed down; PASS only with that run's report.
FI-I60: the probe runs after the gate's heavy section and takes the heavy
lock itself; a run that stopped the LAN instance OWES its return —
`heavy_lock.owe(run)` before the stop, `settle(run)` after a return that is
not `not_returned`; while the marker stands every other taker that gets the
flock releases it and waits on, only the run's restore (`owed_by`) may hold
it (a killed probe lost the flock and a waiting gate took it before the
ExecStopPost restore, whose 600 s then ran out — R331 rest A, proven with
real processes now). Every systemctl call of the gate's wait has a deadline
(R331 rest B). FI-I61: the browser must show the instance's boot E-Stop as
"Reset E-Stop" — a status the app applied, not viewer_init alone. FI-I62:
the run's tree is the run's by the RUN FOLDER's identity, in pre.json before
the stop (a clone abort right after mkdir left a folder no proof covered).
A test's child process once wrote its marker beside the REAL lock (it did not
inherit the test's lock path): the fixtures now fail a test that leaves one.

**Codex R332 (the same evening).** A1: the run's own `finally` settled the
owed return; a gate waiting at a normal run's end took the lock before the
run's ExecStopPost restore — whose record the merge gate demands — and that
restore timed out. Now only the final restore (restore_lan.main, the unit's
ExecStopPost) settles, and records how (`owed`). A2: repro-load.sh took the
lock with a bare `flock`, blind to the marker; heavy_lock.py now has a
command line (`--who --wait -- <command>`: the lock taken as heavy_lock()
does, the command exec'd holding its descriptor) and the script runs itself
under it — with an owed marker it waits, naming it, and starts nothing; a
repository guard finds no other file that names the heavy lock and locks.
A3: only a marker confirmed ABSENT frees the lock; an unreadable one, one
that is no JSON or names no run keeps every taker out, the restore included,
and settle leaves it ("unreadable: …").


## 2026-11-07 — Device profiles: the machine's settings and each device's (settings split package 1; operator, plan Codex R334–R337)

The operator: settings that change only the look belong to the device, every
setting that influences the machine stays on the server; features can be
switched off; above all the simulation runs only on the devices that want
it, not on the machine PC's panel. Agreed with Codex over R334–R337, the
classification shown to the operator and accepted ("das passt").

- **Classes.** MACHINE (one value for every client, saved only armed):
  `machine`, `toolsetter`, `probe`, `keyboard`, `gamepad`, `mdi`, `macros`
  (only the earlier MDI-line macros, kept as stored). DEVICE (this browser's
  own profile, saved without arm): `display`, `viewer`, `panels`, `camera`,
  `macroBar` (OP3: the bar moved out of `macros`) and `simulation`. Not
  stored: tab choices, search, dialogs, drafts, scrub position, `simMode`.
- **A device** is a browser profile per origin (OP1): a secret token (32 hex
  digits from `crypto.getRandomValues`, localStorage; the gateway keeps its
  sha256) and a separate public id. Every NEW device starts from the
  template with the simulation OFF — no panel detection (loopback decides
  nothing). A private window or cleared data is a new device.
- **Binding.** The connection's FIRST hello binds it (`device_token`); its
  first `settings_init` comes with the hello's reply — no settings before;
  never swapped inside a connection (a later hello naming another token is
  refused and traced). `GET /settings` reads the token's view and never
  makes a profile. Two tabs' first starts converge through the `storage`
  event (no `navigator.locks` on LAN HTTP); a rebind is a NEW connection,
  unarmed, unsaved changes dropped visibly. An observed storage failure
  leaves the tab unbound: the template's view, no device saves, said so.
- **Rights**, decided in the store's lock on every path (WS, HTTP, beacon):
  the own device's sections, name and reset — no arm; another device's
  simulation, name, reset and delete — an armed writer; a machine section —
  armed. A connected device is never deleted. NOTHING removes a profile on
  its own (R336/R337: a 60 s clean-up of "provisional" profiles would have
  lost a short first visit's confirmed settings); race leftovers stay
  listed ("never changed") until deleted by hand.
- **Revisions.** Every save names the revision its change was made on
  (`base_rev`); a section another writer changed since is refused as stale
  WITH its current state, shown at once, never retried — the old panel tab
  cannot switch back what a laptop switched off. A writer's own chained
  save (its next change before the reply to its first) passes.
- **Schema 2** per INI: the machine sections stay where schema 1 had them
  (an older gateway still reads them); `_v2` holds the template (made once
  from the schema-1 display sections and the macro bar), the devices and
  the revisions. A read never writes; the first write stores it.
- **Gone:** the whole-INI reset (`DELETE /settings`, `resetAllDefaults` —
  no control used it); `macros.bar` as a machine setting.

Package 2 (the simulation per device) ships in the SAME merge: a new device
must already compute nothing on the day it gets a profile.

## 2026-11-07 — The simulation per device (settings split package 2; operator, plan Codex R335 SS334-03/04)

The operator's most important point: the simulation is heavy and runs only
on the devices that want it — never by itself on the machine PC's panel.

- `simulationOn` = the SERVER's confirmed `simulation` section of this
  device: false before the server's settings arrived, false on every new
  device (OP1), false while a switch to on is only this tab's draft.
- **Off** — at load or later, from another device too: every collision
  start returns at its choke point (`runCollisionCheck`, `_colPostSide`,
  `continueCollisionCheck`, `runEntryCheck`, `_colScheduleAuto`,
  `_startRunCheck`), so a late reply, a reconnect, an offset or tool change,
  a new parse or a run starts nothing; `_simulationOff` ends the timers,
  TERMINATES the collision worker (a cancel kept the shard pool and the
  resident BVH model alive), drops a terminated worker's late word and
  clears every result, mark and tint. No timeline (ScrubBar `v-if`), no Sim
  tab (App's tab list — a shown one gives way to Program). Nothing says
  "0 collisions": the check is simply not there; Settings › Devices names
  the switch.
- **On**: a fresh check of the current program on the current basis; the
  simulation MODE is still entered by hand.
- **What stays** on every device: the toolpath and its preview worker, the
  machine model, and what the program's track shows that is not the
  simulation — the run's line, the run check's hint and the code panel's
  tool-change and soft-limit marks. They were made INSIDE ScrubBar.vue
  (found while planning this package: unmounting the bar would have taken
  the live run line with it); they are `viewer/runDisplay.ts` now, run by
  ThreeViewer once, and the bar only reads them (SS334-04: no invisible
  timeline).
- Tests: `simulation-off.viewer.spec.ts`; the e2e mock is ONE bound device
  with the simulation ON (its fixture default) and serves `/settings`.

**Codex R338 (implementation review, 2026-11-08).** Five findings, fixed:
SS-I01 a save into ANOTHER device's profile answered through the generic
reply path into this tab's own settings (its revision, and a stale answer's
state — another device's simulation "on" switched this one's on): replies
now move the tab's settings only for its own saves, recorded by request id,
and every reply names its target (`section`, `device`). SS-I02 a rebind
kept the old binding's settings, arm and connection key acting until the new
connection answered: the old binding ends at once (a new generation, no
save, no simulation, no arm), a replaced worker's late word is dropped, and
the bootstrap answer counts only for the token still held. SS-I03 an older
stale answer overwrote a newer snapshot or a newer draft: refused unless it
is not older, and a newer change of the section stays. SS-I04 the binding
landed after the store's lock — a delete in the gap left a bound connection
without a profile: the store claims the binding under its lock
(`bind(..., claim)`). SS-I05 the Sim tab going with the focus in it left the
focus on body, where the next arrow jogged: TabPanel hands it to the
navigation; the tab list follows the switch only once no press is moved by
it (`heldThroughPress`). Rests: a rename counts as a change ("never
changed"); a stored token whose profile was removed is told so once.

**Codex R339 (2026-11-08).** Rests and two new findings, fixed: SS-I02 a
PLAIN close ended only the connection, not the device binding — now every
close drops what was not saved and invalidates the settings until the next
connection's settings_init (the same profile or another: another gateway,
another machine configuration); the device list takes an answer only for its
latest read of the current binding. SS-I05 the TIMELINE's controls are not
in the tab list: a focus there now goes to the side pane's navigation, and
the timeline leaves through `simShown` — held through a press, while the
work stops at once. SS-I06 a profile the gateway made for a stored token is
no proof of a removal (profiles are per INI): said neutrally ("A new device
profile was made for this browser in this machine configuration — its
simulation is off"), BESIDE the device's own controls. SS-I07 the load
report re-evaluated from its raw data: status windows by their own span,
cadence and age apart, CPU over the check alone, the observed sample gaps
named.

**Codex R340 (2026-11-08).** SS-I02, SS-I06, SS-I07 and the focus return
closed. Last rest: the timeline still standing under a press (simShown) let
Play or the Sim switch START the mode the device switch had just ended —
`enterSim` now asks `simulationOn` itself (every way in: the switch, Play, a
finding's jump from the Sim tab), and the controls that would start it are
closed while the bar stands, same place, same size ("Simulation off on this
device"). `simShown` decides only whether the place stays; `simulationOn`
whether anything may begin.

**Codex R341 (2026-11-08).** The re-entry closed; one regression: closing
the held Play (its explained wrapper replaces the button) dropped its focus
before the bar left, so the hand-over at the bar's end found it on body. The
focus a closing control of the bar held now comes to the side pane's
navigation at the SWITCH; a focus on an open control of the bar (the link,
the speed) waits for the bar; a focus set elsewhere stays.

## 2026-11-08 — Switchable suite functions (settings split package 3; operator OP2, plan Codex R335–R337)

Packages 1+2 merged into development on the operator's go (c036935f, with
the CI fix); package 3 built on top. Off = the suite's OPERATING function:
its tabs, buttons and settings leave the UI, the gateway refuses its jobs
and routes, free MDI and programs stay (the named exception).

- **One section, six switches** — `features` (machine, protected): probing,
  toolsetter, surfaceMap, camera, macros, gamepad; no section = every one on
  (an install keeps working as before). Settings › Features edits them.
- **The routines became jobs** (R336): `probe_run`, `surface_scan_run`,
  `tool_measure`, `tool_unload_measure` instead of a page-built `mdi` with
  `vars`; `set_params {purpose}` instead of `set_probe_vars`. The toolsetter's
  jobs take the SERVER's confirmed section (P2's basis), never the page's
  values — one source for a measurement and a program start. Each job's
  switch is checked at the dispatch and at every write.
- **Decided while building** (named to Codex in R343):
  - the gamepad marker is `via: "gamepad"`, not R336's `source` —
    `auto_run.source` is the program text's fingerprint; one key, one meaning
    in the closed `WsCommand` union;
  - `mdi` keeps its `vars` as the generic parameter path (the native stage
    starts its routines with it; an older page's probe goes there too) — the
    OP2 exception covers it, nothing searches its text;
  - the tab in use holds until it is left whatever it holds, not only with a
    draft: a held tab is never pulled from under the operator, and a draft
    in it is never lost (the macro editor, the toolsetter form, the gamepad
    wizard);
  - the Surface view stays for the compensation's OFF only while the
    compensation is OBSERVED on: an unread state held the Probing tab before
    the first status on every load of a device whose three probe functions
    were off (feature-switches.spec, red first); unread it reads "—" in
    Offsets and a stale reader is the banner's — and the gateway let the
    switch go off only with the compensation known off;
  - a `features` save commits under `_source_lock` from its own task, never
    in the WS reader (a program upload may hold the lock; the reader must
    keep reading heartbeats), and needs no command holding `_cmd_lock`.
- **Transitions** (SS334-02): a change needs an armed writer, a known idle
  interpreter, no start, no command, no jog, a standing machine; surface map
  off needs the compensation known off; toolsetter off and tool change M600
  is no state either way. Nothing sends a machine command; switching on
  switches nothing on; the gamepad, started again, acts only once at rest.
- **Inventory**: a `feature` block per switched function — a role per claim
  (switched / variant / readable / stays / helper) — held against the
  gateway's tables (`features.COMMAND_FEATURES`, `ROUTE_FEATURES`,
  `VARIANT_COMMANDS`); F-FEATURES owns the switches; the routine adapters
  read the job forms (App's `probe_run { routine: macro }`, the gateway's
  `T{tool} M600`).
- Tests: `test_feature_switches.py` (30, six mutations red), the routine and
  guard cases in `webAtoms.test.ts` / `test_inventory.py`, the gamepad's rest
  in `useGamepad.test.ts`, `feature-switches.spec.ts` (9); probe-click,
  toolsetter-setup and tabs follow the jobs and the ninth Settings section.

**Codex R343 (implementation review, 2026-11-08).** The five decisions
accepted; five findings, fixed:
SS-I08 Reset Calibration's job carried an empty set and was refused
"Missing vars dict": the probe routines that read no panel values
(`features.PARAMLESS_PROBE_ROUTINES`, today `probe_cal_reset`) take exactly an
empty set — every other routine still needs its values, the switch holds it.
SS-I09 a control a switch removed (Measure Current, the camera toggle, the
macro bar, a camera setting) left its focus on BODY, where an arrow jogs:
the controls carry `data-feature`, and App hands a focus inside one to a
stable place — the side pane's navigation, a remaining viewer quick control,
the dialog's sections — read before the DOM changes; a focus set elsewhere
stays. SS-I10 the probe panel's two parameter sets went through `fire()`,
whose send latch dropped the second: `sendParams` sends each, one after the
other, each answered. SS-I11 a camera that stopped giving frames kept its
stream (the switch was read only with a next frame): the broker has an
EPOCH the switch ends after the features commit — waiting streams wake and
end, the producer and the device go at once, a subscription that read the
switch before is refused (`camera_broker.end_epoch`). SS-I12 the native
driver still wrote `set_probe_vars` (three places): `set_params` with the
toolsetter purpose; a guard holds every command the driver names to the
gateway's handled set and replays its write through the dispatcher.

**Codex R344 (re-review, 2026-11-08).** SS-I08/09/12 closed; two rests,
fixed: SS-I10 the client's queue of two parameter commands sent the second
after an abort had preempted the first — `set_params` now carries every
purpose of the form in ONE command (`{sets: {purpose: vars}}`, each set its
purpose's own, a shared number one value, every purpose's switch on — else
refused whole): the R16 XZ-06 rule again, nothing waits in the browser.
SS-I11 an old stream's late leave counted out a newer epoch's viewer (and the
grace stop then ended the new producer): `unsubscribe(epoch)` changes nothing
of a newer epoch; a features save cancelled after its commit runs the camera
hook (shielded) before the cancel goes on.


## 2026-11-14 — A console line never stops a chain; a run's crash.log decides (package 3b, item 1)

**Decision.** The gateway's instance-ended chain records, disconnects HAL (a
failure traced) and requests the shutdown before its console line; the
shutdown request arms its 5 s deadline before any console line. Every
process guards its console in `install_crash_hooks` (`ConsoleGuard`: a
failed write or flush is traced `console.lost`, never raised); a line inside
a chain that must end goes through `lcnc_trace.console`. A native run's and
the install probe's verdict is FAIL when the run's `crash.log` holds an
error-level record (`native_run.run_crashes`).

**Why.** The 3a merge gate's install probe said PASS while its crash.log held
`crash.asyncio_unhandled` BrokenPipeError out of `_on_instance_ended`: the
print came after the latch and before the trace, the HAL disconnect and the
shutdown request; the launcher's tee was gone, the print raised, the watch
task died, and an outside SIGTERM 126 ms later ended the gateway. A
standalone gateway would have lived on without its Link, every later
shutdown request returning at once. The order dates from session binding
(bd660c22, 2026-09-13). Scanning the kept run folders since 2026-11-01: the
same record in 28 of 82 (native and install runs, the first on 2026-11-06),
the ONLY error record in any of them — no gate read the file. hal_watchdog has the sibling:
a console line inside its receive path lands in the `except` that forces the
pins LOW. The guard answers the class (any print, a library's too); the
chain does not lean on it (a rebound `sys.stdout` drops a guard).

**Corrected after Codex R370 (VM-I14, VM-I15).** From an end's one-time flag
on, the 5 s hard deadline is armed FIRST — `_arm_shutdown_deadline`, no I/O,
called by `_on_instance_ended` right after its latch and by
`_request_process_shutdown` right after its flag — and only then come the
records, the HAL disconnect, the console line and the signal. `emit`,
`emit_exc` and `console` never raise, their last fallback included. Codex
showed the trace itself could stop the chain: with the trace file's sink
failing (ENOSPC), logging's error report goes to `sys.stderr`; on a raw,
closed stderr it raised, `emit`'s own one-shot report raised again, and the
request stood with its flag set, no deadline and no signal; on a FULL pipe
behind the guard it blocked — a guard against exceptions cannot end a
blocked write, only a deadline armed before it can (the child-process guard
ends by itself through `os._exit(1)`). The same holds wherever an end is
DECIDED — the hunt over every call of the two entries found three siblings
with a record before the end: the HAL helper's stale rejection, the reconnect
that sees another instance, and the NML self-restart (its console line, and
its caller's bare print, before `execv`); each now arms the deadline first
(a successful `execv` ends the timer with the old image). The crash.log reader classifies every
line by the fields its verdict rests on — a tag the crash filter admits
(`crash.`, `browser.error.`) and a known level (debug, info, warn, error);
anything else — a bare prefix too — is damaged evidence and fails the run (`{}`, a null level and
"erorr" each read as clean before). Over the 85 kept run folders the stricter
reader finds no damaged record (27 with the BrokenPipe error, 58 clean).

**Corrected after Codex R371 (VM-I14, VM-I15 rests).** A deadline that cannot
be armed — the timer's thread does not start — ends the process at once,
`os._exit(1)` with no output: before, `_arm_shutdown_deadline` returned False,
the caller went on into the trace and console with its flag already set, and
a blocked diagnostic held the process for good (Codex's child with a full
pipe ran until its driver killed it). The end is decided at that point, so
nothing after it may depend on a diagnostic, the event loop or a later call;
the self-restart ends the same way instead of exec'ing, as its failed `execv`
does — the launcher does not respawn (its own words, "No respawn"; the old
docstring and the trace hint said it would). The crash.log reader checks the
TYPE before the set lookup: a level that is a list or an object was
unhashable, raised out of the run's completion and lost `report.json` (no
false PASS, but no report). Whatever the check meets now, the report is
written: a check that raises is itself a damaged record and fails the run.

## 2026-11-15 — The trip's provenance in every frame; latch-sticky judged by it (package 3b; Codex R370, R375–R377)

**Why.** The native run for the R370 request (package 3b item 1, main run 1,
`vor-maschine.p3b.r370.native-main-run1-FAIL.json`) showed the `latch-sticky` row red once: a frame received
after SIGCONT showed no trip, but its status had been built before the stop (its send began before the stop). Classifying frames by when the driver received them, or
skipping the first, proves nothing; the reader also keeps reading through the stop and the gateway reads
that backlog with fresh arrival stamps.

**Decided** (plan rounds R375 → R376 → R377, agreed):
- The automaton's input stays exactly as before (VM375-01); the provenance rides beside it in `trip_basis`.
- The latch read is bracketed, SIGCONT is bracketed; old means the read ended before SIGCONT began, new
  means it began after SIGCONT ended; anything else is a border frame (VM375-02).
- The deadline is an interval: `t_pub` (a publish stamp, never a reading stamp) gives the lower bound, the
  driver's receipt the upper; an overrun is proven only with no measurement gap before the first new frame.
- Validity before verdict (VM375-03): the epoch, a boolean `latched` (R377 rest B), ordered times on one
  host's monotonic clock, not stale; the baseline's largest possible age ≤ 0.5 s (R377 rest A); the section
  ends right before the acknowledgement (or where the section ends without one). R378 (VM-I19–VM-I21):
  that end is a mark taken with the acknowledgement's send in one region under the receiver's record lock
  (no frame stamped between them), the row is
  judged after it and formed once on every exit (the outage's `latch-same-cycle` row too, from its recorded
  section), and the early reset's trigger is the stored SIGCONT bracket.
- ONE published object per tick, read ONCE per frame (Q-L3) — a frame never mixes two ticks; it also
  closed a mixing that existed: the client loop read the status before its first frame's viewer_init await
  and the data after it.
- `trip_basis` in every frame, not on request (Q-L1); `t_pub` added (Q-L4).

**Not decided here:** whether a slower first fresh display is a product defect — the contract measures it;
a fresh false display or an overrun found live is its own finding.

## 2026-11-15 — The replay: every frame the UI sends, judged offline (package 3b item 2, step 5a; Codex R251 TS248-04, FI265-02, VM349-01, R373–R374)

**Why.** The e2e mocks accept any frame. A spec that checks its own command
stays green while another field or a wrong value travels along: a stray field
in `jog_cont` and an undeclared `#4999` in `mdi.vars` passed all 123 specs of
their subset (mutants M2, M3) — only the replay saw them.

**What.** Each mock instance writes a replay log (`MOCK_REPLAY`): every
connection's open with its origin, every frame as received, every HTTP request
without its query, the `/ctl` ops, a head and an end. `scripts/test_select/replay.py`
judges the run offline; the round and merge gates run it as `browser-replay`.

**Decided.**
- **Origin by cookie, without a product change:** `e2e_origin` (run, test id,
  retry, project) set through `storageState`, so a context a test makes itself
  carries it. A connection or request belongs to an attempt only with its WHOLE
  origin and on the mock that attempt ran on (R373 VM-I17). Every frame and
  close line goes back to an open read before it. Named exceptions, each once:
  `infra:baseline` (sends nothing), the worker's `GET /ready` probe
  (`credentials: "omit"`), and replay-origin's cookie-less socket, which waives
  the origin only and sends exactly its one hello (R373 VM-I18).
- **One source for the fields:** `atoms.web.json` (WsCommand's members and the
  worker frames). The reader's frames follow the reader's own rules, mirrored
  with their source, each field required or optional as the reader takes it,
  presence before value (R373 VM-I16). Every other command goes through 3a's
  `validate_payload` (a stop: `widen_stop`) against each example var file; the
  named data maps are held by that schema, not by a second copy.
- **Probe:** no `mdi` calls a probe routine; a passed probe-click attempt sent
  its `probe_run` / `surface_scan_run` (VM349-01).
- **Nothing read past:** a line of an unknown kind, a connection line without
  its number, an origin or event whose keys are not of their form is a finding,
  never a crash or a skipped line (R374).
- **Every attempt in the result** (`attempt_list`), the twelve that load no
  page at a mock included; names unique by construction.

**Not proven (named in every result, `outside`):** the profile's axis and
velocity bounds, the gates and handlers, the HTTP payloads (step 5b), the
coverage against the inventory (step 5c; 17 of 80 commands are never sent in
the full run).

**Found on the way:** a race in `run-hold.spec.ts` — the page's own tool-table
read landed 32 ms after a test's `clearCmds` on the CI runner, read from that
run's replay log; the spec now drops the page's own frames and reads, as
`g30.spec.ts` and `toolsetter-setup.spec.ts` do.

## 2026-11-17 — The replay's HTTP paths (step 5b; Codex FI265-02 Rest A/B, R268/R269, R389–R392)

**Why.** Step 5a judged every frame; an HTTP request only had to carry an
origin. A 200 in the mock's log proved no served route: the mock's SPA
fallback answers `index.html` with 200 for any path and method — in the full
run `GET /g30` about 1800 times, `POST /telemetry` about 1500, `/ready`,
`/gcode`, `/subfile`, a settings beacon. And a request a spec answered in the
browser never reached the mock at all.

**What.** The fixture records each request of a test's contexts with its own
id (`e2e/httpRecord.ts`); a catch-all route registered first forwards it
with `x-e2e-req`; every spec handler's action is recorded through a wrapped
Route. The mock logs how it answered. `http_paths.py` joins both by id and
names each request's path; the replay runs it in every gate.

**Decided.**
- **Assigned by id only** (R269): one proven direct contact is assigned;
  several under one id, a redirect hop, a fetch through a redirect stay
  visibly unknown. Never URL or order.
- **An id proves the operation, not the route** (R393): a contact counts as
  the route's answer only when the mock answered it itself (not its fallback,
  not a closed contact), at the request's own method and path, outside any
  redirect chain; a rewrite by the spec is its own class. The record is bound
  to the run's workers, attempts and projects before it is judged.
- **The fallback is no served route** (R389 D1/D3): it is its own class.
  The mock gets no handlers for `/g30`, `/telemetry`, `/ready` in 5b — that
  would change what many specs see; a separate point after 5c (Q389-1).
- **What fails** (R389 D4, Q389-2): a damaged measurement — an id given at
  the route, a service worker, a contradiction, a contact under an unknown
  id, an id-less contact no synthetic redirect hop covers (R390 VM389-01:
  the hop's predecessor fulfilled with a 3xx, no contact under the chain's
  first id, same method, path and query key names, one per hop), a loaded
  page without its context, a query in the record, an `unknown`. A gap —
  replaced, fallback, other server, closing, held — is listed, never green
  evidence of a route.
- **Closing by its mark,** never by a distance in time (R389): each context
  writes its mark right before it closes, and a request is "closing" only
  when its line comes after the mark in the worker's record. The clock was
  not enough: the proof gate at 371ead38 had a held request, its handler and
  the mark in ONE millisecond and judged it "closing" — the record's order
  is exact (one worker writes it in order, one context lives in one worker).
- **Projections in the fixture** from the inventory's route and section atoms:
  only the variant leaves the browser, never a value; a path parameter is
  recorded as its template unless enumerated (the invented-token
  counter-case puts the token in a query, a header and a path parameter and
  searches every record byte by byte).
- **A plain run keeps the record too:** the config defaults the HTTP folder
  like the replay folder (CI at d587dc7c was red without it).

**Measured side effect (R389 probe):** the catch-all changes no test result;
a request issued while a context closes no longer reaches the mock (it stays
in the record, class closing); Firefox no longer asks for `/favicon.ico`.

**Not proven:** HTTP payload values; the coverage against the inventory (5c).

## 2026-11-18 — A hold the page could not watch never fires (Codex R397–R399, operator Q397-1)

**Why.** MachineBtn's hold started `setTimeout(fire, 500)` at the press and
a release cancelled it. With the main thread blocked across the 500 ms, the
expired timer and the queued release both waited — and the timer sometimes
ran first: a 120 ms tap fired Unhome All in 3 of 10 and 3 of 27 staged runs
(the red merge gate ~/mg5c5 showed the class). A frame of grace (the first
plan) still fired (Codex: 11/30 and 9/30 with a block ending just past the
due time, 1/30 on the deferred path), and a deferred step could fire a new
press.

**Decided.** One gesture per press (`holdGesture.ts`, a pure state machine,
its timers its own and inert after its end); the press watched every 20 ms
by a timer chain; EVERY observed gap past 150 ms ends it for good —
"Page delayed — hold again", nothing sent (the operator's choice, Q397-1).
Not claimed: a duration bound — timers on time prove no delivered release
(Codex R399's counter-sequence, pinned in `holdGesture.test.ts`). Every hold
spec runs on the page's clock (`e2e/holdClock.ts`); the stall runs in real
time (`hold-stall.spec.ts`, `hold-stall-mouse.spec.ts`, the latter in the
Firefox core) — and each of their cases proves its setting from what the
page saw (the release DELIVERED at or past the due time, the stall hint, a
new press spanning the old due time): without that the tap cases stayed
green with the block missing (R401, red first). Five specs still held in
real time (disarmed, probe-click, toolsetter-setup, touchoff, the first
touch in safety-during-edit) — the round gate at 893356e1 failed one of
them and the mouse guard's real-time abort case under load; they run on
the page's clock now, and `src/realTimeHolds.test.ts` scans every spec for
a real-time wait under a pressed pointer (red first against the old specs:
exactly those five). The real-time cases time the release from the press
call's return (it returns after the page's delivery — measured in Chromium
and Firefox 160), the page records the block as it ran, and every case
asserts "never fired" on every attempt while an attempt counts only when the
page's record proves its setting (else named and taken again, at most
three) — the round gate at c0785018 failed both guards because a press
delivered late left the release right behind it (staged load: 15 of 28 red
before, 28 of 28 after, 0 fires either way). ONE hint recorder
(`e2e/hintRecorder.ts`) for both: armed by its own next press — that press
closes the hint still on screen first (FloatingOverlays' window capture
listener, registered at mount, runs before the recorder's) — and reset and
disarmed in one step (Codex R401: an old "Page delayed" re-read at any DOM
change excused a silent whole press); one judgement for a smooth hold
(`e2e/holdJudge.ts`), a guard that a silent whole press stays unexcused (red
under the arming removed and under a reset that does not disarm). Visible at the machine: a hold during a page stall over
0.15 s is cancelled and says so; a hold on a smooth page is unchanged.
Named sibling, its own package: a continuous jog's stop waits for a stall
(Codex: an off-main-thread jog lease).

## 2026-11-17 — The check basis trigger keeps its place (dev CI 44098232396)

**Why.** The development CI at `43b1531a` failed once in
`collisions.viewer.spec.ts` ("a collision jump … across the entry move"): the
card "Check basis" stayed open after its closing click. Measured (a probe
sampling every frame of the spec's flow, at `cd23f813` and `43b1531a`): the
trigger stood right after "Not checked" and at the row's end beside the
progress bar — 270 px apart at 1600 × 1000 —, and a jump that builds the
entry move turns the row to "Not checked" for about 0.7 s and back, while
the spec reads the card. Staged (the layout changed after Playwright's hit
check, before its press): the press lands on the bar, the browser's light
dismiss closes the card, Playwright reports the interception and retries,
and the retry opens the card again — the CI's click log, step for step. The
same move puts an operator's tap on the bar.

**Decided.** The words without a bar take the bar's room (`.checkState`,
flex 1, an ellipsis): the trigger and the row's "?" stand at the row's end
with and without the bar, as long as the row does not overflow — what stands
before the growing element (the label, the percentage) no longer moves them. The test is not made tolerant — a press on the
wrong element would be hidden. Guard: `sim-panel.viewer.spec.ts` reads the
row at every change of the panel's DOM and every frame, from before the
preview arrives until the check has begun (desktop and touch portrait), and
needs both forms — red before the fix (269.75 / 308.75 px), green after.
Visible at the machine: in "Not checked" the card's icon and the "?" stand at
the row's right end, where they stand beside the bar.

## 2026-11-17 — The coverage of a run (step 5c; Codex FI265-03, R389, R390–R392)

**Why.** The inventory named every function and its statements; whether a
statement's evidence RAN, passed, at which head, stayed outside every gate.
A test name that exists proves nothing (FI265-03).

**Decided.**
- **From the run's own artefacts only:** the listings and reports of the
  gate, the backend's JUnit, the replay's frames and HTTP paths; native and
  live reports only when given, and only of this commit.
- **Five kinds apart, no percentage, every gap named** — the 17 commands no
  test sends, the routes no server answers, the statements with no gate
  evidence.
- **Binding by listed test ids, never text:** the rules of the dry run over
  all 347 entries (exact, fragment, template captures equal to each
  instance); every bound test must pass.
- **Red only for an evaluation error** (Q389-2): a missing artefact, an
  evidence that binds nothing, a claimed report not shown.
- **Live scenarios ordered by result kind** (R392): a skip is SKIP, an error
  record is "run, not passed", only complete success data is passed.
- **The merge gate runs it;** a round lists it omitted.

**Amended after R396 (Codex VM-I33–VM-I37).** The listings bounded nothing
(empty listings, another run's report and ids, a red replay all stayed PASS
with 110 statements checked); `test.fail()` read as passed and a repeat
overwrote its twin; any string of `native_run.py` was a case; a `null`
scenario read as a missing run; the open variants were not in the report.
Now: the gate's own run ids bind every record (the backend's JUnit by its
suite name); the listings are the collected sets; a replay counts only green,
of this run, each attempt bound to a listed test's result at its retry;
statuses from the reporter's own fields, every instance by its id; native
cases DECLARED per variant (`native_cases.REPORT_CASES`) and every native
report of this commit held against them — a scan of the 113 producer sites
cannot tell a case from a part name (`eval_probe_z("probe", …)` inside
`combine` vs `eval_probe_z("probe-z", …)` as a row); the worst over every
report of a commit; the source inventory's sites under `inventory`. Codex's
R396 probe script runs unchanged: its control PASS, every damage red for its
own reason.
Before R398 the class check found three siblings, fixed the same way: an
expected refusal of a failed or unlisted attempt counted, a native report
with `rows: null` raised, and Vitest's `it.fails` reads as passed in its JSON
report (measured — no mark). R398 closed the rests: the attempt identity and
one result per retry are unique, a native report's profile and row variants
are its own, and the expected failure is read from the run's own artefact —
the unit steps' options reporter (`TestCase.options.fails`, every spelling:
`.fails (`, `.fails.each`, `{ fails: true }`, an alias), not a text search.
R400: a unit found invalid is reported AND withheld — the error alone left
its results counting (a contradictory retry's attempt, a rejected native
report's rows, an options record without a boolean `fails` read as plain);
the class check found three more (another run's record or JUnit, a renamed
or doubled id). R401: the same rule across the JOIN and the GROUPS — an
identity invalid on either side of the listing/report join stays invalid (a
clean report never replaces a contradictory listing, and admits no replay
attempt), a unit name needs exactly as many results as its listing holds (a
missing or an extra one is no complete run), and across the unit groups a
result is only ever made stricter, like the options. The class check of R402
over every index and join found two more: a key twice in a JSON object (json
keeps the last silently — every artefact and report is now read strictly, a
repeated key withholds it) and a native case twice in one report (rejected).
R402: the reference before those joins — a gate check of one name twice is
a RunConflict (the order of two sources never chooses), and a run id that is
missing binds nothing even where it is missing everywhere (None == None is
no identity): no evidence of that project, no admitted replay attempt.

## 2026-11-14 — The MDI line in bytes; the M6 confirmation without a reply (package 3a; Codex R366 VM-I11 / VM-I12, R367)

**Decision.** Every MDI line the gateway writes — the raw text and every line
built from a payload — is judged before the first write: at most 254 BYTES,
valid UTF-8, no NUL; refused, never cut or cleaned. `_cmd_blocking` refuses
such a line itself as the last guard. An M6 confirmation with no reply in
30 s says "No reply — outcome unknown" and keeps its lock.

**Why.** The schema counted characters (138 umlauts = 268 bytes passed and
CMD.mdi refused them after the mode switch), let a NUL through (LinuxCNC's
`strcpy` would run "G0 X1" of "G0 X1\0 Y2") and did not judge the lines it
built (`set_wcs x=1e300`: a 319-byte G10 after MODE_MDI). The number is the
binding's own (2.9.4 `emcmodule.cc` `mdi()`: `len > sizeof(command) - 1`,
LINELEN 255 → 254) — R366 and the first fix said 255; the advisor's check of
the source before the live run found the off-by-one, and
`home_step_live_check.py` proves the edge on the real binding. The red check
of the fix found the parameter rounding's 28-digit limit (an exception's
name as the reply from about 1e22). The confirmation: a timeout proves no
refusal — no repeat, no second press (Codex's correction). The program path
is the sibling (Fable, held against every fixed buffer the binding copies):
`program_open` sends PLAN_CLOSE before refusing a path past 254 bytes — the
loaded program closed, nothing opened; nested folders reach it. R367 (Codex):
a parameter key is the number's ONE decimal spelling (the check judged
`int(key)`, the writer wrote the key as sent), every final chunk is judged
before the mode switch, and a touch-off's line is judged with the Z eoffset
known then — "a few digits" was no bound at the edge. The home/step live
driver proves its target before anything acts (VM-I13): a checked-in tool
that arms and moves is admitted like the read-back check, never by a
comment in its header.

## 2026-11-13 — The payload contract (package 3a, SYS-CONN.S5 + #27; Codex R363–R365, operator Q363-1 / Q363-4)

**Decision.** One check of every command's fields (`validate_payload`
against `COMMAND_SCHEMA`): required fields refused when missing, null never
"missing" (one exception: touchoff.expect's leaves), strict JSON types,
named ranges, nested values judged — before any write and any booking. The
stops are widened, never refused for their payload; `arm` arms only on
`true`. The step jog is bounded by its addressed target's travel (operator:
bound; unknown closes it). The reader answers what it cannot handle and
reads on; the trip acknowledgement names its trip.

**Why.** The inventory (R349/R363) found handler defaults that acted: Home
All from a missing joint, the active offset zeroed from a missing target,
100 % from a missing scale, block delete ON from "false", tool lengths and
parameters written as 0 from null — and a bad `via` that refused E-Stop.
None of it reachable from the shipped page in normal use, all of it from a
NaN or a foreign client. The contract table was settled in three document
rounds before any code (R363 findings, R364 findings, R365 agreement).

**Operator.** Q363-1 (2026-11-13): bound the step jog, closed where the
travel is unknown. Q363-4: lock Home per axis where LinuxCNC homes a group
(F-HOME.S2b, the second commit of this package).

**F-HOME.S2b (second commit).** Home / Unhome per axis send the axis; the
gateway names the declared joint (pure mapping) and closes an unclear one,
and Home where LinuxCNC homes a group (effective `ini.N.home_sequence`, held
to the home write). The 5- and 6-axis profiles declare `WEBUI_JOINT_AXES`;
an installed copy gets it from `install_examples`.


## 2026-11-16 — The Firefox core (step 6; Codex R248 TS248-05, R385)

**Decision.** A compact browser set in a PINNED Mozilla Firefox
(`e2e/firefox.json`: version, archives by arch with their SHA256, the
release key; `scripts/fetch_firefox.py`), never Playwright's bundled Firefox.
Mouse and keyboard only. Reference images are compared on linux/arm64 only;
CI (x86_64) runs the required part with every size check and no image. The
merge gate always runs it, a round when a path selects it, CI its required
part.

**Why.** The operator saw the probing grid collapse to nine 10 px dots in
Firefox 159; Playwright's bundled Firefox 150 does not show it, the pinned
160 does natively. The trial (2026-11-16) found:
- touch under WebDriver BiDi is a SILENT no-op (`tap()` resolves, the page
  receives nothing) — a tap in the core would be a green press that never
  happened; every touch call throws in Firefox (`e2e/test.ts`);
- a product defect in BOTH browsers: the dialog overlay's 12 px radius left
  each corner's wedge to what lay beneath (the hit test honours the
  radius) — a backdrop that closes did not close there. Fixed: a square,
  clear overlay with the rounded scrim as its `::before`;
- headless Firefox has WebGL exactly when its environment names a display
  (R387, correcting R386's "no WebGL here", which was measured from the tool
  shell): the user units the gates run in inherit `DISPLAY=:0` and rendered
  WebGL in software through the VM's X server, the tool shell and CI have no
  display and got none. The Firefox run now starts its browser without
  `DISPLAY` / `WAYLAND_DISPLAY` (one graphics path everywhere, CI's), each
  worker records the browser's own WebGL answer and `firefox-graphics`
  requires none — per worker the report names and under the run id the
  runner started, core and guard alike (Codex R387 VM-I27: a missing, a
  single or a renamed record stayed green, the guard read its run id off
  its own records; another run's record is red, beside the right ones too);
  the viewer and the tool preview stay empty, and the tool
  dialog's reference image is left out of the core (named in
  `firefox-core.json`);
- Firefox sends a page's unload beacons without the context's cookie when
  they go out after the context closed — the replay would lose their test
  attempt. Navigating away first still lost one in about four runs, and a
  wait for a fixed two beacons after navigating to about:blank found only one
  at the mock in some cases (whether Firefox sent the second is not
  established): the fixture unloads into a neutral document of the SAME
  origin and closes the context only once each beacon the page handed off
  reached the mock. First this was a COUNT of POSTs against the page's own
  count of beacons — Codex R386 VM-I25 held the second beacon back while an
  unrelated POST went through: the count was met, the test, every check and
  the replay green. Now each beacon carries its own mark
  (`e2e_beacon=<nonce>.<n>`) and is received only by a POST with that mark
  and the attempt's cookie (`e2e/unloadReceipts.ts`); Codex's counter-case is
  kept as `e2e/firefox-unload.guard.ts` (check `firefox-unload-guard`), and a
  skipped unload where the app loaded is red (`firefox-unload`).

**Selection (Codex R386 VM-I26).** A round runs the core when a core spec is
in the browser selection by ANY path — first only a changed spec, a Firefox
reference or a `firefox` rule did, so a shared helper of a core spec, the
data it reads and the fail-closed full run went without the second browser.
`selector.py` decides it once from the final sets and names each path.

**Not done.** A second set of x86_64 references (R385 F1 a): images made
where nobody reviews them. ESR and the machine PC's browser wait for the
operator's Q248-1.

## 2026-11-19 — The strip fits at Full HD up to three linear axes (plan leiste-tastatur, operator 2026-11-16; Codex R405 / R406)

**Wish.** The operator (2026-11-16): "zum Überlaufen der Aktionsleiste … zumindest bis 3 Achsen sollten wir uns überlegen, wie wir das ohne Überlaufen hinkriegen." The machine: three axes, a Full HD touch panel in landscape.

**Measured at `5c48a7e1`** (1920 px, touch sizes, XYZ): the strip ran 29 px past its width in Chromium (30 in a run), 11 px in Firefox 160 — the same CSS, 18 px apart: the text-sized parts (Setup, Overrides, Spindle) are wider in Chromium, so the budget is a font outcome. Desktop sizes (before the first touch): 20 px over. The 8 px gap before the zero-width `.stripFade`; a checked choice is semibold ("Auto" 1 px wider than "Manual"); with one axis the joint-jog note widened Jog 222 → 326 px. Inch (the gateway reports `"in"`) changes no width — my R405 "+3 px" came from a probe that sent `"inch"`; S3 was dropped.

**Decided.**
- **The promise** is one to three linear axes (X, XY, XYZ) without a kinematics choice (Codex R405 LT405-02): XYA has three axes too and runs 24 px over (its Jog 579.5 px). A rotary axis, a kinematics choice and four or more axes keep scrolling — named and measured, not required.
- **Variant A** (recommended by me and Codex; chosen by the operator 2026-11-19, symmetric — below): the Tool section takes its own landscape width, `--strip-tool-w` 224 px — `--strip-fixed-w` stays Safety's and the portrait column's. The offset state moves from behind the length ("· G43") to its own row, "In effect": behind the length it made the widest row ("Z Offset −1234.5670 mm · Other offset", 244 of 255 px). B (dividers 4 | 4, group gaps 8) would have given the same room but changed the whole strip's rhythm for one read-only section.
- **A checked option keeps every option's place** (class, every choice group): each reserves its semibold label's room (an invisible zero-high `::after` from `data-label`, also on the step's sizers).
- **Jog's head line adds no width** (`width: 0; min-width: 100%`), the note ellipsizes.
- **The Tool section's body is ONE scroll area** under the fixed head (Codex R405 LT405-01): the read failure, its Retry and the rows. A note's words break inside the line (`.statusNote`): a 108-character failure with a path widened the whole strip by 113 px in the prototype.
- **The reserve** is 24 px to the strip's CONTENT edge, against the 18 px engine spread. The machine day measures the panel (checklist step 10b: one console line); the reserve is adjusted only from a comparable state.

**Guard** (`strip-fit.spec`, red first at `5c48a7e1`: 15 of 16): X, XY and XYZ at `touch-fullhd`, `touch-fullhd-window` and `fullhd-desktop`, every layout state, joint jog, spindle preselection, a banner, a loaded tool in every offset state with the widest values, a run — no overflow, ≥ 24 px free, one width per section, nothing cut sideways (the rectangles of what an element SHOWS: a help icon's hit area and an intended ellipsis are no cut text); without a note the Tool body has nothing to scroll; every Tool row one line in those states (a long type name — "Corner Chamfer End Mill" — may wrap under the body's scrollbar with a note: accepted, Codex R407; the offset state's own row is the contract); inch keeps the millimetre widths; every option of Step, Mode and Work offset keeps its place and width under every selection; the error note — the guard's 96-character path and 689-character message, Codex's single unbroken paths of 108 and 372 characters, each with and without a tool — widens nothing, each of its lines comes whole into the scroll window, Retry and every row too, Retry hit-testable (R406: a 306 px note never fits a 196 px window — line by line); on XYZAC, whose strip scrolls, a synthesized touch drag and the wheel scroll the Tool body and never the strip, and the end fade sits at the content edge while more lies right (where it sat before S1) and is gone at the end. The XYZ cases run in the Firefox core too. XYA is measured and reported.

**Symmetric (operator 2026-11-19, after the renders).** The operator took variant B and the built form of A out of the comparison and asked: "kriegen wir das irgendwie symmetrisch hin? bei variante A schrumpft außerdem die Höhe". The strip ended 41.5 px before its right edge with XYZ (Safety starts 8 px from its left), and the Tool card ended after "Description" while every other section's last card reaches down — S4a's scroll body had taken the section's last-child stretch from the card. Decided:
- **Tool takes the rest of the row** in landscape (`flex-grow: 1`, at least `--strip-tool-w`; `flex-shrink: 0` from `.stripFixed`): both ends 8 px from the strip's inner edges. The reserve becomes **Tool's room above its minimum** (≥ 24 px; 32.5 with XYZ in touch sizes, 41.5 in desktop sizes): a panel whose fonts are wider takes it from Tool alone, and the strip scrolls only once Tool is back at 224 px. Where the strip scrolls (XYA and more) Tool stays at its minimum. A wider window gives Tool all of it — 896–906 px at 2560 px, 588 px with one axis at 1920 px; named, the operator's panel is 1920 px.
- **The body's last card reaches its bottom** (`flex: 1 0 auto`; under a note it grows past and the body scrolls, as before).
- **The description takes its row's room** and ellipsizes (its 120 px cap made no sense in a wider Tool).
- **Merge before the machine day** (Q405-2): the machine can be tested on Saturday 2026-11-21 at the earliest; the strip and the portrait keys go to development before it, and step 10b of the checklist reads the deployed rule: Tool's width minus its minimum, ≥ 24 px.

**Guard** for it (`strip-fit.spec`, red first at `a9cd1da0`: 11 of 24): the two ends equal (±0.5 px, the sections' content boxes — Safety carries the left gutter as its own padding), Tool ≥ 24 px above `--strip-tool-w`, the last card down to the body's bottom in every state without a note ("No tool loaded" too); at XYA Tool stays exactly at its minimum and its rows hold there in every offset state — the width a panel with wider fonts leaves it (advisor 2026-11-19).

## 2026-11-19 — Portrait keys in equal tracks (plan leiste-tastatur K, operator 2026-11-16; Codex R405)

**Wish.** The operator (2026-11-16): "im Portrait-Modus verwendet die Tastatur und das Keypad nicht die Breite des Action Strips richtig? Können wir die Buttons gleichmässig in der Breite anpassen, damit das etwas besser aussieht."

**Measured at `5c48a7e1`** (900 × 1200, touch): the strip column is 280 px, 252 px inside; both helpers' keys were 5 × 44 + 4 × 4 = 236 px — 16 px short of the Safety and Setup rows above them.

**Decided** (Codex R405: agreement on K).
- In portrait the five key columns take EQUAL shares of the column, never narrower than `--key-size`: `repeat(5, minmax(var(--key-size), 1fr))` for the number keypad and for all four grids of the text keyboard (pages, actions, navigation, content), so their keys line up. Fractions, not a new key size: the column's inner width depends on the browser's scrollbar band. 47.2 px at the 280 px column.
- The rows stay `--key-size` high (the 150 % height budget). Landscape is unchanged: fixed 44 × 44 keys.
- **Changed rule:** "square keys, identical in both orientations" and the pinned "the X is 44 × 44 in both orientations" become: landscape 44 × 44; portrait a whole track — the X as wide as the keys under it (`.nkClose` drops its own width there), 44 high. Multi-column actions (Discard, Apply, Space) keep their spanned tracks.

**Guard** (`input-session.spec`): in portrait at 100 % and 150 %, the number keypad and every keyboard page — every key starts and ends on one of five equal track lines, the last track ends on the helper's content edge, a track is at least 44 px; the X test in its new form. The press and place guards (`heldThroughPress`, `helperPlace`) stay part of the acceptance: the helper's box was already the column's width — only the keys inside it widen.

## 2026-11-21 — A tap acts on its release; only the E-Stop on the press (machine day F12, plan P1a; Codex R418/R419)

On the real machine (touch panel, Chromium 156) a long press on Pause, Abort or the UI E-Stop did nothing: Chromium turns a long press into a long-press gesture — `contextmenu` (refused, touchDetect.ts), then the release — and dispatches no click. Every control that acts on `click` was affected. The operator decided (2026-11-21): **only the E-Stop acts on the press** — even when a swipe starts on it, a stop is safe —, **every other control acts on its release, however long the press was**, because many Abort buttons sit in swipeable areas (strip, macro bar, side-pane heads) where a press-fired Abort would end a program on a scroll. A press must never act twice: the E-Stop's own press can never become a Reset, a held Enter's repeats do nothing. The jog pad's Stop moves to the release like every other control (it acted on the press since BG-01; the operator's rule names it, Codex R420 MT-I06); the jog directions own their presses and holds keep their contract. Each press is its own gesture per pointer (Codex R420): a second pointer, a keyboard activation or a new press of the same pointer is never taken for another's click; a press the strip's drag-scroll took over acts nowhere — Chromium's own click after a 6 px drag (Power off, also before P1a) is swallowed —, and a `:disabled` control is never clicked by the release. Reopen only if the panel's browser changes its long-press handling or a control proves to need the press.

## 2026-11-21 — A continuous jog lives only while the page renews it (the jog lease, plan P1b; Codex R418–R426, operator Q423-1)

A continuous jog ended only by its `jog_stop`, sent by the page's MAIN thread at the release. The machine day measured main-thread stalls of 0.5–1.6 s on the operator's panel: for that long a released jog kept moving. The connection's heartbeat comes from the worker and kept beating through every stall — it proves the connection, never the operator's input path (Codex R399). So every continuous jog the WebUI starts names a **lease** of its input gesture (a pointer on a jog button, a held key, a stick or a D-pad direction from leaving rest to returning), renewed every 100 ms by `jog_renew` from the main thread only. The gateway anchors the deadline at the reader's RECEIPT (500 ms — the operator's choice, Q423-1: at 3000 mm/min 25 mm of travel; the real overrun is larger by transport, the stop's processing and the deceleration, and is measured in the sim probe, never promised), renews only a lease still alive (a dead one is never revived — by a renewal, a start under its id, or an id at or below the connection's highest), checks the deadline at every write the lease admits (the switch to MANUAL, each jog) in the write's thread, and stops on expiry exactly the axes still booked under the lease. Ownership (Codex R425 MT425-01): every booked jog carries (connection, lease id) and a write generation; a lease's stop — its expiry, its end, a change's stop half — reaches only an axis whose booking still carries that lease, checked after the lock and again in the write thread; the operator's own stops (`jog_stop`, the pad's Stop, a disarm) stop the axis whoever wrote it, as before. A change inside one gesture (a reversal, an axis leaving or joining a stick gesture) is ONE gateway command, `jog_change` (its stops first, then its new jogs under the same lease); it and the gesture's end, `jog_lease_end`, are stop-class (gate `always`, the stop headroom, never debounced, a payload fault widens — a faulted change ends its lease — never refuses), and the change's start half passes jog_cont's own admissions. An ended or expired lease leaves its gesture SPENT until its source's own end (pointerup / keyup / the stick at rest); an explicit stop (the pad's Stop, Escape / E-Stop, the dead man, a closed gate) ends every lease of the page; abort / E-Stop, a disarm and the disconnect end the client's leases in the gateway too. A jog without a lease (a script) keeps the jog-until-stop contract, traced (`jog.cont_without_lease`). Reopen if a renewal path off the main thread is proposed (it would prove the worker, not the input), or if the sim probe's measured overrun asks for another validity.


## 2026-11-22 — A lease's end owes its stop; a lease's stop keeps its Link; a healthy page is judged by its own timers (P1b after Codex R427)

Codex R427 found the end of a gesture marked at the reader's receipt could lose its stop: a full stop buffer refused the `jog_lease_end`, the timer found the lease ended and forgot it, no `JOG_STOP` was written (MT-I08). An end now stops new starts at once but SETTLES only once the stop of the path that ended it ran — the end handler's own stop, an abort / E-Stop written, a client jog stop that left no booking naming the lease; until then the lease keeps its timer and at its deadline stops what it still owns. A lease's stop is also bound to the controller Link its jog was written through (MT-I09): through a replacement Link nothing is written and the stop is said to have failed. The native judges were hardened (MT-I10): the deadline evidence by form and sign, a standstill window carried by known positions at the gateway's idle rate (5 Hz: a 0.25 s gap bound), no motion of the spent gesture until its release. On the VM the real page renders in software and shows 260–460 ms main-thread stalls during a held jog; a "healthy" hold is therefore judged by the page's OWN 20 ms timer chain (a gap past 350 ms: incomplete, below it an expiry is a fault) — one PASS in the two runs with the final judge, the day's runs listed in `docs/reviews/jog-lease.native-runs.txt`. The panel (a GPU, but the machine day's 0.5–1.6 s stalls) keeps the jog held on a slow page, counted, on its acceptance list. After R428: a failed lease stop is said once per lease and axis — a multi-jog's cleanup reports it instead of "page delayed", a waiting expiry of a settled lease writes nothing, the lease never retries a reported axis; the blocked-page judge needs its standstill window inside the block and observed positions until the release. After R429: the memory of a failed stop is the BOOKING's (axis, owner, generation), not the lease's or the axis' — it outlives a forgotten lease and never exempts a new generation — and a reported failure ends its lease at once.

## 2026-11-21 — The trace is written in ONE coordinated section per line; the trip bundle is ONE snapshot; the browser counts its stalls (machine day F2/F18/F20/F23, plan P3; Codex R425 MT425-02..04, R426)

On the machine day the trace lay in three files (F23): every process rotated `trace.ndjson` on its own and the others wrote on into the renamed file — deterministic at every rollover, not "rare" as the module said. The trip bundles stayed empty (F2: a fixed bundler path, `trace.ndjson` read alone, rc 2 traced as "done"), the hold refusals were console-only (F18) and the new browser profile sent no perf rows (F20). Decided: **every writer — the Python processes and the launcher's two lines — writes each line in ONE short exclusive section under the log's stable lock** (`trace.lock` / `crash.lock`): identity, size and rotation, the open end (a fragment left by a partial write is ended first — Codex R426's cross-process case), the whole line. **No unlocked fallback**: a lock not taken in 20 ms (the budget of the wait, not of the I/O) drops the record, counts it per process and log and the next section reports it (`trace.write_lost`, `crash.write_lost` at level error) — directly, never recursively; the launcher keeps its count in the long-lived caller's shell. **The bundle is a snapshot**: the generations opened and `(dev, ino, size)` recorded under the lock, read later to those sizes; the trip's tail waited for at most 1.2 s on the monotonic clock; crash.log its own artifact; `bundle.json` names the window, the capture bound, sources, gaps, damaged lines, `truncated_before` (retention, no proof of loss) and `tail_missing`. **The browser**: `browser.stall` counts gaps in the TIMER observation past the hold guard's 150 ms on every page (viewerPerf's 8 ms probe — one chain, no second timer on the panel PC; hidden time excluded; long tasks apart, absent where unsupported); a refused hold reports its OWN deciding gap (`browser.hold.refused`, `gap_ms` for a stall only); the telemetry transport counts its losses (`browser.telemetry.dropped`, said once: a report in flight is back in the count only if its own batch is lost). F20's cause is NOT proven — capture, window close and transport are now separated and counted; the next machine visit shows which layer lost the rows.

Red proofs (2026-11-21, against ad16dff3's code): the two-writer rotation (`test_trace_rotation.py --red`) lost 94 and 32 of 1200 records in two runs with the old `RotatingFileHandler`; the cross-process fragment swallowed B's first record (its boot) there; the old bundler bundled 1 of 3 records of a trip window across `.1` and `trace.ndjson`; the new hold test failed against the old `holdGesture.ts` (no gap). The native stage's window test now expects another writer's rotation DURING a window to put the marks in two files (not framed) — before P3 the gateway kept writing the renamed file. Reopen if a writer appears that cannot take the lock (a new process must go through `lcnc_trace` or `_trace_append`), or if the stall rows' volume (one per 30 s idle per tab) proves too much for the trace's retention.

## 2026-11-22 — The toolsetter re-parse only for a different confirmed input; drift re-parses niced (P2a; plan v2, Codex R427/R428; machine day F18/F24)

On the machine day every probe operation re-parsed the loaded 344k-line program (~30 s, one per op, the machine's own trace 13:48–13:49), with the values unchanged: the probe line `#3014=` booked the key assumed then applied, the routine's `o<probe_…> call` (a file the text scan does not read) booked every key assumed, the read-back booked them read — each a new basis VERSION, and the drift edge compared versions; it even fired in the tick that started the read-back. On the panel's two free cores that parse, un-niced at idle, starved the page, and the hold guard refused the operator's holds ("Page delayed — hold again"). The edge now compares the EVIDENCED input — two inputs are equal only when both are fully confirmed with equal patches (an assumed key comes from the worker's copy, which the booking does not evidence: Codex R427 MT427-02) — keeps the attempt booked per (revision, program) (MT427-01: content can recur), needs nothing for a preview of the current revision, and is held for the one read-back of an assumed basis with its booked outcome and a 30 s bound. Every drift re-parse runs at nice 19. The load parse keeps its priority until the measurement of preview latency and page response decides it. The red run at the base (`parse-basis`, VM): 3 probe ops, 6 toolsetter parses. P2a does not settle the 150 ms hold guard: holds were also refused with no parse running; that is decided with P3's gap data at the panel, without CDP (Q418-2).

Follow-up (Codex R430 MT-I15–MT-I17, same day): the read-back's attempt and identity are taken when its task is created and a done-callback ends exactly that attempt on every way out (a cancel before the first step, a binding error); the read-back, its outcome and the hold use the parse attempt's full program identity (a new source at the same path gets its own read-back); the native window closes only after the last op's owed read-back ended, then the quiet — a still-open attempt is incomplete.

Follow-up (Codex R431 MT-I17 A/B, MT-I18): the parse-basis judge proves its premise before it judges the avoided parses — a read-back of the window that did not confirm (failed, aborted, the bound, no anchor) is incomplete whether or not its one parse is in the window; the native wait treats an unreadable, damaged or empty trace observation as unproven (only a proven end releases the quiet phase, the bound refuses); and since P3's writer may drop a record it reports (`trace.write_lost`), a loss of THIS gateway overlapping the window — surfaced by `frame_window` as `losses`, the frame unchanged — makes both absence proofs (no toolsetter parse, every drift parse niced) incomplete; another process's loss is no evidence.

Follow-up (Codex R432 MT-I18 rests): a reported loss is located by FILE ORDER, never by wall time — `time.time_ns()` can step, so a report standing between the two marks belongs to the window whatever its `since_ns` / `t_wall_ns` say; a report before the start mark is excluded by order (the writer reports a pending loss in its next written section, so it counts only losses before it), one after the end mark only when its loss also began after the end mark (otherwise the end mark's own section would have carried it). The live progress reader keeps file order (no wall-time sort) and marks this gateway's own loss report after the slice began as an incomplete observation — the last visible booking proves no end; the wait's existing bound refuses.

Follow-up (Codex R433 MT-I18 A): the live progress reader walks the trace generations in their proven order, the oldest first, BEFORE it cuts the slice, and carries the slice's beginning into every newer generation — a wall step at a rotation used to drop the newer file (its records stamped below the slice's start) and with it the gateway's loss report; a file read under two names during one read (a rotation meanwhile) leaves the order unproven and the observation incomplete.

Follow-up (Fable's merge check of P2a, two product defects): (1) the "machine ON in AUTO" test read the status payload's `state`, which is STAT.state — the RCS execution status (DONE / EXEC / ERROR), never STATE_ON — so in AUTO-ON the read-back was tried, refused by the synch and latched, never retried after the task left AUTO, and the hold's AUTO release never fired; the tests passed for the wrong reason (their fakes set `state: STATE_ON`). Now `_machine_on_in_auto` reads `enabled` (STAT.enabled) and `task_mode` for both sites, the synch stays the authority, and a guard builds a REAL payload through the status builder. (2) A drift re-parse is niced only when it refreshes a preview already published for the same file at the same mtime — a superseded load parse restarted under a drift reason, or a drift reason masking a file change, kept nice 19 and the long leash while the operator waited for the first preview. The worker's applied priority is now traced (`gcode.worker_done` nice_applied) and the native nice judge reads it. Named for P2b: the hold covers only the toolsetter edge; another edge in the same idle tick (tool_loaded / table_mtime after an M600) parses with the assumed input, so "0 toolsetter parses" is proven for probe ops with unchanged values, not for a tool measure.

Follow-up (Codex R435 MT-I19): the nice judge used to build its applied list only from drift starts whose job had already answered, so a start without its own `gcode.worker_done` (a failed worker, a lost line) vanished before the completeness check — 2 starts and 1 answer were a PASS. Every judged drift start now needs its OWN applied priority, matched by job id; a missing, duplicated or job-less answer is incomplete, an applied priority other than 19 stays a FAIL. The stored run 20261122T214315 re-judged offline: PASS for both rows, and incomplete with any one of its six worker answers dropped.
## 2026-11-22 — E-Stop Reset answers with its observed outcome; a parse error names only a proven line; the tool card and the calibration cells (machine day P4-1, P4-7, P4-3, P4-4; Codex R433/R434)

**P4-1 (MT418-05, machine day 1.5).** `estop_reset` answered `ok` once the NML write was out; LinuxCNC ignores a reset the open chain refuses without a word, and the panel took 12 resets with no answer at all. The handler now books the write (serial, time, its Link — `_cmd_blocking(written=)`) and watches the controller: a poll of that Link begun after the write whose `echo_serial_number` reached the command's (the controller took it), then the settle window `ESTOP_RESET_SETTLE_S` (0.5 s — measured on the VM sim 2026-11-23: the echo within 72 ms of the write, the task out of ESTOP at most 202 ms after the echo, hal_watchdog's 100 ms select applying `connected` and iocontrol's cycle; the window holds it more than twice over); the first poll begun at or after the window's end decides — ESTOP: `{ok: false, confirmed: false, "Reset not confirmed — E-Stop still active"}`, left: `{ok: true, confirmed: true}`. No echo within `ESTOP_RESET_ECHO_S`, another Link, an unread task state or no deciding poll within `ESTOP_RESET_LATE_S`: `{ok: false, confirmed: null, "Reset outcome unknown — check E-Stop"}` — a timeout is never an ESTOP proof (Codex R433). The poller records its last successful poll (`_note_poll`); the wait is cancellable asyncio sleeps under `_cmd_lock`, so an E-Stop or Abort from any client preempts it (`estop_reset` is no stop class). No retry; no `emc-enable-in` pre-check (issue #15). The page awaits the reply (`awaitReply`, 5 s) and says the refusal, the unknown outcome or "No reply — outcome unknown" AT the Reset button (`showBtnHint`), never a "Command:" line. Guards: `test_estop_reset_outcome.py` (the rules against fed polls; the real handler through the socket with the real poller; the preempting E-Stop), `setup-gates.spec` (each outcome at the button), the native variant `p4` (`estop-reset`: 5 resets closed, 3 with the chain held open at `and2.0.in0`, then closed again; the settle window must hold the measured transition twice over).

**P4-7 (F29).** The preview banner printed parse()'s returned sequence number as the line. Measured on the real interpreter (2.9.4): it is one past the line for an error found while reading, the line for one found while executing, one past the CALL's line for an error inside a called file, 0 or 1 inside a remap (the machine's "(LINE 0)"). The worker now names the main file's line only where two readings agree after the error — the interpreter's main context (no call, no remap, the main file) at sequence number N ≥ 1 AND the failing block's byte offset inside line N (`proven_error_line`) — AND N is not the line the last call was made from (Codex R437 MT-I21: after an error in a CALLED file the interpreter unwinds to its caller, the block offset possibly the called file's, which can fall inside the call line by number alone — "G21 G90 / o<bad_sub> call / M2" named line 2; the caller's frame `sub_context[0]` keeps the line it called from, measured) AND line N is no call line (an o-word call, M98). A frame an earlier call left behind names an earlier line and proves nothing either way. Otherwise no line. The page prints a line only for a positive integer. Guards: `test_error_line_golden.py` (seven programs on the real interpreter: read and execute errors, errors after a call and after a remap, inside a sub file, a remap and an inline sub), the native `error-line-*` cases on the real task (a tool the table lacks on line 8, 2026-11-23): `T97 M6` and `T97` alone — line 8, proven (parse() said 8); `T97 M600` — the error inside the M600 remap, no line (parse() said 0: the machine's "(LINE 0)"). The native case decides Codex's open point: no `main_line()` substitute — a remap's error names no line.

**P4-3 (F22).** The tool preview card is teleported to `<body>`; the Tools tab is `v-show` — a tab switch left the card over the next tab. It now closes with the tab (`active` prop), with the library browser, on any press outside its row and on any scroll, and the close cancels a hover still waiting for its 300 ms (Codex R433). Guard: `tool-preview.spec`.

**P4-4 (F28).** The boss calibration routines start ABOVE THE CENTRE (they touch Z there, then step out by half the gauge plus Step Off) — the cell sat under "Round Hole" titled "outside start". Each cell carries a two-line caption — its piece, then where its routine starts: "Round hole / edge start", "Round boss / above centre", "Rect pocket / edge start", "Rect boss / above centre" (the global `.label-muted`; the same words as its `aria-label`, "Round boss — above centre"). The pair rows carry no heading — the caption names the shape — and the cells are 84 px: measured, the old headings with two-line captions under 96 px cells ran 39 / 52 px past the procedures' shared box (`.gridSection` 360 / 368 px, desktop / touch — layout.spec); with headings, two lines would need cells of 70 px; the symbol stays (Codex R433 accepted the deviation). The diameter / width help names the gauge for each cell. The compensation switch already carries its name through its `<label>` ("Enable Compensation") — the machine day's "INPUT" was the recorder's naming; `probe-click.spec` now holds the accessible name. Guard: `probe-click.spec` (each cell's name, caption and routine).

## 2026-11-22 — A tool edit carries the row it was opened on; the table file is watched; G30 Discard (machine day P4-2, P4-6; Codex R433/R434 MT433-01, MT433-03)

**P4-2 (F15).** LinuxCNC writes tool.tbl itself (the G10 L1 of an M600 measurement); nothing told the clients, and an edit dialog opened before a measurement wrote the OLD length back on Save (`buildToolMsg` sends every field whole; `save_tool` only merges what it is sent, and a changed T takes `renumber_tool`). Now `get_tool_table` names its table (`{path, instance}`: the canonical path and the LinuxCNC instance the gateway is bound to — never the inode: the gateway's own writer replaces the file, every write would be a new table), and the dialog sends the row state of the read it was opened on (`expected`: table, tool, the merged row's TOOL_EDIT_FIELDS) with both editing commands — required in the schema (`ToolRowExpect`). The gateway compares it in the WRITE's own thread right before the table write (`_tool_edit_check`): the row read now (strictly; unreadable is refused) against `expected`, and the whole table against the read the edit was built from (a rewrite from an older read would put another row back). Any difference refuses the WHOLE edit — no file, no metadata, no reload — `{ok: false, conflict: true, "Tool changed meanwhile — reopen", fields}`; the page keeps the dialog and the draft. The change ping: once a second, off the loop, the file's signature (inode, mtime, size) on its canonical path and instance; a change bumps the version the status loop pings with (`tools.table_file_changed`), an unreadable file is said once and claims no new state, and the gateway's own write sets the baseline after its write (its own bump makes every client read the file as it is). Guards: `test_tool_edit_contract.py` (measured after opening, a renumber from an old dialog, another client's save, another table or instance, a row gone, another row written between read and write), `test_command_policy.py`, `test_tool_table_watch.py`, `tool-edit.spec`.

**P4-6 (F17).** Refresh reset a G30 draft typed BEFORE the press; there was no way back to the stored values short of a refresh. A Discard button (`g30Discard`, danger, gate always — the draft only) puts the draft back and writes nothing. It is closed while a SENT `set_g30` is out ("Saving — wait for the answer"): a controller write is no draft, and its outcome stays shown (Codex MT433-03); it stays open while a capture is out — the capture then takes nothing over (its draft revision is gone). A reply that updates the stored values resets the draft only where the draft was not edited (no difference to the stored values shown): an entry typed before the press or during it stays a draft ("your entry stays a draft"). After Codex R437: a capture still out is itself something to discard, also from an UNCHANGED draft (MT-I22 — the button and the handler; the capture then takes nothing over and says nothing); a reply with new stored values replaces the draft only where the draft shows no difference AND nothing was entered since its request (MT-I23 — an entry that happens to equal the old stored value is still the operator's; Refresh and the file read alike; a Discard is no entry). Guards: `g30.spec` (Discard, Discard during a sent save with its late confirmation, a save with no confirmation, Discard during a capture, a capture from an unchanged draft discarded, Refresh after an entry typed before, Refresh and the file read after a units change with an entry equal to what was shown).

## 2026-11-22 — The Boss/Pocket size contract (machine day P4-5, F25; Codex R433/R434 MT433-02; operator question Q433-1 open)

The Boss/Pocket sizes said "0 = probe blind". Read in the routines (L = Max X/Y Travel #3018, H = the size): a boss is pre-positioned H/2 + Step Off beside its centre and crosses by H + Step Off + Clearance — without H it starts ON the boss; a pocket searches L, L + H/2 or L + H (edge or centre start) — at 0 exactly L, never unbounded. Now (`probeFields.bossPocketRefusal` / `bossPocketNote`, ONE function for the cell and the press): Round Boss needs a positive diameter ("Diameter needed — enter the rough size"), Rect Boss positive X AND Y ("X/Y sizes needed — enter the rough sizes") — the cell dimmed with the reason; a pocket at 0 runs and its bounded search is said AT REST, before any press: a note under the size fields (the global `.settingDesc`, one line per pocket shape — "Round Pocket: Search limited to Max X/Y Travel"), besides the cell's name (`title` / `aria-label`) and the hint at the cell when it fires (Codex R437 MT-I24: the hint alone came WITH the job, after the hold); an empty or invalid size is never 0 ("Size empty — enter the rough size or 0"). The help per field says what the size does for a boss and for a pocket. This is the recommendation of Q433-1 (Codex's too) — **the operator's answer is still open**; the rule sits in its own commit so it can change alone. Guards: `probeFields.test.ts`, `probe-click.spec` (the bosses dimmed with the reasons and nothing sent, a diameter opens the Round Boss and sends #3025, the pocket's limited search at its cell).

## 2026-11-23 — The collision model survives a tool change (P2b-1; plan v4 agreed Codex R439–R442)

The machine trace of 2026-11-22 (74 min of milling, the simulation on at the panel): 9 sweeps sent every machine body; the next report after each named a new model build of 62–94 s (elapsed, not core time), 8 of them right after the live tool's dims changed (`tool_loaded`, `tool_offset`, an M600) — the sweeps themselves were 2.4 s in all, and 25 of the 38 three-second windows with main-thread lateness > 150 ms overlapped those builds (a correlation; the before/after run decides). The cause: the page's model key carried `_toolVisual(...)`, so every tool change re-sent the STLs and the worker rebuilt tree, pairs and every BVH. Now the key (`viewer/collisionModelKey.ts`) carries every model-building input — the machine tree, groups and kinematics, each part's fields and the mesh / proxy actually loaded (geometry identity), the unit scale, the tool body's presence — and no tool; each run gets its own base variant from the request's live tool (`CollisionOptions.baseTool`, `makeToolVariant`, a cache of 8 per worker — an entry dropped stays alive for the runs holding it), installed before the prescreen, after its yields and at every pose, so two runs interleaved on one resident model never see each other's tool (TWP-07). A request of the other structure (tool body present or not) asks for the bodies: an honest rebuild. The worker reports its builds (`modelBuilds`, summed over a pool; telemetry `model_builds`) — the measure is ONE build per unchanged model generation and needed worker instance.


## 2026-11-23 — The lifetime of a calculation (P2b-3, P2b-2; plan v4 agreed Codex R439–R442)

**The generation (P2b-3).** A parse used to be dropped only by `cancel_inflight` from the event loop, and its publication checked nothing: a parse that ended between a write's admission and its return — or after an unload — published inputs the controller no longer held (the unloaded program reappeared for a moment). Now every input write BEGINS (in its own thread, after its last admission and Link check, right before the effect) by bumping a generation under a `threading.Lock`; a parse snapshots it before its first input read and publishes only under the same lock in one step (no await, no I/O inside, `preview_version` last) — else it is discarded, named (`gcode.parse_discarded`), and under the same program asks for the next parse. What begins is decided by the WRITE's effect (`calc_lifetime.input_write_class`: MDI, a switch to MDI/AUTO — task synchs the parameters —, the synch, the table reload; never MANUAL), plus every file writer (tool table, parameter file, a program the parse reads, macros) right before the file changes; load and unload are new program generations, the unload cancels a running parse.

**The action owns the restart.** A queued input action holds a new idle parse (queue ownership, released on every drain path); its writes' observers own it past the handler's return (a CALL goes with wait=None and answers ok long before the routine ends), ending only by the start claims' completion decision (`gateway_util.controller_done`) or a named outcome (aborted, link_lost, unknown). The idle parse restarts with no action held or observed and 2 s since the OBSERVED end; every idle edge waits for the one open toolsetter confirmation (30 s from its anchor).

**The idle check waits for the decision (P2b-2, variant 1).** The gateway names its first drift decision after an idle transition or an action's end (`drift_decision`: pending / none / parse {job, its end}); the page's idle check waits for it at most 3 s (one named fallback), for a named parse until its publication is adopted. No absolute "never before the publication".

## 2026-11-23 — The program identity: no foreign preview as the running program's (P2b-F1; plan v3 agreed Codex R451)

The check after the P2b merge (F-P2b-01) found case (c): a program started from MDI before its first preview showed the previous program's path, code and timeline under its name for the whole run. Codex R449 asked for an authoritative identity end to end instead of path comparisons, the page guard in its HIDE variant and the wait named on the wire; R450 closed three rests (the own load must not skip a started run; text needs its source proof; the reconnect needs unchanged identity, version and basis), R451 agreed (D1: idle AND standstill for every unpinned parse's begin).

**Decided:** every load is a new identity `<epoch>.<gen>` and parses its own preview (C1: a reload of a big program re-parses it); `/preview` answers the asked pair or 409 (C2); one spec fixture makes loads with their identity fixed at creation (C3); the run banner's addition comes from the one state decider (C4); the program's own text before its preview stays deferred (C5); a first PINNED parse at such a start is F2, with its capture contract still to plan. The editor's reload while unsaved edits stay goes as a request whose reply names its load. Details: `docs/architecture/scrub-and-run.md` "The program identity".


## 2026-11-24 — The believed start is read in the callback that records the first point (P6-a, machine-day F9; plan v3 rule 1 agreed Codex R457)

On the machine day (trace 2026-11-21) the simulation's entry move of the operator's program ran `G53 G0 Z0` from the G54 origin to 2 × G54 in X and Y, diagonally, and its beginning took 13.555 s instead of 5.4515 s (the trace's `browser.collision.entry_start shift`, to seven digits). The parse's `start_believed` was the canon's initial `lo` at the program's begin — machine zero, while the interpreter starts at program zero of the active fixture; only a config with the rotary sync initcode (a G53 motion that seeds `lo`) had them agree, and every native start-dependent case and payload zeroed every fixture. A read at the program's begin (plan v2) was refuted by Codex R456 (MT456-01): the begin runs inside the first block's first callback, where the interpreter may already be in G55 and the canon still in G54.

**Decided (rule 1):** `start_believed` is the interpreter's `current_*` read at the top of the motion callback that records the program's first point — after the handler's begin decision, before anything reads `lo` — divided into the canon's inch as gcodemodule divides a coordinate (millimetres only; CANON_UNITS_CM is passed on unconverted there, so it gives no read — the plan's 1/2.54 is not built), carried through the canon's own `rotate_and_translate` (the point's epoch) and re-based to the tool offset at the program's begin. The read exists only while its callback runs and only `_next_seq` at the first point takes it; no read (the cutter-compensation queue, no interpreter words, CM, a non-finite value, a recorder no handler covers) is no `start_believed` and `start_unbound` X, Y, Z — the beginning "not checked", never a guess. `lo` is not seeded; no client change, no `PREVIEW_SCHEMA` bump. Details: `docs/architecture/scrub-and-run.md`, the start-dependent beginning.

**What changes for the operator (merge record):** a beginning simulated or checked before this update on a config without the rotary sync and with a non-zero fixture was bound along the wrong path (entry move, side sweep, a run check's beginning); after it the entry moves only the axes the program's first block commands. The offline resync rows (an M6 / M61 before the first motion after a frame, offset or unit change, or under a G43 start) bind differently on rotary and zero-fixture configs too — they were wrong there as well. A program whose first motion is a cutter-compensation entry now shows "start not checked" (it had an entry move bound from a misread position).

**Open (own packages, with a visible-layer proof):** F9-L — the canon's `lo` before the first point (machine zero: an UNKNOWN first point starts its block there); F9-R — a resync AFTER the first point (`T1 M6 G43 H1` in one block, a frame change then M6); the comp queue beyond point 0 (`_dep_step` reads the later block's words). F9 as a whole is not closed by this.

**Evidence** (`docs/reviews/p6a.*`): the parity record (`p6a.parity.md` / `.py`: TWP gantry `start_believed` (0, 0, 0) → (0, 0, 200) in all 12 parses — the M6 + G43 H1 block's resync, no dependent axis, every other field identical; XYZAC identical; of the in-tree corpus's 355 earlier cases only `e_no_interp` and `m600_result` change; the metamorphic run keeps the believed start in 441 of 445 cases, the four absolute fixture writes moving by D as they must — 390 moved by −D before); the mutation record (`p6a.mutations.py` / `.txt`: M1–M7, M10 of the plan isolated on rule 1 — no mutation seeds `lo`, the plan's M8/M9 were rule-2 mutations and do not apply — and M11–M13 for the one-callback proof, each red at its guard); the native page case (`p6a.native-4eda3892-red.json`: the scene's tool tip at the entry's end at 2 × G54 in X/Y; `p6a.native-141f3f81.json`: (238.525, 379.696, 0); again after the round gate with the toolsetter section pinned and a G55 first line with G55 ≠ G54 — `p6a.native-4eda3892-red2.json`: (310, 759.39, −193.5), Y and Z moved by the fixtures' difference; `p6a.native-5cec1924.json`: (310, 379.696, −96.75), only X; the LAN sim given back, `restore: complete` in every run).

## 2026-11-24 — The simulation's beginning and Back to start (P6-b F11 + F10; plan maschinentag.r456.p6-plan-v2, agreed Codex R456)

**F11.** The machine day's "~line 5000": the scrub fully left kept the code on the line the drag passed last. Position 0 of a track WITH an entry move is the program's beginning — the machine where it stands, nothing run (Q3, decided by its recommendation: the top, nothing marked; the line is marked as soon as the scrub moves). The start is an EXPLICIT state beside the end (`endLine`): ScrubBar's pose carries a start NUMBER, ThreeViewer emits `scrub-start`, App forwards it under the text/preview identity alone (`gcodeLinesBound`; it was the scrub line's gate until Codex R458 MT-I33, below), GcodePanel snaps to the top. Never a sentinel line number and never "every null": a null line also means an untrusted point, a sub's, the end without M2 and leaving the simulation — those keep the view (Codex R456). A number, not a flag: a return at an unchanged position (Back to start at 0 after a scroll by hand) is a new start, a re-pose at the start (an offset edge, a rebuilt entry move) keeps it. A track without an entry move keeps index 0 = the first point and its line, marked. The view that comes back from a hidden tab shows the top (measured: without the re-apply it came back mid-program); a height change of a shown view keeps a scroll by hand.

**Codex R458 (MT-I32, MT-I33).** *No entry move:* Back to start at position 0 after a scroll by hand did nothing — the start number exists only on the entry track, the first point's line (302 in the probe) stayed 302, so no watcher of the code panel saw a change. The press now travels by itself: the pose carries a `back` number on a FIRST point (a track without an entry move, never the end), a new one per press and the same while the position stays there; ThreeViewer emits `scrub-back`, App passes it as it is (the press carries no line), and GcodePanel decides the scrub line and the press in ONE watcher — a press snaps the line's row back into view, marked; a new line alone is followed in steps, as before (two watchers would both scroll in the flush where a press from another line changes both, the second one possibly waiting with a band). Kept separate from the start number so that the entry track's return still rests on `_startAsked` and the re-apply of a hidden pane on the start alone. The agreed rule stays: the first point's line, marked — no jump to line 1, no invented entry. *Global line distrust:* with `lines_untrusted` (and no per-point trust) App held the start back like a line, so the model and the timeline returned and the code stayed mid-program. The start maps no motion to a line — it is the top of the text on screen — so it is gated by the text/preview identity alone; the scrub line keeps `linesUntrusted || !gcodeLinesBound`, a text that is not the preview's publication gets no start. **Not specified by either rule, decided here and named to Codex:** no entry move AND the first point's line untrusted — a press of Back to start keeps the view (the line it would show is held back; the top would be the jump to line 1 the rule forbids). Guards: Codex's probe cases in `scrub-start.viewer.spec` (desktop and touch Full HD), red at d2c846b5; mutations in `docs/reviews/p6b.mutations.txt` (2026-11-24 R458 block).

**F10.** Back to start (⏮, `SkipBack`) in its own fixed slot directly LEFT of Play — Sim, Back to start, Play, then the speed: a player's skip back, and the operator's "speed beside Play" (2026-10-29/31, "otherwise it makes no sense") stays literal (`sim-panel.viewer.spec`: the control before the speed is Play). The plan said right of Play; built so first, then moved left by the coordinator before the review (named to Codex). Play's gate and reason, Play's entry rules (`enterSim`: the device's switch, the machine off, no run); "Sim off" in Codex's notes read as the device's switch — with the Sim switch off and the machine off Back to start enters the simulation at its start, as Play does. **Narrow form (Q4, decided by its recommendation):** measured at 150 % portrait (a 255 px row) Sim, Play, the speed and the link took 252 px; Back to start beside the link needs 292 and the link went to a third row — so in the whole two-row form Back to start takes the link's room and the side pane reaches the Sim tab. Both would fit at 418 px (the compact desktop) and 554 px (portrait 100 %); a split there is the operator's call. The one-row timeline is 44 px shorter (36 + 8 px gap; the plan said 40).

## 2026-11-24 — The program header's tool diameter on the Check basis card (P6-e, machine-day F6; plan maschinentag.r461 Rule E, Codex R461 MT461-01/-02)

On the machine day the program's header said `(T13 D=1.875 …)` while the table held another diameter for T13, and the preview checked the program with the table's — nothing on the page put the two side by side. **Decided:** a HINT at the tool's own row of the Check basis card — "T13 · L 63.192 · Ø 8.000 mm · program header Ø 1.875" in warn. It names a difference from the comment, never the comment's correctness, and changes nothing: not the table, a measured length, the drawing or the check. One fact, one place: not in the check's "?", not in the summary.

**The text is bound to the shown check's publication (MT461-01).** The payload and its proven text arrive apart (`_applyGcodeFile` loads the text on its own; `gcodeLinesBound` follows its arrival), and a check takes its context at the request. The context now carries its publication — program id, published version and the announcement's `origin.source` (`publishedSource`, stamped on the payload like `publishedVersion`) — and bulkData exposes the proven text as ONE object (`gcodeShownText`: id, version, source, bytes). A text joins a context only for exactly that triple (`checkContext.nextHeaderCache`): its arrival after the check adds the header part to that context's card — no sweep, no re-dated basis; V+1's text (bound to the payload on screen for the code panel) never enriches the card of V still shown. The scans are kept only for the publications of the shown and asked-for contexts.

**The unit is proven by a small straight-line grammar (MT461-02).** Lines 1 to the line of the first motion (included — a unit word on it is set before the move), at most 500. Only a literal, unconditional G20 / G21 in plain code gives the unit; an O-word (a sub definition — R461's `o100 sub / G20 / o100 endsub` —, a call, a conditional), a block-delete line with code (`/G20`), a parameter or an expression (`#<g20>` is no G-word), a comment left open or the bound reached make it "not proven"; none is "not stated"; both kinds "not proven". No interpreter is rebuilt.

**An allow-list of words, not "a letter and a number" (Codex R463 MT-I34).** The first build let every M-word pass: `M70 / G20 / M72` (the start's metric state restored before the move) read as inch and showed "Ø 8. in (203.200 mm)" in warn; `G21 / M98 P100 / G0 X1` with the sub setting G20 read as mm and "match" — the real 2.9.4 interpreter moved 1 mm and 25.4 mm. **Decided:** before the header's end only an allow-list passes, anything else is "units not proven": the built-in G-codes that do not move (a built-in G-code cannot be remapped — 2.9.4 manual §9.6.14.2; none calls code or saves / restores modal state), the motion codes (they end the scan), M3 / M4 / M5 / M7 / M8 / M9 (built in, not in the remappable set — §9.6.14.1 names Tx, M6, M61, M0, M1, M60, S, F and the unallocated codes), the axis letters and the arguments N P Q R L H D I J K E. Not on it: O, T, S, F, M70–M73, M98 / M99, M6, M61, M0, M1, M60, M2, M30, M66, M100–M199, M600, any unallocated G-code (G65, G71, G88.1). The machine-day form still compares — its `T13 M600` comes after `N20 G53 G0 Z0.`, the first motion; a head with its tool change BEFORE the first motion is "units not proven" by this contract. The first build's exception ("an M-code is a word: a remap behind it is not followed") is withdrawn.

**Executable comments (Codex R466, the MT-I34 rest).** A comment is no word, but LinuxCNC executes its Python forms: `Interp::convert_comment` (2.9.4 interp_convert.cc 1499–1603) strips leading whitespace, compares lower-case and runs `py,` / `pyrun,` (Python) and `pyreload` (a prefix) — natively `G21` then `;py,from interpreter import this; this.execute("G20")` moved X1 by 25.4 mm while the scan said mm and "match". **Decided:** a comment of either form (parentheses or `;`) whose text starts with one of the three, any case, after leading whitespace, anywhere in the scanned lines — the first motion's line and a block-delete line included — leaves the unit "not proven"; its content is never read. Ordinary comments stay neutral; a Python comment after the bounded header does not spoil it.

**Tolerance (Codex R461 decided):** 0.001 mm physical, converted into the machine unit (inch: 0.001 / 25.4). The plan's earlier "0.0001 in for an inch header" rested on the post's decimals from memory and is retired — 0.00005 in (0.00127 mm) of rounding is now a hint. Duplicates of one tool are judged by the spread of ALL their values: within the tolerance one value, beyond it "program header Ø 1.875 and Ø 2 — not compared" in warn. A missing table diameter stays unknown ("no diameter in the table — not compared"), never a 6 mm substitute.

**Boundaries (named, not built):** only a PROGRAM tool's row (tools the program changes to, `tlo_events`) carries the hint — a header tool the program never changes to, or one that is only the start tool, shows nothing; a `T13 M600` has its row only when the preview runs the routine (its `M6 T#<tool_selected>`, the toolsetter values vouched for) — with `#<_webui_toolsetter_stop>` the routine returns at its `-0-` branch before any M6, the later `G43 H13` books tool −1, and there is no row and no hint (owed live: a test program on the machine); only Fusion's form `(T<n> D=<d>` at a line's start is read. P6-c2 (the check's body for a library shape) may change the tool rows; this hint sits at whatever row the card shows for the tool.

**Evidence** (`docs/reviews/p6e.*`): `programToolHeader.test.ts` (the grammar, the units, the tolerance boundaries 0.0009 / 0.0011 mm in mm and inch, duplicates), `checkContext.test.ts` (the binding: late text, both orders, V/V+1, failed text, the cache), `program-header.viewer.spec` (the card's DOM: mismatch desktop and touch Full HD, match with a mismatching second tool, an unproven unit, a late text without a sweep, V → V+1 with V+1's payload held, a text without its proof), the mutations (`p6e.mutations.py` / `.txt`) and the round gate (`p6e.gate-round1.json`).


## 2026-11-23 — The Calibrate view holds the calibration offset (P5 step 1; plan v6, Codex R444; operator O-1…O-4)

**What it decides:**
- **The block is inside the box.** The calibration offset sits in the cells' box, directly under "Calibrate On" (operator O-4, changed against the plan, which put it under the box). It is ONE neutral line: the active value, what the machine holds of it, and Reset. The old "Reset Calibration" row is gone; the button keeps that accessible name.
- **The candidate.** It is a warn note "Candidate … · routine size, axis" with Apply / Discard. The texts follow the UI's short "state — consequence" form, at most 60 characters. No value is said twice: the old value appears only in the offset line, so the candidate carries no "was …". After Apply, the line shows the new value and a short note says where it went. After Discard, the candidate line goes.
- **Gateway state.** The record (`probe_calibration`) and the candidate (`cal_candidate`) are gateway state in the status, the same on every client (`calibrationView.ts`, pure). An Apply refusal is this client's reply and shows at the block.
- **`cal_apply` / `cal_discard`.** The commands exist with their payload contract (`run` 1 … 9 999 999, `value` ≥ 0), the arm gate (operator O-2: any armed client) and the probing switch. Until a calibration run offers a candidate (the next step), each answers "No calibration result to apply / discard", never a success.

**Layout:**
- **Fields centred on the cells.** The sizes stand centred vertically on their row of CELLS, not on the cells with their captions. The Diameter field sits on the Round cells; X / Y Width sit as a group on the Rect cells (operator 2026-11-23: "sonst zusammengewürfelt").
- **The box grows only in this view, and only when needed.** It stays at its height while idle: `layout.spec`'s "parameters in place" holds in every viewport, and the gaps in this view are `--gap-controls` / `--gap-micro` so the idle block fits 368 px at touch. It grows while a candidate or an outcome note shows; the cells never move.
- **One column for the sizes.** The two cell rows and their sizes form one grid: Diameter and X / Y Width share one label / "?" / field / unit column across both rows (subgrid), whatever their labels' widths.
- **Narrow pane.** Where the pane cannot hold cells and sizes side by side, a container query (≤ 380 px) puts the sizes under the cells and "Calibrate On" over its choices. A two-part line (offset · machine state, candidate · its basis) breaks between its parts there, never after a dangling "·". The view no longer runs out sideways at the 150 % narrow pane: it used to put 356 CSS px of content into 272; now it measures 0 px of overflow in every state.

## 2026-11-24 — The calibration candidate and the field states (P5 step 2; plan v6, Codex R444; operator 2026-11-23/24)

Built to the plan's contract (the routines, the run token, the drain proof, the record and its migration, the two-step Apply, the chunk states by the begin hook, the probe booking, the per-field change ids). What is decided here, beyond or against its text:

**The operator over the plan.** Disarmed controls are simply inactive: a refusal for the writer's arm is never a refused field — an entry that met a disarm in its 300 ms stays a DRAFT (amber) on a greyed field, no red bar and no reason about arming. An Apply / Discard / Reset that was not carried out stands in its own row's second part. No text under a field; the plan's text table (P5-2 c) becomes ONE section line in the short "state · consequence" form: "On the machine · 05:12", "Saved · the next probe writes it", "Partly on the machine · the next probe writes it", "Saved · machine value unknown", "Not saved: …", and "Defaults · the next probe writes them" while the server holds no section ("Saved" would be a false claim there). The plan's "Writing to the machine…" is not built for the parameters: the edited field is a draft for exactly that moment; the calibration's own `write_pending` is. The line compares the HELD values (the renderings), a field with a bar is no part of it — so a draft uses no old proof.

**One counter file, one entry per INI.** The plan's `{"next", "ini"}` with the INI's name compared would have refused the second profile of one folder for good, and the shipped example keeps three. `lcnc-suite-cal-runs.json` maps each INI's name to its own `next`; every check of the plan holds per entry, a run of one INI's instance cannot reach another's (a new LinuxCNC, a new error channel).

**An error left standing is no dead end.** LinuxCNC keeps `RCS_ERROR` in the status until the next command of any kind (emctaskmain.cc `taskPlanError`); the proof demands `RCS_DONE`. A calibration after a failed one sends its own switch to MDI first, then asks.

**The machine outcome is derived, not stored.** The record's `machine` is computed from the booking of `#3032` (one truth, whoever wrote it) and lives with the process: a stored "taken" would claim another LinuxCNC's value after a restart — a fresh process says "the next probe writes it", which holds.

**A routine's proven effect needs content identity.** `probe_routines.py` holds the sha256, the assigned keys and the callees of every bundled probe routine; the interpreter's own lookup must find exactly those bytes, and the configuration's remaps must be readable for them — else the call makes every probe key unknown. `reset_interpreter` re-reads the parameter file (Interp::init): every key unknown.

**The bar's amber per theme** (`--field-draft`): `--warn` sits at 1.9 : 1 on the light field; light `#c47800` (3.3), hc-light `#b86f00` (3.6), dark `#f5a623`, hc-dark `#ffcc00`. The renderings showed `--warn`.

**The `set_params` unit check** covers the probing purposes only: the toolsetter's values are no probing form.

**Named limits.** A candidate does not outlive the gateway process; an abort by another NML client leaves no evidence beyond the missing result; a write the gateway does not see is not booked; after any program start the parameters' line says "machine value unknown" until the next probe (or a confirmed read-back). The sim has no pocket: the pocket calibrations ran only on the interpreter's goldens.


## 2026-11-25 — A calibration's storage job belongs to its INI; a save keeps the migration's source; the parameters' line keeps its evidence (P5 after Codex R470)

**The storage job (MT-I38).** Apply, Reset and the migration each read the Link and that Link's INI once; the settings store takes the key as a required argument and resolves nothing itself. The commit admits only while that Link is the connection and still names that INI, so a Reset whose connection went stores nothing ("Connection to LinuxCNC changed — try again") and an INI not read at its start, or no absolute path, is refused by name ("Machine INI not read — try again"); `default` is refused by the store as well. The jobs take the INI of the Link they captured (`_ini_of(link)`) and pass it on; none asks `_current_ini_path` again. Apply keeps its run and Link check, asked first. A migration whose origin went marks nothing and waits for nothing: the next cycle that has the INI tries again, a failed write still after 5 s, each INI for itself. The same read-once binding went to the cached record, the status frame, the active offset of a probing job, the status cycle's base revision and the calibration run (counter file and entry included — under the command's pinned Link the old form could not name another INI, but it was two reads). No lock was added: a Link lost in the instant after the admission leaves a correct record under the right INI, and the machine write that follows is refused on its own. What was rejected: the store resolving the key under a bound context (a thread-local) — the explicit argument says at the call which INI it is. Unchanged and outside this package: an ordinary settings save resolves the current INI inside its one locked write, `default` without a connection, as before P5.

**The save before the migration (MT-I39).** While an INI has no calibration record, every probe save carries the STORED `calOffset` over in `save_section` itself (the one path of WS, HTTP and the beacon), never the client's; the migration removes it in its own write. The other form — migrating inside the save — would have needed the unit, an INI read, under the store's lock for the sake of `migrated.from_rev`; carried over, `from_rev` names the section's revision the value was read from, which is true of both. The key is in no client's view: a page-hide save is confirmed by a section equal to the one it sent.

**The parameters' line (MT-I40).** A probing job sends the values the FORM shows, saved or not (`ProbePanel` builds `vars` from its form, `App.vue` passes them on, the gateway adds only `#3032`). The line's machine half therefore compares the booking with the form, over every key of that job; its first half says where the values stand: "Saved", "Not saved yet" (an open edit of one of them), "Defaults". New texts: "Not saved yet · machine value unknown", "Not saved yet · the next probe writes it", "Not saved yet · on the machine · 05:12", and "Defaults · machine value unknown" where "Saved" was said of values the server never held. The operator's texts are unchanged. "Not saved yet · machine has the saved values" was considered for a machine that still holds the old value and not taken: it reads as if the next probe ran with them — it runs with the entry on the screen. "The next probe" is this page's, in every text. A field is a draft only until the server holds its value; a `set_params` still under way shows in the line alone. Replaces, in the entry of 2026-11-24, "The line compares the HELD values, a field with a bar is no part of it".

**Narrower wording (Codex R470, point 2).** A calibration after an error left standing switches to MDI first: that preparing mode switch may precede a counter or empty proof that then fails. No probing parameter and no routine was written by then; the proof and the reservation stay before every parameter and CALL write.

**Going back is not supported (Q470-1 open).** A direct downgrade to a version from before P5 on a settings file the migration has rewritten is NOT supported until the operator has decided Q470-1: the old version finds no `probe.calOffset` and would probe with 0. No shadow value and no export is built; the README says it in its update section.

**After Codex R471 on the tool files, the same two shapes here (found by the class check, before the bell).** *The writer last:* the calibration's admission and the machine step's polled the controller AFTER they had judged the writer — a disarm or a lost connection during that poll still sent the parameter or the call. Both judge the writer (the machine step also the switch and the origin) once more after the reads, nothing blocking in between. *A step that raises:* after the record was stored, an exception in the machine step answered Apply / Reset with an error for the whole although the value was active; it is now that step's outcome with its reason (`machine.why`), the reply stays `ok`. Guards per call of the admission, three mutations.

**Merged with the tool files (P6 tool files read):** `_ToolOwner` (a tool-table read or edit) and `_CalOrigin` (a calibration's storage job) are two forms of one idea — the Link and the INI captured at a job's start, judged at its commit; not unified here.

**Test infrastructure: the fake binding isolates from the host's session (2026-11-25).** The isolation (the host's /proc yields no LinuxCNC instance) lived in `conftest.py` alone. A probe file outside `lcnc-gateway/` and a plain `unittest` run load no conftest: their gateway bound the LAN sim's instance, and one that ran while a native run's sim was starting took the HAL watchdog's one gateway slot — the real gateway was rejected (`duplicate_gateway`) and the run ended at its E-Stop reset. Now part of `fake_linuxcnc.install()` (`isolate_host`), which every gateway test module calls. Guard: `test_link_ownership` in a process without the conftest; with the old fake it found the sim's instance.

## 2026-11-24 — The tool table read is proven by LinuxCNC's own table (P6 "tool files read", the foundation of P6-c F8; plan maschinentag.r465 v4, Codex R465)

**Why.** LinuxCNC 2.9.4's `io` writes tool.tbl IN PLACE: `tooldata_save` opens it with `fopen("w")` (truncate), writes stdio blocks of 4096 bytes and closes it — no rename, no fsync, no lock (measured on the VM: the empty file 282 times in 60 saves; on a 14 kB table 22 cut states, 17 of them with equal fd signatures around the read). No look at the file alone proves a finished write. What does: `io` puts the new values into its shared table (the mmap STAT.tool_table reads live) BEFORE it saves, so during a save the file is a prefix of the new content while LinuxCNC's memory holds all of it.

**Decided (rule R, `tool_proof.py`).** A row of tool T is proven when the bytes hold exactly one row for T, LinuxCNC's home entries (index ≥ 1, toolno ≠ −1 — what `write_tool_line` saves, T0 included; the plan's `id > 0` followed the source instead) exactly one, and every field STAT carries (X…W, D, I, J; Q exactly) equals the row's within TOL 5.5e-7 (absent = 0). The read is complete when the table was read initialised (an EMPTY tuple is "controller not read", never "no tools") and either the file is empty and the memory holds no tool, or the bytes end in a newline, the tool multiset equals the memory's, every row is proven and nothing is unread. Named limits (Codex R465): proven = within TOL, not fully printed (memory D 1.00000051 against a cut `D+1.00000` is a proven ROW; the read stays partial without its newline); R does not prove P or the remark, an atomic mmap snapshot or a foreign writer's protocol, and excludes no foreign NML writer; `partial` says "file incomplete or differs from LinuxCNC", never "is being written". A random changer, a tool database and an unread controller are `unchecked` with the reason. ONE byte parser (`parse_tool_table_bytes`) serves the file read, the strict edit read and R; an unread line names a T only from one whole T token (Codex R461).

**The read.** `get_tool_table` stays under `_cmd_lock` (variant A, no `_tool_files_lock`; Codex R465: it waits behind other commands — a named property): up to 3 attempts 20 ms apart (bytes from one fd with three signatures, THEN STAT, one thread), the library read strictly (unreadable: `ok: false`, never cached rows); the reply adds `proof`, `unread`, `rev` {table, library}, `version`. The /tool-table download, the M6 info and the import preview are no proven reads (the proof does not make the download consistent).

**MT465-01 (Codex R465 P1) — the wait for LinuxCNC to show a write is outside `_cmd_lock`.** The REST import is no WS command: `_preempt_inflight` never reaches it, so a wait under the lock would have held every stop behind it. A gateway write books a JOB (seq, the bytes written, the Link) whose task polls STAT.tool_table until R finds the written bytes complete (lag 22–81 ms on, 301 ms off, 518 ms in E-Stop; bound 2 s, COOPERATIVE between STAT reads — one read can wait on the mmap's entry mutex with the GIL held, so no hard bound). It holds no lock and writes nothing; its binding is judged after each comparison (a thread): a newer job ends it without publishing, another controller ends it unproven, and it never raises (found in self-review: a raising wait answered a committed write with its exception). Only the newest job's end bumps the version, however it ended — a ping claims no state, and without it nobody would read a committed edit. The WS reply (`handle_command`, after the lock) and the import's response await it. Chosen over registering the wait in `_preempt_inflight`: under the lock every non-preempting stop of every client (`spindle_stop`, `cycle_pause`, …) would still wait for it; outside, an abort / E-Stop of any client enters the lock at once, the editing client's handler is preempted in its wait and answers its committed write `ok` with `reload: "not awaited"` (a "Preempted by abort" for a written table would say it may not be), and only the editing client's own queued commands wait FIFO behind its reply.

**MT-TF1 (Codex R465: yes).** Every edit that rewrites the table (save / add / delete / renumber) needs its basis `complete` at the basis read AND in its write thread — one byte read there for the strict parse, R, the row check and the base compare (add and delete had no base compare before; now they do) — refused "Tool table not confirmed — nothing written; read again", never repaired by `load_tool_table`. A full import replaces the table and needs no basis. Named limit: a table that never reads complete keeps every edit refused, and "read again" does not resolve it — LinuxCNC loaded a file without its final newline, a tool number twice (editable before this package — the delete or renumber that would repair it is refused too), a line LinuxCNC skips (unread here, refused before too), more tools than io holds (1000); the way out is a rewrite of the file (by hand and reloaded; a full import; for the line end alone a G10 L1: io saves it whole). The note names the missing line end ("the last line has no line end").

**Q465-1 (the operator's, open).** Whether the edit admission also blocks a random tool changer and a tool database (until a basis proof exists for them). Built as ONE switch, `tool_proof.UNCHECKED_EDITS_BLOCKED`, default True (Codex's recommendation): refused with "Table not checked (random tool changer) — nothing written", reading stays possible. If the operator says no: set it False — those two scopes edit as before this package (strict parse, row and base checks, write admission); an unread controller stays refused.

**The client (`toolTableRead.ts`).** A reply applies only to the current connection's newest read (an epoch per OPEN, never reused — an old connection's late reply never applies, even after the sequence restarted); a failed read shows no rows; partial / unchecked show their rows with the named note; "No tools" only for complete; an unread line without a readable T is attached to no tool. The ToolStrip is unchanged: its length and diameter are the status's (STAT), its pocket / type / description the file row's, which R does not prove anyway.

**Deviations from plan v4 (named).** The module is `tool_proof.py` (`tool_files.py` was taken by the library file browser); home entries are `toolno != -1` (the source), not `id > 0`; STAT is read in the attempt's thread and the job's polls run in a thread; the version ping comes at the job's END, so other clients see an edit up to the bound later; a WS wait cut by abort / E-Stop answers `ok` with `reload: "not awaited"`; add and delete gained a write-thread base compare; ToolLibraryStore's cache key is (inode, mtime_ns, size) — the status path's reads too; a non-UTF-8 line is one unread line (the whole read used to fail on it); an unreadable library fails get_tool_table (the ToolStrip shows that read's failure too); a close clears the Tools tab's rows.

**Evidence** (all at `eeabbceb`, base f392d6a0). `test_tool_proof.py`, `test_tool_proof_gateway.py`, `test_tool_store.py`, `toolTableRead.test.ts`, `tool-table-read.spec`; 36 of 36 mutations red at their rule (`docs/reviews/p6tf.mutations.py` / `.txt`); the round gate PASS (`p6tf.gate-round1.json`; `p6tf.gate-run0.json` is the red run before the rebase, with its two causes); the native confirmation `docs/reviews/p6tf.native-eeabbceb.json` (PASS, restore complete: 902 tools, 150 G10 L1 in a program — the sampler saw 828 torn states; 1597 product replies, all complete with a sampled FULL content's rev, 40 of them after a second attempt, none finally partial; the edit during the burst refused by the existing admission, not MT-TF1; at rest a clean prefix — 270 tools gone — refused by MT-TF1, nothing written, no reload, LinuxCNC still holding 902). What it does not show: which of the 40 first attempts met a torn file and which an old file beside a new memory (the reply keeps only the last attempt); a partial reply during the burst (none came); a foreign NML writer's window (`command.tool_offset` between the write thread's check and its write — no exclusion claimed). Not verified: a random changer and a tool database (unchecked by construction); `iov2`; the N100's lag; the mutex wait under a stopped `io` (from source).

## 2026-11-25 — The tool table read after Codex R468 (MT-I35..MT-I37, TF-1a..c)

**MT-I35 — a tool edit's admission is asked again after its checks.** `_write_tool_table_admitted` asked the write admission (connection, arm, controller state, tool change) and THEN ran the base check, which reads the file, STAT and the library in the write's thread; `_cmd_lock` keeps starts out, not the event loop that disarms or unregisters the writer. Codex's probe held the second rule-R read, disarmed, and the file was written and reloaded. Now the admission stands before the check (no reads for a writer already refused) AND after it, right before the file is replaced — one place for save / add / delete / renumber; rule R and the base compare stay. A write once begun is not taken back (BG-22: the section runs to its end). Not changed, outside this package and named: `_save_refreshed_metadata` (the metadata refresh) asks its admission before `ToolLibraryStore.save`, which waits for the store's lock and re-reads the library file before it writes — the same shape; the full import (`_persist_imported_tools`) has no read between its admission and its write.

**MT-I36 — a cache hit is no proof of the form.** The strict library read (`ToolLibraryStore.load(True)`) took a hit of the cache the tolerant status reader fills with whatever parses: `[]` was refused cold and "complete" warm. The top level is checked on a hit too; the section's check always ran. The tolerant reader keeps its answers; only its flat-format migration now takes an object alone (a list of digit strings was rewritten as `{ini: [...]}` by a READ, and the strict answer followed).

**MT-I37 — a read and an edit are ONE owner's.** `_read_tool_files` compared, then read the library and STAT, and named the reply by the instance bound at its END. A rebind sets `_bound_instance` before its Link is published: the old `complete` went out under the new instance's name; a revoked or replaced Link went out `complete` too. `_ToolOwner` (the Link, the instance, the library's configuration) is captured at the start, names the reply, and is judged last, right before it — no lock over the file reads. A change DISCARDS the read ("Connection to LinuxCNC changed — try again", no rows): delivering it as "not checked" would also have needed the library read bound to the old configuration, and the page reads again by itself after its own reconnect, with another configuration or another instance (the watch's ping) — for the same instance on a new Link it offers Retry. The edits had the same hole (shown red: 18 cases wrote the file under a connection they were not compared under): the owner is captured with the basis and is part of both admissions, the second time after its STAT poll. Found on the way and named, not changed: once the table is written, the section's metadata (`load_tool_library` / `save_tool_library`) goes to the configuration STAT names THEN — with the Link lost in between, to "default" instead of the machine's section (older than this package, the import too).

**TF-1a / TF-1b — rule R is unchanged; the refusal names cause and way out.** "Tool table not confirmed — nothing written; read again" was wrong for every cause that stays. One function (`tool_proof.partial_reason`) gives the words for the edit's refusal and, as the reply's `edit_refusal`, for the Tools tab's note ("Edits refused: …"); ≤ 60 characters, "why — what to do":

| What the read shows | The words |
|---|---|
| everything proven, only the last line end missing | Last line has no line end — add it in an editor |
| a tool number twice in the file | T5 twice in the file — remove one, restart LinuxCNC |
| only LinuxCNC holds it twice (the row already removed) | LinuxCNC holds T5 twice — restart it |
| a line not read (named first: LinuxCNC may hold a tool from it, cut) | Line 12 not readable — fix it in an editor |
| more rows than LinuxCNC keeps | More than 1000 tools — remove some in an editor |
| tools LinuxCNC holds are missing in a whole-looking file | T5 not in the file — restore it; restart drops it |
| a pure difference | T5 differs from LinuxCNC — a restart loads the file |
| the file ends inside a line and lacks something | File incomplete — read again; if it stays, fix the file |
| the file changed under the read | File changed while read — nothing written; read again |
| the gateway's last write, LinuxCNC's load awaited | LinuxCNC still loads the last change — try again |
| in the write thread (its basis WAS complete) | Tool table changed meanwhile — nothing written; read again |

A cause in a file that ends inside a line is never named: it may be a save under way, and "fix line 7 in an editor" would be wrong there. The ways out follow LinuxCNC 2.9.4's source, not a native run: `tooldata_load` gives a number read twice TWO entries and `tooldata_save` writes both back (hence the restart); a start loads the file (a tool missing there is gone — hence "restart drops it"); a full import replaces the file and has LinuxCNC load it. No repair is built: adding the line end and removing a duplicate stay with an editor (Codex: a repair would need the chosen line, the new content, its base revision, the current admission and a confirmed reload of its own). Limit: a pure difference seen in the microseconds between io's `tooldata_put` and its truncate (a foreign NML writer) is worded like a lasting one; the next try is admitted.

**TF-1c — NOT built (Codex accepts a follow-up step); the limit.** A committed gateway write whose reload was not sent (or not taken) leaves the file ahead of LinuxCNC's table: the reply says so (`reload`: "reload not sent" / "unconfirmed" / "controller changed"), every later edit is refused ("T5 differs from LinuxCNC — a restart loads the file"), reading stays possible. The ways out today: a restart of LinuxCNC (it loads the file: the committed change takes effect) or a full import (replaces the whole table, with the library's lengths, and sends its own reload). A G10 L1 (an M600 measurement, a tool touch-off) also makes the two equal again, by writing LinuxCNC's OLD table over the file — the committed change is lost; it is no way out for it. Recommended later (Codex): an explicit reload of exactly the gateway's own last commit — its bytes' hash, path and controller instance kept, checked under the write's serialization, the current admission, only the reload sent, its confirmation awaited outside the lock.

**The metadata stays with its edit (found after the round, by Fable: MT-I37's class).** After the table was replaced the edit read and saved the library under the configuration STAT named THEN: with the Link gone in between that was "default" — the real section kept its old row, a "default" one appeared. The library is now read before the write, in the write's thread, strictly and under the configuration the edit began under (`_ToolOwner.ini_key`), between the check and the second admission; it is saved under that key, with no look at the Link. An unreadable library therefore refuses BEFORE the table is replaced (it used to fail after it). The full import binds the same owner when it reads its table path — it waits for `_cmd_lock` after that — and is refused when it changed. The metadata refresh already binds its configuration (`_metadata_refresh_context`); its admission before `ToolLibraryStore.save`'s own read is older than this package and stays named, not changed.

**Evidence.** `test_tool_proof.py` (the words, their ways out), `test_tool_proof_gateway.py` (MT-I35, MT-I37 for the read and the four edits, the words' one source), `test_tool_store.py` (warm / cold), `toolTableRead.test.ts`, `tool-table-read.spec`; red at b3462e25 and the old behaviour case by case in `docs/reviews/p6tf.r468-red.txt`; Codex's nine probe cases green, each for its named reason; 63 of 63 mutations red at their rule at 97f3e5b8 (`docs/reviews/p6tf.mutations.py` / `.txt`: the 36 of the first round and 27 new), `tool-table-read`, `tool-import` and `example-tool-library` 15 of 15 in Chromium there. Owed at the new head: the round gate and the native run (its prefix case asserts the new words).

## 2026-11-25 — The end of a tool-table write (Codex R471: MT-I35 rest, MT-I41, MT-I42)

**MT-I35 rest — the admission's last word is the writer's.** `_write_admission_refusal` read the writer's arm and registration BEFORE its own `stat.poll()`; a disarm or a lost connection during that poll — in the second admission of an edit, in the only one of the full import — still wrote. What the event loop changes (the writer, the owner, a start claim, run from line, a load) is now one function inside it (`standing`), asked FIRST as before (its reasons, no reads for a writer already refused) and AGAIN after the controller and HAL reads: memory only, no read between it and the file effect. All callers get it. Two of them read files of their own after it, the same hole: a program's publish (`_program_name_refusal` reads the macro folder) and a macro's gate (the file's revision, the program of the same name) — both ask the whole admission again after those reads; in the macro gate BEFORE `taken` is answered, because a delete and a rename's old name go on past it. Which parse reads the file (`_file_publish_effect` resolves paths) is asked before the gate instead of between it and the file. A parse that begins behind those earlier path reads is taken for one of this file (`_file_effect_if_another_parse`): one generation more, never one too few. The shared function reaches the metadata refresh, a load / unload and the features switch too. Not changed and named: `_save_refreshed_metadata` (Codex: the open follow-up — `ToolLibraryStore.save` re-reads the library after the admission), a load / unload (`load_file`, `unload_file`: their NML write is not re-admitted in its thread), the settings' commit checks.

**MT-I41 — the owner travels to the reload and its confirmation.** The import (no WS command: pinned to no Link) took `link()` anew after its file commit: with a new Link of the SAME configuration it asked that controller to load, and took that controller's table as its proof. `_ToolOwner` now carries the table path and the changer's scope too; `_reload_tool_table(data, owner)` sends on the owner's Link only, with `owner.refusal` as the write's last admission in its own thread; another Link, instance or configuration — or none — ends it as "reload not sent", nothing is sent again after a reconnect. The write job IS the owner's: its comparison reads the owner's channel, each one is followed by `owner.refusal()` (a new instance bound, a configuration changed on the same Link: "controller changed"), its scope is the owner's, and the watch's baseline is the owner's file under the owner's instance, set only while the gateway still is the owner's (else the watch pings once more). This replaces the older rule that the import's reload "goes to the published Link: it must reach the LinuxCNC that reads the written file" (package 2b): a LinuxCNC that started meanwhile loaded the file at its start, the same instance on a new Link keeps the old table and the read says so. The import's reply names the outcome (`reload`), like the edits'.

**MT-I42 — a written table's rest is a state of its own.** A refused or failed reload raised past the metadata: the table was written, the metadata of the same edit were not, the reply was an error. Once the file IS replaced nothing raises any more (`_finish_tool_write`): the reload (its exceptions are outcomes), the metadata prepared before the write — saved whatever came of the reload —, then the job's start. `ok: true` means the table is written; `reload` names its load into LinuxCNC; `metadata: "not saved"` stands only when they were not (the table stays, nothing is put back; `atomic_write_bytes` replaced nothing). The outcomes:

| `reload` | what happened |
|---|---|
| confirmed / unconfirmed / not checked | LinuxCNC showed the rows / not within the bound / rule R does not apply |
| controller changed | sent; the owner was no longer the gateway's when it was compared |
| reload not sent | refused or failed BEFORE the NML write: nothing reached a controller |
| reload failed | the NML write raised once begun: whether LinuxCNC took it is unknown; not waited for (rule R carries no pocket — an unchanged value would read as a confirmation) |
| failed / cancelled / superseded / not awaited | the wait failed / the gateway ends / a newer write / this client's wait was cut |

The metadata are now CHANGED before the table is replaced too (an entry that is no object failed between the table and its reload). The job starts after the metadata, so the version ping — however the write ended — never precedes the library it announces.

**A cancel of a written edit answers the write (contract changed).** BG-22 (R211) named that an edit preempted INSIDE its section answers "Preempted by abort" while the table holds it. That is an answer as if nothing was saved — for the failing reload and for the working one alike —, and the page kept the draft. `_thread_to_end` is unchanged (a cancel, a second one too, waits for the section; the lock goes only then; a stop waits for the section, never for LinuxCNC); once it ended, a cancel of an edit whose table IS written ends only the client's wait: `ok`, `reload` as known or "not awaited" (the rule the wait outside the lock has since R465) — a disconnect's cancel too: its answer goes nowhere, its section and job end. An edit that wrote nothing is preempted as before. A cancelled import request has nobody to answer; its section and its job end the same.

**What the page shows.** A written table's dialog closes: nothing of it is an unsaved draft (a second Save would be refused — the row it was opened on changed). The read that follows says most of it: not loaded, unconfirmed → "Edits refused: T5 differs from LinuxCNC — a restart loads the file"; a controller not read → "Not checked against LinuxCNC". It is NOT sufficient alone (proven in `test_a_pocket_alone_is_not_in_the_reads_proof`): rule R carries neither pocket nor remark, a random changer or a tool database is never compared, and no table read speaks of metadata. So one note (`[data-write-state]`, dismissable, set with the read that follows the write so it never comes and goes): "Table saved, load into LinuxCNC failed — restart loads it" for "reload not sent" / "reload failed" unless the read is `partial` (one fact, one place), "Table saved, metadata not — check tool_library.json" always. It belongs to the TABLE it was written to (the read the write began from) and stands until it is dismissed, the next write takes its place, or a read names another table file. Under another LinuxCNC on the same file it reads "load not confirmed — restart loads it" (`earlier`): that one refused nothing, and whether its start read the file before or after the write published it is not known — an admitted write runs to its end (Codex R474; the second build ended the load's part there on the assumption that it loaded the new file). **Codex R472 MT-I43:** the first build dropped the load's part with the socket — a lost socket, or a gateway's reconnect, is no LinuxCNC restart, and the `complete` read after it proves no pocket; the guard had confirmed that wrong rule. While the connection is closed there is no read on screen and the load's part waits for the next one. The note is the writing page's: another client sees the read alone (the ping makes it read) — a pocket that was not loaded shows nowhere else. The import's result banner stays; the note stands beside it.

**Class check (named, not changed).** `_tool_table_watch_loop` reads the path, then the instance in its thread: a rebind between gives one reading another name — one ping more, no proof. The import reads its unit (`get_ini_config`) before the owner is captured and decodes in between: an INI switch there would scale a table by the other configuration's unit (dev harness only: a bound gateway never changes its INI). The full import finds an unreadable library only at its metadata save (said as "not saved"); refusing before the replace, like the edits, would also refuse the import that repairs a broken section — left as is.

**Evidence.** `test_tool_commit_gateway.py` (each finding on the real WS and REST paths, the positive controls), `test_button_gates_b_commit.py` (the cancelled edit's answer), `toolTableRead.test.ts`, `tool-table-read.spec`, `tool-import.spec`; red at `0647ae50` in `docs/reviews/p6tf.r471-red.txt`; Codex's R471 probe 7 of 7 and R468 probe 9 of 9, each for its named reason (the replies are in the same file); 103 of 103 mutations red at their rule at d5e5a1bb (`docs/reviews/p6tf.mutations.py` / `.txt`: the 70 and 33 new); the whole vitest run (2986), the whole backend (2675) and the tool and dialog specs (79) green there. Owed: the round gate, the merge gate, the native run.

## 2026-11-24 — A run from line is named NOT CHECKED; the gateway records the run's start line (P6-d0, request and agreement Codex R464)

**Found (code reading at `6c78780c`, request R464):** a run from line N started verified, then a tool-table change in the run planned a pinned parse for it; its context names no start line and its track is the whole program. The page admitted it (`admitRunCheck`) and `_startRunCheck` bound the program's start-dependent beginning to the RFL start pose, ran a provisional sweep from the playhead and a full sweep over lines 1…N−1 — contacts on skipped lines stood as the run's findings, the never-run beginning read "checked", and the rest was swept in preview coordinates while the machine holds every axis N does not name where the start stood. Natively (VM, `6c78780c`, the spike's skim evidence that Codex re-read in R464) unnamed axes held the start position, Z included; a queue buster (`M66 P0 L0`) in a routine called before N let the moves queued before it run during the skim. Codex added in R464: before this package a FINISHED or still running idle result also survived the RFL entry (`_colOnInputChangeNow` keeps results during a run; `_discardRunCheck` returns without a run check).

**Decided:** until the check of the rest from N exists (its own package with the F14 wait and the second admission path — MT462-01 open), a run is checked during its course only when it PROVABLY starts at line 0. *G7:* the record names the line of the concrete AUTO write it goes out under (`_auto_start_line`: AUTO_RUN's argument, AUTO_STEP 0, anything else None); a step in a paused run keeps the run's record and its N; an unverified record names the known line too. *Page:* the reader takes only a finite non-negative integer (anything else unknown, the run record kept); `admitRunCheck` refuses N > 0 and unknown first. The NOT-CHECKED state belongs to the run's identity (`uncheckedRun` on the run basis and the same status frame), never to whether a run check was attempted or a track exists: its entry lets every owner of an earlier check go (result, partial, parked/resumable job, side job, run check, earlier verdict — late replies are no one's), every start path refuses it, no contact view is given, and the bar's slot (below) and the Sim tab (check row, summary, card, "?") say "not checked · run from line N" / "start line not proven" — never "Clear", never that the lines before N were not run (the skim can move: Codex's case B). The lock-out is the collision check's only: program text, the running line, tool-change and limit marks stay. The run's end starts the idle check under its own contract; it proves nothing of the run.

**The bar's visible form (decided here, named to Codex):** the coverage slot is fixed by its contract (the timeline the one flexible item, operator 2026-10-31), and the words do not fit it in one line. Built first as the warn ⊘ glyph with the words in its name and title — but a title is not seen on the operator's touch screen, and the agreement says the bar NAMES the state. So the two words stand under each other inside the slot's own width; the guard measures the bar, the timeline, the slot and the time unmoved against a run from 0. The two-row form (a bar under 620 px) has a second row as low as the timeline: there the ⊘ glyph, the Sim tab in the side pane says the words.

**Without a track** (re-reading the agreement against the diff): the bar is not there and the Sim tab said only its empty state — the state hung on a track after all. The tab now says "This run is not checked (…)." under it, and a preview that arrives in the run starts no check.

**On P6-e (merged before this, f392d6a0):** a shown check carries its context, and a text that arrives after it adds its program header to that context's card. The run's entry lets the context go with the result; a text that arrives in the run adds nothing, the idle check after the run has its header (`program-header.viewer.spec`, mutation `the_context_survives_the_entry`).

**Evidence:** `collisions.viewer.spec` "P6-d0" (desktop): a run from line 7 and a run whose line is not proven with a pinned parse made for them — not checked at the entry and after the parse, no run check in the log, the card's words; the control from line 0 checks during the run; a finished idle Clear → a run from line 3 without a new publication, through pause, the simulation off and on and a reconnect, the timeline's box unchanged, the run's end checks again (+1 start); a running idle check (camera hold) — its late progress and result delivered after the entry and its worker's last word bring nothing back; a parked check — the settled rotary continues nothing; the program's tool-change and limit marks and rows, the code panel's marks and the running line stay; the slot's words with every box of the bar unmoved (desktop, touch Full HD, portrait — the glyph there); a run without a preview named in the Sim tab, the publication that arrives in it lifting nothing. Unit: `checkBasis.test.ts` (types, `uncheckedRun`, admission), `test_command_dispatch` (AUTO arguments against the record, a paused step keeps N, an unverified record names the line). Red at both bases — 6c78780c and f392d6a0, the control green (`docs/reviews/p6d0.base-red.txt`); mutations 14 of 14 red at their rule at dd1c7a60 (`docs/reviews/p6d0.mutations.txt`).

## 2026-11-25 — Tool guard: a prepared tool, standstill and the writer's own line (before TF-2, Codex R476 answers 2 and 6)

**Found** (TF-2 plan v1 §0 F4 / F8, Codex MT476-02 / MT476-03): (1) LinuxCNC keeps a tool prepared without M6 as a table index and its pocket on HAL; every suite write that sends `load_tool_table` (save, add, delete, renumber, import) could give that index to another row, or leave the row in another pocket than the changer prepared, and the next M6 without a new T took it. (2) A load sent while a manual jog runs (the interpreter is idle, the gate open) waits behind the motion and runs later; the page said "load not confirmed". (3) `write_tool_table` made a line longer than 255 bytes from an admitted description: LinuxCNC's reader takes two lines and holds a tool no one wrote.

**Decided:** one rule at the write's LAST admission, judged on the bytes about to be written, the writer / owner / claims still the last word (MT-I35): standstill (`motion_still_of`, the polled object; unread refuses), and `tool_proof.prepared_refusal` — the tool at STAT.pocket_prepped after the load must be the number and the pocket the PINS say was prepared. Not a lock on every Z correction: index, T and P unchanged pass. The rule takes LinuxCNC's own indices (`tool_table.home_tools`), not the row's position: a `#` line with a P word takes an index. It is pure and takes bytes, so TF-2's load of a foreign file asks the same function.

**Nothing prepared is -1 or 0**, not only 0: 2.9.4 starts at -1 and sets it after every finished change; 0 is T0 (the index is no row of the file, M6 unloads). **Two pins more** on hal_reader (`tool-prep-pocket`, `tool-prepare`): absent = unknown. An older reader under a newer gateway admits where `tool-prep-number` 0 proves nothing is asked for, else refuses.

**A resting state, hence the words:** `T5` + `M6` with T5 already in the spindle changes nothing and leaves it prepared (ioControl.cc:951; an M600 of the same tool is exactly that). So "finish its change" would be a dead end; the words are "change to another tool or send T0".

**Named limits:** after the WebUI's E-Stop with a tool prepared the pins read 0 / 0 while the index stays: every edit and import waits for `T0` ("Prepared tool unclear since the E-Stop — send T0 first"), since no fresh value names the pocket. (An admission there for the tool that IS in the spindle — M6 is then no change — was considered and not built: M61 can change the spindle's number behind it.) A foreign NML writer between the admission and io's load; a jog whose write STAT does not show yet. Random changer, tool database, changer type unread: not judged, refused while a tool is prepared (the provisional switch `UNCHECKED_EDITS_BLOCKED` unchanged).

**The line:** every line the writer emits is checked as built — UTF-8, newline included, 255 bytes; no line break / NUL; T / P / Q int32; finite — before the admission and outside the file effect; refused by name for edits (WS) and the import (400), never shortened. The writer still keeps no comment line of a file (neither `;` nor `#`, as before). Other producers of a table line: `scripts/build_example_tool_library.py` (the shipped tables: guarded in `test_tool_guard.py`), LinuxCNC's own save; `install_examples.py` copies.

**Codex R481 (MT-I44, MT-I45):** at a positive index the preparation must be KNOWN to have ended (a missing `tool-prepare` was admitted: the pure function now carries it, for TF-2 too); every pin of the admission — the M6 request, the preparation, number, pocket — comes from ONE snapshot with its own arrival (`_reader_fresh_snapshot`), since single reads admitted a delete neither of two snapshots did. Not changed: STAT and the HAL snapshot are still two moments, the snapshot is up to 2 s old. The same for a program start (Codex R483 H1, its own commit): `_program_start_refusal` runs in the start's write thread and read the kins mode and the plane one after the other — Plane kins without a plane, then an unknown (or unsupported) mode WITH one, admitted what neither snapshot does; both come from one snapshot now. The tool-change confirm (request, then tool) reads on the event loop without an await, where no snapshot can arrive between two reads; moved into a thread, it needs the one snapshot too.

**Evidence:** `test_tool_guard.py`, `test_tool_guard_gateway.py`, red at `24f3bd3a` (`docs/reviews/tg.red.txt`), mutations `docs/reviews/tg.mutations.py`, golden and fuzz `docs/reviews/tg.golden.py`, native `docs/reviews/tg.native.py` (its three raw loads show what LinuxCNC does without the guard).

## 2026-11-25 — The changes between feed and rapid survive the preview's decimation (step 0 of the stock-mute package)

**Found** while looking for a real G83 payload (stock-mute plan v2 §0, request R484): the parse worker thinned the feed and the rapid stream each for itself (RDP 0.005 mm, `gcode_parse_worker.py` "A2: lossless RDP decimation"). The two are one path, merged by seq on the client. A rapid vertex on a chord of the RAPID stream was dropped although feeds ran between; its neighbours in execution order were then joined by a segment of the wrong kind or in the wrong place. Scrub, drawn path, run time placement and the collision check read that path, for every pair and on every machine.

| Program (real parse) | driven | in the payload until now |
|---|---|---|
| `G83 X50 Y30 Z-18 R3 Q3` | 24 points: plane, peck, back to R, 0.254 above, … | 6: feed from 40 to 0, ONE rapid to −14.7, feed to −18 |
| `G0 Z15 / G0 Z-2 / G1 Z-5 / G0 Z15 / G0 Z-4.5 / G1 Z-8` | a rapid 2 mm into the part | one feed from 40 to −5: no check could report the rapid |
| ramp from Z3, next level entered by rapid at the same X / Y | (6,6,40) → (6,6,3) → (26,6,−3) | (6,6,40) → (26,6,−3), 15.6 mm off the corner |

**Decided:** every vertex next to a change of stream in execution order is an anchor in both streams (`gateway_util.list_change_indices`, from the un-thinned seqs). Per-point channels go with their vertex as before. No new key, no schema change: an older client reads the payload unchanged.

**Goldens.** All 445 cases of `native_start_probe.py` at 24f3bd3a and now: 444 payloads byte-equal; ONE differs: `lim_loop_cap` gains 7 vertices, the zero-length `G0 Z1` of its loop passes 33 to 39 — the first 32 were kept by the limit stretches' anchors (`LIMIT_RUN_CAP`), the last by being the end; its records, bands, flags and time are the same, the fixture was regenerated. (Three of the 444 in a small fixed environment: LinuxCNC's offline interpreter reads uninitialised memory in G33.1 / G76 and crashes or refuses by the environment's size, before and after.) All 442 that parsed in both dumps hold the new property against their un-thinned parse (the runs, their ends and the distance — nothing about the order inside a run: the entry below). Eight other committed payloads differ from what their cases write, at 24f3bd3a exactly as now: older remnants, left alone. Limit flags keep their rule (a kept vertex stands for its stream's vertices since the kept one before it), time sums and stats are unchanged.

**Cost** (before → after): `cds`, `arcspiral`, `3D_Chips`, `3dtest`, a 200 × 200 relief and perfmatrix-big (1.18 M points, 30.7 MB): the same bytes and vertices, parse times within the noise of a loaded VM (19.5 / 19.8 s for the big one; the anchors themselves 37 ms on 1.2 M vertices with 2000 changes); `tort` 164 934 → 165 248 bytes; G83, 200 holes of 33 pecks: 1001 → 19 803 vertices (its real path), 28.7 → 543 kB, client arrays 0.2 → 4.2 MB (track 1.07, drawn streams 1.33, levels 0.32, packed lines 0.58, the check's copy 0.87), parse 0.215 → 0.216 s.

**Searched for a second place** that drops a change of kind (canon → gateway bulk → decode → merge → entry / slice / check's copy → drawn sections → levels → bake → packed lines): none; each layer has a guard over the same payloads. Named: the sweep's f32 distance parameter (past 262 m a move under 0.03 mm has no length there); inside one run a back-and-forth on one line collapses to its extremes (closed by Codex R487 H1, next entry).

**Consequence for the stock rule.** With the changes kept, today's cut-mute rule shows the real pecks of a G83 on a machine whose model has a stock body: at R 5 / 10 4 / 7 false rapid collisions per hole (0 / 1 on the old payload), 1 at R ≤ 2; the corrected rule with the own hole shows 0. A model without a stock body (the shipped 3-axis one) has no such pair. Whether this lands before the stock rule is Codex's question.

**Owed:** native (VM) with a G83 and a re-entered pocket — the scrub against the run —, the TWP and XYZAC parity corpora re-captured there (their recorded payloads are untouched).

## 2026-11-25 — The course inside a run of one kind (Codex R487 H1, on step 0)

**Found by Codex** in the one exception step 0 kept ("a back-and-forth on one line collapses to its extremes, the time stays"): `G0 Z40 / Z-10 / Z15 / Z-5 / Z20` shipped 3 of its 5 points. Same places, same END time — but at 7.5 s Z0.7 instead of 15, at 9.5 s Z9.3 instead of −5, both read line 6 instead of 4 / 5, and the sweep found 2 contacts instead of 4. "The time stays" proved the end sum and nothing else; the guard `holds` (runs, ends, distance) accepts it, because the same set of places says nothing about the order they are driven in. Older than step 0 (the payload is the same at 24f3bd3a).

**Decided** (`_rdp_keep`, `_course_splits`; docs/architecture/preview.md "The course inside a run"): a chord replaces points only when they lie within 0.005 mm of it (unchanged) AND run along it one way AND — with a time axis — each was at its own time within 0.005 mm of where the chord is then. Judged in the space the thinning uses (3D; 6D when A/B/C ship). Both streams keep both sides of a change of line and of a marked subroutine's ends (feeds in H1, rapids after it: the last bullet).

- **One way** (corrected after Codex R489, MT-I46 A + B; first built as the running maximum of the progress within 4 f32 spacings of the list's largest coordinate): no tolerance any more. That bound was no proof of rounding — X 0 → 1 → 1 − 2^-13 → 2, every value exact on the wire, lost its turn beside a standing Y1000 or before an unrelated X1000 behind an anchor, and 1000 exact steps to and fro shipped as 2 points of 2001 — and a chord shorter than it was asked for its distance alone (a way back of twice the bound removed). Now the course that SHIPS is judged, exactly: the sign of each step against the chord, and against the step before it (to and fro across a chord; found here, not in the review), in f64 with rationals where the terms cancel to within the computation's error; a course that returns to its first point keeps its farthest. The rounding to f32 is monotone per coordinate, so a straight run gets no way back from it (20 000 oblique points at 1000 mm in steps of 0.1 … 1e-5 stay 2 vertices). A lateral deviation below 0.005 mm stays the spatial tolerance's. No golden changed (482 of 482 whose program did not), no measured program grew; a loop of 50 000 feeds to and fro parses 0.4 s longer (10 000 chords asked).
- **At its time** is the stronger rule wherever a time axis exists — a way back is elsewhere at its time too. The first rule stands alone on a machine whose INI names no velocity (the client times the path by its length) and for a stretch with no duration (no F); it also holds what the second allows, a way back of up to twice the tolerance. Both rules are proven apart (the mutations, `START_PROBE_NO_TIME`).
- **Cost.** The 445 cases of `native_start_probe.py` that f0a437be has: every payload byte-equal to f0a437be's (three G33.1 / G76 cases crashed LinuxCNC's offline interpreter in some runs: compared from runs that came through. The cause, found the same evening: LinuxCNC 2.9.4 never initialises `active_spindle`; the cases name their spindle now, docs/testing.md); the strengthened property holds for all of them against their un-thinned parse. perfmatrix-big 30.68 MB, relief 600 k 15.68 MB, relief 200 × 200, `3D_Chips`, `3dtest`, G83 200 holes: the same bytes and vertices, parse times within the VM's noise. `tort` 6207 → 6192 feed vertices (an arc's end is an anchor, the rest thins better), `cds` 542 → 543, `arcspiral` 2738 → 2824 (+3 %, its arcs' last vertices: the line rule alone). What grows is what was lost: an axis run to and fro 50 000 times 3 → 100 001 vertices (its path; 1.4 kB → 2.8 MB, parse 1.18 → 1.33 s), one feed line of 50 000 moves to and fro 2 → 10 000, one line at alternating speeds 36 → 20 000 of 20 000. Each is one look per chord, not one per turn.
- **The lines of rapids** (the same evening, the coordinator's decision: a finding's line must be the line that drives it). H1 left rapids without line anchors: `G0 Z40 / Z20 / Z5 / Z-5` read line 5 for all of it, a contact at Z11 on line 4 was named line 5, and the run's earlier lines had no vertex of their own. Now the feeds' rule (`_line_anchors`). Goldens against e99b3df3: of the 445 older cases 441 byte-equal, 4 differ (`lim_collinear_rapid`, `m6tc_first_partial`, `r133_range_after_k`, `r97_store_plus_position_control`, one vertex more each); of the 43 path-kinds cases 9 (+1 … +3). Each difference is rapid vertices alone, where a line ends inside a straight run; the time sums and every other key are the same. Two committed payloads regenerated (`lim_collinear_rapid`, `r133_range_after_k`); the test of the metamorphic run compares the unknown starts by their points. Cost against e99b3df3: the five LinuxCNC files, perfmatrix-big, G83 200 holes, G81 2000 holes the same bytes; relief 200 × 200 +0.5 %, relief 600 k +0.2 %; a program of 2000 plunges with two-step rapids (`Z5 / Z1` down, `Z5 / Z30` up) 14 002 → 16 003 vertices (+17 %: what it names now); **a made-up program of 20 000 rapids on one line 401 → 20 002 (12.6 → 561 kB)**. Corpora unchanged (165 of 165 byte-equal to the base, XYZAC as above).

**Corpora.** All 165 recorded gantry runs on this VM (15 `live-twp` recordings, 2026-09-19 … 2026-11-20), re-parsed in the state each began in (its capture header, the payload's seeds): the base worker's re-parse equals the recorded payload in 154 but for the file's name, the gateway's toolsetter values (not passed offline) and `start_believed` (P6-a's change: the recording commit's own worker gives the recorded value); in the other 11 (2026-09-19, schema before 11) it equals every geometry channel. The payload FILES of f0a437be and of this are byte-equal to the base's in all 165, nothing left out. The corpus has no change of kind inside a chord and no way to and fro — it is unchanged by construction, and says nothing more about H1. The 11 runs of 2026-11-20 against the machine's samples with the new payloads: all PASS with the numbers of that day's gate log, each to the last digit (≤ 0.064 mm at 0.5; `twp_g683_tilted` run 1 1.073 at its 1.5, the known rotary-seed excursion). XYZAC `m600_live` (stored fixture): byte-equal; (the corpus' G54): f0a437be adds ONE vertex, `G0 Z2` at (60, 60, 2) between the last feed and `G53 G0 Z0` — it lies on the straight rapid the base drove from (60, 60, −2), no place changes; H1 adds nothing. No recorded samples of that program are on this VM (2026-10-11's record is its report alone): owed live with the TWP gate (`docs/reviews/pathkinds.corpora.native.py`).

## 2026-11-26 — The stock rule: the cutting state and the own hole (stock-mute plan v2 + v3; Codex R484, R488, R490)

**Found** (plan v1/v2, measured on complete paths): the cut mute began at `d <= margin` on a feed — a feed that never touched muted a later rapid plunge — and ended only past 2 × margin, which the advancement does not even sample reliably (G83 at R 4.5 silent, R 10 5 of 5); a rapid to R ≤ margin opened a near episode the feed's touch did not close, and its retract bisected a "collision, rapid" back over the feed (G81 R 1: one per hole; `cds.ngc` 1); a second gouge after a separation folded into the first. With the changes of kind kept (path kinds, H1), today's rule would show 4 / 7 false rapid collisions per G83 hole at R 5 / 10 on a model with a stock body.

**Decided** (docs/architecture/collision.md "the CUTTING STATE", "the OWN HOLE"): per cutting pair NONE / UNRESOLVED / MACHINING / RAPID (`cutRule.ts`, total over states and sample classes); MACHINING begun by a PROVEN touch whose entry lies on a feed, ended by a proven separation (`CUT_SEP` 1e-3; an open body only by disjoint whole boxes); UNRESOLVED where an open body's inside is not excluded — no separation and no machining; a rapid's touch is a finding unless, from NONE, it is the own hole (`fedPath.ts`, bit-identical poses, the same basis, the fed union up to the entry's free side, along the tool's axis 1e-6; the operator's Q484-1: hole yes, slot no). A discontinuity ends machining at the first note past it, and no entry is bisected across it — found while building: a re-sample of the stretch before a tool change, noted after the boundary, met the state after it, and the new tool's entry was bisected into the old tool's feed (T1 fed, T2 by rapid in the stock: named on T1's feed line, now on T2's). The own hole's cost: its own checkpoint (counted asks, 4 between yields, the pose restored; Codex R490) — 16 pairs, a frozen clock: 32 → 4 asks between yields.

**Evidence:** `cutRule.test.ts` (the table, the stub never asked from UNRESOLVED), `fedPath.test.ts` (a 1-D integer reference on 20 000 random lines: 0 of 13 000+ negatives excused; ladders; the worker copy's channels), `stockMute.test.ts` (70 cases through the real sweep and the contact view; red at 55851502: 40 of 70, the other 30 the behaviour the base already had — `docs/reviews/stockmute.red.txt`); the tables compared column by column across yields at every ask, 8 ms, a frozen clock and an interleaved sweep, the comparison itself red with unchanged row counts (Codex R490 MT490-01); the shards' tables per pair, every column canonical (references as structure) — exact for identical stock pairs, within named bounds (a sample 0.25, a bisected end 1e-3) for pairs of different geometry, the same comparison red at one changed value in each of its 16 columns and at a broken reference structure (R500: an interval naming another episode, a chain beginning or going on in another pair's) (until R497 MT-I53 A the shards were compared by flags and two decimals of enter / exit only, and this entry claimed more); a cancel raised by the first ask lands within 4 asks through the worker's pump. The paths of plan v2 §4 (`stockMutePaths.test.ts`): a range from every clear rapid point lists the full sweep's findings after it; generations of 1 / 2 / 3 shards unioned with reruns of 3 / 4 / 2 keep every earlier event and key; the entry move into the stock and a program's first rapid there are ONE contact, a first feed machines; 4 and 16 stock pairs through `collisionWorker`'s own run write the direct sweep's tables, ≤ 4 asks between checkpoints, an abort within 4. And over the real hand-over (R497 MT-I53 B): a pool of two shards running generation 0 fails mid-run, the coordinator hands over its coverage — exactly each shard's own last word, short of its end, in the message and in the publisher's held generation (R500) — and last word and reruns as generation 1 on one core; the publisher's shown view keeps every earlier key, adds the new rapid findings, keeps the G83 silent and ends equal to the single sweep's findings (a fallback keeping its generation is red there). Red proofs: `docs/reviews/stockmute.mutations.py` / `.txt` — 35 mutations, each red at its rule (31 at the integrated head, 4 after R500), two named equivalent (the 2 × margin rule's "never while MACHINING": the cutting block's own step already left MACHINING on such a sample; the boundary's pose restore after a checkpoint yield: no ask reaches the boundary's note — 80 random programs with tool, offset, relabel and unknown-start boundaries reach the search back and the boundary, `HoleWork.checks`, and ask there never, `sites`). Two protections apart (R490): the sweep-level guard of "never asked from UNRESOLVED" counts the QUESTIONS (`HoleWork.questions`, before the open body's free-side test), not the fed-path asks — the free-side test answered a question from UNRESOLVED itself and hid the mutant; the deferred break is held by a range that begins inside a feed contact (the old tool's rapid in its own contact, re-sampled after the change, read as a begin without the deferral).

**Codex R497** (MT-I52, P1, found in review): an entry traced back into a probe's braking range counted as a feed contact — with a feed approach that muted the near stay, a rapid into the stock after the range was silent (8 of 32 in Codex's class; at the base too, against the agreed "a range proves no begin"). Now the contact begins at the range's end, as the move after it; the class is a guard. Q4: the fallback floor for re-samples below a discontinuity is gone — the floor is set at the first note at or past it, its invariant counted (`belowFloor`, 0).

**What the operator sees** (only on a model with a stock body; the shipped 3-axis model has none): the false rapid collisions on feed lines at R ≤ 2 become near misses, a G83 along a program axis is quiet, a rapid re-entry sideways into a slot or after a separation is a finding whatever the retract height; T2 in T1's hole is a finding on T2's line.

## 2026-11-25 — TF-2: LinuxCNC asked to load the tool table file (plan v3, Codex R479 agreement)

**Why:** after a hand edit, or a committed write that was not loaded, rule R refuses every edit until LinuxCNC's table and the file agree again; the ways out were "restart" and "full import". The operator can now compare and ask LinuxCNC to load the file it has — one request, on the connection the comparison was made on, no file and no library written.

**What is claimed, and what is not (MT476-01):** a load is a path job io runs later, "sent", an echo and DONE prove nothing, and — Codex R478, measured with the upstream code — `SET_OFFSET` puts before it saves: a dropped load beside a foreign write of exactly the differing values whose save was refused leaves the same values and the same file as a load, with another pocket. So the vocabulary has "requested" and "shows the file's tool values", and neither "loaded" nor "confirmed" as an outcome; TF-2 ends and hides no open-write note (it rewords it by cause). The positive note belongs to the READ on screen (MT478-01): another owner under the same path, or a read that does not show it, ends it for good.

**The order of causes (MT476-05)** is one list (`tool_proof.load_refusal`): what is wrong with the file before the changer's scope (whose line invents no way out), the file before an unknown controller.

**Decided while building, named to the reviewer:**
- *"LinuxCNC reads this file otherwise" stands LAST in the form group*, not at the `#` line's place: `home_tools` cuts T / P to int32 and takes an unread line's `P`, so the general words shadowed "past LinuxCNC's integers" and "not readable", whose rows could never be reached (the guard "every row red without its clause" could not hold). The refused set is the same; only which words.
- *0 bytes are "No tools in the file — restore it"* (the plan's E), not a cut file (its B would catch it first: an empty file has no final newline). The edit's refusal on a 0-byte file changed with it ("File incomplete — read again …" before).
- *An abort before the write began sends nothing* (§1.5): the section is told of the cancel and refuses at its last word; an edit's section still runs to its end.
- *The `complete` basis is looked at ONCE, at the bound* — no poll of 10 ms through 2 s: the values match all along, a look in between decides nothing.
- *Tool numbers no table may hold are not spelled out* in a reason ("A tool: pocket is past …"): T-2147483648 ran past 60 characters.
- *The acknowledgement and the stale / refused note stand outside the dialog's scroller*, above the actions.
- *The focus stays at the pressed "Load table"* while it compares: a disabled button dropped it to the page, where Space is Cycle Start.

**Codex R491 (review of the build):** the four questions answered yes (the order, 0 bytes in E, an abort before the begin sends nothing, a refused request leaves the confirm open). *MT-I47:* the commit judged LinuxCNC's table and spindle tool on its own read and then the shared admission polled again — a spindle tool or a table newer at that last poll (T5 in the spindle while its removal was confirmed; a T9 only the newer table holds) was not judged for them. Now the comparison runs INSIDE the last admission on its own poll (`_write_admission_refusal(controller=)`): one controller state decides standstill, the prepared tool, the interpreter, `memory`, the spindle tool and the removed set; the file's bytes are read once, before it. Guards: the three changes at that poll, the controls (unchanged; changed already before). *UI:* 0 bytes say "File read empty — read again; if it stays empty, restore it" (what an io save shows for an instant); a refusal that says the comparison is outdated ("The file changed", "LinuxCNC's table changed", another owner, the removed set, changed under the read) closes the confirm ("Check again first") and withdraws the acknowledgement at once, before any ping.

**The writer's line, one hole closed (found at the tool guard's merge):** `_tool_line` converted P / Q with `int()` before its finite check — an infinite one raised OverflowError, a NaN a bare ValueError, not the named refusal (nothing was written). No path of the suite makes such a row (the parser reads whole numbers only, STAT's are C ints), so it is pinned, not reachable. Beside it a reachable one: an integer word with more than 4300 digits (Python's conversion limit) ended the whole read with a bare ValueError; it is an UNREAD line now, named.

**The admitted set is slightly LARGER than plan v2's** (R479): a `#` line with a `P` word behind the last tool takes an index no tool loses, and is admitted; before or between tools it is refused. Codex's nine files are in the golden; v2's counts speak for v2's set.

**Operator (2026-11-25):** Q-TF2-1 yes — the load may remove tools: listed, the switch, the red button, never the tool in the spindle (`tool_proof.REMOVAL_ALLOWED` stays on); Q471-1 yes — TF-2 before the next machine update.

**What a user meets after the first start with it:** nothing to set up. A hand edit of tool.tbl: make it with no tool prepared, then Tools › More › Load table (or the button in the note) BEFORE any measurement — a G10 L1 (every M600 / tool measurement) rewrites the file from LinuxCNC's old table and the edit is lost. The file's form is now judged where it blocks: a Windows line end, a line past 255 bytes, a tab or a letter past ASCII before the `;`, a `#` line with a P word in front of a tool — each named with its line; comment a tool out with `;`. The offset in effect stays until the next G43. Pockets and remarks are never shown. A page older than its gateway (or the other way round) says "Gateway lacks this — restart it"; reload the page after the update.

**Its own step (R479):** the ordinary edit's `reload: confirmed` is V alone, as weak as before for a pocket-only edit; a shared helper did not change its wire contract.

**Evidence:** `test_tool_load.py`, `test_tool_load_gateway.py`, `toolLoad.test.ts`, `toolTableRead.test.ts`, `tool-load.spec.ts`, red `docs/reviews/tf2.red.txt`, mutations `docs/reviews/tf2.mutations.py` / `.txt`, golden `docs/reviews/tf2.golden.py`, native `docs/reviews/tf2.native.py` (run by the coordinator).

## 2026-11-25 — Tool shapes, bell 1: one reader, one canonical drawing, the evidence — under today's cylinder contract (P6-c, machine-day F8; plan v8, Codex R477 / R480 / R482, agreement R485)

**The goal (F8).** The simulation draws a tool never loaded in the session as the table's cylinder and checks that cylinder; the library's shape of it is known to the Tools tab only. Agreed order: no library shape is SHOWN in the simulation before its sweep CHECKS it. Bell 1 is the infrastructure under today's contract — the scrub marker, the sweep's body (the table's pin) and the Check basis card keep exactly what they say today (`tool-shape-sim.viewer.spec`, with the control that a tool loaded once still draws from the session). Bell 2 adds the body, the card and the marker together, on the merged stock-mute package.

**One reader, two outputs.** The Tools tab and the strip each read on every ping, and every reply carries every mesh. `toolTableStore.ts` reads once and hands ONE composed reply to two outputs that never read each other: the current read (rows, edits; a failed one shows none and names no table) and the evidence (`toolShapeRecord.ts`: rows rule R proved, under one binding — table, LinuxCNC instance, units, library revision). Not shared on purpose: a failed read must clear the tab, and must not make a paired shape unpaired. `get_tool_table {have_library}` lets the gateway leave out the six form payload fields — by NAME (two are objects; a description falls back to the row's remark, so no scalar may come from a cache). A `same` the page cannot complete is delivered to nobody; ONE full read replaces it.

**The field has no bound in the command schema** (plan v8 §5.2 named one): `handle_command` → `_handle_command_impl` answers `get_tool_table` with the other read-only commands at its top, and the only `validate_payload` stands after the gate check further down, so an entry would claim a bound nobody asks (built, tested on that path, taken back). The gateway compares it with this read's revision and does nothing else with it; anything else is "no match" and reads in full (`commandShapes.test.ts` UNBOUNDED, with that reason).

**One revision per file state (step 0).** `library_rev` ran on EVERY read: canonical JSON and sha256 hold the GIL — 76 ms of the event loop for one imported mesh of 200 000 triangles, in a thread the same. `ToolLibraryStore.rev_of` keeps it by the section OBJECT its cache answers (one per file state and INI; the writers change a copy). The first one per file state stays one block (named).

**A form is normalised once, and a refusal is content.** The decoded lists belong to the normaliser alone and go tool by tool. Above a bound (100 000 vertices, 200 000 triangles, 2 048 points, 512 segments, 64 MB a library) or with a value the drawing cannot have, the record says why: "Shape too detailed to draw" / "Shape not usable" in the row and the editor, the table's cylinder drawn (today it drew the oversized one: a named change above the bounds), the fields stay editable, nothing is read again, and it is never "no library shape". A holder is refused on its own. A shape that only the DRAWING cannot make (a field of 1e39; none of 60 000 random parametric tools) is said where it is drawn — the editor and the hover preview —, not in the row: a row draws nothing. The live marker draws the cylinder for it and traces `viewer.tool_shape_unusable`.

**One canonical float32 source.** `toolDrawing.ts` rounds each coordinate once and writes three's lathe itself, with the quarter turn as an exact axis swap: three's rotation matrix mixes the axial value into y (4e-5 mm at z 1e12, Codex R480), and a body built beside a drawing would not enclose it. Value-equal to `LatheGeometry` + the swap over every shipped tool, mm and inch. Positions and normals are kept, UVs are not (no material of a tool has a map): ≤ 19.2 MB a drawing at 400 000 vertices over all its parts. The tab's preview and the live marker move by at most 6.1e-6 mm against before; the mesh is bit-equal.

**The work is asked before it runs (R485-H1).** A step checked its budget AFTER a column, so a column of 4 097 points with its index was one step of 28 000 operations. Every vertex and quad now asks against what is left (`spent`), a column goes over steps; the guard watches the ARRAYS fill between two yields, at 600, 800, 2 000 and 4 097 points. An ordinary library is made at the reply, inside one 4 ms slice: a notice that came a frame later moved the rows under the loaded tool's mark.

**What an end lets go of.** `dispose()` frees the renderer's copy and keeps every array, and an aborted generator is suspended with its arrays in hand. An entry's end drops its geometry objects and its source and returns its job; a full collection proves it with the handle and the job still referenced.

**Named, not built here:** the wait before a check (§1.7), the body and its numbers, the groups in use, the retry after a `partial` read and the marker's activation are bell 2; parametric profiles are not bounded by their predicted points in the tab (today's behaviour — the cache bounds them); a first full decode of a library with a maximum mesh stays one task (24–26 ms on the VM). **Owed before the bells' merge:** browser times with the GPU upload and the first frame, Firefox, the N100; nothing here was measured on the machine.

**What an operator sees after this is deployed.** The simulation, the collision check, its findings and the Check basis card: nothing. The Tools tab: the same rows and notes; a library entry the page does not draw says "Shape too detailed to draw" or "Shape not usable" in its row and the editor (a holder "Holder too detailed to draw" / "Holder not usable"), the preview and the live tool show the table's cylinder for it, and it stays editable. A number given as decimal TEXT ("60") is drawn as that number (Codex R492 Q1); other text ("60 mm") is "Shape not usable" — before, JavaScript's coercion drew something of it. No shipped tool is (at most 51 points, 932 triangles, 16 segments), FreeCAD's importer cannot write a larger mesh, its standard profiles have some hundred points at most; a library edited by hand or by another tool can. A very large library shows "Loading shape" in the editor and the preview for a moment. The strip's read failure uses the tab's words ("No reply from the gateway — retry"). No config, HAL, INI, variable or preview schema changes; a page and a gateway of different versions work together (an older gateway sends everything, an older page asks for everything).

**Evidence.** Unit: `toolTableStore`, `toolShapeRecord`, `toolForm`, `toolDrawing`, `toolShapeCache` tests; gateway: `test_tool_have_library.py`, `test_tool_store.py` (one revision per file state); browser: `tool-forms.spec`, `tool-shape-sim.viewer.spec`, `tool-table-read.spec`. Mutations: 141 of 141 red at their rule at 5b85be0b, on TF-2 (R492: 118 → 133, R494: → 138, R495 and the integration: → 145, R498: the ten of the raw path's own checks gone with them, six of the one admission added → 141), every guard green on the unmutated tree first (`docs/reviews/p6c1.mutations.py` / `.txt`); red at the base: `docs/reviews/p6c1.red.txt`.

**After Codex R492 (2026-11-26).** *MT-I48:* the library admitted a record by its payload alone — its base (1 kB, the note), its holder and a refusal's own record were kept uncounted, and a shank or a holder never asked the room: Codex's 18 meshes, one that fit by its payload but not with its record, and 32 shanks kept 67 240 956 B. Now ALL of a record is counted before it is taken over, in ascending T, with the bases of the rows still to come reserved; what does not fit is refused ("library"), a holder dropped on its own; rows whose base no longer fits (some 21 800 of the longest notes — more than a table has) share one refusal counted once. *MT-I49:* `retain` walked the map only — a private 33rd build, running or waiting, finished and called back after a binding change; now every live entry is decided, a finished owned drawing lives until its release. *MT-I50:* a tool with no record of the library fell into the pair check ("tool row not confirmed"); it is "shape not read". *Q1 (answered yes):* a number given as strict decimal text is that number — in the record, in the preview's notice and in every drawing, the live tool's raw metadata too (`numericMeta`); any other text, an exponent past any number, a space or a unit is "Shape not usable", never `parseFloat`. Mesh coordinates and profile points stay numbers only (an importer writes numbers there). Guards in `toolForm.test.ts` (the exact edge, Codex's library, the shared refusal, text), `toolShapeCache.test.ts`, `toolShapeRecord.test.ts`; mutations in `p6c1.mutations.py`.

**After Codex R494 (2026-11-26).** *MT-I48 rest:* the shared refusal was reserved twice — booked as taken AND in every row's reserve —, so at the exact edges (65 537 rows without a note, 21 846 with notes of 1 024 characters) T1 found no room and the store dropped the library (`tools.forms_failed`). It is booked once; the edges hold exactly 64 MiB, settled. *MT-I51:* the live tool's raw metadata (the status's `tool_meta`) had its nested numbers drawn by JavaScript's coercion — " 16", "0x10" and "16\t" were a shank segment of 16 while the store refused them. `numericMeta` passes every nested number a raw drawing path reads (shank segments, a form mill's ends and centres, the holder's) through the one gate: decimal text is its number, any other text names its field and the table's cylinder is drawn; a holder's bad text drops the holder alone; native profile and mesh coordinates stay numbers only. Bounded: O(segments), once per drawing, nothing per status tick (the live marker rebuilds on a new metadata object only). The machine-library check (`library_check.mjs`) now compares today's and the new drawing as GEOMETRY, vertex by vertex, no longer by its extent.

**After Codex R495 (2026-11-26).** Two rests of MT-I51. *Required values:* a present shank segment's height and diameters and a form mill's end and arc centre are REQUIRED — "" (or null) there was null, drawn as 0 (a segment vanished, a coordinate became 0) while the store refused the form; now it names its field before any arithmetic. An optional scalar "" keeps its default. *The branch drawn:* the raw check ran over every nested list before the branch was chosen and refused a valid native mesh or profile for an unused shank or form profile; `numericMeta` now chooses the branch as the drawing and the store's form do — native mesh, native profile, a form mill's profile, else the shank — and checks that one whole; the others are neither drawn nor a reason to refuse; the holder stays apart. Guards: the five counter-cases of each, the store's form and the raw drawing compared, red at a31eb9d6 (A and B) and at 7c673fd6 (A).

**After Codex R498 (2026-11-26): the end of a class.** Three rounds (R494, R495, R498) found the live tool's raw drawing path and the store admitting a row differently — text, required values, the branch, and now wrong JS types in optional numbers (`true`, `[16]` drew as 1 / 16) and a branch's presence (`native_mesh: {}` / `[]` / a mesh with only one of its lists threw a TypeError into the live marker). The raw path kept its own checks beside the store's. Now there is ONE admission: `drawableToolGeometries` — the one entry for every drawing of a tool's metadata — passes the metadata through `toolForm.admitToolMeta` (the record `formSteps` makes of that one row, at once, within the row's bounds) and draws only an admitted record; a refused one is the table's cylinder with the store's reason ("shape not usable: oal"); a form the admission made already (the tab's record) is taken as it is, so a record admitted again is the same record. Any exception of the admission or the drawing is the named cylinder, never a throw into the live marker (the shape cache's jobs likewise end as "shape not usable"). `numericMeta` and the raw path's own checks are gone. The admission of one metadata object is kept per object and unit: once per metadata change, never per status tick. Guards: Codex's probe case for case (C 15, D 15 with the controls), R494/R495 again through the one admission, any exception, the re-admission, and a property over 4 000 random rows from the store's field grammar (wrong JS types, absent, empty and mixed branches) — the store's kind and reason, the same geometry both ways, never a throw. Red on 606003e0's drawing path: 42 (`docs/reviews/p6c1.r498-red.txt`).

**On TF-2 (integrated 2026-11-26, Codex R492 Q3).** TF-2's notes — the write note's head and tail, the load request's note, the "Load table" offer — read the view's `owner`, `loadRefusal` and `rev`. With bell 1 they come from the store's applied read: the panel decides what stands (the owner last named, a written table's outcome, a load request's result) in ONE watch on `applied`, the read that follows, never before it; a `same` read adds exactly the six form payload fields and nothing of the read itself from a cache (`toolTableStore.test.ts` "the read's own fields beside the forms": full, a resolved same, a read error, an older gateway, another owner, a late reply). The mock's library revision follows its tools' content — a constant one was the same library to the page's form cache.

## 2026-11-26 — The start question: one rule at entry, record and write (start message: machine day F14 + P2b-F2; plans v2 + v3, Codex R502–R505, agreement R504)

**Operator decision (2026-11-25 Q1):** no 90 s wait — a message at the start that the check is not finished, with the choice to start at once; Cycle Start and Run from line alike.

**Decided (plan v2 + v3, R504 where it differs):** ONE rule (`start_ask.decide`) at the handler's entry before any write, at the run record and as the AUTO write's last admission term with a publication fence; consent redeemed once into a proof bound to attempt, connection, program, action, start line and job; `limited` its own kind and dormant (Q-S6); the run from line's entry ask for its frozen job answered `unchecked` by the page; `rfl: "accepted"` + `seq_id` for the sequence, `auto: "written"` for the direct path; an unchecked-covered publication change after the record downgrades the record. The job key from the worker message with an explicit exclusion list; reuse of a finished idle main result only. R505: Abort / E-Stop void every open ask in the reader's synchronous step (S1), the owner told by attempt and ask (S3); the disposition boundary words (S2) — no "cancelled before admit = no write" anywhere. Full form: safety-and-permissions "The start question", scrub-and-run "The run check at a confirmed start".

**Operator defaults assumed by the coordinator (to be confirmed):** Q-S1 the dialog as rendered; Q-S2 run-from-line variant A; Q-S3 nothing starts by itself — the button becomes "Start" and the dialog stays; Q-S4 stage 2 not in this package; Q-S5 as plan §4.7; Q-S6 both branches behind ONE switch, default "don't ask", `limited` dormant.

**Deviations settled with the coordinator (2026-11-26):** #2 — four test modules neutralise the question's hooks (their subject is not the question); one class in `test_command_dispatch` puts them back and asserts an old client's raw start (the reload words, nothing written; red with the hooks neutralised). #7 — the entry reads no parameter file: a program whose text may write the toolsetter's keys asks there (the file is only as fresh as the last synch); the shipped 3- and 5-axis configs' `T2 M600` writes none, the TWP config's is unknown (asks — its record was unverified after every confirmed read-back already). Named for the build review: the S1 hook in the reader's preempt branch (the Abort package's stop arrival will take it over); the fence's refusal reason "start"; the switch carried in each ask; reuse of a finished main only.

**Step 0 (R1 native probe of every `run_start_check` term, VM, `dbd14cab`):** touch-off, probe-like `G10 L20`, `set_wcs`, G92, rotation, G43, M6 + G43, a tool-table row and the text on disk re-parse at idle — the next start verifies. A fixture switch with no table write has no idle edge ("another fixture" until a re-parse). An inactive fixture written by raw MDI is invisible to the gateway until the next synch.

**Found on the way (P1–P3, VM, `dbd14cab`; runs in `~/claude-work/start/step0/runs/`):** an abort before the program's first move, after the interpreter read ahead to M2, leaves the STATUS in the old fixture while the interpreter is in G54 — the queued `EMC_TRAJ_SET_G5X` dropped by `emcTaskAbort`'s `interp_list.clear()` and not re-sent by `restore_from_tag` (the tag is the last move's, before the program). The program without a fixture word then ran in G54 (machine X10 Y10, G55 would be X58.11 Y41.58) while the status, the DRO and the strip showed G55; a G55 preview made after the abort was VERIFIED — a false Clear. The DRO touch-off then wrote G55; MDI G54 (the strip's WCS choice) did not resync; `set_wcs` on G54 did. Stale too: `g5x_offset`, `rotation_xy`, the tool offset; G92 followed (a candidate from source: the restore's group 16 compares the tag's G92.2 with the interpreter's −1 and executes G92.2 after the queue drop — to be measured). The status's own `gcodes` names the interpreter's fixture. **Codex R507:** build the contradiction term at the ONE rule (`coordinate_state_contradiction`: the explicit G5x map, G49 against the full tool offset vector, "Controller coordinate state is inconsistent"; entry, record and the write's last term on its own poll); the term alone does NOT release the merge — the start package also carries the unconfirmed-coordinate-basis rule (F-G5X step 1, planned apart; its plug-in `_coord_basis_unconfirmed`). #7's unknown write set says "Toolsetter inputs cannot be confirmed before start". The fix of the state itself is its own package.

**Evidence:** `test_start_ask.py`, `test_start_ask_gateway.py`, `test_command_dispatch.py` (the class above), `test_bulk_pipeline.py` / `test_gateway_util.py` (the status term with the P2 / P3 states), `startAttempt.test.ts`, `startCheck.test.ts`, `colJobKey.test.ts`, `checkBasis.test.ts`; `e2e/start-ask.spec.ts`, `e2e/start-cost.spec.ts` (the cost in real time: 15–62 ms longest task idle, through the hold and the ask, at the dialog — no long task); the natives of the `start` variant N1–N7 and run from line (VM, 2026-11-26, `~/claude-work/start/natives/runs/`; drivers `docs/reviews/maschinentag.start-natives.*`).

**Code review R517 (2026-11-28; findings MT-I54–I56):** MT-I54 — a failed entry poll is never a verdict on the status object's old values: one bounded re-read, else `verified: false` "controller status not read", the question at the entry with nothing written (Start, Step from idle, run from line; `unchecked` still starts). MT-I55 — a program change or a run begun during a SENT start is recorded on the attempt: its own ok / accepted still decides (R504's sequence untouched), an ask it brings back opens nothing and the run from line's automatic consent is not sent. MT-I56 — the take-over of a finished idle main result sets its own context bound to the run record (the run's start, its start joints, the same publication) and the card names the take-over; the agreed browser proofs with a real worker, the final notes and the card are in `collisions.viewer.spec` (unchanged; eoffset enabled at 0 / another / unread; a tool dimension; a model change; the run's own beginning; the release at end, abort and a connection change).

**Follow-up review R522 (2026-11-29; MT-I54 and MT-I56 closed, MT-I55's cases fixed; new MT-I64):** the late-question check counted every busy interpreter as "a run began" — the start's OWN preparation (the skip flag `#3116=0`, the toolsetter values) writes MDI before its record and AUTO write, so the valid ask at the record (publication changed) ended "superseded" with no question and no reason. Now only a PROGRAM run — its run record sent, AUTO, the interpreter busy, by its run id (App `programRunId`) — or a program change marks a sent attempt; a busy interpreter alone closes an OPEN question only (`machineBusy`). Codex's preparation probe: red at bfabf7d9, green now.

**Follow-up review R524 (2026-11-29; MT-I64 closed; the MT-I55 rest):** "a run began" waited for the run record AND a busy interpreter NOW — a short foreign run whose record the page first saw at idle (or `sending` → `sent` both at idle) marked nothing, so the late ask opened and run from line sent its automatic consent. Now a run record that turns SENT is the event, by its identity (App `programRunId` → `runSent`); the run known at the send is none, another connection's view counts for nothing; `sending` alone and `unsent` prove no run; `runInProgress` keeps its viewer meaning. Codex's short-run probe: 6 red at a7222796, 0 now.

## 2026-11-29 — The start question × F-G5X step 1: the entry predicts the read slot (integration)

**Problem (found at the integration):** the start question's ENTRY decides before any write; F-G5X's read slot runs after the preparation, before AUTO. After any program run (ALL booked) and on the first start of a fresh instance, the entry found the basis unconfirmed and asked — the slot that would confirm it never got its turn (against operator Q508-1b), and an `unchecked` consent was followed by a read that verified the run anyway.

**Decision (coordinator, from the agreed F-G5X v5 §1.1–§1.3 table — no operator question):** the entry predicts the slot (as the toolsetter prediction): PYTHON path, capability `untried`/`ok`/`failed`, START need UNCONFIRMED, no redeemed `unchecked` consent, Cycle Start / Step from idle → no question at the entry; the slot's read decides at the record (CONFIRMED verified; INCONSISTENT the record asks with the finding; a failed read → `failed`, the record asks). PATH UNKNOWN, DETECTOR, `error`/`unavailable`, a known INCONSISTENT → the entry asks, nothing written. A redeemed `unchecked` → no read, unverified. Run from line unchanged. The page shows the coordinate reasons verbatim (they were all "Preview is not the start state"). The start branch's None stub is deleted; one definition, guarded.

**Evidence:** `test_start_coord.py`, F-G5X's `TestStart` with the real hooks, `test_bulk_pipeline` (`coord_pending`), `startCheck.test.ts` (the reasons verbatim, ≤ 60); mutants: pending never, without the capability check, for run from line, for a known INCONSISTENT; the slot reading under `unchecked`; `run_start_check` ignoring `coord_pending`; the page without the verbatim pass-through — each red.

## 2026-11-26 — F-G5X step 1: the coordinate basis is protected, not repaired (plans v1–v6, Codex R508–R513)

**Decision.** The gateway owns ONE ledger of what it knows about the frame
LinuxCNC's interpreter applies; every own write books its possible effect
before it, by NML operation; only a FULL component read through the
interpreter's Python binding confirms. A config without `[PYTHON]` (DETECTOR
path) never reaches CONFIRMED: under the default `active` delivery its
Touch-off and Zero are refused in every state and every start is unverified;
`interim` (explicit, Q511-1) keeps the dbd14cab touch-off there. The shipped
3- and 5-axis examples get a `[PYTHON]` section pointing at the shared asset
`examples/sim_config/python/read_toplevel.py` (install_examples, ownership
per INI, opt-out `--no-python-read`).

**Why.** An abort drops queued coordinate messages: the status then shows
other offsets than the interpreter applies — a start was recorded VERIFIED
while the machine went to X14.0904 Y10.8335 against a preview at X10 Y10
(native, dbd14cab). Three rounds offered a confirmation without a full read
(a poll sequence, the parameter file's inode, a point compare); each was
refuted (R508–R510). A point agreement proves nothing about the path that
follows (R510 A: R90 vs R0 agree at the origin).

**Not in this step.** The automatic recovery of the STATUS (step 2). The
start's ask and consent belong to the start package (feat/start-ask); this
branch supplies the seam `get_coord_basis_unconfirmed` at the same place.

**Merge consequence (plan v5 §8).** `active` on the operator's machine
(no `[PYTHON]` as of now) refuses Touch-off and Zero; development reaches
the machine before every start — the merge waits for Q509-2 or Q511-1.

Details: docs/architecture/safety-and-permissions.md "The coordinate basis".

## 2026-11-26 (evening) — F-G5X: the operator's decisions — fewer messages, the read at every start

**The principle (operator):** "Reduce messages. They confuse a plain
operator. Only when truly necessary. Otherwise design the software so the
need never arises, or take the safe decision ourselves."

- **Q509-2 yes:** `[PYTHON]` goes into the machine INI (with the operator's
  go, at the update) — the machine becomes the PYTHON path.
- **Q508-1b yes:** a start from ON+AUTO idle detours AUTO → MDI → read →
  AUTO (NR7: both switches on an empty queue have no coordinate effect).
  "Run to M2, then start" never asks.
- **Q509-1 / Q508-2:** no calm "not confirmed" line, no row mutes, no
  tool-length notice. A mark only on a real finding, loud and short; the
  strip title `G54?` only then.
- **The check's verdict:** on an unconfirmed basis no Clear and no notice —
  no verdict word (replaces plan v3 §10's "Check basis not confirmed"; the
  "no Clear" contract stands).
- **Offsets → Read:** only in capability `error` — the one state where no
  read runs by itself and the touch-off stays refused (v5 §2.2: a
  deliberate read is the agreed retry).
- **Q508-4:** the foreign-command handling stays (other machines may run
  halui); it causes a re-read, never a message.

## 2026-11-28 — F-G5X R520: a read-back belongs to its Link; one neutral AUTO reason for the reads

- **The named-row read-back** (set_wcs / clear_wcs) adopts into the table
  only while the Link its write went through is still the published one —
  re-admitted under `_link_lock` after the read's last await; the answer
  judges the Link again after the stamp. A changed connection is said as
  such ("Work offset written — connection changed, not read back"), never
  as "not written" (Codex R520 MT-I57 Rest A).
- **`parameterRead`'s AUTO reason** is "Not readable in AUTO — switch to MDI
  first": the class serves the G30 Refresh and the coordinate Read, and a
  G30 text at the Offsets' Read suggested a G30 operation (Codex R518/R520).
  One class, one text — no per-command reason map beside
  `GATE_REQUIREMENTS` (its decision and its message stay one table); the
  control names what it reads. Capture and Save keep the G30 text.

## 2026-11-28 — The central Abort in the banner; the stop lane, the reply outbox, Q505-1; `nostatus` (plan R505 v1 + R506 v2; Codex R505, R506, R514 Part 2; operator 2026-11-25/26)

**Decided by the operator (2026-11-26, evening):** the strip stays as it is; only the banner Abort is built — always there, always live, the size of the other banner buttons (Q-O8/Q-C10: no 44 px floor), stopping program/MDI, jogs, homing and the spindle also when those controls are out of view; Q505-1: an Abort drops on OTHER screens everything still queued except the stops. **Dropped:** v1 §5 (fixed Safety/Jog, the window from Setup, G0/G1, H2, the Stop column, the jog Stop in the dialog scope), v2 §6, the 44 px floor; F-XZ stays its own follow-up.

**Decided in the build** (docs/architecture/safety-and-permissions.md "The central Abort"):
- **ONE predicate for every queue** (`_dropped_at_stop`): the sender's own queue follows the same rule as the others' — its queued re-arm now drops too (it was kept with every `arm`). A queued disarm stays with its owed jog stop (R514); an in-flight `arm` of either kind is never cancelled.
- **No notice on other screens.** Their ended jog gestures end silently (`reason` = the stop's kind); v1's "Jog stopped by an abort on another screen" is not built (the operator's messages principle, 2026-11-26). Their dropped commands still get "Superseded by abort from another client" — that a command did not run is necessary.
- **No HelpIcon in the slot**: its text was Q-O6, unanswered.
- **The joined words** are R506's "Abort queued — outcome not reported" (v2 §7's "Abort already pending" withdrawn).
- **Disconnect:** a disarm IN FLIGHT finishes (its jog stop is owed — R514); a queued one is dropped (the disconnect's own jog stop covers a client still armed); `arm` is never handed off.
- **The worker's outcome per request** is posted only for a TRACKED send (`sent`); drops and failures always carry the `req_id`.
- **Real browser zoom** (R505 Q-C8): Chromium HEADED with the profile's default zoom level 150 % (headless ignores it) — `lcnc-webui/scripts/bannerAbortZoom.mjs`. Measured 2026-11-28 (`~/claude-work/abort/zoom-run/zoom.json`): devicePixelRatio 1.5 and the zoomed CSS width (848 / 661 / 595 px) at 1280 × 800, 1000 × 800, 900 × 1200; the Abort present, enabled, whole (13 points) and at one rect in rest, running, paused, E-Stop, trip and all actions — except, at first, 900 × 1200 "all actions": the banner started 14.7 px lower. **Found and fixed:** the header's LinuxCNC pill showed "LCNC error" (lcncError) instead of "LCNC: -" / the configuration's name; the narrow header wraps by its content, the wider pill added a row. A first fix stacked its labels in a `stable-width` — one width in every state, and the re-run under real zoom had the Abort at one rect in all six states; but it reserved the error label's width always, so at 595 px the header was a row taller in EVERY state (round gate 4: two `layout.spec` 6-axis portrait 150 % cases lost their room). **The fix:** the pill's words never change with a state — the configuration's name (or "LCNC: -" before it is known); an error turns it red (`title` "LinuxCNC error — the banner says what"), and the banner says the error in words. Guard: `banner-abort.spec` holds the banner's TOP equal across every banner state, also at 595 × 795 CSS px desktop density (the measured zoomed portrait); the reverted pill is red there. Not covered: a gamepad connecting or the keyboard shortcuts switched on add an icon pill to the header — a device or setting event, not a banner state; reserving their place would leave a visible gap (not decided). **The helper cases under real zoom** (dialog + keypad, text keyboard, number keypad) did not complete: a harness limit — the headed window on the VM's display renders NO animation frames (proven: two rAFs never come within 2 s, `visibilityState` visible, also with Chromium's occlusion switches off), so Playwright's stability wait never ends and Vue's out-in transitions stay on their load-time text (the "DISCONNECTED" seen there); every layout read was live. Covered at 100 % by `banner-abort.spec`; under real zoom owed on a display that renders. Firefox: no drivable default-zoom path found (the global default is a content preference; a persistent BiDi profile with it did not come up) — owed.

**Integration seam (start message S1/S3, `feat/start-ask`):** `_void_start_asks_at_stop` (step 3 of every arrival) becomes `_void_start_asks(by)`; `_tell_start_asks_voided_at_stop` sends `start_ask_voided` through the outboxes (the start package's awaited send moves there). N9's `seq_id` on `rfl_status aborted` comes with that package.

**Evidence:** `test_stop_lane.py`, `test_ws_command_worker.py`, `test_jog_lease_gateway.py`; `lcncWs.stop.test.ts`, `statusStore.test.ts`, `stopOutcome.test.ts`, `wsWorker.test.ts`, `permissions.test.ts`; `banner-abort.spec.ts`, `dialogs.spec.ts` (the Abort stays in Tab reach after the run ends); the mutation list `~/claude-work/abort/mutations.py`; natives N8/N9.

**What the operator sees after this is deployed:** an Abort at the banner's right end in every state (today only while a program runs or pauses), at one place, the size of the other banner buttons; a tap or a 2 s hold fires it on release; a press without a connection says "Not sent — no connection to the gateway" at the button. Before the machine's first status (and after a reconnect) the banner reads "WAITING FOR MACHINE STATUS" instead of "MACHINE OFF", the Safety strip's words "—". Another screen's queued command that had not run when someone pressed Abort does not run afterwards ("Superseded by abort from another client").

**Codex R525 (2026-11-29) — corrections:**
- **MT-I65 — the configuration's name lands between presses.** The first `viewer_init` (and a reconnect to another configuration) arrives at any time; the Abort is operable before it; a longer name wrapped the narrow header and moved the HELD Abort 16 px at 556 px. The pill's words follow `heldThroughPress` (`lcncLabelShown`): they wait until every press has had its click — not the Abort hidden before the first configuration, no reserved width (that added a row at 595 px, round gate 4). Its colour may change at once. Guard: `banner-abort.spec` "lands between presses" (sweep 548–700 px with the unpressed move as precondition, the real first receipt held in the worker and let go under a held mouse, a reconnect with another name).
- **MT-I66 — the button owns its request past the promise.** The 3 s timeout ends the wait, not the ownership: a late transport word (`dropped`, `send_failed`) or a late refusal of an owned stop is a protocol entry (`log`), never an ordinary unowned error; the button keeps "No reply"; no retry. The registry is bounded (64) and connection-scoped: it ends with the word it waits for, with the close of the connection the stop was SENT on, with its worker. Chosen over acting at the control: the latest press already answered, a late word changes no instruction ("press E-Stop if it moves").
- **H1 — a new worker ends the old status.** `spawned` (every worker spawn, before any open) runs `resetOnClose`; the kept bulk data stays. Not widened: `connected` / `armed` / the connection key on this dev-only replacement path stay as they were (the new connection's hello and close events settle them).
- **R1 / M10 / M11 — executable guards for the arrival as the reader's step** (`test_ws_command_worker.py` `TestTheArrivalIsTheReadersStep`): A's receive hook acts IN the step that takes the Abort frame — B's worker woken by an item never runs it (a kept `jog_stop` woken the same way does), B's handler woken in its wait is preempted before it resumes, B's stalled SOCKET (its send itself, not the outbox) never holds A's reader. Mutants red: a yield in the reader before the arrival, the preemption after a yield, the reader awaiting another connection's socket.
- **The Abort's edge on every banner background — `--fg`, the operator's choice (2026-11-29 ~09:40), a deviation from plan v1 §3.1's token.** `contrast.spec` measures the edge over every banner background (four state colours: static tint, pulse ¼-steps, both flash phases; five themes). The danger button's own edge: 1.2–2.6. The plan's remedy, a `--control-edge` ring: minimum 2.10 (light), 1.47 (dark / auto-dark), 2.78 (hc-light), 2.38 (hc-dark) — it passes in no theme. Built: a `--fg` ring on the slot (1 px outset box-shadow, the button's radius), minimum 6.16 / 6.71 / 8.33 / 8.01 — the role the slider thumbs already use to identify a control. Measured alternatives: `--danger-text` 4.25 / 3.25 / 3.90 / 3.46 (passes, keeps the button red, but is a TEXT role on an edge), `--danger` 2.51 / — / 2.67 / 2.20 (fails). Changing the token is one declaration in `.bannerAbortSlot`. **Decided by the operator (2026-11-29 ~09:40): the ring stays in the text colour `--fg`.**
- **Owed before the merge (not placed here):** the real Chromium zoom (the operator agreed to `xvfb` on the VM, 2026-11-29 — he installs it) at the final head incl. the dialog and the number / text helpers, and the real Firefox zoom — the VM's display renders no animation frames for a headed window (2026-11-28) and has no Xvfb; it needs either `xvfb` installed on the VM (the operator's yes) or a display that renders (the operator's Mac). S1/S3 wiring and N9-RFL with the start package (integ/start-fg5x).

## 2026-11-29 — F-G5X after R523: the gateway's own non-coordinate parameter writes book NONE (F1 of the joint natives)

**For the integ review — a change after Codex R523's agreement at 2dda1e8a.**
The joint-head native `20261129T121332-fg5x-5axis_xyzac-python-wcs` (F1):
after `set_wcs` on an A machine the basis was UNCONFIRMED although the
post-write full read had just confirmed it — the provenance stamp MDI
(`#5231…=`, rev 9) and the #3116 skip-flag clear (rev 10) booked ALL by
`mdi_effect`'s "any `#` is ALL" (v2 §7).

- A parameter write the GATEWAY constructs carries its origin to the
  booking (`_OwnParamWrite`, `_cmd_blocking(coord_own=…)`): the stamp rows
  (`_stamp_wcs_rows`, both MDIs) and every chunk of the var-file writer
  (`_apply_probe_vars_detail`: probe.set_vars, the toolsetter sync, the
  #3116 clear).
- Its line books NONE only when it is exactly `#n=%.6f` items and EVERY
  target is on the exact list (`coord_basis.own_param_write_effect`):
  `PROV_STAMP_PARAMS` (#5231+20(n−1) … +5, n = 1..9) and `WEBUI_VAR_PARAMS`
  (#3000–#3999). Anything else — another word, an expression, a comment, one
  target outside (a coordinate row) — ALL (fail closed).
- The stamp rows lie in the gap #5211+20n … #5220+20n of each row, which
  LinuxCNC 2.9.4 never uses: rows are #5201+20n … #5210+20n
  (interp_convert.cc / interp_find.cc), the interpreter's literal 52xx/53xx
  numbers name none of them (#5399 is M66's).
- A user's MDI never takes this path: by origin, not by pattern — a
  byte-identical `#3116=0.000000` typed by the operator books ALL as before.
- The G30 write (`#518x=`) keeps ALL: not on the list.

## 2026-11-29 — F-G5X NR natives: the applied eoffset, the cut init failure, and one deviation from v4:66

**For the integ review — after R523.** The NR natives at the joint head
2b1f61c6 (plan v5 Tests, :248) found two product faults, fixed here:
- **F-NR12:** the read subtracts the Z eoffset only while motion applies it
  (`motion.eoffset-active`, canon's own flag) — see
  `docs/architecture/safety-and-permissions.md`, "The NR natives".
- **TOPLEVEL failure:** the init failure arrives cut at 254 characters; it
  is recognised by the echo of the job's own line (`plugin_uninit`), so a
  missing or broken TOPLEVEL is `unavailable` as v5:93 says.

**Deviation for Codex, no change (v4:66, R9 of NR18):** a stored ≠ applied
active row (`#5221=5` typed, G54 applied at 0) and a program that STAYS in
G54: the start reads, then asks "another fixture table" — v4:66 expected
"verified". Reason (derived from the binding's terms, not traced line by
line): the preview parses the program from the STORED row
(5221 = 5); the run moves in the APPLIED frame (0), because nothing in the
program re-selects G54. The publication therefore shows a path 5 mm off the
real one, and the publication binding (§2.4) catches exactly that. Asking
is the true answer; v4:66's "verified" assumed a parse from the applied
row. Native: `fg5x/nr-natives/runs/20261129T144056-nr-3axis_xyz-nr-python`,
R9_stay (ask at the record, reason "another fixture table").

## 2026-11-29 — F-FLOOD: one error-channel reader in its own process; writes admitted only while it is ready (plans v1–v5, Codex R528–R532; operator Q528-1)

**The finding.** A burst of more than ~25 operator messages before an MDI's echo froze the gateway for 5 s and latched the E-Stop (measured at dbd14cab: 30 / 60 / 150 tripped, 15 did not; each trip delivered exactly 25). Cause in the 2.9.4 source: the binding's `emcSendCommand` (emcmodule.cc:233–248, 5 s :209) waits for the echo HOLDING the GIL, while task waits for room in the error channel (`emcErrorBufferOKtoWrite`, emctaskmain.cc:170–195) that only the gateway's own poller — frozen by the GIL — could make.

**The decision (direction a, agreed R528–R532).** `lcnc-gateway/err_reader.py` is the ONLY reader of the error channel, a HAL helper beside `hal_reader.py` and `hal_watchdog.py`, no automatic restart; the gateway reads its stream (`err_client.py`) and NEVER opens `error_channel()` again — no fallback (Q-F1). Ordinary NML writes are admitted only while the reader is `ready` (Q528-1 yes), checked at the write's entry and in the write thread; stops pass. Full rules: docs/architecture/safety-and-permissions.md "The message reader".

**Build readings and deviations, each named (milestone 1, coordinator 2026-11-29):**
- **A loss version after a proof.** The reader bumps the loss version on a drop after a payload got through OR after the loss state was published in a barrier answer or a cut. Without the second, a drop behind CUT(b, v = n) stays under n; the gateway acts once per version (v3 §2) and would prove (b, k] over a lost seq. A build reading of v3 §2 / R532 ("CUT bound to the current boundary change"). Guards: `test_err_reader` (drop after a cut / after a barrier answer), mutant M02.
- **A raising poll is its own seq, lost.** 2.9.4 `Error_poll` reads the NML entry (`s->c->read()`, emcmodule.cc:1567) before it builds the text (`PyUnicode_FromString`, :1580): a text that is not UTF-8 raises with the entry already consumed. So a poll that raised takes a seq of its own and is recorded as lost (also a broken channel — its polls are no progress anyway). Mutant M04.
- **The epoch's first connection gets the startup messages (deviation from v4's STREAM_START wording).** Its STREAM_START carries c = 0 and the stream holds everything since the reader started (the same ring caps; an overflow a named loss). Reconnects keep the literal cut (c = the highest seq assigned, nothing ≤ c re-delivered, the unknown loss booked once). Reasons: the operator sees startup messages (tool table, startup code errors) in the message center today; an "unknown loss → ALL + a message" at every regular start contradicts "fewer messages"; the stream stays complete from seq 1, so no proof is weakened. Guards: first connect after N startup messages → all N from seq 1, no loss; a startup overflow → a named loss interval; a reconnect → the literal cut (mutant M21).
- **"At the queue entry" is the write's entry.** Every NML write passes `_cmd_blocking`; its two checks are the entry (before the executor queue) and the write thread right before the call — beside the Link check, through the same path as `admit`. A WebSocket command that writes nothing (arm, settings) is never refused for the reader.
- **The stop class is the caller's.** `_stop_write` is set by `handle_command` for `_WS_STOP_CMDS` (the stop lane's jobs go through it) and by `_send_jog_stop` (every jog stop: the commands, the lease stops, the disarm / heartbeat-stall stop) — never inferred from the binding op (`state()` is E-Stop and Machine On, `spindle()` stop and start). E-Stop Reset, Machine On and the unload's abort are ordinary writes: locked with the reader missing.
- **The banner** names `starting` and `degraded` (a missing, stalled or dead reader); `recovering` after a loss is brief and named in the message center.
- **The observer drains in drains.** The native drivers read a read-only copy (`err_observer.py`); its `poll()` ends a drain at a sync point (a ping whose EMPTY poll began after the drain's first call, `z`, and every message up to that ping's seq) — a producer that never stops can never keep the driver's loop open.

**After the first native course (coordinator 2026-11-30).**
- **The C sink is bounded:** 4 MiB per process, the rest read, dropped and counted (`cd` in the pings, the `errreader.c_output_dropped` trace once); an oversized sink from before moved to `.1`. The trace needs no new bound: its rotation holds it (50 MB × 5).
- **The main thread writes nothing:** signal handlers first (a flag only — the trace's crash hook would write from the main thread), the trace initialised in the writer thread, every main-path line through the hand-off, the end `os._exit` after a bounded join. Guards: SIGTERM with the trace sink and the C pipe full ends the reader in < 3 s (process test; mutants M18 / M22 red), an AST guard over main / _serve / _serve_ready (M24 / M26).
- **The tests reap their readers:** every reader and fake instance a test starts gets PR_SET_PDEATHSIG = SIGKILL (`spawn_reaped`) — a test run killed by a timeout leaves none (a mutant's reader had run 6 h).
- **The reader's connection starts with the gateway** (the lifespan), not at the first page connect.
- **Loss notices per episode (a product choice for the code review).** The E = 16 native burst put five "Messages lost" lines into the message center for one burst — one per loss version, as v3 §2 acts. The operator's principle "fewer messages" decides: the message center gets at most TWO entries per loss episode — the first act at once (in the episode's own count and range), and, when the episode had more than one act, one summary at its end with the episode's count and its enclosing range ("Messages lost (45 in 17–137) in all"). The END is 2 s (`EPISODE_QUIET_S`) after the episode's last release of b with no new loss — or at once when the reader is gone / another epoch: the first build ended an episode at every release, and the native E = 16 burst at 4340369f released b three times within 80 ms (five entries again). Only the WORDS are coalesced: the ALL booking, the failing of every operation in flight and the loss records stay exactly once per loss version. Guards: `test_err_client.TestNoticesPerEpisode` — the native sequence replayed (three losses with a release of b between each, then the quiet interval: two entries), no summary before the quiet interval, the next episode in its own count, a single act one entry, the reader gone (mutants G11–G15).

**After the code review (Codex R536, coordinator 2026-11-30).**
- **A consumer that failed never counts as processed (MT-I67).** Each consumer of the status cycle still catches its own fault (the loop runs on), but the failure is recorded and the cycle's settle abandons the batch — a loss act, every proof in flight fails, a new boundary — instead of `processed()`: the class is the calibration's consume, the coordinate observation and its cache check, the Collector and the error booking. Guards: `test_err_gateway.TestEveryConsumerMustComplete` (each on the real source, a failure then a clean recovery), Codex's two probes.
- **Failed loss consequences are OWED, with an idempotent catch-up (MT-I68)** — not a permanently disturbed state: the steps of `_err_on_loss` are idempotent (ALL again, what is in flight NOW failed), so a later complete run settles every owed act. While owed: no release, no hand-over, no proof, no write — `degraded` with its own words ("Message loss not booked — writes paused / locked"): a PRODUCT CHOICE for Codex (decision 6 named `degraded` for a missing, stalled or dead reader; the reader runs here, the gateway's booking failed — a banner, because it does not heal by itself if the fault stays). Retried only from the event loop's paths (`processed`, `frame`, `abandon`) — `admission()` runs in the write threads and the steps set asyncio futures — at most every 0.5 s. Every step runs on its own; the display text stays apart (a failing notice owes nothing). Guards: `test_err_client.TestOwedConsequences` (CUT after a loss, STREAM_START with an unknown loss, a later complete run, a failing notice), `test_err_gateway` (a failing ALL booking spares no other step; the counter-case with the gateway's callback).
- **A drain's answer is booked only after its delivery (Codex R537, the rest of MT-I68).** `DrainRequest.answer` delivers, then books `answered` — at the loss's step and in the cycle's own `serve`: answered first, a LOST whose delivery raised was skipped at the catch-up, the run counted as complete and the writes reopened without it. Now it stays owed until delivered or its waiter ended (its request leaves `_cal_drains`). Guards: `test_err_gateway` (a delivery failing for good stays owed, a failed one delivered at the catch-up, a receiver that ended frees it, one delivery exactly once), `test_cal_runs` (a raising delivery is not answered).
- **An episode's end compares its total (MT-I69):** a summary also when ONE loss version grew after its first entry; a stall after the release no longer holds the end back (Codex's probe jumps the clock past the quiet interval: the stall it saw is no loss). Booking unchanged.
- **The reader's regular signal end (MT-I70).** `import hal` resets SIGTERM to `default_int_handler` (found with `import signal, hal` alone — no HAL needed): HAL's unload ended the reader in a KeyboardInterrupt (`crash.err_reader` in the 28090a8d small-cap and witness runs). The end signals are blocked from `main`'s start until `_serve` re-arms the handler after that import and the component (the writer thread inherits the block). The tests' fake `hal` now resets at import like the real one: the existing SIGTERM-with-full-sinks test and a new regular-end test (exit 0, `errreader.ending reason=signal`, no crash record) are red on 28090a8d's reader.
- **The native judges hold the shared preconditions** (`~/claude-work/flood`): `flood_native.py`'s exit and `flood_summary.py`'s first row per run follow `native_run.verdict` without its rows (no error, no crash record, restore complete, isolation proven) — the 28090a8d reports stay as they were and re-judge FAIL (two crash rows). New native cases: F2's OVERLAP (C output dropped while a 2 000-message paced burst is delivered: `cd` sampled rising inside the burst's window), `p5-mixed` (v2 §6.2: the calibration's start right behind a flood ending in an error, its run with result and error lines inside floods — the routine's copy in the copy's program folder, found first by `Interp::find_ngc_file`), `restart` (v3 §4: the gateway ends and starts again while the reader lives — LinuxCNC held by a `sleep` display, the run tree's launcher run by the driver; `DISPLAY = dummy` itself waits for <ENTER> on a stdin a systemd unit has not).

**Delivery.** The HAL line ships in `lcnc_webui.hal`; `install.sh` links the helper; the native and install harnesses carry it with provenance. A config without the line stays visibly locked (banner, writes refused, stops reachable). The operator machine's loaded HAL copy changes only with the operator's go at an update. Natives owed before shipping (plans v2 §1, v3 §5, v4 §§2–4, v5 §2): the 150-message flood without a trip and the MDI echo under 0.5 s, the small-cap loss, SIGSTOP / SIGCONT / SIGKILL, the reconnect with a living reader, the old config without the line and a migrated copy, the logging guard live, the overlap witnesses (override and abort).

## 2026-11-30 — F-G5X follow-up: the coordinate read's reasons name their recovery (Codex R533 "Reset/Plugin")

The NR course at the joint head measured that `reset_interpreter` does not restore a failed Python plugin (its `this` stays unset); only a new LinuxCNC session brings the full read back. The reason "Full coordinate read unavailable" stood for two different states with two different recoveries, and named none:

- `unavailable` (the plugin did not start — a broken or missing `[PYTHON]` TOPLEVEL): **"Full coordinate read unavailable — restart LinuxCNC"**. No read is tried again in that session, deliberate or not. The same text stays on the touch-off refusal under an unknown path.
- `error` (the read job itself raised; Offsets → Read is the agreed retry, v5 §2.2): **"Full coordinate read failed — read again in Offsets"**. Restarting would be the wrong advice here.

The read that FINDS the state says the state's text (the job's own outcome: plugin not initialised → restart, a job error → read again). Both are ≤ 60 characters, in the start question's verbatim list (`startCheck.ts` `COORD_REASONS`, held against the gateway's literals by `startCheck.test.ts`). The architecture's "Owed" list for the NR course is replaced by what ran and what stays before main (R533 (b)).

## 2026-11-30 — SL: a safe move-off from a soft limit, no tolerance (plans v1–v5, Codex R539–R544; operator 2026-11-29)

The operator's machine (absolute encoders, motors off) drifts past a soft limit it was parked on; LinuxCNC then refuses every world-mode move, and an axis past its AXIS limit inside its JOINT window froze in teleop without a word. A tolerance (wider joint limits) was considered and **dropped by the operator**: it only moves the edge and widens what joint mode may reach. Instead: ONE bounded joint step into the common interval of both windows, only in the away direction, bound to its gesture and released only by command-bound proof (the own stop's exact DONE + HAL values behind the servo clock `webui-servo-clock`). **Not built:** an automatic move-off for an axis-window state on a non-identity machine (TCP/TWP/Plane: "away" in joint space is not defined — closed with a reason, D-SL-1); a recovery for synchronized home groups (a real gantry — LinuxCNC jogs none of their joints); de-duplicating LinuxCNC's own soft-limit messages (the message audit's G-94/G-90, M1). Reopen when a non-identity machine needs the axis-gap move-off or the operator asks for a gantry recovery. The operator's own `HOME_SEQUENCE = -1` (no joint jog at all) belongs to the operator's INI, not the suite.

**Code review R545 (Codex, five findings, all taken).**
- **MT-I71.** The move-off's write re-takes standstill and a CURRENT witness in its own thread. A lost reader, or a newer snapshot without the bracket, is unknown NOW; the history never stands in for it. Codex's probes changed the standstill or the HAL motion in the executor, lost the reader, or dropped the bracket — each one wrote the increment on 1ce2142e. The witness now runs on the write's thread too, so the status loop and that thread take the reader's reads under ONE lock, and an older snapshot taken late regresses neither "now" nor the history's order.
- **MT-I72.** On the proven identity machine, an older published `joints_beyond_limit` opened the FREE fallback. Such a machine with no state on the current read now jogs in teleop only, and the mode a jog was chosen under is re-admitted at its write.
- **MT-I73.** A stop proof whose first time-valid read still moved never ended, because the search stopped at that read. It now waits for a read at rest. The unit guard and Codex's probe hold it; it has NO native guard: STAT reports DONE only once motion is DONE — every joint in position (emctaskmain.cc:3551–3560; taskintf.cc:980–984, 1610–1613, 2073–2090) — so a stop's exact DONE comes only at the rest, and a moving read after it needs a stale STAT motion part or foreign motion. Two native tries with slow braking proved that (runs 20261130T151506, 20261130T153110: the BASE at rest).
- **Found natively, open for Codex.** The same fact makes the latch (bound 0.5 s from the stop's `began` to its exact DONE) expire mid-brake whenever braking takes longer (`sl.latch_timeout`, native `sl-slow-stop`: 0.5 mm/s², about 1 s). An own non-stop write after that passes the stop's echo, the record goes `unclear`, and only an Abort ends it — closed, never open. On the operator's machine braking takes milliseconds. The bound is a contract of the agreed plan, so it is left to Codex.
- **MT-I74.** A step's gesture is spent when its record is made (and again, idempotently, at its write's outcome), so an unclear step ends when the machine goes off.
- **MT-I75.** A held strip button stays live for its whole press. Disabled, it swallowed the captured pointermove, and sliding off no longer stopped the jog.

Every guard was red on the reviewed head.

**Code review R547 (Codex): MT-I73, MT-I74, MT-I75 closed; two rests fixed.**
- **MT-I71 rest.** The REAL reader's loss left its cached snapshot in place (`reader_recv_loop`'s cleanup only drops the writer), so a lost reader could still serve the witness for up to 0.25 s. "Now" is now bound to the live connection: `HalBridge.reader_current` (a generation bumped at admission and at the detected loss, before the cleanup's awaits) — the cache stays history. Guards on the real paths: the bridge over real sockets (loss → None from the cleanup's first step, re-registered → None until its first snapshot), the gateway through the real receive loop (lost, re-registered, first new snapshot — the last one admits).
- **MT-I72 rest.** The teleop return checked its conditions only before the queue. It now admits them in the switch's own write on the current controller read (no record, standstill, on identity no limit state), in both TELEOP-return branches; the switch into FREE carries the jog's class too.
- **Answers taken.** Codex accepted the DONE fact (no native MT-I73 guard; `sl-slow-stop` is a braking/record guard). The latch's 0.5 s bound stays: a named operating rest, never extended from a computed braking time. `twp_buttons_check.py` runs live before the SL merge, at the head that is merged.

**Before the merge (Codex R549 agreed on dafa5bdb; lcnc-suite-e7 and Fable).** `feat/sl` takes development 6a8c4b40 by a merge commit (only `docs/decisions.md` conflicted: both entries kept). A native case on a copy WITHOUT the three servo-clock lines (`sl-noclock` — the operator's machine updated without them; `sl-frozen-clock` only took the function out of the thread) found one write too many: the away jog switched to MANUAL and into FREE before the witness refused it with NO_CLOCK. The witness is now asked before any write. The case proves the rest: ready, reader fresh, no banner, the missing clock logged once, the ordinary jog in teleop, every refusal named (NO_CLOCK for the away jog, never WITNESS_STALE).

## 2026-12-01 — CAM: the camera recovers on its own, the newest frame passed through, every request ends with its view (plans v1–v3, Codex R546–R550)

The operator's camera bridge (`<bridge-host>`, MJPEG over HTTP, 8 fps) loses power every day with the machine's main switch. The suite's camera then froze until a LinuxCNC restart (a failed grab looped forever, a failed first open stayed sticky, the kiosk kept a stream request alive after the view closed), every frame was decoded and re-encoded on the machine PC, and `/camera/status` opened the source. Built as agreed:

- **One source layer** (`camera_source.py`, stdlib only). An `http(s)://` source answering `multipart/x-mixed-replace` is read on a RAW socket (no `http.client`, no `makefile`: a socket close does not end a buffered read, Codex R546) and its parts are passed through BYTE-identical; a single image/video type hands the URL to OpenCV in the same thread; anything else is OpenCV. Every socket call is non-blocking and waits at most 0.25 s under a monotonic total deadline: the response head (connect, TLS and the request write included) within 5 s, the next VALID JPEG within 2 s, then `clamp(4 × median of the last 16 good intervals, 2 s, 10 s)` — partial bytes never move it. Full parser bounds; any violation drops the connection (no resynchronisation). Back-off 0.5 s doubling to 5 s on the stop Event; the viewers stay subscribed through the outage.
- **One slot, one reader** (`camera_broker.py`): at most one live DAEMON reader thread, counted until it really ends — across epoch ends, the HTTP→cv2 hand-over and a new source. A stop only signals (Event + `shutdown`); the reader closes or releases its own resources; a watcher on the loop shows `stuck` ("Camera source stuck — restart LinuxCNC") past 2 s and starts the next reader only after the end. No camera I/O on the event loop or the default executor (the routes' switch read, `to_thread(_feature_refusal)`, is a settings read and stays).
- **Generations**: every frame and state carries `(gen, seq)`; an epoch end clears the reader's and the broker's frame; a reconnect hides the last frame until a new one; an old generation's late frame or error is ignored (Codex R546's cache probe served the old epoch's frame).
- **Pacing**: the producer publishes the newest frame on its own monotonic deadline, at most `CAMERA_FPS` (now a CAP), no catch-up burst.
- **The response owns its booking** (`CameraStream`): `token = await broker.subscribe(epoch, label)` — a `Subscription` or a refusal, booked and returned with no await between; only that token is released, once, in the response's `finally`. Disconnect and the epoch end interrupt the header send, the frame wait and a blocked body send; a body send blocked 5 s (transport back-pressure, D-CAM-2) ends the response without a closing chunk (`camera.viewer_stalled`). The client's `viewer` label names the booking for the status only; a second live booking under one label is refused (409).
- **`/camera/status`** reads only: `{configured, state, viewers, frame_age_s, reader, fps_cap}` plus, with `?viewer=`, that open's `none_yet` / `active` (`send_age_s`) / `gone`; no source, ever (D-CAM-5); 403 with `state: "off"` while the switch is off.
- **The PiP** (`CameraPip.vue` + `cameraView.ts`): the request ends with every path that hides the feed (`removeAttribute("src")`), each open a fresh id, ONE line by the agreed precedence, the poll and the retries bound to the open — see `docs/architecture/frontend-modules.md`.

**Where the build differs from the plan's wording (named, not hidden):**
- **The stall's close under the gateway's middleware — not accepted (Codex R553 MT-I76), fixed.** `trace_http` is a `BaseHTTPMiddleware`; after a stall the camera response ended and its booking went, but the middleware's OUTER response loop stayed parked in uvicorn's send: one live HTTP task (`RequestResponseCycle.run_asgi`) per lost client (3 lost clients → 3 tasks on 923d0a15). The fix is the smallest one that leaves every other route as it was: a pure ASGI layer `_CameraStreamShell`, added LAST and so the OUTERMOST user middleware, serves `GET /camera/stream` itself — the route's own function `camera_stream()` builds the response, which runs with uvicorn's own receive and send. Every other request passes it untouched, `trace_http` unchanged; for this path the shell writes trace_http's own `http.start` / `http.end` (at the response start, as before) / `http.error`. Not on this path any more: CORS (an `<img>` of the same origin sends no Origin) and the assets' cache header. Converting `trace_http` into pure ASGI would have changed every route. **What ends, precisely** (measured, `test_camera_gateway.py`): after the stall the HTTP task ends (uvicorn logs "ASGI callable returned without completing response" and closes the transport); the booking is released once. The SOCKET is then closing, not gone: asyncio keeps the unsent bytes and uvicorn keeps the connection in its set until the client reads them (then EOF, no closing chunk) or resets its end. A client that stays connected and never reads holds one socket and its unsent buffer — no task, no booking, no camera.
- **`CameraStream` lives in `camera_broker.py`** beside the broker it books with (testable without the gateway); `gateway.py`'s route returns it.
- **HTTPS is not verified** (`CERT_NONE`), like the FFmpeg path it replaces (`tls_verify` 0): a bridge's certificate is self-signed as a rule.
- **A part without `Content-Length` ends at the next delimiter**, so such a source is one source period behind; the operator's bridge sends the length.
- **V4L2 buffer tuning** (`CAP_PROP_BUFFERSIZE`) stays out (unmeasured; the VM has no device), as v1 §2.1 said.

**Code review R553 (Codex): four findings, all taken; deviation 1 not accepted (above).**
- **MT-I77.** `CameraStream._send` started the send as a task but did not own it on an outer cancel: a blocked header or body send outlived the response and wrote one message after it ended. Every task the response starts — the send included — is now its own: cancelled and reaped within `REAP_S` whatever ends the wait, a cancel repeated during that cleanup included (`_reap`). The Subscription hand-over stays direct. The guard finds the sends by reference (the transport's own send tasks) and the response's tasks through `CameraStream._created` (a weak set), no longer by a coroutine-name filter.
- **MT-I78.** `Reader._recv` checked the remaining time only before its wait; data back after the absolute deadline was accepted as the head or published as a frame, and TLS data already decrypted skipped the check altogether. The deadline is now checked before every wait (the TLS buffer path too) and AFTER every receive, the request write and the TLS handshake — late data is never accepted, and no new deadline replaces an expired one (2.01 s after a 2.00 s deadline refused, 1.99 s accepted).
- **MT-I79.** The cv2 path checked the stop after `grab()` only; a stop inside `retrieve()` still encoded and published. A step — the stop checked — now precedes every cv2 call (`isOpened`, both `set`, `retrieve`, `imencode`) and the publication; the capture is still released in the reader's `finally`.
- **The real disconnect** is a committed guard now (gateway app under uvicorn, before the first frame and after one: booking and HTTP task gone within `REAP_S`).
- **Q553-1 (HTTPS verification)** is the operator's question; `CERT_NONE` stays until the answer.
- Every new guard was red on 923d0a15 for its own reason, except the disconnect guard (a positive guard: that path was right) and the reference-based rewrite of the helper guard (the weak set is new).

**Guards**: `test_camera_source.py` (the parser's bounds; the reader against a real local multipart server — refused, EOF, RST, black hole, trickles inside the recv slice, invalid parts, a stop before each blocking step, DNS outliving its stop, cv2 pacing and stops), `test_camera_broker.py` (the token incl. Codex's 2 → 1 counter-case, the slot with a blocked predecessor — fake and cv2 read/release —, no executor job and one socket over on/off cycles, generations, pacing at 3× the cap through a real reader, the response's waits, the process exit with a blocked reader and its non-daemon control), `test_camera_gateway.py` (the status route opens nothing; the real back-pressure probe), `test_feature_switches.py` (the R343/R344 epoch tests on the new response), `cameraView.test.ts`, `e2e/camera.spec.ts` in Chromium and the Firefox core (buildup step 6). **Owed on the machine before main** (with the operator): kiosk F5 with the camera open; a power cycle of `<bridge-host>` while LinuxCNC runs — the picture must come back without any action; the gateway's CPU with pass-through against the 2026-11-29 baseline (about 5.7 % at 8 fps).

## 2026-12-01 — MDI Send is a hold (operator 2026-11-27)

**Decision:** the MDI line's Send button is a hold like Start (`mdi` in the catalog, `hold: true`), bound to the line SHOWN (`holdKey` = the line's text): a tap sends nothing and says "Hold to activate" at the button; a change of the line during the hold — typed, from the history, by another writer — ends it ("Selection changed — hold again") and sends nothing. The physical Enter in the line stays instant, like the Space shortcut for Start (K13): a key press is deliberate, a tap on a touch panel can be an accident. The on-screen keyboard's Apply in the MDI line keeps the line and closes the keyboard — it no longer sends (it would be an instant tap past the hold; safe default 2026-12-01 while the operator's answer was open — revocable in one line, `mdiTarget().enter` in App.vue). Guards: `e2e/mdi-send-hold.spec.ts` (tap, hold, change during the hold, Enter, the on-screen Apply) on the page's clock; `input-session.spec` (Apply keeps the line).

## 2026-11-26 — The collision check runs THROUGH (plans checks v1–v3, Codex R514–R516)

**Operator decision (2026-11-26):** with the simulation on in a device's settings (Settings › Devices), the collision check runs through — no pause or throttle while a program runs, a dialog is open, the 3D view moves or the tab is hidden; only the rotary-jog PARK stays (a pose change, not a compute pause); the advice "not on a weak machine PC" goes in the README only; no new UI message.

**Removed (each a compute pause or throttle, v1 §2 (a) + v2 MT514-01):** the camera hold (OrbitControls start/end, its 30 s expiry), the hidden-tab hold, the decode hold (plan „Prüfung im Lauf" 4), the re-parse hold of a RUNNING sweep (VP188-02 E1 — a load measure, and unbounded in a hidden tab: `holdStep` enters `parsing` with no deadline, R514), and the run's 2-shard cap (a no-op on the N100's two reported cores). **Kept:** the 20 ms run slices (a latency choice, Q-C2); K = cores − 2, at least one, at most eight, within the 4 M-triangle copy budget (Q-C3); every START deferral (the re-parse hold's `checkHeld`, the drift wait, `previewBasisPending`, `machineReady`, the sim mode, the run admission, supersede-never-queue, the page-side steps); cancel-and-re-post of a running or parked main at a run's entry (Q-C4). The worker's one hold is the TEST seam's (`why: "diag"`, `__viewerDiag.setSweepHold`) with the former re-parse lifetime; an unknown `why` holds nothing (G8); G7(c) is a source scan (`viewer/sweepHoldSeam.test.ts`), G6/G7(a) a boundary tap in the browser.

**"Off" must reach a hidden tab (MT514-02, R515/R516 rest A).** The gateway's hidden skip withheld every producer, `settings_changed` included. ONE settings path now: `settings_reconcile.py`, called at the TOP of every status-loop iteration (before the no-link and no-new-generation `continue`s), for visible and hidden connections alike; the version read before the view, acting only once the connection's own settings_init went out (`settings_ready` — a reconcile racing the hello's bind sent the template's view first, found by the flake loop of its own guards); booked only after a send that reported bytes; a failed read retried (traced once per streak); a terminal send outcome — zero bytes after a timeout (its scheduled close taken over), zero bytes with no close at all, an exception — ENDS the connection: a bounded close (1011) and the reader's end (`_end_ws_connection`, `client.end_cancelled` — the endpoint's CancelledError branch tells it from a shutdown by the flag, never by the cancel's message), so the cleanup runs. The machine side of a settings change keeps its own mark on the linked path. A frozen page computes nothing and takes nothing — named, not covered.

**No NEW start on a stale view (Q-C9, R515/R516 rest B).** A hidden tab gets no status. After a show a new check starts only once a status RECORDED for this connection and this visibility epoch is adopted: the page counts its visibility epochs, the worker sends the epoch with `tab_visibility`, the gateway binds it to the publication its status loop SELECTED (in the same synchronous stretch — an await, the viewer_init send, never moves an old recording onto a newer epoch) and qualifies it only for a poll begun after the show (`poll_cycle > show_cycle`), the frame keeps the connection it came on, and the flush that ADOPTS a qualifying status opens the admission. Every start path asks it before it changes anything; repairs of the OWNED logical job pass; a refusal is owed and replayed ONCE after the opening flush's watchers; nothing running is cancelled by a show.

**Deviations from v1–v3 / R514–R516 (named for review):**
1. The epoch and the connection are a PAIR on the page (a visibility counter; a connection-edge counter, stamped on each frame at receipt) instead of one epoch bumped at a new connection too — equivalent; a new connection's first `tab_visibility` names the current epoch and the gateway's new client state starts unqualified.
2. The catch-up replays only what was REFUSED while the admission was closed (a re-check through the timer; a parked check's continue as a new settle wait; a simulation entry as ScrubBar asked it) — never a restart on every show (a show must not cancel an admitted job).
3. The run check's provisional → full phase is an owned CONTINUATION (same run generation, track and basis) and passes a closed admission like the needBodies repairs; v3 §2.3 names only the repairs, and a refused full phase would stay "provisional" for good (`_startRunCheck` returns while `collisionRun` is set).
4. The needBodies repair names the job its REQUEST was posted for (`_colJobOfReq`); M18 ("a repair admitted for any `run`") is unreachable behind `m.id !== _colReqId` and is reported as an equivalent mutant.
5. Costs and the model word's shard ride as message SIBLINGS (`costs`, `shard`) rather than result / ModelUse fields (no change to `collision.ts`, which reaches the heavy unit group).
6. The evaluator lets a shard with no confirmed tick leave its duty by a compute end received within the bound of the entry (a fast shard; v3 lists only the branch after confirmed ticks).
7. S2 (another profile keeps its check) is proven at the gateway (R6, `test_device_profiles`), not in the browser: the mock has one device.
8. `vis_epoch` is SPARSE on the envelope: present only on a qualifying recording; absent (like a null) opens nothing (test_ws_fanout's minimal envelope keeps its five keys).
9. The reconcile acts only once the connection's own settings_init went out (`settings_ready`): racing the hello's bind it once sent the template's view first — found by looping its own route guards.
10. The connection's end: a bounded close (1011), then the READER's task cancelled, the endpoint telling that end from a shutdown by `client.end_cancelled` (never by the cancel's message); proven on Starlette's TestClient for the three terminal outcomes — the real uvicorn socket with a non-draining peer is owed.
11. The mock gateway skips only STATUS for a hidden connection (and sends the whole state after a hidden spell); the gateway also skips the other producers of its status loop (viewer_gcode_ready, macros, devices …) — the mock still delivers those.
12. The browser specs' long checks run on ONE shard (four shards each beside two other workers starved their pages); the pool's paths through a phase are the unit's (collisionWorker.test.ts) and the VM measurement's, not a browser guard's.
13. S4b (an old frame flushed at the show) is proven at the store (statusStore.test.ts), not in the browser (a synthetic hide does not hold the rAF); the side job's S7 repair has no browser case.
14. The round gate runs before the browser mutations (a fix after the gate would void mutation proofs taken at an older head); the gates ran under a wrapper holding the REAL heavy lock with the gate's own lock moved to a private file (`LCNC_HEAVY_LOCK`).
15. **The VM measurement lifts the sweep's runaway backstop through a diag seam** (the coordinator's way (a), 2026-11-29; for Codex in the checks-through review — no separate plan round). Measured offline on the VM (`maschinentag.checks-natives.fixture_estimate.txt`): one sweep stops at 16 M samples (4 × `maxSamples`, `reason: "samples"`) after ~68 s of one core on the 3-axis model's densest contact-near path, and shards run in parallel, each with its own limit — so no fixture keeps a check computing past 5 min (plan v2: "one past 5 min for Chromium's intensive throttling"; v3: real compute open past the exit). On the operator's N100 a real check runs several times longer, so that phase is a real case there; on the VM it is produced only by lifting the backstop. `__viewerDiag.setCollisionMaxSamples(n | null)` — reachable ONLY through `__viewerDiag` (like `setCollisionShards`), never the UI or a setting; off by default (no initializer), memory only (a reload clears it); while set, every MAIN request built carries it as its `maxSamples` (a side run never) and names it (`collision.sweep_start` `max_samples`), and the probe records it, so the run report shows it. The measured setup differs from the product ONLY in the runaway backstop: the sweep, its slices, the pump, the pool and the worker's scheduling are the product's. Guards: `sweepHoldSeam.test.ts` (one declaration without an initializer, one write inside the seam, no other module names it, the viewer's ONE `maxSamples:` key is the seam's and only for a main request, the request names it — each red under its mutation), S9 in `checks-through.viewer.spec.ts` (unset at load, refused for a bad value, rides the next main request only, cleared by null and by a reload; 3/3 green at 276fefd2, 2026-11-29).

**After Codex R555 (2026-12-01):**
16. **One settings order (MT-I80).** Every settings frame of a connection — the hello's settings_init, a get_settings' settings_init, the reconcile's settings_changed — goes through the connection's reply OUTBOX, each under the connection's `settings_lock` from the version read through the view read to the enqueue: the outbox order is the read order, so an older full view never lands after a newer one. Nothing is booked at the enqueue: the outbox sender runs the frame's hook once it went out (`settings_sent`, the version, `settings_ready`); `settings_queued` holds the reconcile while one waits; the status loop never waits for the lock. Codex's two counter-probes are guards, a held view READ the third (`TestSettingsOneOrder`).
17. **A send that gives up ENDS the connection — the outbox sender's and every status-loop send's.** development's R506 outbox sender only stopped on a frame it could not send, and the status loop ignored a send that delivered nothing: on a real uvicorn socket whose peer stopped reading, the send's own close cannot finish and the reader waited for good while the loop retried into the socket (`test_ws_backpressure_end.py`, red without the change: `ws.slow_client_drop`, the client stayed). Now a bounded close and the reader's end (`_end_ws_connection`), the endpoint's cleanup runs, no task of the connection is left; an Abort accepted before the stall is written by the stop lane after the end and its outcome named undeliverable (R506). This changes development's R506 sender contract (named for review).
18. **The start admission ends at every connection end (MT-I81).** `resetOnClose` closes it too — a replaced worker (`spawned`, no close) left it open on the old connection's adopted status until the new one's open (`lcncWs.admission.test.ts`).
19. **The VM measurement (Q555-C1).** The VM has no GPU: software WebGL at 5 frames/s (xvfb, SwiftShader), 0 on its display (llvmpipe) — the visible phases are not measurable there. Codex: the HIDDEN phases on the VM in Chromium and the pinned Firefox (production shards, the unchanged predicate); the visible-page acceptance before the merge on a suitable browser computer (the Mac), or the operator moves it explicitly (Q555-1).

**Evidence (offline):** `collisionWorker.test.ts` (inverted holds, G8, the seam through the pool / fall back / park, the compute end only at a regular end, the costs, the shard on model words), `sweepHoldSeam.test.ts` (G7(c)), `phaseProof.test.ts` (R515's three and R516's two counter-models red, the controls green, M25–M27 red), `viewerPerf.test.ts` (J2: one tick counter), `statusStore.test.ts` (the admission: S4b/S4d at the store, the bulk carry kept), `test_settings_reconcile.py` (R1–R6, the three terminal outcomes close the socket, end the reader and clean up), `test_vis_epoch.py` (the held viewer_init with hide / AUTO / show between selection and envelope; a poll in flight at the show — both mutants red). Browser cases, mutations and the VM measurement (the merge precondition, v2 §3.3 / v3 §3) are recorded in the package's gate records.

## 2026-12-01 — The guided visible acceptance: passive product telemetry (plans guided v1–v4, Codex R562–R565, agreement R565)

**Why.** The visible-page load acceptance (Q555-1: the operator's Mac before the checks merge; the N100 reading before main) needs a REAL browser running the phases while the numbers come from the trace — every phase edge and every proof from the BOUND operator page, on the clock of its `viewer.perf` rows, never from a prompt's send (MT562-01), no driver ticks and no witness seam on either side (Q-G2: symmetric). The telemetry below is product code, always on, the same in a baseline and a check; it computes, holds and awaits nothing, and no stop passes through it.

- **`browser.mark`** (`guidedMarks.ts`), stamped `performance.timeOrigin + performance.now()` (never `Date.now`): `camera` — one row per held gesture built from OrbitControls' real `change` events INSIDE the gesture (a `start`/`end` alone proves no motion, R563), coalesced per RAF frame: start/end, changes, first/last change, the largest gap and every gap over 100 ms with its edges (parts for a long gesture; a wheel's start and end come in ONE task — wheel events within 250 ms are one `wheel` series, never a pause made activity); `camera_start` while a pointer gesture is held; `dialog` open/closed from the modal registry's stack (id, kind, title, how many open); `sim` — the device's simulation ADOPTED (the `simulationOn` edge); `env` once per viewer (UA, cores, renderer, viewport, dpr). Marks and action rows share ONE sequence number; every perf row carries it with the state the marks imply (`marks`: seq, dialogs, gesture, sim, stray changes) — idle by ABSENCE is an unchanged counter, not missing rows.
- **`browser.action`** (`actionTelemetry.ts`) per Start / Pause / Resume / Abort the page sends, or a tap on such a button that sent nothing (`not_fired`): `t_down`/`t_up` (the events' own stamps, a passive capture listener), `t_fire` (handed to the transport, called AFTER the send returned), `t_sent_seen` (the page's RECEIPT of the worker's `sent` — asked for these commands too; nothing else changes for them, a drop stays a notified message), `t_reply`, `t_status` — the flush adopting the first status showing the effect (pause: paused; start/resume: running; abort: interpreter idle), with that publication's `gen`/`t_pub` (`trip_basis`, every full and delta frame) and the latest publication RECEIVED BEFORE it (`prev`). The gateway's poller reads a publication's status only after the previous one was published (one sequential loop, `_status_gen` its one writer), so the effect was RECORDED after `prev.t_pub` (gateway monotonic): the evaluator maps that bound through the relation fixed at the tap (MT562-02, R563 "recorded after the tap"). The state at the fire, whether it already showed the effect, the run and the connection ride along; unsent / dropped / send failed / no reply / no effect / the start question / a lost connection are rows of their own. Every emit is swallowed (a throwing sink never delays or loses a stop — `lcncWs.action.test.ts`).
- **The collision words** (`collisionWorker.ts`): each instance posts its OWN word per real slice of a MAIN run — `wseq` its own counter (+1 per word, never for a repeat or a clock exchange), `wt` its source time on its own clock, `{shard, instance, gen}`, `computing` / `ended` / `parked` / `cancelled` / `failed` — as its own message kind (`word`), so the bar's progress path (`_contacts.receive`, `_colKick`) does not take the extra rate. The coordinator forwards EVERY shard's word at once (the minimum suppression of `postProgress` hides no shard; the minimum stays the bar's) and posts the request's expected set (`expect`: k, its own instance; the single path and the fall back k = 1). Deviation from v2 §1 ("no new message"): v3 §3 asks for a post on every new shard word — two new message kinds, telemetry only.
- **The clock exchange per instance** (R565 Q-G6): every 5 s while a collision worker exists (none is made for a measurement) the page sends `{clk: n}` at p0; the coordinator answers with its own stamp and forwards to each shard, whose answer it passes on named by its index — the whole forwarding inside [p0, p1]; θ = worker − page ∈ [w − p1, w − p0] ± 4 ms, intersected per instance, a contradiction restarts it (a new generation); an answer is matched by its exchange id and names its instance (an old answer never binds a replacement). It is handled before anything of a run, counts no word and drives, continues or holds nothing.
- **`browser.collision.progress`** (`viewer/collisionProgress.ts`): rows coalesced by a one-shot 250 ms timer armed by the first new word; EVERY word once as `[wseq, wt − base, rx − base, progress(, state)]` (rx = the page's receipt), the expected set (missing / replaced), the relation of each instance in the row; parts keep a row far below the trace's 4000-byte line. **`browser.collision.clock`** carries each raw exchange (the evaluator fixes a phase's relation from them itself).
- **`viewer.perf`** gains `build` (the entry module's hashed file name — checkable against the tree's `dist/index.html`), `device`, `conn` (the page's connection epoch), `clk_gen` (the worker relation's generation: a restart re-validated inside one window shows), `viewport`, `marks`; `tab.visibility` and `hold.refused` carry the page-clock stamp `t`.

**The evaluators and the driver** live in the measurement's tool folder (`~/claude-work/checks/guided/`: `guided_clock.py`, `guided_report.py`, `checks_guided.py`, `operator_stand_in.mjs`; copies under `docs/reviews/` with the review): the gateway relation FIXED at a phase's entry from its pairs of the 10 s before (two at least), later pairs only contradict (R564's pair at X + 500 ms: OPEN stays OPEN); events IN / OUT / OPEN; the camera attempt's WHOLE window for latency, stalls and events, the change intervals (gap ≤ 250 ms, ≥ 15 s) only its activity (R564's 4 s break); idle by absence (≥ 20 s); the load on SOURCE times per shard (a step in [E, E + 1 s], steps ≤ 1 s apart, a follow-up in (X, X + 1 s], one request/instance/generation, no end before X; no relation → OPEN; the delivery age as the interval [r − s_hi, r − s_lo] with backlog / within / unclear); the action chain as single measurements. The driver (VM only; the machine's read-only mode after the operator's go) prints its prompts, confirms only by the page's marks, arms only around its own load, start and resume (its backstop abort is sent disarmed — Abort is a stop, no arm term), keeps the R384 admission at every send and drive2's guard, takes the shared heavy lock; the LAN sim is moved by `lan_move.py` (which takes the lock itself, wait = 0) before and after — a gap between that move and the session's lock is named in the review.

**Owed before the Mac session:** the R558 hidden runs repeated at the instrumented candidate (Chromium + Firefox, two shards — R563/R565); the fixture's short VM run (G43.1 Z1.6, joint Z −189.9, both shards loaded) and the Mac's sizing in the rehearsal; the driver's dry run with Playwright standing in for the operator on the LAN sim at the candidate (sequencing only).

**After Codex R566 (MT-I84 … MT-I89, 2026-12-02):**
- **MT-I84 — an action row binds its own gesture and an effect after the FIRE.** MachineBtn runs its click handlers and a hold's fire inside `dispatchFromControl(e, …)`: a Start / Pause / Resume / Abort sent there is bound to the press of THAT control and pointer (a cancelled or disabled press never; a keyboard activation is `key`, a shortcut or the gamepad `other`) — no press guessed by time. A decided row waits for its press's release (a hold fires while held; at most 30 s, then `release: missing`). The effect counts only from the same connection, the matching run (pause / resume / abort: the run known at the fire; start: a NEW sent run in AUTO) and a publication the page had not received at the fire; the row keeps the first such observation and the next one (`status`, `status2`). The report takes EXACTLY the step's req_id, requires every field, and an observation recorded after `t_fire` (its predecessor publication through the relation fixed at the fire); causality is never claimed — `attribution: not proven` (a natural end, a programmed pause or another client's command give the same state).
- **MT-I85 — edges.** Worker exchanges and gateway pairs that straddle the entry (or the pair window's start) are checked for contradiction against the relation fixed at the entry; they never narrow it.
- **MT-I86 — completeness.** A gesture counts only with its parts 1 … final each once, increasing sequence numbers and cumulative fields that never go back (a largest gap no break shows is incomplete); a lost mark/action row shows as a gap in the page's sequence between the perf rows around the window; the load's expected set must be whole (k slots, each shard and instance once, all proven — never `all([])`).
- **MT-I87 — the watchdog bound.** The driver reads the log with stamps before AND after each read and its identity (inode, size); a missing file, a rotation, a shorter file are failed reads. "Bound" needs one watchdog process, the log's head being its ready line, reads covering the phase without a 1 s gap, a closing proof (a tick record with hb_ok after X + 500 ms and a read begun after it) and a WORKING channel — a line written in the session (its write errors are swallowed): in a clean session the bound is therefore "not proven".
- **MT-I88 — R384 at every send.** The driver wraps its client's ONE send: after a trip or a lost link only abort, a disarm and the heartbeat go out — the start helper's consent included.
- **MT-I89 — the run and the judgement on the spot.** A run-camera phase needs a RUN check (req_kind run with its run_gen, bound by `collision.run_check_start` to the run the driver started) and the program running through the window by the driver's own frames (contiguous publications, running, one run id); the driver stops the step when the run ends. Every attempt is judged on the spot after a bounded follow-up (guided_report): missing evidence → a new named attempt, a valid attempt with bad numbers stays; a new connection of the same page discards the open attempt; `marks` (received) and `measurement` (admitted) are apart.

**After Codex R567 (MT-I85, MT-I86, MT-I88 closed; the rests of MT-I84, MT-I87, MT-I89):**
- **MT-I84 rest:** a valid action's recording bound, adoption time and latency come from ONE selected observation (`status` or `status2`); the first raw adoption stays as `first_adoption` (labelled, `selected` false when it was not admitted) — never the result's latency. Held by the reviewer's probe run against the real `actionTelemetry.ts` (first adoption 150 ms, published before the fire; the selected next one 9750 ms).
- **MT-I87 rest:** the watchdog log yields NO positive < 201 ms bound — a gap line whose write failed is indistinguishable from no gap, even after an earlier line was written (tested with the watchdog's own `_hb_recv_print`). Gap lines are still reported (`GAPS`); otherwise "not proven" until a watchdog-side receipt record exists (a separate package, Q567-C1).
- **MT-I89 rest A:** a run end is NOTED (its time), never thrown: an attempt that sees the run end in its gesture, quiet wait, follow-up or judgement is finished, recorded and judged by its evidence (a run end after the measured window keeps the attempt; a missing closing proof is a named open attempt); `main()` names any driver error, still runs the backstop and the artefacts, then the report.
- **MT-I89 rest B:** ONE judgement function from the bound sources (`phase_from_sources`, `action_from_sources`) for the on-the-spot judgement and the final report, the gateway log's `[HB…]` lines included — read by the driver during the session; an unread log makes the events UNKNOWN (a named problem), never an empty set. Both judgements are compared on identical data.

**After Codex R568 (MT-I84, MT-I87, MT-I89 A closed; the MT-I89 B storage rest):** a session writes only into a run folder it CREATED (`claim_out`, exclusive, before the lock, the LAN and the session — an existing folder, empty or not, is refused), so two runs' artefacts never mix; `save_trace` writes the gateway source as ONE of `logs/gateway.log` (read) or `logs/gateway.log.unread` (not read) and removes the other; the report lets the `.unread` marker win over any log file beside it. Tested through the real reader → `save_trace` → `report` (fresh controls, both orders of a forced reuse, a hand-written folder).

**After the watchdog's receipt record (development 5ce2594b, Codex R570):** the report reads the watchdog's own `wd.tick_summary` fields by the documented rule (`summary_chain`, held EQUAL to the reference `phase_bound` of `test_hal_hb_gap.py` on random sequences): the phase on the gateway clock widened by the relation to `[entry + lo, exit + hi]`, one boot, consecutive seq, chained windows, a True before the phase, no `gap_err`, no other boot touching it → `watchdog_summary.bound_ms` and the target `watchdog_receipt_lt_201`; the log's IN/OPEN gap lines can only RAISE that bound (the log's clock is read before the pin write). The clock basis is stated as an assumption by construction — the gateway's `time.monotonic()` and the watchdog's `time.monotonic_ns()` are one CLOCK_MONOTONIC on one host, as `gateway_events` already assumes for `wd.hb_edge`; each summary's trace stamp minus its `t1` is checked (0.003–0.1 ms measured). An attempt WITHOUT the bound is "not proven" (a named problem: the driver repeats it), never met. First native reading: the merge gate's install probe and the LAN sim (bound 69–79 ms, the start's 1245 ms only before the first heartbeat).

**The first request after a new worker** (found by the VM measurement): the page noted a main request's kind and run generation BEFORE its post, and the post that created the worker reset the progress telemetry — the first check's `browser.collision.progress` rows carried `req_kind`/`run_gen` null. Noted after the post now (no word can arrive before the task ends); guarded in the P2b-1 spec, red before the fix.

**The telemetry envelope wins** (found by the guided dry run through the real driver, 2026-12-02): `emitTelemetry` built `{kind, t_wall_ms, t_perf_ms, page, ...fields}`, so a caller's field of an envelope name overrode it — the camera gesture's `kind: "pointer"` re-tagged every camera mark `browser.pointer`, a dialog's `kind: "host"` every dialog mark `browser.host`, and `ws.worker_error` carried its error's kind as the tag; the evaluators saw no gesture end and no dialog. The envelope's keys now win and a colliding field is kept as `<key>_field`; the marks name their own fields `input` / `dialog_kind` (`ws.worker_error`: `error_kind`) and `mark()` lets its own `mark` / `seq` / `t` win. Guards: the envelope test, a static scan of every `emitTelemetry` call (Vite glob), every mark of `guidedMarks.test.ts` checked for an envelope key; mutations P41–P44 red.

## 2026-12-02 — The watchdog's heartbeat-receipt gap in `wd.tick_summary` (Codex R567 Q567-C1)

**Decision:** the HAL watchdog reports a POSITIVE, verifiable bound of its heartbeat receipt instead of a silent log channel: `hal_hb_gap.HbGapTracker` stamps every True heartbeat after its pin write and each existing `wd.tick_summary` carries `seq`, `boot` (pid + start), the window `t0_ns`/`t1_ns` (CLOCK_MONOTONIC, exact, t0 = the previous t1), `true_n`, `gap_max_ms` (the longest True-to-True gap ENDED in the window, measured from the last True before it whatever window that was; rounded UP; `null` when none ended), `last_true_ns`, `open_gap_ms` (rounded UP) and, after an internal failure, `gap_err`. Telemetry only: never reset by an admission or EOF, never read by a decision (three references, an AST guard), never raises, no I/O, nine scalars. The evaluator's rule (one boot, consecutive seq, chained windows, a True of that boot before the phase, no `gap_err` — else no bound) is in docs/architecture/safety-and-permissions.md; the old `[HB-RISING]`-absence reading stays "not proven" (R567: a new record does not make it valid after the fact). **Why** the separate module: pure and directly testable, stdlib only for the system python, imported like `session_bind`; **why** ns instants and ms ceil: a shared window boundary is the same integer on both sides, and a float clock loses resolution with uptime (≈ 2 ns past 100 days). Guards: `test_hal_hb_gap.py`, `test_helpers_admission.py` `TestWatchdogGapTelemetry`.
