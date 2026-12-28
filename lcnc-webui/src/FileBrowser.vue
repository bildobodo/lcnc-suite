<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { fmtFileDate, fmtSize } from "./format";
import { loadPanelsDefaults, savePanelsDefaults, settingsVersion } from "./defaults";
import { FILE_SORT_KEYS, matchingFiles, pressedSort, sortedFiles, type FileSortKey } from "./fileRows";
import type { FileEntry, DirectoryListing } from "./lcncApi";
import { usePermissions, usePermissionReasons, type Permissions } from "./permissions";
import { explainAt } from "./gateExplain";
import MachineBtn from "./MachineBtn.vue";
import MachineInput from "./MachineInput.vue";
import { browseFailure } from "./browseFailure";

// Shared by Program and Tools. Parents only supply their listing/selection
// operations; navigation, cancellation, file rows and layout stay identical.
// Browsing is reading (button gates BG-02): folders, `..` and Retry need
// nothing but the connection; only a FILE row carries the parent's gate
// (`fileGate` — Program: loading it; Tools: a library preview, a read).
const props = withDefaults(defineProps<{
  label: string;
  emptyText: string;
  activeFile?: string | null;
  /** `deep`: every file under the folder too — what the search looks through */
  loadDirectory: (subdir: string, signal: AbortSignal, deep?: boolean) => Promise<DirectoryListing>;
  selectFile: (entry: FileEntry, signal: AbortSignal) => void | Promise<void>;
  fileGate?: keyof Permissions;
}>(), { activeFile: null, fileGate: "always" });
const subdir = defineModel<string>("subdir", { default: "" });
const can = usePermissions();
const reasons = usePermissionReasons();
/** Why a file row may not be chosen now (its gate's reason), or undefined. */
const fileBlock = computed(() => (can.value[props.fileGate] ? undefined : reasons.value[props.fileGate] ?? "Unavailable now"));
const files = ref<FileEntry[]>([]);
const directory = ref("");
const browserPath = computed(() =>
  [directory.value.replace(/\/$/, ""), subdir.value].filter(Boolean).join("/") || "/");
const busy = ref(false);
const error = ref("");
const failedDirectory = ref<string | null>(null);
const listRef = ref<HTMLDivElement | null>(null);
const controller = new AbortController();
onBeforeUnmount(() => { controller.abort(); searching?.abort(); });

// ── Order: the operator's last choice, on this device ──
const sort = ref(loadPanelsDefaults().files);
watch(settingsVersion, () => { sort.value = loadPanelsDefaults().files; });
function sortBy(key: FileSortKey) {
  sort.value = pressedSort(sort.value, key);
  savePanelsDefaults({ ...loadPanelsDefaults(), files: sort.value });
}
const sortLabel = (key: FileSortKey, label: string) =>
  `Sort by ${label.toLowerCase()}${sort.value.by === key ? `, now ${sort.value.up ? "ascending" : "descending"}` : ""}`;

// ── Search: this folder and every one under it (operator 2026-12-28) ──
// The first letter reads them once; the letters after it only choose.
const search = ref("");
const found = ref<DirectoryListing | null>(null);
const looking = computed(() => search.value.trim() !== "");
const waiting = ref(false);
let searching: AbortController | null = null;
/** More rows than anyone reads: the next word finds it sooner. */
const SHOWN = 300;
async function look() {
  searching?.abort();
  const mine = searching = new AbortController();
  found.value = null;
  waiting.value = true;
  error.value = "";
  failedDirectory.value = null;
  try {
    const data = await props.loadDirectory(subdir.value, mine.signal, true);
    if (searching === mine) found.value = data;
  } catch (e) {
    if (searching !== mine || mine.signal.aborted) return;
    const failure = browseFailure(e);
    error.value = failure.message;
    failedDirectory.value = failure.retry ? subdir.value : null;
  } finally { if (searching === mine) waiting.value = false; }
}
function endSearch() {
  searching?.abort();
  searching = null;
  waiting.value = false;
  found.value = null;
  // what the search could not read is no longer asked for
  error.value = "";
  failedDirectory.value = null;
}
watch(looking, on => { if (on) void look(); else endSearch(); if (listRef.value) listRef.value.scrollTop = 0; });
const matches = computed(() => matchingFiles(found.value?.entries ?? [], search.value));
const rows = computed(() => sortedFiles(looking.value ? matches.value : files.value, sort.value).slice(0, looking.value ? SHOWN : undefined));
/** What the list does not show: rows past the last one, and — whatever was
 *  found — folders the search did not reach (Codex R878 MT-I399). */
