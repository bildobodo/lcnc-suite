"""The replay check's guards (test strategy step 5 — Codex R251 TS248-04
Rest A/B, R265–R269 FI265-02, R349 VM349-01): synthetic mock logs, each
case red for ITS reason alone.

    python3 -m pytest scripts/test_select/test_replay.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import replay  # noqa: E402

RUN = "run-1"
A = ("tid-a", 0)
B = ("tid-b", 0)


def origin(key, run=RUN):
    return {"run": run, "test": key[0], "project": "e2e", "retry": key[1]}


class Mock:
    """One mock instance's replay log and its events."""

    def __init__(self, inst="m1"):
        self.inst, self.lines, self.t, self.conn = inst, [{"kind": "head", "run": RUN, "instance": inst, "t": 0}], 0, 0

    def tick(self):
        self.t += 10
        return self.t

    def open(self, o):
        self.conn += 1
        self.lines.append({"kind": "open", "conn": self.conn, "origin": o, "t": self.tick()})
        return self.conn

    def frame(self, conn, msg):
        self.lines.append({"kind": "frame", "conn": conn, "msg": msg, "t": self.tick()})

    def raw(self, conn, text):
        self.lines.append({"kind": "frame", "conn": conn, "raw": text, "t": self.tick()})

    def http(self, o, path="/", status=200, method="GET"):
        self.lines.append({"kind": "http", "method": method, "path": path, "origin": o, "status": status, "t": self.tick()})

    def page(self, key):
        """A test's page: its load, its socket, its hello."""
        self.http(origin(key))
        c = self.open(origin(key))
        self.frame(c, {"cmd": "hello", "session": "s", "resume_armed": False, "device_token": None,
                       "device_storage": "ok"})
        return c


def write(tmp_path, mocks, attempts, *, end=True):
    d = tmp_path / "replay"
    d.mkdir(exist_ok=True)
    events = []
    for m in mocks:
        events.append({"run": RUN, "event": "bound", "instance": m.inst})
        lines = m.lines + ([{"kind": "end", "t": m.tick()}] if end else [])
        (d / f"{RUN}-{m.inst}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    for (key, inst, file, title, status, start, stop) in attempts:
        common = {"run": RUN, "testId": key[0], "retry": key[1], "file": file, "title": title, "project": "e2e",
                  "instance": inst}
        events += [{**common, "event": "test-start", "t": start}, {**common, "event": "test-end", "t": stop, "status": status}]
    ev = tmp_path / "events.jsonl"
    ev.write_text("".join(json.dumps(e) + "\n" for e in events))
    return d, ev


def attempt(key, inst="m1", file="x.spec.ts", title="t", status="passed", start=0, stop=10**9):
    return (key, inst, file, title, status, start, stop)


def run(tmp_path, mocks, attempts, refusals=(), **kw):
    d, ev = write(tmp_path, mocks, attempts, **kw)
    return replay.check(d, ev, RUN, list(refusals))


def test_a_clean_page_passes(tmp_path):
    m = Mock()
    c = m.page(A)
    m.frame(c, {"cmd": "heartbeat", "seq": 1})
    m.frame(c, {"cmd": "mdi", "text": "G0 X1", "vars": {"3014": 1}})        # a declared number in every example
    r = run(tmp_path, [m], [attempt(A)])
    assert r["verdict"] == "PASS", r["findings"]
    assert r["per_attempt"] == {"x.spec.ts › t [retry 0]": {"heartbeat": 1, "hello": 1, "mdi": 1}}


# ── 1. complete ──────────────────────────────────────────────────────────────
def test_a_log_without_its_end_fails(tmp_path):
    m = Mock()
    m.page(A)
    r = run(tmp_path, [m], [attempt(A)], end=False)
    assert any("no end line" in f for f in r["findings"])


def test_a_bound_mock_without_a_log_fails(tmp_path):
    d, ev = write(tmp_path, [], [attempt(A)])
    ev.write_text(json.dumps({"run": RUN, "event": "bound", "instance": "ghost"}) + "\n")
    r = replay.check(d, ev, RUN, [])
    assert r["findings"] == [f"{RUN}-ghost.jsonl: no replay log for a mock the run bound"]


def test_a_log_of_an_unbound_instance_fails(tmp_path):
    m = Mock()
    m.page(A)
    d, ev = write(tmp_path, [m], [attempt(A)])
    (d / f"{RUN}-stray.jsonl").write_text(json.dumps({"kind": "head", "run": RUN, "instance": "stray"}) + "\n")
    r = replay.check(d, ev, RUN, [])
    assert any("never bound" in f for f in r["findings"])


def test_no_event_of_the_run_is_no_pass(tmp_path):
    d, ev = write(tmp_path, [], [])
    r = replay.check(d, ev, RUN, [])
    assert r["verdict"] == "FAIL" and "names no mock" in r["findings"][0]


# ── 2. origin ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("o, why", [
    (None, "without an origin"),
    (origin(A, run="other-run"), "no attempt of this run"),
    (origin(("tid-unknown", 0)), "no attempt of this run"),
    ({"infra": "infra:something"}, "unnamed infrastructure origin"),
])
def test_a_connection_of_no_attempt_fails(tmp_path, o, why):
    m = Mock()
    m.page(A)
    m.open(o)
    r = run(tmp_path, [m], [attempt(A)])
    assert len(r["findings"]) == 1 and why in r["findings"][0], r["findings"]


