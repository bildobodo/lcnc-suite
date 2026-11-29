// ONE start attempt, owned from its send (start message v2 §4.1 / v3 §D.4,
// Codex R502 MT502-04, R504 points 5–6, R505 S3): every transition, stale
// replies, the run-from-line sequence and the void.
import { describe, expect, it } from "vitest";
import { createStartAttempts, VOIDED_WORDS, type Attempt } from "./startAttempt";
import type { StartAsk } from "./startCheck";

function harness(conn = "k1", program = "E.1") {
  return harnessWith(() => program, conn);
}
function harnessWith(program: () => string, conn = "k1", known: () => number | null = () => 30) {
  const sent: Record<string, unknown>[] = [];
  const pending = new Map<string, (r: Record<string, unknown> | null) => void>();
  const reports: Attempt[] = [];
  let key: string | null = conn;
  let n = 0;
  const s = createStartAttempts({
    send: (cmd) => { sent.push(cmd); const id = `r${++n}`; return id; },
    awaitReply: (id) => new Promise(res => pending.set(id, res)),
    connKey: () => key,
    activeProgramId: program,
    claim: () => ({ calc: "running", version: 10 }),
    report: (a) => reports.push(a),
    knownRunId: known,   // the run record SENT when the attempt goes out (30: an earlier run)
  });
  const reply = async (id: string, r: Record<string, unknown> | null) => { pending.get(id)!(r); await Promise.resolve(); await Promise.resolve(); };
  return { s, sent, reply, reports, setConn: (k: string | null) => { key = k; } };
}
const askOf = (over: Partial<StartAsk> = {}): StartAsk => ({ ask_id: 9, attempt: 1, program_id: "E.1", version: 10, verified: true,
  why: null, reason: "check_running", action: "start", start_line: 0, offers: ["continue", "unchecked"], at: "entry", ...over });

describe("the start attempt (MT502-04)", () => {
  it("sends once; a gesture while it is on its way or asking sends nothing", async () => {
    const h = harness();
    expect(h.s.request("start", { cmd: "cycle_start" })).toBe("sent");
    expect(h.s.request("start", { cmd: "cycle_start" })).toBe("pending");
    expect(h.sent).toHaveLength(1);
    expect(h.sent[0]).toMatchObject({ cmd: "cycle_start", attempt: 1, program_id: "E.1", check: { calc: "running", version: 10 } });
    await h.reply("r1", { ok: false, error: "x", ask: askOf() });
    expect(h.s.current.value!.state).toBe("asking");
    expect(h.s.request("start", { cmd: "cycle_start" })).toBe("asking");
    expect(h.sent).toHaveLength(1);
  });

  it("the confirmation carries the consent of its ask; ok ends it started", async () => {
    const h = harness();
    h.s.request("start", { cmd: "cycle_start" });
    await h.reply("r1", { ok: false, ask: askOf() });
    h.s.confirm("continue");
    expect(h.sent[1]).toMatchObject({ cmd: "cycle_start", attempt: 1, consent: { ask_id: 9, kind: "continue" } });
    expect(h.s.current.value!.state).toBe("submitting");
    await h.reply("r2", { ok: true, attempt: 1 });
    expect(h.s.current.value!.state).toBe("started");
  });

  it("a late or foreign reply changes nothing; Cancel is final", async () => {
    const h = harness();
    h.s.request("start", { cmd: "cycle_start" });
    await h.reply("r1", { ok: false, ask: askOf() });
    h.s.cancel();
    expect(h.s.current.value!.state).toBe("cancelled");
    // a second ask arriving later (another send's) never reopens it
    h.s.request("start", { cmd: "cycle_start" });   // a NEW attempt
    await h.reply("r2", { ok: false, ask: askOf({ attempt: 1 }) });   // names the old attempt
    expect(h.s.current.value!.state).toBe("refused");
  });

  it("no reply: the outcome is unknown, said, never resent; a lost connection likewise", async () => {
    const h = harness();
    h.s.request("start", { cmd: "cycle_start" });
    await h.reply("r1", null);
    expect(h.s.current.value!.state).toBe("no_reply");
    expect(h.sent).toHaveLength(1);
    h.s.request("start", { cmd: "cycle_start" });
    h.s.connectionLost();
    expect(h.s.current.value!.state).toBe("no_reply");
  });

  it("an open question closes on a program change or a run; a sent start's reply decides", async () => {
    const h = harness();
    h.s.request("start", { cmd: "cycle_start" });
    h.s.supersede("a run began");   // awaiting: maybe our own start's run — its reply decides
    expect(h.s.current.value!.state).toBe("awaiting");
    await h.reply("r1", { ok: true, attempt: 1 });
    expect(h.s.current.value!.state).toBe("started");
    const q = harness();
    q.s.request("start", { cmd: "cycle_start" });
    await q.reply("r1", { ok: false, ask: askOf() });
    q.s.supersede("program changed");
    expect(q.s.current.value!.state).toBe("superseded");
  });

  // Codex R517 MT-I55: the ground moved while the send was on its way
  it("a question that comes back after a program change opens nothing", async () => {
    let program = "E.1";
    const h = harnessWith(() => program);
    h.s.request("start", { cmd: "cycle_start" });
    program = "E.2"; h.s.supersede("program changed");   // the watcher, before the reply
    await h.reply("r1", { ok: false, ask: askOf() });
    expect(h.s.current.value).toMatchObject({ state: "superseded", error: "program changed" });
    expect(h.sent).toHaveLength(1);
  });

  it("a program change the watcher has not reported yet is read at the question", async () => {
    let program = "E.1";
    const h = harnessWith(() => program);
    h.s.request("start", { cmd: "cycle_start" });
    program = "E.2";
    await h.reply("r1", { ok: false, ask: askOf() });
    expect(h.s.current.value).toMatchObject({ state: "superseded", error: "program changed" });
  });

  it("a question that comes back after a run began opens nothing", async () => {
    const h = harness();
    h.s.request("start", { cmd: "cycle_start" });
    h.s.supersede("a run began");   // an ask means nothing of this start was written: the run is foreign
    await h.reply("r1", { ok: false, ask: askOf() });
    expect(h.s.current.value).toMatchObject({ state: "superseded", error: "a run began" });
  });

  it("a reply on another connection than the send's is not taken", async () => {
    const h = harness();
    h.s.request("start", { cmd: "cycle_start" });
    h.setConn("k2");
    await h.reply("r1", { ok: true });
    expect(h.s.current.value!.state).toBe("superseded");
  });
});

