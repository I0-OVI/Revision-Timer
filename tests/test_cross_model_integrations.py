#!/usr/bin/env python3
"""Automated tests for cross-model skill, deferred Antigravity/Gemini Stop hook +
Swift macOS AX render observer (synthetic AX fixtures, ABA token safety, viewport/toggle/
relative-time checks, single-instance PID reuse, truncated tail fail-closed), and local
stdio MCP server (`start_quiz_timer`).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOOKS_DIR = PROJECT_ROOT / "hooks"
MCP_DIR = PROJECT_ROOT / "mcp"
BIN_PATH = PROJECT_ROOT / "bin" / "quiz-timer"
OBSERVER_BIN_PATH = PROJECT_ROOT / "bin" / "quiz-timer-observer"

if str(HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(HOOKS_DIR))
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

import antigravity_stop_quiz_timer as agy_stop  # noqa: E402
import quiz_timer_mcp  # noqa: E402
import timer_control  # noqa: E402


def _make_runtime_dir() -> Path:
    d = Path(tempfile.mkdtemp(prefix="qt-cm-", dir="/tmp"))
    os.chmod(d, 0o700)
    return d


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_synthetic_transcript(
    brain_root: Path,
    conversation_id: str,
    records: list,
    trailing_raw_line: str = "",
) -> Path:
    logs_dir = brain_root / conversation_id / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    transcript = logs_dir / "transcript.jsonl"
    lines = [json.dumps(r, ensure_ascii=False) for r in records]
    if trailing_raw_line:
        lines.append(trailing_raw_line)
    transcript.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return transcript


VIEWPORT_RECT = {"x": 0.0, "y": 0.0, "width": 1200.0, "height": 800.0}
VISIBLE_BTN_RECT = {"x": 120.0, "y": 640.0, "width": 32.0, "height": 24.0}
OFFSCREEN_BTN_RECT = {"x": 120.0, "y": 1400.0, "width": 32.0, "height": 24.0}


def _make_ax_user_block(text: str) -> dict:
    return {
        "role": "AXGroup",
        "children": [
            {
                "role": "AXHeading",
                "children": [{"role": "AXStaticText", "value": "You said", "children": []}],
            },
            {"role": "AXStaticText", "value": text, "children": []},
            {"role": "AXButton", "title": "Copy", "frame": VISIBLE_BTN_RECT, "children": []},
        ],
    }


def _make_ax_assistant_block(
    lines: list,
    relative_time: str = "just now",
    include_copy: bool = True,
    include_feedback: bool = True,
    button_frame: dict = None,
    include_copy_command: bool = True,
) -> dict:
    bframe = button_frame if button_frame is not None else VISIBLE_BTN_RECT
    children = [
        {
            "role": "AXHeading",
            "children": [{"role": "AXStaticText", "value": "Agent said", "children": []}],
        }
    ]
    if include_copy_command:
        children.append(
            {"role": "AXButton", "title": "Copy command", "frame": bframe, "children": []}
        )
    for ln in lines:
        children.append({"role": "AXStaticText", "value": ln, "children": []})
    if relative_time:
        children.append({"role": "AXStaticText", "value": relative_time, "children": []})
    if include_copy:
        children.append({"role": "AXButton", "title": "Copy", "frame": bframe, "children": []})
    if include_feedback:
        children.append(
            {
                "role": "AXCheckBox",
                "subrole": "AXToggle",
                "title": "Good response",
                "frame": bframe,
                "children": [],
            }
        )
        children.append(
            {
                "role": "AXCheckBox",
                "subrole": "AXToggle",
                "title": "Bad response",
                "frame": bframe,
                "children": [],
            }
        )
    return {"role": "AXGroup", "children": children}


def _make_ax_snapshot(
    web_area_url: str,
    conversation_nodes: list,
    bundle_id: str = "com.google.GeminiMacOS",
    is_frontmost: bool = True,
    sidebar_link_url: str = None,
) -> dict:
    web_children = []
    if sidebar_link_url:
        web_children.append(
            {
                "role": "AXGroup",
                "children": [
                    {
                        "role": "AXLink",
                        "title": "Sidebar chat link",
                        "url": sidebar_link_url,
                        "children": [],
                    }
                ],
            }
        )
    web_children.extend(conversation_nodes)
    return {
        "bundle_identifier": bundle_id,
        "is_frontmost": is_frontmost,
        "window_root": {
            "role": "AXWindow",
            "title": "Gemini",
            "frame": VIEWPORT_RECT,
            "children": [
                {
                    "role": "AXWebArea",
                    "url": web_area_url,
                    "frame": VIEWPORT_RECT,
                    "children": web_children,
                }
            ],
        },
    }


class TestSkillAndNewTemplates(unittest.TestCase):
    def test_portable_skill_frontmatter_and_rules(self) -> None:
        skill_path = (
            PROJECT_ROOT / "integrations" / "skills" / "run-timed-quiz" / "SKILL.md"
        )
        self.assertTrue(skill_path.is_file(), f"Missing skill file: {skill_path}")
        content = skill_path.read_text(encoding="utf-8")
        self.assertTrue(content.startswith("---\n"))
        self.assertIn("name: run-timed-quiz", content)
        self.assertIn("description:", content)
        self.assertIn("限时练习", content)
        self.assertIn("timed quiz", content)
        self.assertIn("--schedule", content)
        self.assertIn("--delay 5", content)
        self.assertIn("the floating timer will appear shortly", content)
        self.assertIn("about 10 seconds after scheduling", content)
        self.assertIn("state honestly that the timer could not be started automatically", content)
        self.assertIn("start_quiz_timer", content)
        self.assertIn("Plain-Text", content)
        self.assertIn("without specifying a concrete duration", content)
        self.assertIn("Do NOT** output the legacy `[quiz-timer:...]` marker", content)
        self.assertIn("Do NOT** call any other tool or query command", content)

    def test_antigravity_and_mcp_templates_are_valid_json(self) -> None:
        paths = [
            PROJECT_ROOT / "templates" / "antigravity" / "hooks.json",
            PROJECT_ROOT / "templates" / "antigravity" / "plugin" / "plugin.json",
            PROJECT_ROOT / "templates" / "antigravity" / "plugin" / "hooks.json",
            PROJECT_ROOT / "templates" / "antigravity" / "plugin" / "mcp_config.json",
            PROJECT_ROOT / "templates" / "mcp" / "mcp_config.json",
        ]
        for path in paths:
            with self.subTest(path=str(path)):
                self.assertTrue(path.is_file(), f"Missing template: {path}")
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertIsInstance(data, dict)

        agy_hooks = json.loads(
            (PROJECT_ROOT / "templates" / "antigravity" / "hooks.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertIn("quiz-timer", agy_hooks)
        stop_handlers = agy_hooks["quiz-timer"]["Stop"]
        self.assertIsInstance(stop_handlers, list)
        self.assertEqual(stop_handlers[0]["type"], "command")
        self.assertIn('"', stop_handlers[0]["command"])

        agy_plugin = json.loads(
            (
                PROJECT_ROOT / "templates" / "antigravity" / "plugin" / "plugin.json"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(agy_plugin.get("name"), "quiz-timer")
        self.assertTrue(agy_plugin.get("disabled"))

        mcp_cfg = json.loads(
            (PROJECT_ROOT / "templates" / "mcp" / "mcp_config.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertIn("mcpServers", mcp_cfg)
        self.assertIn("quiz-timer", mcp_cfg["mcpServers"])


class TestAntigravityDeferredStopAndAXObserver(unittest.TestCase):
    def setUp(self) -> None:
        self.assertTrue(
            BIN_PATH.is_file() and os.access(BIN_PATH, os.X_OK),
            f"Compiled binary missing at {BIN_PATH}",
        )
        self.assertTrue(
            OBSERVER_BIN_PATH.is_file() and os.access(OBSERVER_BIN_PATH, os.X_OK),
            f"Compiled observer binary missing at {OBSERVER_BIN_PATH}",
        )
        self.runtime_dir = _make_runtime_dir()
        self.brain_root = Path(tempfile.mkdtemp(prefix="qt-agy-brain-", dir="/tmp"))
        os.chmod(self.brain_root, 0o700)

    def tearDown(self) -> None:
        try:
            timer_control.cancel_timer(runtime_dir=self.runtime_dir, ack_timeout_seconds=0.5)
            time.sleep(0.05)
        except Exception:
            pass
        shutil.rmtree(self.runtime_dir, ignore_errors=True)
        shutil.rmtree(self.brain_root, ignore_errors=True)

    def _run_agy_hook_subprocess(self, payload: dict) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env["QUIZ_TIMER_RUNTIME_DIR"] = str(self.runtime_dir)
        env["QUIZ_TIMER_HEADLESS"] = "1"
        env["QUIZ_TIMER_ANTIGRAVITY_BRAIN_ROOT"] = str(self.brain_root)
        return subprocess.run(
            [sys.executable, str(HOOKS_DIR / "antigravity_stop_quiz_timer.py")],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=8.0,
            env=env,
            check=False,
        )

    def _run_observer_with_fixture(
        self,
        snapshot: dict,
        mode: str = "--once",
        headless: bool = True,
        now_epoch: float = None,
    ) -> subprocess.CompletedProcess:
        fixture_path = self.runtime_dir / f"fixture-{time.time_ns()}.json"
        fixture_path.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        argv = [
            str(OBSERVER_BIN_PATH),
            mode,
            "--runtime-dir",
            str(self.runtime_dir),
            "--fixture",
            str(fixture_path),
        ]
        if headless:
            argv.append("--headless")
        if now_epoch is not None:
            argv.extend(["--now-epoch", str(now_epoch)])
        env = os.environ.copy()
        if headless:
            env["QUIZ_TIMER_HEADLESS"] = "1"
        else:
            env.pop("QUIZ_TIMER_HEADLESS", None)
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=8.0,
            env=env,
            check=False,
        )

    def _make_stop_payload(
        self,
        conversation_id: str,
        transcript_path: Path,
        last_user_input: str,
        model_name: str = "gemini-3-pro",
        fully_idle: object = True,
        termination_reason: str = "NO_TOOL_CALL",
        error: object = "",
        hook_event_name: str = "Stop",
    ) -> dict:
        return {
            "hookEventName": hook_event_name,
            "conversationId": conversation_id,
            "transcriptPath": str(transcript_path),
            "lastUserInput": last_user_input,
            "modelName": model_name,
            "fullyIdle": fully_idle,
            "terminationReason": termination_reason,
            "error": error,
            "executionNum": 1,
            "cwd": str(PROJECT_ROOT),
        }

    def test_stop_queues_pending_without_starting_early_then_observer_starts_full_duration(
        self,
    ) -> None:
        now = datetime.now(timezone.utc)
        conv_id = "conv-1111-2222-3333"
        user_msg = "Give me a 20-second timed practice quiz"
        body_line = "PRIVATE_QUIZ_CONTENT_XYZ\n1. 1+1=?"
        secret_quiz = f"{body_line}\n[quiz-timer:20]"

        transcript = _write_synthetic_transcript(
            self.brain_root,
            conv_id,
            [
                {
                    "step_index": 0,
                    "type": "USER_INPUT",
                    "source": "USER_EXPLICIT",
                    "status": "DONE",
                    "created_at": _iso_utc(now - timedelta(seconds=5)),
                    "content": user_msg,
                },
                {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "source": "MODEL",
                    "status": "DONE",
                    "created_at": _iso_utc(now - timedelta(seconds=1)),
                    "content": secret_quiz,
                },
            ],
        )

        # 1. Stop hook queues pending_start.json and exits immediately; timer MUST NOT start yet!
        payload = self._make_stop_payload(
            conv_id, transcript, user_msg, model_name="custom-any-model-v9"
        )
        proc = self._run_agy_hook_subprocess(payload)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout), {"decision": "allow"})
        self.assertEqual(
            timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
            "not_running",
            "Stop hook must NOT launch timer before UI render is verified",
        )

        pending = timer_control.read_pending_start(runtime_dir=self.runtime_dir)
        self.assertIsNotNone(pending)
        self.assertEqual(pending["duration_seconds"], 20)
        self.assertTrue(pending["request_token"])

        # Privacy: quiz body and user prompt must NEVER appear in runtime files
        for p in self.runtime_dir.iterdir():
            if p.is_file():
                raw_bytes = p.read_bytes()
                self.assertNotIn(b"PRIVATE_QUIZ_CONTENT_XYZ", raw_bytes)

        # 2. While UI is still generating (Agent working), observer waits and does NOT start timer
        working_snap = _make_ax_snapshot(
            f"http://127.0.0.1:54679/c/{conv_id}?tab=chat",
            [
                _make_ax_user_block(user_msg),
                {
                    "role": "AXGroup",
                    "children": [
                        {"role": "AXHeading", "title": "Agent working", "children": []},
                        {"role": "AXStaticText", "value": body_line, "children": []},
                    ],
                },
            ],
        )
        obs_wait = self._run_observer_with_fixture(working_snap)
        self.assertEqual(obs_wait.returncode, 0)
        self.assertEqual(json.loads(obs_wait.stdout)["status"], "waiting")
        self.assertEqual(json.loads(obs_wait.stdout)["reason"], "agent_working")
        self.assertEqual(
            timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
            "not_running",
        )

        # 3. Wrong conversation (even with sidebar link to target conv) -> waits
        wrong_conv_snap = _make_ax_snapshot(
            "http://127.0.0.1:54679/c/conv-WRONG",
            [
                _make_ax_user_block(user_msg),
                _make_ax_assistant_block(
                    ["PRIVATE_QUIZ_CONTENT_XYZ", "1. 1+1=?", "[quiz-timer:20]"],
                    relative_time="just now",
                ),
            ],
            sidebar_link_url=f"http://127.0.0.1:54679/c/{conv_id}",
        )
        obs_wrong = self._run_observer_with_fixture(wrong_conv_snap)
        self.assertEqual(json.loads(obs_wrong.stdout)["reason"], "wrong_conversation_url")
        self.assertEqual(
            timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
            "not_running",
        )

        # 4. Off-screen action buttons -> waits (viewport intersection check)
        offscreen_snap = _make_ax_snapshot(
            f"http://127.0.0.1:54679/c/{conv_id}",
            [
                _make_ax_user_block(user_msg),
                _make_ax_assistant_block(
                    ["PRIVATE_QUIZ_CONTENT_XYZ", "1. 1+1=?", "[quiz-timer:20]"],
                    relative_time="just now",
                    button_frame=OFFSCREEN_BTN_RECT,
                ),
            ],
        )
        obs_offscreen = self._run_observer_with_fixture(offscreen_snap)
        self.assertEqual(json.loads(obs_offscreen.stdout)["reason"], "action_buttons_not_visible")
        self.assertEqual(
            timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
            "not_running",
        )

        # 5. Diagnose mode evaluates as ready WITHOUT consuming pending or starting timer
        ready_snap = _make_ax_snapshot(
            f"http://127.0.0.1:54679/c/{conv_id}?tab=1",
            [
                _make_ax_user_block(user_msg),
                _make_ax_assistant_block(
                    ["PRIVATE_QUIZ_CONTENT_XYZ", "1. 1+1=?", "[quiz-timer:20]"],
                    relative_time="9m ago",
                ),
            ],
        )
        obs_diag = self._run_observer_with_fixture(ready_snap, mode="--diagnose", headless=False)
        self.assertEqual(obs_diag.returncode, 0)
        self.assertEqual(json.loads(obs_diag.stdout)["status"], "ready_diagnose_only")
        self.assertIsNotNone(timer_control.read_pending_start(runtime_dir=self.runtime_dir))
        self.assertEqual(
            timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
            "not_running",
        )

        # 6. Once rendered with real AX shape (relative time + AXCheckBox/AXToggle + visible frame),
        # observer atomically consumes pending_start.json and launches FULL 20s duration!
        obs_go = self._run_observer_with_fixture(ready_snap, mode="--once", headless=True)
        self.assertEqual(obs_go.returncode, 0)
        go_report = json.loads(obs_go.stdout)
        self.assertEqual(go_report["status"], "triggered")
        self.assertEqual(go_report["controller_status"], "started")
        self.assertIsNone(timer_control.read_pending_start(runtime_dir=self.runtime_dir))

        st1 = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st1["status"], "running")
        pid1 = st1["response"]["pid"]
        gen1 = st1["response"]["generation"]
        rem1 = st1["response"]["remaining_seconds"]
        self.assertGreater(rem1, 18.0, "Observer must launch full original 20s duration")

        # 7. Replaying SAME Stop payload after 1.1s MUST NOT re-queue or reset timer!
        time.sleep(1.1)
        proc_dup = self._run_agy_hook_subprocess(payload)
        self.assertEqual(proc_dup.returncode, 0)
        self.assertIsNone(timer_control.read_pending_start(runtime_dir=self.runtime_dir))
        st_after_dup = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st_after_dup["response"]["pid"], pid1)
        self.assertEqual(st_after_dup["response"]["generation"], gen1)
        self.assertLess(st_after_dup["response"]["remaining_seconds"], rem1 - 0.7)

        # 8. Different valid turn (Turn 2) reuses the SAME single PID and replaces countdown!
        now2 = datetime.now(timezone.utc)
        user_msg2 = "Give me another 40-second timed test"
        body2 = "2. 3+5=?"
        quiz2 = f"{body2}\n[quiz-timer:40]"
        transcript2 = _write_synthetic_transcript(
            self.brain_root,
            conv_id,
            [
                {
                    "step_index": 0,
                    "type": "USER_INPUT",
                    "source": "USER_EXPLICIT",
                    "status": "DONE",
                    "created_at": _iso_utc(now - timedelta(seconds=5)),
                    "content": user_msg,
                },
                {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "source": "MODEL",
                    "status": "DONE",
                    "created_at": _iso_utc(now - timedelta(seconds=1)),
                    "content": secret_quiz,
                },
                {
                    "step_index": 2,
                    "type": "USER_INPUT",
                    "source": "USER_EXPLICIT",
                    "status": "DONE",
                    "created_at": _iso_utc(now2 - timedelta(seconds=2)),
                    "content": user_msg2,
                },
                {
                    "step_index": 3,
                    "type": "PLANNER_RESPONSE",
                    "source": "MODEL",
                    "status": "DONE",
                    "created_at": _iso_utc(now2 - timedelta(seconds=1)),
                    "content": quiz2,
                },
            ],
        )
        proc2 = self._run_agy_hook_subprocess(
            self._make_stop_payload(conv_id, transcript2, user_msg2)
        )
        self.assertEqual(proc2.returncode, 0)

        snap_turn2 = _make_ax_snapshot(
            f"http://127.0.0.1:54679/c/{conv_id}",
            [
                _make_ax_user_block(user_msg),
                _make_ax_assistant_block(
                    ["PRIVATE_QUIZ_CONTENT_XYZ", "1. 1+1=?", "[quiz-timer:20]"],
                    relative_time="1m ago",
                ),
                _make_ax_user_block(user_msg2),
                _make_ax_assistant_block([body2, "[quiz-timer:40]"], relative_time="just now"),
            ],
        )
        obs_go2 = self._run_observer_with_fixture(snap_turn2, mode="--once", headless=True)
        self.assertEqual(obs_go2.returncode, 0)
        self.assertEqual(json.loads(obs_go2.stdout)["controller_status"], "replaced")

        st2 = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st2["response"]["pid"], pid1, "Must reuse single timer PID")
        self.assertEqual(st2["response"]["generation"], gen1 + 1)
        self.assertGreater(st2["response"]["remaining_seconds"], 36.0)

    def test_aba_pending_token_prevents_old_receipt_from_consuming_reused_seq(self) -> None:
        binding1 = {
            "step_index": 1,
            "step_created_at": "2026-12-07T23:30:00Z",
            "exact_user_turn_count": 1,
            "last_user_digest": "a" * 64,
            "reply_full_digest": "b" * 64,
            "reply_body_digest": "c" * 64,
        }
        q1 = timer_control.submit_pending_start(
            duration_seconds=15,
            conversation_id="conv-aba",
            dedupe_key="v1:agy_stop:aba-1",
            turn_binding=binding1,
            runtime_dir=self.runtime_dir,
        )
        self.assertTrue(q1["ok"])
        seq1 = q1["pending"]["pending_seq"]
        tok1 = q1["pending"]["request_token"]
        self.assertEqual(seq1, 1)

        # Consume slot #1 -> deletes pending_start.json
        c1 = timer_control.consume_pending_start(
            expected_seq=seq1,
            expected_token=tok1,
            runtime_dir=self.runtime_dir,
            binary_path=BIN_PATH,
            headless=True,
        )
        self.assertTrue(c1["ok"])
        self.assertEqual(c1["status"], "started")

        # Enqueue slot #2 -> pending_seq resets to 1, BUT request_token is brand-new!
        q2 = timer_control.submit_pending_start(
            duration_seconds=45,
            conversation_id="conv-aba",
            dedupe_key="v1:agy_stop:aba-2",
            turn_binding=binding1,
            runtime_dir=self.runtime_dir,
        )
        self.assertTrue(q2["ok"])
        seq2 = q2["pending"]["pending_seq"]
        tok2 = q2["pending"]["request_token"]
        self.assertEqual(seq2, 1, "Expected seq reuse after deletion to test ABA defense")
        self.assertNotEqual(tok2, tok1)

        # Stale receipt (seq=1, tok=tok1) MUST NOT consume or discard slot #2!
        stale_consume = timer_control.consume_pending_start(
            expected_seq=seq1,
            expected_token=tok1,
            runtime_dir=self.runtime_dir,
            binary_path=BIN_PATH,
            headless=True,
        )
        self.assertFalse(stale_consume["ok"])
        self.assertEqual(stale_consume["status"], "token_mismatch")

        stale_discard = timer_control.discard_expired_pending(
            expected_seq=seq1,
            expected_token=tok1,
            runtime_dir=self.runtime_dir,
            now_epoch=time.time() + 1000.0,
        )
        self.assertEqual(stale_discard["status"], "token_mismatch")

        # Slot #2 must still exist intact with tok2!
        still_there = timer_control.read_pending_start(runtime_dir=self.runtime_dir)
        self.assertIsNotNone(still_there)
        self.assertEqual(still_there["request_token"], tok2)

    def test_fixture_rejected_for_non_headless_gui_launch(self) -> None:
        snap = _make_ax_snapshot("http://127.0.0.1:54679/c/conv-x", [])
        proc = self._run_observer_with_fixture(snap, mode="--once", headless=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--fixture is only permitted", proc.stderr)

    def test_check_status_and_canonical_non_headless_runtime_dir(self) -> None:
        proc = subprocess.run(
            [str(OBSERVER_BIN_PATH), "--check-status"],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        out = json.loads(proc.stdout)
        self.assertEqual(out["platform"], "macos")
        self.assertEqual(out["target_bundle_id"], "com.google.GeminiMacOS")
        self.assertIn("ax_trusted", out)
        self.assertIn("status", out)

        # Non-headless mode always normalizes to per-user canonical runtime directory
        old_env = os.environ.get("QUIZ_TIMER_RUNTIME_DIR")
        try:
            os.environ["QUIZ_TIMER_RUNTIME_DIR"] = "/tmp/qt-should-be-ignored-for-gui"
            resolved = timer_control.default_runtime_dir(headless=False)
            self.assertEqual(resolved, timer_control.canonical_runtime_dir())
        finally:
            if old_env is None:
                os.environ.pop("QUIZ_TIMER_RUNTIME_DIR", None)
            else:
                os.environ["QUIZ_TIMER_RUNTIME_DIR"] = old_env

    def test_old_markers_wrong_termination_stale_time_and_malformed_rejected(self) -> None:
        now = datetime.now(timezone.utc)
        conv_id = "conv-reject-cases"

        # Case 1: Old marker in earlier turn, current turn has no marker
        t1 = _write_synthetic_transcript(
            self.brain_root,
            conv_id,
            [
                {
                    "step_index": 0,
                    "type": "USER_INPUT",
                    "source": "USER_EXPLICIT",
                    "status": "DONE",
                    "created_at": _iso_utc(now - timedelta(seconds=30)),
                    "content": "Create a 20-minute quiz",
                },
                {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "source": "MODEL",
                    "status": "DONE",
                    "created_at": _iso_utc(now - timedelta(seconds=25)),
                    "content": "Old questions\n[quiz-timer:1200]",
                },
                {
                    "step_index": 2,
                    "type": "USER_INPUT",
                    "source": "USER_EXPLICIT",
                    "status": "DONE",
                    "created_at": _iso_utc(now - timedelta(seconds=5)),
                    "content": "Please explain question 1",
                },
                {
                    "step_index": 3,
                    "type": "PLANNER_RESPONSE",
                    "source": "MODEL",
                    "status": "DONE",
                    "created_at": _iso_utc(now - timedelta(seconds=1)),
                    "content": "Here is the explanation for question 1...",
                },
            ],
        )
        self._run_agy_hook_subprocess(
            self._make_stop_payload(conv_id, t1, "Please explain question 1")
        )
        self.assertIsNone(timer_control.read_pending_start(runtime_dir=self.runtime_dir))

        # Case 2: Stale timestamp (10 minutes old) -> rejected
        t3 = _write_synthetic_transcript(
            self.brain_root,
            conv_id,
            [
                {
                    "step_index": 0,
                    "type": "USER_INPUT",
                    "source": "USER_EXPLICIT",
                    "status": "DONE",
                    "created_at": _iso_utc(now - timedelta(minutes=11)),
                    "content": "Old historical quiz",
                },
                {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "source": "MODEL",
                    "status": "DONE",
                    "created_at": _iso_utc(now - timedelta(minutes=10)),
                    "content": "Old historical questions\n[quiz-timer:30]",
                },
            ],
        )
        self._run_agy_hook_subprocess(self._make_stop_payload(conv_id, t3, "Old historical quiz"))
        self.assertIsNone(timer_control.read_pending_start(runtime_dir=self.runtime_dir))

        # Case 3: Wrong termination / not fullyIdle / error / mismatched lastUserInput
        t4 = _write_synthetic_transcript(
            self.brain_root,
            conv_id,
            [
                {
                    "step_index": 0,
                    "type": "USER_INPUT",
                    "source": "USER_EXPLICIT",
                    "status": "DONE",
                    "created_at": _iso_utc(now - timedelta(seconds=3)),
                    "content": "Actual current input",
                },
                {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "source": "MODEL",
                    "status": "DONE",
                    "created_at": _iso_utc(now - timedelta(seconds=1)),
                    "content": "Questions\n[quiz-timer:30]",
                },
            ],
        )
        bad_payloads = [
            self._make_stop_payload(conv_id, t4, "Actual current input", fully_idle=False),
            self._make_stop_payload(
                conv_id, t4, "Actual current input", termination_reason="MAX_INVOCATIONS"
            ),
            self._make_stop_payload(
                conv_id, t4, "Actual current input", termination_reason="ERROR"
            ),
            self._make_stop_payload(conv_id, t4, "Actual current input", error="timeout"),
            self._make_stop_payload(conv_id, t4, "Mismatched user input"),
        ]
        for bad in bad_payloads:
            with self.subTest(bad=bad):
                proc = self._run_agy_hook_subprocess(bad)
                self.assertEqual(proc.returncode, 0)
                self.assertIsNone(timer_control.read_pending_start(runtime_dir=self.runtime_dir))

    def test_path_escape_other_conversation_and_symlinks_rejected(self) -> None:
        now = datetime.now(timezone.utc)
        other_conv = "conv-other-session"
        valid_records = [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "status": "DONE",
                "created_at": _iso_utc(now - timedelta(seconds=3)),
                "content": "Give me a timed quiz",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "status": "DONE",
                "created_at": _iso_utc(now - timedelta(seconds=1)),
                "content": "Questions\n[quiz-timer:30]",
            },
        ]
        other_transcript = _write_synthetic_transcript(self.brain_root, other_conv, valid_records)

        # Cross-conversation mismatch
        self._run_agy_hook_subprocess(
            self._make_stop_payload("conv-current", other_transcript, "Give me a timed quiz")
        )
        self.assertIsNone(timer_control.read_pending_start(runtime_dir=self.runtime_dir))

        # Path traversal `..`
        escaped_path = (
            self.brain_root
            / "conv-current"
            / ".."
            / other_conv
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        )
        self._run_agy_hook_subprocess(
            self._make_stop_payload("conv-current", escaped_path, "Give me a timed quiz")
        )
        self.assertIsNone(timer_control.read_pending_start(runtime_dir=self.runtime_dir))

        # Symlink at transcript.jsonl
        sym_conv = "conv-symlink-file"
        sym_logs = self.brain_root / sym_conv / ".system_generated" / "logs"
        sym_logs.mkdir(parents=True, exist_ok=True)
        sym_transcript = sym_logs / "transcript.jsonl"
        os.symlink(other_transcript, sym_transcript)
        self._run_agy_hook_subprocess(
            self._make_stop_payload(sym_conv, sym_transcript, "Give me a timed quiz")
        )
        self.assertIsNone(timer_control.read_pending_start(runtime_dir=self.runtime_dir))

    def test_truncated_large_transcript_fails_closed(self) -> None:
        now = datetime.now(timezone.utc)
        conv_id = "conv-large-fail-closed"
        padding = "X" * 4096
        records = [
            {
                "step_index": i,
                "type": "TOOL_RESULT",
                "source": "SYSTEM",
                "status": "DONE",
                "created_at": _iso_utc(now - timedelta(minutes=5)),
                "content": padding,
            }
            for i in range(80)
        ]
        records.append(
            {
                "step_index": 80,
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "status": "DONE",
                "created_at": _iso_utc(now - timedelta(seconds=3)),
                "content": "Start a 30-second drill",
            }
        )
        records.append(
            {
                "step_index": 81,
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "status": "DONE",
                "created_at": _iso_utc(now - timedelta(seconds=1)),
                "content": "New questions:\n[quiz-timer:30]",
            }
        )
        transcript = _write_synthetic_transcript(self.brain_root, conv_id, records)
        self.assertGreater(transcript.stat().st_size, agy_stop.MAX_TAIL_BYTES)

        # Must fail closed (not queue pending_start.json) when full turn count cannot be verified
        proc = self._run_agy_hook_subprocess(
            self._make_stop_payload(conv_id, transcript, "Start a 30-second drill")
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIsNone(timer_control.read_pending_start(runtime_dir=self.runtime_dir))

    def test_real_antigravity_user_request_envelope_fixture_and_boundary_checks(self) -> None:
        now = datetime.now(timezone.utc)
        conv_id = "conv-real-envelope"
        wrapped_user_content = (
            "<USER_REQUEST>\n"
            "10秒测试\n"
            "</USER_REQUEST>\n"
            "<ADDITIONAL_METADATA>\n"
            f"The current local time is: {_iso_utc(now)}.\n"
            "</ADDITIONAL_METADATA>"
        )

        # 1. Valid official wrapped envelope matching lastUserInput="10秒测试" -> queues & observer triggers
        transcript = _write_synthetic_transcript(
            self.brain_root,
            conv_id,
            [
                {
                    "step_index": 0,
                    "type": "USER_INPUT",
                    "source": "USER_EXPLICIT",
                    "status": "DONE",
                    "created_at": _iso_utc(now - timedelta(seconds=3)),
                    "content": wrapped_user_content,
                },
                {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "source": "MODEL",
                    "status": "DONE",
                    "created_at": _iso_utc(now - timedelta(seconds=1)),
                    "content": "10 秒小测验：\n1. 2+2=?\n[quiz-timer:10]",
                },
            ],
        )
        proc = self._run_agy_hook_subprocess(
            self._make_stop_payload(conv_id, transcript, "10秒测试")
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout), {"decision": "allow"})

        snap = _make_ax_snapshot(
            f"http://127.0.0.1:54679/c/{conv_id}",
            [
                _make_ax_user_block("10秒测试"),
                _make_ax_assistant_block(
                    ["10 秒小测验：", "1. 2+2=?", "[quiz-timer:10]"],
                    relative_time="just now",
                ),
            ],
        )
        obs = self._run_observer_with_fixture(snap, mode="--once", headless=True)
        self.assertEqual(obs.returncode, 0)
        self.assertEqual(json.loads(obs.stdout)["controller_status"], "started")
        st = timer_control.query_status(runtime_dir=self.runtime_dir)
        self.assertEqual(st["status"], "running")

        timer_control.cancel_timer(runtime_dir=self.runtime_dir)
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            if timer_control.query_status(runtime_dir=self.runtime_dir)["status"] == "not_running":
                break
            time.sleep(0.02)

        # 2. Malformed / unclosed envelopes -> rejected
        malformed_envelopes = [
            "<USER_REQUEST>\n10秒测试",
            "<USER_REQUEST>10秒测试</USER_REQUEST>",
            "<USER_REQUEST>\n10秒测试\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nThe current local time is: now.",
            "<USER_REQUEST>\n10秒测试\n</USER_REQUEST>\nunexpected trailing text",
        ]
        for idx, bad_env in enumerate(malformed_envelopes):
            with self.subTest(bad_env=bad_env):
                self.assertIsNone(agy_stop.extract_user_input_text(bad_env))
                cid = f"conv-bad-env-{idx}"
                t_bad = _write_synthetic_transcript(
                    self.brain_root,
                    cid,
                    [
                        {
                            "step_index": 0,
                            "type": "USER_INPUT",
                            "source": "USER_EXPLICIT",
                            "status": "DONE",
                            "created_at": _iso_utc(now - timedelta(seconds=3)),
                            "content": bad_env,
                        },
                        {
                            "step_index": 1,
                            "type": "PLANNER_RESPONSE",
                            "source": "MODEL",
                            "status": "DONE",
                            "created_at": _iso_utc(now - timedelta(seconds=1)),
                            "content": "题目\n[quiz-timer:10]",
                        },
                    ],
                )
                self._run_agy_hook_subprocess(self._make_stop_payload(cid, t_bad, "10秒测试"))
                self.assertIsNone(timer_control.read_pending_start(runtime_dir=self.runtime_dir))


class TestLocalStdioMCPServer(unittest.TestCase):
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

    def _spawn_mcp(self) -> subprocess.Popen:
        env = os.environ.copy()
        env["QUIZ_TIMER_RUNTIME_DIR"] = str(self.runtime_dir)
        env["QUIZ_TIMER_HEADLESS"] = "1"
        return subprocess.Popen(
            [sys.executable, str(MCP_DIR / "quiz_timer_mcp.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )

    def _rpc(self, proc: subprocess.Popen, payload: dict) -> dict:
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        proc.stdin.flush()
        line = proc.stdout.readline()
        self.assertTrue(line, "Expected JSON-RPC response line from MCP server")
        return json.loads(line)

    def test_protocol_negotiation_tools_list_call_duration_only_and_idempotency(self) -> None:
        proc = self._spawn_mcp()
        try:
            # 0. Pre-initialization guard
            self.assertEqual(quiz_timer_mcp.DEFAULT_PROTOCOL_VERSION, "2025-11-25")
            pre_init_call = self._rpc(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 0,
                    "method": "tools/call",
                    "params": {
                        "name": "start_quiz_timer",
                        "arguments": {"duration_seconds": 15},
                    },
                },
            )
            self.assertEqual(pre_init_call["error"]["code"], -32002)
            self.assertEqual(
                timer_control.query_status(runtime_dir=self.runtime_dir)["status"],
                "not_running",
            )

            assert proc.stdin is not None
            proc.stdin.write(
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
            )
            proc.stdin.flush()

            # 1. Verify protocol negotiation (2025-11-25 preferred)
            for idx, ver in enumerate(quiz_timer_mcp.SUPPORTED_PROTOCOL_VERSIONS, start=1):
                resp = self._rpc(
                    proc,
                    {
                        "jsonrpc": "2.0",
                        "id": idx,
                        "method": "initialize",
                        "params": {"protocolVersion": ver},
                    },
                )
                self.assertEqual(resp["result"]["protocolVersion"], ver)

            resp_fb = self._rpc(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "initialize",
                    "params": {"protocolVersion": "2026-99-99"},
                },
            )
            self.assertEqual(resp_fb["result"]["protocolVersion"], "2025-11-25")

            half_init = self._rpc(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 101,
                    "method": "tools/call",
                    "params": {
                        "name": "start_quiz_timer",
                        "arguments": {"duration_seconds": 15},
                    },
                },
            )
            self.assertEqual(half_init["error"]["code"], -32002)

            proc.stdin.write(
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
            )
            proc.stdin.flush()

            # 2. tools/list: only duration_seconds required; request_id optional
            list_resp = self._rpc(proc, {"jsonrpc": "2.0", "id": 12, "method": "tools/list"})
            tool = list_resp["result"]["tools"][0]
            self.assertEqual(tool["name"], "start_quiz_timer")
            self.assertEqual(tool["inputSchema"]["required"], ["duration_seconds"])
            self.assertIn("request_id", tool["inputSchema"]["properties"])

            # 3. Invalid durations / invalid optional request_id / extra keys rejected
            invalid_arg_sets = [
                {"duration_seconds": 0},
                {"duration_seconds": -10},
                {"duration_seconds": 10801},
                {"duration_seconds": 12.5},
                {"duration_seconds": "60"},
                {"duration_seconds": True},
                {"duration_seconds": False},
                {"duration_seconds": 60, "request_id": ""},
                {"duration_seconds": 60, "request_id": "   "},
                {"duration_seconds": 60, "title": "not-allowed"},
            ]
            for offset, bad_args in enumerate(invalid_arg_sets, start=20):
                with self.subTest(bad_args=bad_args):
                    call_resp = self._rpc(
                        proc,
                        {
                            "jsonrpc": "2.0",
                            "id": offset,
                            "method": "tools/call",
                            "params": {"name": "start_quiz_timer", "arguments": bad_args},
                        },
                    )
                    self.assertTrue(call_resp["result"]["isError"])

            # 4. Explicit manual start with duration_seconds ONLY (no request_id needed!)
            call_manual = self._rpc(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 60,
                    "method": "tools/call",
                    "params": {
                        "name": "start_quiz_timer",
                        "arguments": {"duration_seconds": 25},
                    },
                },
            )
            self.assertFalse(call_manual["result"]["isError"])
            body_manual = json.loads(call_manual["result"]["content"][0]["text"])
            self.assertTrue(body_manual["ok"])
            self.assertEqual(body_manual["status"], "started")
            self.assertNotIn("request_id", body_manual)

            st1 = timer_control.query_status(runtime_dir=self.runtime_dir)
            self.assertEqual(st1["status"], "running")
            pid1 = st1["response"]["pid"]

            # 5. Backward-compatible optional request_id replaces & deduplicates on same PID
            call_id1 = self._rpc(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 61,
                    "method": "tools/call",
                    "params": {
                        "name": "start_quiz_timer",
                        "arguments": {"duration_seconds": 40, "request_id": "quiz-mcp-req-1"},
                    },
                },
            )
            self.assertEqual(
                json.loads(call_id1["result"]["content"][0]["text"])["status"],
                "replaced",
            )
            st2 = timer_control.query_status(runtime_dir=self.runtime_dir)
            self.assertEqual(st2["response"]["pid"], pid1)
            gen2 = st2["response"]["generation"]
            rem2 = st2["response"]["remaining_seconds"]

            time.sleep(1.1)
            call_dup = self._rpc(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 62,
                    "method": "tools/call",
                    "params": {
                        "name": "start_quiz_timer",
                        "arguments": {"duration_seconds": 40, "request_id": "quiz-mcp-req-1"},
                    },
                },
            )
            self.assertEqual(
                json.loads(call_dup["result"]["content"][0]["text"])["status"],
                "duplicate",
            )
            st3 = timer_control.query_status(runtime_dir=self.runtime_dir)
            self.assertEqual(st3["response"]["pid"], pid1)
            self.assertEqual(st3["response"]["generation"], gen2)
            self.assertLess(st3["response"]["remaining_seconds"], rem2 - 0.7)
        finally:
            if proc.stdin:
                proc.stdin.close()
            proc.wait(timeout=3.0)
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                stderr_text = proc.stderr.read()
                proc.stderr.close()
                self.assertEqual(stderr_text, "", f"Unexpected MCP stderr: {stderr_text}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
