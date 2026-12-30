"""End-to-end macOS regression with real Trim, ProRes, controls and MP4.

Only Resolve and the model votes are stand-ins. These checks never open or close Resolve.
The test transport applies the same tested equations as the Lua nodes.
"""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
from unittest.mock import patch

import numpy as np
from PIL import Image

APP = Path(sys.argv[1]).resolve()/'Contents'
sys.path.insert(0,str(APP/'Resources'))
from resolve_agent import critic, finish, media, recording, review, studio, water, layers
from reel import Shot, Moment
import whole

TRIM = APP/'MacOS/Trim'
FF = media.FF
GRADE = dict(amount=.8,warmth=.02,water=.1,contrast=.4,detail=.1,exposure=0.)


def generate(path, rate='30', vfr=False, *, camera_audio=False):
    chain = ('color=c=0x115b79:size=640x360:rate='+rate+
             ',drawbox=x=80:y=84:w=140:h=130:color=0x357244:t=fill,'
             'drawbox=x=455:y=284:w=120:h=57:color=0x913132:t=fill,'
             'drawbox=x=620:y=336:w=19:h=23:color=white:t=fill,'
             "drawbox=x=15:y=24:w=40:h=60:color=0xbb5221:t=fill:enable='between(t,0.34,0.55)'")
    select = "select='lt(t,0.5)+not(mod(n,2))'" if vfr else 'null'
    # Without an edit list QuickTime skips 2112 AAC priming samples on
    # these camera files. A straight remux can lose that implicit edit.
    audio_rate = 32000 if camera_audio else 48000
    camera = ['-bf','0','-use_editlist','0','-movie_timescale','92400',
              '-video_track_timescale','92400'] if camera_audio else []
    sp.run(FF+['-f','lavfi','-i',chain,'-f','lavfi','-i',f'sine=frequency=233:sample_rate={audio_rate}',
              '-t','1','-vf',select,'-fps_mode','vfr','-c:v','libx264','-crf','12',
              '-c:a','aac',*camera,path],check=True)


def frames(path):
    data = sp.check_output(FF+['-i',path,'-vf','scale=160:90:flags=area,format=rgb24',
                              '-fps_mode','passthrough','-an','-f','rawvideo','-'])
    return np.frombuffer(data,np.uint8).reshape(-1,90,160,3).astype(np.float32)


class Transport:
    def __init__(self):
        self.calls = []

    def render_plate(self,folder,job,i,key):
        row = job['clips'][i]
        source = Path(f'{layers.stem(folder,job,i)}-base.mov')
        if key not in row.get('passes',{}):
            return source
        plate = folder/f'{key}-{i}.mov'
        if plate.exists():
            return plate
        # Apply the same recipe as a colour lattice to keep fixtures small.
        vals = np.linspace(0,1,41,dtype=np.float32)
        b,g,r = np.meshgrid(vals,vals,vals,indexing='ij')
        rgb = np.stack([r,g,b],axis=-1).reshape(-1,3)
        values = water.apply(rgb,row['passes'][key],row['profile']['threshold'])
        lut = folder/'layer.cube'
        np.savetxt(lut,values,fmt='%.7f',header='LUT_3D_SIZE 41',comments='')
        sp.run(FF+['-i',source,'-vf','scale=in_color_matrix=bt709,format=gbrp16le,'
                  'lut3d=layer.cube:interp=tetrahedral,scale=out_color_matrix=bt709,format=yuv422p10le',
                  '-c:v','prores_ks','-profile:v','1','-colorspace','bt709','-c:a','copy',plate],
               cwd=folder,check=True)
        return plate

    def __call__(self,folder,commands,timeout):
        job = json.loads((folder/'job.json').read_text())
        responses=[]
        for command in commands:
            name=command['tool']
            key=command.get('args',{}).get('version')
            self.calls.append((name,key))
            if name=='archive':
                responses.append(dict(saved=True))
                continue
            if name=='render':
                choices=json.loads((folder/'choices.json').read_text())['choices']
                assert len(choices)==1 and key=='D'
                shutil.copyfile(self.render_plate(folder,job,0,choices[0]),folder/'D.mov')
                responses.append(dict(JobStatus='Complete'))
                continue
            if name in ('proofs','controls'):
                for i,row in enumerate(job['clips']):
                    if key in ('G','H') and key not in row['passes']:
                        continue
                    choice = json.loads((folder/'choices.json').read_text())['choices'][i] if key=='D' else key
                    motion = name=='controls'
                    if motion and row['checking']!=key:
                        continue
                    source = self.render_plate(folder,job,i,choice)
                    points = row['control' if motion else 'samples']
                    target = ('motion-' if motion else '') + f'{key}-{i}-%d.png'
                    select = "select='"+'+'.join(f'eq(n,{n})' for n in points)+"'"
                    sp.run(FF+['-i',source,'-an','-vf',select+',scale=in_color_matrix=bt709,format=rgb24',
                              '-fps_mode','passthrough','-start_number','0',folder/'proof'/target],check=True)
            else:
                assert name=='assemble',name
            responses.append({})
        return responses


