"""One source frame per Resolve frame. The 30 Hz clock is private to the editor."""
from bisect import bisect_left
from fractions import Fraction
import json
from pathlib import Path
import secrets
import shutil
import subprocess as sp
import tempfile

from reel import report
from . import layers, media


def clock(path):
    lines = sp.check_output(media.FF+['-i',path,'-map','0:v:0','-c','copy',
                                      '-f','framecrc','-'],text=True).splitlines()
    unit = Fraction(next(line.split()[-1] for line in lines if line.startswith('#tb 0:')))
    size = next(line.split()[-1] for line in lines if line.startswith('#dimensions 0:'))
    packets = sorted((int(line.split(',')[2]),int(line.split(',')[3]))
                     for line in lines if line.startswith('0,'))
    if not packets or any(b[0] <= a[0] for a,b in zip(packets,packets[1:])):
        raise ValueError('Некорректная последовательность кадров')
    return dict(size=list(map(int,size.split('x'))),unit=str(unit),
                ticks=[p[0] for p in packets],last=packets[-1][1])


def timestamps(data):
    unit = float(Fraction(data['unit']))
    return [tick*unit for tick in data['ticks']]


def assert_clock(expected, actual):
    a,b = expected['ticks'],actual['ticks']
    ratio = Fraction(expected['unit']) / Fraction(actual['unit'])
    if len(a) != len(b) or any(t*ratio.numerator != s*ratio.denominator for t,s in zip(a,b)):
        raise ValueError('Изменилось время показа кадров')
    def end(data):
        return data['tracks'][0][1] if 'tracks' in data else float(
            (data['ticks'][-1]+data['last'])*Fraction(data['unit']))
    if abs(end(expected)-end(actual)) >= .002:
        raise ValueError('Изменилась длительность видео')
    if len(expected.get('tracks',[])) != len(actual.get('tracks',[])):
        raise ValueError('Изменилось число звуковых дорожек')
    for src,dst in zip(expected.get('tracks',[])[1:],actual.get('tracks',[])[1:]):
        if max(abs(a-b) for a,b in zip(src,dst,strict=True)) >= .002:
            raise ValueError('Изменилась синхронизация звука')


def split(source, directory, run, layer, offsets):
    # Index by decoded display order. A frame-rate converter here would drop
    # or duplicate frames before the actual grade, even on constant 60 fps.
    target = directory/f'{run}-%03d-{layer}.mov'
    vf = 'settb=1/30,setpts=N:strip_fps=1,setsar=1'
    args = media.FF+['-i',source,'-map','0:v:0','-an','-vf',vf,'-r','30',
                     '-fps_mode','cfr','-color_primaries','bt709',
                     '-color_trc','bt709','-colorspace','bt709','-profile:v','1']
    segments = ['-f','segment','-segment_start_number','1','-reset_timestamps','1']
    if offsets:
        segments += ['-segment_frames',','.join(map(str,offsets))]
    else:
        segments += ['-segment_time','86400']
    with tempfile.TemporaryDirectory(dir=directory) as work:
        for encoder,pix in [('prores_videotoolbox','p210le'),('prores_ks','yuv422p10le')]:
            with tempfile.TemporaryDirectory(dir=work) as stage:
                output = Path(stage)/target.name
                command = args+['-c:v',encoder,'-pix_fmt',pix,*segments,output]
                result = sp.run(command,stderr=sp.DEVNULL)
                if result.returncode:
                    continue
                files = list(Path(stage).glob('*.mov'))
                if len(files) != len(offsets)+1:
                    raise ValueError('Неполные слои Resolve')
                for file in files:
                    file.rename(directory/file.name)
                return
    raise RuntimeError('Не удалось подготовить ProRes')


