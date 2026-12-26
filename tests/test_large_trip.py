"""Длинные подборки. Нет обращений к модели, нет пользовательских файлов."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from analyze import LocalReplyError
from boards import Session
from director import caption, collect, fit_frames
from discovery import Window, discover, inspect_windows
from encounters import MAX_SCENES, film_limits, priorities
from finishing import review_batches
from pipeline import direction
from survey import Probe

OPTIONS = dict(prompt='', calm=True, seconds=180)
COLOR = [1, 90, 35, 55, 75, 95, 153, 0, 0]


def trip(n=58):
    samples, events = {}, {}
    stats = [dict(duration=18, _points=[Probe(9, COLOR)], audio=False, dB=None) for _ in range(n)]
    for i in range(n):
        color = ((i % 8)*30, (i//8)*30, 140)
        samples[i+1] = i, 9., Image.new('RGB', (320, 180), color)
        events[i+1] = dict(subject='Эпизод', event='detail', focus='single', box=[20, 20, 60, 80],
                           confidence=90, score=98 if i>=n-2 else 80)
    return stats, samples, events


class LargeTripTests(unittest.TestCase):
    def test_quiet_closeups_grow_with_trip_after_strong_scenes(self):
        stats, samples, events = trip(50)
        for k in range(12, 51):
            events[k].update(subject='Деталь крупным планом', confidence=0, score=63,
                             focus='reef', box=[], _detail=.81 + .003*k)
        wanted = priorities(samples, events, stats, OPTIONS)
        self.assertEqual(set(wanted[:11]),set(range(1,12)))
        self.assertEqual(wanted[11:], [50,49,48,47])
        brief = dict(OPTIONS,prompt='Только стая')
        self.assertEqual(priorities(samples,events,stats,brief),[])
        self.assertFalse(priorities({k:samples[k] for k in range(12,51)},events,stats,OPTIONS))
        for k in range(3,12):
            events[k].update(confidence=0, score=22)
        self.assertEqual(priorities(samples,events,stats,dict(OPTIONS,seconds=22)),[1,2,50])

    def test_auto_grows_for_strong_encounters_including_last_file(self):
        stats, samples, events = trip()
        wanted = priorities(samples, events, stats, OPTIONS)
        self.assertGreater(len(wanted), 30)
        self.assertEqual(set(wanted[:2]), {57, 58})
        seconds, maximum = film_limits(OPTIONS, 58, wanted)
        self.assertTrue(120 <= seconds <= 180)
        self.assertGreater(maximum, 30)
        self.assertLessEqual(maximum, MAX_SCENES)
        plan = direction(stats, samples, events, stats, OPTIONS, dict(cuts=[1, 2], lead=1))
        shots = plan['shots']
        self.assertTrue(30 < len(shots) <= maximum)
        self.assertTrue({56, 57}.issubset({s['source'] for s in shots}))
        self.assertTrue(120*30 <= sum(s['frames'] for s in shots) <= 180*30)
        self.assertTrue(all(s['frames'] >= 3*30 and s['actors'] for s in shots))
        self.assertEqual(sum(bool(s.get('lead')) for s in shots), 1)
        self.assertTrue(film_limits(OPTIONS, 6, wanted[:6])[0] <= 45)

    def test_do_not_pad_repeats_or_override_the_brief(self):
        stats, samples, events = trip()
        for i in range(4, 59):
            events[i]['confidence'] = 18
        wanted = priorities(samples, events, stats, OPTIONS)
        self.assertEqual(len(wanted), 3)
        self.assertLessEqual(film_limits(OPTIONS, 58, wanted)[0], 45)
        blank = direction(stats, samples, events, stats, OPTIONS, dict(cuts=[1]))
        self.assertEqual(len(blank['shots']), 3)
        custom = direction(stats, samples, events, stats, dict(OPTIONS, prompt='Только вторая запись'),
                           dict(cuts=[2]))
        self.assertEqual([s['source'] for s in custom['shots']], [1])
        stats, samples, events = trip()
        for i in range(2, 59):
            samples[i] = (i-1, 9., samples[1][2].copy())
        self.assertFalse(priorities(samples, events, stats, OPTIONS))

    def test_related_views_and_school_do_not_fill_the_film(self):
        stats, samples, events = trip(12)
        for k in range(1, 6):
            events[k]['repeatOf'] = k+1 if k < 5 else 1
        for k in range(6, 10):
            events[k]['focus'] = 'school'
            samples[k] = (k-1, 9., Image.new('RGB', (320,180), (20,100,135+k*5)))
        wanted = priorities(samples, events, stats, OPTIONS)
        self.assertEqual(len(set(range(1,6)) & set(wanted)), 1)
        self.assertEqual(len(set(range(6,10)) & set(wanted)), 1)
        self.assertTrue({11,12}.issubset(wanted))

    def test_director_repeats_across_files_respect_author_and_lead(self):
        stats, samples, events = trip(30)
        for k in range(1, 9):
            events[k]['focus'] = 'school'
            samples[k] = (k-1, 9., Image.new('RGB', (320,180), (20,100,140+k)))
        for k in range(10, 15):
            events[k]['repeatOf'] = 9
        reply = dict(cuts=list(samples), lead=5)
        result = direction(stats, samples, events, stats, OPTIONS, reply)
        ids = [s['source']+1 for s in result['shots']]
        self.assertIn(5, ids)
        self.assertLessEqual(len(set(range(1, 9)) & set(ids)), 2)
        self.assertEqual(len(set(range(9, 15)) & set(ids)), 1)
        manual = direction(stats, samples, events, stats, dict(OPTIONS, prompt='Все ракурсы'), reply)
        self.assertEqual(len(manual['shots']), 30)

    def test_mixed_lengths_cannot_starve_a_late_encounter(self):
        for n in (20, 58):
            stats, samples, events = trip(n)
            wanted = priorities(samples, events, stats, OPTIONS)
            seconds, maximum = film_limits(OPTIONS, n, wanted)
            cuts = [dict(id=k, seconds=15 if k % 2 else 2, kind='video', focus='single')
                    for k in samples]
            plan = direction(stats, samples, events, stats, OPTIONS, dict(cuts=cuts, lead=n))
            selected = [s['source']+1 for s in plan['shots']]
            self.assertTrue(set(wanted).issubset(selected))
            self.assertEqual(len(selected), maximum)
            self.assertEqual(selected[-2:], [n-1, n])
            self.assertEqual(sum(s['frames'] for s in plan['shots']), seconds*30)
            self.assertTrue(all(s['frames'] >= 60 for s in plan['shots']))

    def test_frame_budget_respects_short_sources_and_stills(self):
        rows = [dict(photo=p, frames=n) for p, n in [(False, 48), (True, 90), (False, 360)]]
        fit_frames(rows, 138)
        self.assertEqual([r['frames'] for r in rows], [48, 30, 60])
        fit_frames(rows, 300)
        self.assertEqual([r['frames'] for r in rows], [48, 30, 60])

    def test_time_cap_is_always_respected(self):
        stats, samples, events = trip()
        for limit in (5, 8, 16, 30, 59, 90, 120, 150, 180):
            opts = dict(OPTIONS, seconds=limit)
            plan = direction(stats, samples, events, stats, opts, dict(cuts=list(samples), lead=1))
            self.assertLessEqual(sum(s['frames'] for s in plan['shots']), limit*30)

    def test_scout_keeps_a_candidate_from_every_source(self):
        stats, samples, _ = trip()
        files = [dict(path=str(i), duration=12., audio=False) for i in range(58)]
        def probe(ff, path, duration, count, calm, sequences=None):
            frame = samples[int(path)+1][2]
            pts = [Probe(i+.5, COLOR) for i in range(count)]
            if sequences is not None:
                sequences.extend([[(p.at, frame)]*3 for p in pts])
            return pts, [(p, frame) for p in pts]
        with patch('discovery.survey', side_effect=probe), patch('boards.report'):
            session = Session(OPTIONS)
            seen = []
            def reply(data, sheets, validate):
                seen.append(len(list(sheets)))
                # В каждой группе исследователь отмечает только один момент.
                return validate(dict(events=[dict(id=1+(len(seen)-1)*48, score=90)]))
            session.consult = reply
            candidates, _, _ = discover(files, session)
            self.assertEqual(len(seen), 5)
            self.assertEqual({s[0] for s in candidates.values()}, set(range(58)))
            self.assertLessEqual(len(candidates), MAX_SCENES)
        with patch('director.survey', side_effect=probe), patch('director.report'):
            quick, _ = collect(files)
            self.assertEqual({s[0] for s in quick.values()}, set(range(58)))
            self.assertLessEqual(len(quick), MAX_SCENES)

    def test_large_scout_failure_retries_only_its_group(self):
        image = Image.new('RGB', (320, 180), 'navy')
        windows = {i:Window(0, Probe(2, COLOR), [(2, image)]*3) for i in range(49, 97)}
        session = Session(OPTIONS)
        with patch.object(session, 'consult', side_effect=[LocalReplyError(), {49:{}}, {96:{}}]) as ask:
            self.assertEqual(set(inspect_windows(session, windows)), {49, 96})
            self.assertEqual(ask.call_count, 3)
        with patch.object(session, 'consult', side_effect=SystemExit), self.assertRaises(SystemExit):
            inspect_windows(session, windows)

    def test_partial_review_retains_other_batches_and_reports_the_gap(self):
        n = 34
        allowed = {i:['keep'] for i in range(1, n+1)}
        rows = [(str(i), [Image.new('RGB', (16, 9))]) for i in allowed]
        data = [dict(id=i) for i in allowed]
        session = Session(OPTIONS)
        session.begin(5)
        replies = [({1:dict(action='keep')}, 'Первая'), ValueError(), ({34:dict(action='keep')}, 'Третья')]
        with patch.object(session, 'consult', side_effect=replies):
            found, notes = review_batches(session, rows, data, 'fixes', allowed)
        self.assertEqual(set(found), {1, 34})
        self.assertEqual(notes, 'Первая Третья')
        self.assertEqual(session.reviewed, 18)
        self.assertEqual(len(session.warnings), 1)
        self.assertIn('17–32', session.warnings[0])
        session.begin(4)
        with patch.object(session, 'consult', side_effect=LocalReplyError()), self.assertRaises(LocalReplyError):
            review_batches(session, rows, data, 'edits', allowed)

    def test_never_swallow_cancellation_timeout_or_explicit_request(self):
        session = Session(OPTIONS)
        session.begin(3)
        for error in (SystemExit, TimeoutError):
            with patch.object(session, 'consult', side_effect=error()), self.assertRaises(error):
                session.review({}, [], dict, 1, 8, 20)
        with patch.object(session, 'consult', side_effect=ValueError()), self.assertRaises(ValueError):
            session.review({}, [], dict, 1, 4, 4)
        session = Session(dict(OPTIONS, prompt='Только кадры у рифа'))
        session.begin(3)
        with patch.object(session, 'consult', side_effect=ValueError()), self.assertRaises(ValueError):
            session.review({}, [], dict, 1, 8, 20)

    def test_report_labels_end_at_a_word_boundary(self):
        self.assertEqual(caption('Пятнистая рыба над грунтом', '', 17), 'Пятнистая рыба…')
        self.assertEqual(caption('Пятнистая рыба', '', 14), 'Пятнистая рыба')
        self.assertLessEqual(len(caption('Длинноносая', '', 7)), 7)

    def test_reviews_overlap_only_for_context(self):
        n = 43
        allowed = {i:['keep'] for i in range(1, n+1)}
        rows = [(str(i), [Image.new('RGB', (16,9))]) for i in allowed]
        data = [dict(id=i) for i in allowed]
        calls = []
        session = Session(OPTIONS)
        def answer(payload, sheets, validate):
            ids = [row['id'] for row in payload['shots']]
            calls.append((ids[0], ids[-1]))
            return validate(dict(edits=[dict(id=i, action='keep', part=len(calls)) for i in ids]))
        session.consult = answer
        result, _ = review_batches(session, rows, data, 'edits', allowed)
        self.assertEqual(calls, [(1, 17), (16, 33), (32, 43)])
        self.assertEqual(set(result), set(allowed))
        self.assertEqual([result[i]['part'] for i in (16, 17, 32, 33)], [1, 2, 2, 3])


if __name__ == '__main__':
    unittest.main()
