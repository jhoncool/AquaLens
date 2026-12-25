"""Обнаружение событий в серии кадров и отбор для общего режиссёрского плана."""
from dataclasses import dataclass
import math

import numpy as np
from PIL import Image

from analyze import root
from boards import array, choice, integer, rowsheets
from director import audio_level, caption
from survey import Probe, survey, risk

BATCH = 48
MAX_BOARD = 60
EVENTS = {
    'appearance': 'Появление', 'feeding': 'Кормление', 'hunt': 'Преследование',
    'interaction': 'Взаимодействие', 'passing': 'Проплыв', 'turn': 'Поворот',
    'school': 'Стая', 'habitat': 'Среда', 'detail': 'Деталь', 'observation': 'Наблюдение',
}


@dataclass
class Window:
    source: int
    point: Probe
    frames: list[tuple[float, Image.Image]]

    def row(self, key):
        times = ' / '.join(f'{t:.2f}' for t, _ in self.frames)
        return f'ID {key}    V{self.source+1}    {times} s', [im for _, im in self.frames]

    def supports_motion(self):
        if len(set(t for t, _ in self.frames)) < 3 or self.point.cut:
            return False
        # Дубли кадров с разными PTS тоже не подтверждают действие.
        gray = [np.asarray(im.convert('L').resize((80, 45)), dtype=float)
                for _, im in self.frames]
        return all(abs(a-b).mean() > .8 for a, b in zip(gray, gray[1:]))


def validated_events(reply, windows):
    events = {}
    for row in array(reply.get('events')):
        if not isinstance(row, dict):
            continue
        key = row.get('id')
        if type(key) != int or key not in windows or key in events:
            continue
        kind = choice(row.get('event'), EVENTS, 'observation')
        confidence = integer(row.get('confidence'), 0, 100, 0)
        temporal = kind in ('feeding', 'hunt', 'interaction', 'appearance', 'turn', 'passing')
        threshold = 85 if kind in ('feeding', 'hunt', 'interaction') else 65
        if confidence < threshold or (temporal and not windows[key].supports_motion()):
            kind = 'observation'
        events[key] = dict(subject=caption(row.get('subject'), 'Подводная сцена', 48),
                           event=kind, confidence=confidence, score=integer(row.get('score'), 1, 100, 50))
    return events or None


def best_ids(samples, events, cap):
    # Сначала оставляем представительство разных записей, затем добираем лучшие события.
    ordered = sorted(samples, key=lambda k: -events[k]['score'])
    chosen, seen = [], set()
    for k in ordered:
        src = samples[k][0]
        if src not in seen:
            chosen.append(k)
            seen.add(src)
    first = set(chosen)
    chosen.extend(k for k in ordered if k not in first)
    return sorted(chosen[:cap])


def discover(inputs, session):
    session.begin(1)
    stats, windows, samples, events = [], {}, {}, {}
    count, batches = 0, 0

    def inspect():
        nonlocal batches
        batches += 1
        session.progress(f'Поиск событий · группа {batches}, моментов {len(windows)}')
        limit = min(len(windows), max(8, len(windows)//2, len({w.source for w in windows.values()})))
        rows = [w.row(k) for k, w in windows.items()]
        found = session.consult(dict(maxEvents=limit, rapid=[k for k, w in windows.items()
                                                            if risk(w.point) > .95]),
                                rowsheets(rows), lambda d: validated_events(d, windows))
        # Режиссёр получает и лучший технический кандидат пропущенного файла.
        covered = {windows[k].source for k in found}
        for k, w in sorted(windows.items(), key=lambda v: risk(v[1].point)-v[1].point.sharpness):
            if w.source not in covered:
                found[k] = dict(subject='Обзор', event='observation', confidence=0, score=30)
                covered.add(w.source)
        for key, event in found.items():
            w = windows[key]
            samples[key] = w.source, w.point.at, w.frames[1][1]
            events[key] = event
        windows.clear()
        # Не удерживаем в памяти все миниатюры многочасового материала.
        if len(samples) > MAX_BOARD:
            keep = set(best_ids(samples, events, MAX_BOARD))
            for key in set(samples)-keep:
                del samples[key], events[key]

    for idx, item in enumerate(inputs):
        session.progress(f'Исходник {idx+1} из {len(inputs)}')
        duration, sequences = item['duration'], []
        n = min(144, max(3, math.ceil(min(duration, 120)/3.4 + max(0, duration-120)/9)))
        points, picks = survey(root/'video/bin/ffmpeg', item['path'], duration, n,
                               session.options.get('calm', True), sequences=sequences)
        stats.append(dict(V=idx+1, duration=round(duration, 3), dB=audio_level(item), _points=points))
        for (point, _), frames in zip(picks, sequences):
            count += 1
            windows[count] = Window(idx, point, frames)
            if len(windows) == BATCH:
                inspect()
    if windows:
        inspect()
    if not samples:
        raise ValueError('Нет кадров для выбора сюжета')
    session.finish(f'Записей {len(inputs)}. Рассмотрено серий {count}, для режиссёра отобрано {len(samples)}.')
    return samples, events, stats
