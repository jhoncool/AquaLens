"""Пять ролей, независимые области и ограничения правок без запуска модели."""
from contextlib import nullcontext
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from boards import NAMES, Session
from colorist import choose, colorize, refine
from discovery import Window, best_ids, validated_events
from finishing import edges, instructions, review_actions, tighten
from pipeline import direction, prepare, subjects
from proofs import export_grade, sample_times, zones_for
from survey import Probe, candidate_indices, conditions, grade_for_interval, local_activity, neighbors

SEA = [2, 96, 30, 55, 83, 25, 108, 1, 0]
BASE = dict(amount=.89, warmth=.22, contrast=.7, water=.12, detail=.3, exposure=0)
OPTS = dict(calm=True, prompt="", seconds=30, zones=True, grade=True, stamp="keep")
INPUT = dict(duration=9., path="/private/camera/film.mp4", audio=False)
FISH = [dict(name="Рыба слева", box=[5, 15, 42, 85]),
        dict(name="Рыба справа", box=[53, 15, 92, 85])]


def sample(v):
    return Image.new("RGB", (160, 90), (v, v, v))


def window():
    return Window(0, Probe(4., SEA), [(3., sample(40)), (4., sample(85)), (5., sample(60))])


def shot():
    return dict(source=0, focus="single", actors=subjects(dict(focus="single", actors=FISH), ""),
                grade=dict(BASE), start=1., span=6., frames=180, center=4., event="Проплыв",
                photo=False, box=[], reef=[], title="Рыбы")


def pair():
    image = Image.new("RGB", (320, 180), (220, 150, 35))
    image.paste((25, 65, 194), (160, 0, 320, 180))
    return image


class ScoutTests(unittest.TestCase):
    def test_event_requires_confident_sequence(self):
        for key, threshold in (("hunt", 85), ("feeding", 85), ("interaction", 85), ("appearance", 65)):
            with self.subTest(event=key):
                w = window()

                def event(confidence):
                    d = dict(events=[dict(id=1, event=key, confidence=confidence)])
                    return validated_events(d, {1: w})[1]["event"]

                self.assertEqual(event(threshold), key)
                self.assertEqual(event(threshold - 1), "observation")
                w.point.cut = True
                self.assertEqual(event(99), "observation")
                w.point.cut = False
                w.frames[0] = (4., sample(110))
                self.assertEqual(event(99), "observation")
                w.frames[0] = (2., w.frames[1][1])
                self.assertEqual(event(99), "observation")

    def test_ids_not_guessed(self):
        self.assertIsNone(validated_events(dict(events=[{}, None, dict(id=True), dict(id=5)]),
                                           {1: window()}))
        events = validated_events(dict(events=[dict(id=1, confidence=True, score=-8, subject="fish"),
                                               dict(id=1, confidence=100)]), {1: window()})
        self.assertEqual(events[1]["confidence"], 0)
        self.assertEqual(events[1]["subject"], "Подводная сцена")
        self.assertEqual(events[1]["score"], 50)

    def test_activity_without_camera_flash(self):
        delta = np.zeros((90, 160))
        delta[20:40, 30:60] = 70
        self.assertGreater(local_activity(delta), .9)
        self.assertEqual(local_activity(np.full_like(delta, 110)), 0)
        points = [Probe(i/4, SEA, sharpness=.1) for i in range(9)]
        points[2].activity = 1.
        self.assertEqual(candidate_indices(points, 1, actions=True), [2])
        points[3].cut = True
        self.assertEqual(neighbors(points, 2)[2], 2)
        self.assertEqual(neighbors(points, 4)[0], 3)

    def test_shortlist_reserves_places_across_recordings(self):
        samples = {1: (0,), 2: (0,), 3: (1,), 4: (2,)}
        events = {i: dict(score=v) for i, v in enumerate([98, 99, 40, 28], 1)}
        self.assertEqual(best_ids(samples, events, 3), [2, 3, 4])

    def test_scene_without_animals_and_lead_fallback(self):
        samples = {1: (0, 2., sample(10)), 2: (0, 6., sample(30))}
        events = {i: dict(event="habitat", subject=s, score=10*i, confidence=96)
                  for i, s in [(1, "Свет"), (2, "Водоросли")]}
        reply = dict(lead=15, cuts=[dict(id=1, focus="water", seconds=3, actors=FISH),
                                    dict(id=2, focus="reef", seconds=3, reef=[dict(box=[5, 50, 98, 99])])])
        plan = direction([INPUT], samples, events, [dict(_points=[])], OPTS, reply)
        self.assertEqual(plan["hero"], "Водоросли")
        self.assertEqual(plan["shots"][1]["reef"], [.05, .50, .98, .99])
        self.assertTrue(all(not s["actors"] for s in plan["shots"]))

    def test_clear_opening_is_preserved_with_an_empty_brief(self):
        samples = {3: (0, 3., sample(80)), 7: (1, 4., sample(55))}
        stats = [dict(_points=[]) for _ in range(2)]
        events = {3: dict(event="school", subject="Стая", score=91, confidence=90),
                  7: dict(event="observation", subject="Пещера", score=53, confidence=58)}
        reply = dict(lead=7, cuts=[dict(id=7, seconds=3, focus="water")])
        for brief, expected in (("", [0, 1]), ("Только пещера", [1])):
            plan = direction([INPUT, INPUT], samples, events, stats, dict(OPTS, prompt=brief), reply)
            self.assertEqual([s["source"] for s in plan["shots"]], expected)
            self.assertEqual(sum(bool(s.get("lead")) for s in plan["shots"]), 1)

    def test_group_and_duplicate_boxes(self):
        other = [dict(box=[12, 30, 28, 82]), dict(box=[43, 30, 51, 60]),
                 dict(box=[93, 20, 98, 40])]
        for kind, expected in (("single", 3), ("school", 1), ("water", 0)):
            actors = subjects(dict(focus=kind, actors=FISH+other), "Рыба")
            self.assertEqual(len(actors), expected)
            if kind == "single":
                self.assertEqual(actors[2]["box"], [.43, .3, .51, .6])


