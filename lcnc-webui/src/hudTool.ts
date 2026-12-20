// The loaded tool's table row for the HUD's tool details (plan speeds S3: the
// Tool block left the strip, its rows went behind the HUD tool line's
// chevron). Called by the always-mounted HUD card, never by the details: a
// tool change re-reads the table while the details are folded (the Tool
// strip did that, ToolStrip.vue until 2026-12-20). The page's ONE read
// (toolTable.ts): a failed read is shown with its reason, never rendered as
// NO_VALUE placeholders; a lost connection keeps what was read (the banner
// says it), the reconnect reads again.
import { computed, ref, watch } from "vue";
import { connected } from "./lcncWs";
import { currentTools, readToolTable, useToolTable } from "./toolTable";

export interface HudToolRow {
  T: number;
  P: number;
  D: number;
  Z: number;
  type: string;
  description: string;
}

export function useHudTool(toolNumber: () => number | null | undefined) {
  useToolTable();
  const rows = ref<HudToolRow[]>([]);
  const tableError = ref<string | null>(null);
  watch(() => currentTools.value.applied, () => {
    const v = currentTools.value.view;
    if (!v) return;
    if (v.kind !== "failed") { rows.value = v.rows as unknown as HudToolRow[]; tableError.value = null; }
    else if (connected.value) tableError.value = v.error ?? "Tool table unavailable";
  }, { immediate: true });
  const retry = () => { void readToolTable(); };
  watch(toolNumber, retry);
  const row = computed(() => {
    const n = toolNumber();
    return n == null ? null : rows.value.find(t => t.T === n) ?? null;
  });
  return { row, tableError, retry };
}
