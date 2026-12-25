"""Контракт англоязычных запросов, русских ответов и измерений по времени."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from analyze import analyze, parse_grade
from survey import Probe


class AnalyzeTests(unittest.TestCase):
    def setUp(self):
        self.answer = dict(profile="deep", reason="Слабый красный канал.", amount=85,
                           warmth=20, water=14, exposure=3, contrast=67, detail=28)
        self.probes = [Probe(t, [1, 99, 30, 58, 85, 27, 110, 3, 1])
                       for t in (0, .267, .5, .767, 1, 1.267, 1.5)]
        self.picks = [(p, Image.new("RGB", (320, 180))) for p in self.probes[::2]]

    def test_bad_numeric_fields(self):
        self.assertIsNone(parse_grade(dict(self.answer, amount=True)))
        self.assertIsNone(parse_grade(dict(self.answer, water=float("nan"))))
        self.assertIsNone(parse_grade(dict(self.answer, contrast=102)))

    @patch("analyze.ask")
    @patch("analyze.survey")
    def test_one_file_gets_curve_and_russian_reason(self, survey, ask):
        survey.return_value = self.probes, self.picks
        ask.return_value = parse_grade(self.answer)
        result = analyze("file.mp4", 1.6)
        self.assertEqual([p["at"] for p in result["curve"]], [p.at for p in self.probes])
        self.assertEqual(result["reason"], self.answer["reason"])
        self.assertNotIn("_points", result)
        self.assertIn("Russian", ask.call_args.args[0])
        self.assertIn("Color correction only", ask.call_args.args[1])
        self.assertNotIn("file.mp4", ask.call_args.args[1])

    @patch("analyze.ask")
    @patch("analyze.survey")
    def test_custom_mode_preserves_brief_and_anchor_times(self, survey, ask):
        survey.return_value = self.probes, self.picks
        ask.return_value = parse_grade(self.answer)
        settings = dict(seconds=10, mode="video", clip=5, hold=2, prompt="Покажи черепаху")
        result = analyze("private.mov", 1.6, settings)
        self.assertNotIn("curve", result)
        self.assertEqual(result["_times"], [p.at for p,_ in self.picks])
        self.assertEqual(result["_points"], self.probes)
        self.assertIn("Editing request", ask.call_args.args[1])
        self.assertIn(settings["prompt"], ask.call_args.args[1])
        self.assertNotIn("private.mov", ask.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
