"""The import path is local, has bounded choices and can finish without Resolve."""
import json
from contextlib import nullcontext
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from resolve_agent import finish, media, motion, offline, report, review
from analyze import decode_reply
from discovery import Window, validated_events, review_details
from encounters import encounter_score, priorities
from PIL import Image
from reel import wait_for_cut
from survey import Probe, candidate_indices, cv2
import subjects


class SmallSubjects(unittest.TestCase):
    def test_establishing_view_and_two_independent_patterns_survive_in_a_batch(self):
        samples = {i:(src,t,Image.new('RGB',(64,36),c)) for i,src,t,c in [
            (1,0,1.,(31,96,136)),(2,0,9.,(7,140,221)),(3,0,26.,(187,110,68)),
            (4,1,6.,(104,159,187)),(5,0,35.,(68,90,83))]}
        events = {i:dict(subject='Риф',event='habitat',score=98,confidence=96,focus='reef')
                  for i in (1,4)}
        for k,kind in [(2,'bars'),(3,'warm'),(5,'warm')]:
            events[k] = dict(subject='Стая',event='school',focus='school',score=66,
                             confidence=81,_supported=True,_pattern=kind)
        stats = [dict(_points=[]),dict(_points=[])]
        self.assertEqual(priorities(samples,events,stats,dict(seconds=45)),[1,4,2,3])
        self.assertEqual(priorities(samples,events,stats,dict(seconds=12)),[1,4,2])
        self.assertEqual(priorities(samples,events,stats,dict(seconds=45,prompt='Риф')),[])

    def test_fast_exit_after_verified_school_does_not_hide_steady_approach(self):
        event = dict(subject='Стая',event='school',focus='school',score=54,
                     confidence=77,_supported=True,_pattern='warm')
        points = [Probe(i/4,[0,0,0,55,0,0,0,0,0],movement=.46 if i>6 else .02,
                        detail=subjects.Detail('warm',.86,.3,.4)) for i in range(12)]
        self.assertGreater(encounter_score(event,points,1.5),0.)
        points[6].cut = True
        self.assertEqual(encounter_score(event,points,1.5),0.)
        points[6].cut = False
        for p in points:
            p.movement = .46
        self.assertEqual(encounter_score(event,points,1.5),0.)

    def test_cropped_review_may_omit_the_events_envelope(self):
        w = Window(0, Probe(2., []), [])
        def parse(d):
            return validated_events(d, {4:w})
        rows = [dict(id=4, event='school', focus='school', confidence=91, score=71,
                     subject='Стая над рифом', box=[10,5,80,66])]
        fenced = '```json\n' + json.dumps(rows) + '\n```'
        self.assertEqual(decode_reply(fenced,parse,list_field='events'),parse(dict(events=rows)))
        with self.assertRaises(ValueError):
            decode_reply(fenced,parse)
        for reply in ('[{"id":8}]','[{"id":4}] extra','[{"id":4},'):
            with self.assertRaises(ValueError):
                decode_reply(reply,parse,list_field='events')

    def test_two_independent_confirmed_schools_from_one_file(self):
        samples = {i:(0,t,Image.new('RGB',(64,36),colour)) for i,t,colour in
                   [(4,10,(5,130,201)), (8,24,(103,101,118))]}
        events = {i:dict(subject='Стая',event='school',focus='school',confidence=86,
                         score=score,_pattern=kind)
                  for i,score,kind in [(4,60,'bars'),(8,80,'warm')]}
        def select():
            return priorities(samples,events,[dict(_points=[])],dict(seconds=45))
        self.assertEqual(select(),[8,4])
        events[4]['confidence'] = 50
        self.assertFalse(select())
        events[4].update(confidence=86,_pattern='warm')
        self.assertFalse(select())

    def test_repeated_samples_are_required(self):
        row = subjects.Detail('bars',.91,.25,.25)
        points = [Probe(i/4, [0,0,0,44,0,0,0,0,0], sharpness=.2) for i in range(7)]
        points[3].detail = row
        self.assertFalse(subjects.confirmed(points))
        points[2].detail = points[4].detail = subjects.Detail('bars',.68,.2,.21)
        self.assertEqual(subjects.confirmed(points),{3})
        self.assertEqual(candidate_indices(points,1,actions=True),[3])
        points[3].cut = True
        self.assertFalse(subjects.confirmed(points))

    def test_establishing_view_does_not_exclude_a_confirmed_closeup(self):
        samples = {1:(0,6.,Image.new('RGB',(32,18),(10,75,120))),
                   2:(0,10.,Image.new('RGB',(32,18),(20,146,217)))}
        events = {1:dict(subject='Риф',event='habitat',focus='reef',score=99,confidence=96),
                  2:dict(subject='Полосатая рыба',event='detail',focus='single',score=62,
                         confidence=80,_pattern='bars',_supported=True)}
        def select():
            return priorities(samples,events,[dict(_points=[])],dict(seconds=30))
        self.assertEqual(select(),[1,2])
        samples[2] = (0,8.,samples[2][2])
        self.assertFalse(select())
        samples[2] = (0,10.,samples[1][2])
        self.assertFalse(select())

    def test_keep_confirmed_small_school_despite_low_interest(self):
        probe = Probe(5.,[1,92,26,48,70,95,152,0,0],
                      detail=subjects.Detail('bars',.94,.35,.04))
        windows = {3:Window(0,probe,[])}
        stats = [dict(_points=[probe])]
        inputs = [dict(path='test.mov',audio=False,duration=10.)]
        samples = {3:(0,5.,Image.new('RGB',(64,36),'blue'))}
        def render(_,i,variant):
            return Image.new('RGB',(1920,1080), 'red' if variant else 'blue')
        def verdict(confidence,rect,focus='school',subject='Стая у поверхности'):
            def inspect(data,sheets,validate):
                sheet, = sheets
                self.assertEqual(sheet.size,(1446,295))
                self.assertEqual(sheet.getpixel((240,100)),(0,0,255))
                self.assertEqual(sheet.getpixel((722,100)),(255,0,0))
                return validate(dict(events=[dict(id=3,event='school',focus=focus,box=rect,
                    subject=subject,score=53,confidence=confidence)]))
            session = SimpleNamespace(progress=lambda _:None,consult=inspect)
            found = {}
            with patch('discovery.render_proofs',return_value=nullcontext(render)), \
                    patch('discovery.grade_for_interval',return_value=dict(amount=.94)):
                review_details(inputs,session,stats,windows,found,'trim')
            return priorities(samples,found,stats,dict(seconds=30)) if found else []
        self.assertEqual(verdict(81,[18,0,88,21]),[3])
        self.assertEqual(verdict(81,[18,0,88,21],subject='Стая (Anthias)'),[3])
        self.assertEqual(verdict(79,[18,0,28,21],focus='single'),[3])
        self.assertFalse(verdict(92,[],focus='water'))
        self.assertFalse(verdict(51,[18,0,88,21]))
        self.assertFalse(verdict(90,[]))
        probe.detail = subjects.Detail('bars',.54,.35,.04)
        self.assertFalse(verdict(89,[18,0,88,21]))

    @unittest.skipUnless(cv2 is not None, "Optional OpenCV")
    def test_disjoint_small_warm_shapes_and_repeated_bars(self):
        water = np.full((180,320,3),(0,122,221),np.uint8)
        self.assertIsNone(subjects.detail(water,cv2))
        isolated = water.copy()
        isolated[22:25,40:46] = (52,141,88)
        self.assertIsNone(subjects.detail(isolated,cv2))
        for i in range(8):
            isolated[75:80,102+i*11:108+i*11] = (53,142,83)
        self.assertEqual(subjects.detail(isolated,cv2).kind,'warm')
        stripes = water.copy()
        stripes[65:71,82:96:2] = (0,80,205)
        stripes[65:71,83:97:2] = (0,168,226)
        mark = subjects.detail(stripes,cv2)
        self.assertEqual(mark.kind,'bars')
        self.assertLess(abs(mark.x-.27),.05)
        self.assertIsNone(subjects.detail(stripes,None))


