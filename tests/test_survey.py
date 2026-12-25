"""Проверки отбора и коррекции по времени без модели и внешних файлов."""

import json
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import survey
from survey import Probe, camera_shift, candidate_indices, grade_for_interval, measure, steady_window

SEA = [2, 96, 30, 55, 83, 25, 108, 1, 0]
LAND = [98, 0, 34, 65, 97, 0, 98, 0, 5]
DARK = [5, 95, 3, 18, 42, 15, 107, 45, 0]
BASE = dict(amount=.85, warmth=.22, contrast=.7, water=.12, detail=.3, exposure=0)


def probes(colors):
    return [Probe(i/4, list(color)) for i, color in enumerate(colors)]


class SurveyTests(unittest.TestCase):
    def test_segment_in_mixed_file(self):
        points = probes([SEA]*10 + [LAND]*10)
        early = grade_for_interval(points, 0, 2.5, BASE)
        late = grade_for_interval(points, 2.5, 2.5, BASE)
        self.assertGreater(early["amount"], .85)
        self.assertLess(late["amount"], .2)
        self.assertEqual(late["curve"][0]["at"], 2.5)
        self.assertLess(early["curve"][-1]["at"], 2.5)
        self.assertNotIn("curve", BASE)

    def test_darkness_and_explicit_zero(self):
        points = probes([DARK]*8)
        grade = grade_for_interval(points, 0, 2, BASE)
        self.assertLess(grade["contrast"], .31)
        self.assertLess(grade["detail"], .2)
        self.assertGreater(grade["exposure"], .1)
        off = dict(BASE, amount=0)
        self.assertEqual(grade_for_interval(points, 0, 2, off), off)

    def test_no_color_bleed_at_a_cut(self):
        points = probes([SEA]*6 + [LAND]*6)
        points[6].cut = True
        grade = grade_for_interval(points, 0, 3, BASE)
        keys = grade["curve"]
        self.assertEqual(keys[0]["scale"], keys[5]["scale"])
        self.assertEqual(keys[6]["scale"], keys[-1]["scale"])
        self.assertTrue(keys[6]["cut"])
        self.assertGreater(keys[5]["scale"], keys[6]["scale"]*3)
        json.dumps(grade, allow_nan=False)

    def test_subframe_and_missing_measurements(self):
        points = probes([SEA, LAND])
        self.assertNotIn("curve", grade_for_interval(points, .08, .1, BASE))
        self.assertEqual(grade_for_interval([], 0, .1, BASE), BASE)
        self.assertNotIn("curve", grade_for_interval(points, .25, .15, BASE))

    def test_long_curve_retains_boundaries(self):
        points = probes([SEA]*1101 + [LAND]*1150)
        points[1101].cut = True
        keys = grade_for_interval(points, 0, 600, BASE)["curve"]
        self.assertLess(len(keys), 905)
        self.assertEqual(keys[0]["at"], 0)
        self.assertEqual(keys[-1]["at"], points[-1].at)
        self.assertTrue(any(k["cut"] and k["at"] == 1101/4 for k in keys))
        self.assertTrue(any(k["at"] == 1100/4 for k in keys))

    def test_stamp_and_black_padding_do_not_drive_color(self):
        frame = np.zeros((180, 320, 3), dtype=np.uint8)
        frame[:, 100:220] = [0, 125, 128]
        frame[171:, 160:220] = 255
        point, a = measure(frame, None)
        self.assertEqual(point.color[:2], [0, 100])
        self.assertEqual(a.shape, (90, 160))
        black, _ = measure(np.zeros_like(frame), a)
        self.assertTrue(all(math.isfinite(x) for x in black.color))
        self.assertEqual(black.color[3], 0)

    def test_candidate_sampling_has_no_duplicate_timestamps(self):
        points = probes([SEA]*20)
        for point in points[:4]:
            point.movement = .8
        picks = candidate_indices(points, 2)
        self.assertGreaterEqual(picks[0], 4)
        self.assertGreaterEqual(picks[1], 10)
        self.assertEqual(candidate_indices(points[:2], 5), [0, 1])
        self.assertEqual(candidate_indices([], 6), [])

    @patch.object(survey, "cv2", None)
    def test_fallback_camera_motion(self):
        first = np.random.default_rng(28).integers(0, 255, (90, 160), dtype=np.uint8)
        self.assertAlmostEqual(camera_shift(first, np.roll(first, 8, axis=1)), .05)
        self.assertEqual(camera_shift(first, np.zeros_like(first)), 0.)

    def test_calm_shift_preserves_subject_boundary_and_fps(self):
        points = probes([SEA]*48)
        for p in points:
            p.movement = .65 if p.at <= 3.25 else .02
        start, frames = steady_window(points, 1., 150, 4., 0., 10.)
        self.assertGreaterEqual(start, 3.24)
        self.assertLessEqual(start, 4)
        self.assertEqual(frames, 150)
        self.assertAlmostEqual(start*30, round(start*30))
        self.assertLessEqual(start+frames/30, 10.)

    def test_trim_rapid_tail_without_retiming(self):
        points = probes([SEA]*32)
        for p in points:
            p.movement = .9 if p.at >= 6 else 0.
        start, frames = steady_window(points, 0., 240, 3., 0., 8.)
        self.assertLessEqual(start+frames/30, 6.01)
        self.assertGreaterEqual(frames, 5*30)
        self.assertLessEqual(start, 3)
        self.assertGreaterEqual(start+frames/30, 3)
        self.assertEqual(steady_window([], 0, 240, 3., 0., 8.), (0, 240))


if __name__ == "__main__":
    unittest.main()
