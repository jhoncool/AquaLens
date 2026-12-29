"""Поиск небольших тёплых колоний на пробах исходной подводной записи."""

import math

import numpy as np


def candidates(frame, cv):
    """Кандидаты в долях изображения без полей. Яркая одиночная рыба не повод красить риф."""
    h, w = frame.shape[:2]
    if min(w, h) < 48 or cv is None:
        return []

    # Ограниченно нормализуем экспозицию по светлой части исходного кадра.
    # Цвет, добавленный балансом белого или фильтром, в расчёт не попадает.
    white = np.clip(np.percentile(frame[:, :, 1], 95), 175, 245)
    r, g, b = (frame.astype(np.float32)*np.float32(220/white)).transpose(2, 0, 1)

    def pool(channel):
        # Окна 8 на 8 с шагом 2. Ветви не пропадают, переходя через границу ячейки.
        return cv.boxFilter(channel, -1, (8, 8))[4:h-3:2, 4:w-3:2]

    def ramp(a):
        return np.clip(a, 0, 1)

    # Меньшее собственное значение тензора структуры. Один контрастный
    # край даёт большой перепад лишь вдоль одной оси.
    dy, dx = np.gradient(g)
    xx, yy, xy = map(pool, (dx*dx, dy*dy, dx*dy))
    texture = np.sqrt(np.maximum(0, xx+yy-np.hypot(xx-yy, 2*xy)))
    light, tint = pool(g), pool(b-g)
    busy = (ramp((texture-9)/5)*ramp((light-54)/16)*ramp((142-light)/31)
            * ramp((tint-5)/5)*ramp((25-tint)/6)*ramp((43-pool(r))/16))
    # Выделяем слабый остаток красного в средних тонах. В светлых
    # точках нейтральной поверхности красный растёт вместе с зелёным.
    red = ramp((r-3-np.maximum(g-82, 0)*.45)/14)
    mid = ramp((g-51)/24)*ramp((190-g)/40)
    score = pool(red*mid)*busy
    score[-5:, int(.70*score.shape[1]):] = 0  # дата
    kernel = cv.getStructuringElement(cv.MORPH_ELLIPSE, (5, 5))
    groups = cv.morphologyEx((score > .08).astype(np.uint8), cv.MORPH_CLOSE, kernel)
    count, labels, bounds, _ = cv.connectedComponentsWithStats(groups)
    found = []
    for i in range(1, count):
        col, row, width, height, size = map(int, bounds[i])
        if (size < 20 or size < .35*width*height or min(width, height) < 4
                or not .36 < width/height < 3.2 or width*height*4 > .085*w*h):
            continue
        # Восстанавливаем границы объединения исходных окон с учётом шага.
        x, y = 2*col, 2*row
        dx, dy = 2*width+6, 2*height+6
        # На границе окна часто видна вода или соседняя колония.
        rect = np.s_[y+2:y+dy-2, x+2:x+dx-2]
        local = g[rect]
        body = (local > 75) & (local < 160)
        warm = r[rect] > 4+.5*(local-80)
        # Требуем повторяемого оттенка на фактурных ветвях. Блики на
        # грунте и широкие полосы на теле рыбы дают другой разброс цвета.
        cells = np.s_[row:row+height, col:col+width]
        if ((local > 188).mean() > .06 or local.mean() > 121
                or np.count_nonzero(body & warm) < .27*max(1, np.count_nonzero(body))
                or np.std(b[rect]-local) > 8 or texture[cells].mean() < 12):
            continue
        part = labels[cells] == i
        value = score[cells][part].mean()*math.sqrt(size/9)*min(1., texture[cells][part].mean()/21)
        found.append((float(value), (x+dx/2)/w, (y+dy/2)/h, dx/w, dy/h))
    return sorted(found, reverse=True)[:5]


def _overlap(a, b):
    x, y, w, h = a[-4:]
    u, v, s, t = b[-4:]
    dx = max(0, min(w, s, (w+s)/2-abs(x-u)))
    dy = max(0, min(h, t, (h+t)/2-abs(y-v)))
    return dx*dy/math.sqrt(w*h*s*t)


