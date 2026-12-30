"""Bounded rework on real Resolve control clips. Pi/Qwen votes, AquaLens owns all actions."""
import json
import os
from pathlib import Path
import subprocess as sp

import numpy as np
from PIL import Image

from analyze import ask, LocalReplyError, root
from boards import rowsheets, compact
from omlx_session import local_server
from reel import report
from . import layers, review, media

ISSUES = ('ok','mask','waterGreen','waterBlue','reefGreen','reefRed','subjectPale',
          'subjectStrong','dark','bright','flat','harsh','flicker')
# Index, signed step. Keep other nodes unchanged through a regrade.
CHANGES = dict(waterGreen=(0,.23), waterBlue=(0,-.27), reefGreen=(1,.23), reefRed=(1,-.27),
               subjectPale=(2,.22), subjectStrong=(2,-.27), dark=(3,.34), bright=(3,-.34),
               flat=(4,.34), harsh=(4,-.34))
PROMPT = Path(__file__).resolve().parents[1]/'underwater-grade'/'motion.md'
ERRORS = (OSError, RuntimeError, ValueError, TypeError, KeyError, sp.SubprocessError)


def save(folder, name, payload):
    path = folder/name
    temp = folder/(name+'.part')
    temp.write_text(json.dumps(payload,ensure_ascii=False,allow_nan=False,indent=2))
    temp.replace(path)


def window(frames, center, pts=None):
    """One second around the subject, sampled in *presentation* time."""
    if pts is None:
        pts = np.arange(frames)/30.
    else:
        pts = np.asarray(pts)
    start = max(pts[0],min(pts[center]-.5,pts[-1]-.9))
    times = start + np.arange(10)/10
    points = np.searchsorted(pts,times-1e-6)
    indices = sorted(set([center,*[int(n) for n in points if n<frames]]))
    return indices, [round(float(pts[n]),6) for n in indices]


def video(folder, job, i, key):
    """A compact, silent, time-ordered proxy made exclusively from this timeline."""
    row = job['clips'][i]
    directory = folder/'control'
    directory.mkdir(exist_ok=True)
    path = directory/f'{key}-{i+1:03}.mp4'
    w,h = job['size']
    scale = min(1.,960/max(w,h))
    w,h = (max(2,round(side*scale/2)*2) for side in [w,h])
    count = len(row['control'])
    if not path.is_file():
        for j in range(count):
            image = review.proof(folder,key,i,j,motion=True)
            if image.size != tuple(job['size']):
                raise ValueError('Размер контрольного кадра изменился')
        source = folder/'proof'/f'motion-{key}-{i}-%d.png'
        sp.run(media.FF+['-framerate','10','-i',source,'-frames:v',str(count),
               '-vf',f'scale={w}:{h}:flags=area,format=yuv420p','-an','-c:v','libx264',
               '-crf','12','-preset','veryfast','-movflags','+faststart',path],check=True,timeout=90)
    data = sp.check_output(media.FF+['-i',path,'-an','-vf','format=rgb24','-fps_mode','passthrough',
                                    '-f','rawvideo','-'],timeout=60)
    sequence = np.frombuffer(data,np.uint8).reshape(count,h,w,3)
    return [Image.fromarray(frame) for frame in sequence]


def parse(data, count, options):
    if not isinstance(data,dict):
        return None
    issue,frame,note,winner = (data.get(k) for k in ('issue','frame','note','winner'))
    if (type(frame) is not int or not 1<=frame<=count or not isinstance(note,str)
            or not note.strip() or len(note)>400 or issue not in ISSUES
            or type(winner) is not int or not 0<=winner<=options):
        return None
    return dict(issue=issue,position=frame-1,note=' '.join(note.split()),winner=winner)


