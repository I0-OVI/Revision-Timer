#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PACKAGE_NAME=quiz-timer-macos-arm64
DIST_DIR="$PROJECT_ROOT/dist"

bash "$SCRIPT_DIR/run_tests.sh"

STAGING_DIR="$(mktemp -d "${TMPDIR:-/tmp}/quiz-timer-package.XXXXXX")"
trap 'rm -rf "$STAGING_DIR"' EXIT
PACKAGE_DIR="$STAGING_DIR/$PACKAGE_NAME"
mkdir -p "$PACKAGE_DIR"/{bin,hooks,mcp,scripts,templates,integrations/skills/run-timed-quiz}

ditto "$PROJECT_ROOT/bin/Quiz Timer.app" "$PACKAGE_DIR/bin/Quiz Timer.app"
cp "$PROJECT_ROOT/bin/quiz-timer" "$PROJECT_ROOT/bin/quiz-timer-observer" "$PACKAGE_DIR/bin/"
cp "$PROJECT_ROOT"/hooks/*.py "$PACKAGE_DIR/hooks/"
cp "$PROJECT_ROOT/mcp/quiz_timer_mcp.py" "$PACKAGE_DIR/mcp/"
cp "$SCRIPT_DIR/demo.sh" "$PACKAGE_DIR/scripts/"
cp "$PROJECT_ROOT/integrations/skills/run-timed-quiz/SKILL.md" "$PACKAGE_DIR/integrations/skills/run-timed-quiz/"
for template in antigravity hooks mcp plugin; do
  ditto "$PROJECT_ROOT/templates/$template" "$PACKAGE_DIR/templates/$template"
done

cat > "$PACKAGE_DIR/README-MACOS.txt" <<'EOF'
Revision Timer for macOS

Requires an Apple Silicon Mac with macOS 14 or later. The timer binaries are
prebuilt. Use Python 3.9 or later for the controller, hooks, and MCP server.

Open Terminal in this folder and run the 20-second demo:

  open -g "bin/Quiz Timer.app"
  python3 hooks/timer_control.py --duration 20

The receiver stays hidden until a countdown starts. To quit the receiver:

  python3 hooks/timer_control.py --quit

The app is ad-hoc signed and has no Apple notarization. If macOS blocks it,
the project README explains how to build it from a local checkout.

Project guide: https://github.com/I0-OVI/Revision-Timer#macos-primary-usage-no-hooks--no-accessibility-permissions
EOF

codesign --verify --strict "$PACKAGE_DIR/bin/Quiz Timer.app"
mkdir -p "$DIST_DIR"
ditto -c -k --keepParent "$PACKAGE_DIR" "$STAGING_DIR/$PACKAGE_NAME.zip"
mv -f "$STAGING_DIR/$PACKAGE_NAME.zip" "$DIST_DIR/$PACKAGE_NAME.zip"
printf 'Packaged %s\n' "$DIST_DIR/$PACKAGE_NAME.zip"
