#!/bin/bash
# Optional private stdio runtime. Never load Resolve Pilot into oMLX's environment.
set -euo pipefail
umask 077
root="${AQUALENS_AGENT_DIR:-$HOME/Library/Application Support/AquaLens}"
python="$root/llm/bin/python"
env="$root/resolve-mcp-0.7"
pin=e2f6e5c95d04ae1164fa6b0023f36ee4b6bf4542
[[ -x "$python" ]] || { echo "Сначала установи локального агента AquaLens." >&2; exit 1; }
source="git+https://github.com/emircbngl/davinci-resolve-mcp-free.git@$pin"
if [[ $# == 1 ]]; then
  [[ "$(git -C "$1" rev-parse HEAD)" == "$pin" && -z "$(git -C "$1" status --porcelain)" ]] || exit 1
  source="$1"
fi
if [[ ! -x "$env/bin/python" ]]; then "$python" -m venv "$env"; fi
"$env/bin/python" -m pip --disable-pip-version-check install "mcp==2.4.1" "$source"
"$env/bin/python" -m pip check
"$env/bin/python" -I -c 'import mcp, resolve_pilot; print("Resolve Pilot",resolve_pilot.__version__)'
