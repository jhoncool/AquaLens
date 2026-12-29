"""Планирование и сборка ролика. Все длительности плана считаются в кадрах."""

import json
import math
import signal
import subprocess as sp
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from analyze import analyze, root, sample_count, stop_processing
from survey import grade_for_interval, steady_window

FPS = 30


def report(text):
    print(text, flush=True)


@dataclass
class Moment:
    source: int
    center: float
    score: int
    role: str
    photo: bool
    grade: dict
    probes: list | None = None


@dataclass
class Shot:
    moment: Moment
    start: float
    span: float
    frames: int


def box(value):
    if not isinstance(value, list) or len(value) != 4 or not all(
            type(x) in (int, float) and math.isfinite(x) for x in value):
        return []
    scale = 1 if max(value) <= 1 else 1000 if max(value) > 100 else 100
    v = [min(1, max(0, x/scale)) for x in value]
    return v if v[2]-v[0] >= .025 and v[3]-v[1] >= .025 else []


def areas(item):
    """Один формат подсказок для общего плана и пользовательского монтажа."""
    focus = item.get("focus")
    if focus not in ("single", "school", "reef", "water"):
        focus = "water"
    subject = box(item.get("box")) if focus in ("single", "school") else []
    reef = box(item.get("reef"))
    if focus == "reef" and not reef:
        reef = box(item.get("box"))
    accent = item.get("accent")
    if accent not in ("warm", "neutral", "cool"):
        accent = "neutral"
    return dict(focus=focus, box=subject, reef=reef, accent=accent)


def zone_options(areas, center, settings):
    return dict(areas, center=center, subjectPower=settings.get("subjectPower", .85),
                reefPower=settings.get("reefPower", .40))


def candidates(inputs, settings):
    result = []
    for order, item in enumerate(inputs):
        duration = item["duration"]
        report(f"Агент анализирует видео {order + 1} из {len(inputs)}")
        grade = analyze(item["path"], duration, settings)
        picks = grade.pop("picks", [])
        if not settings["grade"]:
            grade["amount"] = 0
        points = grade.pop("_points", None)
        times = grade.pop("_times", None)
        n = len(times) if times else sample_count(duration, settings)
        seen = set()
        for pick in picks if isinstance(picks, list) else []:
            if not isinstance(pick, dict):
                continue
            i, score = pick.get("index"), pick.get("score")
            if type(i) != int or not 1 <= i <= n or i in seen:
                continue
            if type(score) != int or not 1 <= score <= 100:
                continue
            seen.add(i)
            role = pick.get("role")
            if role not in ("open", "main", "end"):
                role = "main"
            photo = settings["mode"] == "photos" or (
                settings["mode"] == "mixed" and pick.get("kind") == "photo")
            center = times[i-1] if times else (i - .5) * duration / n
            local = dict(grade)
            if settings.get("zones", True):
                hint = areas(pick)
                if hint["box"] or hint["reef"]:
                    local["zones"] = zone_options(hint, center, settings)
            result.append(Moment(order, center, score, role, photo, local, points))
        if not seen:
            report(f"Нет пригодных сцен в видео {order + 1}")
    return result


