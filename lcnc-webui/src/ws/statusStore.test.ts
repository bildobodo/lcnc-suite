// Unit tests for ws/statusStore.ts (A1.5) — the hardest extraction of the
// lcncWs split. Every behavior here is pinned BYTE-FOR-BYTE from the monolith,
// including the carry contracts that replaced ledger oddity F1.
//
// rAF in this suite is the testGlobals stub: setTimeout(cb, 16). Tests use
// fake timers and advance 16 ms to flush the status buffer deterministically.
import "../testGlobals";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { OPERATOR_DISPLAY, OPERATOR_ERROR, OPERATOR_TEXT } from "../lcnc";
import {
  clearAllMessages, clearBulkCarry, configWarning, dismissMessage, getTimingCsv,
  handleStatusError, handleStatusMessage, handleStatusStopped, statusStopped, latency, lcncError,
  markMessagesRead, mergeStatusPatch, messages, networkLatency, noteBulkData,
  noteFrameSample, noteHeartbeatSent, notePong, pushMessage,
  previewOrigin, previewRefresh, previewRefreshElapsedMs, previewRefreshLabel, previewRefreshPct, previewTableStale, previewToolBasis,
  runBasis,
  endPreviewBasisPending,
  readerStale, rebaseStatusDelta, resetOnClose, resetTimingStats, safetyChainIncomplete,
  safetyTrip, status, statusAdoptionOf, statusFresh, timingStats, unreadCount,
} from "./statusStore";

function flushRaf() {
  vi.advanceTimersByTime(16);
}

beforeEach(() => {
  vi.useFakeTimers();
  // Connection-scoped + per-test reset using only the public API.
  resetOnClose();
  clearBulkCarry();   // module-level and survives reconnect by design
  resetTimingStats();
  clearAllMessages();
  status.value = null;
  lcncError.value = null;
  safetyTrip.value = null;
  readerStale.value = false;
  safetyChainIncomplete.value = null;
  configWarning.value = null;
  previewRefresh.value = null;
});

afterEach(() => {
  // Drain any scheduled rAF flush BEFORE dropping the fake clock — tearing
  // down fake timers destroys pending callbacks but leaves the module's
  // private _flushScheduled flag true, deadlocking every later flush.
  vi.runAllTimers();
  vi.useRealTimers();
});

describe("status rAF batcher", () => {
  it("buffers the status and flushes once per rAF; only the latest wins", () => {
    handleStatusMessage({ type: "status", data: { n: 1 } });
    expect(status.value).toBeNull();              // buffered, not yet flushed
    handleStatusMessage({ type: "status", data: { n: 2 } });
    flushRaf();
    expect(status.value?.data).toEqual({ n: 2 }); // latest only — one reactive hit
    expect(lcncError.value).toBeNull();
  });

  it("an error ends with the ADOPTION of a status received after it (MT806-01)", () => {
    handleStatusMessage({ type: "status", data: { n: 1 } });
    handleStatusError({ error: "boom" });
    flushRaf();
    expect(status.value?.data, "the status from before it is adopted").toEqual({ n: 1 });
    expect(lcncError.value, "and ends nothing").toBe("boom");
    handleStatusMessage({ type: "status", data: { n: 2 } });
    expect(lcncError.value, "received, not shown").toBe("boom");
    flushRaf();
    expect(lcncError.value).toBeNull();
  });

  it("extracts gateway errors BEFORE the buffer so an overwrite cannot lose them", () => {
    handleStatusMessage({ type: "status", data: {}, errors: [[OPERATOR_ERROR, "first"]] });
    handleStatusMessage({ type: "status", data: {} });  // overwrites the pending buffer
    expect(messages.value.map(m => m.text)).toEqual(["first"]);
    expect(unreadCount.value).toBe(1);
  });
});

describe("the status is stored whatever its bookkeeping does (review F3)", () => {
  const PARTS: Array<[string, string]> = [["timing", "timing"], ["messages", "errors"], ["carried", "toolsetter_booking"],
    ["trip", "safety_trip"], ["preview", "preview_tool_basis"], ["records", "preview_origin"], ["flags", "preview_table_stale"],
    ["run_from_line", "rfl_spindle_open"], ["config", "config_warning"]];
  it.each(PARTS)("a throw in %s (%s) keeps neither the status nor the other parts", (part, field) => {
    const said = vi.spyOn(console, "error").mockImplementation(() => {});
    const msg: Record<string, unknown> = { type: "status", data: { n: 7 }, reader_stale: true };
    if (part !== "messages") msg.errors = [[OPERATOR_ERROR, "still said"]];
    Object.defineProperty(msg, field, { enumerable: true, configurable: true, get() { throw new Error(`broken ${field}`); } });
    handleStatusMessage(msg);
    flushRaf();
    expect(status.value?.data).toEqual({ n: 7 });
    expect(statusFresh.value).toBe(true);
    if (part !== "flags") expect(readerStale.value).toBe(true);
    if (part !== "messages") expect(messages.value.map(m => m.text)).toContain("still said");
    expect(said).toHaveBeenCalledWith(`[status] ${part}:`, expect.any(Error));
    said.mockRestore();
  });
  it("what could not be carried is unknown, never an old value as this frame's", () => {
    const said = vi.spyOn(console, "error").mockImplementation(() => {});
    handleStatusMessage({ type: "status", data: { tool_number: 5 }, tool_meta: { d: 1 }, toolsetter_booking: { ok: true }, probe_booking: { ok: true } });
    flushRaf();
    const bad: Record<string, unknown> = { type: "status", data: { tool_number: 5 } };
    let reads = 0;   // the block's first read breaks, the store's own work goes on
    Object.defineProperty(bad, "toolsetter_booking", { enumerable: true, configurable: true, get() { if (!reads++) throw new Error("broken"); return undefined; } });
    handleStatusMessage(bad);
    handleStatusMessage({ type: "status", data: { tool_number: 5 } });
    flushRaf();
    for (const k of ["tool_meta", "toolsetter_booking", "probe_booking"]) expect((status.value as any)?.[k], k).toBeUndefined();
    said.mockRestore();
  });
});

