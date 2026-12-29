"""Ритм автоматического фильма. Модель выбирает события, планировщик — границы."""
from collections import defaultdict

from encounters import rapid_window, repeat_family
from survey import risk

ACTION = {'feeding', 'interaction', 'hunt', 'passing', 'turn', 'appearance'}


def duration(event, *, lead=False, solo=False, closing=False):
    """Ориентир в секундах до проверки доступного непрерывного интервала."""
    kind = event['event']
    if kind in ('feeding', 'interaction', 'hunt'):
        seconds = 9.5
    elif kind in ACTION or kind == 'school':
        seconds = 7.5
    elif kind == 'detail':
        seconds = 6. if event.get('focus') == 'single' else 4.5
    elif event.get('focus') == 'single':
        seconds = 6.8
    else:
        seconds = 5.5
    if event['confidence'] < 65:
        seconds = 3.2
    elif solo or lead:
        seconds += 2.
    elif closing:
        seconds += 1.5
    return seconds


def sequence(rows, samples, events, stats, lead, calm):
    """Не повторяем один ракурс. Сохраняем порядок режиссёра между записями."""
    def quality(row):
        k = row['id']
        src, at, _ = samples[k]
        ev = events[k]
        shaky = calm and rapid_window(stats[src]['_points'], at)
        return ev['score'] + .25*ev['confidence'] - 18*shaky

    # Внутри каждой записи время движется только вперёд. Меняем содержимое
    # её позиций, чтобы сохранить перебивки из других источников.
    groups = defaultdict(list)
    for row in sorted(rows, key=lambda r: samples[r['id']][1], reverse=True):
        groups[samples[row['id']][0]].append(row)
    rows = [groups[samples[r['id']][0]].pop() for r in rows]
    if type(lead) != int or not any(r['id'] == lead for r in rows):
        lead = max(rows, key=quality)['id']
    # Исправляем явно слабое начало. Не переносим развязку из середины дубля.
    first = {}
    for i, row in enumerate(rows):
        first.setdefault(samples[row['id']][0], i)
    best = max(first.values(), key=lambda i: quality(rows[i]))
    if quality(rows[best]) > quality(rows[0]) + 18:
        rows.insert(0, rows.pop(best))
    return rows, lead


def tail_room(shot):
    end = shot['start'] + shot['span']
    return end - max(shot['center'], shot.get('_motion', (0., 0.))[1])


def settled_ending(shots, stats):
    """Если действие упирается в резкую панораму, завершаем другой встречей."""
    last = shots[-1]
    if len(shots) < 3 or tail_room(last) >= 1.5 or '_motion' not in last:
        return None
    end = last['start'] + last['span']
    edge = [p for p in stats[last['source']]['_points'] if end-.5 <= p.at <= end+.5]
    if not any(b.at-a.at <= .4 and min(risk(a), risk(b)) > 1.2 for a, b in zip(edge, edge[1:])):
        return None
    # Оставляем вступление и главную сцену на месте, а время внутри
    # каждого дубля по-прежнему должно идти только вперёд.
    seen = {last['source']}
    for i in range(len(shots)-2, 0, -1):
        s = shots[i]
        if s['source'] in seen:
            continue
        seen.add(s['source'])
        if (s.get('lead') or not s['actors'] or s['focus'] != 'single'
                or s['confidence'] < 70 or tail_room(s) < 1.5 or s['span'] < 4):
            continue
        end = s['start'] + s['span']
        tail = [p for p in stats[s['source']]['_points'] if end-1 <= p.at < end]
        if len(tail) >= 3 and max(map(risk, tail)) < .6:
            return i
    return None


def motion_run(points, at):
    """Локальное движение должно продолжаться по обе стороны опоры без панорамы."""
    # Не достраиваем поведение по одному всплеску или через смену сцены.
    nearby = [p for p in points if abs(p.at-at) <= 13]
    active = [p for p in nearby if p.activity >= .32 and risk(p) < .8]
    if not active:
        return None
    pivot = min(range(len(active)), key=lambda i: abs(active[i].at-at))
    if abs(active[pivot].at-at) > .5:
        return None
    left = right = pivot
    while left and active[left].at-active[left-1].at <= .65:
        left -= 1
    while right+1 < len(active) and active[right+1].at-active[right].at <= .65:
        right += 1
    a, b = active[left].at, active[right].at
    if not 2 <= b-a <= 12 or any(risk(p) >= .8 for p in nearby if min(a, at) <= p.at <= max(b, at)):
        return None
    return a, b


def school_run(key, events, samples, points):
    """Сохраняем переход от общего вида стаи к подтверждённой детали."""
    current = events[key]
    if current.get('focus') != 'school' or current['event'] != 'school':
        return None
    src, at, _ = samples[key]
    pattern = current.get('_pattern')
    for k,(other,t,_) in samples.items():
        event = events[k]
        if (other != src or not .5 < abs(at-t) <= 4.5 or event['event'] != 'school'
                or event.get('focus') != 'school' or min(current['confidence'],event['confidence']) < 68
                or not (current.get('_supported') or event.get('_supported'))):
            continue
        kind = pattern or event.get('_pattern')
        if not kind or event.get('_pattern',kind) != kind:
            continue
        a,b = sorted((at,t))
        span = [p for p in points if a <= p.at <= b]
        if len(span) < 4 or any(p.cut for p in span):
            continue
        seen = sum(1 for p in span if p.detail and p.detail.kind == kind and p.detail.strength > .22)
        if seen >= .75*len(span) and sum(risk(p) > .95 for p in span) < .35*len(span):
            return a,b
    return None


