"""The message reader's wire format (F-FLOOD, plans v1–v5, Codex R528–R532).

Pure: no `hal`, no `linuxcnc`. One frame = an 8-byte header and a compact
JSON body:

    magic 0xEF | type (1 byte) | body length (2 bytes, big-endian) | CRC32 of the body (4 bytes)

A frame is at most FRAME_MAX bytes; a payload text that would make it
longer is cut and marked (`x: 1`). A bad magic, length or checksum is a
stream error: the receiver drops the connection and nothing in it proves
anything (MT528-02).

Frame types, reader → gateway:
  P  a message         {s: seq, k: kind, t: text[, x: 1 cut]}
  G  ping              {e: epoch, m: reader CLOCK_MONOTONIC, p: its last successful poll,
                        ok: successful polls, er: failed polls, h: highest seq, L: loss,
                        ld: log entries dropped, cd: C output bytes dropped past the sink's
                        budget, mg: largest gap between successful polls,
                        z: the begin of the last EMPTY poll — an observer's sync point}
  X  loss state        {e: epoch, L: loss}
  S  stream start      {i: [pid, start], e: epoch, c: cut, L: loss, d: discarded}
  B  barrier answer    {r: req id, e: epoch, i: [pid, start], k: seq, L: loss}
  C  cut               {r: req id, e: epoch, b: boundary, v: loss version, L: loss}

Requests, gateway → reader: one JSON line each — {"type": "barrier", "id": n},
{"type": "cut", "id": n}.

A loss is an ENCLOSING interval with a count, never an exact set:
{v: version, f: first, l: last, n: count} (R529).
"""
from __future__ import annotations

import json
import struct
import zlib
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

MAGIC = 0xEF
HEADER = struct.Struct(">BBHI")          # magic, type, length, crc32
FRAME_MAX = 512
BODY_MAX = FRAME_MAX - HEADER.size
TYPES = frozenset(b"PGXSBC")


class StreamError(Exception):
    """A frame the receiver cannot trust: the connection proves nothing."""


@dataclass(frozen=True)
class Loss:
    """The reader's cumulative loss state: every seq in [first, last] is
    UNSURE; `count` were dropped; `version` grows with each new loss event."""
    version: int
    first: int
    last: int
    count: int

    def wire(self) -> Dict[str, int]:
        return {"v": self.version, "f": self.first, "l": self.last, "n": self.count}

    @staticmethod
    def parse(d: Any) -> Optional["Loss"]:
        if d is None:
            return None
        if not isinstance(d, dict):
            raise StreamError("loss is no object")
        try:
            v, f, l, n = (int(d["v"]), int(d["f"]), int(d["l"]), int(d["n"]))
        except (KeyError, TypeError, ValueError) as e:
            raise StreamError(f"loss malformed: {e}") from e
        if v < 1 or f < 1 or l < f or n < 1:
            raise StreamError("loss out of range")
        return Loss(v, f, l, n)


def encode(ftype: str, body: Dict[str, Any]) -> bytes:
    """One frame. A payload whose text would not fit is cut (`x: 1`)."""
    t = ftype.encode("ascii")
    if len(t) != 1 or t[0] not in TYPES:
        raise ValueError(f"unknown frame type {ftype!r}")
    raw = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(raw) > BODY_MAX:
        if ftype != "P" or "t" not in body:
            raise ValueError(f"{ftype} frame too long ({len(raw)} bytes)")
        text = str(body["t"]).encode("utf-8")
        over = len(raw) - BODY_MAX + len(b',"x":1')
        cut = text[:max(0, len(text) - over)].decode("utf-8", errors="ignore")
        while True:
            raw = json.dumps({**body, "t": cut, "x": 1}, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            if len(raw) <= BODY_MAX:
                break
            cut = cut[:-1]
    return HEADER.pack(MAGIC, t[0], len(raw), zlib.crc32(raw)) + raw


class Decoder:
    """Frames out of a byte stream that arrives in arbitrary pieces."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> List[Tuple[str, Dict[str, Any]]]:
        self._buf += data
        out: List[Tuple[str, Dict[str, Any]]] = []
        while len(self._buf) >= HEADER.size:
            magic, t, length, crc = HEADER.unpack_from(self._buf, 0)
            if magic != MAGIC or t not in TYPES or length > BODY_MAX:
                raise StreamError(f"bad header (magic={magic:#x} type={t} len={length})")
            if len(self._buf) < HEADER.size + length:
                break
            raw = bytes(self._buf[HEADER.size:HEADER.size + length])
            del self._buf[:HEADER.size + length]
            if zlib.crc32(raw) != crc:
                raise StreamError("checksum mismatch")
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as e:
                raise StreamError(f"body unreadable: {e}") from e
            if not isinstance(body, dict):
                raise StreamError("body is no object")
            out.append((chr(t), body))
        return out

    @property
    def pending(self) -> int:
        """Bytes of an incomplete frame still held."""
        return len(self._buf)
