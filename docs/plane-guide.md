# Plane Setup

Setup → Plane Setup opens the guide in the existing side pane. Capture,
Orient and Clear remain in the Setup strip. Known Angles and Current Head
are connected alongside Probe Face, its local zero and Tool/Ready sequence.
The large viewer shows a separate valid Draft candidate. No screen
constructs G-code. Opening a method or step never starts a machine action.

`planeGuide.ts` is the pure kernel. `planeGuideStatus.ts` translates one
adopted status; `planeGuideStore.ts` observes every adopted status, including
while the panel is closed. Its page-local operator choices survive a panel
remount, but never a known loss of their basis. Unknown never means done.

## One publication, one source

`StatusRuntime` obtains the plane, datum, pose stamp and kinematic mode from
ONE reader snapshot bound to the Link whose STAT it polled. The opaque
`plane_session` travels with that picture. Reader or Link replacement changes
it. The page compares equality only, together with the WS connection that
adopted the frame; it never interprets the token or receives epoch numbers.
The last available picture still supplies the display if the reader is
stale or disconnected. In TCP/Plane the DRO therefore keeps world
coordinates and the kinematic frame, as before the guide was added.
`reader_fresh` and the existing banner say that it is stale; `plane_session`
is null, so it proves no guide action. No saved snapshot is paired with a
newly sampled source identity. A missing picture or mismatched Link is unread.

`joint_commanded_pos` comes from that STAT poll, only on TWP-capable machines;
else it is null and STAT.joint_position is not read. The preview changes on
commanded motion, not on encoder jitter. LinuxCNC's MAX_JOINTS tuple is read
as its first six XYZABC entries, like plane_motion.commanded_joints; trailing
unconfigured slots do not invalidate the preview. The display still draws actual ABC.

The adapter requires the coordinate ledger to confirm G54 and the complete
G54 row (XYZABCUVWR). Under G54 it then uses the polled offsets; otherwise
the confirmed cached G54 row. Live offsets alone are not a full read. A positive
same-storage-frame comparison of the datum is mandatory, using the shared
TWP_PROV_A_EPS (0.01°) for a recorded near-zero table angle. Unknown provenance
is not equality and `!twpDatumStale` is not a substitute. Parameter-file
precision uses 0.000000501, definition read-back 2e-6 mm and 2e-8 matrix
entries, rotary state the existing `TWP_POSE_EPS_DEG`.

If G54 is unread, Keep Zero performs one deliberate `coord_read`; an
existing plane instead offers Read G54. Both use `parameterRead`, including
its arm and AUTO restrictions. A proved Keep Zero remains a local choice
without arm or any command. The ACK does not check the step: a later fresh,
settled publication on the same connection must contain the full proof.
An explicit press can retry an error. An unavailable reader or a detector
path names its reason without offering a read that cannot prove G54.

On machines with A, the command first proves the angle record through the
existing parameter-file path. Missing rows must not become known zeroes
through Python parameter lookup. The full coordinate read is last; its
adopted rows update the WCS cache in the same synchronous adoption. A file
record failure has a separate `record` reason and does not invalidate a
successful numeric read. Beside that reason, `coord_read` returns
`record_rows`: the unconfirmed row numbers after a successful file read,
or null if the file path failed. No extra read or status field is added.

An unread angle record still offers Read even if the ledger is confirmed
(for example by program start). Only a read that names G54 in `record_rows`
immediately asks to set G54 again with the table at zero. The guide offers
neutral navigation to Work Offsets; it never sets an offset automatically.
A failed file read immediately names its reason and permits retry. A warning
for another fixture does not discredit G54; its later positive publication
is still required. This last read error is presentation only, retired by a
known source/datum change or a positive provenance proof. Unknown or tilted
provenance still closes the guide.

Define, Orient, Capture and result commit finish with a non-deliberate full
read. Define/Orient/commit reuse their final file save for the angle record;
Capture reads it after setting G54. A stopped or failed final read retains
the already confirmed plane/head effect and reports G54 as unproved, with
no rollback. Replies include `coord_read` with confirmation, reason and
elapsed seconds. A standalone Read preserves unchanged contacts, results,
recovery and plane_session; a newly proven different G54 invalidates their
basis. Neither opening the guide nor the status cycle initiates a read.

## Completion and navigation

Known Angles: **Zero → Angles → Align → Ready**. Keep Zero is the operator's
choice for exactly the complete G54 in identity/G54. The angle draft is
intrinsic X, then rotated Y, then rotated Z (`convention: rotated`). The
gateway owns the Euler conversion and machine read-back. The explanatory
picture uses that draft matrix, not machine A/B/C as plane angles.

Current Head: **Head → Ready**. Capture uses the existing command and sets
G54 at the tip. Its correlated answer returns a complete plane from one
fresh reader picture (null if unread); the guide still waits for a later
matching publication with active plane/G59 and matching actual pose stamp.
When replacing an existing plane, Current Head offers the same held
`twpClear` action and `ready` gate as the Setup strip, routed to its existing
handler. Capture stays closed until the status actually shows no plane.

