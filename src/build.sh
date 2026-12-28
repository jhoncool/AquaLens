#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
app="${AQUALENS_BUILD_APP:-../AquaLens.app}"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
swiftc -O -suppress-warnings -target "$(uname -m)-apple-macosx14.0" -module-cache-path "${TMPDIR:-/tmp}/AquaLensModules" Color.swift Zones.swift Export.swift Model.swift Montage.swift SavedPlan.swift CutPreview.swift DirectorReport.swift WholeVideo.swift App.swift -o "$app/Contents/MacOS/AquaLens"
swiftc -O -suppress-warnings -target "$(uname -m)-apple-macosx14.0" -module-cache-path "${TMPDIR:-/tmp}/AquaLensModules" Color.swift Zones.swift Export.swift Proof.swift Trim.swift -o "$app/Contents/MacOS/Trim"
codesign --force --sign - "$app/Contents/MacOS/Trim"
cp -R underwater-grade survey.py corals.py omlx_session.py analyze.py astra.py reel.py director.py boards.py discovery.py encounters.py pacing.py proofs.py colorist.py materials.py finishing.py pipeline.py whole.py "$app/Contents/Resources/"
cp Info.plist "$app/Contents/"
cp AquaLens.icns "$app/Contents/Resources/"
codesign --force --sign - "$app"
codesign --verify --strict "$app"
