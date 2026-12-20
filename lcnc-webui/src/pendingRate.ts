/** A rate row's value handed to the machine and not yet echoed (speeds plan
 *  v5 S2, Q-S-2, Codex R719 MT719-04). The row shows `pending ?? status`:
 *  App's status watch overwrites the local value on every status change, so
 *  a second ± press right after the first would otherwise step from the OLD
 *  value the echo still shows.
 *
 *  - Only a value actually handed over (`send()` returned a req_id) becomes
 *    pending; a send that went nowhere leaves the status shown.
 *  - It ends at the FIRST ADOPTED status equal to it at the SHOWN resolution
 *    (whole percent) that was RECEIVED after the last hand-over — never
 *    "within half a step": half a rapid step is 12.5 points, and an old echo
 *    of 90 % would confirm a sent 100 % — or `PENDING_HOLD_MS` after the LAST
 *    value handed over for that row. A differing status before then may be
 *    the echo of the previous press and is ignored. Every adopted status is
 *    judged, also one whose number did not change (Codex R728 MT-I186: 100,
 *    − and + inside one interval, the next frame reads 100 again); a frame
 *    received BEFORE the last hand-over cannot be its echo (with 100 shown,
 *    95 then 100 handed over, a frame of 100 that arrived between them would
 *    confirm 100 and the later echo of 95 would show), and a status with no
 *    receipt stamp confirms nothing (the hold ends it). The receipt is the
 *    worker's, at its EARLIEST possible time on this page's clock
 *    (`receiptOnPage`, the two-way clock relation), so "after" never rests on
 *    the two contexts' clocks agreeing.
 *  - RECEIVED after is not SAMPLED after (Fable R729 F2): the gateway may
 *    have built a frame before the command took effect and sent it after the
 *    hand-over. With 100 shown, − then + (95, then 100 handed over), such a
 *    frame of 100 confirms 100; the echo of 95 then shows for a frame or two
 *    and a ± press there steps from 95. The end state is the machine's;
 *    telling the two apart would need the command's echo in the status.
 *  - Each hand-over is a new generation; an older timer never clears a newer
 *    value. A connection change drops it.
 *
 *  Pure: the caller owns the timer and passes the generation back. */
export const PENDING_HOLD_MS = 1000;

export interface PendingRate {
  /** The value handed over, in the row's shown unit (whole percent); null: none. */
  readonly value: number | null;
  /** Counts hand-overs and drops: a timer carries the one it was set for. */
  readonly gen: number;
  /** When the last value was handed over (the global clock, timeOrigin + now —
   *  the status receipts' clock); 0: never. */
  readonly at: number;
}

export const NO_PENDING: PendingRate = { value: null, gen: 0, at: 0 };

/** A value was handed over at `at` (global clock): it is the row's value until
 *  its echo or the hold. */
export function pendingSent(p: PendingRate, value: number, at: number): PendingRate {
  return { value, gen: p.gen + 1, at };
}

/** A status was ADOPTED (whole percent; null: not reported), received at `rx`
 *  (the oldest receipt folded into it; undefined: not stamped). Only an EQUAL
 *  value received after the last hand-over ends the pending one — an older
 *  echo in between changes nothing. */
export function pendingStatus(p: PendingRate, status: number | null, rx: number | undefined): PendingRate {
  return p.value != null && status != null && status === p.value && rx != null && rx > p.at
    ? { ...p, value: null } : p;
}

/** The hold of generation `gen` ran out: it ends only its own value. */
export function pendingExpired(p: PendingRate, gen: number): PendingRate {
  return p.value != null && p.gen === gen ? { ...p, value: null } : p;
}

/** The connection changed: nothing handed over before is pending any more. */
export function pendingDropped(p: PendingRate): PendingRate {
  return { value: null, gen: p.gen + 1, at: p.at };
}

/** What the row shows: the value handed over, else the status. */
export function shownRate(p: PendingRate, status: number | null): number | null {
  return p.value ?? status;
}