// Codex R522 MT-I64: the start's own preparation (the skip flag, the toolsetter
// values) writes MDI before its record and AUTO write — the interpreter busy is
// no foreign run; only a PROGRAM run (`supersede`) moves a sent start's ground
describe("the start's own preparation is no run (Codex R522 MT-I64)", () => {
  for (const action of ["start", "step"] as const) {
    for (const at of ["record", "write"] as const) {
      it(`${action}: after its own preparation's MDI, the ask at the ${at} opens`, async () => {
        const h = harness();
        h.s.request(action, { cmd: action === "start" ? "cycle_start" : "auto_step" });
        h.s.machineBusy("a run began");   // MODE_MDI / INTERP_READING: #3116=0
        expect(h.s.current.value).toMatchObject({ state: "awaiting", overtaken: null });
        await h.reply("r1", { ok: false, ask: askOf({ action, at, version: 11, reason: "publication_changed", offers: ["unchecked"] }) });
        expect(h.s.current.value!.state).toBe("asking");
        expect(h.sent).toHaveLength(1);
      });
    }
    it(`${action}: after its own preparation, its ok is its outcome`, async () => {
      const h = harness();
      h.s.request(action, { cmd: action === "start" ? "cycle_start" : "auto_step" });
      h.s.machineBusy("a run began");
      h.s.supersede("a run began");   // its own program run, before the reply
      await h.reply("r1", { ok: true, attempt: 1 });
      expect(h.s.current.value!.state).toBe("started");
    });
    it(`${action}: a foreign PROGRAM run beside its preparation still closes the late ask`, async () => {
      const h = harness();
      h.s.request(action, { cmd: action === "start" ? "cycle_start" : "auto_step" });
      h.s.machineBusy("a run began");
      h.s.supersede("a run began");
      await h.reply("r1", { ok: false, ask: askOf({ action, at: "record", version: 11, reason: "publication_changed" }) });
      expect(h.s.current.value).toMatchObject({ state: "superseded", error: "a run began" });
    });
  }
  it("an OPEN question still closes when the interpreter leaves idle", async () => {
    const h = harness();
    h.s.request("start", { cmd: "cycle_start" });
    await h.reply("r1", { ok: false, ask: askOf() });
    h.s.machineBusy("a run began");
    expect(h.s.current.value).toMatchObject({ state: "superseded", error: "a run began" });
  });
});

