"""A work offset's record under way: which fixture rows were changed and not
yet proven recorded (3b-2 D, Codex R683 MT683-06, R714 MT714-06, R715).

On a machine with an A axis a fixture's XYZ means the part's datum only at
the table angle it was touched off at. That angle is a STAMP beside the row
(gateway_util.wcs_prov_params), written by a second line after the G10 — and
the parameter file holds both only as of the last synch. A write that ends
between the two, or a gateway that starts anew before the synch, finds a new
offset with the old angle, and the same XYZ at another angle looks exactly
like a record that is right.

So a row's change is OPEN from before its G10 goes out until a fresh
parameter file shows the offset and the stamp it expects. What is open lives
in its own file BESIDE the parameter file (never in the log directory:
another log directory must not lose it), bound to that file's PATH — LinuxCNC
gives it a new inode at every save, and it saves a G10 with the old stamp at
its end, so a restart heals nothing.

Pure of LinuxCNC. The file functions block: the caller runs them in a thread
under its parameter-file lock."""
from __future__ import annotations

import json
import math
import os
import uuid
from dataclasses import dataclass, field, replace
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from gateway_util import PROV_STAMPED, atomic_write_bytes, wcs_prov_params

SUFFIX = ".webui-offset-records.json"
VERSION = 1
ROWS = tuple(range(1, 10))
#: both sides are written with six decimals
EPS = 2e-6
_XYZ = ("x", "y", "z")


@dataclass(frozen=True)
class Stamp:
    """The record a change is to end with. `xyz` None: the values the row
    itself shows (M535 — the remap writes both)."""
    kins: float
    a: float
    xyz: Optional[Tuple[float, float, float]]


@dataclass(frozen=True)
class Change:
    """One open row: whose it is, what began it, what it is to end with
    (None: not known — only a complete new touch-off ends it)."""
    id: str
    why: str
    expect: Optional[Stamp] = None


@dataclass(frozen=True)
class Begun:
    """What `begin` opened: its id, and what each row held before."""
    id: str
    before: Mapping[int, Optional[Change]] = field(default_factory=dict)

    def was_open(self, row: int) -> bool:
        return self.before.get(row) is not None


def file_beside(var_path: str) -> str:
    """Bound to the path as LinuxCNC names it: its save renames over that
    name, so a link there is not followed."""
    return os.path.abspath(var_path) + SUFFIX


def _offset_params(row: int) -> Dict[str, int]:
    base = 5221 + (row - 1) * 20
    return {"x": base, "y": base + 1, "z": base + 2}


def file_keys(rows: Iterable[int]) -> list:
    """The parameter numbers a judgement of `rows` reads."""
    return [str(n) for r in rows for n in (*_offset_params(r).values(), *wcs_prov_params(r).values())]


def shown_record(row: int, values: Mapping[str, Optional[float]]) -> Optional[Dict[str, float]]:
    """The row's record as a parameter file shows it — flagged, complete, and
    of the offset beside it; None otherwise."""
    p = wcs_prov_params(row)
    rec = {k: values.get(str(n)) for k, n in p.items()}
    off = [values.get(str(n)) for n in _offset_params(row).values()]
    if any(v is None or not math.isfinite(v) for v in (*rec.values(), *off)):
        return None
    out = {k: float(v) for k, v in rec.items() if v is not None}
    if abs(out.pop("stamped") - PROV_STAMPED) > 1e-9:
        return None
    if any(v is None or abs(out[k] - v) > EPS for k, v in zip(_XYZ, off)):
        return None
    return out


def proves(change: Change, row: int, values: Mapping[str, Optional[float]]) -> Optional[Dict[str, float]]:
    """The record, where the file shows exactly what `change` expects."""
    want = change.expect
    rec = shown_record(row, values) if want is not None else None
    if want is None or rec is None:
        return None
    if abs(rec["kins"] - want.kins) > EPS or abs(rec["a"] - want.a) > EPS:
        return None
    if want.xyz is not None and any(abs(rec[k] - v) > EPS for k, v in zip(_XYZ, want.xyz)):
        return None
    return rec


def _as_json(rows: Mapping[int, Change]) -> bytes:
    def one(c: Change) -> Dict[str, Any]:
        e = c.expect
        return {"id": c.id, "why": c.why,
                "expect": None if e is None else {"kins": e.kins, "a": e.a, "xyz": None if e.xyz is None else list(e.xyz)}}
    return json.dumps({"version": VERSION, "rows": {str(r): one(c) for r, c in sorted(rows.items())}}, indent=1).encode()


def _num(v: Any) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError("not a number")
    return float(v)


