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

from analyze import ask, here, root, scan, stop_processing
from reel import FPS, Moment, Shot, render, report


def audio_level(item):
    if not item["audio"]:
        return None
    # Короткая проба нужна только для оценки тишины. Аудио в модель не передаётся.
    data = sp.run([root/"video/bin/ffmpeg", "-nostdin", "-v", "error", "-ss",
                   str(max(0, item["duration"]/2 - 2)), "-i", item["path"], "-t", "4",
                   "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                  capture_output=True, timeout=25).stdout
    if not data:
        return None
    rms = np.sqrt(np.mean((np.frombuffer(data, dtype="<i2").astype(float)/32768)**2))
    return round(20 * math.log10(max(.00001, rms)))


def collect(inputs):
    samples = {}
    stats = []
    # Больше проб для длинных записей. Сохраняем представительство всех файлов.
    for index, item in enumerate(inputs):
        report(f"Кадры и цвет · {index+1} из {len(inputs)}")
        duration = item["duration"]
        count = max(6, min(24, 3*math.ceil(duration/5), 3*max(2, 16//len(inputs))))
        sheet, rows = scan(item["path"], duration, count)
        colors = np.median([row for row in rows if row], axis=0).astype(int).tolist()
        stats.append(dict(V=index+1, duration=round(duration, 2), color=colors, dB=audio_level(item)))
        for i, row in enumerate(rows):
            if row is None:
                continue
            x, y = i%3*320, i//3*180
            thumb = sheet.crop((x, y, x+320, y+180))
            samples[len(samples)+1] = (index, duration*(i+.5)/count, thumb)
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
    samples, stats = collect(inputs)
    report("Агент выбирает сюжет и размечает зоны…")
    skill = (here/"underwater-grade/director.md").read_text()
    prompt = ("Параметры исходников. dB — примерный уровень звука, null — без звука. "
              + json.dumps(stats, ensure_ascii=False)
              + f"\nМаксимум {options['seconds']} с, можно короче. "
              + "Пожелания автора (пустая строка означает свободный выбор) — "
              + json.dumps(options["prompt"], ensure_ascii=False))
    if not options["prompt"].strip() and len(inputs)>1:
        prompt += f"\nСделай обзор всех {len(inputs)} источников. Сохрани разнообразие животных и рифов, по возможности по одному моменту из каждого файла. Проверь охват всех листов миниатюр."
    reply = ask(skill, prompt, contact_sheets(samples),
                lambda d: d if isinstance(d.get("cuts"), list) and d["cuts"] else None,
                timeout=300)
    return assemble(inputs, samples, options["seconds"], reply, stats)


def box(value):
    if not isinstance(value, list) or len(value) != 4 or not all(
            type(x) in (int, float) and math.isfinite(x) for x in value):
        return []
    scale = 1000 if max(value) > 100 else 100
    v = [min(1, max(0, x/scale)) for x in value]
    return v if v[2]-v[0] >= .025 and v[3]-v[1] >= .025 else []


def color(values):
    names = ["amount", "warmth", "water", "contrast", "detail", "exposure"]
    limits = [(0,100), (-50,50), (-50,50), (0,90), (0,60), (-40,40)]
    if not isinstance(values, list) or len(values) != 6 or not all(
            type(x) in (int, float) and math.isfinite(x) for x in values):
        values = [0]*6
    return {k: max(lo, min(hi, x))/100 for k,x,(lo,hi) in zip(names, values, limits)}


def preview(image):
    data = BytesIO()
    image.resize((192,108), Image.Resampling.LANCZOS).save(data, quality=81, format="JPEG")
    return base64.b64encode(data.getvalue()).decode("ascii")


def caption(text, fallback, length):
    # Иногда модель смешивает языки внутри названия. Не угадываем вид животного.
    if not isinstance(text, str) or re.search("[a-zA-Z]", text) or not re.search("[а-яА-ЯёЁ]", text):
        return fallback
    return " ".join(text.split())[:length]


def assemble(inputs, samples, limit, reply, stats=None):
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
        if type(length) not in (int,float) or not math.isfinite(length) or length <= 0:
            continue
        source, center, image = samples[key]
        duration = inputs[source]["duration"]
        photo = item.get("kind") == "photo"
        focus = item.get("focus")
        if focus not in ("single", "school", "reef", "water"):
            focus = "water"
        subject = box(item.get("box")) if focus in ("single","school") else []
        reef = box(item.get("reef"))
        if focus == "reef" and not reef:
            reef = box(item.get("box"))
        frames = round(max(1 if photo else 2, min(5 if photo else 15, length))*FPS)
        if not photo:
            frames = min(frames, int(duration*FPS))
        if frames < 1:
            continue
        grade = color(grades.get(str(source+1)) if isinstance(grades,dict) else None)
        # Страховка для почти потерянного красного. Не усиливаем тени в тёмной сцене.
        if stats and grade["amount"] > 0:
            ratio, floor, g05, mid, g95, water = stats[source]["color"]
            if ratio < 8 and floor > 70 and mid > 30:
                grade["amount"] = max(.91, grade["amount"])
                grade["warmth"] = max(.16, grade["warmth"])
                if g05 > 20 and g95 < 95:
                    grade["contrast"] = max(.70, grade["contrast"])
        seen.add(key)
        title = {"single": "Главный объект", "school": "Стая",
                 "reef": "Деталь рифа", "water": "Общий план"}[focus]
        rows.append(dict(source=source, center=center, photo=photo, frames=frames,
                         focus=focus, box=subject, reef=reef, grade=grade,
                         title=caption(item.get("title"), title, 60), thumbnail=preview(image)))
        if len(rows) == 30:
            break
    if not rows:
        raise ValueError("Агент не выбрал пригодные кадры")
    # Бюджет в кадрах. Сначала выделяем время финалу, сохраняя порядок остальных сцен.
    budget = max(5, min(180, int(limit))) * FPS
    total = sum(r["frames"] for r in rows)
    chosen = []
    for r in [rows[-1]] + rows[:-1]:
        if not budget:
            break
        frames = min(r["frames"], budget)
        if total > limit*FPS:
            frames = min(frames, max(FPS if r["photo"] else 2*FPS,
                                     round(r["frames"] * limit*FPS/total)))
        source, center = r["source"], r["center"]
        low, high = 0., inputs[source]["duration"]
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
        start = min(high-span, max(low, center - span*(0 if r["photo"] else .5)))
        r.update(start=max(0, start), span=span, frames=frames)
        chosen.append(r)
        budget -= frames
    if not chosen:
        raise ValueError("Нет подходящего интервала")
    chosen = chosen[1:] + chosen[:1]
    ending = reply.get("ending")
    sound = reply.get("sound") is True and any(
        inputs[r["source"]]["audio"] and not r["photo"] for r in chosen)
    summary = chosen[0]["title"]
    if len(chosen) > 1:
        summary += " → " + chosen[-1]["title"]
    return dict(summary=caption(reply.get("summary"), summary, 180),
                ending=ending if ending in ("fade","slow","cut") else "fade",
                sound=sound, shots=chosen)


def export_plan(inputs, options, proposal, out, trim):
    shots = []
    for row in proposal["shots"]:
        src, start, span = row["source"], row["start"], row["span"]
        if not (0 <= src < len(inputs) and start >= 0 and span > 0
                and start+span <= inputs[src]["duration"]+.001 and 0 < row["frames"] <= 15*FPS):
            raise ValueError("Изменился исходник")
        grade = dict(row["grade"])
        if not options["grade"]:
            grade["amount"] = 0
        if options["zones"]:
            grade["zones"] = {k:row[k] for k in ("focus","box","reef","center")}
            grade["zones"].update(subjectPower=options["subjectPower"], reefPower=options["reefPower"])
        m = Moment(src,row["center"],100,"main",row["photo"],grade)
        shots.append(Shot(m,start,span,row["frames"]))
    if not shots or sum(s.frames for s in shots)>180*FPS:
        raise ValueError("Неверная длительность плана")
    render(inputs, shots, out, trim, dict(options, mode="mixed"))


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop_processing)
    data = json.load(sys.stdin)
    if sys.argv[1] == "prepare":
        result = request_plan(data["inputs"],data["options"])
        with os.fdopen(os.open(sys.argv[2], os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600), "w") as f:
            json.dump(result, f, allow_nan=False)
    elif sys.argv[1] == "export":
        export_plan(data["inputs"],data["options"],data["proposal"],sys.argv[2],sys.argv[3])
