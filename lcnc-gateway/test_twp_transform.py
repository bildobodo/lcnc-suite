"""Unit tests for the pure table-composition geometry (twp_transform.py).

The module lives in the TWP fork (examples/sim_config/twp/python/) so it is
importable by the remap; it is deliberately linuxcnc-free so it can be pinned
here off-machine.  The SIGN of the rotation is derived from the kins comp's
TCP forward and is additionally live-falsified by the phase-L2 parity probe —
these tests pin the geometry (pivot line, orthonormality, additivity), not
the physical sign.
"""
import ast
import itertools
import logging
import math
import os
import sys
import types
import unittest

sys.path.insert(
    0,
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "..", "examples", "sim_config", "twp", "python",
    ),
)

from twp_transform import (  # noqa: E402
    rotary_within, rotary_delta_deg, ROTARY_READBACK_TOL_DEG,
    calc_rotary_move_with_joint_limits,
    compose_table_a, to_table_frame, from_table_frame,
    to_table_frame_vector, from_table_frame_vector, calc_shortest_distance,
    plane_axes_from_points)

from twp_transform import __file__ as twp_file  # noqa: E402

Y_RA = -1000.0
Z_RA = -2000.0


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _norm(a):
    return math.sqrt(_dot(a, a))


def _close(a, b, tol=1e-12):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


class TestComposeTableA(unittest.TestCase):
    def test_zero_delta_is_identity(self):
        z, x, o = compose_table_a((0, 0, 1), (1, 0, 0), (1350, -150, -1450), 0.0, Y_RA, Z_RA)
        self.assertTrue(_close(z, (0, 0, 1)))
        self.assertTrue(_close(x, (1, 0, 0)))
        self.assertTrue(_close(o, (1350, -150, -1450)))

    def test_point_on_axis_line_is_invariant(self):
        # Any point on the x-parallel line through (Y_RA, Z_RA) must not move,
        # for any delta.
        for da in (7.0, 90.0, 180.0, -33.25):
            _z, _x, o = compose_table_a((0, 0, 1), (1, 0, 0), (123.0, Y_RA, Z_RA), da, Y_RA, Z_RA)
            self.assertTrue(_close(o, (123.0, Y_RA, Z_RA), tol=1e-9), (da, o))

    def test_hand_computed_90(self):
        # dA=+90 => Rx(-90): (0,0,1)->(0,1,0), (0,1,0)->(0,0,-1)
        z, x, o = compose_table_a((0, 0, 1), (0, 1, 0), (0.0, Y_RA, Z_RA + 10.0), 90.0, Y_RA, Z_RA)
        self.assertTrue(_close(z, (0, 1, 0), tol=1e-12))
        self.assertTrue(_close(x, (0, 0, -1), tol=1e-12))
        # origin: rel (0,0,10) -> (0,10,0) -> pivot + that
        self.assertTrue(_close(o, (0.0, Y_RA + 10.0, Z_RA), tol=1e-9))

    def test_hand_computed_180(self):
        z, x, o = compose_table_a((0, 0, 1), (0, 1, 0), (10.0, Y_RA + 5.0, Z_RA), 180.0, Y_RA, Z_RA)
        self.assertTrue(_close(z, (0, 0, -1), tol=1e-12))
        self.assertTrue(_close(x, (0, -1, 0), tol=1e-12))
        self.assertTrue(_close(o, (10.0, Y_RA - 5.0, Z_RA), tol=1e-9))

    def test_orthonormality_preserved(self):
        z0 = (0.36, 0.48, 0.8)
        x0 = (0.8, 0.36, -0.48)  # z0.x0 = 0.288+0.1728-0.384 != 0 -> orthogonalize
        # Build a genuinely orthonormal pair first.
        d = _dot(x0, z0)
        x0 = tuple(xi - d * zi for xi, zi in zip(x0, z0))
        n = _norm(x0)
        x0 = tuple(xi / n for xi in x0)
        self.assertAlmostEqual(_dot(x0, z0), 0.0, places=12)
        z, x, _o = compose_table_a(z0, x0, (0, 0, 0), 37.31, Y_RA, Z_RA)
        self.assertAlmostEqual(_norm(z), 1.0, places=12)
        self.assertAlmostEqual(_norm(x), 1.0, places=12)
        self.assertAlmostEqual(_dot(z, x), 0.0, places=12)

    def test_additivity(self):
        z0, x0, o0 = (0.2, 0.5, math.sqrt(1 - 0.04 - 0.25)), (0, 1, 0), (1350.0, -150.0, -1450.0)
        z1, x1, o1 = compose_table_a(z0, x0, o0, 12.5, Y_RA, Z_RA)
        z2, x2, o2 = compose_table_a(z1, x1, o1, 27.5, Y_RA, Z_RA)
        z3, x3, o3 = compose_table_a(z0, x0, o0, 40.0, Y_RA, Z_RA)
        self.assertTrue(_close(z2, z3, tol=1e-10))
        self.assertTrue(_close(x2, x3, tol=1e-10))
        self.assertTrue(_close(o2, o3, tol=1e-8))


