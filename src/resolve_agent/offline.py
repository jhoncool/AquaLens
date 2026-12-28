"""Local versions of our own grading recipes for Macs with no accessible Resolve UI.

Evaluate the equations on full-resolution proof frames. Use tetrahedral 3D LUTs for
the full movie; the selective version has a second LUT for the soft matte. This
operator is labelled AquaLens, never reported as a render from Resolve.
"""
from pathlib import Path
import subprocess
import tempfile

import numpy as np
from PIL import Image

from reel import report, join_cuts, video_encoder
from .media import FF, verify
from .review import LUMA, choose, verify_export


def fusion(rgb, coefficients):
    """Full mixer, corrected selective colour and straight alpha. See mixer.lua."""
    anchor, black, scale = coefficients
    r, g, b = np.moveaxis(rgb,-1,0)
    x = b-g-anchor
    y = (g-black)*scale
    t = np.clip((-x-.025)*10.5,0,1)
    alpha = (.80*t*t*(3.-2.*t)*np.clip((g-.09)*7.,0,1)
             * np.clip((.94-g)*7.,0,1)*np.clip((.28-r)*9.,0,1))
    # A shot's blue-water anchor can also select a shadow on a pale
    # branch. Require absolute warmth and suppress light blue reflections.
    # Strong G-B separation can still support a bright orange marking.
    alpha *= (np.clip((g-b+.008)*9.,0,1)
              * np.clip((.49-b)*6.+np.maximum(0.,g-b-.07)*6.,0,1))
    rgb = np.stack([.98*y-2.35*np.maximum(x,0)+.88*np.maximum(-x,0)+.27*r,
                    y-.24*np.maximum(x,0), .94*y+1.49*x+.031], axis=-1)
    full = np.clip(rgb,0.,1.)
    # The full reconstruction can turn a warm flank mustard. Only inside
    # the key, retain separation between R and G with a shoulder near white.
    layer = full.copy()
    warm = np.maximum(-x,0.)
    layer[...,0] += np.minimum(.063,.28*warm)*np.clip((1.-full[...,0])*5.,0,1)
    layer[...,1] = np.maximum(0.,full[...,1]-np.minimum(.025,.12*warm))
    return full,layer,alpha[...,None]


def cdl(rgb, settings):
    slope = np.asarray(settings[:3],dtype=np.float32)
    result = np.clip(rgb*slope + settings[3],0,1)
    grey = (result @ LUMA)[...,None]
    return np.clip(grey+(result-grey)*settings[4],0,1)


def sources(folder,job,i):
    stem = folder/'media'/f"{job['run']}-{i+1:03}"
    return [stem.with_name(stem.name+'-'+k+'.mov') for k in ('base','raw')]


def read_frames(path, frames):
    vf = ("select='"+'+'.join(f'eq(n,{n})' for n in frames)+"',"
          "scale=in_color_matrix=bt709:in_range=tv:out_range=full")
    pixels = subprocess.check_output(FF+['-i',path,'-vf',vf,'-fps_mode','vfr','-an',
        '-pix_fmt','rgb48le','-f','rawvideo','-'],timeout=90)
    return np.frombuffer(pixels,dtype='<u2').reshape(len(frames),1080,1920,3)


def proofs(folder, job, versions):
    for i,row in enumerate(job['clips']):
        report(f"AquaLens · локальные пробы {i+1} из {len(job['clips'])}")
        base,raw = sources(folder,job,i)
        lower = read_frames(base,row['samples'])
        upper = read_frames(raw,row['samples']) if row['mix'] else None
        for j,frame in enumerate(lower):
            def save(key, data):
                if key in versions:
                    path = folder/'proof'/f'{key}-{i}-{j}.png'
                    image = Image.fromarray(np.rint(data*255).astype(np.uint8))
                    image.save(path,compress_level=1)
            a = frame.astype(np.float32)/65535.
            save('A',a)
            if upper is not None:
                b,layer,alpha = fusion(upper[j].astype(np.float32)/65535.,row['mix'])
                save('B',b)
                save('C',a+(layer-a)*alpha)
            else:
                save('B',a)
                save('C',a)
            save('E',cdl(a,row['cdl']))


def cube(folder, op, row, n=41):
    # Blue outermost, red innermost in the .cube file format.
    v = np.linspace(0,1,n,dtype=np.float32)
    b,g,r = np.meshgrid(v,v,v,indexing='ij')
    rgb = np.stack([r,g,b],axis=-1).reshape(-1,3)
    def write(name,values):
        np.savetxt(folder/name,values,fmt='%.6f',header=f'LUT_3D_SIZE {n}',comments='')
    if op == 'E':
        write('colour.cube',cdl(rgb,row['cdl']))
    else:
        full,layer,alpha = fusion(rgb,row['mix'])
        write('colour.cube',layer if op == 'C' else full)
        if op == 'C':
            write('matte.cube',np.repeat(alpha,3,axis=-1))


def filters(folder, row, version, fade=0):
    if version not in ('A','B','C','E'):
        raise ValueError("Неизвестный вариант")
    if version in ('B','C') and not row['mix']:
        version = 'A'
    start = "scale=in_color_matrix=bt709:in_range=tv:out_range=full,format=gbrp16le"
    finish = "scale=out_color_matrix=bt709:in_range=full:out_range=tv,format=yuv420p"
    lut = "lut3d=file=colour.cube:interp=tetrahedral"
    if version != 'A':
        cube(folder,version,row)
    if version == 'A':
        op = '[0:v]format=yuv420p'
    elif version == 'C':
        op = (f'[0:v]{start}[base];[1:v]{start},split[v][key];[v]{lut}[top];'
              '[key]lut3d=file=matte.cube:interp=tetrahedral[alpha];'
              f'[base][top][alpha]maskedmerge,{finish}')
    else:
        stream = 1 if version == 'B' else 0
        op = f'[{stream}:v]{start},{lut},{finish}'
    if fade:
        op += f",fade=t=out:s={row['frames']-fade-1}:n={fade}"
    return op+'[out]'


def export(folder, job, choices, out, codec):
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        files = Path(tmp)
        parts = []
        audio = ['-map','0:a:0','-c:a','copy'] if job['sound'] else ['-an']
        for i,(row,key) in enumerate(zip(job['clips'],choices,strict=True)):
            report(f"AquaLens · сборка слоёв {i+1} из {len(choices)}")
            base, raw = sources(folder,job,i)
            fade = job['fade'] if i+1 == len(choices) else 0
            vf = filters(files,row,key,fade)
            part = f'part{i}.mov'
            args = FF+['-xerror','-i',base]
            if key in ('B','C') and row['mix']:
                args += ['-i',raw]
            subprocess.run(args+['-filter_complex_threads','6','-filter_complex',vf,
                '-map','[out]',*audio,*video_encoder(codec),'-color_primaries','bt709',
                '-color_trc','bt709','-colorspace','bt709',part],cwd=files,check=True,timeout=300)
            parts.append('file '+part)
        join_cuts(FF,files,parts,out,job['sound'],codec)
        verify(out,sum(row['frames'] for row in job['clips']),job['sound'])


def finish(folder, job, out, codec):
    versions = 'ABCE' if any(c['mix'] for c in job['clips']) else 'AE'
    proofs(folder,job,versions)
    verdict = choose(folder,versions,label='AquaLens')
    export(folder,job,verdict['choices'],out,codec)
    report('AquaLens · сверка фильма с выбранными кадрами')
    verdict['verification'] = verify_export(folder,job,verdict['choices'],out)
    return verdict
