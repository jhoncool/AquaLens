"""Pairs of frame-aligned clips, produced from the exact same shot plan."""
import json
from pathlib import Path
import secrets
import shutil
import subprocess as sp
import tempfile

import numpy as np

from analyze import root
from subjects import detail
from survey import cv2
from reel import cut_filters, cut_source, report, FPS, video_encoder
from . import motion

FF = [root / "video/bin/ffmpeg", "-nostdin", "-v", "error", "-n"]


def mixer(rgb):
    """One calibration per shot. Suppress reconstruction if R is already present."""
    pixels = rgb.reshape(-1, 3).astype(float) / 255
    red, green, blue = pixels.T
    valid = (green > .09) & (green < .96)
    if np.count_nonzero(valid) < .06 * len(green):
        return None
    red, green, blue = (c[valid] for c in (red, green, blue))
    if np.mean(red < .06) < .44 or np.median(blue) < .8*np.median(green):
        return None
    low, median, high = np.percentile(blue-green, [15, 50, 75])
    # The neutral point is below that of open blue water. Don't turn the
    # entire anemone warm when a broad green region dominates the foreground.
    anchor = np.clip(median + .38*(high-median) - .55*np.clip(-.06-low, 0, .09), -.065, .081)
    floor, ceiling = np.percentile(green, [2, 99])
    black = np.clip(.05+.53*(floor-.27), .012, .175)
    scale = np.clip(.905/max(.50, ceiling-black), 1.02, 1.355)
    return [round(float(x), 5) for x in (anchor, black, scale)]


def balance(rgb):
    """Fit one mild ASC CDL correction to a whole shot, never per frame."""
    pixels = rgb.reshape(-1, 3).astype(float) / 255
    y = pixels @ np.array([.2126, .7152, .0722])
    lo, hi = np.percentile(y, [1.5, 99.5])
    # Place the toe using luminance. Do not crush a dark animal to match
    # blue water or stretch a shot that is dark throughout.
    toe = float(np.clip(.64*(lo-.047), 0, .108)) if hi > .42 else 0.
    slope = np.clip(.956/max(.40, hi-toe), 1., 1.185) if hi > .42 else 1.
    # Restrict white balance to bright, low-chroma surfaces. With no
    # neutral in the shot keep the original relative channel gains.
    white = pixels[(y > .56) & (y < .924) & (np.ptp(pixels,axis=1) < .155)]
    gain = np.ones(3)
    if len(white) > .012*len(y):
        grey = np.median(white, axis=0)
        gain = np.clip(1.+.60*(grey.mean()/grey-1), .943, 1.057)
    saturation = np.clip(1.072-.20*max(0., slope-1.), 1., 1.072)
    return [round(float(v), 5) for v in (*np.minimum(1.24,gain*slope), -toe*slope, saturation)]


def calibration(clip, estimate=mixer, *, frames=None):
    if frames:
        select = "select='"+'+'.join(f'eq(n,{n})' for n in frames)+"'"
    else:
        select = 'fps=3'
    data = sp.check_output(FF + ["-i", clip, "-an", "-vf",
        select+",scale=320:180:flags=area", "-fps_mode","passthrough","-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
        timeout=240)
    samples = np.frombuffer(data, np.uint8).reshape(-1, 180, 320, 3)
    if not len(samples):
        raise ValueError("Пустой фрагмент")
    return estimate(samples[:, :169])


def proof_frames(frames, anchor):
    """Keep the anchor and two distinct views spread over the shot."""
    if frames <= 3:
        return list(range(frames))
    anchor = min(frames - 1, max(0, anchor))
    early, middle, late = round(.16 * frames), frames // 2, round(.82 * frames)
    # A fish may appear only near a cut. In that case replace the nearby
    # sample with the midpoint instead of counting the same view twice.
    gap = max(1, round(.14 * frames))
    if anchor - early < gap:
        return [anchor, middle, late]
    if late - anchor < gap:
        return [early, middle, anchor]
    return [early, anchor, late]


def detail_focus(clip, frames):
    """Use the actual proof frame after trimming, scaling and date removal."""
    if cv2 is None:
        return None
    vf = ("select='"+'+'.join(f'eq(n,{n})' for n in frames)+"',"
          "scale=320:180:flags=bilinear,format=rgb24")
    data = sp.check_output(FF + ['-i',clip,'-an','-vf',vf,'-fps_mode','vfr',
                                 '-f','rawvideo','-'],timeout=90)
    images = np.frombuffer(data,np.uint8).reshape(-1,180,320,3)
    if len(images) != len(frames):
        raise ValueError("Пропущен кадр для сравнения")
    marks = [(mark.strength,i,mark) for i,frame in enumerate(images)
             if (mark := detail(frame,cv2)) and mark.strength >= .46]
    if not marks:
        return None
    _,i,mark = max(marks)
    x = max(0,min(1440,round(1920*mark.x)-240))
    y = max(0,min(810,round(1080*mark.y)-135))
    return [i,x,y,x+480,y+270]


def normalize(src, target, vf, audio=None, af=None, *, input_options=()):
    args = FF + [*input_options, "-i", src]
    if audio is not None:
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                 "-map", "0:v:0", "-map", audio, "-af", af,
                 "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2"]
    else:
        args += ["-map", "0:v:0", "-an"]
    args += ["-vf", vf, "-color_primaries", "bt709", "-color_trc", "bt709",
             "-colorspace", "bt709", "-profile:v", "1"]
    # The bundled FFmpeg can also be a build without the VideoToolbox encoder.
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        encoded = Path(tmp) / "clip.mov"
        result = sp.run(args + ["-c:v", "prores_videotoolbox", "-pix_fmt", "p210le", encoded],
                        stderr=sp.DEVNULL, timeout=180)
        if result.returncode:
            encoded = Path(tmp) / "cpu.mov"
            sp.run(args + ["-c:v", "prores_ks", "-pix_fmt", "yuv422p10le", encoded],
                   timeout=180, check=True)
        encoded.rename(target)