class TrimTimeout(unittest.TestCase):
    def test_fallback_reason_omits_command_arguments(self):
        command = ['/tmp/Trim','/home/person/reef.mov','{private}']
        self.assertEqual(finish.reason(subprocess.TimeoutExpired(command,240)),
                         'Trim · истекло время ожидания (240 с)')
        self.assertEqual(finish.reason(subprocess.CalledProcessError(7,command)),
                         'Trim · код завершения 7')

    def test_progress_grants_time_but_does_not_disable_the_deadline(self):
        process = unittest.mock.Mock(args=['Trim'])
        path = unittest.mock.Mock()
        def delay():
            return subprocess.TimeoutExpired('Trim',30)
        path.stat.side_effect = [SimpleNamespace(st_size=i) for i in range(1,11)]
        process.wait.side_effect = [delay() for _ in range(10)]+[0]
        self.assertEqual(wait_for_cut(process,path),0)
        path.stat.side_effect = [SimpleNamespace(st_size=i) for i in range(1,61)]
        process.wait.side_effect = delay()
        with self.assertRaises(subprocess.TimeoutExpired) as stopped:
            wait_for_cut(process,path)
        self.assertEqual(stopped.exception.timeout,1800)

    def test_stalled_export_still_times_out(self):
        process = unittest.mock.Mock(args=['Trim'])
        process.wait.side_effect = subprocess.TimeoutExpired('Trim',30)
        with TemporaryDirectory() as tmp, self.assertRaises(subprocess.TimeoutExpired) as stalled:
            wait_for_cut(process,Path(tmp)/'empty.mov')
        self.assertEqual(stalled.exception.timeout,240)