// Codex R524: a PROGRAM run that began is a run record turned SENT — its
// identity, even when the frame already shows the interpreter idle again (a
// short foreign run; `sending` → `sent` both at idle); App's programRunId calls
// runSent with it. The run known at the send is none; nor another connection's.
describe("a run record that turned sent overtakes a sent start (Codex R524)", () => {
  const cmdOf = (a: "start" | "step" | "rfl") => (a === "rfl"
    ? { cmd: "auto_run", line: 7, file: "/p.ngc", version: 10, source: "s", program_id: "E.1" }
    : { cmd: a === "step" ? "auto_step" : "cycle_start" });
  const lateAsk = (a: "start" | "step" | "rfl") => askOf(a === "rfl"
    ? { action: "rfl", start_line: 7, offers: ["unchecked"], reason: "run_from_line" } : { action: a });
  for (const action of ["start", "step", "rfl"] as const) {
    it(`${action}: a new run record seen only at idle — the late ask opens nothing, no automatic consent`, async () => {
      const h = harness();
      h.s.request(action, cmdOf(action));
      h.s.runSent(31);                       // run 31, sent, the interpreter already idle
      await h.reply("r1", { ok: false, ask: lateAsk(action) });
      expect(h.s.current.value).toMatchObject({ state: "superseded", error: "a run began" });
      expect(h.sent, "one send only").toHaveLength(1);
    });
    it(`${action}: the run known at the send is no new event`, async () => {
      const h = harness();
      h.s.request(action, cmdOf(action));
      h.s.runSent(30);
      await h.reply("r1", { ok: false, ask: lateAsk(action) });
      expect(h.s.current.value!.state).toBe(action === "rfl" ? "submitting" : "asking");
    });
    it(`${action}: a new run record, then its own ok — its outcome (the run may be its own)`, async () => {
      const h = harness();
      h.s.request(action, cmdOf(action));
      h.s.runSent(31);
      await h.reply("r1", { ok: true, attempt: 1, ...(action === "rfl" ? { auto: "written" } : {}) });
      expect(h.s.current.value!.state).toBe("started");
    });
    it(`${action}: its own MDI preparation is no run record — the late ask opens (MT-I64)`, async () => {
      const h = harness();
      h.s.request(action, cmdOf(action));
      h.s.machineBusy("a run began");
      await h.reply("r1", { ok: false, ask: lateAsk(action) });
      expect(h.s.current.value!.state).toBe(action === "rfl" ? "submitting" : "asking");
    });
  }
  it("another connection's run record counts for nothing", async () => {
    const h = harness();
    h.s.request("start", cmdOf("start"));
    h.setConn("k2");
    h.s.runSent(31);
    expect(h.s.current.value!.overtaken).toBeNull();
  });
  it("no run known at the send: any sent run record is new", async () => {
    const h = harnessWith(() => "E.1", "k1", () => null);
    h.s.request("start", cmdOf("start"));
    h.s.runSent(30);
    await h.reply("r1", { ok: false, ask: lateAsk("start") });
    expect(h.s.current.value!.state).toBe("superseded");
  });
});

