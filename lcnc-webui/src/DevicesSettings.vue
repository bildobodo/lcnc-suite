<script setup lang="ts">
// Settings › Devices (settings split, operator 2026-11-07, plan Codex
// R335–R337; M8 device list, operator 2026-12-06, plan Codex R622–R626).
// Every browser profile is a DEVICE with its own look, macro bar and
// simulation switch, kept on the gateway. ONE list like the tool table:
// Name · Last address · Last seen · Simulation · the row's actions.
//
// The FIRST row is always THIS device (a green dot, "This device"), in one
// of three states (defaults.ts deviceState):
//   saved    — its name, rename (pencil) and reset, its simulation; no
//              delete (the own device is connected by definition)
//   unsaved  — the gateway knows its token from no profile: it runs on the
//              defaults (the template); a name field and "Save device" make
//              its profile (`device_save`, no arm) — every device setting is
//              greyed until then ("Save this device to adjust it")
//   unbound  — no token the gateway could bind (the browser's storage is
//              unusable) or not connected yet: no field, no button — why
// The other devices of this machine configuration below it: their state,
// their simulation, rename and reset — armed, a connected one too (MT622-03)
// — and the delete (armed, never while that device is connected; nothing
// removes a profile on its own — R337).
import { computed, onMounted, ref, watch } from "vue";
import { Pencil, RotateCcw, Trash2 } from "lucide-vue-next";
import MachineBtn from "./MachineBtn.vue";
import MachineInput from "./MachineInput.vue";
import MachineToggle from "./MachineToggle.vue";
import FormField from "./FormField.vue";
import DialogFrame from "./DialogFrame.vue";
import Gate from "./Gate.vue";
import {
  bindingGeneration, deviceInfo, deviceSettingsBlock, deviceState, devicesVersion, loadSimulationDefaults,
  loadSimulationDraft, saveSimulationDefaults, serverSettingsReady, settingsVersion,
} from "./defaults";
import { ownResetDone, ownResetSent } from "./cameraCard";
import { fetchDevices, type DeviceRow } from "./lcncApi";
import { request } from "./lcncWs";
import { NO_VALUE } from "./format";

// ── This device ──
const simOn = ref(loadSimulationDraft().enabled);
/** Shown while this tab's switch is not what the server holds yet. What the
 *  server holds is no reactive value (defaults.ts `_confirmed`): read again
 *  on every server change, like `simulationOn` — a "Saved" that leaves the
 *  switch as it was must still end the note (P2b-F1-4, Codex R449). */
const simPending = computed(() => {
  void settingsVersion.value;
  void serverSettingsReady.value;
  return deviceState.value === "saved" && simOn.value !== loadSimulationDefaults().enabled;
});
watch(settingsVersion, () => { simOn.value = loadSimulationDraft().enabled; });
/** Why this device's own settings are closed now — null when it is saved. */
const ownBlock = computed(() => deviceSettingsBlock());

function saveSim(on: boolean) {
  saveSimulationDefaults({ enabled: on });
}

const note = ref<{ kind: "error" | "ok"; text: string } | null>(null);

/** A device command's refusal, or null when it was done. */
async function deviceCmd(cmd: { cmd: "device_rename"; name: string; device?: string }
                         | { cmd: "device_reset"; device?: string }
                         | { cmd: "device_delete"; device: string }
                         | { cmd: "device_save"; name: string }): Promise<string | null> {
  const r = await request(cmd);
  void loadDevices();
  if (!r) return "No answer from the gateway — try again";
  return r.ok === false ? String(r.error ?? "Refused") : null;
}

// ── "Save device" (unsaved) ──
const newName = ref("");
const saving = ref(false);
const saveBlock = computed(() => (saving.value ? "Saving the device…"
  : newName.value.trim() === "" ? "Type a name for this device" : null));
/** The profile is made by the gateway; its new settings_init makes this
 *  device `saved` (this tab and the browser's other tabs together). The
 *  camera card stays as the tab has it (cameraCard.ts takes nothing here). */
