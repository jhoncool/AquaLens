"""Runs in LocalPi/segmentation/.venv. Never import its AV/ML stack into AquaLens."""
import json
import signal
import sys
from pathlib import Path


def stop(*_):
    raise KeyboardInterrupt


def agreement(mask, box):
    """Avoid switching to another fish when a text prompt yields several matches."""
    import numpy as np
    h, w = mask.shape
    area = np.count_nonzero(mask)
    if not .00015 < area / (h*w) < .89:
        return 0.
    if not box:
        return 1.
    x, y, right, bottom = [round(k*t) for k, t in zip(box, (w, h, w, h))]
    inside = np.count_nonzero(mask[y:bottom, x:right])
    if inside < .35*area:
        return 0.
    return inside / max(1, area + (right-x)*(bottom-y) - inside)


def detected_masks(masks, hint, group):
    """Keep instance identities separate until tracking has finished."""
    import numpy as np
    ranked = sorted(((agreement(m,hint),m) for m in masks),key=lambda pair:-pair[0])
    accepted = []
    coverage = None
    for score,mask in ranked:
        if score<=0:
            break
        if coverage is not None and np.count_nonzero((coverage>127)&(mask>127))>.75*np.count_nonzero(mask>127):
            continue
        coverage = mask if coverage is None else np.maximum(coverage,mask)
        accepted.append(mask)
        if not group or len(accepted)==16:
            break
    return accepted if accepted and agreement(coverage,hint)>=.035 else []


def merge_group(segment, winner, folder, ids, frames):
    """Build a single aligned alpha for Fusion and measure the merged track."""
    import cv2
    import numpy as np
    rows = segment.rows(winner)
    count = len(ids)
    if len(rows)!=frames*count:
        raise ValueError('Incomplete tracking for group')
    target = folder/'group'
    (target/'0').mkdir(parents=True)
    (target/'job.json').write_bytes((winner/'job.json').read_bytes())
    with (target/'masks.jsonl').open('x') as output:
        for n in range(frames):
            tracks = rows[n*count:(n+1)*count]
            if ({row['id'] for row in tracks}!=ids or
                    any(row['frame']!=n or abs(row['seconds']-n/30)>.001 for row in tracks)):
                raise ValueError('Unaligned group tracks')
            matte = None
            for row in tracks:
                part = cv2.imread(str(winner/row['mask']),0)
                if part is None:
                    raise ValueError('Missing group mask')
                matte = part if matte is None else cv2.bitwise_or(matte,part)
            path = f'0/{n:09}.png'
            if not cv2.imwrite(str(target/path),matte):
                raise OSError('Cannot save group layer')
            row = dict(tracks[0],id='hero',mask=path,pixels=cv2.countNonZero(matte),presence_logit=None)
            print(json.dumps(row,allow_nan=False),file=output)
    segment.review(target)
    return target


