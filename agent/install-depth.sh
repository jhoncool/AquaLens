#!/bin/bash
# Optional personal-use MLX weights, kept out of the application and oMLX's model scan.
set -euo pipefail
umask 077
if (( $# > 1 )); then echo "Использование: agent/install-depth.sh [каталог с моделью]" >&2; exit 2; fi
root="${AQUALENS_AGENT_DIR:-$(defaults read local.aqualens.editor AgentDirectory 2>/dev/null || true)}"
root="${root:-$HOME/Library/Application Support/AquaLens}"
worker="$(cd "$(dirname "$0")/../src/resolve_agent" && pwd)/depth_worker.py"
python="$root/llm/bin/python"
[[ -x "$python" && -x "$root/video/bin/ffmpeg" ]] || { echo 'Установи локального агента AquaLens.' >&2; exit 1; }
echo 'Video Depth Anything Small MLX · CC BY-NC 4.0 · для некоммерческого использования.'
mkdir -p "$root/depth"
check_imports() {
    HF_HUB_OFFLINE=1 "$1" -I -B -c 'import cv2, numpy
from mlx_vlm.models.video_depth_anything.generate import VideoDepthPredictor
from mlx_vlm.models.video_depth_anything.processing_video_depth_anything import VideoDepthProcessor'
}
env="$root/depth/.venv"
if [[ -x "$env/bin/python" ]]; then
    python="$env/bin/python"
    check_imports "$python"
elif ! check_imports "$python" 2>/dev/null; then
    command -v uv >/dev/null || { echo 'Нужен uv для отдельного окружения глубины.' >&2; exit 1; }
    [[ ! -e "$env" ]] || { echo 'Проверь существующее окружение depth/.venv.' >&2; exit 1; }
    uv venv --python 3.12 "$env"
    python="$env/bin/python"
    uv pip install --python "$python" 'mlx-vlm==0.8.1' 'mlx==0.32.5' 'opencv-python==5.1.0.95' 'numpy==2.3.5'
    check_imports "$python"
fi
name=Video-Depth-Anything-Small-MLX
model="$root/depth/$name"
if [[ ! -e "$model" && ! -L "$model" ]]; then
    tmp="$(mktemp -d "$root/depth/.install.XXXXXX")"
    trap 'rm -rf -- "$tmp"' EXIT
    base="https://huggingface.co/mlx-community/$name/resolve/a12a442242291eed6b885b196cbbdb51f3bcdb87"
    mkdir "$tmp/$name"
    for f in config.json preprocessor_config.json README.md model.safetensors; do
        if (( $# == 1 )); then
            cp "$1/$f" "$tmp/$name/$f"
        else
            curl --proto '=https' --proto-redir '=https' -fsSL --connect-timeout 30 --max-time 900 \
                --retry 2 "$base/$f" -o "$tmp/$name/$f"
        fi
    done
    "$python" -B -I "$worker" --check "$tmp/$name"
    "$python" -B -I -c 'import os,sys; os.rename(sys.argv[1],sys.argv[2])' "$tmp/$name" "$model"
fi
"$python" -B -I "$worker" --check "$model"
echo 'Глубина готова. В AquaLens включи «Настройки» → «Сравнивать цвет с учётом глубины».'
