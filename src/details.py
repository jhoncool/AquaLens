"""Short, verified search regions for local colour keys, in source coordinates."""
from dataclasses import dataclass
import math

import numpy as np


@dataclass(frozen=True)
class Region:
    kind: str
    x: float
    y: float
    width: float
    height: float
    confidence: float


def regions(frame, cv):
    """Find compact warm flanks and groups of cool markings. Never tint the box."""
    if cv is None or min(frame.shape[:2]) < 36:
        return []
    h, w = frame.shape[:2]
    r, g, b = frame.astype(np.float32).transpose(2, 0, 1)
    hue = g - b
    local = hue - cv.GaussianBlur(hue, (0, 0), 6)
    # A faint red remnant and a local deficit of blue are complementary.
    # Reject highlights, dark seams, flat green casts and the camera clock.
    valid = (g > 49) & (g < 202)
    valid[int(.94*h):, int(.68*w):] = False
    warm = valid & (hue > -5) & (((r > 10) & (hue > 8) & (r < g*.75))
                                | (local > 24) | (hue > 55))
    cool = valid & (hue < -12) & (local < -15) & (b < 245)

    def components(mask):
        _, labels, stats, centers = cv.connectedComponentsWithStats(mask.astype('uint8'))
        for i, (x, y, width, height, n) in enumerate(stats[1:], 1):
            if n < 4 or min(width, height) < 2 or n < .29*width*height:
                continue
            if not .18 < width/height < 5.5:
                continue
            yield tuple(map(int, (x, y, width, height, n))), centers[i], labels[y:y+height, x:x+width] == i

    hits = []
    for (x, y, width, height, n), (cx, cy), mask in components(warm):
        if width > .14*w or height > .21*h or n < 6:
            continue
        def mean(field):
            return float(field[y:y+height, x:x+width][mask].mean())
        # A long line along a branch is not a school. Prefer compact cores.
        score = min(1., max(mean(local)/48, mean(hue)/75, mean(r)/44))
        if score < .37:
            continue
        hits.append(Region('fish', cx/w, cy/h, (width+5)/w, (height+5)/h,
                           score*min(1., n/12)))
    # A single blue fleck could just be water between branches. Require a
    # repeated pattern on a relatively smooth surface around the flecks.
    dots = np.zeros((h, w), np.uint8)
    for (x, y, width, height, n), (cx, cy), mask in components(cool):
        if max(width, height) <= 10 and n <= 52:
            dots[int(cy), int(cx)] = 1
    if dots.sum() >= 5:
        count = cv.boxFilter(dots, cv.CV_32F, (42, 36), normalize=False,
                             borderType=cv.BORDER_CONSTANT)
        texture = cv.blur(abs(g-cv.blur(g, (5, 5))), (25, 25))
        ground = cv.blur(hue, (19, 19))
        group = (count >= 6) & (texture < 8) & (abs(ground) < 16)
        for (x, y, width, height, n), _, _ in components(group):
            if n > 90 and width < .72*w and height < .85*h:
                hits.append(Region('pattern', (x+width/2)/w, (y+height/2)/h,
                                   (width+24)/w, (height+22)/h, min(1., n/480)))
    # Under a torch a relatively large patch retains red. Keep it separate
    # from a clipped beam. Individual stripes are keyed at native resolution.
    lamp = valid & (r > 55) & (r > .48*g) & (r < g) & (abs(hue) < 29)
    for (x, y, width, height, n), _, _ in components(lamp):
        if .004*w*h < n < .19*w*h and width < .58*w and height < .65*h:
            hits.append(Region('pattern', (x+width/2)/w, (y+height/2)/h,
                               (width+12)/w, (height+10)/h, .85))
    return sorted(hits, key=lambda t: (t.kind == 'pattern', t.confidence, t.width*t.height),
                  reverse=True)[:32]


def motion(previous, current, hits, cv):
    """Predict centres only if the forward and reverse flows agree."""
    if not hits or previous is None or previous.shape != current.shape:
        return {}
    h, w = previous.shape
    src = np.float32([[p.x*w, p.y*h] for p in hits]).reshape(-1, 1, 2)
    try:
        dst, ok, _ = cv.calcOpticalFlowPyrLK(previous, current, src, None)
        back, good, _ = cv.calcOpticalFlowPyrLK(current, previous, dst, None)
    except cv.error:
        return {}
    return {i: (float(x/w), float(y/h)) for i, (x, y) in enumerate(dst[:, 0])
            if ok[i, 0] and good[i, 0] and np.linalg.norm(back[i]-src[i]) < 2.5
            and np.linalg.norm(dst[i]-src[i]) < .18*max(w, h)}


def follow(points, detections, read, cv):
    """Match one to one. Only positions measured in adjacent probes survive."""
    if cv is None or not any(detections):
        return
    previous, image, tracks = [], None, []
    confirmed = []
    for i, hits in enumerate(detections):
        if points[i].cut or (i and points[i].at-points[i-1].at > .65):
            previous = []
        frame = read(i) if hits else None
        predictions = motion(image, frame, previous, cv) if hits and previous else {}
        choices = []
        for j, p in enumerate(previous):
            x, y = predictions.get(j, (p.x, p.y))
            for k, q in enumerate(hits):
                if p.kind != q.kind:
                    continue
                size = (p.width*p.height)/(q.width*q.height)
                if not .25 < size < 4:
                    continue
                distance = math.hypot((x-q.x)/(p.width+q.width), (y-q.y)/(p.height+q.height))
                if distance < (.52 if j in predictions else .34):
                    choices.append((distance + .075*abs(math.log(size)), j, k))
        used, current = set(), [None]*len(hits)
        for _, j, k in sorted(choices):
            if j not in used and current[k] is None:
                current[k] = tracks[j]
                used.add(j)
        for k, p in enumerate(hits):
            if current[k] is None:
                current[k] = []
            track = current[k]
            track.append((i, k, p))
            if len(track) == 2:
                confirmed.append(track)
        previous, image, tracks = hits, frame, current

    for track in confirmed:
        if len(track) == 2 and min(t.confidence for _, _, t in track) < .58:
            continue
        identifier = track[0][0]*32 + track[0][1]
        for j, (i, _, item) in enumerate(track):
            if points[i].accents is None:
                points[i].accents = []
            adjacent = track[max(0, j-1):j+2]
            strength = sum(t.confidence for _, _, t in adjacent)/len(adjacent)
            points[i].accents.append(dict(id=identifier, kind=item.kind,
                                         x=round(float(item.x), 4), y=round(float(item.y), 4),
                                         w=round(item.width, 4), h=round(item.height, 4),
                                         strength=round(strength, 3)))
    for p in points:
        if p.accents:
            p.accents.sort(key=lambda a: (a['kind'] == 'pattern', a['strength']), reverse=True)
            p.accents = p.accents[:16]