class TestFrameDirections(unittest.TestCase):
    """The plane is STORED table-relative, so the two directions must be exact
    inverses at every table angle — that round trip is what lets G53.x orient
    to where the face IS while the stored definition never changes."""

    Z0 = (0.258819, -0.482963, 0.836516)     # the corpus plane's normal
    X0 = (0.965926, 0.129410, -0.224144)
    O0 = (1350.0, -150.0, -1450.0)

    def test_round_trip_is_the_identity_at_every_table_angle(self):
        for a in (0.0, 7.5, 20.0, 90.0, 180.0, -33.25, 359.9):
            z1, x1, o1 = to_table_frame(self.Z0, self.X0, self.O0, a, Y_RA, Z_RA)
            z2, x2, o2 = from_table_frame(z1, x1, o1, a, Y_RA, Z_RA)
            self.assertTrue(_close(z2, self.Z0, 1e-9), a)
            self.assertTrue(_close(x2, self.X0, 1e-9), a)
            self.assertTrue(_close(o2, self.O0, 1e-7), a)

    def test_at_a_zero_table_the_frames_coincide(self):
        # The datum: table coords == machine coords at A = 0, which is why
        # every existing program (all of which define at A=0) is unaffected.
        z, x, o = to_table_frame(self.Z0, self.X0, self.O0, 0.0, Y_RA, Z_RA)
        self.assertTrue(_close(z, self.Z0))
        self.assertTrue(_close(x, self.X0))
        self.assertTrue(_close(o, self.O0))

    def test_the_two_directions_are_opposite_rotations(self):
        a = 25.0
        z_t, _x, _o = to_table_frame(self.Z0, self.X0, self.O0, a, Y_RA, Z_RA)
        z_m, _x2, _o2 = from_table_frame(self.Z0, self.X0, self.O0, a, Y_RA, Z_RA)
        # Equal and opposite about the table axis: neither is the identity,
        # and applying one then the other returns the original (above).
        self.assertFalse(_close(z_t, self.Z0, 1e-6))
        self.assertFalse(_close(z_m, self.Z0, 1e-6))
        self.assertFalse(_close(z_t, z_m, 1e-6))


class TestVectorTransform(unittest.TestCase):
    """to_table_frame_vector is rotation-ONLY: a free vector has no position,
    so the pivot line must never enter. Its defining property is that it
    equals the DIFFERENCE of two point transforms — for ANY pivot."""

    V = (17.0, -42.5, 88.25)
    P = (1350.0, -150.0, -1450.0)

    def test_vector_is_difference_of_point_transforms_for_any_pivot(self):
        z0, x0 = (0, 0, 1), (1, 0, 0)
        for a in (0.0, 20.0, 90.0, -33.25, 180.0):
            want = to_table_frame_vector(self.V, a)
            for py, pz in ((Y_RA, Z_RA), (0.0, 0.0), (123.4, -9876.5)):
                _z, _x, o_pv = to_table_frame(
                    z0, x0,
                    tuple(p + v for p, v in zip(self.P, self.V)),
                    a, py, pz)
                _z, _x, o_p = to_table_frame(z0, x0, self.P, a, py, pz)
                got = tuple(b - c for b, c in zip(o_pv, o_p))
                self.assertTrue(_close(got, want, 1e-8), (a, py, pz, got, want))

    def test_matches_the_point_paths_direction_vector_rotation(self):
        # to_table_frame rotates its DIRECTION vectors by exactly this
        # rotation — the vector helper must agree with it for unit vectors.
        for a in (0.0, 20.0, -70.0, 145.0):
            z, _x, _o = to_table_frame((0, 0, 1), (1, 0, 0), (0, 0, 0), a, Y_RA, Z_RA)
            self.assertTrue(_close(to_table_frame_vector((0, 0, 1), a), z, 1e-12), a)

    def test_round_trip(self):
        for a in (0.0, 20.0, 90.0, -33.25):
            self.assertTrue(_close(
                from_table_frame_vector(to_table_frame_vector(self.V, a), a),
                self.V, 1e-9), a)

    def test_a_zero_is_the_exact_identity(self):
        self.assertEqual(to_table_frame_vector(self.V, 0.0), self.V)

    def test_hand_computed_sense(self):
        # to_table_frame's sense is Rx(+a_now): (0,1,0) at a=90 -> (0,0,1).
        self.assertTrue(_close(to_table_frame_vector((0, 1, 0), 90.0),
                               (0.0, 0.0, 1.0), 1e-12))

    def test_point_path_on_a_vector_is_the_g683_bug(self):
        # Documents the defect class this helper exists for: pushing a free
        # vector through the POINT path adds (I - Rx(A))*pivot — ~776 mm at
        # A=20 with this config's pivot. If someone "simplifies" the vector
        # helper back onto to_table_frame, this pins the magnitude they are
        # reintroducing.
        a = 20.0
        _z, _x, o_pt = to_table_frame((0, 0, 1), (1, 0, 0), self.V, a, Y_RA, Z_RA)
        o_vec = to_table_frame_vector(self.V, a)
        err = _norm(tuple(b - c for b, c in zip(o_pt, o_vec)))
        th = math.radians(a)
        want = _norm((0.0,
                      (1 - math.cos(th)) * Y_RA + math.sin(th) * Z_RA,
                      -math.sin(th) * Y_RA + (1 - math.cos(th)) * Z_RA))
        self.assertAlmostEqual(err, want, places=6)
        self.assertGreater(err, 700.0)
        self.assertLess(err, 850.0)


