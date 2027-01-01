# Plane guide — pure state, part 25A

`src/planeGuide.ts` is the state kernel for the accepted three methods. It
does not import Vue, issue a command, start a motion, change the selected tab
or write G54. `planeGuide.test.ts` contains a separate spec for each method
and the shared disturbance/recovery tables. The actual panel and transport
adapter follow in 25B; Probe Face is connected in 25C and Tool in 25D.

## Reading and keeping state

Use `newPlaneGuide` once per guide lifetime. Keep this memory outside the
panel's mount lifetime. Use `selectPlaneWay` to change method; recreating
memory on a tab change would discard a recovery right. On **every adopted
status**, including when the guide is hidden, assign `observePlaneGuide`'s
return value. `planeGuideView` is a pure projection, not that assignment.
Navigation is independent: `start` says where to resume after losing a
basis, but opening a step proves nothing and starts nothing.

The status adapter must supply the current full G54 row (XYZABCUVWR), the
plane origin, proper rotation and saved datum from one snapshot, the active
flag, the interpreted kinematic frame and fixture, live ABC and the remap's
ABC orient stamp. A missing plane reading is `undefined`; `null` is reserved
for a positively read absent plane. `settled` is true only after the line is
finished with the interpreter idle and in-position. A command reply's `ok`
is not a status field and is never a completion event.

`datumMatches` needs a positive comparison with the saved datum in the SAME
storage frame. It is not `!twpDatumStale`, whose false also means unread or
not comparable. This protects adopting an existing plane after G54 changed
before this guide was opened. If the frame/provenance needed for that
comparison is unknown, pass null and keep completion closed.

`toolLengthKnown` is the existing tool data's statement that the spindle
tool's required measurement is known **and its offset is applied**. It is
not `length != 0`, not a remembered tool-change request and not the previous
tool's metadata. `motionWhy` comes from the owning command's current gate;
unread means closed. This kernel adds guide-specific reasons, not replacement
motion authorization. Start controls still use Machine* holds and the
gateway validates each request again. Stop never inherits a start gate.

## Positive read-back, not command acknowledgements

For definition, zero commit and restore, remember the current WS session
and the publication number when the **correlated command has ended successfully**. A
read-back event contains these as `connection` and `after`, plus the expected
definition. Only a later, fresh, settled adopted status in that same
connection with the expected matrix/origin/datum binds the step. Do not emit
an event just because an unrelated status happens to resemble the target.
Read-back tolerances match `plane_setup.definition_matches` (2e-6 mm and
2e-8 matrix entries), G54 the `PARAMETER_FILE_TOL` (0.000000501) and rotary
display/read-back the existing `TWP_POSE_EPS_DEG`. Unknown is never done.

`useExisting` accepts the explicitly displayed plane against the current
fresh, settled snapshot; it does not pretend that a command ran. Likewise,
`keepPlaneZero` is an operator choice for the bound active plane, without a
measurement or a write. Neither choice can discard an open recovery. This
also covers keeping all components when no measurement collection exists.

Known Angles: **Zero → Angles → Align → Ready**. Keep Zero is an operator
choice for the complete G54 just read in identity/G54. Definition alone
does not imply that choice. The angles command remains `convention: rotated`;
this module neither computes angles nor constructs G-code.

Current Head: **Head → Ready**. Head requires the captured definition,
active plane/G59 and an actual matching orient stamp, not just defined=1.

Probe Face: **Face → Align → Zero → Tool → Ready**. Points and candidates
alone do not finish Face; applied results alone do not finish Zero. The
committed plane must be read back. A kept zero remains explicitly `kept`,
never labelled measured. The point/measurement details and per-component
KEEP choices remain the collection/result view's responsibility in 25C.
The kernel's zero kind describes the whole zero: `measured` for all measured,
`kept` for all kept, `mixed` for a mixture; it is not a component list.

Tool's physical substeps are upright, change/measure, align again. A probe
still loaded cannot finish Tool or Ready. Table motion preserves a committed
table-relative zero but invalidates alignment. Going upright intentionally
with the probe after Zero resumes at Tool. An unknown tool/length cannot
finish it. With the new cutter still upright, resume at Tool / Align again;
an ABC change in the active plane instead resumes Align. Tool changes require table zero (existing 0.05 degree tolerance),
upright B/C, identity frame and inactive plane. The specific tool-change gate
continues to own the other machine conditions.

## Lost basis and recovery

A known G54 or session/link/reader change permanently drops the bound
definition/zero and returns to Zero, Head or Face as appropriate. Returning
to the old numbers does not resurrect a discarded binding. Missing fresh
data suspends the marks. An ABC change keeps the plane but returns to Align
(Head for Current Head). Active=1 while the kinematics are identity does not
prove the plane frame. Align is admitted only in G54 or active Plane/G59;
other fixtures say **Select G54 first** before any command is sent.

A failed commit's `old_definition` and `restore_id` are kept separately
from status collections. Their absence in a subsequent status cannot erase
them. Reset remains closed until confirmed restore or a newly confirmed
definition/commit. A rejected restore retains the old definition for review,
revokes its executable right and resumes Face/Align with the refusal. The
collection's `invalid_reason` takes precedence over generic command errors.

During a freshness gap or unknown current epochs the old definition stays
visible, but Restore is closed. Fresh proof of the SAME connection can open
it again. An observed changed session/link/reader permanently revokes it;
a later matching number cannot re-enable that right. A replacement
definition can still be bound explicitly.

## Transport follow-up required in 25B

At base `ad0a015b`, `plane_points` and `plane_results` are top-level status
siblings (`ws_fanout.build_status_envelope`). `measurement_basis` in the
commit response contains its old `measurement.connection_epoch` and
`reader_epoch`. These are **not current connection identities**. The live
status supplies `reader_stale`, but does not expose current link and reader
generations; a quick reader restart need not yield a stale frame.

The adapter must therefore add a small current-connection envelope, tied to
the status publication's owner and reader (not an independently sampled
new reader attached to an old publication), and carry/drop it with that
adopted frame. Include the page's own WS generation. Until current identities
are known, `connection=null` keeps all binding and Restore closed. Do not
substitute the old collection basis. This patch intentionally exposes the
missing contract; it does not claim a functioning live panel yet.

Keep the saved recovery in page lifetime memory across view changes, not in
localStorage: a page reload / new connection cannot resurrect its execution
right. A separate review-only saved definition is possible, but is not a
command capability.
