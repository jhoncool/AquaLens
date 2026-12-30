"""Blind comparison of Resolve proofs by the local model, with measurable vetoes."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import subprocess

import numpy as np
from PIL import Image

from analyze import LocalReplyError, ask, root
from boards import compact, rowsheets
from omlx_session import local_server
from reel import report
from .media import FF

PROMPT = Path(__file__).resolve().parents[1]/'underwater-grade'/'resolve.md'
SIZE = (384, 216)
LUMA = np.array([.2126, .7152, .0722], dtype=np.float32)


def proof(folder, key, shot, frame, *, motion=False):
    prefix = 'motion-' if motion else ''
    with Image.open(folder/'proof'/f'{prefix}{key}-{shot}-{frame}.png') as image:
        path = folder/'job.json'
        size = json.loads(path.read_text()).get('size',[1920,1080]) if path.exists() else [1920,1080]
        if list(image.size) != size:
            raise ValueError("Неожиданный размер пробы")
        return image.convert('RGB')


def detail_crop(image, rect):
    # The analysis grid is always 384×216, with detail coordinates at 5×.
    return image.crop(tuple(round(x*n/d) for x,n,d in zip(rect,image.size*2,(1920,1080)*2)))


def small(image):
    return np.asarray(image.resize(SIZE, Image.Resampling.BOX), dtype=np.float32)/255.


def measurements(ref, test):
    """Compare only the same instants. Do not reward global saturation."""
    y, z = ref @ LUMA, test @ LUMA
    r, g, b = np.moveaxis(ref,-1,0)
    R, G, B = np.moveaxis(test,-1,0)
    sea = (b-g > .047) & (g-r > .085) & (g > .21)
    # A grey wash can preserve B-G but lose the cyan separation entirely.
    blue = (B-G > .018) & (B-R > np.maximum(.069,.28*(b-r)))
    kept = np.mean(blue[sea]) if sea.mean() >= .045 else 1.
    # A blue cast can get stronger while retaining every blue pixel. Also
    # measure extra blue relative to the *same* water in the base grade.
    extra = np.maximum(0., (B-G)-(b-g))
    push = np.mean(extra[sea]) if sea.mean() >= .045 else 0.
    clipped = (z > .977) | (z < .018)
    original = (y > .977) | (y < .018)
    # Bright water can lose a whole gradient in blue long before luminance
    # clips. Count only newly saturated values in each frame and channel.
    channel_clip = ((test > .995) & (ref < .98)).mean(axis=(1, 2)).max()
    bright = (y > .68) & (np.ptp(ref, axis=3) < .108)
    tinted = (np.ptp(test,axis=3) > .225) & bright
    # A few silver scales can be the only near-neutral part in open water.
    # Normalise by their area, keeping a floor for individual noise pixels.
    fraction = tinted.sum()/max(bright.sum(),32*len(ref))
    delta = np.abs(test-ref)
    # Widespread new yellow at places without any yellow in the base.
    warm = (R > B+.24) & (G > B+.165) & (R-G < .095) & (r-b < .10)
    # A small school can occupy far less than 1% of a shot. Compare hue
    # within orange midtones, not with the area of the surrounding ocean.
    # In this sector the hue in degrees is 60*(G-B)/(R-B). Exclude real
    # yellow, bright whites and low-chroma noise from the reference.
    orange = ((r-g > .14) & (g-b > .07) & (r-b > .30) & (r > .45) & (g > .23)
              & (g-b < .58*(r-b)))
    hue = (g-b)/np.maximum(.02,r-b)
    shifted = (G-B)/np.maximum(.02,R-B)
    gold = orange & (shifted > .59) & (shifted-hue > .08) & (G-B > .12)
    loss = gold.sum()/max(orange.sum(),32*len(ref))
    # A distinct violet marking requires both red and blue evidence. A
    # saturated blue background alone cannot be used to infer a purple fish.
    violet = (r-g > .115) & (b-g > .125) & (np.maximum(r,b) > .45) & (y > .18)
    faded = violet & ((R-G < .42*(r-g)) | (B-G < .42*(b-g)))
    violet_loss = faded.sum()/max(violet.sum(),32*len(ref))
    drift = np.mean(z-y, axis=(1,2))
    return {k: round(float(v),5) for k,v in dict(
        shift=delta.mean(), detail=np.percentile(delta,99.9), water=kept,
        clipped=(clipped.mean()-original.mean()), channelClip=channel_clip,
        whiteCast=tinted.mean(), yellow=warm.mean(),
        bluePush=push, neutralLoss=fraction, orangeLoss=loss, violetLoss=violet_loss,
        light=np.max(abs(drift)), variation=np.ptp(drift),
        contrast=(np.std(z)/max(.001,np.std(y)))).items()}


def reject(m):
    if m['light'] > .135 or m['variation'] > .116:
        return 'exposure'
    if m['clipped'] > .018 or m['channelClip'] > .05 or m['whiteCast'] > .035:
        return 'clipping'
    if m['yellow'] > .023:
        return 'yellow'
    if m['water'] < .65:
        return 'water'
    if m['bluePush'] > .105 or m['neutralLoss'] > .30:
        return 'cast'
    if m['orangeLoss'] > .38:
        return 'orange'
    if m['violetLoss'] > .42:
        return 'violet'
    if m['contrast'] < .73:
        return 'flat'
    if m['shift'] < .0014 and m['detail'] < .047:
        return 'similar'
    return None


def densest(weight, w, h):
    """Frame and top-left corner of the window with the largest sum."""
    sums = np.pad(weight,((0,0),(1,0),(1,0))).cumsum(axis=1).cumsum(axis=2)
    mass = sums[:,h:,w:] - sums[:,h:,:-w] - sums[:,:-h,w:] + sums[:,:-h,:-w]
    j,y,x = map(int,np.unravel_index(np.argmax(mass),mass.shape))
    return j,x,y,float(mass[j,y,x])


def warm_focus(a):
    """Give the judge a close view of small orange or violet markings.

    A raw green mark may be part of the reef. Once the base grade has
    separated the colours, refine the location before comparing recipes.
    """
    r,g,b = np.moveaxis(a,-1,0)
    weight = np.maximum(0.,np.minimum(r-g-.174,r-b-.39))*((g-b>.08)&(g>.216)&(r>.52))
    violet = np.minimum(r-g-.115,b-g-.125)*((np.maximum(r,b)>.45)&(a @ LUMA>.18))
    weight = np.maximum(weight,violet)
    weight[:,int(SIZE[1]*.93):] = 0
    # Maximise colour evidence in the centre, leaving a margin for fins.
    j,x,y,mass = densest(weight,75,43)
    if mass < 18:
        return None
    x = max(0,min(1440,x*5-52))
    y = max(0,min(810,y*5-28))
    return j,(x,y,x+480,y+270)


def focus(samples):
    """Find a high-change detail for the fourth row, even if the fish is tiny."""
    a = samples['A']
    reference = a @ LUMA
    detail = np.abs(np.diff(reference, prepend=reference[:,:,:1], axis=2))
    for k, other in samples.items():
        if k != 'A':
            d = np.abs(other-a)
            # Localised chromatic differences are more informative than
            # a broad lift. Do not centre on the date overlay.
            detail += (2 if k == 'C' else .28) * (np.ptp(d,axis=3)+.15*d.mean(axis=3))
    detail[:,int(SIZE[1]*.934):,:] = 0
    w, h = 96, 54
    j,x,y,_ = densest(detail,w,h)
    return j, (5*x,5*y,5*(x+w),5*(y+h))


def compare(folder, index, row, versions):
    if 'Z' not in row.get('passes',{}):
        versions = versions.replace('Z','')
    if row.get("keepBase"):
        versions = "A"
    elif 'F' in versions:
        if 'F' not in row.get('passes',{}):
            versions = versions.replace('F','')
        elif row.get('subject') or row.get('hint'):
            versions = 'AFZ' if 'Z' in versions else 'AF'
    samples = {k: np.stack([small(proof(folder,k,index,j)) for j in range(len(row['samples']))])
               for k in versions}
    metrics = {k:measurements(samples['A'],v) for k,v in samples.items() if k != 'A'}
    veto = {k:reason for k,m in metrics.items() if (reason := reject(m))}
    # The change from A may come entirely from Fusion. Compare the two
    # versions of the same recipe before asking Qwen to rank near-duplicates.
    if 'Z' in samples and 'F' in samples and 'Z' not in veto and 'F' not in veto:
        if reject(measurements(samples['F'],samples['Z'])) == 'similar':
            veto['Z'] = 'depthSimilar'
    keys = [k for k in versions if k not in veto]
    order = keys[index%len(keys):]+keys[:index%len(keys)]
    outline = dict(id=index+1, letters=order)
    result = dict(id=index+1, metrics=metrics, veto=veto, order=['A'], note='')
    samples = {k:samples[k] for k in keys}
    anchor = None
    if row.get('detail'):
        pos,x,y,right,bottom = row['detail']
        if (not all(type(v) is int for v in row['detail']) or not 0 <= pos < len(row['samples'])
                or not 0 <= x < right <= 1920 or not 0 <= y < bottom <= 1080):
            raise ValueError('Invalid detail region')
        anchor = (pos,(x,y,right,bottom))
    pos,rect = warm_focus(samples['A']) or anchor or focus(samples)
    result['detail'] = [pos,*rect]
    if len(keys) == 1:
        result['note'] = (row.get('lockNote','Сохранена выбранная в сцене обработка черепахи.') if row.get('keepBase')
                          else 'По контрольным пробам оставлена основа.')
        return outline, None, result
    label = f'{index+1}    ' + '  |  '.join(order)
    rows = [(f'{label}     frame {number}',[proof(folder,k,index,j) for k in order])
            for j,number in enumerate(row['samples'])]
    rows.append((f'{label}     detail {row["samples"][pos]}',
                 [detail_crop(rows[pos][1][i],rect) for i in range(len(keys))]))
    sheet = next(rowsheets(rows,width=314,height=177))
    return outline, sheet, result


def ballot(data, expected):
    rows = data.get('shots')
    if not isinstance(rows, list) or len(rows) != len(expected):
        return None
    seen = {}
    for item in rows:
        if not isinstance(item,dict):
            return None
        i, order, note = item.get('id'), item.get('order'), item.get('note')
        if (type(i) is not int or i not in expected or i in seen
            or not isinstance(order,list) or not all(type(k) is str for k in order)
            or sorted(order) != sorted(expected[i]) or not isinstance(note,str)
            or not note.strip() or len(note) > 600):
            return None
        seen[i] = dict(order=order,note=' '.join(note.split()))
    return seen


def choose(folder, versions='ABCE', *, label='Resolve'):
    if os.environ.get('AQUALENS_AGENT','qwen') != 'qwen':
        raise ValueError("Проверка Resolve работает только локально")
    folder = Path(folder)
    job = json.loads((folder/'job.json').read_text())
    records = []
    n = len(job['clips'])
    text = PROMPT.read_text()
    manual = all(clip.get('keepBase') for clip in job['clips'])
    with (nullcontext(False) if manual else local_server(root)) as direct:
        for start in range(0,n,3):
            report(f'{label} · сравнение планов {start+1}–{min(n,start+3)} из {n}')
            sheets, rows = [], []
            for index in range(start,min(n,start+3)):
                outline, image, record = compare(folder,index,job['clips'][index],versions)
                records.append(record)
                if image is not None:
                    rows.append(outline)
                    sheets.append(image)
            if not rows:
                continue
            ids = {row['id']:row['letters'] for row in rows}
            def parse(data):
                return ballot(data,ids)
            try:
                try:
                    selection = ask(text,compact(rows),sheets,parse,timeout=300,direct=direct,
                                    list_field='shots')
                except ValueError:
                    selection = ask(text+'\nReturn valid JSON with all and only requested letters.',
                                    compact(rows),sheets,parse,timeout=300,direct=direct,
                                    list_field='shots')
            except (ValueError,LocalReplyError,TimeoutError):
                for i in ids:
                    records[i-1].update(note='Нет надёжной оценки, оставлена основа.',fallback=True)
                continue
            for i, decision in selection.items():
                records[i-1].update(decision,reviewed=True)
    result = dict(choices=[r['order'][0] for r in records],shots=records)
    with (folder/'choices.json').open('x') as f:
        json.dump(result,f,ensure_ascii=False,allow_nan=False,indent=2)
    return result


def verify_choice(folder, job, result):
    """Confirm that recreating the selected layers really gave the chosen images."""
    for i,(item,k) in enumerate(zip(job['clips'], result['choices'], strict=True)):
        for j in range(len(item['samples'])):
            a = small(proof(folder,k,i,j))
            b = small(proof(folder,'D',i,j))
            diff = np.abs(b-a)
            if diff.mean() > .007 or np.percentile(diff,99.9) > .081:
                raise ValueError(f"Resolve · итоговая проба {i+1} отличается от выбранной")


def verify_export(folder, job, choices, movie):
    """Decode the published codec and check the chosen *colour*, not just its duration.

    A successful render can still contain a missing-media slate, the wrong grade
    or a displaced shot. Sample every cut, before the intentional end fade.
    """
    samples = []
    offset = 0
    for i,(row,key) in enumerate(zip(job['clips'],choices,strict=True)):
        stop = row['frames'] - (job['fade'] if i+1 == len(choices) else 0)
        points = [(offset+n,key,i,j,False) for j,n in enumerate(row['samples']) if n < stop]
        if not points:
            raise ValueError(f"Нет пробы до затемнения плана {i+1}")
        # The defect may have appeared only between two stills. Verify the
        # frames the critic saw as well, once per presentation index.
        if job.get('studio') and not row.get('keepBase'):
            points.extend((offset+n,key,i,j,True) for j,n in enumerate(row['control'])
                          if n < stop and n not in row['samples'])
        samples.extend(sorted(points))
        offset += row['frames']
    times = [t for t,*_ in samples]
    if not times or times != sorted(set(times)):
        raise ValueError('Некорректные позиции контрольных кадров')
    w,h = SIZE
    vf = ("select='"+'+'.join(f'eq(n,{n})' for n in times)+"',"
          f"scale={w}:{h}:flags=area:in_color_matrix=bt709,format=rgb24")
    data = subprocess.check_output(FF+['-xerror','-i',movie,'-map','0:v:0','-vf',vf,
        '-fps_mode','passthrough','-an','-f','rawvideo','-'],timeout=360)
    frames = np.frombuffer(data,np.uint8).reshape(len(samples),h,w,3)
    return verify_samples(folder, frames, samples)


def verify_samples(folder, frames, samples):
    """Use the same tolerances for edit frames and full-length source times."""
    errors = []
    for frame,(_,key,i,j,motion) in zip(frames,samples,strict=True):
        delta = np.abs(frame/255. - small(proof(folder,key,i,j,motion=motion)))
        if delta.mean() > .043 or np.percentile(delta,95) > .115:
            raise ValueError(f"Кадр {j+1} в готовом плане {i+1} отличается от выбранной пробы")
        errors.append(float(delta.mean()*255))
    return dict(samples=len(errors),meanRGB8=round(float(np.mean(errors)),3),
                maxFrameMeanRGB8=round(max(errors),3))
