"""Explicit local preview only. Never creates the selected movie or result.json."""
from html import escape
from pathlib import Path
import subprocess as sp

import numpy as np
from PIL import Image

from reel import report
from . import critic, layers, media, review, water
from . import report as page

NAME = 'AquaLens-Preview.html'


def read(path, points, size):
    select = "select='"+'+'.join(f'eq(n,{n})' for n in points)+"'"
    vf = select+f',scale={size[0]}:{size[1]}:flags=area:in_color_matrix=bt709,format=rgb24'
    data = sp.check_output(media.FF+['-i',path,'-vf',vf,'-an','-fps_mode','passthrough',
                         '-frames:v',str(len(points)),'-f','rawvideo','-'],timeout=240)
    return np.frombuffer(data,np.uint8).reshape(len(points),size[1],size[0],3)


def preview(folder,job,i,dest):
    row = job['clips'][i]
    prefix = layers.stem(folder,job,i)
    points = row['control']
    size = [max(2,2*round(n*min(1.,960/max(job['size']))/2)) for n in job['size']]
    raw,base = [read(Path(f'{prefix}-{key}.mov'),points,size) for key in ('raw','base')]
    preferred = 'Z' if row.get('depth') else 'F'
    power = row.get('passes',{}).get(preferred)
    local = base
    key = 'A'
    if power:
        matte = None
        if row.get('subject'):
            path = Path(f'{prefix}-subject.mov')
            matte = layers.alpha(path,points,size)
            probe = np.zeros((len(points),*review.SIZE[::-1],3),np.float32)
            confidence = critic.temporal(probe,probe,layers.alpha(path,points,review.SIZE))
            if critic.risk(confidence):
                failed = critic.correct(folder,job,i,preferred,'G','mask')
                if not failed:
                    path = Path(f'{prefix}-refined.mov')
                    confidence = critic.temporal(probe,probe,layers.alpha(path,points,review.SIZE))
                    if not critic.risk(confidence):
                        matte = layers.alpha(path,points,size)
                        key = 'G'
                if key!='G':
                    power = None
        if power:
            depth = layers.alpha(Path(f'{prefix}-depth.mov'),points,size) if row.get('depth') else None
            def predicted(j, plate):
                mask = None if matte is None else matte[j].astype(np.float32)/255.
                near = None if plate is None else plate[j].astype(np.float32)/255.
                rgb = water.apply(base[j].astype(np.float32)/255.,power,row['profile']['threshold'],mask,near)
                return np.uint8(rgb*255.+.5)
            def series(frames):
                return np.stack([review.small(Image.fromarray(frame)) for frame in frames])
            candidate = np.stack([predicted(j,depth) for j in range(len(points))])
            reference, test = series(base), series(candidate)
            veto = review.reject(review.measurements(reference,test))
            if depth is not None:
                normal = np.stack([predicted(j,None) for j in range(len(points))])
                regular = series(normal)
                if (not review.reject(review.measurements(reference,regular))
                        and (veto or review.reject(review.measurements(regular,test))=='similar')):
                    preferred,candidate,veto = 'F',normal,None
                    if key=='G' and key in row.get('useDepth',[]):
                        row['useDepth'].remove(key)
            if not veto:
                local = candidate
                key = 'G' if key=='G' else preferred
            else:
                key = 'A'
    # A time-ordered preview, not the source clock used for a final recording.
    paired = np.concatenate([raw,local],axis=2)
    sp.run(media.FF+['-f','rawvideo','-video_size',f'{size[0]*2}x{size[1]}',
           '-pixel_format','rgb24','-framerate','10','-i','-','-an','-c:v','libx264','-crf','13',
           '-pix_fmt','yuv420p','-movflags','+faststart',dest],input=paired.tobytes(),check=True,timeout=90)
    pos = points.index(row['anchor'])
    images = [Image.fromarray(img[pos]) for img in (raw,base,local)]
    return key,images


def write(folder,job,info,directory):
    directory = Path(directory)
    videos = directory/'Preview'
    videos.mkdir(mode=0o700)
    blocks = []
    choices = []
    for i,row in enumerate(job['clips']):
        report(f'Локальная проба · сцена {i+1} из {len(job["clips"])}')
        movie = videos/f'{i+1:03}.mp4'
        key,images = preview(folder,job,i,movie)
        choices.append(key)
        cut = info['cuts'][i]
        source = escape(info['sources'][cut['source']])
        label = page.PROFILES.get(row.get('profile',{}).get('name'),'Закреплённый цвет')
        desc = {'A':'Основа AquaLens','F':'Послойная коррекция','G':'Уточнённая маска',
                'Z':'Послойная коррекция'}[key]
        if row.get('depthStatus'):
            desc += ' · '+page.depth_note(row,key)
        stamp = page.clock(30*row['controlTimes'][row['control'].index(row['anchor'])])
        links = ''.join(f'<figure><img src="{page.jpeg(image,720)}"><figcaption>{title}</figcaption></figure>'
                        for image,title in zip(images,['Исходник','Основа AquaLens','Выбранная проба']))
        blocks.append(f'<section><h2>{i+1:02} · {label} · {desc}</h2>'
                      f'<p>{source} · {stamp}</p><div class="views">{links}</div>'
                      f'<p><a href="Preview/{movie.name}">Посмотреть в движении ↗</a>'
                      ' · Слева исходник, справа проба</p></section>')
    (directory/NAME).write_text(f"""<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
<title>Локальные пробы · AquaLens</title><style>{page.STYLE}
.views{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}}
.views figure{{display:block;margin:0}}.views img{{width:100%;height:auto}}.views figcaption{{display:block}}
@media(max-width:620px){{.views{{grid-template-columns:1fr}}}}</style>
<main><header><div class="brand">AquaLens / локальный просмотр</div>
<h1>Как меняется цвет</h1><p>Приблизительные пробы без подключения к Resolve.
Для просмотра использованы уменьшенные копии. Итоговый фильм не создан.</p></header>
{''.join(blocks)}</main></html>""",encoding='utf-8')
    return choices
