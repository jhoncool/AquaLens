"""Offline Video Depth Anything Small. One shot, one depth scale, no distances in metres."""
import hashlib
import json
import os
from pathlib import Path
import subprocess as sp
import sys

import numpy as np

MODEL = 'Video-Depth-Anything-Small-MLX'
REVISION = 'a12a442242291eed6b885b196cbbdb51f3bcdb87'
FILES = {
    'model.safetensors':'b5e5d669740f1f3031fbef66302aee61c50db27fe4035f9599e2b9eb09f7fea1',
    'config.json':'ee4faf2e122be15302671ce2738073e027f85e425f4c9614e9a9e463629d7685',
    'preprocessor_config.json':'ede2fae028a705e67e520f831466ec4ced711a360f24b573fc99d7ace583959d',
    'README.md':'793815a04150f37eb78698fcc9ca41526721960ce4ec75f6badcd569fe529448',
}


def verify(model):
    if model.is_symlink() or {path.name for path in model.iterdir()}!=set(FILES):
        raise ValueError('Неожиданные файлы Video Depth Anything')
    for name,expected in FILES.items():
        path = model/name
        if path.is_symlink() or not path.is_file():
            raise ValueError('Нет файла '+name)
        with path.open('rb') as data:
            if hashlib.file_digest(data,'sha256').hexdigest()!=expected:
                raise ValueError('Неверная контрольная сумма '+name)


def smooth(x,lo,hi):
    t = np.clip((x-lo)/(hi-lo),0.,1.)
    return t*t*(3.-2.*t)