describe("the receipt of the frame that supplies a flush (Codex R742 Q742-1 (i))", () => {
  const adoption = () => statusAdoptionOf(status.value)!;

  it("the last frame's receipt on both clocks; the oldest page receipt stays the receipt", () => {
    handleStatusMessage({ type: "status", data: { n: 1 } }, 1000, 5000);
    handleStatusMessage({ type: "status", data: { n: 2 } }, 1500, 5500);
    flushRaf();
    expect(status.value?.data?.n, "the second frame supplies the data").toBe(2);
    expect(adoption().receipt, "the oldest receipt (page clock)").toBe(1000);
    expect(adoption().lastReceipt, "the supplying frame's receipt (worker clock)").toBe(5500);
    expect(adoption().lastReceiptPage, "the same on the page's clock").toBe(1500);
  });

  it("a supplying frame without a stamp names none — never an older frame's", () => {
    handleStatusMessage({ type: "status", data: { n: 1 } }, 1000, 5000);
    handleStatusMessage({ type: "status", data: { n: 2 } });
    flushRaf();
    expect(adoption().receipt).toBe(1000);
    expect(adoption().lastReceipt).toBeUndefined();
    expect(adoption().lastReceiptPage).toBeUndefined();
    // the worker's stamp without the page's relation: the gap's clock only
    handleStatusMessage({ type: "status", data: { n: 3 } }, undefined, 6000);
    flushRaf();
    expect(adoption().lastReceipt).toBe(6000);
    expect(adoption().lastReceiptPage).toBeUndefined();
  });

  it("reset at the flush and at the connection's end", () => {
    handleStatusMessage({ type: "status", data: { n: 1 } }, 1000, 5000);
    flushRaf();
    expect(adoption().lastReceipt).toBe(5000);
    // the next flush's frame without a stamp: not the last flush's
    handleStatusMessage({ type: "status", data: { n: 2 } });
    flushRaf();
    expect(adoption().lastReceipt).toBeUndefined();
    // a stamped frame still buffered when the connection ends is gone with it
    handleStatusMessage({ type: "status", data: { n: 3 } }, 2000, 7000);
    resetOnClose();
    handleStatusMessage({ type: "status", data: { n: 4 } });
    flushRaf();
    expect(status.value?.data?.n).toBe(4);
    expect(adoption().lastReceipt).toBeUndefined();
    expect(adoption().receipt).toBeUndefined();
  });
});

describe("status_delta rebase", () => {
  it("merges onto the PENDING (unflushed) status first", () => {
    handleStatusMessage({ type: "status", data: { x: 1, y: 1 } });  // still pending
    const delta: any = { type: "status_delta", data: { y: 2 } };
    rebaseStatusDelta(delta);
    expect(delta.type).toBe("status");
    expect(delta.data).toEqual({ x: 1, y: 2 });
  });

  it("falls back to the flushed status of THIS connection — without one the delta is not adopted", () => {
    handleStatusMessage({ type: "status", data: { a: 1 } });
    flushRaf();                                   // pending drained → flushed base
    const d1: any = { type: "status_delta", data: { b: 2 } };
    expect(rebaseStatusDelta(d1)).toBe(true);
    expect(d1.data).toEqual({ a: 1, b: 2 });

    resetOnClose();                               // a new connection: no base of its own (R506)
    const d2: any = { type: "status_delta", data: { z: 9 } };
    expect(rebaseStatusDelta(d2)).toBe(false);
    expect(d2.type).toBe("status_delta");
  });
});

// nostatus (central Abort, plan v2 §5; Codex R506): freshness is bound to the
// status the rAF ADOPTS, together with it — never to a frame's receipt.
describe("statusFresh", () => {
  it("turns true only when this connection's status is adopted, in the same step", () => {
    expect(statusFresh.value).toBe(false);
    handleStatusMessage({ type: "status", data: { is_enabled: true } });
    expect(statusFresh.value, "received is not adopted").toBe(false);
    flushRaf();
    expect(statusFresh.value).toBe(true);
    expect(status.value?.data).toEqual({ is_enabled: true });
  });

  it("a close before the old rAF: that status is never adopted, nothing is fresh", () => {
    handleStatusMessage({ type: "status", data: { n: "old" } });
    resetOnClose();
    flushRaf();
    expect(status.value).toBeNull();
    expect(statusFresh.value).toBe(false);
  });

  it("a reconnect: the old adopted status is no longer fresh until the new one is adopted", () => {
    handleStatusMessage({ type: "status", data: { is_enabled: true } });
    flushRaf();
    resetOnClose();
    expect(statusFresh.value).toBe(false);
    expect(status.value?.data, "the old object may stay — it is not fresh").toEqual({ is_enabled: true });
    const orphan: any = { type: "status_delta", data: { is_estop: true } };
    expect(rebaseStatusDelta(orphan), "never on the old connection's base").toBe(false);
    handleStatusMessage({ type: "status", data: { is_estop: true, is_enabled: false } });
    expect(statusFresh.value, "the new frame waits for its rAF").toBe(false);
    const d: any = { type: "status_delta", data: { interp_state: 1 } };
    expect(rebaseStatusDelta(d)).toBe(true);
    expect(d.data).toEqual({ is_estop: true, is_enabled: false, interp_state: 1 });
    handleStatusMessage(d);
    flushRaf();
    expect(statusFresh.value).toBe(true);
    expect(status.value?.data).toEqual({ is_estop: true, is_enabled: false, interp_state: 1 });
  });

  it("a status error, a clients patch or a bulk value never makes a status fresh", () => {
    handleStatusError({ error: "LinuxCNC not connected", clients: [{ ip: "x", armed: false }] });
    mergeStatusPatch({ clients: [] });
    noteBulkData("surface_points", 1, []);
    expect(status.value).not.toBeNull();
    expect(statusFresh.value).toBe(false);
  });
});

