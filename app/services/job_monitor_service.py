"""Monitor runmanager status JSON files, tmux sessions, and dry-run Submitter.py."""

from __future__ import annotations

import fcntl
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from app.paths import RepoPaths


def _summarize_stat_payload(data: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    runs: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for run_key, entry in sorted(data.items()):
        if not isinstance(entry, dict):
            continue
        stat = str(entry.get("stat", "UNKNOWN"))
        prog = entry.get("prog", "?")
        nseg = entry.get("nseg", "?")
        counts[stat] = counts.get(stat, 0) + 1
        runs.append(
            {
                "run": str(run_key),
                "stat": stat,
                "prog": str(prog),
                "nseg": str(nseg),
            }
        )

    if not runs:
        return "EMPTY", runs
    if len(counts) == 1:
        return next(iter(counts)), runs
    if any(k in counts for k in ("ERROR", "FAIL", "FAILED", "TERM")):
        return "ERROR", runs
    if any(k in counts for k in ("RUN", "RUNNING", "SUBMIT", "PEND", "PENDING", "INIT")):
        return "RUNNING", runs
    return "MIXED", runs


class JobMonitorService:
    """Read-only monitoring of runmanager stat files and tmux sessions, plus Submitter --dry-run."""

    def __init__(self, paths: RepoPaths) -> None:
        self.paths = paths

    def list_tmux_sessions(self) -> dict[str, Any]:
        if shutil.which("tmux") is None:
            return {"available": False, "sessions": [], "error": "tmux not found in PATH"}
        try:
            proc = subprocess.run(
                [
                    "tmux",
                    "list-sessions",
                    "-F",
                    "#{session_name}\t#{session_created}\t#{session_attached}\t#{session_windows}",
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return {"available": True, "sessions": [], "error": str(exc)}

        if proc.returncode != 0:
            stderr = proc.stderr.strip()
            # No server running is normal when no tmux sessions exist.
            if "no server running" in stderr.lower() or "failed to connect" in stderr.lower():
                return {"available": True, "sessions": [], "error": ""}
            return {"available": True, "sessions": [], "error": stderr}

        sessions: list[dict[str, Any]] = []
        for line in proc.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) < 4:
                continue
            created_str = parts[1]
            try:
                created_fmt = datetime.fromtimestamp(int(parts[1])).strftime(
                    "%Y-%m-%d %H:%M:%S"
                )
            except ValueError:
                created_fmt = created_str
            sessions.append(
                {
                    "name": parts[0],
                    "created": created_fmt,
                    "attached": parts[2] != "0",
                    "windows": parts[3],
                }
            )
        return {"available": True, "sessions": sessions, "error": ""}

    def read_runmanager_stats(self, limit: int = 30) -> dict[str, Any]:
        stat_dir = self.paths.runmanager_stat_dir
        try:
            resolved_dir = stat_dir.resolve()
        except OSError:
            resolved_dir = stat_dir

        if not resolved_dir.is_dir():
            return {
                "available": False,
                "stat_dir": str(stat_dir),
                "jobs": [],
                "error": f"runmanager stat directory not found: {stat_dir}",
            }

        files: list[tuple[float, Path]] = []
        try:
            for path in resolved_dir.glob("*.json"):
                if not path.is_file():
                    continue
                try:
                    files.append((path.stat().st_mtime, path))
                except OSError:
                    continue
        except OSError as exc:
            return {
                "available": False,
                "stat_dir": str(stat_dir),
                "jobs": [],
                "error": str(exc),
            }

        files.sort(key=lambda item: item[0], reverse=True)
        jobs: list[dict[str, Any]] = []
        for mtime, path in files[:limit]:
            try:
                with path.open("r", encoding="utf-8", errors="replace") as fh:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_SH)
                    try:
                        data = json.load(fh)
                    finally:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except (OSError, ValueError) as exc:
                jobs.append(
                    {
                        "name": path.name,
                        "path": str(path),
                        "mtime": datetime.fromtimestamp(mtime).strftime(
                            "%Y-%m-%d %H:%M:%S"
                        ),
                        "overall": "UNREADABLE",
                        "summary": str(exc),
                        "runs": [],
                    }
                )
                continue

            if not isinstance(data, dict):
                jobs.append(
                    {
                        "name": path.name,
                        "path": str(path),
                        "mtime": datetime.fromtimestamp(mtime).strftime(
                            "%Y-%m-%d %H:%M:%S"
                        ),
                        "overall": "INVALID",
                        "summary": "Expected JSON object",
                        "runs": [],
                    }
                )
                continue

            overall, runs = _summarize_stat_payload(data)
            summary = "; ".join(
                f"run{int(r['run']):05d}: {r['stat']} ({r['prog']}/{r['nseg']})"
                if r["run"].isdigit()
                else f"{r['run']}: {r['stat']} ({r['prog']}/{r['nseg']})"
                for r in runs
            )
            jobs.append(
                {
                    "name": path.name,
                    "path": str(path),
                    "mtime": datetime.fromtimestamp(mtime).strftime(
                        "%Y-%m-%d %H:%M:%S"
                    ),
                    "overall": overall,
                    "summary": summary or "(empty)",
                    "runs": runs,
                }
            )

        return {
            "available": True,
            "stat_dir": str(resolved_dir),
            "jobs": jobs,
            "error": "",
        }

    def dry_run_submitter(self, run_number: int, key: str) -> dict[str, Any]:
        script = self.paths.script_dir / "Submitter.py"
        cmd = [sys.executable, str(script), str(int(run_number)), key, "--dry-run"]
        command_str = f"python3 script/Submitter.py {int(run_number)} {key} --dry-run"
        if not script.is_file():
            return {
                "ok": False,
                "exit_code": -1,
                "command": command_str,
                "output": f"Submitter.py not found: {script}",
            }
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(self.paths.repo_root),
                capture_output=True,
                text=True,
                timeout=15,
            )
            output = "\n".join(
                part for part in (proc.stdout.strip(), proc.stderr.strip()) if part
            )
            return {
                "ok": proc.returncode == 0,
                "exit_code": proc.returncode,
                "command": command_str,
                "output": output or "(no output)",
            }
        except (OSError, subprocess.SubprocessError) as exc:
            return {
                "ok": False,
                "exit_code": -1,
                "command": command_str,
                "output": str(exc),
            }
