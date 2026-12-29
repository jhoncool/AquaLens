"""macOS integration of the two layers, shared trajectory, colour and fallback export.

Uses generated video, no personal recordings, Resolve, screen access or model.
"""
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
from unittest.mock import patch
from urllib.parse import quote

import numpy as np


def check(bundle):
    info = plistlib.loads((bundle/'Contents/Info.plist').read_bytes())
    names = {'local.aqualens.editor': 'AquaLens', 'local.aqualens.autopilot': 'AquaLens Auto'}
    assert info['CFBundleName'] == names[info['CFBundleIdentifier']]
    assert info['AquaLensAutopilot'] is True
    assert any('public.movie' in doc['LSItemContentTypes'] and doc['LSHandlerRank'] == 'Alternate'
               for doc in info['CFBundleDocumentTypes'])
    sys.path.insert(0,str(bundle/'Contents/Resources'))
    from reel import Moment, Shot
    from resolve_agent import media, motion, offline, review, finish
    ff = media.FF
    trim = bundle/'Contents/MacOS/Trim'

    def jitter(path):
        data = subprocess.check_output(ff+['-i',path,'-an','-vf','scale=640:360:flags=area',
                                          '-pix_fmt','gray','-f','rawvideo','-'])
        frames = np.frombuffer(data,np.uint8).reshape(-1,360,640)
        measured = [motion.step(a,b) for a,b in zip(frames,frames[1:])]
        assert all(v is not None for v in measured)
        return np.std(np.array(measured)[:,0])

    def review_test(work,versions,label):
        # Deliberately choose the selective recipe, never start the model.
        job = json.loads((work/'job.json').read_text())
        assert versions == 'ABCE' and len(job['clips']) == 1
        clip = job['clips'][0]
        assert 1 < clip['zoom'] <= 1.042
        base,raw = offline.sources(work,job,0)
        assert jitter(base) < .45 and jitter(raw) < .45
        # A zero grade makes V1 and V2 identical. Motion is still enabled.
        a,b = (offline.read_frames(path,clip['samples']) for path in (base,raw))
        error = np.abs(a.astype(float)-b)/65535.
        assert error.mean() < .002 and np.percentile(error,99) < .015
        for key in versions:
            for f in range(len(clip['samples'])):
                assert review.proof(work,key,0,f).size == (1920,1080)
        # Check just the generated movie and the same sample in the PNG below.
        chosen.append((clip['samples'][1],review.small(review.proof(work,'C',0,1))))
        return dict(choices=['C'], shots=[dict(id=1, detail=[1,120,60,600,330],
                     note='Стая & <script>тест</script>', veto={'B':'cast'})])

    if motion.cv is None:
        print('Optional OpenCV is missing. Motion integration skipped.')
        return
    chosen = []
    with tempfile.TemporaryDirectory(prefix='aqualens-pilot-') as tmp:
        folder = Path(tmp)
        source = folder/'Сдвиг в воде.mp4'
        rng = np.random.default_rng(379)
        img = rng.integers(0,116,(90,160),dtype=np.uint8).repeat(4,0).repeat(4,1)
        blue = np.stack([np.full_like(img,2),img+69,img+102],axis=-1)
        for k in range(6):
            blue[70+k*27:80+k*27,100+k*51:128+k*51] = [22,174,104]
        sequence = b''.join(np.roll(blue,1 if i%2 else -1,axis=1).tobytes()
                            for i in range(90))
        subprocess.run(ff+['-f','rawvideo','-s','640x360','-r','30','-pix_fmt','rgb24','-i','-',
            '-an','-c:v','libx264','-crf','14','-pix_fmt','yuv420p',source],input=sequence,check=True)
        assert jitter(source)>1.7
        grade = dict(amount=0.,warmth=0.,contrast=0.,detail=0.,exposure=0.,water=0.)
        # Non-zero in-point also tests the clock used by the CI composition.
        shot = Shot(Moment(0,1.3,100,'main',False,grade),.5,2.,60)
        inputs = [dict(path=str(source),duration=3.,audio=False)]
        options = dict(sound=False,calm=True,ending='cut',codec='h264',stamp='crop')
        movie = folder/'AquaLens.mp4'
        with patch.dict(os.environ,{'AQUALENS_AGENT':'qwen'}), \
                patch.object(finish,'RUNTIME',folder/'missing'), \
                patch.object(offline,'choose',side_effect=review_test):
            finish.automatic(inputs,options,[shot],movie,trim)
        result = json.loads((folder/'result.json').read_text())
        assert result['engine']=='AquaLens' and result['mixer']=='local' and result['frames']==60
        assert result['verification']['samples'] == 3
        assert result['verification']['maxFrameMeanRGB8'] < 9
        assert result['report'] is True
        html = (folder/'AquaLens-Color.html').read_text()
        assert 'на этом Mac' in html and 'Слой × 1' in html
        assert 'Стая &amp; &lt;script&gt;тест&lt;/script&gt;' in html and '<script>' not in html
        assert 'Слишком много синего' in html and 'Сдвиг в воде.mp4' in html
        assert 'id="s0-C" checked' in html and 'AquaLens.mp4#t=0.000' in html
        assert html.count('type="radio"') == 5 and html.count('data:image/jpeg;base64,') == 10
        media.verify(movie,60,False)
        frame,expected = chosen[0]
        sample, = offline.read_frames(movie,[frame])
        from PIL import Image
        actual = review.small(Image.fromarray((sample/257.).round().astype(np.uint8)))
        assert np.abs(actual-expected).mean()<.035
        print(info['CFBundleName'], '· aligned ProRes, stabilisation, ABCE proofs, selective MP4 · OK')

        # Manual export keeps the chosen name, even alongside unrelated files.
        # Force a different winner on each shot and check actual decoded pixels.
        manual = folder/'Риф · AquaLens'
        manual.mkdir()
        name = 'Риф #1 & 2.mp4'
        output = manual/'.aqualens-test.mp4'
        shots = [Shot(Moment(0,start+.5,100,'main',False,grade),start,1.,30)
                 for start in (.3,1.6)]
        baseline = (folder/'result.json').read_bytes()
        def mixed(work,versions,label):
            assert label == 'AquaLens' and versions == 'ABCE'
            return dict(choices=['A','C'],shots=[dict(id=1),dict(id=2)])
        with patch.dict(os.environ,{'AQUALENS_AGENT':'qwen'}), \
                patch.object(finish,'RUNTIME',folder/'missing'), \
                patch.object(offline,'choose',side_effect=mixed):
            finish.automatic(inputs,options,shots,output,trim,launch=True,manual_movie=name)
        output.rename(folder/name)
        media.verify(folder/name,60,False)
        result = json.loads((manual/'result.json').read_text())
        assert result['engine'] == 'AquaLens' and result['choices'] == ['A','C']
        assert result['verification']['samples'] == 6 and result['launchAllowed']
        assert (folder/'result.json').read_bytes() == baseline and not list(manual.rglob('*.mp4'))
        html = (manual/'AquaLens-Color.html').read_text()
        url = '../'+quote(name,safe='')
        for suffix in ('','#t=0.000','#t=1.000'):
            assert f'href="{url}{suffix}"' in html
        assert 'id="s0-A" checked' in html and 'id="s1-C" checked' in html
        print('Manual · one MP4, two recipes, six verified frames, named report links · OK')


if __name__ == '__main__':
    check(Path(sys.argv[1]).resolve(strict=True))