describe("tool_meta one-shot carry", () => {
  it("re-attaches tool_meta when a later same-tool status would have dropped it", () => {
    handleStatusMessage({ type: "status", data: { tool_number: 3 }, tool_meta: { d: 6.35 } });
    // Second status for the SAME tool arrives without tool_meta before flush.
    handleStatusMessage({ type: "status", data: { tool_number: 3 } });
    flushRaf();
    expect(status.value?.tool_meta).toEqual({ d: 6.35 });
  });

  it("does not leak tool_meta onto a different tool", () => {
    handleStatusMessage({ type: "status", data: { tool_number: 3 }, tool_meta: { d: 6.35 } });
    handleStatusMessage({ type: "status", data: { tool_number: 4 } });
    flushRaf();
    expect(status.value?.tool_meta).toBeUndefined();
  });
});

describe("safety_trip / reader_stale / config_warning sync", () => {
  it("safety_trip keeps object identity while the reason is unchanged (P4.3)", () => {
    handleStatusMessage({ type: "status", data: {}, safety_trip: { reason: "hb" } });
    const first = safetyTrip.value;
    expect(first).toEqual({ reason: "hb" });
    handleStatusMessage({ type: "status", data: {}, safety_trip: { reason: "hb" } });
    expect(safetyTrip.value).toBe(first);          // SAME object — no watcher storm
    handleStatusMessage({ type: "status", data: {}, safety_trip: { reason: "estop" } });
    expect(safetyTrip.value).toEqual({ reason: "estop" });
    handleStatusMessage({ type: "status", data: {} });
    expect(safetyTrip.value).toBeNull();           // absence = no trip
  });

  it("reader_stale mirrors the flag; config_warning latches value-compared", () => {
    handleStatusMessage({ type: "status", data: {}, reader_stale: true });
    expect(readerStale.value).toBe(true);
    handleStatusMessage({ type: "status", data: {} });
    expect(readerStale.value).toBe(false);

    handleStatusMessage({ type: "status", data: {}, config_warning: { reason: "units", units: true } });
    const cw = configWarning.value;
    handleStatusMessage({ type: "status", data: {}, config_warning: { reason: "units", units: true } });
    expect(configWarning.value).toBe(cw);          // unchanged → same object
    handleStatusMessage({ type: "status", data: {} });
    expect(configWarning.value).toBeNull();
  });

  it("rfl_spindle_open is one plain message per rise — not per frame, not again after a reconnect", () => {
    const open = { type: "status", data: {}, rfl_spindle_open: { direction: 1, speed: 1000 } };
    const said = () => messages.value.filter(m => m.text === "Run from line: the spindle may still be running — check it").map(m => m.kind);
    handleStatusMessage({ type: "status", data: {} });
    expect(said()).toEqual([]);
    const unread = unreadCount.value;
    handleStatusMessage(open);
    handleStatusMessage(open);
    resetOnClose();
    handleStatusMessage(open);
    expect(said()).toEqual([OPERATOR_DISPLAY]);
    expect(unreadCount.value).toBe(unread + 1);
    handleStatusMessage({ type: "status", data: {} });
    handleStatusMessage(open);
    expect(said()).toEqual([OPERATOR_DISPLAY, OPERATOR_DISPLAY]);
    handleStatusMessage({ type: "status", data: {} });
  });

  it("safety_chain_incomplete mirrors the reason string; absence clears", () => {
    handleStatusMessage({ type: "status", data: {}, safety_chain_incomplete: "watchdog down" });
    expect(safetyChainIncomplete.value).toBe("watchdog down");
    handleStatusMessage({ type: "status", data: {}, safety_chain_incomplete: "watchdog down" });
    expect(safetyChainIncomplete.value).toBe("watchdog down");
    handleStatusMessage({ type: "status", data: {} });
    expect(safetyChainIncomplete.value).toBeNull();
  });
});

