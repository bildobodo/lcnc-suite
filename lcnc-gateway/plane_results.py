"""Local probe results and explicit KEEP choices; no controller writes."""
from dataclasses import asdict, dataclass, field
import math
import re
from typing import Any, Optional, cast

from plane_setup import Plane, Vec3, KEEP, outside_corner, two_holes, refine_plane
from plane_points import PointBasis, finite_vector
from plane_motion import LINEAR_FOLLOW_TOL_MM


def hole_from_centers(points: list[Vec3], radius: float, diameter_min: float,
                      diameter_max: float) -> dict:
    """Four inner-wall ball centres, X-/X+/Y-/Y+ from ONE start XY.

    Opposed chords locate the centre even when the start is off-centre.
    Adding 2*r to a chord width would underestimate the bore diameter.
    """
    if len(points) != 4 or not 0 < diameter_min <= diameter_max or radius <= 0:
        raise ValueError('Hole geometry incomplete — check dimensions')
    xm, xp, ym, yp = (finite_vector(p, 3) for p in points)
    if xp[0] <= xm[0] or yp[1] <= ym[1]:
        raise ValueError('Hole contacts reversed — repeat the measurement')
    # Latched contacts are feedback, unlike the tightly checked commanded
    # start/end of each stroke: opposite encoder errors may add here.
    if (abs(xm[1]-xp[1]) > 2*LINEAR_FOLLOW_TOL_MM or abs(ym[0]-yp[0]) > 2*LINEAR_FOLLOW_TOL_MM
            or max(p[2] for p in points)-min(p[2] for p in points) > 2*LINEAR_FOLLOW_TOL_MM):
        raise ValueError('Hole contact depth changed — repeat measurement')
    x, y = (xm[0]+xp[0])/2, (ym[1]+yp[1])/2
    radii = [math.hypot(p[0]-x, p[1]-y) for p in points]
    diameter = 2*(sum(radii)/4+radius)
    residual = max(radii)-min(radii)
    if residual > .05 or not diameter_min <= diameter <= diameter_max:
        raise ValueError('Hole size inconsistent — check the selected bore')
    return {'center': (x, y, sum(p[2] for p in points)/4), 'diameter_mm': diameter,
            'radial_spread_mm': residual}


