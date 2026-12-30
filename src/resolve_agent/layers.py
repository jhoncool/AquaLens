"""Shared foreground masks for already aligned clips. One mask index per displayed frame."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import signal
import shutil
import subprocess as sp
import tempfile
import time
import urllib.request

import numpy as np
from PIL import Image
from analyze import root
from reel import box, report
from .media import FF

COMMAND = Path(__file__).with_name('sam_worker.py')
SEG = root/'segmentation'
CHECKPOINT = 'sam3.1_multiplex_fp16.safetensors'


def hint(zones, label=''):
    if not zones or not zones.get('subjectPower') or zones.get('focus') not in ('single','group','school'):
        return None
    actors = zones.get('actors') or []
    if actors and not any(a.get('strength',1) > 0 for a in actors):
        return None
    actor = next((a for a in actors if a.get('strength',1)>0), {})
    rect = box(actor.get('box')) or box(zones.get('box'))
    if not rect:
        return None
    text = (str(actor.get('name',''))+' '+str(zones.get('subject',''))+' '+label).lower()
    prompt = 'fish'
    for pattern, words in [('sea turtle', ('черепах','turtle')), ('clownfish', ('клоун','clownfish')),
                           ('scuba diver', ('дайвер','diver','акваланг')), ('stingray', ('скат','stingray')),
                           ('shark', ('акул','shark')), ('octopus', ('осьминог','octopus')),
                           ('dolphin',('дельфин','dolphin'))]:
        if any(k in text for k in words):
            prompt = pattern
            break
    if zones['focus'] != 'single':
        if prompt=='fish':
            prompt = 'school of fish'
        rect = box(zones.get('box')) or rect
        return dict(prompt=prompt, box=rect, group=True)
    return dict(prompt=prompt, box=rect)


def ready():
    try:
        # Do not send frames to an unrelated ComfyUI (or an HTTP proxy).
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with client.open('http://127.0.0.1:18288/api/object_info/CheckpointLoaderSimple',timeout=2) as response:
            return CHECKPOINT.encode() in response.read(2_000_000)
    except (OSError, ValueError):
        return False


@contextmanager
def detector(needed):
    server = None
    try:
        available = needed and (SEG/'models/checkpoints'/CHECKPOINT).is_file()
        if available and not ready():
            report('SAM 3.1 · запускаем локальный ComfyUI')
            try:
                server = sp.Popen([SEG/'start-comfy.sh'],cwd=SEG,stdin=sp.DEVNULL,
                                  stdout=sp.DEVNULL,stderr=sp.DEVNULL,start_new_session=True)
                for _ in range(90):
                    if server.poll() is not None or ready():
                        break
                    time.sleep(1)
            except OSError:
                available = False
        yield available and ready()
    finally:
        if server is not None and server.poll() is None:
            server.terminate()
            try:
                server.wait(15)
            except sp.TimeoutExpired:
                server.kill()
                server.wait()


def isolated_worker(tmp, command, timeout, payload=None):
    with (tmp/'worker.log').open('w') as log:
        proc = sp.Popen(command,cwd=tmp,
                        stdin=sp.PIPE,stdout=log,stderr=log,start_new_session=True,
                        env=dict(os.environ,HF_HUB_OFFLINE='1',NO_PROXY='127.0.0.1,localhost'))
        try:
            proc.communicate(payload,timeout=timeout)
            if proc.returncode:
                raise ValueError('Нет надёжной маски')
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid,signal.SIGTERM)
                try:
                    proc.wait(15)
                except sp.TimeoutExpired:
                    os.killpg(proc.pid,signal.SIGKILL)
                    proc.wait()


def run_worker(tmp, request):
    isolated_worker(tmp,[SEG/'.venv/bin/python','-I','-B',COMMAND,SEG],
                    240+request['frames']*6,json.dumps(request,allow_nan=False).encode())
    return json.loads((tmp/'track.json').read_text())


def stem(folder, job, index):
    return folder/'media'/f"{job['run']}-{index+1:03}"


def fingerprint(path):
    # Encoded frame checksums ignore the ProRes file creation date.
    manifest = sp.check_output(FF+['-i',path,'-map','0:v:0','-c','copy','-f','framecrc','-'])
    return hashlib.sha256(manifest).hexdigest()


def manual_source(library, identifier):
    if not library:
        return None
    path = Path(library)/identifier/'manual.mp4'
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError('Недопустимая ссылка на маску')
    return path if path.is_file() else None


def pack(base, mask, output, frames, size, *, mask_size=None):
    """Store straight RGB with soft alpha in a single ProRes 4444 foreground."""
    if mask.is_dir():
        images = ['-framerate','30','-i',mask/'%09d.png']
    else:
        images = ['-protocol_whitelist','file','-i',mask]
    # Reject short/long tracks before alphamerge could repeat or drop a frame.
    matches = sp.check_output(FF+images+['-map','0:v:0','-c','copy','-f','framecrc','-'],text=True)
    mw,mh = mask_size or size
    if (sum(line.startswith('0,') for line in matches.splitlines()) != frames
            or f'#dimensions 0: {mw}x{mh}' not in matches.splitlines()):
        raise ValueError('Размер или число кадров маски не совпадает со сценой')
    sigma = max(.7, max(size)/1600)
    scale = '' if [mw,mh]==list(size) else f'scale={size[0]}:{size[1]}:flags=bicubic,'
    vf = ('[0:v]format=yuv444p10le,setpts=N/(30*TB)[rgb];'
          f'[1:v]format=gray,{scale}gblur=sigma={sigma:.4f},settb=1/30,setpts=N[m];'
          '[rgb][m]alphamerge=shortest=1,format=yuva444p10le[fg]')
    sp.run(FF+['-i',base,*images,'-filter_complex',vf,'-map','[fg]','-an',
               '-c:v','prores_ks','-profile:v','4','-alpha_bits','16',
               '-colorspace','bt709','-color_trc','bt709','-color_primaries','bt709',output],
           check=True,timeout=120+frames)
    check_media(output,frames,size)


def check_media(path, frames, size):
    rows = sp.check_output(FF+['-i',path,'-map','0:v:0','-c','copy','-f','framecrc','-'],
                           text=True).splitlines()
    if (sum(r.startswith('0,') for r in rows) != frames
            or f'#dimensions 0: {size[0]}x{size[1]}' not in rows):
        raise ValueError('Повреждён видеослой')


def alpha(path, samples, size):
    vf = ("select='"+'+'.join(f'eq(n,{n})' for n in samples)+"',alphaextract,"
          f'scale={size[0]}:{size[1]}:flags=area,format=gray')
    data = sp.check_output(FF+['-i',path,'-vf',vf,'-an','-fps_mode','passthrough',
                              '-f','rawvideo','-'],timeout=180)
    return np.frombuffer(data,np.uint8).reshape(len(samples),size[1],size[0])


def reserve(folder, job, frames):
    """Reserve room for one full-resolution RGBA layer and the remaining render."""
    width,height = job['size']
    total = sum(row['frames'] for row in job['clips'])
    # The 4K ProRes 4444 layer with a soft matte measured ~1.2 bytes/pixel.
    # Keep a separate allowance for the final ProRes, MP4 and Resolve proofs.
    samples = sum(len(row['samples'])*3+len(row['control'])*2 for row in job['clips'])
    estimate = width*height*(frames*1.4 + total*.4 + samples*1.6)
    if shutil.disk_usage(folder).free < 1_000_000_000 + estimate:
        raise OSError('Мало места для слоёв Resolve')


def generate(folder, job, i, detection, *, refine=False):
    row = job['clips'][i]
    prefix = stem(folder,job,i)
    size = job.get('size',[1920,1080])
    raw, base = (Path(f'{prefix}-{key}.mov') for key in ('raw','base'))
    key = 'refined' if refine else 'subject'
    dest = Path(f'{prefix}-{key}.mov')
    with tempfile.TemporaryDirectory(dir=folder) as work:
        tmp = Path(work)
        # Limit inference and scratch PNGs, never rescale either full-colour layer.
        tracking = size
        if max(size)>1920:
            tracking = [max(2,round(k*960/max(size))*2) for k in size]
            proxy = tmp/'tracking.mov'
            sp.run(FF+['-i',raw,'-an','-vf',f'scale={tracking[0]}:{tracking[1]}:flags=area',
                       '-pix_fmt','yuv420p','-c:v','libx264','-preset','veryfast','-crf','12',
                       '-fps_mode','passthrough',proxy],timeout=120+row['frames'],check=True)
            check_media(proxy,row['frames'],tracking)
            raw = proxy
        if refine:
            seeds = alpha(Path(f'{prefix}-subject.mov'),[row['anchor']],tracking)
            Image.fromarray(seeds[0]).save(tmp/'seed.png')
        request = dict(row['hint'], frames=row['frames'], anchor=row['anchor'], refine=refine,
                       source=str(raw.resolve()), detect=detection)
        result = run_worker(tmp,request)
        if result['chosen'] not in ('pass-1','pass-2','pass-3','group'):
            raise ValueError('Неизвестный вариант маски')
        result['trackingSize'] = tracking
        pack(base,tmp/result.pop('chosen')/'0',tmp/'fg.mov',row['frames'],size,mask_size=tracking)
        (tmp/'fg.mov').rename(dest)
        row[key] = result
        report(f"Маска {i+1} · {result['detector']} → {result['tracker']}")


def prepare(folder, job, enabled, library=None):
    available = enabled and (SEG/'.venv/bin/python').is_file() and (SEG/'segment.py').is_file()
    pending = []
    for i,row in enumerate(job['clips']):
        if row.get('keepBase') or not row.get('layers'):
            continue
        prefix = stem(folder,job,i)
        raw = Path(f'{prefix}-raw.mov')
        if not enabled and not library:
            if row.get('hint'):
                row['maskStatus'] = 'disabled'
            continue
        identifier = fingerprint(raw)
        row['maskID'] = identifier
        source = manual_source(library,identifier)
        if source:
            reserve(folder,job,row['frames'])
            validate_manual(source,row['frames'])
            pack(Path(f'{prefix}-base.mov'),source,Path(f'{prefix}-subject.mov'),
                 row['frames'],job['size'])
            row['subject'] = dict(detector='sam-ui',tracker='manual')
        elif row.get('hint') and available:
            pending.append(i)
        elif row.get('hint'):
            row['maskStatus'] = 'unavailable' if enabled else 'disabled'
    if library and not any(c.get('subject') for c in job['clips']):
        raise ValueError('Нет подходящих ручных масок для этих кадров')
    with detector(bool(pending)) as detection:
        for i in pending:
            reserve(folder,job,job['clips'][i]['frames'])
            report(f'SAM · контур героя, сцена {i+1} из {len(job["clips"])}')
            try:
                generate(folder,job,i,detection)
            except (OSError,ValueError,sp.SubprocessError):
                job['clips'][i]['maskStatus'] = 'unconfirmed'
                report(f'Сцена {i+1} · SAM не подтвердил контур, оставляем базовые маски AquaLens')


def validate_manual(path, frames):
    """Only accept a monochrome video aligned to the exported sam-ui plate."""
    from fractions import Fraction
    command = FF+['-protocol_whitelist','file','-i',path,'-map','0:v:0']
    manifest = sp.check_output(command+['-c','copy','-f','framecrc','-'],
                               text=True,timeout=90).splitlines()
    unit = Fraction(next(line.split()[-1] for line in manifest if line.startswith('#tb 0:')))
    pts = sorted(int(line.split(',')[2]) for line in manifest if line.startswith('0,'))
    if len(pts)!=frames or any(abs(pts[i]*unit - i/30)>.002 for i in range(frames)):
        raise ValueError('Время ручной маски не совпадает с видео')
    data = sp.check_output(command+['-vf','scale=64:36:flags=area,format=rgb24','-an',
                    '-frames:v',str(frames),'-fps_mode','passthrough','-f','rawvideo','-'],
                    timeout=120+frames)
    image = np.frombuffer(data,np.uint8).reshape(frames,36,64,3)
    if (np.ptp(image,axis=-1)>12).mean()>.002 or image.max()<96 or image.min()>48:
        raise ValueError('Для sam-ui нужен чёрно-белый видеослой')


def library(folder, job, choices):
    """Exchange video files, never an access token or an executable sam-ui session."""
    target = folder.parent/'Masks'
    entries = []
    for index,(row,choice) in enumerate(zip(job['clips'],choices,strict=True)):
        if not row.get('maskID'):
            continue
        identifier = row['maskID']
        foreground = 'refined' if choice in row.get('useRefined',[]) else 'subject'
        entry = dict(scene=index+1,id=identifier,frames=row['frames'],size=job['size'],fps=30,
                     selected=choice,mask=row.get(foreground),anchor=row['anchor'])
        entries.append(entry)
        directory = target/identifier
        if directory.exists():
            continue  # Identical repeated shot.
        directory.mkdir(mode=0o700,parents=True)
        prefix = stem(folder,job,index)
        for name,source,vf in [('clip','raw','format=yuv420p'),
                               ('mask',foreground,'alphaextract,format=yuv420p')]:
            if name=='mask' and not row.get(foreground):
                continue
            sp.run(FF+['-i',Path(f'{prefix}-{source}.mov'),'-map','0:v:0','-an','-vf',vf,
                       '-c:v','libx264','-crf','14','-preset','veryfast','-movflags','+faststart',
                       directory/f'{name}.mp4'],timeout=180+row['frames'],check=True)
    if entries:
        (target/'index.json').write_text(json.dumps(entries,ensure_ascii=False,indent=2))
        (target/'README.txt').write_text(
            'В index.json найдите папку сцены по её номеру. В sam-ui откройте clip.mp4.\n'
            'mask.mp4 показывает выделение героя, если оно найдено. Сохраните новую чёрно-белую '
            'маску как manual.mp4 рядом с clip.mp4. Белый обозначает героя. Оставьте исходные '
            'размер, число кадров и 30 кадров/с. В настройках AquaLens выберите эту папку Masks '
            'и повторите экспорт с тем же кадрированием. Новый контур не меняется автоматически.\n')
    return len(entries)
