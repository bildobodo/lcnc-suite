"""A connection's settings reconcile — the ONE path a settings change takes to
an open connection (plan checks v3 §1, Codex R515 rest A, R516 rest A).

The status loop calls it at the TOP of every iteration, for every connection
— visible or hidden, with or without a LinuxCNC link, with or without a new
poll generation — before any of the loop's early `continue`s: a device
switched off from another tab must reach a hidden tab computing a check
(operator 2026-11-26: the check runs through; "off" must still mean no
worker). The rules:

1. Only a connection whose hello was handled AND whose settings_init really
   went OUT (`settings_ready`, set when the outbox sender sent it — a
   reconcile racing the hello's bind once sent the template's view first;
   Codex R555 MT-I80: set at the enqueue it meant nothing), and only while no
   settings frame of this connection waits in its outbox (`settings_queued`)
   and no other settings read of it runs (`settings_lock`). Otherwise
   nothing — the next iteration tries again; the status loop never waits.
2. ONE order for every settings frame of a connection (Codex R555 MT-I80):
   the hello's settings_init, a get_settings' settings_init and this
   change push all go through the connection's reply OUTBOX, each under the
   connection's `settings_lock` from the version read through the view read
   to the enqueue — so the outbox order is the read order and an older full
   view can never land after a newer one. The store's version `v` is read
   BEFORE the view (the view is at least as new as `v`).
3. A view equal to what the connection last got SENT: book `v`, no message.
   One integer compare per iteration when nothing changed.
4. A changed view is QUEUED with a hook; the outbox sender runs the hook
   only when the frame went out (`settings_sent` = the view, `settings_ver`
   = `v`). Nothing is booked at the enqueue. A frame that does not go out
   ends the CONNECTION in the outbox sender (gateway `_outbox_sender`: a
   bounded close that also ends the reader — R516 rest A), never an OFF
   booked as sent. An outbox that takes nothing more (closed, or its
   overflow close under way) ends it here.
5. A failed read books nothing and asks again on the next iteration (traced
   once per failure streak).
6. Coalescing by construction: each attempt reads the LATEST view; an
   intermediate version is never queued. An ON read at v=5 with OFF stored
   while it waits in the outbox (v=6) books 5 when it goes out — the next
   iteration sees 6 and queues OFF behind it.

No LinuxCNC import: the gateway passes its store, view reader, the outbox
enqueue and the connection end; pytest drives it with fakes
(test_settings_reconcile.py).
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable, Dict, Literal, Optional, Protocol, Tuple

Outcome = Literal["none", "queued", "retry", "closed"]

# What a failed view read raises (the store's file, its JSON, its shape) —
# the set the former push caught (status.settings_changed_broadcast_failed),
# and a view without its keys.
READ_ERRORS: Tuple[type[Exception], ...] = (OSError, json.JSONDecodeError, ValueError, KeyError, TypeError)


class ReconcileClient(Protocol):
    device_bound: bool
    settings_ready: bool
    device_id: Optional[str]
    settings_queued: int
    settings_lock: asyncio.Lock
    armed: bool
    settings_sent: Optional[str]
    settings_ver: Optional[int]
    settings_read_failing: bool


async def settings_reconcile(
    client: ReconcileClient,
    *,
    version: Callable[[], int],
    read_view: Callable[[Optional[str]], Awaitable[Dict[str, Any]]],
    enqueue: Callable[[Dict[str, Any], Callable[[], None]], bool],
    end_connection: Callable[[str], Awaitable[None]],
    on_read_failed: Callable[[BaseException], None],
) -> Outcome:
    """One reconcile step for `client` (see the module docstring).
    `enqueue(frame, on_sent)` puts the frame into the connection's outbox
    (False: it takes nothing more) and runs `on_sent` once it went out."""
    if (not client.device_bound or not client.settings_ready or client.settings_queued
            or client.settings_lock.locked()):
        return "none"
    if client.settings_ver == version():
        return "none"
    async with client.settings_lock:     # uncontended (checked above): no wait
        v = version()                    # BEFORE the view (rule 2)
        try:
            view = await read_view(client.device_id)
            vj = json.dumps(view, sort_keys=True)
            msg = {"type": "settings_changed", "settings": view["settings"], "revs": view["revs"],
                   "device": view["device"], "armed": client.armed}
        except READ_ERRORS as e:
            if not client.settings_read_failing:
                client.settings_read_failing = True
                on_read_failed(e)        # once per streak (rule 5)
            return "retry"
        client.settings_read_failing = False
        if vj == client.settings_sent:
            client.settings_ver = v
            return "none"

        def on_sent() -> None:           # the frame went out (rule 4)
            client.settings_sent = vj
            client.settings_ver = v

        if enqueue(msg, on_sent):
            return "queued"
    await end_connection("settings could not be queued: the reply outbox is closed")
    return "closed"
