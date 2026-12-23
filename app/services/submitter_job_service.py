"""Concurrent background manager for Submitter.py monitor processes (stdlib only)."""

from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from app.paths import RepoPaths

_START_SESSION_RE = re.compile(r"start session:\s*(job_(\d+)_([0-9a-fA-F]+)_(\d+))")


def _signal_process_group(proc: subprocess.Popen[str], sig: int) -> None:
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.send_signal(sig)
        except OSError:
            pass


@dataclass
class _SubmitterJob:
    job_id: str
    run_number: int
    key: str
    command: list[str]
    command_str: str
    status: str
    started_at: str
    started_mono: float
    finished_at: str
    elapsed_sec: float
    exit_code: int | None
    stop_requested: bool
    proc: subprocess.Popen[str] | None
    log_buf: str
    log_file: Path
    last_line: str
    sessions: set[str] = field(default_factory=set)
    batches: set[str] = field(default_factory=set)
    conf_phase: bool = True


class SubmitterJobService:
    """Launch, track, inspect, and stop multiple Submitter.py runs independently."""

    def __init__(
        self,
        paths: RepoPaths,
        max_chars: int = 100_000,
        max_jobs: int = 100,
    ) -> None:
        self.paths = paths
        self._max_chars = max_chars
        self._max_jobs = max_jobs
        self._lock = threading.Lock()
        self._seq = 0
        self._jobs: dict[str, _SubmitterJob] = {}

    def _log_dir(self) -> Path:
        log_dir = self.paths.cache_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        return log_dir

    def _write_log_file(self, path: Path, text: str) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8", errors="replace") as fh:
                fh.write(text)
        except OSError:
            pass

    def _append_locked(self, job: _SubmitterJob, text: str) -> None:
        if not text:
            return
        job.log_buf += text
        if len(job.log_buf) > self._max_chars:
            keep = int(self._max_chars * 0.75)
            job.log_buf = job.log_buf[-keep:]
        for line in text.splitlines():
            stripped = line.strip()
            if stripped:
                job.last_line = stripped
        self._write_log_file(job.log_file, text)

    def _evict_finished_locked(self) -> None:
        if len(self._jobs) < self._max_jobs:
            return
        finished = [j for j in self._jobs.values() if j.status != "RUNNING"]
        finished.sort(key=lambda j: j.started_mono)
        while len(self._jobs) >= self._max_jobs and finished:
            oldest = finished.pop(0)
            self._jobs.pop(oldest.job_id, None)

    def _snapshot_locked(self, job: _SubmitterJob) -> dict[str, Any]:
        running = job.status == "RUNNING"
        elapsed = time.monotonic() - job.started_mono if running else job.elapsed_sec
        return {
            "job_id": job.job_id,
            "run_number": job.run_number,
            "key": job.key,
            "command": job.command_str,
            "status": job.status,
            "running": running,
            "exit_code": job.exit_code,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
            "elapsed_sec": round(elapsed, 1),
            "last_line": job.last_line,
            "log_file": str(job.log_file),
            "sessions": sorted(job.sessions),
            "batches": sorted(job.batches),
            "conf_phase": job.conf_phase,
        }

    def is_in_conf_phase(self) -> bool:
        with self._lock:
            return any(
                j.status == "RUNNING" and j.conf_phase for j in self._jobs.values()
            )

    def launch(
        self,
        run_number: int,
        key: str,
        cmd: Sequence[str] | None = None,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        run_no = int(run_number)
        if not (1 <= run_no <= 99999):
            raise ValueError(f"Invalid run number: {run_no} (expected 1..99999)")
        if cmd is None:
            script = self.paths.script_dir / "Submitter.py"
            if not script.is_file():
                raise FileNotFoundError(f"Submitter.py not found: {script}")
            cmd_list = [sys.executable, str(script), str(run_no), key]
        else:
            cmd_list = [str(part) for part in cmd]

        command_str = shlex.join(cmd_list)
        safe_key = re.sub(r"[^A-Za-z0-9_.-]+", "_", key)
        now = datetime.now()
        started_at = now.strftime("%Y-%m-%d %H:%M:%S")
        ts = now.strftime("%Y%m%d_%H%M%S")

        with self._lock:
            for existing in self._jobs.values():
                if (
                    existing.status == "RUNNING"
                    and existing.run_number == run_no
                    and existing.key == key
                ):
                    return (
                        False,
                        f"Submitter {run_no} {key} はすでに実行中です",
                        None,
                    )

            self._evict_finished_locked()
            self._seq += 1
            job_id = f"sub_{ts}_{self._seq:02d}"
            log_file = self._log_dir() / f"submitter_{job_id}_run{run_no}_{safe_key}.log"
            job = _SubmitterJob(
                job_id=job_id,
                run_number=run_no,
                key=key,
                command=cmd_list,
                command_str=command_str,
                status="RUNNING",
                started_at=started_at,
                started_mono=time.monotonic(),
                finished_at="",
                elapsed_sec=0.0,
                exit_code=None,
                stop_requested=False,
                proc=None,
                log_buf="",
                log_file=log_file,
                last_line="",
            )
            self._jobs[job_id] = job
            self._append_locked(job, f"[{started_at}] $ {command_str}\n")

        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        try:
            proc = subprocess.Popen(
                cmd_list,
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
                self._append_locked(job, f"[ERROR] Failed to start Submitter: {exc}\n")
                job.status = "ERROR"
                job.conf_phase = False
                job.exit_code = -1
                job.finished_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                job.elapsed_sec = time.monotonic() - job.started_mono
                snap = self._snapshot_locked(job)
            return False, str(exc), snap

        with self._lock:
            job.proc = proc
            snap = self._snapshot_locked(job)

        thread = threading.Thread(
            target=self._reader_loop, args=(job, proc), daemon=True
        )
        thread.start()
        return True, f"Submitter 起動: run {run_no} {key}", snap

    def _reader_loop(self, job: _SubmitterJob, proc: subprocess.Popen[str]) -> None:
        try:
            if proc.stdout is not None:
                for line in proc.stdout:
                    with self._lock:
                        self._append_locked(job, line)
                        match = _START_SESSION_RE.search(line)
                        if match:
                            job.sessions.add(match.group(1))
                            job.batches.add(match.group(3))
                            job.conf_phase = False
        except Exception as exc:
            with self._lock:
                self._append_locked(job, f"[ERROR] Output reader error: {exc}\n")
        finally:
            exit_code = proc.wait()
            with self._lock:
                elapsed = time.monotonic() - job.started_mono
                finished_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                if job.stop_requested:
                    status = "STOPPED"
                elif exit_code == 0:
                    status = "SUCCESS"
                else:
                    status = "UNCONFIRMED"
                self._append_locked(
                    job,
                    f"[INFO] Finished Submitter {job.run_number} {job.key} "
                    f"(status={status}, exit={exit_code}, {elapsed:.2f}s)\n",
                )
                job.proc = None
                job.conf_phase = False
                job.exit_code = exit_code
                job.elapsed_sec = elapsed
                job.finished_at = finished_at
                job.status = status

    def stop(self, job_id: str) -> tuple[bool, str]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False, f"Unknown Submitter job: {job_id}"
            proc = job.proc
            if job.status != "RUNNING" or proc is None:
                return False, f"Submitter job is not running: {job_id}"
            job.stop_requested = True
            self._append_locked(
                job,
                "[INFO] Sending terminate to Submitter monitor (tmux & LSF jobs keep running)\n",
            )
            label = f"run {job.run_number} {job.key}"

        _signal_process_group(proc, signal.SIGTERM)

        def _watchdog() -> None:
            time.sleep(3.0)
            if proc.poll() is None:
                with self._lock:
                    self._append_locked(
                        job,
                        f"[WARN] Force killing Submitter monitor: {label}\n",
                    )
                _signal_process_group(proc, signal.SIGKILL)

        threading.Thread(target=_watchdog, daemon=True).start()
        return True, f"停止要求を送信しました: {label}"

    def stop_all(self) -> None:
        procs: list[subprocess.Popen[str]] = []
        with self._lock:
            for job in self._jobs.values():
                if job.status == "RUNNING" and job.proc is not None:
                    job.stop_requested = True
                    job.conf_phase = False
                    self._append_locked(
                        job,
                        "[INFO] Server shutting down; stopping Submitter monitor "
                        "(tmux & LSF jobs keep running)\n",
                    )
                    procs.append(job.proc)
        for proc in procs:
            _signal_process_group(proc, signal.SIGTERM)

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            items = sorted(
                self._jobs.values(),
                key=lambda j: j.started_mono,
                reverse=True,
            )
            return [self._snapshot_locked(j) for j in items]

    def summary_counts(self) -> dict[str, Any]:
        with self._lock:
            running_jobs = [j for j in self._jobs.values() if j.status == "RUNNING"]
            return {
                "running": len(running_jobs),
                "total": len(self._jobs),
                "active_keys": [f"{j.run_number}:{j.key}" for j in running_jobs],
            }

    def get_log(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise FileNotFoundError(f"Unknown Submitter job: {job_id}")
            snap = self._snapshot_locked(job)
            snap["log_text"] = job.log_buf
            return snap