def plan(inputs, moments, settings):
    budget = settings["seconds"] * FPS
    chosen = []
    if not moments:
        raise ValueError("Нет подходящих сцен")
    # Защищаем развязку до распределения времени между остальными планами.
    final = max(moments, key=lambda m: (m.role == "end", m.role != "open",
                                       m.score + 12*m.center/inputs[m.source]["duration"]))
    others = sorted((m for m in moments if m is not final),
                    key=lambda m: (m.role == "open", m.role != "end", m.score), reverse=True)
    if settings["mode"] == "mixed" and all(m.photo for m in moments):
        final.photo = False

    def take(m, last=False):
        nonlocal budget
        duration = inputs[m.source]["duration"]
        photo = m.photo
        if photo and settings["mode"] == "mixed" and sum(c.moment.photo for c in chosen) >= 3:
            return False
        wanted = settings["hold"] if photo else settings["clip"]
        if last and not photo:
            wanted += 1
        frames = min(budget, wanted * FPS)
        if not photo:
            frames = min(frames, int(duration*FPS))
        if frames < (FPS if photo else 2*FPS) and chosen:
            return False
        span = min(.15, duration) if photo else frames/FPS
        # Оставляем больше времени после события в завершающем плане.
        start = max(0, min(duration-span, m.center - span*(0 if photo else .42 if last else .5)))
        for other in chosen:
            if other.moment.source != m.source:
                continue
            if start < other.start + other.span + .15 and start + span > other.start - .15:
                return False
        chosen.append(Shot(m, start, span, frames))
        budget -= frames
        return True

    take(final, True)
    # Сначала даём шанс каждому исходнику, затем добираем лучшие сцены.
    for fresh in (True, False):
        for m in others:
            if budget < FPS:
                break
            if fresh and any(c.moment.source == m.source for c in chosen):
                continue
            if any(c.moment is m for c in chosen):
                continue
            take(m)
    # Маленький остаток распределяем по доступным краям снятых сцен.
    # Расширяем без повторов, сохраняя исходную скорость и выбранный темп.
    for shot in chosen:
        if budget == 0 or shot.moment.photo:
            continue
        earlier = [s.start+s.span for s in chosen if s.moment.source == shot.moment.source
                   and s.start < shot.start]
        later = [s.start for s in chosen if s.moment.source == shot.moment.source
                 and s.start > shot.start]
        low = max(earlier, default=0)
        high = min(later, default=inputs[shot.moment.source]["duration"])
        extra = min(budget, 2*FPS, max(0, int((high-low-shot.span)*FPS)))
        shot.frames += extra
        budget -= extra
        shot.span = shot.frames/FPS
        shot.start = max(low, min(high-shot.span, shot.start-extra/(2*FPS)))
    body = sorted(chosen[1:], key=lambda c: (c.moment.role != "open", c.moment.source, c.start))
    if settings.get("calm", True):
        for shot in chosen:
            if shot.moment.photo or not shot.moment.probes:
                continue
            src = shot.moment.source
            same_file = [s for s in chosen if s.moment.source == src]
            left = max((s.start+s.span for s in same_file if s.start < shot.start), default=0.)
            right = min((s.start for s in same_file if s.start > shot.start),
                        default=inputs[src]["duration"])
            shot.start, shot.frames = steady_window(
                shot.moment.probes, shot.start, shot.frames, shot.moment.center, left, right, FPS)
            shot.span = shot.frames / FPS
    return body + [chosen[0]]


def wait_for_cut(process, path):
    """Allow a slow 4K ProRes export to finish while it is writing data."""
    previous = idle = 0
    # Before timing out, distinguish a stalled export from a heavy scene.
    # A second limit also bounds a broken encoder that never stops writing.
    for elapsed in range(30, 1801, 30):
        try:
            return process.wait(timeout=30)
        except sp.TimeoutExpired:
            size = path.stat().st_size if path.exists() else 0
            idle = 0 if size > previous else idle+30
            previous = size
            if idle >= 240 or elapsed >= 1800:
                raise sp.TimeoutExpired(process.args,elapsed) from None


def freeze_lighting(grade):
    # Motion samples share timestamps with the lighting curve. Fixing white
    # balance should not remove the moving fish that protect a selected reef.
    if ((grade.get('detailMix') or grade.get('colonies'))
            and any(k.get('accents') for k in grade.get('curve') or [])):
        grade['fixedLighting'] = True
    else:
        grade.pop('curve', None)


def cut_source(trim, item, shot, settings, src, *, original=False, camera=None):
    m = shot.moment
    if original:
        grade = dict(amount=0, warmth=0, water=0, contrast=0, detail=0, exposure=0)
    else:
        grade = grade_for_interval(m.probes, shot.start, shot.span, m.grade)
        if not settings.get("adaptive", True):
            freeze_lighting(grade)
    params = dict(grade, stamp=settings.get("stamp", "crop"))
    if camera:
        params['cameraPath'] = camera
    # Tracked colonies can exceed the process argument limit.
    command = [trim, item["path"], src, str(shot.start), str(shot.span), "-"]
    with tempfile.TemporaryFile() as payload:
        payload.write(json.dumps(params, allow_nan=False).encode())
        payload.seek(0)
        child = sp.Popen(command, stdin=payload)
    with child:
        try:
            code = wait_for_cut(child,Path(src))
        except BaseException:
            # Also propagate cancellation of the editor to the native helper.
            child.kill()
            raise
        if code:
            raise sp.CalledProcessError(code,command)