def test_the_baseline_reads_and_a_baseline_that_sends_fails(tmp_path):
    m = Mock()
    m.page(A)
    c = m.open({"infra": "infra:baseline"})
    assert run(tmp_path, [m], [attempt(A)])["verdict"] == "PASS"
    m.frame(c, {"cmd": "arm", "armed": True})
    assert any("infrastructure origin infra:baseline sent" in f for f in run(tmp_path, [m], [attempt(A)])["findings"])


def test_the_named_no_cookie_socket_only_inside_its_spec(tmp_path):
    m = Mock()
    m.page(A)
    c = m.open(None)
    m.frame(c, {"cmd": "hello", "session": replay.NO_COOKIE_SESSION})
    inside = attempt(A, file=replay.NO_COOKIE_SPEC, start=0, stop=10**9)
    assert run(tmp_path, [m], [inside])["verdict"] == "PASS"
    other_spec = attempt(A, file="other.spec.ts")
    assert any("without an origin" in f for f in run(tmp_path, [m], [other_spec])["findings"])
    m.frame(c, {"cmd": "arm", "armed": True})                         # anything more than its hello
    r = run(tmp_path, [m], [inside])
    assert any("the named connection without a cookie" in f and "exactly" in f for f in r["findings"]), r["findings"]


def test_two_workers_overlapping_keep_their_attempts(tmp_path):
    m1, m2 = Mock("m1"), Mock("m2")
    a, b = m1.page(A), m2.page(B)
    for _ in range(3):                         # interleaved in time
        m1.frame(a, {"cmd": "cycle_pause"})
        m2.frame(b, {"cmd": "abort"})
    r = run(tmp_path, [m1, m2], [attempt(A, "m1", title="a"), attempt(B, "m2", title="b")])
    assert r["verdict"] == "PASS", r["findings"]
    assert r["per_attempt"]["x.spec.ts › a [retry 0]"]["cycle_pause"] == 3
    assert r["per_attempt"]["x.spec.ts › b [retry 0]"]["abort"] == 3
    assert "abort" not in r["per_attempt"]["x.spec.ts › a [retry 0]"]


def test_a_retry_is_its_own_attempt(tmp_path):
    m = Mock()
    retry = ("tid-a", 1)
    m.page(A)
    c = m.page(retry)
    m.frame(c, {"cmd": "abort"})
    r = run(tmp_path, [m], [attempt(A, status="failed"), attempt(retry)])
    assert set(r["per_attempt"]) == {"x.spec.ts › t [retry 0]", "x.spec.ts › t [retry 1]"}
    assert "abort" in r["per_attempt"]["x.spec.ts › t [retry 1]"]


def test_a_late_frame_on_an_old_connection_keeps_its_attempt(tmp_path):
    m = Mock()
    old = m.page(A)
    m.page(B)                                  # the next test started
    m.frame(old, {"cmd": "abort"})             # A's connection, after it
    r = run(tmp_path, [m], [attempt(A, title="a", stop=15), attempt(B, title="b", start=16)])
    assert r["per_attempt"]["x.spec.ts › a [retry 0]"].get("abort") == 1
    assert "abort" not in r["per_attempt"]["x.spec.ts › b [retry 0]"]


# ── 3. vacuity ───────────────────────────────────────────────────────────────
def test_a_loaded_page_without_a_hello_fails(tmp_path):
    m = Mock()
    m.http(origin(A))
    r = run(tmp_path, [m], [attempt(A)])
    assert r["findings"] == ["x.spec.ts › t [retry 0]: the page loaded and its replay shows no hello"]