describe("run from line (v3 §D, R504 points 5–6)", () => {
  const job = { cmd: "auto_run", line: 7, file: "/p.ngc", version: 10, source: "s", program_id: "E.1", pre_tool: 3, safe_z: true };
  const rflAsk = askOf({ action: "rfl", start_line: 7, offers: ["unchecked"], reason: "run_from_line" });

  it("the entry's ask is answered once with the identical frozen job; accepted is not started", async () => {
    const h = harness();
    h.s.request("rfl", job);
    await h.reply("r1", { ok: false, ask: rflAsk });
    expect(h.sent[1]).toEqual({ ...job, attempt: 1, check: { calc: "running", version: 10 }, program_id: "E.1",
                                consent: { ask_id: 9, kind: "unchecked" } });
    await h.reply("r2", { ok: true, rfl: "accepted", seq_id: 5, attempt: 1 });
    expect(h.s.current.value!.state).toBe("sequence");
    h.s.onRflStatus({ phase: "measuring", ok: true, seq_id: 5 });
    expect(h.s.current.value!.state).toBe("sequence");
    h.s.onRflStatus({ phase: "running", ok: true, seq_id: 5 });
    expect(h.s.current.value!.state).toBe("started");
  });

  it("a status before the accepted reply is evaluated with the seq id; a foreign sequence stays foreign", async () => {
    const h = harness();
    h.s.request("rfl", job);
    await h.reply("r1", { ok: false, ask: rflAsk });
    h.s.onRflStatus({ phase: "aborted", ok: false, error: "aborted", seq_id: 4 });   // another sequence
    h.s.onRflStatus({ phase: "running", ok: true, seq_id: 5 });                       // ours, early
    await h.reply("r2", { ok: true, rfl: "accepted", seq_id: 5, attempt: 1 });
    expect(h.s.current.value!.state).toBe("started");
  });

  it("after a program change or a foreign run its entry ask gets no automatic consent", async () => {
    let program = "E.1";
    const h = harnessWith(() => program);
    h.s.request("rfl", job);
    program = "E.2"; h.s.supersede("program changed");
    await h.reply("r1", { ok: false, ask: rflAsk });
    expect(h.s.current.value).toMatchObject({ state: "superseded", error: "program changed" });
    expect(h.sent, "one send only").toHaveLength(1);
    const f = harness();
    f.s.request("rfl", job);
    f.s.supersede("a run began");   // another client's run, before the entry's ask came back
    await f.reply("r1", { ok: false, ask: rflAsk });
    expect(f.s.current.value).toMatchObject({ state: "superseded", error: "a run began" });
    expect(f.sent, "one send only").toHaveLength(1);
  });

  it("its own sequence's MDI before or after the accepted reply never closes it (R522 MT-I64)", async () => {
    for (const before of [true, false]) {
      const h = harness();
      h.s.request("rfl", job);
      await h.reply("r1", { ok: false, ask: rflAsk });
      expect(h.sent).toHaveLength(2);
      if (before) { h.s.machineBusy("a run began"); h.s.onRflStatus({ phase: "measuring", ok: true, seq_id: 5 }); }
      await h.reply("r2", { ok: true, rfl: "accepted", seq_id: 5, attempt: 1 });
      if (!before) h.s.machineBusy("a run began");
      expect(h.s.current.value!.state).toBe("sequence");
      h.s.onRflStatus({ phase: "running", ok: true, seq_id: 5 });
      expect(h.s.current.value!.state, before ? "status before accepted" : "status after accepted").toBe("started");
    }
  });

  it("its own sequence's run before the accepted reply stays its outcome (R504 point 6)", async () => {
    const h = harness();
    h.s.request("rfl", job);
    await h.reply("r1", { ok: false, ask: rflAsk });
    expect(h.sent).toHaveLength(2);                         // the consent went out
    h.s.supersede("a run began");                           // our own sequence's MDI, before the reply
    h.s.onRflStatus({ phase: "running", ok: true, seq_id: 5 });
    await h.reply("r2", { ok: true, rfl: "accepted", seq_id: 5, attempt: 1 });
    expect(h.s.current.value!.state).toBe("started");
  });

  it("an ask that does not name the frozen job opens the question; the direct path is written at once", async () => {
    const h = harness();
    h.s.request("rfl", job);
    await h.reply("r1", { ok: false, ask: { ...rflAsk, version: 11 } });
    expect(h.s.current.value!.state).toBe("asking");
    expect(h.sent).toHaveLength(1);
    const d = harness();
    d.s.request("rfl", { ...job, pre_tool: undefined, safe_z: undefined });
    await d.reply("r1", { ok: false, ask: rflAsk });
    await d.reply("r2", { ok: true, auto: "written", attempt: 1 });
    expect(d.s.current.value!.state, "never left in a sequence wait").toBe("started");
  });
});

describe("the void (Codex R505 S3)", () => {
  it("closes only the matching attempt and ask; its pending reply cannot reopen it", async () => {
    const h = harness();
    h.s.request("start", { cmd: "cycle_start" });
    await h.reply("r1", { ok: false, ask: askOf() });
    h.s.onVoided(8, 1);   // another ask
    h.s.onVoided(9, 2);   // another attempt
    expect(h.s.current.value!.state).toBe("asking");
    h.s.confirm("continue");
    h.s.onVoided(9, 1);
    expect(h.s.current.value).toMatchObject({ state: "superseded", error: VOIDED_WORDS });
    await h.reply("r2", { ok: false, ask: askOf({ ask_id: 10 }) });
    expect(h.s.current.value!.state, "not reopened").toBe("superseded");
  });

  it("a hold still running when the void arrives sends nothing", async () => {
    const h = harness();
    h.s.request("start", { cmd: "cycle_start" });
    await h.reply("r1", { ok: false, ask: askOf() });
    h.s.onVoided(9, 1);
    h.s.confirm("continue");   // the hold completes after the void
    expect(h.sent).toHaveLength(1);
  });
});
