#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
MODULE_CACHE="/tmp/quiz-timer-swift-cache-$(id -u)"
SWIFT_TEST_BIN="/tmp/quiz-timer-core-tests-$$"
SWIFT_OBSERVER_TEST_BIN="/tmp/quiz-timer-observer-tests-$$"

cleanup() {
  rm -f "$SWIFT_TEST_BIN" "$SWIFT_OBSERVER_TEST_BIN"
}
trap cleanup EXIT

printf '==> [1/4] Building bin/quiz-timer and bin/quiz-timer-observer\n'
bash "$PROJECT_ROOT/scripts/build.sh"

printf '==> [2/4] Running SwiftCoreTests\n'
mkdir -p "$MODULE_CACHE"
SDK_ARGS=()
if [ -n "${SDKROOT:-}" ]; then
  SDK_ARGS=(-sdk "$SDKROOT")
elif [ -d "/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk" ]; then
  SDK_ARGS=(-sdk "/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk")
elif [ -d "/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk" ]; then
  SDK_ARGS=(-sdk "/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk")
fi

TARGET_ARGS=(-target arm64-apple-macosx14.0)

swiftc \
  -Onone \
  "${SDK_ARGS[@]}" \
  "${TARGET_ARGS[@]}" \
  -module-cache-path "$MODULE_CACHE" \
  -framework Foundation \
  -o "$SWIFT_TEST_BIN" \
  "$PROJECT_ROOT/src/TimerCore.swift" \
  "$PROJECT_ROOT/tests/SwiftCoreTests.swift"

"$SWIFT_TEST_BIN"

printf '==> [3/4] Running SwiftObserverTests\n'
swiftc \
  -Onone \
  "${SDK_ARGS[@]}" \
  "${TARGET_ARGS[@]}" \
  -module-cache-path "$MODULE_CACHE" \
  -framework CryptoKit \
  -framework Foundation \
  -o "$SWIFT_OBSERVER_TEST_BIN" \
  "$PROJECT_ROOT/src/ObserverCore.swift" \
  "$PROJECT_ROOT/tests/SwiftObserverTests.swift"

"$SWIFT_OBSERVER_TEST_BIN"

printf '==> [4/4] Running Python hook, observer & MCP integration tests\n'
/usr/bin/python3 -m unittest discover -s "$PROJECT_ROOT/tests" -p "test_*.py" -v
