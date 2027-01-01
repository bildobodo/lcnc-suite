import type { Permissions } from './permissions';

export type ControlGate = keyof Permissions;

// ── Button definitions ──

export interface ButtonDef {
  gate: ControlGate;
  variant: 'default' | 'primary' | 'warn' | 'danger' | 'estop';
  size: 'xs' | 'sm' | 'md' | 'lg' | 'cell';
  icon?: boolean;
  muted?: boolean;
  inline?: boolean;
  /** The value look (Btn.vue `.b-value`): an editable table value. */
  value?: boolean;
  /** The area look (Btn.vue `.b-area`): a block of readout text that IS the
   *  control — its own typography, wrapping, a tint on hover/press. */
  area?: boolean;
  mono?: boolean;
  // Disable while a probe operation is in flight (st.probing). Centralises
  // the ~14 ad-hoc `:disabled="probing"` props that were scattered across
  // ProbePanel and the tool actions in App.vue. MachineBtn injects the
  // 'probing' ref provided by App.vue and ANDs this flag into isDisabled.
  whileProbing?: boolean;
  // Press-and-hold to fire instead of a plain click — accidental-tap
  // protection for buttons where one touch starts machine motion (probe
  // cycles, rapids, spindle start). MachineBtn swallows the native click
  // and fires the @click handler after HOLD_FIRE_MS with a visual fill;
  // releasing or sliding off early cancels. Note: this makes the button
  // dead to keyboard Enter/Space — these ops have keyboard-shortcut and
  // gamepad paths that bypass the button. Per-instance override via the
  // MachineBtn `hold` prop.
  hold?: boolean;
  /** A TabNav tab (design wave D3): its look in Btn.vue. */
  tab?: 'main' | 'sub';
}

/** Press-and-hold duration for hold-to-fire buttons (ButtonDef.hold). */
export const HOLD_FIRE_MS = 500;

