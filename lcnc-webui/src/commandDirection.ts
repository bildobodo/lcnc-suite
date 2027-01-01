// Which way a command goes (status truth, plan v5 S3; Codex R806 MT806-03):
// what the page may still send while the status it SHOWS is not the machine's
// any more (`statusValidNow`). ONE table over the closed `WsCommand` union — a
// new command without its row does not compile — asked in ONE place, `send()`
// (lcncWs.ts), right before the hand-over to the worker.
//
//   stop  always goes out; the gateway judges (its own STOP_COMMANDS)
//   off   Power off: goes out, the gateway checks the arm and the E-Stop
//   jog   a start or a change of a jog: only with the moved axis' position on
//         screen (jogEvidence.ts)
//   act   everything else that asks for a machine state: not sent
//   renew a lease's renewal: only ids jogLease.ts vouches for (alive, their
//         axes' position just asked)
//   free  reading, liveness, arming, the acknowledgement, settings — named by
//         what the command DOES, not by its gate: `cal_apply` writes #3032,
//         `simulate_probe_trip` pulses a HAL pin, `shutdown` ends the session
//         of a machine nobody sees, `read_g30` / `coord_read` synch or switch
//         the mode — all `act` (Codex R807 MT807-04)
//
// commandDirection.test.ts holds it against the gateway's COMMAND_GATES.
import type { WsCommand } from "./lcnc";
import { JOG_NOT_CURRENT, jogEvidence } from "./jogEvidence";
import { STATUS_NOT_CURRENT } from "./statusText";
import { statusValidNow } from "./ws/statusStore";

export type Direction = "stop" | "off" | "jog" | "renew" | "act" | "free";

export const COMMAND_DIRECTION: Record<WsCommand["cmd"], Direction> = {
  estop: "stop", abort: "stop", jog_stop: "stop", jog_stop_multi: "stop", jog_lease_end: "stop",
  cycle_pause: "stop", spindle_stop: "stop",
  machine_off: "off",
  jog_cont: "jog", jog_cont_multi: "jog", jog_incr: "jog", jog_incr_multi: "jog", jog_change: "jog",
  jog_renew: "renew",
  estop_reset: "act", machine_on: "act", set_mode: "act",
  home: "act", home_all: "act", unhome: "act", unhome_all: "act",
  cycle_start: "act", auto_run: "act", auto_step: "act", cycle_resume: "act",
  load_file: "act", unload_file: "act", reparse_preview: "act",
  mdi: "act", go_to_zero: "act", run_macro: "act", twp_capture: "act",
  twp_define_angles: "act", twp_orient: "act",
  twp_orient_plan: "free", // reads a solve; no mode change, synch or motion
  twp_upright: "act", twp_upright_plan: "free", // same read-only head target path
  twp_face_point: "act", twp_points_reset: "act", twp_define_points: "act",
  twp_plane_measure: "act", twp_results_reset: "act", twp_result_commit: "act", twp_restore_plane: "act",
  spindle_forward: "act", spindle_reverse: "act", spindle_increase: "act", spindle_decrease: "act",
  set_feed_override: "act", set_spindle_override: "act", set_rapid_override: "act",
  set_optional_stop: "act", set_block_delete: "act",
  // a toggle: its direction would come from the old state
  flood_on: "act", flood_off: "act", mist_on: "act", mist_off: "act",
  save_tool: "act", add_tool: "act", renumber_tool: "act", delete_tool: "act", tool_table_load: "act",
  tool_change: "act", confirm_tool_change: "act",
  set_params: "act", probe_run: "act", surface_scan_run: "act", tool_measure: "act", tool_unload_measure: "act",
  read_g30: "act", coord_read: "act", capture_g30: "act", set_g30: "act",
  cal_apply: "act", cal_discard: "act", cal_reset: "act",
  set_compensation: "act", set_compensation_method: "act", comp_answer: "act",
  clear_wcs: "act", touchoff: "act", set_kins_mode: "act", set_wcs: "act",
  shutdown: "act", simulate_probe_trip: "act",
  arm: "free", safety_trip_ack: "free",
  get_tool_table: "free", tool_table_preview: "free", list_probe_macros: "free", get_probe_results: "free",
  get_comp_grid: "free", get_wcs_table: "free", get_settings: "free", save_settings: "free",
  device_rename: "free", device_reset: "free", device_delete: "free", device_save: "free",
  heartbeat: "free", timing_log: "free", client_diag: "free", halshow_live: "free", tab_visibility: "free",
};

/** The commands `sendStop()` takes: it asks nothing, so nothing else may. */
export type StopCommand = Extract<WsCommand, { cmd: "estop" | "abort" | "jog_stop" | "jog_stop_multi" | "jog_lease_end" | "cycle_pause" | "spindle_stop" }>;

/** The axes a jog command starts or changes. */
export function jogAxes(c: WsCommand): number[] {
  switch (c.cmd) {
    case "jog_cont": case "jog_incr": return [c.axis];
    case "jog_cont_multi": case "jog_incr_multi": case "jog_change": return c.axes.map(a => a.axis);
    default: return [];
  }
}

let _mayRenew: (id: number) => boolean = () => false;
/** jogLease.ts vouches for the leases it renews; nobody else's id goes out. */
export function setRenewCheck(fn: (id: number) => boolean): void { _mayRenew = fn; }

/** Why this command may not go out now; null: it may. */
export function sendRefusal(c: WsCommand): string | null {
  if (c.cmd === "jog_renew") return c.ids.length > 0 && c.ids.every(_mayRenew) ? null : JOG_NOT_CURRENT;
  switch (COMMAND_DIRECTION[c.cmd]) {
    case "jog": return jogEvidence(jogAxes(c));
    case "act": return statusValidNow() ? null : STATUS_NOT_CURRENT;
    default: return null;
  }
}
