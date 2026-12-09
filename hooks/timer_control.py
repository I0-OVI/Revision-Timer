#!/usr/bin/env python3
"""Safe local controller for the native macOS quiz-timer floating HUD.

Pure private file IPC design (zero sockets, zero /bin/ps, zero PID killing):
- Validates a user-private runtime directory (regular dir, owned by current UID, mode 0700;
  rejects existing directories with loose permissions or symlinks).
- Serializes concurrent callers via flock(control.lock).
- Enforces strict (session_id, turn_id) idempotency via bounded seen_turns.json.
- Coordinates with the single running GUI instance via atomic command.json / status.json
  and kernel-enforced flock(gui.lock).
- Handles exit-boundary restarts cleanly without guessing or killing PIDs; if an active
  lock holder is unresponsive, reports `instance_unresponsive` without killing any process.
"""

import argparse
import fcntl
import hashlib
import json
import os
import secrets
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

MIN_DURATION_SECONDS = 1
MAX_DURATION_SECONDS = 10_800
MIN_DELAY_SECONDS = 1
MAX_DELAY_SECONDS = 60
DEFAULT_DELAY_SECONDS = 10
DEFAULT_TITLE = "Timed Practice"
MAX_SEEN_TURNS = 500
MAX_ID_LENGTH = 256
MAX_IPC_JSON_BYTES = 16_384
MAX_SEEN_TURNS_BYTES = 128 * 1024  # Bounded headroom for MAX_SEEN_TURNS (500 entries ~= 49 KiB)
DEFAULT_PENDING_TTL_SECONDS = 45.0


def default_binary_path() -> Path:
    return Path(__file__).resolve().parent.parent / "bin" / "quiz-timer"


def default_app_bundle_path() -> Path:
    return Path(__file__).resolve().parent.parent / "bin" / "Quiz Timer.app"


def _app_bundle_executable(app_bundle: Path) -> Path:
    return app_bundle / "Contents" / "MacOS" / "quiz-timer"


def canonical_runtime_dir() -> Path:
    return Path(f"/tmp/quiz-timer-{os.getuid()}")


def default_runtime_dir(headless: Optional[bool] = None) -> Path:
    use_headless = (
        headless
        if headless is not None
        else (os.environ.get("QUIZ_TIMER_HEADLESS", "") == "1")
    )
    canonical = canonical_runtime_dir()
    env_dir = os.environ.get("QUIZ_TIMER_RUNTIME_DIR", "").strip()
    if not use_headless:
        if env_dir and Path(env_dir) != canonical:
            sys.stderr.write(
                f"Notice: non-headless GUI enforces per-user canonical runtime directory {canonical} "
                f"(ignoring QUIZ_TIMER_RUNTIME_DIR={env_dir}).\n"
            )
        return canonical
    if env_dir:
        return Path(env_dir)
    return canonical


def _resolve_gui_runtime_dir(runtime_dir: Optional[Path], use_headless: bool) -> Path:
    canonical = canonical_runtime_dir()
    if not use_headless:
        if runtime_dir is not None and runtime_dir != canonical:
            sys.stderr.write(
                f"Notice: non-headless GUI enforces per-user canonical runtime directory {canonical} "
                f"(ignoring custom runtime_dir={runtime_dir}).\n"
            )
        return ensure_secure_runtime_dir(canonical)
    target = runtime_dir if runtime_dir is not None else default_runtime_dir(headless=True)
    return ensure_secure_runtime_dir(target)


def sanitize_title(raw: Optional[str]) -> str:
    if not raw or not isinstance(raw, str):
        return DEFAULT_TITLE
    cleaned = raw.replace("\r", " ").replace("\n", " ").strip()
    if not cleaned:
        return DEFAULT_TITLE
    return cleaned[:40]


def validate_identifier(raw: object) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > MAX_ID_LENGTH or "\x00" in cleaned:
        return None
    return cleaned


def make_dedupe_key(session_id: object, turn_id: object) -> Optional[str]:
    """Builds a strict deduplication key requiring valid non-empty session_id and turn_id."""
    sid = validate_identifier(session_id)
    tid = validate_identifier(turn_id)
    if sid is None or tid is None:
        return None
    raw = json.dumps(["session_turn", sid, tid], separators=(",", ":"))
    return "v1:st:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def make_scoped_dedupe_key(namespace: str, *parts: object) -> Optional[str]:
    """Builds a strict namespaced SHA-256 deduplication key from validated non-empty parts."""
    ns = validate_identifier(namespace)
    if ns is None or not parts:
        return None
    validated: List[str] = []
    for part in parts:
        clean = validate_identifier(part)
        if clean is None:
            return None
        validated.append(clean)
    raw = json.dumps([ns] + validated, separators=(",", ":"))
    return f"v1:{ns}:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def ensure_secure_runtime_dir(runtime_dir: Path) -> Path:
    """Creates (if absent) or validates a strictly private 0700 runtime directory.

    Rejects symlinks, non-directories, directories owned by another user, and any
    pre-existing directory with group/other permission bits set (`mode & 0o077 != 0`).
    """
    path_str = str(runtime_dir)
    try:
        st = os.lstat(path_str)
    except FileNotFoundError:
        try:
            os.mkdir(path_str, 0o700)
        except FileExistsError:
            pass
        st = os.lstat(path_str)

    if not stat.S_ISDIR(st.st_mode):
        raise RuntimeError(f"Runtime path is not a regular directory: {path_str}")
    if st.st_uid != os.getuid():
        raise RuntimeError(f"Runtime directory is not owned by current user: {path_str}")
    if (st.st_mode & 0o077) != 0:
        raise RuntimeError(
            f"Runtime directory has insecure permissions 0{st.st_mode & 0o777:o} (expected 0700): {path_str}"
        )
    return runtime_dir


