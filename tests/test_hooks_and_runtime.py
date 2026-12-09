#!/usr/bin/env python3
"""Automated tests for quiz-timer hooks, strict parser, pure file IPC, idempotency,
concurrency, exit-boundary & crash restart, unresponsive reporting (no PID kill),
privacy, spaces in paths, insecure directory rejection, and Swift binary integration.
"""

import concurrent.futures
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOOKS_DIR = PROJECT_ROOT / "hooks"
BIN_PATH = PROJECT_ROOT / "bin" / "quiz-timer"

if str(HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(HOOKS_DIR))

import stop_quiz_timer  # noqa: E402
import timer_control  # noqa: E402


def _make_runtime_dir() -> Path:
    d = Path(tempfile.mkdtemp(prefix="qt-", dir="/tmp"))
    os.chmod(d, 0o700)
    return d


def _run_hook(
    script_path: Path,
    stdin_text: str,
    runtime_dir: Path,
    headless: bool = True,
) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["QUIZ_TIMER_RUNTIME_DIR"] = str(runtime_dir)
    if headless:
        env["QUIZ_TIMER_HEADLESS"] = "1"
    else:
        env.pop("QUIZ_TIMER_HEADLESS", None)
    return subprocess.run(
        [sys.executable, str(script_path)],
        input=stdin_text,
        capture_output=True,
        text=True,
        timeout=8.0,
        env=env,
        check=False,
    )


