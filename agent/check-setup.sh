#!/bin/bash
# Read-only inventory. No model or server startup.
set -eu
mode=optional
depth=optional
for arg in "$@"; do
    case "$arg" in
        --sam) mode=required ;;
        --depth) depth=required ;;
        *) echo "Использование: bash agent/check-setup.sh [--sam] [--depth]" >&2; exit 2 ;;
    esac
done
root="${AQUALENS_AGENT_DIR:-$(defaults read local.aqualens.editor AgentDirectory 2>/dev/null || true)}"
root="${root:-$HOME/Library/Application Support/AquaLens}"
failed=0

inventory() {
    local mode="$1" label="$2" entry
    local missing=()
    shift 2
    for entry in "$@"; do
        case "$entry" in
            +*) [[ -f "$root/${entry#+}" && -x "$root/${entry#+}" ]] || missing+=("${entry#+}") ;;
            */) [[ -d "$root/$entry" ]] || missing+=("$entry") ;;
            *)  [[ -f "$root/$entry" && -s "$root/$entry" ]] || missing+=("$entry") ;;
        esac
    done
    if (( ${#missing[@]} == 0 )); then
        printf 'OK  %s\n' "$label"
    else
        printf 'Нет  %s\n' "$label"
        printf '    %s\n' "${missing[@]}"
        if [[ "$mode" == required ]]; then failed=1; fi
    fi
}

echo 'Для локального анализа и рендера с цветом'
inventory required 'Pi, oMLX и FFmpeg' start.py +llm/bin/python +llm/bin/omlx \
    +node_modules/.bin/pi +video/bin/ffmpeg agent/models.json project/
# The bundled launcher uses a local Node symlink. Existing LocalPi launchers
# can use a separately installed Node and manage oMLX themselves.
if [[ -f "$root/start.py" ]] && grep -q '^from omlx_session import ' "$root/start.py"; then
    inventory required 'Зависимости start.py из AquaLens' +node omlx_session.py
fi
qwen=models/Qwen4-35B-A3B-oQ4e-mtp
inventory required 'Qwen 4, конфигурация и семь частей весов' "$qwen/config.json" \
    "$qwen/model.safetensors.index.json" "$qwen"/model-0000{1..7}-of-00007.safetensors

resolve=0
for name in "DaVinci Resolve" "DaVinci Resolve Studio"; do
    for app in "/Applications/$name/$name.app" "/Applications/$name.app"; do
        if [[ -f "$app/Contents/Info.plist" ]]; then
            printf 'OK  %s\n' "$name"
            resolve=1
        fi
    done
done
if (( !resolve )); then echo 'Нет  DaVinci Resolve в /Applications'; failed=1; fi
bridge="$root/resolve-mcp-0.7/bin/python"
if [[ -x "$bridge" ]] && "$bridge" -I -B - 2>/dev/null <<'PY'
from importlib.metadata import version
import mcp, resolve_pilot
if resolve_pilot.__version__ != '0.7.0' or version('mcp') != '2.4.1':
    raise SystemExit(1)
PY
then
    echo 'OK  Resolve Pilot 0.7.0 и MCP 2.4.1'
else
    echo 'Проверьте мост resolve-mcp-0.7. Установщик — agent/install-resolve.sh.'
    failed=1
fi

echo 'Дополнительные автоматические маски'
inventory "$mode" 'Адаптер сегментации' +segmentation/.venv/bin/python \
    segmentation/{segment,quality,edge,sam31,comfy}.py
inventory "$mode" 'SAM 3.1 Multiplex и локальный ComfyUI' +image/bin/python ComfyUI/main.py \
    +segmentation/start-comfy.sh segmentation/paths.yaml \
    segmentation/models/checkpoints/sam3.1_multiplex_fp16.safetensors
inventory "$mode" 'EdgeTAM Core ML' \
    segmentation/models/edge/EdgeTAMVideo{ImageEncoder,Initializer,MemoryEncoder,Propagator}.mlpackage/{Manifest.json,Data/com.apple.CoreML/{model.mlmodel,weights/weight.bin}}
inventory "$mode" 'SAM 2.1 Base Plus, MLX' +sam/.venv/bin/python sam/segment.py \
    sam/upstream/src/sam2/__init__.py sam/weights/sam2.1_hiera_base_plus.safetensors
echo 'Ручная правка по желанию'
inventory optional 'Локальный запуск sam-ui' +segmentation/start-ui.sh

echo 'Относительная глубина по желанию'
python="$root/depth/.venv/bin/python"
if [[ ! -x "$python" ]]; then python="$root/llm/bin/python"; fi
worker="$(dirname "$0")/../src/resolve_agent/depth_worker.py"
if [[ -x "$python" ]] && "$python" -I -B "$worker" --check "$root/depth/Video-Depth-Anything-Small-MLX" 2>/dev/null \
    && "$python" -I -B -c 'import importlib.util,sys,pathlib
assert importlib.util.find_spec("cv2")
assert any((pathlib.Path(root)/"mlx_vlm/models/video_depth_anything/generate.py").is_file() for root in sys.path)' 2>/dev/null; then
    echo 'OK  Video Depth Anything Small MLX · контрольные суммы совпадают'
else
    echo 'Нет  Video Depth Anything Small MLX или его окружения. Установщик — agent/install-depth.sh.'
    if [[ "$depth" == required ]]; then failed=1; fi
fi

echo 'Проверены файлы и импорт моста. Для проверки связи откройте в AquaLens «Настройки» → «Проверить Resolve…».'
exit "$failed"
