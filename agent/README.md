# Настройка локального агента AquaLens 1.16

При обновлении работающего Mac начни с проверки. Для первого запуска на новом Mac сначала [собери приложение и установи базового агента](../README.md#1-собери-и-открой-приложение). Все команды ниже выполняются из корня репозитория.

## Проверка без установки

```bash
AQUA="$(defaults read local.aqualens.editor AgentDirectory 2>/dev/null || printf '%s' "$HOME/Library/Application Support/AquaLens")"
export AQUALENS_AGENT_DIR="$AQUA"
bash agent/check-setup.sh --sam --depth
```

Скрипт показывает недостающие файлы относительно `$AQUA`. Он проверяет расположение пакетов, наличие частей модели и импорт моста. Доступ macOS, работоспособность GPU и качество масок проверяются отдельно. Скрипт ничего не устанавливает, не запускает серверы и не читает видеотеку.

| Команда | Когда код возврата равен нулю |
|---|---|
| `bash agent/check-setup.sh` | Найдены базовые файлы Pi, oMLX, Qwen, FFmpeg, приложение Resolve и совместимый мост |
| `bash agent/check-setup.sh --sam` | Дополнительно найдены файлы автоматической сегментации в структуре LocalPi |
| `bash agent/check-setup.sh --depth` | Дополнительно проверены контрольные суммы модели глубины и наличие модулей обработки |
| `bash agent/check-setup.sh --sam --depth` | Обязательны обе группы дополнительных файлов |

Все команды показывают наличие локального скрипта запуска sam-ui. Для автоматической работы он необязателен. В командной строке переменная `AQUALENS_AGENT_DIR` имеет приоритет перед `AgentDirectory`. Настройки установленной AquaLens от этого не меняются.

## Какой установщик выбрать

| Команда или компонент | Что меняет |
|---|---|
| `./install.sh` | Собирает приложение и Trim, подписывает и заменяет только `/Applications/AquaLens.app` |
| `./agent/install.sh` | Готовит **стандартный** каталог `~/Library/Application Support/AquaLens`, ставит Pi, Node.js, Python, oMLX, Qwen 4 и FFmpeg. Этот скрипт не учитывает собственный путь LocalPi |
| DaVinci Resolve с Fusion | Устанавливается отдельно. На этом проекте проверена бесплатная версия 21.2.2.9 для macOS |
| `AQUALENS_AGENT_DIR="$AQUA" bash agent/install-resolve.sh` | Устанавливает Resolve Pilot 0.7.0 и MCP 2.4.1 в отдельную среду `resolve-mcp-0.7` рядом с `llm` |
| `./agent/install-depth.sh` | Проверяет окружение и устанавливает локальные веса в `depth/Video-Depth-Anything-Small-MLX` |

Если в действующей установке Pi и Qwen не хватает только моста, выполни команду с `install-resolve.sh`. Скрипту требуется `$AQUA/llm/bin/python`. Сервер моста работает через стандартные потоки. Отдельный сетевой сервер MCP для Resolve не нужен. Мост рассчитан на служебный проект AquaLens. Автоматический старт проверен на английском интерфейсе редактора.

В обоих режимах итоговое видео с коррекцией цвета рендерит Resolve. Без соединения можно сохранить план и посмотреть локальную пробу. Монтаж с полностью выключенной коррекцией выполняется в AquaLens.

## Автоматические маски

Эти компоненты дополняют базовую коррекцию. Они устанавливаются рядом с Pi. **В Git-репозитории AquaLens есть клиент этих модулей. Локальные адаптеры LocalPi, веса и их окружения поставляются отдельно.** На чистом Mac одних репозиториев моделей недостаточно. При переносе с рабочего Mac сохрани исходники адаптеров, файлы фиксации версий и разрешённые к переносу веса. Виртуальные окружения пересоздай по месту. Если комплекта нет, можно отключить «Выделять героев через SAM» и работать с остальными слоями.

| Задача | Проверенная конфигурация и расположение внутри `$AQUA` |
|---|---|
| Связь с AquaLens | `segmentation/.venv/bin/python`, `segment.py`, `quality.py`, `sam31.py`, `comfy.py`, `edge.py` в каталоге `segmentation`. Зависимости PyAV, NumPy, OpenCV, Pillow и coremltools зафиксированы в `segmentation/requirements.lock` |
| Обнаружение | [ComfyUI](https://github.com/Comfy-Org/ComfyUI/tree/9d14e3326bcb3e7ada2afbd12ec6d19cd92c9935) в `ComfyUI/`, отдельный Python с PyTorch в `image/bin/python`, `segmentation/start-comfy.sh` и `segmentation/paths.yaml`. Модель [SAM 3.1 Multiplex FP16](https://huggingface.co/Comfy-Org/sam3.1/tree/7bb8374780a725b4353ed31f3a9395c9742b5621) размещается в `segmentation/models/checkpoints/sam3.1_multiplex_fp16.safetensors` |
| Сопровождение | [EdgeTAM Core ML](https://github.com/jutsuhq/edgetam-coreml) v1.2. В `segmentation/models/edge/` нужны четыре пакета `EdgeTAMVideoImageEncoder.mlpackage`, `EdgeTAMVideoInitializer.mlpackage`, `EdgeTAMVideoMemoryEncoder.mlpackage`, `EdgeTAMVideoPropagator.mlpackage` |
| Уточнение контура | [SAM 2.1 MLX](https://github.com/eisneim/sam2.1_mlx) с [весами Base Plus](https://huggingface.co/eisneim/sam2.1_mlx). Нужны `sam/.venv/bin/python`, `sam/segment.py`, `sam/upstream/src/sam2/` и `sam/weights/sam2.1_hiera_base_plus.safetensors`. Small можно оставить для других сценариев |

В проверенной конфигурации автоматические модули используют Python 3.12. При восстановлении **только отсутствующих** сред из готового комплекта проверь версии в `segmentation/revisions.txt` и `sam/REVISION`. Команды ниже требуют `uv`, исходники адаптеров и их собственные lock-файлы. Они не устанавливают ComfyUI и не скачивают веса.

```bash
(
    set -eu
    for name in sam segmentation; do
        dir="$AQUA/$name"
        test -s "$dir/segment.py" && test -s "$dir/requirements.lock" || {
            echo "Сначала восстанови адаптер и requirements.lock для $name" >&2
            exit 1
        }
        if [ ! -e "$dir/.venv" ]; then
            uv venv --python 3.12 "$dir/.venv"
            uv pip install --python "$dir/.venv/bin/python" -r "$dir/requirements.lock"
        fi
        uv pip check --python "$dir/.venv/bin/python"
    done
)
```

При переносе проверь, что `base_path` в `segmentation/paths.yaml` указывает на каталог `segmentation/models` на новом Mac. Проверь файлы по контрольным суммам из локального комплекта. Если отсутствует SAM 3.1, владелец знакомится с `segmentation/models/SAM-LICENSE` и сам подтверждает условия. Только после подтверждения можно использовать входящий в комплект `segmentation/install31.sh --license-confirmed`. Этот скрипт загружает и проверяет один файл весов.

AquaLens сама запускает локальный ComfyUI на `127.0.0.1:18288` при необходимости. Для диагностики можно запустить `"$AQUA/segmentation/start-comfy.sh"` при свободном порте. Из второго терминала в каталоге `segmentation` выполни `.venv/bin/python comfy.py status`. Не запускай второй сервер на занятом порту. Для Qwen используется отдельный oMLX на `127.0.0.1:18081`.

## Относительная глубина

Этот шаг нужен только для дополнительного сравнения ближнего рифа. У [конвертации Video Depth Anything Small MLX](https://huggingface.co/mlx-community/Video-Depth-Anything-Small-MLX) указана лицензия CC BY-NC 4.0. Проверь условия её использования до установки. Веса не входят в репозиторий, приложение или стандартную установку Pi.

```bash
./agent/install-depth.sh
bash agent/check-setup.sh --depth
```

Скрипт выбирает каталог агента так же, как проверка выше. Он проверяет Python в `llm`. Если в нём нет нужного модуля, скрипт создаёт среду `depth/.venv` через `uv` с Python 3.12, mlx-vlm 0.8.1, MLX 0.32.5, OpenCV 5.1.0.95 и NumPy 2.3.5. Рабочее окружение Qwen сохраняется. Готовые веса остаются вне каталога моделей oMLX. Для расчёта нужен Apple Silicon с доступом к Metal.

Для установки весов из локальной папки выполни `./agent/install-depth.sh "/путь/к/модели"`. Нужны `config.json`, `preprocessor_config.json`, `README.md` и `model.safetensors` (116 362 301 байт) из [проверенной ревизии](https://huggingface.co/mlx-community/Video-Depth-Anything-Small-MLX/tree/a12a442242291eed6b885b196cbbdb51f3bcdb87). Все четыре SHA-256 закреплены в [depth_worker.py](../src/resolve_agent/depth_worker.py). Для установки без сети заранее подготовь совместимое окружение. При ошибке проверки существующая модель не заменяется.

Включи **«Настройки» → «Сравнивать цвет с учётом глубины»**. В пакетном запуске `--depth` и `--no-depth` меняют выбор только для текущего запуска. Если модель недоступна или карта ненадёжна, остаётся обычное сравнение. [Проверка слоёв в Resolve](../docs/Resolve.md#как-проверить-влияние-глубины) описывает фактический выбор версии.

## Ручные маски

[sam-ui](https://github.com/VolksRat71/sam-ui) нужен только для ручной работы. В проверенном комплекте он запускается через `"$AQUA/segmentation/start-ui.sh"` в отдельной среде `ui-env` со своими весами SAM 2.1 Large. Модель Multiplex предназначена для ComfyUI. AquaLens обменивается с редактором файлами [через библиотеку Masks](../docs/Resolve.md#маски-и-ручное-уточнение). Для этого не нужно открывать сервер управления sam-ui или передавать токен.

## Как проверить результат

1. Запусти проверку файлов заново. Для Pi и Qwen выполни [проверку модели](../README.md#4-проверь-модель-до-открытия-видео).
2. В установленной AquaLens проверь отдельно «Автомонтаж при добавлении» и «Разрешить запуск Resolve». Выбери «Настройки» → «Проверить Resolve…». Если появилась кнопка «Нужен доступ…», разрешение macOS требуется самой AquaLens. [Проверка через open](../docs/Resolve.md#проверка-связи-без-экспорта) воспроизводит запуск через Finder.
3. Экспортируй короткий фрагмент с хорошо видимым героем. В `result.json` при рабочем маршруте `proofEngine` и `engine` равны `Resolve`, а `packagingEngine` равен `AquaLens`. После успешного завершения последнего файла и штатного выхода редактора появится `resolveClosed: true`.
4. Проверь `cuts[].mask`, `maskStatus`, `maskUsed` и `history`. Поле `detector` со значением `box` означает старт с рамки. `maskUsed: true` подтверждает использование контура в выбранной версии. Уточнение SAM 2.1 запускается по результатам проверки. Для закреплённого цвета сравнение пропускается.
5. При включённой глубине сверь `depthAvailable` и `depthUsed` в `result.json`. Первое число означает, сколько сцен получили пробу, второе показывает, сколько сцен с ней попали в фильм. Сверь `cuts[].depthStatus` и карту «Разница F и Z ×16» в отчёте.
