"""Пробы для анализа. Только локальные источники из явного выбора пользователя."""
from contextlib import contextmanager
from pathlib import Path
import subprocess
import tempfile

from PIL import Image

from boards import compact
from reel import FPS, zone_options


def zones_for(shot, options):
    if not options.get("zones", True) or shot.get("grade", {}).get("amount") == 0:
        return None
    hints = {key: shot[key] for key in ("focus", "box", "reef")}
    hints["accent"] = shot.get("accent", "neutral")
    if shot.get("actors"):
        hints["actors"] = shot["actors"]
    for name in ("habitat", "layers"):
        if shot.get(name):
            hints[name] = shot[name]
    return zone_options(hints, shot["center"], options)


def export_grade(shot, options):
    grade = dict(shot['grade'])
    if not options.get("grade", True):
        grade["amount"] = 0.
    if not options.get("adaptive", True):
        grade.pop("curve", None)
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