describe("preview_refresh sync (re-parse in flight)", () => {
  const PR = { reason: "wcsoff:G54:x", file: "big.ngc", expected_ms: 30000, started_ms: 1000, queued: false, superseded: 1 };

  it("mirrors the field while present, keeps identity for the same parse, clears on absence", () => {
    handleStatusMessage({ type: "status", data: {}, preview_refresh: PR });
    const first = previewRefresh.value;
    expect(first).toMatchObject({ reason: "wcsoff:G54:x", file: "big.ngc", expected_ms: 30000, queued: false, superseded: 1 });
    expect(typeof first!.seenAt).toBe("number");
    handleStatusMessage({ type: "status", data: {}, preview_refresh: PR });
    expect(previewRefresh.value).toBe(first);       // same parse, same object — no watcher storm
    handleStatusMessage({ type: "status", data: {}, preview_refresh: { ...PR, queued: true } });
    expect(previewRefresh.value).not.toBe(first);
    expect(previewRefresh.value!.queued).toBe(true);
    expect(previewRefresh.value!.seenAt).toBe(first!.seenAt);   // still the same parse: elapsed keeps counting
    handleStatusMessage({ type: "status", data: {}, preview_refresh: { ...PR, started_ms: 2000, reason: "rotary:A" } });
    expect(previewRefresh.value!.reason).toBe("rotary:A");
    handleStatusMessage({ type: "status", data: {} });
    expect(previewRefresh.value).toBeNull();
    expect(previewRefreshElapsedMs.value).toBe(0);
  });

  it("a changed basis keeps the preview refreshing until the view applied it (R58 VP-I23)", async () => {
    const { endPreviewBasisPending, previewBasisPending } = await import("./statusStore");
    handleStatusMessage({ type: "status", data: {}, preview_refresh:
      { reason: "tool_offset", file: "/q.ngc", expected_ms: 4000, started_ms: 77, queued: false, superseded: 0 } });
    const seen = previewRefresh.value!.seenAt;
    // the gateway's check ended with a verified basis; the decode is out
    handleStatusMessage({ type: "status", data: {},
      preview_tool_basis: { file: "/q.ngc", version: 9, xyz: [0, 0, 20] } });
    expect(previewBasisPending.value).toBe(true);
    expect(previewRefresh.value).toMatchObject({ reason: "tool_offset", file: "/q.ngc" });
    expect(previewRefresh.value!.seenAt, "the same check, the same clock").toBe(seen);
    handleStatusMessage({ type: "status", data: {}, preview_tool_basis: { file: "/q.ngc", version: 9, xyz: [0, 0, 20] } });
    expect(previewRefresh.value, "still pending on the next frame").not.toBeNull();
    endPreviewBasisPending();
    expect(previewRefresh.value).toBeNull();
    // ending a pending basis never ends the GATEWAY's own refresh
    handleStatusMessage({ type: "status", data: {}, preview_tool_basis: { file: "/q.ngc", version: 9, xyz: [0, 0, 30] },
      preview_refresh: { reason: "file", file: "/q.ngc", expected_ms: 1, started_ms: 88, queued: false, superseded: 0 } });
    endPreviewBasisPending();
    expect(previewRefresh.value?.reason).toBe("file");
    // the basis gone is a change too (back to the payload's own start)
    handleStatusMessage({ type: "status", data: {} });
    expect(previewBasisPending.value).toBe(true);
    endPreviewBasisPending();
    expect(previewRefresh.value).toBeNull();
  });

  it("mirrors preview_tool_basis, same object for the same basis (VP-I20)", () => {
    handleStatusMessage({ type: "status", data: {},
      preview_tool_basis: { file: "/p.ngc", version: 7, xyz: [0, 0, 65.0562], mode: 430 } });
    const first = previewToolBasis.value;
    expect(first).toEqual({ file: "/p.ngc", version: 7, xyz: [0, 0, 65.0562] });
    handleStatusMessage({ type: "status", data: {},
      preview_tool_basis: { file: "/p.ngc", version: 7, xyz: [0, 0, 65.0562], mode: 430 } });
    expect(previewToolBasis.value).toBe(first);
    handleStatusMessage({ type: "status", data: {},
      preview_tool_basis: { file: "/p.ngc", version: 8, xyz: [0, 0, 65.0562] } });
    expect(previewToolBasis.value?.version).toBe(8);
    handleStatusMessage({ type: "status", data: {}, preview_tool_basis: { file: "/p.ngc", version: 8, xyz: [1] } });
    expect(previewToolBasis.value, "malformed = absent").toBeNull();
    handleStatusMessage({ type: "status", data: {} });
    expect(previewToolBasis.value).toBeNull();
    endPreviewBasisPending();     // no bulkData here to apply the changes
    expect(previewRefresh.value).toBeNull();
  });

  it("mirrors preview_table_stale while the gateway marks it, same object for the same mark (Codex R41 MR-I04)", () => {
    handleStatusMessage({ type: "status", data: {}, preview_table_stale: { reason: "table_mtime", why: "unsupported" } });
    const first = previewTableStale.value;
    expect(first).toEqual({ reason: "table_mtime", why: "unsupported" });
    handleStatusMessage({ type: "status", data: {}, preview_table_stale: { reason: "table_mtime", why: "unsupported" } });
    expect(previewTableStale.value).toBe(first);
    handleStatusMessage({ type: "status", data: {} });
    expect(previewTableStale.value).toBeNull();
  });

  it("mirrors preview_origin and run_basis, the same object while the value stands (plan „Prüfung im Lauf“ 1a/1b)", () => {
    const origin = { version: 3, file: "/p.ngc", source: "s", reason: "file", pinned: false, for_run: null,
      table: { mtime: 5, rows: "r" }, tool_basis_rev: 1, tool_basis_rev_now: 1 };
    const rb = { run_id: 2, state: "sent", file: "/p.ngc", source: "s", version: 3, ctx_digest: "d",
      tool_basis_rev: 1, start: null, start_line: 0, verified: false, why: "x" };
    handleStatusMessage({ type: "status", data: {}, preview_origin: origin, run_basis: rb });
    const o1 = previewOrigin.value, r1 = runBasis.value;
    expect(o1?.version).toBe(3);
    expect(r1?.runId).toBe(2);
    expect(r1?.startLine).toBe(0);
    handleStatusMessage({ type: "status", data: {}, preview_origin: { ...origin }, run_basis: { ...rb } });
    expect(previewOrigin.value).toBe(o1);
    expect(runBasis.value).toBe(r1);
    handleStatusMessage({ type: "status", data: {}, preview_origin: { ...origin, tool_basis_rev_now: 2 },
      run_basis: { ...rb, state: "unsent" } });
    expect(previewOrigin.value?.toolBasisRevNow).toBe(2);
    expect(runBasis.value?.state).toBe("unsent");
    handleStatusMessage({ type: "status", data: {} });
    expect(previewOrigin.value).toBeNull();
    expect(runBasis.value).toBeNull();
  });

  it("previewRefreshPct: elapsed over expected, capped at 97 % (only the publish completes it), 0 without an expectation", () => {
    handleStatusMessage({ type: "status", data: {}, preview_refresh: PR });
    previewRefreshElapsedMs.value = 15000;
    expect(previewRefreshPct.value).toBeCloseTo(50, 6);
    previewRefreshElapsedMs.value = 60000;
    expect(previewRefreshPct.value).toBe(97);
    handleStatusMessage({ type: "status", data: {}, preview_refresh: { ...PR, started_ms: 3000, expected_ms: null } });
    previewRefreshElapsedMs.value = 15000;
    expect(previewRefreshPct.value).toBe(0);
    handleStatusMessage({ type: "status", data: {} });
    expect(previewRefreshPct.value).toBe(0);
  });

  it("ticks the elapsed clock locally while a parse runs and stops when it lands", () => {
    handleStatusMessage({ type: "status", data: {}, preview_refresh: PR });
    vi.advanceTimersByTime(1100);
    expect(previewRefreshElapsedMs.value).toBeGreaterThan(0);
    handleStatusMessage({ type: "status", data: {} });
    vi.advanceTimersByTime(600);
    expect(previewRefreshElapsedMs.value).toBe(0);
  });

  it("labels the gateway's edge names for the operator", () => {
    expect(previewRefreshLabel("wcsoff:G54:x")).toBe("touch-off (G54 X)");
    expect(previewRefreshLabel("wcsoff:g92:z")).toBe("touch-off (g92 Z)");
    expect(previewRefreshLabel("rotary:AC")).toBe("rotary pose (AC)");
    expect(previewRefreshLabel("discarded:mdi")).toBe("inputs written during the last parse");
    expect(previewRefreshLabel("kins:type")).toBe("kinematics mode change");
    expect(previewRefreshLabel("kins:frame")).toBe("plane change");
    expect(previewRefreshLabel("tlo:3")).toBe("tool length change");
    expect(previewRefreshLabel("table_mtime")).toBe("tool table change");
    expect(previewRefreshLabel("table_row")).toBe("tool table change");
    expect(previewRefreshLabel("tool_offset")).toBe("tool offset changed — checking");
    expect(previewRefreshLabel("start_unknown")).toBe("start tool offset");
    expect(previewRefreshLabel("tool_loaded")).toBe("tool change");
    expect(previewRefreshLabel("midrun:table_mtime")).toBe("tool measured (program running)");
    expect(previewRefreshLabel("file")).toBe("program load");
    expect(previewRefreshLabel("reparse")).toBe("operator reparse");
    expect(previewRefreshLabel("schema")).toBe("suite upgrade");
    expect(previewRefreshLabel(null)).toBe("machine state change");
  });
});

