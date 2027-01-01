// ─── LinuxCNC interpreter states (interp_state field) ────────────
export const INTERP_IDLE = 1;
export const INTERP_READING = 2;
export const INTERP_PAUSED = 3;
export const INTERP_WAITING = 4;

// ─── Trajectory/motion modes (motion_mode field) ─────────────────
export const TRAJ_MODE_FREE = 1;
export const TRAJ_MODE_COORD = 2;
export const TRAJ_MODE_TELEOP = 3;

// ─── Task modes (task_mode field) ────────────────────────────────
export const TASK_MODE_MANUAL = 1;
export const TASK_MODE_AUTO = 2;
export const TASK_MODE_MDI = 3;

// ─── Spindle direction ───────────────────────────────────────────
export const SPINDLE_FORWARD = 1;
export const SPINDLE_REVERSE = -1;
export const SPINDLE_STOPPED = 0;

// ─── Error message kinds (NML) ───────────────────────────────────
export const NML_ERROR = 1;
export const OPERATOR_ERROR = 2;
export const NML_TEXT = 3;
export const OPERATOR_TEXT = 4;
export const NML_DISPLAY = 5;
export const OPERATOR_DISPLAY = 6;

// ─── Typed WebSocket command union ───────────────────────────────
/** The tool editor's fields (ToolTablePanel `buildToolMsg`): ONE closed shape
 *  for save, add and renumber — an open `[key: string]: any` let a field
 *  drift from the gateway's schema unseen (renumber_tool's `new_number`). */
export interface ToolFields {
  tool_number: number; pocket: number; diameter: number; z_offset: number;
  remark: string; description: string; type: string;
  flutes: number | null; oal: number | null; flute_length: number | null; corner_radius: number | null;
  body_length: number | null; shaft_diameter: number | null; taper_angle: number | null;
  point_angle: number | null; tip_diameter: number | null;
  material: string | null; holder: string | null;
}

/** The merged row's fields a tool edit sends back whole — the row state a
 *  save or a renumber is checked against at the gateway's write (P4-2,
 *  machine day F15, Codex MT433-01): command_policy.TOOL_EDIT_FIELDS. */
export const TOOL_EDIT_FIELDS = ["P", "D", "Z", "remark", "description", "type", "flutes", "oal", "flute_length",
  "corner_radius", "body_length", "shaft_diameter", "taper_angle", "point_angle", "tip_diameter", "material",
  "holder"] as const;
export type ToolEditField = typeof TOOL_EDIT_FIELDS[number];
/** The table a row belongs to, as get_tool_table names it: its canonical
 *  path and the LinuxCNC instance the gateway is bound to. */
export interface ToolTableIdentity { path: string; instance: string }
/** One confirmed plane, echoed whole when replacing or orienting it. */
export interface PlaneExpectation {
  origin: [number, number, number];
  rotation: [[number, number, number], [number, number, number], [number, number, number]];
  datum: [number, number, number];
  defined: boolean;
  active: boolean;
}
/** What a table read — and a load comparison — is of, whole (TF-2): that
 *  table, its configuration and the gateway's connection to LinuxCNC. */
export interface ToolReadOwner extends ToolTableIdentity { ini: string; link: string }
/** What a load of the table file was compared on (command_policy.ToolLoadBase):
 *  its owner, the file's bytes and LinuxCNC's table, both by their sha256. */
export interface ToolLoadBase { path: string; instance: string; ini: string; link: string; rev: string; memory: string }
/** The row a tool edit dialog was opened on (command_policy.ToolRowExpect). */
export interface ToolRowExpect {
  table: ToolTableIdentity; tool: number; fields: Record<ToolEditField, number | string | null>;
}

/** A parameter write's purpose: each its own variables and switch (the
 *  gateway's `features.PURPOSE_VARS`). */
export type ParamPurpose = "probe" | "surface" | "toolsetter";

/** Where a command came from, when it says so (settings split package 3):
 *  the gamepad's commands carry `via: "gamepad"` — with the gamepad switched
 *  off the gateway refuses them, its stops excepted. Only the commands the
 *  gamepad sends declare it (the gateway's `features.GAMEPAD_COMMANDS`). */
export interface Via { via?: "gamepad" }
/** The number of the status on the screen (`trip_basis.gen`): a jog under a
 *  lease names the picture it goes by (jogLease.ts; gateway jog_lease.py). */