def model(folder,job,i,order,detail):
    for key in order:
        assert len(critic.video(folder,job,i,key))==len(job['clips'][i]['control'])
    if len(order)==1:
        return dict(winner=1,issue='waterGreen',note='Проверка воды.')
    return dict(winner=order.index('G')+1,issue='ok',note='Принять.')


def ballot(skill,prompt,images,parse,**kwargs):
    rows=json.loads(prompt)
    return parse(dict(shots=[dict(id=r['id'],order=['A']+[v for v in r['letters'] if v!='A'],
                                  note='Проверяем основу.') for r in rows]))


def run(source,out,edited,*,lock=False,last=True,codec='h264',preview=False):
    out.mkdir()
    destination = out/'AquaLens.mp4'
    options = dict(sam=False,compare=not lock,closeResolve=last,preview=preview)
    bridge=Transport()
    common = dict(grade=True,stamp='keep',ending='cut',calm=False,codec=codec,sound=True,adaptive=True)
    with patch.object(finish,'workspace',return_value=nullcontext()) as workspace, \
         patch.object(finish,'connect',return_value=dict(name='mock',version='test',mode='warm')) as connect, \
         patch.object(finish,'call',side_effect=bridge),patch.object(studio,'close_resolve',return_value=True) as close,\
         patch.object(critic,'local_server',return_value=nullcontext()), \
         patch.object(review,'local_server',return_value=nullcontext()), \
         patch.object(review,'ask',side_effect=ballot),patch.object(critic,'vote',side_effect=model), \
         patch.object(whole.scenes,'transitions',return_value=[]):
        if edited:
            shot=Shot(Moment(0,.5,100,'main',False,GRADE),0,1.,30)
            inputs=[dict(path=str(source),duration=1.,audio=True)]
            finish.automatic(inputs,common,[shot],destination,TRIM,studio=options)
        else:
            settings=dict(measured=GRADE,analysis=False,review=True,studio=options,launchResolve=False)
            whole.correct(source,1.,destination,TRIM,codec,'automatic',settings)
        if preview:
            workspace.assert_not_called()
            connect.assert_not_called()
            close.assert_not_called()
            assert not bridge.calls
            assert {p.name for p in out.iterdir()}=={'Preview','AquaLens-Preview.html'}
            assert 'Preview/001.mp4' in (out/'AquaLens-Preview.html').read_text()
            assert len(frames(out/'Preview/001.mp4'))==10
            print('OK',out.name,flush=True)
            return
        assert close.call_count==int(last)
    result = json.loads((out/'result.json').read_text())
    assert result['choices']==['A' if lock else 'G'],result
    assert result['report'],result
    samples = result['verification']['samples']
    assert samples==3 if lock else samples>=10,result
    assert result['proofEngine']==result['engine']=='Resolve'
    assert result['packagingEngine']=='AquaLens'
    assert (out/'AquaLens-Color.html').exists()
    if not lock:
        assert (out/'Resolve/control/G-001.mp4').exists()
    assert ('render','D') in bridge.calls
    assert not (out/'Resolve/D.mov').exists()
    assert not (out/'paused.json').exists()
    if not edited:
        before,after = frames(source),frames(destination)
        assert before.shape==after.shape
        if 'portrait' not in source.stem:
            assert after[:,85:89,156:159].mean()>190
            assert np.flatnonzero(before[:,9,7,0]>100).tolist()==np.flatnonzero(after[:,9,7,0]>100).tolist()
        def sound(path):
            return sp.check_output(FF+['-i',path,'-vn','-map','0:a','-c:a','copy','-f','hash','-'])
        assert sound(source)==sound(destination)
    print('OK',out.name,flush=True)
    return destination