def scale_range(raw):
    # Bounded sample, excluding the stamp. Normalizing each frame independently
    # would pump the colour as a fish moves towards the camera.
    sample = raw[::max(1,len(raw)//120),:int(raw.shape[1]*.92):4,::4]
    lo,hi = np.percentile(sample,[3,97])
    if not np.isfinite([lo,hi]).all() or hi-lo<max(.00001,.10*abs(hi)):
        return None
    return np.float32(lo),np.float32(hi)


def infer(rgb, output, predict, block=88, overlap=12):
    """Retain the predictor's internal temporal windows. Bound memory on long recordings."""
    if not 1<overlap<block or not len(rgb) or rgb.shape[:-1]!=output.shape:
        return False
    end = 0
    while end<len(rgb):
        start = max(0,end-overlap)
        stop = min(len(rgb),start+block)
        part = np.asarray(predict(rgb[start:stop],progress=False),np.float32)
        if part.shape!=output[start:stop].shape or not np.isfinite(part).all():
            return False
        if end:
            # Affine fit on common presentation indices only. A lost alignment
            # invalidates the candidate for this shot instead of introducing a seam.
            x = part[:overlap,::4,::4].astype(np.float64)
            y = output[start:end,::4,::4].astype(np.float64)
            x0,y0 = x-x.mean(),y-y.mean()
            gain = (x0*y0).mean()/max(1.e-10,(x0*x0).mean())
            error = np.sqrt(np.mean((gain*x0-y0)**2))
            if not .1<=gain<=10 or error>.45*y.std():
                return False
            part = part*np.float32(gain)+np.float32(y.mean()-gain*x.mean())
            ramp = np.linspace(0.,1.,overlap,dtype=np.float32)[:,None,None]
            part[:overlap] = output[start:end]*(1.-ramp)+part[:overlap]*ramp
        output[start:stop] = part
        end = stop
    return True


def stabilized(rgb,raw,bounds):
    import cv2 as cv
    lo,hi = bounds
    h,w = raw.shape[1:]
    grid = np.stack(np.meshgrid(np.arange(w),np.arange(h)),axis=-1).astype(np.float32)
    def item(i):
        frame = rgb[i]
        gray = cv.cvtColor(frame,cv.COLOR_RGB2GRAY)
        depth = np.clip((raw[i]-lo)/(hi-lo),0.,1.)
        return frame,gray,depth
    def flow(a,b):
        return grid+cv.calcOpticalFlowFarneback(a[1],b[1],None,.5,3,15,3,5,1.1,0)
    def neighbor(a,b,xy,back):
        def warp(field):
            return cv.remap(field,xy,None,cv.INTER_LINEAR,borderMode=cv.BORDER_REPLICATE)
        aligned = ((warp(back)-grid)**2).sum(axis=2)<3.
        consistent = cv.absdiff(a[0],warp(b[0])).mean(axis=2)<19.
        adjacent = warp(b[2])
        diff = np.abs(a[2]-adjacent)
        valid = aligned & consistent
        weight = .78*valid*(1.-smooth(diff,.035,.19))
        return weight*adjacent,weight,np.where(valid,diff,0.)
    current = item(0)
    previous = None
    for i in range(len(rgb)):
        total = current[2].copy()
        weights = np.ones_like(total)
        errors = np.zeros_like(total)
        following = None
        if i+1<len(rgb):
            following = item(i+1)
            forward,back = flow(current,following),flow(following,current)
            addition,weight,diff = neighbor(current,following,forward,back)
            total += addition
            weights += weight
            errors += diff
        if previous is not None:
            addition,weight,diff = previous
            total += addition
            weights += weight
            errors += diff
        confidence = np.clip((weights-1.)/.65,0.,1.)*(1.-smooth(errors,.12,.30))
        yield cv.GaussianBlur(total/weights,(0,0),1.),cv.GaussianBlur(confidence,(0,0),2.)
        if following is not None:
            previous = neighbor(following,current,back,forward)
            current = following


def matte(original,base,depth,confidence,hero=None):
    """Limit the adjustment to midtones warmed by the grade. Reserve the hero and clock."""
    import cv2 as cv
    rgb = base.astype(np.float32)/255.
    r,g,b = np.moveaxis(rgb,-1,0)
    light = rgb @ np.array([.2126,.7152,.0722],np.float32)
    added = r-original[...,0].astype(np.float32)/255.
    warm = smooth(r-b,-.07,.055)*smooth(r-g,-.16,-.018)*smooth(added,.025,.14)
    safe = cv.GaussianBlur(warm,(0,0),1.)*smooth(warm,.01,.20)
    safe *= smooth(light,.13,.26)*(1.-smooth(light,.72,.88))
    safe *= 1.-smooth(rgb.max(axis=-1),.85,.965)
    if hero is not None:
        safe *= 1.-smooth(cv.dilate(hero,np.ones((7,7),np.uint8))/255.,.005,.5)
    safe[int(.92*len(safe)):,int(.54*safe.shape[1]):] = 0.
    alpha = .35*smooth(depth,.36,.90)*confidence*safe
    return np.uint8(np.rint(255.*np.clip(alpha,0.,.35)))


def proxy(ffmpeg,source,frames,size,alpha=False):
    w,h = size
    path = Path(source.stem+'.bin')
    filters = ('alphaextract,' if alpha else '')+f'scale={w}:{h}:flags=area:in_color_matrix=bt709'
    channels = () if alpha else (3,)
    shape = (frames,h,w,*channels)
    with path.open('xb') as dst:
        sp.run([ffmpeg,'-nostdin','-v','error','-xerror','-i',source,'-map','0:v:0','-an',
                '-vf',filters,'-pix_fmt','gray' if alpha else 'rgb24','-fps_mode','passthrough',
                '-f','rawvideo','-'],stdout=dst,check=True,timeout=90+frames)
    if path.stat().st_size!=int(np.prod(shape)):
        raise ValueError('Нарушена привязка глубины к кадрам')
    return np.memmap(path,dtype=np.uint8,mode='r',shape=shape)


def process(root,prefix,frames,size):
    import cv2 as cv
    from mlx_vlm import load
    from mlx_vlm.models.video_depth_anything.generate import VideoDepthPredictor
    from mlx_vlm.models.video_depth_anything.processing_video_depth_anything import VideoDepthProcessor
    cv.setNumThreads(2)
    model = root/'depth'/MODEL
    verify(model)
    ffmpeg = root/'video/bin/ffmpeg'
    def read(layer):
        return proxy(ffmpeg,Path(f'{prefix}-{layer}.mov'),frames,size,alpha=layer=='subject')
    rgb = read('raw')
    net,_ = load(str(model))
    if net.config.metric or net.config.encoder!='vits':
        raise ValueError('Нужна модель относительной глубины Small')
    predictor = VideoDepthPredictor(net,VideoDepthProcessor(input_size=252))
    depth = np.memmap('depth.bin',dtype=np.float32,mode='w+',shape=rgb.shape[:-1])
    if not infer(rgb,depth,predictor.infer) or (bounds:=scale_range(depth)) is None:
        return dict(status='unstable')
    base = read('base')
    hero = read('subject') if Path(f'{prefix}-subject.mov').is_file() else None
    active = 0
    for n,(z,confidence) in enumerate(stabilized(rgb,depth,bounds)):
        mask = matte(rgb[n],base[n],z,confidence,None if hero is None else hero[n])
        active += np.count_nonzero(mask>=12)
        if not cv.imwrite(f'{n:09d}.png',mask,[cv.IMWRITE_PNG_COMPRESSION,1]):
            raise OSError('Не удалось сохранить карту глубины')
    fraction = active/depth.size
    return dict(status='ready' if fraction>=.003 else 'weak',coverage=round(float(fraction),5))


if __name__=='__main__':
    os.environ['HF_HUB_OFFLINE'] = '1'
    if sys.argv[1]=='--check':
        verify(Path(sys.argv[2]))
    else:
        result = process(Path(sys.argv[1]),Path(sys.argv[2]),int(sys.argv[3]),list(map(int,sys.argv[4:6])))
        Path('depth.json').write_text(json.dumps(result,allow_nan=False))
