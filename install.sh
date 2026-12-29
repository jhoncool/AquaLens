#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

target=/Applications/AquaLens.app
if [[ -L "$target" ]] || { [[ -e "$target" ]] && [[ "$(plutil -extract CFBundleIdentifier raw "$target/Contents/Info.plist")" != local.aqualens.editor ]]; }; then
    echo "Путь занят другой программой или ссылкой. Установка остановлена." >&2
    exit 1
fi

# Only the local checkout can opt in to signing the installed app. A test
# build, a new clone and the user's global Git settings don't select a key.
identity=""
if [[ -e .git ]]; then
    identity="$(git config --local --no-includes --get --default '' aqualens.signingIdentity)"
    if [[ -n "$identity" && ! "$identity" =~ ^[[:xdigit:]]{40}$ ]]; then
        echo "Проверь отпечаток сертификата в локальной настройке aqualens.signingIdentity." >&2
        exit 1
    fi
fi

# Сборка сразу во временной скрытой папке. Не оставляем ещё один
# пакет приложения в проекте, который мог бы появиться в поиске macOS.
stage="$(mktemp -d /Applications/.AquaLens.XXXXXXXX)"
cleanup_stage() {
    if [[ -d "$stage" && ! -L "$stage" && "$stage" == /Applications/.AquaLens.???????? ]]; then
        /bin/rm -rf -- "$stage"
    fi
}
trap cleanup_stage EXIT
AQUALENS_AUTOPILOT=0 AQUALENS_BUILD_APP="$stage/AquaLens.app" ./src/build.sh
codesign --verify --deep --strict "$stage/AquaLens.app"
if [[ "$(plutil -extract CFBundleIdentifier raw "$stage/AquaLens.app/Contents/Info.plist")" != local.aqualens.editor ]]; then
    echo "У собранной программы другой идентификатор. Установка остановлена." >&2
    exit 1
fi
if [[ -n "$identity" ]]; then
    # Sign inside out. If the selected identity is unavailable, leave the
    # installed version in place.
    for item in "$stage/AquaLens.app/Contents/MacOS/Trim" "$stage/AquaLens.app"; do
        codesign --force --sign "$identity" --timestamp=none "$item"
        codesign --verify --strict -R="certificate leaf = H\"$identity\"" "$item"
    done
    codesign --verify --deep --strict "$stage/AquaLens.app"
fi

# Подменяем пакет целиком. При ошибке замены старая версия остаётся на месте.
swift -module-cache-path "${TMPDIR:-/tmp}/AquaLensModules" - "$stage" "$target" <<'SWIFT'
import Foundation
import Darwin
let fm = FileManager.default
let folder = URL(fileURLWithPath: CommandLine.arguments[1])
let source = folder.appendingPathComponent("AquaLens.app")
let target = URL(fileURLWithPath: CommandLine.arguments[2])
let flags = fm.fileExists(atPath: target.path) ? RENAME_SWAP : RENAME_EXCL
guard renamex_np(source.path, target.path, UInt32(flags)) == 0 else {
    perror("Не удалось установить AquaLens")
    exit(1)
}
try fm.removeItem(at: folder)
SWIFT
codesign --verify --deep --strict "$target"
echo "AquaLens установлена в Программы. Если приложение открыто, перезапусти его."
