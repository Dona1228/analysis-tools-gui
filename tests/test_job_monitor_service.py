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


def test_read_runmanager_singlerun_statuses(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    stat_dir = repo / "hyps-analyzer" / "runmanager" / "stat"
    stat_dir.mkdir(parents=True)

    for name, payload in (
        ("s_bjob.json", {"7000": {"stat": "BJOB-RUNNING", "prog": 3, "nseg": 10}}),
        ("s_merge.json", {"7001": {"stat": "MERGING", "prog": 10, "nseg": 10}}),
        ("s_purged.json", {"7002": {"stat": "PURGED", "prog": 0, "nseg": 5}}),
        ("s_staged.json", {"7003": {"stat": "STAGED", "prog": 0, "nseg": 5}}),
        ("s_term.json", {"7004": {"stat": "TERMINATED", "prog": 1, "nseg": 5}}),
        (
            "s_mix_active.json",
            {
                "7005": {"stat": "DONE", "prog": 5, "nseg": 5},
                "7006": {"stat": "BJOB-RUNNING", "prog": 1, "nseg": 5},
            },
        ),
        (
            "s_mix_term.json",
            {
                "7007": {"stat": "DONE", "prog": 5, "nseg": 5},
                "7008": {"stat": "TERMINATED", "prog": 1, "nseg": 5},
            },
        ),
    ):
        (stat_dir / name).write_text(json.dumps(payload), encoding="utf-8")

    svc = JobMonitorService(RepoPaths.from_repo_root(repo))
    res = svc.read_runmanager_stats()
    by_name = {j["name"]: j["overall"] for j in res["jobs"]}
    assert by_name["s_bjob.json"] == "BJOB-RUNNING"
    assert by_name["s_merge.json"] == "MERGING"
    assert by_name["s_purged.json"] == "PURGED"
    assert by_name["s_staged.json"] == "STAGED"
    assert by_name["s_term.json"] == "TERMINATED"
    assert by_name["s_mix_active.json"] == "RUNNING"
    assert by_name["s_mix_term.json"] == "ERROR"


def test_list_active_jobs_survives_gui_restart(tmp_path: Path, monkeypatch) -> None:
    repo = tmp_path / "repo"
    stat_dir = repo / "hyps-analyzer" / "runmanager" / "stat"
    stat_dir.mkdir(parents=True)

    (stat_dir / "runlist_Hodoscope_production_7000_7000_abcd1234_1.json").write_text(
        json.dumps({"7000": {"stat": "BJOB-RUNNING", "prog": 4, "nseg": 10}}),
        encoding="utf-8",
    )
    (stat_dir / "runlist_Hodoscope_production_7000_7000_deadbeef_1.json").write_text(
        json.dumps({"7000": {"stat": "BJOB-RUNNING", "prog": 2, "nseg": 10}}),
        encoding="utf-8",
    )
    (stat_dir / "runlist_HypsTracking_production_7029_7029_11223344_1.json").write_text(
        json.dumps({"7029": {"stat": "DONE", "prog": 10, "nseg": 10}}),
        encoding="utf-8",
    )

    svc = JobMonitorService(RepoPaths.from_repo_root(repo))
    monkeypatch.setattr(
        svc,
        "list_tmux_sessions",
        lambda: {
            "available": True,
            "sessions": [
                {
                    "name": "job_7000_abcd1234_1",
                    "created": "2026-12-23 17:00:00",
                    "attached": False,
                    "windows": "1",
                }
            ],
            "error": "",
        },
    )

    snap = svc.list_active_jobs(gui_submitter_jobs=[], include_bjobs=False)
    assert snap["active_count"] == 1
    row = snap["active_jobs"][0]
    assert row["source"] == "tmux"
    assert row["run_number"] == 7000
    assert row["name"] == "Hodoscope"
    assert row["status"] == "BJOB-RUNNING"
    assert row["gui_job_id"] == ""


def test_list_active_jobs_lsf_fallback(tmp_path: Path, monkeypatch) -> None:
    svc = JobMonitorService(RepoPaths.from_repo_root(tmp_path / "empty"))
    monkeypatch.setattr(
        svc,
        "list_tmux_sessions",
        lambda: {"available": True, "sessions": [], "error": ""},
    )
    monkeypatch.setattr(
        svc,
        "list_lsf_jobs",
        lambda: {
            "available": True,
            "total": 1,
            "counts": {"RUN": 1},
            "jobs": [
                {
                    "job_id": "12345",
                    "user": "user",
                    "stat": "RUN",
                    "queue": "s",
                    "exec_host": "ccw01",
                    "job_name": "hyps_job",
                    "submit_time": "Dec 23 17:00",
                }
            ],
            "error": "",
        },
    )

    snap = svc.list_active_jobs(gui_submitter_jobs=[], include_bjobs=True)
    assert snap["active_count"] == 1
    assert snap["active_jobs"][0]["source"] == "bjobs"
    assert snap["lsf"]["counts"] == {"RUN": 1}


def test_list_active_jobs_matches_same_run_by_batch_and_skips_stale_stat(
    tmp_path: Path, monkeypatch
) -> None:
    import os
    import time

    repo = tmp_path / "repo"
    stat_dir = repo / "hyps-analyzer" / "runmanager" / "stat"
    stat_dir.mkdir(parents=True)

    stale = stat_dir / "manual_old.json"
    stale.write_text(
        json.dumps({"7000": {"stat": "BJOB-RUNNING", "prog": 1, "nseg": 5}}),
        encoding="utf-8",
    )
    old_epoch = time.time() - (12 * 3600)
    os.utime(stale, (old_epoch, old_epoch))

    svc = JobMonitorService(RepoPaths.from_repo_root(repo))
    monkeypatch.setattr(
        svc,
        "list_tmux_sessions",
        lambda: {
            "available": True,
            "sessions": [
                {"name": "job_7000_aaaa1111_1", "created": "2026-12-23 17:00:00", "attached": False, "windows": "1"},
                {"name": "job_7000_bbbb2222_1", "created": "2026-12-23 17:01:00", "attached": False, "windows": "1"},
            ],
            "error": "",
        },
    )

    gui_jobs = [
        {
            "job_id": "sub_1",
            "run_number": 7000,
            "key": "Counter_hodo",
            "running": True,
            "sessions": ["job_7000_aaaa1111_1"],
            "batches": ["aaaa1111"],
            "started_at": "2026-12-23 17:00:00",
            "elapsed_sec": 10.0,
            "last_line": "start session: job_7000_aaaa1111_1",
        },
        {
            "job_id": "sub_2",
            "run_number": 7000,
            "key": "TOF_phc",
            "running": True,
            "sessions": ["job_7000_bbbb2222_1"],
            "batches": ["bbbb2222"],
            "started_at": "2026-12-23 17:01:00",
            "elapsed_sec": 5.0,
            "last_line": "start session: job_7000_bbbb2222_1",
        },
    ]

    snap = svc.list_active_jobs(gui_submitter_jobs=gui_jobs, include_bjobs=False)
    assert snap["active_count"] == 2
    by_session = {r["session"]: r["gui_job_id"] for r in snap["active_jobs"]}
    assert by_session["job_7000_aaaa1111_1"] == "sub_1"
    assert by_session["job_7000_bbbb2222_1"] == "sub_2"
    assert snap["active_tmux_runs"] == [7000]
