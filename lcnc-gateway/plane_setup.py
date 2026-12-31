"""Pure calculations for a plane setup; no controller, gateway or motion API.

All distances are mm, angles degrees. Plane columns X/Y/Z and its origin are
in the SAME parent frame (the datum's table frame). Measurement functions
take points already in the current plane's LOCAL frame. Origins from them
are offsets from that old origin, not machine coordinates or a G54 edit.
None is unknown. KEEP is a distinct, deliberate choice, never a measured zero.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import importlib.util
import math
from pathlib import Path
from typing import Callable, Literal, Sequence, cast

Vec3 = tuple[float, float, float]
Mat3 = tuple[Vec3, Vec3, Vec3]
VectorInput = Sequence[float | None] | None
AxesBuilder = Callable[[Vec3, Vec3, Vec3], tuple[Vec3, Vec3, Vec3] | None]


def _shipped_axes() -> AxesBuilder:
    """Import the existing PURE helper from this checkout, not a machine's
    installed remap. No sys.path mutation, LinuxCNC or gateway import. Keep
    the checksummed TWP sources byte-identical; share their implementation.
    """
    path = Path(__file__).resolve().parent.parent / "examples/sim_config/twp/python/twp_transform.py"
    spec = importlib.util.spec_from_file_location("_plane_setup_shipped_geometry", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load the shipped plane geometry: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast(AxesBuilder, module.plane_axes_from_points)


_axes_from_points = _shipped_axes()


def _number(value: float) -> float:
    if isinstance(value, bool) or not math.isfinite(value):
        raise ValueError("A finite number is required")
    return float(value)


def _vec(value: VectorInput) -> Vec3 | None:
    if value is None:
        return None
    if len(value) != 3:
        raise ValueError("A point or vector has exactly three components")
    if any(v is None for v in value):
        return None
    return cast(Vec3, tuple(_number(cast(float, v)) for v in value))


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x*y for x, y in zip(a, b))


def _norm(v: Sequence[float]) -> float:
    return math.hypot(*v)


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return cast(Vec3, tuple(x-y for x, y in zip(a, b)))


def _add(a: Vec3, b: Vec3) -> Vec3:
    return cast(Vec3, tuple(x+y for x, y in zip(a, b)))


def _transpose(m: Mat3) -> Mat3:
    return cast(Mat3, tuple(zip(*m)))


def _mv(m: Mat3, v: Vec3) -> Vec3:
    return cast(Vec3, tuple(_dot(row, v) for row in m))


def _mm(a: Mat3, b: Mat3) -> Mat3:
    return cast(Mat3, tuple(tuple(_dot(row, col) for col in zip(*b)) for row in a))


def _rotation(m: Mat3) -> Mat3:
    if len(m) != 3 or any(_vec(row) is None for row in m):
        raise ValueError("A rotation has three known rows")
    gram = _mm(_transpose(m), m)
    determinant = (m[0][0]*(m[1][1]*m[2][2]-m[1][2]*m[2][1])
                   -m[0][1]*(m[1][0]*m[2][2]-m[1][2]*m[2][0])
                   +m[0][2]*(m[1][0]*m[2][1]-m[1][1]*m[2][0]))
    if max(abs(gram[i][j]-(i == j)) for i in range(3) for j in range(3)) > 1e-8 or abs(determinant-1) > 1e-8:
        raise ValueError("A rotation must be orthonormal and right-handed")
    return m


def _rx(deg: float) -> Mat3:
    t = math.radians(_number(deg))
    c, s = math.cos(t), math.sin(t)
    return ((1., 0., 0.), (0., c, -s), (0., s, c))


def _ry(deg: float) -> Mat3:
    t = math.radians(_number(deg))
    c, s = math.cos(t), math.sin(t)
    return ((c, 0., s), (0., 1., 0.), (-s, 0., c))


def _rz(deg: float) -> Mat3:
    t = math.radians(_number(deg))
    c, s = math.cos(t), math.sin(t)
    return ((c, -s, 0.), (s, c, 0.), (0., 0., 1.))


def matrix_from_angles(i: float | None, j: float | None, k: float | None) -> Mat3 | None:
    """Intrinsic X, then carried Y, then carried Z: Rx(I) Ry(J) Rz(K).

    These are the guide's angle fields, NOT LinuxCNC master's fixed-axis P1.
    Define through the full matrix and P0 Q313 R0, never emit a P1 command.
    """
    if i is None or j is None or k is None:
        return None
    return _mm(_mm(_rx(i), _ry(j)), _rz(k))


def matrix_from_euler313(i: float | None, j: float | None, k: float | None) -> Mat3 | None:
    if i is None or j is None or k is None:
        return None
    return _mm(_mm(_rz(i), _rx(j)), _rz(k))


def euler313_from_matrix(matrix: Mat3 | None) -> Vec3 | None:
    """Canonical ZXZ, J in [0,180]. At both poles K=0; I carries the sum
    (J=0) or difference (J=180). Compare reconstructed matrices, not angles.
    """
    if matrix is None:
        return None
    r = _rotation(matrix)
    s = math.hypot(r[0][2], r[1][2])
    j = math.atan2(s, r[2][2])
    if s < 1e-12:
        i, k = math.atan2(r[1][0], r[0][0]), 0.
    else:
        i, k = math.atan2(r[0][2], -r[1][2]), math.atan2(r[2][0], r[2][1])
    return cast(Vec3, tuple(math.degrees(v) for v in (i, j, k)))


@dataclass(frozen=True)
class Plane:
    origin: Vec3 | None
    rotation: Mat3 | None

    def __post_init__(self) -> None:
        if self.origin is not None:
            object.__setattr__(self, "origin", _vec(self.origin))
        if self.rotation is not None:
            _rotation(self.rotation)
            object.__setattr__(self, "rotation", tuple(tuple(row) for row in self.rotation))


def definition_command(plane: Plane) -> str | None:
    """One definition line; its caller MUST read back and compare afterwards."""
    angles = euler313_from_matrix(plane.rotation)
    if plane.origin is None or angles is None:
        return None
    return "G68.2 P0 Q313 R0 " + " ".join(f"{word}{value:.9f}" for word, value in zip("XYZIJK", (*plane.origin, *angles)))


def definition_matches(expected: Plane, readback: Plane, *, position_tol: float = 2e-6,
                       rotation_tol: float = 2e-8) -> bool | None:
    if position_tol < 0 or rotation_tol < 0:
        raise ValueError("Tolerances cannot be negative")
    _number(position_tol)
    _number(rotation_tol)
    if expected.origin is None or readback.origin is None or expected.rotation is None or readback.rotation is None:
        return None
    return (max(abs(a-b) for a, b in zip(expected.origin, readback.origin)) <= position_tol
            and max(abs(a-b) for ra, rb in zip(expected.rotation, readback.rotation) for a, b in zip(ra, rb)) <= rotation_tol)


@dataclass(frozen=True)
class PointQuality:
    """Geometric conditioning, not a claim of probe uncertainty/accuracy."""
    span_mm: float
    minimum_altitude_mm: float
    sine_at_first: float
    twice_area_mm2: float


def point_quality(p1: VectorInput, p2: VectorInput, p3: VectorInput) -> PointQuality | None:
    a, b, c = _vec(p1), _vec(p2), _vec(p3)
    if a is None or b is None or c is None:
        return None
    u, v = _sub(b, a), _sub(c, a)
    lengths = (_norm(u), _norm(v), _norm(_sub(c, b)))
    area = _norm((u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]))
    span = max(lengths)
    return PointQuality(span, area/span if span else 0., area/(lengths[0]*lengths[1]) if lengths[0]*lengths[1] else 0., area)


def plane_from_points(p1: VectorInput, p2: VectorInput, p3: VectorInput) -> Plane | None:
    """Three already radius/length-compensated points in the parent frame.
    P1 is origin, P1→P2 positive X, P3 selects positive Y. Reuses the remap's
    validated axes; no second implementation of the three-point frame.
    """
    a, b, c = _vec(p1), _vec(p2), _vec(p3)
    if a is None or b is None or c is None:
        return None
    axes = _axes_from_points(a, b, c)
    return None if axes is None else Plane(a, _transpose(axes))


def fourth_point_distance(plane: Plane, point: VectorInput) -> float | None:
    """Signed normal residual (mm); positive means above the defined plane."""
    p = _vec(point)
    if p is None or plane.origin is None or plane.rotation is None:
        return None
    return _dot(_transpose(plane.rotation)[2], _sub(p, plane.origin))


Corner = Literal["front_left", "front_right", "back_left", "back_right"]


@dataclass(frozen=True)
class LocalAlignment:
    origin: Vec3
    yaw_deg: float
    discrepancy: float  # degrees (corner squareness) or mm (hole spacing)


def outside_corner(line_x: Sequence[VectorInput], line_y: Sequence[VectorInput], corner: Corner,
                   ball_radius: float | None, face_z: float | None, *, max_skew_deg: float = .5) -> LocalAlignment | None:
    """Four BALL CENTRES on outside walls, in the old local plane frame.

    First pair ordered in drawing +X, second in drawing +Y. Walls are normal
    to the face; contact depth is not the face's Z. face_z is independently
    measured or explicitly retained. Front material is +Y, left material +X.
    Subtract the OUTWARD radius vector to recover each wall, then intersect.
    """
    if corner not in ("front_left", "front_right", "back_left", "back_right"):
        raise ValueError("Choose one of the four outside corners")
    if len(line_x) != 2 or len(line_y) != 2:
        raise ValueError("Two points on each wall are required")
    a, b = (_vec(p) for p in line_x)
    c, d = (_vec(p) for p in line_y)
    if a is None or b is None or c is None or d is None or ball_radius is None or face_z is None:
        return None
    radius, z, skew_limit = _number(ball_radius), _number(face_z), _number(max_skew_deg)
    if radius < 0 or not 0 <= skew_limit < 45:
        raise ValueError("Invalid ball radius or corner tolerance")
    ux, uy, uz = _sub(b, a)
    vx, vy, vz = _sub(d, c)
    lu, lv = math.hypot(ux, uy), math.hypot(vx, vy)
    if min(lu, lv) < 1e-6 or abs(uz) > .02 or abs(vz) > .02:
        raise ValueError("Walls need separated points at constant local depth")
    ux, uy, vx, vy = ux/lu, uy/lu, vx/lv, vy/lv
    det = ux*vy-uy*vx
    skew = math.degrees(math.atan2(ux*vx+uy*vy, det))
    if det <= 0 or abs(skew) > skew_limit:
        raise ValueError("Wall directions must be +X,+Y and approximately square")
    front = -1. if corner.startswith("front") else 1.
    right = 1. if corner.endswith("right") else -1.
    nx, ny = (-uy*front, ux*front), (vy*right, -vx*right)
    ax, ay = a[0]-radius*nx[0], a[1]-radius*nx[1]
    cx, cy = c[0]-radius*ny[0], c[1]-radius*ny[1]
    t = ((cx-ax)*vy-(cy-ay)*vx)/det
    return LocalAlignment((ax+t*ux, ay+t*uy, z), math.degrees(math.atan2(uy, ux)), abs(skew))


def two_holes(measured1: VectorInput, measured2: VectorInput, drawing1: Sequence[float | None] | None,
              drawing2: Sequence[float | None] | None, face_z: float | None, *, spacing_tol: float = .1) -> LocalAlignment | None:
    """Measured hole CENTRES in the old local frame; declared drawing X/Y
    coordinates may both be nonzero. A discrepancy beyond spacing_tol refuses
    the rigid fit. The independently determined face Z is never guessed.
    """
    a, b = _vec(measured1), _vec(measured2)
    if drawing1 is None or drawing2 is None:
        return None
    if len(drawing1) != 2 or len(drawing2) != 2:
        raise ValueError("Each drawing coordinate is an X/Y pair")
    p, q = _vec((*drawing1, 0.)), _vec((*drawing2, 0.))
    if a is None or b is None or p is None or q is None or face_z is None:
        return None
    tolerance = _number(spacing_tol)
    if tolerance < 0:
        raise ValueError("Spacing tolerance cannot be negative")
    dx, dy, _ = _sub(b, a)
    nx, ny, _ = _sub(q, p)
    lm, ln = math.hypot(dx, dy), math.hypot(nx, ny)
    if min(lm, ln) < 1e-6 or abs(lm-ln) > tolerance:
        raise ValueError("Hole spacing is zero or does not match the drawing")
    yaw = math.degrees(math.atan2(nx*dy-ny*dx, nx*dx+ny*dy))
    offset = _sub(a, _mv(_rz(yaw), p))
    return LocalAlignment((offset[0], offset[1], _number(face_z)), yaw, abs(lm-ln))


class Keep(Enum):
    VALUE = "keep"


KEEP = Keep.VALUE
Change = float | None | Keep


def refine_plane(plane: Plane, offset: tuple[Change, Change, Change] = (KEEP, KEEP, KEEP),
                 yaw: Change = KEEP) -> Plane:
    """Onew=Oold+Rold*offset, Rnew=Rold*Rz(yaw). KEEP uses the old datum
    component/orientation; None is an unmeasured requested change. A retained
    unknown stays unknown. This function cannot change G54.
    """
    if len(offset) != 3:
        raise ValueError("Three offset choices are required")
    rotation = plane.rotation
    if yaw is None:
        rotation = None
    elif yaw is not KEEP:
        angle = _number(cast(float, yaw))
        rotation = None if rotation is None else _mm(rotation, _rz(angle))
    origin = plane.origin
    if not all(v is KEEP for v in offset):
        if any(v is None for v in offset) or plane.rotation is None or origin is None:
            origin = None
        else:
            delta = cast(Vec3, tuple(0. if v is KEEP else _number(cast(float, v)) for v in offset))
            origin = _add(origin, _mv(plane.rotation, delta))
    return Plane(origin, rotation)


@dataclass(frozen=True)
class MeasurementBasis:
    """Capture with EVERY measurement, not just with the finished wizard.
    Table pose is physical A/B/C; datum is the complete source work offset
    incl. its rotary and XY-rotation components. Epochs name the reference
    and connection that supplied these readings. No implicit defaults to 0.
    """
    tool: int | None = None
    length: float | None = None
    ball_radius: float | None = None
    table_pose: Vec3 | None = None
    datum: tuple[float, ...] | None = None
    reference_epoch: str | None = None
    connection_epoch: str | None = None
    frame: str | None = None
    plane: Plane | None = None

    def __post_init__(self) -> None:
        if self.tool is not None and (isinstance(self.tool, bool) or not isinstance(self.tool, int) or self.tool < 0):
            raise ValueError("Invalid tool number")
        for v in (self.length, self.ball_radius):
            if v is not None and _number(v) < 0:
                raise ValueError("Length and radius cannot be negative")
        if self.table_pose is not None:
            object.__setattr__(self, "table_pose", _vec(self.table_pose))
        if self.datum is not None:
            if len(self.datum) != 10:
                raise ValueError("Datum is XYZABCUVW plus XY rotation")
            for v in self.datum:
                _number(v)
            object.__setattr__(self, "datum", tuple(self.datum))


def basis_matches(a: MeasurementBasis, b: MeasurementBasis) -> bool | None:
    """None means insufficient evidence, never 'unchanged'. Exact equality
    deliberately invalidates measurements on ANY basis change.
    """
    for basis in (a, b):
        if (basis.tool is None or basis.length is None or basis.ball_radius is None or basis.table_pose is None
                or basis.datum is None or not basis.reference_epoch or not basis.connection_epoch or not basis.frame
                or basis.plane is None or basis.plane.origin is None or basis.plane.rotation is None):
            return None
    return a == b
