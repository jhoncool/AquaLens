"""Установка весов и запуск Pi с локальным сервером oMLX."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parent
MODEL = "Qwen4-35B-A3B-oQ4e-mtp"
REVISION = "b2ba2a33a33b9885ec2795ad418bcf54735499d1"
URL = "http://127.0.0.1:18081/v1"


def configure():
    config = ROOT / "agent/models.json"
    config.parent.mkdir(exist_ok=True)
    provider = {
        "baseUrl": URL,
        "api": "openai-completions",
        "apiKey": "local-only",
        "models": [{
            "id": MODEL, "name": "Qwen 4", "contextWindow": 65536,
            "maxTokens": 16384, "reasoning": True, "input": ["text", "image"]
        }],
    }
    config.write_text(json.dumps({"providers": {"omlx": provider}}, indent=2) + "\n")


def install():
    from huggingface_hub import snapshot_download
    configure()
    snapshot_download(
        repo_id="mlx-community/" + MODEL,
        revision=REVISION,
        local_dir=ROOT / "models" / MODEL,
        max_workers=3,
    )


def ready():
    # Не используем системный прокси для обращения к локальной модели.
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with client.open(URL + "/models", timeout=3) as response:
            models = json.load(response)["data"]
    except OSError:
        return False
    if not any(item["id"] == MODEL for item in models):
        raise SystemExit("На порту 18081 нет нужной модели Qwen.")
    return True


def stop(process):
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=25)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def interrupted(*_):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise SystemExit(143)


def run(args):
    if len(list((ROOT / "models" / MODEL).glob("*.safetensors"))) != 7:
        raise SystemExit("Веса Qwen загружены не полностью. Повтори установку.")
    env = dict(os.environ, PI_CODING_AGENT_DIR=str(ROOT / "agent"), PI_OFFLINE="1",
               HF_HUB_OFFLINE="1", HF_HOME=str(ROOT / "hf"))
    server = child = None
    signal.signal(signal.SIGTERM, interrupted)
    try:
        if not ready():
            with (ROOT / "server.log").open("a") as log:
                server = subprocess.Popen([
                    "llm/bin/omlx", "serve", "--base-path", str(ROOT / "server"),
                    "--model-dir", str(ROOT / "models"), "--host", "127.0.0.1",
                    "--port", "18081", "--max-concurrent-requests", "1",
                    "--memory-guard-gb", "30", "--paged-ssd-cache-max-size", "15GB",
                ], env=env, stdout=log, stderr=subprocess.STDOUT)
            for _ in range(120):
                if server.poll() is not None:
                    raise SystemExit("Не удалось запустить oMLX. Проверь server.log.")
                if ready():
                    break
                time.sleep(1)
            else:
                raise SystemExit("Время ожидания oMLX истекло.")
        child = subprocess.Popen([
            str(ROOT / "node"), str(ROOT / "node_modules/.bin/pi"),
            "--offline", "--model", "omlx/" + MODEL, *args,
        ], cwd=ROOT / "project", env=env)
        return child.wait()
    finally:
        stop(child)
        stop(server)


if __name__ == "__main__":
    os.chdir(ROOT)
    if sys.argv[1:] == ["--install"]:
        install()
    else:
        sys.exit(run(sys.argv[1:]))