describe("rfl_status messages", () => {
  it("dedupes by ts; failures count unread, progress lines do not", () => {
    const rfl = { phase: "measuring", ts: 100 };
    handleStatusMessage({ type: "status", data: {}, rfl_status: rfl });
    handleStatusMessage({ type: "status", data: {}, rfl_status: rfl });  // same ts → ignored
    expect(messages.value).toHaveLength(1);
    expect(messages.value[0]!.kind).toBe(OPERATOR_DISPLAY);
    expect(unreadCount.value).toBe(0);             // progress: no unread badge

    handleStatusMessage({ type: "status", data: {}, rfl_status: { phase: "safe_z", ts: 101, ok: false, error: "probe open" } });
    expect(messages.value).toHaveLength(2);
    expect(messages.value[1]!.kind).toBe(OPERATOR_ERROR);
    expect(messages.value[1]!.text).toContain("probe open");
    expect(unreadCount.value).toBe(1);
  });
});

describe("RTT anchors (function-call crossing only)", () => {
  it("a status WITHOUT timing must not consume the anchor; one WITH timing does", () => {
    // The anchor guard is `> 0` — advance the fake clock so performance.now()
    // is non-zero when the anchor is set.
    vi.advanceTimersByTime(100);
    noteHeartbeatSent();
    handleStatusMessage({ type: "status", data: {} });          // plain status first
    expect(latency.value).toBeNull();                            // anchor intact
    handleStatusMessage({ type: "status", data: {}, timing: { server_ms: 2 } });
    expect(latency.value).not.toBeNull();                        // consumed now
    const first = latency.value;
    handleStatusMessage({ type: "status", data: {}, timing: { server_ms: 2 } });
    expect(latency.value).toBe(first);                           // anchor spent — no rewrite
  });

  it("pong consumes the heartbeat anchor once", () => {
    vi.advanceTimersByTime(100);
    noteHeartbeatSent();
    notePong();
    expect(networkLatency.value).not.toBeNull();
    const v = networkLatency.value;
    notePong();                                                  // anchor spent
    expect(networkLatency.value).toBe(v);
  });

  it("resetOnClose nulls the readouts and burns the anchors", () => {
    noteHeartbeatSent();
    resetOnClose();
    expect(latency.value).toBeNull();
    expect(networkLatency.value).toBeNull();
    notePong();                                                  // burned anchor → no-op
    expect(networkLatency.value).toBeNull();
  });
});

