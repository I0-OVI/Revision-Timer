#!/usr/bin/env python3
"""Minimal local-only stdio MCP server for quiz-timer (zero third-party deps, zero network).

Exposes a single tool:
  start_quiz_timer(duration_seconds, request_id)
which delegates to the shared `hooks/timer_control.py` controller with fixed title `Timed Practice`,
bounded integer duration `1..10800`, and stable `request_id` deduplication.

Transport: standard MCP newline-delimited JSON-RPC 2.0 over stdin/stdout.
Supported protocol versions: 2025-11-25 (preferred), 2025-06-18, 2025-03-26, 2024-11-05.
"""

import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_HOOKS_DIR = str(_PROJECT_ROOT / "hooks")
if _HOOKS_DIR not in sys.path:
    sys.path.insert(0, _HOOKS_DIR)

import timer_control  # noqa: E402

SERVER_NAME = "quiz-timer-mcp"
SERVER_VERSION = "0.1.0"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0]
MAX_LINE_BYTES = 1024 * 1024  # 1 MiB safety cap per JSON-RPC message

START_QUIZ_TIMER_TOOL: Dict[str, Any] = {
    "name": "start_quiz_timer",
    "description": (
        "Explicit manual entrypoint to start the local floating countdown timer (macOS / Windows, "
        "fixed title: Timed Practice). Call ONLY when the user explicitly confirms 'start'/'开始' "
        "after all quiz questions (without answers) are already visible. Do NOT call automatically "
        "during the quiz-issuing turn, and do NOT call if a post-response Stop adapter is already "
        "active. Only duration_seconds is required; optional request_id provides backward-compatible "
        "caller idempotency."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "duration_seconds": {
                "type": "integer",
                "minimum": timer_control.MIN_DURATION_SECONDS,
                "maximum": timer_control.MAX_DURATION_SECONDS,
                "description": (
                    f"Countdown duration in whole seconds "
                    f"({timer_control.MIN_DURATION_SECONDS} to {timer_control.MAX_DURATION_SECONDS})."
                ),
            },
            "request_id": {
                "type": "string",
                "minLength": 1,
                "maxLength": timer_control.MAX_ID_LENGTH,
                "description": (
                    "Optional backward-compatible stable identifier for caller-side idempotency. "
                    "Omit for a standard explicit manual start."
                ),
            },
        },
        "required": ["duration_seconds"],
        "additionalProperties": False,
    },
}


def _jsonrpc_result(req_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": code, "message": message},
    }


def _tool_result(payload: Dict[str, Any], is_error: bool = False) -> Dict[str, Any]:
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps(payload, ensure_ascii=False),
            }
        ],
        "isError": is_error,
    }