# ── 4./5. form, the reader's frames ─────────────────────────────────────────
@pytest.mark.parametrize("msg, why", [
    ({"cmd": "abort", "speed": 3}, "undeclared fields ['speed']"),      # an unknown top-level field
    ({"cmd": "warp_drive"}, "no command the UI declares"),                              # an invented command
    ({"cmd": "heartbeat", "seq": -1}, "the reader refuses ['seq']"),
    ({"cmd": "tab_visibility", "hidden": "yes"}, "the reader refuses ['hidden']"),
    ({"cmd": "save_settings", "section": "nonsense", "base_rev": 0, "data": {}}, "the reader refuses ['section']"),
    ({"seq": 1}, "without a string cmd"),
])
def test_a_frame_outside_its_form_fails(tmp_path, msg, why):
    m = Mock()
    c = m.page(A)
    m.frame(c, msg)
    r = run(tmp_path, [m], [attempt(A)])
    assert len(r["findings"]) == 1 and why in r["findings"][0], r["findings"]


def test_a_non_json_frame_fails(tmp_path):
    m = Mock()
    c = m.page(A)
    m.raw(c, "not json")
    assert any("no JSON object" in f for f in run(tmp_path, [m], [attempt(A)])["findings"])


# ── 6. the gateway's payload check ───────────────────────────────────────────
@pytest.mark.parametrize("msg, why", [
    ({"cmd": "touchoff", "axes": {"Q": 1.0}}, "refused"),                 # a wrong key in touchoff.axes
    ({"cmd": "mdi", "text": "G0", "vars": {"3999": 1}}, "refused"),       # a number no example declares
    ({"cmd": "set_feed_override"}, "refused"),                            # the value that decides the action, missing
])
def test_a_payload_the_gateway_refuses_fails_with_each_var_file(tmp_path, msg, why):
    m = Mock()
    c = m.page(A)
    m.frame(c, msg)
    r = run(tmp_path, [m], [attempt(A)])
    assert r["findings"] and all(why in f for f in r["findings"]), r["findings"]


def test_a_correction_is_a_finding(tmp_path, monkeypatch):
    cp, _, _ = replay._policy()
    monkeypatch.setattr(cp, "validate_payload", lambda cmd, msg, limits: {"vel": 1.0})
    m = Mock()
    c = m.page(A)
    m.frame(c, {"cmd": "jog_cont", "axis": 0, "vel": 99.0})
    assert any("corrected ['vel']" in f for f in run(tmp_path, [m], [attempt(A)])["findings"])


# ── 7. probe ─────────────────────────────────────────────────────────────────
def test_a_probe_through_mdi_fails(tmp_path):
    m = Mock()
    c = m.page(A)
    m.frame(c, {"cmd": "mdi", "text": "O<probe_xy_hole> CALL"})
    assert any("probe routine through MDI" in f for f in run(tmp_path, [m], [attempt(A)])["findings"])


def test_a_passed_probe_click_needs_its_probe_run(tmp_path):
    m = Mock()
    m.page(A)
    click = attempt(A, file=replay.PROBE_SPEC)
    assert any("no probe_run" in f for f in run(tmp_path, [m], [click])["findings"])
    m2 = Mock()
    c = m2.page(A)
    m2.frame(c, {"cmd": "probe_run", "routine": "probe_xy_hole", "vars": {"3014": 1}})
    r = run(tmp_path, [m2], [click])
    assert r["verdict"] == "PASS", r["findings"]
    assert r["per_attempt"]["probe-click.spec.ts › t [retry 0]"]["probe_run:probe_xy_hole"] == 1


# ── expected refusals ────────────────────────────────────────────────────────
EXPECT = {"file": "x.spec.ts", "title": "t", "cmd": "touchoff", "payload": {"axes": {"Q": 1.0}}, "refusal": "refused"}


def test_an_expected_refusal_is_no_finding_and_another_still_is(tmp_path):
    m = Mock()
    c = m.page(A)
    m.frame(c, {"cmd": "touchoff", "axes": {"Q": 1.0}})
    r = run(tmp_path, [m], [attempt(A)], refusals=[EXPECT])
    assert r["verdict"] == "PASS" and len(r["expected"]) == 1, r["findings"]
    m.frame(c, {"cmd": "touchoff", "axes": {"R": 1.0}})                  # another payload, same test
    assert any("touchoff refused" in f for f in run(tmp_path, [m], [attempt(A)], refusals=[EXPECT])["findings"])


