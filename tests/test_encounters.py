"""Регрессии автоматического отбора и непрерывности без личных видео и модели."""
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from analyze import LocalReplyError
from boards import Session
from colorist import alternatives, refine
from director import join_approaches
from discovery import Window, detail_candidates, review_details, validated_events
from encounters import priorities, rapid_window
from finishing import review_actions, soften_grade
from pipeline import direction, story
from survey import Probe, blue_excess, grade_for_interval

BLUE = [1, 92, 26, 48, 70, 95, 152, 0, 0]
WARM = [90, 0, 33, 58, 98, 3, 107, 0, 0]
BASE = dict(amount=.94, warmth=.22, water=.12, contrast=.74, detail=.3, exposure=0)
OPT = dict(prompt='', seconds=45, calm=True)
BOX = [20, 15, 70, 88]


def scene(src, index, at=5., score=82):
    return (src, at, Image.new('RGB', (64, 36), (index*23, 127, 205))), dict(
        subject='Животное', event='observation', score=score, confidence=85,
        focus='single', box=BOX)


def row(k, length=5):
    return dict(id=k, title='Встреча', seconds=length, kind='video', focus='single', actors=[])


def setup():
    inputs = [dict(duration=30., audio=True) for _ in range(4)]
    stats = [dict(duration=30., dB=-24, _points=[Probe(i/4, BLUE) for i in range(120)])
             for _ in inputs]
    samples, events = {}, {}
    for k, src in enumerate([0, 1, 2, 3, 3, 3], 1):
        samples[k], events[k] = scene(src, k, 5.+max(0, k-4)*10)
    events[4]['score'] = 96
    events[1]['event'] = 'detail'
    return inputs, stats, samples, events


