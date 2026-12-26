"""Режим «Пусть агент решит». Один выбранный агент последовательно меняет роли."""
import json
import os
import signal
import sys

from analyze import LocalReplyError, stop_processing
from boards import Session, array, integer
from director import assemble, caption, contact_sheets
from discovery import discover, EVENTS
from reel import box, report
from encounters import balance, fallback_cut, film_limits, priorities, rapid_window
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
    valid = {}
    for row in array(reply.get('cuts')):
        # На больших листах можно вернуть только ID, используя разметку исследователя.
        if type(row) == int and row in samples and len(samples) > 16:
            row = fallback_cut(row, events[row])
        if not isinstance(row, dict):
            continue
        key, seconds = row.get('id'), row.get('seconds')
        if (type(key) == int and key in samples and key not in valid
                and type(seconds) in (int, float) and 0 < seconds <= 1e6):
            valid[key] = row
    if not valid:
        return None
    wanted = priorities(samples, events, stats, options)
    limit, max_cuts = film_limits(options, len(inputs), wanted)
    rows = balance(list(valid.values()), samples, events, wanted, reply.get('lead'), max_cuts,
                   automatic=not options.get('prompt', '').strip())
    if [r['id'] for r in rows] != list(valid):
        reply = dict(reply, summary='')
    cuts, actors, lookup = [], {}, {}
    for row in rows:
        key = row['id']
        src, center, _ = samples[key]
        event = events[key]
        cast = subjects(row, event['subject'])
        if (not cast and row.get('focus') == event.get('focus') and event.get('box')
                and event['confidence'] >= 70):
            cast = subjects(dict(row, actors=[], box=event['box']), event['subject'])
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
    if (not options.get('prompt', '').strip() and len(used) == 1 and len(cuts) < max_cuts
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
        plan = assemble(inputs, samples, limit, dict(reply, cuts=cuts, grades=grades),
                        stats, calm=options.get('calm', True), max_cuts=max_cuts)
    except ValueError:
        return None
    keys = []
    for shot in plan['shots']:
        k = lookup[shot['source'], shot['center']]
        ev = events[k]
        shot.update(actors=actors[k], event=EVENTS[ev['event']], confidence=ev['confidence'],
                    subject=ev['subject'])
        if ev.get('_detail') and not shot['actors']:
            shot['_inspect'] = True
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
        notes.append(dict(id=key, V=src+1, time=round(at, 2), duration=state['duration'],
                          dB=state['dB'], rapid=rapid_window(points, at),
                          **{k:v for k, v in events[key].items() if not k.startswith('_')}))
    wanted = priorities(samples, events, stats, session.options)
    seconds, max_cuts = film_limits(session.options, len(inputs), wanted)
    data = dict(notes=notes, coverageIDs=wanted, maxSeconds=seconds, maxCuts=max_cuts,
                compact=len(samples) > 16, preferSteady=session.options.get('calm', True))
    session.progress('Выбор главной темы и порядка сцен')
    def choose(reply):
        return direction(inputs, samples, events, stats, session.options, reply)

    try:
        try:
            plan = session.consult(data, contact_sheets(samples), choose)
        except LocalReplyError:
            if len(notes) <= 16 or not wanted:
                raise
            session.progress('Повторная проверка порядка основных сцен')
            # Limit the second request to the ranked subset. Keep the same IDs.
            subset = {k:samples[k] for k in wanted}
            brief = dict(data, notes=[n for n in notes if n['id'] in subset], compact=True)
            def choose_subset(reply):
                return choose(dict(reply, cuts=[r for r in array(reply.get('cuts'))
                                   if integer(r.get('id') if isinstance(r, dict) else r,
                                              1, max(samples), 0) in subset]))
            plan = session.consult(brief, contact_sheets(subset), choose_subset)
    except (LocalReplyError, ValueError):
        # Только автоматический обзор. Отмена, тайм-аут и пожелания автора не игнорируются.
        if not wanted:
            raise
        keys = sorted(wanted, key=lambda k: samples[k][:2])
        lead = max(keys, key=lambda k: events[k]['score'])
        plan = choose(dict(lead=lead, ending='fade', sound=True,
                           cuts=[fallback_cut(k, events[k]) for k in keys]))
        if plan is None:
            raise
        session.warnings.append('Режиссёр не вернул план. Использованы встречи из отбора исследователя.')
    used = {s['source'] for s in plan['shots']}
    detail = f'Главная тема — {plan["hero"]}. Сцен {len(plan["shots"])}, записей {len(used)} из {len(inputs)}.'
    omitted = [str(i+1) for i in range(len(inputs)) if i not in used]
    if omitted:
        detail += ' В план не вошли записи № ' + ', '.join(omitted[:15])
        detail += '…' if len(omitted) > 15 else '.'
    session.finish(detail)
    return plan


def prepare(inputs, options, trim):
    session = Session(options)
    samples, events, stats = discover(inputs, session, trim)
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
