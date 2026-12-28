/**
 * REST API helpers for file upload/listing.
 * Complements lcncWs.ts (which handles WebSocket).
 */
import type { ScanPoints } from "./scanRun";
import { authHeaders } from "./auth";
import { connHeaders } from "./connKey";
import { deviceToken } from "./deviceToken";

function getBaseUrl(): string {
  return location.origin;
}

/** A refused HTTP request, with its status — callers decide whether a
 *  retry can help (a 400 refusal is permanent; a 5xx or a lost network may
 *  not be). The message stays the server's detail. */
export class HttpError extends Error {
  readonly status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "HttpError";
    this.status = status;
  }
}

async function throwHttpError(resp: Response): Promise<never> {
  // A non-JSON error body (proxy 502 HTML page, empty body) would make
  // resp.json() throw a SyntaxError that masks the real HTTP status. Fall
  // back to the status line so the caller sees "HTTP 502", not a parse error.
  let detail: string | undefined;
  try {
    const body = await resp.json();
    // a refusal with a reason (the gateway's write admission, package 5)
    // carries {error, reason}; a plain refusal a string
    detail = typeof body?.detail === "string" ? body.detail
      : typeof body?.detail?.reason === "string" ? body.detail.reason : undefined;
  } catch {
    detail = undefined;
  }
  throw new HttpError(detail || `HTTP ${resp.status}`, resp.status);
}

export interface FileEntry {
  name: string;
  type: "file" | "directory";
  path: string;
  size?: number;
  /** seconds */
  modified?: number;
  /** a search's row: the folder it lies in, from the top ("" = the top) */
  folder?: string;
}

export interface FilesResponse {
  ok: boolean;
  nc_dir: string;
  subdir: string;
  entries: FileEntry[];
  whole?: boolean;
}

export interface DirectoryListing {
  directory: string;
  subdir: string;
  entries: FileEntry[];
  /** a search's answer: false = more lies there than was listed */
  whole?: boolean;
}

export interface UploadResponse {
  ok: boolean;
  path: string;
  filename: string;
  size: number;
}

/** `deep`: every file under the folder too (the browser's search). */
export async function listFiles(subdir: string = "", signal?: AbortSignal, deep = false): Promise<FilesResponse> {
  const url = new URL(`${getBaseUrl()}/files`);
  if (subdir) url.searchParams.set("subdir", subdir);
  if (deep) url.searchParams.set("deep", "true");
  const resp = await fetch(url.toString(), deep ? { headers: authHeaders(), signal } : { signal });
  if (!resp.ok) await throwHttpError(resp);
  return resp.json();
}

export async function listToolLibraries(subdir = "", signal?: AbortSignal, deep = false): Promise<DirectoryListing> {
  const resp = await fetch(`/tool-library-files?subdir=${encodeURIComponent(subdir)}${deep ? "&deep=true" : ""}`, { headers: authHeaders(), signal });
  if (!resp.ok) await throwHttpError(resp);
  return resp.json();
}

export async function readToolLibrary(entry: FileEntry, signal?: AbortSignal): Promise<File> {
  const resp = await fetch(`/tool-library-file?path=${encodeURIComponent(entry.path)}`, { headers: authHeaders(), signal });
  if (!resp.ok) await throwHttpError(resp);
  return new File([await resp.blob()], entry.name);
}

/** ---------- subroutine source (W5 inline sub view) ---------- */

const _subfileCache = new Map<string, Promise<string | null>>();

/** Source text of a called subroutine (resolved server-side through
 *  SUBROUTINE_PATH, names restricted to bare o-word tokens). Cached per
 *  name; null = not resolvable (the indent view simply doesn't offer
 *  itself — never a guess). */
export function fetchSubfile(name: string): Promise<string | null> {
  let p = _subfileCache.get(name);
  if (!p) {
    p = fetch(`${getBaseUrl()}/subfile?name=${encodeURIComponent(name)}`)
      .then(r => (r.ok ? r.text() : null))          // 404 = definitive, cached
      .catch(() => { _subfileCache.delete(name); return null; });  // transient — retry later
    _subfileCache.set(name, p);
  }
  return p;
}

/** Program change / reparse: sub files may have been edited — drop the cache. */
export function clearSubfileCache(): void {
  _subfileCache.clear();
}

export interface SaveResponse {
  ok: boolean;
  path: string;
  size: number;
}

