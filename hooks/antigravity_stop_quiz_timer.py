#!/usr/bin/env python3
"""Official Gemini/Antigravity Stop lifecycle hook adapter for quiz-timer.

Follows Antigravity's camelCase Stop hook contract:
- Requires `hookEventName == "Stop"`, `fullyIdle is True`,
  `terminationReason == "NO_TOOL_CALL"`, and no error.
- Restricts transcript reading strictly to the official local `transcript.jsonl`
  of the active `conversationId` under the allowed Antigravity brain root(s),
  rejecting path traversal, other conversations, and symlinks on every path component.
- Reads ONLY a strictly bounded tail of `transcript.jsonl`, verifies the final step is
  `PLANNER_RESPONSE` / `MODEL` / `DONE` (with no tool calls), verifies timestamp freshness
  (preventing stale/history replay), verifies the latest preceding `USER_INPUT` /
  `USER_EXPLICIT` / `DONE` matches `lastUserInput`, and NEVER searches older steps for markers.
- Reuses `marker_parser.parse_final_line_marker` and `timer_control.start_timer`.
- Deduplicates by `(conversationId, final step_index, created_at)` without storing or
  forwarding chat/quiz content. Always exits 0 with `{"decision": "allow"}`.
"""

import json
import os
import re
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_HOOKS_DIR = str(Path(__file__).resolve().parent)
if _HOOKS_DIR not in sys.path:
    sys.path.insert(0, _HOOKS_DIR)

from marker_parser import (  # noqa: E402
    split_body_and_marker,
    text_digest,
)
import timer_control  # noqa: E402

MAX_STDIN_BYTES = 2 * 1024 * 1024  # 2 MiB safety cap
MAX_TAIL_BYTES = 256 * 1024  # 256 KiB bounded tail read
MAX_FINAL_AGE_SECONDS = 120.0  # Reject stale/historical transcripts older than 2 minutes
MAX_FUTURE_SKEW_SECONDS = 60.0

CONVERSATION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
ALLOW_RESPONSE = {"decision": "allow"}
ALLOWED_TRAILING_ENVELOPE_TAGS = (
    "ADDITIONAL_METADATA",
    "SYSTEM_MESSAGE",
    "USER_SETTINGS_CHANGE",
)


def extract_user_input_text(raw_content: object) -> Optional[str]:
    """Extracts user prompt text from Antigravity `USER_INPUT.content`.

    Supports both:
    1. Official wrapped envelope starting with `<USER_REQUEST>\\n...\\n</USER_REQUEST>`
       optionally followed only by complete official trailing metadata/system blocks
       (e.g. `<ADDITIONAL_METADATA>...</ADDITIONAL_METADATA>`). Malformed/unclosed
       envelopes or unexpected trailing content are strictly rejected (`None`).
    2. Plain bare text without `<USER_REQUEST>` envelope.
    """
    if not isinstance(raw_content, str):
        return None

    normalized = raw_content.replace("\r\n", "\n")
    if normalized.startswith("<USER_REQUEST>\n"):
        body_start = len("<USER_REQUEST>\n")
        close_token = "\n</USER_REQUEST>"
        close_idx = normalized.find(close_token, body_start)
        if close_idx == -1:
            return None

        inner = normalized[body_start:close_idx]
        if "<USER_REQUEST>" in inner or "</USER_REQUEST>" in inner:
            return None

        trailing = normalized[close_idx + len(close_token) :]
        # Validate trailing text contains ONLY whitespace or complete official envelope blocks.
        pos = 0
        length = len(trailing)
        while pos < length:
            while pos < length and trailing[pos] in " \t\n":
                pos += 1
            if pos >= length:
                break
            matched_block = False
            for tag in ALLOWED_TRAILING_ENVELOPE_TAGS:
                open_tag = f"<{tag}>\n"
                close_tag = f"\n</{tag}>"
                if trailing.startswith(open_tag, pos):
                    end_idx = trailing.find(close_tag, pos + len(open_tag))
                    if end_idx == -1:
                        return None
                    pos = end_idx + len(close_tag)
                    matched_block = True
                    break
            if not matched_block:
                return None

        return inner

    # Reject malformed/partial `<USER_REQUEST>` prefixes rather than treating them as bare text.
    if normalized.lstrip(" \t\n").startswith("<USER_REQUEST>"):
        return None

    return normalized


