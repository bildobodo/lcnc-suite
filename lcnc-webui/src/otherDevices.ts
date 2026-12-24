// The devices of this machine as the gateway lists them, and what became of a
// change to ANOTHER device's simulation (Settings › Devices; package 5c, Codex
// R792–R794). It outlives the view: Settings closed and opened again while an
// answer is on its way shows the same row, still closed.
//
//  - A list answer counts only for the LATEST read of the CURRENT binding
//    (R339 SS-I02).
//  - A changed row opens again once the wait for its answer is over AND a list
//    begun after that is read: its revision is the next save's base (MT-I266).
//    A read that failed opens nothing; Retry reads.
//  - The switch always shows what was READ, so it carries no state of its own;
//    what became of the change is said once per device, below the list.
//  - Another binding ends all of it; its late answers are nobody's.
import { computed, ref, watch } from "vue";
import { ARM_REFUSAL } from "./confirmedSaves";
import { bindingGeneration, deviceInfo, settingsVersion } from "./defaults";
import { fetchDevices, type DeviceRow } from "./lcncApi";
import { request } from "./lcncWs";

type Outcome = "waiting" | "taken" | "refused" | "unarmed" | "unknown";
interface Change {
  to: boolean;
  outcome: Outcome;
  why: string;
  /** Closed until a list with this read number or a later one arrived. */
  listFrom: number;
}
/** What to say about a device's change — `error` for a real refusal alone. */
export interface DeviceMessage { id: string; kind: "error" | "warn"; text: string }

const _devices = ref<DeviceRow[] | null>(null);
const _listError = ref<string | null>(null);
const _changes = ref(new Map<string, Change>());
let listSeq = 0;
/** The connection's binding and this browser's own profile: the list marks it. */
const binding = () => `${bindingGeneration()}/${deviceInfo.value.id ?? ""}`;
let gen = binding();

export const devices = computed(() => _devices.value);
export const listError = computed(() => _listError.value);

/** A profile from the time of the automatic profiles may have no name. */
export function deviceLabel(d: { name: string }): string { return d.name || "(no name)"; }

/** Another binding (a reconnect, another profile, this device saved)? */
function followBinding(): void {
  if (gen === binding()) return;
  gen = binding();
  listSeq++;                       // a read under way is of the old one
  _devices.value = null;
  _listError.value = null;
  _changes.value = new Map();
}
watch([settingsVersion, deviceInfo], followBinding, { flush: "sync" });

export async function loadDevices(): Promise<void> {
  followBinding();
  const seq = ++listSeq, of = gen;
  const current = () => seq === listSeq && of === binding();
  try {
    const rows = await fetchDevices();
    if (!current()) return;
    _devices.value = rows;
    _listError.value = null;
    settle(rows, seq);
  } catch (e) {
    if (!current()) return;
    _listError.value = `Device list not read — ${(e as Error).message}`;
  }
}
/** A list begun after the wait: the row is open again, and a change it shows
 *  — or one whose device is gone — has nothing left to say. */
function settle(rows: DeviceRow[], seq: number): void {
  for (const [id, c] of [..._changes.value]) {
    if (seq < c.listFrom) continue;
    const row = rows.find(d => d.id === id);
    if (!row || row.simulation === c.to || c.outcome === "taken") _changes.value.delete(id);
    else c.listFrom = 0;
  }
}

/** A change on its way, or its row not read since. */
export function deviceClosed(id: string): boolean { return (_changes.value.get(id)?.listFrom ?? 0) > 0; }

/** Another device's simulation: saved into ITS profile on the revision the
 *  list showed (a newer change there refuses this one as stale). */
export async function setOtherSimulation(d: DeviceRow, on: boolean): Promise<void> {
  followBinding();
  if (deviceClosed(d.id)) return;
  const of = gen;
  _changes.value.set(d.id, { to: on, outcome: "waiting", why: "", listFrom: Infinity });
  const r = await request({ cmd: "save_settings", section: "simulation", data: { enabled: on },
                            base_rev: d.simulation_rev, device: d.id });
  if (of !== binding()) return;
  const c = _changes.value.get(d.id);
  if (!c) return;
  c.why = r?.ok === false ? String(r.error ?? "Refused") : "";
  c.outcome = !r ? "unknown" : r.ok !== false ? "taken" : c.why.startsWith(ARM_REFUSAL) ? "unarmed" : "refused";
  c.listFrom = listSeq + 1;
  void loadDevices();
}

const word = (on: boolean) => (on ? "on" : "off");
export const deviceMessages = computed<DeviceMessage[]>(() => (_devices.value ?? []).flatMap((d): DeviceMessage[] => {
  const c = _changes.value.get(d.id);
  if (!c) return [];
  const what = `${deviceLabel(d)}: simulation ${word(c.to)}`, read = `last read ${word(d.simulation)}`;
  switch (c.outcome) {
    case "refused": return [{ id: d.id, kind: "error", text: `${what} not saved — ${c.why}` }];
    case "unarmed": return [{ id: d.id, kind: "warn", text: `${what} not saved — ${c.why}` }];
    // not known: neither "not saved" nor what the gateway holds
    case "unknown": return [{ id: d.id, kind: "warn", text: `${what} requested — no answer, ${read}` }];
    case "taken": return _listError.value ? [{ id: d.id, kind: "warn", text: `${what} saved — list not read yet, ${read}` }] : [];
    case "waiting": return [];
  }
}));

export function resetOtherDevicesForTests(): void {
  listSeq++; gen = binding();
  _devices.value = null; _listError.value = null; _changes.value = new Map();
}
