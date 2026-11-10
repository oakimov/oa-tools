#!/bin/bash
# Assemble SessionManager.app around the SwiftPM binary.
#
# The Python side ships inside Contents/Resources so the app has an
# interpreter-independent copy of the backends; App.resolveServerPath() looks
# there first and falls back to the checkout for `swift run` during dev.
#
# This produces an unsigned bundle for local use. For distribution the bundle
# must be Developer ID signed and notarized, and must NOT be sandboxed — the
# App Sandbox blocks ~/.claude, ~/.cursor, ~/.codex, ~/.omp and ~/.local/share/*.
set -euo pipefail

cd "$(dirname "$0")"
CONFIG="${1:-debug}"
APP="build/SessionManager.app"
SRC=".."

# SwiftPM's change detection misses edits whose mtime lands inside its
# resolution window, silently packaging a stale binary. Touching first costs a
# second and removes a genuinely confusing failure mode.
touch Sources/SessionManager/*.swift
swift build -c "$CONFIG"
BIN="$(swift build -c "$CONFIG" --show-bin-path)/SessionManager"

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/SessionManager"

# The backends are plain modules with no package layout, so copy the flat set
# rpc_server.py imports rather than trying to install anything.
cp "$SRC"/*.py "$APP/Contents/Resources/"

cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>SessionManager</string>
    <key>CFBundleDisplayName</key><string>Session &amp; config manager</string>
    <key>CFBundleIdentifier</key><string>com.akimov.session-manager</string>
    <key>CFBundleExecutable</key><string>SessionManager</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>0.1</string>
    <key>LSMinimumSystemVersion</key><string>14.0</string>
    <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST

echo "built $APP"
