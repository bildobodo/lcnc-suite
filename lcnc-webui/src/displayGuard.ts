// The page watches its own display (24.12.2026, contained.ts): a display that
// stopped updating looks exactly like a machine that does not change.
//
// - every error Vue hands on goes to the console AND the trace (crash.log:
//   `browser.error.vue`) — before, nothing of it reached either log;
// - App, the Safety and the Setup section and the viewer each end their
//   template with a mark that carries `displayBeat` (`data-display-beat`):
//   an update that does not reach its end leaves the mark behind, a part that
//   fell away takes it along. Twice in a row: the alarm below — plain DOM,
//   nothing of it hangs on the page's own update. A part without a mark that
//   stops alone is in the trace only.
import { nextTick, ref, type App } from "vue";
import { emitTelemetry } from "./ws/telemetry";

export const displayBeat = ref(0);
const BEAT_MS = 1000;
/** Updates in a row the mark may miss before the page says so. */
const MISSED = 2;

/** One line per error text and ERROR_EVERY_MS, with the count meanwhile: a
 *  display that fails fails with every status. */
const ERROR_EVERY_MS = 10_000;
const seen = new Map<string, { at: number; n: number }>();
/** What is said of an error now: how often it came since it was last said; 0 = nothing. */
export function errorDue(text: string, now: number, m: Map<string, { at: number; n: number }> = seen): number {
  const e = m.get(text);
  if (e && now - e.at < ERROR_EVERY_MS) { e.n++; return 0; }
  if (!e && m.size >= 50) m.delete(m.keys().next().value as string);
  m.set(text, { at: now, n: 0 });
  return (e?.n ?? 0) + 1;
}

export function reportVueErrors(app: App): void {
  app.config.errorHandler = (err, instance, info) => {
    console.error(err);
    const e = err as { message?: unknown; stack?: unknown } | null, msg = String(e?.message ?? err).slice(0, 300);
    const n = errorDue(msg, performance.now());
    if (!n) return;
    const type = instance?.$options as { __name?: string; name?: string } | undefined;
    emitTelemetry("error.vue", { msg, stack: String(e?.stack ?? "").slice(0, 1500), where: type?.__name ?? type?.name ?? null, info, n });
  };
}

/** The parts that are always there. The viewer loads later: from its first
 *  mark on it belongs to them (Codex R801 MT-I285). */
const PARTS = ["app", "safety", "setup"];
/** The part of the page whose update did not reach its end (its mark is
 *  behind the beat) or that is gone; null: the display is live. */
export function displayBehind(marks: ArrayLike<{ dataset: { displayBeat?: string; displayPart?: string } }>, beat: number, seen: Set<string>): string | null {
  const live = new Set<string>();
  for (let i = 0; i < marks.length; i++) {
    const { displayBeat: at, displayPart: part = "" } = marks[i]!.dataset;
    if (at !== String(beat)) return part;
    live.add(part);
    seen.add(part);
  }
  return [...PARTS, ...seen].find(p => !live.has(p)) ?? null;
}

export const DISPLAY_STOPPED = "Display stopped — do not trust its values. Stop with the machine's E-Stop, then reload.";

function showStopped(): void {
  if (document.getElementById("display-stopped")) return;
  const bar = document.createElement("div");
  bar.id = "display-stopped";
  bar.setAttribute("role", "alert");
  const text = document.createElement("span"), reload = document.createElement("button");
  text.textContent = DISPLAY_STOPPED;
  reload.type = "button";
  reload.textContent = "Reload";
  reload.addEventListener("click", () => location.reload());
  bar.append(text, reload);
  document.body.append(bar);
}

let timer: ReturnType<typeof setInterval> | null = null;
export function startDisplayGuard(): void {
  if (timer !== null) return;
  let missed = 0, said = false;
  const seen = new Set<string>();
  timer = setInterval(() => {
    if (document.hidden) { missed = 0; return; }
    displayBeat.value++;
    void nextTick().catch(() => {}).then(() => {
      const part = displayBehind(document.querySelectorAll<HTMLElement>("[data-display-beat]"), displayBeat.value, seen);
      missed = part !== null ? missed + 1 : 0;
      if (missed < MISSED) { if (!missed && said) { said = false; document.getElementById("display-stopped")?.remove(); } return; }
      showStopped();
      if (!said) emitTelemetry("error.display_stopped", { part, beat: displayBeat.value });
      said = true;
    });
  }, BEAT_MS);
}
export function stopDisplayGuard(): void {
  if (timer !== null) { clearInterval(timer); timer = null; }
}
if (import.meta.hot) import.meta.hot.dispose(() => stopDisplayGuard());