A successful Define, Capture or Restore answer alone completes nothing.
The store binds only a later fresh, settled publication of the expected
matrix/origin/datum on the source at the press. Five seconds without that
proof ends only the UI wait, says read-back is unconfirmed and starts no
retry. A known connection or G54 loss permanently drops kept choices;
returning to old numbers cannot resurrect them. A deliberate Use Existing
Plane is a separate operator choice on the currently read plane.

The rail stays accessible and opening a step proves nothing. A basis loss
returns to its owning step. ABC changes keep a table-relative plane but
invalidate its alignment. Identity kinematics with active still true is
never the plane frame. Align requires G54 or active Plane/G59; G55–G58 say
Select G54 first. Collection invalid_reason precedes generic command errors.
Stops retain the page's existing ungated controls.
Immediately after Define, inactive with the remap's −1e9 pose stamps means
Align is still to do. An active plane without readable stamps is unknown.
Only a mismatch to readable orientation stamps marks alignment as moved;
the note names Table or Head and asks to align again. A refused Align keeps
its reason visible without changing unfinished or unread into a moved pose.
Every tab request,
including a request for the tab already selected behind the guide, closes
the guide before selecting it.

Only an Align started here, followed by its matching later publication,
advances to the next step. A foreign status change never pulls the operator
away from another step. Reopening an already confirmed Align shows Head
aligned and a navigation-only Continue, rather than another primary motion.

The viewer and Jog share a status-only Head upright interpretation: defined
but inactive plane, identity kinematics, B/C at zero, and positively unchanged
table stamp and G54. Unknown or changed facts retain the existing warning.
With an active plane, Jog says XYZ follow the plane only when the NEXT jog
would use TELEOP: known homing, no joint outside its window, no limit finding
or move-off record. This includes COORD immediately after alignment; unread
facts and FREE move-off do not claim plane jogging.

## Free preview, held motion

Opening Align reads `twp_orient_plan {expected_plane}`: the existing solver
and admissions, through a bound fresh STAT read, with the arm factored out
for this read only. No set_mode, synch, MDI, wait in the status cycle, saved
plan or plan identifier. G54 is compared if available without synch; the
movement still performs its existing fresh proof. A running program yields
no preview target. The free read is documented in controlInventory.

The page asks again after changes to the plane, commanded joints, tool or
plane_session, or the published `twpOrient` permission/reason, only at rest.
An unsuccessful preview, including a gateway refusal, permits another read
after five seconds while the same view and request basis remain current.
The refusal remains visible during the read. Closing the view, motion or
changing that basis cancels the retry.
Targets are unread and Align closed until the
current request answers. A late answer cannot reopen an older target, even
after returning to identical numbers. The hold is tied to that request key.
It sends `expected_target {b,c}` beside expected_plane; Orient solves again
and refuses a difference over 1e-6 degrees before its first effect. Existing
callers without the optional target retain their previous contract. The
picture shows Z up then B/C and explicitly says the path is not checked.
The instruction says Jog X/Y clear, then hold. Align shows Tilt beside B/C,
from the same normal-to-Z angle as the face candidate; the help distinguishes
that plane tilt from the head's joint angles.

## Gateway-owned recovery

`plane_results.recovery` is null or `{restore_id, possible, reason}`;
`old_definition` supplies its review picture. A missing field means unread,
never no recovery. The gateway uses ONE refusal function for publication
and restore admission: result, reader/link, pose and G54. Publication only
uses cached facts; the write still requires fresh proof before effects.
The page neither saves recovery from replies nor rebuilds eligibility.

Consequently a second page or reload sees the same saved plane and refusal
even without the failed command's reply. Only possible=true plus fresh,
settled machine state can expose the restore action. Navigation never calls
reset. Restore completion also requires recovery to disappear and the later
plane/G59 frame to match. Refusal keeps the old definition visible, names
the gateway reason, and offers neutral navigation to Face.

## Probe Face and local zero

Probe Face: **Face → Align → Zero → Tool → Ready**. Each point needs its
own held Probe Point action and a later matching published collection
revision. No automatic move connects the points. Three complete points
permit Define; an optional fourth reports its distance without a new
client-side pass threshold. All fitting and candidate values come from the
gateway. The illustration's example geometry supplies no command values.
The measured tilt uses the normal angle formatter, without a new limit.
A rejected fit preselects the gateway's remeasure_slot in the picture,
contact selector and instruction.
The instruction names the next contact and holding; from point 2 it first
asks to raise Z. The search arrow carries the confirmed maximum beside it,
clear of contact numbers, the probe and corner controls.

Zero starts with a local Z measurement or explicit Keep Existing Z, followed
by four contacts at the chosen outside corner or two holes. The picture
selects the corner and shows completed, next and open contacts. All four
drawing coordinates remain visible together. Hole diameter bounds and exit
height start empty. Search, lift and feeds come only from confirmed probing
settings; form defaults cannot authorize a stroke. A changed corner or
drawing cannot reuse earlier contacts as matching new measurements.

