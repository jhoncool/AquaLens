"""Anchor maps. The model picks visible parts, never RGB values or pixel masks."""
from dataclasses import dataclass
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from boards import array, choice, integer
from reel import box

MATERIALS = ('reef', 'wreck', 'none')
PARTS = ('body', 'mark', 'protect', 'coral', 'metal')
MAX_PARTS = 3  # per track, including the habitat


@dataclass
class Patch:
    family: str
    xy: tuple
    rect: list
    rgb: list
    support: float

    def hint(self, number):
        return [number, *(round(v * 100) for v in self.xy), self.family]


def components(mask):
    """Group nearby flecks on a small bitmap. No external segmenter required."""
    # Connect scales or tips across a short gap. Measure only the original pixels.
    expanded = Image.fromarray(mask.astype('uint8')).filter(ImageFilter.MaxFilter(3))
    active = np.array(expanded)
    h, w = active.shape
    for row, col in zip(*np.nonzero(active)):
        if not active[row, col]:
            continue
        pending = [(int(row), int(col))]
        active[row, col] = 0
        pixels = []
        while pending:
            y, x = pending.pop()
            if mask[y, x]:
                pixels.append((y, x))
            for j, i in ((y-1, x), (y+1, x), (y, x-1), (y, x+1)):
                if 0 <= j < h and 0 <= i < w and active[j, i]:
                    active[j, i] = 0
                    pending.append((j, i))
        if len(pixels) >= 7:
            yield np.array(pixels).T


def contains(rect, pt):
    return bool(rect) and rect[0] <= pt[0] <= rect[2] and rect[1] <= pt[1] <= rect[3]


def markings(image, actors):
    """Look inside the actor at native proof resolution for thin bars and small spots."""
    w, h = image.size
    rgb = np.asarray(image, dtype=float)
    mean = np.asarray(image.filter(ImageFilter.GaussianBlur(max(w, h)/48)), dtype=float)
    r, g, b = rgb.transpose(2, 0, 1)
    dr, dg, db = (rgb-mean).transpose(2, 0, 1)
    y = .213*r + .715*g + .072*b
    yy, xx = np.indices(y.shape)
    found = []
    for actor in actors:
        l, t, a, d = actor['box']
        x = ((xx+.5)/w-l)/(a-l)
        z = ((yy+.5)/h-t)/(d-t)
        radius = (x-.5)**2 + (z-.5)**2
        visible = (radius < .21) & (y > 28) & (y < 230)
        # Differential cues retain small cool markings even in a blue scene.
        for family, mask, signal in (
            ('blue', (b-g > 18) & (b-r > 26) & (db > 10), db-dg),
            ('silver', (y > 139) & (abs(g-b) < 33), dg),
            ('relief', (y < 115) & (b-r < 82), -dg),
        ):
            active = visible & mask & (signal > (17 if family == 'blue' else 26))
            if active.sum() < 9:
                continue
            rank = np.where(active, signal.clip(0, 65) * (1.-radius*2.5), 0.)
            j, i = np.unravel_index(rank.argmax(), rank.shape)
            # Colour is measured on the same small feature, never the whole box.
            near = active & ((xx-i)**2+(yy-j)**2 <= 20)
            if near.sum() < 4:
                continue
            point = ((int(i)+.5)/w, (int(j)+.5)/h)
            sample = np.median(rgb[near], axis=0)
            rect = [max(0., point[0]-.27*(a-l)), max(0., point[1]-.27*(d-t)),
                    min(1., point[0]+.27*(a-l)), min(1., point[1]+.27*(d-t))]
            patch = Patch(family, point, rect, [round(float(v)/255, 4) for v in sample], .86)
            found.append((min(.43, .15+float(rank[j, i])/200), patch))
    return found