class TestPlaneAxesFromPoints(unittest.TestCase):
    """G68.2 P2: upstream's Z had the length of the sine of the angle at P1."""

    def _is_frame(self, axes):
        x, y, z = axes
        for v in axes:
            self.assertAlmostEqual(_norm(v), 1.0, places=12)
        for a, b in ((x, y), (y, z), (z, x)):
            self.assertAlmostEqual(_dot(a, b), 0.0, places=12)
        cross = (x[1] * y[2] - x[2] * y[1], x[2] * y[0] - x[0] * y[2],
                 x[0] * y[1] - x[1] * y[0])
        for got, want in zip(cross, z):
            self.assertAlmostEqual(got, want, places=12)

    def test_any_triangle_gives_a_rotation(self):
        for angle in (3, 30, 60, 90, 120, 177):
            th = math.radians(angle)
            axes = plane_axes_from_points(
                (5, 6, 7), (45, 6, 7),
                (5 + 20 * math.cos(th), 6 + 20 * math.sin(th), 7))
            self._is_frame(axes)
            for got, want in zip(axes, ((1, 0, 0), (0, 1, 0), (0, 0, 1))):
                for g, w in zip(got, want):
                    self.assertAlmostEqual(g, w, places=12)

    def test_a_tilted_face(self):
        # z = 0.2 x - 0.1 y: the normal is (-0.2, 0.1, 1), normalised.
        def on(x, y):
            return (x, y, 0.2 * x - 0.1 * y)
        axes = plane_axes_from_points(on(10, 5), on(70, 12), on(30, 60))
        self._is_frame(axes)
        length = math.sqrt(0.2 ** 2 + 0.1 ** 2 + 1)
        for g, w in zip(axes[2], (-0.2 / length, 0.1 / length, 1 / length)):
            self.assertAlmostEqual(g, w, places=12)

    def test_p3_on_the_right_turns_z_down(self):
        axes = plane_axes_from_points((0, 0, 0), (10, 0, 0), (3, -8, 0))
        self.assertAlmostEqual(axes[2][2], -1.0, places=12)

    def test_points_without_a_plane(self):
        nan = float("nan")
        for pts in (((0, 0, 0), (10, 0, 0), (20, 0, 0)),
                    ((0, 0, 0), (10, 10, 10), (-3, -3, -3)),
                    ((1, 2, 3), (1, 2, 3), (4, 5, 6)),
                    ((1, 2, 3), (4, 5, 6), (1, 2, 3)),
                    ((0, 0, 0), (1, nan, 0), (0, 1, 0)),
                    ((0, 0, 0), (1, 0, 0), (float("inf"), 1, 0))):
            self.assertIsNone(plane_axes_from_points(*pts), pts)


