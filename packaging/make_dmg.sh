#!/bin/zsh
# Packs an app into a disk image with a designed window: a background picture, the app on the left,
# a shortcut to Applications on the right and an arrow between them, so it is installed by dragging.
# Usage: packaging/make_dmg.sh <App.app> <output.dmg> <name> <subtitle>
# Needs: Xcode Command Line Tools (swiftc), python3, and permission for the terminal to control Finder.
set -euo pipefail
APP="$1" DMG="$2" NAME="$3" SUBTITLE="$4"
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

# Background picture, also in a sharp version for Retina screens (see make_dmg_background.swift).
swiftc "$HERE/make_dmg_background.swift" -o "$WORK/make_background"
"$WORK/make_background" "$WORK/background" "$NAME" "$SUBTITLE"
tiffutil -cathidpicheck "$WORK/background/background.png" "$WORK/background/background@2x.png" -out "$WORK/background.tiff" 2>/dev/null

STAGE="$WORK/stage"
RW="$WORK/rw.dmg"
mkdir -p "$STAGE/.background" "$(dirname "$DMG")"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
cp "$WORK/background.tiff" "$STAGE/.background/background.tiff"
hdiutil create -quiet -volname "$NAME" -srcfolder "$STAGE" -fs HFS+ -format UDRW -ov "$RW"

# Window layout via Finder: size, background picture, icon size and positions.
# Finder often drops the icon view settings of a window it opens for the first time, without any error,
# so the window is opened once beforehand, there are pauses, and the result is checked (and retried) below.
[ -d "/Volumes/$NAME" ] && hdiutil detach -quiet "/Volumes/$NAME" || true
MOUNT=$(hdiutil attach -readwrite -noverify -noautoopen "$RW" 2>/dev/null | awk -F '\t' '/\/Volumes\// { print $NF }')
DISK=$(basename "$MOUNT")
ITEM=$(basename "$APP")
# Wait until Finder sees the freshly mounted disk.
for i in {1..40}; do
  [ "$(osascript -e "tell application \"Finder\" to exists disk \"$DISK\"" 2>/dev/null)" = true ] && break
  sleep 0.5
done
osascript >/dev/null <<OSA || true
tell application "Finder"
  tell disk "$DISK"
    open
    delay 1
    close
  end tell
end tell
OSA
arranged=false
for attempt in 1 2 3; do
  osascript >/dev/null <<OSA || true
tell application "Finder"
  tell disk "$DISK"
    open
    delay 1
    set current view of container window to icon view
    set toolbar visible of container window to false
    set statusbar visible of container window to false
    set bounds of container window to {200, 120, 860, 548}
    delay 1
    set viewOptions to icon view options of container window
    set arrangement of viewOptions to not arranged
    set icon size of viewOptions to 112
    set text size of viewOptions to 13
    set background picture of viewOptions to file ".background:background.tiff"
    delay 1
    set position of item "$ITEM" of container window to {165, 180}
    set position of item "Applications" of container window to {495, 180}
    delay 2
    close
  end tell
end tell
OSA
  sleep 1
  # Finder cannot hide the tab bar and path bar from AppleScript; these flags are set directly.
  # The helper also reports (exit code 2) whether Finder kept the background picture.
  if python3 -I "$HERE/dmg_window_flags.py" "$MOUNT/.DS_Store"; then arranged=true; break; fi
done
$arranged || echo "! Finder could not arrange the window; the disk image works but has the default layout."

rm -rf "$MOUNT/.fseventsd"
sync
hdiutil detach -quiet "$MOUNT" || { sleep 2; hdiutil detach -force -quiet "$MOUNT"; }
rm -f "$DMG"
hdiutil convert -quiet "$RW" -format UDZO -imagekey zlib-level=9 -o "$DMG"
