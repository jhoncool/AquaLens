"""Анализ кадров. По умолчанию используется локальный Qwen через Pi."""

import json
import math
import os
from pathlib import Path
import signal
import subprocess as sp
import sys
import tempfile

from PIL import Image

import astra
import omlx_session
from survey import grade_for_interval, survey


def stop_processing(*_):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise SystemExit(143)


root = Path(os.environ.get('AQUALENS_AGENT_DIR', Path.home() / 'Library/Application Support/AquaLens'))
here = Path(__file__).resolve().parent


def sample_count(duration, options):
    if not options:
        return 6
    step = options['hold'] if options['mode'] == 'photos' else options['clip']
    return max(6, min(24, 3*math.ceil(duration / max(3, step*1.5))))


def analyze_full(file, duration):
    return analyze(file, duration, full=True)


def analyze(file, duration, options=None, full=False):
    n = min(8, max(1, math.ceil(duration/8))) if full else sample_count(duration, options)
    points, picks = survey(root/'video/bin/ffmpeg', file, duration, n,
                           not options or options.get('calm', True))
    n = len(picks)
    sheet = Image.new('RGB', (960, 180*math.ceil(n/3)))
    for i, (_, image) in enumerate(picks):
        sheet.paste(image, (i%3*320, i//3*180))
    rows = [[round(x) for x in pt.color[:6]] for pt, _ in picks]
    prompt = ('Chronological measurements [R/G, lost red, G05, G50, G95, water] in percent — '
              + json.dumps(rows))
    if options:
        mode = {'mixed':'video and optional stills', 'video':'video only',
                'photos':'stills only'}[options['mode']]
        prompt += f""" Editing request. There are {n} samples over {duration:.2f} s in three columns.
Total reel budget across sources {options['seconds']} s. Mode — {mode}. Target shot {options['clip']} s. Hold stills for {options['hold']} s.
Pick up to {min(n,12)} distinct moments. Mark an opener and a closing shot if suitable. Include subject and reef coordinates.
Author's creative brief as a JSON string — """ + json.dumps(options['prompt'], ensure_ascii=False)
    elif full:
        prompt += (f' Color correction only. Map {n} views in reading order, 3 per row. '
                   'Include picks with one area proposal per view as specified in the mapping section.')
    else:
        prompt += ' Color correction only. Return color settings and reason in Russian. Omit picks.'
    skill = (here/'underwater-grade/SKILL.md').read_text()
    answer = ask(skill, prompt, [sheet], parse_grade, timeout=300 if options else 180)
    if options:
        answer['_points'] = points
        answer['_times'] = [pt.at for pt, _ in picks]
        return answer
    if full:
        answer['_anchors'] = [pt.at for pt, _ in picks]
        answer['_cuts'] = [pt.at for pt in points if pt.cut]
    return grade_for_interval(points, 0., duration, answer)


def parse_grade(d):
    if d.get('profile') not in ('deep', 'medium', 'shallow'):
        return None
    bounds = dict(amount=(0, 100), warmth=(-50, 50), water=(-50, 50), contrast=(0, 90), detail=(0, 60), exposure=(-40, 40))
    if not all(type(d.get(k)) in (int, float) and lo<=d[k]<=hi for k, (lo, hi) in bounds.items()):
        return None
    return dict(picks=d.get('picks', []), profile=d['profile'],
                reason=str(d.get('reason', ''))[:180], **{k: d[k]/100 for k in bounds})


def ask(skill, prompt, sheets, parse, timeout=180, direct=False, *, list_field=None):
    """Маршрут задаёт только приложение, никогда не план или ответ модели."""
    agent = os.environ.get("AQUALENS_AGENT", "qwen")
    if agent not in ("qwen", astra.MODEL):
        raise ValueError("Неизвестный агент")
    with tempfile.TemporaryDirectory(prefix='aqualens-') as folder:
        images = []
        for i, sheet in enumerate(sheets):
            image = Path(folder)/f'frames-{i}.jpg'
            sheet.save(image, quality=92)
            images.append(image)
        if agent == astra.MODEL:
            out = astra.complete(Path(folder), images, skill, prompt, timeout)
        elif direct:
            try:
                out = omlx_session.complete(skill, prompt, images, timeout, root)
            except TimeoutError:
                raise
            except (OSError, omlx_session.HTTPException, RuntimeError, KeyError, IndexError, TypeError) as error:
                raise LocalReplyError("Локальный oMLX не смог завершить анализ") from error
        else:
            out = local_reply(skill, prompt, ['@'+str(path) for path in images], timeout)
    return decode_reply(out, parse, list_field=list_field)


class LocalReplyError(RuntimeError):
    """Процесс локального Qwen завершился без пригодного для чтения ответа."""


def local_reply(skill, prompt, images, timeout):
    cmd = [root/'llm/bin/python', root/'start.py', '--print', '--no-session', '--no-tools',
           '--no-extensions', '--no-mcp', '--no-context-files', '--no-skills',
           '--no-prompt-templates', '--thinking', 'off', '--system-prompt', skill,
           *images, prompt]
    proc = sp.Popen(cmd, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.PIPE, text=True, start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=timeout)
    except (sp.TimeoutExpired, SystemExit, KeyboardInterrupt):
        # Останавливаем свой процесс запуска. Он сам освобождает только свой сервер.
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=65)
        raise
    if proc.returncode:
        raise LocalReplyError("Локальный агент не смог завершить анализ")
    return out


def decode_reply(out, parse, *, list_field=None):
    # Some local models omit the envelope on lists of events or votes.
    # Only allow a complete top-level list for roles that explicitly opt in.
    if list_field:
        text = out.strip()
        if text.startswith('```') and text.endswith('```'):
            text = text.split('\n', 1)[-1][:-3].strip()
        if text.startswith('['):
            rows = json.loads(text)
            result = parse({list_field: rows})
            if result is not None:
                return result
            raise ValueError("Не удалось прочитать список агента")
    decoder = json.JSONDecoder()
    for idx in reversed(range(len(out))):
        if out[idx] == '{':
            try:
                d = decoder.raw_decode(out[idx:])[0]
            except ValueError:
                continue
            if isinstance(d, dict):
                result = parse(d)
                if result is not None:
                    return result
    raise ValueError("Не удалось прочитать ответ агента")


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, stop_processing)
    print(json.dumps(analyze(sys.argv[1], float(sys.argv[2])), ensure_ascii=False))