class TestTheRemapsThreePoints(unittest.TestCase):
    """g682 / g684 themselves, taken out of remap.py: the module needs hal and
    an ini to import, these functions only what is given here."""

    def _commands(self):
        import numpy as np
        path = os.path.join(os.path.dirname(os.path.abspath(twp_file)),
                            "remap.py")
        with open(path) as f:
            tree = ast.parse(f.read())
        wanted = {"g682", "g683", "g684", "g53x_core", "g69_core",
                  "reset_twp_params", "_join_series", "_drop_series", "_q_word",
                  "_clear_pose_stamp", "point_to_matrix", "matrix_to_point",
                  "twp_calc_euler_rot_matrix", "Rx", "Ry", "Rz"}
        tree.body = [
            n for n in tree.body
            if (isinstance(n, ast.FunctionDef) and n.name in wanted)
            or (isinstance(n, ast.ImportFrom)
                and n.module in ("math", "twp_transform"))]
        self.errors = []
        env = {
            "np": np, "sys": sys, "log": logging.getLogger("twp-test"),
            "INTERP_OK": "ok", "INTERP_ERROR": "error",
            "INTERP_EXIT": "exit", "INTERP_EXECUTE_FINISH": "finish",
            "_canon_error": lambda _self, msg: self.errors.append(msg),
            "gui_update_twp": lambda _self: None,
            "rotary_offsets_nonzero": lambda _self: False,
            "to_storage_frame": lambda _self, offsets, n: (offsets, 0.0, "none"),
            "TwpTouchoffKinsError": RuntimeError,
            "get_current_work_offset": lambda _self: (1, [0, 0, 0]),
            "twp_flag": [], "twp_build_params": {}, "pre_rot": 0,
            "twp_matrix": np.asmatrix(np.identity(4)),
            "_preview_twp_state": 0, "_preview_pre_rot": 0.0,
            # the orient: a head that stands right for any plane
            "twp_is_defined": "defined", "twp_is_active": "active",
            "kins_pre_rotation": "pre", "kins_primary_rotation": "prim",
            "kins_secondary_rotation": "sec",
            "joint_letter_primary": "C", "joint_letter_secondary": "B",
            "lineno": lambda: 0, "get_machine_a": lambda _self: 0.0,
            "get_current_rotary_positions": lambda _self: (0.0, 0.0),
            "_g92_rotary_nonzero": lambda _self: False,
            "reserved_rows_dirty": lambda _self: {},
            "kins_calc_jnt_angles": lambda *_a: [(0.0, 0.0)],
            "calc_optimal_joint_move": lambda *_a: (0.0, 0.0),
            "kins_calc_pre_rot": lambda *_a: 0.0,
            "kins_calc_tool_transformation": lambda _self, m, *_a: m,
        }
        exec(compile(tree, path, "exec"), env)
        return env

    def _machine(self, task):
        """remap.py's functions on a controller that keeps the status it is
        told (M68 E2) and answers the two pins from it."""
        env = self._commands()
        case = self

        class Machine:
            remap_level = 0
            status = 0
            defined = 0     # how often a plane was published
            filename = "part.ngc"

            def execute(self, line, *_a):
                if line.startswith("M68 E2 Q"):
                    self.status = int(line[-1])
                    self.defined += self.status == 1

            def get_value(self, pin):
                return self.status == 2 if pin == "active" else self.status >= 1

            def set_p(self, *_a):
                pass

            def call(self, name, **words):
                self.blocks = [types.SimpleNamespace(**{
                    letter + end: (letter in words if end == "_flag"
                                   else words.get(letter, 0))
                    for letter in "pqxyzijkr" for end in ("_flag", "_number")})]
                run = env[name](self)
                while True:
                    try:
                        if next(run) == "exit":
                            return "exit"
                    except StopIteration as end:
                        return end.value

            def points(self, name, points, order=(0, 1, 2, 3)):
                """One P2 definition; the answer of its last block."""
                got = None
                for q in order:
                    got = self.call(name, p=2, q=q,
                                    **dict(zip("xyz", points[q])))
                    if got != "ok":
                        break
                return got

            def origin(self):
                return [float(env["twp_matrix"][k, 3]) for k in range(3)]

            def rotation(self):
                import numpy as np
                return np.asarray(env["twp_matrix"])[:3, :3].copy()

            def orient(self):
                """A plane at 10/20/30, tilted, and active through G53.x."""
                case.assertEqual(self.call("g682", p=0, x=10, y=20, z=30,
                                           i=30, j=40), "ok")
                case.assertEqual(self.call("g53x_core"), "ok")
                case.assertEqual(self.status, 2)
        me = Machine()
        me.task, me.env = task, env
        env["hal"] = me
        return me

    # P1, P2, P3 with 60 degrees at P1; the plane is XY, its origin 1/2/0
    GOOD = ((1, 2, 0), (0, 0, 0), (10, 0, 0),
            (10 * math.cos(math.radians(60)), 10 * math.sin(math.radians(60)), 0))
    LINE = ((1, 2, 0), (0, 0, 0), (10, 0, 0), (25, 0, 0))

    def _refused(self, needle):
        self.assertEqual(len(self.errors), 1, self.errors)
        self.assertIn(needle, self.errors.pop())

    def _same(self, got, want):
        import numpy as np
        np.testing.assert_allclose(got, want, atol=1e-9)

    def test_g682_builds_a_rotation_or_refuses(self):
        import numpy as np
        for task in (0, 1):
            with self.subTest(task=task):
                me = self._machine(task)
                self.assertEqual(me.points("g682", self.GOOD), "ok")
                self._same(me.rotation(), np.identity(3))
                self.assertEqual((me.status, me.defined), (1, 1))
                self.assertEqual(self.errors, [])

                me = self._machine(task)
                self.assertEqual(me.points("g682", self.LINE), "exit")
                self._refused("do not span a plane")
                self.assertEqual(me.status, 0)

    def test_an_increment_from_the_active_plane(self):
        """The regular way in: G68.2, G53.x, then G68.4 — which leaves the
        flag at [0, 'active'], not empty (R907 MT-I431)."""
        for task in (0, 1):
            with self.subTest(task=task):
                me = self._machine(task)
                me.orient()
                parent, at = me.rotation(), me.origin()
                self.assertEqual(me.points("g684", self.GOOD, (0, 1, 2)), "ok")
                # not complete yet: the plane is the one before
                self._same(me.rotation(), parent)
                self._same(me.origin(), at)
                self.assertEqual(me.status, 2)
                self.assertEqual(me.points("g684", self.GOOD, (3,)), "ok")
                self._same(me.rotation(), parent)
                self._same(me.origin(), [a + b for a, b in
                                         zip(at, parent @ (1, 2, 0))])
                self.assertEqual(me.status, 1)

    def test_two_vectors_from_the_active_plane(self):
        me = self._machine(1)
        me.orient()
        parent, at = me.rotation(), me.origin()
        self.assertEqual(me.call("g684", p=3, q=0, i=1), "ok")
        self._same(me.origin(), at)
        self.assertEqual(me.call("g684", p=3, q=1, k=1), "ok")
        self._same(me.rotation(), parent)
        self.assertEqual(me.status, 1)

    def test_a_refused_increment_keeps_the_active_plane(self):
        """R907 MT-I432: the status stays active through the abort, so the
        matrix, the pre-rotation and the pose must stay with it."""
        refusals = (
            ("points on a line", "span a plane",
             lambda me: me.points("g684", self.LINE)),
            ("P2 with Q7", "Q-Words", lambda me: me.call("g684", p=2, q=7)),
            ("P3 with Q7", "Q-Words", lambda me: me.call("g684", p=3, q=7)),
            ("P0 with Q7", "Q-Word", lambda me: me.call("g684", p=0, q=7)),
            ("P1 with Q7", "Q-Word", lambda me: me.call("g684", p=1, q=7)),
            ("P9", "P-Word", lambda me: me.call("g684", p=9)),
            ("vectors not square", "orthogonal", lambda me: (
                me.call("g684", p=3, q=0, i=1),
                me.call("g684", p=3, q=1, i=1, k=1))[1]),
        )
        for task in (0, 1):
            for what, needle, wrong in refusals:
                with self.subTest(task=task, what=what):
                    me = self._machine(task)
                    me.orient()
                    parent, at = me.rotation(), me.origin()
                    me.env["pre_rot"] = 0.25
                    pose = [me.env["twp_pose_" + k] for k in "abc"]
                    self.assertEqual(wrong(me), "exit")
                    self._refused(needle)
                    self.assertEqual(me.status, 2)
                    self._same(me.rotation(), parent)
                    self._same(me.origin(), at)
                    self.assertEqual(me.env["pre_rot"], 0.25)
                    self.assertEqual([me.env["twp_pose_" + k] for k in "abc"], pose)
                    # and the next, right one builds on it
                    self.assertEqual(me.points("g684", self.GOOD), "ok")
                    self._same(me.origin(), [a + b for a, b in
                                             zip(at, parent @ (1, 2, 0))])

    def test_a_second_definition_keeps_the_plane(self):
        """G68.2 and G68.3 on a defined plane are refused by the task: the
        plane they refuse to replace is still the one its status names."""
        for name in ("g682", "g683"):
            for active in (False, True):
                with self.subTest(command=name, active=active):
                    me = self._machine(1)
                    if active:
                        me.orient()
                    else:
                        self.assertEqual(me.call("g682", p=0, x=10, i=30, j=40), "ok")
                    parent, at, was = me.rotation(), me.origin(), me.status
                    self.assertEqual(me.call(name, x=5), "exit")
                    self._refused("already defined")
                    self.assertEqual(me.status, was)
                    self._same(me.rotation(), parent)
                    self._same(me.origin(), at)

    def test_an_increment_before_the_orient_keeps_the_plane(self):
        me = self._machine(1)
        self.assertEqual(me.call("g682", p=0, x=10, i=30, j=40), "ok")
        parent, at = me.rotation(), me.origin()
        self.assertEqual(me.call("g684", p=0, x=1), "exit")
        self._refused("No TWP active")
        self.assertEqual(me.status, 1)
        self._same(me.rotation(), parent)
        self._same(me.origin(), at)

    def test_the_preview_does_not_mix_two_definitions(self):
        """R907 MT-I433: the preview lets a G68.2 replace the last one. The
        new Q1 falls on the old Q2, which made the old and new points a line."""
        me = self._machine(0)
        self.assertEqual(me.points("g682", self.GOOD), "ok")
        second = ((5, 6, 7), (10, 0, 0), (20, 0, 0), (10, 5, 0))
        was = me.defined
        self.assertEqual(me.points("g682", second, (0, 1, 2)), "ok")
        self.assertEqual(me.defined, was)
        self.assertEqual(me.points("g682", second, (3,)), "ok")
        self.assertEqual(me.defined, was + 1)
        self._same(me.origin(), (5, 6, 7))
        self.assertEqual(self.errors, [])

    OLD = ((9, 9, 9), (0, 0, 0), (0, 10, 0), (5, 5, 5))

    def _ready_for(self, name):
        """A controller on which `name` may define: G68.4 needs a plane."""
        me = self._machine(1)
        if name == "g684":
            me.orient()
        return me

    def test_only_the_order_q0_to_q3_defines_a_plane(self):
        """R908 MT-I435: with a free order one leftover block swallowed a
        whole new series and every block of it answered OK."""
        for name in ("g682", "g684"):
            for order in itertools.permutations(range(4)):
                with self.subTest(command=name, order=order):
                    me = self._ready_for(name)
                    was, status, at = me.defined, me.status, me.origin()
                    got = me.points(name, self.GOOD, order)
                    if order == (0, 1, 2, 3):
                        self.assertEqual((got, me.defined), ("ok", was + 1))
                        self.assertEqual(self.errors, [])
                        continue
                    self.assertEqual((got, me.defined), ("exit", was))
                    self._refused("from Q0 to Q3")
                    self.assertEqual(me.status, status)
                    self._same(me.origin(), at)

    def test_what_an_abort_left_ends_with_the_next_q0(self):
        for name in ("g682", "g684"):
            for left in ((0,), (0, 1), (0, 1, 2)):
                with self.subTest(command=name, left=left):
                    me, clean = self._ready_for(name), self._ready_for(name)
                    self.assertEqual(me.points(name, self.OLD, left), "ok")
                    was = me.defined
                    self.assertEqual(me.points(name, self.GOOD, (0, 1, 2)), "ok")
                    self.assertEqual(me.defined, was)
                    self.assertEqual(me.points(name, self.GOOD, (3,)), "ok")
                    self.assertEqual(me.defined, was + 1)
                    self.assertEqual(clean.points(name, self.GOOD), "ok")
                    self._same(me.rotation(), clean.rotation())
                    self._same(me.origin(), clean.origin())

    def test_a_program_cannot_go_on_with_anothers_points(self):
        for name in ("g682", "g684"):
            for left in ((0,), (0, 1), (0, 1, 2)):
                with self.subTest(command=name, left=left):
                    me = self._ready_for(name)
                    self.assertEqual(me.points(name, self.OLD, left), "ok")
                    was, me.filename = me.defined, "other.ngc"
                    self.assertEqual(
                        me.points(name, self.GOOD, range(len(left), 4)), "exit")
                    self._refused("from Q0 to Q3")
                    self.assertEqual(me.defined, was)

    def test_a_q_that_is_no_whole_number_is_refused(self):
        """R909 MT-I436: Q0.9 replaced the origin, Q3.9 published the plane."""
        for name in ("g682", "g684"):
            for p, calls, axis in ((2, 4, {"y": 10}), (3, 2, {"k": 1})):
                for q in (0.9, calls - 1 + 0.9, -0.5):
                    with self.subTest(command=name, p=p, q=q):
                        me = self._ready_for(name)
                        was, status, at = me.defined, me.status, me.origin()
                        for k in range(calls - 1):
                            self.assertEqual(me.call(name, p=p, q=k, x=10 * k, i=1), "ok")
                        self.assertEqual(me.call(name, p=p, q=q, x=99, **axis), "exit")
                        self._refused("must follow one another")
                        # the open series is gone with it
                        self.assertEqual(me.call(name, p=p, q=calls - 1, **axis), "exit")
                        self._refused("must follow one another")
                        self.assertEqual((me.defined, me.status), (was, status))
                        self._same(me.origin(), at)
            for p, q in ((0, 313.9), (1, 123.9)):
                with self.subTest(command=name, p=p, q=q):
                    me = self._ready_for(name)
                    was = me.defined
                    self.assertEqual(me.call(name, p=p, q=q, i=30), "exit")
                    self._refused("Q-Word")
                    self.assertEqual(me.defined, was)
                    self.assertEqual(me.call(name, p=p, q=float(int(q)), i=30), "ok")
                    self.assertEqual(me.defined, was + 1)

    def test_a_series_is_one_command_and_one_p_word(self):
        # the preview lets a G68.2 follow the points of an increment
        me = self._machine(0)
        me.orient()
        self.assertEqual(me.points("g684", self.OLD, (0, 1, 2)), "ok")
        was = me.defined
        self.assertEqual(me.points("g682", self.GOOD, (3,)), "exit")
        self._refused("from Q0 to Q3")
        self.assertEqual(me.defined, was)
        me = self._machine(1)
        self.assertEqual(me.points("g682", self.OLD, (0,)), "ok")
        self.assertEqual(me.call("g682", p=3, q=1, k=1), "exit")
        self._refused("from Q0 to Q1")
        self.assertEqual(me.status, 0)

    def test_an_early_refusal_ends_the_open_series(self):
        """R908 MT-I434: the refused command kept the points before it."""
        cases = [("g684", wrong, p) for wrong in ("g682", "g683") for p in (2, 3)]
        cases += [("g682", "g684", p) for p in (2, 3)]
        for name, wrong, p in cases:
            with self.subTest(series=name, refused=wrong, p=p):
                me = self._ready_for(name)
                parent, at = me.rotation(), me.origin()
                was, status = me.defined, me.status
                last = {2: 3, 3: 1}[p]
                for q in range(last):
                    self.assertEqual(me.call(name, p=p, q=q, x=10 * q, i=1), "ok")
                self.assertEqual(me.call(wrong, x=5), "exit")
                self.errors.clear()
                self.assertEqual(me.call(name, p=p, q=last, y=10, k=1), "exit")
                self._refused("must follow one another")
                self.assertEqual((me.defined, me.status), (was, status))
                self._same(me.rotation(), parent)
                self._same(me.origin(), at)