def official_brain_roots() -> List[Path]:
    override = os.environ.get("QUIZ_TIMER_ANTIGRAVITY_BRAIN_ROOT", "").strip()
    if override:
        return [Path(override)]
    home = Path.home()
    return [
        home / ".gemini" / "antigravity" / "brain",
        home / ".gemini" / "antigravity-cli" / "brain",
        home / ".gemini" / "antigravity-ide" / "brain",
    ]


def _parse_iso_utc(raw: object) -> Optional[datetime]:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or len(text) > 64:
        return None
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


def _is_valid_conversation_id(raw: object) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    if not CONVERSATION_ID_RE.fullmatch(raw):
        return None
    if raw in (".", "..") or ".." in raw:
        return None
    return raw


def _open_verified_transcript(
    transcript_path: str,
    conversation_id: str,
    allowed_roots: Sequence[Path],
) -> Optional[int]:
    """Verifies `transcript_path` is strictly `<root>/<conversationId>/.system_generated/logs/transcript.jsonl`
    under an allowed root, with ZERO symlinks and current-UID ownership on every component,
    and returns an open read-only file descriptor (`O_NOFOLLOW`).
    """
    if not isinstance(transcript_path, str) or not transcript_path or "\x00" in transcript_path:
        return None
    if not os.path.isabs(transcript_path):
        return None

    candidate = Path(transcript_path)
    if ".." in candidate.parts:
        return None

    normalized_candidate = os.path.normpath(transcript_path)
    matched_root: Optional[Path] = None
    for root in allowed_roots:
        expected = root / conversation_id / ".system_generated" / "logs" / "transcript.jsonl"
        if normalized_candidate == os.path.normpath(str(expected)):
            matched_root = root
            break

    if matched_root is None:
        return None

    # Verify every directory component from matched_root down to logs is a real directory
    # (never a symlink) owned by the current user.
    uid = os.getuid()
    dir_chain = [
        matched_root,
        matched_root / conversation_id,
        matched_root / conversation_id / ".system_generated",
        matched_root / conversation_id / ".system_generated" / "logs",
    ]
    for dir_path in dir_chain:
        try:
            st = os.lstat(str(dir_path))
        except OSError:
            return None
        if not stat.S_ISDIR(st.st_mode):
            return None
        if st.st_uid != uid:
            return None

    final_file = dir_chain[-1] / "transcript.jsonl"
    try:
        fd = os.open(str(final_file), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None

    try:
        st_file = os.fstat(fd)
        if not stat.S_ISREG(st_file.st_mode) or st_file.st_uid != uid:
            os.close(fd)
            return None
    except OSError:
        os.close(fd)
        return None

    return fd


def _read_bounded_tail_lines(
    fd: int,
    max_tail_bytes: int = MAX_TAIL_BYTES,
) -> Optional[tuple]:
    try:
        st = os.fstat(fd)
        file_size = st.st_size
        if file_size <= 0:
            return None

        truncated_head = False
        if file_size > max_tail_bytes:
            os.lseek(fd, file_size - max_tail_bytes, os.SEEK_SET)
            truncated_head = True
            to_read = max_tail_bytes
        else:
            os.lseek(fd, 0, os.SEEK_SET)
            to_read = file_size

        chunks: List[bytes] = []
        remaining = to_read
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
    except OSError:
        return None

    if truncated_head:
        nl = raw.find(b"\n")
        if nl == -1:
            # Single trailing JSONL line exceeded MAX_TAIL_BYTES -> fail closed.
            return None
        raw = raw[nl + 1 :]

    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return None

    lines = [ln for ln in text.splitlines() if ln.strip()]
    return (lines, truncated_head) if lines else None


def _is_valid_step_index(value: object) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def extract_current_turn_marker(
    transcript_path: str,
    conversation_id: str,
    last_user_input: str,
    allowed_roots: Sequence[Path],
    now_utc: Optional[datetime] = None,
    max_tail_bytes: int = MAX_TAIL_BYTES,
) -> Optional[Dict[str, Any]]:
    """Reads bounded tail of the verified transcript and validates the current turn.

    Returns privacy-preserving metadata + normalized SHA-256 digests (`seconds`, `step_index`,
    `created_at`, `turn_binding`) — NEVER raw chat text — if and only if:
    - The very last record is a completed `PLANNER_RESPONSE` / `MODEL` / `DONE` with no tool calls,
    - Its `created_at` is fresh relative to `now_utc`,
    - Its final line strictly matches `[quiz-timer:<1..10800>]`,
    - The latest preceding `USER_INPUT` record is `USER_EXPLICIT` / `DONE` and matches `last_user_input`.
    """
    fd = _open_verified_transcript(transcript_path, conversation_id, allowed_roots)
    if fd is None:
        return None
    try:
        tail_result = _read_bounded_tail_lines(fd, max_tail_bytes=max_tail_bytes)
    finally:
        os.close(fd)

    if tail_result is None:
        return None
    lines, truncated_head = tail_result

    # Fail closed if transcript exceeded MAX_TAIL_BYTES: we cannot determine the exact
    # conversation turn count reliably, so repeated identical prompts/replies could alias
    # an older rendered turn.
    if truncated_head:
        return None

    # Parse and validate the VERY LAST step only (never search backwards for older markers).
    try:
        final_step = json.loads(lines[-1])
    except ValueError:
        return None
    if not isinstance(final_step, dict):
        return None

    if (
        final_step.get("type") != "PLANNER_RESPONSE"
        or final_step.get("source") != "MODEL"
        or final_step.get("status") != "DONE"
    ):
        return None

    # Final no-tool-call response must not carry tool_calls or truncated content.
    tool_calls = final_step.get("tool_calls")
    if tool_calls:
        return None

    truncated_fields = final_step.get("truncated_fields")
    if isinstance(truncated_fields, list) and "content" in truncated_fields:
        return None

    step_index = _is_valid_step_index(final_step.get("step_index"))
    if step_index is None:
        return None

    created_raw = final_step.get("created_at")
    created_dt = _parse_iso_utc(created_raw)
    if created_dt is None:
        return None

    ref_now = now_utc.astimezone(timezone.utc) if now_utc is not None else datetime.now(timezone.utc)
    age_seconds = (ref_now - created_dt).total_seconds()
    if age_seconds > MAX_FINAL_AGE_SECONDS or age_seconds < -MAX_FUTURE_SKEW_SECONDS:
        return None

    content = final_step.get("content")
    parsed_marker = split_body_and_marker(content)
    if parsed_marker is None:
        return None
    body_without_marker, seconds = parsed_marker

    # Verify the most recent USER_INPUT preceding this final step matches lastUserInput,
    # and count explicit user turns visible in the tail as a sound lower bound.
    expected_user = last_user_input.strip()
    if not expected_user:
        return None

    matched_user = False
    user_turn_count = 0
    seen_latest_user = False
    for raw_line in reversed(lines[:-1]):
        try:
            rec = json.loads(raw_line)
        except ValueError:
            if not seen_latest_user:
                return None
            continue
        if not isinstance(rec, dict):
            if not seen_latest_user:
                return None
            continue

        if rec.get("type") == "USER_INPUT":
            user_idx = _is_valid_step_index(rec.get("step_index"))
            extracted_user = extract_user_input_text(rec.get("content"))
            is_valid_explicit = (
                rec.get("source") == "USER_EXPLICIT"
                and rec.get("status") == "DONE"
                and user_idx is not None
                and user_idx < step_index
                and extracted_user is not None
            )
            if is_valid_explicit:
                user_turn_count += 1
            if not seen_latest_user:
                seen_latest_user = True
                if is_valid_explicit and extracted_user.strip() == expected_user:
                    matched_user = True
                else:
                    return None

    if not matched_user:
        return None

    turn_binding = {
        "step_index": step_index,
        "step_created_at": str(created_raw).strip(),
        "exact_user_turn_count": max(1, user_turn_count),
        "last_user_digest": text_digest(expected_user),
        "reply_full_digest": text_digest(content),
        "reply_body_digest": text_digest(body_without_marker) if body_without_marker.strip() else "",
    }

    return {
        "seconds": seconds,
        "step_index": step_index,
        "created_at": str(created_raw).strip(),
        "turn_binding": turn_binding,
    }


def handle_antigravity_stop_payload(
    payload: object,
    allowed_roots: Optional[Sequence[Path]] = None,
    runtime_dir: Optional[Path] = None,
    binary_path: Optional[Path] = None,
    headless: Optional[bool] = None,
    now_utc: Optional[datetime] = None,
    max_tail_bytes: int = MAX_TAIL_BYTES,
) -> dict:
    """Processes an Antigravity camelCase Stop payload by queueing a deferred pending start
    request (never launching the timer directly before UI render is verified) and immediately
    returning allow-stop JSON.
    """
    _ = (binary_path, headless)  # Retained for signature compatibility; observer launches timer.

    if not isinstance(payload, dict):
        return dict(ALLOW_RESPONSE)

    if payload.get("hookEventName") != "Stop":
        return dict(ALLOW_RESPONSE)

    if payload.get("fullyIdle") is not True:
        return dict(ALLOW_RESPONSE)

    if payload.get("terminationReason") != "NO_TOOL_CALL":
        return dict(ALLOW_RESPONSE)

    err_val = payload.get("error")
    if err_val is not None and err_val != "":
        return dict(ALLOW_RESPONSE)

    conversation_id = _is_valid_conversation_id(payload.get("conversationId"))
    if conversation_id is None:
        return dict(ALLOW_RESPONSE)

    last_user_input = payload.get("lastUserInput")
    if not isinstance(last_user_input, str) or not last_user_input.strip():
        return dict(ALLOW_RESPONSE)

    transcript_path = payload.get("transcriptPath")
    if not isinstance(transcript_path, str) or not transcript_path:
        return dict(ALLOW_RESPONSE)

    roots = list(allowed_roots) if allowed_roots is not None else official_brain_roots()

    extracted = extract_current_turn_marker(
        transcript_path=transcript_path,
        conversation_id=conversation_id,
        last_user_input=last_user_input,
        allowed_roots=roots,
        now_utc=now_utc,
        max_tail_bytes=max_tail_bytes,
    )
    if extracted is None:
        return dict(ALLOW_RESPONSE)

    dedupe_key = timer_control.make_scoped_dedupe_key(
        "agy_stop",
        conversation_id,
        f"step:{extracted['step_index']}",
        extracted["created_at"],
    )
    if dedupe_key is None:
        return dict(ALLOW_RESPONSE)

    try:
        timer_control.submit_pending_start(
            duration_seconds=extracted["seconds"],
            conversation_id=conversation_id,
            dedupe_key=dedupe_key,
            turn_binding=extracted["turn_binding"],
            source="antigravity_stop",
            title=timer_control.DEFAULT_TITLE,
            runtime_dir=runtime_dir,
            now_epoch=now_utc.timestamp() if now_utc is not None else None,
        )
    except Exception:
        # Never block normal Stop completion on local queue failures.
        pass

    return dict(ALLOW_RESPONSE)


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

    response = handle_antigravity_stop_payload(payload)
    sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
