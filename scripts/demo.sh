#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
APP_BIN="$PROJECT_ROOT/bin/Quiz Timer.app/Contents/MacOS/quiz-timer"
DURATION="${1:-5}"
TITLE="${2:-Timed Practice Demo}"

if [ ! -x "$APP_BIN" ]; then
  bash "$PROJECT_ROOT/scripts/build.sh"
fi

STATUS=0
RESULT="$(/usr/bin/python3 "$PROJECT_ROOT/hooks/timer_control.py" --duration "$DURATION" --title "$TITLE")" || STATUS=$?
printf '%s\n' "$RESULT"
if [ "$STATUS" -ne 0 ]; then
  printf 'Failed to start (exit code %s): ensure "%s/bin/Quiz Timer.app" is open in your macOS desktop session (e.g., run open -g "bin/Quiz Timer.app").\n' "$STATUS" "$PROJECT_ROOT" >&2
  exit "$STATUS"
fi
printf 'Started %s-second native floating timer in the top-right corner (non-activating, no Dock icon; auto-hides when done, or click "Cancel" to close).\n' "$DURATION"
