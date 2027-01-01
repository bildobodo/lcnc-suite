# Plane Setup

Setup → Plane Setup opens the guide in the existing side pane. Capture,
Orient and Clear remain in the Setup strip. Known Angles and Current Head
are connected in 25B. The pure state already covers Probe Face, its local
zero and tool-change stages; those controls follow in 25C/D. No screen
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
A missing, stale or raced reader picture is unread. No saved snapshot is
paired with a newly sampled source identity.

`joint_commanded_pos` comes from that STAT poll, only on TWP-capable machines;
else it is null and STAT.joint_position is not read. The preview changes on
commanded motion, not on encoder jitter. LinuxCNC's MAX_JOINTS tuple is read
as its first six XYZABC entries, like plane_motion.commanded_joints; trailing
unconfigured slots do not invalidate the preview. The display still draws actual ABC.

The adapter requires the complete G54 row (XYZABCUVWR). Under G54 it uses
the polled offsets; otherwise only the confirmed cached G54 row. A positive
same-storage-frame comparison of the datum is mandatory, using the shared
TWP_PROV_A_EPS (0.01°) for a recorded near-zero table angle. Unknown provenance
is not equality and `!twpDatumStale` is not a substitute. Parameter-file
precision uses 0.000000501, definition read-back 2e-6 mm and 2e-8 matrix
entries, rotary state the existing `TWP_POSE_EPS_DEG`.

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

## Free preview, held motion

Opening Align reads `twp_orient_plan {expected_plane}`: the existing solver
and admissions, through a bound fresh STAT read, with the arm factored out
for this read only. No set_mode, synch, MDI, wait in the status cycle, saved
plan or plan identifier. G54 is compared if available without synch; the
movement still performs its existing fresh proof. A running program yields
no preview target. The free read is documented in controlInventory.

The page asks again after changes to the plane, commanded joints, tool or
plane_session, only at rest. Targets are unread and Align closed until the
current request answers. A late answer cannot reopen an older target, even
after returning to identical numbers. The hold is tied to that request key.
It sends `expected_target {b,c}` beside expected_plane; Orient solves again
and refuses a difference over 1e-6 degrees before its first effect. Existing
callers without the optional target retain their previous contract. The
picture shows Z up then B/C and explicitly says the path is not checked.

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

## Remaining stages

Probe Face: **Face → Align → Zero → Tool → Ready**. Point/measurement
details and corner/two-hole choices follow in 25C. KEEP remains distinct
from measured zero. Tool's sequence is upright, change/measure, align again;
it needs table zero and the spindle tool's own applied G43 length. Its
controls and the draft plane in the large viewer follow in 25D.

The two new picture components reuse ToolGlyph, semantic axis/font tokens
and the guide's arrow dimensions. They show explanatory stock, not a loaded
collision model or a clearance proof. Labels remain outside drawing lines.

The measured pane width and height choose the method tabs or the existing
MachineSelect in the header. At 150% the inner picture/field area may scroll;
the rail, action and refusal stay fixed. In a shallow pane, labelled fields
precede the picture. Focus reveals the whole FormField including its label,
also while the number pad changes the available pane height. The browser
matrix checks 1920×1080, 900×1200 and 1080×1920 at both zooms and themes,
plus the two complete input rows at 1600×1000. It also changes pane width
without changing the window to exercise both navigation forms.