export async function saveFile(path: string, content: string): Promise<SaveResponse> {
  // Raw-body PUT, NOT JSON: JSON.stringify of a multi-MB editor save blocked the
  // browser main thread for seconds (escaping + reallocating the whole file) and
  // starved the client heartbeat. The browser sends the string body directly (UTF-8)
  // with no stringify pass; the path rides the query string.
  const url = `${getBaseUrl()}/save?path=${encodeURIComponent(path)}`;
  const resp = await fetch(url, {
    method: "PUT",
    // a protected write names its connection (button gates BG-14)
    headers: { "Content-Type": "text/plain; charset=utf-8", ...authHeaders(), ...connHeaders() },
    body: content,
  });
  if (!resp.ok) await throwHttpError(resp);
  return resp.json();
}

/** ---------- G30 tool change position ---------- */

/** The stored G30 position as of LinuxCNC's last synch — a DISPLAY: every
 *  configured axis by letter, a missing row null (never 0). */
export interface G30Response {
  ok: boolean;
  values?: Record<string, number | null>;
  mtime_ms?: number;
  units?: string;
  error?: string;
}

export async function fetchG30(): Promise<G30Response> {
  const resp = await fetch(`${getBaseUrl()}/g30`);
  if (!resp.ok) await throwHttpError(resp);
  return resp.json();
}

/** The points of the surface scan run `n` (scanRun.ts), as far as they are seen. */
export async function fetchScanPoints(n: string, v: number, signal: AbortSignal): Promise<ScanPoints> {
  const resp = await fetch(`${getBaseUrl()}/surface_scan?n=${encodeURIComponent(n)}&v=${v}`, { signal, cache: "no-store" });
  if (!resp.ok) await throwHttpError(resp);
  return resp.json();
}

/** ---------- Server-side settings ---------- */

/** This browser's device token as a header (settings split): the gateway
 *  answers with its OWN device's settings and saves a device section there. */
function deviceHeaders(): Record<string, string> {
  const t = deviceToken();
  return t ? { "X-Device-Token": t } : {};
}

/** The settings a page starts with: the machine's sections and this
 *  device's, each section's revision, the device profile ({id: null} = this
 *  device has no profile — unsaved, M8: only its own "Save device" makes
 *  one; or no token). */
export interface SettingsSnapshot {
  settings: Record<string, any>;
  revs: Record<string, number>;
  device: { id: string | null; name: string };
}

export async function fetchSettings(): Promise<SettingsSnapshot> {
  const resp = await fetch(`${getBaseUrl()}/settings`, { headers: deviceHeaders() });
  if (!resp.ok) await throwHttpError(resp);
  const json = await resp.json();
  return { settings: json.settings ?? {}, revs: json.revs ?? {}, device: json.device ?? { id: null, name: "" } };
}

