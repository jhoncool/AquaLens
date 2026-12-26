"""Отбор разных встреч для автоматического фильма. Вид животного не используется."""
import math

import numpy as np

from reel import box
from survey import risk


# До 45 секунд на небольшую подборку, до трёх минут на большую поездку.
# Технический предел совпадает с раскадровкой, проверкой плана и рендером проб.
MAX_SCENES = 60


def film_limits(options, sources, wanted=None):
    """Верхние границы, а не задание заполнить фильм до последней секунды."""
    seconds = max(5, min(180, int(options['seconds'])))
    if options.get('prompt', '').strip():
        return seconds, min(MAX_SCENES, seconds)  # В том числе явно запрошенные стоп-кадры.
    # В быстром режиме нет предварительных оценок. Для полного режима важны
    # и число файлов, и сколько из них содержат уверенно распознанные встречи.
    different = sources if wanted is None else len(wanted)
    seconds = min(seconds, max(45, 5*different))
    count = min(MAX_SCENES, max(8, math.ceil(.8*sources)+2), max(1, seconds//3))
    return seconds, count


def rapid_window(points, at):
    """Поворот камеры после удачного кадра не делает резкой всю встречу."""
    around = [p for p in points if abs(p.at-at) <= 1.25]
    if not around:
        return False
    return (any(p.cut and abs(p.at-at) <= .3 for p in around)
            or sum(risk(p) > .95 for p in around) >= .35*len(around))


def encounter_score(event, points, at):
    """Единый порог для повторной проверки и защиты уверенных наблюдений."""
    if event['confidence'] < 68 or event['score'] < 66 or event['subject'] == 'Подводная сцена':
        return 0.
    close = event.get('focus') == 'single' or event['event'] == 'detail'
    action = event['event'] in ('appearance', 'feeding', 'hunt', 'interaction', 'passing', 'turn')
    if not close and not action and event['event'] != 'school' and event['score'] < 78:
        return 0.
    if points:
        anchor = min(points, key=lambda p: abs(p.at-at))
        if anchor.color[3] < 6 or anchor.color[3] > 96 or anchor.cut:
            return 0.
    score = .68*event['score'] + .32*event['confidence'] + (7 if close else 3 if action else 0)
    if rapid_window(points, at):
        score -= 15
    return score if score >= 67 else 0.


def repeat_family(events, key):
    """Цепочка разметки повторов может заканчиваться ссылкой на предыдущий кадр."""
    links = set()
    focus = events[key].get('focus')
    while key in events and key not in links and events[key].get('focus') == focus:
        links.add(key)
        key = events[key].get('repeatOf')
    return links


def view_signature(sample, event, groups):
    preview = np.asarray(sample[2].resize((32, 18)), dtype=np.float32)
    layout = None
    if groups and event.get('focus') == 'school':
        # Отдельные рыбы движутся. Сравним также крупные области стаи и воды.
        layout = preview.reshape(3, 6, 4, 8, 3).mean(axis=(1, 3))
    return preview, layout


def similar(a, b):
    distance = abs(a[0]-b[0]).mean()
    return (distance < 4 or (distance < 18 and a[1] is not None and b[1] is not None
                             and abs(a[1]-b[1]).mean() < 9))


def priorities(samples, events, stats, options):
    """Лучший уверенный план из каждого источника до заполнения повторами."""
    if options.get('prompt', '').strip() or len(stats) < 2:
        return []
    ranked = []
    for key, (src, at, _) in samples.items():
        score = encounter_score(events[key], stats[src]['_points'], at)
        if score:
            ranked.append((False, score, key))
        elif events[key].get('_detail', 0.) >= .8:
            ranked.append((True, events[key]['_detail'], key))
    # Несколько независимых крупных планов для большой поездки. Порядок
    # сохраняет приоритет уверенных встреч, а вид животного остаётся неизвестным.
    quiet_limit = min(4, 1+(len(stats)-1)//15, max(1, int(options['seconds'])//30))
    quiet = 0
    # Достоверный повтор учитываем только при наличии исходного наблюдения.
    selected, seen, previews = [], set(), []
    repeats = set()
    cap = min(max(8, math.ceil(.7*len(stats))), int(options['seconds'])//4, MAX_SCENES)
    if cap < 2:
        return []
    for unconfirmed, _, key in sorted(ranked, key=lambda row: (row[0], -row[1], row[2])):
        if unconfirmed and (quiet >= quiet_limit or not selected):
            continue
        src = samples[key][0]
        if src in seen:
            continue
        family = repeat_family(events, key)
        if family & repeats:
            continue
        preview = view_signature(samples[key], events[key], len(stats) > 8)
        if any(similar(preview, old) for old in previews):
            continue
        selected.append(key)
        if unconfirmed:
            quiet += 1
        repeats.update(family)
        seen.add(src)
        previews.append(preview)
        if len(selected) >= cap:
            break
    return selected if len(selected) > 1 else []


def fallback_cut(key, event):
    focus = event.get('focus', 'water')
    rect = event.get('box', [])
    if focus in ('single', 'school') and not box(rect):
        focus = 'water'
    return dict(id=key, title=event['subject'], kind='video', seconds=5,
                focus=focus, box=rect, reef=[])


def balance(rows, samples, events, wanted, lead, count, automatic=True):
    """Оставляем авторский порядок. Восстанавливаем пропущенные встречи до расчёта времени."""
    if not automatic or (not wanted and len(samples) <= 16):
        return rows
    if type(lead) != int or lead not in samples:
        lead = None

    def source(k):
        return samples[k][0]

    def represents(row, key):
        k = row['id']
        if source(k) != source(key):
            return False
        if k == key or abs(samples[k][1]-samples[key][1]) < 2:
            return True
        if row.get('kind') == 'photo':
            return False
        # Два одиночных объекта в начале и конце длинной записи могут быть разными.
        return events[k].get('repeatOf') == key or events[key].get('repeatOf') == k

    rows = [dict(r) for r in rows]
    protected = set()
    if type(lead) == int and any(r['id'] == lead for r in rows):
        protected.add(lead)
    for key in wanted:
        choices = [r['id'] for r in rows if represents(r, key)]
        if choices:
            protected.add(max(choices, key=lambda k: (k == lead, k == key, events[k]['score'])))
            continue
        # Вставляем перед финальной встречей. Внутри исходника сохраняем хронологию.
        same = [i for i, r in enumerate(rows) if source(r['id']) == source(key)]
        if same:
            pos = next((i for i in same if samples[rows[i]['id']][1] > samples[key][1]), same[-1]+1)
        else:
            pos = len(rows)-1
            while pos > 0 and source(rows[pos-1]['id']) == source(rows[-1]['id']):
                pos -= 1
        rows.insert(pos, fallback_cut(key, events[key]))
        protected.add(key)

    # Отводим достаточно времени разным встречам. Первым уходит повтор, затем слабый план.
    def priority(row):
        k = row['id']
        e = events[k]
        return (k == lead, k in protected, e['score']+.25*e['confidence'])

    keep, uses, selected = set(), {}, []
    for row in sorted(rows, key=priority, reverse=True):
        k = row['id']
        src = source(k)
        if len(keep) >= count:
            break
        if len(wanted) >= 3 and uses.get(src, 0) >= 2 and k not in protected:
            continue
        if len(samples) > 16:
            family = repeat_family(events, k)
            preview = view_signature(samples[k], events[k], True)
            # Для разных файлов сохраняем лучший ракурс подтверждённого повтора.
            # Соседние части одного дубля ещё можно собрать непрерывно.
            if k not in protected and any(src != prev and (family & group or similar(preview, old))
                                          for prev, group, old in selected):
                continue
            selected.append((src, family, preview))
        uses[src] = uses.get(src, 0) + 1
        keep.add(k)
    rows = [r for r in rows if r['id'] in keep]
    if len(wanted) >= 3:
        for src in uses:
            group = [r for r in rows if source(r['id']) == src]
            # Не растягиваем короткие планы. Ограничиваем только повторяющуюся линию.
            other = sum(min(9., r['seconds']) for r in rows if source(r['id']) != src)
            cap = min(14., max(6., .72*other))
            total = sum(min(15., r['seconds']) for r in group)
            if total > cap:
                for row in group:
                    row['seconds'] = max(2., min(15., row['seconds'])*cap/total)
    return rows
