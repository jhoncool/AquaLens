"""Find small details worth a second, larger look in the local scout pass.

The detector supplies only a crop. It never labels a species, chooses a tint
or paints a mask. The visual scout still has to confirm the subject.
"""
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Detail:
    kind: str
    strength: float
    x: float
    y: float


def detail(frame, cv):
    if cv is None or min(frame.shape[:2]) < 36:
        return None
    h,w = frame.shape[:2]
    r,g,b = frame[:int(.93*h)].astype(np.int32).transpose(2,0,1)
    water = (b-g > 39) & (g > 65) & (r < 24)
    sea = water.mean()
    if sea < .1:
        return None
    if sea > .70:
        # Several successive reversals in the horizontal green gradient,
        # surrounded by blue water. Exclude relief and the date strip.
        open_water = cv.blur(water.astype(np.float32),(38,32))
        bars = np.zeros_like(g,dtype=np.float32)
        for step in (1,2):
            edges = g[:,step:]-g[:,:-step]
            a,b2 = edges[:,step:],edges[:,:-step]
            turning = (a*b2 < -480) & (np.minimum(abs(a),abs(b2)) > 14)
            # An isolated spot creates two opposed edges. A stripe train
            # creates at least three successive changes in direction.
            run = turning[:,:-2*step] & turning[:,step:-step] & turning[:,2*step:]
            bars[:,step:-step] += .10*turning
            bars[:,2*step:-2*step] += run
        marks = bars * ((b > 147) & (open_water > .93))
        votes = cv.boxFilter(marks,-1,(12,8),normalize=False,
                             borderType=cv.BORDER_CONSTANT)
        peak,(x,y) = cv.minMaxLoc(votes)[1::2]
        if peak >= 2:
            strength = min(1.,peak/7)*min(1.,sea/.97)*min(1.,y/7,(w-x)/7,x/7)
            return Detail('bars',float(round(strength,4)),x/w,y/h)
    # Small separated remnants of warm colour, rather than one broad
    # olive surface. Reject both tiny compression noise and large patches.
    mask = ((g > 65) & (g < 190) & (g-b > 3) & (r >= 16) & (r*4 < g*3))
    _,_,stats,centers = cv.connectedComponentsWithStats(mask.astype(np.uint8),connectivity=8)
    hits = [(min(int(n),48),x,y) for (_,_,sw,sh,n),(x,y) in zip(stats[1:],centers[1:])
            if n >= 5 and 2 <= sw <= 26 and 2 <= sh <= 19
            and .28 < sw/sh < 5 and n/(sw*sh) > .19]
    if len(hits) < 7:
        return None
    mass = sum(hit[0] for hit in hits)
    if mass < 110:
        return None
    # Centre on a dense group, so that the magnification contains more
    # than one isolated bright tip. Bound the number of comparisons.
    strongest = sorted(hits,reverse=True)[:32]
    def neighbors(item):
        _,x,y = item
        return sum(value for value,u,v in strongest if abs(u-x) < .14*w and abs(v-y) < .14*h)
    _,x,y = max(strongest,key=neighbors)
    return Detail('warm',min(1.,mass/770),float(x/w),float(y/h))


def confirmed(points, motion=None):
    """One best anchor per visual cue, persistent over neighbouring probes."""
    best = {}
    for i,p in enumerate(points):
        mark = p.detail
        if mark is None or p.cut or mark.strength < .32:
            continue
        same = [q.detail.strength for q in points[max(0,i-2):i+3]
                if not q.cut and q.detail and q.detail.kind == mark.kind and abs(q.at-p.at) < .7]
        if len(same) < 3:
            continue
        value = .67*mark.strength+.33*float(np.median(same))
        # When the pattern fills the crop for several probes, prefer its
        # clearest appearance over the first probe in a camera sweep.
        if motion is not None:
            value -= .09*min(2.,max(0.,motion(p)-.4))
        if value > best.get(mark.kind,(.55,None))[0]:
            best[mark.kind] = value,i
    return {index for _,index in best.values()}
