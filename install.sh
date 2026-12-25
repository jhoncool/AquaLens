#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

target=/Applications/AquaLens.app
if [[ -L "$target" ]] || { [[ -e "$target" ]] && [[ "$(plutil -extract CFBundleIdentifier raw "$target/Contents/Info.plist")" != local.aqualens.editor ]]; }; then
    echo "Путь занят другой программой или ссылкой. Установка остановлена." >&2
    exit 1
fi

./src/build.sh
codesign --verify --deep --strict AquaLens.app
stage="$(mktemp -d /Applications/.AquaLens.XXXXXXXX)"
ditto AquaLens.app "$stage/AquaLens.app"
codesign --verify --deep --strict "$stage/AquaLens.app"
diff -qr AquaLens.app "$stage/AquaLens.app"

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