def proposals(original, balanced, actors):
    """Find samples, not objects. A pin must land on a measured pixel of its family."""
    image = balanced.copy()
    image.thumbnail((192, 192), Image.Resampling.LANCZOS)
    w, h = image.size
    if min(w, h) < 8:
        return []
    raw = np.asarray(original.resize((w, h)), dtype=float)
    rgb = np.asarray(image, dtype=float)
    r, g, b = rgb.transpose(2, 0, 1)
    y = .213*r + .715*g + .072*b
    gray = Image.fromarray(y.astype('uint8'))
    detail = abs(y - np.asarray(gray.filter(ImageFilter.GaussianBlur(1.65))))
    color = rgb.max(2)-rgb.min(2)
    hue = np.asarray(image.convert('HSV'))[:, :, 0]
    usable = (y > 19) & (y < 235)
    usable[round(.935*h):, round(.68*w):] = False  # date and time
    vivid = (color > 14) & usable
    masks = {
        'amber': vivid & (hue >= 11) & (hue < 39),
        'olive': vivid & (hue >= 39) & (hue <= 86),
        'red': vivid & ((hue < 11) | (hue >= 242)),
        'teal': vivid & (hue > 86) & (hue < 139),
        'blue': vivid & (hue >= 139) & (hue < 185),
        'violet': vivid & (hue >= 185) & (hue < 242),
        'silver': usable & (y > 147) & (color < 40),
        'relief': usable & (y < 155) & ((color <= 18) | (detail > 12)),
    }
    spots = markings(balanced, actors)
    possible = list(spots)
    for family, region in masks.items():
        cool = family in ('teal', 'blue')
        neutral = family in ('silver', 'relief')
        for rows, cols in components(region):
            area = len(rows)/(w*h)
            relief = float(np.median(detail[rows, cols]))
            if area > .42 or (cool and area > .19) or (relief < 1.35 and (cool or neutral)):
                continue
            # Flat interiors are fine if there is a real boundary, as on a fin.
            if np.percentile(detail[rows, cols], 90) < 2.2:
                continue
            distance = (rows-np.median(rows))**2 + (cols-np.median(cols))**2
            # Do not hide a large body sample underneath a central fin or stripe.
            for _, detail_pin in spots:
                dx = (cols+.5)/w-detail_pin.xy[0]
                dy = (rows+.5)/h-detail_pin.xy[1]
                distance += np.where(dx*dx+dy*dy < .093**2, w*w+h*h, 0)
            k = int(distance.argmin())
            xy = ((int(cols[k])+.5)/w, (int(rows[k])+.5)/h)
            bounds = [int(cols.min())/w, int(rows.min())/h,
                      (int(cols.max())+1)/w, (int(rows.max())+1)/h]
            hit = any(contains(a['box'], xy) for a in actors)
            vividness = min(1., float(np.median(color[rows, cols]))/68)
            # If red is clipped, a reconstructed warm sample is only a weak hint.
            red = float(np.mean(raw[rows, cols, 0] > 7))
            trust = .62+.38*red if family in ('red', 'amber', 'violet') else 1.
            if cool:
                trust *= max(.40, 1.-1.1*region.mean())
            if neutral:
                trust *= .78
            score = min(.21, math.sqrt(area)) * (1.85 if hit else 1.)
            score *= (.45 + min(1., relief/11)) * (.55 if neutral else .55+vividness)
            # Pin and color must refer to the same patch, including mixed textures.
            sample = (rows-rows[k])**2+(cols-cols[k])**2 <= 25
            values = np.median(rgb[rows[sample], cols[sample]], axis=0)
            patch = Patch(family, xy, bounds, [round(float(v)/255, 4) for v in values], trust)
            possible.append((score*trust, patch))

    result = []
    while possible and len(result) < 7:
        def rank(item):
            score, part = item
            repeated = sum(p.family == part.family for p in result)
            return score * .39**repeated
        best = max(range(len(possible)), key=lambda i: rank(possible[i]))
        _, patch = possible.pop(best)
        if all(math.dist(patch.xy, p.xy) > .07 for p in result):
            result.append(patch)
    return result


def pinmap(image, patches):
    out = image.copy()
    pen = ImageDraw.Draw(out)
    font = ImageFont.load_default(size=15)
    w, h = out.size
    for n, patch in enumerate(patches, 1):
        x, y = round(patch.xy[0]*w), round(patch.xy[1]*h)
        x1, y1 = x+(13 if x < w-28 else -13), y+(-14 if y > 26 else 14)
        pen.line((x, y, x1, y1), fill='black', width=4)
        pen.line((x, y, x1, y1), fill='white', width=2)
        pen.ellipse((x1-10, y1-10, x1+10, y1+10), fill='#0c2132', outline='white')
        pen.text((x1, y1), str(n), font=font, anchor='mm', fill='white')
    return out


def relative_rect(patch, parent):
    """The pin follows the tracked object. A soft spatial prior bounds its color key."""
    out = []
    for axis in (0, 1):
        start = parent[axis]
        span = parent[axis+2]-start
        middle = (patch.xy[axis]-start)/span
        radius = min(.68, .13 + .72*(patch.rect[axis+2]-patch.rect[axis])/span)
        out.append((max(0., middle-radius), min(1., middle+radius)))
    return [round(v, 5) for v in (out[0][0], out[1][0], out[0][1], out[1][1])]


def apply_keys(shot, decision, patches, owners):
    """Resolve only the IDs on this card, after removing false or duplicate actors."""
    material = choice(decision.get('habitat'), MATERIALS, None)
    rect = box(decision.get('habitatBox'))
    if material == 'none':
        shot['reef'] = []
    elif material in ('reef', 'wreck') and rect:
        shot['reef'] = rect
    if not shot['reef']:
        material = 'none'
    if material:
        shot['habitat'] = material
    if not shot['actors']:
        shot['focus'] = 'reef' if shot['reef'] else 'water'
    keys, used = [], set()
    for note in array(decision.get('layers')):
        if not isinstance(note, dict):
            continue
        n = integer(note.get('pin'), 1, len(patches), 0)
        actor = integer(note.get('actor'), 0, 3, -1)
        role = choice(note.get('part'), PARTS, None)
        confidence = integer(note.get('confidence'), 60, 100, 0)
        if not n or n in used or not role or not confidence:
            continue
        if actor:
            if actor not in owners or role not in ('mark', 'body', 'protect'):
                continue
            owner = owners[actor]
            parent = shot['actors'][owner-1]['box']
        else:
            if role not in ('coral', 'metal', 'protect') or not shot['reef']:
                continue
            if role == 'metal' and material != 'wreck':
                continue
            owner, parent = 0, shot['reef']
        patch = patches[n-1]
        if not contains(parent, patch.xy) or sum(k['owner'] == owner for k in keys) >= MAX_PARTS:
            continue
        if owner == 0 and any(contains(a['box'], patch.xy) for a in shot['actors']):
            continue
        used.add(n)
        keys.append(dict(owner=owner, part=role, palette=patch.family, rgb=patch.rgb,
                         box=relative_rect(patch, parent),
                         strength=round(patch.support * confidence/100, 3)))
    if keys:
        shot['layers'] = keys
    else:
        shot.pop('layers', None)
