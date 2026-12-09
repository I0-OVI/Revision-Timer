# Quiz Timer (Native macOS Floating Countdown Timer for Timed Practice)

A zero-dependency native macOS floating countdown timer. **The default recommended workflow is a fixed-delay local command (no hooks, no Accessibility permissions, no screen reading)**: after preparing a complete set of short quiz questions, the AI calls `--schedule <seconds>` once right before outputting the final reply. The command immediately returns `scheduled`, while a single Swift instance waits silently in the background for a default of 10 seconds (explicit `--delay 5` or `1..60` seconds supported). When the delay elapses, a floating HUD automatically appears in the top-right corner of the active display and counts down from the **full original duration**, stopping and hiding automatically at `00:00` without stealing focus, showing a Dock icon, or auto-submitting answers.

---

## Primary Usage (No Hooks / No Accessibility Permissions)

### 1. Build the Native Binaries (One-Time Setup)

```bash
bash scripts/build.sh
```

Build outputs: `bin/Quiz Timer.app` (local `LSUIElement` desktop receiver with no Dock icon), `bin/quiz-timer` (headless testing and CLI binary), and `bin/quiz-timer-observer` (for the optional compatibility path). The build does not modify global settings and prefers `/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk` (falling back to `MacOSX.sdk`) with `-target arm64-apple-macosx14.0`.

### 2. Desktop Receiver (One-Time Open for Sandboxed Hosts) and Fixed-Delay Countdown

If AI commands run inside a sandbox without a graphical session (for example, Gemini's default sandbox), open the local desktop receiver **once without activating it** in your macOS desktop session so it can receive private file IPC (no login item, no global install, no Dock icon):

```bash
# Open the local LSUIElement desktop receiver once (stays hidden and idle until triggered)
open -g "bin/Quiz Timer.app"

# Quit the desktop receiver when no longer needed
/usr/bin/python3 hooks/timer_control.py --quit
```

If the desktop receiver is not running and the host cannot invoke Launch Services or access WindowServer, the command explicitly returns `gui_app_not_running` or `window_server_unavailable` instead of faking a bare GUI launch.

```bash
# Show the top-right HUD after the default 10-second delay and count down the full 300s (05:00)
/usr/bin/python3 hooks/timer_control.py --schedule 300

# Explicitly specify a 5-second delay for short questions
/usr/bin/python3 hooks/timer_control.py --schedule 300 --delay 5

# Inspect current state and real WindowServer visibility (idle / scheduled / running / not_running)
/usr/bin/python3 hooks/timer_control.py --status

# Cancel a scheduled or running timer
/usr/bin/python3 hooks/timer_control.py --cancel
```

Key behaviors:
- `--schedule` returns `{"ok": true, "status": "scheduled", ...}` within milliseconds; the single Swift instance waits inside its own main run loop with no background `sleep` shell, no turn blocking, and no second GUI process.
- During the delay, the floating window stays hidden and the countdown duration is untouched. Once the delay finishes, the HUD appears in the top-right corner of the display currently containing the mouse pointer (using `.canJoinAllApplications` for cross-app full-screen / Stage Manager compatibility, re-presenting the same panel on Space or display changes) and counts down from the full original duration.
- All non-`--headless` production invocations (`--schedule`, `--duration`, demo, MCP, compatibility hooks) normalize to the single per-user private runtime directory `/tmp/quiz-timer-<uid>` (`0700`) and share one `gui.lock`, guaranteeing at most one floating HUD at a time.
- New requests replace prior state: `active -> scheduled` (immediately hides the HUD and waits for the new delay), `scheduled -> scheduled` (overwrites the pending schedule), `scheduled -> active` (starts immediately), and `cancel` (cancels the current timer; the desktop receiver returns to hidden `idle`).

### 3. Verification Commands, 5-Second Demo, and Automated Tests

```bash
# 1) Confirm the desktop receiver is online and connected to WindowServer
#    (expected: status="idle", window_server_available=true)
/usr/bin/python3 hooks/timer_control.py --status

# 2) Short-delay verification (expected: immediate "scheduled"; after 5s, --status shows
#    state="running", hud_visible=true, visibility.appkit_visible=true,
#    visibility.appkit_on_active_space=true, visibility.cg_on_screen=true;
#    after finishing, visibility.ever_confirmed_visible=true is preserved)
/usr/bin/python3 hooks/timer_control.py --schedule 10 --delay 5

# 3) Standalone 5-second immediate visual demo
bash scripts/demo.sh

# 4) Run full build + SwiftCoreTests + SwiftObserverTests + all Python regression tests
bash scripts/run_tests.sh
```

---

## Cross-Model Skill and Optional Compatibility Paths

- **Cross-Model Skill**: [integrations/skills/run-timed-quiz/SKILL.md](integrations/skills/run-timed-quiz/SKILL.md)
  - Default preferred path: when local command execution is available, call `--schedule <seconds>` once and immediately output the complete questions (without answers)—no legacy markers, no follow-up queries, and no double triggering.
  - Plain-text or cloud-only hosts without local execution capabilities honestly instruct the user to use their system timer.
- **Optional Compatibility Paths (manual opt-in only; all disabled by default)**:
  - **Explicit Manual Local stdio MCP**: [mcp/quiz_timer_mcp.py](mcp/quiz_timer_mcp.py) and template [templates/mcp/mcp_config.json](templates/mcp/mcp_config.json) (prefers protocol `2025-11-25`, exposes `start_quiz_timer(duration_seconds)`, and is only called on the next turn after the user explicitly confirms `"start"` / `"开始"`).
  - **Standalone Codex Stop Hook**: [hooks/session_start.py](hooks/session_start.py), [hooks/stop_quiz_timer.py](hooks/stop_quiz_timer.py), and templates [templates/hooks/hooks.json](templates/hooks/hooks.json), [templates/plugin/](templates/plugin/.codex-plugin/plugin.json).
  - **Optional Antigravity Stop + macOS AX Observer**: [hooks/antigravity_stop_quiz_timer.py](hooks/antigravity_stop_quiz_timer.py), `bin/quiz-timer-observer`, and templates [templates/antigravity/](templates/antigravity/hooks.json) (if opting into this mode, manually grant Accessibility permission to `bin/quiz-timer-observer` and start `--watch` manually; never combine with `--schedule` to avoid double triggering).

---

## Scope and Limitations

- Does not modify global settings, write to `.agents`/`.codex` or `~/.gemini/`, install or trust active hooks, or transmit/log chat content.
- Currently macOS-only (no Windows implementation and no global installer).
- Countdown only—never auto-submits answers. If an active `gui.lock` holder stops responding, the controller reports `instance_unresponsive` and never guesses or kills PIDs.