def _project(cv, before, after, box, *, with_transform=False):
    """Перенос по согласованному движению ветвей и их ближайшего окружения."""
    if before.shape != after.shape:
        return None
    height, width = before.shape
    units = np.array([width, height, width, height])
    x, y, w, h = box*units
    # Окружение помогает при частичном выходе за край или перекрытии рыбой.
    mask = np.zeros_like(before)
    cv.ellipse(mask, (round(x), round(y)), (round(.9*w), round(.9*h)), 0, 0, 360, 255, -1)
    p = cv.goodFeaturesToTrack(before, 128, .01, 3, mask=mask, blockSize=5)
    if p is None or len(p) < 6:
        return None
    flow = dict(winSize=(11, 11), maxLevel=3)
    q, ok, error = cv.calcOpticalFlowPyrLK(before, after, p, None, **flow)
    back, found, _ = cv.calcOpticalFlowPyrLK(after, before, q, None, **flow)
    keep = ((ok[:, 0] > 0) & (found[:, 0] > 0) & (error[:, 0] < 26)
            & (np.linalg.norm(back-p, axis=2)[:, 0] < 1.5))
    if keep.sum() < 6:
        return None
    transform, inliers = cv.estimateAffinePartial2D(p[keep], q[keep], ransacReprojThreshold=2.)
    if transform is None or inliers.sum() < max(6, .30*keep.sum(), .14*len(p)):
        return None
    scale = np.hypot(*transform[:, 0])
    u, v = transform @ [x, y, 1.]
    if not (.78 < scale < 1.27 and transform[0, 0] > .9*scale
            and math.hypot(u-x, v-y) < .22*max(width, height)):
        return None
    # Когда центр уже за кадром, движение в основном измеряется по
    # окружению. Снижаем вес такой оценки, чтобы не следовать за рыбой.
    edge = min(x/w, (width-x)/w, y/h, (height-y)/h)
    trust = min(1., max(.15, (edge+.20)/.60))
    projected = np.array([u, v, w*scale, h*scale])/units
    result = box + trust*(projected-box)
    return (result, transform) if with_transform else result


def _track_boxes(points, track, read, cv):
    times = [points[i].at for i, _ in track]
    _, xs, ys, widths, heights = np.array([v for _, v in track]).T
    # Видимая часть у края не должна сжимать маску до узкой полоски.
    w, h = np.percentile(widths, 65)*1.09, np.percentile(heights, 70)*1.16
    # Если кадр обрезает группу, её видимый центр смещён внутрь кадра.
    # Оцениваем центр по противоположному, полностью видимому краю.
    def centers(values, sizes, length):
        left, right = values-sizes/2, values+sizes/2
        return np.where(left < .01, right-length/2,
                        np.where(right > .99, left+length/2, values))
    xs, ys = centers(xs, widths, w), centers(ys, heights, h)
    first, last = track[0][0], track[-1][0]
    boxes = {}
    for i in range(first, last+1):
        at = points[i].at
        x, y = np.interp(at, times, xs), np.interp(at, times, ys)
        boxes[i] = np.array([x, y, w, h])
    if cv is None or read is None:
        return boxes

    anchor, _ = max(track, key=lambda row: row[1][0])
    # Идём и назад по исходнику. Цвет в начале появления определяется
    # также более поздними кадрами, где ветви уже хорошо видны.
    for step in (-1, 1):
        at = anchor
        before = read(anchor)
        while 0 <= at+step < len(points):
            i = at+step
            if (points[max(i, at)].cut or abs(points[i].at-points[at].at) > .65
                    or points[i].at < times[0]-6 or points[i].at > times[-1]+6):
                break
            after = read(i)
            try:
                box = _project(cv, before, after, boxes[at])
            except cv.error:
                box = None
            if first <= i <= last:
                # Измерения удерживают центр от накопления ошибки потока.
                if box is not None and _overlap(box, boxes[i]) > .25:
                    boxes[i] = .8*box + .2*boxes[i]
            else:
                if box is None:
                    break
                x, y, bw, bh = box
                if (bw > .5 or bh > .5 or bw*bh > .16 or bw < .5*w or bw > 2*w
                        or x+bw/2 < 0 or x-bw/2 > 1 or y+bh/2 < 0 or y-bh/2 > 1):
                    break
                boxes[i] = box
            before, at = after, i
    return boxes


def follow(points, detections, read=None, cv=None):
    """Одна палитра для всей траектории. На склейке сбрасываем соответствия."""
    tracks, current = [], []
    for i, options in enumerate(detections):
        if points[i].cut:
            current = []
        current = [t for t in current if i-t[-1][0] <= 2 and points[i].at-points[t[-1][0]].at <= .65]
        for option in options:
            match, track = max(((_overlap(t[-1][1], option), t) for t in current if t[-1][0] != i),
                               default=(0, None), key=lambda pair: pair[0])
            if match < .38:
                track = []
                tracks.append(track)
                current.append(track)
            track.append((i, option))

    # Сначала выбираем самую устойчивую группу. Не прыгаем на следующую
    # из-за краткого блика и не меняем палитру при перекрытии рыбой.
    used = set()
    for track in sorted(tracks, key=lambda t: sum(row[1][0] for row in t), reverse=True):
        first, last = track[0][0], track[-1][0]
        if len(track) < 4 or points[last].at-points[first].at < .74:
            continue
        scores = [v[0] for _, v in track]
        if np.median(scores) < .29 or max(scores) < .49 or used.intersection(range(first, last+1)):
            continue
        boxes = _track_boxes(points, track, read, cv)
        if used.intersection(boxes):
            continue
        used.update(boxes)
        for i, (x, y, w, h) in boxes.items():
            outline = []
            for k in range(12):
                angle = k*math.pi/6
                outline.extend((round(float(x+w*.5*math.cos(angle)), 5),
                                round(float(y+h*.5*math.sin(angle)), 5)))
            points[i].corals = [dict(id=first, outline=outline, strength=1.)]