describe("mergeStatusPatch", () => {
  it("patches the current status object", () => {
    handleStatusMessage({ type: "status", data: { a: 1 } });
    flushRaf();
    mergeStatusPatch({ clients: [{ ip: "1.1.1.1", armed: false }] });
    expect(status.value?.clients).toEqual([{ ip: "1.1.1.1", armed: false }]);
    expect(status.value?.data).toEqual({ a: 1 });                // rest preserved
  });

  it("is only safe for fields the server re-sends every frame", () => {
    // The next full status replaces the whole object, so anything patched in
    // and NOT re-sent is gone. `clients` self-heals because the gateway puts
    // it on every envelope; HTTP-fetched bulk data does not, which is why it
    // uses noteBulkData instead (see below).
    mergeStatusPatch({ surface_points: [[1, 2, 3]] as any });
    expect(status.value?.surface_points).toEqual([[1, 2, 3]]);
    handleStatusMessage({ type: "status", data: { b: 2 } });
    flushRaf();
    expect(status.value?.surface_points).toBeUndefined();
  });

  it("noteBulkData survives arbitrarily many status frames (F1 fixed)", () => {
    const pts = [[1, 2, 3]] as any;
    noteBulkData("surface_points", 7, pts);
    for (let i = 0; i < 5; i++) {
      handleStatusMessage({ type: "status", data: { tick: i } });
      flushRaf();
      expect(status.value?.surface_points, `frame ${i}`).toEqual([[1, 2, 3]]);
    }
    expect(status.value?.bulk_versions?.surface_points).toBe(7);
  });

  it("a fetch resolving AFTER its status frame was buffered is not overwritten", () => {
    // The narrow version of the same wipe: the frame is already in the rAF
    // buffer when the HTTP fetch lands, so the carry must be re-applied at
    // flush time, not only on arrival.
    handleStatusMessage({ type: "status", data: { n: 1 } });   // buffered
    noteBulkData("surface_points", 4, [[4, 4, 4]] as any);      // fetch resolves
    flushRaf();
    expect(status.value?.surface_points).toEqual([[4, 4, 4]]);
  });

  it("carries the SAME array reference, not a copy", () => {
    // Consumers watch these by identity; a fresh array per tick would rebuild
    // the surface InstancedMesh ~30 times a second.
    const pts = [[1, 2, 3]] as any;
    noteBulkData("surface_points", 1, pts);
    handleStatusMessage({ type: "status", data: {} });
    flushRaf();
    const a = status.value?.surface_points;
    handleStatusMessage({ type: "status", data: {} });
    flushRaf();
    expect(status.value?.surface_points).toBe(a);
    expect(a).toBe(pts);
  });

  it("a newer version replaces the carried value and bumps the version", () => {
    noteBulkData("surface_points", 1, [[1, 1, 1]] as any);
    noteBulkData("surface_points", 2, [[9, 9, 9]] as any);
    handleStatusMessage({ type: "status", data: {} });
    flushRaf();
    expect(status.value?.surface_points).toEqual([[9, 9, 9]]);
    expect(status.value?.bulk_versions?.surface_points).toBe(2);
  });

  it("an EMPTY result is carried too, so a cleared map can clear the display", () => {
    noteBulkData("surface_points", 1, [[1, 1, 1]] as any);
    noteBulkData("surface_points", 2, [] as any);
    handleStatusMessage({ type: "status", data: {} });
    flushRaf();
    expect(status.value?.surface_points).toEqual([]);
    expect(status.value?.bulk_versions?.surface_points).toBe(2);
  });

  it("a server-sent field of the same name still wins", () => {
    noteBulkData("surface_points", 1, [[1, 1, 1]] as any);
    handleStatusMessage({ type: "status", data: {}, surface_points: [[5, 5, 5]] });
    flushRaf();
    expect(status.value?.surface_points).toEqual([[5, 5, 5]]);
  });

  it("survives a reconnect — the map on screen did not stop being true", () => {
    noteBulkData("comp_grid", 3, { x: [1], y: [1], zi: [[0]], method: 2 } as any);
    resetOnClose();
    handleStatusMessage({ type: "status", data: {} });
    flushRaf();
    expect(status.value?.comp_grid).toBeTruthy();
  });

  it("a stopped status is named until one is adopted again, or the connection ends", () => {
    const stopped = { type: "status_stopped", part: "poll_and_serialize", why: "no answer" };
    handleStatusStopped(stopped);
    expect(statusStopped.value).toEqual({ part: "poll_and_serialize", why: "no answer", at: null });
    handleStatusMessage({ type: "status", data: {} });
    expect(statusStopped.value, "received is not shown yet").not.toBeNull();
    flushRaf();
    expect(statusStopped.value).toBeNull();
    handleStatusStopped(stopped);
    resetOnClose();
    expect(statusStopped.value).toBeNull();
  });

  it("a status published before the standstill does not end its line, whenever it is received or adopted", () => {
    const frame = (t_pub: number) => ({ type: "status", data: {}, trip_basis: { t_pub } });
    const shown = () => statusStopped.value?.part ?? null;
    handleStatusMessage(frame(100));             // buffered here before the word came
    handleStatusStopped({ part: "read_errors", why: "no answer", at: 100 });
    flushRaf();
    expect(shown(), "received before").toBe("read_errors");
    handleStatusMessage(frame(99.9));            // held up in the gateway's send
    flushRaf();
    expect(shown(), "sent after, published before").toBe("read_errors");
    handleStatusMessage({ type: "status", data: {} });
    flushRaf();
    expect(shown(), "no time to prove it by").toBe("read_errors");
    handleStatusMessage(frame(100.1));
    flushRaf();
    expect(shown()).toBeNull();
  });

  it("status_error surfaces the error and patches the clients list in", () => {
    handleStatusError({ type: "status_error", error: "stat read failed", clients: [{ ip: "1.2.3.4", armed: false }] });
    expect(lcncError.value).toBe("stat read failed");
    expect(status.value?.clients).toEqual([{ ip: "1.2.3.4", armed: false }]);
    handleStatusError({ type: "status_error", error: "again" });  // no clients field
    expect(status.value?.clients).toEqual([{ ip: "1.2.3.4", armed: false }]);
  });
});

describe("a safety trip in the message center (operator Q323-1, Codex R323)", () => {
  const trip = (id: string) => ({ type: "status", data: {}, safety_trip: { reason: "hal_heartbeat_timeout", id } });
  const acked = (id: string) => ({ type: "status", data: {}, safety_trip_acked: { id } });
  const entries = () => messages.value.map(m => [m.kind, m.text, m.event, !!m.quiet, !!m.uncounted]);
  const TRIPPED = "Safety trip — gateway heartbeat to HAL watchdog lost";

  it("one entry per trip and one per confirmed acknowledgement, whatever the frames repeat", () => {
    for (let i = 0; i < 5; i++) handleStatusMessage(trip("e1-1"));
    expect(safetyTrip.value).toEqual({ reason: "hal_heartbeat_timeout", id: "e1-1" });
    expect(entries()).toEqual([[OPERATOR_ERROR, TRIPPED, "safety-trip:e1-1", true, true]]);
    // a frame without the trip and without an acknowledgement — a restarted
    // gateway, say — is no acknowledgement
    handleStatusMessage({ type: "status", data: {} });
    expect(safetyTrip.value).toBeNull();
    expect(messages.value).toHaveLength(1);
    for (let i = 0; i < 5; i++) handleStatusMessage(acked("e1-1"));
    expect(entries()).toEqual([[OPERATOR_ERROR, TRIPPED, "safety-trip:e1-1", true, true],
                               [OPERATOR_TEXT, "Safety trip acknowledged", "safety-trip-ack:e1-1", true, true]]);
    expect(unreadCount.value).toBe(0);
    // the next trip is a new event; the old acknowledgement riding along adds nothing
    handleStatusMessage({ ...trip("e1-2"), safety_trip_acked: { id: "e1-1" } });
    expect(messages.value.map(m => m.event)).toEqual(["safety-trip:e1-1", "safety-trip-ack:e1-1", "safety-trip:e1-2"]);
  });

  it("an acknowledgement of a trip this tab did not record is not recorded", () => {
    handleStatusMessage(acked("e2-7"));
    expect(messages.value).toEqual([]);
  });

  it("a cleared history in this page records the same trip no second time", () => {
    handleStatusMessage(trip("e3-1"));
    clearAllMessages();
    handleStatusMessage(trip("e3-1"));
    expect(messages.value).toEqual([]);
  });

  it("a reload finds the events in the history and records none twice", async () => {
    handleStatusMessage(trip("e4-1"));
    vi.resetModules();
    const fresh = await import("./statusStore");
    fresh.handleStatusMessage(trip("e4-1"));
    fresh.handleStatusMessage(acked("e4-1"));
    fresh.handleStatusMessage(acked("e4-1"));
    expect(fresh.messages.value.map(m => m.event)).toEqual(["safety-trip:e4-1", "safety-trip-ack:e4-1"]);
    fresh.clearAllMessages();
  });

  it("a trip without an id (an older gateway) is recorded where this page saw it begin", () => {
    handleStatusMessage({ type: "status", data: {}, safety_trip: { reason: "hb" } });
    handleStatusMessage({ type: "status", data: {}, safety_trip: { reason: "hb" } });
    handleStatusMessage({ type: "status", data: {} });
    handleStatusMessage({ type: "status", data: {}, safety_trip: { reason: "hb" } });
    expect(messages.value.map(m => [m.text, m.event])).toEqual([["Safety trip — hb", undefined], ["Safety trip — hb", undefined]]);
  });
});

