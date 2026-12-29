"""Generated motion and colour signals, no user media or model."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import corals
import details
from proofs import export_grade
from survey import Probe, cv2, grade_for_interval


def probes(n):
    return [Probe(i/4, [5, 70, 23, 57, 80, 22, 122, 0, 0]) for i in range(n)]


BASE = dict(amount=.94, warmth=.23, water=.12, contrast=.78, detail=.32, exposure=0.)


class DetailPlan(unittest.TestCase):
    def test_cut_overrides_do_not_leak(self):
        shot = dict(grade=dict(BASE, colonies=[dict(id='abc')]), detailMix=dict(fish=.52))
        opts = dict(detailMix=dict(fish=.8))
        self.assertEqual(export_grade(shot, opts)['detailMix'], dict(fish=.52))
        self.assertEqual(export_grade(dict(grade=BASE), opts)['detailMix'], dict(fish=.8))
        for disable in (dict(zones=False), dict(grade=False)):
            grade = export_grade(shot, dict(opts, **disable))
            self.assertNotIn('detailMix', grade)
            self.assertNotIn('colonies', grade)
        self.assertNotIn('detailMix', shot['grade'])
        self.assertIn('colonies', shot['grade'])

    def test_key_bounds_and_still(self):
        points = probes(1850)
        points[181].accents = [dict(id=8)]
        keys = grade_for_interval(points, 0., 550., BASE)['curve']
        window = [k for k in keys if 45 <= k['at'] <= 45.5]
        self.assertEqual([k.get('accents') for k in window], [None, [dict(id=8)], None])
        self.assertEqual(grade_for_interval(points, 45.25, .1, BASE)['accents'], [dict(id=8)])

    def test_no_cv(self):
        self.assertEqual(details.regions(np.zeros((40, 50, 3)), None), [])

    def test_fixed_lighting_keeps_motion_only_when_needed(self):
        keys = [dict(at=0., accents=[dict(id=1, x=.1)]),
                dict(at=.25, accents=[dict(id=1, x=.4)])]
        shot = dict(grade=dict(BASE, curve=keys))
        options = dict(adaptive=False, detailMix=dict(fish=.6))
        fixed = export_grade(shot, options)
        self.assertTrue(fixed['fixedLighting'])
        self.assertEqual(fixed['curve'], keys)
        self.assertNotIn('fixedLighting', shot['grade'])
        self.assertNotIn('curve', export_grade(shot, dict(options, zones=False)))
        self.assertNotIn('curve', export_grade(shot, dict(adaptive=False)))
        shot['grade']['colonies'] = [dict(id='coral')]
        self.assertEqual(export_grade(shot, dict(adaptive=False))['curve'], keys)
        self.assertNotIn('fixedLighting', export_grade(shot, dict(options, adaptive=True)))


@unittest.skipIf(cv2 is None, 'Нужен OpenCV')
class MovingObjects(unittest.TestCase):
    def test_warm_fish_on_blue(self):
        frames, hits = [], []
        for x in (55, 58, 62, 65, 69, 73):
            frame = np.full((180, 320, 3), (1, 134, 188), np.uint8)
            self.assertFalse(details.regions(frame, cv2))
            cv2.ellipse(frame, (x, 63), (9, 5), 17, 0, 360, (32, 124, 77), -1)
            frame[171:179, 236:247] = [49, 113, 58]
            frames.append(frame[:, :, 1].copy())
            hits.append(details.regions(frame, cv2))
        points = probes(len(hits))
        points[3].cut = True
        details.follow(points, hits, frames.__getitem__, cv2)
        for p in points:
            self.assertEqual(len(p.accents), 1)
            self.assertEqual(p.accents[0]['kind'], 'fish')
        self.assertEqual(points[0].accents[0]['id'], points[2].accents[0]['id'])
        self.assertNotEqual(points[2].accents[0]['id'], points[3].accents[0]['id'])
        flashes = probes(3)
        details.follow(flashes, [[], hits[0], []], frames.__getitem__, cv2)
        self.assertFalse(any(p.accents for p in flashes))

    def test_pattern_requires_group(self):
        image = np.full((180, 320, 3), (1, 112, 108), np.uint8)
        cv2.circle(image, (130, 82), 2, (0, 132, 173), -1)
        self.assertFalse(any(p.kind == 'pattern' for p in details.regions(image, cv2)))
        for x in range(132, 183, 9):
            for y in range(80, 115, 8):
                cv2.circle(image, (x, y), 2, (0, 112, 150), -1)
        self.assertTrue(any(p.kind == 'pattern' for p in details.regions(image, cv2)))

    def test_canopy_has_one_outline_and_an_independent_neighbour(self):
        frame = np.full((180, 320, 3), (1, 117, 192), np.uint8)
        y, x = np.mgrid[:180, :320]
        left = ((x-100)/67)**2+((y-101)/54)**2 < 1
        right = ((x-248)/42)**2+((y-94)/39)**2 < 1
        # A thin strip of similarly coloured rock must not join the two crowns.
        bridge = (x >= 145) & (x <= 216) & (abs(y - 90) < 4)
        branches = ((x//3+y//3) % 2 == 0) & (left | right | bridge)
        frame[left | right | bridge] = (2, 91, 105)
        frame[branches] = (34, 215, 224)
        shapes = [corals.colony_shape(frame, [x, .55, .12, .22], cv2)
                  for x in (.21, .31, .43, .78)]
        self.assertTrue(all(shape is not None for shape in shapes))
        for box, data in shapes[:3]:
            self.assertEqual(data, shapes[0][1])
            self.assertAlmostEqual(box[0], 100/320, delta=.03)
            self.assertGreater(box[2], .35)
            self.assertLessEqual(len(data['points']), 64)
        self.assertAlmostEqual(shapes[-1][0][0], 248/320, delta=.03)
        self.assertIsNone(corals.colony_shape(frame, [.1, .1, .06, .06], cv2))

    def test_moving_flank_is_an_exclusion_not_another_colony(self):
        rng = np.random.default_rng(49)
        texture = rng.integers(90, 245, (180, 320), dtype=np.uint8)
        background = np.stack([texture//8, texture, texture], axis=2)
        moving = background.copy()
        cv2.ellipse(moving, (149, 96), (12, 6), 11, 0, 360, (14, 115, 82), -1)
        adjacent = [(background, np.eye(2, 3))]*2
        bounds = [.5, .5, .7, .6]
        self.assertFalse(corals._occlusions(background, adjacent, bounds, cv2))
        boxes = corals._occlusions(moving, adjacent, bounds, cv2)
        self.assertEqual(len(boxes), 4)
        x, y, right, bottom = np.array(boxes)/255
        self.assertTrue(x < 149/320 < right and y < 96/180 < bottom)

    def test_user_contour_moves_both_ways_and_stops_at_cut(self):
        a = np.random.default_rng(12).integers(48, 191, (180, 320), dtype=np.uint8)
        frames = [np.roll(a, i*3, axis=1) for i in range(13)]
        frames[10:] = [np.zeros_like(a)]*3
        images = np.repeat(np.stack(frames)[:, :, :, None], 3, axis=3)
        with patch('subprocess.check_output', return_value=images.tobytes()):
            shape = [.365, .36, .635, .36, .635, .64, .365, .64]
            selection = corals.trace_selection('ffmpeg', 'test', 0, 2, 1., [.5, .5, .27, .28],
                                               cv2, shape)
        path = selection['path']
        self.assertEqual(len(selection['contour']['points']), 8)
        self.assertEqual(len(path), 10)
        self.assertEqual(path[6]['at'], 1.)
        self.assertAlmostEqual(path[0]['x'], .5-18/320, delta=.006)
        self.assertAlmostEqual(path[-1]['x'], .5+9/320, delta=.006)
        self.assertLess(path[-1]['at'], 1.6)
