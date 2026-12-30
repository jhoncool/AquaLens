"""Пробы для анализа. Только локальные источники из явного выбора пользователя."""
from contextlib import contextmanager
from pathlib import Path
import subprocess
import tempfile

from PIL import Image

from boards import compact
from reel import FPS, freeze_lighting, zone_options


def reef_look(shot, options):
    if options.get("grade", True) and options.get("zones", True) and shot.get("habitat") != "wreck":
        return options.get("reefLook")


def zones_for(shot, options):
    if not options.get("zones", True) or shot.get("grade", {}).get("amount") == 0:
        return None
    hints = {key: shot[key] for key in ("focus", "box", "reef")}
    hints["accent"] = shot.get("accent", "neutral")
    if shot.get("actors"):
        hints["actors"] = shot["actors"]
    if shot.get("subject") or shot.get("title"):
        hints["subject"] = shot.get("subject") or shot["title"]
    for name in ("habitat", "layers"):
        if shot.get(name):
            hints[name] = shot[name]
    zones = zone_options(hints, shot["center"], options)
    if (shot.get("turtleLook") in ("seabed", "shell") and options.get("grade", True)
            and shot["focus"] == "single" and shot["box"] and len(hints.get("actors", [])) <= 1
            and zones["subjectPower"] > 0 and all(a["strength"] > 0 for a in hints.get("actors", []))):
        zones["turtleLook"] = shot["turtleLook"]
    if reef_look(shot, options):
        # Keep actor tracks but never apply a second tint over the new mask.
        zones["reefPower"] = 0.
    return zones


def export_grade(shot, options):
    grade = dict(shot['grade'])
    if shot.get('colorLocked') is True:
        grade['colorLocked'] = True
    grade.pop("reefLook", None)
    grade.pop("reefPower", None)
    grade.pop("faunaPower", None)
    grade.pop("vividFilm", None)
    grade.pop("detailMix", None)
    if options.get("grade", True) and options.get("zones", True):
        mix = shot.get("detailMix") or options.get("detailMix")
        if mix:
            grade["detailMix"] = mix
    else:
        grade.pop("colonies", None)
    if look := reef_look(shot, options):
        grade.update(reefLook=look, reefPower=options.get("reefPower", .40))
        grade["vividFilm"] = look == "reefVivid"
        grade["faunaPower"] = options.get("subjectPower", .85)
    if not options.get("grade", True):
        grade["amount"] = 0.
    if not options.get("adaptive", True):
        freeze_lighting(grade)
    return grade


def job(inputs, shot, times, grades, options=None):
    """Время опорного кадра и ключи коррекции заданы в секундах исходного файла."""
    item = inputs[shot['source']]
    last = max(0., item['duration'] - 1/FPS)
    return dict(path=item['path'], start=shot['start'], span=shot['span'],
                times=[min(last, max(0., t)) for t in times], grades=grades,
                zones=zones_for(shot, options) if options else None,
                stamp=options.get('stamp') if options else None)


@contextmanager
def render_proofs(trim, jobs):
    with tempfile.TemporaryDirectory(prefix='aqualens-review-') as folder:
        # Не передаём большой массив ключей в argv.
        subprocess.run([trim, '--proof', folder], input=compact(jobs).encode(),
                       stdout=subprocess.DEVNULL, check=True, timeout=90+15*len(jobs))

        def frame(shot, index, variant=0):
            with Image.open(Path(folder)/f'{shot}-{index}-{variant}.jpg') as im:
                return im.convert('RGB')
        yield frame


def sample_times(shot, fractions):
    if shot['photo']:
        return [shot['start']]
    span = max(0., shot['span'] - 1/FPS)
    return [shot['start'] + value*span for value in fractions]
