# Обновление AquaLens на macOS

При просьбе «обнови приложение», «обнови apps» или «установи новую версию» обновляй только **`/Applications/AquaLens.app`**. После обновления macOS должна предлагать одну AquaLens с идентификатором `local.aqualens.editor`.

## Порядок действий

1. Из корня репозитория проверь `git status --short --branch`. Сохрани локальные изменения пользователя. Если нужна последняя опубликованная версия, обнови чистую ветку `main` через `git pull --ff-only`. Для установки текущих правок используй рабочее дерево.
2. При выпуске новой версии задай `CFBundleShortVersionString` и увеличь `CFBundleVersion` в `src/Info.plist`. Обнови номер версии в начале `README.md`. При повторной установке той же версии оставь оба номера прежними.
3. Выполни проверки из [README](README.md#проверки-для-разработчиков). Для тестов используй настроенный каталог агента из `defaults read local.aqualens.editor AgentDirectory`, по умолчанию `$HOME/Library/Application Support/AquaLens`.
4. Убедись, что AquaLens закончила экспорт. Сохрани открытый план перед перезапуском. Запусти **`./install.sh`** из корня проекта. Установщик собирает пакет во временном каталоге, проверяет подпись и атомарно заменяет приложение в «Программах».
5. Проверь установку командами ниже и выполни тест экспорта из установленного приложения. Если AquaLens работала до обновления, открой её снова по полному пути `open /Applications/AquaLens.app`.

При проверке Resolve после обновления сверь оба переключателя в окне AquaLens. «Автомонтаж при добавлении» и «Разрешить запуск Resolve» работают независимо. Если видна кнопка «Нужен доступ…», сообщи пользователю, что macOS запрашивает разрешение именно для AquaLens. Успешное подключение из терминала подтверждает работу моста только в контексте терминала. Фактический способ экспорта указан под именем фильма и в поле `engine` файла `result.json`.

## Как избежать дублей

- Не запускай `./src/build.sh` без указания пути. По умолчанию он оставляет `AquaLens.app` в корне проекта. Не обновляй копии в репозитории, в `build/` и в папках с видео.
- Для отдельной тестовой сборки задай `AQUALENS_BUILD_APP` внутри каталога от `mktemp -d`. Удали свой временный каталог после проверок. Резервную копию при необходимости храни в ZIP.
- Сохраняй настройки, путь к локальной модели, разрешение на запуск Resolve, видео и планы пользователя. Обычное обновление приложения не требует запуска `agent/install.sh`.

## Проверка результата

Запусти из корня проекта в сеансе пользователя macOS.

```bash
set -eu
app=/Applications/AquaLens.app
codesign --verify --deep --strict "$app"
for key in CFBundleIdentifier CFBundleShortVersionString CFBundleVersion; do
    expected="$(plutil -extract "$key" raw src/Info.plist)"
    actual="$(plutil -extract "$key" raw "$app/Contents/Info.plist")"
    printf '%s %s\n' "$key" "$actual"
    test "$actual" = "$expected"
done
swift -e '
import AppKit
let apps = NSWorkspace.shared.urlsForApplications(withBundleIdentifier: "local.aqualens.editor")
let paths = apps.map { $0.standardizedFileURL.path }
for path in paths { print(path) }
if paths != ["/Applications/AquaLens.app"] { exit(1) }
'
```

Если macOS показывает несколько путей, сверь идентификаторы, версии и содержимое пакетов. Убери созданные тобой тестовые дубли в Корзину и повтори проверку. Не удаляй неизвестные сборки по одному имени и не сбрасывай общий индекс macOS.
