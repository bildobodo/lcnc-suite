"""Independent off-centre circle and KEEP/unknown counterexamples."""
from dataclasses import replace
import math
from pathlib import Path
import re
import unittest

from plane_setup import Plane
from plane_results import LocalResults, hole_from_centers, local_message
from test_plane_points import basis


class LocalResultTests(unittest.TestCase):
    def test_k261_confirmed_restore_retires_the_old_stopped_result_reason(self):
        results = LocalResults('id', basis(), (0.,)*10)
        results.used(False)
        self.assertIsNotNone(results.wire()['invalid_reason'])
        results.used(True)
        row = results.wire()
        self.assertTrue(row['applied'])
        self.assertIsNone(row['invalid_reason'])
        self.assertFalse(row['valid'], 'completed measurements must not be reused')

    def test_both_routines_guard_full_start_before_first_motion(self):
        # Interpreter boundary: all three work coordinates are supplied,
        # including transverse axes. GT retains its exact 2e-6 threshold;
        # the interpreter's approximate EQ/NE/LE/GE must not replace it.
        root = Path(__file__).resolve().parents[1]/'subroutines/plane_setup'
        for name, first in (('plane_face_z', 6), ('plane_local_stroke', 20)):
            with self.subTest(name=name):
                source = (root/(name+'.ngc')).read_text()
                start = source.index('o<start_pose> if')
                end = source.index('o<start_pose> endif')
                guard = source[start:end]
                for axis, arg in zip('xyz', range(first, first+3)):
                    self.assertIn(f'ABS[#<_{axis}>-#{arg}] GT 0.000002', guard)
                self.assertIn('(abort,', guard)
                self.assertLess(end, source.index('G38.3 '))
                self.assertLess(end, source.index('G1 '))
                self.assertTrue(all(len(line.encode()) <= 254 for line in source.splitlines()))

    def test_local_routine_has_no_frame_or_rotary_write(self):
        path = Path(__file__).resolve().parents[1]/'subroutines/plane_setup/plane_local_stroke.ngc'
        source = path.read_text()
        code = re.sub(r'\([^)]*\)', '', source).upper()
        self.assertIsNone(re.search(r'\b(?:G10|G69|G68\.[0-9]|M530|G92)\b', code))
        self.assertIsNone(re.search(r'\b[ABC]\s*#', code))
        self.assertIsNone(re.search(r'#(?:\d+|\[).*=', code))
        self.assertIn('#[5221+#<INDEX>]', code)
        # The gateway supplies the file's precision, the routine checks all
        # ten live interpreter fields against the corresponding arguments.
        self.assertIn('#<PARAMETER_FILE_TOL> = #19', code)
        self.assertIn('ABS[#[5221+#<INDEX>]-#[9+#<INDEX>]] GT #<PARAMETER_FILE_TOL>', code)
        self.assertTrue(all(len(line.encode()) < 255 for line in source.splitlines()))

    def test_off_center_chords_are_not_diameters(self):
        # Bore R=10, ball r=2: ball centre lies on a circle of radius 8.
        # Start (3,-2) relative to the bore centre (10,20).
        points = [(10-math.sqrt(60), 18., -4.), (10+math.sqrt(60), 18., -4.),
                  (13., 20-math.sqrt(55), -4.), (13., 20+math.sqrt(55), -4.)]
        result = hole_from_centers(points, 2., 19.99, 20.01)
        self.assertEqual(result['center'], (10., 20., -4.))
        self.assertAlmostEqual(result['diameter_mm'], 20.)
        self.assertGreater(abs(points[1][0]-points[0][0]+4-20), .5)
        with self.assertRaises(ValueError):
            hole_from_centers(points, 2., 12., 14.)

    def test_missing_values_are_not_zero_or_keep(self):
        p = Plane((11., 12., 13.), ((0., -1., 0.), (1., 0., 0.), (0., 0., 1.)))
        b = basis()
        b = replace(b, measurement=replace(b.measurement, plane=p))
        results = LocalResults('id', b, (0.,)*10)
        results.begin('z', False)
        results.end('z', {'z_mm': 2.}, 1, None)
        choices = {'x': 'KEEP', 'y': 'KEEP', 'z': 'measured', 'yaw': 'KEEP'}
        target = results.target('z', choices)
        self.assertEqual(target.origin, (11., 12., 15.))
        self.assertEqual(target.rotation, p.rotation)
        for wrong in ({k: v for k, v in choices.items() if k != 'x'}, {**choices, 'x': 'measured'},
                      {**choices, 'x': None}, {**choices, 'yaw': 0}):
            with self.assertRaises(ValueError):
                results.target('z', wrong)

    def test_all_four_named_corners_and_separate_z(self):
        # Independent rectangle rotated +3 degrees, origin (7,9), r=2.
        angle = math.radians(3.)
        c, s = math.cos(angle), math.sin(angle)
        def point(x, y):
            return (7+c*x-s*y, 9+s*x+c*y, -6.)
        for name in ('front_left', 'front_right', 'back_left', 'back_right'):
            front, right = (-1 if name.startswith('front') else 1), (1 if name.endswith('right') else -1)
            points = [point(-20, 2*front), point(20, 2*front), point(2*right, -20), point(2*right, 20)]
            results = LocalResults('id', basis(), (0.,)*10)
            for key, p in zip(('corner_x_1', 'corner_x_2', 'corner_y_1', 'corner_y_2'), points):
                results.begin(key, False)
                results.end(key, {'center': p, 'corner': name}, 1, None)
            candidate = results.candidate('corner')['values']
            self.assertAlmostEqual(candidate['x'], 7.)
            self.assertAlmostEqual(candidate['y'], 9.)
            self.assertAlmostEqual(candidate['yaw'], 3.)
            self.assertIsNone(candidate['z'])
            target = results.target('corner', {'x': 'measured', 'y': 'measured', 'z': 'KEEP', 'yaw': 'measured'})
            self.assertAlmostEqual(target.origin[2], 0.)
            results.begin('corner_x_1', True)
            results.end('corner_x_1', None, 2, 'aborted')
            self.assertIsNone(results.candidate('corner')['values']['x'])

    def test_drawing_coordinates_and_basis_change(self):
        results = LocalResults('id', basis(), (0.,)*10)
        a = math.radians(3)
        for index, (x, y) in enumerate(((-50., 12.), (-10., 12.)), 1):
            results.begin(f'hole_{index}', False)
            results.end(f'hole_{index}', {'center': (7+x*math.cos(a)-y*math.sin(a),
                9+x*math.sin(a)+y*math.cos(a), -6.), 'drawing_xy': (x, y)}, index, None)
        values = results.candidate('holes')['values']
        for key, expected in (('x', 7.), ('y', 9.), ('yaw', 3.)):
            self.assertAlmostEqual(values[key], expected)
        results.observe(results.basis, (1.,)+(0.,)*9)
        results.observe(results.basis, results.fixture)
        self.assertFalse(results.wire()['valid'])
        with self.assertRaises(ValueError):
            results.target('holes', dict.fromkeys(('x', 'y', 'z', 'yaw'), 'KEEP'))

    def test_message_proves_stroke_kind_and_finite_coordinates(self):
        text = ('LCNC_PLANE_LOCAL run=2.000000 step=3 action=1 axis=2 code=0 contact=1 '
                'x=2 y=3 z=-8 start=-5 end=3 free=0')
        self.assertTrue(local_message(text)['ok'])
        self.assertFalse(local_message(text.replace('contact=1', 'contact=0'))['ok'])
        self.assertFalse(local_message(text.replace('action=1', 'action=2'))['ok'])
        for old, new in (('run=2.000000', 'run=2.1'), ('step=3', 'step=33'), ('x=2', 'x=nan'), ('axis=2', 'axis=4')):
            with self.assertRaises(ValueError):
                local_message(text.replace(old, new))
