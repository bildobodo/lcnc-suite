"""Which rotary axes carry the WORK and which the TOOL — for probing, which
needs the head upright and does not care how the table stands.

A rotary axis is a table axis only where two say so: the INI
(`[DISPLAY] WEBUI_TABLE_AXES`, the machine builder's word) and the machine
model the viewer draws (the axis turns the work and not the tool). Everything
else — one of them silent, broken, or of another opinion — is no table axis,
and a rotary axis that is none has to stand at 0 (Codex R844 Q-1, R845).

Pure, but for the lock in TableJoints."""
from __future__ import annotations

import math
import threading
from typing import Any, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Tuple

ROTARY = "ABC"
NONE: FrozenSet[int] = frozenset()


def parse_table_axes(value: Any, axes: Iterable[str]) -> FrozenSet[str]:
    """WEBUI_TABLE_AXES → its letters; empty when absent. ValueError on
    anything that is not a rotary axis of this machine: a line that is partly
    wrong is not partly believed."""
    if value is None or not str(value).strip():
        return frozenset()
    tokens = str(value).upper().replace(",", " ").split()
    if len(tokens) == 1:
        tokens = list(tokens[0])
    wrong = [t for t in tokens if len(t) != 1 or t not in ROTARY or t not in axes]
    if wrong:
        raise ValueError(f"not a rotary axis of this machine: {wrong[0][:12]}")
    return frozenset(tokens)


def _chain(group: Any, parents: Mapping[str, Any]) -> Optional[List[str]]:
    """The group and all it hangs on, up to `root`; None for a tree that does
    not lead there."""
    seen: List[str] = []
    while group != "root":
        if not isinstance(group, str) or group in seen or group not in parents:
            return None
        seen.append(group)
        group = parents[group]
    return seen


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _rotates(entry: Mapping[str, Any]) -> bool:
    """Does the viewer turn the group by this joint's angle (viewer/
    kinematics.ts: `axis` goes before `direction`, one with neither is left
    out; `sign` is a factor)? An entry it draws nothing of proves nothing
    (Codex R853 MT-I371)."""
    axis, sign = entry.get("axis"), entry.get("sign")
    if entry.get("type") != "rotate" or not (sign is None or (_number(sign) and abs(sign) == 1)):
        return False
    if axis is None:
        return entry.get("direction") in ("x", "y", "z")
    return (isinstance(axis, list) and len(axis) == 3 and all(map(_number, axis))
            and 0 < sum(float(v) * float(v) for v in axis) < math.inf)      # its length, as THREE takes it


def table_joints(model: Any) -> FrozenSet[int]:
    """The joints of machine.json that turn the work and nothing of the tool.
    A model this cannot be read from has none; nor has a joint of two entries:
    it moves something besides, or one undoes the other (Codex R854 MT-I374)."""
    try:
        groups = model["groups"]
        parents = {g["id"]: g["parent"] for g in groups}
        if len(parents) != len(groups):
            return NONE                 # two groups of one name: which one is it?
        work, tool = _chain(model["workGroup"], parents), _chain(model["toolGroup"], parents)
        if work is None or tool is None:
            return NONE
        moves: dict = {}
        for k in model["kinematics"]:
            joint = k["joint"]
            if not isinstance(joint, int) or isinstance(joint, bool):
                return NONE
            moves.setdefault(joint, []).append(_rotates(k) and k["group"] in work and k["group"] not in tool)
        return frozenset(j for j, turned in moves.items() if turned == [True])
    except (KeyError, TypeError, AttributeError, OverflowError):
        return NONE


class TableJoints:
    """What every model loaded since the start agrees on. It only ever
    shrinks: the gateway belongs to ONE LinuxCNC, so a machine that was built
    otherwise is another start — and a job that was admitted under more table
    axes finds fewer at its write, never the other way round. Closed until the
    first model is read; one that cannot be read closes it for good. The
    models are read in the viewer's threads: one at a time takes it further."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._agreed: Optional[FrozenSet[int]] = None

    def take(self, model: Any) -> Tuple[Optional[FrozenSet[int]], FrozenSet[int]]:
        """A model as it was loaded; None: it could not be. What was agreed
        before it (None: nothing yet) and what is now."""
        found = table_joints(model)
        with self._lock:
            before = self._agreed
            now = self._agreed = found if before is None else before & found
        return before, now

    def now(self) -> FrozenSet[int]:
        return self._agreed or NONE


def table_axes(declared: FrozenSet[str], rows: Sequence[Mapping[str, Any]], joints: FrozenSet[int]) -> FrozenSet[str]:
    """The axes both name: `declared` by the INI, `rows` the one joint of each
    axis (gateway_util.axis_joint_rows; a gantry letter has none), `joints`
    from the model."""
    return frozenset(r["letter"] for r in rows if r["letter"] in declared and r["joint"] in joints)
