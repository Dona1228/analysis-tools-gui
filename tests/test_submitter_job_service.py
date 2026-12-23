"""Unit tests for SubmitterJobService."""

from __future__ import annotations

import sys
import time
from pathlib import Path

from app.paths import RepoPaths
from app.services.submitter_job_service import SubmitterJobService


def _wait_until_finished(svc: SubmitterJobService, job_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for job in svc.list_jobs():
            if job["job_id"] == job_id and not job["running"]:
                return job
        time.sleep(0.05)
    raise AssertionError(f"Job {job_id} did not finish within {timeout}s")


def test_parallel_launch_and_completion(tmp_path: Path) -> None:
    paths = RepoPaths.from_repo_root(tmp_path)
    svc = SubmitterJobService(paths)

    ok1, _, job1 = svc.launch(
        7000,
        "Counter_hodo",
        cmd=[sys.executable, "-c", "import time; print('progress-ok', flush=True); time.sleep(0.2)"],
    )
    ok2, _, job2 = svc.launch(
        7029,
        "TOF_phc",
        cmd=[sys.executable, "-c", "import sys, time; print('progress-err', flush=True); time.sleep(0.2); sys.exit(1)"],
    )
    assert ok1 is True and job1 is not None
    assert ok2 is True and job2 is not None
    assert svc.summary_counts()["running"] == 2

    done1 = _wait_until_finished(svc, job1["job_id"])
    done2 = _wait_until_finished(svc, job2["job_id"])

    assert done1["status"] == "SUCCESS"
    assert done1["exit_code"] == 0
    assert Path(done1["log_file"]).is_file()
    log1 = svc.get_log(job1["job_id"])
    assert "progress-ok" in log1["log_text"]
    assert "Finished Submitter 7000 Counter_hodo" in done1["last_line"]

    assert done2["status"] == "UNCONFIRMED"
    assert done2["exit_code"] == 1
    assert Path(done2["log_file"]).is_file()
    assert "progress-err" in svc.get_log(job2["job_id"])["log_text"]
    assert svc.summary_counts()["running"] == 0


def test_duplicate_active_key_rejected_until_finished(tmp_path: Path) -> None:
    paths = RepoPaths.from_repo_root(tmp_path)
    svc = SubmitterJobService(paths)

    ok1, _, job1 = svc.launch(
        7000,
        "Counter_hodo",
        cmd=[sys.executable, "-c", "import time; time.sleep(0.3)"],
    )
    assert ok1 is True and job1 is not None

    ok_dup, msg_dup, job_dup = svc.launch(
        7000,
        "Counter_hodo",
        cmd=[sys.executable, "-c", "print('dup')"],
    )
    assert ok_dup is False
    assert job_dup is None
    assert "実行中" in msg_dup

    ok_other, _, job_other = svc.launch(
        7029,
        "TOF_phc",
        cmd=[sys.executable, "-c", "print('other')"],
    )
    assert ok_other is True and job_other is not None

    _wait_until_finished(svc, job1["job_id"])
    _wait_until_finished(svc, job_other["job_id"])

    ok_retry, _, job_retry = svc.launch(
        7000,
        "Counter_hodo",
        cmd=[sys.executable, "-c", "print('retry')"],
    )
    assert ok_retry is True and job_retry is not None
    done_retry = _wait_until_finished(svc, job_retry["job_id"])
    assert done_retry["status"] == "SUCCESS"


def test_stop_running_job_marks_stopped(tmp_path: Path) -> None:
    paths = RepoPaths.from_repo_root(tmp_path)
    svc = SubmitterJobService(paths)

    ok, _, job = svc.launch(
        7000,
        "Counter_hodo",
        cmd=[sys.executable, "-c", "import time; time.sleep(10)"],
    )
    assert ok is True and job is not None

    stopped, _ = svc.stop(job["job_id"])
    assert stopped is True
    done = _wait_until_finished(svc, job["job_id"])
    assert done["status"] == "STOPPED"


def test_session_tracking_and_invalid_run_validation(tmp_path: Path) -> None:
    import pytest

    paths = RepoPaths.from_repo_root(tmp_path)
    svc = SubmitterJobService(paths)

    with pytest.raises(ValueError, match="Invalid run number"):
        svc.launch(0, "Counter_hodo", cmd=[sys.executable, "-c", "pass"])

    ok, _, job = svc.launch(
        7000,
        "Counter_hodo",
        cmd=[
            sys.executable,
            "-c",
            "import time; print('start session: job_7000_abcd1234_1', flush=True); time.sleep(0.15)",
        ],
    )
    assert ok is True and job is not None
    done = _wait_until_finished(svc, job["job_id"])
    assert "job_7000_abcd1234_1" in done["sessions"]
    assert "abcd1234" in done["batches"]
    assert done["conf_phase"] is False
