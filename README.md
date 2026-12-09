# Quiz Timer (Native macOS & Windows Floating Countdown Timer for Timed Practice)

A native disposable always-on-top floating countdown HUD for **macOS** (Swift / AppKit) and **Windows 10/11 x64** (.NET 10 LTS WinForms, public test release). **The default local-CLI workflow requires no hooks, no Accessibility permissions, and no screen reading**: after preparing a complete set of short quiz questions, the AI calls `--schedule <seconds>` once right before outputting the final reply. The command immediately returns `scheduled`, while a single native instance waits silently in the background for an estimated fixed delay (default 10 seconds; explicit `--delay 5` or `1..60` seconds supported). When the delay elapses, a compact dark floating HUD appears near the top-right corner of the active display and counts down from the **full original duration**, stopping and hiding/closing automatically at `00:00` without stealing focus, showing a Dock/taskbar icon, or auto-submitting answers.

---

## Windows 10/11 x64 Quick Start (Public Test Build — No Python or .NET Required)

1. Download **`quiz-timer-win-x64.zip`** under **Assets** on [GitHub Releases](https://github.com/I0-OVI/Revision-Timer/releases).
2. Extract the portable ZIP, open PowerShell in the folder containing `quiz-timer.exe`, and run the 20-second demo.

```powershell
.\quiz-timer.exe --duration 20 --title "Timed Practice Demo"
```

Supported standalone commands: `--duration <1..10800>`, `--schedule <1..10800> [--delay <1..60>]`, `--status`, `--cancel`, `--quit`, `--listen`, and `--help`. Immediate `--duration` GUI starts fail truthfully (`hud_not_visible` / `hud_visibility_unconfirmed`) if HUD visibility cannot be confirmed; after a delayed `--schedule` start, wait past the delay and run `.\quiz-timer.exe --status` to confirm `status="running"` and `hud_visible=true`.

For complete Windows tester steps, PowerShell verification, AI client setup (post-reply Stop hooks where supported, local stdio MCP `start_quiz_timer`, fixed-delay CLI estimate, and explicit manual fallback for clients such as Gemini/Antigravity on Windows), and realistic limitations, see [docs/WINDOWS.md](docs/WINDOWS.md).

---

## macOS Primary Usage (No Hooks / No Accessibility Permissions)

### 1. Download the Portable ZIP or Build from Source

For an **Apple Silicon Mac running macOS 14 or later**, download **`quiz-timer-macos-arm64.zip`** under **Assets** on [GitHub Releases](https://github.com/I0-OVI/Revision-Timer/releases). Extract the ZIP and open Terminal in the extracted folder. The app and command-line binaries are already built. The controller, hooks, and MCP server use Python 3.9 or later.

```bash
open -g "bin/Quiz Timer.app"
python3 hooks/timer_control.py --duration 20
```

The downloaded app is ad-hoc signed and has no Apple notarization. If macOS blocks it, you can build the app from a local checkout with the command below. See [Apple's app verification guidance](https://support.apple.com/en-gb/102445).

To build from source on Apple Silicon with the Xcode Command Line Tools installed, run this from a checkout.

```bash
bash scripts/build.sh
```

Both paths provide `bin/Quiz Timer.app` (desktop receiver with no Dock icon), `bin/quiz-timer` (headless CLI), and `bin/quiz-timer-observer` (optional Accessibility observer). To build, test, and package the local checkout, run `bash scripts/package_macos.sh`. It writes `dist/quiz-timer-macos-arm64.zip`.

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

# 4) From a source checkout, run the build and Swift and Python regression tests
bash scripts/run_tests.sh
```

---

## Cross-Model Skill and Optional Compatibility Paths

- **Cross-Model Skill**: [integrations/skills/run-timed-quiz/SKILL.md](integrations/skills/run-timed-quiz/SKILL.md)
  - Default preferred path: when local command execution is available, call `--schedule <seconds>` once and immediately output the complete questions (without answers)—no legacy markers, no follow-up queries, and no double triggering.
  - Plain-text or cloud-only hosts without local execution capabilities honestly instruct the user to use their system timer.
- **Optional Compatibility Paths (manual opt-in only; all disabled by default)**:
  - **Explicit Manual Local stdio MCP (macOS & Windows)**: [mcp/quiz_timer_mcp.py](mcp/quiz_timer_mcp.py) and templates [templates/mcp/mcp_config.json](templates/mcp/mcp_config.json) (macOS) / [templates/windows/mcp_config.json](templates/windows/mcp_config.json) (Windows) (prefers protocol `2025-11-25`, exposes `start_quiz_timer(duration_seconds)`, and is only called on the next turn after the user explicitly confirms `"start"` / `"开始"`).
  - **Standalone Codex / Client Stop Hook (macOS & Windows)**: [hooks/session_start.py](hooks/session_start.py), [hooks/stop_quiz_timer.py](hooks/stop_quiz_timer.py), and templates [templates/hooks/hooks.json](templates/hooks/hooks.json), [templates/windows/hooks.json](templates/windows/hooks.json), [templates/plugin/](templates/plugin/.codex-plugin/plugin.json).
  - **Optional Antigravity Stop + macOS AX Observer (macOS only)**: [hooks/antigravity_stop_quiz_timer.py](hooks/antigravity_stop_quiz_timer.py), `bin/quiz-timer-observer`, and templates [templates/antigravity/](templates/antigravity/hooks.json) (if opting into this mode on macOS, manually grant Accessibility permission to `bin/quiz-timer-observer` and start `--watch` manually; never combine with `--schedule` to avoid double triggering).

---

## Scope and Limitations

- Does not modify global settings, write to `.agents`/`.codex` or `~/.gemini/`, install or trust active hooks, or transmit/log chat content.
- Supports macOS 14 or later on Apple Silicon and Windows 10/11 x64. Both are available as portable ZIPs.
- Windows CI runs non-visual C# unit tests and `--headless` CLI/Python smoke tests; visual HUD checks on a real Windows desktop remain a manual tester step (see [docs/WINDOWS.md](docs/WINDOWS.md)).
- Countdown only—never auto-submits answers. If an active `gui.lock` holder stops responding, the controller reports `instance_unresponsive` and never guesses or kills PIDs.
