"""Independent Rodrigues oracle for the bounded two-branch head solve."""
import math
import random
import unittest
from plane_head import head_solution


def normal(b, c, nu, a=0):
    # Rodrigues, directly in vectors, then Rz(C), then table Rx(A).
    br, cr, nr, ar = map(math.radians, (b, c, nu, a))
    u = (0., math.sin(nr), math.cos(nr))
    cross = (u[1], -u[0], 0.)
    v = [float(i == 2)*math.cos(br) + cross[i]*math.sin(br) + u[i]*u[2]*(1-math.cos(br)) for i in range(3)]
    x, y, z = math.cos(cr)*v[0]-math.sin(cr)*v[1], math.sin(cr)*v[0]+math.cos(cr)*v[1], v[2]
    return (x, math.cos(ar)*y-math.sin(ar)*z, math.sin(ar)*y+math.cos(ar)*z)


class TestHeadSolution(unittest.TestCase):
    def test_k274_upright_chooses_nearest_legal_full_turn_on_both_axes(self):
        from plane_head import upright_solution
        self.assertEqual(upright_solution(350, -350, (0, 400), (-400, 0)), (360, -360))
        self.assertEqual(upright_solution(719, -719, (-720, 720), (-720, 720)), (720, -720))
        self.assertEqual(upright_solution(20, 40, (-185, 185), (-320, 320)), (0, 0))
        self.assertEqual(upright_solution(360, -360, (360, 360), (-360, -360)), (360, -360))
        rng = random.Random(274)
        choices = (-720, -360, 0, 360, 720)
        for _ in range(512):
            b, c = rng.uniform(-720, 720), rng.uniform(-720, 720)
            expected = tuple(min(choices, key=lambda v: abs(v-current)) for current in (b, c))
            self.assertEqual(upright_solution(b, c, (-720, 720), (-720, 720)), expected)

    def test_k274_upright_refuses_unknown_or_excluded_zero(self):
        from plane_head import upright_solution
        for b, c, bb, cc in ((10, 0, (1, 20), (-360, 360)),
                             (0, 10, (-180, 180), (1, 20)),
                             (200, 0, (-180, 180), (-360, 360)),
                             (0, 0, (10, -10), (-360, 360)),
                             (0, 0, (-180,), (-360, 360))):
            with self.subTest(values=(b, c, bb, cc)), self.assertRaises(ValueError):
                upright_solution(b, c, bb, cc)
        for bad in (None, True, float('nan'), float('inf')):
            for args in ((bad, 0, (-180, 180), (-360, 360)),
                         (0, bad, (-180, 180), (-360, 360)),
                         (0, 0, (bad, 180), (-360, 360)),
                         (0, 0, (-180, 180), (-360, bad))):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    upright_solution(*args)

    def test_two_branches_and_periodic_limits(self):
        n = normal(35, 70, 45)
        for bounds, current in (((1, 90), 20), ((-90, -1), -20), ((361, 450), 380)):
            b, c = head_solution(n, 0, current, 30, 45, bounds, (-720, 720))
            self.assertTrue(bounds[0] <= b <= bounds[1])
            self.assertLess(max(abs(x-y) for x, y in zip(normal(b, c, 45), n)), 1e-10)

    def test_random_table_and_head_poses_against_rodrigues(self):
        rng = random.Random(2302)
        wrong_table_sign_detected = 0
        for _ in range(2048):
            b, c, a, nu = rng.uniform(-170, 170), rng.uniform(-350, 350), rng.uniform(-170, 170), rng.uniform(15, 85)
            n = normal(b, c, nu, a)
            bb, cc = head_solution(n, a, b, c, nu, (-720, 720), (-720, 720))
            self.assertLess(max(abs(x-y) for x, y in zip(normal(bb, cc, nu, a), n)), 1e-8)
            wrong_table_sign_detected += max(abs(x-y) for x, y in zip(normal(bb, cc, nu, -a), n)) > 1e-5
        self.assertGreater(wrong_table_sign_detected, 2000)

    def test_no_bounded_solve(self):
        for n, b, nu, limits in (((0, 0, -1), 0, 30, (-90, 90)),
                                  (normal(50, 20, 45), 0, 45, (-5, 5)),
                                  ((0, 0, 1), 200, 45, (-90, 90)),
                                  ((0, 0, 1), 0, 0, (-90, 90)),
                                  ((0, 0, 2), 0, 45, (-90, 90))):
            with self.assertRaises(ValueError):
                head_solution(n, 0, b, 0, nu, limits, (-360, 360))

    def test_upright_keeps_c_and_nonfinite_refuses(self):
        self.assertEqual(head_solution((0, 0, 1), 0, 0, 400, 45, (-90, 90), (350, 450)), (0, 400))
        for value in (None, True, float('nan'), float('inf')):
            with self.assertRaises(ValueError):
                head_solution((0, 0, 1), 0, 0, 0, value, (-90, 90), (-360, 360))