def _from_json(raw: bytes) -> Dict[int, Change]:
    """ValueError / KeyError / TypeError for anything but a whole file."""
    data = json.loads(raw)
    if data["version"] != VERSION:
        raise ValueError("another version")
    out: Dict[int, Change] = {}
    for key, c in data["rows"].items():
        row = int(key)
        if row not in ROWS or not isinstance(c["id"], str) or not c["id"]:
            raise ValueError("no such row")
        e = c["expect"]
        stamp = None
        if e is not None:
            xyz = None if e["xyz"] is None else tuple(_num(v) for v in e["xyz"])
            if xyz is not None and len(xyz) != 3:
                raise ValueError("no triple")
            stamp = Stamp(_num(e["kins"]), _num(e["a"]), xyz)      # type: ignore[arg-type]
        out[row] = Change(c["id"], str(c["why"]), stamp)
    return out


def _write(path: str, rows: Mapping[int, Change]) -> None:
    """Durable before it returns: the file, then its directory."""
    atomic_write_bytes(path, _as_json(rows), fsync=True)
    fd = os.open(os.path.dirname(path) or ".", os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Records:
    """The open changes of ONE parameter file. Every change is durable before
    the memory shows it as ended, and shown as open before nothing: a failed
    write leaves the row open. `rows` is replaced, never edited — a reader on
    another thread sees one state."""

    def __init__(self) -> None:
        self.path: Optional[str] = None            # the file of these rows; None: not read
        self.rows: Dict[int, Change] = {}

    def forget(self) -> None:
        self.path, self.rows = None, {}

    def is_open(self, row: int) -> bool:
        return row in self.rows

    def open_flags(self) -> Optional[list]:
        """Per fixture G54 … G59.3; None: not read."""
        rows = self.rows
        return None if self.path is None else [r in rows for r in ROWS]

    def load(self, var_path: str) -> Optional[str]:
        """Read the file beside `var_path`. None, or why it could not be read:
        then EVERY row is open — an unread list is no empty one."""
        path = file_beside(var_path)
        why = None
        rows: Dict[int, Change] = {}
        try:
            with open(path, "rb") as f:
                rows = _from_json(f.read())
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            why = f"{type(e).__name__}: {e}"
            rows = {r: Change("unread", "record file unreadable") for r in ROWS}
        self.rows, self.path = rows, path
        return why

    def _path(self) -> str:
        if self.path is None:
            raise OSError("the open records were not read")
        return self.path

    def begin(self, rows: Sequence[int], why: str, expect: Optional[Stamp] = None) -> Begun:
        """Open `rows` under a new id, durable before it returns. OSError:
        nothing is opened, and nothing may be written to those rows."""
        path, now = self._path(), self.rows
        begun = Begun(uuid.uuid4().hex, {r: now.get(r) for r in rows})
        new = {**now, **{r: Change(begun.id, why, expect) for r in rows}}
        _write(path, new)
        self.rows = new
        return begun

    def _own(self, begun: Begun, rows: Iterable[int]) -> list:
        """Those of `rows` still held by this change — a newer one stays."""
        now = self.rows
        return [r for r in rows if r in now and now[r].id == begun.id]

    def withdraw(self, begun: Begun, rows: Iterable[int]) -> None:
        """Nothing was written to `rows`: each is again what it was."""
        own = self._own(begun, rows)
        if not own:
            return
        new = {r: c for r, c in self.rows.items() if r not in own}
        for r in own:
            before = begun.before.get(r)
            if before is not None:
                new[r] = before
        _write(self._path(), new)
        self.rows = new

    def expect(self, begun: Begun, row: int, stamp: Optional[Stamp]) -> None:
        """What the row is to end with, once its values are known. Kept in
        memory even where the file does not take it: the file then says "open,
        end not known", which is stricter."""
        if self._own(begun, [row]):
            new = {**self.rows, row: replace(self.rows[row], expect=stamp)}
            self.rows = new
            _write(self._path(), new)

    def settle(self, seen: Mapping[int, Change], values: Mapping[str, Optional[float]]) -> Dict[int, Dict[str, float]]:
        """End every change of `seen` (what was open when the read BEGAN)
        that a fresh file proves; its records. One begun since stays."""
        now = self.rows
        done: Dict[int, Dict[str, float]] = {}
        for r, c in seen.items():
            if now.get(r) != c:
                continue
            rec = proves(c, r, values)
            if rec is not None:
                done[r] = rec
        if done:
            new = {r: c for r, c in now.items() if r not in done}
            _write(self._path(), new)
            self.rows = new
        return done
