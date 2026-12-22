#!/bin/bash
# macOS build: produce the .app, sign it and package it into a DMG.
# Prerequisites: .venv, the dependencies in requirements-build.txt and a Keychain signing identity.
set -euo pipefail

# All paths are relative to the script's location, so it can be run from anywhere.
ROOT="$(cd "$(dirname "$0")" && pwd)"
PYTHON="$ROOT/.venv/bin/python"
BUILD="$ROOT/build/macos"
ICONSET="$BUILD/BeneView.iconset"
ICON="$ROOT/beneview.icon/Assets/BeneView.png"
DIST="$ROOT/dist"

# Stable code signing identity: the same for every build, so permissions granted
# in macOS (Full Disk Access, Automation) are kept.
# Can be overridden:  CODESIGN_IDENTITY="Apple Development: Name (XXXX)" ./build_macos.sh
SIGN_ID="${CODESIGN_IDENTITY:-BeneView Local Signing}"
BUNDLE_ID_DEFAULT="hu.beneview.app"
APP="$BUILD/dist/BeneView.app"
PLIST="$APP/Contents/Info.plist"
PB=/usr/libexec/PlistBuddy

# The build starts by checking signing; it stops if the identity is invalid or missing.
if ! security find-identity -p codesigning | grep -q "$SIGN_ID"; then
    echo "No code signing certificate named '$SIGN_ID' found in the Keychain." >&2
    echo "Keychain Access > Certificate Assistant > Create a Certificate (Self Signed Root, Code Signing)," >&2
    echo "or set: CODESIGN_IDENTITY=\"...\" ./build_macos.sh" >&2
    exit 1
fi

# The packaging environment must be created and installed separately.
if [[ ! -x "$PYTHON" ]]; then
    echo "Missing .venv. Run: python3 -m venv .venv && .venv/bin/pip install -r requirements-build.txt" >&2
    exit 1
fi

# Prepare the iconset and the DMG output folder.
mkdir -p "$ICONSET" "$DIST"

# Create the standard-size icons.
for size in 16 32 128 256 512; do
    sips -s format png -z "$size" "$size" "$ICON" \
        --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
done

# Create the Retina icon variants, then pack everything into a single .icns file.
for size in 32 64 256 512 1024; do
    base=$((size / 2))
    sips -s format png -z "$size" "$size" "$ICON" \
        --out "$ICONSET/icon_${base}x${base}@2x.png" >/dev/null
done

iconutil -c icns -o "$BUILD/BeneView.icns" "$ICONSET"
"$PYTHON" -m PyInstaller \
    --noconfirm \
    --clean \
    --distpath "$BUILD/dist" \
    --workpath "$BUILD/work" \
    "$ROOT/BeneView.spec"

# Extend Info.plist; the build spec stays unchanged.
set_plist() {  # key, value
    "$PB" -c "Set :$1 $2" "$PLIST" 2>/dev/null || "$PB" -c "Add :$1 string $2" "$PLIST"
}
if ! "$PB" -c "Print :CFBundleIdentifier" "$PLIST" >/dev/null 2>&1; then
    set_plist CFBundleIdentifier "$BUNDLE_ID_DEFAULT"
fi
set_plist NSDesktopFolderUsageDescription "Opening and deleting images"
set_plist NSDocumentsFolderUsageDescription "Opening and deleting images"
set_plist NSDownloadsFolderUsageDescription "Opening and deleting images"
set_plist NSRemovableVolumesUsageDescription "Opening and deleting images"
set_plist NSAppleEventsUsageDescription "Moving files to the Trash via Finder"

# Signing happens only after Info.plist has been modified.
codesign --force --deep --sign "$SIGN_ID" "$APP"
codesign --verify --deep --strict --verbose=2 "$APP"
codesign -dv "$APP" 2>&1 | grep -E "Identifier|Authority|Signature" || true

# Create a compressed DMG for the current architecture. Its window gets a background picture
# with the app, an arrow and a shortcut to Applications, so it is installed by dragging.
DMG="$DIST/beneview_app.dmg"
"$ROOT/packaging/make_dmg.sh" "$APP" "$DMG" BeneView "Image viewer and manager for macOS"
echo "Created: $DMG"
