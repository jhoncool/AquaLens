"""Review full recordings on paired proof frames without retiming the original.

Only the proof timeline is 1080p30. Its chosen operations are applied at the
source PTS by Trim, with no cut list, reframing, audio processing or fades.
"""
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile

import numpy as np
from PIL import Image

from reel import report
from whole_scenes import intervals, MAX_SCENES
from . import finish, media, offline, review, report as color_report

ERRORS = (OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError, subprocess.SubprocessError)


def samples(cuts, duration):
    takes = intervals(cuts, duration)
    # When there are more cuts than the bridge can review, keep the continuous
    # grade on the other takes. Never carry a recipe over an unexamined cut.
    if len(takes) > MAX_SCENES:
        takes = sorted(sorted(takes, key=lambda ab: ab[0]-ab[1])[:MAX_SCENES])
    return [(a,b,[a+(b-a)*f for f in ((.16,.50,.82) if b-a >= .25 else (.5,))])
            for a,b in takes if b-a >= .04]


def prepare(folder, source, duration, trim, grade, cuts):
    """Generate actual, full-renderer source/grade pairs. No proxy enters the MP4."""
    takes = samples(cuts,duration)
    if not takes:
        raise ValueError('Нет места для проб')
    report('Только цвет · Подготовка исходных и обработанных кадров')
    run = secrets.token_hex(5)
    (folder/'media').mkdir()
    (folder/'proof').mkdir()
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        tmp = Path(temp)
        times = [t for _,_,frames in takes for t in frames]
        payload = dict(grade,reviewTimes=times)
        subprocess.run([trim, '--full-proofs', source, tmp], check=True,
                       input=json.dumps(payload,allow_nan=False).encode())
        pts = json.loads((tmp/'times.json').read_text())
        if len(pts) != len(times):
            raise ValueError('Неполные пробы')
        clips, index = [], 0
        for a,b,ticks in takes:
            keep = {}
            for _ in ticks:
                at = pts[index]
                if a <= at+.000001 < b:
                    keep.setdefault(at, index)
                index += 1
            if not keep:
                continue
            report(f'Только цвет · Подготовка проб {len(clips)+1} из {len(takes)}')
            row = dict(start=a,end=b,times=list(keep),frames=len(keep),samples=list(range(len(keep))))
            # Even a partial manual correction protects its entire continuous take.
            if any(((w.get('zones') or {}).get('turtleLook') or (w.get('grade') or {}).get('amount') == 0)
                   and w['start'] < b-.000001 and w['start']+w['span'] > a+.000001
                   for w in grade.get('tracks',())):
                row['keepBase'] = True
            for layer in ('raw','base'):
                strip = tmp/f'{len(clips)}-{layer}'
                strip.mkdir()
                pixels = []
                for j,k in enumerate(keep.values()):
                    path = strip/f'{j}.png'
                    (tmp/f'{layer}-{k}.png').rename(path)
                    with Image.open(path) as image:
                        pixels.append(np.asarray(image.convert('RGB').resize((320,180),Image.Resampling.BOX)))
                frames = np.stack(pixels)[:,:169]
                if layer == 'raw':
                    row['mix'] = media.mixer(frames)
                else:
                    row['cdl'] = media.balance(frames)
                target = folder/'media'/f'{run}-{len(clips)+1:03}-{layer}.mov'
                vf = ('scale=1920:1080:flags=lanczos:force_original_aspect_ratio=decrease:'
                      'force_divisible_by=2:out_color_matrix=bt709,format=yuv422p10le,'
                      'pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1')
                media.normalize(strip/'%d.png',target,vf,input_options=('-framerate','30'))
                if layer == 'raw' and row.get('mix'):
                    if rect := media.detail_focus(target,row['samples']):
                        row['detail'] = rect
            clips.append(row)
    if not clips:
        raise ValueError('Нет подходящих кадров для сравнения')
    job = dict(run=run,sound=False,fade=0,clips=clips)
    (folder/'job.json').write_text(json.dumps(job,allow_nan=False))
    return job


def compare(folder, job, info, launch):
    try:
        with finish.workspace():
            report('DaVinci Resolve · запуск или подключение' if launch
                   else 'DaVinci Resolve · проверка фонового подключения')
            session = finish.connect(folder,launch)
            info.update(connection=session['mode'],project=session['name'],version=session['version'])
            verdict = finish.compare(folder,job)
            info['proofEngine'] = 'Resolve'
            return verdict
    except ERRORS as error:
        report('Только цвет · Проверяем варианты локально в AquaLens')
        info.update(fallback=finish.reason(error),proofEngine='AquaLens')
        versions = 'ABCE' if any(c['mix'] for c in job['clips']) else 'AE'
        offline.proofs(folder,job,versions)
        # A partial Resolve comparison can leave a choices file. Preserve it.
        choices = folder/'choices.json'
        if choices.exists():
            choices.rename(folder/'resolve-choices.json')
        return review.choose(folder,versions,label='AquaLens')


