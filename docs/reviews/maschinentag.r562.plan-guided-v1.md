# The guided visible acceptance — plan v1 (for Q555-1 (a) and the N100 reading before main)

**Status:** plan for Codex; nothing built. **Base:** `feat/checks-through` 180c3938 (development 3a039ed9 merged in); the measurement tools of R556/R558 (`docs/reviews/maschinentag.checks-natives.*`).

## 0. Why

- Codex R555/R556/R558: the visible-page load acceptance (status age p95 < 50 ms, heartbeat gap p99 < 300 ms, watchdog receipt < 201 ms, input and stop delays measured) needs a suitable browser computer before the merge — or the operator's explicit deferral (Q555-1). The VM renders in software and is not suitable (R556).
- Plan v1 §4.6 step 3 / v2 §3.3: the N100 reading before main uses **the same instruments**. Both need the same thing: a run where a REAL browser of the operator (the Mac now, the panel later) does the phases, and the numbers come from the trace.
- The page's own telemetry already carries every visible instrument into the gateway's trace (`browser.viewer.perf` rows with `age_h` / `gap_h` / `in_delay_h` / `ev_dur_h`, `raf_ticks` / `renders`, `browser.stall`, `browser.hold.refused`), and the evaluator exists (`checks_report.py` `visible_page()`). What is missing is a driver that runs the phases with a person instead of Playwright.

## 1. The driver (`checks_guided.py`, new; the October `bpc/drive2.py` pattern)

- **Prompts in the WebUI:** each step is an `(MSG, CHECKS: …)` MDI line from the driver's own armed client — the operator's page shows it; the driver records the wall time of each prompt and of each phase's entry and exit (its own clock, the trace's wall clock).
- **The operator's page stays disarmed** (an observer); the driver is the only armed client. A guard as in drive2: every status envelope fresh, no other client armed, no trip — a breach stops the run (a running program is aborted) and says why.
- **Phases, each once with the simulation OFF on the operator's device (baseline) and once ON (check):**
  1. camera: "drag the 3D view continuously for 20 s" (prompt at entry, "stop" at exit);
  2. dialog: "open Settings, wait, close it after 20 s";
  3. run: the driver starts the program (`continue` when the start question offers it), "tap Pause, then Abort when prompted" — the stop-tap delay from the page's press telemetry and the interpreter's idle in the status;
  4. idle reference: 20 s doing nothing.
  The simulation switch: the operator switches his own device in Settings › Devices when prompted (no write to another device's profile by the driver).
- **The fixture:** a program that RUNS inside the limits and keeps a check computing for the phases: the T8 near fixture (`--z -123.8 --tool 8`, inside `MIN_LIMIT`), sized so a fresh check outlasts a phase (the R556 sizing; the 330 s hidden phases are not part of this run — they are proven on the VM, R558).
- **Equal instrumentation (R556):** no driver ticks and no witness seam on the operator's page at all — the driver cannot reach it (no CDP to the Mac). Baseline and check differ only by the simulation switch and the check's work. The witness proof of "computes through" stays the VM's (R556/R558); this run is the visible page only.
- **Two modes:** `--target vm` (the LAN sim on the VM, the Mac's browser; the driver arms and runs the sim) and `--target machine` (later, the N100 with the operator's go: **read-only** — the driver never arms and never moves anything; the operator starts the program himself; prompts come from me in the chat with the driver recording the windows he confirms, or from a run's own `(MSG …)` lines in the program file). The machine mode is named here, built when the operator gives the go for the N100 reading.

## 2. The report

- `checks_report.py visible_page()` per phase window, baseline beside check: status age p95 (all / interior), cadence, input delay, slow-to-paint, frames/s, renders/s, stalls, refused holds; the HAL heartbeat bound from the watchdog log; every HB-WAKE / `lag.window` / `wd.hb_edge` / trip in a window attributed or OPEN.
- A target missed is missed; a phase without chained rows is "not proven", never met.
- The operator's browser and machine (user agent from the page's telemetry, cores) recorded.

## 3. Proof of the driver before the operator's time

- A dry run on the VM with Playwright standing in for the operator (the existing probe pressing on the prompts) — it proves the sequencing and the windows only, not the visible numbers (software rendering).
- Unit tests for the window bookkeeping and the guard.

## 4. Questions

- **Q-G1 (Codex):** are the phases (camera, dialog, run with the stop taps, idle) and their lengths enough for the visible acceptance?
- **Q-G2 (Codex):** is "no instrumentation at all on the operator's page" an acceptable reading of R556's equal instrumentation?
- **For the operator, only via Claude:** Q555-1 itself (Mac before the merge, or deferral to before main); the Mac session takes about 20–30 min of his time.
