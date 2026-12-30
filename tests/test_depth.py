"""No GPU, weights or editor required. Geometry and selection apply to both output modes."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from resolve_agent import critic, depth, depth_worker as worker, draft, layers, media, report, review, studio, water


class DepthMathTests(unittest.TestCase):
    def test_report_shows_only_the_delta_between_matching_proofs_without_altering_them(self):
        a = Image.new('RGB',(4,1),(125,70,93))
        b = a.copy()
        b.putpixel((1,0),(124,68,93))
        b.putpixel((2,0),(125,70,96))
        b.putpixel((3,0),(84,70,93))
        change,caption = report.depth_difference(a,b)
        self.assertEqual(list(change.tobytes()),[0,32,48,255])
        self.assertIn('50,0 %',caption)
        self.assertEqual(a.getpixel((3,0)),(125,70,93))
        self.assertEqual(b.getpixel((3,0)),(84,70,93))
        self.assertTrue(report.jpeg(change).startswith('data:image/jpeg'))
        with self.assertRaises(ValueError):
            report.depth_difference(a,b.resize((3,1)))

    def test_window_alignment_uses_shared_frames_without_shotwise_pumping(self):
        truth = np.arange(47*8*8,dtype=np.float32).reshape(47,8,8)/100.
        frames = np.stack([truth]*3,axis=-1)
        seen = []
        def predict(rgb,progress):
            seen.append(len(rgb))
            return rgb[...,0]*len(seen)+3*(len(seen)-1)
        output = np.empty_like(truth)
        self.assertTrue(worker.infer(frames,output,predict,block=16,overlap=4))
        self.assertEqual(seen,[16,16,16,11])
        np.testing.assert_allclose(output,truth,rtol=2.e-5,atol=2.e-5)
        low,high = worker.scale_range(output)
        self.assertLess(low,truth[4].min())
        self.assertGreater(high,truth[-4].max())

    def test_flat_nonfinite_or_unrelated_depth_is_dropped(self):
        raw = np.ones((13,16,16),np.float32)
        self.assertIsNone(worker.scale_range(raw))
        rgb = np.stack([raw]*3,axis=-1)
        for value in (1.,np.nan):
            def predict(part,progress):
                return np.full(part.shape[:-1],value)
            self.assertFalse(worker.infer(rgb,raw,predict,block=10,overlap=3))

    def test_foreground_water_date_and_lights_are_protected(self):
        shape = (120,160)
        raw = np.full((*shape,3),[1,94,111],np.uint8)
        base = np.full_like(raw,[149,110,78])
        base[0:15] = [22,114,177]
        base[15:30] = [252,242,229]
        base[30:45] = [34,29,26]
        raw[:,0:20] = base[:,0:20]
        hero = np.zeros(shape,np.uint8)
        hero[55:70,60:80] = 255
        confidence = np.ones(shape,np.float32)
        confidence[80:90] = 0.
        z = np.ones(shape,np.float32)
        z[:,120:] = .1
        mask = worker.matte(raw,base,z,confidence,hero)
        self.assertEqual(mask.dtype,np.uint8)
        self.assertEqual(mask.max(),89)
        self.assertEqual(mask[60,42],89)
        for region in [mask[:45],mask[:,0:20],mask[:,120:],mask[80:90],mask[53:72,58:82],mask[111:,90:]]:
            self.assertEqual(region.max(),0)

    def test_temporal_confidence_requires_colour_and_depth_agreement(self):
        n,h,w = 4,40,56
        truth = np.broadcast_to(np.linspace(0,1,w,dtype=np.float32),(n,h,w)).copy()
        rgb = np.full((n,h,w,3),75,np.uint8)
        rgb[1] = 210
        stable = list(worker.stabilized(rgb,truth,(0.,1.)))
        self.assertEqual(len(stable),n)
        self.assertLess(stable[1][1].max(),.01)
        self.assertGreater(stable[2][1].min(),.99)
        truth[3] += np.where(truth[3]>.5,-.4,.4)
        self.assertLess(list(worker.stabilized(rgb,truth,(0.,1.)))[3][1].max(),.01)

    def test_fusion_plate_is_below_hero_and_preserves_luminance(self):
        rgb = np.full((5,3),[.64,.51,.35],np.float32)
        powers = [.65,.4,.2,0.,0.]
        hero = np.float32([0,0,.5,1,1])
        base = water.apply(rgb,powers,.02,hero)
        result = water.apply(rgb,powers,.02,hero,np.float32([0,.35,.35,.35,0]))
        np.testing.assert_allclose(base[[0,3,4]],result[[0,3,4]],atol=1.e-6)
        self.assertLess(result[1,0],base[1,0]-.01)
        np.testing.assert_allclose(result[2]-base[2],(result[1]-base[1])*.5,atol=1.e-6)
        self.assertAlmostEqual(float((result[1]-base[1])@review.LUMA),0.,places=4)


class DepthSelectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root/'media').mkdir()
        critic.save(self.root,'source-clock.json',dict(unit='1/30',ticks=list(range(30))))

    def decorate(self,whole,*,enable=True,grade=None,settings=None,compare=True):
        row = dict(frames=30,firstFrame=0,anchor=14,start=0.,samples=[1,14,27])
        job = dict(run='0'*10,whole=whole,clips=[row],size=[640,360])
        profile = dict(coverage=.14,water=.5,reef=.5,threshold=0.,name='reef',
                       anchor=.08,redSupport=.45,lamp=False)
        with patch.object(media,'calibration',return_value=profile),patch.object(layers,'prepare'):
            studio.decorate(self.root,job,settings or {},dict(depth=enable,compare=compare),[grade or {}])
        return job,row

    def test_both_modes_never_override_an_explicit_selection(self):
        with patch.object(depth,'generate') as model:
            for whole in (True,False):
                for flag in [dict(enable=False),dict(grade={'colorLocked':True}),dict(grade={'amount':0}),
                             dict(grade={'colonies':[{}]}),dict(grade={'detailMix':{'fish':.11}}),
                             dict(settings={'zones':False}),dict(settings={'adaptive':False}),dict(compare=False)]:
                    job,row = self.decorate(whole,**flag)
                    self.assertNotIn('Z',row.get('passes',{}))
                    self.assertNotIn('depth',row)
            model.assert_not_called()

    def test_missing_or_failed_model_keeps_normal_fusion_for_both_modes(self):
        for whole in (True,False):
            with patch.object(depth,'root',self.root):
                _,row = self.decorate(whole)
                self.assertEqual(row['depthStatus'],'unavailable')
                self.assertEqual(list(row['passes']),['F'])
            with patch.object(depth,'generate',side_effect=ValueError):
                _,row = self.decorate(whole)
                self.assertEqual(row['depthStatus'],'failed')
                self.assertEqual(list(row['passes']),['F'])

    def test_unsuitable_water_and_unprotected_fish_are_skipped(self):
        _,row = self.decorate(False,enable=False)
        for change in (dict(hint={'prompt':'fish'}),dict(profile={'name':'blue','coverage':.97}),
                       dict(profile={'name':'lamp'}),dict(profile={'name':'wreck'})):
            with patch.object(depth,'generate') as model:
                candidate = dict(row,**change)
                depth.prepare(self.root,dict(clips=[candidate]))
                model.assert_not_called()
                self.assertIn(candidate['depthStatus'],('unsuitable','unprotected'))

    def test_depth_variant_matches_source_and_can_be_rejected_independently(self):
        model = self.root/'depth'/worker.MODEL
        model.mkdir(parents=True)
        (model/'model.safetensors').touch()
        (self.root/'llm/bin').mkdir(parents=True)
        (self.root/'llm/bin/python').touch()
        def infer(work,command,timeout):
            critic.save(work,'depth.json',dict(status='ready',coverage=.12))
        def pack(base,mask,target,frames,size,mask_size):
            self.assertEqual((frames,size,mask_size),(30,[640,360],[448,252]))
            self.assertTrue(base.name.endswith('-base.mov'))
            target.touch()
        for whole in (True,False):
            with patch.object(depth,'root',self.root),patch.object(layers,'isolated_worker',side_effect=infer), \
                    patch.object(layers,'pack',side_effect=pack),patch.object(layers,'reserve'):
                job,row = self.decorate(whole)
            self.assertEqual(row['useDepth'],['Z'])
            self.assertEqual(row['passes']['F'],row['passes']['Z'])
            self.assertIsNot(row['passes']['F'],row['passes']['Z'])
            self.assertTrue((self.root/'media/0000000000-001-depth.mov').exists())
            self.assertIsNone(critic.correct(self.root,job,0,'Z','G','dark'))
            self.assertIn('G',row['useDepth'])
            self.assertIsNone(critic.correct(self.root,job,0,'G','H','flicker'))
            self.assertNotIn('H',row['useDepth'])
            self.assertNotIn('F',row['useDepth'])

    def test_local_preview_reads_the_aligned_plate_for_both_modes(self):
        for whole in (True,False):
            job,row = self.decorate(whole,enable=False)
            row.update(depth={'coverage':.1},useDepth=['Z'])
            row['passes']['Z'] = list(row['passes']['F'])
            n = len(row['control'])
            plates = np.full((n,360,640,3),[174,138,75],np.uint8)
            masks = np.zeros((n,360,640),np.uint8)
            masks[:,:,:320] = 89
            with patch.object(draft,'read',return_value=plates),patch.object(layers,'alpha',return_value=masks) as read, \
                    patch.object(draft.sp,'run'),patch.object(review,'reject',return_value=None):
                key,(_,_,image) = draft.preview(self.root,job,0,self.root/'preview.mp4')
            self.assertEqual(key,'Z')
            self.assertTrue(read.call_args.args[0].name.endswith('-depth.mov'))
            self.assertEqual(read.call_args.args[1],row['control'])
            self.assertLess(image.getpixel((55,44))[0],image.getpixel((420,44))[0])

    def test_rejects_a_duplicate_of_fusion_even_if_both_differ_from_the_base(self):
        row = dict(samples=[0],passes={'F':[],'Z':[]})
        pixels = np.full((90,160,3),[135,110,81],np.uint8)
        pixels[:45] += 45
        for delta in (0,8):
            def image(folder,key,*args):
                result = pixels.copy()
                if key!='A':
                    result[...,0] += 12
                if key=='Z':
                    result[...,0] -= delta
                return Image.fromarray(result)
            with patch.object(review,'proof',side_effect=image):
                outline,_,data = review.compare(self.root,0,row,'AFZ')
            self.assertIn('F',outline['letters'])
            if delta:
                self.assertIn('Z',outline['letters'])
            else:
                self.assertNotIn('Z',outline['letters'])
                self.assertEqual(data['veto']['Z'],'depthSimilar')

    def test_model_verification_rejects_missing_modified_or_extra_files(self):
        model = self.root/'offline-model'
        model.mkdir()
        with self.assertRaises(ValueError):
            worker.verify(model)
        for name in worker.FILES:
            (model/name).touch()
        with self.assertRaisesRegex(ValueError,'контрольная сумма'):
            worker.verify(model)
        (model/'extra.py').touch()
        with self.assertRaisesRegex(ValueError,'Неожиданные файлы'):
            worker.verify(model)

    def test_optional_proof_failure_keeps_approved_layers_in_both_modes(self):
        for whole in (True,False):
            for broken in ('transport','image'):
                job,row = self.decorate(whole,enable=False)
                row.update(mix=None,depth={'coverage':.14},useDepth=['Z'])
                row['passes']['Z'] = list(row['passes']['F'])
                attempts = []
                def action(folder,commands,timeout):
                    key = commands[0]['args']['version']
                    attempts.append(key)
                    if key=='Z' and broken=='transport':
                        raise RuntimeError('Resolve console not available')
                with patch.object(studio.finish,'call',side_effect=action), \
                        patch.object(review,'proof',side_effect=OSError('incomplete')), \
                        patch.object(review,'choose',return_value=dict(choices=['F'])) as choose, \
                        patch.object(critic,'improve'),patch.object(review,'verify_choice') as verify:
                    result = studio.compare(self.root,job)
                self.assertEqual(attempts,['A','E','F','Z','D'])
                choose.assert_called_once_with(self.root,'AEF')
                verify.assert_called_once_with(self.root,job,result)
                self.assertEqual(row['depthStatus'],'proofFailed')
                self.assertEqual(list(row['passes']),['F'])
                self.assertNotIn('depth',row)
                self.assertNotIn('useDepth',row)
                with patch.object(studio.finish,'call',side_effect=RuntimeError('No base')), \
                        self.assertRaisesRegex(RuntimeError,'No base'):
                    studio.compare(self.root,job)

    def test_comparison_does_not_request_missing_plates(self):
        row = dict(samples=[0],passes={'F':[.1,0,0,0,0]},hint={'prompt':'fish'})
        def proof(folder,key,*args):
            self.assertIn(key,'AF')
            return Image.new('RGB',(160,90),(100,120,140))
        with patch.object(review,'proof',side_effect=proof):
            _,_,record = review.compare(self.root,0,row,'ABCEFZ')
        self.assertNotIn('Z',record['metrics'])


if __name__=='__main__':
    unittest.main()