class GradingTests(unittest.TestCase):
    def test_restored_amber_does_not_warm_a_whole_shell_or_school(self):
        original = Image.new('RGB', (200, 100), (30, 132, 143))
        balanced = Image.new('RGB', original.size, (154, 153, 148))
        balanced.paste((190, 135, 61), (0, 0, 200, 40))
        # The balanced preview has 40% amber and 60% neutral patches even
        # inside a narrow region. There is no amber in the original.
        for palette in ('natural', 'amber', 'olive', 'red'):
            note = dict(palette=palette, confidence=92)
            for width, group in ((1., False), (.15, False), (.12, True)):
                actor = dict(name='Животное', box=[0., 0., width, 1.])
                result = refine(actor, note, original, balanced, group)
                self.assertEqual((result['palette'], result['accent']), ('natural', 'neutral'))
        # A small isolated animal and a warm mark present in the source
        # retain their supported accent.
        actor = dict(name='Рыба', box=[0., 0., .12, 1.])
        natural = dict(palette='natural', confidence=87)
        self.assertEqual(refine(actor, natural, original, balanced, False)['palette'], 'amber')
        actor = dict(name='Рыба', box=[0., 0., 1., 1.])
        amber = dict(palette='amber', confidence=87)
        self.assertEqual(refine(actor, amber, balanced, balanced, False)['accent'], 'warm')

    def test_water_and_torch_do_not_cross_cut(self):
        low = np.full((180, 320), 12.)
        low[60:90, 60:90] = 236
        torch = conditions(low, low, low, .12)
        green = conditions(low*0+37, low*0+101, low*0+59, .09)
        self.assertGreater(min(torch[1:3]), .9)
        self.assertEqual(torch[0], 0.)
        self.assertGreater(min(green[0], green[3]), .9)
        points = [Probe(i*.25, SEA, cut=i == 4, light=green if i < 4 else torch)
                  for i in range(8)]
        result = grade_for_interval(points, 0, 2, BASE)
        a, b = result["curve"][3:5]
        self.assertEqual((a["light"]["green"], b["light"]["green"]), (1., 0.))
        self.assertEqual((a["light"]["spot"], b["light"]["spot"]), (0., 1.))
        self.assertTrue(b["cut"])

    def test_separate_colors_for_two_subjects(self):
        s = shot()
        notes = [dict(index=1, visible=True, palette="amber", confidence=90),
                 dict(index=2, visible=True, palette="blue", confidence=97)]
        choose(s, dict(actors=notes, choice="B"), [pair()]*4)
        self.assertEqual([a["accent"] for a in s["actors"]], ["warm", "cool"])
        self.assertLess(s["grade"]["amount"], BASE["amount"])
        self.assertEqual(len(zones_for(s, OPTS)["actors"]), 2)
        self.assertIsNone(zones_for(s, dict(zones=False)))

    def test_unsupported_color_and_duplicate_or_missing_actor(self):
        s = shot()
        notes = [dict(index=1, visible=True, palette="violet", confidence=94),
                 dict(index=2, visible=True, palette="amber", confidence=90, box=[10, 20, 42, 82])]
        choose(s, dict(actors=notes), [sample(120)]*4)
        self.assertEqual(len(s["actors"]), 1)
        self.assertEqual(s["actors"][0]["accent"], "neutral")
        choose(s, dict(actors=[dict(index=1, visible=False)]), [sample(120)]*4)
        self.assertEqual((s["actors"], s["box"], s["focus"]), ([], [], "water"))

    def test_do_not_color_a_doubtful_object_in_a_reef(self):
        s = shot()
        s.update(confidence=61, reef=[0., .2, 1., .8])
        choose(s, dict(actors=[dict(index=2, visible=True, palette="blue", confidence=57)]), [pair()]*4)
        self.assertEqual(s["actors"], [])
        self.assertEqual(s["focus"], "reef")
        self.assertEqual(s["accent"], "neutral")

    def test_vivid_is_capped_for_spotlight_or_clipping(self):
        for light, vivid in ((dict(spot=.92), sample(140)), ({}, sample(255))):
            s = shot()
            s["grade"]["light"] = light
            choose(s, dict(choice="D"), [sample(140)]*3+[vivid])
            self.assertEqual(s["look"], "Сбалансированный")
            self.assertEqual(s["grade"]["amount"], BASE["amount"])

    def test_vivid_finish_follows_montage_look_without_stacking_reef_tints(self):
        s = shot()
        s.update(habitat="reef", reef=[0., .6, 1., 1.])
        opts = dict(reefLook="reefVivid", reefPower=.27, subjectPower=.65)
        grade = export_grade(s, opts)
        self.assertTrue(grade['vividFilm'])
        self.assertFalse(export_grade(s, dict(opts, reefLook="reefSoft"))['vividFilm'])
        self.assertNotIn("vividFilm", s["grade"])
        self.assertNotIn("vividFilm", export_grade(s, dict(opts, zones=False)))
        self.assertEqual((grade["reefLook"], grade["reefPower"]), ("reefVivid", .27))
        zones = zones_for(s, opts)
        self.assertEqual((zones["reefPower"], zones["subjectPower"]), (0., .65))
        self.assertEqual(zones["actors"], s["actors"])
        self.assertNotIn("reefLook", s["grade"])
        self.assertNotIn("reefLook", export_grade(s, dict(opts, zones=False)))
        self.assertNotIn("reefLook", export_grade(s, {}))
        self.assertEqual(zones_for(s, {})["reefPower"], .40)
        s["habitat"] = "wreck"
        self.assertNotIn("vividFilm", export_grade(s, opts))
        self.assertNotIn("reefLook", export_grade(s, opts))
        self.assertEqual(zones_for(s, opts)["reefPower"], .27)

    def test_turtle_look_is_per_cut_and_respects_switches(self):
        s = shot()
        s.update(title="Черепаха", actors=s["actors"][:1], box=[.1, .2, .7, .8])
        self.assertNotIn("turtleLook", zones_for(s, OPTS))
        for look in ("seabed", "shell"):
            s["turtleLook"] = look
            self.assertEqual(zones_for(s, OPTS)["turtleLook"], look)
            self.assertNotIn("turtleLook", export_grade(s, OPTS))
            self.assertIsNone(zones_for(s, dict(OPTS, zones=False)))
            self.assertNotIn("turtleLook", zones_for(s, dict(OPTS, grade=False)))
            self.assertNotIn("turtleLook", zones_for(s, dict(OPTS, subjectPower=0)))
            self.assertEqual(s["turtleLook"], look)
        for invalid in (dict(focus="school"), dict(box=[]), dict(turtleLook="other"),
                        dict(actors=s["actors"] * 2), dict(actors=[dict(s["actors"][0], strength=0)])):
            self.assertNotIn("turtleLook", zones_for(dict(s, **invalid), OPTS))

    def test_grade_switches_leave_plan_intact(self):
        s = shot()
        s["grade"]["curve"] = [dict(at=4., scale=.5)]
        off = export_grade(s, dict(grade=False, adaptive=False))
        self.assertEqual(off["amount"], 0.)
        self.assertNotIn("curve", off)
        self.assertIn("curve", s["grade"])
        self.assertEqual(s["grade"]["amount"], BASE["amount"])


