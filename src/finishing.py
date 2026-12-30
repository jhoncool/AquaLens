"""Выбор безопасных границ по соседним кадрам и проверка черновика."""
import os
from pathlib import Path
import subprocess
import tempfile

import numpy as np
from PIL import Image, ImageOps

from analyze import root
from boards import rowsheets
from director import caption
from proofs import export_grade, job, render_proofs, sample_times
from reel import FPS
from survey import risk

DRAFT_FPS = 6
SIZE = (384, 216)


def edges(shot, points, critic=False):
    """Модель выбирает целочисленные подрезки. Ни одна не затрагивает опорный момент."""
    options = {'keep': (0, 0)}
    if shot['photo'] or shot['frames'] < 3*FPS:
        return options, [0., 0.]
    a, b = shot['start'], shot['start']+shot['span']
    movement = [max((risk(p) for p in points if lo < p.at < hi), default=0.)
                for lo, hi in ((a, a+.68), (b-.68, b))]
    pad = 1.1 if shot['event'] in ('Кормление', 'Взаимодействие', 'Преследование',
                                   'Появление', 'Поворот', 'Проплыв') else .65
    for k, (name, room) in enumerate((('head', shot['center']-a), ('tail', b-shot['center']))):
        if critic and movement[k] < .8:
            continue
        guard = max(pad, shot.get('_tailRoom', 0.)) if k else pad
        if '_motion' in shot:
            guard = max(guard, abs(shot['_motion'][k]-shot['center'])+.2)
        trim = min(9 if critic else 18, int((room-guard)*FPS), shot['frames']//8)
        if trim >= 5:
            options[name] = (trim, 0) if not k else (0, trim)
    if not critic and 'head' in options and 'tail' in options:
        options['both'] = (options['head'][0], options['tail'][1])
    return options, [round(v, 2) for v in movement]


def tighten(shot, pair):
    head, tail = pair
    shot['start'] += head/FPS
    shot['frames'] -= head+tail
    shot['span'] = shot['frames']/FPS
    # Сохраняем соседние узлы кривой по абсолютным меткам исходника.
    curve = shot['grade'].get('curve')
    if curve:
        shot['grade']['curve'] = [k for k in curve
                                  if shot['start']-.99 <= k['at'] <= shot['start']+shot['span']+.99]


def instructions(reply, key, allowed):
    if not isinstance(reply.get(key), list):
        return None
    found = {}
    for row in reply[key]:
        if not isinstance(row, dict):
            continue
        i, action = row.get('id'), row.get('action')
        if type(i) == int and i in allowed and i not in found and isinstance(action, str):
            if action in allowed[i]:
                found[i] = row
    # Пустой список замечаний — корректный ответ критика.
    return (found, caption(reply.get('note'), '', 180))


def review_batches(session, rows, data, key, allowed, **context):
    """Между группами оставляем соседнюю сцену видимой, решение применяем один раз."""
    decisions, notes = {}, []
    batch = 16
    total = len(rows)
    for first in range(0, total, batch):
        end = min(first+batch, total)
        lo, hi = max(0, first-1), min(end+1, total)
        payload = dict(context, shots=data[lo:hi])
        if total > batch:
            session.progress(f'Проверка сцен {first+1}–{end} из {total}')
            payload.update(firstShot=first+1, lastShot=end, totalShots=total)
        ids = {i:allowed[i] for i in range(first+1, end+1)}
        result = session.review(payload, rowsheets(rows[lo:hi], 160, 90, 9),
                                lambda d: instructions(d, key, ids), first+1, end, total)
        if result is None:
            continue
        part, note = result
        decisions.update(part)
        if note and note not in notes:
            notes.append(note)
    return decisions, ' '.join(notes)[:300]


def edit(inputs, session, plan, stats, trim):
    session.begin(4)
    shots = plan['shots']
    if not session.options['prompt'].strip() and plan['ending'] == 'fade':
        shots[-1]['_tailRoom'] = 1.5
    allowed, data, jobs = {}, [], []
    for i, s in enumerate(shots, 1):
        actions, movement = edges(s, stats[s['source']]['_points'])
        allowed[i] = actions
        data.append(dict(id=i, duration=round(s['frames']/FPS, 2), event=s['event'],
                         V=s['source']+1, anchor=round(s['center']-s['start'], 2),
                         lead=s.get('lead', False), edgeRisk=movement, allowed=list(actions),
                         trimFrames=actions))
        times = sample_times(s, [0., .09, .22, .50, .78, .91, 1.])
        jobs.append(job(inputs, s, times, [export_grade(s, session.options)]))
    with render_proofs(trim, jobs) as frame:
        rows = []
        for i, s in enumerate(shots):
            views = [frame(i, j) for j in range(len(jobs[i]['times']))]
            rows.append((f"Shot {i+1}   {s['frames']/FPS:.1f}s   {'still' if s['photo'] else '1x'}",
                         views if len(views) == 7 else views*7))
    session.progress('Сравнение начала, конца и стыков')
    decisions, _ = review_batches(session, rows, data, 'edits', allowed, fps=FPS,
                                  preferSteady=session.options.get('calm', True))
    count = 0
    for i, row in decisions.items():
        if row['action'] != 'keep':
            tighten(shots[i-1], allowed[i][row['action']])
            count += 1
    coverage = '' if session.reviewed == len(shots) else f' Проверено сцен — {session.reviewed}.'
    session.finish(f'Скорость 1×. Уточнены границы сцен — {count} из {len(shots)}.' + coverage)


def review_offsets(n, fade):
    """Показываем и сам переход, даже когда шаг равномерной выборки длиннее него."""
    offsets = np.linspace(0, n-1, 7).round().astype(int)
    if fade >= 2 and n >= 7:
        offsets[-2] = max(offsets[-3]+1, n-1-round(fade/2))
    return offsets


def draft(inputs, session, plan, trim, folder):
    """Собираем короткую визуальную копию с цветом, масками, стоп-кадрами и финалом."""
    shots = plan['shots']
    total = cursor = 0
    jobs, spans = [], []
    for s in shots:
        total += s['frames']
        end = round(total*DRAFT_FPS/FPS)
        n = max(1, end-cursor)
        spans.append((cursor, n))
        cursor += n
        times = sample_times(s, np.linspace(0., 1., n))
        jobs.append(job(inputs, s, times, [export_grade(s, session.options)], session.options))
    source, video, decoded = [folder/name for name in ('frames.rgb', 'draft.mp4', 'film.rgb')]
    with render_proofs(trim, jobs) as frame, source.open('wb') as out:
        for i, (_, n) in enumerate(spans):
            for j in range(n):
                im = frame(i, 0 if shots[i]['photo'] else j)
                out.write(ImageOps.pad(im, SIZE, color='black').tobytes())
    ff = [root/'video/bin/ffmpeg', '-nostdin', '-hide_banner', '-v', 'error', '-n']
    cmd = ff + ['-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{SIZE[0]}x{SIZE[1]}',
                '-framerate', str(DRAFT_FPS), '-i', source]
    fade = min(spans[-1][1]//2, {'cut': 0, 'fade': 1, 'slow': 2}[plan['ending']]*DRAFT_FPS)
    if fade:
        cmd += ['-vf', f'fade=out:s={cursor-fade-1}:n={fade}']
    subprocess.run(cmd+['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '17', '-pix_fmt',
                        'yuv420p', video], check=True, timeout=90)
    source.unlink()
    subprocess.run(ff+['-i', video, '-pix_fmt', 'rgb24', '-f', 'rawvideo', decoded],
                   check=True, timeout=90)
    length = SIZE[0]*SIZE[1]*3
    if decoded.stat().st_size != cursor*length:
        raise ValueError('Неверная длина черновика')
    rows, fingerprints = [], []
    with decoded.open('rb') as stream:
        for i, (start, n) in enumerate(spans):
            pictures = []
            for offset in review_offsets(n, fade if i == len(shots)-1 else 0):
                stream.seek((start+int(offset))*length)
                pictures.append(Image.frombytes('RGB', SIZE, stream.read(length)))
            rows.append((f'Shot {i+1}   {start/DRAFT_FPS:.1f} - {(start+n)/DRAFT_FPS:.1f}s', pictures))
            fingerprints.append(np.array([np.asarray(p.resize((32, 18))) for p in pictures[1:-1]], float))
    return rows, fingerprints


def color_actions(shot):
    """These two decisions never affect the source clock or shot selection."""
    actions = []
    if shot['grade']['amount'] > .22:
        actions.append('soften')
    if shot['actors'] or shot.get('layers'):
        actions.append('reduce')
    return actions


def review_actions(shots, stats, fingerprints):
    allowed, trims = {}, {}
    for i, s in enumerate(shots, 1):
        trims[i], _ = edges(s, stats[s['source']]['_points'], critic=True)
        actions = list(trims[i]) + color_actions(s)
        only_view = sum(other['source'] == s['source'] for other in shots) == 1
        if 1 < i < len(shots) and not only_view and not s.get('lead') and s['event'] not in (
                'Кормление', 'Взаимодействие', 'Появление', 'Преследование', 'Поворот'):
            # Для удаления нужны и визуальное совпадение нескольких кадров, и вердикт критика.
            if any(np.abs(fingerprints[i-1]-f).mean() < 6.0 for f in fingerprints[:i-1]):
                actions.append('remove')
        allowed[i] = actions
    return allowed, trims


def soften_grade(grade):
    """Смягчая контраст, не возвращаем синий оттенок исходника."""
    light = grade.get('light', {})
    # Near the reef G and B may be almost equal while the red channel
    # is still missing. The measured base then needs nearly full recovery.
    lost_red = ('blue' in light and grade['amount'] >= .9
                and light.get('dim',0.) < .25 and light.get('spot',0.) < .45)
    if lost_red or (light.get('blue', 0.) >= .12 and grade['amount'] > .75):
        grade['contrast'] *= .83
        grade['detail'] *= .8
        grade['amount'] *= .97
    else:
        grade['amount'] *= .84


def apply_color_action(shot, action):
    if action == 'soften':
        soften_grade(shot['grade'])
    if action == 'reduce':
        for actor in shot['actors']:
            actor['strength'] *= .76
        for layer in shot.get('layers', []):
            if layer['part'] != 'protect':
                layer['strength'] *= .70


def critique_colors(inputs, session, shots, trim):
    """Inspect graded source frames. Only newly analysed shots enter this pass."""
    allowed = {i:['keep', *color_actions(s)] for i,s in enumerate(shots, 1)}
    if not any(len(a) > 1 for a in allowed.values()):
        return
    session.begin(5)
    session.progress('Проверка цвета и масок в движении')
    jobs, rows, data = [], [], []
    for i, shot in enumerate(shots, 1):
        times = sample_times(shot, [.05, .2, .35, .5, .65, .8, .95])
        grade = export_grade(shot, session.options)
        jobs.append(job(inputs, shot, times, [grade], session.options))
        data.append(dict(id=i, allowed=allowed[i], title=shot['title']))
    with render_proofs(trim, jobs) as frame:
        for i, item in enumerate(jobs):
            pictures = [frame(i,j) for j in range(len(item['times']))]
            rows.append((f'Shot {i+1}', pictures))
    fixes, _ = review_batches(session, rows, data, 'fixes', allowed, wholeVideo=True)
    for i, shot in enumerate(shots, 1):
        apply_color_action(shot, fixes.get(i, {}).get('action', 'keep'))
    session.finish('Проверены цвет и выделение героев.')


def critique(inputs, session, plan, stats, trim):
    session.begin(5)
    session.progress('Черновой фильм с цветом и масками')
    with tempfile.TemporaryDirectory(prefix='aqualens-film-') as folder:
        rows, signatures = draft(inputs, session, plan, trim, Path(folder))
    shots = plan['shots']
    allowed, trims = review_actions(shots, stats, signatures)
    data = [dict(id=i, allowed=allowed[i], title=s['title'], lead=s.get('lead', False),
                 V=s['source']+1, duration=round(s['frames']/FPS, 2),
                 event=s['event']) for i, s in enumerate(shots, 1)]
    session.progress('Просмотр черновика и проверка замечаний')
    fixes, note = review_batches(session, rows, data, 'fixes', allowed, ending=plan['ending'])
    changes, keep = [], []
    actions = {'remove': 'убран повтор', 'reduce': 'смягчён акцент', 'soften': 'смягчён цвет',
               'head': 'подрезано начало', 'tail': 'подрезан конец'}
    for i, s in enumerate(shots, 1):
        action = fixes.get(i, {}).get('action', 'keep')
        apply_color_action(s, action)
        if action in ('head', 'tail'):
            tighten(s, trims[i][action])
        if action != 'keep':
            changes.append(f'«{s["title"]}» — {actions[action]}.')
        if action != 'remove':
            keep.append(s)
    plan['shots'] = keep
    keep[-1].pop('_tailRoom', None)
    for shot in keep:
        shot.pop('_motion', None)
    coverage = ('Проверен черновик' if session.reviewed == len(shots)
                else f'Проверено {session.reviewed} из {len(shots)} сцен черновика')
    length = sum(s['frames'] for s in keep)/FPS
    session.finish(f'{coverage} {SIZE[0]} × {SIZE[1]}, {DRAFT_FPS} кадров/с. '
                   f'Правок {len(changes)}. Сцен после проверки — {len(keep)}. Длина {length:.1f} с.')
    plan['review'] = dict(steps=session.steps, note=note, changes=changes, warnings=session.warnings,
                          agent=os.environ.get("AQUALENS_AGENT", "qwen"))
