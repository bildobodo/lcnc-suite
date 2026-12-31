"""The native proof's independent math and servo column mapping, off-machine."""
import importlib.util
import math
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('twp_setup_driver', Path(__file__).resolve().parents[1]/'scripts/twp_setup_native.py')
assert spec is not None and spec.loader is not None
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)


class TestNativePlaneProof(unittest.TestCase):
    def test_intrinsic_xyz_order_is_not_exchanged(self):
        rx, ry = driver.rotation([1, 0, 0], 90), driver.rotation([0, 1, 0], 90)
        expected = [[0, 0, 1], [1, 0, 0], [0, 1, 0]]
        self.assertLess(driver.error(sum(driver.mm(rx, ry), []), sum(expected, [])), 1e-12)
        self.assertGreater(driver.error(sum(driver.mm(ry, rx), []), sum(expected, [])), .9)

    def test_servo_columns_include_the_rotaries_and_no_missing_or_nan_passes(self):
        def sample(values):
            return [0, 0, values]
        rows = [sample([float(i) for i in range(17)]) for _ in range(3)]
        self.assertEqual(driver.joints(rows[0]), [0, 1, 2, 14, 15, 16])
        rows[1][2][15] += .25
        self.assertEqual(driver.motion(rows, (0, 1, 2, 3)), 0)
        self.assertEqual(driver.motion(rows, (4, 5)), .25)
        for i in (0, 16):
            rows[2][2][i] = math.nan
            self.assertEqual(driver.motion(rows, range(6)), math.inf)
        self.assertEqual(driver.motion([], range(6)), math.inf)
        for bad in ([math.nan, 0], [0, math.nan], [0, math.inf], []):
            self.assertEqual(driver.error([0, 0], bad), math.inf)