class EditingTests(unittest.TestCase):
    def test_edges_preserve_action_and_elapsed_time(self):
        s = shot()
        variants, _ = edges(s, [])
        self.assertEqual(variants["both"], (18, 18))
        tighten(s, variants["both"])
        self.assertEqual(s["start"], 1.6)
        self.assertEqual(s["frames"], 144)
        self.assertEqual(s["span"], 4.8)
        self.assertEqual(sample_times(s, [0, 1])[0], 1.6)
        s.update(event="Взаимодействие", center=2.7)
        self.assertNotIn("head", edges(s, [])[0])
        self.assertNotIn("tail", edges(s, [], critic=True)[0])
        self.assertIn("tail", edges(s, [Probe(6.1, SEA, movement=.55)], critic=True)[0])
        s["photo"] = True
        self.assertEqual(list(edges(s, [])[0]), ["keep"])
        self.assertEqual(sample_times(s, [0, 1]), [1.6])

    def test_only_verified_duplicates_are_removable(self):
        shots = [shot() for _ in range(6)]
        shots[2]["lead"] = True
        shots[3]["event"] = "Кормление"
        images = [np.zeros((5, 6)) for _ in shots]
        images[4] += 60
        allowed, _ = review_actions(shots, [dict(_points=[])], images)
        self.assertEqual([i for i, a in allowed.items() if "remove" in a], [2])
        actions, _ = instructions(dict(fixes=[dict(id=1, action="remove"),
                                               dict(id=2, action="remove"),
                                               dict(id=2, action="keep"),
                                               dict(id=4, action="speed"),
                                               dict(id=True, action="keep")]), "fixes", allowed)
        self.assertEqual(actions, {2: dict(id=2, action="remove")})