def _open_no_follow(path: Path, flags: int, mode: int = 0o600) -> int:
    return os.open(str(path), flags | os.O_NOFOLLOW | os.O_CLOEXEC, mode)


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    tmp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}.{time.time_ns()}")
    payload = (json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    fd = _open_no_follow(tmp_path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    try:
        view = memoryview(payload)
        written = 0
        while written < len(view):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise OSError("short write")
            written += n
        os.fsync(fd)
    except Exception:
        os.close(fd)
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    os.close(fd)
    os.replace(tmp_path, path)


def _read_json_file(
    path: Path,
    max_bytes: int = MAX_IPC_JSON_BYTES,
) -> Optional[Dict[str, Any]]:
    try:
        fd = _open_no_follow(path, os.O_RDONLY)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            os.close(fd)
            return None
        if st.st_size <= 0 or st.st_size > max_bytes:
            os.close(fd)
            return None
        with os.fdopen(fd, "r", encoding="utf-8") as f:
            parsed = json.load(f)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        return None


def _load_seen_turns(seen_path: Path) -> List[Dict[str, Any]]:
    raw = _read_json_file(seen_path, max_bytes=MAX_SEEN_TURNS_BYTES)
    if not raw:
        return []
    entries = raw.get("entries")
    if not isinstance(entries, list):
        return []
    cleaned: List[Dict[str, Any]] = []
    for item in entries:
        if isinstance(item, dict) and isinstance(item.get("key"), str):
            cleaned.append({"key": item["key"], "ts": item.get("ts", 0)})
    return cleaned[-MAX_SEEN_TURNS:]


def _save_seen_turns(seen_path: Path, entries: List[Dict[str, Any]]) -> None:
    trimmed = entries[-MAX_SEEN_TURNS:]
    _atomic_write_json(seen_path, {"version": 1, "entries": trimmed})


def is_gui_lock_held(gui_lock_path: Path) -> bool:
    try:
        fd = _open_no_follow(gui_lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def _next_sequence(command_path: Path, status_path: Path) -> int:
    cmd = _read_json_file(command_path) or {}
    st = _read_json_file(status_path) or {}
    cmd_seq = cmd.get("seq") if isinstance(cmd.get("seq"), int) else 0
    ack_seq = st.get("ack_seq") if isinstance(st.get("ack_seq"), int) else 0
    return max(cmd_seq, ack_seq, 0) + 1


def _extract_status_error(st: Optional[Dict[str, Any]]) -> str:
    if not isinstance(st, dict):
        return ""
    err = st.get("error")
    if isinstance(err, str) and err.strip():
        return err.strip()
    vis = st.get("visibility")
    if isinstance(vis, dict):
        vis_err = vis.get("error")
        if isinstance(vis_err, str) and vis_err.strip():
            return vis_err.strip()
    return ""


def _is_window_server_failure(st: Optional[Dict[str, Any]], use_headless: bool) -> bool:
    if not isinstance(st, dict):
        return False
    if st.get("state") == "window_server_unavailable":
        return True
    # Note: older running binaries omit `window_server_available` (None), which remains compatible.
    if not use_headless and st.get("window_server_available") is False:
        return True
    return False


def _wait_for_visibility_commit(
    status_path: Path,
    expected_seq: int,
    timeout_seconds: float = 0.35,
) -> Optional[Dict[str, Any]]:
    deadline = time.monotonic() + timeout_seconds
    latest = _read_json_file(status_path)
    while time.monotonic() < deadline:
        st = _read_json_file(status_path)
        if st and isinstance(st.get("ack_seq"), int) and st["ack_seq"] >= expected_seq:
            latest = st
            if st.get("visibility_state") != "pending":
                return st
        time.sleep(0.015)
    return latest


def _launch_app_bundle_via_launch_services(
    app_bundle: Path,
    runtime_dir: Path,
    listen: bool = False,
) -> Tuple[bool, str]:
    argv = [
        "/usr/bin/open",
        "-g",
        "-n",
        str(app_bundle.resolve()),
        "--args",
        "--runtime-dir",
        str(runtime_dir),
        "--listen" if listen else "--from-command-file",
        "--launch-mode",
        "app_bundle",
    ]
    try:
        proc = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5.0,
            shell=False,
            check=False,
        )
    except Exception as exc:
        return False, str(exc)

    if proc.returncode == 0:
        return True, ""
    detail = (proc.stderr or proc.stdout or f"open exited with code {proc.returncode}").strip()
    return False, detail


def _wait_for_cold_launch_ack(
    status_path: Path,
    gui_lock_path: Path,
    next_seq: int,
    timeout_seconds: float,
    proc: Optional[subprocess.Popen] = None,
) -> Optional[Dict[str, Any]]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        st = _read_json_file(status_path)
        if st and isinstance(st.get("ack_seq"), int) and st["ack_seq"] >= next_seq:
            return st
        if proc is not None:
            rc = proc.poll()
            if rc is not None:
                st = _read_json_file(status_path)
                if st and isinstance(st.get("ack_seq"), int) and st["ack_seq"] >= next_seq:
                    return st
                # If rc == 0 because another active instance already holds gui.lock,
                # keep waiting for that active lock holder to acknowledge next_seq.
                if rc == 0 and is_gui_lock_held(gui_lock_path):
                    time.sleep(0.015)
                    continue
                return st if (st and isinstance(st.get("ack_seq"), int) and st["ack_seq"] >= next_seq) else None
        time.sleep(0.015)
    st = _read_json_file(status_path)
    if st and isinstance(st.get("ack_seq"), int) and st["ack_seq"] >= next_seq:
        return st
    return None


def _start_timer_locked(
    duration_seconds: int,
    title: str,
    dedupe_key: Optional[str],
    resolved_runtime: Path,
    resolved_binary: Path,
    use_headless: bool,
    ack_timeout_seconds: float,
    app_bundle_path: Optional[Path] = None,
) -> Dict[str, Any]:
    gui_lock_path = resolved_runtime / "gui.lock"
    command_path = resolved_runtime / "command.json"
    status_path = resolved_runtime / "status.json"
    seen_path = resolved_runtime / "seen_turns.json"

    entries = _load_seen_turns(seen_path)
    if dedupe_key is not None and any(item["key"] == dedupe_key for item in entries):
        return {"ok": True, "status": "duplicate"}

    def record_seen() -> None:
        if dedupe_key is not None:
            entries.append({"key": dedupe_key, "ts": int(time.time())})
            _save_seen_turns(seen_path, entries)

    prev_status = _read_json_file(status_path)
    prev_state = prev_status.get("state") if isinstance(prev_status, dict) else None
    was_running_before = prev_state == "running"
    was_active_or_scheduled = prev_state in ("running", "scheduled")

    next_seq = _next_sequence(command_path, status_path)
    _atomic_write_json(
        command_path,
        {
            "seq": next_seq,
            "action": "start",
            "duration_seconds": duration_seconds,
            "title": title,
            "created_at": time.time(),
        },
    )

    # Case 1: An active GUI/listener instance currently holds gui.lock -> wait for it to ack.
    if is_gui_lock_held(gui_lock_path):
        deadline = time.monotonic() + ack_timeout_seconds
        while time.monotonic() < deadline:
            st = _read_json_file(status_path)
            if st and isinstance(st.get("ack_seq"), int) and st["ack_seq"] >= next_seq:
                if _is_window_server_failure(st, use_headless):
                    return {
                        "ok": False,
                        "status": "window_server_unavailable",
                        "error": _extract_status_error(st) or "WindowServer graphical session unavailable",
                        "response": st,
                    }
                if st.get("state") in ("running", "finished"):
                    if (
                        not use_headless
                        and st.get("state") == "running"
                        and st.get("visibility_state") == "pending"
                    ):
                        st = _wait_for_visibility_commit(status_path, next_seq) or st
                        if _is_window_server_failure(st, use_headless):
                            return {
                                "ok": False,
                                "status": "window_server_unavailable",
                                "error": _extract_status_error(st)
                                or "WindowServer graphical session unavailable",
                                "response": st,
                            }
                    record_seen()
                    status_word = "replaced" if was_active_or_scheduled else "started"
                    return {"ok": True, "status": status_word, "response": st}

            # Exit-boundary transition: old instance finished & released gui.lock
            # before processing next_seq -> break out to launch fresh instance.
            if not is_gui_lock_held(gui_lock_path):
                break
            time.sleep(0.015)

        if is_gui_lock_held(gui_lock_path):
            # Do NOT guess or kill PIDs; report unresponsive lock holder cleanly.
            return {
                "ok": False,
                "status": "instance_unresponsive",
                "error": "Active timer holds gui.lock but did not acknowledge command within timeout",
            }

    # Case 2: No active lock holder.
    # For standard non-headless GUI mode, use supported Launch Services non-activating open
    # of the local LSUIElement Quiz Timer.app bundle; NEVER fall back to bare GUI fake-launch.
    if not use_headless and app_bundle_path is not None:
        bundle_exec = _app_bundle_executable(app_bundle_path)
        if not app_bundle_path.is_dir() or not bundle_exec.is_file() or not os.access(bundle_exec, os.X_OK):
            return {
                "ok": False,
                "status": "app_bundle_missing",
                "error": f"Quiz Timer.app bundle missing at {app_bundle_path}; run bash scripts/build.sh",
                "app_bundle": str(app_bundle_path),
            }

        launched_ok, launch_err = _launch_app_bundle_via_launch_services(
            app_bundle=app_bundle_path,
            runtime_dir=resolved_runtime,
            listen=False,
        )
        if not launched_ok:
            return {
                "ok": False,
                "status": "gui_app_not_running",
                "error": (
                    f"Quiz Timer.app is not running and Launch Services is unavailable in this "
                    f"environment. Open it once on your macOS desktop (`open -g \"{app_bundle_path}\"`), "
                    f"then retry."
                ),
                "launch_error": launch_err,
                "app_bundle": str(app_bundle_path),
            }

        latest_st = _wait_for_cold_launch_ack(
            status_path=status_path,
            gui_lock_path=gui_lock_path,
            next_seq=next_seq,
            timeout_seconds=3.0,
        )
        if _is_window_server_failure(latest_st, use_headless=False):
            return {
                "ok": False,
                "status": "window_server_unavailable",
                "error": _extract_status_error(latest_st) or "WindowServer graphical session unavailable",
                "response": latest_st,
            }
        if latest_st is not None and latest_st.get("state") in ("running", "finished"):
            if latest_st.get("state") == "running" and latest_st.get("visibility_state") == "pending":
                latest_st = _wait_for_visibility_commit(status_path, next_seq) or latest_st
                if _is_window_server_failure(latest_st, use_headless=False):
                    return {
                        "ok": False,
                        "status": "window_server_unavailable",
                        "error": _extract_status_error(latest_st)
                        or "WindowServer graphical session unavailable",
                        "response": latest_st,
                    }
            record_seen()
            status_word = "restarted" if was_running_before else "started"
            return {"ok": True, "status": status_word, "response": latest_st}

        return {
            "ok": False,
            "status": "launch_timeout",
            "error": "Quiz Timer.app was opened via Launch Services but did not acknowledge command within timeout",
            "app_bundle": str(app_bundle_path),
        }

    # Headless (or explicit custom binary_path) direct spawn
    argv = [
        str(resolved_binary),
        "--runtime-dir",
        str(resolved_runtime),
        "--from-command-file",
    ]
    if use_headless:
        argv.append("--headless")

    proc = subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        start_new_session=True,
        shell=False,
    )

    latest_st = _wait_for_cold_launch_ack(
        status_path=status_path,
        gui_lock_path=gui_lock_path,
        next_seq=next_seq,
        timeout_seconds=2.0,
        proc=proc,
    )

    if _is_window_server_failure(latest_st, use_headless):
        return {
            "ok": False,
            "status": "window_server_unavailable",
            "error": _extract_status_error(latest_st) or "WindowServer graphical session unavailable",
            "returncode": proc.poll(),
            "response": latest_st,
        }

    if latest_st is not None and latest_st.get("state") in ("running", "finished"):
        if (
            not use_headless
            and latest_st.get("state") == "running"
            and latest_st.get("visibility_state") == "pending"
        ):
            latest_st = _wait_for_visibility_commit(status_path, next_seq) or latest_st
            if _is_window_server_failure(latest_st, use_headless):
                return {
                    "ok": False,
                    "status": "window_server_unavailable",
                    "error": _extract_status_error(latest_st)
                    or "WindowServer graphical session unavailable",
                    "returncode": proc.poll(),
                    "response": latest_st,
                }
        record_seen()
        status_word = "restarted" if was_running_before else "started"
        return {"ok": True, "status": status_word, "response": latest_st}

    rc = proc.poll()
    return {
        "ok": False,
        "status": "spawn_failed",
        "error": f"Timer process did not acknowledge command within timeout (returncode={rc})",
        "returncode": rc,
    }


def _schedule_timer_locked(
    duration_seconds: int,
    delay_seconds: int,
    title: str,
    dedupe_key: Optional[str],
    resolved_runtime: Path,
    resolved_binary: Path,
    use_headless: bool,
    ack_timeout_seconds: float,
    app_bundle_path: Optional[Path] = None,
) -> Dict[str, Any]:
    gui_lock_path = resolved_runtime / "gui.lock"
    command_path = resolved_runtime / "command.json"
    status_path = resolved_runtime / "status.json"
    seen_path = resolved_runtime / "seen_turns.json"

    entries = _load_seen_turns(seen_path)
    if dedupe_key is not None and any(item["key"] == dedupe_key for item in entries):
        return {"ok": True, "status": "duplicate"}

    def record_seen() -> None:
        if dedupe_key is not None:
            entries.append({"key": dedupe_key, "ts": int(time.time())})
            _save_seen_turns(seen_path, entries)

    prev_status = _read_json_file(status_path)
    prev_state = prev_status.get("state") if isinstance(prev_status, dict) else None
    was_active_or_scheduled = prev_state in ("running", "scheduled")

    next_seq = _next_sequence(command_path, status_path)
    _atomic_write_json(
        command_path,
        {
            "seq": next_seq,
            "action": "schedule",
            "duration_seconds": duration_seconds,
            "delay_seconds": delay_seconds,
            "title": title,
            "created_at": time.time(),
        },
    )

    # Case 1: Single running/scheduled/idle-listening GUI instance already holds gui.lock -> update in-place.
    if is_gui_lock_held(gui_lock_path):
        deadline = time.monotonic() + ack_timeout_seconds
        while time.monotonic() < deadline:
            st = _read_json_file(status_path)
            if st and isinstance(st.get("ack_seq"), int) and st["ack_seq"] >= next_seq:
                if _is_window_server_failure(st, use_headless):
                    return {
                        "ok": False,
                        "status": "window_server_unavailable",
                        "error": _extract_status_error(st) or "WindowServer graphical session unavailable",
                        "response": st,
                    }
                if st.get("state") in ("scheduled", "running"):
                    record_seen()
                    return {
                        "ok": True,
                        "status": "scheduled",
                        "replaced": was_active_or_scheduled,
                        "duration_seconds": duration_seconds,
                        "delay_seconds": delay_seconds,
                        "response": st,
                    }
            if not is_gui_lock_held(gui_lock_path):
                break
            time.sleep(0.015)

        if is_gui_lock_held(gui_lock_path):
            return {
                "ok": False,
                "status": "instance_unresponsive",
                "error": "Active timer holds gui.lock but did not acknowledge schedule within timeout",
            }

    # Case 2: Cold start or exit-boundary restart.
    if not use_headless and app_bundle_path is not None:
        bundle_exec = _app_bundle_executable(app_bundle_path)
        if not app_bundle_path.is_dir() or not bundle_exec.is_file() or not os.access(bundle_exec, os.X_OK):
            return {
                "ok": False,
                "status": "app_bundle_missing",
                "error": f"Quiz Timer.app bundle missing at {app_bundle_path}; run bash scripts/build.sh",
                "app_bundle": str(app_bundle_path),
            }

        launched_ok, launch_err = _launch_app_bundle_via_launch_services(
            app_bundle=app_bundle_path,
            runtime_dir=resolved_runtime,
            listen=False,
        )
        if not launched_ok:
            return {
                "ok": False,
                "status": "gui_app_not_running",
                "error": (
                    f"Quiz Timer.app is not running and Launch Services is unavailable in this "
                    f"environment. Open it once on your macOS desktop (`open -g \"{app_bundle_path}\"`), "
                    f"then retry."
                ),
                "launch_error": launch_err,
                "app_bundle": str(app_bundle_path),
            }

        latest_st = _wait_for_cold_launch_ack(
            status_path=status_path,
            gui_lock_path=gui_lock_path,
            next_seq=next_seq,
            timeout_seconds=3.0,
        )
        if _is_window_server_failure(latest_st, use_headless=False):
            return {
                "ok": False,
                "status": "window_server_unavailable",
                "error": _extract_status_error(latest_st) or "WindowServer graphical session unavailable",
                "response": latest_st,
            }
        if latest_st is not None and latest_st.get("state") in ("scheduled", "running"):
            record_seen()
            return {
                "ok": True,
                "status": "scheduled",
                "replaced": False,
                "duration_seconds": duration_seconds,
                "delay_seconds": delay_seconds,
                "response": latest_st,
            }

        return {
            "ok": False,
            "status": "launch_timeout",
            "error": "Quiz Timer.app was opened via Launch Services but did not acknowledge schedule within timeout",
            "app_bundle": str(app_bundle_path),
        }

    # Headless (or explicit custom binary_path) direct spawn
    argv = [
        str(resolved_binary),
        "--runtime-dir",
        str(resolved_runtime),
        "--from-command-file",
    ]
    if use_headless:
        argv.append("--headless")

    proc = subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        start_new_session=True,
        shell=False,
    )

    latest_st = _wait_for_cold_launch_ack(
        status_path=status_path,
        gui_lock_path=gui_lock_path,
        next_seq=next_seq,
        timeout_seconds=2.0,
        proc=proc,
    )

    if _is_window_server_failure(latest_st, use_headless):
        return {
            "ok": False,
            "status": "window_server_unavailable",
            "error": _extract_status_error(latest_st) or "WindowServer graphical session unavailable",
            "returncode": proc.poll(),
            "response": latest_st,
        }

    if latest_st is not None and latest_st.get("state") in ("scheduled", "running"):
        record_seen()
        return {
            "ok": True,
            "status": "scheduled",
            "replaced": False,
            "duration_seconds": duration_seconds,
            "delay_seconds": delay_seconds,
            "response": latest_st,
        }

    rc = proc.poll()
    return {
        "ok": False,
        "status": "spawn_failed",
        "error": f"Timer process did not acknowledge schedule within timeout (returncode={rc})",
        "returncode": rc,
    }


