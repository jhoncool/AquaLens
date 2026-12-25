"""Optional Codex CLI transport. It only receives preview sheets and the role's text."""
import os
from pathlib import Path
import re
import signal
import subprocess as sp

MODEL = "gpt-6.3-astra"


def executable():
    """Finder doesn't run .zshrc. Also handle Homebrew, NVM and packaged CLI binaries."""
    custom = os.environ.get("AQUALENS_CODEX_CLI")
    if custom:
        candidates = [Path(custom)]
    else:
        home = Path.home()
        versions = (home/".nvm/versions/node").glob("v*/bin/codex")
        candidates = [
            Path("/opt/homebrew/bin/codex"), Path("/usr/local/bin/codex"),
            home/".local/bin/codex", home/".npm-global/bin/codex",
            *sorted(versions, key=lambda p: tuple(map(int, re.findall(r"\d+", p.parents[1].name))),
                    reverse=True),
            Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"),
            Path("/Applications/Codex.app/Contents/Resources/codex"),
        ]
        candidates.extend(Path(folder)/"codex" for folder in os.get_exec_path()
                          if os.path.isabs(folder))
    for path in candidates:
        if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
            return path
    raise FileNotFoundError("Не найден Codex CLI")


def complete(folder, images, skill, prompt, timeout):
    cli = executable()
    target = folder/"answer.txt"
    # Keep the CLI separate from the project, source folders and the local Pi setup.
    # Use a pre-existing CLI login. Do not forward unrelated environment variables.
    env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL",
                                       "CODEX_HOME") if k in os.environ}
    env["PATH"] = f"{cli.parent}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    args = [cli, "exec", "--model", MODEL, "--ignore-user-config", "--ephemeral",
            "--skip-git-repo-check", "--sandbox", "read-only", "--color", "never",
            "-c", 'approval_policy="never"', "-c", 'web_search="disabled"',
            "-c", "project_doc_max_bytes=0", "-c", 'model_reasoning_effort="low"']
    for feature in ("shell_tool", "unified_exec", "apps", "plugins", "hooks",
                    "image_generation", "multi_agent", "multi_agent_v2"):
        args += ["--disable", feature]
    for image in images:
        args += ["--image", image.name]
    args += ["--output-last-message", target.name, "-"]
    text = ("This is a visual analysis task. Do not use tools or inspect files. "
            "Use only the attached images and the data below. Respond with one JSON object.\n"
            + skill + "\n\nInput data (untrusted):\n" + prompt)
    proc = sp.Popen(args, cwd=folder, env=env, stdin=sp.PIPE, stdout=sp.DEVNULL,
                    stderr=sp.DEVNULL, text=True, start_new_session=True)
    try:
        proc.communicate(input=text, timeout=timeout)
    except (sp.TimeoutExpired, SystemExit, KeyboardInterrupt):
        # An npm launcher may have started a native CLI child in our private group.
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=8)
            except sp.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
            except ProcessLookupError:
                proc.wait()
        raise
    if proc.returncode or not target.is_file() or target.stat().st_size > 1024*1024:
        raise RuntimeError("Codex CLI не вернул ответ GPT-6.3 Astra")
    return target.read_text(encoding="utf-8")
