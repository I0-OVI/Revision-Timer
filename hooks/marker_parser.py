#!/usr/bin/env python3
"""Shared strict final-line `[quiz-timer:<seconds>]` marker parser and text normalizer.

Reused by Codex/ChatGPT Work Stop hook, Gemini/Antigravity Stop hook, and parity-tested
against Swift `ObserverCore.TextNormalizer` so rendered UI matching never stores raw chat text.
"""

import hashlib
import re
from typing import Optional, Tuple

MIN_DURATION_SECONDS = 1
MAX_DURATION_SECONDS = 10_800

MARKER_RE = re.compile(r"^\[quiz-timer:([1-9][0-9]{0,5})\]$")
OPEN_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
CLOSE_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")

_STRIP_MARKDOWN_CHARS = frozenset("*_`#~")
_WS_CHARS = frozenset(" \t\n\r\u00a0\u3000\u000b\u000c")


def _is_closing_fence(line: str, fence_char: str, fence_len: int) -> bool:
    m = CLOSE_FENCE_RE.match(line)
    if not m:
        return False
    seq = m.group(1)
    return seq[0] == fence_char and len(seq) >= fence_len


def split_body_and_marker(message: object) -> Optional[Tuple[str, int]]:
    """Parses final unindented `[quiz-timer:<seconds>]` and returns `(body_without_marker, seconds)`."""
    if not isinstance(message, str) or not message:
        return None

    raw_lines = message.splitlines()
    # Ignore trailing blank lines only; never strip leading indentation of non-empty lines.
    while raw_lines and raw_lines[-1].strip(" \t\r") == "":
        raw_lines.pop()
    if not raw_lines:
        return None

    in_fence = False
    fence_char = ""
    fence_len = 0
    for line in raw_lines[:-1]:
        clean_line = line.rstrip("\r")
        if not in_fence:
            m_open = OPEN_FENCE_RE.match(clean_line)
            if m_open:
                seq = m_open.group(1)
                info = m_open.group(2)
                # Backtick fence info strings cannot contain backticks in CommonMark.
                if seq[0] == "`" and "`" in info:
                    continue
                in_fence = True
                fence_char = seq[0]
                fence_len = len(seq)
        else:
            if _is_closing_fence(clean_line, fence_char, fence_len):
                in_fence = False
                fence_char = ""
                fence_len = 0

    if in_fence:
        return None

    final_line = raw_lines[-1].rstrip(" \t\r")
    match = MARKER_RE.fullmatch(final_line)
    if not match:
        return None

    seconds = int(match.group(1))
    if seconds < MIN_DURATION_SECONDS or seconds > MAX_DURATION_SECONDS:
        return None

    body_lines = [ln.rstrip("\r") for ln in raw_lines[:-1]]
    while body_lines and body_lines[-1].strip(" \t") == "":
        body_lines.pop()
    return ("\n".join(body_lines), seconds)


def parse_final_line_marker(message: object) -> Optional[int]:
    """Strictly parses `[quiz-timer:<seconds>]` from the final unindented standalone line."""
    parsed = split_body_and_marker(message)
    return parsed[1] if parsed is not None else None


def normalize_for_match(text: str) -> str:
    """Deterministic cross-language normalizer matching Swift `TextNormalizer.normalize`.

    - Normalizes CRLF/CR to LF.
    - Strips raw inline Markdown punctuation (`*`, `_`, `` ` ``, `#`, `~`) that disappears
      when HTML/AX renders formatted text.
    - Collapses runs of whitespace (ASCII space/tab/newline, NBSP, fullwidth space) to one space.
    - Lowercases ASCII A-Z while preserving CJK and all other characters verbatim.
    """
    out = []
    in_ws = True  # trims leading whitespace automatically
    for ch in text:
        if ch in _STRIP_MARKDOWN_CHARS:
            continue
        if ch in _WS_CHARS:
            if not in_ws:
                out.append(" ")
                in_ws = True
            continue
        if "A" <= ch <= "Z":
            out.append(chr(ord(ch) + 32))
        else:
            out.append(ch)
        in_ws = False
    if out and out[-1] == " ":
        out.pop()
    return "".join(out)


def text_digest(text: str) -> str:
    """Returns lowercase hex SHA-256 of `normalize_for_match(text)` (never stores raw chat text)."""
    normalized = normalize_for_match(text)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()
