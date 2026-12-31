"""Independent contact geometry and stale-result counterexamples."""
from dataclasses import replace
import math
import unittest

from plane_setup import Plane, MeasurementBasis
import plane_points as p

I = ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.))


def basis():
    return p.PointBasis(MeasurementBasis(tool=99, length=80., ball_radius=2.,
        table_pose=(0., 0., 0.), datum=(0.,)*10, reference_epoch='home.1',
        connection_epoch='link.1', frame='identity/G54', plane=Plane((0.,)*3, I)),
        (0., 0., 80., 0., 0., 0., 0., 0., 0.), 1, 0., (35., 125.), 45., 'reader.1', (False,), (140., 480., 0., 0.))


class FacePointMathTests(unittest.TestCase):
    def close(self, a, b):
        for x, y in zip(a, b):
            self.assertAlmostEqual(x, y, delta=1e-9)

    def test_radius_is_added_in_room_before_table_rotation(self):
        # Independent Rx(+A) point transform around the actual table axis.
        for a in (-73., 32., 90.):
            s, c = math.sin(math.radians(a)), math.cos(math.radians(a))
            raw, datum, radius, pivot = (7., 23., -11.), (31., -15., 48.)+(0.,)*7, 3., (35., 125.)
            x, y, z = (raw[j]+datum[j]+(radius if j == 2 else 0.) for j in range(3))
            expected = (x-datum[0], pivot[0]+c*(y-pivot[0])-s*(z-pivot[1])-datum[1],
                        pivot[1]+s*(y-pivot[0])+c*(z-pivot[1])-datum[2])
            self.close(p.center_in_table(raw, (0., 0., 1.), radius, datum, a, pivot), expected)
            # The old-looking shortcut differs by radius*(Rz-z), even when
            # all offsets and the contact's own transform are otherwise right.
            wrong = (expected[0], expected[1]+s*radius, expected[2]+(1-c)*radius)
            self.assertGreater(math.dist(expected, wrong), .5)

    def test_common_normal_radius_and_orthogonal_origin(self):
        for tilt in (20., 75., 89.9):
            s, c = math.sin(math.radians(tilt)), math.cos(math.radians(tilt))
            normal, distance, r = (0., -s, c), 12., 2.
            centers = [(x, distance*normal[1]+v*c+r*normal[1],
                        distance*normal[2]+v*s+r*normal[2]) for x, v in ((-30., -20.), (50., -20.), (10., 40.))]
            result = p.face_from_centers(centers, r, (0., 0., 1.))
            self.assertTrue(result['ok'])
            self.close(result['plane']['origin'], tuple(distance*v for v in normal))
            self.close([row[2] for row in result['plane']['rotation']], normal)
            self.assertAlmostEqual(result['tilt_deg'], tilt, delta=1e-9)
            # Per-point Z subtraction leaves a parallel but misplaced face.
            wrong_distance = distance+r*(1-c)
            self.assertGreater(abs(wrong_distance-distance), .1)
            four = tuple(centers[2][i]+.35*normal[i] for i in range(3))
            result4 = p.face_from_centers([*centers, four], r, (0., 0., 1.))
            self.assertTrue(result4['ok'])
            self.assertAlmostEqual(result4['fourth_distance_mm'], .35)
            reverse = p.face_from_centers([centers[2], centers[1], centers[0]], r, (0., 0., 1.))
            self.close(reverse['plane']['origin'], result['plane']['origin'])

    def test_nearly_collinear_names_apex(self):
        result = p.face_from_centers([(0., 0., 4.), (10., 0., 4.), (4., 1e-10, 4.)], 2., (0., 0., 1.))
        self.assertFalse(result['ok'])
        self.assertEqual(result['remeasure_slot'], 3)
        for scale in (.01, 1., 100.):
            points = [(0., 0., 4.), (100*scale, 0., 4.), (40*scale, .05*scale, 4.)]
            self.assertFalse(p.face_from_centers(points, 2., (0., 0., 1.))['ok'])

    def test_basis_change_is_sticky_for_every_field(self):
        original = basis()
        changes = [replace(original, reader_epoch='reader.2'), replace(original, calibration_revision=2),
                   replace(original, calibration_value=.01), replace(original, pivot=(36., 125.)),
                   replace(original, nutation=50.), replace(original, plane_signature=(True,)),
                   replace(original, head_geometry=(141., 480., 0., 0.)),
                   replace(original, tool_offset=(0., 0., 81., 0., 0., 0., 0., 0., 0.))]
        for key, value in [('tool', 98), ('length', 81.), ('ball_radius', 1.9),
                           ('table_pose', (10., 0., 0.)), ('datum', (1.,)+(0.,)*9),
                           ('reference_epoch', 'home.2'), ('connection_epoch', 'link.2'),
                           ('frame', 'plane/G59'), ('plane', Plane((1., 0., 0.), I))]:
            changes.append(replace(original, measurement=replace(original.measurement, **{key: value})))
        for changed in changes:
            with self.subTest(changed=changed):
                collection = p.PointCollection('id', original)
                collection.observe(changed)
                collection.observe(original)
                self.assertFalse(collection.wire()['valid'])
                self.assertIsNone(collection.candidate())
                with self.assertRaises(ValueError):
                    collection.expect('id', collection.revision)

    def test_failed_remeasurement_cannot_reuse_old_point(self):
        collection = p.PointCollection('id', basis())
        for i, center in enumerate(((0., 0., 10.), (20., 0., 10.), (0., 20., 10.)), 1):
            collection.begin(i, False)
            collection.end(i, center, i)
        self.assertTrue(collection.candidate()['ok'])
        old = collection.revision
        collection.begin(2, True)
        self.assertIsNone(collection.candidate())
        collection.end(2, None, 4, 'No contact')
        self.assertIsNone(collection.candidate())
        self.assertEqual(collection.points[1]['state'], 'complete')
        with self.assertRaises(ValueError):
            collection.expect('id', old)

    def test_probe_requires_contact_and_return_must_be_free_and_upward(self):
        word = 'LCNC_PLANE_POINT run=27.000000 phase=3 code=0 contact=1 x=2 y=3 z=4 start_z=12 end_z=4 free=0'
        self.assertTrue(p.point_message(word)['ok'])
        for before, after in [('contact=1', 'contact=0'), ('code=0', 'code=2')]:
            self.assertFalse(p.point_message(word.replace(before, after))['ok'])
        returned = word.replace('phase=3', 'phase=4').replace('start_z=12 end_z=4 free=0', 'start_z=4 end_z=12 free=1')
        self.assertTrue(p.point_message(returned)['ok'])
        self.assertTrue(p.point_message(returned)['done'])
        self.assertFalse(p.point_message(returned.replace('free=1', 'free=0'))['ok'])
        self.assertFalse(p.point_message(returned.replace('end_z=12', 'end_z=3'))['ok'])
        for before, after in [('run=27.000000', 'run=27.5'), ('x=2', 'x=nan'), ('phase=3', 'phase=5'), ('free=0', 'free=2')]:
            with self.assertRaises(ValueError):
                p.point_message(word.replace(before, after))
        self.assertIsNone(p.point_message('Unrelated controller message'))
