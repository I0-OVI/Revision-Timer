#!/usr/bin/env python3
"""Automated tests for fixed-delay `--schedule` countdown mode in the single Swift instance.

Verifies:
- Fast non-blocking return (`status == "scheduled"`, zero shell sleep).
- Default 5-second delay: remains `scheduled` (not counting down) before 5s, then transitions
  to `running` starting from the FULL original duration.
- 10-second delay option (`--delay 10`) and invalid delay/duration rejection.
- Single-instance PID reuse across `active -> scheduled`, `scheduled -> scheduled`,
  and `scheduled -> active`.
- Canceling a pending scheduled timer prevents it from ever starting.
- Auto-finish & clean lock release after delay + full duration elapses.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOOKS_DIR = PROJECT_ROOT / "hooks"
CONTROL_SCRIPT = HOOKS_DIR / "timer_control.py"
BIN_PATH = PROJECT_ROOT / "bin" / "quiz-timer"

if str(HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(HOOKS_DIR))

import timer_control  # noqa: E402


def _make_runtime_dir() -> Path:
    d = Path(tempfile.mkdtemp(prefix="qt-sch-", dir="/tmp"))
    os.chmod(d, 0o700)
    return d


class TestFixedDelayScheduleMode(unittest.TestCase):
    def setUp(self) -> None:
        self.assertTrue(
            BIN_PATH.is_file() and os.access(BIN_PATH, os.X_OK),
            f"Compiled binary missing at {BIN_PATH}",
        )
        self.runtime_dir = _make_runtime_dir()

    def tearDown(self) -> None:
        try:
            timer_control.cancel_timer(runtime_dir=self.runtime_dir, ack_timeout_seconds=0.5)
            time.sleep(0.05)
        except Exception:
            pass
        shutil.rmtree(self.runtime_dir, ignore_errors=True)

    def _run_control(self, *args: str) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env["QUIZ_TIMER_HEADLESS"] = "1"
        return subprocess.run(
            [
                sys.executable,
                str(CONTROL_SCRIPT),
                *args,
                "--runtime-dir",
                str(self.runtime_dir),
                "--headless",
            ],
            capture_output=True,
            text=True,
            timeout=5.0,
            env=env,
            check=False,
        )

    def test_schedule_explicit_5s_returns_fast_waits_then_starts_full_duration(self) -> None:
        t0 = time.monotonic()
        proc = self._run_control("--schedule", "20", "--delay", "5")
        elapsed = time.monotonic() - t0

        self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}")
        self.assertLess(elapsed, 1.5, "--schedule must return immediately without blocking")
        out = json.loads(proc.stdout)
        self.assertTrue(out["ok"])
        self.assertEqual(out["status"], "scheduled")
        self.assertEqual(out["duration_seconds"], 20)
        self.assertEqual(out["delay_seconds"], 5)
        pid = out["response"]["pid"]

        # At ~1.5s and ~3.8s: MUST still be scheduled and NOT counting down
        time.sleep(1.5)
        st_early = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st_early["status"], "scheduled")
        self.assertFalse(st_early["response"]["active"])
        self.assertTrue(st_early["response"]["scheduled"])
        self.assertEqual(st_early["response"]["pid"], pid)
        self.assertAlmostEqual(st_early["response"]["remaining_seconds"], 20.0, delta=0.05)
        self.assertGreater(st_early["response"]["delay_remaining_seconds"], 2.0)

        time.sleep(2.3)  # ~3.8s elapsed
        st_mid = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st_mid["status"], "scheduled")
        self.assertFalse(st_mid["response"]["active"])
        self.assertAlmostEqual(st_mid["response"]["remaining_seconds"], 20.0, delta=0.05)

        # Wait until just after 5.0s (~5.45s total): transitions to running with FULL 20s duration!
        remaining_to_start = max(0.0, 5.45 - (time.monotonic() - t0))
        time.sleep(remaining_to_start)
        st_running = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st_running["status"], "running")
        self.assertTrue(st_running["response"]["active"])
        self.assertFalse(st_running["response"]["scheduled"])
        self.assertEqual(st_running["response"]["pid"], pid)
        self.assertGreater(
            st_running["response"]["remaining_seconds"],
            18.5,
            "Timer must start from full original 20s duration once 5s delay finishes",
        )
        self.assertLessEqual(st_running["response"]["remaining_seconds"], 20.0)

    def test_schedule_default_10s_explicit_10s_and_validation(self) -> None:
        self.assertEqual(timer_control.DEFAULT_DELAY_SECONDS, 10)

        # Invalid delays & durations rejected cleanly
        for bad_args, expected_status in (
            (("--schedule", "20", "--delay", "0"), "invalid_delay"),
            (("--schedule", "20", "--delay", "61"), "invalid_delay"),
            (("--schedule", "20", "--delay", "-3"), "invalid_delay"),
            (("--schedule", "0", "--delay", "5"), "invalid_duration"),
            (("--schedule", "10801", "--delay", "10"), "invalid_duration"),
        ):
            with self.subTest(bad_args=bad_args):
                proc = self._run_control(*bad_args)
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(json.loads(proc.stdout)["status"], expected_status)
        self.assertEqual(
            timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
            "not_running",
        )

        # Default --schedule (no --delay) uses 10s delay
        t0 = time.monotonic()
        proc_def = self._run_control("--schedule", "30")
        self.assertEqual(proc_def.returncode, 0)
        self.assertLess(time.monotonic() - t0, 1.5)
        out_def = json.loads(proc_def.stdout)
        self.assertEqual(out_def["status"], "scheduled")
        self.assertEqual(out_def["delay_seconds"], 10)
        self.assertEqual(out_def["duration_seconds"], 30)

        time.sleep(1.1)
        st_def = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st_def["status"], "scheduled")
        self.assertFalse(st_def["response"]["active"])
        self.assertGreater(st_def["response"]["delay_remaining_seconds"], 7.5)
        self.assertAlmostEqual(st_def["response"]["remaining_seconds"], 30.0, delta=0.05)

        # Explicit --delay 10 replaces cleanly on same instance
        proc10 = self._run_control("--schedule", "45", "--delay", "10")
        self.assertEqual(proc10.returncode, 0)
        out10 = json.loads(proc10.stdout)
        self.assertEqual(out10["status"], "scheduled")
        self.assertTrue(out10["replaced"])
        self.assertEqual(out10["delay_seconds"], 10)
        self.assertEqual(out10["duration_seconds"], 45)

    def test_single_instance_replacements_and_cancel_pending_schedule(self) -> None:
        # 1. Start active timer immediately
        p_start = self._run_control("--duration", "30")
        self.assertEqual(p_start.returncode, 0)
        st0 = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st0["status"], "running")
        pid1 = st0["response"]["pid"]
        gen1 = st0["response"]["generation"]

        # 2. active -> scheduled (replaces on SAME PID, switches to scheduled & inactive)
        p_act_to_sch = self._run_control("--schedule", "25", "--delay", "5")
        self.assertEqual(p_act_to_sch.returncode, 0)
        out_a2s = json.loads(p_act_to_sch.stdout)
        self.assertEqual(out_a2s["status"], "scheduled")
        self.assertTrue(out_a2s["replaced"])
        st1 = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st1["status"], "scheduled")
        self.assertFalse(st1["response"]["active"])
        self.assertEqual(st1["response"]["pid"], pid1)
        self.assertEqual(st1["response"]["generation"], gen1 + 1)

        # 3. scheduled -> scheduled (replaces pending schedule on SAME PID)
        p_sch_to_sch = self._run_control("--schedule", "40", "--delay", "10")
        self.assertEqual(p_sch_to_sch.returncode, 0)
        out_s2s = json.loads(p_sch_to_sch.stdout)
        self.assertEqual(out_s2s["status"], "scheduled")
        self.assertTrue(out_s2s["replaced"])
        st2 = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st2["status"], "scheduled")
        self.assertEqual(st2["response"]["pid"], pid1)
        self.assertEqual(st2["response"]["generation"], gen1 + 2)
        self.assertAlmostEqual(st2["response"]["remaining_seconds"], 40.0, delta=0.05)

        # 4. scheduled -> active via immediate --duration (SAME PID)
        p_sch_to_act = self._run_control("--duration", "15")
        self.assertEqual(p_sch_to_act.returncode, 0)
        st3 = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st3["status"], "running")
        self.assertTrue(st3["response"]["active"])
        self.assertEqual(st3["response"]["pid"], pid1)
        self.assertEqual(st3["response"]["generation"], gen1 + 3)

        # 5. active -> scheduled (2s delay), then cancel before 2s -> MUST stay stopped past 2s
        p_short_sch = self._run_control("--schedule", "15", "--delay", "2")
        self.assertEqual(p_short_sch.returncode, 0)
        p_cancel = self._run_control("--cancel")
        self.assertEqual(p_cancel.returncode, 0)
        self.assertEqual(json.loads(p_cancel.stdout)["status"], "canceled")

        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            if timer_control.query_status(runtime_dir=self.runtime_dir)["status"] == "not_running":
                break
            time.sleep(0.02)
        self.assertEqual(
            timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
            "not_running",
        )

        # Wait past the original 2s delay to verify nothing ever starts
        time.sleep(2.2)
        self.assertEqual(
            timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
            "not_running",
        )
        self.assertFalse(timer_control.is_gui_lock_held(self.runtime_dir / "gui.lock"))

    def test_scheduled_timer_auto_finishes_after_delay_plus_full_duration(self) -> None:
        t0 = time.monotonic()
        proc = self._run_control("--schedule", "1", "--delay", "1")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout)["status"], "scheduled")

        # During 1s delay: scheduled, not active
        time.sleep(0.3)
        st_wait = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st_wait["status"], "scheduled")

        # Around 1.25s: active counting down full 1s
        time.sleep(max(0.0, 1.25 - (time.monotonic() - t0)))
        st_run = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st_run["status"], "running")

        # By 3.0s: finished and lock released
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if not timer_control.is_gui_lock_held(self.runtime_dir / "gui.lock"):
                break
            time.sleep(0.05)
        self.assertFalse(timer_control.is_gui_lock_held(self.runtime_dir / "gui.lock"))
        self.assertEqual(
            timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
            "not_running",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
