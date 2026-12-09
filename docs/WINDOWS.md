# Revision Timer (Quiz Timer) — Windows 10/11 x64 Public Test Guide

A native, disposable, always-on-top dark floating countdown HUD for Windows 10 and Windows 11 (x64), designed to match the macOS HUD visually and behaviorally:

- **No focus steal**: uses `WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED` (`MA_NOACTIVATE` on click) so your editor, browser, or chat window keeps focus even when clicking **Cancel** or dragging the HUD.
- **Single active or pending timer**: kernel-enforced `gui.lock` + serialized `control.lock` in `%LOCALAPPDATA%\QuizTimer\runtime` guarantee at most one active or pending timer even under simultaneous callers.
- **Auto-close / hide at expiry**: stops and disappears automatically at `00:00`, never auto-submitting answers.
- **Standalone execution**: the downloadable `win-x64` release ZIP contains a self-contained `quiz-timer.exe` (.NET 10 LTS WinForms) that runs the CLI and 20-second demo with **no Python and no .NET installed**.

---

## Quick Start for Windows Testers (No Python or .NET Required)

### 1. Download and Extract the GitHub Actions Artifact

1. Open the repository on GitHub and go to **Actions** -> **Windows x64 Build, Test & Artifact** (`.github/workflows/windows-release-test.yml`).
2. Open the latest green workflow run and download the **Artifacts** bundle named **`quiz-timer-win-x64`** (contains `quiz-timer-win-x64.zip`).
3. Extract `quiz-timer-win-x64.zip` to a local folder, for example `C:\Tools\quiz-timer`:

```powershell
Expand-Archive -Path "$env:USERPROFILE\Downloads\quiz-timer-win-x64.zip" -DestinationPath "C:\Tools\quiz-timer" -Force
Set-Location "C:\Tools\quiz-timer"
```

Contents of the extracted folder:
- `quiz-timer.exe` — standalone self-contained Windows x64 executable (unsigned public test build)
- `demo.ps1` — 20-second visual demo wrapper
- `README-WINDOWS.txt` — offline quick reference
- `SHA256SUMS.txt` — SHA-256 checksum for `quiz-timer.exe`

Optional checksum verification:

```powershell
Get-FileHash -Algorithm SHA256 .\quiz-timer.exe
Get-Content .\SHA256SUMS.txt
```

> **Unsigned build note**: Because this public test build is unsigned, Windows Defender SmartScreen may display an "Unknown publisher" warning on first run. If you downloaded the ZIP directly from this repository's GitHub Actions run, you can unblock the extracted executable locally with:
>
> ```powershell
> Unblock-File -Path "C:\Tools\quiz-timer\quiz-timer.exe"
> ```

### 2. Run the 20-Second Manual Visual Demo

Open PowerShell in `C:\Tools\quiz-timer` and run either command:

```powershell
.\quiz-timer.exe --duration 20 --title "Timed Practice Demo"
```

Or run the bundled demo script:

```powershell
powershell -ExecutionPolicy Bypass -File .\demo.ps1
```

**What to verify manually on your desktop:**
1. PowerShell prints `{"ok":true,"status":"started",...}` and returns immediately.
2. A compact dark rounded HUD with an orange circular progress ring appears near the **top-right corner** of the monitor containing your mouse cursor.
3. Focus stays in PowerShell (you can keep typing immediately—no focus steal, no taskbar icon, no Alt+Tab clutter).
4. The countdown ticks smoothly from `00:20` to `00:00` and closes automatically when it reaches `00:00`.
5. Run the demo again and test dragging the card and clicking **Cancel** (single click closes it immediately without stealing focus).

---

## Supported Timer Commands (`quiz-timer.exe`)

All CLI commands print a single line of JSON to stdout and exit `0` on `ok: true` or `1` on error.

```powershell
# Start or replace an immediate countdown (1..10800 seconds)
.\quiz-timer.exe --duration 300 --title "Timed Practice"

# Schedule a deferred full-duration countdown after an estimated delay (default 10s; supports 1..60s)
.\quiz-timer.exe --schedule 300
.\quiz-timer.exe --schedule 300 --delay 5

# Inspect current state (not_running / running / scheduled / idle) and visibility fields.
# After a delayed --schedule start, wait past the delay and run --status to verify
# state="running", hud_visible=true, and visibility_state="visible".
.\quiz-timer.exe --status

# Cancel any active or pending scheduled timer
.\quiz-timer.exe --cancel

# Stop a running timer or background --listen instance
.\quiz-timer.exe --quit

# Optional: keep one hidden listener instance ready in the background
Start-Process -FilePath ".\quiz-timer.exe" -ArgumentList "--listen" -WindowStyle Hidden

# Show CLI usage
.\quiz-timer.exe --help
```

