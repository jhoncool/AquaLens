"""Shot boundaries and colourist decisions in the source time domain.

The whole movie has no edit list. A scene can override the grade and supply
tracks, but can never choose the output frames, their timing or the audio.
"""
import math
import re
import subprocess

from analyze import LocalReplyError, root
from boards import Session
from colorist import colorize
from finishing import critique_colors
from omlx_session import local_server
from proofs import export_grade, zones_for
from reel import report

MAX_SCENES = 60


def transitions(source, duration):
    """The lighting survey is subsampled. Locate actual edits on decoded frames."""
    vf = ("scale=160:90:flags=area,select='gt(scene,0.18)',"
          "metadata=print:key=lavfi.scene_score")
    result = subprocess.run([root/'video/bin/ffmpeg', '-nostdin', '-hide_banner', '-nostats',
        '-i', source, '-map', '0:v:0', '-an', '-vf', vf, '-fps_mode', 'vfr', '-f', 'null', '-'],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=True)
    times = re.findall(rb'\bpts_time:\s*([-+0-9.eE]+)', result.stderr)
    return sorted({float(t) for t in times if 0 < float(t) < duration})


def intervals(cuts, duration):
    points = [0., *cuts, duration]
    return list(zip(points, points[1:]))


def windows(cuts, duration):
    """Overlap within a continuous take. Never bridge a detected cut."""
    spans = []
    for left, right in intervals(cuts, duration):
        span = right-left
        if span < .1:
            continue
        count = max(1, math.ceil(span / 10))
        for i in range(count):
            a = left + span*i/count
            b = left + span*(i+1)/count
            spans.append((max(left, a-.32), min(right, b+.32), (a+b)/2))
    if len(spans) > MAX_SCENES:
        spans = [spans[round(i*(len(spans)-1)/(MAX_SCENES-1))] for i in range(MAX_SCENES)]
    return spans


def section(grade, start, end):
    """Keep neighbouring keys for interpolation without copying a long movie N times."""
    out = dict(grade)
    if keys := grade.get('curve'):
        first = next((i for i, k in enumerate(keys) if k['at'] >= start), len(keys))
        last = next((i for i, k in enumerate(keys) if k['at'] > end), len(keys))
        out['curve'] = keys[max(0,first-1):last+1]
    return out


def inspect(source, duration, trim, grade, cuts, *, skip=(), look='reefVivid'):
    """Ask the same colourist, without a director choosing only some shots."""
    shots = []
    for start, end, anchor in windows(cuts, duration):
        if any(s['start'] < end and s['start']+s['span'] > start for s in skip):
            continue
        shots.append(dict(source=0, start=start, span=end-start, center=anchor, photo=False,
                          title='Подводная сцена', subject='Подводная сцена',
                          focus='water', actors=[], box=[], reef=[], accent='neutral',
                          grade=section(grade,start,end), _inspect=True, _whole=True))
    if not shots:
        return []
    inputs = [dict(path=str(source), duration=duration)]
    session = Session(dict(options(look, {}), prompt='', stamp='keep', whole=True))
    session.progress = lambda message: report('Только цвет · '+message)
    optional_errors = (LocalReplyError, ValueError, RuntimeError, TimeoutError, OSError, subprocess.SubprocessError)
    try:
        with local_server(root) as direct:
            session.direct = direct
            colorize(inputs, session, dict(shots=shots), trim)
            try:
                critique_colors(inputs, session, shots, trim)
            except optional_errors:
                report('Только цвет · Критик недоступен. Сохранены решения колориста')
    except optional_errors:
        report('Только цвет · Не удалось подтвердить объекты. Сохраняем адаптивный цвет и ручные слои')
        return []
    for shot in shots:
        shot['analyzed'] = True
        shot.pop('_whole', None)
        shot.pop('_inspect', None)
    return shots


def options(look, settings):
    tuning = settings.get('tuning', {})
    return dict(grade=True, zones=settings.get('zones', True), adaptive=settings.get('adaptive', True),
                reefLook=look if look in ('reefSoft', 'reefVivid') else None,
                subjectPower=tuning.get('fauna', .85), reefPower=tuning.get('reef', .40),
                detailMix=tuning.get('mix'))


def render_window(shot, base, opts, settings, cuts, duration):
    """Same colour contract as director.py, including habitat, layers and turtle."""
    start, span, at = shot['start'], shot['span'], shot['center']
    end = start+span
    if not (0 <= start <= at <= end <= duration+.01 and 0 < span <= 15.001):
        raise ValueError('Некорректные границы цветокоррекции')
    at = min(at, math.nextafter(min(duration, end), 0.))
    left, right = next((a,b) for a,b in intervals(cuts,duration) if a <= at < b)
    start, end = max(start,left), min(end,right)
    if end <= start:
        return None
    # Whole-file settings and user annotations always take precedence over the model.
    row = dict(shot, center=at)
    if not row.get('grade'):
        row['grade'] = section(base,start,end)
    grade = export_grade(row, opts)
    if opts['zones'] and settings.get('colonies'):
        grade['colonies'] = settings['colonies']
    zones = zones_for(row, opts)
    if zones:
        for key in ('subjectPower', 'reefPower'):
            zones[key] *= settings.get('tuning', {}).get('amount', 1.)
        if not (zones['box'] or zones['reef']):
            zones = None
    return dict(start=start, span=end-start, grade=grade, zones=zones,
                hardStart=abs(start-left)<.00001, hardEnd=abs(end-right)<.00001)
