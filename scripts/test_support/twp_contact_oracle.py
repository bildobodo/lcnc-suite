"""Independent 22C geometry oracle, offline only; never imports the .comp.

Homogeneous transforms for the head; convex polygon projection for the
finite stock faces (the RT implementation triangulates them). Returns
distances as well as contact. The 21b bores have a declared 20 mm blind depth.
"""
from dataclasses import dataclass
import math
import numpy as np


@dataclass(frozen=True)
class Geometry:
    nut: float = 45.
    ly: float = 140.
    lz: float = 480.
    dx: float = 0.
    dy: float = 0.
    table_y: float = 140.
    table_z: float = -1325.


def rotate(axis, degrees):
    axis = np.asarray(axis, dtype=float)
    axis /= np.linalg.norm(axis)
    angle = math.radians(degrees)/2
    w = math.cos(angle)
    x, y, z = axis*math.sin(angle)
    out = np.eye(4)
    out[:3, :3] = [[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
                   [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
                   [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]]
    return out


def translate(v):
    out = np.eye(4)
    out[:3, 3] = v
    return out


def ball_center(joints, true_length=50., radius=2., geometry=Geometry()):
    g = geometry
    j = np.asarray(joints, dtype=float)
    if j.shape != (6,) or not np.isfinite(j).all() or not 0 < radius < true_length:
        raise ValueError("Known finite joints and physical probe geometry required")
    nu = math.radians(g.nut)
    chain = (translate(j[:3]+[g.dx, g.dy+g.ly, g.lz]) @ rotate([0, 0, 1], j[5])
             @ translate([-g.dx, -g.dy, 0]) @ rotate([0, math.sin(nu), math.cos(nu)], j[4])
             @ translate([0, -g.ly, -g.lz-true_length+radius]))
    return chain[:3, 3]


def fixture(base=(-100., 140., -725.)):
    rx = rotate([1, 0, 0], 20)
    rotation = (rx @ rotate([0, 0, 1], 3))[:3, :3]
    corner = np.asarray(base)+(rx @ [12, 25, 35*math.cos(math.radians(20)), 1])[:3]
    top = np.array([[-70., 0, 0], [0, 0, 0], [0, 55, 0], [-70, 55, 0]])
    bottom = top.copy()
    # Intersection of each normal line with the TABLE-Z base plane.
    for i, vertex in enumerate(top):
        bottom[i, 2] = (base[2]-(corner+rotation@vertex)[2])/rotation[2, 2]
    return rotation, corner, top, bottom


def to_local(machine, a=0., geometry=Geometry(), base=(-100., 140., -725.)):
    pivot = np.array([0, geometry.table_y, geometry.table_z])
    table = (rotate([1, 0, 0], a) @ [*(np.asarray(machine)-pivot), 1])[:3]+pivot
    rotation, corner, _, _ = fixture(base)
    return rotation.T @ (table-corner)


def polygon_distance(point, vertices):
    """Nearest projection onto a convex planar polygon, then its edges.
    No triangles or barycentric triangle branch from the RT implementation.
    """
    normal = np.cross(vertices[1]-vertices[0], vertices[2]-vertices[0])
    normal /= np.linalg.norm(normal)
    height = np.dot(point-vertices[0], normal)
    projected = point-normal*height
    edges = list(zip(vertices, np.roll(vertices, -1, axis=0)))
    if all(np.dot(np.cross(b-a, projected-a), normal) >= -1e-10 for a, b in edges):
        return abs(float(height))
    distances = []
    for a, b in edges:
        direction = b-a
        fraction = np.clip(np.dot(point-a, direction)/np.dot(direction, direction), 0, 1)
        distances.append(np.linalg.norm(point-(a+fraction*direction)))
    return float(min(distances))


def body_distance(local, base=(-100., 140., -725.)):
    """Zero inside material; Euclidean distance to the bounded solid outside."""
    q = np.asarray(local, dtype=float)
    if q.shape != (3,) or not np.isfinite(q).all():
        raise ValueError("Known finite ball centre required")
    rotation, corner, top, bottom = fixture(base)
    table = corner+rotation@q
    holes = [np.array([-50., 12]), np.array([-10., 12])]
    in_bore = any(np.linalg.norm(q[:2]-h) < 6 and q[2] > -20 for h in holes)
    if -70 <= q[0] <= 0 and 0 <= q[1] <= 55 and q[2] <= 0 and table[2] >= base[2] and not in_bore:
        return 0.
    # Nearest top projection, restricted to the rectangle minus hole mouths.
    top_point = np.array([np.clip(q[0], -70, 0), np.clip(q[1], 0, 55), 0.])
    for hole in holes:
        delta = top_point[:2]-hole
        radius = np.linalg.norm(delta)
        if radius < 6:
            top_point[:2] = hole+(delta/radius if radius else np.array([1., 0]))*6
    candidates = [np.linalg.norm(q-top_point), polygon_distance(q, bottom)]
    for i in range(4):
        n = (i+1)%4
        candidates.append(polygon_distance(q, np.array([top[i], top[n], bottom[n], bottom[i]])))
    for hole in holes:
        rho = np.linalg.norm(q[:2]-hole)
        candidates.append(math.hypot(rho-6, q[2]-np.clip(q[2], -20, 0)))
        candidates.append(math.hypot(max(rho-6, 0), q[2]+20))
    return float(min(candidates))


def contact(joints, *, radius=2., true_length=50., tool=99, enable=True, manual=False, geometry=Geometry()):
    centre = ball_center(joints, true_length, radius, geometry)
    local = to_local(centre, joints[3], geometry)
    distance = body_distance(local)
    hit = bool(enable and tool == 99 and distance <= radius)
    return {"centre": centre.tolist(), "local": local.tolist(), "distance": distance,
            "contact": hit, "out": bool(manual or hit)}
