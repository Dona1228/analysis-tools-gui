"""Unit tests for CalibMapService."""

from __future__ import annotations

import shutil
from pathlib import Path

from app.paths import RepoPaths
from app.services.calib_map_service import CalibMapService


def _repo_paths() -> RepoPaths:
    return RepoPaths.from_repo_root(Path(__file__).resolve().parents[2])


def test_find_entry_and_uncovered_run() -> None:
    svc = CalibMapService(_repo_paths())

    r7000 = svc.find_entry("RF", "FILLING", 7000)
    assert r7000["found"] is True
    assert r7000["pattern"] == "A"

    r7035 = svc.find_entry("TOF", "HDPRM", 7035)
    assert r7035["found"] is True
    assert r7035["filename_run"] == 7029

    bad = svc.find_entry("TOF", "HDPRM", 100)
    assert bad["found"] is False
    assert bad["error"] != ""


def test_detect_workflow_mode_and_valid_run_neighbors() -> None:
    svc = CalibMapService(_repo_paths())

    d7000 = svc.detect_workflow_mode(7000)
    assert d7000["valid"] is True
    assert d7000["mode"] == "mode_switch"

    d7029 = svc.detect_workflow_mode(7029)
    assert d7029["valid"] is True
    assert d7029["mode"] == "every_100_runs"

    d7018 = svc.detect_workflow_mode(7018)
    assert d7018["valid"] is True
    assert d7018["mode"] == "every_10_runs"
    assert d7018["prev_valid_run"] == 7000
    assert d7018["next_valid_run"] == 7029

    d7035 = svc.detect_workflow_mode(7035)
    assert d7035["valid"] is False
    assert d7035["prev_valid_run"] == 7029
    assert d7035["next_valid_run"] == 7041
    assert any(s["run"] == 7029 for s in d7035["suggestions"])


def test_evaluate_counter_workflow_with_temp_outputs(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    real_repo = _repo_paths()
    (repo / "calib-run-map").mkdir(parents=True)
    for name in ("RF.toml", "T0.toml", "TOF.toml", "USER.toml"):
        shutil.copy2(real_repo.map_dir / name, repo / "calib-run-map" / name)
    (repo / "script").symlink_to(real_repo.script_dir)

    pdf_7000 = repo / "output" / "pdf" / "run07000"
    pdf_7000.mkdir(parents=True)
    (pdf_7000 / "rf_full_run07000.pdf").write_bytes(b"%PDF-1.4")

    pdf_7361 = repo / "output" / "pdf" / "run07361"
    pdf_7361.mkdir(parents=True)
    (pdf_7361 / "tof_fit_stof_run07361.pdf").write_bytes(b"%PDF-1.4")

    svc = CalibMapService(RepoPaths.from_repo_root(repo))

    wf7000 = svc.evaluate_counter_workflow(7000)
    assert wf7000["valid"] is True
    assert [s["order_label"] for s in wf7000["steps"]] == ["①", "②", "③", "④", "⑤"]
    rf_item = wf7000["steps"][0]["items"][0]
    assert [p["name"] for p in rf_item["plots"]] == ["rf_full_run07000.pdf"]

    wf7361 = svc.evaluate_counter_workflow(7361)
    assert wf7361["valid"] is True
    assert wf7361["mode"] == "every_10_runs"
    step3 = wf7361["steps"][0]
    assert step3["submitter_command"] == "./Submitter.py 7361 TOF_hyps_2run"
    assert [p["name"] for p in step3["items"][0]["plots"]] == ["tof_fit_stof_run07361.pdf"]

    # run 7784: RF.HDPHC only (RF.FILLING/HDPRM remain 7677) -> alert + steps ②〜⑤
    wf7784 = svc.evaluate_counter_workflow(7784)
    assert wf7784["valid"] is True
    assert wf7784["mode"] == "rf_phc_update"
    assert [s["order_label"] for s in wf7784["steps"]] == ["②", "③", "④", "⑤"]
    assert wf7784["warnings"] and "7677" in wf7784["warnings"][0]

    # resolve_script_output_dirs skips tag_* (calls check_directory itself)
    assert svc.resolve_script_output_dirs("tag_pl_01", 7000) == []
    rf_dirs = svc.resolve_script_output_dirs("rf_01", 7000)
    assert len(rf_dirs) == 2
    assert any(p.parts[-2:] == ("pdf", "run07000") for p in rf_dirs)
    assert any(p.parts[-2:] == ("txt", "run07000") for p in rf_dirs)
