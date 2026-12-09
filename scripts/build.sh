#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
BIN_DIR="$PROJECT_ROOT/bin"
OUT_BIN="$BIN_DIR/quiz-timer"
APP_BUNDLE="$BIN_DIR/Quiz Timer.app"
APP_CONTENTS="$APP_BUNDLE/Contents"
APP_MACOS="$APP_CONTENTS/MacOS"
APP_BIN="$APP_MACOS/quiz-timer"
APP_PLIST="$APP_CONTENTS/Info.plist"
OBSERVER_BIN="$BIN_DIR/quiz-timer-observer"
MODULE_CACHE="/tmp/quiz-timer-swift-cache-$(id -u)"

mkdir -p "$BIN_DIR" "$MODULE_CACHE"

SDK_ARGS=()
if [ -n "${SDKROOT:-}" ]; then
  SDK_ARGS=(-sdk "$SDKROOT")
elif [ -d "/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk" ]; then
  SDK_ARGS=(-sdk "/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk")
elif [ -d "/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk" ]; then
  SDK_ARGS=(-sdk "/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk")
fi

TARGET_ARGS=(-target arm64-apple-macosx14.0)

OUT_TMP="$OUT_BIN.tmp.$$"
swiftc \
  -O \
  "${SDK_ARGS[@]}" \
  "${TARGET_ARGS[@]}" \
  -module-cache-path "$MODULE_CACHE" \
  -framework AppKit \
  -framework CoreGraphics \
  -framework Foundation \
  -o "$OUT_TMP" \
  "$PROJECT_ROOT/src/TimerCore.swift" \
  "$PROJECT_ROOT/src/FileIPC.swift" \
  "$PROJECT_ROOT/src/FloatingTimerUI.swift" \
  "$PROJECT_ROOT/src/main.swift"

chmod 755 "$OUT_TMP"
mv -f "$OUT_TMP" "$OUT_BIN"
printf 'Built %s\n' "$OUT_BIN"

mkdir -p "$APP_MACOS"
APP_TMP="$APP_BIN.tmp.$$"
cp "$OUT_BIN" "$APP_TMP"
chmod 755 "$APP_TMP"
mv -f "$APP_TMP" "$APP_BIN"

cat > "$APP_PLIST" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>en</string>
  <key>CFBundleDisplayName</key>
  <string>Quiz Timer</string>
  <key>CFBundleExecutable</key>
  <string>quiz-timer</string>
  <key>CFBundleIdentifier</key>
  <string>local.quiz-timer.hud</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>Quiz Timer</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>1.0</string>
  <key>CFBundleVersion</key>
  <string>1</string>
  <key>LSMinimumSystemVersion</key>
  <string>14.0</string>
  <key>LSUIElement</key>
  <true/>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
EOF

if command -v codesign >/dev/null 2>&1; then
  codesign --force --sign - "$APP_BUNDLE" >/dev/null 2>&1 || true
fi
printf 'Built %s\n' "$APP_BUNDLE"

swiftc \
  -O \
  "${SDK_ARGS[@]}" \
  "${TARGET_ARGS[@]}" \
  -module-cache-path "$MODULE_CACHE" \
  -framework AppKit \
  -framework ApplicationServices \
  -framework CryptoKit \
  -framework Foundation \
  -o "$OBSERVER_BIN" \
  "$PROJECT_ROOT/src/TimerCore.swift" \
  "$PROJECT_ROOT/src/FileIPC.swift" \
  "$PROJECT_ROOT/src/ObserverCore.swift" \
  "$PROJECT_ROOT/src/MacOSAXInspector.swift" \
  "$PROJECT_ROOT/src/ObserverMain.swift"

chmod 755 "$OBSERVER_BIN"
printf 'Built %s\n' "$OBSERVER_BIN"
