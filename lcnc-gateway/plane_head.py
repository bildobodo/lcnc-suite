"""Pure B/C-head reachability; table A, nutation, and explicit joint windows.

The physical normal is Rz(C) R((0,sin(nu),cos(nu)),B) ez. No controller,
remap import or state. Positions/limits and returned B/C are degrees.
"""
from __future__ import annotations
import math
from typing import Sequence


def head_normal(b: float, c: float, nutation: float) -> tuple[float, float, float]:
    b, c, nu = map(math.radians, (b, c, nutation))
    s, k = math.sin(nu), math.cos(nu)
    x, y, z = s*math.sin(b), s*k*(1-math.cos(b)), k*k+s*s*math.cos(b)
    return (math.cos(c)*x-math.sin(c)*y, math.sin(c)*x+math.cos(c)*y, z)


def _in_window(angle: float, current: float, bounds: Sequence[float]) -> float | None:
    lo, hi = bounds
    if lo > hi or not lo <= current <= hi:
        return None
    first, last = math.ceil((lo-angle)/360), math.floor((hi-angle)/360)
    if first > last:
        return None
    turn = min(last, max(first, round((current-angle)/360)))
    return angle+360*turn


def upright_solution(b: float, c: float, b_limits: Sequence[float], c_limits: Sequence[float]) -> tuple[float, float]:
    """Tool changing needs BOTH joints at zero modulo a full turn.

    Unlike a plane-normal solve (where C is free at upright), select the
    nearest legal full turn of each joint, never unwind merely to spell 0.
    """
    if not isinstance(b_limits, (tuple, list)) or not isinstance(c_limits, (tuple, list)) or len(b_limits) != 2 or len(c_limits) != 2:
        raise ValueError("Head limits unknown — check machine setup")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
           for v in (b, c, *b_limits, *c_limits)):
        raise ValueError("Head position or limits unknown — check machine setup")
    bb, cc = _in_window(0., b, b_limits), _in_window(0., c, c_limits)
    if bb is None or cc is None:
        raise ValueError("Head limits exclude upright — check machine setup")
    return bb, cc


def head_solution(normal: Sequence[float], a: float, b: float, c: float, nutation: float,
                  b_limits: Sequence[float], c_limits: Sequence[float]) -> tuple[float, float]:
    """Shortest C move, then B; both physical branches and periodic equivalents.
    Refuses unknown/nonfinite geometry, non-unit normals, or no bounded solve.
    A positive table angle maps a table normal to the room with Rx(-A).
    """
    if len(normal) != 3 or len(b_limits) != 2 or len(c_limits) != 2:
        raise ValueError("Head geometry unknown — check machine setup")
    values = (*normal, a, b, c, nutation, *b_limits, *c_limits)
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
        raise ValueError("Head geometry unknown — check machine setup")
    if abs(math.hypot(*normal)-1) > 1e-8:
        raise ValueError("Plane normal invalid — define it again")
    ar = math.radians(a)
    x, y, z = normal
    n = (x, math.cos(ar)*y+math.sin(ar)*z, -math.sin(ar)*y+math.cos(ar)*z)
    sn, cn = math.sin(math.radians(nutation)), math.cos(math.radians(nutation))
    if abs(sn) < 1e-8:
        raise ValueError("Head geometry unsupported — check nutation")
    q = (n[2]-cn*cn)/(sn*sn)
    if q < -1-1e-12 or q > 1+1e-12:
        raise ValueError("Plane unreachable — change plane or table angle")
    tilt = math.acos(min(1., max(-1., q)))
    candidates = []
    for br in (tilt, -tilt):
        bx, by = sn*math.sin(br), sn*cn*(1-math.cos(br))
        # At upright C is free: retain it, including a legal multi-turn pose.
        cr = c if math.hypot(bx, by) < 1e-12 else math.degrees(math.atan2(n[1], n[0])-math.atan2(by, bx))
        bb = _in_window(math.degrees(br), b, b_limits)
        cc = _in_window(cr, c, c_limits)
        if bb is not None and cc is not None and max(abs(v-w) for v, w in zip(head_normal(bb, cc, nutation), n)) < 1e-8:
            candidates.append((bb, cc))
    if not candidates:
        raise ValueError("Head limits exclude plane — change plane or table")
    return min(candidates, key=lambda pair: (abs(pair[1]-c), abs(pair[0]-b)))
