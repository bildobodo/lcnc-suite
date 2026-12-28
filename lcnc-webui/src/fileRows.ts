// The file browser's rows: what a search leaves, and in which order. Pure —
// FileBrowser.vue draws, the server lists (file_listing.py).
import type { FileEntry } from "./lcncApi";

export type FileSortKey = "name" | "date" | "size";
export interface FileSort { by: FileSortKey; up: boolean }
/** The newest first: the program just saved is the one looked for. */
export const FILE_SORT: FileSort = { by: "date", up: false };
export const FILE_SORT_KEYS: readonly { key: FileSortKey; label: string }[] = [
  { key: "name", label: "Name" }, { key: "date", label: "Date" }, { key: "size", label: "Size" }];

/** What the stored choice says; anything else is the default. */
export function fileSortOf(v: unknown): FileSort {
  const s = v as Partial<FileSort> | null | undefined;
  return s && FILE_SORT_KEYS.some(k => k.key === s.by) && typeof s.up === "boolean" ? { by: s.by!, up: s.up } : { ...FILE_SORT };
}
/** A press on a column's head: turns it round, or takes it the way it is
 *  mostly wanted — names from A, the newest and the largest first. */
export const pressedSort = (now: FileSort, by: FileSortKey): FileSort =>
  now.by === by ? { by, up: !now.up } : { by, up: by === "name" };

const names = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

/** Folders first, by name — a folder has neither a date nor a size here. */
export function sortedFiles(files: readonly FileEntry[], sort: FileSort): FileEntry[] {
  const value = (f: FileEntry) => (sort.by === "date" ? f.modified : f.size) ?? -Infinity;
  const name = (a: FileEntry, b: FileEntry) => names.compare(a.name, b.name) || names.compare(a.folder ?? "", b.folder ?? "");
  const up = sort.up ? 1 : -1;
  return [...files].sort((a, b) => {
    if (a.type !== b.type) return a.type === "directory" ? -1 : 1;
    if (a.type === "directory") return sort.by === "name" ? up * name(a, b) : name(a, b);
    if (sort.by === "name") return up * name(a, b);
    const [x, y] = [value(a), value(b)];
    return x === y ? name(a, b) : x < y ? -up : up;
  });
}
/** Every word of the search in the file's name or its folder's. */
export function matchingFiles(files: readonly FileEntry[], search: string): FileEntry[] {
  const words = search.toLowerCase().split(/\s+/).filter(Boolean);
  return files.filter(f => { const at = `${f.folder ?? ""}/${f.name}`.toLowerCase(); return words.every(w => at.includes(w)); });
}
