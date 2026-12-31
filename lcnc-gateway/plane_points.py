"""Measured face points: explicit frames, a bound collection, no machine IO."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import importlib.util
import math
from pathlib import Path
import re
from typing import Any, Sequence, cast

from plane_setup import Plane, Mat3, MeasurementBasis, basis_matches, plane_from_points, point_quality

_path = Path(__file__).resolve().parents[1]/'examples/sim_config/twp/python/twp_transform.py'
_spec = importlib.util.spec_from_file_location('_point_table_geometry', _path)
assert _spec is not None and _spec.loader is not None
_table = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_table)

Vec3 = tuple[float, float, float]


def finite_vector(value: Any, length: int) -> tuple[float, ...]:
    if not isinstance(value, (list, tuple)) or len(value) != length or any(
            isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in value):
        raise ValueError('Measurement basis unknown — read it again')
    return tuple(float(v) for v in value)


def dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x*y for x, y in zip(a, b))


def center_in_table(contact_g54: Sequence[float], tool_axis_room: Sequence[float], radius: float,
                    datum: Sequence[float], a: float, pivot: Sequence[float]) -> Vec3:
    """#506x is the lower axial reference in identity/G54, already with TLO.

    Undo G54, add the ball radius ALONG THE TOOL AXIS IN THE ROOM, then
    transform the point (with its pivot) to the table and subtract G54.
    Adding radius on table Z afterwards is wrong whenever A is nonzero.
    """
    contact, axis, zero = finite_vector(contact_g54, 3), finite_vector(tool_axis_room, 3), finite_vector(datum, 10)
    yp, zp = finite_vector(pivot, 2)
    finite_vector((radius, a), 2)
    if radius <= 0 or abs(math.hypot(*axis)-1) > 1e-8 or any(abs(zero[i]) > 1e-9 for i in (3, 4, 5, 9)):
        raise ValueError('Probe geometry invalid — check radius and frame')
    center_room = tuple(contact[i]+zero[i]+radius*axis[i] for i in range(3))
    _, _, center_table = _table.to_table_frame((0., 0., 1.), (1., 0., 0.), center_room, a, yp, zp)
    return cast(Vec3, tuple(center_table[i]-zero[i] for i in range(3)))


def face_from_centers(centers: Sequence[Sequence[float]], radius: float, approach_up: Sequence[float]) -> dict:
    """One radius shift of the fitted CENTER plane, never three Z shifts.

    Provisional X is projected G54 X (G54 Y only at its singular pole).
    Origin is the orthogonal projection of G54 zero onto the contact plane.
    """
    if len(centers) not in (3, 4):
        raise ValueError('Three face points needed — measure another point')
    rows = [finite_vector(p, 3) for p in centers]
    up = finite_vector(approach_up, 3)
    finite_vector((radius,), 1)
    if radius <= 0 or abs(math.hypot(*up)-1) > 1e-8:
        raise ValueError('Probe geometry invalid — check radius and frame')
    quality = point_quality(*rows[:3])
    assert quality is not None
    raw = plane_from_points(*rows[:3])
    # Dimensionless conditioning, independent of part scale or point order:
    # the thinnest altitude must exceed 1/1000 of the longest side. This is
    # a geometric degeneracy check, not a claim of probe accuracy.
    if raw is None or raw.rotation is None or quality.minimum_altitude_mm <= .001*quality.span_mm:
        # Move the apex opposite the longest side: the point nearest that
        # side's line. This is geometric advice, not a probe accuracy bound.
        sides = [math.dist(rows[(i+1) % 3], rows[(i+2) % 3]) for i in range(3)]
        return {'ok': False, 'error': 'Points nearly on a line — move the marked point',
                'remeasure_slot': max(range(3), key=sides.__getitem__)+1, 'quality': asdict(quality)}
    normal = tuple(row[2] for row in raw.rotation)
    sense = dot(normal, up)
    if abs(sense) < 1e-12:
        return {'ok': False, 'error': 'Contact side unclear — check the measured face', 'quality': asdict(quality)}
    if sense < 0:
        normal = tuple(-v for v in normal)
    distance = dot(normal, rows[0])-radius
    x = tuple(float(i == 0)-normal[0]*normal[i] for i in range(3))
    x_reference = 'G54_X'
    if math.hypot(*x) < 1e-10:
        x = tuple(float(i == 1)-normal[1]*normal[i] for i in range(3))
        x_reference = 'G54_Y'
    size = math.hypot(*x)
    x = tuple(v/size for v in x)
    y = (normal[1]*x[2]-normal[2]*x[1], normal[2]*x[0]-normal[0]*x[2], normal[0]*x[1]-normal[1]*x[0])
    plane = Plane(cast(Vec3, tuple(distance*v for v in normal)), cast(Mat3, tuple(zip(x, y, normal))))
    return {'ok': True, 'plane': asdict(plane), 'quality': asdict(quality), 'x_reference': x_reference,
            'tilt_deg': math.degrees(math.acos(min(1., max(-1., normal[2])))),
            'fourth_distance_mm': dot(normal, rows[3])-radius-distance if len(rows) == 4 else None,
            'radius_correction': 'one_normal_shift_of_center_plane'}


@dataclass(frozen=True)
class PointBasis:
    measurement: MeasurementBasis
    tool_offset: tuple[float, ...]
    calibration_revision: int
    calibration_value: float
    pivot: tuple[float, float]
    nutation: float
    reader_epoch: str
    plane_signature: tuple
    head_geometry: tuple[float, float, float, float]

    def __post_init__(self):
        if basis_matches(self.measurement, self.measurement) is not True or not self.reader_epoch:
            raise ValueError('Measurement basis unknown — read it again')
        finite_vector(self.tool_offset, 9)
        finite_vector(self.pivot, 2)
        finite_vector(self.head_geometry, 4)
        finite_vector((self.calibration_value, self.nutation), 2)
        if isinstance(self.calibration_revision, bool) or not isinstance(self.calibration_revision, int) or self.calibration_revision < 0:
            raise ValueError('Calibration unknown — read the probe setup')


@dataclass
class PointCollection:
    ident: str
    basis: PointBasis
    revision: int = 0
    points: dict[int, dict] = field(default_factory=dict)
    invalid_reason: str | None = None
    applied: bool = False

    def expect(self, ident: str, revision: int) -> None:
        if ident != self.ident or revision != self.revision:
            raise ValueError('Face points changed — read the collection again')
        if self.invalid_reason:
            raise ValueError(self.invalid_reason)
        if self.applied:
            raise ValueError('Face already defined — start a new collection')

    def observe(self, basis: PointBasis | None) -> None:
        if self.invalid_reason is None and not self.applied and basis != self.basis:
            self.invalid_reason = 'Measurement basis changed — start a new collection'
            self.revision += 1

    def begin(self, slot: int, replace: bool) -> None:
        if slot not in (1, 2, 3, 4):
            raise ValueError('Point number invalid — choose 1 to 4')
        if slot in self.points and replace is not True:
            raise ValueError('Point exists — confirm measuring it again')
        # Once a remeasurement BEGINS, the previous point cannot silently
        # fill a failed run's hole. Other completed points remain visible.
        self.points[slot] = {'state': 'measuring', 'center': None}
        self.revision += 1

    def end(self, slot: int, center: Vec3 | None, run: int, reason: str | None = None) -> None:
        if self.invalid_reason or self.applied:
            return
        self.points[slot] = {'state': 'complete' if center is not None and reason is None else 'invalid',
                             'center': center if reason is None else None, 'run': run, 'reason': reason}
        self.revision += 1

    def candidate(self) -> dict | None:
        if self.invalid_reason or self.applied or any(self.points.get(i, {}).get('state') != 'complete' for i in (1, 2, 3)):
            return None
        rows = [self.points[i]['center'] for i in (1, 2, 3)]
        if self.points.get(4, {}).get('state') == 'complete':
            rows.append(self.points[4]['center'])
        m = self.basis.measurement
        assert m.ball_radius is not None and m.table_pose is not None
        up = _table.to_table_frame_vector((0., 0., 1.), m.table_pose[0])
        return face_from_centers(rows, m.ball_radius, up)

    def wire(self) -> dict:
        return {'id': self.ident, 'revision': self.revision, 'basis': asdict(self.basis),
                'points': {str(k): dict(v) for k, v in self.points.items()},
                'valid': self.invalid_reason is None, 'invalid_reason': self.invalid_reason,
                'applied': self.applied, 'candidate': self.candidate(),
                'point_reference': 'ball_center', 'frame': 'table_relative_G54'}

    def definition_ended(self, ok: bool) -> None:
        self.applied = ok
        if not ok:
            self.invalid_reason = 'Definition failed — review plane and start again'
        self.revision += 1


_INTEGER = r'(\d{1,7}(?:\.0{1,6})?)'
_RESULT = re.compile(r'^LCNC_PLANE_POINT run='+_INTEGER+r' phase='+_INTEGER+r' code='+_INTEGER+r' contact='+_INTEGER+r' '
                     r'x=([-+0-9.eE]+) y=([-+0-9.eE]+) z=([-+0-9.eE]+) '
                     r'start_z=([-+0-9.eE]+) end_z=([-+0-9.eE]+) free='+_INTEGER+'$')


def point_message(text: Any) -> dict | None:
    if not isinstance(text, str):
        return None
    text = text.strip()
    if not text.startswith('LCNC_PLANE_POINT '):
        return None
    found = _RESULT.fullmatch(text.strip())
    if found is None:
        raise ValueError('Probe result malformed — repeat the point')
    run, phase, code, contact, *tail = found.groups()
    run, phase, code, contact = (int(float(v)) for v in (run, phase, code, contact))
    free = int(float(tail[5]))
    x, y, z, start, end = finite_vector(tuple(float(v) for v in tail[:5]), 5)
    if not 1 <= run <= 9_999_999 or phase not in range(1, 5) or code not in range(0, 5) or contact not in (0, 1) or free not in (0, 1):
        raise ValueError('Probe result malformed — repeat the point')
    done = phase == 4
    ok = code == 0 and ((contact == 1) if phase in (1, 3) else free == 1 and end >= start-2e-6)
    return {'run': run, 'phase': phase, 'code': code, 'contact': contact == 1,
            'point': (x, y, z) if ok else None, 'start_z': start, 'end_z': end,
            'free': free == 1, 'done': done, 'ok': ok}
