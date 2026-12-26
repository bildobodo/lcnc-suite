// The page watches its own display (24.12.2026, contained.ts): a display that
// stopped updating looks exactly like a machine that does not change.
//
// - every error Vue hands on goes to the console AND the trace (crash.log:
//   `browser.error.vue`) — before, nothing of it reached either log;
// - every part of the page (DisplayPart.vue) ends with a mark that carries
//   `displayBeat` (`data-display-beat`), App, the Safety and the Setup section
//   and the viewer each with one of their own: an update that does not reach
//   its end leaves the mark behind, a part that fell away takes it along;
// - a component INSIDE a part that fails in an update of its own leaves the
//   part's mark alive: the error itself names the part then, until that
//   component updated again.
// Twice in a row: a part whose values the machine is operated by
// (`ALARM_PARTS`) raises the alarm below — plain DOM, nothing of it hangs on
// the page's own update; any other is named in the banner (`stoppedParts`).
import { nextTick, onUnmounted, onUpdated, ref, type App, type ComponentInternalInstance } from "vue";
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

/** A component whose file never arrived (`defineAsyncComponent`): final until it is mounted anew. */
const LOAD_FAILED = /(?:runtime-13|async component loader)$/;
export const loadFailed = (info: string): boolean => LOAD_FAILED.test(info);
/** Vue's word (or, in a build, its number) for an error that leaves the display
 *  as it was or empties it: setup, render, the scheduler's flush, an update, a
 *  failed load. A handler or a watcher's callback that threw does not. */
const ENDS_UPDATE = /(?:runtime-(?:0|1|14|15)|setup function|render function|scheduler flush|component update)$/;
export const endsUpdate = (info: string): boolean => ENDS_UPDATE.test(info) || loadFailed(info);

/** The part a component stands in: its nearest DisplayPart, else App. */
export function partOf(i: ComponentInternalInstance | null | undefined): string {
  for (let at = i ?? null; at; at = at.parent) {
    if ((at.type as { __name?: string }).__name === "DisplayPart") return String(at.props.name);
  }
  return "app";
}

/** The components whose last update failed, each with its part. */
const failing = new Map<ComponentInternalInstance, string>();
const watched = new WeakMap<ComponentInternalInstance, { fresh: boolean; final: boolean }>();
/** The parts with a component whose last update failed. */
export const failedParts = (): string[] => [...failing.values()];
export function noteFailed(i: ComponentInternalInstance, final = false): void {
  if (i.isUnmounted) return;   // a load that fails after its place was closed: nothing stands there
  failing.set(i, partOf(i));
  const w = watched.get(i);
  if (w) { w.fresh = true; w.final ||= final; return; }
  const own = { fresh: true, final };
  watched.set(i, own);
  // a render that threw ends in "updated" as well (an empty part): the first
  // one after a failure proves nothing, the second does. The empty place of a
  // failed load updates with every value handed in: that proves nothing ever
  onUpdated(() => { if (own.fresh) own.fresh = false; else if (!own.final) failing.delete(i); }, i);
  onUnmounted(() => { failing.delete(i); }, i);
}

export function reportVueErrors(app: App): void {
  app.config.errorHandler = (err, instance, info) => {
    if (instance && endsUpdate(info)) noteFailed(instance.$, loadFailed(info));
    console.error(err);
    const e = err as { message?: unknown; stack?: unknown } | null, msg = String(e?.message ?? err).slice(0, 300);
    const n = errorDue(msg, performance.now());
    if (!n) return;
    const type = instance?.$options as { __name?: string; name?: string } | undefined;
    emitTelemetry("error.vue", { msg, stack: String(e?.stack ?? "").slice(0, 1500), where: type?.__name ?? type?.name ?? null, info, n });
  };
}

/** What the machine is operated by — its live values and states, its stop
 *  keys, a question it waits for: a stop of one of these is the alarm. The
 *  side panel's frame too: failing, it takes "Program" with its Pause and
 *  Abort along, and a part taken away says nothing (Codex R823 MT-I308). The
 *  lower-case ones are the marks inside App, SafetyStrip, SetupStrip and ThreeViewer. */
const ALARM_PARTS: ReadonlySet<string> = new Set(["app", "safety", "setup", "viewer",
  "Banner", "Safety", "Machine info", "Jog", "Setup", "Speeds", "Spindle", "3D view", "Position card",
  "Side panel", "Program", "Start dialog", "Tool change dialog", "Compensation question"]);
export const raisesAlarm = (part: string): boolean => ALARM_PARTS.has(part);

/** The parts that are always there; any other (the viewer loads later) from
 *  its first mark on (Codex R801 MT-I285). */
const PARTS = ["app", "safety", "setup"];
/** The parts whose update did not reach its end (the mark is behind the beat)
 *  or that are gone; empty: the display is live. */
export function displayBehind(marks: ArrayLike<{ dataset: { displayBeat?: string; displayPart?: string } }>, beat: number, seen: Set<string>): string[] {
  const live = new Set<string>(), behind = new Set<string>();
  for (let i = 0; i < marks.length; i++) {
    const { displayBeat: at, displayPart: part = "" } = marks[i]!.dataset;
    (at === String(beat) ? live : behind).add(part);
    seen.add(part);
  }
  for (const p of [...PARTS, ...seen]) if (!live.has(p)) behind.add(p);
  return [...behind];
}
/** The other parts that stopped, for the banner's one line. */
export const stoppedParts = ref<readonly string[]>([]);
/** "Tools", "Tools, Sim", "5 parts" — one line, however many. */
export const partsLabel = (parts: readonly string[]): string => parts.length > 2 ? `${parts.length} parts` : parts.join(", ");

/** The parts seen so far. One that its parent takes away (a tab whose function
 *  was switched off) says so and is expected no longer; one that vanished
 *  without a word stays expected. */
const present = new Set<string>();
export const partLeft = (part: string): void => { present.delete(part); };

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
  // at the top of the 3D view: its values are among those not to be believed,
  // and nothing pressed to stop lies there — over the header it covered the
  // banner's Abort. No Vue child: a column drawn anew gets it with the next beat.
  (document.querySelector(".viewerColumn") ?? document.body).append(bar);
}

let timer: ReturnType<typeof setInterval> | null = null;
export function startDisplayGuard(): void {
  if (timer !== null) return;
  const missed = new Map<string, number>(), said = new Set<string>();
  timer = setInterval(() => {
    if (document.hidden) { missed.clear(); return; }
    displayBeat.value++;
    void nextTick().catch(() => {}).then(() => {
      const now = new Set([...displayBehind(document.querySelectorAll<HTMLElement>("[data-display-beat]"), displayBeat.value, present), ...failedParts()]);
      for (const p of [...missed.keys()]) if (!now.has(p)) { missed.delete(p); said.delete(p); }
      for (const p of now) missed.set(p, (missed.get(p) ?? 0) + 1);
      const stopped = [...now].filter(p => missed.get(p)! >= MISSED);
      if (stopped.some(raisesAlarm)) showStopped();
      else document.getElementById("display-stopped")?.remove();
      const rest = stopped.filter(p => !raisesAlarm(p));
      if (rest.join() !== stoppedParts.value.join()) stoppedParts.value = rest;
      for (const part of stopped) if (!said.has(part)) { said.add(part); emitTelemetry("error.display_stopped", { part, beat: displayBeat.value }); }
    });
  }, BEAT_MS);
}
export function stopDisplayGuard(): void {
  if (timer !== null) { clearInterval(timer); timer = null; }
}
if (import.meta.hot) import.meta.hot.dispose(() => stopDisplayGuard());