def prepare(folder, inputs, shots, settings, trim, *, label="Resolve"):
    if shutil.disk_usage(folder).free < 3_000_000_000 + sum(s.frames for s in shots)*1_400_000:
        raise OSError("Мало места для двух слоёв ProRes")
    folder = Path(folder)
    run = secrets.token_hex(5)
    (folder / 'proof').mkdir()
    (folder / 'media').mkdir()
    sound = settings['sound'] and any(not s.moment.photo and inputs[s.moment.source]['audio']
                                      for s in shots)
    clips = []
    for i, shot in enumerate(shots):
        item = inputs[shot.moment.source]
        report(f"{label} · подготовка слоёв {i+1} из {len(shots)}")
        vf, audio, af, fade = cut_filters(shots, i, item, settings, sound, apply_fade=False)
        camera = (motion.estimate(item,shot,settings.get('stamp','crop') == 'crop')
                  if settings.get('calm',True) else None)
        paths = {}
        for mode in ('base', 'raw'):
            target = folder/'media'/f'{run}-{i+1:03}-{mode}.mov'
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                src = Path(tmp) / 'cut.mov'
                cut_source(trim, item, shot, settings, src, original=mode == 'raw',camera=camera)
                normalize(src, target, vf, audio if mode == 'base' else None, af)
            paths[mode] = target
        mix = calibration(paths['raw']) if not shot.moment.photo else None
        cdl = calibration(paths['base'], balance)
        anchor = round((shot.moment.center-shot.start)*FPS)
        times = proof_frames(shot.frames, anchor)
        clip = dict(frames=shot.frames, mix=mix, cdl=cdl, samples=times)
        if (shot.moment.grade.get("zones") or {}).get("turtleLook"):
            clip["keepBase"] = True
        if camera:
            clip['zoom'] = camera['zoom']
        if mix and (rect := detail_focus(paths['raw'],times)):
            clip['detail'] = rect
        clips.append(clip)
    data = dict(run=run, sound=sound, clips=clips, fade=fade)
    (folder/'job.json').write_text(json.dumps(data, allow_nan=False))
    return data


def verify(path, frames, sound):
    """Check every presented timestamp, dimensions and decoded audio duration."""
    from fractions import Fraction
    rows = sp.check_output(FF + ['-i',path,'-map','0:v:0','-c','copy','-f','framecrc','-'],
                           timeout=120, text=True).splitlines()
    if '#dimensions 0: 1920x1080' not in rows:
        raise ValueError('Unexpected render dimensions')
    unit = Fraction(next(r for r in rows if r.startswith('#tb 0:')).split()[-1])
    pts = sorted(int(r.split(',')[2]) for r in rows if r.startswith('0,'))
    if len(pts) != frames or any(abs(float(t*unit)-i/FPS) > .002 for i,t in enumerate(pts)):
        raise ValueError('Unexpected video duration or sync')
    if sound:
        audio = sp.check_output(FF + ['-i',path,'-map','0:a:0','-ac','1','-ar','48000',
                                      '-f','s16le','-'],timeout=120)
        if abs(len(audio)//2 - frames*1600) > 2048:
            raise ValueError('Unexpected audio duration')


def encode(folder, version, out, codec):
    data = json.loads((folder/'job.json').read_text())
    frames = sum(c['frames'] for c in data['clips'])
    src = folder/f'{version}.mov'
    verify(src,frames,data['sound'])
    fade = data['fade']
    vf = 'format=yuv420p'
    if fade:
        vf += f',fade=t=out:s={frames-fade-1}:n={fade}'
    encoder = video_encoder(codec)
    audio = ['-map','0:a:0','-c:a','aac','-b:a','192k'] if data['sound'] else ['-an']
    sp.run(FF + ['-xerror','-i',src,'-map','0:v:0','-vf',vf,*encoder,*audio,
                '-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709',
                '-movflags','+faststart',out],check=True,timeout=600)
    verify(out,frames,data['sound'])