class QuizTimerMCPServer:
    def __init__(
        self,
        runtime_dir: Optional[Path] = None,
        binary_path: Optional[Path] = None,
        headless: Optional[bool] = None,
    ) -> None:
        self.runtime_dir = runtime_dir
        self.binary_path = binary_path
        self.headless = headless
        self._initialize_responded = False
        self.initialized = False

    def handle_message(self, message: object) -> Optional[Dict[str, Any]]:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _jsonrpc_error(None, -32600, "Invalid JSON-RPC 2.0 request")

        method = message.get("method")
        has_id = "id" in message
        req_id = message.get("id")
        params = message.get("params")

        if not isinstance(method, str) or not method:
            return _jsonrpc_error(req_id if has_id else None, -32600, "Missing method")

        # Notifications (no id): never send a response.
        if not has_id:
            if method == "notifications/initialized" and self._initialize_responded:
                self.initialized = True
            return None

        if method == "initialize":
            return self._handle_initialize(req_id, params)

        if method == "ping":
            return _jsonrpc_result(req_id, {})

        if method == "tools/list":
            return _jsonrpc_result(req_id, {"tools": [START_QUIZ_TIMER_TOOL]})

        if method == "tools/call":
            if not self.initialized:
                return _jsonrpc_error(
                    req_id,
                    -32002,
                    "Server not initialized: complete initialize and notifications/initialized handshake before calling tools",
                )
            return self._handle_tools_call(req_id, params)

        return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")

    def _handle_initialize(self, req_id: Any, params: object) -> Dict[str, Any]:
        requested = None
        if isinstance(params, dict):
            raw_ver = params.get("protocolVersion")
            if isinstance(raw_ver, str):
                requested = raw_ver

        if requested in SUPPORTED_PROTOCOL_VERSIONS:
            negotiated = requested
        else:
            negotiated = DEFAULT_PROTOCOL_VERSION

        self._initialize_responded = True
        return _jsonrpc_result(
            req_id,
            {
                "protocolVersion": negotiated,
                "capabilities": {
                    "tools": {"listChanged": False},
                },
                "serverInfo": {
                    "name": SERVER_NAME,
                    "version": SERVER_VERSION,
                },
            },
        )

    def _handle_tools_call(self, req_id: Any, params: object) -> Dict[str, Any]:
        if not isinstance(params, dict):
            return _jsonrpc_error(req_id, -32602, "params must be an object")

        tool_name = params.get("name")
        if tool_name != "start_quiz_timer":
            return _jsonrpc_error(req_id, -32602, f"Unknown tool: {tool_name}")

        arguments = params.get("arguments")
        if not isinstance(arguments, dict):
            return _jsonrpc_result(
                req_id,
                _tool_result(
                    {"ok": False, "error": "arguments must be an object"},
                    is_error=True,
                ),
            )

        allowed_keys = {"duration_seconds", "request_id"}
        extra_keys = sorted(set(arguments.keys()) - allowed_keys)
        if extra_keys:
            return _jsonrpc_result(
                req_id,
                _tool_result(
                    {"ok": False, "error": f"Unexpected arguments: {', '.join(extra_keys)}"},
                    is_error=True,
                ),
            )

        duration = arguments.get("duration_seconds")
        if (
            isinstance(duration, bool)
            or not isinstance(duration, int)
            or duration < timer_control.MIN_DURATION_SECONDS
            or duration > timer_control.MAX_DURATION_SECONDS
        ):
            return _jsonrpc_result(
                req_id,
                _tool_result(
                    {
                        "ok": False,
                        "error": (
                            f"duration_seconds must be an integer between "
                            f"{timer_control.MIN_DURATION_SECONDS} and "
                            f"{timer_control.MAX_DURATION_SECONDS}"
                        ),
                    },
                    is_error=True,
                ),
            )

        request_id: Optional[str] = None
        dedupe_key: Optional[str] = None
        if "request_id" in arguments and arguments["request_id"] is not None:
            request_id = timer_control.validate_identifier(arguments.get("request_id"))
            if request_id is None:
                return _jsonrpc_result(
                    req_id,
                    _tool_result(
                        {
                            "ok": False,
                            "error": (
                                f"request_id must be a non-empty string (max "
                                f"{timer_control.MAX_ID_LENGTH} chars, no NUL)"
                            ),
                        },
                        is_error=True,
                    ),
                )
            dedupe_key = timer_control.make_scoped_dedupe_key("mcp", request_id)
            if dedupe_key is None:
                return _jsonrpc_result(
                    req_id,
                    _tool_result({"ok": False, "error": "Invalid request_id"}, is_error=True),
                )

        try:
            ctrl_res = timer_control.start_timer(
                duration_seconds=duration,
                title=timer_control.DEFAULT_TITLE,
                dedupe_key=dedupe_key,
                runtime_dir=self.runtime_dir,
                binary_path=self.binary_path,
                headless=self.headless,
            )
        except Exception as exc:
            return _jsonrpc_result(
                req_id,
                _tool_result({"ok": False, "error": str(exc)}, is_error=True),
            )

        if not ctrl_res.get("ok"):
            return _jsonrpc_result(
                req_id,
                _tool_result(
                    {
                        "ok": False,
                        "status": ctrl_res.get("status", "failed"),
                        "error": ctrl_res.get("error", "Failed to start quiz timer"),
                    },
                    is_error=True,
                ),
            )

        status = ctrl_res.get("status")
        resp_info = ctrl_res.get("response") if isinstance(ctrl_res.get("response"), dict) else {}
        summary: Dict[str, Any] = {
            "ok": True,
            "status": status,
            "duration_seconds": duration,
            "title": timer_control.DEFAULT_TITLE,
        }
        if request_id is not None:
            summary["request_id"] = request_id
        if "generation" in resp_info:
            summary["generation"] = resp_info["generation"]
        if "formatted_time" in resp_info:
            summary["formatted_time"] = resp_info["formatted_time"]
        if "hud_visible" in resp_info:
            summary["hud_visible"] = resp_info["hud_visible"]
        if "visibility_state" in resp_info:
            summary["visibility_state"] = resp_info["visibility_state"]

        return _jsonrpc_result(req_id, _tool_result(summary, is_error=False))

    def serve_stdio(self) -> int:
        while True:
            raw_bytes = sys.stdin.buffer.readline(MAX_LINE_BYTES + 1)
            if not raw_bytes:
                break
            if len(raw_bytes) > MAX_LINE_BYTES:
                # Drain remainder of oversized line so framing stays synchronized.
                if not raw_bytes.endswith(b"\n"):
                    while True:
                        rest = sys.stdin.buffer.readline(65536)
                        if not rest or rest.endswith(b"\n"):
                            break
                err = _jsonrpc_error(None, -32600, "Message exceeds maximum allowed size")
                self._write_response(err)
                continue

            if not raw_bytes.strip():
                continue

            try:
                parsed = json.loads(raw_bytes.decode("utf-8"))
            except Exception:
                self._write_response(_jsonrpc_error(None, -32700, "Parse error"))
                continue

            resp = self.handle_message(parsed)
            if resp is not None:
                self._write_response(resp)
        return 0

    @staticmethod
    def _write_response(payload: Dict[str, Any]) -> None:
        line = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        sys.stdout.write(line)
        sys.stdout.flush()


def main() -> int:
    server = QuizTimerMCPServer()
    return server.serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