def seed_prompt(seed):
    """Sample the interior of appendages too. One click often tracks only the shell."""
    import cv2
    import numpy as np
    binary = np.uint8(seed>127)
    if not binary.any():
        raise ValueError('Empty seed')
    count,labels,stats,_ = cv2.connectedComponentsWithStats(binary)
    sizes = stats[1:,cv2.CC_STAT_AREA]
    keep = np.flatnonzero(sizes>=max(4,sizes.max()*.018))+1
    binary = np.uint8(np.isin(labels,keep))
    x,y,w,h = cv2.boundingRect(binary)
    # A bounded grid keeps the farthest-interior sampling cheap even for 4K.
    step = max(1,max(w,h)//260)
    margin = cv2.distanceTransform(binary,cv2.DIST_L2,3)[y:y+h:step,x:x+w:step]
    yy,xx = np.indices(margin.shape,dtype=np.float32)
    gap = max(w,h)/step
    nearest = np.full(margin.shape,gap**2,np.float32)
    interior = np.minimum(1.,margin/max(2.,min(w,h)*.043))
    points = []
    for j in range(8):
        score = margin if not j else nearest*interior**2
        py,px = np.unravel_index(np.argmax(score),score.shape)
        if j and score[py,px] < (gap*.105)**2:
            break
        points.append([int(x+px*step),int(y+py*step),1])
        nearest = np.minimum(nearest,(xx-px)**2+(yy-py)**2)
    for u,v in [(x,y),(x+w-1,y),(x,y+h-1),(x+w-1,y+h-1)]:
        if not binary[v,u]:
            points.append([u,v,0])
    return dict(box=[x,y,x+w,y+h],points=points)


def clean(mask):
    """Only remove small islands and fill enclosed pinholes, never bridge separate fins."""
    import cv2
    import numpy as np
    binary = np.uint8(mask>127)
    count,labels,stats,_ = cv2.connectedComponentsWithStats(binary)
    if count<2:
        return mask
    sizes = stats[:,cv2.CC_STAT_AREA]
    area = sizes[1:].max()
    keep = sizes>=max(3,area*.007)
    keep[0] = False
    binary = np.uint8(keep[labels])
    _,holes,stats,_ = cv2.connectedComponentsWithStats(1-binary)
    fill = stats[:,cv2.CC_STAT_AREA]<max(4,area*.002)
    fill[0] = False
    fill[np.unique(np.concatenate([holes[0],holes[-1],holes[:,0],holes[:,-1]]))] = False
    return np.uint8(binary | fill[holes])*255


def track(spec, folder, directory):
    import cv2
    import numpy as np
    sys.path.insert(0, str(directory))
    import segment
    import sam31
    job = dict(input=spec['source'], anchor_frame=spec['anchor'], direction='both',
               model='base_plus', units='ane', start_s='0')
    _, frame = sam31.anchor(job)
    h, w = frame.shape[:2]
    hint = spec['box']
    group = spec.get('group',spec['prompt']=='school of fish')
    prompt = dict(prompt=spec['prompt'])
    if group:
        prompt = dict(prompt='fish' if spec['prompt']=='school of fish' else spec['prompt'],
                      separate_instances=True,instances=16)
    seed = None
    detections = []
    if spec.get('refine'):
        seed = cv2.imread(str(folder/'seed.png'), cv2.IMREAD_GRAYSCALE)
        if seed is None or seed.shape != (h,w) or not seed.any():
            raise ValueError('Invalid refinement anchor')
    elif spec['detect']:
        try:
            masks = sam31.detect(frame, prompt, release=True)
            detections = detected_masks(masks,hint,group)
        except (RuntimeError, ValueError, OSError, TimeoutError):
            # A box is an explicit fallback. Never call it a SAM 3 detection.
            detections = []
    if spec.get('refine'):
        seed = np.uint8(seed>127)*255
        job['objects'] = [dict(id='hero',**seed_prompt(seed))]
        engine, detector = 'sam21', 'previous'
    elif detections:
        job['objects'] = []
        for i,mask in enumerate(detections):
            path = folder/f'detected-{i}.png'
            if not cv2.imwrite(str(path), mask):
                raise OSError('Cannot save anchor')
            uid = f'object-{i}' if len(detections)>1 else 'hero'
            job['objects'].append(dict(id=uid,mask=str(path)))
        if not group:
            job['redetect'] = prompt
        engine, detector = 'edge', 'SAM 3.1'
    elif hint:
        job['objects'] = [dict(id='hero',box=[min(k-1, round(k*v)) for k,v in zip((w,h,w,h),hint)])]
        engine, detector = 'edge', 'box'
    else:
        raise ValueError('No confirmed object')
    # Use the installed QA and best-attempt selector, with a private temporary
    # cache. The normal CLI's persistent cache would retain all intermediate 4K masks.
    multiple = len(job['objects'])>1
    choice = segment.attempt(folder, job, engine, not (multiple or spec.get('refine')))
    winner = Path(choice['best'])
    if multiple:
        winner = merge_group(segment,winner,folder,{obj['id'] for obj in job['objects']},spec['frames'])
    attempts = [dict(engine=a.get('engine'), cost=a.get('cost'), accepted=a['accepted'])
                for a in choice['attempts']]
    result = json.loads((winner/'quality.json').read_text())['hero']
    tracks = segment.rows(winner)
    if len(tracks) != spec['frames'] or any(
            r['frame'] != i or abs(r['seconds'] - i/30) > .001 for i,r in enumerate(tracks)):
        raise ValueError('Unaligned mask frames')
    anchor = cv2.imread(str(winner/tracks[spec['anchor']]['mask']), 0)
    if anchor is None or agreement(anchor,hint) < .035:
        raise ValueError('Tracker did not retain intended subject')
    if result['empty'] > len(tracks)*.55:
        raise ValueError('Too many missing masks')
    if spec.get('refine'):
        intersection = np.count_nonzero((anchor>0) & (seed>0))
        if intersection < .45*np.count_nonzero((anchor>0) | (seed>0)):
            raise ValueError('Ambiguous identity')
        # SAM 2 can fragment the prompt frame around the additional clicks.
        # Retain the original detector silhouette if it agrees with both
        # neighbouring SAM 2 masks better than the reconstructed anchor.
        neighbours = []
        for offset in (-1,1):
            n = spec['anchor']+offset
            if 0<=n<len(tracks):
                neighbours.append(cv2.imread(str(winner/tracks[n]['mask']),0)>127)
        def continuity(m):
            m = m>127
            return sum(np.count_nonzero(m&other)/max(1,np.count_nonzero(m|other)) for other in neighbours)
        if neighbours and continuity(seed)>continuity(anchor):
            anchor = seed
    if not group:
        for row in tracks:
            path = winner/row['mask']
            current = anchor if row['frame']==spec['anchor'] else cv2.imread(str(path),0)
            if current is None or not cv2.imwrite(str(path),clean(current)):
                raise OSError('Missing mask frame')
    return dict(detector=detector, tracker=next(a['engine'] for a in reversed(attempts)
                                               if a['accepted']),
                attempts=attempts, cost=result['cost'], empty=result['empty'], instances=len(job['objects']),
                events=len(result['events']), chosen=winner.name)


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, stop)
    try:
        result = track(json.load(sys.stdin), Path.cwd(), Path(sys.argv[1]))
        (Path.cwd()/'track.json').write_text(json.dumps(result, allow_nan=False))
    except KeyboardInterrupt:
        sys.exit(130)
