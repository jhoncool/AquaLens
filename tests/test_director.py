"""Регрессии автомонтажа на искусственных кадрах, без загрузки весов."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from director import assemble, box, contact_sheets, export_plan, request_plan
from reel import FPS


class DirectorTests(unittest.TestCase):
    def setUp(self):
        self.inputs = [dict(duration=18, audio=True), dict(duration=10, audio=False)]
        image = Image.new("RGB", (320, 180), "teal")
        self.samples = {1: (0, .1, image), 2: (0, 1, image),
                        3: (0, 15, image), 4: (1, 9.99, image)}
        self.reply = dict(
            sound=True, ending="slow", grades={"1": [60, 5, 4, 42, 23, 0]},
            cuts=[dict(id=1, seconds=4, focus="school", box=[10, 20, 98, 80]),
                  dict(id=4, seconds=5, focus="reef", reef=[0, 40, 80, 95]),
                  dict(id=3, seconds=7, focus="single", box=[45, 5, 70, 50])])

    def plan(self, limit=30):
        return assemble(self.inputs, self.samples, limit, self.reply)

    def test_order_end_and_budget(self):
        self.assertEqual([r["source"] for r in self.plan()["shots"]], [0, 1, 0])
        for limit in (5, 8, 15, 30, 180):
            with self.subTest(limit=limit):
                shots = self.plan(limit)["shots"]
                self.assertLessEqual(sum(r["frames"] for r in shots), limit * FPS)
                self.assertEqual(shots[-1]["center"], 15)
                for r in shots:
                    self.assertGreaterEqual(r["start"], 0)
                    self.assertLessEqual(r["start"] + r["span"], self.inputs[r["source"]]["duration"])

    def test_invalid_and_overlapping_shots(self):
        self.reply["cuts"][1:1] = [None, dict(id=True, seconds=3), dict(id=1, seconds=4),
                                    dict(id=2, seconds=2), dict(id=99, seconds=3)]
        self.assertEqual([r["center"] for r in self.plan()["shots"]], [.1, 9.99, 15])
        self.reply["cuts"] = [dict(id=1, seconds=float("nan"))]
        with self.assertRaises(ValueError):
            self.plan()

    def test_masks_and_language(self):
        self.assertEqual(box([100, 0, 900, 1000]), [.1, 0, .9, 1])
        for bad in ([100, 10, 25, 90], [1, 2, 2, 3], [3, False, 90, 90], None):
            self.assertEqual(box(bad), [])
        self.reply["cuts"][0]["title"] = "Стаfish"
        self.reply["summary"] = "Риф и fish"
        p = self.plan()
        self.assertEqual(p["shots"][0]["title"], "Стая")
        self.assertEqual(p["shots"][0]["box"], [.10, .2, .98, .8])
        self.assertEqual(p["shots"][1]["box"], [])
        self.assertNotIn("fish", p["summary"])

    def test_photo_has_own_duration_without_audio(self):
        self.reply["cuts"] = [dict(id=4, kind="photo", seconds=7)]
        plan = self.plan()
        self.assertFalse(plan["sound"])
        self.assertEqual(plan["shots"][0]["frames"], 5 * FPS)
        self.assertLessEqual(plan["shots"][0]["span"], .15)

    def test_color_guard(self):
        stats = [dict(color=[1, 97, 21, 60, 86, 30])] * 2
        p = assemble(self.inputs, self.samples, 30, self.reply, stats)
        self.assertEqual(p["shots"][0]["grade"]["amount"], .91)
        self.assertEqual(p["shots"][1]["grade"]["amount"], 0)
        self.assertEqual(self.plan()["shots"][0]["grade"]["amount"], .6)

    @patch("director.ask")
    @patch("director.collect")
    def test_one_request_for_all_sources(self, collect, ask):
        collect.return_value = self.samples, []
        ask.return_value = self.reply
        request_plan(self.inputs, dict(seconds=30, prompt=""))
        ask.assert_called_once()
        self.assertIn("обзор", ask.call_args.args[1])
        self.assertEqual(len(list(ask.call_args.args[2])), 1)
        pages = list(contact_sheets({n: self.samples[1] for n in range(25)}))
        self.assertEqual([p.height for p in pages], [8 * 206, 206])

    @patch("director.ask", side_effect=AssertionError("Повторный вызов модели"))
    @patch("director.render")
    def test_saved_plan_and_stamp(self, render, ask):
        plan = json.loads(json.dumps(self.plan()))
        options = dict(grade=False, zones=True, subjectPower=.45, reefPower=.8,
                       stamp="blur", codec="hevc", ending="slow", sound=True)
        export_plan(self.inputs, options, plan, "out", "trim")
        _, shots, _, _, config = render.call_args.args
        self.assertEqual(config["stamp"], "blur")
        self.assertEqual(config["codec"], "hevc")
        self.assertEqual(shots[0].moment.grade["zones"]["subjectPower"], .45)
        self.assertEqual(shots[0].moment.grade["amount"], 0)
        self.assertEqual(plan["shots"][0]["grade"]["amount"], .6)
        plan["shots"][0]["span"] = 80
        with self.assertRaises(ValueError):
            export_plan(self.inputs, options, plan, "out", "trim")


if __name__ == "__main__":
    unittest.main()
