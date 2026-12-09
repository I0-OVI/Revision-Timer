#!/usr/bin/env python3
"""Official SessionStart lifecycle hook for quiz-timer.

Injects a short instruction telling the assistant to append `[quiz-timer:<seconds>]`
on the final line ONLY when a complete, ready-to-start timed practice set is issued.
Never reads transcripts, never calls external processes, never accesses network.
"""

import json
import sys

SESSION_INSTRUCTION = (
    "Timed practice auto-timer rule: ONLY when this reply delivers a complete, ready-to-start "
    "explicitly timed practice set or quiz (e.g., a 20-minute test or 15-minute drill), output "
    "the standalone machine marker [quiz-timer:<positive-integer-seconds>] on the very last "
    "unindented line of the final reply (range 1 to 10800; e.g., [quiz-timer:1200] for 20 "
    "minutes, with no backticks or surrounding text). Output it ONLY when actually issuing "
    "the quiz to start timing; NEVER output this marker when explaining solutions, reviewing "
    "results, giving examples, discussing quiz plans, or waiting for user confirmation."
)


def build_session_start_response() -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": SESSION_INSTRUCTION,
        }
    }


def main() -> int:
    # Drain stdin safely (ignoring malformed or empty input so session startup never breaks).
    try:
        _ = sys.stdin.read(65536)
    except Exception:
        pass

    sys.stdout.write(json.dumps(build_session_start_response(), ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
