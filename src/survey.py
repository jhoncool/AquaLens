"""Лёгкий проход по видео. В модель попадает только выборка с настоящими PTS."""
from dataclasses import dataclass, replace
from io import BytesIO
import math
import re
import subprocess as sp
import tempfile

import numpy as np
from PIL import Image

import corals
import details
import subjects

# OpenCV есть не у всех установок агента. Без него остаётся фазовая корреляция.
try:
    import cv2
except (ImportError, OSError):
    cv2 = None

W, H = 320, 180


@dataclass
class Probe:
    at: float
    # R/G, доля R < 5, G05/G50/G95, доля синей воды, B/G, тени и пересветы в процентах.
    color: list[float]
    movement: float = 0.0  # смещение фона за секунду в долях ширины
    sharpness: float = 0.0
    change: float = 0.0  # отличие от соседней пробы
    cut: bool = False
    activity: float = 0.  # локальные изменения на фоне движения камеры
    light: tuple = (0., 0., 0., 0.)  # зелёная вода, темнота, пятно света, взвесь
    corals: list | None = None
    detail: subjects.Detail | None = None
    accents: list | None = None


def conditions(r, g, b, sharpness):
    """Независимые мягкие признаки. Тёмная сцена может содержать яркий луч."""
    y = .21*r + .72*g + .07*b
    low, mid, high, peak = np.percentile(y, [5, 50, 95, 99.5])
    # Зеленоватая вода должна занимать заметную часть изображения.
    green = ((g > b*1.10) & (g > r*1.27) & (g > 26)).mean()
    dim = clamp((64-mid)/45) * clamp((88-low)/54)
    spot = clamp((peak-mid-74)/68) * clamp((105-mid)/68) * clamp((peak-118)/65)
    haze = (clamp((102-(high-low))/76) * clamp((mid-35)/46)
            * clamp((.32-sharpness)/.2) * clamp((218-mid)/45))
    return tuple(round(float(z), 4) for z in (clamp((green-.18)/.65), dim, spot, haze))


def local_activity(delta):
    """Изменение небольшой области относительно остальных ячеек кадра."""
    blocks = delta.reshape(9, 10, 16, 10).mean(axis=(1, 3))
    # Не повышаем приоритет ни сплошной вспышки, ни одиночного пикселя шума.
    return clamp((np.partition(blocks.ravel(), -3)[-3] - np.median(blocks) - 3)/38)


def camera_shift(a, b):
    """Движение основной части кадра, не сумма движений всех рыб."""
    h, w = a.shape
    if cv2 is not None:
        try:
            p = cv2.goodFeaturesToTrack(a, maxCorners=80, qualityLevel=.012, minDistance=7)
            if p is not None and len(p) >= 8:
                q, keep, _ = cv2.calcOpticalFlowPyrLK(a, b, p, None, winSize=(15, 15), maxLevel=2)
                if keep is not None and int(keep.sum()) >= 6:
                    shifts = (q-p)[keep.ravel() > 0, 0]
                    ds = np.median(shifts, axis=0)
                    spread = np.median(np.linalg.norm(shifts-ds, axis=1))
                    return min(1., float((np.linalg.norm(ds)+.4*spread) / w))
        except cv2.error:
            pass
    # Неизвестное направление на гладкой воде не означает резкую панораму.
    if min(float(a.std()), float(b.std())) < 2:
        return 0.
    f = np.fft.rfft2(a) * np.fft.rfft2(b).conj()
    corr = np.fft.irfft2(f / np.maximum(1e-6, abs(f)), s=(h, w))
    y, x = np.unravel_index(corr.argmax(), corr.shape)
    return math.hypot(min(x, w-x), min(y, h-y))/w if corr[y, x] > .055 else 0.


def picture_bounds(frame):
    """Общая система координат для цвета и движения, без полей миниатюры."""
    ys, xs = np.nonzero(np.any(frame > 3, axis=2))
    if not len(ys):
        return 0, 0, frame.shape[1], frame.shape[0]
    return int(xs.min()), int(ys.min()), int(xs.max()+1), int(ys.max()+1)


