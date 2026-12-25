"""Проверки отбора сцен без запуска языковой модели и без видеофайлов."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from reel import Moment, candidates, plan


class ReelTests(unittest.TestCase):
    def setUp(self):
        self.inputs = [{"duration": 16.86, "path": "sample.mp4"}] * 4
        self.options = dict(seconds=30, mode="video", hold=2, clip=5, grade=True, prompt="Риф")

    def test_budget_and_ending(self):
        for seconds in [5, 12, 15, 30, 45, 60, 180]:
            for mode in ["photos", "mixed", "video"]:
                with self.subTest(seconds=seconds, mode=mode):
                    config = dict(self.options, seconds=seconds, mode=mode)
                    moments = [
                        Moment(j, t, 90-i, ["open", "main", "end"][i],
                               mode == "photos" or (mode == "mixed" and i == 1), {})
                        for j in range(4) for i, t in enumerate([1.2, 7.3, 14])
                    ]
                    shots = plan(self.inputs, moments, config)
                    self.assertLessEqual(sum(c.frames for c in shots), seconds*30)
                    self.assertEqual(shots[-1].moment.role, "end")
                    for i, c in enumerate(shots):
                        self.assertGreaterEqual(c.start, 0)
                        self.assertLessEqual(c.start + c.span, 16.86001)
                        for d in shots[i+1:]:
                            if d.moment.source == c.moment.source:
                                overlap = min(c.start+c.span, d.start+d.span)-max(c.start, d.start)
                                self.assertLessEqual(overlap, .00001)

    def test_complete_with_adjacent_frames(self):
        moments = [Moment(0, 2, 90, "open", False, {}), Moment(0, 13, 85, "end", False, {})]
        shots = plan(self.inputs, moments, dict(self.options, seconds=12))
        self.assertEqual(sum(c.frames for c in shots), 12*30)

    @patch("reel.analyze")
    def test_custom_montage_uses_real_anchor_and_separate_masks(self, analyze):
        analyze.return_value = dict(amount=.8, _times=[1.2, 5.4], picks=[
            dict(index=1, score=80, focus="single", accent="warm", box=[10, 10, 90, 80]),
            dict(index=2, score=78, focus="reef", reef=[1, 40, 95, 98])])
        one, two = candidates(self.inputs[:1], self.options)
        self.assertEqual(one.center, 1.2)
        self.assertEqual(two.center, 5.4)
        self.assertEqual(one.grade["zones"]["accent"], "warm")
        self.assertEqual(one.grade["zones"]["box"], [.1, .1, .9, .8])
        self.assertEqual(two.grade["zones"]["box"], [])
        self.assertEqual(two.grade["zones"]["reef"], [.01, .4, .95, .98])

    @patch("reel.analyze")
    def test_options_override_model(self, analyze):
        for mode in ["video", "photos"]:
            analyze.return_value = dict(amount=.8, picks=[
                dict(index=1, score=80, kind="photo" if mode=="video" else "video"),
                dict(index=1, score=80), dict(index=100, score=90)])
            settings = dict(self.options, mode=mode, grade=False)
            moments = candidates(self.inputs[:1], settings)
            self.assertEqual(len(moments), 1)
            self.assertEqual(moments[0].photo, mode == "photos")
            self.assertEqual(moments[0].grade["amount"], 0)
            self.assertEqual(analyze.call_args.args[-1]["prompt"], "Риф")


if __name__ == "__main__":
    unittest.main()
