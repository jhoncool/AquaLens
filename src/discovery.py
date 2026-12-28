"""Обнаружение событий в серии кадров и отбор для общего режиссёрского плана."""
from dataclasses import dataclass
import math

import numpy as np
from PIL import Image

from analyze import LocalReplyError, root
from encounters import MAX_SCENES, encounter_score
from boards import array, choice, grid, integer, rowsheets
from director import audio_level, caption
from reel import box
from proofs import job, render_proofs
from survey import Probe, grade_for_interval, survey, risk

BATCH = 48
MAX_BOARD = MAX_SCENES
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
        focus = choice(row.get('focus'), ('single', 'school', 'reef', 'water'),
                       'school' if kind == 'school' else 'water')
        rect = box(row.get('box')) if focus in ('single', 'school') else []
        events[key] = dict(subject=caption(row.get('subject'), 'Подводная сцена', 48),
                           event=kind, confidence=confidence, score=integer(row.get('score'), 1, 100, 50),
                           focus=focus, box=[round(v*100, 2) for v in rect])
        phase = choice(row.get('phase'), ('entry', 'exit', 'middle'), None)
        if phase and confidence >= 65 and temporal and kind != 'observation':
            events[key]['phase'] = phase
        # Повтор относится к конкретному наблюдению на том же листе.
        duplicate = row.get('repeatOf')
        if type(duplicate) == int and duplicate in windows and duplicate != key:
            events[key]['repeatOf'] = duplicate
    return events or None


def best_ids(samples, events, cap):
    # Сначала оставляем представительство разных записей, затем добираем лучшие события.
    def score(k):
        event = events[k]
        return event['score'] + (20 if event.get('_detail') or event.get('_supported') else 0)
    ordered = sorted(samples, key=score, reverse=True)
    chosen, seen = [], set()
    for k in ordered:
        src = samples[k][0]
        if src not in seen:
            chosen.append(k)
            seen.add(src)
    first = set(chosen)
    chosen.extend(k for k in ordered if k not in first)
    return sorted(chosen[:cap])


