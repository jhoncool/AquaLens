#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
if [[ "$(uname -m)" != arm64 ]] || (( $(sw_vers -productVersion | cut -d. -f1) < 15 )); then
    echo "Для этой сборки oMLX нужны Apple Silicon и macOS 15 или новее." >&2
    exit 1
fi
command -v brew >/dev/null || { echo "Установи Homebrew и добавь его в PATH по инструкции из README.md."; exit 1; }
brew install uv node@24
node_bin="$(brew --prefix node@24)/bin"
export PATH="$node_bin:$PATH"
root="$HOME/Library/Application Support/AquaLens"
mkdir -p "$root"/{agent,project,models,server,video/bin}
cp start.py "$root/start.py"
cp ../src/omlx_session.py "$root/omlx_session.py"
cd "$root"
ln -sfn "$node_bin/node" node
npm install --prefix "$root" --no-audit --no-fund --save-exact @earendil-works/pi-coding-agent@1.9.1
uv python install 3.12
if [[ ! -x llm/bin/python ]]; then
    uv venv --python 3.12 llm
fi
uv pip install --python llm/bin/python \
    'https://github.com/jundot/omlx/releases/download/v0.8.9/omlx-0.8.9-cp312-cp312-macosx_15_0_universal2.whl' \
    'numpy==2.3.5' 'pillow==13.0.0' 'opencv-python==5.1.0.95' \
    'huggingface-hub==2.8.0' 'imageio-ffmpeg==0.8.2'
ln -sfn "$(llm/bin/python -c 'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())')" video/bin/ffmpeg
video/bin/ffmpeg -version | sed -n "1p"
llm/bin/python start.py --install
echo "Установка завершена. Проверь модель по инструкции в README.md."