def vote(folder,job,i,order,detail):
    if os.environ.get('AQUALENS_AGENT','qwen')!='qwen':
        raise ValueError('Контроль видео доступен только локально')
    clips = [video(folder,job,i,key) for key in order]
    count = len(clips[0])
    # The model receives chronologically ordered frames decoded from the MP4.
    rows = []
    for j,views in enumerate(zip(*clips,strict=True),1):
        rows.append((f'Frame {j}     ' + ('1  |  2' if len(order)>1 else '1'),views))
    pos = count//2
    if detail:
        rows.append((f'Detail, frame {pos+1}',[review.detail_crop(c[pos],detail[1:]) for c in clips]))
    sheets = list(rowsheets(rows,width=332,height=187,page=6))
    row = job['clips'][i]
    correction = row.get('checkingIssue')
    if correction=='mask' and len(order)==2:
        # The colour delta may be tiny even when an entire fin disappears.
        # Show corresponding alpha silhouettes, with the same blind column order.
        masks = []
        for key in order:
            layer = 'refined' if key in row.get('useRefined',[]) else 'subject'
            path = Path(f'{layers.stem(folder,job,i)}-{layer}.mov')
            sequence = layers.alpha(path,row['control'],review.SIZE)
            masks.append([Image.fromarray(frame).convert('RGB') for frame in sequence])
        sheets += list(rowsheets([(f'Alpha, frame {j}',views)
                         for j,views in enumerate(zip(*masks,strict=True),1)],width=226,height=127,page=6))
    def check(data):
        return parse(data,count,len(order))
    prompt = compact(dict(frames=count,columns=len(order),issues=ISSUES,checking=correction))
    try:
        result = ask(PROMPT.read_text(),prompt,sheets,check,direct=False,timeout=240)
    except (ValueError,LocalReplyError,TimeoutError,OSError,sp.SubprocessError):
        return dict(winner=0,issue='unrated',note='Нет надёжного ответа Qwen.')
    j = result.pop('position')
    result.update(frame=row['control'][j],time=row['controlTimes'][j])
    return result


def temporal(base, test, matte=None):
    """Residual motion after subtracting the aligned base, including a narrow rim."""
    from survey import cv2
    delta = test-base
    luma = delta @ review.LUMA
    global_change = np.mean(luma,axis=(1,2))
    shift = np.max(np.abs(np.diff(global_change)),initial=0.)
    result = dict(flicker=round(float(shift),5))
    if matte is not None:
        # The main agent may only have Pillow. OpenCV in the separate SAM
        # environment is not necessarily available to the colour critic.
        if cv2 is None:
            from PIL import ImageFilter
            def erode(mask,size):
                return np.asarray(Image.fromarray(mask).filter(ImageFilter.MinFilter(size)))
            def dilate(mask,size):
                return np.asarray(Image.fromarray(mask).filter(ImageFilter.MaxFilter(size)))
        else:
            def erode(mask,size):
                return cv2.erode(mask,np.ones((size,size),np.uint8))
            def dilate(mask,size):
                return cv2.dilate(mask,np.ones((size,size),np.uint8))
        inner,edge,area = [],[],[]
        masks = []
        for mask,diff in zip(matte,delta,strict=True):
            m = np.uint8(mask>127)
            masks.append(m)
            core = erode(m,3)
            rim = dilate(m,5) - core
            area.append(float(m.mean()))
            def residual(zone):
                return float(np.mean(abs(diff[zone>0]))) if zone.sum()>=12 else 0.
            inner.append(residual(core))
            edge.append(residual(rim))
        # A one-frame dropout between two visible views, never an ordinary entry/exit.
        holes = sum(1 for a,b,c in zip(area,area[1:],area[2:]) if min(a,c)>.003 and b<min(a,c)*.18)
        # Detect a fin present only on the anchor, or a hole in an otherwise
        # continuous contour. Allow a moving edge several pixels of displacement.
        spike = 0.
        for prev,cur,nxt in zip(masks,masks[1:],masks[2:]):
            surprise = cur & (1-dilate(prev | nxt,7))
            missing = erode(prev & nxt,7) & (1-cur)
            spike = max(spike,float((surprise | missing).sum()/max(100,cur.sum(),(prev&nxt).sum())))
        result.update(holes=holes,shapeSpike=round(spike,5),
                      edgeJump=round(float(np.max(np.abs(np.diff(edge)),initial=0.)),5),
                      subjectJump=round(float(np.max(np.abs(np.diff(inner)),initial=0.)),5))
    return result


