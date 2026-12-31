"""The native oracle must not compare two identically rounded readers."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest

spec = importlib.util.spec_from_file_location('twp_precision_oracle',
    Path(__file__).resolve().parents[1]/'scripts/twp_setup_native.py')
assert spec is not None and spec.loader is not None
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)


class NativePrecisionTests(unittest.TestCase):
    def test_rounding_is_allowed_but_live_and_saved_changes_are_detected(self):
        wanted = (-100.12345678, 140.23456789, -725.0123456)+(0.,)*7
        saved = dict(zip(range(5221, 5231), (float(f'{v:.6f}') for v in wanted)))
        nr = SimpleNamespace(_vars=lambda _client, _keys: dict(saved))
        stat = SimpleNamespace(poll=lambda: None, g5x_index=1, g5x_offset=wanted[:9], rotation_xy=0.)
        self.assertTrue(native.g54_matches(nr, None, stat))
        # Invisible in a six-place reader, visible in the independent live read.
        stat.g5x_offset = (wanted[0]+1e-8, *wanted[1:9])
        self.assertFalse(native.g54_matches(nr, None, stat))
        stat.g5x_index = 6
        self.assertTrue(native.g54_matches(nr, None, stat))
        saved[5221] += .001
        self.assertFalse(native.g54_matches(nr, None, stat))

    def test_disposable_setup_writes_the_unrounded_oracle(self):
        lines = []
        native.set_fractional_g54(lines.append)
        self.assertEqual(lines, ['G21 G90', 'G10 L2 P1 X-100.12345678 Y140.23456789 Z-725.01234560 '
            'A0.00000000 B0.00000000 C0.00000000 U0.00000000 V0.00000000 W0.00000000 R0.00000000'])
