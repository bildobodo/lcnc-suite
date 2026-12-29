"""pytest bootstrap: install the fake linuxcnc before any test imports gateway.

Harmless under plain `unittest` (conftest is a pytest concept and isn't loaded
there) — the gateway test modules also call fake_linuxcnc.install() at their top
so they work under either runner.

The host's LinuxCNC is not the test session's connection (package 2b): the
gateway connects (at import, on a WS connect, in the poller) when it finds a
live ``linuxcncsvr`` and its NML answers — on the dev box the running sim:
the instance through the host's /proc, the NML through a subprocess with the
REAL binding (``_nml_connectable``) — and the fake binding then published a
Link. Every test that read it passed here and failed on a host without
LinuxCNC (CI, 999a8ca9: eight tests whose passes rested on it or on a
connection an earlier test left behind). In the test session the HOST's
/proc never yields an instance (fake_linuxcnc.isolate_host, part of
install(): a run without this conftest is deaf to the host too) and the
host's NML never answers — as on CI; a test's own /proc tree (test_session_bind) is read as before; a test
that needs a connection installs its own (link_fixture.connect_fake), one
that connects through the gateway's own path patches ``_get_lcnc_pid`` /
``_nml_connectable`` (gw_instance) and restores the Link (link_fixture.restore_after).
"""
import gc
import sys
import types

import pytest

import fake_linuxcnc
import gateway_source

fake_linuxcnc.install()


def _host_nml_unreachable() -> bool:
    return False


#: What the gateway keeps of ONE connection (_link_changed) and the
#: time it stays quiet for: after a test they are what they were before it. A
#: limit read under one test's machine refused the jogs of whichever file came
#: next (test_compensation before test_jog_admission) — by the order alone.
KEPT_PER_LINK = ("_nc_files_dir", "_tool_tbl_path", "_tool_tbl_ini", "_coord_inst", "_coord_cfg", "_quiet_from",
                 "_no_more_writers", "_ini_of_the_last")      # and all of gw_facts._session


class _Held(types.ModuleType):
    """A part of the gateway whose names are all there: a test's replacement
    goes where the name lives, or it says so (refactoring R0, Codex R857
    MT857-02). A name that moved to another part would else be made anew here
    by `gateway._x = …`, `setattr` or a restore — and nobody would ask it.

    What the parts IMPORT (`_trace`, `asyncio`) each has under the same name
    for the same thing (gateway_source.faults): replaced in one, it is
    replaced in all of them, as in the one file they were."""

    def __setattr__(self, name: str, value: object) -> None:
        if name not in self.__dict__ and not name.startswith("__"):
            raise AttributeError(f"{self.__name__} has no `{name}`: a replacement there reaches nobody "
                                 "(gateway_source.joined().owners() says who has it)")
        super().__setattr__(name, value)
        for other in () if name.startswith("__") else _parts():
            if other is not self and name in other.__dict__:
                types.ModuleType.__setattr__(other, name, value)


def _parts() -> list:
    return [m for n, m in list(sys.modules.items())
            if isinstance(m, types.ModuleType) and "." not in n and gateway_source.is_part(f"{n}.py")]


def hold(module: types.ModuleType) -> None:
    if type(module) is types.ModuleType:
        module.__class__ = _Held


class _DirectCall:
    """The right of a test that calls a handler or a write itself (admission
    package stage 3a): no reader received a frame there, so the test says it —
    every write may go out. What runs through the gateway's reader, its
    worker or a follow-up sets its own right and is judged by that; a thread
    a test starts itself carries none and is refused, as in the product."""
    name = "a test's direct call"

    def refusal(self, *_args: object, **_kw: object) -> None:
        return None


def pytest_collection_finish() -> None:
    """Every test module and test is loaded now and stays: a full collection
    would go through all of it again and stop a test for up to half a second
    (measured in CI) — longer than a jog lease lives."""
    gc.collect()
    gc.freeze()


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    """In the runner's own context, before the test object is made: an
    IsolatedAsyncioTestCase copies its context when it is created."""
    for module in _parts():
        hold(module)
    gw_state = sys.modules.get("gw_state")
    if gw_state is not None:
        gw_state._write_right.set(_DirectCall())


def _session_as_found(caches):
    """Puts back every value of the Link's caches, and into the containers
    what was in them (they stay the same objects)."""
    values = {name: getattr(caches, name) for name in caches.ONE}
    contents = [(c, c.copy()) for c in (getattr(caches, name) for name in caches.__slots__ if name not in caches.ONE)]

    def back():
        for name, was in values.items():
            setattr(caches, name, was)
        for container, held in contents:
            container.clear()
            container.update(held)
    return back