def test_an_expected_refusal_is_counted_apart_with_its_variant_key(tmp_path):
    # replay step 5c: the payload checker's counter-check, kept apart from the
    # valid frames — per_attempt still counts every frame (R374's shape)
    m = Mock()
    c = m.page(A)
    m.frame(c, {"cmd": "touchoff", "axes": {"Q": 1.0}})
    m.frame(c, {"cmd": "touchoff", "axes": {"X": 1.0}})                  # a valid one beside it
    r = run(tmp_path, [m], [attempt(A)], refusals=[EXPECT])
    assert r["verdict"] == "PASS", r["findings"]
    name = "x.spec.ts › t [retry 0]"
    assert r["per_attempt"][name]["touchoff"] == 2
    assert r["per_attempt_expected"] == {name: {"touchoff": 1}}


def test_an_expected_refusal_that_never_came_fails(tmp_path):
    m = Mock()
    m.page(A)
    r = run(tmp_path, [m], [attempt(A)], refusals=[EXPECT])
    assert any("expected refusal not seen" in f for f in r["findings"])


def test_the_shipped_expectations_are_well_formed():
    for x in json.loads(replay.REFUSALS.read_text()):
        assert set(x) >= {"file", "title", "cmd", "payload", "refusal", "why"}, x


def test_the_worker_s_ready_probe_is_the_one_request_without_an_origin(tmp_path):
    # wsWorker.ts fetches /ready with credentials "omit": no cookie by construction
    m = Mock()
    m.page(A)
    m.http(None, path="/ready")
    r = run(tmp_path, [m], [attempt(A)])
    assert r["verdict"] == "PASS", r["findings"]
    assert r["http"] == {"with origin": 1, "ready probe (no cookie by construction)": 1}


@pytest.mark.parametrize("method, path, o", [
    ("POST", "/upload", None),                       # any other request without one
    ("GET", "/ready", {"run": "run-0", "test": "tid-a", "project": "e2e", "retry": 0}),   # an origin of another run
    ("POST", "/ready", None),                        # the probe is a GET
    ("GET", "/api/programs", {"infra": "infra:unknown"}),
])
def test_a_request_without_an_origin_of_this_run_is_a_finding(tmp_path, method, path, o):
    m = Mock()
    m.page(A)
    m.http(o, path=path, method=method)
    r = run(tmp_path, [m], [attempt(A)])
    assert r["verdict"] == "FAIL" and len(r["findings"]) == 1, r["findings"]
    assert f"{method} {path} without an origin of this run" in r["findings"][0]


# Fable before the replay request: "3a's schema holds every named data map of
# TS248-04 Rest A, keys and values" — each map with a wrong key and a wrong
# value, refused against EACH example var file, naming its path; a valid form
# of each passes (the replay keeps no second copy of the map rules)
_RUN = {"line": 0, "file": "/a.ngc", "version": 1, "source": "s", "program_id": "e.1"}
MAP_CASES = [
    ("mdi", {"text": "G0 X1", "vars": {"x3014": 1}}, "vars key 'x3014'"),
    ("mdi", {"text": "G0 X1", "vars": {"3014": "1"}}, "vars.#3014 must be a number"),
    ("probe_run", {"routine": "probe_x", "vars": {"abc": 1}}, "vars key 'abc'"),
    ("probe_run", {"routine": "probe_x", "vars": {"3014": None}}, "vars.#3014 must be a number"),
    ("surface_scan_run", {"vars": {"-1": 1}}, "vars key '-1'"),
    ("surface_scan_run", {"vars": {"3014": [1]}}, "vars.#3014 must be a number"),
    ("set_params", {"sets": {"nonsense": {"3014": 1}}}, "sets 'nonsense' not one of"),
    ("set_params", {"sets": {"toolsetter": {"x": 1}}}, "sets.toolsetter key 'x'"),
    ("set_params", {"sets": {"toolsetter": {"3100": "a"}}}, "sets.toolsetter.#3100 must be a number"),
    ("auto_run", {**_RUN, "probe_vars": {"y": 1}}, "probe_vars key 'y'"),
    ("auto_run", {**_RUN, "probe_vars": {"3100": True}}, "probe_vars.#3100 must be a number"),
    ("touchoff", {"axes": {"Q": 1.0}}, "'Q' is not an axis letter"),
    ("touchoff", {"axes": {"X": "1"}}, "axes.X must be a number"),
    ("touchoff", {"axes": {"X": 1.0}, "expect": {"other": 1}}, "expect must name exactly"),
    ("touchoff", {"axes": {"X": 1.0}, "expect": {"kins_type": 1.5, "g5x_index": 1}}, "expect.kins_type must be an integer"),
    ("set_g30", {"values": {"Q": 1.0}, "based_on": {"X": 0.0}}, "'Q' is not an axis letter"),
    ("set_g30", {"values": {"X": None}, "based_on": {"X": 0.0}}, "values.X must be a number"),
    ("set_g30", {"values": {"X": 1.0}, "based_on": {"Q": 0.0}}, "'Q' is not an axis letter"),
    ("set_g30", {"values": {"X": 1.0}, "based_on": {"X": "0"}}, "based_on.X must be a number"),
]