def measure(frame, previous, bounds=None):
    # Учитываем только изображение без полей и полосы даты. Нули внутри кадра сохраняем.
    left, top, right, bottom = bounds or picture_bounds(frame)
    area = frame[top:bottom, left:right]
    area = area[:max(1, int(.94 * len(area)))]
    r, g, b = area[::2, ::2].astype(np.float32).transpose(2, 0, 1)
    signal = g > 25
    if signal.mean() < .08:
        signal = np.ones_like(g, dtype=bool)
    green = max(1., float(g[signal].mean()))
    rg = 100*r[signal].mean()/green
    bg = 100*b[signal].mean()/green
    water = (b > g*1.12) & (g > 50) & (r < g*.75)
    color = [round(float(v), 2) for v in (
        rg, 100*(r < 5).mean(), *np.percentile(g, [5, 50, 95])/2.55,
        100*water.mean(), bg, 100*(g < 30).mean(), 100*(g > 246).mean())]
    small = np.array(Image.fromarray(area).convert('L').resize((160, 90), Image.Resampling.BILINEAR))
    x = small.astype(np.float32)
    lap = 4*x[1:-1, 1:-1]-x[2:, 1:-1]-x[:-2, 1:-1]-x[1:-1, 2:]-x[1:-1, :-2]
    sharpness = float(abs(lap).mean() / max(12., float(x.std())))
    p = Probe(0., color, sharpness=sharpness, light=conditions(r, g, b, sharpness))
    if previous is not None:
        delta = abs(x-previous)
        p.activity = local_activity(delta)
        p.change = float(delta.mean()/255.)
        # После чтения PTS переведём сдвиг между пробами в скорость.
        p.movement = camera_shift(previous, small)
    return p, small


def candidate_indices(points, count, calm=True, actions=False):
    """Оставляем и спокойные события. Один кандидат из каждого участка записи."""
    if not points:
        return []
    n = min(len(points), max(1, count))
    detail = max(.035, float(np.median([p.sharpness for p in points])))
    marked = subjects.confirmed(points,risk) if actions else set()
    result = []
    for group in np.array_split(np.arange(len(points)), n):
        mid = (group[0]+group[-1])*.5

        def merit(i):
            p = points[i]
            neighbors = points[max(0, i-2):i+3]
            motion = sum(risk(v) for v in neighbors)/len(neighbors)
            # Отдельное движение полезно даже на неподвижном общем плане.
            event = .43*p.activity/(1+motion) if actions and not p.cut else 0.
            return (event + (1.35 if i in marked else 0.) + .3*min(1.4, p.sharpness / detail)
                    + .2*min(.9, p.change*8)
                    - (.72 if calm else .25)*motion
                    - .25*abs(i-mid)/len(group) - .4*(p.color[3] < 8))

        result.append(int(max(group, key=merit)))
    return result


def neighbors(points, index, seconds=.85):
    """Не показываем чужую сцену как начало или завершение действия."""
    before = after = index
    while (before > 0 and not points[before].cut
           and points[index].at-points[before-1].at <= seconds+.05):
        before -= 1
    while (after+1 < len(points) and not points[after+1].cut
           and points[after+1].at-points[index].at <= seconds+.05):
        after += 1
    return before, index, after


def survey(ffmpeg, file, duration, count, calm=True, sequences=None):
    """Последовательное декодирование и ограниченный набор миниатюр для модели."""
    rate = 4 if duration <= 240 else 2
    vf = (f"select='isnan(prev_selected_t)+gt(floor(t*{rate}+0.0001),"
          f"floor(prev_selected_t*{rate}+0.0001))',"
          f"scale={W}:{H}:force_original_aspect_ratio=decrease:flags=bilinear,"
          f"format=rgb24,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,showinfo=checksum=0")
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "info", "-nostats",
           "-threads", "5", "-i", file, "-map", "0:v:0", "-an", "-vf", vf,
           "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads", "1", "-f", "rawvideo", "-"]
    accents = []
    previous = None
    points, offsets, detections, bounds = [], [], [], []
    # Малые JPEG во временном файле освобождают память для локальной модели.
    with tempfile.TemporaryFile() as log, tempfile.TemporaryFile() as spool:
        proc = sp.Popen(cmd, stdout=sp.PIPE, stderr=log)
        try:
            while True:
                buf = proc.stdout.read(W*H*3)
                if not buf:
                    break
                if len(buf) != W*H*3:
                    raise ValueError("Получена неполная проба видео")
                frame = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
                bounds.append(picture_bounds(frame))
                point, previous = measure(frame, previous, bounds[-1])
                points.append(point)
                ambient = blue_excess(point.color) > .06 and point.light[1] < .6 and point.light[2] < .26
                left, top, right, bottom = bounds[-1]
                if sequences is not None and ambient:
                    point.detail = subjects.detail(frame[top:bottom, left:right],cv2)
                accents.append(details.regions(frame[top:bottom, left:right], cv2))
                detections.append(corals.candidates(frame[top:bottom, left:right], cv2) if ambient else [])
                offsets.append(spool.tell())
                Image.fromarray(frame).save(spool, format="JPEG", quality=91)
            if proc.wait(timeout=15) or not points:
                raise ValueError("Не удалось прочитать кадры записи")
        finally:
            proc.stdout.close()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        log.seek(0)
        times = [float(m[1]) for line in log if b"showinfo" in line
                 if (m := re.search(rb"\bpts_time:\s*([-+0-9.eE]+)", line))]
        if len(times) != len(points) or not all(math.isfinite(x) for x in times):
            raise ValueError("Не удалось прочитать время кадров")
        for i, p in enumerate(points):
            p.at = max(0., min(duration, times[i]))
            if i:
                dt = max(.01, times[i]-times[i-1])
                p.movement /= dt
                prev = points[i-1]
                p.cut = (p.change > .19 and
                         (abs(p.color[3]-prev.color[3]) > 20 or abs(p.color[0]-prev.color[0]) > 35))
        def read(i):
            spool.seek(offsets[i])
            end = offsets[i+1] if i+1 < len(points) else None
            jpg = spool.read(end-offsets[i] if end else -1)
            return Image.open(BytesIO(jpg)).convert('RGB')

        def luminance(i):
            return np.asarray(read(i).crop(bounds[i]).convert("L"))

        details.follow(points, accents, luminance, cv2)
        if any(detections):
            corals.follow(points, detections, luminance, cv2)

        picks = []
        marked = subjects.confirmed(points,risk) if sequences is not None else set()
        for i in candidate_indices(points, count, calm, actions=sequences is not None):
            anchor = read(i)
            point = points[i]
            if point.detail and i not in marked:
                point = replace(point, detail=None)
            picks.append((point, anchor))
            if sequences is not None:
                sequences.append([(points[j].at, anchor if j == i else read(j))
                                  for j in neighbors(points, i, 1. if rate == 2 else .75)])
    return points, picks


