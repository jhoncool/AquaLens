"""Режим «Пусть агент решит». Один выбранный агент последовательно меняет роли."""
import json
import os
import signal
import sys

from analyze import LocalReplyError, root, stop_processing
from omlx_session import local_server
from boards import Session, array, integer
from director import assemble, audio_level, caption, contact_sheets
from discovery import discover, EVENTS
from reel import FPS, box, report
from pacing import duration, pace, sequence, settled_ending, tail_room
from survey import risk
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
    automatic = not options.get('prompt', '').strip()
    for row in array(reply.get('cuts')):
        # Компактный ответ наследует только проверенные поля исследователя.
        if type(row) == int and row in samples:
            row = dict(id=row)
        if not isinstance(row, dict):
            continue
        key, seconds = row.get('id'), row.get('seconds')
        if type(key) != int or key not in samples or key in valid:
            continue
        if 'seconds' in row and not (type(seconds) in (int, float) and 0 < seconds <= 1e6):
            continue
        valid[key] = dict(fallback_cut(key, events[key]), **row)
        if not automatic:
            valid[key].setdefault('seconds', duration(events[key]))
    if not valid:
        return None
    wanted = priorities(samples, events, stats, options)
    limit, max_cuts = film_limits(options, len(inputs), wanted)
    rows = balance(list(valid.values()), samples, events, wanted, reply.get('lead'), max_cuts,
                   automatic=automatic)
    if automatic:
        rows, lead = sequence(rows, samples, events, stats, reply.get('lead'),
                              options.get('calm', True))
        rows, runs = pace(rows, events, lead, samples, stats)
        reply = dict(reply, lead=lead)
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
                        stats, calm=options.get('calm', True), max_cuts=max_cuts,
                        automatic=automatic, runs=runs if automatic else None)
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
    if automatic:
        # Не затемняем уход героя или последний видимый кадр встречи.
        for shot, key in zip(plan['shots'], keys):
            if key in runs:
                shot['_motion'] = runs[key]
        shots = plan['shots']
        if options.get('calm', True) and events[keys[-1]].get('phase') != 'exit':
            closing = settled_ending(shots, stats)
            if closing is not None and events[keys[closing]].get('phase') != 'exit':
                shots.append(shots.pop(closing))
                keys.append(keys.pop(closing))
                plan['summary'] = ' → '.join(s['title'] for s in (shots[0], shots[-1]))[:180]
        room = tail_room(shots[-1])
        plan['ending'] = 'cut' if room < 1.5 or events[keys[-1]].get('phase') == 'exit' else 'fade'
        plan['sound'] = any(inputs[s['source']]['audio'] and
                            stats[s['source']].get('dB') is not None and
                            stats[s['source']]['dB'] > -60 for s in plan['shots'])
    return plan


def story(inputs, session, samples, events, stats):
    session.begin(2)
    notes = []
    for key, (src, at, _) in samples.items():
        state = stats[src]
        points = state['_points']
        notes.append(dict(id=key, V=src+1, time=round(at, 2), duration=state['duration'],
                          suggestedSeconds=duration(events[key]),
                          dB=state['dB'], rapid=rapid_window(points, at),
                          **{k:v for k, v in events[key].items() if not k.startswith('_')}))
    wanted = priorities(samples, events, stats, session.options)
    seconds, max_cuts = film_limits(session.options, len(inputs), wanted)
    data = dict(notes=notes, coverageIDs=wanted, maxSeconds=seconds, maxCuts=max_cuts,
                compact=not session.options['prompt'].strip() or len(samples) > 16,
                preferSteady=session.options.get('calm', True))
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
        if session.options['prompt'].strip():
            raise
        keys = sorted(wanted, key=lambda k: samples[k][:2])
        if not keys:
            usable = [k for k, e in events.items() if e['confidence'] >= 65 and e['score'] >= 60]
            if not usable:
                raise
            keys = [max(usable, key=lambda k: events[k]['score'])]
        lead = max(keys, key=lambda k: events[k]['score'])
        plan = choose(dict(lead=lead, ending='fade', sound=True,
                           cuts=[fallback_cut(k, events[k]) for k in keys]))
        if plan is None:
            raise
        session.warnings.append('Режиссёр не вернул план. Использованы встречи из отбора исследователя.')
    used = {s['source'] for s in plan['shots']}
    length = sum(s['frames'] for s in plan['shots'])/FPS
    lead_source = next(s['source'] for s in plan['shots'] if s.get('lead'))
    detail = (f'Ведущая сцена из записи № {lead_source+1}. Сцен {len(plan["shots"])}, '
              f'записей {len(used)} из {len(inputs)}. До подрезки {length:.1f} с.')
    omitted = [str(i+1) for i in range(len(inputs)) if i not in used]
    if omitted:
        detail += ' В план не вошли записи № ' + ', '.join(omitted[:15])
        detail += '…' if len(omitted) > 15 else '.'
    confirmed = [samples[k][:2] for k,ev in events.items() if ev.get('_supported')]
    if confirmed:
        shown = sum(any(s['source'] == src and s['start'] <= t < s['start']+s['span']
                        for s in plan['shots']) for src,t in confirmed)
        detail += f' Из {len(confirmed)} встреч, подтверждённых на увеличениях, в план вошло {shown}.'
    session.finish(detail)
    return plan


