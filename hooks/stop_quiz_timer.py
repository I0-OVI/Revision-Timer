#!/usr/bin/env python3
"""Official Codex/ChatGPT Work Stop lifecycle hook for quiz-timer.

Validation & security guarantees:
- Strictly requires `hook_event_name == "Stop"`.
- Strictly requires valid non-empty `session_id` and `turn_id` (no whole-message dedupe fallback).
- Reuses `marker_parser.parse_final_line_marker` for strict unindented final-line parsing.
- Never reads `transcript_path`, never forwards or logs chat content, never builds shell commands.
- Always returns valid JSON `{}` quickly with exit code 0 so turns are never blocked.
"""

import json
import sys
from pathlib import Path
from typing import Optional

_HOOKS_DIR = str(Path(__file__).resolve().parent)
if _HOOKS_DIR not in sys.path:
    sys.path.insert(0, _HOOKS_DIR)

from marker_parser import parse_final_line_marker  # noqa: E402
import timer_control  # noqa: E402

MAX_STDIN_BYTES = 2 * 1024 * 1024  # 2 MiB safety cap


def handle_stop_payload(
    payload: object,
    runtime_dir: Optional[Path] = None,
    binary_path: Optional[Path] = None,
    headless: Optional[bool] = None,
) -> dict:
    """Processes a parsed Stop hook payload and returns the official JSON response `{}`."""
    if not isinstance(payload, dict):
        return {}

    if payload.get("hook_event_name") != "Stop":
        return {}

    dedupe_key = timer_control.make_dedupe_key(
        session_id=payload.get("session_id"),
        turn_id=payload.get("turn_id"),
    )
    if dedupe_key is None:
        return {}

    seconds = parse_final_line_marker(payload.get("last_assistant_message"))
    if seconds is None:
        return {}

    try:
        timer_control.start_timer(
            duration_seconds=seconds,
            title=timer_control.DEFAULT_TITLE,
            dedupe_key=dedupe_key,
            runtime_dir=runtime_dir,
            binary_path=binary_path,
            headless=headless,
        )
    except Exception:
        # Never block or crash the assistant turn if local timer startup fails.
        pass

    return {}


def main() -> int:
    raw = ""
    try:
        raw = sys.stdin.read(MAX_STDIN_BYTES + 1)
    except Exception:
        raw = ""

    payload = None
    if raw and len(raw) <= MAX_STDIN_BYTES and raw.strip():
        try:
            payload = json.loads(raw)
        except Exception:
            payload = None

    response = handle_stop_payload(payload)
    sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