export type Shown = { shown: number };
/** The start question's fields (start message, Codex R502–R504): the page's
 *  attempt, the load it shows, its claim of its OWN check and — only from
 *  the dialog or the run-from-line hold — the consent naming the gateway's
 *  ask and an offered kind. Bounded by command_policy._START_ASK_FIELDS. */
export interface StartAskFields {
  attempt?: number;
  program_id?: string;
  check?: { calc: "running" | "ended" | "not_checked" | "none"; result?: "full-clear" | "full-findings" | "restricted"; version?: number };
  consent?: { ask_id: number; kind: "continue" | "limited" | "unchecked" };
}

export type WsCommand =
  // Machine control
  | { cmd: "arm"; armed: boolean }
  | ({ cmd: "estop" } & Via)
  | { cmd: "estop_reset" }
  | { cmd: "machine_on" }
  | { cmd: "machine_off" }
  | { cmd: "set_mode"; mode: number; reselect?: boolean }
  // Homing
  | ({ cmd: "home_all" } & Via)
  | { cmd: "home"; axis: number }
  | { cmd: "unhome"; axis: number }
  | { cmd: "unhome_all" }
  // Program execution
  | ({ cmd: "cycle_start" } & Via & StartAskFields)
  | ({ cmd: "auto_run"; line: number; file: string; version: number; source: string; program_id: string; spindle_dir?: string; spindle_speed?: number; pre_tool?: number; probe_vars?: Record<string, number>; safe_z?: boolean; entry_x?: number; entry_y?: number; entry_wcs?: string; entry_units?: string } & Omit<StartAskFields, "program_id">)
  | ({ cmd: "auto_step" } & StartAskFields)
  | ({ cmd: "cycle_pause" } & Via)
  | ({ cmd: "cycle_resume" } & Via)
  | ({ cmd: "abort" } & Via)
  | { cmd: "load_file"; path: string }
  | { cmd: "unload_file" }
  // Re-parse the loaded program against the CURRENT work offsets (the preview
  // is parsed once, so a touch-off afterwards leaves it stale).
  | { cmd: "reparse_preview" }
  // MDI — free NC code, the switches' named exception (OP2). `vars`: the
  // generic parameter path (the native stage's routines); the WebUI's own
  // routines are the jobs below.
  | { cmd: "mdi"; text: string; vars?: Record<string, number> }
  | { cmd: "go_to_zero" }
  | { cmd: "run_macro"; name: string; revision: string; args: number[] }
  | { cmd: "twp_capture" }
  | { cmd: "twp_define_angles"; origin: [number, number, number]; angles: [number, number, number];
      convention: "rotated"; replace?: boolean; expected_plane?: PlaneExpectation }
  | { cmd: "twp_orient_plan"; expected_plane: PlaneExpectation }
  | { cmd: "twp_orient"; expected_plane: PlaneExpectation; expected_target?: { b: number; c: number } }
  | { cmd: "twp_upright_plan"; expected_plane: PlaneExpectation }
  | { cmd: "twp_upright"; expected_plane: PlaneExpectation; expected_target?: { b: number; c: number } }
  | { cmd: "twp_face_point"; collection_id?: string; expected_revision?: number; slot: 1 | 2 | 3 | 4;
      replace?: boolean; search_mm: number; lift_mm: number; fast_mm_min: number;
      slow_mm_min: number; return_mm_min: number }
  | { cmd: "twp_points_reset"; collection_id: string; expected_revision: number }
  | { cmd: "twp_define_points"; collection_id: string; expected_revision: number;
      replace?: boolean; expected_plane?: PlaneExpectation }
  | { cmd: "twp_plane_measure"; expected_plane: PlaneExpectation; kind: "z" | "corner_contact" | "hole";
      result_id?: string; expected_revision?: number; replace?: boolean;
      search_mm: number; lift_mm: number; fast_mm_min: number; slow_mm_min: number; return_mm_min: number;
      corner?: "front_left" | "front_right" | "back_left" | "back_right"; edge?: "x" | "y"; slot?: 1 | 2;
      hole?: 1 | 2; drawing_xy?: [number, number]; diameter_min_mm?: number; diameter_max_mm?: number; exit_z_mm?: number }
  | { cmd: "twp_results_reset"; result_id: string; expected_revision: number }
  | { cmd: "twp_result_commit"; result_id: string; expected_revision: number; source: "z" | "corner" | "holes";
      choices: { x: "measured" | "KEEP"; y: "measured" | "KEEP"; z: "measured" | "KEEP"; yaw: "measured" | "KEEP" };
      expected_plane: PlaneExpectation }
  | { cmd: "twp_restore_plane"; restore_id: string; expected_state: "none" | "defined" | "active"; expected_plane?: PlaneExpectation }
  // Jogging (single axis)
  // `lease` (P1b): the input gesture's jog lease (jogLease.ts) — REQUIRED
  // here: every continuous jog the WebUI sends carries one (the gateway takes
  // a lease-less jog from a script); the gateway stops it when the page's
  // main thread stops renewing it
  | ({ cmd: "jog_cont"; axis: number; vel: number; lease: number } & Shown & Via)
  | ({ cmd: "jog_incr"; axis: number; vel: number; distance: number } & Via)
  | ({ cmd: "jog_stop"; axis: number } & Via)
  // Jogging (multi axis)
  | ({ cmd: "jog_cont_multi"; axes: { axis: number; vel: number }[]; lease: number } & Shown)
  | { cmd: "jog_incr_multi"; axes: { axis: number; vel: number; distance: number }[] }
  | ({ cmd: "jog_stop_multi"; axes: number[] } & Via)
  // The jog lease (P1b): a change inside one gesture — the stops of axes the
  // lease owns, then new jogs under it — and the gesture's end; both STOPS.
  // The renewal is a reader frame from the main thread only (jogLease.ts).
  | ({ cmd: "jog_change"; lease: number; stop: number[]; axes: { axis: number; vel: number }[] } & Shown & Via)
  | ({ cmd: "jog_lease_end"; lease: number } & Via)
  | ({ cmd: "jog_renew"; ids: number[] } & Shown)
  // Spindle
  | { cmd: "spindle_forward"; speed: number }
  | { cmd: "spindle_reverse"; speed: number }
  | ({ cmd: "spindle_stop" } & Via)
  | { cmd: "spindle_increase" }
  | { cmd: "spindle_decrease" }
  // Overrides
  | { cmd: "set_feed_override"; scale: number }
  | { cmd: "set_spindle_override"; scale: number }
  | { cmd: "set_rapid_override"; scale: number }
  // Program switches
  | { cmd: "set_optional_stop"; value: boolean }
  | { cmd: "set_block_delete"; value: boolean }
  // Tool table
  | { cmd: "get_tool_table"; have_library?: string }
  | ({ cmd: "save_tool"; expected: ToolRowExpect } & ToolFields)
  | ({ cmd: "add_tool" } & ToolFields)
  | ({ cmd: "renumber_tool"; old_tool_number: number; expected: ToolRowExpect } & ToolFields)
  | { cmd: "delete_tool"; tool_number: number }
  // LinuxCNC asked to load the table FILE (TF-2): the comparison (a read, free)
  // and the one request, bound to it; `removed` = the acknowledged tools
  | { cmd: "tool_table_preview" }
  | { cmd: "tool_table_load"; base: ToolLoadBase; removed: number[] }
  | { cmd: "tool_change"; tool_number: number }
  // Coolant
  | ({ cmd: "flood_on" } & Via)
  | ({ cmd: "flood_off" } & Via)
  | ({ cmd: "mist_on" } & Via)
  | ({ cmd: "mist_off" } & Via)
  // Probing
  | { cmd: "list_probe_macros" }
  | { cmd: "simulate_probe_trip" }
  // The routines the WebUI starts, each ONE job the gateway validates and
  // builds (settings split package 3, R336): the values of its purpose only,
  // under its switch. A form's values on their own: set_params, every purpose
  // the form holds in ONE command (Codex R344 SS-I10 — an abort reaches all).
  | { cmd: "set_params"; sets: Partial<Record<ParamPurpose, Record<string, number>>> }
  | { cmd: "probe_run"; routine: string; vars: Record<string, number> }
  | { cmd: "surface_scan_run"; vars: Record<string, number> }
  // M600 with the SERVER's confirmed toolsetter section (never the page's)
  | { cmd: "tool_measure"; tool: number }
  | { cmd: "tool_unload_measure" }
  // G30's stored position (operator P4): a confirmed read, the current
  // machine position with it, a confirmed write on its basis.
  | { cmd: "read_g30" }
  // F-G5X step 1: Offsets → Read from LinuxCNC (the deliberate coordinate read)
  | { cmd: "coord_read" }
  // P5: Apply / Discard the calibration candidate the gateway offers, by its run
  | { cmd: "cal_apply"; run: number; value: number }
  | { cmd: "cal_discard"; run: number }
  // … and the active offset back to 0 (the gateway's own write of #3032)
  | { cmd: "cal_reset" }
  | { cmd: "capture_g30" }
  | { cmd: "set_g30"; values: Record<string, number>; based_on: Record<string, number> }
  | { cmd: "get_probe_results" }
  | { cmd: "get_comp_grid" }
  // Surface compensation
  // ON names the map its dialog showed and whether it asked for the part of
  // an earlier homing — both, or the gateway refuses; OFF needs neither
  | { cmd: "set_compensation"; enable: boolean; map?: number; earlier?: boolean }
  | { cmd: "set_compensation_method"; method: number }
  // The answer to its open question (compAsk.ts)
  | { cmd: "comp_answer"; ask: number; choice: "off" | "on" | "without" | "keep" }
  // Tool change
  | { cmd: "confirm_tool_change"; request?: number }
  // Offsets
  | { cmd: "get_wcs_table" }
  | { cmd: "clear_wcs"; target: string }
  // Operator touch-off (DRO inputs / Zero buttons): the gateway routes it —
  // G10 L20 into the active fixture, or the Plane-mode remap that writes G54
  // through the plane — and stamps provenance. Letters upper-case.
  // `expect` (U-03): the kinematics mode × fixture the operator saw while
  // entering; the gateway refuses when the live target differs.
  | { cmd: "touchoff"; axes: Record<string, number>; expect?: { kins_type: number | null; g5x_index: number | null } }
  // Kinematics-frame selector: 0 identity (M428) / 1 TCP (M429) / 2 Plane
  // (M430). Typed so the Plane frame is admitted server-side (TWP-04).
  | { cmd: "set_kins_mode"; mode: 0 | 1 | 2 }
  | { cmd: "set_wcs"; target: string; x?: number; y?: number; z?: number; a?: number; b?: number; c?: number; u?: number; v?: number; w?: number; r?: number }
  // Heartbeat
  | { cmd: "heartbeat" }
  // Shutdown
  | { cmd: "shutdown" }
  // Settings
  /** What the server holds — asked when a save got no answer (confirmedSaves.ts). */
  | { cmd: "get_settings" }
  | { cmd: "save_settings"; section: string; data: any; base_rev: number; device?: string }
  // Device profiles (settings split): this device's own needs no arm, another one armed
  | { cmd: "device_rename"; name: string; device?: string }
  | { cmd: "device_reset"; device?: string }
  | { cmd: "device_delete"; device: string }
  // M8: "Save device" — this browser's UNSAVED device gets its profile (no
  // arm); the name is the ONE field the gateway reads — nothing else sent
  // along takes effect
  | { cmd: "device_save"; name: string }
  // Timing
  | { cmd: "timing_log"; enable: boolean }
  // Client-side diagnostics (heap, Three.js renderer info, etc.) — logged
  // server-side to trace.ndjson so a renderer crash ("Aw Snap") still
  // leaves a usable timeline.
  | { cmd: "client_diag"; data: Record<string, any> }
  // Halshow (Settings → Halshow tab) live updates
  | { cmd: "halshow_live"; on: boolean }
  // Tab visibility — gateway pauses status fan-out to hidden tabs to keep
  // the asyncio loop responsive under multi-tab storm conditions.
  | { cmd: "tab_visibility"; hidden: boolean; epoch: number }
  // Safety trip acknowledgment (clears sticky trip, re-allows arming)
  | { cmd: "safety_trip_ack"; id: string };

