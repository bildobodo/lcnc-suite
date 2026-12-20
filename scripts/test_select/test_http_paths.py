"""Replay step 5b (http_paths.py): synthetic HTTP records and mock lines —
every class decided, and every finding red for its own reason (Codex R268,
R269, R389 D4, R390 VM389-01). The same cases run in the real browser in
e2e/http-paths.spec.ts with replay_http_expect.json."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import http_paths  # noqa: E402

RUN = "run-1"
KEY = ("t1", 0)
ATTEMPTS = {KEY: {"file": "x.spec.ts", "title": "a test", "project": "e2e", "instance": "m1", "status": "passed"}}
NAME = {KEY: "x.spec.ts › a test [retry 0]"}
BOUND = {"m1": {"port": 4500, "workerIndex": 0}, "m2": {"port": 4501, "workerIndex": 1}}
ORIGIN = {"run": RUN, "test": "t1", "project": "e2e", "retry": 0}
HOST = "localhost:4500"


class Rec:
    """A worker's HTTP record and the mock's lines, built line by line."""

    def __init__(self) -> None:
        self.lines = [{"t": 0, "k": "ctx", "ctx": "c1", "how": "fixture", **ORIGIN}]
        self.mock: list[tuple[str, dict]] = []
        self.opens: list[tuple[str, dict]] = []
        self.t = 0

    def req(self, rid: str, path: str, *, method: str = "GET", frm: str | None = None, at: str = "request",
            host: str = HOST, type_: str = "fetch", qkeys: list | None = None, t: int | None = None,
            page: Any = None) -> Rec:
        self.t += 1
        self.lines.append({"t": self.t if t is None else t, "k": "req", "ctx": "c1", "id": rid, "at": at, "method": method,
                           "host": host, "path": path, "qkeys": qkeys or [], "type": type_, "sw": False, "from": frm,
                           "route": None, "variant": None, **({"page": page} if page is not None else {})})
        return self

    def act(self, rid: str, act: str, **kw) -> Rec:
        self.lines.append({"t": self.t, "k": "act", "id": rid, "act": act, **kw})
        return self

    def end(self, rid: str, transport: str = "finished", status: int | None = 200) -> Rec:
        self.lines.append({"t": self.t, "k": "end", "id": rid, "transport": transport,
                           **({"status": status} if transport == "finished" else {"error": "net::ERR_ABORTED"})})
        return self

    def contact(self, path: str, req_id: str | None, *, served: str | None = "static", status: int | None = 200,
                method: str = "GET", qkeys: list | None = None, origin: dict | None = None, closed: bool = False,
                beacon: str | None = None) -> Rec:
        self.mock.append(("m1", {"kind": "http", "method": method, "path": path, "qkeys": qkeys or [],
                                 "origin": ORIGIN if origin is None else origin, "req_id": req_id, "status": status,
                                 "served": served, **({"closed": True} if closed else {}),
                                 **({"beacon": beacon} if beacon is not None else {})}))
        return self

    def closing(self, t: int, sw: int = 0, beacons: list | None = None) -> Rec:
        self.lines.append({"t": t, "k": "closing", "ctx": "c1", "sw": sw, **({"beacons": beacons} if beacons is not None else {})})
        return self

    def pageclosing(self, t: int, beacons: list, ctx: str = "c1", page: Any = None, nav: Any = None) -> Rec:
        self.lines.append({"t": t, "k": "pageclosing", "ctx": ctx, "beacons": beacons,
                           **({"page": page} if page is not None else {}), **({"nav": nav} if nav is not None else {})})
        return self

    def judge(self, tmp: Path, loaded: set | None = None, expect: list | None = None, close: bool = True,
              worker: int = 0) -> dict:
        d = tmp / "http"
        d.mkdir(exist_ok=True)
        lines = list(self.lines)
        # a finished run's record ends every context (the fixture's close)
        if close and not any(x["k"] == "closing" and x["ctx"] == "c1" for x in lines):
            lines.append({"t": self.t + 1, "k": "closing", "ctx": "c1", "sw": 0})
        # a line may be written by another worker's file (`_in`), all else by `worker`
        files: dict[int, list] = {}
        for x in lines:
            files.setdefault(x.get("_in", worker), []).append({k: v for k, v in x.items() if k != "_in"})
        for w, xs in files.items():
            (d / f"{RUN}-w{w}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in xs))
        return http_paths.judge(d, RUN, ATTEMPTS, NAME, BOUND, self.mock, self.opens, loaded or set(),
                                expect if expect is not None else [])


def served(rec: Rec, rid: str, path: str, **kw) -> Rec:
    return rec.req(rid, path).act(rid, "catch-all").contact(path, f"req:{rid}", **kw).end(rid)


def classes(res: dict) -> dict:
    return res["classes"]


# ── the classes ────────────────────────────────────────────────────────────

def test_a_forwarded_request_with_its_one_contact_is_served_and_the_fallback_is_not(tmp_path):
    rec = served(Rec(), "1", "/devices", served="handler")
    rec = served(rec, "2", "/g30", served="fallback")
    res = rec.judge(tmp_path)
    assert res["findings"] == [] and classes(res) == {"served": 1, "fallback": 1}
    assert res["fallback_paths"] == {"GET /g30": 1}


def test_replaced_fetched_and_aborted_by_the_spec(tmp_path):
    rec = Rec().req("1", "/devices").act("1", "handler").act("1", "fulfill", status=200).end("1")
    rec.req("2", "/devices").act("2", "handler").act("2", "fetch", op="f1").act("2", "fulfill", status=200, response=True)
    rec.contact("/devices", "fetch:f1", served="handler").end("2")
    rec.req("3", "/devices").act("3", "handler").act("3", "abort").end("3", "failed")
    res = rec.judge(tmp_path)
    assert res["findings"] == [] and classes(res) == {"aborted": 1, "replaced": 1, "fetched": 1}


def test_the_three_redirect_cases_of_r268_keep_their_verdicts(tmp_path):
    # 1: a server redirect — two contacts under the first id; its hop gets no route call
    rec = Rec().req("1", "/r").act("1", "catch-all").contact("/r", "req:1", status=302).contact("/t", "req:1")
    rec.req("2", "/t", frm="1").end("1", status=302).end("2")
    # 2: a synthetic 302 — the follow-up reaches the mock without an id
    rec.req("3", "/s").act("3", "handler").act("3", "fulfill", status=302).end("3", status=302)
    rec.req("4", "/t", frm="3").contact("/t", None).end("4")
    # 3: a fetch through a server redirect — two contacts under the fetch
    rec.req("5", "/r").act("5", "handler").act("5", "fetch", op="f9").act("5", "fulfill", status=200, response=True)
    rec.contact("/r", "fetch:f9", status=302).contact("/t", "fetch:f9").end("5")
    res = rec.judge(tmp_path)
    assert res["findings"] == []
    assert classes(res) == {"replaced": 1, "fetch-unknown": 1, "redirect-chain": 1, "redirect-hop": 2}
    assert res["idless_covered_by_synthetic_hops"] == 1


def test_closing_after_the_mark_held_by_a_spec_other_server_and_aborted_before_routing(tmp_path):
    rec = Rec().req("2", "/tool-table", t=10).act("2", "handler")
    rec.req("3", "/", host="localhost:4173", t=11).act("3", "catch-all").end("3")
    rec.req("4", "/telemetry", method="POST", type_="ping", t=12).end("4", "failed")
    rec.closing(40).req("1", "/g30", t=50).act("1", "catch-all")
    res = rec.judge(tmp_path)
    assert res["findings"] == []
    assert classes(res) == {"other-server": 1, "closing": 1, "held": 1, "aborted-early": 1}


def test_the_record_s_order_decides_closing_never_the_millisecond(tmp_path):
    # the proof gate at 371ead38: request, handler and mark in ONE millisecond —
    # the request came first, so its spec held it; the clock would say closing
    held = Rec().req("1", "/tool-table", t=7).act("1", "handler").closing(7)
    assert classes(held.judge(tmp_path)) == {"held": 1}
    late = Rec().closing(7).req("1", "/g30", t=7).act("1", "catch-all")
    assert classes(late.judge(tmp_path)) == {"closing": 1}
    # a request BEFORE the mark without an end and without a handler is no
    # closing request: it has no named path
    early = Rec().req("1", "/g30", t=8).act("1", "catch-all").closing(7)
    assert any("no named path" in f for f in early.judge(tmp_path)["findings"])


def test_a_request_of_a_closing_page_may_reach_the_mock_without_its_id_once(tmp_path):
    """The merge gate of 2026-12-17: the page asked for a font 13 ms after its
    context's closing mark. Closing had taken the routes off — no route call,
    no id, and the mock answered it."""
    font = "/static/Inter-Regular.woff"

    def late(*acts: str) -> Rec:
        rec = Rec().closing(7).req("1", font, t=20)
        for act in acts:
            rec.act("1", act)
        return rec
    res = late().contact(font, None).judge(tmp_path)
    assert res["findings"] == [] and classes(res) == {"closing": 1}
    assert (res["idless_covered_by_closing_requests"], res["idless_covered_by_synthetic_hops"]) == (1, 0)
    for why, rec in {
        "one contact each": late().contact(font, None).contact(font, None),
        "its own path": late().contact("/static/other.woff", None),
        "its own query": late().contact(font, None, qkeys=["v"]),
        "its route ran: the id went with it": late("catch-all").contact(font, None),
        "a request to another host": Rec().closing(7).req("1", font, host="localhost:4173", t=20).contact(font, None),
        "a request before the mark": Rec().req("1", font).act("1", "catch-all").end("1").closing(7).contact(font, None),
        # the one measured case is a read (R716 MT-I175): an unmarked POST
        # beside a late unrouted POST stays red — a beacon carries its mark
        "a POST is no read": Rec().closing(7).req("1", "/telemetry", method="POST", t=20).contact(
            "/telemetry", None, method="POST", served="fallback"),
    }.items():
        res = rec.judge(tmp_path)
        assert res["idless_covered_by_closing_requests"] == (1 if why == "one contact each" else 0), why
        assert any("reached the mock without an id" in f for f in res["findings"]), why


def test_the_firefox_ws_handshake_is_its_own_class_joined_by_its_id(tmp_path):
    rec = Rec().req("1", "/ws", type_="document").act("1", "catch-all")
    rec.opens.append(("m1", {"kind": "open", "conn": 1, "origin": ORIGIN, "req_id": "req:1"}))
    res = rec.judge(tmp_path)
    assert res["findings"] == [] and classes(res) == {"ws-handshake": 1} and res["ws_handshakes_joined"] == 1


# ── the findings, each red for its own reason ──────────────────────────────

@pytest.mark.parametrize("build,why", [
    # R390 VM389-01: the four red counter-cases of the redirect bound
    (lambda r: r.req("3", "/s").act("3", "handler").act("3", "fulfill", status=302).req("4", "/t", frm="3")
     .contact("/t", None).contact("/t", None), "no synthetic redirect hop of the attempt covers it"),
    (lambda r: r.req("3", "/s").act("3", "handler").act("3", "fulfill", status=302).req("4", "/t", frm="3")
     .contact("/t", None).contact("/other", None), "GET /other reached the mock without an id"),
    (lambda r: r.req("1", "/r").act("1", "catch-all").contact("/r", "req:1", status=302).contact("/t", "req:1")
     .req("2", "/t", frm="1").contact("/t", None), "GET /t reached the mock without an id"),
    (lambda r: r.req("1", "/devices").act("1", "handler").act("1", "continue").contact("/devices", None),
     "GET /devices reached the mock without an id"),
    # the synthetic bound needs the same query key names
    (lambda r: r.req("3", "/s").act("3", "handler").act("3", "fulfill", status=302).req("4", "/t", frm="3", qkeys=["a"])
     .contact("/t", None, qkeys=["b"]), "GET /t reached the mock without an id"),
    (lambda r: r.req("1", "/devices").act("1", "catch-all").contact("/devices", "req:99"), "under id req:99 the browser never recorded"),
    (lambda r: r.req("1", "/devices").act("1", "catch-all").contact("/devices", "fetch:f7"), "under fetch fetch:f7 no route recorded"),
    (lambda r: r.req("1", "/devices").act("1", "handler").act("1", "fulfill", status=200).contact("/devices", "req:1"),
     "fulfilled in the browser AND a contact under its id"),
    (lambda r: r.req("1", "/devices", at="route").act("1", "catch-all").contact("/devices", "req:1"), "its id was first given at the route"),
    (lambda r: r.req("1", "/devices?x=1").act("1", "catch-all").contact("/devices", "req:1"), "a query in the recorded path"),
    (lambda r: r.closing(5, sw=1), "service worker(s) at its close"),
    (lambda r: r.req("1", "/devices", t=1).act("1", "catch-all").end("1").closing(9), "no named path"),
])
def test_each_finding_is_red_for_its_own_reason(tmp_path, build, why):
    res = build(Rec()).judge(tmp_path)
    assert any(why in f for f in res["findings"]), res["findings"]


def test_a_page_loaded_at_its_mock_without_its_context_in_the_record_is_red(tmp_path):
    rec = Rec()
    rec.lines = []
    rec.req("1", "/")            # a request line without its context line
    rec.lines[0]["ctx"] = "c9"
    res = rec.judge(tmp_path, loaded={KEY})
    assert any("the HTTP record has no context of the attempt" in f for f in res["findings"])


def test_no_record_at_all_is_red(tmp_path):
    res = http_paths.judge(tmp_path / "none", RUN, ATTEMPTS, NAME, BOUND, [], [], set(), [])
    assert res["findings"] == [f"no HTTP record of run {RUN} in {tmp_path / 'none'}"]


def test_an_expectation_that_ran_and_was_not_seen_is_red(tmp_path):
    rec = served(Rec(), "1", "/devices", served="handler")
    expect = [{"file": "x.spec.ts", "title": "a test",
               "expect": [{"method": "GET", "path": "/devices", "class": "replaced", "n": 1}]}]
    res = rec.judge(tmp_path, expect=expect)
    assert res["findings"] == ["x.spec.ts › a test [retry 0]: GET /devices as replaced 0 time(s), expected 1"]
    expect[0]["expect"] = [{"method": "GET", "path": "/devices", "class": "served", "status": 404, "n": 1}]
    assert "as served 404 0 time(s)" in served(Rec(), "1", "/devices").judge(tmp_path, expect=expect)["findings"][0]
    expect[0]["expect"], expect[0]["covered"] = [], 1
    assert "covered by a synthetic hop, expected 1" in served(Rec(), "1", "/devices").judge(tmp_path, expect=expect)["findings"][0]


def test_the_shipped_expectations_name_only_tests_of_the_counter_case_spec():
    spec = (Path(__file__).resolve().parents[2] / "lcnc-webui/e2e/http-paths.spec.ts").read_text()
    for x in json.loads(http_paths.EXPECT.read_text()):
        assert x["file"] == "http-paths.spec.ts" and f'test("{x["title"]}"' in spec, x["title"]
        assert all(w["class"] in http_paths.CLASSES for w in x["expect"])


# ── R393: a contact proves the agreed response path, no more (VM-I28) ──────

def test_a_fetch_over_the_fallback_stays_a_fallback_and_a_closed_contact_proves_no_answer(tmp_path):
    rec = Rec().req("1", "/g30").act("1", "handler").act("1", "fetch", op="f1").act("1", "fulfill", status=200, response=True)
    rec.contact("/g30", "fetch:f1", served="fallback").end("1")
    rec.req("2", "/devices").act("2", "handler").act("2", "fetch", op="f2").act("2", "fulfill", status=200)
    rec.contact("/devices", "fetch:f2", served=None, status=None, closed=True).end("2")
    rec.req("3", "/devices").act("3", "catch-all").contact("/devices", "req:3", served=None, status=None, closed=True)
    rec.end("3", "failed")
    res = rec.judge(tmp_path)
    assert res["findings"] == []
    assert classes(res) == {"fetch-fallback": 1, "fetch-unknown": 1, "contact-closed": 1}
    assert not set(res["classes"]) & http_paths.EVIDENCE


def test_a_redirect_chain_with_one_contact_left_stays_unknown(tmp_path):
    # a server 302; the second hop fails before it reaches the mock — one
    # contact under the chain's id is still no single direct answer (R269)
    rec = Rec().req("1", "/r").act("1", "catch-all").contact("/r", "req:1", status=302)
    rec.req("2", "/t", frm="1").end("2", "failed")
    res = rec.judge(tmp_path)
    assert res["findings"] == [] and classes(res) == {"redirect-chain": 1, "redirect-hop": 1}


def test_no_member_of_a_redirect_chain_is_evidence_not_even_a_routed_hop(tmp_path):
    # a hop that got a route call and one contact (R269: every member of a chain)
    rec = Rec().req("1", "/r").act("1", "catch-all").contact("/r", "req:1", status=302)
    rec.req("2", "/t", frm="1").act("2", "catch-all").contact("/t", "req:2", served="handler").end("2")
    rec.req("3", "/r2").act("3", "catch-all").contact("/r2", "req:3", status=302)
    rec.req("4", "/t2", frm="3").act("4", "handler").act("4", "fetch", op="f4").act("4", "fulfill", status=200, response=True)
    rec.contact("/t2", "fetch:f4", served="handler").end("4")
    res = rec.judge(tmp_path)
    assert res["findings"] == []
    assert classes(res) == {"fetch-unknown": 1, "redirect-chain": 3}
    assert not set(res["classes"]) & http_paths.EVIDENCE


# ── R393: a rewrite is no evidence of the original route (VM-I29) ──────────

def test_a_recorded_rewrite_is_its_own_class_and_an_unrecorded_one_is_red(tmp_path):
    rec = Rec().req("1", "/g30").act("1", "handler")
    rec.act("1", "continue", to={"changed": True, "method": "GET", "host": HOST, "path": "/devices", "route": "GET /devices"})
    rec.contact("/devices", "req:1", served="handler").end("1")
    res = rec.judge(tmp_path)
    assert res["findings"] == [] and classes(res) == {"rewritten": 1}
    hidden = Rec().req("1", "/g30").act("1", "handler").act("1", "continue").contact("/devices", "req:1", served="handler").end("1")
    res = hidden.judge(tmp_path)
    assert classes(res) == {"rewritten": 1}
    assert any("its contact is GET /devices with no recorded rewrite" in f for f in res["findings"])


def test_the_same_path_encoded_in_the_browser_and_decoded_at_the_mock_is_no_rewrite(tmp_path):
    rec = Rec().req("1", "/..%2f..%2fx").act("1", "catch-all").contact("/../../x", "req:1", served="403", status=403).end("1")
    res = rec.judge(tmp_path)
    assert res["findings"] == [] and classes(res) == {"served": 1}


# ── R393: the record is bound before it is judged (VM-I30) ─────────────────

@pytest.mark.parametrize("build,why,kw", [
    (lambda r: r.lines.__setitem__(0, {**r.lines[0], "project": "firefox-core"}) or r, "names project 'firefox-core'", {}),
    (lambda r: r.req("1", "/devices").act("1", "catch-all").act("9", "fulfill", status=200).end("9"),
     "of a request the record never saw (9)", {}),
    (lambda r: r.req("1", "/devices").act("1", "catch-all").req("1", "/g30"), "a second request line", {}),
    (lambda r: r.req("1", "/devices").act("1", "catch-all").contact("/devices", "req:1", served="handler").end("1"),
     "no closing mark", {"close": False}),
    (lambda r: r.req("1", "/devices").act("1", "catch-all").contact("/devices", "req:1", served="handler",
                                                                      origin={**ORIGIN, "test": "t9"}).end("1"),
     "its contact carries another origin", {}),
    (lambda r: r, "a record of worker 999, which no mock of this run was bound to", {"worker": 999}),
    (lambda r: r.lines.__setitem__(0, {**r.lines[0], "run": "other-run"}) or r, "a context of run 'other-run'", {}),
])
def test_a_damaged_or_foreign_record_is_red(tmp_path, build, why, kw):
    res = build(Rec()).judge(tmp_path, **kw)
    assert any(why in f for f in res["findings"]), res["findings"]


# ── R394: a query rewrite, and the binding of every line (VM-I29, VM-I30) ──

def test_a_rewrite_of_the_query_alone_is_rewritten_and_the_same_url_passed_on_is_not(tmp_path):
    rec = Rec().req("1", "/upload", method="POST", qkeys=["overwrite"]).act("1", "handler")
    rec.act("1", "continue", to={"changed": True, "method": "POST", "host": HOST, "path": "/upload",
                                 "route": "POST /upload", "variant": "overwrite=0"})
    rec.contact("/upload", "req:1", served="fallback", method="POST", qkeys=["overwrite"]).end("1")
    rec.req("2", "/devices").act("2", "handler").act("2", "continue").contact("/devices", "req:2", served="handler").end("2")
    res = rec.judge(tmp_path)
    assert res["findings"] == [] and classes(res) == {"rewritten": 1, "served": 1}


def _request_line_elsewhere(r: Rec) -> Rec:
    r.req("1", "/devices").act("1", "catch-all").contact("/devices", "req:1", served="handler").end("1")
    next(x for x in r.lines if x["k"] == "req").update(_in=1)
    return r


def _predecessor_in_another_context(r: Rec) -> Rec:
    r.lines.append({"t": 0, "k": "ctx", "ctx": "c2", "how": "new", **ORIGIN})
    r.req("1", "/r")
    r.lines[-1]["ctx"] = "c2"
    r.req("2", "/t", frm="1")
    r.lines.append({"t": 9, "k": "closing", "ctx": "c2", "sw": 0})
    return r


@pytest.mark.parametrize("build,why", [
    # a line of the request in the file of ANOTHER, validly bound worker
    (lambda r: r.req("1", "/devices").act("1", "catch-all").contact("/devices", "req:1", served="handler").end("1")
     .lines[-2].update(_in=1) or r, "written by worker 1, the request's is 0"),
    (lambda r: _request_line_elsewhere(r), "request 1: written by worker 1, its context by worker 0"),
    (lambda r: r.req("2", "/t", frm="9").end("2"), "its redirect predecessor 9 was never recorded"),
    (lambda r: _predecessor_in_another_context(r), "its redirect predecessor 1 belongs to another context"),
    (lambda r: r.req("1", "/devices").act("1", "handler").act("1", "fulfill", status=200)
     .lines.append({"t": 1, "k": "fetched", "id": "1", "op": "f9", "status": 200}) or r, "a fetched line of no fetch it opened"),
    (lambda r: r.req("1", "/devices").act("1", "catch-all").contact("/devices", "req:1", served="handler").end("1").end("1", "failed"),
     "a second end line"),
])
def test_every_line_and_reference_is_bound(tmp_path, build, why):
    res = build(Rec()).judge(tmp_path)
    assert any(why in f for f in res["findings"]), res["findings"]


N1 = "0f1e2d3c-4b5a-4968-8776-655443322110"
N2 = "1f1e2d3c-4b5a-4968-8776-655443322111"


def test_an_unload_beacon_of_a_closing_page_is_covered_by_its_mark_alone(tmp_path):
    """Gate g-r714 (lifecycle.spec, page.close()): two POST /telemetry reached
    the mock without an id and without any request line — Chromium sent the
    page's unload beacons after its interception was gone. The record marks
    the closing page's beacons and names the nonce in its mark; the mark
    covers each such contact by identity, once."""
    def beacons(*marks: str, page: bool = True) -> Rec:
        rec = Rec()
        rec = rec.pageclosing(5, [N1]) if page else rec.closing(5, beacons=[N1])
        for m in marks:
            rec.contact("/telemetry", None, method="POST", qkeys=["e2e_beacon"], served="handler", beacon=m)
        return rec
    for page in (True, False):
        res = beacons(f"{N1}.1", f"{N1}.2", page=page).judge(tmp_path)
        assert res["findings"] == [], (page, res["findings"])
        assert res["idless_covered_by_beacon_marks"] == 2
    for why, rec in {
        "the same mark twice": beacons(f"{N1}.1", f"{N1}.1"),
        "a nonce no mark wrote": beacons(f"{N2}.1"),
        "no mark at all (the g-r714 record)": Rec().pageclosing(5, [N1]).contact(
            "/telemetry", None, method="POST", served="handler"),
        "a GET is no beacon": Rec().pageclosing(5, [N1]).contact(
            "/static/x.woff", None, qkeys=["e2e_beacon"], beacon=f"{N1}.1"),
        "a mark of no form": beacons(f"{N1}.0"),
    }.items():
        assert any("reached the mock" in f for f in rec.judge(tmp_path)["findings"]), why


def test_a_beacon_mark_of_another_attempt_covers_nothing(tmp_path):
    rec = Rec()
    rec.lines.append({"t": 1, "k": "ctx", "ctx": "c2", "how": "new", **{**ORIGIN, "test": "t2"}})
    rec.pageclosing(5, [N1], ctx="c2").lines.append({"t": 6, "k": "closing", "ctx": "c2", "sw": 0})
    rec.contact("/telemetry", None, method="POST", qkeys=["e2e_beacon"], served="handler", beacon=f"{N1}.1")
    attempts = {**ATTEMPTS, ("t2", 0): {**ATTEMPTS[KEY], "title": "another"}}
    d = tmp_path / "http"
    d.mkdir()
    lines = rec.lines + [{"t": 9, "k": "closing", "ctx": "c1", "sw": 0}]
    (d / f"{RUN}-w0.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    res = http_paths.judge(d, RUN, attempts, {**NAME, ("t2", 0): "another"}, BOUND, rec.mock, rec.opens, set(), [])
    assert any("reached the mock without an id" in f for f in res["findings"])


@pytest.mark.parametrize("beacons, why", [
    ("x", "no list of nonces"), (["not-a-nonce"], "no list of nonces"), ([N1, N1], "written twice"),
])
def test_a_damaged_beacon_list_is_red(tmp_path, beacons, why):
    res = Rec().pageclosing(5, beacons).judge(tmp_path)
    assert any(why in f for f in res["findings"]), res["findings"]



def _mark(rec: Rec, mark: str | None, req_id: str | None = None, *, method: str = "POST", closed: bool = False) -> Rec:
    """A contact at /telemetry carrying the beacon key and, unless None, its mark."""
    return rec.contact("/telemetry", req_id, method=method, qkeys=["e2e_beacon"], served=None if closed else "fallback",
                       status=None if closed else 200, closed=closed, beacon=mark)


def test_one_mark_reaches_the_mock_once_under_an_id_or_without(tmp_path):
    """Codex R716 MT-I174: a POST the catch-all routed carries the mark too.
    The mark is counted over EVERY contact before the split by id: the routed
    contact keeps its id, the mark covers nothing more — in either order."""
    def routed(rec: Rec, mark: str) -> Rec:
        rec.req("a", "/telemetry", method="POST", qkeys=["e2e_beacon"], t=2).act("a", "catch-all")
        return _mark(rec, mark, "req:a").end("a")
    m1 = f"{N1}.1"
    for order in ("routed first", "id-less first"):
        rec = Rec().pageclosing(1, [N1])
        rec = _mark(routed(rec, m1), m1) if order == "routed first" else routed(_mark(rec, m1), m1)
        res = rec.judge(tmp_path)
        assert f"beacon mark '{m1}' reached the mock 2 times — a send reaches it once" in res["findings"], order
        assert any("without an id" in f and "reached the mock 2 times" in f for f in res["findings"]), order
        assert res["classes"] == {"fallback": 1} and res["idless_covered_by_beacon_marks"] == 0, order
    # the control: two numbers of the same page — the routed one by its id, the id-less one by its mark
    res = _mark(routed(Rec().pageclosing(1, [N1]), m1), f"{N1}.2").judge(tmp_path)
    assert res["findings"] == [] and res["classes"] == {"fallback": 1}
    assert res["idless_covered_by_beacon_marks"] == 1


def test_a_routed_beacon_needs_no_closing_mark(tmp_path):
    """Firefox's unloadInContext marks the beacons with its OWN nonce while the
    context lives: they reach the mock under their ids (208 marked POSTs in
    each of the gates g-r713, g-r714, mg-r714, none without an id). An
    assigned contact needs no closing mark."""
    rec = Rec().req("a", "/telemetry", method="POST", qkeys=["e2e_beacon"]).act("a", "catch-all")
    res = _mark(rec, f"{N2}.1", "req:a").end("a").judge(tmp_path)
    assert res["findings"] == [] and res["classes"] == {"fallback": 1}


def test_a_marked_contact_is_decided_by_its_mark_alone(tmp_path):
    """Codex R716 MT-I175: a mark of a foreign nonce, of no form, on a GET, or a
    second mark beside one late request line fell into the closing cover. A
    contact carrying the mark's key or field is decided by the mark ALONE —
    nothing else covers it; the nonce and the mark are the canonical
    randomUUID() form over the whole string."""
    def late(method: str = "POST") -> Rec:
        return Rec().closing(1, beacons=[N1]).req("a", "/telemetry", method=method, qkeys=["e2e_beacon"], t=2)
    good = f"{N1}.1"
    no_form, foreign = "of no form", "of a nonce no closing mark of its attempt wrote"
    late_get_key = Rec().closing(1).req("a", "/static/x.woff", qkeys=["e2e_beacon"], t=2).contact(
        "/static/x.woff", None, qkeys=["e2e_beacon"])
    for why, (rec, reason) in {
        "a foreign nonce": (_mark(late(), f"{N2}.1"), foreign),
        "number zero": (_mark(late(), f"{N1}.0"), no_form),
        "a GET": (_mark(late("GET"), good, method="GET"), "a beacon is a POST"),
        "a second mark beside one late line": (_mark(_mark(late(), good), f"{N2}.1"), foreign),
        "the key without its mark": (_mark(late(), None, closed=True), "without its mark"),
        "a read with the key beside a late read with it": (late_get_key, "without its mark"),
        "36 dashes": (_mark(Rec().pageclosing(1, ["-" * 36]), "-" * 36 + ".1"), no_form),
        "a trailing newline": (_mark(Rec().pageclosing(1, [N1]), good + "\n"), no_form),
        "upper case": (_mark(Rec().pageclosing(1, [N1.upper()]), f"{N1.upper()}.1"), no_form),
        "not version 4": (_mark(Rec().pageclosing(1, [N1[:14] + "1" + N1[15:]]), f"{N1[:14]}1{N1[15:]}.1"), no_form),
        "a leading zero": (_mark(Rec().pageclosing(1, [N1]), f"{N1}.01"), no_form),
    }.items():
        res = rec.judge(tmp_path)
        assert res["idless_covered_by_closing_requests"] == 0, (why, res)
        assert any("reached the mock without an id" in f and reason in f for f in res["findings"]), (why, res["findings"])
    # a contact closed before its answer keeps its mark (the mock's close branch): its mark covers it
    res = _mark(late(), good, closed=True).judge(tmp_path)
    assert res["findings"] == [] and res["idless_covered_by_beacon_marks"] == 1


@pytest.mark.parametrize("nonce", ["-" * 36, "0F1E2D3C-4B5A-4968-8776-655443322110", "0f1e2d3c-4b5a-4968-8776-655443322110\n"])
def test_a_nonce_of_another_form_is_no_nonce(tmp_path, nonce):
    res = Rec().pageclosing(5, [nonce]).judge(tmp_path)
    assert any("no list of nonces" in f for f in res["findings"]), res["findings"]


def test_a_read_of_a_closed_page_may_reach_the_mock_without_its_id_once(tmp_path):
    """Merge gate mg-joint3 (2026-12-20, lifecycle.spec "a reload and a closed
    tab say going away"): the page asked for a font 1 ms after its own
    page.close() mark and 110 ms before its context's — no route call, no
    end, and the mock answered it without an id. The close mark names the
    page, the request names its page: a GET of THAT page with no route call
    after the mark is a closing read and covers one id-less GET."""
    font = "/static/Inter-Regular.woff"

    def closed(page: Any = "w0.p1", *, mark_page: Any = "w0.p1", nav: Any = None, before: bool = False,
               acts: tuple = ()) -> Rec:
        rec = Rec()
        if before:
            rec.req("1", font, page=page)
        rec.pageclosing(5, [], page=mark_page, nav=nav)
        if not before:
            rec.req("1", font, page=page, t=20)
        for act in acts:
            rec.act("1", act)
        return rec.contact(font, None)
    res = closed().judge(tmp_path)
    assert res["findings"] == [] and classes(res) == {"closing": 1}, res["findings"]
    assert res["idless_covered_by_closing_requests"] == 1
    for why, rec in {
        "another page's request (a page that lives on)": closed(page="w0.p2"),
        "a request naming no page": closed(page=None),
        "a close mark naming no page": closed(mark_page=None),
        "a reload's mark: the page lives on": closed(nav="reload"),
        "a goto's mark: the page lives on": closed(nav="goto"),
        "a request before the mark": closed(before=True),
        "its route ran: the id went with it": closed(acts=("catch-all",)),
    }.items():
        res = rec.judge(tmp_path)
        assert res["idless_covered_by_closing_requests"] == 0, why
        assert any("reached the mock without an id" in f for f in res["findings"]), why


def test_a_reload_s_mark_covers_its_marked_beacon(tmp_path):
    """Merge gate mg-joint3: the reload's unload beacon (POST /telemetry,
    type ping) was held in the interception, failed in the page and reached
    the mock id-less at the page's later close — unmarked. A reload and a
    goto now mark the page's beacons first; the mark's nonce covers the
    marked contact by identity, as a close mark's does."""
    def left(nav: str, mark: str) -> Rec:
        return Rec().pageclosing(5, [N1], page="w0.p1", nav=nav).contact(
            "/telemetry", None, method="POST", qkeys=["e2e_beacon"], served="handler", beacon=mark)
    for nav in ("reload", "goto"):
        res = left(nav, f"{N1}.1").judge(tmp_path)
        assert res["findings"] == [] and res["idless_covered_by_beacon_marks"] == 1, (nav, res["findings"])
        assert any("reached the mock" in f for f in left(nav, f"{N2}.1").judge(tmp_path)["findings"]), nav
    # the mg-joint3 record itself: the reload's beacon unmarked
    res = Rec().pageclosing(5, [], page="w0.p1").contact("/telemetry", None, method="POST", served="fallback").judge(tmp_path)
    assert any("reached the mock without an id" in f for f in res["findings"])


@pytest.mark.parametrize("build, why", [
    (lambda: Rec().pageclosing(5, [], page="w0.p1", nav="back"), "of no known navigation"),
    (lambda: Rec().pageclosing(5, [], page=7), "whose page is of no form"),
    (lambda: Rec().req("1", "/x", page=7).act("1", "catch-all").contact("/x", "req:1").end("1"), "a page of no form"),
])
def test_a_page_of_no_form_or_an_unknown_navigation_is_red(tmp_path, build, why):
    assert any(why in f for f in build().judge(tmp_path)["findings"]), why