A complete contact needs explicit Replace Point. A failed contact can be
probed again directly; that command still carries replace=true and the
current record ID/revision. An unread or incomplete record grants nothing.
Opening Zero adopts the corner or hole drawing from published measurements;
the remaining input draft survives step and tab changes. Source or plane
changes discard it, including diameter bounds, exit height and KEEP choices.
Each commit component is measured or KEEP; all KEEP is only a local choice.
A mixed commit waits for the returned full plane in a later settled
Plane/G59 publication. Reset is held, bound to the record revision and
closed while recovery is open. Gateway invalid_reason takes precedence.
Changing source or commanded pose cancels a held stroke, and a late old
reply cannot confirm the new source.
Completed Zero initially shows an overview: the picture, four result values
labelled as changes from the current plane zero, and the drawing values fit
at 100 percent. Selecting a contact exposes Replace Point. Wall names are
Front/Back Edge and Left/Right Edge for the selected corner; command fields
remain x/y.

Once a commit or restore has positively confirmed its definition, active
Plane/G59 frame and unchanged numeric G54, a failure of the final full G54
proof leaves that result applied. It cannot reopen recovery to the old
plane. The missing proof remains in coord_read and the coordinate ledger;
the guide says **Plane set — G54 not confirmed** and offers Read G54.
A stop before positive confirmation retains the existing recovery behavior.

The inner picture/input area may scroll at 150 percent; the main step rail,
action and refusal stay visible. At 100 percent the tested Full HD and
portrait forms fit without inner scrolling. Probe, stock and contact marks
share their scale; label fonts keep their token size. The next action uses
primary and Reset stays neutral.

## Tool, Ready and the large Draft

Probe Face's Tool sequence is upright, change/measure, align again. Each
motion needs a separate hold; the change route comes from confirmed
toolsetter settings and the standard manual-change dialog. Upright and
change require table zero. A known cutter already in the spindle with its
own applied G43 length can instead be explicitly accepted without moving.
The spindle's cutter is preselected, never an arbitrary first table row.
Only later matching read-back completes the operation; the final button is
Finish and the step remains Ready.

Every M600 opens all coordinate rows, so a successful measurement ends with
G54 unread (`coord_basis` unconfirmed), not failed. `PlaneStatus.g54Open`
holds the shown numbers only while the row is merely open: no finding, no
tilted stamp, a working reader. While they still equal the basis the change
started on, the measured cutter stands (`unreadTool`) and Align Head Again is
open; `twp_orient` reads and compares G54 before it moves and proves it
afterwards. No step is done until that proof, and every other action still
asks for the read. A visibly different G54, tool, plane, length or reader
confirms nothing. The viewer and Jog say "Plane · G54 not read" then, never
the red pose warning. The page sends no read of its own. After an M600 from
the Tools tab the two shorter ways offer Read G54.

Known Angles/Current Head retain their
shorter rails and Choose Tool navigation to the Tools tab, not an internal
Tool step.

Ready names Program zero · G59 and its measured/kept kind. Its help says to
use G59 in the program; Clear plane returns to Machine/G54 without moving
the head or changing G54's numbers.

Known Angles and a complete valid Face candidate feed a separate large Draft
outline, axes and label. There is no second fit, saved machine plane or
status fill. `viewer/draftPlane.ts` packs Datum + Origin and the same matrix's
Z/X columns in the work group's frame, so the table transform acts once.
Only a declared native mm machine is supported; modal G20 does not turn it
into a native inch machine. Closing, source/G54 loss, an invalid candidate
and simulation hide Draft. Scene rebuild and theme changes preserve a valid
candidate; machines without plane capability allocate none. Actual plane,
DRO, program, collision and autofit are untouched. Its label yields to the
existing 3D labels; at 900×1200/150 % the existing HTML DRO can cover it.

## Picture and layout rules

The picture components reuse ToolGlyph, semantic axis/font tokens
and the guide's arrow dimensions. They show explanatory stock, not a loaded
collision model or a clearance proof. Labels remain outside drawing lines.
The entry uses fixed examples: a 20° plane and angle arc, a head normal to
that face with its tip at zero, and a vertical probe with three numbered
contacts. Only the button repeats the method name visibly. Step pictures
continue to draw the actual spindle tool. Head and Align use the same
rotary coordinate formatter. Recovery examples use the gateway's exact
`_restore_refusal` and `_LOCAL_BASIS` texts.

The entry drawings fit their projected geometry into the card with the
`--gap-section` margin; their text keeps the normal token size. These small
examples omit axis letters, and Probe Face omits the coordinate cross too.
Its probe touches point 1; the three contacts spread across the face and
their numbers sit directly beside them. Known Angles shows an accent arc
between the horizontal reference and the inclined edge, with 20° beside it.
In the larger step drawings each axis letter stays at its arrow tip.

The measured pane width and height choose the method tabs or the existing
MachineSelect in the header. At 150% the inner picture/field area may scroll;
the rail, action and refusal stay fixed. In a shallow pane, labelled fields
precede the picture. Focus reveals the whole FormField including its label,
also while the number pad changes the available pane height. The browser
matrix checks 1920×1080, 900×1200 and 1080×1920 at both zooms and themes,
plus the two complete input rows at 1600×1000. It also changes pane width
without changing the window to exercise both navigation forms.