def prune_unconfirmed(plan, candidates, session, stats):
    """Отсев слабых перебивок после независимой проверки на крупном кадре."""
    shots = plan['shots']
    if session.options['prompt'].strip() or len(shots) < 3:
        return
    keep = []
    for i, s in enumerate(shots):
        if not (0 < i < len(shots)-1 and i in candidates and not s.get('lead')):
            keep.append(s)
            continue
        if (not s['actors'] and s.get('confidence') == 0 and s.get('event') == EVENTS['detail']
                and s['span'] < 4 and all(other['actors'] and other['confidence'] >= 70
                                         for other in (shots[i-1], shots[i+1]))):
            session.warnings.append(
                f'Запись № {s["source"]+1}. Между встречами пропущена короткая неподтверждённая деталь.')
            continue
        if (not s['actors'] and s.get('confidence') == 0
                and any(not other['actors'] and other['focus'] == 'reef'
                        and other['confidence'] >= 70 for other in (shots[i-1], shots[i+1]))):
            session.warnings.append(
                f'Запись № {s["source"]+1}. Рядом с планом рифа пропущена неподтверждённая деталь.')
            continue
        if (session.options.get('calm', True) and s.get('event') in
                (EVENTS['observation'], EVENTS['detail'], EVENTS['habitat'])):
            # При опоре в конце записи спокойным может быть лишь последний
            # миг. Проверяем весь выбранный отрезок, не только окрестность опоры.
            window = [p for p in stats[s['source']]['_points']
                      if s['start'] < p.at < s['start'] + s['span']]
            if len(window) >= 5 and sum(risk(p) > .95 for p in window) >= .35*len(window):
                session.warnings.append(
                    f'Запись № {s["source"]+1}. Пропущен резкий фрагмент без подтверждённого героя.')
                continue
        keep.append(s)
    if len(keep) != len(shots):
        plan['shots'] = keep
        plan['summary'] = ' → '.join(s['title'] for s in (keep[0], keep[-1]))[:180]


def prepare(inputs, options, trim, direct=False):
    session = Session(options, direct=direct)
    samples, events, stats = discover(inputs, session, trim)
    plan = story(inputs, session, samples, events, stats)
    candidates = colorize(inputs, session, plan, trim)
    prune_unconfirmed(plan, candidates, session, stats)
    edit(inputs, session, plan, stats, trim)
    critique(inputs, session, plan, stats, trim)
    if not options['prompt'].strip():
        # В середине файла мог быть слышен мотор, хотя выбран только тихий риф.
        levels = (audio_level(inputs[s['source']], s['start'], s['span'])
                  for s in plan['shots'] if not s['photo'])
        plan['sound'] = any(db is not None and db > -60 for db in levels)
    return plan


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, stop_processing)
    request = json.load(sys.stdin)
    with local_server(root) as direct:
        plan = prepare(request['inputs'], request['options'], sys.argv[2], direct=direct)
    report('Сохранение плана')
    with os.fdopen(os.open(sys.argv[1], os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600), 'w') as out:
        json.dump(plan, out, allow_nan=False)
