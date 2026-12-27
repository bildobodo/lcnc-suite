import { computed, inject, type ComputedRef, type InjectionKey } from "vue";
import { confirmedSection, loadMachineDefaults, serverSettingsReady, settingsVersion } from "./defaults";
import { useFire, usePermissionReasons, usePermissions } from "./permissions";
import { toolsetterSetup, TOOLSETTER_PENDING_REASON, type ToolsetterSetup } from "./toolsetterSetup";

export {
  TOOLSETTER_REQUIRED, TOOLSETTER_UNSET_REASON, TOOLSETTER_INVALID_REASON, TOOLSETTER_PENDING_REASON,
  toolsetterSetup, toolsetterVarMap, type ToolsetterSetup,
} from "./toolsetterSetup";

/** The verdict on the server-confirmed section; reactive (settingsVersion). */
export function confirmedToolsetter(): ToolsetterSetup {
  if (!serverSettingsReady.value) {
    return { ok: false, reason: TOOLSETTER_PENDING_REASON, missing: [], invalid: [] };
  }
  return toolsetterSetup(confirmedSection("toolsetter"));
}

/** App's gated M600 job (the toolsetter set up; the gateway applies the
 *  values IT holds, then `T<tool> M600` — settings split package 3) for the
 *  components that start one — the tool table's load. `tool` 0 = unload. */
export type ToolsetterJob = (label: string, tool: number) => Promise<boolean>;
export const TOOLSETTER_JOB_KEY = Symbol("toolsetterJob") as InjectionKey<ToolsetterJob>;
export function useToolsetterJob(): ToolsetterJob {
  const fn = inject(TOOLSETTER_JOB_KEY);
  if (!fn) throw new Error("useToolsetterJob() called without provider — App.vue provides TOOLSETTER_JOB_KEY");
  return fn;
}

// The route a load takes NOW (M600 at the setter or the plain change).
const loadRoute = computed(() => { void settingsVersion.value; return loadMachineDefaults().toolChangeMode; });
/** What a "Load T<n>" hold is FOR: another number, or another route set while
 *  it is held, ends it (M7, Codex R829 MT-I326). */
export const loadHoldKey = (tool: number): string => `load:T${tool}:${loadRoute.value}`;

/** Why a load is closed beyond its button's own class: over M600 it measures
 *  the tool (toolMeasure), the plain change measures nothing. */
export function useLoadRefusal(): ComputedRef<string | undefined> {
  const can = usePermissions(), reasons = usePermissionReasons();
  return computed(() => loadRoute.value === "m600" && !can.value.toolMeasure
    ? reasons.value.toolMeasure ?? "Tool measurement not available" : undefined);
}

/** Loading a tool from a panel, by the route the machine is set to: ONE rule
 *  for the tool table and the guided surface map. Both start motion through
 *  the gated path (issue #31) and retract with G53 — identity kinematics only
 *  (machineFrame), over M600 with every rotary at 0 too (toolMeasure). */
export function useLoadTool(): (tool: number) => void {
  const fire = useFire(), job = useToolsetterJob();
  return tool => {
    // The M600 job of every other caller (Codex R15 B1, package 3): a set-up
    // toolsetter, the gateway's values taken over, then `T<n> M600`.
    if (loadMachineDefaults().toolChangeMode === "m600") void job(`Load T${tool}`, tool);
    else fire({ cmd: "tool_change", tool_number: tool }, "machineFrame");
  };
}