class TestCalcShortestDistance(unittest.TestCase):
    """Extracted from remap.py; the elif chain is the fix — upstream's final
    `else` bound to `if mode == 2`, clobbering every mode-1 result."""

    def test_mode0_wraparound(self):
        self.assertAlmostEqual(calc_shortest_distance(170, -170, 0), 20.0)
        self.assertAlmostEqual(calc_shortest_distance(-170, 170, 0), -20.0)
        self.assertAlmostEqual(calc_shortest_distance(0, 90, 0), 90.0)

    def test_mode1_positive_only_takes_the_long_way(self):
        # The clobbered case: shortest is -90, positive-only must be +270.
        self.assertAlmostEqual(calc_shortest_distance(0, -90, 1), 270.0)
        self.assertAlmostEqual(calc_shortest_distance(0, 90, 1), 90.0)

    def test_mode2_negative_only_takes_the_long_way(self):
        self.assertAlmostEqual(calc_shortest_distance(0, 90, 2), -270.0)
        self.assertAlmostEqual(calc_shortest_distance(0, -90, 2), -90.0)

    def test_zero_move(self):
        self.assertAlmostEqual(calc_shortest_distance(35, 35, 0), 0.0)
        self.assertAlmostEqual(calc_shortest_distance(35, 35, 1), 0.0)
        # Upstream-inherited asymmetry, pinned deliberately: mode 2 treats
        # dist 0 as ">= 0, go the other way" and returns a full -360. The
        # extraction only fixes the else-binding; changing this would change
        # P2 semantics beyond what the fix claims.
        self.assertAlmostEqual(calc_shortest_distance(35, 35, 2), -360.0)


