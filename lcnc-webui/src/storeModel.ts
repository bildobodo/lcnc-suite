// The settings store's rule for ONE section, as the random test of the save
// path plays against it (settings package 5a): a model of
// settings_store.SettingsStore._stale — held to the real store by the shared
// sequences of storeRule.cases.json (storeRule.test.ts, test_store_rule.py).
// Test support only; no page code imports it.
export const WRITES_KEPT = 32;

export type SaveResult<T> = { rev: number } | { stale: true; rev: number; data: T | undefined };

export class StoreModel<T> {
  rev = 0;
  data: T | undefined = undefined;
  private writes: { rev: number; writer: string | null }[] = [];
  private readonly strict: boolean;
  constructor(strict: boolean) { this.strict = strict; }

  private stale(base: number, writer: string | null): boolean {
    if (this.rev === base) return false;
    if (base > this.rev || this.strict) return true;
    if (!this.writes.length || this.writes[0]!.rev > base + 1) return true;
    return this.writes.some(w => w.rev > base && (writer === null || w.writer !== writer));
  }

  /** The whole section is replaced; `writer` null: an anonymous one. */
  save(writer: string | null, base: number, data: T): SaveResult<T> {
    if (this.stale(base, writer)) return { stale: true, rev: this.rev, data: this.data };
    this.rev++;
    this.data = data;
    this.writes.push({ rev: this.rev, writer });
    if (this.writes.length > WRITES_KEPT) this.writes.shift();
    return { rev: this.rev };
  }
}