def risk(metrics):
    if (metrics.get('holes') or metrics.get('shapeSpike',0)>.075
            or metrics.get('edgeJump',0)>.053 or metrics.get('subjectJump',0)>.064):
        return 'mask'
    if metrics['flicker']>.038:
        return 'flicker'


def grade(folder,job,i,key):
    row = job['clips'][i]
    def samples(k):
        return np.stack([review.small(review.proof(folder,k,i,j,motion=True))
                         for j in range(len(row['control']))])
    base = samples('A')
    test = samples(key) if key!='A' else base
    matte = None
    if key in row.get('passes',{}) and row.get('subject'):
        layer = 'refined' if key in row.get('useRefined',[]) else 'subject'
        path = Path(f'{layers.stem(folder,job,i)}-{layer}.mov')
        matte = layers.alpha(path,row['control'],review.SIZE)
    return temporal(base,test,matte)


def correct(folder,job,i,choice,iteration,issue):
    """One edit per vote. Keep all previous media and recipes available for rollback."""
    row = job['clips'][i]
    if row.get('keepBase') or issue in ('ok','unrated'):
        return 'locked'
    steps = row.setdefault('passes',{})
    values = list(steps.get(choice,[0.]*5))
    refined = choice in row.get('useRefined',[])
    depth = choice in row.get('useDepth',[]) and issue!='flicker'
    if issue=='mask':
        subject = row.get('subject')
        if not subject or subject.get('tracker')=='manual' or not row.get('hint'):
            return 'lockedMask'
        if refined or row.get('refined'):
            return 'alreadyRefined'
        try:
            layers.reserve(folder,job,row['frames'])
            layers.generate(folder,job,i,False,refine=True)
        except ERRORS:
            return 'refineFailed'
        newer = row['refined']
        if (newer['cost']>subject['cost']+.00001 or newer['empty']>subject['empty']
                or newer['events']>subject['events']):
            return 'worseMask'
        refined = True
        if choice not in steps:
            values = list(steps['F'])
    elif issue in CHANGES:
        index,amount = CHANGES[issue]
        if index==2 and not row.get('subject'):
            return 'noSubject'
        if index<=2 and (not row.get('layers') or not row['limits'][index]):
            return 'locked'
        bound = row['limits'][index]
        values[index] = round(max(-bound,min(bound,values[index]+amount)),4)
    elif issue=='flicker':
        values = [round(x*.5,4) for x in values]
    else:
        return 'unknown'
    if not any(values) or any(
            prev==values and (name in row.get('useRefined',[]))==refined
            and (name in row.get('useDepth',[]))==depth
            for name,prev in steps.items()):
        return 'unchanged'
    steps[iteration] = values
    if refined:
        row.setdefault('useRefined',[]).append(iteration)
    if depth:
        row['useDepth'].append(iteration)
    row['checking'] = iteration
    row['checkingIssue'] = issue
    return None



