---
name: run-timed-quiz
description: >-
  Deliver a complete, ready-to-start timed quiz or timed practice set without answers and
  schedule or start the local macOS or Windows floating countdown timer across any model or host.
  Trigger for Chinese or English requests such as 限时练习, 限时测验, 计时刷题, 限时测试,
  定时模拟, 倒计时做题, timed quiz, timed practice, timed test, timed exam, or countdown drill.
---

# Run Timed Quiz (Cross-Model Timed Practice Skill)

This skill is model-agnostic and works with any model or host that supports Agent Skills on macOS or Windows. Core goal: when a user requests a timed quiz or timed practice set, deliver a complete set of questions without answers and start the single native floating countdown HUD via the cleanest available local path (full original duration, auto-hides/closes when done, never auto-submits).

---

## 1. Trigger Preconditions and Forbidden Scenarios

Schedule or start the timer **ONLY when ALL of the following conditions are met**:

1. **An explicit, concrete duration is established**:
   - The user explicitly provides a duration (convert natural-language expressions such as `"20 seconds"`, `"5 minutes"`, `"20 秒"`, or `"5 分钟"` into a positive integer number of seconds `1..10800`);
   - If the user asks for a timed quiz **without specifying a concrete duration**, propose a specific duration first and wait for confirmation—never choose a duration unilaterally and start the timer immediately.
2. **A complete set of questions without answers is about to be (or has been) delivered**: the prompts are clear and complete, with **no answers or solutions included**.

**Strictly forbidden scenarios**: explaining solutions, revealing answers, grading, reviewing completed quizzes, generating untimed practice questions, discussing quiz plans, showing format examples, paraphrasing past time limits, or proceeding before a concrete duration is confirmed.

---

## 2. Choose One Path Based on Host Capabilities (Never Double-Trigger)

### Path 1 (Default Preferred When No Verified Stop Hook Is Enabled): Host Can Execute Local Commands (No Hooks, No Accessibility Permissions)

Applies to environments that can run local commands directly, such as a local macOS or Windows desktop workspace:

1. Plan a complete set of short timed quiz questions (without answers) first.
2. As the **very last step** before outputting your final reply, invoke the fast local command **once** to schedule a fixed-delay countdown (default delay is 10 seconds; pass `--delay 5` explicitly when short questions need the HUD sooner; supports `1..60` seconds). Note that this fixed delay is an **estimate**, not verified frontend render completion:
   - **macOS**:
     ```bash
     /usr/bin/python3 hooks/timer_control.py --schedule <positive-integer-seconds>
     ```
   - **Windows (PowerShell — standalone executable, no Python required, or via `hooks/timer_control.py`)**:
     ```powershell
     .\quiz-timer.exe --schedule <positive-integer-seconds>
     # Or with Python controller:
     python hooks\timer_control.py --schedule <positive-integer-seconds>
     ```
   - Example: for a 5-minute quiz, pass `--schedule 300` (default 10s delay); for short questions, explicitly pass `--schedule 300 --delay 5`.
   - The command returns `scheduled` immediately (the single native host waits silently in the background without blocking the conversation); once the delay elapses, the floating HUD appears and counts down from the full original duration.
3. Immediately after the command returns, **output the complete questions (without answers)**:
   - If you mention when the timer will appear, say only that `"the floating timer will appear shortly"` or `"it will start automatically about 10 seconds after scheduling"` (noting it is a fixed-delay estimate)—**do NOT** claim `"you still have to wait a full 10 seconds"` (because scheduling ran before the reply finished rendering).
   - If the schedule command fails, exits non-zero, or returns non-`ok`, **never assume a timer is running**: **state honestly that the timer could not be started automatically** and ask the user to start their local timer (`.\quiz-timer.exe --duration <seconds>` on Windows or system Clock) manually—never pretend it was scheduled.
4. **Hard prohibitions**:
   - **Do NOT** call any other tool or query command (such as `--status`) after calling `--schedule`;
   - **Do NOT** output the legacy `[quiz-timer:...]` marker on the final line of your reply (to avoid double-triggering any Stop hook);
   - **Do NOT** pretend to know the exact moment the frontend finishes rendering (the fixed delay is an estimate + full-duration countdown).

### Path 2 (Optional Compatibility): Local MCP Tool `start_quiz_timer` Only (No Direct Command Execution)

- **Question-delivery turn**: output all questions completely (without answers), do NOT call the tool and do NOT output any marker, and ask the user to reply `"start"` (or `"开始"`) once they have read the instructions.
- **Start turn**: ONLY after receiving an explicit `"start"` / `"开始"` confirmation on the next turn, call `start_quiz_timer(duration_seconds=<positive-integer-seconds>)` once. If the tool returns an error (`isError: true` or `ok: false`), state honestly that the timer did not start and suggest the manual fallback.

### Path 3 (Optional Compatibility): Workspace Has an Explicitly Enabled Verified Stop Hook (e.g., Codex / Claude Code, or macOS Optional Gemini AX Mode)

- **ONLY when a post-response Stop hook is explicitly configured, verified for this OS/client, and enabled in the workspace AND Path 1 is not used**, append `[quiz-timer:<positive-integer-seconds>]` on its own unindented final line of the complete question-delivery reply (without answers).
- When using Path 3, **do NOT** also call `--schedule` or `start_quiz_timer` (never double-trigger).
- **Do NOT** claim post-reply Stop hook completion in clients where hook support is unverified (for example, Gemini/Antigravity on Windows).

### Path 4: Plain-Text or Cloud-Only Host Without Local Execution

- Output the complete questions (without answers) normally; **do NOT** emit machine markers and **do NOT** pretend a local floating timer was started. Tell the user honestly that the current environment cannot control a local floating timer and ask them to use their local timer (`quiz-timer.exe --duration <seconds>` on Windows, or their system Clock/Timer app) manually.

---

## 3. Delivery and Wrap-Up

- Clearly state the number of questions, time limit, and how to respond, **without including answers**.
- When time runs out, the floating HUD stops and hides/closes automatically and **never auto-submits**; never trigger the timer during grading or review turns after the user submits answers.