if __name__=='__main__':
    os.environ['AQUALENS_AGENT']='qwen'
    with tempfile.TemporaryDirectory(prefix='aqualens-studio-test-') as tmp:
        d = Path(tmp)
        source=d/'video.mp4'
        generate(source)
        edit=run(source,d/'edit',True)
        full=run(source,d/'full',False,last=False)
        error=np.mean(np.abs(frames(edit)-frames(full)))
        assert error<5.,error
        print('Same scene · mean RGB error',round(float(error),2))
        run(source,d/'pinned-edit',True,lock=True)
        run(source,d/'pinned-full',False,lock=True)
        run(source,d/'preview-edit',True,preview=True)
        run(source,d/'preview-full',False,preview=True)
        for edited,encoder in [(True,media),(False,recording)]:
            paused = d/('paused-edit' if edited else 'paused-whole')
            with patch.object(encoder,'encode',side_effect=ValueError('Test mux failure')) as mux:
                try:
                    run(source,paused,edited,lock=True)
                except ValueError as error:
                    assert str(error)=='Test mux failure'
                else:
                    raise AssertionError('Unverified movie published')
                assert mux.call_count==2
            status = json.loads((paused/'paused.json').read_text())
            assert status['bestPreview']=='render' and status['stage']=='verify',status
            assert len(frames(paused/'AquaLens-Best-Preview.mp4'))==30
            assert not (paused/'AquaLens.mp4').exists() and not (paused/'result.json').exists()
            print('OK',paused.name,flush=True)
            early = d/('early-edit' if edited else 'early-whole')
            with patch.object(Transport,'__call__',side_effect=RuntimeError('First proof interrupted')):
                try:
                    run(source,early,edited,lock=True)
                except RuntimeError as error:
                    assert str(error)=='First proof interrupted'
                else:
                    raise AssertionError('Missing Resolve approval')
            status = json.loads((early/'paused.json').read_text())
            assert status['bestPreview']=='local' and status['stage']=='proof',status
            assert 'локальная проба' in status['message']
            assert len(frames(early/'AquaLens-Best-Preview.mp4'))==10
            assert not (early/'AquaLens.mp4').exists() and not (early/'result.json').exists()
            print('OK',early.name,flush=True)
        for name,rate in [('60fps','60'),('23.976fps','24000/1001'),('vfr','30')]:
            clip=d/(name+'.mp4')
            generate(clip,rate,vfr=name=='vfr')
            run(clip,d/name,False,lock=True,codec='hevc')
        camera = d/'camera.mp4'
        generate(camera,camera_audio=True)
        checked = run(camera,d/'camera-aac',False,lock=True,codec='hevc')
        meta = json.loads((checked.parent/'result.json').read_text())
        def track_times(path):
            return json.loads(sp.check_output([TRIM,'--track-times',path]))
        original,remuxed = track_times(camera),track_times(checked)
        assert len(original)==len(remuxed)==2
        assert np.max(np.abs(np.array(original)-remuxed))<.002
        assert meta['audioMode'] in ('copy','copy-aligned')
        print('Camera 32 kHz AAC',meta['audioMode'],original,remuxed,flush=True)
        portrait=d/'portrait.mp4'
        sp.run(FF+['-display_rotation','90','-i',source,'-c','copy',portrait],check=True)
        run(portrait,d/'portrait',False,lock=True)
        print('Studio pipeline OK · simulated Resolve and model only')
