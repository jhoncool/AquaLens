"""Сравнение реальных вариантов цвета, уточнение областей и проверка палитры."""
import math
import numpy as np

from boards import array, choice, grid, integer, rowsheets
from director import caption
from proofs import job, render_proofs, sample_times
from reel import box

LOOKS = {'A': 'Исходный', 'B': 'Мягкий', 'C': 'Сбалансированный', 'D': 'Насыщенный'}
PALETTES = ('natural', 'silver', 'amber', 'olive', 'red', 'blue', 'teal', 'violet')


def alternatives(grade):
    # При почти потерянном канале ослабляем контраст и резкость отдельно.
    # Иначе смена мягкого и обычного вариантов возвращает бирюзовый оттенок.
    light = grade.get('light', {})
    loss = min(1., max(0., (grade['amount']-.70)/.22)) if 'blue' in light else 0.
    neutral = loss * (1-.6*light.get('dim', 0)) * (1-.5*light.get('spot', 0))
    gentle = grade['amount'] * (.68 + .295*neutral)
    return [
        dict(grade, amount=0.),
        dict(grade, amount=gentle, contrast=grade['contrast']*.74,
             detail=grade['detail']*.8),
        dict(grade),
        dict(grade, amount=min(1., grade['amount']*1.12),
             warmth=min(.32, grade['warmth']+.035),
             contrast=min(.85, grade['contrast']*1.08), detail=min(.45, grade['detail']+.055))
    ]


def overlaps(a, b):
    x = max(0., min(a[2], b[2])-max(a[0], b[0]))
    y = max(0., min(a[3], b[3])-max(a[1], b[1]))
    return x*y/min((v[2]-v[0])*(v[3]-v[1]) for v in (a, b))


def evidence(frame, rect, threshold=43):
    """Доля видимых цветовых групп внутри области. Значения HSV в шкале Pillow."""
    w, h = frame.size
    x, y, r, b = (round(p*s) for p, s in zip(rect, (w, h, w, h)))
    crop = frame.crop((x, y, r, b))
    hue, sat, v = np.asarray(crop.convert('HSV')).transpose(2, 0, 1)
    visible = (v > 38) & (v < 248)
    vivid = visible & (sat > threshold)
    colors = dict(amber=(hue >= 11) & (hue <= 44), olive=(hue >= 30) & (hue <= 86),
                  red=(hue < 12) | (hue >= 242), teal=(hue > 86) & (hue < 139),
                  blue=(hue >= 139) & (hue <= 184), violet=(hue > 184) & (hue < 242))
    fractions = {k: float((vivid & mask).mean()) for k, mask in colors.items()}
    fractions['silver'] = float((visible & (sat < 54)).mean())
    return fractions


def localize(image, rect, palette):
    # У небольшой рыбы доверяем локальному пятну выраженного цвета только
    # вблизи новой рамки. Не перескакиваем на похожий объект в другой части кадра.
    x, y, right, bottom = rect
    w, h = right-x, bottom-y
    if w*h > .09 or palette not in ('amber', 'red', 'olive', 'blue', 'teal', 'violet'):
        return rect
    rgb = np.asarray(image.resize((240, 135)), float)
    r, g, b = rgb.transpose(2, 0, 1)
    signal = {'amber': np.minimum(r, g)-b, 'red': r-np.maximum(g, b),
              'olive': g-np.maximum(r, b), 'blue': b-np.maximum(r, g),
              'teal': np.minimum(g, b)-r, 'violet': np.minimum(r, b)-g}[palette]
    ny, nx = np.indices(signal.shape)
    dx = ((nx+.5)/240 - (x+right)/2)/w
    dy = ((ny+.5)/135 - (y+bottom)/2)/h
    inside = (abs(dx) < .9) & (abs(dy) < .9)
    weight = np.maximum(0., signal-50) * inside * np.exp(-1.6*(dx*dx+dy*dy))
    if weight.sum() < 240 or (weight > 0).sum() > .45*inside.sum():
        return rect
    cx = np.clip(x+w/2 + np.average(dx, weights=weight)*w, w/2, 1-w/2)
    cy = np.clip(y+h/2 + np.average(dy, weights=weight)*h, h/2, 1-h/2)
    return [round(float(v), 5) for v in (cx-w/2, cy-h/2, cx+w/2, cy+h/2)]


