#!/bin/bash
set -eu
cd "$(dirname "$0")"
app=../AquaLens.app
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
swiftc -O -suppress-warnings -target "$(uname -m)-apple-macosx14.0" -module-cache-path "${TMPDIR:-/tmp}/AquaLensModules" Color.swift Zones.swift Export.swift Model.swift Montage.swift SavedPlan.swift CutPreview.swift App.swift -o "$app/Contents/MacOS/AquaLens"
swiftc -O -suppress-warnings -target "$(uname -m)-apple-macosx14.0" -module-cache-path "${TMPDIR:-/tmp}/AquaLensModules" Color.swift Zones.swift Trim.swift -o "$app/Contents/MacOS/Trim"
codesign --force --sign - "$app/Contents/MacOS/Trim"
cp -R underwater-grade survey.py analyze.py reel.py director.py "$app/Contents/Resources/"
cp Info.plist "$app/Contents/"
cp AquaLens.icns "$app/Contents/Resources/"
codesign --force --sign - "$app"
codesign --verify --strict "$app"