@pytest.mark.parametrize("cmd, msg, why", MAP_CASES, ids=[f"{c}:{w.split()[0]}" for c, _, w in MAP_CASES])
def test_every_named_data_map_is_held_by_the_schema(cmd, msg, why):
    var_sets = replay._var_sets()
    found = replay.judge_payload(cmd, {"cmd": cmd, **msg}, var_sets)
    assert len(found) == len(var_sets) == 3, found
    assert all(f.startswith("refused:") and why in f for f in found), found


@pytest.mark.parametrize("cmd, msg", [
    ("mdi", {"text": "G0 X1", "vars": {"3014": 1}}),
    ("probe_run", {"routine": "probe_x", "vars": {"3014": 1}}),
    ("surface_scan_run", {"vars": {"3014": 1}}),
    ("set_params", {"sets": {"toolsetter": {"3100": 1.5}}}),
    ("auto_run", {**_RUN, "probe_vars": {"3100": 1.5}}),
    ("touchoff", {"axes": {"X": 1.0}, "expect": {"kins_type": 1, "g5x_index": 1}}),
    ("set_g30", {"values": {"X": 1.0}, "based_on": {"X": 0.0}}),
])
def test_a_valid_form_of_each_map_passes(cmd, msg):
    assert replay.judge_payload(cmd, {"cmd": cmd, **msg}, replay._var_sets()) == []


# ── R373 VM-I16: the reader's fields, presence before value ──────────────────
def _one(tmp_path, msg):
    m = Mock()
    c = m.page(A)
    m.frame(c, msg)
    return run(tmp_path, [m], [attempt(A)])["findings"]


@pytest.mark.parametrize("msg, field", [
    ({"cmd": "tab_visibility"}, "hidden"),                                   # dropped by the reader
    ({"cmd": "safety_trip_ack"}, "id"),                                      # clears nothing
    ({"cmd": "save_settings", "base_rev": 0, "data": {}}, "section"),
    ({"cmd": "save_settings", "section": "machine", "data": {}}, "base_rev"),  # SettingsStore.save_section
    ({"cmd": "save_settings", "section": "machine", "base_rev": 0}, "data"),
    ({"cmd": "device_rename"}, "name"),
    ({"cmd": "device_delete"}, "device"),                                    # absent = the own device: refused
    ({"cmd": "device_save"}, "name"),                                        # M8: a name, nothing else
    ({"cmd": "timing_log"}, "enable"),
    ({"cmd": "halshow_live"}, "on"),
])
def test_a_reader_frame_without_a_required_field_fails(tmp_path, msg, field):
    assert _one(tmp_path, msg) == [f"x.spec.ts › t [retry 0]: {msg['cmd']} the reader refuses: missing ['{field}']"]


@pytest.mark.parametrize("msg, field", [
    ({"cmd": "save_settings", "section": "machine", "base_rev": 0, "data": []}, "data"),      # an object
    ({"cmd": "save_settings", "section": ["machine"], "base_rev": 0, "data": {}}, "section"),  # unhashable: no crash
    ({"cmd": "save_settings", "section": "machine", "base_rev": -1, "data": {}}, "base_rev"),
    ({"cmd": "save_settings", "section": "machine", "base_rev": True, "data": {}}, "base_rev"),
    ({"cmd": "device_delete", "device": ""}, "device"),
    ({"cmd": "device_reset", "device": 7}, "device"),
    ({"cmd": "device_rename", "name": 3}, "name"),
    ({"cmd": "device_save", "name": ""}, "name"),                            # 1–40 characters after trimming
    ({"cmd": "device_save", "name": "   "}, "name"),
    ({"cmd": "device_save", "name": "x" * 41}, "name"),
    ({"cmd": "device_save", "name": 5}, "name"),
    ({"cmd": "safety_trip_ack", "id": ""}, "id"),
    ({"cmd": "jog_renew", "ids": [1], "shown": -2}, "shown"),   # -1 = no status adopted yet
    ({"cmd": "jog_renew", "ids": [1], "shown": True}, "shown"),
])
def test_a_reader_field_the_reader_refuses_fails(tmp_path, msg, field):
    assert _one(tmp_path, msg) == [f"x.spec.ts › t [retry 0]: {msg['cmd']} the reader refuses ['{field}']"]


