"""macOS integration: real film preparation and export, generated sources, offline roles."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
from unittest.mock import patch

import numpy as np

from check_full_video import inspect


def audio_samples(ffmpeg, path):
    data = subprocess.check_output([ffmpeg, '-nostdin', '-v', 'error', '-i', path,
                                    '-vn', '-ar', '48000', '-ac', '1', '-f', 's16le', '-'])
    return np.frombuffer(data, dtype='<i2').astype(float) / 32768


def check(bundle):
    sys.path.insert(0, str(bundle / 'Contents/Resources'))
    import pipeline
    import director

    trim = bundle / 'Contents/MacOS/Trim'
    ffmpeg = director.root / 'video/bin/ffmpeg'
    # Reserve room for all three sources, including the silent middle one.
    options = dict(reefLook='reefVivid', calm=True, seconds=12, prompt='', zones=True, grade=True, adaptive=True,
                   stamp='keep', codec='h264')
    with tempfile.TemporaryDirectory(prefix='aqualens-edit-') as directory:
        folder = Path(directory)
        sources = []
        for index, rate in enumerate((24, 60, 30)):
            path = folder / f'{index}.mp4'
            args = [ffmpeg, '-nostdin', '-v', 'error', '-n', '-f', 'lavfi', '-i',
                    f'testsrc2=size=640x360:rate={rate}']
            if index == 0:
                args += ['-f', 'lavfi', '-i', 'sine=frequency=330:sample_rate=48000,volume=5']
            elif index == 2:
                args += ['-f', 'lavfi', '-i', 'anoisesrc=color=pink:amplitude=0.12:seed=42']
            subprocess.run(args + ['-t', '6', '-vf', f'hue=h={index*100}', '-c:v', 'libx264',
                                   '-pix_fmt', 'yuv420p', path], check=True)
            sources.append(dict(duration=6., audio=index != 1, path=str(path)))

        for inputs in (sources[1:2], sources):
            count = len(inputs)
            ids = list(range(2, count*3+1, 3))
            replies = iter([
                dict(events=[dict(id=k, subject='Вид рифа', focus='reef', event='habitat',
                                  score=90, confidence=92) for k in ids]),
                dict(lead=ids[0], cuts=ids),
                dict(looks=[dict(id=i+1, choice='C') for i in range(count)]),
                dict(edits=[]), dict(fixes=[]),
            ])

            def answer(skill, prompt, sheets, parse, **kwargs):
                assert str(folder) not in prompt and sheets
                return parse(next(replies))

            with patch('boards.ask', side_effect=answer):
                plan = pipeline.prepare(inputs, options, trim)
            plan = json.loads(json.dumps(plan, allow_nan=False))
            shots = plan['shots']
            assert [s['source'] for s in shots] == list(range(count))
            assert plan['sound'] == (count > 1)
            out = folder / f'reel-{count}.mp4'
            director.export_plan(inputs, dict(options, sound=plan['sound'], ending=plan['ending']),
                                 plan, out, trim)
            times, size, sound = inspect(ffmpeg, out)
            frames = sum(s['frames'] for s in shots)
            assert sound == plan['sound'] and size == '1920x1080'
            assert len(times) == frames <= options['seconds']*30
            assert max(abs(at-i/30) for i, at in enumerate(times)) < .002
            if sound:
                pcm = audio_samples(ffmpeg, out)
                assert abs(len(pcm)-frames*1600) <= 2048
                at = 0
                for shot in shots:
                    end = at + shot['frames']*1600
                    rms = np.sqrt(np.mean(pcm[at+12000:end-12000]**2))
                    assert (rms > .0003) == inputs[shot['source']]['audio'], (shot['source'], rms)
                    if shot['source'] == 0:
                        assert .02 < rms < .15, rms
                    at = end
                # A creative brief leaves the original level intact.
                manual = folder / 'manual.mp4'
                director.export_plan(inputs, dict(options, prompt='Сохрани звук', sound=True, ending='cut'),
                                     dict(plan, shots=shots[:1]), manual, trim)
                original = audio_samples(ffmpeg, manual)[12000:-12000]
                assert np.sqrt(np.mean(original**2)) > .20
            print(f'{count} sources · {frames} frames · audio {sound} · OK')


if __name__ == '__main__':
    check(Path(sys.argv[1]).resolve())
