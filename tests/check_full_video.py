"""macOS integration test. Use only generated signals and the real bundled renderer."""
from pathlib import Path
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


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(strict=True))