@dataclass
class LocalResults:
    ident: str
    basis: PointBasis
    fixture: tuple[float, ...]
    revision: int = 0
    measurements: dict[str, dict] = field(default_factory=dict)
    invalid_reason: Optional[str] = None
    applied: bool = False

    def observe(self, basis: Optional[PointBasis], fixture: Optional[tuple[float, ...]]) -> None:
        if not self.applied and not self.invalid_reason and (basis != self.basis or fixture != self.fixture):
            self.invalid_reason = 'Measurement basis changed — start new results'
            self.revision += 1

    def expect(self, ident: str, revision: int) -> None:
        if ident != self.ident or revision != self.revision:
            raise ValueError('Plane results changed — read them again')
        if self.invalid_reason or self.applied:
            raise ValueError(self.invalid_reason or 'Results already used — start new measurements')

    def begin(self, key: str, replace: bool) -> None:
        if key in self.measurements and not replace:
            raise ValueError('Measurement exists — confirm replacement')
        self.measurements[key] = {'state': 'measuring'}
        self.revision += 1

    def end(self, key: str, result: Optional[dict], run: int, error: Optional[str]) -> None:
        self.measurements[key] = {'state': 'failed' if error is not None else 'complete', 'run_id': run,
                                  'error': error, 'value': result if error is None else None}
        self.revision += 1

    def used(self, success: bool) -> None:
        self.applied = success
        if not success:
            self.invalid_reason = 'Commit stopped — review the remaining plane'
        self.revision += 1

    def value(self, key: str) -> Optional[dict]:
        row = self.measurements.get(key, {})
        return row.get('value') if row.get('state') == 'complete' else None

    def candidate(self, source: str) -> dict:
        z = self.value('z')
        values: dict[str, Optional[float]] = {'x': None, 'y': None, 'z': None if z is None else z['z_mm'], 'yaw': None}
        discrepancy = None
        radius = self.basis.measurement.ball_radius
        if source == 'corner':
            rows = [self.value(f'corner_{edge}_{slot}') for edge in ('x', 'y') for slot in (1, 2)]
            if all(r is not None for r in rows):
                full = cast(list[dict], rows)
                if len({r['corner'] for r in full}) != 1:
                    raise ValueError('Corner selection changed — repeat its contacts')
                fit = outside_corner([r['center'] for r in full[:2]], [r['center'] for r in full[2:]],
                                     full[0]['corner'], radius, 0.)
                assert fit is not None
                values.update(x=fit.origin[0], y=fit.origin[1], yaw=fit.yaw_deg)
                discrepancy = {'squareness_deg': fit.discrepancy}
        elif source == 'holes':
            a, b = self.value('hole_1'), self.value('hole_2')
            if a is not None and b is not None:
                fit = two_holes(a['center'], b['center'], a['drawing_xy'], b['drawing_xy'], 0.)
                assert fit is not None
                values.update(x=fit.origin[0], y=fit.origin[1], yaw=fit.yaw_deg)
                discrepancy = {'spacing_error_mm': fit.discrepancy}
        elif source != 'z':
            raise ValueError('Result source unknown — choose face, corner or holes')
        return {'values': values, 'discrepancy': discrepancy}

    def target(self, source: str, choices: dict) -> Plane:
        self.expect(self.ident, self.revision)
        if set(choices) != {'x', 'y', 'z', 'yaw'} or any(v not in ('measured', 'KEEP') for v in choices.values()):
            raise ValueError('Choose measured or KEEP for every component')
        values = self.candidate(source)['values']
        chosen = {k: KEEP if v == 'KEEP' else values[k] for k, v in choices.items()}
        if any(v is None for v in chosen.values()):
            raise ValueError('Chosen component unmeasured — measure it or KEEP')
        base = self.basis.measurement.plane
        assert base is not None
        return refine_plane(base, cast(Any, tuple(chosen[k] for k in ('x', 'y', 'z'))), cast(Any, chosen['yaw']))

    def wire(self) -> dict:
        candidates = {}
        for source in ('z', 'corner', 'holes'):
            try:
                candidates[source] = self.candidate(source) if not self.invalid_reason else None
            except ValueError as exc:
                candidates[source] = {'error': str(exc)}
        return {'result_id': self.ident, 'revision': self.revision, 'basis': asdict(self.basis),
                'valid': not self.invalid_reason and not self.applied, 'invalid_reason': self.invalid_reason,
                'applied': self.applied, 'measurements': self.measurements.copy(), 'candidates': candidates}


_INT = r'(\d{1,7}(?:\.0{1,6})?)'
_FLOAT = r'([-+0-9.eE]+)'
_WORD = re.compile(r'^LCNC_PLANE_LOCAL run='+_INT+r' step='+_INT+r' action='+_INT+r' axis='+_INT+
                   r' code='+_INT+r' contact='+_INT+r' x='+_FLOAT+r' y='+_FLOAT+r' z='+_FLOAT+
                   r' start='+_FLOAT+r' end='+_FLOAT+r' free='+_INT+'$')


def local_message(text: Any) -> Optional[dict]:
    if not isinstance(text, str) or not text.strip().startswith('LCNC_PLANE_LOCAL '):
        return None
    match = _WORD.fullmatch(text.strip())
    if match is None:
        raise ValueError('Local probe result malformed — repeat measurement')
    run, step, action, axis, code, contact, *tail = match.groups()
    run, step, action, axis, code, contact, free = (int(float(v)) for v in (run, step, action, axis, code, contact, tail[5]))
    point = finite_vector(tuple(float(v) for v in tail[:3]), 3)
    start, end = finite_vector(tuple(float(v) for v in tail[3:5]), 2)
    if (not 1 <= run <= 9_999_999 or not 1 <= step <= 32 or action not in (1, 2, 3, 4)
            or axis not in (1, 2, 3) or code not in (0, 1, 2, 3, 4) or contact not in (0, 1) or free not in (0, 1)):
        raise ValueError('Local probe result malformed — repeat measurement')
    return {'run': run, 'step': step, 'action': action, 'axis': axis, 'code': code, 'contact': bool(contact),
            'point': point, 'start': start, 'end': end, 'free': bool(free),
            'ok': code == 0 and (contact == 1 if action == 1 else free == 1)}
