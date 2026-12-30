"""Parity of grade, scene selection and local/Resolve review. No network or GUI."""
from contextlib import nullcontext
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from colorist import choose
import finishing
import proofs
import whole
import whole_scenes as scenes
from resolve_agent import full

BASE = dict(amount=.95, warmth=.21, water=.12, contrast=.64, detail=.32, exposure=.01)
TUNING = dict(amount=1., warmth=0., contrast=0., fauna=.85, reef=.4, mix=dict(fish=.8))
ACTOR = dict(name='Черепаха', box=[.1,.2,.7,.8], palette='natural', accent='neutral',
             confidence=45, strength=.825)
SHOT = dict(start=1., span=3., center=2., title='Черепаха', focus='single',
            actors=[ACTOR], box=ACTOR['box'], reef=[0.,.4,.6,1.], habitat='reef',
            grade=BASE, accent='neutral', turtleLook='seabed')


class WholeScenes(unittest.TestCase):
    def test_source_clock_overlap_and_hard_cuts(self):
        spans = scenes.windows([6.633333, 13.3, 19.3], 44.)
        self.assertEqual(len(spans), 6)
        self.assertLess(spans[4][0], spans[3][1])
        for a,b,t in spans:
            self.assertLessEqual(b-a,12)
            self.assertTrue(a < t < b)
            self.assertFalse(any(a < cut < b for cut in (6.633333,13.3,19.3)))
        self.assertEqual(len(scenes.windows([],7200)),60)
        self.assertEqual(len(full.samples(list(range(1,80)), 80)),60)

    def test_look_and_zones_are_identical_to_montage(self):
        for look in ('reefVivid','reefSoft','automatic','gentle','vivid'):
            for turtle in ('shell','seabed',None):
                with self.subTest(look=look,turtle=turtle):
                    shot = dict(SHOT, turtleLook=turtle, detailMix=dict(fish=.63))
                    settings = dict(tuning=TUNING,measured=BASE,scenes=[shot],inspected=True,
                                    analysis=True,review=True,launchResolve=True)
                    before = deepcopy(settings)
                    opts = scenes.options(look, settings)
                    with patch('whole_scenes.transitions', return_value=[1.,4.]), \
                            patch('whole_scenes.inspect') as analyze:
                        grade, _, enabled = whole.prepare('source', 7, 'trim', look, settings)
                    self.assertTrue(enabled)
                    analyze.assert_not_called()
                    w, = grade['tracks']
                    self.assertEqual(w['grade'],proofs.export_grade(shot,opts))
                    self.assertEqual(w['zones'],proofs.zones_for(shot,opts))
                    self.assertTrue(w['hardStart'] and w['hardEnd'])
                    self.assertEqual(w['zones'].get('turtleLook'),turtle)
                    self.assertNotIn('stamp',grade)
                    self.assertEqual(before,settings)

    def test_masks_and_tuning_do_not_leak(self):
        config = dict(tuning=dict(TUNING,amount=.5,fauna=.7,reef=.2))
        opts = scenes.options('reefVivid',config)
        w = scenes.render_window(SHOT,BASE,opts,config,[1.5,3.5],6)
        self.assertEqual((w['start'],w['span']), (1.5,2.))
        self.assertEqual(w['zones']['reefPower'],0)
        self.assertEqual(w['zones']['subjectPower'],.35)
        wreck = scenes.render_window(dict(SHOT,habitat='wreck'), BASE,opts,config,[],6)
        self.assertNotIn('reefLook',wreck['grade'])
        self.assertEqual(wreck['zones']['reefPower'],.1)
        opts['subjectPower'] = 0
        self.assertNotIn('turtleLook',scenes.render_window(SHOT,BASE,opts,config,[],6)['zones'])
        opts['zones'] = False
        off = scenes.render_window(SHOT,BASE,opts,config,[],6)
        self.assertIsNone(off['zones'])
        self.assertNotIn('reefLook',off['grade'])
        self.assertNotIn('detailMix',off['grade'])

    def test_no_effect_and_no_resolve_when_strength_zero(self):
        settings = dict(tuning=dict(TUNING,amount=0),measured=BASE,scenes=[SHOT],
                        analysis=True,review=True,launchResolve=True)
        with patch('whole_scenes.inspect') as analyze, patch('whole_scenes.transitions') as find:
            grade, cuts, enabled = whole.prepare('source',5.,'trim','reefVivid',settings)
        self.assertFalse(enabled)
        self.assertNotIn('tracks',grade)
        self.assertEqual(cuts,[])
        analyze.assert_not_called()
        find.assert_not_called()

    def test_confirmed_turtle_requires_box_noun_confidence_and_view(self):
        image = Image.new('RGB',(160,90),(70,80,100))
        actor = dict(index=1, visible=True, confidence=93, name='Черепаха',
                     palette='natural', box=[15,25,76,92])
        def decide(actors, **overrides):
            shot = dict(SHOT, actors=[], box=[], title='Кадр', subject='Кадр', focus='water',
                        _inspect=True, _whole=True)
            del shot['turtleLook']
            note = dict(actors=actors, noun='Черепаха', turtleView='shell', choice='C')
            note.update(overrides)
            choose(shot,note,[image]*4)
            return shot
        self.assertEqual(decide([actor])['turtleLook'],'shell')
        self.assertEqual(decide([actor],turtleView='seabed')['turtleLook'],'seabed')
        for shot in (decide([actor],noun='Рыба'), decide([dict(actor,confidence=76)]),
                     decide([actor],turtleView='bad'), decide([actor],school=True),
                     decide([dict(actor,visible=False)]), decide([dict(actor,box=[])]),
                     decide([actor,dict(actor,index=2,box=[79,15,97,64])])):
            self.assertNotIn('turtleLook',shot)
        self.assertEqual(len(decide([actor,dict(actor,index=2,box=[79,15,97,64])])['actors']),2)

    def test_manual_input_blocks_auto_selection_on_its_interval(self):
        with patch('whole_scenes.colorize') as colorize, \
                patch('whole_scenes.critique_colors') as critique, \
                patch('whole_scenes.local_server',return_value=nullcontext(False)):
            shots = scenes.inspect('source',12.,'trim',BASE,[4.,8.],skip=[SHOT])
        colorize.assert_called_once()
        critique.assert_called_once()
        self.assertEqual(critique.call_args.args[2], shots)
        self.assertEqual([s['start'] for s in shots],[4.,8.])

    def test_critic_can_only_change_automatic_color_and_preserves_protection(self):
        shots = [dict(deepcopy(SHOT),source=0,photo=False,start=float(i),span=1.,center=i+.5)
                 for i in range(3)]
        shots[1]['layers'] = [dict(part='mark',strength=.8), dict(part='protect',strength=.85)]
        before = deepcopy(shots)
        def judge(payload, sheets, validate, first, last, total):
            self.assertTrue(payload['wholeVideo'])
            self.assertEqual((first,last,total), (1,3,3))
            for row in payload['shots']:
                self.assertEqual(row['allowed'], ['keep','soften','reduce'])
            return validate(dict(fixes=[dict(id=1,action='soften'),dict(id=2,action='reduce'),
                                        dict(id=3,action='remove')]))
        session = Mock(options=scenes.options('reefVivid',{}))
        session.review.side_effect = judge
        frame = Mock(return_value=Image.new('RGB',(64,36)))
        with patch('finishing.render_proofs', return_value=nullcontext(frame)) as render:
            finishing.critique_colors([dict(path='source', duration=3.)], session, shots, 'trim')
        self.assertEqual(frame.call_count, 21)
        self.assertEqual(render.call_args.args[1][0]['zones']['turtleLook'], 'seabed')
        self.assertTrue(render.call_args.args[1][0]['grades'][0]['vividFilm'])
        self.assertLess(shots[0]['grade']['amount'], BASE['amount'])
        self.assertLess(shots[1]['actors'][0]['strength'], ACTOR['strength'])
        self.assertLess(shots[1]['layers'][0]['strength'], .8)
        self.assertEqual(shots[1]['layers'][1], before[1]['layers'][1])
        self.assertEqual(shots[2], before[2])
        for old, new in zip(before, shots, strict=True):
            for key in ('start','span','center','turtleLook'):
                self.assertEqual(old[key], new[key])

    def test_critic_failure_keeps_confirmed_colorist_tracks(self):
        def mark(inputs,session,plan,trim):
            plan['shots'][0].update(deepcopy(SHOT))
        with patch('whole_scenes.colorize', side_effect=mark), \
                patch('whole_scenes.critique_colors',side_effect=TimeoutError), \
                patch('whole_scenes.local_server',return_value=nullcontext(False)):
            shot, = scenes.inspect('source',5.,'trim',BASE,[])
        self.assertTrue(shot['analyzed'])
        self.assertEqual(shot['turtleLook'], 'seabed')
        self.assertEqual(shot['actors'], SHOT['actors'])

    def test_no_unapproved_remote_or_model_retry_after_cancellation(self):
        with patch('whole_scenes.local_server',return_value=nullcontext(False)), \
                patch('whole_scenes.colorize',side_effect=SystemExit(143)), self.assertRaises(SystemExit):
            scenes.inspect('source',5.,'trim',BASE,[])

    def test_resolve_ownership_launch_and_no_render_of_proxy_timeline(self):
        for launch in (True,False):
            with TemporaryDirectory() as tmp:
                folder = Path(tmp)
                info = {}
                job = dict(clips=[dict(mix=[0,.06,1.1])])
                calls = []
                def dispatch(path, commands, seconds):
                    calls.extend(commands)
                with patch('resolve_agent.finish.workspace', return_value=nullcontext()), \
                        patch('resolve_agent.finish.connect',return_value=dict(
                            name='test',version='21',mode='warm')) as connect, \
                        patch('resolve_agent.finish.call',side_effect=dispatch), \
                        patch('resolve_agent.review.choose',return_value=dict(choices=['C'])), \
                        patch('resolve_agent.review.verify_choice') as verify:
                    verdict = full.compare(folder,job,info,launch)
                self.assertEqual(info['proofEngine'],'Resolve')
                self.assertEqual(verdict['choices'],['C'])
                connect.assert_called_once_with(folder,launch)
                verify.assert_called_once()
                self.assertEqual([c['args']['version'] for c in calls if c['tool']=='assemble'],
                                 list('ABCED'))
                self.assertNotIn('render',[c['tool'] for c in calls])

    def test_local_fallback_protects_manual_turtle_and_reports_actual_engine(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            row = dict(start=0.,end=1.,mix=None,cdl=[1.,1.,1.,0.,1.],keepBase=True)
            settings = dict(launchResolve=False,manualMovie='turtle.mp4')
            render = Mock(return_value=folder/'output.mp4')
            with patch.dict(os.environ, AQUALENS_AGENT='gpt-6.3-astra'), \
                    patch('resolve_agent.full.prepare', return_value=dict(clips=[row])), \
                    patch('resolve_agent.finish.workspace',side_effect=RuntimeError('No ready background console')), \
                    patch('resolve_agent.offline.proofs') as local, \
                    patch('resolve_agent.review.choose',return_value=dict(choices=['A'])), \
                    patch('resolve_agent.full.verify',return_value=dict(samples=3)), \
                    patch('resolve_agent.finish.save_report'):
                full.finish_recording('source',1.,'trim',BASE,[],settings,folder,render)
                self.assertEqual(os.environ['AQUALENS_AGENT'],'gpt-6.3-astra')
            local.assert_called_once()
            self.assertEqual(render.call_args.args[0]['recipes'],[])
            info = json.loads((folder/'result.json').read_text())
            self.assertEqual((info['engine'],info['proofEngine']), ('AquaLens','AquaLens'))
            self.assertIn('фонового',info['explanation'])

    def test_mismatched_resolve_proofs_retry_the_original_grade_and_reverify(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            row = dict(start=0.,end=1.,mix=None,cdl=[1.1,1.,1.,0.,1.])
            settings = dict(launchResolve=True,manualMovie='colour.mp4')
            render = Mock(return_value=folder/'output.mp4')
            def compare(path, job, info, launch):
                self.assertTrue(launch)
                info['proofEngine'] = 'Resolve'
                return dict(choices=['E'])
            with patch('resolve_agent.full.prepare', return_value=dict(clips=[row])), \
                    patch('resolve_agent.full.compare',side_effect=compare), \
                    patch('resolve_agent.full.verify',side_effect=[ValueError('mismatch'),dict(samples=3)]), \
                    patch('resolve_agent.finish.save_report'):
                full.finish_recording('source',1.,'trim',BASE,[],settings,folder,render)
            self.assertEqual(render.call_count,2)
            self.assertEqual(render.call_args_list[0].args[0]['recipes'][0]['choice'],'E')
            self.assertEqual(render.call_args_list[1].args[0],BASE)
            info = json.loads((folder/'result.json').read_text())
            self.assertEqual((info['engine'],info['proofEngine']),('AquaLens','Resolve'))
            self.assertTrue(info['reverted'])
            self.assertEqual(info['choices'],['A'])
            self.assertEqual(info['verification'],{'samples':3})


if __name__ == '__main__':
    unittest.main()