const more = computed(() => !looking.value || !found.value ? [] : [
  ...(matches.value.length > SHOWN ? [`${matches.value.length - SHOWN} more — add a word`] : []),
  ...(found.value.whole === false ? ["Not every folder was searched — open one first"] : []),
]);
const again = () => looking.value ? look() : browse(failedDirectory.value ?? undefined);
const fileName = (f: FileEntry) => f.folder ? `${f.name} in ${f.folder}` : f.name;

async function browse(next = subdir.value) {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  failedDirectory.value = null;
  try {
    const data = await props.loadDirectory(next, controller.signal);
    if (controller.signal.aborted) return;
    files.value = data.entries;
    directory.value = data.directory;
    // the same folder read again (or for the first time, with a word typed
    // meanwhile) keeps the search (Codex R878 MT-I400)
    if (data.subdir !== subdir.value) search.value = "";
    subdir.value = data.subdir;
    if (listRef.value) listRef.value.scrollTop = 0;
  } catch (e) {
    if (controller.signal.aborted) return;
    // A permanent refusal offers no Retry (UI-K15); the last valid listing stays.
    const failure = browseFailure(e);
    error.value = failure.message;
    failedDirectory.value = failure.retry ? next : null;
  } finally { busy.value = false; }
}

async function select(entry: FileEntry) {
  if (busy.value) return;
  if (entry.type === "directory") return browse(entry.path);
  if (fileBlock.value) return;
  busy.value = true;
  error.value = "";
  failedDirectory.value = null;
  try {
    await props.selectFile(entry, controller.signal);
  } catch (e) {
    if (!controller.signal.aborted) error.value = e instanceof Error ? e.message : "Could not open file";
  } finally { busy.value = false; }
}

// File sizes: format.ts fmtSize (one formatter, not a local copy).
const formatSize = fmtSize;

onMounted(() => browse());
</script>