def prepare(folder, source, duration, trim, grade, cuts, settings):
    (folder/'proof').mkdir()
    directory = folder/'media'
    directory.mkdir()
    run = secrets.token_hex(5)
    original = clock(source)
    original['tracks'] = json.loads(sp.check_output([trim,'--track-times',source]))
    pts = timestamps(original)
    count = len(pts)
    width,height = original['size']
    if shutil.disk_usage(folder).free < 1_000_000_000 + count*width*height*1.8:
        raise OSError('Мало места для слоёв Resolve')
    bounds = sorted({0,count,*(bisect_left(pts,t-.000001) for t in cuts)})
    if len(bounds)>61:
        raise ValueError('Для одной записи поддерживается до 60 непрерывных сцен')
    report('Только цвет · базовая коррекция в исходном размере')
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        base = Path(tmp)/'base.mov'
        sp.run([trim,'--full-prores',source,base,'prores'],check=True,
               input=json.dumps(grade,allow_nan=False).encode())
        measured = clock(base)
        before,after = timestamps(original),timestamps(measured)
        if len(before)!=len(after) or any(abs(a-b)>=.002 for a,b in zip(before,after)):
            raise ValueError('Изменились метки кадров до обработки Resolve')
        size = measured['size']
        if sorted(size) != sorted(original['size']):
            raise ValueError('Изменились границы кадра')
        split(base,directory,run,'base',bounds[1:-1])
    split(source,directory,run,'raw',bounds[1:-1])
    (folder/'source-clock.json').write_text(json.dumps(original))
    job = dict(run=run, sound=False, fade=0, whole=True, size=size, clips=[])
    for i,(left,right) in enumerate(zip(bounds,bounds[1:])):
        prefix = layers.stem(folder,job,i)
        raw,base = (Path(f'{prefix}-{layer}.mov') for layer in ('raw','base'))
        frames = right-left
        for path in (raw,base):
            layers.check_media(path,frames,size)
        a,b = pts[left],pts[right] if right<count else duration
        tracks = [w for w in grade.get('tracks',[]) if w['start'] < b-.000001
                  and w['start']+w['span'] > a+.000001]
        protected = bool(grade.get('colonies')) or any(
            (w.get('zones') or {}).get('turtleLook') or (w.get('grade') or {}).get('amount')==0
            or (w.get('grade') or {}).get('colorLocked')
            or (w.get('grade') or {}).get('colonies')
            or (w.get('grade') or {}).get('detailMix')!=grade.get('detailMix') for w in tracks)
        guides = [w['zones'] for w in tracks if layers.hint(w.get('zones'))]
        guide = min(guides,key=lambda z:abs(z['center']-(a+b)/2)) if guides else None
        anchor = min(right-1,max(left,bisect_left(pts,guide['center']-.000001))) - left if guide else frames//2
        samples = sorted(set(media.proof_frames(frames,anchor)))
        job['clips'].append(dict(start=a,end=b,firstFrame=left,frames=frames,samples=samples,
            mix=media.calibration(raw,frames=samples),cdl=media.calibration(base,media.balance,frames=samples),
            keepBase=protected,habitat=next(((w.get('zones') or {}).get('habitat') for w in tracks
                                if (w.get('zones') or {}).get('habitat')),None),
            times=[pts[left+j] for j in samples],anchor=anchor,hint=layers.hint(guide)))
    return job


def audio_edits(expected, actual, original, rendered):
    """Restore only a measured AAC edit lost while copying packets to MP4."""
    filters = []
    for i,(src,dst,before,after) in enumerate(zip(
            expected['tracks'][1:],actual['tracks'][1:],original,rendered,strict=True)):
        extra = dst[1]-src[1]
        if abs(extra)<.002:
            continue
        if before is None or after is None or src[0]!=0 or dst[0]!=0:
            return []
        shift = before-after
        if not 0 < shift <= .25 or abs(shift-extra) >= .002:
            return []
        ticks = f'round({shift:.12f}/TB)'
        filters.extend([f'-bsf:a:{i}',f'setts=pts=PTS-{ticks}:dts=DTS-{ticks}'])
    return filters


def encode(folder, job, source, trim, codec, dest):
    clock_data = json.loads((folder/'source-clock.json').read_text())
    graded = folder/'D.mov'
    layers.check_media(graded,len(clock_data['ticks']),job['size'])
    report('Только цвет · восстанавливаем время каждого кадра и исходный звук')
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        video = Path(tmp)/'image.mp4'
        sp.run([trim,'--conform',source,graded,video,codec],check=True)
        # AVAssetWriter may infer the last duration by repeating the previous
        # gap. Conform disables B-frames, so the last packet is the last view.
        last = len(clock_data['ticks'])-1
        time = clock_data['tracks'][0][1]-timestamps(clock_data)[-1]
        if time <= 0:
            raise ValueError('Некорректная длительность последнего кадра')
        timing = f"setts=pts=PTS:dts=DTS:duration='if(eq(N,{last}),round({time:.12f}/TB),DURATION)'"
        scale = str(Fraction(clock_data['unit']).denominator)
        def mux(audio, target, filters=()):
            result = sp.run(media.FF+['-copyts','-i',video,'-i',source,'-map','0:v:0','-map','1:a?',
                '-c:v','copy','-bsf:v',timing,'-c:a',audio,*filters,'-video_track_timescale',scale,
                '-movie_timescale',scale,'-movflags','+faststart',target])
            if result.returncode:
                return None
            finished = clock(target)
            finished['tracks'] = json.loads(sp.check_output([trim,'--track-times',target]))
            if finished['size'] != job['size']:
                raise ValueError('Изменился размер кадра')
            return finished

        for audio in ('copy','aac'):
            target = Path(tmp)/(audio+'.mp4')
            finished = mux(audio,target)
            if finished is None:
                continue
            if audio=='copy' and len(clock_data['tracks'])==len(finished['tracks']) and any(
                    abs(a[1]-b[1])>=.002 for a,b in zip(clock_data['tracks'][1:],finished['tracks'][1:])):
                def edits(path):
                    return json.loads(sp.check_output([trim,'--audio-edits',path]))
                filters = audio_edits(clock_data,finished,edits(source),edits(target))
                if filters:
                    report('Только цвет · восстанавливаем старт исходного звука AAC')
                    target = Path(tmp)/'aligned.mp4'
                    finished = mux(audio,target,filters)
                    if finished is None:
                        raise ValueError('Не удалось восстановить начало звука')
                    audio = 'copy-aligned'
            assert_clock(clock_data,finished)
            target.rename(dest)
            return audio
    raise ValueError('Не удалось сохранить звук')