class CoverageTests(unittest.TestCase):
    def test_scout_coordinates_and_repeats_are_validated(self):
        w = Window(0, Probe(1, BLUE), [(0, None)])
        result = validated_events(dict(events=[
            dict(id=1, focus='single', box=[-1, 35, 71, 1100], repeatOf=True),
            dict(id=2, focus='water', box=BOX, repeatOf=4),
            dict(id=3, focus='school', box=BOX, repeatOf=1),
        ]), {1:w, 2:w, 3:w})
        self.assertNotIn('repeatOf', result[1])
        self.assertNotIn('repeatOf', result[2])
        self.assertEqual(result[2]['box'], [])
        self.assertEqual(result[3]['box'], BOX)
        self.assertEqual(result[3]['repeatOf'], 1)

    def test_uncertain_detail_review_never_invents_a_behavior(self):
        inputs, stats, samples, events = setup()
        for src in inputs:
            src['path'] = 'unused.mp4'
        p = stats[0]['_points'][20]
        p.sharpness, p.activity = .54, .91
        p.color = [1, 90, 15, 51, 84, 95, 127, 0, 0]
        frames = [(t, Image.new('RGB', (80,45), (t*25,80,80))) for t in (4,5,6)]
        windows = {1:Window(0, p, frames), 2:Window(1, stats[1]['_points'][20], frames)}
        found = {2: events[2]}
        self.assertEqual(list(detail_candidates(windows, found, stats)), [1])
        session = Session(OPT)
        session.begin(1)
        def review(data, sheets, validate):
            self.assertTrue(data['detailReview'])
            page, = sheets
            self.assertEqual(page.width, 964)
            left = page.crop((0, 23, 480, 293))
            right = page.crop((482, 23, 962, 293))
            self.assertEqual(len(left.getcolors()), 1)
            self.assertNotEqual(left.tobytes(), right.tobytes())
            self.assertEqual(len(frames[0][1].getcolors()), 1)
            return validate(dict(events=[dict(id=1, focus='single', event='hunt',
                                              subject='Рыба', score=86, confidence=90, box=BOX)]))
        with patch('discovery.render_proofs', return_value=nullcontext(lambda *_: frames[0][1])):
            with patch.object(session, 'consult', side_effect=review):
                review_details(inputs, session, stats, windows, found, 'mock')
            self.assertEqual(found[1]['event'], 'detail')
            self.assertEqual(found[1]['box'], BOX)
            self.assertFalse(detail_candidates(windows, found, stats))
            found.pop(1)
            with patch.object(session, 'consult', return_value={}):
                review_details(inputs, session, stats, windows, found, 'mock')
            self.assertEqual(found[1]['confidence'], 0)
            self.assertEqual(found[1]['focus'], 'reef')
            self.assertFalse(found[1]['box'])
            self.assertEqual(set(priorities({k:samples[k] for k in found}, found, stats, OPT)), {1,2})
            quiet = found[1]['_detail']
            found[1] = dict(subject='Силуэт', focus='single', box=BOX, event='observation',
                            confidence=60, score=58)
            with patch.object(session, 'consult', return_value={}):
                review_details(inputs, session, stats, windows, found, 'mock')
            self.assertGreater(found[1]['_detail'], quiet)
            self.assertFalse(found[1]['box'])
            found.pop(1)
            p.cut = True
            self.assertFalse(detail_candidates(windows, found, stats))

    def test_short_pan_does_not_disqualify_a_steady_subject(self):
        pts = [Probe(i*.25, BLUE) for i in range(11)]
        pts[-1].movement = .8
        self.assertFalse(rapid_window(pts, 1.25))
        pts[5].cut = True
        self.assertTrue(rapid_window(pts, 1.25))
        pts[5].cut = False
        for p in pts[:5]:
            p.movement = .35
        self.assertTrue(rapid_window(pts, 1.25))

    def test_repeated_lead_cannot_erase_two_quiet_encounters(self):
        inputs, stats, samples, events = setup()
        proposal = dict(lead=4, cuts=[row(3), row(4, 10), row(5, 10), row(6, 10)])
        for length in (16, 32, 45, 180):
            with self.subTest(seconds=length):
                plan = direction(inputs, samples, events, stats, dict(OPT, seconds=length), proposal)
                shots = plan['shots']
                self.assertEqual({s['source'] for s in shots}, set(range(4)))
                self.assertEqual(sum(bool(s.get('lead')) for s in shots), 1)
                self.assertTrue(all(s['actors'] and not s['photo'] for s in shots))
                self.assertLessEqual(sum(s['frames'] for s in shots), min(length, 45)*30)
                self.assertLessEqual(sum(s['frames'] for s in shots if s['source']==3), 14*30)
                for s in shots:
                    self.assertAlmostEqual(s['frames'], s['span']*30)
        self.assertEqual([r['seconds'] for r in proposal['cuts']], [5,10,10,10])

    def test_no_filler_when_the_author_asks_for_one_subject(self):
        inputs, stats, samples, events = setup()
        plan = direction(inputs, samples, events, stats, dict(OPT, prompt='Только последняя запись'),
                         dict(lead=4, cuts=[row(4)]))
        self.assertEqual([s['source'] for s in plan['shots']], [3])
        self.assertEqual(priorities(samples, events, stats, dict(OPT, seconds=5)), [])
        events[1]['confidence'] = 40
        events[2]['score'] = 20
        self.assertEqual(priorities(samples, events, stats, OPT), [4, 3])
        events[3]['score'] = 15
        self.assertEqual(priorities(samples, events, stats, OPT), [])

    def test_other_individual_earlier_in_file_is_not_the_same_encounter(self):
        inputs, stats, samples, events = setup()
        samples[7], events[7] = scene(1, 7, 24., score=95)
        plan = direction(inputs, samples, events, stats, OPT,
                         dict(lead=4, cuts=[row(2), row(4)]))
        self.assertIn(24., [s['center'] for s in plan['shots'] if s['source']==1])

    def test_repeat_and_matching_frame_are_not_mandatory(self):
        _, stats, samples, events = setup()
        samples[1] = (0, 5., samples[4][2].copy())
        events[2]['repeatOf'] = 4
        self.assertEqual(priorities(samples, events, stats, OPT), [4, 3])

    def test_last_view_of_a_recording_is_protected_from_false_duplicates(self):
        inputs, stats, samples, events = setup()
        shots = direction(inputs, samples, events, stats, OPT,
                          dict(lead=4, cuts=[row(4)]))['shots']
        allowed, _ = review_actions(shots, stats, [np.zeros((5, 6)) for _ in shots])
        self.assertFalse(any('remove' in actions for actions in allowed.values()))

    def test_local_director_failure_after_scout_and_real_cancellation(self):
        inputs, stats, samples, events = setup()
        session = Session(OPT)
        with patch('boards.ask', side_effect=LocalReplyError()):
            plan = story(inputs, session, samples, events, stats)
            self.assertEqual(len(plan['shots']), 4)
            self.assertEqual(len(session.warnings), 1)
            personal = Session(dict(OPT, prompt='Мой сюжет'))
            with self.assertRaises(LocalReplyError):
                story(inputs, personal, samples, events, stats)
        for issue in (SystemExit, TimeoutError, RuntimeError):
            with patch('boards.ask', side_effect=issue), self.assertRaises(issue):
                story(inputs, Session(OPT), samples, events, stats)


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        self.parts = [dict(start=1., span=5., frames=150, center=3.5, focus='single',
                           box=[.2,.3,.5,.6], photo=False, source=0),
                      dict(start=6.8, span=6., frames=180, center=9.8, focus='single',
                           box=[.1,.1,.8,.9], photo=False, source=0)]
        self.points = [Probe(i/4, BLUE) for i in range(60)]

    def merge(self, budget=120, lead=None):
        return join_approaches(self.parts, [dict(_points=self.points)], budget, lead)

    def test_short_gap_is_restored_before_color_or_tracking(self):
        shot, = self.merge()
        self.assertAlmostEqual(shot['start'], 1.)
        self.assertEqual(shot['frames'], 354)
        self.assertEqual(shot['center'], 9.8)
        shot, = self.merge(0, (0, 3.5))
        self.assertEqual(shot['frames'], 330)
        self.assertAlmostEqual(shot['start'], 1.4)
        self.assertEqual(shot['center'], 3.5)
        self.assertEqual(len(self.parts), 2)

    def test_preserve_real_edits_and_large_motion(self):
        for name, changed in [('photo', True), ('source', 1), ('focus', 'school'),
                              ('start', 9.), ('frames', 400), ('start', 4.)]:
            with self.subTest(name=name):
                before = deepcopy(self.parts)
                self.parts[1][name] = changed
                self.assertEqual(len(self.merge()), 2)
                self.parts = before
        self.points[25].cut = True
        self.assertEqual(len(self.merge()), 2)
        self.points[25].cut = False
        self.points[25].movement = .9
        self.assertEqual(len(self.merge()), 2)

    def test_excess_blue_requires_color_loss_and_does_not_cross_a_cut(self):
        self.assertGreater(blue_excess(BLUE), .45)
        self.assertEqual(blue_excess(WARM), 0.)
        self.assertEqual(blue_excess([2, 94, 0, 4, 10, 1, 180, 99, 0]), 0.)
        points = [Probe(i*.25, BLUE if i < 5 else WARM, cut=i==5) for i in range(10)]
        grade = grade_for_interval(points, 0, 2.5, BASE)
        self.assertGreater(grade['curve'][4]['light']['blue'], .45)
        self.assertEqual(grade['curve'][5]['light']['blue'], 0.)
        self.assertEqual(grade_for_interval(points, 0, 2., dict(BASE, amount=0)), dict(BASE, amount=0))

    def test_torch_does_not_flicker_with_a_brief_occlusion_or_bleed_across_a_cut(self):
        points = [Probe(i*.25, BLUE, light=(0., 0., .35 if i < 12 and i != 6 else 0., 0.),
                        cut=i == 12) for i in range(24)]
        values = [key['light']['spot'] for key in grade_for_interval(points, 0, 6, BASE)['curve']]
        self.assertGreater(min(values[:12]), .30)
        self.assertEqual(max(values[12:]), 0.)
        for p in points:
            p.light = (0., 0., 1. if p.at == 1.5 else 0., 0.)
        flashes = grade_for_interval(points, 0, 6, BASE)['curve']
        self.assertLess(max(key['light']['spot'] for key in flashes), .08)

    def test_gentle_does_not_reintroduce_the_cast_on_an_approach(self):
        grade = grade_for_interval([Probe(i/4, BLUE) for i in range(24)], 0, 6, BASE)
        original, gentle, balanced, vivid = alternatives(grade)
        self.assertEqual(original['amount'], 0)
        self.assertGreater(gentle['amount'], .95*balanced['amount'])
        self.assertLess(gentle['amount'], balanced['amount'])
        self.assertLess(gentle['contrast'], balanced['contrast'])
        self.assertLess(gentle['detail'], balanced['detail'])
        self.assertEqual(gentle['curve'], balanced['curve'])
        night = dict(grade, light=dict(blue=.3, dim=1, spot=.85))
        self.assertLess(alternatives(night)[1]['amount'], gentle['amount'])

    def test_critic_can_soften_without_undoing_color_recovery(self):
        grade = dict(BASE, light=dict(blue=.17))
        soften_grade(grade)
        self.assertGreater(grade['amount'], .90)
        self.assertLess(grade['contrast'], BASE['contrast'])
        self.assertLess(grade['detail'], BASE['detail'])
        original = dict(BASE)
        soften_grade(original)
        self.assertAlmostEqual(original['amount'], BASE['amount']*.84)

    def test_softer_contrast_does_not_restore_cyan_on_close_reef(self):
        for blue in (.0,.037,.1):
            grade = dict(BASE,light=dict(blue=blue,dim=0.,spot=.02))
            soften_grade(grade)
            self.assertGreater(grade['amount'],.90)
            self.assertLess(grade['contrast'],BASE['contrast'])
        dim = dict(BASE,light=dict(blue=.03,dim=.75))
        soften_grade(dim)
        self.assertAlmostEqual(dim['amount'],BASE['amount']*.84)

    def test_blue_water_is_not_evidence_of_blue_pigment(self):
        water = Image.new('RGB', (160,90), (10,80,210))
        actor = dict(box=[.15,.2,.85,.7], name='Силуэт')
        note = dict(palette='blue', confidence=90)
        self.assertEqual(refine(actor, note, water, water, False)['palette'], 'natural')
        neutral = Image.new('RGB', (160,90), (115,112,108))
        neutral.paste(water.crop((24,18,136,63)), (24,18))
        self.assertEqual(refine(actor, note, neutral, neutral, False)['palette'], 'blue')


if __name__ == '__main__':
    unittest.main()