<template>
  <div class="fileBrowser" role="region" :aria-label="label" :aria-busy="busy">
    <div class="browserHeader">
      <MachineBtn v-if="subdir" type="inline" class="backBtn" aria-label="Parent folder" :disabled="busy"
        @click="browse(subdir.split('/').slice(0, -1).join('/'))">..</MachineBtn>
      <span class="browserPath" :title="browserPath">{{ browserPath }}</span>
      <MachineInput gate="search" type="text" v-model="search" label="Search files" placeholder="Search files…" class="fileSearch" />
    </div>
    <div class="sep"></div>
    <div v-if="error" class="statusNote error" role="alert">
      <span>{{ error }}</span>
      <MachineBtn v-if="failedDirectory !== null" type="retry" :disabled="busy"
        @click="again">Retry</MachineBtn>
    </div>
    <div class="fileHead fileCols scroll-thin">
      <span></span>
      <button v-for="k in FILE_SORT_KEYS" :key="k.key" type="button" class="sortHeader" :class="k.key" :aria-label="sortLabel(k.key, k.label)"
              @click="sortBy(k.key)">{{ k.label }}{{ sort.by === k.key ? (sort.up ? " ▲" : " ▼") : "" }}</button>
    </div>
    <div ref="listRef" class="fileList scroll-thin fade-scroll">
      <button v-for="entry in rows" :key="entry.path" type="button" class="fileItem fileCols"
        :class="{ directory: entry.type === 'directory', activeItem: entry.type === 'file' && entry.path === activeFile }"
        :disabled="busy || (entry.type === 'file' && !!fileBlock)" :aria-label="fileName(entry)"
        :title="entry.type === 'file' && fileBlock ? `${fileName(entry)} — ${fileBlock}` : fileName(entry)"
        @pointerdown="entry.type === 'file' && fileBlock && explainAt($event, fileBlock)" @click="select(entry)">
        <span class="fileIcon">{{ entry.type === 'directory' ? '/' : '' }}</span>
        <span class="fileEntryName">{{ entry.name }}<span v-if="entry.folder" class="fileFolder">&ensp;{{ entry.folder }}</span></span>
        <span class="fileDate">{{ entry.modified != null ? fmtFileDate(entry.modified) : "" }}</span>
        <span class="fileSize">{{ entry.size != null ? formatSize(entry.size) : "" }}</span>
      </button>
      <div v-if="busy || waiting" class="emptyState loading emptyBrowser" role="status">{{ waiting ? "Searching…" : "Loading…" }}</div>
      <template v-else>
        <div v-if="!rows.length && !error" class="emptyState emptyBrowser">{{ looking ? "No matching files" : emptyText }}</div>
        <div v-for="m in more" :key="m" class="emptyState emptyBrowser" role="status">{{ m }}</div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.fileBrowser {
  border: 1px solid var(--border);
  border-radius: var(--radius-xl);
  background: color-mix(in oklab, var(--panel) 70%, transparent);
  /* Fill the available workspace, or share 2:1 with a loaded program's code.
     File count must never collapse the pane. The list owns its scrolling. */
  flex: 2 1 0;
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  container-type: inline-size;
}
.browserHeader {
  display: flex;
  align-items: center;
  gap: var(--gap-controls);
  padding: var(--gap-tight) var(--gap-controls);
  font-size: var(--fs-sm);
  color: var(--fg-muted);
  flex-shrink: 0;
  min-width: 0;
}
.backBtn { font-size: var(--fs-sm); padding: var(--gap-tight) var(--gap-controls); border-radius: var(--radius-md); }
.browserPath { font-size: var(--fs-sm); overflow-wrap: anywhere; min-width: 0; flex: 1 1 0; }
.fileSearch { flex: 1 1 0; min-width: 0; max-width: 240px; }
/* The heads stand over their columns: the same tracks and the same room for
   the list's scrollbar. */
.fileCols { display: grid; grid-template-columns: 10px minmax(0, 1fr) 96px 64px; align-items: center; column-gap: var(--gap-controls); }
.fileHead { flex-shrink: 0; overflow: hidden; scrollbar-gutter: stable; padding: 0 var(--gap-controls); color: var(--fg-muted); }
.fileHead .sortHeader { min-height: var(--control-h-compact); text-align: left; }
.fileHead .size { text-align: right; }
.fileList { overflow-y: auto; scrollbar-gutter: stable; flex: 1; min-height: 0; }
@container (max-width: 379px) {
  .fileCols { grid-template-columns: 10px minmax(0, 1fr) 96px; }
  .fileCols > :is(.size, .fileSize) { display: none; }
}
.fileItem {
  width: 100%;
  border: 0;
  border-radius: 0;
  background: transparent;
  padding: var(--gap-tight) var(--gap-controls);
  text-align: left;
  font-size: var(--fs-base);
  font-weight: inherit;
}
.fileItem.activeItem { background: color-mix(in oklab, var(--info) var(--tint-note), var(--panel)); }
.fileItem.directory .fileEntryName { font-weight: var(--fw-semibold); }
.fileIcon { width: 10px; color: var(--fg-muted); text-align: center; }
.fileFolder { font-size: var(--fs-sm); color: var(--fg-muted); }
.fileEntryName { min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.fileDate, .fileSize { font-size: var(--fs-sm); color: var(--fg-muted); font-variant-numeric: tabular-nums; white-space: nowrap; }
.fileSize { text-align: right; }
.emptyBrowser { padding: var(--gap-section); }
/* Chrome from the global .statusNote; layout only here. */
.statusNote { flex-shrink: 0; }
.statusNote span { flex: 1; min-width: 0; overflow-wrap: anywhere; }
</style>