export const BUTTON_TYPES = {
  // Program control. Starting motion is a hold (design wave D6, operator
  // decision 2026-09-25): Start, Step and Resume — the caller binds the hold
  // to the program (holdKey). Pause and Abort stop motion: taps.
  start:          { gate: 'run',      variant: 'primary', size: 'md', hold: true },
  step:           { gate: 'step',     variant: 'default', size: 'md', hold: true },
  // the start question's override (start message): a start without its
  // finished check — amber like jogging before homing, always a hold
  startAsk:       { gate: 'run',      variant: 'warn',    size: 'md', hold: true },
  stepAsk:        { gate: 'step',     variant: 'warn',    size: 'md', hold: true },
  pause:          { gate: 'pause',    variant: 'default', size: 'md' },
  resume:         { gate: 'resume',   variant: 'default', size: 'md', hold: true },
  abort:          { gate: 'abort',    variant: 'danger',  size: 'md' },

  // MDI / motion. Send is a hold like Start (operator 2026-11-27): the
  // caller binds it to the line SHOWN (holdKey) — a change during the hold
  // sends nothing; the physical Enter in the line stays instant (like Space, K13)
  mdi:            { gate: 'ready',    variant: 'primary', size: 'md', hold: true },
  goTo:           { gate: 'machineFrame', variant: 'default', size: 'md', hold: true },   // → Home / → G30: G53 routines
  goZero:         { gate: 'goZero',   variant: 'default', size: 'md', hold: true },   // → Zero: mode-aware (gateway go_to_zero)
  home:           { gate: 'zero',     variant: 'default', size: 'md', hold: true },
  unhome:         { gate: 'zero',     variant: 'default', size: 'md', hold: true },

  // Probe
  probe:          { gate: 'probeCycle',      variant: 'default', size: 'md', whileProbing: true, hold: true },
  // A probe-grid cell: the probe cycle's gate and hold, a square glyph cell.
  probeCell:      { gate: 'probeCycle',      variant: 'default', size: 'cell', whileProbing: true, hold: true },
  // A calibration cycle measures the probe itself: every rotary at 0
  // (command_policy CALIBRATION_GATE).
  calCell:        { gate: 'toolMeasure',     variant: 'default', size: 'cell', whileProbing: true, hold: true },
  probeReset:     { gate: 'probe',    variant: 'danger',  size: 'md', whileProbing: true },
  // P5: decide the calibration candidate — the writer's arm (operator O-2:
  // any armed client); Discard changes the shared candidate, so it is no `always`
  calApply:       { gate: 'armed',    variant: 'primary', size: 'md' },
  calDiscard:     { gate: 'armed',    variant: 'danger',  size: 'md' },
  // Surface-map scan: `probe` plus every rotary parked at zero. The map is a
  // number for axis Z, valid only with the tool normal to the mapped surface and
  // the grid aligned to the work, so probing one tilted is directionally wrong.
  // the guided surface map (SurfaceGuide.vue): ON needs every rotary at zero;
  // OFF stays open at idle, also while an ON is on its way, which closes `ready`
  compOn:         { gate: 'surfaceComp', variant: 'primary', size: 'md', whileProbing: true },
  compOff:        { gate: 'idle',     variant: 'default', size: 'md', whileProbing: true },
  guideProbe:     { gate: 'probeCycle', variant: 'default', size: 'md', whileProbing: true, hold: true },
  guideFit:       { gate: 'armed',    variant: 'default', size: 'md' },
  guideNext:      { gate: 'always',   variant: 'default', size: 'md' },
  surfaceScan:    { gate: 'surfaceScan', variant: 'default', size: 'md', whileProbing: true, hold: true },

  // Tool. Loading, measuring and unloading move the machine (the G53 tool
  // change, M600 at the setter): holds like Start (machine day 2026-12-05 M7 —
  // the table's T<n> and Unload started on a tap). The caller binds the hold to
  // its target (holdKey: the tool and the route).
  toolLoad:       { gate: 'machineFrame',    variant: 'default', size: 'md', hold: true },
  // The Tools tab's main action — primary, like Start and Run (operator 2026-10-02)
  toolMeasure:    { gate: 'toolMeasure',     variant: 'primary', size: 'md', whileProbing: true, hold: true },
  toolUnload:     { gate: 'machineFrame',    variant: 'default', size: 'md', whileProbing: true, hold: true },

  // Spindle
  // Fwd / Rev / ±: `ready`, or unhomed in MANUAL where the machine declares
  // WEBUI_SPINDLE_BEFORE_HOMING (operator Q1, button gates D).
  spindleFwd:      { gate: 'spindleManual', variant: 'default', size: 'md', hold: true },
  spindleRev:      { gate: 'spindleManual', variant: 'default', size: 'md', hold: true },
  // The spindle stop at idle: no arm, no homing (button gates BG-18).
  spindleStop:     { gate: 'spindleStop', variant: 'danger',  size: 'md' },
  spindleIncrease: { gate: 'spindleManual', variant: 'default', size: 'md' },
  spindleDecrease: { gate: 'spindleManual', variant: 'default', size: 'md' },

  // Coolant (override gate: toggleable during program execution, like overrides)
  flood:          { gate: 'override', variant: 'default', size: 'md' },
  mist:           { gate: 'override', variant: 'default', size: 'md' },

  // Jog
  jog:            { gate: 'jog',      variant: 'default', size: 'sm', mono: true },
  // The jog pad's centre Stop: jog_stop for every axis — a stop, open to a
  // disarmed client (button gates BG-08 / BG-01: a closed start never
  // closes its stop; the gateway answers a stop it did not start as a no-op).
  jogStop:        { gate: 'always',   variant: 'danger',  size: 'sm', mono: true },

  // Overrides
  overridePreset: { gate: 'override', variant: 'default', size: 'xs' },
  // A rate row's 100 % and its − / + (speeds plan v5 S2): one step per
  // press, the row's own control height.
  overrideReset:  { gate: 'override', variant: 'default', size: 'md' },
  rateStep:       { gate: 'override', variant: 'default', size: 'md' },
  // A preselection for the NEXT jog (button gates BG-05): free in every
  // state — a running jog keeps the speed it started with.
  jogSpeedReset:  { gate: 'always',   variant: 'default', size: 'md' },
  jogSpeedStep:   { gate: 'always',   variant: 'default', size: 'md' },

  // File operations
  // Reload / unload the program (BG-03): programLoad — no E-Stop, power or homing term.
  fileOp:         { gate: 'programLoad', variant: 'default', size: 'md' },
  // Opening a file browser and a tool library's import PREVIEW (Files,
  // Upload to preview, Preview again): reading, never a machine or file
  // effect — free (button gates BG-02 / BG-14: reading, export and the
  // import preview stay free; applying is toolTableWrite).
  fileBrowse:     { gate: 'always',   variant: 'default', size: 'md' },
  // Download (Program, Tools, Macros): a read — it moves nothing, so it
  // works whatever the machine does (the outer Gate still needs armed)
  fileDownload:   { gate: 'always',   variant: 'default', size: 'md' },
  // The editor's Discard throws the edit away: danger (every Discard is
  // danger — design wave D1, N31; live look 2026-10-01). It writes nothing,
  // so no machine state may trap an edit: never gated (button gates B — the
  // Save beside it now stays open in E-Stop, where `setup` closed this).
  fileDiscard:    { gate: 'always',   variant: 'danger',  size: 'md' },
  // The writes (button gates BG-14): a program or macro file under
  // `sourceWrite`, the tool table under `toolTableWrite` — the gateway
  // checks the same rule again at the commit, for this connection.
  fileSave:       { gate: 'sourceWrite',    variant: 'primary', size: 'md' },
  sourceOp:       { gate: 'sourceWrite',    variant: 'default', size: 'md' },
  sourceDanger:   { gate: 'sourceWrite',    variant: 'danger',  size: 'md' },
  toolOp:         { gate: 'toolTableWrite', variant: 'default', size: 'md' },
  toolSave:       { gate: 'toolTableWrite', variant: 'primary', size: 'md' },
  toolDanger:     { gate: 'toolTableWrite', variant: 'danger',  size: 'md' },

  // Settings resets (button gates BG-19, package C): a display section
  // resets for any client; every other section needs the writer's arm —
  // the same classification the gateway applies to the save (Q2).
  resetDisplay:   { gate: 'always',   variant: 'danger',  size: 'md' },
  resetProtected: { gate: 'armed',    variant: 'danger',  size: 'md' },
  // Controls that change a PROTECTED settings section outside a form field
  // (the MDI history's Clear, the macro bar's membership and order, a key
  // binding's removal, a gamepad profile): dimmed with "Not armed" while
  // disarmed (operator decision 2026-10-26, Q2 "the rest armed") — the
  // looks of inline / inlineMd / listAction / dialogConfirm / dialogDanger.
  settingInline:      { gate: 'armed', variant: 'default', size: 'sm' },
  settingInlineMd:    { gate: 'armed', variant: 'default', size: 'md' },
  listActionSetting:  { gate: 'armed', variant: 'default', size: 'md', icon: true },
  // Settings › Devices (settings split): THIS browser's own profile needs
  // no arm; another device's only armed (listActionSetting).
  deviceOwnAction:    { gate: 'always', variant: 'default', size: 'md' },
  listActionDevice:   { gate: 'always', variant: 'default', size: 'md', icon: true },
  dialogSettingConfirm: { gate: 'armed', variant: 'primary', size: 'md' },
  dialogSettingDanger:  { gate: 'armed', variant: 'danger',  size: 'md' },

  // WCS selection
  wcs:            { gate: 'probe',    variant: 'default', size: 'sm' },
  // Offsets tab: clear one fixture / all — `clear_wcs` is probe-tier on the
  // backend (command_policy), and a destructive write gets the same hold as
  // Zero / Home (operator decision 2026-09-19).
  wcsClear:       { gate: 'probe',    variant: 'default', size: 'md', hold: true },
  coordRead:      { gate: 'parameterRead', variant: 'default', size: 'md' },   // F-G5X: no switch out of ON + AUTO
  wcsClearAll:    { gate: 'probe',    variant: 'danger',  size: 'md', hold: true },
  // TWP re-orient: re-solves the head at the current table pose. It MOVES the
  // rotaries, so it carries the probe tier (idle + homed + no eoffset), not
  // jogFrame's — a jog-frame switch is a stationary relabel, this is motion.
  // hold: like every other motion-initiating button (home, goTo, zero…) —
  // it sits next to the WCS radios on a touch-first strip.
  twpReorient:    { gate: 'probe',    variant: 'default', size: 'md', hold: true },
  planeDefine:   { gate: 'twpDefine', variant: 'primary', size: 'md' },
  planeAlign:    { gate: 'twpOrient', variant: 'primary', size: 'md', hold: true },
  planeUpright:  { gate: 'twpOrient', variant: 'primary', size: 'md', hold: true },
  planeRestore:  { gate: 'planeResultCommit', variant: 'primary', size: 'md' },
  planeFaceProbe: { gate: 'probeCycle', variant: 'primary', size: 'md', whileProbing: true, hold: true },
  planeProbe:    { gate: 'planeProbeCycle', variant: 'primary', size: 'md', whileProbing: true, hold: true },
  planeMeasureReset: { gate: 'armed', variant: 'default', size: 'md', hold: true },

  // Zero / touchoff — the `touchoff` command (gateway-routed G10 L20 or the
  // Plane-mode remap; needs homed + !eoffset + the kins-mode × fixture rule).
  // Linear and rotary letters carry different rules, hence two types.
  zero:           { gate: 'touchoff', variant: 'default', size: 'md', hold: true },
  zeroRotary:     { gate: 'touchoffRotary', variant: 'default', size: 'md', hold: true },

  // One-button plane capture at the tool tip (workflow 2): the gateway's
  // twp_capture command drives G69 → G68.3 at the tip → M530 Q2 (adopt the
  // current pose — a plain G53.1 may pick the other rotary branch) → plane
  // touch-off (M535, XYZ zero → DRO 0 at the tip, datum in G54) as separate
  // MDIs (remapped G-codes never run inside an o-sub from MDI).
  // hold: the orient is a G53 G0 — zero-length by construction,
  // still motion. Gate = the backend's twp_capture_check verbatim.
  twpCapture:     { gate: 'twpCapture', variant: 'default', size: 'md', hold: true },
  // Clear plane: plain MDI G69 (idempotent, guardless, restores identity
  // kins + G54 — nothing to refuse, hence no typed command). `ready` tier:
  // a stationary relabel like the jog-frame switch, not motion. hold: a
  // tap-guard on a setup-destroying action.
  twpClear:       { gate: 'ready',    variant: 'default', size: 'md', hold: true },

  // Macros (design wave D6, UI-D02 / N95): a macro runs MDI motion, so it
  // runs on a hold like every motion button — the bar button itself for a
  // macro without parameters (the caller sets hold + holdKey), the dialog's
  // Execute for one with parameters (opening the dialog is no motion).
  macro:          { gate: 'probe',    variant: 'default', size: 'md' },
  macroExecute:   { gate: 'probe',    variant: 'primary', size: 'md', hold: true },
  // The Macros tab's Run (package 5): the bar button's class; a macro with
  // parameters overrides `hold` — a tap opens its dialog
  macroRun:       { gate: 'probe',    variant: 'primary', size: 'md', hold: true },

  // Safety
  arm:            { gate: 'always',   variant: 'default', size: 'lg' },
  estop:          { gate: 'always',   variant: 'estop',   size: 'lg' },
  machineOn:      { gate: 'always',   variant: 'default', size: 'lg' },

  // Shutdown
  shutdown:       { gate: 'armed',    variant: 'danger',  size: 'md' },
  // Dev builds: trips the simulated probe input (halcmd) — a machine-side
  // effect, the gateway's `armed` class (package C: it relied on the outer
  // fieldset).
  simTrip:        { gate: 'armed',    variant: 'default', size: 'md' },

  // ── Gated dialog actions (confirm/danger that require machine state) ──
  dialogReady:    { gate: 'ready',   variant: 'primary', size: 'md' },
  dialogIdle:     { gate: 'idle',    variant: 'primary', size: 'md' },
  dialogReadyDanger: { gate: 'ready', variant: 'danger', size: 'md' },
  // A destructive dialog action under the action's own gate (N42): the look
  // never replaces the gate — `dialogDanger` is `always` (the file and
  // tool-table writes: sourceDanger / toolDanger).

  // ── UI buttons (gate: always — no permission, styling only) ──
  close:          { gate: 'always',  variant: 'default', size: 'md',  icon: true },
  // A window header's icon that is NOT a close (the camera's minimize /
  // expand, design wave D9): the X stays the only `close`.
  windowToggle:   { gate: 'always',  variant: 'default', size: 'md',  icon: true },
  // TabNav tabs (design wave D3): main = the side pane's areas, sub = a
  // section's views (Probing, Settings, HAL). Height --control-h.
  tabMain:        { gate: 'always',  variant: 'default', size: 'sm',  muted: true, tab: 'main' },
  tabSub:         { gate: 'always',  variant: 'default', size: 'sm',  muted: true, tab: 'sub' },
  viewPreset:     { gate: 'always',  variant: 'default', size: 'sm' },
  viewerQuickToggle: { gate: 'always', variant: 'default', size: 'sm' },
  viewerTrackMode: { gate: 'always', variant: 'default', size: 'sm' },
  // Program-scrub / simulation bar. `scrub` controls are display-only; the
  // MODE itself is what gates machine actions (permissions.ts SIM_GATES).
  // The Sim toggle uses `:selected` for its active state, like other toggles.
  scrub:          { gate: 'always',  variant: 'default', size: 'sm' },
  overlayToggle:  { gate: 'always',  variant: 'default', size: 'xs' },
  dialogCancel:   { gate: 'always',  variant: 'default', size: 'md' },
  dialogConfirm:  { gate: 'always',  variant: 'primary', size: 'md' },
  dialogDanger:   { gate: 'always',  variant: 'danger',  size: 'md' },
  listAction:     { gate: 'always',  variant: 'default', size: 'md',  icon: true },
  // A list row's pencil / Trash2 whose action writes (the tool table's and
  // the macros' edit and delete): the listAction look, the action's gate
  // (design wave D4, UI-N67; button gates BG-14).
  listActionTool:   { gate: 'toolTableWrite', variant: 'default', size: 'md',  icon: true },
  listActionSource: { gate: 'sourceWrite',    variant: 'default', size: 'md',  icon: true },
  // Removing a gamepad profile: destructive, outside a dialog; the gamepad
  // configuration is a protected section — armed (package C, Q2).
  profileRemove:  { gate: 'armed',   variant: 'danger',  size: 'md' },
  nav:            { gate: 'always',  variant: 'default', size: 'md' },
  inline:         { gate: 'always',  variant: 'default', size: 'sm' },
  // The "More" disclosure's trigger (MoreMenu.vue): opening it is no machine
  // action — its items keep their own gates.
  more:           { gate: 'always',  variant: 'default', size: 'md' },
  // An offset cell's value: opens the number keypad for that fixture × axis
  // (operator P5 — the cell used to open only on a click, with no keyboard
  // path). G10 L2 is a probe-tier write (command_policy).
  offsetCell:     { gate: 'probe',   variant: 'default', size: 'sm',  value: true },
  // The Safety strip's active G/M codes: one tap opens the G-code reference
  // on "Active now" (operator 2026-10-03, variant B). Navigation only.
  activeCodes:    { gate: 'always',  variant: 'default', size: 'sm',  area: true },
  // G30's stored position (operator P4, Codex R21–R24): no motion. Taking
  // the current position over and saving are machine-frame only (our G30
  // routines address it with G53 moves); a confirming read synchs — idle.
  g30Capture:     { gate: 'g30Capture', variant: 'default', size: 'md' },   // + standstill (Codex R25 OP-I02)
  g30Save:        { gate: 'g30Write',     variant: 'primary', size: 'md' },   // machineFrame + the synch (BG-13)
  g30Read:        { gate: 'parameterRead', variant: 'default', size: 'md' },   // no synch ON + AUTO (BG-13)
  g30Discard:     { gate: 'always',   variant: 'danger',  size: 'md' },   // the draft only; waits for a sent save (P4-6)
  // Discard in an inline note is the same destructive choice as in a
  // dialog — danger wherever it appears (design wave D1, UI-N31).
  inlineDanger:   { gate: 'always',  variant: 'danger',  size: 'sm' },
  // Re-reading after a failed read never needs a permission: the ONE retry
  // type of every .statusNote (design wave D1, UI-N28).
  retry:          { gate: 'always',  variant: 'default', size: 'md' },
  surfaceRefresh: { gate: 'always',  variant: 'default', size: 'md' },
  inlineXs:       { gate: 'always',  variant: 'default', size: 'xs' },
  inlineMd:       { gate: 'always',  variant: 'default', size: 'md' },
  bannerAction:   { gate: 'always',  variant: 'default', size: 'md' },
  // Banner buttons are ONE family (design wave D1, UI-N25): the trip
  // acknowledgement and the program reload are banner actions too.
  bannerAck:      { gate: 'always',  variant: 'primary', size: 'md' },
  bannerReload:   { gate: 'programLoad', variant: 'default', size: 'md' },
  bannerAbort:    { gate: 'abort',   variant: 'danger',  size: 'md' },
  // Banner Home All: `home_all` is ZERO-tier on the backend (idle + !eoffset).
  bannerHome:     { gate: 'zero',    variant: 'default', size: 'md', hold: true },
  // Manual tool-change confirm: armed and a FRESH pending request, closed in
  // simulation (button gates BG-17) — mid-program, never idle/ready.
  toolChangeConfirm: { gate: 'toolChangeConfirm', variant: 'primary', size: 'md' },
  // the compensation's question: what sends the program on is a hold like Resume
  compContinue:      { gate: 'compAnswer', variant: 'primary', size: 'md', hold: true },
  compContinueOther: { gate: 'compAnswer', variant: 'default', size: 'md', hold: true },
  compAnswer:      { gate: 'compAnswer', variant: 'primary', size: 'md' },
  compAnswerOther: { gate: 'compAnswer', variant: 'default', size: 'md' },
  headerIcon:     { gate: 'always',  variant: 'default', size: 'md',  icon: true },
  // A DetailsPopover's trigger beside a section's "?" in the side pane (the
  // Sim tab's check basis): reading, never a machine action — the icon look
  // at the section row's size.
  detailsIcon:    { gate: 'always',  variant: 'default', size: 'sm',  icon: true },

  // ── Number keypad ──
  numKey:  { gate: 'always', variant: 'default', size: 'lg', mono: true },  // digits, decimal
  numOp:   { gate: 'always', variant: 'default', size: 'lg', mono: true },  // operators, ±, ( )
  numDel:  { gate: 'always', variant: 'default', size: 'lg' },              // ⌫ backspace
  numClr:  { gate: 'always', variant: 'default', size: 'lg' },              // Clr — clears the unconfirmed entry only: no danger style (UX-03)
  numEq:   { gate: 'always', variant: 'primary', size: 'lg', mono: true },  // ═ evaluate
  // Both keyboards' X and the number keypad's Discard are red (operator
  // 2026-10-01, from renders: found at a glance). The X still KEEPS the entry
  // as a draft (UX-01) — its name and title say so; Discard throws it away
  // (every Discard is danger, design wave D1 N31).
  numClose:   { gate: 'always', variant: 'danger', size: 'lg' },
  numDiscard: { gate: 'always', variant: 'danger', size: 'lg' },
} as const satisfies Record<string, ButtonDef>;

