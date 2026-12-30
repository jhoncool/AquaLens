"""Regression tests for the shared colour finishing path. No external editor or models."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import reel
import whole
from resolve_agent import critic, finish, layers, recording, review, studio, water
from resolve_agent.sam_worker import agreement, clean, detected_masks, merge_group, seed_prompt


class FolderTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        (self.work/'proof').mkdir()
        (self.work/'control').mkdir()


class ProfileTests(FolderTest):
    def test_profiles_and_weak_red(self):
        def solid(rgb):
            return np.full((3,90,180,3),rgb,dtype=np.uint8)
        green = water.profile(solid([5,132,111]))
        blue = water.profile(solid([5,95,178]))
        self.assertEqual((green['name'],blue['name']),('green','blue'))
        self.assertGreater(green['water'],blue['water'])
        self.assertEqual(water.profile(solid([20,120,105]),'wreck')['reef'],0)
        dark = solid([5,14,19])
        dark[:,20:48,20:60] = [215,229,232]
        self.assertEqual(water.profile(dark)['name'],'lamp')
        self.assertEqual(water.combine(green,blue)['name'],'green')
        self.assertEqual(water.combine(blue,dict(blue,redSupport=1.))['redSupport'],0)

    def test_water_reef_and_hero_do_not_bleed(self):
        rgb = np.array([[.04,.46,.67],[.18,.53,.24],[.92,.94,.96],[.4,.41,.42],
                        [.04,.44,.61],[.02,.03,.05]],np.float32)
        matte = np.array([0,0,0,0,1,0],np.float32)
        for index in (0,1,2):
            powers = [0.]*5
            powers[index] = .63
            result = water.apply(rgb,powers,.02,matte)
            changed = np.abs(result-rgb).max(axis=1)>.00001
            self.assertEqual(np.flatnonzero(changed).tolist(),[[0],[1],[4]][index])
        no_mask = water.apply(rgb,[.6,0,0,0,0],.02)
        for weight in (0,.25,.5,.75,1):
            result = water.apply(rgb,[.6,0,0,0,0],.02,matte*weight)
            np.testing.assert_allclose(result[4],no_mask[4]*(1-weight)+rgb[4]*weight,atol=1e-6)

    def test_temporal_veto_uses_the_moving_mask(self):
        base = np.full((5,60,100,3),.37,np.float32)
        base[2] += .25
        self.assertIsNone(critic.risk(critic.temporal(base,base+.01)))
        flash = base.copy()
        flash[1] += .095
        self.assertEqual(critic.risk(critic.temporal(base,flash)),'flicker')
        mask = np.zeros((5,60,100),np.uint8)
        for n in range(5):
            mask[n,15:30,15+n:38+n]=255
        result = base + .024*(mask[...,None]>0)
        self.assertIsNone(critic.risk(critic.temporal(base,result,mask)))
        # A disappearing flipper can be invisible in the average RGB score.
        mask[2,30:52,20:28] = 255
        spike = critic.temporal(base,base,mask)
        self.assertEqual(critic.risk(spike),'mask')
        self.assertGreater(spike['shapeSpike'],.075)
        with patch('survey.cv2',None):
            self.assertEqual(critic.temporal(base,base,mask),spike)
        mask[2] = 0
        self.assertEqual(critic.risk(critic.temporal(base,result,mask)),'mask')
        mask[2] = mask[1]
        result[2,15:30,17:38] += .12
        self.assertEqual(critic.risk(critic.temporal(base,result,mask)),'mask')

    def test_real_sizes_in_portrait_detail_and_proofs(self):
        job = dict(size=[360,640])
        critic.save(self.work,'job.json',job)
        frame = self.work/'proof/A-0-0.png'
        Image.new('RGB',(360,640)).save(frame)
        self.assertEqual(review.detail_crop(review.proof(self.work,'A',0,0),(0,0,960,540)).size,(180,320))
        Image.new('RGB',(1920,1080)).save(frame)
        with self.assertRaises(ValueError):
            review.proof(self.work,'A',0,0)

    def test_vfr_window_uses_real_timestamps_and_never_duplicates(self):
        ticks = np.cumsum([.0,.03,.06,.10,.2,.05,.03,.1,.4,.01,.04,.05,.2])
        indices,times = critic.window(len(ticks),4,ticks)
        self.assertIn(4,indices)
        self.assertEqual(sorted(set(indices)),indices)
        np.testing.assert_allclose(times,ticks[indices])
        self.assertEqual(critic.window(1,0),([0],[0.]))
        clock = dict(unit='1/1000',ticks=[0,20,80],last=40,tracks=[[0,.12],[0,.12]])
        recording.assert_clock(clock,dict(clock,unit='1/60000',ticks=[0,1200,4800]))
        for override in [dict(ticks=[0,20]),dict(ticks=[0,26,80]),dict(unit='1/60000',ticks=[0,1199,4800]),
                         dict(tracks=[[0,.21],[0,.12]]),dict(tracks=[[0,.12]]),
                         dict(tracks=[[0,.12],[.02,.12]])]:
            with self.assertRaises(ValueError):
                recording.assert_clock(clock,dict(clock,**override))


class MaskTests(FolderTest):
    def test_wrong_object_refused_and_prompt_is_bounded(self):
        a = np.zeros((100,180),np.uint8)
        a[10:40,15:45] = 255
        self.assertGreater(agreement(a,[.06,.08,.26,.42]),.5)
        self.assertEqual(agreement(a,[.41,.4,.7,.8]),0.)
        zones = dict(focus='single',box=[20,18,80,90],subjectPower=.8,
                     subject='дельфин; dofile("bad")')
        self.assertEqual(layers.hint(zones),dict(prompt='dolphin',box=[.2,.18,.8,.9]))
        self.assertIsNone(layers.hint(dict(zones,subjectPower=0)))
        self.assertIsNone(layers.hint(dict(zones,actors=[dict(strength=0)])))

    def test_refine_seed_keeps_the_fin_and_rejects_specks(self):
        try:
            import cv2
        except (ImportError,OSError):
            self.skipTest('OpenCV is installed separately for SAM')
        mask = np.zeros((120,160),np.uint8)
        mask[12:69,18:126] = 255
        mask[69:112,45:55] = 255
        mask[40,51] = mask[12,81] = 0
        mask[115,151] = 255
        fixed = clean(mask)
        self.assertEqual(fixed[40,51],255)
        self.assertEqual(fixed[12,81],0)
        self.assertEqual(fixed[115,151],0)
        seed = seed_prompt(fixed)
        self.assertEqual(seed['box'],[18,12,126,112])
        self.assertTrue(any(y>78 and label for x,y,label in seed['points']))
        self.assertTrue(all(bool(fixed[y,x])==bool(label) for x,y,label in seed['points']))

    def test_group_keeps_species_and_does_not_select_an_outsider(self):
        region = [.1,.1,.7,.7]
        zones = dict(focus='group',box=region,subjectPower=.85,subject='дельфины')
        self.assertEqual(layers.hint(zones),dict(prompt='dolphin',box=region,group=True))
        self.assertEqual(layers.hint(dict(zones,subject='рыбы'))['prompt'],'school of fish')
        first,second,other = np.zeros((3,100,100),np.uint8)
        first[22:40,20:38] = second[42:52,40:55] = other[74:93,72:98] = 255
        np.testing.assert_array_equal(detected_masks([first,second,first,other],region,True),[first,second])
        np.testing.assert_array_equal(detected_masks([first,second,other],region,False),[first])
        self.assertEqual(detected_masks([other],region,True),[])

    def test_disk_estimate_includes_full_size_foreground_before_inference(self):
        row = dict(frames=1800,samples=[2,900,1600],control=list(range(10)))
        job = dict(size=[3840,2160],clips=[row])
        with patch.object(layers.shutil,'disk_usage') as disk:
            disk.return_value.free = 10_000_000_000
            layers.reserve(self.work,job,0)
            with self.assertRaisesRegex(OSError,'Мало места'):
                layers.reserve(self.work,job,1800)

    def test_merge_group_after_tracking_checks_every_identity_and_time(self):
        try:
            import cv2
        except (ImportError,OSError):
            self.skipTest('OpenCV is installed separately for SAM')
        source = self.work/'pass-1'
        source.mkdir()
        (source/'job.json').write_text('{}')
        tracks = []
        for n in range(3):
            for i,x in enumerate([5+n,55-n]):
                mask = np.zeros((45,85),np.uint8)
                mask[8:18,x:x+10] = 255
                path = f'{n}-{i}.png'
                Image.fromarray(mask).save(source/path)
                tracks.append(dict(id=i,frame=n,seconds=n/30,mask=path))
        worker = Mock()
        worker.rows.return_value = tracks
        merged = merge_group(worker,source,self.work,{0,1},3)
        worker.review.assert_called_once_with(merged)
        self.assertEqual([json.loads(row)['pixels'] for row in (merged/'masks.jsonl').read_text().splitlines()],
                         [200]*3)
        for key,value in [('frame',2),('id',0),('seconds',.8)]:
            with patch.dict(tracks[1],{key:value}),self.assertRaises(ValueError):
                merge_group(worker,source,self.work/key,{0,1},3)
        worker.review.assert_called_once()

    def test_manual_path_not_from_model_or_symlink(self):
        folder = self.work/('a'*64)
        folder.mkdir()
        self.assertIsNone(layers.manual_source(self.work,'a'*64))
        (folder/'manual.mp4').symlink_to(self.work/'unknown')
        with self.assertRaises(ValueError):
            layers.manual_source(self.work,'a'*64)

    def test_rework_mask_retains_identity_and_rejects_regressions(self):
        row = dict(hint=dict(prompt='fish'),passes={'F':[.4,.2,.2,0,0]},limits=[1]*5,layers=True,
                   frames=30,samples=[10],control=[10,11,12],
                   subject=dict(tracker='edge',cost=.04,empty=0,events=1))
        job = dict(size=[96,54],clips=[row])
        def refine(*_,**kwargs):
            self.assertTrue(kwargs['refine'])
            row['refined'] = dict(tracker='sam21',cost=.013,empty=0,events=0)
        with patch.object(layers,'generate',side_effect=refine) as generate:
            self.assertIsNone(critic.correct(self.work,job,0,'F','G','mask'))
            self.assertEqual(row['useRefined'],['G'])
            self.assertEqual(row['passes']['G'],row['passes']['F'])
            self.assertIsNone(critic.correct(self.work,job,0,'G','H','reefGreen'))
            self.assertEqual(row['useRefined'],['G','H'])
            self.assertEqual(critic.correct(self.work,job,0,'G','H','mask'),'alreadyRefined')
            generate.assert_called_once()
        row.pop('refined')
        row['subject']['cost']=.001
        with patch.object(layers,'generate',side_effect=refine):
            self.assertEqual(critic.correct(self.work,job,0,'F','G','mask'),'worseMask')
        row['subject']['tracker']='manual'
        with patch.object(layers,'generate') as run:
            self.assertEqual(critic.correct(self.work,job,0,'F','G','mask'),'lockedMask')
            run.assert_not_called()

    def test_manual_settings_and_zones_lock_both_modes(self):
        for whole_mode in (True,False):
            for settings,grade in [({},dict(colorLocked=True)),({},dict(colonies=[1])),({},dict(detailMix=dict(fish=.43))),
                                   ({'zones':False},{}),({'adaptive':False},{}),({},dict(amount=0))]:
                row = dict(anchor=12,frames=24,start=0,firstFrame=0)
                job = dict(whole=whole_mode,clips=[row])
                if whole_mode:
                    critic.save(self.work,'source-clock.json',dict(unit='1/30',ticks=list(range(24))))
                with patch.object(layers,'generate') as sam:
                    studio.decorate(self.work,job,settings,{},[grade])
                    self.assertTrue(row['keepBase'])
                    self.assertNotIn('passes',row)
                    sam.assert_not_called()


class CriticTests(FolderTest):
    def test_untrusted_vote_never_supplies_instructions(self):
        valid = dict(winner=1,frame=1,issue='ok',note='Контур на месте.')
        self.assertEqual(critic.parse(valid,5,1)['issue'],'ok')
        for patching in [dict(winner=True),dict(winner=2),dict(frame=0),dict(frame=6),
                         dict(issue='run'),dict(note=None),dict(frame='1'),dict(note='')]:
            self.assertIsNone(critic.parse(dict(valid,**patching),5,1))

    def run_cycle(self,match,*,unsafe=False,spike=False,failed=None):
        clips = [dict(frames=30,anchor=15,samples=[2],control=[14,15,16],limits=[1.]*5,
                      layers=True,passes={'F':[.3,.2,.1,0.,0.]}) for _ in range(3)]
        clips[2]['keepBase']=True
        clips[0].update(hint=dict(prompt='fish'),subject=dict(tracker='edge',cost=.1,empty=0,events=1))
        job = dict(size=[96,54],clips=clips)
        result = dict(choices=['F','A','A'],shots=[dict(veto={},id=i+1) for i in range(3)])
        labels=[]
        for k,x in [('A',95),('F',100),('G',105),('H',110)]:
            if spike and k=='G':
                x = 100
            frame = Image.new('RGB',(96,54),(44,86,x))
            frame.paste((24,59,x-10),(0,0,48,54))
            frame.save(self.work/'proof'/f'{k}-0-0.png')
        def observe(folder,job,i,order,detail):
            labels.append((i,order))
            for k in order:
                (folder/'control'/f'{k}-{i+1:03}.mp4').touch()
            if len(order)==1:
                return dict(winner=1,issue='ok' if i else 'waterGreen')
            return match(order)
        def grade(folder,job,i,k):
            return dict(flicker=.07 if unsafe and k=='F' else .001,shapeSpike=.20 if spike and k=='F' else .001)
        def refine(*args,**kwargs):
            clips[0]['refined'] = dict(tracker='sam21',cost=.01,empty=0,events=0)
        def revision(key,count):
            self.assertEqual(count,1)
            if key==failed:
                raise RuntimeError('Interrupted extra proof')
        with patch.object(critic,'vote',side_effect=observe), patch.object(critic,'grade',side_effect=grade), \
                patch.object(layers,'generate',side_effect=refine), \
                patch.object(critic,'local_server',return_value=nullcontext()),patch.object(critic,'video'), \
                patch.object(critic,'report'),patch.object(critic,'correct',wraps=critic.correct) as adjust:
            critic.improve(self.work,job,result,lambda _:None,revision)
            self.assertLessEqual(adjust.call_count,2)
        self.assertEqual(sum(i==1 for i,_ in labels),1)
        self.assertFalse(any(i==2 for i,_ in labels))
        self.assertEqual(json.loads((self.work/'choices.json').read_text()),result)
        self.assertEqual(result['choices'][1:],['A','A'])
        return result['choices'][0],result['shots'][0],clips[0]

    def test_two_passes_only_on_the_bad_shot(self):
        def match(order):
            return dict(winner=order.index(max(order))+1,issue='waterGreen')
        choice,record,clip = self.run_cycle(match)
        self.assertEqual(choice,'H')
        self.assertEqual(record['stop'],'limit')
        self.assertEqual(len(record['history']),3)
        self.assertEqual(clip['passes']['H'],[.76,.2,.1,0.,0.])

    def test_repaired_mask_can_win_despite_near_identical_colour(self):
        def match(order):
            return dict(winner=order.index('G')+1,issue='ok')
        choice,record,clip = self.run_cycle(match,spike=True)
        self.assertEqual(choice,'G')
        self.assertEqual(record['stop'],'ok')
        self.assertEqual(clip['useRefined'],['G'])

    def test_tie_or_new_defect_roll_back(self):
        for decision in (dict(winner=0,issue='ok'),dict(winner=1,issue='reefRed')):
            choice,record,_ = self.run_cycle(lambda _:decision)
            self.assertEqual(choice,'F')
            self.assertEqual(record['stop'],'noGain')

    def test_unsafe_flicker_cannot_win(self):
        choice,record,_ = self.run_cycle(lambda _:dict(winner=0,issue='ok'),unsafe=True)
        self.assertEqual(choice,'A')
        self.assertEqual(record['stop'],'unsafe')

    def test_interrupted_revision_keeps_last_verified_choice_or_safe_base(self):
        def match(order):
            return dict(winner=order.index('G')+1,issue='waterGreen')
        for key,expected in [('G','F'),('H','G')]:
            choice,record,clip = self.run_cycle(match,failed=key)
            self.assertEqual(choice,expected)
            self.assertEqual(record['stop'],'revisionFailed')
            self.assertNotIn(key,clip['passes'])
        choice,record,clip = self.run_cycle(match,failed='G',spike=True)
        self.assertEqual(choice,'A')
        self.assertEqual(record['stop'],'unsafe')
        self.assertNotIn('G',clip.get('useRefined',[]))


class StrictExportTests(FolderTest):
    def test_no_silent_export_on_failed_connection_for_both_modes(self):
        for launch in (True,False):
            for mode in ('whole','edit'):
                directory = self.work/f'{mode}-{launch}'
                directory.mkdir()
                out = directory/'output.mp4'
                with patch.object(finish,'workspace',return_value=nullcontext()), \
                        patch.object(finish,'connect',side_effect=RuntimeError('No ready background console')) as attach, \
                        patch.object(finish,'render') as render,patch.object(whole,'prepare',return_value=({},[],True)), \
                        patch.object(studio,'close_resolve') as close, \
                        patch.dict(os.environ,AQUALENS_AGENT='qwen'),self.assertRaises(RuntimeError):
                    if mode=='whole':
                        whole.correct('camera.mp4',1.,out,'Trim','h264',
                                      settings=dict(launchResolve=launch,studio={}))
                    else:
                        shot = reel.Shot(reel.Moment(0,.5,10,'main',False,{}),0,1,30)
                        finish.automatic([dict(path='camera.mp4')],dict(sound=False,grade=True),[shot],
                                         out,'Trim',launch=launch,studio={})
                self.assertEqual(attach.call_args.args[1],launch)
                render.assert_not_called()
                close.assert_not_called()
                self.assertFalse(out.exists())
                self.assertFalse((directory/'result.json').exists())
                self.assertEqual(json.loads((directory/'paused.json').read_text())['stage'],'connect')

    def test_quit_only_specific_validated_pid(self):
        with patch.object(finish,'call') as call, patch.object(studio.sp,'run') as quit_process:
            for item in (dict(pid=0),dict(pid=True),{},dict(pid='123')):
                call.return_value = [item]
                self.assertFalse(studio.close_resolve(self.work,'Trim'))
            quit_process.assert_not_called()
            call.return_value = [dict(pid=575)]
            quit_process.return_value.returncode=0
            self.assertTrue(studio.close_resolve(self.work,'Trim'))
            quit_process.assert_called_once_with(['Trim','--close-resolve','575'],timeout=40)
            call.side_effect = RuntimeError('different timeline')
            self.assertFalse(studio.close_resolve(self.work,'Trim'))
            self.assertEqual(quit_process.call_count,1)


if __name__ == '__main__':
    unittest.main()
