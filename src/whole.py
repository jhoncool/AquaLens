"""Сохранить всю запись. Без планировщика, нормализации кадровой частоты или склеек."""
import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

from analyze import LocalReplyError, analyze_full as analyze, root, stop_processing
from boards import Session, array, integer
from colorist import colorize
from proofs import zones_for
from reel import areas, report
from survey import grade_for_interval, survey


def mapped_windows(grade, duration):
    """Use source timestamps and short overlapping tracks. Never track across a cut."""
    centers = grade.pop('_anchors', [])
    cuts = grade.pop('_cuts', [])
    hints = {}
    for item in array(grade.pop('picks', [])):
        if isinstance(item, dict):
            index = integer(item.get('index'), 1, len(centers), 0)
            if index:
                hints.setdefault(index, areas(item))
    windows = []
    for i, at in enumerate(centers):
        if i+1 not in hints:
            continue
        hint = hints[i+1]
        if not (hint['box'] or hint['reef']):
            continue
        # Bound duration and memory even for very long recordings.
        left = (centers[i-1]+at)/2-.32 if i else 0.
        right = (at+centers[i+1])/2+.32 if i+1 < len(centers) else duration
        start = max([0., at-6., left]+[t for t in cuts if t <= at])
        end = min([duration, at+6., right]+[t for t in cuts if t > at])
        if end-start < .10:
            continue
        rect = hint['box']
        actors = [dict(name='Главный объект', box=rect, accent='neutral', palette='natural',
                       confidence=0, strength=.75)] if rect else []
        windows.append(dict(source=0, center=at, start=start, span=end-start, photo=False,
                            actors=actors, confidence=75, grade=grade, **hint))
    return windows


def local_color(source, duration, trim, grade, look):
    windows = mapped_windows(grade, duration)
    if not windows or not grade.get('amount'):
        return []
    report('Только цвет · Проверка объектов и отдельных деталей')
    options = dict(prompt='', stamp='keep', subjectPower=.62 if look == 'gentle' else .85,
                   reefPower=.30 if look == 'gentle' else .40)
    session = Session(options)
    # A single continuous base curve keeps manual strength and timing intact.
    # The colorist verifies only local masks for this mode.
    session.progress = lambda message: report('Только цвет · '+message)
    try:
        colorize([dict(path=str(source), duration=duration)], session, dict(shots=windows), trim)
    except (LocalReplyError, ValueError):
        report('Только цвет · Нет подтверждённых масок, сохраняем адаптивную коррекцию')
        return []
    return [dict(start=w['start'], span=w['span'], zones=zones_for(w, options))
            for w in windows if (w['box'] or w['reef']) and w['grade'].get('amount', 0.) > 0.]


def reef_grade(source, duration, look):
    points, _ = survey(root/"video/bin/ffmpeg", str(source), duration, 1)
    base = dict(amount=.97, warmth=.21, water=.12, contrast=.63, detail=.34, exposure=.015)
    grade = grade_for_interval(points, 0., duration, base)
    grade.update(reefLook=look, faunaPower=.85)
    return grade


def correct(source, duration, out, trim, codec, look="reefVivid", settings=None):
    source, out = Path(source), Path(out)
    if out.exists() or source.resolve() == out.resolve():
        raise ValueError("Файл назначения уже существует")
    report("Только цвет · Анализ освещения и воды")
    if look in ("reefSoft", "reefVivid"):
        # Both reef looks use the same continuous base. The renderer measures
        # texture on every frame, without gaps or a second layer over the reef.
        grade = reef_grade(source, duration, look)
    else:
        grade = analyze(str(source), duration)
        if look in ("gentle", "vivid"):
            from colorist import alternatives
            grade = alternatives(grade)[1 if look == "gentle" else 3]
        grade.pop("stamp", None)
        grade.pop("zones", None)
        tracks = local_color(source, duration, trim, grade, look)
        if tracks and settings:
            for track in tracks:
                zones = track.get('zones')
                if zones:
                    for key in ('subjectPower', 'reefPower'):
                        zones[key] *= settings['tuning']['amount']
        if tracks:
            grade["tracks"] = tracks
    if settings:
        grade['wholeTuning'] = settings['tuning']
        if settings.get('colonies'):
            grade['colonies'] = settings['colonies']
    report("Только цвет · Подготовка экспорта")
    # Экспортируем картинку в исходном размере. Если дорожка совместима с MP4,
    # переносим её без перекодирования. Для PCM из MOV предусмотрен AAC.
    with tempfile.TemporaryDirectory(prefix=".aqualens-color-", dir=out.parent) as folder:
        video = Path(folder)/"image.mp4"
        subprocess.run([trim, "--full", source, video, codec], check=True,
                       input=json.dumps(grade, allow_nan=False).encode())
        report("Только цвет · Сохранение звука")
        cmd = [root/"video/bin/ffmpeg", "-nostdin", "-n", "-v", "error",
               "-i", video, "-i", source, "-map", "0:v:0", "-map", "1:a?", "-c:v", "copy"]
        for audio in ("copy", "aac"):
            target = Path(folder)/(audio+".mp4")
            result = subprocess.run(cmd + ["-c:a", audio, "-movflags", "+faststart", target])
            if result.returncode == 0:
                target.rename(out)
                return
        raise ValueError("Не удалось сохранить дорожки исходной записи")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop_processing)
    if sys.argv[1] == '--preview':
        grade = reef_grade(sys.argv[2], float(sys.argv[3]), 'reefVivid')
        Path(sys.argv[4]).write_text(json.dumps(grade, allow_nan=False))
    elif sys.argv[1] == '--colony':
        from survey import cv2
        from corals import trace_selection
        start, end, anchor, *box = map(float, sys.argv[4:11])
        outline = list(map(float, sys.argv[11:])) or None
        keys = trace_selection(root/'video/bin/ffmpeg', sys.argv[2], start, end, anchor, box, cv2, outline)
        Path(sys.argv[3]).write_text(json.dumps(keys, allow_nan=False))
    else:
        settings = json.load(sys.stdin) if sys.argv[-1] == '--settings' else None
        correct(sys.argv[1], float(sys.argv[2]), *sys.argv[3:7], settings=settings)