class TestCalcRotaryMoveWithJointLimits(unittest.TestCase):
    """Extracted from remap.py for TWP-03 (review 2026-09-14): upstream's
    mode-0 over-limit branch returned the raw target without checking it —
    (0 → 150 within ±100) came back as (150, 150)."""

    def _m(self, pos, trgt, hi, lo, mode=0):
        return calc_rotary_move_with_joint_limits(
            math.radians(pos), math.radians(trgt), hi, lo, mode)

    def _eq(self, got, theta, dist):
        self.assertIsNotNone(got[0]); self.assertIsNotNone(got[1])
        self.assertAlmostEqual(got[0], theta, places=6)
        self.assertAlmostEqual(got[1], dist, places=6)

    def test_review_case_150_at_pm100_refuses(self):
        # The probe's exact call: neither +150 nor −210 fits ±100.
        self.assertEqual(self._m(0, 150, 100, -100), (None, None))
        self.assertEqual(self._m(0, -150, 100, -100), (None, None))

    def test_inside_limits_takes_the_shortest_way(self):
        self._eq(self._m(0, 90, 100, -100), 90, 90)
        self._eq(self._m(0, -90, 100, -100), -90, -90)

    def test_over_max_falls_back_to_the_negative_way_inside_limits(self):
        # pos 80 → target 150: +70 lands on 150 > 100; the other way, −290,
        # lands on −210, inside ±250 — the "longer way" upstream never took.
        self._eq(self._m(80, 150, 100, -250), -210, -290)

    def test_over_min_falls_back_to_the_positive_way(self):
        self._eq(self._m(-80, -150, 250, -100), 210, 290)

    def test_wrap_at_pm180(self):
        self._eq(self._m(170, -170, 200, -200), 190, 20)
        # with ±180 the short way overshoots; the long way (−340) lands on −170
        self._eq(self._m(170, -170, 180, -180), -170, -340)

    def test_asymmetric_limits(self):
        # [-30, 300]: 0 → −90 breaks the floor; +270 fits.
        self._eq(self._m(0, -90, 300, -30), 270, 270)
        # [-300, 30]: 0 → 90 breaks the ceiling; −270 fits.
        self._eq(self._m(0, 90, 30, -300), -270, -270)

    def test_multi_turn_limits_prefer_the_shortest(self):
        self._eq(self._m(350, -10, 400, -400), 350, 0)    # already equivalent
        self._eq(self._m(350, 30, 400, -400), 390, 40)     # past 360 is fine

    def test_endpoints_inclusive(self):
        self._eq(self._m(0, 100, 100, -100), 100, 100)
        self._eq(self._m(0, -100, 100, -100), -100, -100)

    def test_mode1_and_mode2_never_change_direction(self):
        # positive-only: 0 → −90 is +270; blocked by max 100 → no solution,
        # never the negative way.
        self.assertEqual(self._m(0, -90, 100, -100, 1), (None, None))
        self._eq(self._m(0, -90, 300, -100, 1), 270, 270)
        self.assertEqual(self._m(0, 90, 100, -100, 2), (None, None))
        self._eq(self._m(0, 90, 100, -300, 2), -270, -270)

    def test_returned_travel_matches_returned_target_and_both_limits_hold(self):
        # Property over a grid: every non-None result is an angle equivalent
        # to the target, inside both limits, with dist == theta − pos.
        for lo, hi in ((-100, 100), (-30, 300), (-400, 400), (-180, 180)):
            for pos in range(lo, hi + 1, 37):
                for trgt in range(-180, 181, 23):
                    for mode in (0, 1, 2):
                        theta, dist = self._m(pos, trgt, hi, lo, mode)
                        if theta is None:
                            self.assertIsNone(dist)
                            continue
                        self.assertAlmostEqual(theta, pos + dist, places=6)
                        self.assertGreaterEqual(theta, lo - 1e-9, (lo, hi, pos, trgt, mode))
                        self.assertLessEqual(theta, hi + 1e-9, (lo, hi, pos, trgt, mode))
                        self.assertAlmostEqual(((theta - trgt) + 180.0) % 360.0 - 180.0, 0.0, places=6)
                        if mode == 1:
                            self.assertGreaterEqual(dist, 0.0)
                        if mode == 2:
                            self.assertLessEqual(dist, 0.0)


class TestRotaryWithin(unittest.TestCase):
    """The orient readback compare (TWP-04): wrap-aware, tolerance inclusive."""

    def test_delta_is_shortest_signed(self):
        self.assertAlmostEqual(rotary_delta_deg(10, 350), 20.0)
        self.assertAlmostEqual(rotary_delta_deg(350, 10), -20.0)
        self.assertAlmostEqual(rotary_delta_deg(-180, 180), 0.0)

    def test_within(self):
        self.assertTrue(rotary_within(359.99, -0.01, ROTARY_READBACK_TOL_DEG))
        self.assertTrue(rotary_within(130.2455, 130.2455 + ROTARY_READBACK_TOL_DEG * 0.9, ROTARY_READBACK_TOL_DEG))
        self.assertFalse(rotary_within(130.2455, 130.2455 + 2 * ROTARY_READBACK_TOL_DEG, ROTARY_READBACK_TOL_DEG))
        self.assertFalse(rotary_within(0, 180, ROTARY_READBACK_TOL_DEG))


if __name__ == "__main__":
    unittest.main()