async function saveDevice() {
  if (saveBlock.value) return;
  saving.value = true;
  try {
    const why = await deviceCmd({ cmd: "device_save", name: newName.value });
    note.value = why ? { kind: "error", text: why } : { kind: "ok", text: "Device saved" };
    if (!why) newName.value = "";
  } finally {
    saving.value = false;
  }
}

// ── The devices of this machine ──
const devices = ref<DeviceRow[] | null>(null);
const listError = ref<string | null>(null);
/** A list answer counts only for the LATEST read of the CURRENT binding — an
 *  older read landing late, or one from before a reconnect or a rebind, shows
 *  nothing (Codex R339 SS-I02: it showed this device among the others). */
let listSeq = 0;
async function loadDevices() {
  const seq = ++listSeq, gen = bindingGeneration();
  const current = () => seq === listSeq && gen === bindingGeneration();
  try {
    const rows = await fetchDevices();
    if (!current()) return;
    devices.value = rows;
    listError.value = null;
    endOtherSaves(seq);
  } catch (e) {
    if (!current()) return;
    listError.value = `Device list not read — ${(e as Error).message}`;
  }
}
onMounted(loadDevices);
watch(devicesVersion, loadDevices);
// another binding (a reconnect, a rebind, this device saved): the list is read again for it
watch(() => deviceInfo.value.id, () => { devices.value = null; listError.value = null; void loadDevices(); });
/** This device's row in the list (saved only: an unsaved device has none). */
const mine = computed(() => (devices.value ?? []).find(d => d.this) ?? null);
const others = computed(() => (devices.value ?? []).filter(d => !d.this));

/** A profile from the time of the automatic profiles may have no name. */
function label(d: { name: string }): string {
  return d.name || "(no name)";
}
const ownLabel = computed(() => label(mine.value ?? deviceInfo.value));
function when(iso: string | null): string {
  return iso ? iso.replace("T", " ").slice(0, 16) : NO_VALUE;
}
function seen(d: DeviceRow): string {
  if (d.online) return d.tabs === 1 ? "Online · 1 tab" : `Online · ${d.tabs} tabs`;
  return when(d.last_seen);
}

/** Another device's switch on its way: closed until its answer AND a list
 *  read after it — the row's revision is the next save's base (package 5a).
 *  The value: the first list read that ends it; one that FAILED ends nothing,
 *  the row still shows the old value and revision (MT-I266) — Retry reads. */
const otherSaves = ref(new Map<string, number>());
function endOtherSaves(seq: number) {
  for (const [id, from] of [...otherSaves.value]) if (seq >= from) otherSaves.value.delete(id);
}
/** Another device's simulation: saved into ITS profile on the revision the
 *  list showed (a newer change there refuses this one as stale). */
async function setOtherSim(d: DeviceRow, on: boolean) {
  otherSaves.value.set(d.id, Infinity);
  const r = await request({ cmd: "save_settings", section: "simulation", data: { enabled: on },
                            base_rev: d.simulation_rev, device: d.id });
  otherSaves.value.set(d.id, listSeq + 1);
  void loadDevices();
  if (!r) note.value = { kind: "error", text: "No answer from the gateway — try again" };
  else if (r.ok === false) note.value = { kind: "error", text: String(r.error ?? "Refused") };
  else note.value = { kind: "ok", text: `${label(d)}: simulation ${on ? "on" : "off"}` };
}

// ── The asks ──
// `d` null = THIS device (its own rename and reset need no arm)
type Ask = { kind: "rename"; d: DeviceRow | null; name: string } | { kind: "reset"; d: DeviceRow | null }
  | { kind: "delete"; d: DeviceRow };