class StabilizationTests(unittest.TestCase):
    def test_skip_deliberate_pan_or_unreliable_motion(self):
        self.assertIsNone(motion.trajectory([[3.,-.5,.004]]*89, True))
        self.assertIsNone(motion.trajectory([None]*89, False))
        pan = [[.86*(-1)**k,0.,0.] for k in range(89)]
        self.assertIsNone(motion.trajectory(pan[:39]+[None]*6+pan[45:],True))
        self.assertIsNone(motion.trajectory(pan[:30],True))
        self.assertIsNone(motion.trajectory([[13*(-1)**k,10.*(-1)**k,.002] for k in range(89)],True))

    def test_one_constant_zoom_and_in_bounds_sampling(self):
        offsets = [[.7*(-1)**k+1.,.4*(-1)**k,.002*(-1)**k] for k in range(89)]
        offsets[41] = None
        result = motion.trajectory(offsets,True)
        self.assertEqual(len(result['offsets']),90)
        self.assertLessEqual(result['zoom'],1.042)
        # Inverse map the four corners including translation and rotation.
        for dx,dy,t in result['offsets']:
            for x in (-320,320):
                for y in (-180,180):
                    u,v = x-dx*640,y-dy*360
                    self.assertLess(abs(u*np.cos(t)+v*np.sin(t)),320*result['zoom'])
                    self.assertLess(abs(v*np.cos(t)-u*np.sin(t)),180*result['zoom'])
        self.assertLess(result['offsets'][1][0],result['offsets'][0][0])

    def test_disabled_if_photo_or_no_opencv(self):
        with patch.object(motion,'cv',None):
            self.assertIsNone(motion.estimate({},None,True))
        self.assertIsNone(motion.estimate({},SimpleNamespace(moment=SimpleNamespace(photo=True)),False))


