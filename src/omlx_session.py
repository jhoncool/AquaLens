"""One local model lifetime per film, with independent requests."""
from contextlib import contextmanager
import base64
from http.client import HTTPConnection, HTTPException
import json
import os
import subprocess
import time


MODEL = "Qwen4-35B-A3B-oQ4e-mtp"
URL = "http://127.0.0.1:18081/v1"


def request(endpoint, timeout, data=None):
    # Fixed loopback only. Do not follow redirects or use a system proxy.
    client = HTTPConnection("127.0.0.1", 18081, timeout=timeout)
    try:
        body = json.dumps(data, ensure_ascii=False).encode() if data else None
        client.request("POST" if data else "GET", "/v1/" + endpoint, body,
                       {"Content-Type": "application/json", "Authorization": "Bearer local-only"})
        response = client.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Ошибка локального oMLX · HTTP {response.status}")
        return json.load(response)
    finally:
        client.close()


def ready():
    try:
        models = request("models", 3)["data"]
    except OSError:
        return False
    if not any(item["id"] == MODEL for item in models):
        raise RuntimeError("На порту 18081 нет нужной модели Qwen.")
    return True


def complete(skill, prompt, images, timeout, root):
    content = []
    for path in images:
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        content.append(dict(type="image_url", image_url=dict(url="data:image/jpeg;base64,"+encoded)))
    content.append(dict(type="text", text=prompt))
    data = dict(model=MODEL, temperature=.15, max_tokens=6144, stream=False,
                chat_template_kwargs=dict(enable_thinking=False, reasoning_effort="off"),
                messages=[dict(role="system", content=skill), dict(role="user", content=content)])
    try:
        response = request("chat/completions", timeout, data)
    except (HTTPException, ConnectionError):
        # A server borrowed from another Pi job may go away when that job
        # finishes. Retry this request locally once. Never retry timeouts.
        with local_server(root) as available:
            if not available:
                raise
            response = request("chat/completions", timeout, data)
    choice = response["choices"][0]
    text = choice["message"].get("content")
    if choice.get("finish_reason") == "length" or not isinstance(text, str) or not text.strip():
        raise ValueError("Неполный ответ Qwen")
    return text


def stop(process):
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=25)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


@contextmanager
def local_server(root):
    # Custom installations can still manage their own transport via start.py.
    executable = root / "llm/bin/omlx"
    if (os.environ.get("AQUALENS_AGENT", "qwen") != "qwen"
            or not executable.is_file() or not (root / "models" / MODEL).is_dir()):
        yield False
        return
    if ready():
        yield True
        return
    env = dict(os.environ, HF_HUB_OFFLINE="1", HF_HOME=str(root / "hf"))
    server = None
    try:
        with (root / "server.log").open("a") as log:
            server = subprocess.Popen([
                executable, "serve", "--base-path", str(root / "server"),
                "--model-dir", str(root / "models"), "--host", "127.0.0.1",
                "--port", "18081", "--max-concurrent-requests", "1",
                "--memory-guard-gb", "30", "--paged-ssd-cache-max-size", "15GB",
            ], cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        for _ in range(120):
            if server.poll() is not None:
                raise RuntimeError("Не удалось запустить oMLX. Проверь server.log.")
            if ready():
                break
            time.sleep(1)
        else:
            raise TimeoutError("Время ожидания oMLX истекло.")
        yield True
    finally:
        stop(server)
