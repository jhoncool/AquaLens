"""Установка весов и запуск Pi с локальным сервером oMLX."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys

from omlx_session import MODEL, URL, local_server, stop

ROOT = Path(__file__).resolve().parent
REVISION = "b2ba2a33a33b9885ec2795ad418bcf54735499d1"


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


def interrupted(*_):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise SystemExit(143)


def run(args):
    if len(list((ROOT / "models" / MODEL).glob("*.safetensors"))) != 7:
        raise SystemExit("Веса Qwen загружены не полностью. Повтори установку.")
    env = dict(os.environ, PI_CODING_AGENT_DIR=str(ROOT / "agent"), PI_OFFLINE="1",
               HF_HUB_OFFLINE="1", HF_HOME=str(ROOT / "hf"))
    child = None
    signal.signal(signal.SIGTERM, interrupted)
    with local_server(ROOT):
        try:
            child = subprocess.Popen([
                str(ROOT / "node"), str(ROOT / "node_modules/.bin/pi"),
                "--offline", "--model", "omlx/" + MODEL, *args,
            ], cwd=ROOT / "project", env=env)
            return child.wait()
        finally:
            stop(child)


if __name__ == "__main__":
    os.chdir(ROOT)
    if sys.argv[1:] == ["--install"]:
        install()
    else:
        sys.exit(run(sys.argv[1:]))
