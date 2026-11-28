"""A connection's settings reconcile — the ONE path a settings change takes to
an open connection (plan checks v3 §1, Codex R515 rest A, R516 rest A).

The status loop calls it at the TOP of every iteration, for every connection
— visible or hidden, with or without a LinuxCNC link, with or without a new
poll generation — before any of the loop's early `continue`s: a device
switched off from another tab must reach a hidden tab computing a check
(operator 2026-11-26: the check runs through; "off" must still mean no
worker). The rules:

1. Only a connection whose hello was handled AND whose settings_init went
   out (`settings_ready` — a reconcile racing the hello's bind once sent the
   template's view first), and only while no send of this connection is in
   flight (`send_pending`). Otherwise nothing — the next iteration tries again.
2. The store's version `v` is read BEFORE the view, so the view is at least
   as new as `v`; only `v` is booked, never a version that appeared during an
   await. One integer compare per iteration when nothing changed.
3. A view equal to what the connection last got: book `v`, no message.
4. A changed view goes out through the MEASURED sender (its `(encode_ms,
   bytes)` result — `ws_send_json` drops it). Booked (`settings_sent` and
   `v`) only when the send reported bytes. A terminal outcome — zero bytes
   (the send timed out and scheduled a close, or it raised RuntimeError on a
   socket going away with no close at all) or an exception — books nothing
   and ENDS THE CONNECTION (`end_connection`: a bounded close that also ends
   the reader, so the endpoint's cleanup runs — R516: a status-loop `break`
   alone left the reader and the socket open). Never an OFF booked as sent.
5. A failed read books nothing and asks again on the next iteration (traced
   once per failure streak).
6. Coalescing by construction: each attempt reads the LATEST view; an
   intermediate version is never queued. An ON read at v=5 with OFF stored
   during its send (v=6) books 5 — the next iteration sees 6 and sends OFF.

No LinuxCNC import: the gateway passes its store, view reader, sender and
connection end; pytest drives it with fakes (test_settings_reconcile.py).
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable, Dict, Literal, Optional, Protocol, Tuple

Outcome = Literal["none", "sent", "retry", "closed"]

# What a failed view read raises (the store's file, its JSON, its shape) —
# the set the former push caught (status.settings_changed_broadcast_failed),
# and a view without its keys.
READ_ERRORS: Tuple[type[Exception], ...] = (OSError, json.JSONDecodeError, ValueError, KeyError, TypeError)


class ReconcileClient(Protocol):
    device_bound: bool
    settings_ready: bool
    device_id: Optional[str]
    send_pending: bool
    armed: bool
    settings_sent: Optional[str]
    settings_ver: Optional[int]
    settings_read_failing: bool


async def settings_reconcile(
    client: ReconcileClient,
    *,
    version: Callable[[], int],
    read_view: Callable[[Optional[str]], Awaitable[Dict[str, Any]]],
    send: Callable[[Dict[str, Any]], Awaitable[Tuple[float, int]]],
    end_connection: Callable[[str], Awaitable[None]],
    on_read_failed: Callable[[BaseException], None],
) -> Outcome:
    """One reconcile step for `client` (see the module docstring)."""
    if not client.device_bound or not client.settings_ready or client.send_pending:
        return "none"
    v = version()                       # BEFORE the view (rule 2)
    if client.settings_ver == v:
        return "none"
    try:
        view = await read_view(client.device_id)
        vj = json.dumps(view, sort_keys=True)
        msg = {"type": "settings_changed", "settings": view["settings"], "revs": view["revs"],
               "device": view["device"], "armed": client.armed}
    except READ_ERRORS as e:
        if not client.settings_read_failing:
            client.settings_read_failing = True
            on_read_failed(e)           # once per streak (rule 5)
        return "retry"
    client.settings_read_failing = False
    if vj == client.settings_sent:
        client.settings_ver = v
        return "none"
    client.send_pending = True
    why = ""
    try:
        _encode_ms, sent = await send(msg)
        if sent <= 0:
            why = "settings send delivered nothing"
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001 — a terminal outcome: the connection ends (rule 4)
        sent = 0
        why = f"settings send raised {type(e).__name__}"
    finally:
        client.send_pending = False
    if sent > 0:
        client.settings_sent = vj
        client.settings_ver = v
        return "sent"
    await end_connection(why)
    return "closed"
