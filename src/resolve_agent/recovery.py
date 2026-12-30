"""Preserve the best available images. Never publish a failed movie as a final."""
import json
from pathlib import Path
import shutil
import subprocess as sp
import tempfile

from PIL import Image

from reel import report
from . import layers, media, recording, review

PREVIEW = 'AquaLens-Best-Preview.mp4'
ERRORS = (OSError, ValueError, RuntimeError, IndexError, TypeError, KeyError, sp.SubprocessError)


def package(folder, job, choices, work, codec, *, source=None, trim=None):
    """A second codec may rescue the same approved grade. Both attempts face every check."""
    other = 'h264' if codec == 'hevc' else 'hevc'
    for number, selected in enumerate((codec, other)):
        target = work/f'film-{number}.mp4'
        stats = dict(codec=selected, codecFallback=bool(number))
        try:
            if source is None:
                media.encode(folder,'D',target,selected)
            else:
                stats['audioMode'] = recording.encode(folder,job,source,trim,selected,target)
            report('Сверяем MP4 и выбранные пробы Resolve')
            stats['verification'] = review.verify_export(folder,job,choices,target)
            return target,stats
        except (ValueError, RuntimeError, sp.SubprocessError):
            if number:
                raise
            target.unlink(missing_ok=True)
            report('Повторяем упаковку проверенного рендера в '+('H.264' if other=='h264' else 'HEVC'))


def _full(folder, job, choices, target):
    """The grade must match. The private 30 fps clock is only for viewing the picture."""
    src = folder/'D.mov'
    if src.is_symlink() or not src.is_file():
        raise ValueError('Нет готового рендера')
    frames = sum(c['frames'] for c in job['clips'])
    layers.check_media(src,frames,job['size'])
    review.verify_export(folder,job,choices,src)
    scale = min(1.,1280/max(job['size']))
    size = [max(2,round(side*scale/2)*2) for side in job['size']]
    sp.run(media.FF+['-xerror','-i',src,'-map','0:v:0','-an',
                     '-vf',f'scale={size[0]}:{size[1]}:flags=area,format=yuv420p',
                     '-fps_mode','passthrough','-c:v','libx264','-preset','veryfast','-crf','16',
                     '-movflags','+faststart',target],check=True,timeout=120+frames)
    layers.check_media(target,frames,size)
    review.verify_export(folder,job,choices,target)


def _samples(folder, job, choices, work, target):
    """If the render itself failed, use the winning control frames or the safe base."""
    count = 0
    size = job.get('size',[1920,1080])
    scale = min(1.,960/max(size))
    shape = tuple(max(2,round(n*scale/2)*2) for n in size)
    for i,(row,key) in enumerate(zip(job['clips'],choices,strict=True)):
        if key not in ('A','B','C','E','F','G','H','Z') or row.get('keepBase'):
            key = 'A'
        for variant,motion in ((key,True),(key,False),('A',False)):
            before = count
            for j in range(len(row.get('control' if motion else 'samples',[]))):
                try:
                    image = review.proof(folder,variant,i,j,motion=motion)
                except (ValueError,OSError):
                    continue
                image.resize(shape,Image.Resampling.BOX).save(work/f'{count:05d}.png')
                count += 1
            if count>before:
                break
    # An interruption just after the first assembly may leave zero Resolve
    # proofs. Use only our own prepared base plates and explicitly identify
    # this preview as local. Do not infer a final grade or contact a model.
    local = not count
    if local:
        from .draft import read
        for i,row in enumerate(job['clips']):
            points = row.get('control') or row['samples']
            path = Path(f'{layers.stem(folder,job,i)}-base.mov')
            if (not path.is_file() or path.is_symlink()
                    or path.resolve().parent!=folder.resolve()/'media'):
                continue
            try:
                layers.check_media(path,row['frames'],size)
                frames = read(path,points,shape)
            except ERRORS:
                continue
            for rgb in frames:
                Image.fromarray(rgb).save(work/f'{count:05d}.png')
                count += 1
    if not count:
        raise ValueError('Нет готовых проб')
    sp.run(media.FF+['-framerate','10' if local else '5','-i',work/'%05d.png','-an','-pix_fmt','yuv420p',
                     '-c:v','libx264','-crf','14','-movflags','+faststart',target],
           check=True,timeout=120+count)
    layers.check_media(target,count,shape)
    return 'local' if local else 'samples'


def preserve(folder, stage, job, verdict):
    if not job or stage not in ('layers','proof','render','verify'):
        return None
    try:
        choices = verdict['choices'] if verdict else ['A']*len(job['clips'])
        if not verdict and (folder/'choices.json').is_file():
            # A failure may have occurred while rebuilding D, after the critic finished.
            records = json.loads((folder/'choices.json').read_text())['shots']
            if len(records)==len(choices):
                choices = [r.get('selected','A') for r in records]
        dest = folder.parent/PREVIEW
        with tempfile.TemporaryDirectory(dir=folder) as directory:
            work = Path(directory)
            target = work/'preview.mp4'
            kind = 'samples'
            if stage=='verify' and verdict:
                try:
                    _full(folder,job,choices,target)
                    kind = 'render'
                except ERRORS:
                    target.unlink(missing_ok=True)
            if kind=='samples':
                kind = _samples(folder,job,choices,work,target)
            # The output volume may not support hard links. Never overwrite another preview.
            with target.open('rb') as src, dest.open('xb') as dst:
                try:
                    shutil.copyfileobj(src,dst,1024*1024)
                    dst.flush()
                except OSError:
                    dest.unlink(missing_ok=True)
                    raise
            return kind
    except ERRORS:
        return None