class TestTemplatesAndSessionStart(unittest.TestCase):
    def test_templates_are_valid_json(self) -> None:
        template_files = [
            PROJECT_ROOT / "templates" / "hooks" / "hooks.json",
            PROJECT_ROOT / "templates" / "plugin" / ".codex-plugin" / "plugin.json",
            PROJECT_ROOT / "templates" / "plugin" / "hooks" / "hooks.json",
        ]
        for path in template_files:
            with self.subTest(path=str(path)):
                self.assertTrue(path.is_file(), f"Missing template: {path}")
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertIsInstance(data, dict)

        hooks_cfg = json.loads(
            (PROJECT_ROOT / "templates" / "hooks" / "hooks.json").read_text(encoding="utf-8")
        )
        self.assertIn("hooks", hooks_cfg)
        self.assertIn("SessionStart", hooks_cfg["hooks"])
        self.assertIn("Stop", hooks_cfg["hooks"])
        ss_cmd = hooks_cfg["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        st_cmd = hooks_cfg["hooks"]["Stop"][0]["hooks"][0]["command"]
        self.assertIn('"', ss_cmd)
        self.assertIn('"', st_cmd)

        plugin_manifest = json.loads(
            (PROJECT_ROOT / "templates" / "plugin" / ".codex-plugin" / "plugin.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(plugin_manifest.get("name"), "quiz-timer")
        self.assertEqual(plugin_manifest.get("hooks"), "./hooks/hooks.json")

    def test_session_start_hook_outputs_valid_schema(self) -> None:
        rdir = _make_runtime_dir()
        try:
            for stdin_payload in ("{}", "", "not-valid-json"):
                proc = _run_hook(HOOKS_DIR / "session_start.py", stdin_payload, rdir)
                self.assertEqual(proc.returncode, 0)
                out = json.loads(proc.stdout)
                hso = out.get("hookSpecificOutput")
                self.assertIsInstance(hso, dict)
                self.assertEqual(hso.get("hookEventName"), "SessionStart")
                ctx = hso.get("additionalContext", "")
                self.assertIn("[quiz-timer:", ctx)
                self.assertIn("NEVER", ctx)
        finally:
            shutil.rmtree(rdir, ignore_errors=True)


class TestStopMarkerParsing(unittest.TestCase):
    def test_valid_final_line_markers(self) -> None:
        cases = [
            ("题目 1...\n题目 2...\n[quiz-timer:1200]", 1200),  # Multilingual CJK body compatibility
            ("Start practice\r\n[quiz-timer:5]\r\n\r\n", 5),
            ("[quiz-timer:1]  \n  \n", 1),
            ("Complete quiz below:\n\n[quiz-timer:10800]", 10800),
            ("Example end\n```text\n[quiz-timer:999]\n```\nBegin now:\n[quiz-timer:600]", 600),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(stop_quiz_timer.parse_final_line_marker(text), expected)

    def test_invalid_indented_fenced_and_paraphrased_markers_rejected(self) -> None:
        invalid_cases = [
            "",
            "   \n\t",
            None,
            1234,
            # Indented Markdown code or leading spaces/tabs must be rejected
            "Questions:\n    [quiz-timer:1200]",
            "Questions:\n\t[quiz-timer:1200]",
            "Questions:\n [quiz-timer:1200]",
            "Questions:\n  [quiz-timer:1200]\n",
            # Blockquotes, list items, inline code, inline text
            "> [quiz-timer:1200]",
            "- [quiz-timer:1200]",
            "`[quiz-timer:1200]`",
            "See marker [quiz-timer:1200]",
            "[quiz-timer:1200] Start now",
            # Non-final line
            "Example:\n[quiz-timer:1200]\nFormat example only.",
            # Closed and unclosed fenced code examples with content
            "```markdown\n1. Question 1\n[quiz-timer:1200]\n```",
            "~~~text\nSample content\n[quiz-timer:1200]\n~~~",
            "Unclosed code block:\n```text\nSample content\n[quiz-timer:1200]",
            "Four-backtick nested example:\n````markdown\n```text\nContent\n```\n[quiz-timer:1200]",
            "Unclosed tilde fence:\n~~~\nContent\n[quiz-timer:1200]",
            # Merely stating or paraphrasing time limits without exact marker
            "这套限时练习共 20 分钟，现在可以开始作答。",
            "Reminder: the previous set had a 1200-second (20-minute) limit.",
            "quiz-timer:1200",
            # Out of range or malformed values
            "[quiz-timer:0]",
            "[quiz-timer:-60]",
            "[quiz-timer:0120]",
            "[quiz-timer:12.5]",
            "[quiz-timer: 1200]",
            "[quiz-timer:10801]",
            "[quiz-timer:999999999999999999]",
            "[quiz-timer:abc]",
            "[quiz-timer:1200]; rm -rf /",
        ]
        for text in invalid_cases:
            with self.subTest(text=repr(text)):
                self.assertIsNone(stop_quiz_timer.parse_final_line_marker(text))


class TestStopHookAndRuntimeIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.assertTrue(
            BIN_PATH.is_file() and os.access(BIN_PATH, os.X_OK),
            f"Compiled binary missing at {BIN_PATH}; run bash scripts/build.sh first.",
        )
        self.runtime_dir = _make_runtime_dir()

    def tearDown(self) -> None:
        try:
            timer_control.cancel_timer(runtime_dir=self.runtime_dir, ack_timeout_seconds=0.5)
            time.sleep(0.05)
        except Exception:
            pass
        shutil.rmtree(self.runtime_dir, ignore_errors=True)

    def test_stop_requires_event_name_session_id_and_turn_id(self) -> None:
        base_msg = "Timed test begins:\n[quiz-timer:20]"
        rejected_payloads = [
            # Missing hook_event_name
            {"session_id": "s1", "turn_id": "t1", "last_assistant_message": base_msg},
            # Wrong hook_event_name
            {
                "hook_event_name": "SessionStart",
                "session_id": "s1",
                "turn_id": "t1",
                "last_assistant_message": base_msg,
            },
            # Missing turn_id (must NOT fall back to hashing full message)
            {
                "hook_event_name": "Stop",
                "session_id": "s1",
                "last_assistant_message": base_msg,
            },
            # Empty/whitespace turn_id
            {
                "hook_event_name": "Stop",
                "session_id": "s1",
                "turn_id": "   ",
                "last_assistant_message": base_msg,
            },
            # Missing session_id
            {
                "hook_event_name": "Stop",
                "turn_id": "t1",
                "last_assistant_message": base_msg,
            },
            # Empty session_id
            {
                "hook_event_name": "Stop",
                "session_id": "",
                "turn_id": "t1",
                "last_assistant_message": base_msg,
            },
        ]
        for payload in rejected_payloads:
            with self.subTest(payload=payload):
                proc = _run_hook(
                    HOOKS_DIR / "stop_quiz_timer.py",
                    json.dumps(payload, ensure_ascii=False),
                    self.runtime_dir,
                )
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(json.loads(proc.stdout), {})
                self.assertEqual(
                    timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
                    "not_running",
                )

    def test_malformed_and_non_matching_stop_payloads(self) -> None:
        for raw in (
            "",
            "not json",
            "[]",
            '"hello"',
            json.dumps(
                {
                    "hook_event_name": "Stop",
                    "session_id": "s1",
                    "turn_id": "t1",
                    "last_assistant_message": "Normal reply mentioning a 20-minute limit with no marker",
                }
            ),
        ):
            proc = _run_hook(HOOKS_DIR / "stop_quiz_timer.py", raw, self.runtime_dir)
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(json.loads(proc.stdout), {})
        self.assertEqual(
            timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
            "not_running",
        )

    def test_detached_lifecycle_idempotency_and_replace_policy(self) -> None:
        payload_t1 = {
            "hook_event_name": "Stop",
            "session_id": "sess-001",
            "turn_id": "turn-001",
            "transcript_path": "/nonexistent/should_never_be_opened.jsonl",
            "last_assistant_message": "20-second timed quiz, begin now!\n[quiz-timer:20]",
        }
        t0 = time.monotonic()
        proc1 = _run_hook(
            HOOKS_DIR / "stop_quiz_timer.py",
            json.dumps(payload_t1, ensure_ascii=False),
            self.runtime_dir,
        )
        elapsed = time.monotonic() - t0
        self.assertEqual(proc1.returncode, 0)
        self.assertEqual(json.loads(proc1.stdout), {})
        self.assertLess(elapsed, 2.5, "Stop hook must return quickly without waiting for timer")

        st1 = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st1["status"], "running")
        pid1 = st1["response"]["pid"]
        gen1 = st1["response"]["generation"]
        rem1 = st1["response"]["remaining_seconds"]
        self.assertGreater(rem1, 15.0)
        self.assertLessEqual(rem1, 20.0)

        # Wait > 1.1s, then re-fire SAME (session_id, turn_id): MUST NOT reset timer!
        time.sleep(1.1)
        proc_dup = _run_hook(
            HOOKS_DIR / "stop_quiz_timer.py",
            json.dumps(payload_t1, ensure_ascii=False),
            self.runtime_dir,
        )
        self.assertEqual(proc_dup.returncode, 0)
        self.assertEqual(json.loads(proc_dup.stdout), {})

        st_after_dup = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st_after_dup["status"], "running")
        self.assertEqual(st_after_dup["response"]["pid"], pid1)
        self.assertEqual(st_after_dup["response"]["generation"], gen1)
        self.assertLess(
            st_after_dup["response"]["remaining_seconds"],
            rem1 - 0.7,
            "Duplicate Stop for same turn must NOT reset remaining time",
        )

        # New turn replaces countdown in the SAME single process
        payload_t2 = {
            "hook_event_name": "Stop",
            "session_id": "sess-001",
            "turn_id": "turn-002",
            "last_assistant_message": "New 60-second rapid-fire drill:\n[quiz-timer:60]",
        }
        proc2 = _run_hook(
            HOOKS_DIR / "stop_quiz_timer.py",
            json.dumps(payload_t2, ensure_ascii=False),
            self.runtime_dir,
        )
        self.assertEqual(proc2.returncode, 0)
        self.assertEqual(json.loads(proc2.stdout), {})

        st2 = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st2["status"], "running")
        self.assertEqual(st2["response"]["pid"], pid1, "Replace must keep single process/window")
        self.assertEqual(st2["response"]["generation"], gen1 + 1)
        self.assertGreater(st2["response"]["remaining_seconds"], 55.0)

        # Cancel and ensure re-firing turn-001 STILL does not re-open!
        cancel_res = timer_control.cancel_timer(runtime_dir=self.runtime_dir)
        self.assertEqual(cancel_res["status"], "canceled")

        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            if timer_control.query_status(runtime_dir=self.runtime_dir)["status"] == "not_running":
                break
            time.sleep(0.02)
        self.assertEqual(
            timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
            "not_running",
        )

        proc_dup_after_cancel = _run_hook(
            HOOKS_DIR / "stop_quiz_timer.py",
            json.dumps(payload_t1, ensure_ascii=False),
            self.runtime_dir,
        )
        self.assertEqual(proc_dup_after_cancel.returncode, 0)
        self.assertEqual(
            timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
            "not_running",
        )

    def test_seen_turns_full_capacity_roundtrip_and_replay_idempotency(self) -> None:
        seen_path = self.runtime_dir / "seen_turns.json"
        entries = []
        for idx in range(timer_control.MAX_SEEN_TURNS):
            key = timer_control.make_dedupe_key(f"sess-cap-{idx:04d}", f"turn-cap-{idx:04d}")
            self.assertIsNotNone(key)
            entries.append({"key": key, "ts": 1_796_680_000 + idx})

        timer_control._save_seen_turns(seen_path, entries)
        persisted_size = seen_path.stat().st_size
        self.assertGreater(persisted_size, timer_control.MAX_IPC_JSON_BYTES)
        self.assertLessEqual(persisted_size, timer_control.MAX_SEEN_TURNS_BYTES)

        reloaded = timer_control._load_seen_turns(seen_path)
        self.assertEqual(len(reloaded), timer_control.MAX_SEEN_TURNS)
        self.assertEqual(reloaded[0]["key"], entries[0]["key"])
        self.assertEqual(reloaded[-1]["key"], entries[-1]["key"])

        # Replaying an already-seen turn (even the oldest of the 500) must stay idempotent
        replay_oldest = {
            "hook_event_name": "Stop",
            "session_id": "sess-cap-0000",
            "turn_id": "turn-cap-0000",
            "last_assistant_message": "Replaying an older turn\n[quiz-timer:30]",
        }
        proc_replay = _run_hook(
            HOOKS_DIR / "stop_quiz_timer.py",
            json.dumps(replay_oldest, ensure_ascii=False),
            self.runtime_dir,
        )
        self.assertEqual(proc_replay.returncode, 0)
        self.assertEqual(json.loads(proc_replay.stdout), {})
        self.assertEqual(
            timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
            "not_running",
        )

        # Triggering a 501st distinct turn succeeds and keeps seen_turns bounded to MAX_SEEN_TURNS
        fresh_turn = {
            "hook_event_name": "Stop",
            "session_id": "sess-cap-0500",
            "turn_id": "turn-cap-0500",
            "last_assistant_message": "Turn 501 new practice set\n[quiz-timer:20]",
        }
        proc_new = _run_hook(
            HOOKS_DIR / "stop_quiz_timer.py",
            json.dumps(fresh_turn, ensure_ascii=False),
            self.runtime_dir,
        )
        self.assertEqual(proc_new.returncode, 0)
        self.assertEqual(json.loads(proc_new.stdout), {})
        self.assertEqual(
            timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
            "running",
        )
        after_new = timer_control._load_seen_turns(seen_path)
        self.assertEqual(len(after_new), timer_control.MAX_SEEN_TURNS)
        self.assertEqual(after_new[0]["key"], entries[1]["key"])
        self.assertEqual(
            after_new[-1]["key"],
            timer_control.make_dedupe_key("sess-cap-0500", "turn-cap-0500"),
        )

    def test_cancel_followed_immediately_by_start_stays_running(self) -> None:
        res1 = timer_control.start_timer(
            duration_seconds=30,
            runtime_dir=self.runtime_dir,
            binary_path=BIN_PATH,
            headless=True,
        )
        self.assertTrue(res1["ok"])

        cancel_res = timer_control.cancel_timer(runtime_dir=self.runtime_dir)
        self.assertTrue(cancel_res["ok"])

        # Immediately start a new timer right after cancel; stale cancel must never close it!
        res2 = timer_control.start_timer(
            duration_seconds=45,
            runtime_dir=self.runtime_dir,
            binary_path=BIN_PATH,
            headless=True,
        )
        self.assertTrue(res2["ok"])
        time.sleep(0.35)
        st = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st["status"], "running")
        self.assertGreater(st["response"]["remaining_seconds"], 40.0)

    def test_privacy_no_transcript_read_and_no_chat_leak_or_shell_exec(self) -> None:
        transcript_file = self.runtime_dir / "secret_transcript.jsonl"
        transcript_file.write_text('{"secret":"TOP_SECRET_TRANSCRIPT"}\n', encoding="utf-8")
        os.chmod(transcript_file, 0o000)

        pwn_marker = self.runtime_dir / "pwned_by_shell"
        secret_chat = (
            f"CONFIDENTIAL_QUIZ_BODY $(touch {pwn_marker}); `touch {pwn_marker}`\n"
            "[quiz-timer:15]"
        )
        payload = {
            "hook_event_name": "Stop",
            "session_id": f"sess;$(touch {pwn_marker})",
            "turn_id": f"turn;`touch {pwn_marker}`",
            "transcript_path": str(transcript_file),
            "last_assistant_message": secret_chat,
        }
        try:
            proc = _run_hook(
                HOOKS_DIR / "stop_quiz_timer.py",
                json.dumps(payload),
                self.runtime_dir,
            )
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(json.loads(proc.stdout), {})
            self.assertFalse(pwn_marker.exists(), "Shell injection must never execute")

            for file_path in self.runtime_dir.iterdir():
                if file_path.is_file() and file_path.name != "secret_transcript.jsonl":
                    content = file_path.read_bytes()
                    self.assertNotIn(b"CONFIDENTIAL_QUIZ_BODY", content)
                    self.assertNotIn(b"TOP_SECRET_TRANSCRIPT", content)

            st = timer_control.query_status(runtime_dir=self.runtime_dir)
            self.assertEqual(st["status"], "running")
        finally:
            os.chmod(transcript_file, 0o600)

    def test_auto_stop_and_exit_boundary_restart(self) -> None:
        res = timer_control.start_timer(
            duration_seconds=1,
            title="1s Auto-Stop Test",
            runtime_dir=self.runtime_dir,
            binary_path=BIN_PATH,
            headless=True,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "started")

        # Wait for automatic expiry & lock release
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            if not timer_control.is_gui_lock_held(self.runtime_dir / "gui.lock"):
                break
            time.sleep(0.05)

        self.assertFalse(timer_control.is_gui_lock_held(self.runtime_dir / "gui.lock"))
        self.assertEqual(
            timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
            "not_running",
        )

        # Immediately start another timer right at/after expiry boundary -> restarts cleanly
        res2 = timer_control.start_timer(
            duration_seconds=1,
            title="Boundary Restart 1",
            runtime_dir=self.runtime_dir,
            binary_path=BIN_PATH,
            headless=True,
        )
        self.assertTrue(res2["ok"])
        time.sleep(0.98)
        res3 = timer_control.start_timer(
            duration_seconds=20,
            title="Boundary Restart 2",
            runtime_dir=self.runtime_dir,
            binary_path=BIN_PATH,
            headless=True,
        )
        self.assertTrue(res3["ok"])
        time.sleep(0.25)
        st3 = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st3["status"], "running")
        self.assertGreater(st3["response"]["remaining_seconds"], 15.0)

    def test_concurrency_multiple_simultaneous_triggers(self) -> None:
        payloads = [
            {
                "hook_event_name": "Stop",
                "session_id": "s-conc",
                "turn_id": "t-dup",
                "last_assistant_message": "A\n[quiz-timer:30]",
            },
            {
                "hook_event_name": "Stop",
                "session_id": "s-conc",
                "turn_id": "t-dup",
                "last_assistant_message": "A\n[quiz-timer:30]",
            },
            {
                "hook_event_name": "Stop",
                "session_id": "s-conc",
                "turn_id": "t-dup",
                "last_assistant_message": "A\n[quiz-timer:30]",
            },
            {
                "hook_event_name": "Stop",
                "session_id": "s-conc",
                "turn_id": "t-1",
                "last_assistant_message": "B\n[quiz-timer:40]",
            },
            {
                "hook_event_name": "Stop",
                "session_id": "s-conc",
                "turn_id": "t-2",
                "last_assistant_message": "C\n[quiz-timer:50]",
            },
            {
                "hook_event_name": "Stop",
                "session_id": "s-conc",
                "turn_id": "t-3",
                "last_assistant_message": "D\n[quiz-timer:60]",
            },
        ]
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            futs = [
                pool.submit(
                    _run_hook,
                    HOOKS_DIR / "stop_quiz_timer.py",
                    json.dumps(p),
                    self.runtime_dir,
                )
                for p in payloads
            ]
            results = [f.result() for f in futs]

        for proc in results:
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(json.loads(proc.stdout), {})

        st = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st["status"], "running")
        # 4 distinct turns (t-dup once + t-1 + t-2 + t-3) applied to one single instance
        self.assertEqual(st["response"]["generation"], 4)
        seen = json.loads((self.runtime_dir / "seen_turns.json").read_text(encoding="utf-8"))
        self.assertEqual(len(seen["entries"]), 4)

    def test_crash_recovery_via_lock_and_unresponsive_reports_without_killing(self) -> None:
        # 1. Crash recovery: simulate crashed child via SIGKILL on test-owned PID;
        # kernel releases gui.lock while status.json still says "running".
        res1 = timer_control.start_timer(
            duration_seconds=30,
            runtime_dir=self.runtime_dir,
            binary_path=BIN_PATH,
            headless=True,
        )
        self.assertTrue(res1["ok"])
        pid1 = res1["response"]["pid"]

        os.kill(pid1, signal.SIGKILL)
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline and timer_control.is_gui_lock_held(
            self.runtime_dir / "gui.lock"
        ):
            time.sleep(0.02)

        # Next trigger restarts cleanly purely via lock release (zero PID guessing/killing).
        res2 = timer_control.start_timer(
            duration_seconds=25,
            runtime_dir=self.runtime_dir,
            binary_path=BIN_PATH,
            headless=True,
        )
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["status"], "restarted")
        pid2 = res2["response"]["pid"]
        self.assertNotEqual(pid2, pid1)

        timer_control.cancel_timer(runtime_dir=self.runtime_dir)
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline and timer_control.is_gui_lock_held(
            self.runtime_dir / "gui.lock"
        ):
            time.sleep(0.02)

        # 2. Unresponsive active lock holder: hold gui.lock in-process without acking commands.
        # Controller MUST report instance_unresponsive, MUST NOT kill any process,
        # and MUST NOT poison seen_turns.json.
        lock_fd = os.open(
            str(self.runtime_dir / "gui.lock"),
            os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
            0o600,
        )
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            dedupe = timer_control.make_dedupe_key("sess-unresp", "turn-unresp")
            res_unresp = timer_control.start_timer(
                duration_seconds=20,
                dedupe_key=dedupe,
                runtime_dir=self.runtime_dir,
                binary_path=BIN_PATH,
                headless=True,
                ack_timeout_seconds=0.25,
            )
            self.assertFalse(res_unresp["ok"])
            self.assertEqual(res_unresp["status"], "instance_unresponsive")
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)

        # After lock is released, retrying the same dedupe_key succeeds (was not poisoned).
        res_retry = timer_control.start_timer(
            duration_seconds=20,
            dedupe_key=dedupe,
            runtime_dir=self.runtime_dir,
            binary_path=BIN_PATH,
            headless=True,
        )
        self.assertTrue(res_retry["ok"])

    def test_paths_with_spaces(self) -> None:
        spaced_root = Path(tempfile.mkdtemp(prefix="qt space ", dir="/tmp")) / "my timer app"
        try:
            shutil.copytree(HOOKS_DIR, spaced_root / "hooks")
            (spaced_root / "bin").mkdir(parents=True, exist_ok=True)
            spaced_bin = spaced_root / "bin" / "quiz-timer"
            shutil.copy2(BIN_PATH, spaced_bin)
            os.chmod(spaced_bin, 0o755)

            payload = {
                "hook_event_name": "Stop",
                "session_id": "sess-space",
                "turn_id": "turn-space-1",
                "last_assistant_message": "Spaced path test\n[quiz-timer:25]",
            }
            proc = _run_hook(
                spaced_root / "hooks" / "stop_quiz_timer.py",
                json.dumps(payload, ensure_ascii=False),
                self.runtime_dir,
            )
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(json.loads(proc.stdout), {})

            st = timer_control.query_status(runtime_dir=self.runtime_dir)
            self.assertEqual(st["status"], "running")
            self.assertGreater(st["response"]["remaining_seconds"], 20.0)
        finally:
            timer_control.cancel_timer(runtime_dir=self.runtime_dir)
            time.sleep(0.05)
            shutil.rmtree(spaced_root.parent, ignore_errors=True)

    def test_insecure_existing_dir_and_symlink_rejected_in_python_and_swift(self) -> None:
        # 1. Existing directory with loose permissions (0755) must be REJECTED (not chmod'd)
        loose_dir = Path(tempfile.mkdtemp(prefix="qt-loose-", dir="/tmp"))
        os.chmod(loose_dir, 0o755)
        try:
            with self.assertRaises(RuntimeError):
                timer_control.ensure_secure_runtime_dir(loose_dir)
            self.assertEqual(os.lstat(loose_dir).st_mode & 0o777, 0o755)

            swift_proc = subprocess.run(
                [
                    str(BIN_PATH),
                    "--runtime-dir",
                    str(loose_dir),
                    "--duration",
                    "5",
                    "--headless",
                ],
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            self.assertNotEqual(swift_proc.returncode, 0)
            self.assertIn("Insecure runtime directory", swift_proc.stderr)
            self.assertEqual(os.lstat(loose_dir).st_mode & 0o777, 0o755)
        finally:
            shutil.rmtree(loose_dir, ignore_errors=True)

        # 2. Symlink runtime directory must be REJECTED by both Python and Swift
        real_dir = _make_runtime_dir()
        link_path = Path(str(real_dir) + "-link")
        try:
            os.symlink(real_dir, link_path)
            with self.assertRaises(RuntimeError):
                timer_control.ensure_secure_runtime_dir(link_path)

            swift_proc = subprocess.run(
                [
                    str(BIN_PATH),
                    "--runtime-dir",
                    str(link_path),
                    "--duration",
                    "5",
                    "--headless",
                ],
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            self.assertNotEqual(swift_proc.returncode, 0)
            self.assertIn("Insecure runtime directory", swift_proc.stderr)
        finally:
            try:
                os.unlink(link_path)
            except OSError:
                pass
            shutil.rmtree(real_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
