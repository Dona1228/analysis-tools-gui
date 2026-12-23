"""Unit tests for JobMonitorService."""

from __future__ import annotations

import json
from pathlib import Path

from app.paths import RepoPaths
from app.services.job_monitor_service import JobMonitorService


def test_read_runmanager_stats(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    stat_dir = repo / "hyps-analyzer" / "runmanager" / "stat"
    stat_dir.mkdir(parents=True)

    (stat_dir / "job_done.json").write_text(
        json.dumps(
            {
                "7000": {"stat": "DONE", "prog": 10, "nseg": 10},
                "7001": {"stat": "DONE", "prog": 8, "nseg": 8},
            }
        ),
        encoding="utf-8",
    )
    (stat_dir / "job_mixed.json").write_text(
        json.dumps(
            {
                "7029": {"stat": "DONE", "prog": 5, "nseg": 5},
                "7030": {"stat": "RUNNING", "prog": 2, "nseg": 5},
            }
        ),
        encoding="utf-8",
    )
    (stat_dir / "job_bad.json").write_text("{not-json", encoding="utf-8")

    svc = JobMonitorService(RepoPaths.from_repo_root(repo))
    res = svc.read_runmanager_stats()
    assert res["available"] is True
    by_name = {j["name"]: j for j in res["jobs"]}
    assert by_name["job_done.json"]["overall"] == "DONE"
    assert by_name["job_mixed.json"]["overall"] == "RUNNING"
    assert by_name["job_bad.json"]["overall"] == "UNREADABLE"


def test_read_runmanager_stats_missing_dir(tmp_path: Path) -> None:
    svc = JobMonitorService(RepoPaths.from_repo_root(tmp_path / "missing"))
    res = svc.read_runmanager_stats()
    assert res["available"] is False
    assert res["jobs"] == []
