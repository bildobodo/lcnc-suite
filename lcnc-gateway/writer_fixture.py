"""Test support (button gates BG-14): the writer of a protected HTTP write.

Program, macro and tool-table writes and the protected settings name their
WebSocket connection (`conn_key`) and are admitted at the commit — an armed,
connected writer and, for the tool table, a FRESH reader with no tool change
asking for a tool. A test of such a route registers one here; its conn_key
is what the route receives (`x_conn_key=` or the X-Conn-Key header).
"""
from unittest import mock

from starlette.types import Message
from starlette.websockets import WebSocket, WebSocketDisconnect

import gateway
import gw_link
import gw_state
import gw_start
import link_fixture
from tool_io_fixture import READER_AT_REST, publish_reader
from ws_fanout import ClientState


async def _gone_receive() -> Message:
    raise WebSocketDisconnect(code=1006)


async def _gone_send(message: Message) -> None:
    raise WebSocketDisconnect(code=1006)


def no_socket() -> WebSocket:
    """The writer's connection in a test has no socket: a real starlette
    WebSocket whose receive and send fail the way a dropped connection does
    (WebSocketDisconnect 1006, which every send path of the gateway expects)
    — never a None where the gateway's ClientState holds a WebSocket. The
    tests never send to it; a path that did fails loudly."""
    return WebSocket({"type": "websocket", "path": "/ws", "headers": [], "client": ("test-writer", 0)},
                     receive=_gone_receive, send=_gone_send)


def armed_writer(testcase, *, tool_change=False) -> str:
    """Register an armed connection for the test's duration and return its
    conn_key. `tool_change`: the fresh reader's tool-change pin (None = do
    not touch the reader). No start claim is open meanwhile: the status
    poller that releases them never runs in a test, so earlier tests leave
    theirs behind (restored afterwards)."""
    claims = list(gw_start._source_claims)
    gw_start._source_claims.clear()
    testcase.addCleanup(lambda: gw_start._source_claims.__setitem__(slice(None), claims))
    client = ClientState(ip="test-writer", ws=no_socket(), armed=True)
    slot = -(id(client) % 1_000_000) - 1   # negative: never a real client id
    gw_state._clients[slot] = client
    testcase.addCleanup(gw_state._clients.pop, slot, None)
    # an idle interpreter, read now (the admission polls the connection's
    # stat): on the TEST's connection — without one the admission answers
    # "Machine state unknown", which no writer test means (package 2b: this
    # used to skip silently and rest on a connection left behind)
    stat = gw_link._stat_now()
    if stat is None:
        raise AssertionError("armed_writer: no connection installed — connect_fake first")
    now = dict(interp_state=gateway.linuxcnc.INTERP_IDLE, inpos=True, current_vel=0.0, pocket_prepped=-1)
    for name, value in now.items():     # idle, standing, no tool prepared
        p = mock.patch.object(stat, name, value, create=True)
        p.start()
        testcase.addCleanup(p.stop)
    if tool_change is not None:
        # the snapshot the admission takes whole, and (a test that fakes the
        # single reads) these pins over what it reads already
        inner = gw_state._reader_get
        read = {**READER_AT_REST, "tool_change": tool_change}
        state = gw_state._hal_bridge.reader_state()
        publish_reader(testcase, gateway, {**(state[0] if state else {}), **read})
        for name, value in (("_reader_is_stale", lambda: False),
                            ("_reader_get", lambda f: read[f] if f in read else inner(f))):
            p = mock.patch.object(link_fixture.home(name), name, value)
            p.start()
            testcase.addCleanup(p.stop)
    return client.conn_key