class ProofFrames(unittest.TestCase):
    def test_near_duplicates_leave_room_for_a_distinct_view(self):
        self.assertEqual(media.proof_frames(180, 147), [29, 90, 147])
        self.assertEqual(media.proof_frames(120, 19), [19, 60, 98])
        self.assertEqual(media.proof_frames(165, 142), [26, 82, 142])
        self.assertEqual(media.proof_frames(150, 72), [24, 72, 123])

    def test_every_supported_length_retains_the_anchor_and_covers_the_cut(self):
        for n in range(1, 451):
            for anchor in (-4, 0, round(.16*n), n//2, round(.82*n), n-1, n+4):
                selected = media.proof_frames(n, anchor)
                self.assertEqual(len(selected), min(n, 3))
                self.assertEqual(selected, sorted(set(selected)))
                self.assertTrue(0 <= selected[0] <= selected[-1] < n)
                self.assertIn(max(0, min(n-1, anchor)), selected)
                self.assertLess(selected[0], n-n//2)
                for a, b in zip(selected, selected[1:]):
                    self.assertGreaterEqual(b-a, max(1, round(.14*n)))


class MixerTests(unittest.TestCase):
    def test_explicit_scene_grade_is_kept_without_a_second_colour_vote(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'proof').mkdir()
            Image.new("RGB", (1920, 1080), (29, 91, 107)).save(folder / 'proof/A-0-0.png')
            row = dict(samples=[0], keepBase=True)
            outline, sheet, result = review.compare(folder, 0, row, 'ABCE')
            self.assertEqual(outline['letters'], ['A'])
            self.assertEqual(result['order'], ['A'])
            self.assertIsNone(sheet)
            self.assertIn('черепахи', result['note'])
            (folder / 'job.json').write_text(json.dumps(dict(clips=[row])))
            with patch.dict(os.environ, AQUALENS_AGENT="qwen"), \
                    patch.object(review, 'local_server') as server, patch.object(review, 'ask') as ask:
                self.assertEqual(review.choose(folder)['choices'], ['A'])
                server.assert_not_called()
                ask.assert_not_called()

    def test_mixed_plan_only_votes_on_unlocked_scenes(self):
        def decide(_prompt, rows, sheets, parse, **kwargs):
            self.assertEqual(len(sheets), 1)
            self.assertEqual([row["id"] for row in json.loads(rows)], [2])
            return parse(dict(shots=[dict(id=2, order=["E", "A"], note="Контраст")]))

        with TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'proof').mkdir()
            locked = dict(samples=[0], keepBase=True)
            clips = [locked, dict(samples=[0]), locked]
            (folder / 'job.json').write_text(json.dumps(dict(clips=clips)))
            for i, clip in enumerate(clips):
                for key in ('A' if clip.get('keepBase') else 'AE'):
                    image = Image.new('RGB', (1920, 1080), (25, 82, 114))
                    level = 110 if key == 'A' else 132
                    image.paste((65, level, 151), (0, 0, 960, 1080))
                    image.save(folder / 'proof' / f'{key}-{i}-0.png')
            with patch.dict(os.environ, AQUALENS_AGENT="qwen"), \
                    patch.object(review, 'local_server', return_value=nullcontext(False)), \
                    patch.object(review, 'ask', side_effect=decide):
                verdict = review.choose(folder, versions='AE')
            self.assertEqual(verdict['choices'], ['A', 'E', 'A'])
            self.assertEqual([bool(row.get('reviewed')) for row in verdict['shots']], [False, True, False])

    def test_no_reconstruction_for_complete_or_green_signals(self):
        for color in [(80,115,144),(0,124,68),(5,5,5)]:
            self.assertIsNone(media.mixer(np.full((32,32,3),color,np.uint8)))
        self.assertIsNotNone(media.mixer(np.full((32,32,3),(0,109,136),np.uint8)))

    def test_mask_uses_raw_pixel_not_luma_alone(self):
        patches = np.array([[.01,.61,.76],[.02,.65,.38],[.55,.65,.38],[0,.03,.01],
                            [.04,.96,.41]],np.float32)
        rgb,layer,alpha = offline.fusion(patches,[.03,.05,1.13])
        np.testing.assert_allclose(alpha[:,0],[0.,.8,0.,0.,0.],atol=.0001)
        for variant in (rgb,layer):
            self.assertTrue(np.isfinite(variant).all() and variant.min() >= 0 and variant.max() <= 1.)
        self.assertGreater(layer[1,0]-layer[1,1], rgb[1,0]-rgb[1,1])
        np.testing.assert_allclose(layer[0],rgb[0])
        self.assertGreater(rgb[1,0],rgb[1,1])
        self.assertGreater(rgb[1,1],rgb[1,2])
        self.assertGreater(rgb[0,2],rgb[0,0])

    def test_cdl_keeps_neutral_axis_without_white_reference(self):
        k = media.balance(np.full((12,14,3),[64,95,169],np.uint8))
        self.assertEqual(k[0],k[1])
        self.assertEqual(k[0],k[2])
        data = np.array([[0.,0.,0.],[.4,.4,.4],[1.,1.,1.]])
        np.testing.assert_allclose(offline.cdl(data,[1,1,1,0,1.08]),data,atol=.00001)

    def test_high_water_anchor_does_not_select_cool_outlines_or_pale_branches(self):
        # Faint blue on a fin, a shadow on cream coral, an orange flank,
        # a bright marking and a red-and-blue patch with no need for mixing.
        patches = np.array([[.04,.39,.41],[.13,.65,.56],[.10,.56,.37],
                            [.01,.72,.23],[.55,.27,.75]],np.float32)
        _,_,alpha = offline.fusion(patches,[.081,.05,1.13])
        np.testing.assert_allclose(alpha[:,0],[0.,0.,.8,.8,0.],atol=.0001)

    def test_no_filter_expression_from_model(self):
        with TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            offline.filters(Path(tmp),dict(mix=None),'A;[0:v]')

    def test_strict_choice_for_every_shot(self):
        expected = {1:['A','C'], 3:['A','B','C']}
        first = dict(id=1,order=['C','A'],note='Тонкие полосы.')
        last = dict(id=3,order=['A','B','C'],note='Синяя вода.')
        verdict = review.ballot(dict(shots=[last,first]),expected)
        self.assertEqual(verdict[1]['order'][0],'C')
        for invalid in ([],[first],[first,first],[first,dict(last,id=True)],
                        [first,dict(last,order=['A','B','B'])],
                        [last,dict(first,order=['B','A'])],
                        [first,dict(last,note='')]):
            self.assertIsNone(review.ballot(dict(shots=invalid),expected))

    def test_highlight_and_water_guards(self):
        ref = np.full((3,12,24,3),(.16,.48,.69),np.float32)
        ref[:,:,:8] *= .6
        self.assertEqual(review.reject(review.measurements(ref,ref)),'similar')
        flat = np.repeat((ref @ review.LUMA)[...,None],3,axis=-1)
        for n in (1,2,3):
            self.assertEqual(review.reject(review.measurements(ref[:n],flat[:n])),'water')
        bad = ref.copy()
        bad[:,0:1,:,:] = 1.
        self.assertEqual(review.reject(review.measurements(ref,bad)),'clipping')

    def test_water_gradient_can_clip_in_blue_alone(self):
        ref = np.full((3, 20, 60, 3), (.18, .62, .84), np.float32)
        ref[1, :2, :, 2] = np.linspace(.91, .97, 60)
        bright = ref.copy()
        bright[..., 2] += .025
        bright[1, :2, :, 2] = 1.
        measured = review.measurements(ref, bright)
        self.assertEqual(measured['clipped'], 0.)
        self.assertEqual(review.reject(measured), 'clipping')
        # An already clipped reflection does not veto a colour change elsewhere.
        ref[1, :2, :, 2] = 1.
        self.assertIsNone(review.reject(review.measurements(ref, bright)))

    def test_never_use_cloud_for_private_proofs(self):
        with patch.dict(os.environ,{'AQUALENS_AGENT':'other'}), self.assertRaises(ValueError):
            review.choose(Path('/no-media'))

    def test_blue_water_and_rare_silver_scales_are_checked_separately(self):
        ref = np.full((3,90,160,3),(.14,.42,.64),np.float32)
        ref[:,20:27,40:50] = (.73,.74,.75)
        blue = ref.copy()
        blue[...,2] += .14
        self.assertEqual(review.reject(review.measurements(ref,blue)),'cast')
        blue = ref.copy()
        blue[:,20:27,40:50] = (.58,.74,.97)
        self.assertEqual(review.reject(review.measurements(ref,blue)),'cast')
        mild = ref.copy()
        mild[...,2] += .035
        self.assertIsNone(review.reject(review.measurements(ref,mild)))

    def test_local_yellowing_of_orange_is_distinct_from_true_yellow(self):
        # A small warm flank, a larger yellow fin and a purple mark.
        ref = np.full((3,90,160,3),(.14,.42,.64),np.float32)
        ref[:,21:26,40:50] = (.81,.49,.21)
        ref[:,25:43,62:90] = (.83,.78,.21)
        ref[:,10:20,16:35] = (.60,.33,.65)
        bad = ref.copy()
        bad[:,21:26,40:50] = (.75,.59,.18)
        self.assertEqual(review.reject(review.measurements(ref,bad)),'orange')
        good = ref.copy()
        good[:,21:26,40:50] = (.85,.53,.23)
        good[:,25:43,62:90] = (.92,.85,.18)
        self.assertIsNone(review.reject(review.measurements(ref,good)))
        # A few compression speckles must not disqualify a whole shot.
        good[:,21,40:42] = (.71,.63,.16)
        self.assertIsNone(review.reject(review.measurements(ref,good)))

    def test_violet_patch_is_preserved_separately_from_blue_water_and_orange(self):
        ref = np.full((3,216,384,3),(.12,.42,.68),np.float32)
        ref[:,51:64,164:184] = (.61,.27,.71)
        ref[:,70:75,172:197] = (.77,.45,.20)
        pos,(x,y,right,bottom) = review.warm_focus(ref)
        self.assertTrue(x <= 164*5 < 184*5 <= right and y <= 51*5 < 64*5 <= bottom)
        for colour in ((.23,.36,.69),(.79,.47,.23),(.58,.58,.60)):
            bad = ref.copy()
            bad[:,51:64,164:184] = colour
            self.assertEqual(review.reject(review.measurements(ref,bad)), 'violet')
        mild = ref.copy()
        mild[...,2] += .02
        mild[:,51,164:167] = (.14,.45,.80)
        self.assertIsNone(review.reject(review.measurements(ref,mild)))
        blue = np.full_like(ref,(.16,.39,.91))
        self.assertIsNone(review.warm_focus(blue))

    def test_close_up_prioritizes_warm_flank_over_the_date(self):
        a = np.full((3,216,384,3),(.14,.42,.64),np.float32)
        a[:,203:,220:380] = (.94,.55,.08)
        self.assertIsNone(review.warm_focus(a))
        a[1,40:52,113:141] = (.87,.47,.18)
        frame,(x,y,right,bottom) = review.warm_focus(a)
        self.assertEqual((frame,right-x,bottom-y),(1,480,270))
        self.assertTrue(x <= 113*5 < 141*5 <= right and y <= 40*5 < 52*5 <= bottom)

    @unittest.skipUnless(cv2 is not None, "Optional OpenCV")
    def test_choose_detail_from_the_matching_instant_after_crop(self):
        frames = np.full((2,180,320,3),(0,122,221),np.uint8)
        frames[1,7:13,82:96:2] = (0,80,205)
        frames[1,7:13,83:97:2] = (0,168,226)
        with patch.object(media.sp,'check_output',return_value=frames.tobytes()):
            pos,x,y,right,bottom = media.detail_focus('test.mov',[12,67])
        self.assertEqual((pos,y,right-x,bottom-y),(1,0,480,270))
        self.assertLess(x,500)
        self.assertGreater(right,500)


class FallbackTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.out = self.folder/'film.mp4'
        self.shot = SimpleNamespace(frames=90, start=0., moment=SimpleNamespace(source=0,photo=False))
        self.inputs = [dict(path='/data/source.mov',audio=False)]
        self.args = (self.inputs,dict(sound=True,grade=True),[self.shot],self.out,'trim')
        env = patch.dict(os.environ,{'AQUALENS_AGENT':'qwen'})
        env.start()
        self.addCleanup(env.stop)
        runtime = patch.object(finish,'RUNTIME',self.folder/'not-installed')
        runtime.start()
        self.addCleanup(runtime.stop)

    def test_check_connection_only_connects_and_cleans_its_workspace(self):
        for mode in ('started','attached','warm'):
            with self.subTest(mode=mode), patch.object(finish,'workspace',nullcontext), \
                    patch.object(finish,'call',return_value=[dict(mode=mode)]) as call, \
                    patch.object(media,'prepare') as prepare, patch.object(finish,'render') as render:
                result = (finish.check_connection() if mode == 'warm'
                          else finish.check_connection(launch=True))
                self.assertTrue(result['connected'] and result['message'])
                self.assertFalse(result['needsAccess'])
                self.assertEqual(result['mode'],mode)
                call.assert_called_once()
                directory, commands, _ = call.call_args.args
                self.assertEqual(commands,[dict(tool='connect',args=dict(launch=mode!='warm'))])
                self.assertFalse(directory.exists())
                prepare.assert_not_called()
                render.assert_not_called()

    def test_check_connection_distinguishes_access_and_background_mode(self):
        for reason, access, message in (
                ('Accessibility permission unavailable',True,'macOS'),
                ('No ready background console',False,'Разрешить запуск Resolve'),
                ('A different project is open',False,'другой проект'),
                ('error /private/path.mov',False,'недоступен')):
            with self.subTest(reason=reason), patch.object(finish,'workspace',nullcontext), \
                    patch.object(finish,'call',side_effect=RuntimeError(reason)):
                result = finish.check_connection()
                self.assertFalse(result['connected'])
                self.assertEqual(result['needsAccess'],access)
                self.assertIn(message,result['message'])
                self.assertNotIn('/private/',result['message'])

    def test_check_connection_missing_runtime_and_unknown_mode(self):
        with patch.object(finish,'call') as call:
            result = finish.check_connection(launch=True)
            self.assertFalse(result['connected'] or result['needsAccess'])
            self.assertIn('MCP',result['message'])
            call.assert_not_called()
        with patch.object(finish,'workspace',nullcontext), \
                patch.object(finish,'call',return_value=[dict(mode='unexpected')]):
            self.assertFalse(finish.check_connection()['connected'])

    def test_manual_launch_combines_the_choices_and_renders_only_d(self):
        calls = []
        verdict = dict(choices=['A','C','E'], shots=[{}, {}, {}])
        job = dict(run='abc0123456',clips=[dict(mix=[0.,.1,1.1]) for _ in range(3)])

        def call(folder, commands, timeout):
            calls.extend(commands)
            key = commands[0]['tool']
            if key == 'connect':
                return [dict(name='AquaLens Auto', version='21', mode='started')]
            if key == 'render':
                (folder/'D.mov').write_bytes(b'master')
                return [dict(JobStatus='Complete')]
            if key == 'archive':
                return [dict(saved=True)]

        def encode(folder, version, movie, codec):
            self.assertEqual((folder/f'{version}.mov').read_bytes(), b'master')
            movie.write_bytes(b'combined')

        name = 'Риф #1 & "рыбы"?.mp4'
        with patch.object(finish,'workspace',nullcontext), patch.object(finish,'call',call), \
                patch.object(media,'prepare',return_value=job), patch.object(media,'encode',encode), \
                patch.object(review,'choose',return_value=verdict), \
                patch.object(review,'verify_choice') as verify_d, \
                patch.object(review,'verify_export',return_value={'samples':9}) as verify_movie, \
                patch.object(finish,'save_report'), patch.object(offline,'finish') as local:
            finish.automatic(self.inputs,self.args[1],[self.shot]*3,self.out,'trim',
                             launch=True,manual_movie=name)
        self.assertEqual(calls[0],dict(tool='connect',args=dict(launch=True)))
        self.assertEqual([c['args']['version'] for c in calls if c['tool']=='assemble'],list('ABCED'))
        self.assertEqual([c['args']['version'] for c in calls if c['tool']=='render'],['D'])
        verify_d.assert_called_once_with(self.folder/'Resolve',job,verdict)
        self.assertEqual(verify_movie.call_args.args[2],['A','C','E'])
        local.assert_not_called()
        self.assertEqual(list(self.folder.rglob('*.mp4')),[self.out])
        self.assertEqual(self.out.read_bytes(),b'combined')
        self.assertFalse((self.folder/'Resolve/D.mov').exists())
        info = json.loads((self.folder/'result.json').read_text())
        self.assertEqual((info['engine'],info['connection'],info['choices']),('Resolve','started',['A','C','E']))
        self.assertEqual(info['manualMovie'],name)
        from urllib.parse import unquote
        url = report.movie_link(info)
        self.assertEqual(unquote(url),'../'+name)
        self.assertFalse(any(mark in url for mark in '#"?& '))

    def test_no_manual_path_or_url_in_the_report(self):
        for name in ['../other.mp4','/tmp/other.mp4','https://foo/a.mp4','file.html','',123]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                report.movie_link(dict(manualMovie=name))
        self.assertEqual(report.movie_link({}),'AquaLens.mp4')

    def test_manual_quiet_session_and_access_denied_have_a_local_explanation(self):
        with patch.object(finish,'workspace',nullcontext), \
                patch.object(finish,'call',side_effect=RuntimeError('Accessibility permission unavailable')) as connect, \
                patch.object(media,'prepare',side_effect=OSError('low disk')), \
                patch.object(finish,'render') as native, patch.object(media,'verify'):
            finish.automatic(*self.args,launch=False,manual_movie='Риф.mp4')
        connect.assert_called_once_with(self.folder/'Resolve',[dict(tool='connect',args=dict(launch=False))],145)
        info = json.loads((self.folder/'result.json').read_text())
        self.assertIn('Универсальный доступ',info['explanation'])
        self.assertEqual(info['engine'],'AquaLens')
        self.assertNotIn('choices',info)
        native.assert_called_once()

    def test_no_resolve_or_mixer_when_colour_disabled_in_a_saved_plan(self):
        with patch.object(finish,'workspace') as workspace, patch.object(media,'prepare') as prepare, \
                patch.object(finish,'render') as native, patch.object(media,'verify'):
            finish.automatic(self.inputs,dict(sound=True,grade=False),[self.shot],self.out,'trim',
                             launch=True,manual_movie='Риф.mp4')
        workspace.assert_not_called()
        prepare.assert_not_called()
        native.assert_called_once()
        info = json.loads((self.folder/'result.json').read_text())
        self.assertEqual(info['engine'],'AquaLens')
        self.assertIn('выключена',info['explanation'])

    def test_report_tracks_the_final_engine_without_revealing_console_text(self):
        info = dict(engine='AquaLens', mixer='local', project='AquaLens',
                    fallback='No foreground fallback in AquaLens')
        msg = report.summary(info, ['A','C','A'])
        self.assertIn('в фоне', msg)
        self.assertIn('Основа × 2', msg)
        self.assertIn('Слой × 1', msg)
        self.assertNotIn('Контраст', msg)
        info['fallback'] = '<script>/private/path</script>'
        self.assertNotIn('/private', report.summary(info, ['A']))
        del info['fallback']
        self.assertNotIn('недоступен', report.summary(info, ['A']))
        msg = report.summary(dict(engine='Resolve'), ['E'])
        self.assertIn('DaVinci Resolve', msg)
        self.assertIn('Контраст × 1', msg)

    def test_applies_local_mix_without_accessible_console(self):
        def choose(folder,job,movie,codec):
            movie.write_bytes(b'ok')
            return dict(choices=['C'],verification=dict(samples=3,meanRGB8=2.,maxFrameMeanRGB8=3.))
        with patch.object(media,'prepare',return_value=dict(run='1234567890',clips=[{'zoom':1.023}])), \
                patch.object(offline,'finish',side_effect=choose), patch.object(finish,'render') as native:
            finish.automatic(*self.args)
        native.assert_not_called()
        self.assertEqual(self.out.read_bytes(),b'ok')
        data = json.loads((self.folder/'result.json').read_text())
        self.assertEqual((data['engine'],data['mixer'],data['choices']),('AquaLens','local',['C']))
        self.assertEqual(data['cuts'][0]['zoom'],1.023)
        self.assertEqual(data['verification']['samples'],3)
        self.assertFalse(data['sound'])

    def test_export_verification_requires_selected_colour_across_cuts_before_fade(self):
        row = dict(frames=60,samples=[10,30,50])
        job = dict(clips=[row,row],fade=20)
        def picture(_,key,index,n,*,motion=False):
            self.assertEqual(key,('A','C')[index])
            return Image.new('RGB',review.SIZE,(50+index*120,n*40,190 if motion else 100))
        frames = np.stack([np.asarray(picture(None,k,i,n)) for i,k in enumerate('AC')
                           for n in range(3-i)])
        with patch.object(review,'proof',side_effect=picture), \
                patch.object(review.subprocess,'check_output') as proc:
            proc.return_value = frames.tobytes()
            good = review.verify_export(self.folder,job,['A','C'],self.out)
            self.assertEqual((good['samples'],good['maxFrameMeanRGB8']),(5,0.))
            self.assertIn("eq(n,90)",str(proc.call_args.args[0]))
            self.assertNotIn("eq(n,110)",str(proc.call_args.args[0]))
            # A problem between the stills is visible only in the control movie.
            # Ignore duplicates, pinned shots and frames inside the fade.
            checks = dict(studio=True,fade=20,clips=[dict(row,keepBase=True),
                                                     dict(row,control=[10,17,50])])
            motion = np.asarray(picture(None,'C',1,1,motion=True))
            seq = np.insert(frames,4,motion,axis=0)
            proc.return_value = seq.tobytes()
            self.assertEqual(review.verify_export(self.folder,checks,['A','C'],self.out)['samples'],6)
            self.assertIn("eq(n,77)",str(proc.call_args.args[0]))
            seq[4] = frames[3]
            proc.return_value = seq.tobytes()
            with self.assertRaisesRegex(ValueError,'плане 2'):
                review.verify_export(self.folder,checks,['A','C'],self.out)
            # Right length, but one frame from the wrong shot.
            frames[3] = frames[0]
            proc.return_value = frames.tobytes()
            with self.assertRaisesRegex(ValueError,'плане 2'):
                review.verify_export(self.folder,job,['A','C'],self.out)
            proc.return_value = frames[:-1].tobytes()
            with self.assertRaises(ValueError):
                review.verify_export(self.folder,job,['A','C'],self.out)

    def test_low_space_falls_back_once_without_altering_plan(self):
        with patch.object(media,'prepare',side_effect=OSError('low disk')), \
                patch.object(finish,'render') as native, patch.object(media,'verify') as check:
            finish.automatic(*self.args)
        native.assert_called_once()
        self.assertEqual(native.call_args.args[:2],(self.inputs,[self.shot]))
        check.assert_called_once_with(self.out,90,False)

    def test_abort_does_not_start_another_render(self):
        with patch.object(media,'prepare',side_effect=SystemExit(143)), \
                patch.object(finish,'render') as backup, self.assertRaises(SystemExit):
            finish.automatic(*self.args)
        backup.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_console_grant_is_limited_to_one_locked_folder_and_launch(self):
        runtime = self.folder/'runtime'
        (runtime/'bin').mkdir(parents=True)
        (runtime/'bin/python').touch()
        reply = SimpleNamespace(returncode=0,stdout=json.dumps(dict(data=dict(pid=72))))
        with patch.object(finish,'RUNTIME',runtime),patch.object(finish.subprocess,'run',return_value=reply) as bridge:
            def allowed(folder):
                finish.call(folder,[dict(tool='archive')],2)
                return '--console' in bridge.call_args.args[0]
            finish.connect(self.folder,True)
            self.assertFalse(allowed(self.folder))
            with finish.workspace():
                finish.connect(self.folder,True)
                self.assertTrue(allowed(self.folder))
                self.assertFalse(allowed(runtime))
                finish.connect(self.folder,False)
                self.assertFalse(allowed(self.folder))
                finish.connect(self.folder,True)
            self.assertFalse(allowed(self.folder))

    def test_only_the_current_process_can_own_the_project(self):
        runtime = self.folder/'runtime'
        (runtime/'bin').mkdir(parents=True)
        (runtime/'bin/python').touch()
        with patch.object(finish,'RUNTIME',runtime), finish.workspace():
            with patch.object(finish,'call') as call:
                result = finish.check_connection(launch=True)
                self.assertFalse(result['connected'] or result['needsAccess'])
                self.assertIn('Другой монтаж',result['message'])
                call.assert_not_called()
            with self.assertRaisesRegex(BlockingIOError, 'already using Resolve'), finish.workspace():
                self.fail('concurrent access')


if __name__ == '__main__':
    unittest.main()
