"""Agent proposals and measured keys, without external media or a model."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from analyze import LocalReplyError
from boards import Session
from colorist import choose, review_colors
from materials import Patch, apply_keys, pinmap, proposals
from proofs import zones_for
from whole import mapped_windows, local_color


def actor(bounds):
    return dict(name='Рыба', box=bounds, strength=.7, confidence=70, accent='neutral',
                palette='natural')


def scene():
    actors = [actor([.03, .2, .40, .75]), actor([.56, .16, .93, .7])]
    return dict(focus='single', actors=actors, box=actors[0]['box'], reef=[0,.7,1,1],
                confidence=88, center=3., grade=dict(amount=.9, warmth=.1, detail=.32,
                                                     contrast=.7, water=.18, exposure=0))


def key(x, y, family='amber'):
    return Patch(family, (x, y), [x-.05, y-.05, x+.05, y+.05], [.68, .54, .25], .8)


def note(pin, owner=1, part='body', confidence=80):
    return dict(pin=pin, actor=owner, part=part, confidence=confidence)


class MaterialsTests(unittest.TestCase):
    def test_ambiguous_candidate_needs_strong_independent_confirmation(self):
        image = Image.new('RGB', (220,132), '#8b7767')
        for confidence, accepted in ((61, False), (87, True)):
            s = dict(scene(), _inspect=True, actors=[], box=[], focus='reef')
            answer = dict(actors=[dict(index=1, name='Рыба у дна', visible=True,
                                       box=[20,20,68,73], confidence=confidence)],
                          layers=[note(1)])
            choose(s, answer, [image]*4, [key(.35,.48)])
            self.assertEqual(bool(s['actors']),accepted)
            self.assertEqual(bool(s.get('layers')),accepted)
            self.assertNotIn('_inspect', s)

    def test_unverified_species_does_not_survive_in_label(self):
        shot = dict(scene(), title='Акула', subject='Акула')
        shot['actors'][0]['name']='Акула'
        image = Image.new('RGB', (200,116), '#7599aa')
        choose(shot, dict(actors=[dict(index=1,visible=True,name='Рыба',confidence=58)]),
               [image]*4)
        self.assertNotIn('Акула',json.dumps(shot,ensure_ascii=False))
        shot['grade']['amount']=0
        self.assertIsNone(zones_for(shot,{}))

    def test_retry_smaller_color_boards_reuses_global_ids(self):
        session=Session(dict(prompt=''))
        session.begin(3)
        names = [dict(id=i) for i in range(9,17)]
        rows = {i:[(str(i),[Image.new('RGB',(60,34))])] for i in range(9,17)}
        maps = {i:b[0] for i,b in rows.items()}
        seen = []
        def execute(info, sheets, validate):
            keys = [v['id'] for v in info['shots']]
            seen.append(keys)
            if len(keys)>4:
                raise LocalReplyError()
            return validate(dict(looks=[dict(id=k,choice='C')for k in keys+[100]]))
        with patch.object(session,'consult',side_effect=execute):
            result=review_colors(session,names,rows,maps,16)
        self.assertEqual(list(result), list(rows))
        self.assertEqual([len(s) for s in seen],[8,4,4])
        self.assertEqual(session.reviewed,8)
        self.assertEqual(session.warnings,[])

    def test_color_coverage_counts_only_returned_shot_ids(self):
        session = Session(dict(prompt=''))
        session.begin(3)
        data = [dict(id=1), dict(id=2)]
        rows = {i: [(str(i), [Image.new('RGB', (60, 34))])] for i in (1, 2)}
        with patch.object(session, 'consult', return_value={1: dict(choice='C')}):
            result = review_colors(session, data, rows, {i: r[0] for i,r in rows.items()}, 2)
        self.assertEqual(list(result), [1])
        self.assertEqual(session.reviewed, 1)

    def test_flat_water_and_stamp_have_no_proposals(self):
        for size in ((480, 270), (270, 480), (1, 12)):
            water = Image.new('RGB', size, '#1584c0')
            ImageDraw.Draw(water).rectangle([.8*size[0],.965*size[1],*size], fill='#ffffff')
            self.assertFalse(proposals(water, water, []))

    def test_small_cool_marking_and_amber_body_remain_separate(self):
        image = Image.new('RGB', (480,270), '#0f6294')
        pen = ImageDraw.Draw(image)
        pen.ellipse((96,48,382,221), fill='#bf8e48')
        for x in range(175, 341, 20):
            pen.ellipse((x,139,x+6,145), fill='#297bee')
        group = [actor([.2,.15,.8,.86])]
        pins = proposals(image, image, group)
        self.assertEqual(pins, proposals(image, image, group))
        self.assertLessEqual(len(pins), 7)
        self.assertTrue({'blue', 'amber'} <= {p.family for p in pins})
        blue = next(p for p in pins if p.family == 'blue')
        self.assertGreater(blue.rgb[2], blue.rgb[1]+.10)
        before = image.tobytes()
        self.assertNotEqual(pinmap(image, pins).tobytes(), before)
        self.assertEqual(image.tobytes(), before)

    def test_missing_red_caps_reconstructed_warmth(self):
        raw = Image.new('RGB', (200,116), '#007782')
        graded = Image.new('RGB', raw.size, '#127faf')
        ImageDraw.Draw(graded).rectangle((53,35,110,78), fill='#e68a34')
        weak = next(p for p in proposals(raw, graded, []) if p.family == 'amber')
        actual = next(p for p in proposals(graded, graded, []) if p.family == 'amber')
        self.assertLess(weak.support, actual.support)

    def test_false_actor_removed_and_remaining_owner_renumbered(self):
        shot = scene()
        image = Image.new('RGB', (200,116), '#b49243')
        reply = dict(actors=[dict(index=1,visible=False),dict(index=2, visible=True, confidence=86)],
                     layers=[note(1,1), note(2,2,'mark'), note(3,0,'coral')])
        choose(shot, reply, [image]*4, [key(.25,.4),key(.72,.43),key(.85,.81)])
        self.assertEqual([p['owner'] for p in shot['layers']], [1,0])
        self.assertEqual(len(shot['actors']),1)
        self.assertEqual(shot['layers'][0]['part'],'mark')
        self.assertEqual(zones_for(shot, {})['layers'],shot['layers'])
        self.assertIsNone(zones_for(shot, dict(zones=False)))

    def test_agent_cannot_supply_colors_or_bypass_ownership(self):
        shot = scene()
        pins = [key(.16,.3), key(.73,.34), key(.34,.84)]
        reply = dict(habitat='reef', layers=[
            None, note(0), note(4), note(True), note(2,True), note(2,1), note(1,2),
            note(1,1,'metal'), note(3,0,'metal'), note(3,0,'coral',59), note(1,1,'red'),
            note(3,-1,'body'), note(3,1,'mark'), note(1,1,'body',101),
            dict(note(1), rgb=[1,0,0], strength=9, box=[0,0,1,1]), note(1,1,'protect')])
        apply_keys(shot, reply, pins, {1:1,2:2})
        layer, = shot['layers']
        self.assertEqual(layer['rgb'],pins[0].rgb)
        self.assertAlmostEqual(layer['strength'],.64)
        self.assertTrue(all(0 <= v <= 1 for v in layer['box']))
        self.assertNotEqual(layer['box'],[0,0,1,1])
        json.dumps(shot,allow_nan=False)

    def test_wreck_has_no_actor_and_no_metal_on_open_water(self):
        shot = dict(scene(), actors=[], focus='water', box=[], reef=[])
        reply = dict(habitat='wreck', habitatBox=[6,17,91,74],
                     layers=[note(1,0,'metal'), note(2,0,'protect'),note(3,0,'coral')])
        pins = [key(.12,.45,'relief'),key(.95,.9,'blue'),key(.72,.48,'olive')]
        apply_keys(shot,reply,pins,{})
        self.assertEqual(shot['habitat'],'wreck')
        self.assertEqual([p['part'] for p in shot['layers']],['metal','coral'])
        self.assertEqual(zones_for(shot, {})['habitat'],'wreck')
        apply_keys(shot,dict(habitat='none',layers=reply['layers']),pins,{})
        self.assertEqual(shot['focus'],'water')
        self.assertFalse(shot['reef'])
        self.assertNotIn('layers',shot)

    def test_overlapping_habitat_and_deduplicated_actor_are_bounded(self):
        shot = scene()
        pins = [key(.16+.03*i,.27) for i in range(5)]
        reply = dict(habitat='wreck',habitatBox=[0,0,100,100],
                     layers=[note(1,0,'metal')]+[note(i+1) for i in range(5)])
        apply_keys(shot,reply,pins,{1:1,2:2})
        self.assertEqual(len(shot['layers']),3)
        self.assertTrue(all(p['owner']==1 for p in shot['layers']))


class FullColorTests(unittest.TestCase):
    def grade(self):
        return dict(scene()['grade'], _anchors=[2.,8.,16.,165.], _cuts=[5.1],
                    picks=[dict(index=i,focus='single',box=[14,30,58,68]) for i in range(1,5)])

    def test_windows_overlap_and_do_not_cross_cuts(self):
        base = self.grade()
        windows = mapped_windows(base, 170.)
        self.assertEqual(len(windows),4)
        self.assertEqual(base,scene()['grade'])
        self.assertTrue(all(w['start'] <= w['center'] < w['start']+w['span']
                            and .1 <= w['span'] <= 12.001 for w in windows))
        self.assertLessEqual(windows[0]['start']+windows[0]['span'],5.1)
        self.assertGreaterEqual(windows[1]['start'],5.1)
        self.assertGreater(windows[1]['start']+windows[1]['span'], windows[2]['start'])

    def test_unusable_hints_do_not_start_tracking(self):
        grade = dict(self.grade(), picks=[None, dict(index=True,focus='single',box=[0,0,40,40]),
                                        dict(index=2,focus='water')])
        with patch('whole.colorize') as color:
            self.assertFalse(local_color('source', 170., 'trim', grade, 'automatic'))
            color.assert_not_called()

    def test_unavailable_second_pass_keeps_the_continuous_curve(self):
        grade = dict(self.grade(), curve=[dict(at=5.0)])
        expected = deepcopy(grade['curve'])
        with patch('whole.colorize',side_effect=ValueError()):
            self.assertFalse(local_color('source',170.,'trim',grade,'automatic'))
        self.assertEqual(grade['curve'],expected)
        self.assertNotIn('_anchors', grade)
        with patch('whole.colorize',side_effect=SystemExit(143)), self.assertRaises(SystemExit):
            local_color('source',170.,'trim',self.grade(),'automatic')


if __name__ == '__main__':
    unittest.main()