def test_a_device_on_a_machine_section_fails_and_on_a_device_section_passes(tmp_path):
    assert _one(tmp_path, {"cmd": "save_settings", "section": "machine", "base_rev": 0, "data": {}, "device": "d1"}) \
        == ["x.spec.ts › t [retry 0]: save_settings the reader refuses a device on the machine section 'machine'"]
    assert _one(tmp_path, {"cmd": "save_settings", "section": "viewer", "base_rev": 0, "data": {}, "device": "d1"}) == []


def test_a_renewal_names_the_status_it_shows(tmp_path):
    assert _one(tmp_path, {"cmd": "jog_renew", "ids": [1], "shown": -1}) == []
    assert _one(tmp_path, {"cmd": "jog_renew", "ids": [1]}) \
        == ["x.spec.ts › t [retry 0]: jog_renew the reader refuses: missing ['shown']"]


def test_a_device_save_is_closed(tmp_path):
    # M8: a name only — a sections or device field is no field of the frame
    # (the gateway reads the name alone; the page never sends another), the
    # request id passes
    assert _one(tmp_path, {"cmd": "device_save", "name": "Panel", "sections": {}, "device": "x"}) \
        == ["x.spec.ts › t [retry 0]: device_save carries undeclared fields ['device', 'sections']"]
    assert _one(tmp_path, {"cmd": "device_save", "name": "Panel", "req_id": "t-1"}) == []


@pytest.mark.parametrize("msg", [
    {"cmd": "hello"},                                    # every hello field optional
    {"cmd": "heartbeat"},                                # a missing seq is booked as none
    {"cmd": "device_reset"},                             # the connection's own device
    {"cmd": "device_rename", "name": "Panel", "device": None},
    {"cmd": "client_diag"},
    {"cmd": "save_settings", "section": "viewer", "base_rev": 3, "data": {"a": 1}, "device": None},
    {"cmd": "safety_trip_ack", "id": "e-1"},
])
def test_optional_reader_fields_stay_optional(tmp_path, msg):
    assert _one(tmp_path, msg) == []


def test_every_reader_rule_names_exactly_its_command_s_declared_fields():
    shapes, rules = replay.members(), replay._reader_rules()
    assert set(rules) <= set(shapes), "a rule for a frame the UI never sends"
    for cmd, rule in rules.items():
        assert set(rule) == shapes[cmd] - replay.TRANSPORT, cmd


def test_every_declared_command_has_a_reader_rule_or_a_schema():
    cp, _, _ = replay._policy()
    rules = replay._reader_rules()
    assert [c for c in replay.members() if c not in rules and c not in cp.COMMAND_SCHEMA] == []


# ── R373 VM-I17: the whole origin, its mock, every line back to its open ─────
@pytest.mark.parametrize("o, why", [
    ({**origin(A), "project": "another"}, "an origin naming project 'another', its attempt ran in 'e2e'"),
    ({k: v for k, v in origin(A).items() if k != "project"}, "an origin naming project None, its attempt ran in 'e2e'"),
])
def test_an_origin_of_another_project_fails_for_a_socket_and_a_request(tmp_path, o, why):
    m = Mock()
    m.page(A)
    m.open(o)
    m.http(o, path="/x")
    f = run(tmp_path, [m], [attempt(A)])["findings"]
    assert len(f) == 2 and all(why in x for x in f), f


def test_an_attempt_s_traffic_on_another_worker_s_mock_fails(tmp_path):
    m1, m2 = Mock("m1"), Mock("m2")
    m1.page(A)
    m2.page(B)
    c = m2.open(origin(A))
    m2.frame(c, {"cmd": "machine_off"})
    m2.http(origin(A), path="/x")
    f = run(tmp_path, [m1, m2], [attempt(A, "m1", title="a"), attempt(B, "m2", title="b")])["findings"]
    assert len(f) == 2 and all("an origin of an attempt on mock m1, here on mock m2" in x for x in f), f