describe("message center", () => {
  it("push/dismiss/clear/markRead drive the refs and persist to localStorage", () => {
    pushMessage(OPERATOR_ERROR, "one");
    pushMessage(OPERATOR_DISPLAY, "two", "status");
    expect(messages.value.map(m => m.text)).toEqual(["one", "two"]);
    expect(unreadCount.value).toBe(1);
    expect(JSON.parse(localStorage.getItem("lcnc-messages")!)).toHaveLength(2);
    // "log" (design wave D1): a quiet protocol entry — kept, uncounted, and
    // marked so the status line never takes it over.
    pushMessage(OPERATOR_DISPLAY, "three", "log");
    expect(unreadCount.value).toBe(1);
    expect(messages.value.map(m => [m.text, !!m.quiet])).toEqual([["one", false], ["two", false], ["three", true]]);
    dismissMessage(messages.value[2]!.id);

    markMessagesRead();
    expect(unreadCount.value).toBe(0);
    dismissMessage(messages.value[0]!.id);
    expect(messages.value.map(m => m.text)).toEqual(["two"]);
    clearAllMessages();
    expect(messages.value).toEqual([]);
    expect(JSON.parse(localStorage.getItem("lcnc-messages")!)).toEqual([]);
  });
});

describe("message center restore (implementation review UI-DI03)", () => {
  it("a reload counts only what was counted: log and status entries stay uncounted, notify entries count", async () => {
    pushMessage(OPERATOR_ERROR, "counted");
    pushMessage(OPERATOR_DISPLAY, "progress", "status");
    pushMessage(OPERATOR_DISPLAY, "Saved A.ngc", "log");
    const persisted = localStorage.getItem("lcnc-messages")!;
    // A "log" entry persisted before the `uncounted` flag carried only `quiet`.
    const legacy = JSON.parse(persisted);
    legacy.push({ id: 99, kind: OPERATOR_DISPLAY, text: "old quiet", ts: 1, quiet: true });
    localStorage.setItem("lcnc-messages", JSON.stringify(legacy));
    vi.resetModules();
    const fresh = await import("./statusStore");
    expect(fresh.messages.value.map(m => m.text)).toEqual(["counted", "progress", "Saved A.ngc", "old quiet"]);
    expect(fresh.unreadCount.value).toBe(1);
    fresh.clearAllMessages();
    clearAllMessages();
  });

  it("what was read stays read across a reload; what came after it counts (the mill, 2027-01-02)", async () => {
    pushMessage(OPERATOR_ERROR, "seen");
    handleStatusMessage({ type: "status", data: {}, errors: [[OPERATOR_ERROR, "seen too"]] });
    const list = messages.value;
    markMessagesRead();
    expect(messages.value).toBe(list);          // no new list: nothing that watches it takes it for a message
    pushMessage(OPERATOR_ERROR, "new");
    vi.resetModules();
    const fresh = await import("./statusStore");
    expect(fresh.messages.value.map(m => m.text)).toEqual(["seen", "seen too", "new"]);
    expect(fresh.unreadCount.value).toBe(1);
    fresh.clearAllMessages();
    clearAllMessages();
  });
});

describe("timing stats", () => {
  it("timing-bearing statuses recompute stats; CSV includes frame samples", () => {
    noteFrameSample("ws_bytes", 512);
    noteFrameSample("decode", 1.5);
    expect(timingStats.value).toBeNull();          // frame samples alone don't recompute
    handleStatusMessage({ type: "status", data: {}, timing: { server_ms: 3, cycle_ms: 33 } });
    expect(timingStats.value).not.toBeNull();
    expect(timingStats.value!.cycle.last).toBe(33);
    const csv = getTimingCsv();
    expect(csv.split("\n")[0]).toContain("ws_bytes");
    expect(csv).toContain("512");
    resetTimingStats();
    expect(timingStats.value).toBeNull();
  });
});