def improve(folder,job,verdict,controls,revision):
    """Export only affected timelines and stop each scene independently."""
    clips,records,choices = job['clips'],verdict['shots'],verdict['choices']
    active = {i for i,r in enumerate(clips) if not r.get('keepBase')}
    for i,row in enumerate(clips):
        records[i]['history'] = []
        if i not in active:
            records[i]['stop'] = 'locked'
        else:
            row['checking'] = 'A'
    if not active:
        save(folder,'choices.json',verdict)
        return
    save(folder,'job.json',job)
    controls('A')
    for i in active:
        clips[i]['checking'] = choices[i]
    save(folder,'job.json',job)
    for key in sorted({choices[i] for i in active}-{'A'}):
        controls(key)
    problems = {}
    unsafe = set()
    with local_server(root):
        for i in sorted(active):
            key = choices[i]
            report(f'Pi · Qwen проверяет движение, сцена {i+1} из {len(clips)}')
            metrics = grade(folder,job,i,key)
            decision = vote(folder,job,i,[key],records[i].get('detail'))
            issue = risk(metrics) or decision['issue']
            if risk(metrics):
                unsafe.add(i)
            records[i]['history'].append(dict(version=key,assessment=decision,temporal=metrics,
                                               issue=issue,accepted=not risk(metrics)))
            if issue in ('ok','unrated'):
                records[i]['stop'] = issue
            else:
                problems[i] = issue

    for key in ('G','H'):
        if not problems:
            break
        pending = {}
        for i,issue in problems.items():
            report(f'Уточняем {"маску" if issue=="mask" else "цвет"} · сцена {i+1}')
            stop = correct(folder,job,i,choices[i],key,issue)
            if stop:
                records[i]['stop'] = stop
            else:
                pending[i] = issue
        problems = {}
        if not pending:
            break
        save(folder,'job.json',job)
        save(folder,'choices.json',verdict)
        try:
            revision(key,len(pending))
        except ERRORS:
            # Never promote a partial revision. The last verified recipe
            # still passes through the D timeline, render and MP4 checks.
            report('Повторная проба не готова · возвращаем проверенный вариант')
            for i in pending:
                row = clips[i]
                row['passes'].pop(key,None)
                for field in ('useDepth','useRefined'):
                    if key in row.get(field,[]):
                        row[field].remove(key)
                records[i]['stop'] = 'revisionFailed'
            break
        with local_server(root):
            for i,issue in pending.items():
                record,row = records[i],clips[i]
                old = choices[i]
                report(f'Qwen · сравнение правки {1 if key=="G" else 2}, сцена {i+1}')
                def series(k):
                    return np.stack([review.small(review.proof(folder,k,i,j)) for j in range(len(row['samples']))])
                previous,candidate = series(old),series(key)
                measures = review.measurements(series('A'),candidate)
                temporal_check = grade(folder,job,i,key)
                veto = review.reject(measures) or risk(temporal_check)
                prior = record['history'][-1]
                fixed_shape = issue=='mask' and risk(prior['temporal'])=='mask' and not risk(temporal_check)
                if not veto and not fixed_shape and review.reject(review.measurements(previous,candidate))=='similar':
                    veto = 'similar'
                entry = dict(version=key,previous=old,issue=issue,temporal=temporal_check,
                             powers=row['passes'][key],metrics=measures,accepted=False)
                record['history'].append(entry)
                if veto:
                    record['veto'][key] = veto
                    record['stop'] = 'veto'
                    video(folder,job,i,key)
                    continue
                order = [old,key] if (i+ord(key))%2 else [key,old]
                decision = vote(folder,job,i,order,record.get('detail'))
                entry.update(assessment=decision,columns=order)
                known = {'ok',issue,prior.get('assessment',{}).get('issue')}-{'unrated'}
                if decision['winner']!=order.index(key)+1 or decision['issue'] not in known:
                    record['stop'] = 'noGain'
                    continue
                choices[i] = key
                unsafe.discard(i)
                entry['accepted'] = True
                if decision['issue']=='ok':
                    record['stop'] = 'ok'
                else:
                    record['stop'] = 'limit'
                    problems[i] = decision['issue']
    for i in sorted(active):
        if i in unsafe:
            choices[i] = 'A'
            records[i]['stop'] = 'unsafe'
        row = clips[i]
        row.pop('checking',None)
        row.pop('checkingIssue',None)
        records[i]['control'] = f"control/{choices[i]}-{i+1:03}.mp4"
        # A protected rollback may only have been measured, never shown to the critic.
        if not (folder/records[i]['control']).exists():
            video(folder,job,i,choices[i])
        records[i]['selected'] = choices[i]
    save(folder,'job.json',job)
    save(folder,'choices.json',verdict)