def test_a_retry_on_a_new_worker_s_mock_keeps_its_attempt(tmp_path):
    # a failed test restarts its worker: the retry runs on a NEW mock (CI 43630215898)
    m1, m2 = Mock("m1"), Mock("m2")
    retry = ("tid-a", 1)
    m1.page(A)
    c = m2.page(retry)
    m2.frame(c, {"cmd": "abort"})
    r = run(tmp_path, [m1, m2], [attempt(A, "m1", status="failed"), attempt(retry, "m2")])
    assert r["verdict"] == "PASS", r["findings"]
    assert r["per_attempt"]["x.spec.ts › t [retry 1]"]["abort"] == 1


@pytest.mark.parametrize("raw", [False, True])
def test_a_frame_without_its_open_line_is_a_finding_and_counted(tmp_path, raw):
    m = Mock()
    m.page(A)
    if raw:
        m.raw(999, "not JSON")
    else:
        m.frame(999, {"cmd": "abort"})
    r = run(tmp_path, [m], [attempt(A)])
    assert "m1 conn 999: 1 frame(s) on a connection with no open line" in r["findings"], r["findings"]
    assert r["frames_by_class"]["no open"] == 1 and r["frames"] == 2


def test_a_close_without_its_open_line_fails(tmp_path):
    m = Mock()
    m.page(A)
    m.lines.append({"kind": "close", "conn": 77, "t": m.tick()})
    assert run(tmp_path, [m], [attempt(A)])["findings"] == ["m1 conn 77: a close line without its open"]


def test_a_second_open_of_one_connection_fails_and_the_first_origin_stays(tmp_path):
    m = Mock()
    c = m.page(A)
    m.page(B)
    m.lines.append({"kind": "open", "conn": c, "origin": origin(B), "t": m.tick()})
    m.frame(c, {"cmd": "abort"})
    r = run(tmp_path, [m], [attempt(A, title="a"), attempt(B, title="b")])
    assert r["findings"] == [f"m1 conn {c}: a second open line — the first origin stays"]
    assert r["per_attempt"]["x.spec.ts › a [retry 0]"].get("abort") == 1
    assert "abort" not in r["per_attempt"]["x.spec.ts › b [retry 0]"]


# ── R373 VM-I18: the named connection without a cookie waives the origin only ─
def _no_cookie(tmp_path, frames, conns=1):
    m = Mock()
    m.page(A)
    for _ in range(conns):
        c = m.open(None)
        for f in frames:
            m.frame(c, f)
    return run(tmp_path, [m], [attempt(A, file=replay.NO_COOKIE_SPEC)])


def test_the_named_connection_is_recorded_with_its_frame(tmp_path):
    r = _no_cookie(tmp_path, replay.NO_COOKIE_FRAMES)
    assert r["verdict"] == "PASS", r["findings"]
    assert r["no_cookie"] == [{"where": f"{replay.NO_COOKIE_SPEC} › t [retry 0]", "instance": "m1", "conn": 2,
                               "frames": replay.NO_COOKIE_FRAMES}]
    assert r["frames_by_class"] == {"no-cookie exception": 1, "test": 1}


@pytest.mark.parametrize("frames, why", [
    ([{**replay.NO_COOKIE_FRAMES[0], "resume_armed": True}], "exactly"),     # a valid hello, but not ITS frame
    (replay.NO_COOKIE_FRAMES * 2, "exactly"),
    ([], "exactly"),
])
def test_the_named_connection_sends_exactly_its_frame(tmp_path, frames, why):
    f = _no_cookie(tmp_path, frames)["findings"]
    assert len(f) == 1 and "the named connection without a cookie" in f[0] and why in f[0], f


def test_a_malformed_frame_on_the_named_connection_is_judged_like_any_frame(tmp_path):
    f = _no_cookie(tmp_path, [{**replay.NO_COOKIE_FRAMES[0], "resume_armed": "yes", "stray": 1}])["findings"]
    assert any("hello carries undeclared fields ['stray']" in x for x in f), f
    assert any("hello the reader refuses ['resume_armed']" in x for x in f), f


def test_two_named_connections_in_one_attempt_fail(tmp_path):
    f = _no_cookie(tmp_path, replay.NO_COOKIE_FRAMES, conns=2)["findings"]
    assert f == [f"{replay.NO_COOKIE_SPEC} › t [retry 0]: 2 connections without a cookie — the exception names one"]