const ask = ref<Ask | null>(null);
const askError = ref<string | null>(null);
watch(ask, () => { askError.value = null; });
const askOwn = computed(() => ask.value !== null && ask.value.kind !== "delete" && ask.value.d === null);
const askTitle = computed(() => {
  const a = ask.value;
  if (!a) return "";
  if (a.kind === "rename") return a.d ? `Rename ${label(a.d)}?` : "Rename this device?";
  if (a.kind === "reset") return a.d ? `Reset ${label(a.d)}?` : "Reset this device?";
  return `Delete ${label(a.d)}?`;
});
async function confirmAsk() {
  const a = ask.value;
  if (!a) return;
  // This device's own reset is this tab's own action: its camera card takes
  // the reset state (cameraCard.ts — otherwise the card never follows). Own
  // by the target, as the gateway judges it: no device named, or this one.
  const ownReset = a.kind === "reset" && (!a.d || a.d.id === deviceInfo.value.id);
  if (ownReset) ownResetSent();
  const why = a.kind === "rename"
    ? await deviceCmd(a.d ? { cmd: "device_rename", name: a.name, device: a.d.id } : { cmd: "device_rename", name: a.name })
    : a.kind === "reset" ? await deviceCmd(a.d ? { cmd: "device_reset", device: a.d.id } : { cmd: "device_reset" })
    : await deviceCmd({ cmd: "device_delete", device: a.d.id });
  if (ownReset) ownResetDone(!why);
  if (why) { askError.value = why; return; }
  ask.value = null;
  note.value = { kind: "ok", text: a.kind === "rename" ? "Name saved" : a.kind === "reset" ? "Device reset" : "Device deleted" };
}
</script>