export async function saveSettingsSection(section: string, data: any, baseRev: number): Promise<void> {
  const resp = await fetch(`${getBaseUrl()}/settings/${section}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...authHeaders(), ...connHeaders(), ...deviceHeaders() },
    body: JSON.stringify({ data, base_rev: baseRev }),
  });
  if (!resp.ok) await throwHttpError(resp);
}

/** One device profile as the device list shows it (GET /devices). */
export interface DeviceRow {
  id: string;
  name: string;
  created: string | null;
  last_seen: string | null;
  last_address: string | null;
  simulation: boolean;
  /** The simulation section's revision — the base of a change from here. */
  simulation_rev: number;
  online: boolean;
  tabs: number;
  this: boolean;
}

export async function fetchDevices(): Promise<DeviceRow[]> {
  const resp = await fetch(`${getBaseUrl()}/devices`, { headers: { ...authHeaders(), ...deviceHeaders() } });
  if (!resp.ok) await throwHttpError(resp);
  const json = await resp.json();
  return Array.isArray(json.devices) ? json.devices : [];
}

/** A program with that name already exists and `overwrite` was not set
 *  (HTTP 409, UI-09). The caller asks the operator: Cancel / Rename / Replace. */
export class UploadConflictError extends Error {
  readonly filename: string;
  constructor(filename: string) {
    super(`A program named ${filename} already exists`);
    this.name = "UploadConflictError";
    this.filename = filename;
  }
}

/**
 * Upload a program. The gateway never replaces an existing file unless
 * `overwrite` is set; a name clash is a 409 surfaced as UploadConflictError.
 * `name` re-sends the same content under a different file name (Rename).
 */
export async function uploadFile(file: File, opts: { overwrite?: boolean; name?: string } = {}): Promise<UploadResponse> {
  const formData = new FormData();
  formData.append("file", file, opts.name ?? file.name);
  const url = `${getBaseUrl()}/upload${opts.overwrite ? "?overwrite=1" : ""}`;
  const resp = await fetch(url, {
    method: "POST",
    headers: { ...authHeaders(), ...connHeaders() },
    body: formData,
  });
  if (resp.status === 409) {
    let filename = opts.name ?? file.name;
    let reason: string | null = null;
    try {
      const body = await resp.json();
      if (typeof body?.detail?.filename === "string") filename = body.detail.filename;
      // not a name clash but a refusal (a macro has this name, package 5)
      if (body?.detail?.error === "refused" && typeof body.detail.reason === "string") reason = body.detail.reason;
    } catch { /* keep the requested name */ }
    if (reason) throw new HttpError(reason, 409);
    throw new UploadConflictError(filename);
  }
  if (!resp.ok) await throwHttpError(resp);
  return resp.json();
}


/** ---------- Macro files (package 5, stage B/C) ---------- */

export type MacroUnit = "length" | "feed" | "angle" | "rpm" | "time" | "count" | "none";

/** A macro's parameter, as the gateway parsed its header (the ONE parser). */
export interface MacroFileParam {
  n: number;
  key: string;
  label: string;
  unit: MacroUnit;
  default: number;
  min: number | null;
  max: number | null;
  integer: boolean;
}

export interface MacroFileNote { line: number; message: string }

/** One macro file: its metadata, the revision (sha256 of its bytes) a run and
 *  a save are bound to, and whether LinuxCNC will run exactly this file. */
export interface MacroFile {
  name: string;
  title: string | null;
  units: "mm" | "inch" | null;
  frame: "machine" | null;
  params: MacroFileParam[];
  description: string[];
  errors: MacroFileNote[];
  warnings: MacroFileNote[];
  revision: string;
  mtime: number;
  runnable: boolean;
  reason: string | null;
}

export interface MacroFolder {
  ok: boolean;
  dir: string | null;
  problems: string[];
  macros: MacroFile[];
}

/** What a refused macro write was refused for — the 409 body's `kind`
 *  (scripts/test_fixtures/macro_refusals.json): `conflict` the file on disk
 *  is not the base, `exists` the name is taken, `busy` a start is open or
 *  the interpreter runs, `taken` a program of the name, `outside` the name
 *  leads out of the folder; `refused` anything else. */
export type MacroRefusalKind = "conflict" | "exists" | "busy" | "taken" | "outside" | "refused";
const REFUSAL_KINDS: readonly string[] = ["conflict", "exists", "busy", "taken", "outside"];

/** A macro write the gateway refused (Codex R70 VP-I31): its kind, the file
 *  it concerns, and the revision on disk read under the gateway's lock —
 *  null when the file is gone, `undefined` when the answer did not say
 *  (never read as "deleted"). The caller lets the operator decide; nothing
 *  retries with the new base on its own (Codex VP69-03). */
export class MacroConflictError extends Error {
  readonly kind: MacroRefusalKind;
  readonly file: string | null;
  readonly revision: string | null | undefined;
  constructor(message: string, kind: MacroRefusalKind, revision: string | null | undefined, file: string | null) {
    super(message);
    this.name = "MacroConflictError";
    this.kind = kind;
    this.revision = revision;
    this.file = file;
  }
  get exists(): boolean { return this.kind === "exists"; }
}

async function macroResponse(resp: Response): Promise<any> {
  if (resp.status === 409) {
    let body: any = null;
    try { body = await resp.json(); } catch { /* status only */ }
    const d = body?.detail;
    if (d && typeof d === "object") {
      // `error: "exists"` without a kind: the no-replace publish lost a race
      const kind: MacroRefusalKind = d.error === "exists" ? "exists"
        : REFUSAL_KINDS.includes(d.kind) ? d.kind as MacroRefusalKind : "refused";
      const revision = !("revision" in d) ? undefined
        : typeof d.revision === "string" ? d.revision : d.revision === null ? null : undefined;
      throw new MacroConflictError(String(d.reason ?? (kind === "exists" ? `A macro named ${d.filename ?? ""} exists` : "Refused")),
        kind, revision, typeof d.name === "string" ? d.name : null);
    }
    throw new HttpError(typeof d === "string" ? d : "HTTP 409", 409);
  }
  if (!resp.ok) await throwHttpError(resp);
  return resp;
}

export async function listMacroFiles(signal?: AbortSignal): Promise<MacroFolder> {
  const resp = await fetch(`${getBaseUrl()}/macros`, { headers: authHeaders(), signal });
  if (!resp.ok) await throwHttpError(resp);
  return resp.json();
}

/** The macro's text and the revision of exactly these bytes. */
export async function readMacroFile(name: string, signal?: AbortSignal): Promise<{ text: string; revision: string }> {
  const resp = await fetch(`${getBaseUrl()}/macro?name=${encodeURIComponent(name)}`, { headers: authHeaders(), signal });
  if (!resp.ok) await throwHttpError(resp);
  return { text: await resp.text(), revision: resp.headers.get("X-Macro-Revision") ?? "" };
}

/** Save: `base` is the revision the editor started from, or "new". A
 *  RENAME saves under the new name with base "new" and names the old file
 *  and the revision the editor read (`rename`) — the gateway writes the new
 *  one and removes the old one in one step, or neither. */
export async function saveMacroFile(name: string, base: string, text: string,
                                    rename?: { from: string; base: string }): Promise<MacroFile> {
  const r = rename ? `&rename_from=${encodeURIComponent(rename.from)}&rename_base=${encodeURIComponent(rename.base)}` : "";
  const resp = await macroResponse(await fetch(
    `${getBaseUrl()}/macro?name=${encodeURIComponent(name)}&base=${encodeURIComponent(base)}${r}`, {
      method: "PUT", headers: { "Content-Type": "text/plain; charset=utf-8", ...authHeaders(), ...connHeaders() }, body: text }));
  return (await resp.json()).macro;
}

/** Import: creates only, or replaces exactly `replace` (a revision). */
export async function uploadMacroFile(file: File, replace?: string): Promise<MacroFile> {
  const form = new FormData();
  form.append("file", file, file.name);
  const q = replace ? `?replace=${encodeURIComponent(replace)}` : "";
  const resp = await macroResponse(await fetch(`${getBaseUrl()}/macro-upload${q}`, {
    method: "POST", headers: { ...authHeaders(), ...connHeaders() }, body: form }));
  return (await resp.json()).macro;
}

export async function deleteMacroFile(name: string, base: string): Promise<void> {
  await macroResponse(await fetch(
    `${getBaseUrl()}/macro?name=${encodeURIComponent(name)}&base=${encodeURIComponent(base)}`, {
      method: "DELETE", headers: { ...authHeaders(), ...connHeaders() } }));
}

/** The program file at `path` as it is on the disk (Program's Download). */
export async function fetchProgramFile(path: string): Promise<Blob> {
  const resp = await fetch(`${getBaseUrl()}/gcode?path=${encodeURIComponent(path)}`);
  if (!resp.ok) await throwHttpError(resp);
  return resp.blob();
}

/** The tool table FILE as LinuxCNC reads it, and its name (Tools' Download). */
export async function fetchToolTableFile(): Promise<{ name: string; data: Blob }> {
  const resp = await fetch(`${getBaseUrl()}/tool-table`, { headers: authHeaders() });
  if (!resp.ok) await throwHttpError(resp);
  return { name: resp.headers.get("X-File-Name") || "tool.tbl", data: await resp.blob() };
}

/** The camera stream's URL for one open (CAM: the open's own id names its
 *  booking at the gateway and in its status). */
export function cameraStreamUrl(openId: string): string {
  return `${getBaseUrl()}/camera/stream?viewer=${encodeURIComponent(openId)}`;
}

/** The camera's state and this open's own (`/camera/status?viewer=`): the
 *  parsed body of a 200 or of the 403 a camera switched off answers — null
 *  for anything else (a failed poll is no status). */
export async function fetchCameraStatus(openId: string, signal: AbortSignal): Promise<unknown> {
  const resp = await fetch(`${getBaseUrl()}/camera/status?viewer=${encodeURIComponent(openId)}`,
                           { signal, cache: "no-store" });
  if (!resp.ok && resp.status !== 403) return null;
  return resp.json();
}