@pytest.fixture(autouse=True)
def _no_host_nml_and_the_connection_as_found(request):
    """Per test: the host's NML never answers (``gw_instance._nml_connectable``
    is False unless the test patches it — a test that saves and restores it
    restores this), and no test leaves a connection behind for the next:
    the gateway's published Link after a test is the one before it — a
    test that connects goes through link_fixture (restored) or restores
    itself. A start's claim on the program source ends only on a status that
    proves the command done; a test that starts something ends without one, so
    the claims after a test are the ones before it."""
    gw, known, gw_state, gw_instance, gw_start, gw_lane, gw_drift, gw_turn, gw_scan = (
        sys.modules.get(name) for name in ("gateway", "gw_facts", "gw_state", "gw_instance", "gw_start", "gw_lane",
                                           "gw_drift", "gw_turn", "gw_scan"))
    saved_probe = saved_writer = before = source_before = trip_before = None
    read_ini = stop_limits = status_basis = None
    claims_before: list = []
    kept = {name: (held, getattr(held, name)) for name in KEPT_PER_LINK for held in _parts() if name in vars(held)}
    session = None if known is None else _session_as_found(known._session)
    if gw is not None and known is not None and gw_instance is not None:
        saved_probe, saved_writer = gw_instance._nml_connectable, gw_instance._start_writer
        # never a process at the host's LinuxCNC
        gw_instance._start_writer = lambda _instance: link_fixture.writer(sys.modules["linuxcnc"].command())
        gw_instance._nml_connectable = _host_nml_unreachable
        core = sys.modules["gw_link"]
        before = core._link
        claims_before = list(gw_start._source_claims)
        trip_before = gw_state._unacked_trip
        # the gateway's own message source (F-FLOOD) is the reader's stream —
        # in a test there is no reader: a connection the test makes through
        # the gateway's own path (try_connect_lcnc) carries a READY test
        # source over a fake channel; the product's stays as it was
        import link_fixture
        source_before = gw._message_source
        gw._message_source = link_fixture.source()
        read_ini = known._read_ini_config
        known._read_ini_config = link_fixture.speeds_unbounded(read_ini)
        stop_limits = gw._stop_limits
        gw._stop_limits = link_fixture.stop_limits_unbounded(stop_limits)
        status_basis = gw._status_basis
        gw._status_basis = link_fixture.basis_by_hand(status_basis)
        # a Link whose installation facts were read by an earlier command: the
        # thread beside the lock for the first one is a test's own (COLD_FACTS)
        facts = gw_turn._facts_in_memory
        if not getattr(request.cls or request.module, "COLD_FACTS", False):
            gw_turn._facts_in_memory = lambda: True
        # … the kinematics' declaration among them: unread it closes what asks
        # for a machine that cannot tilt (test_admission_fields
        # TestTheDeclarationIsRead reads for real)
        kins_read = known._kins_are_read
        known._kins_are_read = lambda: True
        # a consumer failure a test caused never reaches another test's settle (MT-I67)
        gw_state._err_notes.failed.clear()
        # an action one test began and no status ended runs out later — and would
        # open a drift decision in the middle of another test
        gw_lane._actions = type(gw_lane._actions)()
        gw_drift._drift_decision = {"state": "none", "gen": [0, 0], "round": gw_drift._dd_round, "why": "start"}
        gw_drift._dd_prev_idle = None
        # an ON one test sent is no ON of the next, nor is a scan it let end
        gw_state._comp_open = gw_state._comp_owed = None
        gw_scan._scan_looks, gw_scan._scan_owed, gw_scan._scan_waits = False, None, None
        link_fixture.SHARED_READS.clear()
        link_fixture.AGED_WAITS.clear()
        link_fixture.RESTS = getattr(request.module, "CONTROLLER_RESTS", False) is True
    yield
    if gw is not None and known is not None:
        gw_instance._nml_connectable, gw_instance._start_writer = saved_probe, saved_writer
        known._read_ini_config = read_ini
        gw._stop_limits = stop_limits
        gw._status_basis = status_basis
        gw_turn._facts_in_memory = facts
        known._kins_are_read = kins_read
        for name, (held, was) in kept.items():
            setattr(held, name, was)
        session()
    gw = sys.modules.get("gateway")
    if gw is not None and "link_fixture" in sys.modules:
        import link_fixture
        read, link_fixture.SHARED_READS[:] = sorted(set(link_fixture.SHARED_READS)), []
        shared = f"a thread that writes read the shared status: {', '.join(read)}" if read else None
        waited, link_fixture.AGED_WAITS[:] = sorted(set(link_fixture.AGED_WAITS)), []
        aged = ("a write's decision waited after its image was taken: " + "; ".join(waited[:5])
                if waited else None)
    else:
        shared = aged = None
    if gw is not None:
        gw_start._source_claims[:] = claims_before
    if gw is not None and core._link is not before:
        leaked = core._link
        with core._link_lock:
            core._link = before
        raise AssertionError(f"the test left the gateway's connection changed: {before!r} -> {leaked!r}")
    if gw is not None and source_before is not None:
        gw._message_source = source_before
    if gw is not None and gw_state._unacked_trip is not trip_before:
        # every later test that arms would be refused ("Safety trip not
        # acknowledged"), far from its cause (CI of 2026-12-17)
        left, gw_state._unacked_trip = gw_state._unacked_trip, trip_before
        raise AssertionError(f"the test left a safety trip behind: {trip_before!r} -> {left!r}")
    if gw is not None:
        gw_state._err_notes.failed.clear()
    # what decides a write is one poll of the write's own channel (Codex R695
    # MT-I145): the shared one may change between two fields
    assert shared is None, shared
    # … and nothing waits between that poll and the write (Codex R749
    # MT-I208/209: the store's lock, an INI read after the image)
    assert aged is None, aged
