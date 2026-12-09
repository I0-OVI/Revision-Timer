#!/usr/bin/env python3
"""Cross-platform tests for Windows templates, Windows path/binary resolution,
simultaneous schedule/duration single-instance edge behavior, and end-to-end
Python hooks + local stdio MCP integration (runs on both macOS and Windows CI).
"""

import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOOKS_DIR = PROJECT_ROOT / "hooks"
MCP_DIR = PROJECT_ROOT / "mcp"

if str(HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(HOOKS_DIR))
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

import quiz_timer_mcp  # noqa: E402
import timer_control  # noqa: E402


def _make_runtime_dir() -> Path:
    base = None if sys.platform == "win32" else "/tmp"
    d = Path(tempfile.mkdtemp(prefix="qt-win-", dir=base))
    if sys.platform != "win32":
        os.chmod(d, 0o700)
    return d


def _resolve_test_binary() -> Path:
    return timer_control.default_binary_path()


class TestWindowsTemplatesAndHelpers(unittest.TestCase):
    def test_windows_templates_are_valid_json(self) -> None:
        hooks_path = PROJECT_ROOT / "templates" / "windows" / "hooks.json"
        mcp_path = PROJECT_ROOT / "templates" / "windows" / "mcp_config.json"

        self.assertTrue(hooks_path.is_file(), f"Missing {hooks_path}")
        self.assertTrue(mcp_path.is_file(), f"Missing {mcp_path}")

        hooks_cfg = json.loads(hooks_path.read_text(encoding="utf-8"))
        self.assertIn("hooks", hooks_cfg)
        self.assertIn("SessionStart", hooks_cfg["hooks"])
        self.assertIn("Stop", hooks_cfg["hooks"])
        ss_cmd = hooks_cfg["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        st_cmd = hooks_cfg["hooks"]["Stop"][0]["hooks"][0]["command"]
        self.assertIn("session_start.py", ss_cmd)
        self.assertIn("stop_quiz_timer.py", st_cmd)
        self.assertIn('"', ss_cmd)
        self.assertIn('"', st_cmd)

        mcp_cfg = json.loads(mcp_path.read_text(encoding="utf-8"))
        self.assertIn("mcpServers", mcp_cfg)
        self.assertIn("quiz-timer", mcp_cfg["mcpServers"])
        args = mcp_cfg["mcpServers"]["quiz-timer"]["args"]
        self.assertTrue(any("quiz_timer_mcp.py" in a for a in args))

    def test_windows_docs_scripts_and_workflow_exist(self) -> None:
        required_files = [
            PROJECT_ROOT / "docs" / "WINDOWS.md",
            PROJECT_ROOT / "scripts" / "build_windows.ps1",
            PROJECT_ROOT / "scripts" / "demo_windows.ps1",
            PROJECT_ROOT / ".github" / "workflows" / "windows-release-test.yml",
            PROJECT_ROOT / "windows" / "QuizTimer.sln",
            PROJECT_ROOT / "windows" / "QuizTimer.Core" / "QuizTimer.Core.csproj",
            PROJECT_ROOT / "windows" / "QuizTimer.Win" / "QuizTimer.Win.csproj",
            PROJECT_ROOT / "windows" / "QuizTimer.Tests" / "QuizTimer.Tests.csproj",
        ]
        for path in required_files:
            with self.subTest(path=str(path)):
                self.assertTrue(path.is_file(), f"Missing expected Windows release file: {path}")

        wf_text = (
            PROJECT_ROOT / ".github" / "workflows" / "windows-release-test.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("contents: read", wf_text)
        self.assertIn("windows-latest", wf_text)
        self.assertIn("10.0.x", wf_text)
        self.assertIn("quiz-timer-win-x64", wf_text)
        self.assertIn("does NOT prove visual HUD rendering", wf_text)

    def test_windows_path_and_binary_resolution_logic(self) -> None:
        with mock.patch.object(timer_control, "IS_WINDOWS", True), mock.patch.dict(
            os.environ,
            {
                "QUIZ_TIMER_BIN": "C:\\Tools\\quiz-timer\\quiz-timer.exe",
                "LOCALAPPDATA": "C:\\Users\\Tester\\AppData\\Local",
            },
            clear=False,
        ):
            self.assertIsNone(timer_control.default_app_bundle_path())
            self.assertEqual(
                str(timer_control.default_binary_path()),
                "C:\\Tools\\quiz-timer\\quiz-timer.exe",
            )
            canonical = str(timer_control.canonical_runtime_dir())
            self.assertIn("QuizTimer", canonical)
            self.assertIn("runtime", canonical)

    def test_gui_visibility_failure_helper_truthfulness(self) -> None:
        # 1. Definitive not_visible fails truthfully in GUI mode
        res_nv = timer_control._gui_visibility_failure_result(
            {
                "state": "running",
                "visibility_state": "not_visible",
                "hud_visible": False,
                "error": "win32_window_not_visible",
            },
            use_headless=False,
        )
        self.assertIsNotNone(res_nv)
        assert res_nv is not None
        self.assertFalse(res_nv["ok"])
        self.assertEqual(res_nv["status"], "hud_not_visible")
        self.assertIn("win32_window_not_visible", res_nv["error"])

        # 2. Still pending after commit wait fails truthfully in GUI mode
        res_pend = timer_control._gui_visibility_failure_result(
            {
                "state": "running",
                "visibility_state": "pending",
                "hud_visible": False,
            },
            use_headless=False,
        )
        self.assertIsNotNone(res_pend)
        assert res_pend is not None
        self.assertFalse(res_pend["ok"])
        self.assertEqual(res_pend["status"], "hud_visibility_unconfirmed")

        # 3. Confirmed visible succeeds
        self.assertIsNone(
            timer_control._gui_visibility_failure_result(
                {"state": "running", "visibility_state": "visible", "hud_visible": True},
                use_headless=False,
            )
        )

        # 4. Scheduled (intentionally hidden) and headless and legacy payloads are never falsely rejected
        self.assertIsNone(
            timer_control._gui_visibility_failure_result(
                {"state": "scheduled", "visibility_state": "hidden", "hud_visible": False},
                use_headless=False,
            )
        )
        self.assertIsNone(
            timer_control._gui_visibility_failure_result(
                {"state": "running", "visibility_state": "not_visible", "hud_visible": False},
                use_headless=True,
            )
        )
        self.assertIsNone(
            timer_control._gui_visibility_failure_result(
                {"state": "running", "active": True},
                use_headless=False,
            )
        )


class TestSingleInstanceSimultaneousAndCrossPlatformIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.bin_path = _resolve_test_binary()
        self.assertTrue(
            timer_control._is_executable_binary(self.bin_path),
            f"Compiled native timer binary missing at {self.bin_path}",
        )
        self.runtime_dir = _make_runtime_dir()

    def tearDown(self) -> None:
        try:
            timer_control.cancel_timer(runtime_dir=self.runtime_dir, ack_timeout_seconds=1.0)
            time.sleep(0.08)
        except Exception:
            pass
        shutil.rmtree(self.runtime_dir, ignore_errors=True)

    def test_simultaneous_cold_start_duration_and_schedule_single_instance(self) -> None:
        barrier = threading.Barrier(6)

        def invoke(idx: int) -> dict:
            barrier.wait(timeout=5.0)
            if idx % 2 == 0:
                return timer_control.start_timer(
                    duration_seconds=30 + idx,
                    title=f"Start-{idx}",
                    runtime_dir=self.runtime_dir,
                    binary_path=self.bin_path,
                    headless=True,
                    ack_timeout_seconds=2.0,
                )
            return timer_control.schedule_timer(
                duration_seconds=40 + idx,
                delay_seconds=5,
                title=f"Sched-{idx}",
                runtime_dir=self.runtime_dir,
                binary_path=self.bin_path,
                headless=True,
                ack_timeout_seconds=2.0,
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(invoke, range(6)))

        for res in results:
            self.assertTrue(res["ok"], f"Concurrent caller failed: {res}")

        pids = {res["response"]["pid"] for res in results if isinstance(res.get("response"), dict)}
        self.assertEqual(len(pids), 1, f"Expected strictly one single-instance PID, got {pids}")

        st = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertIn(st["status"], ("running", "scheduled"))
        self.assertEqual(st["response"]["pid"], next(iter(pids)))
        self.assertEqual(st["response"]["generation"], 6)

    def test_schedule_overwrite_shorter_delay_then_cancel_edge(self) -> None:
        # 1. Schedule a long delay (10s), then overwrite immediately with 1s delay & 20s duration.
        s1 = timer_control.schedule_timer(
            duration_seconds=60,
            delay_seconds=10,
            runtime_dir=self.runtime_dir,
            binary_path=self.bin_path,
            headless=True,
            ack_timeout_seconds=1.5,
        )
        self.assertTrue(s1["ok"], s1)
        pid1 = s1["response"]["pid"]

        t0 = time.monotonic()
        s2 = timer_control.schedule_timer(
            duration_seconds=20,
            delay_seconds=1,
            runtime_dir=self.runtime_dir,
            binary_path=self.bin_path,
            headless=True,
            ack_timeout_seconds=1.5,
        )
        self.assertTrue(s2["ok"], s2)
        self.assertTrue(s2["replaced"])
        self.assertEqual(s2["response"]["pid"], pid1)

        # After ~1.35s, the overwritten 1s schedule must be running with full ~20s remaining.
        time.sleep(max(0.0, 1.35 - (time.monotonic() - t0)))
        st_run = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st_run["status"], "running")
        self.assertEqual(st_run["response"]["pid"], pid1)
        self.assertGreater(st_run["response"]["remaining_seconds"], 17.5)
        self.assertLessEqual(st_run["response"]["remaining_seconds"], 20.0)

        # Cancel and verify clean exit.
        c = timer_control.cancel_timer(runtime_dir=self.runtime_dir, ack_timeout_seconds=1.5)
        self.assertTrue(c["ok"], c)
        self.assertEqual(c["status"], "canceled")

        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            if timer_control.query_status(runtime_dir=self.runtime_dir)["status"] == "not_running":
                break
            time.sleep(0.03)
        self.assertEqual(
            timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
            "not_running",
        )

    def test_cross_platform_stop_hook_and_mcp_tool(self) -> None:
        env = os.environ.copy()
        env["QUIZ_TIMER_RUNTIME_DIR"] = str(self.runtime_dir)
        env["QUIZ_TIMER_HEADLESS"] = "1"
        env["QUIZ_TIMER_BIN"] = str(self.bin_path)

        # 1. SessionStart hook
        ss_proc = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "session_start.py")],
            input="{}",
            capture_output=True,
            text=True,
            timeout=8.0,
            env=env,
            check=False,
        )
        self.assertEqual(ss_proc.returncode, 0)
        ss_json = json.loads(ss_proc.stdout)
        self.assertEqual(ss_json["hookSpecificOutput"]["hookEventName"], "SessionStart")

        # 2. Stop hook starts timer + deduplicates replay
        stop_payload = {
            "hook_event_name": "Stop",
            "session_id": "cross-plat-sess",
            "turn_id": "cross-plat-turn-1",
            "last_assistant_message": "Quick 25-second quiz:\n1. 2 + 2 = ?\n[quiz-timer:25]",
        }
        st_proc = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "stop_quiz_timer.py")],
            input=json.dumps(stop_payload),
            capture_output=True,
            text=True,
            timeout=10.0,
            env=env,
            check=False,
        )
        self.assertEqual(st_proc.returncode, 0, st_proc.stderr)
        self.assertEqual(json.loads(st_proc.stdout), {})

        st1 = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st1["status"], "running")
        pid1 = st1["response"]["pid"]
        gen1 = st1["response"]["generation"]

        # Replay same turn -> must NOT replace or bump generation
        st_dup = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "stop_quiz_timer.py")],
            input=json.dumps(stop_payload),
            capture_output=True,
            text=True,
            timeout=10.0,
            env=env,
            check=False,
        )
        self.assertEqual(st_dup.returncode, 0)
        st_after_dup = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st_after_dup["response"]["pid"], pid1)
        self.assertEqual(st_after_dup["response"]["generation"], gen1)

        # 3. MCP server replaces countdown on the SAME PID using duration-only tool call
        server = quiz_timer_mcp.QuizTimerMCPServer(
            runtime_dir=self.runtime_dir,
            binary_path=self.bin_path,
            headless=True,
        )
        init_resp = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-11-25"},
            }
        )
        self.assertIsNotNone(init_resp)
        server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"})

        call_resp = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "start_quiz_timer",
                    "arguments": {"duration_seconds": 40},
                },
            }
        )
        self.assertIsNotNone(call_resp)
        assert call_resp is not None
        self.assertFalse(call_resp["result"]["isError"])
        body = json.loads(call_resp["result"]["content"][0]["text"])
        self.assertTrue(body["ok"])
        self.assertEqual(body["status"], "replaced")

        st2 = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st2["status"], "running")
        self.assertEqual(st2["response"]["pid"], pid1)
        self.assertEqual(st2["response"]["generation"], gen1 + 1)

    @unittest.skipUnless(sys.platform == "win32", "Windows standalone CLI test runs on Windows")
    def test_windows_standalone_exe_simultaneous_cli_callers(self) -> None:
        barrier = threading.Barrier(6)

        def call_exe(idx: int) -> dict:
            barrier.wait(timeout=5.0)
            argv = [
                str(self.bin_path),
                "--runtime-dir",
                str(self.runtime_dir),
                "--headless",
            ]
            if idx % 2 == 0:
                argv.extend(["--duration", str(20 + idx), "--title", f"WinCLI-{idx}"])
            else:
                argv.extend(["--schedule", str(30 + idx), "--delay", "5", "--title", f"WinSch-{idx}"])
            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=12.0,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr} stdout={proc.stdout}")
            return json.loads(proc.stdout)

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(call_exe, range(6)))

        self.assertTrue(all(r["ok"] for r in results))
        pids = {r["response"]["pid"] for r in results}
        self.assertEqual(len(pids), 1, f"Expected strictly one Windows host PID, got {pids}")

        st = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st["response"]["generation"], 6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
