#!/usr/bin/env python3
"""Tests for local LSUIElement Quiz Timer.app bundle, stay-alive desktop IPC listener mode,
separated visibility diagnostics, explicit errors without bare GUI fake-launch, and
backward compatibility with already-running legacy instances.
"""

import fcntl
import json
import os
import plistlib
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
BIN_PATH = PROJECT_ROOT / "bin" / "quiz-timer"
APP_BUNDLE = PROJECT_ROOT / "bin" / "Quiz Timer.app"

if str(HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(HOOKS_DIR))

import timer_control  # noqa: E402


def _make_runtime_dir() -> Path:
    d = Path(tempfile.mkdtemp(prefix="qt-app-", dir="/tmp"))
    os.chmod(d, 0o700)
    return d


class TestAppBundleAndVisibilityDiagnostics(unittest.TestCase):
    def setUp(self) -> None:
        self.assertTrue(
            BIN_PATH.is_file() and os.access(BIN_PATH, os.X_OK),
            f"Compiled binary missing at {BIN_PATH}",
        )
        self.runtime_dir = _make_runtime_dir()

    def tearDown(self) -> None:
        try:
            timer_control.quit_timer(runtime_dir=self.runtime_dir, ack_timeout_seconds=0.8)
            time.sleep(0.05)
        except Exception:
            pass
        shutil.rmtree(self.runtime_dir, ignore_errors=True)

    def test_app_bundle_structure_and_lsuielement_plist(self) -> None:
        self.assertTrue(APP_BUNDLE.is_dir(), f"Missing app bundle at {APP_BUNDLE}")
        plist_path = APP_BUNDLE / "Contents" / "Info.plist"
        exec_path = APP_BUNDLE / "Contents" / "MacOS" / "quiz-timer"
        self.assertTrue(plist_path.is_file())
        self.assertTrue(exec_path.is_file() and os.access(exec_path, os.X_OK))

        with plist_path.open("rb") as f:
            plist = plistlib.load(f)
        self.assertIs(plist.get("LSUIElement"), True)
        self.assertEqual(plist.get("CFBundleExecutable"), "quiz-timer")
        self.assertEqual(plist.get("CFBundleIdentifier"), "local.quiz-timer.hud")
        self.assertEqual(plist.get("CFBundlePackageType"), "APPL")
        self.assertEqual(plist.get("CFBundleName"), "Quiz Timer")

    def test_listen_mode_stay_alive_ipc_lifecycle_and_no_stale_replay(self) -> None:
        # Pre-populate a stale finished command/status before listener opens:
        # desktop listener must seed lastAckedSeq and stay idle without replaying it.
        timer_control._atomic_write_json(
            self.runtime_dir / "command.json",
            {
                "seq": 7,
                "action": "start",
                "duration_seconds": 30,
                "title": "Stale Command",
                "created_at": time.time() - 60,
            },
        )
        timer_control._atomic_write_json(
            self.runtime_dir / "status.json",
            {"pid": 99999, "state": "finished", "ack_seq": 7},
        )

        listener = subprocess.Popen(
            [
                str(BIN_PATH),
                "--listen",
                "--headless",
                "--runtime-dir",
                str(self.runtime_dir),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.monotonic() + 2.0
            st_init = None
            while time.monotonic() < deadline:
                st = timer_control.query_status(runtime_dir=self.runtime_dir)
                if (
                    st["status"] == "idle"
                    and isinstance(st.get("response"), dict)
                    and st["response"].get("state") == "idle"
                ):
                    st_init = st
                    break
                time.sleep(0.02)
            self.assertIsNotNone(st_init, "Listener failed to reach idle state")
            assert st_init is not None
            pid = st_init["response"]["pid"]
            self.assertEqual(pid, listener.pid)
            self.assertTrue(st_init["response"]["listen_mode"])
            self.assertFalse(st_init["response"]["active"])
            self.assertFalse(st_init["response"]["scheduled"])
            self.assertEqual(st_init["response"]["ack_seq"], 7)

            # 1. Schedule on idle listener -> replaced=False, same PID, runs to finished, stays alive!
            sch = timer_control.schedule_timer(
                duration_seconds=1,
                delay_seconds=1,
                runtime_dir=self.runtime_dir,
                binary_path=BIN_PATH,
                headless=True,
            )
            self.assertTrue(sch["ok"], sch)
            self.assertEqual(sch["status"], "scheduled")
            self.assertFalse(sch["replaced"])
            self.assertEqual(sch["response"]["pid"], pid)

            # Wait for 1s delay + 1s duration to finish; listener must stay alive in idle!
            finish_deadline = time.monotonic() + 3.5
            st_finished = None
            while time.monotonic() < finish_deadline:
                st = timer_control.query_status(runtime_dir=self.runtime_dir)
                if st["status"] == "idle" and st["response"].get("state") == "finished":
                    st_finished = st
                    break
                time.sleep(0.05)
            self.assertIsNotNone(st_finished, "Listener did not return to idle/finished state")
            assert st_finished is not None
            self.assertEqual(st_finished["response"]["pid"], pid)
            self.assertTrue(timer_control.is_gui_lock_held(self.runtime_dir / "gui.lock"))

            # 2. Immediate start on idle listener -> status=="started" (not replaced), same PID!
            st_start = timer_control.start_timer(
                duration_seconds=20,
                runtime_dir=self.runtime_dir,
                binary_path=BIN_PATH,
                headless=True,
            )
            self.assertTrue(st_start["ok"], st_start)
            self.assertEqual(st_start["status"], "started")
            self.assertEqual(st_start["response"]["pid"], pid)
            self.assertEqual(st_start["response"]["visibility_state"], "headless")
            self.assertFalse(st_start["response"]["hud_visible"])

            # 3. Cancel active timer -> listener cancels countdown and stays alive in idle!
            c_res = timer_control.cancel_timer(runtime_dir=self.runtime_dir)
            self.assertTrue(c_res["ok"], c_res)
            self.assertEqual(c_res["status"], "canceled")
            st_after_cancel = timer_control.query_status(runtime_dir=self.runtime_dir)
            self.assertEqual(st_after_cancel["status"], "idle")
            self.assertEqual(st_after_cancel["response"]["state"], "canceled")
            self.assertEqual(st_after_cancel["response"]["pid"], pid)

            # 4. Quit stops listener cleanly and releases gui.lock; last_status preserved.
            q_res = timer_control.quit_timer(runtime_dir=self.runtime_dir)
            self.assertTrue(q_res["ok"], q_res)
            self.assertEqual(q_res["status"], "stopped")
            self.assertFalse(timer_control.is_gui_lock_held(self.runtime_dir / "gui.lock"))
            st_final = timer_control.query_status(runtime_dir=self.runtime_dir)
            self.assertEqual(st_final["status"], "not_running")
            self.assertIn("last_status", st_final)
            self.assertEqual(st_final["last_status"]["pid"], pid)
            listener.wait(timeout=2.0)
        finally:
            if listener.poll() is None:
                listener.terminate()
                listener.wait(timeout=2.0)
            if listener.stderr is not None:
                listener.stderr.close()

    def test_both_initiation_paths_fail_explicitly_without_bare_gui_fallback(self) -> None:
        # When Launch Services fails in a sandboxed environment, NEITHER start nor schedule
        # may fall back to bare GUI fake-launch; both return `gui_app_not_running` with error.
        with mock.patch.object(
            timer_control,
            "_launch_app_bundle_via_launch_services",
            return_value=(False, "kLSNoExecutableErr (sandbox blocked)"),
        ):
            res_start = timer_control._start_timer_locked(
                duration_seconds=20,
                title="Timed Practice",
                dedupe_key=None,
                resolved_runtime=self.runtime_dir,
                resolved_binary=BIN_PATH,
                use_headless=False,
                ack_timeout_seconds=0.5,
                app_bundle_path=APP_BUNDLE,
            )
            self.assertFalse(res_start["ok"])
            self.assertEqual(res_start["status"], "gui_app_not_running")
            self.assertIn("Quiz Timer.app", res_start["error"])
            self.assertIn("sandbox blocked", res_start["launch_error"])
            self.assertFalse(timer_control.is_gui_lock_held(self.runtime_dir / "gui.lock"))

            res_sched = timer_control._schedule_timer_locked(
                duration_seconds=20,
                delay_seconds=10,
                title="Timed Practice",
                dedupe_key=None,
                resolved_runtime=self.runtime_dir,
                resolved_binary=BIN_PATH,
                use_headless=False,
                ack_timeout_seconds=0.5,
                app_bundle_path=APP_BUNDLE,
            )
            self.assertFalse(res_sched["ok"])
            self.assertEqual(res_sched["status"], "gui_app_not_running")
            self.assertIn("Quiz Timer.app", res_sched["error"])
            self.assertFalse(timer_control.is_gui_lock_held(self.runtime_dir / "gui.lock"))

        # Missing app bundle reports explicit app_bundle_missing on both paths
        missing_bundle = self.runtime_dir / "Missing.app"
        res_missing = timer_control._schedule_timer_locked(
            duration_seconds=20,
            delay_seconds=5,
            title="Timed Practice",
            dedupe_key=None,
            resolved_runtime=self.runtime_dir,
            resolved_binary=BIN_PATH,
            use_headless=False,
            ack_timeout_seconds=0.5,
            app_bundle_path=missing_bundle,
        )
        self.assertFalse(res_missing["ok"])
        self.assertEqual(res_missing["status"], "app_bundle_missing")

    def test_window_server_unavailable_reported_explicitly_on_both_paths(self) -> None:
        # Simulate an active instance responding with window_server_unavailable
        lock_fd = os.open(
            str(self.runtime_dir / "gui.lock"),
            os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
            0o600,
        )
        stop_evt = threading.Event()

        def responder() -> None:
            last_seq = 0
            while not stop_evt.is_set():
                cmd = timer_control._read_json_file(self.runtime_dir / "command.json")
                if cmd and isinstance(cmd.get("seq"), int) and cmd["seq"] > last_seq:
                    last_seq = cmd["seq"]
                    timer_control._atomic_write_json(
                        self.runtime_dir / "status.json",
                        {
                            "pid": os.getpid(),
                            "state": "window_server_unavailable",
                            "ack_seq": last_seq,
                            "active": False,
                            "scheduled": False,
                            "hud_visible": False,
                            "visibility_state": "window_server_unavailable",
                            "window_server_available": False,
                            "error": "WindowServer session unavailable (no_window_server_session)",
                        },
                    )
                time.sleep(0.01)

        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            th = threading.Thread(target=responder, daemon=True)
            th.start()

            res_start = timer_control._start_timer_locked(
                duration_seconds=15,
                title="Timed Practice",
                dedupe_key=None,
                resolved_runtime=self.runtime_dir,
                resolved_binary=BIN_PATH,
                use_headless=False,
                ack_timeout_seconds=0.8,
                app_bundle_path=APP_BUNDLE,
            )
            self.assertFalse(res_start["ok"])
            self.assertEqual(res_start["status"], "window_server_unavailable")
            self.assertIn("no_window_server_session", res_start["error"])

            res_sched = timer_control._schedule_timer_locked(
                duration_seconds=15,
                delay_seconds=5,
                title="Timed Practice",
                dedupe_key=None,
                resolved_runtime=self.runtime_dir,
                resolved_binary=BIN_PATH,
                use_headless=False,
                ack_timeout_seconds=0.8,
                app_bundle_path=APP_BUNDLE,
            )
            self.assertFalse(res_sched["ok"])
            self.assertEqual(res_sched["status"], "window_server_unavailable")

            q_st = timer_control.query_status(runtime_dir=self.runtime_dir)
            self.assertFalse(q_st["ok"])
            self.assertEqual(q_st["status"], "window_server_unavailable")
        finally:
            stop_evt.set()
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)

    def test_backward_compatibility_with_legacy_running_instance(self) -> None:
        # Simulate an older running quiz-timer holding gui.lock whose status.json has NO
        # `window_server_available`, `hud_visible`, `visibility_state`, or `visibility` fields.
        lock_fd = os.open(
            str(self.runtime_dir / "gui.lock"),
            os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
            0o600,
        )
        stop_evt = threading.Event()

        def legacy_responder() -> None:
            last_seq = 0
            gen = 1
            timer_control._atomic_write_json(
                self.runtime_dir / "status.json",
                {
                    "pid": 42424,
                    "state": "running",
                    "ack_seq": 0,
                    "generation": gen,
                    "active": True,
                    "scheduled": False,
                    "title": "Timed Practice",
                    "total_seconds": 60,
                    "remaining_seconds": 55,
                    "delay_remaining_seconds": 0,
                    "display_seconds": 55,
                    "formatted_time": "00:55",
                    "updated_at": time.time(),
                },
            )
            while not stop_evt.is_set():
                cmd = timer_control._read_json_file(self.runtime_dir / "command.json")
                if cmd and isinstance(cmd.get("seq"), int) and cmd["seq"] > last_seq:
                    last_seq = cmd["seq"]
                    gen += 1
                    action = cmd.get("action")
                    secs = cmd.get("duration_seconds", 20)
                    state = "scheduled" if action == "schedule" else "running"
                    timer_control._atomic_write_json(
                        self.runtime_dir / "status.json",
                        {
                            "pid": 42424,
                            "state": state,
                            "ack_seq": last_seq,
                            "generation": gen,
                            "active": state == "running",
                            "scheduled": state == "scheduled",
                            "title": cmd.get("title", "Timed Practice"),
                            "total_seconds": secs,
                            "remaining_seconds": secs,
                            "delay_remaining_seconds": cmd.get("delay_seconds", 0)
                            if state == "scheduled"
                            else 0,
                            "display_seconds": secs,
                            "formatted_time": "00:20",
                            "updated_at": time.time(),
                        },
                    )
                time.sleep(0.01)

        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            th = threading.Thread(target=legacy_responder, daemon=True)
            th.start()
            time.sleep(0.05)

            res_start = timer_control._start_timer_locked(
                duration_seconds=20,
                title="Legacy Compat",
                dedupe_key=None,
                resolved_runtime=self.runtime_dir,
                resolved_binary=BIN_PATH,
                use_headless=False,
                ack_timeout_seconds=0.8,
                app_bundle_path=APP_BUNDLE,
            )
            self.assertTrue(res_start["ok"], res_start)
            self.assertEqual(res_start["status"], "replaced")
            self.assertEqual(res_start["response"]["pid"], 42424)

            res_sched = timer_control._schedule_timer_locked(
                duration_seconds=30,
                delay_seconds=5,
                title="Legacy Schedule",
                dedupe_key=None,
                resolved_runtime=self.runtime_dir,
                resolved_binary=BIN_PATH,
                use_headless=False,
                ack_timeout_seconds=0.8,
                app_bundle_path=APP_BUNDLE,
            )
            self.assertTrue(res_sched["ok"], res_sched)
            self.assertEqual(res_sched["status"], "scheduled")
            self.assertTrue(res_sched["replaced"])
        finally:
            stop_evt.set()
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)


if __name__ == "__main__":
    unittest.main(verbosity=2)