def schedule_timer(
    duration_seconds: int,
    delay_seconds: int = DEFAULT_DELAY_SECONDS,
    title: str = DEFAULT_TITLE,
    dedupe_key: Optional[str] = None,
    runtime_dir: Optional[Path] = None,
    binary_path: Optional[Path] = None,
    headless: Optional[bool] = None,
    ack_timeout_seconds: float = 0.8,
) -> Dict[str, Any]:
    """Schedules a delayed-start full-duration countdown in the single Swift instance.

    Returns immediately with `status == "scheduled"` once the Swift binary/app acknowledges
    the schedule; the floating HUD stays hidden during `delay_seconds` and starts the full
    `duration_seconds` once the delay elapses.
    """
    if isinstance(duration_seconds, bool) or not isinstance(duration_seconds, int):
        return {"ok": False, "status": "invalid_duration", "error": "duration_seconds must be an integer (1..10800)"}
    if duration_seconds < MIN_DURATION_SECONDS or duration_seconds > MAX_DURATION_SECONDS:
        return {"ok": False, "status": "invalid_duration", "error": "duration_seconds out of range (1..10800)"}
    if isinstance(delay_seconds, bool) or not isinstance(delay_seconds, int):
        return {"ok": False, "status": "invalid_delay", "error": "delay_seconds must be an integer (1..60)"}
    if delay_seconds < MIN_DELAY_SECONDS or delay_seconds > MAX_DELAY_SECONDS:
        return {"ok": False, "status": "invalid_delay", "error": "delay_seconds out of range (1..60)"}

    use_headless = (
        headless
        if headless is not None
        else (os.environ.get("QUIZ_TIMER_HEADLESS", "") == "1")
    )
    resolved_binary = binary_path if binary_path is not None else default_binary_path()
    app_bundle = None if (use_headless or binary_path is not None) else default_app_bundle_path()
    if use_headless or binary_path is not None:
        if not resolved_binary.is_file() or not os.access(resolved_binary, os.X_OK):
            return {
                "ok": False,
                "status": "binary_missing",
                "error": f"Compiled binary missing at {resolved_binary}; run bash scripts/build.sh",
                "binary": str(resolved_binary),
            }

    resolved_runtime = _resolve_gui_runtime_dir(runtime_dir, use_headless)
    safe_title = sanitize_title(title)

    control_lock_path = resolved_runtime / "control.lock"
    lock_fd = _open_no_follow(control_lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        return _schedule_timer_locked(
            duration_seconds=duration_seconds,
            delay_seconds=delay_seconds,
            title=safe_title,
            dedupe_key=dedupe_key,
            resolved_runtime=resolved_runtime,
            resolved_binary=resolved_binary,
            use_headless=use_headless,
            ack_timeout_seconds=ack_timeout_seconds,
            app_bundle_path=app_bundle,
        )
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def start_timer(
    duration_seconds: int,
    title: str = DEFAULT_TITLE,
    dedupe_key: Optional[str] = None,
    runtime_dir: Optional[Path] = None,
    binary_path: Optional[Path] = None,
    headless: Optional[bool] = None,
    ack_timeout_seconds: float = 0.8,
) -> Dict[str, Any]:
    if isinstance(duration_seconds, bool) or not isinstance(duration_seconds, int):
        return {"ok": False, "status": "invalid_duration", "error": "duration_seconds must be an integer (1..10800)"}
    if duration_seconds < MIN_DURATION_SECONDS or duration_seconds > MAX_DURATION_SECONDS:
        return {"ok": False, "status": "invalid_duration", "error": "duration_seconds out of range (1..10800)"}

    use_headless = (
        headless
        if headless is not None
        else (os.environ.get("QUIZ_TIMER_HEADLESS", "") == "1")
    )
    resolved_binary = binary_path if binary_path is not None else default_binary_path()
    app_bundle = None if (use_headless or binary_path is not None) else default_app_bundle_path()
    if use_headless or binary_path is not None:
        if not resolved_binary.is_file() or not os.access(resolved_binary, os.X_OK):
            return {
                "ok": False,
                "status": "binary_missing",
                "error": f"Compiled binary missing at {resolved_binary}; run bash scripts/build.sh",
                "binary": str(resolved_binary),
            }

    resolved_runtime = _resolve_gui_runtime_dir(runtime_dir, use_headless)
    safe_title = sanitize_title(title)

    control_lock_path = resolved_runtime / "control.lock"
    lock_fd = _open_no_follow(control_lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        return _start_timer_locked(
            duration_seconds=duration_seconds,
            title=safe_title,
            dedupe_key=dedupe_key,
            resolved_runtime=resolved_runtime,
            resolved_binary=resolved_binary,
            use_headless=use_headless,
            ack_timeout_seconds=ack_timeout_seconds,
            app_bundle_path=app_bundle,
        )
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def submit_pending_start(
    duration_seconds: int,
    conversation_id: str,
    dedupe_key: str,
    turn_binding: Dict[str, Any],
    source: str = "antigravity_stop",
    title: str = DEFAULT_TITLE,
    ttl_seconds: float = DEFAULT_PENDING_TTL_SECONDS,
    runtime_dir: Optional[Path] = None,
    now_epoch: Optional[float] = None,
) -> Dict[str, Any]:
    """Atomically queues a single-slot deferred start request (metadata/digests only, no raw chat).

    - Uses a dedicated `pending.lock` separate from `control.lock` so Stop hooks return
      immediately without waiting on GUI startup critical sections.
    - Generates a non-reusable cryptographic `request_token` per enqueue to prevent ABA races
      if `pending_start.json` is deleted and `pending_seq` resets.
    - Rejects duplicates already in `seen_turns.json` or already queued with the same `dedupe_key`.
    """
    if isinstance(duration_seconds, bool) or not isinstance(duration_seconds, int):
        return {"ok": False, "status": "invalid_duration"}
    if duration_seconds < MIN_DURATION_SECONDS or duration_seconds > MAX_DURATION_SECONDS:
        return {"ok": False, "status": "invalid_duration"}
    if not validate_identifier(conversation_id) or not validate_identifier(dedupe_key):
        return {"ok": False, "status": "invalid_identifier"}
    if not isinstance(turn_binding, dict):
        return {"ok": False, "status": "invalid_binding"}

    resolved_runtime = ensure_secure_runtime_dir(
        runtime_dir if runtime_dir is not None else default_runtime_dir()
    )
    pending_lock_path = resolved_runtime / "pending.lock"
    pending_path = resolved_runtime / "pending_start.json"
    seen_path = resolved_runtime / "seen_turns.json"

    lock_fd = _open_no_follow(pending_lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)

        entries = _load_seen_turns(seen_path)
        if any(item["key"] == dedupe_key for item in entries):
            return {"ok": True, "status": "duplicate"}

        existing = _read_json_file(pending_path)
        prev_seq = 0
        if isinstance(existing, dict):
            if isinstance(existing.get("pending_seq"), int):
                prev_seq = existing["pending_seq"]
            if existing.get("dedupe_key") == dedupe_key:
                return {"ok": True, "status": "duplicate_pending", "pending": existing}

        now_ts = now_epoch if now_epoch is not None else time.time()
        bounded_ttl = max(1.0, min(300.0, float(ttl_seconds)))
        pending_record: Dict[str, Any] = {
            "version": 1,
            "pending_seq": prev_seq + 1,
            "request_token": secrets.token_hex(16),
            "source": source,
            "conversation_id": conversation_id,
            "dedupe_key": dedupe_key,
            "duration_seconds": duration_seconds,
            "title": sanitize_title(title),
            "created_at": now_ts,
            "expires_at": now_ts + bounded_ttl,
            "turn_binding": turn_binding,
        }
        _atomic_write_json(pending_path, pending_record)
        return {"ok": True, "status": "queued", "pending": pending_record}
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def read_pending_start(runtime_dir: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    resolved_runtime = ensure_secure_runtime_dir(
        runtime_dir if runtime_dir is not None else default_runtime_dir()
    )
    return _read_json_file(resolved_runtime / "pending_start.json")


def _safe_unlink(path: Path) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def consume_pending_start(
    expected_seq: int,
    expected_token: str,
    runtime_dir: Optional[Path] = None,
    binary_path: Optional[Path] = None,
    headless: Optional[bool] = None,
    ack_timeout_seconds: float = 0.8,
    now_epoch: Optional[float] = None,
) -> Dict[str, Any]:
    """Atomically verifies BOTH `expected_seq` AND non-reusable `expected_token` under
    `pending.lock`, unlinks the verified slot, then launches the full original duration
    via `control.lock` + `_start_timer_locked`.
    """
    if isinstance(expected_seq, bool) or not isinstance(expected_seq, int) or expected_seq <= 0:
        return {"ok": False, "status": "invalid_seq"}
    clean_token = validate_identifier(expected_token)
    if clean_token is None:
        return {"ok": False, "status": "invalid_token"}

    use_headless = (
        headless
        if headless is not None
        else (os.environ.get("QUIZ_TIMER_HEADLESS", "") == "1")
    )
    resolved_binary = binary_path if binary_path is not None else default_binary_path()
    app_bundle = None if (use_headless or binary_path is not None) else default_app_bundle_path()
    if use_headless or binary_path is not None:
        if not resolved_binary.is_file() or not os.access(resolved_binary, os.X_OK):
            return {
                "ok": False,
                "status": "binary_missing",
                "error": f"Compiled binary missing at {resolved_binary}; run bash scripts/build.sh",
                "binary": str(resolved_binary),
            }

    resolved_runtime = _resolve_gui_runtime_dir(runtime_dir, use_headless)

    pending_lock_path = resolved_runtime / "pending.lock"
    pending_path = resolved_runtime / "pending_start.json"

    p_fd = _open_no_follow(pending_lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(p_fd, fcntl.LOCK_EX)

        pending = _read_json_file(pending_path)
        if not isinstance(pending, dict):
            return {"ok": False, "status": "no_pending"}

        actual_seq = pending.get("pending_seq")
        actual_token = pending.get("request_token")
        if actual_seq != expected_seq or actual_token != clean_token:
            # Either superseded by newer seq OR ABA slot with reused seq & different token!
            return {
                "ok": False,
                "status": "token_mismatch" if actual_token != clean_token else "superseded",
                "actual_seq": actual_seq,
            }

        now_ts = now_epoch if now_epoch is not None else time.time()
        expires_at = pending.get("expires_at")
        if not isinstance(expires_at, (int, float)) or now_ts > float(expires_at):
            _safe_unlink(pending_path)
            return {"ok": False, "status": "expired"}

        duration = pending.get("duration_seconds")
        dedupe_key = pending.get("dedupe_key")
        title = sanitize_title(pending.get("title"))
        if (
            isinstance(duration, bool)
            or not isinstance(duration, int)
            or duration < MIN_DURATION_SECONDS
            or duration > MAX_DURATION_SECONDS
            or not validate_identifier(dedupe_key)
        ):
            _safe_unlink(pending_path)
            return {"ok": False, "status": "invalid_pending"}

        # Consume verified slot atomically before releasing pending.lock.
        _safe_unlink(pending_path)
    finally:
        try:
            fcntl.flock(p_fd, fcntl.LOCK_UN)
        finally:
            os.close(p_fd)

    # Start the full-duration timer under control.lock (does not block Stop hooks on pending.lock).
    control_lock_path = resolved_runtime / "control.lock"
    c_fd = _open_no_follow(control_lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(c_fd, fcntl.LOCK_EX)
        return _start_timer_locked(
            duration_seconds=duration,
            title=title,
            dedupe_key=dedupe_key,
            resolved_runtime=resolved_runtime,
            resolved_binary=resolved_binary,
            use_headless=use_headless,
            ack_timeout_seconds=ack_timeout_seconds,
            app_bundle_path=app_bundle,
        )
    finally:
        try:
            fcntl.flock(c_fd, fcntl.LOCK_UN)
        finally:
            os.close(c_fd)


def discard_expired_pending(
    expected_seq: int,
    expected_token: str,
    runtime_dir: Optional[Path] = None,
    now_epoch: Optional[float] = None,
) -> Dict[str, Any]:
    """Atomically removes `pending_start.json` ONLY if it matches BOTH `expected_seq`
    AND `expected_token` and has expired.
    """
    clean_token = validate_identifier(expected_token)
    if clean_token is None:
        return {"ok": False, "status": "invalid_token"}

    resolved_runtime = ensure_secure_runtime_dir(
        runtime_dir if runtime_dir is not None else default_runtime_dir()
    )
    pending_lock_path = resolved_runtime / "pending.lock"
    pending_path = resolved_runtime / "pending_start.json"

    lock_fd = _open_no_follow(pending_lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        pending = _read_json_file(pending_path)
        if not isinstance(pending, dict):
            return {"ok": True, "status": "no_pending"}
        if pending.get("pending_seq") != expected_seq or pending.get("request_token") != clean_token:
            return {"ok": True, "status": "token_mismatch"}
        now_ts = now_epoch if now_epoch is not None else time.time()
        expires_at = pending.get("expires_at")
        if isinstance(expires_at, (int, float)) and now_ts <= float(expires_at):
            return {"ok": True, "status": "not_expired"}
        _safe_unlink(pending_path)
        return {"ok": True, "status": "expired_discarded"}
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def cancel_timer(
    runtime_dir: Optional[Path] = None,
    ack_timeout_seconds: float = 0.8,
) -> Dict[str, Any]:
    resolved_runtime = ensure_secure_runtime_dir(
        runtime_dir if runtime_dir is not None else default_runtime_dir()
    )
    control_lock_path = resolved_runtime / "control.lock"
    gui_lock_path = resolved_runtime / "gui.lock"
    command_path = resolved_runtime / "command.json"
    status_path = resolved_runtime / "status.json"

    lock_fd = _open_no_follow(control_lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)

        if not is_gui_lock_held(gui_lock_path):
            return {"ok": True, "status": "not_running"}

        next_seq = _next_sequence(command_path, status_path)
        _atomic_write_json(
            command_path,
            {
                "seq": next_seq,
                "action": "cancel",
                "created_at": time.time(),
            },
        )

        deadline = time.monotonic() + ack_timeout_seconds
        while time.monotonic() < deadline:
            st = _read_json_file(status_path)
            if st and isinstance(st.get("ack_seq"), int) and st["ack_seq"] >= next_seq:
                return {"ok": True, "status": "canceled", "response": st}
            if not is_gui_lock_held(gui_lock_path):
                return {"ok": True, "status": "canceled", "response": st}
            time.sleep(0.015)

        return {
            "ok": False,
            "status": "instance_unresponsive",
            "error": "Active timer holds gui.lock but did not acknowledge cancel within timeout",
        }
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def quit_timer(
    runtime_dir: Optional[Path] = None,
    ack_timeout_seconds: float = 1.0,
) -> Dict[str, Any]:
    """Requests the active GUI/listener instance (including desktop Quiz Timer.app) to exit cleanly."""
    resolved_runtime = ensure_secure_runtime_dir(
        runtime_dir if runtime_dir is not None else default_runtime_dir()
    )
    control_lock_path = resolved_runtime / "control.lock"
    gui_lock_path = resolved_runtime / "gui.lock"
    command_path = resolved_runtime / "command.json"
    status_path = resolved_runtime / "status.json"

    lock_fd = _open_no_follow(control_lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)

        if not is_gui_lock_held(gui_lock_path):
            return {"ok": True, "status": "not_running"}

        next_seq = _next_sequence(command_path, status_path)
        _atomic_write_json(
            command_path,
            {
                "seq": next_seq,
                "action": "quit",
                "created_at": time.time(),
            },
        )

        deadline = time.monotonic() + ack_timeout_seconds
        while time.monotonic() < deadline:
            if not is_gui_lock_held(gui_lock_path):
                st = _read_json_file(status_path)
                return {"ok": True, "status": "stopped", "response": st}
            time.sleep(0.015)

        return {
            "ok": False,
            "status": "instance_unresponsive",
            "error": "Active timer holds gui.lock but did not exit after quit command within timeout",
        }
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def query_status(runtime_dir: Optional[Path] = None) -> Dict[str, Any]:
    resolved_runtime = ensure_secure_runtime_dir(
        runtime_dir if runtime_dir is not None else default_runtime_dir()
    )
    gui_lock_path = resolved_runtime / "gui.lock"
    status_path = resolved_runtime / "status.json"
    st = _read_json_file(status_path)
    if not is_gui_lock_held(gui_lock_path):
        res: Dict[str, Any] = {"ok": True, "status": "not_running"}
        if st is not None:
            res["last_status"] = st
        return res
    if st and st.get("state") == "window_server_unavailable":
        return {
            "ok": False,
            "status": "window_server_unavailable",
            "error": _extract_status_error(st) or "WindowServer graphical session unavailable",
            "response": st,
        }
    if st and st.get("state") == "running":
        return {"ok": True, "status": "running", "response": st}
    if st and st.get("state") == "scheduled":
        return {"ok": True, "status": "scheduled", "response": st}
    if st and st.get("state") in ("idle", "finished", "canceled"):
        return {"ok": True, "status": "idle", "response": st}
    return {"ok": True, "status": "starting", "response": st}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Control the local macOS quiz-timer HUD.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--duration", type=int, help="Start/replace timer immediately with seconds (1..10800)")
    group.add_argument(
        "--schedule",
        type=int,
        metavar="SECONDS",
        help=f"Schedule full-duration countdown (1..10800) to start after --delay seconds (default {DEFAULT_DELAY_SECONDS})",
    )
    group.add_argument("--cancel", action="store_true", help="Cancel active or scheduled timer")
    group.add_argument("--quit", action="store_true", help="Stop running Quiz Timer.app / timer instance")
    group.add_argument("--status", action="store_true", help="Query active/scheduled/idle timer & HUD visibility status")
    group.add_argument(
        "--consume-pending",
        type=int,
        metavar="SEQ",
        help="Atomically consume pending_start.json matching SEQ and --pending-token",
    )
    group.add_argument(
        "--discard-expired-pending",
        type=int,
        metavar="SEQ",
        help="Atomically remove expired pending_start.json matching SEQ and --pending-token",
    )
    group.add_argument("--pending-status", action="store_true", help="Inspect current pending slot")
    parser.add_argument(
        "--delay",
        type=int,
        default=DEFAULT_DELAY_SECONDS,
        help=f"Delay in seconds before --schedule starts (1..60, default {DEFAULT_DELAY_SECONDS})",
    )
    parser.add_argument("--pending-token", default=None, help="Non-reusable request_token for pending ops")
    parser.add_argument("--title", default=DEFAULT_TITLE, help="Short HUD title")
    parser.add_argument("--runtime-dir", default=None, help="Override runtime directory (headless tests only)")
    parser.add_argument("--headless", action="store_true", help="Run without AppKit window (for tests)")
    args = parser.parse_args(argv)

    use_headless = True if args.headless else (os.environ.get("QUIZ_TIMER_HEADLESS", "") == "1")
    rdir = Path(args.runtime_dir) if args.runtime_dir else None
    try:
        if not use_headless:
            rdir = _resolve_gui_runtime_dir(rdir, use_headless=False)

        if args.cancel:
            res = cancel_timer(runtime_dir=rdir)
        elif args.quit:
            res = quit_timer(runtime_dir=rdir)
        elif args.status:
            res = query_status(runtime_dir=rdir)
        elif args.schedule is not None:
            res = schedule_timer(
                duration_seconds=args.schedule,
                delay_seconds=args.delay,
                title=args.title,
                runtime_dir=rdir,
                headless=use_headless,
            )
        elif args.consume_pending is not None:
            res = consume_pending_start(
                expected_seq=args.consume_pending,
                expected_token=args.pending_token or "",
                runtime_dir=rdir,
                headless=use_headless,
            )
        elif args.discard_expired_pending is not None:
            res = discard_expired_pending(
                expected_seq=args.discard_expired_pending,
                expected_token=args.pending_token or "",
                runtime_dir=rdir,
            )
        elif args.pending_status:
            pending = read_pending_start(runtime_dir=rdir)
            res = {"ok": True, "status": "pending" if pending else "no_pending", "pending": pending}
        else:
            res = start_timer(
                duration_seconds=args.duration,
                title=args.title,
                runtime_dir=rdir,
                headless=use_headless,
            )
    except (RuntimeError, OSError) as exc:
        res = {"ok": False, "status": "runtime_dir_error", "error": str(exc)}
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