// Commands safe to queue while the socket is closed and replay after reconnect
// (issue #18). Read-only / telemetry only — everything else (motion, mode,
// spindle, overrides, tool/file/settings mutations) is DROPPED on a closed
// socket so a stale operator action can't replay into a fresh connection.
const QUEUE_SAFE_CMDS = new Set<string>([
  "heartbeat",
  "client_diag",
  "timing_log",
  "tab_visibility",
  "halshow_live",
  "safety_trip_ack",
]);

export function isQueueSafe(cmd: string): boolean {
  return cmd.startsWith("get_") || QUEUE_SAFE_CMDS.has(cmd);
}

/**
 * Commands that must NEVER be swallowed by the client-local busy latch.
 *
 * `fire()` opens with `if (busy.value) return` — a silent drop — and abort is
 * routed through it from the keyboard and the gamepad. An abort pressed within
 * the cooldown of any other gated action was therefore discarded, with no
 * feedback: a stop control failing because of a UI debounce.
 *
 * These are exactly the commands the GATEWAY maps to gate "always" or "abort"
 * (command_policy.COMMAND_GATES) — stopping must not depend on client-side
 * pacing. Their permission gate still applies; only the debounce is bypassed.
 */
const NEVER_DEBOUNCED = new Set<string>([
  "abort", "estop", "estop_reset", "jog_stop", "jog_stop_multi",
  // the jog lease's stops (P1b): a change's stop half, a gesture's end
  "jog_change", "jog_lease_end",
  // the stops of button gates BG-08 / BG-18: a pause or a spindle stop is
  // never dropped because another command is still settling
  "cycle_pause", "spindle_stop",
  // Power off only ever takes the drives away (status truth S3, R807)
  "machine_off",
]);