def refine(actor, note, original, balanced, group):
    """Проверяем сигнал и положение. Для недостоверной палитры остаётся нейтральный акцент."""
    confidence = integer(note.get('confidence'), 0, 100, 0)
    if confidence >= 70:
        actor['name'] = caption(note.get('name'), actor['name'], 42)
    new = box(note.get('box'))
    old = actor['box']
    if new and confidence >= 55 and not group:
        distance = math.hypot(*[((old[i]+old[i+2])-(new[i]+new[i+2]))/2 for i in (0, 1)])
        if distance < .48 and (new[2]-new[0])*(new[3]-new[1]) < .94:
            actor['box'] = new
    palette = choice(note.get('palette'), PALETTES, 'natural')
    if confidence >= 55 and not group:
        actor['box'] = localize(balanced, actor['box'], palette)
    rect = actor['box']
    raw, graded = evidence(original, rect), evidence(balanced, rect)
    if palette != 'natural':
        support = graded[palette]
        if confidence < 55 or support < .042:
            palette = 'natural'
        elif (palette in ('blue', 'teal') and raw[palette] > .4
              and evidence(original, [0, 0, 1, 1])[palette] > .5
              and support <= evidence(balanced, [0, 0, 1, 1])[palette] + .12):
            # В воде того же цвета одной доли синих пикселей недостаточно.
            palette = 'natural'
        elif raw[palette] < .025:
            confidence = min(confidence, 68)
    # При утрате красного усиливаем уже видимый в пробе тёплый рисунок
    # с пониженной уверенностью. Вид животного нигде не задан.
    if (palette == 'natural' and not group and confidence >= 65
            and raw['amber'] < .02 and .19 < graded['amber'] < .65
            and graded['amber'] > graded['blue'] and graded['silver'] > .17):
        palette, confidence = 'amber', 60
    if palette == 'natural':
        confidence = min(confidence, 45)
    accent = {'amber': 'warm', 'red': 'warm', 'olive': 'warm',
              'blue': 'cool', 'violet': 'cool', 'teal': 'cool'}.get(palette, 'neutral')
    actor.update(palette=palette, confidence=confidence, accent=accent,
                 strength=round(.60 + .40*min(confidence/80, 1.), 3))
    return actor


def choose(shot, decision, anchors):
    actors = []
    seen = set()
    for note in array(decision.get('actors')):
        if not isinstance(note, dict):
            continue
        idx = integer(note.get('index'), 1, len(shot['actors']), 0)
        if not idx or idx in seen:
            continue
        seen.add(idx)
        if note.get('visible') is not True:
            continue
        # Две неуверенные оценки не доказывают, что яркое пятно является животным.
        if (shot['focus'] == 'single' and shot.get('confidence', 0) < 70
                and integer(note.get('confidence'), 0, 100, 0) < 65):
            continue
        actor = refine(dict(shot['actors'][idx-1]), note, anchors[0], anchors[2],
                       shot['focus'] == 'school')
        actors.append((idx, actor))
    # При неполном ответе сохраняем один первичный ориентир со слабым эффектом.
    if shot['actors'] and not seen and shot.get('confidence', 0) >= 70:
        actors.append((1, dict(shot['actors'][0], strength=.45)))
    distinct = []
    for _, actor in sorted(actors):
        conflict = next((j for j, other in enumerate(distinct)
                         if overlaps(other['box'], actor['box']) > .60), None)
        if conflict is None:
            distinct.append(actor)
        else:
            # При вложенных рамках отдаём предпочтение более локальной метке
            # с цветом, отличимым от окружения. Не перекрашиваем один силуэт дважды.
            def separation(a):
                palette = a['palette']
                if palette == 'natural':
                    return 0.
                fraction = evidence(anchors[2], a['box'], 110)[palette]
                background = evidence(anchors[2], [0, 0, 1, 1], 110)[palette]
                x, y, right, bottom = a['box']
                area = max(.02, (right-x)*(bottom-y))
                return fraction / (.015+background) * a['confidence'] / math.sqrt(area)
            old = distinct[conflict]
            if separation(actor) > separation(old):
                distinct[conflict] = actor
    shot['actors'] = distinct
    shot['box'] = distinct[0]['box'] if distinct else []
    shot['accent'] = distinct[0]['accent'] if distinct else 'neutral'
    if not distinct and shot['focus'] in ('single', 'school'):
        shot['focus'] = 'reef' if shot['reef'] else 'water'
    light = shot['grade'].get('light', {})
    label = choice(decision.get('choice'), LOOKS, 'C')
    # Не добавляем контраст, если освещение неоднородно или пропадают полутона.
    if label == 'D':
        def clipped(im):
            g = np.array(im)[:, :, 1]
            return ((g < 3) | (g > 252)).mean()
        if max(light.values(), default=0.) > .62 or clipped(anchors[3]) > clipped(anchors[2])+.015:
            label = 'C'
    shot['grade'] = alternatives(shot['grade'])[list(LOOKS).index(label)]
    shot['look'] = LOOKS[label]
    shot['conditions'] = [title for key, title in (
        ('dim', 'Слабый свет'), ('spot', 'Пятно света'), ('green', 'Зелёная вода'),
        ('blue', 'Синяя вода'), ('haze', 'Низкая видимость'))
        if light.get(key, 0.) > (.19 if key == 'spot' else .45)][:4]