# ── R373: every attempt in the result ────────────────────────────────────────
def test_every_attempt_is_listed_one_without_a_page_too(tmp_path):
    m = Mock()
    m.page(A)
    r = run(tmp_path, [m], [attempt(A, title="a"), attempt(B, title="b", status="passed")])
    assert r["verdict"] == "PASS", r["findings"]
    assert r["per_attempt"]["x.spec.ts › b [retry 0]"] == {}
    assert [x for x in r["attempt_list"] if x["test"] == "tid-b"] == [
        {"name": "x.spec.ts › b [retry 0]", "test": "tid-b", "project": "e2e", "retry": 0, "instance": "m1",
         "status": "passed", "page": False, "frames": 0, "observed": "no page loaded at a mock, no frames"}]
    assert [x["observed"] for x in r["attempt_list"] if x["test"] == "tid-a"] == ["page loaded at its mock, 1 frame(s)"]


def test_two_attempts_of_one_file_and_title_keep_their_own_names(tmp_path):
    m = Mock()
    m.page(A)
    b = m.page(B)
    m.frame(b, {"cmd": "abort"})
    r = run(tmp_path, [m], [attempt(A), attempt(B)])
    assert r["verdict"] == "PASS", r["findings"]
    assert set(r["per_attempt"]) == {"x.spec.ts › t [retry 0] [e2e tid-a]", "x.spec.ts › t [retry 0] [e2e tid-b]"}
    assert r["per_attempt"]["x.spec.ts › t [retry 0] [e2e tid-b]"].get("abort") == 1


# ── R374: no line the logs hold is read past, no value a key cannot hold ─────
def _malformed(tmp_path, mutate):
    m = Mock()
    c = m.page(A)
    m.frame(c, {"cmd": "abort"})
    mutate(m)
    return run(tmp_path, [m], [attempt(A)])


def test_a_line_of_unknown_kind_is_a_finding_never_read_past(tmp_path):
    def mutate(m):
        m.lines[-1] = {**m.lines[-1], "kind": "Frame"}                     # the abort frame, misnamed
    r = _malformed(tmp_path, mutate)
    assert r["findings"] == ["run-1-m1.jsonl:5: a line of unknown kind 'Frame'"] and r["frames"] == 1


@pytest.mark.parametrize("line, why", [
    ({"kind": [], "t": 1}, "a line of unknown kind '[]'"),
    ({"kind": "frame", "conn": [], "msg": {"cmd": "abort"}, "t": 1}, "a line of kind frame without a connection number"),
    ({"kind": "open", "conn": [], "origin": None, "t": 1}, "a line of kind open without a connection number"),
    ({"kind": "close", "conn": {}, "t": 1}, "a line of kind close without a connection number"),
    ({"kind": "frame", "conn": True, "msg": {"cmd": "abort"}, "t": 1}, "a line of kind frame without a connection number"),
    ({"kind": "open", "conn": 50, "origin": None, "t": "x"}, "an open line without its time"),
])
def test_a_line_whose_keys_are_not_of_their_form_is_a_finding_not_a_crash(tmp_path, line, why):
    r = _malformed(tmp_path, lambda m: m.lines.append(line))
    assert r["findings"] == [f"run-1-m1.jsonl:6: {why}"], r["findings"]


@pytest.mark.parametrize("o", [
    {**origin(A), "test": []}, {**origin(A), "retry": {}}, {**origin(A), "retry": True}, {"infra": []},
])
def test_an_origin_whose_values_cannot_name_an_attempt_is_a_finding_not_a_crash(tmp_path, o):
    def mutate(m):
        m.open(o)
        m.http(o, path="/x")
    f = _malformed(tmp_path, mutate)["findings"]
    assert len(f) == 2 and ("an origin of no attempt of this run" in f[0] or "unnamed infrastructure" in f[0]) \
        and "without an origin of this run" in f[1], f


@pytest.mark.parametrize("bad", [
    "not json",
    "[1, 2]",
    json.dumps({"run": RUN, "event": "test-start", "testId": ["x"], "retry": 0, "file": "x.spec.ts", "title": "t",
                "project": "e2e", "instance": "m1", "t": 0}),
    json.dumps({"run": RUN, "event": "test-end", "testId": "tid-a", "retry": "0", "file": "x.spec.ts", "title": "t",
                "project": "e2e", "instance": "m1", "t": 5, "status": "passed"}),
    json.dumps({"run": RUN, "event": "bound", "instance": {}}),
])
def test_an_event_line_not_of_its_form_is_a_finding_not_a_crash(tmp_path, bad):
    m = Mock()
    m.page(A)
    d, ev = write(tmp_path, [m], [attempt(A)])
    ev.write_text(ev.read_text() + bad + "\n")
    r = replay.check(d, ev, RUN, [])
    assert r["verdict"] == "FAIL" and any(ev.name in f for f in r["findings"]), r["findings"]