<template>
  <div class="stack-panel scrollContent scroll-thin fade-scroll">
    <div class="stack-controls" data-devices="list">
      <div class="sub">Devices</div>
      <div class="settingDesc">How a browser looks, its macro bar and its simulation are its own once it is saved as a device. A new browser runs on the defaults, without the simulation, until it is saved. Changing another device needs Arm; a device is deleted only by hand, never while it is connected.</div>
      <div v-if="listError" class="row-controls">
        <div class="statusNote error" role="status">{{ listError }}</div>
        <MachineBtn type="retry" @click="loadDevices">Retry</MachineBtn>
      </div>
      <div class="dataTable">
        <table>
          <thead><tr><th class="rowMark" aria-label="This device"></th><th>Name</th><th>Last address</th><th>Last seen</th><th>Simulation</th><th aria-label="Actions"></th></tr></thead>
          <tbody>
            <!-- THIS device: always the first row, in its state (M8) -->
            <tr data-device-row="this" :data-device-state="deviceState">
              <!-- the green dot in the row's leading mark column, as the tool
                   table marks the loaded tool (.rowMark, operator 2026-12-13) -->
              <td class="rowMark"><span class="statusDot ok" aria-hidden="true"></span></td>
              <td>
                <div class="row-tight">
                  <span v-if="deviceState === 'saved'">{{ ownLabel }}</span>
                  <MachineInput v-else-if="deviceState === 'unsaved'" gate="deviceSetting" type="text" v-model="newName"
                                maxlength="40" aria-label="Name of this device" placeholder="Name this device" />
                  <span class="text-muted">This device</span>
                </div>
              </td>
              <template v-if="deviceState === 'unbound'">
                <td colspan="4" class="text-muted" role="status" data-device-unbound>{{ ownBlock }}</td>
              </template>
              <template v-else>
                <td class="mono">{{ deviceState === 'saved' ? (mine?.last_address ?? NO_VALUE) : (deviceInfo.address ?? NO_VALUE) }}</td>
                <td>{{ deviceState === 'saved' ? (mine ? seen(mine) : NO_VALUE) : 'Not saved' }}</td>
                <td>
                  <!-- This device's own switch: no arm, only once it is saved -->
                  <Gate :open="deviceState === 'saved'" :reason="ownBlock">
                    <MachineToggle gate="deviceSetting" v-model="simOn" @update:modelValue="saveSim"
                                   aria-label="Simulation on this device" data-device-sim />
                  </Gate>
                </td>
                <td class="row-tight">
                  <template v-if="deviceState === 'saved'">
                    <MachineBtn type="listActionDevice" aria-label="Rename this device"
                                @click="ask = { kind: 'rename', d: null, name: deviceInfo.name }"><Pencil :size="14" /></MachineBtn>
                    <MachineBtn type="listActionDevice" aria-label="Reset this device"
                                @click="ask = { kind: 'reset', d: null }"><RotateCcw :size="14" /></MachineBtn>
                  </template>
                  <MachineBtn v-else type="deviceOwnAction" :disabled="saveBlock !== null" :reason="saveBlock ?? undefined"
                              data-device-save @click="saveDevice">Save device</MachineBtn>
                </td>
              </template>
            </tr>
            <tr v-for="d in others" :key="d.id" :data-device-row="d.id">
              <td class="rowMark"></td>
              <td>{{ label(d) }}</td>
              <td class="mono">{{ d.last_address ?? NO_VALUE }}</td>
              <td>{{ seen(d) }}</td>
              <td>
                <MachineToggle gate="deviceSettingOther" :modelValue="d.simulation" :disabled="otherSaves.has(d.id)"
                               @update:modelValue="setOtherSim(d, $event!)" :aria-label="`Simulation on ${label(d)}`" />
              </td>
              <td class="row-tight">
                <MachineBtn type="listActionSetting" :aria-label="`Rename ${label(d)}`"
                            @click="ask = { kind: 'rename', d, name: d.name }"><Pencil :size="14" /></MachineBtn>
                <MachineBtn type="listActionSetting" :aria-label="`Reset ${label(d)}`"
                            @click="ask = { kind: 'reset', d }"><RotateCcw :size="14" /></MachineBtn>
                <MachineBtn type="listActionSetting" :aria-label="`Delete ${label(d)}`" :disabled="d.online"
                            reason="Device connected — close it first"
                            @click="ask = { kind: 'delete', d }"><Trash2 :size="14" /></MachineBtn>
              </td>
            </tr>
            <tr v-if="devices === null && !listError"><td colspan="6" class="emptyState loading">Reading the device list…</td></tr>
          </tbody>
        </table>
      </div>
      <div v-if="simPending" class="settingDesc" role="status">Not active until the gateway holds it</div>
      <div v-if="note" class="statusNote" :class="note.kind" role="status">{{ note.text }}</div>
    </div>

    <DialogFrame v-if="ask" kind="confirm" :title="askTitle" :danger="ask.kind !== 'rename'" @close="ask = null">
      <div v-if="ask.kind === 'rename'" class="dialogBody formGrid">
        <FormField label="Name">
          <template #default="{ input }">
            <MachineInput v-bind="input" :gate="askOwn ? 'deviceSetting' : 'deviceSettingOther'" type="text"
                          v-model="ask.name" maxlength="40" />
          </template>
        </FormField>
      </div>
      <div v-else-if="ask.kind === 'reset'" class="dialogBody">Its look, macro bar and simulation return to what a new device starts with (simulation off). This cannot be undone.</div>
      <div v-else class="dialogBody">Its settings are removed. If that browser comes back, it runs on the defaults until it is saved again. This cannot be undone.</div>
      <div v-if="askError" class="statusNote error" role="status">{{ askError }}</div>
      <template #actions>
        <MachineBtn type="dialogCancel" @click="ask = null">Cancel</MachineBtn>
        <!-- This device's own rename and reset need no arm; another device's change does -->
        <Gate :gate="askOwn ? 'always' : 'armed'" class="row-controls">
          <MachineBtn :type="ask.kind === 'rename' ? 'dialogConfirm' : 'dialogDanger'" @click="confirmAsk">
            {{ ask.kind === 'rename' ? 'Rename' : ask.kind === 'reset' ? 'Reset' : 'Delete' }}
          </MachineBtn>
        </Gate>
      </template>
    </DialogFrame>
  </div>
</template>