describe("the calibration record, its candidate and the probe booking (P5)", () => {
  const frame = (extra: Record<string, unknown>) => {
    handleStatusMessage({ type: "status", data: { tool_number: 1 }, ...extra });
    flushRaf();
    return status.value!;
  };
  it("are carried across frames that do not repeat them, each on its own", () => {
    frame({ probe_calibration: { value: 0.2, unit: "mm" }, cal_candidate: { run: 1 }, probe_booking: { version: 1, keys: {} } });
    const st = frame({ cal_candidate: { run: 2 } });
    expect(st.probe_calibration).toEqual({ value: 0.2, unit: "mm" });
    expect((st.cal_candidate as { run: number }).run).toBe(2);
    expect(frame({}).probe_booking).toEqual({ version: 1, keys: {} });
  });
  it("a candidate that ended is null, not the last one", () => {
    frame({ cal_candidate: { run: 1 } });
    expect(frame({ cal_candidate: null }).cal_candidate).toBeNull();
    expect(frame({}).cal_candidate).toBeNull();
  });
  it("belong to their connection", () => {
    frame({ probe_calibration: { value: 0.2, unit: "mm" }, cal_candidate: { run: 1 } });
    resetOnClose();
    const st = frame({});
    expect([st.probe_calibration ?? null, st.cal_candidate ?? null]).toEqual([null, null]);
  });
});

describe("the toolsetter booking (P2, Codex R308–R309 FI308-04)", () => {
  const booking = { version: 3, keys: { "3102": { value: -179, origin: "applied" } } };
  it("is carried across frames that do not repeat it", () => {
    handleStatusMessage({ type: "status", data: { tool_number: 1 }, toolsetter_booking: booking });
    flushRaf();
    expect(status.value?.toolsetter_booking).toEqual(booking);
    handleStatusMessage({ type: "status", data: { tool_number: 1 } });
    flushRaf();
    expect(status.value?.toolsetter_booking).toEqual(booking);
  });
  it("belongs to its connection — a new one shows none until its own arrives", () => {
    handleStatusMessage({ type: "status", data: { tool_number: 1 }, toolsetter_booking: booking });
    flushRaf();
    resetOnClose();
    handleStatusMessage({ type: "status", data: { tool_number: 1 } });
    flushRaf();
    expect(status.value?.toolsetter_booking ?? null).toBeNull();
  });
});

// The collision start admission (plan checks v3 §2, Codex R516 rest B): it
// opens only in the flush that ADOPTS a status recorded for this connection
// and this visibility epoch — never an old frame flushed at a show, a frame
// of a closed connection, a client-list patch or a hidden page.
describe("the collision start admission", () => {
  async function store() {
    vi.resetModules();
    const m = await import("./statusStore");
    m.noteConnectionEdge();                 // a connection opens
    const opened: number[] = [];
    m.onStartAdmission(() => opened.push(m.currentVisEpoch()));
    return { m, opened };
  }
  const frame = (epoch: number | null | undefined, data: Record<string, unknown> = {}) =>
    ({ type: "status", data, ...(epoch !== undefined ? { vis_epoch: epoch } : {}) });

  it("opens ONCE in the flush that adopts a status of its epoch, after the status is the store's", async () => {
    const { m, opened } = await store();
    const e = m.noteVisibility(false);
    m.handleStatusMessage(frame(e, { n: 1 }));
    expect(m.startAdmitted(), "not before the flush").toBe(false);
    let seen: unknown = null;
    m.onStartAdmission(() => { seen = m.status.value?.data; });
    flushRaf();
    expect(m.startAdmitted()).toBe(true);
    expect(opened).toEqual([e]);
    expect(seen, "the listener sees the adopted status").toEqual({ n: 1 });
    m.handleStatusMessage(frame(e, { n: 2 }));
    flushRaf();
    expect(opened, "once per epoch").toEqual([e]);
  });

  it("S4b: a status pending at the hide, flushed at the show, opens nothing; nor does a client-list patch", async () => {
    const { m, opened } = await store();
    const e1 = m.noteVisibility(false);
    m.handleStatusMessage(frame(e1, { interp_state: 1 }));   // pending in the rAF buffer …
    m.noteVisibility(true);                                   // … the tab hides …
    m.noteVisibility(false);                                  // … and shows: a new epoch
    flushRaf();                                               // the old frame is flushed now
    expect(m.status.value?.data).toEqual({ interp_state: 1 }, );
    expect(m.startAdmitted(), "the old frame's epoch is not the show's").toBe(false);
    m.handleStatusError({ type: "status_error", error: "x", clients: [] });
    expect(m.startAdmitted(), "a client-list patch opens nothing").toBe(false);
    m.handleStatusMessage(frame(undefined));                  // a frame naming no epoch (an older gateway)
    flushRaf();
    m.handleStatusMessage(frame(null));                       // an unqualified recording
    flushRaf();
    expect(m.startAdmitted()).toBe(false);
    expect(opened).toEqual([]);
  });

  it("S4d: hidden again before the qualifying frame drops the release; a frame of a closed connection opens nothing", async () => {
    const { m, opened } = await store();
    const e1 = m.noteVisibility(false);
    m.noteVisibility(true);
    m.handleStatusMessage(frame(e1));                         // the shown epoch's frame, adopted while hidden
    flushRaf();
    expect(m.startAdmitted()).toBe(false);
    const e3 = m.noteVisibility(false);
    m.handleStatusMessage(frame(e3));                         // pending …
    m.noteConnectionEdge();                                   // … the connection closes …
    m.noteConnectionEdge();                                   // … and a new one opens
    flushRaf();                                               // the old connection's frame
    expect(m.startAdmitted(), "another connection's frame").toBe(false);
    m.handleStatusMessage(frame(e3));                         // the new connection's own
    flushRaf();
    expect(m.startAdmitted()).toBe(true);
    expect(opened).toEqual([e3]);
    m.noteVisibility(true);
    expect(m.startAdmitted(), "hiding closes it").toBe(false);
    m.noteConnectionEdge();
    expect(m.startAdmitted()).toBe(false);
  });

  it("resetOnClose keeps the bulk carry and the pending frame's own connection (R516 B)", async () => {
    const { m } = await store();
    const e = m.noteVisibility(false);
    m.noteBulkData("surface_points", 3, [1, 2]);
    m.handleStatusMessage(frame(e));
    m.resetOnClose();
    m.noteConnectionEdge();
    flushRaf();
    expect(m.startAdmitted()).toBe(false);
    expect(m.status.value?.surface_points, "the carry survives").toEqual([1, 2]);
  });
});