### Visibility Verification and Truthful Failure Reporting
- **Immediate GUI starts (`--duration`)** wait briefly for the floating HUD to confirm visibility on screen. If the HUD definitively fails to appear (`visibility_state: "not_visible"`) or remains `pending` past the confirmation window, `quiz-timer.exe` exits **non-zero** with `"ok": false` and `"status": "hud_not_visible"` or `"hud_visibility_unconfirmed"` instead of falsely reporting `"started"`.
- **Delayed starts (`--schedule`)** intentionally keep the HUD hidden (`hud_visible: false`, `visibility_state: "hidden"`) during the delay and return `"status": "scheduled"` immediately. To verify that a delayed timer actually appeared once its delay elapsed, run `.\quiz-timer.exe --status` after the delay and confirm `"status": "running"`, `"hud_visible": true`, and `"visibility_state": "visible"`:

```powershell
.\quiz-timer.exe --schedule 20 --delay 5
Start-Sleep -Seconds 6
.\quiz-timer.exe --status
```

### Single-Instance and Replacement Rules
- Runtime state lives in `%LOCALAPPDATA%\QuizTimer\runtime` (`gui.lock`, `control.lock`, `command.json`, `status.json`).
- Simultaneous callers serialize through `control.lock`, so at most **one** timer host is active or pending.
- A new valid request replaces the prior timer in the same host process:
  - `active -> active` (`--duration`): restarts countdown immediately.
  - `active -> scheduled` (`--schedule`): hides the HUD immediately and waits for the new delay.
  - `scheduled -> scheduled`: replaces the pending schedule.
  - `scheduled -> active`: reveals the HUD and starts immediately.
  - `--cancel`: cancels the active or pending timer so it never fires later.
- If an existing `gui.lock` holder stops responding, the CLI reports `"status": "instance_unresponsive"` (`ok: false`) and never kills arbitrary PIDs.

---

## AI Client Integration on Windows (Supported Paths and Honest Fallbacks)

Standalone `quiz-timer.exe` needs **no Python**. The optional Python hooks and stdio MCP server below require Python 3.9+ and either:
- copying `quiz-timer.exe` into `<repo>\bin\quiz-timer.exe`, **or**
- setting `$env:QUIZ_TIMER_BIN = "C:\Tools\quiz-timer\quiz-timer.exe"` (or adding `C:\Tools\quiz-timer` to `PATH`).

### Integration Matrix

| Client / Capability | Recommended Windows Path | Requires Python? | Post-Reply Completion Event? |
| :--- | :--- | :--- | :--- |
| **Codex / Claude Code** (clients supporting official `SessionStart` + `Stop` command hooks) | Configure `templates/windows/hooks.json` (`hooks/session_start.py` + `hooks/stop_quiz_timer.py`). The Stop hook starts the timer after the reply finishes when the final line is `[quiz-timer:<seconds>]`. | Yes | **Yes** (official `Stop` hook) |
| **MCP-capable desktop clients** (no Stop hook, or explicit manual start preferred) | Configure `templates/windows/mcp_config.json` (`mcp/quiz_timer_mcp.py`, exposing `start_quiz_timer(duration_seconds)`). The AI delivers all questions first (no answers), then calls `start_quiz_timer` **only** after you reply `"start"`. | Yes | No (explicit next-turn user confirmation) |
| **Clients with local shell/command execution** (no verified Stop hook) | Run `.\quiz-timer.exe --schedule <seconds>` (or `python hooks\timer_control.py --schedule <seconds>`) once right before outputting the questions. **Fixed delay (default 10s; `--delay 5` for short sets) is an estimate**, not verified UI render completion. | No (with `quiz-timer.exe`) | No (fixed-delay estimate) |
| **Gemini / Antigravity on Windows** | Windows hook support is **unverified**, and this release does **not** include a Windows global screen / UI Automation scanner. Use local command `--schedule` (if command execution is available), MCP `start_quiz_timer` post-question confirmation (if MCP is enabled), or explicit manual fallback (`.\quiz-timer.exe --duration <seconds>`). | Depends on path | **No — do not claim post-reply completion** |
| **Web / cloud-only chat** | Explicit manual fallback: run `.\quiz-timer.exe --duration <seconds>` in PowerShell (or Windows Clock). | No | No |

> **Important agent rules:**
> - **Never assume a timer is running after an error.** If `quiz-timer.exe`, `timer_control.py`, or `start_quiz_timer` returns `ok: false`, non-zero exit, or `isError: true`, tell the user honestly that the timer did not start and give them the manual PowerShell command.
> - **Never combine two paths** (for example, do not emit `[quiz-timer:...]` when calling `--schedule` or `start_quiz_timer`), to avoid double-triggering.
> - **Never claim post-reply completion** in clients without a verified Stop hook.

