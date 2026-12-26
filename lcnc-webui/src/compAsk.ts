/**
 * The surface compensation's open question (the frame's `comp_ask`, the
 * gateway's comp_ask.py): a tool is never measured with the compensation in Z,
 * so the measuring routine stops before the change and after the measurement;
 * `end`: the program is over or aborted, and the compensation is still on;
 * `back`: it stopped in between, and the compensation is off since then.
 */
export type CompAskKind = "measure" | "again" | "end" | "back";
export interface CompAsk { id: number; kind: CompAskKind; tool: number | null }
/** Asked of the machine at rest: shown where someone may answer. */
export const atRest = (a: CompAsk) => a.kind === "end" || a.kind === "back";
export type CompChoice = "off" | "on" | "without" | "keep";

const KINDS: readonly unknown[] = ["measure", "again", "end", "back"];

export function parseCompAsk(raw: unknown): CompAsk | null {
  const a = raw as Record<string, unknown> | null | undefined;
  if (!a || typeof a !== "object" || !Number.isInteger(a.id) || !KINDS.includes(a.kind)) return null;
  return { id: a.id as number, kind: a.kind as CompAskKind, tool: Number.isInteger(a.tool) ? a.tool as number : null };
}