class PipelineTests(unittest.TestCase):
    def test_retry_has_the_same_sheets_and_respects_cancellation(self):
        session = Session(OPTS)
        session.begin(3)
        with patch("boards.ask", side_effect=[ValueError(), {"ok": True}]) as ask:
            result = session.consult({}, iter([sample(41)]), dict)
            self.assertTrue(result["ok"])
            self.assertEqual(session.calls, 2)
            self.assertEqual(ask.call_args_list[0].args[2], ask.call_args_list[1].args[2])
        with patch("boards.ask", side_effect=SystemExit(143)) as ask, self.assertRaises(SystemExit):
            session.consult({}, [], dict)
        ask.assert_called_once()

    def test_skipped_color_group_keeps_base_and_continues(self):
        shots = [shot() for _ in range(9)]
        shots[-1]['confidence'] = 85
        plan = dict(shots=shots)
        session = Session(OPTS)
        frames = nullcontext(lambda *a: sample(85))
        with patch('colorist.render_proofs', return_value=frames), patch.object(
                session, 'consult', side_effect=[ValueError(), {9:dict(choice='A')}]):
            colorize([INPUT], session, plan, 'mock')
        self.assertEqual(session.reviewed, 1)
        self.assertEqual(len(session.warnings), 1)
        self.assertIn('1–8', session.warnings[0])
        self.assertTrue(all(s['grade']['amount'] == BASE['amount'] for s in shots[:8]))
        self.assertEqual(shots[-1]['grade']['amount'], 0.)
        self.assertTrue(all(not s['actors'] for s in shots[:8]))

    def test_all_roles_validate_each_other(self):
        w = window()

        def survey(*args, sequences):
            sequences.append(w.frames)
            return [w.point], [(w.point, w.frames[1][1])]

        answers = [
            dict(events=[dict(id=1, subject="Пара рыб", event="interaction", score=91, confidence=94)]),
            dict(lead=1, cuts=[dict(id=1, focus="single", actors=FISH, seconds=6)]),
            dict(looks=[dict(id=1, choice="C", actors=[
                dict(index=1, confidence=85, visible=True, palette="amber"),
                dict(index=2, confidence=88, visible=True, palette="blue")])]),
            dict(edits=[dict(id=1, action="tail")]),
            dict(note="Мягче", fixes=[dict(id=1, action="reduce")])
        ]
        def ask(skill, prompt, sheets, parse, **kwargs):
            self.assertTrue(skill.startswith("You "))
            self.assertNotIn(INPUT["path"], prompt)
            self.assertIn("authorBrief", json.loads(prompt))
            self.assertTrue(sheets)
            if len(answers) == 3:
                self.assertNotIn("Рыба слева", prompt)
            return parse(answers.pop(0))

        proofs = lambda *_: nullcontext(lambda *_: pair())
        draft = ([("Shot 1", [pair()]*7)], [np.zeros((5, 6))])
        inputs = [deepcopy(INPUT)]
        with patch("boards.ask", side_effect=ask), patch("discovery.survey", side_effect=survey), \
                patch("colorist.render_proofs", proofs), patch("finishing.render_proofs", proofs), \
                patch("finishing.draft", return_value=draft):
            plan = prepare(inputs, OPTS, "Trim")
        self.assertEqual(answers, [])
        self.assertEqual(plan["hero"], "Рыба слева")
        self.assertEqual([s["stage"] for s in plan["review"]["steps"]], NAMES)
        self.assertEqual(len(plan["review"]["changes"]), 1)
        self.assertEqual(plan["shots"][0]["frames"], 162)
        self.assertEqual([a["strength"] for a in plan["shots"][0]["actors"]], [.76, .76])
        self.assertNotIn(INPUT["path"], json.dumps(plan, allow_nan=False))
        self.assertEqual(inputs, [INPUT])


if __name__ == "__main__":
    unittest.main()