def cut_filters(chosen, k, item, settings, sound, *, apply_fade=True):
    shot = chosen[k]
    m = shot.moment
    last = k == len(chosen)-1
    frames = shot.frames
    length = frames/FPS
    vf = ("scale=1920:1080:flags=lanczos:force_original_aspect_ratio=decrease:force_divisible_by=2,"
          "pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,setpts=PTS-STARTPTS,fps=30,format=yuv420p")
    if m.photo:
        vf += ",trim=end_frame=1"
    vf += f",tpad=stop_mode=clone:stop={frames},trim=end_frame={frames}"
    fade = min(frames//2, {"fade": 30, "slow": 60, "cut": 0}[settings["ending"]])
    if apply_fade and last and fade:
        vf += f",fade=t=out:s={frames-fade-1}:n={fade}"
    audio = "0:a:0" if sound and item["audio"] and not m.photo else "1:a:0"
    attack = .12 if k == 0 or chosen[k-1].moment.source != m.source else .04
    release = (min(length/2, max(.35, fade/FPS)) if last else
               .12 if chosen[k+1].moment.source != m.source else .06)
    # Громкие выдохи могут быть на 20–30 дБ выше звука рифа.
    # Смягчаем только пики, не поднимая шум и тишину между ними.
    dynamics = ("acompressor=threshold=0.045:ratio=3:attack=12:release=400:knee=2.5,"
                if audio == "0:a:0" and not settings.get("prompt", "").strip() else "")
    af = (f"aresample=48000,asetpts=PTS-STARTPTS,{dynamics}apad,atrim=end_sample={frames*1600},"
          f"afade=t=in:d={min(length/2, attack)},afade=t=out:st={length-release}:d={release}")
    return vf, audio, af, fade if last else 0


def video_encoder(codec):
    return (["-c:v", "libx265", "-crf", "20", "-preset", "fast", "-tag:v", "hvc1",
                "-x265-params", "log-level=error:pools=6"] if codec == "hevc" else
               ["-c:v", "libx264", "-crf", "17", "-preset", "fast"])


def join_cuts(ff, base, parts, out, sound, codec):
    listing = base/"list.txt"
    listing.write_text("\n".join(parts)+"\n")
    report("Сохранение готового ролика…")
    audio_args = ["-c:a", "aac", "-b:a", "192k"] if sound else ["-an"]
    sp.run(ff+["-f", "concat", "-safe", "1", "-i", listing, "-c:v", "copy"] +
           audio_args+(["-tag:v", "hvc1"] if codec == 'hevc' else [])+
           ["-movflags", "+faststart", out], check=True, timeout=120)


def render(inputs, chosen, out, trim, settings):
    ff = [root/"video/bin/ffmpeg", "-v", "error", "-nostdin", "-n"]
    sound = settings["sound"] and any(
        not c.moment.photo and inputs[c.moment.source]["audio"] for c in chosen)
    encoder = video_encoder(settings.get('codec'))
    with tempfile.TemporaryDirectory(prefix="aquacut-") as folder:
        base = Path(folder)
        parts = []
        for k, shot in enumerate(chosen):
            m = shot.moment
            item = inputs[m.source]
            name = "стоп-кадр" if m.photo else "видео"
            report(f"Монтаж {k+1} из {len(chosen)} · {name}")
            src = base/f"cut{k}.mov"
            cut_source(trim, item, shot, settings, src)
            vf, audio, af, _ = cut_filters(chosen, k, item, settings, sound)
            part = base/f"p{k}.mov"
            # Звук кодируем в AAC один раз, чтобы стыки не накапливали задержку.
            sp.run(ff+["-i", src, "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                       "-map", "0:v:0", "-map", audio, "-vf", vf, "-af", af,
                       *encoder, "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                       "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", part],
                   check=True, timeout=180)
            src.unlink()
            parts.append("file "+part.name)
        join_cuts(ff,base,parts,out,sound,settings.get('codec'))


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop_processing)
    request = json.load(sys.stdin)
    inputs, options = request["inputs"], request["options"]
    selected = plan(inputs, candidates(inputs, options), options)
    render(inputs, selected, sys.argv[1], sys.argv[2], options)