def action_run(key, events, samples, points):
    """Середина проплыва может быть размечена как спокойное наблюдение."""
    src, at, _ = samples[key]
    family = repeat_family(events, key)
    related = [(t, events[k]) for k, (v, t, _) in samples.items()
               if v == src and abs(t-at) <= 12 and events[k]['confidence'] >= 65
               and family & repeat_family(events, k)]
    measured = motion_run(points, at)
    if not any(ev['event'] in ACTION or ev['event'] == 'school' for _, ev in related):
        event = events[key]
        return measured if event.get('focus') == 'single' and event['confidence'] >= 70 else None
    entries = [t for t, ev in related if ev.get('phase') == 'entry' and t <= at]
    exits = [t for t, ev in related if ev.get('phase') == 'exit' and t >= at]
    if not entries or not exits:
        return measured
    a, b = max(entries), min(exits)
    if measured:
        a, b = min(a, measured[0]), max(b, measured[1])
    if b-a > 12 or any(risk(p) >= .8 for p in points if a <= p.at <= b):
        return measured
    return a, b


def quiet_view(points, at):
    """Не сокращаем план по одной неподвижной пробе или при плавном ведении камеры."""
    near = [p for p in points if abs(p.at-at) <= 1.5]
    return (len(near) >= 5 and all(p.movement < .04 and p.change < .04 and not p.cut for p in near)
            and sum(p.activity for p in near)/len(near) < .18)


def pace(rows, events, lead, samples, stats):
    result, runs = [], {}
    # A wide view and a close detail can be anchors of the same continuous
    # school. Reserving two full clips would include the empty pan afterwards.
    windows, chosen = {}, {}
    for row in rows:
        key = row['id']
        src = samples[key][0]
        interval = school_run(key,events,samples,stats[src]['_points'])
        if interval:
            windows[key] = (src,interval)
            if key == lead or (src,interval) not in chosen:
                chosen[src,interval] = key
    rows = [row for row in rows if row['id'] not in windows
            or chosen[windows[row['id']]] == row['id']]
    for i, row in enumerate(rows):
        key = row['id']
        event = events[key]
        target = duration(event, lead=key == lead, solo=len(rows) == 1, closing=i == len(rows)-1)
        # Даже если режиссёр прислал всем планам по пять секунд, оставляем
        # время на героя и завершение действия. При одном плане склеек нет.
        requested = row.get('seconds', target)
        floor = min(6., max(3., target*.75)) if len(rows) == 1 else max(3., target*.90)
        length = max(floor, min(target*1.4, requested))
        phase = event.get('phase')
        anchor = {'entry': .30, 'exit': .67}.get(phase, .5)
        if phase is None and event['event'] == 'appearance':
            anchor = .30
        src, at, _ = samples[key]
        points = stats[src]['_points']
        run = windows[key][1] if key in windows else action_run(key, events, samples, points)
        if run:
            if key in windows:
                length = min(length,run[1]-run[0]+2.25)
            runs[key] = run
            # Не обрываем видимый проход на номинальной длительности.
            # Границы исходника, соседние события и бюджет проверяются далее.
            before, after = max(.5, at-run[0]+.5), max(.75, run[1]-at+.75)
            length = max(length, before+after)
            anchor = max(before/length, min(anchor, 1-after/length))
        elif (i == 0 and len(rows) > 1 and event['event'] in ('observation', 'habitat')
              and quiet_view(stats[src]['_points'], at)):
            # Статичное начало затягивает переход к первому действию.
            length = min(length, 3.5)
        result.append(dict(row, seconds=length, kind='video', anchor=anchor,
                           action=key in runs or event['event'] in ACTION or event['event'] == 'school'))
    # В большом обзоре не отдаём всё время одной серии ракурсов.
    groups = defaultdict(list)
    for row in result:
        groups[samples[row['id']][0]].append(row)
    if len(groups) >= 3:
        total = sum(r['seconds'] for r in result)
        for group in groups.values():
            if len(group) == 1:
                continue
            length = sum(r['seconds'] for r in group)
            cap = min(14., max(6., .72*(total-length)))
            if length > cap:
                for row in group:
                    row['seconds'] = max(2., row['seconds']*cap/length)
    return result, runs


def boundaries(points, center, duration, fps):
    """Между пробами точное место склейки неизвестно. Берём её безопасную сторону."""
    low, high = 0., duration
    for i, p in enumerate(points):
        if not p.cut:
            continue
        if p.at <= center:
            low = p.at
        else:
            high = min(duration, p.at, max(center, points[i-1].at) + 1/fps)
            # Если вся сцена представлена одной пробой, безопасный запас
            # оставил бы один кадр. Берём отрезок до следующей склейки.
            if high-low < .1:
                high = min(duration, p.at)
            break
    return low, high
