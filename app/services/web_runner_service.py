"""Pure-stdlib subprocess runner with incremental log buffering for the local Web UI."""

from __future__ import annotations

import os
import shlex
import signal
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from app.paths import RepoPaths


def _signal_process_group(proc: subprocess.Popen[str], sig: int) -> None:
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.send_signal(sig)
        except OSError:
            pass


class WebRunnerService:
    """Runs at most one foreground-managed child command at a time and persists logs to disk."""

    def __init__(self, paths: RepoPaths, max_chars: int = 200_000) -> None:
        self.paths = paths
        self._max_chars = max_chars
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._running = False
        self._is_param_writer = False
        self._label = ""
        self._started_at = 0.0
        self._exit_code: int | None = None
        self._elapsed_sec = 0.0
        self._finished_seq = 0
        self._log_buf = ""
        self._log_base = 0  # global char offset of _log_buf[0]
        self._log_file_path: Path | None = None

    def _current_log_file(self) -> Path:
        log_dir = self.paths.cache_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        return log_dir / f"gui_{datetime.now().strftime('%Y%m%d')}.log"

    def _write_log_file(self, text: str) -> None:
        try:
            path = self._log_file_path or self._current_log_file()
            self._log_file_path = path
            with path.open("a", encoding="utf-8", errors="replace") as fh:
                fh.write(text)
        except OSError:
            pass

    def _append_locked(self, text: str) -> None:
        if not text:
            return
        self._log_buf += text
        if len(self._log_buf) > self._max_chars:
            drop = len(self._log_buf) - int(self._max_chars * 0.75)
            self._log_buf = self._log_buf[drop:]
            self._log_base += drop
        self._write_log_file(text)

    def is_param_writer_running(self) -> bool:
        with self._lock:
            return self._running and self._is_param_writer

    def start(
        self,
        cmd: Sequence[str],
        label: str,
        is_param_writer: bool = False,
    ) -> tuple[bool, str]:
        with self._lock:
            if self._running:
                return False, f"Another command is already running: {self._label}"
            self._running = True
            self._is_param_writer = bool(is_param_writer)
            self._label = label
            self._started_at = time.monotonic()
            self._exit_code = None
            self._elapsed_sec = 0.0
            self._log_file_path = self._current_log_file()
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._append_locked(f"\n[{ts}] $ {shlex.join(cmd)}\n")

        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        try:
            proc = subprocess.Popen(
                list(cmd),
                cwd=str(self.paths.repo_root),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                start_new_session=True,
                env=env,
            )
        except OSError as exc:
            with self._lock:
                self._append_locked(f"[ERROR] Failed to start: {exc}\n")
                self._running = False
                self._is_param_writer = False
                self._exit_code = -1
                self._elapsed_sec = time.monotonic() - self._started_at
                self._finished_seq += 1
            return False, str(exc)

        with self._lock:
            self._proc = proc

        thread = threading.Thread(
            target=self._reader_loop, args=(proc, label), daemon=True
        )
        thread.start()
        return True, f"Started: {label}"

    def _reader_loop(self, proc: subprocess.Popen[str], label: str) -> None:
        try:
            if proc.stdout is not None:
                for line in proc.stdout:
                    with self._lock:
                        self._append_locked(line)
        except Exception as exc:
            with self._lock:
                self._append_locked(f"[ERROR] Output reader error: {exc}\n")
        finally:
            exit_code = proc.wait()
            with self._lock:
                elapsed = time.monotonic() - self._started_at
                self._append_locked(
                    f"[INFO] Finished {label} (exit={exit_code}, {elapsed:.2f}s)\n"
                )
                self._proc = None
                self._running = False
                self._is_param_writer = False
                self._exit_code = exit_code
                self._elapsed_sec = elapsed
                self._finished_seq += 1

    def stop(self) -> tuple[bool, str]:
        with self._lock:
            proc = self._proc
            running = self._running
            label = self._label
            if not running or proc is None:
                return False, "No running command"
            self._append_locked(f"[INFO] Sending terminate to: {label}\n")

        _signal_process_group(proc, signal.SIGTERM)

        def _watchdog() -> None:
            time.sleep(3.0)
            if proc.poll() is None:
                with self._lock:
                    self._append_locked(f"[WARN] Force killing: {label}\n")
                _signal_process_group(proc, signal.SIGKILL)

        threading.Thread(target=_watchdog, daemon=True).start()
        return True, f"Terminate sent to: {label}"

    def clear(self) -> int:
        with self._lock:
            self._log_base += len(self._log_buf)
            self._log_buf = ""
            return self._log_base

    def status(self, since: int = 0) -> dict[str, Any]:
        with self._lock:
            since_int = max(0, int(since))
            truncated = False
            if since_int < self._log_base:
                truncated = self._log_base > 0
                start_idx = 0
            else:
                start_idx = since_int - self._log_base
            chunk = self._log_buf[start_idx:] if start_idx < len(self._log_buf) else ""
            next_offset = self._log_base + len(self._log_buf)
            return {
                "running": self._running,
                "label": self._label if self._running else "",
                "exit_code": self._exit_code,
                "elapsed_sec": round(self._elapsed_sec, 2),
                "finished_seq": self._finished_seq,
                "log_chunk": chunk,
                "next_offset": next_offset,
                "truncated": truncated,
                "log_file": str(self._log_file_path or (self.paths.cache_dir / "logs" / f"gui_{datetime.now().strftime('%Y%m%d')}.log")),
            }