export function isNeverDebounced(cmd: string): boolean {
  return NEVER_DEBOUNCED.has(cmd);
}

/**
 * Client-local TRANSPORT policy per command: how long `fire()` holds the busy
 * latch after sending it.
 *
 * Deliberately carries NO permission gates. A gate table here would be a
 * re-derivation of the backend's COMMAND_GATES on the client, which
 * permissions.ts forbids and which would drift; the gate check stays in
 * `fire()`, reading the permissions the backend broadcasts.
 *
 * Default is DEFAULT_COOLDOWN_MS: enough to debounce a double-click on a
 * motion command. Flag toggles and stop commands opt out — a 200 ms latch made
 * a checkbox feel laggy and dropped the second click of a deliberate pair.
 */
export const DEFAULT_COOLDOWN_MS = 200;

const COMMAND_COOLDOWN_MS: Record<string, number> = {
  // Stop/abort: never debounced at all (see NEVER_DEBOUNCED).
  abort: 0, estop: 0, estop_reset: 0, jog_stop: 0, jog_stop_multi: 0,
  jog_change: 0, jog_lease_end: 0,
  cycle_pause: 0, spindle_stop: 0,
  // Modal flags — instant toggles, no motion started.
  set_optional_stop: 0,
  set_block_delete: 0,
  // Continuous inputs: the slider already rate-limits; the backend clamps.
  set_feed_override: 0,
  set_spindle_override: 0,
  set_rapid_override: 0,
  set_max_velocity: 0,
  // The spindle's + / − while it turns (F4, Codex R623): each tap is exactly
  // one INCREMENT step of the controller, which clamps the speed itself; two
  // taps are two steps — the 200 ms latch dropped every second tap of a quick
  // rhythm. A tap has no rate of its own like a slider: a held key's repeat is
  // filtered at the two buttons (SpindleStrip). Not NEVER_DEBOUNCED: another
  // command's latch (a Fwd / Rev just sent) still holds them.
  spindle_increase: 0,
  spindle_decrease: 0,
};

export function cooldownFor(cmd: string): number {
  const v = COMMAND_COOLDOWN_MS[cmd];
  return v === undefined ? DEFAULT_COOLDOWN_MS : v;
}

/** What the gamepad sends (useGamepad.ts): the members that declare `via`. */
export type GamepadCommand = Extract<WsCommand, { cmd: "jog_cont" | "jog_incr" | "jog_stop" | "jog_stop_multi"
  | "jog_change" | "jog_lease_end"
  | "cycle_start" | "cycle_resume" | "cycle_pause" | "abort" | "estop" | "spindle_stop"
  | "flood_on" | "flood_off" | "mist_on" | "mist_off" | "home_all" }>;

/** A gamepad command as it goes out: marked as the gamepad's. */
export function viaGamepad(cmd: GamepadCommand): GamepadCommand {
  return { ...cmd, via: "gamepad" };
}
