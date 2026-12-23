"""Read-only monitor for runmanager status JSON files and tmux sessions."""

from __future__ import annotations

import fcntl
import json
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from app.paths import RepoPaths

_TMUX_SUBMITTER_RE = re.compile(r"^job_(\d+)_([0-9a-fA-F]+)_(\d+)$")
_STAT_SUBMITTER_RE = re.compile(
    r"^runlist_(.+?)_(production|others)_(\d+)_(\d+)_([0-9a-fA-F]+)_(\d+)\.json$"
)
_ERROR_STATES = ("ERROR", "FAIL", "FAILED", "TERM", "TERMINATED", "EXIT")
_ACTIVE_STATES = (
    "RUN",
    "RUNNING",
    "SUBMIT",
    "PEND",
    "PENDING",
    "INIT",
    "PURGED",
    "STAGED",
    "BJOB-RUNNING",
    "BJOB-DONE",
    "MERGING",
)
_ACTIVE_OVERALL_STATES = set(_ACTIVE_STATES)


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
    if any(k in counts for k in _ERROR_STATES):
        return "ERROR", runs
    if any(k in counts for k in _ACTIVE_STATES):
        return "RUNNING", runs
    return "MIXED", runs


class JobMonitorService:
    """Read-only monitoring of runmanager stat files and tmux sessions."""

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
                        "mtime_epoch": mtime,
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
                        "mtime_epoch": mtime,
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
                    "mtime_epoch": mtime,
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

    def list_lsf_jobs(self) -> dict[str, Any]:
        if shutil.which("bjobs") is None:
            return {"available": False, "total": 0, "counts": {}, "jobs": [], "error": ""}
        try:
            proc = subprocess.run(
                ["bjobs", "-w"],
                capture_output=True,
                text=True,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return {"available": True, "total": 0, "counts": {}, "jobs": [], "error": str(exc)}

        combined = "\n".join(p for p in (proc.stdout.strip(), proc.stderr.strip()) if p)
        if "no unfinished job found" in combined.lower():
            return {"available": True, "total": 0, "counts": {}, "jobs": [], "error": ""}
        if proc.returncode != 0:
            return {
                "available": True,
                "total": 0,
                "counts": {},
                "jobs": [],
                "error": proc.stderr.strip() or proc.stdout.strip() or f"bjobs exit={proc.returncode}",
            }

        jobs: list[dict[str, Any]] = []
        counts: dict[str, int] = {}
        for line in proc.stdout.splitlines():
            parts = line.split()
            if len(parts) < 7 or not parts[0].isdigit():
                continue
            stat = parts[2]
            counts[stat] = counts.get(stat, 0) + 1
            jobs.append(
                {
                    "job_id": parts[0],
                    "user": parts[1],
                    "stat": stat,
                    "queue": parts[3],
                    "exec_host": parts[5],
                    "job_name": parts[6],
                    "submit_time": " ".join(parts[7:]) if len(parts) >= 8 else "",
                }
            )
        return {
            "available": True,
            "total": len(jobs),
            "counts": counts,
            "jobs": jobs,
            "error": "",
        }

    def list_active_jobs(
        self,
        gui_submitter_jobs: list[dict[str, Any]] | None = None,
        include_bjobs: bool = False,
    ) -> dict[str, Any]:
        tmux = self.list_tmux_sessions()
        stats = self.read_runmanager_stats(limit=50)

        stat_by_key: dict[tuple[str, str], dict[str, Any]] = {}
        for entry in stats.get("jobs", []):
            match = _STAT_SUBMITTER_RE.match(str(entry.get("name", "")))
            if match:
                program, run_type, first_run, last_run, batch, idx = match.groups()
                stat_by_key[(batch, idx)] = {
                    "program": program,
                    "run_type": run_type,
                    "first_run": first_run,
                    "last_run": last_run,
                    "entry": entry,
                }

        gui_active = [j for j in (gui_submitter_jobs or []) if j.get("running")]
        gui_by_session: dict[str, str] = {}
        gui_by_batch: dict[str, str] = {}
        unassigned_by_run: dict[int, list[str]] = {}
        for j in gui_active:
            jid = str(j.get("job_id", ""))
            sessions = j.get("sessions") or []
            batches = j.get("batches") or []
            for s in sessions:
                gui_by_session[str(s)] = jid
            for b in batches:
                gui_by_batch[str(b)] = jid
            if not sessions and not batches:
                try:
                    run_no = int(j["run_number"])
                except (KeyError, TypeError, ValueError):
                    continue
                unassigned_by_run.setdefault(run_no, []).append(jid)
        gui_by_run: dict[int, str] = {
            r: ids[0] for r, ids in unassigned_by_run.items() if len(ids) == 1
        }

        active_jobs: list[dict[str, Any]] = []
        tmux_runs: set[int] = set()
        matched_gui_ids: set[str] = set()

        for sess in tmux.get("sessions", []):
            sess_name = str(sess.get("name", ""))
            match = _TMUX_SUBMITTER_RE.match(sess_name)
            if not match:
                continue
            run_no = int(match.group(1))
            batch = match.group(2)
            idx = match.group(3)
            tmux_runs.add(run_no)
            gui_job_id = (
                gui_by_session.get(sess_name)
                or gui_by_batch.get(batch)
                or gui_by_run.get(run_no, "")
            )
            if gui_job_id:
                matched_gui_ids.add(gui_job_id)
            stat_info = stat_by_key.get((batch, idx))
            if stat_info is not None:
                entry = stat_info["entry"]
                name = stat_info["program"]
                status = str(entry.get("overall", "RUNNING"))
                summary = str(entry.get("summary", ""))
                updated_at = str(entry.get("mtime", sess.get("created", "")))
            else:
                name = "Submitter"
                status = "STARTING"
                summary = "起動中 (runmanager stat 待機)"
                updated_at = str(sess.get("created", ""))

            active_jobs.append(
                {
                    "id": sess_name,
                    "source": "tmux",
                    "run_number": run_no,
                    "name": name,
                    "status": status,
                    "started_at": str(sess.get("created", "")),
                    "updated_at": updated_at,
                    "summary": summary,
                    "session": sess_name,
                    "gui_job_id": gui_job_id,
                }
            )

        for j in gui_active:
            jid = str(j.get("job_id", ""))
            if jid in matched_gui_ids:
                continue
            try:
                run_no = int(j["run_number"])
            except (KeyError, TypeError, ValueError):
                continue
            active_jobs.append(
                {
                    "id": jid,
                    "source": "gui",
                    "run_number": run_no,
                    "name": str(j.get("key", "Submitter")),
                    "status": "STARTING",
                    "started_at": str(j.get("started_at", "")),
                    "updated_at": f"{j.get('elapsed_sec', 0)}s",
                    "summary": str(j.get("last_line") or "Submitter 起動中..."),
                    "session": "-",
                    "gui_job_id": jid,
                }
            )

        if include_bjobs:
            lsf = self.list_lsf_jobs()
        else:
            lsf = {"available": False, "total": 0, "counts": {}, "jobs": [], "error": ""}

        now_epoch = time.time()
        max_stale_sec = 6 * 3600
        for entry in stats.get("jobs", []):
            name = str(entry.get("name", ""))
            if _STAT_SUBMITTER_RE.match(name):
                continue
            overall = str(entry.get("overall", ""))
            if overall not in _ACTIVE_OVERALL_STATES:
                continue
            mtime_epoch = float(entry.get("mtime_epoch", 0.0) or 0.0)
            is_recent = (now_epoch - mtime_epoch) <= max_stale_sec
            has_lsf = include_bjobs and lsf["total"] > 0
            if not (is_recent or has_lsf):
                continue
            active_jobs.append(
                {
                    "id": name,
                    "source": "runmanager",
                    "run_number": None,
                    "name": name,
                    "status": overall,
                    "started_at": str(entry.get("mtime", "")),
                    "updated_at": str(entry.get("mtime", "")),
                    "summary": str(entry.get("summary", "")),
                    "session": "-",
                    "gui_job_id": "",
                }
            )

        if not active_jobs and lsf["jobs"]:
            for job in lsf["jobs"][:30]:
                active_jobs.append(
                    {
                        "id": f"bjobs_{job['job_id']}",
                        "source": "bjobs",
                        "run_number": None,
                        "name": str(job.get("job_name", "")),
                        "status": str(job.get("stat", "")),
                        "started_at": str(job.get("submit_time", "")),
                        "updated_at": str(job.get("submit_time", "")),
                        "summary": f"JOBID {job['job_id']} / queue {job['queue']}",
                        "session": str(job.get("exec_host", "-")),
                        "gui_job_id": "",
                    }
                )

        return {
            "active_jobs": active_jobs,
            "active_count": len(active_jobs),
            "active_tmux_runs": sorted(tmux_runs),
            "lsf": lsf,
            "jobs": stats,
            "tmux": tmux,
        }
