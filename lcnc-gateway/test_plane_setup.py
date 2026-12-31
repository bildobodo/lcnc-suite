"""Independent coordinates and physical invariants, not saved implementation output."""
from dataclasses import replace
import math
import random
import unittest
from unittest.mock import patch

import plane_setup as p

IDENTITY = ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.))


def apply(m, v):
    return tuple(sum(m[i][j]*v[j] for j in range(3)) for i in range(3))


def quaternion_matrix(q):
    w, x, y, z = q
    return ((1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)),
            (2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)),
            (2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)))


class PlaneSetupTests(unittest.TestCase):
    def close(self, actual, expected, tol=1e-9):
        self.assertIsNotNone(actual)
        self.assertEqual(len(actual), len(expected))
        for a, b in zip(actual, expected):
            self.assertAlmostEqual(a, b, delta=tol)

    def matrix_close(self, actual, expected, tol=1e-9):
        self.assertIsNotNone(actual)
        for a, b in zip(actual, expected):
            self.close(a, b, tol)

    def test_intrinsic_angles_have_declared_noncommuting_order(self):
        # +90 X then carried +90 Y: local X goes to machine +Y, local
        # Y to +Z and local Z to +X. Reversing the multiplication fails.
        self.matrix_close(p.matrix_from_angles(90, 90, 0), ((0, 0, 1), (1, 0, 0), (0, 1, 0)))
        self.matrix_close(p.matrix_from_angles(0, 0, 0), IDENTITY)
        self.assertIsNone(p.matrix_from_angles(1, None, 3))

    def test_euler_poles(self):
        for first, middle, last, canonical in ((37, 0, -22, (15, 0, 0)),
                                               (37, 180, -22, (59, 180, 0))):
            m = p.matrix_from_euler313(first, middle, last)
            angles = p.euler313_from_matrix(m)
            self.close(angles, canonical)
            self.matrix_close(p.matrix_from_euler313(*angles), m)
        for middle in (1e-10, 180-1e-10, 1e-6, 180-1e-6):
            m = p.matrix_from_euler313(31, middle, -47)
            self.matrix_close(p.matrix_from_euler313(*p.euler313_from_matrix(m)), m, 2e-11)

    def test_command_from_independent_quaternions_and_rounding(self):
        rng = random.Random(22)
        for _ in range(500):
            q = [rng.gauss(0, 1) for _ in range(4)]
            norm = math.sqrt(sum(x*x for x in q))
            matrix = quaternion_matrix([x/norm for x in q])
            plane = p.Plane((12.123456789, -34, 56), matrix)
            line = p.definition_command(plane)
            self.assertTrue(line.startswith("G68.2 P0 Q313 R0 "))
            self.assertNotIn("P1", line)
            words = {word[0]: float(word[1:]) for word in line.split()[4:]}
            actual = p.matrix_from_euler313(words["I"], words["J"], words["K"])
            self.matrix_close(actual, matrix, 3e-11)
            self.assertTrue(p.definition_matches(plane, p.Plane(tuple(words[a] for a in "XYZ"), actual)))
        self.assertIsNone(p.definition_command(p.Plane(None, IDENTITY)))
        self.assertIsNone(p.definition_matches(p.Plane(None, IDENTITY), p.Plane(None, IDENTITY)))
        self.assertFalse(p.definition_matches(p.Plane((0, 0, 0), IDENTITY), p.Plane((0, 0, .01), IDENTITY)))

    def test_invalid_rotation_and_nonfinite_inputs(self):
        for matrix in (((1, 0, 0), (0, 1, 0), (0, 0, -1)),
                       ((1, 0, 0), (0, 1, 0), (0, .01, 1)),
                       ((1, 0, 0), (0, 1, 0), (0, 0, math.nan))):
            with self.assertRaises(ValueError):
                p.euler313_from_matrix(matrix)
        for bad in (math.inf, math.nan, True):
            with self.assertRaises(ValueError):
                p.matrix_from_angles(bad, 0, 0)
        with self.assertRaises(ValueError):
            p.plane_from_points((0, 0), (1, 0, 0), (0, 1, 0))

    def test_three_compensated_points_and_fourth(self):
        # Plane z=5, y-axis sloped 3/4 in Y/Z: normal (0,-.6,.8).
        plane = p.plane_from_points((10, 20, 5), (40, 20, 5), (15, 60, 35))
        self.close(plane.origin, (10, 20, 5))
        self.matrix_close(plane.rotation, ((1, 0, 0), (0, .8, -.6), (0, .6, .8)))
        self.assertAlmostEqual(p.fourth_point_distance(plane, (14, 28, 11)), 0)
        self.assertAlmostEqual(p.fourth_point_distance(plane, (14, 26.8, 12.6)), 2)
        self.assertAlmostEqual(p.fourth_point_distance(plane, (14, 29.2, 9.4)), -2)
        self.assertIsNone(p.fourth_point_distance(plane, (1, None, 3)))

    def test_existing_axes_are_reused(self):
        with patch.object(p, "_axes_from_points", wraps=p._axes_from_points) as existing:
            self.assertIsNotNone(p.plane_from_points((0, 0, 0), (2, 0, 0), (1, 3, 0)))
            existing.assert_called_once_with((0., 0., 0.), (2., 0., 0.), (1., 3., 0.))
        self.assertIn("twp_transform.py", p._axes_from_points.__code__.co_filename)

    def test_quality_degenerate_and_short_baseline(self):
        q = p.point_quality((0, 0, 0), (4, 0, 0), (0, 3, 0))
        self.assertEqual(q.span_mm, 5)
        self.assertEqual(q.twice_area_mm2, 12)
        self.assertEqual(q.minimum_altitude_mm, 2.4)
        self.assertEqual(q.sine_at_first, 1)
        for points in (((0, 0, 0), (0, 0, 0), (2, 0, 0)),
                       ((0, 0, 0), (1, 0, 0), (2, 1e-10, 0))):
            self.assertIsNone(p.plane_from_points(*points))
        q_small = p.point_quality((0, 0, 0), (.004, 0, 0), (0, .003, 0))
        self.assertAlmostEqual(q_small.minimum_altitude_mm, q.minimum_altitude_mm/1000)
        self.assertIsNone(p.point_quality(None, (1, 0, 0), (0, 1, 0)))

    def test_all_four_outside_corners_radius_and_contact_depth(self):
        for name, sx, sy in (("front_left", -1, -1), ("front_right", 1, -1),
                             ("back_left", -1, 1), ("back_right", 1, 1)):
            with self.subTest(corner=name):
                # Physical corner (12,25,30), contacts six mm below face.
                # First line advances +X, second +Y, ball radius 2.
                x = ((2, 25+sy*2, 24), (8, 25+sy*2, 24))
                y = ((12+sx*2, 30, 24), (12+sx*2, 40, 24))
                got = p.outside_corner(x, y, name, 2, 30)
                self.close(got.origin, (12, 25, 30))
                self.assertAlmostEqual(got.yaw_deg, 0)
                self.assertAlmostEqual(got.discrepancy, 0)

    def test_21b_rotated_outside_fixture(self):
        # Independent scalar coordinate construction, matching 21b. Wrong
        # compensation moves the result by two ball radii on each wall.
        c, s = math.cos(math.radians(3)), math.sin(math.radians(3))
        h = 32.88924172750679
        x = tuple((12+c*t+2*s, 25+s*t-2*c, h-6) for t in (-55, -10))
        y = tuple((12-s*t+2*c, 25+c*t+2*s, h-6) for t in (8, 45))
        got = p.outside_corner(x, y, "front_right", 2, h)
        self.close(got.origin, (12, 25, h))
        self.assertAlmostEqual(got.yaw_deg, 3)
        self.assertIsNone(p.outside_corner(x, y, "front_right", None, h))
        self.assertIsNone(p.outside_corner(x, y, "front_right", 2, None))
        with self.assertRaises(ValueError):
            p.outside_corner(x, tuple(reversed(y)), "front_right", 2, h)
        with self.assertRaises(ValueError):
            p.outside_corner(x, x, "front_right", 2, h)

    def test_two_holes_use_nonzero_drawing_coordinates(self):
        # Drawing delta (30,40), rotated +90 and translated (12,25):
        # p=(-50,12) -> (0,-25), q=(-20,52) -> (-40,5).
        got = p.two_holes((0, -25, 24), (-40, 5, 24), (-50, 12), (-20, 52), 30)
        self.close(got.origin, (12, 25, 30))
        self.assertAlmostEqual(got.yaw_deg, 90)
        self.assertEqual(got.discrepancy, 0)
        with self.assertRaises(ValueError):
            p.two_holes((0, -25, 24), (-41, 5, 24), (-50, 12), (-20, 52), 30)
        with self.assertRaises(ValueError):
            p.two_holes((0, 0, 0), (0, 0, 0), (1, 2), (1, 2), 0)
        self.assertIsNone(p.two_holes((0, 0, 0), (1, 0, 0), None, (1, 0), 0))

    def test_refine_uses_old_local_frame_for_offset_and_right_composes_yaw(self):
        # +90 about X maps old local Y to parent Z. A local yaw then maps
        # new X to old Y, hence parent Z. Left composition gives parent Y.
        old = p.Plane((100, 200, 300), ((1, 0, 0), (0, 0, -1), (0, 1, 0)))
        got = p.refine_plane(old, (2, 3, 4), 90)
        self.close(got.origin, (102, 196, 303))
        self.close(apply(got.rotation, (1, 0, 0)), (0, 0, 1))
        self.close(apply(got.rotation, (0, 0, 1)), (0, -1, 0))
        self.assertEqual(old.origin, (100, 200, 300))
        self.close(p.refine_plane(old, (p.KEEP, p.KEEP, 4)).origin, (100, 196, 300))
        self.close(p.refine_plane(old, (2, 3, p.KEEP)).origin, (102, 200, 303))

    def test_21b_complete_origin_and_normal(self):
        old = p.Plane((0, 0, 0), p.matrix_from_angles(20, 0, 0))
        got = p.refine_plane(old, (12, 25, 32.88924172750679), 3)
        self.close(got.origin, (12, 12.243532350133274, 39.45628133772384))
        self.close(apply(got.rotation, (0, 0, 1)), (0, -0.3420201433256687, 0.9396926207859084))

    def test_keep_and_unknown_are_distinct(self):
        old = p.Plane((1, 2, 3), IDENTITY)
        self.assertEqual(p.refine_plane(old), old)
        self.assertIsNone(p.refine_plane(old, (p.KEEP, None, p.KEEP)).origin)
        self.assertIsNone(p.refine_plane(old, yaw=None).rotation)
        self.assertEqual(p.refine_plane(old, yaw=None).origin, old.origin)
        unknown = p.Plane(None, None)
        self.assertEqual(p.refine_plane(unknown), unknown)
        self.assertIsNone(p.refine_plane(unknown, (0, 0, 0), 0).origin)
        self.assertIsNone(p.Plane((None, 2, 3), IDENTITY).origin)

    def test_measurement_basis_unknowns_and_each_invalidation(self):
        a = p.MeasurementBasis(99, 50, 2, (0, 0, 0), (0,)*10, "ref-3", "link-7", "plane",
                               p.Plane((0, 0, 0), IDENTITY))
        self.assertTrue(p.basis_matches(a, a))
        for name, value in (("tool", 1), ("length", 51), ("ball_radius", 3), ("table_pose", (10, 0, 0)),
                            ("datum", (1,)*10), ("reference_epoch", "ref-4"), ("connection_epoch", "link-8"),
                            ("frame", "machine"), ("plane", p.Plane((1, 0, 0), IDENTITY))):
            with self.subTest(field=name):
                self.assertFalse(p.basis_matches(a, replace(a, **{name: value})))
                self.assertIsNone(p.basis_matches(a, replace(a, **{name: None})))
        self.assertIsNone(p.basis_matches(p.MeasurementBasis(), p.MeasurementBasis()))
        with self.assertRaises(ValueError):
            p.MeasurementBasis(ball_radius=-1)
        with self.assertRaises(ValueError):
            p.MeasurementBasis(datum=(0, 0, 0))


if __name__ == "__main__":
    unittest.main()
