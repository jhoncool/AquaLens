"""Общий план по всем записям и разметка подводных сцен."""

import base64
from io import BytesIO
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess as sp
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from analyze import ask, here, root, stop_processing
from survey import grade_for_interval, risk, steady_window, survey
from reel import FPS, Moment, Shot, areas, box, render, report
from proofs import export_grade, zones_for
from encounters import MAX_SCENES, film_limits
from pacing import boundaries


def audio_level(item, start=None, span=4):
    if not item["audio"]:
        return None
    # Короткая проба нужна только для оценки тишины. Аудио в модель не передаётся.
    data = sp.run([root/"video/bin/ffmpeg", "-nostdin", "-v", "error", "-ss",
                   str(max(0, item["duration"]/2 - 2) if start is None else start),
                   "-i", item["path"], "-t", str(span),
                   "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                  capture_output=True, timeout=25).stdout
    if not data:
        return None
    rms = np.sqrt(np.mean((np.frombuffer(data, dtype="<i2").astype(float)/32768)**2))
    return round(20 * math.log10(max(.00001, rms)))


def collect(inputs, calm=True):
    samples = {}
    stats = []
    # Больше проб для длинных записей. Сохраняем представительство всех файлов.
    for index, item in enumerate(inputs):
        report(f"Кадры и цвет · {index+1} из {len(inputs)}")
        duration = item["duration"]
        count = min(24, max(5, math.ceil(duration/2.25)), max(5, 72//len(inputs)))
        points, picks = survey(root/"video/bin/ffmpeg", item["path"], duration, count, calm)
        colors = np.median([p.color[:6] for p in points], axis=0).round().astype(int).tolist()
        rapid = []
        for i, p in enumerate(points):
            if risk(p) < .95:
                continue
            if rapid and p.at-rapid[-1][1] < .75:
                rapid[-1][1] = round(p.at, 1)
            else:
                previous = points[max(0, i-1)].at
                rapid.append([round(previous, 1), round(p.at, 1)])
        stats.append(dict(V=index+1, duration=round(duration, 2), color=colors,
                          dB=audio_level(item), quick=rapid[:16], _points=points))
        for p, thumb in picks:
            samples[len(samples)+1] = (index, p.at, thumb)
    if len(samples) > MAX_SCENES:
        # В быстром режиме один лист на всю поездку. Оставляем по кадру из
        # разных записей, затем дополняем лучшими оставшимися наблюдениями.
        candidates = []
        for key, (src, at, _) in samples.items():
            points = stats[src]['_points']
            p = min(points, key=lambda x: abs(x.at-at))
            score = min(1., p.sharpness) + .3*p.activity - (risk(p) if calm else 0.)
            candidates.append((score, key))
        order = [k for _, k in sorted(candidates, reverse=True)]
        selected = {}
        for key in order:
            selected.setdefault(samples[key][0], key)
        picks = list(selected.values())
        first = set(picks)
        picks.extend(k for k in order if k not in first)
        samples = {k:samples[k] for k in sorted(picks[:MAX_SCENES])}
    return samples, stats


def contact_sheets(samples):
    entries = list(samples.items())
    font = ImageFont.load_default(size=17)
    for offset in range(0, len(entries), 24):
        page = entries[offset:offset+24]
        sheet = Image.new("RGB", (960, 206*math.ceil(len(page)/3)), (19, 25, 35))
        pen = ImageDraw.Draw(sheet)
        for pos, (key, (source, time, image)) in enumerate(page):
            x, y = pos%3 * 320, pos//3 * 206
            sheet.paste(image, (x, y+26))
            pen.text((x+6, y+3), f"ID {key}     V{source+1}     t={time:.1f}s",
                     font=font, fill=(212, 255, 250))
        yield sheet


def request_plan(inputs, options):
    calm = options.get("calm", True)
    samples, stats = collect(inputs, calm)
    seconds, max_cuts = film_limits(options, len(inputs))
    public = [{k: v for k, v in st.items() if not k.startswith("_")} for st in stats]
    report("Агент выбирает сюжет и размечает зоны…")
    skill = (here/"underwater-grade/director.md").read_text()
    prompt = ("Source metadata. dB is an estimate, null means no audio. "
              + json.dumps(public, ensure_ascii=False)
              + ("\nCalm pace. Vary timing by action and scale. "
                 "Give the main subject time on screen. Avoid rapid movement in quick intervals."
                 if calm else "\nChoose a natural pace for the story.")
              + f"\nMaximum length {seconds} seconds, at most {max_cuts} cuts. A shorter reel is fine. "
              + "Author's creative brief as a JSON string — "
              + json.dumps(options["prompt"], ensure_ascii=False))
    if not options["prompt"].strip() and len(inputs) > 1:
        prompt += (f"\nReview all {len(inputs)} sources. Make an overview of the best encounters. "
                   "Skip weak or repetitive footage. Do not fill the entire time budget by default.")
    reply = ask(skill, prompt, contact_sheets(samples),
                lambda d: d if isinstance(d.get("cuts"), list) and d["cuts"] else None,
                timeout=420)
    return assemble(inputs, samples, seconds, reply, stats, calm=calm, max_cuts=max_cuts,
                    automatic=not options['prompt'].strip())


def color(values):
    names = ["amount", "warmth", "water", "contrast", "detail", "exposure"]
    limits = [(0, 100), (-50, 50), (-50, 50), (0, 90), (0, 60), (-40, 40)]
    if not isinstance(values, list) or len(values) != 6 or not all(
            type(x) in (int, float) and math.isfinite(x) for x in values):
        values = [0]*6
    return {k: max(lo, min(hi, x))/100 for k, x, (lo, hi) in zip(names, values, limits)}


def preview(image):
    data = BytesIO()
    image.resize((192, 108), Image.Resampling.LANCZOS).save(data, quality=81, format="JPEG")
    return base64.b64encode(data.getvalue()).decode("ascii")


_LOOKALIKES = str.maketrans("ABCEHKMOPTXaceopxy", "АВСЕНКМОРТХасеорху")


def caption(text, fallback, length):
    # Исправляем только визуально одинаковые латинские символы внутри русских слов.
    if isinstance(text, str):
        text = re.sub(r"[a-zA-Zа-яА-ЯёЁ]+",
                      lambda m: m[0].translate(_LOOKALIKES) if re.search("[а-яА-ЯёЁ]", m[0]) else m[0], text)
    # Остальные смешанные подписи заменяем безопасным названием.
    if (not isinstance(text, str) or not re.search("[а-яА-ЯёЁ]", text)
            or any(c.isalpha() and not re.match("[а-яА-ЯёЁ]", c) for c in text)):
        return fallback
    clean = " ".join(text.split())
    if len(clean) <= length:
        return clean
    short = clean[:length].rpartition(" ")[0].rstrip(" ,.–—-")
    return (short or clean[:length-1]) + "…"


def join_approaches(shots, stats, spare_frames, lead):
    """Одна цветовая кривая и одна маска при непрерывном приближении к объекту."""
    result = []
    for shot in shots:
        prev = result[-1] if result else None
        if (not prev or prev['source'] != shot['source'] or prev['photo'] or shot['photo']
                or prev['focus'] != shot['focus']):
            result.append(shot)
            continue
        end = prev['start'] + prev['span']
        gap = shot['start'] - end
        points = stats[shot['source']].get('_points', [])
        seam = [p for p in points if end-.3 <= p.at <= shot['start']+.3]
        if (not -.001 <= gap <= 1.2 or not seam
                or any(p.cut or risk(p) > 1.2 for p in seam)):
            result.append(shot)
            continue
        # Возвращаем пропущенные кадры только из непрерывного исходника.
        # Если лимит исчерпан, переносим оба края внутрь, сохраняя обе опоры.
        total = prev['frames'] + shot['frames']
        frames = total + min(spare_frames, max(0, math.floor(gap*FPS+1e-6)))
        if frames > 15*FPS:
            result.append(shot)
            continue
        span = frames/FPS
        start = prev['start'] + max(0., (shot['start']+shot['span']-prev['start']-span)/2)
        if start > prev['center'] or shot['center'] > start+span:
            result.append(shot)
            continue
        # Сохраняем главную опору или ту, где силуэт виден крупнее.
        def quality(s):
            rect = s['box']
            area = (rect[2]-rect[0])*(rect[3]-rect[1]) if rect else 0.
            return ((s['source'], s['center']) == lead, area)
        anchor = max([prev, shot], key=quality)
        result[-1] = dict(anchor, start=start, frames=frames, span=span)
        spare_frames -= frames-total
    return result


def fit_frames(rows, budget):
    """Резервируем минимум каждому эпизоду до распределения оставшегося времени."""
    requested = sum(row['frames'] for row in rows)
    if requested <= budget:
        return
    floors = [min(row['frames'], FPS if row['photo'] else 2*FPS) for row in rows]
    reserved = sum(floors)
    if reserved > budget:
        # В явном запросе может быть больше сцен, чем вмещает лимит даже
        # при минимальной длине. Оставляем прежний приоритет финала и порядка.
        for row, floor in zip(rows, floors):
            row['frames'] = max(floor, round(row['frames'] * budget/requested))
        return
    # Целочисленные накопленные доли не теряют по кадру при каждом округлении.
    extra, weight = budget-reserved, requested-reserved
    used = assigned = 0
    for row, floor in zip(rows, floors):
        used += row['frames'] - floor
        upto = used*extra // weight
        row['frames'] = floor + upto - assigned
        assigned = upto


def assemble(inputs, samples, limit, reply, stats=None, calm=True, max_cuts=MAX_SCENES,
             automatic=False, runs=None):
    """Модель выбирает порядок и акценты, код ограничивает время и проверяет пересечения."""
    rows = []
    seen = set()
    grades = reply.get("grades")
    for item in reply["cuts"]:
        if not isinstance(item, dict):
            continue
        key, length = item.get("id"), item.get("seconds")
        if type(key) != int or key not in samples or key in seen:
            continue
        if type(length) not in (int, float) or not math.isfinite(length) or length <= 0:
            continue
        source, center, image = samples[key]
        duration = inputs[source]["duration"]
        photo = not automatic and item.get("kind") == "photo"
        hints = areas(item)
        focus = hints["focus"]
        frames = round(max(1 if photo else 2, min(5 if photo else 15, length))*FPS)
        if not photo:
            frames = min(frames, int(duration*FPS))
        if frames < 1:
            continue
        grade = color(grades.get(str(source+1)) if isinstance(grades, dict) else None)
        seen.add(key)
        title = {"single": "Главный объект", "school": "Стая",
                 "reef": "Деталь рифа", "water": "Общий план"}[focus]
        anchor = item.get('anchor') if automatic else None
        rows.append(dict(source=source, center=center, photo=photo, frames=frames,
                         protected=runs.get(key) if runs else None,
                         anchor=anchor if type(anchor) in (float, int) and 0 < anchor < 1 else .5,
                         action=automatic and item.get('action') is True,
                         grade=grade, **hints,
                         title=caption(item.get("title"), title, 60), thumbnail=preview(image)))
        if len(rows) >= min(max_cuts, MAX_SCENES):
            break
    if not rows:
        raise ValueError("Агент не выбрал пригодные кадры")
    # Бюджет в кадрах. Сначала выделяем время финалу, сохраняя порядок остальных сцен.
    budget = max(5, min(180, int(limit))) * FPS
    # Заранее делим доступное время между соседними опорами одного файла.
    # Длинный финал больше не может поглотить соседнее действие.
    if automatic:
        for r in rows:
            src, at = r['source'], r['center']
            points = stats[src].get('_points', []) if stats else []
            low, high = boundaries(points, at, inputs[src]['duration'], FPS)
            for other in rows:
                if other['source'] != src:
                    continue
                t = other['center']
                if t < at:
                    low = max(low, (t+at)/2)
                elif t > at:
                    high = min(high, (t+at)/2)
            r['bounds'] = low, high
            r['frames'] = min(r['frames'], int((high-low)*FPS + 1e-6))
        usable = [r for r in rows if r['frames'] >= 1.5*FPS]
        rows = usable or [max(rows, key=lambda r: r['frames'])]
    fit_frames(rows, budget)
    chosen = []
    for r in [rows[-1]] + rows[:-1]:
        if not budget:
            break
        frames = min(r["frames"], budget)
        source, center = r["source"], r["center"]
        low, high = r.pop('bounds', (0., inputs[source]["duration"]))
        for old in chosen:
            if old["source"] != source:
                continue
            if old["start"] <= center < old["start"] + old["span"]:
                high = low
                break
            if old["center"] < center:
                low = max(low, old["start"]+old["span"])
            else:
                high = min(high, old["start"])
        if high-low < .1:
            continue
        if not r["photo"]:
            frames = min(frames, int((high-low)*FPS + 1e-6))
        if frames < (FPS if r["photo"] else 1.5*FPS) and chosen:
            continue
        span = min(.15, high-low) if r["photo"] else frames/FPS
        anchor = r.pop('anchor')
        start = min(high-span, max(low, center - span*(0 if r["photo"] else anchor)))
        points = stats[source].get("_points") if stats else None
        action = r.pop('action')
        protected = r.pop('protected')
        if calm and points and not r["photo"]:
            start, frames = steady_window(points, start, frames, center, low, high, FPS, action,
                                          protect=protected)
            span = frames / FPS
        r.update(start=max(0, start), span=span, frames=frames)
        chosen.append(r)
        budget -= frames
    if not chosen:
        raise ValueError("Нет подходящего интервала")
    chosen = chosen[1:] + chosen[:1]
    if stats:
        key = reply.get("lead")
        lead = samples[key][:2] if type(key) == int and key in samples else None
        chosen = join_approaches(chosen, stats, budget, lead)
        for shot in chosen:
            points = stats[shot["source"]].get("_points", [])
            shot["grade"] = grade_for_interval(points, shot["start"], shot["span"], shot["grade"])
    ending = reply.get("ending")
    sound = reply.get("sound") is True and any(
        inputs[r["source"]]["audio"] and not r["photo"] for r in chosen)
    summary = chosen[0]["title"]
    if len(chosen) > 1:
        summary += " → " + chosen[-1]["title"]
    return dict(summary=caption(reply.get("summary"), summary, 180),
                ending=ending if ending in ("fade", "slow", "cut") else "fade",
                sound=sound, shots=chosen)


def planned_shots(inputs, options, proposal):
    shots = []
    for row in proposal["shots"]:
        src, start, span = row["source"], row["start"], row["span"]
        if not (0 <= src < len(inputs) and start >= 0 and span > 0
                and start+span <= inputs[src]["duration"]+.001 and 0 < row["frames"] <= 15*FPS):
            raise ValueError("Изменился исходник")
        grade = export_grade(row, options)
        zones = zones_for(row, options)
        if zones:
            grade["zones"] = zones
        m = Moment(src, row["center"], 100, "main", row["photo"], grade)
        shots.append(Shot(m, start, span, row["frames"]))
    if not 1 <= len(shots) <= MAX_SCENES or sum(s.frames for s in shots)>180*FPS:
        raise ValueError("Неверная длительность плана")
    return shots


def export_plan(inputs, options, proposal, out, trim):
    shots = planned_shots(inputs, options, proposal)
    render(inputs, shots, out, trim, dict(options, mode="mixed"))


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop_processing)
    if sys.argv[1] in ("check-resolve", "check-resolve-quiet"):
        from resolve_agent.finish import check_connection
        print(json.dumps(check_connection(launch=sys.argv[1] == "check-resolve")))
        sys.exit(0)
    data = json.load(sys.stdin)
    if sys.argv[1] == "prepare":
        result = request_plan(data["inputs"], data["options"])
        with os.fdopen(os.open(sys.argv[2], os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600), "w") as f:
            json.dump(result, f, allow_nan=False)
    elif sys.argv[1] == "export":
        export_plan(data["inputs"], data["options"], data["proposal"], sys.argv[2], sys.argv[3])
    elif sys.argv[1] in ("auto", "auto-quiet"):
        from resolve_agent.finish import automatic
        queue = planned_shots(data["inputs"], data["options"], data["proposal"])
        automatic(data["inputs"], data["options"], queue, sys.argv[2], sys.argv[3],
                  launch=sys.argv[1] == "auto", manual_movie=data.get("manualMovie"),
                  studio=data.get("studio",{}))
    else:
        raise ValueError("Неизвестная команда")
