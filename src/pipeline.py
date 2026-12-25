"""Режим «Пусть агент решит». Один выбранный агент последовательно меняет роли."""
import json
import os
import signal
import sys

from analyze import stop_processing
from boards import Session, array, integer
from director import assemble, caption, contact_sheets
from discovery import discover, EVENTS
from reel import box, report
from survey import risk
from colorist import overlaps, colorize
from finishing import edit, critique


def subjects(cut, default):
    if cut.get('focus') not in ('single', 'school'):
        return []
    raw = array(cut.get('actors')) or [dict(name=default, box=cut.get('box'))]
    result = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        rect = box(item.get('box'))
        if not rect or any(overlaps(rect, p['box']) > .62 for p in result):
            continue
        name = caption(item.get('name'), default, 42)
        result.append(dict(name=name, box=rect, palette='natural', accent='neutral',
                           confidence=0, strength=.75))
        if len(result) == 3 or cut['focus'] == 'school':
            break
    return result


def direction(inputs, samples, events, stats, options, reply):
    """Интервалы рассчитывает тот же проверенный планировщик, что и в быстром режиме."""
    cuts, actors, lookup = [], {}, {}
    for row in array(reply.get('cuts')):
        if not isinstance(row, dict):
            continue
        key = row.get('id')
        if type(key) != int or key not in samples or key in actors:
            continue
        src, center, _ = samples[key]
        cast = subjects(row, events[key]['subject'])
        # assemble читает прямоугольники в процентах, далее храним доли.
        coords = [v*100 for v in cast[0]['box']] if cast else []
        reef = array(row.get('reef'))
        if reef and isinstance(reef[0], dict):
            reef = array(reef[0].get('box'))
        cuts.append(dict(row, box=coords, reef=reef, accent='neutral'))
        actors[key] = cast
        lookup[src, center] = key

    if not cuts:
        return None
    # Если без пожеланий модель выбрала только слабый эпизод одного файла,
    # вернём в начало более надёжный общий план с другой записи.
    selected = [row['id'] for row in cuts]
    used = {samples[k][0] for k in selected}
    if (not options.get('prompt', '').strip() and len(used) == 1 and len(cuts) < 30
            and max(events[k]['confidence'] for k in selected) < 70):
        opening = [k for k, ev in events.items() if samples[k][0] not in used
                   and ev['confidence'] >= 80 and ev['score'] >= 70
                   and ev['event'] in ('school', 'habitat', 'passing')]
        if opening:
            key = max(opening, key=lambda k: events[k]['score'])
            src, center, _ = samples[key]
            cuts.insert(0, dict(id=key, kind='video', focus='water', seconds=4,
                                title=events[key]['subject'], reef=[], box=[]))
            actors[key] = []
            lookup[src, center] = key
            reply = dict(reply, lead=key, summary='')
    # Базу для сравнения колориста уточняем по каждому интервалу независимо.
    grades = {str(i+1): [94, 22, 12, 74, 30, 0] for i in range(len(inputs))}
    try:
        plan = assemble(inputs, samples, options['seconds'], dict(reply, cuts=cuts, grades=grades),
                        stats, calm=options.get('calm', True))
    except ValueError:
        return None
    keys = []
    for shot in plan['shots']:
        k = lookup[shot['source'], shot['center']]
        ev = events[k]
        shot.update(actors=actors[k], event=EVENTS[ev['event']], confidence=ev['confidence'],
                    subject=ev['subject'])
        keys.append(k)
    lead = integer(reply.get('lead'), 1, max(samples), 0)
    if lead not in keys:
        lead = max(keys, key=lambda k: events[k]['score'])
    hero = plan['shots'][keys.index(lead)]
    hero['lead'] = True
    plan['hero'] = hero['actors'][0]['name'] if hero['actors'] else hero['subject']
    return plan


def story(inputs, session, samples, events, stats):
    session.begin(2)
    notes = []
    for key, (src, at, _) in samples.items():
        state = stats[src]
        points = state['_points']
        speed = max((risk(p) for p in points if abs(p.at-at) <= 1.5), default=0.)
        notes.append(dict(id=key, V=src+1, time=round(at, 2), duration=state['duration'],
                          dB=state['dB'], rapid=bool(speed > .95), **events[key]))
    data = dict(notes=notes, maxSeconds=session.options['seconds'],
                preferSteady=session.options.get('calm', True))
    session.progress('Выбор главной темы и порядка сцен')
    plan = session.consult(data, contact_sheets(samples),
                           lambda d: direction(inputs, samples, events, stats, session.options, d))
    session.finish(f'Первый выбор — {plan["hero"]}. Сцен в плане {len(plan["shots"])}.')
    return plan


def prepare(inputs, options, trim):
    session = Session(options)
    samples, events, stats = discover(inputs, session)
    plan = story(inputs, session, samples, events, stats)
    colorize(inputs, session, plan, trim)
    edit(inputs, session, plan, stats, trim)
    critique(inputs, session, plan, stats, trim)
    return plan


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, stop_processing)
    request = json.load(sys.stdin)
    plan = prepare(request['inputs'], request['options'], sys.argv[2])
    report('Сохранение плана')
    with os.fdopen(os.open(sys.argv[1], os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600), 'w') as out:
        json.dump(plan, out, allow_nan=False)
