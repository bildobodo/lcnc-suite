"""The jogs this gateway STARTED and has not seen end.

A row lives from its write to the stop that went out for it (or was not
needed), to a mode switch that proves no jog runs, or to an abort. Jogs started
by other UIs (halui, axis) are not in here: the gateway never stops what it did
not start; the HAL chain owns motion safety.

An owner of values, no rule of its own: WHEN a jog is booked, stopped or
forgotten is the gateway's (`book` runs in the write's thread, the others under
the command lock). Every step is one or two dictionary writes, in the order
they are read back. Reads nothing, says nothing, takes no lock."""
from __future__ import annotations

import itertools
from typing import Any, Dict, List, Optional, Set, Tuple

LeaseKey = Tuple[str, int]                       # (conn_key, lease id)
JogOwner = Tuple[LeaseKey, int]                  # the lease and the row's generation
Row = Tuple[Any, ...]


def row_owner(row: Optional[Row]) -> Optional[JogOwner]:
    """The (lease key, generation) a booked jog was written under, or None
    (no lease, or an older two-element row)."""
    if row is None or len(row) < 4 or row[2] is None:
        return None
    return (row[2], row[3])


def row_link(row: Optional[Row]) -> Any:
    """The controller Link a booked jog was WRITTEN through (Codex R427
    MT-I09: a lease's stop is bound to it), or None (an older row)."""
    if row is None or len(row) < 5:
        return None
    return row[4]


class JogBook:
    __slots__ = ("rows", "failed", "_generation")

    def __init__(self) -> None:
        #: wire axis -> (joint_flag, CMD.jog index, lease key, generation, Link).
        #: The first two are what the jog was STARTED with (button gates
        #: package E): the stop addresses exactly that jog, never a target
        #: recomputed from a motion mode or map read later. The lease (P1b) is
        #: the one it was written under, None for a jog without one (a script,
        #: a step); the generation is drawn for each write. A lease's stop (its
        #: expiry, its end, a change) stops only an axis whose row still
        #: carries that lease; the operator's own stops stop the axis whoever
        #: wrote it. Rows of two elements (older test bookings) have no owner.
        self.rows: Dict[int, Row] = {}
        #: a booking whose lease stop FAILED and was said (Codex R429 MT-I14 /
        #: MT-I08 rest): axis -> the (lease key, generation) of exactly that
        #: booking. It lives as long as that booking: a lease-bound stop (an
        #: end, an expiry, a change's stop half — even after the lease was
        #: forgotten) never tries it again; a new write of the axis (a new
        #: generation), an operator's stop that reaches it, or a mode switch
        #: that clears the bookings ends it.
        self.failed: Dict[int, JogOwner] = {}
        self._generation = itertools.count(1)    # next() is atomic in CPython

    def book(self, axis: int, joint_flag: Any, index: Any, lease: Optional[LeaseKey], link: Any) -> Row:
        """A jog of `axis` was written, or its write raised and it may run: a
        new generation, its own stop is owed."""
        row = (joint_flag, index, lease, next(self._generation), link)
        self.rows[axis] = row
        self.failed.pop(axis, None)
        return row

    def ended(self, axis: int) -> None:
        """Its stop went out, or the controller showed it over."""
        self.rows.pop(axis, None)
        self.failed.pop(axis, None)

    def none_runs(self) -> None:
        """Task is in MDI or AUTO (it refuses those while a jog is active), or
        an abort was written (it ends every jog, whoever started it)."""
        self.rows.clear()
        self.failed.clear()

    def stop_failed(self, axis: int) -> None:
        """The stop of the lease this booking carries failed and is being said."""
        owner = row_owner(self.rows.get(axis))
        if owner is not None:
            self.failed[axis] = owner

    def leases(self) -> Set[LeaseKey]:
        """Every lease a booking still names."""
        return {o[0] for o in (row_owner(r) for r in self.rows.values()) if o is not None}

    def of_lease(self, lease: LeaseKey) -> Tuple[List[int], List[int]]:
        """The axes a lease OWNS (the booking carries it), and those of them
        whose failed stop was already said for exactly that booking
        (`stop_failed`): what is in the first and not in the second is still
        owed."""
        owned = sorted(ax for ax, row in self.rows.items() if (row_owner(row) or (None, 0))[0] == lease)
        return owned, [ax for ax in owned if self.failed.get(ax) == row_owner(self.rows.get(ax))]
