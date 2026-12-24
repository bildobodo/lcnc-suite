// Looks at the age of the SHOWN status (status truth, plan v5 S2): a status
// that stops coming, or that no animation frame adopts, looks exactly like a
// machine that does not change. One look takes the state words back and
// closes the gates (`statusCurrent`), two in a row say it in the banner
// (`statusStale`). For showing only: a press and `send()` ask
// `statusValidNow()` themselves, at once.
import { ref } from "vue";
import { connected } from "./lcncWs";
import { lcncError, statusAgeMs, statusCurrent, statusFresh, statusShownCurrent } from "./ws/statusStore";
import { emitTelemetry } from "./ws/telemetry";

export const LOOK_MS = 250;
/** The shown status is out of date: its age in whole seconds (null: it is
 *  not, or another line says why — no connection, no status yet, LinuxCNC
 *  not connected). */
export const statusStale = ref<number | null>(null);

let timer: ReturnType<typeof setInterval> | null = null;
let since = 0;      // the page's return: the display's own grace begins again
let missed = 0;
const now = () => performance.timeOrigin + performance.now();

/** One look. Exported for the tests. */
export function lookAtStatus(): void {
  if (document.hidden) { since = now(); missed = 0; return; }
  const current = statusShownCurrent(since);
  if (statusCurrent.value !== current) statusCurrent.value = current;
  if (current || !connected.value || !statusFresh.value || lcncError.value) {
    missed = 0;
    if (statusStale.value !== null) { emitTelemetry("status.stale", { on: false }); statusStale.value = null; }
    return;
  }
  if (++missed < 2) return;
  const age = statusAgeMs();
  const s = Math.max(2, Math.floor((age ?? 0) / 1000));
  if (statusStale.value === null) emitTelemetry("status.stale", { on: true, age_ms: age === undefined ? null : Math.round(age) });
  if (statusStale.value !== s) statusStale.value = s;
}

const onVisible = () => { if (!document.hidden) { since = now(); missed = 0; } };
export function startStatusWatch(): void {
  if (timer !== null) return;
  document.addEventListener("visibilitychange", onVisible);
  timer = setInterval(lookAtStatus, LOOK_MS);
}
export function stopStatusWatch(): void {
  document.removeEventListener("visibilitychange", onVisible);
  if (timer !== null) { clearInterval(timer); timer = null; }
  since = 0; missed = 0; statusStale.value = null;
}
if (import.meta.hot) import.meta.hot.dispose(() => stopStatusWatch());
