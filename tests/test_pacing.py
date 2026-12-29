"""Компактные ответы Qwen, монтаж по событиям и границы исходников."""
from pathlib import Path
from http.client import IncompleteRead
import sys
import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from analyze import LocalReplyError
from boards import Session
from colorist import verify_label
from discovery import validated_events, Window
from finishing import edges, review_offsets
from pacing import motion_run, pace, school_run, settled_ending
from subjects import Detail
from omlx_session import MODEL, local_server, complete
from pipeline import direction, prune_unconfirmed, story
from survey import Probe

COLOR = [70, 0, 25, 50, 75, 50, 125, 0, 0]
OPTS = dict(calm=True, prompt='', seconds=180)


class RhythmTests(unittest.TestCase):
    def setUp(self):
        self.inputs = [dict(duration=45., audio=True)]
        self.stats = [dict(duration=45., dB=-28, _points=[Probe(i/4, COLOR) for i in range(180)])]
        self.samples = {i:(0, t, Image.new('RGB', (64,36), (45*i,100,140)))
                        for i,t in enumerate([5.,15.,25.,35.],1)}
        self.events = {i:dict(subject=name, event=kind, focus=focus, score=84, confidence=90,
                              box=[10,25,50,65] if focus == 'single' else [])
                       for i,(name,kind,focus) in enumerate([
                           ('Склон','habitat','water'),('Коралл','detail','reef'),
                           ('Рыба','appearance','single'),('Пара','interaction','single')],1)}

    def make(self, cuts, lead=4, **kwargs):
        return direction(self.inputs, self.samples, self.events, self.stats,
                         dict(OPTS, **kwargs), dict(cuts=cuts, lead=lead))

    def test_long_take_recovers_distinct_beats_and_orders_them(self):
        plan = self.make([4,1])
        shots = plan['shots']
        self.assertEqual([s['center'] for s in shots], [5,15,25,35])
        self.assertLess(shots[1]['span'], shots[2]['span'])
        self.assertLess(shots[2]['span'], shots[3]['span'])
        self.assertLess(shots[2]['center']-shots[2]['start'], shots[2]['span']*.35)
        self.assertTrue(shots[3]['lead'])
        self.assertTrue(plan['sound'])
        self.assertTrue(all(a['start']+a['span'] <= b['start'] for a,b in zip(shots, shots[1:])))

    def test_single_take_repeat_is_one_moving_shot(self):
        for k in (1,2,3):
            self.events[k] = dict(self.events[4], repeatOf=4)
        film = self.make([1,2,3,dict(id=4,kind='photo')])
        shot, = film['shots']
        self.assertFalse(shot['photo'])
        self.assertTrue(shot['lead'])
        self.assertGreater(shot['span'],7)
        with patch('boards.ask', side_effect=LocalReplyError()):
            session = Session(OPTS)
            plan = story(self.inputs, session, self.samples, self.events, self.stats)
            self.assertEqual(len(plan['shots']),1)
            self.assertEqual(len(session.warnings),1)

    def test_story_uses_compact_ids_and_skips_unusable_answers(self):
        def consult(data, sheets, validate):
            self.assertTrue(data['compact'])
            self.assertEqual(len(data['notes']), 4)
            self.assertIsNone(validate(dict(cuts=[False,True,99,{},dict(id=1,seconds=-2)])))
            return validate(dict(cuts=[dict(id=2),2,4], lead=4))
        with patch.object(Session,'consult',side_effect=consult):
            plan = story(self.inputs, Session(OPTS), self.samples, self.events, self.stats)
            self.assertEqual(len(plan['shots']),4)

    def test_explicit_photos_and_timing_survive(self):
        shot, = self.make([dict(id=2,kind='photo',seconds=2.8)],prompt='Фото коралла')['shots']
        self.assertTrue(shot['photo'])
        self.assertEqual(shot['frames'],84)
        self.assertLessEqual(shot['span'],.15)

    def test_unconfirmed_detail_does_not_repeat_an_adjacent_reef(self):
        detail = dict(focus='reef', actors=[], source=1, confidence=0, title='Деталь')
        reef = dict(detail, source=2, confidence=81, title='Риф')
        hero = dict(reef, actors=[dict(name='Рыба')], focus='single', title='Рыба')
        for brief, middle, removed in [
            ('', detail, True), ('Покажи дно', detail, False),
            ('', dict(detail, lead=True), False), ('', hero, False),
        ]:
            plan = dict(shots=[hero, middle, reef])
            session = Session(dict(OPTS, prompt=brief))
            prune_unconfirmed(plan, {1}, session, [])
            self.assertEqual(len(plan['shots']), 2 if removed else 3)
            self.assertEqual(bool(session.warnings), removed)

    def test_unconfirmed_observation_needs_a_steady_interval(self):
        shot = dict(focus='single', actors=[dict(name='Силуэт')], source=0, confidence=80,
                    start=5., span=4.8, title='Силуэт', event='Наблюдение')
        points = self.stats[0]['_points']
        for p in points:
            p.movement = .4 if 6 < p.at < 8 else 0
        for calm, uncertain, lead, event, keep in [
            (True, True, False, 'Наблюдение', False), (False, True, False, 'Наблюдение', True),
            (True, False, False, 'Наблюдение', True), (True, True, True, 'Наблюдение', True),
            (True, True, False, 'Проплыв', True),
        ]:
            plan = dict(shots=[shot,dict(shot, lead=lead, event=event),shot])
            session = Session(dict(OPTS, calm=calm))
            prune_unconfirmed(plan, {0,1,2} if uncertain else set(), session, self.stats)
            self.assertEqual(len(plan['shots']), 3 if keep else 2)

    def test_only_unconfirmed_short_cutaway_between_encounters_is_removed(self):
        detail = dict(source=0, start=0., span=2.8, focus='reef', actors=[],
                      confidence=0, title='Деталь', event='Деталь')
        animal = dict(detail, focus='single', confidence=80, actors=[dict(name='Рыба')])
        for middle, candidates, prompt, remove in [
            (detail, {1}, '', True), (detail, set(), '', False),
            (detail, {1}, 'Покажи риф', False), (dict(detail, span=4.), {1}, '', False),
            (dict(detail, confidence=73), {1}, '', False), (animal, {1}, '', False),
        ]:
            session = Session(dict(OPTS, prompt=prompt))
            plan = dict(shots=[animal, middle, animal])
            prune_unconfirmed(plan, candidates, session, self.stats)
            self.assertEqual(len(plan['shots']), 2 if remove else 3)

    def test_calm_ending_needs_a_real_camera_swing_and_a_spare_closeup(self):
        hero = dict(source=0, start=0., span=7., center=4., confidence=88,
                    focus='single', actors=[dict(name='Рыба')])
        last = dict(hero, source=1, _motion=(2., 6.75))
        stats = self.stats + [dict(_points=[Probe(i/4, COLOR) for i in range(40)])]
        shots = [dict(hero, lead=True), hero, last]
        points = stats[1]['_points']
        points[28].movement = .5
        self.assertIsNone(settled_ending(shots, stats))
        points[29].movement = .5
        self.assertEqual(settled_ending(shots, stats), 1)
        for change in [dict(source=1), dict(lead=True), dict(actors=[]),
                       dict(_motion=(1., 6.8)), dict(confidence=60)]:
            self.assertIsNone(settled_ending([shots[0], dict(hero, **change), last], stats))
        self.assertIsNone(settled_ending(shots[:2]+[dict(last, _motion=(1., 5.))], stats))
        self.assertIsNone(settled_ending(shots[:2]+[dict(hero, lead=True), last], stats))
        self.stats[0]['_points'][26].movement = .5
        self.assertIsNone(settled_ending(shots, stats))

    def test_ending_reorders_only_automatic_calm_shots_without_an_exit(self):
        stats = [dict(duration=10., audio=True, dB=-28, _points=[Probe(i/4, COLOR) for i in range(40)])
                 for _ in range(3)]
        for p in stats[-1]['_points']:
            p.activity = .7 if 2 <= p.at < 8 else 0
            p.movement = .4 if p.at >= 8 else 0
        samples = {i:(i-1, t, self.samples[i][2]) for i, t in enumerate((4., 4., 6.5), 1)}
        events = {k:dict(self.events[3], event='observation', subject=name)
                  for k, name in enumerate(('Скат', 'Мурена', 'Черепаха'), 1)}
        reply = dict(lead=1, cuts=[dict(id=k, seconds=8) for k in samples])
        for brief, calm, phase, order in [
            ('', True, None, [0, 2, 1]), ('', False, None, [0, 1, 2]),
            ('По порядку', True, None, [0, 1, 2]), ('', True, 'exit', [0, 1, 2]),
        ]:
            events[3]['phase'] = phase
            plan = direction(stats, samples, events, stats, dict(OPTS, prompt=brief, calm=calm), reply)
            self.assertEqual([s['source'] for s in plan['shots']], order)
            self.assertEqual(plan['ending'], 'cut' if phase else 'fade')
            self.assertTrue(plan['summary'].endswith(plan['shots'][-1]['title']))

    def test_colorist_noun_replaces_speculative_species(self):
        shot = dict(focus='single', habitat='reef', title='Рыба-попугай', subject='Рыба-попугай',
                    actors=[dict(name='Рыба у дна')])
        note = dict(actors=[dict(visible=True, confidence=86)])
        for invalid in ('', 'fish', 'Две рыбы', None, []):
            verify_label(shot, dict(note, noun=invalid))
            self.assertEqual(shot['title'], 'Рыба-попугай')
        verify_label(shot, dict(note, noun='Рыба'))
        self.assertEqual(shot['title'], 'Рыба у рифа')
        self.assertEqual(shot['actors'][0]['name'], 'Рыба')

    def test_colorist_compact_name_without_noun_is_sufficient(self):
        shot = dict(focus='single', habitat='reef', title='Рыба-бабочка', subject='Рыба-бабочка',
                    actors=[dict(name='Рыба среди кораллов')])
        note = dict(actors=[dict(visible=True, confidence=80, name='Рыба среди кораллов')])
        verify_label(shot, note)
        self.assertEqual(shot['title'], 'Рыба у рифа')
        self.assertEqual(shot['actors'][0]['name'], 'Рыба')

    def test_quiet_opening_is_short_only_when_another_beat_follows(self):
        film = self.make([dict(id=1,seconds=6),4],lead=1)
        self.assertEqual(film['shots'][0]['span'],3.5)
        manual = self.make([dict(id=1,seconds=6),4],lead=1,prompt='Длинное вступление')
        self.assertEqual(manual['shots'][0]['span'],6.)
        self.samples = {1:self.samples[1]}
        self.events = {1:self.events[1]}
        self.assertEqual(self.make([1],lead=1)['shots'][0]['span'],7.5)

    def test_equal_model_times_leave_room_for_moving_opening_lead_and_ending(self):
        self.events[1].update(event='school', focus='school')
        self.events[2].update(focus='single')
        for k in (3, 4):
            self.events[k].update(event='observation')
        cuts = [dict(id=k, seconds=5) for k in self.samples]
        shots = self.make(cuts, lead=2)['shots']
        opening, lead, middle, closing = [s['span'] for s in shots]
        self.assertGreater(opening, 6)
        self.assertGreater(lead, 7)
        self.assertGreater(middle, 6)
        self.assertGreater(closing, middle+1)
        manual = self.make(cuts, lead=2, prompt='По пять секунд на сцену')
        self.assertEqual([s['frames'] for s in manual['shots']], [150]*4)
        short = self.make(cuts, lead=2, seconds=12)
        self.assertLessEqual(sum(s['frames'] for s in short['shots']), 12*30)
        self.assertLessEqual(len(short['shots']), 3)
        self.assertTrue(any(s.get('lead') for s in short['shots']))

    def test_motion_can_outlast_a_closeup_without_an_action_label(self):
        self.events[2].update(focus='single')
        for p in self.stats[0]['_points']:
            if 14 <= p.at <= 23:
                p.activity = .8
        rows = [dict(id=2, seconds=5)]
        takes, runs = pace(rows, self.events, 2, self.samples, self.stats)
        self.assertEqual(runs, {2:(14.,23.)})
        self.assertGreater(takes[0]['seconds'], 10)
        for changes in [dict(focus='reef', confidence=90), dict(focus='single', confidence=45)]:
            self.events[2].update(changes)
            _, runs = pace(rows, self.events, 2, self.samples, self.stats)
            self.assertFalse(runs)

    def test_single_short_recording_not_padded(self):
        self.inputs[0]['duration'] = .8
        self.samples = {1:(0,.4,self.samples[1][2])}
        self.events = {1:self.events[1]}
        plan = self.make([1])
        shot, = plan['shots']
        self.assertEqual(shot['frames'],24)
        self.assertEqual(shot['start'],0.)
        self.assertEqual(plan['ending'],'cut')
        self.samples[1] = (0,0.,self.samples[1][2])
        self.stats[0]['_points'] = [Probe(0.,COLOR), Probe(.5,COLOR,cut=True)]
        shot, = self.make([1])['shots']
        self.assertEqual(shot['frames'],15)

    def test_safe_sides_of_cuts_even_without_calm(self):
        self.stats[0]['_points'][4*33].cut = True
        self.stats[0]['_points'][4*38].cut = True
        self.events[4]['phase'] = 'exit'
        plan = self.make([4],calm=False)
        shot = plan['shots'][-1]
        self.assertGreaterEqual(shot['start'],33)
        self.assertLessEqual(shot['start']+shot['span'],37.75+1/30)
        self.assertEqual(plan['ending'],'cut')

    def test_compact_lead_survives_five_second_limit(self):
        plan = self.make([1,2,3,4],seconds=5)
        self.assertEqual(plan['hero'],'Пара')
        self.assertLessEqual(sum(s['frames'] for s in plan['shots']),150)

    def test_only_temporally_supported_phase_is_accepted(self):
        frames = [(i,self.samples[i][2]) for i in (1,2,3)]
        win = Window(0,Probe(2,COLOR),frames)
        def check(event,phase):
            return validated_events(dict(events=[dict(id=1,confidence=90,event=event,phase=phase)]),
                                    {1:win})[1].get('phase')
        self.assertEqual(check('passing','exit'),'exit')
        self.assertIsNone(check('habitat','entry'))
        self.assertIsNone(check('passing',{}))
        win.frames = frames[:1]*3
        self.assertIsNone(check('passing','entry'))

    def test_fade_cannot_eat_the_last_gesture(self):
        shot = self.make([4])['shots'][-1]
        shot.update(start=30., span=6.6, frames=198, _tailRoom=1.5)
        allowed, _ = edges(shot, [])
        self.assertNotIn('tail', allowed)
        self.assertNotIn('both', allowed)
        self.assertIn('head', allowed)

    def test_critic_sees_fade_between_last_clear_frame_and_black(self):
        for n in (18, 36, 90):
            for fade in (6, 9):
                offsets = review_offsets(n, fade)
                self.assertEqual(len(set(offsets)), 7)
                self.assertEqual(offsets[0], 0)
                self.assertEqual(offsets[-1], n-1)
                self.assertAlmostEqual(offsets[-2], n-1-fade/2, delta=.51)

    def test_steady_selection_keeps_a_later_confirmed_detail_of_the_school(self):
        marks = self.stats[0]['_points']
        for p in marks:
            if 5 <= p.at <= 9:
                p.detail = Detail('warm',.84,.42,.51)
                if 7.5 <= p.at < 8.5:
                    p.movement = .51
        self.samples = {k:(0,t,self.samples[k][2]) for k,t in enumerate([5.,8.5],1)}
        school = dict(subject='Стая рыб',focus='school',event='school',score=90,confidence=94,
                      box=[15,20,80,85])
        self.events = {1:school,2:dict(school,_pattern='warm',_supported=True,score=63)}
        self.assertEqual(school_run(1,self.events,self.samples,marks),(5.,8.5))
        plan = self.make([dict(id=1,seconds=3)],lead=1)
        shot, = plan['shots']
        self.assertLess(shot['start'],5.)
        self.assertGreater(shot['start']+shot['span'],8.8)
        self.assertEqual(plan['ending'],'cut')
        self.assertNotIn('protected',shot)
        for lead in [1,2]:
            take, = self.make([1,2],lead=lead)['shots']
            self.assertTrue(take['lead'])
            self.assertEqual(take['center'],self.samples[lead][1])
            self.assertGreater(take['start']+take['span'],8.8)
            self.assertLess(take['start']+take['span'],10.6)
            self.assertLess(take['start'],5.)
        self.events[2]['_pattern'] = 'bars'
        self.assertIsNone(school_run(1,self.events,self.samples,marks))
        self.events[2]['_pattern'] = 'warm'
        marks[25].cut = True
        self.assertIsNone(school_run(1,self.events,self.samples,marks))
        marks[25].cut = False
        for p in marks:
            p.movement = .51
        self.assertIsNone(school_run(1,self.events,self.samples,marks))

    def test_early_anchor_preserves_whole_pass_without_fading_over_it(self):
        points = [Probe(i/4,COLOR,activity=.85 if 4 <= i <= 37 else 0.) for i in range(40)]
        self.stats[0]['_points'] = points
        self.inputs[0]['duration'] = 10.
        self.samples = {1:(0,1.75,self.samples[1][2])}
        self.events = {1:dict(self.events[3],event='passing')}
        plan = self.make([dict(id=1,seconds=5)],lead=1)
        shot, = plan['shots']
        self.assertEqual(plan['ending'],'cut')
        self.assertLess(shot['start'],1.)
        self.assertGreater(shot['start']+shot['span'],9.25)
        for head, tail in edges(shot,points)[0].values():
            self.assertLess(shot['start']+head/30,1.)
            self.assertGreater(shot['start']+shot['span']-tail/30,9.25)
        self.assertLessEqual(self.make([1],seconds=5)['shots'][0]['frames'],150)
        points[18].cut = True
        self.assertIsNone(motion_run(points,1.75))
        points[18].cut = False
        for p in points:
            p.movement = .5
        self.assertIsNone(motion_run(points,1.75))

    def test_static_middle_of_tracked_subject_keeps_verified_entry_and_exit(self):
        self.samples = {k:(0,t,self.samples[k][2]) for k,t in enumerate((1.75,4.75,8.5),1)}
        common = self.events[3]
        self.events = {1:dict(common,phase='entry'),
                       2:dict(common,event='observation',repeatOf=1),
                       3:dict(common,event='passing',phase='exit',repeatOf=1)}
        plan = self.make([2],lead=2)
        shot, = plan['shots']
        self.assertEqual(shot['center'],4.75)
        self.assertLess(shot['start'],1.75)
        self.assertGreater(shot['start']+shot['span'],8.5)
        self.assertEqual(plan['ending'],'cut')
        self.stats[0]['_points'][24].cut = True
        shot, = self.make([2],lead=2)['shots']
        self.assertLess(shot['start']+shot['span'],6.)

    def test_repeated_image_across_small_and_large_boards(self):
        for count in (2,18):
            self.inputs = self.inputs[:1]*count
            self.stats = self.stats[:1]*count
            self.samples = {i:(i-1, 5., self.samples[1][2]) for i in range(1,count+1)}
            self.events = {i:self.events[1] for i in self.samples}
            shot, = self.make(list(self.samples),lead=count)['shots']
            self.assertEqual(shot['source'],count-1)


class ServerTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root/'llm/bin').mkdir(parents=True)
        (self.root/'llm/bin/omlx').touch()
        (self.root/'models'/MODEL).mkdir(parents=True)

    def test_borrowed_server_never_stopped(self):
        with patch('omlx_session.ready',return_value=True), patch('omlx_session.subprocess.Popen') as start:
            with local_server(self.root) as direct:
                self.assertTrue(direct)
            start.assert_not_called()

    def test_cancel_stops_our_server_once(self):
        with patch('omlx_session.ready',side_effect=[False,True]), patch('omlx_session.subprocess.Popen') as start:
            start.return_value.poll.return_value = None
            with self.assertRaises(SystemExit):
                with local_server(self.root) as direct:
                    self.assertTrue(direct)
                    raise SystemExit(143)
            start.return_value.terminate.assert_called_once()
            start.return_value.wait.assert_called_once()

    def test_lost_connection_retries_once_but_timeout_propagates(self):
        response = dict(choices=[dict(message=dict(content='{}'))])
        with patch('omlx_session.ready', return_value=True), patch(
                'omlx_session.request', side_effect=[IncompleteRead(b''), response]) as request:
            self.assertEqual(complete('role','prompt',[],10,self.root),'{}')
            self.assertEqual(request.call_count,2)
        with patch('omlx_session.request', side_effect=TimeoutError) as request:
            with self.assertRaises(TimeoutError):
                complete('role','prompt',[],10,self.root)
            request.assert_called_once()

    def test_direct_transport_has_no_files_or_tools_and_rejects_truncation(self):
        picture = self.root/'private.jpg'
        picture.write_bytes(b'test')
        choice = dict(message=dict(content='{}'),finish_reason='stop')
        with patch('omlx_session.request',return_value=dict(choices=[choice])) as request:
            self.assertEqual(complete('role','prompt',[picture],10,self.root),'{}')
            data = request.call_args.args[2]
            self.assertNotIn('private.jpg',str(data))
            self.assertIn('data:image/jpeg;base64,',str(data))
            self.assertFalse(data['chat_template_kwargs']['enable_thinking'])
            self.assertNotIn('tools',data)
            choice['finish_reason'] = 'length'
            with self.assertRaises(ValueError):
                complete('role','prompt',[picture],10,self.root)


if __name__ == '__main__':
    unittest.main()