def colony_shape(frame, box, cv, outline=None):
    """One connected canopy per selection. The drag is a seed, never a paint mask."""
    height, width = frame.shape[:2]
    units = np.array([width, height])
    x, y, w, h = np.array(box)*np.tile(units, 2)
    seed = np.zeros((height, width), np.uint8)
    r, g, b = frame.astype(np.float32).transpose(2, 0, 1)
    if outline is not None:
        # A freehand boundary lets the user separate two touching colonies.
        pts = np.asarray(outline)
        if (not 6 <= pts.size <= 1024 or pts.size % 2
                or not ((pts >= 0) & (pts <= 1)).all()):
            raise ValueError('Неверный контур')
        polygon = np.rint(pts.reshape(-1, 2)*units).astype(np.int32)
        cv.fillPoly(seed, [polygon], 1)
    else:
        cv.ellipse(seed, (round(x), round(y)), (round(.5*w), round(.5*h)), 0, 0, 360, 1, -1)
    if seed.sum() < 12:
        raise ValueError('Слишком маленькая область')

    # Relative exposure and texture in two directions. A single silhouette
    # or a bright patch of featureless sand cannot seed a branching colony.
    texture = cv.cornerMinEigenVal(g, 7, ksize=3)
    reference = min(np.percentile(g, 92), np.percentile(g[seed > 0], 90)+15)
    threshold = float(np.clip(.78*reference, 68, 165))
    body = ((g > threshold) & (texture > 56) & (b-g < 36) & (g-b < 48))
    if outline is None:
        # Close the holes between branches, break thin bridges to neighbours.
        density = cv.blur(body.astype(np.float32), (11, 11))
        dense = (density > .32).astype(np.uint8)
        # The gap fill must be narrower than the bridges removed above,
        # otherwise a shared rocky base reconnects neighbouring crowns.
        dense = cv.morphologyEx(dense, cv.MORPH_OPEN,
                                cv.getStructuringElement(cv.MORPH_ELLIPSE, (11, 11)))
        dense = cv.morphologyEx(dense, cv.MORPH_CLOSE,
                                cv.getStructuringElement(cv.MORPH_ELLIPSE, (7, 7)))
        n, labels = cv.connectedComponents(dense)
        hits = np.bincount(labels[seed > 0], minlength=n)
        if n < 2 or hits[1:].max() < max(8, seed.sum()*.12):
            return None
        selected = (labels == hits[1:].argmax()+1).astype(np.uint8)
        # Restore the outside tips once we know which crown they belong to.
        seed = cv.dilate(selected, cv.getStructuringElement(cv.MORPH_ELLIPSE, (13, 13)))
        contours, _ = cv.findContours(seed, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
        polygon = max(contours, key=cv.contourArea)

    # Store just one shape on the anchor, relative to the moving box.
    tolerance = .85
    while True:
        points = cv.approxPolyDP(polygon, tolerance, True).reshape(-1, 2)
        if len(points) <= 32:
            break
        tolerance *= 1.3
    lo, hi = points.min(axis=0), points.max(axis=0)
    if len(points) < 3 or min(hi-lo) < 2 or cv.contourArea(points) < 10:
        return None
    surface = body & (seed != 0)
    if surface.sum() < 8:
        surface = (g >= np.median(g[seed != 0])) & (seed != 0)
    def middle(channel):
        return round(float(np.median(channel[surface])/255), 5)
    contour = dict(points=np.round((points-lo)/(hi-lo), 5).reshape(-1).tolist(),
                   light=middle(g), blue=middle(b-g), red=middle(r))
    bounds = np.concatenate(((hi+lo)/2/units, (hi-lo)/units))
    return bounds, contour


def _occlusions(frame, neighbors, box, cv):
    """Compact moving foreground seen against registered, textured branches."""
    if not neighbors:
        return []
    h, w = frame.shape[:2]
    green = frame[:, :, 1].astype(np.float32)
    hue = frame[:, :, 2]-green
    errors = []
    for neighbor, transform in neighbors:
        other = cv.warpAffine(neighbor, transform, (w, h),
                              flags=cv.WARP_INVERSE_MAP | cv.INTER_LINEAR,
                              borderMode=cv.BORDER_REPLICATE).astype(np.float32)
        delta = .7*abs(other[:, :, 1]-green) + abs(other[:, :, 2]-other[:, :, 1]-hue)
        errors.append(cv.blur(delta, (5, 5)))
    # Movement of the camera is already removed. Keep only compact smooth
    # flanks that differ from the reef on both sides of the sampled time.
    change = np.minimum.reduce(errors)
    texture = cv.blur(abs(green-cv.blur(green, (5, 5))), (5, 5))
    score = np.clip((change-16)/16, 0, 1)*np.clip((15-texture)/10, 0, 1)
    moving = (cv.blur(score, (5, 5)) > .23).astype(np.uint8)
    _, _, stats, centers = cv.connectedComponentsWithStats(moving)
    x, y, width, height = box
    found = []
    for (left, top, dx, dy, size), (cx, cy) in zip(stats[1:], centers[1:]):
        if (size < 7 or size < .22*dx*dy or dx > w*.27 or dy > h*.32
                or abs(cx/w-x) > .54*width or abs(cy/h-y) > .54*height):
            continue
        # Pack normalised corners into four bytes per exclusion for saved plans.
        corners = [left/w, top/h, (left+dx)/w, (top+dy)/h]
        found.append((size, [round(255*float(v)) for v in corners]))
    return [v for _, bounds in sorted(found, reverse=True)[:16] for v in bounds]


def trace_selection(ffmpeg, source, start, end, anchor, box, cv, outline=None):
    """Trace a single connected colony in both directions up to cuts or lost motion."""
    import subprocess
    if cv is None:
        raise ValueError("Для отслеживания колонии нужен OpenCV")
    if not 0 <= start <= anchor <= end or len(box) != 4 or not all(0 < n <= 1 for n in box):
        raise ValueError("Неверная область коралла")
    w, h, rate = 320, 180, 6
    # Sample relative to the user's frame, including an anchor for a still.
    # The upper bound is 145 small RGB samples regardless of source length.
    steps = min(72, int((anchor-start)*rate))
    begin = anchor - steps/rate
    count = steps + 1 + min(72, int((end-anchor)*rate))
    cmd = [ffmpeg, '-nostdin', '-v', 'error', '-ss', str(begin), '-i', str(source),
           '-vf', f'fps={rate}:round=up,scale={w}:{h}:flags=bilinear,format=rgb24',
           '-frames:v', str(count), '-an', '-f', 'rawvideo', '-']
    data = subprocess.check_output(cmd, timeout=100)
    frames = np.frombuffer(data, np.uint8).reshape(-1, h, w, 3)
    if len(frames) <= steps:
        raise ValueError("Нет опорного кадра")
    selection = colony_shape(frames[steps], box, cv, outline)
    if selection is None:
        return None
    box, contour = selection
    gray = [cv.cvtColor(frame, cv.COLOR_RGB2GRAY) for frame in frames]

    neighbors = {steps: []}

    def key(i, rect):
        at = anchor if i == steps else round(anchor + (i-steps)/rate, 6)
        result = dict(at=at, **dict(zip(('x', 'y', 'w', 'h'), (round(float(v), 6) for v in rect))))
        exclusions = _occlusions(frames[i], neighbors[i], rect, cv)
        if exclusions:
            result['exclusions'] = exclusions
        return result

    positions = {steps: box}
    for direction in (-1, 1):
        rect = box
        i = steps
        while 0 <= i+direction < len(gray):
            j = i+direction
            if cv.absdiff(cv.blur(gray[i], (7, 7)), cv.blur(gray[j], (7, 7))).mean() > 45:
                break
            try:
                motion = _project(cv, gray[i], gray[j], rect, with_transform=True)
            except cv.error:
                break
            if motion is None:
                break
            projected, transform = motion
            x, y, dx, dy = projected
            if not (0 < x < 1 and 0 < y < 1 and .45 < dx/box[2] < 2.25):
                break
            if outline is None:
                # Reacquire only the same surface. In particular, a crown
                # cropped by the frame can reveal new branches during a pan.
                detection = colony_shape(frames[j], projected, cv)
                if detection is not None:
                    measured, color = detection
                    if (_overlap(projected, measured) > .74
                            and abs(color['light']-contour['light']) < .12
                            and abs(color['blue']-contour['blue']) < .08):
                        projected = .62*projected+.38*measured
            neighbors[i].append((frames[j], transform))
            neighbors[j] = [(frames[i], cv.invertAffineTransform(transform))]
            rect, i = projected, j
            positions[i] = rect
    keys = [key(i, positions[i]) for i in sorted(positions)]
    contour['atStart'] = keys[0]['at']-start < 1/rate
    contour['atEnd'] = end-keys[-1]['at'] < 1/rate
    return dict(path=keys, contour=contour)