export type ButtonType = keyof typeof BUTTON_TYPES;

// ── Input definitions ──

export interface InputDef {
  gate: ControlGate;
  /** Compact: the field's own dense look (the strip's DRO touch-off). The
   *  HEIGHT follows the area (--control-h, style.css) — never a padding. */
  density?: 'compact';
  mono?: boolean;
  align?: 'left' | 'right' | 'center';
  width?: string;
}

export const INPUT_DEFS = {
  // Motion parameters. The speed, the step and the MDI line are
  // PRESELECTIONS (button gates BG-05): free in every state — the jog that
  // starts, the MDI that is sent, carry their own gates; a running jog keeps
  // the values it started with.
  jogSpeed:        { gate: 'always',   mono: true, align: 'right' },
  jogIncrement:    { gate: 'always',   mono: true, align: 'right' },
  jogPage:         { gate: 'always' },                       // which axes the jog buttons show: moves nothing
  jogWheel:        { gate: 'jog' },
  jogAxis:         { gate: 'jog' },
  mdiText:         { gate: 'always' },
  touchoff:        { gate: 'touchoff', mono: true, align: 'right', density: 'compact' },
  touchoffRotary:  { gate: 'touchoffRotary', mono: true, align: 'right', density: 'compact' },
  // WCS selector radios: selecting a fixture is a plain modal (G54..), the
  // probe tier like the `wcs` button; the reserved rows are disabled per
  // option in SetupStrip, not by a gate.
  wcsSelect:       { gate: 'probe' },
  stripInput:      { gate: 'always',   mono: true, align: 'right' },
  scrubPos:        { gate: 'always' },  // scrub timeline — display-only, see BUTTON_TYPES.scrub
  simToggle:       { gate: 'always' },  // simulation mode toggle — entry rules live in ScrubBar
  simSpeed:        { gate: 'always' },  // sim playback speed — display-only
  coolant:         { gate: 'override' },

  // Mode selection
  // The task mode per target (BG-04): MANUAL wherever task takes it, MDI /
  // AUTO where COORD is reachable — no power term, no jog / motion / homing.
  modeManual:      { gate: 'modeManual' },
  modeCoord:       { gate: 'modeCoord' },
  // Jog-frame selector (switchable-kins machines): switching runs an MDI
  // remap (M428/M430), so it carries the MDI tier, not modeSelect's.
  jogFrame:        { gate: 'ready' },
  // The Plane frame radio: its own backend class — plane defined AND the
  // head still aligned with it (TWP-04, command_policy.plane_frame_check).
  planeFrame:      { gate: 'planeFrame' },

  // Override sliders
  feedOverride:    { gate: 'override' },
  spindleOverride: { gate: 'override' },
  rapidOverride:   { gate: 'override' },

  // Probe parameters: the protected `probe` section, and what the next
  // probe sends — armed (package C, operator decision 2026-10-26: no
  // disarmed draft a later probe would carry).
  probeParam:      { gate: 'armed',    mono: true, align: 'right' },
  scanParam:       { gate: 'armed',    mono: true, align: 'right' },
  planeDraft:      { gate: 'armed',    mono: true, align: 'right' },
  compMethod:      { gate: 'probe' },

  // Toolsetter parameters: the protected `toolsetter` section — armed.
  toolsetterParam: { gate: 'armed',    mono: true, align: 'right' },

  // Program upload — the rename field in the name-conflict dialog (UI-09)
  uploadName:      { gate: 'sourceWrite' },

  // Tool table editing
  toolEdit:        { gate: 'toolTableWrite' },
  toolEditNum:     { gate: 'toolTableWrite', mono: true, align: 'right' },
  toolSearch:      { gate: 'always' },
  // The narrow side pane's navigation selects (design wave D3): the area
  // (Program … Tools) and Probing's procedure — navigation, never gated.
  tabSelect:       { gate: 'always' },

  // 3D Viewer settings
  viewerSetting:   { gate: 'always' },
  viewerSettingNum:{ gate: 'always',   mono: true, align: 'right' },
  cameraSetting:   { gate: 'always' },
  // A device's own profile (settings split): its name and simulation switch,
  // no arm; the same switch for ANOTHER device needs arm.
  deviceSetting:   { gate: 'always' },
  deviceSettingOther: { gate: 'armed' },

  // Display settings (display / viewer / panels / camera): free (Q2)
  displaySetting:  { gate: 'always' },
  displaySettingNum:{ gate: 'always',  mono: true, align: 'right' },
  // A field of a PROTECTED settings section (machine, macros' bar …):
  // armed (package C, Q2 — dimmed with "Not armed" while disarmed)
  protectedSetting:    { gate: 'armed' },
  protectedSettingNum: { gate: 'armed', mono: true, align: 'right' },

  // Macro editing
  macroEdit:       { gate: 'always' },
  macroSearch:     { gate: 'always' },
  macroParam:      { gate: 'ready' },

  // Keyboard/gamepad config: protected sections — armed (package C, Q2)
  inputConfig:     { gate: 'armed' },

  // Program toggles
  optionalStop:    { gate: 'override' },
  blockDelete:     { gate: 'override' },

  // Color pickers (used by MachineColor)
  viewerColor:     { gate: 'always' },
  cameraColor:     { gate: 'always' },

  // UI-only (always enabled)
  search:          { gate: 'always' },
  filter:          { gate: 'always' },
} as const satisfies Record<string, InputDef>;

export type InputType = keyof typeof INPUT_DEFS;
