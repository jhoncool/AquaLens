"""Траектории в исходных координатах, без личных видео и ручных масок."""

import json
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import corals
from survey import Probe, cv2, grade_for_interval, picture_bounds

SEA = [5, 75, 21, 43, 84, 87, 121, 0, 0]
BASE = dict(amount=.9, warmth=.2, water=.12, contrast=.7, detail=.3, exposure=0.)
PATCH = (.8, .3, .6, .12, .17)


def timeline(n):
    return [Probe(i/4, SEA) for i in range(n)]


def center(point):
    return np.array(point.corals[0]["outline"]).reshape(-1, 2).mean(axis=0)


class TrackTests(unittest.TestCase):
    def test_cut_breaks_track_even_at_same_position(self):
        points = timeline(12)
        points[3].cut = points[8].cut = True
        corals.follow(points, [[PATCH]]*len(points))
        self.assertFalse(any(p.corals for p in points[:3]))
        self.assertEqual([p.corals[0]["id"] for p in points[3:]], [3]*5+[8]*4)

    def test_no_switch_to_neighbour_on_flash_or_brief_occlusion(self):
        points = timeline(9)
        neighbour = (.55, .67, .6, .16, .18)
        detections = [[neighbour, PATCH] for _ in points]
        detections[4] = [(1.1, *neighbour[1:])]
        corals.follow(points, detections)
        for p in points:
            self.assertEqual(len(p.corals), 1)
            np.testing.assert_allclose(center(p), PATCH[1:3], atol=1e-5)

    def test_no_bridge_across_missing_samples(self):
        points = timeline(6)
        for p in points[3:]:
            p.at += 1
        corals.follow(points, [[PATCH]]*6)
        self.assertFalse(any(p.corals for p in points))

    def test_long_video_preserves_movement_and_clear_neighbours(self):
        points = timeline(1820)
        rows = [[] for _ in points]
        for i in range(100, 108):
            rows[i] = [(.8, .3+(i-100)*.02, .6, .12, .17)]
        corals.follow(points, rows)
        grade = grade_for_interval(points, 0, 455, BASE)
        keys = {k["at"]: k for k in grade["curve"]}
        self.assertLess(len(keys), 900)
        for i in range(99, 109):
            self.assertEqual(keys[i/4].get("corals"), points[i].corals)
        still = grade_for_interval(points, 25.25, .1, BASE)
        self.assertEqual(still["corals"], points[101].corals)
        self.assertNotIn("curve", still)
        json.dumps(grade, allow_nan=False)

    def test_no_opencv_or_too_small(self):
        f = np.zeros((180, 320, 3), np.uint8)
        self.assertEqual(corals.candidates(f, None), [])
        self.assertEqual(corals.candidates(f[:, :32], cv2), [])


def scene(x, kind="branches", warm=True):
    frame = np.full((180, 320, 3), [2, 110, 171], dtype=np.uint8)
    y, u = np.indices((30, 36))
    if kind == "stripes":
        g = 55 + 61*((u//2) % 2)
    elif kind == "plain":
        g = np.full_like(y, 100)
    else:
        g = np.random.default_rng(12).integers(51, 127, y.shape)
    red = np.clip(14 + .34*(g-70), 0, 32) if warm else np.zeros_like(g)
    frame[65:95, x:x+36] = np.stack([red, g, g+13], axis=2)
    return frame


@unittest.skipIf(cv2 is None, "OpenCV не установлен")
class DetectionTests(unittest.TestCase):
    def test_flat_water_stripes_and_no_red_are_not_warm_groups(self):
        for image in (scene(100, "plain"), scene(100, "stripes"), scene(100, warm=False)):
            self.assertEqual(corals.candidates(image, cv2), [])

    def test_backtrack_motion_and_stop_at_cut(self):
        frames = [scene(30+5*i) for i in range(12)]
        points = timeline(len(frames))
        points[2].cut = points[10].cut = True
        # Keep the texture, lose the red signal at both ends of the shot.
        for i in (0, 1, 2, 3, 8, 9, 10, 11):
            frames[i][:, :, 0] = 0
        detections = [corals.candidates(f, cv2) for f in frames]
        self.assertEqual([i for i, d in enumerate(detections) if d], list(range(4, 8)))
        corals.follow(points, detections, lambda i: frames[i][:, :, 1].copy(), cv2)
        for i, p in enumerate(points):
            if 2 <= i < 10:
                np.testing.assert_allclose(center(p)*[320, 180], [48+5*i, 80], atol=2)
            else:
                self.assertIsNone(p.corals)

    def test_reflection_exposure_and_portrait_padding(self):
        raw = scene(116)[:, 100:202]
        for exposure in (.94, 1.06):
            for flip in (False, True):
                frame = np.zeros((180, 320, 3), np.uint8)
                frame[:, 109:211] = (raw[:, ::-1] if flip else raw)*exposure
                x, y, right, bottom = picture_bounds(frame)
                self.assertEqual((x, y, right, bottom), (109, 0, 211, 180))
                rows = corals.candidates(frame[y:bottom, x:right], cv2)
                self.assertEqual(len(rows), 1)
                self.assertAlmostEqual(rows[0][1], 2/3 if flip else 1/3, delta=.03)


if __name__ == "__main__":
    unittest.main()
