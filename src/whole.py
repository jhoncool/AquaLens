"""Сохранить всю запись. Без планировщика, нормализации кадровой частоты или склеек."""
import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

from analyze import analyze, root, stop_processing
from reel import report


def correct(source, duration, out, trim, codec, look="automatic"):
    source, out = Path(source), Path(out)
    if out.exists() or source.resolve() == out.resolve():
        raise ValueError("Файл назначения уже существует")
    report("Только цвет · Анализ освещения и воды")
    grade = analyze(str(source), duration)
    if look in ("gentle", "vivid"):
        from colorist import alternatives
        grade = alternatives(grade)[1 if look == "gentle" else 3]
    grade.pop("stamp", None)
    grade.pop("zones", None)
    report("Только цвет · Подготовка экспорта")
    # Экспортируем картинку в исходном размере. Если дорожка совместима с MP4,
    # переносим её без перекодирования. Для PCM из MOV предусмотрен AAC.
    with tempfile.TemporaryDirectory(prefix=".aqualens-color-", dir=out.parent) as folder:
        video = Path(folder)/"image.mp4"
        subprocess.run([trim, "--full", source, video, codec], check=True,
                       input=json.dumps(grade, allow_nan=False).encode())
        report("Только цвет · Сохранение звука")
        cmd = [root/"video/bin/ffmpeg", "-nostdin", "-n", "-v", "error",
               "-i", video, "-i", source, "-map", "0:v:0", "-map", "1:a?", "-c:v", "copy"]
        for audio in ("copy", "aac"):
            target = Path(folder)/(audio+".mp4")
            result = subprocess.run(cmd + ["-c:a", audio, "-movflags", "+faststart", target])
            if result.returncode == 0:
                target.rename(out)
                return
        raise ValueError("Не удалось сохранить дорожки исходной записи")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop_processing)
    correct(sys.argv[1], float(sys.argv[2]), *sys.argv[3:])