def inspect_windows(session, windows):
    limit = min(len(windows), max(8, len(windows)//2, len({w.source for w in windows.values()})))
    rows = [w.row(k) for k, w in windows.items()]
    data = dict(maxEvents=limit, rapid=[k for k, w in windows.items() if risk(w.point) > .95])
    try:
        return session.consult(data, rowsheets(rows), lambda d: validated_events(d, windows))
    except (LocalReplyError, ValueError):
        # При слишком длинном ответе делим только текущую группу. Не запускаем
        # повторное сканирование записей и не подавляем отмену или тайм-аут.
        if len(windows) <= 12:
            raise
        ordered = list(windows.items())
        mid = len(ordered)//2
        session.progress('Повторный выбор небольшими группами')
        return (inspect_windows(session, dict(ordered[:mid])) |
                inspect_windows(session, dict(ordered[mid:])))


def detail_candidates(windows, found, stats):
    """Опорные кадры для проверки незамеченного объекта в полном разрешении пробы."""
    covered = {windows[k].source for k, e in found.items()
               if encounter_score(e, stats[windows[k].source]['_points'], windows[k].point.at)}
    groups = {}
    for key, w in windows.items():
        p = w.point
        if w.source in covered or p.cut or not 8 <= p.color[3] <= 92:
            continue
        spread = p.color[4]-p.color[2]
        if p.sharpness < .13 or spread < 20:
            continue
        near = [a for a in stats[w.source]['_points'] if abs(a.at-p.at) < .6]
        movement = sum(risk(a) for a in near)/max(1, len(near))
        if movement > .95:
            continue
        quality = min(.55, p.sharpness) + min(.30, spread/200) + .15*p.activity - .18*movement
        groups.setdefault(w.source, []).append((quality, key))
    ordered = []
    for group in groups.values():
        best, key = max(group)
        if best < .60:
            continue
        # Несколько ракурсов и последний чёткий кадр перед уходом камеры.
        last = max(k for q, k in group if q >= .40)
        picks = [key]
        for _, k in [(0, last)] + sorted(group, reverse=True):
            if all(abs(windows[k].point.at-windows[i].point.at) >= 1.25 for i in picks):
                picks.append(k)
            if len(picks) == 3:
                break
        ordered.extend((i, -best, k) for i, k in enumerate(picks))
    # A film can contain a tiny school in open water and a close reef
    # encounter. Inspect both even when the reef was found on the first pass.
    marked = sorted((key for key,w in windows.items() if w.point.detail and not w.point.cut),
                    key=lambda k: -windows[k].point.detail.strength)
    result = {key:0. for key in marked[:6]}
    for i,score,k in sorted(ordered):
        if len(result) >= 12:
            break
        result.setdefault(k,-score if i == 0 else 0.)
    return result


def review_details(inputs, session, stats, windows, found, trim):
    candidates = detail_candidates(windows, found, stats)
    if not candidates:
        return
    session.progress(f'Повторный просмотр деталей · кадров {len(candidates)}')
    jobs = []
    for k in candidates:
        w = windows[k]
        at = w.point.at
        base = dict(amount=.94, warmth=.22, water=.12, contrast=.74, detail=.30, exposure=0.)
        grade = grade_for_interval(stats[w.source]['_points'], at, .1, base)
        shot = dict(source=w.source, start=at, span=.1)
        if w.point.detail:
            grade['faunaPower'] = .85
        probe = job(inputs, shot, [at], [dict(grade, amount=0.), grade])
        if w.point.detail:
            probe['magnify'] = True
        jobs.append(probe)
    with render_proofs(trim, jobs) as frame:
        # На сдвоенной пробе модель может измерить рамку от общей ширины листа.
        # Сетку наносим только на копию. Чистый исходник остаётся слева.
        rows = []
        magnified = any(windows[k].point.detail for k in candidates)
        for i,k in enumerate(candidates):
            w = windows[k]
            raw, view = frame(i,0,0), frame(i,0,1)
            label, detail = 'Original', None
            if mark := w.point.detail:
                width,height = raw.size
                x,y = max(0.,min(.75,mark.x-.125)),max(0.,min(.75,mark.y-.125))
                region = (x*width,y*height,(x+.25)*width,(y+.25)*height)
                raw, detail = raw.crop(region), view.crop(region)
                view.thumbnail((480,480), Image.Resampling.LANCZOS)
                label = 'Detail 4x'
            pictures = [raw,detail or view,grid(view)] if magnified else [raw,grid(view)]
            rows.append((f'ID {k}    V{w.source+1}   {w.point.at:.2f}s    '
                         f'{label}      Rightmost grid, percent',pictures))

    def inspect(keys):
        def validate(d):
            if d.get('events') == []:
                return {}
            return validated_events(d, {k:windows[k] for k in keys})
        selected = [row for k,row in zip(candidates,rows) if k in keys]
        try:
            return session.consult(dict(detailReview=True,ids=list(keys)),
                                   rowsheets(selected,480,270,4),validate)
        except (LocalReplyError,ValueError):
            session.warnings.append('Дополнительная проверка деталей не дала ответа. Сохранён первый отбор.')
            return {}

    confirmed = inspect(candidates)
    # The scout can describe only the largest group on a sheet. Give omitted
    # crops one separate look. Never retry a negative classification.
    missing = [k for k in candidates if windows[k].point.detail and k not in confirmed]
    if missing and len(missing) < len(candidates):
        confirmed.update(inspect(missing))
    for k, event in confirmed.items():
        mark = windows[k].point.detail
        # Visual interest is not identification confidence. A small school
        # can score low for size despite several independent observations.
        supported = bool(mark and mark.strength >= .72 and event['focus'] in ('school','single')
                         and event['confidence'] >= 76 and event['score'] >= 50)
        minimum = 58 if mark and event['confidence'] >= 80 else 66
        if (event['confidence'] >= 68 and (supported or event['score'] >= minimum) and event.get('box')
                and event['focus'] in ('single', 'school')):
            # Два варианта одного кадра не подтверждают действие.
            event['event'] = 'detail' if event['focus'] == 'single' else 'school'
            if mark:
                event['_pattern'] = mark.kind
            if supported:
                event['_supported'] = True
                # A mixed-script species name may have been rejected by
                # caption(). The verified shape and location still count.
                if event['subject'] == 'Подводная сцена':
                    event['subject'] = 'Стая' if event['focus'] == 'school' else 'Объект крупно'
            found[k] = event
    for k, quality in candidates.items():
        if quality < .8:
            continue
        src = windows[k].source
        if any(windows[n].source == src and encounter_score(e, stats[src]['_points'], windows[n].point.at)
               for n, e in found.items()):
            continue
        # При одинаковой фактуре наличие правдоподобного контура важнее ещё
        # одного вида дна. Не делаем из слабой подсказки подтверждённую маску.
        clue = any(windows[n].source == src and e.get('focus') == 'single' and e.get('box')
                   and e['confidence'] >= 55 and abs(windows[n].point.at-windows[k].point.at) <= 1.25
                   for n, e in found.items())
        found[k] = dict(subject='Деталь крупным планом', focus='reef', box=[],
                        event='detail', confidence=0, score=round(quality*70),
                        _detail=quality + (.12 if clue else 0.))


def discover(inputs, session, trim=None):
    session.begin(1)
    stats, windows, samples, events = [], {}, {}, {}
    count, batches = 0, 0

    def inspect():
        nonlocal batches
        batches += 1
        upto = max(w.source for w in windows.values()) + 1
        session.progress(f'Поиск событий · группа {batches} · запись {upto} из {len(inputs)}')
        found = inspect_windows(session, windows)
        if trim is not None and not session.options.get('prompt', '').strip():
            review_details(inputs, session, stats, windows, found, trim)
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
    note = f'Записей {len(inputs)}. Рассмотрено серий {count}, для режиссёра отобрано {len(samples)}.'
    verified = sum(bool(e.get('_supported')) for e in events.values())
    if verified:
        note += f' На увеличениях подтверждено встреч — {verified}.'
    session.finish(note)
    return samples, events, stats
