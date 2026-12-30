"""macOS integration test. Use only generated signals and the real bundled renderer."""
from pathlib import Path
import json
import re
import subprocess
import sys
import tempfile
from unittest.mock import patch


def inspect(ffmpeg, path):
    command = [ffmpeg, "-nostdin", "-v", "info", "-i", path, "-vf", "showinfo=checksum=0",
               "-an", "-fps_mode", "passthrough", "-f", "null", "-"]
    text = subprocess.run(command, capture_output=True, check=True, text=True).stderr
    times = [float(t) for t in re.findall(r"n:\s*\d+.*?pts_time:\s*([-+0-9.eE]+)", text)]
    size = re.search(r"\bs:(\d+x\d+)", text).group(1)
    return times, size, "Audio: " in text


def check(bundle):
    sys.path.insert(0, str(bundle/"Contents/Resources"))
    import whole

    ffmpeg = whole.root/"video/bin/ffmpeg"
    trim = bundle/"Contents/MacOS/Trim"
    grade = dict(amount=.89, warmth=.22, contrast=.7, water=.12, detail=.3, exposure=0)
    with tempfile.TemporaryDirectory(prefix="aqualens-test-") as directory:
        folder = Path(directory)
        def generate(*args):
            subprocess.run([ffmpeg, "-nostdin", "-n", "-v", "error", *args], cwd=folder, check=True)
        generate("-f", "lavfi", "-i", "testsrc2=size=480x270:rate=24000/1001",
                 "-t", "3", "-an", "-c:v", "libx264", "silent.mp4")
        generate("-display_rotation", "90", "-i", "silent.mp4", "-c", "copy", "portrait.mp4")
        generate("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=60", "-f", "lavfi", "-i",
                 "anullsrc=r=48000:cl=stereo", "-t", "2", "-c:a", "pcm_s16le", "-c:v", "libx264", "pcm.mov")
        generate("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30", "-t", "3",
                 "-vf", "select='lt(t,1)+not(mod(n,3))'", "-fps_mode", "vfr", "-an",
                 "-c:v", "libx264", "variable.mp4")
        for name, look in (("silent.mp4", "automatic"), ("portrait.mp4", "gentle"),
                           ("pcm.mov", "vivid"), ("variable.mp4", "automatic")):
            source = folder/name
            result = folder/(source.stem+"-result.mp4")
            before, size, sound = inspect(ffmpeg, source)
            with patch("whole.analyze", return_value=dict(grade)):
                whole.correct(source, 2. if name == "pcm.mov" else 3., result, trim, "h264", look)
            after, new_size, new_sound = inspect(ffmpeg, result)
            assert (len(before), size, sound) == (len(after), new_size, new_sound), name
            assert before and max(abs(a-b) for a, b in zip(before, after)) < .002, name
            print(f"{name} · {look} · {len(before)} frames · {size} · OK")

        import numpy as np
        from PIL import Image
        # A rounded start from the cut detector can lie just before the frame
        # that the MP4 clock identifies. Use alternating black/white frames so
        # a one-frame discrepancy is observable even with lossy compression.
        generate("-f", "lavfi", "-i", "color=black:s=320x180:r=30,"
                 "drawbox=color=white:t=fill:enable='mod(n,2)'",
                 "-t", "1", "-an", "-c:v", "libx264", "clock.mp4")
        stills = folder/"stills"
        stills.mkdir()
        samples = [3, 4, 7, 14, 27, 29]
        payload = dict(grade, reviewTimes=[n/30 - 0.00000028 for n in samples])
        subprocess.run([trim, "--full-proofs", folder/"clock.mp4", stills], check=True,
                       input=json.dumps(payload).encode())
        stamps = json.loads((stills/"times.json").read_text())
        assert [round(pts*30) for pts in stamps] == samples
        for i, n in enumerate(samples):
            with Image.open(stills/f"raw-{i}.png") as im:
                assert abs(np.asarray(im.convert('L')).mean() - 255*(n%2)) < 8, n
        print("Proof frames match the source clock on rounded cut boundaries · OK")

        # Two independently mapped areas on one static recording. Change only
        # the spatial hints and verify real pixels before and after the overlap.
        generate("-f", "lavfi", "-i", "color=c=0xc99467:s=480x270:r=30,drawgrid=w=41:h=29:c=0x4a2617:t=2",
                 "-t", "3", "-an", "-c:v", "libx264", "mapped.mp4")
        source, result = folder/"mapped.mp4", folder/"mapped-result.mp4"
        halves = [[2, 2, 48, 98], [52, 2, 98, 98]]
        picks = [dict(index=i, focus="reef", reef=rect) for i, rect in enumerate(halves, 1)]
        answer = dict(grade, _anchors=[.7, 2.3], _cuts=[], picks=picks)
        def decide(role, prompt, sheets, parse, timeout):
            return parse(dict(looks=[
                dict(id=i, choice='C', actors=[], habitat="reef", habitatBox=rect, layers=[])
                for i, rect in enumerate(halves, 1)]))
        with patch("whole.analyze", return_value=answer), patch("boards.ask", side_effect=decide):
            whole.correct(source, 3., result, trim, "h264", "automatic")
        assert inspect(ffmpeg, source) == inspect(ffmpeg, result)
        data = subprocess.check_output([ffmpeg, "-nostdin", "-v", "error", "-i", result,
                                        "-an", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
        movie = np.frombuffer(data, dtype="uint8").reshape(90, 270, 480, 3)
        def chroma(start):
            crop = movie[:, 44:225, start:start+110].astype(float)
            return (crop[..., 0]-crop[..., 2]).mean(axis=(1, 2))
        difference = chroma(56)-chroma(302)
        assert difference[21] > 1 and difference[69] < -1, difference[[21, 69]]
        assert max(abs(np.diff(difference[35:56]))) < 4, difference[35:56]
        print("mapped.mp4 · two timed masks · 90 frames · OK")

        # The blue half sets the ambient cast. Check both the direction of
        # the shift on a faint grid and the actual hue on distinct branches.
        generate("-f", "lavfi", "-i",
                 "color=c=0x00757c:s=480x270:r=30,drawgrid=w=8:h=8:c=0x049da4:t=3,"
                 "drawbox=x=240:y=0:w=240:h=270:c=0x0079b0:t=fill",
                 "-t", "1", "-an", "-c:v", "libx264", "reef.mp4")
        def reef(source, look, width=480, *, isolate=False):
            result = folder/(source.stem+"-"+look+("-mask" if isolate else "")+".mp4")
            from proofs import export_grade
            def layer(*args):
                grade = export_grade(*args)
                if isolate:
                    # Isolate the spatial coral pass from the common global finish.
                    grade['vividFilm'] = False
                return grade
            with patch("whole.analyze", side_effect=AssertionError("unexpected model request")), \
                    patch("whole.export_grade", side_effect=layer):
                whole.correct(source, 1., result, trim, "h264", look)
            assert inspect(ffmpeg, source) == inspect(ffmpeg, result)
            data = subprocess.check_output([ffmpeg, "-nostdin", "-v", "error", "-i", result,
                                            "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
            return np.frombuffer(data, np.uint8).reshape(30, -1, width, 3)
        source = folder/"reef.mp4"
        masked = reef(source, "reefVivid", isolate=True).astype(np.float32)
        delta = masked - reef(source, "reefSoft")
        dr, dg, db = delta[:, :, 30:210].mean(axis=(0, 1, 2))
        assert dr > 5 and dg > 0 and db < 0, (dr, dg, db)
        assert np.abs(delta[:, :, 270:450]).mean() < 2, "Open water was tinted"
        vivid = reef(source, "reefVivid").astype(np.float32)
        assert np.abs(vivid - masked).mean() > 2, "Missing shared vivid finish"
        water = vivid[:, :, 270:450].mean(axis=(0,1,2))
        assert water[2] > water[1] > water[0], "Water lost its blue hue"

        # The real montage path exports a ProRes clip. Compare it against
        # "Only colour" at the same source times with that same shot plan.
        import director, reel, whole_scenes
        measured = whole.reef_grade(source, 1.)
        row = dict(source=0, center=.5, start=0., span=1., frames=30, photo=False,
                   focus='reef', box=[], actors=[], reef=[0.,0.,.5,1.], habitat='reef', grade=measured)
        settings = dict(analysis=False, scenes=[row], measured=measured)
        options = dict(whole_scenes.options('reefVivid',settings),stamp='keep')
        inputs = [dict(path=str(source),duration=1.)]
        shot, = director.planned_shots(inputs,options,dict(shots=[row]))
        edited, entire = folder/'cut.mov',folder/'entire.mp4'
        reel.cut_source(trim,inputs[0],shot,options,edited)
        whole.correct(source,1.,entire,trim,'h264','reefVivid',settings)
        def pixels(path):
            raw = subprocess.check_output([ffmpeg,'-nostdin','-v','error','-i',path,'-an',
                '-vf','scale=96:54:flags=area,format=rgb24','-f','rawvideo','-'])
            return np.frombuffer(raw,np.uint8).reshape(30,54,96,3).astype(np.float32)
        errors = np.abs(pixels(edited)-pixels(entire)).mean((1,2,3))
        assert errors.max() < 3., errors
        print(f"Same scene · montage vs whole MP4 · mean RGB difference {errors.mean():.2f}/255 · OK")

        generate("-f", "lavfi", "-i",
                 "color=c=0x00676b:s=960x540:r=30,drawgrid=w=14:h=14:c=0x029399:t=7,"
                 "drawbox=x=480:y=0:w=480:h=540:c=0x0079b0:t=fill",
                 "-t", "1", "-an", "-c:v", "libx264", "branches.mp4")
        branches = reef(folder/"branches.mp4", "reefVivid", 960)
        red, green, blue = branches[:, :, 30:450].mean(axis=(0, 1, 2))
        assert min(red, green) > blue + 10 and abs(red - green) < 42, (red, green, blue)
        print("reef.mp4 · texture and water · both local looks · OK")

        # Exercise all three additional recipes through the native full-length
        # renderer. The judge is stubbed, the ProRes strips and MP4 are real.
        from resolve_agent import full
        generate("-f","lavfi","-i",
                 "color=c=0x008592:s=320x180:r=30,drawgrid=w=28:h=26:c=0x039a64:t=5",
                 "-f","lavfi","-i","sine=frequency=750:sample_rate=48000",
                 "-t","1.5","-vf","select='lt(t,0.5)+not(mod(n,2))'","-fps_mode","vfr",
                 "-c:a","aac","-c:v","libx264","proofs.mp4")
        source = folder/"proofs.mp4"
        def sound(path):
            return subprocess.check_output([ffmpeg,"-nostdin","-v","error","-i",path,
                "-vn","-c:a","copy","-f","hash","-"])
        for key in "BCE":
            side = folder/key
            side.mkdir()
            result = side/"checked.mp4"
            settings = dict(analysis=False,review=True,launchResolve=False,
                            manualMovie=key+".mp4")
            verdict = dict(choices=[key],shots=[dict(id=1,order=[key])])
            with patch.object(full.finish,"workspace",side_effect=RuntimeError("No ready background console")), \
                    patch.object(full.review,"choose",return_value=verdict), \
                    patch("whole.analyze",side_effect=AssertionError("unexpected model request")):
                whole.correct(source,1.5,result,trim,"h264","reefVivid",settings)
            info = json.loads((side/"result.json").read_text())
            assert info.get("choices") == [key] and not info.get("reverted"), info
            assert info["verification"]["samples"] == 3 and info["report"], info
            assert info["engine"] == info["proofEngine"] == "AquaLens", info
            assert not list((side/"Resolve/proof").glob("*.png"))
            assert inspect(ffmpeg,source) == inspect(ffmpeg,result)
            assert sound(source) == sound(result)
        print("B/C/E · local comparison, original VFR, bit-exact AAC and verified colour · OK")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(strict=True))