def decisions(reply, ids):
    found = {}
    for row in array(reply.get('looks')):
        if not isinstance(row, dict):
            continue
        k = row.get('id')
        if type(k) == int and k in ids and k not in found and row.get('choice') in tuple(LOOKS):
            found[k] = row
    return found or None


def colorize(inputs, session, plan, trim):
    session.begin(3)
    shots = plan['shots']
    for start in range(0, len(shots), 8):
        batch = shots[start:start+8]
        jobs, labels, anchors, detail = [], [], {}, []
        for shot in batch:
            ticks = sample_times(shot, [.16, .84])
            if not shot['photo']:
                ticks.insert(1, shot['center'])
            jobs.append(job(inputs, shot, ticks, alternatives(shot['grade'])))
        session.progress(f'Сравнение цвета · сцены {start+1}–{start+len(batch)}')
        with render_proofs(trim, jobs) as frame:
            data = []
            for i, shot in enumerate(batch):
                key = start+i+1
                for j, t in enumerate(jobs[i]['times']):
                    images = [frame(i, j, k) for k in range(4)]
                    labels.append((f'Shot {key}   {t:.2f} s      A original   /   B gentle   /   C balanced   /   D vivid',
                                   images))
                    if j == len(jobs[i]['times'])//2:
                        anchors[key] = images
                        if shot['actors']:
                            detail.append((f'Shot {key}    Anchor grid, percent', [grid(images[2])]))
                # Независимая проверка. Ошибочная подпись режиссёра может сместить
                # выбор в сторону фонового пятна того же цвета.
                data.append(dict(id=key, focus=shot['focus'], light=shot['grade'].get('light', {}),
                                 actors=[dict(index=n+1,
                                              box=[round(x*100) for x in a['box']])
                                         for n, a in enumerate(shot['actors'])]))
        boards = list(rowsheets(labels, width=208, height=117, page=6))
        boards.extend(rowsheets(detail, width=480, height=270, page=3))
        result = session.review(dict(shots=data), boards, lambda d: decisions(d, anchors),
                                start+1, start+len(batch), len(shots))
        for k, images in anchors.items():
            if result is not None and k not in result:
                session.warnings.append(f'Для сцены {k} оставлен базовый цвет.')
            current = shots[k-1]
            before = len(current['actors'])
            choose(current, (result or {}).get(k, {}), images)
            if result is not None and k in result and before and not current['actors']:
                session.warnings.append(f'Сцена {k} · объект не подтверждён. Оставлена обработка среды.')
    for shot in shots:
        if shot.get('lead'):
            hero = shot['actors'][0]['name'] if shot['actors'] else shot['subject']
            if hero != plan['hero']:
                plan['hero'] = hero
                plan['summary'] = ' → '.join(s['title'] for s in shots[:3])[:180]
    count = sum(len(s['actors']) for s in shots)
    coverage = ('для каждой сцены' if session.reviewed == len(shots)
                else f'для {session.reviewed} из {len(shots)} сцен')
    session.finish(f'Сравнено четыре варианта цвета {coverage}. Областей героев и стай {count}.')
