"""What the event loop is at: every part notes the step it begins (`_set_phase`),
and a stall is told by the step that held it. Knows nothing of anybody.

Used as `gw_phase.name`, never `from gw_phase import` (gateway_source.py)."""
import time
from typing import List, Tuple


# Phase ring buffer — replaces last-writer-wins single global. Each
# _set_phase call appends (mono_s, name) to the ring. When [LAG] fires we
# dump the slice of the ring that overlaps the stall window, plus compute
# the phase that occupied the largest fraction of it ("dominant_phase" =
# the actual culprit). The previous single-global design always reported
# whoever woke first after the stall, which is innocent.
_PHASE_RING_LEN = 256


_phase_ring: List[Tuple[float, str]] = []


_phase_ring_idx = 0


_current_phase: str = "idle"


_cycle_phase: str = "start"        # the status cycle's own, whatever else set one since


_phase_started_at: float = 0.0


def _set_cycle_phase(name: str) -> None:
    global _cycle_phase
    _cycle_phase = name


def _set_phase(name: str) -> None:
    """Append a phase marker to the ring and update the current pointer.
    Cheap: append + 2 globals + monotonic()."""
    global _current_phase, _phase_started_at, _phase_ring_idx
    now = time.monotonic()
    _current_phase = name
    if name.startswith("status_poller."):
        _set_cycle_phase(name[len("status_poller."):])
    _phase_started_at = now
    if len(_phase_ring) < _PHASE_RING_LEN:
        _phase_ring.append((now, name))
    else:
        _phase_ring[_phase_ring_idx] = (now, name)
        _phase_ring_idx = (_phase_ring_idx + 1) % _PHASE_RING_LEN


def _phase_ring_snapshot() -> List[Tuple[float, str]]:
    """Return phases in chronological order. Caller must not mutate."""
    if len(_phase_ring) < _PHASE_RING_LEN:
        return list(_phase_ring)
    # Already filled; reorder so oldest is first.
    return _phase_ring[_phase_ring_idx:] + _phase_ring[:_phase_ring_idx]