def verify(folder, job, choices, movie):
    """Compare the selected proofs with decoded frames by timestamp, including VFR."""
    points = [(t,k,i,j,False) for i,(row,k) in enumerate(zip(job['clips'], choices, strict=True))
              for j,t in enumerate(row['times'])]
    tests = '+'.join(f'lt(abs(t-{t:.8f}),0.002)' for t,*_ in points)
    w,h = review.SIZE
    vf = (f"select='{tests}',scale={w}:{h}:flags=area:in_color_matrix=bt709:"
          f"force_original_aspect_ratio=decrease:force_divisible_by=2,format=rgb24,"
          f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2")
    pixels = subprocess.check_output(media.FF+['-xerror','-i',movie,'-map','0:v:0','-vf',vf,
        '-fps_mode','vfr','-an','-f','rawvideo','-'])
    frames = np.frombuffer(pixels,np.uint8).reshape(len(points),h,w,3)
    return review.verify_samples(folder,frames,points)


def release_stills(folder, job, keep_media):
    # The report embeds the compared images. Only Resolve needs the short
    # ProRes pairs later, and only after a successful connection.
    for i, row in enumerate(job['clips']):
        for j in range(len(row['samples'])):
            for key in 'ABCDE':
                (folder/'proof'/f'{key}-{i}-{j}.png').unlink(missing_ok=True)
        if not keep_media:
            for file in offline.sources(folder,job,i):
                file.unlink(missing_ok=True)


def finish_recording(source, duration, trim, grade, cuts, settings, directory, render):
    """Keep the Resolve decision local even if the initial analysis used Astra."""
    folder = directory/'Resolve'
    info = dict(engine='AquaLens',mode='whole',launchAllowed=settings.get('launchResolve',False),
                duration=duration,sources=[Path(source).name],manualMovie=settings['manualMovie'])
    info['turtleLooks'] = [dict(start=w['start'],span=w['span'],look=w['zones']['turtleLook'])
                           for w in grade.get('tracks',()) if (w.get('zones') or {}).get('turtleLook')]
    color_report.movie_link(info)
    job = verdict = None
    previous = os.environ.get('AQUALENS_AGENT')
    try:
        os.environ['AQUALENS_AGENT'] = 'qwen'
        folder.mkdir(mode=0o700)
        job = prepare(folder,source,duration,trim,grade,cuts)
        info['cuts'] = [dict(source=0,start=r['start'],end=r['end']) for r in job['clips']]
        verdict = compare(folder,job,info,info['launchAllowed'])
        info['choices'] = verdict['choices']
    except ERRORS as error:
        report('Только цвет · Сохраняем цвет AquaLens без дополнительного микшера')
        info.update(proofEngine='none',localFallback=finish.reason(error))
    finally:
        if previous is None:
            os.environ.pop('AQUALENS_AGENT',None)
        else:
            os.environ['AQUALENS_AGENT'] = previous
    if verdict:
        recipes = [dict(start=r['start'],end=r['end'],choice=k,cdl=r['cdl'],mix=r['mix'])
                   for r,k in zip(job['clips'],info['choices'],strict=True) if k != 'A']
        movie = None
        try:
            movie = render(dict(grade,recipes=recipes))
            report('Только цвет · Сверка MP4 с выбранными кадрами')
            info['verification'] = verify(folder,job,info['choices'],movie)
        except ERRORS as error:
            info['verificationError'] = finish.reason(error)
            if not recipes and movie is None:
                raise
            if recipes:
                report('Только цвет · Пробы разошлись, возвращаем цвет AquaLens')
                info['choices'] = ['A']*len(job['clips'])
                verdict['choices'] = info['choices']
                movie = render(grade)
                info['reverted'] = True
                try:
                    info['verification'] = verify(folder,job,info['choices'],movie)
                except ERRORS as retry:
                    info['baseVerificationError'] = finish.reason(retry)
        finish.save_report(folder,job,info,verdict,directory)
    else:
        render(grade)
    if info.get('proofEngine') == 'Resolve':
        info['explanation'] = 'Пробы цвета в DaVinci Resolve'
    elif info.get('proofEngine') == 'AquaLens':
        info['explanation'] = 'Пробы цвета в AquaLens. ' + color_report.explanation(info)
    else:
        info['explanation'] = 'Сохранена основная коррекция без сравнения проб.'
    if info.get('reverted'):
        info['explanation'] += ' Пробы разошлись, сохранена основа.'
    if verdict and not info.get('verification'):
        info['explanation'] += ' Не удалось сверить цвет MP4 с пробами.'
    if job and info.get('report'):
        try:
            release_stills(folder, job, 'connection' in info)
        except OSError:
            info['cleanupFailed'] = True
    with (directory/'result.json').open('x') as f:
        json.dump(info,f,ensure_ascii=False,allow_nan=False,indent=2)