### Option A: Post-Reply Stop Hook Setup (Clients Supporting `SessionStart` + `Stop`)

1. Clone this repo (for example, `C:\Users\You\timer`) and place `quiz-timer.exe` at `C:\Users\You\timer\bin\quiz-timer.exe`.
2. Copy the hook configuration from [`templates/windows/hooks.json`](../templates/windows/hooks.json) into your client's hooks configuration, replacing `C:\\ABSOLUTE\\PATH\\TO\\timer` with your real repo path.
3. Verify the hook scripts run cleanly in PowerShell before starting a chat:

```powershell
'{}' | python C:\Users\You\timer\hooks\session_start.py
```

### Option B: Local stdio MCP Setup (`start_quiz_timer`)

1. Place `quiz-timer.exe` at `C:\Users\You\timer\bin\quiz-timer.exe` (or set `QUIZ_TIMER_BIN`).
2. Add the server block from [`templates/windows/mcp_config.json`](../templates/windows/mcp_config.json) to your client's MCP config, updating the path to `mcp\quiz_timer_mcp.py`.
3. In chat, ask for a timed quiz (for example: *"Give me a 2-minute timed quiz with 3 short questions, no answers. Wait for me to say 'start' before calling `start_quiz_timer`."*).
4. Read the questions, then reply `start` to launch the 2-minute HUD.

### Option C: Quick Setup for a Test Chat (CLI Fixed-Delay Estimate — No Python Required)

If your AI client can run local PowerShell commands in `C:\Tools\quiz-timer` (or with `quiz-timer.exe` on `PATH`), paste this test prompt into a new chat:

> Give me a 20-second timed quiz with 2 short mental-math questions and no answers. Right before outputting the questions, run `C:\Tools\quiz-timer\quiz-timer.exe --schedule 20 --delay 5` once. Only say the timer was scheduled if the command returns `"ok": true`; if it fails, tell me honestly so I can run `C:\Tools\quiz-timer\quiz-timer.exe --duration 20` manually. Remember the 5-second delay is an estimate before the HUD appears.

Expected test chat behavior:
1. The AI runs `quiz-timer.exe --schedule 20 --delay 5` once, receives `{"ok":true,"status":"scheduled",...}`, and outputs the 2 questions.
2. About 5 seconds after scheduling, the top-right HUD appears at `00:20` without stealing focus and counts down to `00:00`, then closes automatically.
3. When you submit your answers for grading, no new timer starts.

---

## Building from Source on Windows (Optional)

Requires **.NET 10 SDK** on Windows 10/11 x64:

```powershell
.\scripts\build_windows.ps1
```

Outputs (all git-ignored):
- `bin\quiz-timer.exe` — copied for local Python hook/MCP use
- `dist\win-x64\quiz-timer.exe` — standalone self-contained single-file executable
- `dist\quiz-timer-win-x64.zip` — unsigned tester package with `demo.ps1`, `README-WINDOWS.txt`, and `SHA256SUMS.txt`

To run the non-visual automated tests locally on Windows:

```powershell
# C# unit, single-instance, concurrency, and schedule edge tests (non-visual)
dotnet run --project .\windows\QuizTimer.Tests\QuizTimer.Tests.csproj -c Release

# Windows Python controller, Stop hook, and MCP integration tests (non-visual headless)
$env:QUIZ_TIMER_BIN = (Resolve-Path .\dist\win-x64\quiz-timer.exe).Path
python -m unittest tests\test_windows_python_integration.py -v
```

---

## Realistic Limitations (Public Test Release)

- **Unsigned binary**: GitHub Actions produces an unsigned `win-x64` ZIP artifact for testing; SmartScreen warnings are expected until code signing is added.
- **CI does not prove visual HUD rendering**: GitHub Actions runs non-visual C# unit tests and `--headless` CLI/Python smoke tests only. Visual rendering (rounded card, orange ring, DPI scaling, top-right placement, and no-focus-steal clicks) must be verified manually on a real Windows 10/11 desktop.
- **No Windows global screen / UI Automation scanning**: Unlike the optional macOS Accessibility observer, Windows does not scan other applications' windows. Where a client has no verified Windows Stop hook (including Gemini/Antigravity on Windows), use explicit MCP confirmation, the documented `--schedule` fixed-delay estimate, or manual CLI start.
- **Interactive desktop required for GUI mode**: Running non-headless `quiz-timer.exe` inside a non-interactive Session 0 service or headless SSH session explicitly returns `window_server_unavailable` (`ok: false`) instead of pretending a HUD is visible.
- **Countdown only**: Never auto-submits answers and never installs machine-global startup items or registry entries.