def risk(p):
    """Стоимость резкого перемещения. Всплеск важнее плавного ведения объекта."""
    return (min(1.8, max(0., p.movement-.08)*5.5) +
            min(.9, max(0., p.change-.08)*6) + 2.*p.cut)


def steady_window(points, start, frames, center, low, high, fps=30, action=False, protect=None):
    """Опора внутри окна. Коротко подрезаем край, если сдвиг не убирает рывок."""
    span = frames / fps
    if not points or span < 1:
        return start, frames
    nearby = [(p.at, risk(p)) for p in points
              if max(low, center-span)-.3 <= p.at <= min(high, center+span)+.3]
    if not nearby:
        return start, frames
    margin = min(1.1, .30*span) if action else min(.48, .18*span)
    before, after = min(margin, max(0., center-low)), min(margin, max(0., high-center))
    if protect:
        first, last = protect
        if low <= first <= center <= last <= high and last-first+.5 <= span:
            pad = min(.45,(span-(last-first))/2)
            before = min(center-low,center-first+pad)
            after = min(high-center,last-center+pad)

    def options(length):
        seconds = length / fps
        lo = max(low, center+after-seconds)
        hi = min(high-seconds, center-before)
        if hi < lo - 1e-6:
            return
        target = start + (span-seconds)*.5
        count = 1+math.ceil(max(0., hi-lo)*6)
        times = np.linspace(lo, hi, count).tolist() + [target]
        for t in times:
            t = max(lo, min(hi, round(t*fps)/fps))
            scores = [v for at, v in nearby if t+.01 < at < t+seconds]
            if not scores:
                continue
            scores.sort(reverse=True)
            worst = scores[:max(1, len(scores)//5)]
            cost = (sum(scores)/len(scores) + .72*sum(worst)/len(worst)
                    + .13*abs(t-target)/span + .85*(frames-length)/frames)
            yield cost, t, length, scores[0]

    best = min(options(frames), default=None)
    if best is None:
        return start, frames
    # Не жертвуем временем на рассматривание животного ради малых улучшений.
    if best[3] > .90 and span > 3.5:
        max_trim = min(frames-3*fps, round(frames*.38), fps*3)
        for trim in range(max(1, fps//4), max_trim+1, max(1, fps//4)):
            best = min(best, min(options(frames-trim), default=best))
    return best[1], best[2]


def clamp(x, lo=0., hi=1.):
    return max(lo, min(hi, float(x)))


def local_color(color, base):
    """Осторожная оценка в пределах пробы. Ручные профили сюда не попадают."""
    rg, floor, low, mid, high, blue, bg, dark, clipped = color
    loss = clamp((95.-rg)/82.)
    severe = loss * clamp((floor-12)/65.)
    water = clamp(blue/85.)
    darkness = max(clamp((27-low)/24), clamp(dark/38))
    bright = max(clamp((high-87)/13), clamp(clipped/22))
    usable = clamp((mid-4)/22) * (1-.65*clamp((mid-80)/18))
    # При уже нейтральном кадре не накладываем сильный второй баланс белого.
    amount = (.82 * (.92*loss + .06*severe) + .18*base['amount']) * usable
    warmth = (.58*base['warmth'] + .12*severe - .12*water - .09*bright) * loss
    shade = .62*base['water'] + (.05 + .08*water - .003*(bg-103)) * loss
    contrast = .52*base['contrast'] + .21 + .13*loss + .08*water
    exposure = .5*base['exposure'] + clamp((54-mid)*.009, -.08, .13)*loss
    return [clamp(amount), clamp(warmth, -.33, .35), clamp(shade, -.35, .40),
            clamp(contrast*(1.-.68*darkness-.19*bright), .05, .87),
            clamp(base['detail']*(1.-.54*darkness), 0., .49),
            clamp(exposure+.06*darkness-.06*bright, -.16, .2)]


def blue_excess(color):
    """Разность B/G и единицы только при систематической потере красного."""
    rg, floor, _, mid, _, water, bg, _, _ = color
    # Голубая деталь на нейтральном фоне не меняет баланс всего видео.
    loss = clamp((68-rg)/48) * clamp((water+.4*floor-8)/42)
    return clamp(bg/100-1., 0., .85) * loss * clamp((mid-4)/18)


LIGHT_FIELDS = ('green', 'dim', 'spot', 'haze', 'blue')
COLOR_FIELDS = ('amount', 'warmth', 'water', 'contrast', 'detail', 'exposure')


def grade_for_interval(points, start, span, original):
    """Независимые параметры плана и поправки по абсолютным секундам исходника."""
    base = dict(original)
    if not points or base.get('amount', 0.) <= 0.:
        return base
    selected = [p for p in points if start <= p.at < start+span]
    if not selected:
        selected = [min(points, key=lambda p:abs(p.at-start-span/2))]
    elif span < .25:
        selected = selected[:1]
    target = np.array([local_color(p.color, base) + list(p.light) + [blue_excess(p.color)]
                       for p in selected])
    green, dim, spot, haze = target[:, 6:10].T
    target[:, 0] *= (1-.16*dim) * (1-.10*green)
    target[:, 1] *= 1-.55*green
    target[:, 3] *= 1-.18*dim
    target[:, 4] *= (1-.47*haze)*(1-.26*dim)
    target[:, 5] += .055*dim - .04*spot
    # Симметричный фильтр без задержки. Через резкую смену сцены не смешиваем.
    soft = target.copy()
    borders = [0]+[i for i, p in enumerate(selected) if i and p.cut]+[len(selected)]
    for lo, hi in zip(borders, borders[1:]):
        for i in range(lo, hi):
            local = target[max(lo, i-2):min(hi, i+3)]
            soft[i] = .25*target[i]+.75*np.median(local, axis=0)
        segment = soft[lo:hi].copy()
        for i in range(lo, hi):
            j = i-lo
            soft[i] = segment[max(0, j-1):j+2].mean(axis=0)
            # Баланс воды меняется медленнее движения героя и светового пятна.
            window = segment[max(0, j-4):j+5]
            soft[i, 10] = np.median(window[:, 10])
            # При движении луча не переключаем баланс теней вслед за бликами.
            soft[i, 8] = window[:, 8].mean()
    mid = np.median(soft, axis=0)
    mid[0] = max(mid[0], float(soft[:, 0].max())*.36)
    base.update({k:round(float(v), 4) for k, v in zip(COLOR_FIELDS, mid)})
    def light(row):
        return dict(zip(LIGHT_FIELDS, map(float, np.round(row[6:], 4))))
    base["light"] = light(mid)
    base.pop("corals", None)
    base.pop("accents", None)
    if len(soft) < 2 or mid[0]<.002:
        if len(selected) == 1 and selected[0].accents:
            base["accents"] = selected[0].accents
        if len(selected) == 1 and selected[0].corals:
            base["corals"] = selected[0].corals
        return base
    # Прореживаем только освещение. Для движения нужны все замеры и по
    # одной пустой пробе с обеих сторон, иначе маска растянется на соседние кадры.
    stride = max(1, math.ceil(len(selected)/900))
    keys = []
    for i, (p, v) in enumerate(zip(selected, soft)):
        if (i%stride and i+1 < len(selected) and not p.cut and not selected[i+1].cut
                and not (selected[i-1].corals or p.corals or selected[i+1].corals)
                and not (selected[i-1].accents or p.accents or selected[i+1].accents)):
            continue
        # Сила масштабируется, поэтому нулевая позиция ползунка всегда отключает базу.
        deltas = {k: round(float(x), 5) for k, x in zip(COLOR_FIELDS[1:], (v-mid)[1:])}
        keys.append(dict(at=round(p.at, 6), cut=p.cut, light=light(v),
                         scale=round(float(v[0]/mid[0]), 5), **deltas))
        if p.accents:
            keys[-1]["accents"] = p.accents
        if p.corals:
            keys[-1]["corals"] = p.corals
    base['curve'] = keys
    return base
